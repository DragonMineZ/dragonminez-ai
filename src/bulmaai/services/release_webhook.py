import hashlib
import hmac
import logging
import re
import threading
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

log = logging.getLogger(__name__)

MAX_BODY_BYTES = 1024 * 1024
# ponytail: raw routes are the signed GitHub push / Patreon webhooks. GitHub allows pushes up to
# 25 MB; anything over this cap gets a 413 and no build prompt.
MAX_RAW_BODY_BYTES = 8 * 1024 * 1024
# ponytail: fixed cap on in-flight connections, excess gets an immediate 503 instead of a queue.
MAX_CONCURRENT_REQUESTS = 32
REQUEST_TIMEOUT_SECONDS = 10
# Build downloads (cogs/builds) hold a connection for minutes; they never take all of them, or the webhooks and
# the mod's live whitelist would get the 503s.
LARGE_FILE_BYTES = 8 * 1024 * 1024
MAX_LARGE_DOWNLOADS = 16
# The socket timeout covers one whole write, so a small chunk keeps slow connections alive.
FILE_CHUNK_BYTES = 64 * 1024
# ponytail: any 16+ char [\w-] run is treated as a token; a shorter secret in a path would still be logged.
_TOKEN_LIKE_RE = re.compile(r"[\w-]{16,}")


@dataclass(frozen=True)
class ReleaseWebhookResponse:
    status: int
    body: str


@dataclass(frozen=True)
class ReleaseWebhookHttpResponse:
    status: int
    body: bytes
    content_type: str = "text/plain; charset=utf-8"
    headers: tuple[tuple[str, str], ...] = ()
    file_path: Path | None = None


@dataclass(frozen=True)
class ExtraGetRoute:
    path_prefix: str
    handle_request: Callable[..., ReleaseWebhookHttpResponse]
    pass_headers: bool = False


@dataclass(frozen=True)
class ExtraRawWebhookRoute:
    path: str
    handle_request: Callable[[bytes, Any], ReleaseWebhookHttpResponse]


FORBIDDEN_RESPONSE = ReleaseWebhookResponse(status=403, body="Forbidden")

_extra_get_routes: list[ExtraGetRoute] = []
_extra_raw_routes: dict[str, ExtraRawWebhookRoute] = {}


def verify_github_signature(secret: str | None, body: bytes, header: str | None) -> bool:
    """GitHub's X-Hub-Signature-256 check for the signed push webhooks."""
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)


def text_http_response(status: int, body: str) -> ReleaseWebhookHttpResponse:
    return ReleaseWebhookHttpResponse(status=status, body=body.encode("utf-8"))


def clear_extra_webhook_routes() -> None:
    _extra_get_routes.clear()
    _extra_raw_routes.clear()


def register_extra_raw_webhook_route(
    *,
    path: str,
    handle_request: Callable[[bytes, Any], ReleaseWebhookHttpResponse],
) -> None:
    _extra_raw_routes[path] = ExtraRawWebhookRoute(
        path=path,
        handle_request=handle_request,
    )


def unregister_extra_raw_webhook_route(path: str) -> None:
    _extra_raw_routes.pop(path, None)


def register_extra_get_route(
    *,
    path_prefix: str,
    handle_request: Callable[..., ReleaseWebhookHttpResponse],
    pass_headers: bool = False,
) -> None:
    _extra_get_routes[:] = [
        route for route in _extra_get_routes if route.path_prefix != path_prefix
    ]
    _extra_get_routes.append(
        ExtraGetRoute(
            path_prefix=path_prefix,
            handle_request=handle_request,
            pass_headers=pass_headers,
        )
    )


def unregister_extra_get_route(path_prefix: str) -> None:
    _extra_get_routes[:] = [
        route for route in _extra_get_routes if route.path_prefix != path_prefix
    ]


def handle_release_webhook_get(
    *, path: str, query: str = "", headers: Any = None
) -> ReleaseWebhookHttpResponse:
    for route in sorted(_extra_get_routes, key=lambda item: len(item.path_prefix), reverse=True):
        if path.startswith(route.path_prefix):
            if route.pass_headers:
                return route.handle_request(path, parse_qs(query), headers)
            return route.handle_request(path, parse_qs(query))
    return text_http_response(403, "Forbidden")


def _redact_request_text(text: str) -> str:
    return _TOKEN_LIKE_RE.sub("…", text.partition("?")[0])


def handle_release_webhook_post(*, path: str, body: bytes, headers: Any) -> ReleaseWebhookResponse:
    raw_route = _extra_raw_routes.get(path)
    if raw_route is None:
        return ReleaseWebhookResponse(status=404, body="Not found")
    raw_response = raw_route.handle_request(body, headers)
    return ReleaseWebhookResponse(
        status=raw_response.status,
        body=raw_response.body.decode("utf-8", errors="replace"),
    )


class ReleaseWebhookServer:
    def __init__(
        self,
        *,
        host: str,
        port: int,
    ):
        self.host = host
        self.port = port
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._slots = threading.BoundedSemaphore(MAX_CONCURRENT_REQUESTS)
        self._large_slots = threading.BoundedSemaphore(MAX_LARGE_DOWNLOADS)

    def start(self) -> None:
        if self._server is not None:
            return

        owner = self

        class Handler(BaseHTTPRequestHandler):
            timeout = REQUEST_TIMEOUT_SECONDS

            def handle(self) -> None:
                if not owner._slots.acquire(blocking=False):
                    self.connection.settimeout(1)
                    with suppress(OSError):
                        self.connection.recv(65536)  # drain the request so close() doesn't reset the 503
                        self.wfile.write(b"HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\n\r\n")
                    return
                try:
                    super().handle()
                finally:
                    owner._slots.release()

            def _send_release_response(self, response: ReleaseWebhookResponse) -> None:
                self.send_response(response.status)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write(response.body.encode("utf-8"))

            def _send_http_response(self, response: ReleaseWebhookHttpResponse) -> None:
                if response.file_path is None:
                    try:
                        self.send_response(response.status)
                        self.send_header("Content-Type", response.content_type)
                        self.send_header("Content-Length", str(len(response.body)))
                        for name, value in response.headers:
                            self.send_header(name, value)
                        self.end_headers()
                        self.wfile.write(response.body)
                    except (BrokenPipeError, ConnectionResetError):
                        log.info("Client disconnected while sending webhook text response")
                    return

                try:
                    file_size = response.file_path.stat().st_size
                    file_handle = response.file_path.open("rb")
                except OSError:
                    log.exception("Failed to open webhook file response")
                    self._send_http_response(text_http_response(404, "Not found"))
                    return

                large = file_size > LARGE_FILE_BYTES
                if large and not owner._large_slots.acquire(blocking=False):
                    file_handle.close()
                    self._send_http_response(
                        text_http_response(503, "Too many downloads right now. Try again in a few minutes.")
                    )
                    return
                try:
                    with file_handle as handle:
                        self.send_response(response.status)
                        self.send_header("Content-Type", response.content_type)
                        self.send_header("Content-Length", str(file_size))
                        for name, value in response.headers:
                            self.send_header(name, value)
                        self.end_headers()
                        while chunk := handle.read(FILE_CHUNK_BYTES):
                            self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError, TimeoutError) as error:
                    log.info("Client disconnected while streaming webhook file response: %s", error)
                except OSError:
                    log.exception("Failed to stream webhook file response")
                finally:
                    if large:
                        owner._large_slots.release()

            def do_POST(self) -> None:
                limit = MAX_RAW_BODY_BYTES if self.path in _extra_raw_routes else MAX_BODY_BYTES
                try:
                    content_length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    content_length = -1
                if not 0 <= content_length <= limit:
                    self._send_release_response(ReleaseWebhookResponse(status=413, body="Payload too large"))
                    return
                body = self.rfile.read(content_length)
                response = handle_release_webhook_post(path=self.path, body=body, headers=self.headers)
                self._send_release_response(response)

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                response = handle_release_webhook_get(
                    path=parsed.path,
                    query=parsed.query,
                    headers=self.headers,
                )
                self._send_http_response(response)

            def _reject_unsupported_method(self) -> None:
                self._send_release_response(FORBIDDEN_RESPONSE)

            do_HEAD = _reject_unsupported_method
            do_PUT = _reject_unsupported_method
            do_PATCH = _reject_unsupported_method
            do_DELETE = _reject_unsupported_method
            do_OPTIONS = _reject_unsupported_method

            def log_message(self, format: str, *args: object) -> None:
                args = tuple(_redact_request_text(arg) if isinstance(arg, str) else arg for arg in args)
                log.info("Webhook server: " + format, *args)

        self._server = ThreadingHTTPServer((self.host, self.port), Handler)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="dmz-webhooks",
            daemon=True,
        )
        self._thread.start()
        log.info("Webhook server listening on %s:%s", self.host, self.port)

    def stop(self) -> None:
        if self._server is None:
            return
        self._server.shutdown()
        self._server.server_close()
        self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

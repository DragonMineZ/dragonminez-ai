import hashlib
import hmac
import http.client
import secrets
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from bulmaai.services import release_webhook
from bulmaai.services.release_webhook import (
    MAX_RAW_BODY_BYTES,
    ReleaseWebhookHttpResponse,
    ReleaseWebhookServer,
    clear_extra_webhook_routes,
    handle_release_webhook_get,
    handle_release_webhook_post,
    register_extra_get_route,
    register_extra_raw_webhook_route,
    verify_github_signature,
)


class WebhookServerTests(unittest.TestCase):
    def tearDown(self) -> None:
        clear_extra_webhook_routes()

    def _serve(self) -> tuple[str, int]:
        server = ReleaseWebhookServer(host="127.0.0.1", port=0)
        server.start()
        self.addCleanup(server.stop)
        assert server._server is not None
        return server._server.server_address

    def _get(self, path: str) -> tuple[http.client.HTTPResponse, bytes]:
        host, port = self._serve()
        connection = http.client.HTTPConnection(host, port, timeout=5)
        self.addCleanup(connection.close)
        connection.request("GET", path)
        response = connection.getresponse()
        return response, response.read()

    def test_raw_route_receives_body_and_headers(self) -> None:
        queued = []

        def handle_raw(body: bytes, headers):
            if headers.get("X-Test-Signature") != "signed":
                return ReleaseWebhookHttpResponse(status=403, body=b"Forbidden")
            queued.append(body)
            return ReleaseWebhookHttpResponse(status=202, body=b"Raw webhook queued")

        register_extra_raw_webhook_route(path="/patreon/webhook", handle_request=handle_raw)
        response = handle_release_webhook_post(
            path="/patreon/webhook", body=b'{"id":1}', headers={"X-Test-Signature": "signed"}
        )

        self.assertEqual((response.status, response.body), (202, "Raw webhook queued"))
        self.assertEqual(queued, [b'{"id":1}'])

    def test_unknown_post_path_is_not_found(self) -> None:
        self.assertEqual(handle_release_webhook_post(path="/dmz-release", body=b"{}", headers={}).status, 404)

    def test_get_route_is_public_and_unknown_paths_are_forbidden(self) -> None:
        register_extra_get_route(
            path_prefix="/beta-access/",
            handle_request=lambda path, query: ReleaseWebhookHttpResponse(status=200, body=b"public-data"),
        )
        self.assertEqual(handle_release_webhook_get(path="/beta-access/start", headers={}).body, b"public-data")
        response, _ = self._get("/.env")
        self.assertEqual(response.status, 403)

    def test_get_route_streams_a_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bg.webp"
            path.write_bytes(b"image-bytes")
            register_extra_get_route(
                path_prefix="/beta-access/assets/",
                handle_request=lambda p, q: ReleaseWebhookHttpResponse(
                    status=200, body=b"", content_type="image/webp", file_path=path
                ),
            )
            response, body = self._get("/beta-access/assets/bg.webp")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Type"), "image/webp")
        self.assertEqual(body, b"image-bytes")

    def test_large_downloads_are_capped_and_give_their_slot_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.object(release_webhook, "LARGE_FILE_BYTES", 4), patch.object(
            release_webhook, "MAX_LARGE_DOWNLOADS", 1
        ):
            path = Path(tmp) / "mod.jar"
            path.write_bytes(b"jar-bytes")
            register_extra_get_route(
                path_prefix="/builds/",
                handle_request=lambda p, q: ReleaseWebhookHttpResponse(status=200, body=b"", file_path=path),
            )
            server = ReleaseWebhookServer(host="127.0.0.1", port=0)
            server.start()
            self.addCleanup(server.stop)
            url = "http://{}:{}/builds/mod.jar".format(*server._server.server_address)
            for _ in range(3):
                with urllib.request.urlopen(url, timeout=5) as response:
                    self.assertEqual(response.read(), b"jar-bytes")
                self.assertTrue(server._large_slots.acquire(timeout=5))
                server._large_slots.release()
            server._large_slots.acquire()
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(url, timeout=5)
            self.assertEqual(caught.exception.code, 503)
            caught.exception.close()

    def test_bad_or_oversized_content_length_is_rejected_before_reading(self) -> None:
        register_extra_raw_webhook_route(
            path="/hook", handle_request=lambda body, headers: ReleaseWebhookHttpResponse(status=202, body=b"")
        )
        host, port = self._serve()
        for length in ("-1", "abc", str(MAX_RAW_BODY_BYTES + 1)):
            connection = http.client.HTTPConnection(host, port, timeout=5)
            self.addCleanup(connection.close)
            connection.putrequest("POST", "/hook")
            connection.putheader("Content-Length", length)
            connection.endheaders()
            self.assertEqual(connection.getresponse().status, 413, length)

    def test_request_log_masks_tokens_and_drops_query(self) -> None:
        token = secrets.token_urlsafe(32)
        with self.assertLogs("bulmaai.services.release_webhook", "INFO") as logs:
            self._get(f"/beta-access/{token}?code=one-time-code")
        output = "\n".join(logs.output)
        self.assertIn("/beta-access/…", output)
        self.assertNotIn(token, output)
        self.assertNotIn("one-time-code", output)

    def test_github_signature(self) -> None:
        body = b'{"ref":"refs/heads/main"}'
        good = "sha256=" + hmac.new(b"key", body, hashlib.sha256).hexdigest()
        self.assertTrue(verify_github_signature("key", body, good))
        self.assertFalse(verify_github_signature("key", body, "sha256=00"))
        self.assertFalse(verify_github_signature(None, body, good))
        self.assertFalse(verify_github_signature("key", body, None))


if __name__ == "__main__":
    unittest.main()

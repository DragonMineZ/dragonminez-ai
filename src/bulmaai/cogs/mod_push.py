"""The mod repo's GitHub push webhook. Every verified push gets private code notes (services/code_notes).
The old build gate (dev-jar builds from pushes) is gone: staff upload jars by hand."""

import asyncio
import json
import logging

import discord

from bulmaai.github.github_app_auth import GitHubAppAuth
from bulmaai.github.github_service import GitHubService
from bulmaai.services import ai_budget, code_notes
from bulmaai.services.release_webhook import (
    ReleaseWebhookHttpResponse,
    register_extra_raw_webhook_route,
    text_http_response,
    unregister_extra_raw_webhook_route,
    verify_github_signature,
)
from bulmaai.utils.lifecycle import ReloadableCog

log = logging.getLogger(__name__)

PUSH_WEBHOOK_PATH = "/dmz-github-push"


class ModPushCog(ReloadableCog):
    _registered = False

    def __init__(self, bot: discord.Bot):
        self.bot = bot
        settings = bot.settings
        self.repo_full_name = f"{settings.GITHUB_OWNER}/{settings.GITHUB_DEFAULT_REPO}"
        self.github = GitHubService(
            auth=GitHubAppAuth(
                app_id=settings.GH_APP_ID,
                installation_id=settings.GH_INSTALLATION_ID,
                private_key_pem=settings.GH_APP_PRIVATE_KEY_PEM,
            ),
            owner=settings.GITHUB_OWNER,
            repo=settings.GITHUB_DEFAULT_REPO,
            base_branch=settings.GITHUB_BASE_BRANCH,
        )

    async def on_startup(self) -> None:
        secret = self.bot.settings.github_push_webhook_secret
        if not secret:
            log.error("GITHUB_PUSH_WEBHOOK_SECRET is missing; mod push webhook skipped.")
            return
        loop = asyncio.get_running_loop()

        def handle(body: bytes, headers) -> ReleaseWebhookHttpResponse:
            if not verify_github_signature(secret, body, headers.get("X-Hub-Signature-256")):
                return text_http_response(401, "Bad signature")
            event = headers.get("X-GitHub-Event")
            if event == "ping":
                return text_http_response(200, "pong")
            if event != "push":
                return text_http_response(202, "Ignored")
            try:
                payload = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return text_http_response(400, "Invalid JSON body")
            self._queue_code_notes(payload, loop)
            return text_http_response(202, "Accepted")

        register_extra_raw_webhook_route(path=PUSH_WEBHOOK_PATH, handle_request=handle)
        self._registered = True

    async def on_shutdown(self) -> None:
        if self._registered:
            unregister_extra_raw_webhook_route(PUSH_WEBHOOK_PATH)
            self._registered = False

    def _queue_code_notes(self, payload: dict, loop: asyncio.AbstractEventLoop) -> None:
        """Failures are only logged: a push never errors back to GitHub over code notes."""
        settings = self.bot.settings
        try:
            if not settings.code_notes_enabled or ai_budget.is_paused(settings):
                return
            commits = code_notes.push_commits(payload, repo_full_name=self.repo_full_name)
            if not commits:
                return
            future = asyncio.run_coroutine_threadsafe(
                code_notes.process_commits(settings, self.github, commits, repo=self.repo_full_name), loop
            )

            def log_result(done: "asyncio.Future[int]") -> None:
                try:
                    done.result()
                except Exception:
                    log.warning("Code notes failed", exc_info=True)

            future.add_done_callback(log_result)
        except Exception:
            log.warning("Couldn't queue code notes", exc_info=True)


def setup(bot: discord.Bot):
    bot.add_cog(ModPushCog(bot))

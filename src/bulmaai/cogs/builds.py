"""/post-build: an admin posts the files staff uploaded to data/builds/<version>/ on the VPS as download buttons.

The files are bigger than Discord's upload limit, so the webhook server serves them at /builds/<token>/<file name>.
The token comes from the file's contents: replacing or deleting a file kills its old link.
"""

import asyncio
import hashlib
import hmac
import logging
import zipfile
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote, unquote, urljoin

import discord
from discord.ext import commands

from bulmaai.services.release_webhook import (
    ReleaseWebhookHttpResponse,
    register_extra_get_route,
    text_http_response,
    unregister_extra_get_route,
)
from bulmaai.ui.v2 import card, fit, trim
from bulmaai.utils.permissions import is_admin

log = logging.getLogger(__name__)

BUILDS_DIR = Path(__file__).resolve().parents[3] / "data" / "builds"
ROUTE_PREFIX = "/builds/"
SUFFIXES = (".jar", ".zip")
MAX_FILES = 10
LABEL_LIMIT = 80
ADMIN_ONLY_MSG = "Only admins can post builds, in the main server."
NOT_FOUND_MSG = "No .jar or .zip files in `data/builds/{version}/` on the VPS. Upload them there first."
BROKEN_MSG = "`{name}` is incomplete or not a valid .jar/.zip. Wait for the upload to finish, or upload it again."
TOO_MANY_MSG = f"That folder has more than {MAX_FILES} files. Pack them into .zip files first."
FAILED_MSG = "Couldn't post there. Check that I can see the channel and send messages in it."


def versions() -> list[str]:
    """The uploaded version folders, newest upload first."""
    if not BUILDS_DIR.is_dir():
        return []
    folders = [path for path in BUILDS_DIR.iterdir() if path.is_dir()]
    return [path.name for path in sorted(folders, key=lambda path: path.stat().st_mtime, reverse=True)]


def build_files(version: str) -> list[Path]:
    if version not in versions():
        return []
    return sorted(path for path in (BUILDS_DIR / version).iterdir() if path.is_file() and path.suffix in SUFFIXES)


@lru_cache(maxsize=64)
def _digest(path: Path, mtime_ns: int, size: int) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()[:32]


def file_token(path: Path) -> str:
    stat = path.stat()
    return _digest(path, stat.st_mtime_ns, stat.st_size)


def download_path(path: Path) -> str:
    return f"{ROUTE_PREFIX}{file_token(path)}/{quote(path.name)}"


def handle_download(path: str, _query: dict[str, list[str]]) -> ReleaseWebhookHttpResponse:
    token, _, name = path.removeprefix(ROUTE_PREFIX).partition("/")
    name = unquote(name)
    for version in versions():
        for file in build_files(version):
            if file.name == name and hmac.compare_digest(file_token(file).encode(), token.encode()):
                return ReleaseWebhookHttpResponse(
                    status=200,
                    body=b"",
                    content_type="application/octet-stream",
                    headers=(
                        ("Content-Disposition", f"attachment; filename*=UTF-8''{quote(file.name)}"),
                        ("Cache-Control", "no-store"),
                    ),
                    file_path=file,
                )
    return text_http_response(404, "This download is gone. Ask for the new link.")


def build_card(version: str, files: list[tuple[str, int, str]], note: str = "") -> discord.ui.DesignerView:
    """files: (name, bytes, url)."""
    lines = "\n".join(f"`{name}` · {size / 1_000_000:.0f} MB" for name, size, _url in files)
    buttons = [
        discord.ui.Button(label=trim(name, LABEL_LIMIT), emoji="📥", style=discord.ButtonStyle.link, url=url)
        for name, _size, url in files
    ]
    parts = [f"## 📦 DragonMineZ {version}", note, lines]
    return card(*fit([part for part in parts if part]), buttons=buttons)


async def _version_autocomplete(ctx: discord.AutocompleteContext) -> list[str]:
    if not is_admin(ctx.interaction.user, settings=ctx.bot.settings):
        return []
    typed = (ctx.value or "").strip().lower()
    return [name for name in versions() if typed in name.lower()][:25]


class BuildsCog(commands.Cog):
    def __init__(self, bot: discord.Bot):
        self.bot = bot
        register_extra_get_route(path_prefix=ROUTE_PREFIX, handle_request=handle_download)

    def cog_unload(self) -> None:
        unregister_extra_get_route(ROUTE_PREFIX)

    def _prepare(self, files: list[Path]) -> tuple[str | None, list[tuple[str, int, str]]]:
        """The first broken file's name, or the files with their links. Reads every file, so it runs off the loop."""
        broken = next((path.name for path in files if not zipfile.is_zipfile(path)), None)
        if broken:
            return broken, []
        base = self.bot.settings.discord_oauth_redirect_uri
        return None, [(path.name, path.stat().st_size, urljoin(base, download_path(path))) for path in files]

    @discord.slash_command(name="post-build", description="Post an uploaded build as download buttons (admins only)")
    @discord.option("version", str, description="Folder in data/builds on the VPS", autocomplete=_version_autocomplete)
    @discord.option("channel", discord.TextChannel, description="Where to post it; empty: here", required=False)
    @discord.option("note", str, description="Text above the files", required=False, max_length=1500)
    async def post_build(
        self,
        ctx: discord.ApplicationContext,
        version: str,
        channel: discord.TextChannel | None = None,
        note: str | None = None,
    ):
        if not is_admin(ctx.author, settings=self.bot.settings):
            return await ctx.respond(ADMIN_ONLY_MSG, ephemeral=True)
        await ctx.defer(ephemeral=True)
        version = version.strip()
        files = build_files(version)
        if not files:
            return await ctx.followup.send(NOT_FOUND_MSG.format(version=trim(version, 60)), ephemeral=True)
        if len(files) > MAX_FILES:
            return await ctx.followup.send(TOO_MANY_MSG, ephemeral=True)
        broken, links = await asyncio.to_thread(self._prepare, files)
        if broken:
            return await ctx.followup.send(BROKEN_MSG.format(name=broken), ephemeral=True)
        target = channel or ctx.channel
        try:
            message = await target.send(
                view=build_card(version, links, (note or "").strip()), allowed_mentions=discord.AllowedMentions.none()
            )
        except discord.HTTPException:
            log.warning("/post-build could not post %s", version, exc_info=True)
            return await ctx.followup.send(FAILED_MSG, ephemeral=True)
        await ctx.followup.send(f"Posted: {message.jump_url}", ephemeral=True)


def setup(bot: discord.Bot) -> None:
    bot.add_cog(BuildsCog(bot))

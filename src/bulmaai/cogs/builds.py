"""/post-build: an admin posts the files staff uploaded to data/builds/<version>/ on the VPS as download buttons.
/post-update: a form takes the changes and the files themselves, saves the files there and posts the changelog card.

The files are bigger than Discord's upload limit, so the webhook server serves them at /builds/<token>/<file name>.
The token comes from the file's contents: replacing or deleting a file kills its old link.
"""

import asyncio
import hashlib
import hmac
import io
import logging
import re
import shutil
import zipfile
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote, unquote, urljoin

import aiohttp
import discord
from discord.ext import commands

from bulmaai.services.release_webhook import (
    ReleaseWebhookHttpResponse,
    register_extra_get_route,
    text_http_response,
    unregister_extra_get_route,
)
from bulmaai.ui import build_updates as ui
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
SAVE_CHUNK = 1024 * 1024
MIN_FREE_BYTES = 2_000_000_000  # what an upload must leave free: the database lives on the same disk
_VERSION_FOLDER = re.compile(rf"\w[\w.+-]{{0,{ui.VERSION_MAX - 1}}}")
_MESSAGE_LINK = re.compile(r"/channels/(\d+)/(\d+)/(\d+)")
NOT_AN_UPDATE_MSG = "That link isn't an update I posted. Right-click the message → Copy Message Link."
KEPT_TEXT_MSG = "Your text is attached so you don't lose it."


class UpdateError(Exception):
    """key: the ui.ERRORS line that tells the poster what went wrong."""

    def __init__(self, key: str, **values: str) -> None:
        super().__init__(ui.ERRORS[key].format(**values))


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


def check_version(version: str) -> str:
    """The version, safe as a folder name."""
    version = re.sub(r"\s+", "-", version.strip()).removeprefix("v")
    if not version:
        raise UpdateError("no_version")
    if not _VERSION_FOLDER.fullmatch(version):
        raise UpdateError("bad_version")
    return version


def check_uploads(files: list[discord.Attachment]) -> None:
    names = [file.filename for file in files]
    bad = next((name for name in names if Path(name).name != name or Path(name).suffix not in SUFFIXES), None)
    if bad:
        raise UpdateError("bad_name", name=trim(bad, 80))
    if len(set(names)) < len(names):
        raise UpdateError("same_name")


async def save_uploads(version: str, files: list[discord.Attachment]) -> list[Path]:
    """Saves the files in the version's folder. They appear there only once all of them arrived whole."""
    folder = BUILDS_DIR / version
    parts: list[tuple[Path, Path]] = []
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(folder).free - sum(file.size for file in files) < MIN_FREE_BYTES:
            raise UpdateError("no_space")
        for file in files:
            part = folder / f"{file.id}.part"
            parts.append((part, folder / file.filename))
            written = await file.save(part, chunksize=SAVE_CHUNK)
            if written != file.size or not await asyncio.to_thread(zipfile.is_zipfile, part):
                raise UpdateError("broken", name=file.filename)
        for part, target in parts:
            part.replace(target)
        return [target for _part, target in parts]
    except (OSError, TimeoutError, aiohttp.ClientError, discord.DiscordException) as error:
        log.warning("/post-update could not save the files of %s", version, exc_info=True)
        raise UpdateError("download_failed") from error
    finally:
        for part, _target in parts:
            part.unlink(missing_ok=True)
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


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

    async def _posted_update(self, guild: discord.Guild, link: str) -> tuple[discord.Message, ui.Posted] | None:
        """The update card a message link points to, None when it isn't one of ours."""
        match = _MESSAGE_LINK.search(link)
        channel = guild.get_channel_or_thread(int(match[2])) if match and int(match[1]) == guild.id else None
        if channel is None or not hasattr(channel, "fetch_message"):
            return None
        try:
            message = await channel.fetch_message(int(match[3]))
        except discord.HTTPException:
            return None
        posted = ui.read_card(message) if message.author.id == self.bot.user.id else None
        return (message, posted) if posted else None

    @discord.slash_command(name="post-update", description="Post a version: its changes and download buttons (admins only)")
    @discord.option("channel", discord.TextChannel, description="Where to post it; empty: here", required=False)
    @discord.option("edit", str, description="Link of an update I posted, to change its text or files", required=False)
    async def post_update(
        self,
        ctx: discord.ApplicationContext,
        channel: discord.TextChannel | None = None,
        edit: str | None = None,
    ):
        if not is_admin(ctx.author, settings=self.bot.settings):
            return await ctx.respond(ADMIN_ONLY_MSG, ephemeral=True)
        message = posted = None
        if edit:
            found = await self._posted_update(ctx.guild, edit)
            if found is None:
                return await ctx.respond(NOT_AN_UPDATE_MSG, ephemeral=True)
            message, posted = found
        target = message.channel if message else channel or ctx.channel
        await ctx.send_modal(ui.UpdateModal(target, message, posted))

    async def submit_update(
        self,
        interaction: discord.Interaction,
        modal: ui.UpdateModal,
        *,
        changes: str,
        files: list[discord.Attachment],
        version: str,
    ) -> None:
        """The submitted form, already deferred. Whatever goes wrong, the poster gets their text back."""
        try:
            message = await self._publish(interaction, modal, changes, files, version)
        except UpdateError as error:
            if not changes:
                return await interaction.followup.send(str(error), ephemeral=True)
            return await interaction.followup.send(
                f"{error}\n{KEPT_TEXT_MSG}",
                file=discord.File(io.BytesIO(changes.encode()), "changes.txt"),
                ephemeral=True,
            )
        done = "Updated" if modal.posted else "Posted"
        await interaction.followup.send(f"{done}: {message.jump_url}", ephemeral=True)

    async def _publish(
        self,
        interaction: discord.Interaction,
        modal: ui.UpdateModal,
        changes: str,
        files: list[discord.Attachment],
        version: str,
    ) -> discord.Message:
        posted = modal.posted
        if not changes:
            raise UpdateError("no_changes")
        check_uploads(files)
        version = version or ui.version_from([file.filename for file in files]) or (posted.version if posted else "")
        version = check_version(version)
        if files:
            _broken, saved = await asyncio.to_thread(self._prepare, await save_uploads(version, files))
            lines, links = ui.file_lines(saved), [(name, url) for name, _size, url in saved]
        else:
            lines, links = posted.file_lines, posted.links
        if posted:
            header = "\n".join([f"{ui.TITLE}{version}", *posted.header.splitlines()[1:]])
        else:
            header = ui.header_text(version, interaction.user.id, int(discord.utils.utcnow().timestamp()))
        icon = getattr(interaction.guild, "icon", None)
        view = ui.update_card(header, changes, lines, links, icon.url if icon else None)
        nobody = discord.AllowedMentions.none()
        try:
            if posted:
                return await modal.message.edit(view=view, allowed_mentions=nobody)
            return await modal.target.send(view=view, allowed_mentions=nobody)
        except discord.HTTPException as error:
            log.warning("/post-update could not post %s", version, exc_info=True)
            raise UpdateError("post_failed") from error


def setup(bot: discord.Bot) -> None:
    bot.add_cog(BuildsCog(bot))

import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("DISCORD_TOKEN", "test")

from bulmaai.cogs import builds
from bulmaai.ui import build_updates as ui
from v2_helpers import buttons, sent_message, text, texts, walk

VERSION = "3.0.0-alpha.4.1"
JAR = "controlify-3.0.1+lts+1.21.1-fabric.jar"


class BuildsFixture(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        patcher = patch.object(builds, "BUILDS_DIR", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        (self.root / VERSION).mkdir()
        self.jar = self._jar(JAR)
        (self.root / VERSION / "notes.txt").write_text("private")

    def _jar(self, name: str, text: str = "a") -> Path:
        path = self.root / VERSION / name
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("a.txt", text)
        return path

    def _get(self, path: str):
        return builds.handle_download(path, {})


class BuildsTests(BuildsFixture):
    def test_link_serves_the_file_until_it_is_replaced(self) -> None:
        link = builds.download_path(self.jar)
        self.assertNotIn("+", link)
        self.assertEqual(self._get(link).file_path, self.jar)
        self._jar(JAR, "a longer text")
        self.assertEqual(self._get(link).status, 404)
        self.assertEqual(self._get(builds.download_path(self.jar)).status, 200)

    def test_wrong_links_and_other_files_are_not_served(self) -> None:
        token = builds.file_token(self.jar)
        notes = self.root / VERSION / "notes.txt"
        for path in ("/builds/", f"/builds/{token}/", f"/builds/{'0' * 32}/{JAR}", f"/builds/ñ/{JAR}",
                     f"/builds/{token}/../{VERSION}/{JAR}", builds.download_path(notes)):
            self.assertEqual(self._get(path).status, 404, path)

    def test_only_uploaded_folders_are_versions(self) -> None:
        self.assertEqual(builds.versions(), [VERSION])
        self.assertEqual(builds.build_files(VERSION), [self.jar])
        for version in ("..", ".", "", f"../{self.root.name}/{VERSION}"):
            self.assertEqual(builds.build_files(version), [], version)

    async def _post(self, admin: bool = True, version: str = VERSION):
        settings = SimpleNamespace(discord_oauth_redirect_uri="https://downloads.example/beta-access/discord/callback")
        cog = builds.BuildsCog(SimpleNamespace(settings=settings))
        self.addCleanup(cog.cog_unload)
        ctx = SimpleNamespace(
            author=object(), respond=AsyncMock(), defer=AsyncMock(), followup=SimpleNamespace(send=AsyncMock()),
            channel=SimpleNamespace(send=AsyncMock(return_value=SimpleNamespace(jump_url="https://discord/1"))),
        )
        with patch.object(builds, "is_admin", return_value=admin):
            await builds.BuildsCog.post_build.callback(cog, ctx, version, None, "for testers")
        return ctx

    async def test_posts_one_button_per_file(self) -> None:
        ctx = await self._post()
        payload = str(ctx.channel.send.await_args.kwargs["view"].to_components())
        self.assertIn("for testers", payload)
        self.assertIn("https://downloads.example" + builds.download_path(self.jar), payload)
        self.assertNotIn("notes.txt", payload)

    async def test_refuses_non_admins_unknown_versions_and_half_uploads(self) -> None:
        self.assertFalse((await self._post(admin=False)).channel.send.await_count)
        self.assertFalse((await self._post(version="9.9")).channel.send.await_count)
        self.jar.write_bytes(self.jar.read_bytes()[:20])
        ctx = await self._post()
        self.assertFalse(ctx.channel.send.await_count)
        self.assertIn(JAR, ctx.followup.send.await_args.args[0])


CHANGES = """NEW:
- GodForms for every race
- NEW: this is a list item

**CHANGES:**
- You can now transform in Ki Clashes

## FIXES:
- Fixed multiple camera/lock-on issues

## Servers
- Back up first"""


class Upload:
    """A Discord attachment whose download is a local file."""

    def __init__(self, source: Path, name: str, size: int | None = None) -> None:
        self.id, self.filename, self.source, self.size = id(self), name, source, size or source.stat().st_size

    async def save(self, target: Path, *, chunksize: int) -> int:
        return Path(shutil.copy(self.source, target)).stat().st_size


class UpdateTests(BuildsFixture):
    def setUp(self) -> None:
        super().setUp()
        settings = SimpleNamespace(
            discord_oauth_redirect_uri="https://downloads.example/beta-access/discord/callback",
        )
        self.cog = builds.BuildsCog(SimpleNamespace(settings=settings, user=SimpleNamespace(id=99)))
        self.addCleanup(self.cog.cog_unload)
        self.sent = SimpleNamespace(jump_url="https://discord/1")
        self.channel = SimpleNamespace(send=AsyncMock(return_value=self.sent))

    async def _submit(self, files=(), changes=CHANGES, version="", posted=None, message=None):
        modal = SimpleNamespace(target=self.channel, message=message, posted=posted)
        interaction = SimpleNamespace(
            user=SimpleNamespace(id=7), guild=SimpleNamespace(icon=SimpleNamespace(url="https://cdn/icon.png")),
            followup=SimpleNamespace(send=AsyncMock()),
        )
        await self.cog.submit_update(interaction, modal, changes=changes, files=list(files), version=version)
        return interaction.followup.send.await_args

    async def _posted(self):
        """An update card as Discord hands it back."""
        await self._submit([Upload(self.jar, "dragonminez-fabric-3.0.0-alpha.5.jar")])
        message = sent_message(self.channel.send.await_args.kwargs["view"])
        message.author, message.jump_url = SimpleNamespace(id=99), "https://discord/1"
        message.edit.return_value = message
        return message

    def test_sections(self) -> None:
        sections = ui.parse_sections(CHANGES)
        self.assertEqual([s.title for s in sections], ["New", "Changes", "Fixes", "Servers"])
        self.assertIn("- NEW: this is a list item", sections[0].body)
        self.assertEqual(ui.parse_sections("just a line"), [ui.Section("", "just a line")])
        many = ui.parse_sections("\n".join(f"# Part {i}\n- a" for i in range(30)))
        self.assertEqual(len(many), ui.MAX_SECTIONS)
        self.assertIn("# Part 29", many[-1].body)

    def test_version_from_file_names(self) -> None:
        for name, version in {
            "dragonminez-fabric-3.0.0-alpha.4.jar": "3.0.0-alpha.4",
            "dragonminez-3.0.0-alpha.4.1-neoforge-with-mods.zip": "3.0.0-alpha.4.1",
            "dragonminez-1.21.1-3.0.0-beta.jar": "3.0.0-beta",
            "dragonminez-1.20.1-2.2.jar": "2.2",
            "dragonminez.jar": None,
        }.items():
            self.assertEqual(ui.version_from([name]), version, name)

    async def test_posts_the_changes_and_serves_the_files(self) -> None:
        name = "dragonminez-fabric-3.0.0-alpha.5.jar"
        answer = await self._submit([Upload(self.jar, name)])
        self.assertIn("https://discord/1", answer.args[0])
        view = self.channel.send.await_args.kwargs["view"]
        self.assertIn("DragonMineZ 3.0.0-alpha.5", text(view))
        self.assertIn("### ✨ New\n- GodForms", text(view))
        self.assertIn("### 📌 Servers", text(view))
        link = buttons(view)[0].url
        self.assertTrue(link.startswith("https://downloads.example/builds/"))
        self.assertEqual(self._get(link.removeprefix("https://downloads.example")).file_path,
                         self.root / "3.0.0-alpha.5" / name)
        self.assertFalse(self.channel.send.await_args.kwargs["allowed_mentions"].everyone)

    async def test_bad_uploads_leave_nothing_behind_and_give_the_text_back(self) -> None:
        broken = self.root / "broken.jar"
        broken.write_bytes(b"nope")
        good = Upload(self.jar, "dragonminez-3.1.jar")
        for files, version in (
            ([good, Upload(broken, "b.jar")], "3.1"),
            ([Upload(self.jar, "a.jar", size=5)], "3.1"),
            ([Upload(self.jar, "a.exe")], "3.1"),
            ([Upload(self.jar, "../a.jar")], "3.1"),
            ([good, good], "3.1"),
            ([Upload(self.jar, "a.jar")], ""),
            ([good], "../x"),
            ([good], ".."),
        ):
            answer = await self._submit(files, version=version)
            self.assertEqual(answer.kwargs["file"].fp.read().decode(), CHANGES)
        with patch.object(builds, "MIN_FREE_BYTES", 10**18):
            self.assertIn("free space", (await self._submit([good])).args[0])
        self.assertFalse(self.channel.send.await_count)
        self.assertEqual(builds.versions(), [VERSION])

    async def test_edit_keeps_the_files_and_the_byline(self) -> None:
        message = await self._posted()
        posted = ui.read_card(message)
        self.assertEqual([s.title for s in ui.parse_sections(posted.changes)], ["New", "Changes", "Fixes", "Servers"])
        await self._submit(changes=posted.changes + "\n- One more", posted=posted, message=message)
        view = message.edit.await_args.kwargs["view"]
        before = self.channel.send.await_args.kwargs["view"]
        self.assertIn("- One more", text(view))
        self.assertEqual(texts(view)[:4], texts(before)[:4])
        self.assertEqual([b.url for b in buttons(view)], [b.url for b in buttons(before)])

    async def test_edit_with_new_files_reads_their_version(self) -> None:
        message = await self._posted()
        posted = ui.read_card(message)
        await self._submit([Upload(self.jar, "dragonminez-3.0.0-alpha.6.jar")], posted=posted, message=message)
        view = message.edit.await_args.kwargs["view"]
        self.assertIn("DragonMineZ 3.0.0-alpha.6", text(view))
        self.assertIn("alpha.6.jar", buttons(view)[0].url)
        await self._submit([Upload(self.jar, "dragonminez.jar")], posted=posted, message=message)
        self.assertIn("DragonMineZ 3.0.0-alpha.5", text(message.edit.await_args.kwargs["view"]))

    async def test_a_full_card_fits_discords_limits(self) -> None:
        changes = "\n".join(f"KNOWN ISSUES\n{'x' * 390}" for _ in range(8))[: ui.CHANGES_MAX]
        lines = ui.file_lines([("n" * 200, 10**9, "")] * ui.MAX_UPLOADS)
        header = ui.header_text("9" * ui.VERSION_MAX, 10**19, 10**10)
        view = ui.update_card(header, changes, lines, [("n" * 200, "https://a")] * ui.MAX_UPLOADS, "https://i")
        self.assertLessEqual(len(text(view)), 4000)
        self.assertLessEqual(sum(1 for child in view.children for _ in walk(child)), 40)

    async def _command(self, admin: bool = True, edit: str | None = None, message=None):
        guild = SimpleNamespace(id=1)
        self.channel.fetch_message = AsyncMock(return_value=message)
        guild.get_channel_or_thread = lambda _id: self.channel
        if message:
            message.channel = self.channel
        ctx = SimpleNamespace(author=object(), guild=guild, channel=self.channel, respond=AsyncMock(), send_modal=AsyncMock())
        with patch.object(builds, "is_admin", return_value=admin):
            await builds.BuildsCog.post_update.callback(self.cog, ctx, None, edit)
        return ctx

    async def test_only_admins_get_the_form(self) -> None:
        self.assertFalse((await self._command(admin=False)).send_modal.await_count)
        modal = (await self._command()).send_modal.await_args.args[0]
        self.assertTrue(modal.files.required)
        self.assertFalse(modal.version.required)

    async def test_edit_opens_the_form_filled_in(self) -> None:
        message = await self._posted()
        modal = (await self._command(True, "https://discord.com/channels/1/2/3", message)).send_modal.await_args.args[0]
        self.assertIn("GodForms", modal.changes.value)
        self.assertFalse(modal.files.required)
        labels = modal.to_dict()["components"]
        self.assertTrue(all(len(label["label"]) <= 45 for label in labels))
        self.assertEqual([label["component"].get("required") for label in labels[1:]], [False, False])
        message.author = SimpleNamespace(id=5)
        for link in ("https://discord.com/channels/1/2/3", "https://discord.com/channels/9/2/3", "hello"):
            self.assertFalse((await self._command(True, link, message)).send_modal.await_count, link)


if __name__ == "__main__":
    unittest.main()

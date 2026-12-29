import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("DISCORD_TOKEN", "test")

from bulmaai.cogs import builds

VERSION = "3.0.0-alpha.4.1"
JAR = "controlify-3.0.1+lts+1.21.1-fabric.jar"


class BuildsTests(unittest.IsolatedAsyncioTestCase):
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


if __name__ == "__main__":
    unittest.main()

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bulmaai.cogs import patreon_announcements as ann
from bulmaai.cogs.patreon_whitelist_flow import PatreonWhitelistFlowCog

POST = {"id": "178373257", "attributes": {"title": "Forum 📔💬 ", "url": "/posts/forum-178373257", "is_public": True}}
PAGE = (
    '<meta property="og:image" content="https://www.patreon.com/teaser.png"/>'
    '<img data-tag="gallery-image" src="https://c10.example/post.png?a=1&amp;b=2"/>'
)


def _response(text="", content=b""):
    return SimpleNamespace(text=text, content=content, raise_for_status=lambda: None)


class PostImageTests(unittest.IsolatedAsyncioTestCase):
    async def test_gallery_image_is_attached_over_the_teaser(self) -> None:
        fetch = AsyncMock(side_effect=[_response(text=PAGE), _response(content=b"png")])
        with patch.object(ann, "request", fetch):
            image = await ann._fetch_post_image(POST)
        self.assertEqual(fetch.await_args_list[1].args[1], "https://c10.example/post.png?a=1&b=2")
        self.assertEqual(image.filename, ann.POST_IMAGE_NAME)

    async def test_page_without_image_gives_none(self) -> None:
        with patch.object(ann, "request", AsyncMock(return_value=_response(text="<html></html>"))):
            self.assertIsNone(await ann._fetch_post_image(POST))

    async def test_publish_webhook_runs_the_announcer(self) -> None:
        announcer = SimpleNamespace(poll_now=AsyncMock())
        bot = SimpleNamespace(settings=SimpleNamespace(patreon_webhook_secret="s"), get_cog=lambda name: announcer)
        cog = SimpleNamespace(bot=bot)
        with patch("bulmaai.cogs.patreon_whitelist_flow.verify_patreon_webhook_signature", return_value=True):
            response = await PatreonWhitelistFlowCog._handle_patreon_webhook(
                cog, b"{}", {"X-Patreon-Event": "posts:publish"}
            )
        self.assertEqual(response.status, 202)
        announcer.poll_now.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()

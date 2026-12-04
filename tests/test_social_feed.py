import asyncio
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("DISCORD_TOKEN", "dummy-discord-token")
os.environ.setdefault("ANTHROPIC_API_KEY", "dummy-anthropic-key")
os.environ.setdefault("GH_APP_PRIVATE_KEY_PEM", "dummy-github-key")

from bulmaai.cogs import social_feed
from bulmaai.cogs.social_feed import FeedEntry, SocialFeedCog, build_post_card, parse_feed
from v2_helpers import buttons, text

YOUTUBE = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/"
      xmlns="http://www.w3.org/2005/Atom">
 <title>DragonMineZ</title>
 <link rel="alternate" href="https://www.youtube.com/channel/UC1"/>
 <entry>
  <id>yt:video:new1</id>
  <title>Showcase &amp; trailer</title>
  <link rel="alternate" href="https://www.youtube.com/watch?v=new1"/>
  <media:group><media:thumbnail url="https://i.ytimg.com/vi/new1/hqdefault.jpg" width="480" height="360"/></media:group>
 </entry>
 <entry>
  <id>yt:video:old1</id>
  <title>Old video</title>
  <link rel="alternate" href="https://www.youtube.com/watch?v=old1"/>
 </entry>
</feed>"""

RSS_APP = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/">
 <channel>
  <title>DragonMineZ on X</title>
  <item>
   <title><![CDATA[New <b>form</b> coming soon!]]></title>
   <link>https://x.com/DragonMineZ/status/42</link>
   <guid isPermaLink="false">42</guid>
   <media:content medium="image" url="https://pbs.twimg.com/media/a.jpg"/>
  </item>
  <item>
   <title>video only</title>
   <link>https://www.tiktok.com/@dmz/video/7</link>
   <media:content medium="video" url="https://example.com/v.mp4"/>
  </item>
  <item><title>no link</title><link>javascript:alert(1)</link></item>
 </channel>
</rss>"""


def test_parses_youtube_atom():
    entries = parse_feed(YOUTUBE)
    assert [e.entry_id for e in entries] == ["yt:video:new1", "yt:video:old1"]
    assert entries[0].text == "Showcase & trailer"
    assert entries[0].image == "https://i.ytimg.com/vi/new1/hqdefault.jpg"
    assert entries[1].image is None


def test_parses_rss_strips_html_and_drops_bad_links():
    entries = parse_feed(RSS_APP)
    assert [e.link for e in entries] == ["https://x.com/DragonMineZ/status/42", "https://www.tiktok.com/@dmz/video/7"]
    assert entries[0].entry_id == "42"
    assert entries[0].text == "New form coming soon!"
    assert entries[0].image == "https://pbs.twimg.com/media/a.jpg"
    assert entries[1].entry_id == "https://www.tiktok.com/@dmz/video/7"
    assert entries[1].image is None


def test_card_names_platform_and_pings_role_only_when_set():
    async def check():
        entry = FeedEntry("1", "https://www.youtube.com/watch?v=1", "Hi *there*", None)
        pinged = build_post_card(entry, 55)
        assert text(pinged).startswith("<@&55> -# New on YouTube")
        assert "Hi \\*there\\*" in text(pinged)
        assert [(b.label, b.url) for b in buttons(pinged)] == [("Open on YouTube", entry.link)]
        assert "<@&" not in text(build_post_card(entry, None))

    asyncio.run(check())


def _cog(role_id=None):
    settings = SimpleNamespace(social_feed_role_id=role_id)
    return SocialFeedCog(SimpleNamespace(settings=settings))


def _run(cog, seen, body):
    channel = SimpleNamespace(send=AsyncMock())
    response = SimpleNamespace(text=body, raise_for_status=lambda: None)
    marked = []
    with patch.object(social_feed, "request", AsyncMock(return_value=response)), \
            patch.object(social_feed, "_seen_ids", AsyncMock(return_value=seen)), \
            patch.object(social_feed, "_mark_seen", AsyncMock(side_effect=lambda _url, ids: marked.extend(ids))):
        asyncio.run(cog._poll_feed("https://feed", channel))
    return channel.send, marked


def test_first_poll_seeds_without_posting():
    send, marked = _run(_cog(), set(), YOUTUBE)
    send.assert_not_called()
    assert marked == ["yt:video:new1", "yt:video:old1"]


def test_posts_only_new_entries_with_role_ping():
    send, marked = _run(_cog(role_id=55), {"yt:video:old1"}, YOUTUBE)
    assert send.await_count == 1
    mentions = send.await_args.kwargs["allowed_mentions"]
    assert [r.id for r in mentions.roles] == [55] and mentions.everyone is False and mentions.users is False
    assert marked == ["yt:video:new1"]


def test_caps_posts_per_poll_and_marks_the_rest():
    items = "".join(
        f"<item><title>p{i}</title><link>https://bsky.app/p/{i}</link><guid>{i}</guid></item>" for i in range(6)
    )
    send, marked = _run(_cog(), {"old"}, f"<rss><channel>{items}</channel></rss>")
    assert send.await_count == social_feed.MAX_POSTS_PER_POLL
    assert sorted(marked) == [str(i) for i in range(6)]
    posted = [text(call.kwargs["view"]) for call in send.await_args_list]
    assert "p2" in posted[0] and "p0" in posted[-1]

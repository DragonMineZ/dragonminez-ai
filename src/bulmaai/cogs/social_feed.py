import asyncio
import html
import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import urlparse

import discord
from discord.ext import tasks

from bulmaai.database.db import get_pool
from bulmaai.services.http import request
from bulmaai.ui.v2 import card, trim
from bulmaai.utils.lifecycle import ReloadableCog

logger = logging.getLogger(__name__)

ATOM = "{http://www.w3.org/2005/Atom}"
MEDIA = "{http://search.yahoo.com/mrss/}"
MAX_POSTS_PER_POLL = 3
PLATFORMS = {
    "youtube.com": ("YouTube", 0xFF0000),
    "youtu.be": ("YouTube", 0xFF0000),
    "bsky.app": ("Bluesky", 0x1185FE),
    "x.com": ("X", 0x000000),
    "twitter.com": ("X", 0x000000),
    "instagram.com": ("Instagram", 0xE1306C),
    "tiktok.com": ("TikTok", 0x25F4EE),
}
TAG_RE = re.compile(r"<[^>]+>")


@dataclass(slots=True, frozen=True)
class FeedEntry:
    entry_id: str
    link: str
    text: str
    image: str | None


def _web_url(value: str | None) -> str | None:
    value = (value or "").strip()
    return value if urlparse(value).scheme in ("http", "https") else None


def _plain(value: str | None) -> str:
    return " ".join(html.unescape(TAG_RE.sub(" ", value or "")).split())


def _image(node: ET.Element) -> str | None:
    for el in node.iter():
        if el.tag == f"{MEDIA}thumbnail":
            kind = "image"
        elif el.tag in (f"{MEDIA}content", "enclosure"):
            kind = el.get("medium") or el.get("type") or ""
        else:
            continue
        if kind.startswith("image") and (url := _web_url(el.get("url"))):
            return url
    return None


def _atom_link(node: ET.Element) -> str | None:
    links = node.findall(f"{ATOM}link")
    best = next((el for el in links if el.get("rel", "alternate") == "alternate"), links[0] if links else None)
    return None if best is None else best.get("href")


def parse_feed(text: str) -> list[FeedEntry]:
    """Entries of an RSS 2.0 or Atom feed, newest first as the feed lists them; entries without a web link are dropped."""
    entries = []
    for node in ET.fromstring(text).iter():
        if node.tag == "item":
            link = _web_url(node.findtext("link"))
            entry_id = (node.findtext("guid") or "").strip() or link
            body = node.findtext("title") or node.findtext("description")
        elif node.tag == f"{ATOM}entry":
            link = _web_url(_atom_link(node))
            entry_id = (node.findtext(f"{ATOM}id") or "").strip() or link
            body = node.findtext(f"{ATOM}title") or node.findtext(f"{ATOM}content")
        else:
            continue
        if link:
            entries.append(FeedEntry(entry_id, link, trim(_plain(body), 500), _image(node)))
    return entries


def platform(link: str) -> tuple[str, int]:
    host = (urlparse(link).hostname or "").removeprefix("www.").removeprefix("m.")
    return PLATFORMS.get(host, (host or "Social", 0x5865F2))


def build_post_card(entry: FeedEntry, role_id: int | None) -> discord.ui.DesignerView:
    name, color = platform(entry.link)
    ping = f"<@&{role_id}> " if role_id else ""
    return card(
        f"{ping}-# New on {name}\n{discord.utils.escape_markdown(entry.text) or entry.link}",
        discord.ui.MediaGallery(discord.MediaGalleryItem(entry.image)) if entry.image else None,
        color=color,
        buttons=[discord.ui.Button(label=f"Open on {name}", url=entry.link)],
    )


async def _seen_ids(feed_url: str) -> set[str]:
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT entry_id FROM social_feed_seen WHERE feed_url = $1", feed_url)
    return {row["entry_id"] for row in rows}


async def _mark_seen(feed_url: str, entry_ids: list[str]) -> None:
    if not entry_ids:
        return
    pool = await get_pool()
    async with pool.acquire() as conn:
        await conn.executemany(
            "INSERT INTO social_feed_seen (feed_url, entry_id) VALUES ($1, $2) ON CONFLICT DO NOTHING",
            [(feed_url, entry_id) for entry_id in entry_ids],
        )


class SocialFeedCog(ReloadableCog):
    """Reposts our social media posts (any RSS/Atom feed) into the social channel."""

    def __init__(self, bot: discord.Bot):
        self.bot = bot
        self._lock = asyncio.Lock()

    @property
    def settings(self):
        return self.bot.settings

    async def on_startup(self) -> None:
        if not self.poll.is_running():
            self.poll.start()

    async def on_shutdown(self) -> None:
        self.poll.cancel()

    @tasks.loop(minutes=10)
    async def poll(self) -> None:
        minutes = max(self.settings.social_feed_poll_minutes, 1)
        if self.poll.minutes != minutes:
            self.poll.change_interval(minutes=minutes)
        channel_id = self.settings.social_feed_channel_id
        if channel_id is None or not self.settings.social_feed_urls:
            return
        async with self._lock:
            channel = self.bot.get_channel(channel_id)
            if channel is None:
                logger.error("Social feed channel %s could not be resolved.", channel_id)
                return
            for feed_url in self.settings.social_feed_urls:
                try:
                    await self._poll_feed(feed_url, channel)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Social feed %s failed", feed_url)

    @poll.before_loop
    async def _before_poll(self) -> None:
        await self.bot.wait_until_ready()

    async def _poll_feed(self, feed_url: str, channel: discord.abc.Messageable) -> None:
        response = await request("GET", feed_url, timeout=20)
        response.raise_for_status()
        entries = parse_feed(response.text)
        seen = await _seen_ids(feed_url)
        new = [entry for entry in entries if entry.entry_id not in seen]
        if not seen:
            await _mark_seen(feed_url, [entry.entry_id for entry in new])
            logger.info("Seeded social feed %s with %s entries without posting.", feed_url, len(new))
            return
        await _mark_seen(feed_url, [entry.entry_id for entry in new[MAX_POSTS_PER_POLL:]])
        role_id = self.settings.social_feed_role_id
        mentions = discord.AllowedMentions(
            roles=[discord.Object(id=role_id)] if role_id else False, users=False, everyone=False,
        )
        for entry in reversed(new[:MAX_POSTS_PER_POLL]):
            await channel.send(view=build_post_card(entry, role_id), allowed_mentions=mentions)
            await _mark_seen(feed_url, [entry.entry_id])


def setup(bot: discord.Bot) -> None:
    bot.add_cog(SocialFeedCog(bot))

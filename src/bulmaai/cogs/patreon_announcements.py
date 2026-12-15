import asyncio
import html
import io
import logging
import re
from datetime import datetime, timezone
from time import monotonic
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import discord
from discord.ext import commands, tasks

from bulmaai.services import panel_logs, patreon_members
from bulmaai.services.http import request
from bulmaai.services.patreon_access import PatreonCreatorClient
from bulmaai.services.patreon_state import (
    get_patreon_campaign_state,
    upsert_patreon_campaign_state,
)
from bulmaai.ui.patreon_welcome import role_lost_card, welcome_card
from bulmaai.utils.i18n import user_language
from bulmaai.utils.lifecycle import ReloadableCog
from bulmaai.ui.v2 import card, head, trim

logger = logging.getLogger(__name__)

PATREON_API = "https://www.patreon.com/api/oauth2/v2"
PATREON_SITE = "https://www.patreon.com"
PATREON_COLOUR = discord.Colour.from_rgb(255, 85, 0)
PATREON_ICON = "https://c5.patreon.com/external/favicon/favicon-32x32.png"
PATREON_POST_PAGE_SIZE = 50
PATREON_POST_MAX_PAGES = 20
PATREON_POST_ID_RE = re.compile(r"(?<!\d)(\d{6,})(?!\d)")
PUBLIC_POST_DESCRIPTION_LIMIT = 3500
POST_IMAGE_NAME = "patreon-post.png"
# Patreon 403s unknown agents (a plain browser one too) and serves link-preview crawlers; this card is that preview.
POST_PAGE_USER_AGENT = "Mozilla/5.0 (compatible; Discordbot/2.0; +https://discordapp.com)"
# The API has no post image; the post page carries it. Gallery first (the clean picture), else Patreon's teaser card.
POST_PAGE_IMAGE_RES = (
    re.compile(r'<img data-tag="gallery-image" src="([^"]+)"'),
    re.compile(r'<meta property="og:image" content="([^"]+)"'),
)

PATREON_WELCOME_AUDIT_WINDOW_SECONDS = 30
PATREON_WELCOME_CACHE_SECONDS = 120

PATREON_WELCOME_CHANNEL_TITLE = "A new Patreon has joined!"
PATREON_WELCOME_CHANNEL_DESCRIPTION = (
    "{member} just received {role}. Welcome, and thank you for supporting DragonMineZ!"
)
PATREON_WELCOME_CHANNEL_FOOTER = "DragonMineZ"


def _parse_published_at(value: str | None) -> datetime | None:
    if not value:
        return None

    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _post_sort_key(post_data: dict) -> tuple[datetime, str]:
    attrs = post_data.get("attributes", {})
    published_at = _parse_published_at(attrs.get("published_at"))
    if published_at is None:
        published_at = datetime.min.replace(tzinfo=timezone.utc)
    return published_at, str(post_data.get("id", ""))


def _normalize_post_url(post_data: dict) -> str:
    attrs = post_data.get("attributes", {})
    post_id = str(post_data["id"])
    raw_url = (attrs.get("url") or "").strip()
    if raw_url:
        if raw_url.startswith(("http://", "https://")):
            return raw_url
        return urljoin(f"{PATREON_SITE}/", raw_url)
    return f"{PATREON_SITE}/posts/{post_id}"


def _strip_html(html: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", html, flags=re.I)
    text = re.sub(r"</p>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 3].rsplit(" ", 1)[0] + "..."


def _get_embed_data(attrs: dict) -> dict:
    embed_data = attrs.get("embed_data")
    return embed_data if isinstance(embed_data, dict) else {}


def _extract_embed_image_url(embed_data: dict) -> str | None:
    html_snippet = embed_data.get("html")
    if not html_snippet:
        return None

    match = re.search(r'src="([^"]+)"', html_snippet)
    if not match:
        return None

    iframe_src = html.unescape(match.group(1))
    if iframe_src.startswith("//"):
        iframe_src = "https:" + iframe_src

    image_values = parse_qs(urlparse(iframe_src).query).get("image")
    if not image_values:
        return None

    image_url = unquote(image_values[0])
    if image_url.startswith("//"):
        image_url = "https:" + image_url
    if image_url.startswith(("http://", "https://")):
        return image_url
    return None


async def _fetch_post_image(post_data: dict) -> discord.File | None:
    """The post's picture as an attachment (Patreon's image links are signed and expire), or None."""
    try:
        page = await request("GET", _normalize_post_url(post_data), headers={"User-Agent": POST_PAGE_USER_AGENT})
        page.raise_for_status()
        match = next((m for regex in POST_PAGE_IMAGE_RES if (m := regex.search(page.text))), None)
        if match is None:
            return None
        image = await request("GET", html.unescape(match.group(1)))
        image.raise_for_status()
    except Exception as exc:
        logger.info("No image for Patreon post %s: %s", post_data.get("id"), exc)
        return None
    return discord.File(io.BytesIO(image.content), filename=POST_IMAGE_NAME)


def _build_post_card(post_data: dict, *, is_public: bool, has_image_file: bool = False) -> discord.ui.DesignerView:
    attrs = post_data.get("attributes", {})
    title = discord.utils.escape_markdown((attrs.get("title") or "New Patreon Post").strip())
    url = _normalize_post_url(post_data)
    content_text = _strip_html(attrs.get("content") or "")
    embed_data = _get_embed_data(attrs)
    embed_subject = (embed_data.get("subject") or "").strip()
    embed_description = (embed_data.get("description") or "").strip()
    embed_provider = (embed_data.get("provider") or "").strip()

    if is_public:
        description = content_text or embed_description or "A new public Patreon post is live."
        if content_text and embed_description and embed_description not in content_text:
            description = f"{content_text}\n\n{embed_description}"
        description = _truncate(description, PUBLIC_POST_DESCRIPTION_LIMIT)
        visibility = "🌍 Public, everyone can read it"
    else:
        description = "A new Patreon post is live! Open it to see what it's about, or join the Patreon to read the whole post."
        visibility = "🔒 Patrons only"

    top = f"-# New Patreon post · {visibility}\n## {title}"
    media = None
    if is_public and (embed_subject or embed_provider):
        media = "🎬 " + " · ".join(part for part in (embed_subject or "Embedded media", embed_provider) if part)
    image_url = f"attachment://{POST_IMAGE_NAME}" if has_image_file else (
        _extract_embed_image_url(embed_data) if is_public else None
    )
    footer = "Patreon · DragonMineZ"
    if published_at := _parse_published_at(attrs.get("published_at")):
        footer += f" · {discord.utils.format_dt(published_at, 'f')}"
    return card(
        head(top, PATREON_ICON),
        description,
        trim(media, 300) if media else None,
        discord.ui.MediaGallery(discord.MediaGalleryItem(image_url)) if image_url else None,
        f"-# {footer}",
        color=PATREON_COLOUR,
        buttons=_build_post_buttons(post_data),
    )


def _build_post_buttons(post_data: dict) -> list[discord.ui.Button]:
    attrs = post_data.get("attributes", {})
    url = _normalize_post_url(post_data)
    if not url:
        return []

    buttons = [discord.ui.Button(label="Open on Patreon", url=url)]

    if attrs.get("is_public"):
        embed_url = (attrs.get("embed_url") or "").strip()
        if embed_url and embed_url.startswith(("http://", "https://")) and embed_url != url:
            provider = (_get_embed_data(attrs).get("provider") or "").strip()
            label = f"Open {provider}" if provider else "Open Embedded Media"
            buttons.append(discord.ui.Button(label=_truncate(label, 80), url=embed_url))

    return buttons


def _render_welcome_text(template: str, *, member: discord.Member, role: discord.Role) -> str:
    replacements = {
        "{member}": member.mention,
        "{member_name}": member.display_name,
        "{role}": role.mention,
        "{role_name}": role.name,
        "{server_name}": member.guild.name,
    }
    rendered = template
    for placeholder, value in replacements.items():
        rendered = rendered.replace(placeholder, value)
    return rendered


def _build_channel_welcome_card(*, member: discord.Member, role: discord.Role) -> discord.ui.DesignerView:
    title = _render_welcome_text(PATREON_WELCOME_CHANNEL_TITLE, member=member, role=role)
    description = _render_welcome_text(PATREON_WELCOME_CHANNEL_DESCRIPTION, member=member, role=role)
    footer = _render_welcome_text(PATREON_WELCOME_CHANNEL_FOOTER, member=member, role=role)
    return card(
        head(f"## 🎉 {title}\n{description}", member.display_avatar.url),
        f"-# {footer}" if footer else None,
        color=PATREON_COLOUR,
    )


def classify_tier_change(before_roles, after_roles, settings) -> tuple[str, str | None, str | None] | None:
    """(kind, old tier, new tier) for a tier role change: new / upgrade / downgrade / removed; None when the tier
    didn't change."""
    old = patreon_members.role_tier(before_roles, settings)
    new = patreon_members.role_tier(after_roles, settings)
    if old == new:
        return None
    if new is None:
        return "removed", old, None
    if old is None:
        return "new", None, new
    order = patreon_members.TIER_ORDER
    return ("upgrade" if order.index(new) > order.index(old) else "downgrade"), old, new


def _tier_role(roles, tier: str | None, settings):
    """The member's role for this tier, if they hold it."""
    ids = {role_id for role_id, key in patreon_members.tier_roles(settings).items() if key == tier}
    return next((role for role in roles if getattr(role, "id", None) in ids), None)


class PatreonAnnouncementsCog(ReloadableCog):
    """Polls Patreon for new posts and announces them in Discord."""

    def __init__(self, bot: discord.Bot):
        self.bot = bot
        self.token = self.settings.PATREON_CREATOR_TOKEN
        self.campaign_id = self.settings.PATREON_CAMPAIGN_ID
        self.channel_id = self.settings.patreon_announcement_channel_id
        self._poll_lock = asyncio.Lock()
        self._recent_welcome_events: dict[tuple[int, tuple[int, ...]], float] = {}

    @property
    def settings(self):
        return self.bot.settings

    def _cleanup_recent_welcome_events(self) -> None:
        now = monotonic()
        for key, timestamp in list(self._recent_welcome_events.items()):
            if now - timestamp > PATREON_WELCOME_CACHE_SECONDS:
                self._recent_welcome_events.pop(key, None)

    def _is_recent_welcome_event(self, member_id: int, roles: list[discord.Role]) -> bool:
        self._cleanup_recent_welcome_events()
        role_ids = tuple(sorted(role.id for role in roles))
        return (member_id, role_ids) in self._recent_welcome_events

    def _mark_recent_welcome_event(self, member_id: int, roles: list[discord.Role]) -> None:
        role_ids = tuple(sorted(role.id for role in roles))
        self._recent_welcome_events[(member_id, role_ids)] = monotonic()

    async def _resolve_channel(self, channel_id: int | None) -> discord.abc.Messageable | None:
        if channel_id is None:
            return None

        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except Exception:
                logger.exception("Failed to fetch Patreon channel %s", channel_id)
                return None

        return channel if hasattr(channel, "send") else None

    async def _find_patreon_role_update(
        self,
        member: discord.Member,
    ) -> discord.AuditLogEntry | None:
        patreon_bot_user_id = self.bot.settings.patreon_bot_user_id
        if patreon_bot_user_id is None:
            return None

        for attempt in range(3):
            try:
                async for entry in member.guild.audit_logs(
                    limit=6,
                    action=discord.AuditLogAction.member_role_update,
                ):
                    if getattr(entry.target, "id", None) != member.id:
                        continue
                    if getattr(entry.user, "id", None) != patreon_bot_user_id:
                        continue
                    age_seconds = (datetime.now(timezone.utc) - entry.created_at).total_seconds()
                    if age_seconds <= PATREON_WELCOME_AUDIT_WINDOW_SECONDS:
                        return entry
            except discord.Forbidden:
                logger.warning("Missing permission to read audit logs for Patreon welcome detection.")
                return None
            except Exception:
                logger.exception("Failed to inspect audit logs for Patreon welcome detection.")
                return None

            if attempt < 2:
                await asyncio.sleep(1)

        return None

    async def _send_patreon_welcome(self, member: discord.Member, role: discord.Role, *, tier: str, kind: str) -> None:
        settings = self.bot.settings
        if kind in ("new", "upgrade"):
            welcome_channel = await self._resolve_channel(settings.patreon_welcome_channel_id)
            if welcome_channel is not None:
                await welcome_channel.send(
                    view=_build_channel_welcome_card(member=member, role=role),
                    allowed_mentions=discord.AllowedMentions.none(),
                )

        language = user_language(member, settings, client=self.bot)
        patron_chat_id = settings.patreon_onboarding_fallback_channel_id

        def onboarding(*, mention: bool = False) -> discord.ui.DesignerView:
            return welcome_card(
                member=member,
                role=role,
                tier=tier,
                kind=kind,
                language=language,
                chat_channel_id=patron_chat_id,
                downloads_channel_id=settings.dev_jar_download_channel_id,
                mention=mention,
            )

        try:
            await member.send(view=onboarding(), allowed_mentions=discord.AllowedMentions.none())
            return
        except discord.Forbidden:
            logger.info("Could not DM Patreon welcome message to user %s", member.id)
        except Exception:
            logger.exception("Failed to DM Patreon welcome message to user %s", member.id)
        fallback = await self._resolve_channel(settings.patreon_welcome_channel_id)
        if fallback is None:
            return
        try:
            # DMs closed: the guide goes in the welcome channel instead, saying why and pinging only this member.
            await fallback.send(
                view=onboarding(mention=True),
                allowed_mentions=discord.AllowedMentions(users=[member], everyone=False, roles=False),
            )
        except Exception:
            logger.exception("Failed to post Patreon onboarding fallback for user %s", member.id)

    async def _check_lost_role(self, member: discord.Member, role: discord.Role, tier: str | None) -> None:
        """The Patreon bot took the last tier role. If Patreon itself still says active and paid, it's their sync
        glitch: DM the member the fix and note it for staff. Never gives the role back (no role changes before our bot
        manages them)."""
        settings = self.bot.settings
        member_row = await patreon_members.lookup(member.id, settings)
        if member_row is None:
            return
        if patreon_members.is_test_user(member.id, settings):
            status, charge, tiers = member_row.patron_status, member_row.last_charge_status, member_row.tier_ids
        else:
            if not settings.PATREON_CREATOR_TOKEN:
                return
            client = PatreonCreatorClient(creator_token=settings.PATREON_CREATOR_TOKEN, campaign_id=settings.PATREON_CAMPAIGN_ID)
            try:
                details = await client.fetch_member_details(member_row.member_id)
            except Exception as exc:
                logger.info("Patreon live check failed after role loss for %s: %s", member.id, exc)
                return
            status, charge, tiers = details.patron_status, details.last_charge_status, details.tier_ids
        if not tiers or not patreon_members.pays(status, charge):
            return  # a real lapse; the whitelist flow handles it
        language = user_language(member, settings, client=self.bot)
        delivered = True
        try:
            await member.send(
                view=role_lost_card(role=role, tier=tier or "", language=language),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except Exception as exc:
            delivered = False
            logger.info("Could not DM role-loss notice to %s: %s", member.id, exc)
        await panel_logs.record(
            "patreon",
            f"Patreon removed {role.name} from a paying patron",
            f"<@{member.id}> lost {role.name}; Patreon says {status}, last charge {charge}. "
            f"{'DMed the fix' if delivered else 'DMs closed'}.",
            user_id=member.id,
        )

    def _start_polling_if_configured(self) -> None:
        if self.poll_patreon.is_running():
            return
        if not self.token or not self.campaign_id:
            logger.warning(
                "Patreon credentials missing; PatreonAnnouncementsCog will not poll."
            )
            return
        if self.channel_id is None:
            logger.warning(
                "Patreon announcement channel missing; PatreonAnnouncementsCog will not poll."
            )
            return

        self.poll_patreon.start()
        logger.info("Patreon polling fallback started (hourly; the posts:publish webhook is the fast path).")

    async def on_startup(self) -> None:
        self._start_polling_if_configured()

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        if after.bot or before.roles == after.roles:
            return
        settings = self.bot.settings
        change = classify_tier_change(before.roles, after.roles, settings)
        if change is None:
            return
        kind, old, new = change
        changed_roles = [role for role in (*before.roles, *after.roles) if (role in before.roles) != (role in after.roles)]
        if self._is_recent_welcome_event(after.id, changed_roles):
            return

        audit_entry = await self._find_patreon_role_update(after)
        if audit_entry is None:
            return  # only the Patreon bot's changes; staff edits stay quiet

        self._mark_recent_welcome_event(after.id, changed_roles)
        if kind == "removed":
            await self._check_lost_role(after, _tier_role(before.roles, old, settings), old)
            return
        await self._send_patreon_welcome(after, _tier_role(after.roles, new, settings), tier=new, kind=kind)

    async def on_shutdown(self) -> None:
        self.poll_patreon.cancel()

    async def poll_now(self) -> None:
        """Announce any new posts now; the posts:publish webhook calls this."""
        if not self.token or not self.campaign_id or self.channel_id is None:
            return
        async with self._poll_lock:
            await self._poll_once()

    # ponytail: hourly safety net for missed or paused webhooks; the webhook does the real-time work.
    @tasks.loop(hours=1)
    async def poll_patreon(self) -> None:
        try:
            await self.poll_now()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Failed to poll Patreon posts")

    @poll_patreon.before_loop
    async def _before_poll(self) -> None:
        await self.bot.wait_until_ready()

    async def _poll_once(self) -> None:
        posts = await self._fetch_recent_posts()
        if not posts:
            return

        posts.sort(key=_post_sort_key)
        newest_post = posts[-1]
        newest_post_id = str(newest_post["id"])
        state = await get_patreon_campaign_state(self.campaign_id)
        last_id = state.last_processed_post_id if state is not None else None

        if not last_id:
            logger.info("First Patreon run; seeding last_post_id with %s", newest_post_id)
            await self._store_latest_post(newest_post)
            return

        try:
            last_seen_index = next(
                index for index, post in enumerate(posts) if str(post["id"]) == last_id
            )
        except StopIteration:
            logger.warning(
                "Stored Patreon post id %s was not found in fetched results; reseeding with %s.",
                last_id,
                newest_post_id,
            )
            await self._store_latest_post(newest_post)
            return

        new_posts = posts[last_seen_index + 1:]
        if not new_posts:
            return

        channel = await self._resolve_target_channel()
        if channel is None:
            logger.error(
                "Patreon announcement channel %s could not be resolved.",
                self.channel_id,
            )
            return

        for post in new_posts:
            await self._announce_post_to_channel(channel, post)

        await self._store_latest_post(newest_post)

    async def _resolve_target_channel(self) -> discord.abc.Messageable | None:
        if self.channel_id is None:
            return None

        channel = self.bot.get_channel(self.channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(self.channel_id)
            except Exception:
                logger.exception(
                    "Failed to fetch Patreon announcement channel %s",
                    self.channel_id,
                )
                return None

        return channel if hasattr(channel, "send") else None

    async def _fetch_recent_posts(self) -> list[dict]:
        """Return the campaign posts fetched through cursor pagination."""
        url = f"{PATREON_API}/campaigns/{self.campaign_id}/posts"
        headers = {"Authorization": f"Bearer {self.token}"}
        params = {
            "fields[post]": "title,url,published_at,is_public,content,embed_url,embed_data",
            "page[count]": str(PATREON_POST_PAGE_SIZE),
        }

        posts: list[dict] = []
        cursor: str | None = None
        page_count = 0

        while page_count < PATREON_POST_MAX_PAGES:
            page_params = dict(params)
            if cursor:
                page_params["page[cursor]"] = cursor

            resp = await request("GET", url, headers=headers, params=page_params)
            resp.raise_for_status()

            payload = resp.json()
            posts.extend(payload.get("data", []))

            pagination = (payload.get("meta") or {}).get("pagination") or {}
            cursors = pagination.get("cursors") or {}
            cursor = cursors.get("next")
            page_count += 1

            if not cursor:
                break

        if cursor:
            logger.warning(
                "Patreon post fetch stopped after %s pages; older posts were truncated.",
                PATREON_POST_MAX_PAGES,
            )

        return posts

    async def _fetch_post_by_id(self, post_id: str) -> dict:
        url = f"{PATREON_API}/posts/{post_id}"
        headers = {"Authorization": f"Bearer {self.token}"}
        params = {
            "fields[post]": "title,url,published_at,is_public,content,embed_url,embed_data",
        }

        resp = await request("GET", url, headers=headers, params=params)
        resp.raise_for_status()
        payload = resp.json()
        return payload["data"]

    async def _resolve_announcement_channel(self) -> discord.abc.Messageable | None:
        return await self._resolve_target_channel()

    async def _announce_post_to_channel(
        self,
        channel: discord.abc.Messageable,
        post_data: dict,
    ) -> None:
        attrs = post_data.get("attributes", {})
        is_public = bool(attrs.get("is_public"))
        image = await _fetch_post_image(post_data) if is_public else None
        # V2 messages have no content (and no link preview); the card's button links the post.
        await channel.send(
            view=_build_post_card(post_data, is_public=is_public, has_image_file=image is not None),
            files=[image] if image else [],
            allowed_mentions=discord.AllowedMentions.none(),
        )
        logger.info("Announced Patreon post %s: %s", post_data["id"], attrs.get("title"))

    async def _store_latest_post(self, post_data: dict) -> None:
        attrs = post_data.get("attributes", {})
        await upsert_patreon_campaign_state(
            campaign_id=self.campaign_id,
            post_id=str(post_data["id"]),
            post_title=attrs.get("title"),
            post_url=_normalize_post_url(post_data),
            published_at=_parse_published_at(attrs.get("published_at")),
        )

    async def _update_state_if_newer(self, post_data: dict) -> bool:
        current_state = await get_patreon_campaign_state(self.campaign_id)
        if current_state is None or current_state.last_processed_post_id is None:
            await self._store_latest_post(post_data)
            return True

        current_time = current_state.last_processed_at or datetime.min.replace(tzinfo=timezone.utc)
        post_time = _parse_published_at((post_data.get("attributes") or {}).get("published_at"))
        if post_time is None:
            post_time = datetime.min.replace(tzinfo=timezone.utc)

        current_key = (current_time, str(current_state.last_processed_post_id))
        post_key = (post_time, str(post_data["id"]))
        if post_key >= current_key:
            await self._store_latest_post(post_data)
            return True
        return False


def setup(bot: discord.Bot) -> None:
    bot.add_cog(PatreonAnnouncementsCog(bot))

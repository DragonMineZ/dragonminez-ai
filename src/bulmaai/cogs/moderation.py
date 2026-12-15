import asyncio
import io
import logging
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import timedelta

import discord
from discord.ext import commands, tasks

from bulmaai.config import Settings
from bulmaai.services import ai_budget, automod_hits, mod_actions, mod_cases, scam_images
from bulmaai.services.mod_actions import ModActionError
from bulmaai.services.phishdestroy import PhishDestroyClient, PhishDestroyUnavailable, PhishDestroyVerdict
from bulmaai.services.moderation import (
    AttachmentInfo,
    DomainClassification,
    MessageSignal,
    ModerationAction,
    ModerationConfig,
    ModerationDecision,
    ModerationState,
    classify_domain,
    defang_domain,
    ImagePost,
    confirm_image_burst,
    evaluate_message,
    extract_image_attachments,
    extract_urls,
    is_clickable,
    apply_rule_action,
    exempt_filters,
    image_signature,
    parse_filter_rules,
    without_filters,
)
from bulmaai.services.ai_guard import defang
from bulmaai.ui.mod_cards import ALERT_HANDLED_ID, ALERT_SUMMARY_ID, alert_card, quote_block
from bulmaai.ui.mod_views import quick_action_buttons
from bulmaai.utils.forwards import full_attachments, full_content
from bulmaai.utils.lifecycle import ReloadableCog
from bulmaai.utils.i18n import t, table, user_language
from bulmaai.utils.permissions import is_admin, is_staff


log = logging.getLogger(__name__)

# ponytail: in-memory incidents; a restart mid-raid just opens a fresh one.
INCIDENT_TTL_SECONDS = 300
PHISHDESTROY_MAX_LOOKUPS_PER_MESSAGE = 8
REPEAT_OFFENSE_TIMEOUT_HITS = 3
# everyone_ping stays delete-only for a first innocent "@everyone help"; the 3rd try in 10 minutes is a warn.
# ponytail: in-memory window like the other rate filters, a restart resets the count.
EVERYONE_PING_WARN_TRIES = 3
EVERYONE_PING_WARN_WINDOW_SECONDS = 600
LOG_UPDATE_DEBOUNCE_SECONDS = 5
# ponytail: fixed settle delay; move to Settings if mods want to tune it.
IMAGE_BURST_CONFIRM_SECONDS = 8
IMAGE_BURST_REASON = "image burst"
SCAM_AI_REASON = "scam_image_ai"
SCAM_AI_MIN_CONFIDENCE = 0.5  # flagged: alert + 🗑️/✅ reactions for staff, so near-misses get reviewed and taught
SCAM_AI_AUTO_CONFIDENCE = 0.8  # deleted and learned straight away
# ponytail: in-memory cap on AI image reads per member, so one flood can't drain the AI budget.
SCAM_AI_PER_USER = 3
SCAM_AI_WINDOW_SECONDS = 600
# Hijacked accounts post 2-4 scam screenshots captioned "Bro," or nothing, so older members' posts of that shape are
# read too. ponytail: fixed word cap; raise it if scammers start writing captions.
SCAM_SHAPE_MAX_WORDS = 5
# A scam being deleted whose images this author also posted in another channel is a hijacked account spraying.
SCAM_SPRAY_CHANNELS = 2
# A scam spray is a hijacked account: it is softbanned after a DM telling the owner how to recover it and rejoin;
# when the DM can't be delivered it is banned outright.
SCAM_REASONS = frozenset({"scam_image", SCAM_AI_REASON})
SCAM_INVITE_MAX_AGE_SECONDS = 7 * 86400
SCAM_DM = table({
    "en": {"body": (
        "### Your account was removed from **{guild}**\n"
        "It posted scam images, so it was most likely hijacked. We kicked it and removed its recent messages.\n"
        "**To recover it:** change your password, turn on two-factor authentication, and in User Settings → Devices "
        "log out of every device you don't recognize. If you can't get back in, go to https://dis.gd/support.\n"
        "We hope you get your account back soon. Once it's safe, you're welcome back: {invite}"
    )},
    "es": {"body": (
        "### Tu cuenta fue removida de **{guild}**\n"
        "Publicó imágenes de estafa, así que lo más probable es que la hayan hackeado. La expulsamos y borramos sus "
        "mensajes recientes.\n"
        "**Para recuperarla:** cambia tu contraseña, activa la autenticación en dos pasos y en Ajustes de usuario → "
        "Dispositivos cierra sesión en todos los que no reconozcas. Si no puedes entrar, ve a https://dis.gd/support.\n"
        "Esperamos que recuperes tu cuenta pronto. Cuando esté segura, puedes volver: {invite}"
    )},
    "pt": {"body": (
        "### Sua conta foi removida de **{guild}**\n"
        "Ela postou imagens de golpe, então provavelmente foi hackeada. Nós a expulsamos e apagamos as mensagens "
        "recentes dela.\n"
        "**Para recuperá-la:** troque sua senha, ative a autenticação em dois fatores e em Configurações de usuário → "
        "Dispositivos saia de todos os que você não reconhece. Se não conseguir entrar, acesse https://dis.gd/support.\n"
        "Esperamos que você recupere sua conta logo. Quando estiver segura, pode voltar: {invite}"
    )},
})
# ponytail: fixed 10-minute timeout for a human escalated by repeated content-filter hits;
# spam-bot-shaped incidents (image/link burst, cross-channel duplicate_spam) keep the long one.
HUMAN_ESCALATION_TIMEOUT_SECONDS = 600
_HUMAN_SHAPED_REASONS = frozenset(
    {"excessive_emoji", "wall_of_text", "zalgo", "fast_messages", "duplicate_spam"}
)
_SEVERITY = {
    ModerationAction.ALLOW: 0,
    ModerationAction.ALERT: 1,
    ModerationAction.DELETE: 2,
    ModerationAction.TIMEOUT: 3,
}
# One warn strike per incident, on the first hit, for reasons that are clearly one person's fault
# (not a shared/compromised-account spam shape).
_WARN_REASONS = frozenset({"banned_word", "mass_mention", "blocked_domain", "discord_invite"})
_READABLE_REASONS = {
    "banned_word": "a banned word",
    "mass_mention": "mass mentions",
    "everyone_ping": "repeated `@everyone`/`@here` pings",
    "blocked_domain": "a blocked link",
    "discord_invite": "a Discord invite link",
}
_NOTICE_TEXT = {
    "excessive_emoji": "please use fewer emoji.",
    "wall_of_text": "please avoid walls of text.",
    "zalgo": "please avoid glitch/zalgo text.",
    "fast_messages": "please slow down.",
    "banned_word": "that word isn't allowed here.",
    "mass_mention": "please avoid mass-mentioning members.",
    "everyone_ping": "you can't ping `@everyone`/`@here` here.",
}


def scam_check_applies(decision: ModerationDecision, *, enforcing: bool) -> bool:
    """A known scam image outranks an ALLOW and, once enforcing, shouldn't wait out the image-burst settle
    delay. In shadow mode a match only alerts, so it must never replace a burst's timeout."""
    return (
        decision.action is ModerationAction.ALLOW
        or (enforcing and decision.reason == IMAGE_BURST_REASON)
    )


def edit_added_files(before: discord.Message | None, after: discord.Message, *, max_age: float) -> bool:
    """Discord's API (not its client) can append files to an edit: hijacked accounts send "." and edit the scam
    screenshots in. Without the cached original there's nothing to diff, so a message that was edited, holds files
    and is younger than `max_age` seconds counts; an embed-only update of a never-edited message has no edited_at,
    and an old message being touched up (typo, alt text, pin) is left alone.
    ponytail: an uncached edit after max_age slips through; widen max_age if spammers start waiting."""
    if before is not None:
        return bool({a.id for a in after.attachments} - {a.id for a in before.attachments})
    young = discord.utils.utcnow() - after.created_at <= timedelta(seconds=max_age)
    return bool(after.attachments) and after.edited_at is not None and young


def scam_spray(decision: ModerationDecision, channels: int, *, burst: bool = False) -> ModerationDecision:
    """A scam being deleted whose images went to SCAM_SPRAY_CHANNELS+ channels (a hijacked account) or that came in
    an image burst escalates to TIMEOUT, which _apply_decision turns into a softban (or a ban without a DM) for
    scam reasons. Alerts (shadow mode, unsure AI reads) stay alerts."""
    if decision.action is not ModerationAction.DELETE:
        return decision
    if burst:
        return replace(decision, action=ModerationAction.TIMEOUT, details=f"{decision.details}, in an image burst")
    if channels >= SCAM_SPRAY_CHANNELS:
        return replace(decision, action=ModerationAction.TIMEOUT, details=f"{decision.details}, posted in {channels} channels")
    return decision


def scam_shaped(image_count: int, text: str) -> bool:
    return image_count >= 2 and len(text.split()) <= SCAM_SHAPE_MAX_WORDS


@dataclass
class _Incident:
    """One alert per offender per wave; follow-ups are enforced quietly and folded in."""

    decision: ModerationDecision
    first_message: discord.Message
    hits: int = 0
    delete_hits: int = 0
    revision: int = 0
    deleted: int = 0
    removed: set[int] = field(default_factory=set)  # ids of every message taken down: deletes and purge alike
    images: int = 0  # image attachments across the flagged messages
    last_hit: float = 0.0
    channel_ids: set[int] = field(default_factory=set)
    timeout_attempted: bool = False
    timeout_status: str = ""
    timed_out: bool = False
    notice_sent: bool = False
    log_message: discord.Message | None = None
    update_task: asyncio.Task | None = None
    hit_id: int | None = None
    # Images taught to "Delete & learn" so far; merged into on every update_hit(image_hashes=...) call.
    image_hashes: tuple[int, ...] = field(default_factory=tuple)
    auto_learned: int = 0  # image-burst timeouts learn their images automatically
    snapshot: str | None = None  # user line, computed once when the alert is sent and reused by re-renders
    quote: str | None = None  # the first flagged message's text, captured before it gets deleted


class ModerationCog(ReloadableCog):
    """MVP anti-spam and harmful-link guardrail."""

    def __init__(self, bot: discord.Bot):
        self.bot = bot
        self._state = ModerationState()
        # (guild_id, author_id) -> {channel_id: last_message_monotonic} so a
        # burst purge can clean every channel the spammer recently posted in.
        self._recent_message_channels: dict[tuple[int, int], dict[int, float]] = {}
        self._incidents: dict[tuple[int, int], _Incident] = {}
        self._everyone_ping_events: dict[tuple[int, int], list[float]] = defaultdict(list)
        self._recent_images: dict[tuple[int, int], dict[int, ImagePost]] = {}
        self._pending_image_bursts: dict[tuple[int, int], list[discord.Message]] = {}
        self._scam_ai_reads: dict[int, list[float]] = {}
        self._scam_ai_tasks: set[asyncio.Task] = set()
        settings = self._settings()
        self._phishdestroy: PhishDestroyClient | None = None
        self._phishdestroy_down = False
        if settings.phishdestroy_enabled:
            self._phishdestroy = PhishDestroyClient(
                base_url=settings.phishdestroy_api_base_url,
                timeout_seconds=settings.phishdestroy_timeout_seconds,
                safe_ttl_seconds=settings.phishdestroy_safe_ttl_seconds,
                threat_ttl_seconds=settings.phishdestroy_threat_ttl_seconds,
            )

    def _settings(self) -> Settings:
        return self.bot.settings

    def _filters_off(self, message: discord.Message | None = None) -> frozenset[str]:
        """Filters switched off in the panel, plus those this message's channel or author is exempt from."""
        settings = self._settings()
        off = set(settings.moderation_disabled_filters)
        if message is not None:
            channel = message.channel
            places = {channel.id, getattr(channel, "parent_id", None), getattr(channel, "category_id", None)}
            roles = {role.id for role in getattr(message.author, "roles", [])}
            off.update(exempt_filters(parse_filter_rules(settings.moderation_filter_rules), places, roles))
        return frozenset(off)

    def _decision_config(self, off: frozenset[str] | None = None) -> ModerationConfig:
        settings = self._settings()
        config = ModerationConfig(
            blocked_domains=tuple(settings.moderation_blocked_domains),
            allowed_domains=tuple(settings.moderation_allowed_domains),
            block_discord_invites=settings.moderation_block_discord_invites,
            image_burst_count=settings.moderation_image_burst_count,
            image_burst_window_seconds=settings.moderation_image_burst_window_seconds,
            image_burst_min_messages=settings.moderation_image_burst_min_messages,
            link_burst_count=settings.moderation_link_burst_count,
            link_burst_window_seconds=settings.moderation_link_burst_window_seconds,
            banned_words=tuple(settings.moderation_banned_words),
            mass_mention_limit=settings.moderation_mass_mention_limit,
            block_everyone_ping=settings.moderation_block_everyone_ping,
            duplicate_count=settings.moderation_duplicate_count,
            duplicate_window_seconds=settings.moderation_duplicate_window_seconds,
            fast_message_count=settings.moderation_fast_message_count,
            fast_message_window_seconds=settings.moderation_fast_message_window_seconds,
            emoji_limit=settings.moderation_emoji_limit,
            newline_limit=settings.moderation_newline_limit,
            zalgo_enabled=settings.moderation_zalgo_enabled,
        )
        return without_filters(config, sorted(self._filters_off() if off is None else off))

    def _phishdestroy_action(self) -> ModerationAction:
        value = self._settings().phishdestroy_action.lower().strip()
        if value == ModerationAction.DELETE.value:
            return ModerationAction.DELETE
        return ModerationAction.ALERT

    def _is_exempt(self, member: discord.Member, channel_id: int) -> bool:
        settings = self._settings()
        if channel_id in set(settings.moderation_excluded_channel_ids):
            return True
        if is_admin(member) or is_staff(member, settings=settings):
            return True
        exempt_roles = {int(role_id) for role_id in settings.moderation_exempt_role_ids}
        return any(role.id in exempt_roles for role in getattr(member, "roles", []))

    @staticmethod
    def _message_signal(message: discord.Message) -> MessageSignal | None:
        if not message.guild or not isinstance(message.author, discord.Member):
            return None
        # A forward's text and files live in snapshots, not content/attachments; check them like the member's own.
        content = full_content(message)
        attachments = full_attachments(message)
        return MessageSignal(
            guild_id=message.guild.id,
            channel_id=message.channel.id,
            author_id=message.author.id,
            content=content,
            mention_count=len(set(message.raw_mentions)) + len(set(message.raw_role_mentions)),
            can_mention_everyone=bool(
                getattr(message.author.guild_permissions, "mention_everyone", False)
            ),
            attachments=tuple(
                AttachmentInfo(
                    filename=attachment.filename,
                    content_type=attachment.content_type,
                    url=attachment.url,
                    size=attachment.size,
                    width=getattr(attachment, "width", None),
                    height=getattr(attachment, "height", None),
                )
                for attachment in attachments
            ),
        )

    async def _resolve_log_channel(self) -> discord.abc.Messageable | None:
        settings = self._settings()
        channel_id = settings.moderation_log_channel_id
        if channel_id is None:
            return None

        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except Exception:
                log.exception(
                    "Failed to fetch moderation log channel",
                    extra={"event": "moderation_log_channel_fetch_failed", "channel_id": channel_id},
                )
                return None

        return channel if hasattr(channel, "send") else None

    @staticmethod
    def _alert_head(message: discord.Message, incident: "_Incident") -> str:
        decision = incident.decision
        lines = [f"### 🚨 Moderation Alert · {decision.reason}"]
        if decision.details and decision.details != decision.reason:
            lines.append(decision.details[:300])
        facts = [f"**Action** {decision.action.value}"]
        if incident.timeout_status:
            facts.append(f"**Timeout** {incident.timeout_status}")
        if incident.removed:
            count = len(incident.removed)
            facts.append(f"**Removed** {count} message{'s' if count != 1 else ''}")
        if decision.source:
            facts.append(f"**Source** {decision.source}")
        if incident.images:
            facts.append(f"**Images** {incident.images}")
        lines.append("　".join(facts))
        channels = " ".join(f"<#{channel_id}>" for channel_id in list(incident.channel_ids)[:10])
        lines.append(f"**Channels** {channels}")
        if decision.defanged_domains:
            lines.append("**Domains** " + ", ".join(f"`{domain}`" for domain in decision.defanged_domains[:10]))
        if decision.invites:
            lines.append("**Invites** " + ", ".join(f"`{invite.domain}/{invite.code}`" for invite in decision.invites[:5]))
        # Images already show in the gallery; only list the other files.
        files = [a for a in full_attachments(message) if not (a.content_type or "").startswith("image/")]
        if files:
            lines.append("**Attachments** " + ", ".join(f"`{a.filename.replace('`', '')}`" for a in files[:6]))
        return "\n".join(lines)[:1800]

    def _build_alert_view(self, incident: "_Incident", gallery: tuple[str, ...] = ()) -> discord.ui.DesignerView:
        message, decision = incident.first_message, incident.decision
        color = (
            discord.Color.red()
            if decision.action in (ModerationAction.DELETE, ModerationAction.TIMEOUT)
            else discord.Color.orange()
        )
        avatar = getattr(getattr(message.author, "display_avatar", None), "url", None)
        footer = None
        if incident.auto_learned:
            footer = f"-# 🧠 Auto-learned {incident.auto_learned} image{'s' if incident.auto_learned != 1 else ''}"
        return alert_card(
            self._alert_head(message, incident),
            avatar,
            self._quick_action_buttons_for(incident),
            color=color,
            snapshot=incident.snapshot,
            quote=incident.quote,
            gallery=gallery,
            footer=footer,
        )

    @staticmethod
    def _walk_components(components):
        for component in components:
            yield component
            yield from ModerationCog._walk_components(getattr(component, "components", None) or [])

    @staticmethod
    def _existing_gallery(incident: "_Incident") -> tuple[str, ...]:
        """The debounced re-render can't re-attach files, so carry the already-sent gallery's resolved URLs."""
        message = incident.log_message
        for component in ModerationCog._walk_components(getattr(message, "components", None) or []):
            items = getattr(component, "items", None)
            if items and hasattr(items[0], "media"):
                return tuple(item.media.url for item in items)
        return ()

    @staticmethod
    def _alert_handled(incident: "_Incident") -> bool:
        """A mod's click (cogs/mod_interactions.py) collapses the card, so the cached message carries the
        summary/handled ids. Best-effort on purpose: no re-fetch, so a very stale cache can miss it."""
        components = getattr(incident.log_message, "components", None) or []
        ids = {getattr(c, "id", None) for c in ModerationCog._walk_components(components)}
        return bool(ids & {ALERT_SUMMARY_ID, ALERT_HANDLED_ID})

    async def _user_snapshot(self, message: discord.Message) -> str:
        """'👤 name (id)' plus account age, join date, prior cases and progress up the first warn-ladder step.
        Best effort: a database failure just drops the case parts."""
        author = message.author
        name = defang(discord.utils.escape_markdown(str(author)))
        facts = []
        if created := getattr(author, "created_at", None):
            facts.append(f"Account created {discord.utils.format_dt(created, 'R')}")
        if joined := getattr(author, "joined_at", None):
            facts.append(f"joined {discord.utils.format_dt(joined, 'R')}")
        try:
            guild_id = message.guild.id
            cases = await asyncio.wait_for(mod_cases.list_cases(guild_id, user_id=author.id, limit=50), 5)
            facts.append(f"{len(cases)} prior case{'s' if len(cases) != 1 else ''}")
            steps = mod_actions.parse_ladder(self._settings().moderation_warn_ladder)
            if steps:
                step = steps[0]
                since = discord.utils.utcnow() - timedelta(seconds=step.window_seconds) if step.window_seconds else None
                count = await asyncio.wait_for(mod_cases.count_active_since(guild_id, author.id, "warn", since), 5)
                bar = "▰" * min(count, step.warns) + "▱" * max(step.warns - count, 0)
                window = f" in {mod_actions.format_duration(step.window_seconds)}" if step.window_seconds else ""
                facts.append(f"`{bar}` {count}/{step.warns} warns{window}")
        except Exception:
            log.warning("Couldn't build the user snapshot for an alert", exc_info=True)
        text = f"👤 **{name}** (`{author.id}`)"
        return text + (f"\n-# {' · '.join(facts)}" if facts else "")

    @staticmethod
    def _alert_quote(message: discord.Message) -> str | None:
        """The flagged text, captured while it still exists (flagged messages are usually deleted)."""
        quote = quote_block(full_content(message))
        count = len(full_attachments(message))
        note = f"-# {count} attachment{'s' if count != 1 else ''}" if count else None
        return "\n".join(part for part in (quote, note) if part) or None

    @staticmethod
    def _first_image_attachment(message: discord.Message) -> "discord.Attachment | None":
        attachments = full_attachments(message)
        images = extract_image_attachments(attachments)
        if not images:
            return None
        first_url = images[0].url
        return next((attachment for attachment in attachments if attachment.url == first_url), None)

    async def _build_alert_files(self, message: discord.Message) -> tuple[list[discord.File], tuple[str, ...]]:
        """Reviewable copies of up to 4 flagged images, re-uploaded since the original message (and its
        attachment URLs) is often purged before staff look at the alert."""
        attachments = full_attachments(message)
        urls = {image.url for image in extract_image_attachments(attachments)[:4]}
        files: list[discord.File] = []
        names: list[str] = []
        for attachment in (a for a in attachments if a.url in urls):
            try:
                data = await scam_images.fetch_preview(attachment)
            except Exception:
                log.exception(
                    "Failed to fetch an image preview for a moderation alert",
                    extra={"event": "moderation_image_preview_failed", "message_id": message.id},
                )
                continue
            if data is None:
                continue
            filename = re.sub(r"[^\w.\-]", "_", attachment.filename or "preview.png")
            if filename in names:
                filename = f"{len(names)}_{filename}"
            names.append(filename)
            files.append(discord.File(io.BytesIO(data), filename=filename))
        return files, tuple(f"attachment://{name}" for name in names)

    @staticmethod
    def _quick_action_buttons_for(incident: "_Incident") -> list[discord.ui.Button]:
        message = incident.first_message
        if (
            ModerationCog._first_image_attachment(message) is not None
            and not incident.auto_learned
            and message.id not in incident.removed
        ):
            # Image alerts get "Delete & learn" instead of a plain delete; message=(...) lets it
            # remove the flagged message the way the plain "delete" action does.
            actions = (
                ("untimeout", "ban", "learn", "falsepos")
                if incident.timed_out
                else ("timeout", "ban", "learn", "falsepos")
            )
            return quick_action_buttons(message.author.id, actions=actions, message=(message.channel.id, message.id))
        actions = ("untimeout", "ban", "falsepos") if incident.timed_out else ("timeout", "ban", "falsepos")
        return quick_action_buttons(message.author.id, actions=actions)

    async def _send_log(self, incident: "_Incident") -> None:
        channel = await self._resolve_log_channel()
        if channel is None:
            return
        message = incident.first_message
        incident.snapshot = await self._user_snapshot(message)
        files, gallery = await self._build_alert_files(message)
        send_kwargs: dict[str, object] = {
            "view": self._build_alert_view(incident, gallery),
            "allowed_mentions": discord.AllowedMentions.none(),
        }
        if files:
            send_kwargs["files"] = files
        try:
            incident.log_message = await channel.send(**send_kwargs)
        except Exception:
            log.exception(
                "Failed to send moderation log",
                extra={
                    "event": "moderation_log_send_failed",
                    "channel_id": getattr(channel, "id", None),
                    "message_id": message.id,
                    "user_id": message.author.id,
                },
            )
            return
        if incident.hit_id is not None:
            await self._update_hit_best_effort(incident.hit_id, alert_message_id=incident.log_message.id)

    async def _record_hit(self, message: discord.Message, incident: "_Incident") -> None:
        """Best-effort: automod keeps working even if this row never gets written."""
        decision = incident.decision
        try:
            incident.hit_id = await automod_hits.record_hit(
                guild_id=message.guild.id,
                user_id=message.author.id,
                reason=decision.reason,
                action=decision.action.value,
                details=decision.details or None,
                domains=decision.domains,
                scam_hash_id=decision.scam_hash_id,
            )
        except Exception:
            log.exception(
                "Failed to record automod hit",
                extra={"event": "automod_hit_record_failed", "user_id": message.author.id, "reason": decision.reason},
            )
            incident.hit_id = None

    async def _update_hit_best_effort(self, hit_id: int, **fields: object) -> None:
        try:
            await automod_hits.update_hit(hit_id, **fields)
        except Exception:
            log.exception(
                "Failed to update automod hit",
                extra={"event": "automod_hit_update_failed", "hit_id": hit_id, "fields": sorted(fields)},
            )

    async def _add_image_hashes(self, incident: "_Incident", hashes: tuple[int, ...]) -> None:
        """Merges into whatever's already stored so multiple hits on one incident don't clobber
        each other's images; skipped once the row failed to record in the first place."""
        if incident.hit_id is None or not hashes:
            return
        merged = tuple(dict.fromkeys((*incident.image_hashes, *hashes)))
        if merged == incident.image_hashes:
            return
        incident.image_hashes = merged
        await self._update_hit_best_effort(incident.hit_id, image_hashes=merged)

    def _schedule_log_update(self, incident: "_Incident") -> None:
        incident.revision += 1
        if incident.update_task is None or incident.update_task.done():
            incident.update_task = asyncio.create_task(self._flush_log_update(incident))

    async def _flush_log_update(self, incident: "_Incident") -> None:
        # Debounced: a 20-message spam wave becomes a few edits, not 20 alerts.
        # Loops so a hit that lands mid-edit is not lost.
        synced = 0
        while synced != incident.revision:
            await asyncio.sleep(LOG_UPDATE_DEBOUNCE_SECONDS)
            if incident.log_message is None:
                return
            synced = incident.revision
            if self._alert_handled(incident):
                return  # a mod collapsed the card; leave it alone
            try:
                await incident.log_message.edit(
                    view=self._build_alert_view(incident, self._existing_gallery(incident)),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except discord.HTTPException:
                log.debug("Failed to update moderation incident log", exc_info=True)
                return

    def _open_incident(self, message: discord.Message, decision: ModerationDecision) -> tuple["_Incident", bool]:
        """Synchronous on purpose: runs before any await so concurrent on_message
        handlers for the same spammer all land in one incident."""
        now = time.monotonic()
        self._incidents = {
            key: incident
            for key, incident in self._incidents.items()
            if now - incident.last_hit <= INCIDENT_TTL_SECONDS
        }
        key = (message.guild.id, message.author.id)
        incident = self._incidents.get(key)
        is_new = incident is None
        if incident is None:
            incident = _Incident(decision=decision, first_message=message, quote=self._alert_quote(message))
            self._incidents[key] = incident
        incident.last_hit = now
        incident.hits += 1
        incident.channel_ids.add(message.channel.id)
        if decision.action is ModerationAction.DELETE:
            incident.delete_hits += 1
        if (
            decision.action is ModerationAction.DELETE
            and incident.delete_hits >= REPEAT_OFFENSE_TIMEOUT_HITS
        ):
            # Repeated human-shaped hits (caps, emoji, etc.) get a short timeout; anything else
            # keeps the long spam-bot one (set on the ModerationDecision itself, or the default).
            timeout_seconds = (
                HUMAN_ESCALATION_TIMEOUT_SECONDS if decision.reason in _HUMAN_SHAPED_REASONS else decision.timeout_seconds
            )
            decision = replace(
                decision,
                action=ModerationAction.TIMEOUT,
                details=f"repeated {decision.reason}",
                timeout_seconds=timeout_seconds,
            )
        if _SEVERITY[decision.action] > _SEVERITY[incident.decision.action]:
            incident.decision = decision
        return incident, is_new

    async def _apply_decision(self, message: discord.Message, decision: ModerationDecision) -> bool:
        """Returns whether the author was timed out by this call."""
        if decision.action is ModerationAction.ALLOW:
            return False

        incident, is_new = self._open_incident(message, decision)
        # is_new/run_timeout must be decided and timeout_attempted flipped before the first await
        # below, in the same synchronous stretch as _open_incident: concurrent burst messages all
        # reach this point, and yielding any earlier would let more than one see run_timeout=True.
        run_timeout = incident.decision.action is ModerationAction.TIMEOUT and not incident.timeout_attempted
        if run_timeout:
            incident.timeout_attempted = True
        if is_new:
            await self._record_hit(message, incident)

        incident.images += sum(1 for a in full_attachments(message) if (a.content_type or "").startswith("image/"))
        if incident.decision.action in (ModerationAction.DELETE, ModerationAction.TIMEOUT):
            if await self._delete_message(message, incident.decision):
                incident.deleted += 1
                incident.removed.add(message.id)
            if (
                incident.decision.action is ModerationAction.DELETE
                and incident.decision.reason in _NOTICE_TEXT
                and not incident.notice_sent
            ):
                incident.notice_sent = True
                await self._send_delete_notice(message, incident.decision)

        timed_out = False
        case_action = None
        if run_timeout and incident.decision.reason in SCAM_REASONS:
            case_action, incident.timeout_status = await self._remove_scammer(message, incident.decision)
            if case_action is not None and incident.hit_id is not None:
                await self._update_hit_best_effort(incident.hit_id, action=case_action)
            if incident.decision.purge:
                incident.removed |= await self._purge_recent_messages(message, incident.decision)
        elif run_timeout:
            timed_out, incident.timeout_status = await self._timeout_member(message, incident.decision)
            incident.timed_out = incident.timed_out or timed_out
            if incident.decision.purge:
                incident.removed |= await self._purge_recent_messages(message, incident.decision)
            if timed_out and incident.hit_id is not None:
                await self._update_hit_best_effort(incident.hit_id, timed_out=True, action="timeout")

        warn = incident.decision.warn
        if is_new and (incident.decision.reason in _WARN_REASONS if warn is None else warn):
            await self._issue_warn_strike(message, incident)
        elif decision.reason == "everyone_ping" and self._everyone_ping_strike_due(message):
            await self._issue_warn_strike(message, incident)

        if is_new:
            hits_logged = incident.hits
            await self._send_log(incident)
            if incident.hits != hits_logged:
                self._schedule_log_update(incident)
        else:
            self._schedule_log_update(incident)
        if is_new or run_timeout:
            await self._record_case(message, incident.decision, timed_out=timed_out, action=case_action)
        return timed_out

    def _everyone_ping_strike_due(self, message: discord.Message) -> bool:
        key = (message.guild.id, message.author.id)
        events = self._state.record(
            self._everyone_ping_events, key, time.monotonic(), EVERYONE_PING_WARN_WINDOW_SECONDS
        )
        if len(events) < EVERYONE_PING_WARN_TRIES:
            return False
        self._everyone_ping_events[key] = []  # the next warn needs a fresh 3 tries
        return True

    async def _send_delete_notice(self, message: discord.Message, decision: ModerationDecision) -> None:
        text = _NOTICE_TEXT.get(decision.reason)
        if text is None:
            return
        try:
            await message.channel.send(
                f"{message.author.mention}, {text}",
                delete_after=6,
                # This text names @everyone; never let it fall back to a mention default again.
                allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=[message.author]),
            )
        except discord.HTTPException:
            pass

    async def _issue_warn_strike(self, message: discord.Message, incident: "_Incident") -> None:
        """One warn per incident for reasons that are squarely one person's fault; this DMs them,
        records the warn and runs the warn ladder (which may itself timeout/kick/ban and log a case)."""
        decision = incident.decision
        readable = _READABLE_REASONS.get(decision.reason, decision.reason.replace("_", " "))
        try:
            result = await mod_actions.perform(
                self.bot,
                message.guild,
                action="warn",
                target_id=message.author.id,
                moderator=None,
                reason=f"Automod: {readable}",
                source="automod",
                log_case=False,
            )
        except ModActionError as error:
            log.warning(
                "Automod warn strike skipped: %s",
                error,
                extra={"event": "moderation_warn_strike_skipped", "user_id": message.author.id},
            )
            return
        except Exception:
            log.exception(
                "Automod warn strike failed",
                extra={"event": "moderation_warn_strike_failed", "user_id": message.author.id},
            )
            return
        if incident.hit_id is None:
            return
        fields: dict[str, object] = {}
        if result.case_id is not None:
            fields["warn_case_id"] = result.case_id
        if result.escalation is not None and result.escalation.action == "timeout":
            # A false positive on the reason that earned the warn must also undo this escalation.
            incident.timed_out = True
            fields["timed_out"] = True
        if fields:
            await self._update_hit_best_effort(incident.hit_id, **fields)

    async def _delete_message(self, message: discord.Message, decision: ModerationDecision) -> bool:
        extra = {
            "guild_id": getattr(message.guild, "id", None),
            "channel_id": message.channel.id,
            "message_id": message.id,
            "user_id": message.author.id,
        }
        try:
            await message.delete(reason=f"BulmaAI moderation: {decision.reason}")
            return True
        except discord.NotFound:
            return True  # already gone: purge, Discord AutoMod or another bot got it first
        except discord.Forbidden:
            log.warning(
                "Missing permission to delete suspicious message",
                extra={"event": "moderation_delete_forbidden", **extra},
            )
        except discord.HTTPException:
            log.exception(
                "Failed to delete suspicious message",
                extra={"event": "moderation_delete_failed", **extra},
            )
        return False

    async def _record_case(
        self, message: discord.Message, decision: ModerationDecision, *, timed_out: bool, action: str | None = None
    ) -> None:
        """Best-effort entry in the panel's case log; automod keeps working if the DB is down."""
        duration_seconds = None
        if timed_out:
            duration_seconds = decision.timeout_seconds or self._settings().moderation_image_burst_timeout_seconds
        try:
            await mod_cases.record_case(
                guild_id=message.guild.id,
                user_id=message.author.id,
                action=action or decision.action.value,
                reason=(decision.details or decision.reason)[:500],
                duration_seconds=duration_seconds,
                source="automod",
            )
        except Exception:
            log.exception(
                "Failed to record automod case",
                extra={"event": "moderation_case_record_failed", "user_id": message.author.id},
            )

    @staticmethod
    def _timeout_blocker(member: discord.Member, permission: str = "moderate_members") -> str | None:
        """Why Discord would reject the timeout (or, with permission="ban_members", the ban), checked up front
        instead of eating a 403."""
        guild = getattr(member, "guild", None)
        me = getattr(guild, "me", None)
        if me is None:
            return None
        if not getattr(me.guild_permissions, permission):
            return f"bot lacks {permission.replace('_', ' ').title()}"
        if getattr(getattr(member, "guild_permissions", None), "administrator", False):
            return "member has Administrator"
        if member.id == guild.owner_id:
            return "member is the server owner"
        if member.top_role >= me.top_role:
            return "member's top role is not below the bot's"
        return None

    async def _scam_invite(self, message: discord.Message) -> str:
        """The link a softbanned scammer rejoins with: appeals_invite_url, else a one-use 7-day invite to the channel."""
        url = getattr(self._settings(), "appeals_invite_url", "")
        if url:
            return url
        try:
            invite = await message.channel.create_invite(
                max_age=SCAM_INVITE_MAX_AGE_SECONDS, max_uses=1, unique=True, reason="BulmaAI: scam softban rejoin link"
            )
            return invite.url
        except (discord.HTTPException, AttributeError):
            log.warning("Couldn't make a rejoin invite", exc_info=True, extra={"event": "moderation_scam_invite_failed"})
            return ""

    async def _remove_scammer(self, message: discord.Message, decision: ModerationDecision) -> tuple[str | None, str]:
        """A hijacked account posting scams: DM the owner how to recover it plus a rejoin link first, then softban
        (ban + unban, a day of messages deleted). If the DM can't be delivered, ban for good.
        Returns the action taken (None when skipped or failed) and the status for the alert card."""
        member = message.author
        guild = message.guild
        extra = {"guild_id": getattr(guild, "id", None), "user_id": member.id}
        if getattr(member, "timeout_for", None) is None:
            return None, "skipped: not a member"
        blocker = self._timeout_blocker(member, "ban_members")
        if blocker:
            log.warning("Cannot ban scammer: %s", blocker, extra={"event": "moderation_ban_forbidden", **extra})
            return None, f"skipped: {blocker}"
        language = user_language(member, self._settings(), client=self.bot)
        text = t(SCAM_DM, "body", language, guild=guild.name, invite=await self._scam_invite(message))
        dm_sent = await mod_actions._dm(member, text, None)
        reason = f"BulmaAI moderation: {decision.reason}" + ("" if dm_sent else " (DMs closed)")
        try:
            await guild.ban(member, delete_message_seconds=mod_actions.SOFTBAN_DELETE_SECONDS, reason=reason)
            if not dm_sent:
                return "ban", "banned (DMs closed)"
            await guild.unban(member, reason=reason)
            return "softban", "softbanned, DM sent"
        except discord.HTTPException:
            log.exception("Failed to ban scammer", extra={"event": "moderation_ban_failed", **extra})
            return None, "failed"

    async def _timeout_member(self, message: discord.Message, decision: ModerationDecision) -> tuple[bool, str]:
        member = message.author
        timeout_for = getattr(member, "timeout_for", None)
        if timeout_for is None:
            return False, "skipped: not a member"
        extra = {"guild_id": getattr(message.guild, "id", None), "user_id": member.id}
        blocker = self._timeout_blocker(member)
        if blocker:
            log.warning(
                "Cannot timeout member: %s",
                blocker,
                extra={"event": "moderation_timeout_forbidden", **extra},
            )
            return False, f"skipped: {blocker}"
        seconds = decision.timeout_seconds or self._settings().moderation_image_burst_timeout_seconds
        try:
            await timeout_for(timedelta(seconds=seconds), reason=f"BulmaAI moderation: {decision.reason}")
            return True, f"{seconds // 86400}d" if seconds >= 86400 else f"{seconds // 60}m"
        except discord.Forbidden:
            log.warning(
                "Missing permission to timeout member",
                extra={"event": "moderation_timeout_forbidden", **extra},
            )
        except discord.HTTPException:
            log.exception(
                "Failed to timeout member",
                extra={"event": "moderation_timeout_failed", **extra},
            )
        return False, "failed"

    def _record_recent_channel(self, message: discord.Message) -> None:
        if message.guild is None:
            return
        window_seconds = self._settings().moderation_image_burst_purge_seconds
        cutoff = time.monotonic() - window_seconds
        if len(self._recent_message_channels) > 2048:
            self._recent_message_channels = {
                key: channels
                for key, channels in self._recent_message_channels.items()
                if any(seen_at >= cutoff for seen_at in channels.values())
            }
        key = (message.guild.id, message.author.id)
        channels = {
            channel_id: seen_at
            for channel_id, seen_at in self._recent_message_channels.get(key, {}).items()
            if seen_at >= cutoff
        }
        channels[message.channel.id] = time.monotonic()
        self._recent_message_channels[key] = channels

    def _recent_channel_ids(self, guild_id: int, author_id: int, *, window_seconds: float) -> list[int]:
        channels = self._recent_message_channels.get((guild_id, author_id), {})
        cutoff = time.monotonic() - window_seconds
        return [channel_id for channel_id, seen_at in channels.items() if seen_at >= cutoff]

    async def _purge_recent_messages(self, message: discord.Message, decision: ModerationDecision) -> set[int]:
        """Ids of the messages the purge removed."""
        guild = message.guild
        if guild is None:
            return set()
        settings = self._settings()
        author_id = message.author.id
        purge_after = discord.utils.utcnow() - timedelta(
            seconds=settings.moderation_image_burst_purge_seconds
        )
        channel_ids = set(
            self._recent_channel_ids(
                guild.id,
                author_id,
                window_seconds=settings.moderation_image_burst_purge_seconds,
            )
        )
        channel_ids.add(message.channel.id)

        purged: set[int] = set()
        for channel_id in channel_ids:
            channel = guild.get_channel(channel_id)
            if channel is None or not hasattr(channel, "purge"):
                continue
            try:
                removed = await channel.purge(
                    limit=200,
                    after=purge_after,
                    check=lambda candidate: candidate.author.id == author_id,
                    reason=f"BulmaAI moderation: {decision.reason}",
                )
                purged.update(removed_message.id for removed_message in removed)
            except discord.NotFound:
                # The softban deletes the same messages server-side while the purge runs: already gone is the goal.
                log.info(
                    "Burst messages already deleted",
                    extra={"event": "moderation_purge_raced", "guild_id": guild.id, "channel_id": channel_id},
                )
            except discord.Forbidden:
                log.warning(
                    "Missing permission to purge burst messages",
                    extra={
                        "event": "moderation_purge_forbidden",
                        "guild_id": guild.id,
                        "channel_id": channel_id,
                        "user_id": author_id,
                    },
                )
            except discord.HTTPException:
                log.exception(
                    "Failed to purge burst messages",
                    extra={
                        "event": "moderation_purge_failed",
                        "guild_id": guild.id,
                        "channel_id": channel_id,
                        "user_id": author_id,
                    },
                )
        self._recent_message_channels.pop((guild.id, author_id), None)
        return purged

    def _record_image_post(self, message: discord.Message, signal: MessageSignal) -> None:
        images = extract_image_attachments(signal.attachments)
        if not images:
            return
        now = time.monotonic()
        settings = self._settings()
        # The burst only looks at its own short window; _spread_channels looks back over the purge window.
        keep_for = max(
            settings.moderation_image_burst_window_seconds + IMAGE_BURST_CONFIRM_SECONDS,
            settings.moderation_image_burst_purge_seconds,
        )
        self._recent_images = {
            key: posts
            for key, posts in self._recent_images.items()
            if any(now - post.posted_at <= keep_for for post in posts.values())
        }
        key = (signal.guild_id, signal.author_id)
        # A member who keeps posting never drops out above, so their own old posts are dropped here.
        posts = {
            message_id: post
            for message_id, post in self._recent_images.get(key, {}).items()
            if now - post.posted_at <= keep_for
        }
        self._recent_images[key] = posts
        # Keyed by message id so a re-inspected message can never look like a repost of itself.
        posts[message.id] = ImagePost(
            posted_at=now,
            channel_id=signal.channel_id,
            signatures=tuple(image_signature(image) for image in images),
        )

    def _spread_channels(self, signal: MessageSignal) -> int:
        """How many channels (this one included) this author posted any of this message's images in within the
        purge window. ponytail: same file = same (size, width, height); copies re-cropped per post don't count."""
        signatures = {image_signature(image) for image in extract_image_attachments(signal.attachments) if image.size}
        if not signatures:
            return 0
        cutoff = time.monotonic() - self._settings().moderation_image_burst_purge_seconds
        posts = self._recent_images.get((signal.guild_id, signal.author_id), {}).values()
        return len({post.channel_id for post in posts if post.posted_at >= cutoff and signatures & set(post.signatures)})

    def _image_burst_confirmed(self, key: tuple[int, int]) -> str | None:
        settings = self._settings()
        return confirm_image_burst(
            tuple(self._recent_images.get(key, {}).values()),
            now=time.monotonic(),
            window_seconds=settings.moderation_image_burst_window_seconds + IMAGE_BURST_CONFIRM_SECONDS,
            min_images=settings.moderation_image_burst_count,
        )

    async def _confirm_then_apply_image_burst(self, message: discord.Message, decision: ModerationDecision) -> None:
        """Image bursts wait a few seconds and get a second look before anyone is punished."""
        key = (message.guild.id, message.author.id)
        if key in self._incidents:
            await self._apply_decision(message, decision)  # already confirmed: keep enforcing
            return
        pending = self._pending_image_bursts.get(key)
        if pending is not None:
            pending.append(message)
            return
        self._pending_image_bursts[key] = [message]
        try:
            await asyncio.sleep(IMAGE_BURST_CONFIRM_SECONDS)
        finally:
            messages = self._pending_image_bursts.pop(key, [message])

        confirmed_by = self._image_burst_confirmed(key)
        if confirmed_by is None:
            log.info(
                "Image burst not confirmed; no action taken",
                extra={
                    "event": "moderation_image_burst_unconfirmed",
                    "guild_id": key[0],
                    "user_id": key[1],
                    "details": decision.details,
                },
            )
            return
        decision = replace(decision, details=f"{decision.details} ({confirmed_by})")
        # Read and hash before enforcing: enforcement purges these messages, and a purged message's
        # attachments may no longer be reachable.
        verdict = await self._burst_scam_verdict(messages)
        if verdict is not None and verdict[0].action is ModerationAction.DELETE:
            scam, values = verdict
            decision = replace(scam, action=ModerationAction.TIMEOUT, details=f"{scam.details}, in an image burst ({confirmed_by})")
            image_hashes = values
        else:
            image_hashes = await self._hash_flagged_images(messages)
        for flagged in messages:
            await self._apply_decision(flagged, decision)
        incident = self._incidents.get(key)
        if incident is None or not image_hashes:
            return
        await self._add_image_hashes(incident, image_hashes)
        # Only a burst the AI is sure shows a scam is learned; any other burst keeps "Delete & learn" for staff.
        if decision.reason == SCAM_AI_REASON and incident.hit_id is not None and incident.image_hashes:
            await self._auto_learn(incident)

    async def _burst_scam_verdict(
        self, messages: list[discord.Message]
    ) -> tuple[ModerationDecision, tuple[int, ...]] | None:
        """A confirmed image burst is how scam sprays look, so its images always get the AI's read (no per-member cap
        or scam-shape gate: once per burst), unless the AI check is off or paused."""
        settings = self._settings()
        if not settings.moderation_scam_image_ai_enabled or ai_budget.is_paused(settings):
            return None
        if SCAM_AI_REASON in self._filters_off(messages[0]):
            return None
        attachments = [a for flagged in messages for a in full_attachments(flagged) if scam_images.is_hashable(a)]
        return await self._ai_scam_verdict(attachments) if attachments else None

    async def _auto_learn(self, incident: "_Incident") -> None:
        """A sure AI scam read (alone or in a confirmed burst): learn its images now and drop the
        "Delete & learn" button (the purge already deleted the messages). "False positive" unlearns them."""
        try:
            incident.auto_learned = await automod_hits.auto_learn(
                incident.hit_id, incident.image_hashes, self.bot.user.id
            )
        except Exception:
            log.exception("Couldn't auto-learn image burst images", extra={"event": "automod_auto_learn_failed"})
            return
        self._schedule_log_update(incident)

    @staticmethod
    async def _hash_flagged_images(messages: list[discord.Message]) -> tuple[int, ...]:
        attachments = [
            attachment
            for flagged in messages
            for attachment in full_attachments(flagged)
            if scam_images.is_hashable(attachment)
        ]
        if not attachments:
            return ()
        hashes = await asyncio.gather(*(scam_images.hash_attachment(attachment) for attachment in attachments))
        return tuple(dict.fromkeys(value for value in hashes if value is not None))

    def _state_for(self, *, is_edit: bool, new_files: bool) -> ModerationState:
        if not is_edit:
            return self._state
        if not new_files:
            return ModerationState()
        # A files edit is one more image post; its text was already counted when the message was posted.
        return ModerationState(
            image_events=self._state.image_events, image_message_events=self._state.image_message_events
        )

    async def _inspect_message(
        self, message: discord.Message, *, is_edit: bool = False, new_files: bool = False
    ) -> None:
        settings = self._settings()
        if not settings.moderation_enabled or message.author.bot:
            return
        if not message.guild or not isinstance(message.author, discord.Member):
            return
        if self._is_exempt(message.author, message.channel.id):
            return

        signal = self._message_signal(message)
        if signal is None:
            return

        # An edit that put files on a message is a new image post (the "." then edit-in-the-screenshots spam);
        # any other edit only re-checks the text, so fixing a typo is never counted or punished twice.
        fresh = not is_edit or new_files
        if new_files:
            log.info(
                "Edit added files",
                extra={
                    "event": "moderation_edit_added_files",
                    "user_id": message.author.id,
                    "channel_id": message.channel.id,
                },
            )
        if fresh:
            self._record_recent_channel(message)
            self._record_image_post(message, signal)
        off = self._filters_off(message)
        decision = evaluate_message(
            signal,
            self._decision_config(off),
            self._state_for(is_edit=is_edit, new_files=new_files),
            now=time.monotonic(),
        )
        if decision.action is ModerationAction.ALLOW:
            phishdestroy_decision = await self._evaluate_phishdestroy(signal, off)
            if phishdestroy_decision is not None:
                decision = phishdestroy_decision

        scam_hash_value: int | None = None
        spread = self._spread_channels(signal) if fresh else 0
        if fresh and scam_check_applies(decision, enforcing=self._settings().moderation_scam_images_enforce):
            scam_hit = await self._evaluate_scam_images(message, off)
            if scam_hit is not None:
                # The burst skips its settle delay here, so it must already pass the burst's second look.
                burst = decision.reason == IMAGE_BURST_REASON and self._image_burst_confirmed(
                    (message.guild.id, message.author.id)
                ) is not None
                decision, scam_hash_value = scam_spray(scam_hit[0], spread, burst=burst), scam_hit[1]

        decision = apply_rule_action(
            decision,
            parse_filter_rules(self._settings().moderation_filter_rules),
            timeout_seconds=HUMAN_ESCALATION_TIMEOUT_SECONDS,
        )
        if decision.reason == IMAGE_BURST_REASON:
            await self._confirm_then_apply_image_burst(message, decision)
            return
        await self._apply_decision(message, decision)
        if scam_hash_value is not None:
            incident = self._incidents.get((message.guild.id, message.author.id))
            if incident is not None:
                await self._add_image_hashes(incident, (scam_hash_value,))
        elif fresh and decision.action is ModerationAction.ALLOW:
            attachments = self._scam_ai_targets(message, off, spread=spread, edit_files=new_files)
            if attachments:
                task = asyncio.create_task(self._scam_ai_check(message, attachments, spread=spread))
                self._scam_ai_tasks.add(task)
                task.add_done_callback(self._scam_ai_tasks.discard)

    def _scam_ai_targets(
        self, message: discord.Message, off: frozenset[str], *, spread: int = 0, edit_files: bool = False
    ) -> list:
        """The images (up to scam_images.AI_MAX_IMAGES) to have the AI read in one call, within the per-member cap:
        a newer member's, or anyone's when the post is scam-shaped (2+ images with little text), its images were
        already posted in another channel, or files were added by an edit (the Discord client can't do that, so it
        is the hijacked-account trick). Hijacked accounts are established members, so join age alone misses them."""
        settings = self._settings()
        if not settings.moderation_scam_image_ai_enabled or SCAM_AI_REASON in off or ai_budget.is_paused(settings):
            return []
        attachments = [a for a in full_attachments(message) if scam_images.is_hashable(a)]
        if not attachments:
            return []
        days = settings.moderation_scam_image_ai_member_days
        joined = getattr(message.author, "joined_at", None)
        newcomer = days <= 0 or (joined is not None and discord.utils.utcnow() - joined <= timedelta(days=days))
        if not (
            newcomer
            or edit_files
            or spread >= SCAM_SPRAY_CHANNELS
            or scam_shaped(len(attachments), full_content(message))
        ):
            return []
        now = time.monotonic()
        if len(self._scam_ai_reads) > 1000:
            self._scam_ai_reads = {
                user: times for user, times in self._scam_ai_reads.items() if now - times[-1] < SCAM_AI_WINDOW_SECONDS
            }
        reads = [at for at in self._scam_ai_reads.get(message.author.id, ()) if now - at < SCAM_AI_WINDOW_SECONDS]
        if len(reads) >= SCAM_AI_PER_USER:
            return []
        self._scam_ai_reads[message.author.id] = [*reads, now]
        return attachments[: scam_images.AI_MAX_IMAGES]

    async def _ai_scam_verdict(self, attachments: list) -> tuple[ModerationDecision, tuple[int, ...]] | None:
        """The AI's read of up to scam_images.AI_MAX_IMAGES images: None when it isn't at least
        SCAM_AI_MIN_CONFIDENCE sure they show a scam; else a scam_image_ai DELETE (sure) or ALERT decision and the
        hashes of the images it names (all when it names none), so a real screenshot posted alongside isn't learned.
        Hashed from the fetched copies, since a delete may take the originals away."""
        try:
            previews = await asyncio.gather(
                *(scam_images.fetch_preview(attachment) for attachment in attachments[: scam_images.AI_MAX_IMAGES]),
                return_exceptions=True,
            )
            images = [data for data in previews if isinstance(data, bytes) and data]
            read = await scam_images.ai_read(images, model=self._settings().ai_vision_model) if images else None
        except Exception:
            log.info("Scam image AI read failed", exc_info=True, extra={"event": "scam_image_ai_failed"})
            return None
        if read is None or not read.scam or read.confidence < SCAM_AI_MIN_CONFIDENCE:
            return None
        flagged = [images[position] for position in read.images] or images
        values = tuple(dict.fromkeys(value for data in flagged if (value := scam_images.dhash(data)) is not None))
        quoted = defang(discord.utils.escape_markdown(" ".join(read.text.split()))) or "no text"
        decision = ModerationDecision(
            action=ModerationAction.DELETE if read.confidence >= SCAM_AI_AUTO_CONFIDENCE else ModerationAction.ALERT,
            reason=SCAM_AI_REASON,
            details=f"AI reads a {read.kind.replace('_', ' ')} scam screenshot ({read.confidence:.0%} sure): {quoted}",
        )
        return decision, values

    async def _scam_ai_check(self, message: discord.Message, attachments: list, *, spread: int = 0) -> None:
        """A sure scam read (SCAM_AI_AUTO_CONFIDENCE) is deleted and its images learned at once; when the same images
        went to other channels too (spread), the account is also timed out and purged (scam_spray). A likely one
        only alerts, and Bulma reacts on the message: a staff member's 🗑️ deletes and learns it, ✅ dismisses it
        (cogs/mod_interactions.on_raw_reaction_add), same as the alert's buttons."""
        verdict = await self._ai_scam_verdict(attachments)
        if verdict is None:
            return
        decision, values = verdict
        sure = decision.action is ModerationAction.DELETE
        await self._apply_decision(message, scam_spray(decision, spread))
        incident = self._incidents.get((message.guild.id, message.author.id))
        if incident is None or incident.hit_id is None or not values:
            return
        await self._add_image_hashes(incident, values)
        if sure:
            await self._auto_learn(incident)
            return
        await self._update_hit_best_effort(incident.hit_id, message_id=message.id)
        try:
            for emoji in (automod_hits.SCAM_AI_LEARN_EMOJI, automod_hits.SCAM_AI_DISMISS_EMOJI):
                await message.add_reaction(emoji)
        except discord.HTTPException:
            log.info("Couldn't react on a flagged scam image", exc_info=True, extra={"event": "scam_image_ai_react_failed"})

    async def _evaluate_scam_images(
        self, message: discord.Message, off: frozenset[str] | None = None
    ) -> tuple[ModerationDecision, int] | None:
        """Hashes the message's hashable images and checks them against the known scam list.
        Shadow mode (moderation_scam_images_enforce=False) only alerts; enforce=True deletes."""
        settings = self._settings()
        if (
            not settings.moderation_scam_images_enabled
            or "scam_image" in (self._filters_off() if off is None else off)
            or scam_images.is_empty()
        ):
            return None
        hashable = [attachment for attachment in full_attachments(message) if scam_images.is_hashable(attachment)]
        if not hashable:
            return None
        images = await asyncio.gather(*(scam_images.hash_variants(attachment) for attachment in hashable))
        for variants in images:
            found = scam_images.match_any(variants, settings.moderation_scam_image_distance)
            if found is None:
                continue
            hash_id, bits = found
            value = variants[0]
            try:
                await scam_images.note_hit(hash_id)
            except Exception:
                log.exception(
                    "Failed to record a scam-image hit",
                    extra={"event": "scam_image_note_hit_failed", "hash_id": hash_id},
                )
            action = ModerationAction.DELETE if settings.moderation_scam_images_enforce else ModerationAction.ALERT
            decision = ModerationDecision(
                action=action,
                reason="scam_image",
                details=f"matches known scam image #{hash_id} ({bits} bits apart)",
                scam_hash_id=hash_id,
            )
            return decision, value
        return None

    async def _evaluate_phishdestroy(
        self, signal: MessageSignal, off: frozenset[str] | None = None
    ) -> ModerationDecision | None:
        if self._phishdestroy is None or self._phishdestroy_down:
            return None
        if "phishdestroy_domain" in (self._filters_off() if off is None else off):
            return None
        allowed = tuple(self._settings().moderation_allowed_domains)
        urls = sorted(extract_urls(signal.content), key=lambda url: not is_clickable(url))
        domains = [
            domain
            for domain in dict.fromkeys(url.domain for url in urls)
            if classify_domain(domain, allowed_domains=allowed) is not DomainClassification.ALLOWED
        ]
        # ponytail: clickable links first, then at most this many lookups per message, so one message full of
        # throwaway domains can't queue hundreds of API calls ahead of everyone else (or trip the "down" pause).
        for domain in domains[:PHISHDESTROY_MAX_LOOKUPS_PER_MESSAGE]:
            try:
                verdict = await self._phishdestroy.check_domain(domain)
            except PhishDestroyUnavailable as error:
                self._mark_phishdestroy_down(error)
                return None
            if verdict.threat:
                return self._phishdestroy_decision(domain, verdict)
        return None

    def _phishdestroy_decision(self, domain: str, verdict: PhishDestroyVerdict) -> ModerationDecision:
        defanged = defang_domain(domain)
        details = f"PhishDestroy threat match for {defanged}"
        if verdict.risk_score:
            details = f"{details} (risk {verdict.risk_score})"
        return ModerationDecision(
            action=self._phishdestroy_action(),
            reason="phishdestroy_domain",
            details=details,
            source="phishdestroy",
            domains=(domain,),
            defanged_domains=(defanged,),
        )

    def _mark_phishdestroy_down(self, error: Exception) -> None:
        if self._phishdestroy_down:
            return
        self._phishdestroy_down = True
        log.warning(
            "PhishDestroy API is unavailable; phishing API checks are paused",
            extra={
                "discord_forward": True,
                "event": "phishdestroy_api_down",
                "exception_type": type(error).__name__,
            },
        )
        self.recover_phishdestroy.change_interval(
            seconds=max(60, self._settings().phishdestroy_recovery_interval_seconds),
        )
        if not self.recover_phishdestroy.is_running():
            self.recover_phishdestroy.start()

    def _mark_phishdestroy_up(self) -> None:
        if not self._phishdestroy_down:
            return
        self._phishdestroy_down = False
        log.warning(
            "PhishDestroy API recovered; phishing API checks are active again",
            extra={
                "discord_forward": True,
                "event": "phishdestroy_api_recovered",
            },
        )
        if self.recover_phishdestroy.is_running():
            self.recover_phishdestroy.stop()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        await self._inspect_message(message)

    async def on_startup(self) -> None:
        self._scam_load_task = asyncio.create_task(self._load_scam_images())

    async def _load_scam_images(self) -> None:
        # An empty list switches the image check off, so a failed load keeps retrying instead of leaving it off.
        for attempt in range(1, 11):
            try:
                count = await scam_images.load()
                break
            except Exception:
                if attempt == 10:
                    log.exception("Failed to load scam image hashes", extra={"event": "scam_images_load_failed"})
                    return
                log.info("Scam image hashes not loaded yet, retrying", exc_info=True)
                await asyncio.sleep(30)
        log.info(
            "Loaded %d known scam image hash(es)",
            count,
            extra={"event": "scam_images_loaded", "count": count},
        )

    async def on_shutdown(self) -> None:
        self.recover_phishdestroy.cancel()
        if getattr(self, "_scam_load_task", None) is not None:
            self._scam_load_task.cancel()
        for task in tuple(self._scam_ai_tasks):
            task.cancel()
        # An incident only drops out of _incidents minutes after its last hit, long after its debounced
        # flush finished, so walking the live ones reaches every pending log update.
        for incident in self._incidents.values():
            if incident.update_task is not None:
                incident.update_task.cancel()

    @tasks.loop(minutes=5)
    async def recover_phishdestroy(self) -> None:
        if self._phishdestroy is None or not self._phishdestroy_down:
            return
        try:
            await self._phishdestroy.healthcheck()
        except asyncio.CancelledError:
            raise
        except PhishDestroyUnavailable:
            return
        except Exception as error:
            log.debug("PhishDestroy recovery check failed: %s", error)
            return
        self._mark_phishdestroy_up()

    @recover_phishdestroy.before_loop
    async def _before_recover_phishdestroy(self) -> None:
        await self.bot.wait_until_ready()

    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) -> None:
        # Raw, not on_message_edit: that only fires for the ~1000 cached messages, so on a busy server a link
        # edited into an older message was never re-checked. Unfurl updates re-check too, which is harmless
        # because edits use a throwaway burst state.
        after, before = payload.new_message, payload.cached_message
        if after is None or (
            before is not None and before.content == after.content and before.attachments == after.attachments
        ):
            return
        new_files = edit_added_files(
            before, after, max_age=self._settings().moderation_image_burst_purge_seconds
        )
        await self._inspect_message(after, is_edit=True, new_files=new_files)


def setup(bot: discord.Bot):
    bot.add_cog(ModerationCog(bot))

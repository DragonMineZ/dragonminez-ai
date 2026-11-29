import logging

import discord
from discord.ext import tasks

from bulmaai.services import panel_logs, patreon_members
from bulmaai.utils.lifecycle import ReloadableCog

log = logging.getLogger(__name__)

SYNC_INTERVAL_MINUTES = 60
SHADOW_LOG_LINES = 50


class PatreonMembersCog(ReloadableCog):
    """Keeps patreon_members (campaign members by their connected Discord account) in step with Patreon, then runs the
    shadow role check. Read-only: it changes no roles or whitelist entries."""

    def __init__(self, bot: discord.Bot):
        self.bot = bot

    async def on_startup(self) -> None:
        settings = self.bot.settings
        if not settings.PATREON_CREATOR_TOKEN or not settings.PATREON_CAMPAIGN_ID:
            log.info("Patreon creator token or campaign id missing; member sync is off")
            return
        if not self.sync_members.is_running():
            self.sync_members.start()

    async def on_shutdown(self) -> None:
        self.sync_members.cancel()

    @tasks.loop(minutes=SYNC_INTERVAL_MINUTES)
    async def sync_members(self) -> None:
        await self.sync_once()

    async def sync_once(self) -> int | None:
        """Members stored, or None when the sync failed or was skipped (the stored list is then left alone)."""
        settings = self.bot.settings
        try:
            members = await patreon_members.fetch_all_members(
                creator_token=settings.PATREON_CREATOR_TOKEN, campaign_id=settings.PATREON_CAMPAIGN_ID
            )
        except Exception as exc:
            log.warning("Patreon member sync failed: %s", exc)
            return None
        if not members:
            # Never wipe the table on an empty answer (a token missing a scope reads as nobody connected).
            log.warning("Patreon member sync found no members with Discord connected; kept the stored list")
            return None
        await patreon_members.replace_all(members)
        log.info("Patreon member sync stored %d members", len(members))
        try:
            await self.shadow_check(members)
        except Exception:
            log.exception("Patreon shadow role check failed")
        try:
            await self.entitlement_snapshot(members)
        except Exception:
            log.exception("Patreon entitlement snapshot failed")
        return len(members)

    async def shadow_check(self, members: list[patreon_members.PatreonMember]) -> list[patreon_members.RoleDiff] | None:
        """Shadow mode (step 2 of replacing the Patreon bot): who should hold which tier role vs. who does. Logged to
        the panel when the set changes; no role is touched."""
        settings = self.bot.settings
        guild = self.bot.get_guild(settings.panel_guild_id) if settings.panel_guild_id else None
        if guild is None:
            return None
        candidates = {m.discord_user_id: guild.get_member(m.discord_user_id) for m in members}
        for role_id in patreon_members.tier_roles(settings):
            role = guild.get_role(role_id)
            for holder in getattr(role, "members", ()):
                candidates[holder.id] = holder
        diffs = patreon_members.role_diffs(
            members,
            [m for m in candidates.values() if m is not None],
            settings,
            skip_role_ids=settings.dev_jar_tester_role_ids,
        )
        if diffs != getattr(self, "_last_diffs", None):
            self._last_diffs = diffs
            lines = "\n".join(diff.line() for diff in diffs[:SHADOW_LOG_LINES])
            more = f"\n…and {len(diffs) - SHADOW_LOG_LINES} more" if len(diffs) > SHADOW_LOG_LINES else ""
            await panel_logs.record("patreon", f"Shadow role check: {len(diffs)} differences", lines + more)
        return diffs

    async def entitlement_snapshot(self, members: list[patreon_members.PatreonMember]) -> dict | None:
        """Shadow mode: who Patreon entitles to the patron role vs who holds it, stored as one panel snapshot.
        Skipped (INFO) when the guild's member cache is missing or incomplete. Changes nothing, sends nothing."""
        settings = self.bot.settings
        guild = self.bot.get_guild(settings.panel_guild_id) if settings.panel_guild_id else None
        if guild is None:
            log.info("Patreon entitlement snapshot skipped: main guild not available")
            return None
        diff = patreon_members.entitlement_diff(
            members, guild, settings, skip_role_ids=settings.dev_jar_tester_role_ids
        )
        if diff is None:
            log.info("Patreon entitlement snapshot skipped: guild member cache is empty or incomplete")
            return None
        await patreon_members.store_role_diff(diff)
        log.info("Patreon entitlement snapshot stored: %s", diff["counts"])
        return diff

    @sync_members.before_loop
    async def _before_sync_members(self) -> None:
        await self.bot.wait_until_ready()


def setup(bot: discord.Bot) -> None:
    bot.add_cog(PatreonMembersCog(bot))

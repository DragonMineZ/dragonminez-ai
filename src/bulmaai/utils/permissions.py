from collections.abc import Sequence

import discord

from bulmaai.config import Settings, load_settings


def is_allowed_guild_id(guild_id: int | None, settings: Settings) -> bool:
    return guild_id is not None and guild_id in (settings.panel_guild_id, settings.dev_guild_id)


def in_main_guild(member: discord.Member, settings: Settings) -> bool:
    """The bot is public (Discord requires it for verified apps), so a member object can come from any
    server it was added to; only the main server (and the dev server, when set) may grant anything."""
    return is_allowed_guild_id(getattr(getattr(member, "guild", None), "id", None), settings)


def is_admin(member: discord.Member, *, settings: Settings | None = None) -> bool:
    # DMs and user-installs hand us a discord.User, which has no guild_permissions.
    if not getattr(getattr(member, "guild_permissions", None), "administrator", False):
        return False
    return in_main_guild(member, settings or load_settings())


def has_any_allowed_role(member: discord.Member, role_ids: Sequence[int]) -> bool:
    allowed = {int(role_id) for role_id in role_ids}
    return any(r.id in allowed for r in getattr(member, "roles", []))


def is_staff(member: discord.Member, *, settings: Settings | None = None) -> bool:
    active_settings = settings or load_settings()
    staff_roles = set(active_settings.discord_staff_role_ids)
    for role in getattr(member, "roles", []):
        if role.id in staff_roles:
            return True
    return False


def has_patreon_access_role(
    member: discord.Member,
    *,
    settings: Settings | None = None,
) -> bool:
    active_settings = settings or load_settings()
    return has_any_allowed_role(member, active_settings.patreon_access_role_ids)


PATRON_KNOWLEDGE_CHANNEL_KINDS = frozenset({"ticket", "dm"})


def is_patron_audience(member: discord.Member | None, settings: Settings) -> bool:
    """Patrons, testers and staff: who patron-only knowledge docs are for. An unknown member (None) is not."""
    return member is not None and (
        is_staff(member, settings=settings)
        or has_patreon_access_role(member, settings=settings)
        or has_any_allowed_role(member, settings.dev_jar_tester_role_ids)
    )


def can_read_patron_knowledge(member: discord.Member | None, channel_kind: str | None, settings: Settings) -> bool:
    """Whether a support answer may draw on patron-only knowledge: only for a patron, tester or staff member, and only
    where nobody else reads it (a ticket or a DM). Public channels, threads, /ask and log diagnosis never do."""
    return channel_kind in PATRON_KNOWLEDGE_CHANNEL_KINDS and is_patron_audience(member, settings)


BRUNO_ID = 348174141121101824


def is_bruno(member: discord.Member) -> bool:
    return member.id == BRUNO_ID


def staff_role_ids(settings) -> set[int]:
    """The panel's owner/admin/moderator/helper roles."""
    return {
        int(role_id)
        for group in (
            settings.panel_owner_role_ids,
            settings.panel_admin_role_ids,
            settings.panel_moderator_role_ids,
            settings.panel_helper_role_ids,
        )
        for role_id in group
    }


def has_staff_rank(member, settings) -> bool:
    """Helper or above (Bruno, or any panel staff role)."""
    return is_bruno(member) or bool({role.id for role in getattr(member, "roles", [])} & staff_role_ids(settings))


def pinged_staff_ids(message: discord.Message, settings) -> list[int]:
    """Staff a non-staff author mentioned by typing <@user>. Reply pings and role pings don't count."""
    if not message.raw_mentions or has_staff_rank(message.author, settings):
        return []
    guild = message.guild
    return [
        user_id
        for user_id in dict.fromkeys(message.raw_mentions)
        if (target := guild.get_member(user_id)) is not None and has_staff_rank(target, settings)
    ]


def can_use_ai_support(
    member: discord.Member,
    *,
    settings: Settings | None = None,
) -> bool:
    active_settings = settings or load_settings()
    return (
        is_bruno(member)
        or is_staff(member, settings=active_settings)
        or has_any_allowed_role(member, active_settings.ai_support_allowed_role_ids)
    )

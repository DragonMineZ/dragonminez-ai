"""Every campaign member with a Discord account connected in Patreon, synced from the creator API.

The Patreon bot gives roles off the same connection; this lets Bulma, staff and the ticket panel's Patreon check
look anyone up by Discord id, linked with /patreon link or not."""

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from bulmaai.database.db import get_pool
from bulmaai.services.http import request
from bulmaai.services.patreon_access import PATREON_API_BASE, _parse_datetime, _relationship_ids

log = logging.getLogger(__name__)

PAGE_SIZE = 1000
MAX_PAGES = 100  # ponytail: 100k members; raise it if the campaign ever gets that big


@dataclass(frozen=True, slots=True)
class PatreonMember:
    member_id: str
    discord_user_id: int
    patron_status: str | None
    tier_ids: tuple[str, ...]
    tier_titles: tuple[str, ...]
    last_charge_date: datetime | None
    last_charge_status: str | None
    next_charge_date: datetime | None


def _discord_id(user: Mapping[str, Any] | None) -> int | None:
    connections = ((user or {}).get("attributes") or {}).get("social_connections") or {}
    raw = (connections.get("discord") or {}).get("user_id")
    try:
        return int(raw) if raw else None
    except (TypeError, ValueError):
        return None


def parse_members_page(payload: Mapping[str, Any]) -> list[PatreonMember]:
    """Members of one /campaigns/{id}/members page that have Discord connected and ever pledged."""
    included = payload.get("included") or []
    users = {str(item.get("id")): item for item in included if isinstance(item, dict) and item.get("type") == "user"}
    titles = {
        str(item.get("id")): (item.get("attributes") or {}).get("title") or ""
        for item in included
        if isinstance(item, dict) and item.get("type") == "tier"
    }
    members = []
    for data in payload.get("data") or []:
        if not isinstance(data, dict) or data.get("type") != "member":
            continue
        attrs = data.get("attributes") or {}
        user_ids = _relationship_ids(data, "user")
        discord_id = _discord_id(users.get(user_ids[0]) if user_ids else None)
        if discord_id is None or not attrs.get("patron_status"):
            continue  # no Discord connected, or a free follower who never pledged
        tier_ids = _relationship_ids(data, "currently_entitled_tiers")
        members.append(
            PatreonMember(
                member_id=str(data["id"]),
                discord_user_id=discord_id,
                patron_status=attrs.get("patron_status"),
                tier_ids=tier_ids,
                tier_titles=tuple(titles[tier] for tier in tier_ids if titles.get(tier)),
                last_charge_date=_parse_datetime(attrs.get("last_charge_date")),
                last_charge_status=attrs.get("last_charge_status"),
                next_charge_date=_parse_datetime(attrs.get("next_charge_date")),
            )
        )
    return members


async def fetch_all_members(*, creator_token: str, campaign_id: str) -> list[PatreonMember]:
    """Every page; raises on any failure so a partial list never replaces the stored one."""
    url: str | None = f"{PATREON_API_BASE}/campaigns/{campaign_id}/members"
    params: dict[str, str] | None = {
        "include": "user,currently_entitled_tiers",
        "fields[member]": "patron_status,last_charge_date,last_charge_status,next_charge_date",
        "fields[user]": "social_connections",
        "fields[tier]": "title",
        "page[count]": str(PAGE_SIZE),
    }
    members: list[PatreonMember] = []
    for _ in range(MAX_PAGES):
        response = await request("GET", url, headers={"Authorization": f"Bearer {creator_token}"}, params=params)
        response.raise_for_status()
        payload = response.json()
        members.extend(parse_members_page(payload))
        url = ((payload.get("links") or {}).get("next")) or None
        params = None  # the next link carries the query and cursor
        if url is None:
            return members
    raise RuntimeError(f"Patreon member list has more than {MAX_PAGES} pages")


async def replace_all(members: list[PatreonMember]) -> None:
    """Store a full sync: upsert every member, drop the ones Patreon no longer lists."""
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await conn.executemany(
            """
            INSERT INTO patreon_members (member_id, discord_user_id, patron_status, tier_ids, tier_titles,
                                         last_charge_date, last_charge_status, next_charge_date, synced_at)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, now())
            ON CONFLICT (member_id) DO UPDATE SET
                discord_user_id = EXCLUDED.discord_user_id, patron_status = EXCLUDED.patron_status,
                tier_ids = EXCLUDED.tier_ids, tier_titles = EXCLUDED.tier_titles,
                last_charge_date = EXCLUDED.last_charge_date, last_charge_status = EXCLUDED.last_charge_status,
                next_charge_date = EXCLUDED.next_charge_date, synced_at = now()
            """,
            [
                (
                    m.member_id, m.discord_user_id, m.patron_status, list(m.tier_ids), list(m.tier_titles),
                    m.last_charge_date, m.last_charge_status, m.next_charge_date,
                )
                for m in members
            ],
        )
        await conn.execute(
            "DELETE FROM patreon_members WHERE NOT (member_id = ANY($1::text[]))", [m.member_id for m in members]
        )


async def get_member_by_discord(discord_user_id: int) -> PatreonMember | None:
    """The member connected to this Discord account; an active patron wins over an old membership."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT * FROM patreon_members WHERE discord_user_id = $1
            ORDER BY (patron_status = 'active_patron') DESC, last_charge_date DESC NULLS LAST LIMIT 1
            """,
            discord_user_id,
        )
    if row is None:
        return None
    return PatreonMember(
        member_id=row["member_id"],
        discord_user_id=row["discord_user_id"],
        patron_status=row["patron_status"],
        tier_ids=tuple(row["tier_ids"] or ()),
        tier_titles=tuple(row["tier_titles"] or ()),
        last_charge_date=row["last_charge_date"],
        last_charge_status=row["last_charge_status"],
        next_charge_date=row["next_charge_date"],
    )


async def has_synced() -> bool:
    """False until the first sync stored anyone; until then "not found" means nothing."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        return bool(await conn.fetchval("SELECT EXISTS (SELECT 1 FROM patreon_members)"))


def is_entitled(member: PatreonMember | None, eligible_tier_ids) -> bool:
    eligible = {str(tier) for tier in eligible_tier_ids}
    return bool(member and member.patron_status == "active_patron" and eligible.intersection(member.tier_ids))


def is_test_user(discord_user_id: int, settings) -> bool:
    return discord_user_id in tuple(getattr(settings, "patreon_test_user_ids", ()) or ())


def _test_member(discord_user_id: int, settings) -> PatreonMember:
    """A stand-in active, paid patron on the first eligible and first perk tier, for testing without Patreon."""
    from datetime import datetime, timezone

    return PatreonMember(
        member_id=f"test-{discord_user_id}",
        discord_user_id=discord_user_id,
        patron_status="active_patron",
        tier_ids=tuple(settings.patreon_eligible_tier_ids)[:1],
        tier_titles=tuple(getattr(settings, "patreon_perk_tier_titles", ()) or ("Test tier",))[:1],
        last_charge_date=datetime.now(timezone.utc),
        last_charge_status="Paid",
        next_charge_date=None,
    )


TIER_ORDER = ("supporter", "contributor", "benefactor")


def tier_roles(settings) -> dict[int, str]:
    """Discord role id → tier key, for the tier roles that are configured."""
    pairs = (
        (getattr(settings, "patreon_supporter_role_id", None), "supporter"),
        (getattr(settings, "patreon_contributor_role_id", None), "contributor"),
        (getattr(settings, "patreon_benefactor_role_id", None), "benefactor"),
    )
    return {int(role_id): tier for role_id, tier in pairs if role_id}


def top_tier(tiers) -> str | None:
    """The highest of these tier keys (unknown ones ignored), or None."""
    ranked = [TIER_ORDER.index(tier) for tier in tiers if tier in TIER_ORDER]
    return TIER_ORDER[max(ranked)] if ranked else None


def role_tier(roles, settings) -> str | None:
    """The highest tier among a member's roles."""
    mapping = tier_roles(settings)
    return top_tier(mapping.get(getattr(role, "id", None)) for role in roles)


def pays(patron_status: str | None, last_charge_status: str | None) -> bool:
    """Active and not on a declined charge (the Patreon bot takes the role away on a decline)."""
    return patron_status == "active_patron" and str(last_charge_status or "").lower() != "declined"


def expected_tier(member: PatreonMember | None) -> str | None:
    """The tier role Patreon says this member should hold, read off the tier titles."""
    if member is None or not pays(member.patron_status, member.last_charge_status):
        return None
    return top_tier(title.strip().lower() for title in member.tier_titles)


@dataclass(frozen=True, slots=True)
class RoleDiff:
    user_id: int
    expected: str | None
    actual: str | None

    def line(self) -> str:
        return f"<@{self.user_id}>: should be {self.expected or 'no tier'}, has {self.actual or 'no tier role'}"


def role_diffs(members: list[PatreonMember], guild_members, settings, *, skip_role_ids=()) -> list[RoleDiff]:
    """Shadow check: everyone in the guild whose tier role doesn't match what Patreon says. Changes nothing.
    A member with several memberships counts by the best one; holders of skip_role_ids (testers) are left out."""
    expected: dict[int, str | None] = {}
    for member in members:
        tier = expected_tier(member)
        expected[member.discord_user_id] = top_tier((expected.get(member.discord_user_id), tier))
    configured = set(tier_roles(settings).values())  # a tier without a role set can't be checked yet
    expected = {user_id: tier if tier in configured else None for user_id, tier in expected.items()}
    skip_roles = {int(role_id) for role_id in skip_role_ids}
    test_ids = set(getattr(settings, "patreon_test_user_ids", ()) or ())
    diffs = []
    for guild_member in guild_members:
        if getattr(guild_member, "bot", False) or guild_member.id in test_ids:
            continue
        roles = getattr(guild_member, "roles", ())
        if skip_roles.intersection(getattr(role, "id", None) for role in roles):
            continue
        want, have = expected.get(guild_member.id), role_tier(roles, settings)
        if want != have:
            diffs.append(RoleDiff(guild_member.id, want, have))
    return sorted(diffs, key=lambda diff: diff.user_id)


async def lookup(discord_user_id: int, settings) -> PatreonMember | None:
    """get_member_by_discord, except test users (setting patreon_test_user_ids) always get the stand-in patron."""
    if is_test_user(discord_user_id, settings):
        return _test_member(discord_user_id, settings)
    return await get_member_by_discord(discord_user_id)


SAMPLE_LIMIT = 200
DIFF_RETENTION_DAYS = 30
DIFF_CATEGORIES = ("missing_role", "not_connected", "not_entitled", "not_in_server")


def entitlement_diff(members: list[PatreonMember], guild, settings, *, skip_role_ids=()) -> dict | None:
    """Shadow check on the patron role itself: who Patreon entitles vs who holds one of `patreon_access_role_ids`.
    None when the guild's member cache is empty or not fully chunked (the numbers would be wrong). Changes nothing."""
    cache = list(getattr(guild, "members", None) or ())
    if not cache or getattr(guild, "chunked", True) is False:
        return None
    access_ids = {int(role_id) for role_id in settings.patreon_access_role_ids}
    skip_roles = {int(role_id) for role_id in skip_role_ids}
    test_ids = set(getattr(settings, "patreon_test_user_ids", ()) or ())
    by_user: dict[int, PatreonMember] = {}
    for member in members:
        current = by_user.get(member.discord_user_id)
        if current is None or (is_entitled(member, settings.patreon_eligible_tier_ids) and not is_entitled(
                current, settings.patreon_eligible_tier_ids)):
            by_user[member.discord_user_id] = member
    entitled = {uid for uid, m in by_user.items() if is_entitled(m, settings.patreon_eligible_tier_ids)}

    people = {person.id: person for person in cache if not getattr(person, "bot", False)}
    holders, skipped = set(), 0
    for uid, person in people.items():
        if access_ids & {getattr(role, "id", None) for role in getattr(person, "roles", ())}:
            holders.add(uid)
    testers = {
        uid for uid in holders
        if uid in test_ids or skip_roles & {getattr(role, "id", None) for role in people[uid].roles}
    }
    skipped = len(testers)
    holders -= testers
    found: dict[str, list[int]] = {category: [] for category in DIFF_CATEGORIES}
    statuses: dict[str, int] = {}
    for uid in sorted(entitled):
        if uid not in people:
            found["not_in_server"].append(uid)
        elif uid not in holders and uid not in testers:
            found["missing_role"].append(uid)
    for uid in sorted(holders):
        if uid in entitled:
            continue
        row = by_user.get(uid)
        if row is None:
            found["not_connected"].append(uid)
        else:
            found["not_entitled"].append(uid)
            key = row.patron_status or "none"
            statuses[key] = statuses.get(key, 0) + 1
    counts = {category: len(ids) for category, ids in found.items()}
    counts.update(
        extra_role=counts["not_connected"] + counts["not_entitled"], skipped_testers=skipped,
        entitled=len(entitled), role_holders=len(holders) + skipped, not_entitled_by_status=statuses,
    )
    return {"counts": counts, "samples": {c: [str(uid) for uid in ids[:SAMPLE_LIMIT]] for c, ids in found.items()}}


async def store_role_diff(diff: dict) -> None:
    """One snapshot per sync; snapshots older than DIFF_RETENTION_DAYS go away on insert."""
    pool = await get_pool()
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "INSERT INTO patreon_role_diffs (counts, samples) VALUES ($1::jsonb, $2::jsonb)",
            json.dumps(diff["counts"]), json.dumps(diff["samples"]),
        )
        await conn.execute(
            "DELETE FROM patreon_role_diffs WHERE created_at < now() - make_interval(days => $1)", DIFF_RETENTION_DAYS
        )


def _json(value) -> dict:
    return json.loads(value) if isinstance(value, str) else dict(value or {})


async def role_diff_history(days: int = 14) -> dict:
    """The newest snapshot (counts and samples) plus the counts of every snapshot in the last `days` days."""
    pool = await get_pool()
    latest = await pool.fetchrow("SELECT created_at, counts, samples FROM patreon_role_diffs ORDER BY created_at DESC LIMIT 1")
    rows = await pool.fetch(
        "SELECT created_at, counts FROM patreon_role_diffs WHERE created_at >= now() - make_interval(days => $1) "
        "ORDER BY created_at", days,
    )
    return {
        "latest": None if latest is None else {
            "created_at": latest["created_at"], "counts": _json(latest["counts"]), "samples": _json(latest["samples"])},
        "history": [{"created_at": r["created_at"], "counts": _json(r["counts"])} for r in rows],
    }

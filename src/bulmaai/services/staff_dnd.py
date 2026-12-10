"""Staff who set /dnd: members who ping them get a short notice (cogs/staff_dnd.py). Discord's own DND status
needs the presences intent, which a verified bot only gets after Discord approves it, so staff opt in here."""

from bulmaai.database.db import get_pool


async def toggle(user_id: int) -> bool:
    """Flips the flag; returns whether it is now on."""
    pool = await get_pool()
    deleted = await pool.execute("DELETE FROM staff_dnd WHERE user_id = $1", user_id)
    if deleted != "DELETE 0":
        return False
    await pool.execute("INSERT INTO staff_dnd (user_id) VALUES ($1) ON CONFLICT DO NOTHING", user_id)
    return True


async def any_on(user_ids: list[int]) -> bool:
    if not user_ids:
        return False
    return bool(await (await get_pool()).fetchval("SELECT EXISTS (SELECT 1 FROM staff_dnd WHERE user_id = ANY($1::bigint[]))", user_ids))

"""Live check of the "send '.', then edit the scam screenshots in" bypass.

Runs the real ModerationCog in a throwaway Discord server against a throwaway database, three times (message
cache on, cache off, cache and member intent off), and records what Discord really sends for each edit.

    PYTHONPATH=src py scripts/e2e_edit_bypass.py        # needs e2e.env at the repo root

e2e.env (matched by .gitignore's *.env, never committed):
    E2E_DISCORD_TOKEN=...   token of a test bot that is in the test server
    E2E_GUILD_ID=...        the test server
    E2E_CHANNEL_ID=...      a text channel there the bot can see, write, attach files and delete in
    E2E_POSTGRES_DSN=postgresql://user:password@127.0.0.1:5433/bulma_e2e   (the database name must contain "e2e")

Exit 0 = every expectation held. The JSON report goes to docs/e2e/ (gitignored).
The test bot's own messages are treated as human here (discord.Member.bot is patched in this process only):
the real cog ignores bots, and driving it with a user account would be self-botting.
"""

import asyncio
import io
import json
import logging
import os
import random
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = ("E2E_DISCORD_TOKEN", "E2E_GUILD_ID", "E2E_CHANNEL_ID", "E2E_POSTGRES_DSN")
SCAM_SEED, HARMLESS_SEED = 11, 22
NOTE = "e2e-edit-bypass"
GONE_WITHIN, SURVIVES_FOR = 20, 8
SESSIONS = (
    {"name": "cached", "max_messages": 1000, "members": True},
    {"name": "uncached", "max_messages": None, "members": True},
    {"name": "uncached-no-member-intent", "max_messages": None, "members": False},
)


def fail(message: str) -> None:
    print(f"e2e: {message}", file=sys.stderr)
    sys.exit(2)


def prepare_env() -> dict[str, str]:
    """Reads e2e.env and points the bot's own settings at the throwaway token and database BEFORE bulmaai loads."""
    load_dotenv(ROOT / "e2e.env", override=True)
    values = {name: os.environ.get(name, "").strip() for name in REQUIRED}
    missing = [name for name, value in values.items() if not value]
    if missing:
        fail(f"missing {', '.join(missing)} (see the docstring; put them in e2e.env)")
    database = urlparse(values["E2E_POSTGRES_DSN"]).path.lstrip("/")
    if "e2e" not in database.lower():
        fail(f"refusing to run: database {database!r} does not contain 'e2e'. This script writes to its database.")
    for name in ("E2E_GUILD_ID", "E2E_CHANNEL_ID"):
        if not values[name].isdigit():
            fail(f"{name} must be a numeric id")
    os.environ["DISCORD_TOKEN"] = values["E2E_DISCORD_TOKEN"]
    os.environ["PGDSN"] = values["E2E_POSTGRES_DSN"]  # the bot reads its database from PGDSN (settings.POSTGRES_DSN)
    os.environ.setdefault("ANTHROPIC_API_KEY", "e2e-unused")
    os.environ.setdefault("GH_APP_PRIVATE_KEY_PEM", "e2e-unused")
    return values


class _EventLog(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.hits = 0

    def emit(self, record: logging.LogRecord) -> None:
        if getattr(record, "event", None) == "moderation_edit_added_files":
            self.hits += 1


def e2e_settings(base):
    """The real settings with everything that could leak into production or add noise switched off."""
    return replace(
        base,
        moderation_enabled=True,
        moderation_scam_images_enabled=True,
        moderation_scam_images_enforce=True,
        moderation_scam_image_ai_enabled=False,
        moderation_log_channel_id=None,
        moderation_exempt_role_ids=(),
        moderation_excluded_channel_ids=(),
        moderation_disabled_filters=(),
        moderation_filter_rules="",
        moderation_image_burst_count=0,
        phishdestroy_enabled=False,
    )


def image(seed: int, name: str):
    """A deterministic picture with real structure (flat or noisy ones hash badly)."""
    from PIL import Image, ImageDraw

    import discord

    rng = random.Random(seed)
    picture = Image.new("RGB", (640, 480), tuple(rng.randrange(256) for _ in range(3)))
    draw = ImageDraw.Draw(picture)
    for _ in range(14):
        x, y = rng.randrange(560), rng.randrange(400)
        box = (x, y, x + rng.randrange(40, 200), y + rng.randrange(40, 200))
        shape = draw.rectangle if rng.random() < 0.5 else draw.ellipse
        shape(box, fill=tuple(rng.randrange(256) for _ in range(3)))
    buffer = io.BytesIO()
    picture.save(buffer, "PNG")
    buffer.seek(0)
    return discord.File(buffer, filename=name)


async def vanished(channel, message_id: int, seconds: float) -> bool:
    import discord

    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            await channel.fetch_message(message_id)
        except discord.NotFound:
            return True
        await asyncio.sleep(1)
    return False


async def seed_scam_hash(channel) -> None:
    """Learns the scam picture the way the bot's own staff click does: from Discord's copy of a real upload."""
    from bulmaai.services import scam_images

    await scam_images.remove_by_note(NOTE)
    await scam_images.load()
    control = await channel.send("e2e seed", file=image(SCAM_SEED, "e2e-scam.png"))
    try:
        value = await scam_images.hash_attachment(control.attachments[0])
        if value is None:
            fail("could not hash the control upload (is Pillow installed and can this machine reach Discord's CDN?)")
        await scam_images.add(value, source="e2e", note=NOTE)
        await scam_images.load()
    finally:
        await control.delete()


async def scenarios(channel, events: _EventLog, tag: str) -> list[dict]:
    """Each: (name, expectation, what happened). 'gone' = the bot deleted it."""
    results: list[dict] = []
    sent: list = []

    async def post(content: str, **kwargs):
        message = await channel.send(content, **kwargs)
        sent.append(message)
        return message

    def record(name: str, expected_gone: bool, was_gone: bool, **extra) -> None:
        results.append({"name": name, "expected_gone": expected_gone, "was_gone": was_gone, "ok": expected_gone == was_gone, **extra})

    # The bug: a plain message with the known scam picture edited in.
    message = await post(f"e2e {tag} plain")
    await asyncio.sleep(2)
    if await vanished(channel, message.id, 1):
        record("edit adds known scam image", True, False, note="removed before the edit, scenario invalid")
    else:
        before = events.hits
        await message.edit(file=image(SCAM_SEED, "e2e-scam.png"))
        gone = await vanished(channel, message.id, GONE_WITHIN)
        record("edit adds known scam image", True, gone, edit_path_ran=events.hits > before)

    # Controls: nothing innocent may be deleted.
    message = await post(f"e2e {tag} harmless files edit")
    await asyncio.sleep(2)
    await message.edit(file=image(HARMLESS_SEED, "e2e-ok.png"))
    record("edit adds a harmless image", False, await vanished(channel, message.id, SURVIVES_FOR))

    message = await post(f"e2e {tag} typo", file=image(HARMLESS_SEED, "e2e-ok.png"))
    await asyncio.sleep(2)
    await message.edit(content=f"e2e {tag} typo fixed")
    record("typo fix on a harmless image message", False, await vanished(channel, message.id, SURVIVES_FOR))

    for message in sent:
        try:
            await message.delete()
        except Exception:
            pass
    return results


async def run_session(config: dict, settings, values: dict[str, str], events: _EventLog) -> dict:
    import discord

    from bulmaai.cogs.moderation import ModerationCog

    intents = discord.Intents.default()
    intents.message_content = True
    intents.members = config["members"]
    bot = discord.Bot(intents=intents, max_messages=config["max_messages"], auto_sync_commands=False)
    bot.settings = settings
    bot.add_cog(ModerationCog(bot))

    raw_edits: list[dict] = []
    ready = asyncio.Event()

    async def on_ready() -> None:
        ready.set()

    async def on_raw_message_edit(payload) -> None:
        data = payload.data
        raw_edits.append(
            {
                "payload_keys": sorted(data),
                "has_member": "member" in data,
                "has_attachments_key": "attachments" in data,
                "attachments_in_payload": len(data.get("attachments") or []),
                "edited_timestamp_set": data.get("edited_timestamp") is not None,
                "author_is_member": isinstance(payload.new_message.author, discord.Member),
                "original_cached": payload.cached_message is not None,
            }
        )

    bot.add_listener(on_ready, "on_ready")
    bot.add_listener(on_raw_message_edit, "on_raw_message_edit")
    task = asyncio.create_task(bot.start(values["E2E_DISCORD_TOKEN"]))
    try:
        await asyncio.wait_for(ready.wait(), 90)
        guild = bot.get_guild(int(values["E2E_GUILD_ID"]))
        channel = guild.get_channel(int(values["E2E_CHANNEL_ID"])) if guild else None
        if channel is None:
            fail("the test bot cannot see that guild/channel (invited? ids right?)")
        wanted = ("view_channel", "send_messages", "attach_files", "manage_messages", "read_message_history")
        permissions = channel.permissions_for(guild.me)
        lacking = [name for name in wanted if not getattr(permissions, name)]
        if lacking:
            fail(f"the test bot lacks {', '.join(lacking)} in that channel")
        if config["name"] == SESSIONS[0]["name"]:
            await seed_scam_hash(channel)
        results = await scenarios(channel, events, config["name"])
    finally:
        await bot.close()
        await asyncio.gather(task, return_exceptions=True)
    return {"session": config["name"], "results": results, "raw_edit_events": raw_edits}


async def main() -> int:
    values = prepare_env()
    import discord

    from bulmaai.config import load_settings
    from bulmaai.database import db as db_module
    from bulmaai.database.db import close_db_pool, init_db_pool
    from bulmaai.services import db_schema, scam_images

    discord.Member.bot = property(lambda self: False)
    events = _EventLog()
    logging.getLogger("bulmaai.cogs.moderation").addHandler(events)
    logging.getLogger("bulmaai.cogs.moderation").setLevel(logging.INFO)

    settings = e2e_settings(load_settings())
    effective = urlparse(db_module._build_dsn()).path.lstrip("/")
    if "e2e" not in effective.lower():
        fail(f"refusing to run: the bot would connect to {effective!r}, not the e2e database")
    await init_db_pool()
    await db_schema.ensure_schema()
    sessions = []
    try:
        for config in SESSIONS:
            print(f"e2e: session {config['name']} ...", flush=True)
            sessions.append(await run_session(config, settings, values, events))
    finally:
        await scam_images.remove_by_note(NOTE)
        await close_db_pool()

    ok = all(result["ok"] for session in sessions for result in session["results"])
    report = {"ran_at": datetime.now(timezone.utc).isoformat(), "py_cord": discord.__version__, "ok": ok, "sessions": sessions}
    out = ROOT / "docs" / "e2e"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"report-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    for session in sessions:
        for result in session["results"]:
            print(f"  [{'PASS' if result['ok'] else 'FAIL'}] {session['session']:<26} {result['name']}")
    print(f"e2e: {'ALL EXPECTATIONS HELD' if ok else 'FAILED'}; report: {path}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

"""Auto-parses DragonMineZ player-state dumps uploaded to Discord: 2.x ``/dmzdebug`` and 3.0 ``/dmz report``.

A dev runs ``/dmzdebug`` (2.x) in-game and grabs ``<player>.log`` (or the JSON sidecar),
or ``/dmz report [scope] [player]`` (3.0) and grabs ``dmzdebug/<player>.json``, and
uploads it here. This cog detects such a file *by content* (not extension), parses
it (:mod:`bulmaai.utils.dmzdebug_parser`) and replies with a compact diagnostic
card: core stats, form, active modifiers, quest progress, and — for 2.x — a
party client-vs-server desync detector (see ``AI/dmzdebug-discord-parsing.md`` §7).
"""

import asyncio
import logging
from collections import Counter

import discord
from discord.ext import commands

from bulmaai.services import log_pages
from bulmaai.services.ai_guard import defang
from bulmaai.utils import dmzdebug_diagnostics as diag
from bulmaai.utils.dmzdebug_parser import (
    DebugReport,
    as_bool,
    as_number,
    detect_format,
    dmz_group,
    looks_like_dmzdebug,
    parse_debug,
)
from bulmaai.utils.forwards import full_attachments
from bulmaai.ui.v2 import TEXT_LIMIT, card, fit, head, trim

log = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = (".log", ".txt", ".json")
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB

_CORE_STATS = ("STR", "SKP", "RES", "VIT", "PWR", "ENE")
_STAT_LABELS = {
    "STR": "Strength", "SKP": "Ki Power", "RES": "Resistance",
    "VIT": "Vitality", "PWR": "Melee", "ENE": "Energy",
}

# Status booleans worth surfacing when set, with friendly labels.
_STATE_FLAGS: tuple[tuple[str, str], ...] = (
    ("AuraActive", "Aura on"),
    ("IsPermanentAura", "Permanent aura"),
    ("IsChargingKi", "Charging Ki"),
    ("Transforming", "Transforming"),
    ("IsBlocking", "Blocking"),
    ("IsStunned", "Stunned"),
    ("IsKnockedDown", "Knocked down"),
    ("IsFused", "Fused"),
    ("IsFusionLeader", "Fusion leader"),
    ("Descending", "Descending"),
    ("InKaioPlanet", "Kaio planet"),
    ("FriendlyFistEnabled", "Friendly fist"),
    ("IsStrikeLocked", "Strike locked"),
    ("AndroidUpgraded", "Android upgraded"),
    ("TailVisible", "Tail visible"),
    ("RenderKatana", "Katana out"),
)

# Resources shown (in order) when present, with friendly labels.
_RESOURCE_FIELDS: tuple[tuple[str, str], ...] = (
    ("CurrentEnergy", "Energy"),
    ("CurrentStamina", "Stamina"),
    ("CurrentPoise", "Poise"),
    ("Release", "Release"),
    ("ReleaseLimit", "Release cap"),
    ("Alignment", "Alignment"),
    ("ZenkaiCount", "Zenkai"),
    ("PendingAttributePoints", "Free attr pts"),
    ("TrainingPointsD", "TP"),
    ("DeathCount", "Deaths"),
)

# 3.0 /dmz report: the five base stats of the stats group, named as in the mod's en_us.json (stat.dragonminez.*).
_STATS_30: tuple[tuple[str, str], ...] = (
    ("str", "Strength"), ("res", "Resistance"), ("vit", "Vitality"), ("pwr", "Ki Power"), ("ene", "Energy"),
)

# 3.0 flags worth surfacing when set: (group path, key, label). Ticks count as set while above 0.
_STATE_FLAGS_30: tuple[tuple[str, str, str], ...] = (
    ("session", "charging_ki", "Charging Ki"),
    ("session", "flying", "Flying"),
    ("session", "stun_ticks", "Stunned"),
    ("session", "knockdown_ticks", "Knocked down"),
    ("session", "match_frozen", "Match frozen"),
    ("progression", "android_upgraded", "Android upgraded"),
    ("resources", "friendly_fist", "Friendly fist"),
)


# ── Formatting helpers ───────────────────────────────────────────────────────

def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def _fmt_num(value) -> str:
    """Render a leaf number without a trailing ``.0`` when it is integral."""
    n = as_number(value)
    if n is None:
        return str(value)
    if n == int(n):
        return f"{int(n):,}"
    return f"{n:,.2f}".rstrip("0").rstrip(".")


def _get(section, *keys):
    """Return the first present key from a section dict (order-insensitive)."""
    if not isinstance(section, dict):
        return None
    for k in keys:
        if k in section and section[k] not in (None, ""):
            return section[k]
    return None


def _member_names(members: list) -> str:
    """Render party members as a short, readable ``name (leader)`` list."""
    out = []
    for m in members[:6]:
        if not isinstance(m, dict):
            continue
        name = m.get("name") or m.get("uuid") or "unknown"
        out.append(f"👑 {name}" if m.get("leader") else str(name))
    extra = len(members) - 6
    if extra > 0:
        out.append(f"+{extra} more")
    return ", ".join(out)


# ── Card builder ─────────────────────────────────────────────────────────────

def _section(name: str, value: str) -> str:
    return f"**{name}**\n{value}"


def build_card(
    report: DebugReport, filename: str, file_size: int | None = None, page_url: str | None = None
) -> discord.ui.DesignerView:
    desync = diag.detect_party_desync(report)
    warnings = diag.collect_warnings(report, filename=filename, file_size=file_size)

    colour = discord.Colour.green()
    if desync or any("dead" in w or "Battle Power to max" in w for w in warnings):
        colour = discord.Colour.red()
    elif warnings:
        colour = discord.Colour.orange()

    # Member-uploaded file: no clickable links, pings or markdown tricks in anything we echo back.
    name = discord.utils.escape_markdown(defang(_truncate(report.player_name or "Unknown player", 80)))
    title = f"## 🐉 {name}\n{_identity(report)}"
    footer = f"-# 📄 {discord.utils.escape_markdown(_truncate(filename, 100))} · DMZ debug dump"
    groups = _groups_30(report, warnings) if report.generation == 3 else [
        [_warnings(warnings)],
        [_core_stats(report), _resources(report), _state(report), _form(report)],
        [_skills(report), _modifiers(report), _techniques(report)],
        [_quests(report), _party(report, desync)],
    ]
    blocks = ["\n".join(defang(part) for part in group if part) for group in groups]
    items: list = [head(defang(title))]
    for block in fit(blocks, TEXT_LIMIT - len(title) - len(footer)):
        items += [discord.ui.Separator(), block]
    items.append(footer)
    buttons = [discord.ui.Button(label="Full dump (24h)", emoji="📄", url=page_url)] if page_url else None
    return card(*items, color=colour, buttons=buttons)


def summary_for_ai(report: DebugReport) -> str:
    """The card's sections as plain text for the support AI; the raw dump never goes to the model."""
    if report.generation == 3:
        parts = [f"DragonMineZ 3.0 /dmz report of player {report.player_name or 'unknown'}", _identity(report)]
        parts += [part for group in _groups_30(report, diag.collect_warnings(report)) for part in group]
        return trim("\n".join(part for part in parts if part), 2000)
    parts = [
        f"/dmzdebug dump of player {report.player_name or 'unknown'}",
        _identity(report),
        _warnings(diag.collect_warnings(report)),
        _core_stats(report), _resources(report), _state(report), _form(report),
        _skills(report), _techniques(report), _modifiers(report),
        _quests(report), _party(report, diag.detect_party_desync(report)),
    ]
    return trim("\n".join(part for part in parts if part), 2000)


def _identity(report: DebugReport) -> str:
    lines: list[str] = []

    # Race / Gender / Class read like a character card and belong up top.
    char = report.sections.get("Character")
    if isinstance(char, dict):
        race = _get(char, "Race")
        gender = _get(char, "Gender")
        klass = _get(char, "Class")
        bits = [str(b) for b in (race, klass, gender) if b]
        if bits:
            lines.append("🧬 " + " · ".join(f"`{b}`" for b in bits))
    if report.generation == 3:
        identity = dmz_group(report, "identity") or {}
        bits = [_short(b) for b in (identity.get("race"), identity.get("class"), identity.get("gender")) if b]
        if bits:
            lines.append("🧬 " + " · ".join(f"`{b}`" for b in bits))

    if report.player_uuid:
        lines.append(f"🆔 `{report.player_uuid}`")
    if report.fmt == "json":
        meta = []
        if report.mod_version:
            meta.append(f"mod `{report.mod_version}`")
        if report.loader:
            meta.append(f"loader `{report.loader}`")
        if report.mc_version:
            meta.append(f"MC `{report.mc_version}`")
        if report.forge_version:
            meta.append(f"Forge `{report.forge_version}`")
        if meta:
            lines.append("⚙️ " + " · ".join(meta))
        if report.dimension:
            lines.append(f"🌍 {report.dimension}")
        if report.generated_at:
            lines.append(f"🕒 {report.generated_at}")
        if report.online is not None:
            lines.append("🟢 online" if report.online else "⚪ offline")
    if report.scope:
        lines.append(f"🔎 Scope: `{report.scope}`")

    return _truncate("\n".join(lines), 1024)  # sits under the card title


def _core_stats(report: DebugReport) -> str | None:
    stats = report.sections.get("Stats")
    if not isinstance(stats, dict) or not stats:
        return

    # Aligned monospace card: "Strength   500" so columns line up regardless of
    # value width. Two rows of three read comfortably on both desktop and mobile.
    present = [(k, stats[k]) for k in _CORE_STATS if k in stats]
    rows = [
        f"{_STAT_LABELS.get(k, k):<9} {_fmt_num(v):>12}"
        for k, v in present
    ]
    value = "```\n" + "\n".join(rows) + "\n```" if rows else "*(no core stats)*"

    derived_bits: list[str] = []
    if report.derived:
        d = report.derived
        if "battlePower" in d:
            derived_bits.append(f"⚡ **BP** {_fmt_num(d['battlePower'])}")
        if "level" in d:
            derived_bits.append(f"📈 **Lvl** {_fmt_num(d['level'])}")
        maxes = [
            f"{label} {_fmt_num(d[key])}"
            for label, key in (("HP", "maxHealth"), ("EN", "maxEnergy"), ("ST", "maxStamina"))
            if key in d
        ]
        if maxes:
            derived_bits.append("❤️ " + " / ".join(maxes))
    if derived_bits:
        value += "\n" + " · ".join(derived_bits)

    return _section("📊 Stats", _truncate(value, 1024))


def _resources(report: DebugReport) -> str | None:
    res = report.sections.get("Resources")
    if not isinstance(res, dict) or not res:
        return
    parts = []
    for key, label in _RESOURCE_FIELDS:
        if key in res:
            parts.append(f"**{label}** {_fmt_num(res[key])}")
    if parts:
        return _section("🔋 Resources", _truncate(" · ".join(parts), 1024))


def _state(report: DebugReport) -> str | None:
    status = report.sections.get("Status")
    if not isinstance(status, dict) or not status:
        return

    lines: list[str] = []
    alive = as_bool(status.get("IsAlive"))
    if alive is False:
        lines.append("💀 **Dead**")
    elif alive is True:
        lines.append("❤️ Alive")

    active = [label for key, label in _STATE_FLAGS if as_bool(status.get(key)) is True]
    if active:
        lines.append("🎏 " + " · ".join(active))

    if lines:
        return _section("🩺 State", _truncate("\n".join(lines), 1024))


def _skills(report: DebugReport) -> str | None:
    skills = report.sections.get("Skills")
    skill_list = skills.get("SkillsList") if isinstance(skills, dict) else None
    if not isinstance(skill_list, list) or not skill_list:
        return

    entries = []
    for s in skill_list:
        if not isinstance(s, dict):
            continue
        name = s.get("Name", "?")
        lvl = _fmt_num(s.get("Level")) if s.get("Level") is not None else "?"
        cap = s.get("MaxLevel")
        cap_txt = f"/{_fmt_num(cap)}" if cap is not None else ""
        star = "⭐" if as_bool(s.get("IsActive")) else ""
        entries.append(f"{star}`{name}` {lvl}{cap_txt}".strip())

    if entries:
        return _section(f"📚 Skills ({len(entries)})", _truncate(" · ".join(entries), 1024))


def _techniques(report: DebugReport) -> str | None:
    tech = report.sections.get("Techniques")
    if not isinstance(tech, dict) or not tech:
        return

    lines: list[str] = []
    slots = tech.get("EquippedSlots")
    if isinstance(slots, dict):
        equipped = [
            f"{i}:`{slots[f'Slot{i}']}`"
            for i in range(10)
            if isinstance(slots.get(f"Slot{i}"), str) and slots[f"Slot{i}"].strip()
        ]
        if equipped:
            lines.append("🎰 " + " · ".join(equipped))

    unlocked = tech.get("UnlockedTechniques")
    if isinstance(unlocked, list) and unlocked:
        kinds = Counter(str(t.get("TechClassType", "?")).lower() for t in unlocked if isinstance(t, dict))
        breakdown = " · ".join(f"{n} {kind}" for kind, n in kinds.most_common())
        lines.append(f"🔓 {len(unlocked)} unlocked" + (f" ({breakdown})" if breakdown else ""))

    if as_bool(tech.get("TechniqueCharging")):
        pct = tech.get("TechniqueChargePercent")
        charging = tech.get("ChargingTechniqueId") or "?"
        pct_txt = f" ({_fmt_num(pct)}%)" if pct is not None else ""
        lines.append(f"⚡ Charging `{charging}`{pct_txt}")

    if lines:
        return _section("🌀 Techniques", _truncate("\n".join(lines), 1024))


def _form(report: DebugReport) -> str | None:
    char = report.sections.get("Character")
    group = form = None
    if isinstance(char, dict):
        group = _get(char, "CurrentFormGroup")
        form = _get(char, "CurrentForm")
    if report.derived:
        group = group or report.derived.get("currentFormGroup")
        form = form or report.derived.get("currentForm")

    lines = [f"Current: `{group or '?'}` / `{form or '?'}`"] if group or form else []
    if isinstance(char, dict):
        selected = _get(char, "SelectedForm")
        if selected and selected != form:
            lines.append(f"Selected: `{_get(char, 'SelectedFormGroup') or '?'}` / `{selected}`")
        prev = _get(char, "PreviousForm")
        if prev:
            lines.append(f"Previous: `{prev}`")
        if stack := _get(char, "CurrentStackForm"):
            lines.append(f"Stack: `{_get(char, 'CurrentStackFormGroup') or '?'}` / `{stack}` (active)")
        elif stack := _get(char, "SelectedStackForm"):
            lines.append(f"Stack: `{_get(char, 'SelectedStackFormGroup') or '?'}` / `{stack}` (selected)")
        for key, label in (("FormMasteries", "🏅 Masteries"), ("StackFormMasteries", "🏅 Stack masteries")):
            masteries = char.get(key)
            if isinstance(masteries, dict) and masteries:
                # The full list is on the web page; the card names only the forms still below 100.
                low = [f"`{name}` {_fmt_num(v)}" for name, v in masteries.items() if (as_number(v) or 0) < 100]
                line = f"{label}: {len(masteries) - len(low)}/{len(masteries)} at 100"
                lines.append(line + (" · " + " · ".join(low[:6]) if low else ""))
    if lines:
        return _section("🔥 Forms", _truncate("\n".join(lines), 1024))


def _modifiers(report: DebugReport) -> str | None:
    lines: list[str] = []

    effects = report.sections.get("Effects")
    effect_list = effects.get("EffectsList") if isinstance(effects, dict) else None
    if isinstance(effect_list, list) and effect_list:
        names = []
        for e in effect_list[:6]:
            if isinstance(e, dict):
                nm = e.get("Name", "?")
                dur = e.get("Duration")
                names.append(f"{nm} ({_fmt_num(dur)}t)" if dur is not None else str(nm))
        lines.append("✨ **Effects:** " + ", ".join(names))

    cooldowns = diag.summarize_cooldowns(report)
    if cooldowns:
        cd_text = ", ".join(f"{name} {secs}s" for name, secs in cooldowns[:8])
        lines.append("⏳ **Cooldowns:** " + cd_text)

    bonus = report.sections.get("BonusStats")
    if isinstance(bonus, dict):
        active = [k for k, v in bonus.items() if isinstance(v, list) and v]
        if active:
            lines.append("➕ **BonusStats on:** " + ", ".join(sorted(active)))

    if lines:
        return _section("🧪 Active Modifiers", _truncate("\n".join(lines), 1024))


def _quests(report: DebugReport) -> str | None:
    q = report.quests
    lines: list[str] = []

    if isinstance(q, dict) and ("tracked" in q or "completed" in q):
        # Hand-written summary (text format).
        tracked = q.get("tracked")
        lines.append(f"🎯 Tracked: `{tracked}`" if tracked else "🎯 Tracked: none")
        counts = (
            f"✅ {len(q.get('completed') or [])} completed · "
            f"🔄 {len(q.get('in_progress') or [])} accepted · "
            f"❌ {len(q.get('failed') or [])} failed"
        )
        lines.append(counts)

    objectives = diag.tracked_quest_objectives(report)
    if objectives:
        obj_lines = []
        for idx, cur, req in objectives["objectives"][:6]:
            obj_lines.append(f"  `{idx}`: {_fmt_num(cur)}/{_fmt_num(req)}")
        if obj_lines:
            lines.append(f"📋 `{objectives['quest_id']}` ({objectives.get('status')}):")
            lines.extend(obj_lines)
        if objectives["unclaimed"]:
            lines.append("🎁 Unclaimed rewards: " + ", ".join(objectives["unclaimed"]))

    if lines:
        return _section("🗺️ Quests", _truncate("\n".join(lines), 1024))


def _party(report: DebugReport, desync: list[str]) -> str | None:
    party = report.party
    if not party and not desync:
        return

    lines: list[str] = []
    if party:
        client = party.get("client") or {}
        server = party.get("server") or {}
        c_members = client.get("members") or []
        s_members = server.get("members") or []
        c_in = "in party" if client.get("in_party") else "no party"
        s_in = "in party" if server.get("in_party") else "no party"
        lines.append(f"👤 **Client:** {c_in} ({len(c_members)} members)")
        if c_members:
            lines.append("   " + _member_names(c_members))
        lines.append(f"🖥️ **Server:** {s_in} ({len(s_members)} members)")
        if s_members:
            lines.append("   " + _member_names(s_members))

    if desync:
        lines.append("⚠️ **Desync detected:**")
        lines.extend(f"• {d}" for d in desync)
    elif party:
        lines.append("✅ Client and server party state agree.")

    return _section("🤝 Party", _truncate("\n".join(lines), 1024))


def _warnings(warnings: list[str]) -> str | None:
    if not warnings:
        return
    text = "\n".join(f"• {w}" for w in warnings[:8])
    return _section("🚨 Warnings", _truncate(text, 1024))


# ── 3.0 /dmz report blocks (data groups; keys at their default are left out by the mod) ──

def _groups_30(report: DebugReport, warnings: list[str]) -> list[list[str | None]]:
    """The card's blocks for a 3.0 report; groups with no block here are only on the web page. 3.0 has no party view."""
    return [
        [_warnings(warnings)],
        [_stats_30(report), _resources_30(report), _state_30(report), _forms_30(report)],
        [_skills_30(report), _modifiers_30(report), _techniques_30(report)],
        [_quests(report)],
    ]


def _short(resource_id) -> str:
    """A 3.0 id without the mod's own namespace (``dragonminez:fly`` → ``fly``); addon ids keep theirs."""
    return str(resource_id).removeprefix("dragonminez:")


def _stats_30(report: DebugReport) -> str | None:
    stats = dmz_group(report, "stats")
    lines: list[str] = []
    if stats is not None:
        rows = [f"{label:<10} {_fmt_num(stats.get(key, 0)):>12}" for key, label in _STATS_30]
        lines.append("```\n" + "\n".join(rows) + "\n```")
        lines.append(f"🎯 **AP** {_fmt_num(stats.get('attribute_points', 0))} unspent")

    d = report.derived or {}
    bits: list[str] = []
    if "battlePower" in d:
        bits.append(f"⚡ **BP** {_fmt_num(d['battlePower'])}")
    if "level" in d:
        bits.append(f"📈 **Lvl** {_fmt_num(d['level'])}")
    vitals = []
    if "health" in d or "maxHealth" in d:
        vitals.append(f"HP {_fmt_num(d.get('health', '?'))}/{_fmt_num(d.get('maxHealth', '?'))}")
    vitals += [f"{label} {_fmt_num(d[key])}" for label, key in (("EN", "maxEnergy"), ("ST", "maxStamina")) if key in d]
    if vitals:
        bits.append("❤️ " + " / ".join(vitals))
    if bits:
        lines.append(" · ".join(bits))
    if lines:
        return _section("📊 Stats", _truncate("\n".join(lines), 1024))


def _resources_30(report: DebugReport) -> str | None:
    d = report.derived or {}
    parts: list[str] = []
    res = dmz_group(report, "resources")
    if res is not None:
        for key, label, cap in (("energy", "Energy", "maxEnergy"), ("stamina", "Stamina", "maxStamina")):
            limit = f"/{_fmt_num(d[cap])}" if cap in d else ""
            parts.append(f"**{label}** {_fmt_num(res.get(key, 0))}{limit}")
        parts.append(f"**Release** {_fmt_num(res.get('release', 0))}")
        parts += [f"**{label}** {_fmt_num(res[key])}" for key, label in (
            ("release_limit", "Release cap"), ("sparking", "Sparking"), ("rage", "Rage")) if key in res]
    wallet = dmz_group(report, "wallet")
    if wallet is not None:
        parts.append(f"**Zeni** {_fmt_num(wallet.get('zeni', 0))}")
    progression = dmz_group(report, "progression")
    if progression is not None:
        parts.append(f"**Alignment** {_fmt_num(progression.get('alignment', 0))}")
        if progression.get("difficulty"):
            parts.append(f"**Difficulty** `{progression['difficulty']}`")
        parts.append(f"**Deaths** {_fmt_num(progression.get('death_count', 0))}")
    if parts:
        return _section("🔋 Resources", _truncate(" · ".join(parts), 1024))


def _state_30(report: DebugReport) -> str | None:
    lines: list[str] = []
    health = as_number((report.derived or {}).get("health"))
    afterlife = dmz_group(report, "afterlife") or {}
    if as_bool(afterlife.get("alive", True)) is False or (health is not None and health <= 0):
        lines.append("💀 **Dead**")
    elif health is not None:
        lines.append("❤️ Alive")
    active = [label for path, key, label in _STATE_FLAGS_30 if as_bool((dmz_group(report, path) or {}).get(key))]
    if active:
        lines.append("🎏 " + " · ".join(active))
    if lines:
        return _section("🩺 State", _truncate("\n".join(lines), 1024))


def _forms_30(report: DebugReport) -> str | None:
    forms = dmz_group(report, "forms")
    if forms is None:
        return
    active = forms.get("active")
    lines = [f"Current: `{_short(active)}`" if active else "Current: base"]
    if (selected := forms.get("selected")) and selected != active:
        lines.append(f"Selected: `{_short(selected)}`")
    if previous := forms.get("previous"):
        lines.append(f"Previous: `{_short(previous)}`")
    if stack := forms.get("stack_active"):
        lines.append(f"Stack: `{_short(stack)}` (active)")
    elif stack := forms.get("stack_selected"):
        lines.append(f"Stack: `{_short(stack)}` (selected)")
    owned = forms.get("owned")
    if isinstance(owned, list) and owned:
        lines.append(f"🔓 {len(owned)} owned")
    masteries = forms.get("masteries")
    if isinstance(masteries, dict) and masteries:
        # Each form has its own mastery cap (in its definition, not the report), so the card only lists values.
        shown = [f"`{_short(name)}` {_fmt_num(v)}" for name, v in list(masteries.items())[:6]]
        extra = len(masteries) - len(shown)
        lines.append("🏅 Masteries: " + " · ".join(shown) + (f" · +{extra} more" if extra > 0 else ""))
    return _section("🔥 Forms", _truncate("\n".join(lines), 1024))


def _skills_30(report: DebugReport) -> str | None:
    skills = dmz_group(report, "skills") or {}
    levels = skills.get("levels")
    if not isinstance(levels, dict) or not levels:
        return
    active = set(skills.get("active") or [])
    entries = [f"{'⭐' if sid in active else ''}`{_short(sid)}` {_fmt_num(lvl)}" for sid, lvl in levels.items()]
    return _section(f"📚 Skills ({len(entries)})", _truncate(" · ".join(entries), 1024))


def _techniques_30(report: DebugReport) -> str | None:
    tech = dmz_group(report, "techniques")
    if tech is None:
        return
    lines: list[str] = []
    slots = tech.get("slots")
    if isinstance(slots, list):
        equipped = [f"{i}:`{_short(s)}`" for i, s in enumerate(slots) if isinstance(s, str) and s.strip()]
        if equipped:
            lines.append("🎰 " + " · ".join(equipped))
    unlocked = tech.get("unlocked")
    if isinstance(unlocked, dict) and unlocked:
        kinds = Counter(str(t.get("kind") or "?").lower() for t in unlocked.values() if isinstance(t, dict))
        breakdown = " · ".join(f"{n} {kind}" for kind, n in kinds.most_common())
        lines.append(f"🔓 {len(unlocked)} unlocked" + (f" ({breakdown})" if breakdown else ""))
    if lines:
        return _section("🌀 Techniques", _truncate("\n".join(lines), 1024))


def _modifiers_30(report: DebugReport) -> str | None:
    lines: list[str] = []
    effects = dmz_group(report, "effects") or {}
    named = [e for e in effects.get("named") or [] if isinstance(e, dict)]
    secondary = [e for e in effects.get("secondary") or [] if isinstance(e, dict)]
    if named or secondary:
        names = [f"{_short(e.get('id', '?'))} ({_duration_30(e)})" for e in named[:6]]
        names += [f"{e.get('stat', '?')} ×{_fmt_num(e.get('factor', 0))} ({_duration_30(e)})" for e in secondary[:4]]
        lines.append("✨ **Effects:** " + ", ".join(names))

    cooldowns = diag.summarize_cooldowns(report)
    if cooldowns:
        lines.append("⏳ **Cooldowns:** " + ", ".join(f"{_short(name)} {secs}s" for name, secs in cooldowns[:8]))

    by_stat = (dmz_group(report, "bonuses") or {}).get("by_stat")
    if isinstance(by_stat, dict):
        active = [k for k, v in by_stat.items() if isinstance(v, list) and v]
        if active:
            lines.append("➕ **Bonuses on:** " + ", ".join(sorted(active)))

    if lines:
        return _section("🧪 Active Modifiers", _truncate("\n".join(lines), 1024))


def _duration_30(effect: dict) -> str:
    """Effect durations are ticks, -1 is permanent (Effects.PERMANENT in the mod)."""
    ticks = as_number(effect.get("duration", 0))
    return "permanent" if ticks == -1 else f"{_fmt_num(ticks or 0)}t"


# ── Cog ──────────────────────────────────────────────────────────────────────

class DmzDebugCog(commands.Cog):
    """Detects and renders ``/dmzdebug`` dumps (2.x) and ``/dmz report`` files (3.0) posted as attachments."""

    def __init__(self, bot: discord.Bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return
        await self.post_cards(message)

    async def post_cards(self, message: discord.Message) -> None:
        """A card under message for each dmzdebug dump on it: a member's upload, or Bulma's repost of files a member
        uploaded with her Upload button (cogs/ai_tickets)."""
        # ponytail: two dumps per message is plenty; more is a flood, not a support question.
        for attachment in [a for a in full_attachments(message) if self._is_candidate(a)][:2]:

            try:
                raw = await attachment.read()
                text = raw.decode("utf-8", errors="replace")
            except Exception:
                log.exception("Failed to read attachment %s", attachment.filename)
                continue

            if not looks_like_dmzdebug(text):
                continue

            log.info(
                "Parsing dmzdebug dump %s (%s) uploaded by %s in #%s",
                attachment.filename,
                detect_format(text),
                message.author,
                getattr(message.channel, "name", "DM"),
            )

            try:
                async with message.channel.typing():
                    report = await asyncio.to_thread(parse_debug, text)
                    url = await self._publish_page(text, attachment.filename, report)
                    view = build_card(report, attachment.filename, attachment.size, url)
                await message.reply(view=view, mention_author=False)
            except Exception:
                log.exception("Failed to render dmzdebug dump %s", attachment.filename)

    async def _publish_page(self, text: str, filename: str, report: DebugReport) -> str | None:
        """The whole dump on the 24h log viewer; the card still posts if this fails."""
        char = report.sections.get("Character")
        char = char if isinstance(char, dict) else {}
        if report.generation == 3:
            identity = dmz_group(report, "identity") or {}
            char = {"Race": identity.get("race"), "Class": identity.get("class"),
                    "CurrentForm": (dmz_group(report, "forms") or {}).get("active")}
        facts = [
            ("Player", report.player_name or ""),
            ("Race", str(char.get("Race") or "")),
            ("Class", str(char.get("Class") or "")),
            ("Form", str(char.get("CurrentForm") or "")),
        ]
        try:
            page = await asyncio.to_thread(
                lambda: log_pages.render(log_pages.redact(text), title=filename, kind="dmzdebug", facts=facts)
            )
            return await log_pages.save(self.bot.settings, page)
        except Exception:
            log.exception("Failed to publish dmzdebug page %s", filename)
            return None

    @staticmethod
    def _is_candidate(attachment: discord.Attachment) -> bool:
        name = attachment.filename.lower()
        if not any(name.endswith(ext) for ext in ALLOWED_EXTENSIONS):
            return False
        if attachment.size > MAX_FILE_SIZE:
            log.warning(
                "Skipping oversized dmzdebug candidate %s (%d bytes)",
                attachment.filename, attachment.size,
            )
            return False
        return True


def setup(bot: discord.Bot):
    bot.add_cog(DmzDebugCog(bot))

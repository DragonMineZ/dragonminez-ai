"""Parser for DragonMineZ player-state dumps: 2.x ``/dmzdebug`` and 3.0 ``/dmz report``.

The 2.x mod's ``DebugCommand`` writes a single UTF-8 file (``<player>.log``) that is a
pretty-printed NBT dump with a couple of hand-written free-text sections (Party,
Quests). A newer machine-readable JSON emission is the *preferred* contract; this
module auto-detects which format a file is and parses either into a common
:class:`DebugReport`.

3.0's ``/dmz report [scope] [player]`` writes ``dmzdebug/<player>.json``: also JSON with
``schemaVersion`` 1, but ``mod`` is the mod id string and the player data sits under
``groups`` (``"<namespace>:<path>"`` to the data group's codec output, or ``{"error": ...}``
when the codec could not encode it). It is told apart from the 2.x JSON by that shape
and parsed into the same :class:`DebugReport` with ``generation`` 3.

Reference: ``AI/dmzdebug-discord-parsing.md`` (sections 3–6). The text format erases
type information (every NBT leaf is stringified), so numeric/boolean interpretation
is deferred to the renderer via the ``as_bool`` / ``as_number`` / ``ticks_to_seconds``
helpers (a boolean and an int both look like ``1`` in the text dump).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

# ── Detection ────────────────────────────────────────────────────────────────

# Third ``##``-wrapped line of the header carries the player name; the first is
# always the literal "DMZ DEBUG" banner.
_RE_HEADER_NAME = re.compile(r"^##\s+(.+?)\s+##$")
_HEADER_BANNER = "DMZ DEBUG"

# Section header, e.g. ``# Stats:`` or ``# PlayerQuestData (raw):``.
_RE_SECTION = re.compile(r"^# (.+):$")

# Hand-written (non-NBT) sections.
_HANDWRITTEN = {"Party", "Quests"}

# ``<uuid> (<name>)`` as produced by ``formatMember``.
# The optional tag owns its leading whitespace: "\)\s*(\[LEADER])?\s*$" is quadratic on trailing spaces.
_RE_MEMBER = re.compile(r"^([0-9a-fA-F-]+)\s+\((.*)\)(?:\s*(\[LEADER]))?\s*$")


# ── Data model ───────────────────────────────────────────────────────────────

@dataclass
class DebugReport:
    """Normalised view of a dmzdebug dump, independent of source format."""

    fmt: str = "text"  # "text" | "json"
    generation: int = 2  # 2 = 2.x /dmzdebug dump, 3 = 3.0 /dmz report
    schema_version: int | None = None
    generated_at: str | None = None

    player_name: str | None = None
    player_uuid: str | None = None
    online: bool | None = None
    dimension: str | None = None
    pos: list[float] | None = None

    mod_version: str | None = None
    mc_version: str | None = None
    forge_version: str | None = None
    dedicated: bool | None = None
    loader: str | None = None  # 3.0 only (FABRIC / NEOFORGE); 3.0 has no mc/forge fields
    game_time: int | None = None  # 3.0 only, in ticks

    scope: str | None = None
    derived: dict[str, Any] | None = None

    # NBT sections (text: nested dict/list of raw strings; json: typed values).
    sections: dict[str, Any] = field(default_factory=dict)

    # 3.0 data groups by id ("dragonminez:stats"), each the group's codec output or {"error": message}.
    groups: dict[str, Any] = field(default_factory=dict)

    # Hand-written sections (text format only).
    party: dict[str, Any] | None = None
    quests: dict[str, Any] | None = None

    warnings: list[str] = field(default_factory=list)


# ── Public entry points ──────────────────────────────────────────────────────

def looks_like_dmzdebug(text: str) -> bool:
    """Cheap content sniff: does *text* look like a dmzdebug dump (either format)?"""
    head = text.lstrip()[:4000]
    if _HEADER_BANNER in head[:200]:
        return True
    # JSON dump (2.x /dmzdebug and 3.0 /dmz report): a top-level object with a schemaVersion is our contract.
    if head.startswith("{"):
        try:
            obj = json.loads(text)
        except (ValueError, TypeError):
            return False
        return isinstance(obj, dict) and "schemaVersion" in obj
    return False


def detect_format(text: str) -> str | None:
    """Return ``"json"``, ``"text"``, or ``None`` if it is not a dmzdebug dump."""
    stripped = text.lstrip()
    if stripped.startswith("{"):
        try:
            obj = json.loads(text)
        except (ValueError, TypeError):
            obj = None
        if isinstance(obj, dict) and "schemaVersion" in obj:
            return "json"
    if _HEADER_BANNER in stripped[:200]:
        return "text"
    return None


def parse_debug(text: str) -> DebugReport:
    """Parse a dmzdebug dump, branching on content (not filename)."""
    fmt = detect_format(text)
    if fmt == "json":
        return _parse_json(text)
    # Default to the text parser even for unrecognised content — it degrades
    # gracefully and still surfaces whatever sections it finds.
    return _parse_text(text)


# ── JSON format (section 6) ──────────────────────────────────────────────────

# The bot supports up to this schema; newer dumps get a non-fatal warning.
SUPPORTED_SCHEMA_VERSION = 1


def _is_report_30(obj: Any) -> bool:
    """3.0's /dmz report: ``mod`` is the mod id string and the data sits under ``groups``; 2.x has ``mod`` as an
    object (``version``/``mc``/``forge``) and ``sections``. Both carry ``schemaVersion`` 1, so it can't decide."""
    return isinstance(obj, dict) and (isinstance(obj.get("groups"), dict) or isinstance(obj.get("mod"), str))


def _parse_json(text: str) -> DebugReport:
    obj = json.loads(text)
    if _is_report_30(obj):
        return _parse_report_30(obj)
    report = DebugReport(fmt="json")

    report.schema_version = _as_int(obj.get("schemaVersion"))
    report.generated_at = obj.get("generatedAt")

    mod = obj.get("mod") or {}
    report.mod_version = mod.get("version")
    report.mc_version = mod.get("mc")
    report.forge_version = mod.get("forge")

    server = obj.get("server") or {}
    if "dedicated" in server:
        report.dedicated = bool(server.get("dedicated"))

    player = obj.get("player") or {}
    report.player_name = player.get("name")
    report.player_uuid = player.get("uuid")
    if "online" in player:
        report.online = bool(player.get("online"))
    report.dimension = player.get("dimension")
    pos = player.get("pos")
    if isinstance(pos, list):
        report.pos = [float(p) for p in pos if isinstance(p, (int, float))]

    report.scope = obj.get("scope")
    derived = obj.get("derived")
    if isinstance(derived, dict):
        report.derived = derived

    sections = obj.get("sections")
    if isinstance(sections, dict):
        report.sections = sections

    # The JSON keys are camelCase; the diagnostics share the text parser's snake_case shapes.
    party = obj.get("party")
    if isinstance(party, dict):
        invite = party.get("pendingInvite")
        report.party = {
            "client": _json_party_side(party.get("client")),
            "server": _json_party_side(party.get("server")),
            "pending_invite": invite if isinstance(invite, dict) else None,
        }
    quests = obj.get("quests")
    if isinstance(quests, dict):
        last = quests.get("lastCompleted")
        report.quests = {
            "tracked": quests.get("tracked"),
            "last_completed": {"quest_id": last.get("questId"), "status": last.get("status")} if isinstance(last, dict) else None,
            "completed": _str_list(quests.get("completed")),
            "in_progress": _str_list(quests.get("inProgress")),
            "failed": _str_list(quests.get("failed")),
        }

    _warn_newer_schema(report)
    return report


def _warn_newer_schema(report: DebugReport) -> None:
    if report.schema_version is not None and report.schema_version > SUPPORTED_SCHEMA_VERSION:
        report.warnings.append(
            f"schemaVersion {report.schema_version} is newer than supported "
            f"({SUPPORTED_SCHEMA_VERSION}); some fields may render generically."
        )


def _parse_report_30(obj: dict[str, Any]) -> DebugReport:
    """3.0 ``/dmz report`` (``DebugReport.build`` in the mod): flat top-level facts, ``derived`` and ``groups``."""
    report = DebugReport(fmt="json", generation=3)
    report.schema_version = _as_int(obj.get("schemaVersion"))
    report.mod_version = _str_or_none(obj.get("modVersion"))
    report.loader = _str_or_none(obj.get("loader"))
    report.player_name = _str_or_none(obj.get("player"))
    report.player_uuid = _str_or_none(obj.get("uuid"))
    report.scope = _str_or_none(obj.get("scope"))
    report.game_time = _as_int(obj.get("gameTime"))
    report.dimension = _str_or_none(obj.get("dimension"))
    derived = obj.get("derived")
    if isinstance(derived, dict):
        report.derived = derived
    groups = obj.get("groups")
    if isinstance(groups, dict):
        report.groups = groups

    # The quest_log group mapped to the same summary shape as the 2.x Quests section.
    quest_log = dmz_group(report, "quest_log")
    if quest_log is not None:
        by_status: dict[str, list[str]] = {"completed": [], "active": [], "failed": []}
        for entry in quest_entries_30(report):
            by_status.get(str(entry.get("status", "")).lower(), []).append(str(entry.get("quest")))
        tracked = quest_log.get("tracked")
        report.quests = {
            "tracked": tracked if isinstance(tracked, str) else None,
            "last_completed": None,
            "completed": by_status["completed"],
            "in_progress": by_status["active"],
            "failed": by_status["failed"],
        }

    _warn_newer_schema(report)
    return report


def group_error(value: Any) -> str | None:
    """The message of a 3.0 group the mod could not encode (``{"error": message}``), else None."""
    if isinstance(value, dict) and set(value) == {"error"}:
        return str(value["error"])
    return None


def dmz_group(report: DebugReport, path: str) -> dict[str, Any] | None:
    """The ``dragonminez:<path>`` group of a 3.0 report, None when it is missing, not an object or an error.
    Keys equal to their default are left out by the mod's codecs, so read them with a default."""
    value = report.groups.get(f"dragonminez:{path}")
    if not isinstance(value, dict) or group_error(value) is not None:
        return None
    return value


def quest_entries_30(report: DebugReport) -> list[dict[str, Any]]:
    """The entries of a 3.0 ``quest_log`` group: ``{quest, status (active/completed/failed), objectives, required,
    claimed, ...}``, one per started quest."""
    entries = (dmz_group(report, "quest_log") or {}).get("entries")
    return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []


def _json_party_side(side: Any) -> dict[str, Any]:
    side = side if isinstance(side, dict) else {}
    leader = side.get("leader")
    members = side.get("members")
    out = {
        "in_party": bool(side.get("inParty")),
        "party_id": side.get("partyId"),
        "leader": leader if isinstance(leader, dict) else None,
        "members": [m for m in members if isinstance(m, dict)] if isinstance(members, list) else [],
    }
    if "pvpEnabled" in side:
        out["pvp_enabled"] = bool(side.get("pvpEnabled"))
    return out


def _str_list(value: Any) -> list[str]:
    return [str(v) for v in value] if isinstance(value, list) else []


# ── Text format (sections 3–5) ───────────────────────────────────────────────

def _parse_text(text: str) -> DebugReport:
    report = DebugReport(fmt="text")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    report.player_name = _extract_header_name(lines)

    # Split into sections keyed by their ``# Title:`` header.
    raw_sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in lines:
        m = _RE_SECTION.match(line)
        if m:
            current = m.group(1)
            raw_sections[current] = []
            continue
        if current is not None:
            raw_sections[current].append(line)

    for title, body in raw_sections.items():
        if title in _HANDWRITTEN:
            if title == "Party":
                report.party = _parse_party(body)
            else:
                report.quests = _parse_quests(body)
        else:
            report.sections[title] = _parse_nbt_tree(body)

    return report


def _extract_header_name(lines: list[str]) -> str | None:
    for line in lines[:6]:
        m = _RE_HEADER_NAME.match(line.strip())
        if m and m.group(1) != _HEADER_BANNER:
            return m.group(1)
    return None


# ── NBT indent-tree parser (sections 3.2 / 3.3 / 5) ──────────────────────────

def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _parse_nbt_tree(body: list[str]) -> Any:
    """Parse an indented NBT dump into nested dict/list of raw string leaves.

    Container vs list is decided lazily by whether a container's first child is a
    ``- `` element. Empty containers are represented as ``{}`` (harmless per spec).
    Values are kept as raw strings; type interpretation is the renderer's job.
    """
    # Keep meaningful lines but preserve trailing spaces (an empty-string leaf
    # renders as ``key: `` — stripping the space would make it look like a
    # container opener). We only drop the leading indentation for content.
    items = [ln for ln in body if ln.strip() != ""]
    pos = 0

    def parse_container(base_indent: int) -> Any:
        nonlocal pos
        first = items[pos]
        is_list = first.lstrip(" ").startswith("- ")
        container: Any = [] if is_list else {}

        while pos < len(items):
            line = items[pos]
            indent = _indent_of(line)
            if indent < base_indent:
                break
            content = line[indent:]  # strip leading indent only

            if indent > base_indent:
                # Orphan deeper line without a recognised opener — skip.
                pos += 1
                continue

            if content == "(empty)":
                pos += 1
                continue

            if content.startswith("- "):
                elem = content[2:]
                if elem.endswith(":"):
                    # List element that is a compound: ``- <i>:`` then fields deeper.
                    pos += 1
                    child = _consume_child(base_indent)
                    if isinstance(container, list):
                        container.append(child)
                else:
                    if isinstance(container, list):
                        container.append(elem)
                    pos += 1
                continue

            if content.endswith(":"):
                # Container opener: ``key:`` with nothing after the colon.
                key = content[:-1]
                pos += 1
                if isinstance(container, dict):
                    container[key] = _consume_child(base_indent)
                continue

            # Leaf: ``key: value`` (split on the first ": " only).
            if ": " in content:
                key, val = content.split(": ", 1)
            elif content.endswith(": "):
                key, val = content[:-2], ""
            else:
                # Malformed — bucket the whole thing under itself.
                key, val = content, ""
            if isinstance(container, dict):
                container[key] = val
            pos += 1

        return container

    def _consume_child(parent_indent: int) -> Any:
        """Parse the child container of an opener, using the real child indent."""
        nonlocal pos
        if pos < len(items) and _indent_of(items[pos]) > parent_indent:
            return parse_container(_indent_of(items[pos]))
        return {}

    if not items:
        return {}
    return parse_container(_indent_of(items[0]))


# ── Hand-written Party parser (section 3.4) ──────────────────────────────────

def _parse_party(body: list[str]) -> dict[str, Any]:
    party: dict[str, Any] = {
        "client": {"members": []},
        "server": {"members": []},
        "pending_invite": None,
    }
    lines = [ln.rstrip() for ln in body]
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue

        if stripped.startswith("In party (client view):"):
            party["client"]["in_party"] = _val_bool(stripped)
        elif stripped.startswith("Active party id (client):"):
            party["client"]["party_id"] = _val_after(stripped)
        elif stripped.startswith("Party leader (client):"):
            party["client"]["leader"] = _parse_member_tail(_val_after(stripped))
        elif stripped.startswith("Party members (client)"):
            members, i = _consume_member_list(lines, i)
            party["client"]["members"] = members
            continue
        elif stripped.startswith("Pending invite:"):
            party["pending_invite"] = _parse_pending_invite(_val_after(stripped))
        elif stripped.startswith("Server party (PartySavedData):"):
            party["server"]["in_party"] = "not in a server party" not in stripped
        elif stripped.startswith("Server party id:"):
            party["server"]["party_id"] = _val_after(stripped)
            party["server"]["in_party"] = True
        elif stripped.startswith("Server leader:"):
            party["server"]["leader"] = _parse_member_tail(_val_after(stripped))
        elif stripped.startswith("Server PvP enabled:"):
            party["server"]["pvp_enabled"] = _val_bool(stripped)
        elif stripped.startswith("Server members"):
            members, i = _consume_member_list(lines, i)
            party["server"]["members"] = members
            continue
        i += 1

    return party


def _consume_member_list(lines: list[str], header_idx: int) -> tuple[list[dict[str, Any]], int]:
    """Read a ``... [<n>]:`` header and its indented ``- <uuid> (<name>)`` rows."""
    members: list[dict[str, Any]] = []
    i = header_idx + 1
    while i < len(lines):
        stripped = lines[i].strip()
        if not stripped:
            i += 1
            continue
        if stripped == "(none)":
            i += 1
            break
        if stripped.startswith("- "):
            member = _parse_member_tail(stripped[2:])
            if member:
                members.append(member)
            i += 1
            continue
        break  # next real section line
    return members, i


def _parse_member_tail(value: str | None) -> dict[str, Any] | None:
    if not value or value == "null":
        return None
    m = _RE_MEMBER.match(value.strip())
    if not m:
        return {"raw": value.strip()}
    return {
        "uuid": m.group(1),
        "name": m.group(2),
        "leader": bool(m.group(3)),
    }


def _parse_pending_invite(value: str | None) -> dict[str, Any] | None:
    if not value or value == "none":
        return None
    expired = "[EXPIRED]" in value
    cleaned = value.replace("[EXPIRED]", "").strip()
    # ``from <name> (<uuid>)``, split by hand: the regex "from\s+(.*?)\s+\(" backtracks quadratically on long space runs.
    head, sep, tail = cleaned.rpartition("(")
    name = head.removeprefix("from")
    if sep and name != head and name[:1].isspace() and head[-1:].isspace() and re.fullmatch(r"[0-9a-fA-F-]+\)", tail):
        return {"name": name.strip(), "uuid": tail[:-1], "expired": expired}
    return {"raw": cleaned, "expired": expired}


# ── Hand-written Quests parser (section 3.4) ─────────────────────────────────

def _parse_quests(body: list[str]) -> dict[str, Any]:
    quests: dict[str, Any] = {
        "tracked": None,
        "last_completed": None,
        "completed": [],
        "in_progress": [],
        "failed": [],
    }
    lines = [ln.rstrip() for ln in body]
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        if not stripped:
            i += 1
            continue

        if stripped.startswith("Tracked quest:"):
            quests["tracked"] = _quest_or_none(_val_after(stripped))
        elif stripped.startswith("Last completed quest:"):
            quests["last_completed"] = _parse_last_completed(_val_after(stripped))
        elif stripped.startswith("Completed"):
            items, i = _consume_quest_list(lines, i)
            quests["completed"] = items
            continue
        elif stripped.startswith("In progress"):
            items, i = _consume_quest_list(lines, i)
            quests["in_progress"] = items
            continue
        elif stripped.startswith("Failed"):
            items, i = _consume_quest_list(lines, i)
            quests["failed"] = items
            continue
        i += 1

    return quests


def _consume_quest_list(lines: list[str], header_idx: int) -> tuple[list[str], int]:
    items: list[str] = []
    i = header_idx + 1
    while i < len(lines):
        stripped = lines[i].strip()
        if not stripped:
            i += 1
            continue
        if stripped == "(none)":
            i += 1
            break
        if stripped.startswith("- "):
            items.append(stripped[2:].strip())
            i += 1
            continue
        break
    return items, i


def _parse_last_completed(value: str | None) -> dict[str, Any] | None:
    quest = _quest_or_none(value)
    if quest is None:
        return None
    # ``<questId> (status <STATUS>)``
    m = re.match(r"^(\S+)\s*\(status\s+(\w+)\)$", quest)
    if m:
        return {"quest_id": m.group(1), "status": m.group(2)}
    return {"quest_id": quest, "status": None}


def _quest_or_none(value: str | None) -> str | None:
    if not value or value == "none":
        return None
    return value


# ── Small value helpers ──────────────────────────────────────────────────────

def _val_after(line: str) -> str | None:
    """Return the text after the last ``: `` on a hand-written line."""
    if ": " not in line:
        return None
    return line.split(": ", 1)[1].strip() or None


def _val_bool(line: str) -> bool | None:
    raw = _val_after(line)
    if raw is None:
        return None
    return raw.strip().lower() in ("true", "1", "yes")


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _str_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


# ── Typed accessors for renderers (bridge text/json) ─────────────────────────

# SNBT type suffixes the dump prints: 1b, 0.0f, 5.0d, 0L, 3s.
_NBT_SUFFIX = re.compile(r"^(-?\d+(?:\.\d+)?(?:[eE]-?\d+)?)[bBsSlLfFdD]$")


def as_bool(value: Any) -> bool | None:
    """Interpret a leaf (raw text ``0``/``1`` or a real JSON bool) as a bool."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        v = _NBT_SUFFIX.sub(r"\1", value.strip().lower())
        if v in ("1", "true", "yes"):
            return True
        if v in ("0", "false", "no", ""):
            return False
    return None


def as_number(value: Any) -> float | None:
    """Interpret a leaf as a number, tolerating text like ``250.0`` or ints."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(_NBT_SUFFIX.sub(r"\1", value.strip()))
        except ValueError:
            return None
    return None


def ticks_to_seconds(ticks: Any) -> float | None:
    """Convert a tick count (20 ticks = 1s) to seconds, rounded to 1 decimal."""
    n = as_number(ticks)
    if n is None:
        return None
    return round(n / 20.0, 1)

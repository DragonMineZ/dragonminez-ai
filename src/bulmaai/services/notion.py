"""The team's Notion workspace over its REST API, with the internal integration's token (env NOTION_TOKEN). It sees only
the pages shared with that integration (share DMZ HQ and everything under it inherits).

Two users: bug reports staff confirmed (Create issue) become Tracker items (cogs/bug_reports), and Staff Bulma's notion_*
tools (services/staff_tools) read and, after the staff member's confirm click, write or ask a Custom Agent (Notion's
Agent API, AGENT_VERSION; the connection only reaches agents shared with it in its Agent access tab). Pushes are never
logged here.
The forum feed (cogs/notion_feed) only reads: Notion's webhooks say what changed, these calls fetch the item."""

import asyncio
import hashlib
import hmac
import logging
import re
import time
from typing import Any

import requests

from bulmaai.services import http

log = logging.getLogger(__name__)
_USER_NAMES: dict[str, str] = {}
_AREAS: dict[str, tuple[float, tuple[str, ...]]] = {}  # data source id -> (read at, Area options)  # user id -> name; names barely change and the feed asks for the same few people

API = "https://api.notion.com/v1"
VERSION = "2025-09-03"
AGENT_VERSION = "2026-12-01"  # the Agent API (agents, sessions) only exists from this version on
AGENT_WAIT_SECONDS = 90
AGENT_POLL_SECONDS = 3
AGENT_REPLY_LIMIT = 3000
AGENT_RUNNING = ("queued", "in_progress")
TEXT_LIMIT = 2000  # Notion's cap per rich text item
PRIORITY = {"critical": "P0 Critical", "high": "P1 High", "medium": "P2 Normal", "low": "P3 Low"}
# bug_reports.status -> Tracker status; other statuses leave the item alone (people move it in Notion).
STATUS = {"resolved": "Done", "dismissed": "Won't do"}
# Tracker options, so tool input is checked before Notion sees it.
TRACKER_STATUSES = ("Inbox", "Backlog", "In progress", "In review", "Done", "Won't do")
TRACKER_TYPES = ("Bug", "Feature", "Task", "Idea", "Content")
TRACKER_PROJECTS = ("Mod", "Website", "Forum", "Community")
TRACKER_PRIORITIES = ("P0 Critical", "P1 High", "P2 Normal", "P3 Low")
AREA_CACHE_SECONDS = 600
AREA_LIMIT = 25  # a Discord select holds 25 options
DONE_STATUSES = ("Done", "Won't do")
_PAGE_ID = re.compile(r"([0-9a-f]{8})-?([0-9a-f]{4})-?([0-9a-f]{4})-?([0-9a-f]{4})-?([0-9a-f]{12})", re.I)
_ITEM_ID = re.compile(r"^(?:dmz-?)?(\d+)$", re.I)


class NotionError(Exception):
    """Notion refused or failed; the message is safe to show staff."""


def _headers(token: str, version: str = VERSION) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Notion-Version": version, "Content-Type": "application/json"}


def _text(value: str) -> list[dict]:
    return [{"type": "text", "text": {"content": value[:TEXT_LIMIT]}}]


async def _call(token: str, method: str, path: str, body: dict | None = None, *, version: str = VERSION) -> dict:
    response = await http.request(method, f"{API}{path}", headers=_headers(token, version), json=body, timeout=20)
    if response.status_code >= 400:
        try:
            message = response.json().get("message") or response.text
        except ValueError:
            message = response.text
        log.warning("Notion %s %s refused (%s): %s", method, path, response.status_code, message[:300])
        if response.status_code == 404:
            raise NotionError("Notion can't find that page, or it isn't shared with the BulmaAI integration.")
        raise NotionError(f"Notion refused ({response.status_code}): {message[:200]}")
    return response.json()


# --- reading -----------------------------------------------------------------------------------


def _plain(rich: list[dict] | None) -> str:
    return "".join(part.get("plain_text", "") for part in rich or [])


def flatten(value: dict) -> Any:
    """One Notion property value as plain JSON (names, text, dates)."""
    kind = value.get("type")
    data = value.get(kind)
    if kind in ("title", "rich_text"):
        return _plain(data)
    if kind in ("select", "status"):
        return (data or {}).get("name")
    if kind == "multi_select":
        return [option.get("name") for option in data or []]
    if kind == "date":
        return (data or {}).get("start")
    if kind == "people":
        return [person.get("name") for person in data or []]
    if kind == "unique_id":
        return f"{data.get('prefix')}-{data.get('number')}" if data and data.get("prefix") else (data or {}).get("number")
    if kind == "formula":
        return (data or {}).get((data or {}).get("type"))
    if kind == "relation":
        return len(data or [])
    if kind in ("url", "number", "checkbox", "email", "created_time", "last_edited_time"):
        return data
    return None


def _title(obj: dict) -> str:
    if isinstance(obj.get("title"), list):  # a data source
        return _plain(obj["title"])
    for value in (obj.get("properties") or {}).values():
        if value.get("type") == "title":
            return _plain(value.get("title"))
    return ""


def summarize(page: dict) -> dict:
    properties = {name: flatten(value) for name, value in (page.get("properties") or {}).items()}
    return {
        "id": page.get("id"),
        "title": _title(page),
        "url": page.get("url"),
        "properties": {name: value for name, value in properties.items() if value not in (None, "", [])},
    }


async def search(token: str, query: str, *, limit: int = 10) -> list[dict]:
    data = await _call(token, "POST", "/search", {"query": query[:200], "page_size": limit})
    return [
        {"id": obj.get("id"), "kind": obj.get("object"), "title": _title(obj), "url": obj.get("url")}
        for obj in data.get("results", [])
    ]


def tracker_filter(*, status: str | None = None, project: str | None = None, text: str | None = None,
                   include_done: bool = False) -> dict | None:
    parts: list[dict] = []
    if status:
        parts.append({"property": "Status", "status": {"equals": status}})
    elif not include_done:
        parts.extend({"property": "Status", "status": {"does_not_equal": name}} for name in DONE_STATUSES)
    if project:
        parts.append({"property": "Project", "select": {"equals": project}})
    if text:
        parts.append({"property": "Name", "title": {"contains": text[:100]}})
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else {"and": parts}


async def query_tracker(token: str, data_source_id: str, *, limit: int = 15, **filters) -> list[dict]:
    body: dict = {"page_size": limit, "sorts": [{"timestamp": "last_edited_time", "direction": "descending"}]}
    if (condition := tracker_filter(**filters)) is not None:
        body["filter"] = condition
    data = await _call(token, "POST", f"/data_sources/{data_source_id}/query", body)
    return [summarize(page) for page in data.get("results", [])]


async def resolve_page(token: str, data_source_id: str, raw: Any) -> str:
    """A page id from a Notion link or id, or a Tracker item from DMZ-12 / 12."""
    text = str(raw or "").strip()
    if match := _PAGE_ID.search(text):
        return "-".join(match.groups()).lower()
    if match := _ITEM_ID.match(text):
        data = await _call(token, "POST", f"/data_sources/{data_source_id}/query", {
            "filter": {"property": "ID", "unique_id": {"equals": int(match.group(1))}}, "page_size": 1,
        })
        if data.get("results"):
            return data["results"][0]["id"]
        raise NotionError(f"There's no Tracker item DMZ-{match.group(1)}.")
    raise NotionError("Give a Notion link, a page id or a Tracker id like DMZ-12.")


async def get_page(token: str, page_id: str) -> dict:
    """The raw page JSON (a trashed page still comes back, with in_trash)."""
    return await _call(token, "GET", f"/pages/{page_id}")


async def user_name(token: str, user_id: str) -> str | None:
    """A workspace member's or bot's name, cached; None when Notion won't say (logged at INFO, not as a refusal)."""
    if not user_id:
        return None
    if user_id in _USER_NAMES:
        return _USER_NAMES[user_id]
    try:
        response = await http.request("GET", f"{API}/users/{user_id}", headers=_headers(token), timeout=20)
        name = response.json().get("name") if response.status_code < 400 else None
    except (requests.RequestException, ValueError):
        name = None
    if not name:
        log.info("Couldn't read Notion user %s", user_id)
        return None
    _USER_NAMES[user_id] = name
    return name


async def get_comment(token: str, comment_id: str) -> dict:
    """A comment as {"text", "author_id", "author_type", "page_id"}; author_type is None when Notion leaves it out."""
    data = await _call(token, "GET", f"/comments/{comment_id}")
    author = data.get("created_by") or {}
    parent = data.get("parent") or {}
    return {
        "text": _plain(data.get("rich_text")),
        "author_id": author.get("id"),
        "author_type": author.get("type"),
        "page_id": parent.get("page_id"),
    }


def verify_webhook(token: str | None, body: bytes | None, signature: str | None) -> bool:
    """Notion's X-Notion-Signature: "sha256=" + HMAC-SHA256 of the raw body, keyed with the verification token."""
    if not token or body is None or not signature:
        return False
    expected = "sha256=" + hmac.new(token.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip())


def _block_line(block: dict) -> str:
    kind = block.get("type")
    data = block.get(kind) or {}
    text = _plain(data.get("rich_text"))
    if kind == "to_do":
        return ("[x] " if data.get("checked") else "[ ] ") + text
    if kind in ("child_page", "child_database"):
        return f"({kind.replace('child_', '')}) {data.get('title', '')}"
    if kind and kind.startswith("heading_") and text:
        return "#" * int(kind[-1]) + " " + text
    if kind in ("bulleted_list_item", "numbered_list_item") and text:
        return "- " + text
    return text


async def read_page(token: str, page_id: str, *, block_limit: int = 150, comment_limit: int = 10) -> dict:
    """Properties, text (top-level blocks, up to block_limit) and the latest comments."""
    page = summarize(await _call(token, "GET", f"/pages/{page_id}"))
    lines: list[str] = []
    cursor = None
    while len(lines) < block_limit:
        path = f"/blocks/{page_id}/children?page_size=100" + (f"&start_cursor={cursor}" if cursor else "")
        blocks = await _call(token, "GET", path)
        lines.extend(line for block in blocks.get("results", []) if (line := _block_line(block)))
        cursor = blocks.get("next_cursor")
        if not blocks.get("has_more") or not cursor:
            break
    page["content"] = "\n".join(lines[:block_limit])[:8000]
    try:
        comments = await _call(token, "GET", f"/comments?block_id={page_id}&page_size=100")
    except NotionError:
        comments = {}  # the connection may lack "Read comments"; the page is still worth returning
    page["comments"] = [_plain(item.get("rich_text"))[:500] for item in comments.get("results", [])][-comment_limit:]
    return page


async def _data_source_id(token: str, raw_id: str) -> str:
    """A database link points at the database; its rows live in its (first) data source."""
    try:
        await _call(token, "GET", f"/data_sources/{raw_id}")
        return raw_id
    except NotionError:
        database = await _call(token, "GET", f"/databases/{raw_id}")
    sources = database.get("data_sources") or []
    if not sources:
        raise NotionError("That database has no data source I can read.")
    return sources[0]["id"]


async def query_database(token: str, raw: Any, *, text: str = "", limit: int = 15) -> dict:
    """Rows of any database shared with the integration, newest edits first; text matches the title column."""
    match = _PAGE_ID.search(str(raw or ""))
    if not match:
        raise NotionError("Give the database's Notion link or id.")
    source_id = await _data_source_id(token, "-".join(match.groups()).lower())
    source = await _call(token, "GET", f"/data_sources/{source_id}")
    body: dict = {"page_size": limit, "sorts": [{"timestamp": "last_edited_time", "direction": "descending"}]}
    title_column = next((name for name, prop in (source.get("properties") or {}).items() if prop.get("type") == "title"), None)
    if text and title_column:
        body["filter"] = {"property": title_column, "title": {"contains": text[:100]}}
    data = await _call(token, "POST", f"/data_sources/{source_id}/query", body)
    return {"database": _title(source), "rows": [summarize(page) for page in data.get("results", [])]}


async def tracker_areas(token: str, data_source_id: str) -> tuple[str, ...]:
    """The Tracker's Area options, read from Notion so new Areas show up without a code change."""
    cached = _AREAS.get(data_source_id)
    if cached and time.monotonic() - cached[0] < AREA_CACHE_SECONDS:
        return cached[1]
    source = await _call(token, "GET", f"/data_sources/{data_source_id}")
    area = (source.get("properties") or {}).get("Area") or {}
    options = tuple(
        option["name"] for option in (area.get("multi_select") or {}).get("options") or [] if option.get("name")
    )[:AREA_LIMIT]
    _AREAS[data_source_id] = (time.monotonic(), options)
    return options


# --- Custom Agents -----------------------------------------------------------------------------


async def list_agents(token: str) -> list[dict]:
    data = await _call(token, "POST", "/agents/query", {"page_size": 25}, version=AGENT_VERSION)
    return [
        {"id": agent.get("id"), "name": agent.get("name"), "description": (agent.get("description") or "")[:300],
         "status": agent.get("status")}
        for agent in data.get("results", [])
    ]


async def resolve_agent(token: str, raw: Any) -> dict:
    """An agent shared with the connection, by id or (part of its) name."""
    wanted = str(raw or "").strip().lower()
    agents = await list_agents(token)
    if not agents:
        raise NotionError(
            "No Notion Custom Agent is shared with the BulmaAI connection. Share one in the connection's Agent access "
            "tab and turn on \"View sessions and interact with agents\"."
        )
    if not wanted:
        if len(agents) == 1:
            return agents[0]
        raise NotionError("Which agent? " + ", ".join(str(agent["name"]) for agent in agents))
    for agent in agents:
        if wanted in (str(agent["id"]).lower(), str(agent["name"] or "").lower()):
            return agent
    close = [agent for agent in agents if wanted in str(agent["name"] or "").lower()]
    if len(close) == 1:
        return close[0]
    raise NotionError("No shared agent matches that. Shared agents: " + ", ".join(str(a["name"]) for a in agents))


def _event_text(event: dict) -> str:
    return "".join(part.get("text", "") for part in event.get("content") or [] if part.get("type") == "text")


async def ask_agent(token: str, agent_id: str, message: str, *, wait: float = AGENT_WAIT_SECONDS) -> dict:
    """Starts a session with the agent, waits for its turn to end and returns {"status", "reply", "session_id"}.
    ponytail: polls instead of streaming SSE; switch to Accept: text/event-stream if waits get long."""
    started = await _call(token, "POST", "/sessions", {"agent_id": agent_id, "message": message[:10000]},
                          version=AGENT_VERSION)
    session = started.get("session") or started
    session_id = session.get("id")
    if not session_id:
        raise NotionError("Notion didn't start the agent session.")
    status = session.get("status")
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait
    while status in AGENT_RUNNING and loop.time() < deadline:
        await asyncio.sleep(AGENT_POLL_SECONDS)
        status = (await _call(token, "GET", f"/sessions/{session_id}", version=AGENT_VERSION)).get("status")
    if status in AGENT_RUNNING:
        return {"status": "still_running", "reply": "", "session_id": session_id}
    events = await _call(token, "POST", f"/sessions/{session_id}/events/query", {
        "filter": {"property": "type", "event_type": {"equals": "agent.message"}},
        "sorts": [{"property": "sequence", "direction": "ascending"}],
    }, version=AGENT_VERSION)
    reply = "\n\n".join(text for event in events.get("results", []) if (text := _event_text(event).strip()))
    return {"status": status, "reply": reply[:AGENT_REPLY_LIMIT], "session_id": session_id}


# --- writing -----------------------------------------------------------------------------------


def new_item(data_source_id: str, *, title: str, summary: str = "", item_type: str = "Task", project: str | None = None,
             priority: str | None = None, areas: list[str] | None = None, owner: str | None = None, reporter: str = "", github: str | None = None,
             link: str | None = None) -> dict:
    """A create-page body for a Tracker item in Inbox."""
    properties: dict = {
        "Name": {"title": _text(title or "Untitled")},
        "Type": {"select": {"name": item_type}},
        "Status": {"status": {"name": "Inbox"}},
    }
    if project:
        properties["Project"] = {"select": {"name": project}}
    if priority:
        properties["Priority"] = {"select": {"name": priority}}
    if owner:
        properties["Owner"] = {"people": [{"id": owner}]}
    if areas:
        properties["Area"] = {"multi_select": [{"name": area} for area in areas]}
    if reporter:
        properties["Reported by"] = {"rich_text": _text(reporter)}
    if github:
        properties["GitHub"] = {"url": github}
    children: list[dict] = []
    if summary:
        children.append({"type": "paragraph", "paragraph": {"rich_text": _text(summary)}})
    if link:
        children.append({"type": "bookmark", "bookmark": {"url": link}})
    body: dict = {"parent": {"type": "data_source_id", "data_source_id": data_source_id}, "properties": properties}
    if children:
        body["children"] = children
    return body


def bug_item(data_source_id: str, *, title: str, summary: str, severity: str, reporter: str, thread_url: str,
             github: str | None) -> dict:
    """A confirmed bug report: a Mod Bug, priority from the AI's severity."""
    body = new_item(
        data_source_id, title=title or "Bug report", summary=summary or "No summary.", item_type="Bug", project="Mod",
        priority=PRIORITY.get(severity, "P2 Normal"), reporter=reporter, github=github, link=thread_url,
    )
    body["icon"] = {"type": "emoji", "emoji": "🐛"}
    return body


def perk_item(data_source_id: str, *, title: str, summary: str, reporter: str, ticket_url: str) -> dict:
    """An accepted Patreon perk claim: Mod Content in Backlog, Area Patreon, linking the ticket."""
    body = new_item(
        data_source_id, title=title, summary=summary, item_type="Content", project="Mod", priority="P2 Normal",
        reporter=reporter, link=ticket_url,
    )
    body["properties"]["Status"] = {"status": {"name": "Backlog"}}
    body["properties"]["Area"] = {"multi_select": [{"name": "Patreon"}]}
    body["icon"] = {"type": "emoji", "emoji": "🎨"}
    return body


def item_update(*, status: str | None = None, priority: str | None = None, title: str | None = None,
                github: str | None = None) -> dict:
    properties: dict = {}
    if status:
        properties["Status"] = {"status": {"name": status}}
    if priority:
        properties["Priority"] = {"select": {"name": priority}}
    if title:
        properties["Name"] = {"title": _text(title)}
    if github:
        properties["GitHub"] = {"url": github}
    return {"properties": properties}


async def create_page(token: str, body: dict) -> dict:
    page = await _call(token, "POST", "/pages", body)
    return {"id": page.get("id"), "url": page.get("url")}


async def update_page(token: str, page_id: str, **changes) -> dict:
    body = item_update(**changes)
    if not body["properties"]:
        raise NotionError("Nothing to change.")
    page = await _call(token, "PATCH", f"/pages/{page_id}", body)
    return {"id": page.get("id"), "url": page.get("url")}


async def append_text(token: str, page_id: str, text: str) -> None:
    paragraphs = [chunk.strip() for chunk in text.split("\n\n") if chunk.strip()][:20]
    children = [{"type": "paragraph", "paragraph": {"rich_text": _text(chunk)}} for chunk in paragraphs]
    await _call(token, "PATCH", f"/blocks/{page_id}/children", {"children": children})


async def comment(token: str, page_id: str, text: str) -> None:
    await _call(token, "POST", "/comments", {"parent": {"page_id": page_id}, "rich_text": _text(text)})

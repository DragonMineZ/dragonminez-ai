"""/post-update: the form (changes, files, version) and the card it becomes, one coloured block per section. An edit
reads the changes and the files back off the posted card, so nothing is stored."""

import re
from dataclasses import dataclass
from typing import Any

import discord

from bulmaai.ui.v2 import head, rows, trim

COG_NAME = "BuildsCog"
MAX_UPLOADS = 5
CHANGES_MAX = 3300  # leaves room for the header and the file lines in a V2 message's 4000 characters
VERSION_MAX = 40
LABEL_LIMIT = 80
MAX_SECTIONS = 8
HEADER_TEXT_ID = 840
FILES_TEXT_ID = 841
SECTION_TEXT_ID = 850  # 850, 851, ... one per section
TITLE = "## 🐉 DragonMineZ "
ORANGE, GREEN, BLUE, RED, YELLOW, GREY = 0xF28C28, 0x57F287, 0x3498DB, 0xED4245, 0xFEE75C, 0x99AAB5

CHANGES_HINT = "Start each section with a title, like NEW:, CHANGES: or FIXES:"
ERRORS = {
    "no_changes": "Write at least one change.",
    "no_version": "I couldn't find the version in the file names. Fill in the Version field.",
    "bad_version": "That version has characters I can't use. Write it like 3.0.0-alpha.5.",
    "bad_name": "`{name}` isn't a .jar or .zip file.",
    "same_name": "Two of the files have the same name.",
    "no_space": "There isn't enough free space on the server for these files. Tell Bruno.",
    "broken": "`{name}` is damaged or not a valid .jar/.zip. Upload it again.",
    "download_failed": "I couldn't save the files. Try again; if it keeps failing, tell Bruno.",
    "post_failed": "I couldn't post it. Check that I can see the channel and send messages in it.",
}

# Section titles that work without any markdown, with their emoji and color; any other title needs a leading # or bold.
_STYLES = (
    ("✨", GREEN, ("new", "added", "additions", "features", "new features", "nuevo", "novo")),
    ("🔧", BLUE, ("changes", "changed", "improvements", "reworks", "reworked", "balance", "cambios", "mudanças")),
    ("🐛", RED, ("fixes", "fixed", "fix", "bug fixes", "bugfixes", "arreglos", "correções")),
    ("🗑️", GREY, ("removed", "removals", "eliminado", "removido")),
    ("⚠️", YELLOW, ("known issues", "known bugs", "important", "warning", "notes", "note")),
)
STYLES = {name: (emoji, color) for emoji, color, names in _STYLES for name in names}
DEFAULT_STYLE = ("📌", ORANGE)
_MARKED = re.compile(r"^(?:#{1,3}\s+\S.*|\*\*[^*]+\*\*:?)$")
_VERSION = re.compile(r"\d+\.\d+(?:\.\d+)*(?:-(?:alpha|beta|rc|pre)[\w.]*)?")


@dataclass(frozen=True, slots=True)
class Section:
    title: str  # "" for text before the first title
    body: str


@dataclass(frozen=True, slots=True)
class Posted:
    """What a posted update card says, read back for an edit."""

    version: str
    header: str
    changes: str
    file_lines: str
    links: list[tuple[str, str]]  # (label, url)


def _title(line: str) -> str | None:
    """The section title a line holds, without markdown, emoji and colon; None when it's an ordinary line."""
    line = line.strip()
    name = re.sub(r"^[\W_]+", "", line.replace("*", "")).rstrip(" :")
    if not name or not (_MARKED.match(line) or name.lower() in STYLES and not line.startswith("-")):
        return None
    return name.capitalize() if name.isupper() else name


def parse_sections(text: str) -> list[Section]:
    found: list[tuple[str, list[str]]] = [("", [])]
    for line in text.strip().splitlines():
        title = _title(line)
        if title and len(found) - (not any(found[0][1])) < MAX_SECTIONS:
            found.append((title, []))
        else:
            found[-1][1].append(line.rstrip())
    sections = [Section(title, "\n".join(lines).strip()) for title, lines in found]
    return [section for section in sections if section.title or section.body]


def version_from(names: list[str]) -> str | None:
    """3.0.0-alpha.4 from dragonminez-fabric-3.0.0-alpha.4.jar. A name may also hold the Minecraft version, so one with
    alpha/beta wins, else the last one."""
    found = [match for name in names for match in _VERSION.findall(name.rsplit(".", 1)[0])]
    return next((version for version in found if "-" in version), found[-1] if found else None)


def header_text(version: str, poster_id: int, timestamp: int) -> str:
    return f"{TITLE}{version}\n-# <@{poster_id}> · <t:{timestamp}:D>"


def file_lines(files: list[tuple[str, int, str]]) -> str:
    return "\n".join(f"`{trim(name, LABEL_LIMIT)}` · {size / 1_000_000:.0f} MB" for name, size, _url in files)


def update_card(
    header: str, changes: str, lines: str, links: list[tuple[str, str]], icon: str | None = None
) -> discord.ui.DesignerView:
    top = head(header, icon)
    (top.items[0] if isinstance(top, discord.ui.Section) else top).id = HEADER_TEXT_ID
    blocks = [discord.ui.Container(top, color=ORANGE)]
    for index, section in enumerate(parse_sections(changes)):
        emoji, color = STYLES.get(section.title.lower(), DEFAULT_STYLE)
        title = f"### {emoji} {section.title}\n" if section.title else ""
        display = discord.ui.TextDisplay(f"{title}{section.body}", id=SECTION_TEXT_ID + index)
        blocks.append(discord.ui.Container(display, color=color))
    buttons = [
        discord.ui.Button(label=trim(label, LABEL_LIMIT), emoji="📥", style=discord.ButtonStyle.link, url=url)
        for label, url in links
    ]
    downloads = discord.ui.TextDisplay(lines, id=FILES_TEXT_ID)
    blocks.append(discord.ui.Container(downloads, *rows(buttons), color=ORANGE))
    return discord.ui.DesignerView(*blocks, timeout=None)


def _walk(data: Any):
    for item in data or []:
        yield item
        yield from _walk(item.get("components"))


def read_card(message: discord.Message) -> Posted | None:
    """The update a message shows, None when it isn't an update card."""
    items = list(_walk([component.to_dict() for component in message.components]))
    texts = {item.get("id"): item["content"] for item in items if item.get("type") == 10}
    header = texts.get(HEADER_TEXT_ID, "")
    if not header.startswith(TITLE.strip()) or FILES_TEXT_ID not in texts:
        return None
    sections = [texts[SECTION_TEXT_ID + i] for i in range(MAX_SECTIONS) if SECTION_TEXT_ID + i in texts]
    return Posted(
        version=header.splitlines()[0].removeprefix(TITLE.strip()).strip(),
        header=header,
        changes="\n\n".join(sections),
        file_lines=texts[FILES_TEXT_ID],
        links=[(item["label"], item["url"]) for item in items if item.get("type") == 2 and item.get("url")],
    )


class UpdateModal(discord.ui.DesignerModal):
    """target: where to post. message and posted: the update being edited, filled in."""

    def __init__(self, target, message: discord.Message | None = None, posted: Posted | None = None):
        self.changes = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder=CHANGES_HINT,
            max_length=max(CHANGES_MAX, len(posted.changes) if posted else 0),  # the card's text has the emoji too
            value=posted.changes if posted else None,
        )
        self.files = discord.ui.FileUpload(
            min_values=0 if posted else 1, max_values=MAX_UPLOADS, required=posted is None
        )
        self.version = discord.ui.InputText(
            style=discord.InputTextStyle.short,
            max_length=VERSION_MAX,
            required=False,
        )
        self.files.required, self.version.required = posted is None, False  # py-cord drops required=False (TicketModal)
        super().__init__(
            discord.ui.Label("Changes", self.changes),
            discord.ui.Label("New files (empty: keep the current ones)" if posted else "Files (.jar or .zip)", self.files),
            discord.ui.Label("Version (empty: same, or from the new files)" if posted else "Version (empty: read it from the file name)", self.version),
            title="Edit an update" if posted else "Post an update",
        )
        self.target, self.message, self.posted = target, message, posted

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, invisible=False)
        cog = interaction.client.get_cog(COG_NAME)
        await cog.submit_update(
            interaction,
            self,
            changes=(self.changes.value or "").strip(),
            files=list(self.files.values or [])[:MAX_UPLOADS],
            version=(self.version.value or "").strip(),
        )

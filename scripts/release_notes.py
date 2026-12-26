#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check release notes and print them for each channel.

Usage:
  release_notes.py check <tag>             fail when the tag needs notes and they
                                           are missing or invalid
  release_notes.py github <tag>            print the GitHub release body part
  release_notes.py forum [version]         print the F95Zone post (BBCode)
  release_notes.py lewdcorner [version]    the same post without the review line
  release_notes.py discord [version]       print the short Discord post

Without a version, the posts use the newest stable notes file.

The Discord post has one line per ### group: its heading and one sentence. The
sentence is the first one of the group. To choose it yourself, write a short
paragraph between the ### heading and its bullets.

Notes live in release-notes/<version>.md (no leading "v"). A stable tag with
patch number 0 (v1.1.0, v2.0.0) needs a notes file. Patch and pre-release tags
may have none, but a file that exists must pass the check.

Standard library only, so CI can run it without installing the app.
"""

from __future__ import annotations

import datetime
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTES_DIR = ROOT / "release-notes"
RELEASE_URL = "https://github.com/kirin-3/wLib/releases/tag/v{version}"
REVIEW_LINE = (
    "Do you like wLib? "
    + "[URL='https://f95zone.to/threads/288927/reviews/']Write a review[/URL] "
    + "to help other people find it."
)
MARKER_START = "<!-- wlib-release-notes:start -->"
MARKER_END = "<!-- wlib-release-notes:end -->"
DISCORD_LIMIT = 4000

SECTION_ORDER = ("New", "Performance", "Fixes", "Updating")
CONTENT_SECTIONS = ("New", "Performance", "Fixes")
SECTION_TITLES = {
    "New": "✨ New",
    "Performance": "⚡ Performance",
    "Fixes": "🛠 Fixes and improvements",
    "Updating": "Updating",
}
DISCORD_TITLES = {
    "New": "✨ New",
    "Performance": "⚡ Performance",
    "Fixes": "🛠 Fixes",
}

_TAG_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(-[0-9A-Za-z][0-9A-Za-z.-]*)?$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_FRONT_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):\s*(.*)$")
_NESTED_RE = re.compile(r"^ {2,4}- (.*)$")
_CONTINUATION_RE = re.compile(r"^ {2,}(\S.*)$")
_URL_RE = re.compile(r"^https?://\S+$")
# Characters a backslash may escape, as in CommonMark.
_ESCAPABLE = set("\\`*_{}[]()<>#+-.!|")
_SENTENCE_END_RE = re.compile(r"(?<=[.!?])(?<!e\.g\.)(?<!i\.e\.)\s+(?=[^a-z\s]|wLib\b)")
_DISCORD_SPECIAL_RE = re.compile(r"([\\*_~`|<])")


class NotesError(ValueError):
    """A notes file breaks the allowed format."""


# ---------------------------------------------------------------- inline


@dataclass(frozen=True)
class Text:
    value: str


@dataclass(frozen=True)
class Bold:
    children: tuple[Inline, ...]


@dataclass(frozen=True)
class Code:
    value: str


@dataclass(frozen=True)
class Link:
    text: tuple[Inline, ...]
    url: str
    autolink: bool = False


Inline = Text | Bold | Code | Link


def _find_closing_bracket(text: str, start: int) -> int:
    """Index of the `]` that closes the `[` at `start`, or -1."""
    depth = 0
    index = start
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == "`":
            end = text.find("`", index + 1)
            if end == -1:
                return -1
            index = end + 1
            continue
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return -1


def _find_unescaped(text: str, needle: str, start: int) -> int:
    index = start
    while index < len(text):
        if text[index] == "\\":
            index += 2
            continue
        if text[index] == "`":
            end = text.find("`", index + 1)
            if end == -1:
                return -1
            index = end + 1
            continue
        if text.startswith(needle, index):
            return index
        index += 1
    return -1


def parse_inline(text: str, *, in_link: bool = False) -> tuple[Inline, ...]:
    """Parse the allowed inline Markdown; raise NotesError on anything else."""
    parts: list[Inline] = []
    buffer: list[str] = []
    index = 0

    def flush() -> None:
        if buffer:
            parts.append(Text("".join(buffer)))
            buffer.clear()

    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text) and text[index + 1] in _ESCAPABLE:
            buffer.append(text[index + 1])
            index += 2
            continue
        if char == "`":
            end = text.find("`", index + 1)
            if end == -1 or end == index + 1:
                raise NotesError(f"unclosed inline code in: {text}")
            flush()
            parts.append(Code(text[index + 1 : end]))
            index = end + 1
            continue
        if text.startswith("**", index):
            end = _find_unescaped(text, "**", index + 2)
            if end == -1 or end == index + 2:
                raise NotesError(f"unclosed bold text in: {text}")
            flush()
            parts.append(Bold(parse_inline(text[index + 2 : end], in_link=in_link)))
            index = end + 2
            continue
        if char == "*":
            raise NotesError(
                f"single * (italic) is not supported; use ** or \\* in: {text}"
            )
        if char == "!" and text.startswith("![", index):
            raise NotesError(f"images are not supported in: {text}")
        if char == "[":
            close = _find_closing_bracket(text, index)
            if close == -1 or not text.startswith("(", close + 1):
                raise NotesError(
                    f"[ starts no link; write \\[ for a plain bracket in: {text}"
                )
            if in_link:
                raise NotesError(f"links inside links are not supported in: {text}")
            url_end = text.find(")", close + 2)
            url = text[close + 2 : url_end] if url_end != -1 else ""
            if not _URL_RE.match(url):
                raise NotesError(f"link needs an http(s) address in: {text}")
            flush()
            parts.append(Link(parse_inline(text[index + 1 : close], in_link=True), url))
            index = url_end + 1
            continue
        if char == "<":
            end = text.find(">", index + 1)
            inner = text[index + 1 : end] if end != -1 else ""
            if end != -1 and _URL_RE.match(inner):
                if in_link:
                    raise NotesError(f"links inside links are not supported in: {text}")
                flush()
                parts.append(Link((Text(inner),), inner, autolink=True))
                index = end + 1
                continue
            if re.match(r"<[A-Za-z/!?]", text[index:]):
                raise NotesError(f"HTML is not supported; write \\< in: {text}")
        if char == "_" and _starts_underscore_emphasis(text, index):
            raise NotesError(f"_emphasis_ is not supported; use ** or \\_ in: {text}")
        buffer.append(char)
        index += 1
    flush()
    return tuple(parts)


def _starts_underscore_emphasis(text: str, index: int) -> bool:
    before = text[index - 1] if index > 0 else " "
    after = text[index + 1] if index + 1 < len(text) else " "
    if before.isalnum() or after.isspace() or after == "_":
        return False
    match = re.compile(r"_(?![\s_])(.+?)(?<!\s)_(?![A-Za-z0-9])").match(text, index)
    return match is not None


# ---------------------------------------------------------------- blocks


@dataclass
class Item:
    text: str
    children: list[str] = field(default_factory=list[str])


@dataclass(frozen=True)
class Heading:
    text: str


@dataclass(frozen=True)
class Paragraph:
    text: str


@dataclass
class BulletList:
    items: list[Item] = field(default_factory=list[Item])


Block = Heading | Paragraph | BulletList


@dataclass
class Section:
    name: str
    blocks: list[Block] = field(default_factory=list[Block])


@dataclass
class Notes:
    date: str
    body: str
    sections: list[Section]

    def section(self, name: str) -> Section | None:
        return next((s for s in self.sections if s.name == name), None)


def _split_front_matter(text: str) -> tuple[dict[str, str], str]:
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        raise NotesError("the file must start with a front matter block (---)")
    values: dict[str, str] = {}
    for offset, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return values, "\n".join(lines[offset + 1 :])
        if not line.strip():
            continue
        match = _FRONT_KEY_RE.match(line)
        if match is None:
            raise NotesError(f"bad front matter line: {line}")
        key, value = match.group(1), match.group(2).strip().strip("\"'")
        if key != "date":
            raise NotesError(f"unknown front matter key: {key}")
        values[key] = value
    raise NotesError("the front matter block has no closing ---")


def _check_date(value: str | None) -> str:
    if not value:
        raise NotesError("front matter needs a date (date: YYYY-MM-DD)")
    if not _DATE_RE.match(value):
        raise NotesError(f"date must be YYYY-MM-DD, not {value}")
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        raise NotesError(f"date is not a real day: {value}") from None
    return value


def _reject_block(line: str) -> None:
    stripped = line.lstrip()
    checks = (
        (r"^#(?!#)", "# headings are not supported; use ## sections and ### groups"),
        (r"^#{4,}", "#### and smaller headings are not supported"),
        (r"^>", "quotes are not supported"),
        (r"^\|", "tables are not supported"),
        (r"^(```|~~~)", "code blocks are not supported"),
        (r"^\d+[.)]\s", "numbered lists are not supported; use - bullets"),
        (r"^[*+]\s", "use - for bullets"),
        (r"^(-{3,}|\*{3,}|_{3,})\s*$", "horizontal rules are not supported"),
        (r"^<[A-Za-z!/]", "HTML is not supported"),
        (r"^!\[", "images are not supported"),
    )
    for pattern, message in checks:
        if re.match(pattern, stripped):
            raise NotesError(f"{message}: {line.strip()}")


def parse_notes(text: str) -> Notes:
    """Parse a notes file; raise NotesError when it breaks the format."""
    text = text.replace("\r\n", "\n")
    front, body = _split_front_matter(text)
    date = _check_date(front.get("date"))

    sections: list[Section] = []
    current: Section | None = None
    paragraph: list[str] = []
    last_item: Item | None = None
    last_was_nested = False
    after_bullet = False

    def end_paragraph() -> None:
        if paragraph:
            assert current is not None
            current.blocks.append(Paragraph(" ".join(paragraph)))
            paragraph.clear()

    for line in body.split("\n"):
        line_after_bullet, after_bullet = after_bullet, False
        if not line.strip():
            end_paragraph()
            continue
        if line.startswith("## ") or line.strip() == "##":
            end_paragraph()
            name = line[2:].strip()
            if name not in SECTION_ORDER:
                raise NotesError(
                    f"unknown section: ## {name} (allowed: "
                    + ", ".join(SECTION_ORDER)
                    + ")"
                )
            if any(s.name == name for s in sections):
                raise NotesError(f"section ## {name} appears twice")
            if sections and SECTION_ORDER.index(name) < SECTION_ORDER.index(
                sections[-1].name
            ):
                raise NotesError(
                    "sections must be in this order: " + ", ".join(SECTION_ORDER)
                )
            current = Section(name)
            sections.append(current)
            last_item = None
            continue
        if current is None:
            raise NotesError(f"text before the first ## section: {line.strip()}")
        if line.startswith("### "):
            end_paragraph()
            heading = line[4:].strip()
            parse_inline(heading)
            current.blocks.append(Heading(heading))
            last_item = None
            continue
        if line.startswith("- "):
            end_paragraph()
            item_text = line[2:].strip()
            _reject_block(item_text)
            last_item = Item(item_text)
            last_was_nested = False
            previous = current.blocks[-1] if current.blocks else None
            if isinstance(previous, BulletList):
                previous.items.append(last_item)
            else:
                current.blocks.append(BulletList([last_item]))
            after_bullet = True
            continue
        nested = _NESTED_RE.match(line)
        if nested is not None:
            if last_item is None:
                raise NotesError(f"a nested bullet needs a bullet above it: {line}")
            last_item.children.append(nested.group(1).strip())
            last_was_nested = True
            after_bullet = True
            continue
        if re.match(r"^\s{5,}- ", line) or re.match(r"^\s+[*+] ", line):
            raise NotesError(f"only one level of nested bullets is allowed: {line}")
        continuation = _CONTINUATION_RE.match(line)
        if continuation is not None and last_item is not None and not paragraph:
            extra = continuation.group(1).strip()
            if last_was_nested:
                last_item.children[-1] += " " + extra
            else:
                last_item.text += " " + extra
            after_bullet = True
            continue
        if line.startswith(" "):
            raise NotesError(f"unexpected indent: {line}")
        _reject_block(line)
        if line_after_bullet:
            raise NotesError(f"leave a blank line between a list and text: {line}")
        last_item = None
        paragraph.append(line.strip())
    end_paragraph()

    if not any(s.blocks for s in sections if s.name in CONTENT_SECTIONS):
        raise NotesError("New, Performance and Fixes are all empty")
    for section in sections:
        for block in section.blocks:
            if isinstance(block, Paragraph):
                parse_inline(block.text)
            elif isinstance(block, BulletList):
                for item in block.items:
                    parse_inline(item.text)
                    for child in item.children:
                        _reject_block(child)
                        parse_inline(child)
    return Notes(date=date, body=body.strip("\n"), sections=sections)


# ---------------------------------------------------------------- versions


@dataclass(frozen=True)
class Tag:
    version: str
    patch: int
    prerelease: bool

    @property
    def needs_notes(self) -> bool:
        return self.patch == 0 and not self.prerelease


def parse_tag(tag: str) -> Tag:
    match = _TAG_RE.match(tag.strip())
    if match is None:
        raise NotesError(f"not a release version: {tag} (expected vX.Y.Z[-pre])")
    version = tag.strip().removeprefix("v")
    return Tag(version, int(match.group(3)), match.group(4) is not None)


def notes_path(version: str, notes_dir: Path = NOTES_DIR) -> Path:
    return notes_dir / f"{version}.md"


def load_notes(version: str, notes_dir: Path = NOTES_DIR) -> Notes | None:
    path = notes_path(version, notes_dir)
    if not path.is_file():
        return None
    try:
        return parse_notes(path.read_text(encoding="utf-8"))
    except NotesError as error:
        raise NotesError(f"{_shown(path)}: {error}") from None


def newest_version(notes_dir: Path = NOTES_DIR) -> str:
    """The newest stable version that has a notes file."""
    found: list[tuple[tuple[int, ...], str]] = []
    for path in notes_dir.glob("*.md"):
        match = _TAG_RE.match(path.stem)
        if match is not None and match.group(4) is None:
            found.append((tuple(int(n) for n in match.groups()[:3]), path.stem))
    if not found:
        raise NotesError(f"no notes files in {_shown(notes_dir)}")
    return max(found)[1]


def _shown(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def check(tag: str, notes_dir: Path = NOTES_DIR) -> list[str]:
    """Problems with the notes of `tag`; empty when the release may go out."""
    try:
        parsed = parse_tag(tag)
        notes = load_notes(parsed.version, notes_dir)
    except NotesError as error:
        return [str(error)]
    if notes is None and parsed.needs_notes:
        path = _shown(notes_path(parsed.version, notes_dir))
        return [f"{tag} is a major or minor release and needs {path}."]
    return []


# ---------------------------------------------------------------- outputs


def _bbcode_inline(parts: tuple[Inline, ...]) -> str:
    out: list[str] = []
    for part in parts:
        if isinstance(part, Text):
            out.append(part.value)
        elif isinstance(part, Bold):
            out.append(f"[B]{_bbcode_inline(part.children)}[/B]")
        elif isinstance(part, Code):
            out.append(f"[ICODE]{part.value}[/ICODE]")
        else:
            label = _bbcode_inline(part.text)
            if part.autolink or label == part.url:
                out.append(f"[URL]{part.url}[/URL]")
            else:
                out.append(f"[URL={part.url}]{label}[/URL]")
    return "".join(out)


def _bb(text: str) -> str:
    return _bbcode_inline(parse_inline(text))


def _bbcode_blocks(blocks: list[Block]) -> list[str]:
    lines: list[str] = []
    for block in blocks:
        if isinstance(block, Heading):
            if lines:
                lines.append("")
            lines.append(f"[B]{_bb(block.text)}[/B]")
        elif isinstance(block, Paragraph):
            lines.append(_bb(block.text))
        else:
            lines.append("[LIST]")
            for item in block.items:
                lines.append(f"[*]{_bb(item.text)}")
                if item.children:
                    lines.append("[LIST]")
                    lines.extend(f"[*]{_bb(child)}" for child in item.children)
                    lines.append("[/LIST]")
            lines.append("[/LIST]")
    return lines


def forum_post(version: str, notes: Notes, *, review: bool = True) -> str:
    lines = [
        f"[B][SIZE=5]wLib {version}[/SIZE][/B]",
        "",
        f"[B]Download:[/B] [URL]{RELEASE_URL.format(version=version)}[/URL]",
    ]
    for section in notes.sections:
        if not section.blocks:
            continue
        lines += ["", f"[B][SIZE=4]{SECTION_TITLES[section.name]}[/SIZE][/B]"]
        body = _bbcode_blocks(section.blocks)
        if section.name == "Fixes":
            body = ['[SPOILER="Fixes and improvements"]', *body, "[/SPOILER]"]
        elif section.blocks and isinstance(section.blocks[0], Heading):
            lines.append("")
        lines += body
    if review:
        lines += ["", REVIEW_LINE]
    return "\n".join(lines) + "\n"


def _discord_inline(parts: tuple[Inline, ...], *, mark: str = "") -> str:
    """Discord text with `mark` around bold parts.

    Links become plain text, so the post shows no link previews.
    """
    out: list[str] = []
    for part in parts:
        if isinstance(part, Text):
            out.append(_DISCORD_SPECIAL_RE.sub(r"\\\1", part.value))
        elif isinstance(part, Code):
            out.append(f"`{part.value}`")
        elif isinstance(part, Bold):
            out.append(f"{mark}{_discord_inline(part.children)}{mark}")
        elif part.autolink:
            out.append(f"<{part.url}>")
        else:
            out.append(_discord_inline(part.text, mark=mark))
    return "".join(out)


def _first_sentence(text: str) -> tuple[Inline, ...]:
    for end in _SENTENCE_END_RE.finditer(text):
        try:
            return parse_inline(text[: end.start()])
        except NotesError:
            continue  # this end is inside bold text, code or a link
    return parse_inline(text)


@dataclass
class _DiscordLine:
    title: str
    summary: str

    def __str__(self) -> str:
        if self.title and self.summary:
            return f"- **{self.title}**: {self.summary}"
        return f"- **{self.title}**" if self.title else f"- {self.summary}"


def _discord_lines(section: Section) -> list[_DiscordLine]:
    """One line per ### group, and one per bullet outside of a group."""
    lines: list[_DiscordLine] = []
    group: _DiscordLine | None = None
    for block in section.blocks:
        if isinstance(block, Heading):
            title = _discord_inline(parse_inline(block.text))
            group = _DiscordLine(title, "")
            lines.append(group)
            continue
        texts = (
            [block.text]
            if isinstance(block, Paragraph)
            else [item.text for item in block.items]
        )
        if group is None:
            lines += [
                _DiscordLine("", _discord_inline(_first_sentence(text), mark="**"))
                for text in texts
            ]
        elif not group.summary:
            group.summary = _discord_inline(_first_sentence(texts[0]), mark="*")
    return lines


def _discord_fixes(section: Section) -> str:
    """All fixes in one line: how many, and in which parts of the app."""
    count = sum(len(b.items) for b in section.blocks if isinstance(b, BulletList))
    if not count:
        return ""
    areas = [
        _discord_inline(parse_inline(b.text))
        for b in section.blocks
        if isinstance(b, Heading)
    ]
    line = f"{count} fix" if count == 1 else f"{count} fixes"
    return f"{line}: {', '.join(areas)}." if areas else f"{line}."


def discord_post(version: str, notes: Notes) -> str:
    parts: list[tuple[str, list[_DiscordLine]]] = []
    for name in ("New", "Performance"):
        section = notes.section(name)
        if section is not None and section.blocks:
            parts.append((DISCORD_TITLES[name], _discord_lines(section)))
    fixes = notes.section("Fixes")
    fixes_line = _discord_fixes(fixes) if fixes is not None else ""

    def render() -> str:
        out = [f"# wLib {version}"]
        for title, lines in parts:
            out += ["", f"## {title}", *map(str, lines)]
        if fixes_line:
            out += ["", f"## {DISCORD_TITLES['Fixes']}", f"- {fixes_line}"]
        url = RELEASE_URL.format(version=version)
        out += ["", f"Download and full notes: <{url}>"]
        return "\n".join(out) + "\n"

    # Too long: the longest sentences go first. Every heading stays.
    removable = [line for _, lines in parts for line in lines if line.title]
    removable.sort(key=lambda line: len(line.summary))
    post = render()
    while len(post) > DISCORD_LIMIT and removable:
        removable.pop().summary = ""
        post = render()
    return post


def github_body(notes: Notes) -> str:
    return f"{MARKER_START}\n{notes.body}\n{MARKER_END}\n"


# ---------------------------------------------------------------- CLI


COMMANDS = ("check", "github", "forum", "lewdcorner", "discord")
POST_COMMANDS = ("forum", "lewdcorner", "discord")


def main(argv: list[str], notes_dir: Path = NOTES_DIR) -> int:
    command = argv[1] if len(argv) > 1 else ""
    newest = len(argv) == 2 and command in POST_COMMANDS
    if command not in COMMANDS or (len(argv) != 3 and not newest):
        print(__doc__, file=sys.stderr)
        return 2
    if command == "check":
        found = check(argv[2], notes_dir)
        for problem in found:
            print(f"::error::{problem}", file=sys.stderr)
        return 1 if found else 0
    try:
        parsed = parse_tag(newest_version(notes_dir) if newest else argv[2])
        notes = load_notes(parsed.version, notes_dir)
    except NotesError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    if command == "github":
        if notes is not None:
            sys.stdout.write(github_body(notes))
        return 0
    if notes is None:
        path = _shown(notes_path(parsed.version, notes_dir))
        print(f"No notes file: {path}", file=sys.stderr)
        return 1
    if command != "discord":
        sys.stdout.write(forum_post(parsed.version, notes, review=command == "forum"))
        return 0
    post = discord_post(parsed.version, notes)
    sys.stdout.write(post)
    if len(post) > DISCORD_LIMIT:
        print(
            f"warning: the Discord post has {len(post)} characters; "
            + f"Discord allows {DISCORD_LIMIT}.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

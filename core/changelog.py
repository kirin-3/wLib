# SPDX-License-Identifier: GPL-3.0-or-later
"""Read and select a game's changelog from an F95Zone or LewdCorner thread."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from html.parser import HTMLParser
from typing import Literal, TypedDict, final, override

from core.versions import compare_versions, same_version

MAX_CHANGELOG_CHARS = 200_000
_MAX_HEADING_LEN = 80

_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
_SKIP_TAGS = frozenset({"script", "style", "noscript", "template"})
_BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "dd",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "tbody",
        "tfoot",
        "thead",
        "tr",
        "ul",
    }
)
_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})

_SPOILER_PREFIX_RE = re.compile(r"^\s*spoiler\s*:?\s*", re.I)
_CHANGELOG_LABEL_RE = re.compile(r"^change[\s-]?log$", re.I)

# Short post-level section labels that end a plain-text changelog section.
_SECTION_LABELS = frozenset(
    {
        "overview",
        "thread updated",
        "release date",
        "developer",
        "developers",
        "publisher",
        "original title",
        "original name",
        "aliases",
        "alias",
        "also known as",
        "aka",
        "translator",
        "translators",
        "censored",
        "censorship",
        "os",
        "platform",
        "platforms",
        "language",
        "languages",
        "store",
        "stores",
        "genre",
        "genres",
        "installation",
        "install",
        "trailer",
        "developer notes",
        "dev notes",
        "translator notes",
        "other games",
        "credits",
        "download",
        "downloads",
        "download links",
        "links",
        "walkthrough",
        "extras",
        "mods",
        "translations",
    }
)
_DOWNLOAD_HEADING_RE = re.compile(r"^downloads?\b(?:\s*links?\b)?$", re.I)

_LIST_MARKER_RE = re.compile(r"^(?:•|[-*+–—])\s+")
_CHANGELOG_PREFIX_RE = re.compile(r"^change[\s-]?log\b[\s:\-–—]*", re.I)
_VERSION_PREFIX_RE = re.compile(
    r"^(?:version\b\.?|ver\.?|v\.?(?=\s*\d))[\s:\-–—]*",
    re.I,
)
_NAMED_PART_RE = re.compile(
    r"^(?:episode|ep|chapter|ch|season|part|pt|act|day|week|demo|release|build|update)"
    + r"\.?\s*#?\s*\d+(?:\.\d+)*[a-z]?(?=$|[\s:\-–—/|,)\]])",
    re.I,
)
_WIP_VERSION_RE = re.compile(
    r"^wip\.\d+[a-z]?(?=$|[\s:\-–—/|,)\]])",
    re.I,
)
_DOTTED_VERSION_RE = re.compile(
    r"^(\d+(?:\.\d+)+)(?:\.[a-z](?![a-z0-9])|[a-z](?![a-z0-9]))?"
    + r"(?:[-_.][a-z0-9]+)*(?=$|[\s:\-–—/|,)\]])",
    re.I,
)
_PREFIXED_NUMBER_RE = re.compile(
    r"^\d+(?:\.\d+)*[a-z]?(?:[-_][a-z0-9]+)?(?=$|[\s:\-–—/|,)\]])",
    re.I,
)
_DOTTED_DATE_RE = re.compile(
    r"^(?:(?:19|20)\d{2}\.\d{1,2}\.\d{1,2}|\d{1,2}\.\d{1,2}\.(?:19|20)\d{2})$"
)

_MONTHS = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_DATE_PATTERNS = (
    re.compile(
        r"(?<![\d.])(?:19|20)\d{2}[-/.](?:0?[1-9]|1[0-2])[-/.](?:0?[1-9]|[12]\d|3[01])(?![\d.])"
    ),
    re.compile(
        r"(?<![\d.])(?:0?[1-9]|[12]\d|3[01])[-/.](?:0?[1-9]|[12]\d|3[01])[-/.](?:19|20)\d{2}(?![\d.])"
    ),
    re.compile(
        r"(?<![\d.])(?:0?[1-9]|[12]\d|3[01])[-/](?:0?[1-9]|[12]\d|3[01])[-/]\d{2}(?![\d.])"
    ),
    re.compile(
        rf"\b{_MONTHS}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+(?:19|20)\d{{2}})?\b",
        re.I,
    ),
    re.compile(
        rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTHS}\.?(?:,?\s+(?:19|20)\d{{2}})?\b",
        re.I,
    ),
    re.compile(rf"\b{_MONTHS}\.?,?\s+(?:19|20)\d{{2}}\b", re.I),
)

_KEY_GROUP_MAP = {
    "ep": "ep",
    "episode": "ep",
    "ch": "ch",
    "chapter": "ch",
    "p": "part",
    "pt": "part",
    "part": "part",
    "s": "season",
    "season": "season",
    "v": "v",
    "ver": "v",
    "version": "v",
    "act": "act",
    "day": "day",
    "week": "week",
    "demo": "demo",
    "release": "release",
    "rel": "release",
    "build": "build",
    "update": "update",
    "upd": "update",
    "wip": "wip",
}
_KEY_NAMED_ALT = "|".join(sorted(_KEY_GROUP_MAP, key=len, reverse=True))
_KEY_TOKEN_RE = re.compile(
    r"(?<![a-z0-9])(?:"
    + rf"(?P<name>{_KEY_NAMED_ALT})\.?\s*#?\s*(?P<num>\d+(?:\.\d+)*(?:(?:\.[a-z]|[a-z])(?![a-z0-9]))?)"
    + r"|(?P<dotted>\d+(?:\.\d+)+(?:(?:\.[a-z]|[a-z])(?![a-z0-9]))?)"
    + r")(?![0-9])",
    re.I,
)
_ORDERABLE_TOKEN_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)*[a-z]*$", re.I)

_EMPTY_CONTENT_VALUES = frozenset({"", "n/a", "tba", "-"})
# A whole changelog that is only a pointer to another page.
_POINTER_VALUES = frozenset({"here", "link", "click here", "see here"})

_LABEL_WITH_TEXT_RE = re.compile(r"^change[\s-]?log\s*:\s*(?=\S)", re.I)
# Titles of nested spoilers that only group older entries.
_GROUP_TITLE_RE = re.compile(
    r"^(?:old|older|previous|past|earlier|all|full)"
    + r"(?:\s+(?:versions?|change[\s-]?logs?|updates?|entries|logs?|releases?))*$",
    re.I,
)
# The text after a version that reads as a sentence or a size, not as a heading.
_HEADING_REST_WORDS = frozenset(
    {
        "alpha", "and", "beta", "build", "changelog", "changes", "chapter", "demo",
        "early", "episode", "final", "first", "fix", "fixes", "full", "hotfix",
        "initial", "notes", "part", "patch", "preview", "public", "release",
        "released", "rework", "to", "update", "version",
    }
)  # fmt: skip
_UNIT_RE = re.compile(r"^(?:[kmg]b|hours?|hrs?|minutes?|mins?|times)\b", re.I)


class ChangelogEntry(TypedDict):
    version: str
    text: str


@dataclass(frozen=True)
class ParsedChangelog:
    entries: tuple[ChangelogEntry, ...]
    split: bool
    truncated: bool
    signed_out: bool = False


class ChangelogView(TypedDict):
    shown: list[ChangelogEntry]
    older: list[ChangelogEntry]
    notes: list[str]
    truncated: bool


@dataclass(frozen=True)
class _Line:
    text: str
    bold: bool
    depth: int
    block_start: bool
    follows_blank: bool
    is_list_item: bool


@dataclass
class _SpoilerStart:
    depth: int
    title: str = ""
    title_set: bool = False


@dataclass(frozen=True)
class _SpoilerEnd:
    depth: int


@dataclass(frozen=True)
class _MessageHide:
    depth: int


type _PostNode = _Line | _SpoilerStart | _SpoilerEnd | _MessageHide


def _clean_text(raw: str) -> str:
    cleaned = raw.replace("\u200b", "").replace("\ufeff", "").replace("\xa0", " ")
    return " ".join(cleaned.split())


def _is_changelog_label(text: str) -> bool:
    stripped = text.strip(" \t:[]()-–—")
    return bool(stripped and _CHANGELOG_LABEL_RE.fullmatch(stripped))


def _is_section_terminator(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    plain = stripped.strip(" \t:-–—").casefold()
    if plain in _SECTION_LABELS or _DOWNLOAD_HEADING_RE.fullmatch(plain):
        return True
    if ":" in stripped:
        head = stripped.split(":", 1)[0].strip(" \t-–—").casefold()
        if head in _SECTION_LABELS or _DOWNLOAD_HEADING_RE.fullmatch(head):
            return True
    return False


def _strip_dates(text: str) -> str:
    result = text
    for pattern in _DATE_PATTERNS:
        result = pattern.sub(" ", result)
    return result


def _normalize_token_number(raw: str) -> str:
    lower = re.sub(r"\.([a-z])$", r"\1", raw.lower())
    if "." in lower:
        return lower
    digits = lower.rstrip("abcdefghijklmnopqrstuvwxyz")
    suffix = lower[len(digits) :]
    normalized = digits.lstrip("0") or "0"
    return f"{normalized}{suffix}"


def changelog_key(text: str) -> tuple[tuple[str, str], ...]:
    """Return a display-only version key of normalized (name, number) tokens."""
    stripped = _strip_dates(text)
    stripped = re.sub(r"\bchange[\s-]?log\b", " ", stripped, flags=re.I)
    stripped = re.sub(r"\bs(\d+)\s*e(\d+)\b", r"season \1 ep \2", stripped, flags=re.I)
    tokens: list[tuple[str, str]] = []
    for match in _KEY_TOKEN_RE.finditer(stripped):
        name_raw = match.group("name")
        if name_raw is not None:
            group = _KEY_GROUP_MAP[name_raw.lower()]
            number = _normalize_token_number(match.group("num"))
            tokens.append((group, number))
        else:
            dotted = match.group("dotted")
            if dotted is not None:
                tokens.append(("v", _normalize_token_number(dotted)))
    return tuple(tokens)


def _versions_match(a: str, b: str) -> bool:
    if not a.strip() or not b.strip():
        return False
    if same_version(a, b):
        return True
    key_a = changelog_key(a)
    # "Chapter 1 - 1.0" and "v1.0 - Chapter 1" name the same version.
    return bool(key_a) and sorted(key_a) == sorted(changelog_key(b))


def _loose_number(number: str) -> str:
    """One spelling for "0.07" and "0.7", and for "1.0" and "1.0.0"."""
    segments = [segment.lstrip("0") or "0" for segment in number.split(".")]
    while len(segments) > 1 and segments[-1] == "0":
        _ = segments.pop()
    return ".".join(segments)


def _versions_match_loosely(a: str, b: str) -> bool:
    """A weaker match, used only when no entry matches exactly.

    One side may leave out a part the other names: "0.40" is "Season 2 v0.40",
    and "Chapter 3" is "Ch.3 v0.3". "Ep.2" is not "Ep.2 P3".
    """
    key_a, key_b = changelog_key(a), changelog_key(b)
    parts_a = {name: _loose_number(number) for name, number in key_a}
    parts_b = {name: _loose_number(number) for name, number in key_b}
    if len(parts_a) != len(key_a) or len(parts_b) != len(key_b):
        return False  # a range such as "v0.1.1 - v0.1.9"
    shared = parts_a.keys() & parts_b.keys()
    if not shared or any(parts_a[name] != parts_b[name] for name in shared):
        return False
    extra_a, extra_b = parts_a.keys() - shared, parts_b.keys() - shared
    if extra_a and extra_b:
        return False
    return "v" in shared or (extra_a | extra_b) <= {"v"}


def _find_version(entries: list[ChangelogEntry], version: str) -> int | None:
    """The first entry of this version; an exact match wins over a loose one."""
    for matches in (_versions_match, _versions_match_loosely):
        for idx, entry in enumerate(entries):
            if matches(entry["version"], version):
                return idx
    return None


def _order_token(version: str) -> str:
    cleaned = version.strip()
    if _ORDERABLE_TOKEN_RE.fullmatch(cleaned.lstrip("vV")):
        return cleaned
    key = changelog_key(cleaned)
    if len(key) == 1 and key[0][0] == "v":
        return key[0][1]
    return cleaned


def _has_order(version: str) -> bool:
    token = _order_token(version)
    return bool(
        token
        and _ORDERABLE_TOKEN_RE.fullmatch(token.lstrip("vV"))
        and compare_versions(token, token) == 0
    )


def _compare_entry_versions(a: str, b: str) -> int | None:
    if _versions_match(a, b):
        return 0
    return compare_versions(_order_token(a), _order_token(b))


def _unwrap_leading_bracket(text: str) -> str:
    if not text:
        return text
    pairs = {"[": "]", "(": ")"}
    opener = text[0]
    closer = pairs.get(opener)
    if closer is None:
        return text
    end = text.find(closer, 1)
    if end == -1:
        return text
    inner = text[1:end].strip()
    rest = text[end + 1 :].strip()
    return f"{inner} {rest}".strip() if inner else rest


def _reads_as_sentence(rest: str) -> bool:
    """Whether the text after a version continues a sentence ("Day 4 comes to …")."""
    if not rest[:1].isspace():
        return False
    words = rest.split()
    if not words:
        return False
    if _UNIT_RE.match(words[0]):
        return True
    first = words[0].strip(".,:;!?")
    return (
        len(words) >= 3
        and first.isalpha()
        and first.islower()
        and first not in _HEADING_REST_WORDS
    )


def _version_heading_kind(text: str) -> Literal["", "version", "titled"]:
    """How sure a line is a version heading: by itself, by its place, or not at all."""
    stripped = text.strip()
    if not stripped or len(stripped) > _MAX_HEADING_LEN:
        return ""
    if _LIST_MARKER_RE.match(stripped):
        return ""

    current = stripped
    had_version_prefix = False
    for _ in range(4):
        prev = current
        current = _unwrap_leading_bracket(current).strip()
        if m := _CHANGELOG_PREFIX_RE.match(current):
            remainder = current[m.end() :].strip()
            if remainder:
                current = remainder
        if m := _VERSION_PREFIX_RE.match(current):
            remainder = current[m.end() :].strip()
            if remainder:
                current = remainder
                had_version_prefix = True
        if current == prev:
            break

    if not current:
        return ""

    named = _NAMED_PART_RE.match(current)
    match = _WIP_VERSION_RE.match(current) or named
    if match is None and (match := _DOTTED_VERSION_RE.match(current)):
        if not had_version_prefix and _DOTTED_DATE_RE.fullmatch(match.group(1)):
            return ""
    if match is None and had_version_prefix:
        match = _PREFIXED_NUMBER_RE.match(current)
    if match is None:
        return ""
    rest = current[match.end() :]
    if not had_version_prefix and _reads_as_sentence(rest):
        return ""
    if named is None:
        words = re.findall(r"\w+", _strip_dates(rest))
        # "v0.2:" and, with its "v", a short label such as "v0.67.1 bug fix:".
        if not words or (had_version_prefix and len(words) <= 3 and rest[-1] == ":"):
            return "version"
    return "titled"


def _is_version_heading(line: _Line) -> bool:
    if line.is_list_item:
        return False
    kind = _version_heading_kind(line.text)
    # A line that is clearly a version needs no bold and no blank line before it.
    return kind == "version" or (
        kind == "titled" and (line.bold or line.block_start or line.follows_blank)
    )


@final
class _FirstPostParser(HTMLParser):
    """Read the first post's lines, bold state, spoilers and hidden blocks."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.logged_in: bool | None = None
        self.nodes: list[_PostNode] = []

        self._article_depth = 0
        self._seen_first_post = False
        self._wrapper_depth = 0
        self._skip_stack: list[str] = []
        self._hidden_stack: list[str] = []
        self._button_depth = 0
        self._button_is_spoiler = False
        self._button_parts: list[str] = []
        self._ignore_anchor_depth = 0

        self._spoilers: list[tuple[int, _SpoilerStart]] = []
        self._bold_depth = 0
        self._pre_depth = 0

        self._line_parts: list[str] = []
        self._line_has_bold = False
        self._line_has_non_bold = False
        self._line_is_list_item = False
        self._line_block_start = False
        self._line_follows_blank = False
        self._last_was_blank = False
        self._pending_block_start = True

    def _current_depth(self) -> int:
        return len(self._spoilers)

    def _flush_line(self, *, explicit_break: bool = False) -> None:
        raw = "".join(self._line_parts)
        text = _clean_text(raw)
        self._line_parts = []
        has_bold = self._line_has_bold
        has_non_bold = self._line_has_non_bold
        is_list_item = self._line_is_list_item
        block_start = self._line_block_start
        follows_blank = self._line_follows_blank

        self._line_has_bold = False
        self._line_has_non_bold = False
        self._line_is_list_item = False
        self._line_block_start = False
        self._line_follows_blank = False

        if text:
            final_text = f"• {text}" if is_list_item else text
            self.nodes.append(
                _Line(
                    text=final_text,
                    bold=has_bold and not has_non_bold,
                    depth=self._current_depth(),
                    block_start=block_start,
                    follows_blank=follows_blank,
                    is_list_item=is_list_item,
                )
            )
            self._last_was_blank = False
            self._pending_block_start = False
        elif (
            explicit_break
            and not self._last_was_blank
            and not self._pending_block_start
        ):
            self._last_was_blank = True

    def _append_text(self, text: str) -> None:
        if not text:
            return
        if not self._line_parts:
            self._line_block_start = self._pending_block_start
            self._line_follows_blank = self._last_was_blank
        self._line_parts.append(text)
        # Punctuation outside the bold ("<b>v0.2</b>:") does not change the line.
        if re.search(r"\w", text):
            if self._bold_depth > 0:
                self._line_has_bold = True
            else:
                self._line_has_non_bold = True

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr_map = {
            k.lower(): (v or "")
            for k, v in attrs
            if k.lower() in ("class", "aria-hidden", "tabindex", "data-logged-in")
        }
        if tag == "html" and self.logged_in is None:
            flag = attr_map.get("data-logged-in", "").strip().lower()
            if flag == "true":
                self.logged_in = True
            elif flag == "false":
                self.logged_in = False

        classes = attr_map.get("class", "").split()
        if (
            tag == "article"
            and not self._seen_first_post
            and ("message-threadStarterPost" in classes or "message--post" in classes)
        ):
            self._article_depth = 1
            self._seen_first_post = True
            return
        if self._article_depth:
            if tag == "article":
                self._article_depth += 1
        else:
            return

        if tag == "div":
            if self._wrapper_depth:
                self._wrapper_depth += 1
            elif "bbWrapper" in classes:
                self._wrapper_depth = 1
                self._pending_block_start = True
                self._last_was_blank = False
                return

        if not self._wrapper_depth:
            return

        if self._skip_stack:
            if tag not in _VOID_TAGS:
                self._skip_stack.append(tag)
            return
        if tag in _SKIP_TAGS:
            self._skip_stack.append(tag)
            return

        if self._hidden_stack:
            if tag not in _VOID_TAGS:
                self._hidden_stack.append(tag)
            return

        is_hidden = (
            "u-hidden" in classes
            or attr_map.get("aria-hidden", "").strip().lower() == "true"
        )
        if is_hidden:
            if tag not in _VOID_TAGS:
                self._hidden_stack.append(tag)
            return

        if self._button_depth:
            if tag == "button":
                self._button_depth += 1
            return
        if tag == "button":
            self._button_depth = 1
            self._button_is_spoiler = "bbCodeSpoiler-button" in classes
            self._button_parts = []
            return

        if self._ignore_anchor_depth:
            if tag == "a":
                self._ignore_anchor_depth += 1
            return
        if tag == "a" and attr_map.get("tabindex", "").strip() == "-1":
            self._ignore_anchor_depth = 1
            return

        if tag == "div" and "bbCodeSpoiler" in classes:
            self._flush_line()
            spoiler = _SpoilerStart(depth=self._current_depth() + 1)
            self._spoilers.append((self._wrapper_depth, spoiler))
            self.nodes.append(spoiler)
            self._pending_block_start = True
            self._last_was_blank = False
            return

        if any(c == "messageHide" or c.startswith("messageHide--") for c in classes):
            self.nodes.append(_MessageHide(depth=self._current_depth()))

        if tag == "br":
            self._flush_line(explicit_break=True)
            return
        if tag == "li":
            self._flush_line()
            self._line_is_list_item = True
            self._line_block_start = self._pending_block_start
            self._line_follows_blank = self._last_was_blank
            return
        if tag in _BLOCK_TAGS:
            self._flush_line()
            if tag == "pre":
                self._pre_depth += 1
            if tag in _HEADING_TAGS:
                self._bold_depth += 1
            return
        if tag in ("b", "strong"):
            self._bold_depth += 1

    @override
    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if not self._article_depth:
            return

        if self._wrapper_depth:
            if self._skip_stack:
                if tag == self._skip_stack[-1]:
                    _ = self._skip_stack.pop()
                if tag == "div":
                    self._close_wrapper_div()
                return
            if self._hidden_stack:
                if tag == self._hidden_stack[-1]:
                    _ = self._hidden_stack.pop()
                if tag == "div":
                    self._close_wrapper_div()
                return
            if self._button_depth:
                if tag == "button":
                    self._button_depth -= 1
                    if not self._button_depth and self._button_is_spoiler:
                        title = _SPOILER_PREFIX_RE.sub(
                            "", _clean_text("".join(self._button_parts))
                        )
                        if self._spoilers and not self._spoilers[-1][1].title_set:
                            self._spoilers[-1][1].title = title
                            self._spoilers[-1][1].title_set = True
                        self._button_parts = []
                        self._button_is_spoiler = False
                if tag == "div":
                    self._close_wrapper_div()
                return
            if self._ignore_anchor_depth:
                if tag == "a":
                    self._ignore_anchor_depth -= 1
                if tag == "div":
                    self._close_wrapper_div()
                return

            if tag in ("b", "strong"):
                if self._bold_depth > 0:
                    self._bold_depth -= 1
            elif tag == "li":
                self._flush_line()
            elif tag in _BLOCK_TAGS:
                self._flush_line()
                if tag == "pre" and self._pre_depth > 0:
                    self._pre_depth -= 1
                if tag in _HEADING_TAGS and self._bold_depth > 0:
                    self._bold_depth -= 1
                if tag == "div":
                    self._close_wrapper_div()
        if tag == "article":
            self._article_depth -= 1

    def _close_wrapper_div(self) -> None:
        if self._spoilers and self._spoilers[-1][0] == self._wrapper_depth:
            _, spoiler = self._spoilers.pop()
            self._flush_line()
            self.nodes.append(_SpoilerEnd(depth=spoiler.depth))
            self._pending_block_start = False
        self._wrapper_depth -= 1
        if self._wrapper_depth == 0:
            self._flush_line()

    @override
    def handle_data(self, data: str) -> None:
        if not self._wrapper_depth or self._skip_stack or self._hidden_stack:
            return
        if self._button_depth:
            if self._button_is_spoiler:
                self._button_parts.append(data)
            return
        if self._ignore_anchor_depth:
            return
        if self._pre_depth > 0:
            for part in data.splitlines(keepends=True):
                if part.endswith(("\n", "\r")):
                    self._append_text(part.rstrip("\r\n"))
                    self._flush_line(explicit_break=True)
                else:
                    self._append_text(part)
        else:
            self._append_text(data)


def _find_matching_spoiler_end(nodes: list[_PostNode], start_index: int) -> int:
    start = nodes[start_index]
    assert isinstance(start, _SpoilerStart)
    target_depth = start.depth
    for idx in range(start_index + 1, len(nodes)):
        node = nodes[idx]
        if isinstance(node, _SpoilerEnd) and node.depth == target_depth:
            return idx
    return len(nodes)


def _plain_section(nodes: list[_PostNode], start: int) -> list[_PostNode]:
    """The nodes up to the next known section label or DOWNLOAD heading."""
    for idx in range(start, len(nodes)):
        node = nodes[idx]
        label = (
            node.text
            if isinstance(node, _Line) and node.depth == 0
            else node.title
            if isinstance(node, _SpoilerStart) and node.depth == 1
            else ""
        )
        if _is_section_terminator(label):
            return nodes[start:idx]
    return nodes[start:]


def _extract_section_nodes(nodes: list[_PostNode]) -> list[_PostNode] | None:
    """Find the first changelog section in the first post's node stream."""
    # Pass 1: document-order scan at top level (depth 0) for either a spoiler
    # titled "Changelog" or a line that is only a "Changelog" label.
    idx = 0
    while idx < len(nodes):
        node = nodes[idx]
        if isinstance(node, _SpoilerStart) and node.depth == 1:
            end_idx = _find_matching_spoiler_end(nodes, idx)
            if _is_changelog_label(node.title):
                return nodes[idx + 1 : end_idx]
            idx = end_idx + 1
            continue
        if (
            isinstance(node, _Line)
            and node.depth == 0
            and _is_changelog_label(node.text)
        ):
            next_idx = idx + 1
            if next_idx < len(nodes) and isinstance(nodes[next_idx], _SpoilerStart):
                end_idx = _find_matching_spoiler_end(nodes, next_idx)
                return nodes[next_idx + 1 : end_idx]
            return _plain_section(nodes, next_idx)
        idx += 1

    # Pass 2: the text starts on the label's own line ("Changelog: v0.2 ...").
    for idx, node in enumerate(nodes):
        if not isinstance(node, _Line) or node.depth != 0:
            continue
        if label := _LABEL_WITH_TEXT_RE.match(node.text):
            first = replace(node, text=node.text[label.end() :], block_start=True)
            return [first, *_plain_section(nodes, idx + 1)]

    # Pass 3: fallback for a changelog-titled spoiler nested inside another container spoiler.
    for idx, node in enumerate(nodes):
        if isinstance(node, _SpoilerStart) and _is_changelog_label(node.title):
            end_idx = _find_matching_spoiler_end(nodes, idx)
            return nodes[idx + 1 : end_idx]

    return None


def _section_lines(section: list[_PostNode]) -> tuple[list[_Line], bool, bool]:
    """Flatten section nodes to lines, enforcing the 200,000-character limit.

    Returns ``(lines, has_message_hide, truncated)``.
    """
    has_hide = False
    lines: list[_Line] = []
    char_count = 0
    truncated = False

    for idx, node in enumerate(section):
        if isinstance(node, _MessageHide):
            has_hide = True
            continue
        if isinstance(node, _SpoilerStart):
            title = node.title.strip()
            if title and _version_heading_kind(title):
                # Emit nested spoiler title as a heading only if the spoiler's
                # first line does not already name the same version.
                first_inner_line: _Line | None = None
                for lookahead in section[idx + 1 :]:
                    if (
                        isinstance(lookahead, _SpoilerEnd)
                        and lookahead.depth == node.depth
                    ):
                        break
                    if isinstance(lookahead, _Line):
                        first_inner_line = lookahead
                        break
                if first_inner_line is None or not _versions_match(
                    title, first_inner_line.text
                ):
                    heading_line = _Line(
                        text=title,
                        bold=True,
                        depth=node.depth,
                        block_start=True,
                        follows_blank=True,
                        is_list_item=False,
                    )
                    if not truncated:
                        char_count, truncated = _append_bounded_line(
                            lines, heading_line, char_count
                        )
            elif (
                title
                and not truncated
                and not _is_changelog_label(title)
                and not _GROUP_TITLE_RE.match(title)
            ):
                # A title such as "Bug fixes" is part of the entry's text.
                title_line = _Line(title, True, node.depth, False, False, False)
                char_count, truncated = _append_bounded_line(
                    lines, title_line, char_count
                )
            continue
        if isinstance(node, _SpoilerEnd):
            continue
        if not truncated:
            char_count, truncated = _append_bounded_line(lines, node, char_count)

    # Drop a repeated bare "Changelog:" label at the start of the section.
    while lines and _is_changelog_label(lines[0].text):
        _ = lines.pop(0)
        if lines:
            lines[0] = replace(lines[0], block_start=True)

    return lines, has_hide, truncated


def _append_bounded_line(
    lines: list[_Line], line: _Line, char_count: int
) -> tuple[int, bool]:
    sep = 1 if lines else 0
    extra = sep + len(line.text)
    if char_count + extra <= MAX_CHANGELOG_CHARS:
        lines.append(line)
        return char_count + extra, False
    remaining = MAX_CHANGELOG_CHARS - char_count - sep
    if remaining > 0:
        clipped = line.text[:remaining].rstrip()
        if clipped:
            lines.append(replace(line, text=clipped))
    return MAX_CHANGELOG_CHARS, True


def _join_entry_lines(lines: list[_Line]) -> str:
    parts: list[str] = []
    for idx, line in enumerate(lines):
        if idx > 0 and line.follows_blank:
            parts.append("")
        parts.append(line.text)
    return "\n".join(parts).strip()


def _split_entries(lines: list[_Line]) -> tuple[list[ChangelogEntry], bool]:
    if not lines:
        return [], False

    heading_indices = [
        idx for idx, line in enumerate(lines) if _is_version_heading(line)
    ]
    if not heading_indices:
        return [{"version": "", "text": _join_entry_lines(lines)}], False

    entries: list[ChangelogEntry] = []
    first_heading = heading_indices[0]
    if first_heading > 0:
        preamble = _join_entry_lines(lines[:first_heading])
        if preamble:
            entries.append({"version": "", "text": preamble})

    for pos, h_idx in enumerate(heading_indices):
        next_idx = (
            heading_indices[pos + 1] if pos + 1 < len(heading_indices) else len(lines)
        )
        heading_text = lines[h_idx].text.strip().rstrip(":").strip()
        body = _join_entry_lines(lines[h_idx + 1 : next_idx])
        entries.append({"version": heading_text, "text": body})

    return entries, True


def parse_changelog(html: str, *, site: str = "f95") -> ParsedChangelog | None:
    """Extract and split the first post's changelog from a thread HTML page."""
    parser = _FirstPostParser()
    parser.feed(html)
    parser.close()

    if site == "f95" and parser.logged_in is False:
        return ParsedChangelog(
            entries=(), split=False, truncated=False, signed_out=True
        )

    section = _extract_section_nodes(parser.nodes)
    if section is None:
        return None

    lines, has_hide, truncated = _section_lines(section)
    if has_hide:
        return ParsedChangelog(
            entries=(), split=False, truncated=False, signed_out=True
        )

    if not lines or (
        len(lines) == 1
        and lines[0].text.strip(" .!").casefold()
        in _EMPTY_CONTENT_VALUES | _POINTER_VALUES
    ):
        return None

    entries, is_split = _split_entries(lines)
    if not entries:
        return None

    return ParsedChangelog(
        entries=tuple(entries),
        split=is_split,
        truncated=truncated,
        signed_out=False,
    )


def _entry_has_content(entry: ChangelogEntry) -> bool:
    return entry["text"].strip().casefold() not in _EMPTY_CONTENT_VALUES


def _text_names_version(text: str, version: str) -> bool:
    target = version.strip()
    if not target:
        return False
    target_key = changelog_key(target)
    if target_key:
        text_key = changelog_key(text)
        # Check contiguous subsequence match of version tokens.
        width = len(target_key)
        for i in range(len(text_key) - width + 1):
            if text_key[i : i + width] == target_key:
                return True
    escaped = re.escape(target)
    if re.search(rf"(?<![a-z0-9.]){escaped}(?![a-z0-9.])", text, re.I):
        return True
    return False


def _order_newest_first(entries: list[ChangelogEntry]) -> list[ChangelogEntry]:
    orderable = [
        (idx, entry["version"])
        for idx, entry in enumerate(entries)
        if entry["version"] and _has_order(entry["version"])
    ]
    if len(orderable) >= 2:
        first_ver = orderable[0][1]
        last_ver = orderable[-1][1]
        if _compare_entry_versions(first_ver, last_ver) == -1:
            return list(reversed(entries))
    return entries


def _newest_with_content(
    entries: list[ChangelogEntry],
) -> tuple[list[ChangelogEntry], list[ChangelogEntry]]:
    if not entries:
        return [], []
    chosen_idx = next(
        (
            idx
            for idx, entry in enumerate(entries)
            if entry["version"] and _entry_has_content(entry)
        ),
        0,
    )
    # Text above the first version heading belongs to no version; it stays on top.
    keep = {0, chosen_idx} if not entries[0]["version"] else {chosen_idx}
    shown = [entry for idx, entry in enumerate(entries) if idx in keep]
    older = [entry for idx, entry in enumerate(entries) if idx not in keep]
    return shown, older


def select_changelog(
    parsed: ParsedChangelog,
    installed: str,
    latest: str,
) -> ChangelogView:
    """Select which changelog entries to show first and which notes to attach."""
    entries = list(parsed.entries)
    if not entries:
        return {
            "shown": [],
            "older": [],
            "notes": [],
            "truncated": parsed.truncated,
        }

    installed_clean = installed.strip()
    latest_clean = latest.strip()

    if not parsed.split:
        combined = "\n".join(e["text"] for e in entries)
        notes: list[str] = []
        if not latest_clean or not _text_names_version(combined, latest_clean):
            notes.append("unsplit")
        return {
            "shown": entries,
            "older": [],
            "notes": notes,
            "truncated": parsed.truncated,
        }

    ordered = _order_newest_first(entries)
    notes = []
    if latest_clean and _find_version(ordered, latest_clean) is None:
        notes.append("latest_missing")

    if not installed_clean:
        shown, older = _newest_with_content(ordered)
        return {
            "shown": shown,
            "older": older,
            "notes": notes,
            "truncated": parsed.truncated,
        }

    cutoff = _find_version(ordered, installed_clean)
    all_newer = False
    if cutoff is None:
        orders = [
            _compare_entry_versions(entry["version"], installed_clean)
            for entry in ordered
        ]
        cutoff = next((i for i, order in enumerate(orders) if order in (0, -1)), None)
        all_newer = bool(orders) and orders[-1] == 1

    if cutoff is not None:
        shown = ordered[:cutoff]
        older = ordered[cutoff:]
    elif all_newer:
        shown = ordered
        older = []
    else:
        shown, older = _newest_with_content(ordered)
        notes.append("installed_missing")

    return {
        "shown": shown,
        "older": older,
        "notes": notes,
        "truncated": parsed.truncated,
    }

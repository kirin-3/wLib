# SPDX-License-Identifier: GPL-3.0-or-later
"""Names of the parts of one game (seasons, episodes, chapters) and the install choice.

Pure functions: no database and no file access. A part is a launch target with
`version_kind = 'part'`; the default target is a part too, named by
`games.default_target_label`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Literal, NamedTuple, TypedDict

from core.archive_volumes import archive_stem
from core.versions import same_version

PartWord = Literal["season", "episode", "chapter", "part"]


class PartRef(NamedTuple):
    """A part word with its number: ("season", 3) for "Season 3" and "S3"."""

    word: PartWord
    number: int


_WORDS: dict[str, PartWord] = {
    "season": "season",
    "seasons": "season",
    "s": "season",
    "episode": "episode",
    "episodes": "episode",
    "eps": "episode",
    "ep": "episode",
    "e": "episode",
    "chapter": "chapter",
    "chapters": "chapter",
    "chap": "chapter",
    "ch": "chapter",
    "part": "part",
    "parts": "part",
    "pt": "part",
    "p": "part",
}
# More numbers after the first one: "Season 1 & 2", "Ch. 1-4".
_MORE = r"(?P<more>(?:\s*(?:-|–|—|&|\+|,|/|\bto\b|\band\b)\s*\d{1,3}(?![0-9]|\.\d))*)"
# A single letter counts only with its number right after it (or after a dot),
# so "PS2", "v1.2p3", "P2P" and "1080p" name no part.
_REF = re.compile(
    r"(?:(?<![A-Za-z0-9])|(?<=s\d)(?=e\d))(?:"
    + r"(?P<word>seasons?|episodes?|eps?|chapters?|chap|ch|parts?|pt)[\s._#:\-]*(?P<number>\d{1,3})(?!\d)"
    + r"|(?P<letter>[spe])(?:\.\s*)?(?P<short>\d{1,2})(?=$|[^0-9A-Za-z.]|\.(?!\d)|[ve]\.?\d)"
    + r")"
    + _MORE,
    re.I,
)
_SIDE_STORY = re.compile(
    r"\bside[ -]?stor(?:y|ies)\b|\bspin[ -]?offs?\b|\bprologue\b", re.I
)
_VERSION = r"(?:\bv(?:er(?:sion)?)?\.?\s*\d+(?:\.\d+)*(?:[a-z]\d*)?|\b\d+(?:\.\d+)+(?:[a-z]\d*)?)\b\+?"
# The first group is a part with its number, which stays: "Chapter 2.5".
_VERSION_RANGE = re.compile(
    r"((?<![A-Za-z0-9])(?:seasons?|episodes?|eps?|chapters?|chap|ch|parts?|pt)[\s._#:\-]*\d{1,3}(?:\.\d+)?)"
    + rf"|{_VERSION}(?:\s*(?:-|–|—|\bto\b)\s*{_VERSION})*",
    re.I,
)
_EMPTY_BRACKETS = re.compile(r"\(\s*[-–—,+]*\s*\)|\[\s*[-–—,+]*\s*\]")
_EDGE_CHARS = " \t:;,-–—|"


def without_versions(text: str) -> str:
    """The text without version numbers and version ranges."""
    clean = _VERSION_RANGE.sub(lambda match: match.group(1) or " ", text)
    clean = _EMPTY_BRACKETS.sub(" ", clean)
    return " ".join(clean.split()).strip(_EDGE_CHARS)


def _refs(text: str) -> list[list[PartRef]]:
    """Each part word of the text with its numbers, in order."""
    found: list[list[PartRef]] = []
    for match in _REF.finditer(text):
        word = _WORDS[(match.group("word") or match.group("letter")).lower()]
        numbers = [int(match.group("number") or match.group("short"))]
        numbers += [
            int(m.group()) for m in re.finditer(r"\d+", match.group("more") or "")
        ]
        found.append([PartRef(word, number) for number in numbers])
    return found


def numbers_in_title(text: object) -> list[PartRef]:
    """The parts that a thread title or a version names, short forms included.

    A range names its last part: a release "Ch. 1-4" is the release of chapter 4.
    """
    refs = [group[-1] for group in _refs(without_versions(str(text or "")))]
    return list(dict.fromkeys(refs))


def heading_parts(heading: str) -> int:
    """How many parts a heading names: 0 for "Uncensored", 2 for "Season 1 & 2"."""
    text = without_versions(heading)
    refs = {ref for group in _refs(text) for ref in group}
    return len(refs) + (1 if _SIDE_STORY.search(text) else 0)


def part_refs(name: str) -> list[PartRef]:
    """Every part number of a part name: two for "Season 1 & 2"."""
    return list(dict.fromkeys(ref for group in _refs(name) for ref in group))


def label_part(label: str) -> str:
    """The part that a build's own label names ("Season 2 Win/Linux"), or "".

    "Part 1" in a label is a piece of a split archive, not a part of the game.
    """
    refs = [ref for ref in part_refs(without_versions(label)) if ref.word != "part"]
    if refs:
        return _ref_name(refs[0]) if len(refs) == 1 else ""
    side = _SIDE_STORY.search(label)
    return side.group(0).capitalize() if side else ""


def _ref_name(ref: PartRef) -> str:
    return f"{ref.word.capitalize()} {ref.number}"


def part_name(heading: str) -> str:
    """The display name of a part heading: no version range, normal letter case."""
    text = without_versions(heading)
    if len(text) > 1 and (text[0], text[-1]) in (("[", "]"), ("(", ")")):
        text = text[1:-1].strip(_EDGE_CHARS)
    match = _REF.fullmatch(text)
    if match and not match.group("more"):
        return _ref_name(_refs(text)[0][0])
    if text.isupper() and re.search(r"[^\W\d_]{3}", text):
        return " ".join(word.capitalize() for word in text.split())
    return text


def part_key(name: object) -> tuple[str, int | str]:
    """The identity of a part name; two names with one key are the same part."""
    text = str(name or "")
    refs = part_refs(text)
    if len(refs) == 1:
        return refs[0].word, refs[0].number
    if refs:
        return "text", " ".join(f"{ref.word} {ref.number}" for ref in refs)
    return "text", " ".join(text.split()).casefold()


def same_part(left: object, right: object) -> bool:
    """True when both names are set and name the same part."""
    a, b = part_key(left), part_key(right)
    return a == b and a != ("text", "")


def has_part_number(name: object) -> bool:
    return bool(_refs(str(name or "")))


def _squash(text: str) -> str:
    return "".join(char for char in text.casefold() if char.isalnum())


def _tokens(text: str) -> list[str]:
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)
    return [word.group().casefold() for word in re.finditer(r"[^\W_]+", spaced)]


def _holds_name(stem: str, name: str) -> bool:
    """The whole name is in the file name, at word borders."""
    wanted = _squash(name)
    words = _tokens(stem)
    return bool(wanted) and any(
        "".join(words[start:end]) == wanted
        for start in range(len(words))
        for end in range(start + 1, len(words) + 1)
    )


def part_in_file_name(name: str, title: str, part_names: Iterable[str] = ()) -> str:
    """The part that a download's file name names, or "".

    `title` is the game's title: a part number it also has says nothing about
    the file ("Fall of Grace: Chapter 2"). `part_names` are the names of the
    game's parts; a name without a number counts when the file has all of it.
    """
    stem = archive_stem(name)
    names = [part for part in part_names if part.strip()]
    in_title = {ref for group in _refs(title) for ref in group}
    refs = [
        group[0]
        for group in _refs(stem)
        if len(group) == 1 and group[0] not in in_title
    ]
    for ref in refs:
        for part in names:
            if part_key(part) == ref:
                return part
    if refs:
        return _ref_name(refs[0])
    unnumbered = [
        part
        for part in names
        if not has_part_number(part)
        and not _holds_name(title, part)
        and _holds_name(stem, part)
    ]
    return max(unnumbered, key=len, default="")


def file_part_is_current(part: str, latest: object, file_version: object) -> bool:
    """Whether a file without download data has the thread's current part."""
    if part_key(part) in numbers_in_title(latest):
        return True
    return bool(str(file_version or "").strip() and str(latest or "").strip()) and (
        same_version(file_version, latest)
    )


def part_is_outdated(part: str, latest: object) -> bool:
    """Whether the thread has moved on to a later part since `part` was current.

    A finished download keeps saying that its part is the current one. A later
    part than the latest known version names is new, not outdated.
    """
    refs = part_refs(part)
    if len(refs) != 1:
        return False
    word, number = refs[0]
    named = [ref.number for ref in numbers_in_title(latest) if ref.word == word]
    return bool(named) and number < min(named)


def installed_part_name(game: Mapping[str, object], version: object) -> str:
    """The default target's part: its name, else the part in its version, else ""."""
    name = str(game.get("default_target_label") or "").strip()
    if name:
        return name
    refs = numbers_in_title(version)
    return _ref_name(refs[0]) if refs else ""


class PartPlan(TypedDict):
    """The preselected choices of the install dialog."""

    mode: Literal["new", "update", "part", "ask"]
    # Why nothing is preselected: "installed_unknown" or "file_unnamed".
    reason: str
    # The additional target to update; None is the default target.
    target_id: int | None
    name: str
    installed_name: str
    # The default target has no name of its own, so adding a part must ask.
    installed_name_required: bool
    make_default: bool


def plan_part_install(
    game: Mapping[str, object],
    targets: Sequence[Mapping[str, object]],
    part: str,
    *,
    current: bool = False,
    installed: bool = True,
    default_version: object = None,
) -> PartPlan:
    """Choose what the install dialog preselects for a download of `part`.

    `part` is "" when the download names none. `current` says that it is the
    thread's current part. `default_version` is the version of the default
    target when it is not `games.version`.
    """
    version = game.get("version") if default_version is None else default_version
    installed_name = installed_part_name(game, version)
    plan: PartPlan = {
        "mode": "update",
        "reason": "",
        "target_id": None,
        "name": part,
        "installed_name": installed_name,
        "installed_name_required": not str(
            game.get("default_target_label") or ""
        ).strip(),
        "make_default": current,
    }
    if not installed:
        plan["mode"] = "new"
        return plan
    parts = [t for t in targets if t.get("version_kind") == "part"]
    if not part:
        if parts or has_part_number(game.get("default_target_label")):
            plan["mode"], plan["reason"] = "ask", "file_unnamed"
        return plan
    if same_part(installed_name, part):
        return plan
    ordinary = [t for t in targets if not t.get("version_kind")]
    for target in (*parts, *ordinary):
        if same_part(target.get("label"), part):
            target_id = target.get("id")
            plan["target_id"] = target_id if isinstance(target_id, int) else None
            return plan
    if installed_name:
        plan["mode"] = "part"
    else:
        plan["mode"], plan["reason"] = "ask", "installed_unknown"
    return plan

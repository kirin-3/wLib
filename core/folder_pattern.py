# SPDX-License-Identifier: GPL-3.0-or-later
"""The folder pattern of Import folder, such as `{creator}/{title}/{version}`.

Turns the text into folder levels and reads the values from one folder name.
It never touches the disk; `core/game_scan.py` walks the folders and cleans
the values. The tokens are those of the library folder pattern. The rules and
the messages are the same in `ui/src/utils/folderPattern.ts`
(`tests/fixtures/import_patterns.json` holds the shared cases).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from core.messages import msg, msg_list

TOKENS = ("creator", "title", "version", "engine")
MAX_LEVELS = 6
MAX_TOKEN_USES = 2

_KNOWN_TOKEN_RE = re.compile(r"\{(" + "|".join(TOKENS) + r")\}")
_ANY_TOKEN_RE = re.compile(r"\{[^{}]*\}")


class FolderPatternError(ValueError):
    """The pattern cannot be read; the message is for the user."""


@dataclass(frozen=True)
class PatternLevel:
    """One folder level: its tokens in order, and how a name is split."""

    tokens: tuple[str, ...]
    regex: re.Pattern[str]
    # The level is `{version}` alone, which a game folder can leave out.
    only_version: bool

    def read(self, name: str) -> list[tuple[str, str]] | None:
        """The `(token, value)` pairs of a folder name, or None when it does not fit."""
        match = self.regex.fullmatch(name)
        if match is None:
            return None
        values = [
            (token, match.group(index + 1).strip())
            for index, token in enumerate(self.tokens)
        ]
        return values if all(value for _token, value in values) else None


@dataclass(frozen=True)
class FolderPattern:
    levels: tuple[PatternLevel, ...]


def _found(regex: re.Pattern[str], text: str) -> list[str]:
    return [match.group() for match in regex.finditer(text)]


def _literal(text: str) -> str:
    """Text between tokens: any case (re.IGNORECASE), and a space fits several."""
    return r"\s+".join(re.escape(part) for part in re.split(r"\s+", text))


def _token_regex(token: str, alone: bool) -> str:
    if token == "title":
        # The title takes as much as it can: "Game 2 0.5" is "Game 2", 0.5.
        return "(.+)"
    if token == "version" and not alone:
        return r"(v?\d.*?)"
    return "(.+?)"


def _parse_level(text: str) -> PatternLevel:
    tokens: list[str] = []
    regex = ""
    end = 0
    alone = len(_found(_KNOWN_TOKEN_RE, text)) == 1
    for match in _KNOWN_TOKEN_RE.finditer(text):
        between = text[end : match.start()]
        token = match.group(1)
        if tokens and not between:
            raise FolderPatternError(
                msg(
                    "settings.message.pattern_needs_text_between",
                    first=f"{{{tokens[-1]}}}",
                    second=f"{{{token}}}",
                )
            )
        regex += _literal(between) + _token_regex(token, alone)
        tokens.append(token)
        end = match.end()
    regex += _literal(text[end:])
    return PatternLevel(
        tuple(tokens),
        re.compile(regex, re.IGNORECASE | re.DOTALL),
        only_version=text == "{version}",
    )


def parse_folder_pattern(text: str) -> FolderPattern:
    """Read a pattern. Raises `FolderPatternError` with a message for the user."""
    parts = [part.strip() for part in re.split(r"[/\\]+", text)]
    parts = [part for part in parts if part]
    unknown = [
        name
        for part in parts
        for name in _found(_ANY_TOKEN_RE, _KNOWN_TOKEN_RE.sub("", part))
    ]
    if unknown:
        raise FolderPatternError(
            msg(
                "settings.message.pattern_unknown_parts",
                unknown=msg_list(dict.fromkeys(unknown), "and"),
                known=msg_list([f"{{{token}}}" for token in TOKENS], "and"),
            )
        )
    used = [name for part in parts for name in _found(_KNOWN_TOKEN_RE, part)]
    if "{title}" not in used:
        raise FolderPatternError(
            msg("settings.message.pattern_needs_title", title="{title}")
        )
    for token in TOKENS:
        if used.count(f"{{{token}}}") > MAX_TOKEN_USES:
            raise FolderPatternError(
                msg("settings.message.pattern_at_most_twice", part=f"{{{token}}}")
            )
    if len(parts) > MAX_LEVELS:
        raise FolderPatternError(
            msg("settings.message.pattern_levels", number=MAX_LEVELS)
        )
    return FolderPattern(tuple(_parse_level(part) for part in parts))

# SPDX-License-Identifier: GPL-3.0-or-later
"""The gallery choice of one game (customize-game-artwork-and-tags).

Pure value handling for `games.gallery_choice`: automatic order, one
source, or several sources joined in order. Kept apart from `core.artwork`
so `core.database` and `core.library_backup` can use it without importing
the network side.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import NamedTuple, cast

from core.messages import msg

GALLERY_CHOICE_COLUMN = "gallery_choice"
GALLERY_MODES: tuple[str, ...] = ("auto", "provider", "combine")
CORE_GALLERY_SOURCES: tuple[str, ...] = ("f95", "lc", "stored")
STORE_GALLERY_SOURCES: tuple[str, ...] = ("itch", "steam", "dlsite", "vndb")
GALLERY_SOURCES: tuple[str, ...] = (*CORE_GALLERY_SOURCES, *STORE_GALLERY_SOURCES)


class GalleryChoice(NamedTuple):
    mode: str = "auto"
    sources: tuple[str, ...] = ()

    @property
    def is_default(self) -> bool:
        return self.mode == "auto"


DEFAULT_GALLERY_CHOICE = GalleryChoice()


def _decode(value: object) -> object:
    if isinstance(value, str):
        if not value.strip():
            return None
        try:
            return cast(object, json.loads(value))
        except ValueError:
            return None
    return value


def gallery_choice_written(value: object) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    return isinstance(value, Mapping)


def normalize_gallery_choice(value: object) -> GalleryChoice:
    """The choice of a stored or imported value; unusable parts are dropped."""
    decoded = _decode(value)
    if not isinstance(decoded, Mapping):
        return DEFAULT_GALLERY_CHOICE
    raw = cast(Mapping[object, object], decoded)
    mode = raw.get("mode")
    mode_text = mode.strip().lower() if isinstance(mode, str) else ""
    if mode_text not in GALLERY_MODES:
        return DEFAULT_GALLERY_CHOICE
    sources: list[str] = []
    items = raw.get("sources")
    if isinstance(items, list):
        for item in cast(list[object], items):
            if isinstance(item, str):
                site = item.strip().lower()
                if site in GALLERY_SOURCES and site not in sources:
                    sources.append(site)
    if mode_text == "auto" or not sources:
        return DEFAULT_GALLERY_CHOICE
    if mode_text == "provider":
        sources = sources[:1]
    return GalleryChoice(mode_text, tuple(sources))


def encode_gallery_choice(choice: GalleryChoice) -> str:
    """The stored form; `{}` for automatic (an explicit reset)."""
    if choice.is_default:
        return "{}"
    return json.dumps(
        {"mode": choice.mode, "sources": list(choice.sources)}, separators=(",", ":")
    )


def gallery_choice_payload(choice: GalleryChoice) -> dict[str, object]:
    return {"mode": choice.mode, "sources": list(choice.sources)}


class GalleryChoiceError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code: str = code


def parse_gallery_choice(value: object) -> GalleryChoice:
    """Check a submitted choice; nothing is dropped silently."""
    if not isinstance(value, Mapping):
        raise GalleryChoiceError(
            "invalid_choice", msg("internal.gallery_choice.gallery_choice_must_object")
        )
    raw = cast(Mapping[str, object], value)
    mode = raw.get("mode", "auto")
    if not isinstance(mode, str) or mode not in GALLERY_MODES:
        raise GalleryChoiceError(
            "invalid_mode",
            msg("internal.gallery_choice.choose_automatic_one_source_or_combined"),
        )
    items = raw.get("sources", [])
    if not isinstance(items, list):
        raise GalleryChoiceError(
            "invalid_sources", msg("internal.arguments.sources_must_list")
        )
    sources: list[str] = []
    for item in cast(list[object], items):
        if not isinstance(item, str) or item not in GALLERY_SOURCES:
            raise GalleryChoiceError(
                "invalid_sources", msg("internal.gallery_choice.source_has_no_gallery")
            )
        if item in sources:
            raise GalleryChoiceError(
                "duplicate_source", msg("common.message.each_source_can_in_list")
            )
        sources.append(item)
    if mode == "auto":
        return DEFAULT_GALLERY_CHOICE
    if not sources:
        raise GalleryChoiceError(
            "invalid_sources", msg("common.message.choose_at_least_one_source")
        )
    if mode == "provider" and len(sources) != 1:
        raise GalleryChoiceError(
            "invalid_sources", msg("game.message.choose_one_source")
        )
    return GalleryChoice(mode, tuple(sources))


__all__ = [
    "CORE_GALLERY_SOURCES",
    "DEFAULT_GALLERY_CHOICE",
    "GALLERY_CHOICE_COLUMN",
    "GALLERY_MODES",
    "GALLERY_SOURCES",
    "STORE_GALLERY_SOURCES",
    "GalleryChoice",
    "GalleryChoiceError",
    "encode_gallery_choice",
    "gallery_choice_payload",
    "gallery_choice_written",
    "normalize_gallery_choice",
    "parse_gallery_choice",
]

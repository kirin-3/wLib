# SPDX-License-Identifier: GPL-3.0-or-later
"""The user's own choices about the taste that "For you" works out.

One JSON setting holds them, so exports, backups and sync carry them with the
general settings:

    {"boost": ["strategy"], "ignore": ["sandbox"]}

Names compare by `tag_keys.tag_key`, and a tag is in one list only. A tag that
the catalog does not know stays: a later catalog can bring it back. This module
owns the format, the limits and the merge rule. It is pure: the database, the
backup import and the bridge call it with values. `core/recommendations.py`
applies the choices.
"""

from __future__ import annotations

import json
from typing import Literal, NamedTuple, TypedDict, cast

from core.messages import msg
from core.tag_keys import tag_key

TasteChoice = Literal["boost", "ignore", "normal"]
TASTE_CHOICES: tuple[TasteChoice, ...] = ("boost", "ignore", "normal")

TAGS_MAX = 200
TEXT_MAX = 300


class TasteChoices(TypedDict):
    """Tag names; new ones go last."""

    boost: list[str]
    ignore: list[str]


class Change(NamedTuple):
    taste: TasteChoices
    error: str = ""
    # "invalid_tag", "invalid_choice" or "list_full" with an error.
    error_code: str = ""


def empty() -> TasteChoices:
    return {"boost": [], "ignore": []}


def is_empty(taste: TasteChoices) -> bool:
    return not (taste["boost"] or taste["ignore"])


def _name(value: object) -> str:
    """A tag name; "" when it is unusable (a cut name matches nothing)."""
    if not isinstance(value, str):
        return ""
    # A lone surrogate from the page or a file cannot be stored.
    text = value.encode("utf-8", "ignore").decode().strip()
    return text if len(text) <= TEXT_MAX and tag_key(text) else ""


def _items(value: object) -> list[object]:
    return cast(list[object], value) if isinstance(value, list) else []


def normalize(value: object) -> TasteChoices:
    """The usable part: no bad names, no tag twice, at most the limits.

    The first list with a tag keeps it, `boost` before `ignore`.
    """
    taste = empty()
    if not isinstance(value, dict):
        return taste
    raw = cast(dict[str, object], value)
    seen: set[str] = set()
    for names, items in (
        (taste["boost"], _items(raw.get("boost"))),
        (taste["ignore"], _items(raw.get("ignore"))),
    ):
        for item in items:
            if len(names) >= TAGS_MAX:
                break
            name = _name(item)
            if not name or (key := tag_key(name)) in seen:
                continue
            seen.add(key)
            names.append(name)
    return taste


def parse(raw: object) -> TasteChoices | None:
    """A stored or imported value, or None when it says nothing.

    An object with empty lists is a reset. Blank text, bad JSON, an object
    without either list and lists with only unusable items are None, so an
    import keeps the local choices.
    """
    value = raw
    if isinstance(raw, str):
        try:
            value = cast(object, json.loads(raw))
        except (ValueError, RecursionError):
            return None
    if not isinstance(value, dict):
        return None
    lists = [
        cast(list[object], item)
        for name in ("boost", "ignore")
        if isinstance(item := cast(dict[str, object], value).get(name), list)
    ]
    if not lists:
        return None
    taste = normalize(cast(object, value))
    return None if any(lists) and is_empty(taste) else taste


def stored(raw: object) -> TasteChoices:
    """The choices of a stored setting; empty when it is unset or unreadable."""
    return parse(raw) or empty()


def encode(taste: TasteChoices) -> str:
    return json.dumps(taste, ensure_ascii=False)


def keys(names: list[str]) -> set[str]:
    return {tag_key(name) for name in names}


def set_choice(taste: TasteChoices, tag: object, choice: object) -> Change:
    """The choices with one tag boosted, ignored or back to normal.

    A full list refuses a new tag and drops nothing.
    """
    wanted = next((item for item in TASTE_CHOICES if item == choice), None)
    if wanted is None:
        return Change(
            taste,
            msg("internal.discover_taste.unknown_choice_for_tag"),
            "invalid_choice",
        )
    name = _name(tag)
    if not name:
        return Change(taste, msg("discover.taste.tag_cannot_changed"), "invalid_tag")
    key = tag_key(name)
    boost = [item for item in taste["boost"] if tag_key(item) != key]
    ignore = [item for item in taste["ignore"] if tag_key(item) != key]
    if wanted != "normal":
        before, names = (
            (taste["boost"], boost) if wanted == "boost" else (taste["ignore"], ignore)
        )
        if len(names) < len(before):
            return Change(taste)
        if len(names) >= TAGS_MAX:
            error = msg(f"discover.taste.{wanted}_full", limit=TAGS_MAX)
            return Change(taste, error, "list_full")
        names.append(name)
    return Change({"boost": boost, "ignore": ignore})


def merge(local: TasteChoices, incoming: TasteChoices) -> TasteChoices:
    """Both together: the local choice wins for a tag in both, also at a limit."""
    known = keys(local["boost"]) | keys(local["ignore"])
    return normalize(
        {
            name: [*mine, *(tag for tag in theirs if tag_key(tag) not in known)]
            for name, mine, theirs in (
                ("boost", local["boost"], incoming["boost"]),
                ("ignore", local["ignore"], incoming["ignore"]),
            )
        }
    )


def restore(taste: TasteChoices, removed: object) -> Change:
    """Undo of a reset: the removed choices again; those made since then win."""
    before = parse(removed)
    if before is None:
        return Change(
            taste, msg("discover.taste.choices_cannot_restored"), "invalid_tag"
        )
    return Change(merge(taste, before))

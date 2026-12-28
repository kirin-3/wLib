# SPDX-License-Identifier: GPL-3.0-or-later
"""The Hidden list: games, developers and tags that Discover leaves out.

One JSON setting holds the whole list, so exports, backups and sync carry it
with the general settings:

    {"games": [{"title": "…", "ids": ["f95:123", "dlsite:RJ…"]}],
     "developers": ["Studio X"], "tags": ["netorare"]}

This module owns the format, the comparison keys and the merge rule. It is
pure: the database, the backup import and the bridge call it with values.
`core/catalog_discover.py` matches the entries against the index.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Literal, NamedTuple, TypedDict, cast

from core.messages import msg
from core.tag_keys import developer_key, tag_key

HiddenKind = Literal["game", "developer", "tag"]
HIDDEN_KINDS: tuple[HiddenKind, ...] = ("game", "developer", "tag")

GAMES_MAX = 5000
DEVELOPERS_MAX = 1000
TAGS_MAX = 500
TEXT_MAX = 300
# Listings of one game entry: a card has at most one per site.
IDS_MAX = 32


class HiddenGame(TypedDict):
    title: str
    # `site:id` of each listing the card showed as its own when it was hidden.
    ids: list[str]


class HiddenList(TypedDict):
    """New entries go last."""

    games: list[HiddenGame]
    developers: list[str]
    tags: list[str]


HiddenEntry = HiddenGame | str


class AddResult(NamedTuple):
    hidden: HiddenList
    # The stored entry; the one already on the list when `added` is False.
    entry: HiddenEntry | None
    added: bool
    error: str = ""
    # "invalid_entry" or "list_full" with an error.
    error_code: str = ""


def empty() -> HiddenList:
    return {"games": [], "developers": [], "tags": []}


def is_empty(hidden: HiddenList) -> bool:
    return not (hidden["games"] or hidden["developers"] or hidden["tags"])


def _text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    # A lone surrogate from the page or a file cannot be stored.
    return value.encode("utf-8", "ignore").decode().strip()


def _name(value: object) -> str:
    """A developer or tag name; "" when it is too long (a cut name matches nothing)."""
    text = _text(value)
    return text if len(text) <= TEXT_MAX else ""


def _listing_id(value: object) -> str:
    kind, separator, identity = _name(value).partition(":")
    kind, identity = kind.strip().lower(), identity.strip()
    return f"{kind}:{identity}" if separator and kind and identity else ""


def _game(value: object) -> HiddenGame | None:
    if not isinstance(value, dict):
        return None
    raw = cast(dict[str, object], value)
    raw_ids = raw.get("ids")
    if not isinstance(raw_ids, list):
        return None
    ids: dict[str, str] = {}
    for item in cast(list[object], raw_ids):
        if found := _listing_id(item):
            _ = ids.setdefault(found.casefold(), found)
    if not ids:
        return None
    kept = list(ids.values())[:IDS_MAX]
    return {"title": _text(raw.get("title"))[:TEXT_MAX] or kept[0], "ids": kept}


def _id_keys(game: HiddenGame) -> set[str]:
    return {item.casefold() for item in game["ids"]}


def _items(raw: dict[str, object], name: str) -> list[object]:
    value = raw.get(name)
    return cast(list[object], value) if isinstance(value, list) else []


def _names(
    items: list[object], key_of: Callable[[object], str], limit: int
) -> list[str]:
    found: dict[str, str] = {}
    for item in items:
        name = _name(item)
        if key := key_of(name):
            _ = found.setdefault(key, name)
    return list(found.values())[:limit]


def normalize(value: object) -> HiddenList:
    """The usable part of a list: no bad items, no duplicates, at most the limits.

    Two games are the same entry when they share a listing. The first entry
    of a comparison key stays, so no listing is in two entries.
    """
    hidden = empty()
    if not isinstance(value, dict):
        return hidden
    raw = cast(dict[str, object], value)
    seen_ids: set[str] = set()
    for item in _items(raw, "games"):
        if len(hidden["games"]) >= GAMES_MAX:
            break
        game = _game(item)
        if game is None or _id_keys(game) & seen_ids:
            continue
        seen_ids |= _id_keys(game)
        hidden["games"].append(game)
    hidden["developers"] = _names(
        _items(raw, "developers"), developer_key, DEVELOPERS_MAX
    )
    hidden["tags"] = _names(_items(raw, "tags"), tag_key, TAGS_MAX)
    return hidden


def parse(raw: object) -> HiddenList | None:
    """A stored or imported value, or None when it says nothing.

    An object with empty lists is an emptied list. Blank text, bad JSON, an
    object without any of the three lists and lists with only unusable items
    are None, so an import keeps the local list.
    """
    value = raw
    if isinstance(raw, str):
        try:
            value = cast(object, json.loads(raw))
        except ValueError:
            return None
    if not isinstance(value, dict):
        return None
    lists = [
        cast(list[object], item)
        for name in ("games", "developers", "tags")
        if isinstance(item := cast(dict[str, object], value).get(name), list)
    ]
    if not lists:
        return None
    hidden = normalize(cast(object, value))
    return None if any(lists) and is_empty(hidden) else hidden


def stored(raw: object) -> HiddenList:
    """The list of a stored setting; empty when it is unset or unreadable."""
    return parse(raw) or empty()


def encode(hidden: HiddenList) -> str:
    return json.dumps(hidden, ensure_ascii=False)


def _find_game(hidden: HiddenList, keys: set[str]) -> HiddenGame | None:
    return next((game for game in hidden["games"] if _id_keys(game) & keys), None)


def _find_name(names: list[str], kind: HiddenKind, value: object) -> str:
    key_of = developer_key if kind == "developer" else tag_key
    key = key_of(_name(value))
    return next((name for name in names if key and key_of(name) == key), "")


def _invalid(hidden: HiddenList, kind: HiddenKind) -> AddResult:
    error = msg(f"discover.hidden.{kind}_refused")
    return AddResult(hidden, None, False, error, "invalid_entry")


def _full(hidden: HiddenList, kinds: str, limit: int) -> AddResult:
    error = msg(f"discover.hidden.{kinds}_full", limit=limit)
    return AddResult(hidden, None, False, error, "list_full")


def add(hidden: HiddenList, kind: HiddenKind, value: object) -> AddResult:
    """The list with one more entry; a full kind refuses it and drops nothing."""
    if kind == "game":
        game = _game(value)
        if game is None:
            return _invalid(hidden, "game")
        if known := _find_game(hidden, _id_keys(game)):
            return AddResult(hidden, known, False)
        if len(hidden["games"]) >= GAMES_MAX:
            return _full(hidden, "games", GAMES_MAX)
        return AddResult({**hidden, "games": [*hidden["games"], game]}, game, True)
    name = _name(value)
    if kind == "developer":
        if not developer_key(name):
            return _invalid(hidden, "developer")
        if known_name := _find_name(hidden["developers"], kind, name):
            return AddResult(hidden, known_name, False)
        if len(hidden["developers"]) >= DEVELOPERS_MAX:
            return _full(hidden, "developers", DEVELOPERS_MAX)
        return AddResult(
            {**hidden, "developers": [*hidden["developers"], name]}, name, True
        )
    if not tag_key(name):
        return _invalid(hidden, "tag")
    if known_name := _find_name(hidden["tags"], kind, name):
        return AddResult(hidden, known_name, False)
    if len(hidden["tags"]) >= TAGS_MAX:
        return _full(hidden, "tags", TAGS_MAX)
    return AddResult({**hidden, "tags": [*hidden["tags"], name]}, name, True)


def remove(
    hidden: HiddenList, kind: HiddenKind, value: object
) -> tuple[HiddenList, HiddenEntry | None]:
    """The list without one entry, and that entry (None when it is not there).

    A game is named by any one of its listing IDs.
    """
    if kind == "game":
        wanted = _listing_id(value).casefold()
        game = _find_game(hidden, {wanted}) if wanted else None
        if game is None:
            return hidden, None
        games = [item for item in hidden["games"] if item is not game]
        return {**hidden, "games": games}, game
    if kind == "developer":
        name = _find_name(hidden["developers"], kind, value)
        kept = [item for item in hidden["developers"] if item != name]
        return ({**hidden, "developers": kept}, name) if name else (hidden, None)
    name = _find_name(hidden["tags"], kind, value)
    kept = [item for item in hidden["tags"] if item != name]
    return ({**hidden, "tags": kept}, name) if name else (hidden, None)


def merge(local: HiddenList, incoming: HiddenList) -> HiddenList:
    """Both lists together: local entries stay as they are, also at a limit.

    A game of the file that shares a listing with a local entry gives that
    entry its other listings, so the game stays hidden when a site is turned
    off or the catalog splits the group. A listing never goes into two entries.
    """
    games: list[HiddenGame] = [
        {"title": game["title"], "ids": [*game["ids"]]} for game in local["games"]
    ]
    owners = {key: game for game in games for key in _id_keys(game)}
    for game in incoming["games"]:
        known = next(
            (owners[key] for item in game["ids"] if (key := item.casefold()) in owners),
            None,
        )
        if known is None:
            if len(games) >= GAMES_MAX:
                continue
            known = HiddenGame(title=game["title"], ids=[])
            games.append(known)
        for item in game["ids"]:
            if item.casefold() not in owners and len(known["ids"]) < IDS_MAX:
                known["ids"].append(item)
                owners[item.casefold()] = known
    return normalize(
        {
            "games": games,
            "developers": [*local["developers"], *incoming["developers"]],
            "tags": [*local["tags"], *incoming["tags"]],
        }
    )

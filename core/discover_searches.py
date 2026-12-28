# SPDX-License-Identifier: GPL-3.0-or-later
"""The saved searches of the Discover page, and which one is the default.

One JSON setting holds them all, so exports, backups and sync carry them with
the general settings:

    {"searches": [{"name": "My VNs", "search": "academy",
                   "filters": {"includeSites": ["vndb"], "sort": "rating"}}],
     "default": "My VNs"}

The name is the identity, compared without case. This module owns the format,
the limits and the merge rule. It checks the shape of `filters`, not the
meaning: a value or key that only a newer wLib knows stays. The page decides
what it can use (`ui/src/utils/discoverSearches.ts`). It is pure: the database,
the backup import and the bridge call it with values.
"""

from __future__ import annotations

import json
import math
from typing import NamedTuple, TypedDict, cast

from core.messages import msg

SEARCHES_MAX = 50
NAME_MAX = 40
# What `catalog_discover.parse_query()` reads of a search text.
SEARCH_MAX = 200
FILTER_KEYS_MAX = 32
VALUES_MAX = 200
VALUE_MAX = 200
# The largest whole number that the page reads back unchanged.
_NUMBER_MAX = 2**53 - 1

FilterValue = str | bool | int | float | list[str]


class SavedSearch(TypedDict):
    name: str
    search: str
    # Field names of `DiscoverViewState` (ui/src/utils/discoverView.ts).
    filters: dict[str, FilterValue]


class SavedSearches(TypedDict):
    """In the order they were saved."""

    searches: list[SavedSearch]
    # The name of one search, or "".
    default: str


class Change(NamedTuple):
    saved: SavedSearches
    error: str = ""
    # "invalid_name", "name_in_use", "list_full", "not_found" or "invalid_entry".
    error_code: str = ""


class Removal(NamedTuple):
    saved: SavedSearches
    removed: SavedSearch | None
    place: int
    was_default: bool


def empty() -> SavedSearches:
    return {"searches": [], "default": ""}


def _text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    # A lone surrogate from the page or a file cannot be stored.
    return value.encode("utf-8", "ignore").decode().strip()


def _name(value: object) -> str:
    """A usable name, or ""."""
    text = _text(value)
    return text if len(text) <= NAME_MAX else ""


def _filter_value(value: object) -> FilterValue | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value if math.isfinite(value) and abs(value) <= _NUMBER_MAX else None
    if isinstance(value, str):
        text = _text(value)
        return text if len(text) <= VALUE_MAX else None
    if not isinstance(value, list):
        return None
    found: dict[str, None] = {}
    for item in cast(list[object], value):
        text = _text(item)
        if text and len(text) <= VALUE_MAX:
            found[text] = None
    return list(found)[:VALUES_MAX]


def _filters(value: object) -> dict[str, FilterValue] | None:
    if not isinstance(value, dict):
        return None
    kept: dict[str, FilterValue] = {}
    for raw_key, raw in cast(dict[object, object], value).items():
        key = _text(raw_key)
        usable = _filter_value(raw)
        if not key or len(key) > VALUE_MAX or usable is None:
            continue
        kept[key] = usable
        if len(kept) >= FILTER_KEYS_MAX:
            break
    return kept


def _entry(value: object) -> SavedSearch | None:
    if not isinstance(value, dict):
        return None
    raw = cast(dict[str, object], value)
    name = _name(raw.get("name"))
    filters = _filters(raw.get("filters"))
    if not name or filters is None:
        return None
    return {
        "name": name,
        "search": _text(raw.get("search"))[:SEARCH_MAX].rstrip(),
        "filters": filters,
    }


def _find(saved: SavedSearches, name: object) -> int:
    """The place of a search, or -1."""
    key = _name(name).casefold()
    return next(
        (
            index
            for index, item in enumerate(saved["searches"])
            if key and item["name"].casefold() == key
        ),
        -1,
    )


def _named(saved: SavedSearches, name: object) -> str:
    """The stored spelling of a name, or "" when no search has it."""
    index = _find(saved, name)
    return saved["searches"][index]["name"] if index >= 0 else ""


def normalize(value: object) -> SavedSearches:
    """The usable part: no bad entries, no used names, at most the limit."""
    saved = empty()
    if not isinstance(value, dict):
        return saved
    raw = cast(dict[str, object], value)
    items = raw.get("searches")
    seen: set[str] = set()
    for item in cast(list[object], items) if isinstance(items, list) else []:
        if len(saved["searches"]) >= SEARCHES_MAX:
            break
        entry = _entry(item)
        if entry is None or entry["name"].casefold() in seen:
            continue
        seen.add(entry["name"].casefold())
        saved["searches"].append(entry)
    saved["default"] = _named(saved, raw.get("default"))
    return saved


def parse(raw: object) -> SavedSearches | None:
    """A stored or imported value, or None when it says nothing.

    An object with an empty `searches` list is an emptied list. Blank text, bad
    JSON, an object without that list and a list with only unusable entries are
    None, so an import keeps the local ones.
    """
    value = raw
    if isinstance(raw, str):
        try:
            value = cast(object, json.loads(raw))
        except (ValueError, RecursionError):
            return None
    if not isinstance(value, dict):
        return None
    items = cast(dict[str, object], value).get("searches")
    if not isinstance(items, list):
        return None
    saved = normalize(cast(object, value))
    return None if items and not saved["searches"] else saved


def stored(raw: object) -> SavedSearches:
    """The value of the stored setting; empty when it is unset or unreadable."""
    return parse(raw) or empty()


def encode(saved: SavedSearches) -> str:
    return json.dumps(saved, ensure_ascii=False)


def _invalid_name(saved: SavedSearches) -> Change:
    error = msg("discover.saved.name_needs_1_to_characters", limit=NAME_MAX)
    return Change(saved, error, "invalid_name")


def _in_use(saved: SavedSearches, name: str) -> Change:
    return Change(saved, msg("discover.saved.name_in_use", name=name), "name_in_use")


def _full(saved: SavedSearches) -> Change:
    error = msg("discover.saved.can_keep_at_most_saved_searches", limit=SEARCHES_MAX)
    return Change(saved, error, "list_full")


def not_found(saved: SavedSearches) -> Change:
    return Change(saved, msg("discover.saved.this_saved_search_no_longer"), "not_found")


def _invalid_entry(saved: SavedSearches) -> Change:
    return Change(saved, msg("discover.saved.search_cannot_saved"), "invalid_entry")


def save(
    saved: SavedSearches, name: object, search: object, filters: object, mode: object
) -> Change:
    """Store a search.

    `create` refuses a used name. `replace` takes over the place and the
    default of the search with that name, or adds a new one when it is gone.
    `update` changes only what an existing search holds.
    """
    if mode not in ("create", "replace", "update") or not isinstance(search, str):
        return _invalid_entry(saved)
    if not _name(name):
        return _invalid_name(saved)
    entry = _entry({"name": name, "search": search, "filters": filters})
    if entry is None:
        return _invalid_entry(saved)
    index = _find(saved, name)
    searches = [*saved["searches"]]
    if index < 0:
        if mode == "update":
            return not_found(saved)
        if len(searches) >= SEARCHES_MAX:
            return _full(saved)
        return Change({**saved, "searches": [*searches, entry]})
    old = searches[index]["name"]
    if mode == "create":
        return _in_use(saved, old)
    if mode == "update":
        entry["name"] = old
    searches[index] = entry
    default = entry["name"] if saved["default"] == old else saved["default"]
    return Change({"searches": searches, "default": default})


def rename(saved: SavedSearches, name: object, new_name: object) -> Change:
    """Another name; the place and the default stay."""
    index = _find(saved, name)
    if index < 0:
        return not_found(saved)
    wanted = _name(new_name)
    if not wanted:
        return _invalid_name(saved)
    if _find(saved, wanted) not in (-1, index):
        return _in_use(saved, _named(saved, wanted))
    searches = [*saved["searches"]]
    old = searches[index]
    searches[index] = {**old, "name": wanted}
    default = wanted if saved["default"] == old["name"] else saved["default"]
    return Change({"searches": searches, "default": default})


def remove(saved: SavedSearches, name: object) -> Removal:
    """Without one search; `removed` is None when it is not there."""
    index = _find(saved, name)
    if index < 0:
        return Removal(saved, None, -1, False)
    entry = saved["searches"][index]
    was_default = saved["default"] == entry["name"]
    searches = [item for item in saved["searches"] if item is not entry]
    default = "" if was_default else saved["default"]
    return Removal(
        {"searches": searches, "default": default}, entry, index, was_default
    )


def restore(
    saved: SavedSearches, entry: object, index: object, was_default: object
) -> Change:
    """Undo of `remove`: back at its place, and as the default when none is set."""
    usable = _entry(entry)
    if usable is None:
        return _invalid_entry(saved)
    if _find(saved, usable["name"]) >= 0:
        return _in_use(saved, _named(saved, usable["name"]))
    searches = [*saved["searches"]]
    if len(searches) >= SEARCHES_MAX:
        return _full(saved)
    place = (
        index
        if isinstance(index, int)
        and not isinstance(index, bool)
        and 0 <= index <= len(searches)
        else len(searches)
    )
    searches.insert(place, usable)
    default = saved["default"] or (usable["name"] if was_default is True else "")
    return Change({"searches": searches, "default": default})


def set_default(saved: SavedSearches, name: object) -> Change:
    """Another default; a blank name leaves none."""
    if isinstance(name, str) and not name.strip():
        return Change({**saved, "default": ""})
    found = _named(saved, name)
    return Change({**saved, "default": found}) if found else not_found(saved)


def merge(local: SavedSearches, incoming: SavedSearches) -> SavedSearches:
    """Both lists together. Local searches and a local default stay as they are;
    the file's searches with unused names go last, up to the limit."""
    return normalize(
        {
            "searches": [*local["searches"], *incoming["searches"]],
            "default": local["default"] or incoming["default"],
        }
    )

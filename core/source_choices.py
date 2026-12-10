# SPDX-License-Identifier: GPL-3.0-or-later
"""The user's source choices: sites turned off in Settings and per game.

This module imports no other wLib module, so `core.database` and
`core.sources.identity` can both use it without an import cycle.
`core.database` registers how to read the `sources_off` setting when it is
imported.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from typing import cast

# Built-in provider ids in provider order (`core.sources.base` re-exports it).
BUILTIN_PROVIDER_ORDER: tuple[str, ...] = (
    "f95",
    "lc",
    "dlsite",
    "vndb",
    "ryuugames",
    "steam",
    "itch",
    "animesharing",
)

# General setting: a JSON list of the provider ids the user turned off in
# Settings (exported and synced; wLib 1.1.0 ignores it), design D11.
SOURCES_OFF_SETTING = "sources_off"

_lock = threading.Lock()
# Reads the stored setting and names the database it came from.
_reader: tuple[Callable[[], object], Callable[[], str]] | None = None
_cache: tuple[str, frozenset[str]] | None = None


def normalize_ignored_sources(value: object) -> list[str]:
    """Deduplicated list of 'site:id' keys: ignored catalog-group sources and
    own links turned off for the game."""
    if isinstance(value, str):
        try:
            value = cast(object, json.loads(value))
        except (ValueError, TypeError):
            return []
    if not isinstance(value, list):
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in cast(list[object], value):
        if not isinstance(item, str):
            continue
        site, sep, external_id = item.partition(":")
        site = site.strip().lower()
        external_id = external_id.strip()
        if not sep or not site or not external_id:
            continue
        key = f"{site}:{external_id}"
        if key not in seen:
            seen.add(key)
            cleaned.append(key)
    return cleaned


def normalize_sources_off(value: object) -> list[str]:
    """The known provider ids of a `sources_off` value, in provider order."""
    if isinstance(value, str):
        try:
            value = cast(object, json.loads(value)) if value.strip() else []
        except ValueError:
            return []
    if not isinstance(value, list):
        return []
    sites = {
        item.strip().lower()
        for item in cast(list[object], value)
        if isinstance(item, str)
    }
    return [site for site in BUILTIN_PROVIDER_ORDER if site in sites]


def register_reader(read: Callable[[], object], location: Callable[[], str]) -> None:
    """Set how `sites_off()` reads the setting (called by `core.database`)."""
    global _reader, _cache
    with _lock:
        _reader = (read, location)
        _cache = None


def sites_off() -> frozenset[str]:
    """The provider ids turned off in Settings, cached per database file."""
    global _cache
    with _lock:
        reader = _reader
        cached = _cache
    if reader is None:
        return frozenset()
    read, location = reader
    where = location()
    if cached is not None and cached[0] == where:
        return cached[1]
    try:
        value = frozenset(normalize_sources_off(read()))
    except Exception:
        # An unreadable setting turns no site off.
        value = frozenset[str]()
    with _lock:
        _cache = (where, value)
    return value


def forget_sites_off() -> None:
    """Read the setting again on next use (call after writing it)."""
    global _cache
    with _lock:
        _cache = None

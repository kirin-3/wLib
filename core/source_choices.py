# SPDX-License-Identifier: GPL-3.0-or-later
"""The user's source choices and device network policy.

This module imports no other wLib module, so `core.database` and
`core.sources.identity` can both use it without an import cycle.
`core.database` registers how to read the policy settings when it is
imported.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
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

# Device-local network and provider override settings (never exported or synced).
SOURCES_OVERRIDE_ENABLED_SETTING = "sources_override_enabled"
SOURCES_OFF_OVERRIDE_SETTING = "sources_off_override"
LOCAL_ONLY_SETTING = "local_only"

DEVICE_POLICY_SETTINGS: tuple[str, ...] = (
    SOURCES_OVERRIDE_ENABLED_SETTING,
    SOURCES_OFF_OVERRIDE_SETTING,
    LOCAL_ONLY_SETTING,
)
ALL_POLICY_SETTINGS: tuple[str, ...] = (SOURCES_OFF_SETTING, *DEVICE_POLICY_SETTINGS)


@dataclass(frozen=True)
class NetworkPolicy:
    """Resolved provider and automatic game-network policy for this device."""

    shared_sources_off: frozenset[str] = frozenset()
    override_enabled: bool = False
    override_sources_off: frozenset[str] = frozenset()
    local_only: bool = False
    # First-run setup has not released automatic game traffic yet (process
    # state, never stored). Blocks automatic requests like `local_only` does,
    # without changing what Settings shows.
    setup_hold: bool = False

    @property
    def effective_sources_off(self) -> frozenset[str]:
        return (
            self.override_sources_off
            if self.override_enabled
            else self.shared_sources_off
        )

    @property
    def effective_sources_off_list(self) -> list[str]:
        off = self.effective_sources_off
        return [site for site in BUILTIN_PROVIDER_ORDER if site in off]

    @property
    def effective_enabled_sources(self) -> tuple[str, ...]:
        off = self.effective_sources_off
        return tuple(site for site in BUILTIN_PROVIDER_ORDER if site not in off)

    @property
    def automatic_game_network_allowed(self) -> bool:
        return not self.local_only and not self.setup_hold

    def site_enabled(self, site: str) -> bool:
        normalized = site.strip().lower()
        return bool(normalized) and normalized not in self.effective_sources_off

    def automatic_site_allowed(self, site: str) -> bool:
        return self.automatic_game_network_allowed and self.site_enabled(site)


_DEFAULT_POLICY = NetworkPolicy()

_lock = threading.Lock()
# Reads all policy settings and names the database they came from.
_policy_reader: tuple[Callable[[], Mapping[str, object]], Callable[[], str]] | None = (
    None
)
_cache: tuple[str, NetworkPolicy] | None = None
_generation: int = 0
_setup_hold = False


def normalize_bool_setting(value: object) -> bool:
    """Parse a stored boolean setting ('true'/'1'/'yes' -> True; blank/other -> False)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes")
    return False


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


# Game column: the listing the user chose as the default of a provider, a JSON
# object `{"<provider>": "<listing id>"}`. Portable (backup and sync). Blank
# means never chosen; `{}` is an explicit clear, so an older file that lacks
# the key never clears a choice. F95 and LC are never stored: their default is
# always the thread in `f95_url` and `lc_url` (a new thread needs replacement).
SOURCE_LISTINGS_COLUMN = "source_listings"
FORUM_PROVIDERS: frozenset[str] = frozenset({"f95", "lc"})
_LISTING_ID_MAX = 200


def normalize_listing_id(site: str, value: object) -> str:
    """A listing ID in the form its provider stores ("" when unusable)."""
    if not isinstance(value, str | int) or isinstance(value, bool):
        return ""
    text = str(value).strip()
    if not text or len(text) > _LISTING_ID_MAX or not text.isprintable():
        return ""
    if site == "dlsite":
        return text.upper()
    if site in ("vndb", "itch"):
        return text.lower()
    return text


def normalize_source_listings(value: object) -> dict[str, str]:
    """`{provider: listing id}` of a `source_listings` value, in provider order.

    Unknown providers, F95, LC and unusable IDs are dropped; blank or
    unreadable values give `{}`.
    """
    if isinstance(value, str):
        if not value.strip():
            return {}
        try:
            value = cast(object, json.loads(value))
        except (ValueError, TypeError):
            return {}
    if not isinstance(value, Mapping):
        return {}
    raw = cast(Mapping[object, object], value)
    cleaned: dict[str, str] = {}
    for site in BUILTIN_PROVIDER_ORDER:
        if site in FORUM_PROVIDERS or site not in raw:
            continue
        listing_id = normalize_listing_id(site, raw[site])
        if listing_id:
            cleaned[site] = listing_id
    return cleaned


def source_listings_chosen(value: object) -> bool:
    """Whether a stored `source_listings` value was ever written (`{}` included)."""
    if isinstance(value, str):
        return bool(value.strip())
    return isinstance(value, Mapping)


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


def build_policy(values: Mapping[str, object]) -> NetworkPolicy:
    """Construct a normalized `NetworkPolicy` from raw stored setting values."""
    shared = frozenset(normalize_sources_off(values.get(SOURCES_OFF_SETTING)))
    override_enabled = normalize_bool_setting(
        values.get(SOURCES_OVERRIDE_ENABLED_SETTING)
    )
    override_off = frozenset(
        normalize_sources_off(values.get(SOURCES_OFF_OVERRIDE_SETTING))
    )
    local_only_flag = normalize_bool_setting(values.get(LOCAL_ONLY_SETTING))
    return NetworkPolicy(
        shared_sources_off=shared,
        override_enabled=override_enabled,
        override_sources_off=override_off,
        local_only=local_only_flag,
    )


def register_policy_reader(
    read: Callable[[], Mapping[str, object]], location: Callable[[], str]
) -> None:
    """Set how policy functions read the settings (called by `core.database`)."""
    global _policy_reader, _cache, _generation
    with _lock:
        _policy_reader = (read, location)
        _cache = None
        _generation += 1


def register_reader(read: Callable[[], object], location: Callable[[], str]) -> None:
    """Backwards-compatible single-key reader for `sources_off`."""
    register_policy_reader(lambda: {SOURCES_OFF_SETTING: read()}, location)


def set_setup_hold(held: bool) -> None:
    """Hold or release automatic game traffic for first-run setup."""
    global _setup_hold, _generation
    with _lock:
        if _setup_hold != held:
            _setup_hold = held
            _generation += 1


def setup_hold_active() -> bool:
    """True while first-run setup holds automatic game traffic."""
    with _lock:
        return _setup_hold


def current_policy() -> NetworkPolicy:
    """The effective provider and network policy for this device, cached per database."""
    policy = _stored_policy()
    if setup_hold_active():
        return replace(policy, setup_hold=True)
    return policy


def _stored_policy() -> NetworkPolicy:
    global _cache
    while True:
        with _lock:
            reader = _policy_reader
            cached = _cache
            generation = _generation
        if reader is None:
            return _DEFAULT_POLICY
        read, location = reader
        where = location()
        if cached is not None and cached[0] == where:
            return cached[1]
        try:
            policy = build_policy(read())
        except Exception:
            # A transient database error must not enable network traffic or
            # cache a fallback over this device's saved choices.
            return NetworkPolicy(local_only=True)
        with _lock:
            # A save may have invalidated this read while SQLite was busy.
            if generation != _generation:
                continue
            _cache = (where, policy)
            return policy


def load_policy() -> NetworkPolicy:
    """Force a fresh read of the device's policy before services start."""
    forget_policy()
    return current_policy()


def forget_policy() -> None:
    """Read policy settings again on next use (call after writing any policy setting)."""
    global _cache, _generation
    with _lock:
        _cache = None
        _generation += 1


def forget_sites_off() -> None:
    """Alias of `forget_policy()` kept for existing callers."""
    forget_policy()


def policy_generation() -> int:
    """Monotonic counter bumped whenever policy settings change or are reloaded."""
    with _lock:
        return _generation


def sites_off() -> frozenset[str]:
    """The effective provider ids turned off on this device, cached per database file."""
    return current_policy().effective_sources_off


def enabled_sites() -> tuple[str, ...]:
    """The effective enabled provider ids on this device, in provider order."""
    return current_policy().effective_enabled_sources


def local_only() -> bool:
    """Effective restriction for workers, including the temporary setup hold."""
    return not automatic_network_allowed()


def automatic_network_allowed() -> bool:
    """True when automatic game-related network activity is permitted."""
    return current_policy().automatic_game_network_allowed


def site_enabled(site: str) -> bool:
    """True when `site` is effectively enabled on this device."""
    return current_policy().site_enabled(site)


def automatic_site_allowed(site: str) -> bool:
    """True when `site` is effectively enabled and Local only is off."""
    return current_policy().automatic_site_allowed(site)

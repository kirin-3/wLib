# SPDX-License-Identifier: GPL-3.0-or-later
"""Game ownership and installation predicates.

Ownership records the user's classification independently of whether the game
is installed on this device:
- ``owned``: the user owns or has the game.
- ``wishlist``: the user wants the game.
- ``unknown``: the user has not classified ownership.
- ``""`` (stored only): unset legacy sentinel from before ownership existed.

An unset legacy row resolves to ``owned`` when ``exe_path`` is nonblank and
``wishlist`` otherwise.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

Ownership = Literal["owned", "wishlist", "unknown"]
StoredOwnership = Literal["", "owned", "wishlist", "unknown"]

OWNERSHIP_OWNED: Literal["owned"] = "owned"
OWNERSHIP_WISHLIST: Literal["wishlist"] = "wishlist"
OWNERSHIP_UNKNOWN: Literal["unknown"] = "unknown"
OWNERSHIP_UNSET: Literal[""] = ""

CANONICAL_OWNERSHIP_VALUES: tuple[Ownership, ...] = (
    OWNERSHIP_OWNED,
    OWNERSHIP_WISHLIST,
    OWNERSHIP_UNKNOWN,
)


def parse_ownership(value: object) -> StoredOwnership:
    """Return a canonical ownership value, or ``''`` for unset/invalid inputs."""
    if not isinstance(value, str):
        return ""
    cleaned = value.strip().lower()
    if cleaned == "owned":
        return "owned"
    if cleaned == "wishlist":
        return "wishlist"
    if cleaned == "unknown":
        return "unknown"
    return ""


def is_installed_path(exe_path: object) -> bool:
    """True when ``exe_path`` is a nonblank string."""
    return isinstance(exe_path, str) and bool(exe_path.strip())


def is_game_installed(game: Mapping[str, object]) -> bool:
    """True when the game has a configured (nonblank) default executable."""
    return is_installed_path(game.get("exe_path"))


def resolve_ownership(ownership: object, exe_path: object) -> Ownership:
    """Resolve explicit ownership or fall back to legacy path inference."""
    parsed = parse_ownership(ownership)
    if parsed:
        return parsed
    return OWNERSHIP_OWNED if is_installed_path(exe_path) else OWNERSHIP_WISHLIST


def game_ownership(game: Mapping[str, object]) -> Ownership:
    """Effective ownership of a game row or decoded record."""
    return resolve_ownership(game.get("ownership"), game.get("exe_path"))


def is_game_wishlisted(game: Mapping[str, object]) -> bool:
    """True when the game's effective ownership is Wishlist."""
    return game_ownership(game) == OWNERSHIP_WISHLIST


def is_game_owned(game: Mapping[str, object]) -> bool:
    """True when the game's effective ownership is Owned."""
    return game_ownership(game) == OWNERSHIP_OWNED


def is_game_ownership_unknown(game: Mapping[str, object]) -> bool:
    """True when the game's effective ownership is Unknown."""
    return game_ownership(game) == OWNERSHIP_UNKNOWN

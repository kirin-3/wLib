# SPDX-License-Identifier: GPL-3.0-or-later
"""A game's own Wine prefix inside the folder that an update or uninstall removes.

The prefix often holds the only copy of the saves, and the game goes on using
it after an update and after one of its versions was removed.
"""

from __future__ import annotations

import errno
import logging
import os
import sqlite3
from collections.abc import Mapping, Sequence

_log = logging.getLogger(__name__)

PREFIX_IN_FOLDER = "The folder contains the Wine prefix that this game uses."


def _absolute(path: object) -> str:
    text = str(path or "").strip()
    return os.path.abspath(os.path.expanduser(text)) if text else ""


def _rel_inside(path: str, folder: str) -> str | None:
    if path == folder:
        return ""
    if path.startswith(folder.rstrip(os.sep) + os.sep):
        return os.path.relpath(path, folder)
    return None


def prefix_relpath(prefix: str, folder: str) -> str | None:
    """Where `prefix` is inside `folder` ("" when equal), or None when outside.

    A link in the folder counts as inside: it goes away with the folder.
    """
    folder_real = os.path.realpath(folder)
    parent, name = os.path.split(prefix.rstrip(os.sep))
    link = os.path.join(os.path.realpath(parent), name)
    rel = _rel_inside(link, folder_real)
    return rel or _rel_inside(os.path.realpath(prefix), folder_real)


def own_wine_prefixes(game: Mapping[str, object]) -> list[str]:
    """The Wine prefixes on disk that a game's own settings name.

    That is the custom prefix, and a WINEPREFIX= in the launch arguments.
    """
    from core.launcher import launch_env_overrides

    named = launch_env_overrides(game.get("command_line_args"), game.get("launch_mode"))
    paths = [_absolute(game.get("custom_prefix")), _absolute(named.get("WINEPREFIX"))]
    return [path for path in dict.fromkeys(paths) if path and os.path.isdir(path)]


def holds_prefix(folder: str, prefixes: Sequence[str]) -> bool:
    return any(prefix_relpath(prefix, folder) is not None for prefix in prefixes)


class InstallPrefixes:
    """The game's own Wine prefixes during one update."""

    def __init__(self, game: Mapping[str, object]) -> None:
        self.paths: list[str] = own_wine_prefixes(game)
        self._custom: str = _absolute(game.get("custom_prefix"))
        self._places: dict[str, str] = {}

    def saves_to_carry(self, saves_folder: str, install_folder: str) -> str:
        """`saves_folder`, or "" when it is in a prefix inside the install folder.

        The game goes on using that prefix, so those saves stay where they are.
        """
        saves = os.path.realpath(saves_folder) if saves_folder else ""
        in_prefix = any(
            prefix_relpath(prefix, install_folder)
            and _rel_inside(saves, os.path.realpath(prefix)) is not None
            for prefix in self.paths
        )
        return "" if in_prefix else saves_folder

    def note_places(self, folder: str) -> None:
        """Call this before an in-place update renames `folder` aside."""
        for prefix in self.paths:
            rel = prefix_relpath(prefix, folder)
            if rel is not None:
                self._places[prefix] = rel

    def move_back(self, backup: str, folder: str, game_id: object) -> str:
        """Move the prefixes from the renamed old folder to the paths they had.

        Returns why the renamed folder must stay, or "". A second call does
        nothing.
        """
        problem = ""
        while self._places:
            prefix, rel = self._places.popitem()
            kept_at = os.path.join(backup, rel) if rel else backup
            place = os.path.join(folder, rel)
            try:
                if os.path.lexists(place):
                    raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST))
                os.makedirs(os.path.dirname(place), exist_ok=True)
                os.rename(kept_at, place)
                continue
            except OSError as exc:
                _log.error("Could not move the Wine prefix to the new version: %s", exc)
            problem = (
                f"The game's Wine prefix could not be moved, so it stays at {kept_at}."
            )
            if prefix == self._custom:
                self._save_custom_prefix(game_id, kept_at)
        return problem

    def _save_custom_prefix(self, game_id: object, path: str) -> None:
        from core.database import update_game

        try:
            _ = update_game(int(str(game_id)), {"custom_prefix": path})
        except (OSError, ValueError, sqlite3.Error) as exc:
            _log.error("Could not save the new place of the Wine prefix: %s", exc)

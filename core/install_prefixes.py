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

from core.messages import msg

_log = logging.getLogger(__name__)

PREFIX_IN_FOLDER = msg("settings.message.folder_contains_wine_prefix_game_uses")


def _absolute(path: object) -> str:
    text = str(path or "").strip()
    return os.path.abspath(os.path.expanduser(text)) if text else ""


def _rel_inside(path: str, folder: str) -> str | None:
    if path == folder:
        return ""
    if path.startswith(folder.rstrip(os.sep) + os.sep):
        return os.path.relpath(path, folder)
    return None


def _rel_below(rel: str, outer: str) -> bool:
    """Whether the relative path `rel` is `outer` or inside it ("" is the folder)."""
    return not outer or rel == outer or rel.startswith(outer + os.sep)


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
        # The game's saves folder, when it is in one of the prefixes.
        self._saves: str = ""
        # Paths below the folder that an in-place update renames: what to move
        # back, and where the settings that can point into it do so.
        self._moves: list[str] = []
        self._settings: dict[str, str] = {}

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
        if not in_prefix:
            return saves_folder
        self._saves = saves_folder
        return ""

    def note_places(self, folder: str) -> None:
        """Call this before an in-place update renames `folder` aside."""
        places = {prefix: prefix_relpath(prefix, folder) for prefix in self.paths}
        # Two settings can name one prefix, or a prefix in another one. Only
        # the outer folder is moved, and it takes the rest along.
        self._moves = []
        for rel in sorted({rel for rel in places.values() if rel is not None}, key=len):
            if not any(_rel_below(rel, outer) for outer in self._moves):
                self._moves.append(rel)
        saves = _rel_inside(self._saves, os.path.abspath(folder))
        if saves is None:
            saves = _rel_inside(
                os.path.realpath(self._saves) if self._saves else "",
                os.path.realpath(folder),
            )
        settings = {
            "custom_prefix": places.get(self._custom),
            "save_path_override": saves,
        }
        self._settings = {key: rel for key, rel in settings.items() if rel is not None}

    def move_back(self, backup: str, folder: str, game_id: object) -> str:
        """Move the prefixes from the renamed old folder to the paths they had.

        Returns why the renamed folder must stay, or "". A second call does
        nothing.
        """
        problem = ""
        while self._moves:
            rel = self._moves.pop()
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
            problem = msg(
                "settings.message.games_wine_prefix_could_not_moved", folder=kept_at
            )
            self._point_settings_at(backup, rel, game_id)
        return problem

    def _point_settings_at(self, backup: str, moved: str, game_id: object) -> None:
        """Save the new places of the settings in `moved`, which stays in `backup`."""
        from core.database import update_game

        fields: dict[str, object] = {
            key: os.path.join(backup, rel) if rel else backup
            for key, rel in self._settings.items()
            if _rel_below(rel, moved)
        }
        if not fields:
            return
        try:
            _ = update_game(int(str(game_id)), fields)
        except (OSError, ValueError, sqlite3.Error) as exc:
            _log.error("Could not save the new place of the Wine prefix: %s", exc)

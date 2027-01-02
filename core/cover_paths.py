# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes own covers from paths that users typed as the cover link of a game.

Such a path only means something on this computer, and wLib cannot show it. This
runs while "Sync your own covers" is on."""

from __future__ import annotations

import hashlib
import io
import os
import re
import sqlite3
import threading
from collections.abc import Callable
from urllib.parse import unquote

from core import database, game_covers
from core.messages import msg
from core.own_covers import CoverPicture

_WINDOWS_PATH_RE = re.compile(r"[A-Za-z]:[\\/]|\\\\[^\\/]|//[^\\/]")
_FILE_ADDRESS_RE = re.compile(r"file://([^/\\]*)([/\\].*)\Z", re.IGNORECASE | re.DOTALL)


def full_path(value: str, *, windows: bool = os.name == "nt") -> str | None:
    """`value` as a full path, or None for other text (see coverLink.ts)."""
    text = value.strip()
    if text.lower().startswith("file:"):
        match = _FILE_ADDRESS_RE.match(text)
        if match is None:
            return None
        host, path = match[1], unquote(match[2])
        local = host.lower() in ("", "localhost")
        if not windows:
            return path if local else None
        path = path.replace("/", "\\")
        # file:///Z:/covers/a.png is a drive, file://NAS/covers/a.png a network path.
        text = re.sub(r"^\\(?=[A-Za-z]:)", "", path) if local else f"\\\\{host}{path}"
    if text.startswith(("/", "~/")) or _WINDOWS_PATH_RE.match(text):
        # A path of the other system is a full path too: its file is not here.
        return os.path.expanduser(text)
    return None


class CoverPaths:
    """Runs in a thread of its own: a network drive that is gone can block a read
    for minutes, and neither the library nor the other covers wait for it."""

    def __init__(
        self, allowed: Callable[[], bool], on_covers: Callable[[], None]
    ) -> None:
        self._allowed: Callable[[], bool] = allowed
        self._on_covers: Callable[[], None] = on_covers
        self._lock: threading.Lock = threading.Lock()
        self._thread: threading.Thread | None = None
        # Why the path of a game could not be used at the last try.
        self._reasons: dict[int, tuple[str, str]] = {}

    def run(self, wait: float) -> None:
        """Try every stored path, and wait at most `wait` seconds for it."""
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                if not database.get_cover_paths():
                    return
                self._thread = threading.Thread(target=self._convert_all, daemon=True)
                self._thread.start()
            thread = self._thread
        thread.join(wait)

    def left(self) -> list[dict[str, object]]:
        """The games whose path is still there; `reason` is "" before the first try."""
        rows: list[dict[str, object]] = []
        for link in database.get_cover_paths():
            path, reason = self._reasons.get(link.game_id, ("", ""))
            rows.append(
                {
                    "game_id": link.game_id,
                    "title": link.title,
                    "path": link.path,
                    "reason": reason if path == link.path else "",
                }
            )
        return rows

    def amount(self, wait: float) -> tuple[int, int, int]:
        """Covers that turning the switch on would share: how many, their size, and
        how many of them are still a path. A path whose file does not answer in
        `wait` seconds counts without a size."""
        size = covers = 0
        for state in database.get_cover_states():
            found = game_covers.cover_file(state.file)
            if found is not None:
                covers += 1
                size += found[1].st_size
        paths = [
            path
            for link in database.get_cover_paths()
            if not link.has_cover and (path := full_path(link.path)) is not None
        ]
        sizes: list[int] = []

        def measure() -> None:
            for path in paths:
                try:
                    sizes.append(os.stat(path).st_size)
                except (OSError, ValueError):
                    continue

        if paths:
            thread = threading.Thread(target=measure, daemon=True)
            thread.start()
            thread.join(wait)
        return covers + len(paths), size + sum(sizes), len(paths)

    def _convert_all(self) -> None:
        from core.sources.service import resolve_games

        done: list[int] = []
        try:
            for link in database.get_cover_paths():
                if not self._allowed():
                    break
                reason = self._convert(link)
                if reason:
                    self._reasons[link.game_id] = link.path, reason
                else:
                    _ = self._reasons.pop(link.game_id, None)
                    done.append(link.game_id)
            if done:
                # A locked field stays empty; the others get the link of a source.
                _ = resolve_games(done, background=True)
        except sqlite3.Error as exc:
            print(f"[wLib] Failed to make own covers from paths: {exc}")
        if done:
            self._on_covers()

    def _convert(self, link: database.CoverPathLink) -> str:
        """Why the path cannot be used, or "" when it is done."""
        if link.has_cover:
            _ = database.take_cover_path(link.game_id, link.path, None, None)
            return ""
        path = full_path(link.path)
        if path is None:
            return msg("game.message.cover_link_not_valid")
        try:
            data, stamp = game_covers.read_cover_preview(path)
            _ = game_covers.validate_image_bytes(data)
        except (OSError, ValueError) as exc:
            return game_covers.cover_file_problem(exc)
        try:
            with io.BytesIO(data) as source:
                name = game_covers.store_image(source, game_covers.covers_dir())
        except OSError as exc:
            return msg("sync.message.cover_could_not_saved", reason=exc)
        used = False
        try:
            # Two computers that read the same file get the same picture and time.
            os.utime(game_covers.covers_dir() / name, ns=(stamp, stamp))
            picture = CoverPicture(
                hashlib.sha256(data).hexdigest(), name.rpartition(".")[2], len(data)
            )
            _, used = database.take_cover_path(link.game_id, link.path, name, picture)
        finally:
            if not used:
                game_covers.drop_cover_file(name)
        return ""

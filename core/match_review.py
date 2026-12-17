# SPDX-License-Identifier: GPL-3.0-or-later
"""Background review of catalog matches for unlinked library games.

After a usable Discover index is installed, one daemon pass matches every
unlinked game that is not marked local only. The pass is read-only: it reads
`discover-index.db`, `catalog.db` and the library, and never writes links or
metadata or sends a request. Its suggestions stay in memory on this device
until the user approves, rejects or defers them.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from core import database, game_match, match_selection

BATCH_SIZE = 200
_JOIN_SECONDS = 2.0


def rejected_keys(game: Mapping[str, object]) -> frozenset[str]:
    """The game's rejected `kind:id` keys, casefolded."""
    return frozenset(
        key.casefold()
        for key in database.normalize_match_rejections(
            game.get(database.MATCH_REJECTIONS_COLUMN)
        )
    )


def is_excluded(game: Mapping[str, object]) -> bool:
    value = game.get(database.MATCH_EXCLUDED_COLUMN)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def is_unlinked(game: Mapping[str, object]) -> bool:
    """True when the game has no thread and no store link at all."""
    if str(game.get("f95_url") or "").strip() or str(game.get("lc_url") or "").strip():
        return False
    links = game.get("links")
    return not (isinstance(links, list) and links)


def review_eligible(game: Mapping[str, object]) -> bool:
    return is_unlinked(game) and not is_excluded(game)


def game_revision(game: Mapping[str, object]) -> str:
    """A hash of every game value a suggestion depends on."""
    link_keys: list[str] = []
    links = game.get("links")
    if isinstance(links, list):
        for link in cast(list[object], links):
            if isinstance(link, Mapping):
                entry = cast(Mapping[str, object], link)
                link_keys.append(f"{entry.get('source') or ''}:{entry.get('id') or ''}")
    payload = [
        str(game.get("title") or ""),
        str(game.get("exe_path") or ""),
        str(game.get("f95_url") or ""),
        str(game.get("lc_url") or ""),
        sorted(link_keys),
        is_excluded(game),
        sorted(rejected_keys(game)),
    ]
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


@dataclass(frozen=True)
class ReviewRow:
    game_id: int
    revision: str
    title: str
    folder: str
    result: dict[str, object]

    def preview_revision(self, generation: str) -> str:
        """Bind a dialog choice to both its game and the index it showed."""
        return hashlib.sha256(f"{generation}|{self.revision}".encode()).hexdigest()[:24]

    def payload(self, generation: str) -> dict[str, object]:
        return {
            "game_id": self.game_id,
            "revision": self.preview_revision(generation),
            "title": self.title,
            "folder": self.folder,
            "result": self.result,
        }


def match_game(
    conn: sqlite3.Connection,
    index_path: str | Path,
    cache: game_match.ExactNameCache,
    game: Mapping[str, object],
) -> dict[str, object]:
    """The Add-mode match payload of one unlinked game, rejected groups left out."""
    gid = int(str(game.get("id")))
    title = str(game.get("title") or "")
    exe_path = str(game.get("exe_path") or "")
    folder = game_match.folder_name_for_exe(exe_path)
    decision, version = game_match.match_against_conn(
        conn, index_path, cache, name=title, folder=folder, path=exe_path
    )
    return match_selection.build_match_result(
        conn,
        decision,
        version,
        exclude_id=gid,
        folder=folder,
        mode="add",
        rejected=rejected_keys(game),
    )


def review_row(
    conn: sqlite3.Connection,
    index_path: str | Path,
    cache: game_match.ExactNameCache,
    game: Mapping[str, object],
) -> ReviewRow | None:
    """A suggestion for one game, or None when it has nothing to approve.

    A row needs at least one candidate that no other library game owns.
    """
    if not review_eligible(game):
        return None
    result = match_game(conn, index_path, cache, game)
    raw = result.get("candidates")
    candidates = cast(list[object], raw) if isinstance(raw, list) else []
    usable: list[object] = [
        c
        for c in candidates
        if isinstance(c, Mapping) and not cast(Mapping[str, object], c).get("conflict")
    ]
    if not usable:
        return None
    return ReviewRow(
        game_id=int(str(game.get("id"))),
        revision=game_revision(game),
        title=str(game.get("title") or ""),
        folder=str(result.get("folder") or ""),
        result=result,
    )


@dataclass(frozen=True)
class ScanItem:
    game_id: int
    revision: str
    row: ReviewRow | None
    unchanged: bool = False


def scan_library(
    index_path: str | Path,
    cache: game_match.ExactNameCache,
    cancel: threading.Event,
    checked: Mapping[int, str],
    *,
    batch_size: int = BATCH_SIZE,
) -> Iterator[ScanItem]:
    """Match the library in batches of game IDs; stops soon after `cancel`.

    A game whose revision is in `checked` is reported unchanged, not matched.
    """
    ids = sorted(database.get_all_game_ids())
    with closing(game_match.open_index(index_path)) as conn:
        for offset in range(0, len(ids), batch_size):
            if cancel.is_set():
                return
            for game in database.get_games_by_ids(ids[offset : offset + batch_size]):
                if cancel.is_set():
                    return
                gid = int(str(game.get("id")))
                revision = game_revision(game)
                if checked.get(gid) == revision:
                    yield ScanItem(gid, revision, None, unchanged=True)
                    continue
                yield ScanItem(gid, revision, review_row(conn, index_path, cache, game))
            # Let the UI thread run between batches.
            time.sleep(0)


ScanFn = Callable[[str, threading.Event, Mapping[int, str]], Iterator[ScanItem]]


class MatchReviewWorker:
    """One pass at a time over the library for one index generation.

    `request(generation)` coalesces: a request for the generation that is
    running or already done starts nothing unless `recheck` is set, and then
    only changed games are matched again. A new generation or `invalidate()`
    cancels the running pass and drops every suggestion.
    """

    def __init__(
        self,
        scan: ScanFn,
        *,
        on_change: Callable[[int], None] | None = None,
    ) -> None:
        self._scan: ScanFn = scan
        self._on_change: Callable[[int], None] | None = on_change
        self._lock: threading.Lock = threading.Lock()
        self._generation: str = ""
        self._done_generation: str = ""
        self._pending: str | None = None
        self._cancel: threading.Event | None = None
        self._thread: threading.Thread | None = None
        self._closed: bool = False
        self._rows: dict[int, ReviewRow] = {}
        self._checked: dict[int, str] = {}
        self._forgotten: set[int] = set()
        self.error: str = ""

    # --- control -----------------------------------------------------------

    def request(self, generation: str, *, recheck: bool = False) -> bool:
        """Schedule a pass; True when one was started or queued."""
        if not generation:
            self.invalidate()
            return False
        with self._lock:
            if self._closed:
                return False
            if generation != self._generation:
                self._reset_locked(generation)
            elif self._thread is not None:
                if self._pending is None and recheck:
                    self._pending = generation
                    return True
                return False
            elif self._done_generation == generation and not recheck:
                return False
            self._pending = generation
            if self._thread is not None:
                return True
            thread = threading.Thread(
                target=self._run, name="wlib-match-review", daemon=True
            )
            self._thread = thread
        # A start hook can run the target inline, so release the lock first.
        thread.start()
        return True

    def invalidate(self) -> None:
        """Cancel the pass and drop every suggestion (index removed or rebuilding)."""
        with self._lock:
            had_rows = bool(self._rows)
            self._reset_locked("")
        if had_rows:
            self._notify(0)

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
            self._pending = None
            if self._cancel is not None:
                self._cancel.set()
            thread = self._thread
        if (
            thread is not None
            and thread is not threading.current_thread()
            and thread.is_alive()
        ):
            thread.join(_JOIN_SECONDS)

    def _reset_locked(self, generation: str) -> None:
        self._generation = generation
        self._done_generation = ""
        self._pending = None
        self._rows.clear()
        self._checked.clear()
        if self._cancel is not None:
            self._cancel.set()

    # --- state -------------------------------------------------------------

    @property
    def running(self) -> bool:
        with self._lock:
            return self._thread is not None

    @property
    def generation(self) -> str:
        with self._lock:
            return self._generation

    def rows(self) -> list[ReviewRow]:
        with self._lock:
            return [self._rows[gid] for gid in sorted(self._rows)]

    def row(self, game_id: int) -> ReviewRow | None:
        with self._lock:
            return self._rows.get(game_id)

    def count(self) -> int:
        with self._lock:
            return len(self._rows)

    def replace_row(self, previous: ReviewRow, current: ReviewRow) -> bool:
        """Refresh a displayed row only while its original pass is current."""
        with self._lock:
            gid = previous.game_id
            if self._rows.get(gid) is not previous:
                return False
            if self._cancel is not None:
                self._forgotten.add(gid)
            self._rows[gid] = current
            self._checked[gid] = current.revision
            return True

    def forget(self, game_ids: Iterator[int] | list[int] | set[int]) -> None:
        """Drop the rows of these games; the next recheck matches them again."""
        changed = False
        with self._lock:
            for gid in game_ids:
                if self._cancel is not None:
                    self._forgotten.add(gid)
                changed = self._rows.pop(gid, None) is not None or changed
                _ = self._checked.pop(gid, None)
            count = len(self._rows)
        if changed:
            self._notify(count)

    # --- pass --------------------------------------------------------------

    def _run(self) -> None:
        while True:
            with self._lock:
                generation = self._pending
                self._pending = None
                if generation is None or self._closed or generation != self._generation:
                    self._thread = None
                    self._cancel = None
                    return
                cancel = threading.Event()
                self._cancel = cancel
                self._forgotten.clear()
                checked = dict(self._checked)
            completed = self._pass(generation, cancel, checked)
            if completed:
                with self._lock:
                    if self._generation == generation and not cancel.is_set():
                        self._done_generation = generation
                    count = len(self._rows)
                self._notify(count)

    def _pass(
        self, generation: str, cancel: threading.Event, checked: dict[int, str]
    ) -> bool:
        seen: set[int] = set()
        try:
            for item in self._scan(generation, cancel, checked):
                with self._lock:
                    if cancel.is_set() or self._generation != generation:
                        return False
                    seen.add(item.game_id)
                    if item.unchanged or item.game_id in self._forgotten:
                        continue
                    self._checked[item.game_id] = item.revision
                    if item.row is None:
                        _ = self._rows.pop(item.game_id, None)
                    else:
                        self._rows[item.game_id] = item.row
        except (sqlite3.Error, OSError) as exc:
            self.error = str(exc) or type(exc).__name__
            print(f"[wLib] Match review stopped: {self.error}")
            return False
        with self._lock:
            if cancel.is_set() or self._generation != generation:
                return False
            # Games deleted while the pass ran.
            for gid in [gid for gid in self._rows if gid not in seen]:
                del self._rows[gid]
            for gid in [gid for gid in self._checked if gid not in seen]:
                del self._checked[gid]
        self.error = ""
        return True

    def _notify(self, count: int) -> None:
        if self._on_change is None:
            return
        try:
            self._on_change(count)
        except Exception as exc:  # noqa: BLE001 - a UI hook must not stop the pass
            print(f"[wLib] Match review notice failed: {exc}")

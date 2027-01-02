# SPDX-License-Identifier: GPL-3.0-or-later
"""Moves the pictures of own covers between this computer and the sync location.

The library sync runs first and never waits for this. The sync file names a
picture that may not be there yet, so no step here depends on the order, and what
is left goes on after a later sync. See "Own covers" in docs/backend.md."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from core import database, game_covers, own_covers
from core.cover_paths import CoverPaths
from core.cover_store import CoverStore, StoredCover
from core.database import CoverState, RetiredCover
from core.sync_errors import STALE_TEMPORARY_SECONDS, SyncError
from core.messages import msg
from core.own_covers import OwnCover

# How long the first sync waits for the paths in cover links.
PATH_WAIT_SECONDS = 10.0
# A replaced picture stays in the location this long. Another computer may not
# have synced yet, and the user can choose the picture again.
KEEP_RETIRED = timedelta(days=30)
# A file with the wrong size may still be on its way, so only an old one is replaced.
REPAIR_AFTER_SECONDS = STALE_TEMPORARY_SECONDS
# Waits between passes while nothing changes, for example for a picture that
# never comes. The library looks at the location every 5 minutes.
STUCK_WAITS = (0.0, 600.0, 1200.0, 2400.0, 3600.0)
ERROR_WAIT_MAX = 1800.0
# A short pause that the service asked for passes inside the run.
RATE_LIMIT_PATIENCE_SECONDS = 90.0
RATE_LIMIT_TRIES = 5
# The page and Steam get received covers in groups.
NOTIFY_SECONDS = 20.0
# These stop the uploads only; downloads and deletions go on.
UPLOAD_ERRORS = frozenset(
    {"folder_full", "folder_not_writable", "dropbox_full", "gdrive_full"}
)
_log = logging.getLogger("wlib.cover_sync")


class Connection(NamedTuple):
    """What a pass works with. It ends as soon as one of these is different."""

    database: str
    place: tuple[str, ...]
    key: bytes | None


class _Stopped(Exception):
    """wLib closes, or the location, passphrase, pause or switch changed."""


@dataclass
class _Work:
    # By checksum: the picture, and the games that wait for it.
    downloads: dict[str, tuple[OwnCover, list[CoverState]]] = field(
        default_factory=dict[str, tuple[OwnCover, list[CoverState]]]
    )
    # By checksum: a cover file here that holds the picture.
    present: dict[str, CoverState] = field(default_factory=dict[str, CoverState])
    # By file name in the location.
    uploads: dict[str, tuple[OwnCover, CoverState]] = field(
        default_factory=dict[str, tuple[OwnCover, CoverState]]
    )
    deletions: dict[str, str] = field(default_factory=dict[str, str])
    # Rows that need no file any more.
    settled: list[RetiredCover] = field(default_factory=list[RetiredCover])
    # Only a new listing can tell what there is to do.
    needs_listing: bool = False

    def keys(self) -> frozenset[str]:
        return frozenset(
            [
                *(f"get:{sha256}" for sha256 in self.downloads),
                *(f"put:{name}" for name in self.uploads),
                *(f"delete:{name}" for name in self.deletions),
            ]
        )


def _old(since: str, now: datetime) -> bool:
    try:
        return now - datetime.fromisoformat(since) >= KEEP_RETIRED
    except (ValueError, TypeError):
        return False


class CoverSync:
    def __init__(
        self,
        connection: Callable[[], Connection | None],
        open_store: Callable[[], CoverStore],
        on_covers: Callable[[], None] | None,
        stop: threading.Event,
    ) -> None:
        # None while no picture may move.
        self._connection: Callable[[], Connection | None] = connection
        self._open_store: Callable[[], CoverStore] = open_store
        self._on_covers: Callable[[], None] = on_covers or (lambda: None)
        self._stop: threading.Event = stop
        self.paths: CoverPaths = CoverPaths(
            lambda: self._connection() is not None, self._on_covers
        )
        self._lock: threading.Lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._asked: bool = False
        self._asked_full: bool = False
        # Counts how often the switch turned on. Covers from before are compared
        # only after a full sync that began later: otherwise this library and the
        # file would both have changes, and the user would have to choose one.
        self.turn: int = 0
        self._ready: bool = False
        # The rest belongs to the worker and to one connection.
        self._of: Connection | None = None
        self._files: dict[str, StoredCover] | None = None
        # Files that did not hold their picture, until they change.
        self._bad: set[tuple[str, StoredCover]] = set()
        self._stuck: frozenset[str] = frozenset()
        self._stuck_passes: int = 0
        self._retry_at: float = 0.0
        self._blocked_until: float = 0.0
        self._failures: int = 0
        self._problem: str = ""
        self._problem_code: str = ""
        # Covers here changed since the page heard of it.
        self._news: bool = False
        self._notified_at: float = 0.0
        # Cover files that are gone or that wLib cannot read, by the last pass.
        self._no_picture: frozenset[str] = frozenset()

    # What the library sync calls.

    def turned_on(self) -> None:
        with self._lock:
            self.turn += 1
            self._ready = False

    def before_full_sync(self) -> None:
        """A path becomes an own cover before the first sync, when it can be read."""
        if not self._ready and self._connection() is not None:
            self.paths.run(PATH_WAIT_SECONDS)

    def after_sync(self, *, full: bool, turn: int) -> None:
        """The library is in sync: move what is missing, in the background."""
        with self._lock:
            if full and turn == self.turn:
                self._ready = True
            if not self._ready or self._stop.is_set():
                return
            if not database.own_covers_synced():
                return
            self._asked = True
            self._asked_full = self._asked_full or full
            if self._thread is not None:
                return
            self._thread = threading.Thread(target=self._work, daemon=True)
            self._thread.start()

    def try_again(self) -> None:
        """The user asked for a sync: do not wait any longer."""
        self._blocked_until = self._retry_at = 0.0
        self._stuck = frozenset()

    def wait(self, timeout: float | None = None) -> bool:
        """For tests: whether the worker is done."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return self._thread is None

    def _work(self) -> None:
        while True:
            with self._lock:
                if not self._asked:
                    self._thread = None
                    return
                full, self._asked, self._asked_full = self._asked_full, False, False
            try:
                self._run(full)
            except _Stopped:
                pass
            except Exception as exc:
                _log.exception("Moving own covers failed")
                self._block(
                    msg("sync.message.cover_could_not_saved", reason=exc)
                    if isinstance(exc, OSError)
                    else msg("sync.message.sync_could_not_completed"),
                    "cover_sync_failed",
                )

    # One pass.

    def _check(self) -> None:
        """Between two files: go on only while nothing about the connection changed."""
        if self._stop.is_set() or self._connection() != self._of:
            raise _Stopped

    def _run(self, full: bool) -> None:
        connection = self._connection()
        if connection is None:
            return
        if connection != self._of:
            self._of, self._files = connection, None
            self._bad.clear()
            self._stuck, self._stuck_passes = frozenset(), 0
            self._retry_at = self._blocked_until = 0.0
            self._failures, self._problem, self._problem_code = 0, "", ""
        if full:
            self.paths.run(PATH_WAIT_SECONDS)
        try:
            self._check_present()
            work = self._plan()
            for row in work.settled:
                database.drop_retired_cover(row)
            if self._due(work, full):
                self._transfer()
        finally:
            if self._news:
                self._notify()

    def _due(self, work: _Work, full: bool) -> bool:
        now = time.monotonic()
        if now < self._blocked_until:
            return False
        keys = work.keys()
        if work.needs_listing or keys - self._stuck:
            return True
        return full and bool(keys) and now >= self._retry_at

    def _check_present(self) -> None:
        """Compare the cover files here with the own covers.

        Gives a file without a checksum one, shares a cover that is newer than
        what the computers know, and removes one that another computer removed."""
        no_picture: set[str] = set()
        for state in database.get_cover_states():
            if not state.file:
                continue
            found = game_covers.cover_file(state.file)
            sha256 = state.sha256
            own = state.own
            if found and sha256 and own is not None and own.sha256 == sha256:
                continue
            self._check()
            if found is None:
                no_picture.add(state.file)
                if sha256:
                    # Deleted outside wLib: the game waits for its picture again.
                    database.set_cover_checksum(state.game_id, state.file, "")
                continue
            path, info = found
            if not sha256:
                picture = game_covers.read_picture(state.file)
                if picture is None:
                    no_picture.add(state.file)
                    continue
                sha256 = picture.sha256
                database.set_cover_checksum(state.game_id, state.file, sha256)
            if own is not None and own.sha256 == sha256:
                continue
            present = OwnCover(
                sha256,
                path.suffix.lstrip("."),
                info.st_size,
                own_covers.time_of_file(info.st_mtime),
            )
            if own_covers.is_newer(present, own):
                database.share_present_cover(state.game_id, state.file, present)
            elif own is not None and not own.sha256:
                game_covers.drop_removed_cover(state.game_id, own)
                self._news = True
        self._no_picture = frozenset(no_picture)

    def _plan(self) -> _Work:
        """What is left to do, by the database and the last listing."""
        assert self._of is not None
        return plan(
            database.get_cover_states(),
            database.get_retired_covers(),
            self._files,
            self._of.key,
        )

    def _transfer(self) -> None:
        """List the location and move the files."""
        stuck: set[str] = set()
        self._notified_at = time.monotonic()
        try:
            store = self._open_store()
            self._files = self._ask(store.list)
            work = self._plan()
            for row in work.settled:
                database.drop_retired_cover(row)
            self._download(store, work, stuck)
            # A received picture can be one that is there only unencrypted.
            problem = self._upload(store, self._plan(), stuck)
            self._delete(store, self._plan(), stuck)
        except SyncError as exc:
            self._block(str(exc), exc.error_code, exc.retry_after)
            return
        self._failures = 0
        self._problem, self._problem_code = problem
        same = bool(stuck) and frozenset(stuck) == self._stuck
        self._stuck_passes = self._stuck_passes + 1 if same else 0
        self._stuck = frozenset(stuck)
        wait = STUCK_WAITS[min(self._stuck_passes, len(STUCK_WAITS) - 1)]
        self._retry_at = time.monotonic() + wait

    def _block(self, problem: str, code: str, retry_after: float = 0.0) -> None:
        """Nothing works right now: wait as long as the library sync would."""
        self._failures += 1
        wait = min(ERROR_WAIT_MAX, 60.0 * (1 << min(self._failures - 1, 5)))
        self._blocked_until = time.monotonic() + max(wait, retry_after)
        self._problem, self._problem_code = problem, code

    def _ask[Answer](self, request: Callable[[], Answer]) -> Answer:
        """One request to the location, when the connection is still the same."""
        for attempt in range(RATE_LIMIT_TRIES):
            self._check()
            try:
                return request()
            except SyncError as exc:
                if (
                    exc.error_code != "rate_limited"
                    or attempt + 1 == RATE_LIMIT_TRIES
                    or exc.retry_after > RATE_LIMIT_PATIENCE_SECONDS
                ):
                    raise
                _ = self._stop.wait(exc.retry_after)
        raise AssertionError("unreachable")

    def _download(self, store: CoverStore, work: _Work, stuck: set[str]) -> None:
        for sha256, (cover, states) in work.downloads.items():
            data = self._picture_of(work.present.get(sha256), cover)
            if data is None:
                data = self._fetch(store, cover)
            if data is None:
                stuck.add(f"get:{sha256}")
                continue
            self._check()
            for state in states:
                if state.own is not None and game_covers.receive_cover(
                    state.game_id, data, state.own
                ):
                    self._news = True
            if self._news and time.monotonic() - self._notified_at >= NOTIFY_SECONDS:
                self._notify()

    def _notify(self) -> None:
        self._news, self._notified_at = False, time.monotonic()
        self._on_covers()

    def _picture_of(self, state: CoverState | None, cover: OwnCover) -> bytes | None:
        """The picture from a cover file here, when it still holds it."""
        found = None if state is None else game_covers.cover_file(state.file)
        if found is None:
            return None
        try:
            with game_covers.open_image_source(found[0]) as source:
                data = source.read(cover.size + 1)
        except (OSError, ValueError):
            return None
        return own_covers.open_picture(data, cover, None)

    def _fetch(self, store: CoverStore, cover: OwnCover) -> bytes | None:
        """The checked picture from the location, or None when it is not there yet."""
        assert self._of is not None and self._files is not None
        files = self._files
        # After a new passphrase, a picture can still be there only unencrypted.
        for key in dict.fromkeys((self._of.key, None)):
            name = own_covers.cover_file_name(cover, key)
            size = own_covers.stored_size(cover, key)
            entry = files.get(name)
            if entry is None or entry.size != size or (name, entry) in self._bad:
                continue
            data = self._ask(lambda name=name, size=size: store.get(name, size))
            if data is None:
                _ = files.pop(name, None)
                continue
            picture = own_covers.open_picture(data, cover, key)
            if picture is not None and self._is_image(picture, cover):
                return picture
            self._bad.add((name, entry))
        return None

    @staticmethod
    def _is_image(data: bytes, cover: OwnCover) -> bool:
        try:
            return game_covers.validate_image_bytes(data) == cover.ext
        except ValueError:
            return False

    def _upload(
        self, store: CoverStore, work: _Work, stuck: set[str]
    ) -> tuple[str, str]:
        """Returns why uploads stopped, as text and code."""
        assert self._of is not None and self._files is not None
        problem = "", ""
        for name, (cover, state) in work.uploads.items():
            entry = self._files.get(name)
            if problem[1] or (
                entry is not None
                and time.time() - entry.modified < REPAIR_AFTER_SECONDS
            ):
                stuck.add(f"put:{name}")
                continue
            data = self._picture_of(state, cover)
            if data is None:
                # Changed outside wLib: the next pass looks at it as a new file.
                database.set_cover_checksum(state.game_id, state.file, "")
                continue
            content = own_covers.seal_picture(data, cover, self._of.key)
            try:
                self._ask(lambda name=name, content=content: store.put(name, content))
            except SyncError as exc:
                if exc.error_code not in UPLOAD_ERRORS:
                    raise
                problem = str(exc), exc.error_code
                stuck.add(f"put:{name}")
                continue
            self._files[name] = StoredCover(len(content), time.time())
        return problem

    def _delete(self, store: CoverStore, work: _Work, stuck: set[str]) -> None:
        assert self._files is not None
        for name, unused in work.deletions.items():
            # The user may have chosen the picture again since the plan.
            if unused and database.own_cover_used(unused):
                continue
            try:
                self._ask(lambda name=name: store.delete(name))
            except SyncError as exc:
                if exc.error_code not in UPLOAD_ERRORS:
                    raise
                stuck.add(f"delete:{name}")
                continue
            _ = self._files.pop(name, None)
        for row in self._plan().settled:
            database.drop_retired_cover(row)

    # What the Sync page shows.

    def status(self) -> dict[str, object]:
        """Reads only the database and what the worker remembers."""
        connection = self._connection()
        states = database.get_cover_states()
        known = connection is not None and connection == self._of
        files = self._files if known else None
        work = plan(states, [], files, connection.key if connection else None)
        stuck = self._stuck if known else frozenset[str]()
        missing = sum(f"get:{sha256}" in stuck for sha256 in work.downloads)
        # These have nothing to upload, so they are not counted.
        gone = self._no_picture
        unread = sum(
            state.file not in gone and bool(state.file) and not state.sha256
            for state in states
        )
        return {
            "total": len(
                {state.own.sha256 if state.own else state.file for state in states}
                - {"", *gone}
            ),
            # Sync is paused, or waits for the user or for a run of the library.
            "waiting": connection is None,
            # Before the first listing, nobody knows what the location has.
            "checked": files is not None or not (work.needs_listing or unread),
            "to_upload": len(work.uploads) + unread,
            "to_download": len(work.downloads) - missing,
            "not_there": missing,
            "problem": self._problem if known else "",
            "problem_code": self._problem_code if known else "",
            "paths": self.paths.left(),
        }


def plan(
    states: list[CoverState],
    retired: list[RetiredCover],
    files: dict[str, StoredCover] | None,
    key: bytes | None,
) -> _Work:
    """What has to move. `files` is what the location holds, None when unknown."""
    work = _Work()
    used: dict[str, OwnCover] = {}
    for state in states:
        own = state.own
        if own is None or not own.sha256:
            continue
        used[own.sha256] = own
        if state.waits:
            work.downloads.setdefault(own.sha256, (own, []))[1].append(state)
        else:
            _ = work.present.setdefault(own.sha256, state)
    if files is None:
        work.needs_listing = bool(used) or any(
            _old(row.since, datetime.now(UTC)) for row in retired
        )
        return work

    def there(cover: OwnCover) -> bool:
        """The picture is there under its name of today, with the right size."""
        entry = files.get(own_covers.cover_file_name(cover, key))
        return entry is not None and entry.size == own_covers.stored_size(cover, key)

    for sha256, state in work.present.items():
        cover = used[sha256]
        if not there(cover):
            work.uploads[own_covers.cover_file_name(cover, key)] = cover, state
    if key:
        for cover in used.values():
            plain = own_covers.cover_file_name(cover, None)
            if plain in files and there(cover):
                work.deletions[plain] = ""
    now = datetime.now(UTC)
    # A picture that went out of use not long ago keeps its files.
    recent = {row.sha256 for row in retired if not _old(row.since, now)}
    for row in retired:
        cover = used.get(row.sha256)
        unused = OwnCover(row.sha256, row.ext, 0, "")
        today = own_covers.cover_file_name(cover or unused, key)
        names = (
            {row.name}
            if row.name
            else {today, own_covers.cover_file_name(unused, None)}
        )
        if cover is not None:
            if not row.name or row.name == today or row.name not in files:
                work.settled.append(row)
            elif there(cover):
                work.deletions[row.name] = ""
        elif row.sha256 not in recent:
            left = {name for name in names if name in files}
            work.deletions.update(dict.fromkeys(left, row.sha256))
            if not left:
                work.settled.append(row)
    return work

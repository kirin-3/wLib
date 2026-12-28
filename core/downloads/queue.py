# SPDX-License-Identifier: GPL-3.0-or-later
"""One ordered queue for every in-app download, file host or torrent.

`DownloadQueue` owns the order, the slots, the holds, the automatic retries
and each job's queue state. It drives the transfer code through a small
`Worker` interface; `core/downloads/workers.py` adapts `DownloadManager` and
`TorrentSupervisor` to it. The queue is saved in the device-local
`download_jobs` table, which holds no link, tracker address or passkey.

States (design D3):

    preparing   resolving the link / fetching the .torrent      no slot
    queued      waiting for a slot                               no slot
    retry_wait  waiting for an automatic retry (`retry_at`)      no slot
    held        stopped by a hold (`reason` game or battery)     no slot
    running     moving data                                      slot
    paused      paused by the user                               no slot
    attention   needs the user (`error_code`)                    no slot
    ready       finished, waiting for its install                no slot

One daemon thread ticks once per second while a job that can change by
itself exists (see `_needs_tick`); an idle queue has no thread.

`on_attention(job_id, state)` hears each job that becomes ready or needs the
user, after the queue's lock is released. `load()` never calls it.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, cast, final

from core.downloads import failures, queue_settings, roots
from core.downloads.pacing import split_limit
from core.game_parts import same_part
from core.messages import msg, read_message, record_text
from core.network_policy import explicit_network_scope, provider_display_name
from core.source_choices import BUILTIN_PROVIDER_ORDER, local_only, site_enabled

PREPARING = "preparing"
QUEUED = "queued"
RETRY_WAIT = "retry_wait"
HELD = "held"
RUNNING = "running"
PAUSED = "paused"
ATTENTION = "attention"
READY = "ready"
STATES = (PREPARING, QUEUED, RETRY_WAIT, HELD, RUNNING, PAUSED, ATTENTION, READY)
WAITING_STATES = (PREPARING, QUEUED, RETRY_WAIT, HELD)

# `reason` values
REASON_GAME = "game"
REASON_BATTERY = "battery"
REASON_LOCAL_ONLY = "local_only"
REASON_BROWSER_CHECK = "browser_check"
REASON_BROWSER_DOWNLOAD = "browser_download"
BROWSER_KIND = "browser"
# A job the user paused while it was still preparing.
REASON_PREPARING = "preparing"

# `source["purpose"]` of a mod download (core/game_mods.py). Other jobs are
# game downloads, which have no purpose key.
MOD_PURPOSE = "mod"
# The source keys that name a build of the thread, without its mirror.
BUILD_KEYS = ("site", "label", "section", "platform", "kind")

# The part (season, episode) of a game download, and whether it is the thread's
# current one. The key `part` was taken: it is the piece of a split archive.
GAME_PART_KEY = "game_part"
GAME_PART_CURRENT_KEY = "game_part_current"

# Worker phases (`WorkerState.phase`)
PHASE_IDLE = "idle"
PHASE_PREPARING = "preparing"
PHASE_NEEDS_USER = "needs_user"
PHASE_PREPARED = "prepared"
PHASE_RUNNING = "running"
PHASE_STOPPED = "stopped"
PHASE_DONE = "done"
PHASE_FAILED = "failed"

RETRY_DELAYS = (30.0, 120.0, 600.0)
STALE_HOST_JOB_SECONDS = 30 * 86400
PROGRESS_SAVE_SECONDS = 15.0
TICK_SECONDS = 1.0
HISTORY_SAMPLES = 300
# A browser check often passes by itself. Until this long it counts as work,
# after it the job needs the user.
BROWSER_CHECK_SECONDS = 30.0
# `unfinished_work()` also runs while the window closes, on the GUI thread.
WORK_LOCK_SECONDS = 0.2


class QueueError(Exception):
    """A user-visible refusal, such as a second download for one game."""


@dataclass
class WorkerState:
    """What a worker reports about one job."""

    phase: str = PHASE_IDLE
    error: str = ""
    bytes_done: int = 0
    bytes_total: int | None = None
    speed: float = 0.0
    can_continue: bool = True
    # Passed through to the UI: stage, peers, upload_speed, archive_path, ...
    details: dict[str, object] = field(default_factory=dict)


@dataclass
class QueueJob:
    id: str
    kind: str
    game_id: int
    title: str = ""
    version: str = ""
    state: str = QUEUED
    position: int = 0
    reason: str = ""
    error_code: str = ""
    error_text: str = ""
    source: dict[str, object] = field(default_factory=dict)
    bytes_done: int = 0
    bytes_total: int | None = None
    retries: int = 0
    retry_at: float | None = None
    created_at: float = 0.0
    updated_at: float = 0.0
    finished_at: float | None = None
    # In memory only.
    started_at: float = 0.0
    user_action: bool = False
    # The failure code before the current start; a worker may read the link again for it.
    previous_error: str = ""
    speed: float = 0.0
    can_continue: bool = True
    details: dict[str, object] = field(default_factory=dict)
    saved_progress_at: float = 0.0
    # When the browser check began, and whether `on_attention` has heard that
    # the job needs the user. Both end when the job leaves `attention`.
    check_since: float | None = None
    attention_reported: bool = False

    def row(self) -> dict[str, object]:
        return {
            "id": self.id,
            "kind": self.kind,
            "game_id": self.game_id,
            "title": self.title,
            "version": self.version,
            "position": self.position,
            "state": self.state,
            "reason": self.reason,
            "error_code": self.error_code,
            "error_text": self.error_text,
            "error_message": record_text(self.error_text),
            "source": json.dumps(self.source, separators=(",", ":"), sort_keys=True),
            "bytes_done": self.bytes_done,
            "bytes_total": self.bytes_total,
            "retries": self.retries,
            "retry_at": self.retry_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "finished_at": self.finished_at,
        }

    @classmethod
    def from_row(cls, row: Mapping[str, object]) -> QueueJob:
        try:
            source = cast(object, json.loads(str(row.get("source") or "{}")))
        except ValueError:
            source = {}
        state = str(row.get("state") or QUEUED)
        return cls(
            id=str(row.get("id") or ""),
            kind=str(row.get("kind") or ""),
            game_id=_int(row.get("game_id")),
            title=str(row.get("title") or ""),
            version=str(row.get("version") or ""),
            state=state if state in STATES else QUEUED,
            position=_int(row.get("position")),
            reason=str(row.get("reason") or ""),
            error_code=str(row.get("error_code") or ""),
            error_text=read_message(
                str(row.get("error_text") or ""), row.get("error_message")
            ),
            source=cast(dict[str, object], source) if isinstance(source, dict) else {},
            bytes_done=_int(row.get("bytes_done")),
            bytes_total=_opt_int(row.get("bytes_total")),
            retries=_int(row.get("retries")),
            retry_at=_opt_float(row.get("retry_at")),
            created_at=_opt_float(row.get("created_at")) or 0.0,
            updated_at=_opt_float(row.get("updated_at")) or 0.0,
            finished_at=_opt_float(row.get("finished_at")),
        )


def starts_over(job: QueueJob) -> bool:
    """Whether an unfinished job loses what it has when it stops."""
    return not job.can_continue and (job.state == RUNNING or job.bytes_done > 0)


def is_mod_source(source: Mapping[str, object]) -> bool:
    return source.get("purpose") == MOD_PURPOSE


def is_mod_job(job: QueueJob) -> bool:
    return is_mod_source(job.source)


def build_key(source: Mapping[str, object]) -> tuple[str, ...]:
    """The build a download is for; mirrors of one build share it."""
    return tuple(
        str(source.get(key) or ("f95" if key == "site" else "")).strip().casefold()
        for key in BUILD_KEYS
    )


def _blocks(job: QueueJob, game_id: int, source: Mapping[str, object]) -> bool:
    """Whether the unfinished `job` stops a new download with `source` for `game_id`.

    A game has one unfinished game download for each part (season, episode); a
    download that names no part counts for every part. It has one unfinished
    mod download for each build. Mod and game downloads do not block each other.
    """
    if job.game_id != game_id or job.state == READY:
        return False
    if is_mod_job(job) != is_mod_source(source):
        return False
    if is_mod_source(source):
        return build_key(job.source) == build_key(source)
    old_part, new_part = job_part(job.source), job_part(source)
    return not old_part or not new_part or same_part(old_part, new_part)


def job_part(source: Mapping[str, object]) -> str:
    """The part of the game that a download is for, or "". wLib 2.0.0 saved none."""
    part = source.get(GAME_PART_KEY)
    return part.strip() if isinstance(part, str) else ""


class Worker(Protocol):
    """What the queue needs from a transfer engine (design D1)."""

    kind: str

    def prepare(self, job: QueueJob, context: object) -> None:
        """Begin the work that needs no slot (resolve a link, fetch a .torrent)."""
        ...

    def start(self, job: QueueJob) -> None:
        """Move data. Prepares the job first when that was not done."""
        ...

    def stop(self, job: QueueJob) -> None:
        """Stop moving data and keep what can be continued."""
        ...

    def remove(self, job: QueueJob, *, keep_partial: bool = False) -> None:
        """Stop and delete the job's data.

        `keep_partial` keeps a resumable partial file for a new job that
        downloads the same file.
        """
        ...

    def forget(self, job: QueueJob) -> None:
        """Drop the job's in-memory state and touch no file (its root is not available)."""
        ...

    def snapshot(self, job: QueueJob) -> WorkerState: ...

    def restore(self, job: QueueJob) -> bool:
        """Re-attach a saved job at startup; False when its data is gone."""
        ...

    def unclaimed(self, claimed: set[str]) -> list[QueueJob]:
        """Jobs this worker holds that the queue has no row for (adoption)."""
        ...

    def set_speed_share(self, kib: int, limited: bool) -> None:
        """Apply this side's share of the shared speed limit; 0 with `limited` False is unlimited."""
        ...

    def cleanup(self, jobs: list[QueueJob]) -> None:
        """Delete staging data that none of `jobs` can continue from."""
        ...


@dataclass
class _Changes:
    """What happened to the jobs while the queue's lock was held."""

    # (job id, READY or ATTENTION), oldest first.
    attention: list[tuple[str, str]] = field(default_factory=list)
    # Any job changed its state.
    any: bool = False


@final
class _ReportingLock:
    """A re-entrant lock. The outermost release takes the changes with `take`
    while the lock is still held, then gives them to `report` without it."""

    def __init__(
        self, take: Callable[[], _Changes | None], report: Callable[[_Changes], None]
    ) -> None:
        self._lock = threading.RLock()
        self._depth = 0
        self._take = take
        self._report = report

    def __enter__(self) -> None:
        _ = self.acquire()

    def __exit__(self, *_exc: object) -> None:
        self.release()

    def acquire(self, timeout: float = -1) -> bool:
        if not self._lock.acquire(timeout=timeout):
            return False
        self._depth += 1
        return True

    def release(self) -> None:
        self._depth -= 1
        changes = self._take() if self._depth == 0 else None
        self._lock.release()
        if changes is not None:
            self._report(changes)


def _log(message: str) -> None:
    # Never log links, tracker addresses or passkeys here.
    print(f"[downloads] {message}", file=sys.stderr, flush=True)


@final
class DownloadQueue:
    def __init__(
        self,
        workers: Iterable[Worker],
        *,
        running_games: Callable[[], Iterable[int]] = lambda: (),
        on_battery: Callable[[], bool | None] = lambda: None,
        free_space: Callable[[], int] | None = None,
        clock: Callable[[], float] = time.time,
        run_thread: bool = True,
        store: QueueStore | None = None,
        close_browser_window: Callable[[str], None] = lambda _: None,
        on_attention: Callable[[str, str], None] | None = None,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self._workers: dict[str, Worker] = {worker.kind: worker for worker in workers}
        self._running_games = running_games
        self._on_battery = on_battery
        self._custom_free_space = free_space
        self._free_space = free_space or _staging_free_space
        self._clock = clock
        self._run_thread = run_thread
        self._store = store or QueueStore()
        self._close_browser_window = close_browser_window
        self._on_attention = on_attention
        self._on_change = on_change
        # Reported once the lock is free.
        self._changes = _Changes()
        self._loading = False
        self._lock = _ReportingLock(self._take_changes, self._report)
        self._jobs: dict[str, QueueJob] = {}
        self._thread: threading.Thread | None = None
        self._wake = threading.Event()
        self._closing = False
        self._max_active = queue_settings.max_active()
        self._limit_kib = queue_settings.limit_kib()
        self._pause_while_playing = queue_settings.pause_while_playing()
        self._pause_on_battery = queue_settings.pause_on_battery()
        self._hold = ""
        self._hold_override = False
        # In-memory one-operation permits granted under Local only. Never saved
        # to disk; cleared on completion, failure, pause, removal, or restart.
        self._permitted_jobs: set[str] = set()
        self._ticks = 0
        self._history: deque[float] = deque(maxlen=HISTORY_SAMPLES)
        self._side_speed: dict[str, deque[float]] = {}
        self._shares: dict[str, int] = {}

    # --- helpers ----------------------------------------------------------

    def _ordered(self) -> list[QueueJob]:
        return sorted(
            self._jobs.values(), key=lambda job: (job.position, job.created_at, job.id)
        )

    def _worker(self, job: QueueJob) -> Worker:
        return self._workers[job.kind]

    def _save(self, job: QueueJob, *fields: str) -> None:
        job.updated_at = self._clock()
        row = job.row()
        if "error_text" in fields:
            fields = (*fields, "error_message")
        values = {key: row[key] for key in (*fields, "updated_at")}
        self._store.update(job.id, values)

    def _set_state(self, job: QueueJob, state: str, reason: str = "") -> None:
        before = job.state
        job.state = state
        job.reason = reason
        if state not in (RUNNING,):
            job.speed = 0.0
        self._note_state(job, before)
        self._save(job, "state", "reason")

    # --- reports ----------------------------------------------------------

    def _note_state(self, job: QueueJob, before: str) -> None:
        """Remember a change for the listeners. Call with the lock held."""
        if job.state != before:
            self._changes.any = True
        if job.state != ATTENTION:
            job.check_since = None
            job.attention_reported = False
            if job.state == READY and before != READY:
                self._changes.attention.append((job.id, READY))
        elif self._transient_attention(job):
            if job.check_since is None:
                job.check_since = self._clock()
        elif job.reason != REASON_BROWSER_DOWNLOAD:
            job.check_since = None
            self._note_attention(job)

    def _note_attention(self, job: QueueJob) -> None:
        if not job.attention_reported:
            job.attention_reported = True
            self._changes.attention.append((job.id, ATTENTION))

    def _long_check(self, job: QueueJob) -> bool:
        return (
            self._transient_attention(job)
            and job.check_since is not None
            and self._clock() - job.check_since >= BROWSER_CHECK_SECONDS
        )

    def _take_changes(self) -> _Changes | None:
        if self._loading or not (self._changes.any or self._changes.attention):
            return None
        changes, self._changes = self._changes, _Changes()
        return changes

    def _report(self, changes: _Changes) -> None:
        """Call the listeners, without the lock."""
        try:
            if self._on_attention is not None:
                for job_id, state in changes.attention:
                    self._on_attention(job_id, state)
            if self._on_change is not None:
                self._on_change()
        except Exception as exc:
            _log(
                f"a queue listener failed: {type(exc).__name__}"
            )  # i18n-ignore: for the log

    def _renumber(self) -> None:
        ordered = self._ordered()
        for index, job in enumerate(ordered):
            job.position = index
        self._store.reorder([job.id for job in ordered])

    def _move_to_top_of_waiting(self, jobs: list[QueueJob]) -> None:
        """Put `jobs` before every other job, keeping their own order."""
        named = [job for job in jobs if job.kind != BROWSER_KIND]
        if not named:
            return
        ids = {job.id for job in named}
        ordered = self._ordered()
        rest = [
            job for job in ordered if job.kind != BROWSER_KIND and job.id not in ids
        ]
        transfers = iter([*named, *rest])
        reordered = [
            job if job.kind == BROWSER_KIND else next(transfers) for job in ordered
        ]
        for index, job in enumerate(reordered):
            job.position = index
        self._store.reorder([job.id for job in reordered])

    def _running(self) -> list[QueueJob]:
        return [job for job in self._jobs.values() if job.state == RUNNING]

    @staticmethod
    def _transient_attention(job: QueueJob) -> bool:
        return job.state == ATTENTION and job.reason == REASON_BROWSER_CHECK

    @staticmethod
    def _job_site(job: QueueJob) -> str:
        raw = str(job.source.get("site") or "").strip().lower()
        if raw:
            return raw
        return "f95" if job.kind == "host" else ""

    @classmethod
    def _disabled_site_for(cls, job: QueueJob) -> str:
        site = cls._job_site(job)
        if site in BUILTIN_PROVIDER_ORDER and not site_enabled(site):
            return site
        return ""

    def job_site(self, job_id: str) -> str:
        """The provider id a job downloads from ('' when it has none)."""
        with self._lock:
            job = self._jobs.get(job_id)
            return self._job_site(job) if job is not None else ""

    def authorize_job(self, job_id: str) -> None:
        """Grant an in-memory one-operation permit for `job_id` under Local only."""
        with self._lock:
            self._permitted_jobs.add(job_id)

    def revoke_job(self, job_id: str) -> None:
        with self._lock:
            self._permitted_jobs.discard(job_id)

    def is_job_permitted(self, job_id: str) -> bool:
        with self._lock:
            return job_id in self._permitted_jobs

    def _fail_provider_disabled(self, job: QueueJob, site: str) -> None:
        self._permitted_jobs.discard(job.id)
        job.error_code = "provider_disabled"
        job.error_text = msg("add.lookup.site_off", site=provider_display_name(site))
        job.retry_at = None
        self._set_state(job, ATTENTION)
        self._save(job, "error_code", "error_text", "retry_at")

    def _needs_tick(self) -> bool:
        if local_only():
            return any(
                job.kind != BROWSER_KIND
                and (
                    job.state in (RUNNING, PREPARING)
                    or self._transient_attention(job)
                    or (job.state == QUEUED and job.id in self._permitted_jobs)
                )
                for job in self._jobs.values()
            )
        return any(
            job.kind != BROWSER_KIND
            and (
                job.state in (PREPARING, QUEUED, RETRY_WAIT, HELD, RUNNING)
                or self._transient_attention(job)
                or (job.state == PAUSED and job.reason == REASON_PREPARING)
            )
            for job in self._jobs.values()
        )

    # --- thread -----------------------------------------------------------

    def _ensure_thread(self) -> None:
        """Start the tick thread when a job can change by itself. Call with the lock held."""
        if not self._run_thread or self._closing or self._thread is not None:
            return
        if not self._needs_tick():
            return
        thread = threading.Thread(
            target=self._loop, name="wlib-download-queue", daemon=True
        )
        self._thread = thread
        thread.start()

    def _loop(self) -> None:
        while True:
            try:
                self.tick()
            except Exception as exc:  # A tick must never kill the thread silently.
                _log(
                    f"queue tick failed: {type(exc).__name__}"
                )  # i18n-ignore: for the log
            with self._lock:
                if self._closing or not self._needs_tick():
                    self._thread = None
                    return
            _ = self._wake.wait(TICK_SECONDS)
            self._wake.clear()

    def thread_alive(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def poke(self) -> None:
        """Run the next tick now (a worker finished, a setting changed)."""
        with self._lock:
            self._ensure_thread()
        self._wake.set()

    def close(self) -> None:
        with self._lock:
            self._closing = True
        self._wake.set()

    # --- tick -------------------------------------------------------------

    def tick(self) -> None:
        with self._lock:
            now = self._clock()
            self._sync_workers(now)
            self._check_retries(now)
            self._evaluate_holds()
            self._fill_slots(now)
            for job in self._jobs.values():
                if self._long_check(job):
                    self._note_attention(job)
            self._ticks += 1
            self._sample_speed()
            if self._ticks % 2 == 0:
                self._apply_shares()

    def _sync_workers(self, now: float) -> None:
        for job in self._ordered():
            if job.state in (READY, RETRY_WAIT) or (
                job.state == ATTENTION and not self._transient_attention(job)
            ):
                continue
            if self._stopped(job):
                self._finish_if_done(job, now)
                continue
            state, source_changed = self._snapshot(job)
            self._take_progress(job, state, now, source_changed=source_changed)
            phase = state.phase
            if phase == PHASE_DONE:
                self._finish(job, now)
            elif (
                phase == PHASE_FAILED
                and job.state == PAUSED
                and failures.retryable(failures.classify(state.error))
            ):
                # Paused while preparing: an automatic retry would start the
                # job, so keep the pause; resuming it starts it with this
                # error noted. Other failures need the user, as before.
                job.error_code, job.error_text = (
                    failures.classify(state.error),
                    state.error,
                )
                job.retry_at = None
                self._set_state(job, PAUSED)
                self._save(job, "error_code", "error_text", "retry_at")
            elif phase == PHASE_FAILED:
                self._fail(job, state.error, now)
            elif job.state == PAUSED:
                # Paused while preparing: preparation finished, the pause stays.
                if phase in (PHASE_PREPARED, PHASE_STOPPED, PHASE_IDLE):
                    self._set_state(job, PAUSED)
            elif phase == PHASE_NEEDS_USER:
                if job.state != ATTENTION:
                    self._set_state(job, ATTENTION, REASON_BROWSER_CHECK)
            elif phase == PHASE_PREPARED:
                if job.state in (PREPARING, ATTENTION, RUNNING):
                    # RUNNING or a started job: back from a browser check
                    # that its start needed. It waits for a slot again, first.
                    had_slot = job.state == RUNNING or job.started_at > 0
                    self._set_state(job, QUEUED)
                    if had_slot:
                        self._move_to_top_of_waiting([job])
            elif phase == PHASE_RUNNING:
                if job.state != RUNNING and len(self._running()) >= self._max_active:
                    # Back from a browser check, but its slot went to another
                    # job: stop it and make it the first waiting job.
                    self._stop_running(job)
                    self._set_state(job, QUEUED)
                    self._move_to_top_of_waiting([job])
                elif job.state != RUNNING:
                    job.started_at = job.started_at or now
                    self._set_state(job, RUNNING)
            elif phase == PHASE_PREPARING:
                if job.state == ATTENTION:
                    self._set_state(job, PREPARING)
            elif phase == PHASE_STOPPED and job.state == RUNNING:
                # The worker stopped by itself without a result; wait again.
                self._set_state(job, QUEUED)

    @staticmethod
    def _stopped(job: QueueJob) -> bool:
        """A job whose worker was stopped (waiting, held or paused by the user)."""
        return job.state in (QUEUED, HELD) or (
            job.state == PAUSED and job.reason != REASON_PREPARING
        )

    def _finish_if_done(self, job: QueueJob, now: float) -> None:
        """A stopped worker can still finish: a torrent paused after its last
        piece arrived reports "finished" later. Only that result counts here."""
        state, source_changed = self._snapshot(job)
        if state.phase == PHASE_DONE:
            self._take_progress(job, state, now, source_changed=source_changed)
            self._finish(job, now)
        elif source_changed:
            self._save(job, "source")

    def _snapshot(self, job: QueueJob) -> tuple[WorkerState, bool]:
        """The worker's state, and whether the snapshot changed `job.source`.

        A snapshot can write `part_file` or `info_hash` into `job.source`;
        the caller must save such a change at once, not only with the
        throttled progress save.
        """
        before = dict(job.source)
        state = self._worker(job).snapshot(job)
        return state, job.source != before

    def _stop_running(self, job: QueueJob) -> None:
        """Stop a running worker and persist any partial/progress it already holds."""
        self._worker(job).stop(job)
        state, source_changed = self._snapshot(job)
        self._take_progress(
            job,
            state,
            self._clock(),
            source_changed=source_changed,
            save_now=True,
        )

    def _take_progress(
        self,
        job: QueueJob,
        state: WorkerState,
        now: float,
        *,
        source_changed: bool = False,
        save_now: bool = False,
    ) -> None:
        job.can_continue = state.can_continue
        job.details = dict(state.details)
        job.speed = state.speed if state.phase == PHASE_RUNNING else 0.0
        changed = (
            state.bytes_done != job.bytes_done or state.bytes_total != job.bytes_total
        )
        if state.bytes_done or state.bytes_total is not None:
            job.bytes_done = state.bytes_done
            job.bytes_total = (
                state.bytes_total if state.bytes_total is not None else job.bytes_total
            )
        if source_changed or (
            changed
            and (save_now or now - job.saved_progress_at >= PROGRESS_SAVE_SECONDS)
        ):
            if changed:
                job.saved_progress_at = now
            self._save(job, "bytes_done", "bytes_total", "source")

    def _finish(self, job: QueueJob, now: float) -> None:
        self._permitted_jobs.discard(job.id)
        job.finished_at = now
        job.error_code = job.error_text = ""
        job.retries = 0
        job.retry_at = None
        if job.bytes_total:
            job.bytes_done = job.bytes_total
        self._set_state(job, READY)
        self._save(
            job,
            "finished_at",
            "error_code",
            "error_text",
            "retries",
            "retry_at",
            "bytes_done",
            "bytes_total",
            "source",
        )

    def _fail(self, job: QueueJob, message: str, now: float) -> None:
        self._permitted_jobs.discard(job.id)
        code = failures.classify(message)
        job.error_code, job.error_text = code, message
        if (
            not local_only()
            and failures.retryable(code)
            and job.retries < len(RETRY_DELAYS)
        ):
            job.retry_at = now + RETRY_DELAYS[job.retries]
            job.retries += 1
            self._set_state(job, RETRY_WAIT)
        else:
            # Under Local only, a failed one-time operation never schedules an
            # automatic retry and never consumes the job's retry budget.
            job.retry_at = None
            self._set_state(job, ATTENTION)
        self._save(
            job,
            "error_code",
            "error_text",
            "retries",
            "retry_at",
            "bytes_done",
            "bytes_total",
            "source",
        )

    def _check_retries(self, now: float) -> None:
        if local_only():
            return
        for job in self._ordered():
            if job.state == RETRY_WAIT and (job.retry_at or 0) <= now:
                if disabled := self._disabled_site_for(job):
                    self._fail_provider_disabled(job, disabled)
                    continue
                job.retry_at = None
                self._set_state(job, QUEUED)
                self._save(job, "retry_at")

    # --- holds (D9) -------------------------------------------------------

    def _hold_reason(self) -> str:
        if local_only():
            return REASON_LOCAL_ONLY
        if self._pause_while_playing:
            try:
                if any(True for _ in self._running_games()):
                    return REASON_GAME
            except Exception:
                pass
        if self._pause_on_battery:
            try:
                if self._on_battery() is True:
                    return REASON_BATTERY
            except Exception:
                pass
        return ""

    def _hold_active(self) -> bool:
        if self._hold == REASON_LOCAL_ONLY:
            return True
        return bool(self._hold) and not self._hold_override

    def _evaluate_holds(self) -> None:
        for job in list(self._jobs.values()):
            if job.kind == BROWSER_KIND or job.state not in (
                RUNNING,
                PREPARING,
                QUEUED,
                HELD,
            ):
                continue
            if disabled := self._disabled_site_for(job):
                if job.state in (RUNNING, PREPARING):
                    self._stop_running(job)
                self._fail_provider_disabled(job, disabled)
        reason = self._hold_reason()
        if not reason:
            self._hold_override = False
        self._hold = reason
        if self._hold == REASON_LOCAL_ONLY:
            for job in self._running():
                if job.id not in self._permitted_jobs:
                    self._stop_running(job)
                    self._set_state(job, HELD, REASON_LOCAL_ONLY)
            for job in self._jobs.values():
                if job.kind == BROWSER_KIND:
                    continue
                if job.state == PREPARING and job.id not in self._permitted_jobs:
                    self._stop_running(job)
                    self._set_state(job, HELD, REASON_LOCAL_ONLY)
                elif job.state == QUEUED and job.id not in self._permitted_jobs:
                    self._set_state(job, HELD, REASON_LOCAL_ONLY)
                elif job.state == HELD and job.reason != REASON_LOCAL_ONLY:
                    self._set_state(job, HELD, REASON_LOCAL_ONLY)
            return
        if self._hold_active():
            for job in self._running():
                if job.can_continue:
                    self._stop_running(job)
                    self._set_state(job, HELD, reason)
            for job in self._jobs.values():
                if job.state == HELD and job.reason != reason:
                    self._set_state(job, HELD, reason)
            return
        held = [job for job in self._ordered() if job.state == HELD]
        if held:
            for job in held:
                self._set_state(job, QUEUED)
            self._move_to_top_of_waiting(held)

    def hold_keeps_running(self) -> list[str]:
        with self._lock:
            if not self._hold_active() or self._hold == REASON_LOCAL_ONLY:
                return []
            return [
                job.id
                for job in self._ordered()
                if job.state == RUNNING and not job.can_continue
            ]

    # --- slots ------------------------------------------------------------

    def _fill_slots(self, now: float) -> None:
        local_hold = self._hold == REASON_LOCAL_ONLY
        if self._hold_active() and not local_hold:
            return
        running = len(self._running())
        for job in self._ordered():
            if running >= self._max_active:
                break
            if job.kind == BROWSER_KIND or job.state != QUEUED:
                continue
            if local_hold and job.id not in self._permitted_jobs:
                continue
            if disabled := self._disabled_site_for(job):
                self._fail_provider_disabled(job, disabled)
                continue
            self._start(job, now)
            running += 1

    def _start(self, job: QueueJob, now: float) -> None:
        if disabled := self._disabled_site_for(job):
            self._fail_provider_disabled(job, disabled)
            return
        if local_only() and job.id not in self._permitted_jobs:
            self._set_state(job, HELD, REASON_LOCAL_ONLY)
            return
        job.started_at = now
        job.previous_error = job.error_code or job.previous_error
        job.error_code = job.error_text = ""
        self._set_state(job, RUNNING)
        self._save(job, "error_code", "error_text")
        previous_source = dict(job.source)
        try:
            if job.id in self._permitted_jobs:
                with explicit_network_scope():
                    self._worker(job).start(job)
            else:
                self._worker(job).start(job)
        except Exception as exc:
            self._fail(job, str(exc) or type(exc).__name__, now)
        finally:
            job.previous_error = ""
            if previous_source != job.source:
                self._save(job, "source")
        # A side that had no running job holds the smallest share; give the
        # new job its share now, not on the next even tick.
        self._apply_shares()

    # --- speed (D8, D12) --------------------------------------------------

    def _sample_speed(self) -> None:
        total = 0.0
        sides: dict[str, float] = {}
        for job in self._running():
            total += job.speed
            sides[job.kind] = sides.get(job.kind, 0.0) + job.speed
        self._history.append(total)
        for kind in self._workers:
            if kind == BROWSER_KIND:
                continue
            self._side_speed.setdefault(kind, deque(maxlen=2)).append(
                sides.get(kind, 0.0)
            )

    def _apply_shares(self) -> None:
        running = self._running()
        host_n = sum(1 for job in running if job.kind == "host")
        torrent_n = sum(1 for job in running if job.kind == "torrent")

        def used(kind: str) -> float | None:
            samples = self._side_speed.get(kind)
            if not samples or len(samples) < 2:
                return None
            return sum(samples) / len(samples) / 1024

        host_share, torrent_share = split_limit(
            self._limit_kib, host_n, torrent_n, used("host"), used("torrent")
        )
        shares = {"host": host_share, "torrent": torrent_share}
        limited = self._limit_kib > 0
        for kind, worker in self._workers.items():
            if kind == BROWSER_KIND:
                continue
            share = shares.get(kind, 0)
            if self._shares.get(kind) == share and kind in self._shares:
                continue
            self._shares[kind] = share
            try:
                worker.set_speed_share(share, limited)
            except Exception as exc:
                _log(
                    f"could not set the {kind} speed share: {type(exc).__name__}"
                )  # i18n-ignore: for the log

    # --- public: adding ---------------------------------------------------

    def _prepare_job(self, job: QueueJob, context: object) -> None:
        """Register `job` with its worker to begin preparation. Call with the lock held."""
        try:
            if job.id in self._permitted_jobs:
                with explicit_network_scope():
                    self._worker(job).prepare(job, context)
            else:
                self._worker(job).prepare(job, context)
            if job.kind == BROWSER_KIND:
                job.details = dict(self._worker(job).snapshot(job).details)
        except Exception as exc:
            self._fail(job, str(exc) or type(exc).__name__, self._clock())

    def add(
        self,
        kind: str,
        game_id: int,
        title: str,
        version: str,
        source: Mapping[str, object],
        context: object = None,
        *,
        replaces: str | None = None,
        allow_network_once: bool = False,
    ) -> QueueJob:
        """Add a job at the end (or in the place of `replaces`) and prepare it."""
        if kind not in self._workers:
            raise QueueError(msg("internal.queue.unknown_download_kind"))
        site = (
            str(source.get("site") or ("f95" if kind == "host" else "")).strip().lower()
        )
        if site in BUILTIN_PROVIDER_ORDER and not site_enabled(site):
            raise QueueError(
                msg("add.lookup.site_off", site=provider_display_name(site))
            )
        if kind != BROWSER_KIND and local_only() and not allow_network_once:
            raise QueueError(msg("common.message.local_only_enabled_on_device"))
        with self._lock:
            replaced = self._jobs.get(replaces) if replaces else None
            if replaces and replaced is None:
                raise QueueError(msg("downloads.message.download_to_replace_not_found"))
            if replaced is not None and replaced.game_id != game_id:
                raise QueueError(
                    msg("downloads.message.download_to_replace_for_different_game")
                )
            if replaced is not None and is_mod_job(replaced) != is_mod_source(source):
                raise QueueError(
                    msg("downloads.message.download_to_replace_not_same_kind")
                )
            if any(
                job is not replaced and _blocks(job, game_id, source)
                for job in self._jobs.values()
            ):
                raise QueueError(
                    msg("downloads.message.mod_already_in_downloads")
                    if is_mod_source(source)
                    else msg("downloads.message.game_already_in_downloads")
                )
            # The same build and mirror again resumes the old partial file.
            # Workers add their own keys (part_file, archive) to the old source.
            same = (
                kind != BROWSER_KIND
                and replaced is not None
                and replaced.kind == kind
                and bool(source)
                and all(
                    (replaced.source.get(key) or "f95") == value
                    if kind == "host" and key == "site"
                    else replaced.source.get(key) == value
                    for key, value in source.items()
                    if key
                    not in (
                        "archive_password",
                        "staging_root",
                        "f95_handoff",
                        GAME_PART_KEY,
                        GAME_PART_CURRENT_KEY,
                    )
                )
            )
            carry_part = ""
            target_root: Path | None = None
            if same and replaced is not None:
                if not replaced.source.get("part_file"):
                    _ = self._worker(replaced).snapshot(replaced)
                replaced_part = str(replaced.source.get("part_file") or "")
                if replaced_part:
                    old_root = roots.job_root(replaced.source)
                    if roots.is_available(old_root):
                        carry_part = replaced_part
                        target_root = old_root
            if target_root is None and kind != BROWSER_KIND:
                raw_root = source.get("staging_root")
                target_root = (
                    Path(raw_root.strip())
                    if isinstance(raw_root, str) and raw_root.strip()
                    else roots.current_root()
                )
            if target_root is not None and not roots.is_available(target_root):
                raise QueueError(roots.MSG_ROOT_MISSING)
            now = self._clock()
            job_source = dict(source)
            if target_root is not None:
                job_source["staging_root"] = str(target_root)
                roots.remember(target_root)
            else:
                _ = job_source.pop("staging_root", None)
                job_source["opened_at"] = now
            job = QueueJob(
                id=uuid.uuid4().hex,
                kind=kind,
                game_id=game_id,
                title=title,
                version=version,
                state=ATTENTION if kind == BROWSER_KIND else PREPARING,
                reason=REASON_BROWSER_DOWNLOAD if kind == BROWSER_KIND else "",
                source=job_source,
                created_at=now,
                updated_at=now,
                user_action=True,
            )
            if carry_part:
                # Startup cleanup keeps the partial files that jobs name.
                job.source["part_file"] = carry_part
            ordered = self._ordered()
            if replaced is not None:
                index = ordered.index(replaced)
                ordered[index] = job
            else:
                ordered.append(job)
            for index, item in enumerate(ordered):
                item.position = index
            row = job.row()
            self._store.insert(row)
            self._jobs[job.id] = job
            if allow_network_once and kind != BROWSER_KIND:
                self._permitted_jobs.add(job.id)
            if replaced is not None:
                _ = self._jobs.pop(replaced.id, None)
                self._store.delete(replaced.id)
            self._store.reorder([item.id for item in ordered])
            if replaced is None:
                self._prepare_job(job, context)
        if replaced is not None:
            self._remove_data(replaced, keep_partial=same)
            with self._lock:
                if self._jobs.get(job.id) is not job:
                    return job
                self._prepare_job(job, context)
        self.poke()
        return job

    # --- public: user actions ---------------------------------------------

    def reorder(self, job_ids: list[str]) -> None:
        """Put the named jobs first, in this order; the rest keep their order after them."""
        with self._lock:
            named = [
                self._jobs[job_id]
                for job_id in dict.fromkeys(job_ids)
                if job_id in self._jobs
            ]
            self._move_to_top_of_waiting(named)
        self.poke()

    def move_to_top(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.kind == BROWSER_KIND:
                return False
            self._move_to_top_of_waiting([job])
        self.poke()
        return True

    def start_now(self, job_id: str, *, allow_network_once: bool = False) -> str:
        """Give a waiting or paused job priority for a download slot.

        Returns "started", "yielded" (a running job gave up its slot),
        or "first" (the selected job is next in line).
        """
        with self._lock:
            outcome = self._start_now(job_id, allow_network_once=allow_network_once)
        # Also on "first": a waiting job needs the tick thread, or nothing
        # starts it when the hold clears or a slot opens.
        self.poke()
        return outcome

    def _start_now(self, job_id: str, *, allow_network_once: bool = False) -> str:
        """The body of start_now. Call with the lock held."""
        job = self._jobs.get(job_id)
        if job is None:
            raise QueueError(msg("downloads.message.download_not_found"))
        if job.kind == BROWSER_KIND or job.state not in (
            QUEUED,
            RETRY_WAIT,
            HELD,
            PAUSED,
        ):
            raise QueueError(msg("downloads.message.download_cannot_start_now"))
        if disabled := self._disabled_site_for(job):
            raise QueueError(
                msg("add.lookup.site_off", site=provider_display_name(disabled))
            )
        if local_only() and not allow_network_once:
            raise QueueError(msg("common.message.local_only_enabled_on_device"))
        if allow_network_once:
            self._permitted_jobs.add(job.id)
        job.user_action = True
        if job.state == PAUSED and job.reason == REASON_PREPARING:
            self._set_state(job, PREPARING)
            self._move_to_top_of_waiting([job])
            return "first"
        now = self._clock()
        job.retry_at = None
        self._move_to_top_of_waiting([job])
        self._set_state(job, QUEUED)
        # The cached hold can be older than this click (no tick ran since the unplug).
        self._evaluate_holds()
        if self._hold_active() and not (
            self._hold == REASON_LOCAL_ONLY and job.id in self._permitted_jobs
        ):
            return "first"
        running = self._running()
        if len(running) > self._max_active:
            return "first"
        if len(running) < self._max_active:
            self._start(job, now)
            return "started"
        running.sort(key=lambda item: item.started_at, reverse=True)
        victim = next((item for item in running if item.can_continue), None)
        if victim is None:
            return "first"
        self._stop_running(victim)
        self._set_state(victim, QUEUED)
        self._start(job, now)
        # The stopped job becomes the first waiting job.
        rest = [
            item for item in self._ordered() if item is not job and item is not victim
        ]
        self._move_to_top_of_waiting([job, victim, *rest])
        return "yielded"

    def pause(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            if not self._pause(job):
                return False
            self._evaluate_holds()
            self._fill_slots(self._clock())
        self.poke()
        return True

    def _pause(self, job: QueueJob) -> bool:
        if job.kind == BROWSER_KIND:
            return False
        self._permitted_jobs.discard(job.id)
        if job.state == RUNNING:
            self._stop_running(job)
            self._set_state(job, PAUSED)
            return True
        if job.state == PREPARING:
            self._set_state(job, PAUSED, REASON_PREPARING)
            return True
        if job.state in (QUEUED, RETRY_WAIT, HELD):
            job.retry_at = None
            self._set_state(job, PAUSED)
            self._save(job, "retry_at")
            return True
        return False

    def resume(self, job_id: str, *, allow_network_once: bool = False) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.kind == BROWSER_KIND or job.state != PAUSED:
                return False
            if self._disabled_site_for(job):
                return False
            if local_only() and not allow_network_once:
                return False
            if allow_network_once:
                self._permitted_jobs.add(job.id)
            job.user_action = True
            self._set_state(
                job, PREPARING if job.reason == REASON_PREPARING else QUEUED
            )
            self._evaluate_holds()
            self._fill_slots(self._clock())
        self.poke()
        return True

    def pause_all(self) -> int:
        with self._lock:
            count = sum(1 for job in self._ordered() if self._pause(job))
        self.poke()
        return count

    def resume_all(self, *, allow_network_once: bool = False) -> int:
        with self._lock:
            if local_only() and not allow_network_once:
                return 0
            paused = [
                job
                for job in self._ordered()
                if job.kind != BROWSER_KIND
                and job.state == PAUSED
                and not self._disabled_site_for(job)
            ]
            for job in paused:
                if allow_network_once:
                    self._permitted_jobs.add(job.id)
                self._set_state(
                    job, PREPARING if job.reason == REASON_PREPARING else QUEUED
                )
            self._evaluate_holds()
            self._fill_slots(self._clock())
        self.poke()
        return len(paused)

    def retry(self, job_id: str, *, allow_network_once: bool = False) -> bool:
        """Retry a failed job, or one that waits for an automatic retry, at once."""
        with self._lock:
            job = self._jobs.get(job_id)
            if (
                job is None
                or job.kind == BROWSER_KIND
                or job.state not in (ATTENTION, RETRY_WAIT)
            ):
                return False
            if self._disabled_site_for(job):
                return False
            if local_only() and not allow_network_once:
                return False
            if allow_network_once:
                self._permitted_jobs.add(job.id)
            job.user_action = True
            job.retries = 0
            job.retry_at = None
            # "Continue in browser" gets the new link now, like a new download,
            # so the F95 window opens at the click and not when a slot frees.
            relink_now = job.error_code == failures.NEEDS_BROWSER
            job.previous_error = "" if relink_now else job.error_code
            job.error_code = job.error_text = ""
            self._set_state(job, PREPARING if relink_now else QUEUED)
            self._save(job, "retries", "retry_at", "error_code", "error_text")
            if relink_now:
                self._prepare_job(job, None)
            self._evaluate_holds()
            self._fill_slots(self._clock())
        self.poke()
        return True

    def resume_now(self) -> bool:
        """Override the current hold until its reason ends."""
        with self._lock:
            if not self._hold or self._hold == REASON_LOCAL_ONLY:
                return False
            self._hold_override = True
            self._evaluate_holds()
            self._fill_slots(self._clock())
        self.poke()
        return True

    def remove(self, job_id: str) -> bool:
        with self._lock:
            self._permitted_jobs.discard(job_id)
            job = self._jobs.pop(job_id, None)
            if job is None:
                return False
            self._store.delete(job.id)
            self._renumber()
            self._evaluate_holds()
            self._fill_slots(self._clock())
        self._remove_data(job)
        self.poke()
        return True

    def forget_game(self, game_id: int) -> None:
        """Remove every job of a deleted game, with its data."""
        with self._lock:
            jobs = [job for job in self._jobs.values() if job.game_id == game_id]
            for job in jobs:
                self._permitted_jobs.discard(job.id)
                _ = self._jobs.pop(job.id, None)
                self._store.delete(job.id)
            if jobs:
                self._renumber()
                self._evaluate_holds()
                self._fill_slots(self._clock())
        for job in jobs:
            self._remove_data(job)
        if jobs:
            self.poke()

    def forget_root_jobs(self, root: Path) -> int:
        """Drop every queued job whose `staging_root` is `root`, touching no files."""
        target = roots.root_identity(root)
        with self._lock:
            jobs = [
                job
                for job in self._jobs.values()
                if job.kind != BROWSER_KIND
                and roots.root_identity(roots.job_root(job.source)) == target
            ]
            for job in jobs:
                _ = self._jobs.pop(job.id, None)
                self._store.delete(job.id)
            if jobs:
                self._renumber()
                self._evaluate_holds()
                self._fill_slots(self._clock())
        for job in jobs:
            try:
                self._worker(job).forget(job)
            except Exception as exc:
                _log(
                    f"forget failed for a {job.kind} job: {type(exc).__name__}"
                )  # i18n-ignore: for the log
        if jobs:
            self.poke()
        return len(jobs)

    def in_use_roots(self) -> set[Path]:
        """Download roots referenced by any job still in the queue."""
        with self._lock:
            return {
                roots.job_root(job.source)
                for job in self._jobs.values()
                if job.kind != BROWSER_KIND
            }

    def queued_job_count_for_root(self, root: Path) -> int:
        target = roots.root_identity(root)
        with self._lock:
            return sum(
                1
                for job in self._jobs.values()
                if job.kind != BROWSER_KIND
                and roots.root_identity(roots.job_root(job.source)) == target
            )

    def _remove_data(self, job: QueueJob, *, keep_partial: bool = False) -> None:
        if job.kind == BROWSER_KIND:
            self._close_browser_window(job.id)
        try:
            self._worker(job).remove(job, keep_partial=keep_partial)
        except Exception as exc:
            _log(
                f"could not delete the data of a {job.kind} download: {type(exc).__name__}"  # i18n-ignore: for the log
            )

    def installed(self, path: str) -> list[str]:
        """Drop ready jobs whose archive or folder `path` is; the data stays with its worker."""
        target = _resolved(path)
        if target is None:
            return []
        removed: list[str] = []
        with self._lock:
            for job in list(self._jobs.values()):
                if job.state != READY:
                    continue
                paths = [
                    _resolved(str(job.details.get(key) or ""))
                    for key in ("archive_path", "folder_path")
                ]
                if any(
                    item is not None and (item == target or item in target.parents)
                    for item in paths
                ):
                    _ = self._jobs.pop(job.id, None)
                    self._store.delete(job.id)
                    removed.append(job.id)
            if removed:
                self._renumber()
        return removed

    def apply_settings(self) -> None:
        """Re-read the four settings and apply them to the running queue."""
        with self._lock:
            self._max_active = queue_settings.max_active()
            self._limit_kib = queue_settings.limit_kib()
            self._pause_while_playing = queue_settings.pause_while_playing()
            self._pause_on_battery = queue_settings.pause_on_battery()
            self._shares.clear()
            self._apply_shares()
            self._evaluate_holds()
            self._fill_slots(self._clock())
        self.poke()

    def apply_policy(self, *, local_only_changed: bool = False) -> None:
        """Re-evaluate holds and slots after a Local only or site-policy change.

        Turning Local only on or off drops every one-time permit. A change of
        the site list alone keeps them: a confirmed transfer of an enabled
        site goes on, and a job of a turned-off site fails in `_evaluate_holds`.
        """
        with self._lock:
            if local_only_changed:
                self._permitted_jobs.clear()
            if local_only():
                self._hold_override = False
            self._evaluate_holds()
            if not local_only():
                self._check_retries(self._clock())
            self._fill_slots(self._clock())
        self.poke()

    # --- public: reading --------------------------------------------------

    def get(self, job_id: str) -> QueueJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def jobs(self) -> list[QueueJob]:
        with self._lock:
            return self._ordered()

    def unfinished_work(self) -> list[QueueJob]:
        """The downloads that run or will go on without the user.

        Paused jobs, jobs that need the user, ready jobs, browser downloads and
        seeding torrents are not work. Neither are jobs that wait until the
        computer is off battery power, or that Local only stops.

        Never waits long: a write to a locked database can hold the lock for
        many seconds. Then it reads the jobs without the lock. Each state is
        set in one step before it is saved, so that answer is right too.
        """
        locked = self._lock.acquire(timeout=WORK_LOCK_SECONDS)
        try:
            restricted = local_only()
            on_battery = self._hold == REASON_BATTERY and self._hold_active()

            def goes_on(job: QueueJob) -> bool:
                if job.kind == BROWSER_KIND:
                    return False
                if job.state in (RUNNING, PREPARING):
                    return True
                if self._transient_attention(job):
                    return not self._long_check(job)
                if restricted:
                    return job.state == QUEUED and job.id in self._permitted_jobs
                if job.state == HELD:
                    return job.reason == REASON_GAME
                return job.state in (QUEUED, RETRY_WAIT) and not on_battery

            return [job for job in self._ordered() if goes_on(job)]
        finally:
            if locked:
                self._lock.release()

    def summary(self) -> dict[str, int]:
        """Counts, speed and time left for the tray, from memory only."""
        with self._lock:
            running = self._running()
            speed = sum(job.speed for job in running)
            left = 0
            for job in running:
                if not job.bytes_total:
                    left = -1
                    break
                left += max(0, job.bytes_total - job.bytes_done)
            transfers = [job for job in self._jobs.values() if job.kind != BROWSER_KIND]
            return {
                "running": len(running),
                "speed": int(speed),
                # -1: not known yet.
                "eta": int(left / speed) if left >= 0 and speed > 0 else -1,
                "pausable": sum(
                    1 for job in transfers if job.state in (*WAITING_STATES, RUNNING)
                ),
                "paused": sum(1 for job in transfers if job.state == PAUSED),
                # Pausing these deletes what they have; the page asks first.
                "losing": sum(
                    1
                    for job in transfers
                    if job.state in (*WAITING_STATES, RUNNING) and starts_over(job)
                ),
            }

    def attention_info(self, job_id: str) -> dict[str, object] | None:
        """What a notification says about a job, or None when it is gone."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            return {
                "state": job.state,
                "game_id": job.game_id,
                "title": job.title,
                "mod": is_mod_job(job),
                "part": "" if is_mod_job(job) else job_part(job.source),
                "reason": job.reason,
                "error_code": job.error_code,
            }

    def owns_browser_archive(self, path: str) -> bool:
        target = _resolved(path)
        if target is None:
            return False
        with self._lock:
            return any(
                job.kind == BROWSER_KIND
                and job.state == READY
                and _resolved(str(job.details.get("archive_path") or "")) == target
                for job in self._jobs.values()
            )

    def refresh(self) -> None:
        """Read the workers once (without starting anything), for a fresh status."""
        with self._lock:
            now = self._clock()
            for job in self._ordered():
                if self._stopped(job):
                    # Only paused jobs left means no tick thread to see a late finish.
                    self._finish_if_done(job, now)
                elif job.state in (
                    RUNNING,
                    PREPARING,
                    READY,
                ) or self._transient_attention(job):
                    state, source_changed = self._snapshot(job)
                    if job.state == READY:
                        job.details = dict(state.details)
                        if source_changed:
                            self._save(job, "source")
                    else:
                        self._take_progress(
                            job, state, now, source_changed=source_changed
                        )

    def refresh_browser_rows(
        self,
        results: Mapping[str, dict[str, object]]
        | Callable[[list[QueueJob]], Mapping[str, dict[str, object]]],
    ) -> set[str]:
        """Apply browser source updates and return the paths the rows own.

        A callable can choose updates with the same lock held, so actions and
        scans cannot claim the same archive or overwrite a newer answer.
        """
        closed: list[str] = []
        with self._lock:
            rows = [job for job in self._ordered() if job.kind == BROWSER_KIND]
            updates = results(rows) if callable(results) else results
            now = self._clock()
            removed = False
            for job in rows:
                source = updates.get(job.id)
                if source is None or source == job.source:
                    continue
                # A ready row that loses its file becomes unfinished again, so
                # it goes when another unfinished download takes its place (the
                # rule `_blocks` keeps for new downloads).
                if (
                    job.state == READY
                    and not source.get("found_path")
                    and any(
                        other is not job and _blocks(other, job.game_id, job.source)
                        for other in self._jobs.values()
                    )
                ):
                    del self._jobs[job.id]
                    self._store.delete(job.id)
                    removed = True
                    closed.append(job.id)
                    continue
                job.source = dict(source)
                state = self._worker(job).snapshot(job)
                job.details = dict(state.details)
                job.can_continue = state.can_continue
                job.bytes_done, job.bytes_total = state.bytes_done, state.bytes_total
                before = job.state
                if state.phase == PHASE_DONE:
                    if job.state != READY:
                        closed.append(job.id)
                    job.finished_at = job.finished_at if job.state == READY else now
                    job.state, job.reason = READY, ""
                else:
                    job.finished_at = None
                    job.state, job.reason = ATTENTION, REASON_BROWSER_DOWNLOAD
                self._note_state(job, before)
                job.error_text = state.error
                job.error_code = failures.classify(state.error) if state.error else ""
                self._save(
                    job,
                    "source",
                    "state",
                    "reason",
                    "finished_at",
                    "error_code",
                    "error_text",
                    "bytes_done",
                    "bytes_total",
                )
            if removed:
                self._renumber()
            owned = {
                path
                for job in rows
                if job.id in self._jobs
                for key in ("found_path", "asked_path")
                if isinstance(path := job.source.get(key), str) and path
            }
        for job_id in closed:
            self._close_browser_window(job_id)
        return owned

    def status(self, include_history: bool = False) -> dict[str, object]:
        self.refresh()
        with self._lock:
            now = self._clock()
            jobs = [self._job_payload(job, now) for job in self._ordered()]
            speed = sum(job.speed for job in self._running())
            peak = max(self._history, default=0.0)
            queue: dict[str, object] = {
                "max_active": self._max_active,
                "active": len(self._running()),
                "hold": self._hold if self._hold_active() else "",
                "hold_reason": self._hold,
                "hold_override": self._hold_override,
                "hold_keeps_running": [
                    job.id
                    for job in self._ordered()
                    if job.state == RUNNING and not job.can_continue
                ]
                if self._hold_active()
                else [],
                "speed": speed,
                "peak": max(peak, speed),
                "forecast": self._forecast(),
                "settings": queue_settings.values(),
            }
            if include_history:
                queue["history"] = list(self._history)
        return {"jobs": jobs, "queue": queue}

    def _job_payload(self, job: QueueJob, now: float) -> dict[str, object]:
        eta: int | None = None
        if job.state == RUNNING and job.speed > 0 and job.bytes_total:
            eta = int(max(0, job.bytes_total - job.bytes_done) / job.speed)
        retry_in = (
            max(0, int((job.retry_at or now) - now))
            if job.state == RETRY_WAIT
            else None
        )
        return {
            "job_id": job.id,
            "kind": job.kind,
            "game_id": job.game_id,
            "title": job.title,
            "version": job.version,
            "state": job.state,
            "reason": job.reason,
            "position": job.position,
            "error_code": job.error_code,
            "error_text": job.error_text,
            "error_hint": failures.hint(job.error_text),
            "error_detail": failures.file_type_detail(job.error_text),
            "bytes_done": job.bytes_done,
            "bytes_total": job.bytes_total,
            "speed": job.speed,
            "eta": eta,
            "retries": job.retries,
            "retry_at": job.retry_at,
            "retry_in": retry_in,
            "created_at": job.created_at,
            "finished_at": job.finished_at,
            "can_continue": job.can_continue,
            "source": _public_source(job),
            "details": dict(job.details),
        }

    def _forecast(self) -> dict[str, object]:
        needed = 0
        unknown = 0
        needed_by_root: dict[str, tuple[Path, int]] = {}
        for job in self._jobs.values():
            if job.state == READY or job.kind == BROWSER_KIND:
                continue
            if job.bytes_total is None or job.bytes_total <= 0:
                unknown += 1
            else:
                remaining = max(0, job.bytes_total - job.bytes_done)
                needed += remaining
                root = roots.job_root(job.source)
                ident = roots.root_identity(root)
                prev = needed_by_root.get(ident)
                needed_by_root[ident] = (root, (prev[1] if prev else 0) + remaining)
        if self._custom_free_space is not None:
            try:
                free: int | None = self._custom_free_space()
            except OSError:
                free = None
            return {
                "needed": needed,
                "free": free,
                "unknown": unknown,
                "fits": free is None or needed <= free,
                "missing": max(0, needed - free) if free is not None else 0,
            }
        if not needed_by_root:
            try:
                free = _free_space_for_root(roots.current_root())
            except OSError:
                free = None
            return {
                "needed": needed,
                "free": free,
                "unknown": unknown,
                "fits": free is None or needed <= free,
                "missing": max(0, needed - free) if free is not None else 0,
            }
        if len(needed_by_root) == 1:
            only_root, only_needed = next(iter(needed_by_root.values()))
            try:
                free = _free_space_for_root(only_root)
            except OSError:
                free = None
            return {
                "needed": needed,
                "free": free,
                "unknown": unknown,
                "fits": free is None or only_needed <= free,
                "missing": max(0, only_needed - free) if free is not None else 0,
            }
        missing_total = 0
        worst_free: int | None = None
        for root, root_needed in needed_by_root.values():
            try:
                root_free = _free_space_for_root(root)
            except OSError:
                continue
            short = max(0, root_needed - root_free)
            missing_total += short
            if short > 0 and (worst_free is None or root_free < worst_free):
                worst_free = root_free
        if worst_free is None:
            try:
                worst_free = _free_space_for_root(roots.current_root())
            except OSError:
                worst_free = None
        return {
            "needed": needed,
            "free": worst_free,
            "unknown": unknown,
            "fits": missing_total == 0,
            "missing": missing_total,
        }

    # --- startup (2.5, 2.6) -----------------------------------------------

    def _restored_done(self, job: QueueJob, now: float) -> bool:
        """True when the worker already finished a restored job; takes its progress."""
        try:
            state = self._worker(job).snapshot(job)
        except Exception as exc:
            _log(
                f"could not read a restored {job.kind} download: {type(exc).__name__}"
            )  # i18n-ignore: for the log
            return False
        if state.phase != PHASE_DONE:
            return False
        self._take_progress(job, state, now)
        return True

    def load(self) -> None:
        """Restore the saved queue, adopt worker jobs without a row, and clean up."""
        self._loading = True
        try:
            self._load()
        finally:
            with self._lock:
                # What was ready or needed the user before the start is not news.
                self._changes = _Changes()
                for job in self._jobs.values():
                    job.attention_reported = job.state == ATTENTION
                self._loading = False

    def _load(self) -> None:
        _ = queue_settings.migrate_legacy_limit()
        now = self._clock()
        saved: list[QueueJob] = []
        expired: list[QueueJob] = []
        for row in self._store.list():
            job = QueueJob.from_row(row)
            if not job.id or job.kind not in self._workers:
                self._store.delete(job.id)
                continue
            if (
                job.kind == "host"
                and job.state in (PAUSED, ATTENTION, RETRY_WAIT)
                and job.updated_at < now - STALE_HOST_JOB_SECONDS
                and roots.is_available(roots.job_root(job.source))
            ):
                self._store.delete(job.id)
                expired.append(job)
                continue
            saved.append(job)
        kept_parts = {
            str(job.source.get("part_file") or "")
            for job in saved
            if job.kind == "host" and job.state != READY
        } - {""}
        for job in expired:
            part = str(job.source.get("part_file") or "")
            self._remove_data(job, keep_partial=bool(part and part in kept_parts))
        # Before restoring: a finished job whose archive this deletes leaves the queue below.
        for worker in self._workers.values():
            try:
                worker.cleanup([job for job in saved if job.kind == worker.kind])
            except Exception as exc:
                _log(
                    f"{worker.kind} staging cleanup failed: {type(exc).__name__}"
                )  # i18n-ignore: for the log
        with self._lock:
            self._permitted_jobs.clear()
            self._limit_kib = queue_settings.limit_kib()
            restarted: list[QueueJob] = []
            for job in saved:
                worker = self._workers[job.kind]
                if job.kind != BROWSER_KIND and not roots.is_available(
                    roots.job_root(job.source)
                ):
                    # Keep the DB row untouched so original state returns when the root does.
                    job.state = ATTENTION
                    job.reason = ""
                    job.error_code = failures.DOWNLOAD_ROOT_MISSING
                    job.error_text = roots.MSG_ROOT_MISSING
                    self._jobs[job.id] = job
                    continue
                cleared_missing = False
                if job.error_code == failures.DOWNLOAD_ROOT_MISSING:
                    job.error_code = ""
                    job.error_text = ""
                    if job.state == ATTENTION:
                        job.state = QUEUED
                    cleared_missing = True
                try:
                    alive = worker.restore(job)
                except Exception as exc:
                    _log(
                        f"could not restore a {job.kind} download: {type(exc).__name__}"  # i18n-ignore: for the log
                    )
                    alive = False
                if not alive:
                    self._store.delete(job.id)
                    continue
                if job.kind == BROWSER_KIND:
                    self._take_progress(job, worker.snapshot(job), now)
                    self._jobs[job.id] = job
                    continue
                if job.state != READY and self._restored_done(job, now):
                    # Finished after the last tick saved the row (the torrent
                    # supervisor saves its own finish): ready, not restarted.
                    self._jobs[job.id] = job
                    self._finish(job, now)
                    continue
                before = (job.state, job.reason)
                if job.state in (RUNNING, HELD):
                    job.state, job.reason = QUEUED, ""
                    restarted.append(job)
                elif job.state == PREPARING or self._transient_attention(job):
                    job.state, job.reason = QUEUED, ""
                elif job.state == PAUSED and job.reason == REASON_PREPARING:
                    job.reason = ""
                self._jobs[job.id] = job
                # Save only a change: a save sets `updated_at`, and an untouched
                # failed host job must still age out after 30 days.
                if cleared_missing:
                    self._save(job, "state", "reason", "error_code", "error_text")
                elif (job.state, job.reason) != before:
                    self._save(job, "state", "reason")
            claimed = set(self._jobs)
            adopted: list[QueueJob] = []
            for worker in self._workers.values():
                try:
                    adopted.extend(worker.unclaimed(claimed))
                except Exception as exc:
                    _log(
                        f"could not adopt {worker.kind} downloads: {type(exc).__name__}"  # i18n-ignore: for the log
                    )
            adopted.sort(key=lambda job: job.created_at)
            last = max((job.position for job in self._jobs.values()), default=-1)
            for job in adopted:
                if job.id in self._jobs:
                    continue
                last += 1
                job.position = last
                job.updated_at = now
                was_running = job.state == RUNNING
                if was_running:
                    job.state = QUEUED
                self._store.insert(job.row())
                self._jobs[job.id] = job
                if was_running:
                    restarted.append(job)
            restarted.sort(key=lambda job: (job.position, job.created_at))
            self._move_to_top_of_waiting(restarted)
            self._apply_shares()
            # Check the holds before the first start: no job may start on battery
            # or while a game runs. A job that ran or was held stays held.
            self._evaluate_holds()
            if self._hold_active():
                for job in restarted:
                    self._set_state(job, HELD, self._hold)
            self._fill_slots(self._clock())
            self._ensure_thread()


@final
class QueueStore:
    """The `download_jobs` table; failures are logged, never raised into the queue."""

    def list(self) -> list[dict[str, object]]:
        from core import database

        try:
            return database.list_download_jobs()
        except (OSError, sqlite3.Error) as exc:
            _log(
                f"could not read the download queue: {type(exc).__name__}"
            )  # i18n-ignore: for the log
            return []

    def insert(self, row: Mapping[str, object]) -> None:
        from core import database

        try:
            database.insert_download_job(row)
        except (OSError, sqlite3.Error) as exc:
            _log(
                f"could not save a download: {type(exc).__name__}"
            )  # i18n-ignore: for the log

    def update(self, job_id: str, values: Mapping[str, object]) -> None:
        from core import database

        try:
            _ = database.update_download_job(job_id, values)
        except (OSError, sqlite3.Error) as exc:
            _log(
                f"could not save a download: {type(exc).__name__}"
            )  # i18n-ignore: for the log

    def reorder(self, job_ids: list[str]) -> None:
        from core import database

        try:
            database.reorder_download_jobs(job_ids)
        except (OSError, sqlite3.Error) as exc:
            _log(
                f"could not save the download order: {type(exc).__name__}"
            )  # i18n-ignore: for the log

    def delete(self, job_id: str) -> None:
        from core import database

        try:
            _ = database.delete_download_job(job_id)
        except (OSError, sqlite3.Error) as exc:
            _log(
                f"could not remove a download: {type(exc).__name__}"
            )  # i18n-ignore: for the log


_PUBLIC_SOURCE_KEYS = (
    "site",
    "label",
    "section",
    "platform",
    "host",
    "part",
    "rpdl_id",
    "archive_password",
    "purpose",
    GAME_PART_KEY,
    GAME_PART_CURRENT_KEY,
)


def _public_source(job: QueueJob) -> dict[str, object]:
    from core.sources.registry import shown_build_label

    source = {key: job.source[key] for key in _PUBLIC_SOURCE_KEYS if key in job.source}
    if label := source.get("label"):
        source["label"] = shown_build_label(source.get("site"), str(label))
    return source


def _free_space_for_root(root: Path) -> int:
    from core.downloads.transfer import staging_dir

    if roots.is_default_root(root):
        return shutil.disk_usage(staging_dir()).free
    if not roots.is_available(root):
        raise FileNotFoundError(str(root))
    return shutil.disk_usage(root).free


def _staging_free_space() -> int:
    return _free_space_for_root(roots.current_root())


def _resolved(path: str) -> Path | None:
    if not path:
        return None
    try:
        return Path(path).resolve()
    except (OSError, RuntimeError):
        return None


def _int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return 0
    return 0


def _opt_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    return None


def _opt_float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None

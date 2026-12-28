# SPDX-License-Identifier: GPL-3.0-or-later
"""Workers for downloads the queue tracks.

`TorrentWorker` wraps `TorrentSupervisor`: a waiting torrent is a paused
torrent (design D4). `HostWorker` wraps `DownloadManager` (design D5, D6).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import cast, final

from core.downloads import failures, roots
from core.downloads.queue import (
    ATTENTION,
    BROWSER_KIND,
    PAUSED,
    PHASE_DONE,
    PHASE_FAILED,
    PHASE_IDLE,
    PHASE_NEEDS_USER,
    PHASE_PREPARED,
    PHASE_PREPARING,
    PHASE_RUNNING,
    PHASE_STOPPED,
    READY,
    RUNNING,
    QueueJob,
    WorkerState,
    is_mod_job,
)
from core.downloads.hosts import dlsite
from core.downloads.manager import (
    RESUMABLE_HOSTS,
    STALE_ARCHIVE_SECONDS,
    DownloadManager,
    Resolve,
)
from core.downloads.torrents import MSG_LOW_DISK, TorrentSupervisor
from core.downloads.transfer import DownloadError, delete_part
from core.messages import msg
from core.network_policy import has_explicit_scope

_TORRENT_DETAIL_KEYS = (
    "stage",
    "hint",
    "peers",
    "upload_speed",
    "ratio",
    "ratio_target",
    "seed_state",
    "seed_suspended",
    "seed_prompt_suppressed",
    "archive_path",
    "folder_path",
    "payload_kind",
    "installed",
    "restarting",
)


def _saved_part_names(job: QueueJob) -> list[str]:
    """The saved file names of a finished multi-part job (plain names only)."""
    raw = job.source.get("archive_parts")
    if not isinstance(raw, list):
        return []
    return [
        item
        for item in cast(list[object], raw)
        if isinstance(item, str) and item and Path(item).name == item
    ]


def _int(value: object) -> int:
    return (
        int(value)
        if isinstance(value, (int, float)) and not isinstance(value, bool)
        else 0
    )


def _float(value: object) -> float:
    return (
        float(value)
        if isinstance(value, (int, float)) and not isinstance(value, bool)
        else 0.0
    )


@final
class BrowserWorker:
    """Track an archive downloaded outside wLib without taking ownership of it."""

    kind = BROWSER_KIND

    def prepare(self, job: QueueJob, context: object) -> None:
        _ = job, context

    def start(self, job: QueueJob) -> None:
        _ = job

    def stop(self, job: QueueJob) -> None:
        _ = job

    def remove(self, job: QueueJob, *, keep_partial: bool = False) -> None:
        _ = job, keep_partial

    def forget(self, job: QueueJob) -> None:
        _ = job

    def snapshot(self, job: QueueJob) -> WorkerState:
        source = job.source
        if path := str(source.get("found_path") or ""):
            size = _int(source.get("found_size"))
            return WorkerState(
                PHASE_DONE,
                bytes_done=size,
                bytes_total=size,
                can_continue=False,
                details={"archive_path": path, "browser_file": True},
            )
        if path := str(source.get("asked_path") or ""):
            return WorkerState(
                PHASE_NEEDS_USER,
                can_continue=False,
                details={"stage": "ask", "candidate": Path(path).name},
            )
        if source.get("expired"):
            return WorkerState(
                PHASE_FAILED,
                error=msg("downloads.message.no_file_found_after_7_days"),
                can_continue=False,
            )
        return WorkerState(
            PHASE_NEEDS_USER,
            can_continue=False,
            details={
                "stage": "waiting_file",
                "detection_disabled": source.get("detection_disabled") is True,
            },
        )

    def restore(self, job: QueueJob) -> bool:
        _ = job
        return True

    def unclaimed(self, claimed: set[str]) -> list[QueueJob]:
        _ = claimed
        return []

    def set_speed_share(self, kib: int, limited: bool) -> None:
        _ = kib, limited

    def cleanup(self, jobs: list[QueueJob]) -> None:
        _ = jobs


@dataclass
class TorrentContext:
    """What `prepare` needs for a new torrent job: the `.torrent` fetch."""

    fetch: Callable[[], bytes]


@final
class TorrentWorker:
    kind = "torrent"

    def __init__(
        self,
        supervisor: Callable[[], TorrentSupervisor],
        fetch_for: Callable[[int], Callable[[], bytes]] | None = None,
    ) -> None:
        self._supervisor = supervisor
        # Builds the `.torrent` fetch for an RPDL id after a restart or a retry.
        self._fetch_for = fetch_for

    def _snapshot(self, job_id: str) -> dict[str, object] | None:
        return self._supervisor().status_for(job_id)

    def _rpdl_id(self, job: QueueJob) -> int:
        return _int(job.source.get("rpdl_id"))

    def _root(self, job: QueueJob) -> Path:
        return roots.job_root(job.source)

    def prepare(self, job: QueueJob, context: object) -> None:
        root = self._root(job)
        if not roots.is_available(root):
            raise DownloadError(roots.MSG_ROOT_MISSING)
        fetch = context.fetch if isinstance(context, TorrentContext) else None
        if fetch is None:
            if self._fetch_for is None:
                raise DownloadError(
                    msg("downloads.message.torrent_downloads_unavailable_in_build")
                )
            fetch = self._fetch_for(self._rpdl_id(job))
        extra_root = (
            {"root": root}
            if roots.root_identity(root) != roots.root_identity(roots.current_root())
            else {}
        )
        _ = self._supervisor().start(
            job.game_id,
            job.title,
            job.version,
            self._rpdl_id(job),
            fetch,
            paused=True,
            job_id=job.id,
            allow_network_once=has_explicit_scope(),
            **extra_root,
        )

    def start(self, job: QueueJob) -> None:
        allow_once = has_explicit_scope()
        root = self._root(job)
        if not roots.is_available(root):
            raise DownloadError(roots.MSG_ROOT_MISSING)
        supervisor = self._supervisor()
        snapshot = self._snapshot(job.id)
        if (
            snapshot is not None
            and snapshot.get("stage") == "failed"
            and not snapshot.get("info_hash")
        ):
            # The `.torrent` never arrived: fetch it again.
            _ = supervisor.cancel(job.id)
            snapshot = None
        if snapshot is None or snapshot.get("stage") == "cancelled":
            if self._fetch_for is None:
                raise DownloadError(
                    msg("downloads.message.torrent_downloads_unavailable_in_build")
                )
            extra_root = (
                {"root": root}
                if roots.root_identity(root)
                != roots.root_identity(roots.current_root())
                else {}
            )
            _ = supervisor.start(
                job.game_id,
                job.title,
                job.version,
                self._rpdl_id(job),
                self._fetch_for(self._rpdl_id(job)),
                paused=False,
                job_id=job.id,
                allow_network_once=allow_once,
                **extra_root,
            )
            return
        if snapshot.get("stage") == "fetching":
            # Prepared paused, or paused during the fetch: it moves data
            # once the `.torrent` arrives.
            _ = supervisor.resume(job.id, allow_network_once=allow_once)
            return
        if snapshot.get("stage") == "done":
            # A finished torrent has nothing to resume: the next tick reads
            # its "done" stage and makes the job ready.
            return
        if not supervisor.resume(job.id, allow_network_once=allow_once):
            refreshed = self._snapshot(job.id) or {}
            # "done": it finished between the snapshot and the resume.
            if refreshed.get("stage") not in ("downloading", "done"):
                raise DownloadError(str(refreshed.get("error") or "") or MSG_LOW_DISK)

    def stop(self, job: QueueJob) -> None:
        _ = self._supervisor().pause(job.id)

    def remove(self, job: QueueJob, *, keep_partial: bool = False) -> None:
        del keep_partial  # Torrent data is the torrent's; cancel decides.
        supervisor = self._supervisor()
        snapshot = self._snapshot(job.id)
        if snapshot is None:
            return
        # One supervisor call picks between cancelling and discarding under its
        # lock: a torrent that finishes just now must not be left behind.
        # A seeding torrent keeps its files; it leaves with "Stop seeding".
        _ = supervisor.remove(job.id)

    def forget(self, job: QueueJob) -> None:
        # The job's root is not available: its folder and state stay on that drive.
        del job

    def snapshot(self, job: QueueJob) -> WorkerState:
        snapshot = self._snapshot(job.id)
        if snapshot is None:
            if job.state == READY:
                return WorkerState(PHASE_DONE)
            return WorkerState(
                PHASE_IDLE, bytes_done=job.bytes_done, bytes_total=job.bytes_total
            )
        info_hash = str(snapshot.get("info_hash") or "")
        if info_hash and job.source.get("info_hash") != info_hash:
            job.source["info_hash"] = info_hash
        staging_root = str(snapshot.get("staging_root") or "")
        if staging_root and not job.source.get("staging_root"):
            job.source["staging_root"] = staging_root
        details = {
            key: snapshot.get(key) for key in _TORRENT_DETAIL_KEYS if key in snapshot
        }
        total = snapshot.get("total")
        state = WorkerState(
            bytes_done=_int(snapshot.get("bytes")),
            bytes_total=_int(total)
            if isinstance(total, (int, float)) and total
            else None,
            speed=float(_int(snapshot.get("speed"))),
            can_continue=True,
            details=details,
        )
        stage = snapshot.get("stage")
        if stage == "fetching":
            state.phase = PHASE_PREPARING
        elif stage == "downloading":
            state.phase = PHASE_RUNNING
        elif stage == "paused":
            if snapshot.get("auto_paused"):
                state.phase = PHASE_FAILED
                state.error = str(snapshot.get("error") or MSG_LOW_DISK)
            else:
                state.phase = PHASE_STOPPED if job.state == RUNNING else PHASE_PREPARED
        elif stage == "done":
            state.phase = PHASE_DONE
        elif stage == "failed":
            state.phase = PHASE_FAILED
            state.error = str(
                snapshot.get("error")
                or msg("downloads.message.torrent_download_failed")
            )
        else:
            state.phase = PHASE_STOPPED
        return state

    def restore(self, job: QueueJob) -> bool:
        if not roots.is_available(self._root(job)):
            return True
        if self._snapshot(job.id) is not None:
            return True
        # A torrent whose `.torrent` never arrived has no folder; it fetches
        # again at its turn. One that had a folder lost its data.
        return (
            not job.source.get("info_hash")
            and self._rpdl_id(job) > 0
            and job.state != READY
        )

    def unclaimed(self, claimed: set[str]) -> list[QueueJob]:
        adopted: list[QueueJob] = []
        for snapshot in self._supervisor().status():
            job_id = str(snapshot.get("job_id") or "")
            if not job_id or job_id in claimed or snapshot.get("queue_removed"):
                continue
            stage = snapshot.get("stage")
            error = str(snapshot.get("error") or "")
            if stage == "paused":
                state = PAUSED if snapshot.get("loaded_paused") else RUNNING
            elif stage == "downloading":
                state = RUNNING
            elif stage == "failed":
                state = ATTENTION
            elif stage == "done" and not snapshot.get("installed"):
                state = READY
            else:
                continue
            total = snapshot.get("total")
            source: dict[str, object] = {
                "rpdl_id": _int(snapshot.get("rpdl_id")),
                "info_hash": str(snapshot.get("info_hash") or ""),
            }
            staging_root = str(snapshot.get("staging_root") or "")
            if staging_root:
                source["staging_root"] = staging_root
            job = QueueJob(
                id=job_id,
                kind=self.kind,
                game_id=_int(snapshot.get("game_id")),
                title=str(snapshot.get("title") or ""),
                version=str(snapshot.get("version") or ""),
                state=state,
                source=source,
                bytes_done=_int(snapshot.get("bytes")),
                bytes_total=_int(total)
                if isinstance(total, (int, float)) and total
                else None,
                created_at=float(_int(snapshot.get("created"))),
            )
            if state == ATTENTION:
                job.error_code, job.error_text = failures.classify(error), error
            adopted.append(job)
        return adopted

    def set_speed_share(self, kib: int, limited: bool) -> None:
        # libtorrent reads 0 as unlimited; a side with no share gets the smallest limit.
        self._supervisor().set_download_limit(max(kib, 1) if limited else 0)

    def cleanup(self, jobs: list[QueueJob]) -> None:
        # The supervisor cleans its own folders at startup (`TorrentSupervisor.cleanup`).
        del jobs


# A failure that says the held address is no good: the next start reads the thread again.
_LINK_FAILURES = frozenset(
    {
        failures.REMOVED,
        failures.CHECK_TIMEOUT,
        failures.EXTENSION,
        failures.NEEDS_BROWSER,
        failures.PERMISSION,
        failures.MIRROR_GONE,
        failures.CHALLENGE,
        failures.INVALID,
        failures.SIGN_IN,
    }
)

_HOST_PHASES = {
    "idle": PHASE_IDLE,
    "preparing": PHASE_PREPARING,
    "needs_user": PHASE_NEEDS_USER,
    "prepared": PHASE_PREPARED,
    "running": PHASE_RUNNING,
    "stopped": PHASE_STOPPED,
    "done": PHASE_DONE,
    "failed": PHASE_FAILED,
}


@dataclass
class HostContext:
    """What `prepare` needs for a new file-host job; kept in memory only."""

    resolve: Resolve


@final
class HostWorker:
    kind = "host"

    def __init__(
        self,
        manager: DownloadManager,
        relink: Callable[[QueueJob, bool], Resolve] | None = None,
    ) -> None:
        self._manager = manager
        # Reads the thread again and returns a resolve for the saved build and mirror.
        self._relink = relink
        # The partial file each job continues from, keyed by (root_identity, part).
        # Jobs for the same host file in the same root share one, so removing
        # one job keeps it for the others.
        self._parts: dict[str, tuple[str, str]] = {}
        self._parts_lock = threading.Lock()

    def _root(self, job: QueueJob) -> Path:
        return roots.job_root(job.source)

    def _note_part(self, job_id: str, root: Path, part: str) -> None:
        with self._parts_lock:
            if part:
                self._parts[job_id] = (roots.root_identity(root), part)
            else:
                _ = self._parts.pop(job_id, None)

    def _finish_part(self, job_id: str, root: Path) -> None:
        """Drop a finished job's partial file.

        It became the archive, except when the job wrote a file of its own
        because another download had this one. When that download was removed
        and no other job continues from the file, it is of no use.
        """
        with self._parts_lock:
            _, part = self._parts.pop(job_id, ("", ""))
        if part and roots.is_available(root) and not self._part_shared(root, part):
            # Refused while another job writes the file.
            _ = delete_part(part, directory=root)

    def _part_shared(self, root: Path, part: str) -> bool:
        """Whether another job continues from this partial file."""
        with self._parts_lock:
            return (roots.root_identity(root), part) in self._parts.values()

    @staticmethod
    def _part_name(job: QueueJob, snapshot: dict[str, object]) -> str:
        return str(snapshot.get("part_name") or job.source.get("part_file") or "")

    def _host(self, job: QueueJob) -> str:
        return str(job.source.get("host") or "")

    def _ensure(self, job: QueueJob) -> None:
        self._manager.add(
            job.id,
            job.game_id,
            self._host(job),
            directory=self._root(job),
            mod=is_mod_job(job),
        )

    def _lazy_relink(self, job: QueueJob, user_action: bool) -> Resolve | None:
        relink = self._relink
        if relink is None:
            return None

        def resolve(
            progress: Callable[[str], None], cancel: threading.Event
        ) -> dict[str, object]:
            # Runs in the job's thread: reading the thread may wait for the browser.
            return relink(job, user_action)(progress, cancel)

        return resolve

    def prepare(self, job: QueueJob, context: object) -> None:
        user_action = job.user_action
        job.user_action = False
        if not roots.is_available(self._root(job)):
            raise DownloadError(roots.MSG_ROOT_MISSING)
        self._ensure(job)
        if isinstance(context, HostContext):
            self._manager.prepare(job.id, context.resolve)
            return
        relink = self._lazy_relink(job, user_action)
        if relink is None:
            raise DownloadError(msg("downloads.message.download_link_unavailable"))
        self._manager.prepare(job.id, relink)

    def start(self, job: QueueJob) -> None:
        user_action = job.user_action
        job.user_action = False
        if not roots.is_available(self._root(job)):
            raise DownloadError(roots.MSG_ROOT_MISSING)
        self._ensure(job)
        if job.previous_error in _LINK_FAILURES:
            self._manager.drop_address(job.id)
            _ = job.source.pop("address", None)
        elif not self._manager.has_address(job.id):
            address = job.source.get("address")
            if address is not None and (
                not isinstance(address, str)
                or not self._manager.restore_address(job.id, address)
            ):
                _ = job.source.pop("address", None)
        resolve = (
            None
            if self._manager.has_address(job.id)
            else self._lazy_relink(job, user_action)
        )
        self._manager.run(job.id, resolve)

    def stop(self, job: QueueJob) -> None:
        _ = self._manager.pause(job.id)

    def remove(self, job: QueueJob, *, keep_partial: bool = False) -> None:
        root = self._root(job)
        if self._host(job) == dlsite.HOST:
            # The files carry the ID of this job: no other job can continue them.
            keep_partial = False
        ready = job.state == READY

        def delete_files(snapshot: dict[str, object]) -> None:
            if not roots.is_available(root):
                return
            part = self._part_name(job, snapshot)
            if part and not keep_partial and not self._part_shared(root, part):
                # Refused while another job writes the file.
                _ = delete_part(part, directory=root)
            archive = str(snapshot.get("archive_path") or "")
            if not ready:
                self._manager.delete_job_files(job.id, directory=root)
                if archive and not keep_partial:
                    # The transfer ended before the queue saw it.
                    _ = self._manager.delete_archive(archive, directory=root)
                return
            if not archive and job.source.get("archive"):
                archive = str(root / str(job.source.get("archive")))
            if not archive:
                return
            _ = self._manager.delete_archive(archive, directory=root)
            for name in _saved_part_names(job):
                if name != Path(archive).name:
                    _ = self._manager.delete_archive(str(root / name), directory=root)

        with self._parts_lock:
            _ = self._parts.pop(job.id, None)
        part = self._part_name(job, self._manager.snapshot(job.id) or {})
        # A cancelled transfer deletes its own partial file, also one that a
        # paused job for the same host file continues from: keep that one.
        shared = bool(part) and self._part_shared(root, part)
        # What a running transfer still holds goes when it has ended.
        delete_files(
            self._manager.forget(
                job.id, keep_partial=keep_partial or shared, ended=delete_files
            )
        )

    def forget(self, job: QueueJob) -> None:
        # The job's root is not available: drop only what is kept in memory.
        with self._parts_lock:
            _ = self._parts.pop(job.id, None)
        _ = self._manager.forget(job.id, keep_partial=True)

    def snapshot(self, job: QueueJob) -> WorkerState:
        root = self._root(job)
        snapshot, address = self._manager.snapshot_for_queue(job.id)
        if snapshot is None:
            return WorkerState(
                PHASE_IDLE,
                bytes_done=job.bytes_done,
                bytes_total=job.bytes_total,
                can_continue=self._host(job) in RESUMABLE_HOSTS,
            )
        part = str(snapshot.get("part_name") or "")
        if part and job.source.get("part_file") != part:
            job.source["part_file"] = part
        archive = str(snapshot.get("archive_path") or "")
        if archive and job.source.get("archive") != Path(archive).name:
            job.source["archive"] = Path(archive).name
        # A DLsite purchase in several files: every published part, by name.
        raw_parts = snapshot.get("archive_parts")
        part_names = (
            [Path(str(item)).name for item in cast(list[object], raw_parts)]
            if isinstance(raw_parts, list) and len(cast(list[object], raw_parts)) > 1
            else []
        )
        if part_names and job.source.get("archive_parts") != part_names:
            job.source["archive_parts"] = part_names
        total = snapshot.get("total")
        phase = _HOST_PHASES.get(str(snapshot.get("outcome") or ""), PHASE_IDLE)
        error = str(snapshot.get("error") or "")
        if (
            phase == PHASE_FAILED
            and (code := failures.classify(error)) in _LINK_FAILURES
        ):
            had_address = bool(address or job.source.get("address"))
            _ = job.source.pop("address", None)
            if (
                code == failures.REMOVED
                and had_address
                and job.source.get("f95_handoff") is True
            ):
                error = failures.MSG_NEEDS_BROWSER
        elif address:
            job.source["address"] = address
        if phase == PHASE_DONE:
            self._finish_part(job.id, root)
        else:
            self._note_part(job.id, root, str(job.source.get("part_file") or ""))
        return WorkerState(
            phase=phase,
            error=error,
            bytes_done=_int(snapshot.get("bytes")),
            bytes_total=_int(total) if isinstance(total, int) and total > 0 else None,
            speed=_float(snapshot.get("speed")),
            can_continue=bool(snapshot.get("can_continue")),
            details={
                "stage": snapshot.get("stage"),
                "host": self._host(job),
                "archive_path": archive,
            },
        )

    def restore(self, job: QueueJob) -> bool:
        root = self._root(job)
        if not roots.is_available(root):
            return True
        if job.state == READY:
            name = str(job.source.get("archive") or "")
            path = root / name if name else None
            if path is None or not path.is_file():
                return False
            self._manager.restore_finished(
                job.id, job.game_id, self._host(job), str(path), directory=root
            )
            return True
        self._ensure(job)
        self._note_part(job.id, root, str(job.source.get("part_file") or ""))
        return True

    def unclaimed(self, claimed: set[str]) -> list[QueueJob]:
        del claimed  # File-host jobs exist only as queue rows.
        return []

    def set_speed_share(self, kib: int, limited: bool) -> None:
        if not limited:
            self._manager.set_rate(0)
            return
        # 0 means unlimited to the token bucket; a side with no share gets
        # 1 byte/s, so the shares still add up to the limit.
        self._manager.set_rate(kib * 1024 if kib > 0 else 1)

    def cleanup(self, jobs: list[QueueJob]) -> None:
        keep = [
            str(job.source.get("part_file") or "") for job in jobs if job.state != READY
        ]
        # The files of one download age together: a part that finished before a
        # long pause is as new as the download it belongs to.
        recent = time.time() - STALE_ARCHIVE_SECONDS
        keep_jobs = [
            job.id
            for job in jobs
            if job.state != READY or (job.finished_at or 0.0) >= recent
        ]
        self._manager.cleanup([name for name in keep if name], keep_jobs=keep_jobs)

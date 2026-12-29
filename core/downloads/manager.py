# SPDX-License-Identifier: GPL-3.0-or-later
"""File-host download jobs and the staging lifecycle.

A job has two steps (design D5): **resolve** turns the chosen mirror into a
file-host address and runs when the download is added (serialized by one
lock, because it may need the user in the browser); **transfer** moves the
data and runs only when the download queue gives the job a slot. The queue
can keep resolved Pixeldrain and MEGA addresses. A job can pause: the
transfer stops with `DownloadPaused` and keeps a partial file the host can
continue from.
"""

from __future__ import annotations

import errno
import shutil
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from os.path import expanduser
from pathlib import Path
from typing import cast, final
from urllib.parse import urlsplit

from core import extension_bridge
from core.archive_formats import archive_suffix, single_file_suffix
from core.downloads import roots
from core.downloads.hosts import buzzheavier, mega, pixeldrain
from core.downloads.pacing import SpeedLimiter, host_limiter
from core.downloads.transfer import (
    DownloadError,
    DownloadPaused,
    FileInfo,
    delete_part,
    file_type_problem,
    resume_part_name,
    safe_download_name,
    transfer,
)
from core.messages import msg

Resolve = Callable[[Callable[[str], None], threading.Event], dict[str, object]]


def job_file_prefix(job_id: str) -> str:
    """How the finished files of a download in several files start (DLsite).

    The job's ID is unique, so no other download has a file with this start.
    """
    return f"{job_id}-"


MEGA_HOSTS = ("mega.nz", "www.mega.nz", "mega.co.nz", "www.mega.co.nz")
# Hosts that can continue a file from a byte position.
RESUMABLE_HOSTS = ("pixeldrain", "buzzheavier", "dlsite")
SPEED_WINDOW_SECONDS = 3.0
STALE_ARCHIVE_SECONDS = 7 * 86400

# Outcomes (what the queue reads)
IDLE = "idle"
PREPARING = "preparing"
NEEDS_USER = "needs_user"
PREPARED = "prepared"
RUNNING = "running"
STOPPED = "stopped"
DONE = "done"
FAILED = "failed"


def _resolve_failure(error: str) -> str:
    """Turn an extension or bridge resolve error into a user-facing cause."""
    lower = error.lower()
    if "time" in lower:
        return msg("downloads.message.resolving_link_timed_out")
    if "disconnect" in lower:
        return msg("downloads.message.browser_extension_disconnected")
    if lower == "cancelled":
        return msg("downloads.message.browser_window_closed_before_link_resolved")
    return msg(
        "downloads.message.could_not_resolve_link",
        reason=error or msg("common.message.unknown_error"),
    )


def _valid_user_agent(value: object) -> str:
    if (
        isinstance(value, str)
        and 1 <= len(value) <= 512
        and all(0x20 <= ord(ch) <= 0x7E for ch in value)
    ):
        return value
    return ""


def _keep_address(host: str, address: str) -> bool:
    if host == "mega":
        return mega.matches(address)
    if host == "pixeldrain":
        try:
            return pixeldrain.is_file_link(address)
        except ValueError:
            return False
    return False


def _failure_text(exc: BaseException) -> str:
    if isinstance(exc, DownloadError):
        return str(exc)
    if isinstance(exc, OSError) and exc.errno in (
        errno.ENOSPC,
        getattr(errno, "EDQUOT", -1),
    ):
        return msg("downloads.message.not_enough_disk_space_for_download")
    return msg("common.message.network_error")


@final
class _Signals:
    """Stop signals for one run of a job; a new run gets new ones."""

    def __init__(self) -> None:
        self.cancel = threading.Event()
        self.pause = threading.Event()
        # Set together with `cancel` or `pause`; wakes any wait in the transfer.
        self.interrupt = threading.Event()


@final
class _Job:
    def __init__(
        self,
        job_id: str,
        game_id: int,
        host: str,
        directory: Path | None = None,
        mod: bool = False,
    ) -> None:
        self.id = job_id
        # A mod must be an archive; a game can also be one launch file.
        self.mod = mod
        self.game_id = game_id
        self.host = host
        self.directory: Path | None = directory
        self.outcome = IDLE
        self.stage = "waiting"
        self.bytes = 0
        self.total: int | None = None
        self.speed = 0.0
        self.error = ""
        self.archive_path = ""
        self.part_name = ""
        self.can_continue = host in RESUMABLE_HOSTS
        # The queue may save the file-host address. The browser headers stay in memory.
        self.url = ""
        self.share_url = ""
        self.user_agent = ""
        # A DLsite purchase: the URL of each of its files, read at each start.
        self.parts: list[str] = []
        self.workno = ""
        # The published files of a finished multi-part job, first part first.
        self.archive_parts: list[str] = []
        self.signals = _Signals()
        self.thread: threading.Thread | None = None
        self.samples: deque[tuple[float, int]] = deque()

    def snapshot(self) -> dict[str, object]:
        return {
            "job_id": self.id,
            "game_id": self.game_id,
            "kind": "host",
            "host": self.host,
            "outcome": self.outcome,
            "stage": self.stage,
            "bytes": self.bytes,
            "total": self.total,
            "speed": self.speed,
            "error": self.error,
            "archive_path": self.archive_path,
            "part_name": self.part_name,
            "can_continue": self.can_continue,
            "resolved": bool(self.url),
            "archive_parts": list(self.archive_parts),
        }


@final
class DownloadManager:
    def __init__(self, limiter: SpeedLimiter | None = None) -> None:
        self._lock = threading.RLock()
        self._resolve_lock = threading.Lock()
        self._limiter = limiter or host_limiter
        self._jobs: dict[str, _Job] = {}
        self._open_archives: set[Path] = set()

    # --- jobs -------------------------------------------------------------

    def add(
        self,
        job_id: str,
        game_id: int,
        host: str,
        *,
        directory: Path | None = None,
        mod: bool = False,
    ) -> None:
        """Create the in-memory record for a queue job (idempotent)."""
        with self._lock:
            existing = self._jobs.get(job_id)
            if existing is None:
                self._jobs[job_id] = _Job(
                    job_id, game_id, host, directory=directory, mod=mod
                )
            elif directory is not None:
                existing.directory = directory

    def prepare(self, job_id: str, resolve: Resolve) -> None:
        """Resolve the link now, outside any slot."""
        job = self._job(job_id)
        with self._lock:
            job.outcome, job.stage, job.error = PREPARING, "resolving", ""
        self._spawn(job, lambda signals: self._prepare(job, resolve, signals))

    def run(self, job_id: str, resolve: Resolve | None = None) -> None:
        """Transfer the file; resolves first with `resolve` when no address is held."""
        job = self._job(job_id)
        with self._lock:
            job.outcome, job.error = RUNNING, ""
            job.stage = "downloading" if job.url else "resolving"
        self._spawn(job, lambda signals: self._run(job, resolve, signals))

    def pause(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.outcome not in (RUNNING, NEEDS_USER, PREPARING):
                return False
            job.signals.pause.set()
            job.signals.interrupt.set()
            return True

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            job.signals.cancel.set()
            job.signals.interrupt.set()
            return True

    def forget(
        self,
        job_id: str,
        *,
        keep_partial: bool = False,
        ended: Callable[[dict[str, object]], None] | None = None,
    ) -> dict[str, object]:
        """Drop a job, stop its thread and return its last snapshot.

        `keep_partial` also sets pause: the transfer checks pause before
        cancel, so it keeps a resumable partial file. Cancel still ends a
        resolve or a probe at once. A thread that still runs can take a while
        to stop (a slow read), and can keep or publish a file: `ended` gets the
        last snapshot after it, on a thread of its own.
        """
        with self._lock:
            job = self._jobs.pop(job_id, None)
            if job is None:
                return {}
            if keep_partial:
                job.signals.pause.set()
            job.signals.cancel.set()
            job.signals.interrupt.set()
            thread = job.thread
            running = thread is not None and thread.is_alive()
            snapshot = job.snapshot()
        if running and thread is not None and ended is not None:

            def wait() -> None:
                thread.join()
                with self._lock:
                    last = job.snapshot()
                ended(last)

            threading.Thread(target=wait, daemon=True).start()
        return snapshot

    def restore_finished(
        self,
        job_id: str,
        game_id: int,
        host: str,
        archive_path: str,
        *,
        directory: Path | None = None,
    ) -> None:
        """Re-create a finished job after a restart, so its archive can be installed."""
        resolved_dir = directory or (
            Path(archive_path).parent if archive_path else None
        )
        with self._lock:
            job = self._jobs.setdefault(
                job_id, _Job(job_id, game_id, host, directory=resolved_dir)
            )
            if resolved_dir is not None:
                job.directory = resolved_dir
            job.outcome, job.stage, job.archive_path = DONE, "done", archive_path

    def set_rate(self, bytes_per_second: float) -> None:
        """The host side's share of the shared speed limit; 0 is unlimited."""
        self._limiter.set_rate(bytes_per_second)

    def snapshot(self, job_id: str) -> dict[str, object] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.snapshot() if job is not None else None

    def snapshot_for_queue(self, job_id: str) -> tuple[dict[str, object] | None, str]:
        """Return the status and, separately, an address the queue may save."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None, ""
            address = job.url if _keep_address(job.host, job.url) else ""
            return job.snapshot(), address

    def restore_address(self, job_id: str, address: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or not _keep_address(job.host, address):
                return False
            if not job.url:
                job.url = address
            return True

    def has_address(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            return job is not None and bool(job.url)

    def drop_address(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job.url = job.share_url = job.user_agent = ""
                job.parts = []

    def busy(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            return job is not None and job.thread is not None and job.thread.is_alive()

    def _job(self, job_id: str) -> _Job:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise DownloadError(msg("downloads.message.no_such_download"))
            return job

    def _spawn(self, job: _Job, work: Callable[[_Signals], None]) -> None:
        from core.network_policy import explicit_network_scope, has_explicit_scope

        permitted = has_explicit_scope()
        with self._lock:
            previous = job.thread
            if previous is not None:
                # The earlier run must stop before this one starts.
                job.signals.pause.set()
                job.signals.interrupt.set()
            signals = _Signals()
            job.signals = signals

            def target() -> None:
                # A paused transfer may still be closing its stream; never
                # run two transfers of one job (they would share a part file).
                if previous is not None:
                    previous.join()
                if permitted:
                    with explicit_network_scope():
                        work(signals)
                else:
                    work(signals)

            thread = threading.Thread(target=target, daemon=True)
            job.thread = thread
        thread.start()

    # --- resolve ----------------------------------------------------------

    def _resolve(self, job: _Job, resolve: Resolve, signals: _Signals) -> None:
        """Turn the mirror into an address held in memory. Raises DownloadError."""

        def update_stage(stage: str) -> None:
            if stage == "needs_user":
                with self._lock:
                    job.stage = "needs_user"
                    job.outcome = NEEDS_USER

        while not self._resolve_lock.acquire(timeout=0.1):
            if signals.cancel.is_set():
                raise DownloadError("cancelled")
            if signals.pause.is_set():
                raise DownloadPaused()
        try:
            if signals.cancel.is_set():
                raise DownloadError("cancelled")
            try:
                result = resolve(update_stage, signals.cancel)
            except extension_bridge.BridgeUnavailable as exc:
                if exc.reason == "extension_outdated":
                    raise DownloadError(
                        msg("downloads.message.update_wlib_extension_to_download")
                    ) from exc
                raise DownloadError(
                    msg("downloads.message.open_browser_with_up_to_date")
                ) from exc
            except extension_bridge.BridgeFailed as exc:
                if signals.cancel.is_set():
                    raise DownloadError("cancelled") from exc
                raise DownloadError(_resolve_failure(str(exc))) from exc
        finally:
            self._resolve_lock.release()
        if signals.cancel.is_set():
            raise DownloadError("cancelled")
        if result.get("needs_permission"):
            raise DownloadError(
                msg("downloads.message.enable_buzzheavier_downloads_in_wlib_extension")
            )
        if result.get("ok") is not True:
            raise DownloadError(_resolve_failure(str(result.get("error") or "")))
        url = result.get("url")
        if not isinstance(url, str) or not url:
            raise DownloadError(msg("downloads.message.file_invalid"))
        share = result.get("share_url")
        user_agent = _valid_user_agent(result.get("user_agent"))
        raw_parts = result.get("parts")
        parts = (
            [part for part in cast(list[object], raw_parts) if isinstance(part, str)]
            if isinstance(raw_parts, list)
            else []
        )
        workno = result.get("workno")
        with self._lock:
            job.url = url
            job.share_url = share if isinstance(share, str) else ""
            job.user_agent = user_agent
            job.parts = parts
            job.workno = workno if isinstance(workno, str) else ""

    def _prepare(self, job: _Job, resolve: Resolve, signals: _Signals) -> None:
        try:
            self._resolve(job, resolve, signals)
        except Exception as exc:
            self._end(job, exc, signals)
            return
        with self._lock:
            job.outcome, job.stage = PREPARED, "waiting"

    # --- transfer ---------------------------------------------------------

    def _probe(self, job: _Job, signals: _Signals) -> FileInfo:
        url = job.url
        user_agent = job.user_agent
        if pixeldrain.matches(url):
            return pixeldrain.probe(url, user_agent=user_agent)
        if urlsplit(url).hostname in MEGA_HOSTS:
            with self._lock:
                job.stage = "verifying"
            info = mega.probe(url, signals.cancel, user_agent=user_agent)
            with self._lock:
                job.stage = "downloading"
            return info
        if buzzheavier.matches(url):
            return buzzheavier.probe(url, job.share_url, user_agent=user_agent)
        raise DownloadError(msg("downloads.message.unsupported_host_open_in_browser"))

    def _run(self, job: _Job, resolve: Resolve | None, signals: _Signals) -> None:
        try:
            target_dir = job.directory or roots.current_root()
            if not roots.is_available(target_dir):
                raise DownloadError(roots.MSG_ROOT_MISSING)
            if not job.url:
                if resolve is None:
                    raise DownloadError(
                        msg("downloads.message.download_link_unavailable")
                    )
                self._resolve(job, resolve, signals)
                if signals.pause.is_set():
                    raise DownloadPaused()
                with self._lock:
                    if job.outcome == NEEDS_USER:
                        # The queue freed this job's slot for the browser
                        # check: wait for a new slot before moving data.
                        if job.signals is signals:
                            job.outcome, job.stage = PREPARED, "waiting"
                        return
                    job.outcome, job.stage = RUNNING, "downloading"
            if signals.pause.is_set():
                raise DownloadPaused()
            if job.host == "dlsite":
                path = self._run_parts(job, signals, target_dir)
                with self._lock:
                    job.archive_path = str(path)
                    if job.signals is signals:
                        job.outcome, job.stage, job.speed = DONE, "done", 0.0
                return
            info = self._probe(job, signals)
            part_name = resume_part_name(info)
            with self._lock:
                cancelled = signals.cancel.is_set()
                paused = signals.pause.is_set()
                if not cancelled and not paused:
                    job.part_name = part_name
                    job.can_continue = bool(part_name)
                    job.stage = "downloading"
                    job.samples.clear()
            if cancelled or paused:
                if info.close:
                    info.close()
                if cancelled:
                    # transfer() would delete the partial file of a cancelled
                    # job; it does not run now, so delete it here. Like
                    # transfer(), a pause (also set by forget(keep_partial=True))
                    # keeps it.
                    if not paused:
                        _ = delete_part(part_name, directory=target_dir)
                    raise DownloadError("cancelled")
                raise DownloadPaused()

            def progress(current: int, total: int | None) -> None:
                self._record_progress(job, current, total)

            def verify() -> None:
                with self._lock:
                    job.stage = "verifying"

            path = transfer(
                info,
                job.id,
                signals.cancel,
                progress,
                verify,
                directory=target_dir,
                pause=signals.pause,
                limiter=self._limiter,
                interrupt=signals.interrupt,
                allow_single_file=not job.mod,
            )
        except Exception as exc:
            self._end(job, exc, signals)
            return
        with self._lock:
            job.archive_path = str(path)
            if job.signals is signals:
                job.outcome, job.stage, job.speed = DONE, "done", 0.0

    def _record_progress(self, job: _Job, current: int, total: int | None) -> None:
        now = time.monotonic()
        with self._lock:
            job.bytes = current
            job.total = total
            job.samples.append((now, current))
            # Keep the sample just before the window: a slow download can have
            # none inside it, and its speed would read 0.
            while len(job.samples) > 1 and (
                now - job.samples[1][0] >= SPEED_WINDOW_SECONDS
            ):
                _ = job.samples.popleft()
            first_time, first_bytes = job.samples[0]
            job.speed = (
                (current - first_bytes) / max(now - first_time, 0.25)
                if len(job.samples) > 1
                else 0.0
            )

    def _run_parts(self, job: _Job, signals: _Signals, target_dir: Path) -> Path:
        """Download every file of a DLsite purchase, one after another (design D4).

        Each part's size is read first, for the disk check and the progress
        over all parts. Published and partial files belong to this job, so
        only an earlier run of the same job can supply completed parts or
        resumable bytes. Returns the first part.
        """
        from core.downloads.hosts import dlsite

        urls = list(job.parts) or ([job.url] if job.url else [])
        if not urls:
            raise DownloadError(msg("downloads.message.download_link_unavailable"))
        infos: list[FileInfo] = []
        for index, url in enumerate(urls):
            if signals.pause.is_set():
                raise DownloadPaused()
            if signals.cancel.is_set():
                raise DownloadError("cancelled")
            info = dlsite.probe(url, job.workno or "dlsite", index)
            # DLsite reuses names and fixed volume sizes across releases.
            # A common prefix keeps the volume set intact in the shared root.
            info.name = job_file_prefix(job.id) + safe_download_name(info.name)
            info.resume_key = f"{job.id}:{info.resume_key}"
            infos.append(info)
        # A work can be one program, but not a program among other files.
        single = len(infos) == 1 and not job.mod
        if len(infos) > 1 and any(
            file_type_problem(info.name, allow_single_file=False) for info in infos
        ):
            raise DownloadError(msg("downloads.file_type.separate_files"))
        sizes = [info.size for info in infos]
        total = sum(size for size in sizes if size is not None)
        known_total = total if all(size is not None for size in sizes) else None
        finished: dict[int, Path] = {}
        for index, info in enumerate(infos):
            existing = target_dir / safe_download_name(info.name)
            if (
                info.size is not None
                and existing.is_file()
                and existing.stat().st_size == info.size
            ):
                finished[index] = existing
        needed = 0
        for index, info in enumerate(infos):
            if index in finished or info.size is None:
                continue
            remaining = info.size
            part_name = resume_part_name(info)
            if part_name:
                partial = target_dir / part_name
                if partial.is_file():
                    offset = partial.stat().st_size
                    if offset <= info.size:
                        remaining -= offset
            needed += remaining
        if needed and shutil.disk_usage(target_dir).free < needed:
            raise DownloadError(
                msg("downloads.message.not_enough_disk_space_bytes", needed=needed)
            )
        with self._lock:
            job.samples.clear()
        done: int = sum(path.stat().st_size for path in finished.values())
        paths: list[Path] = []
        for index, info in enumerate(infos):
            if index in finished:
                paths.append(finished[index])
                continue
            before: int = done
            with self._lock:
                job.part_name = resume_part_name(info)
                job.stage = "downloading"

            def part_progress(
                current: int, _total: int | None, start: int = before
            ) -> None:
                self._record_progress(job, start + current, known_total)

            def part_verify() -> None:
                with self._lock:
                    job.stage = "verifying"

            path: Path = transfer(
                info,
                f"{job.id}-{index + 1}",
                signals.cancel,
                part_progress,
                part_verify,
                directory=target_dir,
                pause=signals.pause,
                limiter=self._limiter,
                interrupt=signals.interrupt,
                allow_single_file=single,
            )
            paths.append(path)
            done = before + path.stat().st_size
        with self._lock:
            job.part_name = ""
            job.archive_parts = [str(path) for path in paths]
        return paths[0]

    def _end(self, job: _Job, exc: BaseException, signals: _Signals) -> None:
        with self._lock:
            if job.signals is not signals:
                return  # A newer run owns the job now.
            job.speed = 0.0
            if signals.cancel.is_set() or str(exc) == "cancelled":
                job.outcome, job.stage, job.error = STOPPED, "cancelled", ""
            elif isinstance(exc, DownloadPaused) or signals.pause.is_set():
                job.outcome, job.stage, job.error = STOPPED, "paused", ""
            else:
                job.outcome, job.stage, job.error = FAILED, "failed", _failure_text(exc)

    # --- staging ----------------------------------------------------------

    def open_archives(self) -> set[Path]:
        """Resolved paths of archives currently held open by an install dialog."""
        with self._lock:
            return set(self._open_archives)

    def mark_open(self, path: str) -> None:
        with self._lock:
            self._open_archives.add(Path(path).resolve())

    def release(self, path: str) -> None:
        with self._lock:
            self._open_archives.discard(Path(expanduser(path)).resolve())

    def delete_archive(self, path: str, *, directory: Path | None = None) -> bool:
        """Delete a finished download's archive, when it is in a known root and not open."""
        if not path:
            return False
        try:
            target = Path(path).resolve()
            parent_id = roots.root_identity(target.parent)
            allowed = (
                [roots.root_identity(directory)]
                if directory is not None
                else [roots.root_identity(r) for r in roots.known_roots()]
            )
            if parent_id not in allowed:
                return False
            with self._lock:
                if target in self._open_archives:
                    return False
            target.unlink(missing_ok=True)
            return True
        except OSError:
            return False

    def delete_job_files(self, job_id: str, *, directory: Path) -> None:
        """Delete the finished files of a removed download in several files."""
        prefix = job_file_prefix(job_id)
        try:
            paths = [
                path
                for path in directory.iterdir()
                if path.name.startswith(prefix) and path.suffix != ".part"
            ]
        except OSError:
            return
        for path in paths:
            _ = self.delete_archive(str(path), directory=directory)

    def cleanup(
        self,
        keep_parts: Iterable[str] = (),
        *,
        keep_jobs: Iterable[str] = (),
        now: float | None = None,
    ) -> None:
        """Delete partial files no queued download can continue from, and old archives.

        Runs in every available known download root and skips missing roots.
        `keep_parts` names the partial files of waiting, paused or failed
        downloads. Completed archives and single game files older than 7 days go
        unless an install dialog holds them, or they are finished files of a
        download in several files whose ID is in `keep_jobs`. The torrent area
        (`<root>/torrents/`) is a folder and is never visited.
        """
        now = now if now is not None else time.time()
        keep = set(keep_parts)
        kept_prefixes = tuple(job_file_prefix(job_id) for job_id in keep_jobs)
        with self._lock:
            protected = set(self._open_archives)
            keep.update(job.part_name for job in self._jobs.values() if job.part_name)
        for root in roots.known_roots():
            if not roots.is_available(root) or not root.is_dir():
                continue
            try:
                entries = list(root.iterdir())
            except OSError:
                continue
            for path in entries:
                try:
                    if (
                        not path.is_file()
                        or path.is_symlink()
                        or path.resolve() in protected
                    ):
                        continue
                    if path.suffix == ".part":
                        if path.name not in keep:
                            path.unlink()
                    elif (
                        not path.name.startswith(kept_prefixes)
                        and (archive_suffix(path.name) or single_file_suffix(path.name))
                        and path.stat().st_mtime < now - STALE_ARCHIVE_SECONDS
                    ):
                        path.unlink()
                except OSError:
                    continue


manager = DownloadManager()

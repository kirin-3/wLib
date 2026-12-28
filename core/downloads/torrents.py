# SPDX-License-Identifier: GPL-3.0-or-later
"""Torrent downloads: jobs in this process, the engine in a helper process.

The helper (`wlib --torrent-helper`, see torrent_helper.py) speaks JSON lines
on its stdin and stdout. This module owns the job state, the per-torrent
folder layout and the helper's lifecycle. It never loads libtorrent.

Layout: `<staging>/torrents/<info-hash>/` holds `meta.torrent`, `resume.dat`,
`state.json` and `data/`. Tracker secrets live only in those files.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import IO, cast, final

from core.archive_formats import ARCHIVE_SUFFIXES as _ARCHIVE_SUFFIXES
from core.downloads import roots, seeding, torrent_settings
from core.downloads.bencode import TorrentMeta, parse_torrent
from core.downloads.transfer import DownloadError
from core.messages import msg, read_message, size_text, to_record
from core.network_policy import explicit_network_scope
from core.source_choices import local_only

LOW_DISK_BYTES = 512 * 1024 * 1024
PEER_HINT_SECONDS = 20.0
NO_DATA_HINT_SECONDS = 120.0
RESTART_BACKOFF = (1.0, 5.0, 15.0)
RESTART_LIMIT = 3
RESTART_WINDOW = 600.0
PAUSED_KEEP_SECONDS = 30 * 86400
DISK_CHECK_SECONDS = 5.0
STATE_SAVE_SECONDS = 15.0
REMOVE_WAIT_SECONDS = 3.0
ARCHIVE_SUFFIXES = _ARCHIVE_SUFFIXES
# Names that can be an archive or one part of a multi-part archive.
_VOLUME_NAME = re.compile(
    "(?:"
    + "|".join(re.escape(s) for s in ARCHIVE_SUFFIXES)
    + r"|\.r\d{2,3}|\.z\d{2,3}|\.\d{3})$"
)
# Files a release may carry next to its archive without being part of the game.
EXTRA_SUFFIXES = (
    ".txt",
    ".nfo",
    ".url",
    ".md",
    ".sfv",
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
)

MSG_UNAVAILABLE = msg("downloads.message.torrent_downloads_unavailable_in_build")
MSG_KEEPS_STOPPING = msg("downloads.message.torrent_engine_keeps_stopping")
MSG_RESTARTING = msg("downloads.message.torrent_engine_stopped_restarting")
MSG_INVALID = msg("downloads.message.invalid_torrent")
MSG_LOW_DISK = msg("downloads.message.free_disk_space_then_resume")
MSG_START_FAILED = msg("downloads.message.torrent_download_could_not_start")

ACTIVE_STAGES = ("fetching", "downloading", "paused")


def torrents_dir() -> Path:
    """Return and create the default root's torrent area (`<data dir>/downloads/torrents`)."""
    path = roots.torrent_area(roots.default_root())
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    # The torrent folders hold the tracker passkey; an older wLib made them with the umask.
    _make_private(path)
    return path


def _make_private(path: Path) -> None:
    """Remove group and other access from one file or folder; on Windows nothing changes."""
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            path.chmod(mode & ~0o077)
    except OSError:
        pass


def _write_private(path: Path, data: bytes) -> None:
    """Write `data` to an owner-only file at `path` (mode 0600 from the start)."""
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    # The empty file is owner-only before any secret is written to it.
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    _ = path.write_bytes(data)


def free_space(path: Path) -> int:
    return shutil.disk_usage(path).free


def _size_text(size: int) -> str:
    value = float(size)
    for unit in ("b", "kib", "mib"):
        if value < 1024:
            return size_text(int(value) if unit == "b" else value, unit)
        value /= 1024
    return size_text(value, "gib")


def find_payload(data_dir: Path) -> tuple[str, str]:
    """('archive', path) when the torrent holds one archive, else ('folder', game folder).

    It counts as an archive only when every file is a part of that one archive
    or a small extra such as a readme. A game folder that ships its own `.zip`
    (a data pack, a bundled library) stays a folder.
    """
    from core.archive_volumes import volume_set

    # Keyed by normcase so one archive found twice counts once; the value
    # keeps the real path, since normcase lowercases it on Windows.
    first_volumes: dict[str, str] = {}
    other_files = False
    for root, _dirs, names in os.walk(data_dir):
        for name in names:
            path = os.path.join(root, name)
            lower = name.lower()
            if _VOLUME_NAME.search(lower):
                volumes = volume_set(path)
                if volumes is not None and volumes.first:
                    _ = first_volumes.setdefault(
                        os.path.normcase(volumes.first), volumes.first
                    )
                    continue
                if lower.endswith(ARCHIVE_SUFFIXES):
                    _ = first_volumes.setdefault(os.path.normcase(path), path)
                    continue
            if not lower.endswith(EXTRA_SUFFIXES):
                other_files = True
    if len(first_volumes) == 1 and not other_files:
        return "archive", next(iter(first_volumes.values()))
    entries = [entry for entry in data_dir.iterdir()] if data_dir.is_dir() else []
    if len(entries) == 1 and entries[0].is_dir():
        return "folder", str(entries[0])
    return "folder", str(data_dir)


@final
class _Job:
    def __init__(self, game_id: int, title: str, version: str, rpdl_id: int) -> None:
        self.id = uuid.uuid4().hex
        self.game_id = game_id
        self.title = title
        self.version = version
        self.rpdl_id = rpdl_id
        self.stage = "fetching"
        self.phase = "fetching"
        self.error = ""
        self.area: Path | None = None
        self.folder: Path | None = None
        self.info_hash = ""
        self.total = 0
        self.bytes = 0
        self.speed = 0
        self.upload_speed = 0
        self.peers = 0
        self.uploaded = 0
        # The last "uploaded" count from the helper's current copy of this
        # torrent; None until that copy reports. A restarted helper restores an
        # older count from resume.dat, so only increases are added to `uploaded`.
        self.helper_uploaded: int | None = None
        self.seeding_seconds = 0
        self.paused = False
        self.auto_paused = False
        self.seed_state = ""
        self.restarting = False
        self.created = time.time()
        self.cancel = threading.Event()
        self.removed = threading.Event()
        self.added = False
        self.waiting_since = time.monotonic()
        self.idle_since: float | None = None
        self.peerless_since: float | None = time.monotonic()
        self.saved_at = 0.0
        self.installed = False
        self.queue_removed = False
        self.payload: tuple[str, str] | None = None
        self.last_status_at: float | None = None
        self.seed_mode_note = ""
        # Set by load(): whether state.json said the user paused it.
        self.loaded_paused = False

    def count_upload(self, reported: int) -> None:
        """Add the growth of the helper's upload counter to `uploaded`."""
        if self.helper_uploaded is None:
            self.uploaded = max(self.uploaded, reported)
        elif reported > self.helper_uploaded:
            self.uploaded += reported - self.helper_uploaded
        self.helper_uploaded = reported

    def eta(self) -> int | None:
        if self.stage != "downloading" or self.speed <= 0 or self.total <= 0:
            return None
        return int(max(0, self.total - self.bytes) / self.speed)

    def hint(self, now: float) -> str:
        if self.restarting:
            return MSG_RESTARTING
        if self.stage == "fetching":
            return msg("downloads.message.fetching_torrent")
        if self.stage != "downloading" or self.bytes >= self.total > 0:
            return ""
        if (
            self.peers == 0
            and self.peerless_since is not None
            and now - self.peerless_since >= PEER_HINT_SECONDS
        ):
            return msg("downloads.message.looking_for_peers")
        if (
            self.peers > 0
            and self.idle_since is not None
            and now - self.idle_since >= NO_DATA_HINT_SECONDS
        ):
            return msg("downloads.message.connected_but_no_data_arriving")
        if self.peers == 0:
            return msg("downloads.message.finding_peers")
        return ""

    def snapshot(self, now: float) -> dict[str, object]:
        archive_path = folder_path = ""
        payload_kind = ""
        if self.stage == "done" and self.folder is not None and self.folder.is_dir():
            if self.payload is None:
                self.payload = find_payload(self.folder / "data")
            payload_kind, path = self.payload
            archive_path, folder_path = (
                (path, "") if payload_kind == "archive" else ("", path)
            )
        restricted = local_only()
        seed_suspended = bool(
            restricted and self.stage == "done" and self.seed_state == "seeding"
        )
        seed_prompt_suppressed = bool(
            restricted and self.stage == "done" and self.seed_state == "awaiting_answer"
        )
        return {
            "job_id": self.id,
            "game_id": self.game_id,
            "kind": "torrent",
            "stage": self.stage,
            "title": self.title,
            "version": self.version,
            "bytes": self.bytes,
            "total": self.total or None,
            "speed": self.speed,
            "error": self.error,
            "archive_path": archive_path,
            "folder_path": folder_path,
            "peers": 0 if (restricted and self.stage == "done") else self.peers,
            "upload_speed": (
                0 if (restricted and self.stage == "done") else self.upload_speed
            ),
            "ratio": (self.uploaded / self.total) if self.total else 0.0,
            "seed_state": self.seed_state,
            "seed_suspended": seed_suspended,
            "seed_prompt_suppressed": seed_prompt_suppressed,
            "paused": self.paused,
            "payload_kind": payload_kind,
            "installed": self.installed,
            "queue_removed": self.queue_removed,
            "ratio_target": torrent_settings.seed_ratio() or 0,
            "hint": self.hint(now),
            "eta": self.eta(),
            "auto_paused": self.auto_paused,
            "restarting": self.restarting,
            "info_hash": self.info_hash,
            "loaded_paused": self.loaded_paused,
            "rpdl_id": self.rpdl_id,
            "created": self.created,
            "staging_root": str(self.area.parent) if self.area is not None else "",
        }


def _default_command() -> tuple[list[str], dict[str, str]]:
    from core import launcher

    return launcher.self_command("--torrent-helper"), launcher.self_env(
        os.environ.copy()
    )


def _log(message: str) -> None:
    # The app log copies stderr. Messages here never carry tokens, tracker URLs or magnet links.
    print(f"[torrents] {message}", file=sys.stderr, flush=True)


@final
class TorrentSupervisor:
    def __init__(
        self,
        command: Callable[[], tuple[list[str], dict[str, str]]] = _default_command,
        backoff: tuple[float, ...] = RESTART_BACKOFF,
        clock: Callable[[], float] = time.monotonic,
        free_space_fn: Callable[[Path], int] | None = None,
        options: Callable[[], dict[str, object]] | None = None,
    ) -> None:
        self._command = command
        self._backoff = backoff
        self._clock = clock
        self._free_space = free_space_fn or free_space
        self._options: Callable[[], dict[str, object]] = (
            options or torrent_settings.helper_options
        )
        self._lock = threading.RLock()
        self._jobs: dict[str, _Job] = {}
        self._proc: subprocess.Popen[str] | None = None
        self._ready = False
        self._closing = False
        self._engine_missing = False
        self._restarts: list[float] = []
        self._restart_timer: threading.Timer | None = None
        self._permitted_jobs: set[str] = set()
        self._open: set[Path] = set()
        self._last_disk_check = 0.0
        # The download queue's share of the shared limit (KiB/s, 0 = unlimited).
        self._download_kib = 0

    # --- helper lifecycle -------------------------------------------------

    def _spawn(self) -> bool:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return True
            if self._engine_missing:
                return False
            try:
                argv, env = self._command()
                proc = subprocess.Popen(
                    argv,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                    env=env,
                    encoding="utf-8",
                )
            except (OSError, ValueError):
                _log("helper could not start")  # i18n-ignore: for the log
                return False
            if self._proc is not None:
                # The old helper exited but its reader has not run `_on_exit` yet,
                # and that call now skips it: the new helper holds no torrents.
                for job in self._jobs.values():
                    job.added = False
            self._proc = proc
            self._ready = False
            threading.Thread(target=self._read, args=(proc,), daemon=True).start()
            hello: dict[str, object] = {"cmd": "hello"}
            hello.update(self._options())
            hello["download_kib"] = self._download_kib
            _ = self._send(hello)
            return True

    def _send(self, command: dict[str, object]) -> bool:
        with self._lock:
            proc = self._proc
            stdin: IO[str] | None = proc.stdin if proc is not None else None
            if proc is None or stdin is None or proc.poll() is not None:
                return False
            try:
                _ = stdin.write(json.dumps(command, separators=(",", ":")) + "\n")
                stdin.flush()
                return True
            except (OSError, ValueError):
                return False

    def _read(self, proc: subprocess.Popen[str]) -> None:
        stream = proc.stdout
        if stream is not None:
            for line in cast(IO[str], stream):
                try:
                    event = cast(object, json.loads(line))
                except ValueError:
                    continue
                if isinstance(event, dict):
                    self._on_event(cast(dict[str, object], event), proc)
        _ = proc.wait()
        self._on_exit(proc)

    def _on_exit(self, proc: subprocess.Popen[str]) -> None:
        with self._lock:
            if proc is not self._proc:
                return
            self._proc = None
            self._ready = False
            for job in self._jobs.values():
                job.added = False
            if self._closing:
                return
            _log(
                f"helper exited with code {proc.returncode}"
            )  # i18n-ignore: for the log
            if self._engine_missing:
                return
            if local_only():
                # Never restart the helper or contact peers/trackers
                # automatically under Local only. Any one-time permit expires
                # on crash so a fresh user action is required.
                self._permitted_jobs.clear()
                for job in self._jobs.values():
                    job.restarting = False
                    job.speed = job.upload_speed = job.peers = 0
                    job.last_status_at = None
                    if job.stage == "downloading":
                        job.paused = True
                        job.stage = job.phase = "paused"
                        self._save_state(job)
                return
            delay = self._count_restart()
        self._schedule_restart(delay)

    @property
    def _gave_up(self) -> bool:
        """Whether more than `RESTART_LIMIT` exits fall in the last `RESTART_WINDOW`.

        Derived from the exit times, so the cutoff ends with the window and
        cannot disable the restart of a helper that a later download started.
        """
        now = self._clock()
        recent = [t for t in self._restarts if now - t < RESTART_WINDOW]
        return len(recent) > RESTART_LIMIT

    def _count_restart(self) -> float | None:
        """Spend one restart from the budget; give the delay to the next try, or None."""
        now = self._clock()
        self._restarts = [t for t in self._restarts if now - t < RESTART_WINDOW]
        self._restarts.append(now)
        active = [j for j in self._jobs.values() if self._wants_helper(j)]
        if len(self._restarts) > RESTART_LIMIT:
            for job in active:
                if job.stage == "done":
                    self._end_seeding(job)
                else:
                    self._fail(job, MSG_KEEPS_STOPPING)
            return None
        for job in active:
            job.restarting = True
        if not active:
            return None
        return self._backoff[min(len(self._restarts) - 1, len(self._backoff) - 1)]

    def _schedule_restart(self, delay: float | None) -> None:
        if delay is None or local_only():
            return
        timer = threading.Timer(delay, self._restart)
        timer.daemon = True
        with self._lock:
            if self._restart_timer is not None:
                self._restart_timer.cancel()
            self._restart_timer = timer
        timer.start()

    def _restart(self) -> None:
        with self._lock:
            self._restart_timer = None
            if self._closing or self._gave_up:
                return
            if local_only():
                for job in self._jobs.values():
                    job.restarting = False
                return
            if self._spawn() or self._engine_missing:
                return
            # No new helper means no exit callback: a failed start spends the budget too.
            delay = self._count_restart()
        self._schedule_restart(delay)

    def _on_event(
        self, event: dict[str, object], proc: subprocess.Popen[str] | None = None
    ) -> None:
        """Handle one helper event; `proc` is the helper that sent it (None in tests)."""
        name = event.get("event")
        with self._lock:
            if proc is not None and proc is not self._proc:
                return  # A late line from a helper that was already replaced.
            if name == "ready":
                self._ready = True
                for job in self._jobs.values():
                    job.restarting = False
                    if (
                        self._wants_helper(job)
                        and job.folder is not None
                        and not job.added
                    ):
                        self._add_to_helper(job)
            elif name == "status":
                self._on_status(event)
            elif name == "finished":
                job = self._jobs.get(str(event.get("id") or ""))
                if job is not None:
                    self._on_finished(job)
            elif name == "error":
                self._on_error(event)
            elif name in ("removed", "stopped"):
                job = self._jobs.get(str(event.get("id") or ""))
                if job is not None:
                    job.removed.set()

    def _wants_helper(self, job: _Job) -> bool:
        if local_only():
            return (
                job.stage == "downloading"
                and not job.paused
                and job.id in self._permitted_jobs
            )
        if job.stage in ("downloading", "paused"):
            return True
        return job.stage == "done" and job.seed_state in ("seeding", "awaiting_answer")

    def _add_to_helper(self, job: _Job) -> None:
        assert job.folder is not None
        job.removed.clear()
        job.helper_uploaded = None
        job.added = self._send(
            {"cmd": "add", "id": job.id, "dir": str(job.folder), "paused": job.paused}
        )
        job.waiting_since = self._clock()
        job.peerless_since = self._clock()
        job.idle_since = None

    def _on_status(self, event: dict[str, object]) -> None:
        raw_items = event.get("torrents")
        if not isinstance(raw_items, list):
            return
        now = self._clock()
        for raw in cast(list[object], raw_items):
            if not isinstance(raw, dict):
                continue
            item = cast(dict[str, object], raw)
            job = self._jobs.get(str(item.get("id") or ""))
            if job is None:
                continue
            if job.stage == "done":
                self._on_seeding_status(job, item, now)
                continue
            if job.stage not in ("downloading", "paused"):
                continue
            job.total = _int(item.get("size")) or job.total
            job.bytes = _int(item.get("downloaded"))
            job.speed = _int(item.get("down"))
            job.upload_speed = _int(item.get("up"))
            job.peers = _int(item.get("peers"))
            job.count_upload(_int(item.get("uploaded")))
            job.seeding_seconds = _int(item.get("seeding_seconds"))
            if job.peers == 0:
                job.peerless_since = job.peerless_since or now
            else:
                job.peerless_since = None
            if job.peers > 0 and job.speed == 0:
                job.idle_since = job.idle_since or now
            else:
                job.idle_since = None
            if item.get("state") == "error" and not job.paused:
                self._fail(job, msg("downloads.message.files_could_not_written"))
                continue
            if now - job.saved_at >= STATE_SAVE_SECONDS:
                self._save_state(job)
        self._check_disk(now)

    def _check_disk(self, now: float) -> None:
        if now - self._last_disk_check < DISK_CHECK_SECONDS:
            return
        self._last_disk_check = now
        by_area: dict[str, tuple[Path, list[_Job]]] = {}
        for job in self._jobs.values():
            if job.stage == "downloading" and not job.paused and job.bytes < job.total:
                area = job.area or (
                    job.folder.parent if job.folder is not None else None
                )
                if area is None:
                    continue
                ident = roots.root_identity(area)
                entry = by_area.get(ident)
                if entry is None:
                    by_area[ident] = (area, [job])
                else:
                    entry[1].append(job)
        for area, jobs in by_area.values():
            try:
                free = self._free_space(area)
            except OSError:
                continue
            if free >= LOW_DISK_BYTES:
                continue
            for job in jobs:
                self._set_paused(job, True)
                job.auto_paused = True
                job.error = MSG_LOW_DISK
                self._save_state(job)

    def _on_finished(self, job: _Job) -> None:
        if job.stage not in ("downloading", "paused"):
            return
        self._permitted_jobs.discard(job.id)
        job.bytes = job.total
        job.stage = "done"
        job.phase = "finished"
        job.speed = 0
        job.error = ""
        job.last_status_at = None
        if local_only():
            # Under Local only, a confirmed one-time transfer never starts
            # automatic seeding and never alters the saved seeding preference.
            # Installation remains immediately available.
            self._end_seeding(job)
            return
        decision = seeding.decide_after_finish(torrent_settings.seed_mode())
        if decision == seeding.ASK:
            job.seed_state, job.phase = "awaiting_answer", "awaiting_seed_answer"
            # An unanswered question must not seed in the meantime.
            job.paused = True
            if job.added:
                _ = self._send({"cmd": "pause", "id": job.id})
        elif decision == seeding.SEED:
            job.seed_state, job.phase = "seeding", "seeding"
            # A pause or hold was for the download; a paused torrent uploads nothing.
            job.auto_paused = False
            if job.paused:
                job.paused = False
                if job.added:
                    _ = self._send({"cmd": "resume", "id": job.id})
        else:
            self._end_seeding(job)
            return
        self._save_state(job)

    def _on_seeding_status(
        self, job: _Job, item: dict[str, object], now: float
    ) -> None:
        if job.seed_state not in ("seeding", "awaiting_answer"):
            return
        if local_only():
            job.upload_speed = job.peers = 0
            job.last_status_at = None
            return
        job.upload_speed = _int(item.get("up"))
        job.peers = _int(item.get("peers"))
        job.count_upload(_int(item.get("uploaded")))
        if item.get("state") == "seeding" and job.last_status_at is not None:
            # Only time spent seeding counts; a gap (helper restart) adds at most a few seconds.
            job.seeding_seconds += int(
                min(max(now - job.last_status_at, 0.0), 5.0) + 0.5
            )
        job.last_status_at = now
        if job.seed_state == "seeding" and seeding.limit_reached(
            job.uploaded,
            job.total,
            job.seeding_seconds,
            torrent_settings.seed_ratio(),
            torrent_settings.seed_hours(),
        ):
            self._end_seeding(job)
        elif now - job.saved_at >= STATE_SAVE_SECONDS:
            self._save_state(job)

    def _end_seeding(self, job: _Job) -> None:
        """Stop sharing. The files go once no install is using them."""
        job.seed_state, job.phase = "ended", "ended"
        job.upload_speed = job.peers = 0
        if job.added:
            _ = self._send({"cmd": "stop_seeding", "id": job.id})
            job.added = False
        self._save_state(job)
        self._delete_if_unused(job)

    def _delete_if_unused(self, job: _Job) -> None:
        """Delete an ended torrent's folder after its install released it (or none was needed)."""
        if job.folder is None or job.seed_state != "ended" or not job.installed:
            return
        folder = job.folder.resolve()
        if any(p == folder or folder in p.parents for p in self._open):
            return
        self._delete_folder(job)

    def _on_error(self, event: dict[str, object]) -> None:
        code = str(event.get("code") or "")
        if code == "engine_missing":
            self._engine_missing = True
            for job in self._jobs.values():
                if job.stage in ("fetching", "downloading", "paused"):
                    self._fail(job, MSG_UNAVAILABLE)
            return
        job = self._jobs.get(str(event.get("id") or ""))
        if job is None or job.stage in ("failed", "cancelled"):
            # A late answer, such as to the `remove` that `_fail` sent.
            return
        # An error with an id means the helper does not hold this torrent.
        job.added = False
        if code in ("unsafe_paths", "bad_torrent"):
            self._fail(job, MSG_INVALID)
            if code == "unsafe_paths":
                self._delete_folder(job)
        else:
            text = read_message(str(event.get("message") or ""), event.get("record"))
            self._fail(job, text or msg("downloads.message.torrent_download_failed"))

    def _fail(self, job: _Job, message: str) -> None:
        self._permitted_jobs.discard(job.id)
        if job.added:
            # Drop it from the helper so a retry can add it again.
            _ = self._send({"cmd": "remove", "id": job.id})
            job.added = False
        job.stage = "failed"
        job.phase = "failed"
        job.error = message
        job.restarting = False
        job.speed = job.upload_speed = job.peers = 0
        self._save_state(job)

    # --- state.json -------------------------------------------------------

    def _save_state(self, job: _Job) -> None:
        if job.folder is None or not job.folder.is_dir():
            return
        job.saved_at = self._clock()
        state = {
            "job_id": job.id,
            "game_id": job.game_id,
            "rpdl_id": job.rpdl_id,
            "title": job.title,
            "version": job.version,
            "info_hash": job.info_hash,
            "size": job.total,
            "phase": job.phase,
            "paused": job.paused,
            "error": job.error,
            "error_message": to_record(job.error),
            "downloaded": job.bytes,
            "uploaded": job.uploaded,
            "seeding_seconds": job.seeding_seconds,
            "seed_state": job.seed_state,
            "installed": job.installed,
            "queue_removed": job.queue_removed,
            "created": job.created,
            "updated": time.time(),
        }
        tmp = job.folder / "state.json.tmp"
        try:
            _ = tmp.write_text(json.dumps(state), encoding="utf-8")
            os.replace(tmp, job.folder / "state.json")
        except OSError:
            pass

    def _delete_folder(self, job: _Job) -> None:
        folder = job.folder
        area = job.area
        if folder is None:
            return
        job.folder = None
        if area is None:
            return
        folder_id = roots.root_identity(folder)
        area_id = roots.root_identity(area)
        # A replacement job of the same torrent can claim the folder while this
        # (cancelled) job still finishes; the folder is then that job's, not this one's.
        if any(
            other is not job
            and (
                (
                    other.folder is not None
                    and roots.root_identity(other.folder) == folder_id
                )
                or (
                    other.info_hash == folder.name
                    and other.area is not None
                    and roots.root_identity(other.area) == area_id
                )
            )
            for other in self._jobs.values()
        ):
            return
        try:
            if roots.root_identity(folder.resolve().parent) == area_id:
                shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            pass

    # --- public API -------------------------------------------------------

    def start(
        self,
        game_id: int,
        title: str,
        version: str,
        rpdl_id: int,
        fetch: Callable[[], bytes],
        *,
        paused: bool = False,
        job_id: str = "",
        root: Path | None = None,
        allow_network_once: bool = False,
    ) -> str:
        """Start a job: `fetch` returns the `.torrent` bytes (it may raise DownloadError).

        With `paused` the torrent is fetched, checked and added to the helper
        paused; it moves data only after `resume()` (the download queue's slot).
        """
        if local_only() and not allow_network_once:
            raise DownloadError(msg("common.message.local_only_enabled_on_device"))
        target_root = root if root is not None else roots.current_root()
        if not roots.is_available(target_root):
            raise DownloadError(roots.MSG_ROOT_MISSING)
        with self._lock:
            if any(
                j.game_id == game_id and j.stage in ACTIVE_STAGES
                for j in self._jobs.values()
            ):
                raise DownloadError(
                    msg("downloads.message.download_already_running_for_game")
                )
            job = _Job(game_id, title, version, rpdl_id)
            if job_id:
                old = self._jobs.get(job_id)
                if old is not None and old.stage in ACTIVE_STAGES:
                    raise DownloadError(
                        msg("downloads.message.download_already_running_for_game")
                    )
                job.id = job_id
            job.area = roots.torrent_area(target_root)
            job.paused = paused
            self._jobs[job.id] = job
            if allow_network_once:
                self._permitted_jobs.add(job.id)
        threading.Thread(
            target=self._run,
            args=(job, fetch, allow_network_once),
            daemon=True,
        ).start()
        return job.id

    def _run(
        self,
        job: _Job,
        fetch: Callable[[], bytes],
        allow_network_once: bool = False,
    ) -> None:
        try:
            if allow_network_once:
                with explicit_network_scope():
                    data = fetch()
            else:
                data = fetch()
            if job.cancel.is_set():
                raise DownloadError("cancelled")
            try:
                meta = parse_torrent(data)
            except ValueError as exc:
                raise DownloadError(MSG_INVALID) from exc
            self._prepare(job, meta, data)
        except DownloadError as exc:
            with self._lock:
                if job.cancel.is_set() or str(exc) == "cancelled":
                    job.stage, job.phase, job.error = "cancelled", "cancelled", ""
                else:
                    self._fail(job, str(exc))
        except OSError:
            with self._lock:
                self._fail(job, msg("downloads.message.files_could_not_written"))
                self._delete_folder(job)
        except (
            Exception
        ) as exc:  # The thread ends here: never leave the job in "fetching".
            # Only the type: the message could hold the passkey or a tracker URL.
            _log(
                f"torrent start failed: {type(exc).__name__}"
            )  # i18n-ignore: for the log
            with self._lock:
                if job.cancel.is_set():
                    job.stage, job.phase, job.error = "cancelled", "cancelled", ""
                else:
                    self._fail(job, MSG_START_FAILED)

    def _prepare(self, job: _Job, meta: TorrentMeta, data: bytes) -> None:
        download_root = (
            job.area.parent if job.area is not None else roots.current_root()
        )
        if not roots.is_available(download_root):
            raise DownloadError(roots.MSG_ROOT_MISSING)
        if roots.is_default_root(download_root):
            download_root.mkdir(parents=True, exist_ok=True)
        area = roots.torrent_area(download_root)
        area.mkdir(mode=0o700, exist_ok=True)
        _make_private(area)
        free = self._free_space(area)
        if free < meta.size:
            raise DownloadError(
                msg(
                    "downloads.message.not_enough_disk_space_2",
                    needed=_size_text(meta.size),
                    free=_size_text(free),
                )
            )
        with self._lock:
            if job.cancel.is_set():
                raise DownloadError("cancelled")
            # Every job of one torrent uses the folder named after its hash, so
            # two live jobs would share (and later delete) each other's files.
            same = [
                j
                for j in self._jobs.values()
                if j is not job and j.info_hash == meta.info_hash
            ]
            if any(self._holds_torrent(j) for j in same):
                raise DownloadError(
                    msg("downloads.message.torrent_already_in_downloads")
                )
            # A failed or finished job that nothing uses hands its folder (and
            # any data already in it) over to this job.
            for old in same:
                _ = self._jobs.pop(old.id, None)
            job.area = area
            job.info_hash = meta.info_hash
        roots.remember(download_root)
        folder = area / meta.info_hash
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        _make_private(folder)
        (folder / "data").mkdir(exist_ok=True)
        _write_private(folder / "meta.torrent", data)
        with self._lock:
            job.folder = folder
            if job.cancel.is_set():
                # cancel() ran before the folder was set, so it could not delete it.
                self._delete_folder(job)
                raise DownloadError("cancelled")
            job.info_hash = meta.info_hash
            job.total = meta.size
            job.stage = "paused" if job.paused else "downloading"
            job.phase = job.stage
            self._save_state(job)
            if local_only() and (job.paused or job.id not in self._permitted_jobs):
                return
            if not self._spawn():
                self._fail(job, MSG_UNAVAILABLE)
                return
            if self._ready and not job.added:
                self._add_to_helper(job)
            # Otherwise the helper's `ready` event adds every active job.

    def _holds_torrent(self, job: _Job) -> bool:
        """Whether `job` still uses its torrent: active, sharing, or open in an install."""
        if job.stage in ACTIVE_STAGES or job.added:
            return True
        if job.stage == "done" and job.seed_state in ("seeding", "awaiting_answer"):
            return True
        if job.folder is None:
            return False
        folder = job.folder.resolve()
        return any(p == folder or folder in p.parents for p in self._open)

    def status(self) -> list[dict[str, object]]:
        now = self._clock()
        with self._lock:
            return [job.snapshot(now) for job in self._jobs.values()]

    def status_for(self, job_id: str) -> dict[str, object] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.snapshot(self._clock()) if job is not None else None

    def _set_paused(self, job: _Job, paused: bool) -> None:
        job.paused = paused
        job.stage = "paused" if paused else "downloading"
        job.phase = job.stage
        job.speed = job.upload_speed = 0
        if job.added:
            # A job the helper does not hold yet gets `paused` with its `add`.
            _ = self._send({"cmd": "pause" if paused else "resume", "id": job.id})

    def pause(self, job_id: str) -> bool:
        with self._lock:
            self._permitted_jobs.discard(job_id)
            job = self._jobs.get(job_id)
            if job is not None and job.stage == "fetching":
                # No helper torrent yet: `_prepare` adds it paused.
                job.paused = True
                return True
            if job is None or job.stage != "downloading":
                return False
            job.auto_paused = False
            if local_only() and job.added:
                _ = self._send({"cmd": "remove", "id": job.id})
                job.added = False
            self._set_paused(job, True)
            self._save_state(job)
            return True

    def _ensure_helper(self, job: _Job) -> bool:
        """Whether a helper runs, or a scheduled restart will start one, for `job`.

        Call with the lock held. A helper that failed to start at load, or one
        that is gone with no restart pending, is started here; False means it
        cannot start.
        """
        if self._proc is not None and self._proc.poll() is None:
            return True
        if job.restarting and not self._closing:
            return True  # `_schedule_restart` has a timer; `ready` adds the job.
        return self._spawn()

    def resume(self, job_id: str, *, allow_network_once: bool = False) -> bool:
        """Resume a paused job, or retry a failed one that still has its folder."""
        with self._lock:
            if local_only() and not allow_network_once:
                return False
            if allow_network_once:
                self._permitted_jobs.add(job_id)
            job = self._jobs.get(job_id)
            if job is not None and job.stage == "fetching":
                # Takes back a pause given during the fetch.
                job.paused = False
                return True
            if job is None or job.folder is None:
                return False
            if job.stage == "paused":
                area = job.area or job.folder.parent
                if not roots.is_available(area.parent):
                    job.error = roots.MSG_ROOT_MISSING
                    return False
                if self._free_space(area) < LOW_DISK_BYTES:
                    job.error = MSG_LOW_DISK
                    return False
                if not self._ensure_helper(job):
                    self._fail(job, MSG_UNAVAILABLE)
                    return False
                job.auto_paused = False
                job.error = ""
                self._set_paused(job, False)
                if self._ready and not job.added:
                    self._add_to_helper(job)
                self._save_state(job)
                return True
            if job.stage == "failed" and job.info_hash:
                self._restarts.clear()
                job.error = ""
                job.paused = False
                job.stage = job.phase = "downloading"
                if not self._spawn():
                    self._fail(job, MSG_UNAVAILABLE)
                    return False
                if self._ready and not job.added:
                    self._add_to_helper(job)
                self._save_state(job)
                return True
            return False

    def _begin_cancel(self, job_id: str) -> tuple[_Job, bool] | None:
        """Mark a job cancelled and ask the helper to drop it; call with the lock held.

        Returns the job and whether the helper was asked, or None when the job
        is not active or failed (a failed job keeps its partial data until cancelled).
        """
        job = self._jobs.get(job_id)
        if job is None or job.stage not in (*ACTIVE_STAGES, "failed"):
            return None
        self._permitted_jobs.discard(job_id)
        job.cancel.set()
        job.stage = job.phase = "cancelled"
        job.error = ""
        job.speed = job.upload_speed = job.peers = 0
        return job, bool(job.added and self._send({"cmd": "remove", "id": job.id}))

    def _finish_cancel(self, job: _Job, removing: bool) -> None:
        # The wait must not hold the lock: the helper's answer needs it.
        if removing:
            _ = job.removed.wait(REMOVE_WAIT_SECONDS)
        with self._lock:
            self._delete_folder(job)

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            begun = self._begin_cancel(job_id)
        if begun is None:
            return False
        self._finish_cancel(*begun)
        return True

    def remove(self, job_id: str) -> bool:
        """Remove a torrent the queue dropped: cancel it, or discard it once finished.

        The stage is read and acted on under one lock, so a `finished` event
        cannot slip in between and leave a removed torrent for the next start
        to adopt again. A seeding torrent or one held by an install dialog
        keeps its files and is marked removed (see `discard`).
        """
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            if job.stage == "done":
                return self.discard(job_id)
            begun = self._begin_cancel(job_id)
        if begun is None:
            return False
        self._finish_cancel(*begun)
        return True

    def forget_game(self, game_id: int) -> None:
        """Stop and delete every torrent of a removed game, seeding ones included."""
        with self._lock:
            jobs = [j for j in self._jobs.values() if j.game_id == game_id]
        for job in jobs:
            with self._lock:
                active = job.stage in ACTIVE_STAGES
            if active:
                _ = self.cancel(job.id)
            else:
                with self._lock:
                    if job.added:
                        _ = self._send({"cmd": "remove", "id": job.id})
                    self._delete_folder(job)
                    job.stage = job.phase = "cancelled"
        with self._lock:
            for job_id in [j.id for j in jobs]:
                _ = self._jobs.pop(job_id, None)

    def mark_open(self, path: str) -> None:
        with self._lock:
            self._open.add(Path(path).resolve())

    def release(self, path: str, installed: bool = False) -> None:
        """Let go of a folder an install dialog held; `installed` marks a finished install."""
        with self._lock:
            resolved = Path(path).resolve()
            self._open.discard(resolved)
            matching = [
                job
                for job in self._jobs.values()
                if job.folder is not None
                and job.folder.resolve() in (resolved, *resolved.parents)
            ]
            if installed:
                for job in matching:
                    job.installed = True
                    self._save_state(job)
                    self._delete_if_unused(job)
            # A job removed from the queue while the dialog held it goes now,
            # unless it still seeds.
            for job in matching:
                if job.queue_removed and job.id in self._jobs:
                    _ = self.discard(job.id)

    def is_seeding_path(self, path: str) -> bool:
        """Whether `path` belongs to a torrent that is still sharing its files."""
        with self._lock:
            resolved = Path(path).resolve()
            return any(
                job.folder is not None
                and job.seed_state in ("seeding", "awaiting_answer")
                and job.folder.resolve() in (resolved, *resolved.parents)
                for job in self._jobs.values()
            )

    def answer_seed(self, job_id: str, seed: bool, remember: bool = False) -> bool:
        """Settle the seeding question; `remember` turns the answer into the setting."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.seed_state != "awaiting_answer":
                return False
            if remember:
                from core import database

                database.update_setting(
                    torrent_settings.SEED_MODE_KEY,
                    seeding.MODE_ALWAYS if seed else seeding.MODE_NEVER,
                )
            if not seed:
                self._end_seeding(job)
                return True
            if local_only():
                return False
            job.seed_state, job.phase = "seeding", "seeding"
            job.last_status_at = None
            job.paused = False
            if job.folder is not None:
                if not self._spawn():
                    self._fail_seeding(job)
                elif job.added:
                    _ = self._send({"cmd": "resume", "id": job.id})
                elif self._ready:
                    self._add_to_helper(job)
            self._save_state(job)
            return True

    def _fail_seeding(self, job: _Job) -> None:
        self._end_seeding(job)

    def stop_seeding(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.seed_state not in ("seeding", "awaiting_answer"):
                return False
            self._end_seeding(job)
            return True

    def apply_limits(self) -> None:
        """Push the current speed limits and port mapping to a running helper.

        The download limit is the queue's share of the shared limit
        (`set_download_limit`); the upload limit and port mapping come from the settings.
        """
        _, upload = torrent_settings.limits_kib()
        port_mapping = torrent_settings.port_mapping()
        with self._lock:
            _ = self._send(
                {
                    "cmd": "set_limits",
                    "download_kib": self._download_kib,
                    "upload_kib": upload,
                    "port_mapping": port_mapping,
                }
            )

    def set_download_limit(self, kib: int) -> None:
        """Set the torrents' download share in KiB/s (0 = unlimited) and push it."""
        with self._lock:
            kib = max(0, int(kib))
            if kib == self._download_kib:
                return
            self._download_kib = kib
        self.apply_limits()

    def discard(self, job_id: str) -> bool:
        """Discard a finished torrent or record queue removal if it is still in use."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.stage != "done":
                return False
            folder = job.folder.resolve() if job.folder is not None else None
            if job.seed_state in ("seeding", "awaiting_answer") or (
                folder is not None
                and any(p == folder or folder in p.parents for p in self._open)
            ):
                # Keep the torrent available to seeding or the install dialog.
                job.queue_removed = True
                self._save_state(job)
                return False
            if job.added:
                _ = self._send({"cmd": "remove", "id": job.id})
                job.added = False
            self._delete_folder(job)
            _ = self._jobs.pop(job_id, None)
            return True

    def apply_policy(self) -> None:
        """Suspend or resume torrent activity when Local only changes."""
        with self._lock:
            if local_only():
                if self._restart_timer is not None:
                    self._restart_timer.cancel()
                    self._restart_timer = None
                self._permitted_jobs.clear()
                for job in self._jobs.values():
                    job.restarting = False
                    if job.stage == "done" and job.seed_state in (
                        "seeding",
                        "awaiting_answer",
                    ):
                        if job.added:
                            _ = self._send({"cmd": "remove", "id": job.id})
                            job.added = False
                        job.upload_speed = job.peers = 0
                        job.last_status_at = None
                        job.paused = True
                        self._save_state(job)
                    elif job.stage in ("downloading", "paused"):
                        if job.added:
                            _ = self._send({"cmd": "remove", "id": job.id})
                            job.added = False
                        job.speed = job.upload_speed = job.peers = 0
                        if job.stage == "downloading":
                            job.paused = True
                            job.stage = job.phase = "paused"
                            self._save_state(job)
                return
            to_seed: list[_Job] = []
            for job in list(self._jobs.values()):
                if job.stage != "done" or job.seed_state != "seeding":
                    continue
                if seeding.limit_reached(
                    job.uploaded,
                    job.total,
                    job.seeding_seconds,
                    torrent_settings.seed_ratio(),
                    torrent_settings.seed_hours(),
                ):
                    self._end_seeding(job)
                    continue
                job.paused = False
                job.last_status_at = None
                self._save_state(job)
                to_seed.append(job)
            if to_seed and self._spawn() and self._ready:
                for job in to_seed:
                    if not job.added and job.folder is not None:
                        self._add_to_helper(job)

    def shutdown(self) -> None:
        """Ask the helper to save and exit; used when wLib quits."""
        with self._lock:
            self._closing = True
            if self._restart_timer is not None:
                self._restart_timer.cancel()
                self._restart_timer = None
            proc = self._proc
            _ = self._send({"cmd": "shutdown"})
        if proc is not None:
            try:
                _ = proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()

    # --- startup ----------------------------------------------------------

    def in_use_roots(self) -> set[Path]:
        """Download roots that currently hold a torrent job folder."""
        with self._lock:
            return {
                job.area.parent
                for job in self._jobs.values()
                if job.area is not None and job.folder is not None
            }

    def load(self) -> None:
        """Re-create jobs from `state.json` files across every available known root.

        Expired paused, failed or ended torrents are deleted here, before the
        helper can open their files, so `cleanup()` never deletes a folder the
        helper is using."""
        resumed = False
        now = time.time()
        for download_root in roots.known_roots():
            if not roots.is_available(download_root):
                continue
            area = roots.torrent_area(download_root)
            if not area.is_dir():
                continue
            _make_private(area)
            try:
                folders = sorted(area.iterdir())
            except OSError:
                continue
            for folder in folders:
                state = _read_state(folder)
                if state is None:
                    continue
                if _expired(state, now):
                    shutil.rmtree(folder, ignore_errors=True)
                    continue
                for path in (folder, folder / "meta.torrent", folder / "resume.dat"):
                    _make_private(path)
                job = _Job(
                    _int(state.get("game_id")),
                    str(state.get("title") or ""),
                    str(state.get("version") or ""),
                    _int(state.get("rpdl_id")),
                )
                job.id = str(state.get("job_id") or job.id)
                job.area = area
                job.folder = folder
                job.info_hash = folder.name
                job.total = _int(state.get("size"))
                job.bytes = _int(state.get("downloaded"))
                job.uploaded = _int(state.get("uploaded"))
                job.seeding_seconds = _int(state.get("seeding_seconds"))
                job.created = _float(state.get("created")) or time.time()
                job.error = read_message(
                    str(state.get("error") or ""), state.get("error_message")
                )
                job.seed_state = str(state.get("seed_state") or "")
                job.paused = bool(state.get("paused"))
                job.installed = bool(state.get("installed"))
                job.queue_removed = bool(state.get("queue_removed"))
                phase = str(state.get("phase") or "")
                job.phase = phase
                if phase in ("downloading", "paused"):
                    # The download queue decides when it moves data again.
                    job.loaded_paused = job.paused
                    job.paused = True
                    job.stage = "paused"
                    resumed = True
                elif phase in ("finished", "ended"):
                    job.stage = "done"
                    job.seed_state = "ended" if phase == "ended" else ""
                elif phase in ("awaiting_seed_answer", "seeding"):
                    job.stage = "done"
                    job.seed_state = (
                        "awaiting_answer"
                        if phase == "awaiting_seed_answer"
                        else "seeding"
                    )
                    # An unanswered question must not seed in the meantime.
                    job.paused = phase == "awaiting_seed_answer"
                    resumed = True
                elif phase == "failed":
                    job.stage = "failed"
                else:
                    job.stage = phase if phase in ("done",) else "failed"
                    if job.stage == "failed" and not job.error:
                        job.error = msg("downloads.message.download_interrupted")
                with self._lock:
                    self._jobs[job.id] = job
        with self._lock:
            self._permitted_jobs.clear()
            for job in list(self._jobs.values()):
                self._delete_if_unused(job)
        if resumed and not local_only():
            self._start_helper_after_load()

    def _start_helper_after_load(self) -> None:
        """Start the helper for restored jobs; a failed start is retried like a crash."""
        with self._lock:
            if self._spawn() or self._engine_missing:
                return
            # No helper means no exit callback: the failed start spends the budget too.
            delay = self._count_restart()
        self._schedule_restart(delay)

    def cleanup(self, *, now: float | None = None) -> None:
        """Delete orphaned torrent folders and paused or failed ones untouched for 30 days."""
        now = now if now is not None else time.time()
        with self._lock:
            known = {
                j.folder.resolve() for j in self._jobs.values() if j.folder is not None
            }
            protected = set(self._open)
        for download_root in roots.known_roots():
            if not roots.is_available(download_root):
                continue
            area = roots.torrent_area(download_root)
            if not area.is_dir():
                continue
            try:
                entries = list(area.iterdir())
            except OSError:
                continue
            for folder in entries:
                try:
                    if folder.is_symlink() or not folder.is_dir():
                        continue
                    resolved = folder.resolve()
                    if resolved in protected or any(
                        p == resolved or resolved in p.parents for p in protected
                    ):
                        continue
                    state = _read_state(folder)
                    if resolved not in known or state is None:
                        shutil.rmtree(folder, ignore_errors=True)
                        continue
                    if _expired(state, now):
                        shutil.rmtree(folder, ignore_errors=True)
                        with self._lock:
                            for job_id in [
                                j.id for j in self._jobs.values() if j.folder == folder
                            ]:
                                _ = self._jobs.pop(job_id, None)
                except OSError:
                    continue


def _int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(value))
    return 0


def _float(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value)


def _expired(state: dict[str, object], now: float) -> bool:
    """True for a paused, failed or ended torrent untouched for PAUSED_KEEP_SECONDS."""
    return (
        state.get("phase") in ("paused", "failed", "ended")
        and _float(state.get("updated")) < now - PAUSED_KEEP_SECONDS
    )


def _read_state(folder: Path) -> dict[str, object] | None:
    try:
        value = cast(
            object, json.loads((folder / "state.json").read_text(encoding="utf-8"))
        )
    except (OSError, ValueError):
        return None
    return cast(dict[str, object], value) if isinstance(value, dict) else None


supervisor = TorrentSupervisor()

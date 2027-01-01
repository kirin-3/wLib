# SPDX-License-Identifier: GPL-3.0-or-later
"""Torrent engine child process: JSON lines on stdin (commands) and stdout (events).

Commands: hello, add, pause, resume, remove, stop_seeding, set_limits, shutdown.
Events: ready, status, finished, error, saved, removed, bye.

The parent sends folder paths, never `.torrent` bytes or tracker URLs. Events
carry fixed messages only, so no passkey or announce URL leaves this process.
EOF on stdin means the parent is gone: resume data is saved and the helper exits.
"""

from __future__ import annotations

import errno
import json
import os
import queue
import random
import re
import socket
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, TextIO, cast, final
from urllib.parse import urlsplit

from core.messages import msg, to_record

STATUS_INTERVAL = 1.0
AUTOSAVE_INTERVAL = 300.0
SHUTDOWN_WAIT = 8.0
# The part of it that may go to writing received blocks to disk.
SHUTDOWN_FLUSH_WAIT = 3.0
# libtorrent can drop an alert when its queue is full, so a flush with no
# cache_flushed_alert is asked for again after FLUSH_WAIT. "finished" is never
# sent without that alert; after FLUSH_GIVE_UP the helper drops the torrent
# and reports an error, so the payload stays unavailable for installation.
FLUSH_WAIT = 10.0
FLUSH_GIVE_UP = 300.0
EXIT_ENGINE_MISSING = 3

MSG_UNAVAILABLE = msg("downloads.message.torrent_downloads_unavailable_in_build")
MSG_UNSAFE = msg("downloads.message.torrent_has_unsafe_file_paths")
MSG_BAD_TORRENT = msg("downloads.message.torrent_file_not_valid")
MSG_BAD_COMMAND = msg("internal.torrent_helper.bad_command")
MSG_TORRENT_ERROR = msg("downloads.message.torrent_reported_error")
MSG_FLUSH_TIMEOUT = msg("downloads.message.downloaded_files_could_not_written")

# How many ports to try before the helper runs without incoming connections.
LISTEN_TRIES = 5
# Ports to choose from, and how many to look at for one try.
PORT_RANGE = (20000, 60999)
PORT_PROBES = 50

if TYPE_CHECKING:
    import libtorrent as lt_types

Emit = Callable[[dict[str, object]], None]


def _error_event(message: str) -> dict[str, object]:
    """English, and the message with its name for the language of the app."""
    return {"event": "error", "message": message, "record": to_record(message)}


def redact_tracker(url: str) -> str:
    """Scheme and host of a tracker URL; the path and query carry the passkey."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if not parts.scheme or not parts.hostname:
        return ""
    return f"{parts.scheme}://{parts.hostname}"


def _unsafe_component(part: str) -> bool:
    return (
        part in ("..", ".")
        or "/" in part
        or "\\" in part
        or part == ""
        or re.match(r"^[A-Za-z]:", part) is not None
    )


def _is_symlink(entry: Mapping[bytes, object]) -> bool:
    """BEP 47: an `l` attribute or a `symlink path` makes the file a symbolic link."""
    attr = entry.get(b"attr")
    return (isinstance(attr, bytes) and b"l" in attr) or b"symlink path" in entry


def _unsafe_file_tree(tree: Mapping[bytes, object], depth: int = 0) -> bool:
    """Walk a v2 `file tree`; an empty key holds a file's own properties."""
    if depth > 64:
        return True
    for key, value in tree.items():
        if not isinstance(value, dict):
            return True
        node = cast(dict[bytes, object], value)
        if key == b"":
            if _is_symlink(node):
                return True
            continue
        if _unsafe_component(key.decode("utf-8", "replace")) or _unsafe_file_tree(
            node, depth + 1
        ):
            return True
    return False


def unsafe_paths(info: Mapping[bytes, object]) -> bool:
    """True when a decoded torrent `info` dictionary names a file outside its folder.

    Symbolic links are refused too: one could point outside the folder, and the
    install would then copy or follow it.
    """
    name = info.get(b"name")
    if isinstance(name, bytes) and _unsafe_component(name.decode("utf-8", "replace")):
        return True
    if _is_symlink(info):
        return True
    files = info.get(b"files")
    if isinstance(files, list):
        for entry in cast(list[object], files):
            if not isinstance(entry, dict):
                return True
            fields = cast(dict[bytes, object], entry)
            if _is_symlink(fields):
                return True
            path = fields.get(b"path")
            if not isinstance(path, list) or not path:
                return True
            for part in cast(list[object], path):
                if not isinstance(part, bytes) or _unsafe_component(
                    part.decode("utf-8", "replace")
                ):
                    return True
    tree = info.get(b"file tree")
    if tree is not None and (
        not isinstance(tree, dict) or _unsafe_file_tree(cast(dict[bytes, object], tree))
    ):
        return True
    return False


def _port_is_free(port: int) -> bool:
    """True when TCP and uTP (UDP) can both use the port, on IPv4 and IPv6."""
    for family, address in ((socket.AF_INET, "0.0.0.0"), (socket.AF_INET6, "::")):
        for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
            try:
                probe = socket.socket(family, kind)
            except OSError:
                continue  # This system has no IPv6.
            with probe:
                try:
                    if family == socket.AF_INET6:
                        probe.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                    probe.bind((address, port))
                except OSError as exc:
                    if exc.errno == errno.EADDRNOTAVAIL:
                        continue  # IPv6 is turned off.
                    return False
    return True


def _free_port() -> int:
    """A port that is free now, for libtorrent to listen on.

    A random one: Windows gives out its free ports in a row and looks only at
    TCP, so each new try could end in the same block of reserved UDP ports.
    """
    port = 0
    for _ in range(PORT_PROBES):
        port = random.randint(*PORT_RANGE)
        if _port_is_free(port):
            break
    return port


def _listen_interfaces(port: int) -> str:
    return f"0.0.0.0:{port},[::]:{port}"


def _write_atomic(path: str, data: bytes) -> None:
    """Replace `path` with an owner-only file: resume data holds the tracker passkey."""
    tmp = path + ".tmp"
    try:
        os.remove(tmp)
    except FileNotFoundError:
        pass
    fd = os.open(
        tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600
    )
    with os.fdopen(fd, "wb") as handle:
        _ = handle.write(data)
    os.replace(tmp, path)


@final
@dataclass
class _Entry:
    job_id: str
    folder: str
    handle: lt_types.torrent_handle
    finished_sent: bool = False
    # libtorrent marks a torrent finished when the last piece passes its hash
    # check, which can be before that piece is on disk. "finished" waits for
    # a confirmed disk cache flush so an install never reads a short file.
    flush_requested_at: float | None = None
    flush_started_at: float | None = None
    flushed: bool = False


@final
class Engine:
    """One libtorrent session and the torrents added to it."""

    def __init__(self, emit: Emit, options: Mapping[str, object]) -> None:
        import libtorrent as lt

        self._lt = lt
        self._emit: Emit = emit
        self._entries: dict[str, _Entry] = {}
        self._pending_saves: int = 0
        self._last_autosave: float = time.monotonic()
        # With port 0 libtorrent opens a different port on each interface,
        # and listen_port() reports only the first one, which may not be the
        # one peers or the tracker reach. Use one free port everywhere.
        settings: dict[str, object] = {
            "enable_dht": False,
            "enable_lsd": False,
            "enable_upnp": bool(options.get("port_mapping")),
            "enable_natpmp": bool(options.get("port_mapping")),
            "listen_interfaces": _listen_interfaces(_free_port()),
            "download_rate_limit": _limit(options.get("download_kib")),
            "upload_rate_limit": _limit(options.get("upload_kib")),
            "alert_mask": int(lt.alert.category_t.status_notification)
            | int(lt.alert.category_t.error_notification)
            | int(lt.alert.category_t.storage_notification),
        }
        # flags=0 leaves out the default plugins, so peer exchange stays off.
        self._session = lt.session(settings, 0)  # pyright: ignore[reportCallIssue, reportArgumentType]
        # The system can refuse a port that looked free (Windows reserves
        # ranges, another program can take it first). Port 0 means that
        # libtorrent listens nowhere, so peers could not connect to wLib.
        for _ in range(LISTEN_TRIES - 1):
            if self.port > 0:
                break
            self._session.apply_settings(
                {"listen_interfaces": _listen_interfaces(_free_port())}
            )

    # --- commands ---------------------------------------------------------

    @property
    def port(self) -> int:
        return int(self._session.listen_port())

    def handle(self, command: Mapping[str, object]) -> None:
        name = command.get("cmd")
        job_id = str(command.get("id") or "")
        if name == "add":
            self._add(
                job_id, str(command.get("dir") or ""), bool(command.get("paused"))
            )
        elif name == "set_limits":
            settings: dict[str, object] = {
                "download_rate_limit": _limit(command.get("download_kib")),
                "upload_rate_limit": _limit(command.get("upload_kib")),
            }
            # Optional, so a `set_limits` without it leaves port mapping as it is.
            if "port_mapping" in command:
                settings["enable_upnp"] = bool(command.get("port_mapping"))
                settings["enable_natpmp"] = bool(command.get("port_mapping"))
            self._session.apply_settings(settings)  # pyright: ignore[reportArgumentType]
        elif name in ("pause", "resume", "remove", "stop_seeding"):
            entry = self._entries.get(job_id)
            if entry is None:
                self._error(job_id, MSG_BAD_COMMAND)
            elif name == "pause":
                self._pause(entry)
            elif name == "resume":
                entry.handle.resume()
            else:
                self._drop(entry, "stopped" if name == "stop_seeding" else "removed")
        else:
            self._error(job_id, MSG_BAD_COMMAND)

    def _error(self, job_id: str, message: str, code: str = "") -> None:
        event = _error_event(message)
        if job_id:
            event["id"] = job_id
        if code:
            event["code"] = code
        self._emit(event)

    def _add(self, job_id: str, folder: str, paused: bool) -> None:
        lt = self._lt
        if not job_id or not folder or job_id in self._entries:
            self._error(job_id, MSG_BAD_COMMAND)
            return
        try:
            with open(os.path.join(folder, "meta.torrent"), "rb") as handle:
                meta = handle.read()
            decoded = cast(object, lt.bdecode(meta))  # pyright: ignore[reportUnknownMemberType]
            info = (
                cast(dict[bytes, object], decoded).get(b"info")
                if isinstance(decoded, dict)
                else None
            )
            if not isinstance(info, dict):
                raise ValueError(msg("internal.torrent_helper.no_info"))
        except (OSError, ValueError, RuntimeError):
            self._error(job_id, MSG_BAD_TORRENT, "bad_torrent")
            return
        if unsafe_paths(cast(dict[bytes, object], info)):
            self._error(job_id, MSG_UNSAFE, "unsafe_paths")
            return
        try:
            torrent = lt.torrent_info(meta)
        except (RuntimeError, ValueError):
            self._error(job_id, MSG_BAD_TORRENT, "bad_torrent")
            return
        params = lt.add_torrent_params()
        resume = os.path.join(folder, "resume.dat")
        if os.path.isfile(resume):
            try:
                with open(resume, "rb") as handle:
                    params = lt.read_resume_data(handle.read())
            except (OSError, RuntimeError, ValueError):
                params = lt.add_torrent_params()
        params.ti = torrent
        params.save_path = os.path.join(folder, "data")
        params.flags &= ~int(lt.torrent_flags.auto_managed)
        if paused:
            params.flags |= int(lt.torrent_flags.paused)
        else:
            params.flags &= ~int(lt.torrent_flags.paused)
        try:
            handle_obj = self._session.add_torrent(params)
        except RuntimeError:
            self._error(job_id, MSG_BAD_TORRENT, "bad_torrent")
            return
        self._entries[job_id] = _Entry(job_id, folder, handle_obj)

    def _pause(self, entry: _Entry) -> None:
        entry.handle.pause()
        self._request_save(entry)

    def _drop(self, entry: _Entry, event: str) -> None:
        del self._entries[entry.job_id]
        self._session.remove_torrent(entry.handle)
        self._emit({"event": event, "id": entry.job_id})

    # --- periodic work ----------------------------------------------------

    def tick(self) -> None:
        self._handle_alerts()
        now = time.monotonic()
        if now - self._last_autosave >= AUTOSAVE_INTERVAL:
            self._last_autosave = now
            for entry in self._entries.values():
                self._request_save(entry)
        if not self._entries:
            return
        torrents: list[dict[str, object]] = []
        for entry in list(self._entries.values()):
            status = self._status(entry)
            # A storage error shows as state "error" in the status event; the
            # parent fails the job, so it must not also see "finished".
            if (
                status["finished"]
                and status["state"] != "error"
                and not entry.finished_sent
            ):
                flush = self._flush(entry, now)
                if flush == "timeout":
                    del self._entries[entry.job_id]
                    self._session.remove_torrent(entry.handle)
                    self._error(entry.job_id, MSG_FLUSH_TIMEOUT, "flush_timeout")
                    continue
                if flush == "done":
                    entry.finished_sent = True
                    self._emit({"event": "finished", "id": entry.job_id})
                    self._request_save(entry)
            torrents.append(status)
        self._emit({"event": "status", "torrents": torrents})

    def _flush(self, entry: _Entry, now: float) -> str:
        """ "done" after a cache_flushed_alert, else "waiting" or "timeout"."""
        if entry.flushed:
            return "done"
        if entry.flush_started_at is None:
            entry.flush_started_at = now
        elif now - entry.flush_started_at >= FLUSH_GIVE_UP:
            return "timeout"
        elif (
            entry.flush_requested_at is not None
            and now - entry.flush_requested_at < FLUSH_WAIT
        ):
            return "waiting"
        entry.flush_requested_at = now
        entry.handle.flush_cache()
        return "waiting"

    def _status(self, entry: _Entry) -> dict[str, object]:
        lt = self._lt
        status = entry.handle.status()
        paused = bool(int(status.flags) & int(lt.torrent_flags.paused))
        state = (
            "paused" if paused else _STATE_NAMES.get(int(status.state), "downloading")
        )
        if status.errc.value() != 0 or status.error:
            state = "error"
        result: dict[str, object] = {
            "id": entry.job_id,
            "state": state,
            "paused": paused,
            "progress": float(status.progress),
            "size": int(status.total_wanted),
            "downloaded": int(status.total_wanted_done),
            "down": int(status.download_payload_rate),
            "up": int(status.upload_payload_rate),
            "peers": int(status.num_peers),
            "seeds": int(status.num_seeds),
            "uploaded": int(status.all_time_upload),
            "seeding_seconds": int(status.seeding_duration.total_seconds()),
            "finished": bool(status.is_finished),
            "tracker": redact_tracker(str(status.current_tracker)),
        }
        if state == "error":
            result["message"] = MSG_TORRENT_ERROR
        return result

    def _handle_alerts(self) -> None:
        lt = self._lt
        for alert in self._session.pop_alerts():
            if isinstance(alert, lt.save_resume_data_alert):
                self._pending_saves = max(0, self._pending_saves - 1)
                entry = self._entry_for(alert.handle)
                if entry is not None:
                    try:
                        _write_atomic(
                            os.path.join(entry.folder, "resume.dat"),
                            lt.write_resume_data_buf(alert.params),
                        )
                    except OSError:
                        continue
                    self._emit({"event": "saved", "id": entry.job_id})
            elif isinstance(alert, lt.save_resume_data_failed_alert):
                self._pending_saves = max(0, self._pending_saves - 1)
            elif isinstance(alert, lt.cache_flushed_alert):
                entry = self._entry_for(alert.handle)
                if entry is not None and entry.flush_requested_at is not None:
                    entry.flushed = True

    def _entry_for(self, handle: lt_types.torrent_handle) -> _Entry | None:
        for entry in self._entries.values():
            if entry.handle == handle:
                return entry
        return None

    def _request_save(self, entry: _Entry) -> None:
        handle = entry.handle
        if handle.is_valid():
            self._pending_saves += 1
            handle.save_resume_data()

    def shutdown(self, wait: float = SHUTDOWN_WAIT) -> None:
        """Save resume data for every torrent, then stop the session."""
        deadline = time.monotonic() + wait
        # Resume data holds the blocks of an unfinished piece only when they are
        # on disk; the others would download again. So flush before the save.
        waiting = [e for e in self._entries.values() if e.handle.is_valid()]
        for entry in waiting:
            entry.handle.pause()
            entry.flushed = False
            entry.flush_requested_at = time.monotonic()
            entry.handle.flush_cache()
        flush_deadline = min(deadline, time.monotonic() + SHUTDOWN_FLUSH_WAIT)
        while (
            not all(entry.flushed for entry in waiting)
            and time.monotonic() < flush_deadline
        ):
            self._handle_alerts()
            time.sleep(0.05)
        for entry in self._entries.values():
            self._request_save(entry)
        while self._pending_saves > 0 and time.monotonic() < deadline:
            self._handle_alerts()
            time.sleep(0.05)
        self._entries.clear()


# libtorrent's torrent_status.state values.
_STATE_NAMES = {
    0: "checking",
    1: "checking",
    2: "metadata",
    3: "downloading",
    4: "seeding",
    5: "seeding",
    6: "checking",
    7: "checking",
}


def _limit(kib: object) -> int:
    """Bytes per second for a KiB setting; 0 means unlimited."""
    if isinstance(kib, bool) or not isinstance(kib, (int, float)):
        return 0
    return max(0, int(kib)) * 1024


def _emit_to(out: TextIO) -> Emit:
    lock = threading.Lock()
    # A broken or closed pipe means the parent is gone. Later events are
    # dropped so shutdown can still save resume data for every torrent.
    connected = [True]

    def emit(event: dict[str, object]) -> None:
        line = json.dumps(event, separators=(",", ":")) + "\n"
        with lock:
            if not connected[0]:
                return
            try:
                _ = out.write(line)
                out.flush()
            except (OSError, ValueError):
                connected[0] = False

    return emit


def _protocol_streams() -> tuple[TextIO, TextIO]:
    """The pipes to the parent, bypassing the app log's stdout copy.

    `setup_app_log` replaces `sys.stdout` with a tee into `wlib.log`, which
    would log every event line. Events go to the original stdout instead, and
    stray prints go to stderr so they can never corrupt the protocol.
    """
    source = sys.__stdin__ or sys.stdin
    out = sys.__stdout__ or sys.stdout
    sys.stdout = sys.stderr
    return source, out


def run(stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
    """Serve commands until stdin closes (the parent is gone) or `shutdown` arrives."""
    if stdin is None or stdout is None:
        default_in, default_out = _protocol_streams()
        stdin = stdin if stdin is not None else default_in
        stdout = stdout if stdout is not None else default_out
    source = stdin
    emit = _emit_to(stdout)
    lines: queue.Queue[str | None] = queue.Queue()

    def read() -> None:
        for line in source:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=read, daemon=True).start()
    engine: Engine | None = None
    next_tick = time.monotonic() + STATUS_INTERVAL
    while True:
        try:
            line = lines.get(timeout=max(0.0, next_tick - time.monotonic()))
        except queue.Empty:
            line = ""
        if line is None:
            if engine is not None:
                engine.shutdown()
            return 0
        if time.monotonic() >= next_tick:
            next_tick = time.monotonic() + STATUS_INTERVAL
            if engine is not None:
                engine.tick()
        line = line.strip()
        if not line:
            continue
        try:
            parsed = cast(object, json.loads(line))
        except ValueError:
            emit(_error_event(MSG_BAD_COMMAND))
            continue
        if not isinstance(parsed, dict):
            emit(_error_event(MSG_BAD_COMMAND))
            continue
        command = cast(dict[str, object], parsed)
        name = command.get("cmd")
        if name == "hello":
            if engine is None:
                try:
                    engine = Engine(emit, command)
                except ImportError:
                    emit({**_error_event(MSG_UNAVAILABLE), "code": "engine_missing"})
                    return EXIT_ENGINE_MISSING
            emit({"event": "ready", "port": engine.port})
        elif name == "shutdown":
            if engine is not None:
                engine.shutdown()
            emit({"event": "bye"})
            return 0
        elif engine is None:
            emit(_error_event(MSG_BAD_COMMAND))
        else:
            engine.handle(command)

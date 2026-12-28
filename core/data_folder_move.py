# SPDX-License-Identifier: GPL-3.0-or-later
"""The move of the data folder: copy, check, switch, open, delete.

It runs in its own process between two starts of wLib, with the locks of
`core/data_folder_start.py`. The old folder is complete and in use until one
atomic write (`write_choice()`) switches to the new one. Everything before the
switch can be thrown away, and everything after it only deletes the old copy:

1. The list of all files is on the disk before the first copy.
2. Files are copied, written to the disk and compared byte by byte. The
   library database comes last, with SQLite's own backup.
3. The switch.
4. The next wLib opened the library. Only then the listed files of the old
   folder go, the database first, so that a half deleted folder never looks
   like a library.

Two marker files, `.wlib-move-<token>` in both folders, prove that a folder is
the one of this move and not an empty mount point. Nothing is deleted from a
folder without its marker. The marker in the folder that stays in use is made
first and goes first: when it is missing, there is nothing (more) to delete.
The token in the choice proves that the switch happened. A file goes only while
it is the one that the move read or wrote, and a library only while nobody has
used it: the user can start an older wLib on either folder at any time.

Uses the standard library only, like `core/data_folder.py`.
"""

from __future__ import annotations

import ctypes
import errno
import itertools
import json
import os
import shutil
import sqlite3
import stat
import threading
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from contextlib import closing, suppress
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import IO, Literal, cast

from core import data_folder as df
from core.filesystems import filesystem_type
from core.host_platform import is_windows
from core.instance_lock import (
    DATA_USE_LOCK_FILE,
    INSTANCE_LOCK_FILE,
    acquire_instance_lock,
    lock_file,
)
from core.messages import msg

DATABASE_SIDE_FILES = tuple(
    df.DATABASE_FILE + suffix for suffix in ("-wal", "-shm", "-journal")
)
PARTIAL_DATABASE = df.DATABASE_FILE + ".partial"
MARKER_PREFIX = ".wlib-move-"
GPU_GUARD_FILE = ".gpu_crash_guard"

# Folders of wLib in the default folder only. In a chosen folder these names
# belong to the user, for example a `Steam` folder, and wLib leaves them alone.
BASE_FOLDERS = ("steam", "extension", "venv")
# These stay in the default folder when the data is somewhere else: files that
# other programs point to, files of the launchers, and the choice itself.
BASE_ENTRIES = frozenset(
    {
        df.CHOICE_FILE,
        df.RECORD_FILE,
        df.LIST_FILE,
        df.CHOICE_FILE + df.TEMPORARY_SUFFIX,
        df.RECORD_FILE + df.TEMPORARY_SUFFIX,
        df.LIST_FILE + df.TEMPORARY_SUFFIX,
        DATA_USE_LOCK_FILE,
        INSTANCE_LOCK_FILE,
        GPU_GUARD_FILE,
        *BASE_FOLDERS,
        "wlib-launch.log",
        "appimage-launch.log",
    }
)
# On Windows, wLib and Qt keep their caches in the default folder.
WINDOWS_CACHE = "cache"

_CHUNK = 1024 * 1024
_WORKERS = 4
# Linux file systems whose syncfs() waits until the data is on the disk.
_SYNCFS_TYPES = frozenset({"ext4", "ext3", "ext2", "btrfs", "xfs", "f2fs", "bcachefs"})
# File systems without fsync() answer with one of these; it is not a failed write.
_NO_FSYNC = frozenset({errno.EINVAL, errno.ENOTSUP, errno.ENOSYS})
_LEFT_NAMES = 5
# FAT and exFAT store times in steps of 2 seconds.
_TIME_TOLERANCE = 2_000_000_000
MSG_INTERRUPTED = msg("settings.message.wlib_or_computer_stopped_before_all")
FAILURES = (OSError, sqlite3.Error, ValueError)

Kind = Literal["dir", "file", "link", "special"]
Step = Literal["listing", "copying", "flushing", "checking", "database", "undoing"]
Progress = Callable[[Step, int, int], None]


class MoveError(Exception):
    """The move cannot go on; the message is safe to show the user."""


class MoveCancelled(Exception):
    """The user cancelled before the switch."""


@dataclass(frozen=True)
class Entry:
    """One file or folder of the old data folder."""

    kind: Kind
    path: str  # relative, with "/"
    size: int = 0
    mtime: int = 0
    # False: it is not copied, and it goes with the old copy.
    copy: bool = True


@dataclass(frozen=True)
class Listing:
    entries: list[Entry]
    # Bytes of the files to copy, and of the database.
    bytes: int
    links: bool
    programs: bool
    hard_links: dict[str, str] = field(default_factory=dict)


# ── The list ─────────────────────────────────────────────────────────────


def _is_junction(path: str) -> bool:
    check = getattr(os.path, "isjunction", None)
    return bool(check(path)) if callable(check) else False


def marker_name(token: str) -> str:
    return f"{MARKER_PREFIX}{token}"


def part_prefix(token: str) -> str:
    """Files that are not complete yet, in the top of the new folder."""
    return f"{marker_name(token)}-"


def _keys(names: Iterable[str]) -> set[str]:
    return {os.path.normcase(name) for name in names}


def _stays(name: str, is_base: bool) -> bool:
    """True for a name in the top folder that the move does not touch."""
    if name.startswith(MARKER_PREFIX):
        return True
    if is_windows() and name.lower() == WINDOWS_CACHE:
        return True
    return os.path.normcase(name) in _keys(BASE_ENTRIES if is_base else BASE_FOLDERS)


def _is_dropped(path: str) -> bool:
    """True for wLib's own files that are not copied and go with the old copy.
    Everything else in the folder is copied, whoever made it."""
    names = (*BASE_ENTRIES, df.DATABASE_FILE, *DATABASE_SIDE_FILES, PARTIAL_DATABASE)
    # A folder that the user copied by hand can hold the files of the default
    # folder too. The database is copied in its own step.
    return os.path.normcase(path) in _keys(names)


def other_content(folder: str, *, is_base: bool) -> list[str]:
    """Names in `folder` that are not wLib's own fixed files. Raises OSError."""
    fixed = _keys(BASE_ENTRIES) if is_base else set[str]()
    if is_base and is_windows():
        fixed.add(WINDOWS_CACHE)
    return sorted(
        name
        for name in os.listdir(folder)
        if not name.startswith(MARKER_PREFIX)
        and os.path.normcase(name) not in fixed
        and name != INSTANCE_LOCK_FILE
    )


def list_data(root: str, *, is_base: bool) -> Listing:
    """Every file of the data folder. Raises OSError for a folder that cannot
    be read: it must stop the move, not count as empty."""
    entries: list[Entry] = []
    names: dict[tuple[int, int], str] = {}
    hard_links: dict[str, str] = {}
    total = 0
    links = programs = False

    def walk(folder: str, relative: str, copied: bool) -> None:
        nonlocal total, links, programs
        with os.scandir(folder) as found:
            children = sorted(found, key=lambda item: item.name)
        for child in children:
            name = child.name
            if not relative and _stays(name, is_base):
                continue
            path = f"{relative}/{name}" if relative else name
            copy = copied and not _is_dropped(path)
            info = os.lstat(child.path)
            if _is_junction(child.path):
                raise MoveError(
                    msg(
                        "settings.message.link_to_another_folder_junction",
                        path=child.path,
                    )
                )
            if stat.S_ISDIR(info.st_mode):
                entries.append(Entry("dir", path, 0, info.st_mtime_ns, copy))
                walk(child.path, path, copy)
            elif stat.S_ISLNK(info.st_mode):
                links = links or copy
                entries.append(Entry("link", path, 0, info.st_mtime_ns, copy))
            elif stat.S_ISREG(info.st_mode):
                entries.append(
                    Entry("file", path, info.st_size, info.st_mtime_ns, copy)
                )
                if not copy:
                    continue
                programs = programs or bool(info.st_mode & 0o111)
                if info.st_nlink > 1:
                    first = names.setdefault((info.st_dev, info.st_ino), path)
                    if first != path:
                        hard_links[path] = first
                        continue
                total += info.st_size
            else:
                # A socket or pipe of an old process. It holds no data.
                entries.append(Entry("special", path, 0, info.st_mtime_ns, False))

    walk(root, "", True)
    for name in (df.DATABASE_FILE, DATABASE_SIDE_FILES[0]):
        with suppress(OSError):
            total += os.path.getsize(os.path.join(root, name))
    return Listing(entries, total, links, programs, hard_links)


def _list_path(base: str) -> str:
    return os.path.join(base, df.LIST_FILE)


def write_list(base: str, token: str, entries: Iterable[Entry]) -> None:
    """One JSON array for each line; the first line holds the token."""
    lines = [json.dumps([token])]
    lines += [
        json.dumps([item.kind, item.path, item.size, item.mtime, item.copy])
        for item in entries
    ]
    df.write_text_atomic(_list_path(base), "\n".join(lines) + "\n")


def _is_safe_relative(path: str) -> bool:
    parts = path.split("/")
    return (
        not os.path.isabs(path)
        and all(part not in ("", ".", "..") for part in parts)
        and not (is_windows() and any(char in path for char in ':\\"'))
    )


def read_list(base: str, token: str) -> list[Entry] | None:
    """The list of the move `token`, or None when it is not this move's list."""
    try:
        with open(_list_path(base), encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        if not lines or json.loads(lines[0]) != [token]:
            return None
        entries: list[Entry] = []
        for line in lines[1:]:
            kind, path, size, mtime, copy = cast(
                tuple[Kind, str, int, int, bool], cast(object, json.loads(line))
            )
            if not _is_safe_relative(path):
                return None
            entries.append(Entry(kind, path, int(size), int(mtime), bool(copy)))
        return entries
    except (OSError, ValueError, TypeError):
        return None


def _native(root: str, relative: str) -> str:
    return os.path.join(root, *relative.split("/"))


# ── Copy and compare ─────────────────────────────────────────────────────


def link_target(link: str, source: str, target: str) -> str:
    """What the copy of the symbolic link `link` must point to.

    An absolute target inside the old folder gets the same place in the new
    one. A relative target that leaves the folder becomes absolute, so it still
    points to the same file. All others stay as they are.
    """
    text = os.readlink(link)
    roots = {os.path.normpath(source), os.path.realpath(source)}
    if os.path.isabs(text):
        clean = os.path.normpath(text)
        for root in roots:
            if clean == root:
                return target
            if clean.startswith(root.rstrip(os.sep) + os.sep):
                return os.path.join(target, os.path.relpath(clean, root))
        return text
    folder = os.path.realpath(os.path.dirname(link))
    pointed = os.path.normpath(os.path.join(folder, text))
    real = os.path.realpath(source)
    if pointed == real or pointed.startswith(real.rstrip(os.sep) + os.sep):
        return text
    return pointed


def _copy_attributes(source: str, target: str) -> None:
    """Wine keeps the DOS file attributes in `user.` attributes."""
    if not hasattr(os, "listxattr"):
        return
    with suppress(OSError):
        for name in os.listxattr(source, follow_symlinks=False):
            if name.startswith("user."):
                with suppress(OSError):
                    os.setxattr(target, name, os.getxattr(source, name))


def _same_content(
    a: str, b: str, check: Callable[[], None], on_bytes: Callable[[int], None]
) -> bool:
    with open(a, "rb") as first, open(b, "rb") as second:
        if hasattr(os, "posix_fadvise"):
            # Compare what is on the disk, not what is still in memory.
            with suppress(OSError):
                os.posix_fadvise(second.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        while True:
            check()
            block = first.read(_CHUNK)
            if block != second.read(_CHUNK):
                return False
            if not block:
                return True
            on_bytes(len(block))


def _ignore(_count: int) -> None:
    pass


def _run_parallel[T](work: Callable[[T], None], items: list[T]) -> None:
    """Run `work` over `items`; the first failure stops new work and is raised."""
    with ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        futures = [pool.submit(work, item) for item in items]
        done, pending = wait(futures, return_when=FIRST_EXCEPTION)
        for future in pending:
            _ = future.cancel()
        for future in done:
            failure = future.exception()
            if failure is not None:
                raise failure


def _connect_existing(path: str, mode: str = "rw") -> sqlite3.Connection:
    """Open a database that must be there: this never creates a file."""
    return sqlite3.connect(f"{Path(path).as_uri()}?mode={mode}", uri=True, timeout=10)


def _table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    tables = cast(
        list[tuple[str]],
        conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        ).fetchall(),
    )
    counts: dict[str, int] = {}
    for (name,) in tables:
        quoted = name.replace('"', '""')
        row = cast(
            tuple[int], conn.execute(f'SELECT COUNT(*) FROM "{quoted}"').fetchone()
        )
        counts[name] = row[0]
    return counts


def check_library(folder: str) -> str:
    """Why `wlib.db` in `folder` cannot be used as a library, or ""."""
    path = os.path.join(folder, df.DATABASE_FILE)
    try:
        with closing(_connect_existing(path, "ro")) as conn:
            rows = cast(
                list[tuple[object]], conn.execute("PRAGMA quick_check(1)").fetchall()
            )
            if rows != [("ok",)]:
                return msg("settings.message.library_in_damaged", folder=folder)
            if not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'games'"
            ).fetchone():
                return msg("settings.message.not_wlib_library", path=path)
    except sqlite3.Error as exc:
        return msg(
            "settings.message.wlib_cannot_open_library", folder=folder, reason=exc
        )
    return ""


def _fingerprint(path: str) -> tuple[int, int]:
    info = os.stat(path)
    return info.st_size, info.st_mtime_ns


def copy_database(
    source: str, target: str, on_ready: Callable[[tuple[int, int]], None]
) -> tuple[int, int]:
    """Copy `wlib.db` through SQLite and check it. Returns the size and time of
    the old file after its last use; `on_ready` gets those of the new one before
    it is a library."""
    old = os.path.join(source, df.DATABASE_FILE)
    partial = os.path.join(target, PARTIAL_DATABASE)
    os.close(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    with (
        closing(_connect_existing(old)) as from_db,
        closing(_connect_existing(partial)) as to_db,
    ):
        from_db.backup(to_db)
        counts = _table_counts(from_db)
    with closing(_connect_existing(partial)) as to_db:
        rows = cast(list[tuple[object]], to_db.execute("PRAGMA quick_check").fetchall())
        if rows != [("ok",)]:
            raise MoveError(msg("settings.message.copy_of_library_did_not_pass"))
        if _table_counts(to_db) != counts:
            raise MoveError(msg("settings.message.copy_of_library_not_complete"))
    with suppress(OSError):
        os.chmod(partial, 0o600)
    with open(partial, "r+b") as handle:
        os.fsync(handle.fileno())
    on_ready(_fingerprint(partial))
    df.replace_file(partial, os.path.join(target, df.DATABASE_FILE))
    df.sync_folder(target)
    return _fingerprint(old)


def _flush_drive(folder: str) -> bool:
    """Write everything of this drive to the disk. True when that is proven;
    otherwise each file needs its own fsync()."""
    try:
        handle = os.open(folder, os.O_RDONLY)
        try:
            done = cast(int, ctypes.CDLL(None).syncfs(handle)) == 0
        finally:
            os.close(handle)
        release = tuple(int(part) for part in os.uname().release.split(".")[:2])
    except (OSError, AttributeError, ValueError):
        return False
    # Before Linux 5.8, syncfs() hid write errors. A FUSE drive can answer
    # before its data is on the disk.
    return done and release >= (5, 8) and filesystem_type(folder) in _SYNCFS_TYPES


class DataMove:
    """One move, up to and including the switch. The caller holds the lock of the
    old folder and the one that runners share, and calls release() at the end."""

    def __init__(
        self,
        base: str,
        record: df.MoveRecord,
        *,
        cancel: threading.Event | None = None,
        on_progress: Progress = lambda _step, _done, _total: None,
    ) -> None:
        self.base: str = base
        self.record: df.MoveRecord = record
        self._cancel: threading.Event = cancel or threading.Event()
        self._on_progress: Progress = on_progress
        self._lock: threading.Lock = threading.Lock()
        self._step: Step = "listing"
        self._done: int = 0
        self._total: int = 0
        self._switching: bool = False
        # No wLib can start on the new folder before the move ended.
        self._target_lock: IO[bytes] | None = None
        self._parts: Iterator[int] = itertools.count()

    def release(self) -> None:
        if self._target_lock is not None:
            self._target_lock.close()
            self._target_lock = None

    # ── Progress and cancel ──

    def cancel(self) -> bool:
        """Stop the move. False when the switch already began."""
        with self._lock:
            if self._switching:
                return False
            self._cancel.set()
            return True

    def _begin_switch(self) -> None:
        with self._lock:
            if self._cancel.is_set():
                raise MoveCancelled
            self._switching = True

    def _check(self) -> None:
        if self._cancel.is_set():
            raise MoveCancelled

    def _start(self, step: Step, total: int) -> None:
        with self._lock:
            self._step, self._done, self._total = step, 0, total
        self._on_progress(step, 0, total)

    def _add(self, count: int) -> None:
        with self._lock:
            self._done += count
            step, done, total = self._step, self._done, self._total
        self._on_progress(step, done, total)

    def show_undo(self) -> None:
        self._start("undoing", 0)

    # ── Steps ──

    def _save(self, **changes: object) -> None:
        self.record = replace(self.record, **changes)
        df.write_record(self.base, self.record)

    def run(self) -> None:
        """Copy, check and switch. Raises MoveError, MoveCancelled or one of
        FAILURES; then the old folder is still in use and undo() is due."""
        source, target = self.record.source, self.record.target
        is_base = df.same_path(source, self.base)
        self._start("listing", 0)
        if not os.path.isfile(os.path.join(source, df.DATABASE_FILE)):
            raise MoveError(msg("settings.message.there_no_library", folder=source))
        listing = list_data(source, is_base=is_base)
        self._check()
        self._check_drive(listing, target)
        # Before the first change in the new folder, so a stopped move can
        # always be undone.
        write_list(self.base, self.record.token, listing.entries)
        self._save(state="moving")
        self._prepare_target(source, target)
        self._copy_files(listing, source, target)
        self._compare(listing, source, target)
        self._start("database", 0)
        database = copy_database(
            source, target, lambda copied: self._save(copied=copied)
        )
        self._check_unchanged(listing, source, is_base)
        for folder in (source, target, os.path.dirname(target)):
            df.sync_folder(folder)
        self._save(database=database)
        self._begin_switch()
        df.write_choice(
            self.base,
            target,
            token=self.record.token,
            created=self.record.created,
        )
        self._save(state="moved", result="done")

    def _check_drive(self, listing: Listing, target: str) -> None:
        """Time passed since the user confirmed. Without this, the copy could
        fill the system drive below an empty mount point."""
        if self.record.device not in (None, df.drive_of(target)):
            raise MoveError(
                msg("settings.message.drive_of_not_available_any_more", folder=target)
            )
        if shutil.disk_usage(df.nearest_folder(target)).free < listing.bytes:
            raise MoveError(
                msg("settings.message.there_not_enough_free_space", folder=target)
            )

    def _prepare_target(self, source: str, target: str) -> None:
        if not os.path.isdir(target):
            os.makedirs(target, mode=0o700)
            self._save(created=True)
        to_base = df.same_path(target, self.base)
        found = other_content(target, is_base=to_base)
        if found:
            raise MoveError(
                msg(
                    "settings.message.not_empty_any_more", folder=target, found=found[0]
                )
            )
        self._target_lock = acquire_instance_lock(target)
        if self._target_lock is None:
            raise MoveError(msg("window.data_folder.another_wlib_uses", folder=target))
        for folder in (source, target):
            with open(os.path.join(folder, marker_name(self.record.token)), "xb"):
                pass
            df.sync_folder(folder)
        self._save(marked=True)

    def _copy_files(self, listing: Listing, source: str, target: str) -> None:
        self._start("copying", listing.bytes)
        folders = [item for item in listing.entries if item.copy and item.kind == "dir"]
        for item in folders:
            os.mkdir(_native(target, item.path), 0o700)

        def copy(item: Entry) -> None:
            self._check()
            old, new = _native(source, item.path), _native(target, item.path)
            if item.kind == "link":
                is_dir = is_windows() and os.path.isdir(old)
                os.symlink(link_target(old, source, target), new, is_dir)
                return
            info = os.lstat(old)
            if not stat.S_ISREG(info.st_mode) or info.st_mtime_ns != item.mtime:
                raise MoveError(
                    msg(
                        "settings.message.another_program_changed_during_move_2",
                        path=old,
                    )
                )
            # Under its own name only when it is complete, so an undo can tell
            # it from a file of someone else. Private until it has its mode.
            part = os.path.join(
                target, f"{part_prefix(self.record.token)}{next(self._parts)}"
            )
            with (
                open(old, "rb") as reader,
                open(
                    part, "xb", opener=lambda path, flags: os.open(path, flags, 0o600)
                ) as writer,
            ):
                while block := reader.read(_CHUNK):
                    self._check()
                    _ = writer.write(block)
                    self._add(len(block))
                writer.flush()
                if is_windows():
                    os.fsync(writer.fileno())
            _copy_attributes(old, part)
            if not is_windows():
                os.chmod(part, stat.S_IMODE(info.st_mode))
            os.utime(part, ns=(info.st_atime_ns, info.st_mtime_ns))
            if os.path.lexists(new):
                raise MoveError(
                    msg("settings.message.another_program_made_during_move", path=new)
                )
            df.replace_file(part, new)

        items = [item for item in listing.entries if item.copy and item.kind != "dir"]
        _run_parallel(copy, [i for i in items if i.path not in listing.hard_links])
        for path, first in listing.hard_links.items():
            self._check()
            try:
                os.link(_native(target, first), _native(target, path))
            except OSError:
                # This drive has no hard links.
                copy(next(item for item in items if item.path == path))
        # Last, because each new file changes the time of its folder.
        for item in reversed(folders):
            info = os.lstat(_native(source, item.path))
            new = _native(target, item.path)
            _copy_attributes(_native(source, item.path), new)
            if not is_windows():
                os.chmod(new, stat.S_IMODE(info.st_mode))
            os.utime(new, ns=(info.st_atime_ns, info.st_mtime_ns))
        self._flush(items, folders, target)

    def _flush(self, items: list[Entry], folders: list[Entry], target: str) -> None:
        """Write the copy to the disk before anything depends on it."""
        if is_windows():
            return  # Each file was written through while it was open.
        self._start("flushing", 0)
        # All at once is much faster than file by file.
        if _flush_drive(target):
            return

        def flush(item: Entry) -> None:
            if item.kind != "file":
                return
            path = _native(target, item.path)
            try:
                handle = os.open(path, os.O_RDONLY)
            except PermissionError:
                return  # A file without read permission; syncfs() wrote it.
            try:
                os.fsync(handle)
            except OSError as exc:
                if exc.errno not in _NO_FSYNC:
                    raise
            finally:
                os.close(handle)

        _run_parallel(flush, items)
        for item in reversed(folders):
            df.sync_folder(_native(target, item.path))

    def _compare(self, listing: Listing, source: str, target: str) -> None:
        self._start("checking", listing.bytes)

        def compare(item: Entry) -> None:
            self._check()
            old, new = _native(source, item.path), _native(target, item.path)
            if item.kind == "link":
                same = os.readlink(new) == link_target(old, source, target)
            elif os.path.getsize(new) != item.size:
                same = False
            else:
                # The bytes of a hard-linked file count once.
                again = item.path in listing.hard_links
                same = _same_content(
                    old, new, self._check, _ignore if again else self._add
                )
            if not same:
                raise MoveError(
                    msg("settings.message.copy_of_not_equal_to_original", path=old)
                )

        _run_parallel(
            compare,
            [item for item in listing.entries if item.copy and item.kind != "dir"],
        )

    def _check_unchanged(self, listing: Listing, source: str, is_base: bool) -> None:
        """Nothing may write in the old folder between the copy and the switch."""

        def files(entries: list[Entry]) -> dict[str, Entry]:
            return {item.path: item for item in entries if item.copy}

        before = files(listing.entries)
        after = files(list_data(source, is_base=is_base).entries)
        for path in sorted(before.keys() | after.keys()):
            if before.get(path) != after.get(path):
                raise MoveError(
                    msg(
                        "settings.message.another_program_changed_during_move",
                        path=_native(source, path),
                    )
                )


# ── Delete ───────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Left:
    """What a deletion left behind."""

    # False: the folder cannot be reached now, so nothing was looked at.
    reached: bool = True
    names: tuple[str, ...] = ()
    count: int = 0
    # Another wLib used the library, so the folder stays as it is, for good.
    kept: bool = False


KEPT = Left(names=(df.DATABASE_FILE,), count=1, kept=True)


def _writable(path: str) -> None:
    """Let the owner delete what is in this folder, or this read-only file."""
    with suppress(OSError):
        os.chmod(path, stat.S_IMODE(os.lstat(path).st_mode) | stat.S_IRWXU)


def _delete_file(path: str) -> bool:
    for attempt in range(2):
        try:
            os.remove(path)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            if attempt:
                return False
            _writable(os.path.dirname(path))
            if is_windows():
                _writable(path)
    return False


def _delete_listed(
    root: str,
    entries: list[Entry],
    unchanged: Callable[[Entry, os.stat_result], bool],
) -> list[str]:
    """Delete the listed files and then the listed folders that are empty.
    Returns what stays. Never follows a link out of `root`."""
    left: list[str] = []
    real_folders: dict[str, bool] = {"": True}

    def in_real_folder(path: str) -> bool:
        parent = path.rpartition("/")[0]
        if parent not in real_folders:
            try:
                info = os.lstat(_native(root, parent))
                own = stat.S_ISDIR(info.st_mode) and not _is_junction(
                    _native(root, parent)
                )
            except OSError:
                own = False
            real_folders[parent] = own and in_real_folder(parent)
        return real_folders[parent]

    for item in entries:
        if item.kind == "dir":
            continue
        path = _native(root, item.path)
        try:
            info = os.lstat(path)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            left.append(item.path)
            continue
        if (
            not in_real_folder(item.path)
            or stat.S_ISDIR(info.st_mode)
            or not unchanged(item, info)
            or not _delete_file(path)
        ):
            left.append(item.path)
    for item in reversed(entries):
        if item.kind != "dir" or not in_real_folder(item.path):
            continue
        path = _native(root, item.path)
        try:
            os.rmdir(path)
        except FileNotFoundError:
            continue
        except OSError:
            _writable(os.path.dirname(path))
            try:
                os.rmdir(path)
            except FileNotFoundError:
                continue
            except OSError:
                if not any(name.startswith(item.path + "/") for name in left):
                    left.append(item.path)
    return left


def _left(names: list[str]) -> Left:
    return Left(True, tuple(sorted(names)[:_LEFT_NAMES]), len(names))


def _was_used(folder: str, expected: tuple[int, int] | None) -> bool:
    """True when `wlib.db` in `folder` is not the file that the move left there.

    Another wLib, also an older one, then used the folder: its changes can still
    be in the WAL file. An error counts as used, so it never deletes a library.
    """
    path = os.path.join(folder, df.DATABASE_FILE)
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    if expected is None or (info.st_size, info.st_mtime_ns) != expected:
        return True
    for name in (DATABASE_SIDE_FILES[0], DATABASE_SIDE_FILES[2]):
        try:
            if os.path.getsize(os.path.join(folder, name)):
                return True
        except FileNotFoundError:
            continue
        except OSError:
            return True
    return False


def _delete_database(folder: str) -> bool:
    """First, so that a half deleted folder never looks like a library."""
    if not _delete_file(os.path.join(folder, df.DATABASE_FILE)):
        return False
    for name in DATABASE_SIDE_FILES:
        _ = _delete_file(os.path.join(folder, name))
    return True


def _is_own_copy(item: Entry, info: os.stat_result) -> bool:
    """True for a file that the move copied and nobody wrote since then: a copy
    gets its name only after it has the time of the original."""
    if item.kind == "link":
        return stat.S_ISLNK(info.st_mode)
    return (
        stat.S_ISREG(info.st_mode)
        and abs(info.st_mtime_ns - item.mtime) <= _TIME_TOLERANCE
        # Smaller: the computer stopped before all of it was on the disk.
        and info.st_size <= item.size
    )


def _end_undo(base: str, record: df.MoveRecord, *, kept: bool = False) -> None:
    """The partial copy is gone, or it belongs to another wLib now."""
    target = record.target
    if not kept and not df.same_path(target, base):
        _ = _delete_file(os.path.join(target, INSTANCE_LOCK_FILE))
    _ = _delete_file(os.path.join(record.source, marker_name(record.token)))
    _ = _delete_file(os.path.join(target, marker_name(record.token)))
    if record.created and not kept:
        with suppress(OSError):
            os.rmdir(target)


def undo(base: str, record: df.MoveRecord) -> Left:
    """Delete the partial copy. The folder was empty or new before the move, but
    somebody can have used it since then."""
    target = record.target
    if df.read_choice(base).token == record.token:
        raise MoveError(msg("settings.message.new_folder_in_use"))
    marker = os.path.join(target, marker_name(record.token))
    own_marker = os.path.join(record.source, marker_name(record.token))
    if not record.marked:
        # Nothing was copied yet.
        if df.is_missing(target):
            _end_undo(base, record)
        return Left()
    if df.is_missing(record.source):
        # The drive of the library itself is away. The copy may be all there is.
        return Left(reached=False)
    if not os.path.isfile(own_marker):
        # The deletion was complete.
        _end_undo(base, record, kept=not df.is_missing(target))
        return Left()
    entries = read_list(base, record.token)
    if not os.path.isfile(marker) or entries is None:
        # A drive that is not there now.
        return Left(reached=False)
    lock = lock_file(os.path.join(target, INSTANCE_LOCK_FILE))
    if lock is None:
        return Left(reached=False)
    with lock:
        used = _was_used(target, record.copied)
        left = [] if used else _delete_partial(target, record.token, entries)
    if left:
        return _left(left)
    _end_undo(base, record, kept=used)
    return KEPT if used else Left()


def _delete_partial(target: str, token: str, entries: list[Entry]) -> list[str]:
    if not _delete_database(target):
        return [df.DATABASE_FILE]
    parts = [
        name
        for name in os.listdir(target)
        if name.startswith((part_prefix(token), PARTIAL_DATABASE))
    ]
    left = [name for name in parts if not _delete_file(os.path.join(target, name))]
    copied = [item for item in entries if item.copy]
    return left + _delete_listed(target, copied, _is_own_copy)


def delete_old_copy(base: str, record: df.MoveRecord) -> Left:
    """Delete the listed files of the old folder after the library opened in the
    new one."""
    source, target = record.source, record.target
    choice = df.read_choice(base)
    own_marker = os.path.join(target, marker_name(record.token))
    if (
        choice == df.Choice()
        and df.same_path(target, base)
        and record.state == "moved"
        and not os.path.isfile(own_marker)
    ):
        # A move back to the default folder that stopped after its last step,
        # which removes the choice file.
        return Left()
    if choice.token != record.token or not record.database:
        raise MoveError(msg("settings.message.new_folder_not_in_use"))
    if df.same_path(os.path.realpath(source), os.path.realpath(target)):
        raise MoveError(msg("settings.message.old_and_new_folder_same"))
    if df.is_missing(target):
        raise MoveError(msg("settings.message.new_folder_not_available"))
    if not os.path.isfile(own_marker):
        return _end_deletion(base, record)
    entries = read_list(base, record.token)
    marker = os.path.join(source, marker_name(record.token))
    if not os.path.isfile(marker) or entries is None:
        return Left(reached=False)
    lock = lock_file(os.path.join(source, INSTANCE_LOCK_FILE))
    if lock is None:
        # An older wLib runs there. Look again at the next start.
        return Left(reached=False)
    with lock:
        used = _was_used(source, record.database)
        left = [] if used else _delete_old(source, entries)
    if left:
        return _left(left)
    _ = _delete_file(own_marker)
    _ = _end_deletion(base, record, kept=used)
    return KEPT if used else Left()


def _delete_old(source: str, entries: list[Entry]) -> list[str]:
    if not _delete_database(source):
        return [df.DATABASE_FILE]

    def unchanged(item: Entry, info: os.stat_result) -> bool:
        # `copy` is False only for files that wLib makes again (_is_dropped()).
        if not item.copy or item.kind != "file":
            return True
        return (info.st_size, info.st_mtime_ns) == (item.size, item.mtime)

    # The lock file is open now; _end_deletion() deletes it.
    done = {
        os.path.normcase(name)
        for name in (df.DATABASE_FILE, *DATABASE_SIDE_FILES, INSTANCE_LOCK_FILE)
    }
    return _delete_listed(
        source,
        [item for item in entries if os.path.normcase(item.path) not in done],
        unchanged,
    )


def _end_deletion(base: str, record: df.MoveRecord, *, kept: bool = False) -> Left:
    """The old copy is gone, or it belongs to another wLib now. Next its marker
    and an empty folder of wLib."""
    source = record.source
    _ = _delete_file(os.path.join(source, marker_name(record.token)))
    if not kept and not df.same_path(source, base) and df.is_missing(source):
        _ = _delete_file(os.path.join(source, INSTANCE_LOCK_FILE))
        if record.source_created:
            with suppress(OSError):
                os.rmdir(source)
    if df.same_path(record.target, base):
        # The default folder needs no choice file.
        df.write_choice(base, base)
    return Left()


def end_record(
    base: str,
    record: df.MoveRecord,
    result: df.MoveResult,
    error: str = "",
    state: df.MoveState = "ended",
) -> None:
    df.write_record(base, replace(record, state=state, result=result, error=error))


def resolve_interrupted(base: str, record: df.MoveRecord) -> None:
    """A process stopped while it worked on this move. The choice alone tells
    if the switch happened."""
    if df.read_choice(base).token == record.token:
        end_record(base, record, "done", state="moved")
    else:
        end_record(base, record, "failed", MSG_INTERRUPTED, state="undo")


def finish(base: str) -> df.MoveRecord | None:
    """Do what a move left to do, after the library opened: delete the old copy,
    or the partial one of a move that did not happen. Returns the new record."""
    record = df.read_record(base)
    if record is not None and record.state == "moving":
        # The start could not resolve it, for example on a full drive.
        lock = lock_file(os.path.join(base, DATA_USE_LOCK_FILE), shared=True)
        if lock is None:
            return record  # A move works on it now.
        with lock:
            resolve_interrupted(base, record)
        record = df.read_record(base)
    if record is None or record.state not in ("moved", "undo"):
        return record
    try:
        if record.state == "moved":
            left, folder = delete_old_copy(base, record), record.source
        else:
            left, folder = undo(base, record), record.target
    except (MoveError, *FAILURES) as exc:
        print(f"[wLib] Could not delete the other copy of the data folder: {exc}")
        return record
    if not left.reached:
        return record

    def change(current: df.MoveRecord) -> df.MoveRecord:
        return replace(
            current,
            state=current.state if left.count and not left.kept else "ended",
            left_in=folder if left.count else "",
            left=left.names,
            left_count=left.count,
            left_kept=left.kept,
            seen=current.seen and not left.kept,
        )

    changed = df.change_record(base, record.token, change)
    if changed is not None and changed.state == "ended" and changed.seen:
        df.remove_record(base)
    return changed

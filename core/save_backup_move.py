# SPDX-License-Identifier: GPL-3.0-or-later
"""The move of save backups to another folder: copy, verify, switch, delete.

The order protects the only copy of a backup, also when wLib or the computer
stops at any point:

1. Each copy is planned in the stored record before its first byte, written to
   disk and compared with its source, byte by byte.
2. The new folder and the phase `switched` are stored in one transaction.
3. Only then an old backup is deleted, and only when its copy is still there.

An old backup passes two names on its way out, so that a stop can always be
told apart:

- `.<name>.moved`: complete, set aside while its copy is looked at once more.
  It becomes a listed backup again when its folder is used or moved again.
- `.<name>.<random>.deleting`: files may be missing. It is never listed, and it
  goes only when a copy holds everything that is left in it. When its note
  still matches, no file was deleted yet, and it is treated as complete.

The stored records list each move that is not finished. At the next start, one
in phase `copying` is undone: the old folder stays in use. One in phase
`switched` empties its old folder into the folder in use; it waits while the
drive is away, also through later moves. The Steam runner does neither.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import stat
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field, replace
from typing import Literal, cast

from core import save_backup_folder as folders
from core.host_platform import get_base_data_dir, get_data_dir, is_windows
from core.game_saves import (
    BACKUP_NAME_PATTERN,
    INFO_NOTE_SUFFIX,
    SET_ASIDE_SUFFIX,
    SOURCE_NOTE_SUFFIX,
    drop_stale_backup_notes,
    is_partial_name,
    make_dirs_below,
    new_backup_name_for,
    new_partial_token,
    partial_name,
    publish_backup,
    read_backup_note,
    remove_backup_notes,
    remove_old_partials,
    scan_tree,
    write_backup_note,
)
from core.messages import msg, size_text

_log = logging.getLogger(__name__)

_CHUNK = 1024 * 1024
_DELETING_NAME = re.compile(r"\.(.+)\.[0-9a-f]{8}\.deleting", re.ASCII)
_TOKEN = re.compile(r"[0-9a-f]{16}")
# File systems without fsync() answer with one of these; it is not a failed write.
_NO_FSYNC = frozenset({errno.EINVAL, errno.ENOTSUP, errno.ENOSYS})
_FAILURES = (OSError, shutil.Error, sqlite3.Error, ValueError)

Phase = Literal["copying", "switched"]


class MoveError(Exception):
    """The move cannot go on; the message is safe to show the user."""


class MoveCancelled(Exception):
    """The user cancelled before the switch."""


@dataclass(frozen=True)
class Source:
    """One backup in a root: its folder there (`12`, `removed/12_…`) and name."""

    folder: str
    name: str
    game_id: int | None

    @property
    def relative(self) -> str:
        return os.path.join(self.folder, self.name)


@dataclass
class MoveRecord:
    """The stored state of a move (setting `save_backup_move`)."""

    source: str
    target: str
    phase: Phase = "copying"
    # (backup in the old root, its copy in the new root), written before the copy.
    created: list[tuple[str, str]] = field(default_factory=list)
    # In the names of this move's partial copies, so that it finds its own ones.
    token: str = field(default_factory=new_partial_token)


def _record_from_json(raw: object) -> MoveRecord | None:
    if not isinstance(raw, dict):
        return None
    data = cast(dict[str, object], raw)
    source, target, phase = data.get("from"), data.get("to"), data.get("phase")
    if not (isinstance(source, str) and source and isinstance(target, str) and target):
        return None
    if phase not in ("copying", "switched"):
        return None
    created: list[tuple[str, str]] = []
    pairs = data.get("created")
    for pair in cast(list[object], pairs) if isinstance(pairs, list) else []:
        parts = cast(list[object], pair) if isinstance(pair, list) else []
        if len(parts) == 2 and all(_is_backup_path(part) for part in parts):
            created.append((str(parts[0]), str(parts[1])))
    token = data.get("token")
    if not (isinstance(token, str) and _TOKEN.fullmatch(token)):
        token = new_partial_token()
    return MoveRecord(source, target, phase, created, token)


def load_records() -> list[MoveRecord]:
    """The moves that are not finished, the oldest first."""
    from core import database

    try:
        raw = cast(object, json.loads(database.get_setting(folders.MOVE_SETTING) or ""))
    except ValueError:
        return []
    items = cast(list[object], raw) if isinstance(raw, list) else []
    return [record for item in items if (record := _record_from_json(item))]


def _records_json(records: list[MoveRecord]) -> str:
    if not records:
        return ""
    return json.dumps(
        [
            {
                "from": record.source,
                "to": record.target,
                "phase": record.phase,
                "created": record.created,
                "token": record.token,
            }
            for record in records
        ]
    )


def _is_backup_path(value: object) -> bool:
    """True for `<folder>/<backup>` and `removed/<folder>/<backup>` only."""
    if not isinstance(value, str):
        return False
    *parents, name = value.split(os.sep)
    return (
        BACKUP_NAME_PATTERN.match(name) is not None
        and len(parents) in (1, 2)
        and all(part not in ("", ".", "..") for part in parents)
    )


def store_records(records: list[MoveRecord]) -> None:
    from core import database

    database.update_setting(folders.MOVE_SETTING, _records_json(records))


# ── The folder that the user chose ───────────────────────────────────────


def _games_reason(folder: str) -> str:
    from core import database
    from core.archive_install import absolute_game_path
    from core.game_files import game_roots, load_context
    from core.storage_usage import unsafe_game_root

    context = load_context()
    for library in context.library_folders:
        if folders.is_inside(folder, library):
            return msg("tools.message.folder_inside_library_folder", folder=library)
    for game in database.get_all_games():
        title = str(game.get("title") or msg("common.message.a_game_2"))
        override = str(game.get("save_path_override") or "").strip()
        if override and folders.is_inside(folder, override):
            return msg("tools.message.folder_inside_saves_folder", title=title)
        if not absolute_game_path(game.get("exe_path")):
            continue
        for item in game_roots(game, context):
            # A game that lies loose in the home folder does not own it.
            if (
                item.root
                and folders.is_inside(folder, item.root)
                and not unsafe_game_root(item.root, context.library_folders)
            ):
                return msg("tools.message.folder_inside_game_folder", title=title)
    return ""


def validate_folder(raw: object) -> tuple[str, str]:
    """(clean folder, error) for a new setting value; "" means the default.

    Creates nothing. `prepare_root()` makes the folders.
    """
    if raw is not None and not isinstance(raw, str):
        return "", msg("tools.message.save_backup_folder_must_path")
    text = (raw or "").strip()
    if not text:
        return "", ""
    if "\0" in text:
        return "", msg("tools.message.save_backup_folder_path_not_valid")
    folder = os.path.expanduser(text)
    if not os.path.isabs(folder):
        return "", msg("tools.message.save_backup_folder_must_absolute_path")
    folder = os.path.normpath(folder)
    if not os.path.isdir(folder):
        return "", msg("tools.message.folder_does_not_exist")
    parts = f"{os.path.normcase(folder)}{os.sep}{folders.identity(folder)}".split(
        os.sep
    )
    if os.path.normcase(folders.SUBFOLDER) in parts:
        return (
            "",
            msg(
                "tools.message.choose_folder_holds_not_folder",
                name=folders.SUBFOLDER,
            ),
        )
    if any(
        folders.is_inside(folder, own) for own in (get_data_dir(), get_base_data_dir())
    ):
        return "", msg("tools.message.folder_inside_wlibs_own_data_folder")
    reason = _games_reason(folder)
    if reason:
        return "", reason
    if not os.access(folder, os.W_OK | os.X_OK):
        return "", msg("tools.message.wlib_cannot_write_to_folder_2")
    return folder, ""


# ── Files ────────────────────────────────────────────────────────────────


def _folders_in(path: str) -> list[str]:
    """Names of the folders in `path`. Raises OSError: a folder that cannot be
    read must stop the move, not count as empty."""
    try:
        with os.scandir(path) as entries:
            return sorted(entry.name for entry in entries if entry.is_dir())
    except FileNotFoundError:
        return []


def _game_folders(root: str) -> list[tuple[str, int | None]]:
    """(relative folder, game id) of each folder that can hold backups."""
    found: list[tuple[str, int | None]] = []
    for name in _folders_in(root):
        game_id = folders.game_id_from_backup_dir(name)
        if game_id is not None:
            found.append((name, game_id))
        elif name == folders.REMOVED_FOLDER:
            found += [
                (os.path.join(name, child), None)
                for child in _folders_in(os.path.join(root, name))
            ]
    return found


def list_sources(root: str) -> list[Source]:
    """Every backup in `root`, also of removed games. Raises OSError, also when
    the drive of a chosen root goes away: that is not an empty list."""
    found = [
        Source(folder, name, game_id)
        for folder, game_id in _game_folders(root)
        for name in _folders_in(os.path.join(root, folder))
        if BACKUP_NAME_PATTERN.match(name)
        and not os.path.islink(os.path.join(root, folder, name))
    ]
    if not folders.is_available(root):
        raise OSError(errno.ENOENT, folders.MSG_UNAVAILABLE, root)
    return found


def bring_back_set_aside(root: str) -> None:
    """List the complete backups again that a stopped delete left set aside.

    Raises OSError. Called for a root that is about to be used or moved.
    """
    for relative, _game_id in _game_folders(root):
        folder = os.path.join(root, relative)
        for entry in _folders_in(folder):
            path = os.path.join(folder, entry)
            name = entry[1 : -len(SET_ASIDE_SUFFIX)]
            complete = entry == f".{name}{SET_ASIDE_SUFFIX}"
            if match := _DELETING_NAME.fullmatch(entry):
                name = match.group(1)
                # Only the note can tell that no file was deleted yet.
                complete = any(
                    read_backup_note(folder, name, suffix, folder=path)
                    for suffix in (SOURCE_NOTE_SUFFIX, INFO_NOTE_SUFFIX)
                )
            if complete and BACKUP_NAME_PATTERN.match(name):
                _ = publish_backup(path, folder, name, rename=_rename)


def _sizes(path: str) -> dict[str, int]:
    return {
        rel: os.path.getsize(os.path.join(path, rel)) for rel in scan_tree(path).files
    }


def _same_content(a: str, b: str) -> bool:
    with open(a, "rb") as first, open(b, "rb") as second:
        while True:
            block = first.read(_CHUNK)
            if block != second.read(_CHUNK):
                return False
            if not block:
                return True


def _same_backup(a: str, b: str, *, content: bool) -> bool:
    """True when both folders hold the same files. An unreadable one differs."""
    try:
        sizes = _sizes(a)
        return sizes == _sizes(b) and (
            not content
            or all(
                _same_content(os.path.join(a, rel), os.path.join(b, rel))
                for rel in sizes
            )
        )
    except OSError:
        return False


def _holds_files(copy: str, path: str, files: list[str]) -> bool:
    """True when `copy` has each of these files of `path`, with the same content."""
    try:
        return all(
            os.path.isfile(os.path.join(copy, rel))
            and _same_content(os.path.join(path, rel), os.path.join(copy, rel))
            for rel in files
        )
    except OSError:
        return False


def _sync_files(path: str) -> None:
    """Write a backup that someone else made to the disk."""
    if is_windows():
        return
    for rel in scan_tree(path).files:
        with open(os.path.join(path, rel), "rb") as handle, suppress(OSError):
            os.fsync(handle.fileno())


def _sync_folder(path: str) -> None:
    if is_windows():
        return
    with suppress(OSError):
        handle = os.open(path, os.O_RDONLY)
        try:
            os.fsync(handle)
        finally:
            os.close(handle)


def _rename(old: str, new: str) -> None:
    """os.rename() with patience for a virus scanner or a sync tool (Windows)."""
    for attempt in range(10):
        try:
            os.rename(old, new)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.1)


def _delete_tree(path: str) -> bool:
    """Delete a folder that is no backup any more. False when something stays."""

    def retry(func: Callable[[str], object], failed: str, _exc: BaseException) -> None:
        # Windows refuses to delete a read-only file.
        with suppress(OSError):
            os.chmod(failed, stat.S_IWRITE | stat.S_IREAD)
            _ = func(failed)

    with suppress(OSError):
        shutil.rmtree(path, onexc=retry)
    return not os.path.lexists(path)


def _format_size(size: int) -> str:
    value = float(size)
    for unit in ("b", "kb", "mb"):
        if value < 1024:
            return size_text(int(value) if unit == "b" else value, unit)
        value /= 1024
    return size_text(value, "gb")


def _is_alias(a: str, b: str) -> bool:
    """True when both roots are one folder, reached in two ways.

    A bind mount or a share that is mounted twice looks like two folders.
    Then every backup would count as already copied, and deleting the old
    one would delete the only copy.
    """
    if folders.same_folder(a, b):
        return True
    if not os.path.isdir(a):
        return False
    name = f".wlib-same-folder-{uuid.uuid4().hex}"
    probe = os.path.join(b, name)
    try:
        with open(probe, "xb"):
            pass
        return os.path.lexists(os.path.join(a, name))
    finally:
        with suppress(OSError):
            os.remove(probe)


# ── The move ─────────────────────────────────────────────────────────────


class BackupMove:
    """One move between two roots; runs on the caller's thread."""

    def __init__(
        self,
        record: MoveRecord,
        *,
        cancel: threading.Event | None = None,
        on_bytes: Callable[[int], None] = lambda _count: None,
        titles: Mapping[int, str] | None = None,
        save: Callable[[], None] = lambda: None,
    ) -> None:
        self.record: MoveRecord = record
        # Stores the record; needed in phase `copying` only.
        self._save: Callable[[], None] = save
        self._cancel: threading.Event = cancel or threading.Event()
        self._on_bytes: Callable[[int], None] = on_bytes
        self._titles: Mapping[int, str] = titles or {}
        # Backups of the old root whose copy was compared in this run.
        self._copies: dict[str, str] = {}
        # Copies that this run made, not another writer.
        self._made: set[str] = set()

    def _check_cancel(self) -> None:
        if self.record.phase == "copying" and self._cancel.is_set():
            raise MoveCancelled

    def _target_folder(self, source: Source) -> str:
        if source.game_id is None:
            return os.path.join(self.record.target, source.folder)
        return folders.game_backup_dir(
            self.record.target, source.game_id, self._titles.get(source.game_id, "")
        )

    def copy_all(self) -> None:
        """Step 2: copy and verify every backup of the old root."""
        for source in list_sources(self.record.source):
            self._check_cancel()
            _ = self.copy(source)
        self._check_cancel()

    def copy(self, source: Source) -> str | None:
        """Make sure the new root holds this backup. Returns the copy's path,
        or None when the backup is gone: the Steam runner can prune it."""
        original = os.path.join(self.record.source, source.relative)
        try:
            copy = self._find_copy(source, original) or self._new_copy(source, original)
        except FileNotFoundError:
            if os.path.isdir(self.record.source) and not os.path.isdir(original):
                return None
            raise
        self._copies[source.relative] = copy
        return copy

    def _find_copy(self, source: Source, original: str) -> str | None:
        """An identical backup from the same second that no other backup uses."""
        folder = self._target_folder(source)
        stamp = source.name[:19]
        names = [name for name in _folders_in(folder) if name.startswith(stamp)]
        names = [name for name in names if BACKUP_NAME_PATTERN.match(name)]
        used = set(self._copies.values())
        for name in sorted(names, key=lambda name: (name != source.name, name)):
            path = os.path.join(folder, name)
            if path in used or not _same_backup(original, path, content=True):
                continue
            _sync_files(path)
            _sync_folder(folder)
            self._copy_notes(source, folder, name, replace=False)
            self._on_bytes(sum(_sizes(path).values()))
            return path
        return None

    def _new_copy(self, source: Source, original: str) -> str:
        folder = self._target_folder(source)
        name = new_backup_name_for(folder, source.name)
        below = os.path.relpath(folder, self.record.target)
        if self.record.phase == "copying":
            # Before the first byte, so a stopped move can always be undone.
            self.record.created.append((source.relative, os.path.join(below, name)))
            self._save()

        def on_new_name(new_name: str) -> None:
            if self.record.phase == "copying":
                self.record.created[-1] = (
                    source.relative,
                    os.path.join(below, new_name),
                )
                self._save()

        tree = scan_tree(original)
        make_dirs_below(self.record.target, below)
        partial = os.path.join(folder, partial_name(name, self.record.token))
        os.mkdir(partial)
        try:
            for rel in tree.dirs:
                make_dirs_below(partial, rel)
            for rel in tree.files:
                self._copy_file(os.path.join(original, rel), os.path.join(partial, rel))
            for rel in tree.dirs:
                _sync_folder(os.path.join(partial, rel))
            _sync_folder(partial)
            if not _same_backup(original, partial, content=True):
                # Raises FileNotFoundError when the original is gone.
                _ = os.stat(original)
                raise MoveError(
                    msg(
                        "tools.message.copy_of_save_backup_not_correct",
                        name=source.name,
                    )
                )
            name = publish_backup(
                partial, folder, name, rename=_rename, on_new_name=on_new_name
            )
        except BaseException:
            shutil.rmtree(partial, ignore_errors=True)
            raise
        path = os.path.join(folder, name)
        self._made.add(path)
        # Only now the name is ours: these are left from an older backup.
        remove_backup_notes(folder, name)
        self._copy_notes(source, folder, name, replace=True)
        _sync_folder(folder)
        return path

    def _copy_file(self, original: str, copy: str) -> None:
        with open(original, "rb") as reader, open(copy, "xb") as writer:
            while block := reader.read(_CHUNK):
                self._check_cancel()
                _ = writer.write(block)
                self._on_bytes(len(block))
            writer.flush()
            try:
                os.fsync(writer.fileno())
            except OSError as exc:
                if exc.errno not in _NO_FSYNC:
                    raise
        # After the write: a read-only file cannot be opened again to sync it.
        shutil.copystat(original, copy)

    def _copy_notes(
        self, source: Source, folder: str, name: str, *, replace: bool
    ) -> None:
        old_folder = os.path.join(self.record.source, source.folder)
        for suffix in (SOURCE_NOTE_SUFFIX, INFO_NOTE_SUFFIX):
            note = read_backup_note(old_folder, source.name, suffix)
            if note and (replace or not read_backup_note(folder, name, suffix)):
                write_backup_note(folder, name, suffix, note)

    def finish(self) -> bool:
        """Step 4: delete old backups that have a copy, and copy what is new.

        Returns False when something stays for the next start.
        """
        old_root = self.record.source
        # Partial copies of an earlier run that was stopped.
        clean = self._remove_partials()
        bring_back_set_aside(old_root)
        for source in list_sources(old_root):
            original = os.path.join(old_root, source.relative)
            copy = self._copies.get(source.relative)
            if copy is None or not _same_backup(original, copy, content=False):
                copy = self.copy(source)
            if copy is not None:
                clean &= self._delete_original(source, original, copy)
        return self._clean_folders() and clean

    def _delete_original(self, source: Source, original: str, copy: str) -> bool:
        if os.path.samefile(original, copy):
            raise MoveError(msg("tools.message.old_and_new_save_backup_folder"))
        if scan_tree(original).skipped_links:
            # Not made by wLib: links stay, with their folder.
            return True
        folder = os.path.dirname(original)
        aside = os.path.join(folder, f".{source.name}{SET_ASIDE_SUFFIX}")
        doomed = os.path.join(folder, f".{source.name}.{secrets.token_hex(4)}.deleting")
        try:
            self._make_notes_portable(folder, source.name)
            _rename(original, aside)
        except OSError as exc:
            _log.warning("Could not delete old save backup %s: %s", original, exc)
            return False
        if not _same_backup(aside, copy, content=False):
            # The copy went away with the original: both are the same files.
            _ = publish_backup(aside, folder, source.name, rename=_rename)
            raise MoveError(msg("tools.message.copy_of_old_save_backup_gone"))
        try:
            _rename(aside, doomed)
        except OSError as exc:
            _log.warning("Could not delete old save backup %s: %s", original, exc)
            return False
        # The new name must reach the disk before the first file goes.
        _sync_folder(folder)
        deleted = _delete_tree(doomed)
        if deleted:
            with suppress(OSError):
                remove_backup_notes(folder, source.name)
        return deleted

    @staticmethod
    def _make_notes_portable(folder: str, name: str) -> None:
        """Notes of wLib 2.0 and older name only the folder's identity, which
        the rename changes. Written again, they also hold the fingerprint."""
        for suffix in (SOURCE_NOTE_SUFFIX, INFO_NOTE_SUFFIX):
            note = read_backup_note(folder, name, suffix)
            if note and "files" not in note:
                write_backup_note(folder, name, suffix, note)

    def _end_delete(self, source: Source, path: str) -> bool:
        """Finish a delete that was stopped. False when it must be tried again.

        Files may be missing in `path`. When no copy holds what is left, it is
        the last trace of that backup: it stays, but it is never listed.
        """
        left = scan_tree(path).files
        folder = self._target_folder(source)
        stamp = source.name[:19]
        copies = [
            os.path.join(folder, name)
            for name in _folders_in(folder)
            if name.startswith(stamp) and BACKUP_NAME_PATTERN.match(name)
        ]
        if not left or any(_holds_files(copy, path, left) for copy in copies):
            return _delete_tree(path)
        _log.warning("Kept %s: no copy of this partly deleted backup exists", path)
        return True

    def _remove_partials(self) -> bool:
        """Delete this move's partial copies in the new root, no others."""
        clean = True
        for relative, _game_id in _game_folders(self.record.target):
            folder = os.path.join(self.record.target, relative)
            for name in _folders_in(folder):
                if name.endswith(f".{self.record.token}.partial"):
                    clean &= _delete_tree(os.path.join(folder, name))
        return clean

    def _clean_folders(self) -> bool:
        """Remove what wLib left in the old root. Unknown files stay."""
        root = self.record.source
        clean = True
        for relative, game_id in _game_folders(root):
            folder = os.path.join(root, relative)
            for name in _folders_in(folder):
                match = _DELETING_NAME.fullmatch(name)
                if match and BACKUP_NAME_PATTERN.match(match.group(1)):
                    source = Source(relative, match.group(1), game_id)
                    clean &= self._end_delete(source, os.path.join(folder, name))
            remove_old_partials(folder)
            # A new one is a backup that the Steam runner still writes here.
            clean &= not any(is_partial_name(name) for name in _folders_in(folder))
            drop_stale_backup_notes(folder)
            folders.remove_empty([folder])
        folders.remove_empty([os.path.join(root, folders.REMOVED_FOLDER)])
        # Or one that the Steam runner completed here a moment ago.
        clean &= all(item.relative in self._copies for item in list_sources(root))
        if clean and folders.is_chosen_root(root):
            folders.remove_empty([root, os.path.dirname(root)])
        return clean

    def undo(self) -> bool:
        """Before the switch: remove the copies that this move made.

        A copy goes only while its original is still in the old root. Returns
        False when a folder cannot be reached or a copy cannot be deleted.
        """
        record = self.record
        if not (os.path.isdir(record.source) and os.path.isdir(record.target)):
            return not record.created
        clean = True
        for old, new in reversed(record.created):
            folder, name = os.path.split(os.path.join(record.target, new))
            copy = os.path.join(folder, name)
            original = os.path.join(record.source, old)
            # After a restart, another writer's backup can have this name.
            mine = copy in self._made
            if os.path.isdir(copy) and _same_backup(original, copy, content=not mine):
                if os.path.samefile(original, copy):
                    continue
                try:
                    _rename(
                        copy, os.path.join(folder, partial_name(name, record.token))
                    )
                    remove_backup_notes(folder, name)
                except OSError:
                    clean = False
        clean &= self._remove_partials()
        folders.remove_empty(
            os.path.dirname(os.path.join(record.target, new))
            for _old, new in record.created
        )
        folders.remove_empty([os.path.join(record.target, folders.REMOVED_FOLDER)])
        if folders.is_chosen_root(record.target):
            folders.remove_empty([record.target, os.path.dirname(record.target)])
        return clean


# ── The background job ───────────────────────────────────────────────────


def _idle_status() -> dict[str, object]:
    return {
        "running": False,
        "phase": "",
        "done": 0,
        "total": 0,
        "can_cancel": False,
        # "done", "cancelled" or "failed" for the last move of this session.
        "result": "",
        "error": "",
        # Some old copies are still there; the next start tries again.
        "pending": False,
        # Counts the moves of this session, so the page can tell two results
        # apart, and the folder that the last one was asked to use.
        "number": 0,
        "wanted": "",
    }


def _game_titles() -> dict[int, str]:
    from core import database

    return {
        int(str(game["id"])): str(game.get("title") or "")
        for game in database.get_all_games()
    }


def _total_size(root: str) -> tuple[int, int]:
    sources = list_sources(root)
    sizes = [_sizes(os.path.join(root, item.relative)) for item in sources]
    return len(sources), sum(sum(size.values()) for size in sizes)


def _missing_space(needed: int, folder: str) -> str:
    """Why `folder` cannot take `needed` bytes of backups, or ""."""
    path = folder or os.path.dirname(folders.default_root())
    free = shutil.disk_usage(path).free
    if needed <= free:
        return ""
    return msg(
        "tools.message.save_backups_need_space",
        needed=_format_size(needed),
        free=_format_size(free),
        missing=_format_size(needed - free),
    )


def plan_move(raw: object) -> dict[str, object]:
    """What a change to this folder means, for the confirmation. Changes nothing."""
    folder, error = validate_folder(raw)
    if error:
        return {"success": False, "error": error}
    current = folders.current_root()
    available = folders.is_available(current)
    plan: dict[str, object] = {
        "success": True,
        "folder": folder,
        "same": folder == folders.configured_folder() and available,
        "available": available,
        "count": 0,
        "bytes": 0,
    }
    if not available or plan["same"]:
        return plan
    try:
        plan["count"], size = _total_size(current)
        plan["bytes"] = size
        error = _missing_space(size, folder)
    except OSError as exc:
        error = msg(
            "tools.message.save_backups_cannot_read", reason=exc.strerror or exc
        )
    return {"success": False, "error": error} if error else plan


class SaveBackupMover:
    """Runs one move at a time in the app and answers whether one runs."""

    def __init__(
        self, on_end: Callable[[dict[str, object]], None] = lambda _detail: None
    ) -> None:
        # Gets the result of each move that the user started, not of a recovery.
        self._on_end: Callable[[dict[str, object]], None] = on_end
        self._number: int = 0
        self._lock: threading.Lock = threading.Lock()
        self._status: dict[str, object] = _idle_status()
        self._cancel: threading.Event = threading.Event()
        self._idle: threading.Event = threading.Event()
        self._idle.set()
        self._after: list[Callable[[], None]] = []
        self._thread: threading.Thread | None = None

    # The caller holds the locks that stop new save operations.
    def reserve(self, phase: str = "checking") -> bool:
        """Count as running from now on. False when a move already runs."""
        with self._lock:
            if self._status["running"]:
                return False
            self._cancel = threading.Event()
            self._idle.clear()
            self._status = {**_idle_status(), "running": True, "phase": phase}
            return True

    def release(self) -> None:
        """End a reservation that no job follows."""
        self._end()

    def moving(self) -> bool:
        with self._lock:
            return bool(self._status["running"])

    def wait_idle(self, timeout: float | None = None) -> bool:
        return self._idle.wait(timeout)

    def run_after(self, call: Callable[[], None]) -> bool:
        """Keep `call` for the end of the running move. False when none runs."""
        with self._lock:
            if not self._status["running"]:
                return False
            self._after.append(call)
            return True

    def status(self) -> dict[str, object]:
        with self._lock:
            return dict(self._status)

    def cancel(self) -> bool:
        with self._lock:
            if not self._status["can_cancel"]:
                return False
            self._cancel.set()
            return True

    def _set(self, **values: object) -> None:
        with self._lock:
            self._status.update(values)

    def _add_bytes(self, count: int) -> None:
        with self._lock:
            done = cast(int, self._status["done"]) + count
            # The Steam runner can add a backup after the total was counted.
            self._status["done"] = min(done, cast(int, self._status["total"]))

    def start(self, folder: str, *, without_moving: bool = False) -> None:
        """Move to the checked setting value `folder`. Needs `reserve()`."""
        self._number += 1
        self._set(number=self._number, wanted=folder)

        def job() -> None:
            self._change_folder(folder, without_moving)

        self._run(job, report=True)

    def recover(self) -> None:
        """Undo or finish a move that a stopped wLib left. Needs `reserve()`."""
        self._run(self._recover)

    def _run(self, job: Callable[[], None], *, report: bool = False) -> None:
        def work() -> None:
            try:
                job()
            except Exception as exc:
                _log.exception("The save backup move failed")
                self._set(
                    result="failed", error=str(exc) or msg("tools.message.move_failed")
                )
            finally:
                ended = self.status()
                self._end()
            if report:
                self._on_end(
                    {
                        "number": ended["number"],
                        "result": ended["result"],
                        "error": ended["error"],
                        "pending": ended["pending"],
                        "folder": ended["wanted"],
                    }
                )

        self._thread = threading.Thread(
            target=work, name="wlib-save-backup-move", daemon=True
        )
        self._thread.start()

    def _end(self) -> None:
        while True:
            with self._lock:
                calls, self._after = self._after, []
                if not calls:
                    self._status.update(running=False, can_cancel=False, phase="")
                    self._idle.set()
                    return
            for call in calls:
                try:
                    call()
                except Exception:
                    _log.exception("A step after the save backup move failed")

    def _recover(self) -> None:
        waiting = load_records()
        for record in list(waiting):
            if self._resolve(record):
                waiting = [item for item in waiting if item is not record]
                store_records(waiting)
        self._set(pending=bool(waiting))

    def _resolve(self, record: MoveRecord) -> bool:
        """Undo or finish a stored move. False keeps the record."""
        current = folders.current_root()
        # Never delete by a record that does not fit the folder in use.
        expected = record.source if record.phase == "copying" else record.target
        if not folders.same_folder(current, expected):
            return True
        move = BackupMove(record, titles=_game_titles())
        try:
            if record.phase == "copying":
                return move.undo()
            if not folders.is_available(current):
                return False
            if not os.path.isdir(record.source):
                return not folders.is_chosen_root(record.source)
            if _is_alias(record.source, record.target):
                return True
            return move.finish()
        except (*_FAILURES, MoveError) as exc:
            _log.warning("A save backup move is not finished: %s", exc)
            return False

    def _change_folder(self, folder: str, without_moving: bool) -> None:
        self._set(can_cancel=True)
        self._recover()
        # What is left waits for a drive that is away.
        waiting = load_records()
        old_root = folders.current_root()
        error = folders.prepare_root(folder)
        if error:
            self._set(result="failed", error=error)
            return
        new_root = folders.root_for_folder(folder)
        try:
            bring_back_set_aside(new_root)
            if without_moving or _is_alias(old_root, new_root):
                self._store_folder(folder, _after_switch(waiting, new_root))
                self._set(phase="cleaning", can_cancel=False, result="done")
                self._recover()
                return
            self._move(old_root, new_root, folder, waiting)
        except MoveCancelled:
            self._set(result="cancelled")
        except (*_FAILURES, MoveError) as exc:
            self._set(result="failed", error=_failure_text(exc))

    @staticmethod
    def _store_folder(folder: str, records: list[MoveRecord]) -> None:
        from core import database

        database.update_settings(
            {
                folders.FOLDER_SETTING: folder,
                folders.MOVE_SETTING: _records_json(records),
            }
        )

    def _move(
        self, old_root: str, new_root: str, folder: str, waiting: list[MoveRecord]
    ) -> None:
        record = MoveRecord(old_root, new_root)
        move = BackupMove(
            record,
            cancel=self._cancel,
            on_bytes=self._add_bytes,
            titles=_game_titles(),
            save=lambda: store_records([*waiting, record]),
        )
        try:
            bring_back_set_aside(old_root)
            total = _total_size(old_root)[1]
            error = _missing_space(total, folder)
            if error:
                raise MoveError(error)
            self._set(phase="copying", total=total)
            store_records([*waiting, record])
            move.copy_all()
            with self._lock:
                self._status["can_cancel"] = False
            if self._cancel.is_set():
                raise MoveCancelled
            for path in (new_root, os.path.dirname(new_root)):
                _sync_folder(path)
            switched = replace(record, phase="switched", created=[])
            later = _after_switch(waiting, new_root)
            self._store_folder(folder, [*later, switched])
            move.record = switched
        except BaseException:
            self._undo_failed(move, old_root, waiting)
            raise
        self._set(phase="cleaning", result="done")
        try:
            clean = move.finish()
        except (*_FAILURES, MoveError) as exc:
            _log.warning("Old save backups are not cleaned up yet: %s", exc)
            clean = False
        if clean:
            store_records(later)
        self._set(pending=bool(later) or not clean)

    def _undo_failed(
        self, move: BackupMove, old_root: str, waiting: list[MoveRecord]
    ) -> None:
        self._set(phase="undoing", can_cancel=False)
        try:
            # A failed commit can still have reached the disk: look before a delete.
            if folders.same_folder(folders.current_root(), old_root) and move.undo():
                store_records(waiting)
        except _FAILURES as exc:
            _log.warning("Copies of a stopped move stay until the next start: %s", exc)


def _after_switch(waiting: list[MoveRecord], new_root: str) -> list[MoveRecord]:
    """The earlier moves that still count once `new_root` is in use.

    Old folders are emptied into the folder in use, so their moves go on with
    the new one, except for `new_root` itself. A move that was never undone
    left only copies on a drive that is away; they stay there.
    """
    return [
        replace(record, target=new_root)
        for record in waiting
        if record.phase == "switched"
        and not folders.same_folder(record.source, new_root)
    ]


def _failure_text(exc: Exception) -> str:
    if isinstance(exc, MoveError):
        return str(exc)
    if isinstance(exc, OSError) and exc.strerror:
        return msg("tools.message.save_backups_not_moved", reason=exc.strerror)
    return msg("tools.message.save_backups_not_moved", reason=exc)

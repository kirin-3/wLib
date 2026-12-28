# SPDX-License-Identifier: GPL-3.0-or-later
"""Which folder holds wLib's data on this device.

Two folders matter (docs/architecture.md, "Platform Paths"):

- The *base folder* is the default place, or the user's `WLIB_DATA_DIR`.
- The *data folder* holds the library. It is the base folder, or the folder
  that `data-location.json` in the base folder names.

The choice is written only when `wlib.db` is in the chosen folder. So a chosen
folder without `wlib.db` is always a missing one, such as a drive that is not
connected, and wLib never starts an empty library in its place.

`main.py` asks `needs_start_step()` before it imports the rest of wLib, because
core/database.py reads the folder once, at import. This module uses the
standard library and `core/host_platform.py` only. The move itself is in
`core/data_folder_move.py`, the start step in `core/data_folder_start.py`.
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field, replace
from typing import Literal, cast

from core.data_choice import (
    CHOICE_FILE as CHOICE_FILE,
    Choice as Choice,
    chosen_folder as chosen_folder,
    current_choice as current_choice,
    forget_choices as forget_choices,
    read_choice as read_choice,
    read_object,
    same_path as same_path,
)
from core.host_platform import data_dir_override, get_base_data_dir, is_windows
from core.messages import msg, read_message, to_record

RECORD_FILE = "data-move.json"
LIST_FILE = "data-move-files.txt"
DATABASE_FILE = "wlib.db"
TEMPORARY_SUFFIX = ".tmp"

MSG_MOVING = msg("settings.message.wlib_moving_data_to_another_folder")

# requested: the user confirmed, wLib restarts for it.
# moving: a process works on it, or stopped while it did.
# moved: the new folder is in use, the old copy must still go.
# undo: the old folder is in use, the partial copy must still go.
# ended: nothing is left to do; the result waits until the user has seen it.
MoveState = Literal["requested", "moving", "moved", "undo", "ended"]
MoveAction = Literal["move", "use"]
MoveResult = Literal["", "done", "used", "failed", "cancelled"]

_STATES = frozenset({"requested", "moving", "moved", "undo", "ended"})
_ACTIONS = frozenset({"move", "use"})
_RESULTS = frozenset({"", "done", "used", "failed", "cancelled"})


# ── Files ────────────────────────────────────────────────────────────────


def sync_folder(path: str) -> None:
    """Write a folder's own entries to the disk, where the system can do that."""
    if is_windows():
        return
    with suppress(OSError):
        handle = os.open(path, os.O_RDONLY)
        try:
            os.fsync(handle)
        finally:
            os.close(handle)


def replace_file(source: str, target: str) -> None:
    """os.replace() with patience for a virus scanner (Windows)."""
    for attempt in range(10):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == 9 or not is_windows():
                raise
            time.sleep(0.1)


def write_text_atomic(path: str, text: str) -> None:
    """Write `text`, on the disk, or keep the old file. Never makes a folder."""
    # One fixed name: a stopped write is replaced by the next one.
    temporary = path + TEMPORARY_SUFFIX
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            _ = handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        replace_file(temporary, path)
    except OSError:
        # On a full drive, half a file would take the room for the next record.
        with suppress(OSError):
            os.remove(temporary)
        raise
    sync_folder(os.path.dirname(path))


# ── The choice ───────────────────────────────────────────────────────────


def write_choice(
    base: str, folder: str, *, token: str = "", created: bool = False
) -> None:
    """Use `folder` from the next start on. This is the only switch between two
    libraries, and it is one atomic step."""
    if not os.path.isfile(os.path.join(folder, DATABASE_FILE)):
        raise FileNotFoundError(
            msg("settings.message.there_no_wlib_library", folder=folder)
        )
    path = os.path.join(base, CHOICE_FILE)
    if same_path(folder, base) and not token:
        with suppress(FileNotFoundError):
            os.remove(path)
        sync_folder(base)
    else:
        payload: dict[str, object] = {"version": 1, "path": folder}
        if token:
            payload["move"] = token
        if created:
            payload["created"] = True
        write_text_atomic(path, json.dumps(payload) + "\n")
    forget_choices()


def nearest_folder(path: str) -> str:
    """`path`, or its nearest parent that exists; "" for none."""
    current = path
    while not os.path.isdir(current):
        parent = os.path.dirname(current)
        if parent == current:
            return ""
        current = parent
    return current


def drive_of(path: str) -> int | None:
    """A number for the drive that holds `path`, or would hold it."""
    try:
        return os.stat(nearest_folder(path)).st_dev
    except OSError:
        return None


def is_missing(folder: str) -> bool:
    """True when a chosen folder does not hold its library."""
    return not os.path.isfile(os.path.join(folder, DATABASE_FILE))


def is_chosen(folder: str) -> bool:
    """True for the data folder that the user chose in Settings. wLib never
    creates that folder or its database: it can be an empty mount point."""
    if data_dir_override():
        return False
    chosen = chosen_folder(get_base_data_dir())
    return bool(chosen) and same_path(chosen, folder)


def make_data_folder(folder: str) -> None:
    """Create the data folder, but refuse a chosen one that is missing."""
    if is_chosen(folder):
        if is_missing(folder):
            raise FileNotFoundError(
                2, msg("settings.message.data_folder_not_available"), folder
            )
        return
    os.makedirs(folder, exist_ok=True)


# ── The record of a change ───────────────────────────────────────────────


def new_token() -> str:
    return secrets.token_hex(8)


@dataclass(frozen=True)
class MoveRecord:
    """A change of the data folder that the user confirmed (`data-move.json`)."""

    source: str
    target: str
    action: MoveAction = "move"
    state: MoveState = "requested"
    token: str = field(default_factory=new_token)
    # wLib made the target folder.
    created: bool = False
    # wLib made the source folder in an earlier move, so it goes too.
    source_created: bool = False
    # Both folders have their marker file, and copying can have begun. Until
    # then the new folder holds nothing of this move.
    marked: bool = False
    # Size and time of the old wlib.db after its copy. A different file means
    # that another wLib used the old folder since then.
    database: tuple[int, int] | None = None
    # The same of the new wlib.db when the move finished it. Only a file that is
    # still like this may be deleted when the move is undone.
    copied: tuple[int, int] | None = None
    # The drive of the new folder when the user confirmed (drive_of()).
    device: int | None = None
    result: MoveResult = ""
    error: str = ""
    # Files that could not be deleted: where they are, and some of their names.
    left_in: str = ""
    left: tuple[str, ...] = ()
    left_count: int = 0
    # Another wLib used the library in `left_in`, so all of it stays for good.
    left_kept: bool = False
    # The user has read the result.
    seen: bool = False
    # The language of wLib when the user confirmed, for the window of the move.
    # "" is that of the computer, also in the file of an older wLib.
    language: str = ""


_record_lock = threading.RLock()


def _pair(value: object) -> tuple[int, int] | None:
    if not isinstance(value, list):
        return None
    numbers = [item for item in cast(list[object], value) if isinstance(item, int)]
    return (numbers[0], numbers[1]) if len(numbers) == 2 else None


def _record_from(data: Mapping[str, object]) -> MoveRecord | None:
    source, target, token = data.get("from"), data.get("to"), data.get("token")
    action, state = data.get("action"), data.get("state")
    result = data.get("result") or ""
    if (
        not isinstance(source, str)
        or not isinstance(target, str)
        or not isinstance(token, str)
        or not source
        or not target
        or not token.isalnum()
        or action not in _ACTIONS
        or state not in _STATES
        or result not in _RESULTS
    ):
        return None
    raw_left = data.get("left")
    left = (
        tuple(str(item) for item in cast(list[object], raw_left))
        if isinstance(raw_left, list)
        else ()
    )
    count = data.get("left_count")
    device = data.get("device")
    language = data.get("language")
    return MoveRecord(
        source=source,
        target=target,
        action=cast(MoveAction, action),
        state=cast(MoveState, state),
        token=token,
        created=data.get("created") is True,
        source_created=data.get("source_created") is True,
        marked=data.get("marked") is True,
        database=_pair(data.get("database")),
        copied=_pair(data.get("copied")),
        device=device if isinstance(device, int) else None,
        result=cast(MoveResult, result),
        error=read_message(str(data.get("error") or ""), data.get("error_message")),
        left_in=str(data.get("left_in") or ""),
        left=left,
        left_count=count if isinstance(count, int) else len(left),
        left_kept=data.get("left_kept") is True,
        seen=data.get("seen") is True,
        language=language if isinstance(language, str) else "",
    )


def read_record(base: str) -> MoveRecord | None:
    """The stored record. A file that cannot be read counts as none: the choice
    alone says which folder is in use."""
    try:
        data = read_object(os.path.join(base, RECORD_FILE))
    except (OSError, ValueError) as exc:
        print(f"[wLib] Ignoring the record of a data folder move: {exc}")
        return None
    return None if data is None else _record_from(data)


def write_record(base: str, record: MoveRecord) -> None:
    payload = {
        "version": 1,
        "from": record.source,
        "to": record.target,
        "action": record.action,
        "state": record.state,
        "token": record.token,
        "created": record.created,
        "source_created": record.source_created,
        "marked": record.marked,
        "database": list(record.database) if record.database else None,
        "copied": list(record.copied) if record.copied else None,
        "device": record.device,
        "result": record.result,
        "error": record.error,
        # The same as a message, which an older wLib ignores.
        "error_message": to_record(record.error),
        "left_in": record.left_in,
        "left": list(record.left),
        "left_count": record.left_count,
        "left_kept": record.left_kept,
        "seen": record.seen,
        "language": record.language,
    }
    with _record_lock:
        write_text_atomic(os.path.join(base, RECORD_FILE), json.dumps(payload) + "\n")


def change_record(
    base: str, token: str, change: Callable[[MoveRecord], MoveRecord]
) -> MoveRecord | None:
    """Rewrite the record of the move `token`; None when it is another one."""
    with _record_lock:
        record = read_record(base)
        if record is None or record.token != token:
            return None
        changed = change(record)
        if changed != record:
            write_record(base, changed)
        return changed


def remove_record(base: str) -> None:
    with _record_lock:
        for name in (RECORD_FILE, LIST_FILE):
            with suppress(FileNotFoundError):
                os.remove(os.path.join(base, name))


def mark_seen(base: str) -> None:
    """The user has read the result. A record with nothing left to do goes."""
    with _record_lock:
        record = read_record(base)
        if record is None or record.state in ("requested", "moving"):
            return
        if record.state == "ended":
            remove_record(base)
        elif not record.seen:
            write_record(base, replace(record, seen=True))


# ── The start ────────────────────────────────────────────────────────────


def needs_start_step() -> bool:
    """True when `core/data_folder_start.py` must run before wLib is imported.

    Without a choice this costs two failed file opens.
    """
    if data_dir_override():
        return False
    base = get_base_data_dir()
    choice = current_choice(base)
    record = read_record(base)
    if record is not None and record.state in ("requested", "moving"):
        return True
    if choice.broken or (choice.path and is_missing(choice.path)):
        return True
    # The Windows setup can leave a wish for the first start.
    return is_windows() and not choice.path and is_missing(base)

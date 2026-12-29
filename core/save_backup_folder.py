# SPDX-License-Identifier: GPL-3.0-or-later
"""Where save backups are stored on this device.

One place decides it: `<data dir>/save-backups` by default, or
`<chosen>/wLib save backups/<device folder>` when the user chose a folder.
The move between two places is in `core/save_backup_move.py`.

All settings here are device-local: never exported or synced, and
intentionally absent from `GENERAL_SETTINGS_KEYS` and `PATH_SETTINGS_KEYS`.
"""

from __future__ import annotations

import os
import re
import secrets
import socket
import sqlite3
import uuid
from collections.abc import Iterable
from contextlib import suppress

from core.drive_names import WINDOWS_RESERVED_NAMES
from core.host_platform import get_data_dir
from core.messages import msg

# Device-local settings keys.
FOLDER_SETTING = "save_backup_folder"
DEVICE_SETTING = "save_backup_device_folder"
MOVE_SETTING = "save_backup_move"

DEFAULT_FOLDER_NAME = "save-backups"
SUBFOLDER = "wLib save backups"  # i18n-ignore: name of a folder
# Backups of games that left the library, beside the other games' folders.
REMOVED_FOLDER = "removed"

MSG_UNAVAILABLE = msg("tools.message.save_backup_folder_not_available")
MSG_MOVING = msg("tools.message.save_backups_being_moved")

_HOST_NAME_LENGTH = 32
_TITLE_LENGTH = 60
_BAD_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]+')
_GAME_FOLDER = re.compile(r"([1-9][0-9]{0,17})(?: - .*)?", re.ASCII | re.DOTALL)


# ── The folder in use ────────────────────────────────────────────────────


def _read_setting(key: str) -> str:
    """The stored value, or "" when it was never set.

    Other database errors are raised: reading "" for a folder that the user
    chose would send the next backup to the default folder.
    """
    from core import database

    try:
        return (database.get_setting(key) or "").strip()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return ""
        raise


def configured_folder() -> str:
    """The folder that the user chose, or "" for the default."""
    return _read_setting(FOLDER_SETTING)


def default_root(data_dir: str | None = None) -> str:
    return os.path.join(data_dir or get_data_dir(), DEFAULT_FOLDER_NAME)


def _safe_name(text: str, length: int) -> str:
    """`text` as a part of a folder name that Windows and Linux both allow."""
    clean = text.encode("utf-8", "ignore").decode("utf-8")
    clean = _BAD_NAME_CHARS.sub("_", clean).strip(". ")[:length].rstrip(". ")
    if clean.split(".")[0].rstrip().upper() in WINDOWS_RESERVED_NAMES:
        clean = f"_{clean}"
    return clean


def device_folder_name() -> str:
    """This device's folder name, made once and then never changed.

    The random part keeps two computers with one name apart, and also a new
    install from the old one: game numbers start again after a reinstall.
    """
    stored = _read_setting(DEVICE_SETTING)
    if stored:
        return stored
    from core import database

    host = _safe_name(socket.gethostname(), _HOST_NAME_LENGTH) or "device"
    fresh = f"{host}-{secrets.token_hex(4)}"
    # Another process can store a name first; then that one counts.
    _before, name = database.modify_setting(
        DEVICE_SETTING, lambda current: None if (current or "").strip() else fresh
    )
    return (name or fresh).strip()


def root_for_folder(folder: str) -> str:
    """Where this device keeps its backups for the setting value `folder`."""
    if not folder:
        return default_root()
    return os.path.join(folder, SUBFOLDER, device_folder_name())


def current_root(data_dir: str | None = None) -> str:
    """Where save backups live now. Creates nothing."""
    folder = configured_folder()
    return root_for_folder(folder) if folder else default_root(data_dir)


def is_chosen_root(root: str) -> bool:
    """True for a root inside a folder that the user chose, by its path."""
    return os.path.basename(os.path.dirname(os.path.abspath(root))) == SUBFOLDER


def is_available(root: str) -> bool:
    """The default root always is. A chosen root must exist: wLib never makes
    it again later, because its drive can be missing."""
    return not is_chosen_root(root) or os.path.isdir(root)


def protected_folders() -> list[str]:
    """Folders that no game may use as its saves folder."""
    folder = configured_folder()
    chosen = [os.path.join(folder, SUBFOLDER)] if folder else []
    return [default_root(), *chosen]


# ── Folders of games ─────────────────────────────────────────────────────


def game_id_from_backup_dir(name: str) -> int | None:
    """12 for `12` and `12 - My Game`, or None for any other folder."""
    match = _GAME_FOLDER.fullmatch(name)
    return int(match.group(1)) if match else None


def new_game_folder_name(root: str, game_id: int, title: str) -> str:
    """The default root keeps `<id>`: older wLib versions read it there."""
    readable = _safe_name(title, _TITLE_LENGTH) if is_chosen_root(root) else ""
    return f"{int(game_id)} - {readable}" if readable else str(int(game_id))


def game_backup_dir(root: str, game_id: int, title: str = "") -> str:
    """The game's folder in `root`: the existing one, else the one to create.

    A folder is found by its game id, so a title change never hides backups.
    """
    plain = os.path.join(root, str(int(game_id)))
    if os.path.isdir(plain):
        return plain
    try:
        names = sorted(os.listdir(root))
    except OSError:
        names = []
    for name in names:
        path = os.path.join(root, name)
        if game_id_from_backup_dir(name) == int(game_id) and os.path.isdir(path):
            return path
    return os.path.join(root, new_game_folder_name(root, game_id, title))


# ── Paths ───────────────────────────────────────────


def identity(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def is_inside(path: str, parent: str) -> bool:
    """True when `path` is `parent` or below it, links resolved."""
    try:
        base = identity(parent)
        return os.path.commonpath([identity(path), base]) == base
    except ValueError:
        return False


def same_folder(a: str, b: str) -> bool:
    """True when both paths are one folder, also through a link or a bind mount."""
    if identity(a) == identity(b):
        return True
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


# ── A new folder from the user ───────────────────────────────────────────


def prepare_root(folder: str) -> str:
    """Create this device's folder in `folder` and check that it can be written.

    Returns an error for the user, or "". The default root is made on demand.
    """
    if not folder:
        try:
            os.makedirs(default_root(), exist_ok=True)
        except OSError as exc:
            return msg(
                "tools.message.cannot_create_save_backup_folder",
                reason=exc.strerror or exc,
            )
        return ""
    made: list[str] = []
    try:
        for path in (os.path.join(folder, SUBFOLDER), root_for_folder(folder)):
            if not os.path.isdir(path):
                os.mkdir(path)
                made.append(path)
        probe = os.path.join(
            root_for_folder(folder), f".wlib-write-test-{uuid.uuid4().hex}"
        )
        try:
            with open(probe, "xb") as handle:
                _ = handle.write(b"wlib")
        finally:
            with suppress(OSError):
                os.remove(probe)
    except OSError as exc:
        remove_empty(reversed(made))
        return msg(
            "tools.message.wlib_cannot_write_to_folder_reason",
            reason=exc.strerror or exc,
        )
    return ""


def remove_empty(paths: Iterable[str]) -> None:
    """Remove each of these folders that is empty; keep any other."""
    for path in paths:
        with suppress(OSError):
            os.rmdir(path)

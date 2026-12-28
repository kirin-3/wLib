# SPDX-License-Identifier: GPL-3.0-or-later
"""Checks a folder that the user chose for wLib's data, before anything changes.

Settings, the "folder is missing" window and the choice of the Windows MSI use
the same rules. `WLIB_DATA_DIR` skips them. Standard library only.
"""

from __future__ import annotations

import errno
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from typing import Literal

from core import data_folder as df
from core import filesystems
from core.data_folder_move import Listing, check_library, other_content
from core.host_platform import is_windows
from core.instance_lock import acquire_instance_lock
from core.messages import msg, size_text

SUBFOLDER = "wLib"
# Room for the file system's own data, the lists and the first start.
SPACE_RESERVE = 64 * 1024 * 1024
_BLOCK = 4096

NETWORK_CODE = "network_folder"
NETWORK_MESSAGE = msg("settings.message.folder_on_network_drive")

Action = Literal["same", "move", "use", "new"]


class FolderRefused(Exception):
    """wLib cannot use the folder; the message is safe to show the user."""

    def __init__(self, message: str, code: str = "folder_refused") -> None:
        super().__init__(message)
        self.code: str = code


@dataclass(frozen=True)
class FolderPlan:
    """What happens when the user confirms this folder."""

    action: Action
    # Where the data is then: the chosen folder, or `wLib` inside it.
    target: str
    bytes: int = 0
    free: int = 0
    # Other users of the computer may be able to read the files.
    exposed: bool = False


# ── Paths ────────────────────────────────────────────────────────────────


def _identity(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def is_inside(path: str, parent: str) -> bool:
    """True when `path` is `parent` or below it, links resolved."""
    try:
        base = _identity(parent)
        return os.path.commonpath([_identity(path), base]) == base
    except ValueError:
        return False


def _is_same_folder(a: str, b: str) -> bool:
    """Also true for one folder that is reached in two ways (a bind mount)."""
    if _identity(a) == _identity(b):
        return True
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _is_same_library(a: str, b: str) -> bool:
    if _is_same_folder(a, b):
        return True
    try:
        return os.path.samefile(
            os.path.join(a, df.DATABASE_FILE), os.path.join(b, df.DATABASE_FILE)
        )
    except OSError:
        return False


def program_folder() -> str:
    """The folder of this wLib. An update of the portable version replaces it."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ── What the drive can do ────────────────────────────────────────────────


def is_network_folder(path: str) -> bool:
    return filesystems.is_network_filesystem(path, windows=is_windows())


def is_memory_folder(path: str) -> bool:
    """A folder in memory, such as /tmp, is empty after a restart. In a Flatpak
    it is empty after each start."""
    return not is_windows() and filesystems.filesystem_type(path) in ("tmpfs", "ramfs")


def write_problem(folder: str) -> str:
    """Why wLib cannot write here, or ""."""
    try:
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".wlib-test-") as handle:
            _ = handle.write(b"wlib")
            handle.flush()
    except OSError as exc:
        return msg(
            "settings.message.wlib_cannot_write_to_folder", reason=exc.strerror or exc
        )
    return ""


def can_hold_links(folder: str) -> bool:
    """True when the drive stores symbolic links."""
    link = os.path.join(folder, f".wlib-test-{df.new_token()}")
    try:
        os.symlink("wlib-test", link)
        return os.readlink(link) == "wlib-test"
    except (OSError, NotImplementedError):
        return False
    finally:
        with suppress(OSError):
            os.remove(link)


def can_run_programs(folder: str) -> bool:
    """True when a program on the drive can start: the drive stores the
    permission and is not mounted with `noexec`."""
    script = os.path.join(folder, f".wlib-test-{df.new_token()}.sh")
    try:
        with open(script, "x", encoding="ascii") as handle:
            _ = handle.write("#!/bin/sh\nexit 0\n")
        os.chmod(script, 0o700)
        for _attempt in range(20):
            try:
                return (
                    subprocess.run(
                        [script],
                        check=False,
                        timeout=20,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    ).returncode
                    == 0
                )
            except OSError as exc:
                # Another thread started a process while the file was open.
                if exc.errno != errno.ETXTBSY:
                    return False
                time.sleep(0.05)
        return False
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        with suppress(OSError):
            os.remove(script)


def is_exposed(folder: str) -> bool:
    """True when other users of the computer may be able to read the files. The
    library holds saved logins, protected only by the permissions of its file."""
    if is_windows():
        profile = os.environ.get("USERPROFILE") or os.path.expanduser("~")
        return not is_inside(folder, profile)
    try:
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".wlib-test-") as handle:
            os.chmod(handle.name, 0o600)
            return bool(stat.S_IMODE(os.stat(handle.name).st_mode) & 0o077)
    except OSError:
        return True


def free_space(folder: str) -> int:
    return shutil.disk_usage(folder).free


def format_size(size: int) -> str:
    value = float(max(0, size))
    for unit in ("b", "kb", "mb"):
        if value < 1024:
            return size_text(int(value) if unit == "b" else value, unit)
        value /= 1024
    return size_text(value, "gb")


# ── The check ────────────────────────────────────────────────────────────


def _clean(raw: object) -> str:
    if not isinstance(raw, str) or not raw.strip() or "\0" in raw:
        raise FolderRefused(msg("settings.message.choose_folder_for_wlibs_data"))
    text = raw.strip()
    if is_windows() and filesystems.is_unc_path(text):
        # Before anything asks the server, which can take long.
        raise FolderRefused(NETWORK_MESSAGE, NETWORK_CODE)
    text = os.path.expanduser(text)
    if not os.path.isabs(text):
        raise FolderRefused(
            msg("internal.data_folder_check.data_folder_must_absolute_path")
        )
    return os.path.abspath(text)


def _pick_target(folder: str, base: str) -> str:
    """The folder itself when it is empty or holds a library, else `wLib` in it."""
    if not df.is_missing(folder):
        return folder
    if df.same_path(folder, base) or _is_same_folder(folder, base):
        found = other_content(base, is_base=True) if os.path.isdir(base) else []
        if found:
            names = ", ".join(found[:5]) + (", …" if len(found) > 5 else "")
            raise FolderRefused(
                msg(
                    "settings.message.default_folder_still_holds_other_files",
                    folder=base,
                    names=names,
                )
            )
        return base
    if not os.path.isdir(folder) or not other_content(folder, is_base=False):
        return folder
    target = os.path.join(folder, SUBFOLDER)
    if df.same_path(target, base):
        return _pick_target(base, base)
    if not df.is_missing(target) or not os.path.lexists(target):
        return target
    if not os.path.isdir(target):
        raise FolderRefused(msg("settings.message.is_a_file", path=target))
    if other_content(target, is_base=False):
        raise FolderRefused(
            msg("settings.message.already_holds_other_files", path=target)
        )
    return target


def _library_problem(folder: str) -> str:
    """Why the library in `folder` cannot be used, or ""."""
    try:
        lock = acquire_instance_lock(folder)
    except OSError as exc:
        return msg(
            "settings.message.wlib_cannot_write_to_folder", reason=exc.strerror or exc
        )
    if lock is None:
        return msg("settings.message.library_in_in_use_by_another", folder=folder)
    try:
        return check_library(folder)
    finally:
        lock.close()


def validate_data_folder(
    raw: object,
    *,
    base: str,
    current: str,
    protected: Sequence[tuple[str, str]] = (),
    contents: Callable[[], Listing] | None = None,
    create: bool = False,
) -> FolderPlan:
    """Check the folder in the order of the design (D8); raises FolderRefused.

    `current` is the data folder in use, `contents` lists it (None: there is no
    data to move, a new library starts). `protected` holds (folder, reason)
    pairs. With `create` the folder may be missing on a drive that is there.
    Changes nothing, except short test files.
    """
    folder = _clean(raw)
    exists = os.path.isdir(folder)
    if not exists and (
        not (create or df.same_path(folder, base))
        or os.path.lexists(folder)
        or not df.nearest_folder(folder)
    ):
        raise FolderRefused(msg("settings.message.folder_does_not_exist"))
    try:
        target = _pick_target(folder, base)
    except OSError as exc:
        raise FolderRefused(
            msg("settings.message.wlib_cannot_read_folder", reason=exc.strerror or exc)
        ) from exc
    for path in dict.fromkeys((folder, target)):
        if is_network_folder(path):
            raise FolderRefused(NETWORK_MESSAGE, NETWORK_CODE)
    if current and (
        df.same_path(target, current)
        or (os.path.isdir(target) and _is_same_library(target, current))
    ):
        return FolderPlan("same", current)
    is_base = df.same_path(target, base)
    if is_memory_folder(target):
        raise FolderRefused(msg("settings.message.folder_in_memory_and_empty"))
    places = [
        (current, msg("settings.message.folder_inside_wlibs_current_data_folder")),
        (
            "" if is_base else base,
            msg("settings.message.folder_inside_wlibs_default_data_folder"),
        ),
        (
            program_folder(),
            msg("settings.message.folder_inside_wlibs_program_folder"),
        ),
        *protected,
    ]
    for place, reason in places:
        if place and is_inside(target, place):
            raise FolderRefused(reason)
    probe = df.nearest_folder(target)
    problem = (
        write_problem(probe) if probe else msg("settings.message.folder_does_not_exist")
    )
    if problem:
        raise FolderRefused(problem)
    exposed = is_exposed(probe)
    if not df.is_missing(target):
        problem = _library_problem(target)
        if problem:
            raise FolderRefused(problem)
        return FolderPlan("use", target, exposed=exposed)
    if contents is None:
        # A new library soon holds a Wine prefix and tools.
        links = programs = not is_windows()
        listing = None
    else:
        listing = contents()
        links, programs = listing.links, listing.programs
    if links and not can_hold_links(probe):
        raise FolderRefused(
            msg("settings.message.drive_cannot_store_links_wine_prefix")
        )
    if not is_windows() and programs and not can_run_programs(probe):
        raise FolderRefused(msg("settings.message.programs_cannot_start_from_drive"))
    if listing is None:
        return FolderPlan("new", target, exposed=exposed)
    count = sum(1 for item in listing.entries if item.copy)
    needed = listing.bytes + count * _BLOCK + SPACE_RESERVE
    free = free_space(probe)
    if free < needed:
        raise FolderRefused(
            msg(
                "settings.message.drive_does_not_have_enough_free",
                needed=format_size(needed),
                missing=format_size(needed - free),
            ),
            "no_space",
        )
    return FolderPlan("move", target, listing.bytes, free, exposed)

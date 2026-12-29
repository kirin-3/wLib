# SPDX-License-Identifier: GPL-3.0-or-later
"""Install games from downloaded archives (.zip/.7z/.rar and tar archives) or one game file."""

from __future__ import annotations

import contextlib
import errno
import importlib
import io
import json
import logging
import ntpath
import os
import posixpath
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
import zlib
from collections.abc import Iterable, Callable, Mapping, Sequence
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple, Self, cast, override

from core import filesystems, unpack_memory
from core.archive_formats import (
    APPIMAGE_SUFFIX,
    ARCHIVE_SUFFIXES,
    TAR_COMPRESSION_MODULES,
    accepted_single_files,
    any_single_file_suffix,
    single_file_suffix,
    split_download_name,
)
from core.archive_formats import archive_family as _archive_family
from core.archive_formats import JUNK_NAMES as _JUNK_NAMES
from core.archive_formats import archive_suffix as archive_suffix
from core.archive_formats import fixed_junk_path as _fixed_junk_path
from core.archive_formats import junk_paths as junk_paths
from core.archive_volumes import RAR_OLD_RE as _RAR_OLD_RE
from core.archive_volumes import RAR_PART_RE as _RAR_PART_RE
from core.archive_volumes import SPLIT_RE as _SPLIT_RE
from core.archive_volumes import ZIP_SPAN_RE as _ZIP_SPAN_RE
from core.archive_volumes import VolumeSet as VolumeSet
from core.archive_volumes import archive_stem as archive_stem
from core.archive_volumes import volume_set as volume_set
from core.database import DEFAULT_LIBRARY_FOLDER_PATTERN
from core.drive_names import (
    WINDOWS_RESERVED_NAMES as _WINDOWS_RESERVED_NAMES,
    NameMapper,
    drive_limits_names,
    path_needs_drive_mapping,
    windows_safe_link_target,
)
from core.game_saves import (
    INFOLDER_SAVE_DIRS as INFOLDER_SAVE_DIRS,
    LOOSE_SAVE_PATTERNS as LOOSE_SAVE_PATTERNS,
    copy_folder_contents,
    infolder_save_relpaths as infolder_save_relpaths,
    is_within,
)
from core.filesystems import NETWORK_FS_TYPES as NETWORK_FS_TYPES
from core.install_prefixes import (
    PREFIX_IN_FOLDER,
    InstallPrefixes,
    holds_prefix,
    own_wine_prefixes,
)
from core.host_platform import (
    host_command,
    host_open_env,
    host_which,
    is_flatpak,
    no_console_window,
)
from core.messages import (
    msg,
    msg_count,
    msg_join,
    msg_list,
    size_text,
)
from core.versions import compare_versions, has_update

if TYPE_CHECKING:
    from core.database import LaunchTarget
    from core.added_files import ReplacedInstall
    from core.game_mods import UpdateCarry
    from core.downloads.queue import QueueJob

_INVALID_SEGMENT_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

ARCHIVE_EXTENSIONS = ARCHIVE_SUFFIXES
_ARCHIVE_TYPES = msg_list(
    (
        *(".zip", ".7z", ".rar", ".tar", ".tar.gz", ".tgz"),
        *(".tar.bz2", ".tbz2", ".tbz", ".tar.xz", ".txz"),
    ),
    "or",
)
UNSUPPORTED_FORMAT_MESSAGE = msg("add.archive.unsupported_format", types=_ARCHIVE_TYPES)
APPIMAGE_LINUX_MESSAGE = msg("downloads.file_type.linux_only_alone")
STAGING_PREFIX = ".wlib-staging-"
TRASH_PREFIX = ".wlib-trash-"
# Every wLib version names trash `TRASH_PREFIX + str(time.time_ns())`, which
# is 19 digits until the year 2286. The sweep deletes only names of this form,
# so a user's own `.wlib-trash-backup` folder stays.
_TRASH_NAME_RE = re.compile(re.escape(TRASH_PREFIX) + r"[0-9]{19}")
SCRATCH_PREFIX = ".wlib-scratch-"
# Local scratch must leave this much free so an install never fills the home disk.
SCRATCH_RESERVE_BYTES = 1024**3
# Without a listed size, assume an archive unpacks to at most this many times
# its own size before trusting local disk with it.
SCRATCH_UNKNOWN_SIZE_FACTOR = 4
# How often a scratch extraction checks that local disk still has the reserve.
SCRATCH_WATCH_SECONDS = 0.25
BUNDLED_7ZZ = "/app/bin/7zz"

# Network filesystems pay a server round trip (and, with sync exports, a disk
# commit) for every file create, close and attribute change. Installs into a
# library on one of these extract in parallel, stage 7z/rar output on local
# disk first, and remove the old version in the background.
NETWORK_IO_WORKERS = 16
# Zip members inflate in zlib, which releases the GIL, so local installs scale
# with cores too. The cap keeps huge machines from opening dozens of handles.
ZIP_MAX_WORKERS = 32
_COPY_CHUNK = 1024 * 1024
# os.open() is text mode on Windows unless asked otherwise.
_O_BINARY: int = getattr(os, "O_BINARY", 0)
# os.utime takes a file descriptor on POSIX only.
_UTIME_FD = os.utime in os.supports_fd

_log = logging.getLogger("wlib.archive")


class ArchiveInstallError(Exception):
    """Base failure for archive installs (message is user-facing)."""


class ArchivePasswordRequired(ArchiveInstallError):
    """Extraction failed because the archive needs a password and none was given."""

    error_code: str = "archive_password_required"

    def __init__(
        self,
        message: str = "",
    ) -> None:
        super().__init__(message or msg("add.archive.archive_needs_password"))


class ArchivePasswordWrong(ArchiveInstallError):
    """Extraction failed because the given archive password is wrong."""

    error_code: str = "archive_password_wrong"

    def __init__(self, message: str = "") -> None:
        super().__init__(message or msg("add.archive.archive_password_wrong"))


class InstallCancelled(ArchiveInstallError):
    """The user cancelled the install before the new version moved into place."""

    def __init__(self) -> None:
        super().__init__(msg("add.archive.install_cancelled"))


class NoLauncherChosenError(ArchiveInstallError):
    """An update's archive holds launch files, but none could be picked.

    `candidates` lists them as paths relative to the extracted archive, so the
    dialog can offer a choice and install again with `exe_relpath`.
    """

    def __init__(self, candidates: list[str]) -> None:
        super().__init__(
            msg("add.archive.no_launchable_file_could_picked_automatically")
        )
        self.candidates: list[str] = candidates


def _check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise InstallCancelled()


def tree_bytes(root: str) -> int:
    """Bytes of the regular files under root (symlinks not followed)."""
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            try:
                info = os.lstat(os.path.join(dirpath, name))
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                total += info.st_size
    return total


class _ExtractMeter:
    """Report how many bytes have landed in staging while extraction runs.

    Measuring the folder works the same for zipfile, 7-Zip, unrar and
    bsdtar, none of which needs to report progress itself.
    """

    def __init__(
        self, root: str, total: int | None, report: Callable[[int, int], None] | None
    ) -> None:
        self._root: str = root
        self._total: int = total if total and total > 0 else 0
        self._report: Callable[[int, int], None] | None = report
        self._stop: threading.Event = threading.Event()
        self._thread: threading.Thread | None = None

    def __enter__(self) -> _ExtractMeter:
        if self._report is not None:
            self._thread = threading.Thread(
                target=self._run, name="extract-meter", daemon=True
            )
            self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)

    def _run(self) -> None:
        interval = 1.0
        while not self._stop.wait(interval):
            started = time.monotonic()
            done = _tree_bytes(self._root)
            # Walking a large tree, or one on a network share, takes time the
            # extractor needs; keep the walks to a fifth of the wall clock.
            interval = max(1.0, (time.monotonic() - started) * 4)
            if self._report is not None:
                try:
                    # Never claim done before the extractor exits.
                    self._report(
                        min(done, self._total - 1) if self._total else done, self._total
                    )
                except Exception:
                    pass


class ZipMethodUnsupportedError(ArchiveInstallError):
    """A zip member uses a compression method Python cannot inflate."""


class ArchiveSafetyError(ArchiveInstallError):
    """Archive tried to write outside the destination."""


def sanitize_path_segment(segment: str) -> str:
    """Sanitize one path segment for Windows + Linux."""
    cleaned = _INVALID_SEGMENT_CHARS_RE.sub("_", segment)
    cleaned = cleaned.strip().strip(". ")
    cleaned = cleaned.strip()
    if not cleaned:
        return ""
    base = cleaned.split(".")[0].upper()
    if base in _WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    cleaned = re.sub(r"_+", "_", cleaned)
    return cleaned.strip()


def build_destination(
    library_folder: str,
    pattern: str,
    creator: str = "",
    title: str = "",
    version: str = "",
    engine: str = "",
    *,
    split_values: bool = False,
) -> str:
    """Compute `<library>/<pattern>` with token substitution + sanitizing."""
    base = os.path.abspath(os.path.expanduser((library_folder or "").strip()))
    raw_pattern = (pattern or "").strip() or DEFAULT_LIBRARY_FOLDER_PATTERN
    parts = re.split(r"[/\\]+", raw_pattern)
    tokens = {
        "creator": (creator or "").strip(),
        "title": (title or "").strip(),
        "version": (version or "").strip(),
        "engine": (engine or "").strip(),
    }
    segments: list[str] = []
    for part in parts:
        substituted = part
        for key, value in tokens.items():
            substituted = substituted.replace("{" + key + "}", value)
        substituted = re.sub(r"\{[^{}]*\}", "", substituted)
        subparts = re.split(r"[/\\]+", substituted) if split_values else [substituted]
        for sub in subparts:
            cleaned = sanitize_path_segment(sub)
            if cleaned:
                segments.append(cleaned)
    if not segments:
        fallback = sanitize_path_segment(tokens["title"])
        segments.append(fallback or "game")
    if base:
        return os.path.join(base, *segments)
    return os.path.join(*segments)


def destination_forms(
    library_folder: str,
    pattern: str,
    creator: str = "",
    title: str = "",
    version: str = "",
    engine: str = "",
) -> list[str]:
    """Destination path, followed by the pre-fix split form when it differs."""
    current = build_destination(
        library_folder, pattern, creator, title, version, engine
    )
    legacy = build_destination(
        library_folder, pattern, creator, title, version, engine, split_values=True
    )
    return [current, legacy] if legacy != current else [current]


def suggest_library_folder(
    old_exe: str,
    pattern: str,
    creator: str,
    title: str,
    version: str,
    engine: str,
    downloads_folder: str = "",
) -> str:
    """Library folder to offer for a game installed outside every library folder.

    Strips the folder pattern's segments from the previous install path, so
    `.../InProgress/Dev/Title/0.4/Game.exe` with `{creator}/{title}/{version}`
    gives `.../InProgress`. When the path does not follow the pattern, the
    parent of the executable's folder is used. A drive root, the home folder,
    and the Downloads folder are never suggested ("" then).
    """
    if not old_exe:
        return ""
    sentinel = os.path.abspath(os.sep + "wlib-base")
    exe_dir = os.path.dirname(os.path.abspath(old_exe))
    suggestion = ""
    for dest in destination_forms(sentinel, pattern, creator, title, version, engine):
        relative = os.path.relpath(dest, sentinel)
        segments = [
            part for part in re.split(r"[/\\]+", relative) if part and part != "."
        ]
        if not segments:
            continue
        current = exe_dir
        while True:
            parts = [p for p in re.split(r"[/\\]+", current) if p]
            if len(parts) > len(segments) and [
                p.casefold() for p in parts[-len(segments) :]
            ] == [seg.casefold() for seg in segments]:
                suggestion = current
                for _ in segments:
                    suggestion = os.path.dirname(suggestion)
                break
            parent = os.path.dirname(current)
            if parent == current:
                break
            current = parent
        if suggestion:
            break
    if not suggestion:
        suggestion = os.path.dirname(exe_dir)
    suggestion_real = _real(suggestion)
    refused = {_real("~"), _real(os.path.join("~", "Downloads"))}
    if downloads_folder:
        refused.add(_real(downloads_folder))
    if _is_root(suggestion_real) or suggestion_real in refused:
        return ""
    return suggestion


def _first_items(items: Iterable[str], limit: int) -> str:
    """ "a, b, c", or "a, b, c…" when there are more than `limit`."""
    found = list(items)
    names = msg_list(found[:limit])
    return msg_join((names, "…"), "") if len(found) > limit else names


def check_volume_set(volumes: VolumeSet) -> None:
    """Refuse a multi-part archive with parts missing or ambiguous, naming them."""
    if volumes.complete:
        return
    if volumes.ambiguous:
        raise ArchiveInstallError(
            msg(
                "add.archive.parts_ambiguous",
                names=_first_items(map(os.path.basename, volumes.ambiguous), 4),
            )
        )
    raise ArchiveInstallError(
        msg_count(
            "add.archive.parts_missing",
            len(volumes.missing),
            parts=_first_items(map(str, volumes.missing), 5),
        )
    )


def archive_format(archive_path: str) -> str:
    """'zip' | '7z' | 'rar' | 'tar' | '' based on the file extension.

    Split archives (`.7z.001`, `.zip.001`) and spanned zips (`.zip` with
    `.z01`...) need 7-Zip, so they report '7z'. Any part of a spanned zip
    or an old-style `.rar` + `.r00` set reports the format of its set, found
    the same letter-case-blind way as `volume_set`.
    """
    lower = (archive_path or "").lower()
    name = os.path.basename(lower)
    split = _SPLIT_RE.match(name)
    if split:
        return "rar" if split.group("base").endswith(".rar") else "7z"
    family = _archive_family(lower)
    if family == "zip" or (
        not family and (_ZIP_SPAN_RE.match(name) or _RAR_OLD_RE.match(name))
    ):
        volumes = volume_set(archive_path)
        if volumes is not None and volumes.kind == "zip_span":
            return "7z"
        if volumes is not None and volumes.kind == "rar_old":
            return "rar"
    return family


def single_file_problem(path: str) -> str:
    """Why the install dialog cannot install `path`, or "" for a single game file.

    Only for a file that is not an archive. The user chose it, so its name
    decides and its content is not checked.
    """
    if single_file_suffix(path, by_hand=True):
        return ""
    if any_single_file_suffix(path) == APPIMAGE_SUFFIX:
        return APPIMAGE_LINUX_MESSAGE
    return msg(
        "add.archive.unsupported_file_type",
        archives=_ARCHIVE_TYPES,
        files=msg_list(accepted_single_files(), "or"),
    )


# What wLib adds to a finished download's name: `-<job id>` when the name was
# taken (a DLsite file adds its number), and `<job id>-` before a DLsite file.
_JOB_ID_PREFIX_RE = re.compile(r"^[0-9a-f]{32}-(?=.)")
_JOB_ID_SUFFIX_RE = re.compile(r"(?<=.)-[0-9a-f]{32}(?:-\d+)?$")


def single_file_name(path: str) -> str:
    """The name a single game file is installed under.

    Only names of files in wLib's own download folders lose the job id that
    wLib added; a user's file keeps its name.
    """
    from core.downloads import roots

    name = os.path.basename(path)
    if not roots.is_inside_known_area(path, "staging"):
        return name
    stem, suffix = split_download_name(name)
    stem = _JOB_ID_SUFFIX_RE.sub("", _JOB_ID_PREFIX_RE.sub("", stem, count=1))
    return f"{stem}{suffix}"


def _is_windows(platform: str | None = None) -> bool:
    if platform is not None:
        return platform.lower().startswith("win")
    return sys.platform.startswith("win")


def _writable_in_sandbox(folder: str) -> bool:
    """True when `folder`, or its nearest existing parent, is writable here.

    The library folder may not exist yet; installs create it.
    """
    current = os.path.abspath(os.path.expanduser(folder))
    while not os.path.exists(current):
        parent = os.path.dirname(current)
        if parent == current:
            return False
        current = parent
    return os.access(current, os.W_OK)


def library_folder_status(path: str, is_default: bool) -> dict[str, object]:
    available = _writable_in_sandbox(path)
    free: int | None = None
    if available:
        parent = os.path.abspath(os.path.expanduser(path))
        while not os.path.exists(parent):
            parent = os.path.dirname(parent)
        try:
            free = shutil.disk_usage(parent).free
        except OSError:
            available = False
    return {
        "path": path,
        "is_default": is_default,
        "available": available,
        "free_bytes": free,
    }


def detect_archive_tool(
    archive_path: str,
    *,
    platform: str | None = None,
    library_folder: str = "",
    password: str = "",
) -> tuple[str | None, str | None]:
    """Return (tool, error) for an archive.

    `.zip` and tar archives need no tool → (None, None). Flatpak prefers its bundled 7zz
    when the archive and destination are accessible in the sandbox. Otherwise search
    `7zz`/`7z`/`7za`, then `unrar` (rar only), then `bsdtar`, plus the
    Windows `Program Files\\7-Zip` paths. For `.rar`, a 7-Zip without RAR
    support comes last. Uses `host_which` and
    `os.path.isfile` so tests can monkeypatch them.
    """
    fmt = archive_format(archive_path)
    if fmt in ("zip", "tar"):
        return None, None
    if fmt not in ("7z", "rar"):
        return None, msg(
            "add.archive.unsupported_archive_format",
            path=archive_path or msg("add.archive.none"),
        )

    if (
        is_flatpak()
        and os.path.isfile(BUNDLED_7ZZ)
        and os.path.isfile(archive_path)
        and (not library_folder or _writable_in_sandbox(library_folder))
    ):
        return BUNDLED_7ZZ, None

    without_rar: str | None = None
    for candidate in ("7zz", "7z", "7za"):
        found = host_which(candidate)
        if found and (fmt == "7z" or _seven_zip_unpacks_rar(found)):
            return found, None
        without_rar = without_rar or found
    if fmt == "rar":
        found = _unrar()
        if found:
            return found, None
    # bsdtar opens one file; it cannot follow the parts of a multi-part set
    # and libarchive cannot decrypt password-protected .7z or .rar archives.
    multi_part = volume_set(archive_path) is not None
    bsdtar = None if multi_part else host_which("bsdtar")
    if bsdtar and not password:
        return bsdtar, None
    if _is_windows(platform):
        found = _windows_7zip()
        if found:
            return found, None
    if without_rar:
        # It still unpacks RAR archives stored without compression.
        return without_rar, None
    if _is_windows(platform):
        return None, msg("add.archive.install_7_zip_to_extract_7z")
    if password and bsdtar:
        return (
            None,
            msg("add.archive.install_7_zip_for_password"),
        )
    if multi_part:
        return None, msg("add.archive.install_7_zip_for_parts")
    if fmt == "rar":
        return (
            None,
            msg("add.archive.install_unrar_7_zip_with_rar"),
        )
    return None, msg("add.archive.install_7_zip_7z_or_bsdtar")


# The RAR decoder in the "Codecs:" list of `7z i`. A 7-Zip without it (Debian's
# 7zip without 7zip-rar) still lists RAR as a format, but fails every
# compressed file with "Unsupported Method".
_SEVEN_ZIP_RAR_CODEC_RE = re.compile(r"\b40305\s+Rar5\s*$", re.M)
# RAR in the "Formats:" list. Fedora's 7zip leaves it out too, so it cannot
# even list a RAR archive.
_SEVEN_ZIP_RAR_FORMAT_RE = re.compile(r"\bRar5?\s+rar\b")


def _seven_zip_info(tool: str) -> str:
    try:
        completed = _run_tool(tool, ["i"], build_host_open_env())
    except OSError:
        return ""
    return completed.stdout or ""


def _seven_zip_unpacks_rar(tool: str) -> bool:
    return bool(_SEVEN_ZIP_RAR_CODEC_RE.search(_seven_zip_info(tool)))


def _no_rar_format_failure(
    tool: str, archive_path: str, what: str, password: str
) -> ArchiveInstallError | None:
    """A better error than 7-Zip's "Cannot open the file as archive" when the
    cause is a 7-Zip without the RAR format, not a damaged archive."""
    if archive_format(archive_path) != "rar":
        return None
    info = _seven_zip_info(tool)
    if not info or _SEVEN_ZIP_RAR_FORMAT_RE.search(info):
        return None
    # bsdtar reads neither (see detect_archive_tool).
    needs_unrar = bool(password) or volume_set(archive_path) is not None
    if needs_unrar:
        return ArchiveInstallError(msg("add.archive.no_rar_support_unrar", what=what))
    return ArchiveInstallError(msg("add.archive.no_rar_support", what=what))


def _unrar() -> str | None:
    """RARLAB's unrar. Debian's unrar-free takes the same name, but its listing
    has another format and it reads few archives."""
    found = host_which("unrar")
    if found and os.path.basename(os.path.realpath(found)) == "unrar-free":
        return None
    return found


def _windows_7zip() -> str | None:
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    for base in (program_files, program_files_x86):
        candidate = os.path.join(base, "7-Zip", "7z.exe")
        try:
            if os.path.isfile(candidate):
                return candidate
        except OSError:
            continue
    return None


def find_7zip_tool(
    archive_path: str, *, platform: str | None = None, library_folder: str = ""
) -> str | None:
    """A 7-Zip binary for zips Python can't inflate (Deflate64, LZMA, ...)."""
    if (
        is_flatpak()
        and os.path.isfile(BUNDLED_7ZZ)
        and os.path.isfile(archive_path)
        and (not library_folder or _writable_in_sandbox(library_folder))
    ):
        return BUNDLED_7ZZ
    for candidate in ("7zz", "7z", "7za"):
        found = host_which(candidate)
        if found:
            return found
    return _windows_7zip() if _is_windows(platform) else None


def _is_absolute_entry(entry: str) -> bool:
    normalized = entry.replace("\\", "/")
    if os.path.isabs(entry) or os.path.isabs(normalized):
        return True
    if normalized.startswith("/"):
        return True
    # Windows drive-absolute (C:/, C:\), drive-relative (C:foo), or UNC (//server).
    if re.match(r"^[a-zA-Z]:", entry) or re.match(r"^[a-zA-Z]:", normalized):
        return True
    return False


def check_archive_entry_safe(entry: str, *, allow_reserved: bool = False) -> None:
    """Raise ArchiveSafetyError for absolute paths, `..` components, or device names."""
    if not entry or entry.strip() == "":
        raise ArchiveSafetyError(
            msg("add.archive.archive_entry_has_empty_name", entry=repr(entry))
        )
    if "\x00" in entry:
        raise ArchiveSafetyError(
            msg("add.archive.archive_entry_contains_null_byte", entry=repr(entry))
        )
    normalized = entry.replace("\\", "/")
    if _is_absolute_entry(entry) or _is_absolute_entry(normalized):
        raise ArchiveSafetyError(
            msg("add.archive.archive_entry_unsafe_absolute_path", entry=repr(entry))
        )
    parts = [p for p in normalized.split("/") if p not in ("", ".")]
    if not parts:
        raise ArchiveSafetyError(
            msg("add.archive.archive_entry_unsafe", entry=repr(entry))
        )
    if any(p == ".." for p in parts):
        raise ArchiveSafetyError(
            msg("add.archive.archive_entry_unsafe", entry=repr(entry))
        )
    # Windows strips trailing dots and spaces from every path component before
    # it resolves `..`, so ".. " (or "..." / ".. .") leaves the destination
    # just like "..". Reject components made only of dots and spaces.
    if any(not p.strip(". ") for p in parts):
        raise ArchiveSafetyError(
            msg("add.archive.archive_entry_unsafe", entry=repr(entry))
        )
    if not allow_reserved:
        for part in parts:
            # A colon starts a device stream on Windows (CON:foo, COM1:data), so
            # the reserved-name check must look at the part before it as well.
            base = part.split(".")[0].split(":")[0].rstrip(" ").upper()
            if base in _WINDOWS_RESERVED_NAMES:
                raise ArchiveSafetyError(
                    msg(
                        "add.archive.archive_entry_uses_reserved_device_name",
                        entry=repr(entry),
                    )
                )


def _target_inside_staging(staging: str, entry: str) -> str:
    normalized = entry.replace("\\", "/")
    # Strip a trailing slash for directories; join handles the rest.
    target = os.path.abspath(os.path.join(staging, normalized))
    staging_real = os.path.abspath(staging)
    if target != staging_real and not target.startswith(staging_real + os.sep):
        raise ArchiveSafetyError(
            msg("add.archive.archive_entry_unsafe", entry=repr(entry))
        )
    return target


def build_host_open_env() -> dict[str, str]:
    """Env for archive subprocesses (no bundled libraries or Qt settings)."""
    return host_open_env()


def filesystem_type(path: str, *, mountinfo: str = "/proc/self/mountinfo") -> str:
    """Filesystem type of the mount holding `path` ("" when unknown)."""
    return "" if _is_windows() else filesystems.filesystem_type(path, mountinfo)


def is_network_filesystem(path: str) -> bool:
    return filesystems.is_network_filesystem(path, windows=_is_windows())


def usable_cpu_count() -> int:
    """CPU cores this process may run on (affinity-aware on Linux)."""
    if sys.platform == "linux":
        try:
            return max(1, len(os.sched_getaffinity(0)))
        except OSError:
            pass
    return max(1, os.cpu_count() or 1)


def _fchmod(fd: int, mode: int) -> None:
    """os.fchmod, which Windows Python 3.12 lacks (callers skip Windows)."""
    if sys.platform != "win32":
        os.fchmod(fd, mode)


_SPECIAL_MODE_BITS = stat.S_ISUID | stat.S_ISGID | stat.S_ISVTX


def _installable_mode(mode: int) -> int:
    """`mode` without setuid, setgid or sticky bits, and readable by its owner."""
    return (mode & ~_SPECIAL_MODE_BITS) | stat.S_IRUSR


def _windows_name_key(target: str) -> str:
    """The file Windows actually opens for `target`.

    Windows matches names case-insensitively, drops trailing dots and spaces
    from each component and treats `name:stream` as a stream of `name`, so
    entries that differ only that way land on one file.
    """
    parts = target.replace("\\", "/").split("/")
    return "/".join(p.split(":")[0].rstrip(". ").casefold() for p in parts)


def zip_extract_workers(network: bool) -> int:
    """Parallel zip writers: one per usable core.

    Network shares keep at least NETWORK_IO_WORKERS, because there the
    workers mostly wait on server round trips rather than use a core.
    """
    workers = min(usable_cpu_count(), ZIP_MAX_WORKERS)
    return max(workers, NETWORK_IO_WORKERS) if network else workers


def _exec_mode(name: str, head: bytes, mode: int) -> int:
    """apply_execute_bits()'s rule, decided from bytes already in hand."""
    if mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH):
        return mode
    lower = os.path.basename(name).lower()
    if not (lower.endswith((".sh", ".x86", ".x86_64")) or head[:4] == b"\x7fELF"):
        return mode
    new_mode = mode | stat.S_IXUSR
    if mode & stat.S_IRGRP:
        new_mode |= stat.S_IXGRP
    if mode & stat.S_IROTH:
        new_mode |= stat.S_IXOTH
    return new_mode


def _empty_dir(path: str) -> None:
    """Remove everything inside `path`, keeping the folder itself."""
    with os.scandir(path) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                shutil.rmtree(entry.path)
            else:
                os.unlink(entry.path)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view) :]


def _interleave_by_folder[T](items: list[T], key: Callable[[T], str]) -> list[T]:
    """Round-robin across folders.

    The kernel serialises creates inside one folder, so parallel workers that
    all write into the same folder would queue on its lock.
    """
    buckets: dict[str, list[T]] = {}
    for item in items:
        buckets.setdefault(os.path.dirname(key(item)), []).append(item)
    queues = [list(reversed(b)) for b in buckets.values()]
    out: list[T] = []
    while queues:
        for q in queues:
            out.append(q.pop())
        queues = [q for q in queues if q]
    return out


def _run_parallel[T](func: Callable[[T], None], items: list[T], workers: int) -> None:
    """Run func over items; the first failure stops new work and is raised."""
    if workers <= 1 or len(items) <= 1:
        for item in items:
            func(item)
        return
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(func, item) for item in items]
        done, pending = wait(futures, return_when=FIRST_EXCEPTION)
        for fut in pending:
            _ = fut.cancel()
        for fut in done:
            exc = fut.exception()
            if exc is not None:
                raise exc


def copy_tree_parallel(
    src_root: str,
    dst_root: str,
    workers: int,
    cancel: threading.Event | None = None,
    on_bytes: Callable[[int], None] | None = None,
    *,
    hard_links: bool = False,
) -> int:
    """Copy an extracted tree into an existing empty folder.

    Modes are set when each file is created (no separate chmod round trip)
    and modification times are kept, as direct extraction would leave them.
    Symlinks are recreated as links; install_archive() re-checks them in
    staging afterwards. Returns the number of files copied.

    `on_bytes(n)`, when given, is called from the worker threads after each
    chunk is written, with the size of that chunk.

    With `hard_links`, names in the tree that share one file are linked again
    in the copy, as direct extraction would leave them, so the copy takes no
    more room than the source. A name that cannot be linked is copied.
    """
    dirs: list[str] = []
    files: list[str] = []

    def _walk_failed(exc: OSError) -> None:
        # A folder that cannot be listed would arrive empty; a move then
        # deletes the original, so stop instead.
        raise exc

    for root, dirnames, filenames in os.walk(src_root, onerror=_walk_failed):
        rel_root = os.path.relpath(root, src_root).replace(os.sep, "/")
        rel_root = "" if rel_root == "." else rel_root
        dirnames[:] = [d for d in dirnames if d.casefold() not in _JUNK_NAMES]
        for d in dirnames:
            path = os.path.join(root, d)
            if os.path.islink(path):
                files.append(posixpath.join(rel_root, d))
            else:
                dirs.append(posixpath.join(rel_root, d))
        files.extend(posixpath.join(rel_root, f) for f in filenames)
    junk = junk_paths([*files, *(d + "/" for d in dirs)])
    files = [rel for rel in files if rel not in junk]
    # Later names of a hard-linked file -> the first name, which is copied.
    linked: list[tuple[str, str]] = []
    if hard_links:
        first_names: dict[tuple[int, int], str] = {}
        unlinked: list[str] = []
        for rel in files:
            st = os.lstat(os.path.join(src_root, rel))
            if stat.S_ISREG(st.st_mode) and st.st_nlink > 1:
                first = first_names.setdefault((st.st_dev, st.st_ino), rel)
                if first != rel:
                    linked.append((rel, first))
                    continue
            unlinked.append(rel)
        files = unlinked
    for rel in dirs:  # os.walk is top-down, so parents come first
        mode = stat.S_IMODE(os.lstat(os.path.join(src_root, rel)).st_mode)
        os.mkdir(os.path.join(dst_root, rel), mode | stat.S_IRWXU)

    windows = _is_windows()
    refused_links: list[tuple[str, str]] = []

    def _copy(rel: str) -> None:
        _check_cancel(cancel)
        src = os.path.join(src_root, rel)
        dst = os.path.join(dst_root, rel)
        st = os.lstat(src)
        if stat.S_ISLNK(st.st_mode):
            link = os.readlink(src)
            if windows:
                attributes: int = getattr(st, "st_file_attributes", 0)
                _create_windows_symlink(
                    link,
                    dst,
                    bool(attributes & stat.FILE_ATTRIBUTE_DIRECTORY),
                    refused_links,
                )
            else:
                os.symlink(link, dst)
            return
        if not stat.S_ISREG(st.st_mode):
            return  # extractors don't produce devices or FIFOs we want to keep
        mode = stat.S_IMODE(st.st_mode)
        fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, mode)
        try:
            with open(src, "rb") as f:
                while chunk := f.read(_COPY_CHUNK):
                    _write_all(fd, chunk)
                    if on_bytes is not None:
                        on_bytes(len(chunk))
            # Shares that don't store modes or times (some SMB, rclone) may
            # refuse these; 7-Zip extracting there ignores that too.
            try:
                if stat.S_IMODE(os.fstat(fd).st_mode) != mode:
                    _fchmod(fd, mode)  # create mode is filtered by the umask
                if _UTIME_FD:
                    os.utime(fd, ns=(st.st_atime_ns, st.st_mtime_ns))
            except OSError:
                pass
        finally:
            os.close(fd)
        if not _UTIME_FD:  # Windows can't set times through a file descriptor
            try:
                os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
            except OSError:
                pass

    _run_parallel(_copy, _interleave_by_folder(files, key=lambda r: r), workers)
    for rel, first in linked:
        _check_cancel(cancel)
        try:
            os.link(os.path.join(dst_root, first), os.path.join(dst_root, rel))
        except OSError:
            _copy(rel)  # the share cannot store hard links
    if refused_links:
        _copy_refused_symlinks(refused_links, dst_root)
    # Folder times last: creating their entries above bumped them.
    for rel in reversed(dirs):
        st = os.lstat(os.path.join(src_root, rel))
        try:
            os.utime(os.path.join(dst_root, rel), ns=(st.st_atime_ns, st.st_mtime_ns))
        except OSError:
            pass
    return len(files) + len(linked)


_stamp_lock = threading.Lock()
_last_stamp = 0


def unique_stamped_path(folder: str, prefix: str) -> str:
    """`folder/<prefix><time_ns>`, a name that does not exist yet.

    Windows' clock can return the same time_ns() for calls close together, so
    two folders set aside in one tick got one name and the second rename
    failed. Each call gets a larger number than the last one in this process,
    and a number taken on disk is skipped. The number stays a time_ns() value
    (19 digits), so the trash sweep still knows the name.
    """
    global _last_stamp
    with _stamp_lock:
        stamp = max(time.time_ns(), _last_stamp + 1)
        while os.path.lexists(os.path.join(folder, f"{prefix}{stamp}")):
            stamp += 1
        _last_stamp = stamp
    return os.path.join(folder, f"{prefix}{stamp}")


_trash_lock = threading.Lock()
_trash_in_flight: set[str] = set()


def _start_trash_delete(trash: str) -> None:
    """Delete a trash folder on a daemon thread, at most once at a time."""
    with _trash_lock:
        if trash in _trash_in_flight:
            return
        _trash_in_flight.add(trash)

    def _delete() -> None:
        try:
            errors = remove_tree_collect(trash)
            if errors:
                _log.warning(
                    "Could not fully remove old version %s: %s", trash, errors[0]
                )
        finally:
            with _trash_lock:
                _trash_in_flight.discard(trash)

    threading.Thread(target=_delete, name="wlib-trash", daemon=True).start()


def defer_remove_tree(path: str, trash_root: str) -> bool:
    """Rename `path` into `trash_root` and delete it on a background thread.

    Returns False (nothing renamed) when the rename is impossible, e.g. the
    folders sit on different filesystems; callers then delete synchronously.
    Leftovers from an interrupted delete are swept by sweep_trash().
    """
    if not trash_root:
        return False
    trash = unique_stamped_path(trash_root, TRASH_PREFIX)
    try:
        os.rename(path, trash)
    except OSError:
        return False
    _start_trash_delete(trash)
    return True


def sweep_trash(library_folder: str) -> int:
    """Restart background deletes of `.wlib-trash-<ns>` folders left by a crash.

    Only names that wLib makes (the prefix and a 19-digit time) count; other
    folders that start with the prefix are not wLib's and are kept.
    """
    started = 0
    try:
        base = os.path.abspath(os.path.expanduser(library_folder))
        if not os.path.isdir(base):
            return 0
        for name in os.listdir(base):
            if not _TRASH_NAME_RE.fullmatch(name):
                continue
            candidate = os.path.join(base, name)
            if os.path.isdir(candidate) and not os.path.islink(candidate):
                _start_trash_delete(candidate)
                started += 1
    except OSError:
        return started
    return started


def trash_root_for(path: str, library_folders: Sequence[str]) -> str:
    """Deepest library folder holding `path` ("" when none does).

    Trash only goes where sweep_trash() looks, so an old version outside every
    library folder is deleted synchronously instead.
    """
    real = _real(path)
    best = ""
    for folder in library_folders:
        folder_real = _real(folder) if folder else ""
        if (
            folder_real
            and real != folder_real
            and _is_within(real, folder_real)
            and len(folder_real) > len(best)
        ):
            best = folder_real
    return best


def _scratch_parent() -> str:
    from core.host_platform import get_data_subdir

    return get_data_subdir("install-scratch")


def _sweep_stale_scratch(parent: str) -> None:
    """Remove scratch left behind by a crashed install a day or more ago."""
    try:
        names = os.listdir(parent)
    except OSError:
        return
    for name in names:
        if not name.startswith(SCRATCH_PREFIX):
            continue
        old = os.path.join(parent, name)
        try:
            stale = time.time() - os.lstat(old).st_mtime > 86400
        except OSError:
            continue
        if stale:
            cleanup_staging_dir(old)


def _scratch_free_bytes(parent: str) -> int | None:
    try:
        return shutil.disk_usage(parent).free
    except OSError:
        return None


def _extract_tool_via_local_scratch(
    extract: Callable[[str, threading.Event], object],
    archive_path: str,
    staging: str,
    workers: int,
    required_bytes: int | None,
    cancel: threading.Event | None = None,
) -> bool:
    """Run `extract(folder, stop)` into local scratch, then copy into staging.

    Used for the extractors that write one file at a time (7-Zip, unrar and
    tarfile), which are slow on a network share. `extract` must stop with
    InstallCancelled when `stop` is set.

    Returns False without extracting when local disk can't hold the archive;
    the caller then extracts straight into staging. An archive whose unpacked
    size is unknown is budgeted at a multiple of its own size. That budget
    is only a guess, so extraction is stopped when local disk falls below
    the reserve (or fills up); staging is still empty then, and False sends
    the caller to direct extraction too.
    """
    parent = _scratch_parent()
    try:
        needed = required_bytes
        if not needed or needed <= 0:
            needed = os.path.getsize(archive_path) * SCRATCH_UNKNOWN_SIZE_FACTOR
        os.makedirs(parent, exist_ok=True)
        _sweep_stale_scratch(parent)
        if shutil.disk_usage(parent).free < needed + SCRATCH_RESERVE_BYTES:
            return False
        scratch = tempfile.mkdtemp(prefix=SCRATCH_PREFIX, dir=parent)
    except (OSError, ArchiveInstallError):
        return False
    stop = threading.Event()
    low_space = threading.Event()
    done = threading.Event()

    def _watch() -> None:
        while not done.wait(SCRATCH_WATCH_SECONDS):
            if cancel is not None and cancel.is_set():
                stop.set()
                return
            free = _scratch_free_bytes(parent)
            if free is not None and free < SCRATCH_RESERVE_BYTES:
                low_space.set()
                stop.set()
                return

    watcher = threading.Thread(target=_watch, name="wlib-scratch-watch", daemon=True)
    try:
        watcher.start()
        try:
            _ = extract(scratch, stop)
        except ArchiveSafetyError:
            raise
        except ArchiveInstallError:
            _check_cancel(cancel)
            free = _scratch_free_bytes(parent)
            if not low_space.is_set() and (
                free is None or free >= SCRATCH_RESERVE_BYTES
            ):
                raise
            _log.warning(
                "Local install scratch ran low on space; extracting %s on the library drive instead",
                os.path.basename(archive_path),
            )
            return False
        finally:
            done.set()
            watcher.join()
        try:
            _ = apply_execute_bits(scratch)
        except OSError:
            pass
        _check_cancel(cancel)
        _ = copy_tree_parallel(scratch, staging, workers, cancel, hard_links=True)
    finally:
        cleanup_staging_dir(scratch)
    return True


def _zip_raw_name(info: zipfile.ZipInfo) -> bytes | None:
    """Stored name bytes of an entry whose name zipfile read as cp437.

    None when the name needs no second decoding: the UTF-8 flag (bit 11) is
    set, or a valid Info-ZIP Unicode Path extra field (0x7075) gave zipfile
    the real name already. That name can hold letters cp437 does not have,
    so it must never be encoded back to cp437.
    """
    if info.flag_bits & 0x800:
        return None
    raw = info.orig_filename.encode("cp437")
    extra = info.extra
    while len(extra) >= 4:
        kind = int.from_bytes(extra[0:2], "little")
        size = int.from_bytes(extra[2:4], "little")
        data = extra[4 : 4 + size]
        if (
            kind == 0x7075
            and len(data) >= 5
            and data[0] == 1
            and int.from_bytes(data[1:5], "little") == zlib.crc32(raw)
        ):
            return None
        extra = extra[4 + size :]
    # zipfile also ends the name at the first null byte.
    return raw.split(b"\0", 1)[0]


def _zip_name_encoding(infos: list[zipfile.ZipInfo]) -> str:
    """Encoding of the names stored without the UTF-8 flag (bit 11).

    zipfile reads those as cp437. Most such archives were made with UTF-8
    names anyway; Japanese Windows tools write Shift-JIS (cp932). One encoding
    is chosen for the whole archive so a cp437 name is never half-converted.
    """
    raw = [
        name
        for info in infos
        if (name := _zip_raw_name(info)) is not None and not name.isascii()
    ]
    for encoding in ("utf-8", "cp932"):
        try:
            for name in raw:
                _ = name.decode(encoding)
        except UnicodeError:
            continue
        return encoding
    return "cp437"


def _zip_entry_name(info: zipfile.ZipInfo, encoding: str = "utf-8") -> str:
    """Entry name, decoding names stored without the UTF-8 flag with `encoding`."""
    name = info.filename
    raw = _zip_raw_name(info) if encoding != "cp437" else None
    if raw is not None:
        try:
            name = raw.decode(encoding)
        except UnicodeError:
            pass
    return name.replace("\\", "/")


def _log_renamed_entries(archive_path: str, changes: Sequence[tuple[str, str]]) -> None:
    """Log one summary line when drive limits caused archive entries to be renamed."""
    if not changes:
        return
    examples = ", ".join(f"{old} -> {new}" for old, new in changes[:5])
    more = "…" if len(changes) > 5 else ""
    _log.info(
        "Renamed %d archive %s for drive limits in %s: %s%s",
        len(changes),
        "entry" if len(changes) == 1 else "entries",
        os.path.basename(archive_path),
        examples,
        more,
    )


def extract_zip(
    archive_path: str,
    staging_dir: str,
    *,
    workers: int = 1,
    exec_bits: bool = False,
    cancel: threading.Event | None = None,
    password: str = "",
    limit_names: bool = False,
) -> int:
    """Extract a zip into staging with per-entry validation.

    Returns the number of entries extracted. Raises ArchiveSafetyError for
    traversal entries and ArchiveInstallError for corrupt or encrypted archives.

    Each file's mode is set as it is created rather than with a later chmod.
    With `exec_bits`, the apply_execute_bits() rule (execute bits and owner
    write) is applied from the bytes being written, so no second pass has to
    reopen every file. `workers` > 1
    inflates and writes files concurrently, which uses spare cores locally and
    hides per-file latency on network filesystems.
    """
    os.makedirs(staging_dir, exist_ok=True)
    count = 0
    encrypted = False
    pwd_bytes = password.encode("utf-8") if password else None
    logged_changes: list[tuple[str, str]] = []
    try:
        with zipfile.ZipFile(archive_path, "r") as zf:
            infos = zf.infolist()
            name_encoding = _zip_name_encoding(infos)
            # Pre-validate every entry before writing anything.
            names: list[str] = []
            for info in infos:
                if info.flag_bits & 0x1:
                    encrypted = True
                    if not password:
                        raise ArchivePasswordRequired()
                name = _zip_entry_name(info, name_encoding)
                if name == "" or (name.endswith("/") and name.strip("/") == ""):
                    raise ArchiveSafetyError(
                        msg("add.archive.archive_entry_unsafe", entry=repr(name))
                    )
                check_archive_entry_safe(name, allow_reserved=limit_names)
                if not limit_names:
                    # With limit_names, Windows abspath turns reserved names like
                    # CON.txt into \\.\CON before NameMapper renames them; the
                    # mapped path is checked below before any folder or file write.
                    _ = _target_inside_staging(staging_dir, name)
                names.append(name)
            check_archive_entries_no_collisions(names)
            junk = junk_paths(names)
            mapper = NameMapper() if limit_names else None
            mapped_names: list[str] = []
            for name in names:
                if mapper is not None:
                    mapped = mapper.map(name, is_dir=name.endswith("/"))
                    check_archive_entry_safe(mapped)
                    orig_norm = "/".join(
                        p
                        for p in name.replace("\\", "/").split("/")
                        if p not in ("", ".")
                    )
                    if mapped != orig_norm and name not in junk:
                        logged_changes.append((orig_norm, mapped))
                    mapped_names.append(mapped)
                else:
                    mapped_names.append(name)
            # Folders first (sorted, so parents precede children), then files.
            folders: set[str] = set()
            all_files: list[tuple[zipfile.ZipInfo, str, str]] = []
            for info, orig_name, mapped in zip(infos, names, mapped_names, strict=True):
                target = _target_inside_staging(staging_dir, mapped)
                if orig_name.endswith("/"):
                    folders.add(target)
                    continue
                folders.add(os.path.dirname(target) or staging_dir)
                all_files.append((info, orig_name, target))
            folder_keys = {os.path.normcase(folder).casefold() for folder in folders}
            for _info, _orig_name, target in all_files:
                if os.path.normcase(target).casefold() in folder_keys:
                    name = os.path.relpath(target, staging_dir)
                    raise ArchiveSafetyError(
                        msg("add.archive.archive_has_file_and_folder", name=repr(name))
                    )
            files: list[tuple[zipfile.ZipInfo, str]] = [
                (info, target)
                for info, orig_name, target in all_files
                if orig_name not in junk
            ]
            count = sum(name.endswith("/") and name not in junk for name in names)
            for folder in sorted(folders):
                rel = os.path.relpath(folder, staging_dir).replace(os.sep, "/")
                if _fixed_junk_path(rel):
                    continue
                os.makedirs(folder, exist_ok=True)

            windows = _is_windows()
            if windows and workers > 1:
                # Entries the collision check allows can still name one file
                # on Windows ("a.txt" and "a.txt."). Writing those from two
                # threads would interleave them; one worker keeps the old
                # last-one-wins result.
                keys = {_windows_name_key(target) for _info, target in files}
                if len(keys) != len(files):
                    workers = 1
            # All workers share one ZipFile: reopening it per thread would
            # parse the whole central directory again in every worker. Reads
            # of the shared file are serialized by zipfile's own lock, and
            # inflating runs in parallel. Opening and closing members update
            # an unlocked reference count, so those two steps take this lock.
            member_lock = threading.Lock()

            def _write(item: tuple[zipfile.ZipInfo, str]) -> None:
                _check_cancel(cancel)
                info, target = item
                archive_mode = (info.external_attr >> 16) & 0o7777
                mode = _installable_mode(archive_mode) if archive_mode else 0
                # Symlink entries are written as plain files holding the link
                # text, so a zip can't plant links (deliberate, see design).
                with member_lock:
                    src = zf.open(info, "r", pwd=pwd_bytes)
                try:
                    chunk = src.read(_COPY_CHUNK)
                    head = chunk[:4]
                    fd = os.open(
                        target,
                        os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _O_BINARY,
                        mode if (mode and not windows) else 0o666,
                    )
                    try:
                        while chunk:
                            _write_all(fd, chunk)
                            # A cancel also stops inside one large member.
                            _check_cancel(cancel)
                            chunk = src.read(_COPY_CHUNK)
                        if not windows:
                            current = stat.S_IMODE(os.fstat(fd).st_mode)
                            wanted = mode or current
                            if exec_bits:
                                # Owner write too: games write saves and
                                # configs into their own folder.
                                wanted = _exec_mode(target, head, wanted) | stat.S_IWUSR
                            if wanted != current:
                                try:
                                    _fchmod(fd, wanted)
                                except OSError:
                                    pass
                    finally:
                        os.close(fd)
                finally:
                    with member_lock:
                        src.close()

            order = (
                _interleave_by_folder(files, key=lambda it: it[1])
                if workers > 1
                else files
            )
            _run_parallel(_write, order, workers)
            count += len(files)
    except NotImplementedError as exc:
        detail = _sanitize_error_detail(str(exc), password)
        raise ZipMethodUnsupportedError(
            msg("add.archive.archive_uses_compression_method_wlib_cant", reason=detail)
        ) from exc
    except (zipfile.BadZipFile, RuntimeError, EOFError, zlib.error) as exc:
        text = str(exc)
        if _PASSWORD_ERROR_RE.search(text):
            raise _password_failure(password) from exc
        if encrypted and password:
            raise ArchivePasswordWrong() from exc
        detail = _sanitize_error_detail(text, password)
        raise ArchiveInstallError(
            msg("add.archive.archive_corrupt_or_incomplete", reason=detail)
        ) from exc
    check_symlinks_inside_staging(staging_dir)
    _log_renamed_entries(archive_path, logged_changes)
    return count


class _TarReader(io.RawIOBase):
    """The compressed archive file as tarfile reads it.

    Each read reports (compressed bytes read, archive size) and stops with
    InstallCancelled once `cancel` is set, so a cancel works inside one large
    member too.
    """

    def __init__(
        self,
        raw: io.BufferedReader,
        size: int,
        progress: Callable[[int, int], None] | None,
        cancel: threading.Event | None,
    ) -> None:
        super().__init__()
        self._raw: io.BufferedReader = raw
        self._size: int = size
        self._progress: Callable[[int, int], None] | None = progress
        self._cancel: threading.Event | None = cancel
        self._done: int = 0
        self._last_report: float = 0.0

    @override
    def readable(self) -> bool:
        return True

    @override
    def readinto(self, buffer: memoryview | bytearray) -> int:  # pyright: ignore[reportIncompatibleMethodOverride]
        _check_cancel(self._cancel)
        count = self._raw.readinto(buffer)
        self._done += count
        if self._progress is not None:
            now = time.monotonic()
            if self._done >= self._size or now - self._last_report >= 0.5:
                self._last_report = now
                try:
                    self._progress(min(self._done, self._size), self._size)
                except Exception:
                    pass
        return count


def _tar_codec_error(archive_path: str) -> str:
    """The error for a compressed tar whose codec this Python lacks, or ""."""
    suffix = archive_suffix(archive_path)
    module = TAR_COMPRESSION_MODULES.get(suffix)
    if not module:
        return ""
    try:
        _ = importlib.import_module(module)
    except ImportError:
        return msg("add.archive.archive_type_unreadable", suffix=suffix)
    return ""


def _tar_decompressor(raw: io.RawIOBase, magic: bytes) -> io.BufferedIOBase | None:
    """A checksum-checking reader for a gzip, bzip2 or xz tar, or None.

    tarfile's stream mode never checks the gzip CRC and stops at the tar end
    marker, before a bzip2 or xz stream's own check. These readers verify the
    check when they are read to the end, which extract_tar() does. None means
    plain tar, or a codec this Python lacks (tarfile then reports it).
    """
    # Each BufferedReader is made only when used: dropping one closes `raw`.
    try:
        if magic.startswith(b"\x1f\x8b"):
            import gzip

            return gzip.GzipFile(fileobj=io.BufferedReader(raw, _COPY_CHUNK), mode="rb")
        if magic.startswith(b"BZh"):
            import bz2

            return bz2.BZ2File(io.BufferedReader(raw, _COPY_CHUNK), "rb")
        if magic.startswith(b"\xfd7zXZ\x00"):
            import lzma

            return lzma.LZMAFile(io.BufferedReader(raw, _COPY_CHUNK), "rb")
    except ImportError:
        return None
    return None


def _disk_full(exc: BaseException) -> bool:
    return isinstance(exc, OSError) and exc.errno in (
        errno.ENOSPC,
        getattr(errno, "EDQUOT", -1),
    )


_DISK_FULL_MESSAGE = msg("add.archive.drive_full_while_extracting")


# The parameter of TarInfo.fromtarfile hides the module name inside it.
_TarHeaderError = tarfile.HeaderError
_TarReadError = tarfile.ReadError


class _StrictTarInfo(tarfile.TarInfo):
    """Fail on a broken member header instead of ending the archive there.

    After the first member, tarfile takes a header with a bad checksum or a
    cut-off header as the end of the archive, so the extraction would report
    success with only the earlier members. Zero blocks and the end of the
    data still end the archive normally.
    """

    @classmethod
    @override
    def fromtarfile(cls, tarfile: tarfile.TarFile) -> Self:
        try:
            return super().fromtarfile(tarfile)
        except _TarHeaderError as exc:
            # The subclasses are not in the type stubs.
            if type(exc).__name__ in ("InvalidHeaderError", "TruncatedHeaderError"):
                raise _TarReadError(
                    msg("add.archive.archive_has_broken_member_header", reason=exc)
                ) from exc
            raise


def extract_tar(
    archive_path: str,
    staging_dir: str,
    *,
    progress: Callable[[int, int], None] | None = None,
    cancel: threading.Event | None = None,
    limit_names: bool = False,
) -> int:
    """Extract a tar archive (plain, gzip, bzip2 or xz) into staging.

    Reads the archive once, in stream mode, so a compressed archive is not
    decompressed again for each member. Each member is checked before it is
    written: the same name rules as the other formats, no two members that
    land on one file, no special files, and hard links only to a file that
    was extracted earlier. The tarfile "data" filter then refuses links out
    of staging and clears setuid and group/other write bits. Returns the
    number of members extracted.
    """
    codec_error = _tar_codec_error(archive_path)
    if codec_error:
        raise ArchiveInstallError(codec_error)
    os.makedirs(staging_dir, exist_ok=True)
    windows = _is_windows()
    real_staging = os.path.realpath(staging_dir)

    def _resolved_key(path: str) -> str:
        # Key by where the member lands after earlier symlinks in staging
        # are followed (the data filter allows links that stay inside), so
        # "d/f" and "link-to-d/f" collide. The last part is not followed.
        target = os.path.join(staging_dir, *path.split("/"))
        parent = os.path.realpath(os.path.dirname(target))
        landed = os.path.join(parent, os.path.basename(target))
        rel = os.path.relpath(landed, real_staging).replace(os.sep, "/")
        return _windows_name_key(rel) if (windows or limit_names) else rel

    # Key -> True for a folder, False for anything else.
    seen: dict[str, bool] = {}
    seen_raw: dict[str, bool] = {}
    files: set[str] = set()
    # Symlinks Windows refused, made as copies once every member is out.
    copies: list[tuple[str, str]] = []
    mapper = NameMapper() if limit_names else None
    logged_changes: list[tuple[str, str]] = []
    count = 0
    try:
        size = os.path.getsize(archive_path)
        with open(archive_path, "rb") as raw:
            magic = raw.read(6)
            _ = raw.seek(0)
            reader = _TarReader(raw, size, progress, cancel)
            unpacked = _tar_decompressor(reader, magic)
            source: io.IOBase = unpacked if unpacked is not None else reader
            tar_mode = "r|" if unpacked is not None else "r|*"
            with tarfile.open(
                fileobj=source, mode=tar_mode, tarinfo=_StrictTarInfo
            ) as tf:
                for member in tf:
                    _check_cancel(cancel)
                    name = member.name
                    # `tar -C dir .` stores the root itself as "./"; it names
                    # staging, so there is nothing to write for it.
                    if member.isdir() and not [
                        p
                        for p in name.replace("\\", "/").split("/")
                        if p not in ("", ".")
                    ]:
                        continue
                    check_archive_entry_safe(name, allow_reserved=limit_names)
                    if not limit_names:
                        # Mapped entries are checked after NameMapper renames
                        # Windows reserved device names (e.g. CON.txt -> _CON.txt).
                        _ = _target_inside_staging(staging_dir, name)
                    path = posixpath.normpath(name.replace("\\", "/"))
                    is_dir = member.isdir()
                    if mapper is not None:
                        raw_key = path.casefold()
                        earlier_raw = seen_raw.get(raw_key)
                        if earlier_raw is not None and not (earlier_raw and is_dir):
                            raise ArchiveSafetyError(
                                msg(
                                    "add.archive.archive_has_duplicate_or_colliding_entry",
                                    entry=repr(name),
                                )
                            )
                        seen_raw[raw_key] = is_dir
                    if not (
                        is_dir or member.isreg() or member.issym() or member.islnk()
                    ):
                        raise ArchiveSafetyError(
                            msg(
                                "add.archive.archive_entry_device_or_special_file",
                                entry=repr(name),
                            )
                        )
                    mapped_linkname = member.linkname
                    if member.islnk():
                        link = member.linkname
                        check_archive_entry_safe(link, allow_reserved=limit_names)
                        link_path = posixpath.normpath(link.replace("\\", "/"))
                        if mapper is not None:
                            earlier_mapped = mapper.lookup(link_path)
                            resolved_link = (
                                earlier_mapped
                                if earlier_mapped is not None
                                else windows_safe_link_target(link_path)
                            )
                            link_key = _resolved_key(resolved_link)
                            mapped_linkname = resolved_link
                        else:
                            link_key = _resolved_key(link_path)
                        if link_key not in files:
                            raise ArchiveSafetyError(
                                msg(
                                    "add.archive.archive_hard_link_does_not_point",
                                    name=repr(name),
                                )
                            )
                    if mapper is not None:
                        mapped_path = mapper.map(path, is_dir=is_dir)
                        check_archive_entry_safe(mapped_path)
                        _ = _target_inside_staging(staging_dir, mapped_path)
                        key = _resolved_key(mapped_path)
                    else:
                        mapped_path = path
                        key = _resolved_key(path)
                    earlier = seen.get(key)
                    if earlier is not None and not (earlier and is_dir):
                        raise ArchiveSafetyError(
                            msg(
                                "add.archive.archive_has_duplicate_or_colliding_entry",
                                entry=repr(name),
                            )
                        )
                    seen[key] = is_dir
                    if member.isreg() or member.islnk():
                        files.add(key)
                    if mapper is not None:
                        if member.issym():
                            mapped_linkname = windows_safe_link_target(member.linkname)
                        if (
                            mapped_path != member.name
                            or mapped_linkname != member.linkname
                        ):
                            member = member.replace(
                                name=mapped_path, linkname=mapped_linkname
                            )
                    if _fixed_junk_path(path) or _fixed_junk_path(key):
                        # The data filter normally runs inside extract(). Check
                        # even skipped links for escapes and other unsafe targets.
                        _ = tarfile.data_filter(member, staging_dir)
                        continue
                    if mapper is not None and mapped_path != path:
                        logged_changes.append((path, mapped_path))
                    if windows and member.issym():
                        _extract_windows_symlink(member, staging_dir, copies)
                    else:
                        tf.extract(member, staging_dir, filter="data")
                    count += 1
            if unpacked is not None:
                # Read to the end so the gzip CRC (or bzip2/xz check) is
                # verified; a corrupt archive must not install.
                while unpacked.read(_COPY_CHUNK):
                    pass
        _copy_refused_symlinks(copies, staging_dir)
    except tarfile.FilterError as exc:
        raise ArchiveSafetyError(
            msg("add.archive.archive_entry_unsafe", entry=exc)
        ) from exc
    except ArchiveInstallError:
        raise
    except tarfile.CompressionError as exc:
        raise ArchiveInstallError(
            msg("add.archive.compression_unreadable", reason=exc)
        ) from exc
    except OSError as exc:
        if _disk_full(exc):
            raise ArchiveInstallError(_DISK_FULL_MESSAGE) from exc
        raise ArchiveInstallError(
            msg("add.archive.extraction_failed_reason", reason=exc)
        ) from exc
    except (tarfile.TarError, EOFError, KeyError, zlib.error, ValueError) as exc:
        raise ArchiveInstallError(
            msg("add.archive.extraction_failed_reason", reason=exc)
        ) from exc
    except Exception as exc:
        # lzma.LZMAError; lzma itself may be missing from the build.
        if type(exc).__name__ == "LZMAError":
            raise ArchiveInstallError(
                msg("add.archive.extraction_failed_reason", reason=exc)
            ) from exc
        raise
    check_symlinks_inside_staging(staging_dir)
    _log_renamed_entries(archive_path, logged_changes)
    return count


def _extract_windows_symlink(
    member: tarfile.TarInfo, staging_dir: str, copies: list[tuple[str, str]]
) -> None:
    """Make a tar symlink on Windows, or note it to copy later.

    Windows makes symlinks only for an admin or in Developer Mode. tarfile
    then copies the link target, which a stream read cannot reach again
    ("seeking backwards is not allowed"). The data filter checks the link
    first, as for the other members.
    """
    checked = tarfile.data_filter(member, staging_dir)
    target = os.path.join(staging_dir, *checked.name.replace("\\", "/").split("/"))
    if os.path.lexists(target):
        raise ArchiveSafetyError(
            msg(
                "add.archive.archive_has_duplicate_or_colliding_entry",
                entry=repr(member.name),
            )
        )
    os.makedirs(os.path.dirname(target), exist_ok=True)
    link = checked.linkname.replace("/", os.sep)
    source = os.path.normpath(os.path.join(os.path.dirname(target), link))
    _create_windows_symlink(link, target, os.path.isdir(source), copies)


def _create_windows_symlink(
    link: str, target: str, is_directory: bool, copies: list[tuple[str, str]]
) -> None:
    try:
        os.symlink(link, target, target_is_directory=is_directory)
    except OSError:
        source = os.path.normpath(os.path.join(os.path.dirname(target), link))
        copies.append((target, source))


def _copy_refused_symlinks(copies: list[tuple[str, str]], staging_dir: str) -> None:
    """Copy each refused symlink's target to the link's place.

    Repeats while copies succeed, so a link to a link that is copied later
    still gets its file. A link whose target is not in the archive is left
    out, as it would point nowhere.
    """
    staging_real = os.path.realpath(staging_dir)
    pending = list(copies)
    while pending:
        waiting: list[tuple[str, str]] = []
        for target, source in pending:
            source_real = os.path.realpath(source)
            if not is_within_real(source_real, staging_real):
                raise ArchiveSafetyError(
                    msg(
                        "add.archive.archive_link_points_outside_archive",
                        entry=repr(target),
                    )
                )
            target_real = os.path.realpath(target)
            if os.path.isfile(source_real):
                if os.path.lexists(target):
                    raise ArchiveSafetyError(
                        msg(
                            "add.archive.archive_has_duplicate_or_colliding_entry",
                            entry=repr(target),
                        )
                    )
                _ = shutil.copy2(source_real, target)
            elif os.path.isdir(source_real):
                if is_within_real(target_real, source_real) or is_within_real(
                    source_real, target_real
                ):
                    raise ArchiveSafetyError(
                        msg(
                            "add.archive.archive_link_points_into_itself",
                            entry=repr(target),
                        )
                    )
                # Later members may have gone "through" the link name into a
                # real folder; both names then get every file, as with a link.
                written_through = os.path.isdir(target)
                _ = shutil.copytree(
                    source_real, target, symlinks=True, dirs_exist_ok=True
                )
                if written_through:
                    _ = shutil.copytree(
                        target, source_real, symlinks=True, dirs_exist_ok=True
                    )
            else:
                waiting.append((target, source))
        if len(waiting) == len(pending):
            for target, _source in waiting:
                _log.warning(
                    "Archive link %s points to no file; it was left out", target
                )
            return
        pending = waiting


_PASSWORD_ERROR_RE = re.compile(
    r"wrong\s+password|incorrect\s+password|bad\s+password|encrypted|password|passphrase",
    re.I,
)


def _sanitize_error_detail(detail: str, password: str) -> str:
    if password and password in detail:
        return msg("add.archive.command_failed")
    return detail


def _password_failure(password: str) -> ArchiveInstallError:
    if password:
        return ArchivePasswordWrong()
    return ArchivePasswordRequired()


# The archive type in 7-Zip's output.
_RAR_TYPE_RE = re.compile(r"^Type = Rar5?\s*$", re.M)


def _tool_failure(
    completed: subprocess.CompletedProcess[str],
    what: str,
    *,
    password: str = "",
) -> ArchiveInstallError:
    raw_detail = (
        (completed.stderr or "").strip()
        or (completed.stdout or "").strip()
        or msg("add.archive.exit", code=completed.returncode)
    )
    if _PASSWORD_ERROR_RE.search(raw_detail):
        return _password_failure(password)
    if "Unsupported Method" in raw_detail and _RAR_TYPE_RE.search(
        completed.stdout or ""
    ):
        return ArchiveInstallError(msg("add.archive.rar_unreadable", what=what))
    detail = _sanitize_error_detail(raw_detail, password)
    return ArchiveInstallError(msg("add.archive.tool_error", what=what, detail=detail))


def _ending_signal(returncode: int, tool: str) -> int:
    """The signal that ended the tool; 0 when it ended by itself."""
    if returncode < 0:
        return -returncode
    # flatpak-spawn reports a signal on the host as 128 + its number.
    if is_flatpak() and tool != BUNDLED_7ZZ and 128 < returncode <= 192:
        return returncode - 128
    return 0


def _killed_failure(
    completed: subprocess.CompletedProcess[str], what: str, tool: str, need: int
) -> ArchiveInstallError | None:
    """The tool was ended by a signal: it printed no error of its own, and
    its output so far is only 7-Zip's banner. SIGKILL almost always comes
    from the kernel's out-of-memory killer (or a container's memory limit).
    ``need`` is the memory the archive's largest dictionary takes, 0 when
    unknown."""
    number = _ending_signal(completed.returncode, tool)
    if not number:
        return None
    try:
        name = signal.Signals(number).name
    except ValueError:
        name = msg("add.archive.signal", number=number)
    label = os.path.basename(tool)
    if number != getattr(signal, "SIGKILL", 9):
        return ArchiveInstallError(
            msg("add.archive.tool_stopped", what=what, tool=label, signal=name)
        )
    if need >= 64 * unpack_memory.MiB:
        return ArchiveInstallError(
            msg(
                "add.archive.tool_out_of_memory_size",
                what=what,
                tool=label,
                signal=name,
                size=unpack_memory.describe(need),
            )
        )
    return ArchiveInstallError(
        msg("add.archive.tool_out_of_memory", what=what, tool=label, signal=name)
    )


def _tool_basename(tool: str) -> str:
    return os.path.basename(tool).lower()


def _tool_argv(
    tool: str, args: Sequence[str], *, env: dict[str, str] | None = None
) -> list[str]:
    """Run the bundled extractor in the sandbox and other tools on the host."""
    cmd = [tool, *args]
    return cmd if tool == BUNDLED_7ZZ else host_command(cmd, env=env)


# 7-Zip builds that refused -sccUTF-8 (very old releases): run them without it.
_NO_UTF8_SWITCH: set[str] = set()
_SEVEN_ZIP_COMMAND_LINE_ERROR = 7


def _windows_seven_zip(tool: str) -> bool:
    base = _tool_basename(tool)
    return (
        _is_windows()
        and "7z" in base
        and "unrar" not in base
        and tool not in _NO_UTF8_SWITCH
    )


def _tool_args(tool: str, args: Sequence[str]) -> list[str]:
    """Make 7-Zip on Windows print names as UTF-8.

    Its console output is otherwise in the OEM code page, where names like
    'ア.txt' and 'イ.txt' both become '?.txt' and look like duplicates.
    """
    if not args or not _windows_seven_zip(tool):
        return list(args)
    return [args[0], "-sccUTF-8", *args[1:]]


def _tool_encoding(tool: str) -> str | None:
    return "utf-8" if _windows_seven_zip(tool) else None


def _run_tool(
    tool: str, args: Sequence[str], env: dict[str, str] | None
) -> subprocess.CompletedProcess[str]:
    """Run an archive tool and decode its output; undecodable bytes never raise."""

    def run() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            _tool_argv(tool, _tool_args(tool, args), env=env),
            capture_output=True,
            encoding=_tool_encoding(tool),
            errors="replace",
            check=False,
            stdin=subprocess.DEVNULL,
            env=env,
            creationflags=no_console_window(),
        )

    completed = run()
    if completed.returncode == _SEVEN_ZIP_COMMAND_LINE_ERROR and _windows_seven_zip(
        tool
    ):
        # A 7-Zip too old to know -scc rejects the whole command line.
        _NO_UTF8_SWITCH.add(tool)
        completed = run()
    return completed


def _seven_zip_member_lines(output: str) -> list[str]:
    """`7z l -slt` lines that describe members, not the archive itself.

    7-Zip prints one header block per archive layer (a split set has two,
    both naming the inner archive) before a line of ten dashes.
    """
    lines = output.splitlines()
    for index, line in enumerate(lines):
        if line.strip() == "----------":
            return lines[index + 1 :]
    return lines


def _unrar_links(
    tool: str,
    archive_path: str,
    env: dict[str, str] | None,
    *,
    password: str = "",
    listing: list[str] | None = None,
) -> list[tuple[str, str, bool]]:
    """Best-effort link list from `unrar lt` (Name/Type/Target blocks)."""
    pw_arg = f"-p{password}" if password else "-p-"
    try:
        completed = _run_tool(tool, ["lt", pw_arg, archive_path], env)
    except OSError:
        return []
    if completed.returncode != 0:
        return []
    if listing is not None:
        listing.append(completed.stdout or "")
    links: list[tuple[str, str, bool]] = []
    name = ""
    is_link = False
    is_hard = False
    for raw in (completed.stdout or "").splitlines():
        key, sep, value = raw.strip().partition(": ")
        if not sep:
            continue
        if key == "Name":
            name, is_link, is_hard = value, False, False
        elif key == "Type":
            is_link = "link" in value.lower()
            is_hard = "hard" in value.lower()
        elif key == "Target" and is_link and name:
            links.append((name, value, is_hard))
    return links


def list_tool_entries(
    tool: str,
    archive_path: str,
    links: list[tuple[str, str, bool]] | None = None,
    *,
    password: str = "",
    listing: list[str] | None = None,
) -> list[str]:
    """List archive entries via the external tool (for the path pre-check).

    When ``links`` is given, link members the listing reports are appended to
    it as ``(path, target, is_hard_link)``. bsdtar is not asked: it refuses to extract
    through or to escaping links on its own. When ``listing`` is given, the
    technical listing (7-Zip's ``l -slt``, unrar's ``lt``) is appended to it.
    """
    base = _tool_basename(tool)
    env = None if tool == BUNDLED_7ZZ else build_host_open_env()
    if "unrar" in base:
        pw_arg = f"-p{password}" if password else "-p-"
        completed = _run_tool(tool, ["lb", pw_arg, archive_path], env)
        if completed.returncode != 0:
            raise _tool_failure(
                completed,
                msg("add.archive.could_not_list_archive_contents"),
                password=password,
            )
        if links is not None:
            links.extend(
                _unrar_links(
                    tool, archive_path, env, password=password, listing=listing
                )
            )
        return [
            line.strip()
            for line in (completed.stdout or "").splitlines()
            if line.strip()
        ]
    if "bsdtar" in base or base == "tar":
        if password and archive_format(archive_path) != "zip":
            raise ArchiveInstallError(msg("add.archive.install_7_zip_for_password"))
        list_args = (
            ["--passphrase", password, "-tf", archive_path]
            if password
            else ["-tf", archive_path]
        )
        completed = _run_tool(tool, list_args, env)
        if completed.returncode != 0:
            raise _tool_failure(
                completed,
                msg("add.archive.could_not_list_archive_contents"),
                password=password,
            )
        entries: list[str] = []
        for line in (completed.stdout or "").splitlines():
            line = line.strip()
            if line.startswith("./"):
                line = line[2:]
            if line:
                entries.append(line)
        return entries
    # 7z/7zz/7za (also a raw 7z.exe path on Windows).
    completed = _run_tool(tool, ["l", "-slt", f"-p{password}", archive_path], env)
    if completed.returncode != 0:
        what = msg("add.archive.could_not_list_archive_contents")
        raise _no_rar_format_failure(
            tool, archive_path, what, password
        ) or _tool_failure(completed, what, password=password)
    if listing is not None:
        listing.append(completed.stdout or "")
    entries = []
    archive_real = os.path.abspath(archive_path)
    current = ""
    size = ""
    skipped_links: dict[str, str] = {}
    for line in _seven_zip_member_lines(completed.stdout or ""):
        if line.startswith("Path = "):
            path = line[len("Path = ") :].strip()
            current = ""
            size = ""
            # 7z lists the archive itself as the first entry; it is never a member.
            if os.path.abspath(path) == archive_real:
                continue
            current = path
            entries.append(path)
        elif links is not None and current:
            if line.startswith("Size = "):
                size = line.removeprefix("Size = ").strip()
            if line.startswith("Attributes = ") and _fixed_junk_path(
                current.replace("\\", "/")
            ):
                # The POSIX mode may be the only indication of a 7z symlink.
                # 7-Zip stores its target as the member contents in that case.
                modes = line.removeprefix("Attributes = ").split()
                if any(len(mode) == 10 and mode.startswith("l") for mode in modes):
                    skipped_links[current] = size
            for field, is_hard in (
                (
                    "Symbolic Link = ",  # i18n-ignore: words of the output of the tool
                    False,
                ),
                ("Hard Link = ", True),  # i18n-ignore: words of the output of the tool
                ("Link = ", False),
            ):
                if line.startswith(field):
                    target = line[len(field) :].strip()
                    if target:
                        links.append((current, target, is_hard))
                    break
    if links is not None and skipped_links:
        known = {entry for entry, _, _ in links}
        for entry, length in skipped_links.items():
            if entry in known:
                continue
            check_archive_entry_safe(entry)
            if (
                not length.isascii()
                or not length.isdecimal()
                or len(length) > 5
                or not 0 < int(length) <= 32767
            ):
                raise ArchiveSafetyError(
                    msg("add.archive.could_not_check_archive_link", entry=repr(entry))
                )
            target = _run_tool(
                tool,
                ["x", "-so", "-spd", f"-p{password}", f"-i!{entry}", archive_path],
                env,
            )
            if target.returncode != 0:
                raise _tool_failure(
                    target,
                    msg("add.archive.link_check_failed"),
                    password=password,
                )
            if not target.stdout:
                raise ArchiveSafetyError(
                    msg("add.archive.could_not_check_archive_link", entry=repr(entry))
                )
            links.append((entry, target.stdout, False))
    return entries


def check_archive_links_safe(
    links: list[tuple[str, str, bool]], entries: list[str]
) -> None:
    """Reject listed links that escape, or that other members are written through.

    Runs before an external tool writes anything: an older extractor could
    follow such a link and write outside staging before the post-extraction
    check sees it.
    """
    link_paths: set[str] = set()
    for path, target, is_hard in links:
        member = posixpath.normpath(path.replace("\\", "/")).lstrip("/")
        link_paths.add(member)
        normalized = target.replace("\\", "/")
        if _is_absolute_entry(target) or _is_absolute_entry(normalized):
            raise ArchiveSafetyError(
                msg(
                    "add.archive.archive_link_points_outside_destination",
                    path=repr(path),
                )
            )
        # A hard link names another member from the archive root; a symlink
        # resolves from its own folder.
        base = "" if is_hard else posixpath.dirname(member)
        resolved = posixpath.normpath(posixpath.join(base, normalized))
        if resolved == ".." or resolved.startswith("../"):
            raise ArchiveSafetyError(
                msg(
                    "add.archive.archive_link_points_outside_destination",
                    path=repr(path),
                )
            )
    if not link_paths:
        return
    for entry in entries:
        parts = posixpath.normpath(entry.replace("\\", "/")).lstrip("/").split("/")
        for depth in range(1, len(parts)):
            if "/".join(parts[:depth]) in link_paths:
                raise ArchiveSafetyError(
                    msg(
                        "add.archive.archive_entry_written_through_link",
                        entry=repr(entry),
                    )
                )


def _make_dirs_traversable(staging_dir: str) -> None:
    """Give every staged folder u+rwx so the link check can list it.

    Extractors keep archive modes, so a mode-000 folder would otherwise hide
    its links from the check and still reach the install.
    """

    def _fix(path: str) -> None:
        try:
            st = os.lstat(path)
            if stat.S_ISDIR(st.st_mode) and (st.st_mode & stat.S_IRWXU) != stat.S_IRWXU:
                os.chmod(path, stat.S_IMODE(st.st_mode) | stat.S_IRWXU)
        except OSError:
            pass

    _fix(staging_dir)
    # Top-down: each folder is fixed before os.walk tries to list it.
    for root, dirs, _files in os.walk(staging_dir, followlinks=False):
        for name in dirs:
            _fix(os.path.join(root, name))


def _unreadable_staging(path: str, staging_dir: str) -> ArchiveSafetyError:
    return ArchiveSafetyError(
        msg(
            "add.archive.archive_folder_could_not_checked",
            folder=repr(os.path.relpath(path, staging_dir)),
        )
    )


def check_symlinks_inside_staging(staging_dir: str) -> None:
    """Reject symlinks and hard links whose resolved target escapes staging.

    A folder that cannot be listed is rejected too: links inside it could not
    be checked.
    """
    staging_real = os.path.realpath(os.path.abspath(staging_dir))
    inode_counts: dict[tuple[int, int], int] = {}
    file_records: list[tuple[str, os.stat_result]] = []
    _make_dirs_traversable(staging_dir)

    def _walk_error(exc: OSError) -> None:
        filename = cast(object, exc.filename)
        path = filename if isinstance(filename, str) and filename else staging_dir
        raise _unreadable_staging(path, staging_dir) from exc

    for root, _dirs, files in os.walk(
        staging_dir, followlinks=False, onerror=_walk_error
    ):
        candidates: list[str] = []
        try:
            with os.scandir(root) as it:
                for entry in it:
                    try:
                        if entry.is_symlink():
                            candidates.append(entry.path)
                    except OSError as exc:
                        raise _unreadable_staging(entry.path, staging_dir) from exc
        except OSError as exc:
            raise _unreadable_staging(root, staging_dir) from exc
        # os.walk already yields files; also check dir symlinks via scandir above.
        for path in candidates:
            target_real = os.path.realpath(path)
            if target_real != staging_real and not target_real.startswith(
                staging_real + os.sep
            ):
                raise ArchiveSafetyError(
                    msg(
                        "add.archive.archive_link_points_outside_destination",
                        path=repr(os.path.relpath(path, staging_dir)),
                    )
                )
        # Belt and braces: files list from walk for platforms where scandir missed.
        for name in files:
            path = os.path.join(root, name)
            try:
                st = os.lstat(path)
                if stat.S_ISLNK(st.st_mode):
                    target_real = os.path.realpath(path)
                    if target_real != staging_real and not target_real.startswith(
                        staging_real + os.sep
                    ):
                        raise ArchiveSafetyError(
                            msg(
                                "add.archive.archive_link_points_outside_destination",
                                path=repr(os.path.relpath(path, staging_dir)),
                            )
                        )
                else:
                    key = (st.st_dev, st.st_ino)
                    inode_counts[key] = inode_counts.get(key, 0) + 1
                    file_records.append((path, st))
            except OSError as exc:
                raise _unreadable_staging(path, staging_dir) from exc

    # A hard link with more names than staging holds also lives outside it.
    for path, st in file_records:
        if st.st_nlink > 1:
            key = (st.st_dev, st.st_ino)
            if st.st_nlink > inode_counts.get(key, 0):
                raise ArchiveSafetyError(
                    msg(
                        "add.archive.archive_link_points_outside_destination",
                        path=repr(os.path.relpath(path, staging_dir)),
                    )
                )


def check_archive_entries_no_collisions(entries: list[str]) -> None:
    """Reject duplicate or case-insensitive-colliding archive members.

    Two entries that differ only by case (`Game.exe` vs `game.exe`) coexist
    on Linux but silently overwrite each other on Windows/macOS, losing data.
    Exact duplicates (`a.txt` twice) mean the first copy is silently dropped.
    """
    seen_exact: set[str] = set()
    seen_fold: dict[str, str] = {}
    for raw in entries:
        # normpath folds `./a`, `a//b`, `a/./b` and a trailing `/` into the
        # one path extraction writes to.
        key = posixpath.normpath(raw.replace("\\", "/"))
        if key in seen_exact:
            raise ArchiveSafetyError(
                msg("add.archive.archive_has_duplicate_entry", entry=repr(raw))
            )
        seen_exact.add(key)
        folded = key.casefold()
        first = seen_fold.get(folded)
        if first is not None and first != key:
            raise ArchiveSafetyError(
                msg(
                    "add.archive.archive_entries_collide_differ",
                    first=repr(first),
                    second=repr(raw),
                )
            )
        _ = seen_fold.setdefault(folded, key)


def _check_bsdtar_junk_entries(
    tool: str,
    args: list[str],
    env: dict[str, str] | None,
    entries: list[str],
    password: str,
) -> None:
    """Check metadata for entries that bsdtar will skip during extraction."""
    completed = _run_tool(tool, args, env)
    if completed.returncode != 0:
        raise _tool_failure(
            completed,
            msg("add.archive.could_not_list_archive_contents"),
            password=password,
        )
    details = [
        fields
        for line in completed.stdout.splitlines()
        if (fields := line.split(maxsplit=8)) and fields[-1] != "./"
    ]
    if len(details) != len(entries):
        raise ArchiveSafetyError(msg("add.archive.could_not_check_types_of_archive"))
    links: list[tuple[str, str, bool]] = []
    for entry, fields in zip(entries, details, strict=True):
        kind = fields[0][0]
        if kind in ("l", "h"):
            separator = (
                " -> " if kind == "l" else " link to "
            )  # i18n-ignore: words of the output of the tool
            description = fields[-1].removeprefix("./")
            if not description.startswith(entry + separator):
                raise ArchiveSafetyError(
                    msg("add.archive.could_not_check_archive_link", entry=repr(entry))
                )
            links.append((entry, description[len(entry + separator) :], kind == "h"))
        elif kind not in ("-", "d") and _fixed_junk_path(entry.replace("\\", "/")):
            raise ArchiveSafetyError(
                msg(
                    "add.archive.archive_entry_device_or_special_file",
                    entry=repr(entry),
                )
            )
    check_archive_links_safe(links, entries)


def extract_with_tool(
    tool: str,
    archive_path: str,
    staging_dir: str,
    cancel: threading.Event | None = None,
    *,
    password: str = "",
    limit_names: bool = False,
    target_folder: str = "",
) -> int:
    """Extract via an external tool after a listing-based safety pre-check."""
    base = _tool_basename(tool)
    if (
        ("bsdtar" in base or base == "tar")
        and password
        and archive_format(archive_path) != "zip"
    ):
        raise ArchiveInstallError(msg("add.archive.install_7_zip_for_password"))
    os.makedirs(staging_dir, exist_ok=True)
    is_windows = _is_windows()
    is_seven_zip = "unrar" not in base and "bsdtar" not in base and base != "tar"
    allow_reserved = limit_names and (not is_windows or is_seven_zip)
    links: list[tuple[str, str, bool]] = []
    listing: list[str] = []
    entries = list_tool_entries(
        tool, archive_path, links, password=password, listing=listing
    )
    meaningful: list[str] = []
    for entry in entries:
        # 7z lists the archive itself as "." or empty in some outputs; skip those.
        if entry.strip() in ("", ".", "./"):
            continue
        check_archive_entry_safe(entry, allow_reserved=allow_reserved)
        meaningful.append(entry)
    check_archive_entries_no_collisions(meaningful)
    check_archive_links_safe(links, meaningful)
    if limit_names and not is_windows:
        for entry in meaningful:
            if _fixed_junk_path(entry.replace("\\", "/")):
                continue
            if path_needs_drive_mapping(entry):
                folder_label = target_folder or staging_dir
                raise ArchiveInstallError(
                    msg(
                        "add.archive.archive_has_file_names_drive",
                        folder=folder_label,
                        entry=entry,
                    )
                )
    env = None if tool == BUNDLED_7ZZ else build_host_open_env()
    technical = "\n".join(listing)
    dictionary = unpack_memory.dictionary_size(technical)
    version = unpack_memory.seven_zip_version(technical)
    threaded = is_seven_zip and unpack_memory.is_7z_archive(technical)
    try:
        with unpack_memory.budget(dictionary, cancel, InstallCancelled) as budget:
            memory_args: list[str] = []
            if budget is not None and threaded:
                memory_args = unpack_memory.seven_zip_switches(version, budget)

            def run(memory_args: list[str]) -> subprocess.CompletedProcess[str]:
                return _run_extraction(
                    tool,
                    archive_path,
                    staging_dir,
                    cancel,
                    env,
                    meaningful=meaningful,
                    entries=entries,
                    password=password,
                    memory_args=memory_args,
                )

            completed = run(memory_args)
            if memory_args and completed.returncode == _SEVEN_ZIP_COMMAND_LINE_ERROR:
                # A 7-Zip that does not know the memory switch: as before.
                completed = run([])
    except unpack_memory.NotEnoughMemory as exc:
        raise ArchiveInstallError(
            msg("add.archive.not_enough_memory", reason=exc)
        ) from None
    if completed.returncode != 0:
        raise _killed_failure(
            completed, msg("add.archive.extraction_failed"), tool, dictionary
        ) or _tool_failure(
            completed, msg("add.archive.extraction_failed"), password=password
        )
    check_symlinks_inside_staging(staging_dir)
    return len(meaningful)


def _run_extraction(
    tool: str,
    archive_path: str,
    staging_dir: str,
    cancel: threading.Event | None,
    env: dict[str, str] | None,
    *,
    meaningful: list[str],
    entries: list[str],
    password: str,
    memory_args: list[str],
) -> subprocess.CompletedProcess[str]:
    """Run the extraction tool to the end, or until ``cancel``."""
    base = _tool_basename(tool)
    is_windows = _is_windows()
    if "unrar" in base:
        pw_arg = f"-p{password}" if password else "-p-"
        # UnRAR is case-sensitive on Unix. Use the spellings from the listing
        # so the masks stay short even when the archive contains many folders.
        names = {
            part
            for entry in meaningful
            for part in entry.replace("\\", "/").split("/")
            if part.casefold() in _JUNK_NAMES
        }
        excludes = [
            f"-x{mask}"
            for name in sorted(names)
            # "*/" needs a parent folder, so the archive's top level gets
            # its own masks.
            for mask in (name, f"*/{name}", f"{name}/", f"{name}/*", f"*/{name}/*")
        ]
        args = ["x", "-o+", pw_arg, *excludes, archive_path, staging_dir + os.sep]
    elif "bsdtar" in base or base == "tar":
        passphrase = ["--passphrase", password] if password else []
        if any(_fixed_junk_path(entry.replace("\\", "/")) for entry in meaningful):
            # bsdtar normally checks links while extracting them, so get their
            # types and targets before using masks that bypass that step.
            _check_bsdtar_junk_entries(
                tool, [*passphrase, "-tvf", archive_path], env, entries, password
            )
        args = [*passphrase, "-xf", archive_path, "-C", staging_dir]
        for name in _JUNK_NAMES:
            pattern = "".join(f"[{c}{c.upper()}]" if c.isalpha() else c for c in name)
            args.extend(("--exclude", pattern))
    else:
        args = [
            "x",
            archive_path,
            f"-o{staging_dir}",
            "-y",
            *(("-aou",) if is_windows else ()),
            f"-p{password}",
            "-ssc-",
            *memory_args,
            *(f"-xr!{name}" for name in _JUNK_NAMES),
        ]
    argv = _tool_argv(tool, _tool_args(tool, args), env=env)
    if cancel is None:
        try:
            completed = _run_tool(tool, args, env)
        except OSError as exc:
            detail = _sanitize_error_detail(str(exc), password)
            raise ArchiveInstallError(
                msg("add.archive.extraction_failed_reason", reason=detail)
            ) from exc
        return completed
    try:
        process = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding=_tool_encoding(tool),
            errors="replace",
            stdin=subprocess.DEVNULL,
            env=env,
            creationflags=no_console_window(),
        )
    except OSError as exc:
        detail = _sanitize_error_detail(str(exc), password)
        raise ArchiveInstallError(
            msg("add.archive.extraction_failed_reason", reason=detail)
        ) from exc
    while True:
        try:
            stdout, stderr = process.communicate(timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            if cancel.is_set():
                process.kill()
                _ = process.communicate()
                raise InstallCancelled() from None
    return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)


def apply_execute_bits(root: str) -> int:
    """Linux permission pass: .sh/.x86/.x86_64 or ELF files gain +x, and
    every file gains owner read and write and loses setuid, setgid and sticky bits.

    Returns the number of files made executable. Uses `is_elf` so zips made
    on Windows (no mode data) still launch. Owner write is added because
    archives can store read-only files, and games write saves and configs
    into their own folder.
    """
    if _is_windows():
        return 0
    from core.launcher import is_elf

    changed = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            path = os.path.join(dirpath, name)
            try:
                if os.path.islink(path):
                    continue
                st_mode = os.stat(path).st_mode
                # FIFOs/sockets/devices would block is_elf on open; only
                # regular files can be launchers.
                if not stat.S_ISREG(st_mode):
                    continue
                mode = stat.S_IMODE(st_mode)
            except OSError:
                continue
            new_mode = _installable_mode(mode) | stat.S_IWUSR
            current = mode
            if not mode & stat.S_IRUSR:
                # is_elf() opens the file, so owner read must come first.
                try:
                    os.chmod(path, new_mode)
                except OSError:
                    continue
                current = new_mode
            made_exec = False
            if not mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH):
                lower = name.lower()
                if lower.endswith((".sh", ".x86", ".x86_64")) or is_elf(path):
                    new_mode |= stat.S_IXUSR
                    if mode & stat.S_IRGRP:
                        new_mode |= stat.S_IXGRP
                    if mode & stat.S_IROTH:
                        new_mode |= stat.S_IXOTH
                    made_exec = True
            if new_mode == current:
                continue
            try:
                os.chmod(path, new_mode)
            except OSError:
                continue
            if made_exec:
                changed += 1
    return changed


def _single_wrapper_name(staging_dir: str) -> str:
    """Name of the only top-level folder (ignoring junk), or "" when there is not one."""
    try:
        names = [n for n in os.listdir(staging_dir) if n.casefold() not in _JUNK_NAMES]
    except OSError:
        return ""
    if len(names) != 1:
        return ""
    path = os.path.join(staging_dir, names[0])
    return names[0] if os.path.isdir(path) and not os.path.islink(path) else ""


def _remove_staging_junk(staging: str) -> None:
    """Best-effort cleanup for writers that cannot apply the sibling rule."""
    for root, dirs, files in os.walk(staging):
        junk = junk_paths([*files, *(name + "/" for name in dirs)])
        for entry in junk:
            name = entry.rstrip("/")
            path = os.path.join(root, name)
            is_directory = entry.endswith("/")
            if is_directory:
                dirs.remove(name)
            with contextlib.suppress(OSError):
                if is_directory and not os.path.islink(path):
                    _ = remove_tree_collect(path)
                else:
                    os.unlink(path)


def flatten_single_wrapper(staging_dir: str) -> bool:
    """Move a single top-level wrapper folder's contents up one level."""
    try:
        entries = os.listdir(staging_dir)
    except OSError:
        return False
    meaningful: list[str] = []
    for entry in entries:
        candidate = os.path.join(staging_dir, entry)
        if entry.casefold() in _JUNK_NAMES:
            try:
                if os.path.isdir(candidate) and not os.path.islink(candidate):
                    shutil.rmtree(candidate, ignore_errors=True)
                elif os.path.isfile(candidate) or os.path.islink(candidate):
                    os.remove(candidate)
            except OSError:
                pass
        else:
            meaningful.append(entry)

    if len(meaningful) != 1:
        return False
    wrapper = os.path.join(staging_dir, meaningful[0])
    if not os.path.isdir(wrapper) or os.path.islink(wrapper):
        return False
    try:
        inner = os.listdir(wrapper)
    except OSError:
        return False
    for name in inner:
        dst = os.path.join(staging_dir, name)
        if os.path.lexists(dst):
            return False
    try:
        for name in inner:
            _ = shutil.move(
                os.path.join(wrapper, name), os.path.join(staging_dir, name)
            )
        os.rmdir(wrapper)
    except OSError:
        return False
    return True


def create_staging_dir(library_folder: str) -> str:
    """Create `<library>/.wlib-staging-<random>/` (same filesystem for rename)."""
    base = os.path.abspath(os.path.expanduser(library_folder))
    os.makedirs(base, exist_ok=True)
    path = tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=base)
    if not _is_windows():
        # mkdtemp is 0o700 and staging is renamed into the game folder.
        os.chmod(path, 0o755)
    return path


def _long_path_safe(path: str) -> str:
    """On Windows, the extended-length form that reaches past 260 characters."""
    if not _is_windows() or not path:
        return path
    absolute = ntpath.abspath(path)
    if absolute.startswith("\\\\"):
        return absolute
    return "\\\\?\\" + absolute


def _windows_long_path_error(exc: BaseException) -> str:
    """A message for a Windows path-length failure, or ""."""
    if not _is_windows() or not isinstance(exc, OSError):
        return ""
    raw_names = (cast(object, exc.filename), cast(object, exc.filename2))
    names = [str(name) for name in raw_names if name]
    # Folders stop at 248 characters, files at 260.
    if not any(len(name) >= 248 for name in names):
        return ""
    return msg("add.archive.file_in_archive_would_have_path")


def cleanup_staging_dir(path: str) -> None:
    """Delete a staging or scratch tree, best effort; leftovers are logged.

    An extractor that failed partway can leave folders without owner write
    or search access (archive modes), and their files cannot be deleted
    then. Real folders get u+rwx back first; links are not followed.
    """
    try:
        if path and os.path.isdir(path) and not os.path.islink(path):
            # A tree with paths past 260 characters only goes in extended form.
            safe = _long_path_safe(path)
            _make_dirs_traversable(safe)
            errors: list[str] = []

            def _onerror(_func: object, p: str, _exc: object) -> None:
                errors.append(str(p))

            shutil.rmtree(safe, onexc=_onerror)
            if errors:
                _log.warning(
                    "Could not fully remove %s (%d leftovers, first: %s)",
                    path,
                    len(errors),
                    errors[0],
                )
    except OSError as exc:
        _log.warning("Could not remove %s: %s", path, exc)


# Beside a staging folder that holds a moved torrent download: where the
# download came from, so a crashed install puts it back instead of deleting
# the only copy.
MOVED_RECORD_SUFFIX = ".moved.json"


def _moved_record_path(staging: str) -> str:
    return staging.rstrip(os.sep) + MOVED_RECORD_SUFFIX


def write_moved_record(
    staging: str, source: str, wrapper: str = "", flattened: bool = False
) -> None:
    """Record (atomically) that `staging` holds the download moved from `source`."""
    _write_moved_record_data(
        staging, {"source": source, "wrapper": wrapper, "flattened": flattened}
    )


def _write_moved_record_data(staging: str, data: Mapping[str, object]) -> None:
    path = _moved_record_path(staging)
    temp = f"{path}.tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(data, handle)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


def remove_moved_record(staging: str) -> None:
    for path in (_moved_record_path(staging), f"{_moved_record_path(staging)}.tmp"):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        except OSError as exc:
            _log.warning("Could not remove %s: %s", path, exc)


def _read_moved_record(staging: str) -> dict[str, object] | None:
    try:
        with open(_moved_record_path(staging), encoding="utf-8") as handle:
            data = cast(object, json.load(handle))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        # A record that cannot be read still marks the folder as someone's data.
        return {}
    if not isinstance(data, dict):
        return {}
    return cast(dict[str, object], data)


def _record_save_undo(staging: str, undo: Mapping[str, object]) -> None:
    """Add the save carry-over journal (`undo`) to the moved record of `staging`.

    Written before each change, so a crash leaves enough to undo it.
    """
    data = dict(_read_moved_record(staging) or {})
    data["undo"] = dict(undo)
    _write_moved_record_data(staging, data)


def _undo_recorded_saves(staging: str, undo: object) -> bool:
    """Take saves carried into a moved download out again after a crash.

    `undo` is the record's journal: the hidden folder that keeps the replaced
    originals and the relative paths the carry created or replaced. A journal
    names every path before it changes, so a replaced file whose original is
    not in the folder was never moved and stays. Safe to run again. False
    (keep the staging folder) when the journal is not valid or a file could
    not be put back.
    """
    if undo is None:
        return True
    if not isinstance(undo, dict):
        return False
    journal = cast(dict[str, object], undo)
    folder = journal.get("folder")
    created = journal.get("created", [])
    saved = journal.get("saved", [])
    if (
        not isinstance(folder, str)
        or not folder.startswith(_SAVE_UNDO_PREFIX)
        or os.path.basename(folder) != folder
        or (os.altsep and os.altsep in folder)
        or not isinstance(created, list)
        or not isinstance(saved, list)
    ):
        return False
    root = os.path.abspath(staging)

    def checked(entries: list[object]) -> list[str] | None:
        rels: list[str] = []
        for rel in entries:
            if (
                not isinstance(rel, str)
                or _rel_below(os.path.join(root, rel), root) != os.path.normpath(rel)
                or _relative_inside(os.path.join(root, rel), root) in (None, "")
            ):
                return None
            rels.append(rel)
        return rels

    created_rels = checked(cast(list[object], created))
    saved_rels = checked(cast(list[object], saved))
    if created_rels is None or saved_rels is None:
        return False
    return _undo_save_copies(root, folder, created_rels, saved_rels, strict=False)


def _rel_below(path: str, root: str) -> str | None:
    """`path` relative to `root` when it lies below it (no links resolved)."""
    rel = os.path.relpath(os.path.normpath(os.path.abspath(path)), root)
    if rel == "." or rel == os.pardir or rel.startswith(os.pardir + os.sep):
        return None
    return rel


def _undo_save_copies(
    root: str,
    folder: str,
    created: Sequence[str],
    saved: Sequence[str],
    *,
    strict: bool,
) -> bool:
    """Remove the `created` files and put the `saved` originals back from `folder`.

    With `strict` False, a saved path whose original is not in `folder` was
    never replaced (or is already back) and is skipped.
    """
    ok = True
    for rel in reversed(created):
        path = os.path.join(root, rel)
        try:
            if os.path.lexists(path) and not (
                os.path.isdir(path) and not os.path.islink(path)
            ):
                os.remove(path)
        except OSError as exc:
            _log.warning("Could not remove carried save %s: %s", path, exc)
            ok = False
            continue
        # Folders the copies made. A torrent holds no empty folders.
        parent = os.path.dirname(path)
        while parent != root and _rel_below(parent, root) is not None:
            try:
                os.rmdir(parent)
            except OSError:
                break
            parent = os.path.dirname(parent)
    for rel in reversed(saved):
        path = os.path.join(root, rel)
        kept = os.path.join(root, folder, rel)
        if not strict and not os.path.lexists(kept):
            continue
        try:
            if os.path.lexists(path) and not (
                os.path.isdir(path) and not os.path.islink(path)
            ):
                os.remove(path)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            os.rename(kept, path)
        except OSError as exc:
            _log.warning("Could not put back %s: %s", path, exc)
            ok = False
    if ok:
        shutil.rmtree(os.path.join(root, folder), ignore_errors=True)
    return ok


def restore_moved_staging(staging: str, record: Mapping[str, object]) -> bool:
    """Put a moved download back at its source, in its own layout.

    Returns False (and changes nothing) when the source cannot take it back.
    """
    source = str(record.get("source") or "")
    wrapper = str(record.get("wrapper") or "") if record.get("flattened") else ""
    if not source or not os.path.isabs(source):
        return False
    if os.path.lexists(source):
        try:
            if not os.listdir(staging):
                # Stopped before the rename: the download never left.
                os.rmdir(staging)
                return True
        except OSError:
            return False
        # The torrent may have made an empty folder again; anything more is
        # data to keep, so the staging folder waits for the user.
        try:
            os.rmdir(source)
        except OSError:
            return False
    # The parent is not made again: a torrent folder that is gone was removed,
    # and its cleanup would delete a recreated one without a state file.
    try:
        if wrapper:
            os.mkdir(source)
            try:
                os.replace(staging, os.path.join(source, wrapper))
            except OSError:
                try:
                    os.rmdir(source)
                except OSError:
                    pass
                raise
        else:
            os.replace(staging, source)
    except OSError as exc:
        _log.warning("Could not put %s back at %s: %s", staging, source, exc)
        return False
    return True


def _put_back_moved(staging: str, record: Mapping[str, object]) -> bool:
    """Put the moved download in `staging` back at its source, as it was.

    Saves carried in before a crash or a failed rollback come out first. False
    (staging and its record kept) when that or the move back fails.
    """
    if not _undo_recorded_saves(staging, record.get("undo")):
        _log.warning(
            "Kept %s: saves carried into the moved download could not be taken out",
            staging,
        )
        return False
    if not restore_moved_staging(staging, record):
        _log.warning(
            "Kept %s: it holds a moved download that could not be put back", staging
        )
        return False
    remove_moved_record(staging)
    _log.info("Put the moved download %s back", record.get("source"))
    return True


def recover_moved_download(source: str, library_folders: Sequence[str]) -> bool:
    """Put back a torrent download that a failed install left in staging.

    A failed install keeps the download in `.wlib-staging-*` when the carried
    saves could not all come out; its torrent folder is then missing, so a
    retry must bring it back first. Only a staging folder whose moved record
    names `source` is touched. True when the download is back at `source`.
    The caller makes sure no install is running.
    """
    target = os.path.abspath(os.path.expanduser(str(source or "").strip()))
    if os.path.lexists(target) or not in_torrent_area(target):
        return False
    wanted = os.path.normcase(target)
    for library_folder in dict.fromkeys(library_folders):
        if not library_folder:
            continue
        try:
            base = os.path.abspath(os.path.expanduser(library_folder))
            names = sorted(os.listdir(base))
        except OSError:
            continue
        for name in names:
            if not name.startswith(STAGING_PREFIX):
                continue
            candidate = os.path.join(base, name)
            try:
                if os.path.islink(candidate) or not os.path.isdir(candidate):
                    continue
                record = _read_moved_record(candidate)
                source_value = str((record or {}).get("source") or "")
                if record is None or not source_value:
                    continue
                if os.path.normcase(os.path.abspath(source_value)) != wanted:
                    continue
                return _put_back_moved(candidate, record)
            except OSError:
                return False
    return False


def cleanup_stale_staging(library_folder: str) -> int:
    """Remove leftover `.wlib-staging-*` folders from crashed installs.

    A folder that holds a moved torrent download goes back to the download's
    folder instead; when that fails it is kept, never deleted.
    """
    removed = 0
    try:
        base = os.path.abspath(os.path.expanduser(library_folder))
        if not os.path.isdir(base):
            return 0
        names = os.listdir(base)
        for name in names:
            if not name.startswith(STAGING_PREFIX):
                continue
            candidate = os.path.join(base, name)
            try:
                if os.path.islink(candidate) or not os.path.isdir(candidate):
                    continue
                record = _read_moved_record(candidate)
                if record is not None:
                    _ = _put_back_moved(candidate, record)
                    continue
                shutil.rmtree(_long_path_safe(candidate), ignore_errors=True)
                removed += 1
            except OSError:
                continue
        # Records whose staging folder is gone (the install finished or the
        # folder was put back) are only clutter.
        for name in names:
            if not name.startswith(STAGING_PREFIX):
                continue
            for suffix in (MOVED_RECORD_SUFFIX, MOVED_RECORD_SUFFIX + ".tmp"):
                if name.endswith(suffix):
                    staging = os.path.join(base, name[: -len(suffix)])
                    if not os.path.lexists(staging):
                        try:
                            os.remove(os.path.join(base, name))
                        except OSError:
                            pass
                    break
    except OSError:
        return removed
    return removed


def _existing_ancestor(path: str) -> str:
    current = os.path.abspath(os.path.expanduser(path))
    while not os.path.exists(current):
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return current


def _same_drive(a: str, b: str) -> bool:
    """Whether `a` and `b` (or `b`'s nearest existing folder) share a filesystem."""
    try:
        return os.stat(a).st_dev == os.stat(_existing_ancestor(b)).st_dev
    except OSError:
        return False


def ensure_free_space(library_folder: str, required_bytes: int | None) -> None:
    """Fail early when the library drive cannot hold the uncompressed size."""
    if not required_bytes or required_bytes <= 0:
        return
    try:
        base = os.path.abspath(os.path.expanduser(library_folder))
        os.makedirs(base, exist_ok=True)
        free = shutil.disk_usage(base).free
    except OSError:
        return
    if free < required_bytes:
        raise ArchiveInstallError(
            msg(
                "add.archive.not_enough_space",
                needed=size_text(required_bytes / (1024**3), "gb"),
                free=size_text(free / (1024**3), "gb"),
            )
        )


def uncompressed_size(
    archive_path: str, *, library_folder: str = "", password: str = ""
) -> int | None:
    """Best-effort uncompressed size in bytes (None when unknown)."""

    fmt = archive_format(archive_path)
    if fmt == "zip":
        try:
            with zipfile.ZipFile(archive_path, "r") as zf:
                return sum(info.file_size for info in zf.infolist())
        except (OSError, zipfile.BadZipFile):
            # Extraction reports a broken zip with a clear message.
            return None
    if fmt == "tar":
        # Only a plain tar lists its sizes without full decompression.
        if archive_suffix(archive_path) != ".tar":
            return None
        try:
            # "r:" refuses compressed data, so this reads the headers only.
            with tarfile.open(archive_path, "r:") as tf:
                total = sum(m.size for m in tf.getmembers() if m.isreg())
        except (OSError, tarfile.TarError, EOFError):
            return None
        return total if total > 0 else None
    if fmt in ("7z", "rar"):
        tool, _err = detect_archive_tool(
            archive_path, library_folder=library_folder, password=password
        )
        if tool and "7z" in _tool_basename(tool):
            try:
                env = None if tool == BUNDLED_7ZZ else build_host_open_env()
                completed = _run_tool(
                    tool, ["l", "-slt", f"-p{password}", archive_path], env
                )
                if completed.returncode == 0:
                    total = 0
                    # The header blocks repeat the archive's own size.
                    for line in _seven_zip_member_lines(completed.stdout or ""):
                        if line.startswith("Size = "):
                            try:
                                total += int(line[len("Size = ") :].strip())
                            except ValueError:
                                pass
                    return total if total > 0 else None
            except OSError:
                return None
    return None


def copy_infolder_saves(
    old_root: str,
    new_root: str,
    *,
    removed_root: str = "",
    skipped: list[str] | None = None,
    copy_function: Callable[[str, str], object] = shutil.copy2,
) -> list[str]:
    """Copy in-folder saves from old_root into new_root, overwriting.

    A save folder that is a link to a folder inside `removed_root` (the tree
    that old-folder cleanup deletes; default old_root) is copied from its
    target, so the update does not delete the only copy. A link whose target
    holds the link itself (for example the install folder) cannot be copied;
    its relative path goes into `skipped` so the caller keeps the old folder.
    A link that leaves `removed_root` is left alone: cleanup removes only the
    link, not its target.

    `copy_function(src, dst)` writes each file (see _SaveCarryUndo).

    Returns the copied relative paths. Raises ArchiveInstallError on failure
    so the caller can roll back before touching the library.
    """
    copied: list[str] = []
    bound_real = real_path(removed_root or old_root)
    for rel in infolder_save_relpaths(old_root):
        src = os.path.join(old_root, rel)
        dst = os.path.join(new_root, rel)
        try:
            if os.path.isdir(src) and os.path.islink(src):
                target_real = real_path(src)
                if not is_within_real(target_real, bound_real):
                    continue
                if is_within_real(real_path(os.path.dirname(src)), target_real):
                    if skipped is not None:
                        skipped.append(rel)
                    continue
                os.makedirs(os.path.dirname(dst) or new_root, exist_ok=True)
                _ = shutil.copytree(
                    target_real, dst, dirs_exist_ok=True, copy_function=copy_function
                )
                copied.append(rel)
            elif os.path.isdir(src):
                os.makedirs(os.path.dirname(dst) or new_root, exist_ok=True)
                _ = shutil.copytree(
                    src, dst, dirs_exist_ok=True, copy_function=copy_function
                )
                copied.append(rel)
            elif os.path.isfile(src):
                os.makedirs(os.path.dirname(dst) or new_root, exist_ok=True)
                _ = copy_function(src, dst)
                copied.append(rel)
        except OSError as exc:
            raise ArchiveInstallError(
                msg("add.archive.could_not_carry_saves_into_new", reason=exc)
            ) from exc
    return copied


def override_relpath(override: str, old_root: str) -> str | None:
    """Path of a saves-folder override relative to the old install folder.

    None when there is no override or it lies outside `old_root`; "." when it
    is the install folder itself.
    """
    if not override.strip() or not old_root:
        return None
    if not is_within(override, old_root):
        return None
    return os.path.relpath(os.path.realpath(override), os.path.realpath(old_root))


def copy_override_saves(old_override: str, rel: str, staging: str) -> int:
    """Copy a saves-folder override from the old install into staging.

    The install folder itself ("."): nothing to copy, the caller repoints it.
    Raises ArchiveInstallError on failure so the caller can roll back.
    """
    if rel == "." or not os.path.isdir(old_override):
        return 0
    try:
        return copy_folder_contents(old_override, os.path.join(staging, rel))
    except OSError as exc:
        raise ArchiveInstallError(
            msg("add.archive.could_not_carry_saves_into_new", reason=exc)
        ) from exc


def real_path(path: str) -> str:
    try:
        return os.path.realpath(os.path.abspath(os.path.expanduser(path)))
    except OSError:
        return os.path.abspath(os.path.expanduser(path))


def absolute_game_path(value: object) -> str:
    """Absolute path for a stored game path, expanding `~` like the launcher.

    Add Game stores the typed value, so a game added as `~/games/Game.exe`
    keeps the tilde. Every consumer expands it (the launcher, save detection,
    `in_library` matching); the update path must do the same or it looks for
    the executable under the app's working directory.
    """
    raw = str(value or "").strip()
    if not raw:
        return ""
    return os.path.abspath(os.path.expanduser(raw))


def _is_root(path_real: str) -> bool:
    # Filesystem/drive root: parent == itself (posix "/") or drive root (nt "C:\\").
    parent = os.path.dirname(path_real.rstrip(os.sep))
    if parent == path_real.rstrip(os.sep):
        return True
    drive, _tail = os.path.splitdrive(path_real)
    if drive and path_real.rstrip(os.sep).lower() == drive.lower():
        return True
    return False


def is_within_real(child_real: str, parent_real: str) -> bool:
    if child_real == parent_real:
        return True
    return child_real.startswith(parent_real.rstrip(os.sep) + os.sep)


def can_remove_old_folder(
    candidate: str,
    new_destination: str,
    library_folders: list[str] | None = None,
    downloads_folder: str = "",
    other_paths: list[str] | tuple[str, ...] | None = None,
    old_exe: str = "",
    own_prefixes: Sequence[str] = (),
) -> dict[str, object]:
    """Guard for deleting the previous install folder.

    `own_prefixes` are the Wine prefixes that the game goes on using. An
    in-place update moves them into the new version, so there they do not count.

    Returns {"removable": bool, "reason": str}; reason is "" when removable.
    """
    cand_real = _real(candidate) if candidate else ""
    if not candidate or not cand_real:
        return {
            "removable": False,
            "reason": msg("add.archive.previous_folder_unknown"),
        }
    if _is_root(cand_real):
        return {
            "removable": False,
            "reason": msg("add.archive.refusing_to_remove_drive_root"),
        }
    # A mounted drive's root is the filesystem root for that drive: deleting it
    # removes every unrelated file on the mount (rmtree would empty it and then
    # fail to remove the mount point).
    if os.path.ismount(cand_real):
        return {
            "removable": False,
            "reason": msg("add.archive.refusing_to_remove_mounted_drive_root"),
        }
    home_real = _real("~")
    if cand_real == home_real:
        return {
            "removable": False,
            "reason": msg("add.archive.refusing_to_remove_home_folder"),
        }
    if _is_within(home_real, cand_real):
        return {
            "removable": False,
            "reason": msg("add.archive.refusing_to_remove_folder_contains_home"),
        }
    library_reals = [_real(folder) for folder in library_folders or [] if folder]
    if any(cand_real == folder for folder in library_reals):
        return {
            "removable": False,
            "reason": msg("add.archive.refusing_to_remove_library_folder"),
        }
    # A game added by hand straight into a parent folder (~/Games/Foo.sh) has
    # that parent as its folder; removing it would take the library with it.
    if any(_is_within(folder, cand_real) for folder in library_reals):
        return {
            "removable": False,
            "reason": msg("add.archive.refusing_to_remove_folder_contains_library"),
        }
    if downloads_folder:
        downloads_real = _real(downloads_folder)
        if cand_real == downloads_real:
            return {
                "removable": False,
                "reason": msg("add.archive.refusing_to_remove_downloads_folder"),
            }
        if _is_within(downloads_real, cand_real):
            return {
                "removable": False,
                "reason": msg(
                    "add.archive.refusing_to_remove_folder_contains_downloads"
                ),
            }
    if new_destination:
        new_real = _real(new_destination)
        # Equal folders = in-place replace: what gets removed is the renamed
        # .wlib-old-* backup, not the destination itself.
        if cand_real != new_real and _is_within(new_real, cand_real):
            return {
                "removable": False,
                "reason": msg("add.archive.refusing_to_remove_parent_of_new"),
            }
    if old_exe:
        old_exe_path = _absolute_game_path(old_exe)
        old_exe_real = _real(old_exe_path)
        try:
            exe_exists = os.path.isfile(old_exe_path)
        except OSError:
            exe_exists = False
        if not exe_exists or not _is_within(old_exe_real, cand_real):
            return {
                "removable": False,
                "reason": msg("add.archive.old_folder_no_longer_contains_games"),
            }
    else:
        # Without an exe to anchor on, refuse empty/missing candidates only.
        if not os.path.isdir(candidate):
            return {
                "removable": False,
                "reason": msg("add.archive.previous_folder_missing"),
            }
    for other in other_paths or []:
        if not other:
            continue
        other_real = _real(str(other))
        if _is_within(other_real, cand_real):
            return {
                "removable": False,
                "reason": msg("add.archive.folder_contains_another_library_game"),
            }
    in_place = bool(new_destination) and cand_real == _real(new_destination)
    if not in_place and holds_prefix(cand_real, own_prefixes):
        return {"removable": False, "reason": PREFIX_IN_FOLDER}
    # Last: off Linux this walks the tree. A mount inside the folder (a bind
    # mount of a shared folder) would be emptied by the delete.
    nested = mount_points_within(cand_real)
    if nested:
        return {
            "removable": False,
            "reason": msg(
                "add.archive.refusing_to_remove_folder_contains_mounted",
                folder=nested[0],
            ),
        }
    return {"removable": True, "reason": ""}


def relative_inside(path: str, root: str) -> str | None:
    """Relative path of `path` inside `root`, or None when outside."""
    path_real = _real(path)
    root_real = _real(root)
    if path_real == root_real:
        return ""
    prefix = root_real.rstrip(os.sep) + os.sep
    if path_real.startswith(prefix):
        return os.path.relpath(path_real, root_real)
    return None


def relocate_launch_targets(
    old_root: str,
    new_root: str,
    targets: list[dict[str, object]],
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """Repoint targets inside old_root to the same relative path in new_root.

    Returns (updated, unmoved): updated holds the new target dicts (with
    exe_path rewritten when the file exists in the new install); unmoved
    holds the targets left unchanged because the file is missing there.
    Targets outside old_root are left unchanged and not reported.
    """
    updated: list[dict[str, object]] = []
    unmoved: list[dict[str, object]] = []
    for target in targets:
        exe = str(target.get("exe_path") or "")
        rel = _relative_inside(exe, old_root) if old_root and exe else None
        if rel is None or rel == "":
            updated.append(dict(target))
            continue
        candidate = os.path.join(new_root, rel)
        if os.path.isfile(candidate):
            next_target = dict(target)
            next_target["exe_path"] = candidate
            updated.append(next_target)
        else:
            updated.append(dict(target))
            unmoved.append(dict(target))
    return updated, unmoved


def _relocate_targets_of_install(
    exe_folders: tuple[str, str],
    install_folders: tuple[str, str],
    targets: list[dict[str, object]],
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """relocate_launch_targets() for an update: (old, new) folders of the
    executable first, then of the whole install for the targets still unmoved.

    A target can be beside the executable's folder (`Extras/Viewer.exe` of a
    game that starts `Game/Game.exe`).
    """
    updated, unmoved = relocate_launch_targets(*exe_folders, targets)
    by_install, still_unmoved = relocate_launch_targets(*install_folders, targets)
    result: list[dict[str, object]] = []
    missing: list[dict[str, object]] = []
    for before, near, inside in zip(targets, updated, by_install, strict=True):
        moved = near if near["exe_path"] != before["exe_path"] else inside
        result.append(moved)
        if moved["exe_path"] == before["exe_path"] and (
            before in unmoved or before in still_unmoved
        ):
            missing.append(dict(before))
    return result, missing


def _point_missing_at_backup(
    updated: list[dict[str, object]],
    unmoved: list[dict[str, object]],
    destination: str,
    old_backup: str,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """After an in-place swap, repoint targets the new tree lacks at the backup.

    A target whose path is inside `destination` but whose file is not in the
    new version points at the same relative path in `old_backup`, and is
    listed as needing attention with the backup folder.
    """
    result: list[dict[str, object]] = []
    repointed: list[dict[str, object]] = []
    for target in updated:
        exe = str(target.get("exe_path") or "")
        rel = _relative_inside(exe, destination) if exe else None
        if rel and not os.path.isfile(exe):
            backup_path = os.path.join(old_backup, rel)
            if os.path.isfile(backup_path):
                next_target = dict(target)
                next_target["exe_path"] = backup_path
                result.append(next_target)
                repointed.append({**next_target, "backup_folder": old_backup})
                continue
        result.append(target)
    if not repointed:
        return updated, unmoved
    moved_ids = {t.get("id") for t in repointed if t.get("id") is not None}
    kept = [t for t in unmoved if t.get("id") is None or t.get("id") not in moved_ids]
    # The default target has no id; match it on its old path instead.
    repointed_default = any(t.get("id") is None for t in repointed)
    if repointed_default:
        kept = [t for t in kept if t.get("id") is not None]
    return result, kept + repointed


_MOUNTINFO = "/proc/self/mountinfo"
_MOUNTINFO_ESCAPE_RE = re.compile(r"\\([0-7]{3})")


def _linux_mount_points() -> list[str] | None:
    """Every mount point of this process on Linux, or None when unknown."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        with open(_MOUNTINFO, encoding="utf-8", errors="surrogateescape") as fh:
            lines = fh.readlines()
    except OSError:
        return None
    points: list[str] = []
    for line in lines:
        fields = line.split(" ")
        if len(fields) > 4:
            # The kernel writes space, tab, newline and backslash as \ooo.
            points.append(
                _MOUNTINFO_ESCAPE_RE.sub(lambda m: chr(int(m.group(1), 8)), fields[4])
            )
    return points


def mount_points_within(path: str) -> list[str]:
    """Mount points at or below `path`, sorted ([] when there are none).

    shutil.rmtree goes into a mounted folder like any other folder, so a bind
    mount inside a game folder would lose the shared folder's files. On Linux
    the mount table is read (a bind mount on the same filesystem looks like a
    plain folder to os.path.ismount). Elsewhere the tree is walked without
    going into mounts. Windows rmtree does not go into mounted volumes, so
    only `path` itself is checked there.
    """
    root = real_path(path)
    points = _linux_mount_points()
    if points is not None:
        return sorted({point for point in points if is_within_real(point, root)})
    found: list[str] = []
    if os.path.ismount(root):
        found.append(root)
    if _is_windows():
        return found
    for dirpath, dirnames, _files in os.walk(root, followlinks=False):
        keep: list[str] = []
        for name in dirnames:
            child = os.path.join(dirpath, name)
            if os.path.ismount(child):
                found.append(child)
            else:
                keep.append(name)
        dirnames[:] = keep
    return sorted(found)


def remove_tree_collect(path: str) -> list[str]:
    """Remove a tree, collecting errors instead of aborting halfway.

    A tree with a mount point in it is not touched: deleting it would erase
    the mounted folder's files, which belong to something else.
    """
    mounts = mount_points_within(path)
    if mounts:
        return [msg("add.archive.mounted_folder", folder=mount) for mount in mounts]
    errors: list[str] = []

    def _onerror(_func: object, p: str, _exc: object) -> None:
        errors.append(str(p))

    try:
        shutil.rmtree(path, onexc=_onerror)
    except OSError as exc:
        errors.append(str(exc))
    return errors


def other_game_paths(exclude_id: int | None = None) -> list[str]:
    """Paths that other library games need: executables, launch targets,
    save-folder overrides, custom Wine prefixes and the shared Wine prefix.

    A folder that holds one of these must not be removed or moved for a
    different game.
    """
    from core.database import get_all_games, get_setting, list_launch_targets_for_games

    paths: list[str] = []
    try:
        games = get_all_games()
    except OSError:
        return []
    ids: list[int] = []
    for game in games:
        try:
            gid = int(str(game.get("id", 0)))
        except (TypeError, ValueError):
            continue
        if exclude_id is not None and gid == exclude_id:
            continue
        ids.append(gid)
        for field in ("exe_path", "save_path_override", "custom_prefix"):
            value = str(game.get(field) or "")
            if field != "exe_path":
                value = value.strip()
            if value:
                paths.append(value)
    try:
        shared_prefix = str(get_setting("wine_prefix_path") or "").strip()
    except OSError:
        shared_prefix = ""
    if shared_prefix:
        paths.append(shared_prefix)
    if ids:
        try:
            by_game = list_launch_targets_for_games(ids)
            for targets in by_game.values():
                for target in targets:
                    exe = str(target.get("exe_path") or "")
                    if exe:
                        paths.append(exe)
        except OSError:
            pass
    return paths


def _part_install(
    old_exe: str, old_game: Mapping[str, object], game_id: int | None
) -> tuple[str, str, list[str]]:
    """(version, part folder name, executables of the other parts) of an install.

    The version is the default target's own when `old_exe` is the default.
    """
    from core.database import (
        default_target_version,
        get_game,
        has_parts,
        is_version_launch_target,
        list_game_launch_targets,
    )

    version = default_target_version(old_game)
    if game_id is None:
        return version, "", []
    targets = list_game_launch_targets(game_id)
    default = get_game(game_id) or old_game
    if not has_parts(targets):
        # The first part of a game can be alone, in a folder named after it.
        return version, default_part_folder(default, targets), []
    exe_real = _real(old_exe)
    name = ""
    others: list[str] = []
    for exe, label, own_folder in [
        (
            str(default.get("exe_path") or ""),
            str(default.get("default_target_label") or ""),
            True,
        ),
        *((t["exe_path"], t["label"], is_version_launch_target(t)) for t in targets),
    ]:
        absolute = _absolute_game_path(exe)
        path = _real(absolute) if absolute else ""
        if path == exe_real:
            name = name or sanitize_path_segment(label)
        elif path and own_folder:
            others.append(path)
    return version, name, others


def part_destination_forms(
    library_folder: str,
    pattern: str,
    creator: str,
    title: str,
    version: str,
    engine: str,
    part_folder: str,
) -> list[str]:
    """`destination_forms()` plus the folders that `part_destination()` can give."""
    forms = destination_forms(library_folder, pattern, creator, title, version, engine)
    if not part_folder:
        return forms
    return [
        *forms,
        *(f"{form} ({part_folder})" for form in forms),
        *destination_forms(
            library_folder, pattern, creator, title, part_folder, engine
        ),
    ]


def default_part_folder(
    game: Mapping[str, object], targets: Sequence[Mapping[str, object]]
) -> str:
    """The folder name of a default target that is a part, or ""."""
    from core.database import has_parts
    from core.game_parts import has_part_number

    label = str(game.get("default_target_label") or "")
    if has_parts(targets) or has_part_number(label):
        return sanitize_path_segment(label)
    return ""


def old_install_root(
    old_exe: str,
    old_game: Mapping[str, object],
    library_folders: Sequence[str],
    pattern: str,
    names: Sequence[tuple[str, str]],
    engine: str,
    game_id: int | None,
) -> str:
    """Find the folder the previous version was installed into.

    An archive that wraps the game in a subfolder leaves the executable one
    level below the install folder, so its own folder is not the install
    root. Rebuild the old destination from the stored version and use it
    when it holds the executable and no other game; otherwise fall back to
    the executable's folder.
    """
    exe_dir = os.path.dirname(os.path.abspath(old_exe))
    exe_real = _real(old_exe)
    library_reals = {_real(folder) for folder in library_folders if folder}
    old_version, part_folder, part_exes = _part_install(old_exe, old_game, game_id)
    candidates = [
        *names,
        (str(old_game.get("developer") or ""), str(old_game.get("title") or "")),
    ]
    others = [_real(path) for path in other_game_paths(game_id)]
    best = best_real = ""
    for folder in library_folders:
        if not folder:
            continue
        for creator, title in candidates:
            if not title.strip():
                continue
            for root in part_destination_forms(
                folder, pattern, creator, title, old_version, engine, part_folder
            ):
                root_real = _real(root)
                if (
                    root_real in library_reals
                    or _is_root(root_real)
                    or not _is_within(exe_real, root_real)
                    or any(_is_within(other, root_real) for other in others)
                    # The folder of all seasons is not the folder of one.
                    or any(_is_within(other, root_real) for other in part_exes)
                ):
                    continue
                if len(root_real) > len(best_real):
                    best, best_real = root, root_real
    if best and best_real != _real(exe_dir):
        return best
    return exe_dir


def version_destination(
    destination: str,
    game_id: int,
    name: str,
    library_folder: str,
    pattern: str,
    creator: str,
    title: str,
    engine: str,
) -> str:
    """Resolve the same version roots for preview and extraction, including missing folders."""
    from core.database import (
        default_target_version,
        get_game,
        get_library_folders,
        is_version_launch_target,
        list_game_launch_targets,
    )

    game = get_game(game_id)
    if not game or not absolute_game_path(game.get("exe_path")):
        raise ArchiveInstallError(
            msg("add.archive.install_game_before_adding_another_version")
        )
    folders, _ = get_library_folders()
    if library_folder not in folders:
        folders.append(library_folder)

    def root(exe: object, version: object) -> str:
        return old_install_root(
            absolute_game_path(exe),
            {**game, "exe_path": exe, "version": version},
            folders,
            pattern,
            [(creator, title)],
            str(game.get("engine") or engine),
            game_id,
        )

    roots = [root(game["exe_path"], default_target_version(game))]
    for target in list_game_launch_targets(game_id):
        if is_version_launch_target(target):
            roots.append(
                target["install_root"] or root(target["exe_path"], target["version"])
            )
    occupied = {os.path.normcase(real_path(path)) for path in roots}
    dest_key = os.path.normcase(real_path(destination))
    # A folder that holds a version deeper inside, or any folder that already
    # exists, would make the install fail: give the version its own name.
    holds_version = any(is_within_real(root_key, dest_key) for root_key in occupied)
    if not holds_version and not os.path.lexists(destination):
        return destination
    base = f"{destination} ({sanitize_path_segment(name) or 'version'})"
    candidate = base
    number = 2
    while (
        os.path.lexists(candidate) or os.path.normcase(real_path(candidate)) in occupied
    ):
        candidate = f"{base} {number}"
        number += 1
    return candidate


def part_destination(
    destination: str,
    game_id: int,
    name: str,
    library_folder: str,
    pattern: str,
    creator: str,
    title: str,
    engine: str,
    *,
    replacing: str = "",
) -> str:
    """The folder for a part, for preview and install: never inside or around
    the folder of another target, so removing one part cannot remove another.

    `replacing` is the executable an update replaces; its own folder is free.
    """
    from core.database import (
        default_target_version,
        get_game,
        get_library_folders,
        list_game_launch_targets,
    )

    game = get_game(game_id)
    if not game:
        return destination
    folders, _ = get_library_folders()
    if library_folder not in folders:
        folders.append(library_folder)

    def root(exe: str, version: str, stored: str = "") -> str:
        absolute = _absolute_game_path(exe)
        if not absolute:
            return ""
        if stored and _is_within(_real(absolute), _real(stored)):
            return stored
        return _old_install_root(
            absolute,
            {**game, "exe_path": exe, "version": version},
            folders,
            pattern,
            [(creator, title)],
            str(game.get("engine") or engine),
            game_id,
        )

    entries = [
        (str(game.get("exe_path") or ""), default_target_version(game), "", True),
        *(
            (t["exe_path"], t["version"], t["install_root"], bool(t["version_kind"]))
            for t in list_game_launch_targets(game_id)
        ),
    ]
    replaced_real = _real(replacing) if replacing else ""
    own_root = ""
    others: list[tuple[str, bool]] = []
    for exe, version, stored, own_folder in entries:
        found = root(exe, version, stored)
        if not found:
            continue
        if replaced_real and _real(_absolute_game_path(exe)) == replaced_real:
            own_root = own_root or _real(found)
        else:
            others.append((_real(found), own_folder))
    library_real = _real(os.path.expanduser(library_folder))
    roots = [
        found
        for found, own_folder in others
        # A game file loose in the library folder is not a folder to avoid.
        if not _is_within(library_real, found)
        # A tool of the replaced part moves with it.
        and not (not own_folder and own_root and _is_within(found, own_root))
    ]

    def inside(path: str) -> bool:
        real = _real(path)
        return any(_is_within(real, found) for found in roots)

    def free(path: str) -> bool:
        real = _real(path)
        if inside(path) or any(_is_within(found, real) for found in roots):
            return False
        return not os.path.lexists(path) or (bool(own_root) and real == own_root)

    if free(destination):
        return destination
    # Another name inside another part's folder would still be inside it, so
    # the new folder goes beside the outermost folder that belongs to a part.
    base = destination
    path = destination
    while (parent := os.path.dirname(path)) != path:
        path = parent
        if inside(path):
            base = path
    base = f"{base} ({sanitize_path_segment(name) or 'part'})"
    candidate = base
    number = 2
    while not free(candidate):
        candidate = f"{base} {number}"
        number += 1
    return candidate


def _latest_version(game: Mapping[str, object]) -> str:
    from core.sources.tracking import effective_game

    tracked = effective_game(int(str(game.get("id")))) or game
    return str(tracked.get("latest_version") or "")


def is_latest_version(game: Mapping[str, object], version: str) -> bool:
    """Whether files of this version are the thread's latest known release."""
    from core.versions import same_version

    latest = _latest_version(game)
    return bool(version.strip() and latest.strip()) and same_version(version, latest)


def _target_to_update(game_id: int, target_id: int) -> LaunchTarget:
    """The part or ordinary target that an update replaces."""
    from core.database import (
        is_part_target,
        is_version_launch_target,
        list_game_launch_targets,
    )

    for target in list_game_launch_targets(game_id):
        if target["id"] == target_id:
            if is_version_launch_target(target) and not is_part_target(target):
                raise ArchiveInstallError(
                    msg("common.message.version_targets_cannot_replaced_by_update")
                )
            return target
    raise ArchiveInstallError(msg("common.message.launch_target_does_not_belong"))


def pattern_destination(
    library_folder: str,
    pattern: str,
    creator: str,
    title: str,
    version: str,
    engine: str,
    *,
    game_id: int | None = None,
    mode: str = "",
    name: str = "",
    part: str = "",
    replacing: str = "",
) -> str:
    """The folder an install uses, for the preview and the install itself.

    `name` is the version's or the part's name, `part` the part of the files,
    and `replacing` the executable that an update replaces.
    """
    from core.database import get_game, has_parts, list_game_launch_targets

    destination = build_destination(
        library_folder,
        pattern,
        creator,
        title,
        # A part without a version gets its name in place of the version.
        version if version.strip() else part,
        engine,
    )
    if game_id is None:
        return destination
    if mode == "version":
        return version_destination(
            destination, game_id, name, library_folder, pattern, creator, title, engine
        )
    if mode == "part" or (
        has_parts(list_game_launch_targets(game_id))
        and str((get_game(game_id) or {}).get("exe_path") or "").strip()
    ):
        return part_destination(
            destination,
            game_id,
            name,
            library_folder,
            pattern,
            creator,
            title,
            engine,
            replacing=replacing,
        )
    return destination


def replaced_install_root(
    target: LaunchTarget | None,
    old_exe: str,
    game: Mapping[str, object],
    library_folders: Sequence[str],
    pattern: str,
    names: Sequence[tuple[str, str]],
    engine: str,
    game_id: int | None,
) -> str:
    """The install folder that an update replaces; a part knows its own."""
    from core.database import is_part_target

    if target is not None and is_part_target(target):
        stored = target["install_root"]
        if stored and _is_within(_real(old_exe), _real(stored)):
            return stored
        game = {**game, "exe_path": target["exe_path"], "version": target["version"]}
    return _old_install_root(
        old_exe, game, library_folders, pattern, names, engine, game_id
    )


def _part_in_folder(game_id: int | None, target_id: int | None, folder: str) -> str:
    """The name of another part of the game inside `folder`, or ""."""
    from core.database import is_part_target, list_game_launch_targets

    for target in list_game_launch_targets(game_id) if game_id is not None else []:
        if (
            target["id"] != target_id
            and is_part_target(target)
            and _is_within(_real(_absolute_game_path(target["exe_path"])), folder)
        ):
            return target["label"]
    return ""


def _add_part_row(
    game: Mapping[str, object],
    part: str,
    version: str,
    exe_path: str,
    destination: str,
    *,
    make_default: bool,
    is_release: bool,
    installed_part: str,
    default_root: str,
    last_installed_at: str,
) -> LaunchTarget | None:
    """Store a new part. Returns its target, or None when it is the default now."""
    from core.database import add_game_part

    row = add_game_part(
        int(str(game.get("id"))),
        label=part,
        exe_path=exe_path,
        version=version.strip(),
        install_root=destination,
        make_default=make_default,
        is_release=is_release,
        default_label=str(game.get("default_target_label") or "").strip()
        or installed_part.strip(),
        default_root=default_root,
        last_installed_at=last_installed_at,
    )
    if row is None:
        raise ArchiveInstallError(msg("add.archive.game_to_update_not_found"))
    return None if make_default else row


def _repoint_default(game_id: int, exe_path: str) -> None:
    """Move the default target with a replaced folder; it keeps its own version."""
    from core.database import (
        default_part_version,
        encode_default_part,
        get_game,
        update_game,
    )

    own = default_part_version(get_game(game_id) or {})
    _ = update_game(
        game_id,
        {"exe_path": exe_path},
        default_part=None if own is None else encode_default_part(exe_path, own),
    )


class _UpdateWrites(NamedTuple):
    """What an update writes: game fields, `games.default_part`, the target."""

    fields: dict[str, object]
    default_part: str | None
    target_update: tuple[int, dict[str, object]] | None


def _update_writes(
    game: Mapping[str, object],
    target: LaunchTarget | None,
    part: str,
    version: str,
    exe_path: str,
    destination: str,
    *,
    part_current: bool,
    installed: bool,
) -> _UpdateWrites:
    """The library changes of an update of the default (`target` None) or a target.

    `games.version` changes only for the thread's current release and for the
    target that holds the installed release; another part keeps its version to
    itself. The target with the new files follows the game's launch mode again.
    """
    from core.database import (
        LAUNCH_TARGET_PART_KIND,
        default_part_version,
        default_target_version,
        encode_default_part,
        is_part_target,
    )
    from core.game_parts import has_part_number, installed_part_name, same_part
    from core.versions import same_version

    version = version.strip()
    default_name = str(game.get("default_target_label") or "").strip()
    name = target["label"] if target is not None else default_name
    known_name = name or installed_part_name(game, default_target_version(game))
    new_name = name
    if part and not installed and target is None:
        new_name = part
    elif (
        part and (not name or has_part_number(name)) and not same_part(known_name, part)
    ):
        new_name = part
    own_version = default_part_version(game)
    is_current = part_current or is_latest_version(game, version)
    default_part: str | None = None
    if target is None:
        fields: dict[str, object] = {"exe_path": exe_path, "default_launch_mode": ""}
        if new_name != name:
            fields["default_target_label"] = new_name
        # A first install of a part leaves the installed version alone: other
        # synced computers can have it.
        release = is_current or (own_version is None and (installed or not part))
        default_part = "" if release else encode_default_part(exe_path, version)
        if release:
            fields["version"] = version
        return _UpdateWrites(fields, default_part, None)
    target_fields: dict[str, object] = {"exe_path": exe_path, "launch_mode": ""}
    if new_name != name:
        target_fields["label"] = new_name
    if not (is_part_target(target) or same_part(new_name, part)):
        return _UpdateWrites({"version": version}, None, (target["id"], target_fields))
    target_fields.update(
        version=version,
        install_root=destination,
        version_kind=LAUNCH_TARGET_PART_KIND,
    )
    if not is_current and (
        own_version is None or not same_version(target["version"], game.get("version"))
    ):
        return _UpdateWrites({}, None, (target["id"], target_fields))
    if own_version is None:
        default_part = encode_default_part(game.get("exe_path"), game.get("version"))
    return _UpdateWrites(
        {"version": version}, default_part, (target["id"], target_fields)
    )


def part_names_problem(
    game: Mapping[str, object],
    targets: Sequence[Mapping[str, object]],
    name: str,
    installed_name: str,
) -> str:
    """Why a new part cannot have this name, or ""."""
    from core.game_parts import same_part

    if not name.strip():
        return msg("add.install.enter_a_name")
    default_name = (
        str(game.get("default_target_label") or "").strip() or installed_name.strip()
    )
    if not default_name:
        return msg("add.install.enter_the_name")
    taken = [
        default_name,
        *(str(t["label"]) for t in targets if t["version_kind"] == "part"),
    ]
    if any(same_part(name, other) for other in taken):
        return msg("add.archive.game_already_has_part", name=name.strip())
    if any(same_part(default_name, other) for other in taken[1:]):
        return msg("add.archive.game_already_has_part", name=default_name)
    return ""


# How many folders above an executable a previous path is looked for.
_MAX_PREVIOUS_FOLDERS = 3


def _previous_exe_relpaths(old_exe: str, old_root: str) -> list[str]:
    """Where a new version can hold the previous launch file, best first.

    The same path inside the install folder comes first. Shorter ends of it
    follow, for an archive that lost an outer folder. When the executable is
    directly in `old_root`, that can be a folder below the game's real one (a
    game that was added by hand), so longer ends of its path follow too.
    """
    rel = _relative_inside(old_exe, old_root) if old_exe and old_root else ""
    if not rel:
        return []
    inside = rel.split(os.sep)
    relpaths = [os.path.join(*inside[start:]) for start in range(len(inside))]
    if len(inside) == 1:
        above = _real(old_exe).split(os.sep)[1:]
        longest = min(len(above), _MAX_PREVIOUS_FOLDERS + 1)
        relpaths += [os.path.join(*above[-count:]) for count in range(longest, 1, -1)]
    return relpaths


def _in_one_subfolder(folder: str, rel: str) -> str:
    """`rel` in a direct subfolder of `folder`, or "" unless exactly one has it.

    An outer folder often has the version in its name (`Title-1.0/bin/x.exe`),
    so the next version has the same path in a folder with another name.
    """
    try:
        with os.scandir(folder) as entries:
            found = [
                path
                for entry in entries
                if entry.is_dir(follow_symlinks=False)
                and os.path.isfile(path := os.path.join(entry.path, rel))
            ]
    except OSError:
        return ""
    return found[0] if len(found) == 1 else ""


def _pick_exe(
    destination: str,
    old_exe: str = "",
    old_root: str = "",
    preferred_title: str = "",
) -> str:
    """The launch file of a new version: the previous one, or wLib's own choice.

    `old_root` is the folder the previous version was installed into.
    """
    from core.game_scan import find_launcher

    relpaths = _previous_exe_relpaths(old_exe, old_root)
    for rel in relpaths:
        candidate = os.path.join(destination, rel)
        if os.path.isfile(candidate):
            return candidate
        if os.path.dirname(rel) and (found := _in_one_subfolder(destination, rel)):
            return found
    # The name alone says the least, so its subfolders come after every path.
    if relpaths and (
        found := _in_one_subfolder(destination, os.path.basename(relpaths[0]))
    ):
        return found
    # Archives often nest the game a few single folders deep (Game/Game v1/...).
    return find_launcher(destination, depth=4, preferred_title=preferred_title)


_MAX_LAUNCH_CANDIDATES = 50
_MAX_CANDIDATE_DEPTH = 4


def list_launch_candidates(root: str) -> list[str]:
    """Launch files under `root` (depth 4, at most 50) as relative paths.

    Uses the same file filter as `find_launcher`, so it never offers a file
    the automatic pick would skip (crash reporters, installers, documents).
    """
    from core.game_scan import list_launcher_files

    found: list[str] = []

    def walk(folder: str, depth: int) -> None:
        if len(found) >= _MAX_LAUNCH_CANDIDATES:
            return
        for name in list_launcher_files(folder):
            if len(found) >= _MAX_LAUNCH_CANDIDATES:
                return
            found.append(os.path.relpath(os.path.join(folder, name), root))
        if depth >= _MAX_CANDIDATE_DEPTH:
            return
        try:
            entries = sorted(os.scandir(folder), key=lambda entry: entry.name.lower())
        except OSError:
            return
        for entry in entries:
            if (
                not entry.is_symlink()
                and entry.is_dir(follow_symlinks=False)
                and entry.name.lower() not in ("__macosx", ".git")
            ):
                walk(entry.path, depth + 1)

    walk(root, 1)
    return [path.replace(os.sep, "/") for path in found]


def _checked_exe_relpath(exe_relpath: str) -> str:
    """Refuse an absolute or parent-escaping relative path."""
    rel = str(exe_relpath or "").strip().replace("\\", "/")
    parts = [part for part in rel.split("/") if part not in ("", ".")]
    if (
        not parts
        or rel.startswith("/")
        or os.path.isabs(rel)
        or re.match(r"^[A-Za-z]:", rel)
        or any(part == ".." for part in parts)
    ):
        raise ArchiveInstallError(msg("add.archive.chosen_launch_file_path_not_valid"))
    return "/".join(parts)


def in_torrent_area(path: str) -> bool:
    """Whether `path` lies inside any known download root's torrent staging area."""
    from core.downloads import roots

    return roots.is_inside_known_area(path, "torrent")


def _checked_torrent_folder(path: str) -> str:
    folder = os.path.abspath(os.path.expanduser(str(path or "").strip()))
    if not folder or not os.path.isdir(folder) or os.path.islink(folder):
        raise ArchiveInstallError(msg("add.archive.downloaded_folder_not_found"))
    if not in_torrent_area(folder):
        raise ArchiveInstallError(
            msg("common.message.only_folders_downloaded_by_wlibs_torrent")
        )
    return folder


def _torrent_seeding(path: str) -> bool:
    from core.downloads.torrents import supervisor

    return supervisor.is_seeding_path(path)


def _place_folder(
    source: str,
    staging: str,
    *,
    seeding: bool,
    workers: int,
    cancel: threading.Event | None,
    progress: Callable[[str], None],
    required_bytes: int | None = None,
) -> str:
    """Fill `staging` from a downloaded folder; returns the source path when it was moved.

    A seeding torrent keeps its files, so they are copied. Otherwise the folder
    is moved when both sit on one drive, and copied when they do not.
    """
    if not seeding:
        try:
            # Recorded first: after a crash the staging folder holds the only
            # copy, and the next install's cleanup must put it back.
            write_moved_record(staging, source)
            os.rmdir(staging)
            os.replace(source, staging)
            return source
        except OSError:
            remove_moved_record(staging)
            os.makedirs(staging, exist_ok=True)
        # A rename that failed means a copy after all, so it needs the room.
        ensure_free_space(staging, required_bytes)
    progress(msg("add.progress.copying"))
    _ = copy_tree_parallel(source, staging, workers, cancel)
    return ""


def _checked_source_file(path: str) -> tuple[str, VolumeSet | None, str]:
    """The file to install from, its multi-part set and its format.

    The format is "zip", "7z", "rar", "tar", or "file" for a single game file.
    """
    if not path or not os.path.isfile(path):
        raise ArchiveInstallError(msg("common.message.archive_file_not_found"))
    volumes = volume_set(path)
    if volumes is not None:
        check_volume_set(volumes)
        # Any part may be chosen; extraction always starts from the first.
        path = volumes.first
    fmt = archive_format(path)
    if fmt not in ("zip", "7z", "rar", "tar"):
        problem = single_file_problem(path)
        if problem:
            raise ArchiveInstallError(problem)
        fmt = "file"
    codec_error = _tar_codec_error(path) if fmt == "tar" else ""
    if codec_error:
        raise ArchiveInstallError(codec_error)
    return path, volumes, fmt


def _file_bytes(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError as exc:
        raise ArchiveInstallError(
            msg("add.archive.could_not_read_file", reason=exc.strerror or exc)
        ) from exc


def _place_file(
    source: str,
    staging: str,
    *,
    limit_names: bool,
    cancel: threading.Event | None,
    bytes_cb: Callable[[int, int], None] | None = None,
) -> str:
    """Copy one game file into `staging` in blocks; returns its name there.

    That file is the launch file, whatever its name is: `Updater.exe` is the
    game here, so the automatic pick must not see it.
    """
    name = single_file_name(source)
    if limit_names:
        name = NameMapper().map(name)
    target = os.path.join(staging, name)
    try:
        with open(source, "rb") as reader:
            info = os.fstat(reader.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise ArchiveInstallError(
                    msg("add.archive.chosen_file_not_regular_file")
                )
            done = 0
            reported = time.monotonic()
            with open(target, "xb") as writer:
                while chunk := reader.read(_COPY_CHUNK):
                    _check_cancel(cancel)
                    _ = writer.write(chunk)
                    done += len(chunk)
                    now = time.monotonic()
                    if bytes_cb is not None and now - reported >= 1:
                        reported = now
                        bytes_cb(min(done, info.st_size), info.st_size)
        if done != info.st_size:
            raise ArchiveInstallError(msg("add.archive.file_changed_while_wlib_copied"))
        with contextlib.suppress(OSError):
            os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
    except OSError as exc:
        if _disk_full(exc):
            raise ArchiveInstallError(
                msg("add.archive.drive_full_while_copying")
            ) from exc
        raise ArchiveInstallError(
            msg("add.archive.could_not_copy_file", reason=exc.strerror or exc)
        ) from exc
    with contextlib.suppress(OSError):
        _ = apply_execute_bits(staging)
    return name


_SAVE_UNDO_PREFIX = ".wlib-undo-"


class _SaveCarryUndo:
    """Makes the save copies into a moved download reversible.

    A download that was moved (not copied) into staging is the only copy of
    its files. Before a carried save replaces one of them, the original is
    renamed into a hidden folder inside staging; rollback() puts the
    originals back and removes the files the copies added, so a cancelled or
    failed install returns the download as it was. With `journal`, each path
    is recorded (in the moved record) before it changes, so the cleanup after
    a crash can do the same.
    """

    def __init__(
        self, root: str, journal: Callable[[Mapping[str, object]], None] | None = None
    ) -> None:
        self.root: str = os.path.abspath(root)
        self.name: str = f"{_SAVE_UNDO_PREFIX}{time.time_ns()}"
        self._journal: Callable[[Mapping[str, object]], None] | None = journal
        self._seen: set[str] = set()
        self._created: list[str] = []
        self._saved: list[str] = []
        # What the journal names: also paths whose change did not finish.
        self._logged_created: list[str] = []
        self._logged_saved: list[str] = []

    def _log_changes(self, changes: Sequence[tuple[str, bool]]) -> None:
        """Record `(rel, replaced)` changes in the journal with one write.

        A whole save folder is journalled at once, so carrying hundreds of
        files costs one record write, not one per file.
        """
        if not changes:
            return
        created = [rel for rel, replaced in changes if not replaced]
        saved = [rel for rel, replaced in changes if replaced]
        self._logged_created.extend(created)
        self._logged_saved.extend(saved)
        if self._journal is None:
            return
        try:
            self._journal(
                {
                    "folder": self.name,
                    "created": list(self._logged_created),
                    "saved": list(self._logged_saved),
                }
            )
        except BaseException:
            del self._logged_created[len(self._logged_created) - len(created) :]
            del self._logged_saved[len(self._logged_saved) - len(saved) :]
            raise

    def _rel(self, path: str) -> str | None:
        return _rel_below(path, self.root)

    def _plan(self, dst: str, planned: set[str]) -> tuple[str, bool] | None:
        """`(rel, replaced)` for a write to `dst`, or None when it needs no undo."""
        rel = self._rel(dst)
        if rel is None or rel in self._seen or rel in planned:
            return None
        path = os.path.join(self.root, rel)
        if os.path.isdir(path) and not os.path.islink(path):
            return None
        return rel, os.path.lexists(path)

    def _apply(self, rel: str, replaced: bool) -> None:
        self._seen.add(rel)
        if replaced:
            saved = os.path.join(self.root, self.name, rel)
            os.makedirs(os.path.dirname(saved), exist_ok=True)
            os.rename(os.path.join(self.root, rel), saved)
            self._saved.append(rel)
        else:
            self._created.append(rel)

    def before_write(self, dst: str) -> None:
        change = self._plan(dst, set())
        if change is None:
            return
        self._log_changes([change])
        self._apply(*change)

    def before_tree(self, source: str, destination: str) -> None:
        """Prepare for copy_folder_contents(source, destination)."""
        if not os.path.isdir(source):
            return
        changes: list[tuple[str, bool]] = []
        planned: set[str] = set()
        for current, dirnames, filenames in os.walk(source, followlinks=False):
            dirnames[:] = [
                name
                for name in dirnames
                if not os.path.islink(os.path.join(current, name))
            ]
            rel_dir = os.path.relpath(current, source)
            for name in filenames:
                full = os.path.join(current, name)
                if os.path.islink(full) or not os.path.isfile(full):
                    continue
                change = self._plan(os.path.join(destination, rel_dir, name), planned)
                if change is not None:
                    planned.add(change[0])
                    changes.append(change)
        # One journal write names every change before any of them happens.
        self._log_changes(changes)
        for change in changes:
            self._apply(*change)

    def copy(self, src: str, dst: str) -> object:
        if os.path.isdir(dst) and not os.path.islink(dst):
            dst = os.path.join(dst, os.path.basename(src))
        self.before_write(dst)
        return shutil.copy2(src, dst)

    def rollback(self) -> bool:
        """Undo the copies; False when something could not be put back."""
        return _undo_save_copies(
            self.root, self.name, self._created, self._saved, strict=True
        )

    def discard(self, root: str) -> None:
        """Drop the kept originals once the tree moved to `root` for good."""
        shutil.rmtree(os.path.join(root, self.name), ignore_errors=True)


def extract_archive(
    archive_path: str,
    staging: str,
    *,
    library_folder: str,
    password: str = "",
    cancel: threading.Event | None = None,
    bytes_cb: Callable[[int, int], None] | None = None,
) -> None:
    """Extract an archive into the empty folder `staging` with the install rules.

    The same format checks, safety checks, free space check and password
    handling as install_archive(), for archives that are not game installs
    (mods). `library_folder` is the folder whose drive must hold the files.
    Raises ArchiveInstallError (InstallCancelled on cancel); the caller
    deletes `staging` on failure.
    """
    archive_path = os.path.expanduser(str(archive_path or "").strip())
    if not archive_path or not os.path.isfile(archive_path):
        raise ArchiveInstallError(msg("common.message.archive_file_not_found"))
    volumes = volume_set(archive_path)
    if volumes is not None:
        check_volume_set(volumes)
        archive_path = volumes.first
    fmt = archive_format(archive_path)
    if fmt not in ("zip", "7z", "rar", "tar"):
        raise ArchiveInstallError(UNSUPPORTED_FORMAT_MESSAGE)
    if fmt == "tar":
        codec_error = _tar_codec_error(archive_path)
        if codec_error:
            raise ArchiveInstallError(codec_error)
    tool, tool_error = detect_archive_tool(
        archive_path, library_folder=library_folder, password=password
    )
    if tool_error:
        raise ArchiveInstallError(tool_error)
    required_bytes = uncompressed_size(
        archive_path, library_folder=library_folder, password=password
    )
    min_free = required_bytes
    if fmt == "tar" and not required_bytes:
        try:
            min_free = os.path.getsize(archive_path)
        except OSError:
            min_free = None
    ensure_free_space(library_folder, min_free)
    _check_cancel(cancel)
    network = is_network_filesystem(library_folder)
    workers = zip_extract_workers(network) if network else 1
    os.makedirs(staging, exist_ok=True)
    limit_names = drive_limits_names(staging)
    with _ExtractMeter(staging, required_bytes, None if fmt == "tar" else bytes_cb):
        if fmt == "zip":
            try:
                _ = extract_zip(
                    archive_path,
                    staging,
                    workers=workers,
                    exec_bits=True,
                    cancel=cancel,
                    password=password,
                    limit_names=limit_names,
                )
                tool = None
            except ZipMethodUnsupportedError as exc:
                tool = find_7zip_tool(archive_path, library_folder=library_folder)
                if tool is None:
                    raise ArchiveInstallError(
                        msg("add.archive.reason_install_7_zip", reason=exc)
                    ) from exc
                _empty_dir(staging)
        if fmt != "zip" or tool is not None:

            def _extract(folder: str, stop: threading.Event | None) -> int:
                if fmt == "tar":
                    return extract_tar(
                        archive_path,
                        folder,
                        progress=bytes_cb,
                        cancel=stop,
                        limit_names=limit_names,
                    )
                assert tool is not None
                return extract_with_tool(
                    tool,
                    archive_path,
                    folder,
                    stop,
                    password=password,
                    limit_names=limit_names,
                    target_folder=library_folder,
                )

            if not network or not _extract_tool_via_local_scratch(
                _extract, archive_path, staging, workers, required_bytes, cancel
            ):
                _ = _extract(staging, cancel)
                with contextlib.suppress(OSError):
                    _ = apply_execute_bits(staging)
    _check_cancel(cancel)
    check_symlinks_inside_staging(staging)
    _remove_staging_junk(staging)


OLD_VERSION_CHOICES = frozenset({"remove", "try", "keep", "leave"})


def resolve_old_version_choice(
    old_version: str | None = None, remove_old: bool = True
) -> str:
    """Normalize the old-version choice; falls back to `remove_old` when omitted."""
    if old_version is not None and str(old_version).strip() != "":
        choice = str(old_version).strip().lower()
        if choice not in OLD_VERSION_CHOICES:
            raise ArchiveInstallError(
                msg("internal.archive_install.invalid_old_version_choice")
            )
        return choice
    return "remove" if remove_old else "leave"


def can_keep_old_version(
    target_id: int | None, old_root: str, new_destination: str
) -> bool:
    """True when an update can keep the previous folder as a kept version target.

    Only replacing the default target into a different folder (by real path) can
    keep the old version. In-place updates and ordinary additional targets cannot.
    """
    if target_id is not None:
        return False
    if not (old_root and old_root.strip()) or not (
        new_destination and new_destination.strip()
    ):
        return False
    return _real(new_destination) != _real(old_root)


def preview_update_mismatched_mods(
    game_id: int | None, target_id: int | None, new_version: object
) -> list[dict[str, str]]:
    """Enabled mods in the replaced folder whose Made for differs from `new_version`.

    Read-only: reads `.wlib-mods/state.json` without changing any files.
    """
    if game_id is None:
        return []
    from core.database import (
        F95_FULL_VERSION_COLUMN,
        get_game,
        is_part_target,
        is_version_launch_target,
        list_game_launch_targets,
    )
    from core.game_mods import mismatched_enabled_mods

    game = get_game(game_id)
    if game is None:
        return []
    default_exe = _absolute_game_path(game.get("exe_path"))
    if not default_exe:
        return []
    own_folder = False
    if target_id is not None:
        targets = list_game_launch_targets(game_id)
        chosen = next((t for t in targets if t["id"] == target_id), None)
        if chosen is None or (
            is_version_launch_target(chosen) and not is_part_target(chosen)
        ):
            return []
        old_exe = _absolute_game_path(chosen.get("exe_path"))
        own_folder = is_part_target(chosen)
    else:
        old_exe = default_exe
    if not old_exe:
        return []
    old_root = os.path.dirname(os.path.abspath(old_exe))
    default_root = os.path.dirname(os.path.abspath(default_exe))
    if not os.path.isdir(old_root) or not (
        own_folder or _real(old_root) == _real(default_root)
    ):
        return []
    return mismatched_enabled_mods(
        old_root, new_version, game.get(F95_FULL_VERSION_COLUMN)
    )


def find_replaced_install(
    game_id: int, target_id: int | None
) -> ReplacedInstall | None:
    """What `install_archive()` replaces, or None when nothing is installed.

    Raises ArchiveInstallError when an update cannot replace the target.
    """
    from core.added_files import ReplacedInstall
    from core.database import get_game, get_library_folders, get_setting, is_part_target

    game = get_game(game_id)
    if game is None:
        raise ArchiveInstallError(msg("add.archive.game_to_update_not_found"))
    default_exe = _absolute_game_path(game.get("exe_path"))
    target = _target_to_update(game_id, target_id) if target_id is not None else None
    exe = _absolute_game_path(target["exe_path"]) if target else default_exe
    exe_dir = os.path.dirname(exe) if exe else ""
    if not exe_dir or not os.path.isdir(exe_dir):
        return None
    root = replaced_install_root(
        target,
        exe,
        game,
        get_library_folders()[0],
        str(get_setting("library_folder_pattern") or DEFAULT_LIBRARY_FOLDER_PATTERN),
        [(str(game.get("developer") or ""), str(game.get("title") or ""))],
        str(game.get("engine") or ""),
        game_id,
    )
    is_part = target is not None and is_part_target(target)
    return ReplacedInstall(
        exe_dir,
        root,
        bool(_replaced_mods_folder(exe_dir, default_exe, is_part)),
        _absolute_game_path(game.get("save_path_override")),
        tuple(own_wine_prefixes(game)),
    )


def _replaced_mods_folder(old_root: str, default_exe: str, is_part: bool) -> str:
    """The replaced executable's folder when it has a Mods tab, or "".

    Only the default target and a part have one.
    """
    if not old_root or not default_exe or not os.path.isdir(old_root):
        return ""
    default_root = os.path.dirname(os.path.abspath(default_exe))
    return old_root if is_part or _real(default_root) == _real(old_root) else ""


def _delete_archive(
    archive_path: str, volumes: VolumeSet | None, kept_reason: str
) -> str:
    """Delete an installed archive. Returns `kept_reason`, with the error if any."""
    try:
        # Every part of a multi-part set goes, not only the first.
        for volume in volumes.parts if volumes is not None else (archive_path,):
            os.remove(volume)
    except OSError as exc:
        if kept_reason:
            return msg(
                "add.archive.reason_archive_not_deleted",
                reason=kept_reason,
                error=exc,
            )
        return msg("add.archive.could_not_delete_archive", reason=exc)
    return kept_reason


def _of_mode(adding_part: bool, of_part: str, of_version: str) -> str:
    """The text for the mode that adds files beside the installed ones."""
    return of_part if adding_part else of_version


def _undo_mod_carry(carry: UpdateCarry | None, root: str) -> str:
    """Turn the same mods on again in the previous install. Returns error or ""."""
    if carry is None or not root or not os.path.isdir(root):
        return ""
    try:
        from core.game_mods import undo_update

        undo_update(carry, root)
        return ""
    except Exception as exc:
        _log.error("Could not turn the mods on again in %s: %s", root, exc)
        return str(exc) or msg("add.archive.could_not_restore_mods")


def _save_added_rpgm_plugins(
    game: Mapping[str, object],
    old_root: str,
    default_exe: str,
    adding_version: bool,
) -> None:
    """Save the entries of added RPG Maker plugins from the folder in use now."""
    if not game:
        return
    plugin_folder = (
        os.path.dirname(os.path.abspath(default_exe))
        if adding_version and default_exe
        else old_root
    )
    if plugin_folder and os.path.isdir(plugin_folder):
        # A plain import would close an import cycle (rpgm_plugins -> game_tools
        # -> unity_tools -> archive_install).
        plugins_mod = importlib.import_module("core.rpgm_plugins")
        save_fn = cast(
            Callable[[Mapping[str, object], str], int],
            getattr(plugins_mod, "save_added_entries"),
        )
        _ = save_fn(game, plugin_folder)


def _remove_old_install(
    folder: str, library_folders: Sequence[str]
) -> tuple[bool, str]:
    """Delete the previous install. Returns (removed, why it was kept)."""
    trash = _trash_root_for(folder, library_folders)
    if _is_windows() and trash and os.path.isdir(folder):
        # Windows refuses the rename while a program has a file open in the
        # folder, often a game that wLib did not start. Deleting in place would
        # remove only the files it is not using, so the folder is kept instead.
        if defer_remove_tree(folder, trash):
            return True, ""
        return False, (msg("add.archive.could_not_moved_to_trash", folder=folder))
    # On a network share deleting thousands of files takes as long as
    # extracting them; move the old version aside (instant) and delete it in
    # the background.
    if is_network_filesystem(folder) and defer_remove_tree(folder, trash):
        return True, ""
    errors = remove_tree_collect(folder)
    if errors:
        return False, msg(
            "add.archive.could_not_fully_remove", folder=folder, reason=errors[0]
        )
    return True, ""


def _holds_target_beside_exe(
    old_install: str,
    old_root: str,
    default_exe: str,
    game_id: int | None,
    target_id: int | None,
) -> bool:
    """True when the previous-install root is ambiguous: it is a parent of the
    executable's folder and also holds another target of this game."""
    from core.database import list_game_launch_targets

    if not old_install or not old_root or _real(old_install) == _real(old_root):
        return False
    own_paths: list[str] = []
    if target_id is not None and default_exe:
        own_paths.append(default_exe)
    try:
        own_paths.extend(
            _absolute_game_path(t["exe_path"])
            for t in list_game_launch_targets(int(str(game_id)))
            if t["id"] != target_id
        )
    except (OSError, TypeError, ValueError):
        pass
    install_real = _real(old_install)
    exe_dir_real = _real(old_root)
    return any(
        path
        and _is_within(_real(path), install_real)
        and not _is_within(_real(path), exe_dir_real)
        for path in own_paths
    )


def install_archive(
    archive_path: str,
    *,
    library_folder: str,
    pattern: str,
    title: str,
    version: str = "",
    creator: str = "",
    engine: str = "",
    cover_image: str = "",
    tags: str | list[str] = "",
    site_tags: Sequence[str] = (),
    rating: str = "",
    lc_url: str = "",
    lc_dismissed: str = "",
    ownership: str = "",
    collections: Sequence[str] | None = None,
    screenshots: Sequence[str] = (),
    game_id: int | None = None,
    target_id: int | None = None,
    mode: str | None = None,
    version_name: str = "",
    expected_destination: str = "",
    part: str = "",
    part_current: bool = False,
    make_default: bool = False,
    installed_part: str = "",
    remove_old: bool = True,
    old_version: str | None = None,
    delete_archive: bool = False,
    progress_cb: Callable[[str], None] | None = None,
    bytes_cb: Callable[[int, int], None] | None = None,
    cancel: threading.Event | None = None,
    source_kind: str = "archive",
    exe_relpath: str = "",
    password: str = "",
    keep_added_files: bool = True,
) -> dict[str, object]:
    """Full install orchestration per design §7 (filesystem + DB).

    `source_kind="folder"` installs a folder downloaded by wLib's torrent
    downloads (refused anywhere else) instead of extracting an archive.
    A single game file (core/archive_formats.py) is copied and becomes the
    launch file. The path decides between these two, not `source_kind`.

    `bytes_cb(done, total)` reports extracted bytes about once a second
    (total 0 when the archive does not say). Setting `cancel` stops the
    install with InstallCancelled at any point before the new version moves
    into place; after that it has no effect.

    `collections` applies to a new game only (see `database.add_game`).

    `part` is the part (season, episode) that the files are. Mode `part` adds
    it as another part under that name; `make_default` starts it with Play and
    `installed_part` names a default target that has no name yet. An update
    names or marks the replaced target after it. `part_current` says that it is
    the thread's current part, whose version is the game's installed version.

    `exe_relpath` is the launch file inside the extracted archive that an
    update uses when the automatic pick found none (see NoLauncherChosenError).

    `keep_added_files` copies the files that the user added to the replaced
    folder into the new version, as a mod that is off (core/added_files.py).

    Returns {"game_id", "exe_path", "destination", "unmoved_targets",
    "kept_old_folder_reason", "removed_old", "old_folder", ...}.
    Raises ArchiveInstallError on failure; staging is always cleaned and the
    previous install is untouched until the new tree is in place.
    """
    import time

    from core.added_files import InstallFiles
    from core.game_mods import (
        ModError,
        changed_mod_files,
        copy_mods_folder,
        finish_update,
        has_mod_state,
        move_mods_folder,
        turn_off_for_update,
    )
    from core.database import (
        default_target_version,
        get_all_games,
        is_part_target,
        is_version_launch_target,
        list_game_launch_targets,
        update_game_launch_target,
    )

    if mode is None:
        mode = "new" if game_id is None else "update"
    if mode not in ("new", "update", "version", "part") or (mode == "new") != (
        game_id is None
    ):
        raise ArchiveInstallError(
            msg("internal.archive_install.invalid_install_mode_for_game")
        )
    part = part.strip()
    adding_part = mode == "part"
    # Both add files beside the installed ones and replace nothing.
    adding_version = mode in ("version", "part")
    if mode == "version" and not version_name.strip():
        raise ArchiveInstallError(msg("add.install.enter_a_version_name"))
    if adding_version and target_id is not None:
        raise ArchiveInstallError(
            _of_mode(
                adding_part,
                msg("add.archive.part_replaces_target"),
                msg("add.archive.version_replaces_target"),
            )
        )
    old_version_choice = (
        "leave"
        if adding_version
        else resolve_old_version_choice(old_version, remove_old)
    )
    removing_old = old_version_choice == "remove"

    def _progress(stage: str) -> None:
        if progress_cb is not None:
            try:
                progress_cb(stage)
            except Exception:
                pass

    folder_source = source_kind == "folder"
    chosen_relpath = _checked_exe_relpath(exe_relpath) if exe_relpath.strip() else ""
    archive_path = os.path.expanduser(str(archive_path or "").strip())
    volumes: VolumeSet | None = None
    if folder_source:
        # An earlier failed install can still hold this download in staging.
        from core.database import get_library_folders as _library_folders

        _ = recover_moved_download(
            archive_path, [library_folder, *_library_folders()[0]]
        )
        archive_path = _checked_torrent_folder(archive_path)
        fmt = "folder"
    else:
        archive_path, volumes, fmt = _checked_source_file(archive_path)
    file_source = fmt == "file"
    if not title.strip():
        raise ArchiveInstallError(msg("add.archive.title_required"))
    if not library_folder.strip():
        raise ArchiveInstallError(msg("common.message.choose_library_folder_first"))

    default_exe = ""
    old_exe = ""
    old_root = ""
    # The folder the previous version was installed into. It differs from
    # old_root (the executable's folder) when the archive wrapped the game in
    # a subfolder; saves and targets stay relative to old_root.
    old_install = ""
    old_override = ""
    old_game: dict[str, object] = {}
    chosen_target: LaunchTarget | None = None
    if game_id is not None:
        found_game = next(
            (g for g in get_all_games() if str(g.get("id")) == str(game_id)), None
        )
        if found_game is None:
            raise ArchiveInstallError(msg("add.archive.game_to_update_not_found"))
        old_game = found_game
        old_exe = _absolute_game_path(old_game.get("exe_path"))
        old_override = _absolute_game_path(old_game.get("save_path_override"))
        # Updates keep the stored engine unless the caller sent one.
        if not adding_version and not engine.strip():
            engine = str(old_game.get("engine") or "")
        default_exe = old_exe
        if adding_version and not default_exe:
            raise ArchiveInstallError(
                _of_mode(
                    adding_part,
                    msg("add.archive.no_game_for_part"),
                    msg("add.archive.no_game_for_version"),
                )
            )
        if adding_part:
            problem = part_names_problem(
                old_game, list_game_launch_targets(game_id), part, installed_part
            )
            if problem:
                raise ArchiveInstallError(problem)
        if part_current:
            from core.game_parts import part_is_outdated

            # An old finished download must not set the installed version back.
            part_current = not part_is_outdated(part, _latest_version(old_game))
        if target_id is not None:
            chosen_target = _target_to_update(game_id, target_id)
            old_exe = _absolute_game_path(chosen_target["exe_path"])
    elif target_id is not None:
        raise ArchiveInstallError(
            msg("internal.archive_install.game_required_when_choosing_launch_target")
        )

    from core.database import get_setting, get_library_folders

    library_folders, _default = get_library_folders()
    if library_folder not in library_folders:
        library_folders.append(library_folder)
    if old_exe and not adding_version:
        old_root = os.path.dirname(os.path.abspath(old_exe))
        old_install = replaced_install_root(
            chosen_target,
            old_exe,
            old_game,
            library_folders,
            pattern,
            [(creator, title)],
            engine,
            game_id,
        )
    root_ambiguous = _holds_target_beside_exe(
        old_install, old_root, default_exe, game_id, target_id
    )
    own_prefixes = InstallPrefixes(old_game)
    downloads_folder = ""
    try:
        downloads_folder = str(get_setting("downloads_folder") or "")
    except OSError:
        downloads_folder = ""

    def _resolve_destination(
        resolved_engine: str,
    ) -> tuple[str, str, dict[str, object]]:
        destination = pattern_destination(
            library_folder,
            pattern,
            creator,
            title,
            version,
            resolved_engine,
            game_id=game_id,
            mode=mode,
            name=version_name if mode == "version" else part or replaced_name,
            part=part,
            replacing=old_exe if old_root else "",
        )
        if adding_version and expected_destination not in ("", destination):
            raise ArchiveInstallError(msg("add.archive.destination_changed"))
        dest_real = _real(destination)
        if os.path.lexists(destination) and dest_real != old_real:
            raise ArchiveInstallError(
                msg("add.archive.destination_folder_already_exists", folder=destination)
            )
        if old_root and dest_real == old_real and os.path.lexists(destination):
            # An in-place update renames the whole folder aside, which would
            # break any other library game stored inside it.
            for other in other_game_paths(game_id):
                if other and _is_within(_real(other), dest_real):
                    raise ArchiveInstallError(
                        msg(
                            "add.archive.also_contains_another_library_game",
                            folder=destination,
                        )
                    )
            blocked = _part_in_folder(game_id, target_id, dest_real)
            if blocked:
                raise ArchiveInstallError(
                    msg(
                        "add.archive.also_contains_change_version_so_update",
                        folder=destination,
                        part=blocked,
                    )
                )
        guard: dict[str, object] = (
            can_remove_old_folder(
                old_install,
                destination,
                library_folders,
                downloads_folder,
                other_game_paths(game_id),
                old_exe,
                own_prefixes.paths,
            )
            if old_root
            else {"removable": False, "reason": ""}
        )
        return destination, dest_real, guard

    replaced_name = (
        chosen_target["label"]
        if chosen_target is not None
        else str(old_game.get("default_target_label") or "").strip()
    )
    old_real = _real(old_install) if old_install else ""
    destination, dest_real, guard = _resolve_destination(engine)

    _progress(msg("add.progress.preparing"))
    _ = cleanup_stale_staging(library_folder)
    # Resume background deletes only where this install could have left one,
    # so a fresh install never touches unrelated (possibly offline) shares.
    _ = sweep_trash(library_folder)
    if old_install:
        old_trash_root = _trash_root_for(old_install, library_folders)
        if old_trash_root and old_trash_root != _real(library_folder):
            _ = sweep_trash(old_trash_root)
    tool: str | None = None
    seeding = False
    if folder_source:
        required_bytes: int | None = _tree_bytes(archive_path)
        seeding = _torrent_seeding(archive_path)
    elif file_source:
        required_bytes = _file_bytes(archive_path)
    else:
        tool, tool_error = detect_archive_tool(
            archive_path, library_folder=library_folder, password=password
        )
        if tool_error:
            raise ArchiveInstallError(tool_error)
        required_bytes = uncompressed_size(
            archive_path, library_folder=library_folder, password=password
        )
    # A compressed tar does not record its unpacked size; it needs at least
    # its own size.
    min_free = required_bytes
    if fmt == "tar" and not required_bytes:
        try:
            min_free = os.path.getsize(archive_path)
        except OSError:
            min_free = None
    # A download that is not seeding and sits on the library's drive is only
    # renamed into place, which takes no room; _place_folder checks the room
    # itself if that rename fails and it copies after all.
    if not (
        folder_source and not seeding and _same_drive(archive_path, library_folder)
    ):
        ensure_free_space(library_folder, min_free)
    network = is_network_filesystem(library_folder)
    workers = NETWORK_IO_WORKERS if network else 1
    _check_cancel(cancel)
    staging = create_staging_dir(library_folder)
    staging_path = staging
    moved_from = ""
    # The wrapper folder that flattening removed, put back if a moved
    # download is restored.
    wrapper_name = ""
    # Set when saves are carried into a moved download, to undo them.
    save_undo: _SaveCarryUndo | None = None
    # The game's mods, turned off in the previous install (core/game_mods.py).
    mod_carry: UpdateCarry | None = None
    # A part has its own mods; another target's mods are the default's.
    replacing_part = chosen_target is not None and is_part_target(chosen_target)
    # Where old_root is inside old_install, to find the mods in an in-place
    # update's .wlib-old-* backup.
    mods_rel = ""
    # The new version's file list, and the files the user added to the old one.
    install_files = InstallFiles(lambda: _check_cancel(cancel), keep_added_files)
    try:
        if not folder_source:
            _progress(
                msg("add.progress.copying")
                if file_source
                else msg("add.progress.extracting")
            )
        limit_names = False if folder_source else drive_limits_names(staging)
        # tar reports progress itself, as the part of the archive read so far,
        # and so does the copy of a single file.
        with _ExtractMeter(
            staging, required_bytes, None if fmt in ("tar", "file") else bytes_cb
        ):
            if file_source:
                chosen_relpath = _place_file(
                    archive_path,
                    staging,
                    limit_names=limit_names,
                    cancel=cancel,
                    bytes_cb=bytes_cb,
                )
            elif folder_source:
                moved_from = _place_folder(
                    archive_path,
                    staging,
                    seeding=seeding,
                    workers=workers,
                    cancel=cancel,
                    progress=_progress,
                    required_bytes=required_bytes,
                )
                _progress(msg("add.progress.fixing_permissions"))
                try:
                    _ = apply_execute_bits(staging)
                except OSError:
                    pass
            elif fmt == "zip":
                try:
                    # Execute bits are decided while writing; no second pass needed.
                    _ = extract_zip(
                        archive_path,
                        staging,
                        workers=zip_extract_workers(network),
                        exec_bits=True,
                        cancel=cancel,
                        password=password,
                        limit_names=limit_names,
                    )
                except ZipMethodUnsupportedError as exc:
                    # Deflate64 (Windows Explorer's choice for large files), AES
                    # encryption, and other methods zipfile lacks: 7-Zip reads them.
                    fallback = find_7zip_tool(
                        archive_path, library_folder=library_folder
                    )
                    if fallback is None:
                        raise ArchiveInstallError(
                            msg("add.archive.reason_install_7_zip", reason=exc)
                        ) from exc
                    _empty_dir(staging)
                    if not network or not _extract_tool_via_local_scratch(
                        lambda folder, stop: extract_with_tool(
                            fallback,
                            archive_path,
                            folder,
                            stop,
                            password=password,
                            limit_names=limit_names,
                            target_folder=library_folder,
                        ),
                        archive_path,
                        staging,
                        workers,
                        required_bytes,
                        cancel,
                    ):
                        _ = extract_with_tool(
                            fallback,
                            archive_path,
                            staging,
                            cancel,
                            password=password,
                            limit_names=limit_names,
                            target_folder=library_folder,
                        )
                        _progress(msg("add.progress.fixing_permissions"))
                        with contextlib.suppress(OSError):
                            _ = apply_execute_bits(staging)
            elif (
                fmt == "tar"
                and network
                and _extract_tool_via_local_scratch(
                    lambda folder, stop: extract_tar(
                        archive_path,
                        folder,
                        progress=bytes_cb,
                        cancel=stop,
                        limit_names=limit_names,
                    ),
                    archive_path,
                    staging,
                    workers,
                    required_bytes,
                    cancel,
                )
            ):
                # tarfile writes one file at a time, like 7-Zip and unrar below.
                pass
            elif fmt == "tar":
                _ = extract_tar(
                    archive_path,
                    staging,
                    progress=bytes_cb,
                    cancel=cancel,
                    limit_names=limit_names,
                )
                _progress(msg("add.progress.fixing_permissions"))
                try:
                    _ = apply_execute_bits(staging)
                except OSError:
                    pass
            elif network and _extract_tool_via_local_scratch(
                lambda folder, stop: extract_with_tool(
                    cast(str, tool),
                    archive_path,
                    folder,
                    stop,
                    password=password,
                    limit_names=limit_names,
                    target_folder=library_folder,
                ),
                archive_path,
                staging,
                workers,
                required_bytes,
                cancel,
            ):
                # 7-Zip/unrar write one file at a time. On a network share every
                # file waits for the server, so they extract on local disk, modes
                # are fixed there, and the finished tree is copied over in parallel.
                pass
            else:
                assert tool is not None
                _ = extract_with_tool(
                    tool,
                    archive_path,
                    staging,
                    cancel,
                    password=password,
                    limit_names=limit_names,
                    target_folder=library_folder,
                )
                _progress(msg("add.progress.fixing_permissions"))
                try:
                    _ = apply_execute_bits(staging)
                except OSError:
                    pass
        _check_cancel(cancel)
        _remove_staging_junk(staging)
        single_wrapper = _single_wrapper_name(staging)
        if moved_from and single_wrapper:
            write_moved_record(staging, moved_from, single_wrapper, flattened=False)
        if flatten_single_wrapper(staging):
            wrapper_name = single_wrapper
            if moved_from and wrapper_name:
                write_moved_record(staging, moved_from, wrapper_name, flattened=True)
        # Flattening moves a wrapper's entries up one level, which changes
        # what relative symlinks resolve to (staging/Game/link -> ../x means
        # something different at staging/link). Re-check after the move.
        check_symlinks_inside_staging(staging)
        # Before saves and mods are carried in: those did not come with the game.
        install_files.scan_new_version(staging)

        # The archive root is not always the game folder: an archive can keep
        # the game one level down (e.g. readme.txt + Game/). Saves must land in
        # the folder the new executable will run from, so pick that first.
        staging_install_dir = staging
        picked_exe = ""
        if chosen_relpath:
            chosen_path = os.path.join(staging, *chosen_relpath.split("/"))
            if (
                _relative_inside(chosen_path, staging) is None
                or os.path.islink(chosen_path)
                or not os.path.isfile(chosen_path)
            ):
                raise ArchiveInstallError(
                    msg("add.archive.copied_file_gone")
                    if file_source
                    else msg("add.archive.chosen_launch_file_not_in_archive")
                )
            picked_exe = chosen_path
        elif (
            adding_version or old_root or ("{engine}" in pattern and not engine.strip())
        ):
            picked_exe = _pick_exe(staging, old_exe, old_install, title)
        if (adding_version or old_root) and not picked_exe:
            # An update never changes the library or the old folder without a
            # launch file: list what the archive holds so the user can choose.
            candidates = list_launch_candidates(staging)
            if candidates:
                raise NoLauncherChosenError(candidates)
            raise ArchiveInstallError(
                msg("add.archive.no_launchable_file_found_in_archive")
            )
        if picked_exe:
            picked_dir = os.path.dirname(picked_exe)
            if picked_dir and _relative_inside(picked_dir, staging) is not None:
                staging_install_dir = picked_dir
        if root_ambiguous and picked_exe:
            rel_to_root = _relative_inside(old_exe, old_install) or ""
            rel_to_exedir = os.path.basename(old_exe)
            picked_rel_now = _relative_inside(picked_exe, staging) or ""
            # A wrapper folder that flattening removed still counts as the
            # archive's own layout (`Bin/Game.exe` is a root-level `Bin`).
            archive_rels = {
                picked_rel_now.replace(os.sep, "/"),
                f"{wrapper_name}/{picked_rel_now}".replace(os.sep, "/")
                if wrapper_name
                else "",
            }
            rel_to_root_posix = rel_to_root.replace(os.sep, "/")
            if (
                rel_to_root_posix not in archive_rels
                and picked_rel_now == rel_to_exedir
            ):
                # The new version has the executable where the target's own
                # folder had it, so only that folder is the previous install.
                old_install = old_root
                old_real = _real(old_install)
                destination, dest_real, guard = _resolve_destination(engine)

        # Version installs use the fields as previewed, even when left blank.
        if not adding_version and "{engine}" in pattern and not engine.strip():
            from core.game_scan import detect_engine

            engine = detect_engine(staging, picked_exe)
            if not engine and picked_exe:
                engine = detect_engine(os.path.dirname(picked_exe), picked_exe)
            destination, dest_real, guard = _resolve_destination(engine)

        _save_added_rpgm_plugins(old_game, old_root, default_exe, adding_version)

        mods_folder = _replaced_mods_folder(old_root, default_exe, replacing_part)
        if mods_folder and game_id is not None and has_mod_state(mods_folder):
            # The update replaces the mods' folder: turn them off first, so
            # save carry-over and the file comparison read the game's own files.
            _check_cancel(cancel)
            _progress(msg("add.progress.turning_mods_off"))
            try:
                mod_carry = turn_off_for_update(old_root, int(game_id))
                mods_rel = _relative_inside(old_root, old_install or old_root) or ""
                if mod_carry is not None:
                    mod_carry.changed = changed_mod_files(
                        mod_carry,
                        staging_install_dir,
                        check=lambda: _check_cancel(cancel),
                    )
            except ModError as exc:
                raise ArchiveInstallError(
                    msg("add.archive.mods_not_off", reason=exc)
                ) from exc

        install_files.find_added(
            mods_folder,
            old_install,
            library_folders,
            old_override,
            _progress,
            prefixes=own_prefixes.paths,
        )

        override_rel: str | None = None
        # Whether override_rel is relative to the install folder (the archive
        # root) rather than the executable's folder.
        override_from_install = False
        if old_root and os.path.isdir(old_root):
            _check_cancel(cancel)
            _progress(msg("add.progress.carrying_saves"))
            # Save folders linked to a target that cleanup would delete but
            # that cannot be copied keep the old folder on disk.
            skipped_saves: list[str] = []
            save_copy: Callable[[str, str], object] = shutil.copy2
            if moved_from:
                undo_root = staging
                save_undo = _SaveCarryUndo(
                    staging,
                    journal=lambda undo: _record_save_undo(undo_root, undo),
                )
                save_copy = save_undo.copy
            _ = copy_infolder_saves(
                old_root,
                staging_install_dir,
                removed_root=old_install or old_root,
                skipped=skipped_saves,
                copy_function=save_copy,
            )
            # The executable can sit below the install folder (Game/bin/x.exe);
            # saves kept beside that subfolder are deleted with the old
            # install, so carry them relative to the install folder too.
            wraps_exe = bool(
                old_install
                and _real(old_install) != _real(old_root)
                and os.path.isdir(old_install)
            )
            if wraps_exe:
                _ = copy_infolder_saves(
                    old_install, staging, skipped=skipped_saves, copy_function=save_copy
                )
            old_override = own_prefixes.saves_to_carry(old_override, old_install)
            override_rel = override_relpath(old_override, old_root)
            if override_rel is None and wraps_exe:
                override_rel = override_relpath(old_override, old_install)
                override_from_install = override_rel is not None
            if override_rel is not None:
                override_into = (
                    staging if override_from_install else staging_install_dir
                )
                if save_undo is not None and override_rel != ".":
                    try:
                        save_undo.before_tree(
                            old_override, os.path.join(override_into, override_rel)
                        )
                    except OSError as exc:
                        raise ArchiveInstallError(
                            msg(
                                "add.archive.could_not_carry_saves_into_new", reason=exc
                            )
                        ) from exc
                _ = copy_override_saves(old_override, override_rel, override_into)
            if override_rel == ".":
                # The saves folder is the game folder itself. Its save files
                # cannot be told apart from game files, so only the known
                # patterns were carried; keep the old folder for the rest.
                guard = {
                    "removable": False,
                    "reason": msg("add.archive.saves_folder_game_folder_itself"),
                }
            elif skipped_saves:
                guard = {
                    "removable": False,
                    "reason": msg(
                        "add.archive.save_folder_link_could_not_copied",
                        name=skipped_saves[0],
                    ),
                }
            check_symlinks_inside_staging(staging)

        picked_rel = (
            _relative_inside(picked_exe, staging) if picked_exe else None
        ) or ""
        # Last point to cancel: from here on the library changes.
        _check_cancel(cancel)
        _progress(msg("add.progress.moving_into_place"))
        # A cancel that came in before the stage above was published was
        # accepted, so check again: no later cancel is accepted.
        _check_cancel(cancel)
        old_backup = ""
        if adding_version and os.path.lexists(destination):
            raise ArchiveInstallError(msg("add.archive.destination_now_in_use"))
        try:
            os.makedirs(os.path.dirname(destination) or destination, exist_ok=True)
        except OSError:
            pass
        if old_root and dest_real == old_real and os.path.lexists(destination):
            # Pattern without {version}: swap via .wlib-old-<ts>. When the old
            # folder was deleted or moved away there is nothing to swap, and
            # the new version simply moves into the empty destination below.
            own_prefixes.note_places(destination)
            old_backup = f"{destination}.wlib-old-{int(time.time())}"
            try:
                os.rename(destination, old_backup)
            except OSError as exc:
                if getattr(exc, "winerror", None) in (5, 32):
                    # Windows cannot rename a folder while a program has a
                    # file in it open or runs from it.
                    raise ArchiveInstallError(
                        msg("add.archive.in_use", folder=destination)
                    ) from exc
                raise ArchiveInstallError(
                    msg("add.archive.could_not_replace_current_folder", reason=exc)
                ) from exc
            old_root_for_targets = old_backup
            try:
                os.rename(staging, destination)
            except OSError as exc:
                try:
                    os.rename(old_backup, destination)
                except OSError:
                    pass
                raise ArchiveInstallError(
                    msg("add.archive.could_not_move_new_version_into", reason=exc)
                ) from exc
            staging = ""  # moved
        else:
            try:
                os.rename(staging, destination)
            except OSError as exc:
                raise ArchiveInstallError(
                    msg("add.archive.could_not_move_new_version_into", reason=exc)
                ) from exc
            staging = ""
            old_root_for_targets = old_root
            old_backup = ""
        if moved_from:
            # The download now is the installed game folder.
            remove_moved_record(staging_path)
            if save_undo is not None:
                save_undo.discard(destination)
    except Exception as exc:
        if staging:
            if moved_from and os.path.isdir(staging):
                # Saves carried into the download are taken out again first.
                # A download whose saves could not all come out stays in
                # staging; the record's journal lets the next cleanup retry.
                rolled_back = save_undo is None or save_undo.rollback()
                # A moved download must survive a failed install, in its own
                # layout: a retry's chosen launch file and the torrent's file
                # list are both relative to it. When it cannot go back now,
                # the record keeps it for the next install's cleanup.
                if rolled_back and restore_moved_staging(
                    staging,
                    {"source": moved_from, "wrapper": wrapper_name, "flattened": True},
                ):
                    remove_moved_record(staging)
            else:
                cleanup_staging_dir(staging)
                remove_moved_record(staging)
        _ = _undo_mod_carry(mod_carry, old_root)
        long_path = _windows_long_path_error(exc)
        if long_path:
            raise ArchiveInstallError(long_path) from exc
        raise

    # Destination is in place from here on; failures below keep the update.
    install_files.save_list(destination)
    kept_reason = ""
    kept_mods_restore_error = ""
    kept_version_target: LaunchTarget | None = None
    keeping_old = (
        old_version_choice in {"keep", "try"}
        and game_id is not None
        and bool(old_exe)
        and can_keep_old_version(target_id, old_install, destination)
    )
    # games.version can be the version of another part.
    old_version_text = (
        chosen_target["version"]
        if chosen_target is not None and replacing_part
        else default_target_version(old_game)
    )
    mods_moved = 0
    mods_turned_off = 0
    mods_handled = mod_carry is None

    def _carry_mods() -> str:
        """Move or copy the mods into the new version. Returns why the old folder stays, or ""."""
        nonlocal mods_moved, mods_turned_off, mods_handled, kept_mods_restore_error
        if mod_carry is None or mods_handled:
            return ""
        mods_handled = True
        from core.database import get_game, get_game_launch_target

        old_mods_root = (
            os.path.join(old_backup, mods_rel) if old_backup else old_root
        ).rstrip(os.sep)
        try:
            if replacing_part and target_id is not None:
                row: Mapping[str, object] = get_game_launch_target(target_id) or {}
            else:
                row = get_game(int(str(game_id))) or {}
            new_default = _absolute_game_path(row.get("exe_path"))
            new_mods_root = (
                os.path.dirname(os.path.abspath(new_default)) if new_default else ""
            )
        except Exception as exc:
            # Nothing moved yet: the mods go back on where they are.
            _log.error("Could not find the new version's folder for the mods: %s", exc)
            restore_err = _undo_mod_carry(mod_carry, old_mods_root)
            if keeping_old and restore_err:
                kept_mods_restore_error = msg(
                    "add.archive.could_not_turn_mods_back", reason=restore_err
                )
            return msg("add.archive.mods_not_moved", reason=exc)
        if not new_mods_root or _real(new_mods_root) == _real(old_mods_root):
            # The game still runs from the previous folder.
            restore_err = _undo_mod_carry(mod_carry, old_mods_root)
            if keeping_old and restore_err:
                kept_mods_restore_error = msg(
                    "add.archive.could_not_turn_mods_back", reason=restore_err
                )
            return ""
        _progress(msg("add.progress.moving_mods"))
        if keeping_old:
            try:
                copy_mods_folder(old_mods_root, new_mods_root)
            except ModError as exc:
                restore_err = _undo_mod_carry(mod_carry, old_mods_root)
                if restore_err:
                    kept_mods_restore_error = msg(
                        "add.archive.could_not_turn_mods_back", reason=restore_err
                    )
                return msg("add.archive.mods_not_copied", reason=exc)
            try:
                _ = finish_update(
                    new_mods_root,
                    mod_carry,
                    from_version=old_version_text,
                    to_version=version.strip(),
                )
            except (ModError, OSError) as exc:
                _log.error("Could not save the mod list after the update: %s", exc)
            mods_moved = mod_carry.mod_count
            mods_turned_off = len(mod_carry.enabled)
            restore_err = _undo_mod_carry(mod_carry, old_mods_root)
            if restore_err:
                kept_mods_restore_error = msg(
                    "add.archive.could_not_turn_mods_back", reason=restore_err
                )
            return ""
        try:
            move_mods_folder(old_mods_root, new_mods_root)
        except ModError as exc:
            _ = _undo_mod_carry(mod_carry, old_mods_root)
            return msg("add.archive.mods_not_moved", reason=exc)
        try:
            _ = finish_update(
                new_mods_root,
                mod_carry,
                from_version=old_version_text,
                to_version=version.strip(),
            )
        except (ModError, OSError) as exc:
            _log.error("Could not save the mod list after the update: %s", exc)
        mods_moved = mod_carry.mod_count
        mods_turned_off = len(mod_carry.enabled)
        return ""

    unmoved: list[dict[str, object]] = []
    library_updated = False
    try:
        _progress(msg("add.progress.updating_library"))
        from core.game_scan import detect_engine as _detect_engine

        # Reuse the executable picked in staging: carried saves can add
        # folders beside a wrapper folder, which would stop the scan from
        # descending into it.
        exe_path = ""
        if picked_rel:
            candidate = os.path.join(destination, picked_rel)
            if os.path.isfile(candidate):
                exe_path = candidate
        if not exe_path:
            exe_path = _pick_exe(destination, old_exe, old_install, title)
        # A new game is still added with the details the user entered; the
        # dialog then asks for the executable inside the extracted folder.
        # The same goes for any game without a configured executable.
        # An update keeps raising: its row must keep pointing at a working exe.
        needs_executable = not exe_path and (
            game_id is None or (not default_exe and target_id is None)
        )
        if not exe_path and not needs_executable:
            raise ArchiveInstallError(msg("add.archive.no_launchable_file_found"))
        # Where the game actually runs from. For archives that keep the game
        # below the archive root this is not `destination`, and saves, the
        # saves override and launch targets are relative to it.
        new_install_dir = (os.path.dirname(exe_path) if exe_path else "") or destination
        detected_engine = ""
        try:
            detected_engine = _detect_engine(
                os.path.dirname(exe_path) if exe_path else destination, exe_path
            )
        except OSError:
            detected_engine = ""

        from core import database as _db

        installed_target: LaunchTarget | None = None
        last_installed_at = _db.local_now_iso()
        if game_id is None:
            new_id = _db.add_game(
                title.strip(),
                exe_path,
                version=version.strip(),
                developer=creator.strip(),
                engine=engine.strip() or detected_engine,
                cover_image=cover_image,
                tags=tags,
                site_tags=site_tags,
                rating=rating,
                lc_url=lc_url,
                lc_dismissed=lc_dismissed,
                ownership=ownership,
                collections=collections,
                screenshots=screenshots,
                last_installed_at=last_installed_at,
            )
            game_id = int(str(new_id)) if new_id is not None else None
            library_updated = game_id is not None
            if game_id is not None:
                _ = _db.record_version_event(
                    game_id, version.strip(), "installed", at=last_installed_at
                )
        elif adding_part:
            installed_target = _add_part_row(
                old_game,
                part,
                version,
                exe_path,
                destination,
                make_default=make_default,
                is_release=part_current or is_latest_version(old_game, version),
                installed_part=installed_part,
                default_root=_old_install_root(
                    default_exe,
                    old_game,
                    library_folders,
                    pattern,
                    [(creator, title)],
                    str(old_game.get("engine") or engine),
                    game_id,
                ),
                last_installed_at=last_installed_at,
            )
            library_updated = True
            _ = _db.record_version_event(
                int(game_id), version.strip() or part, "added", at=last_installed_at
            )
        elif adding_version:
            installed_target = _db.add_game_launch_target(
                game_id,
                version_name.strip(),
                exe_path,
                version=version.strip(),
                install_root=destination,
                version_kind="installed",
            )
            library_updated = True
            _ = _db.record_version_event(
                int(game_id), version.strip(), "added", at=last_installed_at
            )
        else:
            fields: dict[str, object] = {"last_installed_at": last_installed_at}
            writes = _update_writes(
                old_game,
                chosen_target,
                part,
                version,
                exe_path,
                destination,
                part_current=part_current,
                installed=bool(default_exe),
            )
            fields.update(writes.fields)
            if engine.strip():
                fields["engine"] = engine.strip()
            elif (
                detected_engine
                and not str(
                    (_db.get_game(int(game_id)) or {}).get("engine") or ""
                ).strip()
            ):
                # Only fill engine when the row has none (don't clobber manual edits).
                fields["engine"] = detected_engine
            if override_rel is not None:
                new_override = os.path.normpath(
                    os.path.join(
                        destination if override_from_install else new_install_dir,
                        override_rel,
                    )
                )
                if new_override != os.path.normpath(old_override):
                    fields["save_path_override"] = new_override
            kept_target_spec: dict[str, object] | None = None
            if keeping_old:
                kept_target_spec = {
                    "label": _db.format_version_target_label(old_version_text),
                    "exe_path": old_exe,
                    "version": old_version_text,
                    "install_root": old_install,
                    "version_kind": "kept",
                    "trial_root": destination if old_version_choice == "try" else "",
                    "trial_seconds": 0,
                }
            update_trial_action: dict[str, object] | None = None
            if target_id is None:
                if keeping_old:
                    update_trial_action = {"mode": "clear"}
                else:
                    update_trial_action = {
                        "mode": "follow",
                        "trial_root": destination,
                    }
            kept_targets_created: list[LaunchTarget] = []
            _ = _db.update_game(
                int(game_id),
                fields,
                respect_locks=True,
                kept_version_target=kept_target_spec,
                kept_target_out=kept_targets_created,
                update_trial_action=update_trial_action,
                default_part=writes.default_part,
                target_update=writes.target_update,
            )
            if kept_targets_created:
                kept_version_target = kept_targets_created[0]
            library_updated = True
            if keeping_old and kept_version_target is not None:
                _ = _db.record_version_event(
                    int(game_id),
                    str(kept_version_target.get("version") or ""),
                    "kept",
                    at=last_installed_at,
                )
            _ = _db.record_version_event(
                int(game_id),
                version.strip() or part,
                "installed",
                at=last_installed_at,
            )
            if old_root_for_targets and os.path.isdir(destination):
                try:
                    targets = list_game_launch_targets(int(game_id))
                except OSError:
                    targets = []
                target_dicts: list[dict[str, object]] = [
                    {"label": t["label"], "exe_path": t["exe_path"], "id": t["id"]}
                    for t in targets
                    if t["id"] != target_id and not is_version_launch_target(t)
                ]
                version_targets_other: list[dict[str, object]] = [
                    {"label": t["label"], "exe_path": t["exe_path"], "id": t["id"]}
                    for t in targets
                    if t["id"] != target_id
                    and is_version_launch_target(t)
                    and (
                        kept_version_target is None
                        or t["id"] != kept_version_target["id"]
                    )
                ]
                if target_id is not None and default_exe:
                    target_dicts.append(
                        {
                            "id": None,
                            "label": str(
                                old_game.get("default_target_label") or ""
                            ).strip()
                            or msg("common.version.default_unnamed"),
                            "exe_path": default_exe,
                        }
                    )
                updated_targets, unmoved = _relocate_targets_of_install(
                    (old_root, new_install_dir),
                    (old_install, destination),
                    target_dicts,
                )
                if old_backup:
                    updated_targets, unmoved = _point_missing_at_backup(
                        updated_targets, unmoved, destination, old_backup
                    )
                for before, after in zip(target_dicts, updated_targets, strict=True):
                    if before["exe_path"] != after["exe_path"]:
                        try:
                            if before["id"] is None:
                                _repoint_default(int(game_id), str(after["exe_path"]))
                            else:
                                _ = update_game_launch_target(
                                    int(str(before["id"])),
                                    {"exe_path": str(after["exe_path"])},
                                )
                        except (OSError, ValueError):
                            unmoved.append(dict(before))
                # Only unresolved targets block cleanup. In-place updates retain
                # their old backup when a target was absent from the new tree,
                # including targets outside the executable's folder that
                # relocation leaves as they were.
                remaining = (
                    [
                        t
                        for t in updated_targets
                        if not os.path.isfile(str(t.get("exe_path") or ""))
                    ]
                    if old_backup
                    else updated_targets + unmoved + version_targets_other
                )

                def _target_inside(t: dict[str, object], root: str) -> bool:
                    exe = str(t.get("exe_path") or "")
                    return bool(exe) and _is_within(_real(exe), _real(root))

                inside = next(
                    (t for t in remaining if _target_inside(t, old_install)), None
                )
                if inside is None and old_backup:
                    # A target repointed into the kept backup keeps it on disk.
                    inside = next(
                        (t for t in updated_targets if _target_inside(t, old_backup)),
                        None,
                    )
                if inside is not None:
                    guard = {
                        "removable": False,
                        "reason": msg(
                            "add.archive.folder_still_contains_games_target",
                            name=inside["label"],
                        ),
                    }

        stay_reasons = [
            own_prefixes.move_back(old_backup, destination, game_id),
            "" if adding_version else _carry_mods(),
        ]
        stay_reason = msg_join(filter(None, stay_reasons))
        if stay_reason:
            guard = {"removable": False, "reason": stay_reason}
            if not removing_old:
                kept_reason = stay_reason
        install_files.keep_added(
            old_backup or old_install,
            game_id,
            target_id if replacing_part else None,
            from_version=old_version_text,
            to_version=version.strip(),
            progress=_progress,
        )
        guard = install_files.guard_old_folder(guard, old_backup or old_install)

        _progress(msg("add.progress.cleaning_up"))
        removed_old = False
        pruned_versions: list[dict[str, object]] = []
        prune_notes: list[str] = []
        if keeping_old and game_id is not None and kept_version_target is not None:
            game_files_mod = importlib.import_module("core.game_files")
            ctx_cls = cast(
                Callable[..., object], getattr(game_files_mod, "FilesContext")
            )
            files_ctx: object = ctx_cls(
                library_folders=list(library_folders),
                downloads_folder=downloads_folder,
                pattern=pattern,
            )
            prune_fn = cast(
                Callable[
                    ...,
                    tuple[list[dict[str, object]], list[str]],
                ],
                getattr(game_files_mod, "prune_kept_versions"),
            )
            pruned_versions, prune_notes = prune_fn(
                int(game_id),
                _db.get_previous_versions_keep(),
                exclude_target_id=kept_version_target["id"],
                ctx=files_ctx,
            )
        if game_id is not None and old_root and removing_old:
            if guard.get("removable"):
                cleanup_root = old_backup or old_install
                if _real(cleanup_root) != dest_real:
                    removed_old, kept_reason = _remove_old_install(
                        cleanup_root, library_folders
                    )
                else:
                    kept_reason = msg("add.archive.old_and_new_folders_same")
            else:
                kept_reason = str(guard.get("reason") or "")
        elif old_backup:
            # Same-folder update with remove unticked: the old contents were
            # already replaced, so report where the renamed backup was kept.
            kept_reason = msg("add.archive.previous_contents_kept", folder=old_backup)
            if stay_reason:
                kept_reason = msg_join((stay_reason, kept_reason))

        # Archive deletion is always last and only on success.
        # A torrent's files go with the torrent (see TorrentSupervisor), never here.
        if delete_archive and not folder_source and not in_torrent_area(archive_path):
            kept_reason = _delete_archive(archive_path, volumes, kept_reason)

        return {
            "success": True,
            "game_id": game_id,
            "exe_path": exe_path,
            "destination": destination,
            "unmoved_targets": unmoved,
            "kept_old_folder_reason": kept_reason,
            "installed_target": installed_target,
            "kept_version_target": kept_version_target,
            "kept_mods_restore_error": kept_mods_restore_error,
            "pruned_versions": pruned_versions,
            "prune_notes": prune_notes,
            "removed_old": removed_old,
            "old_folder": old_install,
            "needs_executable": needs_executable,
            "mods_moved": mods_moved,
            "mods_turned_off": mods_turned_off,
            "added_files_kept": install_files.kept,
            "added_files_mod": install_files.mod_name,
            "added_files_error": install_files.error,
        }
    except Exception as exc:
        # Step 5 failure after the move: the previous install was renamed aside
        # for an in-place update and the library still points into it. Restore
        # it so the game stays usable, and keep the extracted tree beside it
        # for the manual-executable flow the message offers.
        if old_backup and not library_updated:
            kept_new = f"{destination}.wlib-new-{time.time_ns()}"
            try:
                os.rename(destination, kept_new)
                os.rename(old_backup, destination)
            except OSError:
                # Put the new tree back so the state matches the original error.
                try:
                    if not os.path.lexists(destination):
                        os.rename(kept_new, destination)
                except OSError:
                    pass
                raise
            _ = _undo_mod_carry(mod_carry, old_root)
            raise ArchiveInstallError(
                msg(
                    "add.archive.previous_restored",
                    reason=str(exc) or msg("add.archive.update_failed"),
                    folder=kept_new,
                )
            ) from exc
        if not library_updated:
            # The previous folder was left as it was, and so was the library.
            _ = _undo_mod_carry(mod_carry, old_root)
        else:
            # The library points at the new version: the prefix and the mods go
            # with it.
            _ = own_prefixes.move_back(old_backup, destination, game_id)
            with contextlib.suppress(Exception):
                _ = _carry_mods()
        # Step 6 failures are reported in the result, not raised; nothing else
        # after the library update is allowed to abandon the new version.
        raise


def _squash_key(value: str) -> str:
    # Keep letters and digits from every script. Dropping non-ASCII characters
    # made every non-Latin title compare equal to every other one.
    return "".join(ch for ch in (value or "").lower() if ch.isalnum())


def _dismissal_key(path: str, size: int, mtime: float) -> str:
    return f"{path}|{size}|{mtime}"


def _load_dismissals() -> list[str]:
    import json

    from core.database import get_setting

    try:
        raw = get_setting("dismissed_download_archives") or "[]"
    except OSError:
        return []
    try:
        raw_items: object = cast(object, json.loads(raw))
    except (ValueError, TypeError):
        return []
    if not isinstance(raw_items, list):
        return []
    items = cast(list[object], raw_items)
    return [str(item) for item in items if isinstance(item, (str, int, float))]


def dismiss_download_offer(key: str) -> None:
    """Persist a dismissal key, capped at the 200 most recent."""
    import json

    from core.database import update_setting

    key = (key or "").strip()
    if not key:
        return
    items = [k for k in _load_dismissals() if k != key]
    items.insert(0, key)
    try:
        update_setting("dismissed_download_archives", json.dumps(items[:200]))
    except OSError:
        pass


def _volume_set_finished(volumes: VolumeSet, in_progress: set[str], now: float) -> bool:
    """True when no part of the set is still arriving.

    A set looks complete while its last part is still downloading under a
    browser's temporary name, so a part being written (temporary file of the
    next number, or a part changed in the last 15 seconds) holds the offer.
    Sets whose parts all have the first part's size probably continue, so they
    wait too; only the last part of a split archive is shorter.
    """
    sizes: list[int] = []
    for part in volumes.parts:
        try:
            info = os.stat(part)
        except OSError:
            return False
        if now - info.st_mtime < 15:
            return False
        sizes.append(info.st_size)
    lowered = [os.path.basename(part).lower() for part in volumes.parts]
    for candidate in in_progress:
        if any(_same_set(candidate, name) for name in lowered):
            return False
    return volumes.kind == "zip_span" or len(set(sizes)) > 1


def _same_set(candidate: str, part_name: str) -> bool:
    """Whether a file name is another part of the set `part_name` is in."""
    for pattern in (_RAR_PART_RE, _SPLIT_RE, _RAR_OLD_RE, _ZIP_SPAN_RE):
        left, right = pattern.match(candidate), pattern.match(part_name)
        if left and right:
            return left.group("base") == right.group("base")
    return False


def _more_parts_expected(name: str, in_progress: set[str]) -> bool:
    """Whether a lowercase archive name without other parts is only a first part.

    `.part1.rar` and `.7z.001` say so. A `.rar` or `.zip` does not, but its
    `.r00` or `.z01` still downloads when it is one.
    """
    if _SPLIT_RE.match(name) or _RAR_PART_RE.match(name):
        return True
    base, suffix = os.path.splitext(name)
    pattern = {".rar": _RAR_OLD_RE, ".zip": _ZIP_SPAN_RE}.get(suffix)
    if pattern is None:
        return False
    loading = (pattern.match(candidate) for candidate in in_progress)
    return any(match and match.group("base") == base for match in loading)


@dataclass(frozen=True)
class DownloadArchive:
    name: str
    path: str
    size: int
    mtime: float
    incomplete_parts: bool = False

    @property
    def key(self) -> str:
        return _dismissal_key(self.path, self.size, self.mtime)


@dataclass(frozen=True)
class DownloadFolderReading:
    enabled: bool
    now: float
    archives: tuple[DownloadArchive, ...] = ()
    in_progress: frozenset[str] = frozenset()
    # Single game files, apart from the archives: only a name match uses them.
    programs: tuple[DownloadArchive, ...] = ()


def read_download_archive(path: str) -> DownloadArchive | None:
    """Read the identity of a regular file without following symlinks."""
    try:
        info = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return DownloadArchive(os.path.basename(path), path, info.st_size, info.st_mtime)


def _without_launch_files(
    programs: Sequence[DownloadArchive],
) -> tuple[DownloadArchive, ...]:
    """Leave out files that a library game starts, so wLib never offers them."""
    if not programs:
        return ()
    # Resolve only paths with the same file name: a library can hold thousands
    # of games, some on slow drives, and this runs at every folder check.
    names = {program.name.casefold() for program in programs}
    started = {
        os.path.normcase(real_path(path))
        for path in other_game_paths()
        if os.path.basename(path).casefold() in names
    }
    return tuple(
        program
        for program in programs
        if os.path.normcase(real_path(program.path)) not in started
    )


def read_download_folder(*, now: float | None = None) -> DownloadFolderReading:
    """Read the browser download folder once for both matchers."""
    from core.database import get_setting

    current = time.time() if now is None else now
    try:
        enabled = (get_setting("download_detection_enabled") or "true") == "true"
    except OSError:
        enabled = True
    if not enabled:
        return DownloadFolderReading(False, current)
    try:
        folder = (get_setting("downloads_folder") or "").strip()
        names = sorted(os.listdir(folder)) if folder else []
    except OSError:
        return DownloadFolderReading(True, current)

    temporary_suffix = re.compile(r"\.(?:crdownload|part|download|opdownload)$")
    in_progress = {
        temporary_suffix.sub("", name.lower())
        for name in names
        if temporary_suffix.search(name.lower())
    }
    archives: list[DownloadArchive] = []
    programs: list[DownloadArchive] = []
    for name in names:
        lower = name.lower()
        path = os.path.join(folder, name)
        if single_file_suffix(lower):
            program = read_download_archive(path)
            if program is not None and current - program.mtime >= 15:
                programs.append(program)
            continue
        if not (archive_suffix(lower) or _SPLIT_RE.match(lower)):
            continue
        volumes = volume_set(path, siblings=names)
        if volumes is not None and (
            os.path.normcase(volumes.first) != os.path.normcase(os.path.abspath(path))
            or not volumes.complete
            or not _volume_set_finished(volumes, in_progress, current)
        ):
            continue
        try:
            info = os.lstat(path)
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode) and current - info.st_mtime >= 15:
            archives.append(
                DownloadArchive(
                    name,
                    path,
                    info.st_size,
                    info.st_mtime,
                    incomplete_parts=volumes is None
                    and _more_parts_expected(lower, in_progress),
                )
            )
    return DownloadFolderReading(
        True,
        current,
        tuple(archives),
        frozenset(in_progress),
        _without_launch_files(programs),
    )


def match_download_offers(
    reading: DownloadFolderReading, owned_paths: set[str] | None = None
) -> list[dict[str, object]]:
    """Match the scan to installed games with pending updates.

    A single game file is offered only for a game that no archive matches.
    """
    from core.database import get_all_games, updates_muted
    from core.game_scan import guess_title_and_version

    if not reading.archives and not reading.programs:
        return []
    dismissals = set(_load_dismissals())
    owned = {os.path.normcase(os.path.abspath(path)) for path in (owned_paths or ())}

    pending: list[dict[str, object]] = []
    try:
        from core.sources.tracking import apply_to_record, tracking_for_games

        games = get_all_games()
        # The tracked version (an explicit policy can track another site).
        tracked = tracking_for_games(games)
        for game in games:
            if (tracking := tracked.get(cast(int, game.get("id")))) is not None:
                apply_to_record(game, tracking)
        for game in games:
            # An uninstalled game has no installed version to update,
            # and the library treats it as having no update.
            from core.ownership import is_game_installed

            if updates_muted(game) or not is_game_installed(game):
                continue
            installed = str(game.get("version") or "")
            latest = str(game.get("latest_version") or "")
            if not has_update(installed, latest, game.get("skipped_version")):
                continue
            key = _squash_key(str(game.get("title") or ""))
            if not key:
                continue
            try:
                gid = int(str(game.get("id", 0)))
            except (TypeError, ValueError):
                continue
            pending.append(
                {
                    "id": gid,
                    "title": str(game.get("title") or ""),
                    "key": key,
                    "version": installed,
                    "latest_version": latest,
                }
            )
    except OSError:
        return []
    if not pending:
        return []
    by_key: dict[str, list[dict[str, object]]] = {}
    for game in pending:
        by_key.setdefault(str(game["key"]), []).append(game)

    offers: list[dict[str, object]] = []
    # Games with a new archive in the folder, also a dismissed or claimed one.
    with_archive: set[object] = set()
    archive_count = len(reading.archives)
    for index, archive in enumerate((*reading.archives, *reading.programs)):
        is_program = index >= archive_count
        # Firefox keeps an empty file under the final name while the
        # `.part` file next to it still downloads.
        placeholder = archive.size == 0 and archive.name.lower() in reading.in_progress
        hidden = (
            archive.key in dismissals
            or placeholder
            or archive.incomplete_parts
            or os.path.normcase(os.path.abspath(archive.path)) in owned
        )
        stem = archive_stem(archive.name)
        guessed_title, guessed_version = guess_title_and_version(stem)
        squashed = _squash_key(guessed_title)
        if not squashed:
            continue
        games = by_key.get(squashed, [])
        if not games:
            continue
        for game in games:
            # Skip an archive of the installed version or an older one. When
            # the versions cannot be ordered (None), offer it as before.
            if guessed_version and compare_versions(
                guessed_version, game["version"]
            ) in (0, -1):
                continue
            if not is_program:
                with_archive.add(game["id"])
            elif game["id"] in with_archive:
                continue
            if hidden:
                continue
            offers.append(
                {
                    "game_id": game["id"],
                    "game_title": game["title"],
                    "installed_version": game["version"],
                    "latest_version": game["latest_version"],
                    "archive_path": archive.path,
                    "archive_version": guessed_version,
                    "guessed_title": guessed_title,
                    "key": archive.key,
                }
            )
    return offers


def find_download_offers(*, now: float | None = None) -> list[dict[str, object]]:
    """Scan the Downloads folder for files matching pending updates."""
    return match_download_offers(read_download_folder(now=now))


def browser_archive_source(
    source: Mapping[str, object], archive: DownloadArchive, *, ask: bool = False
) -> dict[str, object]:
    """Save the identity of the archive the row found or is asking about."""
    updated = clear_browser_archive(source)
    prefix = "asked" if ask else "found"
    updated.update(
        {
            f"{prefix}_path": archive.path,
            f"{prefix}_size": archive.size,
            f"{prefix}_mtime": archive.mtime,
        }
    )
    return updated


def clear_browser_archive(source: Mapping[str, object]) -> dict[str, object]:
    return {
        key: value
        for key, value in source.items()
        if not key.startswith(("asked_", "found_")) and key != "expired"
    }


def _browser_title_matches(title: str, name: str) -> bool:
    from core.game_scan import guess_title_and_version

    stem, _ = guess_title_and_version(archive_stem(name))
    key = _squash_key(title)
    if key and key in _squash_key(stem):
        return True
    words = set(re.findall(r"[^\W_]+", title.lower()))
    stem_words = set(re.findall(r"[^\W_]+", stem.lower()))
    return bool(words) and 4 * len(words & stem_words) >= 3 * len(words)


# Words that say nothing about which mod a file is.
GENERIC_MOD_WORDS = frozenset(
    ("mod", "patch", "download", "win", "windows", "linux", "pc", "mac", "all")
)


def _mod_label_matches(label: str, name: str) -> bool:
    """A mod row's clear match: the build label without its generic words.

    A label made of generic words only never matches clearly, and the game's
    title is not used, so a file named after the game stays with game rows.
    """
    words = [
        word
        for word in cast(list[str], re.findall(r"[^\W_]+", label.lower()))
        if word not in GENERIC_MOD_WORDS
    ]
    return bool(words) and _browser_title_matches(" ".join(words), name)


def _names_game(title: str, name: str) -> bool:
    """True when an archive is named as the game itself, as update offers read it."""
    from core.game_scan import guess_title_and_version

    key = _squash_key(title)
    guessed, _ = guess_title_and_version(archive_stem(name))
    return bool(key) and _squash_key(guessed) == key


def _row_matches(row: QueueJob, name: str) -> bool:
    from core.downloads.queue import is_mod_job

    if is_mod_job(row):
        return _mod_label_matches(str(row.source.get("label") or ""), name)
    return _browser_title_matches(row.title, name)


def match_browser_downloads(
    reading: DownloadFolderReading, rows: Sequence[QueueJob]
) -> dict[str, dict[str, object]]:
    """Choose files from one scan, keeping each path with at most one row.

    A game row without a part and without a matching archive can take a single
    game file that is named like the game. No row asks about another one.

    A row for a part (season, episode) never takes a file that names another
    part. When several parts of one game wait, a file must name its part to be
    a clear match; the oldest of these rows asks about a file that names none.
    """
    from core.downloads.queue import is_mod_job, job_part
    from core.game_parts import part_in_file_name, same_part

    candidates = [
        archive
        for archive in reading.archives
        if archive.name.lower() not in reading.in_progress
        and not archive.incomplete_parts
    ]
    programs = [
        program
        for program in reading.programs
        if program.name.lower() not in reading.in_progress
    ]

    def path_key(path: str) -> str:
        return os.path.normcase(os.path.abspath(path))

    # Ready rows keep their file. Asked files are chosen again on every check,
    # so a clear title match of another row can take them.
    owned = {
        path_key(path): row.id
        for row in rows
        if isinstance(path := row.source.get("found_path"), str) and path
    }
    part_names: dict[int, list[str]] = {}
    for row in rows:
        if not is_mod_job(row) and (name := job_part(row.source)):
            part_names.setdefault(row.game_id, []).append(name)

    def file_part(row: QueueJob, name: str) -> str:
        """The part that a file for a part row names, or ""."""
        if is_mod_job(row) or not job_part(row.source):
            return ""
        return part_in_file_name(name, row.title, part_names[row.game_id])

    results: dict[str, dict[str, object]] = {}
    # Rows that still look for a file: (row, updated source, opened_at, eligible).
    looking: list[tuple[QueueJob, dict[str, object], float, list[DownloadArchive]]] = []
    named_programs: dict[str, list[DownloadArchive]] = {}
    for row in rows:
        source = row.source
        if source.get("expired"):
            continue
        path = source.get("found_path")
        if not reading.enabled:
            if not path and not source.get("asked_path"):
                results[row.id] = {**source, "detection_disabled": True}
            continue
        updated = clear_browser_archive(source)
        _ = updated.pop("detection_disabled", None)
        if isinstance(path, str) and path:
            archive = read_download_archive(path)
            if (
                archive is None
                or archive.size != source.get("found_size")
                or archive.mtime != source.get("found_mtime")
            ):
                results[row.id] = {**updated, "opened_at": reading.now}
            continue
        raw_opened = source.get("opened_at")
        opened_at = (
            raw_opened if isinstance(raw_opened, (float, int)) else row.created_at
        )
        raw_rejected = source.get("rejected")
        rejected: set[str] = (
            {key for key in cast(list[object], raw_rejected) if isinstance(key, str)}
            if isinstance(raw_rejected, list)
            else set()
        )

        new_files, new_programs = (
            [
                found
                for found in files
                if found.mtime >= opened_at - 60
                and found.key not in rejected
                and owned.get(path_key(found.path), row.id) == row.id
            ]
            for files in (candidates, programs)
        )
        if not is_mod_job(row) and not job_part(row.source):
            named_programs[row.id] = [
                program
                for program in new_programs
                if _names_game(row.title, program.name)
            ]
        eligible = [
            archive
            for archive in new_files
            if (
                not (named := file_part(row, archive.name))
                or same_part(named, job_part(row.source))
            )
        ]
        looking.append((row, updated, float(opened_at), eligible))
    waiting_parts: dict[int, list[int]] = {}
    for index, (row, *_rest) in enumerate(looking):
        if not is_mod_job(row) and job_part(row.source):
            waiting_parts.setdefault(row.game_id, []).append(index)
    several_parts: set[str] = set()
    for places in waiting_parts.values():
        if len(places) < 2:
            continue
        # The oldest row asks first, wherever the user moved it in the list.
        oldest_first = sorted(
            (looking[index] for index in places), key=lambda item: item[0].created_at
        )
        for index, item in zip(places, oldest_first, strict=True):
            looking[index] = item
            several_parts.add(item[0].id)

    def free(archive: DownloadArchive, row: QueueJob) -> bool:
        return owned.get(path_key(archive.path), row.id) == row.id

    chosen: set[str] = set()
    # Pass 1: clear title matches, for every row, before any row asks.
    for row, updated, _opened_at, eligible in looking:
        strong = [
            archive
            for archive in eligible
            if free(archive, row)
            and _row_matches(row, archive.name)
            and (row.id not in several_parts or file_part(row, archive.name))
        ]
        if not strong:
            continue
        selected = max(strong, key=lambda archive: archive.mtime)
        results[row.id] = browser_archive_source(
            updated, selected, ask=len(strong) != 1
        )
        owned[path_key(selected.path)] = row.id
        chosen.add(row.id)
    # A file of the game that names no part can be any of the waiting parts.
    for row, updated, _opened_at, eligible in looking:
        if row.id in chosen or row.id not in several_parts:
            continue
        unnamed = [
            archive
            for archive in eligible
            if free(archive, row) and _row_matches(row, archive.name)
        ]
        if unnamed:
            selected = max(unnamed, key=lambda archive: archive.mtime)
            results[row.id] = browser_archive_source(updated, selected, ask=True)
            owned[path_key(selected.path)] = row.id
            chosen.add(row.id)
    # A single game file counts only for a row that no archive matches.
    for row, updated, _opened_at, _eligible in looking:
        if row.id in chosen:
            continue
        named = [
            program for program in named_programs.get(row.id, ()) if free(program, row)
        ]
        if named:
            selected = max(named, key=lambda program: program.mtime)
            results[row.id] = browser_archive_source(
                updated, selected, ask=len(named) != 1
            )
            owned[path_key(selected.path)] = row.id
            chosen.add(row.id)
    # Pass 2: a row with no clear match asks about its only free new archive.
    for row, updated, opened_at, eligible in looking:
        if row.id in chosen:
            continue
        remaining = [archive for archive in eligible if free(archive, row)]
        if is_mod_job(row):
            # A file named as the game is the game's own build (often its
            # update), never a mod row's guess.
            remaining = [
                archive
                for archive in remaining
                if not _names_game(row.title, archive.name)
            ]
        if len(remaining) == 1:
            selected = remaining[0]
            results[row.id] = browser_archive_source(updated, selected, ask=True)
            owned[path_key(selected.path)] = row.id
            continue
        if reading.now - opened_at >= 7 * 86400:
            updated["expired"] = True
        results[row.id] = updated
    return results


# Old private names, kept for callers and tests that still use them.
_tree_bytes = tree_bytes
_real = real_path
_is_within = is_within_real
_relative_inside = relative_inside
_old_install_root = old_install_root
_absolute_game_path = absolute_game_path
_trash_root_for = trash_root_for

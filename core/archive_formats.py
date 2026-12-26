# SPDX-License-Identifier: GPL-3.0-or-later
"""The file formats wLib installs: suffixes, signatures, and junk file names.

Archives and single game files (one launch file) have separate checks, because
mods, recipes and multi-part detection accept archives only.

This module has no heavy imports, so the download code can use it too.
"""

from __future__ import annotations

import posixpath
import re
import sys
from collections.abc import Sequence

# Longest first, so `.tar.bz2` matches before a shorter suffix could.
ARCHIVE_SUFFIX_FAMILIES: tuple[tuple[str, str], ...] = (
    (".tar.bz2", "tar"),
    (".tar.gz", "tar"),
    (".tar.xz", "tar"),
    (".tbz2", "tar"),
    (".tbz", "tar"),
    (".tgz", "tar"),
    (".txz", "tar"),
    (".tar", "tar"),
    (".zip", "zip"),
    (".rar", "rar"),
    (".7z", "7z"),
)
ARCHIVE_SUFFIXES: tuple[str, ...] = tuple(s for s, _family in ARCHIVE_SUFFIX_FAMILIES)
TAR_SUFFIXES: tuple[str, ...] = tuple(
    s for s, family in ARCHIVE_SUFFIX_FAMILIES if family == "tar"
)
# Compressed tar suffixes, by the standard-library module that reads them.
TAR_COMPRESSION_MODULES: dict[str, str] = {
    ".tar.bz2": "bz2",
    ".tbz2": "bz2",
    ".tbz": "bz2",
    ".tar.gz": "zlib",
    ".tgz": "zlib",
    ".tar.xz": "lzma",
    ".txz": "lzma",
}

# The first part of a self-extracting RAR volume set (`Game.part1.exe` beside
# `Game.part2.rar`, DLsite's split format). 7-Zip and unrar open it as RAR.
SFX_PART_SUFFIX = ".exe"
_SFX_PART_RE = re.compile(r"\.part\d+\.exe$")

# Bytes needed from the start of a file for looks_like_archive().
SIGNATURE_BYTES = 512

_ZIP = (b"PK\x03\x04",)
_SEVEN_ZIP = (b"7z\xbc\xaf\x27\x1c",)
_RAR = (b"Rar!\x1a\x07",)
_TAR_COMPRESSED = (
    b"\x1f\x8b",  # gzip
    b"BZh",  # bzip2
    b"\xfd7zXZ\x00",  # xz
)
_TAR_MAGIC_OFFSET = 257


def archive_suffix(name: str) -> str:
    """The full archive suffix of `name` in lower case (`.tar.bz2`), or ""."""
    lower = (name or "").lower()
    for suffix, _family in ARCHIVE_SUFFIX_FAMILIES:
        if lower.endswith(suffix) and len(lower) > len(suffix):
            return suffix
    if is_sfx_part(lower):
        return SFX_PART_SUFFIX
    return ""


def is_sfx_part(name: str) -> bool:
    """`Game.part1.exe`: a self-extracting part of a RAR volume set."""
    return bool(_SFX_PART_RE.search((name or "").lower()))


def archive_family(name: str) -> str:
    """'zip' | '7z' | 'rar' | 'tar' | '' from the file name alone."""
    suffix = archive_suffix(name)
    if suffix == SFX_PART_SUFFIX:
        return "rar"
    for candidate, family in ARCHIVE_SUFFIX_FAMILIES:
        if candidate == suffix:
            return family
    return ""


def split_archive_name(name: str) -> tuple[str, str]:
    """(stem, suffix) with the suffix in its original case.

    `Game-1.0.tar.bz2` gives ("Game-1.0", ".tar.bz2"). A name without an
    archive suffix gives (name, "").
    """
    suffix = archive_suffix(name)
    if not suffix:
        return name, ""
    return name[: -len(suffix)], name[-len(suffix) :]


def looks_like_archive(head: bytes, suffix: str) -> bool:
    """True when the first bytes of a file match the format its suffix names.

    Any tar signature passes for any tar suffix, because tarfile detects the
    compression from the content.
    """
    suffix = (suffix or "").lower()
    if suffix == ".zip":
        return head.startswith(_ZIP)
    if suffix == ".7z":
        return head.startswith(_SEVEN_ZIP)
    if suffix == ".rar":
        return head.startswith(_RAR)
    if suffix == SFX_PART_SUFFIX:
        # A Windows program whose RAR data follows the self-extractor stub.
        return head.startswith(b"MZ")
    if suffix in TAR_SUFFIXES:
        if head.startswith(_TAR_COMPRESSED):
            return True
        if head[_TAR_MAGIC_OFFSET : _TAR_MAGIC_OFFSET + 5] == b"ustar":
            return True
        return _tar_checksum_ok(head)
    return False


def _tar_checksum_ok(head: bytes) -> bool:
    """True when `head` starts with a tar header whose checksum is correct.

    Old (V7) tar headers have no `ustar` magic; like `tarfile`, accept them
    when the octal checksum matches the header bytes (unsigned or signed sum,
    with the checksum field counted as spaces).
    """
    if len(head) < 512 or not head[0]:
        return False
    field = head[148:156].split(b"\0", 1)[0].strip(b" ")
    if not field or any(c not in b"01234567" for c in field):
        return False
    stored = int(field, 8)
    block = head[:148] + b" " * 8 + head[156:512]
    unsigned = sum(block)
    signed = sum(c - 256 if c > 127 else c for c in block)
    return stored in (unsigned, signed)


# Files that operating systems and archivers leave behind.
JUNK_NAMES = (".ds_store", "thumbs.db", "desktop.ini", "__macosx")


def fixed_junk_path(path: str) -> bool:
    return any(part in JUNK_NAMES for part in path.casefold().split("/"))


def junk_paths(paths: Sequence[str]) -> set[str]:
    """Find junk among relative POSIX names. Directory names end in `/`."""
    entries = [(path, posixpath.normpath(path).casefold()) for path in paths]
    names = {name for _, name in entries}
    junk: set[str] = set()
    for path, name in entries:
        parent, basename = posixpath.split(name)
        if fixed_junk_path(name) or (
            not path.endswith("/")
            and basename.startswith("._")
            and basename[2:]
            and posixpath.join(parent, basename[2:]) in names
        ):
            junk.add(path)
    return junk


# Games that ship as one launch file instead of an archive.
SINGLE_FILE_SUFFIXES: tuple[str, ...] = (
    ".exe",
    ".swf",
    ".jar",
    ".appimage",
    ".html",
    ".htm",
)
APPIMAGE_SUFFIX = ".appimage"
# Accepted only when the user picks the file: a host's error page looks the same.
HAND_PICKED_SUFFIXES: tuple[str, ...] = (".html", ".htm")

_SWF = (b"FWS", b"CWS", b"ZWS")
_ELF = b"\x7fELF"
_APPIMAGE_MAGIC_OFFSET = 8


def _runs_appimages(platform: str | None = None) -> bool:
    return (platform or sys.platform).startswith("linux")


def any_single_file_suffix(name: str) -> str:
    """The single-file suffix of `name` in lower case on any OS, or "".

    `Game.part1.exe` is part of an archive, so it has none.
    """
    lower = (name or "").lower()
    if is_sfx_part(lower):
        return ""
    for suffix in SINGLE_FILE_SUFFIXES:
        if lower.endswith(suffix) and len(lower) > len(suffix):
            return suffix
    return ""


def single_file_suffix(
    name: str, *, by_hand: bool = False, platform: str | None = None
) -> str:
    """The suffix of a single game file that this OS can install, or "".

    `by_hand` is for a file the user picked, which can also be a web page.
    """
    suffix = any_single_file_suffix(name)
    if suffix in HAND_PICKED_SUFFIXES and not by_hand:
        return ""
    if suffix == APPIMAGE_SUFFIX and not _runs_appimages(platform):
        return ""
    return suffix


def accepted_single_files(
    *, by_hand: bool = True, platform: str | None = None
) -> list[str]:
    """The single-file types this OS accepts, as they are written for users."""
    return [
        ".AppImage" if suffix == APPIMAGE_SUFFIX else suffix
        for suffix in SINGLE_FILE_SUFFIXES
        if single_file_suffix(f"game{suffix}", by_hand=by_hand, platform=platform)
    ]


def split_download_name(name: str) -> tuple[str, str]:
    """`split_archive_name()` that also knows the suffix of a single game file."""
    stem, suffix = split_archive_name(name)
    if suffix:
        return stem, suffix
    single = any_single_file_suffix(name)
    return (name[: -len(single)], name[-len(single) :]) if single else (name, "")


def looks_like_single_file(head: bytes, suffix: str) -> bool:
    """True when the first bytes of a file match its single-file suffix.

    A web page has no signature to check, so it never matches.
    """
    suffix = (suffix or "").lower()
    if suffix == ".exe":
        return head.startswith(b"MZ")
    if suffix == ".swf":
        return head.startswith(_SWF)
    if suffix == ".jar":
        return head.startswith(_ZIP)
    if suffix == APPIMAGE_SUFFIX:
        return (
            head.startswith(_ELF)
            and head[_APPIMAGE_MAGIC_OFFSET : _APPIMAGE_MAGIC_OFFSET + 2] == b"AI"
        )
    return False

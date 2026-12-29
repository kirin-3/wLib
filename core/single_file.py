# SPDX-License-Identifier: GPL-3.0-or-later
"""Hints about a single game file that may not be the whole game.

A hint never blocks an install. The checks read a bounded part of the file,
which can be on a slow share, and any read or parse error gives no hint. The
UI owns the sentences (`ui/src/utils/installArchive.ts`).
"""

from __future__ import annotations

import os
import struct
from typing import BinaryIO

from core.archive_formats import any_single_file_suffix

# Made with an installer builder (Inno Setup or NSIS).
INSTALLER = "installer"
# A 7z or RAR archive behind an extractor program.
SELF_EXTRACTOR = "self_extractor"
# The folder holds other files that this file needs.
NEEDS_FILES = "needs_files"

READ_LIMIT_BYTES = 1024 * 1024
_MAX_SECTIONS = 96

_INSTALLER_MARKS = (
    b"JR.Inno.Setup",
    b"Inno Setup Setup Data",
    "built with Inno Setup".encode("utf-16-le"),  # i18n-ignore: words in the file
    # The first header of an NSIS installer: its signature, then its name.
    b"\xef\xbe\xad\xdeNullsoftInst",
)
_ARCHIVE_MARKS = (b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07")
# 7-Zip's installer modules keep a text block between program and archive.
_SFX_CONFIG_START = b";!@Install@!"
_SFX_CONFIG_END = b";!@InstallEnd@!"
_UTF8_BOM = b"\xef\xbb\xbf"


def _sections_end(head: bytes) -> int:
    """Where the program's own sections end, or 0 for anything but a PE file."""
    if not head.startswith(b"MZ") or len(head) < 0x40:
        return 0
    pe = int.from_bytes(head[0x3C:0x40], "little")
    if head[pe : pe + 4] != b"PE\0\0":
        return 0
    try:
        count: int = struct.unpack_from("<H", head, pe + 6)[0]
        optional_size: int = struct.unpack_from("<H", head, pe + 20)[0]
        table = pe + 24 + optional_size
        if not 0 < count <= _MAX_SECTIONS:
            return 0
        end = 0
        for index in range(count):
            field = table + index * 40 + 16
            size: int = struct.unpack_from("<I", head, field)[0]
            offset: int = struct.unpack_from("<I", head, field + 4)[0]
            if size:
                end = max(end, offset + size)
    except struct.error:
        return 0
    return end


def _archive_follows(overlay: bytes) -> bool:
    data = overlay.lstrip(b"\0").removeprefix(_UTF8_BOM)
    if data.startswith(_SFX_CONFIG_START):
        end = data.find(_SFX_CONFIG_END)
        if end < 0:
            return False
        data = data[end + len(_SFX_CONFIG_END) :].lstrip(b"\0\r\n")
    return data.startswith(_ARCHIVE_MARKS)


def _program_hints(stream: BinaryIO) -> list[str]:
    head = stream.read(READ_LIMIT_BYTES)
    end = _sections_end(head)
    if not end:
        return []
    _ = stream.seek(end)
    overlay = stream.read(READ_LIMIT_BYTES)
    if any(mark in head or mark in overlay for mark in _INSTALLER_MARKS):
        return [INSTALLER]
    return [SELF_EXTRACTOR] if _archive_follows(overlay) else []


def _needs_other_files(path: str) -> bool:
    from core.game_scan import detect_engine

    folder, name = os.path.split(os.path.abspath(path))
    stem = os.path.splitext(name)[0].lower()
    names = {entry.lower() for entry in os.listdir(folder)}
    if names & {f"{stem}_data", f"{stem}.pck", f"{stem}_files"}:
        return True
    # Another program's .pck in a downloads folder says nothing about this file.
    return detect_engine(folder) not in ("", "Godot")


def source_hints(path: str) -> list[str]:
    """Hint codes for a single game file, or [] when nothing stands out."""
    hints: list[str] = []
    if any_single_file_suffix(path) == ".exe":
        try:
            with open(path, "rb") as stream:
                hints = _program_hints(stream)
        except (OSError, ValueError):
            hints = []
    try:
        if _needs_other_files(path):
            hints.append(NEEDS_FILES)
    except OSError:
        pass
    return hints

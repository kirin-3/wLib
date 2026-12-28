# SPDX-License-Identifier: GPL-3.0-or-later
"""What a browser game stored, read from the built-in player's storage folder.

Chromium writes to that folder at every start, also when the game saves
nothing: caches, its own databases, and two notes in the LevelDB databases that
hold localStorage and IndexedDB. `core/game_saves.py` compares the folder with a
backup, and only the game's own data may count there.
"""

from __future__ import annotations

import os
import struct
from collections.abc import Collection, Iterator
from typing import cast

from core.messages import msg

# Where Chromium keeps what a page stores, below the profile's `data` folder.
_PAGE_FOLDERS = frozenset(
    {
        "Local Storage",  # i18n-ignore: names of folders
        "IndexedDB",
        "WebStorage",
        "File System",  # i18n-ignore: names of folders
        "Service Worker",  # i18n-ignore: names of folders
        "databases",
    }
)
_LOG_BLOCK = 32768
_RECORD_HEADER = struct.Struct("<IHB")
# A write batch: sequence number (changes when nothing is written) and count.
_BATCH_HEADER = struct.Struct("<QI")
_FULL, _FIRST, _MIDDLE, _LAST = 1, 2, 3, 4


def _is_page_data(rel: str) -> bool:
    parts = rel.split(os.sep)
    if parts[0] == "cache":
        return False
    if parts[0] != "data":
        # The exports folder, and what the user put here.
        return True
    # WebStorage/QuotaManager counts uses; the page data is in folders beside it.
    return (
        len(parts) > 2
        and parts[1] in _PAGE_FOLDERS
        and not parts[2].startswith("QuotaManager")
    )


def _is_database_folder(folder: str, files: Collection[str]) -> bool:
    return os.path.join(folder, "CURRENT") in files


def is_saved_file(rel: str, files: Collection[str]) -> bool:
    """Whether the file `rel` can be compared as it is.

    False for Chromium's own files and for the parts of a LevelDB database that
    change at every start. Its table files never change; `database_writes()`
    reads the rest.
    """
    if not _is_page_data(rel):
        return False
    folder, name = os.path.split(rel)
    if not _is_database_folder(folder, files):
        return True
    return name.endswith((".ldb", ".sst"))


def database_writes(
    root: str, files: Collection[str]
) -> dict[str, dict[bytes, bytes | None]]:
    """The last value of each key in the write logs of each page database.

    None is a deleted key. Raises OSError or ValueError.
    """
    writes: dict[str, dict[bytes, bytes | None]] = {}
    # Sorted: the names are numbers with leading zeros, the newest log last.
    for rel in sorted(files):
        folder, name = os.path.split(rel)
        if not _is_page_data(rel) or not _is_database_folder(folder, files):
            continue
        values = writes.setdefault(folder, {})
        if not name.endswith(".log"):
            continue
        with open(os.path.join(root, rel), "rb") as file:
            data = file.read()
        local_storage = os.sep + "Local Storage" + os.sep in os.sep + rel
        for record in _log_records(data):
            for key, value in _batch_writes(record):
                # Times of the last use and the last write, not the game's data.
                if not (local_storage and key.startswith((b"META:", b"METAACCESS:"))):
                    values[key] = value
    return writes


def _log_records(data: bytes) -> Iterator[bytes]:
    """The records of a LevelDB log. A record that was cut off ends it."""
    offset = 0
    parts: list[bytes] = []
    while offset + _RECORD_HEADER.size <= len(data):
        room = _LOG_BLOCK - offset % _LOG_BLOCK
        if room < _RECORD_HEADER.size:
            offset += room
            continue
        _crc, length, kind = cast(
            tuple[int, int, int], _RECORD_HEADER.unpack_from(data, offset)
        )
        start = offset + _RECORD_HEADER.size
        if kind == 0 and length == 0:
            # Space that was reserved and never written.
            offset += room
            continue
        if kind not in (_FULL, _FIRST, _MIDDLE, _LAST):
            raise ValueError(msg("internal.web_storage.unknown_record_in_leveldb_log"))
        if start + length > len(data):
            return
        if kind in (_FULL, _FIRST):
            parts = []
        parts.append(data[start : start + length])
        if kind in (_FULL, _LAST):
            yield b"".join(parts)
        offset = start + length


def _batch_writes(batch: bytes) -> Iterator[tuple[bytes, bytes | None]]:
    if len(batch) < _BATCH_HEADER.size:
        raise ValueError(msg("internal.web_storage.leveldb_write_too_short"))
    _sequence, count = cast(tuple[int, int], _BATCH_HEADER.unpack_from(batch))
    offset = _BATCH_HEADER.size

    def text() -> bytes:
        nonlocal offset
        length = shift = 0
        while True:
            if offset >= len(batch):
                raise ValueError(msg("internal.web_storage.leveldb_write_cut_off"))
            byte = batch[offset]
            offset += 1
            length |= (byte & 0x7F) << shift
            shift += 7
            if byte < 0x80:
                break
        end = offset + length
        if end > len(batch):
            raise ValueError(msg("internal.web_storage.leveldb_write_cut_off"))
        value = batch[offset:end]
        offset = end
        return value

    for _ in range(count):
        kind = batch[offset : offset + 1]
        offset += 1
        if kind not in (b"\x00", b"\x01"):
            raise ValueError(msg("internal.web_storage.unknown_write_in_leveldb_log"))
        yield text(), text() if kind == b"\x01" else None

# SPDX-License-Identifier: GPL-3.0-or-later
"""Automatic save backups of browser games: only what the game stored counts."""

from __future__ import annotations

import os
import shutil
import struct
from pathlib import Path

import pytest

from core import web_storage
from core.game_sandbox import web_player_folder
from core.game_saves import saves_match_backup

ORIGIN = b"wlib-game://game"
LOCAL = "data/Local Storage/leveldb"
INDEXED = "data/IndexedDB/wlib-game_game_0.indexeddb.leveldb"


def _batch(*writes: tuple[bytes, bytes | None], sequence: int = 1) -> bytes:
    def text(value: bytes) -> bytes:
        size, length = b"", len(value)
        while length > 0x7F:
            size += bytes([length & 0x7F | 0x80])
            length >>= 7
        return size + bytes([length]) + value

    parts = [
        b"\x00" + text(key) if value is None else b"\x01" + text(key) + text(value)
        for key, value in writes
    ]
    return struct.pack("<QI", sequence, len(writes)) + b"".join(parts)


def _append(log: Path, *batches: bytes) -> None:
    """Add batches as LevelDB does: 32 KiB blocks, long records in parts."""
    data = log.read_bytes() if log.exists() else b""
    for batch in batches:
        first = True
        while True:
            room = 32768 - len(data) % 32768
            if room < 7:
                data += b"\0" * room
                continue
            part, batch = batch[: room - 7], batch[room - 7 :]
            kind = (1 if first else 4) if not batch else (2 if first else 3)
            data += struct.pack("<IHB", 0, len(part), kind) + part
            first = False
            if not batch:
                break
    log.write_bytes(data)


def _put(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _start(storage: Path, number: int) -> None:
    """What Chromium changes at every start, seen with Qt WebEngine 6.12."""
    for name in ("data/GPUCache/index", "cache/Cache_Data/index", "data/History"):
        _put(storage / name, f"start {number}")
    _put(storage / "data/WebStorage/QuotaManager", f"used {number}")
    _put(storage / f"data/blob_storage/{number}/x", "")
    for folder in (LOCAL, INDEXED, "data/Session Storage"):
        for name in ("CURRENT", "LOG", "LOCK", "MANIFEST-000001"):
            _put(storage / folder / name, f"start {number}")
    used = b"METAACCESS:" + ORIGIN
    _append(storage / LOCAL / "000003.log", _batch((used, b"%d" % number)))
    _append(storage / INDEXED / "000003.log", _batch(sequence=80 + number))
    _append(storage / "data/Session Storage/000003.log", _batch((b"n", b"%d" % number)))


@pytest.fixture
def storage() -> Path:
    folder = Path(web_player_folder(5))
    _start(folder, 1)
    _append(
        folder / LOCAL / "000003.log",
        _batch(
            (b"META:" + ORIGIN, b"time 1"), (b"_" + ORIGIN + b"\0\x01slot1", b"day 1")
        ),
    )
    _append(folder / INDEXED / "000003.log", _batch((b"slot2", b"x" * 100_000)))
    _put(folder / INDEXED / "000002.ldb", "older saves")
    _put(folder / "exports/save.txt", "exported")
    return folder


@pytest.fixture
def backup(storage: Path, tmp_path: Path) -> Path:
    copy = tmp_path / "backup"
    shutil.copytree(storage, copy)
    return copy


def _same(storage: Path, backup: Path) -> bool:
    return saves_match_backup(str(storage), str(backup))


def test_a_start_without_a_save_is_no_change(storage: Path, backup: Path) -> None:
    assert _same(storage, backup)
    for number in (2, 3):
        _start(storage, number)
        assert _same(storage, backup)
    # Storage that the game used later, and that Chromium makes empty.
    _put(storage / "data/Cookies", "")
    assert _same(storage, backup)


@pytest.mark.parametrize("folder", [LOCAL, INDEXED])
def test_a_save_is_a_change(storage: Path, backup: Path, folder: str) -> None:
    log = storage / folder / "000003.log"
    _append(log, _batch((b"slot9", b"one")))
    assert not _same(storage, backup)
    # Deleting a save that the backup has not is a change too.
    _append(log, _batch((b"slot9", None)))
    assert not _same(storage, backup)


def test_the_same_values_written_again_are_no_change(
    storage: Path, backup: Path
) -> None:
    slot = b"_" + ORIGIN + b"\0\x01slot1"
    meta = b"META:" + ORIGIN
    log = storage / LOCAL / "000003.log"
    _append(log, _batch((meta, b"time 2"), (slot, b"day 1")))
    assert _same(storage, backup)
    _append(log, _batch((meta, b"time 3"), (slot, b"day 2")))
    assert not _same(storage, backup)


def test_a_later_log_wins(storage: Path) -> None:
    _append(storage / INDEXED / "000004.log", _batch((b"slot2", b"new")))
    files = [f"{INDEXED}/{n}" for n in ("CURRENT", "000004.log", "000003.log")]
    files = [file.replace("/", os.sep) for file in files]
    writes = web_storage.database_writes(str(storage), files)
    assert writes == {INDEXED.replace("/", os.sep): {b"slot2": b"new"}}


@pytest.mark.parametrize(
    "name",
    [
        f"{INDEXED}/000007.ldb",
        "data/IndexedDB/wlib-game_game_0.indexeddb.blob/1/00/3",
        "data/WebStorage/2/IndexedDB/indexeddb.blob/1/00/3",
        "exports/save (1).txt",
        "notes.txt",
    ],
)
def test_new_files_with_saves_are_a_change(
    storage: Path, backup: Path, name: str
) -> None:
    _put(storage / name, "saved")
    assert not _same(storage, backup)


def test_a_damaged_log_counts_as_a_change(storage: Path, backup: Path) -> None:
    log = storage / INDEXED / "000003.log"
    whole = log.read_bytes()
    # A write that was cut off when the player was killed was never saved.
    log.write_bytes(whole + struct.pack("<IHB", 0, 500, 1) + b"half")
    assert _same(storage, backup)
    log.write_bytes(whole + b"\xff" * 40)
    assert not _same(storage, backup)
    log.write_bytes(whole)
    _append(log, struct.pack("<QI", 1, 3) + b"\x01\x05ab")
    assert not _same(storage, backup)


def test_other_games_compare_every_file(tmp_path: Path) -> None:
    saves, backup = tmp_path / "saves", tmp_path / "backup"
    _start(saves, 1)
    shutil.copytree(saves, backup)
    assert _same(saves, backup)
    _put(saves / "data/History", "longer than before")
    assert not _same(saves, backup)

# SPDX-License-Identifier: GPL-3.0-or-later
"""The pictures of own covers as files in the sync folder, plain and encrypted."""

from __future__ import annotations

import errno
import hashlib
import os
import sys
import time
from pathlib import Path

import pytest

from core import cover_store
from core.cover_store import FolderCoverStore
from core.own_covers import (
    OwnCover,
    cover_file_name,
    open_picture,
    seal_picture,
    stored_size,
)
from core.sync_errors import STALE_TEMPORARY_SECONDS, SyncError
from tests.cover_computers import png

KEY, OTHER_KEY = b"k" * 32, b"o" * 32


def cover(data: bytes, ext: str = "png") -> OwnCover:
    return OwnCover(
        hashlib.sha256(data).hexdigest(), ext, len(data), "2026-01-01T00:00:00.000Z"
    )


DATA = png("one")
NAME = cover_file_name(cover(DATA), None)


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    place = tmp_path / "cloud"
    place.mkdir()
    return place


def test_a_picture_goes_in_and_out(folder: Path) -> None:
    store = FolderCoverStore(str(folder))
    assert store.list() == {} and store.get(NAME, 100) is None
    store.delete(NAME)
    assert os.listdir(folder) == [], "only an upload makes the folder"
    store.put(NAME, DATA)
    store.put(NAME, DATA)
    assert os.listdir(folder / "wlib-covers") == [NAME]
    found = store.list()
    assert found[NAME].size == len(DATA) and abs(found[NAME].modified - time.time()) < 9
    assert store.get(NAME, len(DATA)) == DATA
    assert store.get(NAME, 3) == DATA[:4], "never more than one byte over the limit"
    store.delete(NAME)
    assert store.list() == {}


def test_a_stopped_write_leaves_no_half_file(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FolderCoverStore(str(folder))
    store.put(NAME, DATA)

    def full(*_args: object) -> None:
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(cover_store.os, "fsync", full)
    with pytest.raises(SyncError) as caught:
        store.put(NAME, b"other")
    assert caught.value.error_code == "folder_full"
    assert os.listdir(folder / "wlib-covers") == [NAME]
    assert store.get(NAME, 99) == DATA


def test_old_temporary_files_go(folder: Path) -> None:
    store = FolderCoverStore(str(folder))
    store.put(NAME, DATA)
    place = folder / "wlib-covers"
    old, new, foreign = (
        place / f"{NAME}.tmp.aa",
        place / f"{NAME}.tmp.bb",
        place / "holiday.png.tmp.aa",
    )
    for file in (old, new, foreign):
        _ = file.write_bytes(b"x")
    stamp = time.time() - STALE_TEMPORARY_SECONDS - 60
    for file in (old, foreign):
        os.utime(file, (stamp, stamp))
    assert list(store.list()) == [NAME]
    assert not old.exists() and new.exists() and foreign.exists()


def test_foreign_names_and_folders_are_ignored(folder: Path) -> None:
    store = FolderCoverStore(str(folder))
    store.put(NAME, DATA)
    place = folder / "wlib-covers"
    for name in (
        "holiday.png",
        NAME.replace(".png", " (conflicted copy).png"),
        NAME.replace(".png", ".exe"),
    ):
        _ = (place / name).write_bytes(DATA)
    (place / f"{'a' * 64}.png").mkdir()
    assert list(store.list()) == [NAME]
    for name in ("holiday.png", "../wlib-library.json", "", f"{'A' * 64}.png"):
        with pytest.raises(ValueError):
            _ = store.get(name, 10)
        with pytest.raises(ValueError):
            store.put(name, b"")
        with pytest.raises(ValueError):
            store.delete(name)


@pytest.mark.skipif(sys.platform == "win32", reason="links need rights on Windows")
def test_links_are_ignored(folder: Path, tmp_path: Path) -> None:
    store = FolderCoverStore(str(folder))
    (folder / "wlib-covers").mkdir()
    secret = tmp_path / "secret"
    _ = secret.write_bytes(DATA)
    (folder / "wlib-covers" / NAME).symlink_to(secret)
    assert store.list() == {} and store.get(NAME, 99) is None
    pipe = f"{'b' * 64}.png"
    os.mkfifo(folder / "wlib-covers" / pipe)
    assert store.list() == {} and store.get(pipe, 99) is None


def test_a_missing_sync_folder_is_never_made(tmp_path: Path) -> None:
    store = FolderCoverStore(str(tmp_path / "gone"))
    for request in (
        store.list,
        lambda: store.get(NAME, 9),
        lambda: store.put(NAME, DATA),
        lambda: store.delete(NAME),
    ):
        with pytest.raises(SyncError) as caught:
            _ = request()
        assert caught.value.error_code == "location_unavailable"
    assert os.listdir(tmp_path) == []


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_a_read_only_folder(folder: Path) -> None:
    store = FolderCoverStore(str(folder))
    folder.chmod(0o500)
    try:
        with pytest.raises(SyncError) as caught:
            store.put(NAME, DATA)
    finally:
        folder.chmod(0o700)
    assert caught.value.error_code == "folder_not_writable"


def test_encrypted_pictures_open_only_with_their_key_and_name() -> None:
    one, two = cover(DATA), cover(png("two"))
    sealed = seal_picture(DATA, one, KEY)
    assert len(sealed) == stored_size(one, KEY)
    assert sealed != seal_picture(DATA, one, KEY), "a new nonce for each file"
    assert DATA not in sealed and one.sha256 not in cover_file_name(one, KEY)
    assert open_picture(sealed, one, KEY) == DATA
    assert open_picture(sealed, one, OTHER_KEY) is None
    assert open_picture(sealed, two, KEY) is None, "the files were swapped"
    for position in (0, 12, len(sealed) - 1):
        changed = bytearray(sealed)
        changed[position] ^= 1
        assert open_picture(bytes(changed), one, KEY) is None
    assert open_picture(sealed[:-1], one, KEY) is None
    assert open_picture(DATA, one, None) == DATA
    assert open_picture(png("onf"), one, None) is None

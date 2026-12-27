# SPDX-License-Identifier: GPL-3.0-or-later
"""The own cover of a game that a sync removed waits for the kept library copies."""

import os
import struct
import sys
import zlib
from contextlib import nullcontext
from pathlib import Path

import pytest

from core import database, game_covers
from core.library_backup import list_sync_snapshots, sync_snapshot_path
from tests.test_play_history_sync import Computer


def png(path: Path, shade: int = 0) -> str:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = (b"\0" + bytes([shade]) * 192) * 64
    header = struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )
    return str(path)


@pytest.fixture
def pair(tmp_path, monkeypatch):
    """Both have the game; B chose its own cover for it."""
    folder = tmp_path / "cloud"
    folder.mkdir()
    a = Computer(tmp_path, "a", folder, monkeypatch)
    b = Computer(tmp_path, "b", folder, monkeypatch)
    a.add()
    a.add("Stays")
    a.sync()
    b.sync()
    _ = game_covers.set_cover(number(b), png(tmp_path / "own.png"))
    return a, b, (tmp_path / "own.png").read_bytes()


def number(computer: Computer) -> int:
    return int(str(computer.game()["id"]))


def cover_bytes(computer: Computer) -> bytes | None:
    found = game_covers.cover_file(computer.game()["cover_local"])
    return found[0].read_bytes() if found else None


def files() -> list[str]:
    """Every cover file on the disk, by its folder."""
    root = game_covers.covers_dir()
    return sorted(p.parent.name for p in root.rglob("*") if p.is_file())


def remove_through_sync(a: Computer, b: Computer) -> None:
    a.remove()
    a.sync()
    b.sync()
    assert [game["title"] for game in database.get_all_games()] == ["Stays"]


def restore(computer: Computer, index: int = 0) -> None:
    copy = computer.manager.list_snapshots()["snapshots"][index]["name"]
    assert computer.manager.restore_snapshot(copy)["success"] is True


def test_a_restored_library_copy_brings_the_own_cover_back(pair):
    a, b, image = pair
    remove_through_sync(a, b)
    assert files() == ["held"]
    restore(b)
    assert cover_bytes(b) == image
    assert files() == ["covers"]
    # Undo of the restore, and back again.
    restore(b)
    assert files() == ["held"]
    restore(b)
    assert cover_bytes(b) == image


def test_a_held_cover_goes_once_no_copy_names_the_game(pair):
    a, b, _image = pair
    remove_through_sync(a, b)
    for snapshot in list_sync_snapshots():
        path = sync_snapshot_path(snapshot["name"])
        assert path is not None
        Path(path).unlink()
    a.add("New")
    a.sync()
    b.sync()
    assert files() == []


def test_a_game_that_the_user_removes_still_loses_its_cover(pair):
    from core.api import Api

    _a, b, _image = pair
    api = Api()
    b.use()
    assert api.delete_game(number(b))["success"] is True
    assert files() == []


def test_a_cover_that_cannot_be_kept_is_deleted_as_before(pair, monkeypatch):
    _a, b, _image = pair

    def full(*_args: object) -> None:
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(game_covers.os, "replace", full)
        game_covers.hold_cover_file(b.game()["cover_local"], "a" * 32)
    assert files() == []


def in_use(monkeypatch, *locked: Path):
    """The files open in another program: on Windows for real, else as it acts there."""
    if sys.platform == "win32":
        # Python opens files without the right to move or delete them.
        return locked[0].open("rb")
    names = {str(path) for path in locked}
    replace, unlink = os.replace, Path.unlink

    def refuse(path: object) -> None:
        if str(path) in names:
            raise PermissionError(13, "in use by another process", str(path))

    def locked_replace(source, target) -> None:
        refuse(source)
        replace(source, target)

    def locked_unlink(self: Path, missing_ok: bool = False) -> None:
        refuse(self)
        unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(game_covers.os, "replace", locked_replace)
    monkeypatch.setattr(Path, "unlink", locked_unlink)
    return nullcontext()


def cover_path_of(computer: Computer, title: str = "Game") -> Path:
    found = game_covers.cover_file(computer.game(title)["cover_local"])
    assert found is not None
    return found[0]


def test_a_cover_that_is_open_elsewhere_is_copied_and_stops_no_other(
    pair, tmp_path, monkeypatch
):
    a, b, image = pair
    b.use()
    _ = game_covers.set_cover(
        int(str(b.game("Stays")["id"])), png(tmp_path / "second.png", 9)
    )
    second = (tmp_path / "second.png").read_bytes()
    a.remove("Game")
    a.remove("Stays")
    a.add("New")
    a.sync()
    b.use()
    locked = cover_path_of(b)
    with monkeypatch.context() as patch, in_use(patch, locked):
        b.sync()
        assert [game["title"] for game in database.get_all_games()] == ["New"]
        assert len(game_covers.held_cover_uids()) == 2
    restore(b)
    assert cover_bytes(b) == image
    assert cover_path_of(b, "Stays").read_bytes() == second


def test_a_held_cover_that_is_open_elsewhere_is_given_back_as_a_copy(pair, monkeypatch):
    a, b, image = pair
    remove_through_sync(a, b)
    (held,) = game_covers.held_covers_dir().iterdir()
    with monkeypatch.context() as patch, in_use(patch, held):
        restore(b)
        assert cover_bytes(b) == image


def test_a_cover_that_can_neither_move_nor_be_copied_raises_nothing(pair, monkeypatch):
    _a, b, _image = pair
    path = cover_path_of(b)

    def closed(_path: object) -> None:
        raise PermissionError(13, "in use by another process")

    with monkeypatch.context() as patch, in_use(patch, path):
        patch.setattr(game_covers, "open_image_source", closed)
        game_covers.hold_cover_file(path.name, "a" * 32)
    assert path.is_file()
    assert game_covers.held_cover_uids() == []


def test_a_name_that_is_no_cover_touches_no_file(pair):
    game_covers.hold_cover_file("../wlib.db", "a" * 32)
    game_covers.hold_cover_file("", "a" * 32)
    assert files() == ["covers"]


def test_a_second_cover_of_the_same_game_replaces_the_held_one(pair, tmp_path):
    _a, b, _image = pair
    uid = str(b.game()["sync_uid"])
    game_covers.hold_cover_file(b.game()["cover_local"], uid)
    other = game_covers.copy_cover_file(png(tmp_path / "other.png", 9))
    game_covers.hold_cover_file(other, uid)
    assert game_covers.held_cover_uids() == [uid]
    game_covers.take_held_covers([{"id": number(b), "sync_uid": uid}])
    assert cover_bytes(b) == (tmp_path / "other.png").read_bytes()


def test_a_game_with_a_cover_keeps_it(pair, tmp_path):
    _a, b, image = pair
    uid = str(b.game()["sync_uid"])
    other = game_covers.copy_cover_file(png(tmp_path / "other.png", 9))
    game_covers.hold_cover_file(other, uid)
    game_covers.take_held_covers([b.game()])
    assert cover_bytes(b) == image

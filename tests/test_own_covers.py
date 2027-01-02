# SPDX-License-Identifier: GPL-3.0-or-later
"""The rules for covers that synced computers share, and how they are stored."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

from core import database, game_covers, native_drop, own_covers
from core.api import Api
from core.library_backup import (
    apply_library_backup,
    build_library_backup,
    write_sync_snapshot,
)
from core.library_sync import SyncManager
from core.own_covers import CoverPicture, OwnCover

SHA = "ab" * 32
OTHER = "cd" * 32
TIME = "2026-12-01T10:00:00.000Z"
LATER = "2026-12-02T10:00:00.000Z"
KEY = b"k" * 32
PNG = b"\x89PNG\r\n\x1a\nfixture"


def cover(sha: str = SHA, at: str = TIME) -> OwnCover:
    return OwnCover(sha, "png", 10, at) if sha else OwnCover("", "", 0, at)


def payload(**changes: object) -> dict[str, object]:
    return {**cover().payload(), **changes}


# ── Rules ──


def test_a_reference_survives_the_way_through_a_file() -> None:
    for reference in (cover(), cover("")):
        assert own_covers.read_reference(reference.payload()) == reference
        assert own_covers.read_reference(reference.text()) == reference
    assert cover("").payload() == {"sha256": "", "changed_at": TIME}


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "{",
        "[]",
        5,
        {},
        payload(sha256=None),
        payload(sha256=SHA.upper()),
        payload(sha256=SHA + "\n"),
        payload(sha256="../" + "a" * 61),
        payload(sha256=SHA[:-1]),
        payload(ext="svg"),
        payload(ext="png/../x"),
        payload(ext=None),
        payload(size=0),
        payload(size=True),
        payload(size="10"),
        payload(size=game_covers.MAX_COVER_SIZE + 1),
        payload(changed_at=""),
        payload(changed_at=None),
        payload(changed_at="yesterday"),
        payload(changed_at="2026-12-01T10:00:00"),
        payload(changed_at="1999-12-31T00:00:00Z"),
        payload(changed_at="9999-12-31T23:59:59.999Z"),
        payload(changed_at="0001-01-01T00:00:00+14:00"),
        {"sha256": "", "changed_at": "x"},
    ],
)
def test_a_reference_that_is_not_valid_is_unknown(value: object) -> None:
    assert own_covers.read_reference(value) is None


def test_times_are_compared_in_one_form() -> None:
    read = own_covers.read_reference(payload(changed_at="2026-12-01T12:00:00+02:00"))
    assert read == cover()


def test_the_newest_choice_wins() -> None:
    assert own_covers.is_newer(cover(OTHER, LATER), cover())
    assert not own_covers.is_newer(cover(), cover(OTHER, LATER))
    assert own_covers.is_newer(cover("", LATER), cover())
    assert own_covers.is_newer(cover(), None)
    assert not own_covers.is_newer(None, cover())
    assert not own_covers.is_newer(None, None)
    assert not own_covers.is_newer(cover(), cover())


def test_equal_times_give_the_same_winner_everywhere() -> None:
    assert own_covers.is_newer(cover(OTHER), cover(SHA))
    assert not own_covers.is_newer(cover(SHA), cover(OTHER))
    # A picture wins over a removal of the same moment.
    assert own_covers.is_newer(cover(SHA), cover(""))


def test_a_new_choice_is_always_later_than_the_one_it_replaces() -> None:
    now = datetime(2026, 12, 1, 9, tzinfo=UTC)
    assert own_covers.time_after(None, now) == "2026-12-01T09:00:00.000Z"
    # This clock is behind.
    assert own_covers.time_after(cover(), now) == "2026-12-01T10:00:00.001Z"
    assert own_covers.time_after(cover(), datetime(2026, 12, 3, tzinfo=UTC)) > TIME


def test_the_time_of_a_file_is_a_usable_time(tmp_path: Path) -> None:
    file = tmp_path / "a"
    _ = file.write_bytes(b"x")
    moment = datetime.fromisoformat("2026-12-01T10:00:00.123Z")
    stamp = round(moment.timestamp() * 1000) * 1_000_000
    os.utime(file, ns=(stamp, stamp))
    assert own_covers.time_of_file(file.stat().st_mtime) == "2026-12-01T10:00:00.123Z"
    assert own_covers.time_of_file(-1e30) == "2000-01-01T00:00:00.000Z"
    assert own_covers.time_of_file(0) == "2000-01-01T00:00:00.000Z"
    # A file from the future does not win forever.
    assert own_covers.time_of_file(4e9) <= own_covers.utc_text(datetime.now(UTC))


def test_file_names() -> None:
    assert own_covers.cover_file_name(cover(), None) == f"{SHA}.png"
    hidden = own_covers.cover_file_name(cover(), KEY)
    assert hidden.endswith(".wlibcover") and SHA not in hidden
    assert hidden == own_covers.cover_file_name(cover(at=LATER), KEY)
    assert hidden != own_covers.cover_file_name(cover(), b"x" * 32)
    for name in (f"{SHA}.png", hidden):
        assert own_covers.is_cover_file_name(name)
    for name in (
        f"{SHA}.png.tmp",
        f"{SHA}.svg",
        f"{SHA} (conflict).png",
        "wlib-library.json",
        f"../{SHA}.png",
        f"{SHA}.png\n",
    ):
        assert not own_covers.is_cover_file_name(name)


# ── Storage ──


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path))
    database.init_db()
    native_drop.reset_for_tests()
    return tmp_path


@pytest.fixture
def connected(library: Path) -> SyncManager:
    """A library that counts as synced, with the switch on."""
    folder = library / "cloud"
    folder.mkdir()
    manager = SyncManager()
    _ = manager.set_folder(str(folder))
    assert manager.run()["state"] == "idle"
    _ = database.add_game("Game", "")
    assert manager.run()["state"] == "idle" and not manager.local_changed()
    database.update_setting(database.SYNC_OWN_COVERS_SETTING, "true")
    return manager


def synced(manager: SyncManager) -> bool:
    """Run a sync, and wait for the covers: their thread reads this library too."""
    return manager.run()["state"] == "idle" and manager.covers.wait(20)


def picture(folder: Path, content: bytes = PNG) -> str:
    file = folder / "picked.png"
    _ = file.write_bytes(content)
    return str(file)


def game_id() -> int:
    return int(str(database.get_all_games()[0]["id"]))


def raw(column: str) -> str:
    with closing(database.get_connection()) as conn:
        return str(conn.execute(f"SELECT {column} FROM games").fetchone()[0])


def known() -> OwnCover | None:
    with closing(database.get_connection()) as conn:
        return database.get_own_cover(conn, game_id())


def retired() -> list[tuple[str, str, str]]:
    with closing(database.get_connection()) as conn:
        return conn.execute(
            "SELECT sha256, ext, name FROM retired_covers ORDER BY sha256"
        ).fetchall()


def put(reference: OwnCover) -> None:
    with closing(database.get_connection()) as conn, conn:
        database.set_own_cover(conn, game_id(), reference)


def test_an_old_database_gets_the_columns_and_a_second_run_keeps_them(
    library: Path,
) -> None:
    _ = database.add_game("Game", "")
    with closing(database.get_connection()) as conn, conn:
        for name in (
            "own_covers_replaced",
            "own_covers_deleted",
            "games_clear_cover_checksum",
            "sync_games_update",
        ):
            _ = conn.execute(f"DROP TRIGGER {name}")
        _ = conn.execute("DROP TABLE retired_covers")
        _ = conn.execute("ALTER TABLE games DROP COLUMN own_cover")
        _ = conn.execute("ALTER TABLE games DROP COLUMN cover_local_sha256")
    database.init_db()
    assert raw("own_cover") == raw("cover_local_sha256") == ""
    put(cover())
    with closing(database.get_connection()) as conn, conn:
        conn.row_factory = sqlite3.Row
        database._migrate_schema(conn)
        database._migrate_schema(conn)
    assert known() == cover()


def test_exports_library_copies_and_the_page_hold_no_trace(library: Path) -> None:
    _ = database.add_game("Game", "")
    put(cover())
    snapshot = write_sync_snapshot()
    assert snapshot is not None
    copies = [json.dumps(build_library_backup({"include_all": True}))]
    copies += [
        file.read_text(encoding="utf-8") for file in (library / "sync").rglob("*.json")
    ]
    assert len(copies) == 2
    api = Api()
    copies += [
        str(api.get_games()),
        str(api.get_games_by_ids([game_id()])),
        str(database.get_game(game_id())),
    ]
    for text in copies:
        assert SHA not in text and "own_cover" not in text
        assert "cover_local_sha256" not in text


def test_a_cover_that_goes_out_of_use_is_remembered(library: Path) -> None:
    _ = database.add_game("Game", "")
    put(cover())
    assert retired() == []
    put(cover(at=LATER))
    assert retired() == [], "the same picture is still in use"
    put(cover(OTHER, LATER))
    assert retired() == [(SHA, "png", "")]
    database.delete_game(game_id())
    assert retired() == [(SHA, "png", ""), (OTHER, "png", "")]


def test_a_removal_retires_nothing_twice(library: Path) -> None:
    _ = database.add_game("Game", "")
    put(cover())
    put(cover("", LATER))
    put(cover(SHA, "2026-12-03T10:00:00.000Z"))
    put(cover("", "2026-12-04T10:00:00.000Z"))
    assert retired() == [(SHA, "png", "")]
    database.delete_game(game_id())
    assert retired() == [(SHA, "png", "")]


@pytest.mark.parametrize("end", ["disconnect", "new folder"])
def test_the_end_of_a_connection_clears_everything_but_the_files(
    connected: SyncManager, library: Path, end: str
) -> None:
    name = game_covers.set_cover(game_id(), picture(library))
    _ = game_covers.set_cover(game_id(), picture(library, PNG + b"2"))
    name = raw("cover_local")
    assert known() is not None and retired()
    before = database.get_setting("sync_local_modified_at")
    if end == "disconnect":
        _ = connected.disconnect()
    else:
        other = library / "other"
        other.mkdir()
        _ = connected.set_folder(str(other))
    assert known() is None and retired() == []
    assert not database.own_covers_synced()
    assert database.get_setting("sync_local_modified_at") == before
    assert raw("cover_local") == name and game_covers.cover_file(name) is not None


def test_choosing_the_same_folder_keeps_the_switch(
    connected: SyncManager, library: Path
) -> None:
    _ = game_covers.set_cover(game_id(), picture(library))
    _ = connected.set_folder(str(library / "cloud"))
    assert database.own_covers_synced() and known() is not None


def test_the_same_account_signed_in_again_keeps_the_switch(
    connected: SyncManager,
) -> None:
    database.update_settings(
        {"sync_location": "dropbox", "sync_dropbox_account": "me@example.com"}
    )
    assert connected._reconnect_same("dropbox", "me@example.com", "token")
    assert database.own_covers_synced()


# ── Every caller of set_game_local_cover() ──


def test_setting_replacing_and_removing_a_cover_is_a_change_for_sync(
    connected: SyncManager, library: Path
) -> None:
    started = own_covers.utc_text(datetime.now(UTC))
    _ = game_covers.set_cover(game_id(), picture(library))
    first = known()
    assert first is not None and first.size == len(PNG) and first.ext == "png"
    assert first.changed_at >= started and connected.local_changed()
    assert raw("cover_local_sha256") == first.sha256

    assert synced(connected) and not connected.local_changed()
    _ = game_covers.set_cover(game_id(), picture(library, PNG + b"2"))
    second = known()
    assert second is not None and second.sha256 != first.sha256
    assert second.changed_at > first.changed_at and connected.local_changed()

    assert synced(connected)
    game_covers.clear_cover(game_id())
    third = known()
    assert third is not None and third.sha256 == ""
    assert third.changed_at > second.changed_at and connected.local_changed()
    assert raw("cover_local_sha256") == ""

    # Nothing left to remove: no new choice.
    assert synced(connected)
    game_covers.clear_cover(game_id())
    assert known() == third and not connected.local_changed()


def test_an_imported_cover_is_a_change_for_sync(
    connected: SyncManager, library: Path
) -> None:
    backup = build_library_backup()
    games = backup["games"]
    assert isinstance(games, list)
    games[0]["cover_file"] = picture(library)
    result = apply_library_backup(backup, {"sections": ["covers"]}, source_covers=True)
    assert result["covers_copied"] == 1
    assert known() is not None and connected.local_changed()


def test_with_the_switch_off_a_cover_changes_nothing_for_sync(
    connected: SyncManager, library: Path
) -> None:
    database.update_setting(database.SYNC_OWN_COVERS_SETTING, "")
    put(cover())
    assert synced(connected)
    _ = game_covers.set_cover(game_id(), picture(library))
    game_covers.clear_cover(game_id())
    assert known() == cover() and not connected.local_changed()


@pytest.mark.parametrize("in_use", [False, True])
def test_a_returned_cover_is_no_new_choice_and_keeps_its_time(
    connected: SyncManager,
    library: Path,
    monkeypatch: pytest.MonkeyPatch,
    in_use: bool,
) -> None:
    name = game_covers.set_cover(game_id(), picture(library))
    os.utime(game_covers.covers_dir() / name, (1_700_000_000, 1_700_000_000))
    assert synced(connected)
    before, uid, move = known(), raw("sync_uid"), os.replace

    def replace(source: str | Path, target: str | Path) -> None:
        # Windows moves no finished cover that another program has open.
        if in_use and ".cover-" not in str(source):
            raise PermissionError
        move(source, target)

    monkeypatch.setattr(os, "replace", replace)
    game_covers.hold_cover_file(name, uid)
    _ = database.set_game_local_cover(game_id(), None)
    game_covers.take_held_covers([{"id": game_id(), "sync_uid": uid}])
    returned = game_covers.cover_file(raw("cover_local"))
    assert returned is not None and returned[1].st_mtime == 1_700_000_000
    assert known() == before and not connected.local_changed()
    assert raw("cover_local_sha256") == ""


def test_a_file_set_by_an_older_wlib_has_no_known_checksum(
    connected: SyncManager, library: Path
) -> None:
    _ = game_covers.set_cover(game_id(), picture(library))
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute("UPDATE games SET cover_local = 'x.png'")
    assert raw("cover_local_sha256") == ""


def test_a_file_that_wlib_puts_in_place_keeps_its_checksum(library: Path) -> None:
    _ = database.add_game("Game", "")
    _ = database.set_game_local_cover(
        game_id(), "x.png", picture=CoverPicture(SHA, "png", 10)
    )
    assert raw("cover_local_sha256") == SHA and known() is None

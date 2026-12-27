# SPDX-License-Identifier: GPL-3.0-or-later
"""A game that a sync removed gets its old number back, and so its saves.

Save backups, sandboxes and web player data are kept in folders named after
the number (`games.id`).
"""

import json
from contextlib import closing
from pathlib import Path

import pytest

from core import database, game_sandbox, game_saves, save_backup_folder
from core.library_backup import apply_library_backup, build_library_backup
from tests.test_play_history_sync import Computer


@pytest.fixture
def pair(tmp_path, monkeypatch):
    folder = tmp_path / "cloud"
    folder.mkdir()
    a = Computer(tmp_path, "a", folder, monkeypatch)
    b = Computer(tmp_path, "b", folder, monkeypatch)
    b.add("Only on B before")
    b.remove("Only on B before")
    for title in ("Alpha", "Beta", "Gamma"):
        a.add(title)
    a.sync()
    b.sync()
    return a, b


def numbers(computer: Computer) -> dict[str, object]:
    computer.use()
    return {str(game["title"]): game["id"] for game in database.get_all_games()}


def kept_numbers() -> int:
    with closing(database.get_connection()) as conn:
        return conn.execute("SELECT COUNT(*) FROM removed_game_numbers").fetchone()[0]


def restore_newest(computer: Computer) -> None:
    computer.use()
    copy = computer.manager.list_snapshots()["snapshots"][0]["name"]
    assert computer.manager.restore_snapshot(copy)["success"] is True


def test_a_restored_library_copy_gives_a_removed_game_its_saves_back(pair):
    a, b = pair
    before = numbers(b)
    beta = int(str(before["Beta"]))
    root = save_backup_folder.default_root()
    backup = Path(save_backup_folder.game_backup_dir(root, beta), "2026-12-01_10-00-00")
    backup.mkdir(parents=True)
    _ = (backup / "save.dat").write_text("50 hours")
    sandbox = Path(game_sandbox.sandbox_folder(beta), "home", "save.dat")
    sandbox.parent.mkdir(parents=True)
    _ = sandbox.write_text("50 hours")

    a.remove("Beta")
    a.sync()
    b.sync()
    assert "Beta" not in numbers(b)
    # The library went on in the meantime.
    later = b.add("Later")
    b.use()
    b.sync()
    a.sync()
    b.use()
    copy = b.manager.list_snapshots()["snapshots"][0]["name"]
    assert b.manager.restore_snapshot(copy)["success"] is True

    after = numbers(b)
    assert after == before
    assert later not in after.values()
    folder = save_backup_folder.game_backup_dir(root, int(str(after["Beta"])))
    assert game_saves.list_backups(folder) == ["2026-12-01_10-00-00"]
    assert sandbox.read_text() == "50 hours"
    # The number belongs to a library game again; only Later's is remembered.
    assert kept_numbers() == 1


def test_a_game_that_comes_back_through_sync_gets_its_number_back(pair):
    """The other computer undid the removal, not this one."""
    a, b = pair
    before = numbers(b)
    a.use()
    copy = build_library_backup({"sections": ["user_state"]})
    a.remove("Gamma")
    a.sync()
    b.sync()
    assert "Gamma" not in numbers(b)
    a.use()
    _ = apply_library_backup(copy, {"sections": ["metadata", "user_state"]})
    a.sync()
    b.sync()
    assert numbers(b) == before


def test_undoing_a_restore_keeps_every_number(pair):
    a, b = pair
    a.remove("Alpha")
    a.sync()
    b.sync()
    without = numbers(b)
    restore_newest(b)
    with_alpha = numbers(b)
    restore_newest(b)
    assert numbers(b) == without
    restore_newest(b)
    assert numbers(b) == with_alpha


def test_a_number_that_is_not_free_is_never_given(pair):
    _a, b = pair
    ids = numbers(b)
    with closing(database.get_connection()) as conn, conn:
        cursor = conn.cursor()
        database.keep_game_number(cursor, "a" * 32, int(str(ids["Alpha"])))
        assert database.take_game_number(cursor, "a" * 32) is None
        assert database.take_game_number(cursor, "") is None
        database.keep_game_number(cursor, "b" * 32, 500)
        assert database.take_game_number(cursor, "b" * 32) == 500
        assert database.take_game_number(cursor, "b" * 32) is None


def test_numbers_stay_on_this_device(pair):
    a, b = pair
    a.remove("Beta")
    a.sync()
    b.sync()
    b.use()
    assert kept_numbers() == 1
    before = database.get_setting("sync_local_modified_at")
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute("UPDATE removed_game_numbers SET game_id = 77")
        _ = conn.execute("DELETE FROM removed_game_numbers")
    assert database.get_setting("sync_local_modified_at") == before
    assert "removed_game_numbers" not in json.dumps(build_library_backup({}))

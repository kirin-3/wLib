# SPDX-License-Identifier: GPL-3.0-or-later
"""The installed version syncs, but it never hides an update of the files here."""

import json

import pytest

from core import database
from core.library_backup import apply_library_backup, build_library_backup
from core.versions import has_update
from tests.test_play_history_sync import Computer


@pytest.fixture
def pair(tmp_path, monkeypatch):
    """Two computers that both have the game installed at 1.0; 2.0 is out."""
    folder = tmp_path / "cloud"
    folder.mkdir()
    a = Computer(tmp_path, "a", folder, monkeypatch)
    b = Computer(tmp_path, "b", folder, monkeypatch)
    game_id = a.add()
    database.update_game(
        game_id,
        {"exe_path": "/a/Game-1.0/game.sh", "version": "1.0", "latest_version": "2.0"},
    )
    a.sync()
    b.sync()
    database.update_game(id_of(b), {"exe_path": "/b/Game-1.0/game.sh"})
    b.sync()
    a.sync()
    return a, b, folder / "wlib-library.json"


def id_of(computer: Computer) -> int:
    return int(str(computer.game()["id"]))


def versions(computer: Computer) -> tuple[object, object]:
    game = computer.game()
    return game["version"], game["synced_version"]


def offers_update(computer: Computer) -> bool:
    game = computer.game()
    return has_update(game["version"], game["latest_version"], game["skipped_version"])


def install(computer: Computer, version: str) -> None:
    root = f"/{computer.name}/Game-{version}/game.sh"
    database.update_game(id_of(computer), {"exe_path": root, "version": version})


def in_file(path) -> object:
    return json.loads(path.read_text())["games"][0]["metadata"]["version"]


def test_an_update_on_one_computer_stays_available_on_the_other(pair):
    a, b, path = pair
    install(a, "2.0")
    a.sync()
    b.sync()
    assert versions(b) == ("1.0", "2.0")
    assert offers_update(b)
    assert not offers_update(a)
    # Nothing here changed, so there is nothing to upload.
    assert not b.manager.local_changed()

    # A note typed on B must not tell the others that 1.0 is installed.
    database.update_game(id_of(b), {"progress": "hello"})
    b.sync()
    assert in_file(path) == "2.0"
    a.sync()
    assert versions(a) == ("2.0", None)
    assert a.game()["progress"] == "hello"

    install(b, "2.0")
    assert versions(b) == ("2.0", None)
    b.sync()
    a.sync()
    assert versions(a) == ("2.0", None)
    assert in_file(path) == "2.0"


def test_a_later_update_replaces_the_shared_version(pair):
    a, b, path = pair
    for version in ("2.0", "3.0"):
        install(a, version)
        a.sync()
        b.sync()
        assert versions(b) == ("1.0", version)
    # The other computer goes back to the version that is here.
    install(a, "v1.0")
    a.sync()
    b.sync()
    assert versions(b) == ("v1.0", None)
    assert in_file(path) == "v1.0"


def test_a_game_that_is_not_installed_here_takes_the_version(pair):
    a, b, _path = pair
    database.update_game(id_of(b), {"exe_path": ""})
    install(a, "2.0")
    a.sync()
    b.sync()
    assert versions(b) == ("2.0", None)


def test_files_of_an_unknown_version_take_the_version(pair):
    a, b, _path = pair
    b.use()
    database.update_game(id_of(b), {"version": ""})
    b.sync()
    a.sync()
    assert versions(a) == ("1.0", "")
    install(a, "2.0")
    a.sync()
    b.sync()
    assert versions(b) == ("2.0", None)


@pytest.mark.parametrize("choice", ["use-remote", "merge-once"])
def test_a_library_choice_keeps_the_version_of_the_files_here(pair, choice):
    a, b, path = pair
    install(a, "2.0")
    b.use()
    database.update_game(id_of(b), {"progress": "both sides changed"})
    a.sync()
    assert b.sync() == "needs_choice"
    assert b.sync(choice) == "idle"
    assert versions(b) == ("1.0", "2.0")
    assert in_file(path) == "2.0"


def test_a_restored_copy_and_an_import_store_the_version_as_it_is(pair):
    a, b, _path = pair
    install(a, "2.0")
    a.sync()
    b.sync()
    copy = b.manager.list_snapshots()["snapshots"][0]["name"]
    assert versions(b) == ("1.0", "2.0")
    assert b.manager.restore_snapshot(copy)["success"] is True
    assert versions(b) == ("1.0", None)

    a.sync()
    b.sync()
    a.use()
    backup = build_library_backup({"sections": ["user_state"]})
    b.use()
    _ = apply_library_backup(backup, {"sections": ["metadata", "user_state"]})
    assert versions(b) == ("2.0", None)


def test_a_backup_holds_the_version_of_the_files_here(pair):
    a, b, _path = pair
    install(a, "2.0")
    a.sync()
    b.sync()
    game = build_library_backup({"sections": ["user_state"]})["games"][0]
    assert game["metadata"]["version"] == "1.0"
    assert "synced_version" not in json.dumps(game)

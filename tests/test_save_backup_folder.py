# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
"""Where save backups live: the root, the device folder and the game folders."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest

from core import database
from core import save_backup_folder as folders
from core.game_saves import (
    BackupReason,
    GameSavesError,
    backup_saves,
    game_backup_dir,
    list_backups,
)
from core.save_backup_move import plan_move, validate_folder


@pytest.fixture(autouse=True)
def _db():
    database.init_db()


@pytest.fixture
def api():
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )

    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    return Api()


def _saves(tmp_path: Path) -> Path:
    saves = tmp_path / "saves"
    saves.mkdir()
    _ = (saves / "slot1.save").write_text("one", encoding="utf-8")
    return saves


def _choose(folder: Path) -> Path:
    """Use `folder` as if the user set it, without backups to move."""
    folder.mkdir(exist_ok=True)
    assert folders.prepare_root(str(folder)) == ""
    database.update_setting(folders.FOLDER_SETTING, str(folder))
    return Path(folders.current_root())


def test_default_and_chosen_root(tmp_path):
    assert folders.current_root() == folders.default_root()
    assert os.path.basename(folders.current_root()) == "save-backups"
    assert folders.is_available(folders.current_root())
    assert not folders.is_chosen_root(folders.current_root())

    root = _choose(tmp_path / "sync")
    assert root.parent == tmp_path / "sync" / "wLib save backups"
    assert root.name == folders.device_folder_name()
    assert folders.is_chosen_root(str(root))
    assert folders.is_available(str(root))


def test_an_unreadable_setting_never_means_the_default_folder(monkeypatch):
    def locked(_key: str) -> str:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(database, "get_setting", locked)
    with pytest.raises(sqlite3.OperationalError):
        _ = folders.current_root()


def test_the_device_name_stays_after_a_host_name_change(monkeypatch):
    monkeypatch.setattr("socket.gethostname", lambda: "my:desk/top." + "x" * 60)
    name = folders.device_folder_name()
    host, _, random_part = name.rpartition("-")
    assert host.startswith("my_desk_top.")
    assert len(host) <= 32
    assert len(random_part) == 8 and int(random_part, 16) >= 0
    monkeypatch.setattr("socket.gethostname", lambda: "renamed")
    assert folders.device_folder_name() == name


def test_two_installs_with_one_host_name_get_two_folders(monkeypatch):
    monkeypatch.setattr("socket.gethostname", lambda: "pc")
    first = folders.device_folder_name()
    database.update_setting(folders.DEVICE_SETTING, "")
    assert folders.device_folder_name() != first


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("My Game: Part 2", "12 - My Game_ Part 2"),
        ("CON", "12 - _CON"),
        ("nul.txt", "12 - _nul.txt"),
        ("Trailing dots...  ", "12 - Trailing dots"),
        ('a<b>c"d/e\\f|g?h*i\x00j', "12 - a_b_c_d_e_f_g_h_i_j"),
        ("???", "12 - _"),
        ("...", "12"),
        ("", "12"),
    ],
)
def test_game_folder_names_are_valid_on_windows_and_linux(title, expected):
    root = os.path.join("x", "wLib save backups", "pc-1")
    assert folders.new_game_folder_name(root, 12, title) == expected
    # The default folder keeps the layout that older versions read.
    assert folders.new_game_folder_name("save-backups", 12, title) == "12"


def test_long_titles_are_cut(tmp_path):
    root = str(tmp_path / "wLib save backups" / "pc-1")
    name = folders.new_game_folder_name(root, 12, "A " * 100)
    assert len(name) <= len("12 - ") + 60
    assert not name.endswith(" ")
    os.makedirs(os.path.join(root, folders.new_game_folder_name(root, 1, "𝔸" * 90)))


def test_game_ids_from_folder_names():
    assert folders.game_id_from_backup_dir("12") == 12
    assert folders.game_id_from_backup_dir("12 - 13 - Title") == 12
    for name in ("removed", "12-Title", "12 Title", "012", "0", "x12", "12 -", "١٢"):
        assert folders.game_id_from_backup_dir(name) is None, name


def test_a_game_folder_is_found_by_id_after_a_title_change(tmp_path):
    root = _choose(tmp_path / "sync")
    saves = _saves(tmp_path)
    _ = backup_saves(str(saves), str(root), 12, None, title="Old name")
    assert (root / "12 - Old name").is_dir()
    # 1 is another game than "12 - …".
    assert game_backup_dir(str(root), 1, "One") == str(root / "1 - One")

    _ = backup_saves(str(saves), str(root), 12, None, title="New name")
    assert [entry.name for entry in root.iterdir()] == ["12 - Old name"]
    assert len(list_backups(game_backup_dir(str(root), 12, "New name"))) == 2


def test_refused_folders(tmp_path, monkeypatch):
    library = tmp_path / "library"
    outside = tmp_path / "elsewhere" / "Game"
    override = tmp_path / "game-saves"
    for folder in (library / "sub", outside / "sub", override / "sub"):
        folder.mkdir(parents=True)
    database.update_setting("library_folders", json.dumps([str(library)]))
    database.update_setting("library_folder", str(library))
    exe = outside / "game.sh"
    exe.touch()
    game_id = database.add_game("Loose", str(exe))
    assert game_id is not None
    database.update_game(game_id, {"save_path_override": str(override)})
    data_dir = Path(folders.get_data_dir())

    def reason(path: object) -> str:
        clean, error = validate_folder(path)
        assert (clean == "") == bool(error) or not path
        return error

    assert "absolute" in reason("relative/folder")
    assert "path" in reason(5)
    assert "not valid" in reason(str(tmp_path) + "\0")
    assert "does not exist" in reason(str(tmp_path / "nothing"))
    for folder in (library, library / "sub"):
        assert str(library) in reason(str(folder))
    for folder in (outside, outside / "sub"):
        assert "game folder of Loose" in reason(str(folder))
    for folder in (override, override / "sub"):
        assert "saves folder of Loose" in reason(str(folder))
    (data_dir / "sub").mkdir()
    for folder in (data_dir, data_dir / "sub"):
        assert "data folder" in reason(str(folder))
    inner = tmp_path / "sync" / folders.SUBFOLDER / "pc-1"
    inner.mkdir(parents=True)
    assert "holds" in reason(str(inner.parent))
    assert "holds" in reason(str(inner))

    good = tmp_path / "good"
    good.mkdir()
    assert validate_folder(str(good)) == (str(good), "")
    assert validate_folder("") == ("", "")
    assert list(good.iterdir()) == []


def test_a_game_in_the_home_folder_does_not_block_it(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    exe = tmp_path / "loose.sh"
    exe.touch()
    assert database.add_game("Loose", str(exe)) is not None
    good = tmp_path / "sync"
    good.mkdir()
    assert validate_folder("~/sync") == (str(good), "")


@pytest.mark.skipif(
    sys.platform == "win32" or getattr(os, "geteuid", lambda: 1)() == 0,
    reason="needs POSIX permissions",
)
def test_a_read_only_folder_is_refused(tmp_path):
    folder = tmp_path / "locked"
    folder.mkdir()
    folder.chmod(0o500)
    try:
        assert "cannot write" in validate_folder(str(folder))[1]
        assert "cannot write" in folders.prepare_root(str(folder))
        assert list(folder.iterdir()) == []
    finally:
        folder.chmod(0o700)


def test_a_missing_device_folder_is_not_available_and_not_made_again(tmp_path):
    root = _choose(tmp_path / "sync")
    saves = _saves(tmp_path)
    root.rmdir()
    root.parent.rmdir()
    assert not folders.is_available(str(root))
    with pytest.raises(GameSavesError, match="Save backup folder not available"):
        _ = backup_saves(
            str(saves), str(root), 12, None, reason=BackupReason("manual"), title="G"
        )
    assert list((tmp_path / "sync").iterdir()) == []


def test_a_drive_that_goes_away_during_the_copy_leaves_nothing(tmp_path, monkeypatch):
    """The mount point is an empty folder then: no copy may go on in it."""
    from core import game_saves

    root = _choose(tmp_path / "sync")
    saves = _saves(tmp_path)
    (saves / "deep" / "er").mkdir(parents=True)
    _ = (saves / "deep" / "er" / "slot2.save").write_text("two", encoding="utf-8")
    real_scan = game_saves.scan_tree

    def scan_then_unplug(path: str):
        tree = real_scan(path)
        if folders.is_available(str(root)):
            root.rmdir()
            root.parent.rmdir()
        return tree

    monkeypatch.setattr(game_saves, "scan_tree", scan_then_unplug)
    with pytest.raises(GameSavesError, match="Save backup folder not available"):
        _ = backup_saves(str(saves), str(root), 12, None, title="G")
    assert list((tmp_path / "sync").iterdir()) == []


def test_nothing_is_written_to_an_empty_mount_point(api, tmp_path):
    root = _choose(tmp_path / "sync")
    saves = _saves(tmp_path)
    game_id = database.add_game("Game", "/games/game.sh", version="1.0")
    assert game_id is not None
    database.update_game(game_id, {"save_path_override": str(saves)})
    made = api.backup_game_saves(game_id)
    assert made["success"] is True
    assert api.get_game_saves(game_id)["backups_available"] is True

    away = tmp_path / "away"
    root.parent.rename(away)
    state = api.get_game_saves(game_id)
    assert state["backups_available"] is False
    assert state["backups"] == []
    assert api.get_settings()["save_backup_folder_available"] is False

    source = tmp_path / "import"
    source.mkdir()
    _ = (source / "slot1.save").write_text("other", encoding="utf-8")
    for result in (
        api.backup_game_saves(game_id),
        api.import_game_saves(game_id, str(source)),
    ):
        assert result["success"] is False
        assert "Save backup folder not available" in str(result["error"])
    restored = api.restore_game_saves_backup(game_id, made["backup"])
    assert restored["success"] is False
    assert (saves / "slot1.save").read_text(encoding="utf-8") == "one"
    assert list((tmp_path / "sync").iterdir()) == []
    assert not os.path.isdir(folders.default_root())

    # The drive is back: nothing to change in Settings.
    away.rename(root.parent)
    assert len(api.get_game_saves(game_id)["backups"]) == 1
    assert api.backup_game_saves(game_id)["success"] is True


def test_overrides_stay_out_of_both_backup_folders(api, tmp_path):
    root = _choose(tmp_path / "sync")
    game_id = database.add_game("Game", "/games/game.sh")
    for bad in (
        folders.default_root(),
        os.path.join(folders.default_root(), "7"),
        str(root),
        str(root.parent / "laptop-1"),
    ):
        assert api.set_game_save_folder(game_id, bad)["success"] is False, bad
        assert api.update_game(game_id, {"save_path_override": bad})["success"] is False
    assert api.set_game_save_folder(game_id, str(tmp_path / "sync"))["success"] is True


def test_the_folder_is_device_local():
    from core.library_backup import PATH_SETTINGS_KEYS

    for key in (folders.FOLDER_SETTING, folders.DEVICE_SETTING, folders.MOVE_SETTING):
        assert key not in database.GENERAL_SETTINGS_KEYS
        assert key not in PATH_SETTINGS_KEYS


def test_a_removed_game_keeps_its_backups_in_the_chosen_folder(api, tmp_path):
    root = _choose(tmp_path / "sync")
    game_id = database.add_game("Game", "/games/game.sh")
    _ = backup_saves(str(_saves(tmp_path)), str(root), game_id, None, title="Game")
    assert api.delete_game(game_id)["success"] is True
    assert [entry.name for entry in root.iterdir()] == ["removed"]
    assert len(list((root / "removed").glob(f"{game_id}_*/*/slot1.save"))) == 1


def test_another_devices_backups_are_not_listed(api, tmp_path):
    root = _choose(tmp_path / "sync")
    game_id = database.add_game("Game", "/games/game.sh")
    other = (
        root.parent / "laptop-00000000" / f"{game_id} - Other" / "2026-01-01_10-00-00"
    )
    other.mkdir(parents=True)
    _ = (other / "x.save").write_text("x", encoding="utf-8")
    assert api.get_game_saves(game_id)["backups"] == []
    plan = plan_move("")
    assert plan["success"] is True
    assert plan["count"] == 0

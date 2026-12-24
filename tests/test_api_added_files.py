# SPDX-License-Identifier: GPL-3.0-or-later
"""The bridge method for the added files, and the option of the install."""

import json
import os
import zipfile

import pytest

import core.added_files as af
import core.game_mods as gm
from core.api import Api
from core.database import (
    add_game,
    add_game_launch_target,
    get_game,
    init_db,
    list_game_launch_targets,
    update_game,
    update_setting,
)

FILES = {"Game.exe": "exe", "data/a.dat": "a", "data/b.dat": "b"}


def _write(root, rel, text="x"):
    path = os.path.join(str(root), *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def _install(root):
    for rel, text in FILES.items():
        _write(root, rel, text)
    assert af.save_installed_list(str(root), af.scan_files(str(root)))
    return os.path.join(str(root), "Game.exe")


@pytest.fixture
def library(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    init_db()
    folder = tmp_path / "Library"
    folder.mkdir()
    update_setting("library_folders", json.dumps([str(folder)]))
    update_setting("library_folder", str(folder))
    update_setting("library_folder_pattern", "{title}/{version}")
    return folder


@pytest.fixture
def game(library):
    root = library / "Title" / "0.8"
    game_id = add_game("Title", _install(root), version="0.8")
    assert game_id is not None
    return int(game_id), root


def _tree(folder):
    result = {}
    for current, _dirs, names in os.walk(folder):
        for name in names:
            path = os.path.join(current, name)
            info = os.stat(path)
            result[path] = (info.st_size, info.st_mtime_ns)
    return result


EMPTY = {
    "success": True,
    "status": "ok",
    "timed_out": False,
    "can_keep": True,
    "count": 0,
    "size": 0,
    "files": [],
    "changed_count": 0,
    "changed": [],
    "not_kept_count": 0,
    "not_kept": [],
}


def test_wrong_ids(game):
    api = Api()
    game_id, _root = game
    for bad in (None, True, "x", -1, [], 999999):
        assert api.get_added_game_files(bad)["success"] is False
    for bad in (True, "x", [], 999999):
        assert api.get_added_game_files(game_id, bad)["success"] is False


def test_a_kept_version_cannot_be_updated(game, library):
    game_id, _root = game
    old = library / "Title" / "0.7"
    target = add_game_launch_target(
        game_id,
        "v0.7",
        _install(old),
        version="0.7",
        install_root=str(old),
        version_kind="kept",
    )
    result = Api().get_added_game_files(game_id, target["id"])
    assert result["success"] is False and "Version targets" in str(result["error"])


def test_a_game_that_is_not_installed(library):
    game_id = add_game("Wish", "")
    assert Api().get_added_game_files(game_id) == EMPTY
    gone = add_game("Gone", str(library / "Gone" / "Game.exe"))
    assert Api().get_added_game_files(gone) == EMPTY


def test_added_changed_and_nothing_on_disk_changes(game):
    api = Api()
    game_id, root = game
    assert api.get_added_game_files(game_id) == EMPTY
    _write(root, "tl/german.rpy", "hallo")
    _write(root, "data/a.dat", "changed")
    before = _tree(root)
    assert api.get_added_game_files(str(game_id), None) == {
        **EMPTY,
        "count": 1,
        "size": 5,
        "files": ["tl/german.rpy"],
        "changed_count": 1,
        "changed": ["data/a.dat"],
    }
    assert _tree(root) == before


def test_the_lists_hold_at_most_200_paths(game):
    game_id, root = game
    for number in range(230):
        _write(root, f"tl/{number:03}.rpy")
    result = Api().get_added_game_files(game_id)
    assert (result["count"], result["size"], len(result["files"])) == (230, 230, 200)


def test_no_list(game):
    game_id, root = game
    os.remove(af.list_path(str(root)))
    _write(root, "tl/german.rpy")
    assert Api().get_added_game_files(game_id) == {**EMPTY, "status": "no_list"}


def test_a_check_that_takes_too_long(game, monkeypatch):
    game_id, _root = game
    monkeypatch.setattr(af, "CHECK_SECONDS", -1.0)
    assert Api().get_added_game_files(game_id) == {
        **EMPTY,
        "status": "unavailable",
        "timed_out": True,
    }


def test_a_folder_that_cannot_be_read(game, monkeypatch, caplog):
    game_id, root = game

    def broken(*_args, **_kwargs):
        raise OSError(5, "Input/output error", str(root / "secret-name"))

    monkeypatch.setattr(af, "scan_files", broken)
    result = Api().get_added_game_files(game_id)
    assert result == {**EMPTY, "status": "unavailable"}
    assert "secret-name" not in caplog.text


def test_an_ordinary_launch_target_cannot_keep_files(game, library):
    game_id, _root = game
    other = library / "Tool"
    target = add_game_launch_target(game_id, "Tool", _install(other))
    _write(other, "mine.txt")
    assert Api().get_added_game_files(game_id, target["id"]) == {
        **EMPTY,
        "can_keep": False,
        "not_kept_count": 1,
        "not_kept": ["mine.txt"],
    }


def test_a_part_keeps_its_own_files(game, library):
    game_id, root = game
    _write(root, "default.txt")
    folder = library / "Title" / "Season 2"
    target = add_game_launch_target(
        game_id,
        "Season 2",
        _install(folder),
        install_root=str(folder),
        version_kind="part",
    )
    _write(folder, "part.txt")
    result = Api().get_added_game_files(game_id, target["id"])
    assert result["can_keep"] is True and result["files"] == ["part.txt"]
    assert len(list_game_launch_targets(game_id)) == 1


def test_the_saves_folder_of_the_game_does_not_count(game):
    game_id, root = game
    _write(root, "userdata/slot1.dat")
    _ = update_game(game_id, {"save_path_override": str(root / "userdata")})
    assert Api().get_added_game_files(game_id) == EMPTY


@pytest.mark.parametrize(
    ("value", "kept"),
    [("missing", 1), (None, 1), ("no", 1), (0, 1), (True, 1), (False, 0)],
)
def test_only_false_turns_keeping_off(game, library, tmp_path, value, kept):
    game_id, root = game
    _write(root, "tl/german.rpy")
    archive = tmp_path / "Title-0.9.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        for rel, text in FILES.items():
            handle.writestr(rel, text)
    options = {
        "archive_path": str(archive),
        "game_id": game_id,
        "title": "Title",
        "version": "0.9",
        "library_folder": str(library),
        "old_version": "remove",
    }
    if value != "missing":
        options["keep_added_files"] = value
    result = Api().install_archive(options)
    assert result["success"] is True, result
    assert result["added_files_kept"] == kept
    assert result["added_files_mod"] == ("Added files from 0.8" if kept else "")
    assert result["added_files_error"] == ""
    assert result["removed_old"] is True
    row = get_game(game_id)
    assert row is not None
    assert gm.has_mod_state(os.path.dirname(str(row["exe_path"]))) is bool(kept)

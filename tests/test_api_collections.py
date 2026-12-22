# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
import json

import pytest

from core.api import Api
from core.database import (
    add_game,
    get_library_filter_presets,
    get_new_game_collection,
    get_setting,
    init_db,
    update_setting,
)
from api_patching import patch_api_name


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    db_file = tmp_path / "test_wlib_api_collections.db"
    monkeypatch.setattr("core.database.DB_PATH", str(db_file))
    init_db()
    # pytest removes tmp_path; deleting the file here races with background
    # threads that still hold it open, which Windows refuses.
    yield


@pytest.fixture(autouse=True)
def _linux_api_by_default(monkeypatch):
    patch_api_name(monkeypatch, "is_linux", lambda: True)
    patch_api_name(monkeypatch, "is_windows", lambda: False)


def test_collection_api_methods():
    api = Api()
    game_id = add_game("Collected", "/tmp/collected.exe")
    other_id = add_game("Uncollected", "/tmp/other.exe")
    assert game_id is not None
    assert other_id is not None

    result = api.create_collection("Backlog", game_id=game_id)
    assert result["success"] is True
    assert result["collections"] == ["Backlog"]
    assert api.get_collections() == ["Backlog"]

    # Refusals carry {"success": False, "error": ...}.
    duplicate = api.create_collection("backlog")
    assert duplicate["success"] is False
    assert "already exists" in str(duplicate["error"])
    reserved = api.create_collection("All")
    assert reserved["success"] is False
    assert "reserved" in str(reserved["error"])
    missing_game = api.create_collection("With game", game_id=999999)
    assert missing_game["success"] is False

    renamed = api.rename_collection("Backlog", "To play")
    assert renamed["success"] is True
    assert renamed["collections"] == ["To play"]

    result = api.set_game_collections(game_id, ["to play"])
    assert result["success"] is True
    assert result["collections"] == ["To play"]
    unknown = api.set_game_collections(game_id, ["Ghost"])
    assert unknown["success"] is False

    result = api.create_collection("Zed")
    assert result["success"] is True
    reordered = api.reorder_collections(["Zed", "To play"])
    assert reordered["success"] is True
    assert reordered["collections"] == ["Zed", "To play"]
    bad_order = api.reorder_collections(["Zed"])
    assert bad_order["success"] is False

    deleted = api.delete_collection("To play")
    assert deleted["success"] is True
    assert deleted["collections"] == ["Zed"]
    assert api.delete_collection("To play")["success"] is False

    # Games expose collections as a decoded list[str].
    _ = api.set_game_collections(game_id, ["Zed"])
    games = {game["title"]: game for game in api.get_games()}
    assert games["Collected"]["collections"] == ["Zed"]
    assert games["Uncollected"]["collections"] == []


def test_collections_and_presets_in_settings_payload():
    api = Api()
    _ = api.create_collection("Backlog")
    saved = api.save_library_filter_presets(
        [
            {
                "name": "Ren'Py now",
                "filterCollection": "Favorites",
                "filterStatuses": ["Playing"],
                "filterInstallState": "installed",
                "filterEngines": ["Ren'Py"],
                "filterTags": ["dating-sim"],
                "sortBy": "rating",
                "sortDir": "desc",
            }
        ]
    )
    assert saved["success"] is True

    settings = api.get_settings()
    assert settings["collections"] == ["Backlog"]
    assert [preset["name"] for preset in settings["library_filter_presets"]] == [
        "Ren'Py now"
    ]
    assert get_setting("library_filter_presets") is not None


def test_save_library_filter_presets_validates_entries():
    api = Api()
    assert api.save_library_filter_presets("nope")["success"] is False
    assert api.save_library_filter_presets(["corrupt"])["success"] is False
    assert api.save_library_filter_presets([{"name": ""}])["success"] is False
    assert api.save_library_filter_presets([{"name": "x" * 41}])["success"] is False
    assert (
        api.save_library_filter_presets([{"name": "A"}, {"name": "a"}])["success"]
        is False
    )
    reserved = api.save_library_filter_presets([{"name": "All"}])
    assert reserved["success"] is False
    assert "reserved" in str(reserved["error"])
    assert api.save_library_filter_presets([{"name": "all"}])["success"] is False
    assert get_library_filter_presets() == []


def test_collection_and_preset_names_share_one_namespace():
    api = Api()
    assert api.create_collection("Backlog")["success"] is True
    assert api.save_library_filter_presets([{"name": "Ren'Py now"}])["success"] is True

    # Creating or renaming a manual collection to a smart collection's name fails.
    create_clash = api.create_collection("ren'py now")
    assert create_clash["success"] is False
    assert create_clash["error"] == "A collection named 'ren'py now' already exists"

    rename_clash = api.rename_collection("Backlog", "REN'PY NOW")
    assert rename_clash["success"] is False
    assert rename_clash["error"] == "A collection named 'REN'PY NOW' already exists"

    # Creating a new smart collection with a manual collection's name fails.
    preset_clash = api.save_library_filter_presets(
        [{"name": "Ren'Py now"}, {"name": "backlog"}]
    )
    assert preset_clash["success"] is False
    assert preset_clash["error"] == "A collection named 'backlog' already exists"

    # Renaming an existing smart collection into a manual collection's name fails.
    preset_rename_clash = api.save_library_filter_presets([{"name": "Backlog"}])
    assert preset_rename_clash["success"] is False
    assert preset_rename_clash["error"] == "A collection named 'Backlog' already exists"
    assert [p["name"] for p in get_library_filter_presets()] == ["Ren'Py now"]

    # A clash that arrived from sync or an older backup stays savable on reorder.
    update_setting(
        "library_filter_presets",
        json.dumps([{"name": "Backlog"}, {"name": "Ren'Py now"}]),
    )
    reordered = api.save_library_filter_presets(
        [{"name": "Ren'Py now"}, {"name": "Backlog"}]
    )
    assert reordered["success"] is True
    assert [p["name"] for p in get_library_filter_presets()] == [
        "Ren'Py now",
        "Backlog",
    ]

    # Renaming the clashing smart collection away resolves the clash.
    resolved = api.save_library_filter_presets(
        [{"name": "Ren'Py now"}, {"name": "Backlog rules"}]
    )
    assert resolved["success"] is True
    assert [p["name"] for p in get_library_filter_presets()] == [
        "Ren'Py now",
        "Backlog rules",
    ]


def test_check_path_kinds(tmp_path, monkeypatch):
    api = Api()
    game_file = tmp_path / "Game.exe"
    game_file.write_bytes(b"game")
    folder = tmp_path / "folder"
    folder.mkdir()
    missing_file = tmp_path / "missing.exe"
    export_destination = folder / "wlib-export.json"

    assert api.check_path(str(game_file), "file") == {"ok": True, "reason": ""}
    assert api.check_path(str(missing_file), "file") == {
        "ok": False,
        "reason": "File not found",
    }
    # A folder given where a file is expected.
    assert api.check_path(str(folder), "file") == {
        "ok": False,
        "reason": "Expected a file",
    }

    assert api.check_path(str(folder), "dir") == {"ok": True, "reason": ""}
    assert api.check_path(str(missing_file), "dir") == {
        "ok": False,
        "reason": "Folder not found",
    }
    assert api.check_path(str(game_file), "dir") == {
        "ok": False,
        "reason": "Expected a folder",
    }

    # An export file that does not exist yet inside an existing folder is fine.
    assert api.check_path(str(export_destination), "parent") == {
        "ok": True,
        "reason": "",
    }
    assert api.check_path(str(folder / "missing" / "out.json"), "parent") == {
        "ok": False,
        "reason": "Folder not found",
    }
    assert api.check_path(str(folder), "parent") == {
        "ok": False,
        "reason": "Expected a file",
    }

    # Runner: a command name found through PATH.
    import shutil

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/wine")
    assert api.check_path("wine", "runner") == {"ok": True, "reason": ""}
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    assert api.check_path("wine", "runner") == {
        "ok": False,
        "reason": "Command not found on PATH",
    }
    assert api.check_path(str(game_file), "runner") == {"ok": True, "reason": ""}
    assert api.check_path(str(missing_file), "runner") == {
        "ok": False,
        "reason": "File not found",
    }

    # Tilde expansion and empty values.
    assert api.check_path("~/definitely-not-here", "file") == {
        "ok": False,
        "reason": "File not found",
    }
    assert api.check_path("", "file") == {"ok": False, "reason": "Enter a path"}
    assert api.check_path("   ", "dir") == {"ok": False, "reason": "Enter a path"}
    assert api.check_path("/tmp/x", "bogus")["success"] is False


def test_backup_settings_group_round_trips_collection_list():
    from core.library_backup import _get_settings_payload

    update_setting("collections", json.dumps(["Backlog", "Best of"]))
    payload = _get_settings_payload(("collections",))
    assert payload == {"collections": json.dumps(["Backlog", "Best of"])}


def _choose_new_game_collection(api: Api, *names: str) -> None:
    """Create the collections and choose the first one for new games."""
    for name in names:
        assert api.create_collection(name)["success"] is True
    assert api.save_settings({"new_game_collection": names[0]})["success"] is True


def test_the_new_game_collection_follows_rename_and_delete():
    api = Api()
    _choose_new_game_collection(api, "Inbox", "Backlog")
    assert get_new_game_collection() == "Inbox"

    # A change of letter case only, then a new name.
    for name in ("INBOX", "New"):
        assert api.rename_collection(get_new_game_collection(), name)["success"]
        assert get_setting("new_game_collection") == name
        assert api.get_settings()["new_game_collection"] == name
    assert api.rename_collection("Backlog", "Later")["success"] is True
    assert api.delete_collection("Later")["success"] is True
    assert get_new_game_collection() == "New"

    assert api.delete_collection("new")["success"] is True
    assert get_setting("new_game_collection") == ""
    assert api.get_settings()["new_game_collection"] == ""


def test_a_leftover_new_game_collection_counts_as_none():
    api = Api()
    _choose_new_game_collection(api, "Inbox")
    # What a sync with an older wLib leaves: the list changed, the choice did not.
    update_setting("collections", json.dumps(["Backlog"]))
    assert get_new_game_collection() == ""
    assert api.get_settings()["new_game_collection"] == ""
    game_id = add_game("Later", "")
    games = {game["id"]: game for game in api.get_games()}
    assert games[game_id]["collections"] == []


def test_saving_the_new_game_collection():
    api = Api()
    assert api.get_settings()["new_game_collection"] == ""
    _choose_new_game_collection(api, "Inbox", "Backlog")
    # Stored with the letter case of the list.
    assert api.save_settings({"new_game_collection": " backLOG "})["success"] is True
    assert get_setting("new_game_collection") == "Backlog"
    # A save of something else leaves the choice alone.
    assert api.save_settings({"enable_logging": True})["success"] is True
    assert get_setting("new_game_collection") == "Backlog"
    assert api.save_settings({"new_game_collection": ""})["success"] is True
    assert get_setting("new_game_collection") == ""


@pytest.mark.parametrize("bad", ["Ghost", "Ren'Py now", 5, None, ["Inbox"]])
def test_an_invalid_new_game_collection_writes_nothing(bad):
    api = Api()
    _choose_new_game_collection(api, "Inbox")
    # A smart collection is a saved filter, not a collection games can join.
    assert api.save_library_filter_presets([{"name": "Ren'Py now"}])["success"]
    before = get_setting("enable_logging")
    result = api.save_settings({"enable_logging": True, "new_game_collection": bad})
    assert result["success"] is False
    assert result["field"] == "new_game_collection"
    assert get_setting("new_game_collection") == "Inbox"
    assert get_setting("enable_logging") == before

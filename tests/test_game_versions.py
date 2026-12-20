# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for make_version_default: pointer swap, Undo, relocation, and busy refusals."""

from __future__ import annotations

import json
import os

from core import database
from core.api import Api
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)
from core.versions import has_update


def _setup_api(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    database.init_db()
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    library = tmp_path / "Library"
    library.mkdir()
    database.update_setting("library_folders", json.dumps([str(library)]))
    database.update_setting("library_folder", str(library))
    database.update_setting("library_folder_pattern", "{title}/{version}")
    return Api(), library


def _make_build(library, title: str, folder: str, files: dict[str, bytes]):
    root = library / title / folder
    root.mkdir(parents=True, exist_ok=True)
    for rel, data in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


def test_make_version_default_rollback_undo_and_relocation(
    tmp_path, monkeypatch, posted_events
):
    api, library = _setup_api(tmp_path, monkeypatch)
    api.window = object()
    steam_syncs: list[bool] = []
    monkeypatch.setattr(api, "_schedule_steam_sync", lambda: steam_syncs.append(True))

    v08_root = _make_build(
        library,
        "Eternum",
        "0.8",
        {"Game.exe": b"0.8", "Config.exe": b"cfg08"},
    )
    v09_root = _make_build(
        library,
        "Eternum",
        "0.9",
        {"Game.exe": b"0.9", "Config.exe": b"cfg09"},
    )
    gid = database.add_game(
        "Eternum", str(v09_root / "Game.exe"), version="0.9", developer="Dev"
    )
    assert gid is not None
    database.update_game(
        gid,
        {
            "latest_version": "0.9",
            "skipped_version": "0.9.1",
            "finished_version": "0.8",
        },
    )
    kept = database.add_game_launch_target(
        gid,
        "v0.8",
        str(v08_root / "Game.exe"),
        version="0.8",
        install_root=str(v08_root),
        version_kind="kept",
    )
    cfg = database.add_game_launch_target(gid, "Config", str(v09_root / "Config.exe"))

    # Roll back from 0.9 to kept v0.8.
    res = api.make_version_default(gid, kept["id"])
    assert res["success"] is True, res
    assert res["relocated_targets"] == 1
    assert len(steam_syncs) == 1
    assert any(
        name == "wlib-refresh-library" and detail == {"game_id": gid}
        for name, detail in posted_events
    )

    game = database.get_game(gid)
    assert game is not None
    assert game["exe_path"] == str(v08_root / "Game.exe")
    assert game["version"] == "0.8"
    # Automatic target name ("v0.8") becomes empty default_target_label.
    assert game["default_target_label"] == ""
    # Latest, skipped and finished versions are completely unchanged.
    assert game["latest_version"] == "0.9"
    assert game["skipped_version"] == "0.9.1"
    assert game["finished_version"] == "0.8"
    # Game shows the update to 0.9 again.
    assert has_update(str(game["version"]), str(game["latest_version"])) is True

    swapped = database.get_game_launch_target(kept["id"])
    assert swapped is not None
    assert swapped["label"] == "v0.9"
    assert swapped["version"] == "0.9"
    assert swapped["exe_path"] == str(v09_root / "Game.exe")
    assert swapped["install_root"] == str(v09_root)
    assert swapped["version_kind"] == "kept"

    # Ordinary target relocated to 0.8 folder.
    cfg_after = database.get_game_launch_target(cfg["id"])
    assert cfg_after is not None
    assert cfg_after["exe_path"] == str(v08_root / "Config.exe")

    # Files on disk were never moved or deleted.
    assert (v08_root / "Game.exe").read_bytes() == b"0.8"
    assert (v09_root / "Game.exe").read_bytes() == b"0.9"

    # Undo: calling make_version_default on the same target restores original state.
    undo = api.make_version_default(gid, kept["id"])
    assert undo["success"] is True
    game_undo = database.get_game(gid)
    assert game_undo is not None
    assert game_undo["exe_path"] == str(v09_root / "Game.exe")
    assert game_undo["version"] == "0.9"
    assert game_undo["default_target_label"] == ""
    assert game_undo["latest_version"] == "0.9"
    assert game_undo["skipped_version"] == "0.9.1"
    assert game_undo["finished_version"] == "0.8"

    target_undo = database.get_game_launch_target(kept["id"])
    assert target_undo is not None
    assert target_undo["label"] == "v0.8"
    assert target_undo["version"] == "0.8"
    assert target_undo["exe_path"] == str(v08_root / "Game.exe")
    assert target_undo["install_root"] == str(v08_root)
    assert target_undo["version_kind"] == "kept"

    cfg_undo = database.get_game_launch_target(cfg["id"])
    assert cfg_undo is not None
    assert cfg_undo["exe_path"] == str(v09_root / "Config.exe")


def test_make_version_default_installed_build_preserves_name_and_kind(
    tmp_path, monkeypatch
):
    api, library = _setup_api(tmp_path, monkeypatch)
    en_root = _make_build(library, "BuildGame", "0.9", {"Game.exe": b"en"})
    jp_root = _make_build(library, "BuildGame", "jp", {"Game.exe": b"jp"})

    gid = database.add_game("BuildGame", str(en_root / "Game.exe"), version="0.9")
    assert gid is not None
    jp = database.add_game_launch_target(
        gid,
        "Japanese",
        str(jp_root / "Game.exe"),
        version="1.2",
        install_root=str(jp_root),
        version_kind="installed",
    )

    res = api.make_version_default(gid, jp["id"])
    assert res["success"] is True
    game = database.get_game(gid)
    assert game is not None
    assert game["default_target_label"] == "Japanese"
    assert game["version"] == "1.2"
    assert game["exe_path"] == str(jp_root / "Game.exe")

    old_default = database.get_game_launch_target(jp["id"])
    assert old_default is not None
    assert old_default["label"] == "v0.9"
    assert old_default["version"] == "0.9"
    assert old_default["version_kind"] == "installed"
    assert old_default["exe_path"] == str(en_root / "Game.exe")

    # Undo puts "Japanese" back on the target and clears default_target_label.
    undo = api.make_version_default(gid, jp["id"])
    assert undo["success"] is True
    game_after = database.get_game(gid)
    assert game_after is not None
    assert game_after["default_target_label"] == ""
    assert game_after["version"] == "0.9"
    jp_after = database.get_game_launch_target(jp["id"])
    assert jp_after is not None
    assert jp_after["label"] == "Japanese"
    assert jp_after["version"] == "1.2"
    assert jp_after["version_kind"] == "installed"


def test_make_version_default_refuses_when_running_busy_or_invalid(
    tmp_path, monkeypatch
):
    api, library = _setup_api(tmp_path, monkeypatch)
    v1_root = _make_build(library, "BusyGame", "1.0", {"Game.exe": b"1"})
    v2_root = _make_build(library, "BusyGame", "2.0", {"Game.exe": b"2"})

    gid = database.add_game("BusyGame", str(v2_root / "Game.exe"), version="2.0")
    assert gid is not None
    kept = database.add_game_launch_target(
        gid,
        "v1.0",
        str(v1_root / "Game.exe"),
        version="1.0",
        install_root=str(v1_root),
        version_kind="kept",
    )
    ordinary = database.add_game_launch_target(gid, "Manual", str(v2_root / "Game.exe"))

    # Non-version target refused.
    non_ver = api.make_version_default(gid, ordinary["id"])
    assert non_ver["success"] is False
    assert non_ver["error_code"] == "not_a_version_target"

    # Running game refused.
    with monkeypatch.context() as mp:
        mp.setattr(api.launcher, "get_running_games", lambda: [gid])
        running = api.make_version_default(gid, kept["id"])
    assert running["success"] is False
    assert running["error_code"] == "game_running"
    assert "Close the game" in str(running["error"])

    # Busy reasons refused (install, move/uninstall/mod change, mod tool, save restore).
    busy_cases = [
        "This game is being updated. Wait for the install to finish.",
        "This game is being moved. Wait for the move to finish.",
        "This game is being uninstalled.",
        "Mods are being changed for this game. Wait for it to finish.",
        "A mod tool is changing this game's files. Wait for it to finish.",
        "Saves are being restored for this game. Wait for it to finish.",
    ]
    for reason in busy_cases:
        with monkeypatch.context() as mp:
            mp.setattr(api, "_game_busy_reason", lambda _gid, r=reason: r)
            blocked = api.make_version_default(gid, kept["id"])
        assert blocked["success"] is False
        assert blocked["error"] == reason
        assert blocked["error_code"] == "game_busy"

    # Nothing changed on the game or target after all refusals.
    assert database.get_game(gid)["exe_path"] == str(v2_root / "Game.exe")
    assert database.get_game_launch_target(kept["id"])["exe_path"] == str(
        v1_root / "Game.exe"
    )
    assert os.path.isfile(v1_root / "Game.exe")
    assert os.path.isfile(v2_root / "Game.exe")

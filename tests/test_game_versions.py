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


def test_trial_columns_migration_is_additive_and_idempotent(tmp_path):
    database.init_db()
    gid = database.add_game(
        "OldLibGame", str(tmp_path / "0.9" / "Game.exe"), version="0.9"
    )
    assert gid is not None

    # Simulate an older library whose game_launch_targets lacks trial_root/trial_seconds.
    with database.get_connection() as conn:
        conn.execute("DROP TABLE game_launch_targets")
        conn.execute(
            """
            CREATE TABLE game_launch_targets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                game_id INTEGER NOT NULL,
                label TEXT NOT NULL,
                exe_path TEXT NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 0,
                version TEXT NOT NULL DEFAULT '',
                install_root TEXT NOT NULL DEFAULT '',
                version_kind TEXT NOT NULL DEFAULT '',
                created_at TIMESTAMP,
                updated_at TIMESTAMP,
                FOREIGN KEY(game_id) REFERENCES games(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            "INSERT INTO game_launch_targets (game_id, label, exe_path, sort_order, version, install_root, version_kind) VALUES (?, ?, ?, 0, ?, ?, ?)",
            (
                gid,
                "v0.8",
                str(tmp_path / "0.8" / "Game.exe"),
                "0.8",
                str(tmp_path / "0.8"),
                "kept",
            ),
        )
        conn.commit()

    database.init_db()
    targets_first = database.list_game_launch_targets(gid)
    assert len(targets_first) == 1
    assert targets_first[0]["trial_root"] == ""
    assert targets_first[0]["trial_seconds"] == 0

    # Running migration twice changes nothing.
    database.init_db()
    targets_second = database.list_game_launch_targets(gid)
    assert targets_second == targets_first


def test_update_trial_resolution_states_and_zero_path_check_when_absent(
    tmp_path, monkeypatch
):
    database.init_db()
    v08_root = tmp_path / "Game" / "0.8"
    v09_root = tmp_path / "Game" / "0.9"
    (v09_root / "bin").mkdir(parents=True)
    v08_root.mkdir(parents=True)
    v08_exe = v08_root / "Game.exe"
    v09_exe = v09_root / "Game.exe"
    v09_alt = v09_root / "bin" / "GameAlt.exe"
    for p in (v08_exe, v09_exe, v09_alt):
        p.write_bytes(b"exe")

    gid = database.add_game("TrialGame", str(v09_exe), version="0.9")
    plain_gid = database.add_game("PlainGame", str(v08_exe), version="0.8")
    assert gid is not None and plain_gid is not None

    # Plain game without trial_root: getting records must not invoke _resolved_path.
    database.add_game_launch_target(
        plain_gid,
        "v0.7",
        str(v08_exe),
        version="0.7",
        install_root=str(v08_root),
        version_kind="kept",
    )
    resolved_calls: list[str] = []
    real_resolved = database._resolved_path

    def spy_resolved(path: str) -> str:
        resolved_calls.append(path)
        return real_resolved(path)

    with monkeypatch.context() as mp:
        mp.setattr(database, "_resolved_path", spy_resolved)
        records = database.get_games_by_ids([plain_gid])
    assert records[0]["update_trial"] is None
    assert resolved_calls == []

    # Open trial question on kept target.
    kept = database.add_game_launch_target(
        gid,
        "v0.8",
        str(v08_exe),
        version="0.8",
        install_root=str(v08_root),
        version_kind="kept",
        trial_root=str(v09_root),
        trial_seconds=120,
    )
    game_rec = database.get_games_by_ids([gid])[0]
    assert game_rec["update_trial"] == {
        "target_id": kept["id"],
        "version": "0.9",
        "old_version": "0.8",
        "old_label": "v0.8",
    }

    # Executable changed to another file inside the trial folder: still open.
    database.update_game(gid, {"exe_path": str(v09_alt)})
    assert database.get_games_by_ids([gid])[0]["update_trial"] == {
        "target_id": kept["id"],
        "version": "0.9",
        "old_version": "0.8",
        "old_label": "v0.8",
    }

    # Paused when default executable is outside the trial folder.
    database.update_game(gid, {"exe_path": str(v08_exe)})
    assert database.get_games_by_ids([gid])[0]["update_trial"] is None

    # No executable: not open.
    database.update_game(gid, {"exe_path": ""})
    assert database.get_games_by_ids([gid])[0]["update_trial"] is None

    # Linked folder (symlink) pointing to trial_root matches.
    if hasattr(os, "symlink"):
        link_root = tmp_path / "GameLink"
        try:
            os.symlink(v09_root, link_root, target_is_directory=True)
        except OSError:
            link_root = None
        if link_root is not None:
            database.update_game(gid, {"exe_path": str(link_root / "Game.exe")})
            assert database.get_games_by_ids([gid])[0]["update_trial"] == {
                "target_id": kept["id"],
                "version": "0.9",
                "old_version": "0.8",
                "old_label": "v0.8",
            }


def test_close_update_trial_and_rollback_undo_uninstall_lifecycle(
    tmp_path, monkeypatch, posted_events
):
    api, library = _setup_api(tmp_path, monkeypatch)
    api.window = object()
    monkeypatch.setattr(api, "_schedule_steam_sync", lambda: None)

    v08_root = _make_build(library, "Lifecycle", "0.8", {"Game.exe": b"0.8"})
    v09_root = _make_build(library, "Lifecycle", "0.9", {"Game.exe": b"0.9"})
    other_root = _make_build(library, "Other", "1.0", {"Game.exe": b"1.0"})

    gid = database.add_game("Lifecycle", str(v09_root / "Game.exe"), version="0.9")
    other_gid = database.add_game("Other", str(other_root / "Game.exe"), version="1.0")
    assert gid is not None and other_gid is not None

    kept = database.add_game_launch_target(
        gid,
        "v0.8",
        str(v08_root / "Game.exe"),
        version="0.8",
        install_root=str(v08_root),
        version_kind="kept",
        trial_root=str(v09_root),
        trial_seconds=180,
    )

    # Make default pauses the question; response game payload reflects null update_trial.
    back = api.make_version_default(gid, kept["id"])
    assert back["success"] is True
    assert back["game"]["update_trial"] is None
    assert database.get_games_by_ids([gid])[0]["update_trial"] is None

    # Undo (same swap again) opens the question again.
    undo = api.make_version_default(gid, kept["id"])
    assert undo["success"] is True
    assert undo["game"]["update_trial"] == {
        "target_id": kept["id"],
        "version": "0.9",
        "old_version": "0.8",
        "old_label": "v0.8",
    }
    assert (
        database.get_games_by_ids([gid])[0]["update_trial"]
        == undo["game"]["update_trial"]
    )

    # close_update_trial refuses invalid or mismatched game/target IDs.
    assert api.close_update_trial("bad", kept["id"])["success"] is False
    assert api.close_update_trial(gid, "bad")["success"] is False
    assert api.close_update_trial(999999, kept["id"])["error_code"] == "game_not_found"
    assert (
        api.close_update_trial(other_gid, kept["id"])["error_code"]
        == "target_not_found"
    )
    assert api.close_update_trial(gid, 999999)["error_code"] == "target_not_found"
    # Question is still open after refusals.
    assert database.get_games_by_ids([gid])[0]["update_trial"] is not None

    # close_update_trial clears the question without touching versions or files.
    posted_events.clear()
    closed = api.close_update_trial(gid, kept["id"])
    assert closed["success"] is True
    assert closed["target"]["trial_root"] == ""
    assert closed["target"]["trial_seconds"] == 0
    assert closed["target"]["version_kind"] == "kept"
    assert database.get_games_by_ids([gid])[0]["update_trial"] is None
    assert database.get_game(gid)["exe_path"] == str(v09_root / "Game.exe")
    assert os.path.isfile(v08_root / "Game.exe")
    assert any(
        name == "wlib-refresh-library" and detail == {"game_id": gid}
        for name, detail in posted_events
    )

    # Re-open a trial in its own folder and verify uninstalling the kept version removes the folder and question.
    v07_root = _make_build(library, "Lifecycle", "0.7", {"Game.exe": b"0.7"})
    kept2 = database.add_game_launch_target(
        gid,
        "v0.7",
        str(v07_root / "Game.exe"),
        version="0.7",
        install_root=str(v07_root),
        version_kind="kept",
        trial_root=str(v09_root),
        trial_seconds=40,
    )
    assert database.get_games_by_ids([gid])[0]["update_trial"] is not None
    uninstall_res = api.uninstall_games([gid], {"target_id": kept2["id"]})
    assert uninstall_res["success"] is True, uninstall_res
    assert not v07_root.exists()
    assert database.get_game_launch_target(kept2["id"]) is None
    assert database.get_games_by_ids([gid])[0]["update_trial"] is None

# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for make_version_default: pointer swap, Undo, relocation, and busy refusals."""

from __future__ import annotations

import json
import os
import sqlite3

import pytest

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


# ── Parts: the database rules of games.version and games.default_part ──


def _seasons(tmp_path, *, default_version="S3 v0.19", latest="S3 v0.19"):
    """A game with default "Season 3" that holds the installed release."""
    database.init_db()
    gid = database.add_game(
        "Projekt", str(tmp_path / "S3" / "Game.sh"), version=default_version
    )
    assert gid is not None
    database.update_game(
        gid, {"latest_version": latest, "default_target_label": "Season 3"}
    )
    return gid


def _row(gid):
    game = database.get_game(gid)
    assert game is not None
    return game["version"], database.default_part_version(game)


def _part(gid, tmp_path, name, version="", **kwargs):
    root = tmp_path / name
    return database.add_game_part(
        gid,
        label=name,
        exe_path=str(root / "Game.sh"),
        version=version,
        install_root=str(root),
        default_root=str(tmp_path / "S3"),
        **kwargs,
    )


def test_part_add_current_part_as_default(tmp_path):
    gid = _seasons(tmp_path, default_version="S3 v0.24", latest="S4 v0.25")
    database.update_game(gid, {"skipped_version": "S4 v0.25"})
    row = _part(
        gid, tmp_path, "Season 4", "S4 v0.25", make_default=True, is_release=True
    )
    assert _row(gid) == ("S4 v0.25", None)
    game = database.get_game(gid)
    assert game["default_target_label"] == "Season 4"
    assert game["exe_path"] == str(tmp_path / "Season 4" / "Game.sh")
    assert game["skipped_version"] == ""
    # The old default is a part with its own files and version.
    assert (row["label"], row["version_kind"], row["version"]) == (
        "Season 3",
        "part",
        "S3 v0.24",
    )
    assert row["exe_path"] == str(tmp_path / "S3" / "Game.sh")
    assert row["install_root"] == str(tmp_path / "S3")


def test_part_add_current_part_without_play(tmp_path):
    gid = _seasons(tmp_path, default_version="S3 v0.24", latest="S4 v0.25")
    _part(gid, tmp_path, "Season 4", "S4 v0.25", is_release=True)
    assert _row(gid) == ("S4 v0.25", "S3 v0.24")
    assert database.default_target_version(database.get_game(gid)) == "S3 v0.24"


def test_part_add_older_part(tmp_path):
    gid = _seasons(tmp_path)
    _part(gid, tmp_path, "Season 1")
    assert _row(gid) == ("S3 v0.19", None)
    # An older part that Play starts keeps the installed release.
    _part(gid, tmp_path, "Season 2", "S2 v0.14", make_default=True)
    assert _row(gid) == ("S3 v0.19", "S2 v0.14")
    game = database.get_games_by_ids([gid])[0]
    assert game["default_target_version"] == "S2 v0.14"
    assert has_update(game["version"], game["latest_version"]) is False


def test_part_names_an_unnamed_default(tmp_path):
    gid = _seasons(tmp_path)
    database.update_game(gid, {"default_target_label": ""})
    _part(gid, tmp_path, "Season 1", default_label="Season 3")
    assert database.get_game(gid)["default_target_label"] == "Season 3"


def test_part_add_changes_nothing_on_a_failure(tmp_path):
    gid = _seasons(tmp_path)
    before = database.get_game(gid)
    # The last write of the transaction fails.
    with database.get_connection() as conn:
        conn.execute(
            "CREATE TRIGGER refuse BEFORE UPDATE ON games BEGIN SELECT RAISE(ABORT, 'refused'); END"
        )
        conn.commit()
    with pytest.raises(sqlite3.Error):
        _part(gid, tmp_path, "Season 4", "S4", make_default=True, is_release=True)
    with pytest.raises(sqlite3.Error):
        _part(gid, tmp_path, "Season 4", "S4", is_release=True)
    assert database.get_game(gid) == before
    assert database.list_game_launch_targets(gid) == []


def test_part_removed_newest_settles_the_installed_version(tmp_path):
    gid = _seasons(tmp_path)
    _part(gid, tmp_path, "Season 1", "0.7", make_default=True)
    newest = database.list_game_launch_targets(gid)[0]
    assert newest["label"] == "Season 3"
    assert database.delete_game_launch_target(newest["id"]) is True
    assert _row(gid) == ("0.7", None)
    assert has_update("0.7", "S3 v0.19") is True


def test_part_unmarked_newest_settles_to_an_empty_version(tmp_path):
    gid = _seasons(tmp_path)
    _part(gid, tmp_path, "Season 1", make_default=True)
    newest = database.list_game_launch_targets(gid)[0]
    database.update_game_launch_target(
        newest["id"], {"version_kind": "", "version": "", "install_root": ""}
    )
    assert _row(gid) == ("", None)


def test_part_removed_older_keeps_the_installed_version(tmp_path):
    gid = _seasons(tmp_path)
    older = _part(gid, tmp_path, "Season 1", "0.7")
    database.delete_game_launch_target(older["id"])
    assert _row(gid) == ("S3 v0.19", None)
    # Another target still has the release.
    _part(gid, tmp_path, "Season 2", "0.9", make_default=True)
    twin = database.add_game_launch_target(
        gid, "Copy", str(tmp_path / "copy.sh"), version="S3 v0.19", version_kind="part"
    )
    database.delete_game_launch_target(twin["id"])
    assert _row(gid) == ("S3 v0.19", "0.9")


def test_part_version_edit_keeps_the_release_in_step(tmp_path):
    gid = _seasons(tmp_path)
    _part(gid, tmp_path, "Season 1", "0.7", make_default=True)
    newest = database.list_game_launch_targets(gid)[0]
    database.update_game_launch_target(newest["id"], {"version": "S3 v0.20"})
    assert _row(gid) == ("S3 v0.20", "0.7")


def test_part_default_version_is_ignored_for_another_executable(tmp_path):
    gid = _seasons(tmp_path)
    _part(gid, tmp_path, "Season 1", "0.7", make_default=True)
    database.update_game(gid, {"exe_path": str(tmp_path / "other.sh")})
    game = database.get_game(gid)
    assert database.default_part_version(game) is None
    assert database.default_target_version(game) == "S3 v0.19"


def test_part_uninstall_of_the_whole_game_keeps_the_version(tmp_path):
    gid = _seasons(tmp_path)
    _part(gid, tmp_path, "Season 1", "0.7", make_default=True)
    database.clear_game_install(gid)
    game = database.get_game(gid)
    assert (game["version"], game["default_part"]) == ("S3 v0.19", "")


def test_part_move_keeps_the_default_version(tmp_path):
    gid = _seasons(tmp_path)
    _part(gid, tmp_path, "Season 1", "0.7", make_default=True)
    database.repoint_game_paths(
        gid, str(tmp_path / "Season 1"), str(tmp_path / "moved")
    )
    game = database.get_game(gid)
    assert game["exe_path"] == str(tmp_path / "moved" / "Game.sh")
    assert database.default_part_version(game) == "0.7"


# ── Parts: "Make default" ──


def _parts_game(tmp_path, monkeypatch, *, label="Season 1"):
    """Default "Season 1" (0.7), part "Season 3" with the release, kept v0.18."""
    api, library = _setup_api(tmp_path, monkeypatch)
    roots = {
        folder: _make_build(library, "Projekt", folder, {"Game.exe": b"x"})
        for folder in ("0.7", "S3 v0.19", "0.18")
    }
    gid = database.add_game(
        "Projekt", str(roots["S3 v0.19"] / "Game.exe"), version="S3 v0.19"
    )
    assert gid is not None
    database.update_game(
        gid,
        {
            "latest_version": "S3 v0.19",
            "skipped_version": "S3 v0.20",
            "finished_version": "S2",
            "default_target_label": "Season 3",
        },
    )
    season3 = database.add_game_part(
        gid,
        label=label,
        exe_path=str(roots["0.7"] / "Game.exe"),
        version="0.7",
        make_default=True,
        default_root=str(roots["S3 v0.19"]),
    )
    kept = database.add_game_launch_target(
        gid,
        "v0.18",
        str(roots["0.18"] / "Game.exe"),
        version="0.18",
        install_root=str(roots["0.18"]),
        version_kind="kept",
    )
    assert season3 is not None
    return api, gid, season3["id"], kept["id"], roots


def _snapshot(gid):
    game = database.get_game(gid)
    assert game is not None
    keys = (
        "exe_path",
        "version",
        "default_target_label",
        "default_part",
        "latest_version",
        "skipped_version",
        "finished_version",
    )
    targets = [
        {k: v for k, v in t.items() if k != "updated_at"}
        for t in database.list_game_launch_targets(gid)
    ]
    return {key: game[key] for key in keys}, targets


def _undo(api, gid, target_id, reply):
    result = api.make_version_default(
        gid, target_id, reply["previous_kind"], reply["previous_default_label"]
    )
    assert result["success"], result
    return result


def test_part_make_default_and_undo(tmp_path, monkeypatch):
    api, gid, season3, _kept, roots = _parts_game(tmp_path, monkeypatch)
    before = _snapshot(gid)
    reply = api.make_version_default(gid, season3)
    assert reply["success"], reply
    assert reply["previous_kind"] == "part"
    game, targets = _snapshot(gid)
    assert game == {
        **before[0],
        "exe_path": str(roots["S3 v0.19"] / "Game.exe"),
        "default_target_label": "Season 3",
        "default_part": "",
    }
    demoted = next(t for t in targets if t["id"] == season3)
    assert (demoted["label"], demoted["version"], demoted["version_kind"]) == (
        "Season 1",
        "0.7",
        "part",
    )
    assert reply["game"]["default_target_version"] == "S3 v0.19"
    _undo(api, gid, season3, reply)
    assert _snapshot(gid) == before


def test_kept_version_as_default_turns_the_old_default_into_a_part(
    tmp_path, monkeypatch
):
    api, gid, _season3, kept, _roots = _parts_game(tmp_path, monkeypatch)
    before = _snapshot(gid)
    reply = api.make_version_default(gid, kept)
    assert (reply["previous_kind"], reply["previous_default_label"]) == (
        "kept",
        "Season 1",
    )
    game, targets = _snapshot(gid)
    assert (game["version"], game["default_target_label"]) == ("S3 v0.19", "v0.18")
    assert reply["game"]["default_target_version"] == "0.18"
    assert next(t for t in targets if t["id"] == kept)["version_kind"] == "part"
    _undo(api, gid, kept, reply)
    assert _snapshot(gid) == before


def test_demoted_default_survives_the_keep_limit(tmp_path, monkeypatch):
    from core.game_files import plan_kept_versions_to_prune

    api, gid, _season3, kept, roots = _parts_game(tmp_path, monkeypatch)
    assert api.make_version_default(gid, kept)["success"]
    database.add_game_launch_target(
        gid,
        "v0.17",
        str(tmp_path / "0.17" / "Game.exe"),
        version="0.17",
        version_kind="kept",
    )
    pruned = plan_kept_versions_to_prune(
        database.list_game_launch_targets(gid), 1, adding=1
    )
    assert [p["label"] for p in pruned] == ["v0.17"]
    assert (roots["0.7"] / "Game.exe").exists()


def test_unnamed_default_gets_a_name_and_undo_removes_it(tmp_path, monkeypatch):
    api, gid, season3, _kept, _roots = _parts_game(tmp_path, monkeypatch)
    assert api.make_version_default(gid, season3)["success"]
    # A part marked by hand can sit beside a default without a name.
    database.update_game(gid, {"default_target_label": ""})
    before = _snapshot(gid)
    reply = api.make_version_default(gid, season3)
    label = next(t for t in _snapshot(gid)[1] if t["id"] == season3)["label"]
    assert label == "Season 3"
    assert reply["previous_default_label"] == ""
    _undo(api, gid, season3, reply)
    assert _snapshot(gid) == before


def test_going_back_closes_the_question_in_a_game_with_parts(tmp_path, monkeypatch):
    api, gid, season3, _kept, roots = _parts_game(tmp_path, monkeypatch)
    assert api.make_version_default(gid, season3)["success"]
    tried = database.add_game_launch_target(
        gid,
        "v0.18b",
        str(tmp_path / "0.18b" / "Game.exe"),
        version="0.18b",
        version_kind="kept",
        trial_root=str(roots["S3 v0.19"]),
    )
    assert database.get_open_update_trial(gid) is not None
    back = api.make_version_default(gid, tried["id"])
    assert back["success"] and back["game"]["update_trial"] is None
    undone = _undo(api, gid, tried["id"], back)
    assert undone["game"]["update_trial"]["target_id"] == tried["id"]
    # Without Undo the question stays closed.
    assert api.make_version_default(gid, tried["id"])["success"]
    again = api.make_version_default(gid, tried["id"])
    assert again["success"] and again["game"]["update_trial"] is None


def test_make_default_checks_the_undo_values(tmp_path, monkeypatch):
    api, gid, season3, _kept, _roots = _parts_game(tmp_path, monkeypatch)
    before = _snapshot(gid)
    for bad in (("other", None), (5, None), ("part", 5)):
        reply = api.make_version_default(gid, season3, *bad)
        assert reply["error_code"] == "invalid_target"
    assert _snapshot(gid) == before


def test_a_target_can_be_marked_and_unmarked_as_a_part(tmp_path, monkeypatch):
    api, library = _setup_api(tmp_path, monkeypatch)
    root = _make_build(library, "Projekt", "Season 2", {"bin/Game.exe": b"x"})
    gid = _seasons(tmp_path)
    exe = str(root / "bin" / "Game.exe")
    target = database.add_game_launch_target(gid, "Season 2", exe)
    marked = api.update_launch_target(target["id"], {"version_kind": "part"})
    assert marked["success"], marked
    assert marked["target"]["version_kind"] == "part"
    assert marked["target"]["label"] == "Season 2"
    assert marked["target"]["install_root"]
    assert os.path.isfile(exe)
    plain = api.update_launch_target(target["id"], {"not_a_version": True})["target"]
    assert (plain["version_kind"], plain["label"], plain["exe_path"]) == (
        "",
        "Season 2",
        exe,
    )
    unnamed = api.create_launch_target(gid, "", exe, None, "", "part")
    assert unnamed["error_code"] == "invalid_target"


# ── A target's own launch mode ──


def _modes(gid):
    """(game's mode, default's own mode, own mode of each target by label)."""
    game = database.get_games_by_ids([gid])[0]
    return (
        game["launch_mode"],
        game["default_launch_mode"],
        {t["label"]: t["launch_mode"] for t in database.list_game_launch_targets(gid)},
    )


def _modes_game(tmp_path, monkeypatch, *, default_mode="", target_mode="wine_proton"):
    """Default 0.9 and kept version "v0.8" in a game set to Linux native."""
    monkeypatch.setattr(database, "is_windows", lambda: False)
    api, library = _setup_api(tmp_path, monkeypatch)
    old = _make_build(library, "Eternum", "0.8", {"Game.exe": b"8"})
    new = _make_build(library, "Eternum", "0.9", {"Game.sh": b"9"})
    gid = database.add_game("Eternum", str(new / "Game.sh"), version="0.9")
    assert gid is not None
    database.update_game(
        gid, {"launch_mode": "native", "default_launch_mode": default_mode}
    )
    target = database.add_game_launch_target(
        gid,
        "v0.8",
        str(old / "Game.exe"),
        version="0.8",
        install_root=str(old),
        version_kind="kept",
        launch_mode=target_mode,
    )
    return api, gid, target["id"], old, new


def test_launch_mode_migration_is_additive_and_idempotent(tmp_path):
    database.init_db()
    gid = database.add_game("Old", str(tmp_path / "Game.exe"))
    assert gid is not None
    target = database.add_game_launch_target(gid, "Config", str(tmp_path / "C.exe"))
    with database.get_connection() as conn:
        conn.execute("ALTER TABLE game_launch_targets DROP COLUMN launch_mode")
        conn.execute("ALTER TABLE games DROP COLUMN default_launch_mode")
        # Another wLib version touched the file: the migration runs again.
        conn.execute("PRAGMA user_version = 0")
        conn.commit()
    database.init_db()
    assert _modes(gid) == ("auto", "", {"Config": ""})
    database.update_game(gid, {"default_launch_mode": "native"})
    database.update_game_launch_target(target["id"], {"launch_mode": "wine_proton"})
    with database.get_connection() as conn:
        conn.execute("PRAGMA user_version = 0")
        conn.commit()
    database.init_db()
    assert _modes(gid) == ("auto", "native", {"Config": "wine_proton"})


@pytest.mark.parametrize("bad", ["custom", "future", 5, True, ["native"]])
def test_bad_own_launch_modes_are_refused_and_read_as_none(tmp_path, bad):
    database.init_db()
    gid = database.add_game("Game", str(tmp_path / "Game.exe"))
    assert gid is not None
    target = database.add_game_launch_target(
        gid, "Config", str(tmp_path / "C.exe"), launch_mode="native"
    )
    database.update_game(gid, {"default_launch_mode": "auto"})
    with pytest.raises(ValueError):
        database.update_game(gid, {"default_launch_mode": bad})
    with pytest.raises(ValueError):
        database.update_game_launch_target(target["id"], {"launch_mode": bad})
    with pytest.raises(ValueError):
        database.add_game_launch_target(gid, "X", "/x", launch_mode=bad)
    assert _modes(gid) == ("auto", "auto", {"Config": "native"})
    # A value that another wLib version stored counts as none.
    with database.get_connection() as conn:
        conn.execute("UPDATE games SET default_launch_mode = ?", (str(bad),))
        conn.execute("UPDATE game_launch_targets SET launch_mode = ?", (str(bad),))
        conn.commit()
    assert _modes(gid) == ("auto", "", {"Config": ""})


def test_game_as_launched_uses_the_mode_of_each_target(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "is_windows", lambda: False)
    database.init_db()
    paths = {
        name: str(tmp_path / f"{name}.exe") for name in ("default", "v1", "part", "cfg")
    }
    gid = database.add_game("Game", paths["default"])
    assert gid is not None
    ids = {
        name: database.add_game_launch_target(
            gid, name, paths[name], version_kind=kind
        )["id"]
        for name, kind in (("v1", "installed"), ("part", "part"), ("cfg", ""))
    }
    database.update_game(gid, {"launch_mode": "native"})

    def mode(name):
        # A raw row and a library row (which holds its targets) agree.
        raw = database.get_game(gid)
        full = database.get_games_by_ids([gid])[0]
        before = (dict(raw), dict(full))
        results = [database.game_as_launched(row, paths[name]) for row in (raw, full)]
        assert (raw, full) == before
        assert {r["exe_path"] for r in results} == {paths[name]}
        assert results[0]["launch_mode"] == results[1]["launch_mode"]
        return results[0]["launch_mode"]

    assert {name: mode(name) for name in paths} == dict.fromkeys(paths, "native")
    database.update_game(gid, {"default_launch_mode": "auto"})
    database.update_game_launch_target(ids["v1"], {"launch_mode": "wine_proton"})
    database.update_game_launch_target(ids["part"], {"launch_mode": "rpgmaker_linux"})
    expected = {
        "default": "auto",
        "v1": "wine_proton",
        "part": "rpgmaker_linux",
        "cfg": "native",
    }
    assert {name: mode(name) for name in paths} == expected
    game = database.get_game(gid)
    assert game is not None
    assert database.game_as_launched(game)["launch_mode"] == "auto"
    assert database.game_as_launched(game, "/elsewhere")["launch_mode"] == "native"

    # A shared path: the default wins, then the first target.
    database.add_game_launch_target(
        gid, "again", paths["default"], launch_mode="native"
    )
    database.add_game_launch_target(gid, "twice", paths["v1"], launch_mode="native")
    assert (mode("default"), mode("v1")) == ("auto", "wine_proton")

    monkeypatch.setattr(database, "is_windows", lambda: True)
    assert {name: mode(name) for name in paths} == dict.fromkeys(paths, "native")


def test_game_as_launched_drops_a_custom_command(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "is_windows", lambda: False)
    game = {
        "exe_path": "/g/a.sh",
        "launch_mode": "custom",
        "command_line_args": "run %command%",
        "launch_targets": [{"exe_path": "/g/b.sh", "launch_mode": "native"}],
    }
    assert database.game_as_launched(game)["command_line_args"] == "run %command%"
    assert database.game_as_launched(game, "/g/b.sh")["command_line_args"] == ""
    game["launch_mode"] = "auto"
    assert database.game_as_launched(game, "/g/b.sh")["command_line_args"] == (
        "run %command%"
    )


def test_make_default_and_undo_swap_the_launch_modes(tmp_path, monkeypatch):
    api, gid, target, _old, _new = _modes_game(tmp_path, monkeypatch)
    reply = api.make_version_default(gid, target)
    assert reply["success"], reply
    assert _modes(gid) == ("native", "wine_proton", {"v0.9": ""})
    assert reply["game"]["default_launch_mode"] == "wine_proton"
    assert reply["game"]["launch_mode"] == "native"
    assert reply["target"]["launch_mode"] == ""
    assert [t["launch_mode"] for t in reply["targets"]] == [""]
    _undo(api, gid, target, reply)
    assert _modes(gid) == ("native", "", {"v0.8": "wine_proton"})


def test_make_default_on_a_part_swaps_the_launch_modes(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "is_windows", lambda: False)
    api, gid, season3, _kept, _roots = _parts_game(tmp_path, monkeypatch)
    database.update_game(gid, {"default_launch_mode": "rpgmaker_linux"})
    database.update_game_launch_target(season3, {"launch_mode": "auto"})
    reply = api.make_version_default(gid, season3)
    assert reply["success"], reply
    assert _modes(gid) == ("auto", "auto", {"Season 1": "rpgmaker_linux", "v0.18": ""})
    _undo(api, gid, season3, reply)
    assert _modes(gid) == ("auto", "rpgmaker_linux", {"Season 3": "auto", "v0.18": ""})


def test_a_new_part_as_default_leaves_the_mode_with_the_old_default(tmp_path):
    gid = _seasons(tmp_path)
    database.update_game(gid, {"default_launch_mode": "rpgmaker_linux"})
    _part(gid, tmp_path, "Season 2")
    assert _modes(gid) == ("auto", "rpgmaker_linux", {"Season 2": ""})
    _part(gid, tmp_path, "Season 1", make_default=True)
    assert _modes(gid) == ("auto", "", {"Season 2": "", "Season 3": "rpgmaker_linux"})


def test_a_move_and_a_new_path_keep_the_launch_modes(tmp_path, monkeypatch):
    api, gid, target, old, new = _modes_game(tmp_path, monkeypatch, default_mode="auto")
    before = _modes(gid)
    for root in (old, new):
        database.repoint_game_paths(gid, str(root), str(root) + "-moved")
    assert database.get_game(gid)["exe_path"] == str(new) + f"-moved{os.sep}Game.sh"
    assert _modes(gid) == before
    # The user picks other files by hand.
    assert api.update_game(gid, {"exe_path": str(new / "Game.sh")})["success"]
    assert api.update_launch_target(target, {"exe_path": str(old / "Game.exe")})[
        "success"
    ]
    assert _modes(gid) == before


def test_no_executable_means_no_own_launch_mode(tmp_path, monkeypatch):
    api, gid, _target, _old, new = _modes_game(
        tmp_path, monkeypatch, default_mode="auto"
    )
    assert api.update_game(gid, {"exe_path": ""})["success"]
    assert _modes(gid)[1] == ""
    database.update_game(
        gid, {"exe_path": str(new / "Game.sh"), "default_launch_mode": "auto"}
    )
    assert _modes(gid)[1] == "auto"
    database.clear_game_install(gid)
    assert _modes(gid) == ("native", "", {})


def test_marking_and_unmarking_a_target_keeps_its_launch_mode(tmp_path, monkeypatch):
    api, gid, target, _old, _new = _modes_game(tmp_path, monkeypatch)
    for fields in (
        {"not_a_version": True},
        {"version": "0.8"},
        {"not_a_version": True},
        {"version_kind": "part"},
    ):
        reply = api.update_launch_target(target, fields)
        assert reply["success"], reply
        assert reply["target"]["launch_mode"] == "wine_proton"


def test_bridge_sets_and_clears_own_launch_modes(tmp_path, monkeypatch):
    api, gid, target, _old, _new = _modes_game(tmp_path, monkeypatch)
    assert api.update_game(gid, {"default_launch_mode": "wine_proton"})["success"]
    reply = api.update_launch_target(target, {"label": "Old", "launch_mode": ""})
    assert reply["success"] and reply["target"]["launch_mode"] == ""
    game = next(g for g in api.get_games() if g["id"] == gid)
    assert game["default_launch_mode"] == "wine_proton"
    assert game["launch_targets"][0]["launch_mode"] == ""
    before = _modes(gid)
    for bad in ("custom", "future", 5, None, ["native"]):
        for refused in (
            api.update_game(gid, {"default_launch_mode": bad, "title": "X"}),
            api.update_launch_target(target, {"launch_mode": bad, "label": "X"}),
        ):
            assert refused["success"] is False
            assert refused["error_code"] == "invalid_launch_mode"
            assert refused["error"]
    assert _modes(gid) == before
    assert database.get_game(gid)["title"] == "Eternum"
    # The game's mode changes; targets with their own mode keep it.
    assert api.update_game(gid, {"launch_mode": "auto"})["success"]
    assert _modes(gid) == ("auto", "wine_proton", {"Old": ""})


def test_added_versions_follow_the_game(tmp_path, monkeypatch):
    api, gid, _target, old, _new = _modes_game(
        tmp_path, monkeypatch, default_mode="auto"
    )
    reply = api.create_launch_target(gid, "Again", str(old / "Game.exe"), None, "0.7")
    assert reply["success"] and reply["target"]["launch_mode"] == ""


def test_saves_and_tools_of_a_version_use_its_launch_mode(tmp_path, monkeypatch):
    from core import game_saves

    api, gid, target, old, new = _modes_game(tmp_path, monkeypatch)
    prefix = str(tmp_path / "prefix")
    database.update_game(gid, {"custom_prefix": prefix})
    seen = []

    def detect(exe_path, _title, custom_prefix, *_args, **_kwargs):
        seen.append((exe_path, custom_prefix))
        return []

    monkeypatch.setattr(game_saves, "detect_save_locations", detect)
    old_exe, new_exe = str(old / "Game.exe"), str(new / "Game.sh")
    api._saves_game_state(gid)
    api._saves_game_state(gid, old_exe)
    # Linux native has no prefix; the Wine version looks in the game's prefix.
    assert seen == [(new_exe, ""), (old_exe, prefix)]
    assert api._version_game(gid, target)["launch_mode"] == "wine_proton"
    assert api._version_game(gid, None)["launch_mode"] == "native"
    seen.clear()
    database.update_game(gid, {"launch_mode": "wine_proton"})
    database.update_game_launch_target(target, {"launch_mode": "native"})
    api._saves_game_state(gid)
    api._saves_game_state(gid, old_exe)
    assert seen == [(new_exe, prefix), (old_exe, "")]

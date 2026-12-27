# SPDX-License-Identifier: GPL-3.0-or-later
"""Stored choices of the RPG Maker Linux runner options."""

import sqlite3
from contextlib import closing

import pytest

from core import database, nwjs_versions, runner_scripts
from core.api import Api
from core.database import (
    add_game,
    get_game,
    get_setting,
    init_db,
    update_game,
    update_setting,
)
from core.library_backup import apply_library_backup, build_library_backup
from core.library_backup import build_sync_backup


@pytest.mark.parametrize(
    ("value", "stored"),
    [
        ("", ""),
        (None, ""),
        (["cheat_menu"], ""),
        ("none", "none"),
        (" NONE ", "none"),
        ("cheat_menu", "cheat_menu"),
        ("save_slots, Cheat_Menu ,save_slots", "cheat_menu,save_slots"),
        ("none,text_hooker", "text_hooker"),
        ("future_script,message_skip", "message_skip"),
        ("future_script", ""),
        ("none,future_script", ""),
        (",,", ""),
    ],
)
def test_normalize_scripts(value, stored):
    assert runner_scripts.normalize_scripts(value) == stored
    assert runner_scripts.normalize_scripts(stored) == stored


def test_scripts_of_a_game():
    both = "cheat_menu,save_slots"
    assert runner_scripts.scripts_for("", "", "mv") == []
    assert runner_scripts.scripts_for("", None, "mv") == []
    assert runner_scripts.scripts_for("", both, "mv") == ["cheat_menu", "save_slots"]
    assert runner_scripts.scripts_for("", both, "mz") == ["cheat_menu"]
    assert runner_scripts.scripts_for("text_hooker", both, "mz") == ["text_hooker"]
    assert runner_scripts.scripts_for("none", both, "mv") == []
    # A choice this wLib cannot read follows the default.
    assert runner_scripts.scripts_for("future", both, "mz") == ["cheat_menu"]
    for engine in ("", "mkxpz", "rm2k"):
        assert runner_scripts.scripts_for(both, both, engine) == []


@pytest.mark.parametrize(
    ("value", "version"),
    [
        ("", ""),
        (None, ""),
        ("0.90.0", "0.90.0"),
        (" v0.112.0 ", "0.112.0"),
        ("0.90", None),
        ("0.90.0-beta1", None),
        ("../0.90.0", None),
        ("0.90.0\n0.1.0", None),
        ("٠.٩٠.٠", None),
    ],
)
def test_normalize_version(value, version):
    assert nwjs_versions.normalize_version(value) == version


def test_columns_survive_a_second_migration():
    init_db()
    game_id = add_game("MV", "/g/Game.exe")
    game = get_game(game_id) or {}
    assert (game["runner_scripts"], game["nwjs_version"]) == ("", "")
    update_game(
        game_id, {"runner_scripts": "save_slots,cheat_menu", "nwjs_version": "v0.90.0"}
    )
    with closing(database.get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        database._migrate_schema(conn)
        database._migrate_schema(conn)
        conn.commit()
    game = get_game(game_id) or {}
    assert game["runner_scripts"] == "cheat_menu,save_slots"
    assert game["nwjs_version"] == "0.90.0"
    with pytest.raises(ValueError, match="version number"):
        update_game(game_id, {"nwjs_version": "newest"})
    assert (get_game(game_id) or {})["nwjs_version"] == "0.90.0"
    assert "runner_scripts" not in database.SYNC_GAME_COLUMNS
    assert "nwjs_version" not in database.SYNC_GAME_COLUMNS


def test_old_database_gets_the_columns():
    init_db()
    game_id = add_game("Old", "/g/Game.exe")
    with closing(database.get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("ALTER TABLE games DROP COLUMN runner_scripts")
        conn.execute("ALTER TABLE games DROP COLUMN nwjs_version")
        database._migrate_schema(conn)
        conn.commit()
    assert (get_game(game_id) or {})["runner_scripts"] == ""


def test_games_of_a_version():
    init_db()
    ids = [add_game(f"G{i}", f"/g{i}/Game.exe") for i in range(3)]
    for game_id, version in zip(ids, ("0.90.0", "0.90.0", "0.112.0"), strict=True):
        update_game(game_id, {"nwjs_version": version})
    assert database.count_nwjs_version_games() == {"0.90.0": 2, "0.112.0": 1}
    assert database.clear_nwjs_version("0.90.0") == 2
    assert database.count_nwjs_version_games() == {"0.112.0": 1}


def test_default_scripts_setting():
    api = Api()
    assert api.get_settings()["rpgmaker_runner_scripts"] == ""
    assert api.save_settings({"rpgmaker_runner_scripts": "message_skip,cheat_menu"})[
        "success"
    ]
    assert get_setting("rpgmaker_runner_scripts") == "cheat_menu,message_skip"
    # Turning off the last script is a choice, not "never set".
    assert api.save_settings({"rpgmaker_runner_scripts": ""})["success"]
    assert get_setting("rpgmaker_runner_scripts") == "none"
    assert api.get_settings()["rpgmaker_runner_scripts"] == "none"
    for bad in ("future_script", ["cheat_menu"], None, True):
        result = api.save_settings(
            {"rpgmaker_runner_scripts": bad, "gamemode_enabled": True}
        )
        assert result["field"] == "rpgmaker_runner_scripts"
    assert get_setting("gamemode_enabled") != "true"


def _file(launch_config, general=None):
    backup = build_library_backup()
    backup["games"][0]["launch_config"] = launch_config
    backup["settings"]["general"] = general or {}
    return backup


def _choice(game_id):
    game = get_game(game_id) or {}
    return game["runner_scripts"], game["nwjs_version"]


def test_backup_carries_the_choices():
    init_db()
    game_id = add_game("MV", "/g/Game.exe")
    chosen = {"runner_scripts": "message_skip", "nwjs_version": "0.90.0"}
    update_game(game_id, chosen)
    update_setting(runner_scripts.SETTING, "cheat_menu")
    backup = build_library_backup()
    config = backup["games"][0]["launch_config"]
    assert {key: config[key] for key in chosen} == chosen
    assert backup["settings"]["general"][runner_scripts.SETTING] == "cheat_menu"
    sync = build_sync_backup("2026-12-27T00:00:00Z", "device")
    assert "runner_scripts" not in str(sync["games"])
    assert "nwjs_version" not in str(sync["games"])
    assert sync["settings"]["general"][runner_scripts.SETTING] == "cheat_menu"

    update_game(game_id, {"runner_scripts": "none", "nwjs_version": ""})
    update_setting(runner_scripts.SETTING, "none")
    apply_library_backup(backup)
    assert _choice(game_id) == ("message_skip", "0.90.0")
    assert get_setting(runner_scripts.SETTING) == "cheat_menu"


def test_import_keeps_local_choices_it_cannot_replace():
    init_db()
    game_id = add_game("MV", "/g/Game.exe")
    update_game(game_id, {"runner_scripts": "none", "nwjs_version": "0.90.0"})
    update_setting(runner_scripts.SETTING, "text_hooker")
    # A file of an older wLib has no key.
    apply_library_backup(_file({"launch_mode": "native"}))
    assert _choice(game_id) == ("none", "0.90.0")
    # Only names and versions this wLib cannot read; a blank default.
    apply_library_backup(
        _file(
            {"runner_scripts": "future", "nwjs_version": "latest"},
            {runner_scripts.SETTING: ""},
        )
    )
    assert _choice(game_id) == ("none", "0.90.0")
    apply_library_backup(_file({}, {runner_scripts.SETTING: "future"}))
    apply_library_backup(_file({}, {runner_scripts.SETTING: ["cheat_menu"]}))
    assert get_setting(runner_scripts.SETTING) == "text_hooker"
    # Known names next to unknown ones.
    apply_library_backup(
        _file(
            {"runner_scripts": "future,cheat_menu", "nwjs_version": "v0.80.0"},
            {runner_scripts.SETTING: "future,none,message_skip"},
        )
    )
    assert _choice(game_id) == ("cheat_menu", "0.80.0")
    assert get_setting(runner_scripts.SETTING) == "message_skip"
    # "Overwrite" follows the file, also back to the default.
    apply_library_backup(_file({"runner_scripts": "", "nwjs_version": ""}))
    assert _choice(game_id) == ("", "")


def test_fill_missing_keeps_a_local_choice():
    init_db()
    game_id = add_game("MV", "/g/Game.exe")
    incoming = {"runner_scripts": "cheat_menu", "nwjs_version": "0.90.0"}
    update_game(game_id, {"runner_scripts": "none"})
    apply_library_backup(_file(incoming), {"merge_mode": "fill_missing"})
    assert _choice(game_id) == ("none", "0.90.0")

# SPDX-License-Identifier: GPL-3.0-or-later
"""Launch commands: columns, settings, who may write them, backup and sync."""

from __future__ import annotations

import json

import pytest

from core.api import Api
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)
from core.database import (
    SYNC_GAME_COLUMNS,
    add_game,
    get_connection,
    get_game,
    get_setting,
    init_db,
    update_game,
    update_setting,
)
from core.library_backup import (
    SYNC_SECTIONS,
    build_library_backup,
    build_sync_backup,
)

COMMAND_KEYS = {"pre_launch_command", "post_exit_command", "launch_commands_review"}


@pytest.fixture
def api() -> Api:
    init_db()
    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    return Api()


def _keys(data: object) -> set[str]:
    if isinstance(data, dict):
        found = {str(key) for key in data}
        for value in data.values():
            found |= _keys(value)
        return found
    if isinstance(data, list):
        found: set[str] = set()
        for item in data:
            found |= _keys(item)
        return found
    return set()


def test_migration_adds_the_columns_and_runs_again():
    init_db()
    game_id = add_game("Old", "/games/old/game.sh")
    assert game_id is not None
    conn = get_connection()
    try:
        for column in sorted(COMMAND_KEYS):
            conn.execute(f"ALTER TABLE games DROP COLUMN {column}")
        conn.commit()
    finally:
        conn.close()
    init_db()
    init_db()
    game = get_game(game_id) or {}
    assert game["pre_launch_command"] == ""
    assert game["post_exit_command"] == ""
    assert game["launch_commands_review"] == 0
    assert not COMMAND_KEYS & set(SYNC_GAME_COLUMNS)


def test_only_callers_that_allow_it_write_commands():
    init_db()
    game_id = add_game("Guarded", "/games/g/game.sh")
    assert game_id is not None
    assert update_game(game_id, {"pre_launch_command": "rm -rf ~"}) == {}
    assert (get_game(game_id) or {})["pre_launch_command"] == ""
    applied = update_game(
        game_id, {"pre_launch_command": " notify-send hi "}, allow_launch_commands=True
    )
    assert applied == {"pre_launch_command": "notify-send hi"}


def test_bridge_saves_a_command_and_ends_its_review(api: Api):
    game_id = add_game("Bridge", "/games/b/game.sh")
    assert game_id is not None
    _ = update_game(game_id, {"launch_commands_review": 1}, allow_launch_commands=True)

    bad = api.update_game(game_id, {"pre_launch_command": 'notify-send "open'})
    assert bad["error_code"] == "invalid_launch_command"
    assert "quote" in str(bad["error"])
    assert (get_game(game_id) or {})["launch_commands_review"] == 1

    # The form cannot end a review by sending the mark itself.
    assert api.update_game(game_id, {"launch_commands_review": 0})["success"]
    assert (get_game(game_id) or {})["launch_commands_review"] == 1

    assert api.update_game(game_id, {"post_exit_command": "notify-send done"})[
        "success"
    ]
    game = get_game(game_id) or {}
    assert game["post_exit_command"] == "notify-send done"
    assert game["launch_commands_review"] == 0


def test_global_commands_are_settings(api: Api):
    update_setting("launch_commands_review", "1")
    bad = api.save_settings({"pre_launch_command": "x" * 2001})
    assert bad["success"] is False and bad["field"] == "pre_launch_command"
    assert api.save_settings({"pre_launch_command": " notify-send before "})["success"]
    settings = api.get_settings()
    assert settings["pre_launch_command"] == "notify-send before"
    assert settings["post_exit_command"] == ""
    assert settings["launch_commands_review"] is False
    assert get_setting("launch_commands_review") == "0"


def test_sync_files_never_hold_commands_and_backups_hold_no_review_mark():
    init_db()
    game_id = add_game("Exported", "/games/e/game.sh")
    assert game_id is not None
    _ = update_game(
        game_id,
        {
            "pre_launch_command": "notify-send before",
            "post_exit_command": "notify-send after",
            "launch_commands_review": 1,
        },
        allow_launch_commands=True,
    )
    update_setting("pre_launch_command", "notify-send all-before")
    update_setting("launch_commands_review", "1")

    sync = build_sync_backup("2026-12-10T00:00:00Z", "device")
    assert not _keys(sync) & COMMAND_KEYS
    assert "notify-send" not in json.dumps(sync)
    synced_sections = build_library_backup({"sections": list(SYNC_SECTIONS)})
    assert not _keys(synced_sections) & COMMAND_KEYS

    backup = build_library_backup(
        {"sections": ["metadata", "user_state", "launch_config", "settings_paths"]}
    )
    assert "launch_commands_review" not in _keys(backup)
    (game,) = backup["games"]
    assert game["launch_config"]["pre_launch_command"] == "notify-send before"
    assert game["launch_config"]["post_exit_command"] == "notify-send after"
    assert backup["settings"]["paths"]["pre_launch_command"] == "notify-send all-before"

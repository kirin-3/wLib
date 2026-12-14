# SPDX-License-Identifier: GPL-3.0-or-later
"""Partial library refresh: library-change methods name the games they changed
(`changed_game_ids`, design D8), and get_games_by_ids of those ids then
equals the same games in a new get_games()."""

from __future__ import annotations

import pytest

from core import database
from core.api import Api
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)

JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9"


def assert_partial_matches_full(api: Api, result: dict[str, object]) -> list[int]:
    assert result["success"] is True, result
    ids = result["changed_game_ids"]
    assert isinstance(ids, list)
    partial = api.get_games_by_ids(ids)
    full = {int(game["id"]): game for game in api.get_games()}
    for game in partial["games"]:
        assert game == full[int(game["id"])]
    assert partial["missing"] == [game_id for game_id in ids if game_id not in full]
    return ids


@pytest.fixture
def library():
    database.init_db()
    database.update_settings(
        {SOURCES_RESOLVED_ONCE_SETTING: "1", SOURCE_TAGS_MERGED_ONCE_SETTING: "1"}
    )
    first = database.add_game(
        "First", "/games/first/game", f95_url="https://f95zone.to/threads/first.11/"
    )
    second = database.add_game("Second", "/games/second/game")
    third = database.add_game("Third", "/games/third/game")
    assert first and second and third
    api = Api()
    api.library_sync.server_available = True
    return api, first, second, third


def test_update_game(library):
    api, first, _second, _third = library
    result = api.update_game(
        first, {"title": "First renamed", "play_status": "Playing"}
    )
    assert assert_partial_matches_full(api, result) == [first]
    assert api.get_games_by_ids([first])["games"][0]["title"] == "First renamed"


def test_delete_game(library):
    api, _first, second, _third = library
    result = api.delete_game(second)
    assert assert_partial_matches_full(api, result) == [second]
    assert api.get_games_by_ids([second])["missing"] == [second]


def test_cover_methods(library, tmp_path, monkeypatch):
    api, first, _second, third = library
    image = tmp_path / "cover.jpg"
    image.write_bytes(JPG)
    result = api.set_game_cover_file(first, str(image))
    assert assert_partial_matches_full(api, result) == [first]
    assert "cover_local_url" in api.get_games_by_ids([first])["games"][0]
    result = api.clear_game_cover(first)
    assert assert_partial_matches_full(api, result) == [first]
    assert "cover_local_url" not in api.get_games_by_ids([first])["games"][0]
    # The picker: a chosen file changes the game; a cancel changes nothing.
    picker = (
        "_browse_linux_dialog"
        if __import__("sys").platform.startswith("linux")
        else "_browse_qt_dialog"
    )
    monkeypatch.setattr(api, picker, lambda *_a, **_k: str(image))
    assert assert_partial_matches_full(api, api.choose_game_cover(third)) == [third]
    monkeypatch.setattr(api, picker, lambda *_a, **_k: "")
    cancelled = api.choose_game_cover(third)
    assert cancelled["cancelled"] is True
    assert assert_partial_matches_full(api, cancelled) == []


def test_set_games_series(library):
    api, first, second, third = library
    result = api.set_games_series([first, third, first], "Saga")
    assert assert_partial_matches_full(api, result) == [first, third]
    games = api.get_games_by_ids([first, second, third])["games"]
    assert {game["title"]: game["series"] for game in games}["Second"] in (None, "")


def test_launch_command_review(library):
    api, first, _second, _third = library
    database.update_game(
        first,
        {"pre_launch_command": "echo hi", "launch_commands_review": 1},
        allow_launch_commands=True,
    )
    assert assert_partial_matches_full(api, api.allow_launch_commands(first)) == [first]
    assert assert_partial_matches_full(api, api.clear_launch_commands(first)) == [first]
    # Global review changes settings, not games: a full refresh (no key).
    assert "changed_game_ids" not in api.allow_launch_commands(None)
    assert "changed_game_ids" not in api.clear_launch_commands(None)


def test_source_methods(library):
    api, first, _second, _third = library
    database.replace_game_links(
        first,
        "user",
        [
            {
                "source": "dlsite",
                "id": "RJ01",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01.html",
            }
        ],
    )
    result = api.set_game_primary_source(first, "dlsite")
    ids = assert_partial_matches_full(api, result)
    assert first in ids
    result = api.reset_game_fields(first, ["developer"])
    ids = assert_partial_matches_full(api, result)
    assert first in ids


def test_full_refresh_methods_have_no_ids(library):
    api, first, _second, _third = library
    assert "changed_game_ids" not in api.purge_cover_cache()
    assert "changed_game_ids" not in api.rename_series("Nope", "Other")
    assert "changed_game_ids" not in api.set_sandbox_for_all_games(False)
    _ = first

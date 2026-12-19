# SPDX-License-Identifier: GPL-3.0-or-later
"""Stored listing choices: `games.source_listings` (core/source_choices.py)."""

import sqlite3
from contextlib import closing

import pytest

from core import database
from core.source_choices import normalize_source_listings, source_listings_chosen


@pytest.fixture(autouse=True)
def _db():
    database.init_db()


def test_normalize_keeps_known_non_forum_providers_in_order():
    assert normalize_source_listings(
        '{"animesharing": " 2100000 ", "dlsite": "rj02", "f95": "1", "lc": "2", '
        '"vndb": "V17", "x": "y", "itch": ""}'
    ) == {"dlsite": "RJ02", "vndb": "v17", "animesharing": "2100000"}
    assert normalize_source_listings("") == {}
    assert normalize_source_listings("[1]") == {}
    assert normalize_source_listings({"dlsite": True}) == {}
    assert normalize_source_listings({"dlsite": "a\nb"}) == {}


def test_chosen_tells_an_explicit_clear_from_never_chosen():
    assert not source_listings_chosen("")
    assert not source_listings_chosen(None)
    assert source_listings_chosen("{}")
    assert source_listings_chosen({})


def _columns(conn) -> set[str]:
    return {row[1] for row in conn.execute("PRAGMA table_info(games)")}


def test_migration_adds_the_column_again_safely_without_a_sync_bump():
    game_id = database.add_game("Old", "", "https://f95zone.to/threads/100/")
    with closing(database.get_connection()) as conn, conn:
        conn.execute("DROP TRIGGER IF EXISTS sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN source_listings")
    database.update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    for _ in range(2):
        with closing(database.get_connection()) as conn, conn:
            conn.row_factory = sqlite3.Row
            database._migrate_schema(conn)  # pyright: ignore[reportPrivateUsage]
    with closing(database.get_connection()) as conn:
        assert "source_listings" in _columns(conn)
        assert (
            conn.execute(
                "SELECT source_listings FROM games WHERE id = ?", (game_id,)
            ).fetchone()[0]
            == ""
        )
    assert database.get_setting("sync_local_modified_at") == "2000-01-01T00:00:00Z"
    assert database.get_all_games()[0]["source_listings"] is None


def test_a_choice_bumps_the_sync_time():
    game_id = database.add_game("G", "", "https://f95zone.to/threads/100/")
    database.update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    database.update_game(game_id, {"source_listings": {"dlsite": "RJ01"}})
    assert database.get_setting("sync_local_modified_at") > "2000-01-01T00:00:00Z"
    assert database.get_all_games()[0]["source_listings"] == {"dlsite": "RJ01"}

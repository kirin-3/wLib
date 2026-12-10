# SPDX-License-Identifier: GPL-3.0-or-later
"""Series: columns, case join, limits, rename, bulk set and the bridge."""

from __future__ import annotations

import json

import pytest

from core import database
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
    get_series_names,
    get_setting,
    init_db,
    rename_series,
    set_games_series,
    update_game,
    update_setting,
)
from core.series import SeriesError


def _game(title: str, **fields: object) -> int:
    game_id = add_game(title, f"/games/{title}/game.sh")
    assert game_id is not None
    if fields:
        _ = update_game(game_id, fields)
    return game_id


def _series(game_id: int) -> tuple[str, str]:
    game = get_game(game_id) or {}
    return str(game["series"]), str(game["series_order"])


@pytest.fixture
def api() -> Api:
    init_db()
    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    return Api()


def test_migration_adds_the_columns_and_runs_again():
    init_db()
    game_id = _game("Old")
    conn = get_connection()
    try:
        conn.execute("DROP TRIGGER sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN series")
        conn.execute("ALTER TABLE games DROP COLUMN series_order")
        conn.commit()
    finally:
        conn.close()

    init_db()
    init_db()

    assert _series(game_id) == ("", "")
    assert "series" in SYNC_GAME_COLUMNS and "series_order" in SYNC_GAME_COLUMNS


def test_a_name_in_another_case_joins_the_existing_series():
    init_db()
    first = _game("Part 1", series="Summer Days", series_order="1")
    second = _game("Part 2", series="  summer   days ", series_order=" 2 ")

    assert _series(first) == ("Summer Days", "1")
    assert _series(second) == ("Summer Days", "2")
    assert get_series_names() == [{"name": "Summer Days", "count": 2}]


def test_letters_outside_ascii_join_by_case_too():
    """SQLite's NOCASE folds only ASCII; the library groups "Été" and "été"."""
    init_db()
    first = _game("Part 1", series="Été à Tokyo", series_order="1")
    second = _game("Part 2", series="ÉTÉ À TOKYO", series_order="2")
    assert _series(second) == ("Été à Tokyo", "2")
    assert get_series_names() == [{"name": "Été à Tokyo", "count": 2}]
    result = rename_series("été à tokyo", "Summer in Tokyo")
    assert result["name"] == "Summer in Tokyo"
    assert {_series(first)[0], _series(second)[0]} == {"Summer in Tokyo"}
    third = _game("Part 3")
    assert set_games_series([third], "summer IN tokyo")["name"] == "Summer in Tokyo"


def test_the_only_game_can_change_the_case_of_its_series():
    init_db()
    game_id = _game("Alone", series="summer days")
    _ = update_game(game_id, {"series": "Summer Days"})
    assert _series(game_id) == ("Summer Days", "")


def test_limits_refuse_long_names_and_positions():
    init_db()
    game_id = _game("Limits", series="Kept", series_order="1")

    with pytest.raises(SeriesError):
        _ = update_game(game_id, {"series": "x" * 81})
    with pytest.raises(SeriesError):
        _ = update_game(game_id, {"series_order": "y" * 21})

    assert _series(game_id) == ("Kept", "1")
    _ = update_game(game_id, {"series": "x" * 80, "series_order": "y" * 20})
    assert _series(game_id) == ("x" * 80, "y" * 20)


def test_a_series_change_bumps_the_sync_time():
    init_db()
    game_id = _game("Synced")
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    _ = update_game(game_id, {"series": "Saga"})
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    _ = update_game(game_id, {"series_order": "3"})
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"


def test_rename_into_another_series_joins_it():
    init_db()
    a = _game("A", series="Old Name", series_order="1")
    b = _game("B", series="Target", series_order="2")

    result = rename_series("old name", "TARGET")

    assert result["name"] == "Target"
    assert result["joined"] is True
    assert _series(a) == ("Target", "1")
    assert _series(b) == ("Target", "2")


def test_rename_keeps_positions_and_reports_the_old_values():
    init_db()
    a = _game("A", series="Saga", series_order="1")

    result = rename_series("Saga", "New Saga")

    assert result["joined"] is False
    assert result["before"] == [{"id": a, "series": "Saga", "series_order": "1"}]
    assert _series(a) == ("New Saga", "1")


@pytest.mark.parametrize(
    ("old", "requested", "target", "stored"),
    [
        ("Saga", "New Saga", "", "New Saga"),
        ("Été à Tokyo", "Summer", "", "Summer"),
        ("Saga", "TARGET", "Target", "Target"),
        ("Saga", "SAGA", "", "SAGA"),
    ],
)
def test_rename_updates_saved_smart_collection_series_rules(
    old: str, requested: str, target: str, stored: str
):
    init_db()
    game_id = _game("Part 1", series=old, series_order="1")
    if target:
        _ = _game("Part 2", series=target)
    presets = [
        {
            "name": "Included",
            "filterSeries": [old.upper(), "Other", "\u0000none"],
            "filterExcludedSeries": ["Unrelated"],
            "filterTags": [old],
            "futureField": {"keep": True},
        },
        {
            "name": "Excluded",
            "filterExcludedSeries": [f"  {old.lower()}  ", "Other"],
        },
        {"name": "Legacy", "filterEngines": ["Ren'Py"]},
    ]
    update_setting("library_filter_presets", json.dumps(presets))

    result = rename_series(old.lower(), requested)

    assert result["name"] == stored
    assert _series(game_id) == (stored, "1")
    presets[0]["filterSeries"] = [stored, "Other", "\u0000none"]
    presets[1]["filterExcludedSeries"] = [stored, "Other"]
    assert json.loads(get_setting("library_filter_presets")) == presets


@pytest.mark.parametrize("raw", ["not json", '"not a list"', "[]"])
def test_rename_leaves_unreadable_or_empty_presets_unchanged(raw: str):
    init_db()
    game_id = _game("Part 1", series="Saga")
    update_setting("library_filter_presets", raw)

    _ = rename_series("Saga", "New Saga")

    assert _series(game_id) == ("New Saga", "")
    assert get_setting("library_filter_presets") == raw


def test_remove_clears_positions_and_set_games_series_restores_them():
    init_db()
    ids = [_game(f"G{n}", series="Saga", series_order=str(n)) for n in range(4)]

    removed = rename_series("Saga", "")

    assert all(_series(game_id) == ("", "") for game_id in ids)
    assert get_series_names() == []
    before = removed["before"]
    assert isinstance(before, list)
    _ = set_games_series(
        ids,
        "Saga",
        {member["id"]: member["series_order"] for member in before},
    )
    assert [_series(game_id) for game_id in ids] == [("Saga", str(n)) for n in range(4)]


def test_bulk_set_keeps_positions_and_joins_by_case():
    init_db()
    a = _game("A", series="Saga", series_order="1")
    b = _game("B", series_order="7")

    result = set_games_series([b], "SAGA")

    assert result["name"] == "Saga"
    assert _series(a) == ("Saga", "1")
    assert _series(b) == ("Saga", "7")
    _ = set_games_series([a, b], "")
    assert _series(a) == ("", "1")


def test_bridge_refuses_bad_input(api: Api):
    game_id = _game("Bridge", series="Kept")

    assert api.update_game(game_id, {"series": "z" * 81})["error_code"] == (
        "invalid_series"
    )
    assert _series(game_id) == ("Kept", "")
    assert api.rename_series(None, "x")["success"] is False
    assert api.rename_series("", "x")["error_code"] == "invalid_series"
    assert api.rename_series("Kept", "z" * 81)["error_code"] == "invalid_series"
    assert api.set_games_series("1", "x")["success"] is False
    assert api.set_games_series([True], "x")["error_code"] == "game_not_found"
    assert api.set_games_series([game_id], "x", {"1": 5})["success"] is False
    assert api.set_games_series([game_id], "x", [])["success"] is False
    assert _series(game_id) == ("Kept", "")


def test_bridge_round_trip(api: Api):
    a = _game("A")
    b = _game("B")

    assert api.set_games_series([a, b], "Saga")["success"] is True
    assert api.get_series_names() == {
        "success": True,
        "series": [{"name": "Saga", "count": 2}],
    }
    renamed = api.rename_series("saga", "Epic")
    assert renamed["success"] is True and renamed["name"] == "Epic"
    assert _series(a) == ("Epic", "")
    assert database.get_series_names() == [{"name": "Epic", "count": 2}]

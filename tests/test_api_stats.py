# SPDX-License-Identifier: GPL-3.0-or-later
"""The bridge of the Stats page."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

import pytest

from core import database
from core.api import Api
from core.api_mixins.base import (
    SOURCES_RESOLVED_ONCE_SETTING,
    SOURCE_TAGS_MERGED_ONCE_SETTING,
)
from core.catalog import CatalogClient
from core.database import init_db, update_setting


@pytest.fixture
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Api:
    monkeypatch.setattr("core.database.DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    init_db()
    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    monkeypatch.setattr(
        CatalogClient, "start_background", lambda self, force=False: True
    )
    return Api()


def played(title: str, hours: int = 1, day: str = "2026-05-01") -> int:
    game_id = database.add_game(title, "")
    with closing(database.get_connection()) as conn, conn:
        conn.execute(
            "INSERT INTO play_sessions (game_id, version, started_at, duration_seconds) VALUES (?, '1.0', ?, ?)",
            (game_id, f"{day}T12:00:00+00:00", hours * 3600),
        )
        conn.execute(
            "UPDATE games SET playtime_seconds = ? WHERE id = ?",
            (hours * 3600, game_id),
        )
    return game_id


def removed(title: str, hours: int = 1) -> str:
    before = {game.uid for game in database.get_stats_records()}
    database.delete_game(played(title, hours))
    (uid,) = {game.uid for game in database.get_stats_records()} - before - {""}
    return uid


def no_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail() -> None:
        raise AssertionError("read while Stats is off")

    monkeypatch.setattr(database, "get_stats_records", fail)


def test_the_three_periods(api: Api) -> None:
    played("A", 2)
    played("B", 3, "2027-01-05")
    assert api.get_play_stats()["totals"]["seconds"] == 5 * 3600
    year = api.get_play_stats("year", 2026)
    assert year["success"] is True
    assert year["period"] == {"kind": "year", "year": 2026, "month": 0}
    assert year["totals"]["seconds"] == 2 * 3600
    month = api.get_play_stats("month", 2027.0, 1.0)
    assert month["period"] == {"kind": "month", "year": 2027, "month": 1}
    assert month["totals"]["seconds"] == 3 * 3600
    assert month["today"] == datetime.now().date().isoformat()
    json.dumps([year, month])


@pytest.mark.parametrize(
    "args",
    [
        ("week", 2026, 1),
        (None, 2026, 1),
        (["all"], 2026, 1),
        ("year", "2026", 0),
        ("year", None, 0),
        ("year", True, 0),
        ("year", 0, 0),
        ("year", 10_000, 0),
        ("year", 2026.5, 0),
        ("year", float("nan"), 0),
        ("month", 2026, 0),
        ("month", 2026, 13),
        ("month", 2026, "5"),
        ("month", 2026, {}),
    ],
)
def test_a_wrong_period_is_refused(
    api: Api, monkeypatch: pytest.MonkeyPatch, args: tuple[object, ...]
) -> None:
    no_reads(monkeypatch)
    answer = api.get_play_stats(*args)
    assert answer["success"] is False
    assert answer["error_code"] == "bad_period"


@pytest.mark.parametrize("args", [("year", 1), ("year", 9999), ("month", 9999, 12)])
def test_the_first_and_last_year(api: Api, args: tuple[object, ...]) -> None:
    assert api.get_play_stats(*args)["success"] is True


def test_nothing_is_read_while_stats_is_off(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert api.save_settings({"stats_enabled": False})["success"] is True
    no_reads(monkeypatch)
    assert api.get_play_stats()["error_code"] == "stats_off"
    assert api.get_play_stats("month", 2026, 13)["error_code"] == "stats_off"


def test_a_failed_read_is_an_answer(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail() -> None:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(database, "get_stats_records", fail)
    answer = api.get_play_stats()
    assert answer["error_code"] == "read_failed"
    assert "disk I/O error" in str(answer["error"])


def test_forget_one_game(api: Api) -> None:
    first, second = removed("A", 1), removed("B", 2)
    assert api.get_settings()["removed_games_count"] == 2
    assert api.forget_removed_game(first) == {"success": True}
    answer = api.get_play_stats()
    assert [game["uid"] for game in answer["removed"]] == [second]
    assert answer["totals"]["seconds"] == 2 * 3600
    assert [game["title"] for game in answer["games"]] == ["B"]
    assert api.forget_removed_game(first)["error_code"] == "not_found"


@pytest.mark.parametrize("uid", [None, 5, "", "nonsense", "f" * 32, ["a"], {}])
def test_forget_an_unknown_game(api: Api, uid: object) -> None:
    removed("A")
    assert api.forget_removed_game(uid)["error_code"] == "not_found"
    assert api.get_settings()["removed_games_count"] == 1


def test_forget_all_games(api: Api) -> None:
    played("Here")
    removed("A")
    removed("B")
    assert api.forget_removed_games() == {"success": True, "forgotten": 2}
    assert api.forget_removed_games() == {"success": True, "forgotten": 0}
    answer = api.get_play_stats()
    assert answer["removed"] == []
    assert answer["totals"]["games"] == 1


def test_forget_while_stats_is_off(api: Api) -> None:
    first = removed("A")
    removed("B")
    removed("C")
    assert api.save_settings({"stats_enabled": False})["success"] is True
    assert api.get_settings()["removed_games_count"] == 3
    assert api.forget_removed_game(first) == {"success": True}
    assert api.forget_removed_games() == {"success": True, "forgotten": 2}


def test_the_history_is_there_again_after_off_and_on(api: Api) -> None:
    removed("A")
    api.save_settings({"stats_enabled": False})
    api.save_settings({"stats_enabled": True})
    assert len(api.get_play_stats()["removed"]) == 1


def test_a_failed_forget_is_an_answer(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    uid = removed("A")

    def fail(*_args: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(database, "forget_removed_game", fail)
    monkeypatch.setattr(database, "forget_removed_games", fail)
    for answer in (api.forget_removed_game(uid), api.forget_removed_games()):
        assert answer["success"] is False
        assert answer["error_code"] == "write_failed"
        assert "database is locked" in str(answer["error"])

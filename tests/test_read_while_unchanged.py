# SPDX-License-Identifier: GPL-3.0-or-later
"""An idle wLib does not open an unchanged database again (core/database.py)."""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing

import pytest

from core import database
from core.api import Api


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """One entry for each connection from now on."""
    database.init_db()
    made: list[int] = []
    real = database.get_connection

    def counting() -> sqlite3.Connection:
        made.append(1)
        return real()

    monkeypatch.setattr(database, "get_connection", counting)
    return made


def _settle(seconds: float = 60) -> None:
    """Let the last change of the database be this long ago."""
    moment = time.time() - seconds
    os.utime(database.DB_PATH, (moment, moment))


def test_a_setting_is_read_once_while_nothing_changes(opened: list[int]) -> None:
    database.update_setting("alpha", "1")
    _settle()
    opened.clear()
    assert [database.get_setting("alpha") for _ in range(3)] == ["1"] * 3
    assert [database.get_setting("missing") for _ in range(3)] == [None] * 3
    assert len(opened) == 2


def test_every_change_is_seen(opened: list[int]) -> None:
    database.update_setting("alpha", "1")
    _settle()
    assert database.get_setting("alpha") == "1"
    database.update_setting("alpha", "2")
    assert database.get_setting("alpha") == "2"
    _settle(50)
    assert database.get_setting("alpha") == "2"
    # Another process, for example the Steam runner, with the same length.
    with closing(sqlite3.connect(database.DB_PATH)) as conn:
        _ = conn.execute("UPDATE settings SET value = '3' WHERE key = 'alpha'")
        conn.commit()
    assert database.get_setting("alpha") == "3"


def test_a_fresh_change_is_not_kept(opened: list[int]) -> None:
    # Two changes within the resolution of a file time look like one.
    database.update_setting("alpha", "1")
    opened.clear()
    _ = database.get_setting("alpha")
    _ = database.get_setting("alpha")
    assert len(opened) == 2


def test_a_time_in_the_future_is_not_trusted(opened: list[int]) -> None:
    database.update_setting("alpha", "1")
    _settle(-3600)
    opened.clear()
    _ = database.get_setting("alpha")
    _ = database.get_setting("alpha")
    assert len(opened) == 2


def test_changes_in_the_wal_file_are_seen(opened: list[int]) -> None:
    database.update_setting("alpha", "1")
    _settle()
    assert database.get_setting("alpha") == "1"
    with closing(sqlite3.connect(database.DB_PATH)) as other:
        _ = other.execute("UPDATE settings SET value = '2' WHERE key = 'alpha'")
        other.commit()
        # The change is only in the WAL file: the main file has its old time.
        assert os.path.exists(database.DB_PATH + "-wal")
        assert database.get_setting("alpha") == "2"


def test_a_failed_read_is_not_kept(opened: list[int]) -> None:
    _settle()
    answers: list[Callable[[], int]] = [lambda: 1 // 0, lambda: 7]
    with pytest.raises(ZeroDivisionError):
        _ = database.read_while_unchanged("x", answers[0])
    assert database.read_while_unchanged("x", answers[1]) == 7


def test_an_idle_wlib_does_not_open_the_database(
    opened: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    game = database.add_game(
        "Game", "/g/game.sh", f95_url="https://f95zone.to/threads/1/"
    )
    assert game
    api = Api()
    api._games_to_check = None

    def idle() -> None:
        _ = api.library_sync.status()
        _ = api.get_update_status()
        _ = api.get_download_queue()
        _ = api.get_move_status()
        _ = api.get_running_games()
        _ = api._background._tray_state()

    _settle()
    idle()
    opened.clear()
    idle()
    assert opened == []


def test_the_tray_offers_a_check_when_one_of_many_games_can_be_checked(
    opened: list[int],
) -> None:
    for number in range(230):
        _ = database.add_game(f"Game {number}", "")
    api = Api()
    assert api.has_games_to_check() is False
    _ = database.add_game("Last", "", f95_url="https://f95zone.to/threads/1/")
    # The answer counts for a minute.
    assert api.has_games_to_check() is False
    api._games_to_check = None
    assert api.has_games_to_check() is True

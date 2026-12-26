# SPDX-License-Identifier: GPL-3.0-or-later
"""The library list that a start builds while its window loads."""

from __future__ import annotations

import sys
import threading

import pytest

from core import database
from core.api import Api
from core.first_library import FirstLibrary


@pytest.fixture
def library():
    database.init_db()
    game_id = database.add_game("Alpha", "/games/alpha/Alpha.exe")
    assert game_id is not None
    return game_id


def test_prepared_answer_is_handed_out_once(library):
    prepared = FirstLibrary[list[str]]()
    prepared.start(lambda: ["answer"])
    assert prepared.take() == ["answer"]
    assert prepared.take() is None


def test_nothing_prepared():
    assert FirstLibrary[list[str]]().take() is None


def test_a_change_after_the_build_drops_the_answer(library):
    built = threading.Event()

    def build() -> list[str]:
        built.set()
        return ["old"]

    prepared = FirstLibrary[list[str]]()
    prepared.start(build)
    assert built.wait(10)
    database.update_setting("changed", "1")
    assert prepared.take() is None


def test_a_change_during_the_build_drops_the_answer(library):
    def build() -> list[str]:
        database.update_setting("changed", "1")
        return ["old"]

    prepared = FirstLibrary[list[str]]()
    prepared.start(build)
    assert prepared.take() is None


def test_an_answer_that_nobody_asks_for_is_dropped(library):
    prepared = FirstLibrary[list[str]](keep_seconds=0.01)
    prepared.start(lambda: ["answer"])
    thread = prepared._thread
    assert thread is not None
    thread.join(10)
    assert not thread.is_alive()
    assert prepared.take() is None


def test_a_failed_build_leaves_the_work_to_the_caller(library):
    before = sys.getswitchinterval()

    def build() -> list[str]:
        raise OSError("disk")

    prepared = FirstLibrary[list[str]]()
    prepared.start(build)
    assert prepared.take() is None
    assert sys.getswitchinterval() == before


def test_first_get_games_uses_the_prepared_list(library, monkeypatch):
    api = Api()
    expected = api.get_games()
    api.prepare_first_library()
    assert api._first_library._thread is not None
    # Built by the thread, not by the call.
    real, callers = api._library_records, []

    def records() -> list[dict[str, object]]:
        callers.append(threading.current_thread().name)
        return real()

    monkeypatch.setattr(api, "_library_records", records)
    answer = api.get_games("")
    assert answer["games"] == expected
    assert callers.count("MainThread") == 0
    assert api.get_games() == expected
    assert callers.count("MainThread") == 1

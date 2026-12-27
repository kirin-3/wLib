# SPDX-License-Identifier: GPL-3.0-or-later
"""An open Settings page saves the list it knows; a sync may have changed it."""

import pytest

from core import database
from core.api import Api


@pytest.fixture
def api():
    database.init_db()
    database.update_custom_play_statuses(["Mine", "Shelved"])
    game_id = database.add_game("Game", "")
    assert game_id is not None
    database.update_game(game_id, {"play_status": "Shelved"})
    return Api()


def save(api: Api, wanted: list[str], known: object) -> None:
    result = api.save_settings(
        {"custom_play_statuses": wanted, "custom_play_statuses_known": known}
    )
    assert result["success"] is True


def status_of_the_game() -> object:
    return database.get_all_games()[0]["play_status"]


def test_a_status_that_the_page_did_not_know_stays_with_its_games(api):
    save(api, ["Mine", "Later"], ["Mine"])
    assert database.get_custom_play_statuses() == ["Mine", "Later", "Shelved"]
    assert status_of_the_game() == "Shelved"


def test_a_status_that_the_user_removes_goes(api):
    save(api, ["Mine"], ["Mine", "shelved"])
    assert database.get_custom_play_statuses() == ["Mine"]
    assert status_of_the_game() == "Not Started"


def test_a_status_that_a_sync_removed_does_not_come_back(api):
    save(api, ["Mine", "Gone", "Later"], ["Mine", "Gone"])
    assert database.get_custom_play_statuses() == ["Mine", "Later", "Shelved"]


def test_the_same_name_from_both_computers_is_kept_once(api):
    save(api, ["Mine", "shelved"], ["Mine"])
    assert database.get_custom_play_statuses() == ["Mine", "shelved"]
    assert str(status_of_the_game()).casefold() == "shelved"


@pytest.mark.parametrize("known", [None, "Mine", 5, {}])
def test_without_a_known_list_the_sent_list_replaces_all(api, known):
    save(api, ["Mine"], known)
    assert database.get_custom_play_statuses() == ["Mine"]
    assert status_of_the_game() == "Not Started"


def test_the_known_list_is_not_stored(api):
    save(api, ["Mine"], ["Mine"])
    assert database.get_setting("custom_play_statuses_known") is None

# SPDX-License-Identifier: GPL-3.0-or-later
"""The repeating checks on a real `Api` (core/api_mixins/schedule.py)."""

from __future__ import annotations

import time
from collections.abc import Callable

import pytest

from core import source_choices
from core.api import Api
from core.database import add_game, get_setting, init_db, update_setting


@pytest.fixture
def make_api(monkeypatch) -> Callable[[], Api]:
    monkeypatch.setattr("core.background_schedule.has_network", lambda: True)

    def make() -> Api:
        init_db()
        update_setting("onboarding", "done")
        api = Api()
        monkeypatch.setattr(api, "_start_catalog", lambda: False)
        monkeypatch.setattr(
            api,
            "_fetch_app_release",
            lambda: {"success": True, "version": "v9.9.9"},
        )
        api.window = object()  # pyright: ignore[reportAttributeAccessIssue]
        return api

    return make


def _answers(monkeypatch, api: Api, *, good: bool = True) -> list[str]:
    asked: list[str] = []

    def check(urls, callback):
        for url in urls:
            asked.append(url)
            callback(url, {"success": good, "version": "2.0"})
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", check)
    return asked


def _wait(api: Api) -> None:
    deadline = time.monotonic() + 5
    while api.get_update_status()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)
    assert api.get_update_status()["running"] is False


def _games(count: int) -> list[int]:
    init_db()
    return [
        add_game(f"Game {number}", "", f95_url=f"https://f95zone.to/threads/{number}/")
        for number in range(1, count + 1)
    ]


def test_a_due_check_runs_and_is_not_due_again(make_api, monkeypatch):
    _games(2)
    api = make_api()
    asked = _answers(monkeypatch, api)
    schedule = api.build_schedule()
    schedule.tick()
    _wait(api)
    assert len(asked) == 2
    assert get_setting("last_update_check")
    schedule.tick()
    assert api.get_update_status()["running"] is False
    assert len(asked) == 2


def test_a_failed_check_stays_due_but_waits_also_after_a_restart(make_api, monkeypatch):
    _games(1)
    api = make_api()
    asked = _answers(monkeypatch, api, good=False)
    api.build_schedule().tick()
    _wait(api)
    assert len(asked) == 1
    assert not get_setting("last_update_check")
    assert get_setting("last_update_check_try")
    second = make_api()
    asked = _answers(monkeypatch, second)
    second.build_schedule().tick()
    _wait(second)
    assert asked == []
    # An hour later.
    update_setting("last_update_check_try", "2026-01-01T00:00:00+00:00")
    second.build_schedule().tick()
    _wait(second)
    assert len(asked) == 1


def test_failures_in_a_row_and_a_cancel_are_counted(make_api, monkeypatch):
    _games(1)
    api = make_api()
    _ = _answers(monkeypatch, api, good=False)
    for count in ("1", "2"):
        assert api.check_all_updates(automatic=True)["success"] is True
        _wait(api)
        assert get_setting("last_update_check_failures") == count
    _ = _answers(monkeypatch, api)
    assert api.check_all_updates()["success"] is True
    _wait(api)
    assert get_setting("last_update_check_failures") == "0"

    def cancelled(user):
        def check(*_args, **_kwargs):
            if user:
                api.cancel_update_check()
            else:
                # Local only goes on: wLib itself stops the check.
                api._update_cancelled = True
            return {}

        monkeypatch.setattr(api.scraper, "check_versions", check)

    # The user stops a check that they started: nothing changes.
    cancelled(user=True)
    assert api.check_all_updates()["success"] is True
    _wait(api)
    assert get_setting("last_update_check_failures") == "0"
    cancelled(user=False)
    assert api.check_all_updates(automatic=True)["success"] is True
    _wait(api)
    assert get_setting("last_update_check_failures") == "0"
    cancelled(user=True)
    assert api.check_all_updates(automatic=True)["success"] is True
    _wait(api)
    assert get_setting("last_update_check_failures") == "cancelled"


def test_a_failed_manual_check_also_holds_the_automatic_one_back(make_api, monkeypatch):
    _games(1)
    api = make_api()
    asked = _answers(monkeypatch, api, good=False)
    assert api.check_all_updates()["success"] is True
    _wait(api)
    api.build_schedule().tick()
    _wait(api)
    assert len(asked) == 1


def test_local_only_stops_games_and_catalog(make_api, monkeypatch):
    _games(1)
    api = make_api()
    asked = _answers(monkeypatch, api)
    catalog: list[int] = []
    monkeypatch.setattr(api, "_start_catalog", lambda: catalog.append(1))
    update_setting("local_only", "true")
    api.build_schedule().tick()
    assert (asked, catalog) == ([], [])
    # wLib's own release is separate from Local only.
    assert api.get_known_app_release()["version"] == "v9.9.9"
    update_setting("local_only", "false")
    api.build_schedule().tick()
    _wait(api)
    assert (len(asked), len(catalog)) == (1, 1)


def test_the_first_setup_stops_games_and_catalog(make_api, monkeypatch):
    _games(1)
    api = make_api()
    asked = _answers(monkeypatch, api)
    catalog: list[int] = []
    monkeypatch.setattr(api, "_start_catalog", lambda: catalog.append(1))
    source_choices.set_setup_hold(True)
    try:
        api.build_schedule().tick()
    finally:
        source_choices.set_setup_hold(False)
    assert (asked, catalog) == ([], [])


def test_no_second_check_while_one_runs(make_api, monkeypatch):
    import threading

    _games(1)
    api = make_api()
    release = threading.Event()
    asked: list[int] = []

    def check(urls, callback):
        asked.append(1)
        assert release.wait(5)
        callback(urls[0], {"success": True, "version": "2.0"})
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", check)
    schedule = api.build_schedule()
    schedule.tick()
    schedule.tick()
    schedule.tick()
    release.set()
    _wait(api)
    assert asked == [1]


def test_only_a_check_of_every_game_moves_the_next_automatic_one(make_api, monkeypatch):
    first, second = _games(2)
    api = make_api()
    _ = _answers(monkeypatch, api)
    assert api.check_all_updates([first])["success"] is True
    _wait(api)
    assert not get_setting("last_update_check")
    assert not get_setting("last_update_check_try")
    # A first import checks its games by id: that is every game.
    assert api.check_all_updates([first, second])["success"] is True
    _wait(api)
    assert get_setting("last_update_check")


def test_the_daily_look_replaces_the_known_release(
    make_api, monkeypatch, posted_events
):
    api = make_api()
    assert api.get_known_app_release() == {"success": True, "version": ""}
    schedule = api.build_schedule()
    schedule.tick()
    assert api.get_known_app_release()["version"] == "v9.9.9"
    assert ("wlib-app-release", {"version": "v9.9.9"}) in posted_events
    posted_events.clear()

    answers: list[dict[str, object]] = [
        {"success": False, "error": "timed out"},
        {"success": True, "version": "v9.9.9"},
        {"success": True, "version": "v10.0.0"},
    ]
    monkeypatch.setattr(api, "_fetch_app_release", lambda: answers.pop(0))
    schedule.tick()
    assert len(answers) == 3, "not due within a day"

    def next_day() -> None:
        api._app_release_at = time.time() - 90_000
        api._app_release_failed_at = None
        api.build_schedule().tick()

    next_day()
    # The last good answer stays after a failure.
    assert api.check_app_updates()["version"] == "v9.9.9"
    assert api._app_release_failed_at is not None
    next_day()
    assert ("wlib-app-release", {"version": "v9.9.9"}) not in posted_events
    next_day()
    assert api.check_app_updates()["version"] == "v10.0.0"
    assert ("wlib-app-release", {"version": "v10.0.0"}) in posted_events


@pytest.mark.parametrize(
    ("state", "looks"),
    [("idle", 1), ("failed", 1)]
    + [
        (state, 0)
        for state in (
            "downloading",
            "verifying",
            "staging",
            "ready",
            "waiting_idle",
            "waiting_installer",
            "manual_install",
            "restarting",
        )
    ],
)
def test_no_look_for_a_release_during_an_app_update(
    make_api, monkeypatch, state, looks
):
    api = make_api()
    asked: list[int] = []
    monkeypatch.setattr(api, "_refresh_app_release", lambda: asked.append(1))
    api._app_update_set(state=state)
    api.build_schedule().tick()
    assert len(asked) == looks


def test_the_first_tick_waits_for_the_library_or_two_minutes(make_api, monkeypatch):
    from core.background_schedule import BackgroundSchedule

    waits: list[Callable[[], object]] = []
    monkeypatch.setattr(
        BackgroundSchedule, "start", lambda self, wait: waits.append(wait)
    )
    slept: list[float] = []
    monkeypatch.setattr(
        BackgroundSchedule, "sleep", lambda self, seconds: slept.append(seconds)
    )
    api = make_api()
    _ = api.report_first_library_load()
    api.start_schedule()
    api.start_schedule()
    assert len(waits) == 1
    assert waits[0]() is True
    assert slept == []
    hidden = make_api()
    hidden.start_schedule(hidden=True)
    _ = waits[1]()
    assert slept == [120.0]
    hidden.stop_schedule()

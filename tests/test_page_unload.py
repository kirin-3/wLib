# SPDX-License-Identifier: GPL-3.0-or-later
"""Unloading the page of a window in the tray (core/ui_events.py,
core/page_unload.py)."""

# ruff: noqa: F811  (fixtures)

import json
import threading

import pytest

from core import ui_events
from core.api import Api
from core.page_unload import MAX_STATE_BYTES, PageUnload
from core.running_work import WorkItem
from tests.test_ui_events import (  # noqa: F401
    ExposableWindow,
    FakePage,
    process_until,
    qt_app,
    state,
)


class Page(FakePage):
    def __init__(self):
        super().__init__()
        self.reloads = 0
        self.accept_discard = True

    def setLifecycleState(self, value):  # noqa: N802
        if getattr(value, "name", "") == "Discarded" and not self.accept_discard:
            return
        super().setLifecycleState(value)

    def triggerAction(self, _action):  # noqa: N802
        self.reloads += 1

    @property
    def life(self):
        return getattr(self.state, "name", self.state)


class Setup:
    def __init__(self, app, events, monkeypatch):
        for name, value in (
            ("FREEZE_AFTER_MS", 10),
            ("UNLOAD_AFTER_MS", 40),
            ("UNLOAD_RETRY_MS", 20),
            ("LOAD_LIMIT_MS", 60),
        ):
            monkeypatch.setattr(ui_events, name, value)
        self.app = app
        self.events = events
        self.page = Page()
        self.window = ExposableWindow()
        self.needed = ""
        self.rule = PageUnload(lambda: self.needed)
        events.set_unload_rule(self.rule)
        events.attach(lambda: self.page, lambda: self.window.native)
        events.mark_loaded()

    def wait(self, done=lambda: False, seconds=0.25):
        process_until(self.app, done, seconds)

    def hide(self, state=None, **report):
        self.window.show(False)
        self.rule.report(**{"allowed": True, "reason": "", "state": state or {}})
        if report:
            self.rule.report(**{"allowed": True, "reason": "", "state": {}, **report})

    def unload(self, state=None):
        self.hide(state)
        self.wait(lambda: self.page.life == "Discarded", 2)
        assert self.page.life == "Discarded"

    @property
    def names(self):
        return [script.split('"')[1] for script, _main in self.page.scripts]


@pytest.fixture
def setup(qt_app, state, monkeypatch):  # noqa: F811
    return Setup(qt_app, state, monkeypatch)


def test_a_page_in_the_tray_is_unloaded_and_loads_again(setup, capsys):
    setup.unload({"path": "/discover"})
    assert setup.page.log == ["visible=False", "state=Frozen", "state=Discarded"]
    # The next page gets the state, a second try too, and only after an unload.
    setup.window.show(True)
    assert setup.page.log[3:] == ["state=Active", "visible=True"]
    expected = {"success": True, "resumed": True, "state": {"path": "/discover"}}
    assert setup.rule.take_resume() == expected == setup.rule.take_resume()
    setup.events.mark_loaded()
    setup.wait(seconds=0.15)
    assert setup.page.reloads == 0 and setup.page.life == "Active"
    assert "Page unloaded while the window is in the tray" in capsys.readouterr().out
    setup.rule.report(False, "a dialog is open", {})
    assert setup.rule.take_resume()["resumed"] is False


def test_the_first_load_of_wlib_resumes_nothing(setup):
    assert setup.rule.take_resume() == {
        "success": True,
        "resumed": False,
        "state": None,
    }


def test_no_answer_means_no(setup, capsys):
    setup.window.show(False)
    setup.wait()
    assert setup.page.life == "Frozen"
    out = capsys.readouterr().out
    # Said once, not at each try.
    assert out.count("The hidden page stays loaded: the page has not answered.") == 1


@pytest.mark.parametrize(
    "report",
    [
        {"allowed": False, "reason": "a dialog is open"},
        {"state": {"big": "x" * MAX_STATE_BYTES}},
        {"state": {"bad": object()}},
    ],
)
def test_the_page_says_no(setup, report):
    setup.hide(**report)
    setup.wait()
    assert setup.page.life == "Frozen"


def test_the_backend_says_no_until_its_work_ends(setup):
    setup.needed = "download work runs"
    setup.hide()
    setup.wait()
    assert setup.page.life == "Frozen"
    setup.needed = ""
    setup.wait(lambda: setup.page.life == "Discarded", 2)
    assert setup.page.life == "Discarded"


def test_a_page_that_froze_during_a_request_answers_again(setup, monkeypatch):
    from core.page_unload import REQUEST_OPEN

    monkeypatch.setattr(ui_events, "ASK_AGAIN_MS", 30)
    setup.hide(allowed=False, reason=REQUEST_OPEN)
    setup.wait(lambda: "state=Active" in setup.page.log, 2)
    assert setup.page.log[:3] == ["visible=False", "state=Frozen", "state=Active"]
    # The page runs hidden for a moment and says yes now.
    setup.rule.report(True, "", {})
    setup.wait(lambda: setup.page.life == "Discarded", 2)
    assert setup.page.life == "Discarded" and "visible=True" not in setup.page.log


def test_a_minimized_page_is_never_unloaded(setup, monkeypatch):
    monkeypatch.setattr(ui_events, "_exposure_means_minimized", lambda: True)
    setup.window.expose(False)
    setup.rule.report(True, "", {})
    setup.wait()
    assert setup.page.life == "Frozen"
    # Minimized first, then closed to the tray: the frozen page's answer counts.
    setup.window.show(False)
    setup.wait(lambda: setup.page.life == "Discarded", 2)
    assert setup.page.life == "Discarded"


def test_opening_in_time_keeps_the_page(setup):
    setup.hide()
    setup.wait(lambda: setup.page.life == "Frozen", 2)
    setup.window.show(True)
    # The answer of before says nothing about what the user does now.
    assert setup.rule.may_unload() is False
    setup.wait()
    assert setup.page.life == "Active"


def test_a_window_that_opens_during_the_question_keeps_its_page(setup):
    asked, answer = threading.Event(), threading.Event()

    def idle():
        asked.set()
        assert answer.wait(5)
        return ""

    setup.rule._idle = idle
    setup.hide()
    setup.wait(asked.is_set, 2)
    setup.window.show(True)
    answer.set()
    setup.wait()
    assert setup.page.life == "Active"


def test_a_page_that_loads_is_not_frozen(setup):
    setup.unload()
    setup.window.show(True)
    setup.window.show(False)
    setup.wait(seconds=0.05)
    assert setup.page.life == "Active"


def test_events_wait_for_the_new_page_in_order(setup):
    setup.hide()
    setup.wait(lambda: setup.page.life == "Frozen", 2)
    # Held by the frozen page.
    ui_events.post_event("wlib-launch-error", {"error": "one"})
    ui_events.post_event("wlib-refresh-library", {"gameIds": [1]})
    setup.wait(lambda: setup.page.life == "Discarded", 2)
    # While there is no page.
    ui_events.post_event("wlib-extension-add", {"url": "two"})
    ui_events.post_event("wlib-playtime-tick", {"gameId": 1, "isFinal": True})
    trial = {"gameId": 1, "isFinal": True, "updateTrial": {"targetId": 2}}
    ui_events.post_event("wlib-playtime-tick", trial)
    ui_events.post_event("wlib-refresh-library")
    setup.wait(seconds=0.05)
    assert setup.page.scripts == []
    setup.window.show(True)
    # The new page may have read the library before this change.
    ui_events.post_event("wlib-refresh-library")
    setup.wait(seconds=0.02)
    assert setup.page.scripts == []
    setup.events.mark_loaded()
    setup.wait(lambda: len(setup.page.scripts) == 4, 2)
    assert setup.names == [
        "wlib-launch-error",
        "wlib-extension-add",
        "wlib-playtime-tick",
        "wlib-refresh-library",
    ]


def test_a_script_on_its_way_to_the_page_that_goes_waits(setup):
    setup.unload()
    setup.events._dispatcher.run_script(ui_events.event_script("wlib-open-page", {}))
    setup.events._dispatcher.run_script(ui_events.event_script("wlib-refresh-library"))
    assert setup.events.queued() == [ui_events.event_script("wlib-open-page", {})]


def test_old_ticks_do_not_push_out_what_matters(setup):
    setup.unload()
    ui_events.post_event("wlib-launch-error", {"error": "x"})
    for n in range(ui_events.MAX_QUEUED_EVENTS * 2):
        ui_events.post_event("wlib-playtime-tick", {"gameId": 1, "seconds": n})
    assert len(setup.events.queued()) == 1


def test_a_page_that_does_not_load_is_loaded_once_more(setup):
    setup.unload({"path": "/"})
    setup.window.show(True)
    setup.wait(lambda: setup.page.reloads > 0, 2)
    setup.wait(seconds=0.2)
    assert setup.page.reloads == 1
    assert setup.rule.take_resume()["resumed"] is True


def test_qt_can_refuse(setup):
    setup.page.accept_discard = False
    setup.hide()
    setup.wait()
    assert setup.page.life == "Frozen"
    ui_events.post_event("wlib-launch-error", {"error": "x"})
    setup.wait(seconds=0.05)
    setup.window.show(True)
    setup.wait(lambda: len(setup.page.scripts) == 1, 2)
    assert setup.names == ["wlib-launch-error"]


# --- the bridge and the rule of the backend ---------------------------------


@pytest.fixture
def api(monkeypatch):
    from unittest.mock import MagicMock

    api = Api()
    api._background.close = MagicMock(asking=False)
    return api


def test_the_page_reports_through_the_bridge(api):
    page = api._background.page
    assert api.take_page_resume()["resumed"] is False
    api.report_page_state(True, "", {"path": "/"})
    assert page.may_unload() is True
    for wrong in (("yes", "", {}), (True, "", None), (True, "", [1]), (1, "", {}), ()):
        api.report_page_state(*wrong)
        assert page.may_unload() is False, wrong
    api.report_page_state(True, None, {"path": "/", "values": {"a": [1, "é"]}})
    assert page.unloaded() is True
    answer = api.take_page_resume()
    assert json.loads(json.dumps(answer))["state"]["values"] == {"a": [1, "é"]}


def test_what_the_backend_needs_the_page_for(api, monkeypatch):
    from core import background

    page = api._background.page
    api.report_page_state(True, "", {})
    assert page.may_unload() is True
    work = [WorkItem("download", 1)]
    monkeypatch.setattr(background, "running_work", lambda _api: work)
    assert page.may_unload() is False
    work.clear()
    monkeypatch.setattr(api, "_app_update_state", lambda: "waiting_idle")
    assert page.may_unload() is False
    monkeypatch.setattr(api, "_app_update_state", lambda: "failed")
    assert page.may_unload() is True
    api._background.close.asking = True
    assert page.may_unload() is False
    api._background.close.asking = False

    def broken(_api):
        raise RuntimeError("no database")

    monkeypatch.setattr(background, "running_work", broken)
    assert page.may_unload() is False


# --- another language -----------------------------------------------------------


def test_a_visible_page_loads_again_and_continues(api, monkeypatch):
    from core import i18n

    queries = []
    works = True
    monkeypatch.setattr(
        ui_events, "load_page", lambda query: queries.append(query) or works
    )
    old = {"path": "/settings", "values": {"a": 1}, "scroll": {"main": 40}}
    assert api.load_page_again(old) == {"success": True}
    assert queries == [i18n.page_query()]
    # Chromium hides the old page before it goes, so that one still reports.
    api.report_page_state(True, "", {"path": "/settings"})
    assert api._background.page.may_unload() is False
    answer = api.take_page_resume()
    assert (answer["resumed"], answer["state"]) == (True, old)
    # The next answer of the new page ends it.
    api.report_page_state(False, "x", {})
    assert api.take_page_resume()["resumed"] is False

    works = False
    assert api.load_page_again(old)["success"] is False
    assert api.take_page_resume()["resumed"] is False
    api.report_page_state(True, "", {"path": "/"})
    assert api._background.page.may_unload() is True


@pytest.mark.parametrize("wrong", [None, [1], "x", {"a": "x" * MAX_STATE_BYTES}])
def test_a_state_that_is_none_loads_a_fresh_page(api, monkeypatch, wrong):
    monkeypatch.setattr(ui_events, "load_page", lambda _query: True)
    assert api.load_page_again(wrong)["success"] is True
    assert api.take_page_resume()["resumed"] is False

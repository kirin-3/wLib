# SPDX-License-Identifier: GPL-3.0-or-later
"""What closing the window does (core/app_close.py)."""

import threading
import time

import pytest

from core.app_close import (
    ASK_SECONDS,
    CloseController,
    CloseEffects,
    decide_close,
    normalize_choice,
)
from core.running_work import WorkItem

WORK = [WorkItem("download", 1, titles=("Alpha",))]


class App:
    """The app around a controller, with a fake clock and no thread."""

    def __init__(self, choice="ask", work=WORK, tray=True, gaming=False):
        self.now = 100.0
        self.work = list(work)
        self.tray = tray
        self.calls: list[str] = []
        self.asked: list[list[WorkItem]] = []
        self.notified: list[list[WorkItem]] = []
        self.close = CloseController(
            CloseEffects(
                work=lambda: self.work,
                hide=lambda: self.calls.append("hide"),
                show=lambda: self.calls.append("show"),
                destroy=self.destroy,
                ask=lambda work: self.asked.append(list(work)),
                tray_available=lambda: self.tray,
                gaming_mode=lambda: gaming,
                notify_running=lambda work: self.notified.append(list(work)),
            ),
            choice,
            clock=lambda: self.now,
            run_thread=False,
        )

    def destroy(self):
        # PyWebView's destroy() closes the window, so the event comes again.
        assert self.close.on_closing() is True
        self.calls.append("destroy")

    @property
    def quit(self):
        return "destroy" in self.calls

    def run(self, seconds, step=2.0):
        end = self.now + seconds
        while self.now < end and not self.quit:
            self.now += step
            self.close.check()


@pytest.mark.parametrize("work", [[], WORK])
@pytest.mark.parametrize("tray", [True, False])
@pytest.mark.parametrize("choice", ["ask", "finish", "tray", "quit"])
def test_quitting_and_gaming_mode_always_quit(choice, tray, work):
    assert decide_close(choice, work, tray, False, True) == "quit"
    assert decide_close(choice, work, tray, True, False) == "quit"


@pytest.mark.parametrize(
    ("choice", "work", "tray", "result"),
    [
        ("quit", WORK, True, "quit"),
        ("quit", [], True, "quit"),
        ("ask", [], True, "quit"),
        ("ask", WORK, True, "ask"),
        ("ask", WORK, False, "ask"),
        ("finish", [], True, "quit"),
        ("finish", WORK, True, "finish"),
        ("finish", WORK, False, "finish"),
        ("tray", [], True, "tray"),
        ("tray", WORK, True, "tray"),
        ("tray", [], False, "quit"),
        ("tray", WORK, False, "finish"),
    ],
)
def test_decision_table(choice, work, tray, result):
    assert decide_close(choice, work, tray, False, False) == result


def test_unknown_stored_choice_asks():
    assert normalize_choice("minimize") == "ask"
    assert normalize_choice(None) == "ask"
    assert normalize_choice("tray") == "tray"


def test_quits_without_work():
    app = App(work=[])
    assert app.close.on_closing() is True
    assert app.close.quitting
    assert app.calls == [] and app.asked == []


def test_one_question_for_two_closes():
    app = App()
    assert app.close.on_closing() is False
    assert app.calls == ["show"]
    assert app.close.question_shown()
    assert app.close.on_closing() is False
    # It can be minimized by now, and a frozen page would never answer.
    assert app.calls == ["show", "show"]
    # The page gets the same question again and must confirm it again; it
    # keeps its one dialog.
    assert len(app.asked) == 2
    assert app.close.question_shown()
    app.run(60)
    assert not app.quit
    assert app.close.answer("cancel")
    assert not app.close.asking and not app.close.hidden
    assert not app.close.answer("quit")
    assert not app.quit


def test_no_answer_from_the_page_quits_after_the_limit(capsys):
    app = App()
    app.close.on_closing()
    app.now += ASK_SECONDS - 0.1
    app.close.check()
    assert not app.quit
    app.now += 0.2
    app.close.check()
    assert app.quit
    assert "did not show the question" in capsys.readouterr().out


def test_a_page_that_died_with_the_question_open_cannot_block():
    app = App()
    app.close.on_closing()
    app.close.question_shown()
    app.run(30)
    app.close.on_closing()
    app.run(ASK_SECONDS + 1, step=1)
    assert app.quit


def test_answer_quit():
    app = App()
    app.close.on_closing()
    app.close.question_shown()
    assert app.close.answer("quit")
    assert app.quit and "hide" not in app.calls


def test_keep_running_quits_ten_seconds_after_the_work():
    app = App()
    app.close.on_closing()
    app.close.answer("keep")
    assert app.close.hidden and app.close.finishing
    app.run(120)
    assert not app.quit
    app.work = []
    app.run(10)
    assert not app.quit
    app.run(2)
    assert app.quit


def test_a_gap_between_two_jobs_does_not_quit():
    app = App("finish")
    app.close.on_closing()
    app.work = []
    app.run(8)
    app.work = [WorkItem("download", 1)]
    app.run(2)
    app.work = []
    app.run(10)
    assert not app.quit
    app.run(2)
    assert app.quit


def test_pause_all_from_the_tray_keeps_running():
    app = App("finish")
    app.close.on_closing()
    app.close.paused_from_tray(True)
    app.work = []
    app.run(600)
    assert not app.quit
    app.close.paused_from_tray(False)
    app.run(12)
    assert app.quit


def test_showing_the_window_stops_the_automatic_quit():
    app = App("finish")
    app.close.on_closing()
    app.work = []
    app.run(6)
    app.close.window_shown()
    app.run(600)
    assert not app.quit
    # The next close decides again.
    assert app.close.on_closing() is True


def test_tray_stays_without_work():
    app = App("tray", work=[])
    assert app.close.on_closing() is False
    app.run(3600)
    assert not app.quit and not app.close.finishing
    assert app.notified == []


def test_tray_gone_for_ten_seconds():
    app = App("tray", work=[])
    app.close.on_closing()
    app.tray = False
    app.run(10)
    app.tray = True
    app.run(300)
    assert not app.quit


def test_tray_gone_for_a_minute():
    app = App("tray")
    app.close.on_closing()
    app.run(4)
    app.tray = False
    app.run(58)
    assert app.notified == [] and not app.quit
    app.run(6)
    assert app.notified == [WORK]
    app.run(60)
    assert app.notified == [WORK]
    app.work = []
    app.run(14)
    assert app.quit
    assert app.close.choice == "tray"


def test_work_without_a_tray_notifies_once_for_each_hide():
    app = App("finish", tray=False)
    app.close.on_closing()
    app.run(200)
    assert app.notified == [WORK]
    app.close.window_shown()
    app.close.on_closing()
    assert app.notified == [WORK, WORK]


def test_with_a_tray_icon_nothing_is_notified():
    app = App("finish")
    app.close.on_closing()
    app.run(200)
    assert app.notified == []


def test_session_end_quits_without_a_question():
    app = App()
    app.close.session_ends()
    assert app.close.on_closing() is True


def test_a_stopped_shutdown_brings_the_question_back():
    app = App()
    app.close.session_ends()
    app.now += 61
    assert app.close.on_closing() is False
    assert app.close.asking


def test_tray_icon_rule():
    app = App()
    assert not app.close.tray_wanted()
    app.close.on_closing()
    app.close.answer("keep")
    assert app.close.tray_wanted()
    app.close.window_shown()
    assert not app.close.tray_wanted()
    app.close.set_choice("tray")
    assert app.close.tray_wanted()
    app.close.request_quit()
    assert not app.close.tray_wanted()


def test_the_real_thread_quits_when_the_page_is_silent(monkeypatch):
    monkeypatch.setattr("core.app_close.ASK_SECONDS", 0.05)
    gone = threading.Event()
    close = CloseController(
        CloseEffects(
            work=lambda: WORK,
            hide=lambda: None,
            show=lambda: None,
            destroy=gone.set,
            ask=lambda _work: None,
        )
    )
    started = time.monotonic()
    assert close.on_closing() is False
    assert gone.wait(5)
    assert time.monotonic() - started < 3


def test_the_notice_without_a_tray_ignores_the_download_setting(monkeypatch):
    """Once for each hide, also with "Download notifications" off."""
    from core.api import Api

    sent = []
    monkeypatch.setattr(
        "core.desktop_notify.send_notification", lambda *parts: sent.append(parts)
    )
    monkeypatch.setattr(
        "core.background.running_work",
        lambda _api: [WorkItem("download", 2), WorkItem("game", 1)],
    )
    monkeypatch.setattr(
        "core.background.main_window.run_on_gui", lambda call, **_k: call()
    )
    api = Api()
    assert api.save_settings(
        {"close_behavior": "finish", "download_notifications": False}
    )["success"]
    close = api.install_close_control(
        object(),
        destroy=lambda: None,
        hide=lambda: None,
        icon_path="",
        gaming_mode=lambda: False,
    )
    try:
        assert close.on_closing() is False
        close.check()
        assert sent == [
            (
                "wLib is still running",
                "It finishes your downloads and your game, then quits. "
                "Start wLib again to open the window.",
                "",
            )
        ]
        close.window_shown()
        assert close.on_closing() is False
        assert len(sent) == 2
    finally:
        close.request_quit()
        api.stop_close_control()


def test_paused_downloads_without_a_tray_say_that_wlib_still_runs():
    app = App(choice="tray")
    app.close.on_closing()
    app.close.paused_from_tray(True)
    app.work = []
    app.tray = False
    app.run(58)
    assert app.notified == []
    app.run(120)
    assert not app.quit
    assert app.notified == [[]]


def test_a_check_reads_the_work_without_the_lock():
    """The GUI thread takes the lock when the window shows."""
    app = App(choice="finish")
    app.close.on_closing()
    free = []

    def work():
        def take():
            free.append(app.close._lock.acquire(timeout=1))
            if free[-1]:
                app.close._lock.release()

        thread = threading.Thread(target=take)
        thread.start()
        thread.join()
        return WORK

    app.close._effects.work = work
    app.close.check()
    assert free == [True]


def test_the_app_wiring_of_a_hidden_window(widgets_app, monkeypatch, posted_events):
    """Other windows never end wLib, the end of the session does, and a
    clicked notification opens its page."""
    from core.api import Api

    monkeypatch.setattr(
        "core.background.main_window.show_main_window", lambda *_a, **_k: None
    )

    class Hook(list):
        def __iadd__(self, handler):
            self.append(handler)
            return self

    class Window:
        class events:  # noqa: N801
            before_show = Hook()
            closing = Hook()

    # The offscreen platform has no tray.
    monkeypatch.setattr(
        "PyQt6.QtWidgets.QSystemTrayIcon.isSystemTrayAvailable",
        staticmethod(lambda: True),
    )
    before = widgets_app.quitOnLastWindowClosed()
    widgets_app.setQuitOnLastWindowClosed(True)
    api = Api()
    monkeypatch.setattr(api, "window", object(), raising=False)
    close = api.install_close_control(
        Window,
        destroy=lambda: None,
        hide=lambda: None,
        icon_path="",
        gaming_mode=lambda: False,
    )
    try:
        for ready in Window.events.before_show:
            ready()
        assert widgets_app.quitOnLastWindowClosed() is False
        api._background.tray._route = "/downloads"
        api._background.tray._icon.messageClicked.emit()
        assert ("wlib-open-page", {"path": "/downloads"}) in posted_events
        assert close._session_end is None
        widgets_app.commitDataRequest.emit(None)
        assert close._session_end is not None
    finally:
        api.stop_close_control()
        widgets_app.setQuitOnLastWindowClosed(before)

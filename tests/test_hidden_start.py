# SPDX-License-Identifier: GPL-3.0-or-later
"""A start in the tray, without a window (`--hidden`)."""

import json
import time
from unittest.mock import MagicMock

import pytest

import main
from core import app_update as au
from core import render_mode
from core.api import Api
from tests.test_app_close import WORK, App
from tests.test_main import _FakeNative, _FakeStateWindow
from tests.test_tray import (  # noqa: F401  (fixtures)
    desktop,
    visible_texts,
)

# --- the close control ------------------------------------------------------


def hidden_app(**options):
    app = App(**options)
    app.close.start_hidden()
    return app


@pytest.mark.parametrize("choice", ["ask", "finish", "tray", "quit"])
@pytest.mark.parametrize("work", [[], WORK])
def test_it_stays_until_the_user_quits(choice, work):
    app = hidden_app(choice=choice, work=work)
    app.run(3600)
    app.work = []
    app.run(3600)
    assert app.calls == [] and app.notified == []
    assert app.close.hidden and app.close.tray_wanted() and not app.close.finishing
    app.close.request_quit()
    assert app.quit


def test_after_the_first_opening_the_close_setting_counts():
    app = hidden_app(choice="finish")
    app.close.window_shown()
    assert not app.close.hidden
    assert app.close.on_closing() is False
    app.work = []
    app.run(120)
    assert app.quit


def test_a_tray_that_comes_late_is_enough():
    app = hidden_app(work=[], tray=False)
    app.run(20)
    app.tray = True
    app.run(300)
    assert app.calls == []


@pytest.mark.parametrize("work", [[], WORK])
def test_without_a_tray_the_window_shows_after_a_minute(work):
    app = hidden_app(work=work, tray=False)
    app.run(58)
    assert app.calls == []
    app.run(8)
    assert app.calls and set(app.calls) == {"show"}
    app.close.window_shown()
    app.calls.clear()
    app.run(300)
    assert app.calls == []


def test_a_tray_that_breaks_later_brings_the_window_back():
    app = hidden_app(work=[])
    app.run(600)
    app.tray = False
    app.run(70)
    assert "show" in app.calls and not app.quit


# --- the rule ---------------------------------------------------------------


@pytest.fixture
def rule(monkeypatch, tmp_path):
    from core import steam_env

    monkeypatch.setattr(steam_env, "gaming_mode", lambda: False)

    def decide(*argv, restart="none"):
        return main.wants_hidden_start(["wlib", *argv], restart, str(tmp_path))

    return decide


def test_when_wlib_starts_hidden(rule):
    assert rule("--hidden") is True
    assert rule() is False
    assert rule(restart="hidden") is True
    # A failed update shows its error.
    assert rule("--hidden", restart="failed") is False


def test_gaming_mode_shows_the_window(rule, monkeypatch):
    from core import steam_env

    monkeypatch.setattr(steam_env, "gaming_mode", lambda: True)
    assert rule("--hidden") is False


def test_a_message_about_the_graphics_shows_the_window(rule, tmp_path):
    guard = render_mode.guard_path(str(tmp_path))
    render_mode.arm_guard(guard)
    assert rule("--hidden") is False
    # A power cut in a wLib that ran well is no failure of the graphics.
    render_mode.mark_guard_stable(guard)
    assert rule("--hidden") is True


@pytest.mark.parametrize(
    ("profile", "unfinished"),
    [("fresh", True), ("pending", True), ("existing", False), ("finished", False)],
)
def test_the_first_setup_shows_the_window(profile, unfinished):
    api = Api()
    api._onboarding_profile = profile
    assert api.setup_unfinished() is unfinished


# --- wLib runs already ------------------------------------------------------


def test_a_second_hidden_start_does_not_ask_for_the_window(monkeypatch):
    from io import BytesIO

    opener = MagicMock()
    opener.open.return_value = BytesIO(b'{"success": true}')
    monkeypatch.setattr("urllib.request.build_opener", lambda *_handlers: opener)
    assert main.focus_running_instance(hidden=True) is True
    request = opener.open.call_args.args[0]
    assert request.full_url == "http://127.0.0.1:8183/api/open?hidden=1"


@pytest.mark.parametrize(
    ("path", "shows"), [("/api/open?hidden=1", False), ("/api/open", True)]
)
def test_the_running_wlib_keeps_its_window_as_it_is(monkeypatch, path, shows):
    from core import extension_server
    from core import main_window
    from tests.test_extension_server import _make_extension_handler

    shown = []
    monkeypatch.setattr(extension_server, "window_ref", MagicMock())
    monkeypatch.setattr(
        main_window, "show_main_window", lambda *_a, **_k: shown.append(True)
    )
    handler = _make_extension_handler(path, headers={"X-wLib-Extension": "1"})
    handler.do_GET()
    handler.send_response.assert_called_once_with(200)
    assert bool(shown) is shows


def test_a_hidden_start_ends_quietly_while_the_other_one_closes(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "restore_ctrl_c", lambda: None)
    monkeypatch.setattr(main, "configure_ssl_certificates", lambda: None)
    monkeypatch.setattr(main, "acquire_instance_lock", lambda _path: None)
    asked = []

    def wait(_path, *, hidden):
        asked.append(hidden)
        return main.InstanceWait.TIMED_OUT

    monkeypatch.setattr(main, "wait_for_instance_lock", wait)
    monkeypatch.setattr(
        main, "show_fatal_startup_error", lambda _text: pytest.fail("showed a window")
    )
    monkeypatch.setattr(main, "start_desktop", lambda _ssl: pytest.fail("started"))
    monkeypatch.setattr(main.sys, "argv", ["wlib", "--hidden"])
    main.main()
    assert asked == [True]


# --- the window -------------------------------------------------------------


def test_the_first_show_is_like_the_one_of_a_normal_start(monkeypatch):
    from core import steam_env, window_state

    monkeypatch.setattr(steam_env, "gaming_mode", lambda: False)
    watched = []
    monkeypatch.setattr(
        main, "_watch_resizes", lambda _widget, callback: watched.append(callback)
    )
    saved = window_state.SavedWindowState(b"max-bytes", (1500, 900))
    window_state.save(saved.geometry, saved.normal_size)
    native = _FakeNative(geometry=b"wrong")
    window = _FakeStateWindow(native)
    hidden = main.track_window_state(window, start_hidden=True)
    window.events.before_show.fire()

    # Never shown: neither a resize, a hide nor the quit stores anything.
    native.size = (640, 480)
    native.state = "normal"
    watched[0](False)
    hidden.hide()
    window.events.closing.fire()
    assert window_state.load() == saved

    native.calls.clear()
    hidden.prepare()
    assert ("restoreGeometry", b"max-bytes") in native.calls
    assert ("resize", 1500, 900) in native.calls

    # From now on it is a normal window.
    native.geometry = b"max-again"
    window.events.closing.fire()
    assert window_state.load() == window_state.SavedWindowState(
        b"max-again", (1500, 900)
    )


class _Hook:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self


@pytest.fixture
def starting(widgets_app, monkeypatch):
    """A wLib that starts in the tray, up to where Qt runs."""
    from PyQt6.QtWidgets import QWidget

    from core import main_window, steam_env

    monkeypatch.setattr(steam_env, "gaming_mode", lambda: False)
    api = Api()
    window = MagicMock()
    window.events.before_show = _Hook()
    window.events.closing = _Hook()
    window.native = QWidget()
    main_window.install(window, starts_hidden=True)
    hidden = main.track_window_state(window, start_hidden=True)
    main_window.set_hooks(hide=hidden.hide, prepare=hidden.prepare)
    close = api.install_close_control(
        window,
        destroy=lambda: None,
        hide=hidden.hide,
        icon_path="",
        gaming_mode=lambda: False,
        start_hidden=True,
    )

    def run_qt():
        for handler in window.events.before_show.handlers:
            handler()
        for _ in range(5):
            widgets_app.processEvents()

    yield window, close, run_qt, widgets_app
    close.request_quit()
    api.stop_close_control()
    window.native.deleteLater()
    widgets_app.processEvents()


def test_a_hidden_start_shows_no_window(starting):
    window, close, run_qt, _app = starting
    run_qt()
    assert close.hidden and not window.native.isVisible()


@pytest.mark.parametrize("early", [True, False])
def test_a_request_for_the_window_during_a_hidden_start(starting, early):
    """A second start of wLib, before Qt runs or right after."""
    from core import main_window

    window, close, run_qt, app = starting
    if early:
        main_window.show_main_window(window)
        # PyWebView's own show() would skip the state of the window.
        window.show.assert_not_called()
    else:
        window.events.before_show += lambda: main_window.show_main_window(window)
    run_qt()
    assert window.native.isVisible() and not close.hidden
    # Closing it to the tray hides it, as in every other start.
    close.set_choice("tray")
    main_window.run_on_gui(main_window._state.hide)
    app.processEvents()
    assert not window.native.isVisible()


# --- the end of the Windows session -----------------------------------------


@pytest.mark.parametrize("asked", [True, False])
def test_windows_ends_the_session(widgets_app, monkeypatch, asked):
    from core import background

    monkeypatch.setattr(background, "is_windows", lambda: True)
    app = App()
    api = Api()
    ended = []
    api._background._prepare_app(app.close, lambda: ended.append(True))
    window = api._background._session_window
    assert window.winId() and not window.isVisible()
    if asked:
        widgets_app.commitDataRequest.emit(None)
        assert ended == []
    widgets_app.aboutToQuit.emit()
    assert ended == [True]
    # wLib quits by itself: the code behind the UI loop does it.
    app.now += 3600
    app.close.request_quit()
    widgets_app.aboutToQuit.emit()
    assert ended == [True]
    api._background.stop()
    assert api._background._session_window is None


def test_the_steps_at_the_end_of_the_session(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(main, "APP_DATA_DIR", str(tmp_path))
    guard = render_mode.guard_path(str(tmp_path))
    render_mode.arm_guard(guard)
    api = MagicMock()
    api.launcher.shutdown.side_effect = OSError("disk")
    main.finish_with_session(api)
    assert not render_mode.last_run_failed(str(tmp_path))
    api.library_sync.finish.assert_called_once_with(timeout=3.0)
    assert "Could not save the playtime" in capsys.readouterr().out


# --- the tray that comes later ----------------------------------------------


def test_the_icon_is_made_once_the_desktop_has_a_tray(desktop, monkeypatch):  # noqa: F811
    from core.tray import TrayActions, TrayIcon, TrayState

    # Windows always has one, and its notifications need the icon.
    monkeypatch.setattr("core.tray.is_windows", lambda: False)
    calls = []
    actions = TrayActions(
        **{
            name: lambda *_a, name=name: calls.append(name)
            for name in TrayActions.__dataclass_fields__
        }
    )
    desktop.tray = False
    tray = TrayIcon("", actions, TrayState, lambda: True)
    tray.create()
    tray.update()
    desktop.settle(seconds=0.1)
    assert tray._icon is None and not tray.available()
    try:
        # A desktop that starts its panel after wLib.
        desktop.tray = True
        desktop.settle(lambda: tray._icon is not None and tray._icon.isVisible(), 3)
        assert tray._icon.isVisible() and tray.available()
        assert visible_texts(tray) == ["Open wLib", "Quit wLib"]
    finally:
        tray.stop()
        desktop.settle(lambda: tray._thread is None, 2)


# --- a restart for an update ------------------------------------------------


def test_the_marker(tmp_path):
    path = str(tmp_path / "marker.json")
    now = time.time()
    assert au.take_hidden_restart(path, "1.2.0", now) == "none"

    def take(version, age, running="1.2.0"):
        au.write_hidden_restart(path, version, now - age)
        result = au.take_hidden_restart(path, running, now)
        assert not (tmp_path / "marker.json").exists()
        return result

    assert take("1.2.0", 5) == "hidden"
    assert take("v1.2.0", 5) == "hidden"
    # The old version runs again: the update failed.
    assert take("1.2.0", 5, running="1.1.0") == "failed"
    # Old, or from a clock that was wrong.
    assert take("1.2.0", 16 * 60) == "none"
    assert take("1.2.0", -60) == "none"
    for damaged in ("", "[]", "{}", '{"at": "x", "version": 3}'):
        (tmp_path / "marker.json").write_text(damaged)
        assert au.take_hidden_restart(path, "1.2.0", now) == "none"


@pytest.fixture
def restarting(monkeypatch, tmp_path):
    api = Api()
    marker = tmp_path / "hidden.json"
    paths = au.UpdatePaths(
        **{
            **au.default_paths().__dict__,
            "appimage": str(tmp_path / "wLib.AppImage"),
            "hidden_restart": str(marker),
        }
    )
    (tmp_path / "wLib.AppImage").write_text("")
    monkeypatch.setattr(api, "_app_update_paths", lambda: paths)
    monkeypatch.setattr(api, "_app_update_kind", lambda: "appimage", raising=False)
    monkeypatch.setattr(api, "_app_update_close_window", lambda: None)
    api._background.close = MagicMock(hidden=True)
    return api, marker


def test_a_hidden_wlib_marks_its_restart(restarting):
    api, marker = restarting
    api._app_update_status["version"] = "v9.9.9"
    api._app_update_mark_hidden()
    assert json.loads(marker.read_text())["version"] == "v9.9.9"
    api._app_update_clear_hidden()
    assert not marker.exists()
    api._background.close.hidden = False
    api._app_update_mark_hidden()
    assert not marker.exists()


def test_a_failed_update_opens_the_updates_page(posted_events, monkeypatch):
    api = Api()
    monkeypatch.setattr(api, "window", object(), raising=False)
    api.show_failed_app_update()
    assert posted_events == [("wlib-open-page", {"path": "/updates"})]

# SPDX-License-Identifier: GPL-3.0-or-later
"""The non-blocking UI event dispatcher (core/ui_events.py, design D5)."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator

import pytest

from core import ui_events


class FakePage:
    """Records scripts with the thread that ran them."""

    def __init__(self) -> None:
        self.scripts: list[tuple[str, bool]] = []
        self.visible: bool = True
        self.visibility_calls: list[bool] = []
        self.log: list[str] = []
        self.state: object = "Active"

    def isVisible(self) -> bool:  # noqa: N802
        return self.visible

    def setVisible(self, visible: bool) -> None:  # noqa: N802
        self.visibility_calls.append(visible)
        self.log.append(f"visible={visible}")
        self.visible = visible

    def lifecycleState(self) -> object:  # noqa: N802
        return self.state

    def setLifecycleState(self, state: object) -> None:  # noqa: N802
        from PyQt6.QtWebEngineCore import QWebEnginePage

        if state == QWebEnginePage.LifecycleState.Frozen and self.visible:
            return  # Qt refuses to freeze a visible page.
        self.state = state
        self.log.append(f"state={getattr(state, 'name', state)}")

    def runJavaScript(self, scriptSource: str) -> None:  # noqa: N802, N803
        self.scripts.append(
            (scriptSource, threading.current_thread() is threading.main_thread())
        )


class FakeEvent:
    def __init__(self) -> None:
        self.handlers: list[Callable[[], None]] = []

    def __iadd__(self, handler: Callable[[], None]) -> FakeEvent:
        self.handlers.append(handler)
        return self

    def fire(self) -> None:
        for handler in self.handlers:
            handler()


class FakeWindowEvents:
    def __init__(self) -> None:
        self.shown: FakeEvent = FakeEvent()
        self.loaded: FakeEvent = FakeEvent()
        self.closed: FakeEvent = FakeEvent()


class FakeWebView:
    def __init__(self, page: FakePage | None) -> None:
        self._page: FakePage | None = page

    def page(self) -> FakePage | None:
        return self._page


class FakeNative:
    def __init__(self, page: FakePage | None) -> None:
        self.webview: FakeWebView = FakeWebView(page)


class FakeWindow:
    def __init__(self, page: FakePage | None) -> None:
        self.events: FakeWindowEvents = FakeWindowEvents()
        self.native: FakeNative = FakeNative(page)


@pytest.fixture
def qt_app(monkeypatch: pytest.MonkeyPatch) -> Iterator[object]:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import QCoreApplication
    from PyQt6.QtWidgets import QApplication

    app = QCoreApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def state() -> Iterator[ui_events.UiEvents]:
    yield ui_events.reset_for_tests()
    _ = ui_events.reset_for_tests()


def process_until(app: object, done: Callable[[], bool], timeout: float = 2) -> None:
    from PyQt6.QtCore import QCoreApplication

    assert isinstance(app, QCoreApplication)
    deadline = time.monotonic() + timeout
    while not done() and time.monotonic() < deadline:
        app.processEvents()
    app.processEvents()


def test_event_script_keeps_the_event_name_and_detail_shape() -> None:
    assert (
        ui_events.event_script("wlib-refresh-library")
        == 'window.dispatchEvent(new Event("wlib-refresh-library"));'
    )
    script = ui_events.event_script("wlib-playtime-tick", {"id": 3, "s": "a'b"})
    assert script.startswith(
        'window.dispatchEvent(new CustomEvent("wlib-playtime-tick", {detail: '
    )
    detail = script.split("{detail: ", 1)[1].rsplit("}));", 1)[0]
    assert json.loads(detail) == {"id": 3, "s": "a'b"}


def test_events_wait_in_order_until_the_page_has_loaded(
    qt_app: object, state: ui_events.UiEvents
) -> None:
    page = FakePage()
    window = FakeWindow(page)
    ui_events.install(window)

    ui_events.post_event("first")
    window.events.shown.fire()
    ui_events.post_event("second", {"n": 2})
    process_until(qt_app, lambda: False, timeout=0.05)
    assert page.scripts == []
    assert len(state.queued()) == 2

    window.events.loaded.fire()
    process_until(qt_app, lambda: len(page.scripts) == 2)

    assert [script for script, _main in page.scripts] == [
        ui_events.event_script("first"),
        ui_events.event_script("second", {"n": 2}),
    ]
    assert state.queued() == []


def test_the_queue_keeps_the_newest_events_up_to_the_limit(
    state: ui_events.UiEvents,
) -> None:
    for index in range(ui_events.MAX_QUEUED_EVENTS + 25):
        ui_events.post_event("tick", {"i": index})

    queued = state.queued()
    assert len(queued) == ui_events.MAX_QUEUED_EVENTS
    assert queued[0] == ui_events.event_script("tick", {"i": 25})
    assert queued[-1] == ui_events.event_script(
        "tick", {"i": ui_events.MAX_QUEUED_EVENTS + 24}
    )


def test_a_worker_thread_post_returns_at_once_and_runs_on_the_gui_thread(
    qt_app: object, state: ui_events.UiEvents
) -> None:
    page = FakePage()
    window = FakeWindow(page)
    ui_events.install(window)
    window.events.shown.fire()
    window.events.loaded.fire()

    # The GUI loop does not run while the worker posts, like a busy or hidden
    # page: the worker must not wait for it.
    worker = threading.Thread(
        target=lambda: [
            ui_events.post_event("wlib-playtime-tick", {"i": i}) for i in range(50)
        ]
    )
    started = time.monotonic()
    worker.start()
    worker.join(timeout=2)
    assert not worker.is_alive()
    assert time.monotonic() - started < 1
    assert page.scripts == []

    process_until(qt_app, lambda: len(page.scripts) == 50)
    assert [script for script, _main in page.scripts] == [
        ui_events.event_script("wlib-playtime-tick", {"i": i}) for i in range(50)
    ]
    assert all(on_main for _script, on_main in page.scripts)


def test_shown_from_a_worker_thread_still_runs_scripts_on_the_gui_thread(
    qt_app: object, state: ui_events.UiEvents
) -> None:
    # PyWebView fires window events on its own threads.
    page = FakePage()
    window = FakeWindow(page)
    ui_events.install(window)
    for event in (window.events.shown, window.events.loaded):
        thread = threading.Thread(target=event.fire)
        thread.start()
        thread.join(timeout=2)

    ui_events.post_event("wlib-refresh-library", {"gameIds": [4]})
    process_until(qt_app, lambda: len(page.scripts) == 1)

    assert page.scripts == [
        (ui_events.event_script("wlib-refresh-library", {"gameIds": [4]}), True)
    ]


def test_events_after_close_are_dropped(
    qt_app: object, state: ui_events.UiEvents
) -> None:
    page = FakePage()
    window = FakeWindow(page)
    ui_events.install(window)
    window.events.shown.fire()
    ui_events.post_event("waiting")
    window.events.closed.fire()
    window.events.loaded.fire()
    ui_events.post_event("late")
    process_until(qt_app, lambda: False, timeout=0.05)

    assert page.scripts == []
    assert state.queued() == []


def test_a_missing_page_drops_the_script_without_an_error(
    qt_app: object, state: ui_events.UiEvents
) -> None:
    window = FakeWindow(None)
    ui_events.install(window)
    window.events.shown.fire()
    window.events.loaded.fire()

    ui_events.post_event("nobody-listens")
    process_until(qt_app, lambda: False, timeout=0.05)

    assert state.queued() == []


def test_install_ignores_a_window_without_events(state: ui_events.UiEvents) -> None:
    ui_events.install(object())
    ui_events.post_event("queued")
    assert state.queued() == [ui_events.event_script("queued")]


def test_a_playtime_tick_to_a_page_that_never_answers_does_not_delay_the_monitor(
    qt_app: object, state: ui_events.UiEvents, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock

    from core.api import Api
    from core.database import add_game, get_all_games

    never = threading.Event()

    class SilentWindow(FakeWindow):
        def evaluate_js(self, _script: str) -> None:
            # The old path: waits until the page has run the script.
            _ = never.wait(30)

    window = SilentWindow(FakePage())
    ui_events.install(window)
    window.events.shown.fire()
    window.events.loaded.fire()

    api = Api()
    game_id = add_game("Monitor", "/game", version="1.0")
    assert game_id is not None
    callback: Callable[..., None] | None = None

    def launch(*_args: object, on_exit_callback: object = None, **_kwargs: object):
        nonlocal callback
        callback = on_exit_callback  # pyright: ignore[reportAttributeAccessIssue]
        return {"success": True}

    monkeypatch.setattr(api.launcher, "launch", launch)
    api.window = MagicMock(wraps=window)
    assert api.launch_game(game_id, "/game")["success"]
    assert callback is not None
    tick = callback

    # The monitor thread sends a tick, then runs its exit check. The GUI loop
    # does not run meanwhile, as when the page is busy or hidden.
    exit_checked = threading.Event()

    def monitor() -> None:
        tick(60, False)
        exit_checked.set()
        tick(30, True)

    started = time.monotonic()
    thread = threading.Thread(target=monitor, daemon=True)
    thread.start()
    assert exit_checked.wait(2)
    thread.join(timeout=2)
    never.set()
    assert not thread.is_alive()
    assert time.monotonic() - started < 2
    assert get_all_games()[0]["playtime_seconds"] == 90


def test_minimize_hides_the_page_and_restore_shows_it_again(
    qt_app: object, state: ui_events.UiEvents, wayland: None
) -> None:
    from PyQt6.QtCore import QCoreApplication, QEvent, QObject, Qt

    class Handle(QObject):
        def __init__(self) -> None:
            super().__init__()
            self.exposed: bool = True

        def isExposed(self) -> bool:  # noqa: N802
            return self.exposed

        def expose(self, exposed: bool) -> None:
            self.exposed = exposed
            _ = QCoreApplication.sendEvent(self, QEvent(QEvent.Type.Expose))

    class NativeWindow(QObject):
        def __init__(self) -> None:
            super().__init__()
            self.state: Qt.WindowState = Qt.WindowState.WindowNoState
            self.handle: Handle = Handle()

        def isVisible(self) -> bool:  # noqa: N802
            return True

        def windowState(self) -> Qt.WindowState:  # noqa: N802
            return self.state

        def windowHandle(self) -> Handle:  # noqa: N802
            return self.handle

        def change(self, state: Qt.WindowState) -> None:
            self.state = state
            _ = QCoreApplication.sendEvent(self, QEvent(QEvent.Type.WindowStateChange))

    page = FakePage()
    native = NativeWindow()
    state.attach(lambda: page, lambda: native)
    process_until(qt_app, lambda: False, timeout=0.05)
    assert page.visibility_calls == []

    native.change(Qt.WindowState.WindowMinimized)
    assert page.visible is False
    # A maximized window that is minimized has both flags.
    native.change(Qt.WindowState.WindowMaximized)
    assert page.visible is True
    native.change(Qt.WindowState.WindowMinimized | Qt.WindowState.WindowMaximized)
    assert page.visible is False
    native.change(Qt.WindowState.WindowMaximized)
    assert page.visible is True
    native.change(Qt.WindowState.WindowFullScreen)
    assert page.visibility_calls == [False, True, False, True]

    # Wayland: a minimized window keeps its state and is only not exposed.
    native.handle.expose(False)
    assert page.visible is False
    native.handle.expose(True)
    assert page.visible is True
    assert page.visibility_calls == [False, True, False, True, False, True]


def test_a_window_that_shows_minimized_starts_with_a_hidden_page(
    qt_app: object, state: ui_events.UiEvents
) -> None:
    from PyQt6.QtCore import QObject, Qt

    class MinimizedWindow(QObject):
        def isVisible(self) -> bool:  # noqa: N802
            return True

        def windowState(self) -> Qt.WindowState:  # noqa: N802
            return Qt.WindowState.WindowMinimized

        def windowHandle(self) -> None:  # noqa: N802
            return None

    page = FakePage()
    native = MinimizedWindow()
    state.attach(lambda: page, lambda: native)
    process_until(qt_app, lambda: page.visibility_calls != [])

    assert page.visibility_calls == [False]


class ExposableWindow:
    """A native window whose QWindow can stop being exposed (Wayland minimize)."""

    def __init__(self) -> None:
        from PyQt6.QtCore import QObject

        self.handle: QObject = QObject()
        self.exposed: bool = True
        self.shown: bool = True
        self.native: QObject = QObject()
        outer = self

        class Native(QObject):
            def isVisible(self) -> bool:  # noqa: N802
                return outer.shown

            def windowState(self) -> object:  # noqa: N802
                from PyQt6.QtCore import Qt

                return Qt.WindowState.WindowNoState

            def windowHandle(self) -> object:  # noqa: N802
                return outer.handle

        class Handle(QObject):
            def isExposed(self) -> bool:  # noqa: N802
                return outer.exposed

        self.handle = Handle()
        self.native = Native()

    def expose(self, exposed: bool) -> None:
        from PyQt6.QtCore import QCoreApplication, QEvent

        self.exposed = exposed
        _ = QCoreApplication.sendEvent(self.handle, QEvent(QEvent.Type.Expose))

    def show(self, shown: bool) -> None:
        """Hide the window in the tray, or show it again."""
        from PyQt6.QtCore import QCoreApplication, QEvent

        self.shown = shown
        kind = QEvent.Type.Show if shown else QEvent.Type.Hide
        _ = QCoreApplication.sendEvent(self.native, QEvent(kind))


@pytest.fixture
def fast_freeze(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ui_events, "FREEZE_AFTER_MS", 30)


@pytest.fixture
def wayland(monkeypatch: pytest.MonkeyPatch) -> None:
    """A not-exposed window counts as minimized only on Wayland."""
    monkeypatch.setattr(ui_events, "_exposure_means_minimized", lambda: True)


def test_a_hidden_page_freezes_and_events_wait_until_the_restore(
    qt_app: object, state: ui_events.UiEvents, fast_freeze: None, wayland: None
) -> None:
    page = FakePage()
    window = ExposableWindow()
    state.attach(lambda: page, lambda: window.native)
    state.mark_loaded()
    window.expose(False)
    assert page.log == ["visible=False"]
    process_until(qt_app, lambda: page.log[-1:] == ["state=Frozen"])
    assert page.log == ["visible=False", "state=Frozen"]

    ui_events.post_event("wlib-playtime-tick", {"i": 1})
    ui_events.post_event("wlib-playtime-tick", {"i": 2, "isFinal": True})
    process_until(qt_app, lambda: False, timeout=0.1)
    assert page.scripts == []

    window.expose(True)
    # Active before visible, then the held events in order.
    assert page.log == ["visible=False", "state=Frozen", "state=Active", "visible=True"]
    assert [script for script, _main in page.scripts] == [
        ui_events.event_script("wlib-playtime-tick", {"i": 1}),
        ui_events.event_script("wlib-playtime-tick", {"i": 2, "isFinal": True}),
    ]
    ui_events.post_event("after")
    process_until(qt_app, lambda: len(page.scripts) == 3)
    assert page.scripts[-1][0] == ui_events.event_script("after")


def test_a_busy_ui_is_not_frozen_until_its_work_ends(
    qt_app: object, state: ui_events.UiEvents, fast_freeze: None, wayland: None
) -> None:
    page = FakePage()
    window = ExposableWindow()
    state.attach(lambda: page, lambda: window.native)
    state.mark_loaded()
    ui_events.set_ui_busy(True)
    window.expose(False)
    process_until(qt_app, lambda: False, timeout=0.2)
    assert page.log == ["visible=False"]

    ui_events.set_ui_busy(False)
    process_until(qt_app, lambda: page.log[-1:] == ["state=Frozen"])
    assert page.log == ["visible=False", "state=Frozen"]


def test_a_restore_before_the_wait_ends_does_not_freeze(
    qt_app: object, state: ui_events.UiEvents, fast_freeze: None, wayland: None
) -> None:
    page = FakePage()
    window = ExposableWindow()
    state.attach(lambda: page, lambda: window.native)
    window.expose(False)
    window.expose(True)
    process_until(qt_app, lambda: False, timeout=0.2)
    assert page.log == ["visible=False", "visible=True"]


def test_set_window_focused_reports_ui_busy() -> None:
    from core.api import Api

    api = Api()
    assert api.set_window_focused(False, True) == {"success": True}
    assert ui_events._events.ui_busy() is True  # pyright: ignore[reportPrivateUsage]
    assert api.set_window_focused(True, False) == {"success": True}
    assert ui_events._events.ui_busy() is False  # pyright: ignore[reportPrivateUsage]
    # An older UI sends no flag; a wrong type changes nothing.
    assert api.set_window_focused(True) == {"success": True}
    assert api.set_window_focused(True, "yes") == {"success": True}
    assert ui_events._events.ui_busy() is False  # pyright: ignore[reportPrivateUsage]


def test_the_freeze_timer_works_when_attached_from_a_worker_thread(
    qt_app: object, state: ui_events.UiEvents, fast_freeze: None, wayland: None
) -> None:
    # PyWebView fires `shown` on its own thread, so the dispatcher (and its
    # timer) is made there and moved to the GUI thread.
    page = FakePage()
    window = ExposableWindow()
    thread = threading.Thread(
        target=lambda: state.attach(lambda: page, lambda: window.native)
    )
    thread.start()
    thread.join(timeout=2)
    state.mark_loaded()
    process_until(qt_app, lambda: False, timeout=0.05)
    window.expose(False)
    process_until(qt_app, lambda: page.log[-1:] == ["state=Frozen"])
    assert page.log == ["visible=False", "state=Frozen"]


def test_a_refused_freeze_is_tried_again(
    qt_app: object, state: ui_events.UiEvents, fast_freeze: None, wayland: None
) -> None:
    page = FakePage()
    refusals = [True]
    original = page.setLifecycleState

    def refuse_once(state_value: object) -> None:
        if refusals:
            refusals.pop()
            page.log.append("refused")
            return
        original(state_value)

    page.setLifecycleState = refuse_once  # type: ignore[method-assign]
    window = ExposableWindow()
    state.attach(lambda: page, lambda: window.native)
    state.mark_loaded()
    window.expose(False)
    process_until(qt_app, lambda: page.log[-1:] == ["state=Frozen"])
    assert page.log == ["visible=False", "refused", "state=Frozen"]


def test_held_events_are_sent_when_qt_activates_the_page_itself(
    qt_app: object, state: ui_events.UiEvents, fast_freeze: None, wayland: None
) -> None:
    # Windows: on restore Qt shows the page and makes it Active before wLib
    # sees the window state change.
    from PyQt6.QtCore import QObject, pyqtSignal
    from PyQt6.QtWebEngineCore import QWebEnginePage

    class SignalPage(QObject):
        lifecycleStateChanged = pyqtSignal(object)  # noqa: N815

        def __init__(self) -> None:
            super().__init__()
            self.fake: FakePage = FakePage()

        def __getattr__(self, name: str) -> object:
            return getattr(self.fake, name)

    page = SignalPage()
    window = ExposableWindow()
    state.attach(lambda: page, lambda: window.native)
    state.mark_loaded()
    window.expose(False)
    process_until(qt_app, lambda: page.fake.log[-1:] == ["state=Frozen"])
    ui_events.post_event("wlib-playtime-tick", {"isFinal": True})
    process_until(qt_app, lambda: False, timeout=0.05)
    assert page.fake.scripts == []

    # Qt itself: visible and Active, no window event for wLib yet.
    page.fake.visible = True
    page.fake.state = QWebEnginePage.LifecycleState.Active
    page.lifecycleStateChanged.emit(page.fake.state)
    assert [script for script, _main in page.fake.scripts] == [
        ui_events.event_script("wlib-playtime-tick", {"isFinal": True})
    ]
    ui_events.post_event("after")
    process_until(qt_app, lambda: len(page.fake.scripts) == 2)


def test_outside_wayland_a_window_that_is_briefly_not_exposed_keeps_its_page(
    qt_app: object, state: ui_events.UiEvents, fast_freeze: None
) -> None:
    page = FakePage()
    window = ExposableWindow()
    state.attach(lambda: page, lambda: window.native)
    window.expose(False)
    process_until(qt_app, lambda: False, timeout=0.1)
    assert page.log == []


def test_a_window_hidden_in_the_tray_counts_as_minimized(
    qt_app: object, state: ui_events.UiEvents, fast_freeze: None
) -> None:
    # Not on Wayland: only the hidden window itself says it.
    page = FakePage()
    window = ExposableWindow()
    state.attach(lambda: page, lambda: window.native)
    state.mark_loaded()
    window.show(False)
    assert page.log == ["visible=False"]
    process_until(qt_app, lambda: page.log[-1:] == ["state=Frozen"])
    assert page.log == ["visible=False", "state=Frozen"]

    ui_events.post_event("wlib-close-request", {"work": []})
    ui_events.post_event("wlib-launch-error", {"error": "x"})
    process_until(qt_app, lambda: False, timeout=0.1)
    assert page.scripts == []

    window.show(True)
    assert page.log[-2:] == ["state=Active", "visible=True"]
    process_until(qt_app, lambda: False, timeout=0.05)
    assert [script for script, _main in page.scripts] == [
        ui_events.event_script("wlib-close-request", {"work": []}),
        ui_events.event_script("wlib-launch-error", {"error": "x"}),
    ]


def test_a_busy_page_in_the_tray_is_not_frozen(
    qt_app: object, state: ui_events.UiEvents, fast_freeze: None
) -> None:
    page = FakePage()
    window = ExposableWindow()
    state.attach(lambda: page, lambda: window.native)
    state.mark_loaded()
    ui_events.set_ui_busy(True)
    window.show(False)
    process_until(qt_app, lambda: False, timeout=0.2)
    assert page.log == ["visible=False"]


def test_a_hidden_page_freezes_after_60_seconds() -> None:
    assert ui_events.FREEZE_AFTER_MS == 60_000


def test_a_window_that_shows_again_loses_no_event(
    qt_app: object, state: ui_events.UiEvents
) -> None:
    # PyWebView fires `shown` for each show. The question at closing is posted
    # while the window comes back from the taskbar.
    page = FakePage()
    window = FakeWindow(page)
    ui_events.install(window)
    window.events.shown.fire()
    window.events.loaded.fire()
    ui_events.post_event("wlib-close-request", {"work": []})
    window.events.shown.fire()
    import gc

    _ = gc.collect()
    process_until(qt_app, lambda: page.scripts != [])
    assert [script for script, _main in page.scripts] == [
        ui_events.event_script("wlib-close-request", {"work": []})
    ]


# --- the same page once more, for another language -------------------------------


class AddressPage(FakePage):
    """A page with an address, as `setUrl()` and a reload change it."""

    def __init__(self, address: str) -> None:
        from PyQt6.QtCore import QUrl

        super().__init__()
        self.address: QUrl = QUrl(address)
        self.loads: list[str] = []
        self.reloads: int = 0

    def url(self) -> object:
        return self.address

    def setUrl(self, url: object) -> None:  # noqa: N802
        from PyQt6.QtCore import QUrl

        assert isinstance(url, QUrl)
        self.address = url
        self.loads.append(url.toString())

    def triggerAction(self, _action: object) -> None:  # noqa: N802
        self.reloads += 1

    @property
    def names(self) -> list[str]:
        return [script.split('"')[1] for script, _main in self.scripts]


ADDRESS = "http://127.0.0.1:42001/index.html?build=1.0%2Babc&gamingMode=1"


def shown_page(address: str) -> tuple[AddressPage, FakeWindow]:
    page = AddressPage(address)
    window = FakeWindow(page)
    ui_events.install(window)
    window.events.shown.fire()
    window.events.loaded.fire()
    return page, window


def test_a_page_loads_again_with_another_language(
    qt_app: object, state: ui_events.UiEvents
) -> None:
    page, window = shown_page(f"{ADDRESS}#/settings")
    ui_events.post_event("before")
    process_until(qt_app, lambda: page.names == ["before"])

    # From the thread of a bridge call.
    answers: list[bool] = []
    thread = threading.Thread(
        target=lambda: answers.append(
            ui_events.load_page({"lang": "de", "langFile": ""})
        )
    )
    thread.start()
    thread.join()
    assert answers == [True]
    ui_events.post_event("first", {"n": 1})
    process_until(qt_app, lambda: page.loads != [])
    ui_events.post_event("second")
    process_until(qt_app, lambda: False, timeout=0.05)
    assert page.loads == [f"{ADDRESS}&lang=de#/settings"]
    # The old page gets nothing any more.
    assert page.names == ["before"] and not state.loaded()
    window.events.loaded.fire()
    process_until(qt_app, lambda: len(page.scripts) == 3)
    assert page.names == ["before", "first", "second"]

    # Back to English: the address is as it was.
    assert ui_events.load_page({"lang": "", "langFile": ""})
    process_until(qt_app, lambda: len(page.loads) == 2)
    assert page.loads[1] == f"{ADDRESS}#/settings"
    assert page.reloads == 0


def test_the_same_address_reloads(qt_app: object, state: ui_events.UiEvents) -> None:
    """A corrected translation file: other texts, the same language."""
    page, _window = shown_page(f"{ADDRESS}&lang=de&langFile=1#/stats")
    assert ui_events.load_page({"lang": "de", "langFile": "1"})
    process_until(qt_app, lambda: page.reloads == 1)
    assert page.loads == [] and page.reloads == 1


def test_a_page_that_does_not_come_is_loaded_once_more(
    qt_app: object, state: ui_events.UiEvents, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ui_events, "LOAD_LIMIT_MS", 40)
    page, window = shown_page(ADDRESS)
    assert ui_events.load_page({"lang": "de"})
    process_until(qt_app, lambda: page.reloads == 1)
    process_until(qt_app, lambda: False, timeout=0.15)
    assert (len(page.loads), page.reloads) == (1, 1)
    ui_events.post_event("late")
    window.events.loaded.fire()
    process_until(qt_app, lambda: page.names == ["late"])
    assert page.names == ["late"]


def test_a_second_request_while_the_page_loads(
    qt_app: object, state: ui_events.UiEvents
) -> None:
    page, window = shown_page(ADDRESS)
    assert ui_events.load_page({"lang": "de"})
    ui_events.post_event("one")
    assert ui_events.load_page({"lang": "pl"})
    ui_events.post_event("two")
    process_until(qt_app, lambda: len(page.loads) == 2)
    # The last one counts, and no event is lost or doubled.
    assert page.loads == [f"{ADDRESS}&lang=de", f"{ADDRESS}&lang=pl"]
    window.events.loaded.fire()
    window.events.loaded.fire()
    process_until(qt_app, lambda: len(page.scripts) == 2)
    process_until(qt_app, lambda: False, timeout=0.05)
    assert page.names == ["one", "two"]


def test_without_a_page_nothing_loads(
    qt_app: object, state: ui_events.UiEvents
) -> None:
    assert ui_events.load_page({"lang": "de"}) is False
    window = FakeWindow(None)
    ui_events.install(window)
    window.events.shown.fire()
    window.events.loaded.fire()
    _ = ui_events.load_page({"lang": "de"})
    process_until(qt_app, lambda: False, timeout=0.05)
    # Events do not wait for a page that never comes.
    assert state.loaded()


def test_an_event_has_its_messages_in_the_language_in_use(in_language) -> None:
    from core.messages import msg

    detail = {"error": msg("tray.quit"), "id": 3}
    assert '"Quit wLib"' in ui_events.event_script("wlib-launch-error", detail)
    _ = in_language("tr", {"tray.quit": "Kapat"})
    assert '{"error": "Kapat", "id": 3}' in ui_events.event_script("x", detail)

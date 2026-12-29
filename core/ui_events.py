# SPDX-License-Identifier: GPL-3.0-or-later
"""Send events to the page without blocking the sender (design D5).

`window.evaluate_js()` (and `run_js()`) in PyWebView's Qt backend wait without
a time limit until the page has run the script. A game monitor or a request
thread that sends an event that way stops while the page is busy, hidden or
gone. `post_event()` instead hands the script to a small object that lives on
the Qt GUI thread and runs it there with `page.runJavaScript()` without a
result callback, and returns at once.

- Before the page has loaded, events wait in a queue (at most
  `MAX_QUEUED_EVENTS`, the oldest is dropped first). They are sent in order
  when the window's `loaded` event fires.
- After the window closed, events are dropped.

The same GUI-thread object also keeps the page's visibility in step with
minimize (design D6). On KDE Wayland a minimized window keeps the page
`visible`, so animations and timers run on; X11 hides it already. A Qt event
filter on the native window and its QWindow sees each `WindowStateChange` and
`Expose`: the page is hidden while the window is minimized or not exposed
(Wayland reports a minimized window only as not exposed; PyWebView's
`minimized` event also misses a maximized window that is minimized). A window
hidden in the tray follows the same rules.

While the page stays hidden it is frozen (`setLifecycleState(Frozen)`) after
`FREEZE_AFTER_MS`, but only while the UI reports no running user work
(`set_ui_busy()`, from `set_window_focused`); while busy it checks again
after the same time. A frozen page loses scripts sent with
`runJavaScript()`, so the dispatcher holds them (at most `MAX_QUEUED_EVENTS`)
and sends them in order after the restore has set the page Active and
visible again (design D6, results of task 4.5).

While the window is hidden in the tray (not minimized), a frozen page is
unloaded (`Discarded`, which ends its process) after `UNLOAD_AFTER_MS`, when
the page and the backend allow it (core/page_unload.py); else wLib asks again
after `UNLOAD_RETRY_MS`. From then on events wait in the queue as before the
first load. Events that only say "read again" are dropped: a page that loads
reads everything. Showing the window sets the page Active, which loads it at
the same address; one that has not loaded after `LOAD_LIMIT_MS` is loaded once
more.

A visible page can also load again with another part in its address
(`load_page()`, for a new language). Events wait for the new page from the
moment of the request, and the time limit is the same.

Event names and detail shapes stay what the UI listens for. The helper is a
module function, not an `Api` method, so the bridge listing does not change.
"""

from __future__ import annotations

import json
import threading
from collections import deque
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Protocol, cast, final, override

from core.i18n import shown

if TYPE_CHECKING:
    from PyQt6.QtCore import QUrl

MAX_QUEUED_EVENTS = 200
FREEZE_AFTER_MS = 60_000
UNLOAD_AFTER_MS = 10 * 60_000
UNLOAD_RETRY_MS = 60_000
LOAD_LIMIT_MS = 20_000
# A page that must answer again runs this long; it reports every three seconds.
ASK_AGAIN_MS = 5_000

# A page that loads asks for all of this by itself.
_READ_AGAIN = frozenset(
    {
        "wlib-refresh-library",
        "wlib-playtime-tick",
        "wlib-controller-presence",
        "wlib-source-health",
        "wlib-app-release",
        "wlib-match-review",
        "wlib-steam-covers",
    }
)


class _Page(Protocol):
    def runJavaScript(self, scriptSource: str) -> None: ...  # noqa: N802

    def isVisible(self) -> bool: ...  # noqa: N802

    def setVisible(self, visible: bool) -> None: ...  # noqa: N802

    def lifecycleState(self) -> object: ...  # noqa: N802

    def setLifecycleState(self, state: object) -> None: ...  # noqa: N802

    def triggerAction(self, action: object) -> None: ...  # noqa: N802

    def url(self) -> QUrl: ...

    def setUrl(self, url: QUrl) -> None: ...  # noqa: N802


class _Exposable(Protocol):
    def isExposed(self) -> bool: ...  # noqa: N802

    def installEventFilter(self, filterObj: object) -> None: ...  # noqa: N802, N803


class _StatefulWindow(Protocol):
    def windowState(self) -> object: ...  # noqa: N802

    def windowHandle(self) -> object | None: ...  # noqa: N802

    def isVisible(self) -> bool: ...  # noqa: N802

    def installEventFilter(self, filterObj: object) -> None: ...  # noqa: N802, N803


class _Emitter(Protocol):
    def emit(self, script: str) -> None: ...


class _WatchEmitter(Protocol):
    def emit(self) -> None: ...


class _QueryEmitter(Protocol):
    def emit(self, query: object) -> None: ...


class PageUnloadRule(Protocol):
    """core/page_unload.py"""

    def may_unload(self) -> bool: ...

    def answer_is_old(self) -> bool: ...

    def unloaded(self) -> bool: ...

    def window_shown(self) -> None: ...


class _Dispatcher(Protocol):
    script_ready: _Emitter
    watch_ready: _WatchEmitter
    wake_ready: _WatchEmitter
    load_ready: _QueryEmitter


EVENT_DETAIL = "{detail: "


def _reads_again(script: str) -> bool:
    """Whether a page that loads does not need this event."""
    call, _, detail = script.partition(EVENT_DETAIL)
    if call.split('"', 2)[1] not in _READ_AGAIN:
        return False
    # The end of a test of an update shows a notice.
    return '"isFinal": true' not in detail or '"updateTrial": {' not in detail


def event_script(name: str, detail: object = None) -> str:
    """The script that dispatches `name` with `detail` (JSON) on `window`.
    Messages in `detail` are in the language in use."""
    if detail is None:
        return f"window.dispatchEvent(new Event({json.dumps(name)}));"  # i18n-ignore: a script
    return (
        f"window.dispatchEvent(new CustomEvent({json.dumps(name)}, "  # i18n-ignore: a script
        + f"{EVENT_DETAIL}{json.dumps(shown(detail))}}}));"
    )


def url_with_query(url: QUrl, query: Mapping[str, str]) -> QUrl:
    """`url` with other values for some parts of its query; "" removes one.
    The rest and the route stay."""
    from PyQt6.QtCore import QUrl, QUrlQuery

    parts = QUrlQuery(url)
    for name, value in query.items():
        parts.removeAllQueryItems(name)
        if value:
            parts.addQueryItem(name, value)
    changed = QUrl(url)
    changed.setQuery(parts)
    return changed


_dispatcher_type: type | None = None


def _dispatcher_class() -> type:
    """The QObject class, made on first use so this module imports without Qt."""
    global _dispatcher_type
    if _dispatcher_type is not None:
        return _dispatcher_type
    from PyQt6.QtCore import QEvent, QObject, Qt, QTimer, pyqtSignal
    from PyQt6.QtWebEngineCore import QWebEnginePage

    lifecycle = QWebEnginePage.LifecycleState

    @final
    class UiEventDispatcher(QObject):
        script_ready = pyqtSignal(str)
        watch_ready = pyqtSignal()
        wake_ready = pyqtSignal()
        unload_answer = pyqtSignal(bool)
        load_ready = pyqtSignal(object)

        def __init__(
            self,
            page: Callable[[], object | None],
            native: Callable[[], object | None],
            state: UiEvents,
        ) -> None:
            super().__init__()
            self._page: Callable[[], object | None] = page
            self._native: Callable[[], object | None] = native
            self._state: UiEvents = state
            self._watched_handle: object | None = None
            self._unload_timer: QTimer | None = None
            self._load_timer: QTimer | None = None
            self._asking_unload: bool = False
            self._held: deque[str] = deque(maxlen=MAX_QUEUED_EVENTS)
            self._watched_page: object | None = None
            # Made in watch_window() on the GUI thread: a QTimer made on
            # PyWebView's event thread and moved never fires.
            self._freeze_timer: QTimer | None = None

        def watch_window(self) -> None:
            """Watch the native window's state (runs on the GUI thread)."""
            try:
                if self._freeze_timer is None:
                    self._freeze_timer = self._timer(self._try_freeze)
                    self._unload_timer = self._timer(self._ask_unload)
                    self._load_timer = self._timer(self._check_loaded)
                self._watch_page()
                native = self._native()
                if native is not None:
                    window = cast(_StatefulWindow, native)
                    window.installEventFilter(self)
                    self._sync_visibility()
            except Exception as exc:
                print(f"[wLib] Could not watch the window state: {exc}")

        def _timer(self, run: Callable[[], None]) -> QTimer:
            timer = QTimer(self)
            timer.setSingleShot(True)
            _ = timer.timeout.connect(run)
            return timer

        def _watch_handle(self, window: _StatefulWindow) -> None:
            # On Wayland a minimized window keeps its state; only its QWindow
            # stops being exposed. A window that starts hidden gets its QWindow
            # later.
            handle = window.windowHandle()
            if handle is None or handle is self._watched_handle:
                return
            cast(_Exposable, handle).installEventFilter(self)
            self._watched_handle = handle

        def _watch_page(self) -> None:
            # Qt makes a page Active by itself when it is shown (Windows does
            # this on restore before wLib sees the state change): send the
            # held events then too.
            page = self._page()
            if page is None or page is self._watched_page:
                return
            changed = getattr(page, "lifecycleStateChanged", None)
            if changed is not None:
                _ = cast("_Signal", changed).connect(self._on_lifecycle_changed)
            self._watched_page = page

        def _on_lifecycle_changed(self, *_args: object) -> None:
            page = self._page()
            if page is None:
                return
            view = cast(_Page, page)
            if not self._is_frozen(view) and not self._is_discarded(view):
                self._send_held(view)

        @override
        def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:  # noqa: N802
            if a1 is not None and a1.type() in (
                QEvent.Type.WindowStateChange,
                QEvent.Type.Expose,
                QEvent.Type.Show,
                QEvent.Type.Hide,
            ):
                self._sync_visibility()
            return False

        @staticmethod
        def _is_frozen(view: _Page) -> bool:
            return view.lifecycleState() == lifecycle.Frozen

        @staticmethod
        def _is_discarded(view: _Page) -> bool:
            return view.lifecycleState() == lifecycle.Discarded

        def _send_held(self, view: _Page) -> None:
            if not self._held:
                return
            print(f"[wLib] Sending {len(self._held)} events held while frozen.")
            while self._held:
                view.runJavaScript(self._held.popleft())

        def _sync_visibility(self) -> None:
            try:
                native = self._native()
                if native is None:
                    return
                window = cast(_StatefulWindow, native)
                self._watch_handle(window)
                state = cast(Qt.WindowState, window.windowState())
                # A window hidden in the tray counts as minimized.
                in_tray = not window.isVisible()
                self._time_unload(in_tray)
                minimized = in_tray or bool(state & Qt.WindowState.WindowMinimized)
                if not minimized and _exposure_means_minimized():
                    handle = window.windowHandle()
                    minimized = (
                        handle is not None and not cast(_Exposable, handle).isExposed()
                    )
                page = self._page()
                if page is None:
                    return
                view = cast(_Page, page)
                if minimized:
                    if view.isVisible():
                        view.setVisible(False)
                    timer = self._freeze_timer
                    if (
                        timer is not None
                        and not self._is_frozen(view)
                        and not self._is_discarded(view)
                        and not timer.isActive()
                    ):
                        timer.start(FREEZE_AFTER_MS)
                    return
                if self._freeze_timer is not None:
                    self._freeze_timer.stop()
                self._state.window_shown()
                self._wake(view)
                # Restore: Active and visible before anything else, so the
                # window paints the current view at once.
                if self._is_frozen(view):
                    view.setLifecycleState(lifecycle.Active)
                    print("[wLib] Page active again after restore.")
                if not view.isVisible():
                    view.setVisible(True)
                self._send_held(view)
            except Exception as exc:
                print(f"[wLib] Could not update the page visibility: {exc}")

        def _time_unload(self, in_tray: bool) -> None:
            timer = self._unload_timer
            if timer is None:
                return
            if not in_tray:
                timer.stop()
            elif not timer.isActive() and not self._asking_unload:
                timer.start(UNLOAD_AFTER_MS)

        def _ask_unload(self) -> None:
            """Ten minutes in the tray. The answer can need the database, so
            another thread finds it."""
            page = self._page()
            if page is None or self._is_discarded(cast(_Page, page)):
                return
            if not self._is_frozen(cast(_Page, page)):
                self._retry_unload()
                return
            self._asking_unload = True

            def ask() -> None:
                self.unload_answer.emit(self._state.may_unload())

            threading.Thread(target=ask, name="wlib-page-unload", daemon=True).start()

        def _retry_unload(self) -> None:
            if self._unload_timer is not None:
                self._unload_timer.start(UNLOAD_RETRY_MS)

        def finish_unload(self, allowed: bool) -> None:
            self._asking_unload = False
            try:
                native = self._native()
                page = self._page()
                if native is None or page is None:
                    return
                if cast(_StatefulWindow, native).isVisible():
                    return
                view = cast(_Page, page)
                if (
                    not allowed
                    or not self._is_frozen(view)
                    or not self._state.begin_unload(list(self._held))
                ):
                    if (
                        self._is_frozen(view)
                        and self._freeze_timer is not None
                        and self._state.answer_is_old()
                    ):
                        # Let the hidden page run for a moment.
                        view.setLifecycleState(lifecycle.Active)
                        self._freeze_timer.start(ASK_AGAIN_MS)
                    self._retry_unload()
                    return
                self._held.clear()
                view.setLifecycleState(lifecycle.Discarded)
                if self._is_discarded(view):
                    print("[wLib] Page unloaded while the window is in the tray.")
                    return
                self._state.mark_loaded()
                self._retry_unload()
            except Exception as exc:
                print(f"[wLib] Could not unload the hidden page: {exc}")

        def wake(self) -> None:
            """The window shows in a moment."""
            try:
                page = self._page()
                if page is not None:
                    self._wake(cast(_Page, page))
            except Exception as exc:
                print(f"[wLib] Could not load the page again: {exc}")

        def _wake(self, view: _Page) -> None:
            if not self._is_discarded(view):
                return
            self._state.loads_again()
            view.setLifecycleState(lifecycle.Active)
            print("[wLib] Page loads again.")
            if self._load_timer is not None:
                self._load_timer.start(LOAD_LIMIT_MS)

        def load_page(self, query: object) -> None:
            """Load the page with these parts in its address, on the same
            route. `UiEvents.load_page()` has marked it as not loaded."""
            try:
                page = self._page()
                if page is None:
                    raise RuntimeError("there is no page")  # i18n-ignore: for the log
                view = cast(_Page, page)
                self._state.queue_first(list(self._held))
                self._held.clear()
                if self._is_frozen(view):
                    view.setLifecycleState(lifecycle.Active)
                old = view.url()
                new = url_with_query(old, cast(Mapping[str, str], query))
                if new == old:
                    # The same address with a route is no new page for Chromium.
                    view.triggerAction(QWebEnginePage.WebAction.Reload)
                else:
                    view.setUrl(new)
                print("[wLib] Page loads again for the language.")
                if self._load_timer is not None:
                    self._load_timer.start(LOAD_LIMIT_MS)
            except Exception as exc:
                print(f"[wLib] Could not load the page again: {exc}")
                self._state.mark_loaded()

        def _check_loaded(self) -> None:
            page = self._page()
            if page is None or self._state.loaded():
                return
            view = cast(_Page, page)
            if self._is_discarded(view):
                return
            print("[wLib] The page did not load in time; loading it once more.")
            view.triggerAction(QWebEnginePage.WebAction.Reload)

        def _try_freeze(self) -> None:
            try:
                page = self._page()
                if page is None:
                    return
                view = cast(_Page, page)
                if (
                    self._is_frozen(view)
                    or self._is_discarded(view)
                    or view.isVisible()
                ):
                    return  # Qt freezes only a hidden page.
                if self._state.ui_busy() or not self._state.loaded():
                    # User work runs in the page, or it still loads: check
                    # again later.
                    if self._freeze_timer is not None:
                        self._freeze_timer.start(FREEZE_AFTER_MS)
                    return
                view.setLifecycleState(lifecycle.Frozen)
                if self._is_frozen(view):
                    print("[wLib] Page frozen while the window is hidden.")
                elif self._freeze_timer is not None:
                    # Qt refused (for example while DevTools is attached).
                    self._freeze_timer.start(FREEZE_AFTER_MS)
            except Exception as exc:
                print(f"[wLib] Could not freeze the hidden page: {exc}")

        def run_script(self, script: str) -> None:
            try:
                page = self._page()
            except Exception:
                page = None
            if page is None:
                return
            view = cast(_Page, page)
            try:
                if self._is_frozen(view):
                    # A frozen page drops scripts: send them once it is Active.
                    self._held.append(script)
                    return
                if self._is_discarded(view):
                    # It was on its way when the page went.
                    self._state.queue_again(script)
                    return
                self._send_held(view)
                view.runJavaScript(script)
            except Exception as exc:
                print(f"[wLib] Could not send a UI event: {exc}")

    _dispatcher_type = UiEventDispatcher
    return UiEventDispatcher


def _exposure_means_minimized() -> bool:
    """Wayland reports a minimized window only as not exposed. Elsewhere a
    window can be briefly not exposed while it is restored, so only the
    window state counts there."""
    try:
        from PyQt6.QtGui import QGuiApplication

        return QGuiApplication.platformName() == "wayland"
    except Exception:
        return False


@final
class UiEvents:
    """The state behind `post_event()`: waiting for the page, ready or closed."""

    def __init__(self) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._queue: deque[str] = deque(maxlen=MAX_QUEUED_EVENTS)
        self._dispatcher: _Dispatcher | None = None
        self._loaded: bool = False
        self._closed: bool = False
        self._ui_busy: bool = False
        # The page is unloaded, and no new one loads yet.
        self._unloaded: bool = False
        self._rule: PageUnloadRule | None = None

    def set_unload_rule(self, rule: PageUnloadRule) -> None:
        """Without a rule the page is never unloaded."""
        self._rule = rule

    def may_unload(self) -> bool:
        return self._rule is not None and self._rule.may_unload()

    def answer_is_old(self) -> bool:
        return self._rule is not None and self._rule.answer_is_old()

    def window_shown(self) -> None:
        if self._rule is not None:
            self._rule.window_shown()

    def loaded(self) -> bool:
        with self._lock:
            return self._loaded

    def begin_unload(self, held: list[str]) -> bool:
        """The page goes now: what it has not got waits for the next one."""
        if self._rule is None or not self._rule.unloaded():
            return False
        with self._lock:
            self._loaded = False
            self._unloaded = True
            waiting = [
                script for script in [*held, *self._queue] if not _reads_again(script)
            ]
            self._queue.clear()
            self._queue.extend(waiting)
        return True

    def loads_again(self) -> None:
        """From now on the new page can have read what an event is about."""
        with self._lock:
            self._unloaded = False

    def load_page(self, query: Mapping[str, str]) -> bool:
        """Load the page again with `query` in its address ("" removes a
        part). False when there is no page. From now on events wait for the
        new one."""
        with self._lock:
            dispatcher = self._dispatcher
            if self._closed or dispatcher is None:
                return False
            self._loaded = False
            self._unloaded = False
        dispatcher.load_ready.emit(dict(query))
        return True

    def queue_first(self, scripts: list[str]) -> None:
        """What the old page has not got goes to the new one, in order."""
        with self._lock:
            waiting = [*scripts, *self._queue]
            self._queue.clear()
            self._queue.extend(waiting)

    def queue_again(self, script: str) -> None:
        with self._lock:
            if not self._closed and not _reads_again(script):
                self._queue.append(script)

    def set_ui_busy(self, busy: bool) -> None:
        """The UI reports running user work; a busy page is not frozen."""
        self._ui_busy = bool(busy)

    def ui_busy(self) -> bool:
        return self._ui_busy

    def attach(
        self,
        page: Callable[[], object | None],
        native: Callable[[], object | None] = lambda: None,
    ) -> None:
        """Create the dispatcher on the Qt GUI thread; call once the window has shown."""
        from PyQt6.QtCore import QCoreApplication

        app = QCoreApplication.instance()
        if app is None:
            raise RuntimeError(
                "The Qt application does not run"
            )  # i18n-ignore: for the log
        dispatcher = cast(object, _dispatcher_class()(page, native, self))
        # Move it to the GUI thread before connecting, so the queued
        # connection runs the slot there whatever thread emits.
        qobject = cast("_QObjectLike", dispatcher)
        _ = qobject.moveToThread(app.thread())
        signal = cast("_Signal", getattr(dispatcher, "script_ready"))
        _ = signal.connect(cast(object, getattr(dispatcher, "run_script")))
        watch = cast("_Signal", getattr(dispatcher, "watch_ready"))
        _ = watch.connect(cast(object, getattr(dispatcher, "watch_window")))
        wake = cast("_Signal", getattr(dispatcher, "wake_ready"))
        _ = wake.connect(cast(object, getattr(dispatcher, "wake")))
        load = cast("_Signal", getattr(dispatcher, "load_ready"))
        _ = load.connect(cast(object, getattr(dispatcher, "load_page")))
        answer = cast("_Signal", getattr(dispatcher, "unload_answer"))
        _ = answer.connect(cast(object, getattr(dispatcher, "finish_unload")))
        with self._lock:
            if self._closed:
                return
            self._dispatcher = cast(_Dispatcher, dispatcher)
            self._dispatcher.watch_ready.emit()
            if self._loaded:
                self._flush_locked()

    def attached(self) -> bool:
        with self._lock:
            return self._dispatcher is not None

    def mark_loaded(self) -> None:
        """The page has loaded: send the queued events in order."""
        with self._lock:
            self._loaded = True
            self._unloaded = False
            self._flush_locked()

    def wake(self) -> None:
        with self._lock:
            dispatcher = self._dispatcher
        if dispatcher is not None:
            dispatcher.wake_ready.emit()

    def mark_closed(self) -> None:
        """The window closed: drop queued and later events."""
        with self._lock:
            self._closed = True
            self._queue.clear()
            self._dispatcher = None

    def post(self, name: str, detail: object = None) -> None:
        script = event_script(name, detail)
        with self._lock:
            if self._closed:
                return
            if self._dispatcher is None or not self._loaded:
                if not self._unloaded or not _reads_again(script):
                    self._queue.append(script)
                return
            dispatcher = self._dispatcher
        dispatcher.script_ready.emit(script)

    def queued(self) -> list[str]:
        with self._lock:
            return list(self._queue)

    def _flush_locked(self) -> None:
        if self._dispatcher is None or not self._loaded:
            return
        while self._queue:
            self._dispatcher.script_ready.emit(self._queue.popleft())


class _QObjectLike(Protocol):
    def moveToThread(self, thread: object) -> bool: ...  # noqa: N802


class _Signal(Protocol):
    def connect(self, slot: object) -> object: ...


_events = UiEvents()


def post_event(name: str, detail: object = None) -> None:
    """Dispatch `name` (with JSON `detail`) on the page; never waits for the page."""
    _events.post(name, detail)


def set_ui_busy(busy: bool) -> None:
    """Whether the UI runs user work (library batches, imports, bulk actions)."""
    _events.set_ui_busy(busy)


def set_unload_rule(rule: PageUnloadRule) -> None:
    """Who decides whether a page in the tray may be unloaded."""
    _events.set_unload_rule(rule)


def wake_page() -> None:
    """The window shows in a moment: an unloaded page loads again. On the GUI
    thread this happens at once."""
    _events.wake()


def load_page(query: Mapping[str, str]) -> bool:
    """Load the page again with other parts in its address."""
    return _events.load_page(query)


def ui_busy() -> bool:
    """Whether the page reported running user work."""
    return _events.ui_busy()


def reset_for_tests() -> UiEvents:
    """A fresh state (tests only)."""
    global _events
    _events = UiEvents()
    return _events


class _WindowEvents(Protocol):
    shown: object
    loaded: object
    closed: object


def install(window: object) -> None:
    """Connect the dispatcher to a PyWebView window's shown, loaded and closed events."""
    events = cast(_WindowEvents | None, getattr(window, "events", None))
    if events is None:
        return
    state = _events

    def native() -> object | None:
        return cast(object | None, getattr(window, "native", None))

    def page() -> object | None:
        view = getattr(native(), "webview", None)
        get_page = getattr(view, "page", None)
        return get_page() if callable(get_page) else None

    def on_shown() -> None:
        # PyWebView fires this for each show, also when the window comes back
        # from the tray. A second dispatcher would drop what waits in the first.
        if state.attached():
            return
        try:
            state.attach(page, native)
        except Exception as exc:
            print(f"[wLib] Could not start the UI event dispatcher: {exc}")

    def subscribe(event: object, handler: Callable[[], None]) -> None:
        with_add = getattr(event, "__iadd__", None)
        if callable(with_add):
            _ = with_add(handler)

    subscribe(events.shown, on_shown)
    subscribe(events.loaded, state.mark_loaded)
    subscribe(events.closed, state.mark_closed)

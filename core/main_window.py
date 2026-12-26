# SPDX-License-Identifier: GPL-3.0-or-later
"""Bring the main window back from the tray, the taskbar or behind others.

`show_main_window()` is the one way to do it: a second start of wLib and the
browser extension (core/extension_server.py), the tray, the notifications and
the question at closing use it, from any thread.

`run_on_gui()` hands a function to the Qt GUI thread. The object behind it is
made in PyWebView's `before_show` event, which runs on that thread.
"""

from __future__ import annotations

import inspect
import threading
from collections.abc import Callable
from typing import Protocol, cast, final, override

from core.host_platform import is_linux


class _Window(Protocol):
    on_top: bool

    def show(self) -> None: ...

    def restore(self) -> None: ...


class _Signal(Protocol):
    def connect(self, slot: object) -> object: ...

    def emit(self, call: object, later: bool) -> None: ...


def connect(signal: object, slot: object) -> None:
    """Connect a Qt signal; PyQt's own type for it is incomplete."""
    _ = cast(_Signal, signal).connect(slot)


def call_later(milliseconds: int, function: Callable[[], None]) -> None:
    """Run `function` on the GUI thread, from which this must be called."""
    from PyQt6.QtCore import QTimer

    single_shot = cast(
        Callable[[int, Callable[[], None]], None],
        QTimer.singleShot,
    )
    single_shot(milliseconds, function)


class _EventHook(Protocol):
    def __iadd__(self, handler: Callable[[], None]) -> _EventHook: ...


def _nothing() -> None:
    return None


@final
class _State:
    def __init__(self) -> None:
        self.calls: _Signal | None = None
        self.owner: object | None = None
        self.window: object | None = None
        # Hides the window and keeps its state; on the GUI thread.
        self.hide: Callable[[], None] | None = None
        # Runs on the GUI thread right before a hidden window shows.
        self.prepare: Callable[[], None] = _nothing
        # Runs on the GUI thread after the window was shown.
        self.shown: Callable[[], None] = _nothing
        # A start in the tray: a request to show the window that comes before
        # Qt runs waits here (`wanted`).
        self.starts_hidden: bool = False
        self.wanted: bool = False
        self.lock: threading.Lock = threading.Lock()
        # See stop_signal_timer().
        self.signals_watched: bool = False


_state = _State()


def reset_for_tests() -> None:
    global _state
    _state = _State()


def _make_caller() -> tuple[object, _Signal]:
    from PyQt6.QtCore import QObject, pyqtSignal

    @final
    class GuiCaller(QObject):
        call = pyqtSignal(object, bool)

        def run(self, function: Callable[[], None], later: bool) -> None:
            def guarded() -> None:
                try:
                    function()
                except Exception as exc:
                    print(f"[wLib] A window step failed: {exc}")

            if later:
                call_later(0, guarded)
            else:
                guarded()

        @override
        def __repr__(self) -> str:
            return "GuiCaller"

    caller = GuiCaller()
    signal = cast(_Signal, cast(object, caller.call))
    _ = signal.connect(caller.run)
    return caller, signal


def install(window: object, *, starts_hidden: bool = False) -> None:
    """Remember the window, and make the caller once Qt runs."""
    _state.window = window
    _state.starts_hidden = starts_hidden

    def ready() -> None:
        owner, calls = _make_caller()
        with _state.lock:
            _state.owner, _state.calls = owner, calls
        if _state.signals_watched:
            _ = run_on_gui(stop_signal_timer, later=True)

    events = cast(object, getattr(window, "events", None))
    hook = cast(_EventHook | None, getattr(events, "before_show", None))
    if hook is not None:
        hook += ready


def set_hooks(
    *,
    hide: Callable[[], None] | None = None,
    prepare: Callable[[], None] | None = None,
    shown: Callable[[], None] | None = None,
) -> None:
    if hide is not None:
        _state.hide = hide
    if prepare is not None:
        _state.prepare = prepare
    if shown is not None:
        _state.shown = shown


def run_on_gui(function: Callable[[], None], *, later: bool = False) -> bool:
    """Run `function` on the GUI thread; False when Qt does not run yet.

    A call from the GUI thread runs at once, or with `later` in the next turn
    of the event loop. Other threads never wait for it.
    """
    calls = _state.calls
    if calls is None:
        return False
    calls.emit(function, later)
    return True


def signals_are_watched() -> None:
    """A thread of wLib gets the signals (`install_shutdown_signals()` in
    main.py), so Qt need not run Python for them. Call before Qt runs."""
    _state.signals_watched = True


def stop_signal_timer() -> None:
    """Stop the timer with which pywebview wakes Python twice a second, so
    that Python notices a signal. GUI thread only, while Qt runs.

    The timer is a local variable of the pywebview function that runs Qt, so
    this looks for that function among the callers.
    """
    from PyQt6.QtCore import QTimer

    frame = inspect.currentframe()
    while frame is not None:
        if (
            frame.f_code.co_name == "create_window"
            and frame.f_globals.get("__name__") == "webview.platforms.qt"
        ):
            timer = cast(object, frame.f_locals.get("timer"))
            if isinstance(timer, QTimer):
                timer.stop()
                return
            break
        frame = frame.f_back
    print("[wLib] pywebview has no signal timer to stop.")


def stays_hidden() -> bool:
    """At a start in the tray, once the window exists: whether it stays there.
    False when somebody asked for it meanwhile; it shows then. GUI thread only."""
    from PyQt6.QtWidgets import QWidget

    if _state.wanted and _state.window is not None:
        _state.wanted = False
        _show_native(_state.window)
    widget = cast(object, getattr(_state.window, "native", None))
    return not (isinstance(widget, QWidget) and widget.isVisible())


def make_native(widget: object) -> None:
    """Give a window that was never shown its `windowHandle()`, which tells
    the screen it is on. GUI thread only."""
    from PyQt6.QtWidgets import QWidget

    # Windows takes the size of a maximized window from a shown one.
    if isinstance(widget, QWidget) and is_linux() and widget.windowHandle() is None:
        _ = widget.winId()


def show_main_window(window: object | None = None, *, later: bool = False) -> None:
    """Show the window as it was: normal or maximized, and in front."""
    target = window if window is not None else _state.window
    if target is None:
        return
    if target is _state.window and run_on_gui(
        lambda: _show_native(target), later=later
    ):
        return
    if target is _state.window and _wait_for_window():
        # It can have run since the first try.
        _ = run_on_gui(lambda: _show_native(target), later=later)
        return
    # Before Qt runs, PyWebView keeps the call until the window exists.
    plain = cast(_Window, target)
    plain.show()
    _raise_plain(plain)


def _wait_for_window() -> bool:
    """Remember that a window that starts in the tray is wanted. PyWebView's own
    `show()` would leave out what `_show_native()` does."""
    with _state.lock:
        if _state.starts_hidden and _state.calls is None:
            _state.wanted = True
        return _state.starts_hidden


def _raise_plain(window: _Window) -> None:
    window.on_top = True
    window.on_top = False


def _raise_on_windows(handle: int) -> None:
    """Windows lets only the foreground program activate a window. On top for a
    moment brings it up anyway. PyWebView's `on_top` does this through Qt, which
    then forgets the normal size of a maximized window."""
    import ctypes

    # Windows-only stdlib symbols are absent from Linux type-checking stubs.
    load_dll = cast(type[ctypes.CDLL], getattr(ctypes, "WinDLL"))
    move = load_dll("user32").SetWindowPos
    move.argtypes = [ctypes.c_void_p] * 2 + [ctypes.c_int] * 4 + [ctypes.c_uint]
    no_size, no_move, no_activate = 0x1, 0x2, 0x10
    for order in (-1, -2):  # HWND_TOPMOST, HWND_NOTOPMOST
        _ = cast(int, move(handle, order, 0, 0, 0, 0, no_size | no_move | no_activate))


def _show_native(window: object) -> None:
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QGuiApplication
    from PyQt6.QtWidgets import QWidget

    widget = cast(object, getattr(window, "native", None))
    if not isinstance(widget, QWidget):
        return
    minimized = Qt.WindowState.WindowMinimized
    hidden = not widget.isVisible()
    if hidden or not widget.isActiveWindow() or widget.isMinimized():
        if hidden or QGuiApplication.platformName() in ("wayland", "xcb"):
            # A window that is shown anew comes to the front. Raising alone
            # leaves one that is minimized or behind others where it is; on
            # Wayland Qt does not even know that it is minimized.
            if not hidden:
                (_state.hide or widget.hide)()
            _state.prepare()
            widget.setWindowState(widget.windowState() & ~minimized)
            widget.show()
            widget.raise_()
            widget.activateWindow()
        else:
            widget.setWindowState(widget.windowState() & ~minimized)
        if QGuiApplication.platformName() == "windows":
            widget.activateWindow()
            _raise_on_windows(int(widget.winId()))
    _state.shown()

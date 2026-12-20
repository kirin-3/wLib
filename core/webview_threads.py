# SPDX-License-Identifier: GPL-3.0-or-later
"""Keep pywebview's bridge threads from holding the process open.

pywebview 6.2 runs each JavaScript-to-Python call on a new `threading.Thread`
in `webview.util` (`js_bridge_call`), and sends the result back with
`window.evaluate_js()`. That call waits on a semaphore that only the Qt GUI
thread releases. A call that ends after the window closed waits forever, and
because the thread is not a daemon thread, Python waits for it in
`threading._shutdown()`. wLib puts a daemon `Thread` class in that module slot
before `webview.start()`; `util.py` reads the name each time it starts one.

Long work never runs on these threads (it has its own daemon threads), and the
final sync runs after the window closes while these threads still run, so
making them daemon threads only drops a reply that nobody can receive.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from types import ModuleType
from typing import cast, final, override

_MARKER = "_wlib_daemon_thread"
_REPLY = re.compile(
    r'^window\.pywebview\._returnValuesCallbacks\["([\w.]+)"\]\["(\d+)"\]\('
)


def guard_bridge_replies(window: object) -> None:
    """Drop a reply if a reload has already destroyed its JS callback.

    PyWebView's evaluate_js wrapper calls pywebview.stringify even if its
    script threw because the bridge is gone. A reply needs no return value.
    Use run_js for just those calls, checking the callback in the renderer.
    """
    evaluate = getattr(window, "evaluate_js", None)
    run = getattr(window, "run_js", None)
    if not callable(evaluate) or not callable(run):
        return
    original = evaluate
    run_script = cast(Callable[[str], object], run)

    def guarded(script: str, *args: object, **kwargs: object) -> object:
        if not args and not kwargs and (match := _REPLY.match(script)):
            name, key = match.groups()
            return run_script(
                f'window.pywebview?._returnValuesCallbacks?.["{name}"]?.["{key}"]?.('
                + script[match.end() :]
            )
        return original(script, *args, **kwargs)

    setattr(window, "evaluate_js", guarded)


@final
class DaemonThread(threading.Thread):
    """A `threading.Thread` that is a daemon thread unless told otherwise."""

    _wlib_daemon_thread = True

    @override
    def __init__(self, *args: object, **kwargs: object) -> None:
        _ = kwargs.setdefault("daemon", True)
        super().__init__(*args, **kwargs)  # pyright: ignore[reportArgumentType]


def install_daemon_bridge_threads(util_module: ModuleType | None) -> bool:
    """Replace `webview.util.Thread`; True when wLib's class is in place.

    A missing patch point logs one line; the exit watchdog still bounds the exit.
    """
    current = getattr(util_module, "Thread", None) if util_module else None
    if not (isinstance(current, type) and issubclass(current, threading.Thread)):
        print(
            "[wLib] pywebview has no util.Thread; its bridge threads keep their own settings."
        )
        return False
    if getattr(current, _MARKER, False):
        return True
    setattr(util_module, "Thread", DaemonThread)
    return True

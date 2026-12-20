# SPDX-License-Identifier: GPL-3.0-or-later
import inspect
import os
import subprocess
import sys
import threading
import time
from types import ModuleType
from unittest.mock import Mock

import pytest

from core import webview_threads

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_install_replaces_the_thread_class_once() -> None:
    module = ModuleType("fake_util")
    setattr(module, "Thread", threading.Thread)

    assert webview_threads.install_daemon_bridge_threads(module) is True
    installed = getattr(module, "Thread")
    assert installed is webview_threads.DaemonThread
    assert webview_threads.install_daemon_bridge_threads(module) is True
    assert getattr(module, "Thread") is installed


def test_daemon_thread_defaults_to_daemon_and_keeps_an_explicit_choice() -> None:
    assert webview_threads.DaemonThread(target=lambda: None).daemon is True
    assert (
        webview_threads.DaemonThread(target=lambda: None, daemon=False).daemon is False
    )


@pytest.mark.parametrize("module", [None, ModuleType("no_thread")])
def test_missing_patch_point_logs_and_continues(
    module: ModuleType | None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert webview_threads.install_daemon_bridge_threads(module) is False
    assert "pywebview has no util.Thread" in capsys.readouterr().out


def test_pywebview_still_starts_bridge_calls_through_util_thread() -> None:
    # Fails when a pywebview update moves the patch point.
    import webview.util as webview_util

    assert webview_util.Thread is threading.Thread or getattr(
        webview_util.Thread, "_wlib_daemon_thread", False
    )
    source = inspect.getsource(webview_util.js_bridge_call)
    assert "Thread(target=_call)" in source
    assert "window.evaluate_js(" in source
    assert (
        'window.pywebview._returnValuesCallbacks["{func_name}"]["{value_id}"]('
        in source
    )


def test_only_bridge_replies_skip_the_evaluation_wrapper() -> None:
    window = Mock()
    evaluate = window.evaluate_js
    webview_threads.guard_bridge_replies(window)
    payload = r"""({value: '{"name":"a\\b\'s"}'})"""
    window.evaluate_js(
        'window.pywebview._returnValuesCallbacks["get_games"]["123"]' + payload
    )
    window.run_js.assert_called_once_with(
        'window.pywebview?._returnValuesCallbacks?.["get_games"]?.["123"]?.' + payload
    )
    evaluate.assert_not_called()
    # Diagnostics and other scripts still expect a return value.
    assert window.evaluate_js("probe()") is evaluate.return_value
    evaluate.assert_called_once_with("probe()")


_SCRIPT = """
import sys, threading
import webview.util as webview_util
from core.webview_threads import install_daemon_bridge_threads

assert install_daemon_bridge_threads(webview_util)
# Like a bridge call that ends after the window closed: it waits for a GUI
# thread that no longer runs.
webview_util.Thread(target=threading.Semaphore(0).acquire).start()
print("main done", flush=True)
"""


def test_a_stuck_bridge_thread_does_not_hold_the_process() -> None:
    started = time.monotonic()
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": ROOT},
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert "main done" in result.stdout
    assert time.monotonic() - started < 10

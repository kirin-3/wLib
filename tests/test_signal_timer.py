# SPDX-License-Identifier: GPL-3.0-or-later
"""pywebview's signal timer does not wake an idle wLib (core/main_window.py)."""

from __future__ import annotations

import importlib.util
from collections.abc import Callable
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock

import pytest

from core import main_window

_SOURCE = """
def create_window(run):
    timer = QTimer()
    timer.start(500)
    other = QTimer()
    other.start(500)
    run()
    return timer.isActive(), other.isActive()
"""


def _create_window(module: str) -> Callable[[Callable[[], object]], tuple[bool, bool]]:
    from PyQt6.QtCore import QTimer

    names: dict[str, object] = {"__name__": module, "QTimer": QTimer}
    exec(_SOURCE, names)
    return cast(
        Callable[[Callable[[], object]], tuple[bool, bool]], names["create_window"]
    )


def test_stops_only_the_timer_of_the_running_pywebview(widgets_app) -> None:
    create_window = _create_window("webview.platforms.qt")
    assert create_window(main_window.stop_signal_timer) == (False, True)


def test_leaves_other_code_alone(
    widgets_app, capsys: pytest.CaptureFixture[str]
) -> None:
    create_window = _create_window("another.module")
    assert create_window(main_window.stop_signal_timer) == (True, True)
    assert "no signal timer" in capsys.readouterr().out


@pytest.mark.parametrize("watched", [True, False])
def test_the_timer_stops_only_when_a_thread_gets_the_signals(
    widgets_app, watched: bool
) -> None:
    hooks: list[Callable[[], None]] = []

    class Hook:
        def __iadd__(self, handler: Callable[[], None]) -> Hook:
            hooks.append(handler)
            return self

    window = MagicMock()
    window.events.before_show = Hook()
    main_window.install(window)
    if watched:
        main_window.signals_are_watched()

    def run() -> None:
        for hook in hooks:
            hook()
        widgets_app.processEvents()

    assert _create_window("webview.platforms.qt")(run) == (not watched, True)


def test_pywebview_still_keeps_the_timer_in_create_window() -> None:
    # Fails when a pywebview update moves or removes the timer.
    # Read as text: Qt WebEngine cannot load after another test made a QApplication.
    spec = importlib.util.find_spec("webview.platforms.qt")
    assert spec is not None and spec.origin is not None
    text = Path(spec.origin).read_text(encoding="utf-8")
    source = text[text.index("\ndef create_window(") :]
    assert "timer = QtCore.QTimer()" in source
    assert "timer.timeout.connect(lambda: None)" in source
    assert "_app.exec_()" in source

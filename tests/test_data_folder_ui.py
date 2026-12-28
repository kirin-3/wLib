# SPDX-License-Identifier: GPL-3.0-or-later
"""The windows of the data folder step, with the real Qt widgets offscreen.

They run in their own process: the tests of the main window need a process
without a QApplication. `WLIB_UI_SHOTS=<folder>` also saves pictures of them.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from core import data_folder as df
from tests.data_folder_helpers import GAMES, fill, library_games

ROOT = Path(__file__).resolve().parents[1]

PRELUDE = """
import os, sys, time
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from core import data_folder as df, data_folder_move as mv, data_folder_start as st
from core import data_folder_ui as ui
app = ui.application()
Key = Qt.Key
def shot(window, name):
    folder = os.environ.get("WLIB_UI_SHOTS")
    if folder:
        window.grab().save(os.path.join(folder, name + ".png"))
def when_open(action, ms=50):
    def run():
        window = app.activeModalWidget()
        # A busy machine shows the window first and activates it later.
        if window is None or not window.isActiveWindow() or app.focusWidget() is None:
            QTimer.singleShot(ms, run)
        else:
            action(window)
    QTimer.singleShot(ms, run)
"""


def run(code: str, *args: object) -> None:
    result = subprocess.run(
        [sys.executable, "-c", PRELUDE + code, *map(str, args)],
        cwd=ROOT,
        env={
            **os.environ,
            "QT_QPA_PLATFORM": "offscreen",
            # Offscreen on Windows, Qt finds no fonts by itself: no text sizes.
            **(
                {"QT_QPA_FONTDIR": os.path.join(os.environ["WINDIR"], "Fonts")}
                if sys.platform == "win32"
                else {}
            ),
        },
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_question_and_message() -> None:
    run("""
def keys(*pressed):
    def act(window):
        for key in pressed:
            QTest.keyClick(app.focusWidget() or window, key)
    return act
# Enter without a look is the safe answer, and Escape too.
when_open(keys(Key.Key_Return)); assert ui.ask("T", "text", "Yes", "No") is False
when_open(keys(Key.Key_Escape)); assert ui.ask("T", "text", "Yes", "No") is False
when_open(keys(Key.Key_Tab, Key.Key_Space)); assert ui.ask("T", "text", "Yes", "No") is True
when_open(keys(Key.Key_Return)); ui.show_message("T", "text")
""")


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_the_missing_folder_window(theme: str) -> None:
    run(
        """
theme = sys.argv[1]
ui.apply_theme(app, theme)
folder = "/run/media/someone/A very long drive name/with/a/deep/folder/for/the/data/of/wLib"
seen = []
def act(button):
    def run(window):
        shot(window, f"missing-{theme}")
        labels = [w.text().replace("\\u200b", "") for w in window.findChildren(ui.QLabel)]
        assert folder in labels and "The folder is still not available." in labels
        assert window.width() < 900, window.width()
        # Each text and button has room.
        for w in window.findChildren(ui.QLabel):
            assert not w.isVisible() or w.height() >= w.heightForWidth(w.width()) - 1
        for w in window.findChildren(ui.QPushButton):
            assert w.width() >= w.sizeHint().width()
        names = [w.text() for w in window.findChildren(ui.QPushButton)]
        seen.append(names)
        first = app.focusWidget()
        assert first is window.retry_button and first.isDefault()
        # Every button is reached with Tab.
        reached = set()
        for _ in range(8):
            QTest.keyClick(app.focusWidget(), Key.Key_Tab)
            if isinstance(app.focusWidget(), ui.QPushButton):
                reached.add(app.focusWidget().text())
        assert reached == set(names), reached
        target = getattr(window, button)
        target.setFocus()
        QTest.keyClick(target, Key.Key_Space)
    return run
for button, answer in (("retry_button", "retry"), ("choose_button", "choose"),
                       ("default_button", "default"), ("quit_button", "quit")):
    when_open(act(button))
    got = ui.ask_folder("wLib's data folder is missing", "Connect the drive.", folder,
                        error="The folder is still not available.")
    assert got == answer, (got, answer)
assert seen[0] == ["Quit", "Use default folder", "Choose another folder…", "Retry"]
when_open(lambda window: QTest.keyClick(window, Key.Key_Escape))
assert ui.ask_folder("T", "text", folder) == "quit"
when_open(lambda window: (window.retry_button is None) and window.close())
assert ui.ask_folder("T", "text", folder, retry=False) == "quit"
""",
        theme,
    )


def _request(tmp_path: Path) -> tuple[Path, Path]:
    base, target = tmp_path / "default" / "wLib", tmp_path / "drive" / "wLib"
    fill(base, files=400)
    target.parent.mkdir()
    df.write_record(str(base), df.MoveRecord(str(base), str(target)))
    return base, target


MOVE = """
base, theme = sys.argv[1], sys.argv[2]
ui.apply_theme(app, theme)
record = df.read_record(base)
"""


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_the_progress_window_ends_by_itself(tmp_path: Path, theme: str) -> None:
    base, target = _request(tmp_path)
    run(
        MOVE
        + """
real = mv.DataMove._compare
def slow(self, *args):
    time.sleep(0.4)
    return real(self, *args)
mv.DataMove._compare = slow
seen = []
def look(window):
    seen.append((window.status.text(), window.bar.maximum()))
    shot(window, f"progress-{theme}")
when_open(look, 250)
st._move(base, record)
assert seen, "the window was open during the move"
""",
        base,
        theme,
    )
    df.forget_choices()
    assert df.chosen_folder(str(base)) == str(target)
    assert library_games(target) == GAMES


@pytest.mark.parametrize("how", ["escape", "close", "button"])
def test_cancel_from_the_progress_window(tmp_path: Path, how: str) -> None:
    base, target = _request(tmp_path)
    run(
        MOVE
        + """
how = sys.argv[3]
real = mv.DataMove._compare
def slow(self, *args):
    time.sleep(1)
    return real(self, *args)
mv.DataMove._compare = slow
def cancel(window):
    if how == "escape":
        QTest.keyClick(window, Key.Key_Escape)
    elif how == "close":
        window.close()
    else:
        QTest.keyClick(window.cancel_button, Key.Key_Space)
    assert window.isVisible(), "it stays until the files are gone"
    assert window.status.text() == "Cancelling…" and not window.cancel_button.isEnabled()
when_open(cancel, 200)
st._move(base, record)
""",
        base,
        "dark",
        how,
    )
    df.forget_choices()
    assert df.chosen_folder(str(base)) == ""
    record = df.read_record(str(base))
    assert record is not None and record.result == "cancelled"
    assert not target.exists() and library_games(base) == GAMES


def test_the_windows_in_the_test_language(tmp_path: Path) -> None:
    """Longer text, as many languages have it: nothing is cut off."""
    script = [sys.executable, "scripts/locales.py", "pseudo", str(tmp_path)]
    subprocess.run(script, cwd=ROOT, check=True, capture_output=True, timeout=60)
    run(
        """
from PyQt6.QtWidgets import QLabel, QPushButton
from core import i18n
from core.messages import msg
os.environ["WLIB_LANGUAGES"] = "1"
i18n.start("", sys.argv[1])
assert i18n.language() == "en-XA"
def whole(window):
    for part in window.findChildren(QLabel) + window.findChildren(QPushButton):
        if not part.isVisible() or not part.text(): continue
        need = part.heightForWidth(part.width()) if part.hasHeightForWidth() else part.sizeHint().height()
        assert part.height() >= need, (part.text(), part.height(), need)
        if isinstance(part, QPushButton) or not part.wordWrap():
            assert part.width() >= part.sizeHint().width(), part.text()
        if not part.text().startswith(os.sep): assert "[" in part.text(), part.text()
def look(window):
    shot(window, "language-folder"); whole(window); window.reject()
when_open(look)
ui.ask_folder(msg("window.data_folder.wlibs_data_folder_missing"),
    msg("window.data_folder.library_in_folder_and_not_available"),
    os.path.join(os.sep, "run", "media", "someone", "Games", "wLib"))
def look(window):
    whole(window); shot(window, "language-ask"); window.reject()
when_open(look)
ui.ask(msg("window.data_folder.use_library_title"),
    msg("window.data_folder.library_is_there", folder="/somewhere/else/wLib"),
    msg("window.data_folder.use_library"), msg("common.button.cancel"))
window = ui.ProgressWindow("/somewhere/else/wLib", lambda: True)
window.show()
for step in ui._STEP_TEXT:
    window.show_step(step, 5 * 1024**3, 10 * 1024**3); app.processEvents(); whole(window)
shot(window, "language-progress")
""",
        tmp_path / "en-XA.json",
    )

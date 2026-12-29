# SPDX-License-Identifier: GPL-3.0-or-later
"""The small windows of the data folder step (core/data_folder_start.py).

Plain PyQt6 widgets, because wLib's own window does not run yet. A process that
showed one of them never goes on to the normal start: pywebview and Qt
WebEngine set up `QApplication` themselves.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable
from typing import Literal, final, override

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QCloseEvent,
    QColor,
    QGuiApplication,
    QIcon,
    QPalette,
    QShowEvent,
)
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.data_folder_check import format_size
from core.data_folder_move import DataMove, Step
from core.i18n import shown, t
from core.messages import msg, msg_join

Theme = Literal["dark", "light"]
Answer = Literal["retry", "choose", "default", "quit"]

_WIDTH = 480
_DARK = {
    QPalette.ColorRole.Window: "#18181b",
    QPalette.ColorRole.WindowText: "#f4f4f5",
    QPalette.ColorRole.Base: "#101014",
    QPalette.ColorRole.AlternateBase: "#27272a",
    QPalette.ColorRole.Text: "#f4f4f5",
    QPalette.ColorRole.Button: "#27272a",
    QPalette.ColorRole.ButtonText: "#f4f4f5",
    QPalette.ColorRole.Highlight: "#e11d48",
    QPalette.ColorRole.HighlightedText: "#ffffff",
    QPalette.ColorRole.PlaceholderText: "#a1a1aa",
}
_LIGHT = {
    QPalette.ColorRole.Window: "#fafafa",
    QPalette.ColorRole.WindowText: "#18181b",
    QPalette.ColorRole.Base: "#ffffff",
    QPalette.ColorRole.AlternateBase: "#f4f4f5",
    QPalette.ColorRole.Text: "#18181b",
    QPalette.ColorRole.Button: "#f4f4f5",
    QPalette.ColorRole.ButtonText: "#18181b",
    QPalette.ColorRole.Highlight: "#e11d48",
    QPalette.ColorRole.HighlightedText: "#ffffff",
    QPalette.ColorRole.PlaceholderText: "#52525b",
}

_STEP_TEXT: dict[Step, str] = {
    "listing": msg("window.data_folder.looking_at_files"),
    "copying": msg("window.data_folder.copying"),
    "flushing": msg("window.data_folder.writing_copy_to_drive_can_take"),
    "checking": msg("window.data_folder.checking_copy"),
    "database": msg("window.data_folder.copying_library"),
    "undoing": msg("window.data_folder.removing_copied_files"),
}


def _system_theme() -> Theme:
    hints = QGuiApplication.styleHints()
    if hints is not None and hints.colorScheme() == Qt.ColorScheme.Light:
        return "light"
    return "dark"


def apply_theme(app: QApplication, theme: Theme | None = None) -> None:
    """The system's light or dark theme, the same on every desktop."""
    chosen = theme or _system_theme()
    palette = QPalette()
    for role, color in (_LIGHT if chosen == "light" else _DARK).items():
        palette.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#71717a"))
    _ = app.setStyle("Fusion")  # i18n-ignore: name of a Qt style
    app.setPalette(palette)


def application() -> QApplication:
    """The QApplication of this process, made on first use."""
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    platform = (os.environ.get("WLIB_QPA_PLATFORM") or "").strip()
    if platform:
        os.environ["QT_QPA_PLATFORM"] = platform
    app = QApplication(["wLib"])
    app.setApplicationName("wLib")
    app.setDesktopFileName("wlib")
    icon = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "wlib.png"
    )
    if os.path.isfile(icon):
        app.setWindowIcon(QIcon(icon))
    # The next window opens after the last one closed.
    app.setQuitOnLastWindowClosed(False)
    apply_theme(app)
    return app


def _text(text: str, *, big: bool = False) -> QLabel:
    label = QLabel(shown(text))
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    if big:
        font = label.font()
        font.setPointSizeF(font.pointSizeF() * 1.25)
        font.setBold(True)
        label.setFont(font)
    return label


def _breakable(path: str) -> str:
    """A long path can wrap after each separator."""
    return path.replace("/", "/\u200b").replace("\\", "\\\u200b")


class _Window(QDialog):
    """A titled window with text and a row of buttons."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("wLib")
        self.setMinimumWidth(_WIDTH)
        self.body: QVBoxLayout = QVBoxLayout(self)
        self.body.setContentsMargins(24, 20, 24, 20)
        self.body.setSpacing(12)
        self.body.addWidget(_text(title, big=True))
        self.buttons: QHBoxLayout = QHBoxLayout()
        self.buttons.setSpacing(8)

    def fit(self) -> None:
        """Make room for longer text of another language. Qt itself keeps a new
        window below two thirds of the screen and cuts the text. Never smaller."""
        layout = self.layout()
        if layout is None:
            return
        _ = layout.activate()
        width = max(self.width(), layout.minimumSize().width())
        self.resize(width, max(self.height(), layout.heightForWidth(width)))

    @override
    def showEvent(self, a0: QShowEvent | None) -> None:  # noqa: N802
        super().showEvent(a0)
        self.fit()

    def add_button(self, text: str, action: Callable[[], None]) -> QPushButton:
        button = QPushButton(shown(text))
        button.setMinimumHeight(32)
        button.setAutoDefault(True)

        def run(_checked: bool = False) -> None:
            action()

        _ = button.clicked.connect(run)
        self.buttons.addWidget(button)
        return button


@final
class QuestionWindow(_Window):
    """One text and one or two buttons. Escape is the safe answer."""

    def __init__(self, title: str, text: str, yes: str, no: str = "") -> None:
        super().__init__(title)
        self.body.addWidget(_text(text))
        self.buttons.addStretch(1)
        self.no_button = self.add_button(no, self.reject) if no else None
        self.yes_button = self.add_button(yes, self.accept)
        self.body.addLayout(self.buttons)
        (self.no_button or self.yes_button).setDefault(True)
        (self.no_button or self.yes_button).setFocus()


def ask(title: str, text: str, yes: str, no: str) -> bool:
    _ = application()
    return QuestionWindow(title, text, yes, no).exec() == QDialog.DialogCode.Accepted


def show_message(title: str, text: str) -> None:
    _ = application()
    _ = QuestionWindow(title, text, "OK").exec()


@final
class FolderWindow(_Window):
    """The data folder cannot be used: what now?"""

    def __init__(
        self,
        title: str,
        text: str,
        folder: str,
        *,
        error: str = "",
        retry: bool = True,
    ) -> None:
        super().__init__(title)
        self.answer: Answer = "quit"
        self.body.addWidget(_text(text))
        path = _text(_breakable(folder))
        font = path.font()
        font.setFamily("monospace")
        path.setFont(font)
        self.body.addWidget(path)
        self.error_label = _text(error)
        self.error_label.setVisible(bool(error))
        self.error_label.setStyleSheet("color: #e11d48;")
        self.body.addWidget(self.error_label)
        self.quit_button = self.add_button(
            msg("window.data_folder.quit"), lambda: self._done("quit")
        )
        self.buttons.addStretch(1)
        self.default_button = self.add_button(
            msg("window.data_folder.use_default_folder"), lambda: self._done("default")
        )
        self.choose_button = self.add_button(
            msg("window.data_folder.choose_another_folder"),
            lambda: self._done("choose"),
        )
        self.retry_button = (
            self.add_button(msg("common.button.retry"), lambda: self._done("retry"))
            if retry
            else None
        )
        self.body.addLayout(self.buttons)
        first = self.retry_button or self.choose_button
        first.setDefault(True)
        first.setFocus()

    def _done(self, answer: Answer) -> None:
        self.answer = answer
        self.accept()


def ask_folder(
    title: str, text: str, folder: str, *, error: str = "", retry: bool = True
) -> Answer:
    _ = application()
    window = FolderWindow(title, text, folder, error=error, retry=retry)
    _ = window.exec()
    return window.answer


def pick_folder(start: str) -> str:
    """The folder that the user picked, or "" when they did not."""
    _ = application()
    return QFileDialog.getExistingDirectory(
        None, t("window.data_folder.choose_wlibs_data_folder"), start
    )


@final
class _Bridge(QObject):
    """Brings the worker's calls to the window's thread."""

    progress = pyqtSignal(str, object, object)
    ended = pyqtSignal()


@final
class ProgressWindow(_Window):
    """Shows the move. Cancel works until the switch to the new folder."""

    def __init__(self, target: str, cancel: Callable[[], bool]) -> None:
        super().__init__(msg("window.data_folder.moving_wlibs_data"))
        self._cancel_move = cancel
        self.ended: bool = False
        self.body.addWidget(
            _text(msg("window.data_folder.new_folder", folder=_breakable(target)))
        )
        self.status = _text(_STEP_TEXT["listing"])
        self.body.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        self.bar.setAccessibleName(t("window.data_folder.progress_of_move"))
        self.body.addWidget(self.bar)
        self.body.addWidget(_text(msg("window.data_folder.data_stays_in_old_folder")))
        self.buttons.addStretch(1)
        self.cancel_button = self.add_button(
            msg("common.button.cancel"), self.request_cancel
        )
        self.body.addLayout(self.buttons)

    def _show_status(self, text: str) -> None:
        self.status.setText(text)
        self.fit()

    def show_step(self, step: Step, done: int, total: int) -> None:
        text = _STEP_TEXT[step]
        if total > 0:
            # QProgressBar takes 32 bit numbers only.
            self.bar.setRange(0, 1000)
            self.bar.setValue(min(1000, done * 1000 // total))
            done_of_total = msg(
                "common.size_of_total", done=format_size(done), total=format_size(total)
            )
            text = msg_join([text, done_of_total])
        else:
            self.bar.setRange(0, 0)
        if self.cancel_button.isEnabled() or step == "undoing":
            self._show_status(shown(text))
        if step == "undoing":
            self.cancel_button.setEnabled(False)

    def request_cancel(self) -> None:
        if self.ended or not self.cancel_button.isEnabled():
            return
        self.cancel_button.setEnabled(False)
        # False: the switch began, so the move ends in a moment.
        self._show_status(
            t("window.data_folder.cancelling")
            if self._cancel_move()
            else t("window.data_folder.finishing")
        )

    def finish(self) -> None:
        self.ended = True
        self.accept()

    @override
    def reject(self) -> None:
        """Escape and the close button mean Cancel; the window stays until the
        work ended."""
        self.request_cancel()

    @override
    def closeEvent(self, a0: QCloseEvent | None) -> None:  # noqa: N802
        if a0 is not None and not self.ended:
            a0.ignore()
            self.request_cancel()


def run_with_progress(
    target: str,
    make_move: Callable[[Callable[[Step, int, int], None]], DataMove],
    work: Callable[[DataMove], None],
) -> None:
    """Run `work(move)` on a thread and show its progress until it ends."""
    app = application()
    bridge = _Bridge()
    last: list[tuple[Step, int, int]] = [("listing", 0, 0)]
    moved = make_move(
        lambda step, done, total: last.__setitem__(0, (step, done, total))
    )
    window = ProgressWindow(target, moved.cancel)
    # The copy threads only store numbers; the window reads them.
    timer = QTimer(window)
    _ = timer.timeout.connect(lambda: window.show_step(*last[0]))
    timer.start(100)
    _ = bridge.ended.connect(window.finish)

    def run() -> None:
        try:
            work(moved)
        finally:
            bridge.ended.emit()

    thread = threading.Thread(target=run, name="wlib-data-move", daemon=True)
    thread.start()
    while not window.ended:
        _ = window.exec()
    thread.join()
    app.processEvents()

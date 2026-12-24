# SPDX-License-Identifier: GPL-3.0-or-later
"""The tray icon of a wLib without a window (change close-to-tray, design D7).

`build_menu()` says what the menu holds; it needs no Qt. `TrayIcon` shows it
with a `QSystemTrayIcon`, made and used on the GUI thread only. The menu has a
fixed set of entries that are shown, hidden and renamed, so an open menu never
closes under the pointer.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, final

from core import main_window
from core.host_platform import is_linux, is_windows
from core.running_work import WorkItem

if TYPE_CHECKING:
    from PyQt6.QtGui import QAction, QIcon
    from PyQt6.QtWidgets import QMenu, QSystemTrayIcon

APP_NAME = "wLib"
MAX_RECENT_GAMES = 5
REFRESH_SECONDS = 5.0
AVAILABLE_SECONDS = 10.0
# At a login the panel can come later than wLib: look for it each second.
LATE_TRAY_SECONDS = 60.0
MESSAGE_MS = 10_000
# Windows drops the message when its icon goes too early.
MESSAGE_ICON_SECONDS = 30.0
ICON_SIZES = (16, 20, 22, 24, 32, 44, 48, 64)
OUTLINE_COLOR = "#f1eef6"

OPEN = "open"
RELEASE = "release"
CHECK = "check"
PAUSE = "pause"
RESUME = "resume"
RECENT = "recent"
QUIT = "quit"
STATUS = "status"
GAME = "game"


@dataclass(frozen=True)
class RecentGame:
    id: int
    title: str
    running: bool = False


@dataclass(frozen=True)
class TrayState:
    work: Sequence[WorkItem] = ()
    # DownloadQueue.summary()
    downloads: Mapping[str, int] = field(default_factory=dict[str, int])
    recent: Sequence[RecentGame] = ()
    # The library has games whose updates wLib can check, and a check runs.
    can_check: bool = False
    checking: bool = False
    # A newer release of wLib, without the "v"; "" when none is known.
    release: str = ""


@dataclass(frozen=True)
class TrayItem:
    key: str
    text: str
    enabled: bool = True
    game_id: int = 0
    children: tuple[TrayItem, ...] = ()


def _size(value: float) -> str:
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    unit = 0
    while value >= 1024 and unit < len(units) - 1:
        value /= 1024
        unit += 1
    if unit == 0:
        return f"{round(value)} B"
    return (
        f"{value:.0f} {units[unit]}" if value >= 100 else f"{value:.1f} {units[unit]}"
    )


def _time_left(seconds: int) -> str:
    if seconds < 60:
        return "under a minute left"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{minutes} min left"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest} min left" if rest else f"{hours} h left"


def _counted(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


_FILE_JOBS = {
    "install": "Installing a game",
    "move": "Moving files",
    "uninstall": "Uninstalling a game",
    "tool": "Changing game files",
    "saves": "Backing up saves",
}


def status_text(state: TrayState) -> str:
    """The running work in one line, without the name of a game."""
    kinds = {item.kind: item for item in reversed(state.work)}
    waiting = kinds.get("download")
    if waiting is not None:
        running = state.downloads.get("running", 0)
        if not running:
            return _counted(waiting.count, "download is", "downloads are") + " waiting"
        parts = [_counted(running, "download", "downloads")]
        if speed := state.downloads.get("speed", 0):
            parts.append(f"{_size(speed)}/s")
        if (eta := state.downloads.get("eta", -1)) >= 0:
            parts.append(_time_left(eta))
        return " · ".join(parts)
    if (files := kinds.get("files")) is not None:
        return _FILE_JOBS.get(files.job, "Changing game files")
    if "import" in kinds:
        return "Importing games"
    if (games := kinds.get("game")) is not None:
        return _counted(games.count, "game is", "games are") + " running"
    if "ui" in kinds:
        return "Changing the library"
    return ""


def tooltip(state: TrayState) -> str:
    return status_text(state) or APP_NAME


def build_menu(state: TrayState) -> list[TrayItem]:
    items: list[TrayItem] = []
    status = status_text(state)
    if status:
        items.append(TrayItem(STATUS, status, enabled=False))
    items.append(TrayItem(OPEN, "Open wLib"))
    if state.release:
        items.append(TrayItem(RELEASE, f"wLib {state.release} is available"))
    if state.downloads.get("pausable", 0):
        items.append(TrayItem(PAUSE, "Pause all downloads"))
    elif state.downloads.get("paused", 0):
        items.append(TrayItem(RESUME, "Resume all downloads"))
    if state.checking:
        items.append(TrayItem(CHECK, "Checking for game updates…", enabled=False))
    elif state.can_check:
        items.append(TrayItem(CHECK, "Check for game updates"))
    games = tuple(
        TrayItem(
            GAME,
            f"{game.title} (running)" if game.running else game.title,
            enabled=not game.running,
            game_id=game.id,
        )
        for game in state.recent[:MAX_RECENT_GAMES]
    )
    if games:
        items.append(TrayItem(RECENT, "Recent games", children=games))
    items.append(TrayItem(QUIT, "Quit wLib"))
    return items


@dataclass
class TrayActions:
    open: Callable[[], None]
    pause: Callable[[], None]
    resume: Callable[[], None]
    launch: Callable[[int], None]
    check: Callable[[], None]
    release: Callable[[], None]
    quit: Callable[[], None]
    # The click on a Windows notification, with the page to show.
    message_clicked: Callable[[str], None]


def _label(text: str) -> str:
    """Qt reads a single & as the mark of a keyboard shortcut."""
    return text.replace("&", "&&")


def outlined_icon(path: str) -> QIcon | None:
    """The app icon with a light outline. The icon is nearly black, so without
    one it cannot be seen on a dark taskbar. GUI thread only."""
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtGui import QColor, QIcon, QPainter, QPixmap

    source = QPixmap(path)
    if source.isNull():
        return None
    icon = QIcon()
    for size in ICON_SIZES:
        width = max(1, round(size / 16))
        image = source.scaled(
            size - 2 * width,
            size - 2 * width,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        light = QPixmap(image)
        painter = QPainter(light)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(light.rect(), QColor(OUTLINE_COLOR))
        _ = painter.end()
        result = QPixmap(size, size)
        result.fill(Qt.GlobalColor.transparent)
        painter = QPainter(result)
        left = (size - image.width()) // 2
        top = (size - image.height()) // 2
        for x in range(-width, width + 1):
            for y in range(-width, width + 1):
                painter.drawPixmap(QPoint(left + x, top + y), light)
        painter.drawPixmap(QPoint(left, top), image)
        _ = painter.end()
        icon.addPixmap(result)
    return icon


def _new_action(menu: QMenu) -> QAction:
    from PyQt6.QtGui import QAction

    action = QAction(menu)
    menu.addAction(action)  # pyright: ignore[reportUnknownMemberType]
    return action


@final
class TrayIcon:
    """The methods may be called from any thread."""

    def __init__(
        self,
        icon_path: str,
        actions: TrayActions,
        read_state: Callable[[], TrayState],
        wanted: Callable[[], bool],
    ) -> None:
        """`read_state` runs on a thread of the tray and may read the database.
        `wanted` is the rule for the permanent icon."""
        self._icon_path = icon_path
        self._actions = actions
        self._read_state = read_state
        self._wanted = wanted
        self._icon: QSystemTrayIcon | None = None
        self._menu: QMenu | None = None
        self._entries: dict[str, QAction] = {}
        self._games: list[QAction] = []
        self._game_ids: list[int] = []
        self._gui_thread = 0
        self._available = False
        self._state = TrayState()
        self._route = ""
        # Until this message's icon may go again; 0: no message.
        self._message = 0
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._thread_lock = threading.Lock()
        self._stopped = False
        self._window_exists = False

    # --- GUI thread -------------------------------------------------------

    def create(self) -> None:
        self._gui_thread = threading.get_ident()
        if is_windows():
            # Notifications use the icon too.
            self._make_icon()
        self._read_available()

    def _make_icon(self) -> None:
        from PyQt6.QtGui import QIcon
        from PyQt6.QtWidgets import QMenu, QSystemTrayIcon

        icon = QSystemTrayIcon(self._load_icon(QIcon))
        icon.setToolTip(APP_NAME)
        menu = QMenu()
        self._fill(menu)
        icon.setContextMenu(menu)
        reasons = QSystemTrayIcon.ActivationReason

        def activated(reason: QSystemTrayIcon.ActivationReason) -> None:
            # A right click also comes here on Windows; it only opens the menu.
            if reason in (reasons.Trigger, reasons.DoubleClick):
                self._actions.open()

        main_window.connect(icon.activated, activated)
        main_window.connect(
            icon.messageClicked, lambda: self._actions.message_clicked(self._route)
        )
        main_window.connect(menu.aboutToShow, self._wake.set)
        self._icon = icon
        self._menu = menu
        self._apply(self._state)

    def _load_icon(self, kind: type[QIcon]) -> QIcon:
        return outlined_icon(self._icon_path) or kind(self._icon_path)

    def _fill(self, menu: QMenu) -> None:
        from PyQt6.QtWidgets import QMenu

        def add(key: str, run: Callable[[], None] | None) -> None:
            action = _new_action(menu)
            if run is not None:
                main_window.connect(action.triggered, lambda _checked=False: run())
            self._entries[key] = action

        add(STATUS, None)
        first = menu.addSeparator()
        assert first is not None
        self._entries["status-line"] = first
        add(OPEN, self._actions.open)
        add(RELEASE, self._actions.release)
        add(PAUSE, self._actions.pause)
        add(RESUME, self._actions.resume)
        add(CHECK, self._actions.check)
        recent = QMenu(menu)
        for index in range(MAX_RECENT_GAMES):
            action = _new_action(recent)
            main_window.connect(
                action.triggered,
                lambda _checked=False, index=index: self._launch(index),
            )
            self._games.append(action)
        entry = menu.addMenu(recent)
        assert entry is not None
        self._entries[RECENT] = entry
        _ = menu.addSeparator()
        add(QUIT, self._actions.quit)

    def _launch(self, index: int) -> None:
        if index < len(self._game_ids):
            self._actions.launch(self._game_ids[index])

    def _apply(self, state: TrayState) -> None:
        if self._icon is None:
            return
        items = {item.key: item for item in build_menu(state)}
        for key, action in self._entries.items():
            item = items.get(STATUS if key == "status-line" else key)
            action.setVisible(item is not None)
            if item is not None and key != "status-line":
                action.setText(_label(item.text))
                action.setEnabled(item.enabled)
        recent = items.get(RECENT)
        games = recent.children if recent is not None else ()
        self._game_ids = [game.game_id for game in games]
        for index, action in enumerate(self._games):
            action.setVisible(index < len(games))
            if index < len(games):
                action.setText(_label(games[index].text))
                action.setEnabled(games[index].enabled)
        self._icon.setToolTip(tooltip(state))

    def _sync(self) -> None:
        """Show or hide the icon."""
        if self._icon is None:
            return
        visible = not self._stopped and (self._wanted() or self._message > 0)
        if self._icon.isVisible() != visible:
            if visible:
                self._name_app()
            self._icon.setVisible(visible)

    def _name_app(self) -> None:
        """A Linux tray lists the icon under the name of the Qt application,
        which is the name of the program file. Only now, because the window
        class and the WebEngine profile come from that name too."""
        from PyQt6.QtCore import QCoreApplication

        if is_linux():
            QCoreApplication.setApplicationName(APP_NAME)

    def _read_available(self) -> None:
        from PyQt6.QtWidgets import QSystemTrayIcon

        self._available = QSystemTrayIcon.isSystemTrayAvailable()
        if self._available and self._icon is None and not self._stopped:
            # Only now: on X11 Qt never registers an icon that it made before
            # the desktop had a tray.
            self._make_icon()
            if self._window_exists:
                self._sync()

    # --- any thread -------------------------------------------------------

    def available(self) -> bool:
        """Whether the desktop has a tray. Fresh on the GUI thread; elsewhere
        from the last check."""
        if not self._gui_thread or self._stopped:
            return False
        if threading.get_ident() == self._gui_thread:
            self._read_available()
        return self._available

    def available_now(self, timeout: float = 0.5) -> bool:
        """`available()` with a fresh check, for a bridge thread."""
        if not self._gui_thread or threading.get_ident() == self._gui_thread:
            return self.available()
        checked = threading.Event()

        def check() -> None:
            self._read_available()
            checked.set()

        if main_window.run_on_gui(check):
            _ = checked.wait(timeout)
        return self.available()

    def update(self) -> None:
        """The rule, the work or the recent games changed. The first call comes
        once the window exists; before it no icon shows, see _name_app()."""
        self._window_exists = True
        _ = main_window.run_on_gui(self._sync)
        if self._wanted() and not self._stopped:
            with self._thread_lock:
                if self._thread is None and self._gui_thread:
                    self._thread = threading.Thread(
                        target=self._watch, name="wlib-tray", daemon=True
                    )
                    self._thread.start()
        self._wake.set()

    def _watch(self) -> None:
        """Keep the menu and the tooltip current while the icon is shown."""
        started = checked = time.monotonic()
        while True:
            self._wake.clear()
            now = time.monotonic()
            searching = not self._available and now - started < LATE_TRAY_SECONDS
            if now - checked >= (1.0 if searching else AVAILABLE_SECONDS):
                checked = now
                _ = main_window.run_on_gui(self._read_available)
            self.refresh()
            with self._thread_lock:
                if self._stopped or not self._wanted():
                    self._thread = None
                    return
            _ = self._wake.wait(1.0 if searching else REFRESH_SECONDS)

    def refresh(self) -> None:
        try:
            state = self._read_state()
        except Exception as exc:
            print(f"[wLib] Could not read the tray menu: {type(exc).__name__}: {exc}")
            return
        if state != self._state:
            self._state = state
            _ = main_window.run_on_gui(lambda: self._apply(state))

    def notify(self, title: str, body: str, route: str) -> None:
        """A notification of the icon (Windows). Without a permanent icon it
        appears only as long as Windows needs it."""

        def show() -> None:
            if self._icon is None or self._stopped:
                return
            self._route = route
            self._message += 1
            self._sync()
            self._icon.showMessage(title, body, self._icon.icon(), MESSAGE_MS)
            main_window.call_later(int(MESSAGE_ICON_SECONDS * 1000), done)

        def done() -> None:
            self._message -= 1
            self._sync()

        _ = main_window.run_on_gui(show)

    def stop(self) -> None:
        """Remove the icon. Runs at each exit."""
        self._stopped = True
        self._wake.set()
        _ = main_window.run_on_gui(self._sync)

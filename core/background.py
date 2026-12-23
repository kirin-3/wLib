# SPDX-License-Identifier: GPL-3.0-or-later
# pyright: reportPrivateUsage=false
"""What wLib does without its window (change close-to-tray).

Connects the parts that need no knowledge of each other: the close decision
(core/app_close.py), the tray (core/tray.py), the download notifications
(core/download_notifications.py) and keep awake (core/keep_awake.py). `Api`
makes one `Background`; `main.py` installs the window.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from typing import Protocol, cast, final

from core import desktop_notify, main_window, power
from core.app_close import CLOSE_BEHAVIOR_SETTING, CloseController, CloseEffects
from core.download_notifications import (
    DOWNLOAD_NOTIFICATIONS_SETTING,
    DOWNLOADS_ROUTE,
    Change,
    DownloadNotifier,
    change_from_job,
)
from core.host_platform import is_windows
from core.keep_awake import KEEP_AWAKE_SETTING, DownloadKeepAwake
from core.running_work import WorkItem, WorkSource, running_work, work_payload
from core.tray import MAX_RECENT_GAMES, RecentGame, TrayActions, TrayIcon, TrayState

OPEN_PAGE_EVENT = "wlib-open-page"
CLOSE_REQUEST_EVENT = "wlib-close-request"


class _EventHook(Protocol):
    def __iadd__(self, handler: Callable[[], object]) -> _EventHook: ...


class BackgroundApi(WorkSource, Protocol):
    """The part of `Api` that wLib needs without its window."""

    _window_focused: bool

    def _post_ui_event(self, name: str, detail: object = None) -> None: ...

    def get_running_games(self) -> list[int]: ...

    def launch_saved_game(self, game_id: int) -> Mapping[str, object]: ...

    def resume_all_downloads(self) -> dict[str, object]: ...


def _work_text(work: Sequence[WorkItem]) -> str:
    """What a wLib without a window waits for."""
    kinds = {item.kind for item in work}
    parts = [
        text
        for kind, text in (
            ("download", "your downloads"),
            ("files", "a file job"),
            ("import", "an import"),
            ("game", "your game"),
            ("ui", "a library change"),
        )
        if kind in kinds
    ]
    return " and ".join([", ".join(parts[:-1]), parts[-1]] if parts[1:] else parts)


def _startable(game: Mapping[str, object]) -> bool:
    """A game that opens in the browser cannot start from the tray."""
    from core.game_launch import request_from_game

    try:
        _ = request_from_game(game)
    except ValueError:
        return False
    return True


@final
class Background:
    def __init__(self, api: BackgroundApi) -> None:
        self._api = api
        self.close: CloseController | None = None
        self.tray: TrayIcon | None = None
        self.notifier = DownloadNotifier(
            self._read_change,
            lambda title, body: desktop_notify.send_notification(
                title, body, DOWNLOADS_ROUTE
            ),
            self._notifications_wanted,
        )
        self.keep_awake = DownloadKeepAwake(
            lambda: self._setting(KEEP_AWAKE_SETTING) == "true",
            lambda: api._download_queue.summary()["running"] > 0,
            lambda: power.on_battery(),
        )

    @staticmethod
    def _setting(key: str) -> object:
        from core.database import get_setting

        return get_setting(key)

    # --- the window -------------------------------------------------------

    def install(
        self,
        window: object,
        *,
        destroy: Callable[[], None],
        hide: Callable[[], None],
        icon_path: str,
        gaming_mode: Callable[[], bool],
    ) -> CloseController:
        """Connect the main window, before PyWebView starts. `hide` runs on the
        GUI thread."""

        def hide_window() -> None:
            # Before the page can report it: a frozen page never does.
            self._api._window_focused = False
            _ = main_window.run_on_gui(hide)

        tray = TrayIcon(
            icon_path,
            TrayActions(
                open=main_window.show_main_window,
                pause=lambda: self._run(self._pause_all),
                resume=lambda: self._run(self._resume_all),
                launch=lambda game_id: self._run(lambda: self._launch(game_id)),
                quit=lambda: controller.request_quit(),
                message_clicked=self.open_page,
            ),
            self._tray_state,
            lambda: controller.tray_wanted(),
        )
        controller = CloseController(
            CloseEffects(
                work=lambda: running_work(self._api),
                hide=hide_window,
                # Not inside the close event of the same window.
                show=lambda: main_window.show_main_window(later=True),
                destroy=destroy,
                ask=self._ask,
                tray_available=tray.available,
                gaming_mode=gaming_mode,
                notify_running=self._notify_running,
                changed=tray.update,
            ),
            self._setting(CLOSE_BEHAVIOR_SETTING),
        )
        self.close = controller
        self.tray = tray
        main_window.set_hooks(shown=controller.window_shown)

        def ready() -> None:
            self._prepare_app(controller)
            tray.create()
            if is_windows():
                desktop_notify.set_tray_sender(tray.notify)
            # Once the window exists, see TrayIcon._name_app().
            _ = main_window.run_on_gui(tray.update, later=True)

        events = cast(object, getattr(window, "events", None))
        for name, handler in (("before_show", ready), ("closing", self._closing)):
            hook = cast(_EventHook | None, getattr(events, name, None))
            if hook is not None:
                hook += handler
        self.keep_awake.setting_changed()
        return controller

    def _closing(self) -> bool:
        # PyWebView closes the window unless a handler returns False.
        return self.close is None or self.close.on_closing()

    @staticmethod
    def _prepare_app(controller: CloseController) -> None:
        """Runs on the GUI thread, once the Qt app exists."""
        from PyQt6.QtGui import QGuiApplication

        app = QGuiApplication.instance()
        if not isinstance(app, QGuiApplication):
            return
        # A closed file dialog must not end a wLib whose main window is hidden.
        # PyWebView ends the app itself when its last window closes.
        app.setQuitOnLastWindowClosed(False)
        # Windows shutdown; on Linux the session ends with SIGTERM.

        def session_ends(_manager: object) -> None:
            controller.session_ends()

        main_window.connect(app.commitDataRequest, session_ends)

    def open_page(self, route: str) -> None:
        """Show the window on a page of the app."""
        main_window.show_main_window()
        if route:
            self._api._post_ui_event(OPEN_PAGE_EVENT, {"path": route})

    def _ask(self, work: Sequence[WorkItem]) -> None:
        self._api._post_ui_event(CLOSE_REQUEST_EVENT, {"work": work_payload(work)})

    def request_quit(self) -> None:
        if self.close is not None:
            self.close.request_quit()

    def set_close_choice(self, choice: str) -> None:
        if self.close is not None:
            self.close.set_choice(choice)

    def tray_available(self) -> bool:
        return self.tray is not None and self.tray.available_now()

    # --- the tray ---------------------------------------------------------

    @staticmethod
    def _run(function: Callable[[], None]) -> None:
        """A menu action must not hold up the GUI thread."""

        def guarded() -> None:
            try:
                function()
            except Exception as exc:
                print(f"[wLib] A tray action failed: {type(exc).__name__}: {exc}")

        threading.Thread(target=guarded, name="wlib-tray-action", daemon=True).start()

    def _tray_state(self) -> TrayState:
        from core.database import get_recent_games

        running = set(self._api.get_running_games())
        # More than needed: a browser game takes no place in the list.
        recent = [
            RecentGame(
                game_id, str(game.get("title") or "Game"), running=game_id in running
            )
            for game in get_recent_games(MAX_RECENT_GAMES * 4)
            if (game_id := int(str(game.get("id") or 0))) and _startable(game)
        ]
        return TrayState(
            running_work(self._api),
            self._api._download_queue.summary(),
            recent[:MAX_RECENT_GAMES],
        )

    def _pause_all(self) -> None:
        if self._api._download_queue.summary()["losing"]:
            # The page asks before it throws a started download away.
            self.open_page(DOWNLOADS_ROUTE)
            return
        if self.close is not None:
            self.close.paused_from_tray(True)
        _ = self._api._download_queue.pause_all()
        self.on_change()

    def _resume_all(self) -> None:
        result = self._api.resume_all_downloads()
        if result.get("success") is not True:
            # Local only: the page asks for permission.
            self.open_page(DOWNLOADS_ROUTE)
            return
        if self.close is not None:
            self.close.paused_from_tray(False)
        self.on_change()

    def _launch(self, game_id: int) -> None:
        result = self._api.launch_saved_game(game_id)
        if self.tray is not None:
            self.tray.update()
        if result.get("success") is True:
            return
        main_window.show_main_window()
        self._api._post_ui_event(
            "wlib-launch-error",
            {"error": str(result.get("error") or "The game could not be started.")},
        )

    # --- downloads --------------------------------------------------------

    def on_attention(self, job_id: str, state: str) -> None:
        self.notifier.on_attention(job_id, state)

    def on_change(self) -> None:
        """The queue changed. Runs on any thread, without the queue's lock."""
        self.keep_awake.update()
        if self.tray is not None:
            self.tray.update()

    def _read_change(self, job_id: str) -> Change | None:
        from core.database import get_game

        info = self._api._download_queue.attention_info(job_id)
        if info is None:
            return None
        game = get_game(int(str(info["game_id"])))
        return change_from_job(
            info, str((game or {}).get("title") or info.get("title") or "")
        )

    def _notifications_wanted(self) -> bool:
        return (
            not self._api._window_focused
            and self._setting(DOWNLOAD_NOTIFICATIONS_SETTING) != "off"
        )

    def _notify_running(self, work: Sequence[WorkItem]) -> None:
        # Not a download notification: it says how to get the window back.
        reason = (
            f"It finishes {_work_text(work)}, then quits."
            if work
            else "Its downloads are paused."
        )
        desktop_notify.send_notification(
            "wLib is still running",
            f"{reason} Start wLib again to open the window.",
            "",
        )

    def stop(self) -> None:
        """The UI loop has ended. Runs on the GUI thread."""
        desktop_notify.set_tray_sender(None)
        if self.tray is not None:
            # Also while a notification still holds the icon: Windows keeps the
            # icon of a process that ended without removing it.
            self.tray.stop()
        self.keep_awake.stop()

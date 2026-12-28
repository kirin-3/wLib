# SPDX-License-Identifier: GPL-3.0-or-later
"""The tray menu and icon (core/tray.py) and its actions (core/background.py)."""

import threading
import time

import pytest

from core import i18n, main_window
from core.app_close import CloseController, CloseEffects
from core.running_work import WorkItem
from core.tray import (
    MAX_RECENT_GAMES,
    RecentGame,
    TrayActions,
    TrayIcon,
    TrayState,
    build_menu,
    status_text,
    tooltip,
)

RUNNING = {
    "running": 2,
    "speed": 12 * 1024 * 1024,
    "eta": 150,
    "pausable": 2,
    "paused": 0,
    "losing": 0,
}
DOWNLOADS = WorkItem("download", 2, titles=("Secret Alpha", "Secret Beta"))


def texts(state):
    return [item.text for item in build_menu(state)]


def test_without_work_the_menu_is_short():
    assert texts(TrayState()) == ["Open wLib", "Quit wLib"]
    assert tooltip(TrayState()) == "wLib"


def test_two_downloads():
    state = TrayState([DOWNLOADS], RUNNING)
    line = "2 downloads · 12.0 MiB/s · 2 min left"
    assert texts(state) == [line, "Open wLib", "Pause all downloads", "Quit wLib"]
    assert build_menu(state)[0].enabled is False
    assert tooltip(state) == line


def test_waiting_downloads_and_unknown_time():
    assert (
        status_text(TrayState([WorkItem("download", 1)], {"running": 0}))
        == "1 download is waiting"
    )
    assert (
        status_text(TrayState([DOWNLOADS], {"running": 1, "speed": 0, "eta": -1}))
        == "1 download"
    )


@pytest.mark.parametrize(
    ("item", "line"),
    [
        (WorkItem("game", 1, game_ids=(1,), titles=("Secret",)), "1 game is running"),
        (WorkItem("game", 2), "2 games are running"),
        (WorkItem("files", 1, "install", titles=("Secret",)), "Installing a game"),
        (WorkItem("files", 1, "copy"), "Copying games"),
        (WorkItem("files", 1, "saves"), "Backing up saves"),
        (WorkItem("import", 1), "Importing games"),
        (WorkItem("ui", 1), "Changing the library"),
    ],
)
def test_other_work(item, line):
    state = TrayState([item])
    assert texts(state)[0] == line == tooltip(state)


def test_the_status_never_names_a_game():
    work = [
        DOWNLOADS,
        WorkItem("files", 1, "move", titles=("Secret",)),
        WorkItem("game", 1, titles=("Secret",)),
    ]
    for count in range(len(work)):
        state = TrayState(work[count:], RUNNING)
        assert "Secret" not in status_text(state) + tooltip(state)


def test_all_paused_offers_resume():
    state = TrayState([], {"pausable": 0, "paused": 2})
    assert texts(state) == ["Open wLib", "Resume all downloads", "Quit wLib"]
    # One still runs: pausing comes first.
    assert "Pause all downloads" in texts(TrayState([], {"pausable": 1, "paused": 2}))


def test_recent_games():
    games = [RecentGame(n, f"Game {n}", running=n == 2) for n in range(1, 8)]
    menu = build_menu(TrayState(recent=games))
    recent = menu[-2]
    assert recent.text == "Recent games" and menu[-1].text == "Quit wLib"
    assert len(recent.children) == MAX_RECENT_GAMES == 5
    assert [(g.text, g.enabled) for g in recent.children[:2]] == [
        ("Game 1", True),
        ("Game 2 (running)", False),
    ]


def test_game_updates_can_be_checked():
    assert texts(TrayState(can_check=True)) == [
        "Open wLib",
        "Check for game updates",
        "Quit wLib",
    ]
    # Also when the check runs and the library changed meanwhile.
    for can_check in (True, False):
        entry = build_menu(TrayState(can_check=can_check, checking=True))[1]
        assert entry.text == "Checking for game updates…" and entry.enabled is False


def test_a_new_release_is_named():
    assert texts(TrayState(release="2.2.0")) == [
        "Open wLib",
        "wLib 2.2.0 is available",
        "Quit wLib",
    ]


# --- the Qt icon ------------------------------------------------------------


class Desktop:
    """A desktop whose tray can go away."""

    def __init__(self, app, monkeypatch):
        from PyQt6.QtWidgets import QSystemTrayIcon

        self.app = app
        self.tray = True
        self.shown = []
        monkeypatch.setattr(
            QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: self.tray)
        )
        monkeypatch.setattr(
            QSystemTrayIcon,
            "showMessage",
            lambda _icon, title, body, *_rest: self.shown.append((title, body)),
        )

        class Hook(list):
            def __iadd__(self, handler):
                self.append(handler)
                return self

        class Window:
            native = None

            class events:  # noqa: N801
                before_show = Hook()

        main_window.install(Window)
        for ready in Window.events.before_show:
            ready()

    def settle(self, done=lambda: False, seconds=0.1):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not done():
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()


@pytest.fixture
def desktop(widgets_app, monkeypatch):
    return Desktop(widgets_app, monkeypatch)


@pytest.fixture
def icon(desktop):
    calls = []
    holder = {"wanted": False, "state": TrayState()}
    actions = TrayActions(
        open=lambda: calls.append("open"),
        pause=lambda: calls.append("pause"),
        resume=lambda: calls.append("resume"),
        launch=lambda game_id: calls.append(("launch", game_id)),
        check=lambda: calls.append("check"),
        release=lambda: calls.append("release"),
        quit=lambda: calls.append("quit"),
        message_clicked=lambda route: calls.append(("message", route)),
    )
    tray = TrayIcon("", actions, lambda: holder["state"], lambda: holder["wanted"])
    tray.create()
    yield tray, holder, calls, desktop
    holder["wanted"] = False
    tray.stop()
    desktop.settle(lambda: tray._thread is None, 2)


def visible_texts(tray):
    return [
        action.text()
        for action in tray._menu.actions()
        if action.isVisible() and not action.isSeparator()
    ]


def test_the_icon_follows_the_rule(icon):
    tray, holder, _calls, desktop = icon
    assert not tray._icon.isVisible()
    holder["wanted"] = True
    # From another thread, like the answer of the page.
    worker = threading.Thread(target=tray.update)
    worker.start()
    worker.join()
    desktop.settle(tray._icon.isVisible)
    assert tray._icon.isVisible()
    holder["wanted"] = False
    tray.update()
    assert not tray._icon.isVisible()


def test_no_icon_before_the_window_exists(icon, monkeypatch):
    # The window class and the WebEngine profile come from the old name of the
    # Qt app, and the first icon renames it.
    tray, holder, _calls, desktop = icon
    named = []
    monkeypatch.setattr(tray, "_name_app", lambda: named.append(1))
    holder["wanted"] = True
    assert tray.available() is True
    desktop.settle()
    assert not tray._icon.isVisible() and not named
    tray.update()
    desktop.settle(tray._icon.isVisible)
    assert tray._icon.isVisible() and named == [1]


def test_the_menu_shows_the_state_and_runs_the_actions(icon):
    tray, holder, calls, desktop = icon
    holder["wanted"] = True
    holder["state"] = TrayState(
        [DOWNLOADS], RUNNING, [RecentGame(7, "Rock & Roll"), RecentGame(8, "B", True)]
    )
    tray.update()
    desktop.settle(lambda: len(visible_texts(tray)) == 5, 2)
    assert visible_texts(tray) == [
        "2 downloads · 12.0 MiB/s · 2 min left",
        "Open wLib",
        "Pause all downloads",
        "Recent games",
        "Quit wLib",
    ]
    assert tray._icon.toolTip() == "2 downloads · 12.0 MiB/s · 2 min left"
    # A single & would only mark a shortcut.
    assert [g.text() for g in tray._games[:2]] == ["Rock && Roll", "B (running)"]
    assert [g.isEnabled() for g in tray._games[:2]] == [True, False]
    assert not tray._games[2].isVisible()

    for key in ("open", "pause", "check", "release", "quit"):
        tray._entries[key].setEnabled(True)
        tray._entries[key].trigger()
    tray._games[0].trigger()
    tray._games[1].trigger()  # running: disabled, does nothing
    assert calls == ["open", "pause", "check", "release", "quit", ("launch", 7)]


def test_only_a_plain_or_double_click_opens_the_window(icon):
    from PyQt6.QtWidgets import QSystemTrayIcon

    tray, _holder, calls, _desktop = icon
    reasons = QSystemTrayIcon.ActivationReason
    tray._icon.activated.emit(reasons.Context)
    tray._icon.activated.emit(reasons.MiddleClick)
    assert calls == []
    tray._icon.activated.emit(reasons.Trigger)
    tray._icon.activated.emit(reasons.DoubleClick)
    assert calls == ["open", "open"]


def test_quit_removes_the_icon(icon):
    tray, holder, _calls, desktop = icon
    holder["wanted"] = True
    tray.update()
    assert tray._icon.isVisible()
    tray.stop()
    assert not tray._icon.isVisible()
    assert tray.available() is False
    desktop.settle(lambda: tray._thread is None, 2)
    assert tray._thread is None


def test_the_end_of_the_app_removes_an_icon_with_a_message(background, icon):
    api, controls, _shown = background
    tray, _holder, _calls, _desktop = icon
    controls.tray = tray
    tray.notify("Download finished", "Alpha is ready to install", "/downloads")
    assert tray._icon.isVisible()
    api.stop_close_control()
    assert not tray._icon.isVisible()


def test_the_icon_can_be_seen_on_a_dark_and_a_light_panel(widgets_app):
    from pathlib import Path

    from core.tray import ICON_SIZES, tray_icon

    icon = tray_icon(str(Path(__file__).parent.parent / "wlib-tray.png"))
    assert [size.width() for size in icon.availableSizes()] == list(ICON_SIZES)
    image = icon.pixmap(22, 22).toImage()
    solid = [
        color.lightness()
        for x in range(image.width())
        for y in range(image.height())
        if (color := image.pixelColor(x, y)).alpha() > 200
    ]
    # The tile is neither dark nor light, and it fills most of the square.
    assert len(solid) > 0.9 * image.width() * image.height()
    assert sum(90 < value < 200 for value in solid) > len(solid) / 2
    assert tray_icon("/missing.png") is None


def test_a_message_shows_the_icon_only_as_long_as_needed(icon, monkeypatch):
    monkeypatch.setattr("core.tray.MESSAGE_ICON_SECONDS", 0.05)
    tray, holder, calls, desktop = icon
    tray.notify("Download finished", "Alpha is ready to install", "/downloads")
    assert desktop.shown == [("Download finished", "Alpha is ready to install")]
    assert tray._icon.isVisible()
    tray._icon.messageClicked.emit()
    assert calls == [("message", "/downloads")]
    desktop.settle(lambda: not tray._icon.isVisible(), 2)
    assert not tray._icon.isVisible()

    # The window was hidden meanwhile: the icon stays.
    tray.notify("Again", "", "/downloads")
    holder["wanted"] = True
    desktop.settle(seconds=0.15)
    assert tray._icon.isVisible()


def test_the_availability_is_fresh_on_the_gui_thread(icon):
    tray, _holder, _calls, desktop = icon
    assert tray.available()
    desktop.tray = False
    assert not tray.available()
    desktop.tray = True

    # A bridge thread gets a fresh answer too, while the GUI loop runs.
    answers = []
    worker = threading.Thread(target=lambda: answers.append(tray.available_now(2)))
    worker.start()
    desktop.settle(lambda: bool(answers), 2)
    worker.join()
    assert answers == [True]


def controller_with(tray, desktop, clock):
    """The close control on the faked availability, without its thread."""
    calls = []
    control = CloseController(
        CloseEffects(
            work=lambda: [],
            hide=lambda: calls.append("hide"),
            show=lambda: None,
            destroy=lambda: calls.append("destroy"),
            ask=lambda _work: None,
            tray_available=tray.available,
        ),
        "tray",
        clock=lambda: clock["now"],
        run_thread=False,
    )
    return control, calls


def test_a_missing_tray_at_the_close(icon):
    tray, _holder, _calls, desktop = icon
    desktop.tray = False
    control, calls = controller_with(tray, desktop, {"now": 0.0})
    assert control.on_closing() is True
    assert calls == []


@pytest.mark.parametrize(("gone", "quits"), [(10, False), (62, True)])
def test_a_tray_that_goes_away(icon, gone, quits):
    tray, _holder, _calls, desktop = icon
    clock = {"now": 0.0}
    control, calls = controller_with(tray, desktop, clock)
    assert control.on_closing() is False
    desktop.tray = False
    for _ in range(gone // 2 + 1):
        clock["now"] += 2
        control.check()
    desktop.tray = True if not quits else desktop.tray
    for _ in range(10):
        if "destroy" in calls:
            break
        clock["now"] += 2
        control.check()
    assert ("destroy" in calls) is quits


# --- the actions ------------------------------------------------------------


@pytest.fixture
def background(monkeypatch):
    from core.api import Api

    api = Api()
    shown = []
    monkeypatch.setattr(main_window, "show_main_window", lambda: shown.append(True))
    monkeypatch.setattr(api, "window", object(), raising=False)
    return api, api._background, shown


def test_recent_games_come_from_the_play_sessions(background, monkeypatch):
    from core import database

    api, control, _shown = background

    def add(title, exe, **fields):
        assert database.add_game(title, exe) is not None
        game_id = next(
            int(str(g["id"])) for g in database.get_all_games() if g["title"] == title
        )
        if fields:
            assert database.update_game(game_id, fields)
        return game_id

    ids = {
        "Old": add("Old", "/g/old.exe"),
        "New": add("New", "/g/new.exe"),
        "Never played": add("Never played", "/g/never.exe"),
        "Archived": add("Archived", "/g/arch.exe", play_status="Archived"),
        "Web": add("Web", "/g/index.html", html_player="browser"),
        "Gone": add("Gone", ""),
    }
    for index, title in enumerate(["Old", "New", "Archived", "Web", "Gone"]):
        with database.get_connection() as conn:
            conn.execute(
                "INSERT INTO play_sessions (game_id, version, started_at)"
                " VALUES (?, '1', ?)",
                (ids[title], f"2026-12-0{index + 1}T00:00:00"),
            )
    monkeypatch.setattr(api, "get_running_games", lambda: [ids["Old"]])
    assert control._tray_state().recent == [
        RecentGame(ids["New"], "New"),
        RecentGame(ids["Old"], "Old", running=True),
    ]


def test_pause_and_resume_do_the_same_as_the_downloads_page(
    background, monkeypatch, posted_events
):
    api, control, shown = background
    calls = []
    monkeypatch.setattr(
        api._download_queue, "pause_all", lambda: calls.append("pause") or 2
    )
    monkeypatch.setattr(
        api, "resume_all_downloads", lambda: calls.append("resume") or {"success": True}
    )
    control._pause_all()
    control._resume_all()
    assert calls == ["pause", "resume"] and shown == [] and posted_events == []


def test_a_pause_that_loses_data_asks_on_the_downloads_page(
    background, monkeypatch, posted_events
):
    api, control, shown = background
    monkeypatch.setattr(api._download_queue, "summary", lambda: {"losing": 1})
    monkeypatch.setattr(
        api._download_queue, "pause_all", lambda: pytest.fail("paused without asking")
    )
    control._pause_all()
    assert shown == [True]
    assert posted_events == [("wlib-open-page", {"path": "/downloads"})]


def test_a_resume_that_needs_permission_opens_the_downloads_page(
    background, monkeypatch, posted_events
):
    api, control, shown = background
    monkeypatch.setattr(api, "resume_all_downloads", lambda: {"success": False})
    control._resume_all()
    assert shown == [True]
    assert posted_events == [("wlib-open-page", {"path": "/downloads"})]


def test_a_check_from_the_tray_does_the_same_as_check_all(
    background, monkeypatch, posted_events
):
    api, control, shown = background
    calls = []

    def check(game_ids=None, **options):
        calls.append((game_ids, options))
        return {"success": True}

    monkeypatch.setattr(api, "check_all_updates", check)
    control._check_updates()
    assert calls == [(None, {"from_tray": True})]
    assert shown == [] and posted_events == []


def test_a_check_that_needs_permission_opens_the_updates_page(
    background, monkeypatch, posted_events
):
    api, control, shown = background
    from core import database

    database.update_setting("local_only", "true")
    monkeypatch.setattr(api, "_update_check_running", lambda: False)
    result = api.check_from_tray()
    if result["success"] is True:
        pytest.fail("Local only did not stop the check")
    control._check_updates()
    assert shown == [True]
    assert posted_events == [("wlib-open-page", {"path": "/updates"})]


def test_a_check_that_runs_already_opens_nothing(
    background, monkeypatch, posted_events
):
    api, control, shown = background
    monkeypatch.setattr(api, "check_from_tray", lambda: {"success": False})
    monkeypatch.setattr(api, "_update_check_running", lambda: True)
    control._check_updates()
    assert shown == [] and posted_events == []


def test_the_menu_follows_the_library_and_the_release(background, monkeypatch):
    from core import database
    from core.api_mixins import schedule

    api, control, _shown = background
    state = control._tray_state()
    assert not state.can_check and not state.checking and state.release == ""

    assert database.add_game("Alpha", "/g/a.exe") is not None
    game_id = int(str(database.get_all_games()[0]["id"]))
    assert database.update_game(
        game_id, {"f95_url": "https://f95zone.to/threads/alpha.1/"}
    )
    assert not control._tray_state().can_check, "the answer is kept for a minute"
    monkeypatch.setattr(schedule, "GAMES_TO_CHECK_SECONDS", 0.0)
    assert control._tray_state().can_check
    assert database.update_game(game_id, {"play_status": "Archived"})
    assert not control._tray_state().can_check

    monkeypatch.setattr(schedule, "APP_VERSION", "2.0.0")
    for known, shown in (("v2.1.0", "2.1.0"), ("v2.0.0", ""), ("", "")):
        monkeypatch.setattr(
            api, "get_known_app_release", lambda known=known: {"version": known}
        )
        assert control._tray_state().release == shown


def test_the_release_entry_opens_the_update_card(background, posted_events):
    _api, control, shown = background
    control.open_page("/updates#app-update")
    assert shown == [True]
    assert posted_events == [("wlib-open-page", {"path": "/updates#app-update"})]


def test_a_recent_game_that_cannot_start_opens_the_window(
    background, monkeypatch, posted_events, tmp_path
):
    from core import database

    api, control, shown = background
    missing = str(tmp_path / "gone" / "game.exe")
    assert database.add_game("Alpha", missing) is not None
    game_id = int(str(database.get_all_games()[0]["id"]))
    control._launch(game_id)
    assert shown == [True]
    name, detail = posted_events[-1]
    assert name == "wlib-launch-error"
    assert detail["error"].startswith("Alpha: ")


def test_a_started_game_keeps_the_window_hidden(background, monkeypatch, posted_events):
    api, control, shown = background
    monkeypatch.setattr(api, "launch_saved_game", lambda _id: {"success": True})
    control._launch(1)
    assert shown == [] and posted_events == []


# --- languages ----------------------------------------------------------------


def test_the_menu_in_another_language(test_languages):
    i18n.start("de", "")
    state = TrayState(
        [DOWNLOADS],
        {**RUNNING, "speed": int(12.5 * 1024 * 1024)},
        recent=[RecentGame(1, "Alpha <time>"), RecentGame(2, "Beta", running=True)],
        release="9.9",
    )
    menu = build_menu(state)
    line = "2 Downloads · 12,5 MiB/s · noch 2 Min."
    assert [item.text for item in menu] == [
        line,
        "wLib öffnen",
        "wLib 9.9 ist verfügbar",
        "Alle Downloads anhalten",
        "Zuletzt gespielt",
        # No translation in the file.
        "Quit wLib",
    ]
    assert [game.text for game in menu[4].children] == ["Alpha <time>", "Beta (läuft)"]
    assert tooltip(state) == line


def test_a_changed_language_shows_at_the_next_refresh(icon, test_languages):
    tray, holder, _calls, desktop = icon
    holder["wanted"] = True
    tray.update()
    desktop.settle(tray._icon.isVisible)
    assert visible_texts(tray) == ["Open wLib", "Quit wLib"]
    # The state itself stays the same.
    i18n.start("de", "")
    tray.update()
    desktop.settle(lambda: "wLib öffnen" in visible_texts(tray))
    assert visible_texts(tray) == ["wLib öffnen", "Quit wLib"]

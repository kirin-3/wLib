# SPDX-License-Identifier: GPL-3.0-or-later
"""The setting and the Chromium flag that let wLib's own window glide."""

import json
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

import main
from core import database, smooth_scrolling
from core.api import Api
from core.launcher import Launcher
from core.smooth_scrolling import (
    FLAGS_VARIABLE,
    OWN_FLAG_VARIABLE,
    SMOOTH_SCROLLING_FLAG,
    SMOOTH_SCROLLING_SETTING,
    add_smooth_scrolling_flag,
    remove_own_flag,
)


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path))
    database.init_db()
    for name in (FLAGS_VARIABLE, OWN_FLAG_VARIABLE):
        # setenv first: monkeypatch then restores a name that the test adds.
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)


# --- The setting -------------------------------------------------------------


def test_setting_is_on_until_the_page_turns_it_off():
    api = Api()
    assert api.get_settings()[SMOOTH_SCROLLING_SETTING] is True
    for value in (False, True):
        assert api.save_settings({SMOOTH_SCROLLING_SETTING: value})["success"]
        assert api.get_settings()[SMOOTH_SCROLLING_SETTING] is value
        stored = database.get_setting(SMOOTH_SCROLLING_SETTING)
        assert stored == ("true" if value else "false")


@pytest.mark.parametrize("value", ["false", 0, None, [], {}])
def test_wrong_values_are_refused(value):
    api = Api()
    answer = api.save_settings({SMOOTH_SCROLLING_SETTING: value})
    assert answer["success"] is False
    assert answer["field"] == SMOOTH_SCROLLING_SETTING
    assert not database.get_setting(SMOOTH_SCROLLING_SETTING)


def test_setting_stays_on_this_device():
    from core.library_backup import build_library_backup, build_sync_backup

    database.update_setting(SMOOTH_SCROLLING_SETTING, "false")
    assert SMOOTH_SCROLLING_SETTING not in database.GENERAL_SETTINGS_KEYS
    for backup in (build_library_backup(), build_sync_backup("token", "device")):
        assert SMOOTH_SCROLLING_SETTING not in json.dumps(backup, default=str)


# --- The flag ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("setting", "flags", "expected"),
    [
        (None, None, SMOOTH_SCROLLING_FLAG),
        ("true", "--no-sandbox", f"--no-sandbox {SMOOTH_SCROLLING_FLAG}"),
        ("false", "--no-sandbox", "--no-sandbox"),
        ("false", None, None),
        # The user's own flags win.
        (None, "--disable-smooth-scrolling", "--disable-smooth-scrolling"),
        ("false", SMOOTH_SCROLLING_FLAG, SMOOTH_SCROLLING_FLAG),
        ("true", SMOOTH_SCROLLING_FLAG, SMOOTH_SCROLLING_FLAG),
    ],
)
def test_flag_follows_the_setting_and_the_users_flags(setting, flags, expected):
    if setting is not None:
        database.update_setting(SMOOTH_SCROLLING_SETTING, setting)
    environ = {} if flags is None else {FLAGS_VARIABLE: flags}
    added = add_smooth_scrolling_flag(environ)
    assert environ.get(FLAGS_VARIABLE) == expected
    assert added == (expected != flags) == (OWN_FLAG_VARIABLE in environ)


def test_a_failed_read_counts_as_on(monkeypatch):
    def broken(_key):
        raise OSError("disk")

    monkeypatch.setattr(smooth_scrolling.database, "get_setting", broken)
    environ: dict[str, str] = {}
    assert add_smooth_scrolling_flag(environ) is True


def test_a_restarted_wlib_decides_again():
    """A restart after an update inherits the environment of the old wLib."""
    environ = {FLAGS_VARIABLE: "--no-sandbox"}
    assert add_smooth_scrolling_flag(environ) is True
    assert add_smooth_scrolling_flag(environ) is True
    assert environ[FLAGS_VARIABLE] == f"--no-sandbox {SMOOTH_SCROLLING_FLAG}"
    database.update_setting(SMOOTH_SCROLLING_SETTING, "false")
    assert add_smooth_scrolling_flag(environ) is False
    assert environ == {FLAGS_VARIABLE: "--no-sandbox"}


def test_remove_own_flag_keeps_a_flag_of_the_user():
    environ = {FLAGS_VARIABLE: SMOOTH_SCROLLING_FLAG}
    remove_own_flag(environ)
    assert environ == {FLAGS_VARIABLE: SMOOTH_SCROLLING_FLAG}
    environ = {}
    _ = add_smooth_scrolling_flag(environ)
    remove_own_flag(environ)
    assert environ == {}


@pytest.mark.parametrize("setting", ["true", "false"])
def test_start_webview_sets_the_flag_before_qt_starts(monkeypatch, tmp_path, setting):
    monkeypatch.setattr(main, "APP_DATA_DIR", str(tmp_path))
    for name in (  # These change pywebview for the whole test process.
        "install_page_server_adapter",
        "install_daemon_bridge_threads",
        "install_shown_answers",
    ):
        monkeypatch.setattr(main, name, lambda _module: True)
    database.update_setting(SMOOTH_SCROLLING_SETTING, setting)
    at_start: list[str] = []
    webview = MagicMock()
    webview.start.side_effect = lambda **_kwargs: at_start.append(
        os.environ.get(FLAGS_VARIABLE, "")
    )
    main.start_webview(webview, dev_mode=True, icon_path=None)
    assert [SMOOTH_SCROLLING_FLAG in flags for flags in at_start] == [setting == "true"]


@pytest.mark.parametrize("reduced", [True, False])
def test_the_system_setting_counts_at_each_start(monkeypatch, reduced):
    monkeypatch.setattr(smooth_scrolling, "system_reduces_motion", lambda: reduced)
    environ: dict[str, str] = {}
    assert add_smooth_scrolling_flag(environ) is not reduced
    # The user's own flag wins over the system too.
    environ = {FLAGS_VARIABLE: SMOOTH_SCROLLING_FLAG}
    assert add_smooth_scrolling_flag(environ) is False
    assert environ == {FLAGS_VARIABLE: SMOOTH_SCROLLING_FLAG}


def test_an_unknown_system_setting_does_not_stop_the_start(
    monkeypatch, real_system_reduces_motion
):
    def broken():
        raise OSError("no bus")

    monkeypatch.setattr(smooth_scrolling, "_portal_reduces_motion", broken)
    monkeypatch.setattr(smooth_scrolling, "_windows_animations_off", broken)
    assert real_system_reduces_motion() is False


@pytest.mark.skipif(sys.platform == "win32", reason="the desktop portal is Linux only")
def test_no_session_bus_means_no_wish(monkeypatch, tmp_path):
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", f"unix:path={tmp_path / 'none'}")
    assert smooth_scrolling._portal_reduces_motion() is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows API")
def test_windows_tells_its_animation_setting():
    assert smooth_scrolling._windows_animations_off() in (True, False)


# --- Games -------------------------------------------------------------------


def launched_env(path: str, **options: object) -> dict[str, str]:
    with (
        patch("os.path.exists", return_value=True),
        patch("os.access", return_value=True),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        popen.return_value = MagicMock(pid=123)
        result = Launcher().launch(path, **options)
    assert result["success"] is True, result
    return popen.call_args.kwargs["env"]


@pytest.fixture
def web_game(tmp_path, monkeypatch):
    # The player's temporary profile folder goes away with the test.
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    database.update_setting("html_builtin_player", "true")
    folder = tmp_path / "game"
    folder.mkdir()
    page = folder / "index.html"
    _ = page.write_text("<p>Game</p>")
    return str(page)


def test_the_web_player_gets_no_flag_from_wlib(web_game):
    os.environ[FLAGS_VARIABLE] = "--disable-gpu"
    assert add_smooth_scrolling_flag(os.environ) is True
    env = launched_env(web_game)
    assert env[FLAGS_VARIABLE] == "--disable-gpu"
    assert OWN_FLAG_VARIABLE not in env
    # wLib's own environment is not changed by a launch.
    assert SMOOTH_SCROLLING_FLAG in os.environ[FLAGS_VARIABLE]


def test_the_web_player_keeps_a_flag_of_the_user(web_game):
    os.environ[FLAGS_VARIABLE] = SMOOTH_SCROLLING_FLAG
    assert add_smooth_scrolling_flag(os.environ) is False
    assert launched_env(web_game)[FLAGS_VARIABLE] == SMOOTH_SCROLLING_FLAG


def test_other_games_get_nothing_of_it():
    _ = add_smooth_scrolling_flag(os.environ)
    target = r"C:\Games\game.exe" if os.name == "nt" else "/opt/game/game.sh"
    env = launched_env(target)
    assert FLAGS_VARIABLE not in env and OWN_FLAG_VARIABLE not in env

import json
import os
import signal
import sys
import threading
import time
import pytest

from core import steam_runner
from api_patching import patch_api_name


@pytest.fixture(autouse=True)
def isolated_library(tmp_path, monkeypatch):
    from core import database

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    database.init_db()


def test_records_are_exclusive_and_stale_records_are_removed(tmp_path):
    assert steam_runner.create_record(7, str(tmp_path))
    assert not steam_runner.create_record(7, str(tmp_path))
    path = tmp_path / "runs/7.json"
    os.utime(path, (time.time() - 10, time.time() - 10))
    assert steam_runner.runner_pid(7, str(tmp_path), tmp_path / "proc") is None
    assert not path.exists()
    assert steam_runner.create_record(7, str(tmp_path))
    steam_runner.remove_record(7, str(tmp_path))
    assert not path.exists()


def test_running_record_validation_and_stop(tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    runs.mkdir()
    (runs / "3.json").write_text(json.dumps({"pid": 42}))
    proc = tmp_path / "proc/42"
    proc.mkdir(parents=True)
    (proc / "cmdline").write_bytes(b"python\0main.py\0--launch\x003\0")
    assert steam_runner.running_games(str(tmp_path), tmp_path / "proc") == [3]
    monkeypatch.setattr(steam_runner, "runner_pid", lambda _: 42)
    called = []
    monkeypatch.setattr(os, "kill", lambda pid, sig: called.append((pid, sig)))
    assert steam_runner.stop_runner(3)["success"]
    assert called == [(42, signal.SIGTERM)]


def test_window_merges_external_runs_and_refuses_second_launch(monkeypatch):
    from core.api import Api

    api = Api()
    patch_api_name(monkeypatch, "is_linux", lambda: True)
    monkeypatch.setattr(api.launcher, "get_running_games", lambda: [1])
    monkeypatch.setattr(steam_runner, "running_games", lambda: [2])
    monkeypatch.setattr(steam_runner, "runner_pid", lambda _: 42)
    assert api.get_running_games() == [1, 2]
    assert api.launch_game(2, "/game")["code"] == "already_running"


def test_runner_exit_codes_and_signal(monkeypatch):
    from core import database, game_launch, launcher

    monkeypatch.setattr(database, "init_db", lambda: None)
    monkeypatch.setattr(steam_runner, "_window_request", lambda *_: None)
    monkeypatch.setattr(steam_runner, "report_error", lambda *_: None)
    monkeypatch.setattr(database, "get_game", lambda _: None)
    assert steam_runner.run(8) == 2
    game = {"id": 8, "exe_path": "/game"}
    monkeypatch.setattr(database, "get_game", lambda _: game)
    monkeypatch.setattr(steam_runner, "create_record", lambda _: False)
    assert steam_runner.run(8) == 3
    monkeypatch.setattr(steam_runner, "create_record", lambda _: True)
    monkeypatch.setattr(steam_runner, "remove_record", lambda _: None)
    stops = []

    class FakeLauncher:
        def stop(self, game_id):
            stops.append(game_id)
            return {"success": True}

    monkeypatch.setattr(launcher, "Launcher", FakeLauncher)
    monkeypatch.setenv("WLIB_HOST_SteamAppId", "42")

    def launch(_launcher, _game_id, _request, callback, **kwargs):
        assert os.environ["SteamAppId"] == "42"
        signal.raise_signal(signal.SIGTERM)
        callback({"isFinal": True})
        kwargs["exit_backup_done"].set()
        kwargs["after_commands_done"].set()
        return {"success": True}

    monkeypatch.setattr(game_launch, "launch_tracked", launch)
    assert steam_runner.run(8) == 0
    assert stops == [8]
    monkeypatch.setattr(
        game_launch,
        "launch_tracked",
        lambda *_, **__: {"success": False, "error": "no"},
    )
    assert steam_runner.run(8) == 1


def test_steam_runner_uses_stored_display_mode(monkeypatch, tmp_path):
    from core import database, launcher

    target = tmp_path / "game.sh"
    target.touch()
    game_id = database.add_game("Game", str(target))
    database.update_game(game_id, {"display_server": "x11"})
    monkeypatch.setattr("core.host_platform.is_windows", lambda: False)
    monkeypatch.setattr("core.steam_env.gaming_mode", lambda: False)
    monkeypatch.setattr(steam_runner, "_window_request", lambda *_: None)
    received = []

    class FakeLauncher:
        def launch(self, *args, **kwargs):
            received.append(kwargs["display_mode"])
            kwargs["on_exit_callback"](0, True)
            return {"success": True}

    monkeypatch.setattr(launcher, "Launcher", FakeLauncher)
    assert steam_runner.run(game_id) == 0
    assert received == ["x11"]


@pytest.mark.parametrize(
    ("game_command", "global_command", "command_count"),
    [
        ("", "", 0),
        ("game-after", "", 1),
        ("", "global-after", 1),
        ("game-after", "global-after", 2),
    ],
)
def test_runner_waits_for_each_after_command(
    monkeypatch, game_command, global_command, command_count
):
    import threading
    from unittest.mock import Mock

    from core import database, game_launch, launch_commands, launcher

    game_id = database.add_game("Game", "/game")
    database.update_game(
        game_id, {"post_exit_command": game_command}, allow_launch_commands=True
    )
    database.update_setting("post_exit_command", global_command)
    monkeypatch.setattr(steam_runner, "_window_request", lambda *_: None)
    monkeypatch.setattr(steam_runner, "create_record", lambda _: True)
    monkeypatch.setattr(steam_runner, "remove_record", lambda _: None)
    monkeypatch.setattr(launcher, "Launcher", Mock)

    done = threading.Event()
    after_done = Mock(spec=threading.Event)
    stop_requested = threading.Event()
    backup_done = Mock(spec=threading.Event)
    events = iter([done, after_done, backup_done, stop_requested])
    monkeypatch.setattr(threading, "Event", lambda: next(events))

    def launch(_launcher, _game_id, _request, callback, **kwargs):
        assert kwargs["after_commands_done"] is after_done
        assert kwargs["exit_backup_done"] is backup_done
        callback({"isFinal": True})
        return {"success": True}

    monkeypatch.setattr(game_launch, "launch_tracked", launch)

    assert steam_runner.run(game_id) == 0
    # The automatic save backup has no time limit.
    backup_done.wait.assert_called_once_with(0.5)
    if command_count:
        after_done.wait.assert_called_once_with(
            command_count * (launch_commands.TIMEOUT_SECONDS + 10) + 30
        )
    else:
        after_done.wait.assert_not_called()


def test_error_reporting_window_and_child(monkeypatch, tmp_path):
    import subprocess
    from core import desktop_notify, steam_script

    notifications = []
    monkeypatch.setattr(
        desktop_notify,
        "send_notification",
        lambda title, body: notifications.append((title, body)),
    )
    monkeypatch.setattr(steam_runner, "_window_request", lambda *_: {"success": True})
    steam_runner.report_error(8, "broken")
    assert notifications == [("Game launch failed", "broken")]
    monkeypatch.setattr(steam_runner, "_window_request", lambda *_: None)
    monkeypatch.setattr(
        steam_script, "ensure_launch_script", lambda: tmp_path / "wlib-steam"
    )
    called = []
    monkeypatch.setattr(
        subprocess, "run", lambda *args, **kwargs: called.append((args, kwargs))
    )
    monkeypatch.setenv("LD_PRELOAD", "overlay")
    steam_runner.report_error(8, "missing")
    args, kwargs = called[0]
    assert args[0][1:] == ["--show-launch-error", "8"]
    assert "LD_PRELOAD" not in kwargs["env"]
    assert kwargs["env"]["WLIB_LAUNCH_ERROR"] == "missing"
    from core import host_platform

    monkeypatch.setattr(host_platform, "is_flatpak", lambda: True)
    steam_runner.report_error(8, "missing")
    assert called[1][0][0] == ["wlib", "--show-launch-error", "8"]


@pytest.mark.skipif(
    sys.platform == "win32", reason="Windows uppercases environment names"
)
def test_flatpak_host_command_forwards_steam_environment(monkeypatch):
    from core import host_platform

    monkeypatch.setattr(host_platform, "is_flatpak", lambda: True)
    monkeypatch.setenv("LD_PRELOAD", "overlay.so")
    monkeypatch.setenv("SteamAppId", "42")
    monkeypatch.setenv("SteamGameId", "99")
    command = host_platform.host_command(["game"], env=dict(os.environ))
    assert "--env=LD_PRELOAD=overlay.so" in command
    assert "--env=SteamAppId=42" in command
    assert "--env=SteamGameId=99" in command


@pytest.mark.skipif(sys.platform == "win32", reason="flock is POSIX-only")
def test_launch_lock_is_exclusive_until_released():
    from core.game_run_lock import acquire_launch_lock

    first = acquire_launch_lock(1)
    assert first is not None
    try:
        assert acquire_launch_lock(1) is None
    finally:
        os.close(first)
    second = acquire_launch_lock(1)
    assert second is not None
    os.close(second)


def test_steam_runner_backs_up_saves_before_version_switch_and_reports_failure(
    monkeypatch, tmp_path, capsys
):
    from core import database, desktop_notify, game_saves, launcher

    exe = tmp_path / "game.sh"
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    saves = tmp_path / "shared-saves"
    saves.mkdir()
    (saves / "slot1.save").write_text("from-0.8", encoding="utf-8")

    game_id = database.add_game("SteamSwitch", str(exe), version="0.9")
    assert game_id is not None
    database.update_game(game_id, {"save_path_override": str(saves)})
    database.start_play_session(game_id, "0.8")

    monkeypatch.setattr("core.host_platform.is_windows", lambda: False)
    monkeypatch.setattr(steam_runner, "_window_request", lambda *_: None)

    backup_dir = game_saves.game_backup_dir(str(tmp_path / "save-backups"), game_id)
    seen_before_spawn: list[list[str]] = []

    class FakeLauncher:
        def launch(self, *args, **kwargs):
            seen_before_spawn.append(game_saves.list_backups(backup_dir))
            kwargs["on_exit_callback"](0, True)
            return {"success": True}

    monkeypatch.setattr(launcher, "Launcher", FakeLauncher)
    assert steam_runner.run(game_id) == 0
    assert len(seen_before_spawn) == 1
    assert len(seen_before_spawn[0]) == 1

    # Now switch again (session is now 0.9, game updated to 1.0) and fail the backup.
    database.update_game(game_id, {"version": "1.0"})
    monkeypatch.setattr(
        game_saves,
        "backup_saves",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            game_saves.GameSavesError("Backup failed: No space left on device")
        ),
    )

    notifications: list[tuple[str, str]] = []
    monkeypatch.setattr(
        desktop_notify,
        "send_notification",
        lambda title, body: notifications.append((title, body)),
    )
    # Simulate open window so report_error sends desktop notification (no child spawn).
    monkeypatch.setattr(
        steam_runner,
        "_window_request",
        lambda path, _payload=None: (
            {"games": []} if path == "/api/running" else {"success": True}
        ),
    )

    launched_on_fail = False

    class FailIfLaunched:
        def launch(self, *args, **kwargs):
            nonlocal launched_on_fail
            launched_on_fail = True
            return {"success": True}

    monkeypatch.setattr(launcher, "Launcher", FailIfLaunched)
    _ = capsys.readouterr()
    assert steam_runner.run(game_id) == 1
    assert launched_on_fail is False
    out = capsys.readouterr().out
    assert "[wLib] Launch error:" in out
    assert "No space left on device" in out
    assert len(notifications) == 1
    assert notifications[0][0] == "Game launch failed"
    assert "No space left on device" in notifications[0][1]
    assert "Launch the game from wLib" in notifications[0][1]


def test_steam_runner_counts_update_trial_playtime(monkeypatch, tmp_path):
    from core import database, launcher

    v08_dir = tmp_path / "Game" / "0.8"
    v09_dir = tmp_path / "Game" / "0.9"
    v08_dir.mkdir(parents=True)
    v09_dir.mkdir(parents=True)
    v08_exe = v08_dir / "game.sh"
    v09_exe = v09_dir / "game.sh"
    v08_exe.write_text("#!/bin/sh\n", encoding="utf-8")
    v09_exe.write_text("#!/bin/sh\n", encoding="utf-8")

    game_id = database.add_game("SteamTrial", str(v09_exe), version="0.9")
    assert game_id is not None
    kept = database.add_game_launch_target(
        game_id,
        "v0.8",
        str(v08_exe),
        version="0.8",
        install_root=str(v08_dir),
        version_kind="kept",
        trial_root=str(v09_dir),
        trial_seconds=0,
    )

    monkeypatch.setattr("core.host_platform.is_windows", lambda: False)
    monkeypatch.setattr(steam_runner, "_window_request", lambda *_: None)

    class FakeLauncher:
        def launch(self, *args, **kwargs):
            kwargs["on_exit_callback"](320, True)
            return {"success": True}

    monkeypatch.setattr(launcher, "Launcher", FakeLauncher)
    assert steam_runner.run(game_id) == 0
    refreshed = database.get_game_launch_target(kept["id"])
    assert refreshed is not None
    assert refreshed["trial_seconds"] == 320


def test_steam_runner_records_an_older_default_part(monkeypatch, tmp_path):
    from core import database, launcher

    exes = {}
    for name in ("s1", "s3"):
        exes[name] = tmp_path / name / "game.sh"
        exes[name].parent.mkdir()
        exes[name].write_text("#!/bin/sh\n", encoding="utf-8")
    game_id = database.add_game("SteamParts", str(exes["s3"]), version="S3 v0.19")
    assert game_id is not None
    database.update_game(game_id, {"default_target_label": "Season 3"})
    _ = database.add_game_part(
        game_id, label="Season 1", exe_path=str(exes["s1"]), make_default=True
    )
    monkeypatch.setattr("core.host_platform.is_windows", lambda: False)
    monkeypatch.setattr(steam_runner, "_window_request", lambda *_: None)

    class FakeLauncher:
        def launch(self, exe_path, *_args, **kwargs):
            assert exe_path == str(exes["s1"])
            kwargs["on_exit_callback"](600, True)
            return {"success": True}

    monkeypatch.setattr(launcher, "Launcher", FakeLauncher)
    assert steam_runner.run(game_id) == 0
    assert [s["version"] for s in database.get_play_sessions(game_id)] == ["Season 1"]
    game = database.get_game(game_id) or {}
    assert game["last_played_version"] in ("", None)
    assert game["playtime_seconds"] == 600


@pytest.mark.parametrize("command", ["", "after-command"])
@pytest.mark.parametrize("fails", [False, True])
def test_steam_runner_makes_the_automatic_save_backup(
    monkeypatch, tmp_path, command, fails, in_language
):
    from core import database, desktop_notify, game_saves, launch_commands, launcher
    from core.messages import msg
    from core.save_backup_folder import current_root, game_backup_dir

    exe = tmp_path / "game.sh"
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    saves = tmp_path / "saves"
    saves.mkdir()
    game_id = database.add_game("Steam game", str(exe), version="1.0")
    assert game_id is not None
    database.update_game(
        game_id,
        {"save_path_override": str(saves), "post_exit_command": command},
        allow_launch_commands=True,
    )
    database.update_setting("auto_backup_saves", "true")
    monkeypatch.setattr("core.host_platform.is_windows", lambda: False)
    monkeypatch.setattr(steam_runner, "_window_request", lambda *_: None)
    backup_dir = game_backup_dir(current_root(), game_id)
    order: list[str] = []

    class FakeLauncher:
        def launch(self, *args, **kwargs):
            (saves / "slot1.save").write_text("played", encoding="utf-8")
            kwargs["on_exit_callback"](30, True)
            return {"success": True}

    real = game_saves.backup_saves

    def slow_backup(*args, **kwargs):
        time.sleep(0.3)
        if fails:
            raise game_saves.GameSavesError(
                msg("tools.message.backup_failed", reason="disk full")
            )
        info = real(*args, **kwargs)
        order.append("backup")
        return info

    def run_command(*_args, **_kwargs):
        order.append("command")
        return launch_commands.CommandResult(True)

    notifications: list[tuple[str, str]] = []
    monkeypatch.setattr(launcher, "Launcher", FakeLauncher)
    monkeypatch.setattr(game_saves, "backup_saves", slow_backup)
    monkeypatch.setattr(launch_commands, "run_command", run_command)
    monkeypatch.setattr(
        desktop_notify,
        "send_notification",
        lambda title, body: notifications.append((title, body)),
    )
    # The process ends after run(), so the backup must be complete by then.
    assert steam_runner.run(game_id) == 0
    assert order == ([] if fails else ["backup"]) + (["command"] if command else [])
    assert len(game_saves.list_backups(backup_dir)) == (0 if fails else 1)
    assert notifications == (
        [
            (
                "Automatic save backup failed",
                "Steam game: Backup failed: disk full",
            )
        ]
        if fails
        else []
    )
    if fails:
        assert in_language()(notifications[0][1]) == (
            "⟦Steam game: ⟦Backup failed: disk full⟧⟧"
        )


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
@pytest.mark.parametrize("when", ["game runs", "game ended"])
def test_a_stop_signal_ends_a_hanging_backup_only_after_the_game(
    monkeypatch, capsys, when
):
    """A backup on a dead network drive must not keep the runner for ever."""
    from core import database, game_launch, launcher

    game_id = database.add_game("Game", "/game")
    database.update_game(
        game_id, {"post_exit_command": "after"}, allow_launch_commands=True
    )
    monkeypatch.setattr(steam_runner, "_window_request", lambda *_: None)
    monkeypatch.setattr(steam_runner, "create_record", lambda _: True)
    monkeypatch.setattr(steam_runner, "remove_record", lambda _: None)

    class FakeLauncher:
        def stop(self, _game_id):
            return {"success": True}

    monkeypatch.setattr(launcher, "Launcher", FakeLauncher)
    made: list[str] = []
    give_up = threading.Event()

    def launch(_launcher, _game_id, _request, callback, **kwargs):
        def backup():
            if when == "game ended":
                time.sleep(0.2)
                signal.raise_signal(signal.SIGTERM)
                if give_up.wait(20):
                    return
            time.sleep(0.8)
            made.append("backup")
            kwargs["exit_backup_done"].set()
            kwargs["after_commands_done"].set()

        if when == "game runs":
            signal.raise_signal(signal.SIGTERM)
        callback({"isFinal": True})
        threading.Thread(target=backup, daemon=True).start()
        return {"success": True}

    monkeypatch.setattr(game_launch, "launch_tracked", launch)
    started = time.monotonic()
    assert steam_runner.run(game_id) == 0
    took = time.monotonic() - started
    out = capsys.readouterr().out
    if when == "game runs":
        assert made == ["backup"]
    else:
        assert made == []
        assert took < 5
        assert "automatic save backup" in out and "next launch" in out
    give_up.set()


def _runner_event(monkeypatch, payload):
    """What the open window gets from the runner's request."""
    from tests.test_bughunt_launcher02 import TOKEN, _post

    from core import extension_server, ui_events

    posted = []
    monkeypatch.setattr(steam_runner, "runner_token", lambda: TOKEN)
    monkeypatch.setattr(
        ui_events, "post_event", lambda name, detail=None: posted.append((name, detail))
    )
    monkeypatch.setattr(extension_server, "window_ref", object())
    monkeypatch.setattr(extension_server, "api_ref", None)
    handler = _post("/api/runner-event", payload)
    assert handler.send_response.call_args.args == (200,)
    return dict(posted)["wlib-launch-error"]


def test_an_open_window_shows_the_error_of_a_steam_launch_in_its_language(
    in_language, monkeypatch
):
    from core.messages import msg

    sent = {}
    notified = []
    monkeypatch.setattr(
        steam_runner,
        "_window_request",
        lambda path, payload=None: sent.update(payload) or {"success": True},
    )
    monkeypatch.setattr(
        "core.desktop_notify.send_notification", lambda *args: notified.append(args)
    )
    steam_runner.report_error(
        8, msg("game.message.already_running", title="Alpha"), "launch"
    )
    # English and the record cross the border.
    payload = json.loads(json.dumps(sent))
    assert payload["error"] == "Alpha is already running."

    shown = in_language("tr", {"game.message.already_running": "{{title}} çalışıyor."})
    detail = _runner_event(monkeypatch, payload)
    assert shown(detail) == {"error": "Alpha çalışıyor."}
    # The notification of the runner itself is a message too.
    assert shown(notified[0]) == ("Game launch failed", "Alpha çalışıyor.")

    # An older wLib sends no record.
    del payload["errorMessage"]
    assert shown(_runner_event(monkeypatch, payload)) == {
        "error": "Alpha is already running."
    }


def test_a_new_window_shows_the_error_of_a_steam_launch(in_language, monkeypatch):
    from core.api import Api
    from core.messages import msg

    started = []
    monkeypatch.setattr(steam_runner, "_window_request", lambda *_: None)
    monkeypatch.setattr(
        "subprocess.run", lambda command, **kwargs: started.append((command, kwargs))
    )
    steam_runner.report_error(8, msg("game.message.already_running", title="Alpha"))
    command, kwargs = started[0]
    shown = in_language("tr", {"game.message.already_running": "{{title}} çalışıyor."})
    monkeypatch.setattr(sys, "argv", command)
    for name in ("WLIB_LAUNCH_ERROR", "WLIB_LAUNCH_ERROR_MESSAGE"):
        monkeypatch.setenv(name, kwargs["env"][name])
    api = Api()
    assert shown(api.get_startup_launch_error()) == {"error": "Alpha çalışıyor."}
    assert api.get_startup_launch_error() == {"error": ""}


def test_the_window_answers_a_launch_check_with_a_message(in_language, monkeypatch):
    from tests.test_bughunt_launcher02 import TOKEN, _post

    from core import extension_server
    from core.messages import read_error

    monkeypatch.setattr(steam_runner, "runner_token", lambda: TOKEN)
    monkeypatch.setattr(extension_server, "api_ref", None)
    shown = in_language("tr", {"game.message.wlib_still_starting": "wLib açılıyor."})
    handler = _post("/api/launch-check", {"gameId": 8})
    answer = json.loads(handler.wfile.getvalue())
    assert answer["error"] == "wLib is still starting. Try again in a moment."
    assert shown(read_error(answer)) == "wLib açılıyor."

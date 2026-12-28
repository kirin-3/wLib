# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import os
import subprocess
import sys
import time
from contextlib import suppress
from unittest.mock import MagicMock, patch

import pytest

from core import game_sandbox, i18n, web_player
from core.host_platform import host_open_env
from core.web_launch import resolve_web_player
from core.launcher import (
    Launcher,
    RunningGame,
    _close_windows,
    _web_player_pids,
    self_env,
)


@pytest.mark.parametrize(
    ("target", "mode", "per_game", "setting", "windows", "expected"),
    [
        ("/g/index.html", "auto", "", True, False, "builtin"),
        ("/g/index.htm", "native", "", None, False, "builtin"),
        ("/g/index.html", "auto", "", False, False, "browser"),
        ("/g/index.html", "auto", "builtin", False, False, "builtin"),
        ("/g/index.html", "auto", "browser", True, False, "browser"),
        ("/g/index.html", "auto", "bogus", False, False, "browser"),
        ("/g/GAME.SWF", "auto", "", False, False, "builtin"),
        ("/g/game.swf", "native", "browser", False, False, "builtin"),
        ("/g/index.html", "wine_proton", "", True, False, None),
        ("/g/index.html", "custom", "builtin", True, False, None),
        ("/g/index.html", "rpgmaker_linux", "", True, False, None),
        ("/g/game.swf", "wine_proton", "", True, False, None),
        ("/g/game.exe", "auto", "", True, False, None),
        ("", "auto", "", True, False, None),
        ("/g/index.html", "auto", "", True, True, "builtin"),
        ("/g/index.html", "wine_proton", "", False, True, "browser"),
        ("C:\\g\\game.swf", "auto", "browser", True, True, "builtin"),
    ],
)
def test_resolve_web_player(target, mode, per_game, setting, windows, expected):
    assert (
        resolve_web_player(target, mode, per_game, setting, windows=windows) == expected
    )


@pytest.fixture
def game_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr("core.launcher.is_flatpak", lambda: False)
    monkeypatch.setattr(game_sandbox, "flatpak_shows_player_pids", lambda: True)
    folder = tmp_path / "game"
    folder.mkdir()
    (folder / "index.html").write_text("<html></html>")
    (folder / "game.swf").write_bytes(b"FWS")
    return folder


def _launch(game_dir, name="index.html", **kwargs):
    settings = kwargs.pop("settings", {})
    popen = MagicMock()
    popen.return_value.pid = 4242
    popen.return_value.poll.return_value = None
    with (
        patch("core.launcher.get_setting", side_effect=lambda key: settings.get(key)),
        patch(
            "core.launcher.web_player_devtools_enabled",
            side_effect=lambda: settings.get("web_player_devtools") != "false",
        ),
        patch("core.launcher.game_sandbox.get_sandbox_status") as status,
        patch("subprocess.Popen", popen),
        patch("threading.Thread"),
        patch("core.database.update_setting") as update_setting,
    ):
        status.return_value = {
            "status": "ready",
            "tool": "bwrap",
            "path": "/usr/bin/bwrap",
            "version": "",
            "reason": "",
        }
        launcher = Launcher()
        result = launcher.launch(
            str(game_dir / name),
            game_id=kwargs.pop("game_id", 7),
            game_title="My Game",
            **kwargs,
        )
    return result, popen, update_setting, launcher


@pytest.mark.skipif(
    sys.platform == "win32", reason="simulates a Linux host; POSIX paths only"
)
def test_builtin_player_is_a_tracked_process_with_first_use_note(game_dir):
    result, popen, update_setting, launcher = _launch(game_dir)
    assert result["success"] and result.get("tracks_playtime", True)
    assert result["notice"] == "html_player_first_use"
    update_setting.assert_called_once_with("html_player_notice_shown", "true")
    argv = popen.call_args.args[0]
    assert "--play-web" in argv
    assert argv[argv.index("--root") + 1] == str(game_dir)
    assert argv[argv.index("--entry") + 1] == "index.html"
    assert argv[argv.index("--title") + 1] == "My Game"
    assert argv[argv.index("--profile") + 1] == game_sandbox.web_player_folder(7)
    assert os.path.isdir(game_sandbox.web_player_folder(7))
    assert "--flash" not in argv and "--offline" not in argv
    assert "--sandboxed" not in argv
    assert argv[argv.index("--links") + 1] == "open"
    assert "QTWEBENGINE_DISABLE_SANDBOX" not in popen.call_args.kwargs["env"]
    assert 7 in launcher._running


def test_first_use_note_shows_once_and_not_for_explicit_choice(game_dir):
    result, *_ = _launch(game_dir, settings={"html_player_notice_shown": "true"})
    assert "notice" not in result
    result, *_ = _launch(game_dir, html_player="builtin")
    assert "notice" not in result


def test_swf_target_uses_flash_page_without_note(game_dir):
    result, popen, *_ = _launch(game_dir, name="game.swf")
    argv = popen.call_args.args[0]
    assert result["success"] and "--flash" in argv and "notice" not in result


def test_system_browser_choice_keeps_untracked_xdg_open(game_dir):
    result, popen, _, launcher = _launch(
        game_dir, html_player="browser", sandbox_enabled=True, block_network=True
    )
    assert result["success"] and result["tracks_playtime"] is False
    assert popen.call_args.args[0][0] == "xdg-open"
    assert launcher.get_running_games() == []


def test_setting_off_selects_system_browser(game_dir):
    result, popen, *_ = _launch(game_dir, settings={"html_builtin_player": "false"})
    assert (
        popen.call_args.args[0][0] == "xdg-open" and result["tracks_playtime"] is False
    )


def test_no_internet_and_sandbox_flags(game_dir, monkeypatch):
    monkeypatch.setattr("core.launcher.web_player_runtime_paths", lambda: ())
    result, popen, *_ = _launch(game_dir, sandbox_enabled=True, block_network=True)
    assert result["success"]
    argv = popen.call_args.args[0]
    assert argv[0] == "/usr/bin/bwrap" and "--unshare-net" in argv
    player = argv[argv.index("--play-web") - 2 :]
    assert "--offline" in player and player[player.index("--links") + 1] == "ignore"
    assert "--sandboxed" in player
    player_env = popen.call_args.kwargs["env"]
    assert player_env["QTWEBENGINE_DISABLE_SANDBOX"] == "1"
    assert "QTWEBENGINE_DISABLE_SANDBOX" in player_env["WLIB_OWNED_ENV"].split(",")
    assert "QTWEBENGINE_DISABLE_SANDBOX" not in host_open_env(player_env)
    profile = game_sandbox.web_player_folder(7)
    assert ["--bind", profile, profile] in [
        argv[i : i + 3] for i in range(len(argv) - 2)
    ]


def test_devtools_flag_follows_setting(game_dir):
    _, popen, *_ = _launch(game_dir)
    assert "--devtools" in popen.call_args.args[0]
    _, popen, *_ = _launch(game_dir, settings={"web_player_devtools": "false"})
    argv = popen.call_args.args[0]
    assert "--play-web" in argv and "--devtools" not in argv
    _, popen, *_ = _launch(game_dir, settings={"web_player_devtools": "true"})
    assert "--devtools" in popen.call_args.args[0]


def test_devtools_flag_inside_sandboxed_argv(game_dir, monkeypatch):
    monkeypatch.setattr("core.launcher.web_player_runtime_paths", lambda: ())
    result, popen, *_ = _launch(game_dir, sandbox_enabled=True)
    assert result["success"]
    argv = popen.call_args.args[0]
    assert argv[0] == "/usr/bin/bwrap"
    assert "--devtools" in argv[argv.index("--play-web") :]


@pytest.mark.skipif(
    sys.platform == "win32", reason="simulates a Linux host; POSIX paths only"
)
def test_non_html_targets_are_unaffected(game_dir):
    script = game_dir / "run.sh"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)
    result, popen, *_ = _launch(game_dir, name="run.sh")
    assert result["success"] and "--play-web" not in popen.call_args.args[0]


def test_bwrap_binds_profile_read_write_and_runtime_read_only():
    argv = game_sandbox.build_bwrap_argv(
        ["wlib", "--play-web"],
        game_dir="/games/g",
        home="/home/u",
        sandbox_home="/data/sandbox/1/home",
        cwd="/games/g",
        readonly_paths=("/opt/wlib",),
        writable_paths=("/data/web-player/1",),
    )
    triples = [argv[i : i + 3] for i in range(len(argv) - 2)]
    assert ["--ro-bind", "/opt/wlib", "/opt/wlib"] in triples
    assert ["--bind", "/data/web-player/1", "/data/web-player/1"] in triples


def test_bwrap_refuses_writable_home():
    with pytest.raises(ValueError):
        game_sandbox.build_bwrap_argv(
            ["x"],
            game_dir="/games/g",
            home="/home/u",
            sandbox_home="/s",
            cwd="/",
            writable_paths=("/home/u",),
        )


def test_sandbox_environment_keeps_player_qt_variables():
    env = {
        "QT_QPA_PLATFORM": "xcb",
        "SECRET_TOKEN": "t",
        "QTWEBENGINE_DISABLE_SANDBOX": "1",
    }
    host = {"QT_QPA_PLATFORM": "xcb", "SECRET_TOKEN": "t"}
    assert game_sandbox.sandbox_environment(env, host) == {
        "QTWEBENGINE_DISABLE_SANDBOX": "1"
    }
    kept = game_sandbox.sandbox_environment(env, host, game_sandbox.PLAYER_ENV_NAMES)
    assert kept == {"QT_QPA_PLATFORM": "xcb", "QTWEBENGINE_DISABLE_SANDBOX": "1"}


def test_sandboxie_box_opens_profile_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    calls = []
    monkeypatch.setattr(
        game_sandbox, "_sandboxie_call", lambda exe, args: calls.append(args) or ""
    )
    game_sandbox.configure_sandboxie_box(
        "C:\\Sandboxie\\Start.exe",
        3,
        "C:\\games\\g",
        extra_write_paths=("C:\\data\\web-player\\3",),
    )
    assert ["append", "wLib_3", "OpenFilePath", "C:\\data\\web-player\\3\\"] in calls


def test_sandboxie_launch_passes_sandboxed_flag(game_dir, monkeypatch):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    os.makedirs(game_sandbox.web_player_folder(7))
    monkeypatch.setattr("core.launcher.web_player_runtime_paths", lambda: ())
    with (
        patch("os.path.exists", return_value=True),
        patch(
            "core.launcher.game_sandbox.get_sandbox_status",
            return_value={"status": "ready", "path": r"C:\Sandboxie\Start.exe"},
        ),
        patch(
            "core.launcher.game_sandbox.configure_sandboxie_box", return_value="wLib_7"
        ) as configure,
        patch("core.launcher.game_sandbox.check_writable_mounts"),
        patch("core.launcher.get_setting", return_value=None),
        patch("core.launcher.web_player_devtools_enabled", return_value=False),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = Launcher().launch(
            r"C:\Games\index.html",
            game_id=7,
            sandbox_enabled=True,
            html_player="builtin",
        )
    assert result["success"]
    argv = popen.call_args.args[0]
    assert argv[1] == "/box:wLib_7"
    assert "--sandboxed" in argv[argv.index("--play-web") :]
    assert configure.call_args.kwargs["extra_write_paths"] == (
        game_sandbox.web_player_folder(7),
    )


@pytest.mark.parametrize("game_id", [0, -1, True])
def test_web_player_exports_folder_rejects_invalid_id(game_id):
    with pytest.raises(ValueError):
        game_sandbox.web_player_exports_folder(game_id)


def test_web_player_exports_folder_is_inside_profile(game_dir):
    assert game_sandbox.web_player_exports_folder(7) == str(
        game_dir.parent / "data" / "web-player" / "7" / "exports"
    )


def test_flatpak_player_argv_sandboxed():
    argv = game_sandbox.flatpak_player_argv(
        ["/app/bin/wlib", "--play-web", "--root", "/g"],
        game_dir="/g",
        profile="/p",
        network_blocked=True,
        environment={
            "QTWEBENGINE_DISABLE_SANDBOX": "1",
            "QT_QPA_PLATFORM": "wayland",
            "HOME": "/h",
        },
    )
    assert argv[:3] == ["flatpak-spawn", "--sandbox", "--watch-bus"]
    for flag in (
        "--sandbox-expose-path=/g",
        "--sandbox-expose-path=/p",
        "--sandbox-flag=share-display",
        "--sandbox-flag=share-sound",
        "--sandbox-flag=share-gpu",
        "--no-network",
        "--env=QTWEBENGINE_DISABLE_SANDBOX=1",
    ):
        assert flag in argv
    assert not any(part.startswith("--env=HOME") for part in argv)
    assert argv[argv.index("--") + 1 :] == [
        "/app/bin/wlib",
        "--play-web",
        "--root",
        "/g",
    ]
    assert "--no-network" not in game_sandbox.flatpak_player_argv(
        ["x"], game_dir="/g", profile="/p", network_blocked=False
    )


def test_flatpak_runs_player_in_app_not_on_host(game_dir, monkeypatch):
    monkeypatch.setattr("core.launcher.is_flatpak", lambda: True)
    monkeypatch.setattr("core.host_platform.is_flatpak", lambda: True)
    result, popen, *_ = _launch(game_dir)
    argv = popen.call_args.args[0]
    assert result["success"] and argv[0] != "flatpak-spawn" and "--play-web" in argv


def test_flatpak_sandboxed_uses_sub_sandbox_and_reports_early_exit(
    game_dir, monkeypatch
):
    monkeypatch.setattr("core.launcher.is_flatpak", lambda: True)
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        MagicMock(side_effect=AssertionError("bwrap must not be probed")),
    )
    popen = MagicMock()
    popen.return_value.pid = 99
    popen.return_value.returncode = 1
    popen.return_value.wait.return_value = 1
    with (
        patch("core.launcher.get_setting", return_value=None),
        patch("core.launcher.web_player_devtools_enabled", return_value=True),
        patch("subprocess.Popen", popen),
        patch("threading.Thread"),
    ):
        result = Launcher().launch(
            str(game_dir / "index.html"),
            game_id=5,
            sandbox_enabled=True,
            block_network=True,
        )
    argv = popen.call_args.args[0]
    assert argv[:2] == ["flatpak-spawn", "--sandbox"] and "--no-network" in argv
    assert "--devtools" in argv
    assert "--sandboxed" in argv[argv.index("--play-web") :]
    assert (
        not result["success"] and "exited before its window opened" in result["error"]
    )
    assert 5 not in Launcher()._running


@pytest.mark.skipif(
    sys.platform == "win32", reason="simulates a Linux host; POSIX paths only"
)
@pytest.mark.parametrize("shown", [True, False])
@pytest.mark.parametrize(
    "options", [{"sandbox_enabled": True}, {"block_network": True}]
)
def test_flatpak_stop_can_see_a_player_in_its_own_instance(
    game_dir, monkeypatch, options, shown
):
    monkeypatch.setattr("core.launcher.is_flatpak", lambda: True)
    from core.database import init_db

    init_db()  # the first web-player launch saves a notice flag in settings
    monkeypatch.setattr(game_sandbox, "flatpak_shows_player_pids", lambda: shown)
    popen = MagicMock()
    popen.return_value.pid = 99

    def still_running(timeout=None):
        if timeout is not None:
            raise subprocess.TimeoutExpired("flatpak-spawn", timeout)
        return 0

    popen.return_value.wait.side_effect = still_running
    launcher = Launcher()
    with (
        patch("core.launcher.get_setting", return_value="true"),
        patch("subprocess.Popen", popen),
        patch("threading.Thread"),
    ):
        page = str(game_dir / "index.html")
        assert launcher.launch(page, game_id=5, **options)["success"]
    argv = popen.call_args.args[0]
    # flatpak-spawn refuses to start with the option when the portal lacks it.
    assert ("--expose-pids" in argv[: argv.index("--")]) is shown
    assert launcher._running[5].player_profile == game_sandbox.web_player_folder(5)


@pytest.mark.parametrize(
    ("code", "output", "shown"),
    [
        (0, "(<uint32 1>,)\n", True),
        (0, "(<uint32 3>,)\n", True),
        (0, "(<uint32 0>,)\n", False),
        (0, "", False),
        (1, "", False),
        (None, "", False),
    ],
)
def test_flatpak_portal_is_asked_for_pids(monkeypatch, code, output, shown):
    def run(argv, **_kwargs):
        if code is None:
            raise FileNotFoundError(argv[0])
        return subprocess.CompletedProcess(argv, code, output, "")

    monkeypatch.setattr(game_sandbox.subprocess, "run", run)
    assert game_sandbox.flatpak_shows_player_pids() is shown


def test_flatpak_player_argv_network_only_keeps_app_permissions():
    argv = game_sandbox.flatpak_player_argv(
        ["/app/bin/wlib", "--play-web"],
        game_dir="/g",
        profile="/p",
        network_blocked=True,
        sandbox=False,
    )
    assert argv[:2] == ["flatpak-spawn", "--watch-bus"] and "--no-network" in argv
    assert not any(
        part.startswith(("--sandbox", "--sandbox-expose-path")) for part in argv
    )


def test_flatpak_no_internet_without_sandbox_still_blocks_network(
    game_dir, monkeypatch
):
    monkeypatch.setattr("core.launcher.is_flatpak", lambda: True)
    result, popen, *_ = _launch(game_dir, block_network=True)
    argv = popen.call_args.args[0]
    assert argv[:2] == ["flatpak-spawn", "--watch-bus"] and "--no-network" in argv
    assert "--offline" in argv
    assert "--sandboxed" not in argv


def test_no_internet_without_sandbox_uses_save_dialog(game_dir):
    result, popen, *_ = _launch(game_dir, block_network=True)
    argv = popen.call_args.args[0]
    assert result["success"] and "--offline" in argv and "--sandboxed" not in argv


def test_flatpak_sub_sandbox_keeps_session_bus_for_the_portal(game_dir, monkeypatch):
    from core.database import init_db

    init_db()  # the first web-player launch saves a notice flag in settings
    monkeypatch.setattr("core.launcher.is_flatpak", lambda: True)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1000/bus")
    popen = MagicMock()
    popen.return_value.pid = 99

    def still_running(timeout=None):
        if timeout is not None:
            raise subprocess.TimeoutExpired("flatpak-spawn", timeout)
        return 0

    popen.return_value.wait.side_effect = still_running
    with (
        patch("core.launcher.get_setting", return_value=None),
        patch("subprocess.Popen", popen),
        patch("threading.Thread"),
    ):
        result = Launcher().launch(
            str(game_dir / "index.html"), game_id=5, sandbox_enabled=True
        )
    assert result["success"]
    assert (
        popen.call_args.kwargs["env"]["DBUS_SESSION_BUS_ADDRESS"]
        == "unix:path=/run/user/1000/bus"
    )


def test_flatpak_player_skips_host_performance_tools(game_dir, monkeypatch):
    monkeypatch.setattr("core.launcher.is_flatpak", lambda: True)
    monkeypatch.setattr("core.launcher.host_which", lambda name: f"/usr/bin/{name}")
    result, popen, *_ = _launch(game_dir, gamemode=True, mangohud=True)
    argv = popen.call_args.args[0]
    assert (
        result["success"]
        and "/usr/bin/mangohud" not in argv
        and "/usr/bin/gamemoderun" not in argv
    )


# ── Video check before the built-in player starts ──


@pytest.fixture
def h264_game(game_dir, monkeypatch):
    from test_web_video import mp4, sample_entry

    from core import web_video

    (game_dir / "videos").mkdir()
    (game_dir / "videos" / "intro.mp4").write_bytes(
        mp4(sample_entry(b"avc1"), sample_entry(b"mp4a", 0x40))
    )
    monkeypatch.setattr(
        web_video,
        "ffmpeg_info",
        lambda refresh=False: {"available": False, "reason": "missing"},
    )
    return game_dir


@pytest.mark.skipif(
    sys.platform == "win32", reason="simulates a Linux host; POSIX paths only"
)
def test_h264_videos_stop_the_player(h264_game):
    result, popen, _, launcher = _launch(h264_game, check_web_media=True)
    assert result["success"] is False and result["code"] == "web_media_unsupported"
    assert result["media"] == {
        "count": 1,
        "ffmpeg": {"available": False, "reason": "missing"},
    }
    popen.assert_not_called()
    assert launcher.get_running_games() == []


@pytest.mark.skipif(
    sys.platform == "win32", reason="simulates a Linux host; POSIX paths only"
)
def test_vp9_and_av1_videos_start_the_player(game_dir):
    from test_web_video import mp4, sample_entry

    (game_dir / "a.mp4").write_bytes(mp4(sample_entry(b"vp09"), sample_entry(b"Opus")))
    (game_dir / "b.mp4").write_bytes(mp4(sample_entry(b"av01")))
    result, popen, *_ = _launch(game_dir, check_web_media=True)
    assert result["success"] and "--play-web" in popen.call_args.args[0]


@pytest.mark.skipif(
    sys.platform == "win32", reason="simulates a Linux host; POSIX paths only"
)
def test_browser_and_swf_launches_are_not_checked(h264_game):
    result, popen, *_ = _launch(h264_game, html_player="browser", check_web_media=True)
    assert result["success"] and popen.call_args.args[0][0] == "xdg-open"
    result, popen, *_ = _launch(h264_game, name="game.swf", check_web_media=True)
    assert result["success"] and "--flash" in popen.call_args.args[0]


@pytest.mark.skipif(
    sys.platform == "win32", reason="simulates a Linux host; POSIX paths only"
)
def test_play_anyway_and_launches_without_the_flag_start_the_player(h264_game):
    from core import web_video

    result, popen, *_ = _launch(h264_game)
    assert result["success"] and "--play-web" in popen.call_args.args[0]
    _ = web_video.set_play_anyway(7, str(h264_game))
    result, popen, *_ = _launch(h264_game, check_web_media=True)
    assert result["success"] and "--play-web" in popen.call_args.args[0]


def test_launch_tracked_passes_the_flag_only_when_asked(tmp_path):
    from core.database import init_db
    from core.game_launch import launch_tracked

    init_db()
    target = tmp_path / "index.html"
    target.write_text("<html></html>")
    launcher = MagicMock()
    launcher.launch.return_value = {"success": False, "error": "x"}
    _ = launch_tracked(launcher, None, {"exe_path": str(target)})
    assert "check_web_media" not in launcher.launch.call_args.kwargs
    _ = launch_tracked(
        launcher, None, {"exe_path": str(target), "check_web_media": True}
    )
    assert launcher.launch.call_args.kwargs["check_web_media"] is True


@pytest.mark.skipif(
    sys.platform == "win32", reason="simulates a Linux host; POSIX paths only"
)
@pytest.mark.parametrize("sandboxed", [False, True])
def test_web_player_env_keeps_wlib_software_rendering(game_dir, monkeypatch, sandboxed):
    # The built-in player renders like wLib's own window.
    from core.render_mode import RenderDecision, apply_render_decision

    monkeypatch.setattr("core.launcher.web_player_runtime_paths", lambda: ())
    for name in ("QT_QUICK_BACKEND", "WLIB_OWNED_ENV"):
        monkeypatch.delenv(name, raising=False)
    apply_render_decision(os.environ, RenderDecision("software", "fallback"))
    try:
        result, popen, *_ = _launch(game_dir, sandbox_enabled=sandboxed)
    finally:
        for name in ("QT_QUICK_BACKEND", "WLIB_OWNED_ENV"):
            monkeypatch.delenv(name, raising=False)
    assert result["success"]
    player_env = popen.call_args.kwargs["env"]
    assert player_env["QT_QUICK_BACKEND"] == "software"
    assert "QT_QUICK_BACKEND" in player_env["WLIB_OWNED_ENV"].split(",")
    # A Flatpak sub-sandbox gets it through --env (bwrap inherits the env).
    flatpak = game_sandbox.flatpak_player_argv(
        ["player"],
        game_dir=str(game_dir),
        profile="/p",
        network_blocked=False,
        environment=player_env,
        sandbox=sandboxed,
    )
    assert "--env=QT_QUICK_BACKEND=software" in flatpak
    # Host programs the player opens do not get it.
    assert "QT_QUICK_BACKEND" not in host_open_env(player_env)


def test_only_the_builtin_player_is_marked_as_one(game_dir):
    launcher = Launcher()
    with (
        patch("core.launcher.get_setting", return_value=None),
        patch("core.launcher.web_player_devtools_enabled", return_value=False),
        patch("subprocess.Popen", return_value=MagicMock(pid=4242)),
        patch("threading.Thread"),
    ):
        page, jar = game_dir / "index.html", game_dir / "game.jar"
        jar.write_bytes(b"")
        assert launcher.launch(str(page), game_id=1, html_player="builtin")["success"]
        assert launcher.launch(str(jar), game_id=2)["success"]
    assert launcher._running[1].web_player is True
    assert launcher._running[2].web_player is False


# The wrapper stands for gamescope or the sandbox's shell: when it ends first,
# the player loses its display, or the sandbox kills it.
_WRAPPER = """
import os, signal, subprocess, sys
player = subprocess.Popen(sys.argv[1:])
def stop(*_):
    player.kill()
    sys.exit(3)
signal.signal(signal.SIGTERM, stop)
player.wait()
signal.pause() if {stays} else None
# At once: Python drops its signal handlers first when it exits, and the signal
# after the player's end would then set the exit code.
os._exit(0)
"""
_PLAYER = """
import pathlib, signal, sys, time
def stop(*_):
    time.sleep(0.3)
    pathlib.Path(sys.argv[2]).write_text("saved")
    sys.exit(0)
signal.signal(signal.SIGTERM, signal.SIG_IGN if {hangs} else stop)
pathlib.Path(sys.argv[2] + ".ready").touch()
while True:
    time.sleep(0.05)
"""


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
@pytest.mark.parametrize(
    ("stays", "hangs"), [(False, False), (True, False), (False, True)]
)
def test_stop_lets_the_player_write_before_its_wrapper_ends(
    tmp_path, monkeypatch, stays, hangs
):
    script, storage = tmp_path / "player.py", tmp_path / "storage"
    script.write_text(_PLAYER.format(hangs=hangs))
    command = [sys.executable, str(script), "--play-web"]
    monkeypatch.setattr("core.launcher.web_player_command", lambda: command)
    monkeypatch.setattr("core.launcher.STOP_GRACE_SECONDS", 1.5)
    proc = subprocess.Popen(
        [sys.executable, "-c", _WRAPPER.format(stays=stays), *command, str(storage)],
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 20
        while not (tmp_path / "storage.ready").exists():
            assert time.monotonic() < deadline
            time.sleep(0.02)
        launcher = Launcher()
        launcher._running[1] = RunningGame(proc, None, web_player=True)
        assert launcher.stop(1) == {"success": True}
        # The wrapper ends with the player, on the signal after it, or by force.
        assert proc.wait(timeout=20) == (-9 if hangs else 3 if stays else 0)
        assert storage.exists() is not hangs
        with pytest.raises(ProcessLookupError):
            while time.monotonic() < deadline:
                os.killpg(proc.pid, 0)
                time.sleep(0.02)
    finally:
        with suppress(ProcessLookupError):
            os.killpg(proc.pid, 9)


# Like flatpak-spawn: a signal ends it and not the player, which has a session of
# its own; it ends when the player does.
_SPAWN = """
import os, subprocess, sys
subprocess.Popen(sys.argv[1:], start_new_session=True).wait()
os._exit(0)
"""


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
@pytest.mark.parametrize("hangs", [False, True])
def test_stop_reaches_a_player_in_a_flatpak_instance(tmp_path, monkeypatch, hangs):
    script = tmp_path / "player.py"
    script.write_text(_PLAYER.format(hangs=hangs))
    command = [sys.executable, str(script)]
    monkeypatch.setattr("core.launcher.web_player_command", lambda: command)
    monkeypatch.setattr("core.launcher.STOP_GRACE_SECONDS", 1.5)

    def start(name):
        storage = tmp_path / name
        proc = subprocess.Popen(
            [sys.executable, "-c", _SPAWN, *command]
            + ["--root", str(storage), "--profile", str(storage)],
            start_new_session=True,
        )
        return proc, str(storage)

    # The player script writes to its second argument.
    script.write_text(script.read_text().replace("sys.argv[2]", "sys.argv[4]"))
    (proc, storage), (other, other_storage) = start("one"), start("two")
    try:
        deadline = time.monotonic() + 20
        while not all(os.path.exists(f"{s}.ready") for s in (storage, other_storage)):
            assert time.monotonic() < deadline
            time.sleep(0.02)
        launcher = Launcher()
        launcher._running[1] = RunningGame(
            proc, None, web_player=True, player_profile=storage
        )
        assert launcher.stop(1) == {"success": True}
        # The wrapper gets its own signal a moment after the player has ended, so
        # that signal can end it first. The save below shows the player had time.
        assert proc.wait(timeout=20) in (0, -9 if hangs else -15)
        assert os.path.exists(storage) is not hangs
        while _web_player_pids(proc.pid, storage):
            assert time.monotonic() < deadline
            time.sleep(0.02)
        # The same player with another game stays.
        assert other.poll() is None
        assert len(_web_player_pids(other.pid, other_storage)) == 1
    finally:
        for player in _web_player_pids(0, storage) + _web_player_pids(0, other_storage):
            os.kill(player, 9)
        for wrapper in (proc, other):
            _ = wrapper.wait(timeout=20)


class _WindowsPlayer:
    """A player in a Windows job; it ends after `closes` requests to close."""

    def __init__(self, launcher, monkeypatch, closes, *, box=""):
        self.asked = []
        self.killed = 0
        self.launcher = launcher
        self.closes = closes
        self.entry = RunningGame(
            MagicMock(pid=50), None, job=self, web_player=True, sandbox_box=box
        )
        launcher._running[1] = self.entry
        monkeypatch.setattr("core.launcher.is_windows", lambda: True)
        monkeypatch.setattr("core.launcher.STOP_GRACE_SECONDS", 1.2)
        monkeypatch.setattr("core.launcher._close_windows", self.close)

    def process_ids(self):
        return [50, 51]

    def close(self, pids):
        self.asked.append(list(pids))
        if len(self.asked) == self.closes:
            self.end()
        return self.closes != 0

    def end(self):
        with self.launcher._running_lock:
            _ = self.launcher._running.pop(1, None)

    def stop_game(self):
        self.killed += 1
        self.end()
        return True


@pytest.mark.parametrize(
    ("closes", "killed"),
    # Closes at once, after a dialog closed first, never, and shows no window.
    [(1, 0), (2, 0), (99, 1), (0, 1)],
)
def test_windows_stop_closes_the_player_before_it_kills(monkeypatch, closes, killed):
    launcher = Launcher()
    player = _WindowsPlayer(launcher, monkeypatch, closes)
    assert launcher.stop(1) == {"success": True}
    deadline = time.monotonic() + 10
    while launcher.get_running_games() and time.monotonic() < deadline:
        time.sleep(0.02)
    time.sleep(0.6)
    assert launcher.get_running_games() == []
    assert player.asked[0] == [50, 51]
    assert player.killed == killed


def test_windows_stop_closes_the_player_in_its_sandboxie_box(monkeypatch):
    launcher = Launcher()
    player = _WindowsPlayer(launcher, monkeypatch, 1, box="wLib_1")
    monkeypatch.setattr(game_sandbox, "list_box_pids", lambda _start, _box: [70, 71])
    terminate = MagicMock()
    monkeypatch.setattr(game_sandbox, "terminate_box", terminate)
    assert launcher.stop(1) == {"success": True}
    assert player.asked == [[70, 71]]
    terminate.assert_not_called()


def test_windows_stop_kills_other_games_at_once(monkeypatch):
    launcher = Launcher()
    player = _WindowsPlayer(launcher, monkeypatch, 1)
    player.entry.web_player = False
    assert launcher.stop(1) == {"success": True}
    assert player.asked == []
    assert player.killed == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows windows")
def test_real_windows_window_gets_a_close_request():
    code = (
        "from PyQt6.QtWidgets import QApplication, QWidget\n"
        "app = QApplication([]); window = QWidget(); window.show()\n"
        "app.exec(); print('written', flush=True)"
    )
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    # Not the venv's python.exe: that one starts the interpreter as a child.
    proc = subprocess.Popen(
        [getattr(sys, "_base_executable"), "-c", code],
        stdout=subprocess.PIPE,
        text=True,
        env=self_env(env),
    )
    try:
        deadline = time.monotonic() + 30
        while not _close_windows([proc.pid]) and time.monotonic() < deadline:
            time.sleep(0.2)
        output, _ = proc.communicate(timeout=30)
        assert output.strip() == "written"
    finally:
        proc.kill()


@pytest.mark.skipif(
    sys.platform == "win32", reason="simulates a Linux host; POSIX paths only"
)
def test_the_player_gets_the_language_of_wlib(game_dir, in_language, monkeypatch):
    _, popen, _, _ = _launch(game_dir)
    assert "--language" not in popen.call_args.args[0]
    _ = in_language("tr", {"window.player.save_as": "Farklı kaydet"})
    _, popen, _, _ = _launch(game_dir)
    argv = popen.call_args.args[0]
    assert argv[argv.index("--language") + 1] == "tr"

    # On the other side it has wLib's own file of the language.
    args = web_player.parse_args(argv[argv.index("--play-web") + 1 :])
    assert args.language == "tr"
    i18n.reset_for_tests()
    i18n.start_helper(args.language)
    assert i18n.t("window.player.save_as") == "Farklı kaydet"
    # A language that only a tried file has, and hidden languages: English.
    i18n.start_helper("de")
    assert i18n.t("window.player.save_as") == "Save as"
    monkeypatch.delenv(i18n.SHOW_VARIABLE)
    i18n.start_helper("tr")
    assert i18n.t("window.player.save_as") == "Save as"

# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, mock_open, patch

import pytest

from core.launcher import (
    Launcher,
    RunningGame,
    SANDBOX_LIST_FAILURE_LIMIT,
    ensure_executable,
    _ElevatedProcess,
    _split_windows_command_line,
)


class _ThreadScopedClock:
    """Fake monotonic clock for the creating thread only.

    Tracker threads leaked by earlier tests also call the patched
    `time.monotonic`; they get the real clock so they cannot consume values.
    `owner_calls` counts only the creating thread's calls.
    """

    def __init__(self, values: list[float]) -> None:
        self._owner = threading.get_ident()
        self._real_monotonic = time.monotonic
        self.owner_calls = MagicMock(side_effect=values)

    def __call__(self) -> float:
        if threading.get_ident() != self._owner:
            return self._real_monotonic()
        return self.owner_calls()


@pytest.fixture
def display_launcher(monkeypatch):
    # Exercise Linux display decisions with real fixture paths on either host.
    monkeypatch.setattr("core.launcher._host_path_module", lambda: os.path)
    return Launcher()


@pytest.mark.parametrize(
    ("mode", "runner", "extension"),
    [
        ("native", "", ".sh"),
        ("custom", "", ".exe"),
        ("wine_proton", "/usr/bin/wine", ".exe"),
        ("wine_proton", "/tmp/GE-Proton/proton", ".exe"),
        ("rpgmaker_linux", "", ".exe"),
    ],
)
def test_launch_x11_across_runtimes(
    display_launcher, tmp_path, monkeypatch, mode, runner, extension
):
    target = tmp_path / f"game{extension}"
    target.touch(mode=0o755)
    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    monkeypatch.setenv("WAYLAND_SOCKET", "4")
    monkeypatch.setenv("PROTON_ENABLE_WAYLAND", "1")
    monkeypatch.setenv("PROTON_USE_WAYLAND", "1")
    monkeypatch.setenv("QT_QPA_PLATFORM", "wayland")
    monkeypatch.setenv("APPIMAGE", "/wLib.AppImage")
    monkeypatch.setattr(
        display_launcher,
        "get_rpgmaker_linux_runner_status",
        lambda: {"available": True, "path": "/runner"},
    )
    with (
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
        patch("os.access", return_value=True),
    ):
        result = display_launcher.launch(
            target.as_posix(),
            "SDL_VIDEODRIVER=wayland %command%",
            run_wayland=True,
            launch_mode=mode,
            proton_version=runner,
            custom_prefix=str(tmp_path / "prefix"),
            display_mode="x11",
        )
    assert result == {"success": True}
    env = popen.call_args.kwargs["env"]
    assert env["DISPLAY"] == ":1"
    assert env["SDL_VIDEODRIVER"] == "wayland"
    assert env["SDL_VIDEO_DRIVER"] == "x11"
    assert env["QT_QPA_PLATFORM"] == "xcb"
    assert env["MESA_VK_WSI_PRESENT_MODE"] == "immediate"
    for name in (
        "WAYLAND_DISPLAY",
        "WAYLAND_SOCKET",
        "PROTON_ENABLE_WAYLAND",
        "PROTON_USE_WAYLAND",
        "APPIMAGE",
    ):
        assert name not in env


def test_auto_keeps_previous_environment(display_launcher, tmp_path):
    target = tmp_path / "game.sh"
    target.touch(mode=0o755)
    with (
        patch.dict(
            os.environ,
            {
                "WAYLAND_DISPLAY": "wayland-1",
                "QT_QPA_PLATFORM": "wayland",
                "SDL_VIDEODRIVER": "wayland",
            },
            clear=True,
        ),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
        patch("os.access", return_value=True),
    ):
        assert display_launcher.launch(
            target.as_posix(), run_wayland=True, display_mode="auto"
        )["success"]
    env = popen.call_args.kwargs["env"]
    assert env["WAYLAND_DISPLAY"] == "wayland-1"
    assert env["SDL_VIDEODRIVER"] == ""
    assert env["MESA_VK_WSI_PRESENT_MODE"] == "immediate"
    assert env["vk_xwayland_wait_ready"] == "false"
    assert "QT_QPA_PLATFORM" not in env
    assert "GDK_BACKEND" not in env


def test_x11_fails_before_spawn_without_display(
    display_launcher, tmp_path, monkeypatch
):
    target = tmp_path / "game.sh"
    target.touch()
    monkeypatch.delenv("DISPLAY", raising=False)
    with patch("subprocess.Popen") as popen:
        result = display_launcher.launch(
            target.as_posix(), display_mode="x11", sandbox_enabled=True
        )
    popen.assert_not_called()
    assert result["success"] is False
    assert result["error_code"] == "display_x11_unavailable"
    assert "Xwayland" in result["error"] and "Display server" in result["error"]


@pytest.mark.parametrize("player", ["browser", "builtin"])
def test_display_mode_skips_web_players(
    display_launcher, tmp_path, monkeypatch, player
):
    target = tmp_path / "index.html"
    target.touch()
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    monkeypatch.setattr("core.launcher.web_player_devtools_enabled", lambda: False)
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        result = display_launcher.launch(
            target.as_posix(), html_player=player, display_mode="x11", game_id=3
        )
    assert result["success"] is True
    assert popen.call_args.kwargs["env"]["WAYLAND_DISPLAY"] == "wayland-1"


@pytest.mark.parametrize("runner", ["wine", "/tmp/GE-Proton/proton"])
def test_wayland_launch_selects_wine_or_proton_driver(
    display_launcher, tmp_path, monkeypatch, runner
):
    (tmp_path / "wayland-0").touch()
    target = tmp_path / "game.exe"
    target.touch()
    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    wine = tmp_path / "bin" / "wine"
    wine.parent.mkdir()
    wine.touch()
    driver = tmp_path / "lib/wine/x86_64-unix/winewayland.so"
    driver.parent.mkdir(parents=True)
    driver.touch()
    monkeypatch.setattr(
        "core.launcher.host_which", lambda name: str(wine) if name == "wine" else None
    )
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        result = display_launcher.launch(
            target.as_posix(),
            launch_mode="wine_proton",
            proton_version=runner,
            display_mode="wayland",
            custom_prefix=str(tmp_path / "prefix"),
        )
    assert result["success"] is True
    env = popen.call_args.kwargs["env"]
    assert env["QT_QPA_PLATFORM"] == "wayland;xcb"
    if runner == "wine":
        assert "DISPLAY" not in env
    else:
        assert env["PROTON_ENABLE_WAYLAND"] == "1"
        assert env["DISPLAY"] == ":1"


def test_display_mode_skip_is_in_debug_log(display_launcher, tmp_path, monkeypatch):
    target = tmp_path / "game.sh"
    target.touch(mode=0o755)
    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: "true" if key == "enable_logging" else None,
    )
    with (
        patch("subprocess.Popen"),
        patch("threading.Thread"),
        patch("os.access", return_value=True),
    ):
        assert display_launcher.launch(
            target.as_posix(), display_mode_skip="Steam Gaming Mode"
        )["success"]
    assert (
        "Display mode skipped: Steam Gaming Mode"
        in target.with_name("game_wlib.log").read_text()
    )


@pytest.mark.parametrize("use_ozone_flag", [False, True])
def test_native_nwjs_wayland_argument(
    display_launcher, tmp_path, monkeypatch, use_ozone_flag
):
    target = tmp_path / "nw"
    target.touch(mode=0o755)
    (tmp_path / "libnw.so").touch()
    (tmp_path / "wayland-0").touch()
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    args = "--ozone-platform=x11" if use_ozone_flag else "--profile game"
    with (
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
        patch("os.access", return_value=True),
    ):
        assert display_launcher.launch(target.as_posix(), args, display_mode="wayland")[
            "success"
        ]
    command = popen.call_args.args[0]
    assert command[1] == "--use-gl=desktop"
    assert command[2:] == (
        ["--ozone-platform=x11"]
        if use_ozone_flag
        else ["--ozone-platform-hint=auto", "--profile", "game"]
    )


@pytest.fixture(autouse=True)
def _linux_launcher_by_default(monkeypatch, tmp_path):
    # Mocked processes must never escape a test through atexit callbacks.
    monkeypatch.setattr("core.launcher.atexit.register", lambda _callback: None)
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    # Tests that don't patch settings must not read the user's real database.
    monkeypatch.setattr("core.launcher.get_setting", lambda _key: None)
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(
        "core.umu.host_which", lambda name: "/usr/bin/wine" if name == "wine" else None
    )
    monkeypatch.setattr("core.umu.locate_umu", lambda: ("/usr/bin/umu-run", "system"))
    monkeypatch.setattr(
        "core.umu.runtime_status",
        lambda _runner: {"ready": True, "path": "/umu/steamrt4", "runtime": "steamrt4"},
    )
    monkeypatch.setattr("core.umu._wrapper_path", lambda: "/umu/umu-run-wlib")


@pytest.mark.parametrize(
    "command, expected, env_value",
    [
        ("onscripter %command%", ["onscripter", "/opt/game/game.exe"], None),
        ("xsystem35", ["xsystem35"], None),
        ("FOO=1 xsystem35", ["xsystem35"], "1"),
        ("FOO=1", None, None),
        ("", None, None),
    ],
)
def test_custom_command(monkeypatch, command, expected, env_value):
    monkeypatch.setenv("WINEPREFIX", "/bad/prefix")
    with (
        patch("os.path.exists", return_value=True),
        patch("core.launcher.get_setting", return_value="false"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = Launcher().launch("/opt/game/game.exe", command, launch_mode="custom")
    if expected is None:
        assert result["success"] is False
        assert "needs a command" in result["error"]
        popen.assert_not_called()
    else:
        assert result["success"] is True
        assert popen.call_args.args[0] == expected
        assert popen.call_args.kwargs["cwd"] == "/opt/game"
        env = popen.call_args.kwargs["env"]
        assert "WINEPREFIX" not in env
        assert env.get("FOO") == env_value


def test_custom_command_keeps_user_wine_variables(monkeypatch):
    # The host's WINEPREFIX is stripped, but one the user typed must survive.
    monkeypatch.setenv("WINEPREFIX", "/bad/prefix")
    with (
        patch("os.path.exists", return_value=True),
        patch("core.launcher.get_setting", return_value="false"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = Launcher().launch(
            "/opt/game/game.exe",
            "WINEPREFIX=/my/pfx STEAM_COMPAT_DATA_PATH=/my/compat proton run %command%",
            launch_mode="custom",
        )
    assert result["success"] is True
    assert popen.call_args.args[0] == ["proton", "run", "/opt/game/game.exe"]
    env = popen.call_args.kwargs["env"]
    assert env["WINEPREFIX"] == "/my/pfx"
    assert env["STEAM_COMPAT_DATA_PATH"] == "/my/compat"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX prefix paths")
def test_wine_mode_uses_wineprefix_from_launch_arguments(monkeypatch):
    monkeypatch.delenv("WINEPREFIX", raising=False)
    with (
        patch("os.path.exists", side_effect=lambda path: path == "/opt/game/game.exe"),
        patch("os.path.isdir", return_value=False),
        patch("os.makedirs"),
        patch("core.launcher.get_setting", return_value="/settings/prefix"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        launcher = Launcher()
        result = launcher.launch(
            "/opt/game/game.exe",
            "WINEPREFIX=/typed/prefix %command%",
            custom_prefix="/game/prefix",
            game_id=3,
            launch_mode="wine_proton",
        )
    assert result["success"] is True, result
    assert popen.call_args.kwargs["env"]["WINEPREFIX"] == "/typed/prefix"
    from core.game_sandbox import normalize_prefix

    assert launcher._running[3].prefix == normalize_prefix("/typed/prefix")


def test_user_dll_overrides_come_after_defaults(monkeypatch):
    # Wine keeps the last entry per DLL, so the user's value must come last to win.
    monkeypatch.delenv("WINEDLLOVERRIDES", raising=False)
    with (
        patch("os.path.exists", side_effect=lambda path: path == "/opt/game/game.exe"),
        patch("os.makedirs"),
        patch("core.launcher.get_setting", return_value=""),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = Launcher().launch(
            "/opt/game/game.exe",
            "WINEDLLOVERRIDES=winhttp=b %command%",
            launch_mode="wine_proton",
        )
    assert result["success"] is True
    assert (
        popen.call_args.kwargs["env"]["WINEDLLOVERRIDES"]
        == "mscoree=n,b;msvcrt=b,n;winhttp=n,b;winhttp=b"
    )


def test_custom_command_is_unsupported_on_windows(monkeypatch):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    with patch("os.path.exists", return_value=True), patch("subprocess.Popen") as popen:
        result = Launcher().launch(
            r"C:\Games\game.exe", "xsystem35", launch_mode="custom"
        )
    assert result["code"] == "unsupported_platform"
    popen.assert_not_called()


@pytest.mark.parametrize(
    "logging, callback", [(False, False), (True, False), (False, True)]
)
def test_running_registry_duplicate_and_exit(monkeypatch, tmp_path, logging, callback):
    target = tmp_path / "game.jar"
    target.touch()
    process = MagicMock(pid=321)
    process.poll.return_value = None
    process.wait.return_value = 0
    on_exit = MagicMock() if callback else None
    with (
        patch("subprocess.Popen", return_value=process) as popen,
        patch("core.launcher.get_setting", return_value="true" if logging else "false"),
        patch("core.launcher._open_debug_log", mock_open()),
        patch("threading.Thread") as thread,
        patch("os.killpg", side_effect=ProcessLookupError, create=True),
    ):
        launcher = Launcher()
        assert launcher.launch(str(target), game_id=1, on_exit_callback=on_exit)[
            "success"
        ]
        assert launcher.get_running_games() == [1]
        assert popen.call_args.kwargs["start_new_session"] is True
        assert launcher.launch(str(target), game_id=1)["code"] == "already_running"
        popen.assert_called_once()
        thread.call_args.kwargs["target"]()
        assert launcher.get_running_games() == []
        if on_exit:
            assert on_exit.call_args.args[1] is True


def test_registry_cleanup_preserves_new_process(monkeypatch):
    with (
        patch("os.path.exists", return_value=True),
        patch("core.launcher.get_setting", return_value="false"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread") as thread,
        patch("os.killpg", side_effect=ProcessLookupError, create=True),
    ):
        popen.return_value.poll.return_value = 0
        launcher = Launcher()
        launcher.launch("/tmp/game.jar", game_id=1)
        replacement = RunningGame(MagicMock(pid=456), None)
        launcher._running[1] = replacement
        thread.call_args.kwargs["target"]()
        assert launcher._running[1] is replacement


@pytest.mark.parametrize(
    "runner, layout, expected_server, prefix",
    [
        ("", None, "/usr/bin/wineserver", "/prefix"),
        ("wine", None, "/usr/bin/wineserver", "/prefix"),
        ("/lutris/bin/wine", None, "/lutris/bin/wineserver", "/prefix"),
        ("/opt/wine/bin/wine", None, "/usr/bin/wineserver", "/prefix"),
        ("/ge/proton", "files", "/ge/files/bin/wineserver", "/prefix/pfx"),
        ("/ge/proton", "dist", "/ge/dist/bin/wineserver", "/prefix/pfx"),
    ],
)
def test_stop_wine_prefix_and_process_group(
    monkeypatch, runner, layout, expected_server, prefix
):
    import signal

    monkeypatch.setattr(signal, "SIGKILL", 9, raising=False)
    killpg = MagicMock()
    monkeypatch.setattr("os.killpg", killpg, raising=False)
    with (
        patch("os.path.exists", return_value=True),
        patch("os.path.isdir", return_value=False),
        patch("os.path.isfile", side_effect=lambda path: path == expected_server),
        patch("os.makedirs"),
        patch("core.launcher.host_which", return_value="/usr/bin/wineserver"),
        patch(
            "core.launcher.get_setting",
            side_effect=lambda key: {
                "wine_prefix_path": "/prefix",
                "proton_path": runner,
            }.get(key, "false"),
        ),
        patch("subprocess.Popen", return_value=MagicMock(pid=123)),
        patch("subprocess.run") as run,
        patch("threading.Thread") as thread,
        patch("core.launcher.time.sleep"),
    ):
        launcher = Launcher()
        assert launcher.launch("/tmp/game.exe", game_id=7)["success"]
        assert launcher.stop(7)["success"]
        assert run.call_args.args[0] == [expected_server, "-k"]
        assert run.call_args.kwargs["env"]["WINEPREFIX"] == prefix
        killpg.assert_called_with(123, signal.SIGTERM)
        thread.call_args.kwargs["target"]()
        killpg.assert_called_with(123, signal.SIGKILL)


def test_stop_skips_wineserver_kill_while_prefix_is_shared(monkeypatch):
    import signal

    launcher = Launcher()
    kill_info = ("/usr/bin/wineserver", {"WINEPREFIX": "/prefix"})
    launcher._running[1] = RunningGame(MagicMock(pid=123), kill_info)
    launcher._running[2] = RunningGame(MagicMock(pid=456), kill_info)
    killpg = MagicMock()
    monkeypatch.setattr("os.killpg", killpg, raising=False)
    with patch("subprocess.run") as run, patch("threading.Thread"):
        assert launcher.stop(1)["success"]
        run.assert_not_called()
        killpg.assert_called_with(123, signal.SIGTERM)
        del launcher._running[1]
        assert launcher.stop(2)["success"]
        assert run.call_args.args[0] == ["/usr/bin/wineserver", "-k"]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc")
def test_stop_spares_shared_wineserver_and_ignores_it_for_liveness(tmp_path):
    import shutil
    import subprocess as sp

    from core.launcher import _wine_group_pids

    sleep = shutil.which("sleep")
    assert sleep
    for name in ("wineserver", "Game.exe"):
        (tmp_path / name).symlink_to(sleep)
    # One process group: the game plus the prefix's wineserver it started.
    group = sp.Popen(
        ["sh", "-c", f'"{tmp_path}/wineserver" 30 & exec "{tmp_path}/Game.exe" 30'],
        start_new_session=True,
    )
    try:
        for _ in range(100):
            members = _wine_group_pids(group.pid)
            if members and members[1] and members[0]:
                break
            time.sleep(0.02)
        assert members is not None
        game_pids, background = members
        assert game_pids == [group.pid] and len(background) == 1

        launcher = Launcher()
        kill_info = ("/usr/bin/wineserver", {"WINEPREFIX": "/prefix"})
        launcher._running[1] = RunningGame(group, kill_info, host_native=False)
        launcher._running[2] = RunningGame(
            MagicMock(pid=1), kill_info, host_native=False
        )
        with patch("subprocess.run") as run, patch("threading.Thread"):
            assert launcher.stop(1)["success"]
        run.assert_not_called()
        _ = group.wait(timeout=5)
        time.sleep(0.05)
        # The game is gone; the shared wineserver keeps running.
        assert _wine_group_pids(group.pid) == ([], background)
    finally:
        try:
            os.killpg(group.pid, 9)
        except ProcessLookupError:
            pass


def test_wine_paths_expand_home_like_installers(monkeypatch):
    monkeypatch.setenv("HOME", "/home/u")
    with (
        patch("os.path.exists", side_effect=lambda path: path == "/opt/game/game.exe"),
        patch("os.path.isdir", return_value=False),
        patch("core.launcher.get_setting", return_value=""),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = Launcher().launch(
            "/opt/game/game.exe",
            custom_prefix="~/pfx",
            proton_version="~/wine/bin/wine",
            launch_mode="wine_proton",
        )
    assert result["success"] is True
    assert popen.call_args.args[0][0] == "/home/u/wine/bin/wine"
    assert popen.call_args.kwargs["env"]["WINEPREFIX"] == "/home/u/pfx"


@pytest.mark.parametrize(
    "exe_path, header",
    [
        ("/opt/game/game.sh", b"#!/bin/sh"),
        ("/opt/game/Game.x86_64", b"\x7fELF"),
    ],
)
def test_non_executable_native_files_ask_for_chmod_instead_of_wine(exe_path, header):
    with (
        patch("os.path.exists", return_value=True),
        patch("os.access", return_value=False),
        patch("builtins.open", mock_open(read_data=header)),
        patch("core.launcher.get_setting", return_value="false"),
        patch("subprocess.Popen") as popen,
    ):
        result = Launcher().launch(exe_path)
    assert result["success"] is False
    assert "chmod +x" in result["error"]
    popen.assert_not_called()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX exec bits")
def test_ensure_executable_fixes_renpy_script_and_bundled_binary(tmp_path):
    script = tmp_path / "Game.sh"
    script.write_text("#!/bin/sh\n")
    platform_dir = tmp_path / "lib" / "py3-linux-x86_64"
    platform_dir.mkdir(parents=True)
    binary = platform_dir / "Game"
    binary.write_bytes(b"\x7fELF")
    data = platform_dir / "notes.txt"
    data.write_text("x")
    for f in (script, binary, data):
        f.chmod(0o644)

    assert ensure_executable(str(script)) is True
    assert binary.stat().st_mode & 0o111 == 0o111
    assert data.stat().st_mode & 0o111 == 0


def test_logging_falls_back_to_temp_dir_for_read_only_game_folder():
    import posixpath
    import tempfile

    opened = []

    def fake_open(path, *_args, **_kwargs):
        if path.startswith("/opt/game/"):
            raise PermissionError(path)
        opened.append(path)
        return MagicMock()

    with (
        patch("os.path.exists", return_value=True),
        patch(
            "core.launcher.get_setting",
            side_effect=lambda key: "true" if key == "enable_logging" else "false",
        ),
        patch("core.launcher._open_debug_log", side_effect=fake_open),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = Launcher().launch("/opt/game/game.jar")
    assert result["success"] is True
    assert opened == [posixpath.join(tempfile.gettempdir(), "game_wlib.log")]
    popen.assert_called_once()


def test_stop_native_missing_and_windows_error(monkeypatch):
    launcher = Launcher()
    assert launcher.stop(1)["code"] == "not_running"
    launcher._running[1] = RunningGame(MagicMock(pid=123), None)
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    with patch("subprocess.run") as run:
        run.return_value.returncode = 1
        result = launcher.stop(1)
        assert result["success"] is False
        assert "administrator rights" in result["error"]
        run.assert_called_once()
        assert run.call_args.args[0] == ["taskkill", "/T", "/F", "/PID", "123"]
        assert launcher.get_running_games() == [1]
        run.return_value.returncode = 0
        assert launcher.stop(1)["success"]


def test_html_game_is_untracked():
    with patch("os.path.exists", return_value=True), patch("subprocess.Popen"):
        launcher = Launcher()
        assert launcher.launch("/tmp/game.html", game_id=1, html_player="browser")[
            "success"
        ]
        assert launcher.get_running_games() == []


def test_stop_native_process_group_without_wineserver(monkeypatch):
    import signal

    launcher = Launcher()
    launcher._running[1] = RunningGame(MagicMock(pid=123), None)
    killpg = MagicMock()
    monkeypatch.setattr("os.killpg", killpg, raising=False)
    with patch("subprocess.run") as run, patch("threading.Thread"):
        assert launcher.stop(1)["success"]
    killpg.assert_called_once_with(123, signal.SIGTERM)
    run.assert_not_called()


def test_concurrent_duplicate_launch_starts_only_one_process():
    import threading

    original_thread = threading.Thread
    results = []
    launcher = Launcher()
    with (
        patch("os.path.exists", return_value=True),
        patch("core.launcher.get_setting", return_value="false"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        workers = [
            original_thread(
                target=lambda: results.append(
                    launcher.launch("/tmp/game.jar", game_id=1)
                )
            )
            for _ in range(2)
        ]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=2)
            assert not worker.is_alive()
        popen.assert_called_once()
    assert sum(bool(result["success"]) for result in results) == 1
    assert any(result.get("code") == "already_running" for result in results)


def test_slow_start_does_not_hold_registry_lock():
    import threading

    original_thread = threading.Thread
    started, release = threading.Event(), threading.Event()

    def slow_popen(*_args, **_kwargs):  # stands in for a pending UAC prompt
        started.set()
        _ = release.wait(timeout=2)
        return MagicMock(pid=5)

    launcher = Launcher()
    with (
        patch("os.path.exists", return_value=True),
        patch("core.launcher.get_setting", return_value="false"),
        patch("subprocess.Popen", side_effect=slow_popen),
        patch("threading.Thread"),
    ):
        worker = original_thread(
            target=launcher.launch, args=("/tmp/game.jar",), kwargs={"game_id": 1}
        )
        worker.start()
        assert started.wait(timeout=2)
        assert launcher.get_running_games() == [1]
        assert launcher.stop(1)["code"] == "starting"
        release.set()
        worker.join(timeout=2)
    proc = launcher._running[1].proc
    assert proc is not None and proc.pid == 5


def test_failed_start_releases_reservation():
    with (
        patch("os.path.exists", return_value=True),
        patch("core.launcher.get_setting", return_value="false"),
        patch("subprocess.Popen", side_effect=OSError("boom")),
    ):
        launcher = Launcher()
        assert launcher.launch("/tmp/game.jar", game_id=1)["success"] is False
        assert launcher.get_running_games() == []


@patch("os.path.exists")
@patch("os.access")
@patch("subprocess.Popen")
@patch("core.launcher.get_setting")
def test_launch_native_script(mock_get_setting, mock_popen, mock_access, mock_exists):
    """Test launching a native .sh script directly."""
    mock_exists.return_value = True
    mock_access.return_value = True
    mock_get_setting.return_value = "false"

    mock_popen.return_value = MagicMock()

    launcher = Launcher()
    result = launcher.launch("/opt/game/run.sh", command_line_args="--test mode")

    assert result["success"] is True
    mock_popen.assert_called_once()
    args, kwargs = mock_popen.call_args
    assert args[0] == ["/opt/game/run.sh", "--test", "mode"]
    assert kwargs["cwd"] == "/opt/game"


@patch("os.path.exists")
@patch("subprocess.Popen")
@patch("core.launcher.get_setting")
def test_launch_java_archive(mock_get_setting, mock_popen, mock_exists):
    """Test launching a .jar file."""
    mock_exists.return_value = True
    mock_get_setting.return_value = "false"

    mock_popen.return_value = MagicMock()

    launcher = Launcher()
    result = launcher.launch("/home/user/game.jar", command_line_args="-Xmx1G")

    assert result["success"] is True
    mock_popen.assert_called_once()
    args, kwargs = mock_popen.call_args
    assert args[0] == ["java", "-jar", "/home/user/game.jar", "-Xmx1G"]
    assert kwargs["cwd"] == "/home/user"


@pytest.mark.skipif(
    sys.platform == "win32", reason="umu and Wine launches run only on Linux hosts"
)
@patch("os.path.exists")
@patch("subprocess.Popen")
@patch("core.launcher.get_setting")
def test_launch_proton_prefix_isolation(mock_get_setting, mock_popen, mock_exists):
    """Test that proton creates isolated prefix logic correctly."""

    # Custom side effect for exists/isdir
    def exists_side_effect(path):
        if "/home/user/.wine/drive_c" in path:
            return True
        if "/home/user/.wine/pfx" in path:
            return False
        if path.endswith(("package.json", "Game.ini")):
            return False
        return True

    mock_exists.side_effect = exists_side_effect

    # Mock settings
    def get_setting_side_effect(key):
        if key == "proton_path":
            return "/usr/bin/proton"
        if key == "wine_prefix_path":
            return "/home/user/.wine"
        return "false"

    mock_get_setting.side_effect = get_setting_side_effect

    # Prevent os.makedirs from doing anything
    with (
        patch("os.makedirs"),
        patch("os.path.isdir", side_effect=exists_side_effect),
    ):
        launcher = Launcher()
        result = launcher.launch("/tmp/game.exe")

        assert result["success"] is True
        mock_popen.assert_called_once()
        args, kwargs = mock_popen.call_args
        env = kwargs["env"]

        # It should append "proton_compat" to avoid colliding with the standard wine prefix
        assert "proton_compat" in env["WINEPREFIX"]
        assert "STEAM_COMPAT_CLIENT_INSTALL_PATH" not in env
        assert kwargs["cwd"] == "/tmp"


@pytest.mark.parametrize("proton_version", ["", "/usr/bin/proton"])
def test_launch_logging_limits_wine_debug_output(monkeypatch, proton_version):
    monkeypatch.setenv("WINEDEBUG", "+all")
    with (
        patch("os.path.exists", return_value=True),
        patch("os.path.isdir", return_value=False),
        patch("os.makedirs"),
        patch(
            "core.launcher.get_setting",
            side_effect=lambda key: "true" if key == "enable_logging" else "",
        ),
        patch("core.launcher._open_debug_log"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = Launcher().launch(
            "/tmp/game.exe",
            custom_prefix="/tmp/prefix",
            proton_version=proton_version,
            launch_mode="wine_proton",
        )

    assert result["success"] is True
    assert popen.call_args.kwargs["env"]["WINEDEBUG"] == "-all,err+all,warn+all"


@patch("os.path.exists")
@patch("os.access")
@patch("subprocess.Popen")
@patch("core.launcher.get_setting")
def test_launch_command_substitution(
    mock_get_setting, mock_popen, mock_access, mock_exists
):
    """Test Steam-style %command% substitution."""
    mock_exists.return_value = True
    mock_access.return_value = True
    mock_get_setting.return_value = "false"

    mock_popen.return_value = MagicMock()

    launcher = Launcher()
    # Test with %command% in args
    result = launcher.launch(
        "/opt/game/run.sh",
        command_line_args="gamemoderun gamescope -W 1920 -H 1080 -- %command% -developer",
    )

    assert result["success"] is True
    args, kwargs = mock_popen.call_args
    assert args[0] == [
        "gamemoderun",
        "gamescope",
        "-W",
        "1920",
        "-H",
        "1080",
        "--",
        "/opt/game/run.sh",
        "-developer",
    ]

    # Test without %command% (fallback behavior)
    launcher.launch("/opt/game/run.sh", command_line_args="-developer")

    args, kwargs = mock_popen.call_args
    assert args[0] == ["/opt/game/run.sh", "-developer"]


@patch("os.path.exists", return_value=True)
@patch("subprocess.Popen")
@patch("core.launcher.get_setting", return_value="false")
def test_windows_auto_launches_executable_directly(
    mock_get_setting, mock_popen, mock_exists, monkeypatch
):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    mock_popen.return_value = MagicMock()

    result = Launcher().launch(
        r"C:\Games\Visual Novel\game.exe",
        command_line_args='--profile "日本 語"',
    )

    assert result["success"] is True
    command = mock_popen.call_args.args[0]
    kwargs = mock_popen.call_args.kwargs
    assert command == [
        r"C:\Games\Visual Novel\game.exe",
        "--profile",
        "日本 語",
    ]
    assert kwargs["cwd"] == r"C:\Games\Visual Novel"
    assert "WINEPREFIX" not in kwargs["env"]


@patch("os.path.exists", return_value=True)
@patch("subprocess.Popen")
@patch("core.launcher.get_setting", return_value="false")
def test_windows_batch_uses_explicit_command_processor(
    mock_get_setting, mock_popen, mock_exists, monkeypatch
):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    monkeypatch.setenv("COMSPEC", r"C:\Windows\System32\cmd.exe")
    mock_popen.return_value = MagicMock()

    result = Launcher().launch(r"C:\Games\start.cmd", command_line_args="--safe")

    assert result["success"] is True
    assert mock_popen.call_args.args[0] == (
        r'C:\Windows\System32\cmd.exe /d /s /c "call "C:\Games\start.cmd" --safe"'
    )


@pytest.mark.parametrize(
    "arguments",
    [
        ["--profile", "Player One"],
        ["--name", 'a "quoted" value'],
        ["--directory", "C:\\path with spaces\\"],
        ["--empty", ""],
        ["--unicode", "日本 語"],
    ],
)
def test_windows_command_line_parser_round_trips_standard_quoting(arguments):
    encoded = subprocess.list2cmdline(arguments)

    assert _split_windows_command_line(encoded) == arguments


@pytest.mark.skipif(sys.platform != "win32", reason="requires cmd.exe")
def test_windows_batch_path_with_spaces_launches_successfully(monkeypatch, tmp_path):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    monkeypatch.setattr("core.launcher.get_setting", lambda _key: "false")
    game_directory = tmp_path / "Visual Novel"
    game_directory.mkdir()
    marker = game_directory / "launched.txt"
    batch_file = game_directory / "start game.cmd"
    batch_file.write_text(
        f'@echo launched>"{marker}"\n',
        encoding="utf-8",
    )

    result = Launcher().launch(str(batch_file))

    deadline = time.monotonic() + 5
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert result["success"] is True
    assert marker.read_text(encoding="utf-8").strip() == "launched"


@patch("os.path.exists", return_value=True)
@patch("subprocess.Popen")
@patch("core.launcher.get_setting", return_value="false")
def test_windows_command_substitution_preserves_wrapper_order(
    mock_get_setting, mock_popen, mock_exists, monkeypatch
):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    mock_popen.return_value = MagicMock()

    result = Launcher().launch(
        r"C:\Games\game.exe", command_line_args="wrapper %command% --debug"
    )

    assert result["success"] is True
    assert mock_popen.call_args.args[0] == [
        "wrapper",
        r"C:\Games\game.exe",
        "--debug",
    ]


@patch("os.path.exists", return_value=True)
@patch("subprocess.Popen")
@patch("core.launcher.get_setting", return_value="false")
def test_windows_rejects_imported_linux_launch_mode(
    mock_get_setting, mock_popen, mock_exists, monkeypatch
):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)

    result = Launcher().launch(r"C:\Games\game.exe", launch_mode="wine_proton")

    assert result["success"] is False
    assert result["code"] == "unsupported_platform"
    assert "only available on Linux" in str(result["error"])
    mock_popen.assert_not_called()


@patch("os.path.exists", return_value=True)
@patch("core.launcher.open_windows_system_target", return_value=(True, ""))
@patch("core.launcher.get_setting", return_value="false")
def test_windows_html_uses_system_association(
    mock_get_setting, mock_open, mock_exists, monkeypatch
):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)

    result = Launcher().launch(r"C:\Games\index.html")

    assert result["success"] is True
    mock_open.assert_called_once_with(r"C:\Games\index.html")


@patch("os.path.exists", return_value=True)
@patch("subprocess.Popen")
@patch("core.launcher.get_setting", return_value="false")
def test_windows_jar_uses_java_with_appended_arguments(
    mock_get_setting, mock_popen, mock_exists, monkeypatch
):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    mock_popen.return_value = MagicMock()

    result = Launcher().launch(
        r"C:\Games\日本語\game.jar",
        command_line_args='--profile "Player One"',
    )

    assert result["success"] is True
    assert mock_popen.call_args.args[0] == [
        "java",
        "-jar",
        r"C:\Games\日本語\game.jar",
        "--profile",
        "Player One",
    ]
    assert mock_popen.call_args.kwargs["cwd"] == r"C:\Games\日本語"


@patch("os.path.exists", return_value=True)
@patch("subprocess.Popen")
@patch("core.launcher.get_setting", return_value="false")
@pytest.mark.parametrize(
    "elevated, logging", [(False, False), (True, False), (True, True)]
)
def test_windows_launch_reports_periodic_and_final_playtime(
    mock_get_setting, mock_popen, mock_exists, monkeypatch, elevated, logging
):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    mock_get_setting.return_value = "true" if logging else "false"
    process = MagicMock()
    process.poll.side_effect = [None, 0]
    process.wait.side_effect = [subprocess.TimeoutExpired("game", 60)]
    mock_popen.return_value = process
    if elevated:
        error = OSError("Elevation required")
        error.winerror = 740
        mock_popen.side_effect = error
    callbacks: list[tuple[int, bool]] = []

    def run_thread_immediately(*, target, daemon):
        assert daemon is True
        target()
        return MagicMock()

    monkeypatch.setattr("threading.Thread", run_thread_immediately)
    clock = _ThreadScopedClock([100.0, 161.0, 165.0])
    monkeypatch.setattr("time.monotonic", clock)
    monkeypatch.setattr(
        "time.time", MagicMock(side_effect=AssertionError("Wall clock used"))
    )

    def elevated_process(*_args):
        clock.owner_calls.assert_not_called()  # Start timing after the elevation prompt returns.
        return process

    with (
        patch(
            "core.launcher._ElevatedProcess", side_effect=elevated_process
        ) as elevate,
        patch("core.launcher._open_debug_log") as open_log,
    ):
        result = Launcher().launch(
            r"C:\Games\game.exe",
            on_exit_callback=lambda delta, final=True: callbacks.append((delta, final)),
        )

    assert result["success"] is True
    assert callbacks == [(61, False), (4, True)]
    if elevated:
        elevate.assert_called_once_with([r"C:\Games\game.exe"], r"C:\Games")
    else:
        elevate.assert_not_called()
    if logging:
        open_log.return_value.close.assert_called_once()
        assert "cannot be captured" in open_log.return_value.write.call_args.args[0]


@pytest.mark.parametrize("windows, winerror", [(True, 5), (True, 2), (False, 740)])
def test_launch_does_not_elevate_other_errors(monkeypatch, windows, winerror):
    monkeypatch.setattr("core.launcher.is_windows", lambda: windows)
    error = OSError("Launch failed")
    error.winerror = winerror
    with (
        patch("os.path.exists", return_value=True),
        patch("os.access", return_value=True),
        patch("core.launcher.get_setting", return_value="false"),
        patch("subprocess.Popen", side_effect=error),
        patch("core.launcher._ElevatedProcess") as elevate,
    ):
        result = Launcher().launch(r"C:\Games\game.exe" if windows else "/game.sh")

    assert result == {"success": False, "error": "Launch failed"}
    elevate.assert_not_called()


def test_windows_elevation_cancellation_does_not_track_playtime(monkeypatch):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    elevation_required = OSError("Elevation required")
    elevation_required.winerror = 740
    cancelled = OSError("The operation was canceled by the user")
    cancelled.winerror = 1223
    callback = MagicMock()
    with (
        patch("os.path.exists", return_value=True),
        patch("core.launcher.get_setting", return_value="false"),
        patch("subprocess.Popen", side_effect=elevation_required),
        patch("core.launcher._ElevatedProcess", side_effect=cancelled),
        patch("threading.Thread") as thread,
    ):
        result = Launcher().launch(r"C:\Games\game.exe", on_exit_callback=callback)

    assert result == {"success": False, "error": str(cancelled)}
    callback.assert_not_called()
    thread.assert_not_called()


@pytest.mark.parametrize(
    "shell_result, handle", [(True, 0x12345678), (False, 0), (True, 0)]
)
def test_elevated_process_preserves_arguments_and_owns_handle(
    monkeypatch, shell_result, handle
):
    import ctypes

    command = [r"C:\Games\日本 語\game.exe", "", "Player One", 'a "quote"', "C:\\dir\\"]
    directory = r"C:\Games\日本 語"
    winapi = MagicMock()
    winapi.WaitForSingleObject.side_effect = [0x102, 0x102, 0]
    winapi.GetExitCodeProcess.return_value = 17
    monkeypatch.setitem(sys.modules, "_winapi", winapi)

    def shell_execute(pointer):
        info = pointer._obj
        assert info.cbSize == ctypes.sizeof(info)
        assert info.fMask == 0x40 | 0x100 | 0x400
        assert info.lpVerb == "runas"
        assert info.lpFile == command[0]
        assert _split_windows_command_line(info.lpParameters) == command[1:]
        assert info.lpDirectory == directory
        assert info.nShow == 1
        info.hProcess = handle
        return shell_result

    shell32 = MagicMock()
    shell32.GetProcessId.return_value = 1234
    shell32.ShellExecuteExW.side_effect = shell_execute
    with (
        patch("ctypes.WinDLL", return_value=shell32, create=True) as load_dll,
        patch("ctypes.WinError", return_value=OSError("UAC canceled"), create=True),
    ):
        if not shell_result or not handle:
            with pytest.raises(
                OSError, match="UAC canceled" if not shell_result else "handle"
            ):
                _ElevatedProcess(command, directory)
            winapi.CloseHandle.assert_not_called()
            return
        process = _ElevatedProcess(command, directory)

    assert load_dll.call_count == 2
    assert process.pid == 1234
    assert process.poll() is None
    with pytest.raises(subprocess.TimeoutExpired):
        process.wait(timeout=60)
    assert process.wait() == 17
    assert process.poll() == 17
    assert [call.args for call in winapi.WaitForSingleObject.call_args_list] == [
        (handle, 0),
        (handle, 60000),
        (handle, 0xFFFFFFFF),
    ]
    winapi.CloseHandle.assert_not_called()
    del process
    winapi.CloseHandle.assert_called_once_with(handle)


@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows process handles")
def test_elevated_process_native_handle_without_uac(tmp_path):
    import _winapi
    import ctypes

    native_execute = ctypes.WinDLL("shell32", use_last_error=True).ShellExecuteExW

    def execute_without_uac(pointer):
        info = pointer._obj
        assert info.lpVerb == "runas"
        info.lpVerb = "open"  # Exercise the real API without prompting for elevation.
        info.nShow = 0
        native_execute.argtypes = [ctypes.POINTER(type(info))]
        native_execute.restype = ctypes.c_int
        return native_execute(pointer)

    shell32 = MagicMock()
    shell32.ShellExecuteExW.side_effect = execute_without_uac
    with patch("ctypes.WinDLL", return_value=shell32):
        process = _ElevatedProcess(
            [sys.executable, "-c", "raise SystemExit(23)"], str(tmp_path)
        )

    assert process.wait(timeout=5) == 23
    assert process.poll() == 23
    handle = process._handle
    del process
    with pytest.raises(OSError):
        _winapi.GetExitCodeProcess(handle)


@patch("os.path.exists")
@patch("os.access")
@patch("subprocess.Popen")
@patch("core.launcher.get_setting")
@patch.dict(
    "os.environ",
    {
        "APPIMAGE": "/tmp/wLib.AppImage",
        "LD_LIBRARY_PATH": "/tmp/.mount_wLib/usr/lib",
        "LD_LIBRARY_PATH_ORIG": "/usr/lib:/opt/lib",
        "WINEPREFIX": "/tmp/from-env",
        "WINEDLLOVERRIDES": "winhttp=n,b",
        "STEAM_COMPAT_DATA_PATH": "/tmp/steam-compat",
        "STEAM_COMPAT_CLIENT_INSTALL_PATH": "/tmp/steam-client",
        "STEAM_COMPAT_INSTALL_PATH": "/tmp/install",
        "UMU_ID": "from-env",
    },
    clear=True,
)
def test_launch_native_mode_uses_host_binary_without_wine_settings(
    mock_get_setting, mock_popen, mock_access, mock_exists
):
    """Linux Native should run directly and ignore stale Wine/Proton settings."""
    mock_exists.return_value = True
    mock_access.return_value = True

    def get_setting_side_effect(key):
        assert key == "enable_logging"
        return "false"

    mock_get_setting.side_effect = get_setting_side_effect
    mock_popen.return_value = MagicMock()

    launcher = Launcher()
    result = launcher.launch(
        "/opt/game/Game.x86_64",
        command_line_args="gamemoderun %command% --fullscreen",
        auto_inject_ce=True,
        custom_prefix="/tmp/custom-prefix",
        proton_version="/tmp/proton",
        launch_mode="native",
    )

    assert result["success"] is True
    mock_popen.assert_called_once()
    args, kwargs = mock_popen.call_args
    assert args[0] == ["gamemoderun", "/opt/game/Game.x86_64", "--fullscreen"]
    assert kwargs["cwd"] == "/opt/game"
    env = kwargs["env"]
    assert "APPIMAGE" not in env
    assert env["LD_LIBRARY_PATH"] == "/usr/lib:/opt/lib"
    assert "LD_LIBRARY_PATH_ORIG" not in env
    assert "WINEPREFIX" not in env
    assert "WINEDLLOVERRIDES" not in env
    assert "STEAM_COMPAT_DATA_PATH" not in env
    assert "STEAM_COMPAT_CLIENT_INSTALL_PATH" not in env
    assert "STEAM_COMPAT_INSTALL_PATH" not in env
    assert "UMU_ID" not in env


@patch("os.path.exists")
@patch("os.access")
@patch("subprocess.Popen")
@patch("core.launcher.get_setting")
@patch.dict(
    "os.environ",
    {
        "APPDIR": "/tmp/.mount_wLib",
        "ARGV0": "/tmp/wLib.AppImage",
        "LD_LIBRARY_PATH": "/tmp/.mount_wLib/usr/lib",
        "LD_LIBRARY_PATH_ORIG": "/usr/lib",
        "WINEPREFIX": "/tmp/from-env",
        "STEAM_COMPAT_DATA_PATH": "/tmp/steam-compat",
    },
    clear=True,
)
def test_launch_auto_detect_native_script_uses_clean_host_environment(
    mock_get_setting, mock_popen, mock_access, mock_exists
):
    mock_exists.return_value = True
    mock_access.return_value = True
    mock_get_setting.return_value = "false"
    mock_popen.return_value = MagicMock()

    result = Launcher().launch("/opt/game/run.sh")

    assert result["success"] is True
    args, kwargs = mock_popen.call_args
    assert args[0] == ["/opt/game/run.sh"]
    env = kwargs["env"]
    assert "APPDIR" not in env
    assert "ARGV0" not in env
    assert env["LD_LIBRARY_PATH"] == "/usr/lib"
    assert "LD_LIBRARY_PATH_ORIG" not in env
    assert "WINEPREFIX" not in env
    assert "STEAM_COMPAT_DATA_PATH" not in env


@patch("os.path.exists")
@patch("os.access")
@patch("subprocess.Popen")
@patch("core.launcher.get_setting")
@patch("core.launcher.sys.executable", "/opt/wlib/wlib-bin")
@patch.dict(
    "os.environ",
    {
        "LD_LIBRARY_PATH": "/opt/wlib/_internal:/vendor/lib",
        "WINEPREFIX": "/tmp/from-env",
        "PATH": "/usr/bin:/bin",
    },
    clear=True,
)
def test_launch_native_mode_strips_pyinstaller_runtime_library_path(
    mock_get_setting, mock_popen, mock_access, mock_exists
):
    mock_exists.return_value = True
    mock_access.return_value = True
    mock_get_setting.return_value = "false"
    mock_popen.return_value = MagicMock()

    result = Launcher().launch("/opt/game/Game.x86_64", launch_mode="native")

    assert result["success"] is True
    args, kwargs = mock_popen.call_args
    assert args[0] == ["/opt/game/Game.x86_64"]
    env = kwargs["env"]
    assert env["LD_LIBRARY_PATH"] == "/vendor/lib"
    assert "WINEPREFIX" not in env


@patch("os.path.exists")
@patch("os.access")
@patch("subprocess.Popen")
@patch("core.launcher.get_setting")
def test_launch_command_substitution_applies_leading_environment_assignments(
    mock_get_setting, mock_popen, mock_access, mock_exists
):
    mock_exists.return_value = True
    mock_access.return_value = True
    mock_get_setting.return_value = "false"
    mock_popen.return_value = MagicMock()

    result = Launcher().launch(
        "/opt/game/run.sh",
        command_line_args="MESA_GLTHREAD=true gamemoderun %command% --fullscreen",
    )

    assert result["success"] is True
    args, kwargs = mock_popen.call_args
    assert args[0] == ["gamemoderun", "/opt/game/run.sh", "--fullscreen"]
    assert kwargs["env"]["MESA_GLTHREAD"] == "true"


@patch("os.path.exists")
@patch("os.access")
@patch("subprocess.Popen")
@patch("core.launcher.get_setting")
def test_launch_native_mode_rejects_windows_executable_without_fallback(
    mock_get_setting, mock_popen, mock_access, mock_exists
):
    """Linux Native should fail clearly for Windows targets instead of falling back."""
    mock_exists.return_value = True
    mock_access.return_value = True
    mock_get_setting.return_value = "false"

    launcher = Launcher()
    result = launcher.launch("/opt/game/game.exe", launch_mode="native")

    assert result["success"] is False
    assert "cannot run Windows" in str(result.get("error", ""))
    mock_popen.assert_not_called()
    assert mock_get_setting.call_count == 1


@patch("os.path.exists")
@patch("os.path.isdir")
@patch("os.access")
@patch("subprocess.Popen")
@patch("core.launcher.get_setting")
def test_launch_wine_proton_mode_forces_compat_runtime(
    mock_get_setting, mock_popen, mock_access, mock_isdir, mock_exists
):
    """Wine/Proton mode should bypass native detection and use compatibility runtime."""

    def exists_side_effect(path):
        return path == "/opt/game/run.sh"

    def get_setting_side_effect(key):
        return {
            "enable_logging": "false",
            "proton_path": "",
            "wine_prefix_path": "/tmp/wlib-prefix",
        }.get(key)

    mock_exists.side_effect = exists_side_effect
    mock_isdir.return_value = False
    mock_access.return_value = True
    mock_get_setting.side_effect = get_setting_side_effect
    mock_popen.return_value = MagicMock()

    launcher = Launcher()
    result = launcher.launch("/opt/game/run.sh", launch_mode="wine_proton")

    assert result["success"] is True
    mock_popen.assert_called_once()
    args, kwargs = mock_popen.call_args
    assert args[0] == ["wine", "/opt/game/run.sh"]
    assert kwargs["cwd"] == "/opt/game"
    assert kwargs["env"]["WINEPREFIX"] == "/tmp/wlib-prefix"


@patch("os.path.exists")
@patch("os.path.isdir")
@patch("os.access")
@patch("subprocess.Popen")
@patch("core.launcher.get_setting")
@patch.dict(
    "os.environ",
    {
        "APPIMAGE": "/tmp/wLib.AppImage",
        "LD_LIBRARY_PATH": "/tmp/.mount_wLib/usr/lib",
        "LD_LIBRARY_PATH_ORIG": "/usr/lib",
    },
    clear=True,
)
def test_launch_wine_proton_mode_uses_host_environment(
    mock_get_setting, mock_popen, mock_access, mock_isdir, mock_exists
):
    mock_exists.side_effect = lambda path: path == "/opt/game/game.exe"
    mock_isdir.return_value = False
    mock_access.return_value = False

    def get_setting_side_effect(key):
        return {
            "enable_logging": "false",
            "proton_path": "/opt/GE-Proton/proton",
            "wine_prefix_path": "/tmp/wlib-prefix",
        }.get(key)

    mock_get_setting.side_effect = get_setting_side_effect
    mock_popen.return_value = MagicMock()

    with patch("os.makedirs"):
        result = Launcher().launch("/opt/game/game.exe", launch_mode="wine_proton")

    assert result["success"] is True
    args, kwargs = mock_popen.call_args
    assert args[0] == ["python3", "/umu/umu-run-wlib", "/opt/game/game.exe"]
    env = kwargs["env"]
    assert "APPIMAGE" not in env
    assert env["LD_LIBRARY_PATH"] == "/usr/lib"
    assert "LD_LIBRARY_PATH_ORIG" not in env
    assert env["WINEPREFIX"] == "/tmp/wlib-prefix"
    assert env["STEAM_COMPAT_INSTALL_PATH"] == "/opt/game"
    assert env["GAMEID"] == "umu-default"


@patch("os.path.exists")
@patch("os.path.isdir")
@patch("os.access")
@patch("subprocess.Popen")
@patch("core.launcher.get_setting")
@patch("core.launcher.sys.executable", "/opt/wlib/wlib-bin")
@patch.dict(
    "os.environ",
    {
        "LD_LIBRARY_PATH": "/opt/wlib/_internal",
        "PATH": "/usr/bin:/bin",
    },
    clear=True,
)
def test_launch_wine_proton_mode_strips_pyinstaller_runtime_library_path(
    mock_get_setting, mock_popen, mock_access, mock_isdir, mock_exists
):
    mock_exists.side_effect = lambda path: path == "/opt/game/game.exe"
    mock_isdir.return_value = False
    mock_access.return_value = False

    def get_setting_side_effect(key):
        return {
            "enable_logging": "false",
            "proton_path": "",
            "wine_prefix_path": "/tmp/wlib-prefix",
        }.get(key)

    mock_get_setting.side_effect = get_setting_side_effect
    mock_popen.return_value = MagicMock()

    result = Launcher().launch("/opt/game/game.exe", launch_mode="wine_proton")

    assert result["success"] is True
    args, kwargs = mock_popen.call_args
    assert args[0] == ["wine", "/opt/game/game.exe"]
    env = kwargs["env"]
    assert "LD_LIBRARY_PATH" not in env
    assert env["WINEPREFIX"] == "/tmp/wlib-prefix"


@patch("os.path.exists")
@patch("os.access")
@patch("subprocess.Popen")
@patch("core.launcher.get_setting")
def test_launch_native_mode_rejects_non_executable_target(
    mock_get_setting, mock_popen, mock_access, mock_exists
):
    mock_exists.return_value = True
    mock_access.return_value = False
    mock_get_setting.return_value = "false"

    launcher = Launcher()
    result = launcher.launch("/opt/game/Game.x86_64", launch_mode="native")

    assert result["success"] is False
    assert "host-native file" in str(result.get("error", ""))
    mock_popen.assert_not_called()


@patch("core.launcher.host_which")
@patch("os.path.isfile")
@patch("os.access")
@patch("core.launcher.get_setting")
def test_rpgmaker_linux_runner_status_detects_path_install(
    mock_get_setting, mock_access, mock_isfile, mock_which
):
    mock_get_setting.return_value = ""
    mock_which.return_value = "/usr/local/bin/rpgmaker-linux"
    mock_isfile.side_effect = lambda path: path == "/usr/local/bin/rpgmaker-linux"
    mock_access.return_value = True

    status = Launcher().get_rpgmaker_linux_runner_status()

    assert status["available"] is True
    assert status["path"] == "/usr/local/bin/rpgmaker-linux"
    assert status["source"] == "path"


@patch("core.launcher.host_which")
@patch("os.path.isfile")
@patch("os.access")
def test_rpgmaker_linux_runner_status_falls_back_past_stale_configured_path(
    mock_access, mock_isfile, mock_which
):
    mock_which.return_value = "/usr/local/bin/rpgmaker-linux"
    mock_isfile.side_effect = lambda path: path == "/usr/local/bin/rpgmaker-linux"
    mock_access.return_value = True

    status = Launcher().get_rpgmaker_linux_runner_status("/missing/stale-runner")

    assert status["available"] is True
    assert status["path"] == "/usr/local/bin/rpgmaker-linux"
    assert status["source"] == "path"
    assert status["configured_path"] == "/missing/stale-runner"
    assert "/missing/stale-runner" in status["error"]


@patch("core.launcher.host_which")
@patch("os.path.isfile")
@patch("os.access")
def test_rpgmaker_linux_runner_status_reports_stale_configured_path_without_fallback(
    mock_access, mock_isfile, mock_which, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    mock_which.return_value = None
    mock_isfile.return_value = False
    mock_access.return_value = True

    status = Launcher().get_rpgmaker_linux_runner_status("/missing/stale-runner")

    assert status["available"] is False
    assert status["source"] == "configured"
    assert status["configured_path"] == "/missing/stale-runner"
    assert status["error"] == (
        "RPG Maker Linux runner was not found at /missing/stale-runner"
    )


@patch("os.path.exists")
@patch("os.path.isfile")
@patch("os.access")
@patch("subprocess.Popen")
@patch("core.launcher.get_setting")
@patch.dict(
    "os.environ",
    {
        "APPIMAGE": "/tmp/wLib.AppImage",
        "LD_LIBRARY_PATH": "/tmp/.mount_wLib/usr/lib",
        "WINEPREFIX": "/tmp/from-env",
        "WINEDLLOVERRIDES": "winhttp=n,b",
        "STEAM_COMPAT_DATA_PATH": "/tmp/steam-compat",
        "STEAM_COMPAT_CLIENT_INSTALL_PATH": "/tmp/steam-client",
    },
    clear=True,
)
def test_launch_rpgmaker_linux_runner_uses_game_directory_and_clean_env(
    mock_get_setting, mock_popen, mock_access, mock_isfile, mock_exists
):
    mock_exists.side_effect = lambda path: path == "/games/foo/Game.exe"
    mock_isfile.side_effect = lambda path: path == "/opt/rpgmaker-linux"
    mock_access.return_value = True

    def get_setting_side_effect(key):
        return {
            "enable_logging": "false",
            "rpgmaker_linux_runner_path": "/opt/rpgmaker-linux",
        }.get(key, "")

    mock_get_setting.side_effect = get_setting_side_effect
    mock_popen.return_value = MagicMock()

    result = Launcher().launch(
        "/games/foo/Game.exe",
        run_japanese_locale=True,
        launch_mode="rpgmaker_linux",
    )

    assert result["success"] is True
    mock_popen.assert_called_once()
    args, kwargs = mock_popen.call_args
    assert args[0] == [
        "/opt/rpgmaker-linux",
        "--gamepath",
        "/games/foo",
    ]
    assert kwargs["cwd"] == "/games/foo"
    env = kwargs["env"]
    assert env["LC_ALL"] == "ja_JP.UTF-8"
    assert "WINEPREFIX" not in env
    assert "WINEDLLOVERRIDES" not in env
    assert "STEAM_COMPAT_DATA_PATH" not in env
    assert "STEAM_COMPAT_CLIENT_INSTALL_PATH" not in env
    assert "APPIMAGE" not in env
    assert "LD_LIBRARY_PATH" not in env


@patch("os.path.exists")
@patch("os.path.isfile")
@patch("os.access")
@patch("subprocess.Popen")
@patch("core.launcher.get_setting")
@patch("core.launcher.sys.executable", "/opt/wlib/wlib-bin")
@patch.dict(
    "os.environ",
    {
        "LD_LIBRARY_PATH": "/opt/wlib/_internal:/usr/local/lib",
        "WINEPREFIX": "/tmp/from-env",
        "PATH": "/usr/bin:/bin",
    },
    clear=True,
)
def test_launch_rpgmaker_linux_runner_strips_pyinstaller_runtime_library_path(
    mock_get_setting, mock_popen, mock_access, mock_isfile, mock_exists
):
    mock_exists.side_effect = lambda path: path == "/games/foo/Game.exe"
    mock_isfile.side_effect = lambda path: path == "/opt/rpgmaker-linux"
    mock_access.return_value = True

    def get_setting_side_effect(key):
        return {
            "enable_logging": "false",
            "rpgmaker_linux_runner_path": "/opt/rpgmaker-linux",
        }.get(key, "")

    mock_get_setting.side_effect = get_setting_side_effect
    mock_popen.return_value = MagicMock()

    result = Launcher().launch("/games/foo/Game.exe", launch_mode="rpgmaker_linux")

    assert result["success"] is True
    mock_popen.assert_called_once()
    _args, kwargs = mock_popen.call_args
    env = kwargs["env"]
    assert env["LD_LIBRARY_PATH"] == "/usr/local/lib"
    assert "LD_LIBRARY_PATH_ORIG" not in env
    assert "WINEPREFIX" not in env


@patch("os.path.exists")
@patch("os.path.isfile")
@patch("os.access")
@patch("subprocess.Popen")
@patch("core.launcher.get_setting")
def test_launch_rpgmaker_linux_runner_supports_substitution_and_runner_args(
    mock_get_setting, mock_popen, mock_access, mock_isfile, mock_exists
):
    mock_exists.side_effect = lambda path: path == "/games/foo/Game.exe"
    mock_isfile.side_effect = lambda path: path == "/opt/rpgmaker-linux"
    mock_access.return_value = True

    def get_setting_side_effect(key):
        return {
            "enable_logging": "false",
            "rpgmaker_linux_runner_path": "/opt/rpgmaker-linux",
        }.get(key, "")

    mock_get_setting.side_effect = get_setting_side_effect
    mock_popen.return_value = MagicMock()

    result = Launcher().launch(
        "/games/foo/Game.exe",
        command_line_args="gamemoderun %command% --mounttype cicpoffs --nwjsversion 0.40.0",
        launch_mode="rpgmaker_linux",
    )

    assert result["success"] is True
    args, kwargs = mock_popen.call_args
    assert args[0] == [
        "gamemoderun",
        "/opt/rpgmaker-linux",
        "--gamepath",
        "/games/foo",
        "--mounttype",
        "cicpoffs",
        "--nwjsversion",
        "0.40.0",
    ]


@patch("os.path.exists")
@patch("os.path.isfile")
@patch("subprocess.Popen")
@patch("core.launcher.host_which")
@patch("core.launcher.get_setting")
def test_launch_rpgmaker_linux_runner_fails_when_missing(
    mock_get_setting, mock_which, mock_popen, mock_isfile, mock_exists
):
    mock_exists.side_effect = lambda path: path == "/games/foo/Game.exe"
    mock_isfile.return_value = False
    mock_which.return_value = None

    def get_setting_side_effect(key):
        return {"enable_logging": "false", "rpgmaker_linux_runner_path": ""}.get(
            key, ""
        )

    mock_get_setting.side_effect = get_setting_side_effect

    with patch.object(Launcher, "_read_upstream_custom_runner_path", return_value=""):
        result = Launcher().launch("/games/foo/Game.exe", launch_mode="rpgmaker_linux")

    assert result["success"] is False
    assert "not installed or configured" in str(result.get("error", ""))
    mock_popen.assert_not_called()


def test_launch_rejects_empty_executable_path():
    launcher = Launcher()
    result = launcher.launch("   ")

    assert result["success"] is False
    assert "non-empty string" in str(result.get("error", ""))


@patch("os.path.exists")
def test_launch_rejects_invalid_command_line(mock_exists):
    mock_exists.return_value = True

    launcher = Launcher()
    result = launcher.launch("/opt/game/run.sh", command_line_args='"unterminated')

    assert result["success"] is False
    assert "Invalid command line arguments" in str(result.get("error", ""))


@patch("os.path.exists")
@patch("subprocess.Popen")
@patch("os.path.abspath")
def test_launch_html_game(mock_abspath, mock_popen, mock_exists):
    """Test launching an HTML game opens with xdg-open."""
    mock_exists.return_value = True
    mock_abspath.return_value = "/home/user/games/index.html"
    mock_popen.return_value = MagicMock()

    with patch("core.launcher.get_setting", return_value="false"):
        launcher = Launcher()
        result = launcher.launch("/home/user/games/index.html")

    assert result["success"] is True
    mock_popen.assert_called_once()
    args, kwargs = mock_popen.call_args
    assert args[0] == ["xdg-open", "file:///home/user/games/index.html"]
    assert kwargs["cwd"] == "/home/user/games"


def test_launch_html_escapes_url_characters():
    with patch("os.path.exists", return_value=True), patch("subprocess.Popen") as popen:
        result = Launcher().launch(
            "/games/Chapter#1/100% ? café.html", html_player="browser"
        )
    assert result["success"] is True
    assert popen.call_args.args[0] == [
        "xdg-open",
        "file:///games/Chapter%231/100%25%20%3F%20caf%C3%A9.html",
    ]


@patch("os.path.exists")
@patch("subprocess.Popen")
@patch("os.path.abspath")
def test_launch_html_game_htm_extension(mock_abspath, mock_popen, mock_exists):
    """Test launching an HTML game with .htm extension."""
    mock_exists.return_value = True
    mock_abspath.return_value = "/home/user/games/game.htm"
    mock_popen.return_value = MagicMock()

    with patch("core.launcher.get_setting", return_value="false"):
        launcher = Launcher()
        result = launcher.launch("/home/user/games/game.htm")

    assert result["success"] is True
    mock_popen.assert_called_once()
    args, kwargs = mock_popen.call_args
    assert args[0] == ["xdg-open", "file:///home/user/games/game.htm"]
    assert kwargs["cwd"] == "/home/user/games"


@patch("os.path.exists")
@patch("subprocess.Popen")
@patch("os.path.abspath")
def test_launch_html_game_case_insensitive(mock_abspath, mock_popen, mock_exists):
    """Test launching an HTML game with uppercase extension."""
    mock_exists.return_value = True
    mock_abspath.return_value = "/home/user/games/INDEX.HTML"
    mock_popen.return_value = MagicMock()

    with patch("core.launcher.get_setting", return_value="false"):
        launcher = Launcher()
        result = launcher.launch("/home/user/games/INDEX.HTML")

    assert result["success"] is True
    mock_popen.assert_called_once()
    args, kwargs = mock_popen.call_args
    assert args[0] == ["xdg-open", "file:///home/user/games/INDEX.HTML"]
    assert kwargs["cwd"] == "/home/user/games"


def test_launch_html_file_not_found():
    """Test launching a non-existent HTML game returns error."""
    launcher = Launcher()
    result = launcher.launch("/nonexistent/game.html")

    assert result["success"] is False
    assert "not found" in str(result.get("error", "")).lower()


@patch("os.path.exists")
@patch("subprocess.Popen")
def test_launch_html_no_playtime_tracking(mock_popen, mock_exists):
    """Test HTML games don't trigger playtime tracking callback."""
    mock_exists.return_value = True
    mock_popen.return_value = MagicMock()

    launcher = Launcher()
    callback_called = False

    def test_callback(delta: int, is_final: bool = True) -> None:
        nonlocal callback_called
        callback_called = True

    with patch("core.launcher.get_setting", return_value="false"):
        result = launcher.launch(
            "/home/user/games/index.html", on_exit_callback=test_callback
        )

    assert result["success"] is True
    # Callback should not be triggered for HTML games
    # (The browser process is not tracked)
    assert callback_called is False


@patch("os.path.exists")
@patch("subprocess.Popen")
@patch("os.path.abspath")
@patch.dict(
    "os.environ",
    {
        "APPIMAGE": "/tmp/wLib.AppImage",
        "APPDIR": "/tmp/.mount_wLib",
        "LD_LIBRARY_PATH": "/tmp/.mount_wLib/usr/lib",
        "PATH": "/usr/bin:/bin",
    },
)
def test_launch_html_from_appimage(mock_abspath, mock_popen, mock_exists):
    """Test HTML games remove AppImage environment variables."""
    mock_exists.return_value = True
    mock_abspath.return_value = "/home/user/games/index.html"
    mock_popen.return_value = MagicMock()

    with patch("core.launcher.get_setting", return_value="false"):
        launcher = Launcher()
        result = launcher.launch("/home/user/games/index.html")

    assert result["success"] is True
    mock_popen.assert_called_once()
    args, kwargs = mock_popen.call_args

    # Verify AppImage variables are removed from environment
    env = kwargs["env"]
    assert "APPIMAGE" not in env
    assert "APPDIR" not in env
    # LD_LIBRARY_PATH should be removed or reset
    assert (
        "LD_LIBRARY_PATH" not in env
        or env["LD_LIBRARY_PATH"] != "/tmp/.mount_wLib/usr/lib"
    )


def test_without_packaged_runtime_env_strips_python_and_qt_variables(monkeypatch):
    monkeypatch.setenv("PYTHONHOME", "/tmp/wlib/python")
    monkeypatch.setenv("PYTHONPATH", "/tmp/wlib/lib")
    monkeypatch.setenv("PYTHONEXECUTABLE", "/tmp/wlib/bin/python")
    monkeypatch.setenv("QT_QPA_PLATFORM", "xcb")
    monkeypatch.setenv("QT_QUICK_BACKEND", "software")
    monkeypatch.setenv("QSG_RHI_BACKEND", "opengl")
    monkeypatch.setenv("QT_PLUGIN_PATH", "/tmp/wlib/plugins")
    monkeypatch.setenv("QML2_IMPORT_PATH", "/tmp/wlib/qml")
    monkeypatch.setenv("WLIB_QPA_PLATFORM", "xcb")
    monkeypatch.setenv("WLIB_OWNED_ENV", "QT_QPA_PLATFORM,QT_QUICK_BACKEND")
    monkeypatch.setenv("PYWEBVIEW_GUI", "qt")

    with (
        patch("os.path.exists", return_value=True),
        patch("os.access", return_value=True),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = Launcher().launch("/opt/game/game.sh")

    assert result["success"] is True
    launched_env = popen.call_args.kwargs["env"]
    for var in (
        "PYTHONHOME",
        "PYTHONPATH",
        "PYTHONEXECUTABLE",
        "QT_QPA_PLATFORM",
        "QT_QUICK_BACKEND",
        "QSG_RHI_BACKEND",
        "QT_PLUGIN_PATH",
        "QML2_IMPORT_PATH",
        "WLIB_QPA_PLATFORM",
        "WLIB_OWNED_ENV",
        "PYWEBVIEW_GUI",
    ):
        assert var not in launched_env


def test_launch_proton_strips_stale_wineprefix_and_wine_strips_steam_compat(
    monkeypatch,
):
    monkeypatch.setenv("WINEPREFIX", "/stale/prefix")
    monkeypatch.setenv("STEAM_COMPAT_DATA_PATH", "/stale/steam/data")
    monkeypatch.setenv("STEAM_COMPAT_CLIENT_INSTALL_PATH", "/stale/steam/client")
    monkeypatch.setenv("STEAM_COMPAT_INSTALL_PATH", "/stale/steam/install")
    monkeypatch.setenv("UMU_ID", "stale_umu")

    with (
        patch("os.path.exists", return_value=True),
        patch("os.access", return_value=False),
        patch("os.makedirs"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        # 1. Proton launch: should strip stale host WINEPREFIX
        res_proton = Launcher().launch(
            "/opt/game/game.exe",
            proton_version="/usr/bin/proton",
            launch_mode="auto",
        )
        assert res_proton["success"] is True
        env_proton = popen.call_args.kwargs["env"]
        assert env_proton["WINEPREFIX"] != "/stale/prefix"
        assert "STEAM_COMPAT_CLIENT_INSTALL_PATH" not in env_proton

        # 2. Wine launch: should strip stale host STEAM_COMPAT_* and UMU_ID
        res_wine = Launcher().launch(
            "/opt/game/game.exe",
            proton_version="",
            launch_mode="auto",
        )
        assert res_wine["success"] is True
        env_wine = popen.call_args.kwargs["env"]
        assert "STEAM_COMPAT_DATA_PATH" not in env_wine
        assert "STEAM_COMPAT_CLIENT_INSTALL_PATH" not in env_wine
        assert "STEAM_COMPAT_INSTALL_PATH" not in env_wine
        assert "UMU_ID" not in env_wine
        assert "WINEPREFIX" in env_wine


def test_launch_script_without_sh_extension_ensures_executable(monkeypatch):
    with (
        patch("os.path.exists", return_value=True),
        patch("core.launcher.is_script", return_value=True),
        patch("core.launcher.is_elf", return_value=False),
        patch("core.launcher.ensure_executable", return_value=True) as mock_ensure,
        patch("os.access", side_effect=[False, True]),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = Launcher().launch("/opt/game/start_runner")

    assert result["success"] is True
    mock_ensure.assert_called_once_with("/opt/game/start_runner")
    assert popen.call_args.args[0] == ["/opt/game/start_runner"]


def test_launch_cmd_file_not_treated_as_linux_native(monkeypatch):
    with (
        patch("os.path.exists", return_value=True),
        patch("os.access", return_value=True),
        patch("os.makedirs"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        # In strict native mode, .cmd must be rejected
        res_native = Launcher().launch("/opt/game/setup.cmd", launch_mode="native")
        assert res_native["success"] is False
        assert "Linux native launch mode cannot run Windows executables" in str(
            res_native["error"]
        )

        # In auto mode, .cmd must NOT execute directly as Linux native, but fall back to Wine
        res_auto = Launcher().launch("/opt/game/setup.cmd", launch_mode="auto")
        assert res_auto["success"] is True
        assert popen.call_args.args[0][0] == "wine"


def test_track_playtime_monitors_process_group_for_launcher_stubs(monkeypatch):
    process = MagicMock()
    # Stub process exits cleanly after first check
    process.poll.side_effect = [None, 0]
    process.wait.side_effect = [0]
    process.pid = 12345

    # killpg: first call shows process group is still alive, second call raises ProcessLookupError
    mock_killpg = MagicMock(side_effect=[None, ProcessLookupError()])
    monkeypatch.setattr("os.killpg", mock_killpg, raising=False)
    monkeypatch.setattr("time.sleep", lambda _s: None)

    callbacks: list[tuple[int, bool]] = []

    def run_thread_immediately(*, target, daemon):
        assert daemon is True
        target()
        return MagicMock()

    monkeypatch.setattr("threading.Thread", run_thread_immediately)
    clock = _ThreadScopedClock([100.0, 170.0, 180.0])
    monkeypatch.setattr("time.monotonic", clock)

    with (
        patch("os.path.exists", return_value=True),
        patch("os.access", return_value=True),
        patch("subprocess.Popen", return_value=process),
    ):
        launcher = Launcher()
        result = launcher.launch(
            "/opt/game/start.sh",
            game_id=42,
            on_exit_callback=lambda delta, final=True: callbacks.append((delta, final)),
        )

    assert result["success"] is True
    # The process group was checked via killpg(12345, 0)
    mock_killpg.assert_any_call(12345, 0)
    # Both periodic tick and final tick were emitted despite the stub process exiting
    assert callbacks == [(70, False), (10, True)]


def test_launcher_shutdown_flushes_playtime_and_closes_logs(monkeypatch):
    launcher = Launcher()
    callbacks: list[tuple[int, bool]] = []
    mock_log = MagicMock()

    entry = RunningGame(
        proc=MagicMock(),
        kill_info=None,
        on_exit_callback=lambda delta, final=True: callbacks.append((delta, final)),
        last_saved_time=100.0,
        log_file=mock_log,
    )
    with launcher._running_lock:
        launcher._running[99] = entry

    monkeypatch.setattr("time.monotonic", lambda: 145.0)
    launcher.shutdown()

    # Log file was closed
    mock_log.close.assert_called_once()
    # Playtime delta (145 - 100 = 45s) was flushed on shutdown
    assert callbacks == [(45, True)]
    # _running was cleared
    assert launcher.get_running_games() == []


def test_rpgmaker_linux_runner_normalizes_www_directory(monkeypatch):
    with (
        patch("os.path.exists", return_value=True),
        patch("os.path.isfile", return_value=True),
        patch("os.path.isdir", return_value=True),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        launcher = Launcher()
        monkeypatch.setattr(
            launcher,
            "get_rpgmaker_linux_runner_status",
            lambda: {
                "available": True,
                "path": "/opt/runner/nwjsstart-cicpoffs.sh",
                "source": "test",
                "configured_path": "",
                "error": "",
            },
        )
        result = launcher.launch(
            "/games/myrpg/www/index.html", launch_mode="rpgmaker_linux"
        )

    assert result["success"] is True
    cmd = popen.call_args.args[0]
    # --gamepath should be normalized to parent of www
    idx = cmd.index("--gamepath")
    assert cmd[idx + 1] == "/games/myrpg"


def test_stop_game_leaves_dead_entry_for_tracker_final_flush(monkeypatch):
    launcher = Launcher()
    entry = RunningGame(proc=MagicMock(pid=54321), kill_info=None)
    with launcher._running_lock:
        launcher._running[77] = entry

    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr(
        "os.killpg", MagicMock(side_effect=ProcessLookupError()), raising=False
    )

    res = launcher.stop(77)
    assert res["success"] is True
    # The tracking thread owns removal so it can still report the final delta.
    assert 77 in launcher.get_running_games()


def _simulate_flatpak_launcher(monkeypatch, enabled=True):
    import core.host_platform as host_platform

    real_isfile = host_platform.os.path.isfile

    def _isfile(path):
        if path == host_platform.FLATPAK_INFO_PATH:
            return enabled
        try:
            return real_isfile(path)
        except OSError:
            return False

    monkeypatch.setattr("os.path.isfile", _isfile)
    monkeypatch.setattr(host_platform.os.path, "isfile", _isfile)


def test_flatpak_wine_launch_uses_host_spawn_with_supervisor(monkeypatch):
    _simulate_flatpak_launcher(monkeypatch, enabled=True)
    monkeypatch.delenv("WINEPREFIX", raising=False)
    with (
        patch("os.path.exists", side_effect=lambda path: path == "/tmp/game.exe"),
        patch("os.path.isdir", return_value=False),
        patch("core.launcher.host_which", return_value="/usr/bin/wineserver"),
        patch(
            "core.launcher.get_setting",
            side_effect=lambda key: {
                "wine_prefix_path": "/prefix",
                "proton_path": "",
                "enable_logging": "false",
            }.get(key, ""),
        ),
        patch("subprocess.Popen", return_value=MagicMock(pid=123)) as popen,
        patch("threading.Thread"),
    ):
        assert Launcher().launch("/tmp/game.exe", game_id=7)["success"] is True
    argv = popen.call_args.args[0]
    assert argv[:6] == [
        "env",
        "-u",
        "LD_LIBRARY_PATH",
        "flatpak-spawn",
        "--host",
        "--watch-bus",
    ]
    assert "--" in argv
    inner = argv[argv.index("--") + 1 :]
    assert inner[0] == "sh"
    assert "setsid" in inner[2]
    assert inner[4:] == ["wine", "/tmp/game.exe"]
    assert any(part.startswith("--env=WINEPREFIX=") for part in argv)


def test_non_flatpak_wine_launch_argv_unchanged(monkeypatch):
    _simulate_flatpak_launcher(monkeypatch, enabled=False)
    with (
        patch("os.path.exists", side_effect=lambda path: path == "/tmp/game.exe"),
        patch("os.path.isdir", return_value=False),
        patch("core.launcher.host_which", return_value="/usr/bin/wineserver"),
        patch(
            "core.launcher.get_setting",
            side_effect=lambda key: {
                "wine_prefix_path": "/prefix",
                "proton_path": "",
                "enable_logging": "false",
            }.get(key, ""),
        ),
        patch("subprocess.Popen", return_value=MagicMock(pid=123)) as popen,
        patch("threading.Thread"),
    ):
        assert Launcher().launch("/tmp/game.exe", game_id=7)["success"] is True
    argv = popen.call_args.args[0]
    assert argv == ["wine", "/tmp/game.exe"]


def test_html_auto_strips_wine_env_and_keeps_locale(monkeypatch):
    monkeypatch.setenv("WINEPREFIX", "/stale/prefix")
    monkeypatch.setenv("STEAM_COMPAT_DATA_PATH", "/stale/compat")
    monkeypatch.setenv("STEAM_COMPAT_CLIENT_INSTALL_PATH", "/stale/client")
    monkeypatch.setenv("UMU_ID", "stale")
    with (
        patch("os.path.exists", return_value=True),
        patch("core.launcher.get_setting", return_value="false"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        popen.return_value = MagicMock()
        result = Launcher().launch("/tmp/game.html", run_japanese_locale=True)
    assert result["success"] is True
    assert popen.call_args.args[0][0] == "xdg-open"
    env = popen.call_args.kwargs["env"]
    assert "WINEPREFIX" not in env
    assert "STEAM_COMPAT_DATA_PATH" not in env
    assert "STEAM_COMPAT_CLIENT_INSTALL_PATH" not in env
    assert "UMU_ID" not in env
    assert env.get("LC_ALL") == "ja_JP.UTF-8"
    assert env.get("LANG") == "ja_JP.UTF-8"


def test_windows_launch_strips_packaged_runtime_env(monkeypatch):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    monkeypatch.setenv("PYTHONHOME", "/tmp/wlib/python")
    monkeypatch.setenv("PYTHONPATH", "/tmp/wlib/lib")
    monkeypatch.setenv("QT_QPA_PLATFORM", "xcb")
    monkeypatch.setenv("PYWEBVIEW_GUI", "qt")
    with (
        patch("os.path.exists", return_value=True),
        patch("core.launcher.get_setting", return_value="false"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        popen.return_value = MagicMock()
        result = Launcher().launch(r"C:\Games\game.exe")
    assert result["success"] is True
    env = popen.call_args.kwargs["env"]
    assert "PYTHONHOME" not in env
    assert "PYTHONPATH" not in env
    assert "QT_QPA_PLATFORM" not in env
    assert "PYWEBVIEW_GUI" not in env


def test_rpgmaker_www_uses_parent_as_cwd():
    def isfile(path):
        return path in ("/opt/runner/run.sh", "/games/myrpg/package.json")

    with (
        patch("os.path.exists", return_value=True),
        patch("os.path.isfile", side_effect=isfile),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        popen.return_value = MagicMock()
        launcher = Launcher()
        launcher.get_rpgmaker_linux_runner_status = lambda: {  # type: ignore[method-assign]
            "available": True,
            "path": "/opt/runner/run.sh",
            "source": "test",
            "configured_path": "",
            "error": "",
        }
        with patch("core.launcher.get_setting", return_value="false"):
            assert (
                launcher.launch(
                    "/games/myrpg/www/index.html", launch_mode="rpgmaker_linux"
                )["success"]
                is True
            )
    cmd = popen.call_args.args[0]
    assert cmd == ["/opt/runner/run.sh", "--gamepath", "/games/myrpg"]
    assert popen.call_args.kwargs["cwd"] == "/games/myrpg"


def test_elf_binary_named_exe_runs_natively():
    with (
        patch("os.path.exists", side_effect=lambda path: path == "/tmp/game.exe"),
        patch("os.access", return_value=True),
        patch("core.launcher.is_elf", return_value=True),
        patch("core.launcher.is_script", return_value=False),
        patch("core.launcher.get_setting", return_value="false"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        popen.return_value = MagicMock()
        assert Launcher().launch("/tmp/game.exe")["success"] is True
    assert popen.call_args.args[0] == ["/tmp/game.exe"]


def test_cheat_engine_helper_is_reaped(monkeypatch, tmp_path):
    game_exe = "/tmp/game.exe"
    ce_dir = tmp_path / "ce"
    ce_dir.mkdir()
    ce_exe = ce_dir / "lunarengine-x86_64.exe"
    ce_exe.write_bytes(b"MZ")

    def exists(path):
        if path == game_exe:
            return True
        return str(path).replace("\\", "/").endswith("lunarengine-x86_64.exe")

    game_proc = MagicMock(pid=111)
    game_proc.poll.return_value = None
    ce_proc = MagicMock(pid=222)
    popen_calls: list[list[str]] = []
    waited: list[bool] = []

    def fake_popen(cmd, **kwargs):
        popen_calls.append([str(part).replace("\\", "/") for part in cmd])
        if any(
            str(part).replace("\\", "/").endswith("lunarengine-x86_64.exe")
            for part in cmd
        ):
            ce_proc.wait = MagicMock(
                side_effect=lambda *a, **k: waited.append(True) or 0
            )  # type: ignore[method-assign]
            return ce_proc
        return game_proc

    started_targets: list[object] = []

    def fake_thread(*, target, daemon):
        assert daemon is True
        started_targets.append(target)
        target()
        return MagicMock()

    monkeypatch.setattr("threading.Thread", fake_thread)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    with (
        patch("os.path.exists", side_effect=exists),
        patch("os.path.isdir", return_value=False),
        patch("os.killpg", side_effect=ProcessLookupError(), create=True),
        patch("core.launcher.host_which", return_value="/usr/bin/wineserver"),
        patch("core.launcher.get_cheat_engine_dir", return_value=str(ce_dir)),
        patch("os.makedirs", return_value=None),
        patch("builtins.open", MagicMock()),
        patch(
            "core.launcher.get_setting",
            side_effect=lambda key: {
                "wine_prefix_path": "/tmp/pfx",
                "proton_path": "",
                "enable_logging": "false",
            }.get(key, ""),
        ),
        patch("subprocess.Popen", side_effect=fake_popen),
    ):
        assert Launcher().launch(game_exe, auto_inject_ce=True)["success"] is True
    assert any(
        any("lunarengine-x86_64.exe" in part for part in cmd) for cmd in popen_calls
    )
    assert waited, "Cheat Engine helper was never waited on (zombie risk)"


@pytest.mark.parametrize(
    "mode,exe",
    [
        ("native", "/games/game.sh"),
        ("auto", "/games/game.jar"),
        ("wine_proton", "/games/game.exe"),
        ("custom", "/games/game.exe"),
        ("rpgmaker_linux", "/games/game.exe"),
    ],
)
def test_sandbox_wraps_every_linux_mode(monkeypatch, tmp_path, mode, exe):
    from core import game_sandbox

    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        "core.launcher.game_sandbox.prepare_sandbox_home",
        lambda _: str(tmp_path / "home"),
    )
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr(
        game_sandbox,
        "get_sandbox_status",
        lambda: {"status": "ready", "path": "/usr/bin/bwrap"},
    )
    monkeypatch.setattr(game_sandbox, "runner_overlay_supported", lambda _b, _r: True)
    launcher = Launcher()
    monkeypatch.setattr(
        launcher,
        "get_rpgmaker_linux_runner_status",
        lambda: {"available": True, "path": "/runner/start.sh"},
    )
    with (
        patch("os.path.exists", return_value=True),
        patch("os.path.isdir", return_value=False),
        patch("os.access", return_value=True),
        patch("core.launcher.get_setting", return_value=""),
        patch("os.makedirs"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = launcher.launch(
            exe,
            command_line_args="sh %command%" if mode == "custom" else "",
            game_id=12,
            sandbox_enabled=True,
            launch_mode=mode,
        )
    assert result["success"], result
    assert popen.call_args.args[0][0] == "/usr/bin/bwrap"
    assert launcher._running[12].sandboxed
    assert launcher._running[12].kill_info is None


@pytest.mark.skipif(sys.platform == "win32", reason="bwrap runs only on Linux hosts")
def test_sandbox_refuses_game_folder_that_is_home(monkeypatch, tmp_path):
    from core import game_sandbox

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr(
        game_sandbox,
        "get_sandbox_status",
        lambda: {"status": "ready", "path": "/usr/bin/bwrap"},
    )
    launcher = Launcher()
    with (
        patch("os.path.exists", return_value=True),
        patch("os.access", return_value=True),
        patch("core.launcher.get_setting", return_value=""),
        patch("subprocess.Popen") as popen,
    ):
        result = launcher.launch(
            str(home / "game.sh"),
            game_id=12,
            sandbox_enabled=True,
            launch_mode="native",
        )
    assert not result["success"]
    assert "whole home folder" in str(result["error"])
    popen.assert_not_called()
    assert 12 not in launcher._running


@pytest.mark.skipif(sys.platform == "win32", reason="bwrap runs only on Linux hosts")
def test_sandbox_refuses_prefix_that_exposes_wlib_data(monkeypatch, tmp_path):
    from core import game_sandbox

    data = tmp_path / "data"
    data.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("WLIB_DATA_DIR", str(data))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr(
        game_sandbox,
        "get_sandbox_status",
        lambda: {"status": "ready", "path": "/usr/bin/bwrap"},
    )
    launcher = Launcher()
    with (
        patch("os.path.exists", return_value=True),
        patch("os.access", return_value=True),
        patch("core.launcher.get_setting", return_value=""),
        patch("os.makedirs"),
        patch("subprocess.Popen") as popen,
    ):
        result = launcher.launch(
            "/games/game.exe",
            custom_prefix=str(data),
            game_id=12,
            sandbox_enabled=True,
            launch_mode="wine_proton",
        )
    assert not result["success"]
    assert "whole home folder" in str(result["error"])
    popen.assert_not_called()
    assert 12 not in launcher._running


@pytest.mark.skipif(sys.platform == "win32", reason="bwrap runs only on Linux hosts")
def test_sandbox_refuses_runtime_folder_that_is_home(monkeypatch, tmp_path):
    from core import game_sandbox

    home = tmp_path / "home"
    home.mkdir()
    runner = home / "runner.sh"
    runner.write_text("#!/bin/sh\n")
    runner.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr(
        game_sandbox,
        "get_sandbox_status",
        lambda: {"status": "ready", "path": "/usr/bin/bwrap"},
    )
    monkeypatch.setattr(
        "core.launcher.game_sandbox.prepare_sandbox_home",
        lambda _game_id: str(tmp_path / "sandbox-home"),
    )
    launcher = Launcher()
    with (
        patch("os.path.exists", return_value=True),
        patch("os.path.isdir", return_value=False),
        patch("core.launcher.get_setting", return_value=""),
        patch("core.launcher.host_which", return_value=None),
        patch("os.makedirs"),
        patch("subprocess.Popen") as popen,
    ):
        result = launcher.launch(
            str(tmp_path / "games" / "game.exe"),
            game_id=12,
            sandbox_enabled=True,
            launch_mode="wine_proton",
            proton_version=str(runner),
        )
    assert not result["success"]
    assert "whole home folder" in str(result["error"])
    popen.assert_not_called()
    assert 12 not in launcher._running


@pytest.mark.parametrize(
    "status,code", [("missing", "sandbox_missing"), ("unusable", "sandbox_unusable")]
)
def test_sandbox_unavailable_never_launches(monkeypatch, status, code):
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda: {"status": status, "reason": "Unavailable"},
    )
    with patch("os.path.exists", return_value=True), patch("subprocess.Popen") as popen:
        result = Launcher().launch("/game.exe", game_id=12, sandbox_enabled=True)
    assert result["code"] == code
    popen.assert_not_called()


def test_sandbox_launch_detects_bwrap_installed_after_missing(monkeypatch, tmp_path):
    from core import game_sandbox

    game_sandbox._probe_cache.clear()
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(game_sandbox, "get_host_name", lambda _: "linux")
    monkeypatch.setattr(game_sandbox, "get_setting", lambda _: "")
    which = MagicMock(return_value=None)
    monkeypatch.setattr(game_sandbox, "host_which", which)
    monkeypatch.setattr(game_sandbox, "host_command", lambda cmd: cmd)
    monkeypatch.setattr(
        game_sandbox.subprocess,
        "run",
        MagicMock(
            return_value=MagicMock(returncode=0, stdout="bubblewrap 0.13.1", stderr="")
        ),
    )
    launcher = Launcher()
    try:
        with (
            patch("os.path.exists", return_value=True),
            patch("os.access", return_value=True),
            patch("os.makedirs"),
            patch("subprocess.Popen") as popen,
            patch("threading.Thread"),
        ):
            first = launcher.launch(
                "/games/game.sh", game_id=12, sandbox_enabled=True, launch_mode="native"
            )
            assert first["code"] == "sandbox_missing"
            popen.assert_not_called()
            which.return_value = "/usr/bin/bwrap"
            second = launcher.launch(
                "/games/game.sh", game_id=12, sandbox_enabled=True, launch_mode="native"
            )
        assert second["success"], second
        assert which.call_count == 2
        assert popen.call_args.args[0][0] == "/usr/bin/bwrap"
        assert launcher._running[12].sandboxed
    finally:
        game_sandbox._probe_cache.clear()


@pytest.mark.parametrize(
    "existing_sandboxed,new_sandboxed", [(True, False), (False, True), (True, True)]
)
def test_sandbox_prefix_exclusivity(monkeypatch, existing_sandboxed, new_sandboxed):
    from core.game_sandbox import normalize_prefix

    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda: {"status": "ready", "path": "bwrap"},
    )
    launcher = Launcher()
    launcher._running[1] = RunningGame(
        MagicMock(pid=123),
        None,
        prefix=normalize_prefix("/prefix/pfx"),
        sandboxed=existing_sandboxed,
        title="Already playing",
    )
    with (
        patch("os.path.exists", return_value=True),
        patch("os.path.isdir", return_value=False),
        patch("core.launcher.get_setting", return_value=""),
        patch("os.makedirs"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = launcher.launch(
            "/games/game.exe",
            custom_prefix="/prefix",
            game_id=2,
            sandbox_enabled=new_sandboxed,
            launch_mode="wine_proton",
        )
    assert result["code"] == "prefix_in_use"
    assert "Already playing" in result["error"]
    popen.assert_not_called()


@pytest.mark.skipif(sys.platform == "win32", reason="bwrap runs only on Linux hosts")
def test_sandbox_stop_skips_host_wineserver(monkeypatch, tmp_path):
    import signal

    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        "core.launcher.game_sandbox.prepare_sandbox_home",
        lambda _: str(tmp_path / "home"),
    )
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda: {"status": "ready", "path": "bwrap"},
    )
    launcher = Launcher()
    killpg = MagicMock()
    monkeypatch.setattr("os.killpg", killpg)
    with (
        patch("os.path.exists", return_value=True),
        patch("os.path.isdir", return_value=False),
        patch("core.launcher.host_which", return_value="/usr/bin/wineserver"),
        patch("core.launcher.get_setting", return_value=""),
        patch("os.makedirs"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
        patch("subprocess.run") as run,
    ):
        popen.return_value.pid = 123
        assert launcher.launch(
            "/games/game.exe",
            game_id=12,
            sandbox_enabled=True,
            launch_mode="wine_proton",
        )["success"]
        assert launcher.stop(12)["success"]
        run.assert_not_called()
        killpg.assert_called_with(123, signal.SIGTERM)


def test_sandboxie_launch_tracks_box_after_start_exits(monkeypatch):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda: {"status": "ready", "path": r"C:\Sandboxie\Start.exe"},
    )
    monkeypatch.setattr(
        "core.launcher.game_sandbox.configure_sandboxie_box",
        lambda *args, **kwargs: "wLib_12",
    )
    launcher = Launcher()
    calls = []

    def pids(*args):
        calls.append(args)
        assert launcher.get_running_games() == [12]
        return [42] if len(calls) == 1 else []

    monkeypatch.setattr("core.launcher.game_sandbox.list_box_pids", pids)
    with (
        patch("os.path.exists", return_value=True),
        patch("core.launcher.get_setting", return_value="false"),
        patch("os.makedirs"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread") as thread,
        patch("time.sleep"),
    ):
        popen.return_value.poll.return_value = 0
        assert launcher.launch(r"C:\Games\Game.exe", game_id=12, sandbox_enabled=True)[
            "success"
        ]
        assert popen.call_args.args[0] == [
            r"C:\Sandboxie\Start.exe",
            "/box:wLib_12",
            r"C:\Games\Game.exe",
        ]
        assert popen.call_args.kwargs["cwd"] == r"C:\Games"
        assert launcher.get_running_games() == [12]
        thread.call_args.kwargs["target"]()
    assert launcher.get_running_games() == []
    assert len(calls) == 2


def _run_sandboxie_tracker(monkeypatch, pids, clock):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda: {"status": "ready", "path": r"C:\\Sandboxie\\Start.exe"},
    )
    monkeypatch.setattr(
        "core.launcher.game_sandbox.configure_sandboxie_box",
        lambda *args, **kwargs: "wLib_12",
    )
    monkeypatch.setattr("core.launcher.game_sandbox.list_box_pids", pids)
    launcher = Launcher()
    saves: list[tuple[int, bool]] = []
    with (
        patch("os.path.exists", return_value=True),
        patch("core.launcher.get_setting", return_value="false"),
        patch("os.makedirs"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread") as thread,
        # Patch only the launcher's clock: a global time.sleep patch would
        # also count sleeps from other tests' background threads.
        patch(
            "core.launcher.time",
            SimpleNamespace(
                sleep=lambda s: clock.__setitem__(0, clock[0] + s),
                monotonic=lambda: clock[0],
            ),
        ),
    ):
        popen.return_value.poll.return_value = 0
        assert launcher.launch(
            r"C:\\Games\\Game.exe",
            game_id=12,
            sandbox_enabled=True,
            on_exit_callback=lambda delta, final: saves.append((delta, final)),
        )["success"]
        thread.call_args.kwargs["target"]()
    return launcher, saves


def test_sandboxie_tracker_stops_after_process_list_keeps_failing(monkeypatch):
    calls = []

    def pids(*args):
        calls.append(args)
        raise RuntimeError("Sandboxie list failed")

    clock = [1000.0]
    launcher, saves = _run_sandboxie_tracker(monkeypatch, pids, clock)
    assert len(calls) == SANDBOX_LIST_FAILURE_LIMIT
    assert launcher.get_running_games() == []
    # Playtime is still saved while the list fails, and flushed at the end.
    assert saves and saves[-1][1] is True
    assert sum(delta for delta, _final in saves) == pytest.approx(
        SANDBOX_LIST_FAILURE_LIMIT, abs=1
    )


def test_sandboxie_tracker_keeps_fractional_playtime(monkeypatch):
    calls = []

    def pids(*args):
        calls.append(args)
        # Each poll costs 0.3 s on top of the 1 s sleep.
        clock[0] += 0.3
        return [42] if len(calls) <= 200 else []

    clock = [1000.0]
    _launcher, saves = _run_sandboxie_tracker(monkeypatch, pids, clock)
    total = sum(delta for delta, _final in saves)
    elapsed = clock[0] - 1000.0
    assert len(saves) > 2
    assert elapsed - 1 < total <= elapsed


def test_stop_sandboxie_uses_box_termination(monkeypatch):
    launcher = Launcher()
    launcher._running[12] = RunningGame(
        MagicMock(pid=123),
        None,
        sandbox_box="wLib_12",
        sandbox_tool=r"C:\Sandboxie\Start.exe",
    )
    with patch("subprocess.run") as run:
        run.return_value.returncode = 0
        run.return_value.stdout = ""
        assert launcher.stop(12)["success"]
    assert run.call_args.args[0] == [
        r"C:\Sandboxie\Start.exe",
        "/box:wLib_12",
        "/terminate",
    ]


def test_stop_sandboxie_failure_returns_error(monkeypatch):
    launcher = Launcher()
    launcher._running[12] = RunningGame(
        MagicMock(pid=123),
        None,
        sandbox_box="wLib_12",
        sandbox_tool=r"C:\Sandboxie\Start.exe",
    )
    monkeypatch.setattr(
        "core.launcher.game_sandbox.terminate_box",
        MagicMock(side_effect=RuntimeError("Sandboxie command failed (1)")),
    )
    result = launcher.stop(12)
    assert result["success"] is False
    assert "Sandboxie command failed" in str(result["error"])
    assert 12 in launcher.get_running_games()


def test_sandbox_configuration_failure_never_starts_game(monkeypatch):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda: {"status": "ready", "path": "Start.exe"},
    )

    def fail(*args):
        raise RuntimeError("Box configuration failed")

    monkeypatch.setattr("core.launcher.game_sandbox.configure_sandboxie_box", fail)
    with patch("os.path.exists", return_value=True), patch("subprocess.Popen") as popen:
        launcher = Launcher()
        assert not launcher.launch(r"C:\Game.exe", game_id=12, sandbox_enabled=True)[
            "success"
        ]
        assert launcher.get_running_games() == []
        popen.assert_not_called()


def test_sandboxed_html_is_exempt(monkeypatch):
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    with (
        patch("os.path.exists", return_value=True),
        patch("os.makedirs"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
        patch("core.launcher.game_sandbox.get_sandbox_status") as status,
    ):
        result = Launcher().launch(
            "/games/index.html", game_id=12, sandbox_enabled=True, html_player="browser"
        )
    assert result["success"] and not result["tracks_playtime"]
    assert popen.call_args.args[0][0] == "xdg-open"
    status.assert_not_called()


@pytest.mark.parametrize(
    "mode,command_line_args",
    [
        ("custom", "sh %command%"),
        ("rpgmaker_linux", ""),
        ("wine_proton", ""),
    ],
)
def test_sandbox_wraps_html_target_outside_browser_modes(
    monkeypatch, tmp_path, mode, command_line_args
):
    from core import game_sandbox

    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        "core.launcher.game_sandbox.prepare_sandbox_home",
        lambda _: str(tmp_path / "home"),
    )
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr(
        game_sandbox,
        "get_sandbox_status",
        lambda: {"status": "ready", "path": "/usr/bin/bwrap"},
    )
    monkeypatch.setattr(game_sandbox, "runner_overlay_supported", lambda _b, _r: True)
    launcher = Launcher()
    monkeypatch.setattr(
        launcher,
        "get_rpgmaker_linux_runner_status",
        lambda: {"available": True, "path": "/runner/start.sh"},
    )
    with (
        patch("os.path.exists", return_value=True),
        patch("os.path.isdir", return_value=False),
        patch("os.access", return_value=True),
        patch("core.launcher.get_setting", return_value=""),
        patch("os.makedirs"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = launcher.launch(
            "/games/index.html",
            command_line_args=command_line_args,
            game_id=12,
            sandbox_enabled=True,
            launch_mode=mode,
        )
    assert result["success"], result
    assert popen.call_args.args[0][0] == "/usr/bin/bwrap"


def test_sandbox_different_prefixes_allowed(monkeypatch):
    from core.game_sandbox import normalize_prefix

    launcher = Launcher()
    launcher._running[1] = RunningGame(
        MagicMock(pid=123),
        None,
        prefix=normalize_prefix("/one"),
        sandboxed=True,
        title="First",
    )
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    with (
        patch("os.path.exists", return_value=True),
        patch("os.path.isdir", return_value=False),
        patch("core.launcher.get_setting", return_value=""),
        patch("subprocess.Popen"),
        patch("threading.Thread"),
    ):
        assert launcher.launch(
            "/games/game.exe",
            custom_prefix="/two",
            game_id=2,
            launch_mode="wine_proton",
        )["success"]


def test_sandbox_ce_stays_inside_the_namespace(monkeypatch, tmp_path):
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr(
        "core.launcher.game_sandbox.prepare_sandbox_home",
        lambda _: str(tmp_path / "home"),
    )
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda: {"status": "ready", "path": "bwrap"},
    )
    with (
        patch("os.path.exists", return_value=True),
        patch("os.path.isdir", return_value=False),
        patch("os.makedirs"),
        patch("builtins.open", mock_open()),
        patch("core.launcher.get_setting", return_value=""),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread") as thread,
    ):
        result = Launcher().launch(
            "/games/Game.exe",
            game_id=12,
            sandbox_enabled=True,
            auto_inject_ce=True,
            launch_mode="wine_proton",
        )
    assert result["success"], result
    command = popen.call_args.args[0]
    assert command[0] == "bwrap"
    assert any(
        "sleep 5" in arg
        and "lunarengine-x86_64.exe" in arg
        and "/games/Game.exe" in arg
        for arg in command
    )
    popen.assert_called_once()
    assert (
        thread.call_count == 1
    )  # Only tracking runs on the host; injection is inside bwrap.


@pytest.mark.skipif(sys.platform == "win32", reason="bwrap runs only on Linux hosts")
def test_sandbox_proton_runtime_survives_command_wrapper(monkeypatch, tmp_path):
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr(
        "core.launcher.game_sandbox.prepare_sandbox_home",
        lambda _: str(tmp_path / "home"),
    )
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda: {"status": "ready", "path": "bwrap"},
    )
    with (
        patch("os.path.exists", return_value=True),
        patch("os.path.isdir", return_value=False),
        patch("os.makedirs"),
        patch("core.launcher.get_setting", return_value=""),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = Launcher().launch(
            "/games/Game.exe",
            command_line_args="env %command%",
            proton_version="/runtimes/proton/proton",
            custom_prefix="/prefix",
            game_id=12,
            sandbox_enabled=True,
            launch_mode="wine_proton",
        )
    assert result["success"], result
    command = popen.call_args.args[0]
    assert ["--ro-bind", "/runtimes/proton", "/runtimes/proton"] in [
        command[i : i + 3] for i in range(len(command) - 2)
    ]
    assert "env" in command


@pytest.mark.skipif(sys.platform == "win32", reason="bwrap runs only on Linux hosts")
def test_sandbox_custom_wine_environment_mounts_and_reserves_prefix(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr(
        "core.launcher.game_sandbox.prepare_sandbox_home",
        lambda _: str(tmp_path / "home"),
    )
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda: {"status": "ready", "path": "bwrap"},
    )
    with (
        patch("os.path.exists", return_value=True),
        patch("os.path.isdir", return_value=False),
        patch("os.makedirs"),
        patch("core.launcher.get_setting", return_value=""),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        launcher = Launcher()
        result = launcher.launch(
            "/games/Game.exe",
            command_line_args="WINEPREFIX=/prefix wine %command%",
            game_id=12,
            sandbox_enabled=True,
            launch_mode="custom",
        )
    assert result["success"], result
    command = popen.call_args.args[0]
    assert ["--bind", "/prefix", "/prefix"] in [
        command[i : i + 3] for i in range(len(command) - 2)
    ]
    from core.game_sandbox import normalize_prefix

    assert launcher._running[12].prefix == normalize_prefix("/prefix")


@pytest.mark.parametrize(
    "runner, prefix_key, expected",
    [
        ("/proton", "WINEPREFIX", ["python3", "/umu/umu-run-wlib"]),
        ("/wine", "WINEPREFIX", ["/wine"]),
    ],
)
def test_companion_captures_wine_context(runner, prefix_key, expected):
    with (
        patch("os.path.exists", return_value=True),
        patch("os.path.isfile", return_value=False),
        patch("os.path.isdir", return_value=False),
        patch("os.makedirs"),
        patch("subprocess.Popen"),
        patch("threading.Thread"),
    ):
        launcher = Launcher()
        result = launcher.launch(
            "/games/My Game/game.exe",
            game_id=71,
            proton_version=runner,
            custom_prefix="/prefix",
            launch_mode="wine_proton",
        )
    assert result["success"]
    run = launcher._running[71]
    assert run.game_exe == "/games/My Game/game.exe"
    assert run.wine_context.command == expected
    assert run.wine_context.env[prefix_key] == "/prefix"


@pytest.mark.parametrize("mode, args", [("native", ""), ("custom", "runner")])
def test_companion_host_context_absent(mode, args):
    with (
        patch("os.path.exists", return_value=True),
        patch("os.access", return_value=True),
        patch("subprocess.Popen"),
        patch("threading.Thread"),
    ):
        launcher = Launcher()
        assert launcher.launch("/games/game.sh", args, game_id=72, launch_mode=mode)[
            "success"
        ]
    assert launcher._running[72].wine_context is None


def test_companion_arguments():
    from core.database import split_companion_arguments

    args, env = split_companion_arguments(
        'DIR=%game_dir% tool --dir %game_dir% "%game_exe%"', "/games/My Game/game.exe"
    )
    assert args == ["tool", "--dir", "/games/My Game", "/games/My Game/game.exe"]
    assert env == {"DIR": "/games/My Game"}
    with pytest.raises(ValueError):
        split_companion_arguments('tool "bad')


@pytest.mark.parametrize("kind", ["wine", "native", "command"])
def test_companion_launch_environment_and_duplicate(monkeypatch, kind):
    monkeypatch.setattr("core.host_platform.is_flatpak", lambda: False)
    from core.launcher import WineContext
    from core.database import CompanionTool

    monkeypatch.setenv("APPIMAGE", "/tmp/app")
    monkeypatch.setenv("WINEPREFIX", "/wrong")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/.mount_wlib/lib")
    launcher = Launcher()
    context = WineContext(
        ["python3", "/umu/umu-run-wlib"],
        {
            "WINEPREFIX": "/exact/pfx",
            "STEAM_COMPAT_DATA_PATH": "/exact",
            "LC_ALL": "ja_JP.UTF-8",
            "WINEDLLOVERRIDES": "game=n",
            "GAMEID": "umu-wlib1",
            "UMU_CONTAINER_NSENTER": "1",
        },
    )
    launcher._running[1] = RunningGame(
        MagicMock(), None, wine_context=context, game_exe="/games/My Game/game.exe"
    )
    tool = CompanionTool(
        id=2,
        name="Helper",
        kind=kind,
        path="/tools/tool.exe",
        arguments="MODE=fast tool --dir %game_dir%"
        if kind == "command"
        else "MODE=fast --dir %game_dir%",
        show_on_all_games=True,
        sort_order=0,
    )
    with (
        patch("subprocess.Popen") as popen,
        patch("os.path.isfile", return_value=True),
        patch("threading.Thread"),
        patch("core.launcher.get_setting", return_value="/new/proton"),
    ):
        popen.return_value.poll.return_value = None
        assert launcher.launch_companion_tool(1, tool)["success"]
        call = popen.call_args
        assert call.kwargs["start_new_session"]
        assert call.kwargs["cwd"] == (
            "/games/My Game" if kind == "command" else "/tools"
        )
        assert call.args[0][-2:] == ["--dir", "/games/My Game"]
        env = call.kwargs["env"]
        assert env["MODE"] == "fast"
        if kind == "wine":
            assert call.args[0][:2] == ["python3", "/umu/umu-run-wlib"]
            assert env["WINEPREFIX"] == "/exact/pfx"
            assert env["LC_ALL"] == "ja_JP.UTF-8"
            assert env["GAMEID"] == "umu-wlib1" and env["UMU_CONTAINER_NSENTER"] == "1"
        else:
            assert "APPIMAGE" not in env
            assert "WINEPREFIX" not in env
            assert "LD_LIBRARY_PATH" not in env
        assert launcher.launch_companion_tool(1, tool)["code"] == "tool_running"
    assert "MODE" not in context.env
    assert launcher.get_running_games() == [1]


def test_companion_rejections_and_supported_tools():
    from core.database import CompanionTool
    from core.launcher import WineContext

    launcher = Launcher()
    wine = CompanionTool(
        id=1,
        name="Wine helper",
        kind="wine",
        path="/tool.exe",
        arguments="",
        show_on_all_games=True,
        sort_order=0,
    )
    native = CompanionTool(**{**wine, "id": 2, "kind": "native"})
    assert "not running" in launcher.launch_companion_tool(1, wine)["error"]
    for sandboxed, context in [(False, None), (True, WineContext(["wine"], {}))]:
        launcher._running[1] = RunningGame(
            MagicMock(), None, sandboxed=sandboxed, wine_context=context
        )
        assert not launcher.launch_companion_tool(1, wine)["success"]
        assert launcher.list_launchable_tools(1, [wine, native]) == [native]
    launcher._running[1].sandboxed = False
    assert launcher.list_launchable_tools(1, [wine, native]) == [wine, native]
    assert launcher.list_launchable_tools(2, [native]) == []


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX-only")
def test_companion_natural_exit_only_closes_own_wine_tools():
    import signal
    from core.launcher import ToolProcess

    launcher = Launcher()
    callback = MagicMock()
    wine, native, other = MagicMock(), MagicMock(), MagicMock()
    wine.pid, native.pid, other.pid = 200001, 200002, 200003
    launcher._tools[1] = {
        1: ToolProcess(wine, "wine"),
        2: ToolProcess(native, "native"),
    }
    launcher._tools[2] = {1: ToolProcess(other, "wine")}
    threads = []
    with (
        patch("os.path.exists", return_value=True),
        patch("os.access", return_value=True),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread") as thread,
        patch("os.killpg") as killpg,
    ):
        thread.side_effect = lambda **kwargs: (
            threads.append(kwargs["target"]) or MagicMock()
        )
        popen.return_value.poll.return_value = 0
        launcher.launch("/game.sh", game_id=1, on_exit_callback=callback)
        killpg.side_effect = lambda pid, sig: (
            (_ for _ in ()).throw(ProcessLookupError()) if sig == 0 else None
        )
        threads[0]()
        killpg.assert_any_call(wine.pid, signal.SIGTERM)
        assert all(
            call.args[0] not in (native.pid, other.pid)
            for call in killpg.call_args_list
        )
    assert 1 not in launcher._running
    assert 1 not in launcher._tools
    assert 2 in launcher._tools
    callback.assert_called_once()
    assert callback.call_args.args[1] is True


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX-only")
@pytest.mark.parametrize("pid", [MagicMock(), None, True, False, -1, 0, 1])
def test_companion_cleanup_rejects_unsafe_process_groups(pid):
    from core.launcher import ToolProcess

    proc = MagicMock()
    proc.pid = pid
    with patch("os.killpg") as killpg, patch("threading.Thread") as thread:
        assert not Launcher._tool_group_alive(proc)
        Launcher._close_tool_processes([ToolProcess(proc, "wine")])
        killpg.assert_not_called()
        thread.assert_not_called()


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX-only")
def test_companion_cleanup_rejects_own_process_group():
    import os
    from core.launcher import ToolProcess

    proc = MagicMock()
    proc.pid = os.getpgrp()
    with patch("os.killpg") as killpg:
        Launcher._close_tool_processes([ToolProcess(proc, "wine")])
        killpg.assert_not_called()


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX-only")
def test_companion_shutdown_does_not_signal_processes():
    from core.launcher import ToolProcess

    launcher = Launcher()
    launcher._tools[1] = {1: ToolProcess(MagicMock(), "wine")}
    with patch("os.killpg") as killpg:
        launcher.shutdown()
        killpg.assert_not_called()
    assert launcher._tools == {}


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX-only")
def test_companion_stop_closes_only_own_wine_groups():
    import signal
    from core.launcher import ToolProcess

    launcher = Launcher()
    game_proc = MagicMock(pid=200100)
    wine = MagicMock(pid=200101)
    native = MagicMock(pid=200102)
    command = MagicMock(pid=200103)
    other = MagicMock(pid=200104)
    launcher._running[1] = RunningGame(game_proc, None)
    launcher._tools[1] = {
        1: ToolProcess(wine, "wine"),
        2: ToolProcess(native, "native"),
        3: ToolProcess(command, "command"),
    }
    launcher._tools[2] = {1: ToolProcess(other, "wine")}
    threads = []
    with (
        patch("os.killpg") as killpg,
        patch("threading.Thread") as thread,
        patch("time.sleep"),
    ):
        thread.side_effect = lambda **kwargs: (
            threads.append(kwargs["target"]) or MagicMock()
        )
        assert launcher.stop(1)["success"]
        killpg.assert_any_call(wine.pid, signal.SIGTERM)
        threads[0]()
        killpg.assert_any_call(wine.pid, signal.SIGKILL)
        assert all(
            call.args[0] not in (native.pid, command.pid, other.pid)
            for call in killpg.call_args_list
        )
    assert 1 not in launcher._tools
    assert 2 in launcher._tools


def test_companion_missing_executable_preserves_game():
    from core.database import CompanionTool

    launcher = Launcher()
    launcher._running[1] = RunningGame(MagicMock(), None, game_exe="/game.exe")
    tool = CompanionTool(
        id=1,
        name="Missing helper",
        kind="native",
        path="/missing",
        arguments="",
        show_on_all_games=True,
        sort_order=0,
    )
    with (
        patch("os.path.isfile", return_value=False),
        patch("subprocess.Popen") as popen,
    ):
        result = launcher.launch_companion_tool(1, tool)
        assert "Missing helper" in result["error"] and "not found" in result["error"]
        popen.assert_not_called()
    assert launcher.get_running_games() == [1]


def test_companion_sandbox_launch_has_no_wine_context(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "core.launcher.game_sandbox.prepare_sandbox_home",
        lambda _: str(tmp_path / "home"),
    )
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda: {"status": "ready", "path": "bwrap"},
    )
    with (
        patch("os.path.exists", return_value=True),
        patch("os.path.isdir", return_value=False),
        patch("os.makedirs"),
        patch("subprocess.Popen"),
        patch("threading.Thread"),
    ):
        launcher = Launcher()
        assert launcher.launch(
            "/games/game.exe",
            game_id=1,
            sandbox_enabled=True,
            launch_mode="wine_proton",
            custom_prefix="/prefix",
        )["success"]
        assert launcher._running[1].wine_context is None


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX home expansion")
def test_launch_expands_home_in_executable_path(monkeypatch, tmp_path):
    home = tmp_path / "home"
    script = home / "Games" / "run.sh"
    script.parent.mkdir(parents=True)
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    with (
        patch("core.launcher.get_setting", return_value="false"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = Launcher().launch("~/Games/run.sh")
    assert result["success"], result
    assert popen.call_args.args[0] == [str(script)]


@pytest.mark.parametrize(
    "other_kill_info",
    [
        None,
        ("/usr/bin/wineserver", {"WINEPREFIX": "/prefix/pfx"}),
    ],
)
def test_stop_skips_wineserver_for_equivalent_prefixes(monkeypatch, other_kill_info):
    import signal

    launcher = Launcher()
    launcher._running[1] = RunningGame(
        MagicMock(pid=123),
        ("/usr/bin/wineserver", {"WINEPREFIX": "/prefix-link/pfx"}),
        prefix="/prefix",
    )
    launcher._running[2] = RunningGame(
        MagicMock(pid=456), other_kill_info, prefix="/prefix"
    )
    killpg = MagicMock()
    monkeypatch.setattr("os.killpg", killpg, raising=False)
    with patch("subprocess.run") as run, patch("threading.Thread"):
        assert launcher.stop(1)["success"]
    run.assert_not_called()
    killpg.assert_called_with(123, signal.SIGTERM)


def test_windows_rejects_linux_launch_mode_before_sandbox_probe(monkeypatch):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    with (
        patch("os.path.exists", return_value=True),
        patch(
            "core.launcher.game_sandbox.get_sandbox_status",
            return_value={"status": "missing", "reason": "Sandboxie is unavailable"},
        ),
        patch("subprocess.Popen") as popen,
    ):
        result = Launcher().launch(
            r"C:\Games\game.exe",
            launch_mode="wine_proton",
            sandbox_enabled=True,
            game_id=1,
        )
    assert result["code"] == "unsupported_platform"
    popen.assert_not_called()

    # A Linux path imported from another host may no longer exist on Windows;
    # the mode error still wins so the user knows what to change.
    with patch("os.path.exists", return_value=False):
        missing = Launcher().launch(
            "/games/game.sh", launch_mode="wine_proton", game_id=1
        )
    assert missing["code"] == "unsupported_platform"


def test_cheat_engine_is_not_started_after_the_game_exits(monkeypatch, tmp_path):
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    ce_dir = tmp_path / "ce"
    ce_dir.mkdir()
    (ce_dir / "lunarengine-x86_64.exe").write_bytes(b"MZ")
    game_proc = MagicMock(pid=111)
    game_proc.poll.return_value = None
    ce_proc = MagicMock(pid=222)
    popen_calls: list[list[str]] = []
    real_exists = os.path.exists
    ce_exe = str(ce_dir / "lunarengine-x86_64.exe")

    def exists(path):
        if str(path) in ("/games/game.exe", ce_exe):
            return True
        return real_exists(path)

    def fake_popen(cmd, **_kwargs):
        popen_calls.append([str(part) for part in cmd])
        return game_proc if len(popen_calls) == 1 else ce_proc

    threads: list[object] = []

    def fake_thread(*, target, daemon):
        assert daemon is True
        threads.append(target)
        return MagicMock()

    with (
        patch("os.path.exists", side_effect=exists),
        patch("os.access", return_value=True),
        patch("core.launcher.get_cheat_engine_dir", return_value=str(ce_dir)),
        patch(
            "core.launcher.get_setting",
            side_effect=lambda key: "false" if key == "enable_logging" else "",
        ),
        patch("subprocess.Popen", side_effect=fake_popen),
        patch("threading.Thread", side_effect=fake_thread),
    ):
        launcher = Launcher()
        assert launcher.launch("/games/game.exe", auto_inject_ce=True, game_id=7)[
            "success"
        ]
        # The game exits and leaves the running registry before the delayed
        # Cheat Engine injection runs.
        game_proc.poll.return_value = 0
        with launcher._running_lock:
            del launcher._running[7]
        with patch("core.launcher.time.sleep", lambda _seconds: None):
            threads[0]()

    assert len(popen_calls) == 1


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX symlinks and realpath")
@pytest.mark.parametrize("proton", [False, True])
def test_stop_finds_wineserver_beside_a_symlinked_runner(monkeypatch, tmp_path, proton):
    import signal

    if proton:
        real_dir = tmp_path / "GE-Proton"
        real_dir.mkdir()
        runner = real_dir / "proton"
        server_dir = real_dir / "files" / "bin"
    else:
        real_dir = tmp_path / "wine" / "bin"
        real_dir.mkdir(parents=True)
        runner = real_dir / "wine"
        server_dir = real_dir
    runner.write_text("#!/bin/sh\n")
    runner.chmod(0o755)
    server_dir.mkdir(parents=True, exist_ok=True)
    wineserver = server_dir / "wineserver"
    wineserver.write_text("#!/bin/sh\n")
    wineserver.chmod(0o755)
    link_dir = tmp_path / "local-bin"
    link_dir.mkdir()
    link = link_dir / runner.name
    link.symlink_to(runner)
    game = tmp_path / "game.exe"
    game.write_bytes(b"MZ")

    with (
        patch("os.path.isdir", return_value=False),
        patch("os.makedirs"),
        patch("core.launcher.host_which", return_value=None),
        patch(
            "core.launcher.get_setting",
            side_effect=lambda key: "false" if key == "enable_logging" else "",
        ),
        patch("subprocess.Popen", return_value=MagicMock(pid=321)),
        patch("threading.Thread"),
    ):
        launcher = Launcher()
        assert launcher.launch(
            str(game),
            proton_version=str(link),
            custom_prefix=str(tmp_path / "prefix"),
            launch_mode="wine_proton",
            game_id=1,
        )["success"]
        kill_info = launcher._running[1].kill_info
        assert kill_info is not None
        assert kill_info[0] == str(wineserver)

        killpg = MagicMock()
        monkeypatch.setattr("os.killpg", killpg)
        with patch("subprocess.run") as run, patch("threading.Thread"):
            assert launcher.stop(1)["success"]
        assert run.call_args.args[0] == [str(wineserver), "-k"]
        killpg.assert_called_with(321, signal.SIGTERM)


@pytest.mark.skipif(
    sys.platform == "win32", reason="umu and Wine launches run only on Linux hosts"
)
def test_umu_refusals_and_wrapped_command(monkeypatch, tmp_path):
    import core.umu as umu

    exe = tmp_path / "game.exe"
    exe.touch()
    runner = "/fake/proton"
    monkeypatch.setattr(umu, "locate_umu", lambda: ("", ""))
    assert Launcher().launch(str(exe), proton_version=runner)["code"] == "umu_missing"
    monkeypatch.setattr(umu, "locate_umu", lambda: ("/host/umu-run", "system"))
    monkeypatch.setattr(umu, "runtime_status", lambda _: {"ready": False})
    assert (
        Launcher().launch(str(exe), proton_version=runner)["code"]
        == "umu_runtime_missing"
    )
    monkeypatch.setattr(umu, "runtime_status", lambda _: {"ready": True})
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        result = Launcher().launch(
            str(exe), "gamemoderun %command%", proton_version=runner, game_id=7
        )
    assert result["success"]
    assert popen.call_args.args[0] == [
        "gamemoderun",
        "python3",
        "/umu/umu-run-wlib",
        str(exe),
    ]
    assert popen.call_args.kwargs["env"]["GAMEID"] == "umu-wlib7"


@pytest.mark.skipif(
    sys.platform == "win32", reason="umu and Wine launches run only on Linux hosts"
)
def test_umu_launch_ignores_umu_folders_path_but_wine_keeps_it(
    monkeypatch, tmp_path, capsys
):
    from core import host_platform

    monkeypatch.setattr(host_platform, "is_flatpak", lambda: False)
    monkeypatch.delenv("UMU_FOLDERS_PATH", raising=False)
    exe = tmp_path / "game.exe"
    exe.touch()
    args = "UMU_FOLDERS_PATH=/x DXVK_HUD=1 %command%"

    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        result = Launcher().launch(
            str(exe), args, proton_version="/fake/proton", game_id=7
        )
    assert result["success"]
    proton_env = popen.call_args.kwargs["env"]
    assert "UMU_FOLDERS_PATH" not in proton_env
    assert proton_env["DXVK_HUD"] == "1"
    assert "Ignoring UMU_FOLDERS_PATH=/x for umu launch" in capsys.readouterr().out

    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        result = Launcher().launch(
            str(exe), args, proton_version="/usr/bin/wine", game_id=8
        )
    assert result["success"]
    wine_env = popen.call_args.kwargs["env"]
    assert wine_env["UMU_FOLDERS_PATH"] == "/x"
    assert wine_env["DXVK_HUD"] == "1"


@pytest.mark.skipif(
    sys.platform == "win32", reason="umu and Wine launches run only on Linux hosts"
)
def test_umu_refuses_shared_prefix_and_allows_different_prefix(tmp_path):
    exe = tmp_path / "game.exe"
    exe.touch()
    with patch("subprocess.Popen"), patch("threading.Thread"):
        launcher = Launcher()
        assert launcher.launch(
            str(exe), proton_version="/fake/proton", game_id=1, game_title="First"
        )["success"]
        blocked = launcher.launch(str(exe), proton_version="/fake/proton", game_id=2)
        assert blocked["code"] == "prefix_in_use" and "First" in blocked["error"]
        assert launcher.launch(
            str(exe),
            proton_version="/fake/proton",
            game_id=2,
            custom_prefix=str(tmp_path / "other"),
        )["success"]


@pytest.mark.skipif(
    sys.platform == "win32", reason="umu and Wine launches run only on Linux hosts"
)
def test_umu_cheat_engine_joins_and_sandbox_skips(tmp_path, monkeypatch):
    game_dir = tmp_path / "game"
    game_dir.mkdir()
    exe = game_dir / "game.exe"
    exe.touch()
    ce = tmp_path / "ce"
    ce.mkdir()
    (ce / "lunarengine-x86_64.exe").touch()
    monkeypatch.setattr("core.launcher.get_cheat_engine_dir", lambda: str(ce))
    monkeypatch.setattr("core.launcher.time.sleep", lambda _: None)
    threads = []
    monkeypatch.setattr(
        "threading.Thread",
        lambda *, target, daemon: threads.append(target) or MagicMock(),
    )
    calls = []

    def popen(command, **kwargs):
        calls.append((command, kwargs))
        return MagicMock(pid=111, poll=MagicMock(return_value=None))

    monkeypatch.setattr("subprocess.Popen", popen)
    launcher = Launcher()
    assert launcher.launch(
        str(exe), proton_version="/fake/proton", auto_inject_ce=True, game_id=7
    )["success"]
    threads[0]()
    assert calls[1][0] == [
        "python3",
        "/umu/umu-run-wlib",
        str(ce / "lunarengine-x86_64.exe"),
    ]
    assert calls[1][1]["env"]["GAMEID"] == "umu-wlib7"
    assert calls[1][1]["env"]["UMU_CONTAINER_NSENTER"] == "1"
    calls.clear()
    threads.clear()
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda: {"status": "ready", "path": "bwrap"},
    )
    monkeypatch.setattr(
        "core.launcher.game_sandbox.build_bwrap_argv",
        lambda command, **kwargs: ["bwrap", *command],
    )
    # The fake bwrap never writes the start marker, and time.sleep is a no-op
    # here: the real wait would spin for 5 s and record millions of poll calls.
    monkeypatch.setattr("core.launcher._sandbox_start_failure", lambda *_a, **_k: None)
    result = Launcher().launch(
        str(exe),
        proton_version="/fake/proton",
        custom_prefix=str(tmp_path / "sandbox-prefix"),
        auto_inject_ce=True,
        game_id=8,
        sandbox_enabled=True,
    )
    assert result["success"] and "Cheat Engine" in result["notice"]
    assert len(calls) == 1 and len(threads) == 1


def test_network_block_refuses_unavailable_and_windows_without_sandbox(monkeypatch):
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda **kwargs: {
            "status": "missing",
            "reason": "missing bwrap",
            "path": "",
            "version": "",
        },
    )
    with patch("os.path.exists", return_value=True), patch("subprocess.Popen") as popen:
        result = Launcher().launch("/game/game", block_network=True)
        assert result["code"] == "network_block_unavailable"
        assert "missing bwrap" in result["error"]
        popen.assert_not_called()
        monkeypatch.setattr("core.launcher.is_windows", lambda: True)
        assert (
            Launcher().launch("C:/game/game.exe", block_network=True)["code"]
            == "network_block_needs_sandbox"
        )


def test_network_block_wraps_unsandboxed_game(monkeypatch):
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda **kwargs: {
            "status": "ready",
            "reason": "",
            "path": "/usr/bin/bwrap",
            "version": "",
        },
    )
    monkeypatch.setattr("core.launcher.host_x11_sockets", lambda: ("X0",))
    with (
        patch("os.path.exists", return_value=True),
        patch("os.access", return_value=True),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = Launcher().launch(
            "/games/game.sh", launch_mode="native", block_network=True
        )
    assert result["success"]
    assert popen.call_args.args[0] == [
        "/usr/bin/bwrap",
        "--unshare-user",
        "--unshare-net",
        "--dev-bind",
        "/",
        "/",
        "--tmpfs",
        "/tmp/.X11-unix",
        "--ro-bind-try",
        "/tmp/.X11-unix/X0",
        "/tmp/.X11-unix/X0",
        "--chdir",
        "/games",
        "--",
        "/games/game.sh",
    ]


def test_offline_proton_requires_local_build(monkeypatch):
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda **kwargs: {
            "status": "ready",
            "reason": "",
            "path": "/usr/bin/bwrap",
            "version": "",
        },
    )
    monkeypatch.setattr(
        "core.umu.resolve_codename", MagicMock(side_effect=ValueError("No build"))
    )
    with (
        patch("os.path.exists", return_value=True),
        patch("os.makedirs"),
        patch("subprocess.Popen") as popen,
    ):
        result = Launcher().launch(
            "/games/game.exe", proton_version="GE-Proton", block_network=True
        )
    assert result["code"] == "proton_missing_offline"
    popen.assert_not_called()


def test_browser_ignores_network_preference(monkeypatch):
    probe = MagicMock()
    monkeypatch.setattr("core.launcher.game_sandbox.get_sandbox_status", probe)
    with (
        patch("os.path.exists", return_value=True),
        patch("subprocess.Popen"),
        patch("threading.Thread"),
    ):
        assert Launcher().launch(
            "/tmp/game.html", game_id=1, block_network=True, html_player="browser"
        )["success"]
    probe.assert_not_called()


def test_offline_proton_uses_local_build(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda **kwargs: {
            "status": "ready",
            "reason": "",
            "path": "/usr/bin/bwrap",
            "version": "",
        },
    )
    runner = tmp_path / "GE-Proton-11"
    runner.mkdir()
    monkeypatch.setattr("core.umu.resolve_codename", lambda name: str(runner))
    with (
        patch("os.path.exists", return_value=True),
        patch("os.makedirs"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = Launcher().launch(
            "/games/game.exe", proton_version="GE-Proton", block_network=True
        )
    assert result["success"]
    assert popen.call_args.kwargs["env"]["PROTONPATH"] == str(runner)
    assert popen.call_args.kwargs["env"]["UMU_RUNTIME_UPDATE"] == "0"


@pytest.mark.skipif(
    sys.platform == "win32", reason="umu and Wine launches run only on Linux hosts"
)
def test_offline_wine_preserves_context_and_kill_info(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda **kwargs: {
            "status": "ready",
            "reason": "",
            "path": "bwrap",
            "version": "",
        },
    )
    wine = tmp_path / "wine"
    wine.write_text("#!/bin/sh\n")
    wine.chmod(0o755)
    wineserver = tmp_path / "wineserver"
    wineserver.write_text("#!/bin/sh\n")
    wineserver.chmod(0o755)
    exe = tmp_path / "game.exe"
    exe.write_bytes(b"MZ")
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        launcher = Launcher()
        result = launcher.launch(
            str(exe),
            proton_version=str(wine),
            custom_prefix=str(tmp_path / "prefix"),
            launch_mode="wine_proton",
            game_id=1,
            block_network=True,
        )
    assert result["success"], result
    assert popen.call_args.args[0][:3] == ["bwrap", "--unshare-user", "--unshare-net"]
    assert launcher._running[1].wine_context is not None
    assert launcher._running[1].kill_info is not None


def test_offline_sandbox_adds_network_namespace(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda **kwargs: {
            "status": "ready",
            "reason": "",
            "path": "bwrap",
            "version": "",
        },
    )
    monkeypatch.setattr(
        "core.launcher.game_sandbox.prepare_sandbox_home",
        lambda _: str(tmp_path / "home"),
    )
    with (
        patch("os.path.exists", return_value=True),
        patch("os.access", return_value=True),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = Launcher().launch(
            "/games/game.sh",
            launch_mode="native",
            game_id=1,
            sandbox_enabled=True,
            block_network=True,
        )
    assert result["success"], result
    assert "--unshare-net" in popen.call_args.args[0]
    assert "--unshare-pid" in popen.call_args.args[0]


def test_performance_tool_wrapping_order_and_existing_user_wrapper():
    from core.launcher import wrap_performance_tools

    assert wrap_performance_tools(
        ["game", "-windowed"],
        ["/bin/gamemoderun", "/bin/mangohud"],
        ["%command%", "-windowed"],
    ) == ["/bin/gamemoderun", "/bin/mangohud", "game", "-windowed"]
    assert wrap_performance_tools(
        ["gamemoderun", "game"],
        ["/bin/gamemoderun", "/bin/mangohud"],
        ["gamemoderun", "%command%"],
    ) == ["/bin/mangohud", "gamemoderun", "game"]


def test_game_using_prefix_normalizes_compat_pfx(tmp_path):
    from core.launcher import Launcher, RunningGame

    launcher = Launcher()
    launcher._running[1] = RunningGame(
        None, None, prefix=str(tmp_path), title="Example"
    )
    assert launcher.game_using_prefix(str(tmp_path / "pfx")) == "Example"
    assert launcher.game_using_prefix(str(tmp_path / "other")) is None


@pytest.mark.parametrize(
    "mode,args,expected",
    [
        (
            "native",
            "",
            ["/usr/bin/gamemoderun", "/usr/bin/mangohud", "/opt/game/game.sh"],
        ),
        (
            "custom",
            "PROTON_LOG=1 %command% -windowed",
            [
                "/usr/bin/gamemoderun",
                "/usr/bin/mangohud",
                "/opt/game/game.sh",
                "-windowed",
            ],
        ),
    ],
)
def test_performance_tools_wrap_launch(mode, args, expected):
    with (
        patch("os.path.exists", return_value=True),
        patch("os.access", return_value=True),
        patch("core.launcher.host_which", side_effect=lambda name: f"/usr/bin/{name}"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = Launcher().launch(
            "/opt/game/game.sh", args, launch_mode=mode, gamemode=True, mangohud=True
        )
    assert result["success"]
    assert popen.call_args.args[0] == expected


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="GameMode, MangoHud and Wine launches run only on Linux hosts",
)
def test_missing_performance_tool_logged(tmp_path, monkeypatch):
    game = tmp_path / "game.sh"
    game.write_text("#!/bin/sh\n")
    game.chmod(0o755)
    monkeypatch.setattr("core.launcher.host_which", lambda name: None)
    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: "true" if key == "enable_logging" else "",
    )
    with patch("subprocess.Popen"), patch("threading.Thread"):
        assert Launcher().launch(str(game), gamemode=True)["success"]
    assert "GameMode skipped: not installed" in (tmp_path / "game_wlib.log").read_text()


@pytest.mark.skipif(
    sys.platform == "win32", reason="The bwrap sandbox runs only on Linux hosts"
)
def test_sandboxed_launch_passes_host_x11_sockets(tmp_path, monkeypatch):
    game = tmp_path / "game.sh"
    game.write_text("#!/bin/sh\n")
    game.chmod(0o755)
    seen = {}

    def build(cmd, **kwargs):
        seen.update(kwargs)
        return ["bwrap", *cmd]

    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda: {"status": "ready", "path": "bwrap"},
    )
    monkeypatch.setattr("core.launcher.game_sandbox.build_bwrap_argv", build)
    monkeypatch.setattr("core.launcher._spawn_sandbox_process", lambda start: start())
    monkeypatch.setattr(
        "core.launcher.game_sandbox.check_writable_mounts", lambda *args: None
    )
    monkeypatch.setattr("core.launcher.host_x11_sockets", lambda: ("X0", "X1"))
    with patch("subprocess.Popen"), patch("threading.Thread"):
        assert Launcher().launch(str(game), game_id=1, sandbox_enabled=True)["success"]
    assert seen["x11_sockets"] == ("X0", "X1")


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="GameMode, MangoHud and Wine launches run only on Linux hosts",
)
def test_sandbox_performance_tools_and_browser(tmp_path, monkeypatch):
    game = tmp_path / "game.sh"
    game.write_text("#!/bin/sh\n")
    game.chmod(0o755)
    monkeypatch.setattr("core.launcher.host_which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda: {"status": "ready", "path": "bwrap"},
    )
    monkeypatch.setattr(
        "core.launcher.game_sandbox.build_bwrap_argv",
        lambda cmd, **kwargs: ["bwrap", *cmd],
    )
    monkeypatch.setattr("core.launcher._spawn_sandbox_process", lambda start: start())
    monkeypatch.setattr(
        "core.launcher.game_sandbox.check_writable_mounts", lambda *args: None
    )
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        assert Launcher().launch(
            str(game), game_id=1, sandbox_enabled=True, gamemode=True, mangohud=True
        )["success"]
        assert popen.call_args.args[0] == ["bwrap", "/usr/bin/mangohud", str(game)]
        html = tmp_path / "game.html"
        html.touch()
        assert Launcher().launch(
            str(html), gamemode=True, mangohud=True, html_player="browser"
        )["success"]
        assert popen.call_args.args[0][0] == "xdg-open"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="GameMode, MangoHud and Wine launches run only on Linux hosts",
)
@pytest.mark.parametrize("runner", ["/usr/bin/wine", "/fake/proton"])
def test_performance_tools_wrap_wine_and_proton(tmp_path, monkeypatch, runner):
    exe = tmp_path / "game.exe"
    exe.touch()
    monkeypatch.setattr("core.umu.resolve_runner", lambda _: runner)
    monkeypatch.setattr("core.launcher.host_which", lambda name: f"/usr/bin/{name}")
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        launcher = Launcher()
        result = launcher.launch(
            str(exe),
            proton_version=runner,
            custom_prefix=str(tmp_path / "prefix"),
            game_id=42,
            gamemode=True,
            mangohud=True,
        )
    assert result["success"]
    command = popen.call_args.args[0]
    assert command[:2] == ["/usr/bin/gamemoderun", "/usr/bin/mangohud"]
    assert command[2] == ("python3" if "proton" in runner else runner)
    entry = launcher._running[42]
    assert entry.wine_context is not None
    assert "gamemoderun" not in " ".join(entry.wine_context.command)
    assert "mangohud" not in " ".join(entry.wine_context.command)
    if entry.kill_info:
        assert "gamemoderun" not in entry.kill_info[0]
        assert "mangohud" not in entry.kill_info[0]


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="GameMode, MangoHud and Wine launches run only on Linux hosts",
)
def test_performance_tools_wrap_rpgmaker_runner(tmp_path, monkeypatch, capsys):
    exe = tmp_path / "game.exe"
    exe.touch()
    runner = tmp_path / "rpgmaker-linux"
    runner.touch()
    runner.chmod(0o755)
    monkeypatch.setattr("core.launcher.host_which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: str(runner) if key == "rpgmaker_linux_runner_path" else "",
    )
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        result = Launcher().launch(
            str(exe), launch_mode="rpgmaker_linux", gamemode=True, mangohud=True
        )
    assert result["success"]
    assert popen.call_args.args[0][:2] == ["/usr/bin/gamemoderun", str(runner)]
    assert "/usr/bin/mangohud" not in popen.call_args.args[0]
    assert "MangoHud skipped: NW.js hangs with it" in capsys.readouterr().out


@pytest.mark.skipif(sys.platform == "win32", reason="bwrap runs only on Linux hosts")
def test_sandboxed_runner_symlink_runs_real_path(monkeypatch, tmp_path):
    from core import game_sandbox

    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    runner_dir = tmp_path / "nwjs" / "packagefiles"
    runner_dir.mkdir(parents=True)
    runner = runner_dir / "start.sh"
    runner.write_text("#!/bin/sh\n")
    runner.chmod(0o755)
    link = home / ".local" / "bin" / "rpgmaker-linux"
    link.symlink_to(runner)
    game = tmp_path / "games" / "Game.exe"
    game.parent.mkdir()
    game.touch()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: str(link) if key == "rpgmaker_linux_runner_path" else "",
    )
    monkeypatch.setattr(
        game_sandbox,
        "get_sandbox_status",
        lambda: {"status": "ready", "path": "/usr/bin/bwrap"},
    )
    monkeypatch.setattr(game_sandbox, "runner_overlay_supported", lambda _b, _r: True)
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        result = Launcher().launch(
            str(game), game_id=33, sandbox_enabled=True, launch_mode="rpgmaker_linux"
        )
    assert result["success"], result
    argv = popen.call_args.args[0]
    assert argv[-3:] == [str(runner), "--gamepath", str(game.parent)]
    assert str(link) not in argv
    quads = [argv[i : i + 4] for i in range(len(argv) - 3)]
    folder = str(tmp_path / "nwjs")
    assert ["--overlay-src", folder, "--tmp-overlay", folder] in quads


@pytest.mark.skipif(sys.platform == "win32", reason="bwrap runs only on Linux hosts")
@pytest.mark.parametrize("overlay", [True, False])
def test_sandboxed_rpgmaker_runner_mounts_runner_root(monkeypatch, tmp_path, overlay):
    from core import game_sandbox

    home = tmp_path / "home"
    home.mkdir()
    runner_root = tmp_path / "nwjs"
    pkg_dir = runner_root / "packagefiles"
    pkg_dir.mkdir(parents=True)
    runner = pkg_dir / "nwjsstart-cicpoffs.sh"
    runner.write_text("#!/bin/sh\n")
    runner.chmod(0o755)
    version = runner_root / "nwjs" / "0.86.0"
    version.mkdir(parents=True)
    (version / "nw").write_text("binary")
    (version / "package.json").write_text("{}")
    (version / "www").symlink_to("/games/old/www")
    game = tmp_path / "games" / "Game.exe"
    game.parent.mkdir()
    game.touch()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: str(runner) if key == "rpgmaker_linux_runner_path" else "",
    )
    monkeypatch.setattr(
        game_sandbox,
        "get_sandbox_status",
        lambda: {"status": "ready", "path": "/usr/bin/bwrap"},
    )
    monkeypatch.setattr(
        game_sandbox, "runner_overlay_supported", lambda _b, _r: overlay
    )
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        result = Launcher().launch(
            str(game), game_id=34, sandbox_enabled=True, launch_mode="rpgmaker_linux"
        )
    assert result["success"], result
    argv = popen.call_args.args[0]
    triples = [argv[i : i + 3] for i in range(len(argv) - 2)]
    quads = [argv[i : i + 4] for i in range(len(argv) - 3)]
    pairs = [argv[i : i + 2] for i in range(len(argv) - 1)]
    root = str(runner_root)
    if overlay:
        assert ["--overlay-src", root, "--tmp-overlay", root] in quads
        assert ["--ro-bind", root, root] not in triples
    else:
        assert ["--ro-bind", root, root] in triples
        assert ["--tmpfs", str(version)] in pairs
        assert ["--ro-bind", str(version / "nw"), str(version / "nw")] in triples
        assert str(version / "www") not in argv
        assert str(version / "package.json") not in argv


@pytest.mark.skipif(sys.platform == "win32", reason="bwrap runs only on Linux hosts")
def test_unsandboxed_rpgmaker_runner_argv_unchanged(monkeypatch, tmp_path):
    from core import game_sandbox

    runner_root = tmp_path / "nwjs"
    pkg_dir = runner_root / "packagefiles"
    pkg_dir.mkdir(parents=True)
    runner = pkg_dir / "nwjsstart-cicpoffs.sh"
    runner.write_text("#!/bin/sh\n")
    runner.chmod(0o755)
    game = tmp_path / "games" / "Game.exe"
    game.parent.mkdir()
    game.touch()
    probe = MagicMock()
    monkeypatch.setattr(game_sandbox, "runner_overlay_supported", probe)
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: str(runner) if key == "rpgmaker_linux_runner_path" else "",
    )
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        result = Launcher().launch(
            str(game),
            "%command% --nwjsversion 0.40.0",
            game_id=35,
            sandbox_enabled=False,
            launch_mode="rpgmaker_linux",
        )
    assert result["success"], result
    assert popen.call_args.args[0] == [
        str(runner),
        "--gamepath",
        str(game.parent),
        "--nwjsversion",
        "0.40.0",
    ]
    probe.assert_not_called()


@pytest.mark.skipif(sys.platform == "win32", reason="bwrap runs only on Linux hosts")
@pytest.mark.parametrize(
    "launch_args",
    [
        "%command% --mounttype cicpoffs",
        "--mounttype cicpoffs",
        "%command% --mounttype=cicpoffs",
    ],
)
def test_sandboxed_rpgmaker_runner_refuses_cicpoffs(monkeypatch, tmp_path, launch_args):
    from core import game_sandbox

    home = tmp_path / "home"
    home.mkdir()
    runner = tmp_path / "nwjs" / "packagefiles" / "nwjsstart-cicpoffs.sh"
    runner.parent.mkdir(parents=True)
    runner.write_text("#!/bin/sh\n")
    runner.chmod(0o755)
    game = tmp_path / "games" / "Game.exe"
    game.parent.mkdir()
    game.touch()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: str(runner) if key == "rpgmaker_linux_runner_path" else "",
    )
    monkeypatch.setattr(
        game_sandbox,
        "get_sandbox_status",
        lambda: {"status": "ready", "path": "/usr/bin/bwrap"},
    )
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        result = Launcher().launch(
            str(game),
            launch_args,
            game_id=36,
            sandbox_enabled=True,
            launch_mode="rpgmaker_linux",
        )
    assert result["success"] is False
    assert result["code"] == "rpgmaker_cicpoffs_sandbox"
    assert "cicpoffs" in str(result["error"]).lower()
    assert "sandbox" in str(result["error"]).lower()
    popen.assert_not_called()


@pytest.mark.skipif(sys.platform == "win32", reason="bwrap runs only on Linux hosts")
def test_unsandboxed_rpgmaker_runner_allows_cicpoffs(monkeypatch, tmp_path):
    runner = tmp_path / "nwjs" / "packagefiles" / "nwjsstart-cicpoffs.sh"
    runner.parent.mkdir(parents=True)
    runner.write_text("#!/bin/sh\n")
    runner.chmod(0o755)
    game = tmp_path / "games" / "Game.exe"
    game.parent.mkdir()
    game.touch()
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: str(runner) if key == "rpgmaker_linux_runner_path" else "",
    )
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        result = Launcher().launch(
            str(game),
            "%command% --mounttype cicpoffs",
            game_id=37,
            sandbox_enabled=False,
            launch_mode="rpgmaker_linux",
        )
    assert result["success"], result
    assert popen.call_args.args[0] == [
        str(runner),
        "--gamepath",
        str(game.parent),
        "--mounttype",
        "cicpoffs",
    ]


@pytest.mark.skipif(
    sys.platform == "win32", reason="RPG Maker Linux runner runs only on Linux hosts"
)
def test_performance_rpgmaker_runner_keeps_user_mangohud(tmp_path, monkeypatch):
    exe = tmp_path / "game.exe"
    exe.touch()
    runner = tmp_path / "rpgmaker-linux"
    runner.touch()
    runner.chmod(0o755)
    monkeypatch.setattr("core.launcher.host_which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: str(runner) if key == "rpgmaker_linux_runner_path" else "",
    )
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        result = Launcher().launch(
            str(exe), "mangohud %command%", launch_mode="rpgmaker_linux", mangohud=True
        )
    assert result["success"]
    cmd = popen.call_args.args[0]
    assert cmd[:2] == ["mangohud", str(runner)]
    assert [os.path.basename(arg) for arg in cmd].count("mangohud") == 1


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX exec bits")
def test_performance_native_launch_keeps_mangohud(tmp_path, monkeypatch):
    game = tmp_path / "game.sh"
    game.write_text("#!/bin/sh\n")
    game.chmod(0o755)
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr("core.launcher.host_which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr("core.launcher.get_setting", lambda key: "")
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        result = Launcher().launch(str(game), launch_mode="native", mangohud=True)
    assert result["success"], result
    assert popen.call_args.args[0][0] == "/usr/bin/mangohud"


@pytest.mark.skipif(sys.platform == "win32", reason="bwrap runs only on Linux hosts")
@pytest.mark.parametrize(
    "args, setting, expected",
    [
        ("", True, True),
        ("mangohud %command%", False, True),
        ("MANGOHUD=1 %command%", False, True),
        ("", False, False),
    ],
)
def test_sandboxed_mangohud_binds(monkeypatch, tmp_path, args, setting, expected):
    from core import game_sandbox

    home = tmp_path / "home"
    home.mkdir()
    game = tmp_path / "games" / "game.sh"
    game.parent.mkdir()
    game.write_text("#!/bin/sh\n")
    game.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("MANGOHUD", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("HOST_XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr("core.launcher.host_which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr("core.launcher.get_setting", lambda key: "")
    monkeypatch.setattr(
        game_sandbox,
        "get_sandbox_status",
        lambda: {"status": "ready", "path": "/usr/bin/bwrap"},
    )
    seen: list[object] = []
    real = game_sandbox.build_bwrap_argv

    def capture(*a, **kw):
        seen.append(kw.get("mangohud"))
        return real(*a, **kw)

    monkeypatch.setattr(game_sandbox, "build_bwrap_argv", capture)
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        result = Launcher().launch(
            str(game),
            args,
            game_id=31,
            sandbox_enabled=True,
            launch_mode="native",
            mangohud=setting,
        )
    assert result["success"], result
    argv = popen.call_args.args[0]
    triples = [argv[i : i + 3] for i in range(len(argv) - 2)]
    bind = ["--ro-bind-try", "/sys/class/drm", "/sys/class/drm"]
    if expected:
        assert seen and seen[0]
        assert bind in triples
        assert [
            "--ro-bind-try",
            os.path.realpath(home / ".config" / "MangoHud"),
            str(home / ".config" / "MangoHud"),
        ] in triples
    else:
        assert seen == [None]
        assert not any(arg.startswith("/sys/class") for arg in argv)


def test_companion_tool_does_not_inherit_performance_wrappers(tmp_path, monkeypatch):
    from core.database import CompanionTool

    game = tmp_path / "game.exe"
    game.touch()
    tool_path = tmp_path / "tool.exe"
    tool_path.touch()
    monkeypatch.setattr("core.umu.resolve_runner", lambda _: "/usr/bin/wine")
    monkeypatch.setattr("core.launcher.host_which", lambda name: f"/usr/bin/{name}")
    tool = CompanionTool(
        id=1,
        name="Helper",
        kind="wine",
        path=str(tool_path),
        arguments="",
        show_on_all_games=True,
        sort_order=0,
    )
    launcher = Launcher()
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        assert launcher.launch(
            str(game),
            proton_version="/usr/bin/wine",
            custom_prefix=str(tmp_path / "prefix"),
            game_id=42,
            gamemode=True,
            mangohud=True,
        )["success"]
        assert popen.call_args.args[0][:2] == [
            "/usr/bin/gamemoderun",
            "/usr/bin/mangohud",
        ]
        assert launcher.launch_companion_tool(42, tool)["success"]
        assert popen.call_args.args[0] == ["/usr/bin/wine", str(tool_path)]


def test_windows_launch_skips_performance_tools(monkeypatch):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    with (
        patch("os.path.exists", return_value=True),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        assert Launcher().launch(r"C:\games\game.exe", gamemode=True, mangohud=True)[
            "success"
        ]
        assert popen.call_args.args[0] == [r"C:\games\game.exe"]


@pytest.mark.skipif(os.name == "nt", reason="symlinks need Linux")
def test_debug_log_never_writes_through_a_planted_symlink(tmp_path):
    from core.launcher import _open_debug_log

    victim = tmp_path / "victim"
    victim.write_text("keep")
    link = tmp_path / "game_wlib.log"
    link.symlink_to(victim)

    with pytest.raises(OSError):
        _ = _open_debug_log(str(link))
    assert victim.read_text() == "keep"

    plain = tmp_path / "other_wlib.log"
    plain.write_text("old")
    with _open_debug_log(str(plain)) as log:
        _ = log.write("new")
    assert plain.read_text() == "new"


@pytest.mark.skipif(os.name == "nt", reason="Wine prefixes are Linux-only")
@pytest.mark.parametrize(
    ("sandboxed", "custom", "expected"),
    [
        (True, "", "sandbox/12/prefix"),
        (True, "/custom/prefix", "/custom/prefix"),
        (False, "", "/global/prefix"),
    ],
)
def test_sandboxed_wine_game_gets_its_own_prefix(
    monkeypatch, tmp_path, sandboxed, custom, expected
):
    # A shared prefix is writable inside the sandbox, so a sandboxed game must
    # not run in the one unsandboxed games use.
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr(
        "core.launcher.game_sandbox.prepare_sandbox_home",
        lambda _: str(tmp_path / "home"),
    )
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda: {"status": "ready", "path": "bwrap"},
    )
    with (
        patch("os.path.exists", return_value=True),
        patch("os.path.isdir", return_value=False),
        patch("os.makedirs"),
        patch(
            "core.launcher.get_setting",
            side_effect=lambda key: (
                "/global/prefix" if key == "wine_prefix_path" else ""
            ),
        ),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = Launcher().launch(
            "/games/Game.exe",
            custom_prefix=custom,
            game_id=12,
            sandbox_enabled=sandboxed,
            launch_mode="wine_proton",
        )
    assert result["success"], result
    prefix = popen.call_args.kwargs["env"]["WINEPREFIX"]
    if expected.startswith("/"):
        assert prefix == expected
    else:
        assert prefix == str(tmp_path / expected)


def test_network_blocked_game_cannot_share_prefix_with_networked_game():
    from core.launcher import Launcher, RunningGame

    launcher = Launcher()
    launcher._running[1] = RunningGame(None, None, prefix="/p", title="Online")
    blocked = RunningGame(None, None, prefix="/p", network_blocked=True)
    assert "Online" in (launcher._prefix_conflict_locked(blocked, 2) or "")
    plain = RunningGame(None, None, prefix="/p")
    assert launcher._prefix_conflict_locked(plain, 2) is None
    # Games another wLib process runs are checked too, and released.
    sandboxed = RunningGame(None, None, prefix="/q", sandboxed=True, title="Runner")
    assert launcher.reserve_external(3, sandboxed) is None
    assert "Runner" in (
        launcher._prefix_conflict_locked(RunningGame(None, None, prefix="/q"), 4) or ""
    )
    assert launcher.game_using_prefix("/q") == "Runner"
    launcher.release_external(3)
    assert (
        launcher._prefix_conflict_locked(RunningGame(None, None, prefix="/q"), 4)
        is None
    )
    # A runner that died without reporting its end no longer holds the prefix.
    assert launcher.reserve_external(5, sandboxed) is None
    launcher.external_alive = lambda game_id: False
    assert (
        launcher._prefix_conflict_locked(RunningGame(None, None, prefix="/q"), 4)
        is None
    )
    assert 5 not in launcher._external
    launcher.shutdown()


class _FakeJob:
    def __init__(self, active, terminated=True):
        self.active = list(active)
        self.terminated = terminated
        self.terminate_calls = 0

    def active_processes(self):
        return self.active.pop(0) if self.active else 0

    def game_process_ids(self):
        return [100] * self.active_processes()

    def stop_game(self):
        self.terminate_calls += 1
        return self.terminated


def test_windows_stop_ends_the_games_job(monkeypatch):
    launcher = Launcher()
    job = _FakeJob([])
    launcher._running[1] = RunningGame(MagicMock(pid=123), None, job=job)
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    with patch("subprocess.run") as run:
        assert launcher.stop(1)["success"] is True
        assert job.terminate_calls == 1
        run.assert_not_called()
        # A job Windows will not end falls back to taskkill on the process tree.
        job.terminated = False
        run.return_value.returncode = 0
        assert launcher.stop(1)["success"] is True
        assert run.call_args.args[0] == ["taskkill", "/T", "/F", "/PID", "123"]


@patch("os.path.exists", return_value=True)
@patch("core.launcher.get_setting", return_value="false")
def test_windows_game_runs_while_its_launcher_children_do(
    mock_get_setting, mock_exists, monkeypatch
):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    stub = MagicMock(pid=50, returncode=0)
    stub.poll.return_value = 0  # the launcher stub exits at once
    job = _FakeJob([1, 1])
    started = []

    def start_in_job(start):
        started.append(start)
        return stub, job

    monkeypatch.setattr("core.launcher._start_in_windows_job", start_in_job)
    exits = []
    launcher = Launcher()
    result = launcher.launch(
        r"C:\Games\Stub\Game.exe",
        game_id=7,
        on_exit_callback=lambda delta, final=False: exits.append(final),
    )
    assert result["success"] is True and started
    time.sleep(0.5)
    # The stub is gone, but the job still has the real game in it.
    assert launcher.get_running_games() == [7]
    deadline = time.monotonic() + 10
    while launcher.get_running_games() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert launcher.get_running_games() == []
    assert exits == [True]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows job objects")
def test_real_windows_launcher_stub_is_tracked_and_stopped(tmp_path, monkeypatch):
    import shutil

    monkeypatch.setattr("core.launcher.is_windows", lambda: True)

    system = os.environ.get("SystemRoot", r"C:\Windows")
    stub = tmp_path / "Stub Game" / "Game.exe"
    stub.parent.mkdir()
    shutil.copy(os.path.join(system, "System32", "cmd.exe"), stub)
    child = tmp_path / "wlibchild.exe"
    shutil.copy(os.path.join(system, "System32", "PING.EXE"), child)

    def child_running() -> bool:
        listing = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq wlibchild.exe"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        return "wlibchild.exe" in listing.lower()

    launcher = Launcher()
    result = launcher.launch(
        str(stub), f'/c start "" /b "{child}" -n 30 127.0.0.1', game_id=9
    )
    assert result["success"] is True
    time.sleep(3)
    try:
        assert child_running()
        assert launcher.get_running_games() == [9]
        assert launcher.stop(9)["success"] is True
        deadline = time.monotonic() + 10
        while launcher.get_running_games() and time.monotonic() < deadline:
            time.sleep(0.2)
        assert launcher.get_running_games() == []
        assert not child_running()
    finally:
        subprocess.run(
            ["taskkill", "/F", "/IM", "wlibchild.exe"], capture_output=True, check=False
        )


@pytest.mark.skipif(sys.platform != "win32", reason="Windows job objects")
def test_real_windows_browser_a_game_opened_is_not_the_game(tmp_path, monkeypatch):
    import shutil

    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    system = os.environ.get("SystemRoot", r"C:\Windows")
    stub = tmp_path / "Link Game" / "Game.exe"
    stub.parent.mkdir()
    shutil.copy(os.path.join(system, "System32", "cmd.exe"), stub)
    # Stands in for a browser the game started for a link.
    browser = tmp_path / "browser" / "msedge.exe"
    browser.parent.mkdir()
    shutil.copy(os.path.join(system, "System32", "PING.EXE"), browser)

    def _image_paths(name: str) -> str:
        return subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"(Get-Process -Name {name[:-4]} -ErrorAction SilentlyContinue).Path",
            ],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.lower()

    launcher = Launcher()
    result = launcher.launch(
        str(stub), f'/c start "" /b "{browser}" -n 30 127.0.0.1', game_id=10
    )
    assert result["success"] is True
    try:
        deadline = time.monotonic() + 10
        while launcher.get_running_games() and time.monotonic() < deadline:
            time.sleep(0.2)
        # The launcher exited and only the "browser" is left: the game is over.
        assert launcher.get_running_games() == []
        assert str(browser).lower() in _image_paths("msedge.exe")
    finally:
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"Get-Process -Name msedge -ErrorAction SilentlyContinue | Where-Object {{ $_.Path -eq '{browser}' }} | Stop-Process -Force",
            ],
            capture_output=True,
            check=False,
        )


GAMESCOPE_PIXEL = {
    "window_mode": "fullscreen",
    "output_resolution": "",
    "game_resolution": "816x624",
    "scaler": "integer",
    "filter": "nearest",
    "fps_limit": "",
    "args": [],
}
GAMESCOPE_PREFIX = [
    "/usr/bin/gamescope",
    "-f",
    "-w",
    "816",
    "-h",
    "624",
    "-S",
    "integer",
    "-F",
    "nearest",
    "--",
]


@pytest.fixture
def _gamescope_host(monkeypatch):
    monkeypatch.setattr(
        "core.launcher.gamescope_mod.in_gamescope_session", lambda: False
    )
    monkeypatch.setattr("core.launcher.display_info.screen_size", lambda: None)


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"windows": True}, "Windows"),
        ({"browser_launch": True}, "browser launch"),
        ({"flatpak_player": True}, "Flatpak web player"),
        (
            {"user_args": ["/usr/bin/gamescope", "-f", "--", "%command%"]},
            "arguments already start gamescope",
        ),
        ({}, ""),
    ],
)
def test_gamescope_skip_reasons(monkeypatch, kwargs, reason):
    from core.launcher import gamescope_skip_reason

    monkeypatch.setattr(
        "core.launcher.gamescope_mod.in_gamescope_session", lambda: False
    )
    base = {
        "windows": False,
        "browser_launch": False,
        "flatpak_player": False,
        "user_args": [],
    }
    assert gamescope_skip_reason(**{**base, **kwargs}) == reason


def test_gamescope_skip_reason_in_gamescope_session(monkeypatch):
    from core.launcher import gamescope_skip_reason

    monkeypatch.setattr(
        "core.launcher.gamescope_mod.in_gamescope_session", lambda: True
    )
    assert (
        gamescope_skip_reason(
            windows=False, browser_launch=False, flatpak_player=False, user_args=[]
        )
        == "already in a gamescope session"
    )


@pytest.mark.parametrize(
    "mode,args,expected",
    [
        ("native", "", [*GAMESCOPE_PREFIX, "/opt/game/game.sh"]),
        (
            "custom",
            "PROTON_LOG=1 %command% -windowed",
            [
                *GAMESCOPE_PREFIX,
                "/usr/bin/gamemoderun",
                "/usr/bin/mangohud",
                "/opt/game/game.sh",
                "-windowed",
            ],
        ),
    ],
)
def test_gamescope_wraps_native_and_command_launches(
    _gamescope_host, mode, args, expected
):
    tools = mode == "custom"
    with (
        patch("os.path.exists", return_value=True),
        patch("os.access", return_value=True),
        patch("core.launcher.host_which", side_effect=lambda name: f"/usr/bin/{name}"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        result = Launcher().launch(
            "/opt/game/game.sh",
            args,
            launch_mode=mode,
            gamemode=tools,
            mangohud=tools,
            gamescope=GAMESCOPE_PIXEL,
        )
    assert result["success"]
    assert popen.call_args.args[0] == expected
    if tools:
        assert popen.call_args.kwargs["env"]["PROTON_LOG"] == "1"


@pytest.mark.skipif(
    sys.platform == "win32", reason="Wine launches run only on Linux hosts"
)
def test_gamescope_wraps_proton_umu_launch_as_is(
    tmp_path, monkeypatch, _gamescope_host
):
    exe = tmp_path / "game.exe"
    exe.touch()
    monkeypatch.setattr("core.umu.resolve_runner", lambda _: "/fake/proton")
    monkeypatch.setattr("core.launcher.host_which", lambda name: f"/usr/bin/{name}")
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        result = Launcher().launch(
            str(exe),
            proton_version="/fake/proton",
            custom_prefix=str(tmp_path / "prefix"),
            game_id=42,
            gamescope=GAMESCOPE_PIXEL,
        )
    assert result["success"]
    command = popen.call_args.args[0]
    assert command[: len(GAMESCOPE_PREFIX)] == GAMESCOPE_PREFIX
    assert command[len(GAMESCOPE_PREFIX)] == "python3"
    assert "wineserver" not in " ".join(command)


@pytest.mark.skipif(
    sys.platform == "win32", reason="Wine launches run only on Linux hosts"
)
def test_gamescope_wine_launch_waits_for_wineserver(
    tmp_path, monkeypatch, _gamescope_host
):
    from core.launcher import GAMESCOPE_WINE_WAIT

    exe = tmp_path / "game.exe"
    exe.touch()
    monkeypatch.setattr("core.umu.resolve_runner", lambda _: "/usr/bin/wine")
    monkeypatch.setattr("core.launcher.host_which", lambda name: f"/usr/bin/{name}")
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        result = Launcher().launch(
            str(exe),
            proton_version="/usr/bin/wine",
            custom_prefix=str(tmp_path / "prefix"),
            game_id=43,
            gamescope=GAMESCOPE_PIXEL,
        )
    assert result["success"]
    command = popen.call_args.args[0]
    rest = command[len(GAMESCOPE_PREFIX) :]
    assert command[: len(GAMESCOPE_PREFIX)] == GAMESCOPE_PREFIX
    assert rest[:5] == ["sh", "-c", GAMESCOPE_WINE_WAIT, "sh", "/usr/bin/wineserver"]
    assert rest[5] == "/usr/bin/wine"
    assert popen.call_args.kwargs["env"]["WINEPREFIX"] == str(tmp_path / "prefix")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX sh")
def test_gamescope_wine_wait_script_keeps_exit_status(tmp_path):
    from core.launcher import GAMESCOPE_WINE_WAIT

    marker = tmp_path / "waited"
    ws = tmp_path / "wineserver"
    ws.write_text(f'#!/bin/sh\n[ "$1" = -w ] && touch {marker}\n')
    ws.chmod(0o755)
    # Its own process group, as under gamescope: the script waits for game
    # processes in its group, not for wineserver -w.
    done = subprocess.run(
        ["sh", "-c", GAMESCOPE_WINE_WAIT, "sh", str(ws), "sh", "-c", "exit 7"],
        check=False,
        start_new_session=True,
        timeout=30,
    )
    assert done.returncode == 7
    assert marker.exists() is not sys.platform.startswith("linux")


@pytest.mark.skipif(
    sys.platform == "win32", reason="The bwrap sandbox runs only on Linux hosts"
)
@pytest.mark.parametrize("network_only", [False, True])
def test_gamescope_runs_outside_bwrap(
    tmp_path, monkeypatch, _gamescope_host, network_only
):
    game = tmp_path / "game.sh"
    game.write_text("#!/bin/sh\n")
    game.chmod(0o755)
    seen = {}

    def build(cmd, **kwargs):
        seen.update(kwargs)
        return ["bwrap", *cmd]

    monkeypatch.setattr("core.launcher.host_which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda: {"status": "ready", "path": "bwrap"},
    )
    monkeypatch.setattr("core.launcher.game_sandbox.build_bwrap_argv", build)
    monkeypatch.setattr("core.launcher.game_sandbox.build_network_bwrap_argv", build)
    monkeypatch.setattr("core.launcher._spawn_sandbox_process", lambda start: start())
    monkeypatch.setattr(
        "core.launcher.game_sandbox.check_writable_mounts", lambda *args: None
    )
    monkeypatch.setattr("core.launcher.host_x11_sockets", lambda: ("X0",))
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        assert Launcher().launch(
            str(game),
            game_id=1,
            sandbox_enabled=not network_only,
            block_network=network_only,
            gamescope=GAMESCOPE_PIXEL,
        )["success"]
    assert popen.call_args.args[0] == [*GAMESCOPE_PREFIX, "bwrap", str(game)]
    assert seen["gamescope"] is True
    assert seen["x11_sockets"] == ()


@pytest.mark.skipif(sys.platform == "win32", reason="Linux hosts only")
def test_gamescope_not_installed_is_logged(tmp_path, monkeypatch, _gamescope_host):
    game = tmp_path / "game.sh"
    game.write_text("#!/bin/sh\n")
    game.chmod(0o755)
    monkeypatch.setattr("core.launcher.host_which", lambda name: None)
    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: "true" if key == "enable_logging" else "",
    )
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        assert Launcher().launch(str(game), gamescope=GAMESCOPE_PIXEL)["success"]
    assert popen.call_args.args[0] == [str(game)]
    assert (
        "Gamescope skipped: not installed" in (tmp_path / "game_wlib.log").read_text()
    )


@pytest.mark.skipif(sys.platform == "win32", reason="Linux hosts only")
def test_gamescope_argv_is_logged_and_user_wrapper_skips(
    tmp_path, monkeypatch, _gamescope_host
):
    game = tmp_path / "game.sh"
    game.write_text("#!/bin/sh\n")
    game.chmod(0o755)
    monkeypatch.setattr("core.launcher.host_which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: "true" if key == "enable_logging" else "",
    )
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        assert Launcher().launch(str(game), gamescope=GAMESCOPE_PIXEL)["success"]
        assert (
            "Gamescope: /usr/bin/gamescope -f -w 816 -h 624 -S integer -F nearest --"
            in (tmp_path / "game_wlib.log").read_text()
        )
        assert Launcher().launch(
            str(game), "gamescope -f -- %command%", gamescope=GAMESCOPE_PIXEL
        )["success"]
    assert popen.call_args.args[0] == ["gamescope", "-f", "--", str(game)]
    assert (
        "Gamescope skipped: arguments already start gamescope"
        in (tmp_path / "game_wlib.log").read_text()
    )


@pytest.mark.skipif(sys.platform == "win32", reason="Linux hosts only")
def test_gamescope_skipped_for_browser_launch(
    tmp_path, monkeypatch, _gamescope_host, capsys
):
    html = tmp_path / "game.html"
    html.touch()
    monkeypatch.setattr("core.launcher.host_which", lambda name: f"/usr/bin/{name}")
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        assert Launcher().launch(
            str(html), html_player="browser", gamescope=GAMESCOPE_PIXEL
        )["success"]
    assert popen.call_args.args[0][0] == "xdg-open"
    assert "Gamescope skipped: browser launch" in capsys.readouterr().out


@pytest.mark.skipif(sys.platform == "win32", reason="/proc is Linux-only")
def test_wine_group_ignores_gamescope_processes():
    from core.wine_process_names import WINE_BACKGROUND_NAMES

    assert {"gamescope", "gamescope-wl", "xwayland"} <= WINE_BACKGROUND_NAMES


GAMESCOPE_AUTO = {**GAMESCOPE_PIXEL, "game_resolution": "", "scaler": "", "filter": ""}


def _rpgm_game(folder, system):
    (folder / "data").mkdir(parents=True)
    (folder / "data" / "System.json").write_text(json.dumps(system))
    game = folder / "Game.sh"
    game.write_text("#!/bin/sh\n")
    game.chmod(0o755)
    return game


def _launch_logged(monkeypatch, game, options, screen):
    monkeypatch.setattr("core.launcher.display_info.screen_size", lambda: screen)
    monkeypatch.setattr("core.launcher.host_which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: "true" if key == "enable_logging" else "",
    )
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        assert Launcher().launch(str(game), gamescope=options)["success"]
    return popen.call_args.args[0], game.with_name(f"{game.stem}_wlib.log").read_text()


@pytest.mark.skipif(sys.platform == "win32", reason="Linux hosts only")
def test_gamescope_uses_native_mz_size(tmp_path, monkeypatch, _gamescope_host):
    game = _rpgm_game(
        tmp_path, {"advanced": {"screenWidth": 1280, "screenHeight": 720}}
    )
    argv, log = _launch_logged(monkeypatch, game, GAMESCOPE_AUTO, (1920, 1080))
    assert argv == [
        "/usr/bin/gamescope",
        "-f",
        "-W",
        "1920",
        "-H",
        "1080",
        "-w",
        "1280",
        "-h",
        "720",
        "--",
        str(game),
    ]
    note = "Gamescope game size 1280x720 from data/System.json"
    assert note in log
    assert log.index(note) < log.index("Gamescope: /usr/bin/gamescope")


@pytest.mark.skipif(sys.platform == "win32", reason="Linux hosts only")
def test_gamescope_set_game_resolution_skips_detection(
    tmp_path, monkeypatch, _gamescope_host
):
    game = _rpgm_game(
        tmp_path, {"advanced": {"screenWidth": 1280, "screenHeight": 720}}
    )

    def fail(_folder):
        raise AssertionError("detection must not run")

    monkeypatch.setattr("core.game_native_size.detect_native_size", fail)
    argv, log = _launch_logged(monkeypatch, game, GAMESCOPE_PIXEL, (1920, 1080))
    assert argv[:-2] == GAMESCOPE_PREFIX[:-1]
    assert "Gamescope game size" not in log


@pytest.mark.skipif(sys.platform == "win32", reason="Linux hosts only")
def test_gamescope_native_size_not_found_is_logged(
    tmp_path, monkeypatch, _gamescope_host
):
    game = tmp_path / "game.sh"
    game.write_text("#!/bin/sh\n")
    game.chmod(0o755)
    argv, log = _launch_logged(monkeypatch, game, GAMESCOPE_AUTO, (1920, 1080))
    assert argv[:9] == [
        "/usr/bin/gamescope",
        "-f",
        "-W",
        "1920",
        "-H",
        "1080",
        "-w",
        "1920",
        "-h",
    ]
    assert "Gamescope game size: no native size found, using the output size" in log


@pytest.mark.skipif(sys.platform == "win32", reason="Linux hosts only")
def test_gamescope_native_size_too_large_is_logged(
    tmp_path, monkeypatch, _gamescope_host
):
    game = _rpgm_game(
        tmp_path, {"advanced": {"screenWidth": 1920, "screenHeight": 1080}}
    )
    argv, log = _launch_logged(monkeypatch, game, GAMESCOPE_AUTO, (1366, 768))
    assert argv[2:10] == ["-W", "1366", "-H", "768", "-w", "1366", "-h", "768"]
    assert (
        "Gamescope game size: native 1920x1080 (data/System.json) is larger than the output 1366x768, using the output size"
        in log
    )


@pytest.mark.skipif(sys.platform == "win32", reason="Linux hosts only")
def test_gamescope_detection_error_does_not_stop_launch(
    tmp_path, monkeypatch, _gamescope_host
):
    game = _rpgm_game(
        tmp_path, {"advanced": {"screenWidth": 1280, "screenHeight": 720}}
    )

    def boom(_folder):
        raise RuntimeError("boom")

    monkeypatch.setattr("core.game_native_size.detect_native_size", boom)
    argv, log = _launch_logged(monkeypatch, game, GAMESCOPE_AUTO, (1920, 1080))
    assert argv[2:10] == ["-W", "1920", "-H", "1080", "-w", "1920", "-h", "1080"]
    assert "no native size found" in log


LEPROC = r"C:\Tools\Locale Emulator\LEProc.exe"


def _locale_emulator(monkeypatch, status="ready"):
    calls = []

    def get_status():
        calls.append(status)
        if status == "ready":
            return {"status": "ready", "path": LEPROC, "reason": ""}
        return {
            "status": status,
            "path": "",
            "reason": "Locale Emulator is not installed, or LEProc.exe could not be found.",
        }

    monkeypatch.setattr("core.launcher.locale_emulator.get_status", get_status)
    return calls


@patch("os.path.exists", return_value=True)
@patch("subprocess.Popen")
@patch("core.launcher.get_setting", return_value="false")
def test_windows_japanese_locale_starts_through_locale_emulator(
    mock_get_setting, mock_popen, mock_exists, monkeypatch
):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    _locale_emulator(monkeypatch)
    mock_popen.return_value = MagicMock()

    result = Launcher().launch(
        r"C:\Games\Visual Novel\game.exe",
        command_line_args='--profile "日本 語" -w',
        run_japanese_locale=True,
    )

    assert result["success"] is True
    # LEProc.exe joins its arguments with spaces, so the one with a space is
    # quoted once more to reach the game as one argument.
    assert mock_popen.call_args.args[0] == [
        LEPROC,
        r"C:\Games\Visual Novel\game.exe",
        "--profile",
        '"日本 語"',
        "-w",
    ]
    assert mock_popen.call_args.kwargs["cwd"] == r"C:\Games\Visual Novel"


@patch("os.path.exists", return_value=True)
@patch("subprocess.Popen")
@patch("core.launcher.get_setting", return_value="false")
def test_windows_locale_emulator_command_substitution(
    mock_get_setting, mock_popen, mock_exists, monkeypatch
):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    _locale_emulator(monkeypatch)
    mock_popen.return_value = MagicMock()

    result = Launcher().launch(
        r"C:\Games\game.exe",
        command_line_args='wrapper "w x" %command% --debug "a b"',
        run_japanese_locale=True,
    )

    assert result["success"] is True
    assert mock_popen.call_args.args[0] == [
        "wrapper",
        "w x",
        LEPROC,
        r"C:\Games\game.exe",
        "--debug",
        '"a b"',
    ]


@patch("os.path.exists", return_value=True)
@patch("subprocess.Popen")
@patch("core.launcher.get_setting", return_value="false")
def test_windows_locale_off_does_not_check_locale_emulator(
    mock_get_setting, mock_popen, mock_exists, monkeypatch
):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    calls = _locale_emulator(monkeypatch, "missing")
    mock_popen.return_value = MagicMock()

    assert Launcher().launch(r"C:\Games\game.exe")["success"] is True
    assert mock_popen.call_args.args[0] == [r"C:\Games\game.exe"]
    assert calls == []


@pytest.mark.parametrize("status", ["missing", "unusable"])
@patch("os.path.exists", return_value=True)
@patch("subprocess.Popen")
@patch("core.launcher.get_setting", return_value="false")
def test_windows_locale_emulator_missing_refuses_launch(
    mock_get_setting, mock_popen, mock_exists, monkeypatch, status
):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    _locale_emulator(monkeypatch, status)
    job = MagicMock()
    monkeypatch.setattr("core.launcher._start_in_windows_job", job)
    launcher = Launcher()

    result = launcher.launch(r"C:\Games\game.exe", run_japanese_locale=True, game_id=5)

    assert result["success"] is False
    assert result["code"] == "locale_emulator_missing"
    assert "Settings > Running games > Japanese locale" in str(result["error"])
    assert "LEProc.exe could not be found" in str(result["error"])
    mock_popen.assert_not_called()
    job.assert_not_called()
    assert launcher.get_running_games() == []


@pytest.mark.parametrize(
    "target, note",
    [
        (
            r"C:\Games\start.bat",
            "Locale Emulator skipped: .bat targets are not supported",
        ),
        (
            r"C:\Games\start.cmd",
            "Locale Emulator skipped: .cmd targets are not supported",
        ),
        (
            r"C:\Games\game.jar",
            "Locale Emulator skipped: .jar targets are not supported",
        ),
    ],
)
@patch("os.path.exists", return_value=True)
@patch("subprocess.Popen")
def test_windows_locale_emulator_skips_non_exe_targets(
    mock_popen, mock_exists, monkeypatch, tmp_path, capsys, target, note
):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    calls = _locale_emulator(monkeypatch, "missing")
    mock_popen.return_value = MagicMock()
    log = tmp_path / "wlib_debug.log"
    monkeypatch.setattr(
        "core.launcher._open_debug_log", lambda _path: open(log, "w", encoding="utf-8")
    )
    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: "true" if key == "enable_logging" else "false",
    )

    result = Launcher().launch(target, run_japanese_locale=True)

    assert result["success"] is True
    assert LEPROC not in mock_popen.call_args.args[0]
    assert calls == []
    assert note in capsys.readouterr().out
    assert note in log.read_text(encoding="utf-8")


@patch("os.path.exists", return_value=True)
@patch("core.launcher.open_windows_system_target", return_value=(True, ""))
@patch("subprocess.Popen")
def test_windows_locale_emulator_skips_html(
    mock_popen, mock_open, mock_exists, monkeypatch, capsys
):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    calls = _locale_emulator(monkeypatch, "missing")
    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: "false",  # html_builtin_player off: the system browser
    )

    result = Launcher().launch(r"C:\Games\index.html", run_japanese_locale=True)

    assert result["success"] is True
    mock_open.assert_called_once_with(r"C:\Games\index.html")
    mock_popen.assert_not_called()
    assert calls == []
    assert (
        "Locale Emulator skipped: HTML targets are not supported"
        in capsys.readouterr().out
    )


@patch("os.path.exists", return_value=True)
@patch("subprocess.Popen")
def test_windows_locale_emulator_skips_web_player(
    mock_popen, mock_exists, monkeypatch, capsys
):
    from core.database import init_db

    init_db()
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    calls = _locale_emulator(monkeypatch, "missing")
    monkeypatch.setattr("core.launcher.get_setting", lambda key: "false")
    mock_popen.return_value = MagicMock()

    result = Launcher().launch(r"C:\Games\movie.swf", run_japanese_locale=True)

    assert result["success"] is True
    assert LEPROC not in mock_popen.call_args.args[0]
    assert calls == []
    assert (
        "Locale Emulator skipped: web player targets are not supported"
        in capsys.readouterr().out
    )


def test_sandboxie_wraps_the_locale_emulator_command(monkeypatch):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    _locale_emulator(monkeypatch)
    monkeypatch.setattr(
        "core.launcher.game_sandbox.get_sandbox_status",
        lambda: {"status": "ready", "path": r"C:\Sandboxie\Start.exe"},
    )
    monkeypatch.setattr(
        "core.launcher.game_sandbox.configure_sandboxie_box",
        lambda *args, **kwargs: "wLib_12",
    )
    monkeypatch.setattr("core.launcher.game_sandbox.list_box_pids", lambda *args: [])
    with (
        patch("os.path.exists", return_value=True),
        patch("core.launcher.get_setting", return_value="false"),
        patch("os.makedirs"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        popen.return_value.poll.return_value = 0
        assert Launcher().launch(
            r"C:\Games\Game.exe",
            command_line_args='"a b" plain',
            game_id=12,
            sandbox_enabled=True,
            run_japanese_locale=True,
        )["success"]
        assert popen.call_args.args[0] == [
            r"C:\Sandboxie\Start.exe",
            "/box:wLib_12",
            LEPROC,
            r"C:\Games\Game.exe",
            '"a b"',
            "plain",
        ]
        assert popen.call_args.kwargs["cwd"] == r"C:\Games"


@patch("os.path.exists", return_value=True)
@patch("core.launcher.get_setting", return_value="false")
def test_windows_playtime_follows_the_game_after_leproc_exits(
    mock_get_setting, mock_exists, monkeypatch
):
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    _locale_emulator(monkeypatch)
    leproc = MagicMock(pid=60, returncode=0)
    leproc.poll.return_value = 0  # LEProc.exe has exited
    job = _FakeJob([1, 1])
    commands = []

    def start_in_job(start):
        with patch("subprocess.Popen") as popen:
            popen.return_value = leproc
            _ = start(0)
            commands.append(popen.call_args.args[0])
        return leproc, job

    monkeypatch.setattr("core.launcher._start_in_windows_job", start_in_job)
    exits = []
    launcher = Launcher()
    result = launcher.launch(
        r"C:\Games\JP\Game.exe",
        game_id=8,
        run_japanese_locale=True,
        on_exit_callback=lambda delta, final=False: exits.append(final),
    )
    assert result["success"] is True
    assert commands == [[LEPROC, r"C:\Games\JP\Game.exe"]]
    time.sleep(0.5)
    # LEProc.exe is gone; the game it started is still in the job.
    assert launcher.get_running_games() == [8]
    deadline = time.monotonic() + 10
    while launcher.get_running_games() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert launcher.get_running_games() == []
    assert exits == [True]


def test_windows_alternate_target_uses_locale_emulator(monkeypatch):
    import os as _os

    from core.database import init_db
    from core.game_launch import launch_tracked, request_from_game

    init_db()
    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    _locale_emulator(monkeypatch)
    game = {
        "id": 3,
        "title": "JP game",
        "exe_path": r"C:\Games\JP\Game.exe",
        "run_japanese_locale": 1,
        "launch_mode": "auto",
    }
    target = {
        "id": 1,
        "game_id": 3,
        "label": "Config",
        "exe_path": r"C:\Games\JP\Config.exe",
    }
    monkeypatch.setattr("core.database.get_all_games", lambda: [game])
    monkeypatch.setattr("core.database.list_game_launch_targets", lambda _id: [target])
    monkeypatch.setattr(
        "core.game_run_lock.acquire_launch_lock",
        lambda _id: _os.open(_os.devnull, _os.O_RDONLY),
    )
    monkeypatch.setattr("core.database.start_play_session", lambda *_args: 1)
    request = {**request_from_game(game), "exe_path": target["exe_path"]}
    launcher = Launcher()
    with (
        patch("os.path.exists", return_value=True),
        patch("core.launcher.get_setting", return_value="false"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        popen.return_value = MagicMock()
        assert launch_tracked(launcher, 3, request)["success"]
        assert popen.call_args.args[0] == [LEPROC, r"C:\Games\JP\Config.exe"]
        assert popen.call_args.kwargs["cwd"] == r"C:\Games\JP"
    launcher.shutdown()


def _create_mv_game(root):
    game_dir = root / "mv_game"
    (game_dir / "www" / "js").mkdir(parents=True)
    (game_dir / "package.json").write_text("{}", encoding="utf-8")
    (game_dir / "www" / "js" / "plugins.js").write_text("", encoding="utf-8")
    exe = game_dir / "Game.exe"
    exe.write_bytes(b"MZstub")
    return game_dir, exe


def _create_fake_runner(root):
    runner = root / "rpgmaker-linux"
    runner.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    os.chmod(runner, 0o755)
    return runner


@pytest.mark.skipif(sys.platform == "win32", reason="Linux Auto Detect runner test")
def test_auto_detect_mv_launches_through_rpgmaker_linux_runner(tmp_path, monkeypatch):
    game_dir, exe = _create_mv_game(tmp_path)
    runner = _create_fake_runner(tmp_path)
    monkeypatch.setenv("WINEPREFIX", "/tmp/leaked-prefix")
    monkeypatch.setenv("WINEDLLOVERRIDES", "winhttp=n,b")
    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: str(runner) if key == "rpgmaker_linux_runner_path" else "",
    )
    with patch("subprocess.Popen") as mock_popen:
        mock_popen.return_value = MagicMock()
        result = Launcher().launch(str(exe), launch_mode="auto")

    assert result["success"] is True
    mock_popen.assert_called_once()
    cmd = mock_popen.call_args.args[0]
    env = mock_popen.call_args.kwargs["env"]
    assert cmd == [str(runner), "--gamepath", str(game_dir)]
    assert "WINEPREFIX" not in env
    assert "WINEDLLOVERRIDES" not in env


@pytest.mark.skipif(sys.platform == "win32", reason="Linux Auto Detect runner test")
@pytest.mark.parametrize(
    "extra_kwargs",
    [
        {"custom_prefix": "/tmp/custom-pfx"},
        {"proton_version": "/usr/bin/proton"},
        {"auto_inject_ce": True},
    ],
)
def test_auto_detect_mv_with_wine_settings_stays_on_wine_or_proton(
    tmp_path, monkeypatch, extra_kwargs
):
    _game_dir, exe = _create_mv_game(tmp_path)
    runner = _create_fake_runner(tmp_path)
    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: (
            str(runner)
            if key == "rpgmaker_linux_runner_path"
            else str(tmp_path / "default-pfx")
            if key == "wine_prefix_path"
            else ""
        ),
    )
    with (
        patch("subprocess.Popen") as mock_popen,
        patch("os.makedirs"),
        patch("threading.Thread"),
    ):
        mock_popen.return_value = MagicMock()
        result = Launcher().launch(str(exe), launch_mode="auto", **extra_kwargs)

    assert result["success"] is True
    mock_popen.assert_called_once()
    cmd = mock_popen.call_args.args[0]
    assert str(runner) not in cmd
    assert "--gamepath" not in cmd


@pytest.mark.skipif(sys.platform == "win32", reason="Linux Auto Detect runner test")
def test_auto_detect_elf_named_exe_still_runs_natively(tmp_path, monkeypatch):
    game_dir, exe = _create_mv_game(tmp_path)
    exe.write_bytes(b"\x7fELF\x02\x01\x01\x00")
    os.chmod(exe, 0o755)
    runner = _create_fake_runner(tmp_path)
    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: str(runner) if key == "rpgmaker_linux_runner_path" else "",
    )
    with patch("subprocess.Popen") as mock_popen:
        mock_popen.return_value = MagicMock()
        result = Launcher().launch(str(exe), launch_mode="auto")

    assert result["success"] is True
    assert mock_popen.call_args.args[0] == [str(exe)]
    assert mock_popen.call_args.kwargs["cwd"] == str(game_dir)


@pytest.mark.skipif(sys.platform == "win32", reason="Linux Auto Detect runner test")
def test_auto_detect_mv_wraps_runner_command_with_percent_command(
    tmp_path, monkeypatch
):
    game_dir, exe = _create_mv_game(tmp_path)
    runner = _create_fake_runner(tmp_path)
    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: str(runner) if key == "rpgmaker_linux_runner_path" else "",
    )
    with patch("subprocess.Popen") as mock_popen:
        mock_popen.return_value = MagicMock()
        result = Launcher().launch(
            str(exe),
            command_line_args="FOO=bar wrapper %command% --extra",
            launch_mode="auto",
        )

    assert result["success"] is True
    cmd = mock_popen.call_args.args[0]
    env = mock_popen.call_args.kwargs["env"]
    assert cmd == ["wrapper", str(runner), "--gamepath", str(game_dir), "--extra"]
    assert env["FOO"] == "bar"


@pytest.mark.skipif(sys.platform == "win32", reason="Linux sandbox runner test")
def test_sandboxed_rpgmaker_linux_refuses_mkxpz_without_overlay(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    vxace_dir = tmp_path / "vxace"
    vxace_dir.mkdir()
    (vxace_dir / "Game.ini").write_text("[Game]\n", encoding="utf-8")
    exe = vxace_dir / "Game.exe"
    exe.write_bytes(b"MZ")

    runner = (
        tmp_path
        / "home"
        / "desktopapps"
        / "nwjs"
        / "nwjs"
        / "packagefiles"
        / "nwjsstart-cicpoffs.sh"
    )
    runner.parent.mkdir(parents=True)
    runner.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    os.chmod(runner, 0o755)

    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: str(runner) if key == "rpgmaker_linux_runner_path" else "",
    )
    monkeypatch.setattr(
        "core.game_sandbox.get_sandbox_status",
        lambda **_kwargs: {
            "status": "ready",
            "tool": "bwrap",
            "path": "/usr/bin/bwrap",
            "version": "0.10",
            "reason": "",
        },
    )
    monkeypatch.setattr(
        "core.game_sandbox.runner_overlay_supported", lambda _bwrap, _root: False
    )

    with patch("subprocess.Popen") as mock_popen:
        result = Launcher().launch(
            str(exe),
            launch_mode="rpgmaker_linux",
            game_id=42,
            sandbox_enabled=True,
        )

    assert result["success"] is False
    assert result["code"] == "rpgmaker_mkxpz_sandbox"
    assert "overlay" in str(result["error"]).lower()
    assert "Run in sandbox" in str(result["error"])
    mock_popen.assert_not_called()


@pytest.mark.skipif(sys.platform == "win32", reason="Linux sandbox runner test")
def test_sandboxed_rpgmaker_linux_mv_keeps_fallback_without_overlay(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    _game_dir, exe = _create_mv_game(tmp_path)

    runner = (
        tmp_path
        / "home"
        / "desktopapps"
        / "nwjs"
        / "nwjs"
        / "packagefiles"
        / "nwjsstart-cicpoffs.sh"
    )
    runner.parent.mkdir(parents=True)
    runner.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    os.chmod(runner, 0o755)

    monkeypatch.setattr(
        "core.launcher.get_setting",
        lambda key: str(runner) if key == "rpgmaker_linux_runner_path" else "",
    )
    monkeypatch.setattr(
        "core.game_sandbox.get_sandbox_status",
        lambda **_kwargs: {
            "status": "ready",
            "tool": "bwrap",
            "path": "/usr/bin/bwrap",
            "version": "0.10",
            "reason": "",
        },
    )
    monkeypatch.setattr(
        "core.game_sandbox.runner_overlay_supported", lambda _bwrap, _root: False
    )

    with patch("subprocess.Popen") as mock_popen:
        proc = MagicMock()
        proc.poll.return_value = None
        mock_popen.return_value = proc
        result = Launcher().launch(
            str(exe),
            launch_mode="rpgmaker_linux",
            game_id=43,
            sandbox_enabled=True,
        )

    assert result["success"] is True
    mock_popen.assert_called_once()
    cmd = mock_popen.call_args.args[0]
    assert "--ro-bind" in cmd
    assert str(runner.parent.parent) in cmd


_LINUX_HOST_ONLY = pytest.mark.skipif(
    sys.platform == "win32", reason="NW.js bundles launch natively on Linux hosts"
)


def _nwjs_game(
    tmp_path, *, library_folder="lib", angle=False, library=b"\x7fELF", name="game"
):
    """NW.js 0.29 layout by default: SwiftShader's libEGL.so sits in
    swiftshader/, not beside libnw.so. angle=True gives the 0.48+ layout."""
    game_dir = tmp_path / name
    (game_dir / "lib").mkdir(parents=True)
    (game_dir / "swiftshader").mkdir()
    (game_dir / "swiftshader" / "libEGL.so").write_bytes(b"\x7fELF")
    binary = game_dir / "nw"
    binary.write_bytes(b"\x7fELF" + b"\0" * 12)
    binary.chmod(0o755)
    if library_folder is not None:
        (game_dir / library_folder).mkdir(exist_ok=True)
        (game_dir / library_folder / "libnw.so").write_bytes(library)
        if angle:
            (game_dir / library_folder / "libEGL.so").write_bytes(b"\x7fELF")
    return str(binary)


def _launch_native_popen_call(binary, **launch_kwargs):
    with (
        patch("core.launcher.get_setting", return_value="false"),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        popen.return_value = MagicMock()
        assert Launcher().launch(binary, **launch_kwargs)["success"] is True
    return popen.call_args


def _launch_native_env(binary, **launch_kwargs):
    return _launch_native_popen_call(binary, **launch_kwargs).kwargs["env"]


def _launch_native_command(binary, **launch_kwargs):
    return _launch_native_popen_call(binary, **launch_kwargs).args[0]


@_LINUX_HOST_ONLY
def test_nwjs_bundle_launch_allows_executable_stack_libraries(tmp_path, monkeypatch):
    monkeypatch.delenv("GLIBC_TUNABLES", raising=False)

    env = _launch_native_env(_nwjs_game(tmp_path))

    assert env["GLIBC_TUNABLES"] == "glibc.rtld.execstack=2"


@_LINUX_HOST_ONLY
def test_nwjs_bundle_launch_keeps_existing_glibc_tunables(tmp_path, monkeypatch):
    monkeypatch.setenv("GLIBC_TUNABLES", "glibc.malloc.check=1")

    env = _launch_native_env(_nwjs_game(tmp_path))

    assert env["GLIBC_TUNABLES"] == "glibc.malloc.check=1:glibc.rtld.execstack=2"


@_LINUX_HOST_ONLY
def test_nwjs_bundle_launch_respects_an_explicit_execstack_tunable(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("GLIBC_TUNABLES", raising=False)

    env = _launch_native_env(
        _nwjs_game(tmp_path),
        command_line_args="GLIBC_TUNABLES=glibc.rtld.execstack=0 %command%",
    )

    assert env["GLIBC_TUNABLES"] == "glibc.rtld.execstack=0"


@_LINUX_HOST_ONLY
def test_nwjs_bundle_launch_uses_a_private_font_cache_inside_wlib_cache(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("WLIB_CACHE_DIR", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "host-cache"))

    env = _launch_native_env(_nwjs_game(tmp_path))

    assert env["XDG_CACHE_HOME"] == str(
        tmp_path / "host-cache" / "wLib" / "nwjs" / "build-4"
    )


@_LINUX_HOST_ONLY
def test_each_nwjs_build_gets_its_own_font_cache(tmp_path, monkeypatch):
    monkeypatch.delenv("WLIB_CACHE_DIR", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "host-cache"))

    old = _launch_native_env(_nwjs_game(tmp_path, name="mv", library=b"a" * 10))
    new = _launch_native_env(_nwjs_game(tmp_path, name="mz", library=b"b" * 20))
    same = _launch_native_env(_nwjs_game(tmp_path, name="mv2", library=b"c" * 10))

    assert old["XDG_CACHE_HOME"] != new["XDG_CACHE_HOME"]
    assert old["XDG_CACHE_HOME"] == same["XDG_CACHE_HOME"]


@_LINUX_HOST_ONLY
def test_nwjs_bundle_launch_keeps_a_host_execstack_tunable(tmp_path, monkeypatch):
    monkeypatch.setenv("GLIBC_TUNABLES", "glibc.rtld.execstack=0")

    env = _launch_native_env(_nwjs_game(tmp_path))

    assert env["GLIBC_TUNABLES"] == "glibc.rtld.execstack=0"


@_LINUX_HOST_ONLY
def test_nwjs_bundle_launch_detects_the_runtime_beside_the_binary(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("GLIBC_TUNABLES", raising=False)

    env = _launch_native_env(_nwjs_game(tmp_path, library_folder=""))

    assert env["GLIBC_TUNABLES"] == "glibc.rtld.execstack=2"


@_LINUX_HOST_ONLY
def test_nwjs_bundle_launch_respects_an_explicit_cache_home(tmp_path):
    env = _launch_native_env(
        _nwjs_game(tmp_path),
        command_line_args="XDG_CACHE_HOME=/custom/cache %command%",
    )

    assert env["XDG_CACHE_HOME"] == "/custom/cache"


@_LINUX_HOST_ONLY
def test_native_binary_without_nwjs_runtime_keeps_the_host_environment(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("GLIBC_TUNABLES", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "host-cache"))

    env = _launch_native_env(_nwjs_game(tmp_path, library_folder=None))

    assert "GLIBC_TUNABLES" not in env
    assert env["XDG_CACHE_HOME"] == str(tmp_path / "host-cache")


@_LINUX_HOST_ONLY
def test_nwjs_bundle_launch_renders_on_the_host_gpu(tmp_path):
    binary = _nwjs_game(tmp_path)

    command = _launch_native_command(binary)

    assert command == [binary, "--use-gl=desktop"]


@_LINUX_HOST_ONLY
def test_nwjs_bundle_launch_keeps_the_gpu_flag_inside_a_percent_command_line(
    tmp_path,
):
    binary = _nwjs_game(tmp_path)

    command = _launch_native_command(
        binary, command_line_args="MANGOHUD=1 %command% --window"
    )

    assert command == [binary, "--use-gl=desktop", "--window"]


@_LINUX_HOST_ONLY
@pytest.mark.parametrize(
    "gpu_argument", ["--use-gl=egl", "--use-gl=swiftshader", "--disable-gpu"]
)
def test_nwjs_bundle_launch_respects_an_explicit_gpu_choice(tmp_path, gpu_argument):
    binary = _nwjs_game(tmp_path)

    command = _launch_native_command(
        binary, command_line_args=f"%command% {gpu_argument}"
    )

    assert command == [binary, gpu_argument]


@_LINUX_HOST_ONLY
@pytest.mark.parametrize("library_folder", ["lib", ""])
def test_nwjs_build_with_angle_keeps_its_default_gpu_path(tmp_path, library_folder):
    binary = _nwjs_game(tmp_path, library_folder=library_folder, angle=True)

    command = _launch_native_command(binary)

    assert command == [binary]


@_LINUX_HOST_ONLY
def test_native_binary_without_nwjs_runtime_gets_no_gpu_flag(tmp_path):
    binary = _nwjs_game(tmp_path, library_folder=None)

    command = _launch_native_command(binary)

    assert command == [binary]


@_LINUX_HOST_ONLY
def test_nwjs_bundle_launch_keeps_the_gpu_flag_beside_other_gpu_tuning_switches(
    tmp_path,
):
    binary = _nwjs_game(tmp_path)

    command = _launch_native_command(
        binary, command_line_args="%command% --disable-gpu-vsync --use-glx"
    )

    assert command == [binary, "--use-gl=desktop", "--disable-gpu-vsync", "--use-glx"]


@_LINUX_HOST_ONLY
def test_nwjs_bundle_launch_adds_execstack_beside_unrelated_launch_option_tunables(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("GLIBC_TUNABLES", raising=False)

    env = _launch_native_env(
        _nwjs_game(tmp_path),
        command_line_args="GLIBC_TUNABLES=glibc.malloc.hugetlb=1 %command%",
    )

    assert env["GLIBC_TUNABLES"] == "glibc.malloc.hugetlb=1:glibc.rtld.execstack=2"


@_LINUX_HOST_ONLY
def test_sandboxed_nwjs_bundle_keeps_the_tunable_and_a_private_cache(
    tmp_path, monkeypatch
):
    from core import game_sandbox

    sandbox_home = tmp_path / "sandbox-home"
    monkeypatch.setenv("GLIBC_TUNABLES", "glibc.rtld.execstack=2")
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        "core.launcher.game_sandbox.prepare_sandbox_home", lambda _: str(sandbox_home)
    )
    monkeypatch.setattr(
        game_sandbox,
        "get_sandbox_status",
        lambda: {"status": "ready", "path": "/usr/bin/bwrap"},
    )
    binary = _nwjs_game(tmp_path)

    with (
        patch("core.launcher.get_setting", return_value=""),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        popen.return_value = MagicMock()
        result = Launcher().launch(
            binary, game_id=12, sandbox_enabled=True, launch_mode="native"
        )

    assert result["success"], result
    command = popen.call_args.args[0]
    assert command[0] == "/usr/bin/bwrap"
    assert "--use-gl=desktop" in command
    assert popen.call_args.kwargs["env"]["GLIBC_TUNABLES"] == "glibc.rtld.execstack=2"
    cache_home = command.index("XDG_CACHE_HOME")
    assert command[cache_home - 1] == "--setenv"
    assert command[cache_home + 1].endswith("/.cache")


@pytest.mark.parametrize("windows", [False, True])
def test_game_env_has_no_wlib_software_rendering_after_a_fallback(monkeypatch, windows):
    # wLib chose software for its own window (core/render_mode.py); a game
    # must not inherit that value, on Linux and on Windows.
    from core.render_mode import RenderDecision, apply_render_decision

    monkeypatch.setattr("core.launcher.is_windows", lambda: windows)
    for name in ("QT_QUICK_BACKEND", "WLIB_OWNED_ENV", "WLIB_GPU_REASON"):
        monkeypatch.delenv(name, raising=False)
    apply_render_decision(os.environ, RenderDecision("software", "fallback"))
    monkeypatch.setenv("WLIB_GPU_REASON", "fallback:software")
    assert os.environ["QT_QUICK_BACKEND"] == "software"
    target = r"C:\Games\game.exe" if windows else "/opt/game/game.sh"
    try:
        with (
            patch("os.path.exists", return_value=True),
            patch("os.access", return_value=True),
            patch("core.launcher.get_setting", return_value="false"),
            patch("subprocess.Popen") as popen,
            patch("threading.Thread"),
        ):
            popen.return_value = MagicMock()
            result = Launcher().launch(target)
    finally:
        for name in ("QT_QUICK_BACKEND", "WLIB_OWNED_ENV"):
            monkeypatch.delenv(name, raising=False)
    assert result["success"] is True
    env = popen.call_args.kwargs["env"]
    for name in ("QT_QUICK_BACKEND", "WLIB_OWNED_ENV", "WLIB_GPU_REASON"):
        assert name not in env


def _voluntary_waits() -> int:
    """How often this thread went to sleep and woke up again (Linux)."""
    with open(f"/proc/self/task/{threading.get_native_id()}/status") as file:
        line = next(line for line in file if line.startswith("voluntary_ctxt"))
    return int(line.split()[1])


@pytest.mark.skipif(not hasattr(os, "pidfd_open"), reason="needs pidfd_open")
def test_waiting_for_a_game_does_not_wake_wlib():
    from core.launcher import wait_for_exit

    process = subprocess.Popen(["sleep", "30"])
    try:
        before = _voluntary_waits()
        with pytest.raises(subprocess.TimeoutExpired):
            wait_for_exit(process, 1)
        # Popen.wait(timeout=1) wakes about 25 times.
        assert _voluntary_waits() - before < 8
    finally:
        process.kill()
        process.wait()


@pytest.mark.parametrize("pidfd", [True, False])
def test_wait_for_exit_returns_as_soon_as_the_game_ends(monkeypatch, pidfd):
    from core.launcher import wait_for_exit

    if not pidfd:

        def refuse(_pid):
            raise PermissionError("blocked by a sandbox")

        monkeypatch.setattr(os, "pidfd_open", refuse, raising=False)
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(0.3); raise SystemExit(5)"]
    )
    started = time.monotonic()
    assert wait_for_exit(process, 30) == 5
    assert time.monotonic() - started < 10
    # It ended before the wait, and another thread already took its status.
    assert wait_for_exit(process, 30) == 5

# SPDX-License-Identifier: GPL-3.0-or-later
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core import data_folder
from core.host_platform import (
    get_cache_dir,
    get_cache_root,
    get_data_dir,
    get_platform_capabilities,
    get_legacy_browser_dirs,
)


def test_windows_paths_use_local_app_data(tmp_path):
    local_app_data = tmp_path / "LocalAppData"
    env = {"LOCALAPPDATA": str(local_app_data)}

    assert get_data_dir(platform="win32", environ=env) == os.path.join(
        str(local_app_data), "wLib"
    )
    assert get_cache_root(platform="win32", environ=env) == os.path.join(
        str(local_app_data), "wLib", "cache"
    )


def test_windows_paths_fall_back_to_user_home(tmp_path):
    assert get_data_dir(
        platform="win32", environ={}, home=str(tmp_path)
    ) == os.path.join(str(tmp_path), "AppData", "Local", "wLib")


def test_linux_paths_preserve_xdg_defaults(tmp_path):
    data_home = tmp_path / "data"
    cache_home = tmp_path / "cache"
    env = {"XDG_DATA_HOME": str(data_home), "XDG_CACHE_HOME": str(cache_home)}

    # Isolated home: a real ~/.local/share/wLib would win as the legacy library.
    assert get_data_dir(
        platform="linux", environ=env, home=str(tmp_path / "home")
    ) == os.path.join(str(data_home), "wLib")
    assert get_cache_root(platform="linux", environ=env) == str(cache_home)


def test_linux_paths_preserve_home_fallbacks(tmp_path):
    assert get_data_dir(
        platform="linux", environ={}, home=str(tmp_path)
    ) == os.path.join(str(tmp_path), ".local", "share", "wLib")


def test_linux_xdg_data_home_keeps_existing_legacy_library(tmp_path):
    home = tmp_path / "home"
    legacy_dir = home / ".local" / "share" / "wLib"
    legacy_dir.mkdir(parents=True)
    xdg_home = tmp_path / "xdg-data"
    env = {"XDG_DATA_HOME": str(xdg_home)}

    assert get_data_dir(platform="linux", environ=env, home=str(home)) == str(
        legacy_dir
    )

    (xdg_home / "wLib").mkdir(parents=True)
    assert get_data_dir(platform="linux", environ=env, home=str(home)) == str(
        xdg_home / "wLib"
    )


def test_explicit_path_overrides_isolate_smoke_runtime(tmp_path):
    data_dir = tmp_path / "isolated-data"
    cache_dir = tmp_path / "isolated-cache"
    env = {"WLIB_DATA_DIR": str(data_dir), "WLIB_CACHE_DIR": str(cache_dir)}

    assert get_data_dir(platform="linux", environ=env) == str(data_dir)
    assert get_cache_root(platform="linux", environ=env) == str(cache_dir)


def test_wlib_cache_dir_sits_inside_the_cache_root(tmp_path):
    env = {"XDG_CACHE_HOME": str(tmp_path / "xdg-cache")}

    assert get_cache_dir(platform="linux", environ=env) == str(
        tmp_path / "xdg-cache" / "wLib"
    )


def test_legacy_browser_dirs_only_include_app_owned_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("WLIB_PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "shared"))
    assert get_legacy_browser_dirs() == [
        str(tmp_path / "data" / "browser_session"),
        str(tmp_path / "data" / "playwright"),
    ]
    assert "playwright_browsers_path" not in get_platform_capabilities()


def test_platform_capabilities_hide_linux_mutations_on_windows(monkeypatch, tmp_path):
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    capabilities = get_platform_capabilities("win32")

    assert capabilities["platform"] == "windows"
    assert capabilities["native_windows_launch"] is True
    assert capabilities["wine_proton"] is False
    assert capabilities["japanese_locale"] is True
    assert capabilities["runtime_installers"] is False
    assert capabilities["rpgmaker_linux"] is False
    assert capabilities["launch_modes"] == ["auto"]
    assert "custom" in get_platform_capabilities("linux")["launch_modes"]


def test_japanese_locale_capability(monkeypatch, tmp_path):
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    assert get_platform_capabilities("linux")["japanese_locale"] is True
    assert get_platform_capabilities("win32")["japanese_locale"] is True
    assert get_platform_capabilities("darwin")["japanese_locale"] is False


def test_open_windows_system_target_platform_parameter():
    from core.host_platform import open_windows_system_target

    opened, error = open_windows_system_target("https://example.com", platform="linux")
    assert opened is False
    assert "Windows system associations are unavailable" in error


def _simulate_flatpak(monkeypatch, enabled=True):
    import core.host_platform as host_platform

    real_isfile = os.path.isfile

    def _isfile(path):
        if path == host_platform.FLATPAK_INFO_PATH:
            return enabled
        try:
            return real_isfile(path)
        except OSError:
            return False

    monkeypatch.setattr(os.path, "isfile", _isfile)
    monkeypatch.setattr(host_platform.os.path, "isfile", _isfile)


def test_is_flatpak_false_outside_sandbox(monkeypatch):
    from core.host_platform import is_flatpak

    _simulate_flatpak(monkeypatch, enabled=False)
    assert is_flatpak() is False


def test_is_flatpak_true_inside_sandbox(monkeypatch):
    from core.host_platform import is_flatpak

    _simulate_flatpak(monkeypatch, enabled=True)
    assert is_flatpak() is True


@pytest.mark.parametrize(
    ("helper_name", "var", "fallback_parts"),
    [
        ("host_data_home", "XDG_DATA_HOME", (".local", "share")),
        ("host_config_home", "XDG_CONFIG_HOME", (".config",)),
    ],
)
def test_host_xdg_home_helpers(monkeypatch, tmp_path, helper_name, var, fallback_parts):
    import core.host_platform as host_platform

    helper = getattr(host_platform, helper_name)
    home = str(tmp_path / "home")
    fallback = os.path.join(home, *fallback_parts)
    host_dir = os.path.join(str(tmp_path), "host-xdg")
    sandbox_dir = os.path.join(str(tmp_path), "sandbox-xdg")
    host_var = f"HOST_{var}"

    # Flatpak: reads HOST_XDG_*, ignores sandbox XDG_*, falls back to home.
    monkeypatch.setattr(host_platform, "is_flatpak", lambda: True)
    assert helper({host_var: host_dir, var: sandbox_dir}, home) == host_dir
    assert helper({var: sandbox_dir}, home) == fallback
    assert helper({}, home) == fallback
    assert helper({host_var: os.path.join("relative", "xdg")}, home) == fallback
    assert helper({host_var: "   "}, home) == fallback

    # Non-Flatpak: reads XDG_*, ignores HOST_XDG_*, falls back to home.
    monkeypatch.setattr(host_platform, "is_flatpak", lambda: False)
    assert helper({var: host_dir, host_var: sandbox_dir}, home) == host_dir
    assert helper({host_var: sandbox_dir}, home) == fallback
    assert helper({}, home) == fallback
    assert helper({var: os.path.join("relative", "xdg")}, home) == fallback
    assert helper({var: "   "}, home) == fallback


def test_host_command_identity_outside_flatpak(monkeypatch):
    from core.host_platform import host_command

    _simulate_flatpak(monkeypatch, enabled=False)
    monkeypatch.setenv("WINEPREFIX", "/prefix")
    cmd = ["wine", "/games/game.exe"]
    assert host_command(cmd, env={"WINEPREFIX": "/prefix"}, cwd="/games") == cmd
    assert host_command(cmd, supervise=True) == cmd


def test_host_command_flatpak_argv_shape(monkeypatch):
    from core.host_platform import host_command

    _simulate_flatpak(monkeypatch, enabled=True)
    monkeypatch.delenv("WINEPREFIX", raising=False)
    argv = host_command(
        ["wine", "/games/game.exe"],
        env={"WINEPREFIX": "/prefix"},
        cwd="/games",
    )
    assert argv[:7] == [
        "env",
        "-u",
        "LD_LIBRARY_PATH",
        "flatpak-spawn",
        "--host",
        "--watch-bus",
        "--directory=/games",
    ]
    assert "--env=WINEPREFIX=/prefix" in argv
    assert argv[-2:] == ["wine", "/games/game.exe"]
    assert argv[argv.index("--") + 1] == "wine"


def test_host_command_flatpak_defaults_to_home_directory(monkeypatch, tmp_path):
    """Without --directory the host portal gets the sandbox cwd (/app/lib/wlib)
    and refuses to start the command (issue 87)."""
    from core.host_platform import host_command

    _simulate_flatpak(monkeypatch, enabled=True)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for argv in (host_command(["bwrap", "--version"]), host_command(["x"], cwd="")):
        assert argv[5:7] == ["--watch-bus", f"--directory={tmp_path}"]


@pytest.mark.parametrize("probe", ["which", "layout", "x11"])
def test_host_probes_in_flatpak_pass_home_directory(monkeypatch, tmp_path, probe):
    import core.host_platform as host_platform

    _simulate_flatpak(monkeypatch, enabled=True)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    done = MagicMock(returncode=0, stdout="")
    with patch("subprocess.run", return_value=done) as run:
        if probe == "which":
            _ = host_platform.host_which("bwrap")
        elif probe == "layout":
            _ = host_platform.host_system_layout()
        else:
            _ = host_platform.host_x11_sockets()
    argv = run.call_args.args[0]
    assert argv[3:6] == ["flatpak-spawn", "--host", f"--directory={tmp_path}"]


def test_host_command_forwards_env_diff_only(monkeypatch):
    from core.host_platform import host_command

    _simulate_flatpak(monkeypatch, enabled=True)
    monkeypatch.setenv("KEEP", "same")
    monkeypatch.setenv("CHANGED", "old")
    argv = host_command(
        ["winetricks", "-q", "corefonts"],
        env={
            "KEEP": "same",
            "CHANGED": "new",
            "WINEPREFIX": "/prefix",
            "LD_LIBRARY_PATH": "/sandbox/lib",
            "QT_QPA_PLATFORM": "xcb",
            "PYTHONHOME": "/sandbox/python",
            "FLATPAK_ID": "io.github.kirin_3.wLib",
            "QTWEBENGINE_DISABLE_SANDBOX": "1",
        },
    )
    assert "--env=KEEP=same" not in argv
    assert "--env=CHANGED=new" in argv
    assert "--env=WINEPREFIX=/prefix" in argv
    for blocked in (
        "LD_LIBRARY_PATH",
        "QT_QPA_PLATFORM",
        "PYTHONHOME",
        "FLATPAK_ID",
        "QTWEBENGINE_DISABLE_SANDBOX",
    ):
        assert not any(part.startswith(f"--env={blocked}=") for part in argv), blocked


def test_host_command_supervisor_wrapping(monkeypatch):
    from core.host_platform import host_command

    _simulate_flatpak(monkeypatch, enabled=True)
    monkeypatch.delenv("WINEPREFIX", raising=False)
    argv = host_command(
        ["wine", "/games/game.exe"],
        env={"WINEPREFIX": "/prefix"},
        supervise=True,
    )
    assert argv[:6] == [
        "env",
        "-u",
        "LD_LIBRARY_PATH",
        "flatpak-spawn",
        "--host",
        "--watch-bus",
    ]
    sep = argv.index("--")
    inner = argv[sep + 1 :]
    assert inner[0:4] == ["sh", "-c", inner[2], "sh"]
    assert "setsid" in inner[2]
    assert "kill -TERM" in inner[2]
    assert inner[4:] == ["wine", "/games/game.exe"]


def _simulate_gaming_mode(monkeypatch, tmp_path, *, reaper=True):
    """A Flatpak that Steam started in Gaming Mode as shortcut 12345."""
    from core import steam_env

    _simulate_flatpak(monkeypatch, enabled=True)
    steam_reaper = tmp_path / "ubuntu12_32" / "reaper"
    if reaper:
        steam_reaper.parent.mkdir()
        steam_reaper.write_text("")
        steam_reaper.chmod(0o755)
    monkeypatch.setattr(steam_env, "steam_root", lambda: tmp_path)
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "gamescope")
    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.setenv("GAMESCOPE_WAYLAND_DISPLAY", "gamescope-0")
    monkeypatch.setenv("SteamGameId", str(12345 << 32 | 0x02000000))
    return str(steam_reaper)


def test_host_command_gaming_mode_passes_the_display_and_steam_app(
    monkeypatch, tmp_path
):
    """SteamOS starts Flatpak's session helper without DISPLAY, and gamescope
    hides windows that it cannot tie to the app Steam started."""
    from core.host_platform import host_command

    reaper = _simulate_gaming_mode(monkeypatch, tmp_path)
    monkeypatch.setenv("KEEP", "same")
    argv = host_command(["game"], env=dict(os.environ), supervise=True)
    assert "--env=DISPLAY=:1" in argv
    assert "--env=GAMESCOPE_WAYLAND_DISPLAY=gamescope-0" in argv
    assert "--env=XDG_CURRENT_DESKTOP=gamescope" in argv
    assert "--env=KEEP=same" not in argv
    # Inside the supervisor, so Stop ends the reaper with the game.
    assert argv[-5:] == [reaper, "SteamLaunch", "AppId=12345", "--", "game"]
    # Short helper commands open no window.
    assert reaper not in host_command(["game"], env=dict(os.environ))


def test_host_command_gaming_mode_without_steam_app(monkeypatch, tmp_path):
    from core.host_platform import host_command

    _ = _simulate_gaming_mode(monkeypatch, tmp_path, reaper=False)
    argv = host_command(["game"], env=dict(os.environ), supervise=True)
    assert "--env=DISPLAY=:1" in argv
    assert argv[-2:] == ["sh", "game"]


def test_host_command_desktop_leaves_the_display_to_the_host(monkeypatch, tmp_path):
    from core.host_platform import host_command

    reaper = _simulate_gaming_mode(monkeypatch, tmp_path)
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    monkeypatch.delenv("GAMESCOPE_WAYLAND_DISPLAY")
    for name in list(os.environ):
        if name.startswith("STEAM_GAMESCOPE_"):
            monkeypatch.delenv(name)
    argv = host_command(["game"], env=dict(os.environ), supervise=True)
    assert "--env=DISPLAY=:1" not in argv
    assert reaper not in argv


@pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("setsid") is None,
    reason="needs a POSIX sh and util-linux setsid",
)
def test_host_supervisor_script_tracks_group_and_stops_it():
    import signal
    import subprocess
    import time

    from core.host_platform import _HOST_SUPERVISOR_SCRIPT

    def supervise(*cmd: str) -> subprocess.Popen[bytes]:
        return subprocess.Popen(["sh", "-c", _HOST_SUPERVISOR_SCRIPT, "sh", *cmd])

    # Launcher stub exits at once; its child keeps the group alive.
    start = time.monotonic()
    proc = supervise("sh", "-c", "sleep 2 & exit 0")
    assert proc.wait(timeout=10) == 0
    assert time.monotonic() - start >= 1.5

    # SIGTERM stops the group, escalating to SIGKILL for children ignoring TERM.
    proc = supervise("sh", "-c", "trap '' TERM; sleep 60")
    time.sleep(1.5)
    proc.send_signal(signal.SIGTERM)
    _ = proc.wait(timeout=10)


def test_host_which_outside_flatpak_uses_path(monkeypatch):
    import core.host_platform as host_platform

    _simulate_flatpak(monkeypatch, enabled=False)
    monkeypatch.setattr(host_platform.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert host_platform.host_which("wine") == "/usr/bin/wine"


def test_host_which_inside_flatpak_hit_and_miss(monkeypatch):
    import core.host_platform as host_platform

    _simulate_flatpak(monkeypatch, enabled=True)

    hit = MagicMock(returncode=0, stdout="/usr/bin/wine\n")
    with patch("subprocess.run", return_value=hit) as run:
        assert host_platform.host_which("wine") == "/usr/bin/wine"
        argv = run.call_args.args[0]
        assert argv[:8] == [
            "env",
            "-u",
            "LD_LIBRARY_PATH",
            "flatpak-spawn",
            "--host",
            f"--directory={os.path.expanduser('~')}",
            "sh",
            "-lc",
        ]
        for folder in (
            "$HOME/.local/bin",
            "$HOME/.nix-profile/bin",
            "/nix/var/nix/profiles/default/bin",
            "/home/linuxbrew/.linuxbrew/bin",
            "/run/current-system/sw/bin",
        ):
            assert folder in argv[8]
        assert argv[-2:] == ["sh", "wine"]
        assert run.call_args.kwargs["timeout"] == 10

    miss = MagicMock(returncode=1, stdout="")
    with patch("subprocess.run", return_value=miss):
        assert host_platform.host_which("missing-tool") is None

    with patch("subprocess.run", side_effect=OSError("no spawn")):
        assert host_platform.host_which("wine") is None

    with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("lookup", 10)):
        assert host_platform.host_which("wine") is None


def test_companion_capability():
    from core.host_platform import get_platform_capabilities

    assert get_platform_capabilities("linux")["companion_tools"] is True
    assert get_platform_capabilities("win32")["companion_tools"] is False


def test_host_which_inside_flatpak_ignores_login_profile_output(monkeypatch):
    import core.host_platform as host_platform

    _simulate_flatpak(monkeypatch, enabled=True)

    noisy = MagicMock(returncode=0, stdout="Welcome back!\n/usr/bin/unrar\n")
    with patch("subprocess.run", return_value=noisy):
        assert host_platform.host_which("unrar") == "/usr/bin/unrar"

    no_path = MagicMock(returncode=0, stdout="Welcome back!\n")
    with patch("subprocess.run", return_value=no_path):
        assert host_platform.host_which("unrar") is None


def _frozen_bundle(monkeypatch, tmp_path):
    bundle = tmp_path / "_internal"
    (bundle / "PyQt6" / "Qt6" / "plugins").mkdir(parents=True)
    (bundle / "PyQt6" / "Qt6" / "qml").mkdir(parents=True)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    return bundle


def test_host_open_env_removes_bundled_qt_paths(monkeypatch, tmp_path):
    from core.host_platform import host_open_env

    bundle = _frozen_bundle(monkeypatch, tmp_path)
    env = host_open_env(
        {
            "QT_PLUGIN_PATH": str(bundle / "PyQt6" / "Qt6" / "plugins"),
            "QML2_IMPORT_PATH": str(bundle / "PyQt6" / "Qt6" / "qml"),
            "LD_LIBRARY_PATH": str(bundle),
            "LD_LIBRARY_PATH_ORIG": "/host/lib",
            "HOME": "/home/user",
        }
    )

    assert env == {"LD_LIBRARY_PATH": "/host/lib", "HOME": "/home/user"}


def test_host_open_env_keeps_user_qt_paths_in_dev_mode(monkeypatch):
    from core.host_platform import host_open_env

    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    env = host_open_env({"QT_PLUGIN_PATH": "/opt/myqt/plugins"})

    assert env["QT_PLUGIN_PATH"] == "/opt/myqt/plugins"


def test_host_open_env_keeps_only_user_entries_of_mixed_path(monkeypatch, tmp_path):
    from core.host_platform import host_open_env

    bundle = _frozen_bundle(monkeypatch, tmp_path)
    appdir = tmp_path / "mount"
    appdir.mkdir()
    value = os.pathsep.join(
        [
            "/opt/myqt/plugins",
            str(bundle / "PyQt6" / "Qt6" / "plugins"),
            str(appdir / "usr" / "plugins"),
        ]
    )
    env = host_open_env({"QT_PLUGIN_PATH": value, "APPDIR": str(appdir)})

    assert env["QT_PLUGIN_PATH"] == "/opt/myqt/plugins"
    assert "APPDIR" not in env


def test_host_open_env_removes_only_owned_values(monkeypatch):
    from core.host_platform import WLIB_OWNED_ENV, host_open_env, mark_wlib_owned

    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    owned = {
        "QT_QPA_PLATFORM": "xcb",
        "QT_QUICK_BACKEND": "software",
        "WLIB_QPA_PLATFORM": "xcb",
    }
    mark_wlib_owned(owned, "QT_QPA_PLATFORM")
    mark_wlib_owned(owned, "QT_QUICK_BACKEND")
    mark_wlib_owned(owned, "QT_QPA_PLATFORM")
    assert owned[WLIB_OWNED_ENV] == "QT_QPA_PLATFORM,QT_QUICK_BACKEND"
    assert host_open_env(owned) == {}

    user = host_open_env({"QT_QPA_PLATFORM": "wayland", "QT_QUICK_BACKEND": "rhi"})
    assert user == {"QT_QPA_PLATFORM": "wayland", "QT_QUICK_BACKEND": "rhi"}


def test_host_open_env_drops_only_empty_style_override(monkeypatch):
    from core.host_platform import host_open_env

    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    assert "QT_STYLE_OVERRIDE" not in host_open_env({"QT_STYLE_OVERRIDE": ""})
    assert host_open_env({"QT_STYLE_OVERRIDE": "kvantum"}) == {
        "QT_STYLE_OVERRIDE": "kvantum"
    }


def _opener_process(*returncodes):
    process = MagicMock()
    process.poll.side_effect = list(returncodes)
    return process


@pytest.fixture
def host_openers(monkeypatch):
    import core.host_platform as host_platform

    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    monkeypatch.setattr(host_platform, "OPENER_START_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(host_platform, "_OPENER_POLL_SECONDS", 0.01)
    installed = {"xdg-open", "gio", "kde-open"}
    monkeypatch.setattr(
        "shutil.which",
        lambda name, path=None: f"/usr/bin/{name}" if name in installed else None,
    )
    return host_platform


def test_open_on_host_returns_at_once_on_exit_zero(host_openers):
    with patch("subprocess.Popen", return_value=_opener_process(0)) as popen:
        assert host_openers.open_on_host("/games/g", "none") == (True, "")
    popen.assert_called_once()
    assert popen.call_args.args[0] == ["/usr/bin/xdg-open", "/games/g"]
    assert popen.call_args.kwargs["start_new_session"] is True


def test_open_on_host_falls_back_after_early_failure(host_openers):
    processes = [_opener_process(None, 4), _opener_process(0)]
    with patch("subprocess.Popen", side_effect=processes) as popen:
        assert host_openers.open_on_host("https://f95zone.to/t", "none") == (True, "")
    assert [call.args[0] for call in popen.call_args_list] == [
        ["/usr/bin/xdg-open", "https://f95zone.to/t"],
        ["/usr/bin/gio", "open", "https://f95zone.to/t"],
    ]


def test_open_on_host_counts_running_opener_as_started(host_openers):
    running = MagicMock()
    running.poll.return_value = None
    with (
        patch("subprocess.Popen", return_value=running) as popen,
        patch("threading.Thread") as thread,
    ):
        assert host_openers.open_on_host("/games/g", "none") == (True, "")
    popen.assert_called_once()
    assert thread.call_args.kwargs["target"] is running.wait
    thread.return_value.start.assert_called_once()


def test_open_on_host_reports_every_failure(host_openers, in_language):
    processes = [_opener_process(4), _opener_process(2), _opener_process(-6)]
    with patch("subprocess.Popen", side_effect=processes):
        opened, error = host_openers.open_on_host("/games/g", "none")
    assert opened is False
    assert error == (
        "xdg-open exited with code 4; gio exited with code 2; "
        "kde-open exited with code -6"
    )
    assert in_language()(error) == (
        "⟦xdg-open exited with code 4⟧; ⟦gio exited with code 2⟧; "
        "⟦kde-open exited with code -6⟧"
    )


@pytest.mark.parametrize(
    "spawn_error",
    [OSError("denied"), ValueError("embedded null byte"), subprocess.SubprocessError()],
)
def test_open_on_host_falls_back_after_spawn_error(host_openers, spawn_error):
    with patch(
        "subprocess.Popen", side_effect=[spawn_error, _opener_process(0)]
    ) as popen:
        assert host_openers.open_on_host("/games/g", "none") == (True, "")
    assert popen.call_count == 2


def test_open_on_host_without_openers(host_openers, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name, path=None: None)
    with patch("subprocess.Popen") as popen:
        assert host_openers.open_on_host("/games/g", "No opener") == (
            False,
            "No opener",
        )
    popen.assert_not_called()


def test_open_on_host_uses_clean_environment(host_openers, monkeypatch, tmp_path):
    bundle = _frozen_bundle(monkeypatch, tmp_path)
    monkeypatch.setenv("QT_PLUGIN_PATH", str(bundle / "PyQt6" / "Qt6" / "plugins"))
    monkeypatch.setenv("WLIB_OWNED_ENV", "QT_QPA_PLATFORM")
    monkeypatch.setenv("QT_QPA_PLATFORM", "xcb")
    with patch("subprocess.Popen", return_value=_opener_process(0)) as popen:
        assert host_openers.open_on_host("/games/g", "none")[0] is True
    env = popen.call_args.kwargs["env"]
    assert "QT_PLUGIN_PATH" not in env
    assert "QT_QPA_PLATFORM" not in env
    assert "WLIB_OWNED_ENV" not in env


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_host_open_env_drops_wlib_software_rendering(monkeypatch, platform):
    from core.host_platform import host_open_env
    from core.render_mode import RenderDecision, apply_render_decision

    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    monkeypatch.setattr(sys, "platform", platform)
    env: dict[str, str] = {"HOME": "/h"}
    apply_render_decision(env, RenderDecision("software", "fallback"))
    env["WLIB_GPU_REASON"] = "fallback:software"
    env["WLIB_OWNED_ENV"] += ",WLIB_GPU_REASON"
    assert host_open_env(env) == {"HOME": "/h"}
    # A value the user set stays.
    user = host_open_env({"HOME": "/h", "QT_QUICK_BACKEND": "software"})
    assert user == {"HOME": "/h", "QT_QUICK_BACKEND": "software"}


def test_launch_browser_on_host_uses_clean_environment(
    host_openers, monkeypatch, tmp_path
):
    bundle = _frozen_bundle(monkeypatch, tmp_path)
    monkeypatch.setenv("QT_PLUGIN_PATH", str(bundle / "PyQt6" / "Qt6" / "plugins"))
    monkeypatch.setenv("WLIB_OWNED_ENV", "QT_QPA_PLATFORM")
    monkeypatch.setenv("QT_QPA_PLATFORM", "xcb")
    monkeypatch.setattr(host_openers, "is_flatpak", lambda: False)

    with patch("subprocess.Popen", return_value=_opener_process(0)) as popen:
        opened, error = host_openers.launch_browser_on_host(
            ["/usr/lib/librewolf/librewolf", "--private-window", "https://example.com"],
            label="LibreWolf",
        )
    assert (opened, error) == (True, "")
    assert popen.call_args.args[0] == [
        "/usr/lib/librewolf/librewolf",
        "--private-window",
        "https://example.com",
    ]
    env = popen.call_args.kwargs["env"]
    assert "QT_PLUGIN_PATH" not in env
    assert "QT_QPA_PLATFORM" not in env
    assert "WLIB_OWNED_ENV" not in env


def test_launch_browser_on_host_wraps_with_host_command_in_flatpak(
    host_openers, monkeypatch
):
    monkeypatch.setattr(host_openers, "is_flatpak", lambda: True)
    with patch("subprocess.Popen", return_value=_opener_process(0)) as popen:
        opened, error = host_openers.launch_browser_on_host(
            ["/usr/bin/vivaldi-stable", "https://example.com"], label="Vivaldi"
        )
    assert (opened, error) == (True, "")
    cmd = popen.call_args.args[0]
    assert "flatpak-spawn" in cmd
    assert "--host" in cmd
    # --watch-bus would close the browser when wLib quits.
    assert "--watch-bus" not in cmd
    assert cmd[-2:] == ["/usr/bin/vivaldi-stable", "https://example.com"]


def test_launch_browser_on_windows_passes_no_console_window(monkeypatch):
    import core.host_platform as host_platform

    monkeypatch.setattr(host_platform, "is_windows", lambda platform=None: True)
    with patch("subprocess.Popen") as popen:
        opened, error = host_platform.launch_browser_on_windows(
            [r"C:\Edge\msedge.exe", "--inprivate", "https://example.com"]
        )
    assert (opened, error) == (True, "")
    popen.assert_called_once()
    assert popen.call_args.args[0] == [
        r"C:\Edge\msedge.exe",
        "--inprivate",
        "https://example.com",
    ]
    assert popen.call_args.kwargs["creationflags"] == host_platform.no_console_window()
    assert popen.call_args.kwargs["creationflags"] != 0


def test_the_windows_cache_does_not_follow_the_data_folder(tmp_path: Path) -> None:
    """Qt always writes its caches to `%LOCALAPPDATA%\\wLib\\cache`."""
    env = {"LOCALAPPDATA": str(tmp_path)}
    chosen = tmp_path / "drive"
    chosen.mkdir()
    (chosen / "wlib.db").touch()
    (tmp_path / "wLib").mkdir()
    data_folder.write_choice(str(tmp_path / "wLib"), str(chosen))
    data_folder.forget_choices()
    try:
        assert get_data_dir(platform="win32", environ=env) == str(chosen)
        assert get_cache_root(platform="win32", environ=env) == str(
            tmp_path / "wLib" / "cache"
        )
    finally:
        data_folder.forget_choices()


# --- the languages of the computer --------------------------------------------


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({"LANG": "tr_TR.UTF-8"}, ["tr-TR"]),
        ({"LANG": "tr_TR.UTF-8", "LC_MESSAGES": "de_DE.UTF-8"}, ["de-DE"]),
        (
            {"LANG": "tr_TR.UTF-8", "LC_MESSAGES": "de_DE", "LC_ALL": "fr_FR"},
            ["fr-FR"],
        ),
        ({"LANG": "tr_TR", "LC_ALL": ""}, ["tr-TR"]),
        (
            {"LANG": "de_AT.UTF-8", "LANGUAGE": "de_AT:de:en_US"},
            ["de-AT", "de", "en-US"],
        ),
        ({"LANG": "de_AT.UTF-8@euro"}, ["de-AT"]),
        ({"LANG": "sr_RS.UTF-8@latin"}, ["sr-Latn-RS"]),
        ({"LANG": "de_DE.UTF-8", "LANGUAGE": "C:de"}, ["en"]),
        ({"LANG": "C.UTF-8", "LANGUAGE": "de"}, []),
        ({"LANG": "POSIX"}, []),
        ({"LC_ALL": "C", "LANG": "de_DE.UTF-8"}, []),
        ({"LANGUAGE": "de"}, []),
        ({}, []),
    ],
)
def test_the_languages_of_a_linux_computer(env, expected):
    from core.host_platform import preferred_languages

    assert preferred_languages(platform="linux", environ=env) == expected


def test_the_languages_of_a_windows_computer(monkeypatch, capsys):
    import ctypes
    from types import SimpleNamespace

    from core.host_platform import preferred_languages

    names = "de-AT\0en-US\0\0"
    calls = []
    works = True

    def get_languages(flags, count, buffer, size):
        calls.append((flags, buffer is not None))
        if not works:
            return 0
        if buffer is not None:
            ctypes.memmove(
                buffer, ctypes.create_unicode_buffer(names), ctypes.sizeof(buffer)
            )
        count._obj.value = 2
        size._obj.value = len(names)
        return 1

    kernel32 = SimpleNamespace(GetUserPreferredUILanguages=get_languages)
    monkeypatch.setattr(ctypes, "WinDLL", lambda _name: kernel32, raising=False)
    assert preferred_languages(platform="win32", environ={"LANG": "tr_TR"}) == [
        "de-AT",
        "en-US",
    ]
    assert calls == [(8, False), (8, True)]
    works = False
    assert preferred_languages(platform="win32") == []

    def broken(_name):
        raise OSError("no such DLL")

    monkeypatch.setattr(ctypes, "WinDLL", broken, raising=False)
    assert preferred_languages(platform="win32") == []
    assert "Could not read the languages of Windows" in capsys.readouterr().out

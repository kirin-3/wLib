# SPDX-License-Identifier: GPL-3.0-or-later
"""EasyRPG in Auto Detect, the launch command and the per-game choice (task 5.4)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core import easyrpg
from core.rpgmaker_runner import resolve_auto_runtime


def _rm2k_game(root: Path, *extra: str) -> Path:
    game = root / "rm2k3 game"
    game.mkdir()
    for name in ("RPG_RT.exe", "RPG_RT.ldb", "RPG_RT.lmt", *extra):
        (game / name).write_bytes(b"x")
    return game / "RPG_RT.exe"


@pytest.fixture
def linux(monkeypatch):
    monkeypatch.setattr("core.rpgmaker_runner.is_linux", lambda: True)
    monkeypatch.setattr(easyrpg, "get_host_name", lambda _platform=None: "linux")


@pytest.mark.parametrize(
    ("options", "reason"),
    [
        ({}, ""),
        ({"easyrpg_mode": "on"}, ""),
        ({"easyrpg_mode": "off"}, "easyrpg_off"),
        ({"easyrpg_mode": "OFF"}, "easyrpg_off"),
        ({"auto_inject_ce": True}, "wine_settings"),
        ({"custom_prefix": "/pfx"}, "wine_settings"),
        ({"proton_version": "/proton"}, "wine_settings"),
        ({"easyrpg_available": False}, "easyrpg_missing"),
    ],
)
def test_auto_detect_reasons(tmp_path, linux, options, reason):
    exe = _rm2k_game(tmp_path)
    kwargs = {"easyrpg_available": True, "runner_available": True, **options}
    result = resolve_auto_runtime(str(exe), **kwargs)
    assert result == {
        "runtime": "default" if reason else "easyrpg",
        "engine": "rm2k",
        "reason": reason,
    }


def test_auto_detect_keeps_dynrpg_games_on_wine(tmp_path, linux):
    exe = _rm2k_game(tmp_path, "DynLoader.dll")
    result = resolve_auto_runtime(str(exe), easyrpg_available=True)
    assert result["reason"] == "dynrpg"


def test_auto_detect_reads_the_player_status_when_not_given(
    tmp_path, linux, monkeypatch
):
    from core.database import init_db

    init_db()
    exe = _rm2k_game(tmp_path)
    monkeypatch.setattr(easyrpg, "host_which", lambda _name: "/usr/bin/easyrpg-player")
    assert resolve_auto_runtime(str(exe))["runtime"] == "easyrpg"
    monkeypatch.setattr(easyrpg, "host_which", lambda _name: None)
    assert resolve_auto_runtime(str(exe))["reason"] == "easyrpg_missing"


def test_other_games_are_unchanged(tmp_path, linux):
    game = tmp_path / "plain"
    game.mkdir()
    (game / "Game.exe").write_bytes(b"MZ")
    result = resolve_auto_runtime(
        str(game / "Game.exe"), easyrpg_available=True, runner_available=True
    )
    assert result["reason"] == "not_rpgmaker"


def test_launch_modes_are_unchanged():
    from core.database import CANONICAL_LAUNCH_MODES

    assert CANONICAL_LAUNCH_MODES == (
        "auto",
        "native",
        "wine_proton",
        "custom",
        "rpgmaker_linux",
    )


def _settings(values):
    return lambda key, *_args: values.get(key, "")


@pytest.mark.skipif(sys.platform == "win32", reason="Linux launch path")
def test_linux_auto_launch_builds_the_easyrpg_command(tmp_path, monkeypatch):
    from core.launcher import Launcher

    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr("core.rpgmaker_runner.is_linux", lambda: True)
    exe = _rm2k_game(tmp_path)
    player = tmp_path / "player" / "easyrpg-player"
    player.parent.mkdir()
    _ = player.write_bytes(b"x")
    player.chmod(0o755)
    rtp = tmp_path / "rtp2003"
    rtp.mkdir()
    settings = _settings(
        {"easyrpg_player_path": str(player), "easyrpg_rtp_2003": str(rtp)}
    )
    monkeypatch.setattr("core.launcher.get_setting", settings)
    monkeypatch.setattr("core.database.get_setting", settings)
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        popen.return_value = MagicMock(pid=4242)
        result = Launcher().launch(
            str(exe), "--encoding 932", launch_mode="auto", game_id=7
        )
    assert result["success"] is True, result
    command = popen.call_args.args[0]
    assert command[-5:] == [
        str(player),
        "--project-path",
        str(exe.parent),
        "--encoding",
        "932",
    ]
    env = popen.call_args.kwargs["env"]
    assert env["RPG2K3_RTP_PATH"] == str(rtp)
    assert "RPG2K_RTP_PATH" not in env
    assert popen.call_args.kwargs["cwd"] == str(exe.parent)


@pytest.mark.skipif(sys.platform == "win32", reason="Linux launch path")
def test_linux_easyrpg_off_runs_through_wine(tmp_path, monkeypatch):
    from core.database import init_db

    init_db()
    from core.launcher import Launcher

    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr("core.rpgmaker_runner.is_linux", lambda: True)
    exe = _rm2k_game(tmp_path)
    calls: list[str] = []
    launcher = Launcher()
    monkeypatch.setattr(
        easyrpg,
        "easyrpg_status",
        lambda *_a, **_k: calls.append("status") or {"available": True},
    )
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        popen.return_value = MagicMock(pid=1)
        _ = launcher.launch(str(exe), launch_mode="auto", game_id=7, easyrpg_mode="off")
    command = popen.call_args.args[0] if popen.call_args else []
    assert "--project-path" not in command


@pytest.mark.skipif(sys.platform == "win32", reason="Linux launch path")
def test_percent_command_wraps_the_player(tmp_path, monkeypatch):
    from core.launcher import Launcher

    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr("core.rpgmaker_runner.is_linux", lambda: True)
    exe = _rm2k_game(tmp_path)
    monkeypatch.setattr(easyrpg, "host_which", lambda _name: "/usr/bin/easyrpg-player")
    monkeypatch.setattr("core.launcher.get_setting", _settings({}))
    monkeypatch.setattr("core.database.get_setting", _settings({}))
    monkeypatch.setattr(easyrpg, "default_rtp_2003", lambda prefix=None: "")
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        popen.return_value = MagicMock(pid=1)
        result = Launcher().launch(
            str(exe), "taskset -c 0 %command% --window", launch_mode="auto", game_id=7
        )
    assert result["success"] is True, result
    command = popen.call_args.args[0]
    assert command[-7:] == [
        "taskset",
        "-c",
        "0",
        "/usr/bin/easyrpg-player",
        "--project-path",
        str(exe.parent),
        "--window",
    ]


def test_windows_play_with_easyrpg(monkeypatch):
    from core.launcher import Launcher

    monkeypatch.setattr("core.launcher.is_windows", lambda: True)
    monkeypatch.setattr(easyrpg, "is_rm2k_folder", lambda _folder: True)
    monkeypatch.setattr(
        easyrpg,
        "easyrpg_status",
        lambda *_a, **_k: {
            "available": True,
            "path": r"C:\wLib\easyrpg\0.8.1.1\Player.exe",
            "reason": "",
        },
    )
    monkeypatch.setattr(easyrpg, "rtp_environment", lambda *_a, **_k: ({}, ()))
    with (
        patch("os.path.exists", return_value=True),
        patch("core.launcher.get_setting", return_value=""),
        patch("subprocess.Popen") as popen,
        patch("threading.Thread"),
    ):
        popen.return_value = MagicMock(pid=1)
        result = Launcher().launch(
            r"C:\Games\rm\RPG_RT.exe", easyrpg_mode="on", game_id=3
        )
        assert result["success"] is True, result
        command = popen.call_args.args[0]
        assert command == [
            r"C:\wLib\easyrpg\0.8.1.1\Player.exe",
            "--project-path",
            r"C:\Games\rm",
        ]

        popen.reset_mock()
        result = Launcher().launch(r"C:\Games\rm\RPG_RT.exe", game_id=4)
        assert popen.call_args.args[0] == [r"C:\Games\rm\RPG_RT.exe"]


def test_rtp_environment(tmp_path, monkeypatch):
    monkeypatch.setattr(
        easyrpg, "default_rtp_2003", lambda prefix=None: str(tmp_path / "pfx-rtp")
    )
    assert easyrpg.rtp_environment("", "") == ({}, ())
    (tmp_path / "pfx-rtp").mkdir()
    (tmp_path / "rtp2000").mkdir()
    env, folders = easyrpg.rtp_environment(str(tmp_path / "rtp2000"), "")
    assert env == {
        "RPG2K_RTP_PATH": str(tmp_path / "rtp2000"),
        "RPG2K3_RTP_PATH": str(tmp_path / "pfx-rtp"),
    }
    assert folders == (str(tmp_path / "rtp2000"), str(tmp_path / "pfx-rtp"))
    env, _ = easyrpg.rtp_environment(
        str(tmp_path / "missing"), str(tmp_path / "rtp2000")
    )
    assert env == {"RPG2K3_RTP_PATH": str(tmp_path / "rtp2000")}


def test_easyrpg_mode_column_and_launch_option(monkeypatch):
    from core import database
    from core.database import add_game, get_game, init_db, update_game
    from core.library_backup import LAUNCH_CONFIG_FIELDS

    init_db()
    game_id = add_game("RM2K3", "/g/RPG_RT.exe")
    assert (get_game(game_id) or {})["easyrpg_mode"] == ""
    update_game(game_id, {"easyrpg_mode": " ON "})
    assert (get_game(game_id) or {})["easyrpg_mode"] == "on"
    update_game(game_id, {"easyrpg_mode": "maybe"})
    assert (get_game(game_id) or {})["easyrpg_mode"] == ""
    assert "easyrpg_mode" in LAUNCH_CONFIG_FIELDS
    assert "easyrpg_mode" not in database.SYNC_GAME_COLUMNS

    from core.game_launch import launch_tracked

    game = {"id": 9, "exe_path": "/g/RPG_RT.exe", "easyrpg_mode": "on"}
    monkeypatch.setattr("core.database.get_all_games", lambda: [game])
    monkeypatch.setattr("core.database.list_game_launch_targets", lambda _: [])
    launcher = MagicMock()
    launcher.launch.return_value = {"success": False, "error": "x"}
    _ = launch_tracked(launcher, 9, {"exe_path": "/g/RPG_RT.exe"})
    assert launcher.launch.call_args.kwargs["easyrpg_mode"] == "on"
    game["easyrpg_mode"] = ""
    _ = launch_tracked(launcher, 9, {"exe_path": "/g/RPG_RT.exe"})
    assert "easyrpg_mode" not in launcher.launch.call_args.kwargs


def test_scan_paths_are_os_neutral():
    assert (
        os.path.basename(easyrpg.own_player_path(platform="linux")) == "easyrpg-player"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="bwrap runs only on Linux hosts")
def test_sandboxed_easyrpg_binds_the_player_and_rtp_read_only(monkeypatch, tmp_path):
    from core import game_sandbox
    from core.launcher import Launcher

    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    player_dir = tmp_path / "opt" / "easyrpg"
    player_dir.mkdir(parents=True)
    player = player_dir / "easyrpg-player"
    _ = player.write_bytes(b"x")
    player.chmod(0o755)
    link = home / ".local" / "bin" / "easyrpg-player"
    link.symlink_to(player)
    rtp = tmp_path / "rtp" / "2003"
    rtp.mkdir(parents=True)
    rtp_link = tmp_path / "rtp-link"
    rtp_link.symlink_to(rtp)
    games = tmp_path / "games"
    games.mkdir()
    exe = _rm2k_game(games)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr("core.rpgmaker_runner.is_linux", lambda: True)
    settings = _settings(
        {"easyrpg_player_path": str(link), "easyrpg_rtp_2003": str(rtp_link)}
    )
    monkeypatch.setattr("core.launcher.get_setting", settings)
    monkeypatch.setattr("core.database.get_setting", settings)
    monkeypatch.setattr(
        game_sandbox,
        "get_sandbox_status",
        lambda: {"status": "ready", "path": "/usr/bin/bwrap"},
    )
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        popen.return_value = MagicMock(pid=1)
        result = Launcher().launch(
            str(exe), game_id=33, sandbox_enabled=True, launch_mode="auto"
        )
    assert result["success"], result
    argv = popen.call_args.args[0]
    assert argv[0] == "/usr/bin/bwrap"
    assert argv[-3:] == [str(player), "--project-path", str(exe.parent)]
    assert str(link) not in argv
    triples = [argv[i : i + 3] for i in range(len(argv) - 2)]
    assert ["--ro-bind", str(player_dir), str(player_dir)] in triples
    assert ["--ro-bind", str(rtp), str(rtp)] in triples
    assert [
        "--setenv",
        "RPG2K3_RTP_PATH",
        str(rtp),
    ] in triples or "RPG2K3_RTP_PATH" in (popen.call_args.kwargs.get("env") or {})


@pytest.mark.skipif(sys.platform == "win32", reason="bwrap runs only on Linux hosts")
def test_sandboxed_easyrpg_refuses_a_player_folder_that_exposes_home(
    monkeypatch, tmp_path
):
    from core import game_sandbox
    from core.launcher import Launcher

    home = tmp_path / "home"
    home.mkdir()
    player = home / "easyrpg-player"
    _ = player.write_bytes(b"x")
    player.chmod(0o755)
    games = tmp_path / "games"
    games.mkdir()
    exe = _rm2k_game(games)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("core.launcher.is_windows", lambda: False)
    monkeypatch.setattr("core.rpgmaker_runner.is_linux", lambda: True)
    settings = _settings({"easyrpg_player_path": str(player)})
    monkeypatch.setattr("core.launcher.get_setting", settings)
    monkeypatch.setattr("core.database.get_setting", settings)
    monkeypatch.setattr(easyrpg, "default_rtp_2003", lambda prefix=None: "")
    monkeypatch.setattr(
        game_sandbox,
        "get_sandbox_status",
        lambda: {"status": "ready", "path": "/usr/bin/bwrap"},
    )
    with patch("subprocess.Popen") as popen, patch("threading.Thread"):
        result = Launcher().launch(
            str(exe), game_id=34, sandbox_enabled=True, launch_mode="auto"
        )
    assert result["success"] is False
    assert "home folder" in str(result["error"])
    popen.assert_not_called()


def test_windows_auto_detect_names_the_engine(tmp_path, monkeypatch):
    monkeypatch.setattr("core.rpgmaker_runner.is_linux", lambda: False)
    exe = _rm2k_game(tmp_path)
    assert resolve_auto_runtime(str(exe)) == {
        "runtime": "default",
        "engine": "rm2k",
        "reason": "non_linux",
    }
    other = tmp_path / "x.exe"
    _ = other.write_bytes(b"MZ")
    assert resolve_auto_runtime(str(other))["engine"] == ""

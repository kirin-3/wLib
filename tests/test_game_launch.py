from unittest.mock import MagicMock

import pytest

from core.database import init_db
from core.game_launch import launch_tracked, request_from_game


@pytest.fixture(autouse=True)
def _library_db():
    # request_from_game reads settings from the (isolated) library database.
    init_db()


def test_request_from_game_maps_launch_settings():
    game = {
        "exe_path": "/game.exe",
        "command_line_args": "--test",
        "run_japanese_locale": 1,
        "run_wayland": 1,
        "display_server": "x11",
        "auto_inject_ce": 1,
        "custom_prefix": "/prefix",
        "proton_version": "/proton",
        "launch_mode": "native",
    }
    assert request_from_game(game) == {
        **game,
        "require_tracked": True,
        "run_japanese_locale": True,
        "run_wayland": True,
        "auto_inject_ce": True,
    }


@pytest.mark.parametrize("path", ["", "/game.html", "/game.htm"])
def test_request_refuses_wishlist_and_browser_games(path):
    with pytest.raises(ValueError):
        request_from_game({"exe_path": path, "html_player": "browser"})


def test_early_ticks_and_tool_overrides(monkeypatch):
    game = {
        "id": 7,
        "exe_path": "/game",
        "version": "1",
        "gamemode": "on",
        "mangohud": "off",
        "sandbox_enabled": 1,
        "block_network": 1,
    }
    monkeypatch.setattr("core.database.get_all_games", lambda: [game])
    monkeypatch.setattr("core.database.list_game_launch_targets", lambda _: [])
    monkeypatch.setattr("core.database.start_play_session", lambda *_: 42)
    record = MagicMock(return_value="1")
    monkeypatch.setattr("core.database.record_play_tick", record)
    events = []
    launcher = MagicMock()

    def launch(*args, **kwargs):
        kwargs["on_exit_callback"](12, True)
        return {"success": True}

    launcher.launch.side_effect = launch
    assert launch_tracked(launcher, 7, request_from_game(game), events.append)[
        "success"
    ]
    record.assert_called_once_with(7, 42, 12, True)
    assert events[0]["sessionId"] == 42
    assert launcher.launch.call_args.kwargs["gamemode"] is True
    assert launcher.launch.call_args.kwargs["mangohud"] is False
    assert launcher.launch.call_args.kwargs["sandbox_enabled"] is True
    assert launcher.launch.call_args.kwargs["block_network"] is True


def _launch_kwargs(monkeypatch, game, **overrides):
    monkeypatch.setattr("core.database.get_all_games", lambda: [game])
    monkeypatch.setattr("core.database.list_game_launch_targets", lambda _: [])
    import os

    monkeypatch.setattr(
        "core.game_run_lock.acquire_launch_lock",
        lambda _game_id: os.open(os.devnull, os.O_RDONLY),
    )
    launcher = MagicMock()
    launcher.launch.return_value = {"success": True, "tracks_playtime": False}
    assert launch_tracked(
        launcher, game["id"], {**request_from_game(game), **overrides}
    )["success"]
    return launcher.launch.call_args.kwargs


def test_gamescope_default_follows_global_on(monkeypatch):
    from core.database import update_setting

    update_setting("gamescope_enabled", "true")
    update_setting("gamescope_filter", "fsr")
    kwargs = _launch_kwargs(
        monkeypatch, {"id": 8, "exe_path": "/game", "gamescope": "default"}
    )
    assert kwargs["gamescope"]["filter"] == "fsr"
    assert kwargs["gamescope"]["window_mode"] == "fullscreen"


@pytest.mark.parametrize(
    ("gamescope", "gaming_mode", "request_mode", "mode", "skip"),
    [
        ("default", False, "x11", "auto", "gamescope"),
        ("off", True, "x11", "auto", "Steam Gaming Mode"),
        ("off", False, "x11", "x11", None),
        ("off", False, "default", "wayland", None),
    ],
)
def test_display_mode_with_request_and_gamescope(
    monkeypatch, gamescope, gaming_mode, request_mode, mode, skip
):
    from core.database import update_setting

    monkeypatch.setattr("core.host_platform.is_windows", lambda: False)
    monkeypatch.setattr("core.steam_env.gaming_mode", lambda: gaming_mode)
    update_setting("gamescope_enabled", "true")
    update_setting("game_display_server", "wayland")
    kwargs = _launch_kwargs(
        monkeypatch,
        {
            "id": 8,
            "exe_path": "/game",
            "gamescope": gamescope,
            "display_server": "wayland",
        },
        display_server=request_mode,
    )
    assert kwargs["display_mode"] == mode
    assert kwargs.get("display_mode_skip") == skip


def test_gamescope_off_passes_nothing(monkeypatch):
    from core.database import update_setting

    update_setting("gamescope_enabled", "true")
    kwargs = _launch_kwargs(
        monkeypatch, {"id": 8, "exe_path": "/game", "gamescope": "off"}
    )
    assert "gamescope" not in kwargs


def test_gamescope_on_with_overrides(monkeypatch):
    from core.database import update_setting

    update_setting("gamescope_enabled", "false")
    update_setting("gamescope_args", "--hdr-enabled")
    game = {
        "id": 8,
        "exe_path": "/game",
        "gamescope": "on",
        "gamescope_resolution": "816x624",
        "gamescope_scaler": "integer",
        "gamescope_filter": "",
        "gamescope_args": "--force-grab-cursor",
    }
    kwargs = _launch_kwargs(monkeypatch, game)
    assert kwargs["gamescope"] == {
        "window_mode": "fullscreen",
        "output_resolution": "",
        "game_resolution": "816x624",
        "scaler": "integer",
        "filter": "linear",
        "fps_limit": "",
        "args": ["--hdr-enabled", "--force-grab-cursor"],
    }


def test_final_tick_still_arrives_when_saving_fails(monkeypatch):
    # The Steam runner exits on the final tick; a failed save must not hang it.
    game = {"id": 7, "exe_path": "/game", "version": "1"}
    monkeypatch.setattr("core.database.get_all_games", lambda: [game])
    monkeypatch.setattr("core.database.list_game_launch_targets", lambda _: [])
    monkeypatch.setattr("core.database.start_play_session", lambda *_: 42)
    monkeypatch.setattr(
        "core.database.record_play_tick", MagicMock(side_effect=OSError("disk full"))
    )
    events = []
    launcher = MagicMock()
    launcher.launch.return_value = {"success": True}
    assert launch_tracked(launcher, 7, request_from_game(game), events.append)[
        "success"
    ]
    on_exit = launcher.launch.call_args.kwargs["on_exit_callback"]
    on_exit(30, False)
    assert events == []
    on_exit(12, True)
    assert events == [
        {
            "gameId": 7,
            "delta": 0,
            "isFinal": True,
            "lastPlayedVersion": None,
            "sessionId": 42,
        }
    ]


def test_launch_tracked_records_version_target_and_ordinary_target_sessions(tmp_path):
    """Launching a version target records its version; ordinary target records the game's installed version."""
    from core.database import (
        add_game,
        add_game_launch_target,
        get_all_games,
        get_play_sessions,
    )

    v09 = tmp_path / "0.9" / "Game.sh"
    v08 = tmp_path / "0.8" / "Game.sh"
    tool = tmp_path / "0.9" / "Config.sh"
    for path in (v09, v08, tool):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n", encoding="utf-8")

    game_id = add_game("MultiVer", str(v09), version="0.9")
    assert game_id is not None
    add_game_launch_target(
        game_id, "v0.8", str(v08), version="0.8", version_kind="kept"
    )
    add_game_launch_target(game_id, "Config", str(tool))

    def run_once(exe_path: str, seconds: int) -> None:
        launcher = MagicMock()

        def fake_launch(*args, **kwargs):
            kwargs["on_exit_callback"](seconds, True)
            return {"success": True}

        launcher.launch.side_effect = fake_launch
        res = launch_tracked(launcher, game_id, {"exe_path": exe_path})
        assert res["success"] is True

    # Play default 0.9 past 5 minutes -> last_played_version becomes 0.9.
    run_once(str(v09), 300)
    assert get_all_games()[0]["last_played_version"] == "0.9"

    # Play version target v0.8 for 10 minutes -> session records "0.8", last_played_version stays "0.9".
    run_once(str(v08), 600)
    assert get_all_games()[0]["last_played_version"] == "0.9"

    # Play ordinary target Config -> session records installed version "0.9".
    run_once(str(tool), 60)

    sessions = get_play_sessions(game_id)
    assert [(s["version"], s["duration_seconds"]) for s in sessions] == [
        ("0.9", 60),
        ("0.8", 600),
        ("0.9", 300),
    ]
    assert get_all_games()[0]["playtime_seconds"] == 960


def test_missing_default_does_not_fall_back_to_version_target(tmp_path):
    """Missing default exe skips version targets and still falls back to ordinary targets."""
    from core.database import add_game, add_game_launch_target

    missing_default = tmp_path / "0.9" / "Game.sh"
    v08 = tmp_path / "0.8" / "Game.sh"
    v08.parent.mkdir(parents=True)
    v08.write_text("#!/bin/sh\n", encoding="utf-8")

    game_id = add_game("FallbackTest", str(missing_default), version="0.9")
    assert game_id is not None
    add_game_launch_target(
        game_id, "v0.8", str(v08), version="0.8", version_kind="kept"
    )

    launcher = MagicMock()
    launcher.launch.return_value = {"success": False, "error": "Executable not found"}
    res = launch_tracked(launcher, game_id, {"exe_path": str(missing_default)})
    assert res["success"] is False
    # Must pass the missing default path through (not fall back to v0.8).
    assert launcher.launch.call_args.args[0] == str(missing_default)

    # Adding an ordinary target allows fallback to that ordinary target.
    ep2 = tmp_path / "ep2" / "Game.sh"
    ep2.parent.mkdir(parents=True)
    ep2.write_text("#!/bin/sh\n", encoding="utf-8")
    add_game_launch_target(game_id, "Ep2", str(ep2))

    launcher2 = MagicMock()
    launcher2.launch.return_value = {"success": True, "tracks_playtime": False}
    res2 = launch_tracked(launcher2, game_id, {"exe_path": str(missing_default)})
    assert res2["success"] is True
    assert launcher2.launch.call_args.args[0] == str(ep2)


def test_same_version_target_moves_last_played_version(tmp_path):
    """A version target with the installed version counts toward the last played version."""
    from core.database import add_game, add_game_launch_target, get_all_games

    english = tmp_path / "en" / "Game.sh"
    japanese = tmp_path / "jp" / "Game.sh"
    for path in (english, japanese):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n", encoding="utf-8")

    game_id = add_game("SameVer", str(english), version="0.9")
    assert game_id is not None
    add_game_launch_target(
        game_id, "Japanese", str(japanese), version="0.9", version_kind="installed"
    )

    launcher = MagicMock()

    def fake_launch(*args, **kwargs):
        kwargs["on_exit_callback"](360, True)
        return {"success": True}

    launcher.launch.side_effect = fake_launch
    res = launch_tracked(launcher, game_id, {"exe_path": str(japanese)})
    assert res["success"] is True
    assert get_all_games()[0]["last_played_version"] == "0.9"

import os
import sys
import threading
import time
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


def _seasons_game(tmp_path):
    """Default "Season 1" without a version; "Season 3" has the release."""
    from core import database

    paths = {name: tmp_path / name / "Game.sh" for name in ("s1", "s2", "s3")}
    for path in paths.values():
        path.parent.mkdir(parents=True)
        path.write_text("#!/bin/sh\n", encoding="utf-8")
    game_id = database.add_game("Projekt", str(paths["s3"]), version="S3 v0.19")
    assert game_id is not None
    database.update_game(game_id, {"default_target_label": "Season 3"})
    _ = database.add_game_part(
        game_id, label="Season 1", exe_path=str(paths["s1"]), make_default=True
    )
    _ = database.add_game_part(
        game_id, label="Season 2", exe_path=str(paths["s2"]), version="0.9"
    )
    return game_id, paths


def test_sessions_of_parts_have_the_name_of_the_part(tmp_path):
    from core.database import get_game, get_play_sessions

    game_id, paths = _seasons_game(tmp_path)

    def play(path) -> None:
        launcher = MagicMock()

        def fake_launch(*_args, **kwargs):
            kwargs["on_exit_callback"](600, True)
            return {"success": True}

        launcher.launch.side_effect = fake_launch
        assert launch_tracked(launcher, game_id, {"exe_path": str(path)})["success"]

    play(paths["s1"])
    play(paths["s2"])
    assert (get_game(game_id) or {})["last_played_version"] in ("", None)
    play(paths["s3"])
    game = get_game(game_id) or {}
    assert game["last_played_version"] == "S3 v0.19"
    play(paths["s1"])
    game = get_game(game_id) or {}
    assert game["last_played_version"] == "S3 v0.19"
    assert [s["version"] for s in get_play_sessions(game_id)] == [
        "Season 1",
        "S3 v0.19",
        "0.9",
        "Season 1",
    ]
    assert game["playtime_seconds"] == 2400


def test_a_missing_default_does_not_start_another_part(tmp_path):
    game_id, paths = _seasons_game(tmp_path)
    paths["s1"].unlink()
    launcher = MagicMock()
    launcher.launch.return_value = {"success": False, "error": "Executable not found"}
    result = launch_tracked(launcher, game_id, {"exe_path": str(paths["s1"])})
    assert result["success"] is False
    assert launcher.launch.call_args.args[0] == str(paths["s1"])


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


def test_version_switch_backs_up_saves_before_launch_and_respects_limit(tmp_path):
    """Launching a different version than the newest session backs up saves before spawning and prunes to the limit."""
    from core.database import (
        add_game,
        add_game_launch_target,
        start_play_session,
        update_game,
        update_setting,
    )
    from core.game_saves import game_backup_dir, list_backups, read_backup_reason

    v09 = tmp_path / "0.9" / "Game.sh"
    v08 = tmp_path / "0.8" / "Game.sh"
    for path in (v09, v08):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n", encoding="utf-8")

    saves = tmp_path / "shared-saves"
    saves.mkdir()
    (saves / "slot1.rpgsave").write_text("from-0.9", encoding="utf-8")

    backups_root = tmp_path / "save-backups"
    game_id = add_game("SwitchGame", str(v09), version="0.9")
    assert game_id is not None
    update_game(game_id, {"save_path_override": str(saves)})
    add_game_launch_target(
        game_id, "v0.8", str(v08), version="v0.8", version_kind="kept"
    )
    start_play_session(game_id, "0.9")

    # Pre-seed two older backups and cap save_backup_keep to 2.
    backup_dir = game_backup_dir(str(backups_root), game_id)
    for old_name in ("2026-01-01_10-00-00", "2026-01-02_10-00-00"):
        old_path = tmp_path / "save-backups" / str(game_id) / old_name
        old_path.mkdir(parents=True, exist_ok=True)
        (old_path / "old.sav").write_text("old", encoding="utf-8")
    update_setting("save_backup_keep", "2")

    stages: list[str] = []
    backups_seen_before_spawn: list[list[str]] = []

    launcher = MagicMock()

    def fake_launch(*args, **kwargs):
        backups_seen_before_spawn.append(list_backups(backup_dir))
        kwargs["on_exit_callback"](10, True)
        return {"success": True}

    launcher.launch.side_effect = fake_launch
    res = launch_tracked(
        launcher,
        game_id,
        {"exe_path": str(v08)},
        backups_root=str(backups_root),
        on_stage=stages.append,
    )

    assert res["success"] is True
    assert stages == ["backing_up_saves", ""]
    assert len(backups_seen_before_spawn) == 1
    backups = backups_seen_before_spawn[0]
    assert len(backups) == 2
    # New backup is at the top of the list and oldest was pruned.
    assert backups[0] not in ("2026-01-01_10-00-00", "2026-01-02_10-00-00")
    assert "2026-01-01_10-00-00" not in backups
    assert "2026-01-02_10-00-00" in backups
    newest_file = (
        tmp_path / "save-backups" / str(game_id) / backups[0] / "slot1.rpgsave"
    )
    assert newest_file.read_text(encoding="utf-8") == "from-0.9"
    assert read_backup_reason(backup_dir, backups[0]) == {
        "kind": "version_switch",
        "version": "0.9",
        "next_version": "v0.8",
    }


def test_version_switch_skips_same_empty_missing_unknown_and_disabled(tmp_path):
    """Same version, empty/missing saves, unknown version, disabled setting and skip flag launch without backup."""
    from core.database import (
        BACKUP_SAVES_ON_VERSION_SWITCH_SETTING,
        add_game,
        add_game_launch_target,
        start_play_session,
        update_game,
        update_setting,
    )
    from core.game_saves import game_backup_dir, list_backups

    v09 = tmp_path / "0.9" / "Game.sh"
    v08 = tmp_path / "0.8" / "Game.sh"
    for path in (v09, v08):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n", encoding="utf-8")

    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "slot1.save").write_text("data", encoding="utf-8")
    backups_root = tmp_path / "backups"

    def run_launch(
        game_id: int, exe: str, *, skip_switch_backup: bool = False
    ) -> dict[str, object]:
        launcher = MagicMock()
        launcher.launch.return_value = {"success": True, "tracks_playtime": False}
        req: dict[str, object] = {"exe_path": exe}
        if skip_switch_backup:
            req["skip_switch_backup"] = True
        res = launch_tracked(launcher, game_id, req, backups_root=str(backups_root))
        assert res["success"] is True
        return dict(res)

    # 1. Same version after normalization (v0.9 vs 0.9).
    g_same = add_game("Same", str(v09), version="0.9")
    assert g_same is not None
    update_game(g_same, {"save_path_override": str(saves)})
    start_play_session(g_same, "v0.9")
    run_launch(g_same, str(v09))
    assert list_backups(game_backup_dir(str(backups_root), g_same)) == []

    # 2. Missing saves folder.
    g_missing = add_game("Missing", str(v09), version="0.9")
    assert g_missing is not None
    update_game(g_missing, {"save_path_override": str(tmp_path / "does-not-exist")})
    add_game_launch_target(
        g_missing, "v0.8", str(v08), version="0.8", version_kind="kept"
    )
    start_play_session(g_missing, "0.9")
    run_launch(g_missing, str(v08))
    assert list_backups(game_backup_dir(str(backups_root), g_missing)) == []

    # 3. Empty saves folder (and folder with only an empty subdirectory).
    empty_saves = tmp_path / "empty-saves"
    (empty_saves / "nested").mkdir(parents=True)
    g_empty = add_game("Empty", str(v09), version="0.9")
    assert g_empty is not None
    update_game(g_empty, {"save_path_override": str(empty_saves)})
    add_game_launch_target(
        g_empty, "v0.8", str(v08), version="0.8", version_kind="kept"
    )
    start_play_session(g_empty, "0.9")
    run_launch(g_empty, str(v08))
    assert list_backups(game_backup_dir(str(backups_root), g_empty)) == []

    # 4. Unknown version (empty session version or empty launched version).
    g_unknown_session = add_game("UnknownSession", str(v09), version="0.9")
    assert g_unknown_session is not None
    update_game(g_unknown_session, {"save_path_override": str(saves)})
    start_play_session(g_unknown_session, "")
    run_launch(g_unknown_session, str(v09))
    assert list_backups(game_backup_dir(str(backups_root), g_unknown_session)) == []

    g_unknown_launch = add_game("UnknownLaunch", str(v09), version="")
    assert g_unknown_launch is not None
    update_game(g_unknown_launch, {"save_path_override": str(saves)})
    start_play_session(g_unknown_launch, "0.9")
    run_launch(g_unknown_launch, str(v09))
    assert list_backups(game_backup_dir(str(backups_root), g_unknown_launch)) == []

    # 5. Disabled by setting.
    g_off = add_game("Off", str(v09), version="0.9")
    assert g_off is not None
    update_game(g_off, {"save_path_override": str(saves)})
    add_game_launch_target(g_off, "v0.8", str(v08), version="0.8", version_kind="kept")
    start_play_session(g_off, "0.9")
    update_setting(BACKUP_SAVES_ON_VERSION_SWITCH_SETTING, "false")
    run_launch(g_off, str(v08))
    assert list_backups(game_backup_dir(str(backups_root), g_off)) == []

    # 6. skip_switch_backup=True with setting enabled.
    update_setting(BACKUP_SAVES_ON_VERSION_SWITCH_SETTING, "true")
    run_launch(g_off, str(v08), skip_switch_backup=True)
    assert list_backups(game_backup_dir(str(backups_root), g_off)) == []


def test_version_switch_refuses_when_save_operation_running_or_backup_fails(
    tmp_path, monkeypatch
):
    """Busy save operations and backup failures both stop the launch before spawning the game."""
    from contextlib import contextmanager
    from core import game_saves
    from core.database import (
        add_game,
        add_game_launch_target,
        start_play_session,
        update_game,
    )

    v09 = tmp_path / "0.9" / "Game.sh"
    v08 = tmp_path / "0.8" / "Game.sh"
    for path in (v09, v08):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n", encoding="utf-8")
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "slot1.save").write_text("data", encoding="utf-8")

    game_id = add_game("BusyOrFail", str(v09), version="0.9")
    assert game_id is not None
    update_game(game_id, {"save_path_override": str(saves)})
    add_game_launch_target(
        game_id, "v0.8", str(v08), version="0.8", version_kind="kept"
    )
    start_play_session(game_id, "0.9")

    @contextmanager
    def busy_lock(_gid: int):
        raise game_saves.SaveOperationBusyError(
            "A save operation is already running for this game"
        )
        yield  # pragma: no cover

    launcher = MagicMock()
    res_busy = launch_tracked(
        launcher,
        game_id,
        {"exe_path": str(v08)},
        save_operation=busy_lock,
        backups_root=str(tmp_path / "backups"),
    )
    assert res_busy["success"] is False
    assert res_busy["code"] == "game_busy"
    assert "save operation" in str(res_busy["error"]).lower()
    launcher.launch.assert_not_called()

    def disk_full(*args, **kwargs):
        raise game_saves.GameSavesError("Backup failed: No space left on device")

    monkeypatch.setattr(game_saves, "backup_saves", disk_full)
    stages: list[str] = []
    res_fail = launch_tracked(
        launcher,
        game_id,
        {"exe_path": str(v08)},
        backups_root=str(tmp_path / "backups"),
        on_stage=stages.append,
    )
    assert res_fail["success"] is False
    assert res_fail["error_code"] == "save_backup_failed"
    assert "No space left on device" in str(res_fail["error"])
    assert stages == ["backing_up_saves", ""]
    launcher.launch.assert_not_called()


def test_api_launch_game_switch_backup_events_skip_and_busy(
    tmp_path, monkeypatch, posted_events
):
    """Api.launch_game posts stage events, returns save_backup_failed, accepts skip_switch_backup, and respects _saves_busy."""
    from core import game_saves
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )
    from core.database import (
        add_game,
        add_game_launch_target,
        start_play_session,
        update_game,
        update_setting,
    )

    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    api = Api()
    api.window = MagicMock()
    backups_root = tmp_path / "backups"
    monkeypatch.setattr(
        Api, "_save_backups_root", staticmethod(lambda: str(backups_root))
    )

    v09 = tmp_path / "0.9" / "Game.sh"
    v08 = tmp_path / "0.8" / "Game.sh"
    for path in (v09, v08):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n", encoding="utf-8")
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "slot1.save").write_text("savedata", encoding="utf-8")

    game_id = add_game("ApiSwitch", str(v09), version="0.9")
    assert game_id is not None
    update_game(game_id, {"save_path_override": str(saves)})
    add_game_launch_target(
        game_id, "v0.8", str(v08), version="v0.8", version_kind="kept"
    )
    start_play_session(game_id, "0.9")

    launched_paths: list[str] = []

    def fake_launch(path, *args, **kwargs):
        launched_paths.append(path)
        return {"success": True, "tracks_playtime": False}

    monkeypatch.setattr(api.launcher, "launch", fake_launch)

    # 1. Save restore running (_saves_writing) refuses before spawning.
    with api._saves_busy_lock:
        api._saves_busy.add(game_id)
        api._saves_writing.add(game_id)
    try:
        res_restore = api.launch_game(game_id, str(v08))
    finally:
        with api._saves_busy_lock:
            api._saves_busy.discard(game_id)
            api._saves_writing.discard(game_id)
    assert res_restore["success"] is False
    assert res_restore["code"] == "game_busy"
    assert launched_paths == []

    # 2. Non-writing save operation (_saves_busy only) refuses before spawning.
    with api._saves_busy_lock:
        api._saves_busy.add(game_id)
    try:
        res_busy = api.launch_game(game_id, str(v08))
    finally:
        with api._saves_busy_lock:
            api._saves_busy.discard(game_id)
    assert res_busy["success"] is False
    assert res_busy["code"] == "game_busy"
    assert "save operation" in str(res_busy["error"]).lower()
    assert launched_paths == []

    # 3. Normal version switch backs up saves and posts wlib-launch-stage events.
    res_ok = api.launch_game(game_id, str(v08))
    assert res_ok["success"] is True
    assert launched_paths == [str(v08)]
    stage_events = [
        detail["stage"]
        for name, detail in posted_events
        if name == "wlib-launch-stage" and detail.get("gameId") == game_id
    ]
    assert stage_events == ["backing_up_saves", ""]
    assert (
        len(
            game_saves.list_backups(
                game_saves.game_backup_dir(str(backups_root), game_id)
            )
        )
        == 1
    )

    # 4. Failed switch backup returns save_backup_failed; skip_switch_backup=True launches anyway.
    monkeypatch.setattr(
        game_saves,
        "backup_saves",
        MagicMock(side_effect=game_saves.GameSavesError("Backup failed: disk full")),
    )
    res_fail = api.launch_game(game_id, str(v08))
    assert res_fail["success"] is False
    assert res_fail["error_code"] == "save_backup_failed"
    assert len(launched_paths) == 1

    res_skip = api.launch_game(game_id, str(v08), skip_switch_backup=True)
    assert res_skip["success"] is True
    assert len(launched_paths) == 2


def test_version_switch_backs_up_the_detected_folder_of_the_launched_version(
    tmp_path, monkeypatch
):
    """Without an override, detection uses the launched version's executable."""
    from core import game_saves
    from core.database import add_game, add_game_launch_target, start_play_session
    from core.game_saves import game_backup_dir, list_backups

    v09 = tmp_path / "0.9" / "Game.sh"
    v08 = tmp_path / "0.8" / "Game.sh"
    for path in (v09, v08):
        (path.parent / "save").mkdir(parents=True)
        path.write_text("#!/bin/sh\n", encoding="utf-8")
        (path.parent / "save" / "file1.rpgsave").write_text(
            path.parent.name, encoding="utf-8"
        )
    seen_exes: list[str] = []

    def fake_detect(exe_path: str, *_args: object, **_kwargs: object):
        seen_exes.append(exe_path)
        folder = os.path.join(os.path.dirname(exe_path), "save")
        return [{"path": folder, "type": "game", "description": "", "eligible": True}]

    monkeypatch.setattr(game_saves, "detect_save_locations", fake_detect)
    game_id = add_game("DetectSwitch", str(v09), version="0.9")
    assert game_id is not None
    add_game_launch_target(
        game_id, "v0.8", str(v08), version="0.8", version_kind="kept"
    )
    start_play_session(game_id, "0.9")
    backups_root = tmp_path / "save-backups"
    launcher = MagicMock()
    launcher.launch.return_value = {"success": True, "tracks_playtime": False}

    res = launch_tracked(
        launcher, game_id, {"exe_path": str(v08)}, backups_root=str(backups_root)
    )

    assert res["success"] is True
    assert seen_exes == [str(v08)]
    backup_dir = game_backup_dir(str(backups_root), game_id)
    backups = list_backups(backup_dir)
    assert len(backups) == 1
    copied = os.path.join(backup_dir, backups[0], "file1.rpgsave")
    assert open(copied, encoding="utf-8").read() == "0.8"


def test_update_trial_playtime_counting_threshold_and_error_isolation(
    tmp_path, monkeypatch, posted_events
):
    import sqlite3
    from core import database
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )

    database.init_db()
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    v08_root = tmp_path / "Game" / "0.8"
    v09_root = tmp_path / "Game" / "0.9"
    v08_root.mkdir(parents=True)
    v09_root.mkdir(parents=True)
    v08_exe = v08_root / "Game.sh"
    v09_exe = v09_root / "Game.sh"
    for p in (v08_exe, v09_exe):
        p.write_text("#!/bin/sh\n", encoding="utf-8")

    gid = database.add_game("TrialLaunch", str(v09_exe), version="0.9")
    assert gid is not None
    kept = database.add_game_launch_target(
        gid,
        "v0.8",
        str(v08_exe),
        version="0.8",
        install_root=str(v08_root),
        version_kind="kept",
        trial_root=str(v09_root),
        trial_seconds=0,
    )

    def _make_launcher(ticks: list[tuple[int, bool]]):
        class _L:
            shutting_down = False

            def launch(self, *args, **kwargs):
                cb = kwargs["on_exit_callback"]
                for d, is_fin in ticks:
                    cb(d, is_fin)
                return {"success": True}

        return _L()

    # 1. Launching the kept version does NOT count trial_seconds.
    events_kept: list[dict[str, object]] = []
    res = launch_tracked(
        _make_launcher([(600, True)]),
        gid,
        {"exe_path": str(v08_exe)},
        events_kept.append,
    )
    assert res["success"] is True
    assert database.get_game_launch_target(kept["id"])["trial_seconds"] == 0
    assert "updateTrial" not in events_kept[-1]

    # 2. Several sessions of the default version add up (120 + 120 = 240 < 300).
    for _ in range(2):
        ev: list[dict[str, object]] = []
        assert (
            launch_tracked(
                _make_launcher([(120, True)]),
                gid,
                {"exe_path": str(v09_exe)},
                ev.append,
            )["success"]
            is True
        )
        assert "updateTrial" not in ev[-1]
    assert database.get_game_launch_target(kept["id"])["trial_seconds"] == 240

    # 3. Third session with intermediate tick crossing 300 emits updateTrial ONLY on final tick (via Api & posted_events).
    api = Api()
    api.window = object()
    posted_events.clear()
    monkeypatch.setattr(
        api,
        "launcher",
        _make_launcher([(100, False), (50, True)]),
    )
    res_api = api.launch_game(gid, str(v09_exe))
    assert res_api["success"] is True
    tick_events = [
        detail for name, detail in posted_events if name == "wlib-playtime-tick"
    ]
    assert len(tick_events) == 2
    assert tick_events[0]["isFinal"] is False
    assert "updateTrial" not in tick_events[0]
    assert tick_events[1]["isFinal"] is True
    assert tick_events[1]["updateTrial"] == {
        "targetId": kept["id"],
        "version": "0.9",
        "oldVersion": "0.8",
        "oldLabel": "v0.8",
    }
    assert database.get_game_launch_target(kept["id"])["trial_seconds"] == 390

    # 4. Later session does NOT emit updateTrial again.
    ev_later: list[dict[str, object]] = []
    assert (
        launch_tracked(
            _make_launcher([(600, True)]),
            gid,
            {"exe_path": str(v09_exe)},
            ev_later.append,
        )["success"]
        is True
    )
    assert "updateTrial" not in ev_later[-1]
    assert database.get_game_launch_target(kept["id"])["trial_seconds"] == 990

    # 5. "Keep both" while the game still runs: no reminder when it closes.
    with database.closing(database.get_connection()) as conn:
        conn.execute(
            "UPDATE game_launch_targets SET trial_seconds = 0 WHERE id = ?",
            (kept["id"],),
        )
        conn.commit()

    callbacks = []

    class _StillRunning:
        shutting_down = False

        def launch(self, *args, **kwargs):
            callbacks.append(kwargs["on_exit_callback"])
            return {"success": True}

    ev_answered: list[dict[str, object]] = []
    launch_tracked(_StillRunning(), gid, {"exe_path": str(v09_exe)}, ev_answered.append)
    callbacks[0](400, False)
    assert database.get_game_launch_target(kept["id"])["trial_seconds"] == 400
    assert database.close_update_trial(gid, kept["id"]) is not None
    callbacks[0](10, True)
    assert ev_answered[-1]["isFinal"] is True
    assert "updateTrial" not in ev_answered[-1]

    # 6. A database error in record_update_trial_tick does not lose playtime or the final tick.
    playtime_before = int(str(database.get_game(gid)["playtime_seconds"]))
    ev_err: list[dict[str, object]] = []
    with monkeypatch.context() as mp:
        mp.setattr(
            database,
            "record_update_trial_tick",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                sqlite3.OperationalError("trial db locked")
            ),
        )
        res_err = launch_tracked(
            _make_launcher([(45, True)]), gid, {"exe_path": str(v09_exe)}, ev_err.append
        )
    assert res_err["success"] is True
    assert len(ev_err) == 1
    assert ev_err[0]["isFinal"] is True
    assert ev_err[0]["delta"] == 45
    assert int(str(database.get_game(gid)["playtime_seconds"])) == playtime_before + 45


# ── Automatic save backups ───────────────────────────────────────────────


class _Auto:
    """A game with a saves folder, and a launcher whose exit the test controls."""

    def __init__(self, tmp_path, monkeypatch):
        from core import database, launch_commands
        from core.save_backup_folder import current_root, game_backup_dir

        self.exe = tmp_path / "0.9" / "Game.sh"
        self.exe.parent.mkdir()
        self.exe.write_text("#!/bin/sh\n", encoding="utf-8")
        self.saves = tmp_path / "saves"
        self.saves.mkdir()
        game_id = database.add_game("Auto", str(self.exe), version="0.9")
        assert game_id is not None
        self.game_id = game_id
        database.update_game(game_id, {"save_path_override": str(self.saves)})
        database.update_setting("auto_backup_saves", "true")
        self.backup_dir = game_backup_dir(current_root(), game_id)
        self.launcher = MagicMock()
        self.launcher.shutting_down = False
        self.launcher.launch.return_value = {"success": True}
        self.reports: list[str] = []
        self.stages: list[str] = []
        self.commands: list[str] = []

        def run_command(line, *_args, **_kwargs):
            self.commands.append(line)
            return launch_commands.CommandResult(True)

        monkeypatch.setattr(launch_commands, "run_command", run_command)

    def save(self, text: str) -> None:
        (self.saves / "slot1.save").write_text(text, encoding="utf-8")

    def start(self, exe=None, **kwargs):
        """Launch; returns (result, exit function, event of the end)."""
        ended = threading.Event()
        result = launch_tracked(
            self.launcher,
            self.game_id,
            {"exe_path": str(exe or self.exe), **kwargs.pop("request", {})},
            after_commands_done=ended,
            on_save_backup=self.reports.append,
            on_stage=self.stages.append,
            **kwargs,
        )
        call = self.launcher.launch.call_args
        return result, call and call.kwargs["on_exit_callback"], ended

    def play(self, text: str = "", **kwargs) -> None:
        result, on_exit, ended = self.start(**kwargs)
        assert result["success"] is True
        if text:
            self.save(text)
        on_exit(30, True)
        assert ended.wait(10)

    def reasons(self) -> list[dict[str, str]]:
        from core.game_saves import list_backups, read_backup_reason

        return [
            read_backup_reason(self.backup_dir, name)
            for name in list_backups(self.backup_dir)
        ]


@pytest.fixture
def auto(tmp_path, monkeypatch):
    yield _Auto(tmp_path, monkeypatch)
    # A thread that outlives its test would use the next test's database.
    for thread in threading.enumerate():
        if thread.name == "wlib-after-exit":
            thread.join(10)
            assert not thread.is_alive()


SESSION = {"kind": "session", "version": "0.9"}


def test_a_session_ends_with_a_backup_before_the_after_command(auto, monkeypatch):
    from core import database, game_saves

    database.update_game(
        auto.game_id, {"post_exit_command": "sync"}, allow_launch_commands=True
    )
    real = game_saves.backup_saves
    seen: list[list[str]] = []

    def backup(*args, **kwargs):
        seen.append(list(auto.commands))
        return real(*args, **kwargs)

    monkeypatch.setattr(game_saves, "backup_saves", backup)
    auto.play("one")
    assert auto.reasons() == [SESSION]
    assert seen == [[]]
    assert auto.commands == ["sync"]
    assert auto.reports == [""]

    # Nothing changed: no backup, and the command still runs.
    auto.play()
    assert auto.reasons() == [SESSION]
    assert auto.commands == ["sync", "sync"]
    assert auto.reports == [""]
    assert auto.stages == []


def test_a_failed_exit_backup_is_reported_and_the_command_runs(auto, monkeypatch):
    from core import database, game_saves

    database.update_game(
        auto.game_id, {"post_exit_command": "sync"}, allow_launch_commands=True
    )
    monkeypatch.setattr(
        game_saves,
        "backup_saves",
        MagicMock(side_effect=game_saves.GameSavesError("Backup failed: disk full")),
    )
    auto.play("one")
    assert auto.reports == ["Backup failed: disk full"]
    assert auto.commands == ["sync"]


def test_no_automatic_backup_when_off_untracked_or_shutting_down(auto):
    from core.database import update_setting

    update_setting("auto_backup_saves", "false")
    auto.play("one")
    update_setting("auto_backup_saves", "")
    auto.play("two")
    assert auto.reasons() == []

    update_setting("auto_backup_saves", "true")
    # A tracked exit while wLib closes: the game can still run.
    auto.saves.joinpath("slot1.save").unlink()
    result, on_exit, ended = auto.start()
    auto.save("three")
    auto.launcher.shutting_down = True
    on_exit(30, True)
    assert result["success"] is True
    assert ended.wait(10)
    assert auto.reasons() == []

    auto.launcher.shutting_down = False
    auto.saves.joinpath("slot1.save").unlink()
    auto.launcher.launch.return_value = {"success": True, "tracks_playtime": False}
    auto.play("four")
    assert auto.reasons() == []
    assert auto.reports == []


def test_no_backup_and_no_warning_without_saves(auto):
    auto.play()
    auto.saves.rmdir()
    auto.play()
    assert auto.reasons() == []
    assert auto.reports == []


def test_the_exit_backup_detects_from_the_executable_that_ran(auto, monkeypatch):
    from core import database, game_saves

    database.update_game(auto.game_id, {"save_path_override": ""})
    other = auto.exe.parent.parent / "0.8" / "Game.sh"
    (other.parent / "save").mkdir(parents=True)
    (other.parent / "save" / "file1.rpgsave").write_text("x", encoding="utf-8")
    other.write_text("#!/bin/sh\n", encoding="utf-8")
    database.add_game_launch_target(
        auto.game_id, "v0.8", str(other), version="0.8", version_kind="kept"
    )
    seen: list[str] = []

    def detect(exe_path: str, *_args: object, **_kwargs: object):
        seen.append(exe_path)
        folder = os.path.join(os.path.dirname(exe_path), "save")
        return [{"path": folder, "type": "game", "description": "", "eligible": True}]

    monkeypatch.setattr(game_saves, "detect_save_locations", detect)
    auto.play(exe=other)
    assert set(seen) == {str(other)}
    assert auto.reasons() == [{"kind": "session", "version": "0.8"}]


def test_the_final_tick_does_not_wait_for_the_backup(auto, monkeypatch):
    from core import game_saves
    from core.database import get_all_games

    reached, go_on = threading.Event(), threading.Event()
    real = game_saves.backup_saves

    def slow(*args, **kwargs):
        reached.set()
        assert go_on.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(game_saves, "backup_saves", slow)
    ticks: list[bool] = []
    _result, on_exit, ended = auto.start(
        on_tick=lambda tick: ticks.append(tick["isFinal"])
    )
    auto.save("one")
    on_exit(60, True)
    assert ticks == [True]
    assert get_all_games()[0]["playtime_seconds"] == 60
    assert reached.wait(10)
    assert not ended.is_set()
    go_on.set()
    assert ended.wait(10)
    assert auto.reasons() == [SESSION]


def test_a_missed_session_is_backed_up_at_the_next_launch(auto):
    auto.launcher.shutting_down = True
    auto.play("missed")
    auto.launcher.shutting_down = False
    assert auto.reasons() == []

    seen: list[list[dict[str, str]]] = []

    def launch(*_args, **_kwargs):
        seen.append(auto.reasons())
        return {"success": True}

    auto.launcher.launch.side_effect = launch
    result, on_exit, ended = auto.start()
    assert result["success"] is True
    on_exit(30, True)
    assert ended.wait(10)
    # Before the game started, with the stage on screen.
    assert seen == [[SESSION]]
    assert auto.stages == ["backing_up_saves", ""]
    assert auto.reports == [""]

    # Nothing missed now: no backup and no stage.
    auto.stages.clear()
    assert auto.start()[0]["success"] is True
    assert auto.reasons() == [SESSION]
    assert auto.stages == []


def test_no_catch_up_without_a_session_or_with_the_setting_off(auto):
    from core.database import start_play_session, update_setting

    from core.database import has_play_session

    auto.save("from another launcher")
    assert not has_play_session(auto.game_id)
    result, on_exit, _ended = auto.start()
    assert result["success"] is True
    assert auto.reasons() == []
    auto.launcher.shutting_down = True
    on_exit(0, True)
    auto.launcher.shutting_down = False

    start_play_session(auto.game_id, "0.9")
    update_setting("auto_backup_saves", "false")
    assert auto.start()[0]["success"] is True
    assert auto.reasons() == []


def test_a_switch_backup_replaces_the_catch_up(auto):
    from core.database import start_play_session

    auto.save("one")
    start_play_session(auto.game_id, "0.8")
    assert auto.start()[0]["success"] is True
    assert [reason["kind"] for reason in auto.reasons()] == ["version_switch"]
    assert auto.stages == ["backing_up_saves", ""]
    assert auto.reports == []


def test_a_failed_catch_up_still_starts_the_game(auto, monkeypatch):
    from core import game_saves
    from core.database import start_play_session

    auto.save("one")
    start_play_session(auto.game_id, "0.9")
    monkeypatch.setattr(
        game_saves,
        "backup_saves",
        MagicMock(side_effect=game_saves.GameSavesError("Backup failed: disk full")),
    )
    assert auto.start()[0]["success"] is True
    auto.launcher.launch.assert_called_once()
    assert auto.reports == ["Backup failed: disk full"]
    assert auto.stages == ["backing_up_saves", ""]


def test_automatic_backups_keep_their_limit_and_the_users_backups(auto):
    from core.database import get_auto_save_backup_keep, update_setting
    from core.game_saves import BackupReason, backup_saves
    from core.save_backup_folder import current_root

    assert get_auto_save_backup_keep() == 5
    update_setting("auto_save_backup_keep", "2")
    auto.save("mine")
    _ = backup_saves(
        str(auto.saves),
        current_root(),
        auto.game_id,
        None,
        reason=BackupReason("manual"),
    )
    for text in ("a", "bb", "ccc", "dddd"):
        auto.play(text)
    kinds = [reason["kind"] for reason in auto.reasons()]
    assert kinds == ["session", "session", "manual"]


def test_an_exit_backup_in_a_missing_folder_fails_and_writes_nothing(auto, tmp_path):
    from core import save_backup_folder as folders
    from core.database import update_setting

    mount = tmp_path / "mount"
    mount.mkdir()
    update_setting(folders.FOLDER_SETTING, str(mount))
    auto.play("one")
    assert auto.reports == ["Save backup folder not available"]
    # The catch-up at the next launch warns too, and the game starts.
    assert auto.start()[0]["success"] is True
    assert auto.reports == ["Save backup folder not available"] * 2
    assert list(mount.iterdir()) == []
    assert auto.reasons() == []


def test_a_backup_follows_a_folder_that_changed_meanwhile(auto, tmp_path):
    """The Steam runner copies while the app moves the backups."""
    from core.game_saves import list_backups

    roots = [str(tmp_path / "old"), str(tmp_path / "new")]
    for root in roots:
        os.mkdir(root)
    calls = [0]

    def root_now() -> str:
        calls[0] += 1
        return roots[0] if calls[0] == 1 else roots[1]

    _result, on_exit, ended = auto.start(backups_root=root_now)
    calls[0] = 0
    auto.save("one")
    on_exit(30, True)
    assert ended.wait(10)
    assert len(list_backups(os.path.join(roots[1], str(auto.game_id)))) == 1
    assert auto.reports == [""]


@pytest.fixture
def auto_api(auto, monkeypatch):
    """`Api` with a fake launcher whose exit the test calls."""
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )
    from core.database import update_setting

    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    api = Api()
    api.window = MagicMock()
    exits: list = []

    def launch(*_args, **kwargs):
        exits.append(kwargs["on_exit_callback"])
        return {"success": True}

    monkeypatch.setattr(api.launcher, "launch", launch)
    return api, exits


def test_a_launch_waits_for_the_running_automatic_backup(
    auto, auto_api, monkeypatch, posted_events
):
    from core import game_saves

    api, exits = auto_api
    reached, go_on = threading.Event(), threading.Event()
    real = game_saves.backup_saves

    def slow(*args, **kwargs):
        reached.set()
        assert go_on.wait(10)
        return real(*args, **kwargs)

    assert api.launch_game(auto.game_id, str(auto.exe))["success"] is True
    auto.save("one")
    monkeypatch.setattr(game_saves, "backup_saves", slow)
    exits[0](30, True)
    assert reached.wait(10)
    # The user's own operation is refused at once.
    assert api.backup_game_saves(auto.game_id)["success"] is False

    results: list[dict[str, object]] = []
    second = threading.Thread(
        target=lambda: results.append(api.launch_game(auto.game_id, str(auto.exe)))
    )
    second.start()
    second.join(0.5)
    assert second.is_alive()
    assert len(exits) == 1

    def events(name: str) -> list[dict[str, object]]:
        return [detail for event, detail in posted_events if event == name]

    assert [detail["stage"] for detail in events("wlib-launch-stage")] == [
        "backing_up_saves"
    ]
    go_on.set()
    second.join(10)
    assert results[0]["success"] is True
    assert len(exits) == 2
    assert [detail["stage"] for detail in events("wlib-launch-stage")] == [
        "backing_up_saves",
        "",
    ]
    assert auto.reasons() == [SESSION]
    assert events("wlib-save-backup") == [
        {"gameId": auto.game_id, "success": True, "error": ""}
    ]


def test_during_a_move_exits_wait_launches_start_and_switches_are_refused(
    auto, auto_api, tmp_path, posted_events
):
    from core import database
    from core.game_saves import list_backups

    api, exits = auto_api
    assert api.launch_game(auto.game_id, str(auto.exe))["success"] is True
    auto.save("one")
    assert api._save_backup_mover.reserve()
    exits[0](30, True)
    time.sleep(0.4)
    assert auto.reasons() == []
    assert not [name for name, _detail in posted_events if name == "wlib-save-backup"]

    # A normal launch starts at once.
    assert api.launch_game(auto.game_id, str(auto.exe))["success"] is True
    assert len(exits) == 2

    exits[1](30, True)

    # One that needs a switch backup does not.
    database.update_game(auto.game_id, {"version": "1.0"})
    refused = api.launch_game(auto.game_id, str(auto.exe))
    assert refused["success"] is False
    assert "Save backups are being moved" in str(refused["error"])
    assert len(exits) == 2

    # The waiting backup goes to the new folder.
    target = tmp_path / "sync"
    target.mkdir()
    api._save_backup_mover.start(str(target))
    assert api._save_backup_mover.wait_idle(10)
    from core.save_backup_folder import current_root, game_backup_dir

    assert current_root().startswith(str(target))
    folder = game_backup_dir(current_root(), auto.game_id, "Auto")
    for _ in range(100):
        if list_backups(folder):
            break
        time.sleep(0.05)
    assert len(list_backups(folder)) == 1
    assert auto.reasons() == []


def _wait_for_session_backup(auto) -> None:
    """The backup is listed a moment before its reason is written."""
    for _ in range(200):
        if auto.reasons() == [SESSION]:
            break
        time.sleep(0.05)
    assert auto.reasons() == [SESSION]


def _during_move(api, auto, exits) -> None:
    """Play once; the game ends while save backups are being moved."""
    assert api.launch_game(auto.game_id, str(auto.exe))["success"] is True
    auto.save("one")
    assert api._save_backup_mover.reserve()
    exits[-1](30, True)
    time.sleep(0.3)
    assert auto.reasons() == []


def test_a_waiting_backup_is_dropped_when_the_game_runs_again(
    auto, auto_api, monkeypatch, posted_events
):
    """A backup of saves that a running game writes can be half old, half new."""
    api, exits = auto_api
    _during_move(api, auto, exits)
    running = [auto.game_id]
    monkeypatch.setattr(api.launcher, "get_running_games", lambda: list(running))
    assert api.launch_game(auto.game_id, str(auto.exe))["success"] is True
    api._save_backup_mover.release()
    time.sleep(0.8)
    assert auto.reasons() == []
    assert not [name for name, _detail in posted_events if name == "wlib-save-backup"]
    assert not api._saves_busy

    # The end of this session covers both.
    auto.save("two")
    running.clear()
    exits[-1](30, True)
    _wait_for_session_backup(auto)


def test_a_waiting_backup_is_made_when_the_game_stays_closed(auto, auto_api):
    api, exits = auto_api
    _during_move(api, auto, exits)
    api._save_backup_mover.release()
    _wait_for_session_backup(auto)


@pytest.mark.skipif(sys.platform == "win32", reason="starts a shell script")
def test_stop_in_wlib_makes_the_automatic_backup(auto, monkeypatch, posted_events):
    """Scenario "Game stopped from wLib", with a real process."""
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )
    from core.database import update_setting

    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    save = auto.saves / "slot1.save"
    auto.exe.write_text(
        f"#!/bin/sh\necho played > '{save}'\nexec sleep 60\n", encoding="utf-8"
    )
    auto.exe.chmod(0o755)
    api = Api()
    api.window = MagicMock()
    result = api.launch_game(auto.game_id, str(auto.exe), launch_mode="native")
    assert result["success"] is True, result
    for _ in range(100):
        if save.exists() and save.read_text(encoding="utf-8"):
            break
        time.sleep(0.05)
    assert api.launcher.get_running_games() == [auto.game_id]
    assert auto.reasons() == []

    assert api.stop_game(auto.game_id)["success"] is True
    for _ in range(200):
        if any(name == "wlib-save-backup" for name, _detail in posted_events):
            break
        time.sleep(0.05)
    assert auto.reasons() == [SESSION]
    assert [detail for name, detail in posted_events if name == "wlib-save-backup"] == [
        {"gameId": auto.game_id, "success": True, "error": ""}
    ]


def test_launch_saved_game_uses_the_saved_settings(monkeypatch, tmp_path):
    from core import database
    from core.api import Api

    api = Api()
    exe = tmp_path / "game.exe"
    exe.write_text("")
    assert database.add_game("Alpha", str(exe)) is not None
    game_id = int(str(database.get_all_games()[0]["id"]))
    assert database.update_game(
        game_id,
        {
            "command_line_args": "--windowed",
            "run_japanese_locale": 1,
            "custom_prefix": "/prefix",
            "launch_mode": "wine_proton",
        },
    )
    seen = {}

    def launch(launcher, launched_id, options, *_args, **_kwargs):
        seen.update(options, id=launched_id)
        return {"success": True}

    monkeypatch.setattr("core.game_launch.launch_tracked", launch)
    assert api.launch_saved_game(game_id)["success"] is True
    assert seen["id"] == game_id
    assert seen["exe_path"] == str(exe)
    assert seen["command_line_args"] == "--windowed"
    assert seen["run_japanese_locale"] is True and seen["run_wayland"] is False
    assert seen["custom_prefix"] == "/prefix"
    assert seen["launch_mode"] == "wine_proton"
    # The tray never answers a question such as "Launch anyway".
    assert seen["skip_switch_backup"] is False


def test_launch_saved_game_does_not_start_a_running_game_twice(monkeypatch, tmp_path):
    from core import database
    from core.api import Api

    api = Api()
    exe = tmp_path / "game"
    exe.write_text("")
    assert database.add_game("Alpha", str(exe)) is not None
    game_id = int(str(database.get_all_games()[0]["id"]))
    monkeypatch.setitem(api.launcher._running, game_id, MagicMock())
    monkeypatch.setattr(
        "core.launcher.subprocess.Popen", lambda *_a, **_k: pytest.fail("started twice")
    )
    result = api.launch_saved_game(game_id)
    assert result["success"] is False
    assert result["code"] == "already_running"
    assert str(result["error"]).startswith("Alpha: ")


def test_launch_saved_game_says_what_is_wrong(tmp_path):
    from core import database
    from core.api import Api

    api = Api()
    assert api.launch_saved_game(404) == {
        "success": False,
        "error": "Game was not found",
    }
    assert database.add_game("Alpha", str(tmp_path / "gone.exe")) is not None
    game_id = int(str(database.get_all_games()[0]["id"]))
    result = api.launch_saved_game(game_id)
    assert result["success"] is False and str(result["error"]).startswith("Alpha: ")


# ── A target's own launch mode ──


@pytest.fixture
def modes(tmp_path, monkeypatch):
    """A game with a default, a version and an ordinary target, and a recorder
    of what reaches Launcher.launch for each way to start a game."""
    from types import SimpleNamespace

    from core import database, launcher as launcher_module, steam_runner
    from core.api import Api

    monkeypatch.setattr(database, "is_windows", lambda: False)
    monkeypatch.setattr("core.host_platform.is_windows", lambda: False)
    monkeypatch.setattr(
        "core.game_run_lock.acquire_launch_lock",
        lambda _game_id: os.open(os.devnull, os.O_RDONLY),
    )
    exes = {}
    for name in ("default.sh", "version.exe", "Launcher.sh"):
        exes[name] = str(tmp_path / name)
        (tmp_path / name).write_text("#!/bin/sh\n", encoding="utf-8")
    game_id = database.add_game("Game", exes["default.sh"], version="0.9")
    assert game_id is not None
    version = database.add_game_launch_target(
        game_id, "v0.8", exes["version.exe"], version="0.8", version_kind="kept"
    )
    database.add_game_launch_target(game_id, "Launcher", exes["Launcher.sh"])
    api = Api()
    calls = []

    def launch(*args, **kwargs):
        # (executable, arguments, prefix, runner, mode)
        calls.append((args[0], args[1], args[5], args[6], args[7]))
        kwargs["on_exit_callback"](0, True)
        return {"success": True}

    monkeypatch.setattr(api.launcher, "launch", launch)
    monkeypatch.setattr(
        launcher_module, "Launcher", lambda: SimpleNamespace(launch=launch)
    )
    monkeypatch.setattr(steam_runner, "_window_request", lambda *_: None)

    def play(path="", **request):
        """What Game Detail and the library send: the game's launch settings."""
        game = database.get_games_by_ids([game_id])[0]
        fields = {
            key: game[key]
            for key in (
                "command_line_args",
                "custom_prefix",
                "proton_version",
                "launch_mode",
            )
        }
        result = api.launch_game(
            game_id, path or game["exe_path"], **{**fields, **request}
        )
        assert result["success"], result
        return calls.pop()

    def saved(way):
        if way == "tray":
            result = api.launch_saved_game(game_id)
            assert result["success"], result
        else:
            assert steam_runner.run(game_id) == 0
        return calls.pop()

    return SimpleNamespace(
        game_id=game_id,
        version_id=version["id"],
        exes=exes,
        play=play,
        saved=saved,
        db=database,
        api=api,
        calls=calls,
        set=lambda **fields: database.update_game(game_id, fields),
        set_version=lambda mode: database.update_game_launch_target(
            version["id"], {"launch_mode": mode}
        ),
    )


def test_each_target_starts_with_its_own_launch_mode(modes):
    modes.set(launch_mode="native", custom_prefix="/prefix", proton_version="/proton")
    version = modes.exes["version.exe"]
    assert modes.play()[-1] == modes.play(version)[-1] == "native"
    modes.set_version("wine_proton")
    assert modes.play()[-1] == "native"
    # The game's prefix, runner and arguments stay in use.
    modes.set(command_line_args="--windowed")
    assert modes.play(version) == (
        version,
        "--windowed",
        "/prefix",
        "/proton",
        "wine_proton",
    )
    # Auto detect is a choice of its own, not "Same as game".
    modes.set_version("auto")
    assert modes.play(version)[-1] == "auto"
    # Game Detail starts with the mode shown there, for targets without their own.
    modes.set(default_launch_mode="")
    assert modes.play(launch_mode="rpgmaker_linux")[-1] == "rpgmaker_linux"
    assert modes.play(version, launch_mode="rpgmaker_linux")[-1] == "auto"


@pytest.mark.parametrize("way", ["tray", "steam"])
def test_the_tray_and_steam_use_the_defaults_own_launch_mode(modes, way):
    modes.set(launch_mode="native", default_launch_mode="wine_proton")
    assert modes.play()[-1] == "wine_proton"
    assert modes.saved(way)[-1] == "wine_proton"
    modes.set(default_launch_mode="")
    assert modes.saved(way)[-1] == "native"


@pytest.mark.parametrize("way", ["tray", "steam"])
def test_a_fallback_uses_the_mode_of_the_target_that_starts(modes, way):
    modes.set(launch_mode="native", default_launch_mode="wine_proton")
    os.remove(modes.exes["default.sh"])
    started = modes.saved(way)
    assert (started[0], started[-1]) == (modes.exes["Launcher.sh"], "native")
    assert modes.play()[-1] == "native"


def test_a_target_with_its_own_mode_does_not_use_the_custom_command(modes):
    version = modes.exes["version.exe"]
    line = "WINEPREFIX=/other LANG=C onscripter %command%"
    modes.set(launch_mode="custom", command_line_args=line)
    assert modes.play(version)[1::3] == (line, "custom")
    modes.set_version("native")
    assert modes.play(version)[1::3] == ("", "native")
    assert modes.play()[1::3] == (line, "custom")
    modes.set(default_launch_mode="auto")
    for way in ("tray", "steam"):
        assert modes.saved(way)[1::3] == ("", "auto")
    # Arguments of another mode are not a command.
    modes.set(launch_mode="wine_proton", command_line_args="-x")
    assert modes.play(version)[1::3] == ("-x", "native")


def test_windows_starts_every_target_with_the_games_mode(modes, monkeypatch):
    modes.set(launch_mode="auto", default_launch_mode="wine_proton")
    modes.set_version("wine_proton")
    monkeypatch.setattr(modes.db, "is_windows", lambda: True)
    assert modes.play()[-1] == modes.play(modes.exes["version.exe"])[-1] == "auto"
    assert modes.db.get_game(modes.game_id)["default_launch_mode"] == "wine_proton"


def test_the_browser_check_follows_the_defaults_own_mode(monkeypatch):
    monkeypatch.setattr("core.database.is_windows", lambda: False)
    monkeypatch.setattr("core.web_launch.is_windows", lambda: False)
    game = {"exe_path": "/index.html", "html_player": "browser", "launch_mode": "auto"}
    with pytest.raises(ValueError):
        request_from_game(game)
    request = request_from_game({**game, "default_launch_mode": "wine_proton"})
    # launch_tracked still has to see the game's mode.
    assert request["launch_mode"] == "auto"
    custom = {**game, "launch_mode": "custom", "command_line_args": "run"}
    assert request_from_game(custom)["launch_mode"] == "custom"
    with pytest.raises(ValueError):
        request_from_game({**custom, "default_launch_mode": "native"})


def test_save_backups_detect_with_the_mode_of_the_started_target(
    modes, tmp_path, monkeypatch
):
    from core import game_saves

    seen = []

    def detect(exe_path, _title, custom_prefix, *_args, **_kwargs):
        seen.append((exe_path, custom_prefix))
        return []

    monkeypatch.setattr(game_saves, "detect_save_locations", detect)
    modes.set(launch_mode="native", custom_prefix="/prefix")
    modes.set_version("wine_proton")
    modes.db.start_play_session(modes.game_id, "0.9")
    version = modes.exes["version.exe"]
    modes.play(version)
    # The version switch backup looks in the prefix that this version uses.
    assert (version, "/prefix") in seen
    assert (version, "") not in seen
    seen.clear()
    from core.game_launch import _back_up_session

    for exe in (version, modes.exes["default.sh"]):
        _ = _back_up_session(
            modes.game_id,
            modes.db.get_game(modes.game_id),
            exe,
            "",
            save_operation=MagicMock(),
            backups_root=str(tmp_path),
        )
    assert seen == [(version, "/prefix"), (modes.exes["default.sh"], "")]

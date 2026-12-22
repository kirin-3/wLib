import os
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

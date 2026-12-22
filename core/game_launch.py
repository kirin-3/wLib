# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared tracked launch and play-session bookkeeping."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable, Generator, Mapping
from contextlib import AbstractContextManager, contextmanager
from typing import TypedDict, cast

from core import display_server, gamescope, steam_env
from core.database import normalize_launch_mode
from core.display_server import DisplayMode
from core.gamescope import GamescopeOptions
from core.launcher import Launcher
from core.web_launch import resolve_web_player as resolve_web_player

_log = logging.getLogger(__name__)


class _OptionalLaunchOptions(TypedDict, total=False):
    html_player: str
    gamescope: GamescopeOptions
    check_web_media: bool
    display_mode: DisplayMode
    display_mode_skip: str
    easyrpg_mode: str


def _session_launch_version(
    stored_game: Mapping[str, object], target_path: str, game_id: int | None
) -> tuple[str, bool]:
    """(session_version, other_version) for a tracked launch.

    `other_version` is True for a version target whose version differs from
    the installed one: its sessions must not move the last played version.
    """
    default_version = str(stored_game.get("version") or "")
    if game_id is None or not target_path:
        return default_version, False
    normalized_target = _normalize_compare_path(target_path)
    canonical = _normalize_compare_path(stored_game.get("exe_path"))
    if canonical and normalized_target == canonical:
        return default_version, False
    from core.database import is_version_launch_target, list_game_launch_targets

    raw_targets = stored_game.get("launch_targets")
    targets: list[Mapping[str, object]]
    if isinstance(raw_targets, list):
        targets = [
            cast(Mapping[str, object], t)
            for t in cast(list[object], raw_targets)
            if isinstance(t, Mapping)
        ]
    else:
        targets = [
            cast(Mapping[str, object], t) for t in list_game_launch_targets(game_id)
        ]
    for target in targets:
        if not is_version_launch_target(target):
            continue
        if _normalize_compare_path(target.get("exe_path")) == normalized_target:
            from core.versions import normalize_version

            target_version = str(target.get("version") or "")
            other = normalize_version(target_version) != normalize_version(
                default_version
            )
            return target_version, other
    return default_version, False


def _normalize_compare_path(value: object) -> str:
    raw = str(value or "")
    if not raw.strip():
        return ""
    expanded = os.path.expanduser(raw)
    try:
        resolved = os.path.realpath(os.path.abspath(expanded))
    except (OSError, ValueError):
        resolved = os.path.abspath(expanded)
    return os.path.normcase(resolved)


def request_from_game(game: Mapping[str, object]) -> dict[str, object]:
    """Build a launch request from the persisted game settings."""
    path = str(game.get("exe_path") or "").strip()
    if not path:
        raise ValueError("Uninstalled games cannot be launched.")
    mode = normalize_launch_mode(game.get("launch_mode"))
    from core.database import html_builtin_player_enabled

    if (
        resolve_web_player(
            path, mode, game.get("html_player"), html_builtin_player_enabled()
        )
        == "browser"
    ):
        raise ValueError("Browser games cannot be launched by the runner.")
    return {
        "exe_path": path,
        "require_tracked": True,
        "command_line_args": str(game.get("command_line_args") or ""),
        "run_japanese_locale": bool(game.get("run_japanese_locale")),
        "run_wayland": bool(game.get("run_wayland")),
        "display_server": display_server.normalize_game_value(
            game.get("display_server")
        ),
        "auto_inject_ce": bool(game.get("auto_inject_ce")),
        "custom_prefix": str(game.get("custom_prefix") or ""),
        "proton_version": str(game.get("proton_version") or ""),
        "launch_mode": mode,
    }


# Games whose launch is between its start and the launcher's answer in this
# process. Windows has no run lock, and a Before launch command can run for
# minutes: a second Play must not start the commands and the game again.
_starting_lock = threading.Lock()
_starting: set[int] = set()
# Fallback save-operation lock used when launch_tracked runs outside Api
# (for example in the headless Steam runner).
_fallback_saves_busy_lock = threading.Lock()
_fallback_saves_busy: set[int] = set()


@contextmanager
def _default_save_operation(game_id: int) -> Generator[None]:
    from core.game_saves import SaveOperationBusyError

    with _fallback_saves_busy_lock:
        if game_id in _fallback_saves_busy:
            raise SaveOperationBusyError(
                "A save operation is already running for this game"
            )
        _fallback_saves_busy.add(game_id)
    try:
        yield
    finally:
        with _fallback_saves_busy_lock:
            _fallback_saves_busy.discard(game_id)


def _maybe_backup_saves_before_switch(
    game_id: int,
    stored_game: Mapping[str, object],
    launch_version: str,
    launch_exe: str,
    *,
    skip_switch_backup: bool,
    save_operation: Callable[[int], AbstractContextManager[None]] | None,
    backups_root: str | None,
    on_stage: Callable[[str], None] | None,
) -> dict[str, object] | None:
    """Back up the effective saves folder before switching versions, if needed.

    Returns an error payload when the launch must stop, or None to proceed.
    """
    if skip_switch_backup:
        return None
    from core.database import (
        backup_saves_on_version_switch_enabled,
        get_latest_play_session_version,
        get_save_backup_keep,
    )

    if not backup_saves_on_version_switch_enabled():
        return None
    last_version = get_latest_play_session_version(game_id)
    from core.game_saves import (
        BackupReason,
        GameSavesError,
        NothingToBackUpError,
        SaveOperationBusyError,
        backup_saves,
        has_content,
        is_version_switch,
        resolve_game_saves_folder,
    )

    if not is_version_switch(launch_version, last_version):
        return None
    # Detect from the launched executable, like the Saves section of a version.
    saves_game = {**stored_game, "exe_path": launch_exe} if launch_exe else stored_game
    effective, _detected = resolve_game_saves_folder(saves_game, game_id)
    if not effective or not has_content(effective):
        return None
    from core.host_platform import get_data_subdir

    root = backups_root if backups_root is not None else get_data_subdir("save-backups")
    lock_cm = save_operation or _default_save_operation
    try:
        with lock_cm(game_id):
            if on_stage is not None:
                on_stage("backing_up_saves")
            try:
                _ = backup_saves(
                    effective,
                    root,
                    game_id,
                    get_save_backup_keep(),
                    reason=BackupReason(
                        "version_switch",
                        str(last_version or "").strip(),
                        launch_version.strip(),
                    ),
                )
            finally:
                if on_stage is not None:
                    on_stage("")
    except NothingToBackUpError:
        return None
    except SaveOperationBusyError as exc:
        return {"success": False, "code": "game_busy", "error": str(exc)}
    except GameSavesError as exc:
        return {
            "success": False,
            "code": "save_backup_failed",
            "error_code": "save_backup_failed",
            "error": str(exc),
        }
    return None


REVIEW_GAME_ERROR = (
    "This game has launch commands from a backup. Review them in Game Detail → Launch."
)
REVIEW_GLOBAL_ERROR = (
    "Launch commands for every game came from a backup. "
    "Review them in Settings → Running games → Launch commands."
)


def _review_error(game: Mapping[str, object], settings: Mapping[str, str]) -> str:
    """Why imported commands that wait for Allow stop this launch, or ""."""
    game_lines = [game.get("pre_launch_command"), game.get("post_exit_command")]
    if game.get("launch_commands_review") and any(
        str(line or "").strip() for line in game_lines
    ):
        return REVIEW_GAME_ERROR
    global_lines = [
        settings.get("pre_launch_command"),
        settings.get("post_exit_command"),
    ]
    if settings.get("launch_commands_review") == "1" and any(
        str(line or "").strip() for line in global_lines
    ):
        return REVIEW_GLOBAL_ERROR
    return ""


def launch_tracked(
    launcher: Launcher,
    game_id: int | None,
    request: Mapping[str, object],
    on_tick: Callable[[dict[str, object]], None] | None = None,
    *,
    on_warning: Callable[[str], None] | None = None,
    after_commands_done: threading.Event | None = None,
    save_operation: Callable[[int], AbstractContextManager[None]] | None = None,
    backups_root: str | None = None,
    on_stage: Callable[[str], None] | None = None,
) -> Mapping[str, object]:
    """Launch a game and track its run.

    Before the game starts, the global then the game's Before launch command
    runs (core/launch_commands.py); a failure stops the launch. After the
    final exit (also after Stop), the game's then the global After exit
    command runs on a daemon thread; a failure calls `on_warning`.
    `after_commands_done` is set once nothing more will run.
    """
    exe_path = str(request.get("exe_path") or "")
    command_line_args = str(request.get("command_line_args") or "")
    run_japanese_locale = bool(request.get("run_japanese_locale", False))
    run_wayland = bool(request.get("run_wayland", False))
    auto_inject_ce = bool(request.get("auto_inject_ce", False))
    custom_prefix = str(request.get("custom_prefix") or "")
    proton_version = str(request.get("proton_version") or "")
    launch_mode = str(request.get("launch_mode") or "auto")
    target_path = os.path.expanduser((exe_path or "").strip())
    if game_id is not None and not (target_path and os.path.exists(target_path)):
        # Missing/empty path: fall back to the default exe, then other targets.
        # Only the default launch (empty request or the canonical path
        # itself) may fall back. An explicit launch-target path that was
        # deleted must error instead of silently launching a different file.
        # When nothing else exists either, pass the request through so the
        # launcher reports the missing file (and mocked launchers in tests
        # still see the requested path).
        from core.database import (
            get_all_games,
            is_version_launch_target,
            list_game_launch_targets,
        )

        canonical_path = next(
            (
                str(g.get("exe_path") or "").strip()
                for g in get_all_games()
                if g.get("id") == game_id
            ),
            "",
        )
        candidates = [
            os.path.expanduser(canonical_path),
            *[
                os.path.expanduser(str(t.get("exe_path") or "").strip())
                for t in list_game_launch_targets(game_id)
                if not is_version_launch_target(t)
            ],
        ]
        existing = [
            candidate
            for candidate in candidates
            if candidate and os.path.exists(candidate)
        ]
        is_default_request = not target_path or (
            canonical_path
            and _normalize_compare_path(target_path)
            == _normalize_compare_path(canonical_path)
        )
        if not is_default_request and existing:
            return {
                "success": False,
                "error": f"Executable not found at {target_path}",
            }
        target_path = next(
            iter(existing),
            target_path or os.path.expanduser(canonical_path),
        )

    print(
        f"Launching {target_path} (Args: {command_line_args}, JP Locale: {run_japanese_locale}, Xwayland fixes: {run_wayland}, Auto Inject CE: {auto_inject_ce}, Custom Prefix: {custom_prefix}, Proton Version: {proton_version}, Launch Mode: {launch_mode})"
    )

    from core.database import (
        UpdateTrial,
        get_all_games,
        get_open_update_trial,
        record_play_tick,
        record_update_trial_tick,
        start_play_session,
        update_playtime,
    )

    empty_game: dict[str, object] = {}
    stored_game = (
        next(
            (game for game in get_all_games() if game.get("id") == game_id),
            empty_game,
        )
        if game_id is not None
        else empty_game
    )
    from core.database import get_setting, normalize_tool_override

    def tool_enabled(name: str) -> bool:
        override = normalize_tool_override(stored_game.get(name))
        return override == "on" or (
            override == "default" and get_setting(f"{name}_enabled") == "true"
        )

    gamescope_options: GamescopeOptions | None = None
    if tool_enabled("gamescope"):
        global_gamescope = {
            key: value
            for key in gamescope.SETTINGS_DEFAULTS
            if (value := get_setting(key)) is not None
        }
        gamescope_options = gamescope.resolve_options(global_gamescope, stored_game)

    mode = display_server.effective_mode(
        request.get("display_server", stored_game.get("display_server")),
        get_setting(display_server.GAME_DISPLAY_SERVER_SETTING),
    )
    from core.host_platform import is_windows

    display_skip = ""
    if mode != "auto" and not is_windows():
        if gamescope_options is not None:
            display_skip = "gamescope"
        elif steam_env.gaming_mode():
            display_skip = "Steam Gaming Mode"
    if display_skip or is_windows():
        mode = "auto"

    from core.database import html_builtin_player_enabled

    if (
        request.get("require_tracked")
        and resolve_web_player(
            target_path,
            launch_mode,
            stored_game.get("html_player"),
            html_builtin_player_enabled(),
        )
        == "browser"
    ):
        return {
            "success": False,
            "error": "Browser games cannot be launched by the runner.",
        }

    from core.host_platform import is_linux

    lock_fd: int | None = None
    exit_owns_lock = False
    launch_ended = False
    owns_starting = False

    from core import launch_commands

    command_settings: dict[str, str] = {
        key: str(get_setting(key) or "")
        for key in ("pre_launch_command", "post_exit_command", "launch_commands_review")
    }
    command_context = launch_commands.CommandContext(
        game_id=int(game_id or 0),
        title=str(stored_game.get("title") or ""),
        version=str(stored_game.get("version") or ""),
        game_exe=target_path,
    )
    after_lines = (
        launch_commands.commands_for(stored_game, command_settings, "after")
        if game_id is not None
        else []
    )
    run_seconds = 0
    # The after commands start once both are known: the final exit, and that
    # the launch succeeded (the final callback can come first).
    final_seen = False
    launch_succeeded: bool | None = None
    after_started = False

    def finish_after_commands() -> None:
        if after_commands_done is not None:
            after_commands_done.set()

    def run_after_commands(seconds: int) -> None:
        try:
            for _level, line in after_lines:
                outcome = launch_commands.run_command(
                    line, command_context, "after", play_seconds=seconds
                )
                if not outcome.ok and on_warning is not None:
                    try:
                        on_warning(outcome.message("after"))
                    except Exception as exc:
                        print(f"Could not report the After exit command: {exc}")
        finally:
            finish_after_commands()

    def maybe_start_after_commands() -> None:
        # Called with `session_lock` held.
        nonlocal after_started
        if after_started or not final_seen or launch_succeeded is None:
            return
        after_started = True
        if not launch_succeeded or not after_lines:
            finish_after_commands()
            return
        threading.Thread(
            target=run_after_commands,
            args=(run_seconds,),
            name="wlib-after-exit-command",
            daemon=True,
        ).start()

    def release_lock() -> None:
        nonlocal lock_fd
        if lock_fd is not None:
            os.close(lock_fd)
            lock_fd = None

    launch_version, other_version = _session_launch_version(
        stored_game, target_path, game_id
    )
    session_id: int | None = None
    session_failed = False
    session_lock = threading.Lock()
    pending_ticks: list[tuple[int, bool]] = []
    crossed_update_trial: UpdateTrial | None = None

    def save_tick(delta: int, is_final: bool) -> None:
        nonlocal crossed_update_trial
        if game_id is None:
            return
        last_played_version: str | None = None
        try:
            if session_id is None:
                # No journal row could be created; still count the playtime.
                update_playtime(game_id, delta)
            elif other_version:
                last_played_version = record_play_tick(
                    game_id, session_id, delta, is_final, update_last_played=False
                )
            else:
                last_played_version = record_play_tick(
                    game_id, session_id, delta, is_final
                )
        except Exception:
            # The final tick still has to arrive: the Steam runner waits for
            # it to exit and the UI to mark the game stopped. Nothing was
            # saved, so it carries no playtime.
            if is_final and on_tick is not None:
                on_tick(
                    {
                        "gameId": game_id,
                        "delta": 0,
                        "isFinal": True,
                        "lastPlayedVersion": None,
                        "sessionId": session_id,
                    }
                )
            raise
        try:
            crossed = record_update_trial_tick(game_id, target_path, delta)
            if crossed is not None:
                crossed_update_trial = crossed
            if is_final and crossed_update_trial is not None:
                # The user can answer while the game still runs.
                still_open = get_open_update_trial(game_id)
                if (
                    still_open is None
                    or still_open["target_id"] != crossed_update_trial["target_id"]
                ):
                    crossed_update_trial = None
        except Exception as exc:
            _log.warning(
                "Failed to update trial playtime for game %s: %s", game_id, exc
            )
        if on_tick is not None:
            detail: dict[str, object] = {
                "gameId": game_id,
                "delta": max(int(delta), 0),
                "isFinal": bool(is_final),
                "lastPlayedVersion": last_played_version,
                "sessionId": session_id,
            }
            if is_final and crossed_update_trial is not None:
                detail["updateTrial"] = {
                    "targetId": crossed_update_trial["target_id"],
                    "version": crossed_update_trial["version"],
                    "oldVersion": crossed_update_trial["old_version"],
                    "oldLabel": crossed_update_trial["old_label"],
                }
                crossed_update_trial = None
            on_tick(detail)

    def on_exit(delta: int, is_final: bool = True) -> None:
        nonlocal launch_ended, run_seconds, final_seen
        if game_id is None:
            return
        with session_lock:
            run_seconds += max(int(delta), 0)
            if is_final:
                final_seen = True
                maybe_start_after_commands()
            try:
                if session_id is None and not session_failed:
                    pending_ticks.append((delta, is_final))
                else:
                    save_tick(delta, is_final)
            except Exception as e:
                print(f"Failed to update playtime for game {game_id}: {e}")
            finally:
                if is_final:
                    launch_ended = True
                    if exit_owns_lock:
                        release_lock()

    try:
        if game_id is not None and game_id > 0 and is_linux():
            from core.game_run_lock import acquire_launch_lock

            lock_fd = acquire_launch_lock(game_id)
            if lock_fd is None:
                return {
                    "success": False,
                    "code": "already_running",
                    "error": "Game is already running",
                }

        if game_id is not None:
            with _starting_lock:
                if game_id in _starting:
                    return {
                        "success": False,
                        "code": "starting",
                        "error": "Game is still starting",
                    }
                _starting.add(game_id)
                owns_starting = True
            review = _review_error(stored_game, command_settings)
            if review:
                return {
                    "success": False,
                    "code": "launch_commands_review",
                    "error": review,
                }
            backup_failure = _maybe_backup_saves_before_switch(
                game_id,
                stored_game,
                launch_version,
                target_path,
                skip_switch_backup=bool(request.get("skip_switch_backup")),
                save_operation=save_operation,
                backups_root=backups_root,
                on_stage=on_stage,
            )
            if backup_failure is not None:
                return backup_failure
            for _level, line in launch_commands.commands_for(
                stored_game, command_settings, "before"
            ):
                outcome = launch_commands.run_command(line, command_context, "before")
                if not outcome.ok:
                    return {
                        "success": False,
                        "code": "launch_command_failed",
                        "error": outcome.message("before"),
                    }

        optional_options: _OptionalLaunchOptions = {}
        if stored_game.get("html_player"):
            optional_options["html_player"] = str(stored_game["html_player"])
        if stored_game.get("easyrpg_mode"):
            optional_options["easyrpg_mode"] = str(stored_game["easyrpg_mode"])
        if gamescope_options is not None:
            optional_options["gamescope"] = gamescope_options
        if mode != "auto" or display_skip:
            optional_options["display_mode"] = mode
        if display_skip:
            optional_options["display_mode_skip"] = display_skip
        if (
            request.get("check_web_media")
            and target_path.lower().endswith((".html", ".htm"))
            and resolve_web_player(
                target_path,
                launch_mode,
                stored_game.get("html_player"),
                html_builtin_player_enabled(),
            )
            == "builtin"
        ):
            # Only HTML in the built-in player is checked; other launchers never see the option.
            optional_options["check_web_media"] = True

        result = launcher.launch(
            target_path,
            command_line_args,
            run_japanese_locale,
            run_wayland,
            auto_inject_ce,
            custom_prefix,
            proton_version,
            normalize_launch_mode(launch_mode),
            on_exit_callback=on_exit,
            game_id=game_id,
            sandbox_enabled=bool(stored_game.get("sandbox_enabled")),
            block_network=bool(stored_game.get("block_network")),
            game_title=str(stored_game.get("title") or ""),
            gamemode=tool_enabled("gamemode"),
            mangohud=tool_enabled("mangohud"),
            # Only passed when set, so launchers without the option keep working.
            **optional_options,
        )
        with session_lock:
            launch_succeeded = bool(result.get("success"))
            maybe_start_after_commands()
        if (
            result.get("success")
            and result.get("tracks_playtime", True)
            and game_id is not None
        ):
            with session_lock:
                # The final callback can run before launcher.launch returns.
                exit_owns_lock = not launch_ended
                try:
                    session_id = start_play_session(game_id, launch_version)
                except Exception as exc:
                    session_failed = True
                    print(f"Failed to start play session for game {game_id}: {exc}")
                for delta, is_final in pending_ticks:
                    try:
                        save_tick(delta, is_final)
                    except Exception as exc:
                        print(f"Failed to update playtime for game {game_id}: {exc}")
                pending_ticks.clear()
        return result
    except Exception as exc:
        # Launcher setup can still fail outside its own error paths (for
        # example creating the default Wine prefix). Keep the bridge
        # contract: report a failure payload instead of rejecting the call.
        print(f"Failed to launch game {game_id}: {exc}")
        return {"success": False, "error": str(exc) or "Could not launch the game."}
    finally:
        if owns_starting:
            with _starting_lock:
                _starting.discard(int(game_id or 0))
        if not exit_owns_lock:
            release_lock()
        with session_lock:
            if launch_succeeded is None:
                # The launch stopped before the game started: nothing runs after.
                launch_succeeded = False
                final_seen = True
                maybe_start_after_commands()

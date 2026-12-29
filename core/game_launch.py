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
from core.database import (
    game_as_launched,
    normalize_launch_mode,
    target_launch_mode,
)
from core.display_server import DisplayMode
from core.gamescope import GamescopeOptions
from core.launcher import Launcher
from core.messages import msg
from core.web_launch import resolve_web_player as resolve_web_player

_log = logging.getLogger(__name__)


class _OptionalLaunchOptions(TypedDict, total=False):
    html_player: str
    gamescope: GamescopeOptions
    check_web_media: bool
    display_mode: DisplayMode
    display_mode_skip: str
    easyrpg_mode: str
    runner_scripts: str
    nwjs_version: str


def _session_launch_version(
    stored_game: Mapping[str, object], target_path: str, game_id: int | None
) -> tuple[str, bool]:
    """(session_version, other_version) for a tracked launch.

    `other_version` is True for a target whose version differs from the
    installed one: its sessions must not move the last played version. A part
    without a version is recorded under its name.
    """
    from core.database import (
        default_part_version,
        default_target_version,
        has_parts,
        is_part_target,
        is_version_launch_target,
        list_game_launch_targets,
    )
    from core.game_parts import has_part_number

    default_version = str(stored_game.get("version") or "")
    if game_id is None or not target_path:
        return default_version, False
    normalized_target = _normalize_compare_path(target_path)
    canonical = _normalize_compare_path(stored_game.get("exe_path"))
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
    if canonical and normalized_target == canonical:
        name = str(stored_game.get("default_target_label") or "").strip()
        own = default_target_version(stored_game)
        other = default_part_version(stored_game) is not None
        if not own and name and (other or has_parts(targets) or has_part_number(name)):
            return name, True
        return (own, True) if other else (default_version, False)
    for target in targets:
        if not is_version_launch_target(target):
            continue
        if _normalize_compare_path(target.get("exe_path")) == normalized_target:
            from core.versions import normalize_version

            target_version = str(target.get("version") or "")
            other = normalize_version(target_version) != normalize_version(
                default_version
            )
            if not target_version.strip() and is_part_target(target):
                return str(target.get("label") or ""), True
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
    """Build a launch request from the persisted game settings.

    The request carries the game's launch mode. launch_tracked() puts the
    target's own mode in its place once it knows which target starts.
    """
    path = str(game.get("exe_path") or "").strip()
    if not path:
        raise ValueError(msg("game.message.uninstalled_games_cannot_launched"))
    mode = normalize_launch_mode(game.get("launch_mode"))
    from core.database import html_builtin_player_enabled

    if (
        resolve_web_player(
            path,
            game_as_launched(game)["launch_mode"],
            game.get("html_player"),
            html_builtin_player_enabled(),
        )
        == "browser"
    ):
        raise ValueError(msg("game.message.browser_games_cannot_launched_by_runner"))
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
                msg("tools.message.save_operation_already_running_for_game")
            )
        _fallback_saves_busy.add(game_id)
    try:
        yield
    finally:
        with _fallback_saves_busy_lock:
            _fallback_saves_busy.discard(game_id)


SaveOperation = Callable[[int], AbstractContextManager[None]]
# A function, because the folder can change while the game runs.
BackupsRoot = str | Callable[[], str]


def is_starting(game_id: int) -> bool:
    """True while this process prepares a launch of the game."""
    with _starting_lock:
        return game_id in _starting


def _root_now(backups_root: BackupsRoot | None) -> str:
    if isinstance(backups_root, str):
        return backups_root
    if backups_root is not None:
        return backups_root()
    from core.save_backup_folder import current_root

    return current_root()


def _back_up_session(
    game_id: int,
    game: Mapping[str, object],
    launch_exe: str,
    version: str,
    *,
    save_operation: SaveOperation,
    backups_root: BackupsRoot | None,
    on_copy: Callable[[], None] | None = None,
) -> bool:
    """Back up the saves when they differ from the game's newest backup.

    Returns True when it made a backup. Raises GameSavesError.
    """
    from core.game_saves import (
        GameSavesError,
        has_content,
        resolve_game_saves_folder,
    )

    # Detect from the executable that ran, like the version switch backup.
    saves_game = game_as_launched(game, launch_exe)
    effective, _detected = resolve_game_saves_folder(saves_game, game_id)
    if not effective or not has_content(effective):
        return False
    with save_operation(game_id):
        while True:
            root = _root_now(backups_root)
            try:
                made = _copy_changed_saves(
                    effective,
                    root,
                    game_id,
                    str(game.get("title") or ""),
                    version,
                    on_copy,
                )
            except GameSavesError:
                if _root_now(backups_root) == root:
                    raise
                continue
            # The app can move the backups while the Steam runner copies. The
            # backup then also goes to the new folder, where the user looks.
            if _root_now(backups_root) == root:
                return made


def _copy_changed_saves(
    effective: str,
    root: str,
    game_id: int,
    title: str,
    version: str,
    on_copy: Callable[[], None] | None,
) -> bool:
    from core.database import get_auto_save_backup_keep
    from core.game_saves import (
        AUTOMATIC_KIND,
        BackupReason,
        GameSavesError,
        NothingToBackUpError,
        backup_saves,
        game_backup_dir,
        list_backups,
        saves_match_backup,
    )
    from core.save_backup_folder import MSG_UNAVAILABLE, is_available

    if not is_available(root):
        raise GameSavesError(MSG_UNAVAILABLE)
    backup_dir = game_backup_dir(root, game_id, title)
    newest = next(iter(list_backups(backup_dir)), "")
    if newest and saves_match_backup(effective, os.path.join(backup_dir, newest)):
        return False
    if on_copy is not None:
        on_copy()
    try:
        _ = backup_saves(
            effective,
            root,
            game_id,
            get_auto_save_backup_keep(),
            reason=BackupReason(AUTOMATIC_KIND, version.strip()),
            title=title,
        )
    except NothingToBackUpError:
        return False
    return True


def _auto_backup_on() -> bool:
    """The setting; a database error must not stop an exit or a launch."""
    from core.database import auto_backup_saves_enabled

    try:
        return auto_backup_saves_enabled()
    except Exception as exc:
        print(f"Could not read the automatic save backup setting: {exc}")
        return False


def _catch_up_missed_backup(
    game_id: int,
    stored_game: Mapping[str, object],
    launch_exe: str,
    *,
    save_operation: SaveOperation,
    backups_root: BackupsRoot | None,
    on_stage: Callable[[str], None] | None,
    on_save_backup: Callable[[str], None] | None,
) -> None:
    """Back up what an earlier session saved when wLib did not see its end.

    A failure is reported and never stops the launch.
    """
    from core.database import get_latest_play_session_version, has_play_session
    from core.game_saves import SaveBackupsMovingError, SaveOperationBusyError

    if not _auto_backup_on():
        return
    staged = False

    def show_stage() -> None:
        nonlocal staged
        if on_stage is not None:
            staged = True
            on_stage("backing_up_saves")

    error = ""
    try:
        if not has_play_session(game_id):
            return
        made = _back_up_session(
            game_id,
            stored_game,
            launch_exe,
            get_latest_play_session_version(game_id),
            save_operation=save_operation,
            backups_root=backups_root,
            on_copy=show_stage,
        )
        if not made:
            return
    except (SaveOperationBusyError, SaveBackupsMovingError):
        # The user's own save operation or a move runs; the launch goes on.
        return
    except Exception as exc:
        print(f"Automatic save backup of game {game_id} failed: {exc}")
        error = str(exc) or msg("game.message.backup_failed")
    finally:
        if staged and on_stage is not None:
            on_stage("")
    if on_save_backup is not None:
        on_save_backup(error)


def _maybe_backup_saves_before_switch(
    game_id: int,
    stored_game: Mapping[str, object],
    launch_version: str,
    launch_exe: str,
    *,
    save_operation: SaveOperation,
    backups_root: BackupsRoot | None,
    on_stage: Callable[[str], None] | None,
) -> tuple[dict[str, object] | None, bool]:
    """Back up the effective saves folder before switching versions, if needed.

    Returns an error payload when the launch must stop, and whether it made
    a backup.
    """
    from core.database import (
        backup_saves_on_version_switch_enabled,
        get_latest_play_session_version,
        get_save_backup_keep,
    )

    if not backup_saves_on_version_switch_enabled():
        return None, False
    last_version = get_latest_play_session_version(game_id)
    from core.game_saves import (
        BackupReason,
        GameSavesError,
        NothingToBackUpError,
        SaveBackupsMovingError,
        SaveOperationBusyError,
        backup_saves,
        has_content,
        is_version_switch,
        resolve_game_saves_folder,
    )

    if not is_version_switch(launch_version, last_version):
        return None, False
    # Detect from the launched executable, like the Saves section of a version.
    saves_game = game_as_launched(stored_game, launch_exe)
    effective, _detected = resolve_game_saves_folder(saves_game, game_id)
    if not effective or not has_content(effective):
        return None, False
    try:
        with save_operation(game_id):
            if on_stage is not None:
                on_stage("backing_up_saves")
            try:
                _ = backup_saves(
                    effective,
                    _root_now(backups_root),
                    game_id,
                    get_save_backup_keep(),
                    reason=BackupReason(
                        "version_switch",
                        str(last_version or "").strip(),
                        launch_version.strip(),
                    ),
                    title=str(stored_game.get("title") or ""),
                )
            finally:
                if on_stage is not None:
                    on_stage("")
    except NothingToBackUpError:
        return None, False
    except SaveOperationBusyError as exc:
        return {"success": False, "code": "game_busy", "error": str(exc)}, False
    except SaveBackupsMovingError as exc:
        return {"success": False, "code": "game_busy", "error": str(exc)}, False
    except GameSavesError as exc:
        return {
            "success": False,
            "code": "save_backup_failed",
            "error_code": "save_backup_failed",
            "error": str(exc),
        }, False
    return None, True


REVIEW_GAME_ERROR = msg("game.message.game_has_launch_commands_from_backup")
REVIEW_GLOBAL_ERROR = msg("game.message.launch_commands_for_every_game_came")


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
    exit_backup_done: threading.Event | None = None,
    save_operation: SaveOperation | None = None,
    exit_save_operation: SaveOperation | None = None,
    backups_root: BackupsRoot | None = None,
    on_stage: Callable[[str], None] | None = None,
    on_save_backup: Callable[[str], None] | None = None,
) -> Mapping[str, object]:
    """Launch a game and track its run.

    The target that starts decides the launch mode: its own mode, else the
    requested one (the game's).

    Before the game starts, the global then the game's Before launch command
    runs (core/launch_commands.py); a failure stops the launch. After the
    final exit (also after Stop), a daemon thread makes the automatic save
    backup, then runs the game's and the global After exit command; a failed
    command calls `on_warning`. `exit_backup_done` is set once the backup part
    is over, `after_commands_done` once nothing more will run.

    `on_save_backup(error)` reports each automatic backup that was made (error
    "") or failed. `exit_save_operation` holds the game's saves after the exit;
    it may wait, `save_operation` holds them before the start.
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
                "error": msg("game.message.executable_not_found", path=target_path),
            }
        target_path = next(
            iter(existing),
            target_path or os.path.expanduser(canonical_path),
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
    own_mode = target_launch_mode(stored_game, target_path)
    if own_mode:
        if normalize_launch_mode(launch_mode) == "custom":
            # The whole line is the game's custom command, not arguments.
            command_line_args = ""
        launch_mode = own_mode

    print(
        f"Launching {target_path} (Args: {command_line_args}, JP Locale: {run_japanese_locale}, Xwayland fixes: {run_wayland}, Auto Inject CE: {auto_inject_ce}, Custom Prefix: {custom_prefix}, Proton Version: {proton_version}, Launch Mode: {launch_mode})"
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
            display_skip = "Steam Gaming Mode"  # i18n-ignore: for the log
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
            "error": msg("game.message.browser_games_cannot_launched_by_runner"),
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
    launch_version, other_version = _session_launch_version(
        stored_game, target_path, game_id
    )
    command_context = launch_commands.CommandContext(
        game_id=int(game_id or 0),
        title=str(stored_game.get("title") or ""),
        version=launch_version,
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
    run_tracked = False

    def back_up_after_exit() -> None:
        # On shutdown the game can still run; the next launch catches up.
        if game_id is None or getattr(launcher, "shutting_down", False) is True:
            return
        from core.database import get_game
        from core.game_saves import GameRunsAgainError

        error = ""
        try:
            # Read again: the user can choose a saves folder while the game runs.
            game = get_game(game_id)
            if game is None or not _back_up_session(
                game_id,
                game,
                target_path,
                launch_version,
                save_operation=exit_save_operation
                or save_operation
                or _default_save_operation,
                backups_root=backups_root,
            ):
                return
        except GameRunsAgainError:
            # The end of the new session, or the launch after it, covers this one.
            return
        except Exception as exc:
            print(f"Automatic save backup of game {game_id} failed: {exc}")
            error = str(exc) or msg("game.message.backup_failed")
        if on_save_backup is not None:
            on_save_backup(error)

    def finish_exit_backup() -> None:
        if exit_backup_done is not None:
            exit_backup_done.set()

    def finish_after_commands() -> None:
        finish_exit_backup()
        if after_commands_done is not None:
            after_commands_done.set()

    def run_after_exit(seconds: int, auto_backup: bool) -> None:
        try:
            if auto_backup:
                try:
                    back_up_after_exit()
                except Exception as exc:
                    print(f"Could not report the automatic save backup: {exc}")
            finish_exit_backup()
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
        auto_backup = bool(launch_succeeded and run_tracked and _auto_backup_on())
        if not launch_succeeded or not (after_lines or auto_backup):
            finish_after_commands()
            return
        threading.Thread(
            target=run_after_exit,
            args=(run_seconds, auto_backup),
            name="wlib-after-exit",
            daemon=True,
        ).start()

    def release_lock() -> None:
        nonlocal lock_fd
        if lock_fd is not None:
            os.close(lock_fd)
            lock_fd = None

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
                    "error": msg("game.message.game_already_running"),
                }

        if game_id is not None:
            with _starting_lock:
                if game_id in _starting:
                    return {
                        "success": False,
                        "code": "starting",
                        "error": msg("game.message.game_still_starting"),
                    }
                _starting.add(game_id)
                owns_starting = True
            review = _review_error(stored_game, command_settings)
            if review:
                return {
                    "success": False,
                    "code": "launch_commands_review",
                    "error": review,
                    # Where the page sends the user.
                    "open": "settings" if review == REVIEW_GLOBAL_ERROR else "game",
                }
            if not request.get("skip_switch_backup"):
                hold_saves = save_operation or _default_save_operation
                backup_failure, backed_up = _maybe_backup_saves_before_switch(
                    game_id,
                    stored_game,
                    launch_version,
                    target_path,
                    save_operation=hold_saves,
                    backups_root=backups_root,
                    on_stage=on_stage,
                )
                if backup_failure is not None:
                    return backup_failure
                if not backed_up:
                    _catch_up_missed_backup(
                        game_id,
                        stored_game,
                        target_path,
                        save_operation=hold_saves,
                        backups_root=backups_root,
                        on_stage=on_stage,
                        on_save_backup=on_save_backup,
                    )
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
        if stored_game.get("runner_scripts"):
            optional_options["runner_scripts"] = str(stored_game["runner_scripts"])
        if stored_game.get("nwjs_version"):
            optional_options["nwjs_version"] = str(stored_game["nwjs_version"])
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
            run_tracked = bool(result.get("tracks_playtime", True))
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
        return {
            "success": False,
            "error": str(exc) or msg("game.message.could_not_launch_game"),
        }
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

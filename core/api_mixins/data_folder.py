# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings, "Data folder": where wLib keeps its data on this device.

The change itself happens between two starts of wLib
(`core/data_folder_start.py`): the window closes, a small process moves the
data, and wLib starts again.
"""

from __future__ import annotations

import os
import sqlite3
import threading

from core import data_folder as df
from core import i18n
from core.api_mixins.app_update import ACTIVE_STATES, READY_STATES, AppUpdateMixin
from core.bridge_exposure import python_only
from core.data_folder_check import FolderPlan, FolderRefused, validate_data_folder
from core.data_folder_move import FAILURES, MoveError, finish, list_data
from core.host_platform import (
    MOD_CHANGES_FILE,
    data_dir_override,
    get_base_data_dir,
    get_data_dir,
)
from core.messages import msg

_BUSY_TEXT = {
    "game": msg("settings.message.game_running"),
    "import": msg("settings.message.library_import_running"),
    "files": msg("settings.message.wlib_changing_game_files"),
}
MSG_OVERRIDE = msg("settings.message.environment_variable_wlib_data_dir_sets")


def _protected_places() -> list[tuple[str, str]]:
    """Folders that belong to games and backups, each with the reason."""
    from core import database
    from core.archive_install import absolute_game_path
    from core.game_files import game_roots, load_context
    from core.save_backup_folder import configured_folder
    from core.storage_usage import unsafe_game_root

    context = load_context()
    places = [
        (folder, msg("settings.message.folder_inside_library_folder", folder=folder))
        for folder in context.library_folders
    ]
    backups = configured_folder()
    if backups:
        places.append(
            (
                backups,
                msg(
                    "settings.message.folder_inside_save_backup_folder", folder=backups
                ),
            )
        )
    for game in database.get_all_games():
        if not absolute_game_path(game.get("exe_path")):
            continue
        title = str(game.get("title") or msg("common.message.some_game"))
        places += [
            (item.root, msg("settings.message.folder_inside_game_folder", title=title))
            for item in game_roots(game, context)
            # A game that lies loose in the home folder does not own it.
            if item.root and not unsafe_game_root(item.root, context.library_folders)
        ]
    return places


class DataFolderMixin(AppUpdateMixin):
    """Extends AppUpdateMixin, whose restart and busy check it uses."""

    def _data_folder_busy(self) -> str:
        """Why the data cannot move now, or ""."""
        kind, _reason = self._app_update_busy()
        if kind:
            return _BUSY_TEXT[kind]
        with self._status_lock:
            tools_busy = (
                self._deps_install_status["running"]
                or self._rtp_install_status["running"]
                or bool(self._sandbox_install_status.get("running"))
                or bool(self._rpgm_runner_install_status.get("running"))
                or bool(self._proton_download_status.get("running"))
                or self._prefix_tool is not None
                and self._prefix_tool.poll() is None
            )
        if (
            tools_busy
            or self._umu_download.status().get("running")
            or self._umu_prepare.status().get("running")
            or self._easyrpg_install_job.status()["state"] == "running"
            or self._nwjs_download.running()
        ):
            return msg("settings.message.wlib_installing_something")
        if self._storage_busy():
            return msg("settings.message.wlib_cleaning_up_storage")
        if os.path.lexists(os.path.join(get_data_dir(), MOD_CHANGES_FILE)):
            return msg("settings.message.mod_change_not_finished")
        state = self._app_update_state()
        if state in ACTIVE_STATES:
            return msg("settings.message.wlib_downloading_update_of_itself")
        if state in READY_STATES or os.path.lexists(self._app_update_paths().pending):
            return msg("settings.message.update_of_wlib_ready")
        from core.data_folder_start import runner_problem

        return runner_problem(get_base_data_dir())

    def _storage_busy(self) -> bool:
        with self._storage_lock:
            pair = self._storage_pair
        return pair is not None and pair[0].task_lock.locked()

    def _data_folder_plan(self, path: object) -> FolderPlan:
        base, current = get_base_data_dir(), get_data_dir()
        return validate_data_folder(
            base if isinstance(path, str) and not path.strip() else path,
            base=base,
            current=current,
            protected=_protected_places(),
            contents=lambda: list_data(current, is_base=df.same_path(current, base)),
        )

    def get_data_folder(self) -> dict[str, object]:
        """The folder in use, and how the last change of it ended."""
        base = get_base_data_dir()
        override = data_dir_override()
        payload: dict[str, object] = {
            "success": True,
            "path": get_data_dir(),
            "default_path": base,
            "is_default": not df.chosen_folder(base),
            "override": bool(override),
            "result": "",
            "error": "",
            "wanted": "",
            "left_in": "",
            "left": [],
            "left_count": 0,
            "left_kept": False,
        }
        record = None if override else df.read_record(base)
        if record is not None and record.state not in ("requested", "moving"):
            # Files that are left show until they are gone, a result only once.
            payload.update(
                left_in=record.left_in,
                left=list(record.left),
                left_count=record.left_count,
                left_kept=record.left_kept,
            )
            if not record.seen:
                payload.update(
                    result=record.result, error=record.error, wanted=record.target
                )
        return payload

    def acknowledge_data_folder_result(self) -> dict[str, object]:
        """The user has read how the last change ended."""
        try:
            df.mark_seen(get_base_data_dir())
        except OSError as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True}

    def plan_data_folder_change(self, path: object = "") -> dict[str, object]:
        """Check a folder and say what a change to it does. Changes nothing.
        An empty path means the default folder."""
        if data_dir_override():
            return {"success": False, "error": MSG_OVERRIDE, "error_code": "override"}
        try:
            if not (isinstance(path, str) and path.strip()):
                # Files that an earlier move could not delete would be in the way.
                self._finish_data_folder_move()
            plan = self._data_folder_plan(path)
        except FolderRefused as exc:
            return {"success": False, "error": str(exc), "error_code": exc.code}
        except (MoveError, *FAILURES) as exc:
            return {
                "success": False,
                "error": msg("settings.message.wlib_cannot_check_folder", reason=exc),
            }
        return {
            "success": True,
            "action": plan.action,
            "target": plan.target,
            "bytes": plan.bytes,
            "free": plan.free,
            "exposed": plan.exposed,
        }

    def start_data_folder_change(
        self, path: object = "", action: object = "", target: object = ""
    ) -> dict[str, object]:
        """Close wLib and change the folder. `action` and `target` are what the
        user confirmed; anything else must be asked again."""
        if data_dir_override():
            return {"success": False, "error": MSG_OVERRIDE, "error_code": "override"}
        base, current = get_base_data_dir(), get_data_dir()
        with self._data_folder_lock:
            waiting = df.read_record(base)
            if self._data_folder_changing and (
                # Else the new process gave up waiting for this one.
                waiting is not None and waiting.state in ("requested", "moving")
            ):
                return {
                    "success": False,
                    "error": msg("settings.message.wlib_about_to_restart"),
                }
            busy = self._data_folder_busy()
            if busy:
                return {"success": False, "error": busy, "error_code": "busy"}
            try:
                self._finish_data_folder_move()
                plan = self._data_folder_plan(path)
            except FolderRefused as exc:
                return {"success": False, "error": str(exc), "error_code": exc.code}
            except (MoveError, *FAILURES) as exc:
                return {
                    "success": False,
                    "error": msg(
                        "settings.message.wlib_cannot_check_folder", reason=exc
                    ),
                }
            if plan.action not in ("move", "use") or (
                plan.action != action or plan.target != target
            ):
                return {
                    "success": False,
                    "error": msg("settings.message.folder_changed_since_chose"),
                    "error_code": "changed",
                }
            choice = df.current_choice(base)
            record = df.MoveRecord(
                source=current,
                target=plan.target,
                action=plan.action,
                source_created=choice.created,
                device=df.drive_of(plan.target),
                language=i18n.language(),
            )
            try:
                df.remove_record(base)
                df.write_record(base, record)
            except OSError as exc:
                return {
                    "success": False,
                    "error": msg("settings.message.could_not_save_change", reason=exc),
                }
            from core.app_update import restart_command

            try:
                _ = self._app_update_spawn(restart_command(os.getpid()))
            except OSError as exc:
                df.remove_record(base)
                return {
                    "success": False,
                    "error": msg("common.message.could_not_start", reason=exc),
                }
            self._data_folder_changing: bool = True
        timer = threading.Timer(0.3, self._app_update_close_window)
        timer.daemon = True
        timer.start()
        return {"success": True}

    def _finish_data_folder_move(self) -> None:
        with self._data_folder_finish_lock:
            _ = finish(get_base_data_dir())

    @python_only
    def finish_data_folder_move_on_start(self) -> None:
        """The library opened: delete the old copy of a move in the background,
        or the partial copy of one that did not happen."""
        if data_dir_override():
            return
        record = df.read_record(get_base_data_dir())
        if record is None or record.state not in ("moved", "undo"):
            return

        def work() -> None:
            try:
                self._finish_data_folder_move()
            except (OSError, ValueError, sqlite3.Error) as exc:
                print(f"[wLib] Could not finish the data folder move: {exc}")
                return
            self._post_ui_event("wlib-data-folder", self.get_data_folder())

        threading.Thread(target=work, name="wlib-data-folder", daemon=True).start()

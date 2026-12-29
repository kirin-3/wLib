# SPDX-License-Identifier: GPL-3.0-or-later
"""Launch, stop, Steam, sandbox, launch targets and companion tools."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, cast

from core import database, ui_events
from core.host_platform import (
    host_command,
    host_which,
    is_linux,
    is_windows,
    unsupported_on_host,
)
from core.bridge_exposure import hide_from_js, python_only
from core.api_mixins.base import ApiBase
from core.messages import msg, read_message

if TYPE_CHECKING:
    from core.steam_sync import SteamSync


def _detect_launch_target_root(
    game: Mapping[str, object], exe_path: str, version: str
) -> tuple[str, str]:
    """Detect the install root for a launch target using the uninstall root rule."""
    from core.game_files import detect_root, load_context

    return detect_root(
        {**game, "exe_path": exe_path, "version": version},
        load_context(),
    )


def detect_part_root(
    game: Mapping[str, object], exe_path: str, version: str, target_id: int | None
) -> str:
    """The install folder of a part. The folder of all seasons is not one of them."""
    from core.archive_install import absolute_game_path, is_within_real, real_path
    from core.database import is_version_launch_target, list_game_launch_targets

    root, _source = _detect_launch_target_root(game, exe_path, version)
    if not root:
        return ""
    others = [
        str(game.get("exe_path") or ""),
        *(
            t["exe_path"]
            for t in list_game_launch_targets(int(str(game["id"])))
            if t["id"] != target_id and is_version_launch_target(t)
        ),
    ]
    root_real = real_path(root)
    if any(
        other and is_within_real(real_path(absolute_game_path(other)), root_real)
        for other in others
    ):
        return os.path.dirname(absolute_game_path(exe_path))
    return root


def _optional_target_text(value: object, field_name: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(
            msg("internal.arguments.launch_target_must_text", name=field_name)
        )
    return value.strip()


def _busy_code(reason: str) -> str:
    """`web_media_converting` opens the progress dialog; other busy reasons are a toast."""
    from core.web_video import WEB_MEDIA_BUSY

    return "web_media_converting" if reason == WEB_MEDIA_BUSY else "game_busy"


def _is_auto_version_label(label: str, version: str) -> bool:
    from core.database import format_version_target_label

    clean = label.strip()
    return clean in (format_version_target_label(version), "Previous version")


class LaunchMixin(ApiBase):
    def open_steam_keyboard(self) -> dict[str, object]:
        from core import steam_env

        if not is_linux() or not steam_env.gaming_mode():
            return {"success": False, "code": "unsupported"}
        try:
            _ = subprocess.Popen(
                host_command(["steam", "steam://open/keyboard"]),
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True}

    def get_sandbox_status(self) -> dict[str, object]:
        from core.game_sandbox import get_sandbox_status

        return dict(get_sandbox_status())

    def recheck_sandbox_status(self) -> dict[str, object]:
        from core.game_sandbox import get_sandbox_status

        return dict(get_sandbox_status(recheck=True))

    def get_locale_emulator_status(self) -> dict[str, object]:
        from core.locale_emulator import get_status

        return dict(get_status())

    def recheck_locale_emulator_status(self) -> dict[str, object]:
        from core.locale_emulator import get_status

        return dict(get_status(recheck=True))

    def get_sandbox_install_info(self) -> dict[str, object]:
        from core.game_sandbox import get_sandbox_install_info

        return get_sandbox_install_info()

    def get_sandbox_install_status(self) -> dict[str, object]:
        with self._status_lock:
            return dict(self._sandbox_install_status)

    def get_auto_launch_runtime(
        self,
        exe_path: object = "",
        auto_inject_ce: object = False,
        custom_prefix: object = "",
        proton_version: object = "",
        sandboxed: object = False,
        easyrpg_mode: object = "",
    ) -> dict[str, object]:
        """Resolve which runtime Auto Detect will use for a target and settings."""
        from core.rpgmaker_runner import resolve_auto_runtime

        result = resolve_auto_runtime(
            str(exe_path or ""),
            auto_inject_ce=bool(auto_inject_ce),
            custom_prefix=str(custom_prefix or ""),
            proton_version=str(proton_version or ""),
            sandboxed=bool(sandboxed),
            runner_available=lambda: self.launcher.get_rpgmaker_linux_runner_status()[
                "available"
            ],
            easyrpg_mode=easyrpg_mode if isinstance(easyrpg_mode, str) else "",
        )
        return dict(result)

    def install_sandbox_tool(self, tool: str = "") -> dict[str, object]:
        from core import game_sandbox

        expected = "bwrap" if is_linux() else "sandboxie" if is_windows() else ""
        if not expected or (tool and tool != expected):
            return {
                "success": False,
                "code": "unsupported_platform",
                "error": msg("game.message.sandbox_installer_unavailable_on_host"),
            }
        with self._status_lock:
            if self._sandbox_install_status["running"]:
                return {
                    "success": False,
                    "error": msg("game.message.sandbox_installation_already_running"),
                }
            self._sandbox_install_status: dict[str, object] = {
                "running": True,
                "done": 0,
                "total": 1,
                "current": msg("game.message.installing_sandbox_tool"),
                "error": "",
            }

        def install() -> None:
            error = ""
            try:
                game_sandbox.install_sandbox_tool(expected)
            except Exception as exc:
                error = str(exc)
            try:
                status = game_sandbox.get_sandbox_status(recheck=True)
                if not error and status["status"] != "ready":
                    error = status["reason"]
            except Exception as exc:
                error = error or str(exc)
            with self._status_lock:
                self._sandbox_install_status = {
                    "running": False,
                    "done": 0 if error else 1,
                    "total": 1,
                    "current": "",
                    "error": error,
                }

        threading.Thread(target=install, daemon=True).start()
        return {"success": True}

    def set_sandbox_for_all_games(self, enabled: object) -> dict[str, object]:
        from core.database import set_sandbox_for_all_games

        if not isinstance(enabled, bool):
            return {
                "success": False,
                "error": msg("internal.launch.sandbox_preference_must_boolean"),
            }
        changed = set_sandbox_for_all_games(enabled)
        return {"success": True, "changed": len(changed), "undo_ids": changed}

    def set_sandbox_for_games(
        self, game_ids: object, enabled: object
    ) -> dict[str, object]:
        """Set the sandbox preference of some games (Undo of the change above)."""
        from core.database import set_sandbox_for_games

        if not isinstance(enabled, bool):
            return {
                "success": False,
                "error": msg("internal.launch.sandbox_preference_must_boolean"),
            }
        if not isinstance(game_ids, list):
            return {
                "success": False,
                "error": msg("internal.launch.game_ids_must_list"),
            }
        ids = [self._coerce_db_id(value) for value in cast(list[object], game_ids)]
        known = [value for value in ids if value is not None]
        if len(known) != len(ids):
            return {"success": False, "error": msg("internal.launch.invalid_game_id")}
        return {"success": True, "changed": set_sandbox_for_games(known, enabled)}

    def open_game_sandbox_folder(self, game_id: int) -> dict[str, object]:
        from core.database import get_game
        from core.game_sandbox import sandbox_folder

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None or get_game(coerced_id) is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        folder = sandbox_folder(coerced_id)
        try:
            os.makedirs(folder, exist_ok=True)
            return dict(self._open_path_with_system_handler(folder))
        except OSError as exc:
            return {"success": False, "error": str(exc)}

    def _web_player_exports_path(self, game_id: int) -> str | None:
        from core.game_sandbox import web_player_exports_folder

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None or database.get_game(coerced_id) is None:
            return None
        return web_player_exports_folder(coerced_id)

    def get_web_player_exports(self, game_id: int) -> dict[str, object]:
        folder = self._web_player_exports_path(game_id)
        if folder is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        try:
            if os.path.islink(folder):
                return {"success": True, "count": 0}
            with os.scandir(folder) as entries:
                count = sum(
                    1
                    for entry in entries
                    if not entry.name.startswith(".")
                    and not entry.name.endswith(".crdownload")
                    and entry.is_file(follow_symlinks=False)
                )
        except FileNotFoundError:
            count = 0
        except OSError as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True, "count": count}

    def open_web_player_exports_folder(self, game_id: int) -> dict[str, object]:
        folder = self._web_player_exports_path(game_id)
        if folder is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        if os.path.islink(folder) or not os.path.isdir(folder):
            return {
                "success": False,
                "error": msg("game.message.games_exports_folder_does_not_exist"),
            }
        try:
            return dict(self._open_path_with_system_handler(folder))
        except OSError as exc:
            return {"success": False, "error": str(exc)}

    def list_companion_tools(self) -> dict[str, object]:
        return {"success": True, "tools": database.list_companion_tools()}

    def save_companion_tool(self, tool: object = None) -> dict[str, object]:
        import sqlite3

        if not isinstance(tool, Mapping):
            return {
                "success": False,
                "error": msg("internal.launch.tool_definition_must_object"),
            }
        fields = dict(cast(Mapping[str, object], tool))
        if "id" in fields:
            fields["id"] = self._coerce_db_id(fields["id"])
            if fields["id"] is None:
                return {
                    "success": False,
                    "error": msg("internal.launch.tool_id_invalid"),
                }
        try:
            return {"success": True, "tool": database.save_companion_tool(fields)}
        except (ValueError, TypeError, sqlite3.Error) as exc:
            return {
                "success": False,
                "error": msg(
                    "common.named_reason",
                    name=fields.get("name", msg("game.message.tool")),
                    reason=exc,
                ),
            }

    def delete_companion_tool(self, tool_id: object = None) -> dict[str, object]:
        tool_id = self._coerce_db_id(tool_id)
        if tool_id is None or not database.delete_companion_tool(tool_id):
            return {"success": False, "error": msg("common.message.tool_not_found")}
        return {"success": True}

    def get_game_companion_tools(self, game_id: object = None) -> dict[str, object]:
        game_id = self._coerce_db_id(game_id)
        if game_id is None or database.get_game(game_id) is None:
            return {"success": False, "error": msg("common.message.game_not_found")}
        return {"success": True, "tools": database.get_game_companion_tools(game_id)}

    def set_game_companion_tool_override(
        self, game_id: object = None, tool_id: object = None, visible: object = None
    ) -> dict[str, object]:
        game_id = self._coerce_db_id(game_id)
        tool_id = self._coerce_db_id(tool_id)
        tool = database.get_companion_tool(tool_id) if tool_id is not None else None
        name = tool["name"] if tool else msg("game.message.tool")
        if game_id is None or database.get_game(game_id) is None:
            return {
                "success": False,
                "error": msg("game.message.game_not_found", name=name),
            }
        if tool is None or tool_id is None:
            return {"success": False, "error": msg("common.message.tool_not_found")}
        if visible is not None and not isinstance(visible, bool):
            return {
                "success": False,
                "error": msg(
                    "internal.launch.visible_must_true_false_or_null", name=name
                ),
            }
        database.set_game_companion_tool_override(game_id, tool_id, visible)
        return {"success": True}

    def list_launchable_companion_tools(
        self, game_id: object = None
    ) -> dict[str, object]:
        if not is_linux():
            return unsupported_on_host(
                msg("game.message.custom_tools_only_available_on_linux")
            )
        game_id = self._coerce_db_id(game_id)
        if game_id is None or database.get_game(game_id) is None:
            return {"success": False, "error": msg("common.message.game_not_found")}
        tools: list[database.CompanionTool] = [
            tool
            for tool in database.get_game_companion_tools(game_id)
            if tool["visible"]
        ]
        return {
            "success": True,
            "tools": self.launcher.list_launchable_tools(game_id, tools),
        }

    def launch_companion_tool(
        self, game_id: object = None, tool_id: object = None
    ) -> dict[str, object]:
        game_id = self._coerce_db_id(game_id)
        tool_id = self._coerce_db_id(tool_id)
        tool = database.get_companion_tool(tool_id) if tool_id is not None else None
        name = tool["name"] if tool else msg("game.message.tool_number", number=tool_id)
        if not is_linux():
            return unsupported_on_host(
                msg("common.message.only_available_on_linux", name=name)
            )
        if tool is None:
            return {
                "success": False,
                "error": msg("game.message.tool_not_found", name=name),
            }
        if game_id is None or database.get_game(game_id) is None:
            return {
                "success": False,
                "error": msg("game.message.game_not_found", name=name),
            }
        if not any(
            entry["id"] == tool_id and entry["visible"]
            for entry in database.get_game_companion_tools(game_id)
        ):
            return {
                "success": False,
                "error": msg("game.message.tool_not_shown_for_game", name=name),
            }
        return self.launcher.launch_companion_tool(game_id, tool)

    def get_launch_targets(self, game_id: object = None) -> list[dict[str, object]]:
        import sqlite3

        from core.database import list_game_launch_targets

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None:
            return []

        list_targets_fn = cast(
            Callable[[int], list[dict[str, object]]], list_game_launch_targets
        )

        try:
            return list_targets_fn(coerced_id)
        except (sqlite3.Error, TypeError, OverflowError) as exc:
            print(f"Failed to list launch targets for game {coerced_id}: {exc}")
            return []

    def detect_launch_target_root(
        self,
        game_id: object = None,
        exe_path: object = "",
        version: object = "",
    ) -> dict[str, object]:
        coerced_game_id = self._coerce_db_id(game_id)
        if coerced_game_id is None:
            return {
                "success": False,
                "error": msg("game.message.parent_game_not_found"),
                "error_code": "game_not_found",
            }
        game = database.get_game(coerced_game_id)
        if game is None:
            return {
                "success": False,
                "error": msg("game.message.parent_game_not_found"),
                "error_code": "game_not_found",
            }
        try:
            clean_exe = _optional_target_text(
                exe_path, "executable path"
            )  # i18n-ignore: for wrong arguments
            clean_version = _optional_target_text(version, "version")
        except ValueError as exc:
            return {"success": False, "error": str(exc), "error_code": "invalid_target"}
        root, source = _detect_launch_target_root(game, clean_exe, clean_version)
        return {"success": True, "install_root": root, "root_source": source}

    def create_launch_target(
        self,
        game_id: object = None,
        label: object = "",
        exe_path: object = "",
        sort_order: object | None = None,
        version: object = "",
        version_kind: object = "",
        install_root: object = "",
    ) -> dict[str, object]:
        import sqlite3

        from core.database import (
            LAUNCH_TARGET_PART_KIND,
            add_game_launch_target,
            format_version_target_label,
            validate_launch_target_version_kind,
        )

        coerced_game_id = self._coerce_db_id(game_id)
        if coerced_game_id is None:
            return {
                "success": False,
                "error": msg("game.message.parent_game_not_found"),
                "error_code": "game_not_found",
            }

        try:
            clean_version = _optional_target_text(version, "version")
            clean_kind = validate_launch_target_version_kind(version_kind)
            clean_install_root = _optional_target_text(
                install_root, "install folder"
            )  # i18n-ignore: for wrong arguments
        except ValueError as exc:
            return {"success": False, "error": str(exc), "error_code": "invalid_target"}

        if clean_version and not clean_kind:
            clean_kind = "installed"
        if not clean_kind:
            clean_version = ""
            clean_install_root = ""

        effective_label = label
        if clean_kind == LAUNCH_TARGET_PART_KIND and not (
            isinstance(effective_label, str) and effective_label.strip()
        ):
            return {
                "success": False,
                "error": msg("game.message.enter_name_for_part"),
                "error_code": "invalid_target",
            }
        if clean_kind and (
            effective_label is None
            or (isinstance(effective_label, str) and not effective_label.strip())
        ):
            effective_label = format_version_target_label(clean_version)

        if (
            clean_kind in ("installed", LAUNCH_TARGET_PART_KIND)
            and not clean_install_root
            and isinstance(exe_path, str)
            and exe_path.strip()
        ):
            game = database.get_game(coerced_game_id)
            if game is not None:
                clean_install_root = (
                    detect_part_root(game, exe_path.strip(), clean_version, None)
                    if clean_kind == LAUNCH_TARGET_PART_KIND
                    else _detect_launch_target_root(
                        game, exe_path.strip(), clean_version
                    )[0]
                )

        try:
            target = add_game_launch_target(
                coerced_game_id,
                effective_label,
                exe_path,
                sort_order,
                version=clean_version,
                install_root=clean_install_root,
                version_kind=clean_kind,
            )
        except ValueError as exc:
            return {"success": False, "error": str(exc), "error_code": "invalid_target"}
        except sqlite3.IntegrityError:
            return {
                "success": False,
                "error": msg("game.message.parent_game_not_found"),
                "error_code": "game_not_found",
            }
        except (sqlite3.Error, TypeError, OverflowError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("game.message.could_not_create_launch_target"),
                "error_code": "invalid_target",
            }

        self._schedule_steam_sync()
        return {"success": True, "target": target}

    def update_launch_target(
        self, target_id: object = None, fields: object = None
    ) -> dict[str, object]:
        import sqlite3

        from core.database import (
            LAUNCH_TARGET_PART_KIND,
            get_game_launch_target,
            update_game_launch_target,
            validate_launch_target_version_kind,
            validate_target_launch_mode,
        )

        coerced_id = self._coerce_db_id(target_id)
        if coerced_id is None:
            return {
                "success": False,
                "error": msg("game.message.launch_target_not_found"),
                "error_code": "target_not_found",
            }
        if fields is not None and not isinstance(fields, Mapping):
            return {
                "success": False,
                "error": msg("internal.arguments.fields_must_object"),
                "error_code": "invalid_target",
            }

        # A kept version's folder is known; these find theirs from the executable.
        own_folder_kinds = ("installed", LAUNCH_TARGET_PART_KIND)
        existing = get_game_launch_target(coerced_id)
        if existing is None:
            return {
                "success": False,
                "error": msg("game.message.launch_target_not_found"),
                "error_code": "target_not_found",
            }

        raw_fields = dict(cast(Mapping[str, object], fields or {}))
        db_fields: dict[str, object] = {}
        for key in ("label", "exe_path", "sort_order"):
            if key in raw_fields:
                db_fields[key] = raw_fields[key]
        if "launch_mode" in raw_fields:
            try:
                db_fields["launch_mode"] = validate_target_launch_mode(
                    raw_fields["launch_mode"]
                )
            except ValueError as exc:
                return {
                    "success": False,
                    "error": str(exc),
                    "error_code": "invalid_launch_mode",
                }

        not_a_version = False
        if "not_a_version" in raw_fields:
            raw_not_version = raw_fields["not_a_version"]
            if not isinstance(raw_not_version, bool):
                return {
                    "success": False,
                    "error": msg("internal.launch.not_version_must_boolean"),
                    "error_code": "invalid_target",
                }
            not_a_version = raw_not_version

        try:
            has_version = "version" in raw_fields
            has_kind = "version_kind" in raw_fields
            has_root = "install_root" in raw_fields
            clean_version = (
                _optional_target_text(raw_fields["version"], "version")
                if has_version
                else existing["version"]
            )
            clean_kind = (
                validate_launch_target_version_kind(raw_fields["version_kind"])
                if has_kind
                else existing["version_kind"]
            )
            clean_root = (
                _optional_target_text(
                    raw_fields["install_root"],
                    "install folder",  # i18n-ignore: for wrong arguments
                )
                if has_root
                else existing["install_root"]
            )
        except ValueError as exc:
            return {"success": False, "error": str(exc), "error_code": "invalid_target"}

        next_exe = (
            raw_fields["exe_path"].strip()
            if "exe_path" in raw_fields
            and isinstance(raw_fields["exe_path"], str)
            and raw_fields["exe_path"].strip()
            else existing["exe_path"]
        )
        exe_changed = "exe_path" in raw_fields and next_exe != existing["exe_path"]

        if not_a_version:
            db_fields["version"] = ""
            db_fields["version_kind"] = ""
            db_fields["install_root"] = ""
        elif has_kind:
            if not clean_kind:
                if has_version and clean_version:
                    return {
                        "success": False,
                        "error": msg(
                            "game.message.version_kind_cannot_empty_when_setting"
                        ),
                        "error_code": "invalid_target",
                    }
                db_fields["version"] = ""
                db_fields["version_kind"] = ""
                db_fields["install_root"] = ""
            else:
                db_fields["version_kind"] = clean_kind
                db_fields["version"] = clean_version
                if has_root:
                    db_fields["install_root"] = clean_root
                elif clean_kind in own_folder_kinds and (
                    not existing["version_kind"]
                    or not existing["install_root"]
                    or has_version
                    or exe_changed
                ):
                    game = database.get_game(existing["game_id"])
                    if game is not None:
                        detected, _source = _detect_launch_target_root(
                            game, next_exe, clean_version
                        )
                        db_fields["install_root"] = detected
        elif has_version:
            cur_kind = existing["version_kind"]
            if not cur_kind:
                if clean_version:
                    db_fields["version"] = clean_version
                    db_fields["version_kind"] = "installed"
                    if has_root:
                        db_fields["install_root"] = clean_root
                    else:
                        game = database.get_game(existing["game_id"])
                        if game is not None:
                            detected, _source = _detect_launch_target_root(
                                game, next_exe, clean_version
                            )
                            db_fields["install_root"] = detected
                else:
                    db_fields["version"] = ""
                    db_fields["version_kind"] = ""
                    db_fields["install_root"] = ""
            else:
                db_fields["version"] = clean_version
                if has_root:
                    db_fields["install_root"] = clean_root
                elif (
                    cur_kind in own_folder_kinds
                    or not existing["install_root"]
                    or exe_changed
                ):
                    game = database.get_game(existing["game_id"])
                    if game is not None:
                        detected, _source = _detect_launch_target_root(
                            game, next_exe, clean_version
                        )
                        db_fields["install_root"] = detected
        elif has_root:
            db_fields["install_root"] = clean_root if existing["version_kind"] else ""
        elif exe_changed and existing["version_kind"] in own_folder_kinds:
            game = database.get_game(existing["game_id"])
            if game is not None:
                detected, _source = _detect_launch_target_root(
                    game, next_exe, existing["version"]
                )
                db_fields["install_root"] = detected

        if (
            db_fields.get("version_kind", existing["version_kind"])
            == LAUNCH_TARGET_PART_KIND
            and db_fields.get("install_root")
            and not has_root
        ):
            game = database.get_game(existing["game_id"])
            if game is not None:
                db_fields["install_root"] = detect_part_root(
                    game, next_exe, clean_version, coerced_id
                )

        try:
            target = update_game_launch_target(coerced_id, db_fields)
        except ValueError as exc:
            return {"success": False, "error": str(exc), "error_code": "invalid_target"}
        except (sqlite3.Error, TypeError, OverflowError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("game.message.could_not_update_launch_target"),
                "error_code": "invalid_target",
            }

        if target is None:
            return {
                "success": False,
                "error": msg("game.message.launch_target_not_found"),
                "error_code": "target_not_found",
            }

        self._schedule_steam_sync()
        return {"success": True, "target": target}

    def delete_launch_target(self, target_id: object = None) -> dict[str, object]:
        import sqlite3

        from core.database import delete_game_launch_target

        coerced_id = self._coerce_db_id(target_id)
        if coerced_id is None:
            return {
                "success": False,
                "error": msg("game.message.launch_target_not_found"),
                "error_code": "target_not_found",
            }

        delete_target_fn = cast(Callable[[int], bool], delete_game_launch_target)

        try:
            deleted = delete_target_fn(coerced_id)
        except (sqlite3.Error, TypeError, OverflowError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("game.message.could_not_delete_launch_target"),
                "error_code": "target_not_found",
            }
        if not deleted:
            return {
                "success": False,
                "error": msg("game.message.launch_target_not_found"),
                "error_code": "target_not_found",
            }

        self._schedule_steam_sync()
        return {"success": True}

    def reorder_launch_targets(
        self, game_id: object = None, target_ids: object = None
    ) -> dict[str, object]:
        import sqlite3

        from core.database import reorder_game_launch_targets

        coerced_game_id = self._coerce_db_id(game_id)
        if coerced_game_id is None:
            return {
                "success": False,
                "error": msg("game.message.parent_game_not_found"),
                "error_code": "game_not_found",
            }

        reorder_targets_fn = cast(
            Callable[[int, Sequence[int]], list[dict[str, object]]],
            reorder_game_launch_targets,
        )

        if isinstance(target_ids, str) or not isinstance(target_ids, Sequence):
            return {
                "success": False,
                "error": msg("internal.launch.launch_target_order_must_list"),
                "error_code": "invalid_target_order",
            }

        try:
            normalized_ids = [int(str(target_id)) for target_id in target_ids]
            targets = reorder_targets_fn(coerced_game_id, normalized_ids)
        except (TypeError, ValueError) as exc:
            return {
                "success": False,
                "error": str(exc),
                "error_code": "invalid_target_order",
            }
        except (sqlite3.Error, OverflowError) as exc:
            return {
                "success": False,
                "error": str(exc)
                or msg("game.message.could_not_reorder_launch_targets"),
                "error_code": "invalid_target_order",
            }

        self._schedule_steam_sync()
        return {"success": True, "targets": targets}

    def make_version_default(
        self,
        game_id: object = None,
        target_id: object = None,
        previous_kind: object = None,
        previous_default_label: object = None,
    ) -> dict[str, object]:
        """Swap the default target with a version target or a part.

        In a game with parts the old default becomes a part and the installed
        version stays. Undo sends back `previous_kind` and
        `previous_default_label` from the reply, so both targets get back the
        kind and name they had.
        """
        import sqlite3

        from core.archive_install import (
            absolute_game_path,
            real_path,
            relocate_launch_targets,
        )
        from core.database import (
            LAUNCH_TARGET_PART_KIND,
            build_update_trial,
            default_target_version,
            format_version_target_label,
            get_game,
            get_game_launch_target,
            has_parts,
            is_version_launch_target,
            list_game_launch_targets,
            swap_default_with_launch_target,
            validate_launch_target_version_kind,
        )
        from core.game_parts import installed_part_name

        try:
            undo_kind = (
                validate_launch_target_version_kind(previous_kind)
                if previous_kind is not None
                else ""
            )
            undo_label = (
                _optional_target_text(previous_default_label, "name")
                if previous_default_label is not None
                else None
            )
        except ValueError as exc:
            return {"success": False, "error": str(exc), "error_code": "invalid_target"}

        coerced_game_id = self._coerce_db_id(game_id)
        if coerced_game_id is None:
            return {
                "success": False,
                "error": msg("game.message.parent_game_not_found"),
                "error_code": "game_not_found",
            }
        coerced_target_id = self._coerce_db_id(target_id)
        if coerced_target_id is None:
            return {
                "success": False,
                "error": msg("game.message.launch_target_not_found"),
                "error_code": "target_not_found",
            }

        with self._status_lock:
            if coerced_game_id in self.launcher.get_running_games():
                return {
                    "success": False,
                    "error": msg(
                        "game.message.close_game_before_changing_default_version"
                    ),
                    "error_code": "game_running",
                }
            busy = self._game_busy_reason(coerced_game_id)
            if busy:
                return {
                    "success": False,
                    "error": busy,
                    "error_code": _busy_code(busy),
                }

            game = get_game(coerced_game_id)
            if game is None:
                return {
                    "success": False,
                    "error": msg("game.message.parent_game_not_found"),
                    "error_code": "game_not_found",
                }
            target = get_game_launch_target(coerced_target_id)
            if target is None or target["game_id"] != coerced_game_id:
                return {
                    "success": False,
                    "error": msg("game.message.launch_target_not_found"),
                    "error_code": "target_not_found",
                }
            if not is_version_launch_target(target):
                return {
                    "success": False,
                    "error": msg("game.message.only_version_targets_can_made_default"),
                    "error_code": "not_a_version_target",
                }

            old_exe = str(game.get("exe_path") or "").strip()
            if not old_exe:
                return {
                    "success": False,
                    "error": msg("game.message.game_has_no_default_executable"),
                    "error_code": "not_installed",
                }
            all_targets = list_game_launch_targets(coerced_game_id)
            with_parts = has_parts(all_targets)
            old_version = default_target_version(game)
            old_default_label = str(game.get("default_target_label") or "").strip()

            target_exe = str(target["exe_path"] or "").strip()
            target_version = str(target["version"] or "").strip()
            target_label = str(target["label"] or "").strip()
            target_kind = str(target["version_kind"] or "")

            if undo_label is not None:
                new_default_label = undo_label
            elif not with_parts and _is_auto_version_label(
                target_label, target_version
            ):
                new_default_label = ""
            else:
                # In a game with parts the default always has a name.
                new_default_label = target_label
            new_target_label = (
                old_default_label
                or (installed_part_name(game, old_version) if with_parts else "")
                or format_version_target_label(old_version)
            )
            new_target_kind = undo_kind or (
                LAUNCH_TARGET_PART_KIND if with_parts else target_kind
            )
            old_default_root, _source = _detect_launch_target_root(
                game, old_exe, old_version
            )
            new_default_root = (
                str(target["install_root"] or "").strip()
                or (_detect_launch_target_root(game, target_exe, target_version)[0])
            )

            ordinary: list[dict[str, object]] = [
                {"id": t["id"], "label": t["label"], "exe_path": t["exe_path"]}
                for t in all_targets
                if t["id"] != coerced_target_id and not is_version_launch_target(t)
            ]
            old_exe_dir = os.path.dirname(absolute_game_path(old_exe))
            new_exe_dir = os.path.dirname(absolute_game_path(target_exe))
            relocated_map: dict[int, str] = {}
            if ordinary and old_exe_dir and new_exe_dir:
                updated_ord, _unmoved = relocate_launch_targets(
                    old_exe_dir, new_exe_dir, ordinary
                )
                for before, after in zip(ordinary, updated_ord, strict=True):
                    if before["exe_path"] != after["exe_path"]:
                        relocated_map[int(str(before["id"]))] = str(after["exe_path"])
            if (
                ordinary
                and old_default_root
                and new_default_root
                and real_path(old_default_root) != real_path(old_exe_dir)
                and real_path(new_default_root) != real_path(new_exe_dir)
            ):
                remaining_ord = [
                    item
                    for item in ordinary
                    if int(str(item["id"])) not in relocated_map
                ]
                if remaining_ord:
                    updated_root, _unmoved2 = relocate_launch_targets(
                        old_default_root, new_default_root, remaining_ord
                    )
                    for before, after in zip(remaining_ord, updated_root, strict=True):
                        if before["exe_path"] != after["exe_path"]:
                            relocated_map[int(str(before["id"]))] = str(
                                after["exe_path"]
                            )

            try:
                updated_game, updated_target = swap_default_with_launch_target(
                    coerced_game_id,
                    coerced_target_id,
                    new_default_exe=target_exe,
                    new_default_version=target_version,
                    new_default_label=new_default_label,
                    new_target_label=new_target_label,
                    new_target_exe=old_exe,
                    new_target_version=old_version,
                    new_target_install_root=old_default_root,
                    new_target_version_kind=new_target_kind,
                    relocated_targets=list(relocated_map.items()),
                    keep_installed_version=with_parts,
                )
            except (ValueError, sqlite3.Error, TypeError, OverflowError) as exc:
                return {
                    "success": False,
                    "error": str(exc)
                    or msg("game.message.could_not_switch_default_version"),
                    "error_code": "invalid_target",
                }
            if updated_game is None or updated_target is None:
                return {
                    "success": False,
                    "error": msg("game.message.launch_target_not_found"),
                    "error_code": "target_not_found",
                }
            updated_targets = list_game_launch_targets(coerced_game_id)
            updated_game["default_target_version"] = default_target_version(
                updated_game
            )
            updated_game["update_trial"] = build_update_trial(
                updated_game["default_target_version"],
                updated_game.get("exe_path"),
                updated_targets,
            )

        self._schedule_steam_sync()
        self._post_ui_event("wlib-refresh-library", {"game_id": coerced_game_id})
        return {
            "success": True,
            "game": updated_game,
            "target": updated_target,
            "targets": updated_targets,
            "relocated_targets": len(relocated_map),
            "previous_kind": target_kind,
            "previous_default_label": old_default_label,
        }

    def close_update_trial(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        """Close the open update-trial question ("Keep both") without changing files."""
        from core.database import close_update_trial, get_game

        coerced_game_id = self._coerce_db_id(game_id)
        if coerced_game_id is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
                "error_code": "invalid_game_id",
            }
        coerced_target_id = self._coerce_db_id(target_id)
        if coerced_target_id is None:
            return {
                "success": False,
                "error": msg("internal.launch.invalid_launch_target_id"),
                "error_code": "invalid_target_id",
            }
        if get_game(coerced_game_id) is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        target = close_update_trial(coerced_game_id, coerced_target_id)
        if target is None:
            return {
                "success": False,
                "error": msg("game.message.launch_target_not_found"),
                "error_code": "target_not_found",
            }
        self._post_ui_event("wlib-refresh-library", {"game_id": coerced_game_id})
        return {"success": True, "target": target}

    def get_performance_tools(self, refresh: bool = False) -> dict[str, bool]:
        if self._performance_tools is None or refresh:
            self._performance_tools: dict[str, bool] | None = {
                name: bool(not is_windows() and host_which(binary))
                for name, binary in (
                    ("gamemode", "gamemoderun"),
                    ("mangohud", "mangohud"),
                    ("gamescope", "gamescope"),
                )
            }
        return dict(self._performance_tools)

    def get_gamescope_status(self, refresh: bool = False) -> dict[str, object]:
        """Whether gamescope is on the host, and the install command when it is not."""
        installed = self.get_performance_tools(refresh).get("gamescope", False)
        if installed or is_windows():
            return {
                "installed": installed,
                "command": "",
                "package_manager": "",
                "nixos": False,
            }
        from core import gamescope
        from core.host_platform import host_system_layout

        nixos, _links = host_system_layout()
        hint = gamescope.install_hint(host_which, nixos)
        return {"installed": False, **hint}

    def get_performance_tool_hints(self) -> dict[str, object]:
        """The install commands for the missing GameMode and MangoHud, by tool."""
        if is_windows():
            return {}
        from core import gamescope
        from core.host_platform import host_system_layout

        tools = self.get_performance_tools()
        missing = [name for name in ("gamemode", "mangohud") if not tools.get(name)]
        if not missing:
            return {}
        nixos, _links = host_system_layout()
        # In Flatpak each lookup starts a host process: find each manager once.
        found: dict[str, str | None] = {}

        def which(manager: str) -> str | None:
            if manager not in found:
                found[manager] = host_which(manager)
            return found[manager]

        return {name: gamescope.install_hint(which, nixos, name) for name in missing}

    def launch_game(
        self,
        game_id: int | None = None,
        exe_path: str = "",
        command_line_args: str = "",
        run_japanese_locale: bool = False,
        run_wayland: bool = False,
        auto_inject_ce: bool = False,
        custom_prefix: str = "",
        proton_version: str = "",
        launch_mode: str = "auto",
        display_server: object = None,
        skip_switch_backup: object = False,
    ) -> Mapping[str, object]:
        """
        Uses the Launcher class to execute the game via Proton/Wine.
        """
        from core.game_launch import launch_tracked

        if game_id is not None and is_linux():
            from core.steam_runner import runner_pid

            if runner_pid(game_id) is not None:
                return {
                    "success": False,
                    "code": "already_running",
                    "error": msg("game.message.game_already_running"),
                }
        if game_id is not None:
            with self._status_lock:
                busy = self._game_busy_reason(game_id)
            if busy:
                return {"success": False, "code": _busy_code(busy), "error": busy}

        def on_tick(detail: dict[str, object]) -> None:
            # Never waits for the page (design D5): the monitor's exit check
            # runs right after this.
            if not self.launcher.shutting_down:
                self._post_ui_event("wlib-playtime-tick", detail)

        def on_warning(message: str) -> None:
            if not self.launcher.shutting_down:
                self._post_ui_event(
                    "wlib-launch-command-warning",
                    {"gameId": game_id, "error": message},
                )

        def on_stage(stage: str) -> None:
            if not self.launcher.shutting_down:
                self._post_ui_event(
                    "wlib-launch-stage",
                    {"gameId": game_id, "stage": stage},
                )

        def on_save_backup(error: str) -> None:
            if not self.launcher.shutting_down:
                self._post_ui_event(
                    "wlib-save-backup",
                    {"gameId": game_id, "success": not error, "error": error},
                )

        from core.storage_usage import notify_storage_game_starting

        notify_storage_game_starting(self)
        if game_id is not None:
            with self._saves_busy_lock:
                waits = game_id in self._auto_backups
            if waits:
                on_stage("backing_up_saves")
                _ = self._wait_for_auto_backup(game_id)
                on_stage("")
        with self._tracked_launch(game_id) as done:
            result = launch_tracked(
                self.launcher,
                game_id,
                {
                    "check_web_media": True,
                    "exe_path": exe_path,
                    "command_line_args": command_line_args,
                    "run_japanese_locale": run_japanese_locale,
                    "run_wayland": run_wayland,
                    **(
                        {"display_server": display_server}
                        if display_server is not None
                        else {}
                    ),
                    "auto_inject_ce": auto_inject_ce,
                    "custom_prefix": custom_prefix,
                    "proton_version": proton_version,
                    "launch_mode": launch_mode,
                    "skip_switch_backup": skip_switch_backup is True,
                },
                on_tick,
                on_warning=on_warning,
                after_commands_done=done,
                save_operation=self._launch_save_operation,
                exit_save_operation=self._exit_save_operation,
                backups_root=self._save_backups_root,
                on_stage=on_stage,
                on_save_backup=on_save_backup,
            )
            if not result.get("success") or not result.get("tracks_playtime", True):
                done.set()
        # A conversion that started after the check above is caught by the
        # launcher's reservation.
        if result.get("code") == "game_busy":
            return {**result, "code": _busy_code(str(result.get("error") or ""))}
        return result

    @python_only
    def launch_saved_game(self, game_id: int) -> Mapping[str, object]:
        """Launch a game with its saved settings, for the tray. Like a Steam
        shortcut, it never answers a question such as "Launch anyway"."""
        from core.database import get_game
        from core.game_launch import request_from_game

        game = get_game(game_id)
        if game is None:
            return {"success": False, "error": msg("common.message.game_not_found")}
        title = str(game.get("title") or msg("common.message.game"))
        try:
            request = request_from_game(game)
        except ValueError as exc:
            return {
                "success": False,
                "error": msg("common.named_reason", name=title, reason=exc),
            }
        result = self.launch_game(
            game_id,
            exe_path=str(request["exe_path"]),
            command_line_args=str(request["command_line_args"]),
            run_japanese_locale=request["run_japanese_locale"] is True,
            run_wayland=request["run_wayland"] is True,
            display_server=request["display_server"],
            auto_inject_ce=request["auto_inject_ce"] is True,
            custom_prefix=str(request["custom_prefix"]),
            proton_version=str(request["proton_version"]),
            launch_mode=str(request["launch_mode"]),
        )
        if result.get("success") is True:
            return result
        return {
            **result,
            "error": msg(
                "common.named_reason",
                name=title,
                reason=result.get("error") or msg("game.message.launch_failed"),
            ),
        }

    def allow_launch_commands(self, game_id: object = None) -> dict[str, object]:
        """End the review of imported launch commands: a game's (`game_id`),
        or the commands for every game (`None`). They run from the next launch."""
        from core.database import get_game, update_game, update_setting

        if game_id is None:
            update_setting("launch_commands_review", "0")
            return {"success": True}
        coerced = self._coerce_db_id(game_id)
        if coerced is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        if get_game(coerced) is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        _ = update_game(
            coerced, {"launch_commands_review": 0}, allow_launch_commands=True
        )
        return {"success": True, "changed_game_ids": [coerced]}

    def clear_launch_commands(self, game_id: object = None) -> dict[str, object]:
        """Remove imported launch commands that wait for review: a game's
        (`game_id`), or the commands for every game (`None`)."""
        from core.database import get_game, update_game, update_setting

        if game_id is None:
            for key in ("pre_launch_command", "post_exit_command"):
                update_setting(key, "")
            update_setting("launch_commands_review", "0")
            return {"success": True}
        coerced = self._coerce_db_id(game_id)
        if coerced is None or get_game(coerced) is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        _ = update_game(
            coerced,
            {
                "pre_launch_command": "",
                "post_exit_command": "",
                "launch_commands_review": 0,
            },
            allow_launch_commands=True,
        )
        return {"success": True, "changed_game_ids": [coerced]}

    def _start_steam_sync(self, icon: str) -> None:
        if not is_linux():
            return
        from pathlib import Path
        from core.steam_sync import SteamSync

        self.steam_sync: SteamSync | None = hide_from_js(
            SteamSync(Path(icon), on_conversions=self._notify_steam_covers)
        )
        self.steam_sync.schedule()

    def _notify_steam_covers(self) -> None:
        if not self.launcher.shutting_down:
            self._post_ui_event("wlib-steam-covers")

    def get_steam_cover_conversions(self) -> dict[str, object]:
        """Covers Qt cannot decode, for the window to convert to PNG."""
        if not is_linux():
            return {
                "success": False,
                "code": "unsupported",
                "error": msg("game.message.steam_integration_linux"),
            }
        if self.steam_sync is None:
            return {"success": True, "covers": []}
        import base64

        from core.game_covers import COVER_TYPES, MAX_COVER_SIZE

        covers: list[dict[str, str]] = []
        for token, source in self.steam_sync.conversions().items():
            try:
                data = source.read_bytes()
                kind = COVER_TYPES[source.suffix[1:]]
                if len(data) > MAX_COVER_SIZE:
                    raise ValueError(msg("game.message.cover_too_large"))
            except (OSError, KeyError, ValueError):
                _ = self.steam_sync.finish_conversion(token, None)
                continue
            covers.append(
                {
                    "token": token,
                    "type": kind,
                    "data": base64.b64encode(data).decode("ascii"),
                }
            )
        return {"success": True, "covers": covers}

    def save_steam_cover_png(
        self, token: object = None, data: object = None
    ) -> dict[str, object]:
        """Store a converted cover; empty data marks the conversion as failed."""
        if not is_linux():
            return {
                "success": False,
                "code": "unsupported",
                "error": msg("game.message.steam_integration_linux"),
            }
        if (
            self.steam_sync is None
            or not isinstance(token, str)
            or not isinstance(data, str)
        ):
            return {"success": False, "error": msg("internal.launch.invalid_cover")}
        import base64
        import binascii

        png: bytes | None = None
        if data:
            try:
                png = base64.b64decode(data, validate=True)
            except (binascii.Error, ValueError):
                png = None
            if (
                png is None
                or not png.startswith(b"\x89PNG\r\n\x1a\n")
                or len(png) > 32 * 1024 * 1024
            ):
                _ = self.steam_sync.finish_conversion(token, None)
                return {"success": False, "error": msg("internal.launch.invalid_png")}
        try:
            if not self.steam_sync.finish_conversion(token, png):
                return {
                    "success": False,
                    "error": msg("internal.launch.cover_not_waiting_for_conversion"),
                }
        except OSError as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True}

    def get_steam_status(self) -> dict[str, object]:
        if not is_linux():
            return {
                "success": False,
                "code": "unsupported",
                "error": msg("game.message.steam_integration_linux"),
            }
        from core.steam_sync import environment

        result = environment()
        result["success"] = True
        # Games that have a wLib shortcut in Steam now: turning the mode off removes
        # them, and "Only marked games" removes the ones that are not marked.
        result["shortcuts"], result["shortcuts_unmarked"] = (
            database.count_steam_shortcuts(str(result.get("account_id") or ""))
        )
        result["sync"] = (
            self.steam_sync.status() if self.steam_sync else {"running": False}
        )
        return result

    def add_wlib_to_steam(self) -> dict[str, object]:
        if not is_linux():
            return {
                "success": False,
                "code": "unsupported",
                "error": msg("game.message.steam_integration_linux"),
            }
        if self.steam_sync is None:
            return {
                "success": False,
                "error": msg("game.message.steam_integration_not_ready"),
            }
        self.steam_sync.queue_add_wlib()
        return {"success": True, "queued": True}

    def set_steam_games_mode(self, mode: object = None) -> dict[str, object]:
        if not is_linux():
            return {
                "success": False,
                "code": "unsupported",
                "error": msg("game.message.steam_integration_linux"),
            }
        if mode not in ("off", "all-installed", "marked"):
            return {
                "success": False,
                "error": msg("internal.launch.invalid_steam_games_mode"),
            }
        database.update_setting("steam_games_mode", str(mode))
        self._schedule_steam_sync()
        return {"success": True}

    def set_steam_account(self, account: object = None) -> dict[str, object]:
        if not is_linux():
            return {
                "success": False,
                "code": "unsupported",
                "error": msg("game.message.steam_integration_linux"),
            }
        from core.steam_sync import environment

        if not isinstance(account, str) or account not in cast(
            list[str], environment()["accounts"]
        ):
            return {
                "success": False,
                "error": msg("common.message.steam_account_not_found"),
            }
        database.update_setting("steam_account_id", account)
        self._schedule_steam_sync()
        return {"success": True}

    def sync_steam_shortcuts(self) -> dict[str, object]:
        if not is_linux():
            return {
                "success": False,
                "code": "unsupported",
                "error": msg("game.message.steam_integration_linux"),
            }
        if self.steam_sync is None:
            return {
                "success": False,
                "error": msg("game.message.steam_integration_not_ready"),
            }
        self.steam_sync.schedule(0, retry_removed=True)
        return {"success": True}

    def set_game_steam_shortcut(
        self, game_id: object = None, enabled: object = None
    ) -> dict[str, object]:
        if not is_linux():
            return {
                "success": False,
                "code": "unsupported",
                "error": msg("game.message.steam_integration_linux"),
            }
        from core.steam_sync import environment

        game_id = self._coerce_db_id(game_id)
        if (
            game_id is None
            or database.get_game(game_id) is None
            or not isinstance(enabled, bool)
        ):
            return {
                "success": False,
                "error": msg("internal.launch.invalid_game_or_mark"),
            }
        _ = database.update_game(game_id, {"steam_shortcut": enabled})
        account = str(environment()["account_id"])
        if enabled and account:
            links = database.list_steam_shortcuts(account)
            if any(
                link["game_id"] == game_id and link["state"] == "user_removed"
                for link in links
            ):
                database.delete_steam_shortcut(account, game_id)
        self._schedule_steam_sync()
        return {"success": True}

    def get_game_steam_state(self, game_id: object = None) -> dict[str, object]:
        if not is_linux():
            return {
                "success": False,
                "code": "unsupported",
                "error": msg("game.message.steam_integration_linux"),
            }
        from core.steam_sync import environment

        game_id = self._coerce_db_id(game_id)
        if game_id is None or (game := database.get_game(game_id)) is None:
            return {"success": False, "error": msg("common.message.game_not_found")}
        env = environment()
        from core.steam_shortcuts import desired_games
        from pathlib import Path

        eligible = game_id in desired_games(
            [game], "all-installed", Path("/wlib-steam")
        )
        exe = os.path.expanduser(str(game.get("exe_path") or "").strip())
        reason = ""
        if not eligible:
            reason = (
                "wishlisted"
                if not exe
                else "missing_file"
                if not os.path.isfile(exe)
                else "browser_game"
            )
        links = database.list_steam_shortcuts(str(env["account_id"]))
        state = next(
            (str(link["state"]) for link in links if link["game_id"] == game_id),
            "not_in_steam",
        )
        return {
            "success": True,
            "state": state,
            "marked": bool(game.get("steam_shortcut")),
            "mode": env["mode"],
            "eligible": eligible,
            "reason": reason,
        }

    def get_startup_launch_error(self) -> dict[str, str]:
        # From core/steam_runner.py: English, and the record of the message.
        error = os.environ.pop("WLIB_LAUNCH_ERROR", "")
        record = os.environ.pop("WLIB_LAUNCH_ERROR_MESSAGE", "")
        if "--show-launch-error" not in sys.argv:
            return {"error": ""}
        return {"error": read_message(error, record)}

    def get_game_play_sessions(self, game_id: object) -> dict[str, object]:
        from core.database import get_play_sessions, get_version_events

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        try:
            return {
                "success": True,
                "sessions": get_play_sessions(coerced_id),
                "events": get_version_events(coerced_id),
            }
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def set_window_focused(
        self, focused: bool, ui_busy: object = None
    ) -> dict[str, bool]:
        """`ui_busy` (optional, a bool): the UI runs user work (library batches,
        imports, bulk actions), so a hidden page is not frozen (design D6)."""
        self._window_focused: bool = bool(focused)
        self.controller_watcher.on_focus(self._window_focused)
        if isinstance(ui_busy, bool):
            ui_events.set_ui_busy(ui_busy)
        return {"success": True}

    def get_controller_presence(self) -> dict[str, bool | None]:
        return {"success": True, "present": self.controller_watcher.present}

    def stop_game(self, game_id: int) -> dict[str, object]:
        if game_id in self.launcher.get_running_games():
            return self.launcher.stop(game_id)
        if is_linux():
            from core.steam_runner import stop_runner

            return stop_runner(game_id)
        return self.launcher.stop(game_id)

    @python_only
    def reserve_runner_launch(
        self,
        game_id: int,
        prefix: str,
        *,
        sandboxed: bool,
        umu: bool,
        blocked: bool,
        title: str,
        launch_id: str = "",
    ) -> str | None:
        """Check a Steam-shortcut launch against this app's busy games, prefix
        tools and running games, and hold its prefix until it ends.

        Returns why the launch must be refused, or None."""
        from core.launcher import RunningGame

        with self._status_lock:
            reason = self._prefix_tool_conflict(prefix, game_id)
            if reason:
                return reason
            entry = RunningGame(
                None,
                None,
                prefix=prefix,
                sandboxed=sandboxed,
                umu=umu,
                network_blocked=blocked,
                title=title or msg("common.message.game_number", number=game_id),
                launch_token=launch_id,
            )
            conflict = self.launcher.reserve_external(game_id, entry)
            if conflict is None:
                from core.storage_usage import notify_storage_game_starting

                notify_storage_game_starting(self)
            return conflict

    @python_only
    def release_runner_launch(self, game_id: int, launch_id: str = "") -> None:
        self.launcher.release_external(game_id, launch_id)

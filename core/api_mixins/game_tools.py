# SPDX-License-Identifier: GPL-3.0-or-later
"""Ren'Py, RPG Maker, BepInEx and URM tools."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping, Callable, Generator, Sequence
from contextlib import contextmanager, nullcontext
from typing import TYPE_CHECKING, cast

from core.game_tools import CancelFn, ProgressFn
from core.api_mixins.base import ApiBase
from core.i18n import file_type
from core.messages import Message, msg, msg_count, msg_join, msg_list

if TYPE_CHECKING:
    from core import unity_decensor
    from core.unity_decensor_scan import ScanResult
    from core.unity_tools import UnityGame


# The steps whose progress is counted in bytes.
_DOWNLOAD_STEPS = frozenset(
    {
        "tools.message.downloading",
        "tools.message.downloading_bepinex",
        "tools.message.downloading_unity_base_libraries",
    }
)


def _extracted_parts(result: Mapping[str, object]) -> list[str]:
    """What an extraction did, as the parts of a message."""
    from core.game_tools import format_bytes

    size = format_bytes(int(str(result["bytes"])))
    parts = [
        msg_count("tools.message.extracted_files", int(str(result["files"])), size=size)
    ]
    if result["skipped"]:
        parts.append(msg("tools.message.skipped_files", number=result["skipped"]))
    if result["failed"]:
        parts.append(msg("tools.message.failed_files", number=result["failed"]))
    unsupported = cast(list[str], result["unsupported"])
    if unsupported:
        names = msg_list(unsupported)
        parts.append(msg("tools.message.unsupported_files", names=names))
    if result["cancelled"]:
        parts.append(msg("tools.message.cancelled"))
    return parts


class GameToolsMixin(ApiBase):
    def _get_urm_game_dir(self, game_id: int, target_id: object = None) -> str:
        game = self._tool_game(game_id, target_id)
        if not game or not game[1]:
            raise ValueError(msg("common.message.no_such_game"))
        return game[1]

    def get_urm_status(
        self, game_id: object, target_id: object = None
    ) -> dict[str, object]:
        import sqlite3

        from core.database import get_setting

        try:
            gid = self._coerce_db_id(game_id)
            if gid is None:
                return {
                    "success": False,
                    "error": msg("common.message.no_such_game"),
                }
            folder = self._get_urm_game_dir(gid, target_id=target_id)
            raw_source = str(get_setting("urm_rpa_path") or "").strip()
            source = os.path.expanduser(raw_source) if raw_source else ""
            renpy = all(
                os.path.isdir(os.path.join(folder, part)) for part in ("renpy", "game")
            )
            return {
                "success": True,
                "renpy": renpy,
                "installed": renpy
                and os.path.isfile(os.path.join(folder, "game", "0x52_URM.rpa")),
                "source_configured": source.lower().endswith(".rpa")
                and os.path.isfile(source),
            }
        except (ValueError, OSError, sqlite3.Error) as exc:
            return {"success": False, "error": str(exc)}

    def set_urm_installed(
        self, game_id: object, installed: object, target_id: object = None
    ) -> dict[str, object]:
        import shutil
        import sqlite3
        import tempfile

        from core.added_files import tool_writes
        from core.database import get_setting
        from core.game_tools import GameToolError

        if not isinstance(installed, bool):
            return {
                "success": False,
                "error": msg("internal.game_tools.installed_must_boolean"),
            }
        game_id = self._coerce_db_id(game_id)
        if game_id is None:
            return {"success": False, "error": msg("common.message.no_such_game")}
        status = self.get_urm_status(game_id, target_id=target_id)
        if not status.get("success"):
            return status
        if not status.get("renpy"):
            return {
                "success": False,
                "error": msg("tools.message.game_folder_not_renpy_game"),
            }
        if installed and not status.get("source_configured"):
            return {
                "success": False,
                "error": msg("tools.message.configure_existing_urm_rpa_source_file"),
            }
        temporary = ""
        try:
            # The same checks as the other tools: not while the game runs, is
            # updated, moved or uninstalled, or another tool is busy with it.
            folder = self._get_urm_game_dir(game_id, target_id=target_id)
            target = os.path.join(folder, "game", "0x52_URM.rpa")
            with (
                self._tool_run(game_id, "urm"),
                tool_writes(folder, only=(target,)),
            ):
                if installed:
                    with tempfile.NamedTemporaryFile(
                        dir=os.path.dirname(target), delete=False
                    ) as file:
                        temporary = file.name
                    source = os.path.expanduser(
                        str(get_setting("urm_rpa_path") or "").strip()
                    )
                    _ = shutil.copyfile(source, temporary)
                    os.replace(temporary, target)
                elif os.path.lexists(target):
                    os.remove(target)
            return self.get_urm_status(game_id, target_id=target_id)
        except (GameToolError, ValueError, OSError, sqlite3.Error) as exc:
            return {"success": False, "error": str(exc)}
        finally:
            if temporary and os.path.exists(temporary):
                try:
                    os.remove(temporary)
                except OSError as exc:
                    print(f"Could not remove temporary URM file: {exc}")

    @contextmanager
    def _tool_run(self, game_id: int, action: str) -> Generator[None]:
        """Allow one tool action per game, and none while wLib runs the game."""
        from core.game_tools import GameToolError

        # _status_lock serializes this check with the launcher's reservation.
        with self._status_lock, self._tool_lock:
            if game_id in self._tool_status:
                raise GameToolError(msg("tools.message.tool_already_running_for_game"))
            if game_id in self.get_running_games():
                raise GameToolError(msg("tools.message.close_game_before_using_tools"))
            if (
                self._archive_install_status["running"]
                and self._archive_install_game_id == game_id
            ):
                raise GameToolError(msg("game.message.game_updated"))
            files_busy = self._game_files_busy_reason(game_id)
            if files_busy:
                raise GameToolError(files_busy)
            self._tool_status[game_id] = {
                "running": True,
                "action": action,
                "done": 0,
                "total": 0,
                "current": "",
                "downloading": False,
                "cancel": False,
            }
        try:
            yield
        finally:
            with self._tool_lock:
                _ = self._tool_status.pop(game_id, None)

    def _tool_progress(self, game_id: int) -> ProgressFn:
        def report(done: int, total: int, current: str) -> None:
            with self._tool_lock:
                status = self._tool_status.get(game_id)
                if status is not None:
                    status.update(
                        done=done,
                        total=total,
                        current=current,
                        # Then `done` and `total` are bytes, else files.
                        downloading=isinstance(current, Message)
                        and current.name in _DOWNLOAD_STEPS,
                    )

        return report

    def _tool_cancelled(self, game_id: int) -> CancelFn:
        def check() -> bool:
            with self._tool_lock:
                status = self._tool_status.get(game_id)
                return bool(status and status.get("cancel"))

        return check

    def get_game_tool_status(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        if target_id is not None and self._tool_game(game_id, target_id) is None:
            return {"success": False, "error": msg("common.message.version_not_found")}
        coerced_id = self._coerce_db_id(game_id)
        with self._tool_lock:
            status = self._tool_status.get(coerced_id) if coerced_id else None
            if status is None:
                return {
                    "success": True,
                    "running": False,
                    "action": "",
                    "done": 0,
                    "total": 0,
                    "current": "",
                    "downloading": False,
                    "cancel": False,
                }
            return {"success": True, **status}

    def cancel_game_tool(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        if target_id is not None and self._tool_game(game_id, target_id) is None:
            return {"success": False, "error": msg("common.message.version_not_found")}
        coerced_id = self._coerce_db_id(game_id)
        with self._tool_lock:
            status = self._tool_status.get(coerced_id) if coerced_id else None
            if status is None:
                return {
                    "success": False,
                    "error": msg("tools.message.no_tool_running_for_game"),
                }
            status["cancel"] = True
        return {"success": True}

    def get_game_tool_support(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        from core.game_tools import detect_engine

        game = self._tool_game(game_id, target_id=target_id)
        if game is None:
            return {
                "success": False,
                "error": msg("common.message.no_such_game"),
                "engine": "",
            }
        return {"success": True, "engine": detect_engine(game[1], game[2])}

    def _renpy_tools_state(
        self, game_id: int, folder: str, target_id: object = None
    ) -> dict[str, object]:
        from core.renpy_tools import console_state, list_archives

        urm = self.get_urm_status(game_id, target_id=target_id)
        return {
            "console": console_state(folder),
            "archives": [
                {key: value for key, value in archive.items() if key != "path"}
                for archive in list_archives(folder)
            ],
            "urm": urm,
        }

    @staticmethod
    def _rpgm_tools_state(root: str) -> dict[str, object]:
        from core import rpgm_tools

        assets = rpgm_tools.scan_assets(root)
        _key, source = rpgm_tools.resolve_key(root, assets)
        images = sum(1 for asset in assets if asset.image)
        return {
            "encrypted": len(assets),
            "images": images,
            "audio": len(assets) - images,
            "missing": len(rpgm_tools.missing_copies(assets)),
            "key_source": source,
            "use_decrypted": rpgm_tools.read_use_decrypted(root),
            "backup": rpgm_tools.has_backup(root),
        }

    def get_game_tools(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        from core.game_tools import (
            ENGINE_RENPY,
            ENGINE_RGSS,
            ENGINE_RPGM,
            ENGINE_UNITY,
            detect_engine,
            rpgm_data_root,
        )

        game = self._tool_game(game_id, target_id=target_id)
        if game is None:
            return {"success": False, "error": msg("common.message.no_such_game")}
        coerced_id, folder, exe_path = game
        engine = detect_engine(folder, exe_path)
        try:
            if engine == ENGINE_UNITY:
                from dataclasses import asdict
                from core.unity_tools import detect_installed, detect_unity

                unity = detect_unity(folder, exe_path)
                if unity is not None:
                    return {
                        "success": True,
                        "engine": engine,
                        "unity": {
                            "build": asdict(unity),
                            "platform": unity.platform,
                            "installed": detect_installed(folder),
                            "unity_libs": bool(
                                unity.version
                                and os.path.isfile(
                                    os.path.join(
                                        folder,
                                        "BepInEx",
                                        "unity-libs",
                                        unity.version + ".zip",
                                    )
                                )
                            ),
                            "has_backup": os.path.isfile(
                                os.path.join(
                                    folder, "BepInEx.wlib-backup", "manifest.json"
                                )
                            ),
                        },
                    }
            if engine == ENGINE_RENPY:
                return {
                    "success": True,
                    "engine": engine,
                    "renpy": self._renpy_tools_state(
                        coerced_id, folder, target_id=target_id
                    ),
                }
            if engine == ENGINE_RGSS:
                from core import rgss_tools

                return {
                    "success": True,
                    "engine": engine,
                    "rgss": rgss_tools.inspect_state(folder),
                }
            root = rpgm_data_root(folder) if engine == ENGINE_RPGM else None
            if root is not None:
                return {
                    "success": True,
                    "engine": engine,
                    "rpgm": self._rpgm_tools_state(root),
                }
        except OSError as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True, "engine": ""}

    def _run_game_tool(
        self,
        game_id: object,
        engine: str,
        action: str,
        body: Callable[[str, ProgressFn, CancelFn], dict[str, object]],
        target_id: object = None,
        writes: Callable[[str], Sequence[str]] | None = None,
    ) -> dict[str, object]:
        """Shared guard for every tool action: resolve, check engine, run once.

        The files that the action writes are not the user's own files (see
        `tool_writes()` in core/added_files.py), so the folder is scanned
        before and after it. An action that writes at most a few known files
        names them with `writes(folder)`, and then nothing is scanned.
        """
        import sqlite3

        from core.added_files import tool_writes
        from core.game_tools import GameToolError, detect_engine
        from core.archive_install import ArchiveSafetyError
        from zipfile import BadZipFile
        from http.client import HTTPException

        game = self._tool_game(game_id, target_id=target_id)
        if game is None:
            return {"success": False, "error": msg("common.message.no_such_game")}
        coerced_id, folder, exe_path = game
        if detect_engine(folder, exe_path) != engine:
            label = {
                "renpy": "Ren'Py",
                "rpgm": msg("tools.message.rpg_maker_mv_mz"),
                "rgss": msg("tools.message.rpg_maker_xp_vx_vx_ace"),
                "unity": "Unity",
            }.get(engine, engine)
            return {
                "success": False,
                "error": msg("tools.message.game_of_other_engine", name=label),
            }
        try:
            only = writes(folder) if writes is not None else None
            with (
                self._tool_run(coerced_id, action),
                nullcontext() if only == () else tool_writes(folder, only=only),
            ):
                result = body(
                    folder,
                    self._tool_progress(coerced_id),
                    self._tool_cancelled(coerced_id),
                )
        except (
            GameToolError,
            ArchiveSafetyError,
            BadZipFile,
            HTTPException,
            ValueError,
            OSError,
            sqlite3.Error,
        ) as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True, **result}

    def list_bepinex_versions(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        import time
        from core import unity_tools

        game = self._tool_game(game_id, target_id=target_id)
        if game is None:
            return {"success": False, "error": msg("common.message.no_such_game")}
        unity = unity_tools.detect_unity(game[1], game[2])
        if unity is None:
            return {"success": False, "error": msg("tools.message.game_not_unity_game")}
        if unity.platform != "windows" or not unity.arch or not unity.backend:
            return {
                "success": False,
                "error": msg("tools.message.windows_unity_game_with_known_backend"),
            }
        key = (unity.arch, unity.backend)
        cached = self._bepinex_cache.get(key)
        if cached is None or time.monotonic() - cached[0] >= 600:
            builds, warnings = unity_tools.list_versions(*key)
            cached = (time.monotonic(), builds, warnings)
            self._bepinex_cache[key] = cached
        return {
            "success": True,
            "builds": cached[1],
            "warnings": cached[2],
            "recommended": unity_tools.recommended_build(cached[1], unity.backend),
        }

    def _install_bepinex_build(
        self,
        game_id: object,
        folder: str,
        exe_path: str,
        build_id: str | None,
        progress: ProgressFn,
        cancelled: CancelFn,
        target_id: object = None,
    ) -> dict[str, object]:
        """Install a BepInEx build inside a tool run that the caller holds.

        `build_id` None takes the build wLib preselects for this game.
        """
        from core import unity_tools
        from core.game_tools import GameToolError
        from core.host_platform import get_data_dir

        unity = unity_tools.detect_unity(folder, exe_path)
        if unity is None or unity.platform != "windows":
            raise GameToolError(
                msg("tools.message.bepinex_not_supported_for_linux_native")
            )
        if not unity.arch or not unity.backend:
            raise GameToolError(
                msg("tools.message.unity_backend_and_architecture_must_known")
            )
        versions = self.list_bepinex_versions(game_id, target_id=target_id)
        builds_value = versions.get("builds")
        if not isinstance(builds_value, list):
            raise GameToolError(
                str(versions.get("error") or msg("tools.message.no_builds_available"))
            )
        builds = cast(list[dict[str, object]], builds_value)
        if build_id is None:
            build = unity_tools.recommended_build(builds, unity.backend)
        else:
            build = next((b for b in builds if b.get("id") == build_id), None)
        if (
            build is None
            or build.get("backend") != unity.backend
            or (unity.backend == "il2cpp" and build.get("major") != 6)
        ):
            raise GameToolError(
                msg("tools.message.selected_bepinex_build_unavailable_or_incompatible")
            )
        cache = os.path.join(get_data_dir(), "bepinex-cache")
        archive = unity_tools.download_cached(
            str(build["url"]),
            str(build["file_name"]),
            cache,
            str(build["sha256"]),
            progress,
            cancelled,
        )
        if archive is None:
            raise GameToolError(msg("tools.message.bepinex_download_unavailable"))
        libs = None
        warning = ""
        if unity.backend == "il2cpp":
            if unity.version:
                try:
                    libs = unity_tools.download_cached(
                        f"https://unity.bepinex.dev/libraries/{unity.version}.zip",
                        f"unity-libs-{unity.version}.zip",
                        cache,
                        progress=progress,
                        cancelled=cancelled,
                        label=msg("tools.message.downloading_unity_base_libraries"),
                    )
                except (OSError, GameToolError):
                    if cancelled():
                        raise GameToolError(
                            msg("tools.message.download_cancelled")
                        ) from None
                if libs is None:
                    warning = msg("tools.message.unity_base_libraries_unavailable")
            else:
                warning = msg("tools.message.unity_version_unknown")
        result = unity_tools.install_build(
            folder, str(archive), str(libs) if libs else None, progress, cancelled
        )
        result["warning"] = warning
        return result

    def install_bepinex(
        self, game_id: object = None, options: object = None, target_id: object = None
    ) -> dict[str, object]:
        if not isinstance(options, dict):
            return {
                "success": False,
                "error": msg("internal.game_tools.build_id_required"),
            }
        options_map = cast(dict[str, object], options)
        build_id = options_map.get("build_id")
        if not isinstance(build_id, str):
            return {
                "success": False,
                "error": msg("internal.game_tools.build_id_required"),
            }
        game = self._tool_game(game_id, target_id=target_id)
        if game is None:
            return {"success": False, "error": msg("common.message.no_such_game")}

        def body(
            folder: str, progress: ProgressFn, cancelled: CancelFn
        ) -> dict[str, object]:
            return self._install_bepinex_build(
                game_id,
                folder,
                game[2],
                build_id,
                progress,
                cancelled,
                target_id=target_id,
            )

        return self._run_game_tool(
            game_id, "unity", "bepinex_install", body, target_id=target_id
        )

    def uninstall_bepinex(
        self, game_id: object = None, options: object = None, target_id: object = None
    ) -> dict[str, object]:
        from core import unity_tools
        from core.game_tools import GameToolError

        if not isinstance(options, dict):
            return {
                "success": False,
                "error": msg("internal.game_tools.invalid_uninstall_options"),
            }
        options_map = cast(dict[str, object], options)
        if not isinstance(options_map.get("remove_user_data", False), bool):
            return {
                "success": False,
                "error": msg("internal.game_tools.invalid_uninstall_options"),
            }
        game = self._tool_game(game_id, target_id=target_id)
        if game is None:
            return {"success": False, "error": msg("common.message.no_such_game")}

        def body(
            folder: str, _progress: ProgressFn, _cancelled: CancelFn
        ) -> dict[str, object]:
            unity = unity_tools.detect_unity(folder, game[2])
            if unity is None or unity.platform != "windows":
                raise GameToolError(
                    msg("tools.message.bepinex_not_supported_for_linux_native")
                )
            return unity_tools.uninstall(
                folder, bool(options_map.get("remove_user_data", False))
            )

        return self._run_game_tool(
            game_id, "unity", "bepinex_uninstall", body, target_id=target_id
        )

    def restore_bepinex(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        from core import unity_tools
        from core.game_tools import GameToolError

        game = self._tool_game(game_id, target_id=target_id)
        if game is None:
            return {"success": False, "error": msg("common.message.no_such_game")}

        def body(
            folder: str, _progress: ProgressFn, _cancelled: CancelFn
        ) -> dict[str, object]:
            unity = unity_tools.detect_unity(folder, game[2])
            if unity is None or unity.platform != "windows":
                raise GameToolError(
                    msg("tools.message.bepinex_not_supported_for_linux_native")
                )
            return unity_tools.restore(folder)

        return self._run_game_tool(
            game_id, "unity", "bepinex_restore", body, target_id=target_id
        )

    # ── Unity decensor (best effort) ──

    @staticmethod
    def _decensor_unity(folder: str, exe_path: str) -> UnityGame:
        from core import unity_tools
        from core.game_tools import GameToolError

        unity = unity_tools.detect_unity(folder, exe_path)
        if unity is None or unity.platform != "windows":
            raise GameToolError(
                msg("tools.message.decensor_packs_not_supported_for_linux")
            )
        if not unity.backend:
            raise GameToolError(msg("tools.message.unity_backend_must_known"))
        return unity

    def _scan_key(self, game_id: int, target_id: object) -> int | tuple[int, int]:
        tid = self._coerce_db_id(target_id)
        return (game_id, tid) if tid else game_id

    def _decensor_scan(
        self, game_id: int, target_id: object = None
    ) -> ScanResult | None:
        with self._tool_lock:
            return self._decensor_scans.get(self._scan_key(game_id, target_id))

    def _decensor_other(
        self, game_id: int, pack: str, target: str, target_id: object = None
    ) -> unity_decensor.OtherPack | None:
        """The pack "Didn't work" moves to after the last option of `pack`."""
        from core import unity_decensor

        other = next(p for p in unity_decensor.PACK_ORDER if p != pack)
        build = unity_decensor.CATALOG.get((other, target))
        if build is None:
            return None
        start = (
            unity_decensor.uud_start(
                self._decensor_scan(game_id, target_id=target_id), target
            )
            if other == "uud"
            else 0
        )
        return unity_decensor.OtherPack(other, start, len(build.options))

    def _decensor_download(
        self, pack: str, target: str, progress: ProgressFn, cancelled: CancelFn
    ) -> tuple[str, str]:
        """(zip path, version) of a pack's release file for `target`."""
        from core import unity_decensor, unity_tools
        from core.game_tools import GameToolError
        from core.host_platform import get_data_dir

        build = unity_decensor.CATALOG.get((pack, target))
        name = unity_decensor.PACKS[pack].name
        if build is None:
            raise GameToolError(
                msg("tools.message.not_available_for_bepinex_build", name=name)
            )
        release, error = unity_decensor.get_release(pack)
        if release is None:
            raise GameToolError(
                error or msg("tools.message.named_release_could_not_loaded", name=name)
            )
        asset = unity_decensor.find_asset(release, build)
        if asset is None:
            raise GameToolError(
                msg("tools.message.named_release_has_no_file_for_bepinex", name=name)
            )
        archive = unity_tools.download_cached(
            asset.url,
            asset.name,
            os.path.join(get_data_dir(), "bepinex-cache"),
            asset.sha256,
            progress,
            cancelled,
            label=msg("tools.message.downloading", name=name),
        )
        if archive is None:
            raise GameToolError(msg("tools.message.download_unavailable", name=name))
        return str(archive), release.version

    def _decensor_install(
        self,
        game_id: int,
        folder: str,
        exe_path: str,
        pack: str,
        start: int | None,
        tried: list[tuple[str, int]] | None,
        progress: ProgressFn,
        cancelled: CancelFn,
        target_id: object = None,
    ) -> dict[str, object]:
        """Download a pack, install BepInEx first when needed, then the pack."""
        from core import unity_decensor, unity_tools
        from core.game_tools import GameToolError

        unity = self._decensor_unity(folder, exe_path)
        target = unity_decensor.select_target(
            unity.backend, unity_tools.detect_installed(folder)
        )
        if target is None:
            raise GameToolError(msg("tools.message.unity_backend_must_known"))
        # The download comes first: a failed or mismatched download changes
        # nothing in the game folder.
        archive, version = self._decensor_download(pack, target.id, progress, cancelled)
        warning = ""
        if target.needs_bepinex:
            result = self._install_bepinex_build(
                game_id,
                folder,
                exe_path,
                None,
                progress,
                cancelled,
                target_id=target_id,
            )
            warning = str(result.get("warning") or "")
            installed = unity_tools.detect_installed(folder)
            after = unity_decensor.select_target(unity.backend, installed)
            if after is None or after.needs_bepinex:
                raise GameToolError(
                    msg("tools.message.bepinex_not_installed_completely")
                )
            if after.id != target.id:
                target = after
                archive, version = self._decensor_download(
                    pack, target.id, progress, cancelled
                )
        if start is None:
            start = (
                unity_decensor.uud_start(
                    self._decensor_scan(game_id, target_id=target_id), target.id
                )
                if pack == "uud"
                else 0
            )
        result = unity_decensor.install_pack(
            folder, pack, target.id, archive, version, start, tried, cancelled
        )
        return {**result, "warning": warning}

    def scan_unity_decensor(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        """Read-only pre-scan of the game files; the result is kept in memory."""
        from core import unity_decensor_scan
        from core.game_tools import GameToolError

        game = self._tool_game(game_id, target_id=target_id)
        if game is None:
            return {"success": False, "error": msg("common.message.no_such_game")}
        coerced_id = game[0]

        def body(
            folder: str, progress: ProgressFn, cancelled: CancelFn
        ) -> dict[str, object]:
            unity = self._decensor_unity(folder, game[2])
            if not unity.data_folder:
                raise GameToolError(msg("tools.message.games_data_folder_not_found"))
            result = unity_decensor_scan.scan(unity.data_folder, progress, cancelled)
            with self._tool_lock:
                if result.cancelled:
                    _ = self._decensor_scans.pop(
                        self._scan_key(coerced_id, target_id), None
                    )
                else:
                    self._decensor_scans[self._scan_key(coerced_id, target_id)] = result
            return {"scan": result.to_dict(), "cancelled": result.cancelled}

        return self._run_game_tool(
            game_id,
            "unity",
            "decensor_scan",
            body,
            target_id=target_id,
            writes=lambda _folder: (),
        )

    def get_unity_decensor_state(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        """Scan result, packs, recommendation, installed pack and log summary."""
        from core import unity_decensor, unity_tools
        from core.game_tools import ENGINE_UNITY, detect_engine

        game = self._tool_game(game_id, target_id=target_id)
        if game is None:
            return {"success": False, "error": msg("common.message.no_such_game")}
        coerced_id, folder, exe_path = game
        if detect_engine(folder, exe_path) != ENGINE_UNITY:
            return {"success": False, "error": msg("tools.message.game_not_unity_game")}
        try:
            unity = unity_tools.detect_unity(folder, exe_path)
            if unity is None or unity.platform != "windows":
                return {"success": True, "supported": False}
            installed = unity_tools.detect_installed(folder)
            target = unity_decensor.select_target(unity.backend, installed)
            releases = (
                {p: unity_decensor.get_release(p) for p in unity_decensor.PACK_ORDER}
                if target is not None
                else {}
            )
            packs = unity_decensor.pack_rows(target, releases)
            scan = self._decensor_scan(coerced_id, target_id=target_id)
            recommendation = (
                unity_decensor.recommend(scan, unity.backend, installed)
                if scan is not None
                else None
            )
            available = [str(row["id"]) for row in packs if row["available"]]
            most_likely = ""
            if recommendation is not None and available:
                wanted = str(recommendation["pack"])
                most_likely = wanted if wanted in available else available[0]
            for row in packs:
                row["most_likely"] = row["id"] == most_likely
            manifest = unity_decensor.read_manifest(folder)
            installed_state: dict[str, object] | None = None
            if manifest is not None:
                other = (
                    self._decensor_other(
                        coerced_id, manifest.pack, target.id, target_id=target_id
                    )
                    if target is not None
                    else None
                )
                try:
                    _ = unity_decensor.plan_next(manifest, other)
                    exhausted = False
                except unity_decensor.DecensorExhausted:
                    exhausted = True
                installed_state = {
                    "pack": manifest.pack,
                    "name": unity_decensor.PACKS[manifest.pack].name,
                    "version": manifest.version,
                    "target": manifest.target,
                    "target_matches": target is not None
                    and manifest.target == target.id,
                    "option": manifest.option,
                    "options": len(manifest.options),
                    "option_plugins": unity_decensor.option_labels(manifest),
                    "tried": len(manifest.tried),
                    "exhausted": exhausted,
                    "log": unity_decensor.log_summary(folder, manifest),
                }
            return {
                "success": True,
                "supported": True,
                "backend": unity.backend,
                "target": target.id if target else "",
                "target_label": unity_decensor.TARGET_LABELS.get(target.id, "")
                if target
                else "",
                "needs_bepinex": bool(target and target.needs_bepinex),
                "scan": scan.to_dict() if scan is not None else None,
                "low_chance": scan is not None and unity_decensor.low_chance(scan),
                "packs": packs,
                "recommendation": recommendation,
                "installed": installed_state,
            }
        except OSError as exc:
            return {"success": False, "error": str(exc)}

    def install_unity_decensor(
        self, game_id: object = None, options: object = None, target_id: object = None
    ) -> dict[str, object]:
        from core import unity_decensor

        if not isinstance(options, dict):
            return {"success": False, "error": msg("internal.game_tools.pack_required")}
        pack = cast(dict[str, object], options).get("pack")
        if not isinstance(pack, str) or pack not in unity_decensor.PACKS:
            return {
                "success": False,
                "error": msg("internal.game_tools.unknown_decensor_pack"),
            }
        game = self._tool_game(game_id, target_id=target_id)
        if game is None:
            return {"success": False, "error": msg("common.message.no_such_game")}
        coerced_id = game[0]

        def body(
            folder: str, progress: ProgressFn, cancelled: CancelFn
        ) -> dict[str, object]:
            result = self._decensor_install(
                coerced_id,
                folder,
                game[2],
                pack,
                None,
                None,
                progress,
                cancelled,
                target_id=target_id,
            )
            name = unity_decensor.PACKS[pack].name
            return {
                **result,
                "message": msg("tools.message.installed_start_game_to_try", name=name),
            }

        return self._run_game_tool(
            game_id, "unity", "decensor_install", body, target_id=target_id
        )

    def next_unity_decensor_option(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        """ "Didn't work": turn on the next option, or move to the other pack."""
        from core import unity_decensor, unity_tools
        from core.game_tools import GameToolError

        game = self._tool_game(game_id, target_id=target_id)
        if game is None:
            return {"success": False, "error": msg("common.message.no_such_game")}
        coerced_id = game[0]
        exhausted = False

        def body(
            folder: str, progress: ProgressFn, cancelled: CancelFn
        ) -> dict[str, object]:
            nonlocal exhausted
            unity = self._decensor_unity(folder, game[2])
            manifest = unity_decensor.read_manifest(folder)
            if manifest is None:
                raise GameToolError(msg("tools.message.no_decensor_pack_installed"))
            target = unity_decensor.select_target(
                unity.backend, unity_tools.detect_installed(folder)
            )
            other = (
                self._decensor_other(
                    coerced_id, manifest.pack, target.id, target_id=target_id
                )
                if target is not None
                else None
            )
            try:
                kind, pack, index = unity_decensor.plan_next(manifest, other)
            except unity_decensor.DecensorExhausted:
                exhausted = True
                raise GameToolError(msg("tools.message.no_options_left")) from None
            if kind == "switch":
                updated = unity_decensor.set_option(folder, index)
                return {
                    "pack": pack,
                    "option": index,
                    "message": msg(
                        "tools.message.option_of",
                        index=index + 1,
                        number=len(updated.options),
                    ),
                }
            result = self._decensor_install(
                coerced_id,
                folder,
                game[2],
                pack,
                index,
                manifest.tried,
                progress,
                cancelled,
                target_id=target_id,
            )
            name = unity_decensor.PACKS[pack].name
            return {
                **result,
                "message": msg(
                    "tools.message.moved_to_option", name=name, index=index + 1
                ),
            }

        result = self._run_game_tool(
            game_id, "unity", "decensor_next", body, target_id=target_id
        )
        if exhausted:
            result["error_code"] = "decensor_exhausted"
        return result

    def remove_unity_decensor(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        from core import unity_decensor

        game = self._tool_game(game_id, target_id=target_id)
        if game is None:
            return {"success": False, "error": msg("common.message.no_such_game")}

        def body(
            folder: str, _progress: ProgressFn, _cancelled: CancelFn
        ) -> dict[str, object]:
            _ = self._decensor_unity(folder, game[2])
            result = unity_decensor.remove(folder)
            return {**result, "message": msg("tools.message.decensor_pack_removed")}

        return self._run_game_tool(
            game_id, "unity", "decensor_remove", body, target_id=target_id
        )

    def set_renpy_console(
        self,
        game_id: object = None,
        enabled: object = None,
        developer: object = False,
        target_id: object = None,
    ) -> dict[str, object]:
        from core import renpy_tools

        if not isinstance(enabled, bool) or not isinstance(developer, bool):
            return {
                "success": False,
                "error": msg("internal.game_tools.enabled_and_developer_must_booleans"),
            }

        def body(folder: str, _p: ProgressFn, _c: CancelFn) -> dict[str, object]:
            return {"state": renpy_tools.set_console(folder, enabled, developer)}

        return self._run_game_tool(
            game_id, "renpy", "console", body, target_id=target_id
        )

    def extract_renpy_archives(
        self, game_id: object = None, options: object = None, target_id: object = None
    ) -> dict[str, object]:
        from core import renpy_tools

        opts = cast(dict[str, object], options) if isinstance(options, dict) else {}
        mode = str(opts.get("mode") or "folder")
        output = str(opts.get("output") or "")

        def body(
            folder: str, progress: ProgressFn, cancelled: CancelFn
        ) -> dict[str, object]:
            result = renpy_tools.extract_archives(
                folder, mode, output, progress, cancelled
            )
            parts = _extracted_parts(result)
            return {**result, "message": msg_join(parts, "; ")}

        return self._run_game_tool(
            game_id, "renpy", "extract", body, target_id=target_id
        )

    def decrypt_rpgm_assets(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        from core import rpgm_tools
        from core.game_tools import GameToolError, rpgm_data_root

        def body(
            folder: str, progress: ProgressFn, cancelled: CancelFn
        ) -> dict[str, object]:
            root = rpgm_data_root(folder)
            if root is None:
                raise GameToolError(msg("tools.message.system_json_not_found"))
            result = rpgm_tools.decrypt_assets(root, progress, cancelled)
            parts = [
                msg_count(
                    "tools.message.decrypted_files", int(str(result["decrypted"]))
                )
            ]
            if result["already"]:
                parts.append(
                    msg(
                        "tools.message.already_decrypted_files",
                        number=result["already"],
                    )
                )
            if result["skipped"]:
                parts.append(
                    msg("tools.message.skipped_files", number=result["skipped"])
                )
            if result["key_source"] == rpgm_tools.KEY_SOURCE_RECOVERED:
                parts.append(msg("tools.message.key_recovered_from_image"))
            if result["cancelled"]:
                parts.append(msg("tools.message.cancelled"))
            return {**result, "message": msg_join(parts, "; ")}

        return self._run_game_tool(
            game_id, "rpgm", "decrypt", body, target_id=target_id
        )

    def set_rpgm_use_decrypted(
        self, game_id: object = None, enabled: object = None, target_id: object = None
    ) -> dict[str, object]:
        from core import rpgm_tools
        from core.game_tools import GameToolError, rpgm_data_root

        if not isinstance(enabled, bool):
            return {
                "success": False,
                "error": msg("internal.game_tools.enabled_must_boolean"),
            }

        def body(folder: str, _p: ProgressFn, _c: CancelFn) -> dict[str, object]:
            root = rpgm_data_root(folder)
            if root is None:
                raise GameToolError(msg("tools.message.system_json_not_found"))
            rpgm_tools.set_use_decrypted(root, enabled)
            return {"use_decrypted": rpgm_tools.read_use_decrypted(root)}

        return self._run_game_tool(game_id, "rpgm", "switch", body, target_id=target_id)

    def _plugin_game_sync_uid(self, game_id: int) -> str:
        from core import database

        row = database.get_game(game_id)
        if row is None:
            return ""
        return str(row.get("sync_uid") or "")

    def get_rpgm_plugins(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        """The plugin list of an RPG Maker MV/MZ game; read only."""
        from core import rpgm_plugins
        from core.game_tools import ENGINE_RPGM, detect_engine, rpgm_data_root

        game = self._tool_game(game_id, target_id=target_id)
        if game is None:
            return {"success": False, "error": msg("common.message.no_such_game")}
        coerced_id, folder, exe_path = game
        root = (
            rpgm_data_root(folder)
            if detect_engine(folder, exe_path) == ENGINE_RPGM
            else None
        )
        if root is None:
            return {
                "success": False,
                "error": msg("tools.message.game_not_rpg_maker_mv_mz"),
            }
        try:
            sync_uid = self._plugin_game_sync_uid(coerced_id)
            return {
                "success": True,
                **rpgm_plugins.load_plugins(root, sync_uid=sync_uid),
            }
        except (OSError, ValueError) as exc:
            return {"success": False, "error": str(exc)}

    def _run_plugin_write(
        self,
        game_id: object,
        write: Callable[[str, str], dict[str, object]],
        target_id: object = None,
        writes: Callable[[str], Sequence[str]] | None = None,
    ) -> dict[str, object]:
        """Run a plugin list write under the tool guard; typed errors get a code."""
        from core.game_tools import GameToolError, rpgm_data_root
        from core.rpgm_plugin_shelf import ShelfConflictError, ShelfUnavailableError
        from core.rpgm_plugins import PluginFileChangedError, StalePluginList

        error_code = ""
        coerced_id = self._coerce_db_id(game_id)

        def body(folder: str, _p: ProgressFn, _c: CancelFn) -> dict[str, object]:
            nonlocal error_code
            root = rpgm_data_root(folder)
            if root is None:
                raise GameToolError(msg("tools.message.system_json_not_found"))
            sync_uid = (
                self._plugin_game_sync_uid(coerced_id) if coerced_id is not None else ""
            )
            try:
                return write(root, sync_uid)
            except StalePluginList:
                error_code = "stale"
                raise
            except ShelfConflictError:
                error_code = "shelf_conflict"
                raise
            except PluginFileChangedError:
                error_code = "file_changed"
                raise
            except ShelfUnavailableError:
                error_code = "shelf_unavailable"
                raise

        result = self._run_game_tool(
            game_id, "rpgm", "plugins", body, target_id=target_id, writes=writes
        )
        if error_code:
            result["code"] = error_code
            result["error_code"] = error_code
        return result

    @staticmethod
    def _plugin_list_files(folder: str) -> Sequence[str]:
        """The one game file that a plugin switch writes, beside its backup."""
        from core.game_tools import rpgm_data_root

        root = rpgm_data_root(folder)
        return (os.path.join(root, "js", "plugins.js"),) if root else ()

    def set_rpgm_plugin_enabled(
        self,
        game_id: object = None,
        index: object = None,
        enabled: object = None,
        revision: object = None,
        target_id: object = None,
    ) -> dict[str, object]:
        from core import rpgm_plugins

        if not isinstance(index, int) or isinstance(index, bool):
            return {
                "success": False,
                "error": msg("internal.game_tools.index_must_integer"),
            }
        if not isinstance(enabled, bool):
            return {
                "success": False,
                "error": msg("internal.game_tools.enabled_must_boolean"),
            }
        if not isinstance(revision, str):
            return {
                "success": False,
                "error": msg("internal.game_tools.revision_must_string"),
            }
        return self._run_plugin_write(
            game_id,
            lambda root, sync_uid: rpgm_plugins.set_plugin_enabled(
                root, index, enabled, revision, sync_uid=sync_uid
            ),
            target_id=target_id,
            writes=self._plugin_list_files,
        )

    def restore_rpgm_plugins(
        self,
        game_id: object = None,
        revision: object = None,
        replace_changed: object = False,
        target_id: object = None,
    ) -> dict[str, object]:
        from core import rpgm_plugins

        if not isinstance(revision, str):
            return {
                "success": False,
                "error": msg("internal.game_tools.revision_must_string"),
            }
        if not isinstance(replace_changed, bool):
            return {
                "success": False,
                "error": msg("internal.game_tools.replace_changed_must_boolean"),
            }
        return self._run_plugin_write(
            game_id,
            lambda root, sync_uid: rpgm_plugins.restore_plugins(
                root, revision, replace_changed, sync_uid=sync_uid
            ),
            target_id=target_id,
            writes=self._plugin_list_files,
        )

    def browse_rpgm_plugin_file(self, start_path: object = "") -> str:
        path = start_path if isinstance(start_path, str) else ""
        file_types = (file_type("common.file_type.javascript_plugins", "*.js"),)
        if sys.platform.startswith("linux"):
            return self._browse_linux_dialog(
                "file", directory=path, file_types=file_types
            )
        return self._browse_qt_dialog("file", directory=path, file_types=file_types)

    def inspect_rpgm_plugin(
        self,
        game_id: object = None,
        source: object = None,
        name: object = None,
        target_id: object = None,
    ) -> dict[str, object]:
        """Read-only preview of a plugin file or shelf copy against a game."""
        from core import rpgm_plugins
        from core.game_tools import (
            ENGINE_RPGM,
            GameToolError,
            detect_engine,
            rpgm_data_root,
        )
        from core.rpgm_plugin_shelf import ShelfUnavailableError

        if not isinstance(source, dict):
            return {
                "success": False,
                "error": msg("internal.game_tools.source_must_object"),
            }
        if name is not None and not isinstance(name, str):
            return {
                "success": False,
                "error": msg("internal.game_tools.name_must_string"),
            }
        game = self._tool_game(game_id, target_id=target_id)
        if game is None:
            return {"success": False, "error": msg("common.message.no_such_game")}
        _coerced_id, folder, exe_path = game
        root = (
            rpgm_data_root(folder)
            if detect_engine(folder, exe_path) == ENGINE_RPGM
            else None
        )
        if root is None:
            return {
                "success": False,
                "error": msg("tools.message.game_not_rpg_maker_mv_mz"),
            }
        source_map = cast(dict[str, object], source)
        try:
            return {
                "success": True,
                **rpgm_plugins.inspect_plugin(root, source_map, name),
            }
        except ShelfUnavailableError as exc:
            return {
                "success": False,
                "error": str(exc),
                "code": "shelf_unavailable",
                "error_code": "shelf_unavailable",
            }
        except (GameToolError, OSError, ValueError) as exc:
            return {"success": False, "error": str(exc)}

    def add_rpgm_plugin(
        self,
        game_id: object = None,
        source: object = None,
        options: object = None,
        target_id: object = None,
    ) -> dict[str, object]:
        from core import database, rpgm_plugins

        if not isinstance(source, dict):
            return {
                "success": False,
                "error": msg("internal.game_tools.source_must_object"),
            }
        if not isinstance(options, dict):
            return {
                "success": False,
                "error": msg("internal.game_tools.options_must_object"),
            }
        source_map = cast(dict[str, object], source)
        opts = cast(dict[str, object], options)
        name = opts.get("name")
        sha256 = opts.get("sha256")
        revision = opts.get("revision")
        replace_shelf = opts.get("replace_shelf", False)
        if not isinstance(name, str):
            return {
                "success": False,
                "error": msg("internal.game_tools.name_must_string"),
            }
        if not isinstance(sha256, str):
            return {
                "success": False,
                "error": msg("internal.game_tools.sha_256_must_string"),
            }
        if not isinstance(revision, str):
            return {
                "success": False,
                "error": msg("internal.game_tools.revision_must_string"),
            }
        if not isinstance(replace_shelf, bool):
            return {
                "success": False,
                "error": msg("internal.game_tools.replace_shelf_must_boolean"),
            }
        return self._run_plugin_write(
            game_id,
            lambda root, sync_uid: rpgm_plugins.add_plugin(
                root,
                source_map,
                name=name,
                sha256=sha256,
                revision=revision,
                replace_shelf=replace_shelf,
                sync_uid=sync_uid,
                live_sync_uids=database.get_all_game_sync_uids(),
            ),
            target_id=target_id,
        )

    def add_rpgm_plugins_again(
        self,
        game_id: object = None,
        revision: object = None,
        target_id: object = None,
    ) -> dict[str, object]:
        from core import database, rpgm_plugins

        if not isinstance(revision, str):
            return {
                "success": False,
                "error": msg("internal.game_tools.revision_must_string"),
            }
        return self._run_plugin_write(
            game_id,
            lambda root, sync_uid: rpgm_plugins.add_plugins_again(
                root,
                revision,
                sync_uid=sync_uid,
                live_sync_uids=database.get_all_game_sync_uids(),
            ),
            target_id=target_id,
        )

    def remove_rpgm_plugin(
        self,
        game_id: object = None,
        index: object = None,
        revision: object = None,
        target_id: object = None,
    ) -> dict[str, object]:
        from core import database, rpgm_plugins

        if not isinstance(index, int) or isinstance(index, bool):
            return {
                "success": False,
                "error": msg("internal.game_tools.index_must_integer"),
            }
        if not isinstance(revision, str):
            return {
                "success": False,
                "error": msg("internal.game_tools.revision_must_string"),
            }
        return self._run_plugin_write(
            game_id,
            lambda root, sync_uid: rpgm_plugins.remove_plugin(
                root,
                index,
                revision,
                sync_uid=sync_uid,
                live_sync_uids=database.get_all_game_sync_uids(),
            ),
            target_id=target_id,
        )

    def dismiss_rpgm_plugins(
        self,
        game_id: object = None,
        target_id: object = None,
    ) -> dict[str, object]:
        from core import database, rpgm_plugins

        return self._run_plugin_write(
            game_id,
            lambda root, sync_uid: rpgm_plugins.dismiss_plugins(
                root,
                sync_uid=sync_uid,
                live_sync_uids=database.get_all_game_sync_uids(),
            ),
            target_id=target_id,
            # Changes the plugin shelf in wLib's data folder only.
            writes=lambda _folder: (),
        )

    def delete_shelf_rpgm_plugin(self, name: object = None) -> dict[str, object]:
        import sqlite3

        from core import database, rpgm_plugin_shelf
        from core.rpgm_plugin_shelf import ShelfError, ShelfUnavailableError

        if not isinstance(name, str) or not name.strip():
            return {
                "success": False,
                "error": msg("internal.game_tools.name_must_non_empty_string"),
            }
        try:
            deleted = rpgm_plugin_shelf.delete_shelf_plugin(
                name, live_sync_uids=database.get_all_game_sync_uids()
            )
            return {
                "success": True,
                "deleted": deleted,
                "shelf": rpgm_plugin_shelf.shelf_status(),
            }
        except ShelfUnavailableError as exc:
            return {
                "success": False,
                "error": str(exc),
                "code": "shelf_unavailable",
                "error_code": "shelf_unavailable",
            }
        except (ShelfError, OSError, sqlite3.Error) as exc:
            return {"success": False, "error": str(exc)}

    def extract_rgss_archives(
        self, game_id: object = None, options: object = None, target_id: object = None
    ) -> dict[str, object]:
        from core import rgss_tools

        opts = cast(dict[str, object], options) if isinstance(options, dict) else {}
        mode = str(opts.get("mode") or "folder")
        output = str(opts.get("output") or "")

        def body(
            folder: str, progress: ProgressFn, cancelled: CancelFn
        ) -> dict[str, object]:
            result = rgss_tools.extract_archives(
                folder, mode, output, progress, cancelled
            )
            parts = _extracted_parts(result)
            return {**result, "message": msg_join(parts, "; ")}

        return self._run_game_tool(
            game_id, "rgss", "extract", body, target_id=target_id
        )

    def set_rgss_use_extracted(
        self, game_id: object = None, enabled: object = None, target_id: object = None
    ) -> dict[str, object]:
        from core import rgss_tools

        if not isinstance(enabled, bool):
            return {
                "success": False,
                "error": msg("internal.game_tools.enabled_must_boolean"),
            }

        def body(folder: str, _p: ProgressFn, _c: CancelFn) -> dict[str, object]:
            return {"use_extracted": rgss_tools.set_use_extracted(folder, enabled)}

        return self._run_game_tool(game_id, "rgss", "switch", body, target_id=target_id)

    def browse_urm_file(self, start_path: str = "") -> str:
        # pywebview validates every filter label against [\w ]+, so the label
        # cannot carry the apostrophe in "Ren'Py" on the Qt dialog path.
        file_types = (file_type("common.file_type.renpy_archives", "*.rpa"),)
        if sys.platform.startswith("linux"):
            return self._browse_linux_dialog(
                "file", directory=start_path, file_types=file_types
            )
        return self._browse_qt_dialog(
            "file", directory=start_path, file_types=file_types
        )

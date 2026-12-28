# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-game mods: list, add, turn on and off, order, remove (core/game_mods.py).

Every method takes a game id and works in the folder of the game's stored
default executable. A folder path from the interface is never used as the
game folder. Work that renames or copies files runs on a daemon thread; the
Mods tab polls get_game_mod_status().
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Mapping
from contextlib import suppress
from typing import TYPE_CHECKING, cast

from core.api_mixins.base import ApiBase
from core.database import F95_FULL_VERSION_COLUMN
from core.messages import msg

if TYPE_CHECKING:
    from core.downloads.queue import QueueJob
    from core.game_mods import ModState

ModWork = Callable[[threading.Event, Callable[[int, int], None]], dict[str, object]]

NOT_INSTALLED = msg("tools.message.mods_only_for_installed_games")
GAME_RUNNING = msg("tools.message.close_game_before_changing_mods")


def _idle_mod_status() -> dict[str, object]:
    return {
        "running": False,
        "finished": False,
        "action": "",
        "done": 0,
        "total": 0,
        "result": None,
    }


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _options(value: object) -> Mapping[str, object]:
    if not isinstance(value, dict):
        return {}
    return {
        str(key): item
        for key, item in cast(dict[object, object], value).items()
        if isinstance(key, str)
    }


def _shown_state(state: ModState, row: Mapping[str, object]) -> ModState:
    """`state` as the interface gets it, for the game or version `row`."""
    from core.game_mods import follow_renamed_version

    return follow_renamed_version(
        state, row.get("version"), row.get(F95_FULL_VERSION_COLUMN)
    )


class ModsMixin(ApiBase):
    def _mod_root(
        self, game_id: object, target_id: object = None
    ) -> tuple[int, str, dict[str, object]] | str:
        """(id, folder of the selected executable, row), or the reason there is none."""

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None:
            return msg("common.message.game_not_found")
        row = self._version_game(coerced_id, target_id)
        if row is None:
            return msg("common.message.game_not_found")
        exe_path = os.path.expanduser(str(row.get("exe_path") or "").strip())
        if not exe_path:
            return NOT_INSTALLED
        root = os.path.dirname(os.path.abspath(exe_path))
        if not os.path.isdir(root):
            return msg("tools.message.game_folder_not_found")
        return coerced_id, root, row

    def _mod_error(self, exc: BaseException) -> dict[str, object]:
        from core.archive_install import ArchiveInstallError
        from core.game_mods import ModError

        if isinstance(exc, (ModError, ArchiveInstallError)):
            result: dict[str, object] = {"success": False, "error": str(exc)}
            code = cast(object, getattr(exc, "error_code", ""))
            if isinstance(code, str) and code:
                result["error_code"] = code
            path = cast(object, getattr(exc, "path", ""))
            if isinstance(path, str) and path:
                result["path"] = path
            return result
        if isinstance(exc, OSError):
            return {
                "success": False,
                "error": msg("tools.message.could_not_change_mods_2", reason=exc),
            }
        return {"success": False, "error": msg("tools.message.could_not_change_mods")}

    def _mods_changed(self, game_id: int) -> None:
        self._post_ui_event("wlib-mods-changed", {"game_id": game_id})

    def _start_mod_job(
        self,
        game_id: int,
        action: str,
        work: ModWork,
        *,
        needs_closed_game: bool = True,
    ) -> dict[str, object]:
        """Run `work` on a daemon thread as this game's one mod job."""
        with self._status_lock:
            if needs_closed_game and game_id in self.get_running_games():
                return {
                    "success": False,
                    "error_code": "game_running",
                    "error": GAME_RUNNING,
                }
            busy = self._game_busy_reason(game_id)
            if busy:
                return {"success": False, "error_code": "game_busy", "error": busy}
            status = _idle_mod_status()
            status.update(running=True, action=action)
            self._mod_jobs[game_id] = status
            self._mod_cancels[game_id] = threading.Event()
            _ = self._mod_results.pop(game_id, None)
            cancel = self._mod_cancels[game_id]

        def progress(done: int, total: int) -> None:
            with self._status_lock:
                job = self._mod_jobs.get(game_id)
                if job is not None:
                    job.update(done=done, total=total)

        def run() -> None:
            try:
                result = work(cancel, progress)
            except Exception as exc:
                result = self._mod_error(exc)
            with self._status_lock:
                finished = dict(self._mod_jobs.pop(game_id, None) or _idle_mod_status())
                _ = self._mod_cancels.pop(game_id, None)
                finished.update(running=False, finished=True, result=result)
                self._mod_results[game_id] = finished
            self._mods_changed(game_id)

        threading.Thread(target=run, name=f"wlib-mods-{game_id}", daemon=True).start()
        return {"success": True, "started": True}

    def _set_mod_job_action(self, game_id: int, action: str) -> None:
        """Name the step a running mod job is in ("check", "inspect")."""
        with self._status_lock:
            job = self._mod_jobs.get(game_id)
            if job is not None:
                job.update(action=action, done=0, total=0)

    def _hold_mod_slot(self, game_id: int, action: str) -> bool:
        """Take the game's mod job slot for short work on this thread.

        False when a mod job or another file job runs for the game. Work that reads and writes state.json
        holds the slot, so it cannot interleave with a mod job. Release it
        with _release_mod_slot().
        """
        with self._status_lock:
            # Also refuse while an update, move or uninstall uses the folder.
            if self._game_busy_reason(game_id):
                return False
            slot = _idle_mod_status()
            slot.update(running=True, action=action)
            self._mod_jobs[game_id] = slot
            return True

    def _release_mod_slot(self, game_id: int) -> None:
        with self._status_lock:
            _ = self._mod_jobs.pop(game_id, None)

    def _mod_state_payload(
        self, game_id: int, root: str, row: Mapping[str, object]
    ) -> dict[str, object]:
        from core.game_mods import (
            mods_payload,
            read_state,
            restore_changed,
            restore_warnings,
        )

        folder_version = str(row.get("version") or "").strip()
        state = _shown_state(read_state(root), row)
        return {
            "success": True,
            "game_id": game_id,
            "folder_version": folder_version,
            "mods": mods_payload(state),
            "badge": state.badge,
            "restore_set": list(state.restore_set),
            "restore_changed": restore_changed(state),
            "restore_warnings": restore_warnings(state, folder_version),
        }

    def get_game_mods(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        """The game's mod list. Repairs an unfinished change first."""
        from core.game_mods import ModError, discard_all_staged, recover_root

        found = self._mod_root(game_id, target_id=target_id)
        if isinstance(found, str):
            return {"success": False, "error": found}
        coerced_id, root, row = found
        with self._status_lock:
            job = self._mod_jobs.get(coerced_id)
            status = dict(job) if job is not None else None
            # An update install changes the mods itself; its journal is not
            # left over.
            updating = (
                bool(self._archive_install_status["running"])
                and self._archive_install_game_id == coerced_id
            )
            staged = [
                staged_id
                for staged_id, (owner, _root, _info) in self._mod_staged.items()
                if owner == coerced_id and _root == root
            ]
            # Recipe pieces wait in a preview too (core/api_mixins/recipes.py).
            recipe_entry = self._recipe_staged.get(coerced_id)
            if recipe_entry is not None:
                staged.extend(piece.staged_id for piece in recipe_entry[2])
        # The repair renames files. It holds the game's mod job slot, so no
        # mod job can start and write a journal while it runs.
        repair = (
            status is None and not updating and self._hold_mod_slot(coerced_id, "check")
        )
        try:
            if repair:
                try:
                    _ = recover_root(root)
                    discard_all_staged(root, keep=staged)
                finally:
                    self._release_mod_slot(coerced_id)
            payload = self._mod_state_payload(coerced_id, root, row)
        except ModError as exc:
            return self._mod_error(exc)
        payload["status"] = status or self.get_game_mod_status(
            coerced_id, target_id=target_id
        )
        return payload

    def mark_game_mods_seen(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        """The Mods tab was opened: drop its badge."""
        from core.game_mods import ModError, mark_seen

        found = self._mod_root(game_id, target_id=target_id)
        if isinstance(found, str):
            return {"success": False, "error": found}
        coerced_id, root, _row = found
        if not self._hold_mod_slot(coerced_id, "seen"):
            return {"success": True}
        try:
            mark_seen(root)
        except (ModError, OSError) as exc:
            return self._mod_error(exc)
        finally:
            self._release_mod_slot(coerced_id)
        return {"success": True}

    def get_game_mod_status(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        if target_id is not None and self._tool_game(game_id, target_id) is None:
            return {"success": False, "error": msg("common.message.version_not_found")}
        coerced_id = self._coerce_db_id(game_id)
        with self._status_lock:
            if coerced_id is None:
                return {"success": True, **_idle_mod_status()}
            job = self._mod_jobs.get(coerced_id) or self._mod_results.get(coerced_id)
            return {"success": True, **(dict(job) if job else _idle_mod_status())}

    def cancel_game_mod_job(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        if target_id is not None and self._tool_game(game_id, target_id) is None:
            return {"success": False, "error": msg("common.message.version_not_found")}
        coerced_id = self._coerce_db_id(game_id)
        with self._status_lock:
            cancel = self._mod_cancels.get(coerced_id) if coerced_id else None
        if cancel is None:
            return {
                "success": False,
                "error": msg("tools.message.no_mod_job_running_for_game"),
            }
        cancel.set()
        return {"success": True}

    def inspect_mod_source(
        self, game_id: object = None, options: object = None, target_id: object = None
    ) -> dict[str, object]:
        """Extract or copy a mod into staging and build its preview.

        options: {"kind": "file" | "folder", "path": archive or mod folder,
        "password": archive password, "job_id": the ready mod download the
        archive came from}. The path is the mod, never the game folder.
        """
        from core.game_mods import (
            build_preview,
            detect_mod_root,
            game_folders,
            preview_payload,
            read_state,
            staged_folder_list,
            staging_dir,
        )
        from core.game_mods_staging import hash_file, stage_archive, stage_folder

        found = self._mod_root(game_id, target_id=target_id)
        if isinstance(found, str):
            return {"success": False, "error": found}
        coerced_id, root, row = found
        payload = _options(options)
        kind = payload.get("kind")
        path = payload.get("path")
        password = payload.get("password")
        if (
            kind not in ("file", "folder")
            or not isinstance(path, str)
            or not path.strip()
        ):
            return {
                "success": False,
                "error": msg("tools.message.choose_mod_file_or_folder"),
            }
        if password is not None and not isinstance(password, str):
            return {
                "success": False,
                "error": msg("internal.mods.archive_password_not_valid"),
            }
        source_path = os.path.abspath(os.path.expanduser(path.strip()))
        job_id = payload.get("job_id")
        job_info: dict[str, object] = {}
        if job_id is not None and job_id != "":
            job = self._ready_mod_job(coerced_id, job_id, source_path)
            if job is None:
                return {
                    "success": False,
                    "error": msg("tools.message.mod_download_no_longer_ready"),
                }
            job_info = {"job_id": job.id}
            saved_password = job.source.get("archive_password")
            if not password and isinstance(saved_password, str):
                password = saved_password
        made_for = str(row.get("version") or "").strip()
        source_name = os.path.basename(source_path.rstrip("/\\"))

        def work(
            cancel: threading.Event, progress: Callable[[int, int], None]
        ) -> dict[str, object]:
            source_info: dict[str, object] = {}
            if kind == "file":
                # Recipes match mod files by size and SHA-256.
                self._set_mod_job_action(coerced_id, "check")
                size, digest = hash_file(source_path, cancel=cancel, bytes_cb=progress)
                source_info = {"source_size": size, "source_sha256": digest}
                self._set_mod_job_action(coerced_id, "inspect")
                staged_id = stage_archive(
                    root,
                    source_path,
                    password=password or "",
                    cancel=cancel,
                    bytes_cb=progress,
                )
            else:
                staged_id = stage_folder(
                    root, source_path, cancel=cancel, bytes_cb=progress
                )
            with self._status_lock:
                self._mod_staged[staged_id] = (
                    coerced_id,
                    root,
                    {
                        "source": source_name,
                        "path": source_path,
                        "kind": kind,
                        **source_info,
                        **job_info,
                    },
                )
            detection = detect_mod_root(staging_dir(root, staged_id), root)
            best = detection.best
            preview = (
                preview_payload(
                    build_preview(
                        root, staged_id, best.root, best.target, read_state(root)
                    )
                )
                if best is not None
                else None
            )
            stem = source_name
            if kind == "file":
                stem = os.path.splitext(source_name)[0] or source_name
            return {
                "success": True,
                "staged_id": staged_id,
                "name": stem,
                "made_for": made_for,
                "clear": detection.clear,
                "not_drop_in": detection.not_drop_in,
                "candidates": [
                    {"root": c.root, "target": c.target, "score": round(c.score, 3)}
                    for c in detection.candidates
                ],
                "preview": preview,
                "mod_folders": staged_folder_list(root, staged_id),
                "game_folders": game_folders(root),
            }

        return self._start_mod_job(coerced_id, "inspect", work, needs_closed_game=False)

    def _staged_for(
        self, game_id: int, staged_id: object
    ) -> tuple[str, str, dict[str, object]] | None:
        if not isinstance(staged_id, str):
            return None
        with self._status_lock:
            entry = self._mod_staged.get(staged_id)
        if entry is None or entry[0] != game_id:
            return None
        return staged_id, entry[1], entry[2]

    def get_mod_preview(
        self,
        game_id: object = None,
        staged_id: object = None,
        choice: object = None,
        target_id: object = None,
    ) -> dict[str, object]:
        """Counts for another mod folder or target folder in the preview."""
        from core.game_mods import ModError, build_preview, preview_payload, read_state

        found = self._mod_root(game_id, target_id=target_id)
        if isinstance(found, str):
            return {"success": False, "error": found}
        coerced_id, root, _row = found
        staged = self._staged_for(coerced_id, staged_id)
        if staged is None or staged[1] != root:
            return {
                "success": False,
                "error": msg("tools.message.mod_preview_not_valid_any_more_2"),
            }
        payload = _options(choice)
        mod_root = payload.get("root")
        target = payload.get("target")
        if not isinstance(mod_root, str) or not isinstance(target, str):
            return {
                "success": False,
                "error": msg("tools.message.choose_mod_folder_and_target_folder"),
            }
        try:
            preview = build_preview(root, staged[0], mod_root, target, read_state(root))
        except (ModError, OSError) as exc:
            return self._mod_error(exc)
        return {"success": True, "preview": preview_payload(preview)}

    def discard_mod_source(
        self, game_id: object = None, staged_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        """The preview was cancelled: delete the extracted files."""
        from core.game_mods import discard_staged

        found = self._mod_root(game_id, target_id=target_id)
        if isinstance(found, str):
            return {"success": False, "error": found}
        coerced_id, _root, _row = found
        staged = self._staged_for(coerced_id, staged_id)
        if staged is None or staged[1] != _root:
            return {"success": True}
        with self._status_lock:
            _ = self._mod_staged.pop(staged[0], None)
        discard_staged(staged[1], staged[0])
        return {"success": True}

    def add_game_mod(
        self,
        game_id: object = None,
        staged_id: object = None,
        options: object = None,
        target_id: object = None,
    ) -> dict[str, object]:
        """Add the previewed mod last in the list, off or (with "enable") on.

        options: {"root", "target", "name", "made_for", "enable"}.
        """
        from core import database
        from core.game_mods import add_staged_mod, mods_payload, read_state

        found = self._mod_root(game_id, target_id=target_id)
        if isinstance(found, str):
            return {"success": False, "error": found}
        coerced_id, root, row = found
        staged = self._staged_for(coerced_id, staged_id)
        if staged is None or staged[1] != root:
            return {
                "success": False,
                "error": msg("tools.message.mod_preview_not_valid_any_more"),
            }
        payload = _options(options)
        mod_root, target = payload.get("root"), payload.get("target")
        name, made_for = payload.get("name"), payload.get("made_for")
        enable = payload.get("enable")
        if not (
            isinstance(mod_root, str)
            and isinstance(target, str)
            and isinstance(name, str)
            and isinstance(made_for, str)
            and isinstance(enable, bool)
        ):
            return {
                "success": False,
                "error": msg("internal.mods.mod_details_not_valid"),
            }
        if not name.strip():
            return {"success": False, "error": msg("tools.message.enter_name_for_mod")}
        staged_key, _root, info = staged
        source = str(info.get("source") or "")

        def work(
            _cancel: threading.Event, _progress: Callable[[int, int], None]
        ) -> dict[str, object]:
            mod = add_staged_mod(
                root,
                coerced_id,
                staged_key,
                mod_root=mod_root,
                target=target,
                name=name,
                made_for=made_for,
                source=source,
                added_at=database.local_now_iso(),
                enable=False,
                source_size=_int(info.get("source_size")),
                source_sha256=str(info.get("source_sha256") or ""),
            )
            with self._status_lock:
                _ = self._mod_staged.pop(staged_key, None)
            self._after_mod_added(coerced_id, info)
            result: dict[str, object] = {"success": True, "mod_id": mod.id}
            if enable:
                try:
                    from core.game_mods import set_enabled

                    _ = set_enabled(root, coerced_id, mod.id, True)
                except Exception as exc:
                    # The mod stays in the list, turned off.
                    result = {**self._mod_error(exc), "mod_id": mod.id, "added": True}
            result["mods"] = mods_payload(_shown_state(read_state(root), row))
            return result

        return self._start_mod_job(coerced_id, "add", work, needs_closed_game=enable)

    def _ready_mod_job(
        self, game_id: int, job_id: object, path: str
    ) -> QueueJob | None:
        """The ready mod download of `game_id` whose archive is `path`, or None."""
        from core.downloads.queue import READY, is_mod_job

        if not isinstance(job_id, str):
            return None
        job = self._download_queue.get(job_id)
        if job is None or job.game_id != game_id or job.state != READY:
            return None
        archive = str(job.details.get("archive_path") or "")
        if not is_mod_job(job) or not archive:
            return None
        if os.path.normcase(os.path.realpath(archive)) != os.path.normcase(
            os.path.realpath(path)
        ):
            return None
        return job

    def _after_mod_added(self, game_id: int, info: Mapping[str, object]) -> None:
        """An archive was added as a mod: its download leaves the queue.

        A download wLib made is deleted with its job. A browser row's file is
        the user's and stays; an archive from the browser downloads folder is
        recorded, so detection does not offer it as the game's update until
        the file changes.
        """
        from core.archive_install import dismiss_download_offer, read_download_archive
        from core.database import get_setting

        path = info.get("path")
        if info.get("kind") == "file" and isinstance(path, str) and path:
            try:
                folder = str(get_setting("downloads_folder") or "").strip()
            except OSError:
                folder = ""
            if folder and os.path.normcase(
                os.path.realpath(os.path.dirname(path))
            ) == os.path.normcase(os.path.realpath(folder)):
                archive = read_download_archive(
                    os.path.join(folder, os.path.basename(path))
                )
                if archive is not None:
                    with suppress(Exception):
                        dismiss_download_offer(archive.key)
        job_id = info.get("job_id")
        if isinstance(job_id, str) and job_id:
            job = self._download_queue.get(job_id)
            if job is not None and job.game_id == game_id:
                with suppress(Exception):
                    _ = self._download_queue.remove(job_id)

    def set_game_mod_enabled(
        self,
        game_id: object = None,
        mod_id: object = None,
        enabled: object = None,
        target_id: object = None,
    ) -> dict[str, object]:
        from core.game_mods import mods_payload, set_enabled

        found = self._mod_root(game_id, target_id=target_id)
        if isinstance(found, str):
            return {"success": False, "error": found}
        coerced_id, root, row = found
        if not isinstance(mod_id, str) or not isinstance(enabled, bool):
            return {
                "success": False,
                "error": msg("internal.mods.mod_change_not_valid"),
            }

        def work(
            _cancel: threading.Event, _progress: Callable[[int, int], None]
        ) -> dict[str, object]:
            state = set_enabled(root, coerced_id, mod_id, enabled)
            return {"success": True, "mods": mods_payload(_shown_state(state, row))}

        return self._start_mod_job(coerced_id, "enable" if enabled else "disable", work)

    def set_game_mod_order(
        self, game_id: object = None, order: object = None, target_id: object = None
    ) -> dict[str, object]:
        from core.game_mods import mods_payload, set_order

        found = self._mod_root(game_id, target_id=target_id)
        if isinstance(found, str):
            return {"success": False, "error": found}
        coerced_id, root, row = found
        if not isinstance(order, list) or not all(
            isinstance(item, str) for item in cast(list[object], order)
        ):
            return {"success": False, "error": msg("internal.mods.mod_order_not_valid")}
        ids = [str(item) for item in cast(list[object], order)]

        def work(
            _cancel: threading.Event, _progress: Callable[[int, int], None]
        ) -> dict[str, object]:
            state = set_order(root, coerced_id, ids)
            return {"success": True, "mods": mods_payload(_shown_state(state, row))}

        return self._start_mod_job(coerced_id, "order", work)

    def update_game_mod(
        self,
        game_id: object = None,
        mod_id: object = None,
        fields: object = None,
        target_id: object = None,
    ) -> dict[str, object]:
        """Change a mod's name or "Made for" version. No game file changes."""
        from core.game_mods import ModError, update_details

        found = self._mod_root(game_id, target_id=target_id)
        if isinstance(found, str):
            return {"success": False, "error": found}
        coerced_id, root, _row = found
        payload = _options(fields)
        if not isinstance(mod_id, str) or not payload:
            return {
                "success": False,
                "error": msg("internal.mods.mod_change_not_valid"),
            }
        name, made_for = payload.get("name"), payload.get("made_for")
        if (name is not None and not isinstance(name, str)) or (
            made_for is not None and not isinstance(made_for, str)
        ):
            return {
                "success": False,
                "error": msg("internal.mods.mod_change_not_valid"),
            }
        if not self._hold_mod_slot(coerced_id, "details"):
            from core.game_mods import MODS_BUSY

            return {"success": False, "error_code": "game_busy", "error": MODS_BUSY}
        try:
            mod = update_details(root, mod_id, name=name, made_for=made_for)
        except (ModError, OSError) as exc:
            return self._mod_error(exc)
        finally:
            self._release_mod_slot(coerced_id)
        return {"success": True, "name": mod.name, "made_for": mod.made_for}

    def remove_game_mod(
        self, game_id: object = None, mod_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        from core.game_mods import mods_payload, remove_mod

        found = self._mod_root(game_id, target_id=target_id)
        if isinstance(found, str):
            return {"success": False, "error": found}
        coerced_id, root, row = found
        if not isinstance(mod_id, str):
            return {
                "success": False,
                "error": msg("internal.mods.mod_change_not_valid"),
            }

        def work(
            _cancel: threading.Event, _progress: Callable[[int, int], None]
        ) -> dict[str, object]:
            state = remove_mod(root, coerced_id, mod_id)
            return {"success": True, "mods": mods_payload(_shown_state(state, row))}

        return self._start_mod_job(coerced_id, "remove", work)

    def restore_mods_after_update(
        self,
        game_id: object = None,
        confirmed: object = False,
        target_id: object = None,
    ) -> dict[str, object]:
        """Turn on the mods that were on before the last update.

        When one of them replaces a file the update changed or was made for
        another version, the first call returns error_code "mods_changed_files"
        with their names and reasons; the interface asks, then calls again with
        confirmed=True.
        """
        from core.game_mods import (
            ModError,
            mods_payload,
            read_state,
            restore_after_update,
            restore_warnings,
        )

        found = self._mod_root(game_id, target_id=target_id)
        if isinstance(found, str):
            return {"success": False, "error": found}
        coerced_id, root, row = found
        folder_version = str(row.get("version") or "").strip()
        if not isinstance(confirmed, bool):
            return {
                "success": False,
                "error": msg("internal.mods.mod_change_not_valid"),
            }
        try:
            warnings = restore_warnings(
                _shown_state(read_state(root), row), folder_version
            )
        except ModError as exc:
            return self._mod_error(exc)
        if warnings and not confirmed:
            return {
                "success": False,
                "error_code": "mods_changed_files",
                "error": msg("tools.message.some_mods_replace_changed_files"),
                "mods": [str(item["name"]) for item in warnings],
                "warnings": warnings,
            }

        def work(
            _cancel: threading.Event, _progress: Callable[[int, int], None]
        ) -> dict[str, object]:
            state = restore_after_update(root, coerced_id)
            return {"success": True, "mods": mods_payload(_shown_state(state, row))}

        return self._start_mod_job(coerced_id, "restore", work)

    def take_mod_notices(self) -> list[dict[str, object]]:
        """Games whose unfinished mod change was undone at start, once each."""
        with self._status_lock:
            notices = list(self._mod_notices)
            self._mod_notices.clear()
        return notices

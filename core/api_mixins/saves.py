# SPDX-License-Identifier: GPL-3.0-or-later
"""Game saves, RPG Maker saves and attachments."""

from __future__ import annotations

import os
import re
import shutil
import sys
from collections.abc import Mapping, Sequence
from contextlib import closing
from typing import Literal, cast

from core.database import default_target_version
from core.host_platform import (
    is_windows,
)
from core.game_saves import (
    SOURCE_NOTE_SUFFIX,
    SaveLocation,
    read_backup_note,
    write_backup_note,
)
from core.api_mixins.base import ApiBase
from core.i18n import file_type
from core.messages import msg, msg_join, size_text

# A save-editor backup can come from the game's own RPG Maker `save` folder
# while the effective saves folder is elsewhere (an override). A hidden note
# next to such a backup sends its restore back to that folder. The note holds
# the backup folder's identity, so a later backup that reuses the name (with
# no note of its own) is not redirected.
_GAME_SAVE_SOURCE = "rpgm_game_save"
_RGSS_SAVE_SOURCE_PREFIX = "rgss_game_save:"
# The save editor's slot revision: the SHA-256 hex digest from `load_save()`.
_REVISION = re.compile(r"[0-9a-f]{64}")


def _write_source_note(backup_dir: str, name: str, source: str) -> None:
    """Record where backup `name` came from. Raises OSError."""
    write_backup_note(backup_dir, name, SOURCE_NOTE_SUFFIX, {"source": source})


def _read_source_note(backup_dir: str, name: str) -> str:
    """The recorded source of backup `name`, or "" for the effective folder."""
    source = read_backup_note(backup_dir, name, SOURCE_NOTE_SUFFIX).get("source")
    return source if isinstance(source, str) else ""


def _row_version(row: Mapping[str, object]) -> str:
    return default_target_version(row)


def _row_title(row: Mapping[str, object]) -> str:
    return str(row.get("title") or "")


def _same_folder(a: str, b: str) -> bool:
    return bool(a) and bool(b) and os.path.realpath(a) == os.path.realpath(b)


class SavesMixin(ApiBase):
    def browse_attachment_file(self, start_path: str = "") -> str:
        """Opens a native file dialog to select a document for attachments."""
        file_types = (
            file_type("common.file_type.documents", "*.pdf;*.txt;*.md"),
            file_type("common.file_type.all_files", "*.*"),
        )

        if sys.platform.startswith("linux"):
            return self._browse_linux_dialog(
                "file", directory=start_path, file_types=file_types
            )

        return self._browse_qt_dialog(
            "file", directory=start_path, file_types=file_types
        )

    def _attachment_game_exists(self, game_id: int) -> bool:
        import sqlite3

        from core.database import get_connection

        try:
            with closing(get_connection()) as conn:
                row = cast(
                    object,
                    conn.execute(
                        "SELECT 1 FROM games WHERE id = ?", (game_id,)
                    ).fetchone(),
                )
        except (sqlite3.Error, TypeError, ValueError, OverflowError):
            return False
        return row is not None

    def list_game_attachments(self, game_id: object = None) -> dict[str, object]:
        from core.game_attachments import list_attachments

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        if not self._attachment_game_exists(coerced_id):
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        try:
            attachments = list_attachments(coerced_id)
        except Exception as exc:
            return {
                "success": False,
                "error": str(exc) or msg("tools.message.could_not_list_attachments"),
            }
        return {"success": True, "attachments": attachments}

    def add_game_attachment(
        self, game_id: object = None, source_path: object = ""
    ) -> dict[str, object]:
        from core.game_attachments import (
            UnsupportedAttachmentError,
            add_attachment,
            list_attachments,
        )

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        if not self._attachment_game_exists(coerced_id):
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        try:
            attachment = add_attachment(coerced_id, source_path)
        except UnsupportedAttachmentError as exc:
            return {
                "success": False,
                "error": str(exc) or msg("common.message.only_pdf_txt_and_md_files"),
                "error_code": "unsupported_attachment",
            }
        except (OSError, ValueError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("tools.message.could_not_attach_file"),
            }
        except Exception as exc:
            return {
                "success": False,
                "error": str(exc) or msg("tools.message.could_not_attach_file"),
            }
        try:
            attachments = list_attachments(coerced_id)
        except Exception:
            attachments = [attachment]
        return {
            "success": True,
            "attachment": attachment,
            "attachments": attachments,
        }

    def open_game_attachment(
        self, game_id: object = None, name: object = ""
    ) -> dict[str, object]:
        from core.game_attachments import AttachmentMissingError, resolve_attachment

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        if not self._attachment_game_exists(coerced_id):
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        try:
            resolved = resolve_attachment(coerced_id, name)
        except AttachmentMissingError as exc:
            return {
                "success": False,
                "error": str(exc) or msg("tools.message.attachment_file_missing"),
                "error_code": "attachment_missing",
            }
        except ValueError as exc:
            return {
                "success": False,
                "error": str(exc) or msg("common.message.invalid_attachment_name"),
            }
        except Exception as exc:
            return {
                "success": False,
                "error": str(exc) or msg("tools.message.could_not_open_attachment"),
            }
        result = self._open_with_system_handler(
            resolved, msg("tools.message.no_application_found_to_open_file")
        )
        if not result.get("success"):
            return {
                "success": False,
                "error": str(
                    result.get("error")
                    or msg("tools.message.could_not_open_attachment")
                ),
            }
        return {"success": True}

    def remove_game_attachment(
        self, game_id: object = None, name: object = ""
    ) -> dict[str, object]:
        from core.game_attachments import (
            AttachmentMissingError,
            list_attachments,
            remove_attachment,
        )

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        if not self._attachment_game_exists(coerced_id):
            return {
                "success": False,
                "error": msg("common.message.game_not_found"),
                "error_code": "game_not_found",
            }
        try:
            remove_attachment(coerced_id, name)
        except AttachmentMissingError as exc:
            return {
                "success": False,
                "error": str(exc) or msg("tools.message.attachment_file_missing"),
                "error_code": "attachment_missing",
            }
        except ValueError as exc:
            return {
                "success": False,
                "error": str(exc) or msg("common.message.invalid_attachment_name"),
            }
        except Exception as exc:
            return {
                "success": False,
                "error": str(exc) or msg("tools.message.could_not_remove_attachment"),
            }
        try:
            attachments = list_attachments(coerced_id)
        except Exception:
            attachments = []
        return {"success": True, "attachments": attachments}

    @staticmethod
    def _game_saves_not_found() -> dict[str, object]:
        return {
            "success": False,
            "error": msg("common.message.game_not_found"),
            "error_code": "game_not_found",
        }

    @staticmethod
    def _format_bytes(size: int) -> str:
        value = float(size)
        for unit in ("b", "kb", "mb"):
            if value < 1024:
                return size_text(int(value) if unit == "b" else value, unit)
            value /= 1024
        return size_text(value, "gb")

    def _saves_summary(self, game_id: int) -> list[dict[str, object]]:
        """Backups, newest first; `kind` and the versions only when recorded."""
        from core.game_saves import game_backup_dir, list_backups, read_backup_reason

        backup_dir = game_backup_dir(self._save_backups_root(), game_id)
        return [
            {"name": name, **read_backup_reason(backup_dir, name)}
            for name in list_backups(backup_dir)
        ]

    def get_game_saves(self, game_id: object = None) -> dict[str, object]:
        """Override, detected folders, effective folder and backups for a game."""
        from core.database import (
            auto_backup_saves_enabled,
            get_auto_save_backup_keep,
            get_save_backup_keep,
        )
        from core.save_backup_folder import is_available

        state = self._saves_game_state(game_id)
        if state is None:
            return self._game_saves_not_found()
        coerced_id, row, effective, detected = state
        override = str(row.get("save_path_override") or "").strip()
        return {
            "success": True,
            "override": override,
            "override_exists": bool(override) and os.path.isdir(override),
            "detected": detected,
            "effective": effective,
            "effective_exists": bool(effective) and os.path.isdir(effective),
            "backups": self._saves_summary(coerced_id),
            # False: the chosen folder is missing, so `backups` says nothing.
            "backups_available": is_available(self._save_backups_root()),
            "keep": get_save_backup_keep() or "all",
            "auto_keep": get_auto_save_backup_keep() or "all",
            "auto_backup": auto_backup_saves_enabled(),
        }

    def set_game_save_folder(
        self, game_id: object = None, path: object = ""
    ) -> dict[str, object]:
        """Set or (with an empty path) clear a game's saves-folder override."""
        import sqlite3

        from core.database import get_game, update_game
        from core.game_saves import GameSavesError, validate_save_override

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None or get_game(coerced_id) is None:
            return self._game_saves_not_found()
        if path is not None and not isinstance(path, str):
            return {
                "success": False,
                "error": msg("game.message.saves_folder_must_path"),
            }
        try:
            override = validate_save_override(
                path or "", self._save_backup_protected_folders()
            )
            _ = update_game(coerced_id, {"save_path_override": override})
        except GameSavesError as exc:
            return {"success": False, "error": str(exc)}
        except (sqlite3.Error, OSError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("tools.message.could_not_save_folder"),
            }
        return {
            "success": True,
            "override": override,
            "override_exists": bool(override) and os.path.isdir(override),
        }

    def backup_game_saves(self, game_id: object = None) -> dict[str, object]:
        from core.database import get_save_backup_keep
        from core.game_saves import (
            BackupReason,
            GameSavesError,
            SaveOperationBusyError,
            backup_saves,
        )

        state = self._saves_game_state(game_id)
        if state is None:
            return self._game_saves_not_found()
        coerced_id, row, effective, _detected = state
        if not effective:
            return {
                "success": False,
                "error": msg("tools.message.choose_saves_folder_first"),
                "error_code": "no_saves_folder",
            }
        try:
            with self._save_operation(coerced_id):
                info = backup_saves(
                    effective,
                    self._save_backups_root(),
                    coerced_id,
                    get_save_backup_keep(),
                    reason=BackupReason("manual", _row_version(row)),
                    title=_row_title(row),
                )
        except SaveOperationBusyError as exc:
            return {"success": False, "error": str(exc), "error_code": "busy"}
        except GameSavesError as exc:
            return {"success": False, "error": str(exc)}
        parts = [
            msg(
                "tools.message.backed_up_files",
                number=info.files,
                size=self._format_bytes(info.bytes),
            )
        ]
        if info.skipped_links:
            parts.append(msg("tools.message.skipped_links", number=info.skipped_links))
        return {
            "success": True,
            "message": msg_join(parts, "; "),
            "backup": info.name,
            "backups": self._saves_summary(coerced_id),
        }

    def _merge_into_game_saves(
        self,
        game_id: object,
        source: str,
        kind: Literal["import", "restore"] = "import",
        game_save_folder: str = "",
        source_note: str = "",
        backup_files: Sequence[str] | None = None,
    ) -> dict[str, object]:
        """Shared import/restore body.

        `game_save_folder` restores into the game's own RPG Maker save folder
        instead of the effective one.
        """
        from core.database import get_save_backup_keep
        from core.game_saves import (
            BackupReason,
            GameSavesError,
            game_backup_dir,
            import_saves,
        )

        state = self._saves_game_state(game_id)
        if state is None:
            return self._game_saves_not_found()
        coerced_id, row, effective, _detected = state
        target = game_save_folder or effective
        if not target:
            return {
                "success": False,
                "error": msg("tools.message.choose_saves_folder_first"),
                "error_code": "no_saves_folder",
            }
        elsewhere = bool(game_save_folder) and not _same_folder(target, effective)
        note_to_write = source_note or (_GAME_SAVE_SOURCE if elsewhere else "")

        def note_safety_backup(name: str) -> None:
            # The safety backup holds the game's save folder too. The note is
            # written before the first merge write, so a merge that fails
            # part way leaves a backup that restores into the right folder.
            backup_dir = game_backup_dir(self._save_backups_root(), coerced_id)
            _write_source_note(backup_dir, name, note_to_write)

        try:
            with self._save_operation(coerced_id, writes=True):
                info = import_saves(
                    source,
                    target,
                    self._save_backups_root(),
                    coerced_id,
                    get_save_backup_keep(),
                    backup_files=backup_files,
                    on_backup=note_safety_backup if note_to_write else None,
                    backup_reason=BackupReason(kind, _row_version(row)),
                    title=_row_title(row),
                )
        except GameSavesError as exc:
            return {"success": False, "error": str(exc)}
        number, size = info.files, self._format_bytes(info.bytes)
        if kind == "restore":
            done = (
                msg("tools.message.restored_files_own_folder", number=number, size=size)
                if elsewhere
                else msg("tools.message.restored_files", number=number, size=size)
            )
        else:
            done = (
                msg("tools.message.imported_files_own_folder", number=number, size=size)
                if elsewhere
                else msg("tools.message.imported_files", number=number, size=size)
            )
        parts = [done]
        if info.skipped_links:
            parts.append(msg("tools.message.skipped_links", number=info.skipped_links))
        message = msg_join(parts, "; ")
        if info.backup is not None:
            backed_up = msg(
                "tools.message.previous_saves_backed_up_as", name=info.backup.name
            )
            message = msg_join((message, backed_up), ". ")
        return {
            "success": True,
            "message": message,
            "backup": info.backup.name if info.backup else "",
            "backups": self._saves_summary(coerced_id),
        }

    def import_game_saves(
        self, game_id: object = None, source: object = ""
    ) -> dict[str, object]:
        """Merge a chosen folder into the game's saves folder."""
        if not isinstance(source, str) or not source.strip():
            return {
                "success": False,
                "error": msg("tools.message.choose_folder_to_import"),
            }
        return self._merge_into_game_saves(
            game_id, self._normalize_selected_path(source)
        )

    def restore_game_saves_backup(
        self, game_id: object = None, backup_name: object = ""
    ) -> dict[str, object]:
        """Import one of the game's backups, like Import with that source."""
        from core.game_saves import (
            GameSavesError,
            game_backup_dir,
            loose_save_files,
            resolve_backup,
        )
        from core.game_tools import ENGINE_RGSS, ENGINE_RPGM
        from core.rgss_saves import ALLOWED_RELATIVES

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None:
            return self._game_saves_not_found()
        name = str(backup_name or "")
        try:
            source = resolve_backup(self._save_backups_root(), coerced_id, name)
        except GameSavesError as exc:
            return {"success": False, "error": str(exc)}
        missing_folder_error: dict[str, object] = {
            "success": False,
            "error": (msg("tools.message.backup_came_from_games_own_save")),
        }
        game_save_folder = ""
        source_note = ""
        backup_files: list[str] | None = None
        backup_dir = game_backup_dir(self._save_backups_root(), coerced_id)
        recorded = _read_source_note(backup_dir, name)
        if recorded == _GAME_SAVE_SOURCE:
            context = self._rpgm_save_context(coerced_id)
            if isinstance(context, dict):
                if context.get("error_code") == "game_not_found":
                    return context
                return missing_folder_error
            if context[1] != ENGINE_RPGM:
                return missing_folder_error
            game_save_folder = os.path.join(context[2], "save")
            source_note = _GAME_SAVE_SOURCE
        elif recorded.startswith(_RGSS_SAVE_SOURCE_PREFIX):
            relative = recorded[len(_RGSS_SAVE_SOURCE_PREFIX) :]
            if relative in ALLOWED_RELATIVES:
                context = self._rpgm_save_context(coerced_id)
                if isinstance(context, dict):
                    if context.get("error_code") == "game_not_found":
                        return context
                    return missing_folder_error
                if context[1] != ENGINE_RGSS:
                    return missing_folder_error
                target = os.path.join(context[2], relative) if relative else context[2]
                if not os.path.isdir(target):
                    return missing_folder_error
                game_save_folder = target
                source_note = recorded
                if relative == "":
                    backup_files = [
                        os.path.basename(p) for p in loose_save_files(target)
                    ]
        return self._merge_into_game_saves(
            coerced_id,
            source,
            "restore",
            game_save_folder,
            source_note=source_note,
            backup_files=backup_files,
        )

    def _rpgm_save_context(
        self, game_id: object
    ) -> tuple[int, str, str, str, dict[str, object]] | dict[str, object]:
        """(id, engine, root_or_exe_folder, effective folder, row) or a failure payload."""
        from core.game_tools import (
            ENGINE_RGSS,
            ENGINE_RPGM,
            detect_engine,
            rpgm_data_root,
        )

        state = self._saves_game_state(game_id)
        if state is None:
            return self._game_saves_not_found()
        coerced_id, row, effective, _detected = state
        game = self._tool_game(coerced_id)
        if game is None:
            return self._game_saves_not_found()
        _id, folder, exe_path = game
        engine = detect_engine(folder, exe_path)
        if engine == ENGINE_RPGM:
            root = rpgm_data_root(folder)
            if root is not None:
                return coerced_id, ENGINE_RPGM, root, effective, row
        if engine == ENGINE_RGSS:
            return coerced_id, ENGINE_RGSS, folder, effective, row
        return {
            "success": False,
            "error": msg("tools.message.save_editor_only_works_with_rpg"),
            "error_code": "unsupported_engine",
        }

    @staticmethod
    def _rpgm_save_failure(exc: Exception) -> dict[str, object]:
        from core.rpgm_saves import RpgmSaveError

        code = exc.code if isinstance(exc, RpgmSaveError) else "error"
        return {"success": False, "error": str(exc), "error_code": code}

    def list_rpgm_saves(self, game_id: object = None) -> dict[str, object]:
        from core.game_tools import ENGINE_RGSS
        from core.rgss_saves import list_slots as list_rgss_slots
        from core.rpgm_saves import list_slots as list_rpgm_slots

        context = self._rpgm_save_context(game_id)
        if isinstance(context, dict):
            return context
        _id, engine, root, effective, _row = context
        try:
            slots = (
                list_rgss_slots(root, effective)
                if engine == ENGINE_RGSS
                else list_rpgm_slots(root, effective)
            )
        except OSError as exc:
            return {"success": False, "error": str(exc)}
        return {
            "success": True,
            "slots": [
                {
                    key: value
                    for key, value in slot.items()
                    if key not in ("folder", "relative")
                }
                for slot in slots
            ],
        }

    def load_rpgm_save(
        self, game_id: object = None, file: object = None
    ) -> dict[str, object]:
        from core.game_tools import ENGINE_RGSS
        from core.rgss_saves import (
            format_for_name as rgss_format_for_name,
            load_rgss_names,
            load_save as load_rgss_save,
            resolve_slot as resolve_rgss_slot,
        )
        from core.rpgm_saves import RpgmSaveError, load_names, load_save, resolve_slot

        context = self._rpgm_save_context(game_id)
        if isinstance(context, dict):
            return context
        _id, engine, root, effective, _row = context
        try:
            if engine == ENGINE_RGSS:
                path, _folder, _relative = resolve_rgss_slot(root, effective, file)
                fmt = rgss_format_for_name(os.path.basename(path))
                payload = load_rgss_save(path, load_rgss_names(root, fmt))
            else:
                path, _folder = resolve_slot(root, effective, file)
                payload = load_save(path, load_names(root))
        except RpgmSaveError as exc:
            return self._rpgm_save_failure(exc)
        except (OSError, RecursionError, MemoryError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("tools.message.could_not_read_save"),
            }
        return {"success": True, **payload}

    def write_rpgm_save(
        self,
        game_id: object = None,
        file: object = None,
        patches: object = None,
        size: object = None,
        mtime_ns: object = None,
        revision: object = None,
    ) -> dict[str, object]:
        from core.database import get_save_backup_keep
        from core.game_saves import (
            BackupReason,
            GameSavesError,
            backup_saves,
            loose_save_files,
        )
        from core.game_tools import ENGINE_RGSS
        from core.rgss_saves import (
            resolve_slot as resolve_rgss_slot,
            write_save as write_rgss_save,
        )
        from core.rpgm_saves import (
            BackupFailed,
            InvalidPatch,
            RpgmSaveError,
            load_names,
            resolve_slot,
            write_save,
        )

        context = self._rpgm_save_context(game_id)
        if isinstance(context, dict):
            return context
        coerced_id, engine, root, effective, row = context
        reason = BackupReason("save_edit", _row_version(row))
        stamp = (
            int(mtime_ns)
            if isinstance(mtime_ns, str) and mtime_ns.isdigit()
            else mtime_ns
        )
        if (
            not isinstance(patches, list)
            or not isinstance(size, int)
            or isinstance(size, bool)
            or not isinstance(stamp, int)
            or isinstance(stamp, bool)
        ):
            return self._rpgm_save_failure(
                InvalidPatch(msg("internal.saves.edit_request_not_valid"))
            )
        # The load's revision is required: without it a slot replaced with
        # the same size and mtime after it was opened would get stale edits.
        if not isinstance(revision, str) or _REVISION.fullmatch(revision) is None:
            return self._rpgm_save_failure(
                InvalidPatch(msg("tools.message.edit_request_has_no_save_revision"))
            )
        try:
            if engine == ENGINE_RGSS:
                path, folder, relative = resolve_rgss_slot(root, effective, file)
                with self._save_operation(coerced_id, writes=True):

                    def rgss_backup() -> str:
                        files_only = (
                            [os.path.basename(p) for p in loose_save_files(folder)]
                            if relative == ""
                            else None
                        )
                        try:
                            info = backup_saves(
                                folder,
                                self._save_backups_root(),
                                coerced_id,
                                get_save_backup_keep(),
                                files=files_only,
                                reason=reason,
                                title=_row_title(row),
                            )
                        except GameSavesError as exc:
                            raise BackupFailed(str(exc)) from exc
                        if relative is not None:
                            backup_dir = os.path.dirname(info.path)
                            try:
                                _write_source_note(
                                    backup_dir,
                                    info.name,
                                    f"{_RGSS_SAVE_SOURCE_PREFIX}{relative}",
                                )
                            except OSError as exc:
                                shutil.rmtree(info.path, ignore_errors=True)
                                raise BackupFailed(
                                    msg(
                                        "tools.message.backup_failed_could_not_record_folder",
                                        reason=exc,
                                    )
                                ) from exc
                        return info.name

                    backup_name = write_rgss_save(
                        path,
                        cast("list[object]", patches),
                        size,
                        stamp,
                        rgss_backup,
                        revision=revision,
                    )
            else:
                path, folder = resolve_slot(root, effective, file)
                with self._save_operation(coerced_id, writes=True):

                    def backup() -> str:
                        try:
                            info = backup_saves(
                                folder,
                                self._save_backups_root(),
                                coerced_id,
                                get_save_backup_keep(),
                                reason=reason,
                                title=_row_title(row),
                            )
                        except GameSavesError as exc:
                            raise BackupFailed(str(exc)) from exc
                        if not _same_folder(folder, effective):
                            # A restore must go back to this folder, not the
                            # effective one. Without the note it would not.
                            backup_dir = os.path.dirname(info.path)
                            try:
                                _write_source_note(
                                    backup_dir, info.name, _GAME_SAVE_SOURCE
                                )
                            except OSError as exc:
                                shutil.rmtree(info.path, ignore_errors=True)
                                raise BackupFailed(
                                    msg(
                                        "tools.message.backup_failed_could_not_record_folder",
                                        reason=exc,
                                    )
                                ) from exc
                        return info.name

                    backup_name = write_save(
                        path,
                        cast("list[object]", patches),
                        size,
                        stamp,
                        load_names(root),
                        backup,
                        revision=revision,
                    )
        except GameSavesError as exc:
            running = "Close the game" in str(exc)
            return {
                "success": False,
                "error": str(exc),
                "error_code": "game_running" if running else "busy",
            }
        except RpgmSaveError as exc:
            return self._rpgm_save_failure(exc)
        except (OSError, RecursionError, MemoryError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("tools.message.could_not_write_save"),
            }
        return {
            "success": True,
            "backup": backup_name,
            "message": msg(
                "tools.message.saved_previous_saves_backed_up", name=backup_name
            ),
            "backups": self._saves_summary(coerced_id),
        }

    def open_game_save_backup(
        self, game_id: object = None, backup_name: object = ""
    ) -> dict[str, object]:
        from core.game_saves import GameSavesError, resolve_backup

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None:
            return self._game_saves_not_found()
        try:
            path = resolve_backup(
                self._save_backups_root(), coerced_id, str(backup_name or "")
            )
        except GameSavesError as exc:
            return {"success": False, "error": str(exc)}
        return dict(self._open_path_with_system_handler(path))

    # ── The save backup folder ──

    def plan_save_backup_move(self, folder: object = "") -> dict[str, object]:
        """Number and size of the backups that a change to `folder` moves, or
        why the folder cannot be used. Changes nothing."""
        import sqlite3

        from core.save_backup_move import plan_move

        try:
            return plan_move(folder)
        except (OSError, sqlite3.Error) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("tools.message.could_not_check_folder"),
            }

    def start_save_backup_move(
        self, folder: object = "", without_moving: object = False
    ) -> dict[str, object]:
        """Use another save backup folder ("" is the default) and move the
        backups there; poll get_save_backup_move_status()."""
        import sqlite3

        from core import save_backup_folder as folders
        from core.save_backup_move import validate_folder

        try:
            clean, error = validate_folder(folder)
            available = folders.is_available(folders.current_root())
        except (OSError, sqlite3.Error) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("tools.message.could_not_check_folder"),
            }
        if error:
            return {"success": False, "error": error}
        if not available and without_moving is not True:
            return {
                "success": False,
                "error": msg("tools.message.unavailable_backups_cannot_be_moved"),
                "error_code": "folder_unavailable",
            }
        if available and without_moving is True:
            return {
                "success": False,
                "error": msg("tools.message.save_backup_folder_available_again"),
                "error_code": "folder_available",
            }
        with self._status_lock, self._saves_busy_lock:
            if self._saves_busy:
                return {
                    "success": False,
                    "error": msg("tools.message.save_backup_or_restore_running"),
                    "error_code": "busy",
                }
            if not self._save_backup_mover.reserve():
                return {
                    "success": False,
                    "error": folders.MSG_MOVING,
                    "error_code": "busy",
                }
        # A cleanup looks at `moving()` after it starts, so one side always
        # sees the other.
        if self._storage.current_task() == "cleanup":
            self._save_backup_mover.release()
            return {
                "success": False,
                "error": msg("tools.message.storage_cleanup_running"),
                "error_code": "busy",
            }
        self._save_backup_mover.start(clean, without_moving=without_moving is True)
        return {"success": True}

    def get_save_backup_move_status(self) -> dict[str, object]:
        import sqlite3

        from core import save_backup_folder as folders

        try:
            folder = folders.configured_folder()
            available = folders.is_available(folders.root_for_folder(folder))
        except sqlite3.Error as exc:
            return {
                "success": False,
                "error": str(exc) or msg("tools.message.could_not_read_folder"),
            }
        return {
            "success": True,
            **self._save_backup_mover.status(),
            "folder": folder,
            "available": available,
        }

    def cancel_save_backup_move(self) -> dict[str, object]:
        if self._save_backup_mover.cancel():
            return {"success": True}
        return {
            "success": False,
            "error": msg("tools.message.move_cannot_cancelled_now"),
        }

    def find_save_files(
        self,
        exe_path: str,
        title: str = "",
        engine: str = "",
        custom_prefix: str = "",
        proton_version: str = "",
    ) -> list[SaveLocation]:
        """
        Searches common save file locations for a game.
        Returns a list of {path, type, description, eligible} for each found location.
        """
        from core.game_saves import detect_save_locations

        _ = engine
        return detect_save_locations(
            exe_path,
            title,
            custom_prefix,
            proton_version,
            windows=is_windows(),
        )

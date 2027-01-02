# SPDX-License-Identifier: GPL-3.0-or-later
"""Library sync, JSON backup and import from other apps."""

from __future__ import annotations

import sys
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from typing import cast

from core.bridge_exposure import python_only
from core.app_version import APP_VERSION
from core.metadata_preferences import read_field_orders
from core.api_mixins.base import ApiBase
from core.i18n import file_type
from core.messages import msg


class SyncMixin(ApiBase):
    @contextmanager
    def _library_import_running(self) -> Generator[None]:
        """Count a running import or restore; the update restart waits for it."""
        token = object()
        with self._status_lock:
            self._library_imports_running.add(id(token))
        try:
            yield
        finally:
            with self._status_lock:
                self._library_imports_running.discard(id(token))

    def get_sync_status(self) -> dict[str, object]:
        return self.library_sync.status()

    def set_sync_folder(self, path: str) -> dict[str, object]:
        result = self.library_sync.set_folder(path)
        if result.get("success"):
            return self.library_sync.start_run()
        return result

    def _open_signin(
        self, result: dict[str, object], provider: str
    ) -> dict[str, object]:
        if result.get("success"):
            opened = self.open_in_browser(str(result["url"]), kind="account")
            if not opened.get("success"):
                self.library_sync.cancel_signin()
                return {
                    "success": False,
                    "error": msg("sync.message.could_not_open_sign", provider=provider),
                    "error_code": "browser_failed",
                }
        return result

    def connect_dropbox(self) -> dict[str, object]:
        return self._open_signin(self.library_sync.connect_dropbox(), "Dropbox")

    def connect_gdrive(self) -> dict[str, object]:
        return self._open_signin(self.library_sync.connect_gdrive(), "Google")

    @python_only
    def complete_dropbox_callback(self, code: str, state: str) -> dict[str, object]:
        result = self.library_sync.complete_dropbox(code, state)
        if result.get("success"):
            _ = self.library_sync.start_run()
        return result

    @python_only
    def complete_gdrive_callback(self, code: str, state: str) -> dict[str, object]:
        result = self.library_sync.complete_gdrive(code, state)
        if result.get("success"):
            _ = self.library_sync.start_run()
        return result

    def disconnect_sync(self) -> dict[str, object]:
        return self.library_sync.disconnect()

    def list_sync_snapshots(self) -> dict[str, object]:
        return self.library_sync.list_snapshots()

    def restore_sync_snapshot(self, name: str) -> dict[str, object]:
        before = read_field_orders()
        with self._library_import_running():
            result = self.library_sync.restore_snapshot(name)
        if result.get("success"):
            if read_field_orders() != before:
                self._field_orders_changed()
            else:
                self.source_resolver.enqueue(None)
            # Upload the restored library so other devices get it too.
            _ = self.library_sync.start_run()
        return result

    def sync_now(self) -> dict[str, object]:
        self.library_sync.covers.try_again()
        return self.library_sync.start_run()

    def get_own_covers_amount(self) -> dict[str, object]:
        """How many covers "Sync your own covers" would share, and their size."""
        return self.library_sync.own_covers_amount()

    def set_sync_own_covers(self, enabled: object) -> dict[str, object]:
        if not isinstance(enabled, bool):
            return {
                "success": False,
                "error": msg("internal.game_tools.enabled_must_boolean"),
            }
        return self.library_sync.set_own_covers(enabled)

    def pause_sync(self) -> dict[str, object]:
        return self.library_sync.pause()

    def resume_sync(self) -> dict[str, object]:
        return self.library_sync.resume()

    def resolve_sync_choice(self, choice: str) -> dict[str, object]:
        if choice not in ("use-remote", "use-local", "merge-once"):
            return {
                "success": False,
                "error": msg("internal.sync.choose_valid_library_option"),
                "error_code": "invalid_sync_choice",
            }
        if self.library_sync.status().get("state") != "needs_choice":
            return {
                "success": False,
                "error": msg("sync.message.no_library_choice_needed"),
                "error_code": "invalid_sync_choice",
            }
        return self.library_sync.start_run(choice)

    def set_sync_passphrase(self, passphrase: str | None) -> dict[str, object]:
        result = self.library_sync.set_passphrase(passphrase)
        if result.get("success"):
            return self.library_sync.start_run()
        return result

    def unlock_sync(self, passphrase: str) -> dict[str, object]:
        result = self.library_sync.unlock(passphrase)
        if result.get("success"):
            return self.library_sync.start_run()
        return result

    def _backup_error_payload(self, error: Exception) -> dict[str, object]:
        from core.library_backup import BackupValidationError

        if isinstance(error, BackupValidationError):
            return {
                "success": False,
                "error": str(error),
                "error_code": error.error_code,
            }
        return {"success": False, "error": str(error), "error_code": "backup_error"}

    def export_library_backup(
        self,
        options: Mapping[str, object] | None = None,
        destination_path: str = "",
        passphrase: str | None = None,
    ) -> dict[str, object]:
        from core.library_backup import write_library_backup

        try:
            payload = write_library_backup(
                destination_path,
                dict(options or {}),
                app_version=APP_VERSION,
                passphrase=passphrase,
            )
        except Exception as exc:
            return self._backup_error_payload(exc)

        return {"success": True, **payload}

    def inspect_library_backup(
        self, path: str, passphrase: str | None = None
    ) -> dict[str, object]:
        from core.library_backup import inspect_library_backup

        try:
            payload = inspect_library_backup(path, passphrase)
        except Exception as exc:
            return self._backup_error_payload(exc)

        return {"success": True, **payload}

    def import_library_backup(
        self,
        path: str,
        options: Mapping[str, object] | None = None,
        passphrase: str | None = None,
    ) -> dict[str, object]:
        import sqlite3

        from core.library_backup import import_library_backup

        before = read_field_orders()

        try:
            with self._library_import_running():
                payload = import_library_backup(path, dict(options or {}), passphrase)
        except sqlite3.IntegrityError as exc:
            return {
                "success": False,
                "error": msg(
                    "sync.message.import_could_not_applied_safely", reason=exc
                ),
                "error_code": "import_conflict",
            }
        except Exception as exc:
            return self._backup_error_payload(exc)

        imported_ids = [
            *cast(list[int], payload.get("created_ids", [])),
            *cast(list[int], payload.get("updated_ids", [])),
        ]
        if read_field_orders() != before:
            self._field_orders_changed()
        elif imported_ids:
            self.source_resolver.enqueue(imported_ids)
        self.cover_cache.wake()
        # Imported games can change which shortcuts Steam should show.
        self._schedule_steam_sync()
        return {"success": True, **payload}

    def detect_external_library(self, source: str) -> dict[str, object]:
        from core.external_import import locate_external_library
        from core.library_backup import BackupValidationError

        try:
            payload = locate_external_library(source)
        except BackupValidationError as exc:
            return self._backup_error_payload(exc)
        except Exception as exc:
            return self._backup_error_payload(exc)

        return {"success": True, **payload}

    def inspect_external_library(self, source: str, path: str) -> dict[str, object]:
        from core.library_backup import inspect_external_library

        try:
            payload = inspect_external_library(source, path)
        except Exception as exc:
            return self._backup_error_payload(exc)

        return {"success": True, **payload}

    def import_external_library(
        self,
        source: str,
        path: str,
        options: Mapping[str, object] | None = None,
    ) -> dict[str, object]:
        import sqlite3

        from core.library_backup import import_external_library

        try:
            with self._library_import_running():
                payload = import_external_library(source, path, dict(options or {}))
        except sqlite3.IntegrityError as exc:
            return {
                "success": False,
                "error": msg(
                    "sync.message.import_could_not_applied_safely", reason=exc
                ),
                "error_code": "import_conflict",
            }
        except Exception as exc:
            return self._backup_error_payload(exc)

        game_ids = [
            *cast(list[int], payload.get("created_ids", [])),
            *cast(list[int], payload.get("updated_ids", [])),
        ]
        if game_ids:
            self.source_resolver.enqueue(game_ids)
        checkable_ids = self._game_ids_with_version_source(game_ids) if game_ids else []
        if checkable_ids:
            check_result = self.check_all_updates(checkable_ids, skip_muted=True)
            if check_result.get("success"):
                payload["metadata_check"] = "started"
            else:
                payload["metadata_check"] = "busy"
        else:
            payload["metadata_check"] = "none"

        self._refresh_synced_library()
        return {"success": True, **payload}

    def start_f95_account_read(
        self, allow_network_once: object = False
    ) -> dict[str, object]:
        """Start reading the signed-in F95 Watched games and Bookmarks lists."""
        from core.network_policy import require_explicit_network_action

        if blocked := require_explicit_network_action(
            action=msg("sync.message.f95zone_account_read"),
            site="f95",
            allow_network_once=allow_network_once,
        ):
            return blocked
        return self.f95_account_reader.start(
            allow_network_once=allow_network_once is True
        )

    def get_f95_account_read_status(self) -> dict[str, object]:
        return self.f95_account_reader.status()

    def cancel_f95_account_read(self) -> dict[str, object]:
        return self.f95_account_reader.cancel()

    def import_f95_account_lists(self, read_id: str = "") -> dict[str, object]:
        """Apply the preview of read ``read_id``: add new games as wishlisted
        and tag every list game. Never reads F95 again."""
        import logging
        import sqlite3

        from core.f95_lists import ListReadResult, apply_import

        taken = self.f95_account_reader.take_result(str(read_id or ""))
        if not isinstance(taken, ListReadResult):
            return taken
        read_id = str(read_id or "")
        try:
            result = apply_import(taken.entries)
        except sqlite3.Error as exc:
            logging.getLogger("wlib.f95_lists").exception("F95 account import failed")
            # The transaction rolled back: keep the preview so Import can be retried.
            self.f95_account_reader.restore_result(read_id, taken)
            return {
                "success": False,
                "error": msg(
                    "add.dlsite.import_could_not_saved_and_library", reason=exc
                ),
                "error_code": "import_failed",
            }
        self.f95_account_reader.finish_import(read_id)
        added_ids = cast(list[int], result["added_ids"])
        metadata_check = "none"
        if added_ids:
            self.source_resolver.enqueue(added_ids)
            metadata_check = (
                "started"
                if self.check_all_updates(added_ids, skip_muted=True).get("success")
                else "busy"
            )
        self._refresh_synced_library()
        return {
            "success": True,
            "added": result["added"],
            "tagged": result["tagged"],
            "without_tags": result["without_tags"],
            "added_ids": added_ids,
            "metadata_check": metadata_check,
        }

    def _game_ids_with_version_source(self, game_ids: Sequence[int]) -> list[int]:
        from core.database import get_all_games
        from core.sources.identity import has_check_source

        wanted: set[int] = set()
        for raw_id in game_ids:
            try:
                wanted.add(int(str(raw_id)))
            except (TypeError, ValueError):
                continue
        checkable_ids: list[int] = []
        for game in get_all_games():
            game_id = game.get("id")
            if (
                isinstance(game_id, int)
                and game_id in wanted
                and has_check_source(game)
            ):
                checkable_ids.append(game_id)
        return checkable_ids

    def browse_external_library_file(self, source: str, start_path: str = "") -> str:
        from core.external_import import file_filters, normalize_source

        try:
            key = normalize_source(source)
        except Exception:
            return ""
        file_types = file_filters(key)
        if sys.platform.startswith("linux"):
            return self._browse_linux_dialog(
                "file", directory=start_path, file_types=file_types
            )
        return self._browse_qt_dialog(
            "file", directory=start_path, file_types=file_types
        )

    def browse_backup_file(self, start_path: str = "") -> str:
        """Opens a native file dialog to select a wLib JSON backup."""
        file_types = (
            file_type("backup.message.json_backups", "*.json"),
            file_type("common.file_type.all_files", "*.*"),
        )

        if sys.platform.startswith("linux"):
            return self._browse_linux_dialog(
                "file", directory=start_path, file_types=file_types
            )

        return self._browse_qt_dialog(
            "file", directory=start_path, file_types=file_types
        )

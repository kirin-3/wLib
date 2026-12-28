# SPDX-License-Identifier: GPL-3.0-or-later
"""File hosts, torrents, RPDL, download offers and archive installs."""

from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Callable, Mapping
from typing import Literal, cast

from core import database
from core.api_mixins.base import ApiBase, normalize_thread_url
from core.downloads.failures import with_hint
from core.downloads.queue import (
    BROWSER_KIND,
    READY,
    QueueError,
    QueueJob,
    is_mod_job,
    is_mod_source,
    job_part,
)
from core.i18n import file_type
from core.messages import msg


_NOT_FOUND = msg("downloads.message.download_not_found")


def _is_uninstalled(game: dict[str, object] | None) -> bool:
    return game is not None and not database.is_game_installed(game)


def _installs_another_part(game_id: int, source: Mapping[str, object]) -> bool:
    """Whether a download is for a part that the installed game does not have."""
    from core.game_parts import plan_part_install

    part = job_part(source)
    if not part or is_mod_source(source):
        return False
    game = database.get_game(game_id)
    if game is None or not str(game.get("exe_path") or "").strip():
        return False
    plan = plan_part_install(
        game,
        database.list_game_launch_targets(game_id),
        part,
        default_version=database.default_target_version(game),
    )
    return plan["mode"] != "update"


def _save_wishlist_download_version(job: QueueJob) -> None:
    if job.version.strip() and _is_uninstalled(database.get_game(job.game_id)):
        _ = database.update_game(job.game_id, {"latest_version": job.version})


def _network_gate(
    action: str, allow_network_once: object, site: str = ""
) -> tuple[dict[str, object] | None, bool]:
    """Check an explicit download action against the device's network policy.

    Returns `(blocked_payload, permit)`. `permit` is True only for a confirmed
    one-time operation under Local only; it never enables a disabled provider.
    """
    from core.network_policy import require_explicit_network_action
    from core.source_choices import local_only

    blocked = require_explicit_network_action(
        action=action, site=site, allow_network_once=allow_network_once
    )
    return blocked, blocked is None and allow_network_once is True and local_only()


class DownloadsMixin(ApiBase):
    def browse_archive_file(
        self, start_path: str = "", game_files: object = False
    ) -> str:
        """Opens a native file dialog to select a game archive (.zip/.7z/.rar/tar).

        `game_files` also lists single game files (installs, never mods).
        """
        from core.archive_formats import accepted_single_files

        archives = "*.zip;*.7z;*.rar;*.001;*.tar;*.tar.gz;*.tgz;*.tar.bz2;*.tbz2;*.tbz;*.tar.xz;*.txz"
        singles = ";".join(f"*{suffix}" for suffix in accepted_single_files())
        file_types = (
            file_type(
                "common.file_type.archives_and_game_files", f"{archives};{singles}"
            )
            if game_files is True
            else file_type("common.file_type.game_archives", archives),
            file_type("common.file_type.all_files", "*.*"),
        )

        if sys.platform.startswith("linux"):
            return self._browse_linux_dialog(
                "file", directory=start_path, file_types=file_types
            )

        return self._browse_qt_dialog(
            "file", directory=start_path, file_types=file_types
        )

    def list_library_folders(self) -> list[dict[str, object]]:
        from core.archive_install import library_folder_status
        from core.database import get_library_folders

        folders, default = get_library_folders()
        return [library_folder_status(path, path == default) for path in folders]

    def _part_name_problem(self, game_id: int, name: str, installed: object) -> str:
        """Why a new part cannot have this name, or ""."""
        from core.archive_install import part_names_problem
        from core.database import get_game, list_game_launch_targets

        return part_names_problem(
            get_game(game_id) or {},
            list_game_launch_targets(game_id),
            name,
            installed if isinstance(installed, str) else "",
        )

    def preview_install_destination(
        self, options: Mapping[str, object] | None = None
    ) -> dict[str, object]:
        """Recompute the install path without touching the filesystem."""
        from core.archive_install import (
            ArchiveInstallError,
            absolute_game_path,
            build_destination,
            can_keep_old_version,
            pattern_destination,
            preview_update_mismatched_mods,
        )
        from core.database import (
            DEFAULT_LIBRARY_FOLDER_PATTERN,
            get_game,
            get_game_launch_target,
            get_setting,
        )

        payload = dict(options or {})
        folder = str(
            payload.get("library_folder") or get_setting("library_folder") or ""
        )
        pattern = (
            get_setting("library_folder_pattern") or DEFAULT_LIBRARY_FOLDER_PATTERN
        )
        engine = str(payload.get("engine") or "").strip()
        title = str(payload.get("title") or "").strip()
        creator = str(payload.get("creator") or "")
        version = str(payload.get("version") or "")
        mode = payload.get("mode")
        raw_part = payload.get("part_name")
        part = raw_part.strip() if isinstance(raw_part, str) else ""
        destination = (
            build_destination(folder, pattern, creator, title, version or part, engine)
            if folder.strip() and title
            else ""
        )
        if mode in ("version", "part"):
            game_id = self._coerce_db_id(payload.get("game_id"))
            name = part if mode == "part" else payload.get("version_name")
            problem = ""
            if mode == "part" and game_id is not None:
                problem = self._part_name_problem(
                    game_id, part, payload.get("installed_part_name")
                )
            if (
                destination
                and game_id is not None
                and isinstance(name, str)
                and name.strip()
            ):
                try:
                    destination = pattern_destination(
                        folder,
                        pattern,
                        creator,
                        title,
                        version,
                        engine,
                        game_id=game_id,
                        mode=str(mode),
                        name=name,
                        part=part if mode == "part" else "",
                    )
                except (ArchiveInstallError, OSError) as exc:
                    return {
                        "success": False,
                        "error": str(exc),
                        "destination": "",
                        "engine_pending": False,
                    }
            else:
                destination = ""
            return {
                "destination": destination,
                "engine_pending": False,
                "can_keep_old_version": False,
                "mismatched_mods": [],
                "part_name_problem": problem,
            }
        game_id = self._coerce_db_id(payload.get("game_id"))
        target_id_raw = payload.get("target_id")
        target_id: int | None = None
        if target_id_raw is not None and target_id_raw != "":
            try:
                target_id = int(str(target_id_raw))
            except ValueError:
                target_id = None
        if destination and game_id is not None:
            # The folder of an update depends on the target it replaces.
            game = get_game(game_id) or {}
            target = get_game_launch_target(target_id) if target_id else None
            if target is not None and target["game_id"] != game_id:
                target = None
            destination = pattern_destination(
                folder,
                pattern,
                creator,
                title,
                version,
                engine,
                game_id=game_id,
                mode="update",
                name=part
                or str(
                    target["label"]
                    if target
                    else game.get("default_target_label") or ""
                ),
                part=part,
                replacing=absolute_game_path(
                    target["exe_path"] if target else game.get("exe_path")
                ),
            )
        old_folder = str(payload.get("old_folder") or "").strip()
        result: dict[str, object] = {
            "destination": destination,
            "engine_pending": "{engine}" in pattern and not engine,
        }
        if "old_folder" in payload:
            result["can_keep_old_version"] = can_keep_old_version(
                target_id, old_folder, destination
            )
        if "old_folder" in payload or payload.get("mode") == "update":
            result["mismatched_mods"] = preview_update_mismatched_mods(
                game_id, target_id, str(payload.get("version") or "")
            )
        return result

    def get_update_download_links(
        self, game_id: int, site: object = "", allow_network_once: object = False
    ) -> dict[str, object]:
        from core.network_policy import explicit_network_scope

        wanted = site if isinstance(site, str) else ""
        blocked, permit = _network_gate(
            msg("frame.network.action.download_link_check"), allow_network_once, wanted
        )
        if blocked is not None:
            return with_hint(blocked)
        if permit:
            with explicit_network_scope():
                return with_hint(self._update_downloads.get_links(game_id, wanted))
        return with_hint(self._update_downloads.get_links(game_id, wanted))

    def get_game_changelog(
        self,
        game_id: object,
        site: object,
        allow_network_once: object = False,
    ) -> dict[str, object]:
        """The changelog of the game's F95 or LC thread, read through the extension."""
        from core.network_policy import explicit_network_scope
        from core.sources.identity import uses_source
        from core.sources.tracking import effective_game

        wanted_id = self._coerce_db_id(game_id)
        if wanted_id is None:
            return {
                "success": False,
                "code": "invalid_game",
                "error": msg("internal.arguments.invalid_game_id_2"),
            }
        if site != "f95" and site != "lc":
            return {
                "success": False,
                "code": "invalid_site",
                "error": msg("downloads.message.changelog_only_available_for_f95zone"),
            }
        wanted_site: Literal["f95", "lc"] = "f95" if site == "f95" else "lc"
        game = effective_game(wanted_id)
        if not game:
            return {
                "success": False,
                "code": "not_found",
                "error": msg("common.message.game_not_found_3"),
            }
        if not uses_source(game, wanted_site, off=()):
            return {
                "success": False,
                "code": "no_thread",
                "error": msg("downloads.message.game_does_not_use_site"),
            }
        blocked, permit = _network_gate(
            msg("frame.network.action.changelog_read"), allow_network_once, wanted_site
        )
        if blocked is not None:
            return blocked
        if permit:
            with explicit_network_scope():
                return self._update_downloads.get_changelog(wanted_id, wanted_site)
        return self._update_downloads.get_changelog(wanted_id, wanted_site)

    def close_update_download_links(self, game_id: int) -> dict[str, object]:
        self._update_downloads.clear(game_id)
        return {"success": True}

    def start_update_download(
        self,
        game_id: int,
        link_id: str,
        replaces: object = None,
        allow_network_once: object = False,
    ) -> dict[str, object]:
        """Add the chosen mirror to the download queue (`replaces`: a failed job's id)."""
        from core.downloads.transfer import DownloadError

        if game_id in self.get_running_games():
            return {
                "success": False,
                "error": msg("downloads.message.close_game_before_downloading_update"),
            }
        blocked, permit = _network_gate(
            msg("frame.network.action.download"), allow_network_once
        )
        if blocked is not None:
            return with_hint(blocked)
        replaced = replaces if isinstance(replaces, str) and replaces else None
        try:
            job = self._update_downloads.start(
                game_id, link_id, replaced, allow_network_once=permit
            )
        except (DownloadError, QueueError) as exc:
            return with_hint({"success": False, "error": str(exc)})
        _save_wishlist_download_version(job)
        return {"success": True, "job_id": job.id}

    def start_mod_download(
        self,
        game_id: object,
        link_id: object,
        replaces: object = None,
        allow_network_once: object = False,
    ) -> dict[str, object]:
        """Add a mirror of a mod build to the queue (Mods tab, "Get mod from thread")."""
        from core.downloads.transfer import DownloadError

        wanted = self._coerce_db_id(game_id)
        if wanted is None or not isinstance(link_id, str):
            return {
                "success": False,
                "error": msg("downloads.message.choose_game_and_download_link"),
            }
        blocked, permit = _network_gate(
            msg("frame.network.action.mod_download"), allow_network_once
        )
        if blocked is not None:
            return with_hint(blocked)
        replaced = replaces if isinstance(replaces, str) and replaces else None
        try:
            job = self._update_downloads.start(
                wanted, link_id, replaced, mod=True, allow_network_once=permit
            )
        except (DownloadError, QueueError) as exc:
            return with_hint({"success": False, "error": str(exc)})
        return {"success": True, "job_id": job.id}

    def open_mod_download_in_browser(
        self, game_id: object, link_id: object, replaces: object = None
    ) -> dict[str, object]:
        """Open a mod mirror in the browser and add a mod browser row for the game."""
        from core.downloads.transfer import DownloadError

        wanted = self._coerce_db_id(game_id)
        if wanted is None or not isinstance(link_id, str):
            return {
                "success": False,
                "error": msg("downloads.message.choose_game_and_download_link"),
            }
        replaced = replaces if isinstance(replaces, str) and replaces else None
        try:
            response, job = self._update_downloads.open_browser(
                wanted, link_id, self.open_in_browser, replaced, mod=True
            )
        except (DownloadError, QueueError) as exc:
            return with_hint({"success": False, "error": str(exc)})
        if job is not None:
            response["job_id"] = job.id
        return with_hint(response)

    # --- download queue -----------------------------------------------------

    def _queue_job_id(self, job_id: object) -> str | None:
        if not isinstance(job_id, str) or self._download_queue.get(job_id) is None:
            return None
        return job_id

    def get_download_queue(self, include_history: object = False) -> dict[str, object]:
        """Every queued download, the queue summary and the seeding torrents."""
        from core.downloads.torrents import supervisor

        status = self._download_queue.status(include_history is True)
        uninstalled: dict[int, bool] = {}
        for job in cast(list[dict[str, object]], status["jobs"]):
            game_id = cast(int, job["game_id"])
            if game_id not in uninstalled:
                uninstalled[game_id] = _is_uninstalled(database.get_game(game_id))
            job["game_wishlisted"] = uninstalled[game_id]
            job["installs_part"] = _installs_another_part(
                game_id, cast(Mapping[str, object], job["source"])
            )
        seeding = [
            job
            for job in supervisor.status()
            if job.get("stage") == "done"
            and job.get("seed_state") == "seeding"
            # Local only stops sharing: a suspended torrent is not seeding.
            and job.get("seed_suspended") is not True
        ]
        return {"success": True, **status, "seeding": seeding}

    def reorder_downloads(self, job_ids: object = None) -> dict[str, object]:
        if not isinstance(job_ids, list) or not all(
            isinstance(item, str) for item in cast(list[object], job_ids)
        ):
            return {
                "success": False,
                "error": msg("internal.downloads.order_must_list_of_downloads"),
            }
        self._download_queue.reorder(cast(list[str], job_ids))
        return {"success": True}

    def start_download_now(
        self, job_id: object = None, allow_network_once: object = False
    ) -> dict[str, object]:
        from core.downloads.queue import QueueError

        wanted = self._queue_job_id(job_id)
        if wanted is None:
            return {"success": False, "error": _NOT_FOUND}
        blocked, permit = _network_gate(
            msg("frame.network.action.download"),
            allow_network_once,
            self._download_queue.job_site(wanted),
        )
        if blocked is not None:
            return blocked
        try:
            outcome = self._download_queue.start_now(wanted, allow_network_once=permit)
        except QueueError as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True, "outcome": outcome}

    def pause_download(self, job_id: object = None) -> dict[str, object]:
        wanted = self._queue_job_id(job_id)
        if wanted is None:
            return {"success": False, "error": _NOT_FOUND}
        if not self._download_queue.pause(wanted):
            return {
                "success": False,
                "error": msg("downloads.message.download_cannot_paused"),
            }
        return {"success": True}

    def resume_download(
        self, job_id: object = None, allow_network_once: object = False
    ) -> dict[str, object]:
        wanted = self._queue_job_id(job_id)
        if wanted is None:
            return {"success": False, "error": _NOT_FOUND}
        blocked, permit = _network_gate(
            msg("frame.network.action.download"),
            allow_network_once,
            self._download_queue.job_site(wanted),
        )
        if blocked is not None:
            return blocked
        if not self._download_queue.resume(wanted, allow_network_once=permit):
            return {
                "success": False,
                "error": msg("downloads.message.download_not_paused"),
            }
        return {"success": True}

    def pause_all_downloads(self) -> dict[str, object]:
        return {"success": True, "count": self._download_queue.pause_all()}

    def resume_all_downloads(
        self, allow_network_once: object = False
    ) -> dict[str, object]:
        blocked, permit = _network_gate(
            msg("frame.network.action.resume_of_all_paused_downloads"),
            allow_network_once,
        )
        if blocked is not None:
            return blocked
        return {
            "success": True,
            "count": self._download_queue.resume_all(allow_network_once=permit),
        }

    def retry_download(
        self, job_id: object = None, allow_network_once: object = False
    ) -> dict[str, object]:
        wanted = self._queue_job_id(job_id)
        if wanted is None:
            return {"success": False, "error": _NOT_FOUND}
        blocked, permit = _network_gate(
            msg("frame.network.action.download_retry"),
            allow_network_once,
            self._download_queue.job_site(wanted),
        )
        if blocked is not None:
            return blocked
        if not self._download_queue.retry(wanted, allow_network_once=permit):
            return {
                "success": False,
                "error": msg("downloads.message.download_has_not_failed"),
            }
        return {"success": True}

    def remove_download(self, job_id: object = None) -> dict[str, object]:
        wanted = self._queue_job_id(job_id)
        if wanted is None or not self._download_queue.remove(wanted):
            return {"success": False, "error": _NOT_FOUND}
        self._prune_unused_download_roots()
        return {"success": True}

    def get_download_roots_status(self) -> dict[str, object]:
        """Status of every known in-app download root (default, current, remembered)."""
        from core.downloads import roots as download_roots

        default_id = download_roots.root_identity(download_roots.default_root())
        current_id = download_roots.root_identity(download_roots.current_root())
        entries: list[dict[str, object]] = []
        for root in download_roots.known_roots():
            ident = download_roots.root_identity(root)
            is_default = ident == default_id
            is_current = ident == current_id
            available = download_roots.is_available(root)
            queued_jobs = self._download_queue.queued_job_count_for_root(root)
            entries.append(
                {
                    "path": str(root),
                    "available": available,
                    "current": is_current,
                    "queued_jobs": queued_jobs,
                    "forgettable": (not is_default)
                    and (not is_current)
                    and (not available),
                }
            )
        return {"success": True, "roots": entries}

    def forget_download_root(self, path: object = None) -> dict[str, object]:
        """Stop tracking a missing remembered download root and drop its queued jobs."""
        from pathlib import Path

        from core.downloads import roots as download_roots

        if not isinstance(path, str) or not path.strip():
            return {
                "success": False,
                "error": msg("downloads.message.choose_download_folder_to_forget"),
            }
        target = Path(path.strip())
        target_id = download_roots.root_identity(target)
        if download_roots.is_default_root(target):
            return {
                "success": False,
                "error": msg(
                    "downloads.message.default_download_folder_cannot_forgotten"
                ),
            }
        if target_id == download_roots.root_identity(download_roots.current_root()):
            return {
                "success": False,
                "error": msg("downloads.message.change_in_app_download_folder"),
            }
        remembered = next(
            (
                item
                for item in download_roots.remembered_roots()
                if download_roots.root_identity(item) == target_id
            ),
            None,
        )
        if remembered is None:
            return {
                "success": False,
                "error": msg("downloads.message.download_folder_not_remembered"),
            }
        if download_roots.is_available(remembered):
            return {
                "success": False,
                "error": msg(
                    "downloads.message.available_download_folder_cannot_forgotten"
                ),
            }
        _ = download_roots.forget(remembered)
        removed_jobs = self._download_queue.forget_root_jobs(remembered)
        return {"success": True, "removed_jobs": removed_jobs}

    def resume_downloads_now(self) -> dict[str, object]:
        """Let downloads run until the current hold (game or battery) ends."""
        if not self._download_queue.resume_now():
            return {
                "success": False,
                "error": msg("downloads.message.downloads_not_waiting"),
            }
        return {"success": True}

    def get_download_accounts(self) -> dict[str, object]:
        from core.downloads import accounts

        return {"success": True, **accounts.status()}

    def connect_pixeldrain_account(self, api_key: object = None) -> dict[str, object]:
        import sqlite3

        from core.downloads import accounts
        from core.downloads.transfer import DownloadError

        if not isinstance(api_key, str):
            return {
                "success": False,
                "error": msg("downloads.message.enter_valid_pixeldrain_api_key"),
            }
        try:
            username = accounts.connect_pixeldrain(api_key)
        except DownloadError as exc:
            return {"success": False, "error": str(exc)}
        except (OSError, sqlite3.Error) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("downloads.message.could_not_save_api_key"),
            }
        return {"success": True, "username": username}

    def disconnect_pixeldrain_account(self) -> dict[str, object]:
        import sqlite3

        from core.downloads import accounts

        try:
            accounts.disconnect_pixeldrain()
        except (OSError, sqlite3.Error) as exc:
            return {
                "success": False,
                "error": str(exc)
                or msg("settings.file_hosts.could_not_remove_the_api"),
            }
        return {"success": True}

    def connect_mega_account(
        self, email: object = None, password: object = None, code: object = None
    ) -> dict[str, object]:
        import sqlite3

        from core.downloads import accounts
        from core.downloads.transfer import DownloadError

        if not isinstance(email, str) or not isinstance(password, str):
            return {
                "success": False,
                "error": msg("downloads.message.enter_mega_email_and_password"),
            }
        try:
            connected = accounts.connect_mega(
                email, password, code if isinstance(code, str) else ""
            )
        except DownloadError as exc:
            return {
                "success": False,
                "error": str(exc),
                "needs_code": str(exc) == "MEGA requires your two-factor code",
            }
        except (OSError, sqlite3.Error) as exc:
            return {
                "success": False,
                "error": str(exc)
                or msg("downloads.message.could_not_save_mega_session"),
            }
        return {"success": True, "email": connected}

    def disconnect_mega_account(self) -> dict[str, object]:
        import sqlite3

        from core.downloads import accounts

        try:
            accounts.disconnect_mega()
        except (OSError, sqlite3.Error) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("settings.file_hosts.could_not_sign_out"),
            }
        return {"success": True}

    def connect_rpdl_account(
        self, username: object = None, password: object = None
    ) -> dict[str, object]:
        import sqlite3

        from core.downloads import accounts
        from core.downloads.transfer import DownloadError

        if not isinstance(username, str) or not isinstance(password, str):
            return {
                "success": False,
                "error": msg("downloads.message.enter_rpdl_username_and_password"),
            }
        try:
            name = accounts.connect_rpdl(username, password)
        except DownloadError as exc:
            return {"success": False, "error": str(exc)}
        except (OSError, sqlite3.Error) as exc:
            return {
                "success": False,
                "error": str(exc)
                or msg("downloads.message.could_not_save_rpdl_account"),
            }
        return {"success": True, "username": name}

    def disconnect_rpdl_account(self) -> dict[str, object]:
        import sqlite3

        from core.downloads import accounts

        try:
            accounts.disconnect_rpdl()
        except (OSError, sqlite3.Error) as exc:
            return {
                "success": False,
                "error": str(exc)
                or msg("settings.file_hosts.could_not_sign_out_of_rpdl"),
            }
        return {"success": True}

    def connect_dlsite_account(self) -> dict[str, object]:
        """Open the DLsite sign-in window, wait for it, check and store the session."""
        import sqlite3

        from core import dlsite_account

        try:
            result = dlsite_account.connect()
        except (OSError, sqlite3.Error) as exc:
            return {
                "success": False,
                "error": str(exc)
                or msg("settings.file_hosts.could_not_sign_in_to_dlsite"),
            }
        if result.get("success"):
            self._dlsite_session_changed()
        return result

    def disconnect_dlsite_account(self) -> dict[str, object]:
        """Forget the DLsite session and the cached purchases."""
        import sqlite3

        from core import dlsite_account

        # Forget finished reads too, so their previews can no longer be imported.
        self.dlsite_purchase_reader.reset()
        try:
            dlsite_account.disconnect()
        except (OSError, sqlite3.Error) as exc:
            return {
                "success": False,
                "error": str(exc)
                or msg("settings.file_hosts.could_not_sign_out_of_dlsite"),
            }
        self._dlsite_session_changed()
        return {"success": True}

    def find_rpdl_torrents(
        self,
        game_id: object = None,
        version: object = None,
        refresh: object = None,
        allow_network_once: object = False,
    ) -> dict[str, object]:
        """Search RPDL for a game and score the results; works without an account."""
        from contextlib import nullcontext

        from core.downloads import accounts, rpdl_match
        from core.downloads.hosts import rpdl
        from core.downloads.transfer import DownloadError
        from core.network_policy import explicit_network_scope

        coerced_id = self._coerce_db_id(game_id)
        game = database.get_game(coerced_id) if coerced_id is not None else None
        if not game:
            return {"success": False, "error": msg("common.message.game_not_found_3")}
        blocked, permit = _network_gate(
            msg("frame.network.action.rpdl_search"), allow_network_once
        )
        if blocked is not None:
            return blocked
        wanted = refresh is True
        try:
            with explicit_network_scope() if permit else nullcontext():
                found = rpdl_match.find(
                    lambda query: rpdl.search(query, refresh=wanted),
                    str(game.get("title") or ""),
                    str(game.get("developer") or ""),
                    version if isinstance(version, str) else None,
                )
        except rpdl.RpdlError as exc:
            return {"success": False, "error": str(exc), "error_code": exc.kind}
        except DownloadError as exc:
            return {"success": False, "error": str(exc)}
        signed_in = accounts.rpdl_connected()
        return {"success": True, "signed_in": signed_in, **found}

    def start_rpdl_download(
        self,
        game_id: object = None,
        torrent_id: object = None,
        version: object = None,
        replaces: object = None,
        allow_network_once: object = False,
    ) -> dict[str, object]:
        """Add an RPDL torrent to the download queue (`replaces`: a failed job's id)."""
        from core.downloads import credentials
        from core.downloads.hosts import rpdl
        from core.downloads.queue import QueueError
        from core.downloads.workers import TorrentContext

        coerced_id = self._coerce_db_id(game_id)
        game = database.get_game(coerced_id) if coerced_id is not None else None
        if coerced_id is None or not game:
            return {"success": False, "error": msg("common.message.game_not_found_3")}
        if (
            isinstance(torrent_id, bool)
            or not isinstance(torrent_id, int)
            or torrent_id <= 0
        ):
            return {
                "success": False,
                "error": msg("downloads.message.choose_torrent_first"),
            }
        if coerced_id in self.get_running_games():
            return {
                "success": False,
                "error": msg("downloads.message.close_game_before_downloading_update"),
            }
        if not (
            credentials.get(credentials.RPDL_TOKEN)
            or credentials.get(credentials.RPDL_USERNAME)
        ):
            return with_hint(
                {
                    "success": False,
                    "error": rpdl.SIGN_IN_MESSAGE,
                    "error_code": rpdl.KIND_SIGN_IN,
                }
            )
        blocked, permit = _network_gate(
            msg("frame.network.action.torrent_download"), allow_network_once
        )
        if blocked is not None:
            return with_hint(blocked)
        wanted_id = torrent_id

        def fetch() -> bytes:
            return self._fetch_checked_rpdl_torrent(wanted_id)

        try:
            job = self._download_queue.add(
                "torrent",
                coerced_id,
                str(game.get("title") or ""),
                version.strip() if isinstance(version, str) else "",
                {"rpdl_id": wanted_id},
                TorrentContext(fetch),
                replaces=replaces if isinstance(replaces, str) and replaces else None,
                allow_network_once=permit,
            )
        except QueueError as exc:
            return with_hint({"success": False, "error": str(exc)})
        _save_wishlist_download_version(job)
        return {"success": True, "job_id": job.id}

    def _export_rpdl_torrent(
        self,
        torrent_id: object,
        kind: str,
        export: Callable[[bytes], dict[str, object]],
        folder: str = "",
        allow_network_once: object = False,
    ) -> dict[str, object]:
        """Shared sign-in check, checked fetch and error mapping for the RPDL exports.

        Logs only the torrent id and the result kind: never the bytes, magnet or trackers.
        """
        import logging

        from core.downloads import credentials
        from core.downloads.hosts import rpdl
        from core.downloads.transfer import DownloadError

        from contextlib import nullcontext

        from core.network_policy import explicit_network_scope

        log = logging.getLogger("wlib.torrent_export")
        if (
            isinstance(torrent_id, bool)
            or not isinstance(torrent_id, int)
            or torrent_id <= 0
        ):
            return {
                "success": False,
                "error": msg("downloads.message.choose_torrent_first"),
            }
        if not (
            credentials.get(credentials.RPDL_TOKEN)
            or credentials.get(credentials.RPDL_USERNAME)
        ):
            return {
                "success": False,
                "error": rpdl.SIGN_IN_MESSAGE,
                "error_code": rpdl.KIND_SIGN_IN,
            }
        blocked, permit = _network_gate(
            msg("frame.network.action.rpdl_torrent_fetch"), allow_network_once
        )
        if blocked is not None:
            return blocked
        try:
            with explicit_network_scope() if permit else nullcontext():
                data = self._fetch_checked_rpdl_torrent(torrent_id)
            result = export(data)
        except rpdl.RpdlError as exc:
            log.info("RPDL torrent %s %s failed: %s", torrent_id, kind, exc.kind)
            return {"success": False, "error": str(exc), "error_code": exc.kind}
        except DownloadError as exc:
            log.info("RPDL torrent %s %s failed", torrent_id, kind)
            return {"success": False, "error": str(exc)}
        except ValueError:
            log.info("RPDL torrent %s %s failed: invalid torrent", torrent_id, kind)
            return {
                "success": False,
                "error": msg("updates.message.rpdl_sent_invalid_response"),
                "error_code": rpdl.KIND_INVALID,
            }
        except OSError as exc:
            log.info(
                "RPDL torrent %s %s failed: %s", torrent_id, kind, type(exc).__name__
            )
            return {
                "success": False,
                "error": msg(
                    "downloads.message.could_not_write_torrent_file",
                    folder=folder,
                    reason=exc.strerror or exc,
                ),
            }
        log.info("RPDL torrent %s %s done", torrent_id, kind)
        return result

    @staticmethod
    def _write_rpdl_torrent(
        folder: str, torrent_id: int, data: bytes
    ) -> dict[str, object]:
        from core.downloads.bencode import parse_torrent
        from core.downloads.torrent_export import safe_file_name, write_torrent

        name = safe_file_name(parse_torrent(data).name, f"rpdl-{torrent_id}")
        return {"success": True, "path": write_torrent(folder, name, data)}

    def save_rpdl_torrent(
        self,
        torrent_id: object = None,
        folder: object = None,
        allow_network_once: object = False,
    ) -> dict[str, object]:
        """Write the chosen RPDL torrent's `.torrent` file into a folder the user picked."""
        if (
            not isinstance(folder, str)
            or not os.path.isabs(folder)
            or not os.path.isdir(folder)
        ):
            return {
                "success": False,
                "error": msg("downloads.message.choose_existing_folder"),
            }
        wanted = cast(int, torrent_id)
        return self._export_rpdl_torrent(
            torrent_id,
            "save",
            lambda data: self._write_rpdl_torrent(folder, wanted, data),
            folder,
            allow_network_once,
        )

    def get_rpdl_magnet(
        self, torrent_id: object = None, allow_network_once: object = False
    ) -> dict[str, object]:
        """A magnet link for the chosen RPDL torrent. It holds the passkey: never log it."""
        from core.downloads.torrent_export import magnet_link

        return self._export_rpdl_torrent(
            torrent_id,
            "magnet",
            lambda data: {"success": True, "magnet": magnet_link(data)},
            allow_network_once=allow_network_once,
        )

    def send_rpdl_torrent_to_watch_folder(
        self, torrent_id: object = None, allow_network_once: object = False
    ) -> dict[str, object]:
        """Write the `.torrent` file into the watch folder. Never starts an in-app download."""
        from core.downloads import torrent_settings

        folder = torrent_settings.watch_folder()
        if not folder:
            return {
                "success": False,
                "error": msg("downloads.message.set_watch_folder_in_settings_first"),
            }
        if not os.path.isabs(folder) or not os.path.isdir(folder):
            return {
                "success": False,
                "error": msg("downloads.message.watch_folder_not_found", folder=folder),
            }
        if not os.access(folder, os.W_OK | os.X_OK):
            return {
                "success": False,
                "error": msg(
                    "downloads.message.cannot_write_to_watch_folder", folder=folder
                ),
            }
        wanted = cast(int, torrent_id)
        result = self._export_rpdl_torrent(
            torrent_id,
            "send",
            lambda data: self._write_rpdl_torrent(folder, wanted, data),
            folder,
            allow_network_once,
        )
        if result.get("success"):
            result["folder"] = folder
        return result

    def answer_seed_prompt(
        self, job_id: object = None, seed: object = None, remember: object = None
    ) -> dict[str, object]:
        from core.downloads.torrents import supervisor

        if not isinstance(job_id, str) or not isinstance(seed, bool):
            return {
                "success": False,
                "error": msg("downloads.message.choose_seed_or_dont_seed"),
            }
        if not supervisor.answer_seed(job_id, seed, remember is True):
            return {
                "success": False,
                "error": msg("downloads.message.question_already_answered"),
            }
        self._prune_unused_download_roots()
        return {"success": True}

    def stop_seeding(self, job_id: object = None) -> dict[str, object]:
        from core.downloads.torrents import supervisor

        if not isinstance(job_id, str) or not supervisor.stop_seeding(job_id):
            return {
                "success": False,
                "error": msg("downloads.message.torrent_not_seeding"),
            }
        self._prune_unused_download_roots()
        return {"success": True}

    def open_update_download_in_browser(
        self, game_id: object, link_id: object, replaces: object = None
    ) -> dict[str, object]:
        """Open the mirror in the browser; an uninstalled game also gets a browser row.

        `replaces` is the id of the download that "Choose another" started from.
        """
        from core.downloads.queue import QueueError
        from core.downloads.transfer import DownloadError

        wanted = self._coerce_db_id(game_id)
        if wanted is None or not isinstance(link_id, str):
            return {
                "success": False,
                "error": msg("downloads.message.choose_game_and_download_link"),
            }
        replaced = replaces if isinstance(replaces, str) and replaces else None
        try:
            response, job = self._update_downloads.open_browser(
                wanted, link_id, self.open_in_browser, replaced
            )
        except (DownloadError, QueueError) as exc:
            return with_hint({"success": False, "error": str(exc)})
        if job is not None:
            _save_wishlist_download_version(job)
            response["job_id"] = job.id
        if response.get("success"):
            response["changed_game_ids"] = [wanted]
        return with_hint(response)

    def _change_browser_row(
        self,
        job_id: str,
        change: Callable[[QueueJob, list[QueueJob]], dict[str, object]],
    ) -> dict[str, object]:
        def update(rows: list[QueueJob]) -> dict[str, dict[str, object]]:
            job = next((row for row in rows if row.id == job_id), None)
            if job is None:
                raise QueueError(_NOT_FOUND)
            if job.state == READY:
                raise QueueError(
                    msg("downloads.message.archive_already_ready_to_install")
                )
            return {job_id: change(job, rows)}

        try:
            _ = self._download_queue.refresh_browser_rows(update)
        except QueueError as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True}

    def answer_browser_download(
        self, job_id: object = None, choice: object = None
    ) -> dict[str, object]:
        from core.archive_install import (
            DownloadArchive,
            browser_archive_source,
            clear_browser_archive,
            read_download_archive,
        )

        if (
            not isinstance(job_id, str)
            or not isinstance(choice, str)
            or choice not in ("use", "reject")
        ):
            return {
                "success": False,
                "error": msg("downloads.message.choose_use_file_or_not_one_text"),
            }

        def answer(job: QueueJob, _rows: list[QueueJob]) -> dict[str, object]:
            source = job.source
            path, size, mtime = (
                source.get("asked_path"),
                source.get("asked_size"),
                source.get("asked_mtime"),
            )
            if (
                not isinstance(path, str)
                or not isinstance(size, int)
                or not isinstance(mtime, (int, float))
            ):
                raise QueueError(
                    msg("downloads.message.download_no_longer_asking_about_file")
                )
            asked = DownloadArchive(os.path.basename(path), path, size, mtime)
            if choice == "use":
                if read_download_archive(path) != asked:
                    raise QueueError(msg("downloads.message.file_changed_or_moved"))
                return browser_archive_source(source, asked)
            raw_rejected = source.get("rejected")
            rejected = (
                [
                    key
                    for key in cast(list[object], raw_rejected)
                    if isinstance(key, str) and key != asked.key
                ]
                if isinstance(raw_rejected, list)
                else []
            )
            return {
                **clear_browser_archive(source),
                "rejected": [asked.key, *rejected][:50],
            }

        return self._change_browser_row(job_id, answer)

    def choose_browser_download_file(self, job_id: object = None) -> dict[str, object]:
        from core.archive_install import (
            archive_format,
            browser_archive_source,
            read_download_archive,
            single_file_problem,
        )
        from core.downloads.roots import root_identity

        if not isinstance(job_id, str):
            return {"success": False, "error": _NOT_FOUND}
        job = self._download_queue.get(job_id)
        if job is None or job.kind != BROWSER_KIND or job.state == READY:
            return {
                "success": False,
                "error": msg("downloads.message.download_no_longer_waiting_for_file"),
            }
        mod = is_mod_job(job)
        path = self.browse_archive_file(
            str(database.get_setting("downloads_folder") or ""), not mod
        )
        if not path:
            return {"success": True, "cancelled": True}
        archive = read_download_archive(path)
        if archive is None:
            return {
                "success": False,
                "error": msg("downloads.message.choose_game_archive"),
            }
        if not archive_format(path):
            problem = (
                msg("downloads.message.choose_archive_for_mod")
                if mod
                else single_file_problem(path)
            )
            if problem:
                return {"success": False, "error": problem}

        def choose(job: QueueJob, rows: list[QueueJob]) -> dict[str, object]:
            identity = root_identity(path)
            if any(
                root_identity(other_path) == identity
                for row in rows
                if row.id != job.id
                for key in ("found_path", "asked_path")
                if isinstance(other_path := row.source.get(key), str) and other_path
            ):
                raise QueueError(
                    msg("downloads.message.another_browser_download_already_uses_file")
                )
            return browser_archive_source(job.source, archive)

        return self._change_browser_row(job_id, choose)

    def reopen_browser_download(self, job_id: object = None) -> dict[str, object]:
        from core.archive_install import clear_browser_archive
        from core.downloads import failures
        from core.downloads.transfer import DownloadError

        if not isinstance(job_id, str):
            return {"success": False, "error": _NOT_FOUND}
        job = self._download_queue.get(job_id)
        if job is None or job.kind != BROWSER_KIND or job.state == READY:
            return {
                "success": False,
                "error": msg("downloads.message.download_no_longer_waiting_for_file"),
            }
        try:
            response, password = self._update_downloads.reopen_browser(
                job, self.open_in_browser
            )
        except DownloadError as exc:
            error = str(exc)
            return {
                "success": False,
                "error": error,
                "error_code": failures.classify(error),
            }
        if not response.get("success"):
            return response
        now = time.time()

        def reopened(job: QueueJob, _rows: list[QueueJob]) -> dict[str, object]:
            source = clear_browser_archive(job.source)
            source["opened_at"] = now
            if password:
                source["archive_password"] = password
            else:
                _ = source.pop("archive_password", None)
            return source

        return self._change_browser_row(job_id, reopened)

    def inspect_archive(
        self,
        path: str,
        game_id: int | None = None,
        target_id: int | None = None,
        library_folder: str | None = None,
        part_name: object = None,
        part_current: object = None,
    ) -> dict[str, object]:
        """Read-only preview for the install-from-archive dialog.

        `part_name` and `part_current` come from the download. For a file that
        wLib did not download, the part is read from the file name.
        """
        from core.archive_install import (
            archive_format,
            archive_stem,
            can_keep_old_version,
            can_remove_old_folder,
            detect_archive_tool,
            old_install_root,
            pattern_destination,
            preview_update_mismatched_mods,
            replaced_install_root,
            single_file_name,
            single_file_problem,
        )
        from core.database import DEFAULT_LIBRARY_FOLDER_PATTERN, get_setting
        from core.game_scan import guess_title_and_version

        get_setting_fn = cast(Callable[[str], object | None], get_setting)

        from core.archive_install import in_torrent_area

        archive_path = os.path.expanduser((path or "").strip())
        if (
            archive_path
            and not os.path.lexists(archive_path)
            and in_torrent_area(archive_path)
        ):
            # A failed install can have kept this download in staging; put it
            # back first. Never while an install runs: it may hold that folder.
            with self._status_lock:
                install_running = bool(self._archive_install_status["running"])
            if not install_running:
                from core.archive_install import recover_moved_download
                from core.database import get_library_folders as _library_folders

                _ = recover_moved_download(
                    archive_path,
                    [
                        *([library_folder] if library_folder else []),
                        *_library_folders()[0],
                    ],
                )
        folder_source = bool(archive_path) and os.path.isdir(archive_path)
        file_source = False
        hints: list[str] = []
        entry_path = archive_path
        if folder_source:
            if not in_torrent_area(archive_path):
                return {
                    "success": False,
                    "error": msg(
                        "common.message.only_folders_downloaded_by_wlibs_torrent"
                    ),
                }
            guessed_title, guessed_version = guess_title_and_version(
                os.path.basename(archive_path.rstrip("/\\"))
            )
        else:
            if not archive_path or not os.path.isfile(archive_path):
                return {
                    "success": False,
                    "error": msg("common.message.archive_file_not_found"),
                }
            from core.archive_install import (
                ArchiveInstallError,
                check_volume_set,
                volume_set,
            )

            # Any part may be chosen; like the install, check the format of
            # the part that extraction opens.
            volumes = volume_set(archive_path)
            if volumes is not None:
                try:
                    check_volume_set(volumes)
                except ArchiveInstallError as exc:
                    return {
                        "success": False,
                        "error": str(exc),
                        "error_code": "parts_missing",
                    }
                entry_path = volumes.first
            if archive_format(entry_path) not in ("zip", "7z", "rar", "tar"):
                problem = single_file_problem(entry_path)
                if problem:
                    return {
                        "success": False,
                        "error": problem,
                        "error_code": "file_type",
                    }
                from core.single_file import source_hints

                file_source = True
                hints = source_hints(entry_path)

            guessed_title, guessed_version = guess_title_and_version(
                archive_stem(
                    single_file_name(archive_path) if file_source else archive_path
                )
            )

        from core.database import (
            default_target_version,
            find_open_update_trial_target,
            get_library_folders,
            get_previous_versions_keep,
            get_update_old_version,
            is_part_target,
            is_version_launch_target,
            list_game_launch_targets,
        )
        from core.downloads import roots as download_roots
        from core.downloads.torrents import supervisor as torrent_supervisor
        from core.game_files import plan_kept_versions_to_prune
        from core.game_parts import (
            file_part_is_current,
            part_in_file_name,
            part_is_outdated,
            plan_part_install,
        )
        from core.game_saves import is_within

        folders, default = get_library_folders()
        requested_folder = library_folder
        library_folder = library_folder or default
        pattern = str(
            get_setting_fn("library_folder_pattern") or DEFAULT_LIBRARY_FOLDER_PATTERN
        )

        title = guessed_title
        version = guessed_version
        creator = ""
        engine = ""
        old_folder = ""
        old_exe = ""
        old_title = old_version = latest_version = ""
        old_game: dict[str, object] = {}
        if game_id is not None:
            from core.database import get_all_games

            for game in get_all_games():
                try:
                    if int(str(game.get("id"))) != int(game_id):
                        continue
                except (TypeError, ValueError):
                    continue
                old_game = game
                old_exe = str(game.get("exe_path") or "").strip()
                if old_exe:
                    old_exe = os.path.abspath(os.path.expanduser(old_exe))
                if not title.strip():
                    title = str(game.get("title") or "")
                from core.sources.tracking import effective_game

                tracked = effective_game(int(game_id))
                latest = str((tracked or game).get("latest_version") or "").strip()
                latest_version = latest
                if latest:
                    version = latest
                creator = str(game.get("developer") or "")
                engine = str(game.get("engine") or "")
                old_title = str(game.get("title") or "")
                old_version = default_target_version(game)
                break
            if old_exe:
                old_folder = old_install_root(
                    old_exe,
                    old_game,
                    folders,
                    pattern,
                    [(creator, title)],
                    engine,
                    game_id,
                )

        targets = list_game_launch_targets(game_id) if game_id is not None else []
        chosen = None
        if target_id is not None:
            chosen = next((t for t in targets if t["id"] == target_id), None)
            if chosen is None:
                return {
                    "success": False,
                    "error": msg("common.message.launch_target_does_not_belong"),
                }
            if is_version_launch_target(chosen) and not is_part_target(chosen):
                return {
                    "success": False,
                    "error": msg(
                        "common.message.version_targets_cannot_replaced_by_update"
                    ),
                }
            old_exe = os.path.abspath(os.path.expanduser(str(chosen["exe_path"])))
            old_folder = (
                replaced_install_root(
                    chosen,
                    old_exe,
                    old_game,
                    folders,
                    pattern,
                    [(creator, title)],
                    engine,
                    game_id,
                )
                if is_part_target(chosen)
                else os.path.dirname(old_exe)
            )
        in_torrents = in_torrent_area(archive_path)
        browser_file = self._is_browser_archive(archive_path)
        downloaded_by_wlib = (
            download_roots.is_inside_known_area(archive_path, "staging")
            and not browser_file
        )
        # The file name says something only about a file the user chose.
        file_version = "" if downloaded_by_wlib or in_torrents else guessed_version
        part = part_name.strip() if isinstance(part_name, str) else ""
        current = part_current is True
        # A download from the picker says when it is a part. Without one, the
        # thread has a single growing build: "Ch.3" in its name is an update.
        if not part and old_game and not downloaded_by_wlib:
            names = [
                old_game.get("default_target_label"),
                *(t["label"] for t in targets),
            ]
            part = part_in_file_name(
                os.path.basename(archive_path.rstrip("/\\")),
                old_title,
                [str(name or "") for name in names],
            )
            current = bool(part) and file_part_is_current(
                part, latest_version, guessed_version
            )
        part_plan = plan_part_install(
            old_game,
            targets,
            part,
            current=current and not part_is_outdated(part, latest_version),
            installed=bool(str(old_game.get("exe_path") or "").strip()),
            default_version=default_target_version(old_game),
        )
        if part and not current:
            # The thread's version belongs to its current part.
            version = file_version
        if not requested_folder:
            matches = [
                p
                for p in folders
                if old_folder and is_within(old_folder, os.path.expanduser(p))
            ]
            library_folder = max(
                matches,
                key=lambda p: len(os.path.realpath(os.path.expanduser(p))),
                default=default,
            )
        own_targets: list[dict[str, str]] = []
        if target_id is not None and game_id is not None:
            from core.database import get_game

            row = get_game(game_id)
            own_targets = (
                [
                    {
                        "label": str(row.get("default_target_label") or "").strip()
                        or msg("common.version.default_unnamed"),
                        "exe_path": str(row.get("exe_path") or ""),
                    }
                ]
                if row
                else []
            )
        own_targets.extend(
            {"label": t["label"], "exe_path": t["exe_path"]}
            for t in targets
            if t["id"] != target_id
        )
        own_inside = [
            t["label"]
            for t in own_targets
            if t["exe_path"]
            and old_folder
            and is_within(os.path.expanduser(str(t["exe_path"])), old_folder)
        ]
        tool_error: str | None = None
        if not folder_source and not file_source:
            _tool, tool_error = detect_archive_tool(
                entry_path, library_folder=os.path.expanduser(library_folder)
            )
        destination = ""
        if library_folder.strip() and title.strip():
            destination = pattern_destination(
                library_folder,
                pattern,
                creator,
                title,
                version,
                engine,
                game_id=game_id,
                mode="update",
                name=part
                or str(
                    chosen["label"]
                    if chosen
                    else old_game.get("default_target_label") or ""
                ),
                part=part,
                replacing=old_exe,
            )

        guard: dict[str, object] = {"removable": False, "reason": ""}
        if old_folder:
            from core.archive_install import other_game_paths
            from core.install_prefixes import own_wine_prefixes

            downloads_folder = str(get_setting_fn("downloads_folder") or "")
            guard = can_remove_old_folder(
                old_folder,
                destination,
                folders,
                downloads_folder,
                other_game_paths(int(game_id) if game_id is not None else None),
                old_exe,
                own_wine_prefixes(old_game),
            )

        if downloaded_by_wlib:
            self._update_downloads.manager.mark_open(archive_path)
        if in_torrents:
            torrent_supervisor.mark_open(archive_path)
        outside_library_folders = bool(old_folder) and not any(
            is_within(old_folder, os.path.expanduser(p)) for p in folders
        )
        suggested_library_folder = ""
        if outside_library_folders:
            from core.archive_install import suggest_library_folder

            suggested_library_folder = suggest_library_folder(
                old_exe,
                pattern,
                creator,
                old_title or title,
                old_version,
                engine,
                str(get_setting_fn("downloads_folder") or ""),
            )
        can_keep = can_keep_old_version(target_id, old_folder, destination)
        mismatched_mods = preview_update_mismatched_mods(
            int(game_id) if game_id is not None else None, target_id, version
        )
        open_trial_target = (
            find_open_update_trial_target(old_exe, targets)
            if game_id is not None and target_id is None
            else None
        )
        prune_versions = (
            plan_kept_versions_to_prune(
                targets,
                get_previous_versions_keep(),
                adding=1,
                open_trial_target_id=(
                    open_trial_target["id"] if open_trial_target is not None else None
                ),
            )
            if game_id is not None and target_id is None
            else []
        )
        return {
            "success": True,
            "source_kind": "folder"
            if folder_source
            else "file"
            if file_source
            else "archive",
            "source_hints": hints,
            "outside_library_folders": outside_library_folders,
            "suggested_library_folder": suggested_library_folder,
            "torrent_source": in_torrents,
            "torrent_seeding": in_torrents
            and torrent_supervisor.is_seeding_path(archive_path),
            "downloaded_by_wlib": downloaded_by_wlib,
            "browser_file": browser_file,
            "title": title,
            "version": version,
            "creator": creator,
            "engine": engine,
            "engine_pending": "{engine}" in pattern and not engine.strip(),
            "destination": destination,
            "tool_error": tool_error or "",
            "old_folder": old_folder,
            "library_folder": library_folder,
            "own_targets_inside": own_inside,
            "removable": guard.get("removable", False),
            "remove_reason": guard.get("reason", ""),
            "can_keep_old_version": can_keep,
            "old_version_default": get_update_old_version(),
            "prune_versions": prune_versions,
            "mismatched_mods": mismatched_mods,
            "file_version": file_version,
            "latest_version": latest_version,
            "part_name": part,
            "part_current": current,
            "part_plan": dict(part_plan),
        }

    def get_added_game_files(
        self, game_id: object = None, target_id: object = None
    ) -> dict[str, object]:
        """Files the user added to the folder that an update replaces; read only."""
        import sqlite3

        from core.added_files import check_added_files
        from core.archive_install import ArchiveInstallError, find_replaced_install

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None:
            return {"success": False, "error": msg("common.message.game_not_found_3")}
        coerced_target = self._coerce_db_id(target_id)
        if target_id is not None and coerced_target is None:
            return {
                "success": False,
                "error": msg("internal.downloads.invalid_launch_target_id"),
            }
        try:
            install = find_replaced_install(coerced_id, coerced_target)
            return {"success": True, **check_added_files(install)}
        except (ArchiveInstallError, OSError, sqlite3.Error) as exc:
            return {"success": False, "error": str(exc)}

    def release_download_archive(self, path: str) -> dict[str, object]:
        from core.downloads.torrents import supervisor as torrent_supervisor

        self._update_downloads.manager.release(path)
        torrent_supervisor.release(path)
        return {"success": True}

    def _is_browser_archive(self, path: str) -> bool:
        return hasattr(
            self, "_download_queue"
        ) and self._download_queue.owns_browser_archive(path)

    def get_archive_install_status(self) -> dict[str, object]:
        with self._status_lock:
            return dict(self._archive_install_status)

    # Stages with a known share of the bytes done, while `total` is known.
    _MEASURED_INSTALL_STAGES: frozenset[str] = frozenset({"extracting", "copying"})

    # Stages before the library changes; the install can still be cancelled.
    _CANCELLABLE_INSTALL_STAGES: frozenset[str] = frozenset(
        {
            "starting",
            "preparing",
            "extracting",
            "copying",
            "fixing permissions",  # i18n-ignore: steps of an install, as core/archive_install.py names them
            # The mods go back on if the update stops here.
            "turning mods off",  # i18n-ignore: steps of an install, as core/archive_install.py names them
            "looking for added files",  # i18n-ignore: steps of an install, as core/archive_install.py names them
            "carrying saves",  # i18n-ignore: steps of an install, as core/archive_install.py names them
        }
    )

    def _set_archive_install_status(
        self,
        *,
        running: bool,
        stage: str = "",
        done: int | None = None,
        total: int | None = None,
    ) -> None:
        """Update the polled status; bytes left out keep their last value."""
        with self._status_lock:
            if not running:
                self._archive_install_game_id: int | None = None
            previous = self._archive_install_status
            if (
                running
                and self._archive_install_cancel.is_set()
                and stage in self._CANCELLABLE_INSTALL_STAGES
            ):
                stage = msg("add.progress.cancelling")
            self._archive_install_status: dict[str, object] = {
                "running": running,
                "stage": stage,
                "done": previous.get("done", 0) if done is None else done,
                "total": previous.get("total", 0) if total is None else total,
                "measured": stage in self._MEASURED_INSTALL_STAGES,
                "cancellable": running
                and stage in self._CANCELLABLE_INSTALL_STAGES
                and not self._archive_install_cancel.is_set(),
            }

    def cancel_archive_install(self) -> dict[str, object]:
        """Stop the running install if the new version has not moved yet."""
        with self._status_lock:
            status = self._archive_install_status
            if not status.get("running"):
                return {
                    "success": False,
                    "error": msg("downloads.message.no_install_running"),
                    "error_code": "not_running",
                }
            if not status.get("cancellable"):
                return {
                    "success": False,
                    "error": msg(
                        "downloads.message.new_version_already_moved_into_place"
                    ),
                    "error_code": "not_cancellable",
                }
            self._archive_install_cancel.set()
            self._archive_install_status = {
                **status,
                "cancellable": False,
                "measured": False,
                "stage": msg("add.progress.cancelling"),
            }
        return {"success": True}

    def install_archive(
        self, options: Mapping[str, object] | None = None
    ) -> dict[str, object]:
        """Blocking install from an archive; the dialog polls status meanwhile."""
        import sqlite3

        from core import lewdcorner

        from core.archive_install import (
            ArchiveInstallError,
            ArchivePasswordRequired,
            ArchivePasswordWrong,
            InstallCancelled,
            NoLauncherChosenError,
            archive_stem,
        )
        from core.archive_install import install_archive as run_install
        from core.database import (
            DEFAULT_LIBRARY_FOLDER_PATTERN,
            find_game_by_f95_url,
            find_game_by_lc_url,
            get_setting,
        )

        payload = dict(options or {})
        archive_path = os.path.expanduser(
            str(payload.get("archive_path") or payload.get("archive") or "").strip()
        )
        requested_kind = payload.get("source_kind")
        source_kind = (
            requested_kind if requested_kind in ("folder", "file") else "archive"
        )
        mode = payload.get("mode")
        # Another version or part leaves the game's own details alone.
        adding = mode in ("version", "part")
        version_name = payload.get("version_name", "")
        expected_destination = payload.get("expected_destination", "")
        if not isinstance(expected_destination, str):
            return {
                "success": False,
                "error": msg("internal.downloads.invalid_destination_preview"),
            }
        if (mode is not None and not isinstance(mode, str)) or not isinstance(
            version_name, str
        ):
            return {
                "success": False,
                "error": msg("internal.downloads.invalid_install_mode_or_version_name"),
            }
        part_name = payload.get("part_name", "")
        installed_part = payload.get("installed_part_name", "")
        if not isinstance(part_name, str) or not isinstance(installed_part, str):
            return {
                "success": False,
                "error": msg("internal.downloads.invalid_part_name"),
            }
        raw_password = payload.get("archive_password")
        archive_password = (
            raw_password
            if source_kind == "archive" and isinstance(raw_password, str)
            else ""
        )
        from core.archive_install import in_torrent_area
        from core.downloads.torrents import supervisor as torrent_supervisor

        torrent_source = bool(archive_path) and in_torrent_area(archive_path)
        self._update_downloads.manager.release(archive_path)
        if torrent_source:
            # Held for the whole install, so seeding ending now cannot delete the files.
            torrent_supervisor.mark_open(archive_path)
        game_id_raw = payload.get("game_id", payload.get("gameId"))
        game_id: int | None = None
        if game_id_raw not in (None, ""):
            game_id = self._coerce_db_id(game_id_raw)
            if game_id is None:
                return {
                    "success": False,
                    "error": msg("internal.downloads.invalid_game_id"),
                }

        if game_id is not None and game_id in self.get_running_games():
            return {
                "success": False,
                "error": msg("downloads.message.close_game_before_installing_update"),
                "error_code": "game_running",
            }

        get_setting_fn = cast(Callable[[str], object | None], get_setting)
        from core.database import find_games_by_links

        # Share normal-add validation without changing the bridge's API surface.
        from core.api_mixins.library import (
            _SiteLinkError,  # pyright: ignore[reportPrivateUsage]
            _checked_site_tags,  # pyright: ignore[reportPrivateUsage]
            _cleared_add_fields,  # pyright: ignore[reportPrivateUsage]
            _keep_cleared_fields,  # pyright: ignore[reportPrivateUsage]
            _checked_collections,  # pyright: ignore[reportPrivateUsage]
            _existing_site_links,  # pyright: ignore[reportPrivateUsage]
            _manual_site_links,  # pyright: ignore[reportPrivateUsage]
        )

        from core.personal_bookmarks import (
            PersonalBookmark,
            PersonalBookmarkError,
            validate_personal_bookmarks,
        )

        validated_bookmarks: list[PersonalBookmark] | None = None
        if game_id is None and payload.get("personal_bookmarks") is not None:
            try:
                validated_bookmarks = validate_personal_bookmarks(
                    payload.get("personal_bookmarks")
                )
            except PersonalBookmarkError as exc:
                return {"success": False, "error": str(exc), "error_code": exc.code}

        f95_url = normalize_thread_url(
            str(payload.get("f95_url") or payload.get("url") or "")
        )
        try:
            lc_url = lewdcorner.validated_thread_url(payload.get("lc_url"))
            entered_threads, manual_links = _manual_site_links(
                payload.get("links"), f95_url, lc_url
            )
            f95_url = entered_threads.get("f95_url", f95_url)
            lc_url = entered_threads.get("lc_url", lc_url)
        except _SiteLinkError as exc:
            return {"success": False, "error": str(exc), "error_code": exc.code}
        except ValueError as exc:
            return {"success": False, "error": str(exc)}

        incoming_links = [*_existing_site_links(payload.get("links")), *manual_links]
        linked_ids = [
            value
            for value in find_games_by_links(
                incoming_links, f95_url=f95_url, lc_url=lc_url
            )
            if value != game_id
        ]
        if linked_ids:
            return {
                "success": False,
                "error": msg("downloads.message.game_with_store_links_already"),
                "error_code": "duplicate_url",
                "game_id": linked_ids[0],
            }
        if f95_url:
            existing = find_game_by_f95_url(f95_url, exclude_id=game_id)
            if existing is not None:
                return {
                    "success": False,
                    "error": msg("downloads.message.thread_url_already_in_library"),
                    "error_code": "duplicate_url",
                    "game_id": existing.get("id"),
                }

        if lc_url and (existing := find_game_by_lc_url(lc_url, exclude_id=game_id)):
            return {
                "success": False,
                "error": msg("downloads.message.lewdcorner_thread_already_in_library"),
                "error_code": "duplicate_url",
                "game_id": existing["id"],
            }
        lc_dismissed = str(payload.get("lc_dismissed") or "")
        # A draft choice belongs only to a new game. Never overwrite the
        # ownership of an existing target with the draft's default.
        raw_ownership = payload.get("ownership") if game_id is None else None
        ownership = database.parse_ownership(raw_ownership)
        if raw_ownership is not None and not ownership:
            return {
                "success": False,
                "error": msg(
                    "internal.arguments.ownership_must_owned_wishlist_or_unknown"
                ),
                "error_code": "invalid_ownership",
            }
        site_tags, problem = _checked_site_tags(
            payload.get("site_tags") if game_id is None else None
        )
        if problem:
            return problem
        cleared = _cleared_add_fields(
            payload.get("cleared_fields") if game_id is None else None
        )
        if cleared is None:
            return {
                "success": False,
                "error": msg("internal.arguments.cleared_fields_not_valid"),
                "error_code": "invalid_cleared_fields",
            }
        # The same goes for the collections of an existing game.
        collections, problem = _checked_collections(
            payload.get("collections") if game_id is None else None
        )
        if problem:
            return problem

        title = str(payload.get("title") or "").strip()
        version = str(payload.get("version") or "").strip()
        creator = str(payload.get("creator") or payload.get("developer") or "").strip()
        engine = str(payload.get("engine") or "").strip()
        from core.database import get_library_folders

        folders, default = get_library_folders()
        library_folder = str(payload.get("library_folder") or "").strip() or default
        if not library_folder:
            return {
                "success": False,
                "error": msg("common.message.choose_library_folder_first"),
            }
        if not any(
            os.path.realpath(os.path.expanduser(p))
            == os.path.realpath(os.path.expanduser(library_folder))
            for p in folders
        ):
            return {
                "success": False,
                "error": msg("downloads.message.choose_listed_library_folder"),
            }
        target_id_raw = payload.get("target_id")
        try:
            target_id = int(str(target_id_raw)) if target_id_raw is not None else None
        except ValueError:
            return {
                "success": False,
                "error": msg("internal.downloads.invalid_launch_target_id"),
            }
        pattern = str(
            payload.get("pattern")
            if "pattern" in payload
            else (
                get_setting_fn("library_folder_pattern")
                or DEFAULT_LIBRARY_FOLDER_PATTERN
            )
        )
        remove_old_raw = payload.get("remove_old", payload.get("removeOld", True))
        remove_old = (
            remove_old_raw is True or str(remove_old_raw).strip().lower() == "true"
        )
        old_version_raw = payload.get("old_version", payload.get("oldVersion"))
        old_version_choice: str | None = (
            str(old_version_raw).strip()
            if old_version_raw is not None and str(old_version_raw).strip() != ""
            else None
        )
        delete_raw = payload.get("delete_archive", payload.get("deleteArchive", False))
        delete_archive = (
            delete_raw is True or str(delete_raw).strip().lower() == "true"
        ) and not self._is_browser_archive(archive_path)

        # Fill title/version guesses when the dialog sent only the archive path.
        if (not title or not version) and archive_path:
            from core.game_scan import guess_title_and_version as _guess

            guessed_title, guessed_version = _guess(archive_stem(archive_path))
            title = title or guessed_title
            if not adding and not part_name.strip():
                version = version or guessed_version

        # One install at a time: each install starts by deleting leftover
        # .wlib-staging-* folders, which would include a running install's.
        with self._status_lock:
            if self._archive_install_status["running"]:
                return {
                    "success": False,
                    "error": msg("downloads.message.another_archive_install_running"),
                    "error_code": "install_running",
                }
            if game_id is not None:
                if game_id in self.launcher.get_running_games():
                    return {
                        "success": False,
                        "error": msg(
                            "downloads.message.close_game_before_installing_update"
                        ),
                        "error_code": "game_running",
                    }
                busy = self._game_busy_reason(game_id)
                if busy:
                    return {"success": False, "error": busy, "error_code": "game_busy"}
            self._archive_install_game_id = game_id
            self._archive_install_cancel.clear()
            self._archive_install_status = {
                "running": True,
                "stage": msg("add.progress.starting"),
                "done": 0,
                "total": 0,
                "cancellable": True,
            }

        def _on_stage(stage: str) -> None:
            self._set_archive_install_status(running=True, stage=stage)

        def _on_bytes(done: int, total: int) -> None:
            with self._status_lock:
                if self._archive_install_status.get("running"):
                    self._archive_install_status = {
                        **self._archive_install_status,
                        "done": done,
                        "total": total,
                    }

        try:
            result = run_install(
                archive_path,
                library_folder=library_folder,
                pattern=pattern,
                title=title,
                version=version,
                creator=creator,
                engine=engine,
                cover_image=str(payload.get("cover_image") or ""),
                tags=self._normalize_tags_csv(payload.get("tags")),
                rating=str(payload.get("rating") or ""),
                lc_url=lc_url,
                ownership=ownership,
                collections=collections,
                site_tags=site_tags if "tags" not in cleared else [],
                lc_dismissed=lc_dismissed
                if lc_dismissed.isascii() and lc_dismissed.isdigit()
                else "",
                screenshots=lewdcorner.page_screenshots(payload.get("screenshots"))
                if lc_url
                else [],
                game_id=game_id,
                target_id=target_id,
                mode=mode,
                version_name=version_name,
                expected_destination=expected_destination,
                part=part_name,
                part_current=payload.get("part_current") is True,
                make_default=payload.get("make_default") is True,
                installed_part=installed_part,
                remove_old=remove_old,
                old_version=old_version_choice,
                delete_archive=delete_archive,
                progress_cb=_on_stage,
                bytes_cb=_on_bytes,
                cancel=self._archive_install_cancel,
                source_kind=source_kind,
                exe_relpath=str(payload.get("exe_relpath") or ""),
                password=archive_password,
                keep_added_files=payload.get("keep_added_files") is not False,
            )
        except InstallCancelled as exc:
            self._set_archive_install_status(
                running=False, stage=msg("add.progress.cancelled")
            )
            return {
                "success": False,
                "error": str(exc),
                "error_code": "install_cancelled",
            }
        except NoLauncherChosenError as exc:
            self._set_archive_install_status(
                running=False, stage=msg("add.progress.failed")
            )
            return {
                "success": False,
                "error": str(exc),
                "error_code": "no_launcher_chosen",
                "launch_candidates": exc.candidates,
            }
        except (ArchivePasswordRequired, ArchivePasswordWrong) as exc:
            self._set_archive_install_status(
                running=False, stage=msg("add.progress.failed")
            )
            return {
                "success": False,
                "error": str(exc),
                "error_code": exc.error_code,
            }
        except ArchiveInstallError as exc:
            self._set_archive_install_status(
                running=False, stage=msg("add.progress.failed")
            )
            return {"success": False, "error": str(exc)}
        except sqlite3.IntegrityError:
            self._set_archive_install_status(
                running=False, stage=msg("add.progress.failed")
            )
            return {
                "success": False,
                "error": msg("add.message.game_with_url_already_in_library"),
                "error_code": "duplicate_url",
            }
        except Exception as exc:
            self._set_archive_install_status(
                running=False, stage=msg("add.progress.failed")
            )
            return {"success": False, "error": str(exc)}

        self._set_archive_install_status(running=False, stage=msg("add.progress.done"))
        if torrent_source:
            torrent_supervisor.release(archive_path, installed=True)
        # An installed download leaves "Ready to install".
        _ = self._download_queue.installed(archive_path)
        self._prune_unused_download_roots()
        installed_id = result.get("game_id")
        if cleared and isinstance(installed_id, int):
            _keep_cleared_fields(installed_id, cleared)
        if (
            not adding
            and incoming_links
            and not f95_url
            and isinstance(installed_id, int)
        ):
            from core.database import replace_game_links

            replace_game_links(installed_id, "page", incoming_links)
            self.source_resolver.enqueue([installed_id])

        if game_id is None and validated_bookmarks and isinstance(installed_id, int):
            _ = database.update_game(
                installed_id, {"personal_bookmarks": validated_bookmarks}
            )

        if game_id is None and lc_url and isinstance(installed_id, int):
            from core.database import update_game as update_game_row

            completed = payload.get("thread_completed")
            if isinstance(completed, bool):
                _ = update_game_row(installed_id, {"thread_completed": completed})
            from core.database import THREAD_STATES_AT_COLUMN, caller_thread_states

            states = caller_thread_states(
                payload.get("thread_onhold"),
                payload.get("thread_abandoned"),
                payload.get("thread_states_seen_at"),
                has_f95=bool(f95_url),
            )
            if states is not None:
                _ = update_game_row(
                    installed_id,
                    {
                        "thread_onhold": states[0],
                        "thread_abandoned": states[1],
                        THREAD_STATES_AT_COLUMN: states[2],
                    },
                )
            _ = self._fill_thread_details_from_catalog([installed_id])
            self.source_resolver.enqueue([installed_id])

        # New installs with a thread URL get the same metadata fetch as add_game.
        if not adding and f95_url and isinstance(installed_id, int):
            from core.database import update_game

            try:
                _ = update_game(
                    installed_id, {"f95_url": f95_url}, f95_post_links=incoming_links
                )
            except sqlite3.IntegrityError:
                pass
            else:
                if game_id is None:
                    with self._metadata_lock:
                        self._metadata_pending.add(installed_id)
                    threading.Thread(
                        target=self._fetch_added_game_metadata,
                        args=(installed_id, f95_url, True),
                        daemon=True,
                    ).start()

        self._refresh_synced_library()
        if isinstance(installed_id, int):
            from core.storage_usage import notify_storage_game_changed

            try:
                pruned = cast(list[dict[str, object]], result.get("pruned_versions"))
                notify_storage_game_changed(
                    self,
                    installed_id,
                    "update" if game_id is not None else "install",
                    removed_versions=[int(str(item["id"])) for item in pruned or []],
                )
            except Exception as exc:
                print(
                    f"[wLib] Failed to update storage report after install {installed_id}: {exc}"
                )
        response: dict[str, object] = {"success": True, **result}
        if isinstance(installed_id, int):
            if game_id is None and payload.get("dropped_cover_stage"):
                from core.native_drop import save_draft_cover

                warning = save_draft_cover(payload["dropped_cover_stage"], installed_id)
                if warning:
                    response["cover_error"] = warning
                else:
                    self.cover_cards.wake()
            # The installed (or new) game; a new game joins the list by id.
            response["changed_game_ids"] = [installed_id]
        return response

    def find_download_offers(self) -> dict[str, object]:
        from core.archive_install import (
            match_browser_downloads,
            match_download_offers,
            read_download_folder,
        )

        try:
            reading = read_download_folder()
            owned = self._download_queue.refresh_browser_rows(
                lambda rows: match_browser_downloads(reading, rows)
            )
            offers = match_download_offers(reading, owned)
            for offer in offers:
                game_id = offer.get("game_id")
                if isinstance(game_id, int):
                    self._update_downloads.close_browser_window(game_id)
        except Exception as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True, "offers": offers}

    def dismiss_download_offer(self, key: str = "") -> dict[str, object]:
        from core.archive_install import dismiss_download_offer as dismiss_offer

        try:
            dismiss_offer(str(key or ""))
        except Exception as exc:
            return {"success": False, "error": str(exc)}
        return {"success": True}

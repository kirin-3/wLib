# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared state and helpers for every ``Api`` mixin.

``ApiBase`` owns ``__init__`` and each method that two or more mixins use."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import sqlite3
import threading
import time
from collections.abc import Callable, Generator, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager, suppress
from dataclasses import replace
from typing import TYPE_CHECKING, Literal, cast, overload

from core import database, lewdcorner, lewdcorner_updates, source_choices, ui_events
from core.controllers import ControllerWatcher
from core.database import (
    init_db,
    normalize_launch_mode,
    updates_muted,
)
from core.first_library import FirstLibrary
from core.f95_tags import fill_empty_f95_tags, merge_f95_tags, split_tags
from core.source_tags import (
    MERGED_ONCE_SETTING,
    only_other_source_tags,
    parse_source_tags,
)
from core.f95zone import NON_ENGINE_PREFIXES, extract_thread_id, normalize_prefix_label
from core.f95zone import normalize_thread_url as _normalize_thread_url
from core.host_platform import (
    get_default_wine_prefix,
    get_extension_dir,
    get_proton_dir,
    host_open_env,
    host_which,
    is_linux,
    is_windows,
    launch_browser_on_host,
    launch_browser_on_windows,
    open_on_host,
    open_windows_system_target,
)
from core.game_tools import game_tool_folder
from core.bridge_exposure import hide_from_js, python_only
from core.launcher import (
    Launcher,
    launch_env_overrides,
    proton_compat_data_path,
    without_packaged_runtime_env,
)
from core.scraper import Scraper
from core.update_frequency import (
    CANCELLED,
    FAILURES_SETTING,
    LAST_TRY_SETTING,
    read_frequency,
)
from core.versions import actionable_remote_version, has_update
from core.app_version import APP_VERSION
from core.catalog import CATALOG_OPTIONAL_SETTING
from core.background import Background, BackgroundApi
from core.background_schedule import BackgroundSchedule
from core.api_mixins.types import (
    ProgressStatus,
    new_progress_status,
    proton_download_status,
    ExtensionSyncStatus,
    OpenPathResult,
    PickerCommandResult,
    BrowseBackend,
    ExtensionServiceStatus,
    RuntimeInstallTarget,
    WebviewModule,
    URLResponseContext,
)
from core.check_errors import explained
from core.i18n import t
from core.messages import msg

if TYPE_CHECKING:
    from webview import Window

    from core.match_review import ScanItem
    from core.recipe_apply import StagedPiece

    from core.game_files import GameHooks, MoveJob, MoveOutcome, MoveQueue
    from core.dlsite_purchases import PurchaseRead
    from core.sources.base import CheckError, CheckProgress, DevStatus, SourceValues
    from core.sources.f95_checks import F95PageStore
    from core.sources.service import SourceResolveService
    from core.storage_cleanup import CleanupContext, StorageCleanupService
    from core.storage_usage import StorageScanService
    from core.unity_decensor_scan import ScanResult
    from core.web_video import Converter
    from core.downloads.manager import DownloadManager
    from core.downloads.queue import DownloadQueue


normalize_thread_url: Callable[[str], str] = cast(
    Callable[[str], str], cast(object, _normalize_thread_url)
)

_torrent_exit_hook = False


# Device-local: catalog fill / first-start markers (never exported or synced).
CATALOG_RATING_FILL_SETTING = "catalog_rating_fill_sha"
CATALOG_DETAILS_FILL_SETTING = "catalog_details_fill_sha"
CATALOG_F95_FILL_DONE_SETTING = "catalog_f95_fill_done"
SOURCES_RESOLVED_ONCE_SETTING = "sources_resolved_once"
SOURCE_TAGS_MERGED_ONCE_SETTING = MERGED_ONCE_SETTING


class _UpdateCheckProgress:
    """`CheckProgress` over the update-check state of the running app."""

    def __init__(self, api: ApiBase) -> None:
        self._api: ApiBase = api

    def is_cancelled(self) -> bool:
        return self._api._update_cancelled_now()  # pyright: ignore[reportPrivateUsage]

    def set_current(self, title: str) -> None:
        with self._api._update_lock:  # pyright: ignore[reportPrivateUsage]
            self._api._update_current = title  # pyright: ignore[reportPrivateUsage]

    def increment_checked(self) -> None:
        with self._api._update_lock:  # pyright: ignore[reportPrivateUsage]
            self._api._update_checked += 1  # pyright: ignore[reportPrivateUsage]

    def append_result(self, result: dict[str, object]) -> None:
        with self._api._update_lock:  # pyright: ignore[reportPrivateUsage]
            self._api._update_results.append(explained(result))  # pyright: ignore[reportPrivateUsage]

    def finish_game(self, result: dict[str, object], next_title: str) -> None:
        # One critical section, so a status poll never sees half of it.
        with self._api._update_lock:  # pyright: ignore[reportPrivateUsage]
            self._api._update_results.append(explained(result))  # pyright: ignore[reportPrivateUsage]
            self._api._update_checked += 1  # pyright: ignore[reportPrivateUsage]
            self._api._update_current = next_title  # pyright: ignore[reportPrivateUsage]


def update_check_outcome(result: Mapping[str, object]) -> database.UpdateCheckOutcome:
    """How one game's check ended: a note names a source that could not be read."""
    if result.get("error"):
        return "failed"
    return "partial" if result.get("note") else "checked"


class UpdateCheckSink:
    """`CheckSink` of `check_all_updates()`: progress, state and results."""

    def __init__(
        self,
        api: ApiBase,
        progress: CheckProgress | None = None,
        *,
        sync_bulk: bool = False,
    ) -> None:
        from core.sources.health import CheckHealth

        self._api: ApiBase = api
        self._progress: CheckProgress = (
            progress if progress is not None else _UpdateCheckProgress(api)
        )
        self._sync_bulk: bool = sync_bulk
        self.health: CheckHealth = CheckHealth()

    @property
    def progress(self) -> CheckProgress:
        return self._progress

    def _publish_source_failures(self) -> None:
        if not self._sync_bulk:
            return
        failures: list[dict[str, object]] = [
            dict(item) for item in self.health.source_failures()
        ]
        with self._api._update_lock:  # pyright: ignore[reportPrivateUsage]
            self._api._update_source_failures = failures  # pyright: ignore[reportPrivateUsage]

    def record_version(
        self,
        game_id: int,
        site: str,
        external_id: str,
        version: str,
        *,
        at: str = "",
    ) -> None:
        from core.sources.state import record_version

        with closing(database.get_connection()) as conn, conn:
            _ = conn.execute("BEGIN IMMEDIATE")
            _ = record_version(
                game_id,
                site,
                external_id,
                version,
                at=at or database.utc_now_iso(),
                connection=conn,
            )

    def record_values(
        self, game_id: int, site: str, external_id: str, values: SourceValues
    ) -> None:
        from core.sources.fields import AcquisitionPath
        from core.sources.resolve import store_page_values_for_game

        if store_page_values_for_game(
            game_id,
            site,
            external_id,
            dict(values),
            read_at=database.utc_now_iso(),
            path=AcquisitionPath.LIVE,
        ):
            self._api.source_resolver.enqueue([game_id])

    def record_status(
        self,
        game_id: int,
        site: str,
        external_id: str,
        status: DevStatus,
        *,
        at: str = "",
    ) -> None:
        from core.sources.state import record_status

        with closing(database.get_connection()) as conn, conn:
            _ = conn.execute("BEGIN IMMEDIATE")
            _ = record_status(
                game_id,
                site,
                external_id,
                status,
                at=at or database.utc_now_iso(),
                connection=conn,
            )

    def report_error(
        self, game: Mapping[str, object], site: str, error: CheckError
    ) -> None:
        from datetime import UTC, datetime, timedelta

        from core import scraper
        from core.sources.health import classify_failure

        state = classify_failure(
            site,
            error.code,
            http_status=error.http_status,
            browser_fallback=error.browser_fallback,
        )
        entry: dict[str, object] = {
            "id": game.get("id"),
            "title": str(game.get("title") or ""),
            "current_version": str(game.get("version") or ""),
            "latest_version": "",
            "has_update": False,
            "error": error.message,
            "error_code": error.code,
            "site": site,
        }
        if state is not None:
            entry["source_state"] = state
            game_id = game.get("id")
            ids = (
                [game_id]
                if isinstance(game_id, int) and not isinstance(game_id, bool)
                else []
            )
            retry_at = ""
            if site == "f95" and state == "cooldown":
                remaining = scraper.f95_cooldown_remaining()
                if remaining > 0:
                    retry_at = (
                        datetime.now(UTC) + timedelta(seconds=remaining)
                    ).strftime("%Y-%m-%dT%H:%M:%SZ")
            self.report_source_failure(
                site,
                "versions",
                state,
                ids,
                code=error.code,
                retry_at=retry_at,
            )
        self.progress.append_result(entry)

    def report_source_failure(
        self,
        site: str,
        operation: str,
        state: str,
        game_ids: Sequence[int] = (),
        *,
        code: str = "",
        retry_at: str = "",
    ) -> None:
        from core.sources.health import HealthOperation, HealthState

        self.health.record_failure(
            site,
            cast(HealthOperation, operation),
            cast(HealthState, state),
            game_ids,
            code=code,
            retry_at=retry_at,
        )
        self._publish_source_failures()

    def report_source_success(
        self,
        site: str,
        operation: str,
    ) -> None:
        from core.sources.health import HealthOperation

        self.health.record_success(site, cast(HealthOperation, operation))
        self._publish_source_failures()


# Auto detect starts these on Linux without Wine or Proton (the UI has the same
# list in utils/launchMode.ts).
_AUTO_NATIVE_EXTENSIONS = (".sh", ".jar", ".html", ".htm", ".swf")


def _webview_file_type(entry: str) -> str:
    """Pywebview refuses a picker entry with a mark in its label, such as "Game-List"."""
    label, bracket, patterns = entry.partition("(")
    return " ".join(re.sub(r"[^\w ]+", " ", label).split()) + f" {bracket}{patterns}"


def _custom_command_beside_wine(game: Mapping[str, object]) -> bool:
    """Whether a target's own mode can use Wine in a game set to Custom command.

    That target starts without the command, so a WINEPREFIX= in it does not
    count: prefix tools must change the prefix of the prefix fields.
    """
    from core.database import list_game_launch_targets, normalize_target_launch_mode

    if is_windows() or normalize_launch_mode(game.get("launch_mode")) != "custom":
        return False
    targets: list[tuple[object, object]] = [
        (game.get("default_launch_mode"), game.get("exe_path")),
        *(
            (target["launch_mode"], target["exe_path"])
            for target in list_game_launch_targets(int(str(game["id"])))
        ),
    ]
    for raw_mode, exe_path in targets:
        mode = normalize_target_launch_mode(raw_mode)
        if mode == "wine_proton" or (
            mode == "auto"
            and not str(exe_path or "")
            .strip()
            .lower()
            .endswith(_AUTO_NATIVE_EXTENSIONS)
        ):
            return True
    return False


class ApiBase:
    def __init__(self, *, hidden_start: bool = False) -> None:
        """At a `hidden_start` the catalog check waits for the schedule."""
        self.window: Window | None = None
        from core.steam_sync import SteamSync

        self.steam_sync: SteamSync | None = None
        self._startup_extension_sync_status: ExtensionSyncStatus = {
            "success": True,
            "updated": False,
            "path": get_extension_dir(),
            "bundled_version": "",
            "installed_version": "",
            "reason": "not-run",
        }
        # Make sure our database is initialized
        init_db()
        from core.catalog import CatalogClient
        from core.host_platform import get_data_dir

        # Read-only game catalog next to the library database; the startup
        # check runs on its own thread and never blocks or raises.
        self._catalog_start_ready: threading.Event = threading.Event()
        self.catalog: CatalogClient = hide_from_js(
            CatalogClient(
                get_data_dir(),
                app_version=APP_VERSION,
                enabled=self._catalog_enabled,
                on_installed=self._on_catalog_installed,
                startup_ready=self._catalog_start_ready,
                optional_enabled=self._catalog_optional_enabled,
                on_gallery_changed=lambda: self._post_ui_event(
                    "wlib-catalog-gallery-changed"
                ),
            )
        )
        self._onboarding_lock: threading.Lock = threading.Lock()
        # One decision per start, shared by the startup hold and the setup UI.
        self._onboarding_profile: str = self._classify_onboarding_profile()
        # Named for the catalog, but it holds every automatic game request
        # (source_choices.set_setup_hold) until setup releases it.
        self._catalog_held: bool = self._setup_hold_wanted()
        source_choices.set_setup_hold(self._catalog_held)
        # Load provider and network policy before starting any background service
        # (torrents, download queue, catalog, cover cache, source resolver).
        from core.source_choices import load_policy as _load_network_policy

        _ = _load_network_policy()
        try:
            from core.database import get_all_game_ids as _list_game_ids_for_prune
            from core.game_attachments import (
                prune_orphan_attachments as _prune_on_startup,
            )

            _prune_on_startup(_list_game_ids_for_prune())
        except Exception as exc:
            print(f"[wLib] Failed to prune orphan attachments on startup: {exc}")
        from core.library_sync import SyncManager
        from core.sources.service import SourceResolveService

        self.source_resolver: SourceResolveService = hide_from_js(
            SourceResolveService(on_change=self._on_sources_resolved)
        )
        self.library_sync: SyncManager = hide_from_js(
            SyncManager(on_pull=self._on_sync_pull, on_covers=self._on_own_covers)
        )
        from core.game_covers import CoverCacheService, LcImageFailures, LcImageKeys

        from core.cover_cards import CoverCardService

        self.cover_cards: CoverCardService = hide_from_js(
            CoverCardService(
                on_copies_ready=self._notify_card_copies_ready,
                on_page_jobs=lambda: self._post_ui_event("wlib-cover-copies"),
                game_runs=lambda: bool(self.get_running_games()),
            )
        )
        # Set when the UI reports that its first game list load ended;
        # start_loaded_services() waits on it before starting the cover services.
        self._first_library_loaded: threading.Event = threading.Event()
        # The list for the first get_games() call and its revision, built ahead
        # by prepare_first_library().
        self._first_library: FirstLibrary[tuple[list[dict[str, object]], str]] = (
            FirstLibrary()
        )
        # Grouped library reloads after LC cover copies (_lc_cover_cached).
        self._lc_cover_refresh_lock: threading.Lock = threading.Lock()
        self._lc_cover_refresh_timer: threading.Timer | None = None
        self._lc_cover_refreshed_at: float = float("-inf")
        self.cover_cache: CoverCacheService = hide_from_js(
            CoverCacheService(
                on_change=self._cover_cache_changed,
                lc_screenshot_urls=self._library_lc_screenshot_urls,
                on_lc_cover=self._lc_cover_cached,
            )
        )
        # Local addresses handed out for LC screenshots (core/extension_server.py).
        self.lc_image_keys: LcImageKeys = hide_from_js(LcImageKeys())
        # LC screenshot URLs whose fetch failed; not tried again for 24 hours.
        self.lc_image_failures: LcImageFailures = hide_from_js(LcImageFailures())
        from core.f95_lists import AccountReader

        self.f95_account_reader: AccountReader = hide_from_js(AccountReader())
        from core.dlsite_purchases import PurchaseReader

        self.dlsite_purchase_reader: PurchaseReader = hide_from_js(
            PurchaseReader(on_stored=self._dlsite_read_stored)
        )
        from core import extension_bridge

        extension_bridge.add_lc_images_listener(self.cover_cache.wake)
        from core import lewdcorner_plus

        # LC Plus detection when an extension that can fetch LC pages connects.
        extension_bridge.add_lc_fetch_listener(lewdcorner_plus.on_lc_fetch_available)
        lewdcorner_plus.set_turned_on_callback(self._lc_plus_turned_on)
        self.controller_watcher: ControllerWatcher = hide_from_js(
            ControllerWatcher(on_change=self._controller_presence_changed)
        )
        from core.downloads.manager import manager as download_manager
        from core.update_downloads import UpdateDownloads

        self._update_downloads: UpdateDownloads = UpdateDownloads(download_manager)
        try:
            from core.downloads.torrents import supervisor as torrent_supervisor

            torrent_supervisor.load()
            torrent_supervisor.cleanup()
            global _torrent_exit_hook
            if not _torrent_exit_hook:
                import atexit

                _ = atexit.register(torrent_supervisor.shutdown)
                _torrent_exit_hook = True
        except Exception as exc:
            print(f"[wLib] Torrent startup failed: {type(exc).__name__}")
        self.scraper: Scraper = hide_from_js(Scraper())
        self.launcher: Launcher = hide_from_js(Launcher())
        self._window_focused: bool = True
        # The close decision, the tray, download notifications and keep awake.
        self._background: Background = Background(
            cast(BackgroundApi, cast(object, self))
        )
        self._download_queue: DownloadQueue = self._build_download_queue(
            download_manager
        )
        self._update_running: bool = False
        self._update_cancelled: bool = False
        # Not by wLib itself, which stops a check to restart.
        self._update_cancelled_by_user: bool = False
        self._update_automatic: bool = False
        self._update_allow_once: bool = False
        self._update_outcome: str = "idle"
        self._update_error: str = ""
        self._update_total: int = 0
        self._update_checked: int = 0
        self._update_current: str = ""
        self._update_results: list[dict[str, object]] = []
        self._update_source_failures: list[dict[str, object]] = []
        self._update_delay_seconds: int = self._get_bulk_check_delay_seconds()
        self._update_refresh_info: bool = False
        self._update_lock: threading.Lock = threading.Lock()
        # Held by a comparison with the catalog, and by an update check while
        # it reads what is known: the two never announce one version twice.
        # Taken before _update_lock, never while that one is held.
        self._catalog_compare_lock: threading.Lock = threading.Lock()
        # A catalog came during a check; the check compares when it ends.
        # Guarded by _update_lock.
        self._catalog_compare_wanted: bool = False
        # Games the catalog fill found newly abandoned; App.vue takes them for a toast.
        self._abandoned_notices: list[dict[str, object]] = []
        self._abandoned_notices_lock: threading.Lock = threading.Lock()
        self._status_lock: threading.Lock = threading.Lock()
        self._performance_tools: dict[str, bool] | None = None
        self._prefix_tool: subprocess.Popen[bytes] | None = None
        self._prefix_tool_prefix: str = ""
        self._prefix_tool_name: str = ""
        self.launcher.prefix_guard_lock = self._status_lock
        self.launcher.prefix_guard = self._prefix_tool_conflict
        if is_linux():
            from core.steam_runner import runner_pid, running_claims

            self.launcher.external_alive = lambda game_id: (
                runner_pid(game_id) is not None
            )
            self.launcher.external_claims = running_claims
        from core.umu import UmuDownload, UmuRuntimePrepare

        self._umu_download: UmuDownload = UmuDownload()
        self._umu_prepare: UmuRuntimePrepare = UmuRuntimePrepare()
        self._app_release: dict[str, object] | None = None
        # When the last look for a release worked and failed (time.time()).
        self._app_release_at: float | None = None
        self._app_release_failed_at: float | None = None
        self._app_release_lock: threading.Lock = threading.Lock()
        # The checks that repeat while wLib runs (core/api_mixins/schedule.py).
        self._schedule: BackgroundSchedule | None = None
        # has_games_to_check(): when it was read (monotonic) and the answer.
        self._games_to_check: tuple[float, bool] | None = None
        # In-app update of wLib itself (core/api_mixins/app_update.py). The
        # Updates page polls the status. Guarded by _app_update_lock.
        self._app_update_lock: threading.Lock = threading.Lock()
        self._app_update_status: dict[str, object] = {"state": "idle"}
        self._app_update_cancel: threading.Event = threading.Event()
        self._app_update_thread: threading.Thread | None = None
        self._app_update_watch_stop: threading.Event = threading.Event()
        # Library backup and external imports that run now; guarded by
        # _status_lock. The automatic restart after an update waits for them.
        self._library_imports_running: set[int] = set()
        # Polled by Settings while download_proton_ge runs; done/total are bytes.
        self._proton_download_status: dict[str, object] = proton_download_status()
        self._proton_download_cancel: threading.Event = threading.Event()
        # Games whose F95 metadata is still being fetched after add_game returned.
        self._metadata_pending: set[int] = set()
        self._metadata_lock: threading.Lock = threading.Lock()
        # Per-game mod tool run (extract/decrypt/switch), polled by the Tools tab.
        self._tool_status: dict[int, dict[str, object]] = {}
        self._tool_lock: threading.Lock = threading.Lock()
        self._bepinex_cache: dict[
            tuple[str, str], tuple[float, list[dict[str, object]], list[str]]
        ] = {}
        # Unity decensor pre-scan results, per game, until the app closes or
        # the user scans again (core.unity_decensor_scan.ScanResult).
        self._decensor_scans: dict[int | tuple[int, int], ScanResult] = {}
        # Games with a save backup/import/restore in flight (one at a time per game).
        self._saves_busy: set[int] = set()
        # Subset of _saves_busy that writes into the saves folder (import/restore).
        self._saves_writing: set[int] = set()
        # Prefixes the Wine dependency and RTP installers are working on.
        self._deps_install_prefix: str = ""
        self._rtp_install_prefix: str = ""
        # Library game an archive install is updating, if any.
        self._archive_install_game_id: int | None = None
        self._saves_busy_lock: threading.Lock = threading.Lock()
        # Launches of this process until everything of them ended (_tracked_launch).
        self._game_sessions: dict[threading.Event, int] = {}
        self._game_sessions_lock: threading.Lock = threading.Lock()
        # Set when the automatic backup of a game ends; a launch waits for it.
        # Guarded by _saves_busy_lock.
        self._auto_backups: dict[int, threading.Event] = {}
        from core.save_backup_move import SaveBackupMover, load_records

        # Moves save backups to another folder (Settings, Save backup folder).
        self._save_backup_mover: SaveBackupMover = hide_from_js(
            SaveBackupMover(
                on_end=lambda detail: self._post_ui_event(
                    "wlib-save-backup-move", detail
                )
            )
        )
        try:
            if load_records() and self._save_backup_mover.reserve("recovering"):
                self._save_backup_mover.recover()
        except sqlite3.Error as exc:
            print(f"[wLib] Could not check for a stopped save backup move: {exc}")
        # Settings, Data folder (core/api_mixins/data_folder.py). True from the
        # start of a change until wLib closes for it.
        self._data_folder_changing: bool = False
        self._data_folder_lock: threading.Lock = threading.Lock()
        self._data_folder_finish_lock: threading.Lock = threading.Lock()
        self._deps_install_status: ProgressStatus = new_progress_status()
        self._deps_install_cancel: threading.Event = threading.Event()
        self._rtp_install_status: ProgressStatus = new_progress_status()
        self._rtp_install_cancel: threading.Event = threading.Event()
        self._sandbox_install_status: dict[str, object] = {
            "running": False,
            "done": 0,
            "total": 1,
            "current": "",
            "error": "",
        }
        from core.easyrpg import EasyRpgInstaller

        # One EasyRPG Player install at a time (core/easyrpg.py).
        self._easyrpg_install_job: EasyRpgInstaller = hide_from_js(EasyRpgInstaller())
        from core.nwjs_downloads import NwjsDownloader

        # One NW.js version for the RPG Maker runner at a time.
        self._nwjs_download: NwjsDownloader = hide_from_js(NwjsDownloader())
        self._rpgm_runner_install_status: dict[str, object] = {
            "running": False,
            "target": "",
            "stage": "",
            "done": 0,
            "total": 0,
            "error": "",
        }
        # Polled by the install-from-archive dialog while install_archive runs.
        self._archive_install_status: dict[str, object] = {
            "running": False,
            "stage": "",
            "done": 0,
            "total": 0,
            "cancellable": False,
        }
        # Set by cancel_archive_install(); the install checks it until the new
        # version starts moving into place.
        self._archive_install_cancel: threading.Event = threading.Event()
        # Per-game mod jobs (core/api_mixins/mods.py); guarded by _status_lock.
        # _mod_jobs holds the running job, _mod_results the last finished one.
        self._mod_jobs: dict[int, dict[str, object]] = {}
        self._mod_results: dict[int, dict[str, object]] = {}
        self._mod_cancels: dict[int, threading.Event] = {}
        # Extracted mods waiting in a preview: staged id -> (game id, game
        # folder, source details).
        self._mod_staged: dict[str, tuple[int, str, dict[str, object]]] = {}
        # Recipe pieces waiting in a preview: game id -> (recipe id, game
        # folder, staged pieces). Guarded by _status_lock.
        self._recipe_staged: dict[int, tuple[str, str, list[StagedPiece]]] = {}
        # Games whose unfinished mod change was undone at start, for a toast.
        self._mod_notices: list[dict[str, object]] = []
        self._recover_mod_changes()
        # Games whose uninstall runs now; guarded by _status_lock.
        self._uninstalling: set[int] = set()
        # Games that "Remove from library" deletes now; guarded by _status_lock.
        self._removing: set[int] = set()
        # The bridge may receive concurrent first requests for these services.
        # Keep the properties private so PyWebView discovery won't invoke them.
        self._move_queue_lock: threading.Lock = threading.Lock()
        self._move_queue: MoveQueue | None = None
        self._storage_lock: threading.Lock = threading.Lock()
        self._storage_pair: tuple[StorageScanService, StorageCleanupService] | None = (
            None
        )
        import atexit

        _ = atexit.register(self.source_resolver.shutdown)
        # Video conversion for the built-in player, one game at a time.
        # _web_media_jobs holds the running job; guarded by _status_lock.
        self._web_media_jobs: dict[int, dict[str, object]] = {}
        # Last finished job per game, for the status poll after the job ends.
        self._web_media_results: dict[int, dict[str, object]] = {}
        self._web_media_cancel: threading.Event = threading.Event()
        self._web_media_converter: Converter | None = None
        _ = atexit.register(self._web_media_shutdown)
        from core.catalog_discover import DiscoverIndex, KeptRankings
        from core.metadata_preferences import read_field_orders
        from core.game_match import ExactNameCache
        from core.match_review import MatchReviewWorker

        self._game_match_cache: ExactNameCache = ExactNameCache()
        # Read-only suggestions for unlinked games, one pass per index
        # generation (core/match_review.py). Held in memory only.
        self.match_review: MatchReviewWorker = hide_from_js(
            MatchReviewWorker(
                self._scan_match_review, on_change=self._post_match_review_count
            )
        )
        _ = atexit.register(self.match_review.shutdown)
        # Device-local Discover index, built on the catalog thread.
        self.discover_index: DiscoverIndex = hide_from_js(
            DiscoverIndex(
                get_data_dir(),
                enabled=self._catalog_enabled,
                sites_off=source_choices.sites_off,
                field_orders=read_field_orders,
                on_ready=self._on_discover_index_ready,
                on_stale=self.match_review.invalidate,
            )
        )
        if not self._catalog_enabled() or not self.catalog.installed_sha256():
            self.discover_index.remove()
        # Games Discover created in this session; only these may be discarded.
        self._discover_created: set[int] = set()
        self._for_you_rankings: KeptRankings = KeptRankings()
        self._discover_lock: threading.Lock = threading.Lock()
        from collections import OrderedDict
        from core.api_mixins.types import MigrateUndoSnapshot

        # Undo of global field order changes: token -> {field: (written,
        # previous)}. In memory only; an Undo restores a field only while it
        # still holds the order the change wrote.
        self._field_order_undo_lock: threading.Lock = threading.Lock()
        self._field_order_undo: OrderedDict[
            str, dict[str, tuple[list[str], list[str]]]
        ] = OrderedDict()
        self._game_field_undo: OrderedDict[
            str, tuple[database.FieldSnapshot, database.FieldSnapshot]
        ] = OrderedDict()
        # Store artwork served through 127.0.0.1:8183/artwork/ (core/artwork.py):
        # the keys handed out and a small in-memory copy of served images.
        from core.artwork import ArtworkCache, ArtworkKeys

        self.artwork_keys: ArtworkKeys = hide_from_js(ArtworkKeys())
        self.artwork_cache: ArtworkCache = hide_from_js(ArtworkCache())
        # Undo of a game's gallery choice: token -> (game id, before, after).
        self._gallery_choice_undo: OrderedDict[str, tuple[int, str, str]] = (
            OrderedDict()
        )
        # Undo of a game's tag policy changes (core/api_mixins/tag_policy.py):
        # token -> (game id, tag columns before, tag columns after).
        self._tag_policy_undo: OrderedDict[
            str, tuple[int, dict[str, object], dict[str, object]]
        ] = OrderedDict()
        self._migrate_undo_lock: threading.Lock = threading.Lock()
        self._migrate_undo_store: OrderedDict[str, MigrateUndoSnapshot] = OrderedDict()
        # Keep each review batch independent of the smaller migration history.
        self._match_review_undo_store: OrderedDict[
            str, tuple[MigrateUndoSnapshot, ...]
        ] = OrderedDict()
        if not self._catalog_held:
            self._start_startup_catalog_work(check=not hidden_start)

    @property
    def _game_moves(self) -> MoveQueue:
        with self._move_queue_lock:
            if self._move_queue is None:
                import atexit
                from core.game_files import MoveQueue

                self._move_queue = MoveQueue(self._run_move_job)
                _ = atexit.register(self._move_queue.shutdown)
            return self._move_queue

    def _storage_services(self) -> tuple[StorageScanService, StorageCleanupService]:
        """Share one saved report and task lock across scans, cleanup and game changes."""
        with self._storage_lock:
            if self._storage_pair is None:
                from core.storage_cleanup import (
                    StorageCleanupService,
                    measure_all_actions,
                )
                from core.storage_usage import StorageScanService

                scan = StorageScanService(
                    running_games=self.get_running_games,
                    measure_actions=lambda budget: measure_all_actions(
                        self._storage_cleanup_context(), budget
                    ),
                )
                self._storage_pair = (
                    scan,
                    StorageCleanupService(scan, self._storage_cleanup_context),
                )
            return self._storage_pair

    @property
    def _storage(self) -> StorageScanService:
        return self._storage_services()[0]

    @property
    def _storage_cleanup(self) -> StorageCleanupService:
        return self._storage_services()[1]

    def _field_orders_changed(self) -> None:
        """Apply saved orders: Discover cards and every unprotected game field."""
        self._invalidate_discover_index()
        # In batches on the resolver thread; each batch reads the orders again
        # inside its write transaction and keeps locks and edits made meanwhile.
        self.source_resolver.enqueue(None)
        self._post_ui_event("wlib-field-orders-changed")

    def _remember_game_field_undo(
        self, before: database.FieldSnapshot
    ) -> dict[str, object]:
        import secrets

        game = database.get_game(before.game_id)
        if game is None:
            return {}
        after = database.field_snapshot(game, before.fields)
        token = secrets.token_urlsafe(18)
        with self._field_order_undo_lock:
            self._game_field_undo[token] = (before, after)
            while len(self._game_field_undo) > 20:
                _ = self._game_field_undo.popitem(last=False)
        return {"field_undo_token": token}

    def _load_webview_module(self) -> WebviewModule | None:
        import importlib

        try:
            module = importlib.import_module("webview")
            return cast(WebviewModule, cast(object, module))
        except Exception:
            return None

    @staticmethod
    def _coerce_db_id(value: object) -> int | None:
        """Validate a SQLite row id from the JS bridge.

        Returns the int id, or None for missing/wrong-type/negative/huge ids.
        Bool is rejected (True == 1 in SQLite and would delete the wrong row).
        """
        if isinstance(value, bool):
            return None
        try:
            if isinstance(value, int):
                candidate = value
            elif isinstance(value, str) and value.strip():
                candidate = int(value.strip())
            else:
                candidate = int(str(value))
        except (TypeError, ValueError):
            return None
        # SQLite INTEGER is signed 64-bit; larger Python ints raise OverflowError
        # on bind. Game/target ids are positive autoincrement values.
        if not 1 <= candidate <= 9223372036854775807:
            return None
        return candidate

    def _resolve_runtime_install_target(
        self,
        prefix_path: str | None = None,
        proton_path: str | None = None,
        game_id: object = None,
    ) -> RuntimeInstallTarget:
        from core.database import get_setting

        get_setting_fn = cast(Callable[[str], object | None], get_setting)
        coerced_id = self._coerce_db_id(game_id) if game_id is not None else None
        launch_prefix = ""
        if coerced_id is not None:
            from core.database import get_game

            row = get_game(coerced_id)
            if row is not None and not _custom_command_beside_wine(row):
                # Like the launcher, a WINEPREFIX= in the saved launch arguments
                # wins over the prefix fields.
                launch_prefix = (
                    launch_env_overrides(
                        row.get("command_line_args"), row.get("launch_mode")
                    )
                    .get("WINEPREFIX", "")
                    .strip()
                )
            if (
                row is not None
                and not is_windows()
                and bool(row.get("sandbox_enabled"))
            ):
                # The sandbox mounts the game's prefix read-write, so the game
                # can plant DLLs or registry entries there. Prefix tools and
                # installers run on the host without the sandbox and would run
                # that planted code (game_sandbox.sandbox_wine_prefix).
                raise ValueError(msg("game.message.wine_prefix_tools_not_available"))

        # Like the launcher, an empty per-game value (what the UI sends when no
        # override is set) means "use the global setting", not "use nothing".
        prefix_source = (
            launch_prefix
            or (prefix_path or "").strip()
            or get_setting_fn("wine_prefix_path")
        )
        proton_source = (proton_path or "").strip() or get_setting_fn("proton_path")

        base_prefix = str(prefix_source or "").strip()
        if not base_prefix:
            base_prefix = get_default_wine_prefix()
        base_prefix = os.path.abspath(os.path.expanduser(base_prefix))

        proton_path_to_use = os.path.expanduser(str(proton_source or "").strip())
        if is_linux() and not proton_path_to_use:
            from core.umu import resolve_runner

            proton_path_to_use = resolve_runner("")
        is_proton = bool(
            proton_path_to_use
            and "proton" in os.path.basename(proton_path_to_use).lower()
        )

        # Mirror the launcher's layout so installs land in the prefix games run in.
        if is_proton:
            resolved_prefix = os.path.join(proton_compat_data_path(base_prefix), "pfx")
        else:
            pfx_path = os.path.join(base_prefix, "pfx")
            resolved_prefix = pfx_path if os.path.isdir(pfx_path) else base_prefix

        return {
            "base_prefix": base_prefix,
            "resolved_prefix": resolved_prefix,
            "proton_path": proton_path_to_use,
            "is_proton": is_proton,
        }

    def _build_runtime_install_env(
        self,
        prefix_path: str | None = None,
        proton_path: str | None = None,
        game_id: object = None,
    ) -> tuple[dict[str, str], RuntimeInstallTarget]:
        target = self._resolve_runtime_install_target(prefix_path, proton_path, game_id)
        # Wine, winetricks and umu-run are host programs: clean the bundle's
        # libraries and variables out the same way as for game launches.
        env = without_packaged_runtime_env(dict(os.environ))
        if target["is_proton"]:
            from core.umu import build_umu_invocation, locate_umu, runtime_status

            _ = env.pop("WINE", None)
            _ = env.pop("WINESERVER", None)
            if not locate_umu()[0]:
                raise ValueError(msg("game.message.umu_launcher_missing"))
            if not runtime_status(target["proton_path"])["ready"]:
                raise ValueError(
                    msg("game.message.prepare_steam_linux_runtime_in_settings")
                )
            _, env = build_umu_invocation(
                "winetricks",
                prefix=target["base_prefix"],
                runner=target["proton_path"],
                environment=env,
            )
        else:
            env["WINEPREFIX"] = target["resolved_prefix"]
            os.makedirs(env["WINEPREFIX"], exist_ok=True)
        return env, target

    def _get_bundled_extension_dir(self) -> str:
        if getattr(sys, "frozen", False):
            bundle_root = getattr(
                sys,
                "_MEIPASS",
                os.path.dirname(
                    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                ),
            )
            return os.path.join(bundle_root, "extension")

        return os.path.join(
            os.path.dirname(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            ),
            "extension",
        )

    def _coerce_string_key_dict(self, payload: object) -> dict[str, object] | None:
        if not isinstance(payload, dict):
            return None

        payload_dict = cast(dict[object, object], payload)
        return {str(key): value for key, value in payload_dict.items()}

    def _read_manifest_version(self, manifest_path: str) -> str:

        if not os.path.isfile(manifest_path):
            return ""

        try:
            with open(manifest_path, encoding="utf-8") as f:
                manifest_data = self._coerce_string_key_dict(cast(object, json.load(f)))
        except (OSError, ValueError):
            # A truncated or hand-edited manifest must read as "unknown" so the
            # next sync replaces the folder instead of failing forever.
            return ""

        if manifest_data is None:
            return ""

        return str(manifest_data.get("version", "")).strip()

    def _build_host_open_env(self) -> dict[str, str]:
        return host_open_env()

    def _open_with_system_handler(
        self, target: str, missing_opener_error: str
    ) -> OpenPathResult:
        if is_windows():
            opened, error = open_windows_system_target(target)
            if opened:
                return {"success": True}
            return {"success": False, "error": error or missing_opener_error}

        opened, error = open_on_host(target, missing_opener_error)
        if opened:
            return {"success": True}
        return {"success": False, "error": error}

    def _open_path_with_system_handler(self, path: str) -> OpenPathResult:
        normalized_path = os.path.abspath(path)
        return self._open_with_system_handler(
            normalized_path, msg("common.message.no_file_manager_opener_found")
        )

    def _normalize_selected_path(self, value: object) -> str:
        from urllib.parse import unquote, urlparse

        raw_value = str(value or "").strip()
        if not raw_value:
            return ""

        if raw_value.startswith("file://"):
            parsed = urlparse(raw_value)
            raw_value = unquote(parsed.path or "")

        return os.path.abspath(os.path.expanduser(raw_value))

    def _coerce_browse_directory(self, start_path: str = "") -> str:
        normalized_path = self._normalize_selected_path(start_path)
        if normalized_path and os.path.isdir(normalized_path):
            return normalized_path
        if normalized_path and os.path.isfile(normalized_path):
            return os.path.dirname(normalized_path)

        parent = os.path.dirname(normalized_path)
        if parent and os.path.isdir(parent):
            return parent

        return os.path.expanduser("~")

    def _run_picker_command(
        self,
        command: Sequence[str],
        env: dict[str, str] | None = None,
        *,
        multiple: bool = False,
    ) -> PickerCommandResult:
        """Run one picker. With `multiple` it prints one path per line, and
        `paths` holds them all."""
        import subprocess

        try:
            completed = subprocess.run(
                command,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
        except Exception as e:
            return {
                "success": False,
                "cancelled": False,
                "error": str(e),
                "stderr": "",
                "returncode": None,
            }

        stdout = str(completed.stdout or "").strip()
        stderr = str(completed.stderr or "").strip()

        if completed.returncode == 0:
            # Only "\n" ends a path here: a name can hold other line separators.
            lines = stdout.split("\n") if multiple else stdout.splitlines()[:1]
            selected_paths = [
                path for line in lines if (path := self._normalize_selected_path(line))
            ]
            if selected_paths:
                return {
                    "success": True,
                    "cancelled": False,
                    "path": selected_paths[0],
                    "paths": selected_paths,
                    "stderr": stderr,
                    "returncode": completed.returncode,
                }
            return {
                "success": False,
                "cancelled": True,
                "error": msg("internal.base.picker_completed_without_selected_path"),
                "stderr": stderr,
                "returncode": completed.returncode,
            }

        if completed.returncode in (1, 130):
            return {
                "success": False,
                "cancelled": True,
                "error": stderr or msg("internal.base.picker_cancelled"),
                "stderr": stderr,
                "returncode": completed.returncode,
            }

        return {
            "success": False,
            "cancelled": False,
            "error": stderr
            or msg(
                "internal.base.picker_exited_with_status",
                status=completed.returncode,
            ),
            "stderr": stderr,
            "returncode": completed.returncode,
        }

    def _desktop_portal_available(self, env: dict[str, str]) -> bool:
        import shutil
        import subprocess

        commands: list[list[str]] = []

        gdbus_path = shutil.which("gdbus")
        if gdbus_path:
            commands.append(
                [
                    gdbus_path,
                    "introspect",
                    "--session",
                    "--dest",
                    "org.freedesktop.portal.Desktop",
                    "--object-path",
                    "/org/freedesktop/portal/desktop",
                ]
            )

        busctl_path = shutil.which("busctl")
        if busctl_path:
            commands.append(
                [busctl_path, "--user", "status", "org.freedesktop.portal.Desktop"]
            )

        dbus_send_path = shutil.which("dbus-send")
        if dbus_send_path:
            commands.append(
                [
                    dbus_send_path,
                    "--session",
                    "--dest=org.freedesktop.portal.Desktop",
                    "--type=method_call",
                    "--print-reply",
                    "/org/freedesktop/portal/desktop",
                    "org.freedesktop.DBus.Peer.Ping",
                ]
            )

        for command in commands:
            try:
                completed = subprocess.run(
                    command,
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            except Exception:
                continue

            if completed.returncode == 0:
                return True

        return False

    def _should_continue_after_cancel(
        self, backend: BrowseBackend, result: PickerCommandResult
    ) -> bool:
        if not backend.get("continue_on_cancel_error"):
            return False

        stderr = str(result.get("stderr") or "").strip().lower()
        error = str(result.get("error") or "").strip().lower()
        details = f"{stderr}\n{error}"

        if not details.strip():
            return False

        known_failure_markers = backend.get("cancel_error_markers") or ()
        return any(marker.lower() in details for marker in known_failure_markers)

    def _build_linux_browse_backends(
        self,
        dialog_kind: str,
        directory: str,
        file_types: Sequence[str] = (),
        *,
        multiple: bool = False,
    ) -> list[BrowseBackend]:
        import shutil

        backends: list[BrowseBackend] = []
        clean_env = self._build_host_open_env()
        normalized_directory = self._coerce_browse_directory(directory)

        zenity_filters: list[str] = []
        kdialog_filter_parts: list[str] = []
        if dialog_kind != "directory":
            for file_type in file_types:
                label, _, raw_patterns = file_type.partition("(")
                patterns = raw_patterns.rstrip(")").replace(";", " ").strip()
                normalized_patterns = patterns if patterns not in {"*.*", ""} else "*"
                filter_label = label.strip() or msg("common.file_type.files")
                zenity_filters.append(
                    f"--file-filter={filter_label} | {normalized_patterns}"
                )
                kdialog_filter_parts.append(f"{filter_label} ({normalized_patterns})")

        zenity_path = shutil.which("zenity")
        if zenity_path:
            title = (
                t("common.file_picker.select_folder")
                if dialog_kind == "directory"
                else t("common.file_picker.select_file")
            )
            zenity_command = [
                zenity_path,
                "--file-selection",
                f"--title={title}",
                f"--filename={normalized_directory.rstrip(os.sep) + os.sep}",
            ]
            if dialog_kind == "directory":
                zenity_command.append("--directory")
            else:
                if multiple:
                    # The default separator "|" can be part of a file name.
                    zenity_command.extend(("--multiple", "--separator=\n"))
                zenity_command.extend(zenity_filters)

            if self._desktop_portal_available(clean_env):
                portal_env = clean_env.copy()
                portal_env["GTK_USE_PORTAL"] = "1"
                backends.append(
                    {
                        "name": "portal",
                        "command": list(zenity_command),
                        "env": portal_env,
                        "continue_on_cancel_error": True,
                        "cancel_error_markers": (
                            "org.freedesktop.portal.desktop",
                            "failed to talk to portal",  # i18n-ignore: text of other tools
                            "cannot open display",  # i18n-ignore: text of other tools
                            "no such name",  # i18n-ignore: text of other tools
                            "service unknown",  # i18n-ignore: text of other tools
                            "name has no owner",  # i18n-ignore: text of other tools
                        ),
                    }
                )
            backends.append(
                {
                    "name": "zenity",
                    "command": list(zenity_command),
                    "env": clean_env,
                }
            )

        kdialog_path = shutil.which("kdialog")
        if kdialog_path:
            if dialog_kind == "directory":
                kdialog_command = [
                    kdialog_path,
                    "--getexistingdirectory",
                    normalized_directory,
                ]
            else:
                filter_string = "\n".join(kdialog_filter_parts)
                kdialog_command = [
                    kdialog_path,
                    *(("--multiple", "--separate-output") if multiple else ()),
                    "--getopenfilename",
                    normalized_directory,
                    filter_string,
                ]

            backends.append(
                {
                    "name": "kdialog",
                    "command": kdialog_command,
                    "env": clean_env,
                }
            )

        return backends

    @overload
    def _browse_qt_dialog(
        self, dialog_kind: str, directory: str = "", file_types: Sequence[str] = ()
    ) -> str: ...

    @overload
    def _browse_qt_dialog(
        self,
        dialog_kind: str,
        directory: str = "",
        file_types: Sequence[str] = (),
        *,
        multiple: Literal[True],
    ) -> list[str]: ...

    def _browse_qt_dialog(
        self,
        dialog_kind: str,
        directory: str = "",
        file_types: Sequence[str] = (),
        *,
        multiple: bool = False,
    ) -> str | list[str]:
        """The path picked in the Qt dialog, or every path with `multiple`."""
        paths = self._qt_dialog_paths(dialog_kind, directory, file_types, multiple)
        return paths if multiple else next(iter(paths), "")

    def _qt_dialog_paths(
        self,
        dialog_kind: str,
        directory: str,
        file_types: Sequence[str],
        multiple: bool,
    ) -> list[str]:
        if not self.window:
            return []

        webview = self._load_webview_module()
        if webview is None:
            return []

        if dialog_kind == "directory":
            try:
                dialog_type = webview.FileDialog.FOLDER
            except AttributeError:
                dialog_type = webview.FOLDER_DIALOG
        else:
            try:
                dialog_type = webview.FileDialog.OPEN
            except AttributeError:
                dialog_type = webview.OPEN_DIALOG

        start_directory = self._coerce_browse_directory(directory)
        if file_types:
            result = self.window.create_file_dialog(
                dialog_type,
                allow_multiple=multiple,
                directory=start_directory,
                file_types=[_webview_file_type(entry) for entry in file_types],
            )
        else:
            result = self.window.create_file_dialog(
                dialog_type,
                allow_multiple=multiple,
                directory=start_directory,
            )
        return [
            path
            for item in result or ()
            if (path := self._normalize_selected_path(item))
        ]

    @overload
    def _browse_linux_dialog(
        self, dialog_kind: str, directory: str = "", file_types: Sequence[str] = ()
    ) -> str: ...

    @overload
    def _browse_linux_dialog(
        self,
        dialog_kind: str,
        directory: str = "",
        file_types: Sequence[str] = (),
        *,
        multiple: Literal[True],
    ) -> list[str]: ...

    def _browse_linux_dialog(
        self,
        dialog_kind: str,
        directory: str = "",
        file_types: Sequence[str] = (),
        *,
        multiple: bool = False,
    ) -> str | list[str]:
        """The path picked in the first Linux picker that works, or every path
        with `multiple`."""
        nothing: str | list[str] = [] if multiple else ""
        errors: list[str] = []

        for backend in (
            self._build_linux_browse_backends(
                dialog_kind, directory, file_types=file_types, multiple=True
            )
            if multiple
            else self._build_linux_browse_backends(
                dialog_kind, directory, file_types=file_types
            )
        ):
            result = (
                self._run_picker_command(
                    backend["command"], env=backend["env"], multiple=True
                )
                if multiple
                else self._run_picker_command(backend["command"], env=backend["env"])
            )
            if result.get("success"):
                return result.get("paths", []) if multiple else result.get("path", "")
            if result.get("cancelled"):
                if self._should_continue_after_cancel(backend, result):
                    errors.append(f"{backend['name']}: {result.get('error', '')}")
                    continue
                return nothing
            errors.append(f"{backend['name']}: {result.get('error', '')}")

        qt_result = (
            self._browse_qt_dialog(
                dialog_kind, directory=directory, file_types=file_types, multiple=True
            )
            if multiple
            else self._browse_qt_dialog(
                dialog_kind, directory=directory, file_types=file_types
            )
        )
        if qt_result:
            return qt_result

        if errors:
            print(f"[wLib] Linux chooser fallbacks failed: {'; '.join(errors)}")

        return nothing

    def get_extension_service_status(self) -> ExtensionServiceStatus:
        from core import extension_bridge

        status = self._probe_extension_service()
        # The local server answering says nothing about the browser side; the
        # bridge snapshot shows whether an extension is connected and logged in.
        status["bridge"] = extension_bridge.status_snapshot()
        return status

    def _probe_extension_service(self) -> ExtensionServiceStatus:
        import urllib.request

        request = urllib.request.Request(
            "http://127.0.0.1:8183/api/check?url=__ping__",
            headers={"User-Agent": "wLib-ExtensionStatus"},
        )
        # Never route this loopback probe through a configured HTTP proxy.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        try:
            with cast(
                URLResponseContext,
                opener.open(request, timeout=2),
            ) as response:
                if getattr(response, "status", None) != 200:
                    return {
                        "success": True,
                        "reachable": False,
                        "error": msg(
                            "extension.message.unexpected_status",
                            status=getattr(response, "status", "unknown"),
                        ),
                    }

                response_bytes = response.read()
                response_text = response_bytes.decode("utf-8")
                payload = self._coerce_string_key_dict(
                    cast(object, json.loads(response_text))
                )
                if payload is None or "exists" not in payload:
                    return {
                        "success": True,
                        "reachable": False,
                        "error": msg("extension.message.unexpected_response_payload"),
                    }

                return {"success": True, "reachable": True}
        except Exception as e:
            return {"success": True, "reachable": False, "error": str(e)}

    def _library_lc_screenshot_urls(self) -> list[str]:
        """Every LC screenshot URL a library game can show: stored or from the LC catalog."""
        from core.database import lc_screenshot_sources
        from core.game_lookup import lc_threads_screenshots

        sources = lc_screenshot_sources()
        urls = [url for _lc_url, stored in sources for url in stored]
        thread_ids = [
            lewdcorner.extract_thread_id(lc_url) for lc_url, _stored in sources
        ]
        for screens in lc_threads_screenshots(
            [thread_id for thread_id in thread_ids if thread_id]
        ).values():
            urls.extend(screens)
        return urls

    def _cover_cache_changed(self) -> None:
        self._schedule_steam_sync()
        self.cover_cards.wake()

    def _post_ui_event(self, name: str, detail: object = None) -> None:
        """Dispatch a window event on the page without waiting for it (design D5).

        Never call `window.evaluate_js()` for events: it waits until the page
        has run the script, so a busy, hidden or closed page stops the sender.
        """
        if self.window is None:
            return
        try:
            ui_events.post_event(name, detail)
        except Exception as exc:
            print(f"[wLib] Could not send the {name} event: {exc}")

    def _controller_presence_changed(self, present: bool | None) -> None:
        self._post_ui_event("wlib-controller-presence", {"present": present})

    LC_COVER_REFRESH_SECONDS: float = 15.0

    def _lc_cover_cached(self) -> None:
        """Reload the library after an LC cover copy, at most once per 15 s.

        The window shows no LC cover until then. A pass caches one LC cover
        every 5 s at most, so the reloads are grouped; the last one always runs."""
        import time

        with self._lc_cover_refresh_lock:
            if self._lc_cover_refresh_timer is not None:
                return
            wait = max(
                0.0,
                self._lc_cover_refreshed_at
                + self.LC_COVER_REFRESH_SECONDS
                - time.monotonic(),
            )

            def run() -> None:
                with self._lc_cover_refresh_lock:
                    self._lc_cover_refresh_timer = None
                    self._lc_cover_refreshed_at = time.monotonic()
                self._notify_card_copies_ready()

            timer = threading.Timer(wait, run)
            timer.daemon = True
            self._lc_cover_refresh_timer = timer
            timer.start()

    def _notify_card_copies_ready(self) -> None:
        # Device-local copies only: no sync or dirty marking, just a reload.
        self._post_ui_event("wlib-refresh-library")

    def _refresh_synced_library(self) -> None:
        self.cover_cache.wake()
        self._schedule_steam_sync()
        self._post_ui_event("wlib-refresh-library")

    def _on_sources_resolved(self, _changed_ids: list[int]) -> None:
        self._refresh_synced_library()

    def _on_own_covers(self) -> None:
        """Covers arrived or went with a sync: what setting one by hand does, once
        for many. The games keep their sources, so nothing is resolved again."""
        self.cover_cards.sweep()
        self.cover_cards.wake()
        self._refresh_synced_library()

    def _on_sync_pull(self) -> None:
        from core.source_choices import current_policy

        self._game_match_cache.clear()
        self._post_ui_event("wlib-field-orders-changed")
        self._invalidate_discover_index()
        self._download_queue.apply_policy()
        policy = current_policy()
        self._post_ui_event(
            "wlib-network-policy-changed",
            {
                "local_only": policy.local_only,
                "effective_sources_off": policy.effective_sources_off_list,
                "sources_off": [
                    site
                    for site in source_choices.BUILTIN_PROVIDER_ORDER
                    if site in policy.shared_sources_off
                ],
            },
        )
        self.source_resolver.enqueue(None)
        self._refresh_synced_library()

    def _match_review_generation(self) -> str:
        """The key of the usable index and the choices a review pass read ("" for none)."""
        if not self._catalog_enabled() or not self.discover_index.ready():
            return ""
        sha256 = self.catalog.installed_sha256()
        if not sha256 or not self.discover_index.is_current(sha256):
            return ""
        try:
            built = self.discover_index.path.stat().st_mtime_ns
        except OSError:
            return ""
        off = ",".join(sorted(source_choices.sites_off()))
        lc_enabled = lewdcorner.setting_enabled(database.get_setting("lc_enabled"))
        lc_plus = database.lc_plus_effective()
        return f"{sha256}|{built}|{off}|{int(lc_enabled)}|{int(lc_plus)}"

    def _on_discover_index_ready(self) -> None:
        """Runs on the index thread: start a review pass for a new generation."""
        self._set_discover_start()
        _ = self.match_review.request(self._match_review_generation())

    def _set_discover_start(self) -> None:
        """Store the start date of Discover's new games once: everything that
        the first catalog with dates holds counts as seen."""
        from core import catalog_discover, discover_seen

        key = database.DISCOVER_SEEN_START_SETTING
        try:
            if discover_seen.parse(database.get_setting(key)):
                return
            if newest := catalog_discover.added_until(self.discover_index.path):
                database.update_setting(key, newest)
        except sqlite3.Error as exc:
            # Until the next start, no game is new.
            print(f"[wLib] Could not store the start date of Discover: {exc}")

    def _scan_match_review(
        self, _generation: str, cancel: threading.Event, checked: Mapping[int, str]
    ) -> Iterator[ScanItem]:
        from core.match_review import scan_library

        return scan_library(
            self.discover_index.path, self._game_match_cache, cancel, checked
        )

    def _post_match_review_count(self, count: int) -> None:
        self._post_ui_event("wlib-match-review", {"count": count})

    def _invalidate_discover_index(self) -> None:
        """Rebuild the offline Discover index when effective provider choices change."""
        if not self._catalog_enabled():
            self.discover_index.remove()
            return
        sha256 = self.catalog.installed_sha256()
        if not sha256:
            self.discover_index.remove()
            return
        if self.discover_index.is_current(sha256):
            return
        self.discover_index.remove()
        threading.Thread(
            target=self.discover_index.ensure,
            args=(self.catalog.catalog_path, sha256),
            name="wlib-discover-index",
            daemon=True,
        ).start()

    def _apply_local_only_change(self, enabled: bool) -> None:
        """Apply a Local only policy toggle to running services and queued work."""
        if enabled:
            with self._update_lock:
                if self._update_running and self._update_automatic:
                    self._update_cancelled = True
        self._refresh_network_services(enabled)
        if not enabled and self._catalog_enabled():
            _ = self._start_catalog()

    def _refresh_network_services(self, blocked: bool) -> None:
        self._download_queue.apply_policy(local_only_changed=True)
        from core.downloads.torrents import supervisor as torrent_supervisor

        torrent_supervisor.apply_policy()
        if not blocked:
            self.cover_cache.wake()

    @staticmethod
    def _sources_resolved_once() -> bool:
        """True once every game had its first resolve pass and tag merge."""
        return (
            database.get_setting(SOURCES_RESOLVED_ONCE_SETTING) == "1"
            and database.get_setting(SOURCE_TAGS_MERGED_ONCE_SETTING) == "1"
        )

    def _mark_sources_resolved_once(self) -> None:
        if self._catalog_enabled():
            database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
            # Device-local: the first merge of LC, DLsite and VNDB tags ran.
            database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")

    def _record_f95_page_values(
        self,
        url: str,
        metadata: Mapping[str, object],
        *,
        enqueue: bool = True,
    ) -> list[int]:
        """Store F95 thread-page values in `game_source_state` with their read time."""
        return self._f95_pages().record_page_values(url, metadata, enqueue=enqueue)

    def _f95_pages(self) -> F95PageStore:
        """The F95 page steps, bound to this app's resolver and cover cache."""
        from core.sources.f95_checks import F95PageStore

        return F95PageStore(self.source_resolver, self.cover_cache.wake)

    def _fetch_added_game_metadata(
        self, game_id: int, normalized_url: str, needs_metadata_backfill: bool
    ) -> None:
        from core.source_choices import automatic_site_allowed

        try:
            if automatic_site_allowed("f95"):
                metadata_result = (
                    self._coerce_string_key_dict(
                        self.scraper.get_thread_metadata(normalized_url)
                    )
                    or {}
                )
                # Recheck policy before persisting so a late/stale response
                # after disabling F95 or enabling Local only is discarded.
                if metadata_result.get("success") and automatic_site_allowed("f95"):
                    _ = self._record_f95_page_values(
                        normalized_url, metadata_result, enqueue=False
                    )
                    _ = self._update_thread_edit_metadata_for_url(
                        normalized_url, metadata_result
                    )
                    if needs_metadata_backfill:
                        _ = self._backfill_missing_metadata_for_url(
                            normalized_url, metadata_result
                        )
        except Exception as e:
            print(f"Failed to fetch metadata for game {game_id}: {e}")
        finally:
            try:
                _ = self._fill_missing_f95_from_catalog([game_id])
            except Exception as e:  # catalog metadata is optional
                print(f"Failed to fill catalog metadata for game {game_id}: {e}")
            try:
                _ = self._fill_thread_details_from_catalog([game_id])
            except Exception as e:  # catalog details are optional
                print(f"Failed to fill catalog details for game {game_id}: {e}")
            try:
                _ = self.source_resolver.resolve_now([game_id])
            except Exception as e:  # source resolution is optional
                print(f"Failed to resolve sources for game {game_id}: {e}")
            self.cover_cache.wake()
            with self._metadata_lock:
                self._metadata_pending.discard(game_id)
            self._post_ui_event("wlib-refresh-library")

    def _has_update(
        self,
        current_version: object,
        remote_version: object,
        skipped_version: object = "",
    ) -> bool:
        # Mirrored by hasNewerVersion() in ui/src/utils/versionOrder.ts.
        return has_update(current_version, remote_version, skipped_version)

    def _is_actionable_remote_version(self, version: object | None) -> bool:
        return actionable_remote_version(version)

    def _build_scraper_error_payload(
        self, payload: object, fallback_message: str
    ) -> dict[str, str | bool]:
        from core.sources.f95_checks import build_scraper_error

        return build_scraper_error(payload, fallback_message)

    def _get_bulk_check_delay_seconds(self) -> int:
        from core.scraper import get_request_interval_seconds

        return get_request_interval_seconds()

    def _normalize_tags_csv(self, tags: object) -> str:
        from core.sources.f95_checks import normalize_tags_csv

        return normalize_tags_csv(tags)

    def _is_missing_text(self, value: object) -> bool:
        return not isinstance(value, str) or not value.strip()

    def _fill_empty_f95_tags_for_url(self, url: str, tags: object) -> list[int]:
        from core.sources.f95_checks import fill_empty_tags

        return fill_empty_tags(url, tags)

    def _backfill_missing_metadata_for_url(
        self, url: str, metadata: Mapping[str, object]
    ) -> int:
        """Give the games with ``url`` what a thread page read found.

        The page values become the F95 source's values and the source fields
        (cover, developer, engine, ...) follow `game-sources` at once, so a
        field the user set or cleared is kept. Empty tags are filled from the
        page. Returns the number of games that changed.
        """
        normalized_url = normalize_thread_url(url)
        if not normalized_url:
            return 0

        recorded_ids = self._record_f95_page_values(
            normalized_url, metadata, enqueue=False
        )
        engine_value = str(metadata.get("engine") or "").strip()
        tags_value = self._normalize_tags_csv(metadata.get("tags"))

        import sqlite3

        from core.database import get_connection
        from core.sources.identity import F95_NOT_TURNED_OFF_SQL, f95_off_marker

        updated_ids: set[int] = set()
        with closing(get_connection()) as conn:
            conn.row_factory = sqlite3.Row
            _ = conn.execute("BEGIN IMMEDIATE")
            cursor = conn.cursor()
            _ = cursor.execute(
                "SELECT id, engine, tags, tags_user_edited, user_f95_tags, source_tags, "
                + "metadata_locked, locked_fields FROM games WHERE f95_url = ? "
                + f"AND {F95_NOT_TURNED_OFF_SQL}",
                (normalized_url, f95_off_marker(normalized_url)),
            )
            games = cast(list[sqlite3.Row], cursor.fetchall())

            for game in games:
                fields: dict[str, str] = {}
                engine_current = str(cast(object, game["engine"]) or "").strip()
                tags_current = str(cast(object, game["tags"]) or "").strip()
                game_id = cast(object, game["id"])
                if not isinstance(game_id, int):
                    continue
                game_lock_row: dict[str, object] = {
                    "metadata_locked": cast(object, game["metadata_locked"]),
                    "locked_fields": cast(object, game["locked_fields"]),
                }

                # Older scrapes stored a non-engine prefix such as "VN" or a
                # placeholder; replace it. An empty engine follows the sources.
                if (
                    engine_value
                    and engine_current
                    and not database.is_field_locked(game_lock_row, "engine")
                    and (
                        self._is_missing_text(engine_current)
                        or normalize_prefix_label(engine_current) in NON_ENGINE_PREFIXES
                    )
                ):
                    fields["engine"] = engine_value
                tags_user_edited = bool(cast(object, game["tags_user_edited"]))
                others = parse_source_tags(cast(object, game["source_tags"]))
                if (
                    tags_value
                    and not tags_user_edited
                    and not database.is_field_locked(game_lock_row, "tags")
                    and only_other_source_tags(tags_current, others)
                ):
                    # The game has no tags of its own: the thread's tags come
                    # first, then the tags of its other sources.
                    tags, _, kept = merge_f95_tags(
                        split_tags(tags_current) or [],
                        None,
                        split_tags(tags_value) or [],
                        False,
                        split_tags(cast(object, game["user_f95_tags"])) or [],
                        others,
                    )
                    fields["tags"] = ", ".join(tags)
                    # The tags came from F95, so they are the F95 baseline too.
                    fields["f95_tags"] = tags_value
                    fields["user_f95_tags"] = ", ".join(kept)

                if fields:
                    set_clause = ", ".join(f"{key} = ?" for key in fields)
                    values: list[str | int] = list(fields.values()) + [game_id]
                    _ = cursor.execute(
                        f"UPDATE games SET {set_clause} WHERE id = ?", values
                    )
                    updated_ids.add(game_id)

            conn.commit()

        if tags_value:
            updated_ids.update(
                self._fill_empty_f95_tags_for_url(normalized_url, tags_value)
            )
        resolved = self.source_resolver.resolve_now(recorded_ids)
        updated_ids.update(resolved.visible_changed_ids)
        if resolved.visible_changed_ids:
            self.cover_cache.wake()
        return len(updated_ids)

    def _store_f95_rating_for_url(
        self, url: str, metadata: Mapping[str, object]
    ) -> dict[int, dict[str, object]]:
        """See `F95PageStore.store_rating()`."""
        return self._f95_pages().store_rating(url, metadata)

    def _resolve_now_for_undo(
        self, game_ids: Sequence[int], force_fields: frozenset[str] | None = None
    ) -> dict[int, dict[str, object]]:
        """See `F95PageStore.resolve_for_undo()`."""
        return self._f95_pages().resolve_for_undo(game_ids, force_fields)

    def _on_catalog_installed(self) -> None:
        """Runs on the catalog thread after a snapshot installs and once at startup."""
        _ = self.discover_index.ensure(
            self.catalog.catalog_path, self.catalog.installed_sha256()
        )
        # Catalog LC partners stay derived (game sources): never written here.
        if (
            self._catalog_enabled()
            and database.get_setting(CATALOG_F95_FILL_DONE_SETTING) != "1"
        ):
            from core.game_lookup import f95_thread_ratings

            built_at, _ = f95_thread_ratings(())
            if built_at:
                _ = self._fill_missing_f95_from_catalog(None)
                database.update_setting(CATALOG_F95_FILL_DONE_SETTING, "1")
        _ = self._fill_thread_details_from_catalog()
        self._compare_with_catalog()
        if self._catalog_enabled():
            from core.game_lookup import f95_thread_ratings

            built_at, _ = f95_thread_ratings(())
            on_done = (
                self._mark_sources_resolved_once
                if built_at and not self._sources_resolved_once()
                else None
            )
            self.source_resolver.enqueue(None, on_done=on_done)
        # In Auto, an extension that connected before the first catalog held
        # LC threads found nothing to read; check again now.
        self._start_lc_plus_detection("connect")

    def _compare_with_catalog(self) -> None:
        """Show newer versions in the installed catalog as updates.

        Sends no request and is no update check: the time of the last check
        and the next automatic one stay. During a check it only notes that a
        comparison is wanted.
        """
        from core.catalog_updates import compare_library
        from core.desktop_notify import build_update_summary, send_notification

        try:
            with self._catalog_compare_lock:
                with self._update_lock:
                    if self._update_running:
                        self._catalog_compare_wanted = True
                        return
                if not self._catalog_enabled() or read_frequency() == "off":
                    return
                found = compare_library()
            if not found.results:
                return
            self._refresh_synced_library()
            summary = build_update_summary(found.new_updates, ())
            if summary and database.get_setting("update_notifications") != "off":
                send_notification(*summary)
        except Exception as exc:
            print(f"[wLib] Comparing the catalog failed: {type(exc).__name__}: {exc}")

    def _end_update_run(self, outcome: str, error: str) -> None:
        """Let the next check start, and do the comparison that waited."""
        with self._update_lock:
            self._update_outcome = "cancelled" if self._update_cancelled else outcome
            self._update_error = "" if self._update_cancelled else error
            self._update_current = ""
            self._update_running = False
            wanted = self._catalog_compare_wanted
            self._catalog_compare_wanted = False
        if wanted:
            self._compare_with_catalog()

    def _fill_missing_f95_from_catalog(
        self, game_ids: Sequence[int] | None = None
    ) -> list[int]:
        """Fill empty F95 tags from the installed catalog (one-time pass / add-time).

        Developer, cover, engine, and rating now follow `game-sources` via
        `SourceResolveService`. This helper writes only ``tags`` and ``f95_tags``
        when the tag baseline is NULL, tags are empty, and the user has not
        edited tags. Never touches version. Returns changed IDs.
        """
        import sqlite3

        from core.database import get_connection
        from core.game_lookup import f95_thread_entries, f95_thread_ratings
        from core.sources.identity import f95_turned_off

        if not self._catalog_enabled():
            return []
        wanted = (
            sorted({int(game_id) for game_id in game_ids})
            if game_ids is not None
            else None
        )
        if wanted is not None and not wanted:
            return []
        built_at, _ = f95_thread_ratings(())
        if not built_at:
            return []

        where = "f95_url IS NOT NULL AND f95_url != ''"  # i18n-ignore: SQL
        params: list[object] = []
        if wanted is not None:
            marks = ",".join("?" for _ in wanted)
            where += f" AND id IN ({marks})"
            params.extend(wanted)

        changed_ids: list[int] = []
        with closing(get_connection()) as conn:
            conn.row_factory = sqlite3.Row
            _ = conn.execute("BEGIN IMMEDIATE")
            rows = cast(
                list[sqlite3.Row],
                conn.execute(
                    "SELECT id, f95_url, ignored_sources, tags, f95_tags, "
                    + "tags_user_edited, source_tags, metadata_locked, locked_fields "
                    + f"FROM games WHERE {where}",
                    params,
                ).fetchall(),
            )
            targets: list[tuple[sqlite3.Row, int, str]] = []
            for row in rows:
                game_id = cast(object, row["id"])
                thread_id = extract_thread_id(cast(object, row["f95_url"]))
                if (
                    not isinstance(game_id, bool)
                    and isinstance(game_id, int)
                    and thread_id
                    and not f95_turned_off(
                        {
                            "f95_url": cast(object, row["f95_url"]),
                            "ignored_sources": cast(object, row["ignored_sources"]),
                        }
                    )
                ):
                    targets.append((row, game_id, thread_id))
            if not targets:
                conn.rollback()
                return []

            entries = f95_thread_entries([thread_id for _, _, thread_id in targets])
            for row, game_id, thread_id in targets:
                entry = entries.get(thread_id)
                if not entry:
                    continue
                tags_val = self._normalize_tags_csv(entry.get("tags"))
                baseline = cast(object, row["f95_tags"])
                tags_user_edited = bool(cast(object, row["tags_user_edited"]))
                current_tags = str(cast(object, row["tags"]) or "")
                others = parse_source_tags(cast(object, row["source_tags"]))
                row_locks: dict[str, object] = {
                    "metadata_locked": cast(object, row["metadata_locked"]),
                    "locked_fields": cast(object, row["locked_fields"]),
                }
                if (
                    tags_val
                    and baseline is None
                    and not tags_user_edited
                    and not database.is_field_locked(row_locks, "tags")
                    and only_other_source_tags(current_tags, others)
                ):
                    tags, _, _ = merge_f95_tags(
                        split_tags(current_tags) or [],
                        None,
                        split_tags(tags_val) or [],
                        False,
                        (),
                        others,
                    )
                    _ = conn.execute(
                        "UPDATE games SET tags = ?, f95_tags = ? WHERE id = ?",
                        (", ".join(tags), tags_val, game_id),
                    )
                    changed_ids.append(game_id)

            if changed_ids:
                conn.commit()
            else:
                conn.rollback()

        if changed_ids:
            self._refresh_synced_library()
        return changed_ids

    def _start_lc_plus_detection(
        self,
        trigger: Literal["settings", "connect", "check_now"],
        *,
        allow_network_once: bool = False,
    ) -> None:
        from core import lewdcorner_plus
        from core.source_choices import automatic_site_allowed, site_enabled

        if trigger != "check_now":
            if not automatic_site_allowed("lc"):
                return
        elif not site_enabled("lc"):
            return
        lewdcorner_plus.start(trigger, allow_network_once=allow_network_once)

    def _lc_plus_turned_on(self) -> None:
        """A detection found Plus: fill Premium LC threads in the background."""
        threading.Thread(
            target=self._apply_lc_setting_change,
            kwargs={"turned_on": True},
            daemon=True,
        ).start()

    def _apply_lc_setting_change(self, *, turned_on: bool) -> None:
        """Re-resolve source fields; LC partners become derived offers, never writes."""
        if turned_on:
            _ = self._fill_thread_details_from_catalog()
        self.source_resolver.enqueue(None)

    def _dlsite_preview(self, read: PurchaseRead) -> dict[str, object]:
        from core import dlsite_import

        return dlsite_import.build_preview(
            read.games, read.other_works, database.get_all_games()
        )

    def _dlsite_read_stored(self, read: PurchaseRead) -> dict[str, object]:
        """After a purchase read is stored: merge values into owned games, build the preview."""
        from core import dlsite_import

        changed = dlsite_import.record_purchase_values(read.games, read.read_at)
        if changed:
            self.source_resolver.enqueue(changed)
        return self._dlsite_preview(read)

    def _dlsite_session_changed(self) -> None:
        """Sign-in or sign-out: purchase values and download sites change."""
        self.source_resolver.enqueue(None)

    def _apply_sources_off_change(self, sites: frozenset[str]) -> int:
        """Re-pick the latest version and re-resolve after sites turned on or off.

        Games with a thread or link on one of `sites` get their legacy
        version and status columns again from their state rows; every game is
        resolved again, since catalog groups add sources from any site. No
        toast: the library just refreshes. Returns the games whose columns
        changed.
        """
        import sqlite3

        changed: list[int] = []
        try:
            changed = database.repick_latest_for_sites(sites)
        except sqlite3.Error as exc:
            print(f"[wLib] Applying the source choice failed: {type(exc).__name__}")
        self.source_resolver.enqueue(None)
        if changed:
            self._refresh_synced_library()
        return len(changed)

    def _fill_thread_details_from_catalog(self, game_ids: Sequence[int] = ()) -> int:
        """Apply catalog details while preserving values the user changed."""
        import sqlite3

        from core import lewdcorner
        from core.database import get_connection, get_setting, update_setting
        from core.f95zone import extract_thread_id
        from core.game_lookup import (
            combined_thread_entry,
            f95_thread_details,
            f95_thread_entries,
            lc_thread_entries,
        )
        from core.sources.identity import f95_turned_off, uses_source
        from core.thread_details import (
            BASELINE_COLUMN,
            LC_FILL_FIELDS,
            THREAD_DETAIL_FIELDS,
            merge_thread_details,
        )

        # Shared metadata fields (title, developer, cover_image_path, rating,
        # engine, overview, original_title, language) are owned by
        # SourceResolveService; this pass handles non-resolver fields only.
        non_resolver_detail_fields = ("aliases", "external_links")
        # LC tags join the tag merge of the resolve pass (multi-source-tags).
        non_resolver_lc_fields = ("version", "thread_completed")

        if not self._catalog_enabled():
            return 0
        snapshot_sha = self.catalog.installed_sha256()
        if not snapshot_sha:
            return 0
        new_snapshot = get_setting(CATALOG_DETAILS_FILL_SETTING) != snapshot_sha
        columns = ", ".join(
            (
                "id",
                "title",
                "play_status",
                "update_checks_off",
                "f95_url",
                "lc_url",
                "lc_mode",
                "ignored_sources",
                "tags",
                "tags_user_edited",
                "f95_tags",
                "user_f95_tags",
                "source_tags",
                database.METADATA_LOCKED_COLUMN,
                database.LOCKED_FIELDS_COLUMN,
                BASELINE_COLUMN,
                *THREAD_DETAIL_FIELDS,
                *LC_FILL_FIELDS,
                *database.THREAD_STATE_COLUMNS,
                database.THREAD_STATES_AT_COLUMN,
            )
        )
        where = "(f95_url != '' OR lc_url != '')"  # i18n-ignore: SQL
        params: list[object] = []
        if not new_snapshot:
            wanted = sorted({int(game_id) for game_id in game_ids})
            marks = ",".join("?" for _ in wanted)
            where += f" AND (lc_url != '' OR {BASELINE_COLUMN} IS NULL" + (
                f" OR id IN ({marks}))" if wanted else ")"
            )
            params.extend(wanted)

        changed = 0
        abandoned: list[dict[str, object]] = []
        state_ids: list[int] = []
        with closing(get_connection()) as conn:
            conn.row_factory = sqlite3.Row
            _ = conn.execute("BEGIN IMMEDIATE")
            rows = cast(
                list[sqlite3.Row],
                conn.execute(
                    f"SELECT {columns} FROM games WHERE {where}", params
                ).fetchall(),
            )
            games = [
                {str(key): cast(object, row[key]) for key in row.keys()} for row in rows
            ]
            # A game that turned its F95 thread off gets no F95 details.
            f95_ids = [
                "" if f95_turned_off(game) else extract_thread_id(game.get("f95_url"))
                for game in games
            ]
            lc_ids = [
                lewdcorner.extract_thread_id(game.get("lc_url"))
                if uses_source(game, "lc")
                else ""
                for game in games
            ]
            details = f95_thread_details(
                [int(thread_id) for thread_id in f95_ids if thread_id.isdigit()]
            )
            lc_entries = lc_thread_entries(lc_ids)
            # Every F95 game: its catalog prefixes give the thread states.
            f95_entries = f95_thread_entries([f95 for f95 in f95_ids if f95])
            # All rows share one policy while this transaction holds the
            # write lock. Avoid opening the settings database per LC pair.
            from core.metadata_preferences import read_field_orders

            field_orders = read_field_orders() if lc_entries else {}
            for game, f95_id, lc_id in zip(games, f95_ids, lc_ids, strict=True):
                f95 = details.get(int(f95_id)) if f95_id.isdigit() else None
                f95_entry = f95_entries.get(f95_id, {})
                combined: dict[str, object] = (
                    {key: f95[key] for key in non_resolver_detail_fields if key in f95}
                    if f95
                    else {}
                )
                lc_entry = lc_entries.get(lc_id)
                game_id = int(str(game["id"]))
                if lc_entry:
                    entry = combined_thread_entry(
                        f95_entry, lc_entry, field_orders=field_orders
                    )
                    for key in non_resolver_detail_fields:
                        if not combined.get(key) and entry.get(key):
                            combined[key] = entry[key]
                    for field in non_resolver_lc_fields:
                        value = entry.get(field)
                        if value is not None and (
                            value != "" or field == "thread_completed"
                        ):
                            combined[field] = (
                                int(bool(value))
                                if field == "thread_completed"
                                else value
                            )
                updates = merge_thread_details(game, combined) if combined else {}
                baseline = game.get("f95_tags")
                if (
                    f95_entry
                    and "tags" not in updates
                    and not database.is_field_locked(game, "tags")
                    and isinstance(baseline, str)
                    and not baseline.strip()
                ):
                    merged = fill_empty_f95_tags(
                        split_tags(game.get("tags")) or [],
                        [],
                        split_tags(f95_entry.get("tags")) or [],
                        split_tags(game.get("user_f95_tags")) or [],
                        parse_source_tags(game.get("source_tags")),
                    )
                    if merged is not None:
                        tags, f95_tags, kept = merged
                        updates.update(
                            tags=", ".join(tags),
                            f95_tags=", ".join(f95_tags),
                            user_f95_tags=", ".join(kept),
                        )
                # F95 data decides for a game on both sites. A game that becomes
                # newly abandoned here is reported once, as a toast.
                states = database.site_thread_states(
                    game,
                    database.thread_states_from(f95_entry),
                    database.thread_states_from(lc_entry) if lc_entry else None,
                )
                state_fields, newly_abandoned = database.thread_state_fields(
                    game, states
                )
                if newly_abandoned:
                    abandoned.append(
                        {"id": game_id, "title": str(game.get("title") or "")}
                    )
                updates = {**updates, **state_fields}
                if updates:
                    assignments = ", ".join(f"{column} = ?" for column in updates)
                    _ = conn.execute(
                        f"UPDATE games SET {assignments} WHERE id = ?",
                        (*updates.values(), game_id),
                    )
                    if database.LEGACY_STATE_COLUMNS & updates.keys():
                        state_ids.append(game_id)
                if updates and set(updates) != {BASELINE_COLUMN}:
                    changed += 1
            if state_ids:
                # The F95 and LC state rows follow the thread flags written here.
                _ = database.reconcile_source_state_in(state_ids, conn)
            conn.commit()
        if new_snapshot:
            update_setting(CATALOG_DETAILS_FILL_SETTING, snapshot_sha)
        if abandoned:
            with self._abandoned_notices_lock:
                self._abandoned_notices.extend(abandoned)
        if changed:
            self._refresh_synced_library()
        return changed

    def _update_cancelled_now(self) -> bool:
        with self._update_lock:
            return self._update_cancelled

    def _refresh_f95_info_for_url(
        self, url: str, metadata: Mapping[str, object]
    ) -> dict[int, dict[str, object]]:
        """See `F95PageStore.refresh_info()`."""
        return self._f95_pages().refresh_info(url, metadata)

    def _update_thread_edit_metadata_for_url(
        self,
        url: str,
        metadata: Mapping[str, object],
        abandoned_ids: list[int] | None = None,
    ) -> list[int]:
        """See `core.sources.f95_checks.update_thread_edit_metadata()`."""
        from core.sources.f95_checks import update_thread_edit_metadata

        return update_thread_edit_metadata(url, metadata, abandoned_ids)

    def open_in_browser(self, url: object, kind: object = "page") -> OpenPathResult:
        """Open a URL in the configured browser or system opener (design D6).

        ``kind`` is ``"page"`` (default), ``"download"`` or ``"account"``; any
        other value counts as ``"page"``. Only page links use the private
        window switch.
        """
        import logging

        from core import browsers
        from core.database import get_setting
        from core.personal_bookmarks import PersonalBookmarkError, validate_web_url

        if not isinstance(url, str) or not url.strip():
            return {"success": False, "error": msg("common.message.url_required")}

        # Stored URLs can come from imports or personal bookmarks; revalidate
        # scheme, host, credentials and control characters before opening.
        try:
            validated_url, host = validate_web_url(url, error_code="invalid_url")
        except PersonalBookmarkError as exc:
            return {"success": False, "error": str(exc)}

        link_kind = (
            kind
            if isinstance(kind, str) and kind in ("page", "download", "account")
            else "page"
        )
        link_browser = str(get_setting("link_browser") or "").strip()
        link_browser_name = str(get_setting("link_browser_name") or "").strip()
        private = link_kind == "page" and get_setting("link_private_window") == "true"

        if not link_browser and not private:
            return self._open_with_system_handler(
                validated_url, msg("settings.message.no_browser_opener_found")
            )

        logger = logging.getLogger("wlib.browser")
        installed = browsers.list_browsers()
        if not link_browser:
            default_id = browsers.default_browser_id()
            browser = (
                browsers.find_browser(default_id, installed) if default_id else None
            )
            if browser is None:
                logger.warning(
                    "Browser open refused (%s, private=True): system default unknown",
                    link_kind,
                )
                return {
                    "success": False,
                    "error": (
                        msg(
                            "settings.message.could_not_identify_system_default_browser"
                        )
                    ),
                    "error_code": "default_browser_unknown",
                }
        else:
            browser = browsers.find_browser(link_browser, installed)
            if browser is None:
                display_name = link_browser_name or link_browser
                logger.warning(
                    "Browser open refused (%s, private=%s): %s (%s) is not installed",
                    link_kind,
                    private,
                    display_name,
                    link_browser,
                )
                return {
                    "success": False,
                    "error": (msg("settings.message.not_installed", name=display_name)),
                    "error_code": "browser_not_installed",
                }

        if private and browser.private_command is None:
            logger.warning(
                "Browser open refused (%s, private=True): %s has no private window option",
                link_kind,
                browser.name,
            )
            return {
                "success": False,
                "error": msg(
                    "settings.link_browser.has_no_private_window_option",
                    label=browser.name,
                ),
                "error_code": "private_window_unsupported",
            }

        argv = browsers.browser_argv(browser, validated_url, private=private)
        if is_windows():
            opened, error = launch_browser_on_windows(argv)
        else:
            opened, error = launch_browser_on_host(argv, label=browser.name)

        if opened:
            logger.info(
                "Opened %s link (%s) in %s (private=%s)",
                link_kind,
                host,
                browser.name,
                private,
            )
            return {"success": True}

        logger.warning(
            "Failed to start %s (%s, private=%s): %s",
            browser.name,
            link_kind,
            private,
            error,
        )
        return {
            "success": False,
            "error": (msg("settings.message.could_not_start", name=browser.name)),
            "error_code": "browser_launch_failed",
        }

    def _version_check_fields(
        self, game: Mapping[str, object], version: str
    ) -> dict[str, object]:
        from core.sources.f95_checks import version_check_fields

        return version_check_fields(game, version)

    def _update_check_running(self) -> bool:
        with self._update_lock:
            return self._update_running

    def _mark_update_try(self, at: float, *, worked: bool, automatic: bool) -> None:
        """Store when a full update check last worked and how it ended: the next
        automatic one waits longer after failures in a row, and after a cancel
        of an automatic one it waits like after a check that worked."""
        with self._update_lock:
            by_user = self._update_cancelled_by_user
            cancelled = self._update_cancelled
        try:
            values = {LAST_TRY_SETTING: database.iso_from_epoch(at)}
            if worked:
                values[FAILURES_SETTING] = "0"
            elif by_user and automatic:
                values[FAILURES_SETTING] = CANCELLED
            elif not cancelled:
                before = database.get_setting(FAILURES_SETTING) or ""
                count = int(before) if before.isdecimal() else 0
                values[FAILURES_SETTING] = str(min(count + 1, 99))
            database.update_settings(values)
        except Exception as exc:
            print(f"[wLib] Could not save the time of the update check: {exc}")

    def _notify_tray_check(self, error: str) -> None:
        """The end of a check from the tray that found nothing to report."""
        from core.desktop_notify import build_nothing_new, send_notification

        try:
            with self._update_lock:
                if self._update_cancelled:
                    return
                failed = sum(1 for item in self._update_results if item["error"])
                good = self._update_checked - failed
            if database.get_setting("update_notifications") != "off":
                send_notification(*build_nothing_new(good, failed, error))
        except Exception as exc:
            print(f"[wLib] Could not report the update check: {exc}")

    def _record_update_checks(
        self, outcomes: Mapping[int, database.UpdateCheckOutcome]
    ) -> None:
        """Store the per-game check times; a problem never fails the check."""
        try:
            database.record_update_checks(outcomes)
        except Exception as exc:
            print(f"[wLib] Failed to save update check times: {exc}")

    def check_all_updates(
        self,
        game_ids: Sequence[int] | None = None,
        refresh_info: bool = False,
        allow_network_once: object = False,
        *,
        automatic: bool = False,
        skip_muted: bool = False,
        from_tray: bool = False,
    ) -> dict[str, object]:
        """Start a background thread to check all games for updates.

        A library-wide check (no ``game_ids``), an ``automatic`` check and a
        check with ``skip_muted`` (sync) leave out muted games. A check
        for games the user chose checks them too.

        A check ``from_tray`` always ends with a notification, because the user
        sees no page.

        With ``refresh_info`` the pass also reads each F95 thread and
        refreshes the remote cover URL, the F95 rating and the F95 tags
        (merged with the user's tag changes). Each result entry then has
        ``info_changed`` and ``previous`` (the old values of the changed
        fields) for one Undo. Catalog-only (Ryuu) games are left out of such
        a pass.
        """
        from core.database import get_all_games, get_setting
        from core.network_policy import (
            explicit_network_scope,
            require_explicit_network_action,
        )
        from core.source_choices import local_only
        from core.sources import registry
        from core.sources.base import CheckOptions, CheckServices
        from core.sources.game_sources import sources_for_checks

        if automatic and local_only():
            return {
                "success": False,
                "error": msg("common.message.local_only_enabled_on_device"),
                "error_code": "local_only",
            }
        if not automatic:
            if blocked := require_explicit_network_action(
                action=(
                    msg("common.network_action.f95_info_refresh")
                    if refresh_info
                    else msg("common.network_action.update_check")
                ),
                site="f95" if refresh_info else "",
                allow_network_once=allow_network_once,
            ):
                return blocked
        allow_once = allow_network_once is True and not automatic

        wanted_ids: set[int] | None = None
        if game_ids is not None:
            wanted_ids = set()
            for raw_id in game_ids:
                try:
                    wanted_ids.add(int(str(raw_id)))
                except (TypeError, ValueError):
                    continue

        all_games_raw = get_all_games()
        others: list[dict[str, object]] = []
        if wanted_ids is not None:
            others = [
                game
                for game in all_games_raw
                if game.get("id") not in wanted_ids and not updates_muted(game)
            ]
            all_games_raw = [
                game
                for game in all_games_raw
                if isinstance(game.get("id"), int)
                and int(str(game.get("id"))) in wanted_ids
            ]
        muted_games: list[dict[str, object]] = []
        if game_ids is None or automatic or skip_muted:
            muted_games = [game for game in all_games_raw if updates_muted(game)]
            all_games_raw = [game for game in all_games_raw if not updates_muted(game)]

        lc_enabled = lewdcorner.setting_enabled(get_setting("lc_enabled"))
        catalog_enabled = self._catalog_enabled()
        checkers = registry.checkers(
            CheckServices(
                scraper=self.scraper,
                pages=self._f95_pages(),
                sources=sources_for_checks,
            )
        )
        selected_by_checker = [
            (
                checker,
                checker.select(
                    all_games_raw,
                    lc_enabled=lc_enabled,
                    catalog_enabled=catalog_enabled,
                    refresh_info=bool(refresh_info),
                ),
            )
            for checker in checkers
        ]
        # The automatic check counts from the last full one. Chosen games are
        # one too when they are all that can be checked (a first import).
        full = not refresh_info and not (
            others
            and any(
                checker.select(
                    others, lc_enabled=lc_enabled, catalog_enabled=catalog_enabled
                )
                for checker in checkers
            )
        )
        selected_by_site = {
            checker.site: bucket for checker, bucket in selected_by_checker
        }
        # Live-values checkers (VNDB, Steam) add no result rows, so a game
        # only they select would never count as checked.
        distinct_selected_ids = {
            int(str(game["id"]))
            for checker, bucket in selected_by_checker
            if bool(getattr(checker, "adds_results", True))
            for game in bucket
            if isinstance(game.get("id"), int)
        }
        first_f95_title = (
            str(selected_by_site["f95"][0].get("title") or "")
            if selected_by_site.get("f95")
            else ""
        )

        # Check-and-set in one critical section. _update_running stays True
        # until the worker exits (even after cancel), so runs never overlap.
        with self._update_lock:
            if self._update_running:
                return {
                    "success": False,
                    "error": msg("updates.message.update_check_already_in_progress"),
                }
            self._update_running = True
            self._update_cancelled = False
            self._update_cancelled_by_user = False
            self._update_automatic = bool(automatic)
            self._update_allow_once = allow_once
            self._update_outcome = "running"
            self._update_error = ""
            self._update_total = len(distinct_selected_ids)
            self._update_checked = 0
            # The callback fires after a game finishes, so show the game being checked now.
            self._update_current = (
                msg("updates.message.reading_lewdcorner")
                if selected_by_site.get("lc")
                else first_f95_title
            )
            self._update_results = []
            self._update_source_failures = []
            self._update_refresh_info = bool(refresh_info)
            self._update_delay_seconds = self._get_bulk_check_delay_seconds()

        # The effective version and status before the check: a release or a
        # status change is news only against these (a tracking change alone
        # never is, configure-independent-game-tracking).
        from core.sources.tracking import (
            check_baseline,
            finalize_check_results,
            new_update_titles,
        )

        def run_checks() -> None:
            outcome = "failed"
            error = msg("updates.message.update_check_interrupted_before_completion")
            # A notification says what the check found.
            notified = False
            worked = False
            sink = UpdateCheckSink(self, sync_bulk=True)
            # Games a live-values checker (VNDB, Steam) read.
            live_read_ids: set[int] = set()
            try:
                game_ids_to_check = {game.get("id") for game in all_games_raw}
                with self._catalog_compare_lock:
                    # Read again: a comparison with the catalog can have found
                    # and announced a version since the games were read.
                    baseline = check_baseline(
                        [
                            game
                            for game in get_all_games()
                            if game.get("id") in game_ids_to_check
                        ]
                    )
                options = CheckOptions(
                    game_ids=game_ids,
                    lc_enabled=lc_enabled,
                    catalog_enabled=catalog_enabled,
                    refresh_info=bool(refresh_info),
                    automatic=bool(automatic),
                    muted_games=muted_games,
                )
                feed_cursors: dict[str, str] = {}
                batch_error_payload: Mapping[str, object] = {}
                earlier: dict[str, Mapping[int, object]] = {}

                def _run_checkers() -> None:
                    nonlocal batch_error_payload
                    for checker, selected in selected_by_checker:
                        if self._update_cancelled_now():
                            return
                        if not allow_once and local_only():
                            return
                        run = checker.run(
                            selected,
                            sink,
                            replace(options, earlier_results=dict(earlier)),
                        )
                        earlier[checker.site] = run.game_results
                        if not getattr(checker, "adds_results", True):
                            live_read_ids.update(run.game_results)
                        feed_cursors.update(run.feed_cursors)
                        if run.batch_error:
                            batch_error_payload = run.batch_error_payload

                if allow_once:
                    with explicit_network_scope():
                        _run_checkers()
                else:
                    _run_checkers()

                if self._update_cancelled_now():
                    return
                with self._update_lock:
                    # Results show the tracked version of explicit policies.
                    tracking_events = finalize_check_results(
                        self._update_results, baseline
                    )
                batch_error = bool(batch_error_payload)

                # A cancelled check keeps the old cursors, so the next check
                # reads the same feed items again.
                if not self._update_cancelled_now():
                    lewdcorner_updates.save_feed_cursors(feed_cursors)

                # A full pass postpones the next automatic check as long as at least
                # one game was checked; a deleted thread or one timeout must not make
                # every launch re-check the library. All-failed passes (offline,
                # blocked, logged out) stay due.
                with self._update_lock:
                    ran_through = (
                        not self._update_cancelled
                        and not batch_error
                        and self._update_checked == self._update_total
                    )
                    completed = ran_through and all(
                        not result["error"] for result in self._update_results
                    )
                    postpone_next_check = (full and ran_through) and (
                        completed
                        or any(not result["error"] for result in self._update_results)
                    )
                worked = postpone_next_check
                if postpone_next_check:
                    from core.database import update_setting

                    try:
                        update_setting("last_update_check", database.local_now_iso())
                    except Exception as e:
                        print(f"[wLib] Failed to update last_update_check setting: {e}")
                if completed:
                    outcome = "completed"
                    error = ""
                elif batch_error:
                    error = str(
                        batch_error_payload.get("error")
                        or msg("updates.message.batch_update_check_failed")
                    )
                elif any(result["error"] for result in self._update_results):
                    error = msg("updates.message.some_games_could_not_checked")
                if ran_through:
                    from core.database import get_setting
                    from core.desktop_notify import (
                        build_update_summary,
                        send_notification,
                    )

                    updated_titles = new_update_titles(
                        self._update_results, baseline, tracking_events
                    )
                    completed_titles = [
                        str(result["title"])
                        for result in self._update_results
                        if result.get("newly_finished") and not result.get("error")
                    ] + tracking_events.finished
                    abandoned_titles = [
                        str(result["title"])
                        for result in self._update_results
                        if result.get("newly_abandoned") and not result.get("error")
                    ] + tracking_events.abandoned
                    summary = build_update_summary(
                        updated_titles, completed_titles, abandoned_titles
                    )
                    with self._update_lock:
                        notify = not self._update_cancelled and (
                            automatic or from_tray or not self._window_focused
                        )
                    notified = bool(summary)
                    if (
                        notify
                        and summary
                        and get_setting("update_notifications") != "off"
                    ):
                        send_notification(*summary)
            except Exception as e:
                error = msg("updates.message.update_check_failed", reason=e)
            finally:
                # An info refresh reads only F95, so it is no full check. Saved
                # before the check ends, so the page's last refresh shows it.
                if not refresh_info:
                    with self._update_lock:
                        checked: dict[int, database.UpdateCheckOutcome] = {
                            int(str(result["id"])): update_check_outcome(result)
                            for result in self._update_results
                        }
                    for game_id in live_read_ids - distinct_selected_ids:
                        checked[game_id] = "checked"
                    self._record_update_checks(checked)
                outcomes = sink.health.outcomes()
                failures = [dict(item) for item in sink.health.source_failures()]
                if outcomes:
                    try:
                        pending = database.write_source_health(outcomes, bulk=True)
                        self._post_ui_event("wlib-source-health", {"pending": pending})
                    except Exception as exc:
                        print(f"[wLib] Failed to save source health: {exc}")
                if full or automatic:
                    self._mark_update_try(
                        time.time(), worked=worked, automatic=automatic
                    )
                if from_tray and not notified:
                    self._notify_tray_check(error)
                with self._update_lock:
                    self._update_source_failures = failures
                    self.cover_cache.wake()
                self._end_update_run(outcome, error)

        thread = threading.Thread(target=run_checks, daemon=True)
        try:
            thread.start()
        except Exception as exc:
            self._end_update_run(
                "failed",
                msg("updates.message.update_check_failed_to_start", reason=exc),
            )
            return {
                "success": False,
                "error": msg(
                    "updates.message.update_check_failed_to_start", reason=exc
                ),
            }
        with self._update_lock:
            total = self._update_total
            delay_seconds = self._update_delay_seconds
        return {
            "success": True,
            "total": total,
            "delay_seconds": delay_seconds,
        }

    def get_available_runners(self) -> dict[str, object]:
        """Find Wine/Proton in wLib, Steam and Lutris installations."""
        if not is_linux():
            return {"success": True, "runners": []}

        import os
        from pathlib import Path

        runners: list[dict[str, str]] = []
        seen: set[str] = set()

        def add_runner(name: str, path: str, resolved_path: str | None = None) -> None:
            real_path = os.path.realpath(resolved_path or path)
            if real_path not in seen:
                seen.add(real_path)
                runners.append({"name": name, "path": path})

        # Check system wine
        system_wine = host_which("wine")
        if system_wine:
            add_runner(msg("settings.message.system_wine"), "wine", system_wine)
        runners.extend(
            [
                {"name": "GE-Proton (latest)", "path": "GE-Proton"},
                {"name": "UMU-Proton", "path": "UMU-Proton"},
            ]
        )

        proton_dir = get_proton_dir()
        if os.path.exists(proton_dir):
            try:
                proton_entries = sorted(os.listdir(proton_dir))
            except OSError as e:
                # An unreadable proton folder must not fail the whole listing.
                print(f"[wLib] Could not read {proton_dir}: {e}")
                proton_entries = []
            for entry in proton_entries:
                full_path = os.path.join(proton_dir, entry)
                if os.path.isdir(full_path):
                    proton_exec = os.path.join(full_path, "proton")
                    if os.path.exists(proton_exec):
                        add_runner(entry, proton_exec)

        home = Path(os.path.expanduser("~"))
        steam_runners: list[Path] = []
        for root in (
            ".steam/root",
            ".steam/steam",
            ".local/share/Steam",
            ".var/app/com.valvesoftware.Steam/data/Steam",
            ".var/app/com.valvesoftware.Steam/.local/share/Steam",
        ):
            steam_runners.extend((home / root).glob("compatibilitytools.d/*/proton"))
            steam_runners.extend((home / root).glob("steamapps/common/Proton*/proton"))
        for path in sorted(
            steam_runners, key=lambda path: (path.parent.name, str(path))
        ):
            if path.is_file():
                add_runner(f"{path.parent.name} (Steam)", str(path))

        lutris_runners: list[Path] = []
        for root in (
            ".local/share/lutris/runners/wine",
            ".var/app/net.lutris.Lutris/data/lutris/runners/wine",
        ):
            lutris_runners.extend((home / root).glob("*/bin/wine"))
        for path in sorted(lutris_runners, key=lambda path: path.parent.parent.name):
            if path.is_file():
                add_runner(f"{path.parent.parent.name} (Lutris)", str(path))

        return {"success": True, "runners": runners}

    def _schedule_steam_sync(self) -> None:
        if self.steam_sync is not None:
            self.steam_sync.schedule()

    def _build_download_queue(self, download_manager: DownloadManager) -> DownloadQueue:
        """Build the download queue and restore its saved rows."""
        from core import power
        from core.downloads import torrents
        from core.downloads.queue import DownloadQueue
        from core.downloads.workers import BrowserWorker, HostWorker, TorrentWorker

        def fetch_for(rpdl_id: int) -> Callable[[], bytes]:
            return lambda: self._fetch_checked_rpdl_torrent(rpdl_id)

        queue = DownloadQueue(
            [
                HostWorker(download_manager, self._update_downloads.relink),
                TorrentWorker(lambda: torrents.supervisor, fetch_for),
                BrowserWorker(),
            ],
            running_games=self.get_running_games,
            on_battery=power.on_battery,
            close_browser_window=self._update_downloads.close_browser_window,
            on_attention=self._background.on_attention,
            on_change=self._background.on_change,
        )
        self._update_downloads.queue = queue
        try:
            queue.load()
        except Exception as exc:
            print(f"[wLib] Download queue startup failed: {type(exc).__name__}")
        try:
            from core.downloads import roots as download_roots

            in_use = queue.in_use_roots() | torrents.supervisor.in_use_roots()
            _ = download_roots.forget_unused(in_use)
        except Exception as exc:
            print(f"[wLib] Download roots cleanup failed: {type(exc).__name__}")
        return queue

    def _prune_unused_download_roots(self) -> None:
        """Forget remembered non-current available roots that no longer hold jobs."""
        if not hasattr(self, "_download_queue"):
            return
        from pathlib import Path

        from core.downloads import roots as download_roots
        from core.downloads.torrents import supervisor as torrent_supervisor

        torrent_roots: set[Path] = (
            torrent_supervisor.in_use_roots()
            if hasattr(torrent_supervisor, "in_use_roots")
            else set()
        )
        in_use = self._download_queue.in_use_roots() | torrent_roots
        _ = download_roots.forget_unused(in_use)

    def get_running_games(self) -> list[int]:
        games = set(self.launcher.get_running_games())
        if is_linux():
            from core.steam_runner import running_games

            games.update(running_games())
        return sorted(games)

    @contextmanager
    def _tracked_launch(self, game_id: int | None) -> Generator[threading.Event]:
        """Count a launch as running work from its start until nothing of it
        runs: the game, its automatic save backup and its After exit commands.

        The caller sets the event itself when no tracked game started.
        """
        done = threading.Event()
        if game_id is not None:
            with self._game_sessions_lock:
                self._game_sessions[done] = game_id
        try:
            yield done
        except BaseException:
            done.set()
            raise

    def _tracked_games(self) -> list[int]:
        """Games that this process started and still counts. Games of a Steam
        shortcut have their own process, which records their playtime."""
        with self._game_sessions_lock:
            # By event, not by game: a refused second launch must not end the first.
            self._game_sessions = {
                done: game_id
                for done, game_id in self._game_sessions.items()
                if not done.is_set()
            }
            sessions = set(self._game_sessions.values())
        return sorted(sessions | set(self.launcher.get_running_games()))

    def _version_game(
        self, game_id: int, target_id: object
    ) -> dict[str, object] | None:
        """Resolve only stored versions of this game, leaving its default unchanged."""
        from core.database import (
            default_target_version,
            game_as_launched,
            get_game,
            get_game_launch_target,
            is_version_launch_target,
        )

        game = get_game(game_id)
        if game is None:
            return None
        if target_id is None:
            # The default can be an older part than the installed release.
            return {**game_as_launched(game), "version": default_target_version(game)}
        tid = self._coerce_db_id(target_id)
        target = get_game_launch_target(tid) if tid else None
        if (
            not target
            or target["game_id"] != game_id
            or not is_version_launch_target(target)
        ):
            return None
        return {
            **game_as_launched(game, target["exe_path"]),
            "version": target["version"],
        }

    def _tool_game(
        self, game_id: object, target_id: object = None
    ) -> tuple[int, str, str] | None:
        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None:
            return None
        row = self._version_game(coerced_id, target_id)
        if row is None:
            return None
        try:
            return coerced_id, game_tool_folder(row), str(row.get("exe_path") or "")
        except ValueError:
            return coerced_id, "", ""

    def _plain_wine_binary(self, target: RuntimeInstallTarget) -> str | None:
        """The Wine build a plain Wine target selects, like the launcher runs it.

        A path (such as a Lutris or custom build) is used as it is; a bare name
        such as the default `wine` is looked up on the host PATH. None when
        the build is missing or not executable (also on the Flatpak host), so
        callers can say that Wine is not installed before any work starts.
        """
        runner = target["proton_path"] or "wine"
        if os.sep in runner:
            runner = os.path.abspath(runner)
        return host_which(runner)

    def _winetricks_command(
        self, target: RuntimeInstallTarget, env: dict[str, str]
    ) -> tuple[list[str], dict[str, str]]:
        if target["is_proton"]:
            from core.umu import build_umu_invocation, resolve_codename

            runner = resolve_codename(target["proton_path"])
            folder = runner if os.path.isdir(runner) else os.path.dirname(runner)
            if not os.path.isfile(os.path.join(folder, "protonfixes", "winetricks")):
                raise ValueError(msg("game.message.pick_ge_proton_with_winetricks"))
            return build_umu_invocation(
                "winetricks",
                prefix=target["base_prefix"],
                runner=runner,
                environment=env,
            )
        # Winetricks runs the selected Wine build, like winecfg, the RTP
        # installer and the launcher, so one prefix never gets two Wines.
        wine = self._plain_wine_binary(target)
        if not wine:
            raise ValueError(msg("game.message.wine_not_installed"))
        path = host_which("winetricks")
        if not path:
            raise ValueError(msg("game.message.winetricks_not_installed"))
        env = dict(env)
        env["WINE"] = wine
        # Wine builds ship wineserver beside wine; otherwise use the one on PATH.
        wineserver = host_which(
            os.path.join(os.path.dirname(wine), "wineserver")
        ) or host_which("wineserver")
        if wineserver:
            env["WINESERVER"] = wineserver
        else:
            _ = env.pop("WINESERVER", None)
        return [path], env

    def _prefix_tool_conflict(
        self, prefix: str, game_id: int | None = None
    ) -> str | None:
        # The caller holds _status_lock while reserving the game in Launcher.
        if game_id is not None:
            conflict = self._game_busy_reason(game_id)
            if conflict:
                return conflict
        if not prefix:
            return None
        if self._prefix_tool_running() and prefix == self._prefix_tool_prefix:
            return msg(
                "game.message.open_on_wine_prefix",
                name=self._prefix_tool_name,
            )
        # winetricks and the RTP setups end with wineserver -k, which kills the game.
        if (
            self._deps_install_status["running"] and prefix == self._deps_install_prefix
        ) or (
            self._rtp_install_status["running"] and prefix == self._rtp_install_prefix
        ):
            return msg("game.message.wine_runtime_install_running_on_prefix")
        return None

    @contextmanager
    def _save_operation(self, game_id: int, writes: bool = False) -> Generator[None]:
        """Allow one backup/import/restore per game at a time.

        Writing operations also refuse while the game runs: it would overwrite
        the restored saves when it quits. _status_lock serializes this with
        the launcher's reservation, which refuses launching meanwhile.
        """
        from core.game_saves import (
            GameSavesError,
            SaveBackupsMovingError,
            SaveOperationBusyError,
        )
        from core.save_backup_folder import MSG_MOVING

        with self._status_lock, self._saves_busy_lock:
            if self._save_backup_mover.moving():
                raise SaveBackupsMovingError(MSG_MOVING)
            if game_id in self._saves_busy:
                raise SaveOperationBusyError(
                    msg("tools.message.save_operation_already_running_for_game")
                )
            if writes and game_id in self.get_running_games():
                raise GameSavesError(
                    msg("tools.message.close_game_before_changing_saves")
                )
            if writes:
                files_busy = self._game_files_busy_reason(game_id)
                if files_busy:
                    raise GameSavesError(files_busy)
            self._saves_busy.add(game_id)
            if writes:
                self._saves_writing.add(game_id)
        try:
            yield
        finally:
            with self._saves_busy_lock:
                self._saves_busy.discard(game_id)
                self._saves_writing.discard(game_id)

    def _wait_for_auto_backup(self, game_id: int) -> bool:
        """Wait while the automatic backup of this game runs. False when none does."""
        with self._saves_busy_lock:
            running = self._auto_backups.get(game_id)
        if running is None:
            return False
        _ = running.wait()
        return True

    @contextmanager
    def _launch_save_operation(self, game_id: int) -> Generator[None]:
        """`_save_operation` for a launch: an automatic backup ends first."""
        while self._wait_for_auto_backup(game_id):
            pass
        with self._save_operation(game_id):
            yield

    @contextmanager
    def _exit_save_operation(self, game_id: int) -> Generator[None]:
        """`_save_operation` for the automatic backup after an exit.

        It waits for a move and for the user's own operation on this game,
        and a launch of the game waits for it. When the game runs again after
        that wait, there is no backup: the game can be writing its saves.
        """
        from core.game_launch import is_starting
        from core.game_saves import GameRunsAgainError

        ended = threading.Event()
        waited = False
        while True:
            waited = waited or self._save_backup_mover.moving()
            _ = self._save_backup_mover.wait_idle()
            if waited and (is_starting(game_id) or game_id in self.get_running_games()):
                raise GameRunsAgainError(msg("tools.message.game_runs_again"))
            with self._status_lock, self._saves_busy_lock:
                if (
                    not self._save_backup_mover.moving()
                    and game_id not in self._saves_busy
                ):
                    self._saves_busy.add(game_id)
                    self._auto_backups[game_id] = ended
                    break
            waited = True
            time.sleep(0.2)
        try:
            yield
        finally:
            with self._saves_busy_lock:
                self._saves_busy.discard(game_id)
                _ = self._auto_backups.pop(game_id, None)
            ended.set()

    def _saves_game_state(
        self, game_id: object, version_exe: str = ""
    ) -> tuple[int, dict[str, object], str, list[dict[str, object]]] | None:
        """(id, row, effective folder, detected) from the stored row, or None."""
        from core.database import game_as_launched, get_game
        from core.game_saves import resolve_game_saves_folder

        coerced_id = self._coerce_db_id(game_id)
        if coerced_id is None:
            return None
        row = get_game(coerced_id)
        if row is None:
            return None
        row = game_as_launched(row, version_exe)
        effective, locations = resolve_game_saves_folder(row, coerced_id)
        detected: list[dict[str, object]] = [dict(location) for location in locations]
        return coerced_id, row, effective, detected

    def _game_files_busy_reason(
        self, game_id: int, *, ignore_move: bool = False
    ) -> str | None:
        """The uninstall, move or copy that uses the game's folder, or None.

        Caller holds _status_lock. Takes no other Api lock, so the mod tool and
        save checks can call it while they hold their own locks.
        """
        from core.game_files import UNINSTALLING_BUSY

        if game_id in self._uninstalling:
            return UNINSTALLING_BUSY
        if game_id in self._removing:
            return msg("game.message.game_removed_from_library")
        if not ignore_move and (queued := self._game_moves.busy_reason(game_id)):
            return queued
        if game_id in self._web_media_jobs:
            from core.web_video import WEB_MEDIA_BUSY

            return WEB_MEDIA_BUSY
        if game_id in self._mod_jobs:
            from core.game_mods import MODS_BUSY

            return MODS_BUSY
        return None

    def _recover_mod_changes(self) -> None:
        """At start: undo each mod change that a crash or power loss stopped."""
        from core.host_platform import MOD_CHANGES_FILE, get_data_dir

        # Every mod change is registered before the first rename. A device
        # with no registry has nothing to recover and needs no mod engine.
        if not os.path.isfile(os.path.join(get_data_dir(), MOD_CHANGES_FILE)):
            return
        from core.database import get_game
        from core.game_mods import RecoveredChange, recover_pending_changes

        def repaired(change: RecoveredChange) -> None:
            row = None
            with suppress(Exception):
                row = get_game(change.game_id)
            title = str((row or {}).get("title") or msg("common.message.a_game"))
            with self._status_lock:
                self._mod_notices.append(
                    {
                        "game_id": change.game_id,
                        "title": title,
                        "complete": change.complete,
                    }
                )

        try:
            _ = recover_pending_changes(repaired)
        except Exception as exc:
            print(f"[wLib] Mod recovery failed: {exc}")

    def _set_web_media_converter(self, converter: Converter | None) -> None:
        self._web_media_converter = converter

    def _web_media_shutdown(self) -> None:
        """Stop a running conversion when wLib quits; the partial file is deleted."""
        self._web_media_cancel.set()
        converter = self._web_media_converter
        if converter is not None:
            converter.kill()

    def _game_busy_reason(
        self, game_id: int, *, ignore_move: bool = False
    ) -> str | None:
        """Why the game's files are in use by wLib, or None. Caller holds _status_lock.

        `ignore_move` leaves out the game's own move, for the move job itself.
        """
        files_busy = self._game_files_busy_reason(game_id, ignore_move=ignore_move)
        if files_busy:
            return files_busy
        with self._tool_lock:
            if game_id in self._tool_status:
                return msg("game.message.mod_tool_changing_games_files")
        with self._saves_busy_lock:
            if game_id in self._saves_writing:
                return msg("game.message.saves_restored_for_game")
        if (
            self._archive_install_status["running"]
            and self._archive_install_game_id == game_id
        ):
            return msg("game.message.game_updated")
        return None

    def _effective_saves_folder(self, game_id: int) -> str:
        state = self._saves_game_state(game_id)
        return state[2] if state is not None else ""

    def _game_file_hooks(self, *, ignore_move: bool = False) -> GameHooks:
        from core.game_files import GameHooks

        def busy(game_id: int) -> str | None:
            with self._status_lock:
                return self._game_busy_reason(game_id, ignore_move=ignore_move)

        def version_saves(gid: int, exe: str) -> str:
            state = self._saves_game_state(gid, exe)
            return state[2] if state else ""

        return GameHooks(
            version_saves=version_saves,
            running=lambda game_id: game_id in self.get_running_games(),
            busy=busy,
            saves_folder=self._effective_saves_folder,
        )

    def _game_moved(self, game_id: int) -> None:
        """After a move changed a game's paths: Steam shortcuts and the library view."""
        from core.storage_usage import notify_storage_game_changed

        try:
            notify_storage_game_changed(self, game_id, "move")
        except Exception as exc:
            print(f"[wLib] Failed to update storage report after move {game_id}: {exc}")
        self._schedule_steam_sync()
        # A partial refresh of the moved game (design D8).
        self._post_ui_event("wlib-refresh-library", {"gameIds": [game_id]})

    def _run_move_job(
        self,
        job: MoveJob,
        cancel: threading.Event,
        on_bytes: Callable[[int], None],
        set_total: Callable[[int], None],
    ) -> MoveOutcome:
        from core.game_files import MoveHooks, run_move_job

        base = self._game_file_hooks(ignore_move=True)
        hooks = MoveHooks(
            running=base.running,
            busy=base.busy,
            saves_folder=lambda _game_id: "",
            moved=self._game_moved,
        )
        return run_move_job(job, cancel, on_bytes, set_total, hooks)

    def _prefix_tool_running(self) -> bool:
        return self._prefix_tool is not None and self._prefix_tool.poll() is None

    def _catalog_enabled(self) -> bool:
        import sqlite3

        from core.database import get_setting

        try:
            return get_setting("catalog_enabled") != "0"
        except sqlite3.Error:
            return True

    def _catalog_optional_enabled(self) -> bool:
        """Device-local switch for optional catalog packages; off by default."""
        import sqlite3

        from core.database import get_setting

        try:
            return get_setting(CATALOG_OPTIONAL_SETTING) == "true"
        except sqlite3.Error:
            return False

    def _remove_catalog_optional(self) -> dict[str, object]:
        """Turn optional catalog data off and delete it; the core stays."""
        from core.database import update_setting

        update_setting(CATALOG_OPTIONAL_SETTING, "false")
        self.catalog.remove_packages()
        return {"success": True}

    def _classify_onboarding_profile(self) -> str:
        """'fresh', 'pending', 'existing' or 'finished' for this start.

        Reads only state that start-up does not write (setup status and step,
        the intro marker, games, an installed catalog copy), so an existing
        install never looks fresh. A first "existing" answer is stored as the
        device-local intro marker, so it stays existing when the library is
        emptied later.
        """
        import sqlite3

        from core.database import (
            LEGACY_ONBOARDING_STEPS,
            ONBOARDING_FINISHED_STATES,
            ONBOARDING_INTRO_SETTING,
            get_game_count,
            get_setting,
            update_setting,
            update_settings,
        )

        try:
            status = str(get_setting("onboarding") or "").strip().lower()
            step = str(get_setting("onboarding_step") or "").strip().lower()
            intro = str(get_setting(ONBOARDING_INTRO_SETTING) or "").strip().lower()
            if status in ONBOARDING_FINISHED_STATES:
                if step:
                    # Sync or an import finished setup while it ran here: the
                    # user saw setup on this device, so no introduction.
                    update_settings(
                        {"onboarding_step": "", ONBOARDING_INTRO_SETTING: "seen"}
                    )
                return "finished"
            if step in LEGACY_ONBOARDING_STEPS:
                return "pending"
            if (
                intro != "fresh"
                or get_game_count() > 0
                or self.catalog.installed_sha256()
            ):
                if intro not in ("pending", "seen"):
                    update_setting(ONBOARDING_INTRO_SETTING, "pending")
                return "existing"
            return "fresh"
        except sqlite3.Error:
            # Without readable state, hold traffic like a new install does.
            return "fresh"

    def _onboarding_resume_step(self) -> str:
        import sqlite3

        from core.database import LEGACY_ONBOARDING_STEPS, get_setting

        try:
            step = str(get_setting("onboarding_step") or "").strip().lower()
        except sqlite3.Error:
            step = ""
        return LEGACY_ONBOARDING_STEPS.get(step, "welcome")

    def _setup_hold_wanted(self) -> bool:
        # Hold on a new install and on setup resumed before the user left
        # Information sources. A resumed Build your library step follows the
        # saved policy; existing installs never wait for the introduction.
        if self._onboarding_profile == "fresh":
            return True
        if self._onboarding_profile == "pending":
            return self._onboarding_resume_step() != "import"
        return False

    def _start_startup_catalog_work(self, *, check: bool = True) -> None:
        if not self._catalog_enabled():
            return
        _ = self._start_catalog(check=check)
        self._enqueue_first_source_resolve()
        if not source_choices.automatic_network_allowed():
            # Under Local only the catalog client does not start, but the
            # comparison sends nothing and runs once per start all the same.
            def compare_offline() -> None:
                self.catalog.wait_for_startup()
                self._compare_with_catalog()

            threading.Thread(
                target=compare_offline, name="wlib-catalog-compare", daemon=True
            ).start()

    def _enqueue_first_source_resolve(self) -> None:
        if self._sources_resolved_once():
            return
        from pathlib import Path

        from core.catalog import CATALOG_FILE

        if (Path(database.DB_PATH).parent / CATALOG_FILE).is_file():
            self.source_resolver.enqueue(None, on_done=self._mark_sources_resolved_once)

    def _start_catalog(
        self,
        *,
        force: bool = False,
        allow_network_once: bool = False,
        check: bool = True,
    ) -> bool:
        """Without `check` only the work with an installed snapshot starts."""
        from core.source_choices import automatic_network_allowed

        # Gate every catalog download trigger (startup, save_settings off->on,
        # check_catalog_now) so a new install never contacts the catalog server
        # until the onboarding catalog step or skip/finish releases the hold.
        with self._onboarding_lock:
            if self._catalog_held:
                return False
        if not self._catalog_enabled():
            return False
        if not automatic_network_allowed() and not allow_network_once:
            # Keep an installed catalog snapshot usable offline without sending
            # any manifest request.
            sha256 = self.catalog.installed_sha256()
            if sha256 and not self.discover_index.is_current(sha256):

                def index_offline() -> None:
                    if not force:
                        self.catalog.wait_for_startup()
                    if (
                        self._catalog_enabled()
                        and self.catalog.installed_sha256() == sha256
                    ):
                        _ = self.discover_index.ensure(
                            self.catalog.catalog_path, sha256
                        )

                threading.Thread(
                    target=index_offline,
                    name="wlib-discover-index",
                    daemon=True,
                ).start()
            return False
        if allow_network_once:
            return self.catalog.start_background(force=force, allow_network_once=True)
        if not check:
            return self.catalog.start_background(check=False)
        return self.catalog.start_background(force=force)

    def _release_catalog_hold(self) -> tuple[bool, bool]:
        with self._onboarding_lock:
            if not self._catalog_held:
                return False, False
            # Reload saved choices before any worker can observe the release.
            policy = source_choices.load_policy()
            source_choices.set_setup_hold(False)
            self._catalog_held = False
        if not policy.local_only:
            self._refresh_network_services(blocked=False)
        if not self._catalog_enabled():
            return True, False
        started = self._start_catalog(force=True)
        self._enqueue_first_source_resolve()
        return True, started

    def _storage_cleanup_context(self) -> CleanupContext:
        from core.database import (
            get_all_games,
            get_game,
            get_auto_save_backup_keep,
            get_save_backup_keep,
            get_setting,
        )
        from core.downloads import roots as download_roots
        from core.downloads.manager import job_file_prefix
        from core.downloads.queue import READY
        from core.host_platform import get_data_dir
        from core.storage_cleanup import CleanupContext

        def open_archives() -> list[str]:
            return [str(p) for p in self._update_downloads.manager.open_archives()]

        def ready_queue_archives() -> list[str]:
            archives: list[str] = []
            for job in self._download_queue.jobs():
                if job.state != READY:
                    continue
                detail_path = str(job.details.get("archive_path") or "")
                if detail_path:
                    archives.append(detail_path)
                source_name = str(job.source.get("archive") or "")
                if source_name:
                    archives.append(
                        str(download_roots.job_root(job.source) / source_name)
                    )
            return archives

        def queue_file_prefixes() -> list[str]:
            return [job_file_prefix(job.id) for job in self._download_queue.jobs()]

        def archive_install_running() -> bool:
            with self._status_lock:
                return bool(self._archive_install_status.get("running"))

        def rpgm_runner_preparing() -> bool:
            if self._nwjs_download.running():
                return True
            with self._status_lock:
                return bool(self._rpgm_runner_install_status.get("running"))

        def bepinex_running() -> bool:
            with self._tool_lock:
                return any(
                    bool(status.get("running"))
                    and str(status.get("action") or "").startswith("bepinex")
                    for status in self._tool_status.values()
                )

        def saves_busy_games() -> set[int]:
            with self._saves_busy_lock:
                return set(self._saves_busy)

        def default_proton_path() -> str:
            return str(get_setting("proton_path") or "")

        def game_proton_versions() -> list[str]:
            return [
                str(game.get("proton_version") or "")
                for game in get_all_games()
                if game.get("proton_version")
            ]

        def game_title(game_id: int) -> str:
            game = get_game(game_id)
            return str(game.get("title") or "") if game else ""

        def purge_covers() -> dict[str, object]:
            purge_fn = getattr(self, "purge_cover_cache", None)
            if callable(purge_fn):
                return cast(dict[str, object], purge_fn())
            self.cover_cache.purge()
            self.cover_cards.sweep()
            return {"success": True}

        return CleanupContext(
            data_dir=get_data_dir,
            running_games=self.get_running_games,
            open_archives=open_archives,
            ready_queue_archives=ready_queue_archives,
            queue_file_prefixes=queue_file_prefixes,
            archive_install_running=archive_install_running,
            rpgm_runner_preparing=rpgm_runner_preparing,
            bepinex_running=bepinex_running,
            save_backup_keep=get_save_backup_keep,
            auto_save_backup_keep=get_auto_save_backup_keep,
            save_backups_root=self._save_backups_root,
            save_backups_moving=self._save_backup_mover.moving,
            saves_busy_games=saves_busy_games,
            default_proton_path=default_proton_path,
            game_proton_versions=game_proton_versions,
            purge_cover_cache=purge_covers,
            remove_catalog_optional=self._remove_catalog_optional,
            game_title=game_title,
        )

    def _save_backup_protected_folders(self) -> list[str]:
        """Folders that no game may use as its saves folder."""
        from core.save_backup_folder import protected_folders

        return [self._save_backups_root(), *protected_folders()]

    @staticmethod
    def _save_backups_root() -> str:
        """Where save backups live now; the user can change it at any time."""
        from core.save_backup_folder import current_root

        return current_root()

    @python_only
    def wait_for_first_library_load(self, timeout: float) -> bool:
        """Wait until the UI reports that its first game list load ended."""
        return self._first_library_loaded.wait(timeout)

    @staticmethod
    def _fetch_checked_rpdl_torrent(torrent_id: int) -> bytes:
        """The RPDL `.torrent` bytes, checked against RPDL's info hash when it has one.

        Raises `rpdl.RpdlError` (or another `DownloadError`). The bytes hold the
        user's passkey: never log them.
        """
        import re

        from core.downloads.bencode import parse_torrent
        from core.downloads.hosts import rpdl
        from core.downloads.torrents import MSG_INVALID
        from core.downloads.transfer import DownloadError

        data = rpdl.fetch_torrent(torrent_id)
        try:
            info_hash = str(rpdl.details(torrent_id).get("info_hash") or "")
        except (rpdl.RpdlError, ValueError, ArithmeticError):
            # Details are optional; the .torrent is enough. Malformed details
            # (for example a JSON NaN or Infinity in a number field) raise
            # ValueError or OverflowError while they are read.
            info_hash = ""
        # Only a hex v1 hash is comparable; RPDL may also send base32 or v2 hashes.
        hex_hash = (
            info_hash.lower() if re.fullmatch(r"[0-9a-fA-F]{40}", info_hash) else ""
        )
        if hex_hash:
            try:
                parsed_hash = parse_torrent(data).info_hash
            except ValueError as exc:
                # A ValueError here would end the fetch thread and leave the job
                # in "fetching"; report the same error as the supervisor's parse.
                raise DownloadError(MSG_INVALID) from exc
            if hex_hash != parsed_hash:
                raise rpdl.RpdlError(
                    rpdl.KIND_INVALID, msg("updates.message.rpdl_sent_invalid_response")
                )
        return data

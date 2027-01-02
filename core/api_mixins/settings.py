# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings, diagnostics, pickers, catalog and app updates."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, cast

from core.database import (
    NEW_GAME_COLLECTION_SETTING,
    RPGMAKER_LINUX_RUNNER_SETTING,
)
from core.host_platform import (
    PlatformCapabilities,
    get_platform_capabilities as resolve_platform_capabilities,
    is_windows,
)
from core.bridge_exposure import hide_from_js, python_only
from core.app_log import UiErrorLimiter, format_ui_error
from core.app_version import APP_VERSION
from core.artwork import SHOW_MATURE_SETTING, SHOW_UNCLASSIFIED_SETTING, ContentFilter
from core.catalog import CATALOG_OPTIONAL_SETTING
from core.api_mixins.base import ApiBase
from core.app_close import CHOICES, CLOSE_BEHAVIOR_SETTING, normalize_choice
from core.download_notifications import DOWNLOAD_NOTIFICATIONS_SETTING
from core.keep_awake import KEEP_AWAKE_SETTING
from core.smooth_scrolling import SMOOTH_SCROLLING_SETTING
from core import (
    i18n,
    display_server,
    lewdcorner,
    play_history,
    render_mode,
    runner_scripts,
    source_tags,
)
from core.play_history import STATS_SETTING
from core.source_choices import (
    ALL_POLICY_SETTINGS,
    LOCAL_ONLY_SETTING,
    SOURCES_OFF_OVERRIDE_SETTING,
    SOURCES_OFF_SETTING,
    SOURCES_OVERRIDE_ENABLED_SETTING,
    build_policy,
    current_policy,
    normalize_sources_off,
)
from core.api_mixins.types import (
    OpenPathResult,
    URLResponseContext,
)
from core.i18n import file_type, fold_for_search, shown
from core.messages import msg

if TYPE_CHECKING:
    from webview import Window

_tag_color_lock = threading.Lock()
# release.yml puts the hand-written release notes between these markers; the
# commit list and download links after them never reach the UI.
RELEASE_NOTES_START = "<!-- wlib-release-notes:start -->"
RELEASE_NOTES_END = "<!-- wlib-release-notes:end -->"
# Last app version whose "wLib updated" notice this device showed (or skipped
# on a fresh install). Device-local: not in GENERAL_SETTINGS_KEYS or
# PATH_SETTINGS_KEYS, so backup, import and sync never touch it.
WHATS_NEW_SEEN_SETTING = "whats_new_seen_version"
# Device-local (core/browsers.py): chosen browser id, display name and
# private-window switch for links. Not in GENERAL_SETTINGS_KEYS,
# PATH_SETTINGS_KEYS or BOOLEAN_SETTINGS_KEYS, so backup and sync never touch them.
LINK_BROWSER_SETTING = "link_browser"
LINK_BROWSER_NAME_SETTING = "link_browser_name"
LINK_PRIVATE_WINDOW_SETTING = "link_private_window"
_LINK_BROWSER_MAX_LENGTH = 256
_APP_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(-.*)?$")


def _app_version_key(tag: str, *, stable_only: bool) -> tuple[int, int, int] | None:
    """(major, minor, patch) of a wLib tag; None for other tags."""
    match = _APP_VERSION_RE.match(tag.strip())
    if match is None or (stable_only and match.group(4)):
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def release_notes_part(body: str) -> str:
    """The text between the release notes markers, or "" when there is none."""
    start = body.find(RELEASE_NOTES_START)
    if start == -1:
        return ""
    start += len(RELEASE_NOTES_START)
    end = body.find(RELEASE_NOTES_END, start)
    return body[start:end].strip() if end != -1 else ""


_ui_error_limiter = UiErrorLimiter()


# EasyRPG Player path and the RTP folders (core/easyrpg.py): path settings.
EASYRPG_PATH_SETTINGS = (
    "easyrpg_player_path",
    "easyrpg_rtp_2000",
    "easyrpg_rtp_2003",
)


class SettingsMixin(ApiBase):
    @python_only
    def set_window(self, window: Window | None) -> None:
        self.window: Window | None = (
            hide_from_js(window) if window is not None else None
        )

    def get_platform_capabilities(self) -> PlatformCapabilities:
        return resolve_platform_capabilities()

    def list_browsers(self) -> dict[str, object]:
        """Return installed web browsers on this device and the system default."""
        from core import browsers

        installed = browsers.list_browsers()
        raw_default = browsers.default_browser_id() or ""
        default_browser = (
            browsers.find_browser(raw_default, installed) if raw_default else None
        )
        return {
            "success": True,
            "browsers": [
                {
                    "id": item.id,
                    "name": item.name,
                    "supports_private": item.supports_private,
                }
                for item in installed
            ],
            "default_id": default_browser.id if default_browser is not None else "",
            "default_name": default_browser.name if default_browser is not None else "",
        }

    def get_catalog_status(self) -> dict[str, object]:
        try:
            return {
                "success": True,
                "enabled": self._catalog_enabled(),
                **self.catalog.status(),
            }
        except Exception as exc:
            return {
                "success": False,
                "error": str(exc) or msg("common.message.could_not_read_catalog"),
            }

    def remove_catalog_optional_data(self) -> dict[str, object]:
        """Turn optional catalog data off and delete it; the core catalog stays."""
        try:
            _ = self._remove_catalog_optional()
        except (OSError, sqlite3.Error) as exc:
            return {
                "success": False,
                "error": str(exc)
                or msg("settings.message.could_not_remove_optional_catalog_data"),
            }
        return self.get_catalog_status()

    def check_catalog_now(
        self, allow_network_once: object = False
    ) -> dict[str, object]:
        from core.network_policy import require_explicit_network_action

        if not self._catalog_enabled():
            return {
                "success": False,
                "error": msg("common.message.game_catalog_turned_off"),
            }
        if blocked := require_explicit_network_action(
            action=msg("common.network_action.catalog_check"),
            allow_network_once=allow_network_once,
        ):
            return blocked
        started = self._start_catalog(
            force=True, allow_network_once=allow_network_once is True
        )
        return {**self.get_catalog_status(), "started": started}

    def get_settings(self) -> dict[str, object]:
        from core import save_backup_folder
        from core.database import (
            AUTO_BACKUP_SAVES_SETTING,
            AUTO_SAVE_BACKUP_KEEP_SETTING,
            DEFAULT_LIBRARY_FOLDER_PATTERN,
            auto_backup_saves_enabled,
            count_removed_games,
            get_auto_save_backup_keep,
            get_collections,
            get_custom_play_statuses,
            get_library_filter_presets,
            get_library_folders,
            get_new_game_collection,
            get_previous_versions_keep,
            get_save_backup_keep,
            get_setting,
            get_tag_colors,
            get_update_old_version,
            settings_snapshot,
        )
        from core.downloads import roots as download_roots
        from core.sources.registry import all_providers

        with settings_snapshot():
            get_setting_fn = cast(Callable[[str], object | None], get_setting)

            rpgmaker_linux_runner_path = str(
                get_setting_fn(RPGMAKER_LINUX_RUNNER_SETTING) or ""
            )
            folders, default_folder = get_library_folders()
            in_app_download_folder = download_roots.configured_folder()
            policy = build_policy(
                {key: get_setting_fn(key) for key in ALL_POLICY_SETTINGS}
            )

            previous_versions_keep = get_previous_versions_keep()
            backup_folder = save_backup_folder.configured_folder()
            return {
                "proton_path": str(get_setting_fn("proton_path") or ""),
                "wine_prefix_path": str(get_setting_fn("wine_prefix_path") or ""),
                "custom_play_statuses": get_custom_play_statuses(),
                "collections": get_collections(),
                NEW_GAME_COLLECTION_SETTING: get_new_game_collection(),
                "library_filter_presets": get_library_filter_presets(),
                "tag_colors": get_tag_colors(),
                "save_backup_keep": get_save_backup_keep() or "all",
                "backup_saves_on_version_switch": (
                    get_setting_fn("backup_saves_on_version_switch") != "false"
                ),
                AUTO_BACKUP_SAVES_SETTING: auto_backup_saves_enabled(),
                AUTO_SAVE_BACKUP_KEEP_SETTING: get_auto_save_backup_keep() or "all",
                # Device-local; changed only by a move (core/save_backup_move.py).
                "save_backup_folder": backup_folder,
                "save_backup_folder_available": save_backup_folder.is_available(
                    save_backup_folder.root_for_folder(backup_folder)
                ),
                "previous_versions_keep": (
                    "all" if previous_versions_keep is None else previous_versions_keep
                ),
                "update_old_version": get_update_old_version(),
                "urm_rpa_path": str(get_setting_fn("urm_rpa_path") or ""),
                "enable_logging": get_setting_fn("enable_logging") == "true",
                "sandbox_new_games": get_setting_fn("sandbox_new_games") == "true",
                "block_network_new_games": (
                    get_setting_fn("block_network_new_games") == "true"
                ),
                "gamemode_enabled": get_setting_fn("gamemode_enabled") == "true",
                "mangohud_enabled": get_setting_fn("mangohud_enabled") == "true",
                # Blank until the user chose something, then ids or "none".
                runner_scripts.SETTING: runner_scripts.normalize_scripts(
                    get_setting_fn(runner_scripts.SETTING)
                ),
                **self._gamescope_settings_payload(get_setting_fn),
                display_server.GAME_DISPLAY_SERVER_SETTING: display_server.normalize_setting_value(
                    get_setting_fn(display_server.GAME_DISPLAY_SERVER_SETTING)
                ),
                "html_builtin_player": get_setting_fn("html_builtin_player") != "false",
                "web_player_devtools": get_setting_fn("web_player_devtools") != "false",
                **self._torrent_settings_payload(),
                **self._download_queue_settings_payload(),
                "sandboxie_custom_path": str(
                    get_setting_fn("sandboxie_custom_path") or ""
                ),
                "locale_emulator_path": str(
                    get_setting_fn("locale_emulator_path") or ""
                ),
                **{
                    key: str(get_setting_fn(key) or "") for key in EASYRPG_PATH_SETTINGS
                },
                # Global launch commands; the review mark is device-local and set
                # when an import changed one of them (core/launch_commands.py).
                "pre_launch_command": str(get_setting_fn("pre_launch_command") or ""),
                "post_exit_command": str(get_setting_fn("post_exit_command") or ""),
                "launch_commands_review": get_setting_fn("launch_commands_review")
                == "1",
                "update_notifications": get_setting_fn("update_notifications") != "off",
                # Device-local: what closing the window does, and whether this
                # desktop has a tray (core/app_close.py, core/tray.py).
                CLOSE_BEHAVIOR_SETTING: normalize_choice(
                    get_setting_fn(CLOSE_BEHAVIOR_SETTING)
                ),
                "tray_available": self._background.tray_available(),
                # Device-local (core/keep_awake.py).
                KEEP_AWAKE_SETTING: get_setting_fn(KEEP_AWAKE_SETTING) == "true",
                # Device-local (core/smooth_scrolling.py).
                SMOOTH_SCROLLING_SETTING: (
                    get_setting_fn(SMOOTH_SCROLLING_SETTING) != "false"
                ),
                DOWNLOAD_NOTIFICATIONS_SETTING: (
                    get_setting_fn(DOWNLOAD_NOTIFICATIONS_SETTING) != "off"
                ),
                "rpgmaker_linux_runner_path": rpgmaker_linux_runner_path,
                "rpgmaker_linux_runner_status": self.launcher.get_rpgmaker_linux_runner_status(
                    rpgmaker_linux_runner_path
                ),
                "library_folder": default_folder,
                "library_folders": folders,
                "library_folder_pattern": str(
                    get_setting_fn("library_folder_pattern")
                    or DEFAULT_LIBRARY_FOLDER_PATTERN
                ),
                "downloads_folder": str(get_setting_fn("downloads_folder") or ""),
                "downloads_folder_exists": (
                    os.path.isdir(
                        os.path.abspath(
                            os.path.expanduser(
                                str(get_setting_fn("downloads_folder") or "")
                            )
                        )
                    )
                    if str(get_setting_fn("downloads_folder") or "").strip()
                    else True
                ),
                "in_app_download_folder": in_app_download_folder,
                "in_app_download_folder_exists": (
                    download_roots.is_available(
                        download_roots.root_for_folder(in_app_download_folder)
                    )
                    if in_app_download_folder
                    else True
                ),
                "download_detection_enabled": (
                    get_setting_fn("download_detection_enabled") or "true"
                )
                == "true",
                "storage_recount_after_changes": (
                    get_setting_fn("storage_recount_after_changes") == "true"
                ),
                "catalog_enabled": get_setting_fn("catalog_enabled") != "0",
                CATALOG_OPTIONAL_SETTING: (
                    get_setting_fn(CATALOG_OPTIONAL_SETTING) == "true"
                ),
                # Sites turned off in Settings (design D11), in provider order,
                # plus device-local override and Local only policy.
                SOURCES_OFF_SETTING: normalize_sources_off(
                    get_setting_fn(SOURCES_OFF_SETTING)
                ),
                SOURCES_OVERRIDE_ENABLED_SETTING: policy.override_enabled,
                SOURCES_OFF_OVERRIDE_SETTING: normalize_sources_off(
                    get_setting_fn(SOURCES_OFF_OVERRIDE_SETTING)
                ),
                "effective_sources_off": policy.effective_sources_off_list,
                LOCAL_ONLY_SETTING: policy.local_only,
                "providers": [
                    {
                        "id": provider.id,
                        "display_name": provider.display_name,
                        "capabilities": sorted(provider.capabilities),
                    }
                    for provider in all_providers()
                ],
                "source_tags_enabled": source_tags.setting_enabled(
                    get_setting_fn(source_tags.SETTING)
                ),
                STATS_SETTING: play_history.enabled_value(
                    get_setting_fn(STATS_SETTING)
                ),
                # For the question that turns Stats off.
                "removed_games_count": count_removed_games(),
                # Device-local (core/artwork.py): store artwork classes shown
                # on this device. Never exported or synced.
                SHOW_MATURE_SETTING: ContentFilter.from_settings(
                    get_setting_fn
                ).show_mature,
                SHOW_UNCLASSIFIED_SETTING: ContentFilter.from_settings(
                    get_setting_fn
                ).show_unclassified,
                **self._lc_plus_settings(get_setting_fn),
                # Device-local, like the two rendering rows below: each device has
                # its own GPU. graphics_fallback is read-only (set at start after a
                # GPU failure, cleared by choosing Automatic).
                render_mode.GRAPHICS_RENDERING_SETTING: render_mode.normalize_rendering_setting(
                    get_setting_fn(render_mode.GRAPHICS_RENDERING_SETTING)
                ),
                render_mode.GRAPHICS_FALLBACK_SETTING: render_mode.parse_fallback(
                    get_setting_fn(render_mode.GRAPHICS_FALLBACK_SETTING)
                ),
                # Device-local: never exported or synced, so each device shows the
                # "wLib updated" notice for its own updates.
                WHATS_NEW_SEEN_SETTING: str(
                    get_setting_fn(WHATS_NEW_SEEN_SETTING) or ""
                ),
                # Device-local (core/browsers.py): never exported or synced.
                LINK_BROWSER_SETTING: str(get_setting_fn(LINK_BROWSER_SETTING) or ""),
                LINK_BROWSER_NAME_SETTING: str(
                    get_setting_fn(LINK_BROWSER_NAME_SETTING) or ""
                ),
                LINK_PRIVATE_WINDOW_SETTING: (
                    get_setting_fn(LINK_PRIVATE_WINDOW_SETTING) == "true"
                ),
                # Device-local (core/i18n.py): never exported or synced.
                i18n.LANGUAGE_SETTING: str(get_setting_fn(i18n.LANGUAGE_SETTING) or ""),
                i18n.LANGUAGE_NOTICE_SETTING: (
                    get_setting_fn(i18n.LANGUAGE_NOTICE_SETTING) == "true"
                ),
                "languages": [
                    {"code": language.code, "name": language.name}
                    for language in i18n.languages()
                ],
            }

    def _lc_plus_settings(
        self, get_setting_fn: Callable[[str], object]
    ) -> dict[str, object]:
        """ "Find LewdCorner threads", the LC Plus mode, and the effective and detected LC Plus state."""
        mode = lewdcorner.plus_mode(get_setting_fn(lewdcorner.LC_PLUS_MODE))
        detected = str(get_setting_fn(lewdcorner.LC_PLUS_DETECTED) or "")
        return {
            "lc_enabled": lewdcorner.setting_enabled(get_setting_fn("lc_enabled")),
            # The effective state, so readers of the old switch keep working.
            "lc_plus": lewdcorner.plus_effective(mode, detected),
            "lc_plus_mode": mode,
            "lc_plus_detected": detected if detected in ("plus", "standard") else "",
            "lc_plus_detected_at": str(
                get_setting_fn(lewdcorner.LC_PLUS_DETECTED_AT) or ""
            ),
            "lc_plus_check": self._lc_plus_check(),
        }

    def check_lc_plus(self, allow_network_once: object = False) -> dict[str, object]:
        """ "Check now": detect the LC Plus tier and return the new LC Plus state."""
        from core import lewdcorner_plus
        from core.database import get_setting
        from core.network_policy import require_explicit_network_action

        if blocked := require_explicit_network_action(
            action=msg("common.network_action.lewdcorner_plus_check"),
            site="lc",
            allow_network_once=allow_network_once,
        ):
            return {**blocked, **self._lc_plus_settings(get_setting)}
        detection = lewdcorner_plus.detect(
            "check_now", allow_network_once=allow_network_once is True
        )
        status = self._lc_plus_settings(get_setting)
        skipped = detection["skipped"]
        if skipped and skipped != "running":
            errors = {
                "lc_off": msg("settings.message.turn_on_find_lewdcorner_threads_first"),
                "mode": msg("settings.message.lc_plus_not_set_to_auto"),
                "no_catalog": msg("settings.message.game_catalog_must_on_to_check"),
                "no_candidates": msg("settings.message.game_catalog_has_no_lc_plus"),
                "no_extension": msg(
                    "settings.message.open_browser_with_wlib_extension"
                ),
                "failed": msg("settings.message.lewdcorner_did_not_answer"),
                "provider_disabled": msg(
                    "common.message.lewdcorner_turned_off_in_settings"
                ),
                "local_only": msg("common.message.local_only_enabled_on_device"),
            }
            return {
                "success": False,
                "code": skipped,
                "error_code": skipped,
                "error": errors.get(
                    skipped, msg("settings.message.could_not_check_lc_plus")
                ),
                **status,
            }
        return {
            "success": True,
            "running": skipped == "running",
            "checked_without_result": detection["result"] == "",
            **status,
        }

    def _lc_plus_check(self) -> str:
        """Whether "Check now" can run: ready, no_extension or no_catalog."""
        from core import extension_bridge, game_lookup

        if not self._catalog_enabled() or not game_lookup.catalog_installed():
            return "no_catalog"
        if not extension_bridge.is_available(site="lc"):
            return "no_extension"
        return "ready"

    def get_diagnostics(self) -> dict[str, object]:
        from core.diagnostics import build_report, collect_basic

        try:
            basic = collect_basic(
                APP_VERSION,
                self._read_manifest_version(
                    os.path.join(self._get_bundled_extension_dir(), "manifest.json")
                ),
            )
            return {
                "success": True,
                "basic": basic,
                "report_basic": build_report(basic),
            }
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def get_diagnostics_tools(self) -> dict[str, object]:
        from core.diagnostics import collect_tools

        try:
            return {
                "success": True,
                "tools": collect_tools(
                    self.get_available_runners, self.get_extension_service_status
                ),
            }
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def get_diagnostics_report(self) -> dict[str, object]:
        from core.diagnostics import build_report, collect_basic, collect_tools

        try:
            basic = collect_basic(
                APP_VERSION,
                self._read_manifest_version(
                    os.path.join(self._get_bundled_extension_dir(), "manifest.json")
                ),
            )
            tools = collect_tools(
                self.get_available_runners, self.get_extension_service_status
            )
            return {"success": True, "report": build_report(basic, tools)}
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def open_log_folder(self) -> dict[str, object]:
        from core.host_platform import get_data_dir

        path = os.path.join(get_data_dir(), "logs")
        try:
            os.makedirs(path, exist_ok=True)
            result = self._open_path_with_system_handler(path)
            if not result["success"]:
                return {
                    "success": False,
                    "error": msg(
                        "settings.message.could_not_open",
                        path=path,
                        reason=result.get("error") or msg("frame.unknown_error"),
                    ),
                }
            return {"success": True}
        except OSError as exc:
            return {
                "success": False,
                "error": msg("settings.message.could_not_open", path=path, reason=exc),
            }

    def log_ui_error(self, report: object = None) -> dict[str, object]:
        try:
            if _ui_error_limiter.allow():
                logging.getLogger("wlib.ui").error(format_ui_error(report, APP_VERSION))
        except Exception:
            # The error reporting bridge must never create another UI error.
            pass
        return {"success": True}

    def set_tag_color(self, tag: object, swatch: object = None) -> dict[str, object]:
        from core.database import TAG_COLOR_SWATCHES, get_tag_colors, update_setting
        from core.tag_keys import color_key

        if not isinstance(tag, str) or not tag.strip():
            return {
                "success": False,
                "error": msg("internal.settings.tag_must_nonempty_name"),
            }
        if swatch is not None and swatch != "" and swatch not in TAG_COLOR_SWATCHES:
            return {
                "success": False,
                "error": msg("internal.settings.unknown_tag_color"),
            }
        with _tag_color_lock:
            name = tag.strip().lower()
            key = color_key(name)
            # One color for all spellings: the others go with a set or a clear.
            colors = {
                stored: color
                for stored, color in get_tag_colors().items()
                if stored == name or color_key(stored) != key
            }
            if swatch is None or swatch == "":
                _ = colors.pop(name, None)
            else:
                colors[name] = str(swatch)
            update_setting("tag_colors", json.dumps(colors))
        return {"success": True, "tag_colors": colors}

    def save_settings(self, settings: object = None) -> dict[str, object]:
        import sqlite3

        from core.database import (
            CANONICAL_PLAY_STATUSES,
            DEFAULT_LIBRARY_FOLDER_PATTERN,
            PREVIOUS_VERSIONS_KEEP_MAX,
            PREVIOUS_VERSIONS_KEEP_SETTING,
            UPDATE_OLD_VERSION_CHOICES,
            UPDATE_OLD_VERSION_SETTING,
            AUTO_BACKUP_SAVES_SETTING,
            AUTO_SAVE_BACKUP_KEEP_SETTING,
            SAVE_BACKUP_KEEP_MAX,
            get_collections,
            get_custom_play_statuses,
            get_setting,
            normalize_play_status,
            play_status_label,
            registered_collection,
            update_settings,
        )

        if not isinstance(settings, Mapping):
            return {
                "success": False,
                "error": msg("internal.settings.settings_must_object"),
            }

        settings_map = cast(Mapping[str, object], settings)
        artwork_updates: dict[str, str] = {}
        for key in (SHOW_MATURE_SETTING, SHOW_UNCLASSIFIED_SETTING):
            if key not in settings_map:
                continue
            value = str(settings_map[key]).strip().lower()
            if value not in {"true", "false", "1", "0", "on", "off"}:
                return {
                    "success": False,
                    "field": key,
                    "error": msg("internal.settings.choose_whether_to_show_artwork"),
                }
            artwork_updates[key] = "true" if value in {"true", "1", "on"} else "false"
        display_key = display_server.GAME_DISPLAY_SERVER_SETTING
        display_value = None
        if display_key in settings_map:
            raw_display = settings_map[display_key]
            display_value = display_server.normalize_setting_value(raw_display)
            if not isinstance(raw_display, str) or raw_display != display_value:
                return {
                    "success": False,
                    "field": display_key,
                    "error": msg("internal.settings.display_server_must_auto_x11"),
                }
        rendering_key = render_mode.GRAPHICS_RENDERING_SETTING
        rendering_value: str | None = None
        if rendering_key in settings_map:
            raw_rendering = settings_map[rendering_key]
            if raw_rendering not in render_mode.RENDERING_CHOICES:
                return {
                    "success": False,
                    "field": rendering_key,
                    "error": msg(
                        "internal.settings.graphics_rendering_must_automatic_or_software"
                    ),
                }
            rendering_value = cast(str, raw_rendering)
        new_game_collection: str | None = None
        if NEW_GAME_COLLECTION_SETTING in settings_map:
            raw_collection = settings_map[NEW_GAME_COLLECTION_SETTING]
            if not isinstance(raw_collection, str):
                return {
                    "success": False,
                    "field": NEW_GAME_COLLECTION_SETTING,
                    "error": msg(
                        "internal.settings.collection_for_new_games_must_name"
                    ),
                }
            new_game_collection = registered_collection(
                raw_collection, get_collections()
            )
            if raw_collection.strip() and not new_game_collection:
                return {
                    "success": False,
                    "field": NEW_GAME_COLLECTION_SETTING,
                    "error": msg(
                        "common.message.collection_does_not_exist",
                        name=raw_collection.strip(),
                    ),
                }
        language_choice: str | None = None
        if i18n.LANGUAGE_SETTING in settings_map:
            raw_language = settings_map[i18n.LANGUAGE_SETTING]
            if raw_language != "" and raw_language not in i18n.language_codes():
                return {
                    "success": False,
                    "field": i18n.LANGUAGE_SETTING,
                    "error": msg("settings.message.wlib_does_not_have_language"),
                }
            language_choice = cast(str, raw_language)
        language_notice_seen = settings_map.get(i18n.LANGUAGE_NOTICE_SETTING) is True
        # Device-local link browser settings (design D8): length limit, no
        # control characters, boolean/"true"/"false" for the private switch.
        link_browser_updates: dict[str, str] = {}
        for link_text_key in (LINK_BROWSER_SETTING, LINK_BROWSER_NAME_SETTING):
            if link_text_key not in settings_map:
                continue
            raw_link_text = settings_map[link_text_key]
            if not isinstance(raw_link_text, str):
                return {
                    "success": False,
                    "field": link_text_key,
                    "error": msg(
                        "internal.settings.setting_must_string", name=link_text_key
                    ),
                }
            cleaned_link_text = raw_link_text.strip()
            if len(cleaned_link_text) > _LINK_BROWSER_MAX_LENGTH:
                return {
                    "success": False,
                    "field": link_text_key,
                    "error": (
                        msg(
                            "settings.message.setting_must_at_most_characters",
                            name=link_text_key,
                            number=_LINK_BROWSER_MAX_LENGTH,
                        )
                    ),
                }
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned_link_text):
                return {
                    "success": False,
                    "field": link_text_key,
                    "error": msg(
                        "settings.message.setting_contains_control_characters",
                        name=link_text_key,
                    ),
                }
            link_browser_updates[link_text_key] = cleaned_link_text
        if LINK_PRIVATE_WINDOW_SETTING in settings_map:
            raw_link_private = settings_map[LINK_PRIVATE_WINDOW_SETTING]
            if isinstance(raw_link_private, bool):
                link_browser_updates[LINK_PRIVATE_WINDOW_SETTING] = (
                    "true" if raw_link_private else "false"
                )
            elif isinstance(
                raw_link_private, str
            ) and raw_link_private.strip().lower() in ("true", "false"):
                link_browser_updates[LINK_PRIVATE_WINDOW_SETTING] = (
                    raw_link_private.strip().lower()
                )
            else:
                return {
                    "success": False,
                    "field": LINK_PRIVATE_WINDOW_SETTING,
                    "error": msg("internal.settings.open_in_private_window_must_true"),
                }
        sources_off: list[str] | None = None
        if SOURCES_OFF_SETTING in settings_map:
            raw_off = settings_map[SOURCES_OFF_SETTING]
            items = cast(list[object], raw_off) if isinstance(raw_off, list) else None
            if items is None or not all(isinstance(item, str) for item in items):
                return {
                    "success": False,
                    "field": SOURCES_OFF_SETTING,
                    "error": msg("internal.settings.sources_must_list_of_sites"),
                }
            sources_off = normalize_sources_off(items)
        sources_override_enabled: bool | None = None
        if SOURCES_OVERRIDE_ENABLED_SETTING in settings_map:
            raw_override_enabled = settings_map[SOURCES_OVERRIDE_ENABLED_SETTING]
            if not isinstance(raw_override_enabled, bool):
                return {
                    "success": False,
                    "field": SOURCES_OVERRIDE_ENABLED_SETTING,
                    "error": msg(
                        "internal.settings.device_override_must_true_or_false"
                    ),
                }
            sources_override_enabled = raw_override_enabled
        sources_off_override: list[str] | None = None
        if SOURCES_OFF_OVERRIDE_SETTING in settings_map:
            raw_override = settings_map[SOURCES_OFF_OVERRIDE_SETTING]
            override_items = (
                cast(list[object], raw_override)
                if isinstance(raw_override, list)
                else None
            )
            if override_items is None or not all(
                isinstance(item, str) for item in override_items
            ):
                return {
                    "success": False,
                    "field": SOURCES_OFF_OVERRIDE_SETTING,
                    "error": msg("internal.settings.device_override_sources_must_list"),
                }
            sources_off_override = normalize_sources_off(override_items)
        default_scripts: str | None = None
        if runner_scripts.SETTING in settings_map:
            raw_scripts = settings_map[runner_scripts.SETTING]
            default_scripts = runner_scripts.normalize_scripts(raw_scripts)
            if not isinstance(raw_scripts, str) or (
                raw_scripts.strip() and not default_scripts
            ):
                return {
                    "success": False,
                    "field": runner_scripts.SETTING,
                    "error": msg("internal.settings.unknown_rpg_maker_script"),
                }
        close_choice: str | None = None
        if CLOSE_BEHAVIOR_SETTING in settings_map:
            raw_choice = settings_map[CLOSE_BEHAVIOR_SETTING]
            if raw_choice not in CHOICES:
                return {
                    "success": False,
                    "field": CLOSE_BEHAVIOR_SETTING,
                    "error": msg("settings.message.choose_what_closing_window"),
                }
            close_choice = str(raw_choice)
        for switch_key, wrong_switch in (
            (KEEP_AWAKE_SETTING, msg("internal.settings.keep_awake_must_be_boolean")),
            (
                SMOOTH_SCROLLING_SETTING,
                msg("internal.settings.smooth_scrolling_must_be_boolean"),
            ),
            (
                DOWNLOAD_NOTIFICATIONS_SETTING,
                msg("internal.settings.download_notifications_must_be_boolean"),
            ),
        ):
            if switch_key in settings_map and not isinstance(
                settings_map[switch_key], bool
            ):
                return {
                    "success": False,
                    "field": switch_key,
                    "error": wrong_switch,
                }
        local_only_value: bool | None = None
        if LOCAL_ONLY_SETTING in settings_map:
            raw_local_only = settings_map[LOCAL_ONLY_SETTING]
            if not isinstance(raw_local_only, bool):
                return {
                    "success": False,
                    "field": LOCAL_ONLY_SETTING,
                    "error": msg("internal.settings.local_only_must_true_or_false"),
                }
            local_only_value = raw_local_only
        if STATS_SETTING in settings_map and not isinstance(
            settings_map[STATS_SETTING], bool
        ):
            return {
                "success": False,
                "field": STATS_SETTING,
                "error": msg("internal.settings.stats_must_true_or_false"),
            }
        lc_plus_mode: str | None = None
        if lewdcorner.LC_PLUS_MODE in settings_map:
            raw_mode = settings_map[lewdcorner.LC_PLUS_MODE]
            if (
                not isinstance(raw_mode, str)
                or raw_mode.strip().lower() not in lewdcorner.LC_PLUS_MODES
            ):
                return {
                    "success": False,
                    "field": lewdcorner.LC_PLUS_MODE,
                    "error": msg("internal.settings.lc_plus_must_auto_yes"),
                }
            lc_plus_mode = raw_mode.strip().lower()
        elif "lc_plus" in settings_map:
            # The old switch: on is Yes, off is Auto.
            lc_plus_mode = (
                "yes" if lewdcorner.setting_enabled(settings_map["lc_plus"]) else "auto"
            )
        # Checked first, so a bad gamescope value never leaves other settings half saved.
        from core import gamescope

        gamescope_values: dict[str, str] = {}
        for gamescope_key in gamescope.SETTINGS_DEFAULTS:
            if gamescope_key not in settings_map:
                continue
            raw_value = settings_map[gamescope_key]
            if gamescope_key == "gamescope_enabled":
                gamescope_values[gamescope_key] = (
                    "true" if raw_value is True else "false"
                )
                continue
            if isinstance(raw_value, bool) or not (
                raw_value is None or isinstance(raw_value, (str, int))
            ):
                return {
                    "success": False,
                    "field": gamescope_key,
                    "error": msg(
                        "internal.settings.setting_must_string", name=gamescope_key
                    ),
                }
            text_value = "" if raw_value is None else str(raw_value)
            error = gamescope.settings_error(gamescope_key, text_value)
            if error:
                return {"success": False, "field": gamescope_key, "error": error}
            gamescope_values[gamescope_key] = gamescope.normalize_setting(
                gamescope_key, text_value
            )
        # Checked first, so a bad torrent value never leaves other settings half saved.
        from core.downloads import torrent_settings

        torrent_values: dict[str, str] = {}
        for torrent_key in (
            torrent_settings.SEED_MODE_KEY,
            torrent_settings.SEED_RATIO_KEY,
            torrent_settings.SEED_HOURS_KEY,
            torrent_settings.UPLOAD_LIMIT_KEY,
            torrent_settings.PORT_MAPPING_KEY,
            torrent_settings.EXPORT_WARNING_KEY,
        ):
            if torrent_key in settings_map:
                clean = torrent_settings.normalize_for_save(
                    torrent_key, settings_map[torrent_key]
                )
                if clean is None:
                    return {
                        "success": False,
                        "error": msg("settings.message.enter_valid_torrent_setting"),
                    }
                torrent_values[torrent_key] = clean
        if torrent_settings.WATCH_FOLDER_KEY in settings_map:
            watch = torrent_settings.normalize_watch_folder(
                settings_map[torrent_settings.WATCH_FOLDER_KEY]
            )
            if watch is None:
                return {"success": False, "error": torrent_settings.WATCH_FOLDER_ERROR}
            torrent_values[torrent_settings.WATCH_FOLDER_KEY] = watch
        from core.downloads import queue_settings

        queue_values: dict[str, str] = {}
        for queue_key in queue_settings.KEYS:
            if queue_key in settings_map:
                clean = queue_settings.normalize_for_save(
                    queue_key, settings_map[queue_key]
                )
                if clean is None:
                    return {
                        "success": False,
                        "field": queue_key,
                        "error": msg("settings.message.enter_valid_download_setting"),
                    }
                queue_values[queue_key] = clean
        from core.database import get_library_folders, normalize_library_folders

        folder_pair: tuple[list[str], str] | None = None
        if "library_folders" in settings_map or "library_folder" in settings_map:
            _existing, existing_default = get_library_folders()
            default = str(
                settings_map.get("library_folder", existing_default) or ""
            ).strip()
            try:
                folders = normalize_library_folders(
                    settings_map.get("library_folders", [default] if default else [])
                )
            except ValueError as exc:
                return {"success": False, "error": str(exc)}
            identity = os.path.realpath(os.path.expanduser(default)) if default else ""
            canonical = next(
                (
                    p
                    for p in folders
                    if os.path.realpath(os.path.expanduser(p)) == identity
                ),
                "",
            )
            if (folders and not canonical) or (default and not folders):
                return {
                    "success": False,
                    "error": msg(
                        "settings.message.default_library_folder_must_in_library"
                    ),
                }
            folder_pair = folders, canonical
        custom_statuses: list[str] = []
        # The list the page changed; without it the sent list replaces all.
        known_statuses: list[str] | None = None
        raw_known = settings_map.get("custom_play_statuses_known")
        if isinstance(raw_known, list):
            known_statuses = [
                status.strip()
                for status in cast(list[object], raw_known)
                if isinstance(status, str)
            ]
        if "custom_play_statuses" in settings_map:
            raw_statuses = settings_map["custom_play_statuses"]
            if not isinstance(raw_statuses, list):
                return {
                    "success": False,
                    "error": msg("internal.settings.play_statuses_must_list_of_names"),
                }
            built_in = {status.casefold() for status in CANONICAL_PLAY_STATUSES}
            # A custom "Finished" from before a built-in status got this name stays.
            stored = {status.casefold() for status in get_custom_play_statuses()}
            labels = [play_status_label(status) for status in CANONICAL_PLAY_STATUSES]
            # The English names, and the ones that the user sees.
            seen = {label.casefold() for label in labels}
            shown_labels = {
                fold_for_search(name)
                for label in labels
                if (name := shown(label)) != label
            }
            shown_labels -= {fold_for_search(status) for status in stored}
            seen -= stored - built_in
            for status in cast(list[object], raw_statuses):
                if not isinstance(status, str) or not 1 <= len(status.strip()) <= 40:
                    return {
                        "success": False,
                        "error": msg("settings.message.play_status_wrong_length"),
                    }
                name = status.strip()
                if name.casefold() in seen or fold_for_search(name) in shown_labels:
                    return {
                        "success": False,
                        "error": msg("settings.message.play_status_exists", name=name),
                    }
                # No menu shows a built-in stored name like "Completed", and legacy aliases
                # (e.g. "Replaying") would be rewritten to a built-in status on save.
                if name.casefold() in built_in or normalize_play_status(name) != name:
                    return {
                        "success": False,
                        "error": msg(
                            "settings.message.play_status_reserved", name=name
                        ),
                    }
                seen.add(name.casefold())
                custom_statuses.append(name)

        backup_limits: dict[str, str] = {}
        for limit_key, wrong_limit in (
            (
                "save_backup_keep",
                msg(
                    "settings.message.save_backups_to_keep_must_be",
                    highest=SAVE_BACKUP_KEEP_MAX,
                ),
            ),
            (
                AUTO_SAVE_BACKUP_KEEP_SETTING,
                msg(
                    "settings.message.automatic_backups_to_keep_must_be",
                    highest=SAVE_BACKUP_KEEP_MAX,
                ),
            ),
        ):
            if limit_key not in settings_map:
                continue
            limit = self._backup_limit_text(settings_map[limit_key])
            if limit is None:
                return {
                    "success": False,
                    "error": wrong_limit,
                }
            backup_limits[limit_key] = limit

        previous_versions_keep: str | None = None
        if PREVIOUS_VERSIONS_KEEP_SETTING in settings_map:
            raw_prev_keep = settings_map[PREVIOUS_VERSIONS_KEEP_SETTING]
            if isinstance(raw_prev_keep, bool):
                raw_prev_keep = None
            if isinstance(raw_prev_keep, (int, str)):
                candidate = str(raw_prev_keep).strip()
                if candidate == "all":
                    previous_versions_keep = candidate
                elif candidate.isascii() and candidate.isdigit():
                    try:
                        parsed_prev_keep = int(candidate)
                    except (ValueError, OverflowError):
                        parsed_prev_keep = 0
                    if 1 <= parsed_prev_keep <= PREVIOUS_VERSIONS_KEEP_MAX:
                        previous_versions_keep = str(parsed_prev_keep)
            if previous_versions_keep is None:
                return {
                    "success": False,
                    "error": msg(
                        "settings.message.previous_versions_to_keep_must_all",
                        highest=PREVIOUS_VERSIONS_KEEP_MAX,
                    ),
                }

        update_old_version: str | None = None
        if UPDATE_OLD_VERSION_SETTING in settings_map:
            raw_old_ver = settings_map[UPDATE_OLD_VERSION_SETTING]
            if isinstance(raw_old_ver, str):
                candidate = raw_old_ver.strip().lower()
                if candidate in UPDATE_OLD_VERSION_CHOICES:
                    update_old_version = candidate
            if update_old_version is None:
                return {
                    "success": False,
                    "error": msg(
                        "internal.settings.old_version_after_update_must_remove"
                    ),
                }

        for key in (
            "proton_path",
            "wine_prefix_path",
            "urm_rpa_path",
            "library_folder",
            "library_folder_pattern",
            "downloads_folder",
            RPGMAKER_LINUX_RUNNER_SETTING,
            "sandboxie_custom_path",
            "locale_emulator_path",
            *EASYRPG_PATH_SETTINGS,
            WHATS_NEW_SEEN_SETTING,
        ):
            if key in settings_map:
                value = settings_map[key]
                if value is not None and not isinstance(value, str):
                    return {
                        "success": False,
                        "error": msg("internal.settings.setting_must_string", name=key),
                    }

        command_values: dict[str, str] = {}
        for command_key in ("pre_launch_command", "post_exit_command"):
            if command_key not in settings_map:
                continue
            from core.launch_commands import LaunchCommandError, normalize_command

            try:
                command_values[command_key] = normalize_command(
                    settings_map[command_key]
                )
            except LaunchCommandError as exc:
                return {"success": False, "field": command_key, "error": str(exc)}

        if "sandboxie_custom_path" in settings_map:
            import ntpath

            custom = str(settings_map.get("sandboxie_custom_path") or "").strip()
            if custom and ntpath.basename(custom).casefold() != "start.exe":
                return {
                    "success": False,
                    "error": msg(
                        "common.message.choose_sandboxie_start_exe_executable"
                    ),
                }

        if "locale_emulator_path" in settings_map:
            from core import locale_emulator

            custom = str(settings_map.get("locale_emulator_path") or "").strip()
            if custom and not locale_emulator.is_leproc_path(custom):
                return {"success": False, "error": locale_emulator.WRONG_FILE_ERROR}

        from pathlib import Path

        from core.downloads import roots as download_roots

        in_app_download_save: tuple[str, Path | None] | None = None
        if download_roots.FOLDER_SETTING in settings_map:
            effective_libraries = (
                folder_pair[0] if folder_pair is not None else get_library_folders()[0]
            )
            clean_folder, target_root, folder_error = (
                download_roots.validate_folder_for_save(
                    settings_map[download_roots.FOLDER_SETTING], effective_libraries
                )
            )
            if folder_error:
                return {
                    "success": False,
                    "field": download_roots.FOLDER_SETTING,
                    "error": folder_error,
                }
            if target_root is not None:
                prep_error = download_roots.prepare_folder_for_save(target_root)
                if prep_error:
                    return {
                        "success": False,
                        "field": download_roots.FOLDER_SETTING,
                        "error": prep_error,
                    }
            in_app_download_save = (clean_folder, target_root)

        get_setting_fn = cast(Callable[[str], object | None], get_setting)
        # Collect every write and commit them together, so a locked database
        # cannot leave only some of the settings saved. Only fields in the
        # request are written: each field autosaves on its own, and writing
        # back a stale value read here would undo a save that committed since.
        pending: dict[str, str] = {}

        def update_setting_fn(key: str, value: str) -> None:
            pending[key] = value

        def payload_text(key: str) -> str:
            return str(settings_map.get(key, "") or "")

        try:
            for path_key in ("proton_path", "wine_prefix_path"):
                if path_key in settings_map:
                    update_setting_fn(path_key, payload_text(path_key))
            if "enable_logging" in settings_map:
                raw_enable_logging = settings_map["enable_logging"]
                update_setting_fn(
                    "enable_logging",
                    "true"
                    if raw_enable_logging is True
                    or str(raw_enable_logging).strip().lower() == "true"
                    else "false",
                )
            for tool_key in (
                "gamemode_enabled",
                "mangohud_enabled",
                "html_builtin_player",
                "web_player_devtools",
                "backup_saves_on_version_switch",
                AUTO_BACKUP_SAVES_SETTING,
                STATS_SETTING,
            ):
                if tool_key in settings_map:
                    update_setting_fn(
                        tool_key, "true" if settings_map[tool_key] is True else "false"
                    )
            if "sandbox_new_games" in settings_map:
                update_setting_fn(
                    "sandbox_new_games",
                    "true" if settings_map["sandbox_new_games"] is True else "false",
                )
            if "block_network_new_games" in settings_map:
                update_setting_fn(
                    "block_network_new_games",
                    "true"
                    if settings_map["block_network_new_games"] is True
                    else "false",
                )
            if "sandboxie_custom_path" in settings_map:
                update_setting_fn(
                    "sandboxie_custom_path",
                    str(settings_map["sandboxie_custom_path"] or "").strip(),
                )
            if "locale_emulator_path" in settings_map:
                update_setting_fn(
                    "locale_emulator_path",
                    str(settings_map["locale_emulator_path"] or "").strip(),
                )
            for command_key, command in command_values.items():
                update_setting_fn(command_key, command)
            if command_values:
                # The user saved a command: nothing waits for review any more.
                update_setting_fn("launch_commands_review", "0")
            if WHATS_NEW_SEEN_SETTING in settings_map:
                update_setting_fn(
                    WHATS_NEW_SEEN_SETTING, payload_text(WHATS_NEW_SEEN_SETTING).strip()
                )
            for link_key, link_val in link_browser_updates.items():
                update_setting_fn(link_key, link_val)
            if rendering_value is not None:
                # Device-local (not in GENERAL_SETTINGS_KEYS or PATH_SETTINGS_KEYS):
                # each device has its own GPU. Automatic clears the record of
                # an automatic switch, so the next start tries the GPU again.
                update_setting_fn(rendering_key, rendering_value)
                if rendering_value == render_mode.RENDERING_AUTO:
                    update_setting_fn(render_mode.GRAPHICS_FALLBACK_SETTING, "")
            if "update_notifications" in settings_map:
                update_setting_fn(
                    "update_notifications",
                    "off" if settings_map["update_notifications"] is False else "on",
                )
            for trimmed_key in (
                RPGMAKER_LINUX_RUNNER_SETTING,
                "urm_rpa_path",
                *EASYRPG_PATH_SETTINGS,
            ):
                if trimmed_key in settings_map:
                    update_setting_fn(trimmed_key, payload_text(trimmed_key).strip())
            if folder_pair is not None:
                update_setting_fn("library_folders", json.dumps(folder_pair[0]))
                update_setting_fn("library_folder", folder_pair[1])
            if "library_folder_pattern" in settings_map:
                raw_pattern = str(
                    settings_map.get("library_folder_pattern") or ""
                ).strip()
                update_setting_fn(
                    "library_folder_pattern",
                    raw_pattern or DEFAULT_LIBRARY_FOLDER_PATTERN,
                )
            if "downloads_folder" in settings_map:
                update_setting_fn(
                    "downloads_folder",
                    str(settings_map.get("downloads_folder") or "").strip(),
                )
            if in_app_download_save is not None:
                clean_folder, target_root = in_app_download_save
                update_setting_fn(download_roots.FOLDER_SETTING, clean_folder)
                if target_root is not None:
                    update_setting_fn(
                        download_roots.ROOTS_SETTING,
                        download_roots.remembered_list_with(target_root),
                    )
            if "download_detection_enabled" in settings_map:
                raw_detection = settings_map.get("download_detection_enabled")
                update_setting_fn(
                    "download_detection_enabled",
                    "true"
                    if raw_detection is True
                    or str(raw_detection).strip().lower() == "true"
                    else "false",
                )
            if "storage_recount_after_changes" in settings_map:
                raw_recount = settings_map.get("storage_recount_after_changes")
                update_setting_fn(
                    "storage_recount_after_changes",
                    "true"
                    if raw_recount is True or str(raw_recount).strip().lower() == "true"
                    else "false",
                )
            catalog_change: bool | None = None
            if "catalog_enabled" in settings_map:
                was_enabled = get_setting_fn("catalog_enabled") != "0"
                catalog_enabled = settings_map["catalog_enabled"] is not False
                update_setting_fn("catalog_enabled", "1" if catalog_enabled else "0")
                if not catalog_enabled or not was_enabled:
                    catalog_change = catalog_enabled
            optional_change: bool | None = None
            if CATALOG_OPTIONAL_SETTING in settings_map:
                was_optional = get_setting_fn(CATALOG_OPTIONAL_SETTING) == "true"
                raw_optional = settings_map[CATALOG_OPTIONAL_SETTING]
                optional_on = (
                    raw_optional is True or str(raw_optional).strip().lower() == "true"
                )
                update_setting_fn(
                    CATALOG_OPTIONAL_SETTING, "true" if optional_on else "false"
                )
                if optional_on != was_optional:
                    optional_change = optional_on
            for artwork_key, artwork_value in artwork_updates.items():
                update_setting_fn(artwork_key, artwork_value)
            if artwork_updates:
                # Served copies follow the new choice at once.
                self.artwork_cache.clear()
                self.cover_cache.wake()
            source_tags_changed = False
            if source_tags.SETTING in settings_map:
                was_on = source_tags.setting_enabled(
                    get_setting_fn(source_tags.SETTING)
                )
                now_on = settings_map[source_tags.SETTING] is not False
                update_setting_fn(source_tags.SETTING, "true" if now_on else "false")
                source_tags_changed = now_on != was_on
            for limit_key, limit in backup_limits.items():
                update_setting_fn(limit_key, limit)
            if previous_versions_keep is not None:
                update_setting_fn(
                    PREVIOUS_VERSIONS_KEEP_SETTING, previous_versions_keep
                )
            if update_old_version is not None:
                update_setting_fn(UPDATE_OLD_VERSION_SETTING, update_old_version)
            policy_before = current_policy()
            if sources_off is not None:
                pending[SOURCES_OFF_SETTING] = json.dumps(sources_off)
            if sources_override_enabled is not None:
                pending[SOURCES_OVERRIDE_ENABLED_SETTING] = (
                    "true" if sources_override_enabled else "false"
                )
            if sources_off_override is not None:
                pending[SOURCES_OFF_OVERRIDE_SETTING] = json.dumps(sources_off_override)
            if local_only_value is not None:
                pending[LOCAL_ONLY_SETTING] = "true" if local_only_value else "false"
            fill_lc = False
            lc_changed = False
            detect_lc_plus = False
            was_lc = lewdcorner.setting_enabled(get_setting_fn("lc_enabled"))
            was_mode = lewdcorner.plus_mode(get_setting_fn(lewdcorner.LC_PLUS_MODE))
            detected = get_setting_fn(lewdcorner.LC_PLUS_DETECTED)
            if "lc_enabled" in settings_map:
                enabled = lewdcorner.setting_enabled(settings_map["lc_enabled"])
                fill_lc |= enabled and not was_lc
                lc_changed |= enabled != was_lc
                detect_lc_plus |= enabled and not was_lc
                pending["lc_enabled"] = "1" if enabled else "0"
            if lc_plus_mode is not None:
                was_effective = lewdcorner.plus_effective(was_mode, detected)
                now_effective = lewdcorner.plus_effective(lc_plus_mode, detected)
                fill_lc |= now_effective and not was_effective
                lc_changed |= now_effective != was_effective or lc_plus_mode != was_mode
                detect_lc_plus |= lc_plus_mode == "auto" and was_mode != "auto"
                pending[lewdcorner.LC_PLUS_MODE] = lc_plus_mode
                # Kept for an older wLib that reads the old switch: "1" only for Yes.
                pending["lc_plus"] = "1" if lc_plus_mode == "yes" else "0"
            pending.update(torrent_values)
            pending.update(queue_values)
            pending.update(gamescope_values)
            if display_value is not None:
                pending[display_key] = display_value
            if new_game_collection is not None:
                pending[NEW_GAME_COLLECTION_SETTING] = new_game_collection
            if default_scripts is not None:
                # "none" is a choice; a blank value never replaces another
                # device's default in a backup or sync file.
                pending[runner_scripts.SETTING] = (
                    default_scripts or runner_scripts.NO_SCRIPTS
                )
            if close_choice is not None:
                pending[CLOSE_BEHAVIOR_SETTING] = close_choice
            if language_choice is not None:
                pending[i18n.LANGUAGE_SETTING] = language_choice
            if language_notice_seen or language_choice is not None:
                # Who chose a language, also "Same as computer", needs no
                # notice about it later.
                pending[i18n.LANGUAGE_NOTICE_SETTING] = "true"
            if KEEP_AWAKE_SETTING in settings_map:
                pending[KEEP_AWAKE_SETTING] = (
                    "true" if settings_map[KEEP_AWAKE_SETTING] is True else "false"
                )
            if SMOOTH_SCROLLING_SETTING in settings_map:
                pending[SMOOTH_SCROLLING_SETTING] = (
                    "true"
                    if settings_map[SMOOTH_SCROLLING_SETTING] is True
                    else "false"
                )
            if DOWNLOAD_NOTIFICATIONS_SETTING in settings_map:
                pending[DOWNLOAD_NOTIFICATIONS_SETTING] = (
                    "on" if settings_map[DOWNLOAD_NOTIFICATIONS_SETTING] else "off"
                )
            update_settings(
                pending,
                custom_play_statuses=custom_statuses
                if "custom_play_statuses" in settings_map
                else None,
                known_play_statuses=known_statuses,
            )
            policy_after = current_policy()
            sites_changed = (
                policy_before.effective_sources_off ^ policy_after.effective_sources_off
            )
            local_only_changed = policy_before.local_only != policy_after.local_only
            if "html_builtin_player" in pending:
                self._schedule_steam_sync()
            if source_tags_changed:
                # LC, DLsite and VNDB tags join or leave every game's tags.
                self.source_resolver.enqueue(None)
            if sites_changed:
                self._game_match_cache.clear()
                self._invalidate_discover_index()
                if not local_only_changed:
                    # Fail queued jobs of a turned-off site now, not at the next tick.
                    self._download_queue.apply_policy()
                threading.Thread(
                    target=self._apply_sources_off_change,
                    args=(sites_changed,),
                    daemon=True,
                ).start()
            if local_only_changed:
                self._apply_local_only_change(policy_after.local_only)
            if sites_changed or local_only_changed:
                self._post_ui_event(
                    "wlib-network-policy-changed",
                    {
                        "local_only": policy_after.local_only,
                        "effective_sources_off": policy_after.effective_sources_off_list,
                    },
                )
            if fill_lc or lc_changed:
                threading.Thread(
                    target=self._apply_lc_setting_change,
                    kwargs={"turned_on": fill_lc},
                    daemon=True,
                ).start()
            if detect_lc_plus and policy_after.automatic_site_allowed("lc"):
                self._start_lc_plus_detection("settings")
            if catalog_change is False:
                self.catalog.remove()
                self.discover_index.remove()
                self._game_match_cache.clear()
            elif catalog_change is True and policy_after.automatic_game_network_allowed:
                _ = self._start_catalog(force=True)
            if optional_change is False:
                self.catalog.remove_packages()
            elif (
                optional_change is True
                and catalog_change is None
                and policy_after.automatic_game_network_allowed
            ):
                _ = self._start_catalog(force=True)
            if any(key in torrent_values for key in torrent_settings.HELPER_KEYS):
                from core.downloads.torrents import supervisor as torrent_supervisor

                torrent_supervisor.apply_limits()
            if queue_values:
                self._download_queue.apply_settings()
            if close_choice is not None:
                self._background.set_close_choice(close_choice)
            if KEEP_AWAKE_SETTING in pending:
                self._background.keep_awake.setting_changed()
            if language_choice is not None:
                i18n.set_language(language_choice)
                self._background.language_changed()
        except (OSError, sqlite3.Error, TypeError, ValueError, OverflowError) as exc:
            # The page shows plain words for common causes, so keep the raw one here.
            print(f"[wLib] Could not save settings: {type(exc).__name__}: {exc}")
            return {
                "success": False,
                "error": str(exc) or msg("settings.message.could_not_save_settings"),
            }
        if language_choice is not None:
            return {"success": True, "page_language": i18n.page_language()}
        return {"success": True}

    @staticmethod
    def _backup_limit_text(value: object) -> str | None:
        """'all' or '1' to '99' as stored, or None for an invalid value."""
        from core.database import SAVE_BACKUP_KEEP_MAX

        if isinstance(value, bool) or not isinstance(value, (int, str)):
            return None
        text = str(value).strip()
        if text == "all":
            return text
        if not text.isascii() or not text.isdigit():
            return None
        try:
            number = int(text)
        except (ValueError, OverflowError):
            # A bridge payload can contain more digits than Python will
            # convert; treat it like any other invalid value.
            return None
        return text if 1 <= number <= SAVE_BACKUP_KEEP_MAX else None

    @staticmethod
    def _gamescope_settings_payload(
        get_setting_fn: Callable[[str], object | None],
    ) -> dict[str, object]:
        from core import gamescope

        payload: dict[str, object] = {}
        for key, default in gamescope.SETTINGS_DEFAULTS.items():
            raw = get_setting_fn(key)
            value = gamescope.normalize_setting(key, default if raw is None else raw)
            payload[key] = value == "true" if key == "gamescope_enabled" else value
        return payload

    @staticmethod
    def _download_queue_settings_payload() -> dict[str, object]:
        from core.downloads import queue_settings

        return queue_settings.values()

    @staticmethod
    def _torrent_settings_payload() -> dict[str, object]:
        from core.downloads import torrent_settings as ts

        _, upload = ts.limits_kib()
        ratio, hours = ts.seed_ratio(), ts.seed_hours()
        return {
            "torrent_seed_mode": ts.seed_mode(),
            "torrent_seed_ratio": ratio if ratio is not None else 0,
            "torrent_seed_hours": hours if hours is not None else "",
            "torrent_upload_limit_kib": upload,
            "torrent_port_mapping": ts.port_mapping(),
            "torrent_watch_folder": ts.watch_folder(),
            "torrent_export_warning_accepted": ts.export_warning_accepted(),
        }

    def save_library_filter_presets(self, presets: object = None) -> dict[str, object]:
        import sqlite3

        from core.database import save_library_filter_presets

        try:
            _ = save_library_filter_presets(presets)
        except (sqlite3.Error, TypeError, ValueError, OverflowError) as exc:
            return {
                "success": False,
                "error": str(exc)
                or msg("settings.message.could_not_save_filter_presets"),
            }
        return {"success": True}

    def browse_file(self, start_path: str = "") -> str:
        """Opens a native file dialog to select an executable or HTML game."""
        file_types = (
            (
                file_type(
                    "common.file_type.windows_game_files",
                    "*.exe;*.bat;*.cmd;*.jar;*.html;*.htm;*.swf",
                ),
                file_type("common.file_type.all_files", "*.*"),
            )
            if is_windows()
            else (
                file_type(
                    "common.file_type.game_files",
                    "*.exe;*.sh;*.AppImage;*.html;*.htm;*.swf",
                ),
                file_type("common.file_type.all_files", "*.*"),
            )
        )

        if sys.platform.startswith("linux"):
            return self._browse_linux_dialog(
                "file", directory=start_path, file_types=file_types
            )

        return self._browse_qt_dialog(
            "file", directory=start_path, file_types=file_types
        )

    def browse_runner_file(self, start_path: str = "") -> str:
        """Opens a native file dialog to select a Proton or Wine executable."""
        file_types = (file_type("common.file_type.runner_binaries", "*"),)

        if sys.platform.startswith("linux"):
            return self._browse_linux_dialog(
                "file", directory=start_path, file_types=file_types
            )

        return self._browse_qt_dialog(
            "file", directory=start_path, file_types=file_types
        )

    def browse_directory(self, start_path: str = "") -> str:
        """Opens a native directory dialog, e.g. for choosing a wine prefix."""
        if sys.platform.startswith("linux"):
            return self._browse_linux_dialog("directory", directory=start_path)

        return self._browse_qt_dialog("directory", directory=start_path)

    def open_folder(self, path: str) -> OpenPathResult:
        """Opens a folder in the system file manager."""
        path = os.path.expanduser(str(path or "").strip())
        if not path or not os.path.exists(path):
            return {
                "success": False,
                "error": msg("settings.message.path_does_not_exist", path=path),
            }

        return self._open_path_with_system_handler(path)

    def open_dev_tools(self) -> None:
        # pywebview 4 removed Window.toggle_inspect(); the Qt backend only offers
        # devtools through its context menu. Resolve it dynamically so a backend
        # without the method degrades to a no-op instead of raising into the
        # JS bridge (which would reject the promise the UI awaits).
        toggle_inspect = (
            getattr(self.window, "toggle_inspect", None) if self.window else None
        )
        if callable(toggle_inspect):
            try:
                _ = toggle_inspect()
            except Exception as e:
                print(f"[wLib] Could not open developer tools: {e}")

    def check_app_updates(self) -> dict[str, object]:
        """Latest wLib release. Fetched when wLib knows none yet; the schedule
        looks again every day (GitHub allows 60 anonymous calls an hour)."""
        with self._app_release_lock:
            if self._app_release is None:
                return self._look_for_app_release()
            return dict(self._app_release)

    def get_known_app_release(self) -> dict[str, object]:
        """The release that the last look found, without a request."""
        release = self._app_release
        if release is None:
            return {"success": True, "version": ""}
        return dict(release)

    def _refresh_app_release(self) -> None:
        """The daily look. A failed one keeps the last good answer."""
        with self._app_release_lock:
            _ = self._look_for_app_release()

    def _look_for_app_release(self) -> dict[str, object]:
        """Ask for the newest release now. The caller holds the lock."""
        try:
            result = self._fetch_app_release()
        except Exception as exc:
            result: dict[str, object] = {"success": False, "error": str(exc)}
        if not result.get("success"):
            self._app_release_failed_at: float | None = time.time()
            return result
        known = self._app_release
        self._app_release: dict[str, object] | None = result
        self._app_release_at: float | None = time.time()
        if known is None or known.get("version") != result.get("version"):
            self._post_ui_event(
                "wlib-app-release", {"version": str(result.get("version") or "")}
            )
            self._background.release_changed()
        return dict(result)

    def _fetch_app_release(self) -> dict[str, object]:
        """Newest stable wLib release plus the notes of every newer release.

        One call to the releases list (not /releases/latest), so the page can
        show the notes of all releases newer than the running version.
        """
        import urllib.request

        from core import app_update

        try:
            req = urllib.request.Request(
                app_update.releases_api_url(),
                headers={"User-Agent": app_update.USER_AGENT},
            )
            with cast(
                URLResponseContext,
                urllib.request.urlopen(req, timeout=10),
            ) as response:
                if response.status != 200:
                    return {
                        "success": False,
                        "error": msg(
                            "settings.message.unexpected_status_from_update_api"
                        ),
                    }
                payload = cast(object, json.loads(response.read().decode("utf-8")))
        except Exception as e:
            logging.error(f"Failed to check app updates: {e}")
            return {"success": False, "error": str(e)}

        releases: list[tuple[tuple[int, int, int], str, dict[str, object]]] = []
        for release_obj in (
            cast(list[object], payload) if isinstance(payload, list) else []
        ):
            release = self._coerce_string_key_dict(release_obj)
            if not release or release.get("draft") or release.get("prerelease"):
                continue
            tag = str(release.get("tag_name") or "")
            key = _app_version_key(tag, stable_only=True)
            if key is None:
                continue
            releases.append((key, tag if tag.startswith("v") else f"v{tag}", release))
        if not releases:
            return {
                "success": False,
                "error": msg("settings.message.no_wlib_release_found"),
            }
        releases.sort(key=lambda entry: entry[0], reverse=True)

        _, latest_tag, latest = releases[0]
        raw_tag = str(latest.get("tag_name") or "")
        release_assets = app_update.parse_release_assets(latest.get("assets"))
        parsed_assets = [
            {"name": asset.name, "url": asset.url, "size": asset.size}
            for asset in release_assets
        ]

        running = _app_version_key(APP_VERSION, stable_only=False)
        newer_releases: list[dict[str, str]] = []
        for key, tag, release in releases:
            if running is not None and key <= running:
                continue
            notes = release_notes_part(str(release.get("body") or ""))
            if not notes:
                continue
            newer_releases.append(
                {
                    "version": tag,
                    "date": str(release.get("published_at") or "")[:10],
                    "url": str(release.get("html_url") or ""),
                    "notes": notes,
                }
            )

        return {
            "success": True,
            "version": latest_tag,
            "current_version": f"v{APP_VERSION}",
            "notes": release_notes_part(str(latest.get("body") or "")),
            "newer_releases": newer_releases,
            "url": str(latest.get("html_url") or ""),
            "tag": raw_tag,
            "assets": parsed_assets,
            **app_update.release_update_fields(
                app_update.detect_install_kind(),
                raw_tag,
                release_assets,
                app_update.default_paths(),
            ),
        }

    def get_app_version(self) -> dict[str, str]:
        """Returns the current app version."""
        return {"version": f"v{APP_VERSION}"}

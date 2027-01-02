# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import errno
import hashlib
import logging
import sqlite3
import shlex
import stat
import types
import re
import time
import os
import json
from collections.abc import (
    Callable,
    Collection,
    Generator,
    Hashable,
    Iterable,
    Mapping,
    Sequence,
)
from contextlib import closing, contextmanager, nullcontext, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal, NamedTuple, Protocol, TypedDict, cast, final
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from core.field_evidence import FieldOrigin, Observation

from core.f95_rating import parse_f95_rating_text_count
from core.f95zone import (
    extract_thread_id,
    normalize_thread_url,
    short_f95_version,
    thread_urls_match,
)
from core.cover_links import web_cover_link
from core.own_covers import CoverPicture, OwnCover
from core.data_folder import is_chosen, make_data_folder
from core.data_folder_paths import follow_data_folder
from core.host_platform import (
    WINDOWS_FOLDER_DOWNLOADS,
    get_base_data_dir,
    get_data_dir,
    is_windows,
    windows_known_folder,
)
from core.source_choices import (
    ALL_POLICY_SETTINGS,
    SOURCES_OFF_SETTING,
    forget_policy,
    normalize_ignored_sources as normalize_ignored_sources,
    normalize_source_listings as normalize_source_listings,
    source_listings_chosen as source_listings_chosen,
    SOURCE_LISTINGS_COLUMN as SOURCE_LISTINGS_COLUMN,
    register_policy_reader,
)
from core.metadata_preferences import (
    FIELD_CHOICES_COLUMN as FIELD_CHOICES_COLUMN,
    FIELD_ORDER_SETTING,
    ORDERABLE_FIELDS,
    PERSONAL_FIELDS_COLUMN as PERSONAL_FIELDS_COLUMN,
    field_choices_written,
    normalize_field_choices,
    normalize_personal_fields,
    personal_fields_written,
    register_setting_io,
)
from core.download_policy import (
    DOWNLOAD_POLICY_COLUMN as DOWNLOAD_POLICY_COLUMN,
    DOWNLOAD_POLICY_SETTING as DOWNLOAD_POLICY_SETTING,
    download_policy_payload,
    download_policy_written,
    encode_download_policy,
    normalize_download_policy,
)
from core.tracking_policy import (
    TRACKING_POLICY_COLUMN as TRACKING_POLICY_COLUMN,
    RolePolicy,
    TRACKING_POLICY_SETTING as TRACKING_POLICY_SETTING,
    effective_role_policy,
    encode_tracking_policy,
    normalize_tracking_policy,
    tracking_policy_payload,
    tracking_policy_written,
)
from core.gallery_choice import (
    gallery_choice_payload,
    gallery_choice_written,
    normalize_gallery_choice,
)
from core.source_tags import (
    TagEdits,
    encode_tag_edits,
    record_user_edit,
    normalize_tag_edits,
    normalize_tag_policy,
    tag_edits_payload,
    tag_edits_written,
    tag_policy_payload,
    tag_policy_written,
)
from core.store_links import (
    LINK_ORIGINS,
    MATCHABLE_SOURCES,
    StoreLink,
    link_match_allowed as link_match_allowed,
    normalize_store_links,
)
from core import (
    display_server,
    gamescope,
    lewdcorner,
    nwjs_versions,
    own_covers,
    play_history,
    runner_scripts,
)
from core.iso_times import (
    local_now_iso as local_now_iso,
    with_local_offset as with_local_offset,
)
from core.play_history import (
    COMPLETED_PLAY_STATUS as COMPLETED_PLAY_STATUS,
    STATS_SETTING as STATS_SETTING,
)
from core.play_stats import StatsGame, StatsSession
from core.recommendations import LibraryGame
from core.versions import normalize_version, same_version
from core.series import normalize_series_name, normalize_series_order
from core.launch_commands import normalize_command
from core.manual_details import (
    MANUAL_DETAIL_FIELDS as MANUAL_DETAIL_FIELDS,
    ManualDetailError as ManualDetailError,
    coerce_manual_field as coerce_manual_field,
    decode_user_screenshots as decode_user_screenshots,
    validate_manual_fields as validate_manual_fields,
)
from core.messages import msg, msg_join, msg_list
from core.metadata_locks import (
    LOCKABLE_FIELDS as LOCKABLE_FIELDS,
    LOCKED_FIELDS_COLUMN as LOCKED_FIELDS_COLUMN,
    METADATA_LOCKED_COLUMN as METADATA_LOCKED_COLUMN,
    MetadataLockError as MetadataLockError,
    coerce_metadata_locked as coerce_metadata_locked,
    effective_locked_fields as effective_locked_fields,
    encode_locked_fields as encode_locked_fields,
    is_field_locked as is_field_locked,
    is_valid_imported_metadata_locked as is_valid_imported_metadata_locked,
    normalize_locked_fields as normalize_locked_fields,
    validate_locked_fields as validate_locked_fields,
    validate_metadata_locked as validate_metadata_locked,
)
from core.personal_bookmarks import (
    PersonalBookmark as PersonalBookmark,
    PersonalBookmarkError as PersonalBookmarkError,
    coerce_personal_bookmarks as coerce_personal_bookmarks,
    decode_personal_bookmarks as decode_personal_bookmarks,
    validate_personal_bookmarks as validate_personal_bookmarks,
)
from core.ownership import (
    CANONICAL_OWNERSHIP_VALUES as CANONICAL_OWNERSHIP_VALUES,
    OWNERSHIP_OWNED as OWNERSHIP_OWNED,
    OWNERSHIP_UNKNOWN as OWNERSHIP_UNKNOWN,
    OWNERSHIP_UNSET as OWNERSHIP_UNSET,
    OWNERSHIP_WISHLIST as OWNERSHIP_WISHLIST,
    Ownership as Ownership,
    StoredOwnership as StoredOwnership,
    game_ownership as game_ownership,
    is_game_installed as is_game_installed,
    is_game_owned as is_game_owned,
    is_game_ownership_unknown as is_game_ownership_unknown,
    is_game_wishlisted as is_game_wishlisted,
    is_installed_path as is_installed_path,
    parse_ownership as parse_ownership,
    resolve_ownership as resolve_ownership,
)
from core.thread_details import (
    BASELINE_COLUMN,
    LIST_FIELDS,
    THREAD_DETAIL_FIELDS,
    normalize_baseline,
    normalize_detail,
)
from core.thread_details import column_value as thread_detail_column_value

DATA_DIR = get_data_dir()
try:
    make_data_folder(DATA_DIR)
except OSError:
    # main.py checks the folder next and shows the user why it cannot be
    # used; failing here at import would crash before that dialog.
    pass
DB_PATH = os.path.join(DATA_DIR, "wlib.db")
# The user chose this folder (core/data_folder.py). Its database exists since
# then, so a missing one means a missing drive: it is never created again.
DATA_DIR_IS_CHOSEN = is_chosen(DATA_DIR)
# Copies of wlib.db made before a migration changes it; device-local.
DB_BACKUP_DIR_NAME = "db-backups"
DB_BACKUP_KEEP = 3
_DB_BACKUP_RE = re.compile(r"wlib-\d{8}-\d{6}\.db")

DEFAULT_PLAY_STATUS = "Not Started"  # i18n-ignore: saved values
DEFAULT_LAUNCH_MODE = "auto"
RPGMAKER_LINUX_LAUNCH_MODE = "rpgmaker_linux"
RPGMAKER_LINUX_RUNNER_SETTING = "rpgmaker_linux_runner_path"
DEFAULT_LIBRARY_FOLDER_PATTERN = "{creator}/{title}/{version}"
# Device-local legacy ownership upgrade review state (never exported or synced).
OWNERSHIP_REVIEW_CAPTURED_SETTING = "ownership_review_captured"
OWNERSHIP_REVIEW_CANDIDATES_SETTING = "ownership_review_candidates"
OWNERSHIP_REVIEW_DISMISSED_SETTING = "ownership_review_dismissed"
NEW_GAME_COLLECTION_SETTING = "new_game_collection"
DISCOVER_HIDDEN_SETTING = "discover_hidden"
DISCOVER_SEARCHES_SETTING = "discover_saved_searches"
DISCOVER_TASTE_SETTING = "discover_taste"
DISCOVER_SEEN_UNTIL_SETTING = "discover_seen_until"
# Device-local: the seen date of Discover until the first "Mark all as seen"
# (core/discover_seen.py). Never exported or synced (not in
# GENERAL_SETTINGS_KEYS): the date of a fresh install would clear the new games
# of the other devices.
DISCOVER_SEEN_START_SETTING = "discover_seen_start"
GENERAL_SETTINGS_KEYS = (
    *lewdcorner.LC_SETTINGS,
    lewdcorner.LC_PLUS_MODE,
    "enable_logging",
    # "start", "daily", "weekly", "monthly", "catalog" or "off"
    # (core/update_frequency.py).
    # wLib 2.0.0 and older ignore it and read `auto_update_check`, which always
    # holds a value they know.
    "auto_update_check_frequency",
    "auto_update_check",
    "update_notifications",
    # "on" or "off" (core/download_notifications.py); missing or blank: on.
    # wLib 2.0.0 and older ignore it.
    "download_notifications",
    "custom_play_statuses",
    "collections",
    # The collection that new games join: one name of `collections`, blank: none.
    # wLib 1.3 and older ignore it.
    NEW_GAME_COLLECTION_SETTING,
    "library_filter_presets",
    "tag_colors",
    "save_backup_keep",
    "backup_saves_on_version_switch",
    # Automatic save backups after a play session, off by default, and their own
    # limit. An older wLib ignores both. The folder of the backups is
    # device-local (core/save_backup_folder.py).
    "auto_backup_saves",
    "auto_save_backup_keep",
    "sandbox_new_games",
    "block_network_new_games",
    "gamemode_enabled",
    "mangohud_enabled",
    "gamescope_enabled",
    "gamescope_window_mode",
    "gamescope_output_resolution",
    "gamescope_game_resolution",
    "gamescope_scaler",
    "gamescope_filter",
    "gamescope_fps_limit",
    "gamescope_args",
    "html_builtin_player",
    "web_player_devtools",
    "torrent_seed_mode",
    "torrent_seed_ratio",
    "torrent_seed_hours",
    # "Add tags from LC, DLsite, VNDB, Steam and itch.io" (core.source_tags), on by default.
    "source_tags_enabled",
    # True once the F95 account import gave its two list tags default colors.
    "f95_list_tag_colors_seeded",
    # Keep the play history of removed games (core/play_history.py); missing or
    # blank: on. wLib 2.0.0 and older ignore it.
    STATS_SETTING,
    "onboarding",
    # Sites turned off in Settings, a JSON list of provider ids (design D11).
    # wLib 1.1.0 ignores it and keeps using every site.
    # Device-local policy keys (`sources_override_enabled`, `sources_off_override`,
    # `local_only`) stay out of GENERAL_SETTINGS_KEYS so they are never exported
    # or synced and never bump sync timestamps.
    SOURCES_OFF_SETTING,
    # Field orders (core/metadata_preferences.py), a JSON object; blank: never
    # set, "{}": reset. wLib 1.1.0 ignores it.
    FIELD_ORDER_SETTING,
    # Version and status tracking policies (core/tracking_policy.py), a JSON
    # object; blank: never set, "{}": reset. wLib 1.1.0 ignores it.
    TRACKING_POLICY_SETTING,
    # Download source order and purchase preference (core/download_policy.py),
    # a JSON object; blank: never set, "{}": reset. wLib 1.1.0 ignores it.
    DOWNLOAD_POLICY_SETTING,
    # Games, developers and tags that Discover leaves out
    # (core/discover_hidden.py), a JSON object; blank: never set. wLib 2.0.0
    # and older ignore it and show every game.
    DISCOVER_HIDDEN_SETTING,
    # Saved searches of Discover and the default one
    # (core/discover_searches.py), a JSON object; blank: never set. wLib 2.0.0
    # and older ignore it and leave it in the database.
    DISCOVER_SEARCHES_SETTING,
    # Boosted and ignored tags of the "For you" sort (core/discover_taste.py), a
    # JSON object; blank: never set. wLib 2.0.0 and older ignore it and leave it
    # in the database.
    DISCOVER_TASTE_SETTING,
    # Until when the user has seen the games of the catalog
    # (core/discover_seen.py), a UTC time; blank: never set. wLib 2.0.0 and
    # older ignore it and leave it in the database.
    DISCOVER_SEEN_UNTIL_SETTING,
    # Default scripts of the RPG Maker Linux runner (core/runner_scripts.py):
    # ids with commas or "none"; blank: never set. wLib 2.0.0 and older ignore
    # it and leave it in the database.
    runner_scripts.SETTING,
)
ONBOARDING_FINISHED_STATES = frozenset({"done", "skipped"})
# Setup steps: Welcome, Information sources ("catalog") and Build your library
# ("import"). The ids are the ones the six-step setup of wLib 1.1 to 1.3 used
# for the nearest step, so an older wLib resumes there.
ONBOARDING_STEPS = ("welcome", "catalog", "import")
# Every step id ever saved in `onboarding_step`, mapped to its step now.
LEGACY_ONBOARDING_STEPS: dict[str, str] = {
    "welcome": "welcome",
    "catalog": "catalog",
    "lc": "catalog",
    "import": "import",
    "extension": "import",
    "done": "import",
}
# Device-local: "pending" while the one-time feature introduction of an
# existing install waits, "seen" once dismissed or after setup on this device.
# Never exported or synced (not in GENERAL_SETTINGS_KEYS).
ONBOARDING_INTRO_SETTING = "onboarding_intro"
SAVE_BACKUP_KEEP_MAX = 99
BACKUP_SAVES_ON_VERSION_SWITCH_SETTING = "backup_saves_on_version_switch"
AUTO_BACKUP_SAVES_SETTING = "auto_backup_saves"
AUTO_SAVE_BACKUP_KEEP_SETTING = "auto_save_backup_keep"
AUTO_SAVE_BACKUP_KEEP_DEFAULT = 5
# Device-local: how many kept previous versions to retain per game ("all" or
# "1"-"99", default 1). Never exported or synced (not in GENERAL_SETTINGS_KEYS).
PREVIOUS_VERSIONS_KEEP_SETTING = "previous_versions_keep"
PREVIOUS_VERSIONS_KEEP_MAX = 99
PREVIOUS_VERSIONS_KEEP_DEFAULT = 1
# Device-local: preselected old-version choice in Install Update
# ("remove", "try", or "keep", default "remove"). Never exported or synced.
UPDATE_OLD_VERSION_SETTING = "update_old_version"
UPDATE_OLD_VERSION_CHOICES = ("remove", "try", "keep")
UPDATE_OLD_VERSION_DEFAULT = "remove"
TAG_COLOR_SWATCHES = (
    "red",
    "orange",
    "yellow",
    "green",
    "teal",
    "blue",
    "purple",
    "pink",
)
# Catalog match review (core/match_review.py). Portable user choices: exported
# with the game metadata and synced.
MATCH_EXCLUDED_COLUMN = "match_excluded"
UPDATE_CHECKS_OFF_COLUMN = "update_checks_off"
# When the last update check of the game read its version sources, and when a
# check last failed to read one (UTC, '' never). Device-local: a check on
# another device says nothing about this one, so never exported or synced.
UPDATE_CHECKED_AT_COLUMN = "update_checked_at"
UPDATE_CHECK_FAILED_AT_COLUMN = "update_check_failed_at"
# When this database first met a wLib that keeps the words of an F95 version
# ("0.6 Part 1"; before, it stored "0.6"). UTC, device-local.
F95_FULL_VERSIONS_SINCE_SETTING = "f95_full_versions_since"
# NULL until such a wLib stored an F95 version of the game's thread. Then '', or
# the installed version when that read gave it its words ("0.6 Part 1" for
# "0.6"). Device-local: never exported or synced.
F95_FULL_VERSION_COLUMN = "f95_full_version"
MATCH_REJECTIONS_COLUMN = "match_rejections"
MATCH_REJECTIONS_MAX = 200


def normalize_match_rejections(value: object) -> list[str]:
    """Deduplicated `kind:id` keys of catalog identities rejected for one game.

    Kinds are lowercase; IDs keep their case but compare casefolded. The list
    keeps the newest `MATCH_REJECTIONS_MAX` keys.
    """
    seen: set[str] = set()
    cleaned: list[str] = []
    for key in normalize_ignored_sources(value):
        folded = key.casefold()
        if folded not in seen:
            seen.add(folded)
            cleaned.append(key)
    return cleaned[-MATCH_REJECTIONS_MAX:]


# Device-local, like the files it names: written only by change_own_screenshots().
USER_SCREENSHOT_FILES_COLUMN = "user_screenshot_files"

SYNC_GAME_COLUMNS = (
    "block_network",
    "html_player",
    "display_server",
    "title",
    "developer",
    "engine",
    "tags",
    "tags_user_edited",
    "f95_tags",
    "user_f95_tags",
    "source_tags",
    "tag_policy",
    "tag_edits",
    "gallery_choice",
    TRACKING_POLICY_COLUMN,
    DOWNLOAD_POLICY_COLUMN,
    "f95_url",
    "lc_url",
    "lc_mode",
    "lc_dismissed",
    "version",
    "latest_version",
    "f95_latest_version",
    "f95_latest_at",
    "lc_latest_version",
    "lc_latest_at",
    "latest_site",
    "thread_completed",
    "thread_onhold",
    "thread_abandoned",
    # Not `thread_states_at`: every live read writes it, so watching it would
    # mark each checked game as changed for sync. It travels with the states.
    "cover_image_path",
    "own_cover",
    "ownership",
    "play_status",
    "finished_version",
    "completed_at",
    "last_played_version",
    "skipped_version",
    "is_favorite",
    "rating",
    "rating_count",
    "rating_updated_at",
    "rating_graphics",
    "rating_story",
    "rating_fappability",
    "rating_gameplay",
    "progress",
    "note_links",
    "playtime_seconds",
    "last_played",
    "last_installed_at",
    "date_added",
    "collections",
    *THREAD_DETAIL_FIELDS,
    *MANUAL_DETAIL_FIELDS,
    "personal_bookmarks",
    METADATA_LOCKED_COLUMN,
    LOCKED_FIELDS_COLUMN,
    BASELINE_COLUMN,
    "primary_source",
    "ignored_sources",
    SOURCE_LISTINGS_COLUMN,
    FIELD_CHOICES_COLUMN,
    PERSONAL_FIELDS_COLUMN,
    MATCH_EXCLUDED_COLUMN,
    UPDATE_CHECKS_OFF_COLUMN,
    MATCH_REJECTIONS_COLUMN,
    "series",
    "series_order",
)
# Only the sync of own covers reads these; the page does not need them.
_COVER_SYNC_COLUMNS = ("own_cover", "cover_local_sha256")
SYNC_OWN_COVERS_SETTING = "sync_own_covers"
CANONICAL_LAUNCH_MODES = (
    DEFAULT_LAUNCH_MODE,
    "native",
    "wine_proton",
    "custom",
    RPGMAKER_LINUX_LAUNCH_MODE,
)
CANONICAL_PLAY_STATUSES = (
    DEFAULT_PLAY_STATUS,
    "Plan to Play",  # i18n-ignore: saved values
    "Playing",  # i18n-ignore: saved values
    "Waiting For Update",  # i18n-ignore: saved values
    "On Hold",  # i18n-ignore: saved values
    "Completed",  # i18n-ignore: saved values
    "Archived",  # i18n-ignore: saved values
)
# The names on screen, the same as in ui/src/utils/playStatus.ts. "Completed" is
# shown as "Finished" on purpose: the user finished the game, and "Completed" is
# the developer's thread state.
_PLAY_STATUS_TEXTS = {
    DEFAULT_PLAY_STATUS: "not_started",
    "Plan to Play": "plan_to_play",
    "Playing": "playing",
    "Waiting For Update": "waiting_for_update",
    "On Hold": "on_hold",
    "Completed": "finished",
    "Archived": "archived",
}

_CANONICAL_PLAY_STATUS_MAP = {
    status.lower(): status for status in CANONICAL_PLAY_STATUSES
}
_LEGACY_PLAY_STATUS_MAP = {  # i18n-ignore: saved values
    "completed": "Completed",
    "in_progress": "Playing",
    "replaying": "Playing",
    "waiting_update": "Waiting For Update",
    # The play status "Abandoned" was renamed to "Archived".
    "abandoned": "Archived",
}
_LEGACY_RECOVERABLE_PLAY_STATUSES = {  # i18n-ignore: saved values
    "",
    DEFAULT_PLAY_STATUS.lower(),
    "on hold",
    "waiting_update",
    "abandoned",
}

_CANONICAL_LAUNCH_MODE_SET = set(CANONICAL_LAUNCH_MODES)
# The modes one launch target can have of its own. "custom" is not one of them:
# `games.command_line_args` holds the game's only custom command.
TARGET_LAUNCH_MODES = tuple(mode for mode in CANONICAL_LAUNCH_MODES if mode != "custom")


LAUNCH_TARGET_VERSION_COLUMNS = ("version", "install_root", "version_kind")
LAUNCH_TARGET_PART_KIND = "part"
LAUNCH_TARGET_VERSION_KINDS = ("", "kept", "installed", LAUNCH_TARGET_PART_KIND)
VERSION_EVENT_KINDS = ("installed", "kept", "added", "made_default", "removed")

_log = logging.getLogger(__name__)


class VersionEvent(TypedDict):
    id: int
    game_id: int
    version: str
    kind: str
    at: str


class LaunchTarget(TypedDict):
    id: int
    game_id: int
    label: str
    exe_path: str
    sort_order: int
    version: str
    install_root: str
    version_kind: str
    trial_root: str
    trial_seconds: int
    launch_mode: str
    created_at: str
    updated_at: str


class UpdateTrial(TypedDict):
    target_id: int
    version: str
    old_version: str
    old_label: str


class SourceHealthRow(TypedDict):
    site: str
    operation: str
    state: str
    code: str
    first_failed_at: str
    last_failed_at: str
    last_success_at: str
    retry_at: str
    game_ids: list[int]
    pending: bool


class SourceHealthOutcome(TypedDict):
    site: str
    operation: str
    state: str
    code: str
    retry_at: str
    game_ids: list[int]
    at: str


def iso_from_epoch(seconds: float) -> str:
    """`local_now_iso()` for another moment."""
    return datetime.fromtimestamp(seconds).astimezone().isoformat()


def _normalize_status_key(value: object) -> str:
    return str(value or "").strip().lower()


def default_downloads_folder() -> str:
    """OS Downloads folder: `xdg-user-dir DOWNLOAD` with `~/Downloads` fallback."""
    fallback = os.path.abspath(os.path.expanduser(os.path.join("~", "Downloads")))
    if is_windows():
        # The Downloads folder can be moved off the profile (Properties > Location).
        return windows_known_folder(WINDOWS_FOLDER_DOWNLOADS) or fallback
    try:
        import shutil
        import subprocess

        xdg_user_dir = shutil.which("xdg-user-dir")
        if xdg_user_dir:
            completed = subprocess.run(
                [xdg_user_dir, "DOWNLOAD"],
                capture_output=True,
                text=True,
                check=False,
                timeout=5,
            )
            candidate = (completed.stdout or "").strip()
            if completed.returncode == 0 and candidate:
                resolved = os.path.abspath(os.path.expanduser(candidate))
                # xdg-user-dir falls back to $HOME when DOWNLOAD is unset.
                if resolved != os.path.abspath(os.path.expanduser("~")):
                    return resolved
    except Exception:
        pass
    return fallback


def normalize_launch_mode(launch_mode: object) -> str:
    normalized = str(launch_mode or "").strip().lower()
    if normalized in _CANONICAL_LAUNCH_MODE_SET:
        return normalized
    return DEFAULT_LAUNCH_MODE


def normalize_target_launch_mode(value: object) -> str:
    """A target's own launch mode on read; "" (also for bad values) follows the game."""
    normalized = value.strip().lower() if isinstance(value, str) else ""
    return normalized if normalized in TARGET_LAUNCH_MODES else ""


def validate_target_launch_mode(value: object) -> str:
    """Validate a target's own launch mode being written; "" follows the game."""
    if not isinstance(value, str):
        raise ValueError(msg("internal.database.launch_mode_of_launch_target"))
    normalized = value.strip().lower()
    if normalized == "custom":
        raise ValueError(msg("internal.database.custom_command_for_whole_game"))
    if normalized and normalized not in TARGET_LAUNCH_MODES:
        raise ValueError(msg("internal.database.unknown_launch_mode_for_launch_target"))
    return normalized


def normalize_html_player(value: object) -> str:
    """Per-game HTML player choice: '' (use the setting), 'builtin' or 'browser'."""
    normalized = str(value or "").strip().lower()
    return normalized if normalized in {"builtin", "browser"} else ""


def html_builtin_player_enabled() -> bool:
    """The "Play HTML games in the built-in player" setting; absent reads as on."""
    return get_setting("html_builtin_player") != "false"


def web_player_devtools_enabled() -> bool:
    """The "Web player DevTools (F12)" setting; absent reads as on."""
    return get_setting("web_player_devtools") != "false"


def normalize_tool_override(value: object) -> str:
    normalized = str(value or "").strip().lower()
    return normalized if normalized in {"default", "on", "off"} else "default"


def normalize_primary_source(value: object) -> str:
    """User-chosen primary source provider id, or '' for automatic."""
    normalized = str(value or "").strip().lower()
    return normalized if normalized and len(normalized) <= 40 else ""


def normalize_play_status(
    play_status: object, legacy_status: object | None = None
) -> str:
    normalized_play_status = _normalize_status_key(play_status)
    normalized_legacy_status = _normalize_status_key(legacy_status)

    recovered_status = _LEGACY_PLAY_STATUS_MAP.get(normalized_legacy_status)
    if (
        recovered_status is not None
        and normalized_play_status in _LEGACY_RECOVERABLE_PLAY_STATUSES
    ):
        return recovered_status

    canonical_status = _CANONICAL_PLAY_STATUS_MAP.get(normalized_play_status)
    if canonical_status is not None:
        return canonical_status

    legacy_status_value = _LEGACY_PLAY_STATUS_MAP.get(normalized_play_status)
    if legacy_status_value is not None:
        return legacy_status_value

    if normalized_play_status:
        return str(play_status).strip()[:40]

    legacy_fallback = _LEGACY_PLAY_STATUS_MAP.get(normalized_legacy_status)
    if legacy_fallback is not None:
        return legacy_fallback

    return DEFAULT_PLAY_STATUS


def play_status_label(play_status: str) -> str:
    """The name on screen of a stored play status; a custom status has its own."""
    name = _PLAY_STATUS_TEXTS.get(play_status)
    return msg(f"common.play_status.{name}") if name else play_status


ARCHIVED_PLAY_STATUS = "Archived"  # i18n-ignore: saved values


def is_archived(game: Mapping[str, object]) -> bool:
    """Whether a game has the Archived play status (or the former "Abandoned")."""
    return normalize_play_status(game.get("play_status")) == ARCHIVED_PLAY_STATUS


def updates_muted(game: Mapping[str, object]) -> bool:
    return is_archived(game) or bool(game.get(UPDATE_CHECKS_OFF_COLUMN))


def _normalize_game_play_statuses(
    cursor: sqlite3.Cursor, existing_columns: set[str]
) -> None:
    select_columns = ["id", "play_status"]
    has_legacy_status = "status" in existing_columns
    if has_legacy_status:
        select_columns.append("status")

    _ = cursor.execute(f"SELECT {', '.join(select_columns)} FROM games")
    rows = cast(list[sqlite3.Row], cursor.fetchall())

    for row in rows:
        current_play_status = cast(object, row["play_status"])
        legacy_status = (
            cast(object | None, row["status"]) if has_legacy_status else None
        )
        normalized_status = normalize_play_status(current_play_status, legacy_status)
        if normalized_status != current_play_status:
            _ = cursor.execute(
                "UPDATE games SET play_status = ? WHERE id = ?",
                (normalized_status, row["id"]),
            )

    if has_legacy_status:
        # Recover once, then drop the legacy value so it can't override
        # statuses the user picks later.
        _ = cursor.execute("UPDATE games SET status = '' WHERE status != ''")


_ARCHIVED_STATUS_ALIASES = {"archived", "abandoned"}


def _migrate_archived_status_settings(cursor: sqlite3.Cursor) -> None:
    """Move the settings that name the former "Abandoned" status to "Archived".

    The game rows are already normalized by `_normalize_game_play_statuses`.
    A custom status named "Archived" or "Abandoned" is dropped, because its
    games now carry the built-in status, and saved filter presets select
    "Archived" instead. Running it again changes nothing.
    """

    def read_list(key: str) -> list[object] | None:
        row = cast(
            sqlite3.Row | None,
            cursor.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone(),
        )
        if row is None:
            return None
        try:
            value = cast(object, json.loads(str(cast(object, row[0]) or "[]")))
        except (ValueError, TypeError):
            return None
        return cast(list[object], value) if isinstance(value, list) else None

    def write(key: str, value: list[object]) -> None:
        _ = cursor.execute(
            "UPDATE settings SET value = ? WHERE key = ?", (json.dumps(value), key)
        )

    statuses = read_list("custom_play_statuses")
    if statuses is not None:
        kept = [
            status
            for status in statuses
            if not (
                isinstance(status, str)
                and status.strip().casefold() in _ARCHIVED_STATUS_ALIASES
            )
        ]
        if len(kept) != len(statuses):
            write("custom_play_statuses", kept)

    presets = read_list("library_filter_presets")
    if presets is not None:
        changed = False
        for preset in presets:
            if not isinstance(preset, dict):
                continue
            entry = cast(dict[str, object], preset)
            targets: list[dict[str, object]] = [entry]
            raw_or = entry.get("orGroups")
            if isinstance(raw_or, list):
                targets.extend(
                    cast(dict[str, object], group)
                    for group in cast(list[object], raw_or)
                    if isinstance(group, dict)
                )
            for target in targets:
                raw = target.get("filterStatuses")
                if not isinstance(raw, list):
                    continue
                rewritten = _archived_filter_statuses(cast(list[object], raw))
                if rewritten != raw:
                    target["filterStatuses"] = rewritten
                    changed = True
        if changed:
            write("library_filter_presets", presets)


def _normalize_game_f95_urls(cursor: sqlite3.Cursor) -> None:
    # Rows saved before URL normalization existed never match the exact-URL
    # lookups used by metadata refreshes.
    _ = cursor.execute(
        "SELECT id, f95_url FROM games WHERE f95_url IS NOT NULL AND TRIM(f95_url) != ''"
    )
    for row in cast(list[sqlite3.Row], cursor.fetchall()):
        stored = cast(object, row["f95_url"])
        normalized = normalize_thread_url(stored)
        game_id = cast(int, row["id"])
        if not normalized or normalized == stored:
            continue
        # Leave true duplicates alone rather than merging two library entries.
        if find_matching_game_row(cursor, normalized, exclude_id=game_id) is not None:
            continue
        try:
            _ = cursor.execute(
                "UPDATE games SET f95_url = ? WHERE id = ?", (normalized, game_id)
            )
        except sqlite3.IntegrityError:
            continue


def find_matching_game_row(
    cursor: sqlite3.Cursor, url: object, exclude_id: int | None = None
) -> sqlite3.Row | None:
    lookup_url = normalize_thread_url(url)
    if not lookup_url:
        return None

    query = "SELECT id, title, f95_url, play_status, exe_path, ownership FROM games WHERE f95_url IS NOT NULL AND TRIM(f95_url) != ''"
    params: list[int] = []
    if exclude_id is not None:
        query += " AND id != ?"
        params.append(exclude_id)
    query += " ORDER BY id ASC"

    _ = cursor.execute(query, params)
    for row in cast(list[sqlite3.Row], cursor.fetchall()):
        if thread_urls_match(cast(object, row["f95_url"]), lookup_url):
            return row
    return None


def normalize_launch_target_version_kind(value: object) -> str:
    """Normalize a stored launch target version_kind on read.

    Unknown non-empty kinds read as 'installed' so a value written by a newer
    wLib never turns a version target into an ordinary tool target.
    """
    normalized = str(value or "").strip()
    if not normalized:
        return ""
    if normalized in LAUNCH_TARGET_VERSION_KINDS:
        return normalized
    return "installed"


def validate_launch_target_version_kind(value: object) -> str:
    """Validate a launch target version_kind being written."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(msg("internal.database.launch_target_version_kind_must_text"))
    normalized = value.strip()
    if normalized not in LAUNCH_TARGET_VERSION_KINDS:
        raise ValueError(msg("internal.database.launch_target_version_kind_must_empty"))
    return normalized


def is_version_launch_target(target: Mapping[str, object]) -> bool:
    """Whether a launch target has its own install folder: a version or a part."""
    return bool(normalize_launch_target_version_kind(target.get("version_kind")))


def is_part_target(target: Mapping[str, object]) -> bool:
    """Whether a launch target is a part of its game ("Season 2")."""
    return target.get("version_kind") == LAUNCH_TARGET_PART_KIND


def has_parts(targets: Iterable[Mapping[str, object]]) -> bool:
    return any(is_part_target(target) for target in targets)


def encode_default_part(exe_path: object, version: object) -> str:
    """The `games.default_part` value of a default that is an older part."""
    return json.dumps(
        {"exe_path": str(exe_path or ""), "version": str(version or "").strip()}
    )


def _stored_default_part(raw: object) -> tuple[str, str] | None:
    """(exe_path, version) of a `games.default_part` value, or None."""
    try:
        data = cast(object, json.loads(str(raw or "")))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    fields = cast(dict[str, object], data)
    return (
        str(fields.get("exe_path") or "").strip(),
        str(fields.get("version") or "").strip(),
    )


def default_part_version(game: Mapping[str, object]) -> str | None:
    """The default target's own version when it is not `games.version`, else None.

    `games.version` stays the thread's installed release, which another part can
    hold. The stored value counts only for the executable it was written for, so
    a default changed by hand or by an older wLib never uses a wrong version.
    """
    stored = _stored_default_part(game.get("default_part"))
    if stored is None or not stored[0]:
        return None
    if stored[0] != str(game.get("exe_path") or "").strip():
        return None
    return stored[1]


def _name_pending_default_part(conn: sqlite3.Connection, game_id: int) -> None:
    """Give a first installed part its version once the user chose its file.

    The archive had no launch file, so the version was stored without one.
    """
    row = cast(
        tuple[object, object] | None,
        conn.execute(
            "SELECT exe_path, default_part FROM games WHERE id = ?", (game_id,)
        ).fetchone(),
    )
    stored = _stored_default_part(row[1]) if row is not None else None
    if row is not None and stored is not None and not stored[0]:
        _ = conn.execute(
            "UPDATE games SET default_part = ? WHERE id = ?",
            (encode_default_part(row[0], stored[1]), game_id),
        )


def default_target_version(game: Mapping[str, object]) -> str:
    """The version of the default target: its own, else the installed version."""
    own = default_part_version(game)
    return str(game.get("version") or "").strip() if own is None else own


def game_as_launched(
    game: Mapping[str, object], exe_path: object = ""
) -> dict[str, object]:
    """A copy of a game row as a launch of `exe_path` (default: the default target) sees it.

    Holds that executable and the launch mode it starts with: the target's own
    mode on Linux, else the game's. The default target wins a shared path, then
    the first target. A target with its own mode does not use the game's custom
    command. The copy is for reading only; never save it.
    """
    default_exe = str(game.get("exe_path") or "").strip()
    launched = str(exe_path or "").strip() or default_exe
    mode = normalize_launch_mode(game.get("launch_mode"))
    result = {**game, "exe_path": launched, "launch_mode": mode}
    own = target_launch_mode(game, launched)
    if own:
        result["launch_mode"] = own
        if mode == "custom":
            result["command_line_args"] = ""
    return result


def target_launch_mode(game: Mapping[str, object], exe_path: object) -> str:
    """The own launch mode of the target with this path, or "". Windows has none."""
    default_exe = str(game.get("exe_path") or "").strip()
    launched = str(exe_path or "").strip()
    if not launched or is_windows():
        return ""
    default_mode = normalize_target_launch_mode(game.get("default_launch_mode"))
    if launched == default_exe:
        return default_mode
    stored = game.get("launch_targets")
    if isinstance(stored, list):
        targets = [
            cast(Mapping[str, object], target)
            for target in cast(list[object], stored)
            if isinstance(target, Mapping)
        ]
    elif isinstance(game.get("id"), int):
        targets = list_game_launch_targets(cast(int, game["id"]))
    else:
        targets = []
    if not default_mode and not any(
        normalize_target_launch_mode(target.get("launch_mode")) for target in targets
    ):
        return ""
    wanted = os.path.normcase(_resolved_path(launched))
    if default_exe and os.path.normcase(_resolved_path(default_exe)) == wanted:
        return default_mode
    for target in targets:
        path = str(target.get("exe_path") or "").strip()
        if path and os.path.normcase(_resolved_path(path)) == wanted:
            return normalize_target_launch_mode(target.get("launch_mode"))
    return ""


def store_synced_version(
    cursor: sqlite3.Cursor, game_id: int, version: str, *, keep_files: bool
) -> bool:
    """Take the installed version of a sync file or backup for one game.

    With `keep_files` (a sync) a game that is installed here keeps its own
    version when the other one differs: its files did not change. The other
    version goes back into the sync file unchanged. Returns True then; False
    when the caller stores the version as usual.
    """
    row = cast(
        tuple[object, object] | None,
        cursor.execute(
            "SELECT exe_path, version FROM games WHERE id = ?", (game_id,)
        ).fetchone(),
    )
    kept = bool(
        keep_files
        and row is not None
        and is_installed_path(row[0])
        and str(row[1] or "").strip()
        and not same_version(row[1], version)
    )
    _ = cursor.execute(
        "UPDATE games SET synced_version = ? WHERE id = ?",
        (version if kept else None, game_id),
    )
    return kept


def get_synced_versions() -> dict[str, str]:
    """`games.synced_version` by sync identity, where the files here differ."""
    with closing(get_connection()) as conn:
        rows = cast(
            list[tuple[object, object]],
            conn.execute(
                "SELECT sync_uid, synced_version FROM games WHERE synced_version IS NOT NULL"
            ).fetchall(),
        )
    return {str(uid): str(version) for uid, version in rows}


def _settle_installed_version(
    conn: sqlite3.Connection, game_id: int, gone: str, replacement: str = ""
) -> None:
    """Correct `games.version` after a target lost the version `gone`.

    Only when the default is an older part and no other target has the version:
    the installed release is then the default's version, or `replacement` when
    the target got another version. Otherwise the newest part would never show
    as available again.
    """
    row = cast(
        tuple[object, object, object] | None,
        conn.execute(
            "SELECT version, exe_path, default_part FROM games WHERE id = ?",
            (game_id,),
        ).fetchone(),
    )
    if row is None:
        return
    game = {"version": row[0], "exe_path": row[1], "default_part": row[2]}
    own = default_part_version(game)
    if own is None or not gone.strip() or not same_version(row[0], gone):
        return
    others = cast(
        list[tuple[object]],
        conn.execute(
            "SELECT version FROM game_launch_targets WHERE game_id = ? AND version_kind != ''",
            (game_id,),
        ).fetchall(),
    )
    if any(same_version(other[0], gone) for other in others):
        return
    if replacement.strip():
        _ = conn.execute(
            "UPDATE games SET version = ? WHERE id = ?", (replacement.strip(), game_id)
        )
        return
    _ = conn.execute(
        "UPDATE games SET version = ?, default_part = '' WHERE id = ?", (own, game_id)
    )


def format_version_target_label(version: object) -> str:
    """Default visible label for a version target: 'v<version>' or 'Previous version'."""
    text = str(version or "").strip()
    if not text:
        return "Previous version"  # i18n-ignore: saved in the library
    if len(text) >= 2 and text[0] in ("v", "V") and text[1].isdigit():
        return f"v{text[1:]}"
    return f"v{text}"


def _normalize_launch_target_optional_text(value: object, field_name: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(
            msg("internal.database.launch_target_must_text", name=field_name)
        )
    return value.strip()


def _coerce_trial_seconds(value: object) -> int:
    try:
        if isinstance(value, bool):
            return 1 if value else 0
        if isinstance(value, int):
            return max(0, value)
        if isinstance(value, float):
            return max(0, int(value))
        text = str(value or "").strip()
        if not text:
            return 0
        return max(0, int(float(text)))
    except (TypeError, ValueError, OverflowError):
        return 0


def _row_to_launch_target(row: sqlite3.Row) -> LaunchTarget:
    keys = row.keys()
    return {
        "id": int(str(cast(object, row["id"]))),
        "game_id": int(str(cast(object, row["game_id"]))),
        "label": str(cast(object, row["label"])),
        "exe_path": str(cast(object, row["exe_path"])),
        "sort_order": int(str(cast(object, row["sort_order"]))),
        "version": str(cast(object, row["version"] or "")) if "version" in keys else "",
        "install_root": (
            str(cast(object, row["install_root"] or ""))
            if "install_root" in keys
            else ""
        ),
        "version_kind": (
            normalize_launch_target_version_kind(cast(object, row["version_kind"]))
            if "version_kind" in keys
            else ""
        ),
        "trial_root": (
            str(cast(object, row["trial_root"] or "")) if "trial_root" in keys else ""
        ),
        "trial_seconds": (
            _coerce_trial_seconds(cast(object, row["trial_seconds"]))
            if "trial_seconds" in keys
            else 0
        ),
        "launch_mode": (
            normalize_target_launch_mode(cast(object, row["launch_mode"]))
            if "launch_mode" in keys
            else ""
        ),
        "created_at": str(cast(object, row["created_at"] or "")),
        "updated_at": str(cast(object, row["updated_at"] or "")),
    }


def _path_inside_root(path: object, root: object) -> bool:
    raw_path = str(path or "").strip()
    raw_root = str(root or "").strip()
    if not raw_path or not raw_root or "://" in raw_path or "://" in raw_root:
        return False
    path_real = os.path.normcase(_resolved_path(raw_path))
    root_real = os.path.normcase(_resolved_path(raw_root))
    if path_real == root_real:
        return True
    prefix = root_real.rstrip(os.sep) + os.sep
    return path_real.startswith(prefix)


def find_open_update_trial_target(
    exe_path: object, targets: Sequence[LaunchTarget]
) -> LaunchTarget | None:
    """Return the kept version target whose trial question is open for `exe_path`."""
    candidates = [
        target
        for target in targets
        if target["version_kind"] == "kept" and target["trial_root"].strip()
    ]
    if not candidates:
        return None
    raw_exe = str(exe_path or "").strip()
    if not raw_exe or "://" in raw_exe:
        return None
    for target in candidates:
        if _path_inside_root(raw_exe, target["trial_root"]):
            return target
    return None


def build_update_trial(
    game_version: object,
    exe_path: object,
    targets: Sequence[LaunchTarget],
) -> UpdateTrial | None:
    """Build the open update-trial payload for a game, or None when none is open."""
    target = find_open_update_trial_target(exe_path, targets)
    if target is None:
        return None
    return {
        "target_id": target["id"],
        "version": str(game_version or "").strip(),
        "old_version": str(target["version"] or "").strip(),
        "old_label": str(target["label"] or "").strip(),
    }


def _normalize_launch_target_label(label: object) -> str:
    normalized = str(label or "").strip()
    if not normalized:
        raise ValueError(msg("game.message.launch_target_label_required"))
    return normalized


def _normalize_launch_target_path(exe_path: object) -> str:
    normalized = str(exe_path or "").strip()
    if not normalized:
        raise ValueError(msg("game.message.launch_target_executable_path_required"))
    return normalized


def _coerce_sort_order(sort_order: object) -> int:
    try:
        if isinstance(sort_order, bool):
            return 1 if sort_order else 0
        if isinstance(sort_order, int):
            return max(0, sort_order)
        if isinstance(sort_order, float):
            return max(0, int(sort_order))
        text = str(sort_order or "").strip()
        if not text:
            return 0
        return max(0, int(float(text)))
    except (TypeError, ValueError, OverflowError):
        return 0


# The thread On Hold and Abandoned states: NULL is unknown, 0 not set, 1 set.
THREAD_STATE_COLUMNS = ("thread_onhold", "thread_abandoned")


def coerce_rating_count(value: object) -> int | None:
    """Keep a positive F95 review count as an int; 0, None, or invalid values become None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 < value <= 2**63 - 1 else None
    if isinstance(value, float):
        if not value.is_integer():
            return None
        count = int(value)
        return count if 0 < count <= 2**63 - 1 else None
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            count = int(text)
            return count if 0 < count <= 2**63 - 1 else None
    return None


def coerce_thread_state(value: object) -> int | None:
    """Keep the unknown state (None or an unreadable value) apart from 0 and 1."""
    if value is None:
        return None
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, int | float):
        return 1 if value != 0 else 0
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return 1
    if text in {"0", "false", "no", "off"}:
        return 0
    return None


# When the stored thread states were read (UTC ISO time); NULL when unknown.
THREAD_STATES_AT_COLUMN = "thread_states_at"


class ThreadStates(NamedTuple):
    """The On Hold and Abandoned prefixes of one thread read.

    `seen_at` is when the catalog builder last read the thread; it is empty
    for a live read (thread page or LC feed), which happens now.
    """

    onhold: bool
    abandoned: bool
    seen_at: str = ""


def thread_states_from(source: Mapping[str, object]) -> ThreadStates | None:
    """The states in a page result or catalog entry; None when it has none."""
    onhold = source.get("thread_onhold")
    abandoned = source.get("thread_abandoned")
    if onhold is None or abandoned is None:
        return None
    seen_at = source.get("thread_states_seen_at")
    return ThreadStates(
        bool(onhold), bool(abandoned), seen_at if isinstance(seen_at, str) else ""
    )


def _reset_thread_states(fields: dict[str, object], *, force: bool = False) -> None:
    """Clear the On Hold and Abandoned states and their time after a thread change.

    Without `force`, states the same update sets stay.
    """
    if not force and any(column in fields for column in THREAD_STATE_COLUMNS):
        return
    for column in (*THREAD_STATE_COLUMNS, THREAD_STATES_AT_COLUMN):
        fields[column] = None


def thread_states_unknown(game: Mapping[str, object]) -> bool:
    """Whether no read has stored the game's On Hold and Abandoned states yet."""
    return all(game.get(column) is None for column in THREAD_STATE_COLUMNS)


def site_thread_states(
    game: Mapping[str, object],
    f95: ThreadStates | None,
    lc: ThreadStates | None,
) -> ThreadStates | None:
    """The states to store from an F95 and an LC read of the same game.

    F95 decides for a game with an F95 thread. LC states apply to such a game
    only while its states are unknown: once an F95 read stored them, an LC
    read that differs would undo it, and the next F95 read would flip it back
    and repeat the abandoned alert.
    """
    from core.sources.identity import uses_source

    if f95 is not None:
        return f95
    if lc is None or not uses_source(game, "lc"):
        return None
    if not uses_source(game, "f95") or thread_states_unknown(game):
        return lc
    return None


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


UpdateCheckOutcome = Literal["checked", "partial", "failed"]


def record_update_checks(
    outcomes: Mapping[int, UpdateCheckOutcome], *, at: str = ""
) -> None:
    """Store when each game was checked for updates and how the check ended.

    A failed check keeps the time of the last good one. A partial check (one
    of the game's sources gave a version, another failed) sets both times to
    the same moment, so the UI can tell the three cases apart.
    """
    if not outcomes:
        return
    moment = at or utc_now_iso()
    with closing(get_connection()) as conn, conn:
        for game_id, outcome in outcomes.items():
            fields: dict[str, str] = {}
            if outcome != "failed":
                fields[UPDATE_CHECKED_AT_COLUMN] = moment
            fields[UPDATE_CHECK_FAILED_AT_COLUMN] = (
                "" if outcome == "checked" else moment
            )
            assignments = ", ".join(f"{column} = ?" for column in fields)
            _ = conn.execute(
                f"UPDATE games SET {assignments} WHERE id = ?",
                (*fields.values(), game_id),
            )


def caller_thread_states(
    onhold: object, abandoned: object, seen_at: object, *, has_f95: bool
) -> tuple[bool, bool, str] | None:
    """The On Hold and Abandoned states an add or install got from its caller.

    States with `seen_at` came from the catalog and keep that time. Without
    it they came from an LC page read just now: they apply with the time now
    to an LC-only game, and never to a game with an F95 thread, where F95
    decides (its catalog entry or the thread scrape that follows fills them).
    """
    if not isinstance(onhold, bool) or not isinstance(abandoned, bool):
        return None
    seen = coerce_thread_states_at(seen_at)
    if seen:
        return onhold, abandoned, seen
    if has_f95:
        return None
    return onhold, abandoned, utc_now_iso()


def coerce_thread_states_at(value: object) -> str | None:
    """A readable time of the stored thread states, or None (unknown)."""
    return value.strip() if isinstance(value, str) and _utc_moment(value) else None


def _utc_moment(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _compare_moments(left: str, right: str) -> int | None:
    left_moment = _utc_moment(left)
    right_moment = _utc_moment(right)
    if left_moment is not None and right_moment is not None:
        if left_moment < right_moment:
            return -1
        return 1 if left_moment > right_moment else 0
    if left and right:
        if left < right:
            return -1
        return 1 if left > right else 0
    return None


def thread_state_fields(
    game: Mapping[str, object], states: ThreadStates | None
) -> tuple[dict[str, object], bool]:
    """The columns to write for `states`, and whether the game is newly abandoned.

    Newly abandoned means the stored state goes from known not Abandoned (0)
    to Abandoned, on a game that is not Archived. A change from unknown
    (NULL) never counts, so the first fill after an update sends no alert.

    Catalog states older than the stored read are ignored: the builder may not
    have seen a thread since its prefix changed, and writing its old state
    would undo a newer page or feed read and repeat the alert on the next one.
    """
    if states is None:
        return {}, False
    stored_at = _utc_moment(game.get(THREAD_STATES_AT_COLUMN))
    seen_at = _utc_moment(states.seen_at)
    if states.seen_at and (
        seen_at is None or (stored_at is not None and seen_at <= stored_at)
    ):
        return {}, False
    fields: dict[str, object] = {}
    for column, value in zip(
        THREAD_STATE_COLUMNS, (states.onhold, states.abandoned), strict=True
    ):
        if game.get(column) != int(value):
            fields[column] = int(value)
    read_at = states.seen_at or utc_now_iso()
    if game.get(THREAD_STATES_AT_COLUMN) != read_at:
        fields[THREAD_STATES_AT_COLUMN] = read_at
    old_abandoned = game.get("thread_abandoned")
    newly_abandoned = (
        states.abandoned
        and old_abandoned is not None
        and not old_abandoned
        and not updates_muted(game)
    )
    return fields, bool(newly_abandoned)


def _coerce_bool_int(value: object) -> int:
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, int | float):
        return 1 if value != 0 else 0
    return 1 if str(value or "").strip().lower() in {"1", "true", "yes", "on"} else 0


def compare_iso_moments(left: str, right: str) -> int | None:
    """Compare two ISO timestamps (-1, 0, 1) or None when either is empty."""
    return _compare_moments(left, right)


# Columns `_migrate_schema` adds to `game_source_state` (all TEXT, '' default).
# `live_at` is the time of the last live VNDB or Steam read of the source
# (vndb-steam-providers); like the whole table it is device-local.
GAME_SOURCE_STATE_STATUS_COLUMNS = ("dev_status", "status_at", "live_at")


# `dlsite_purchases` columns (design D2). `genre_ids` holds the work's
# DLsite genre ids (JSON list); `content_count` its number of files.
DLSITE_PURCHASE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("workno", "TEXT NOT NULL"),
    ("site_id", "TEXT NOT NULL DEFAULT ''"),
    ("work_type", "TEXT NOT NULL DEFAULT ''"),
    ("age_category", "TEXT NOT NULL DEFAULT ''"),
    ("name_en", "TEXT NOT NULL DEFAULT ''"),
    ("name_ja", "TEXT NOT NULL DEFAULT ''"),
    ("maker_id", "TEXT NOT NULL DEFAULT ''"),
    ("maker_name", "TEXT NOT NULL DEFAULT ''"),
    ("image_url", "TEXT NOT NULL DEFAULT ''"),
    ("genre_ids", "TEXT NOT NULL DEFAULT '[]'"),
    ("content_count", "INTEGER NOT NULL DEFAULT 0"),
    ("regist_date", "TEXT NOT NULL DEFAULT ''"),
    ("sales_date", "TEXT NOT NULL DEFAULT ''"),
    ("upgrade_date", "TEXT NOT NULL DEFAULT ''"),
    ("read_at", "TEXT NOT NULL DEFAULT ''"),
)
DLSITE_PURCHASE_FIELDS: tuple[str, ...] = tuple(
    name for name, _ in DLSITE_PURCHASE_COLUMNS
)


_DLSITE_PURCHASE_DEFAULTS: dict[str, object] = {"genre_ids": "[]", "content_count": 0}


def get_dlsite_purchases() -> dict[str, dict[str, object]]:
    """The cached purchases by workno (empty when the table is missing)."""
    try:
        with closing(get_connection()) as conn:
            conn.row_factory = sqlite3.Row
            rows = cast(
                list[sqlite3.Row],
                conn.execute("SELECT * FROM dlsite_purchases").fetchall(),
            )
    except sqlite3.Error:
        return {}
    return {
        str(cast(object, row["workno"])): {
            key: cast(object, row[key]) for key in row.keys()
        }
        for row in rows
    }


def replace_dlsite_purchases(rows: Sequence[Mapping[str, object]]) -> None:
    """Replace the cached purchases with a finished read's rows, in one step."""
    keep = [str(row.get("workno") or "") for row in rows]
    placeholders = ", ".join("?" * len(DLSITE_PURCHASE_FIELDS))
    with closing(get_connection()) as conn, conn:
        _ = conn.execute("CREATE TEMP TABLE IF NOT EXISTS _keep (workno TEXT)")
        _ = conn.execute("DELETE FROM _keep")
        _ = conn.executemany("INSERT INTO _keep VALUES (?)", [(w,) for w in keep])
        _ = conn.execute(
            "DELETE FROM dlsite_purchases WHERE workno NOT IN (SELECT workno FROM _keep)"
        )
        _ = conn.executemany(
            f"INSERT OR REPLACE INTO dlsite_purchases ({', '.join(DLSITE_PURCHASE_FIELDS)}) VALUES ({placeholders})",
            [
                tuple(
                    row.get(name, _DLSITE_PURCHASE_DEFAULTS.get(name, ""))
                    for name in DLSITE_PURCHASE_FIELDS
                )
                for row in rows
            ],
        )
        _ = conn.execute("DROP TABLE _keep")


def clear_dlsite_purchases() -> None:
    """Sign out: no cached purchase stays (design D1)."""
    with closing(get_connection()) as conn, conn:
        _ = conn.execute("DELETE FROM dlsite_purchases")


def dlsite_purchase_summary() -> tuple[int, str]:
    """(number of cached purchases, when they were read) for the account row."""
    try:
        with closing(get_connection()) as conn:
            row = cast(
                tuple[int, str | None],
                conn.execute(
                    "SELECT COUNT(*), MAX(read_at) FROM dlsite_purchases"
                ).fetchone(),
            )
    except sqlite3.Error:
        return 0, ""
    return int(row[0]), str(row[1] or "")


def get_game_source_states(
    game_ids: Sequence[int],
    *,
    connection: sqlite3.Connection | None = None,
) -> dict[int, dict[str, dict[str, object]]]:
    """Read `game_source_state` rows grouped as `{game_id: {source: row}}`."""
    from core.sources.state_storage import get_game_source_states as read_states

    if connection is not None:
        return read_states(game_ids, connection=connection)
    with closing(get_connection()) as conn:
        return read_states(game_ids, connection=conn)


def upsert_game_source_state(
    game_id: int,
    source: str,
    external_id: str,
    origin: str,
    *,
    field_values: Mapping[str, object] | None = None,
    values_at: str | None = None,
    latest_version: str | None = None,
    latest_at: str | None = None,
    dev_status: str | None = None,
    status_at: str | None = None,
    live_at: str | None = None,
    connection: sqlite3.Connection | None = None,
) -> None:
    """Insert or update one device-local `game_source_state` row.

    A value left as None keeps the stored one; a new external id starts
    from empty values.
    """
    if connection is None:
        with closing(get_connection()) as conn, conn:
            _ = conn.execute("BEGIN IMMEDIATE")
            upsert_game_source_state(
                game_id,
                source,
                external_id,
                origin,
                field_values=field_values,
                values_at=values_at,
                latest_version=latest_version,
                latest_at=latest_at,
                dev_status=dev_status,
                status_at=status_at,
                live_at=live_at,
                connection=conn,
            )
        return

    from core.sources.state_storage import upsert_game_source_state as write_state

    write_state(
        game_id,
        source,
        external_id,
        origin,
        field_values=field_values,
        values_at=values_at,
        latest_version=latest_version,
        latest_at=latest_at,
        dev_status=dev_status,
        status_at=status_at,
        live_at=live_at,
        connection=connection,
    )


def prune_game_source_states(
    game_id: int,
    active_sources: Sequence[str],
    *,
    connection: sqlite3.Connection | None = None,
) -> None:
    """Remove `game_source_state` rows for sources no longer on `game_id`.

    `active_sources` are the sites to keep: the resolver passes the game's
    active sources and every identity of the game (`game_identities()`), so
    an LC thread keeps its version and status while LC is not active for it.
    """
    if connection is None:
        with closing(get_connection()) as conn, conn:
            _ = conn.execute("BEGIN IMMEDIATE")
            prune_game_source_states(game_id, active_sources, connection=conn)
        return
    kept = sorted(set(active_sources))
    if not kept:
        _ = connection.execute(
            "DELETE FROM game_source_state WHERE game_id = ?", (game_id,)
        )
        return
    marks = ",".join("?" for _ in kept)
    _ = connection.execute(
        f"DELETE FROM game_source_state WHERE game_id = ? AND source NOT IN ({marks})",
        (game_id, *kept),
    )


def get_field_evidence(
    game_ids: Sequence[int],
    *,
    connection: sqlite3.Connection | None = None,
) -> dict[int, list[Observation]]:
    """Stored per-field observations by game id (`source_field_evidence`)."""
    from core.sources.evidence_storage import read_evidence

    if connection is not None:
        return read_evidence(game_ids, connection=connection)
    with closing(get_connection()) as conn:
        return read_evidence(game_ids, connection=conn)


def record_field_evidence(
    game_id: int,
    observations: Iterable[Observation],
    *,
    connection: sqlite3.Connection | None = None,
) -> int:
    """Keep each usable observation that is fresher than the stored one.

    Missing values, failed reads and partial responses never erase a stored
    observation. Device-local: no sync trigger watches the table.
    """
    from core.sources.evidence_storage import record_observations

    if connection is None:
        with closing(get_connection()) as conn, conn:
            _ = conn.execute("BEGIN IMMEDIATE")
            return record_observations(game_id, observations, connection=conn)
    return record_observations(game_id, observations, connection=connection)


def get_field_origins(
    game_ids: Sequence[int],
    *,
    connection: sqlite3.Connection | None = None,
) -> dict[int, dict[str, FieldOrigin]]:
    """Where each applied field value came from (`game_field_origins`)."""
    from core.sources.evidence_storage import read_origins

    if connection is not None:
        return read_origins(game_ids, connection=connection)
    with closing(get_connection()) as conn:
        return read_origins(game_ids, connection=conn)


def record_field_origins(
    game_id: int,
    origins: Mapping[str, FieldOrigin],
    *,
    connection: sqlite3.Connection | None = None,
) -> int:
    """Store where newly accepted field values came from (device-local)."""
    from core.sources.evidence_storage import record_origins

    if connection is None:
        with closing(get_connection()) as conn, conn:
            _ = conn.execute("BEGIN IMMEDIATE")
            return record_origins(game_id, origins, connection=conn)
    return record_origins(game_id, origins, connection=connection)


def find_game_by_f95_url(
    url: object, exclude_id: int | None = None
) -> dict[str, object] | None:
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        row = find_matching_game_row(cursor, url, exclude_id=exclude_id)
    if row is None:
        return None
    return {str(key): cast(object, row[key]) for key in row.keys()}


def _find_lc_game_row(
    conn: sqlite3.Connection, url: str, exclude_id: int | None = None
) -> sqlite3.Row | None:
    return cast(
        sqlite3.Row | None,
        conn.execute(
            "SELECT id, title, f95_url, lc_url, play_status, exe_path, ownership FROM games "
            + "WHERE lc_url = ? AND lc_url != '' AND (? IS NULL OR id != ?) ORDER BY id LIMIT 1",
            (url, exclude_id, exclude_id),
        ).fetchone(),
    )


def find_game_by_lc_url(
    url: object, exclude_id: int | None = None
) -> dict[str, object] | None:
    normalized = lewdcorner.normalize_thread_url(url)
    if not normalized:
        return None
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        row = _find_lc_game_row(conn, normalized, exclude_id)
    return {str(key): cast(object, row[key]) for key in row.keys()} if row else None


def attach_lc_thread(
    game_id: int,
    url: str,
    f95_url: str,
    *,
    exe_path: str = "",
    version: str = "",
    ownership: str = "",
    personal_bookmarks: Sequence[PersonalBookmark] = (),
) -> bool:
    """Attach to a still-matching, empty row. A concurrent edit wins.

    A supplied `exe_path` (and a nonempty `version`) installs a row that still
    has no executable, as adding the game with that executable would.
    """
    normalized = lewdcorner.validated_thread_url(url)
    if not normalized:
        return False
    with closing(get_connection()) as conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        conn.row_factory = sqlite3.Row
        row = cast(
            sqlite3.Row | None,
            conn.execute(
                "SELECT f95_url, lc_url, exe_path, ownership, personal_bookmarks FROM games WHERE id = ?",
                (game_id,),
            ).fetchone(),
        )
        if (
            row is None
            or row["lc_url"]
            or not thread_urls_match(cast(object, row["f95_url"]), f95_url)
            or _find_lc_game_row(conn, normalized)
        ):
            return False
        fields: dict[str, str] = {
            "lc_url": normalized,
            "lc_mode": lewdcorner.mode_for_write(normalized),
        }
        if personal_bookmarks:
            # Validate the combined list before attaching or installing the game.
            existing = decode_personal_bookmarks(
                cast(object, row["personal_bookmarks"])
            )
            fields["personal_bookmarks"] = json.dumps(
                validate_personal_bookmarks([*existing, *personal_bookmarks]),
                ensure_ascii=False,
            )
        if exe_path.strip() and not is_installed_path(cast(object, row["exe_path"])):
            fields["exe_path"] = exe_path
            if version.strip():
                fields["version"] = version
            parsed_ownership = parse_ownership(ownership)
            if parsed_ownership:
                fields["ownership"] = parsed_ownership
            elif (
                resolve_ownership(
                    cast(object, row["ownership"]), cast(object, row["exe_path"])
                )
                == OWNERSHIP_WISHLIST
            ):
                fields["ownership"] = OWNERSHIP_OWNED
        set_clause = ", ".join(f"{key} = ?" for key in fields)
        _ = conn.execute(
            f"UPDATE games SET {set_clause} WHERE id = ?",
            (*fields.values(), game_id),
        )
        _ = _reconcile_source_state([game_id], conn)
        _ = play_history.give_back(conn.cursor(), [game_id])
        conn.commit()
    return True


# wlib.db holds host account secrets (core/downloads/credentials.py), so it
# and its copies are owner-only. SQLite gives new -wal, -shm and -journal
# files the main file's mode.
_DB_SIDE_SUFFIXES = ("-wal", "-shm", "-journal")


def _create_private_file(path: str) -> None:
    """Create an empty owner-only file; an existing file is left alone."""
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except OSError:
        pass  # It exists, or sqlite3.connect reports the folder it cannot use.


def _make_private(path: str) -> None:
    """Remove group and other access from one wLib file or folder.

    On Windows chmod only reads the owner write bit, so this changes nothing.
    """
    try:
        mode = stat.S_IMODE(os.stat(path).st_mode)
        if mode & 0o077:
            os.chmod(path, mode & ~0o077)
    except OSError:
        pass


def _restrict_db_files() -> None:
    """Make the database, its WAL files and the migration copies owner-only."""
    for path in (DB_PATH, *(DB_PATH + suffix for suffix in _DB_SIDE_SUFFIXES)):
        _make_private(path)
    folder = db_backup_dir()
    if os.path.isdir(folder):
        _make_private(folder)
        for name in list_db_backups():
            _make_private(os.path.join(folder, name))


def _open_database() -> sqlite3.Connection:
    if DATA_DIR_IS_CHOSEN:
        # mode=rw never creates the file, also not when the drive goes away
        # between a check and the open.
        uri = Path(os.path.abspath(DB_PATH)).as_uri() + "?mode=rw"
        return sqlite3.connect(uri, uri=True, timeout=10)
    return sqlite3.connect(DB_PATH, timeout=10)


def get_connection() -> sqlite3.Connection:
    if not DATA_DIR_IS_CHOSEN and not os.path.exists(DB_PATH):
        # An empty file is a new SQLite database; making it here sets the
        # mode before any secret is written.
        _create_private_file(DB_PATH)
    conn = _open_database()
    _ = conn.execute("PRAGMA foreign_keys=ON;")
    return conn


# How old the last change of wlib.db must be before kept answers count. Within
# the resolution of a file time (2 s on FAT) two changes can look like one.
_SETTLED_SECONDS = 3.0


@final
class _KeptAnswers:
    """What read_while_unchanged() read while wlib.db was in one state."""

    def __init__(self, state: tuple[object, ...]) -> None:
        self.state = state
        self.answers: dict[Hashable, object] = {}


_kept = _KeptAnswers(())


def _settled_state() -> tuple[object, ...] | None:
    """What identifies the present content of wlib.db, or None while it can change.

    SQLite removes the WAL file when the last connection closes. Without one,
    everything is in wlib.db and no connection is open, in any process, so a
    later change always gives the file another time.
    """
    path = DB_PATH
    try:
        info = os.stat(path)
        if os.path.lexists(path + "-wal"):
            return None
    except OSError:
        return None
    if time.time() - info.st_mtime < _SETTLED_SECONDS:
        return None  # Also when the clock was set back.
    return path, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def read_while_unchanged[Kept](key: Hashable, read: Callable[[], Kept]) -> Kept:
    """`read()`, or its last answer while nobody changed wlib.db since.

    For what an idle wLib asks again and again: each connection to a database
    that nobody else has open makes the WAL files and deletes them again, so
    the disk never rests. `read` may depend on the database only, and callers
    must not change the answer.
    """
    global _kept
    state = _settled_state()
    if state is None:
        return read()
    kept = _kept
    if kept.state != state:
        kept = _kept = _KeptAnswers(state)
    elif key in kept.answers:
        return cast(Kept, kept.answers[key])
    answer = read()
    kept.answers[key] = answer
    return answer


class _Digest(Protocol):
    def update(self, data: bytes, /) -> None: ...


def _stable_repr(value: object) -> str:
    """repr() that does not depend on hash randomization (set order)."""
    kind = type(value)
    if kind in (set, frozenset):
        items = sorted(_stable_repr(item) for item in cast(set[object], value))
        return f"{type(value).__name__}({items!r})"
    if kind in (tuple, list):
        items = [_stable_repr(item) for item in cast(list[object], value)]
        return f"{type(value).__name__}({items!r})"
    if kind is dict:
        pairs = sorted(
            f"{_stable_repr(key)}:{_stable_repr(item)}"
            for key, item in cast(dict[object, object], value).items()
        )
        return f"dict({pairs!r})"
    return repr(value)


def _code_digest(code: types.CodeType, digest: _Digest, seen: set[str]) -> None:
    digest.update(code.co_code)
    digest.update(repr(code.co_names).encode())
    for const in cast(tuple[object, ...], code.co_consts):
        if isinstance(const, types.CodeType):
            _code_digest(const, digest, seen)
        else:
            digest.update(_stable_repr(const).encode())
    for name in code.co_names:
        if name in seen:
            continue
        seen.add(name)
        value = cast(object, globals().get(name))
        if isinstance(value, types.FunctionType) and value.__module__ == __name__:
            _code_digest(value.__code__, digest, seen)
        elif type(value) in (str, int, float, tuple, list, dict, set, frozenset):
            digest.update(f"{name}={_stable_repr(value)}".encode())


def schema_fingerprint() -> int:
    """A non-zero 31-bit number that changes whenever the migrations change.

    It covers `_migrate_schema`'s code, the helpers in this module it calls
    and the constants they read, so editing any of them reruns the
    migrations once; no version number has to be bumped by hand.
    """
    digest = hashlib.sha256()
    _code_digest(_migrate_schema.__code__, digest, set())
    return (int.from_bytes(digest.digest()[:4], "big") & 0x7FFFFFFF) or 1


def _schema_state(conn: sqlite3.Connection, fingerprint: int) -> int:
    """Fingerprint of the migrations combined with the schema they left.

    Including the stored table, index and trigger SQL means an older wLib
    that ran its own migrations on this file (a downgrade, or another install
    sharing the data folder) changes the value, so the next start migrates
    again instead of trusting a schema it did not leave.
    """
    digest = hashlib.sha256(str(fingerprint).encode())
    for (sql,) in cast(
        list[tuple[str | None]],
        conn.execute(
            "SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type, name"
        ).fetchall(),
    ):
        digest.update(b"\0" + (sql or "").encode())
    return (int.from_bytes(digest.digest()[:4], "big") & 0x7FFFFFFF) or 1


class DatabaseDamagedError(RuntimeError):
    """`wlib.db` failed SQLite's own check; the message tells the user what to do."""


def db_backup_dir() -> str:
    return os.path.join(os.path.dirname(DB_PATH), DB_BACKUP_DIR_NAME)


def list_db_backups() -> list[str]:
    """Names of the pre-migration copies, oldest first."""
    try:
        names = os.listdir(db_backup_dir())
    except OSError:
        return []
    return sorted(name for name in names if _DB_BACKUP_RE.fullmatch(name))


def _check_database(conn: sqlite3.Connection) -> None:
    """Raise `DatabaseDamagedError` when SQLite reports a damaged file."""
    try:
        rows = cast(
            list[tuple[object]], conn.execute("PRAGMA quick_check(1)").fetchall()
        )
        detail = (
            "" if rows == [("ok",)] else str(rows[0][0] if rows else "no result")
        )  # i18n-ignore: like SQLite
    except sqlite3.OperationalError:
        # Locked or unreadable, not damaged; the caller's own query reports it.
        raise
    except sqlite3.DatabaseError as exc:
        detail = str(exc)
    if not detail:
        return
    detail = " ".join(detail.replace("*** in database main ***", "").split())
    backups = list_db_backups()
    if backups:
        recovery = msg(
            "window.start.library_has_copies",
            folder=db_backup_dir(),
            newest=backups[-1],
        )
    else:
        recovery = msg("window.start.library_has_no_copy")
    raise DatabaseDamagedError(
        msg_join(
            [
                msg("window.start.library_damaged", path=DB_PATH, reason=detail),
                recovery,
            ]
        )
    )


def _publish_db_backup(partial: str, target: str) -> None:
    """Publish the finished copy atomically without replacing another copy."""
    if is_windows():
        os.rename(partial, target)  # Windows rename fails if the destination exists.
        return
    try:
        os.link(partial, target)
    except OSError as exc:
        if exc.errno not in (errno.EOPNOTSUPP, errno.ENOSYS, errno.EPERM):
            raise
        # Filesystems such as exFAT can rename a file but cannot hard-link it.
        import ctypes

        rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
        if rename is None:
            raise
        at_fdcwd, rename_noreplace = -100, 1
        if (
            rename(
                at_fdcwd,
                os.fsencode(partial),
                at_fdcwd,
                os.fsencode(target),
                rename_noreplace,
            )
            != 0
        ):
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), target) from exc


def _backup_before_migration() -> str | None:
    """Copy the database to `db-backups/` and keep the newest few copies.

    The caller holds the write lock, so the copy (read through a second
    connection) is the state before this update. A failed copy is reported
    and does not stop the start: refusing to open the library because the
    disk is full would be worse.
    """
    folder = db_backup_dir()
    target = os.path.join(folder, f"wlib-{datetime.now():%Y%m%d-%H%M%S}.db")
    partial = f"{target}.{os.getpid()}.partial"
    if os.path.exists(target):
        # Made this same second, so it already holds the state before this
        # update; a second copy could hold a half-updated one.
        return target
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        _make_private(folder)
        if os.path.exists(partial):
            os.remove(partial)
        # The copy holds the same secrets as wlib.db.
        _create_private_file(partial)
        # The backup API also copies pages that are still in the WAL file.
        with (
            closing(_open_database()) as source,
            closing(sqlite3.connect(partial)) as copy,
        ):
            source.backup(copy)
        try:
            _publish_db_backup(partial, target)
        except FileExistsError:
            pass
        finally:
            with suppress(FileNotFoundError):
                os.remove(partial)
    except (OSError, sqlite3.Error) as exc:
        print(f"[wLib] Could not copy the database before its update: {exc}")
        try:
            os.remove(partial)
        except OSError:
            pass
        return None
    for name in list_db_backups()[:-DB_BACKUP_KEEP]:
        try:
            os.remove(os.path.join(folder, name))
        except OSError:
            pass
    return target


def _ensure_wal_mode(conn: sqlite3.Connection) -> None:
    """Ensure a file-backed database uses WAL journal mode."""
    row = cast(
        tuple[object, ...] | None, conn.execute("PRAGMA journal_mode").fetchone()
    )
    mode = str(row[0]).lower() if row and row[0] is not None else ""
    if mode in ("wal", "memory"):
        return
    # Wait if another wLib process is briefly using the database while we
    # switch the journal mode back to WAL.
    _ = conn.execute("PRAGMA busy_timeout = 120000")
    # SQLite does not use busy_timeout when another connection is writing or
    # switching the mode too: it fails at once, so try again here.
    deadline = time.monotonic() + 120
    while True:
        try:
            updated = cast(
                tuple[object, ...] | None,
                conn.execute("PRAGMA journal_mode=WAL;").fetchone(),
            )
            break
        except sqlite3.OperationalError as error:
            busy = error.sqlite_errorcode & 0xFF == sqlite3.SQLITE_BUSY
            if not busy or time.monotonic() >= deadline:
                raise
            time.sleep(0.05)
    new_mode = str(updated[0]).lower() if updated and updated[0] is not None else ""
    if new_mode != "wal":
        raise sqlite3.OperationalError(
            msg(
                "internal.database.could_not_enable_wal_journal_mode",
                mode=repr(new_mode or "unknown"),
            )
        )


def _capture_legacy_ownership_review_candidates(cursor: sqlite3.Cursor) -> None:
    """Record pre-upgrade pathless games with prior-install evidence once.

    Runs inside ``_migrate_schema()`` when ``games.ownership`` is added so the
    cohort is frozen before startup sync, imports, or user edits can introduce
    new pathless entries. All three settings are device-local.
    """
    captured = cast(
        tuple[object] | None,
        cursor.execute(
            "SELECT value FROM settings WHERE key = ?",
            (OWNERSHIP_REVIEW_CAPTURED_SETTING,),
        ).fetchone(),
    )
    if captured is not None and str(captured[0] or "") == "1":
        return

    # SQLite's default TRIM only removes spaces. Match Python's path
    # predicate both at migration and when rechecking the saved cohort.
    cursor.connection.create_function("wlib_installed", 1, is_installed_path)
    rows = cast(
        list[tuple[int]],
        cursor.execute(
            """
            SELECT g.id FROM games g
            WHERE NOT wlib_installed(g.exe_path)
              AND COALESCE(g.ownership, '') = ''
              AND (
                COALESCE(g.playtime_seconds, 0) > 0
                OR TRIM(COALESCE(g.last_installed_at, '')) != ''
                OR EXISTS (SELECT 1 FROM play_sessions ps WHERE ps.game_id = g.id)
              )
            ORDER BY g.id
            """
        ).fetchall(),
    )
    candidate_ids = [int(row[0]) for row in rows]
    _ = cursor.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
        (OWNERSHIP_REVIEW_CANDIDATES_SETTING, json.dumps(candidate_ids)),
    )
    _ = cursor.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, '1')",
        (OWNERSHIP_REVIEW_CAPTURED_SETTING,),
    )
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
        (OWNERSHIP_REVIEW_DISMISSED_SETTING, "0" if candidate_ids else "1"),
    )


def _seed_lc_source_tags(cursor: sqlite3.Cursor) -> None:
    """Give each LC-filled game its applied LC tags as its last LC tag list.

    Before `source_tags`, the catalog filled LC tags into an empty tag list
    and kept them in `thread_details_baseline`. As the LC list, they stay
    source tags in the first merge instead of counting as user-added tags.
    """
    from core.source_tags import encode_source_tags, split_tags

    rows = cast(
        list[tuple[int, object]],
        cursor.execute(
            f"SELECT id, {BASELINE_COLUMN} FROM games WHERE {BASELINE_COLUMN} IS NOT NULL"
        ).fetchall(),
    )
    for game_id, raw in rows:
        try:
            baseline = cast(object, json.loads(str(raw)))
        except ValueError:
            continue
        if not isinstance(baseline, dict):
            continue
        tags = cast(dict[str, object], baseline).get("tags")
        lc_tags = split_tags(tags) if isinstance(tags, str) else None
        if lc_tags:
            _ = cursor.execute(
                "UPDATE games SET source_tags = ? WHERE id = ?",
                (encode_source_tags({"lc": lc_tags}), game_id),
            )


# Legacy `games` columns the F95 and LC `game_source_state` rows follow.
LEGACY_STATE_COLUMNS = frozenset(
    {
        "f95_url",
        "lc_url",
        "f95_latest_version",
        "f95_latest_at",
        "lc_latest_version",
        "lc_latest_at",
        "thread_completed",
        *THREAD_STATE_COLUMNS,
        THREAD_STATES_AT_COLUMN,
        "lc_thread_completed",
        "lc_thread_completed_at",
    }
)


def _reconcile_source_state(
    game_ids: Sequence[int] | None,
    connection: sqlite3.Connection,
) -> int:
    from core.sources.legacy_state import reconcile_legacy_state

    return reconcile_legacy_state(game_ids, connection=connection)


def reconcile_source_state_in(
    game_ids: Sequence[int], connection: sqlite3.Connection
) -> int:
    """`reconcile_source_state()` for `game_ids` in the caller's transaction.

    For code that writes the legacy columns with its own SQL.
    """
    return _reconcile_source_state(game_ids, connection)


def reconcile_source_state(game_ids: Sequence[int] | None = None) -> int:
    """Set the F95 and LC state rows from the legacy columns (all games by default).

    Runs at start and after a sync merge or a backup import: an older wLib
    or a peer may have changed the columns. Never writes the columns.
    """
    from core.sources.legacy_state import needs_legacy_reconcile

    with closing(get_connection()) as conn:
        # Probe only to the first difference. Re-read under the write lock
        # because another instance may have changed the library meanwhile.
        if not needs_legacy_reconcile(game_ids, conn):
            return 0
        with conn:
            _ = conn.execute("BEGIN IMMEDIATE")
            return _reconcile_source_state(game_ids, conn)


def _follow_data_folder() -> None:
    """Stored paths inside the data folder follow it to another place."""
    folder = os.path.dirname(os.path.abspath(DB_PATH))
    _ = follow_data_folder(
        get_connection,
        folder,
        # A library of an older wLib does not name its folder. It was in the
        # default one, because older versions know no other.
        unknown_root=get_base_data_dir() if DATA_DIR_IS_CHOSEN else "",
    )


def init_db() -> None:
    """Create or upgrade the schema, then make the state rows follow the columns.

    See `_init_schema()`; `reconcile_source_state()` runs on every call.
    """
    _init_schema()
    _follow_data_folder()
    _ = reconcile_source_state()


def _init_schema() -> None:
    """Create or upgrade the schema, skipping the work when it is current.

    `PRAGMA user_version` holds `_schema_state` from the last migration; a
    fresh database starts at 0, so it always migrates. Every call first runs
    SQLite's quick check, and a database that already holds a library is
    copied to `db-backups/` before the migrations change it.
    """
    _restrict_db_files()
    conn = get_connection()
    try:
        _check_database(conn)
        # WAL is stored in the database file, so checking it on every start
        # restores WAL even when the schema is already current. It cannot
        # change inside the migration transaction below.
        _ensure_wal_mode(conn)
        fingerprint = schema_fingerprint()

        def current() -> bool:
            row = cast(
                tuple[int] | None, conn.execute("PRAGMA user_version").fetchone()
            )
            return row is not None and row[0] == _schema_state(conn, fingerprint)

        if current():
            return
        # Another wLib process (the app and the Steam runner) can start the
        # same update. The write lock makes the second one wait, then skip.
        _ = conn.execute("PRAGMA busy_timeout = 120000")
        _ = conn.execute("BEGIN IMMEDIATE")
        if current():
            return
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'games'"
        ).fetchone():
            _ = _backup_before_migration()
        conn.row_factory = sqlite3.Row
        _migrate_schema(conn)
        conn.row_factory = None
        state = _schema_state(conn, fingerprint)
        # PRAGMA takes no parameters; the value is an int computed here.
        _ = conn.execute(f"PRAGMA user_version = {int(state)}")
        conn.commit()
    finally:
        conn.close()


def _add_session_offsets(cursor: sqlite3.Cursor) -> None:
    """Give session times from before wLib 1.0 this device's UTC offset.

    Without one, a session reads as another moment after a time zone change
    and no longer equals its copy in the sync file. Times that have an offset
    stay as they are, so this is safe to run again.
    """
    rows = cast(
        list[tuple[int, object, object]],
        cursor.execute("SELECT id, started_at, ended_at FROM play_sessions").fetchall(),
    )
    for session_id, started_at, ended_at in rows:
        zoned = (with_local_offset(started_at), with_local_offset(ended_at))
        if zoned != (started_at, ended_at):
            _ = cursor.execute(
                "UPDATE play_sessions SET started_at = ?, ended_at = ? WHERE id = ?",
                (*zoned, session_id),
            )


def _migrate_schema(conn: sqlite3.Connection) -> None:
    cursor = conn.cursor()

    # Only a newly created profile should enter setup without a saved step.
    # Detect older, empty libraries before creating tables or writing defaults.
    new_profile = (
        cursor.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name IN ('games', 'settings') LIMIT 1"
        ).fetchone()
        is None
    )

    # Create the Games table
    # f95_url: the F95Zone thread URL to scrape
    # exe_path: the path to the main game executable
    # version: the last known version string from F95Zone
    # progress: optional user notes or completion status
    _ = cursor.execute("""
        CREATE TABLE IF NOT EXISTS games (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            f95_url TEXT,
            exe_path TEXT NOT NULL,
            version TEXT,
            progress TEXT DEFAULT '',
            developer TEXT DEFAULT '',
            last_played TIMESTAMP,
            cover_image_path TEXT
        )
    """)

    # Create a table for Settings (like Proton Path, Default Prefix Path)
    _ = cursor.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
    """)

    if new_profile:
        _ = cursor.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, 'fresh')",
            (ONBOARDING_INTRO_SETTING,),
        )

    _ = cursor.execute("""
        CREATE TABLE IF NOT EXISTS steam_shortcuts (
            account_id TEXT NOT NULL,
            game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
            app_id INTEGER,
            state TEXT NOT NULL,
            art_key TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(account_id, game_id)
        )
    """)
    for key in ("steam_games_mode", "steam_account_id"):
        _ = cursor.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, '')", (key,)
        )

    _ = cursor.execute("""
        CREATE TABLE IF NOT EXISTS game_launch_targets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            game_id INTEGER NOT NULL,
            label TEXT NOT NULL,
            exe_path TEXT NOT NULL,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP,
            updated_at TIMESTAMP,
            FOREIGN KEY(game_id) REFERENCES games(id) ON DELETE CASCADE
        )
    """)
    _ = cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_game_launch_targets_game_order ON game_launch_targets(game_id, sort_order, id)"
    )
    # Version target fields (track-launch-target-versions). Additive; older wLib
    # ignores these columns and treats version targets as ordinary targets.
    launch_target_columns = {
        str(row[1])
        for row in cast(
            list[tuple[object, ...]],
            cursor.execute("PRAGMA table_info(game_launch_targets)").fetchall(),
        )
    }
    for column in LAUNCH_TARGET_VERSION_COLUMNS:
        if column not in launch_target_columns:
            _ = cursor.execute(
                f"ALTER TABLE game_launch_targets ADD COLUMN {column} TEXT NOT NULL DEFAULT ''"
            )
    # Device-local update-trial question state (try-update-before-removing-old).
    # Older wLib ignores these columns and treats the row as a normal kept version.
    if "trial_root" not in launch_target_columns:
        _ = cursor.execute(
            "ALTER TABLE game_launch_targets ADD COLUMN trial_root TEXT NOT NULL DEFAULT ''"
        )
    if "trial_seconds" not in launch_target_columns:
        _ = cursor.execute(
            "ALTER TABLE game_launch_targets ADD COLUMN trial_seconds INTEGER NOT NULL DEFAULT 0"
        )
    # The target's own launch mode; "" follows `games.launch_mode`. Device-local
    # like that column: backups export it, library sync never does.
    if "launch_mode" not in launch_target_columns:
        _ = cursor.execute(
            "ALTER TABLE game_launch_targets ADD COLUMN launch_mode TEXT NOT NULL DEFAULT ''"
        )
    _ = cursor.execute("""
        CREATE TABLE IF NOT EXISTS game_links (
            id INTEGER PRIMARY KEY,
            game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
            source TEXT NOT NULL,
            external_id TEXT NOT NULL,
            url TEXT NOT NULL,
            origin TEXT NOT NULL,
            created_at TIMESTAMP,
            UNIQUE(game_id, source, external_id)
        )
    """)
    _ = cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_game_links_identity ON game_links(source, external_id)"
    )
    # itch slugs used to keep their case; fold them so identities match exactly.
    _ = cursor.execute(
        "UPDATE OR IGNORE game_links SET external_id = lower(external_id) WHERE source = 'itch' AND external_id <> lower(external_id)"
    )
    _ = cursor.execute(
        "DELETE FROM game_links WHERE source = 'itch' AND external_id <> lower(external_id)"
    )
    _ = cursor.execute("""
        CREATE TABLE IF NOT EXISTS companion_tools (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            path TEXT NOT NULL DEFAULT '',
            arguments TEXT NOT NULL DEFAULT '',
            show_on_all_games INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP,
            updated_at TIMESTAMP
        )
    """)
    _ = cursor.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_companion_tools_name ON companion_tools(name COLLATE NOCASE)"
    )
    _ = cursor.execute("""
        CREATE TABLE IF NOT EXISTS game_companion_tools (
            game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
            tool_id INTEGER NOT NULL REFERENCES companion_tools(id) ON DELETE CASCADE,
            visible INTEGER NOT NULL,
            PRIMARY KEY(game_id, tool_id)
        )
    """)
    _ = cursor.execute("""
        CREATE TABLE IF NOT EXISTS play_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
            version TEXT NOT NULL DEFAULT '',
            started_at TEXT NOT NULL,
            ended_at TEXT,
            duration_seconds INTEGER NOT NULL DEFAULT 0
        )
    """)
    _ = cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_play_sessions_game_started ON play_sessions(game_id, started_at)"
    )
    # Play history of games that left the library, and the identities of
    # forgotten ones (core/play_history.py). Exported and synced with the user
    # state. Older wLib ignores the three tables.
    _ = cursor.execute("""
        CREATE TABLE IF NOT EXISTS removed_games (
            uid TEXT PRIMARY KEY,
            title TEXT NOT NULL DEFAULT '',
            developer TEXT NOT NULL DEFAULT '',
            engine TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '',
            f95_url TEXT NOT NULL DEFAULT '',
            lc_url TEXT NOT NULL DEFAULT '',
            links TEXT NOT NULL DEFAULT '[]',
            playtime_seconds INTEGER NOT NULL DEFAULT 0,
            last_played TEXT NOT NULL DEFAULT '',
            last_played_version TEXT NOT NULL DEFAULT '',
            play_status TEXT NOT NULL DEFAULT '',
            completed_at TEXT NOT NULL DEFAULT '',
            date_added TEXT NOT NULL DEFAULT '',
            removed_at TEXT NOT NULL DEFAULT ''
        )
    """)
    _ = cursor.execute("""
        CREATE TABLE IF NOT EXISTS removed_play_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            uid TEXT NOT NULL REFERENCES removed_games(uid) ON DELETE CASCADE,
            version TEXT NOT NULL DEFAULT '',
            started_at TEXT NOT NULL,
            ended_at TEXT,
            duration_seconds INTEGER NOT NULL DEFAULT 0
        )
    """)
    _ = cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_removed_play_sessions_uid ON removed_play_sessions(uid, started_at)"
    )
    _ = cursor.execute("""
        CREATE TABLE IF NOT EXISTS forgotten_games (
            uid TEXT PRIMARY KEY,
            at TEXT NOT NULL DEFAULT ''
        )
    """)
    # The number (games.id) that a game had before a sync or a restored library
    # copy removed it. Save backups, sandboxes and web player data are kept by
    # that number. Device-local: never exported or synced, watched by no sync
    # trigger; older wLib ignores it.
    _ = cursor.execute("""
        CREATE TABLE IF NOT EXISTS removed_game_numbers (
            uid TEXT PRIMARY KEY,
            game_id INTEGER NOT NULL
        )
    """)
    # Device-local version install and lifecycle history. Additive, never
    # exported or synced, and watched by no sync trigger; older wLib ignores it.
    _ = cursor.execute("""
        CREATE TABLE IF NOT EXISTS game_version_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
            version TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL,
            at TEXT NOT NULL
        )
    """)
    _ = cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_game_version_events_game_at ON game_version_events(game_id, at)"
    )
    # Device-local download queue (core/downloads/queue.py). No foreign key:
    # the queue deletes a removed game's jobs together with their data. The
    # rows never hold a download link, tracker address or passkey, and are
    # never exported or synced.
    _ = cursor.execute("""
        CREATE TABLE IF NOT EXISTS download_jobs (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            game_id INTEGER NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            version TEXT NOT NULL DEFAULT '',
            position INTEGER NOT NULL DEFAULT 0,
            state TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            error_code TEXT NOT NULL DEFAULT '',
            error_text TEXT NOT NULL DEFAULT '',
            error_message TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT '{}',
            bytes_done INTEGER NOT NULL DEFAULT 0,
            bytes_total INTEGER,
            retries INTEGER NOT NULL DEFAULT 0,
            retry_at REAL,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            finished_at REAL
        )
    """)
    _ = cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_download_jobs_position ON download_jobs(position)"
    )
    # `error_text` is English, which older versions show. This is the same
    # message with its name, so that it shows in the language in use.
    download_job_columns = {
        str(row[1])
        for row in cast(
            list[tuple[object, ...]],
            cursor.execute("PRAGMA table_info(download_jobs)").fetchall(),
        )
    }
    if "error_message" not in download_job_columns:
        _ = cursor.execute(
            "ALTER TABLE download_jobs ADD COLUMN error_message TEXT NOT NULL DEFAULT ''"
        )
    # Device-local cache of per-source values and non-F95/LC version state
    # (core/sources/). Rebuilt from the catalog; never exported or synced.
    _ = cursor.execute("""
        CREATE TABLE IF NOT EXISTS game_source_state (
            game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
            source TEXT NOT NULL,
            external_id TEXT NOT NULL,
            origin TEXT NOT NULL,
            field_values TEXT NOT NULL DEFAULT '{}',
            values_at TEXT NOT NULL DEFAULT '',
            latest_version TEXT NOT NULL DEFAULT '',
            latest_at TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (game_id, source)
        )
    """)
    _ = cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_game_source_state_source ON game_source_state(source, external_id)"
    )
    # Per-source dev status (decouple-source-core). Additive; older wLib
    # ignores the columns. F95 and LC rows follow the legacy games columns.
    state_columns = {
        str(row[1])
        for row in cast(
            list[tuple[object, ...]],
            cursor.execute("PRAGMA table_info(game_source_state)").fetchall(),
        )
    }
    for column in GAME_SOURCE_STATE_STATUS_COLUMNS:
        if column not in state_columns:
            _ = cursor.execute(
                f"ALTER TABLE game_source_state ADD COLUMN {column} TEXT NOT NULL DEFAULT ''"
            )

    # Device-local per-field source evidence and applied origins
    # (metadata-resolution foundations). Additive, never exported or synced,
    # and watched by no sync trigger; older wLib ignores both tables.
    from core.sources.evidence_storage import create_tables as create_evidence_tables

    create_evidence_tables(cursor)

    # Device-local cache of the signed-in DLsite account's game purchases
    # (design D2). Never exported, synced or backed up; older wLib ignores it.
    _ = cursor.execute(f"""
        CREATE TABLE IF NOT EXISTS dlsite_purchases (
            {", ".join(f"{name} {kind}" for name, kind in DLSITE_PURCHASE_COLUMNS)},
            PRIMARY KEY (workno)
        )
    """)

    # Device-local record of provider update-check outcomes (core/sources/health.py).
    # Additive, never exported or synced, and watched by no sync trigger; older wLib ignores it.
    _ = cursor.execute("""
        CREATE TABLE IF NOT EXISTS source_health (
            site TEXT NOT NULL,
            operation TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT '',
            code TEXT NOT NULL DEFAULT '',
            first_failed_at TEXT NOT NULL DEFAULT '',
            last_failed_at TEXT NOT NULL DEFAULT '',
            last_success_at TEXT NOT NULL DEFAULT '',
            retry_at TEXT NOT NULL DEFAULT '',
            game_ids TEXT NOT NULL DEFAULT '[]',
            pending INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (site, operation)
        )
    """)

    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('proton_path', '')"
    )
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('wine_prefix_path', '')"
    )
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('enable_logging', 'false')"
    )
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('sandbox_new_games', 'false')"
    )
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('block_network_new_games', 'false')"
    )
    for key in lewdcorner.LC_SETTINGS:
        _ = cursor.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, '0')", (key,)
        )
    # The old "I have LC Plus" switch: on becomes Yes, off becomes Auto. Once only.
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) SELECT ?, CASE WHEN lower(trim(value)) "
        + "IN ('1', 'true', 'on', 'yes') THEN 'yes' ELSE 'auto' END FROM settings WHERE key = 'lc_plus'",
        (lewdcorner.LC_PLUS_MODE,),
    )
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES (?, 'auto')",
        (lewdcorner.LC_PLUS_MODE,),
    )
    for key in ("gamemode_enabled", "mangohud_enabled"):
        _ = cursor.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, 'false')", (key,)
        )
    for key, value in gamescope.SETTINGS_DEFAULTS.items():
        _ = cursor.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (key, value)
        )
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('sandboxie_custom_path', '')"
    )
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('locale_emulator_path', '')"
    )
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('auto_update_check', 'weekly')"
    )
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('update_notifications', 'on')"
    )
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('last_update_check', '')"
    )
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
        (F95_FULL_VERSIONS_SINCE_SETTING, utc_now_iso()),
    )
    _ = cursor.execute("DELETE FROM settings WHERE key = 'playwright_browsers_path'")
    _ = cursor.execute(
        f"INSERT OR IGNORE INTO settings (key, value) VALUES ('{RPGMAKER_LINUX_RUNNER_SETTING}', '')"
    )
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('library_folder', '')"
    )
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('library_folders', '[]')"
    )
    _ = cursor.execute(
        """UPDATE settings SET value = json_array((SELECT value FROM settings WHERE key = 'library_folder'))
        WHERE key = 'library_folders' AND value = '[]'
        AND COALESCE((SELECT value FROM settings WHERE key = 'library_folder'), '') != ''"""
    )
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('library_folder_pattern', ?)",
        (DEFAULT_LIBRARY_FOLDER_PATTERN,),
    )
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('downloads_folder', ?)",
        (default_downloads_folder(),),
    )
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('download_detection_enabled', 'true')"
    )
    _ = cursor.execute(
        "INSERT OR IGNORE INTO settings (key, value) VALUES ('dismissed_download_archives', '[]')"
    )

    # Safely migrate existing DBs by adding new columns
    _ = cursor.execute("PRAGMA table_info(games)")
    table_info_rows = cast(list[tuple[object, ...]], cursor.fetchall())
    existing_columns = {
        str(row[1]) for row in table_info_rows if len(row) > 1 and row[1]
    }

    new_columns = [
        ("lc_url", "TEXT DEFAULT ''"),
        ("lc_mode", "TEXT DEFAULT ''"),
        ("lc_dismissed", "TEXT DEFAULT ''"),
        ("steam_shortcut", "BOOLEAN DEFAULT 0"),
        ("cover_local", "TEXT"),
        # The cover of the user that the synced computers agreed on
        # (core/own_covers.py, JSON; '' is unknown). Synced, never exported.
        ("own_cover", "TEXT NOT NULL DEFAULT ''"),
        # SHA-256 of the file in `cover_local`; '' is not worked out yet.
        # Device-local: never exported or synced.
        ("cover_local_sha256", "TEXT NOT NULL DEFAULT ''"),
        ("cover_cache", "TEXT"),
        ("cover_cache_url", "TEXT"),
        ("tags", "TEXT DEFAULT ''"),
        ("tags_user_edited", "BOOLEAN DEFAULT 0"),
        ("f95_tags", "TEXT"),
        ("user_f95_tags", "TEXT DEFAULT ''"),
        # The last LC, DLsite and VNDB tag lists (JSON object, NULL = none yet).
        ("source_tags", "TEXT"),
        # Tag contributor policy and explicit personal tag edits
        # (core/source_tags.py), portable. Blank: never written.
        ("tag_policy", "TEXT NOT NULL DEFAULT ''"),
        ("tag_edits", "TEXT NOT NULL DEFAULT ''"),
        # The game's gallery choice (core/artwork.py), portable. Blank: never
        # written; `{}`: an explicit return to automatic.
        ("gallery_choice", "TEXT NOT NULL DEFAULT ''"),
        # Version and status tracking policy (core/tracking_policy.py),
        # portable intent only. Blank: never written; `{}`: an explicit clear.
        # What each source reported stays device-local in game_source_state.
        (TRACKING_POLICY_COLUMN, "TEXT NOT NULL DEFAULT ''"),
        # Download source order and purchase preference
        # (core/download_policy.py), portable intent only. Blank: never
        # written; `{}`: an explicit clear. DLsite sign-in and purchases stay
        # on the device.
        (DOWNLOAD_POLICY_COLUMN, "TEXT NOT NULL DEFAULT ''"),
        ("rating", "TEXT DEFAULT ''"),
        ("rating_count", "INTEGER"),
        ("rating_updated_at", "TEXT DEFAULT ''"),
        ("command_line_args", "TEXT DEFAULT ''"),
        ("status", "TEXT DEFAULT ''"),
        ("rating_graphics", "REAL DEFAULT 0"),
        ("rating_story", "REAL DEFAULT 0"),
        ("rating_fappability", "REAL DEFAULT 0"),
        ("rating_gameplay", "REAL DEFAULT 0"),
        ("engine", "TEXT DEFAULT ''"),
        ("latest_version", "TEXT DEFAULT ''"),
        ("f95_latest_version", "TEXT DEFAULT ''"),
        ("f95_latest_at", "TEXT DEFAULT ''"),
        ("lc_latest_version", "TEXT DEFAULT ''"),
        ("lc_latest_at", "TEXT DEFAULT ''"),
        ("latest_site", "TEXT DEFAULT ''"),
        ("run_japanese_locale", "BOOLEAN DEFAULT 0"),
        ("run_wayland", "BOOLEAN DEFAULT 0"),
        ("display_server", "TEXT DEFAULT 'default'"),
        ("auto_inject_ce", "BOOLEAN DEFAULT 0"),
        ("gamemode", "TEXT DEFAULT 'default'"),
        ("mangohud", "TEXT DEFAULT 'default'"),
        ("gamescope", "TEXT DEFAULT 'default'"),
        ("gamescope_resolution", "TEXT DEFAULT ''"),
        ("gamescope_scaler", "TEXT DEFAULT ''"),
        ("gamescope_filter", "TEXT DEFAULT ''"),
        ("gamescope_args", "TEXT DEFAULT ''"),
        ("html_player", "TEXT DEFAULT ''"),
        ("sandbox_enabled", "BOOLEAN DEFAULT 0"),
        ("block_network", "BOOLEAN DEFAULT 0"),
        ("custom_prefix", "TEXT DEFAULT ''"),
        ("proton_version", "TEXT DEFAULT ''"),
        ("playtime_seconds", "INTEGER DEFAULT 0"),
        ("last_played", "TIMESTAMP"),
        ("last_installed_at", "TIMESTAMP"),
        ("date_added", "TIMESTAMP"),
        ("play_status", f"TEXT DEFAULT '{DEFAULT_PLAY_STATUS}'"),
        ("is_favorite", "BOOLEAN DEFAULT 0"),
        ("thread_main_post_last_edit_at", "TIMESTAMP"),
        ("thread_main_post_checked_at", "TIMESTAMP"),
        ("thread_completed", "BOOLEAN DEFAULT 0"),
        # The last live LC read's Completed prefix (NULL: no read yet). Device-local;
        # it lets an F95 read clear `thread_completed` once LC no longer sets it.
        ("lc_thread_completed", "INTEGER"),
        # When `lc_thread_completed` was observed (ISO UTC); device-local.
        ("lc_thread_completed_at", "TEXT"),
        # No default: NULL means the thread's state is not known yet.
        ("thread_onhold", "INTEGER"),
        ("thread_abandoned", "INTEGER"),
        ("thread_states_at", "TEXT"),
        ("launch_mode", f"TEXT DEFAULT '{DEFAULT_LAUNCH_MODE}'"),
        ("finished_version", "TEXT DEFAULT ''"),
        # When the game was set to Completed; blank: not known. Exported and
        # synced in user_state.
        ("completed_at", "TEXT NOT NULL DEFAULT ''"),
        ("last_played_version", "TEXT DEFAULT ''"),
        ("skipped_version", "TEXT DEFAULT ''"),
        ("collections", "TEXT DEFAULT '[]'"),
        ("note_links", "TEXT DEFAULT '[]'"),
        ("screenshots", "TEXT DEFAULT '[]'"),
        ("save_path_override", "TEXT DEFAULT ''"),
        # Optional name of the canonical default launch target ("" shows "Default").
        ("default_target_label", "TEXT DEFAULT ''"),
        # Device-local, never synced: {"exe_path", "version"} while the default
        # target is a part that does not hold the installed release (`version`).
        ("default_part", "TEXT DEFAULT ''"),
        # Device-local: the installed version that the synced computers share
        # while the files here are of another one (`version`). NULL: no
        # difference. The sync file gets this value in place of `version`.
        ("synced_version", "TEXT"),
        # The default target's own launch mode; "" follows `launch_mode`.
        # Device-local, never synced; exported in backups with the targets.
        ("default_launch_mode", "TEXT NOT NULL DEFAULT ''"),
        ("sync_uid", "TEXT"),
        # F95 first-post details (core/thread_details.py); lists are JSON text.
        ("overview", "TEXT DEFAULT ''"),
        ("original_title", "TEXT DEFAULT ''"),
        ("aliases", "TEXT DEFAULT '[]'"),
        ("language", "TEXT DEFAULT ''"),
        ("external_links", "TEXT DEFAULT '[]'"),
        ("thread_details_baseline", "TEXT"),
        ("primary_source", "TEXT DEFAULT ''"),
        ("ignored_sources", "TEXT DEFAULT '[]'"),
        # The listing chosen as each provider's default (core/source_choices.py).
        # Blank: never chosen. Portable: exported and synced.
        (SOURCE_LISTINGS_COLUMN, "TEXT NOT NULL DEFAULT ''"),
        # Field preferences (core/metadata_preferences.py), portable: the
        # source each field follows and the fields copied as personal values.
        # Blank: never written; `{}` / `[]`: an explicit clear.
        (FIELD_CHOICES_COLUMN, "TEXT NOT NULL DEFAULT ''"),
        (PERSONAL_FIELDS_COLUMN, "TEXT NOT NULL DEFAULT ''"),
        # Catalog match review (core/match_review.py): 1 keeps the game out of
        # unsolicited suggestions; the JSON list holds rejected "kind:id" keys.
        (MATCH_EXCLUDED_COLUMN, "INTEGER NOT NULL DEFAULT 0"),
        (UPDATE_CHECKS_OFF_COLUMN, "INTEGER NOT NULL DEFAULT 0"),
        # Written by record_update_checks(). Device-local: never exported or synced.
        (UPDATE_CHECKED_AT_COLUMN, "TEXT NOT NULL DEFAULT ''"),
        (UPDATE_CHECK_FAILED_AT_COLUMN, "TEXT NOT NULL DEFAULT ''"),
        # Written by store_thread_update(). Device-local: never exported or synced.
        (F95_FULL_VERSION_COLUMN, "TEXT"),
        (MATCH_REJECTIONS_COLUMN, "TEXT NOT NULL DEFAULT '[]'"),
        # One series per game and its position label (core/series.py).
        ("series", "TEXT NOT NULL DEFAULT ''"),
        ("series_order", "TEXT NOT NULL DEFAULT ''"),
        # Launch commands (core/launch_commands.py): exported with the launch
        # settings, never synced. Only the Game Detail form writes them.
        ("pre_launch_command", "TEXT NOT NULL DEFAULT ''"),
        ("post_exit_command", "TEXT NOT NULL DEFAULT ''"),
        # 1 while the commands came from an import and wait for Allow.
        # Device-local: never exported or synced.
        ("launch_commands_review", "INTEGER NOT NULL DEFAULT 0"),
        # EasyRPG Player for RPG Maker 2000/2003 games: '' follows the host
        # default, 'on' uses it, 'off' never does (core/easyrpg.py). Not a
        # launch mode: wLib 1.1.0 resets unknown launch modes. Exported in
        # launch_config, not synced.
        ("easyrpg_mode", "TEXT NOT NULL DEFAULT ''"),
        # RPG Maker Linux runner, MV and MZ games: the scripts that load at the
        # start (core/runner_scripts.py; '' follows the default, 'none' loads
        # nothing) and the NW.js version (core/nwjs_versions.py; '' is the
        # newest installed one). Exported in launch_config, not synced.
        ("runner_scripts", "TEXT NOT NULL DEFAULT ''"),
        ("nwjs_version", "TEXT NOT NULL DEFAULT ''"),
        # Independent ownership classification: '' (legacy unset), 'owned',
        # 'wishlist', or 'unknown'. Exported and synced in user_state.
        ("ownership", "TEXT NOT NULL DEFAULT ''"),
        # Portable user-authored game details (core/manual_details.py).
        ("publisher", "TEXT NOT NULL DEFAULT ''"),
        ("release_date", "TEXT NOT NULL DEFAULT ''"),
        ("translation_status", "TEXT NOT NULL DEFAULT ''"),
        ("development_status", "TEXT NOT NULL DEFAULT ''"),
        ("user_screenshots", "TEXT NOT NULL DEFAULT '[]'"),
        # Places of the user's added screenshot files between those links
        # (core/user_screenshots.py). Device-local: never exported or synced.
        (USER_SCREENSHOT_FILES_COLUMN, "TEXT NOT NULL DEFAULT '[]'"),
        # Portable user-managed web bookmarks (core/personal_bookmarks.py).
        ("personal_bookmarks", "TEXT NOT NULL DEFAULT '[]'"),
        # Portable per-game and per-field metadata locks (core/metadata_locks.py).
        (METADATA_LOCKED_COLUMN, "BOOLEAN DEFAULT 0"),
        (LOCKED_FIELDS_COLUMN, "TEXT NOT NULL DEFAULT '[]'"),
    ]

    for col_name, col_type in new_columns:
        if col_name not in existing_columns:
            _ = cursor.execute(f"ALTER TABLE games ADD COLUMN {col_name} {col_type}")

    if "ownership" not in existing_columns:
        _capture_legacy_ownership_review_candidates(cursor)

    if "f95_latest_version" not in existing_columns:
        _ = cursor.execute(
            """UPDATE games SET f95_latest_version = latest_version, latest_site = 'f95'
            WHERE TRIM(COALESCE(latest_version, '')) != ''
              AND TRIM(COALESCE(f95_url, '')) != ''"""
        )

    if "source_tags" not in existing_columns:
        _seed_lc_source_tags(cursor)

    if "rating_count" not in existing_columns:
        _ = cursor.execute(
            """SELECT id, rating FROM games
            WHERE TRIM(COALESCE(f95_url, '')) != ''
              AND TRIM(COALESCE(rating, '')) != ''"""
        )
        for row in cast(list[sqlite3.Row], cursor.fetchall()):
            count = parse_f95_rating_text_count(cast(object, row["rating"]))
            if count is not None:
                _ = cursor.execute(
                    "UPDATE games SET rating_count = ? WHERE id = ?",
                    (count, row["id"]),
                )

    # A stable per-game identity lets sync follow a game whose title or
    # thread URL changed on another device instead of replacing it.
    _ = cursor.execute(
        f"UPDATE games SET sync_uid = {_NEW_SYNC_UID_SQL} WHERE sync_uid IS NULL OR sync_uid = ''"
    )
    _ = cursor.execute("DROP TRIGGER IF EXISTS games_assign_sync_uid")
    _ = cursor.execute(
        f"""CREATE TRIGGER games_assign_sync_uid AFTER INSERT ON games
        WHEN NEW.sync_uid IS NULL OR NEW.sync_uid = ''
        BEGIN UPDATE games SET sync_uid = {_NEW_SYNC_UID_SQL} WHERE id = NEW.id; END"""
    )
    _ = cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_games_sync_uid ON games(sync_uid)"
    )

    try:
        _ = cursor.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_games_f95_url_unique ON games(f95_url) WHERE f95_url IS NOT NULL AND f95_url != ''"
        )
    except sqlite3.IntegrityError:
        print(
            "[wLib] Warning: duplicate f95_url values exist; unique index not applied"
        )

    try:
        _ = cursor.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_games_lc_url_unique "
            + "ON games(lc_url) WHERE lc_url IS NOT NULL AND lc_url != ''"
        )
    except sqlite3.IntegrityError:
        print("[wLib] Warning: duplicate lc_url values exist; unique index not applied")
    rows = cast(
        list[tuple[int, str]],
        cursor.execute(
            "SELECT id, lc_url FROM games WHERE lc_url IS NOT NULL AND lc_url != '' ORDER BY id"
        ).fetchall(),
    )
    for game_id, stored_url in rows:
        normalized = lewdcorner.normalize_thread_url(stored_url)
        if normalized and normalized != stored_url:
            try:
                _ = cursor.execute(
                    "UPDATE games SET lc_url = ? WHERE id = ?", (normalized, game_id)
                )
            except sqlite3.IntegrityError:
                continue

    _normalize_game_play_statuses(cursor, existing_columns | {"play_status"})
    _migrate_archived_status_settings(cursor)
    _normalize_game_f95_urls(cursor)
    launch_mode_placeholders = ", ".join("?" for _ in CANONICAL_LAUNCH_MODES)
    _ = cursor.execute(
        f"UPDATE games SET launch_mode = ? WHERE launch_mode IS NULL OR TRIM(launch_mode) = '' OR launch_mode NOT IN ({launch_mode_placeholders})",
        (DEFAULT_LAUNCH_MODE, *CANONICAL_LAUNCH_MODES),
    )

    # Whole milliseconds since the Unix epoch. Adding '+0.001 seconds' to a
    # floating-point Julian day can format back to the same millisecond on
    # older SQLite, so the stored time would not move forward. Older SQLite also
    # reads some times one millisecond too low (".123" as 122 ms), so the step
    # is two: the new time is always later than the stored one.
    def _epoch_ms(expr: str) -> str:
        return f"CAST(ROUND((julianday({expr}) - 2440587.5) * 86400000.0) AS INTEGER)"

    stored_ms = _epoch_ms("settings.value")
    now_ms = _epoch_ms("excluded.value")
    bump_sync_time = f"""
        INSERT INTO settings (key, value)
        VALUES ('sync_local_modified_at', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        ON CONFLICT(key) DO UPDATE SET value = CASE
            WHEN {stored_ms} >= {now_ms}
            THEN strftime('%Y-%m-%dT%H:%M:%S', ({stored_ms} + 2) / 1000, 'unixepoch')
                || printf('.%03dZ', ({stored_ms} + 2) % 1000)
            ELSE excluded.value END;
    """
    for action in ("INSERT", "DELETE"):
        for table, prefix in (
            ("game_links", "sync_game_links"),
            ("games", "sync_games"),
        ):
            trigger = f"{prefix}_{action.lower()}"
            # Recreate on every start so upgraded databases pick up
            # changes to the bump statement.
            _ = cursor.execute(f"DROP TRIGGER IF EXISTS {trigger}")
            _ = cursor.execute(
                f"CREATE TRIGGER {trigger} AFTER {action} ON {table} BEGIN {bump_sync_time} END"
            )
    columns = ", ".join(SYNC_GAME_COLUMNS)
    changed = " OR ".join(
        f"OLD.{column} IS NOT NEW.{column}" for column in SYNC_GAME_COLUMNS
    )
    # A version set on this computer is the shared one again.
    _ = cursor.execute("DROP TRIGGER IF EXISTS games_clear_synced_version")
    _ = cursor.execute("""
        CREATE TRIGGER games_clear_synced_version AFTER UPDATE OF version ON games
        WHEN NEW.synced_version IS NOT NULL AND OLD.version IS NOT NEW.version
        BEGIN UPDATE games SET synced_version = NULL WHERE id = NEW.id; END
    """)
    _migrate_own_covers(cursor)
    # LC's engine "Other" is the engine F95 names "Others". Costs nothing once done.
    _ = cursor.execute("UPDATE games SET engine = 'Others' WHERE engine = 'Other'")
    # Recreate on every start so upgraded databases watch columns added
    # after the trigger was first created.
    _ = cursor.execute("DROP TRIGGER IF EXISTS sync_games_update")
    _ = cursor.execute(
        f"CREATE TRIGGER sync_games_update AFTER UPDATE OF {columns} ON games WHEN {changed} BEGIN {bump_sync_time} END"
    )
    # Without its trigger: the added offsets are no change of the library.
    _ = cursor.execute("DROP TRIGGER IF EXISTS sync_play_sessions_update")
    _add_session_offsets(cursor)
    keys = ", ".join(f"'{key}'" for key in GENERAL_SETTINGS_KEYS)
    for action in ("INSERT", "UPDATE", "DELETE"):
        for table in (
            "play_sessions",
            "removed_games",
            "removed_play_sessions",
            "forgotten_games",
        ):
            trigger = f"sync_{table}_{action.lower()}"
            _ = cursor.execute(f"DROP TRIGGER IF EXISTS {trigger}")
            _ = cursor.execute(
                f"CREATE TRIGGER {trigger} AFTER {action} ON {table} BEGIN {bump_sync_time} END"
            )
        row = "OLD" if action == "DELETE" else "NEW"
        condition = f"{row}.key IN ({keys})"  # i18n-ignore: SQL
        if action == "UPDATE":
            condition += " AND OLD.value IS NOT NEW.value"
        _ = cursor.execute(f"DROP TRIGGER IF EXISTS sync_settings_{action.lower()}")
        _ = cursor.execute(
            f"CREATE TRIGGER sync_settings_{action.lower()} AFTER {action} ON settings WHEN {condition} BEGIN {bump_sync_time} END"
        )


def _migrate_own_covers(cursor: sqlite3.Cursor) -> None:
    """Device-local: pictures in the sync location that wLib may delete later.

    A row without `name` is a picture that this computer saw go out of use. A row
    with one is a file under an old passphrase, whose name cannot be worked out
    again."""
    _ = cursor.execute("""
        CREATE TABLE IF NOT EXISTS retired_covers (
            sha256 TEXT NOT NULL,
            ext TEXT NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            since TEXT NOT NULL,
            PRIMARY KEY (sha256, name)
        )
    """)

    def picture(row: str, field: str) -> str:
        return f"(CASE WHEN json_valid({row}.own_cover) THEN COALESCE(json_extract({row}.own_cover, '$.{field}'), '') ELSE '' END)"  # i18n-ignore: SQL

    retire = f"""INSERT INTO retired_covers (sha256, ext, name, since)
        VALUES ({picture("OLD", "sha256")}, {picture("OLD", "ext")}, '', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
        ON CONFLICT(sha256, name) DO UPDATE SET since = excluded.since;"""
    # Triggers, so that a sync, an import, a removal and an older wLib all count.
    for name, event, condition in (
        (
            "own_covers_replaced",
            "UPDATE OF own_cover",
            f" AND {picture('OLD', 'sha256')} != {picture('NEW', 'sha256')}",
        ),
        ("own_covers_deleted", "DELETE", ""),
    ):
        _ = cursor.execute(f"DROP TRIGGER IF EXISTS {name}")
        _ = cursor.execute(
            f"CREATE TRIGGER {name} AFTER {event} ON games "
            + f"WHEN {picture('OLD', 'sha256')} != ''{condition} BEGIN {retire} END"
        )
    # Whoever replaces the file, an older wLib too: its checksum is unknown again.
    _ = cursor.execute("DROP TRIGGER IF EXISTS games_clear_cover_checksum")
    _ = cursor.execute("""
        CREATE TRIGGER games_clear_cover_checksum AFTER UPDATE OF cover_local ON games
        WHEN OLD.cover_local IS NOT NEW.cover_local AND NEW.cover_local_sha256 != ''
        BEGIN UPDATE games SET cover_local_sha256 = '' WHERE id = NEW.id; END
    """)


def resolve_new_game_isolation_defaults(
    *,
    sandbox_enabled: bool | None = None,
    block_network: bool | None = None,
    cursor: sqlite3.Cursor | None = None,
) -> tuple[bool, bool]:
    """Return ``(sandbox_enabled, block_network)`` for a newly inserted game.

    An explicit value always wins. Otherwise each reads its ``*_new_games``
    setting (through ``cursor`` when given so open transactions stay on one
    connection). On Windows, the ``block_network`` default applies only when
    the resolved ``sandbox_enabled`` is True.
    """

    def read_flag(key: str) -> bool:
        if cursor is not None:
            _ = cursor.execute("SELECT value FROM settings WHERE key = ?", (key,))
            row = cast(tuple[object, ...] | None, cursor.fetchone())
            return bool(_coerce_bool_int(row[0] if row else None))
        return bool(_coerce_bool_int(get_setting(key)))

    resolved_sandbox = (
        bool(sandbox_enabled)
        if sandbox_enabled is not None
        else read_flag("sandbox_new_games")
    )
    if block_network is not None:
        resolved_network = bool(block_network)
    else:
        default_network = read_flag("block_network_new_games")
        resolved_network = default_network and (resolved_sandbox or not is_windows())
    return resolved_sandbox, resolved_network


# CRUD Operations for Games
def add_game(
    title: str,
    exe_path: str,
    f95_url: str = "",
    version: str = "",
    cover_image: str = "",
    tags: str | list[str] = "",
    rating: str = "",
    developer: str = "",
    engine: str = "",
    run_japanese_locale: bool = False,
    run_wayland: bool = False,
    auto_inject_ce: bool = False,
    custom_prefix: str = "",
    proton_version: str = "",
    launch_mode: str = DEFAULT_LAUNCH_MODE,
    command_line_args: str = "",
    sandbox_enabled: bool | None = None,
    block_network: bool | None = None,
    *,
    lc_url: str = "",
    lc_mode: str = "",
    lc_dismissed: str = "",
    screenshots: Sequence[str] = (),
    original_title: str = "",
    last_installed_at: str | None = None,
    user_links: Sequence[Mapping[str, object]] = (),
    personal_bookmarks: object = None,
    ownership: str = "",
    collections: Sequence[str] | None = None,
    site_tags: Sequence[str] = (),
) -> int | None:
    """Insert a game and return its ID.

    ``collections``: None puts the game in the collection chosen for new games,
    a list in exactly those collections. Names that no longer exist are left
    out, so a long archive install still finishes. ``cover_image`` that is no web
    link is left out too, because the extension and installs call this as well."""
    cover_image = web_cover_link(cover_image) or ""
    # tags might be a list, so convert to comma-separated string if needed
    if isinstance(tags, list):
        tags = ", ".join(str(tag) for tag in tags)

    normalized_url = normalize_thread_url(f95_url)
    normalized_lc = lewdcorner.validated_thread_url(lc_url)
    mode = lewdcorner.mode_for_write(
        normalized_lc, lewdcorner.normalize_mode(lc_mode) == "off"
    )

    now_iso = local_now_iso()

    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        _ = conn.execute("BEGIN IMMEDIATE")
        if normalized_lc and _find_lc_game_row(conn, normalized_lc):
            raise sqlite3.IntegrityError(
                msg(
                    "library.message.lewdcorner_thread_already_in_library",
                    address=normalized_lc,
                )
            )
        if (
            normalized_url
            and find_matching_game_row(cursor, normalized_url) is not None
        ):
            raise sqlite3.IntegrityError(msg("internal.database.duplicate_f95_url"))

        resolved_sandbox, resolved_network = resolve_new_game_isolation_defaults(
            sandbox_enabled=sandbox_enabled,
            block_network=block_network,
            cursor=cursor,
        )
        stored_ownership = resolve_ownership(ownership, exe_path)
        stored_bookmarks = (
            json.dumps(
                validate_personal_bookmarks(personal_bookmarks), ensure_ascii=False
            )
            if personal_bookmarks is not None
            else "[]"
        )
        stored_collections = json.dumps(_new_row_collections(cursor, collections))
        _ = cursor.execute(
            "INSERT INTO games (title, original_title, exe_path, ownership, f95_url, lc_url, lc_mode, lc_dismissed, version, cover_image_path, tags, rating, developer, engine, run_japanese_locale, run_wayland, auto_inject_ce, custom_prefix, proton_version, launch_mode, date_added, last_installed_at, play_status, command_line_args, sandbox_enabled, block_network, screenshots, personal_bookmarks, collections) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                title,
                thread_detail_column_value("original_title", original_title),
                exe_path,
                stored_ownership,
                normalized_url,
                normalized_lc,
                mode,
                lc_dismissed,
                version,
                cover_image,
                tags,
                rating,
                developer,
                engine,
                _coerce_bool_int(run_japanese_locale),
                _coerce_bool_int(run_wayland),
                _coerce_bool_int(auto_inject_ce),
                custom_prefix,
                proton_version,
                normalize_launch_mode(launch_mode),
                now_iso,
                last_installed_at,
                DEFAULT_PLAY_STATUS,
                command_line_args,
                _coerce_bool_int(resolved_sandbox),
                _coerce_bool_int(resolved_network),
                json.dumps(list(screenshots)),
                stored_bookmarks,
                stored_collections,
            ),
        )
        game_id = cursor.lastrowid
        if game_id is not None:
            if site_tags:
                edits = record_user_edit(
                    site_tags, _tag_list(tags), TagEdits(), site_tags
                )
                _ = cursor.execute(
                    "UPDATE games SET tag_edits = ? WHERE id = ?",
                    (encode_tag_edits(edits), game_id),
                )
            # The F95 and LC state rows of the new game, in the same transaction.
            _ = _reconcile_source_state([game_id], conn)
            if user_links:
                replace_game_links(game_id, "user", user_links, connection=conn)
            _ = play_history.give_back(cursor, [game_id])
        conn.commit()
    return game_id


def _tag_list(value: object) -> list[str]:
    """A stored comma list as tags: stripped, no empty ones, first of each key."""
    from core.f95_tags import split_tags

    return split_tags(value) or []


def _merge_tag_lists(*lists: Sequence[str]) -> list[str]:
    from core.f95_tags import split_tags

    return split_tags(",".join(tag for tags in lists for tag in tags)) or []


def insert_wishlist_game(
    cursor: sqlite3.Cursor,
    *,
    title: str,
    f95_url: str,
    lc_url: str = "",
    version: str = "",
    developer: str = "",
    engine: str = "",
    cover_image: str = "",
    f95_tags: str = "",
    extra_tags: Sequence[str] = (),
    rating: str = "",
    thread_completed: bool | None = None,
    ownership: Ownership = OWNERSHIP_WISHLIST,
    link: Mapping[str, object] | None = None,
) -> int:
    """Insert a pathless game (empty executable) inside the caller's transaction.

    ``f95_tags`` (the thread's tags, possibly empty) is the game's F95 tag
    baseline, so ``extra_tags`` count as user-added tags on later refreshes.
    The game joins the collection chosen for new games; ``link`` is its store link.
    Raises ``sqlite3.IntegrityError`` when the thread is already in the library."""
    normalized_url = normalize_thread_url(f95_url)
    if normalized_url and find_matching_game_row(cursor, normalized_url) is not None:
        raise sqlite3.IntegrityError(msg("internal.database.duplicate_f95_url"))
    normalized_lc = lewdcorner.validated_thread_url(lc_url)
    baseline = _tag_list(f95_tags)
    tags = _merge_tag_lists(baseline, extra_tags)
    resolved_sandbox, resolved_network = resolve_new_game_isolation_defaults(
        cursor=cursor
    )
    stored_ownership = parse_ownership(ownership) or OWNERSHIP_WISHLIST
    _ = cursor.execute(
        "INSERT INTO games (title, exe_path, ownership, f95_url, lc_url, lc_mode, version, cover_image_path, tags, f95_tags, rating, developer, engine, launch_mode, date_added, play_status, sandbox_enabled, block_network, thread_completed, collections, screenshots) VALUES (?, '', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]')",
        (
            title,
            stored_ownership,
            normalized_url,
            normalized_lc,
            lewdcorner.mode_for_write(normalized_lc),
            version,
            cover_image,
            ", ".join(tags),
            ", ".join(baseline),
            rating,
            developer,
            engine,
            DEFAULT_LAUNCH_MODE,
            local_now_iso(),
            DEFAULT_PLAY_STATUS,
            _coerce_bool_int(resolved_sandbox),
            _coerce_bool_int(resolved_network),
            1 if thread_completed else 0,
            json.dumps(_new_row_collections(cursor, None)),
        ),
    )
    game_id = cursor.lastrowid
    if game_id is None:
        raise sqlite3.DatabaseError(msg("internal.database.game_insert_returned_no_id"))
    _ = _reconcile_source_state([game_id], cursor.connection)
    if link is not None:
        add_game_link(game_id, link, connection=cursor.connection)
    _ = play_history.give_back(cursor, [game_id])
    return game_id


def add_game_tags(cursor: sqlite3.Cursor, game_id: int, tags: Sequence[str]) -> bool:
    """Add ``tags`` to a game inside the caller's transaction; True when it changed.

    A game with no F95 tag baseline yet (``f95_tags`` NULL) whose tags the
    user never edited first gets its current tags as the baseline, except the
    tags of its LC, DLsite and VNDB lists (``source_tags``). Else the first
    "Refresh F95 info" would take the new tags as F95 tags and drop them."""
    from core.source_tags import parse_source_tags, tag_key

    _ = cursor.execute(
        "SELECT tags, f95_tags, tags_user_edited, source_tags FROM games WHERE id = ?",
        (game_id,),
    )
    row = cast(tuple[object, object, object, object] | None, cursor.fetchone())
    if row is None:
        return False
    stored_tags, baseline, user_edited, source_lists = row
    current = _tag_list(stored_tags)
    current_keys = {tag_key(tag) for tag in current}
    missing = [
        tag for tag in _tag_list(",".join(tags)) if tag_key(tag) not in current_keys
    ]
    if not missing:
        return False
    fields: dict[str, object] = {"tags": ", ".join([*current, *missing])}
    if baseline is None and not user_edited:
        other_keys = {
            tag_key(tag)
            for items in parse_source_tags(source_lists).values()
            for tag in items
        }
        fields["f95_tags"] = ", ".join(
            tag for tag in current if tag_key(tag) not in other_keys
        )
    set_clause = ", ".join(f"{key} = ?" for key in fields)
    _ = cursor.execute(
        f"UPDATE games SET {set_clause} WHERE id = ?", (*fields.values(), game_id)
    )
    return True


def seed_tag_colors_once(
    cursor: sqlite3.Cursor, marker_key: str, defaults: Mapping[str, str]
) -> bool:
    """Give each tag in ``defaults`` its color when it has none, once.

    ``marker_key`` records that this ran, so a color the user later cleared
    stays cleared. Returns True when it ran now."""
    _ = cursor.execute("SELECT value FROM settings WHERE key = ?", (marker_key,))
    marker = cast(tuple[object, ...] | None, cursor.fetchone())
    if marker is not None and str(marker[0]).strip().lower() in ("1", "true"):
        return False
    _ = cursor.execute("SELECT value FROM settings WHERE key = 'tag_colors'")
    raw = cast(tuple[object, ...] | None, cursor.fetchone())
    stored: object = {}
    try:
        if raw and raw[0]:
            stored = cast(object, json.loads(str(raw[0])))
    except (ValueError, TypeError):
        stored = {}
    colors: dict[str, object] = (
        {str(key): value for key, value in cast(dict[object, object], stored).items()}
        if isinstance(stored, dict)
        else {}
    )
    present = {key.strip().lower() for key in colors}
    for tag, swatch in defaults.items():
        key = tag.strip().lower()
        if key and key not in present and swatch in TAG_COLOR_SWATCHES:
            colors[key] = swatch
    _ = cursor.executemany(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        [("tag_colors", json.dumps(colors)), (marker_key, "true")],
    )
    return True


def get_game_links(
    game_id: int, *, connection: sqlite3.Connection | None = None
) -> list[StoreLink]:
    """Return portable link metadata in stable insertion order."""
    with (
        nullcontext(connection)
        if connection is not None
        else closing(get_connection()) as conn
    ):
        rows = cast(
            list[tuple[str, str, str]],
            conn.execute(
                "SELECT source, external_id, url FROM game_links WHERE game_id = ? ORDER BY id",
                (game_id,),
            ).fetchall(),
        )
    return [
        {"source": source, "id": identity, "url": url} for source, identity, url in rows
    ]


def add_game_link(
    game_id: int,
    link: Mapping[str, object],
    *,
    origin: str = "user",
    connection: sqlite3.Connection,
) -> None:
    """Add one store link of `origin` to a game, keeping its other links."""
    rows = cast(
        list[tuple[str, str, str]],
        connection.execute(
            "SELECT source, external_id, url FROM game_links WHERE game_id = ? AND origin = ?",
            (game_id, origin),
        ).fetchall(),
    )
    current: list[Mapping[str, object]] = [
        {"source": source, "id": identity, "url": url} for source, identity, url in rows
    ]
    replace_game_links(game_id, origin, [*current, link], connection=connection)


def add_game_links(
    game_id: int,
    links: Sequence[Mapping[str, object]],
    *,
    origin: str = "user",
) -> None:
    """Add store links of `origin` to a game, keeping its other links."""
    if not links:
        return
    with closing(get_connection()) as conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        rows = cast(
            list[tuple[str, str, str]],
            conn.execute(
                "SELECT source, external_id, url FROM game_links WHERE game_id = ? AND origin = ?",
                (game_id, origin),
            ).fetchall(),
        )
        current: list[Mapping[str, object]] = [
            {"source": source, "id": identity, "url": url}
            for source, identity, url in rows
        ]
        replace_game_links(game_id, origin, [*current, *links], connection=conn)
        conn.commit()


def remove_game_links(
    game_id: int,
    identities: Sequence[tuple[str, str]],
    *,
    origin: str = "user",
) -> int:
    """Remove store links of `origin` matching `(source, external_id)` pairs."""
    targets = {
        (source.strip(), identity.strip())
        for source, identity in identities
        if source.strip() and identity.strip()
    }
    if not targets:
        return 0
    with closing(get_connection()) as conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        rows = cast(
            list[tuple[str, str, str]],
            conn.execute(
                "SELECT source, external_id, url FROM game_links WHERE game_id = ? AND origin = ?",
                (game_id, origin),
            ).fetchall(),
        )
        kept = [
            {"source": source, "id": identity, "url": url}
            for source, identity, url in rows
            if (source, identity) not in targets
        ]
        removed = len(rows) - len(kept)
        if removed:
            replace_game_links(game_id, origin, kept, connection=conn)
        conn.commit()
    return removed


def replace_game_links(
    game_id: int,
    origin: str,
    links: Sequence[Mapping[str, object]],
    *,
    connection: sqlite3.Connection | None = None,
    replace_all: bool = False,
    give_back: bool = True,
) -> None:
    """Replace only this origin's links, leaving identical rows untouched.

    An identity already owned by another origin stays with that origin; the
    per-game uniqueness constraint prevents duplicate links from two sources.
    URL changes use delete/insert so both are covered by sync triggers.
    A new link can give the game its kept play history back; an import passes
    `give_back=False` and does that once at its end.
    """
    if origin not in LINK_ORIGINS:
        raise ValueError(msg("internal.database.invalid_store_link_origin"))
    incoming = {
        (link["source"], link["id"]): link["url"]
        for link in normalize_store_links(links)
    }
    if connection is None:
        with closing(get_connection()) as conn:
            # Read the current rows under the write lock. Without it, two saves
            # can both see no row for an identity and then race the unique
            # constraint, failing one of them with IntegrityError.
            _ = conn.execute("BEGIN IMMEDIATE")
            replace_game_links(
                game_id, origin, links, connection=conn, replace_all=replace_all
            )
            conn.commit()
        return
    conn = connection
    rows = cast(
        list[tuple[int, str, str, str, str]],
        conn.execute(
            "SELECT id, source, external_id, url, origin FROM game_links WHERE game_id = ?",
            (game_id,),
        ).fetchall(),
    )
    keep: set[tuple[str, str]] = set()
    for row_id, source, identity, url, stored_origin in rows:
        key = (source, identity)
        # A full replace keeps identical rows whatever their origin, so applying
        # unchanged links from a backup or sync file does not bump the sync time.
        if (not replace_all and stored_origin != origin) or (
            (replace_all or stored_origin == origin) and incoming.get(key) == url
        ):
            keep.add(key)
        else:
            _ = conn.execute("DELETE FROM game_links WHERE id = ?", (row_id,))
    for (source, identity), url in incoming.items():
        if (source, identity) not in keep:
            _ = conn.execute(
                "INSERT INTO game_links (game_id, source, external_id, url, origin, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (game_id, source, identity, url, origin, local_now_iso()),
            )
    if give_back and incoming.keys() - keep:
        _ = play_history.give_back(conn.cursor(), [game_id])


def find_games_by_links(
    links: Sequence[Mapping[str, object]], *, f95_url: str = "", lc_url: str = ""
) -> list[int]:
    """Return exact store-link matches that agree with the incoming threads."""
    identities = {
        (link["source"], link["id"])
        for link in normalize_store_links(links)
        if link["source"] in MATCHABLE_SOURCES
    }
    matches: set[int] = set()
    with closing(get_connection()) as conn:
        for source, identity in identities:
            rows = cast(
                list[tuple[int, str | None, str | None]],
                conn.execute(
                    """SELECT games.id, games.f95_url, games.lc_url
                       FROM game_links JOIN games ON games.id = game_links.game_id
                       WHERE game_links.source = ? AND game_links.external_id = ?""",
                    (source, identity),
                ).fetchall(),
            )
            matches.update(
                game_id
                for game_id, local_f95, local_lc in rows
                if link_match_allowed(
                    {"f95_url": local_f95, "lc_url": local_lc}, f95_url, lc_url
                )
            )
    return sorted(matches)


def get_game_launch_target(target_id: int) -> LaunchTarget | None:
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        _ = cursor.execute(
            "SELECT * FROM game_launch_targets WHERE id = ?",
            (target_id,),
        )
        row = cast(sqlite3.Row | None, cursor.fetchone())
    return _row_to_launch_target(row) if row is not None else None


def list_game_launch_targets(game_id: int) -> list[LaunchTarget]:
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        _ = cursor.execute(
            "SELECT * FROM game_launch_targets WHERE game_id = ? ORDER BY sort_order ASC, id ASC",
            (game_id,),
        )
        rows = cast(list[sqlite3.Row], cursor.fetchall())
    return [_row_to_launch_target(row) for row in rows]


def _list_launch_targets_for_games(
    conn: sqlite3.Connection,
    game_ids: Sequence[int],
) -> dict[int, list[LaunchTarget]]:
    normalized_ids = [int(game_id) for game_id in game_ids]
    targets_by_game: dict[int, list[LaunchTarget]] = {
        game_id: [] for game_id in normalized_ids
    }
    if not normalized_ids:
        return targets_by_game

    rows: list[sqlite3.Row] = []
    cursor = conn.cursor()
    unique_ids = list(dict.fromkeys(normalized_ids))
    # SQLite before 3.32 allows only 999 parameters per statement.
    for start in range(0, len(unique_ids), 500):
        chunk = unique_ids[start : start + 500]
        placeholders = ",".join("?" for _ in chunk)
        _ = cursor.execute(
            f"SELECT * FROM game_launch_targets WHERE game_id IN ({placeholders}) ORDER BY game_id ASC, sort_order ASC, id ASC",
            tuple(chunk),
        )
        rows.extend(cast(list[sqlite3.Row], cursor.fetchall()))

    for row in rows:
        target = _row_to_launch_target(row)
        targets_by_game.setdefault(target["game_id"], []).append(target)
    return targets_by_game


def list_launch_targets_for_games(
    game_ids: Sequence[int],
) -> dict[int, list[LaunchTarget]]:
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        return _list_launch_targets_for_games(conn, game_ids)


def _insert_game_launch_target(
    conn: sqlite3.Connection,
    game_id: int,
    label: object,
    exe_path: object,
    sort_order: object | None = None,
    *,
    version: object = "",
    install_root: object = "",
    version_kind: object = "",
    trial_root: object = "",
    trial_seconds: object = 0,
    launch_mode: object = "",
) -> LaunchTarget:
    target_label = _normalize_launch_target_label(label)
    target_path = _normalize_launch_target_path(exe_path)
    target_version = _normalize_launch_target_optional_text(version, "version")
    target_install_root = _normalize_launch_target_optional_text(
        install_root, msg("internal.database.install_folder")
    )
    target_version_kind = validate_launch_target_version_kind(version_kind)
    target_trial_root = _normalize_launch_target_optional_text(
        trial_root, msg("internal.database.trial_folder")
    )
    target_trial_seconds = _coerce_trial_seconds(trial_seconds)
    target_launch_mode = validate_target_launch_mode(launch_mode)
    now_iso = local_now_iso()

    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    if sort_order is None:
        _ = cursor.execute(
            "SELECT COALESCE(MAX(sort_order) + 1, 0) FROM game_launch_targets WHERE game_id = ?",
            (game_id,),
        )
        row = cast(tuple[object, ...] | None, cursor.fetchone())
        target_order = int(str(row[0] if row is not None else 0))
    else:
        target_order = _coerce_sort_order(sort_order)

    _ = cursor.execute(
        "INSERT INTO game_launch_targets (game_id, label, exe_path, sort_order, version, install_root, version_kind, trial_root, trial_seconds, launch_mode, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            game_id,
            target_label,
            target_path,
            target_order,
            target_version,
            target_install_root,
            target_version_kind,
            target_trial_root,
            target_trial_seconds,
            target_launch_mode,
            now_iso,
            now_iso,
        ),
    )
    target_id = cursor.lastrowid
    _ = cursor.execute(
        "SELECT * FROM game_launch_targets WHERE id = ?",
        (target_id,),
    )
    return _row_to_launch_target(cast(sqlite3.Row, cursor.fetchone()))


def add_game_launch_target(
    game_id: int,
    label: object,
    exe_path: object,
    sort_order: object | None = None,
    *,
    version: object = "",
    install_root: object = "",
    version_kind: object = "",
    trial_root: object = "",
    trial_seconds: object = 0,
    launch_mode: object = "",
) -> LaunchTarget:
    with closing(get_connection()) as conn:
        target = _insert_game_launch_target(
            conn,
            game_id,
            label,
            exe_path,
            sort_order,
            version=version,
            install_root=install_root,
            version_kind=version_kind,
            trial_root=trial_root,
            trial_seconds=trial_seconds,
            launch_mode=launch_mode,
        )
        conn.commit()
    return target


def _checked_launch_target_fields(fields: Mapping[str, object]) -> dict[str, object]:
    safe_fields: dict[str, object] = {}
    if "label" in fields:
        safe_fields["label"] = _normalize_launch_target_label(fields["label"])
    if "exe_path" in fields:
        safe_fields["exe_path"] = _normalize_launch_target_path(fields["exe_path"])
    if "sort_order" in fields:
        safe_fields["sort_order"] = _coerce_sort_order(fields["sort_order"])
    if "version" in fields:
        safe_fields["version"] = _normalize_launch_target_optional_text(
            fields["version"], "version"
        )
    if "install_root" in fields:
        safe_fields["install_root"] = _normalize_launch_target_optional_text(
            fields["install_root"], msg("internal.database.install_folder")
        )
    if "version_kind" in fields:
        safe_fields["version_kind"] = validate_launch_target_version_kind(
            fields["version_kind"]
        )
    if "launch_mode" in fields:
        safe_fields["launch_mode"] = validate_target_launch_mode(fields["launch_mode"])
    if safe_fields:
        safe_fields["updated_at"] = local_now_iso()
    return safe_fields


def update_game_launch_target(
    target_id: int, fields: Mapping[str, object]
) -> LaunchTarget | None:
    safe_fields = _checked_launch_target_fields(fields)
    if not safe_fields:
        return get_game_launch_target(target_id)
    with closing(get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        return _update_launch_target_row(conn, target_id, safe_fields)


def _launch_target_in(conn: sqlite3.Connection, target_id: int) -> LaunchTarget | None:
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    row = cast(
        sqlite3.Row | None,
        cursor.execute(
            "SELECT * FROM game_launch_targets WHERE id = ?", (target_id,)
        ).fetchone(),
    )
    return _row_to_launch_target(row) if row is not None else None


def _update_launch_target_row(
    conn: sqlite3.Connection, target_id: int, safe_fields: Mapping[str, object]
) -> LaunchTarget | None:
    """Write checked fields; `games.version` follows a changed or removed version."""
    before = _launch_target_in(conn, target_id)
    if before is None:
        return None
    set_clause = ", ".join(f"{key} = ?" for key in safe_fields)
    _ = conn.execute(
        f"UPDATE game_launch_targets SET {set_clause} WHERE id = ?",
        (*safe_fields.values(), target_id),
    )
    after = _launch_target_in(conn, target_id)
    if after is not None and before["version_kind"]:
        if not after["version_kind"]:
            _settle_installed_version(conn, before["game_id"], before["version"])
        elif after["version"] != before["version"]:
            _settle_installed_version(
                conn, before["game_id"], before["version"], after["version"]
            )
    return after


def delete_game_launch_target(target_id: int) -> bool:
    with closing(get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        before = _launch_target_in(conn, target_id)
        if before is None:
            return False
        _ = conn.execute("DELETE FROM game_launch_targets WHERE id = ?", (target_id,))
        if before["version_kind"]:
            _settle_installed_version(conn, before["game_id"], before["version"])
    return True


def rename_installed_release(game_id: int, old: object, new: object) -> None:
    """The user corrected `games.version`: the part that holds it follows.

    Only while the default is another part; otherwise the default holds it.
    """
    old_text, new_text = str(old or "").strip(), str(new or "").strip()
    if not old_text or same_version(old_text, new_text):
        return
    with closing(get_connection()) as conn, conn:
        conn.row_factory = sqlite3.Row
        _ = conn.execute("BEGIN IMMEDIATE")
        _rename_release_part(conn, game_id, old_text, new_text)


def _rename_release_part(
    conn: sqlite3.Connection, game_id: int, old: str, new: str
) -> None:
    game = get_game(game_id, connection=conn)
    if game is None or default_part_version(game) is None:
        return
    rows = _list_launch_targets_for_games(conn, [game_id]).get(game_id, [])
    for target in rows:
        if is_part_target(target) and same_version(target["version"], old):
            _ = _update_launch_target_row(
                conn,
                target["id"],
                _checked_launch_target_fields({"version": new}),
            )


def add_game_part(
    game_id: int,
    *,
    label: object,
    exe_path: object,
    version: object = "",
    install_root: object = "",
    make_default: bool = False,
    is_release: bool = False,
    default_label: object = None,
    default_root: object = "",
    last_installed_at: str = "",
) -> LaunchTarget | None:
    """Add a part to an installed game in one transaction.

    `is_release` says that the part has the thread's installed release, so
    `games.version` becomes its version. `make_default` makes the new files the
    default and turns the old default (in `default_root`) into a part;
    `default_label` names the old default. Returns the new target row: the new
    part, or the old default. None when the game does not exist.
    """
    part_label = _normalize_launch_target_label(label)
    part_exe = _normalize_launch_target_path(exe_path)
    part_version = _normalize_launch_target_optional_text(version, "version")
    with closing(get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        game = get_game(game_id, connection=conn)
        if game is None:
            return None
        old_exe = _normalize_launch_target_path(game.get("exe_path"))
        old_version = default_target_version(game)
        old_label = _normalize_launch_target_label(
            game.get("default_target_label") if default_label is None else default_label
        )
        changes: dict[str, object] = {}
        if last_installed_at:
            changes["last_installed_at"] = last_installed_at
        if is_release:
            changes["version"] = part_version
            if normalize_version(part_version) != normalize_version(
                game.get("version")
            ):
                changes["skipped_version"] = ""
        if make_default:
            changes["exe_path"] = part_exe
            changes["default_target_label"] = part_label
            changes["default_part"] = (
                "" if is_release else encode_default_part(part_exe, part_version)
            )
            # The old default keeps its own mode; the new files follow the game.
            changes["default_launch_mode"] = ""
            target = _insert_game_launch_target(
                conn,
                game_id,
                old_label,
                old_exe,
                version=old_version,
                install_root=default_root,
                version_kind=LAUNCH_TARGET_PART_KIND,
                launch_mode=normalize_target_launch_mode(
                    game.get("default_launch_mode")
                ),
            )
        else:
            changes["default_target_label"] = old_label
            if is_release:
                changes["default_part"] = encode_default_part(old_exe, old_version)
            target = _insert_game_launch_target(
                conn,
                game_id,
                part_label,
                part_exe,
                version=part_version,
                install_root=install_root,
                version_kind=LAUNCH_TARGET_PART_KIND,
            )
        _ = conn.execute(
            f"UPDATE games SET {', '.join(f'{key} = ?' for key in changes)} WHERE id = ?",
            (*changes.values(), game_id),
        )
    return target


def swap_default_with_launch_target(
    game_id: int,
    target_id: int,
    *,
    new_default_exe: object,
    new_default_version: object,
    new_default_label: object,
    new_target_label: object,
    new_target_exe: object,
    new_target_version: object,
    new_target_install_root: object,
    new_target_version_kind: object,
    relocated_targets: Sequence[tuple[int, str]] = (),
    keep_installed_version: bool = False,
) -> tuple[dict[str, object] | None, LaunchTarget | None]:
    """Atomically swap a game's default executable/version/label with a version target.

    Leaves latest_version, skipped_version, and finished_version untouched. With
    `keep_installed_version` (a game with parts) `games.version` stays too, and
    `default_part` holds the new default's version when it is another one. The
    two own launch modes swap too; `games.launch_mode` stays.
    """
    default_exe = _normalize_launch_target_path(new_default_exe)
    default_version = _normalize_launch_target_optional_text(
        new_default_version, "version"
    )
    default_label = _normalize_launch_target_optional_text(
        new_default_label, msg("internal.database.default_label")
    )
    target_label = _normalize_launch_target_label(new_target_label)
    target_exe = _normalize_launch_target_path(new_target_exe)
    target_version = _normalize_launch_target_optional_text(
        new_target_version, "version"
    )
    target_install_root = _normalize_launch_target_optional_text(
        new_target_install_root, msg("internal.database.install_folder")
    )
    target_version_kind = validate_launch_target_version_kind(new_target_version_kind)
    relocated = [
        (int(tid), _normalize_launch_target_path(path))
        for tid, path in relocated_targets
    ]
    now_iso = local_now_iso()

    with closing(get_connection()) as conn:
        cursor = conn.cursor()
        _ = cursor.execute("BEGIN IMMEDIATE")
        row = cast(
            tuple[object, object] | None,
            cursor.execute(
                "SELECT version, default_launch_mode FROM games WHERE id = ?",
                (game_id,),
            ).fetchone(),
        )
        target_row = _launch_target_in(conn, target_id)
        default_mode = target_row["launch_mode"] if target_row is not None else ""
        target_mode = normalize_target_launch_mode(row[1] if row is not None else "")
        installed_version = default_version
        default_part = ""
        if keep_installed_version and row is not None:
            installed_version = str(row[0] or "")
            if normalize_version(installed_version) != normalize_version(
                default_version
            ):
                default_part = encode_default_part(default_exe, default_version)
        _ = cursor.execute(
            "UPDATE games SET exe_path = ?, version = ?, default_target_label = ?, default_part = ?, default_launch_mode = ? WHERE id = ?",
            (
                default_exe,
                installed_version,
                default_label,
                default_part,
                default_mode,
                game_id,
            ),
        )
        if cursor.rowcount == 0:
            conn.rollback()
            return None, None
        _ = cursor.execute(
            "UPDATE game_launch_targets SET label = ?, exe_path = ?, version = ?, install_root = ?, version_kind = ?, launch_mode = ?, updated_at = ? WHERE id = ? AND game_id = ?",
            (
                target_label,
                target_exe,
                target_version,
                target_install_root,
                target_version_kind,
                target_mode,
                now_iso,
                target_id,
                game_id,
            ),
        )
        if cursor.rowcount == 0:
            conn.rollback()
            return None, None
        for rel_id, rel_path in relocated:
            _ = cursor.execute(
                "UPDATE game_launch_targets SET exe_path = ?, updated_at = ? WHERE id = ? AND game_id = ?",
                (rel_path, now_iso, rel_id, game_id),
            )
        conn.commit()
        _ = record_version_event(
            game_id,
            default_version or (default_label if keep_installed_version else ""),
            "made_default",
            at=now_iso,
            conn=conn,
        )

    return get_game(game_id), get_game_launch_target(target_id)


def reorder_game_launch_targets(
    game_id: int, target_ids: Sequence[int]
) -> list[LaunchTarget]:
    normalized_ids = [int(target_id) for target_id in target_ids]
    if len(set(normalized_ids)) != len(normalized_ids):
        raise ValueError(
            msg("internal.database.launch_target_order_contains_duplicate_targets")
        )

    existing = list_game_launch_targets(game_id)
    existing_ids = {target["id"] for target in existing}
    if set(normalized_ids) != existing_ids:
        raise ValueError(msg("internal.database.launch_target_order_must_include_all"))

    now_iso = local_now_iso()
    with closing(get_connection()) as conn:
        cursor = conn.cursor()
        for sort_order, target_id in enumerate(normalized_ids):
            _ = cursor.execute(
                "UPDATE game_launch_targets SET sort_order = ?, updated_at = ? WHERE id = ? AND game_id = ?",
                (sort_order, now_iso, target_id, game_id),
            )
        conn.commit()
    return list_game_launch_targets(game_id)


def get_game_count() -> int:
    with closing(get_connection()) as conn:
        row = cast(tuple[int], conn.execute("SELECT COUNT(*) FROM games").fetchone())
        return row[0]


def get_all_game_ids() -> set[int]:
    with closing(get_connection()) as conn:
        rows = cast(list[tuple[int]], conn.execute("SELECT id FROM games").fetchall())
        return {int(row[0]) for row in rows}


def get_claimed_game_link_keys(
    keys: Collection[tuple[str, str]],
) -> set[tuple[str, str]]:
    """The `(site, id)` store links any library game holds, casefolded IDs."""
    by_site: dict[str, set[str]] = {}
    for site, external_id in keys:
        by_site.setdefault(site, set()).add(external_id.casefold())
    claimed: set[tuple[str, str]] = set()
    if not by_site:
        return claimed
    try:
        with closing(get_connection()) as conn:
            for site, wanted in by_site.items():
                ids = sorted(wanted)
                for offset in range(0, len(ids), 500):
                    chunk = ids[offset : offset + 500]
                    marks = ",".join("?" for _ in chunk)
                    for (external_id,) in cast(
                        list[tuple[str]],
                        conn.execute(
                            "SELECT external_id FROM game_links WHERE source = ? "
                            + f"AND lower(external_id) IN ({marks})",
                            [site, *chunk],
                        ).fetchall(),
                    ):
                        claimed.add((site, str(external_id).casefold()))
    except sqlite3.Error:
        return claimed
    return claimed


def get_library_thread_keys() -> set[tuple[str, str]]:
    """Return every `(site, thread_id)` held by any game in the library."""
    from core.sources.identity import thread_identity

    keys: set[tuple[str, str]] = set()
    with closing(get_connection()) as conn:
        rows = cast(
            list[tuple[object, object]],
            conn.execute(
                "SELECT f95_url, lc_url FROM games "
                + "WHERE COALESCE(f95_url, '') != '' OR COALESCE(lc_url, '') != ''"
            ).fetchall(),
        )
    for f95_url, lc_url in rows:
        if f95_ref := thread_identity("f95", f95_url):
            keys.add(("f95", f95_ref.external_id))
        if lc_ref := thread_identity("lc", lc_url):
            keys.add(("lc", lc_ref.external_id))
    return keys


def get_all_games() -> list[dict[str, object]]:
    return _read_game_records(None)


def get_all_game_sync_uids() -> set[str]:
    """Return every non-empty `sync_uid` currently present in the `games` table."""
    with closing(get_connection()) as conn:
        rows = cast(
            list[tuple[object]],
            conn.execute(
                "SELECT sync_uid FROM games WHERE sync_uid IS NOT NULL AND sync_uid != ''"
            ).fetchall(),
        )
    return {str(row[0]) for row in rows if row[0]}


# get_games_by_ids() reads at most this many games in one call.
GAMES_BY_IDS_MAX = 500


def get_games_by_ids(game_ids: Sequence[int]) -> list[dict[str, object]]:
    """The records of these games, built as get_all_games() builds them.

    Unknown ids are left out. At most GAMES_BY_IDS_MAX ids.
    """
    unique = list(dict.fromkeys(int(game_id) for game_id in game_ids))
    if len(unique) > GAMES_BY_IDS_MAX:
        raise ValueError(
            msg(
                "library.message.at_most_games_at_once",
                number=GAMES_BY_IDS_MAX,
            )
        )
    if not unique:
        return []
    return _read_game_records(unique)


def _read_game_records(game_ids: Sequence[int] | None) -> list[dict[str, object]]:
    """Read and decode game rows: all games (None) or the given ids."""
    with closing(get_connection()) as conn:
        # Launch targets read sqlite3.Row; the games rows are plain tuples
        # decoded with the column names (no Row object or cast per field).
        conn.row_factory = sqlite3.Row
        # Read games, links, launch targets, and the collection registry in one
        # read transaction so a concurrent collection rename cannot mismatch
        # memberships against a newer registry snapshot.
        _ = conn.execute("BEGIN")
        try:
            games_cursor = conn.cursor()
            games_cursor.row_factory = None
            if game_ids is None:
                _ = games_cursor.execute("SELECT * FROM games ORDER BY title ASC")
                link_query = "SELECT game_id, source, external_id, url FROM game_links ORDER BY id"
                link_params: tuple[int, ...] = ()
            else:
                placeholders = ",".join("?" for _ in game_ids)
                _ = games_cursor.execute(
                    f"SELECT * FROM games WHERE id IN ({placeholders}) ORDER BY title ASC",
                    tuple(game_ids),
                )
                link_query = f"SELECT game_id, source, external_id, url FROM game_links WHERE game_id IN ({placeholders}) ORDER BY id"
                link_params = tuple(game_ids)
            names = [
                str(cast(tuple[object, ...], column)[0])
                for column in cast(list[object], games_cursor.description)
            ]
            game_rows = cast(list[tuple[object, ...]], games_cursor.fetchall())
            link_cursor = conn.cursor()
            link_cursor.row_factory = None
            link_rows = cast(
                list[tuple[int, str, str, str]],
                link_cursor.execute(link_query, link_params).fetchall(),
            )
            id_index = names.index("id")
            targets_by_game = _list_launch_targets_for_games(
                conn, [int(cast(int, row[id_index])) for row in game_rows]
            )
            # Membership is matched by name, case-insensitively; names that no longer
            # belong to any collection are hidden rather than shown as ghost tabs.
            canonical_collections = {
                name.casefold(): name for name in _read_collections(conn.cursor())
            }
        finally:
            conn.rollback()
    links_by_game: dict[int, list[StoreLink]] = {}
    for game_id, source, identity, url in link_rows:
        links_by_game.setdefault(game_id, []).append(
            {"source": source, "id": identity, "url": url}
        )
    # Most games store the literal SQL default '[]' in every list column.
    # Allocate a fresh list per field without decoding that JSON thousands
    # of times. All other input, including older formats, uses its decoder.
    list_decoders: dict[str, Callable[[object], object]] = {
        "note_links": normalize_note_links,
        "screenshots": _decode_game_screenshots,
        "user_screenshots": decode_user_screenshots,
        "personal_bookmarks": decode_personal_bookmarks,
        LOCKED_FIELDS_COLUMN: normalize_locked_fields,
        "ignored_sources": normalize_ignored_sources,
        MATCH_REJECTIONS_COLUMN: normalize_match_rejections,
    }
    result: list[dict[str, object]] = []
    for row in game_rows:
        game_dict: dict[str, object] = dict(zip(names, row, strict=True))
        game_dict["ownership"] = resolve_ownership(
            game_dict.get("ownership"), game_dict.get("exe_path")
        )
        game_dict["launch_mode"] = normalize_launch_mode(game_dict.get("launch_mode"))
        game_dict["default_launch_mode"] = normalize_target_launch_mode(
            game_dict.get("default_launch_mode")
        )
        collections = game_dict.get("collections")
        game_dict["collections"] = (
            []
            if collections == "[]"
            else [
                canonical_collections[name.casefold()]
                for name in _decode_game_collections(collections)
                if name.casefold() in canonical_collections
            ]
        )
        for key, decode in list_decoders.items():
            raw = game_dict.get(key)
            game_dict[key] = [] if raw == "[]" else decode(raw)
        game_dict[METADATA_LOCKED_COLUMN] = int(
            coerce_metadata_locked(game_dict.get(METADATA_LOCKED_COLUMN))
        )
        for text_field in (
            "publisher",
            "release_date",
            "translation_status",
            "development_status",
        ):
            game_dict[text_field] = str(game_dict.get(text_field) or "")
        for field in LIST_FIELDS:
            raw = game_dict.get(field)
            game_dict[field] = [] if raw == "[]" else normalize_detail(field, raw)
        game_dict["primary_source"] = normalize_primary_source(
            game_dict.get("primary_source")
        )
        # None: never chosen (an export then carries no choice to clear).
        game_dict[SOURCE_LISTINGS_COLUMN] = (
            normalize_source_listings(game_dict.get(SOURCE_LISTINGS_COLUMN))
            if source_listings_chosen(game_dict.get(SOURCE_LISTINGS_COLUMN))
            else None
        )
        game_dict[FIELD_CHOICES_COLUMN] = (
            normalize_field_choices(game_dict.get(FIELD_CHOICES_COLUMN))
            if field_choices_written(game_dict.get(FIELD_CHOICES_COLUMN))
            else None
        )
        game_dict[PERSONAL_FIELDS_COLUMN] = (
            normalize_personal_fields(game_dict.get(PERSONAL_FIELDS_COLUMN))
            if personal_fields_written(game_dict.get(PERSONAL_FIELDS_COLUMN))
            else None
        )
        # None: never written (an export then carries nothing to replace).
        game_dict["tag_policy"] = (
            tag_policy_payload(normalize_tag_policy(game_dict.get("tag_policy")))
            if tag_policy_written(game_dict.get("tag_policy"))
            else None
        )
        game_dict["gallery_choice"] = (
            gallery_choice_payload(
                normalize_gallery_choice(game_dict.get("gallery_choice"))
            )
            if gallery_choice_written(game_dict.get("gallery_choice"))
            else None
        )
        game_dict[TRACKING_POLICY_COLUMN] = (
            tracking_policy_payload(
                normalize_tracking_policy(game_dict.get(TRACKING_POLICY_COLUMN))
            )
            if tracking_policy_written(game_dict.get(TRACKING_POLICY_COLUMN))
            else None
        )
        game_dict[DOWNLOAD_POLICY_COLUMN] = (
            download_policy_payload(
                normalize_download_policy(game_dict.get(DOWNLOAD_POLICY_COLUMN))
            )
            if download_policy_written(game_dict.get(DOWNLOAD_POLICY_COLUMN))
            else None
        )
        game_dict["tag_edits"] = (
            tag_edits_payload(normalize_tag_edits(game_dict.get("tag_edits")))
            if tag_edits_written(game_dict.get("tag_edits"))
            else None
        )
        game_dict[MATCH_EXCLUDED_COLUMN] = bool(
            _coerce_bool_int(game_dict.get(MATCH_EXCLUDED_COLUMN))
        )
        game_dict[UPDATE_CHECKS_OFF_COLUMN] = bool(
            _coerce_bool_int(game_dict.get(UPDATE_CHECKS_OFF_COLUMN))
        )
        game_id = int(cast(int, row[id_index]))
        game_targets = targets_by_game.get(game_id, [])
        game_dict["launch_targets"] = game_targets
        game_dict["default_target_version"] = default_target_version(game_dict)
        game_dict["update_trial"] = build_update_trial(
            game_dict["default_target_version"],
            game_dict.get("exe_path"),
            game_targets,
        )
        game_dict["links"] = links_by_game.get(game_id, [])
        for column in _COVER_SYNC_COLUMNS:
            _ = game_dict.pop(column, None)
        result.append(game_dict)
    return result


def get_game(
    game_id: int, *, connection: sqlite3.Connection | None = None
) -> dict[str, object] | None:
    """The raw games row for one id, or None (`get_own_cover()` has the cover sync)."""
    with (
        nullcontext(connection)
        if connection is not None
        else closing(get_connection()) as conn
    ):
        cursor = conn.execute("SELECT * FROM games WHERE id = ?", (game_id,))
        row = cast(tuple[object, ...] | None, cursor.fetchone())
        if row is None:
            return None
        game = dict(zip((column[0] for column in cursor.description), row, strict=True))
        for column in _COVER_SYNC_COLUMNS:
            _ = game.pop(column, None)
        return game


@contextmanager
def game_with_settings(game_id: int) -> Generator[dict[str, object] | None]:
    """Read one raw game, its links and settings from one library snapshot."""
    with closing(get_connection()) as conn:
        _ = conn.execute("BEGIN")
        with settings_snapshot(connection=conn):
            game = get_game(game_id, connection=conn)
            if game is not None:
                game["links"] = get_game_links(game_id, connection=conn)
            conn.rollback()
            yield game


def get_game_ownership(game_id: int) -> Ownership | None:
    """Effective ownership of one game, or None when the game does not exist."""
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        row = cast(
            sqlite3.Row | None,
            conn.execute(
                "SELECT ownership, exe_path FROM games WHERE id = ?", (game_id,)
            ).fetchone(),
        )
    if row is None:
        return None
    return resolve_ownership(
        cast(object, row["ownership"]), cast(object, row["exe_path"])
    )


def set_game_ownership(game_id: int, ownership: object) -> Ownership | None:
    """Persist an explicit ownership value on a game without touching its files."""
    parsed = parse_ownership(ownership)
    if not parsed:
        return None
    with closing(get_connection()) as conn, conn:
        cursor = conn.execute(
            "UPDATE games SET ownership = ? WHERE id = ?",
            (parsed, game_id),
        )
        if cursor.rowcount == 0:
            return None
    return parsed


def _parse_review_candidate_ids(raw: object) -> list[int]:
    if not isinstance(raw, str) or not raw.strip():
        return []
    try:
        parsed = cast(object, json.loads(raw))
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    ids: list[int] = []
    seen: set[int] = set()
    for item in cast(list[object], parsed):
        if (
            isinstance(item, int)
            and not isinstance(item, bool)
            and item > 0
            and item not in seen
        ):
            seen.add(item)
            ids.append(item)
    return ids


def get_ownership_review_candidates() -> dict[str, object]:
    """Return remaining eligible pre-upgrade pathless games for the one-time review.

    Rechecks each frozen candidate row against the database so entries that the
    user already installed, deleted, or explicitly classified drop out cleanly.
    """
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        settings_rows = cast(
            list[tuple[str, str]],
            conn.execute(
                "SELECT key, value FROM settings WHERE key IN (?, ?)",
                (
                    OWNERSHIP_REVIEW_DISMISSED_SETTING,
                    OWNERSHIP_REVIEW_CANDIDATES_SETTING,
                ),
            ).fetchall(),
        )
        settings = dict(settings_rows)
        if settings.get(OWNERSHIP_REVIEW_DISMISSED_SETTING) == "1":
            return {"dismissed": True, "candidates": []}
        candidate_ids = _parse_review_candidate_ids(
            settings.get(OWNERSHIP_REVIEW_CANDIDATES_SETTING)
        )
        if not candidate_ids:
            return {"dismissed": True, "candidates": []}
        conn.create_function("wlib_installed", 1, is_installed_path)
        placeholders = ", ".join("?" for _ in candidate_ids)
        rows = cast(
            list[sqlite3.Row],
            conn.execute(
                f"""
                SELECT g.id, g.title, g.developer, g.play_status, g.version,
                       g.playtime_seconds, g.last_installed_at,
                       (SELECT COUNT(*) FROM play_sessions ps WHERE ps.game_id = g.id) AS session_count
                FROM games g
                WHERE g.id IN ({placeholders})
                  AND NOT wlib_installed(g.exe_path)
                  AND COALESCE(g.ownership, '') = ''
                ORDER BY g.title COLLATE NOCASE ASC, g.id ASC
                """,
                tuple(candidate_ids),
            ).fetchall(),
        )
        if not rows:
            with conn:
                _ = conn.execute(
                    "INSERT OR REPLACE INTO settings (key, value) VALUES (?, '1')",
                    (OWNERSHIP_REVIEW_DISMISSED_SETTING,),
                )
            return {"dismissed": True, "candidates": []}
        candidates: list[dict[str, object]] = [
            {
                "id": int(cast(int, row["id"])),
                "title": str(row["title"] or ""),
                "developer": str(row["developer"] or ""),
                "play_status": normalize_play_status(cast(object, row["play_status"])),
                "version": str(row["version"] or ""),
                "playtime_seconds": int(cast(int | None, row["playtime_seconds"]) or 0),
                "session_count": int(cast(int | None, row["session_count"]) or 0),
                "last_installed_at": str(row["last_installed_at"] or ""),
            }
            for row in rows
        ]
        return {"dismissed": False, "candidates": candidates}


def apply_ownership_review(accepted_ids: Sequence[int]) -> dict[str, object]:
    """Mark only checked, still-eligible legacy review candidates as Owned and close review."""
    wanted = {int(gid) for gid in accepted_ids if not isinstance(gid, bool) and gid > 0}
    updated_ids: list[int] = []
    with closing(get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        settings_rows = cast(
            list[tuple[str, str]],
            conn.execute(
                "SELECT key, value FROM settings WHERE key IN (?, ?)",
                (
                    OWNERSHIP_REVIEW_DISMISSED_SETTING,
                    OWNERSHIP_REVIEW_CANDIDATES_SETTING,
                ),
            ).fetchall(),
        )
        settings = dict(settings_rows)
        if settings.get(OWNERSHIP_REVIEW_DISMISSED_SETTING) == "1":
            return {"updated": 0, "updated_ids": []}
        cohort = set(
            _parse_review_candidate_ids(
                settings.get(OWNERSHIP_REVIEW_CANDIDATES_SETTING)
            )
        )
        conn.create_function("wlib_installed", 1, is_installed_path)
        eligible_wanted = sorted(wanted & cohort)
        for game_id in eligible_wanted:
            cursor = conn.execute(
                """
                UPDATE games SET ownership = ?
                WHERE id = ?
                  AND NOT wlib_installed(exe_path)
                  AND COALESCE(ownership, '') = ''
                """,
                (OWNERSHIP_OWNED, game_id),
            )
            if cursor.rowcount > 0:
                updated_ids.append(game_id)
        _ = conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, '1')",
            (OWNERSHIP_REVIEW_DISMISSED_SETTING,),
        )
    return {"updated": len(updated_ids), "updated_ids": updated_ids}


def dismiss_ownership_review() -> None:
    """Close the one-time legacy ownership review on this device without changing any game."""
    with closing(get_connection()) as conn, conn:
        _ = conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, '1')",
            (OWNERSHIP_REVIEW_DISMISSED_SETTING,),
        )


def _latest_for_game(
    game: Mapping[str, object],
) -> tuple[str, lewdcorner.LatestSite]:
    from core.sources.identity import uses_source

    f95 = (
        (
            str(game.get("f95_latest_version") or ""),
            str(game.get("f95_latest_at") or ""),
        )
        if uses_source(game, "f95")
        else None
    )
    lc = (
        (str(game.get("lc_latest_version") or ""), str(game.get("lc_latest_at") or ""))
        if uses_source(game, "lc")
        else None
    )
    if f95 is None and lc is None and game.get("latest_site") == "ryuugames":
        # A game without a thread in use keeps its Ryuugames version (design D8).
        return str(game.get("latest_version") or ""), "ryuugames"
    return lewdcorner.pick_latest(f95, lc)


def _is_full_text_of_stored(
    conn: sqlite3.Connection,
    game: Mapping[str, object],
    version: str,
    released_at: str,
) -> bool:
    """Whether an F95 check read the stored version again, now with its words.

    An older wLib stored "0.6" for "0.6 Part 1". The first F95 read with this
    wLib takes the full text as the same version, except when the thread got
    it (`released_at`, "" when unknown) after the last check of the older wLib.
    """
    if game.get(F95_FULL_VERSION_COLUMN) is not None:
        return False
    short = short_f95_version(version)
    if not short or normalize_version(short) != normalize_version(
        game.get("f95_latest_version")
    ):
        return False
    row = cast(
        tuple[object] | None,
        conn.execute(
            "SELECT value FROM settings WHERE key = ?",
            (F95_FULL_VERSIONS_SINCE_SETTING,),
        ).fetchone(),
    )
    checked_at = str(game.get(UPDATE_CHECKED_AT_COLUMN) or "")
    if _compare_moments(checked_at, str(row[0] if row else "")) != -1:
        # A new source cleared the time, or a check since the upgrade read only
        # the game's other sources. The stored version was there at this time.
        checked_at = str(game.get("f95_latest_at") or "")
    return _compare_moments(released_at, checked_at) != 1


def _full_version_fields(
    conn: sqlite3.Connection, game: Mapping[str, object], version: str
) -> dict[str, object]:
    """The user's versions that name the stored F95 version by its short text.

    They get the full text too, or an up-to-date, skipped or finished game
    would show an update after an upgrade of wLib. Only while the F95 version
    is the one the game's update rules use.
    """
    row = cast(
        tuple[object] | None,
        conn.execute(
            "SELECT value FROM settings WHERE key = ?", (TRACKING_POLICY_SETTING,)
        ).fetchone(),
    )
    policy, _ = effective_role_policy(
        "version",
        normalize_tracking_policy(game.get(TRACKING_POLICY_COLUMN)),
        normalize_tracking_policy(row[0] if row else None),
    )
    if (
        game.get("latest_site") not in ("", None, "f95", "both")
        if policy.automatic
        else policy.sources[:1] != ("f95",)
    ):
        return {}
    short = normalize_version(game.get("f95_latest_version"))
    return {
        column: version
        for column in (
            "version",
            "skipped_version",
            "finished_version",
            "last_played_version",
        )
        if normalize_version(game.get(column)) == short
    }


def refresh_latest_versions() -> int:
    """Recompute the latest version for each game with an LC thread."""
    changed = 0
    with closing(get_connection()) as conn, conn:
        conn.row_factory = sqlite3.Row
        _ = conn.execute("BEGIN IMMEDIATE")
        rows = cast(
            list[sqlite3.Row],
            conn.execute(
                "SELECT id, f95_url, lc_url, lc_mode, f95_latest_version, f95_latest_at, "
                + "lc_latest_version, lc_latest_at, latest_version, latest_site "
                + "FROM games WHERE COALESCE(lc_url, '') != ''"
            ).fetchall(),
        )
        for row in rows:
            game = {str(key): cast(object, row[key]) for key in row.keys()}
            latest, site = _latest_for_game(game)
            # The same rule as update_game: a row with no winner yet keeps a
            # version that came from an older wLib.
            if not (site or game.get("latest_site")):
                continue
            if (latest, site) != (
                game.get("latest_version") or "",
                game.get("latest_site") or "",
            ):
                _ = conn.execute(
                    "UPDATE games SET latest_version = ?, latest_site = ? WHERE id = ?",
                    (latest, site, game["id"]),
                )
                changed += 1
    return changed


def _record_lc_thread_states(
    game_id: int,
    thread_id: str,
    states: ThreadStates,
    *,
    completed: bool,
    connection: sqlite3.Connection,
) -> None:
    """Keep the LC observation separately when F95 decides the game's flags."""
    if completed:
        return  # The legacy LC Completed column already supplied the row.
    previous = get_game_source_states([game_id], connection=connection)[game_id].get(
        "lc"
    )
    if previous is not None and previous.get("external_id") == thread_id:
        seen = previous.get("status_at")
        if (
            states.seen_at
            and isinstance(seen, str)
            and _compare_moments(states.seen_at, seen) in (-1, 0)
        ):
            return
    status = "abandoned" if states.abandoned else "onhold" if states.onhold else ""
    upsert_game_source_state(
        game_id,
        "lc",
        thread_id,
        "own",
        dev_status=status,
        status_at=states.seen_at or utc_now_iso(),
        connection=connection,
    )


def store_thread_update(
    game_id: int,
    site: lewdcorner.Site,
    url: str,
    observation: lewdcorner.SiteVersion | None,
    *,
    completed: bool = False,
    keep_newer: bool = False,
    states: ThreadStates | None = None,
    lc_states: ThreadStates | None = None,
    lc_completed: bool | None = None,
    lc_completed_from_feed: bool = False,
    catalog_completed: bool = False,
    f95_released_at: str | None = None,
    only_if: Callable[[Mapping[str, object]], bool] | None = None,
) -> tuple[dict[str, object], bool, bool] | None:
    """Write the observation and winner together, if the thread still matches.

    An F95 check passes `f95_released_at`: when the thread got this version,
    "" when unknown. See `_is_full_text_of_stored`.

    `lc_completed` is an LC read's Completed prefix; None means the read had
    no live prefix data. False clears the Completed flag of an LC-only game;
    for a game on both sites the next F95 page read decides. A dated feed
    observation is ignored if it is older than the stored release or completion
    observation, even when the normalized version is the same.

    `catalog_completed` is the Completed flag of the catalog entry that gave
    `observation`. It counts as `completed` and `lc_completed` True, except
    when `keep_newer` rejects the observation as older than the stored release
    or no newer than a recorded LC completion observation.

    `lc_states` is the LC read of a game the F95 step stores; it applies by
    the rule in `site_thread_states` when `states` (F95 data) is None.

    `states` holds the thread's On Hold and Abandoned prefixes; None means
    the read had no prefix data and leaves both stored states unchanged.

    `only_if` gets the stored row inside the transaction. When it says no,
    nothing is written and the result is None, as for a thread that no longer
    matches.

    Returns the stored game, whether it is newly finished (wishlist only)
    and whether it is newly abandoned (see `thread_state_fields`).
    """
    from core.sources.identity import uses_source

    with closing(get_connection()) as conn, conn:
        conn.row_factory = sqlite3.Row
        _ = conn.execute("BEGIN IMMEDIATE")
        row = cast(
            sqlite3.Row | None,
            conn.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone(),
        )
        if row is None:
            return None
        game = {str(key): cast(object, row[key]) for key in row.keys()}
        matches = lewdcorner.thread_urls_match if site == "lc" else thread_urls_match
        if not matches(game.get(f"{site}_url"), url):
            return None
        if site == "lc" and not uses_source(game, "lc"):
            return None
        if only_if is not None and not only_if(game):
            return None

        has_f95 = uses_source(game, "f95")
        fields: dict[str, object] = {}
        obs_at = ""
        if observation is not None:
            version, obs_at = observation
            version_key, time_key = f"{site}_latest_version", f"{site}_latest_at"
            stored_at = str(game.get(time_key) or "")
            same = normalize_version(version) == normalize_version(
                game.get(version_key)
            )
            if (
                site == "f95"
                and not same
                and f95_released_at is not None
                and _is_full_text_of_stored(conn, game, version, f95_released_at)
            ):
                same = True
                fields.update(_full_version_fields(conn, game, version))
                if "version" in fields:
                    fields[F95_FULL_VERSION_COLUMN] = version
                    _rename_release_part(
                        conn, game_id, str(game.get("version") or ""), version
                    )
            older_version = bool(
                keep_newer
                and obs_at
                and stored_at
                and _compare_moments(obs_at, stored_at) == -1
            )
            if not older_version:
                fields[version_key] = version
                # An undated read of this version takes the first date seen.
                fields[time_key] = (stored_at or obs_at) if same else obs_at
                if site == "f95" and game.get(F95_FULL_VERSION_COLUMN) is None:
                    _ = fields.setdefault(F95_FULL_VERSION_COLUMN, "")
            fields["latest_version"], fields["latest_site"] = _latest_for_game(
                {**game, **fields}
            )

        lc_prefix_at = ""
        clear_prefix_at = False
        if site == "lc":
            stored_lc_at = str(game.get("lc_latest_at") or "")
            stored_completed_at = str(game.get("lc_thread_completed_at") or "")
            older_than_release = bool(
                obs_at and stored_lc_at and _compare_moments(obs_at, stored_lc_at) == -1
            )
            if catalog_completed:
                stale_catalog = keep_newer and (
                    older_than_release
                    or (
                        bool(stored_completed_at)
                        and (
                            not obs_at
                            or (_compare_moments(obs_at, stored_completed_at) or 0) <= 0
                        )
                    )
                )
                if stale_catalog:
                    catalog_completed = False
                else:
                    lc_prefix_at = obs_at or stored_completed_at
            elif lc_completed is not None:
                if lc_completed_from_feed:
                    stale_feed = (
                        keep_newer
                        and bool(obs_at)
                        and (
                            older_than_release
                            or (
                                bool(stored_completed_at)
                                and _compare_moments(obs_at, stored_completed_at) == -1
                            )
                        )
                    )
                    if stale_feed:
                        lc_completed = None
                        completed = False
                    else:
                        lc_prefix_at = obs_at
                else:
                    # A live page read has no LC time of its own: feed and
                    # catalog times are release times, and the read time is a
                    # clock time. Mixing them would make every later feed or
                    # catalog change of this release look older, so the page
                    # read clears the mark and they compare with the release.
                    clear_prefix_at = True

        if catalog_completed:
            completed, lc_completed = True, True
        newly_finished = (
            completed and not game.get("thread_completed") and is_game_wishlisted(game)
        )
        if completed:
            fields["thread_completed"] = 1
        if site == "lc" and lc_completed is not None:
            fields["lc_thread_completed"] = int(lc_completed)
            if clear_prefix_at:
                if game.get("lc_thread_completed_at") is not None:
                    fields["lc_thread_completed_at"] = None
            elif lc_prefix_at and game.get("lc_thread_completed_at") != lc_prefix_at:
                fields["lc_thread_completed_at"] = lc_prefix_at
            if not lc_completed and not has_f95 and game.get("thread_completed"):
                fields["thread_completed"] = 0
        lc_observed_states = states if site == "lc" else None
        if site == "lc" and has_f95:
            # F95 decides for a game on both sites; the F95 check that follows
            # uses these LC states only when it has no prefix data itself.
            states = None
        elif site == "f95":
            states = site_thread_states(game, states, lc_states)
        state_fields, newly_abandoned = thread_state_fields(game, states)
        fields.update(state_fields)
        if fields:
            assignments = ", ".join(f"{field} = ?" for field in fields)
            _ = conn.execute(
                f"UPDATE games SET {assignments} WHERE id = ?",
                (*fields.values(), game_id),
            )
        # The F95 and LC state rows follow the columns in the same transaction.
        _ = _reconcile_source_state([game_id], conn)
        if has_f95 and lc_observed_states is not None:
            _record_lc_thread_states(
                game_id,
                lewdcorner.extract_thread_id(url),
                lc_observed_states,
                completed=bool(
                    fields.get("lc_thread_completed", game.get("lc_thread_completed"))
                ),
                connection=conn,
            )
        return {**game, **fields}, newly_finished, newly_abandoned


def delete_game(game_id: int) -> None:
    """Remove a game; its play history stays (core/play_history.py)."""
    with closing(get_connection()) as conn:
        cursor = conn.cursor()
        _ = cursor.execute("BEGIN IMMEDIATE")
        play_history.retire(cursor, game_id)
        _ = cursor.execute("DELETE FROM games WHERE id = ?", (game_id,))
        conn.commit()


def keep_game_number(cursor: sqlite3.Cursor, uid: str, game_id: int) -> None:
    """Remember the number of a game that a sync or a restored copy removes."""
    if uid:
        _ = cursor.execute(
            "INSERT INTO removed_game_numbers (uid, game_id) VALUES (?, ?) "
            + "ON CONFLICT(uid) DO UPDATE SET game_id = excluded.game_id",
            (uid, game_id),
        )


def take_game_number(cursor: sqlite3.Cursor, uid: str) -> int | None:
    """The number the game with this identity had here, if it is still free."""
    if not uid:
        return None
    row = cast(
        tuple[int] | None,
        cursor.execute(
            "SELECT game_id FROM removed_game_numbers WHERE uid = ? "
            + "AND NOT EXISTS (SELECT 1 FROM games WHERE id = game_id OR sync_uid = uid)",
            (uid,),
        ).fetchone(),
    )
    _ = cursor.execute("DELETE FROM removed_game_numbers WHERE uid = ?", (uid,))
    return None if row is None else int(row[0])


def forget_removed_game(uid: str) -> bool:
    """Delete the kept play history of one removed game for good."""
    with closing(get_connection()) as conn, conn:
        cursor = conn.cursor()
        _ = cursor.execute("BEGIN IMMEDIATE")
        return play_history.forget(cursor, uid)


def forget_removed_games() -> int:
    """Delete the kept play history of all removed games for good."""
    with closing(get_connection()) as conn, conn:
        cursor = conn.cursor()
        _ = cursor.execute("BEGIN IMMEDIATE")
        return play_history.forget_all(cursor)


def _resolved_path(path: str) -> str:
    expanded = os.path.abspath(os.path.expanduser(path))
    try:
        return os.path.realpath(expanded)
    except OSError:
        return expanded


def _moved_path(value: object, old_root: str, new_root: str) -> str | None:
    """`value` rebased from old_root to new_root, or None when it is outside."""
    raw = str(value or "").strip()
    if not raw or "://" in raw:
        return None
    path_real = _resolved_path(raw)
    root_real = _resolved_path(old_root)
    if os.path.normcase(path_real) == os.path.normcase(root_real):
        return new_root
    prefix = root_real.rstrip(os.sep) + os.sep
    if not os.path.normcase(path_real).startswith(os.path.normcase(prefix)):
        return None
    return os.path.join(new_root, os.path.relpath(path_real, root_real))


_REPOINT_GAME_COLUMNS = (
    "exe_path",
    "cover_image_path",
    "custom_prefix",
    "save_path_override",
)


def repoint_game_paths(game_id: int, old_root: str, new_root: str) -> dict[str, object]:
    """Point the game's stored paths inside old_root at new_root, in one transaction.

    Changes `exe_path`, `cover_image_path`, `custom_prefix`,
    `save_path_override` and each launch target that is inside old_root.
    Paths outside old_root stay. Returns the changed game columns and the
    number of changed launch targets.
    """
    now_iso = local_now_iso()
    with closing(get_connection()) as conn, conn:
        conn.row_factory = sqlite3.Row
        _ = conn.execute("BEGIN IMMEDIATE")
        row = cast(
            sqlite3.Row | None,
            conn.execute(
                f"SELECT {', '.join(_REPOINT_GAME_COLUMNS)}, default_part FROM games WHERE id = ?",
                (game_id,),
            ).fetchone(),
        )
        if row is None:
            raise sqlite3.IntegrityError(msg("common.message.the_game_not_found"))
        own_version = default_part_version(dict(row))
        changed: dict[str, object] = {}
        for column in _REPOINT_GAME_COLUMNS:
            moved = _moved_path(cast(object, row[column]), old_root, new_root)
            if moved is not None:
                changed[column] = moved
        if changed:
            set_clause = ", ".join(f"{key} = ?" for key in changed)
            _ = conn.execute(
                f"UPDATE games SET {set_clause} WHERE id = ?",
                (*changed.values(), game_id),
            )
        if own_version is not None and "exe_path" in changed:
            _ = conn.execute(
                "UPDATE games SET default_part = ? WHERE id = ?",
                (encode_default_part(changed["exe_path"], own_version), game_id),
            )
        targets = cast(
            list[sqlite3.Row],
            conn.execute(
                "SELECT id, exe_path, install_root, version_kind, trial_root FROM game_launch_targets WHERE game_id = ?",
                (game_id,),
            ).fetchall(),
        )
        moved_targets = 0
        for target in targets:
            moved_exe = _moved_path(
                cast(object, target["exe_path"]), old_root, new_root
            )
            old_trial_root = str(cast(object, target["trial_root"]) or "")
            moved_trial_root = (
                _moved_path(old_trial_root, old_root, new_root)
                if old_trial_root
                else None
            )
            if moved_exe is None and moved_trial_root is None:
                continue
            exe_path = (
                moved_exe
                if moved_exe is not None
                else str(cast(object, target["exe_path"]) or "")
            )
            install_root = str(cast(object, target["install_root"]) or "")
            if moved_exe is not None and cast(object, target["version_kind"]):
                install_root = _moved_path(install_root, old_root, new_root) or new_root
            trial_root = (
                moved_trial_root if moved_trial_root is not None else old_trial_root
            )
            _ = conn.execute(
                "UPDATE game_launch_targets SET exe_path = ?, install_root = ?, trial_root = ?, updated_at = ? WHERE id = ?",
                (
                    exe_path,
                    install_root,
                    trial_root,
                    now_iso,
                    cast(object, target["id"]),
                ),
            )
            moved_targets += 1
    return {"game": changed, "targets": moved_targets}


def clear_game_install(game_id: int) -> None:
    """Clear a game's installation and keep it as Owned: empty its executable and delete its launch targets.

    Playtime, journal sessions, version events, notes, status, collections and every other field stay.
    """
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        with conn:
            _ = conn.execute("BEGIN IMMEDIATE")
            game_row = cast(
                sqlite3.Row | None,
                conn.execute(
                    "SELECT version FROM games WHERE id = ?", (game_id,)
                ).fetchone(),
            )
            if game_row is None:
                raise sqlite3.IntegrityError(msg("common.message.the_game_not_found"))
            version_target_rows = cast(
                list[sqlite3.Row],
                conn.execute(
                    "SELECT version FROM game_launch_targets WHERE game_id = ? AND version_kind != '' ORDER BY sort_order ASC, id ASC",
                    (game_id,),
                ).fetchall(),
            )
            cursor = conn.execute(
                "UPDATE games SET exe_path = '', default_part = '', default_launch_mode = '', ownership = ? WHERE id = ?",
                (OWNERSHIP_OWNED, game_id),
            )
            if cursor.rowcount == 0:
                raise sqlite3.IntegrityError(msg("common.message.the_game_not_found"))
            _ = conn.execute(
                "DELETE FROM game_launch_targets WHERE game_id = ?", (game_id,)
            )
        now_iso = local_now_iso()
        for row in version_target_rows:
            _ = record_version_event(
                game_id,
                str(cast(object, row["version"]) or ""),
                "removed",
                at=now_iso,
                conn=conn,
            )
        _ = record_version_event(
            game_id,
            str(cast(object, game_row["version"]) or ""),
            "removed",
            at=now_iso,
            conn=conn,
        )


def set_game_local_cover(
    game_id: int,
    name: str | None,
    *,
    picture: CoverPicture | None = None,
    chosen: bool = False,
    connection: sqlite3.Connection | None = None,
) -> str:
    """Set the local cover file of a game and return the name of the old one.

    `picture` says what the file holds, when the caller knows it. `chosen`: the
    user or an import picked or removed the cover. While own covers sync, this
    also becomes the cover for the other computers. wLib never passes it for a
    file that it puts in place itself: a downloaded or returned cover would
    count as the newest choice."""
    if connection is None:
        with closing(get_connection()) as conn, conn:
            _ = conn.execute("BEGIN IMMEDIATE")
            return set_game_local_cover(
                game_id, name, picture=picture, chosen=chosen, connection=conn
            )
    row = cast(
        sqlite3.Row | tuple[object, ...] | None,
        connection.execute(
            "SELECT cover_local, own_cover FROM games WHERE id = ?", (game_id,)
        ).fetchone(),
    )
    if row is None:
        raise ValueError(msg("common.message.game_not_found"))
    old = str(cast(object, row[0]) or "")
    _ = connection.execute(
        "UPDATE games SET cover_local = ? WHERE id = ?", (name, game_id)
    )
    if picture is not None:
        _ = connection.execute(
            "UPDATE games SET cover_local_sha256 = ? WHERE id = ?",
            (picture.sha256, game_id),
        )
    if (
        chosen
        and (picture is not None or (name is None and old))
        and own_covers_synced(connection)
    ):
        changed_at = own_covers.time_after(
            own_covers.read_reference(cast(object, row[1]))
        )
        reference = (
            OwnCover(picture.sha256, picture.ext, picture.size, changed_at)
            if picture is not None
            else OwnCover("", "", 0, changed_at)
        )
        set_own_cover(connection, game_id, reference)
    return old


def clear_game_local_cover(game_id: int, *, chosen: bool = False) -> str:
    return set_game_local_cover(game_id, None, chosen=chosen)


def own_covers_synced(connection: sqlite3.Connection | None = None) -> bool:
    """Whether "Sync your own covers" is on here; off without a sync location."""
    with (
        nullcontext(connection)
        if connection is not None
        else closing(get_connection()) as conn
    ):
        row = cast(
            tuple[object] | None,
            conn.execute(
                "SELECT value FROM settings WHERE key = ?", (SYNC_OWN_COVERS_SETTING,)
            ).fetchone(),
        )
    return row is not None and row[0] == "true"


def get_own_covers() -> dict[str, OwnCover]:
    """The known own cover of each game, by sync uid."""
    with closing(get_connection()) as conn:
        rows = cast(
            list[tuple[str, str]],
            conn.execute(
                "SELECT sync_uid, own_cover FROM games WHERE own_cover != ''"
            ).fetchall(),
        )
    return {
        uid: reference
        for uid, raw in rows
        if (reference := own_covers.read_reference(raw)) is not None
    }


def get_own_cover(connection: sqlite3.Connection, game_id: int) -> OwnCover | None:
    row = cast(
        tuple[object] | None,
        connection.execute(
            "SELECT own_cover FROM games WHERE id = ?", (game_id,)
        ).fetchone(),
    )
    return None if row is None else own_covers.read_reference(row[0])


def set_own_cover(
    connection: sqlite3.Connection, game_id: int, reference: OwnCover
) -> None:
    _ = connection.execute(
        "UPDATE games SET own_cover = ? WHERE id = ?", (reference.text(), game_id)
    )


def combine_own_cover(
    connection: sqlite3.Connection, game_id: int, reference: OwnCover | None
) -> bool:
    """Take the cover of another computer when it is newer.

    True when the one known here is newer than `reference` (None: the sync file
    says nothing), so the file lacks it."""
    known = get_own_cover(connection, game_id)
    if reference is not None and own_covers.is_newer(reference, known):
        set_own_cover(connection, game_id, reference)
        return False
    return own_covers.is_newer(known, reference)


def forget_own_covers() -> None:
    """The connection ended: what the computers agreed on means nothing now.

    At a new place the sync file would name pictures that are not there. The
    cover files of this computer stay."""
    with closing(get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        with no_sync_change(conn):
            _ = conn.execute("UPDATE games SET own_cover = '' WHERE own_cover != ''")
        _ = conn.execute("DELETE FROM retired_covers")


@dataclass(frozen=True)
class CoverState:
    """A game's cover file on this computer, and the cover the computers agreed on."""

    game_id: int
    file: str
    # The checksum of `file`; "" is not worked out yet, or the file is gone.
    sha256: str
    own: OwnCover | None

    @property
    def waits(self) -> bool:
        """The game has a cover somewhere that this computer does not hold."""
        return (
            self.own is not None
            and self.own.sha256 != ""
            and self.own.sha256 != self.sha256
        )


@dataclass(frozen=True)
class RetiredCover:
    """See `_migrate_own_covers()`."""

    sha256: str
    ext: str
    name: str
    since: str


@dataclass(frozen=True)
class CoverPathLink:
    """A game whose cover link is not a web link, so usually a path."""

    game_id: int
    title: str
    path: str
    has_cover: bool


def get_cover_states() -> list[CoverState]:
    """Every game with a local cover or a known own cover."""
    with closing(get_connection()) as conn:
        rows = cast(
            list[tuple[int, str, str, str]],
            conn.execute(
                "SELECT id, COALESCE(cover_local, ''), cover_local_sha256, own_cover FROM games "
                + "WHERE COALESCE(cover_local, '') != '' OR own_cover != '' ORDER BY id"
            ).fetchall(),
        )
    return [
        CoverState(game_id, file, sha256, own_covers.read_reference(own))
        for game_id, file, sha256, own in rows
    ]


def own_cover_used(sha256: str) -> bool:
    """Whether any game has this picture as its own cover."""
    return any(cover.sha256 == sha256 for cover in get_own_covers().values())


def set_cover_checksum(game_id: int, file: str, sha256: str) -> None:
    """Remember what a cover file holds, when the game still has that file."""
    with closing(get_connection()) as conn, conn:
        _ = conn.execute(
            "UPDATE games SET cover_local_sha256 = ? WHERE id = ? AND cover_local = ?",
            (sha256, game_id, file),
        )


def share_present_cover(game_id: int, file: str, reference: OwnCover) -> None:
    """A cover from before the switch becomes the own cover, when it is the newest."""
    with closing(get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        row = cast(
            tuple[object] | None,
            conn.execute(
                "SELECT own_cover FROM games WHERE id = ? AND cover_local = ?",
                (game_id, file),
            ).fetchone(),
        )
        if row is not None and own_covers.is_newer(
            reference, own_covers.read_reference(row[0])
        ):
            set_own_cover(conn, game_id, reference)


def receive_own_cover(game_id: int, name: str | None, reference: OwnCover) -> str:
    """Put the picture of `reference` (None: removed) in place.

    The name of the file that is no longer needed: the old one, or `name` when
    the game has another own cover by now."""
    with closing(get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        if get_own_cover(conn, game_id) != reference:
            return name or ""
        picture = (
            CoverPicture(reference.sha256, reference.ext, reference.size)
            if name is not None
            else None
        )
        return set_game_local_cover(game_id, name, picture=picture, connection=conn)


def get_retired_covers() -> list[RetiredCover]:
    with closing(get_connection()) as conn:
        rows = cast(
            list[tuple[str, str, str, str]],
            conn.execute(
                "SELECT sha256, ext, name, since FROM retired_covers ORDER BY since"
            ).fetchall(),
        )
    return [RetiredCover(*row) for row in rows]


def retire_cover_files(files: Iterable[RetiredCover]) -> None:
    """Remember files whose names cannot be worked out again after a new passphrase."""
    with closing(get_connection()) as conn, conn:
        _ = conn.executemany(
            "INSERT OR IGNORE INTO retired_covers (sha256, ext, name, since) VALUES (?, ?, ?, ?)",
            [(file.sha256, file.ext, file.name, file.since) for file in files],
        )


def drop_retired_cover(cover: RetiredCover) -> None:
    """The file is gone or used again. A later `since` is a new row and stays."""
    with closing(get_connection()) as conn, conn:
        _ = conn.execute(
            "DELETE FROM retired_covers WHERE sha256 = ? AND name = ? AND since = ?",
            (cover.sha256, cover.name, cover.since),
        )


_COVER_PATH_SQL = (  # i18n-ignore: SQL
    "TRIM(COALESCE(cover_image_path, '')) != '' "
    "AND LOWER(TRIM(cover_image_path)) NOT LIKE 'http://%' "
    "AND LOWER(TRIM(cover_image_path)) NOT LIKE 'https://%'"
)


def get_cover_paths() -> list[CoverPathLink]:
    with closing(get_connection()) as conn:
        rows = cast(
            list[tuple[int, str, str, str]],
            conn.execute(
                "SELECT id, COALESCE(title, ''), cover_image_path, COALESCE(cover_local, '') "
                + f"FROM games WHERE {_COVER_PATH_SQL} ORDER BY title COLLATE NOCASE, id"
            ).fetchall(),
        )
    return [
        CoverPathLink(game_id, title, path, bool(cover))
        for game_id, title, path, cover in rows
    ]


def keeps_cover_path(connection: sqlite3.Connection, game_id: int) -> bool:
    """A path that wLib could not make an own cover from yet; a sync leaves it."""
    return own_covers_synced(connection) and (
        connection.execute(
            f"SELECT 1 FROM games WHERE id = ? AND {_COVER_PATH_SQL}", (game_id,)
        ).fetchone()
        is not None
    )


def take_cover_path(
    game_id: int, path: str, name: str | None, picture: CoverPicture | None
) -> tuple[bool, bool]:
    """Empty the cover link that holds `path`, with the file `name` as the cover.

    A game that has a local cover keeps it. No change for sync: the cover counts
    once its time is compared with the own cover. (link emptied, file used)."""
    with closing(get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        row = cast(
            tuple[object, object, object] | None,
            conn.execute(
                f"SELECT COALESCE(cover_local, ''), {PERSONAL_FIELDS_COLUMN}, {BASELINE_COLUMN} FROM games "
                + "WHERE id = ? AND cover_image_path = ?",
                (game_id, path),
            ).fetchone(),
        )
        if row is None:
            return False, False
        uses_file = name is not None and not row[0]
        if not row[0] and name is None:
            # The local cover that made the path needless was removed meanwhile.
            return False, False
        with no_sync_change(conn):
            _ = conn.execute(
                "UPDATE games SET cover_image_path = '' WHERE id = ?", (game_id,)
            )
            # As with Reset, the field follows its sources again: it is no personal
            # copy, and without a baseline the blank is not one that the user chose.
            if personal_fields_written(row[1]):
                kept = [
                    field
                    for field in normalize_personal_fields(row[1])
                    if field != "cover_image_path"
                ]
                _ = conn.execute(
                    f"UPDATE games SET {PERSONAL_FIELDS_COLUMN} = ? WHERE id = ?",
                    (json.dumps(kept), game_id),
                )
            baseline = _decode_baseline_dict(row[2])
            if baseline.pop("cover_image_path", None) is not None:
                _ = conn.execute(
                    f"UPDATE games SET {BASELINE_COLUMN} = ? WHERE id = ?",
                    (json.dumps(baseline, ensure_ascii=False), game_id),
                )
            if uses_file:
                _ = set_game_local_cover(
                    game_id, name, picture=picture, connection=conn
                )
        return True, uses_file


def get_own_screenshots(game_id: int) -> tuple[str, str] | None:
    """The stored own links and file places of a game, or None without the game."""
    with closing(get_connection()) as conn:
        row = cast(
            tuple[object, object] | None,
            conn.execute(
                f"SELECT user_screenshots, {USER_SCREENSHOT_FILES_COLUMN} FROM games WHERE id = ?",
                (game_id,),
            ).fetchone(),
        )
    return None if row is None else (str(row[0] or "[]"), str(row[1] or "[]"))


def change_own_screenshots(
    game_id: int, change: Callable[[str, str], tuple[str, str]]
) -> bool:
    """Rewrite the own links and file places of a game in one transaction.

    `change` gets and returns both stored texts; what it raises rolls back.
    The links column is written only when it changed, so moving a file alone
    never counts as a library change for sync. False without the game.
    """
    with closing(get_connection()) as conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        try:
            row = cast(
                tuple[object, object] | None,
                conn.execute(
                    f"SELECT user_screenshots, {USER_SCREENSHOT_FILES_COLUMN} FROM games WHERE id = ?",
                    (game_id,),
                ).fetchone(),
            )
            if row is None:
                conn.rollback()
                return False
            old_links, old_places = str(row[0] or "[]"), str(row[1] or "[]")
            links, places = change(old_links, old_places)
            if links != old_links:
                _ = conn.execute(
                    "UPDATE games SET user_screenshots = ? WHERE id = ?",
                    (links, game_id),
                )
            if places != old_places:
                _ = conn.execute(
                    f"UPDATE games SET {USER_SCREENSHOT_FILES_COLUMN} = ? WHERE id = ?",
                    (places, game_id),
                )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    return True


def get_cover_cache_work() -> list[dict[str, object]]:
    # Include valid rows too so missing files are repaired on the next wake.
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        rows = cast(
            list[sqlite3.Row],
            conn.execute(
                "SELECT id, cover_image_path, cover_cache, cover_cache_url, ignored_sources, lc_mode FROM games WHERE COALESCE(cover_image_path, '') != '' OR cover_cache IS NOT NULL"
            ).fetchall(),
        )
        return [
            {str(key): cast(object, row[key]) for key in row.keys()} for row in rows
        ]


def set_game_cover_cache(game_id: int, url: str, name: str) -> bool:
    with closing(get_connection()) as conn:
        cursor = conn.execute(
            "UPDATE games SET cover_cache = ?, cover_cache_url = ? WHERE id = ? AND cover_image_path = ?",
            (name, url, game_id, url),
        )
        conn.commit()
        return cursor.rowcount == 1


def clear_game_cover_cache(game_id: int | None = None) -> None:
    with closing(get_connection()) as conn:
        if game_id is None:
            _ = conn.execute(
                "UPDATE games SET cover_cache = NULL, cover_cache_url = NULL"
            )
        else:
            _ = conn.execute(
                "UPDATE games SET cover_cache = NULL, cover_cache_url = NULL WHERE id = ?",
                (game_id,),
            )
        conn.commit()


def referenced_cover_cache_names() -> set[str]:
    with closing(get_connection()) as conn:
        rows = cast(
            list[tuple[str]],
            conn.execute(
                "SELECT cover_cache FROM games WHERE cover_cache IS NOT NULL"
            ).fetchall(),
        )
        return {row[0] for row in rows}


def lc_screenshot_sources() -> list[tuple[str, list[str]]]:
    """``(lc_url, stored screenshots)`` of each game that has either."""
    with closing(get_connection()) as conn:
        rows = cast(
            list[tuple[object, object]],
            conn.execute(
                "SELECT lc_url, screenshots FROM games WHERE COALESCE(lc_url, '') != '' OR COALESCE(screenshots, '[]') != '[]'"
            ).fetchall(),
        )
    return [
        (str(lc_url or ""), _decode_game_screenshots(screens))
        for lc_url, screens in rows
    ]


def referenced_cover_local_names() -> set[str]:
    with closing(get_connection()) as conn:
        rows = cast(
            list[tuple[str]],
            conn.execute(
                "SELECT cover_local FROM games WHERE cover_local IS NOT NULL AND cover_local != ''"
            ).fetchall(),
        )
        return {row[0] for row in rows}


def shown_cover_names(game_ids: Sequence[int]) -> list[str]:
    """The cover file of each of these games, in their order: local over cached."""
    marks = ",".join("?" * len(game_ids))
    with closing(get_connection()) as conn:
        rows = cast(
            list[tuple[int, str]],
            conn.execute(
                f"SELECT id, COALESCE(NULLIF(cover_local, ''), cover_cache, '') FROM games WHERE id IN ({marks})",
                tuple(game_ids),
            ).fetchall(),
        )
    names = dict(rows)
    return [names[game_id] for game_id in game_ids if names.get(game_id)]


def set_sandbox_for_all_games(enabled: bool) -> list[int]:
    """Set the next-launch sandbox preference; return the IDs of the changed games.

    The preference is on or off, so these games had the opposite value before:
    `set_sandbox_for_games(ids, not enabled)` restores exactly the old choices.
    """
    value = _coerce_bool_int(enabled)
    with closing(get_connection()) as conn:
        rows = cast(
            list[tuple[int]],
            conn.execute(
                "UPDATE games SET sandbox_enabled = ? WHERE sandbox_enabled IS NOT ? RETURNING id",
                (value, value),
            ).fetchall(),
        )
        conn.commit()
    return [row[0] for row in rows]


def set_sandbox_for_games(game_ids: Sequence[int], enabled: bool) -> int:
    """Set the next-launch sandbox preference of these games; return how many changed."""
    value = _coerce_bool_int(enabled)
    with closing(get_connection()) as conn:
        cursor = conn.executemany(
            "UPDATE games SET sandbox_enabled = ? WHERE id = ? AND sandbox_enabled IS NOT ?",
            [(value, game_id, value) for game_id in game_ids],
        )
        conn.commit()
        return max(cursor.rowcount, 0)


def normalize_note_links(value: object) -> list[dict[str, str]]:
    if isinstance(value, str):
        try:
            value = cast(object, json.loads(value))
        except (ValueError, TypeError):
            return []
    if not isinstance(value, list):
        return []
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in cast(list[object], value):
        if not isinstance(item, dict):
            continue
        entry = cast(dict[object, object], item)
        raw_url = entry.get("url")
        if not isinstance(raw_url, str):
            continue
        url = raw_url.strip()
        try:
            parsed = urlsplit(url)
            valid = (
                parsed.scheme.lower() in ("http", "https")
                and bool(parsed.hostname)
                and not any(char.isspace() or ord(char) < 32 for char in url)
            )
            _ = parsed.port
        except ValueError:
            valid = False
        if not valid or len(url) > 2048 or url in seen:
            continue
        label = entry.get("label")
        result.append(
            {"url": url, "label": label.strip()[:200] if isinstance(label, str) else ""}
        )
        seen.add(url)
    return result


def _series_key(value: object) -> str:
    # The UI's `seriesKey()` (ui/src/utils/series.ts): trimmed, lower case,
    # also for letters outside ASCII, which COLLATE NOCASE does not fold.
    return str(value or "").strip().lower()


def _with_series_key(conn: sqlite3.Connection) -> None:
    conn.create_function("wlib_series_key", 1, _series_key, deterministic=True)


def _existing_series_spelling(
    cursor: sqlite3.Cursor, name: str, *, exclude_ids: Collection[int] = ()
) -> str:
    """The spelling another game already uses for `name` (letter case ignored)."""
    _with_series_key(cursor.connection)
    placeholders = ", ".join("?" for _ in exclude_ids)
    excluded = f" AND id NOT IN ({placeholders})" if exclude_ids else ""
    row = cast(
        tuple[object] | None,
        cursor.execute(
            "SELECT series FROM games WHERE series != '' "
            + "AND wlib_series_key(series) = wlib_series_key(?)"
            + excluded
            + " ORDER BY id LIMIT 1",
            (name, *exclude_ids),
        ).fetchone(),
    )
    return str(row[0]) if row is not None and row[0] else name


def get_series_names() -> list[dict[str, object]]:
    """Every series in the library with its game count, by name."""
    with closing(get_connection()) as conn:
        _with_series_key(conn)
        rows = cast(
            list[tuple[object, object]],
            conn.execute(
                "SELECT MIN(series), COUNT(*) FROM games WHERE series != '' "
                + "GROUP BY wlib_series_key(series) ORDER BY wlib_series_key(series)"
            ).fetchall(),
        )
    return [{"name": str(name), "count": int(cast(int, count))} for name, count in rows]


class SeriesMember(TypedDict):
    id: int
    series: str
    series_order: str


def _series_members(cursor: sqlite3.Cursor, name: str) -> list[SeriesMember]:
    _with_series_key(cursor.connection)
    rows = cast(
        list[tuple[object, object, object]],
        cursor.execute(
            "SELECT id, series, series_order FROM games WHERE series != '' "
            + "AND wlib_series_key(series) = wlib_series_key(?) ORDER BY id",
            (name,),
        ).fetchall(),
    )
    return [
        {
            "id": int(cast(int, row[0])),
            "series": str(row[1] or ""),
            "series_order": str(row[2] or ""),
        }
        for row in rows
    ]


def _rename_series_filter_presets(cursor: sqlite3.Cursor, old: str, new: str) -> None:
    row = cast(
        tuple[object] | None,
        cursor.execute(
            "SELECT value FROM settings WHERE key = 'library_filter_presets'"
        ).fetchone(),
    )
    if row is None:
        return
    try:
        presets = cast(object, json.loads(str(row[0])))
    except (ValueError, TypeError):
        return
    if not isinstance(presets, list):
        return
    # Rewrite only these rules, preserving other fields (including newer ones).
    changed = False
    for preset in cast(list[object], presets):
        if not isinstance(preset, dict):
            continue
        entry = cast(dict[str, object], preset)
        targets: list[dict[str, object]] = [entry]
        raw_or = entry.get("orGroups")
        if isinstance(raw_or, list):
            targets.extend(
                cast(dict[str, object], group)
                for group in cast(list[object], raw_or)
                if isinstance(group, dict)
            )
        for target in targets:
            for field in ("filterSeries", "filterExcludedSeries"):
                values = target.get(field)
                if not isinstance(values, list):
                    continue
                rewritten = [
                    new
                    if isinstance(value, str) and _series_key(value) == _series_key(old)
                    else value
                    for value in cast(list[object], values)
                ]
                if rewritten != values:
                    target[field] = rewritten
                    changed = True
    if changed:
        _ = cursor.execute(
            "UPDATE settings SET value = ? WHERE key = 'library_filter_presets'",
            (json.dumps(presets),),
        )


def rename_series(old_name: object, new_name: object) -> dict[str, object]:
    """Rename a series, or remove it when `new_name` is empty.

    A new name that matches another series (letter case ignored) joins that
    series and takes its spelling. Removing clears the positions too. The
    answer lists each game's values before the change, for an undo.
    """
    old = normalize_series_name(old_name)
    new = normalize_series_name(new_name)
    if not old:
        raise ValueError(msg("library.message.choose_series"))
    with closing(get_connection()) as conn:
        cursor = conn.cursor()
        _ = cursor.execute("BEGIN IMMEDIATE")
        before = _series_members(cursor, old)
        joined = False
        if new:
            ids = [member["id"] for member in before]
            spelling = _existing_series_spelling(cursor, new, exclude_ids=ids)
            joined = spelling.casefold() != old.casefold() and bool(
                _series_members(cursor, spelling)
            )
            new = spelling
            _ = cursor.execute(
                "UPDATE games SET series = ? WHERE series != '' "
                + "AND wlib_series_key(series) = wlib_series_key(?)",
                (new, old),
            )
            _rename_series_filter_presets(cursor, old, new)
        else:
            _ = cursor.execute(
                "UPDATE games SET series = '', series_order = '' "
                + "WHERE series != '' AND wlib_series_key(series) = wlib_series_key(?)",
                (old,),
            )
        conn.commit()
    return {"name": new, "joined": joined, "before": before}


def set_games_series(
    game_ids: Sequence[int],
    name: object,
    positions: Mapping[int, object] | None = None,
) -> dict[str, object]:
    """Put every game of `game_ids` in the series `name` (`''`: none).

    Positions stay as they are unless `positions` gives one for a game (an
    undo restores them this way). Answers the values before the change.
    """
    series = normalize_series_name(name)
    orders = {
        int(game_id): normalize_series_order(label)
        for game_id, label in (positions or {}).items()
    }
    ids = list(dict.fromkeys(int(game_id) for game_id in game_ids))
    if not ids:
        return {"name": series, "before": [], "updated": 0}
    with closing(get_connection()) as conn:
        cursor = conn.cursor()
        _ = cursor.execute("BEGIN IMMEDIATE")
        placeholders = ", ".join("?" for _ in ids)
        rows = cast(
            list[tuple[object, object, object]],
            cursor.execute(
                f"SELECT id, series, series_order FROM games WHERE id IN ({placeholders})",
                ids,
            ).fetchall(),
        )
        before: list[SeriesMember] = [
            {
                "id": int(cast(int, row[0])),
                "series": str(row[1] or ""),
                "series_order": str(row[2] or ""),
            }
            for row in rows
        ]
        if series:
            series = _existing_series_spelling(cursor, series, exclude_ids=ids)
        for member in before:
            game_id = member["id"]
            if game_id in orders:
                _ = cursor.execute(
                    "UPDATE games SET series = ?, series_order = ? WHERE id = ?",
                    (series, orders[game_id], game_id),
                )
            else:
                _ = cursor.execute(
                    "UPDATE games SET series = ? WHERE id = ?", (series, game_id)
                )
        conn.commit()
    return {"name": series, "before": before, "updated": len(before)}


# Columns only the Game Detail form may write (`allow_launch_commands`).
LAUNCH_COMMAND_COLUMNS = (
    "pre_launch_command",
    "post_exit_command",
    "launch_commands_review",
)


def normalize_easyrpg_mode(value: object) -> str:
    """'' (host default), 'on' or 'off'; anything else is ''."""
    text = str(value or "").strip().lower()
    return text if text in ("on", "off") else ""


def count_nwjs_version_games() -> dict[str, int]:
    """How many games chose each NW.js version."""
    with closing(get_connection()) as conn:
        rows = cast(
            list[tuple[str, int]],
            conn.execute(
                "SELECT nwjs_version, COUNT(*) FROM games "
                + "WHERE nwjs_version != '' GROUP BY nwjs_version"
            ).fetchall(),
        )
        return {str(version): int(count) for version, count in rows}


def clear_nwjs_version(version: str) -> int:
    """Set the games that chose `version` back to the default."""
    with closing(get_connection()) as conn, conn:
        return conn.execute(
            "UPDATE games SET nwjs_version = '' WHERE nwjs_version = ?", (version,)
        ).rowcount


def _decode_baseline_dict(raw: object) -> dict[str, object]:
    if isinstance(raw, str) and raw.strip():
        try:
            decoded = cast(object, json.loads(raw))
        except ValueError:
            return {}
        if isinstance(decoded, dict):
            return {
                str(key): value
                for key, value in cast(dict[object, object], decoded).items()
            }
    return {}


def _restore_unlocked_baseline(
    snapshot: object, current: object, locks: Mapping[str, object]
) -> str | None:
    """Undo only the baseline entries for fields the undo can restore."""
    merged = {
        key: value
        for key, value in _decode_baseline_dict(snapshot).items()
        if not is_field_locked(locks, key)
    }
    merged.update(
        {
            key: value
            for key, value in _decode_baseline_dict(current).items()
            if is_field_locked(locks, key)
        }
    )
    return json.dumps(merged, ensure_ascii=False) if merged else None


class FieldSnapshot(NamedTuple):
    game_id: int
    fields: frozenset[str]
    values: dict[str, object]
    baseline: dict[str, object]
    choices: dict[str, str]
    personal: frozenset[str]
    locked: frozenset[str]
    origins: dict[str, FieldOrigin]


def field_snapshot(
    game: Mapping[str, object],
    names: Iterable[str],
    *,
    connection: sqlite3.Connection | None = None,
) -> FieldSnapshot:
    """Only the fields a Follow, Copy, Inherit or Reset can undo."""
    gid = int(str(game["id"]))
    fields = frozenset(ORDERABLE_FIELDS).intersection(names)
    columns = fields | (
        {"rating_count", "rating_updated_at"} if "rating" in fields else set[str]()
    )
    baseline = _decode_baseline_dict(game.get(BASELINE_COLUMN))
    choices = normalize_field_choices(game.get(FIELD_CHOICES_COLUMN))
    origins = get_field_origins([gid], connection=connection)[gid]
    return FieldSnapshot(
        gid,
        fields,
        {key: game.get(key) for key in columns},
        {key: baseline[key] for key in fields if key in baseline},
        {key: choices[key] for key in fields if key in choices},
        fields.intersection(
            normalize_personal_fields(game.get(PERSONAL_FIELDS_COLUMN))
        ),
        frozenset(key for key in fields if is_field_locked(game, key)),
        {key: origins[key] for key in fields if key in origins},
    )


# The columns a tag policy change reads and may write (core/source_tags.py).
TAG_STATE_COLUMNS = (
    "tags",
    "tags_user_edited",
    "f95_tags",
    "user_f95_tags",
    "source_tags",
    "tag_policy",
    "tag_edits",
)


def games_with_tracking_overrides() -> set[int]:
    """Include games that gained a policy while a check was in flight."""
    with closing(get_connection()) as conn:
        rows = cast(
            list[tuple[int]],
            conn.execute(
                "SELECT id FROM games WHERE tracking_policy NOT IN ('', '{}')"
            ).fetchall(),
        )
    return {row[0] for row in rows}


def change_tracking_role(
    game_id: int, role: str, policy: RolePolicy | None
) -> tuple[str, bool] | None:
    """Change only one role, preserving concurrent edits to the other role."""
    with closing(get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        row = cast(
            tuple[str] | None,
            conn.execute(
                "SELECT tracking_policy FROM games WHERE id=?", (game_id,)
            ).fetchone(),
        )
        if row is None:
            return None
        current = normalize_tracking_policy(row[0])
        if current.get(role) == policy:
            return row[0], False
        if policy is None:
            del current[role]
        else:
            current[role] = policy
        _ = conn.execute(
            "UPDATE games SET tracking_policy=? WHERE id=?",
            (encode_tracking_policy(current), game_id),
        )
        return row[0], True


def change_download_policy(
    game_id: int, change: Callable[[str], str | None]
) -> tuple[str, str] | None:
    """Rewrite one game's download policy in one write transaction.

    `change` gets the stored text and returns the text to store, or None to
    keep it. Returns `(before, after)`, or None when the game is missing.
    """
    with closing(get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        row = cast(
            tuple[str] | None,
            conn.execute(
                "SELECT download_policy FROM games WHERE id=?", (game_id,)
            ).fetchone(),
        )
        if row is None:
            return None
        before = row[0] or ""
        after = change(before)
        if after is None or after == before:
            return before, before
        _ = conn.execute(
            "UPDATE games SET download_policy=? WHERE id=?", (after, game_id)
        )
        return before, after


def change_gallery_choice(
    game_id: int, value: str, *, expected: str | None = None
) -> tuple[str, str] | None:
    """Apply a choice or conditional undo under the same write lock as the read."""
    with closing(get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        row = cast(
            tuple[str] | None,
            conn.execute(
                "SELECT gallery_choice FROM games WHERE id=?", (game_id,)
            ).fetchone(),
        )
        if row is None:
            return None
        before = str(row[0] or "")
        if expected is not None and expected != before:
            return before, before
        if expected is None and not before and value == "{}":
            return before, before
        if before != value:
            _ = conn.execute(
                "UPDATE games SET gallery_choice=? WHERE id=?", (value, game_id)
            )
        return before, value


def change_game_tags(
    game_id: int,
    change: Callable[[dict[str, object]], Mapping[str, object] | None],
) -> tuple[dict[str, object], dict[str, object]] | None:
    """Run ``change`` on one game's raw tag columns in one write transaction.

    ``change`` gets the stored values (with the lock columns) and returns the
    tag columns to write, or None to write nothing. Returns the values before
    and after, or None when the game does not exist.
    """
    columns = ", ".join(
        (*TAG_STATE_COLUMNS, METADATA_LOCKED_COLUMN, LOCKED_FIELDS_COLUMN)
    )
    with closing(get_connection()) as conn, conn:
        conn.row_factory = sqlite3.Row
        _ = conn.execute("BEGIN IMMEDIATE")
        row = cast(
            sqlite3.Row | None,
            conn.execute(
                f"SELECT {columns} FROM games WHERE id = ?", (game_id,)
            ).fetchone(),
        )
        if row is None:
            return None
        before = {str(key): cast(object, row[key]) for key in row.keys()}
        updates = {
            key: value
            for key, value in (change(dict(before)) or {}).items()
            if key in TAG_STATE_COLUMNS
        }
        if updates:
            assignments = ", ".join(f"{key} = ?" for key in updates)
            _ = conn.execute(
                f"UPDATE games SET {assignments} WHERE id = ?",
                (*updates.values(), game_id),
            )
        return before, {**before, **updates}


def undo_field_change(before: FieldSnapshot, expected: FieldSnapshot) -> bool:
    """Compare and restore one action without reverting other fields or their origins."""
    from core.sources.evidence_storage import ORIGINS_TABLE

    with closing(get_connection()) as conn, conn:
        conn.row_factory = sqlite3.Row
        _ = conn.execute("BEGIN IMMEDIATE")
        gid = before.game_id
        row = cast(
            sqlite3.Row | None,
            conn.execute("SELECT * FROM games WHERE id = ?", (gid,)).fetchone(),
        )
        if row is None:
            return False
        game = {str(k): cast(object, row[k]) for k in row.keys()}
        fields = before.fields
        if field_snapshot(game, fields, connection=conn) != expected:
            return False
        values = dict(before.values)
        if before.baseline != expected.baseline:
            baseline = _decode_baseline_dict(game.get(BASELINE_COLUMN))
            for name in fields:
                _ = baseline.pop(name, None)
            baseline.update(before.baseline)
            values[BASELINE_COLUMN] = (
                json.dumps(baseline, ensure_ascii=False) if baseline else None
            )
        # Empty containers explicitly clear a choice on other devices too.
        if before.choices != expected.choices:
            choices = normalize_field_choices(game.get(FIELD_CHOICES_COLUMN))
            for name in fields:
                _ = choices.pop(name, None)
            choices.update(before.choices)
            values[FIELD_CHOICES_COLUMN] = json.dumps(choices)
        if before.personal != expected.personal:
            personal = set(normalize_personal_fields(game.get(PERSONAL_FIELDS_COLUMN)))
            values[PERSONAL_FIELDS_COLUMN] = json.dumps(
                sorted((personal - fields) | before.personal)
            )
        assignments = ", ".join(f"{key} = ?" for key in values)
        _ = conn.execute(
            f"UPDATE games SET {assignments} WHERE id = ?", (*values.values(), gid)
        )
        for name in expected.origins.keys() - before.origins.keys():
            _ = conn.execute(
                f"DELETE FROM {ORIGINS_TABLE} WHERE game_id = ? AND field = ?",
                (gid, name),
            )
        _ = record_field_origins(gid, before.origins, connection=conn)
        return True


def update_game(
    game_id: int,
    fields: Mapping[str, object],
    *,
    allow_launch_commands: bool = False,
    f95_post_links: Sequence[Mapping[str, object]] = (),
    expected_lc_thread_id: str = "",
    user_links: Sequence[Mapping[str, object]] | None = None,
    respect_locks: bool = False,
    snapshot_screenshots: Sequence[str] | None = None,
    kept_version_target: Mapping[str, object] | None = None,
    kept_target_out: list[LaunchTarget] | None = None,
    update_trial_action: Mapping[str, object] | None = None,
    default_part: str | None = None,
    target_update: tuple[int, Mapping[str, object]] | None = None,
) -> dict[str, object]:
    """Update arbitrary fields on a game row. `fields` is a dict of column->value.

    Returns the fields actually applied, including a `finished_version` the
    caller never sent when a move to `Completed` auto-filled it. When setting
    an F95 URL, any supplied first-post links belong to the new thread.
    An install passes `default_part` (see `encode_default_part`; "" clears it)
    and `target_update`, the fields of the launch target it replaced.
    """
    if not fields and user_links is None:
        return {}
    allowed = {
        "title",
        "steam_shortcut",
        "exe_path",
        "f95_url",
        "lc_url",
        "lc_mode",
        "version",
        "progress",
        "note_links",
        "developer",
        "cover_image_path",
        "tags",
        "tags_user_edited",
        "f95_tags",
        "user_f95_tags",
        "source_tags",
        "tag_policy",
        "tag_edits",
        "gallery_choice",
        TRACKING_POLICY_COLUMN,
        DOWNLOAD_POLICY_COLUMN,
        "rating",
        "rating_count",
        "rating_updated_at",
        "command_line_args",
        "rating_graphics",
        "rating_story",
        "rating_fappability",
        "rating_gameplay",
        "engine",
        "latest_version",
        "f95_latest_version",
        "f95_latest_at",
        "lc_latest_version",
        "lc_latest_at",
        "latest_site",
        "run_japanese_locale",
        "run_wayland",
        "display_server",
        "auto_inject_ce",
        "sandbox_enabled",
        "block_network",
        "gamemode",
        "mangohud",
        "gamescope",
        *gamescope.GAME_OVERRIDE_COLUMNS,
        "html_player",
        "custom_prefix",
        "proton_version",
        "save_path_override",
        "default_target_label",
        "default_launch_mode",
        "launch_mode",
        "ownership",
        "play_status",
        "finished_version",
        "completed_at",
        "skipped_version",
        "is_favorite",
        "last_installed_at",
        "thread_completed",
        *THREAD_STATE_COLUMNS,
        THREAD_STATES_AT_COLUMN,
        *THREAD_DETAIL_FIELDS,
        *MANUAL_DETAIL_FIELDS,
        "personal_bookmarks",
        METADATA_LOCKED_COLUMN,
        LOCKED_FIELDS_COLUMN,
        BASELINE_COLUMN,
        "primary_source",
        "ignored_sources",
        SOURCE_LISTINGS_COLUMN,
        FIELD_CHOICES_COLUMN,
        PERSONAL_FIELDS_COLUMN,
        MATCH_EXCLUDED_COLUMN,
        UPDATE_CHECKS_OFF_COLUMN,
        MATCH_REJECTIONS_COLUMN,
        "series",
        "series_order",
        "easyrpg_mode",
        "runner_scripts",
        "nwjs_version",
        *(LAUNCH_COMMAND_COLUMNS if allow_launch_commands else ()),
    }
    # Only allow known columns
    # `f95_tags` may be set back to NULL ("no baseline yet"), as an undo does,
    # `rating_count` back to NULL ("unknown"), `thread_details_baseline` back
    # to NULL ("never filled"), the thread states back to unknown, and the
    # listing choices back to "never chosen".
    safe_fields: dict[str, object] = {
        k: v
        for k, v in fields.items()
        if k in allowed
        and (
            v is not None
            or k == SOURCE_LISTINGS_COLUMN
            or k == FIELD_CHOICES_COLUMN
            or k == PERSONAL_FIELDS_COLUMN
            or k == "f95_tags"
            or k == "source_tags"
            or k == "tag_policy"
            or k == "tag_edits"
            or k == "gallery_choice"
            or k == TRACKING_POLICY_COLUMN
            or k == DOWNLOAD_POLICY_COLUMN
            or k == "rating_count"
            or k == BASELINE_COLUMN
            or k in THREAD_STATE_COLUMNS
            or k == THREAD_STATES_AT_COLUMN
        )
    }
    if not safe_fields and user_links is None:
        return {}

    if "rating_count" in safe_fields:
        safe_fields["rating_count"] = coerce_rating_count(safe_fields["rating_count"])
    elif "rating" in safe_fields:
        safe_fields["rating_count"] = None

    if "source_tags" in safe_fields:
        from core.source_tags import normalize_source_tags

        safe_fields["source_tags"] = normalize_source_tags(safe_fields["source_tags"])

    if "tag_policy" in safe_fields:
        from core.source_tags import encode_tag_policy, normalize_tag_policy

        # None restores "never written" (undo); anything else is a policy.
        raw_policy = safe_fields["tag_policy"]
        safe_fields["tag_policy"] = (
            encode_tag_policy(normalize_tag_policy(raw_policy))
            if raw_policy is not None and raw_policy != ""
            else ""
        )

    if "gallery_choice" in safe_fields:
        from core.gallery_choice import encode_gallery_choice, normalize_gallery_choice

        raw_gallery = safe_fields["gallery_choice"]
        safe_fields["gallery_choice"] = (
            encode_gallery_choice(normalize_gallery_choice(raw_gallery))
            if raw_gallery is not None and raw_gallery != ""
            else ""
        )

    if TRACKING_POLICY_COLUMN in safe_fields:
        # None restores "never written" (undo); anything else is a policy.
        raw_tracking = safe_fields[TRACKING_POLICY_COLUMN]
        safe_fields[TRACKING_POLICY_COLUMN] = (
            encode_tracking_policy(normalize_tracking_policy(raw_tracking))
            if raw_tracking is not None and raw_tracking != ""
            else ""
        )

    if DOWNLOAD_POLICY_COLUMN in safe_fields:
        # None restores "never written" (undo); anything else is a policy.
        raw_download = safe_fields[DOWNLOAD_POLICY_COLUMN]
        safe_fields[DOWNLOAD_POLICY_COLUMN] = (
            encode_download_policy(normalize_download_policy(raw_download))
            if raw_download is not None and raw_download != ""
            else ""
        )

    if "tag_edits" in safe_fields:
        from core.source_tags import encode_tag_edits, normalize_tag_edits

        raw_edits = safe_fields["tag_edits"]
        safe_fields["tag_edits"] = (
            encode_tag_edits(normalize_tag_edits(raw_edits))
            if raw_edits is not None and raw_edits != ""
            else ""
        )

    if "note_links" in safe_fields:
        safe_fields["note_links"] = json.dumps(
            normalize_note_links(safe_fields["note_links"])
        )

    raw_tags = safe_fields.get("tags")
    if isinstance(raw_tags, list):
        safe_fields["tags"] = ", ".join(
            str(tag) for tag in cast(list[object], raw_tags)
        )

    for bool_column in (
        "thread_completed",
        "tags_user_edited",
        "is_favorite",
        "steam_shortcut",
        "run_japanese_locale",
        "run_wayland",
        "auto_inject_ce",
        "sandbox_enabled",
        "block_network",
    ):
        if bool_column in safe_fields:
            safe_fields[bool_column] = _coerce_bool_int(safe_fields[bool_column])
    for state_column in THREAD_STATE_COLUMNS:
        if state_column in safe_fields:
            safe_fields[state_column] = coerce_thread_state(safe_fields[state_column])
    if THREAD_STATES_AT_COLUMN in safe_fields:
        safe_fields[THREAD_STATES_AT_COLUMN] = coerce_thread_states_at(
            safe_fields[THREAD_STATES_AT_COLUMN]
        )

    if "f95_url" in safe_fields:
        safe_fields["f95_url"] = normalize_thread_url(safe_fields["f95_url"])

    if "lc_url" in safe_fields:
        safe_fields["lc_url"] = lewdcorner.validated_thread_url(safe_fields["lc_url"])
    if "lc_mode" in safe_fields:
        safe_fields["lc_mode"] = lewdcorner.normalize_mode(safe_fields["lc_mode"])

    for field in THREAD_DETAIL_FIELDS:
        if field in safe_fields:
            safe_fields[field] = thread_detail_column_value(field, safe_fields[field])
    if any(field in safe_fields for field in MANUAL_DETAIL_FIELDS):
        safe_fields.update(validate_manual_fields(safe_fields))
    if "personal_bookmarks" in safe_fields:
        safe_fields["personal_bookmarks"] = json.dumps(
            validate_personal_bookmarks(safe_fields["personal_bookmarks"]),
            ensure_ascii=False,
        )
    if METADATA_LOCKED_COLUMN in safe_fields:
        safe_fields[METADATA_LOCKED_COLUMN] = int(
            validate_metadata_locked(safe_fields[METADATA_LOCKED_COLUMN])
        )
    if LOCKED_FIELDS_COLUMN in safe_fields:
        safe_fields[LOCKED_FIELDS_COLUMN] = encode_locked_fields(
            validate_locked_fields(safe_fields[LOCKED_FIELDS_COLUMN])
        )
    if BASELINE_COLUMN in safe_fields:
        safe_fields[BASELINE_COLUMN] = normalize_baseline(safe_fields[BASELINE_COLUMN])
    if "primary_source" in safe_fields:
        safe_fields["primary_source"] = normalize_primary_source(
            safe_fields["primary_source"]
        )
    if "ignored_sources" in safe_fields:
        safe_fields["ignored_sources"] = json.dumps(
            normalize_ignored_sources(safe_fields["ignored_sources"])
        )
    if SOURCE_LISTINGS_COLUMN in safe_fields:
        # None restores "never chosen" (undo); anything else is a choice.
        safe_fields[SOURCE_LISTINGS_COLUMN] = (
            json.dumps(normalize_source_listings(safe_fields[SOURCE_LISTINGS_COLUMN]))
            if safe_fields[SOURCE_LISTINGS_COLUMN] is not None
            else ""
        )
    if FIELD_CHOICES_COLUMN in safe_fields:
        # None restores "never chosen" (undo); anything else is a choice.
        safe_fields[FIELD_CHOICES_COLUMN] = (
            json.dumps(normalize_field_choices(safe_fields[FIELD_CHOICES_COLUMN]))
            if safe_fields[FIELD_CHOICES_COLUMN] is not None
            else ""
        )
    if PERSONAL_FIELDS_COLUMN in safe_fields:
        safe_fields[PERSONAL_FIELDS_COLUMN] = (
            json.dumps(normalize_personal_fields(safe_fields[PERSONAL_FIELDS_COLUMN]))
            if safe_fields[PERSONAL_FIELDS_COLUMN] is not None
            else ""
        )
    if MATCH_REJECTIONS_COLUMN in safe_fields:
        safe_fields[MATCH_REJECTIONS_COLUMN] = json.dumps(
            normalize_match_rejections(safe_fields[MATCH_REJECTIONS_COLUMN])
        )
    if MATCH_EXCLUDED_COLUMN in safe_fields:
        safe_fields[MATCH_EXCLUDED_COLUMN] = _coerce_bool_int(
            safe_fields[MATCH_EXCLUDED_COLUMN]
        )
    if UPDATE_CHECKS_OFF_COLUMN in safe_fields:
        safe_fields[UPDATE_CHECKS_OFF_COLUMN] = _coerce_bool_int(
            safe_fields[UPDATE_CHECKS_OFF_COLUMN]
        )

    if "ownership" in safe_fields:
        parsed_ownership = parse_ownership(safe_fields["ownership"])
        if parsed_ownership:
            safe_fields["ownership"] = parsed_ownership
        else:
            _ = safe_fields.pop("ownership")
            if not safe_fields and user_links is None:
                return {}

    if "play_status" in safe_fields:
        safe_fields["play_status"] = normalize_play_status(safe_fields["play_status"])
    for command_column in ("pre_launch_command", "post_exit_command"):
        if command_column in safe_fields:
            safe_fields[command_column] = normalize_command(safe_fields[command_column])
    if "launch_commands_review" in safe_fields:
        safe_fields["launch_commands_review"] = _coerce_bool_int(
            safe_fields["launch_commands_review"]
        )
    if "easyrpg_mode" in safe_fields:
        safe_fields["easyrpg_mode"] = normalize_easyrpg_mode(
            safe_fields["easyrpg_mode"]
        )
    if "runner_scripts" in safe_fields:
        safe_fields["runner_scripts"] = runner_scripts.normalize_scripts(
            safe_fields["runner_scripts"]
        )
    if "nwjs_version" in safe_fields:
        nwjs_version = nwjs_versions.normalize_version(safe_fields["nwjs_version"])
        if nwjs_version is None:
            raise ValueError(msg("game.message.nw_js_version_not_version_number"))
        safe_fields["nwjs_version"] = nwjs_version
    if "series" in safe_fields:
        safe_fields["series"] = normalize_series_name(safe_fields["series"])
    if "series_order" in safe_fields:
        safe_fields["series_order"] = normalize_series_order(
            safe_fields["series_order"]
        )
    if "finished_version" in safe_fields:
        safe_fields["finished_version"] = str(safe_fields["finished_version"]).strip()
    if "completed_at" in safe_fields:
        completed_at = str(safe_fields["completed_at"]).strip()
        if completed_at and play_history.moment(completed_at) is None:
            raise ValueError(msg("game.message.completion_date_not_valid_date"))
        safe_fields["completed_at"] = completed_at
    if "default_target_label" in safe_fields:
        safe_fields["default_target_label"] = str(
            safe_fields["default_target_label"]
        ).strip()
    for tool in ("gamemode", "mangohud", "gamescope"):
        if tool in safe_fields:
            safe_fields[tool] = normalize_tool_override(safe_fields[tool])
    for column in gamescope.GAME_OVERRIDE_COLUMNS:
        if column in safe_fields:
            safe_fields[column] = gamescope.normalize_game_field(
                column, safe_fields[column]
            )
    if "html_player" in safe_fields:
        safe_fields["html_player"] = normalize_html_player(safe_fields["html_player"])
    if "display_server" in safe_fields:
        safe_fields["display_server"] = display_server.normalize_game_value(
            safe_fields["display_server"]
        )
    if "launch_mode" in safe_fields:
        safe_fields["launch_mode"] = normalize_launch_mode(safe_fields["launch_mode"])
    if "default_launch_mode" in safe_fields:
        safe_fields["default_launch_mode"] = validate_target_launch_mode(
            safe_fields["default_launch_mode"]
        )
    if "exe_path" in safe_fields and not str(safe_fields["exe_path"]).strip():
        # Without files there is no default target that could have its own mode.
        safe_fields["default_launch_mode"] = ""
    if "latest_site" in safe_fields:
        safe_fields["latest_site"] = lewdcorner.normalize_latest_site(
            safe_fields["latest_site"]
        )

    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        _ = conn.execute("BEGIN IMMEDIATE")
        if respect_locks or snapshot_screenshots:
            lock_row = cast(
                sqlite3.Row | None,
                conn.execute(
                    f"SELECT {METADATA_LOCKED_COLUMN}, {LOCKED_FIELDS_COLUMN}, {BASELINE_COLUMN} FROM games WHERE id = ?",
                    (game_id,),
                ).fetchone(),
            )
            if lock_row is not None:
                lock_map: dict[str, object] = {
                    METADATA_LOCKED_COLUMN: cast(
                        object, lock_row[METADATA_LOCKED_COLUMN]
                    ),
                    LOCKED_FIELDS_COLUMN: cast(object, lock_row[LOCKED_FIELDS_COLUMN]),
                }
                if (
                    snapshot_screenshots
                    and "screenshots" not in safe_fields
                    and not is_field_locked(lock_map, "screenshots")
                    and is_field_locked({**lock_map, **safe_fields}, "screenshots")
                ):
                    safe_fields["screenshots"] = json.dumps(
                        snapshot_screenshots, ensure_ascii=False
                    )
                if respect_locks and BASELINE_COLUMN in safe_fields:
                    safe_fields[BASELINE_COLUMN] = _restore_unlocked_baseline(
                        safe_fields[BASELINE_COLUMN],
                        cast(object, lock_row[BASELINE_COLUMN]),
                        lock_map,
                    )
                for key in list(safe_fields):
                    if respect_locks and is_field_locked(lock_map, key):
                        _ = safe_fields.pop(key, None)
                if not safe_fields and user_links is None:
                    conn.rollback()
                    return {}
        if expected_lc_thread_id:
            row = cast(
                tuple[object] | None,
                conn.execute(
                    "SELECT lc_url FROM games WHERE id = ?", (game_id,)
                ).fetchone(),
            )
            if (
                row is None
                or lewdcorner.extract_thread_id(row[0]) != expected_lc_thread_id
            ):
                return {}
        refresh_winner = False
        if safe_fields.get("series"):
            safe_fields["series"] = _existing_series_spelling(
                cursor, str(safe_fields["series"]), exclude_ids=(game_id,)
            )
        if "lc_url" in safe_fields:
            lc_url = str(safe_fields["lc_url"])
            if lc_url and _find_lc_game_row(conn, lc_url, game_id):
                raise sqlite3.IntegrityError(
                    msg(
                        "library.message.lewdcorner_thread_already_in_library",
                        address=lc_url,
                    )
                )
            row = cast(
                sqlite3.Row | None,
                conn.execute(
                    f"SELECT lc_url, screenshots, f95_url, {METADATA_LOCKED_COLUMN}, {LOCKED_FIELDS_COLUMN} FROM games WHERE id = ?",
                    (game_id,),
                ).fetchone(),
            )
            old_id = lewdcorner.extract_thread_id(cast(object, row[0])) if row else ""
            new_id = lewdcorner.extract_thread_id(lc_url)
            lc_lock_row: dict[str, object] = {
                METADATA_LOCKED_COLUMN: safe_fields.get(
                    METADATA_LOCKED_COLUMN,
                    cast(object, row[METADATA_LOCKED_COLUMN]) if row else 0,
                ),
                LOCKED_FIELDS_COLUMN: safe_fields.get(
                    LOCKED_FIELDS_COLUMN,
                    cast(object, row[LOCKED_FIELDS_COLUMN]) if row else "[]",
                ),
            }
            if old_id != new_id or "lc_mode" in safe_fields:
                safe_fields["lc_mode"] = lewdcorner.mode_for_write(
                    lc_url, safe_fields.get("lc_mode") == "off"
                )
            if old_id and old_id != new_id:
                safe_fields["lc_dismissed"] = old_id
                safe_fields["lc_latest_version"] = ""
                safe_fields["lc_latest_at"] = ""
                safe_fields["lc_thread_completed"] = None
                safe_fields["lc_thread_completed_at"] = None
                refresh_winner = True
                if not new_id:
                    _ = conn.execute(
                        "DELETE FROM game_source_state WHERE game_id = ? AND source = 'lc' AND external_id = ?",
                        (game_id, old_id),
                    )
                # Without an F95 thread the states came from the old LC thread.
                f95_after = safe_fields.get("f95_url", row[2] if row else "")
                if not str(f95_after or "").strip():
                    _reset_thread_states(safe_fields)
                    # The Finished flag came from the old LC thread too.
                    if "thread_completed" not in safe_fields:
                        safe_fields["thread_completed"] = 0
                # LC screenshots show the old thread; F95 and other ones stay.
                if (
                    row is not None
                    and "screenshots" not in safe_fields
                    and not is_field_locked(lc_lock_row, "screenshots")
                ):
                    stored = _decode_game_screenshots(cast(object, row[1]))
                    kept = [url for url in stored if not lewdcorner.hosts_url(url)]
                    if kept != stored:
                        safe_fields["screenshots"] = json.dumps(kept)
        elif "lc_mode" in safe_fields:
            # An explicit choice is always stored as "on"/"off" (or "" without
            # a thread), so wLib 1.1.0 reads the same LC use whatever its switch.
            lc_row = cast(
                tuple[object] | None,
                conn.execute(
                    "SELECT lc_url FROM games WHERE id = ?", (game_id,)
                ).fetchone(),
            )
            safe_fields["lc_mode"] = lewdcorner.mode_for_write(
                str(lc_row[0] or "") if lc_row else "",
                safe_fields["lc_mode"] == "off",
            )

        updated_url = safe_fields.get("f95_url")
        if updated_url and find_matching_game_row(
            cursor,
            str(updated_url),
            exclude_id=game_id,
        ):
            raise sqlite3.IntegrityError(msg("internal.database.duplicate_f95_url"))

        if "f95_url" in safe_fields:
            _ = cursor.execute(
                f"SELECT f95_url, {METADATA_LOCKED_COLUMN}, {LOCKED_FIELDS_COLUMN}, {BASELINE_COLUMN} FROM games WHERE id = ?",
                (game_id,),
            )
            stored_url_row = cast(sqlite3.Row | None, cursor.fetchone())
            stored_url = (
                str(stored_url_row[0] or "") if stored_url_row is not None else ""
            )
            f95_lock_row: dict[str, object] = {
                METADATA_LOCKED_COLUMN: safe_fields.get(
                    METADATA_LOCKED_COLUMN,
                    cast(object, stored_url_row[METADATA_LOCKED_COLUMN])
                    if stored_url_row is not None
                    else 0,
                ),
                LOCKED_FIELDS_COLUMN: safe_fields.get(
                    LOCKED_FIELDS_COLUMN,
                    cast(object, stored_url_row[LOCKED_FIELDS_COLUMN])
                    if stored_url_row is not None
                    else "[]",
                ),
            }
            # The stored thread metadata, latest/skipped versions, completion
            # flag, and screenshots describe the old thread, not a new one.
            # Keep them when the URL is only an equivalent variant of the
            # same thread (slug, page, query, or fragment).
            if normalize_thread_url(stored_url) and not thread_urls_match(
                stored_url, safe_fields["f95_url"]
            ):
                safe_fields["latest_version"] = ""
                safe_fields["f95_latest_version"] = ""
                safe_fields["f95_latest_at"] = ""
                safe_fields[F95_FULL_VERSION_COLUMN] = None
                safe_fields["latest_site"] = ""
                refresh_winner = True
                safe_fields["skipped_version"] = ""
                safe_fields["thread_main_post_last_edit_at"] = None
                safe_fields["thread_main_post_checked_at"] = None
                safe_fields["thread_completed"] = 0
                _reset_thread_states(safe_fields, force=True)
                if not normalize_thread_url(safe_fields["f95_url"]):
                    old_f95_id = extract_thread_id(stored_url)
                    if old_f95_id:
                        _ = conn.execute(
                            "DELETE FROM game_source_state WHERE game_id = ? AND source = 'f95' AND external_id = ?",
                            (game_id, old_f95_id),
                        )
                if "screenshots" not in safe_fields and not is_field_locked(
                    f95_lock_row, "screenshots"
                ):
                    safe_fields["screenshots"] = "[]"
                # The old thread's details too; the catalog fills the new ones.
                for field in THREAD_DETAIL_FIELDS:
                    if field not in safe_fields and not is_field_locked(
                        f95_lock_row, field
                    ):
                        safe_fields[field] = thread_detail_column_value(field, "")
                if BASELINE_COLUMN not in safe_fields:
                    existing_base = _decode_baseline_dict(
                        cast(object, stored_url_row[BASELINE_COLUMN])
                        if stored_url_row is not None
                        else None
                    )
                    kept_base = {
                        key: val
                        for key, val in existing_base.items()
                        if is_field_locked(f95_lock_row, key)
                    }
                    safe_fields[BASELINE_COLUMN] = (
                        json.dumps(kept_base, ensure_ascii=False) if kept_base else None
                    )
                # Store links read from the old thread's first post.
                _ = conn.execute(
                    "DELETE FROM game_links WHERE game_id = ? AND origin = 'f95_post'",
                    (game_id,),
                )
            elif not normalize_thread_url(stored_url) and normalize_thread_url(
                safe_fields["f95_url"]
            ):
                # A first F95 thread decides from now on; the stored states
                # came from LC.
                _reset_thread_states(safe_fields)

        if refresh_winner:
            stored = cast(
                sqlite3.Row | None,
                conn.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone(),
            )
            if stored:
                game = {str(key): cast(object, stored[key]) for key in stored.keys()}
                latest, site = _latest_for_game({**game, **safe_fields})
                if refresh_winner or site or game.get("latest_site"):
                    safe_fields["latest_version"], safe_fields["latest_site"] = (
                        latest,
                        site,
                    )

        if "version" in safe_fields:
            _ = cursor.execute("SELECT version FROM games WHERE id = ?", (game_id,))
            stored_version = cast(sqlite3.Row | None, cursor.fetchone())
            if stored_version is not None and normalize_version(
                safe_fields["version"]
            ) != normalize_version(cast(object, stored_version[0])):
                safe_fields["skipped_version"] = ""

        if (
            safe_fields.get("play_status") == COMPLETED_PLAY_STATUS
            or "finished_version" in safe_fields
        ):
            _ = cursor.execute(
                "SELECT play_status, version, finished_version FROM games WHERE id = ?",
                (game_id,),
            )
            stored = cast(sqlite3.Row | None, cursor.fetchone())
            completed_now = (
                stored is not None
                and safe_fields.get("play_status") == COMPLETED_PLAY_STATUS
                and stored["play_status"] != COMPLETED_PLAY_STATUS
            )
            if "completed_at" not in safe_fields:
                if completed_now:
                    safe_fields["completed_at"] = local_now_iso()
                elif (
                    stored is not None
                    and safe_fields.get("finished_version") == ""
                    and str(stored["finished_version"] or "").strip()
                ):
                    # An emptied finished version means "not finished".
                    safe_fields["completed_at"] = ""
            if (
                stored is not None
                and completed_now
                and "finished_version" not in safe_fields
            ):
                # An explicitly sent version wins even when it is empty: the
                # finished version must match the installed version this call
                # stores, not the one it replaced.
                if "version" in safe_fields:
                    finished_version = str(safe_fields.get("version") or "").strip()
                else:
                    finished_version = str(stored["version"] or "").strip()
                safe_fields["finished_version"] = finished_version

        if "exe_path" in safe_fields and "ownership" not in safe_fields:
            row = cast(
                sqlite3.Row | None,
                conn.execute(
                    "SELECT ownership, exe_path FROM games WHERE id = ?",
                    (game_id,),
                ).fetchone(),
            )
            if row is not None:
                previous = parse_ownership(cast(object, row["ownership"]))
                was_installed = is_installed_path(cast(object, row["exe_path"]))
                now_installed = is_installed_path(safe_fields["exe_path"])
                # First setup completes a wish. Clearing a legacy path must
                # materialize its inferred ownership before losing the path.
                if (not previous and was_installed != now_installed) or (
                    previous == OWNERSHIP_WISHLIST
                    and not was_installed
                    and now_installed
                ):
                    safe_fields["ownership"] = OWNERSHIP_OWNED

        from core.sources.state import version_identities

        sources_change = user_links is not None or bool(
            _CHECK_SOURCE_COLUMNS & safe_fields.keys()
        )
        sources_before = (
            version_identities(game_id, connection=conn)
            if sources_change
            else frozenset[tuple[str, str]]()
        )
        kept_launch_mode = ""
        if kept_version_target is not None:
            # The kept version is the old default: its own mode goes with it.
            mode_row = cast(
                sqlite3.Row | None,
                conn.execute(
                    "SELECT default_launch_mode FROM games WHERE id = ?", (game_id,)
                ).fetchone(),
            )
            if mode_row is not None:
                kept_launch_mode = normalize_target_launch_mode(
                    cast(object, mode_row["default_launch_mode"])
                )
        prev_exe_for_trial = ""
        existing_targets_for_trial: list[LaunchTarget] = []
        trial_mode = ""
        trial_follow_root = ""
        if update_trial_action is not None:
            trial_mode = str(update_trial_action.get("mode") or "").strip()
            if trial_mode not in {"clear", "follow"}:
                raise ValueError(
                    msg("internal.database.invalid_update_trial_action_mode")
                )
            if trial_mode == "follow":
                trial_follow_root = _normalize_launch_target_optional_text(
                    update_trial_action.get("trial_root", ""),
                    msg("internal.database.trial_folder"),
                )
                prev_row = cast(
                    sqlite3.Row | None,
                    conn.execute(
                        "SELECT exe_path FROM games WHERE id = ?", (game_id,)
                    ).fetchone(),
                )
                if prev_row is not None:
                    prev_exe_for_trial = str(cast(object, prev_row["exe_path"]) or "")
                existing_targets_for_trial = _list_launch_targets_for_games(
                    conn, [game_id]
                ).get(game_id, [])

        # When only the links change, the row stays as it is.
        set_clause = ", ".join([f"{k} = ?" for k in safe_fields.keys()]) or "id = id"
        values: tuple[object, ...] = tuple(safe_fields.values()) + (game_id,)
        _ = cursor.execute(f"UPDATE games SET {set_clause} WHERE id = ?", values)
        updated_rows = cursor.rowcount
        if updated_rows and default_part is not None:
            _ = conn.execute(
                "UPDATE games SET default_part = ? WHERE id = ?",
                (default_part, game_id),
            )
        elif updated_rows and str(safe_fields.get("exe_path") or "").strip():
            _name_pending_default_part(conn, game_id)
        if updated_rows and target_update is not None:
            _ = _update_launch_target_row(
                conn, target_update[0], _checked_launch_target_fields(target_update[1])
            )
        if cursor.rowcount and safe_fields.get("f95_url") and f95_post_links:
            replace_game_links(game_id, "f95_post", f95_post_links, connection=conn)
        if cursor.rowcount:
            if user_links is not None:
                replace_game_links(
                    game_id, "user", user_links, connection=conn, replace_all=True
                )
            if LEGACY_STATE_COLUMNS & safe_fields.keys():
                _ = _reconcile_source_state([game_id], conn)
            if (
                "lc_mode" in safe_fields
                or "ignored_sources" in safe_fields
                or SOURCE_LISTINGS_COLUMN in safe_fields
                or user_links is not None
            ):
                # A source turned on or off, or a link added or removed, can
                # change which source gives the latest version.
                from core.sources.state import resolve_latest

                safe_fields.update(
                    resolve_latest(game_id, connection=conn, lc_choice_changed=True)
                )
            if (
                sources_change
                and version_identities(game_id, connection=conn) - sources_before
            ):
                # No check has read the new source: the old times do not count.
                never_checked = {
                    UPDATE_CHECKED_AT_COLUMN: "",
                    UPDATE_CHECK_FAILED_AT_COLUMN: "",
                }
                _ = conn.execute(
                    f"UPDATE games SET {UPDATE_CHECKED_AT_COLUMN} = '', "
                    + f"{UPDATE_CHECK_FAILED_AT_COLUMN} = '' WHERE id = ?",
                    (game_id,),
                )
                safe_fields.update(never_checked)
            if trial_mode == "clear":
                _ = conn.execute(
                    "UPDATE game_launch_targets SET trial_root = '', trial_seconds = 0 "
                    + "WHERE game_id = ? AND (trial_root != '' OR trial_seconds != 0)",
                    (game_id,),
                )
            elif trial_mode == "follow":
                open_trial_target = find_open_update_trial_target(
                    prev_exe_for_trial, existing_targets_for_trial
                )
                if open_trial_target is not None and trial_follow_root:
                    _ = conn.execute(
                        "UPDATE game_launch_targets SET trial_root = '', trial_seconds = 0 "
                        + "WHERE game_id = ? AND id != ? AND (trial_root != '' OR trial_seconds != 0)",
                        (game_id, open_trial_target["id"]),
                    )
                    _ = conn.execute(
                        "UPDATE game_launch_targets SET trial_root = ?, trial_seconds = 0 "
                        + "WHERE id = ? AND game_id = ?",
                        (trial_follow_root, open_trial_target["id"], game_id),
                    )
                else:
                    _ = conn.execute(
                        "UPDATE game_launch_targets SET trial_root = '', trial_seconds = 0 "
                        + "WHERE game_id = ? AND (trial_root != '' OR trial_seconds != 0)",
                        (game_id,),
                    )
            if kept_version_target is not None:
                created_target = _insert_game_launch_target(
                    conn,
                    game_id,
                    kept_version_target.get("label"),
                    kept_version_target.get("exe_path"),
                    version=kept_version_target.get("version", ""),
                    install_root=kept_version_target.get("install_root", ""),
                    version_kind=kept_version_target.get("version_kind", "kept"),
                    trial_root=kept_version_target.get("trial_root", ""),
                    trial_seconds=kept_version_target.get("trial_seconds", 0),
                    launch_mode=kept_launch_mode,
                )
                if kept_target_out is not None:
                    kept_target_out.append(created_target)
            if (
                safe_fields.get("f95_url") or safe_fields.get("lc_url")
            ) and play_history.give_back(cursor, [game_id]):
                given = cast(
                    sqlite3.Row,
                    conn.execute(
                        f"SELECT {', '.join(PLAY_TOTAL_FIELDS)}, completed_at FROM games WHERE id = ?",
                        (game_id,),
                    ).fetchone(),
                )
                safe_fields.update(dict(given))
        conn.commit()
    # Callers see the same shapes as get_all_games: lists, no merge state.
    _ = safe_fields.pop(BASELINE_COLUMN, None)
    for field in LIST_FIELDS:
        if field in safe_fields:
            safe_fields[field] = normalize_detail(field, safe_fields[field])
    if "ignored_sources" in safe_fields:
        safe_fields["ignored_sources"] = normalize_ignored_sources(
            safe_fields["ignored_sources"]
        )
    if SOURCE_LISTINGS_COLUMN in safe_fields:
        stored = safe_fields[SOURCE_LISTINGS_COLUMN]
        safe_fields[SOURCE_LISTINGS_COLUMN] = (
            normalize_source_listings(stored)
            if source_listings_chosen(stored)
            else None
        )
    if FIELD_CHOICES_COLUMN in safe_fields:
        stored = safe_fields[FIELD_CHOICES_COLUMN]
        safe_fields[FIELD_CHOICES_COLUMN] = (
            normalize_field_choices(stored) if field_choices_written(stored) else None
        )
    if PERSONAL_FIELDS_COLUMN in safe_fields:
        stored = safe_fields[PERSONAL_FIELDS_COLUMN]
        safe_fields[PERSONAL_FIELDS_COLUMN] = (
            normalize_personal_fields(stored)
            if personal_fields_written(stored)
            else None
        )
    if MATCH_REJECTIONS_COLUMN in safe_fields:
        safe_fields[MATCH_REJECTIONS_COLUMN] = normalize_match_rejections(
            safe_fields[MATCH_REJECTIONS_COLUMN]
        )
    if MATCH_EXCLUDED_COLUMN in safe_fields:
        safe_fields[MATCH_EXCLUDED_COLUMN] = bool(safe_fields[MATCH_EXCLUDED_COLUMN])
    if UPDATE_CHECKS_OFF_COLUMN in safe_fields:
        safe_fields[UPDATE_CHECKS_OFF_COLUMN] = bool(
            safe_fields[UPDATE_CHECKS_OFF_COLUMN]
        )
    if LOCKED_FIELDS_COLUMN in safe_fields:
        safe_fields[LOCKED_FIELDS_COLUMN] = normalize_locked_fields(
            safe_fields[LOCKED_FIELDS_COLUMN]
        )
    return safe_fields


# The columns that decide which sources an update check reads.
_CHECK_SOURCE_COLUMNS = frozenset(
    {"f95_url", "lc_url", "lc_mode", "ignored_sources", SOURCE_LISTINGS_COLUMN}
)

# Every column `update_game()` clears when a game's F95 or LC thread changes.
THREAD_RESET_COLUMNS: tuple[str, ...] = (
    "lc_mode",
    "lc_dismissed",
    "lc_latest_version",
    "lc_latest_at",
    "lc_thread_completed",
    "lc_thread_completed_at",
    "latest_version",
    "f95_latest_version",
    "f95_latest_at",
    F95_FULL_VERSION_COLUMN,
    "latest_site",
    "skipped_version",
    "thread_main_post_last_edit_at",
    "thread_main_post_checked_at",
    UPDATE_CHECKED_AT_COLUMN,
    UPDATE_CHECK_FAILED_AT_COLUMN,
    "thread_completed",
    *THREAD_STATE_COLUMNS,
    THREAD_STATES_AT_COLUMN,
    "screenshots",
    *THREAD_DETAIL_FIELDS,
    BASELINE_COLUMN,
)


def snapshot_thread_reset_state(
    game_id: int,
) -> tuple[dict[str, object], list[StoreLink]] | None:
    """Copy the raw column values `update_game()` resets and `f95_post` links."""
    cols_sql = ", ".join(THREAD_RESET_COLUMNS)
    with closing(get_connection()) as conn:
        row = cast(
            tuple[object, ...] | None,
            conn.execute(
                f"SELECT {cols_sql} FROM games WHERE id = ?",
                (game_id,),
            ).fetchone(),
        )
        if row is None:
            return None
        columns = dict(zip(THREAD_RESET_COLUMNS, row, strict=True))
        link_rows = cast(
            list[tuple[str, str, str]],
            conn.execute(
                "SELECT source, external_id, url FROM game_links "
                + "WHERE game_id = ? AND origin = 'f95_post' ORDER BY id",
                (game_id,),
            ).fetchall(),
        )
    f95_post_links: list[StoreLink] = [
        {"source": source, "id": identity, "url": url}
        for source, identity, url in link_rows
    ]
    return columns, f95_post_links


def restore_thread_reset_state(
    game_id: int,
    columns: Mapping[str, object],
    f95_post_links: Sequence[Mapping[str, object]],
) -> bool:
    """Restore raw thread-reset column values and `f95_post` links after URL restore.

    Descriptive columns currently protected by a metadata lock keep their
    stored values and baseline entries rather than being overwritten by the
    pre-migration snapshot.
    """
    allowed = [col for col in THREAD_RESET_COLUMNS if col in columns]
    if not allowed:
        return False
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        _ = conn.execute("BEGIN IMMEDIATE")
        current_row = cast(
            sqlite3.Row | None,
            conn.execute(
                f"SELECT {METADATA_LOCKED_COLUMN}, {LOCKED_FIELDS_COLUMN}, {BASELINE_COLUMN} "
                + "FROM games WHERE id = ?",
                (game_id,),
            ).fetchone(),
        )
        if current_row is None:
            conn.rollback()
            return False
        lock_map: dict[str, object] = {
            METADATA_LOCKED_COLUMN: cast(object, current_row[METADATA_LOCKED_COLUMN]),
            LOCKED_FIELDS_COLUMN: cast(object, current_row[LOCKED_FIELDS_COLUMN]),
        }
        to_write: dict[str, object] = {}
        for col in allowed:
            if col == BASELINE_COLUMN:
                to_write[BASELINE_COLUMN] = _restore_unlocked_baseline(
                    columns.get(BASELINE_COLUMN),
                    cast(object, current_row[BASELINE_COLUMN]),
                    lock_map,
                )
                continue
            if is_field_locked(lock_map, col):
                continue
            to_write[col] = columns[col]
        if to_write:
            set_clause = ", ".join(f"{col} = ?" for col in to_write)
            values = tuple(to_write.values()) + (game_id,)
            cursor = conn.execute(f"UPDATE games SET {set_clause} WHERE id = ?", values)
            if not cursor.rowcount:
                conn.rollback()
                return False
        replace_game_links(
            game_id, "f95_post", f95_post_links, connection=conn, replace_all=False
        )
        _ = _reconcile_source_state([game_id], conn)
        conn.commit()
    return True


def update_playtime(game_id: int, delta_seconds: int) -> None:
    clamped_delta = max(0, int(delta_seconds))

    with closing(get_connection()) as conn:
        cursor = conn.cursor()
        now_iso = local_now_iso()
        _ = cursor.execute(
            "UPDATE games SET playtime_seconds = COALESCE(playtime_seconds, 0) + ?, last_played = ? WHERE id = ?",
            (clamped_delta, now_iso, game_id),
        )
        conn.commit()


def start_play_session(game_id: int, version: str) -> int:
    with closing(get_connection()) as conn:
        cursor = conn.execute(
            "INSERT INTO play_sessions (game_id, version, started_at) VALUES (?, ?, ?)",
            (game_id, version, local_now_iso()),
        )
        session_id = int(str(cursor.lastrowid))
        conn.commit()
        return session_id


PLAYED_THRESHOLD_SECONDS = 300


def record_play_tick(
    game_id: int,
    session_id: int,
    delta: int,
    is_final: bool,
    *,
    update_last_played: bool = True,
) -> str:
    clamped_delta = max(0, int(delta))
    with closing(get_connection()) as conn, conn:
        conn.row_factory = sqlite3.Row
        # Lock before reading so concurrent ticks cannot race the final tick.
        _ = conn.execute("BEGIN IMMEDIATE")
        session = cast(
            sqlite3.Row | None,
            conn.execute(
                "SELECT version, ended_at FROM play_sessions WHERE id = ? AND game_id = ?",
                (session_id, game_id),
            ).fetchone(),
        )
        if session is None:
            # A sync pull or backup import replaced the journal mid-play; keep
            # counting playtime so the rest of the run is not lost.
            _ = conn.execute(
                "UPDATE games SET playtime_seconds = COALESCE(playtime_seconds, 0) + ?, last_played = ? WHERE id = ?",
                (clamped_delta, local_now_iso(), game_id),
            )
        elif session["ended_at"] is None or not is_final:
            now = local_now_iso()
            _ = conn.execute(
                "UPDATE games SET playtime_seconds = COALESCE(playtime_seconds, 0) + ?, last_played = ? WHERE id = ?",
                (clamped_delta, now, game_id),
            )
            # A periodic tick can land after the final tick when the app shuts
            # down mid-tick: its interval was never recorded, so keep it while
            # leaving the session's original end time untouched.
            _ = conn.execute(
                "UPDATE play_sessions SET duration_seconds = duration_seconds + ?, ended_at = COALESCE(ended_at, ?) WHERE id = ?",
                (clamped_delta, now if is_final else None, session_id),
            )
            version = normalize_version(cast(object, session["version"]))
            if update_last_played and version:
                rows = cast(
                    list[sqlite3.Row],
                    conn.execute(
                        "SELECT version, duration_seconds FROM play_sessions WHERE game_id = ?",
                        (game_id,),
                    ).fetchall(),
                )
                duration = sum(
                    int(str(cast(object, row["duration_seconds"])))
                    for row in rows
                    if normalize_version(cast(object, row["version"])) == version
                )
                if duration >= PLAYED_THRESHOLD_SECONDS:
                    _ = conn.execute(
                        "UPDATE games SET last_played_version = ? WHERE id = ?",
                        (session["version"], game_id),
                    )
        row = cast(
            sqlite3.Row | None,
            conn.execute(
                "SELECT last_played_version FROM games WHERE id = ?", (game_id,)
            ).fetchone(),
        )
        return str(row[0] or "") if row else ""


def record_update_trial_tick(
    game_id: int,
    launched_exe: object,
    delta: int,
) -> UpdateTrial | None:
    """Add `delta` seconds to the game's open trial when `launched_exe` is inside `trial_root`.

    Returns the open UpdateTrial payload only when this call crosses
    `PLAYED_THRESHOLD_SECONDS`, otherwise None.
    """
    clamped_delta = max(0, int(delta))
    if clamped_delta <= 0:
        return None
    raw_launched = str(launched_exe or "").strip()
    if not raw_launched or "://" in raw_launched:
        return None
    with closing(get_connection()) as conn, conn:
        conn.row_factory = sqlite3.Row
        _ = conn.execute("BEGIN IMMEDIATE")
        game_row = cast(
            sqlite3.Row | None,
            conn.execute(
                "SELECT version, exe_path, default_part FROM games WHERE id = ?",
                (game_id,),
            ).fetchone(),
        )
        if game_row is None:
            return None
        targets = _list_launch_targets_for_games(conn, [game_id]).get(game_id, [])
        open_target = find_open_update_trial_target(
            cast(object, game_row["exe_path"]), targets
        )
        if open_target is None:
            return None
        if not _path_inside_root(raw_launched, open_target["trial_root"]):
            return None
        before = open_target["trial_seconds"]
        after = before + clamped_delta
        _ = conn.execute(
            "UPDATE game_launch_targets SET trial_seconds = trial_seconds + ? WHERE id = ? AND game_id = ?",
            (clamped_delta, open_target["id"], game_id),
        )
        if before < PLAYED_THRESHOLD_SECONDS <= after:
            return {
                "target_id": open_target["id"],
                "version": default_target_version(dict(game_row)),
                "old_version": str(open_target["version"] or "").strip(),
                "old_label": str(open_target["label"] or "").strip(),
            }
        return None


def get_open_update_trial(game_id: int) -> UpdateTrial | None:
    """The game's open update-trial question, read from the current rows."""
    game = get_game(game_id)
    if game is None:
        return None
    return build_update_trial(
        default_target_version(game),
        game.get("exe_path"),
        list_game_launch_targets(game_id),
    )


def close_update_trial(game_id: int, target_id: int) -> LaunchTarget | None:
    """Clear the update-trial question on a target belonging to `game_id`."""
    with closing(get_connection()) as conn, conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.execute(
            "UPDATE game_launch_targets SET trial_root = '', trial_seconds = 0 "
            + "WHERE id = ? AND game_id = ?",
            (target_id, game_id),
        )
        if cursor.rowcount == 0:
            return None
        row = cast(
            sqlite3.Row | None,
            conn.execute(
                "SELECT * FROM game_launch_targets WHERE id = ? AND game_id = ?",
                (target_id, game_id),
            ).fetchone(),
        )
        return _row_to_launch_target(row) if row is not None else None


def get_play_sessions(game_id: int) -> list[dict[str, object]]:
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        rows = cast(
            list[sqlite3.Row],
            conn.execute(
                "SELECT * FROM play_sessions WHERE game_id = ? ORDER BY started_at DESC, id DESC",
                (game_id,),
            ).fetchall(),
        )
        return [dict(row) for row in rows]


def get_recent_games(limit: int) -> list[dict[str, object]]:
    """Installed games with a play session, the last played first, without
    archived ones (the raw rows). The tray reads this every few seconds, so it
    loads only the rows it returns."""
    games: list[dict[str, object]] = []
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        ids = cast(
            list[sqlite3.Row],
            conn.execute(
                """
                SELECT game_id FROM play_sessions
                GROUP BY game_id ORDER BY MAX(started_at) DESC, game_id DESC
                """
            ).fetchall(),
        )
        for entry in ids:
            if len(games) >= limit:
                break
            row = cast(
                sqlite3.Row | None,
                conn.execute(
                    """
                    SELECT * FROM games
                    WHERE id = ? AND TRIM(COALESCE(exe_path, '')) != ''
                    """,
                    (cast(int, entry["game_id"]),),
                ).fetchone(),
            )
            if row is not None and not is_archived(game := dict(row)):
                games.append(game)
    return games


def get_latest_play_session_version(game_id: int) -> str:
    """Version of the game's most recent play session, or '' if none."""
    with closing(get_connection()) as conn:
        row = cast(
            tuple[object] | None,
            conn.execute(
                "SELECT version FROM play_sessions WHERE game_id = ? ORDER BY started_at DESC, id DESC LIMIT 1",
                (game_id,),
            ).fetchone(),
        )
        return str(row[0] or "") if row else ""


def has_play_session(game_id: int) -> bool:
    with closing(get_connection()) as conn:
        row = cast(
            object,
            conn.execute(
                "SELECT 1 FROM play_sessions WHERE game_id = ? LIMIT 1", (game_id,)
            ).fetchone(),
        )
    return row is not None


def add_version_event(
    game_id: int,
    version: str,
    kind: str,
    *,
    at: str | None = None,
    conn: sqlite3.Connection | None = None,
) -> int:
    """Insert a device-local version event and commit it."""
    if kind not in VERSION_EVENT_KINDS:
        raise ValueError(
            msg("internal.database.unsupported_version_event_kind", kind=repr(kind))
        )
    clean_version = str(version or "").strip()
    event_at = (at or "").strip() or local_now_iso()
    if conn is not None:
        cursor = conn.execute(
            "INSERT INTO game_version_events (game_id, version, kind, at) VALUES (?, ?, ?, ?)",
            (game_id, clean_version, kind, event_at),
        )
        event_id = int(str(cursor.lastrowid))
        conn.commit()
        return event_id
    with closing(get_connection()) as own_conn:
        cursor = own_conn.execute(
            "INSERT INTO game_version_events (game_id, version, kind, at) VALUES (?, ?, ?, ?)",
            (game_id, clean_version, kind, event_at),
        )
        event_id = int(str(cursor.lastrowid))
        own_conn.commit()
        return event_id


def record_version_event(
    game_id: int,
    version: str,
    kind: str,
    *,
    at: str | None = None,
    conn: sqlite3.Connection | None = None,
) -> int | None:
    """Record a device-local version event; log and swallow any error."""
    try:
        return add_version_event(game_id, version, kind, at=at, conn=conn)
    except Exception as exc:
        if conn is not None:
            with suppress(sqlite3.Error):
                conn.rollback()
        _log.warning(
            "Failed to record version event %r for game %s (%r): %s",
            kind,
            game_id,
            version,
            exc,
        )
        return None


def get_version_events(game_id: int) -> list[VersionEvent]:
    """Return a game's device-local version events, newest first."""
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        rows = cast(
            list[sqlite3.Row],
            conn.execute(
                "SELECT id, game_id, version, kind, at FROM game_version_events WHERE game_id = ? ORDER BY at DESC, id DESC",
                (game_id,),
            ).fetchall(),
        )
        return [
            {
                "id": int(str(cast(object, row["id"]))),
                "game_id": int(str(cast(object, row["game_id"]))),
                "version": str(cast(object, row["version"]) or ""),
                "kind": str(cast(object, row["kind"]) or ""),
                "at": str(cast(object, row["at"]) or ""),
            }
            for row in rows
        ]


PLAY_TOTAL_FIELDS = ("playtime_seconds", "last_played", "last_played_version")


def get_play_history() -> tuple[
    dict[int, dict[str, object]], dict[int, list[dict[str, object]]]
]:
    """Each game's play totals and sessions (newest first), read together.

    One read transaction: a play tick commits the totals and the session's
    duration together, so a backup never pairs a new total with an old session.
    """
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        _ = conn.execute("BEGIN")
        try:
            total_rows = cast(
                list[sqlite3.Row],
                conn.execute(
                    f"SELECT id, {', '.join(PLAY_TOTAL_FIELDS)} FROM games"
                ).fetchall(),
            )
            rows = cast(
                list[sqlite3.Row],
                conn.execute(
                    "SELECT * FROM play_sessions ORDER BY game_id, started_at DESC, id DESC"
                ).fetchall(),
            )
        finally:
            conn.rollback()
    totals = {
        int(str(cast(object, row["id"]))): {
            field: cast(object, row[field]) for field in PLAY_TOTAL_FIELDS
        }
        for row in total_rows
    }
    sessions: dict[int, list[dict[str, object]]] = {}
    for row in rows:
        sessions.setdefault(int(str(cast(object, row["game_id"]))), []).append(
            dict(row)
        )
    return totals, sessions


def _stats_sessions(
    conn: sqlite3.Connection, table: str, owner: str
) -> dict[object, list[StatsSession]]:
    rows = cast(
        list[tuple[object, object, object, object]],
        conn.execute(
            f"SELECT {owner}, version, started_at, duration_seconds FROM {table}"
        ).fetchall(),
    )
    sessions: dict[object, list[StatsSession]] = {}
    for key, version, started_at, duration in rows:
        sessions.setdefault(key, []).append(
            StatsSession(
                str(version or ""), str(started_at or ""), int(str(duration or 0))
            )
        )
    return sessions


def get_stats_records() -> list[StatsGame]:
    """What the Stats page needs of all games and removed games, read together."""
    with closing(get_connection()) as conn:
        conn.row_factory = None
        _ = conn.execute("BEGIN")
        try:
            games = cast(
                list[tuple[object, ...]],
                conn.execute(
                    "SELECT id, title, tags, playtime_seconds, date_added, completed_at, "
                    + "exe_path, ownership, play_status, status FROM games ORDER BY id"
                ).fetchall(),
            )
            sessions = _stats_sessions(conn, "play_sessions", "game_id")
            removed = cast(
                list[tuple[object, ...]],
                conn.execute(
                    "SELECT uid, title, tags, playtime_seconds, date_added, completed_at, "
                    + "removed_at, play_status FROM removed_games ORDER BY removed_at, uid"
                ).fetchall(),
            )
            removed_sessions = _stats_sessions(conn, "removed_play_sessions", "uid")
        finally:
            conn.rollback()
    records: list[StatsGame] = []
    for row in games:
        game_id, title, tags, playtime, added, done, exe, owned, status, legacy = row
        play_status = normalize_play_status(status, legacy)
        records.append(
            StatsGame(
                title=str(title or ""),
                game_id=int(str(game_id)),
                tags=str(tags or ""),
                playtime=int(str(playtime or 0)),
                date_added=str(added or ""),
                completed_at=str(done or ""),
                completed=play_status == COMPLETED_PLAY_STATUS,
                installed=bool(str(exe or "").strip()),
                wishlisted=resolve_ownership(owned, exe) == OWNERSHIP_WISHLIST,
                play_status=play_status,
                sessions=tuple(sessions.get(game_id, ())),
            )
        )
    for row in removed:
        uid, title, tags, playtime, added, done, removed_at, status = row
        records.append(
            StatsGame(
                title=str(title or ""),
                uid=str(uid),
                removed_at=str(removed_at or ""),
                tags=str(tags or ""),
                playtime=int(str(playtime or 0)),
                date_added=str(added or ""),
                completed_at=str(done or ""),
                completed=normalize_play_status(status) == COMPLETED_PLAY_STATUS,
                sessions=tuple(removed_sessions.get(uid, ())),
            )
        )
    return records


RATING_CATEGORY_COLUMNS = (
    "rating_graphics",
    "rating_story",
    "rating_fappability",
    "rating_gameplay",
)


def _mean_rating(values: Iterable[object]) -> float:
    """The mean of the categories that the user rated (0 is not rated)."""
    rated = [value for value in values if isinstance(value, (int, float)) and value > 0]
    return sum(rated) / len(rated) if rated else 0.0


def get_library_signals() -> list[LibraryGame]:
    """What "For you" in Discover needs of each game, read together.

    Removed games with a kept play history count too, with a negative `id`, but
    only while Stats is on. While it is off their table is not read.
    """
    with closing(get_connection()) as conn:
        conn.row_factory = None
        cursor = conn.cursor()
        _ = cursor.execute("BEGIN")
        try:
            rows = cast(
                list[tuple[object, ...]],
                cursor.execute(
                    "SELECT id, title, tags, developer, is_favorite, playtime_seconds, "
                    + "last_played, play_status, status, completed_at, f95_url, lc_url, "
                    + ", ".join(RATING_CATEGORY_COLUMNS)
                    + " FROM games ORDER BY id"
                ).fetchall(),
            )
            links: dict[object, list[tuple[str, str]]] = {}
            for game_id, source, external_id in cast(
                list[tuple[object, object, object]],
                cursor.execute(
                    "SELECT game_id, source, external_id FROM game_links ORDER BY id"
                ).fetchall(),
            ):
                links.setdefault(game_id, []).append((str(source), str(external_id)))
            removed = (
                play_history.load_removed(cursor, with_sessions=False)
                if play_history.stats_enabled(cursor)
                else {}
            )
        finally:
            conn.rollback()
    games: list[LibraryGame] = []
    for row in rows:
        game_id, title, tags, developer, favorite, playtime, played, *rest = row
        status, legacy, completed_at, f95_url, lc_url, *ratings = rest
        play_status = normalize_play_status(status, legacy)
        games.append(
            LibraryGame(
                id=int(str(game_id)),
                title=str(title or ""),
                tags=str(tags or ""),
                developer=str(developer or ""),
                favorite=bool(favorite),
                rating=_mean_rating(ratings),
                playtime=int(str(playtime or 0)),
                last_played=str(played or ""),
                completed=play_status == COMPLETED_PLAY_STATUS or bool(completed_at),
                archived=play_status == ARCHIVED_PLAY_STATUS,
                f95_url=str(f95_url or ""),
                lc_url=str(lc_url or ""),
                links=tuple(links.get(game_id, ())),
            )
        )
    for number, game in enumerate(removed.values(), start=1):
        play_status = normalize_play_status(game.play_status)
        games.append(
            LibraryGame(
                id=-number,
                title=game.title,
                tags=game.tags,
                developer=game.developer,
                playtime=game.play.playtime,
                last_played=game.play.last_played,
                completed=play_status == COMPLETED_PLAY_STATUS
                or bool(game.completed_at),
                archived=play_status == ARCHIVED_PLAY_STATUS,
                f95_url=game.f95_url,
                lc_url=game.lc_url,
                links=tuple((source, value) for source, value, _url in game.links),
                removed_uid=game.uid,
            )
        )
    return games


def count_removed_games() -> int:
    """How many removed games have a kept play history."""
    with closing(get_connection()) as conn:
        row = cast(
            tuple[int], conn.execute("SELECT COUNT(*) FROM removed_games").fetchone()
        )
    return row[0]


# Settings Operations
def normalize_library_folders(raw: object) -> list[str]:
    """Strip and deduplicate folders by identity, preserving the first spelling."""
    if not isinstance(raw, list):
        raise ValueError(msg("internal.database.library_folders_must_list_of_paths"))
    folders: list[str] = []
    seen: set[str] = set()
    for entry in cast(list[object], raw):
        if not isinstance(entry, str):
            raise ValueError(
                msg("internal.database.library_folders_must_list_of_paths")
            )
        path = entry.strip()
        identity = os.path.realpath(os.path.expanduser(path))
        if path and identity not in seen:
            folders.append(path)
            seen.add(identity)
    return folders


_NEW_SYNC_UID_SQL = "lower(hex(randomblob(16)))"


def _read_folder_settings(conn: sqlite3.Connection) -> tuple[str | None, str | None]:
    """The stored `library_folders` and `library_folder` values, read together."""
    rows = cast(
        list[tuple[str, object]],
        conn.execute(
            "SELECT key, value FROM settings WHERE key IN ('library_folders', 'library_folder')"
        ).fetchall(),
    )
    settings = {key: str(value) for key, value in rows}
    return settings.get("library_folders"), settings.get("library_folder")


def _normalized_library_folders(
    raw_folders: str | None, raw_default: str | None
) -> tuple[list[str], str]:
    default = (raw_default or "").strip()
    try:
        folders = normalize_library_folders(
            cast(object, json.loads(raw_folders or "[]"))
        )
    except (ValueError, TypeError):
        folders = []
    if default:
        identity = os.path.realpath(os.path.expanduser(default))
        match = next(
            (p for p in folders if os.path.realpath(os.path.expanduser(p)) == identity),
            None,
        )
        if match is None:
            folders.insert(0, default)
        else:
            default = match
    elif folders:
        default = folders[0]
    return folders, default


def read_library_folders() -> tuple[list[str], str]:
    """Return the normalized folder-list/default pair without writing repairs.

    Safe to call while another connection holds the write lock.
    """
    with closing(get_connection()) as conn:
        return _normalized_library_folders(*_read_folder_settings(conn))


def get_library_folders() -> tuple[list[str], str]:
    """Read and repair the additive folder-list/default setting pair.

    The repair reads both keys again under the write lock, so it never
    writes back values that a concurrent settings save replaced.
    """
    with closing(get_connection()) as conn:
        raw = _read_folder_settings(conn)
        folders, default = _normalized_library_folders(*raw)
        if raw == (json.dumps(folders), default):
            return folders, default
        _ = conn.execute("BEGIN IMMEDIATE")
        raw = _read_folder_settings(conn)
        folders, default = _normalized_library_folders(*raw)
        repairs = [
            (key, value)
            for key, value, stored in (
                ("library_folders", json.dumps(folders), raw[0]),
                ("library_folder", default, raw[1]),
            )
            if stored != value
        ]
        _ = conn.executemany(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            repairs,
        )
        conn.commit()
    return folders, default


_settings_snapshot: ContextVar[dict[str, str] | None] = ContextVar(
    "wlib_settings_snapshot", default=None
)


@contextmanager
def settings_snapshot(
    *, connection: sqlite3.Connection | None = None
) -> Generator[dict[str, str]]:
    """Read the settings table once for get_setting() calls in this context.

    Writes via update_setting() or update_settings() clear the active snapshot
    so later reads inside the block see the database directly.
    """
    with (
        nullcontext(connection)
        if connection is not None
        else closing(get_connection()) as conn
    ):
        rows = cast(
            list[tuple[object, object]],
            conn.execute("SELECT key, value FROM settings").fetchall(),
        )
    snapshot = {str(key): str(value) for key, value in rows}
    token = _settings_snapshot.set(snapshot)
    try:
        yield snapshot
    finally:
        _settings_snapshot.reset(token)


def get_setting(key: str) -> str | None:
    snapshot = _settings_snapshot.get()
    if snapshot is not None:
        return snapshot.get(key)

    def read() -> str | None:
        with closing(get_connection()) as conn:
            cursor = conn.cursor()
            _ = cursor.execute("SELECT value FROM settings WHERE key = ?", (key,))
            row = cast(tuple[object, ...] | None, cursor.fetchone())
        return None if row is None else str(row[0])

    return read_while_unchanged(("setting", key), read)


@contextmanager
def no_sync_change(conn: sqlite3.Connection) -> Generator[None]:
    """Writes in this block are no change of the user, so sync uploads nothing.

    For values that wLib works out itself from the sites of a game: every
    computer has its own sites, catalog and page reads, so two computers that
    upload them would take turns forever. The caller owns the transaction, which
    must hold the write lock (`BEGIN IMMEDIATE`), so an edit is never hidden.
    """
    key = "sync_local_modified_at"
    row = cast(
        tuple[object] | None,
        conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone(),
    )
    yield
    if row is None:
        _ = conn.execute("DELETE FROM settings WHERE key = ?", (key,))
    else:
        _ = conn.execute("UPDATE settings SET value = ? WHERE key = ?", (row[0], key))


def update_setting(key: str, value: str) -> None:
    update_settings({key: value})


def lc_plus_effective() -> bool:
    """The effective LC Plus state: Yes, or Auto with Plus detected on this device."""
    rows = _settings_snapshot.get()
    if rows is None:
        with closing(get_connection()) as conn:
            rows = dict(
                cast(
                    list[tuple[str, str]],
                    conn.execute(
                        "SELECT key, value FROM settings WHERE key IN (?, ?)",
                        (lewdcorner.LC_PLUS_MODE, lewdcorner.LC_PLUS_DETECTED),
                    ).fetchall(),
                )
            )
    return lewdcorner.plus_effective(
        rows.get(lewdcorner.LC_PLUS_MODE), rows.get(lewdcorner.LC_PLUS_DETECTED)
    )


def _merge_play_statuses(
    stored: Sequence[str], wanted: Sequence[str], known: Sequence[str]
) -> list[str]:
    """`wanted`, plus what changed in `stored` since a page read `known`.

    A stored name that the page did not know stays: a sync brought it. A name
    that the page only passes along (known, no longer stored) stays gone.
    """
    known_keys = {status.casefold() for status in known}
    stored_keys = {status.casefold() for status in stored}
    kept = [
        status
        for status in wanted
        if status.casefold() in stored_keys or status.casefold() not in known_keys
    ]
    kept_keys = {status.casefold() for status in kept}
    return kept + [
        status
        for status in stored
        if status.casefold() not in known_keys and status.casefold() not in kept_keys
    ]


def update_settings(
    values: Mapping[str, str],
    *,
    custom_play_statuses: Sequence[str] | None = None,
    known_play_statuses: Sequence[str] | None = None,
) -> None:
    """Write settings (and optionally the custom play statuses) in one transaction.

    `known_play_statuses` is the list that the caller changed: statuses that
    were added or removed by a sync since then stay as they are stored.
    """
    with closing(get_connection()) as conn:
        if custom_play_statuses is not None:
            _ = conn.execute("BEGIN IMMEDIATE")
            stored = _read_custom_play_statuses(conn)
            if known_play_statuses is not None:
                custom_play_statuses = _merge_play_statuses(
                    stored,
                    [str(status).strip() for status in custom_play_statuses],
                    known_play_statuses,
                )
            # Match case-insensitively like the reset below, so a case-only rename keeps its games.
            kept = {str(status).strip().casefold() for status in custom_play_statuses}
            removed = [status for status in stored if status.casefold() not in kept]
            values = {
                **values,
                "custom_play_statuses": json.dumps(
                    [str(status).strip() for status in custom_play_statuses]
                ),
            }
            if removed:
                # SQLite's NOCASE folds ASCII only; match with casefold() like above.
                folded = {status.casefold() for status in removed}

                def status_removed(status: object) -> bool:
                    return isinstance(status, str) and status.casefold() in folded

                conn.create_function("wlib_status_removed", 1, status_removed)
                _ = conn.execute(
                    "UPDATE games SET play_status = ? WHERE wlib_status_removed(play_status)",
                    (DEFAULT_PLAY_STATUS,),
                )
        _ = conn.executemany(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            list(values.items()),
        )
        conn.commit()
    if _settings_snapshot.get() is not None:
        _ = _settings_snapshot.set(None)
    if any(key in values for key in ALL_POLICY_SETTINGS):
        forget_policy()


def modify_setting(
    key: str, change: Callable[[str | None], str | None]
) -> tuple[str | None, str | None]:
    """Read and rewrite one setting in a single write transaction.

    `change` gets the stored value (None when unset) and returns the value to
    store, or None to leave it unchanged. Returns `(before, after)`; `after`
    is `before` when nothing was written. A concurrent writer waits, so two
    saves of different parts of one JSON setting never lose each other.
    """
    with closing(get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        row = cast(
            tuple[object] | None,
            conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone(),
        )
        before = None if row is None or row[0] is None else str(row[0])
        after = change(before)
        if after is None or after == before:
            return before, before
        _ = conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, after),
        )
    if _settings_snapshot.get() is not None:
        _ = _settings_snapshot.set(None)
    if key in ALL_POLICY_SETTINGS:
        forget_policy()
    return before, after


def _backup_limit(raw: str) -> int | None:
    """1 to 99, or None for any other stored text."""
    if not raw.isascii() or not raw.isdigit():
        return None
    try:
        keep = int(raw)
    except (ValueError, OverflowError):
        # Imported/synced settings can hold an arbitrarily long digit string.
        return None
    return keep if 1 <= keep <= SAVE_BACKUP_KEEP_MAX else None


def get_save_backup_keep() -> int | None:
    """How many save backups that are not automatic to keep per game; None
    keeps all of them."""
    return _backup_limit(str(get_setting("save_backup_keep") or "").strip())


def auto_backup_saves_enabled() -> bool:
    """The "Back up saves after playing" setting; absent reads as off."""
    return get_setting(AUTO_BACKUP_SAVES_SETTING) == "true"


def get_auto_save_backup_keep() -> int | None:
    """How many automatic save backups to keep per game; None keeps all.

    A missing or invalid value reads as the default.
    """
    raw = str(get_setting(AUTO_SAVE_BACKUP_KEEP_SETTING) or "").strip()
    if raw == "all":
        return None
    return _backup_limit(raw) or AUTO_SAVE_BACKUP_KEEP_DEFAULT


def backup_saves_on_version_switch_enabled() -> bool:
    """The "Back up saves before a version switch" setting; absent reads as on."""
    return get_setting(BACKUP_SAVES_ON_VERSION_SWITCH_SETTING) != "false"


def get_previous_versions_keep() -> int | None:
    """How many kept previous versions to retain per game; None keeps all.

    Missing or invalid stored values default to 1.
    """
    raw = str(get_setting(PREVIOUS_VERSIONS_KEEP_SETTING) or "").strip()
    if raw == "all":
        return None
    if raw.isascii() and raw.isdigit():
        try:
            keep = int(raw)
        except (ValueError, OverflowError):
            return PREVIOUS_VERSIONS_KEEP_DEFAULT
        if 1 <= keep <= PREVIOUS_VERSIONS_KEEP_MAX:
            return keep
    return PREVIOUS_VERSIONS_KEEP_DEFAULT


def get_update_old_version() -> str:
    """Preselected old-version choice for Install Update ('remove', 'try', or 'keep').

    Missing or invalid stored values default to 'remove'.
    """
    raw = str(get_setting(UPDATE_OLD_VERSION_SETTING) or "").strip().lower()
    if raw in UPDATE_OLD_VERSION_CHOICES:
        return raw
    return UPDATE_OLD_VERSION_DEFAULT


def _validated_custom_play_statuses(raw: object) -> list[str]:
    try:
        statuses = cast(object, json.loads(str(raw or "[]")))
    except (ValueError, TypeError):
        return []
    if not isinstance(statuses, list):
        return []
    # Imports and sync store this list unvalidated. Drop names that clash with a
    # built-in status, or removing them would reset every game in that status.
    seen = {status.casefold() for status in CANONICAL_PLAY_STATUSES}
    result: list[str] = []
    for status in cast(list[object], statuses):
        if not isinstance(status, str):
            continue
        name = status.strip()
        if (
            not 1 <= len(name) <= 40
            or name.casefold() in seen
            or normalize_play_status(name) != name
        ):
            continue
        seen.add(name.casefold())
        result.append(name)
    return result


def _read_custom_play_statuses(conn: sqlite3.Connection) -> list[str]:
    row = cast(
        tuple[object, ...] | None,
        conn.execute(
            "SELECT value FROM settings WHERE key = 'custom_play_statuses'"
        ).fetchone(),
    )
    return _validated_custom_play_statuses(row[0] if row is not None else None)


def get_custom_play_statuses() -> list[str]:
    return _validated_custom_play_statuses(get_setting("custom_play_statuses"))


def update_custom_play_statuses(statuses: Sequence[str]) -> None:
    update_settings({}, custom_play_statuses=statuses)


# Collection Operations
RESERVED_COLLECTION_KEYS = {"all"}


def _validated_collection_list(raw: object) -> list[str]:
    try:
        stored = cast(object, json.loads(str(raw or "[]")))
    except (ValueError, TypeError):
        return []
    if not isinstance(stored, list):
        return []
    # Imports and sync store this list unvalidated. "All" belongs to the
    # built-in tab, so it stays reserved.
    seen = set(RESERVED_COLLECTION_KEYS)
    result: list[str] = []
    for name in cast(list[object], stored):
        if not isinstance(name, str):
            continue
        normalized = name.strip()
        if not 1 <= len(normalized) <= 40 or normalized.casefold() in seen:
            continue
        seen.add(normalized.casefold())
        result.append(normalized)
    return result


def _read_collections(cursor: sqlite3.Cursor) -> list[str]:
    _ = cursor.execute("SELECT value FROM settings WHERE key = 'collections'")
    row = cast(tuple[object, ...] | None, cursor.fetchone())
    if row is None:
        return []
    return _validated_collection_list(row[0])


def register_collection_names(cursor: sqlite3.Cursor, names: Sequence[str]) -> int:
    """Add valid names missing from the collections registry; returns how many.

    Membership only shows for registered collections, so an import that brings
    memberships must also bring their names."""
    collections = _read_collections(cursor)
    known = {name.casefold() for name in collections}
    added = 0
    for raw in names:
        name = str(raw or "").strip()
        if (
            not 1 <= len(name) <= 40
            or name.casefold() in known
            or name.casefold() in RESERVED_COLLECTION_KEYS
        ):
            continue
        collections.append(name)
        known.add(name.casefold())
        added += 1
    if added:
        _write_collections_setting(cursor, collections)
    return added


def get_collections() -> list[str]:
    return _validated_collection_list(get_setting("collections"))


def registered_collection(name: object, collections: Sequence[str]) -> str:
    """The name as the collection list writes it, or "" when it is not there."""
    key = str(name or "").strip().casefold()
    return next((other for other in collections if other.casefold() == key), "")


def get_new_game_collection() -> str:
    """The collection that new games join; "" for none or a leftover name."""
    return registered_collection(
        get_setting(NEW_GAME_COLLECTION_SETTING), get_collections()
    )


def _stored_new_game_collection(cursor: sqlite3.Cursor) -> str:
    _ = cursor.execute(
        "SELECT value FROM settings WHERE key = ?", (NEW_GAME_COLLECTION_SETTING,)
    )
    row = cast(tuple[object, ...] | None, cursor.fetchone())
    return "" if row is None else str(row[0] or "").strip()


def _follow_new_game_collection(
    cursor: sqlite3.Cursor, old_key: str, new_name: str
) -> None:
    """Keep the choice for new games on a renamed (or, with "", deleted) collection."""
    if _stored_new_game_collection(cursor).casefold() == old_key:
        _ = cursor.execute(
            "UPDATE settings SET value = ? WHERE key = ?",
            (new_name, NEW_GAME_COLLECTION_SETTING),
        )


def _new_row_collections(
    cursor: sqlite3.Cursor, names: Sequence[str] | None
) -> list[str]:
    """Collections of a new row; None means the collection chosen for new games."""
    collections = _read_collections(cursor)
    if names is None:
        names = [_stored_new_game_collection(cursor)]
    found = (registered_collection(name, collections) for name in names)
    return list(dict.fromkeys(name for name in found if name))


def add_chosen_collections(game_id: int, names: Sequence[str]) -> None:
    """Add a library game to the collections ticked for an add that attached to it.

    The collection chosen for new games is left out, because the game is not
    new. The game stays in every collection it is in."""
    with closing(get_connection()) as conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        members = _read_game_collections(cursor, game_id)
        if members is None:
            return
        skipped = {name.casefold() for name in members}
        skipped.update(name.casefold() for name in _new_row_collections(cursor, None))
        added = [
            name
            for name in _new_row_collections(cursor, names)
            if name.casefold() not in skipped
        ]
        if added:
            _write_game_collections(cursor, game_id, [*members, *added])
            conn.commit()


def _validate_new_collection_name(name: object, collections: Sequence[str]) -> str:
    normalized = str(name or "").strip()
    if not 1 <= len(normalized) <= 40:
        raise ValueError(msg("library.collection.collection_names_must_contain_1"))
    if normalized.casefold() in RESERVED_COLLECTION_KEYS:
        raise ValueError(msg("library.collection.all_is_reserved"))
    if any(normalized.casefold() == other.casefold() for other in collections):
        raise ValueError(
            msg("library.collection.collection_named_already_exists", name=normalized)
        )
    return normalized


def _write_collections_setting(
    cursor: sqlite3.Cursor, collections: Sequence[str]
) -> None:
    _ = cursor.execute(
        "INSERT INTO settings (key, value) VALUES ('collections', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (json.dumps(list(collections)),),
    )


def _read_game_collections(cursor: sqlite3.Cursor, game_id: int) -> list[str] | None:
    _ = cursor.execute("SELECT collections FROM games WHERE id = ?", (game_id,))
    row = cast(tuple[object, ...] | None, cursor.fetchone())
    if row is None:
        return None
    return _decode_game_collections(row[0])


def _write_game_collections(
    cursor: sqlite3.Cursor, game_id: int, names: Sequence[str]
) -> None:
    _ = cursor.execute(
        "UPDATE games SET collections = ? WHERE id = ?",
        (json.dumps(list(names)), game_id),
    )


def _decode_game_collections(raw: object) -> list[str]:
    try:
        stored = cast(object, json.loads(str(raw or "[]")))
    except (ValueError, TypeError):
        return []
    if not isinstance(stored, list):
        return []
    names: list[str] = []
    seen: set[str] = set()
    for name in cast(list[object], stored):
        if not isinstance(name, str):
            continue
        normalized = name.strip()
        if not normalized or normalized.casefold() in seen:
            continue
        seen.add(normalized.casefold())
        names.append(normalized)
    return names


def _decode_game_screenshots(raw: object) -> list[str]:
    try:
        stored = cast(object, json.loads(str(raw or "[]")))
    except (ValueError, TypeError):
        return []
    if not isinstance(stored, list):
        return []
    urls: list[str] = []
    for url in cast(list[object], stored):
        if not isinstance(url, str):
            continue
        normalized = url.strip()
        if normalized:
            urls.append(normalized)
    return urls


def _rewrite_game_collection_memberships(
    cursor: sqlite3.Cursor, rewrite: Callable[[list[str]], list[str]]
) -> None:
    _ = cursor.execute(
        "SELECT id, collections FROM games WHERE collections IS NOT NULL AND collections != '[]'"
    )
    for row in cast(list[sqlite3.Row], cursor.fetchall()):
        game_id = int(str(cast(object, row["id"])))
        names = _decode_game_collections(cast(object, row["collections"]))
        rewritten = rewrite(names)
        if rewritten != names:
            _write_game_collections(cursor, game_id, rewritten)


def create_collection(name: object, game_id: int | None = None) -> list[str]:
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        # Read the list under the write lock: two creates that both read the
        # old list would otherwise commit one after the other and lose one.
        _ = conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        collections = _read_collections(cursor)
        preset_names = [
            str(preset["name"]) for preset in _read_library_filter_presets(cursor)
        ]
        normalized = _validate_new_collection_name(name, [*collections, *preset_names])
        collections.append(normalized)
        _write_collections_setting(cursor, collections)
        if game_id is not None:
            members = _read_game_collections(cursor, game_id)
            if members is None:
                raise ValueError(msg("library.message.game_not_found"))
            if normalized.casefold() not in {m.casefold() for m in members}:
                members.append(normalized)
                _write_game_collections(cursor, game_id, members)
        conn.commit()
    return collections


def rename_collection(old_name: object, new_name: object) -> list[str]:
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        _ = conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        collections = _read_collections(cursor)
        preset_names = [
            str(preset["name"]) for preset in _read_library_filter_presets(cursor)
        ]
        old_key = str(old_name or "").strip().casefold()
        old_index = next(
            (
                index
                for index, name in enumerate(collections)
                if name.casefold() == old_key
            ),
            None,
        )
        if old_index is None:
            raise ValueError(
                msg("library.message.collection_does_not_exist", name=old_name)
            )
        new_normalized = str(new_name or "").strip()
        if not 1 <= len(new_normalized) <= 40:
            raise ValueError(msg("library.collection.collection_names_must_contain_1"))
        if new_normalized.casefold() in RESERVED_COLLECTION_KEYS:
            raise ValueError(msg("library.collection.all_is_reserved"))
        new_key = new_normalized.casefold()
        if any(
            new_key == name.casefold()
            for index, name in enumerate(collections)
            if index != old_index
        ) or any(new_key == name.casefold() for name in preset_names):
            raise ValueError(
                msg(
                    "library.collection.collection_named_already_exists",
                    name=new_normalized,
                )
            )
        collections[old_index] = new_normalized
        _write_collections_setting(cursor, collections)
        # Rename keeps members: rewrite matching names in the same transaction.
        _rewrite_game_collection_memberships(
            cursor,
            lambda names: [
                new_normalized if name.casefold() == old_key else name for name in names
            ],
        )
        _follow_new_game_collection(cursor, old_key, new_normalized)
        conn.commit()
    return collections


def delete_collection(name: object) -> list[str]:
    key = str(name or "").strip().casefold()
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        _ = conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        collections = _read_collections(cursor)
        if not any(name.casefold() == key for name in collections):
            raise ValueError(
                msg("library.message.collection_does_not_exist", name=name)
            )
        remaining = [name for name in collections if name.casefold() != key]
        _write_collections_setting(cursor, remaining)
        # Games keep everything but this membership.
        _rewrite_game_collection_memberships(
            cursor, lambda names: [name for name in names if name.casefold() != key]
        )
        _follow_new_game_collection(cursor, key, "")
        conn.commit()
    return remaining


def reorder_collections(names: Sequence[object]) -> list[str]:
    with closing(get_connection()) as conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        collections = _read_collections(cursor)
        canonical_by_key = {name.casefold(): name for name in collections}
        reordered: list[str] = []
        seen: set[str] = set()
        for name in names:
            key = str(name or "").strip().casefold()
            canonical = canonical_by_key.get(key)
            if canonical is None or key in seen:
                raise ValueError(
                    msg("library.message.collection_order_must_list_every_collection")
                )
            seen.add(key)
            reordered.append(canonical)
        if len(reordered) != len(collections):
            raise ValueError(
                msg("library.message.collection_order_must_list_every_collection")
            )
        _write_collections_setting(cursor, reordered)
        conn.commit()
    return reordered


def set_game_collections(game_id: int, names: Sequence[object]) -> list[str]:
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        _ = conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        if _read_game_collections(cursor, game_id) is None:
            raise ValueError(msg("library.message.game_not_found"))
        canonical_by_key = {name.casefold(): name for name in _read_collections(cursor)}
        members: list[str] = []
        seen: set[str] = set()
        for name in names:
            key = str(name or "").strip().casefold()
            canonical = canonical_by_key.get(key)
            if canonical is None:
                raise ValueError(
                    msg("library.message.collection_does_not_exist", name=name)
                )
            if key in seen:
                raise ValueError(
                    msg("internal.database.collection_listed_twice", name=canonical)
                )
            seen.add(key)
            members.append(canonical)
        _write_game_collections(cursor, game_id, members)
        conn.commit()
    return members


# Filter Preset Operations
FILTER_PRESET_OWNERSHIPS = ("", "owned", "wishlist", "unknown")
FILTER_PRESET_INSTALL_STATES = ("", "installed", "not_installed")
FILTER_PRESET_MIN_RATINGS = ("", "3.5", "4.0", "4.5")
FILTER_PRESET_SORT_DIRECTIONS = ("asc", "desc")
FILTER_PRESET_THREAD_STATES = ("finished", "onhold", "abandoned", "ongoing")
# `better_source` is the stored token of "Additional source available"; the
# alias `additional_source` reads as it, so older wLib keeps reading presets.
FILTER_PRESET_SOURCE_ISSUES = ("better_source", "source_gone", "source_off")
FILTER_PRESET_SOURCE_ISSUE_ALIASES = {"additional_source": "better_source"}
FILTER_PRESET_MATCH_MODES = ("all", "any")
FILTER_PRESET_MAX_OR_GROUPS = 3


def _archived_filter_statuses[Status](statuses: Sequence[Status]) -> list[Status | str]:
    """Select "Archived" where an older preset selected "Abandoned".

    Other entries, strings or not, stay in order without repeats.
    """
    result: list[Status | str] = []
    for status in statuses:
        value: Status | str = status
        if (
            isinstance(status, str)
            and status.strip().casefold() in _ARCHIVED_STATUS_ALIASES
        ):
            value = "Archived"  # i18n-ignore: saved values
        if value not in result:
            result.append(value)
    return result


def _sanitize_filter_group(source: Mapping[str, object]) -> dict[str, object]:
    def string_list(value: object) -> list[str]:
        if not isinstance(value, list):
            return []
        return [item for item in cast(list[object], value) if isinstance(item, str)]

    raw_install = str(source.get("filterInstallState") or "").strip().lower()
    raw_ownership = parse_ownership(source.get("filterOwnership"))
    if raw_install == "wishlist":
        # Legacy preset: Wishlist used to live in filterInstallState.
        install_state = ""
        ownership = raw_ownership or OWNERSHIP_WISHLIST
    else:
        install_state = (
            raw_install if raw_install in FILTER_PRESET_INSTALL_STATES else ""
        )
        ownership = raw_ownership
    raw_min_rating = source.get("filterMinRating")
    min_rating = (
        raw_min_rating
        if isinstance(raw_min_rating, str)
        and raw_min_rating in FILTER_PRESET_MIN_RATINGS
        else ""
    )
    raw_tag_match = source.get("filterTagMatch")
    tag_match = (
        raw_tag_match
        if isinstance(raw_tag_match, str) and raw_tag_match in FILTER_PRESET_MATCH_MODES
        else "all"
    )
    raw_source_match = source.get("filterSourceMatch")
    source_match = (
        raw_source_match
        if isinstance(raw_source_match, str)
        and raw_source_match in FILTER_PRESET_MATCH_MODES
        else "any"
    )
    return {
        "filterCollection": str(source.get("filterCollection") or ""),
        "filterStatuses": _archived_filter_statuses(
            string_list(source.get("filterStatuses"))
        ),
        "filterOwnership": ownership,
        "filterInstallState": install_state,
        "filterMinRating": min_rating,
        "filterThreadStates": [
            state
            for state in FILTER_PRESET_THREAD_STATES
            if state in string_list(source.get("filterThreadStates"))
        ],
        "filterSourceIssues": [
            issue
            for issue in FILTER_PRESET_SOURCE_ISSUES
            if issue
            in {
                FILTER_PRESET_SOURCE_ISSUE_ALIASES.get(value, value)
                for value in string_list(source.get("filterSourceIssues"))
            }
        ],
        "filterSources": string_list(source.get("filterSources")),
        "filterEngines": string_list(source.get("filterEngines")),
        "filterTags": string_list(source.get("filterTags")),
        "filterExcludedSources": string_list(source.get("filterExcludedSources")),
        "filterExcludedEngines": string_list(source.get("filterExcludedEngines")),
        "filterExcludedTags": string_list(source.get("filterExcludedTags")),
        # library-features; wLib 1.1.0 drops both keys when it saves presets.
        "filterSeries": string_list(source.get("filterSeries")),
        "filterExcludedSeries": string_list(source.get("filterExcludedSeries")),
        # library-filter-or-groups; older builds ignore these keys and show group 1.
        "filterTagMatch": tag_match,
        "filterSourceMatch": source_match,
    }


def normalize_filter_preset(entry: object) -> dict[str, object] | None:
    if not isinstance(entry, Mapping):
        return None
    source = cast(Mapping[str, object], entry)
    raw_name = source.get("name")
    if not isinstance(raw_name, str):
        return None
    name = raw_name.strip()
    if not 1 <= len(name) <= 40:
        return None

    raw_or_groups = source.get("orGroups")
    or_groups: list[dict[str, object]] = []
    if isinstance(raw_or_groups, list):
        for group in cast(list[object], raw_or_groups):
            if not isinstance(group, Mapping):
                continue
            or_groups.append(_sanitize_filter_group(cast(Mapping[str, object], group)))
            if len(or_groups) >= FILTER_PRESET_MAX_OR_GROUPS:
                break

    sort_dir = str(source.get("sortDir") or "")
    return {
        "name": name,
        **_sanitize_filter_group(source),
        "orGroups": or_groups,
        "sortBy": str(source.get("sortBy") or ""),
        "sortDir": sort_dir if sort_dir in FILTER_PRESET_SORT_DIRECTIONS else "",
    }


def get_tag_colors() -> dict[str, str]:
    try:
        stored = cast(object, json.loads(get_setting("tag_colors") or "{}"))
    except (ValueError, TypeError):
        return {}
    if not isinstance(stored, dict):
        return {}
    return {
        name.strip().lower(): swatch
        for name, swatch in cast(dict[object, object], stored).items()
        if isinstance(name, str)
        and name.strip()
        and isinstance(swatch, str)
        and swatch in TAG_COLOR_SWATCHES
    }


def _validated_filter_presets(raw: object) -> list[dict[str, object]]:
    try:
        stored = cast(object, json.loads(str(raw or "[]")))
    except (ValueError, TypeError):
        return []
    if not isinstance(stored, list):
        return []
    # Imports and sync store this list unvalidated: keep only readable
    # presets with unique names. "All" belongs to the built-in tab.
    seen = set(RESERVED_COLLECTION_KEYS)
    result: list[dict[str, object]] = []
    for entry in cast(list[object], stored):
        preset = normalize_filter_preset(entry)
        if preset is None:
            continue
        key = str(preset["name"]).casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(preset)
    return result


def _read_library_filter_presets(cursor: sqlite3.Cursor) -> list[dict[str, object]]:
    _ = cursor.execute(
        "SELECT value FROM settings WHERE key = 'library_filter_presets'"
    )
    row = cast(tuple[object, ...] | None, cursor.fetchone())
    if row is None:
        return []
    return _validated_filter_presets(row[0])


def get_library_filter_presets() -> list[dict[str, object]]:
    return _validated_filter_presets(get_setting("library_filter_presets"))


def save_library_filter_presets(presets: object) -> list[dict[str, object]]:
    if not isinstance(presets, list):
        raise ValueError(msg("internal.database.filter_presets_must_list"))
    validated: list[dict[str, object]] = []
    seen: set[str] = set()
    for entry in cast(list[object], presets):
        preset = normalize_filter_preset(entry)
        if preset is None:
            raise ValueError(msg("library.message.each_filter_preset_needs_name"))
        name = str(preset["name"])
        key = name.casefold()
        if key in RESERVED_COLLECTION_KEYS:
            raise ValueError(msg("library.collection.all_is_reserved"))
        if key in seen:
            raise ValueError(
                msg("library.collection.collection_named_already_exists", name=name)
            )
        seen.add(key)
        validated.append(preset)
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        _ = conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        collection_keys = {name.casefold() for name in _read_collections(cursor)}
        stored_preset_keys = {
            str(preset["name"]).casefold()
            for preset in _read_library_filter_presets(cursor)
        }
        for preset in validated:
            name = str(preset["name"])
            key = name.casefold()
            if key in collection_keys and key not in stored_preset_keys:
                raise ValueError(
                    msg("library.collection.collection_named_already_exists", name=name)
                )
        _ = cursor.execute(
            "INSERT INTO settings (key, value) VALUES ('library_filter_presets', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (json.dumps(validated),),
        )
        conn.commit()
    return validated


class CompanionTool(TypedDict):
    id: int
    name: str
    kind: str
    path: str
    arguments: str
    show_on_all_games: bool
    sort_order: int


class GameCompanionTool(CompanionTool):
    visible: bool
    overridden: bool


def split_companion_arguments(
    arguments: str, game_exe: str = ""
) -> tuple[list[str], dict[str, str]]:
    """Split before expansion so paths containing spaces stay a single token."""
    tokens = shlex.split(arguments, posix=True)

    def expand(token: str) -> str:
        return token.replace("%game_dir%", os.path.dirname(game_exe)).replace(
            "%game_exe%", game_exe
        )

    env: dict[str, str] = {}
    while tokens and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[0]):
        key, value = tokens.pop(0).split("=", 1)
        env[key] = expand(value)
    return [expand(token) for token in tokens], env


def normalize_companion_tool(
    fields: Mapping[str, object], *, validate_paths: bool = True
) -> dict[str, object]:
    name = fields.get("name", "")
    kind = fields.get("kind", "")
    path = fields.get("path", "")
    arguments = fields.get("arguments", "")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(msg("settings.message.name_must_not_empty"))
    if kind not in ("wine", "native", "command"):
        raise ValueError(msg("settings.message.kind_must_wine_native_or_command"))
    if not isinstance(path, str) or not isinstance(arguments, str):
        raise ValueError(msg("internal.database.path_and_arguments_must_text"))
    path = path.strip()
    try:
        tokens, _ = split_companion_arguments(arguments)
    except ValueError as exc:
        raise ValueError(
            msg(
                "settings.message.command_line_arguments_cannot_parsed", reason=str(exc)
            )
        ) from exc
    if kind == "command":
        path = ""
        if not tokens or not tokens[0]:
            raise ValueError(msg("settings.message.command_line_must_contain_command"))
    else:
        if kind == "wine" and os.path.splitext(path)[1].lower() not in (".exe", ".bat"):
            raise ValueError(msg("settings.message.path_wine_tools_need_exe"))
        if not path or (
            validate_paths and not os.path.isfile(os.path.expanduser(path))
        ):
            raise ValueError(msg("settings.message.path_must_point_to_existing_file"))
        if validate_paths:
            path = os.path.abspath(os.path.expanduser(path))
    return dict(
        name=name.strip(),
        kind=kind,
        path=path,
        arguments=arguments,
        show_on_all_games=bool(fields.get("show_on_all_games", True)),
        sort_order=_coerce_sort_order(fields.get("sort_order", 0)),
    )


def _companion_row(row: sqlite3.Row) -> CompanionTool:
    return CompanionTool(
        id=int(str(cast(object, row["id"]))),
        name=str(cast(object, row["name"])),
        kind=str(cast(object, row["kind"])),
        path=str(cast(object, row["path"])),
        arguments=str(cast(object, row["arguments"])),
        show_on_all_games=bool(cast(object, row["show_on_all_games"])),
        sort_order=int(str(cast(object, row["sort_order"]))),
    )


def list_companion_tools() -> list[CompanionTool]:
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        rows = cast(
            list[sqlite3.Row],
            conn.execute(
                "SELECT * FROM companion_tools ORDER BY sort_order, id"
            ).fetchall(),
        )
    return [_companion_row(row) for row in rows]


def get_companion_tool(tool_id: int) -> CompanionTool | None:
    return next(
        (tool for tool in list_companion_tools() if tool["id"] == tool_id), None
    )


def save_companion_tool(fields: Mapping[str, object]) -> CompanionTool:
    tool = normalize_companion_tool(fields)
    tool_id = fields.get("id")
    now = local_now_iso()
    with closing(get_connection()) as conn:
        try:
            if tool_id is None:
                cursor = conn.execute(
                    "INSERT INTO companion_tools (name, kind, path, arguments, show_on_all_games, sort_order, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (*tool.values(), now, now),
                )
                tool_id = cursor.lastrowid
            else:
                cursor = conn.execute(
                    "UPDATE companion_tools SET name=?, kind=?, path=?, arguments=?, show_on_all_games=?, sort_order=?, updated_at=? WHERE id=?",
                    (*tool.values(), now, tool_id),
                )
                if cursor.rowcount == 0:
                    raise ValueError(msg("settings.message.tool_not_found"))
            conn.commit()
        except sqlite3.IntegrityError as exc:
            raise ValueError(
                msg("settings.message.name_already_used_by_another_tool")
            ) from exc
    saved = get_companion_tool(int(str(tool_id)))
    assert saved is not None
    return saved


def delete_companion_tool(tool_id: int) -> bool:
    with closing(get_connection()) as conn:
        cursor = conn.execute("DELETE FROM companion_tools WHERE id=?", (tool_id,))
        conn.commit()
        return cursor.rowcount > 0


def get_game_companion_tools(game_id: int) -> list[GameCompanionTool]:
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        rows = cast(
            list[sqlite3.Row],
            conn.execute(
                "SELECT t.*, o.visible FROM companion_tools t LEFT JOIN game_companion_tools o ON o.tool_id=t.id AND o.game_id=? ORDER BY t.sort_order, t.id",
                (game_id,),
            ).fetchall(),
        )
    return [
        GameCompanionTool(
            **_companion_row(row),
            visible=bool(cast(object, row["visible"]))
            if row["visible"] is not None
            else bool(cast(object, row["show_on_all_games"])),
            overridden=row["visible"] is not None,
        )
        for row in rows
    ]


def get_companion_tool_overrides() -> dict[int, dict[str, bool]]:
    """Every game's own companion tool choices: game id to tool name to shown.

    Games without a choice are left out. For a pass over the whole library, in
    place of one get_game_companion_tools() call per game.
    """
    with closing(get_connection()) as conn:
        rows = cast(
            list[tuple[int, str, object]],
            conn.execute(
                "SELECT o.game_id, t.name, o.visible FROM game_companion_tools o JOIN companion_tools t ON t.id=o.tool_id ORDER BY t.sort_order, t.id"
            ).fetchall(),
        )
    overrides: dict[int, dict[str, bool]] = {}
    for game_id, name, visible in rows:
        overrides.setdefault(game_id, {})[str(name)] = bool(visible)
    return overrides


def set_game_companion_tool_override(
    game_id: int, tool_id: int, visible: object
) -> None:
    if visible is not None and not isinstance(visible, bool):
        raise ValueError(msg("internal.database.visible_must_true_false_or_null"))
    with closing(get_connection()) as conn:
        if visible is None:
            _ = conn.execute(
                "DELETE FROM game_companion_tools WHERE game_id=? AND tool_id=?",
                (game_id, tool_id),
            )
        else:
            _ = conn.execute(
                "INSERT INTO game_companion_tools (game_id, tool_id, visible) VALUES (?, ?, ?) ON CONFLICT(game_id, tool_id) DO UPDATE SET visible=excluded.visible",
                (game_id, tool_id, visible),
            )
        conn.commit()


def list_steam_shortcuts(account_id: str) -> list[dict[str, object]]:
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        rows = cast(
            list[sqlite3.Row],
            conn.execute(
                "SELECT * FROM steam_shortcuts WHERE account_id = ?", (account_id,)
            ).fetchall(),
        )
        return [
            {str(key): cast(object, row[key]) for key in row.keys()} for row in rows
        ]


def count_steam_shortcuts(account_id: str) -> tuple[int, int]:
    """Games with a shortcut in Steam now, and how many of them are not marked."""
    with closing(get_connection()) as conn:
        row = cast(
            tuple[int, int | None],
            conn.execute(
                """SELECT COUNT(*), SUM(COALESCE(games.steam_shortcut, 0) = 0)
                FROM steam_shortcuts JOIN games ON games.id = steam_shortcuts.game_id
                WHERE account_id = ?
                AND state IN ('linked', 'pending_update', 'pending_removal')""",
                (account_id,),
            ).fetchone(),
        )
    return row[0], row[1] or 0


def put_steam_shortcut(
    account_id: str, game_id: int, app_id: int | None, state: str, art_key: str = ""
) -> None:
    with closing(get_connection()) as conn:
        _ = conn.execute(
            """INSERT INTO steam_shortcuts(account_id, game_id, app_id, state, art_key)
            VALUES (?, ?, ?, ?, ?) ON CONFLICT(account_id, game_id) DO UPDATE SET
            app_id=excluded.app_id, state=excluded.state, art_key=excluded.art_key""",
            (account_id, game_id, app_id, state, art_key),
        )
        conn.commit()


def delete_steam_shortcut(account_id: str, game_id: int) -> None:
    with closing(get_connection()) as conn:
        _ = conn.execute(
            "DELETE FROM steam_shortcuts WHERE account_id = ? AND game_id = ?",
            (account_id, game_id),
        )
        conn.commit()


# Download queue (device-local; see core/downloads/queue.py)
DOWNLOAD_JOB_COLUMNS = (
    "id",
    "kind",
    "game_id",
    "title",
    "version",
    "position",
    "state",
    "reason",
    "error_code",
    "error_text",
    "error_message",
    "source",
    "bytes_done",
    "bytes_total",
    "retries",
    "retry_at",
    "created_at",
    "updated_at",
    "finished_at",
)
# Columns update_download_job may change; id, kind and created_at stay fixed.
_DOWNLOAD_JOB_UPDATABLE = frozenset(DOWNLOAD_JOB_COLUMNS) - {"id", "kind", "created_at"}


def list_download_jobs() -> list[dict[str, object]]:
    """Every saved download job, in queue order."""
    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        rows = cast(
            list[sqlite3.Row],
            conn.execute(
                "SELECT * FROM download_jobs ORDER BY position, created_at, id"
            ).fetchall(),
        )
    return [{str(key): cast(object, row[key]) for key in row.keys()} for row in rows]


def insert_download_job(job: Mapping[str, object]) -> None:
    """Add a job at the end of the queue unless `job` names a position."""
    values = {key: job[key] for key in DOWNLOAD_JOB_COLUMNS if key in job}
    now = time.time()
    _ = values.setdefault("created_at", now)
    _ = values.setdefault("updated_at", now)
    with closing(get_connection()) as conn:
        if "position" not in values:
            row = cast(
                tuple[int | None],
                conn.execute("SELECT MAX(position) FROM download_jobs").fetchone(),
            )
            values["position"] = (row[0] + 1) if row[0] is not None else 0
        columns = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        _ = conn.execute(
            f"INSERT INTO download_jobs ({columns}) VALUES ({marks})",
            tuple(values.values()),
        )
        conn.commit()


def update_download_job(job_id: str, fields: Mapping[str, object]) -> bool:
    """Change allowed columns of one job; False when no such job exists."""
    values = {
        key: value for key, value in fields.items() if key in _DOWNLOAD_JOB_UPDATABLE
    }
    unknown = set(fields) - _DOWNLOAD_JOB_UPDATABLE
    if unknown:
        raise ValueError(
            msg(
                "internal.database.unknown_download_job_fields",
                names=msg_list(sorted(unknown)),
            )
        )
    _ = values.setdefault("updated_at", time.time())
    assignments = ", ".join(f"{key} = ?" for key in values)
    with closing(get_connection()) as conn:
        cursor = conn.execute(
            f"UPDATE download_jobs SET {assignments} WHERE id = ?",
            (*values.values(), job_id),
        )
        conn.commit()
        return cursor.rowcount > 0


def reorder_download_jobs(job_ids: Sequence[str]) -> None:
    """Put the named jobs first, in the given order; the rest follow in their old order."""
    with closing(get_connection()) as conn:
        existing = [
            str(row[0])
            for row in cast(
                list[tuple[object]],
                conn.execute(
                    "SELECT id FROM download_jobs ORDER BY position, created_at, id"
                ).fetchall(),
            )
        ]
        known = set(existing)
        named = list(dict.fromkeys(job_id for job_id in job_ids if job_id in known))
        rest = [job_id for job_id in existing if job_id not in set(named)]
        _ = conn.executemany(
            "UPDATE download_jobs SET position = ? WHERE id = ?",
            [(index, job_id) for index, job_id in enumerate(named + rest)],
        )
        conn.commit()


def delete_download_job(job_id: str) -> bool:
    with closing(get_connection()) as conn:
        cursor = conn.execute("DELETE FROM download_jobs WHERE id = ?", (job_id,))
        conn.commit()
        return cursor.rowcount > 0


def _normalize_health_game_ids(values: Sequence[object]) -> list[int]:
    seen: set[int] = set()
    cleaned: list[int] = []
    for raw in values:
        if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
            if raw not in seen:
                seen.add(raw)
                cleaned.append(raw)
    return cleaned


def _decode_health_game_ids(raw: object) -> list[int]:
    if not isinstance(raw, str) or not raw.strip():
        return []
    try:
        parsed = cast(object, json.loads(raw))
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    return _normalize_health_game_ids(cast(list[object], parsed))


def _read_source_health_conn(
    conn: sqlite3.Connection, *, prune_missing_games: bool
) -> list[SourceHealthRow]:
    rows = cast(
        list[tuple[str, str, str, str, str, str, str, str, str, int]],
        conn.execute(
            """
            SELECT site, operation, state, code, first_failed_at, last_failed_at,
                   last_success_at, retry_at, game_ids, pending
            FROM source_health
            ORDER BY site, operation
            """
        ).fetchall(),
    )
    existing_ids: set[int] | None = None
    if prune_missing_games and rows:
        existing_ids = {
            int(row[0])
            for row in cast(
                list[tuple[int]], conn.execute("SELECT id FROM games").fetchall()
            )
        }
    result: list[SourceHealthRow] = []
    for (
        site,
        operation,
        state,
        code,
        first_failed_at,
        last_failed_at,
        last_success_at,
        retry_at,
        game_ids_raw,
        pending_int,
    ) in rows:
        game_ids = _decode_health_game_ids(game_ids_raw)
        if existing_ids is not None:
            game_ids = [gid for gid in game_ids if gid in existing_ids]
        result.append(
            {
                "site": str(site),
                "operation": str(operation),
                "state": str(state),
                "code": str(code),
                "first_failed_at": str(first_failed_at),
                "last_failed_at": str(last_failed_at),
                "last_success_at": str(last_success_at),
                "retry_at": str(retry_at),
                "game_ids": game_ids,
                "pending": bool(pending_int),
            }
        )
    return result


def get_source_health(
    *,
    connection: sqlite3.Connection | None = None,
    prune_missing_games: bool = True,
) -> list[SourceHealthRow]:
    """Read all device-local source health rows, dropping deleted game IDs."""
    if connection is not None:
        return _read_source_health_conn(
            connection, prune_missing_games=prune_missing_games
        )
    with closing(get_connection()) as conn:
        return _read_source_health_conn(conn, prune_missing_games=prune_missing_games)


def _write_source_health_conn(
    conn: sqlite3.Connection,
    outcomes: Sequence[SourceHealthOutcome],
    *,
    bulk: bool,
) -> bool:
    for outcome in outcomes:
        site = outcome["site"].strip().lower()
        operation = outcome["operation"].strip().lower()
        if not site or not operation:
            continue
        state = outcome["state"].strip()
        now = outcome["at"].strip() or utc_now_iso()
        if not state:
            _ = conn.execute(
                """
                INSERT INTO source_health (
                    site, operation, state, code, first_failed_at,
                    last_failed_at, last_success_at, retry_at, game_ids, pending
                )
                VALUES (?, ?, '', '', '', '', ?, '', '[]', 0)
                ON CONFLICT(site, operation) DO UPDATE SET
                    state = '',
                    code = '',
                    first_failed_at = '',
                    last_failed_at = '',
                    last_success_at = excluded.last_success_at,
                    retry_at = '',
                    game_ids = '[]',
                    pending = 0
                """,
                (site, operation, now),
            )
            continue
        existing = cast(
            tuple[str, str, str, str, int] | None,
            conn.execute(
                """
                SELECT state, first_failed_at, last_failed_at, last_success_at, pending
                FROM source_health
                WHERE site = ? AND operation = ?
                """,
                (site, operation),
            ).fetchone(),
        )
        from core.sources.health import is_new_failure, next_pending

        prev_state = str(existing[0]) if existing else ""
        prev_first = str(existing[1]) if existing else ""
        prev_last_failed = str(existing[2]) if existing else ""
        prev_last_success = str(existing[3]) if existing else ""
        prev_pending = bool(existing[4]) if existing else False
        previous_row: dict[str, object] | None = (
            {
                "state": prev_state,
                "last_failed_at": prev_last_failed,
                "last_success_at": prev_last_success,
                "pending": prev_pending,
            }
            if existing
            else None
        )
        is_new = is_new_failure(prev_state, prev_last_failed, prev_last_success, state)
        first_failed_at = now if (is_new or not prev_first) else prev_first
        pending_int = 1 if next_pending(previous_row, state, bulk=bulk) else 0
        game_ids_json = json.dumps(_normalize_health_game_ids(outcome["game_ids"]))
        _ = conn.execute(
            """
            INSERT INTO source_health (
                site, operation, state, code, first_failed_at,
                last_failed_at, last_success_at, retry_at, game_ids, pending
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(site, operation) DO UPDATE SET
                state = excluded.state,
                code = excluded.code,
                first_failed_at = excluded.first_failed_at,
                last_failed_at = excluded.last_failed_at,
                last_success_at = excluded.last_success_at,
                retry_at = excluded.retry_at,
                game_ids = excluded.game_ids,
                pending = excluded.pending
            """,
            (
                site,
                operation,
                state,
                outcome["code"].strip(),
                first_failed_at,
                now,
                prev_last_success,
                outcome["retry_at"].strip(),
                game_ids_json,
                pending_int,
            ),
        )
    pending_row = cast(
        tuple[int] | None,
        conn.execute(
            "SELECT 1 FROM source_health WHERE pending != 0 LIMIT 1"
        ).fetchone(),
    )
    return pending_row is not None


def write_source_health(
    outcomes: Sequence[SourceHealthOutcome],
    *,
    bulk: bool = True,
    connection: sqlite3.Connection | None = None,
) -> bool:
    """Write the outcomes of one update check in one transaction.

    Returns whether any row in `source_health` is pending after the write.
    """
    if connection is not None:
        return _write_source_health_conn(connection, outcomes, bulk=bulk)
    with closing(get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        return _write_source_health_conn(conn, outcomes, bulk=bulk)


def mark_source_health_seen(*, connection: sqlite3.Connection | None = None) -> int:
    """Clear `pending` on every `source_health` row; returns rows updated."""
    if connection is not None:
        cursor = connection.execute(
            "UPDATE source_health SET pending = 0 WHERE pending != 0"
        )
        return cursor.rowcount
    with closing(get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        cursor = conn.execute("UPDATE source_health SET pending = 0 WHERE pending != 0")
        return cursor.rowcount


def repick_latest_for_sites(sites: Collection[str]) -> list[int]:
    """Write again the legacy columns of games with a thread or link on `sites`.

    Called after sites were turned on or off in Settings, or a backup or sync
    changed that setting (design D11). Returns the games that changed.
    """
    from core.sources.identity import game_identities_for
    from core.sources.state import resolve_latest

    wanted = set(sites)
    changed: list[int] = []
    if not wanted:
        return changed
    with closing(get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        game_ids = [
            int(row[0])
            for row in cast(
                list[tuple[int]], conn.execute("SELECT id FROM games").fetchall()
            )
        ]
        for game_id, refs in game_identities_for(game_ids, connection=conn).items():
            if any(ref.site in wanted for ref in refs) and resolve_latest(
                game_id, connection=conn, lc_choice_changed=True
            ):
                changed.append(game_id)
    return changed


def _read_policy_settings() -> dict[str, object]:
    """Read shared and device-local provider/network policy settings in one query."""
    # Never seed the process-wide policy cache from a caller's older settings snapshot.
    placeholders = ", ".join("?" for _ in ALL_POLICY_SETTINGS)
    with closing(get_connection()) as conn:
        try:
            rows = cast(
                list[tuple[str, str]],
                conn.execute(
                    f"SELECT key, value FROM settings WHERE key IN ({placeholders})",
                    ALL_POLICY_SETTINGS,
                ).fetchall(),
            )
        except sqlite3.OperationalError as exc:
            # Before schema initialization there are no stored preferences.
            if str(exc) == "no such table: settings":
                return {}
            raise
    return {key: value for key, value in rows}


# `core.source_choices` reads the effective provider and network policy here.
register_policy_reader(_read_policy_settings, lambda: DB_PATH)
register_setting_io(get_setting, modify_setting)

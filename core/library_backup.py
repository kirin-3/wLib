# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import json
import base64
import hashlib
import math
import secrets
import ntpath
import os
import re
import sqlite3
import tempfile
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, UTC
from typing import Literal, cast

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from core.backup_format import (
    BACKUP_FORMAT,
    BACKUP_FORMAT_VERSION,
    ENCRYPTED_FORMAT,
    SQLITE_INTEGER_MAX,
    BackupValidationError,
)
from core import (
    database,
    discover_hidden,
    discover_searches,
    discover_seen,
    discover_taste,
    display_server,
    gamescope,
    lewdcorner,
    nwjs_versions,
    own_covers,
    play_history,
    runner_scripts,
    source_tags,
)
from core.database import (
    DEFAULT_PLAY_STATUS,
    DISCOVER_HIDDEN_SETTING,
    DISCOVER_SEARCHES_SETTING,
    DISCOVER_SEEN_UNTIL_SETTING,
    DISCOVER_TASTE_SETTING,
    GENERAL_SETTINGS_KEYS,
    ONBOARDING_FINISHED_STATES,
    RPGMAKER_LINUX_RUNNER_SETTING,
    get_all_games,
    get_connection,
    get_play_history,
    replace_game_links,
    normalize_launch_mode,
    normalize_play_status,
)
from core.f95_rating import parse_f95_rating_text_count
from core.f95zone import (
    extract_thread_id,
    normalize_thread_url,
    thread_match_key,
    thread_urls_match,
)
from core.host_platform import is_windows
from core.play_history import valid_uid
from core.store_links import MATCHABLE_SOURCES, coerce_store_links
from core.download_policy import (
    DOWNLOAD_POLICY_COLUMN,
    DOWNLOAD_POLICY_SETTING,
    encode_download_policy,
    encode_global_download_policy,
    normalize_download_policy,
)
from core.tracking_policy import (
    TRACKING_POLICY_COLUMN,
    TRACKING_POLICY_SETTING,
    encode_global_policy,
    encode_tracking_policy,
    normalize_tracking_policy,
)
from core.gallery_choice import (
    GALLERY_CHOICE_COLUMN,
    encode_gallery_choice,
    normalize_gallery_choice,
)
from core.source_tags import normalize_source_tags
from core.update_frequency import FREQUENCY_SETTING, LEGACY_FREQUENCY_SETTING
from core.launch_commands import COMMAND_MAX
from core.messages import msg, msg_count
from core.series import SERIES_NAME_MAX, SERIES_ORDER_MAX, clean_series_text
from core.metadata_preferences import (
    FIELD_ORDER_SETTING,
    encode_field_orders,
    normalize_field_choices,
    normalize_field_orders,
    normalize_personal_fields,
)
from core.source_choices import (
    SOURCES_OFF_SETTING,
    forget_sites_off,
    normalize_sources_off,
    sites_off,
)
from core.thread_details import (
    BASELINE_COLUMN,
    THREAD_DETAIL_FIELDS,
    normalize_baseline,
)
from core.thread_details import column_value as thread_detail_column_value

__all__ = [
    "BACKUP_FORMAT",
    "BACKUP_FORMAT_VERSION",
    "ENCRYPTED_FORMAT",
    "BackupValidationError",
]

SCRYPT_N = 131072
SYNC_SECTIONS = ("metadata", "user_state", "settings_general")

SECTION_COVERS = "covers"
SECTION_METADATA = "metadata"
SECTION_USER_STATE = "user_state"
SECTION_LAUNCH_CONFIG = "launch_config"
SECTION_EXECUTABLE_PATHS = "executable_paths"
SECTION_LAUNCH_TARGETS = "launch_targets"
SECTION_SETTINGS_GENERAL = "settings_general"
SECTION_SETTINGS_PATHS = "settings_paths"

SUPPORTED_SECTIONS = (
    SECTION_USER_STATE,
    SECTION_LAUNCH_CONFIG,
    SECTION_EXECUTABLE_PATHS,
    SECTION_LAUNCH_TARGETS,
    SECTION_SETTINGS_GENERAL,
    SECTION_SETTINGS_PATHS,
)
DEFAULT_EXPORT_SECTIONS = (
    SECTION_USER_STATE,
    SECTION_LAUNCH_CONFIG,
    SECTION_EXECUTABLE_PATHS,
    SECTION_LAUNCH_TARGETS,
    SECTION_SETTINGS_GENERAL,
)
SUPPORTED_IMPORT_SECTIONS = (SECTION_METADATA, *SUPPORTED_SECTIONS, SECTION_COVERS)

METADATA_FIELDS = (
    "title",
    "developer",
    "engine",
    "tags",
    "tags_user_edited",
    "f95_tags",
    "user_f95_tags",
    # The last LC, DLsite and VNDB tag lists, so imported tags merge right.
    "source_tags",
    # The tag contributor policy and the user's explicit tag edits: objects,
    # `{}` for an explicit policy reset, null when never written (older wLib
    # ignores both keys and an older file without them keeps these).
    source_tags.TAG_POLICY_COLUMN,
    source_tags.TAG_EDITS_COLUMN,
    # The gallery choice (core/artwork.py): an object, `{}` for an explicit
    # return to automatic, null when never written. The device's content
    # switches stay out of every file.
    GALLERY_CHOICE_COLUMN,
    # The version and status tracking policy (core/tracking_policy.py): an
    # object, `{}` for an explicit clear, null when never written. Only the
    # intent travels; what each source reported stays on the device.
    TRACKING_POLICY_COLUMN,
    # The download source order and purchase preference
    # (core/download_policy.py): an object, `{}` for an explicit clear, null
    # when never written. DLsite sign-in and purchases stay on the device.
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
    *database.THREAD_STATE_COLUMNS,
    database.THREAD_STATES_AT_COLUMN,
    "cover_image_path",
    "screenshots",
    *THREAD_DETAIL_FIELDS,
    *database.MANUAL_DETAIL_FIELDS,
    "personal_bookmarks",
    database.METADATA_LOCKED_COLUMN,
    database.LOCKED_FIELDS_COLUMN,
    # Kept with the details so the catalog never overwrites restored edits.
    BASELINE_COLUMN,
    "primary_source",
    "ignored_sources",
    # The default listing chosen per provider: an object, `{}` for an explicit
    # clear, null when never chosen (older wLib ignores the key).
    database.SOURCE_LISTINGS_COLUMN,
    # Field preferences: the source each field follows (an object) and the
    # fields copied as personal values (a list). `{}` / `[]` clear them, null
    # means never written (older wLib ignores both keys).
    database.FIELD_CHOICES_COLUMN,
    database.PERSONAL_FIELDS_COLUMN,
    # Catalog match review choices (wLib 1.1.0 ignores both keys).
    database.MATCH_EXCLUDED_COLUMN,
    database.MATCH_REJECTIONS_COLUMN,
    "links",
)
USER_STATE_FIELDS = (
    "block_network",
    "html_player",
    "display_server",
    "ownership",
    "play_status",
    "finished_version",
    # Blank: not known. An older file without the key keeps the local date.
    "completed_at",
    "last_played_version",
    "skipped_version",
    database.UPDATE_CHECKS_OFF_COLUMN,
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
    # library-features: wLib 1.1.0 ignores both keys (it reads fixed lists).
    "series",
    "series_order",
)
LAUNCH_CONFIG_FIELDS = (
    "command_line_args",
    "easyrpg_mode",
    # wLib 2.0.0 and older ignore both keys (they read fixed lists).
    "runner_scripts",
    "nwjs_version",
    "gamemode",
    "mangohud",
    "gamescope",
    *gamescope.GAME_OVERRIDE_COLUMNS,
    "html_player",
    "launch_mode",
    "run_japanese_locale",
    "run_wayland",
    "display_server",
    "auto_inject_ce",
    "sandbox_enabled",
    "block_network",
    "custom_prefix",
    "proton_version",
    "save_path_override",
    # library-features: never synced; an import marks a changed command for
    # review (`launch_commands_review`, device-local, never exported).
    "pre_launch_command",
    "post_exit_command",
)
COMMAND_FIELDS = ("pre_launch_command", "post_exit_command")
EXECUTABLE_PATH_FIELDS = ("exe_path",)
LAUNCH_TARGET_FIELDS = (
    "label",
    "exe_path",
    "sort_order",
    "version",
    "install_root",
    "version_kind",
    "launch_mode",
    "created_at",
    "updated_at",
)
PLAY_SESSION_FIELDS = ("version", "started_at", "ended_at", "duration_seconds")
PATH_SETTINGS_KEYS = (
    "proton_path",
    "wine_prefix_path",
    RPGMAKER_LINUX_RUNNER_SETTING,
    "urm_rpa_path",
    "library_folder",
    "library_folders",
    "library_folder_pattern",
    "downloads_folder",
    "download_detection_enabled",
    "sandboxie_custom_path",
    "locale_emulator_path",
    # EasyRPG Player and its RTP folders (core/easyrpg.py).
    "easyrpg_player_path",
    "easyrpg_rtp_2000",
    "easyrpg_rtp_2003",
    # Global launch commands: exported here, never synced, reviewed on import.
    "pre_launch_command",
    "post_exit_command",
)
BOOLEAN_SETTINGS_KEYS = frozenset(
    {
        "enable_logging",
        *lewdcorner.LC_SETTINGS,
        "download_detection_enabled",
        "sandbox_new_games",
        "block_network_new_games",
        "gamemode_enabled",
        "mangohud_enabled",
        "gamescope_enabled",
        "html_builtin_player",
        "web_player_devtools",
        "f95_list_tag_colors_seeded",
        "source_tags_enabled",
        "backup_saves_on_version_switch",
        "auto_backup_saves",
        database.STATS_SETTING,
    }
)
# Exported with the path settings but not filesystem paths, so never host-checked.
NON_PATH_SETTINGS_KEYS = frozenset(
    {
        "library_folder_pattern",
        "download_detection_enabled",
        "pre_launch_command",
        "post_exit_command",
    }
)

BOOLEAN_GAME_FIELDS = (
    "thread_completed",
    "tags_user_edited",
    "run_japanese_locale",
    "run_wayland",
    "auto_inject_ce",
    "sandbox_enabled",
    "block_network",
    "is_favorite",
    database.METADATA_LOCKED_COLUMN,
    database.MATCH_EXCLUDED_COLUMN,
    database.UPDATE_CHECKS_OFF_COLUMN,
)
INTEGER_GAME_FIELDS = ("playtime_seconds",)
REAL_GAME_FIELDS = (
    "rating_graphics",
    "rating_story",
    "rating_fappability",
    "rating_gameplay",
)
TIMESTAMP_GAME_FIELDS = (
    "last_played",
    "last_installed_at",
    "date_added",
    "completed_at",
)
IMPORTABLE_GAME_FIELDS = (
    *(field for field in METADATA_FIELDS if field != "links"),
    *USER_STATE_FIELDS,
    *(field for field in LAUNCH_CONFIG_FIELDS if field not in USER_STATE_FIELDS),
    *EXECUTABLE_PATH_FIELDS,
)


def derive_backup_key(passphrase: str, salt: bytes) -> bytes:
    if not passphrase:
        raise BackupValidationError(
            msg("sync.panel.enter_a_passphrase"), "passphrase_required"
        )
    return hashlib.scrypt(
        passphrase.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=8,
        p=1,
        dklen=32,
        maxmem=256 * 1024 * 1024,
    )


def _header_bytes(envelope: Mapping[str, object]) -> bytes:
    return json.dumps(
        {
            key: envelope[key]
            for key in ("format", "format_version", "kdf", "cipher", "nonce")
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def encrypted_backup_salt(envelope: Mapping[str, object]) -> bytes:
    version = envelope.get("format_version")
    if isinstance(version, int) and version > 1:
        raise BackupValidationError(
            msg("backup.message.encrypted_file_needs_newer"),
            "unsupported_format_version",
        )
    try:
        kdf = _coerce_mapping(envelope.get("kdf"))
        salt = base64.b64decode(str(kdf.get("salt", "")), validate=True)
        nonce = base64.b64decode(str(envelope.get("nonce", "")), validate=True)
        if (
            envelope.get("format") != ENCRYPTED_FORMAT
            or version != 1
            or envelope.get("cipher") != "AES-256-GCM"
            or kdf
            != {
                "name": "scrypt",
                "salt": kdf.get("salt"),
                "n": SCRYPT_N,
                "r": 8,
                "p": 1,
            }
            or len(salt) != 16
            or len(nonce) != 12
        ):
            raise ValueError(msg("internal.library_backup.invalid_encryption_header"))
        return salt
    except (ValueError, TypeError) as exc:
        raise BackupValidationError(
            msg("backup.message.file_could_not_decrypted"), "decrypt_failed"
        ) from exc


def encrypt_library_backup(
    backup: Mapping[str, object],
    passphrase: str | None = None,
    *,
    key: bytes | None = None,
    salt: bytes | None = None,
) -> dict[str, object]:
    salt = salt if salt is not None else secrets.token_bytes(16)
    key = key if key is not None else derive_backup_key(passphrase or "", salt)
    if len(key) != 32 or len(salt) != 16:
        raise BackupValidationError(
            msg("backup.message.invalid_encryption_key"), "decrypt_failed"
        )
    nonce = secrets.token_bytes(12)
    envelope: dict[str, object] = {
        "format": ENCRYPTED_FORMAT,
        "format_version": 1,
        "kdf": {
            "name": "scrypt",
            "salt": base64.b64encode(salt).decode("ascii"),
            "n": SCRYPT_N,
            "r": 8,
            "p": 1,
        },
        "cipher": "AES-256-GCM",
        "nonce": base64.b64encode(nonce).decode("ascii"),
    }
    plaintext = json.dumps(backup, ensure_ascii=False).encode("utf-8")
    envelope["ciphertext"] = base64.b64encode(
        AESGCM(key).encrypt(nonce, plaintext, _header_bytes(envelope))
    ).decode("ascii")
    return envelope


def decrypt_library_backup(
    envelope: Mapping[str, object],
    passphrase: str | None = None,
    *,
    key: bytes | None = None,
) -> dict[str, object]:
    salt = encrypted_backup_salt(envelope)
    if key is None and passphrase is None:
        raise BackupValidationError(
            msg("backup.message.enter_passphrase_for_file"), "passphrase_required"
        )
    key = key if key is not None else derive_backup_key(passphrase or "", salt)
    try:
        nonce = base64.b64decode(str(envelope["nonce"]), validate=True)
        ciphertext = base64.b64decode(
            str(envelope.get("ciphertext", "")), validate=True
        )
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, _header_bytes(envelope))
        payload = cast(object, json.loads(plaintext))
    except (InvalidTag, ValueError, TypeError, KeyError) as exc:
        raise BackupValidationError(
            msg("backup.message.file_could_not_decrypted"), "decrypt_failed"
        ) from exc
    return validate_library_backup(payload)


def _coerce_mapping(value: object) -> dict[str, object]:
    if not isinstance(value, Mapping):
        return {}
    return {
        str(key): item for key, item in cast(Mapping[object, object], value).items()
    }


def _coerce_sequence(value: object) -> list[object]:
    if isinstance(value, str) or not isinstance(value, Sequence):
        return []
    return list(value)


def _coerce_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return value != 0
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _coerce_non_negative_int(value: object) -> int:
    try:
        result = max(0, int(float(str(value or 0))))
    except (TypeError, ValueError, OverflowError):
        return 0
    # Values beyond SQLite's INTEGER range would fail at bind time.
    return result if result <= SQLITE_INTEGER_MAX else 0


def _coerce_float(value: object) -> float:
    try:
        result = float(str(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not math.isfinite(result):
        return 0.0
    return result


def _coerce_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        items = cast(list[object], value)
        return ", ".join(str(item).strip() for item in items if str(item).strip())
    return str(value)


def _normalize_identity_text(value: object) -> str:
    return " ".join(str(value or "").strip().lower().split())


def _section_option(options: Mapping[str, object] | None) -> tuple[bool, object]:
    option_map = _coerce_mapping(options or {})
    for key in ("sections", "selected_sections", "include_sections"):
        if key in option_map:
            return True, option_map.get(key)
    return False, None


def _select_sections(
    options: Mapping[str, object] | None,
    *,
    default_sections: Sequence[str],
    available_sections: Sequence[str] | None = None,
    supported_sections: Sequence[str] = SUPPORTED_SECTIONS,
    reject_empty_selection: bool = False,
) -> set[str]:
    supported = set(supported_sections)
    if available_sections is not None:
        supported &= set(available_sections)

    has_section_option, raw_sections = _section_option(options)
    selected: set[str]

    if not has_section_option:
        selected = set(default_sections)
    else:
        selected = set()
        if isinstance(raw_sections, Mapping):
            section_map = cast(Mapping[object, object], raw_sections)
            for key, enabled in section_map.items():
                if _coerce_bool(enabled):
                    selected.add(str(key))
        else:
            selected.update(str(section) for section in _coerce_sequence(raw_sections))

    selected &= supported
    if reject_empty_selection and has_section_option and not selected:
        raise BackupValidationError(
            msg("backup.page.select_at_least_one_section"), "empty_selection"
        )
    return selected


def _pick_fields(
    source: Mapping[str, object], fields: Sequence[str]
) -> dict[str, object]:
    return {field: source.get(field, "") for field in fields}


def _game_section(game: Mapping[str, object], section: str) -> dict[str, object]:
    return _coerce_mapping(game.get(section))


def _get_settings_payload(keys: Sequence[str]) -> dict[str, str]:
    if not keys:
        return {}

    placeholders = ",".join("?" for _ in keys)
    with closing(get_connection()) as conn:
        cursor = conn.cursor()
        _ = cursor.execute(
            f"SELECT key, value FROM settings WHERE key IN ({placeholders})",
            tuple(keys),
        )
        rows = cast(list[tuple[object, object]], cursor.fetchall())

    values = {str(key): str(value) for key, value in rows}
    return {key: values.get(key, "") for key in keys}


# Older rows store local time without an offset; export them with this
# device's offset so another time zone reads the same moment.
_TIME_FIELDS = (
    "last_played",
    "last_installed_at",
    "date_added",
    "completed_at",
    "created_at",
    "updated_at",
    "started_at",
    "ended_at",
)


def _zone_times(record: dict[str, object]) -> dict[str, object]:
    for field in _TIME_FIELDS:
        if field in record:
            record[field] = database.with_local_offset(record[field])
    return record


# True beside a blank `cover_image_path` when the game has no cover link at all.
# Without the key (an older wLib, or a cover that only its computer can show)
# a blank link is unknown and never clears one. Older wLib ignores the key.
COVER_CLEARED_KEY = "cover_image_cleared"


def _portable_metadata(game: Mapping[str, object]) -> dict[str, object]:
    from core.artwork import temporary_artwork_url

    metadata = _pick_fields(game, METADATA_FIELDS)
    if not _coerce_text(metadata.get("cover_image_path")).strip():
        metadata[COVER_CLEARED_KEY] = True
    if temporary_artwork_url(metadata.get("cover_image_path")):
        metadata["cover_image_path"] = ""
    images = metadata.get("screenshots")
    if isinstance(images, list):
        metadata["screenshots"] = [
            url for url in cast(list[object], images) if not temporary_artwork_url(url)
        ]
    baseline = metadata.get(BASELINE_COLUMN)
    if isinstance(baseline, str) and "?" in baseline:
        fields = _coerce_mapping(
            cast(object, json.loads(normalize_baseline(baseline) or "{}"))
        )
        if temporary_artwork_url(fields.get("cover_image_path")):
            del fields["cover_image_path"]
            metadata[BASELINE_COLUMN] = json.dumps(fields, ensure_ascii=False)
    return metadata


def build_library_backup(
    options: Mapping[str, object] | None = None,
    *,
    app_version: str = "",
) -> dict[str, object]:
    sections = _select_sections(options, default_sections=DEFAULT_EXPORT_SECTIONS)
    games: list[dict[str, object]] = []

    play_totals, sessions_by_game = (
        get_play_history() if SECTION_USER_STATE in sections else ({}, {})
    )
    # One read for the whole library: a connection per game costs about 1 ms each.
    tool_overrides = (
        database.get_companion_tool_overrides()
        if SECTION_LAUNCH_CONFIG in sections
        else {}
    )
    for game in get_all_games():
        exported_game: dict[str, object] = {
            "metadata": _portable_metadata(game),
        }
        sync_uid = valid_uid(game.get("sync_uid"))
        if sync_uid:
            exported_game["uid"] = sync_uid
        if SECTION_USER_STATE in sections:
            # Totals from the same read as the sessions, so the two agree.
            played = {**game, **play_totals.get(int(str(game["id"])), {})}
            user_state = _zone_times(_pick_fields(played, USER_STATE_FIELDS))
            user_state["play_sessions"] = [
                _zone_times(_pick_fields(session, PLAY_SESSION_FIELDS))
                for session in sessions_by_game.get(int(str(game["id"])), [])
            ]
            exported_game[SECTION_USER_STATE] = user_state
        if SECTION_LAUNCH_CONFIG in sections:
            launch_config = _pick_fields(game, LAUNCH_CONFIG_FIELDS)
            launch_config["companion_tools"] = tool_overrides.get(
                int(str(game["id"])), {}
            )
            exported_game[SECTION_LAUNCH_CONFIG] = launch_config
        if SECTION_EXECUTABLE_PATHS in sections:
            exported_game[SECTION_EXECUTABLE_PATHS] = _pick_fields(
                game, EXECUTABLE_PATH_FIELDS
            )
        if SECTION_LAUNCH_TARGETS in sections:
            targets = _coerce_sequence(game.get("launch_targets"))
            exported_game[SECTION_LAUNCH_TARGETS] = [
                _zone_times(_pick_fields(_coerce_mapping(target), LAUNCH_TARGET_FIELDS))
                for target in targets
            ]
            exported_game["default_target_label"] = _coerce_text(
                game.get("default_target_label")
            ).strip()
            exported_game["default_launch_mode"] = (
                database.normalize_target_launch_mode(game.get("default_launch_mode"))
            )
            # Only while the default is a part without the installed release.
            part_version = database.default_part_version(game)
            if part_version is not None:
                exported_game["default_part_version"] = part_version
        games.append(exported_game)

    backup: dict[str, object] = {
        "format": BACKUP_FORMAT,
        "format_version": BACKUP_FORMAT_VERSION,
        "exported_at": database.local_now_iso(),
        "app": {"name": "wLib", "version": app_version},
        "selected_sections": sorted(sections),
        "games": games,
    }

    settings: dict[str, object] = {}
    if SECTION_SETTINGS_GENERAL in sections:
        settings["general"] = _get_settings_payload(GENERAL_SETTINGS_KEYS)
    if SECTION_SETTINGS_PATHS in sections:
        paths: dict[str, object] = dict(_get_settings_payload(PATH_SETTINGS_KEYS))
        # Read only: an import may hold the write lock while snapshotting.
        folders, default = database.read_library_folders()
        paths["library_folders"] = folders
        paths["library_folder"] = default
        paths["companion_tools"] = [
            _zone_times({key: value for key, value in tool.items() if key != "id"})
            for tool in database.list_companion_tools()
        ]
        settings["paths"] = paths
    if settings:
        backup["settings"] = settings
    if SECTION_USER_STATE in sections:
        # Older wLib ignores the key; under `games` it would import the
        # removed games as library games.
        with closing(get_connection()) as conn:
            cursor = conn.cursor()
            _ = cursor.execute("BEGIN")
            backup[play_history.BACKUP_KEY] = play_history.file_payload(cursor)
            conn.rollback()

    return backup


def _default_export_filename() -> str:
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"wlib-library-{timestamp}.json"


def _resolve_export_destination(destination_path: object) -> str:
    raw_path = str(destination_path or "").strip()
    if not raw_path:
        raise BackupValidationError(
            msg("backup.message.choose_where_to_save_json_export"),
            "missing_destination",
        )

    expanded = os.path.expanduser(raw_path)
    if os.path.isdir(expanded):
        expanded = os.path.join(expanded, _default_export_filename())
    elif not expanded.lower().endswith(".json"):
        expanded = f"{expanded}.json"

    parent_dir = os.path.dirname(expanded) or "."
    if not os.path.isdir(parent_dir):
        raise BackupValidationError(
            msg("backup.message.export_folder_does_not_exist", folder=parent_dir),
            "invalid_destination",
        )

    return expanded


def write_library_backup(
    destination_path: object,
    options: Mapping[str, object] | None = None,
    *,
    app_version: str = "",
    passphrase: str | None = None,
) -> dict[str, object]:
    output_path = _resolve_export_destination(destination_path)
    backup = build_library_backup(options, app_version=app_version)
    document = (
        encrypt_library_backup(backup, passphrase) if passphrase is not None else backup
    )
    parent_dir = os.path.dirname(output_path) or "."
    tmp_path: str | None = None

    try:
        fd, tmp_path = tempfile.mkstemp(
            prefix=".wlib-backup-", suffix=".tmp", dir=parent_dir
        )
        try:
            backup_file = os.fdopen(fd, "w", encoding="utf-8")
        except BaseException:
            os.close(fd)
            raise
        with backup_file:
            json.dump(document, backup_file, ensure_ascii=False, indent=2)
            _ = backup_file.write("\n")
            backup_file.flush()
            os.fsync(backup_file.fileno())
        os.replace(tmp_path, output_path)
    except OSError as exc:
        if tmp_path is not None:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise BackupValidationError(
            msg("backup.message.could_not_write_export_file", reason=exc),
            "write_failed",
        ) from exc
    except BaseException:
        if tmp_path is not None:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise

    return {
        "path": output_path,
        "selected_sections": backup["selected_sections"],
        "game_count": len(_coerce_sequence(backup.get("games"))),
        "encrypted": passphrase is not None,
    }


SYNC_SNAPSHOT_KEEP = 5
_SYNC_SNAPSHOT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-\d{6}Z\.json$")


def sync_snapshot_dir() -> str:
    return os.path.join(os.path.dirname(database.DB_PATH), "sync", "snapshots")


def sync_snapshot_path(name: object) -> str | None:
    """Path of a snapshot by its listed name, or None for any other name."""
    text = str(name or "")
    if not _SYNC_SNAPSHOT_RE.match(text):
        return None
    return os.path.join(sync_snapshot_dir(), text)


def _snapshot_name(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H-%M-%S-%fZ") + ".json"


def write_sync_snapshot(*, prune: bool = True, keep_empty: bool = False) -> str | None:
    """Save the whole local library before sync changes it; keep the last five.

    Returns the snapshot's name, or None when the library has no games (there
    is nothing to undo), unless keep_empty is set: a snapshot restore saves an
    empty library too, so the restore can be undone. With prune=False the caller prunes after its change
    commits, so a change that fails cannot push older snapshots out. The copy older wLib versions kept in
    `sync/last-local.json` moves into the list the first time.
    """
    folder = sync_snapshot_dir()
    os.makedirs(folder, exist_ok=True)
    legacy = os.path.join(os.path.dirname(folder), "last-local.json")
    if os.path.isfile(legacy):
        try:
            moment = datetime.fromtimestamp(os.path.getmtime(legacy), UTC)
            os.replace(legacy, os.path.join(folder, _snapshot_name(moment)))
        except OSError:
            pass
    if not keep_empty and not database.get_all_games():
        return None
    name = _snapshot_name(datetime.now(UTC))
    _ = write_library_backup(
        os.path.join(folder, name), {"sections": SUPPORTED_SECTIONS}
    )
    if prune:
        prune_sync_snapshots()
    return name


def prune_sync_snapshots() -> None:
    """Delete all but the newest five snapshots."""
    folder = sync_snapshot_dir()
    try:
        names = sorted(
            entry for entry in os.listdir(folder) if _SYNC_SNAPSHOT_RE.match(entry)
        )
    except OSError:
        return
    for old in names[:-SYNC_SNAPSHOT_KEEP]:
        try:
            os.remove(os.path.join(folder, old))
        except OSError:
            pass


def discard_sync_snapshot(name: str | None) -> None:
    """Delete a snapshot made for a sync change that did not happen."""
    if not name:
        return
    try:
        os.remove(os.path.join(sync_snapshot_dir(), name))
    except OSError:
        pass


def list_sync_snapshots() -> list[dict[str, object]]:
    """Snapshots newest first: name, UTC time, game count and size."""
    folder = sync_snapshot_dir()
    try:
        names = sorted(
            (entry for entry in os.listdir(folder) if _SYNC_SNAPSHOT_RE.match(entry)),
            reverse=True,
        )
    except OSError:
        return []
    snapshots: list[dict[str, object]] = []
    for name in names:
        path = os.path.join(folder, name)
        try:
            backup = load_library_backup(path)
            size = os.path.getsize(path)
        except (BackupValidationError, OSError):
            continue
        stamp = datetime.strptime(name[: -len(".json")], "%Y-%m-%dT%H-%M-%S-%fZ")
        snapshots.append(
            {
                "name": name,
                "created_at": stamp.replace(tzinfo=UTC)
                .isoformat(timespec="seconds")
                .replace("+00:00", "Z"),
                "games": len(_coerce_sequence(backup.get("games"))),
                "bytes": size,
            }
        )
    return snapshots


def load_library_backup(
    path: object, passphrase: str | None = None
) -> dict[str, object]:
    backup_path = os.path.expanduser(str(path or "").strip())
    if not backup_path:
        raise BackupValidationError(
            msg("backup.message.choose_json_backup_file"), "missing_path"
        )
    if not os.path.isfile(backup_path):
        raise BackupValidationError(
            msg("backup.message.backup_file_does_not_exist"), "file_not_found"
        )

    try:
        # utf-8-sig also accepts a byte-order mark, which Windows editors add.
        with open(backup_path, encoding="utf-8-sig") as backup_file:
            payload = cast(object, json.load(backup_file))
    except json.JSONDecodeError as exc:
        raise BackupValidationError(
            msg("backup.message.backup_file_not_valid_json", reason=exc),
            "invalid_json",
        ) from exc
    except UnicodeError as exc:
        raise BackupValidationError(
            msg("backup.message.backup_file_not_valid_utf_8", reason=exc),
            "invalid_json",
        ) from exc
    except RecursionError as exc:
        raise BackupValidationError(
            msg("backup.message.backup_file_nested_too_deeply"),
            "invalid_json",
        ) from exc
    except OSError as exc:
        raise BackupValidationError(
            msg("backup.message.could_not_read_backup_file", reason=exc), "read_failed"
        ) from exc

    backup = _coerce_mapping(payload)
    if backup.get("format") == ENCRYPTED_FORMAT:
        return decrypt_library_backup(backup, passphrase)
    return validate_library_backup(payload)


def validate_library_backup(payload: object) -> dict[str, object]:
    backup = _coerce_mapping(payload)
    if not backup:
        raise BackupValidationError(
            msg("backup.message.backup_file_not_supported_wlib_export")
        )

    if backup.get("format") != BACKUP_FORMAT:
        raise BackupValidationError(
            msg("backup.message.backup_file_not_supported_wlib_export")
        )

    try:
        raw_version = backup.get("format_version", "0")
        if isinstance(raw_version, bool):
            raise ValueError("non-integer version")  # i18n-ignore: never shown
        if isinstance(raw_version, int):
            version = raw_version
        elif isinstance(raw_version, float):
            if not raw_version.is_integer():
                raise ValueError("non-integer version")  # i18n-ignore: never shown
            version = int(raw_version)
        else:
            text = str(raw_version or "0").strip()
            if "." in text:
                float_value = float(text)
                if not float_value.is_integer():
                    raise ValueError("non-integer version")  # i18n-ignore: never shown
                version = int(float_value)
            else:
                version = int(text)
    except (ValueError, TypeError, OverflowError) as exc:
        raise BackupValidationError(
            msg("internal.library_backup.backup_format_version_invalid")
        ) from exc

    if version > BACKUP_FORMAT_VERSION:
        raise BackupValidationError(
            msg("backup.message.backup_created_by_newer_wlib_format"),
            "unsupported_format_version",
        )
    if version < 1:
        raise BackupValidationError(
            msg("internal.library_backup.backup_format_version_invalid")
        )

    games = backup.get("games")
    if not isinstance(games, list):
        raise BackupValidationError(
            msg("backup.message.backup_file_does_not_contain_game")
        )

    for index, raw_game in enumerate(cast(list[object], games), start=1):
        game = _coerce_mapping(raw_game)
        metadata = _game_section(game, SECTION_METADATA)
        if not any(
            isinstance(metadata.get(field), str) and str(metadata[field]).strip()
            for field in ("title", "f95_url", "lc_url")
        ):
            raise BackupValidationError(
                msg("backup.message.game_record_must_contain_title", number=index)
            )
        try:
            _ = lewdcorner.validated_thread_url(metadata.get("lc_url"))
            _ = lewdcorner.normalize_mode(metadata.get("lc_mode"))
        except ValueError as exc:
            raise BackupValidationError(
                msg("backup.message.game_record", number=index, reason=exc)
            ) from exc
        if SECTION_LAUNCH_TARGETS in game:
            targets = game[SECTION_LAUNCH_TARGETS]
            if not isinstance(targets, list) or any(
                _normalize_launch_target(target) is None
                for target in cast(list[object], targets)
            ):
                raise BackupValidationError(
                    msg(
                        "backup.message.game_record_has_invalid_launch_targets",
                        number=index,
                    )
                )

    return backup


def _backup_game_carries_section(game: Mapping[str, object], section: str) -> bool:
    """True when a game record actually carries data for a backup section."""
    if section not in game:
        return False
    if section == SECTION_LAUNCH_TARGETS:
        # An empty list carries no targets; treating it as data would clear
        # local targets on import.
        return bool(_coerce_sequence(game[section]))
    return bool(_coerce_mapping(game[section]))


def _available_backup_sections(
    backup: Mapping[str, object], *, source_covers: bool = False
) -> list[str]:
    selected = set(
        str(section) for section in _coerce_sequence(backup.get("selected_sections"))
    )
    games = [_coerce_mapping(game) for game in _coerce_sequence(backup.get("games"))]
    available: list[str] = []
    if any(_game_section(game, SECTION_METADATA) for game in games):
        available.append(SECTION_METADATA)

    # Backups written by other tools may omit the section manifest; a section
    # the file actually carries stays importable instead of being dropped.
    for section in SUPPORTED_SECTIONS:
        if section in selected or any(
            _backup_game_carries_section(game, section) for game in games
        ):
            available.append(section)

    settings = _coerce_mapping(backup.get("settings"))
    if "general" in settings and SECTION_SETTINGS_GENERAL not in available:
        available.append(SECTION_SETTINGS_GENERAL)
    if "paths" in settings and SECTION_SETTINGS_PATHS not in available:
        available.append(SECTION_SETTINGS_PATHS)

    if source_covers and any(game.get("cover_file") for game in games):
        available.append(SECTION_COVERS)
    return available


def _local_games() -> list[dict[str, object]]:
    return [
        {str(key): value for key, value in game.items()} for game in get_all_games()
    ]


def _local_link_keys(game: Mapping[str, object]) -> set[tuple[str, str]]:
    links = game.get("links")
    if not isinstance(links, list):
        return set()
    keys: set[tuple[str, str]] = set()
    for link in cast(list[object], links):
        if isinstance(link, dict):
            row = cast(dict[str, object], link)
            source, identity = row.get("source"), row.get("id")
            if isinstance(source, str) and isinstance(identity, str):
                keys.add((source, identity))
    return keys


def _fallback_identity_key(game_metadata: Mapping[str, object]) -> tuple[str, str]:
    return (
        _normalize_identity_text(game_metadata.get("title")),
        _normalize_identity_text(game_metadata.get("developer")),
    )


class _LocalGameIndex:
    """Local games grouped by every identity an imported game can match on.

    Built once per import so matching each imported game is a few lookups
    instead of a scan (with URL parsing) of the whole library. Each group
    keeps the library's order, which decides ties.
    """

    def __init__(self, local_games: Sequence[Mapping[str, object]]) -> None:
        self.order: dict[int, int] = {}
        self.by_uid: dict[str, list[Mapping[str, object]]] = {}
        self.by_thread: dict[str, list[Mapping[str, object]]] = {}
        self.by_lc_thread: dict[str, list[Mapping[str, object]]] = {}
        self.by_link: dict[tuple[str, str], list[Mapping[str, object]]] = {}
        self.by_identity: dict[tuple[str, str], list[Mapping[str, object]]] = {}
        self.by_title: dict[str, list[Mapping[str, object]]] = {}
        for position, game in enumerate(local_games):
            self.order[id(game)] = position
            uid = game.get("sync_uid")
            if isinstance(uid, str) and uid:
                self.by_uid.setdefault(uid, []).append(game)
            key = thread_match_key(game.get("f95_url"))
            if key:
                self.by_thread.setdefault(key, []).append(game)
            lc_key = lewdcorner.extract_thread_id(game.get("lc_url"))
            if lc_key:
                self.by_lc_thread.setdefault(lc_key, []).append(game)
            for link_key in _local_link_keys(game):
                self.by_link.setdefault(link_key, []).append(game)
            identity = _fallback_identity_key(game)
            self.by_identity.setdefault(identity, []).append(game)
            self.by_title.setdefault(identity[0], []).append(game)

    def linked(self, keys: set[tuple[str, str]]) -> list[Mapping[str, object]]:
        found: dict[int, Mapping[str, object]] = {}
        for key in keys:
            for game in self.by_link.get(key, ()):
                found[id(game)] = game
        return sorted(found.values(), key=lambda game: self.order[id(game)])


class _ThreadOwners:
    """Which row holds each thread during an import transaction.

    Answers what find_matching_game_row would (the lowest id whose URL names
    the same thread) from one read of the table, updated as rows are written,
    instead of re-reading and re-parsing every URL for each imported game.
    """

    def __init__(
        self, cursor: sqlite3.Cursor, column: Literal["f95_url", "lc_url"]
    ) -> None:
        self._match_key: Callable[[object], str] = (
            thread_match_key if column == "f95_url" else lewdcorner.extract_thread_id
        )
        self._ids: dict[str, set[int]] = {}
        self._keys: dict[int, str] = {}
        rows = cast(
            list[sqlite3.Row],
            cursor.execute(
                f"SELECT id, {column} FROM games WHERE {column} IS NOT NULL AND TRIM({column}) != ''"
            ).fetchall(),
        )
        for row in rows:
            self.set(int(str(cast(object, row["id"]))), cast(object, row[column]))

    def set(self, game_id: int, url: object) -> None:
        old = self._keys.pop(game_id, "")
        if old:
            self._ids[old].discard(game_id)
        key = self._match_key(url)
        if key:
            self._keys[game_id] = key
            self._ids.setdefault(key, set()).add(game_id)

    def owner(self, url: object) -> int | None:
        ids = self._ids.get(self._match_key(url))
        return min(ids) if ids else None


def _match_imported_game(
    imported_game: Mapping[str, object],
    local_games: Sequence[Mapping[str, object]],
    *,
    sync: bool = False,
    index: _LocalGameIndex | None = None,
) -> dict[str, object]:
    if index is None:
        index = _LocalGameIndex(local_games)
    metadata = _game_section(imported_game, "metadata")
    title = _coerce_text(metadata.get("title")).strip()
    f95_url = normalize_thread_url(metadata.get("f95_url"))
    lc_id = lewdcorner.extract_thread_id(metadata.get("lc_url"))
    f95_matches = index.by_thread.get(thread_match_key(f95_url), [])
    lc_matches = index.by_lc_thread.get(lc_id, [])
    incoming_links = sorted(
        {
            (link["source"], link["id"])
            for link in coerce_store_links(metadata.get("links"))
            if link["source"] in MATCHABLE_SOURCES
        }
    )
    # Local links are already normalized database rows, indexed once.
    linked_games = index.linked(set(incoming_links)) if incoming_links else []

    def link_allowed(local: Mapping[str, object]) -> bool:
        # A store identity never matches a local game with another thread
        # on the same site (wLib 1.1.0's rule, kept as it was).
        return (
            not local.get("f95_url")
            or (not f95_url and bool(lc_id))
            or thread_urls_match(local.get("f95_url"), f95_url)
        ) and (not local.get("lc_url") or not lc_id)

    # Every identity counts the same after the sync identity (equal-identity
    # matching): the local games each one names.
    hits: dict[str, set[int]] = {}
    if f95_matches:
        hits["f95_url"] = {int(str(game["id"])) for game in f95_matches}
    if lc_matches:
        hits["lc_url"] = {int(str(game["id"])) for game in lc_matches}
    thread_matches = {game_id for ids in hits.values() for game_id in ids}
    if thread_matches:
        for site, identity in incoming_links:
            ids = {
                int(str(game["id"]))
                for game in index.by_link.get((site, identity), ())
                if link_allowed(game)
            }
            if ids:
                _ = hits.setdefault(f"link:{site}", set()).update(ids)
    matched_ids = {game_id for ids in hits.values() for game_id in ids}
    # Identities that name different local games: the F95 and the LC thread
    # (as in wLib 1.1.0), or a store link that names a game no thread names.
    identity_conflict = (
        "f95_url" in hits and "lc_url" in hits and len(thread_matches) > 1
    ) or bool(matched_ids - thread_matches)
    # Sync can resolve an identity conflict by UID. Manual imports still
    # report it as ambiguous and skip the record.
    sync_uid = valid_uid(imported_game.get("uid"))
    if sync_uid and (sync or not identity_conflict):
        # Stored values are already lowercase hex (generated or validated).
        uid_matches = index.by_uid.get(sync_uid, [])
        if len(uid_matches) == 1:
            match: dict[str, object] = {
                "status": "matched",
                "game": imported_game,
                "local_id": int(str(uid_matches[0].get("id", 0))),
                "match_type": "sync_uid",
            }
            if identity_conflict:
                # A mirror must keep the other local identity owners even
                # when the UID tells us which row to update.
                match["candidate_ids"] = sorted(matched_ids)
            return match
    if identity_conflict:
        only_threads = set(hits) <= {"f95_url", "lc_url"}
        return {
            "status": "ambiguous",
            "game": imported_game,
            "title": title,
            "reason": msg("backup.message.f95_and_lewdcorner_threads_match_different")
            if only_threads
            else msg("backup.message.games_threads_and_store_links_match"),
            "candidate_count": len(matched_ids),
            "candidate_ids": sorted(matched_ids),
            "thread_conflict": True,
        }
    if len(matched_ids) == 1:
        return {
            "status": "matched",
            "game": imported_game,
            "local_id": next(iter(matched_ids)),
            "match_type": next(iter(hits)),
        }
    if len(thread_matches) > 1:
        return {
            "status": "ambiguous",
            "game": imported_game,
            "title": title,
            "reason": msg("backup.message.multiple_local_games_share_thread_identity"),
            "candidate_count": len(thread_matches),
            "candidate_ids": sorted(thread_matches),
        }

    title_key, developer_key = _fallback_identity_key(metadata)

    link_match: dict[str, object] = {}
    if len(linked_games) > 1:
        link_match = {
            "status": "ambiguous",
            "game": imported_game,
            "title": title,
            "reason": msg("backup.message.multiple_local_games_share_store_identity"),
            "candidate_count": len(linked_games),
            "candidate_ids": [game["id"] for game in linked_games],
        }
    elif len(linked_games) == 1:
        linked_game = linked_games[0]
        if link_allowed(linked_game):
            site = next(
                (
                    site
                    for site, identity in incoming_links
                    if linked_game in index.by_link.get((site, identity), ())
                ),
                "",
            )
            link_match = {
                "status": "matched",
                "game": imported_game,
                "local_id": int(str(linked_game["id"])),
                "match_type": f"link:{site}",
            }

    if link_match:
        return link_match
    if lc_id:
        return {"status": "new", "game": imported_game, "title": title}
    if f95_url:
        # The thread is not in this library, but the same game may have been
        # added manually with matching title and developer and no URL yet.
        # Only those URL-less copies are merged; two different threads that
        # share a title and developer stay separate entries.
        url_less_matches = [
            game
            for game in index.by_identity.get((title_key, developer_key), [])
            if not _coerce_text(game.get("f95_url")).strip() and not game.get("lc_url")
        ]
        if len(url_less_matches) == 1:
            return {
                "status": "matched",
                "game": imported_game,
                "local_id": int(str(url_less_matches[0].get("id", 0))),
                "match_type": "title_developer",
            }
        if len(url_less_matches) > 1:
            return {
                "status": "ambiguous",
                "game": imported_game,
                "title": title,
                "reason": msg("backup.message.same_title_and_developer"),
                "candidate_count": len(url_less_matches),
                "candidate_ids": [game["id"] for game in url_less_matches],
            }
        return {"status": "new", "game": imported_game, "title": title}

    # Manually added games have no developer; their executable identifies them.
    exe_key = _coerce_text(
        _game_section(imported_game, SECTION_EXECUTABLE_PATHS).get("exe_path")
    ).strip()
    second_key = "developer" if developer_key else "executable"
    if title_key and (developer_key or exe_key or sync):
        fallback_matches = [
            game
            for game in index.by_identity.get((title_key, developer_key), [])
            if (
                developer_key
                or sync
                or _coerce_text(game.get("exe_path")).strip() == exe_key
            )
        ]
        if len(fallback_matches) == 1:
            return {
                "status": "matched",
                "game": imported_game,
                "local_id": int(str(fallback_matches[0].get("id", 0))),
                "match_type": f"title_{second_key}",
            }
        if len(fallback_matches) > 1:
            return {
                "status": "ambiguous",
                "game": imported_game,
                "title": title,
                "reason": (
                    msg("backup.message.same_title_and_developer")
                    if developer_key
                    else msg("backup.message.same_title_and_executable")
                ),
                "candidate_count": len(fallback_matches),
                "candidate_ids": [game["id"] for game in fallback_matches],
            }

    if title_key and not developer_key and not sync:
        # The record carries no usable identity beyond its title (for example an
        # export without executable paths), or its executable matches no local
        # game while the same-title local copies have none either (for example a
        # game created by an import that left executable paths unchecked). Match
        # it when exactly one local game has that title so re-importing never
        # duplicates the game. Local games with their own thread URL, developer
        # or a different executable are never merged on title alone.
        title_matches = [
            game
            for game in index.by_title.get(title_key, [])
            if not _coerce_text(game.get("f95_url")).strip()
            and not game.get("lc_url")
            and not _coerce_text(game.get("developer")).strip()
            and (not exe_key or not _coerce_text(game.get("exe_path")).strip())
        ]
        if len(title_matches) == 1:
            return {
                "status": "matched",
                "game": imported_game,
                "local_id": int(str(title_matches[0].get("id", 0))),
                "match_type": "title",
            }
        if len(title_matches) > 1:
            return {
                "status": "ambiguous",
                "game": imported_game,
                "title": title,
                "reason": msg("backup.message.same_title"),
                "candidate_count": len(title_matches),
                "candidate_ids": [game["id"] for game in title_matches],
            }

    return {"status": "new", "game": imported_game, "title": title}


def _build_import_plan(
    backup: Mapping[str, object], *, sync: bool = False
) -> list[dict[str, object]]:
    local_games = _local_games()
    index = _LocalGameIndex(local_games)
    plan = [
        _match_imported_game(_coerce_mapping(game), local_games, sync=sync, index=index)
        for game in _coerce_sequence(backup.get("games"))
    ]
    _release_duplicate_claims(plan)
    return plan


# Strength of a claim on a local row when two imported games claim one row.
# A sync identity names one game, and so does a thread: one library never
# holds two games with the same F95 or LC thread (unique indexes). A store
# link (`link:<site>`) does not: two games of one library can share a DLsite
# code, so a store-link claim stays as weak as a title fallback here, as in
# wLib 1.1.0, and loses a row that another claim keeps. Each identity still
# counts the same when one imported game is matched (`_match_imported_game`).
_MATCH_STRENGTH = {"sync_uid": 3, "f95_url": 2, "lc_url": 2}
_WEAK_MATCH_STRENGTH = 1


def _match_strength(match_type: object) -> int:
    return _MATCH_STRENGTH.get(str(match_type or ""), _WEAK_MATCH_STRENGTH)


def _release_duplicate_claims(plan: list[dict[str, object]]) -> None:
    """Stop two different imported games from merging into one local row.

    Each imported game is matched on its own, so a remote game without a
    thread URL can fall back onto the same local game that another imported
    game claims by sync identity or thread. Applying both would let the second
    overwrite the first. A repeated thread (same URL) still merges by design;
    every other weak claim on a row someone else keeps becomes a new game, and
    so does a thread claim with another sync identity on a row a UID keeps.
    When no UID keeps the row, a thread claim with another sync identity
    that shares no thread with the kept claim (for example the F95 and the
    LewdCorner thread of one local game) is a different game too.
    Among only weak claims, the one titled exactly like the local game keeps
    the match (the first in plan order on a tie).
    """
    claims: dict[int, list[dict[str, object]]] = {}
    for item in plan:
        if item.get("status") == "matched":
            claims.setdefault(int(str(item.get("local_id", 0))), []).append(item)

    def strength(entry: Mapping[str, object]) -> int:
        return _match_strength(entry.get("match_type"))

    def title(entry: Mapping[str, object]) -> str:
        game = _coerce_mapping(entry.get("game"))
        return _coerce_text(_game_section(game, "metadata").get("title")).strip()

    def uid(entry: Mapping[str, object]) -> str:
        return valid_uid(_coerce_mapping(entry.get("game")).get("uid"))

    def threads(entry: Mapping[str, object]) -> set[tuple[str, str]]:
        # Only threads: a shared store link does not make two synced games
        # one game (see `_MATCH_STRENGTH`).
        metadata = _game_section(_coerce_mapping(entry.get("game")), "metadata")
        keys = {
            ("f95", thread_match_key(normalize_thread_url(metadata.get("f95_url")))),
            ("lc", lewdcorner.extract_thread_id(metadata.get("lc_url"))),
        }
        return {key for key in keys if key[1]}

    for local_id, items in claims.items():
        if len(items) < 2:
            continue
        ranked = sorted(items, key=lambda entry: -strength(entry))
        if strength(ranked[0]) == _WEAK_MATCH_STRENGTH:
            local = database.get_game(local_id) or {}
            local_title = _coerce_text(local.get("title")).strip()
            # sorted() is stable, so plan order breaks ties.
            ranked.sort(key=lambda entry: title(entry) != local_title)
        keeper = ranked[0]
        owner_uid = uid(keeper) if keeper.get("match_type") == "sync_uid" else ""
        keeper_uid = uid(keeper)
        for item in ranked[1:]:
            # A thread claim from a game with another sync identity is a
            # different game: the row's own game moved that thread to it on
            # another device. It must not merge into the row the UID keeps.
            separate = bool(owner_uid) and uid(item) not in ("", owner_uid)
            if (
                not owner_uid
                and keeper_uid
                and uid(item) not in ("", keeper_uid)
                and strength(keeper) > _WEAK_MATCH_STRENGTH
                and strength(item) > _WEAK_MATCH_STRENGTH
                and not threads(item) & threads(keeper)
            ):
                # Two synced games each matched the row by another site's
                # thread; merging both would keep only the last one.
                separate = True
            if strength(item) > _WEAK_MATCH_STRENGTH and not separate:
                continue
            game = _coerce_mapping(item.get("game"))
            item_title = title(item)
            item.clear()
            item.update({"status": "new", "game": game, "title": item_title})
            if separate:
                item["separate"] = True


def _plan_cover_files(
    plan: list[dict[str, object]],
    sections: set[str],
    merge_mode: str,
    warnings: list[dict[str, object]],
) -> dict[int, str]:
    from core.game_covers import validate_cover_file

    covers: dict[int, str] = {}
    if SECTION_COVERS not in sections:
        return covers
    for item in plan:
        if item.get("status") == "ambiguous":
            continue
        game = _coerce_mapping(item.get("game"))
        path = _coerce_text(game.get("cover_file"))
        if not path:
            continue
        if merge_mode == "fill_missing" and item.get("status") == "matched":
            local = database.get_game(int(str(item["local_id"])))
            if local and local.get("cover_local"):
                continue
        try:
            _ = validate_cover_file(path)
        except (OSError, ValueError) as exc:
            title = _coerce_text(_game_section(game, SECTION_METADATA).get("title"))
            warnings.append(
                {
                    "type": "invalid_cover",
                    "scope": "game",
                    "title": title,
                    "message": msg(
                        "backup.message.cover_skipped",
                        title=title or msg("common.message.game"),
                        reason=exc,
                    ),
                }
            )
        else:
            covers[id(item)] = path
    return covers


def _discard_cover_files(names: Sequence[str]) -> None:
    """Delete cover files without letting a locked file mask the import result."""
    from core.game_covers import delete_cover_file

    for name in names:
        try:
            delete_cover_file(name)
        except OSError as exc:
            print(f"[wLib] Failed to delete cover file {name!r}: {exc}")


def _path_warning(
    warnings: list[dict[str, object]],
    *,
    scope: str,
    field: str,
    path: object,
    title: str = "",
) -> None:
    path_text = _coerce_text(path).strip()
    if not path_text:
        return
    if os.path.exists(os.path.expanduser(path_text)):
        return
    warnings.append(
        {
            "type": "missing_path",
            "scope": scope,
            "field": field,
            "title": title,
            "path": path_text,
            "message": msg(
                "backup.message.does_not_exist_on_machine",
                field=field,
                path=path_text,
            ),
        }
    )


def _is_host_path_setting(value: str) -> bool:
    """False for a path written for the other OS, e.g. /home/... on Windows."""
    if "/" not in value and "\\" not in value:
        return True  # empty, or a bare command such as "wine"
    if is_windows():
        return bool(ntpath.splitdrive(value)[0])  # C:\... or \\server\share
    return value.startswith(("/", "~"))


def _build_backup_warnings(backup: Mapping[str, object]) -> list[dict[str, object]]:
    warnings: list[dict[str, object]] = []
    has_cover_reference = False

    for raw_game in _coerce_sequence(backup.get("games")):
        game = _coerce_mapping(raw_game)
        metadata = _game_section(game, "metadata")
        title = _coerce_text(metadata.get("title")).strip()
        if _coerce_text(metadata.get("cover_image_path")).strip():
            has_cover_reference = True

        invalid_sessions = _invalid_play_session_count(game)
        if invalid_sessions:
            warnings.append(
                {
                    "type": "invalid_play_session",
                    "scope": "game",
                    "title": title,
                    "message": msg_count(
                        "backup.message.invalid_play_sessions",
                        invalid_sessions,
                        title=title or msg("common.message.game"),
                    ),
                }
            )

        executable_paths = _game_section(game, SECTION_EXECUTABLE_PATHS)
        _path_warning(
            warnings,
            scope="game",
            field="exe_path",
            path=executable_paths.get("exe_path"),
            title=title,
        )

        launch_config = _game_section(game, SECTION_LAUNCH_CONFIG)
        for field in ("custom_prefix", "proton_version", "save_path_override"):
            _path_warning(
                warnings,
                scope="game",
                field=field,
                path=launch_config.get(field),
                title=title,
            )

        for raw_target in _coerce_sequence(game.get(SECTION_LAUNCH_TARGETS)):
            target = _coerce_mapping(raw_target)
            target_label = _coerce_text(target.get("label")).strip()
            target_title = f"{title}: {target_label}" if target_label else title
            _path_warning(
                warnings,
                scope="launch_target",
                field="exe_path",
                path=target.get("exe_path"),
                title=target_title,
            )
            install_root_text = _coerce_text(target.get("install_root")).strip()
            if install_root_text:
                if not _is_host_path_setting(install_root_text):
                    warnings.append(
                        {
                            "type": "foreign_path",
                            "scope": "launch_target",
                            "field": "install_root",
                            "title": target_title,
                            "path": install_root_text,
                            "message": msg(
                                "backup.message.install_root_not_valid_path",
                                path=install_root_text,
                            ),
                        }
                    )
                else:
                    _path_warning(
                        warnings,
                        scope="launch_target",
                        field="install_root",
                        path=install_root_text,
                        title=target_title,
                    )

    settings = _coerce_mapping(backup.get("settings"))
    path_settings = _coerce_mapping(settings.get("paths"))
    for key in PATH_SETTINGS_KEYS:
        if key in NON_PATH_SETTINGS_KEYS:
            continue
        # The default is one of the listed folders; warn about it once.
        if key == "library_folder" and "library_folders" in path_settings:
            continue
        values = (
            _folder_entries(path_settings.get(key))
            if key == "library_folders"
            else [path_settings.get(key)]
        )
        for value in values:
            path_text = _coerce_text(value).strip()
            if not _is_host_path_setting(path_text):
                warnings.append(
                    {
                        "type": "foreign_path",
                        "scope": "setting",
                        "field": key,
                        "title": "",
                        "path": path_text,
                        "message": msg(
                            "backup.message.not_valid_path_on_system",
                            field=key,
                            path=path_text,
                        ),
                    }
                )
                continue
            _path_warning(warnings, scope="setting", field=key, path=path_text)

    for raw in _coerce_sequence(path_settings.get("companion_tools")):
        tool = _backup_companion_tool(raw)
        if tool is None:
            warnings.append(
                {
                    "type": "invalid_companion_tool",
                    "scope": "settings",
                    "message": msg("backup.message.malformed_custom_tool_will_skipped"),
                }
            )
            continue
        args, _ = database.split_companion_arguments(str(tool["arguments"]))
        tool_path = args[0] if tool["kind"] == "command" else str(tool["path"])
        if is_windows():
            continue  # Kept as-is on Windows; custom tools only run on Linux.
        if not _is_host_path_setting(tool_path):
            warnings.append(
                {
                    "type": "non_host_companion_tool",
                    "scope": "settings",
                    "message": msg(
                        "backup.message.tool_path_for_another_host", name=tool["name"]
                    ),
                }
            )
        elif tool["kind"] != "command":
            _path_warning(
                warnings,
                scope="companion_tool",
                field="path",
                path=tool_path,
                title=str(tool["name"]),
            )

    if has_cover_reference:
        warnings.append(
            {
                "type": "cover_references",
                "scope": "library",
                "message": msg(
                    "backup.message.cover_references_included_but_image_files"
                ),
            }
        )

    if path_settings:
        warnings.append(
            {
                "type": "machine_specific_settings",
                "scope": "settings",
                "message": msg(
                    "backup.message.machine_specific_settings_paths_may_need"
                ),
            }
        )

    return warnings


def inspect_library_backup(
    path: object, passphrase: str | None = None
) -> dict[str, object]:
    backup = load_library_backup(path, passphrase)
    plan = _build_import_plan(backup)
    warnings = _build_backup_warnings(backup)
    ambiguous_games = [item for item in plan if item.get("status") == "ambiguous"]

    return {
        "manifest": {
            "format": backup.get("format"),
            "format_version": backup.get("format_version"),
            "exported_at": backup.get("exported_at", ""),
            "app": backup.get("app", {}),
            "selected_sections": backup.get("selected_sections", []),
        },
        "available_sections": _available_backup_sections(backup),
        "counts": {
            "companion_tools": sum(
                _backup_companion_tool(raw) is not None
                for raw in _coerce_sequence(
                    _coerce_mapping(
                        _coerce_mapping(backup.get("settings")).get("paths")
                    ).get("companion_tools")
                )
            ),
            "total_games": len(plan),
            "matched_games": sum(1 for item in plan if item.get("status") == "matched"),
            "new_games": sum(1 for item in plan if item.get("status") == "new"),
            "ambiguous_games": len(ambiguous_games),
            "removed_games": len(play_history.parse_file(backup).removed),
            "warnings": len(warnings),
        },
        "warnings": warnings,
        "ambiguous_games": [
            {
                "title": item.get("title", ""),
                "reason": item.get("reason", ""),
                "candidate_count": item.get("candidate_count", 0),
            }
            for item in ambiguous_games
        ],
    }


def _collections_json_text(value: object) -> str:
    # Backups carry membership as a JSON array; sync rows may hold JSON text.
    parsed_value: object = None
    if isinstance(value, str):
        try:
            parsed_value = cast(object, json.loads(value))
        except (ValueError, TypeError):
            parsed_value = None
    else:
        parsed_value = value
    names: list[str] = []
    if isinstance(parsed_value, list):
        for name in cast(list[object], parsed_value):
            if isinstance(name, str) and name.strip():
                names.append(name.strip())
    return json.dumps(names)


def _screenshots_json_text(value: object, *, limit: int = 20) -> str:
    parsed_value: object = None
    if isinstance(value, str):
        try:
            parsed_value = cast(object, json.loads(value))
        except (ValueError, TypeError):
            parsed_value = None
    else:
        parsed_value = value
    urls: list[str] = []
    if isinstance(parsed_value, list):
        for item in cast(list[object], parsed_value):
            if not isinstance(item, str):
                continue
            stripped = item.strip()
            if stripped.startswith(("https://", "http://")):
                urls.append(stripped)
                if len(urls) >= limit:
                    break
    return json.dumps(urls)


def _normalize_game_field(field: str, value: object) -> object:
    if field == "title":
        return (
            _coerce_text(value).strip() or "Imported Game"
        )  # i18n-ignore: saved with the game
    if field == "f95_url":
        return normalize_thread_url(value)
    if field == "lc_url":
        return lewdcorner.validated_thread_url(value)
    if field == "lc_mode":
        return lewdcorner.normalize_mode(value)
    if field == "latest_site":
        return lewdcorner.normalize_latest_site(value)
    if field == "lc_dismissed":
        dismissed = _coerce_text(value).strip()
        return (
            dismissed.lstrip("0") if dismissed.isascii() and dismissed.isdigit() else ""
        )
    if field in {"tags", "user_f95_tags"}:
        return _coerce_text(value)
    if field == "f95_tags":
        # NULL means "no F95 tag baseline yet", which is not an empty list.
        return None if value is None else _coerce_text(value)
    if field == "source_tags":
        # NULL means "no list from LC, DLsite or VNDB yet".
        return normalize_source_tags(value)
    if field == source_tags.TAG_POLICY_COLUMN:
        return source_tags.encode_tag_policy(source_tags.normalize_tag_policy(value))
    if field == source_tags.TAG_EDITS_COLUMN:
        return source_tags.encode_tag_edits(source_tags.normalize_tag_edits(value))
    if field == GALLERY_CHOICE_COLUMN:
        return encode_gallery_choice(normalize_gallery_choice(value))
    if field == TRACKING_POLICY_COLUMN:
        return encode_tracking_policy(normalize_tracking_policy(value))
    if field == DOWNLOAD_POLICY_COLUMN:
        return encode_download_policy(normalize_download_policy(value))
    if field == "rating_count":
        return database.coerce_rating_count(value)
    if field == "ownership":
        return database.parse_ownership(value)
    if field == "play_status":
        return normalize_play_status(value)
    if field in {"gamemode", "mangohud", "gamescope"}:
        return database.normalize_tool_override(value)
    if field in gamescope.GAME_OVERRIDE_COLUMNS:
        return gamescope.normalize_game_field(field, value)
    if field == "html_player":
        return database.normalize_html_player(value)
    if field == "display_server":
        return display_server.normalize_game_value(value)
    if field == "launch_mode":
        return normalize_launch_mode(value)
    if field == "easyrpg_mode":
        return database.normalize_easyrpg_mode(value)
    if field == "runner_scripts":
        return runner_scripts.normalize_scripts(value)
    if field == "nwjs_version":
        # None: not a version number, so the import keeps the local choice.
        return nwjs_versions.normalize_version(value)
    if field == "collections":
        return _collections_json_text(value)
    if field == "series":
        # A file never fails on a long name: keep what fits.
        return clean_series_text(_coerce_text(value))[:SERIES_NAME_MAX]
    if field == "series_order":
        return _coerce_text(value).strip()[:SERIES_ORDER_MAX]
    if field in COMMAND_FIELDS:
        # Kept as written (one line); it waits for review before it runs.
        return " ".join(_coerce_text(value).splitlines()).strip()[:COMMAND_MAX]
    if field == "note_links":
        return json.dumps(database.normalize_note_links(value))
    if field == "screenshots":
        return _screenshots_json_text(value)
    if field in THREAD_DETAIL_FIELDS:
        return thread_detail_column_value(field, value)
    if field in database.MANUAL_DETAIL_FIELDS:
        return database.coerce_manual_field(field, value)
    if field == "personal_bookmarks":
        return database.coerce_personal_bookmarks(value)
    if field == database.LOCKED_FIELDS_COLUMN:
        return database.encode_locked_fields(database.normalize_locked_fields(value))
    if field == BASELINE_COLUMN:
        # NULL means "never filled from the catalog".
        return normalize_baseline(value)
    if field == "primary_source":
        return database.normalize_primary_source(value)
    if field == "ignored_sources":
        return json.dumps(database.normalize_ignored_sources(value))
    if field == database.SOURCE_LISTINGS_COLUMN:
        return json.dumps(database.normalize_source_listings(value))
    if field == database.FIELD_CHOICES_COLUMN:
        return json.dumps(normalize_field_choices(value))
    if field == database.PERSONAL_FIELDS_COLUMN:
        return json.dumps(normalize_personal_fields(value))
    if field == database.MATCH_REJECTIONS_COLUMN:
        return json.dumps(database.normalize_match_rejections(value))
    if field in database.THREAD_STATE_COLUMNS:
        # NULL keeps the "not known yet" state.
        return database.coerce_thread_state(value)
    if field == database.THREAD_STATES_AT_COLUMN:
        return database.coerce_thread_states_at(value)
    if field in BOOLEAN_GAME_FIELDS:
        return 1 if _coerce_bool(value) else 0
    if field in INTEGER_GAME_FIELDS:
        return _coerce_non_negative_int(value)
    if field in REAL_GAME_FIELDS:
        return _coerce_float(value)
    if field == "completed_at":
        return _coerce_text(value).strip()
    if field in TIMESTAMP_GAME_FIELDS and value is None:
        return None
    return _coerce_text(value)


def _normalized_fields(
    source: Mapping[str, object], fields: Sequence[str]
) -> dict[str, object]:
    from core.metadata_locks import is_field_locked

    return {
        field: _screenshots_json_text(source[field], limit=256)
        if field == "screenshots" and is_field_locked(source, field)
        else _normalize_game_field(field, source.get(field))
        for field in fields
        if field in source
    }


def _import_fields_for_game(
    imported_game: Mapping[str, object],
    sections: set[str],
    *,
    include_metadata: bool,
) -> dict[str, object]:
    fields: dict[str, object] = {}
    if include_metadata:
        metadata_section = _game_section(imported_game, SECTION_METADATA)
        fields.update(_normalized_fields(metadata_section, METADATA_FIELDS))
        incoming_listings = metadata_section.get(database.SOURCE_LISTINGS_COLUMN)
        if not isinstance(incoming_listings, dict) or (
            incoming_listings and fields.get(database.SOURCE_LISTINGS_COLUMN) == "{}"
        ):
            # Only an explicit empty object clears the choices. A missing key,
            # null (never chosen) or an object with no usable entry keeps them.
            _ = fields.pop(database.SOURCE_LISTINGS_COLUMN, None)
        incoming_choices = metadata_section.get(database.FIELD_CHOICES_COLUMN)
        if not isinstance(incoming_choices, dict) or (
            incoming_choices and fields.get(database.FIELD_CHOICES_COLUMN) == "{}"
        ):
            # Same rule: a missing key or null keeps this device's choices.
            _ = fields.pop(database.FIELD_CHOICES_COLUMN, None)
        for column in (
            source_tags.TAG_POLICY_COLUMN,
            source_tags.TAG_EDITS_COLUMN,
            GALLERY_CHOICE_COLUMN,
        ):
            if not isinstance(metadata_section.get(column), dict):
                # A missing key or null (never written) keeps this device's value.
                _ = fields.pop(column, None)
        incoming_tracking = metadata_section.get(TRACKING_POLICY_COLUMN)
        if not isinstance(incoming_tracking, dict) or (
            incoming_tracking and fields.get(TRACKING_POLICY_COLUMN) == "{}"
        ):
            # Only an explicit empty object clears the tracking policy; a
            # missing key, null or wholly unknown sources keep this device's.
            _ = fields.pop(TRACKING_POLICY_COLUMN, None)
        incoming_download = metadata_section.get(DOWNLOAD_POLICY_COLUMN)
        if not isinstance(incoming_download, dict) or (
            incoming_download and fields.get(DOWNLOAD_POLICY_COLUMN) == "{}"
        ):
            # Only an explicit empty object clears the download policy; a
            # missing key, null or wholly unknown sites keep this device's.
            _ = fields.pop(DOWNLOAD_POLICY_COLUMN, None)
        incoming_personal = metadata_section.get(database.PERSONAL_FIELDS_COLUMN)
        if not isinstance(incoming_personal, list) or (
            incoming_personal and fields.get(database.PERSONAL_FIELDS_COLUMN) == "[]"
        ):
            # Only an explicit empty list clears the Copy markers.
            _ = fields.pop(database.PERSONAL_FIELDS_COLUMN, None)
        incoming_bookmarks = metadata_section.get("personal_bookmarks")
        if not isinstance(incoming_bookmarks, list) or (
            incoming_bookmarks and fields.get("personal_bookmarks") == "[]"
        ):
            # Only an explicit empty list is a deletion. A corrupt list with
            # no usable entries must not clear the local bookmarks.
            _ = fields.pop("personal_bookmarks", None)
        if database.METADATA_LOCKED_COLUMN in metadata_section and not (
            database.is_valid_imported_metadata_locked(
                metadata_section.get(database.METADATA_LOCKED_COLUMN)
            )
        ):
            _ = fields.pop(database.METADATA_LOCKED_COLUMN, None)
        if database.LOCKED_FIELDS_COLUMN in metadata_section:
            incoming_locked = metadata_section.get(database.LOCKED_FIELDS_COLUMN)
            if not isinstance(incoming_locked, list) or (
                incoming_locked and fields.get(database.LOCKED_FIELDS_COLUMN) == "[]"
            ):
                # Only an explicit empty list clears field locks; a corrupt or
                # unrecognized-only list keeps existing local locks intact.
                _ = fields.pop(database.LOCKED_FIELDS_COLUMN, None)
        # An empty title means the source could not read it, not a request to
        # clear the local title. New games still get the insert default.
        if not _coerce_text(
            _game_section(imported_game, SECTION_METADATA).get("title")
        ).strip():
            _ = fields.pop("title", None)
        # LC's engine "Other" is the engine F95 and wLib name "Others".
        engine = fields.get("engine")
        if isinstance(engine, str) and engine.strip() == "Other":
            fields["engine"] = "Others"  # i18n-ignore: saved with the game

    if SECTION_USER_STATE in sections:
        user_state = _game_section(imported_game, SECTION_USER_STATE)
        fields.update(_normalized_fields(user_state, USER_STATE_FIELDS))
        if not fields.get("ownership"):
            # Missing or invalid ownership in older data preserves local choice.
            _ = fields.pop("ownership", None)
        if fields.get("completed_at") and (
            play_history.moment(fields["completed_at"]) is None
        ):
            # Only a blank value clears the date, not one nobody can read.
            _ = fields.pop("completed_at")
        if not _coerce_text(fields.get("last_installed_at")).strip():
            _ = fields.pop("last_installed_at", None)
        if "rating_count" not in user_state and "rating" in user_state:
            metadata = _game_section(imported_game, SECTION_METADATA)
            has_f95 = bool(normalize_thread_url(metadata.get("f95_url")))
            fields["rating_count"] = (
                parse_f95_rating_text_count(fields.get("rating")) if has_f95 else None
            )
    if SECTION_LAUNCH_CONFIG in sections:
        launch_config = _game_section(imported_game, SECTION_LAUNCH_CONFIG)
        fields.update(_normalized_fields(launch_config, LAUNCH_CONFIG_FIELDS))
        if fields.get("nwjs_version", "") is None:
            _ = fields.pop("nwjs_version")
        if (
            _coerce_text(launch_config.get("runner_scripts")).strip()
            and not fields["runner_scripts"]
        ):
            # Only names a newer wLib knows: keep the local choice.
            _ = fields.pop("runner_scripts")
        override = fields.get("save_path_override")
        if isinstance(override, str) and override.strip():
            # Same rules as set_game_save_folder; an unusable path keeps the local value.
            from core.game_saves import GameSavesError, validate_save_override
            from core.save_backup_folder import protected_folders

            try:
                fields["save_path_override"] = validate_save_override(
                    override, protected_folders()
                )
            except GameSavesError:
                _ = fields.pop("save_path_override")
    if SECTION_EXECUTABLE_PATHS in sections:
        fields.update(
            _normalized_fields(
                _game_section(imported_game, SECTION_EXECUTABLE_PATHS),
                EXECUTABLE_PATH_FIELDS,
            )
        )

    return {
        key: value for key, value in fields.items() if key in IMPORTABLE_GAME_FIELDS
    }


def _insert_game(
    cursor: sqlite3.Cursor,
    fields: Mapping[str, object],
    *,
    apply_block_network_default: bool = False,
    game_id: int | None = None,
) -> int:
    """Add a game; `game_id` is the number it had here before, if it had one."""
    insert_fields = dict(fields)
    if (
        "f95_latest_version" not in fields
        and "latest_site" not in fields
        and normalize_thread_url(fields.get("f95_url"))
        and str(fields.get("latest_version") or "").strip()
    ):
        insert_fields["f95_latest_version"] = fields["latest_version"]
        insert_fields["latest_site"] = "f95"
    _ = insert_fields.setdefault(
        "title", "Imported Game"
    )  # i18n-ignore: saved with the game
    _ = insert_fields.setdefault("exe_path", "")
    insert_fields["ownership"] = database.resolve_ownership(
        insert_fields.get("ownership"), insert_fields.get("exe_path")
    )
    for column in ("f95_url", "lc_url", "lc_mode", "lc_dismissed"):
        _ = insert_fields.setdefault(column, "")
    _ = insert_fields.setdefault("play_status", DEFAULT_PLAY_STATUS)
    _ = insert_fields.setdefault("date_added", database.local_now_iso())
    explicit_sandbox = (
        _coerce_bool(insert_fields["sandbox_enabled"])
        if "sandbox_enabled" in insert_fields
        else None
    )
    explicit_network = (
        _coerce_bool(insert_fields["block_network"])
        if "block_network" in insert_fields
        else None
    )
    resolved_sandbox, resolved_network = database.resolve_new_game_isolation_defaults(
        sandbox_enabled=explicit_sandbox,
        block_network=explicit_network,
        cursor=cursor,
    )
    if "sandbox_enabled" not in insert_fields:
        insert_fields["sandbox_enabled"] = resolved_sandbox
    if apply_block_network_default and "block_network" not in insert_fields:
        insert_fields["block_network"] = resolved_network

    columns = [field for field in IMPORTABLE_GAME_FIELDS if field in insert_fields]
    values = tuple(insert_fields[field] for field in columns)
    if game_id is not None:
        columns = ["id", *columns]
        values = (game_id, *values)
    placeholders = ", ".join("?" for _ in columns)
    column_sql = ", ".join(columns)

    _ = cursor.execute(
        f"INSERT INTO games ({column_sql}) VALUES ({placeholders})",
        values,
    )
    return int(str(cursor.lastrowid))


def _adopt_sync_uid(cursor: sqlite3.Cursor, game_id: int, raw_uid: object) -> None:
    """Take the imported game's sync identity unless another row holds it."""
    sync_uid = valid_uid(raw_uid)
    if not sync_uid:
        return
    _ = cursor.execute(
        "SELECT 1 FROM games WHERE sync_uid = ? AND id != ? LIMIT 1",
        (sync_uid, game_id),
    )
    if cursor.fetchone() is None:
        _ = cursor.execute(
            "UPDATE games SET sync_uid = ? WHERE id = ?", (sync_uid, game_id)
        )


def _update_game_row(
    cursor: sqlite3.Cursor, game_id: int, fields: Mapping[str, object]
) -> None:
    safe_fields = {
        key: value for key, value in fields.items() if key in IMPORTABLE_GAME_FIELDS
    }
    if not safe_fields:
        return

    if "lc_url" in safe_fields:
        row = cast(
            sqlite3.Row | None,
            cursor.execute(
                "SELECT lc_url FROM games WHERE id = ? AND (lc_thread_completed IS NOT NULL OR lc_thread_completed_at IS NOT NULL)",
                (game_id,),
            ).fetchone(),
        )
        if row is not None:
            old_thread = lewdcorner.extract_thread_id(cast(object, row["lc_url"]))
            new_thread = lewdcorner.extract_thread_id(safe_fields["lc_url"])
            if old_thread != new_thread:
                safe_fields["lc_thread_completed"] = None
                safe_fields["lc_thread_completed_at"] = None

    if "f95_url" in safe_fields or "lc_url" in safe_fields:
        row = cast(
            sqlite3.Row | None,
            cursor.execute(
                "SELECT f95_url, lc_url FROM games WHERE id = ?", (game_id,)
            ).fetchone(),
        )
        if row is not None and any(
            new_thread != extract(cast(object, row[column]))
            for column, extract in (
                ("f95_url", extract_thread_id),
                ("lc_url", lewdcorner.extract_thread_id),
            )
            if (new_thread := extract(safe_fields.get(column)))
        ):
            # No check on this device has read the incoming thread.
            safe_fields[database.UPDATE_CHECKED_AT_COLUMN] = ""
            safe_fields[database.UPDATE_CHECK_FAILED_AT_COLUMN] = ""
            new_f95 = extract_thread_id(safe_fields.get("f95_url"))
            if new_f95 and new_f95 != extract_thread_id(cast(object, row["f95_url"])):
                safe_fields[database.F95_FULL_VERSION_COLUMN] = None

    if "exe_path" in safe_fields and "ownership" not in safe_fields:
        row = cast(
            sqlite3.Row | None,
            cursor.execute(
                "SELECT ownership, exe_path FROM games WHERE id = ?",
                (game_id,),
            ).fetchone(),
        )
        if row is not None and not database.parse_ownership(
            cast(object, row["ownership"])
        ):
            was_installed = database.is_installed_path(cast(object, row["exe_path"]))
            now_installed = database.is_installed_path(safe_fields["exe_path"])
            if was_installed != now_installed:
                safe_fields["ownership"] = database.OWNERSHIP_OWNED

    set_clause = ", ".join(f"{key} = ?" for key in safe_fields)
    values = tuple(safe_fields.values()) + (game_id,)
    _ = cursor.execute(f"UPDATE games SET {set_clause} WHERE id = ?", values)


def _normalize_launch_target(raw_target: object) -> dict[str, object] | None:
    target = _coerce_mapping(raw_target)
    if not isinstance(target.get("label"), str) or not isinstance(
        target.get("exe_path"), str
    ):
        return None
    label = _coerce_text(target.get("label")).strip()
    exe_path = _coerce_text(target.get("exe_path")).strip()
    if not label or not exe_path:
        return None
    for optional_key in ("version", "install_root", "version_kind"):
        if (
            optional_key in target
            and target[optional_key] is not None
            and not isinstance(target[optional_key], str)
        ):
            return None
    has_version = "version" in target and target["version"] is not None
    has_install_root = "install_root" in target and target["install_root"] is not None
    has_version_kind = "version_kind" in target and target["version_kind"] is not None
    version = _coerce_text(target.get("version")).strip() if has_version else ""
    install_root = (
        _coerce_text(target.get("install_root")).strip() if has_install_root else ""
    )
    if install_root and not _is_host_path_setting(install_root):
        install_root = ""
    version_kind = (
        database.normalize_launch_target_version_kind(target.get("version_kind"))
        if has_version_kind
        else ""
    )
    # A mode that this wLib does not know counts as none; the target stays.
    has_launch_mode = target.get("launch_mode") is not None
    return {
        "label": label,
        "exe_path": exe_path,
        "launch_mode": database.normalize_target_launch_mode(target.get("launch_mode")),
        "_has_launch_mode": has_launch_mode,
        "sort_order": _coerce_non_negative_int(target.get("sort_order")),
        "version": version,
        "install_root": install_root,
        "version_kind": version_kind,
        "_has_version": has_version,
        "_has_install_root": has_install_root,
        "_has_version_kind": has_version_kind,
        "created_at": _coerce_text(target.get("created_at")).strip()
        or database.local_now_iso(),
        "updated_at": _coerce_text(target.get("updated_at")).strip()
        or database.local_now_iso(),
    }


def _replace_launch_targets(
    cursor: sqlite3.Cursor, game_id: int, imported_game: Mapping[str, object]
) -> None:
    if SECTION_LAUNCH_TARGETS not in imported_game:
        return
    targets = [
        _normalize_launch_target(target)
        for target in _coerce_sequence(imported_game.get(SECTION_LAUNCH_TARGETS))
    ]
    if any(target is None for target in targets):
        raise BackupValidationError(
            msg("internal.library_backup.invalid_launch_targets")
        )
    existing_rows = cast(
        list[sqlite3.Row],
        cursor.execute(
            "SELECT exe_path, version, install_root, version_kind, trial_root, trial_seconds, launch_mode FROM game_launch_targets WHERE game_id = ?",
            (game_id,),
        ).fetchall(),
    )
    existing_by_exe: dict[str, tuple[str, str, str, str, int, str]] = {}
    for row in existing_rows:
        exe = str(cast(object, row[0]) or "").strip()
        if exe and exe not in existing_by_exe:
            existing_by_exe[exe] = (
                str(cast(object, row[1]) or ""),
                str(cast(object, row[2]) or ""),
                database.normalize_launch_target_version_kind(cast(object, row[3])),
                str(cast(object, row[4]) or ""),
                max(0, int(str(cast(object, row[5]) or 0))),
                database.normalize_target_launch_mode(cast(object, row[6])),
            )
    _ = cursor.execute("DELETE FROM game_launch_targets WHERE game_id = ?", (game_id,))
    for target in targets:
        if target is None:
            continue
        exe_key = str(target["exe_path"])
        local = existing_by_exe.get(exe_key)
        version = (
            str(target["version"])
            if target["_has_version"]
            else (local[0] if local is not None else "")
        )
        install_root = (
            str(target["install_root"])
            if target["_has_install_root"]
            else (local[1] if local is not None else "")
        )
        version_kind = (
            str(target["version_kind"])
            if target["_has_version_kind"]
            else (local[2] if local is not None else "")
        )
        trial_root = local[3] if local is not None else ""
        trial_seconds = local[4] if local is not None else 0
        launch_mode = (
            str(target["launch_mode"])
            if target["_has_launch_mode"]
            else (local[5] if local is not None else "")
        )
        _ = cursor.execute(
            "INSERT INTO game_launch_targets (game_id, label, exe_path, sort_order, version, install_root, version_kind, trial_root, trial_seconds, launch_mode, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                game_id,
                target["label"],
                target["exe_path"],
                target["sort_order"],
                version,
                install_root,
                version_kind,
                trial_root,
                trial_seconds,
                launch_mode,
                target["created_at"],
                target["updated_at"],
            ),
        )


def _import_default_launch_mode(
    cursor: sqlite3.Cursor,
    game_id: int,
    imported_game: Mapping[str, object],
    *,
    keep_local: bool,
) -> None:
    """Set the default target's own launch mode. Older backups have no key."""
    raw_mode = imported_game.get("default_launch_mode")
    if raw_mode is None:
        return
    _ = cursor.execute(
        "UPDATE games SET default_launch_mode = ? WHERE id = ?"
        + (" AND default_launch_mode = ''" if keep_local else ""),
        (database.normalize_target_launch_mode(raw_mode), game_id),
    )


def _import_default_part(
    cursor: sqlite3.Cursor, game_id: int, imported_game: Mapping[str, object]
) -> None:
    """Set the default part's own version when its executable came with it."""
    part_version = imported_game.get("default_part_version")
    paths = _coerce_mapping(imported_game.get(SECTION_EXECUTABLE_PATHS))
    exe_path = _coerce_text(paths.get("exe_path")).strip()
    if not isinstance(part_version, str) or not exe_path:
        return
    # A kept local executable differs, so its version stays as it is.
    _ = cursor.execute(
        "UPDATE games SET default_part = ? WHERE id = ? AND TRIM(COALESCE(exe_path, '')) = ?",
        (database.encode_default_part(exe_path, part_version), game_id, exe_path),
    )


def _invalid_play_session_count(imported_game: Mapping[str, object]) -> int:
    state = _game_section(imported_game, SECTION_USER_STATE)
    if "play_sessions" not in state:
        return 0
    raw_sessions = state["play_sessions"]
    if not isinstance(raw_sessions, list):
        return 1
    return sum(
        1
        for raw in cast(list[object], raw_sessions)
        if play_history.parse_session(raw) is None
    )


def _replace_play_sessions(
    cursor: sqlite3.Cursor, game_id: int, imported_game: Mapping[str, object]
) -> None:
    """Replace a game's sessions with the imported ones.

    An invalid session is skipped (the preview warns about it) instead of
    failing the whole import. A game whose session list is not a list, or
    holds no valid session, keeps its local sessions.
    """
    state = _game_section(imported_game, SECTION_USER_STATE)
    if "play_sessions" not in state:
        return
    raw_sessions = state["play_sessions"]
    if not isinstance(raw_sessions, list):
        return
    sessions: list[tuple[object, ...]] = []
    for raw in cast(list[object], raw_sessions):
        session = play_history.parse_session(raw)
        if session is not None:
            sessions.append(
                (
                    game_id,
                    session.version,
                    session.started_at,
                    session.ended_at,
                    session.duration,
                )
            )
    if raw_sessions and not sessions:
        # Nothing usable came in; an empty replacement would wipe local history.
        return
    _ = cursor.execute("DELETE FROM play_sessions WHERE game_id = ?", (game_id,))
    _ = cursor.executemany(
        "INSERT INTO play_sessions (game_id, version, started_at, ended_at, duration_seconds) VALUES (?, ?, ?, ?, ?)",
        sessions,
    )


def _coerce_setting_value(key: str, raw: object) -> str:
    """Serialize a backup setting value without mangling foreign types.

    Exports store every setting as TEXT (JSON-encoded for lists). Foreign
    backups may use native JSON types instead: lists/dicts must be re-encoded
    as JSON (``_coerce_text`` would join a list with ", " and corrupt
    ``collections`` etc.), and booleans must use the strings the app reads
    (``str(True)`` is "True", and the notification toggle wants "on"/"off").
    """
    if key == runner_scripts.SETTING:
        return runner_scripts.normalize_scripts(raw)
    if isinstance(raw, (list, dict)):
        return json.dumps(raw, ensure_ascii=False)
    if key in COMMAND_FIELDS:
        return " ".join(_coerce_text(raw).splitlines()).strip()[:COMMAND_MAX]
    if key in lewdcorner.LC_SETTINGS:
        return "1" if _coerce_bool(raw) else "0"
    if key == lewdcorner.LC_PLUS_MODE:
        return lewdcorner.plus_mode(raw)
    if key in BOOLEAN_SETTINGS_KEYS:
        return "true" if _coerce_bool(raw) else "false"
    if key in gamescope.SETTINGS_DEFAULTS:
        # An unknown or invalid value imports as the default.
        return gamescope.normalize_setting(key, _coerce_text(raw))
    if key in ("update_notifications", "download_notifications"):
        if isinstance(raw, bool | int | float):
            return "on" if _coerce_bool(raw) else "off"
        if isinstance(raw, str):
            lowered = raw.strip().lower()
            if lowered in ("on", "true", "1", "yes"):
                return "on"
            if lowered in ("off", "false", "0", "no"):
                return "off"
    return _coerce_text(raw)


def _backup_companion_tool(raw: object) -> dict[str, object] | None:
    try:
        return database.normalize_companion_tool(
            _coerce_mapping(raw), validate_paths=False
        )
    except (ValueError, TypeError, OverflowError):
        return None


def _import_companion_tools(
    cursor: sqlite3.Cursor, backup: Mapping[str, object], merge_mode: str
) -> tuple[int, int]:
    paths = _coerce_mapping(_coerce_mapping(backup.get("settings")).get("paths"))
    updated = skipped = 0
    for raw in _coerce_sequence(paths.get("companion_tools")):
        tool = _backup_companion_tool(raw)
        if tool is None:
            skipped += 1
            continue
        command, _ = database.split_companion_arguments(str(tool["arguments"]))
        path = command[0] if tool["kind"] == "command" else str(tool["path"])
        # Windows keeps Linux tool data unchanged; tools only run on Linux.
        if not is_windows() and not _is_host_path_setting(path):
            skipped += 1
            continue
        row = cast(
            sqlite3.Row | None,
            cursor.execute(
                "SELECT id FROM companion_tools WHERE name=? COLLATE NOCASE",
                (tool["name"],),
            ).fetchone(),
        )
        if row is not None and merge_mode == "fill_missing":
            continue
        now = database.local_now_iso()
        if row is None:
            _ = cursor.execute(
                "INSERT INTO companion_tools (name, kind, path, arguments, show_on_all_games, sort_order, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (*tool.values(), now, now),
            )
        else:
            _ = cursor.execute(
                "UPDATE companion_tools SET name=?, kind=?, path=?, arguments=?, show_on_all_games=?, sort_order=?, updated_at=? WHERE id=?",
                (*tool.values(), now, row["id"]),
            )
        updated += 1
    return updated, skipped


def _import_companion_overrides(
    cursor: sqlite3.Cursor, game_id: int, game: Mapping[str, object], merge_mode: str
) -> None:
    config = _game_section(game, SECTION_LAUNCH_CONFIG)
    if "companion_tools" not in config or not isinstance(
        config["companion_tools"], Mapping
    ):
        return
    if merge_mode == "overwrite":
        _ = cursor.execute(
            "DELETE FROM game_companion_tools WHERE game_id=?", (game_id,)
        )
    for name, visible in _coerce_mapping(
        cast(object, config["companion_tools"])
    ).items():
        if not isinstance(visible, bool):
            continue
        row = cast(
            sqlite3.Row | None,
            cursor.execute(
                "SELECT id FROM companion_tools WHERE name=? COLLATE NOCASE", (name,)
            ).fetchone(),
        )
        if row is not None:
            _ = cursor.execute(
                "INSERT OR IGNORE INTO game_companion_tools (game_id, tool_id, visible) VALUES (?, ?, ?)",
                (game_id, row["id"], visible),
            )


def _folder_entries(raw: object) -> list[object]:
    if isinstance(raw, str):
        try:
            raw = cast(object, json.loads(raw))
        except ValueError:
            return []
    return list(cast(list[object], raw)) if isinstance(raw, list) else []


def _import_library_folders(
    cursor: sqlite3.Cursor,
    group: Mapping[str, object],
    merge_mode: str,
    mirror: bool = False,
) -> int:
    if "library_folders" not in group and "library_folder" not in group:
        return 0
    rows = dict(
        cursor.execute(
            "SELECT key, value FROM settings WHERE key IN ('library_folder', 'library_folders')"
        ).fetchall()
    )
    if merge_mode == "fill_missing" and (
        str(rows.get("library_folders") or "[]") not in ("", "[]")
        or rows.get("library_folder")
    ):
        return 0
    raw_default = _coerce_text(group.get("library_folder")).strip()
    raw_folders = (
        _folder_entries(group.get("library_folders"))
        if "library_folders" in group
        else [raw_default]
    )
    folders = database.normalize_library_folders(
        [
            p.strip()
            for p in raw_folders
            if isinstance(p, str) and p.strip() and _is_host_path_setting(p.strip())
        ]
    )
    # Every entry was foreign: keep the local folders, as for other path settings.
    if not folders and any(isinstance(p, str) and p.strip() for p in raw_folders):
        return 0
    # No folders in the backup means none were set there; only a mirror
    # removes this device's folders.
    if not folders and not mirror:
        return 0
    identity = os.path.realpath(os.path.expanduser(raw_default)) if raw_default else ""
    default = next(
        (p for p in folders if os.path.realpath(os.path.expanduser(p)) == identity),
        folders[0] if folders else "",
    )
    for key, value in (
        ("library_folders", json.dumps(folders)),
        ("library_folder", default),
    ):
        _ = cursor.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
    return 2


# General settings that hold a list or map. Outside a mirror sync an empty one
# from the other side means "none there", not "remove mine".
_COLLECTION_SETTING_KEYS = (
    "collections",
    "custom_play_statuses",
    "tag_colors",
    "library_filter_presets",
)


def _lc_plus_general_group(
    group: Mapping[str, object], sync: bool
) -> dict[str, object]:
    """Carry an older backup's "I have LC Plus" switch over to the LC Plus mode.

    On becomes Yes. Off becomes Auto on a restore, but a sync merge keeps the
    local mode, because an old "off" usually means the switch was never set.
    With a mode, `lc_plus` is written to match it ("1" only for Yes).
    """
    result = dict(group)
    raw_mode = result.get(lewdcorner.LC_PLUS_MODE)
    if raw_mode is not None and _coerce_text(raw_mode).strip():
        mode = lewdcorner.plus_mode(raw_mode)
        result[lewdcorner.LC_PLUS_MODE] = mode
        result["lc_plus"] = "1" if mode == "yes" else "0"
        return result
    _ = result.pop(lewdcorner.LC_PLUS_MODE, None)
    if "lc_plus" not in result:
        return result
    raw_old = result["lc_plus"]
    if (
        not isinstance(raw_old, (bool, int, float))
        and not _coerce_text(raw_old).strip()
    ):
        return result
    if _coerce_bool(raw_old):
        result[lewdcorner.LC_PLUS_MODE] = "yes"
    elif sync:
        _ = result.pop("lc_plus")
    else:
        result[lewdcorner.LC_PLUS_MODE] = "auto"
    return result


def _import_setting_groups(
    cursor: sqlite3.Cursor,
    backup: Mapping[str, object],
    sections: set[str],
    merge_mode: str = "overwrite",
    mirror: bool = False,
    sync: bool = False,
) -> int:
    settings = _coerce_mapping(backup.get("settings"))
    groups: list[tuple[str, Sequence[str]]] = []
    if SECTION_SETTINGS_GENERAL in sections:
        groups.append(("general", GENERAL_SETTINGS_KEYS))
    if SECTION_SETTINGS_PATHS in sections:
        groups.append(("paths", PATH_SETTINGS_KEYS))

    updated = 0
    for group_name, allowed_keys in groups:
        group = _coerce_mapping(settings.get(group_name))
        if group_name == "general":
            group = _lc_plus_general_group(group, sync)
        if group_name == "paths":
            updated += _import_library_folders(cursor, group, merge_mode, mirror)
        for key in allowed_keys:
            if key in ("library_folder", "library_folders"):
                continue
            if key not in group:
                continue
            raw_value = group.get(key)
            if key == "onboarding":
                # One-way merge: an unfinished device adopts done/skipped, and a
                # finished device keeps its state across overwrite, fill-missing,
                # sync and mirror.
                incoming_state = (
                    raw_value.strip().lower() if isinstance(raw_value, str) else ""
                )
                if incoming_state not in ONBOARDING_FINISHED_STATES:
                    continue
                row = cast(
                    tuple[object] | None,
                    cursor.execute(
                        "SELECT value FROM settings WHERE key = ?", (key,)
                    ).fetchone(),
                )
                local_state = str(row[0] or "").strip().lower() if row else ""
                if local_state in ONBOARDING_FINISHED_STATES:
                    continue
                _ = cursor.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = ?",
                    (key, incoming_state, incoming_state),
                )
                updated += 1
                continue
            # Exports write "" for a setting that was never set there, so a
            # blank value means "default", not "off" or "no path". Only a
            # mirror makes this device match; otherwise keep the local value.
            blank = (
                not isinstance(raw_value, (list, dict, bool, int, float))
                and not _coerce_text(raw_value).strip()
            )
            if blank and not mirror:
                continue
            # The app reads a blank yes/no setting as its default; coercing it
            # would store "false" and turn a default-on setting off.
            value = (
                ""
                if blank and key in BOOLEAN_SETTINGS_KEYS
                else _coerce_setting_value(key, group.get(key))
            )
            if key == SOURCES_OFF_SETTING and not blank:
                # Unknown provider ids (from a newer wLib) are dropped.
                value = json.dumps(normalize_sources_off(value))
            if key == runner_scripts.SETTING and not blank and not value:
                # Only names a newer wLib knows: no choice to take over.
                continue
            if key == FIELD_ORDER_SETTING:
                # Only an explicit empty object resets the order. Blank,
                # malformed or wholly unknown preferences carry no intent.
                try:
                    decoded_orders = cast(object, json.loads(value))
                except ValueError:
                    continue
                if not isinstance(decoded_orders, dict):
                    continue
                orders = normalize_field_orders(cast(dict[str, object], decoded_orders))
                if decoded_orders and not orders:
                    continue
                value = encode_field_orders(orders)
            if key == TRACKING_POLICY_SETTING:
                # Same rule: only an explicit empty object resets the policy.
                try:
                    decoded_policy = cast(object, json.loads(value))
                except ValueError:
                    continue
                if not isinstance(decoded_policy, dict):
                    continue
                policy = normalize_tracking_policy(
                    cast(dict[str, object], decoded_policy)
                )
                if decoded_policy and not policy:
                    continue
                value = encode_global_policy(policy)
            if key == DOWNLOAD_POLICY_SETTING:
                # Same rule: only an explicit empty object resets the policy.
                try:
                    decoded_download = cast(object, json.loads(value))
                except ValueError:
                    continue
                if not isinstance(decoded_download, dict):
                    continue
                download = normalize_download_policy(
                    cast(dict[str, object], decoded_download)
                )
                if decoded_download and download.empty:
                    continue
                value = encode_global_download_policy(download)
            if key == DISCOVER_HIDDEN_SETTING:
                # Blank, malformed or unreadable: no intent, also in a mirror.
                # An emptied list is an object with empty lists.
                incoming_hidden = discover_hidden.parse(value)
                if incoming_hidden is None:
                    continue
                if not mirror:
                    # Keep this machine's entries and add the file's.
                    row = cast(
                        tuple[object] | None,
                        cursor.execute(
                            "SELECT value FROM settings WHERE key = ?", (key,)
                        ).fetchone(),
                    )
                    local_hidden = discover_hidden.stored(row[0] if row else None)
                    incoming_hidden = discover_hidden.merge(
                        local_hidden, incoming_hidden
                    )
                    if incoming_hidden == local_hidden:
                        continue
                _ = cursor.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, discover_hidden.encode(incoming_hidden)),
                )
                updated += 1
                continue
            if key == DISCOVER_SEARCHES_SETTING:
                # The same rule as for the Hidden list.
                incoming_searches = discover_searches.parse(value)
                if incoming_searches is None:
                    continue
                if not mirror:
                    # Keep this machine's saved searches and add the file's.
                    row = cast(
                        tuple[object] | None,
                        cursor.execute(
                            "SELECT value FROM settings WHERE key = ?", (key,)
                        ).fetchone(),
                    )
                    local_searches = discover_searches.stored(row[0] if row else None)
                    incoming_searches = discover_searches.merge(
                        local_searches, incoming_searches
                    )
                    if incoming_searches == local_searches:
                        continue
                _ = cursor.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, discover_searches.encode(incoming_searches)),
                )
                updated += 1
                continue
            if key == DISCOVER_TASTE_SETTING:
                # The same rule as for the Hidden list. The local choice wins
                # for a tag that both boost or ignore.
                incoming_taste = discover_taste.parse(value)
                if incoming_taste is None:
                    continue
                if not mirror:
                    row = cast(
                        tuple[object] | None,
                        cursor.execute(
                            "SELECT value FROM settings WHERE key = ?", (key,)
                        ).fetchone(),
                    )
                    local_taste = discover_taste.stored(row[0] if row else None)
                    incoming_taste = discover_taste.merge(local_taste, incoming_taste)
                    if incoming_taste == local_taste:
                        continue
                _ = cursor.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, discover_taste.encode(incoming_taste)),
                )
                updated += 1
                continue
            if key == DISCOVER_SEEN_UNTIL_SETTING:
                # The later date wins, also in a mirror: an earlier one would
                # bring back games that the user has marked as seen.
                row = cast(
                    tuple[object] | None,
                    cursor.execute(
                        "SELECT value FROM settings WHERE key = ?", (key,)
                    ).fetchone(),
                )
                local_seen = discover_seen.parse(row[0] if row else None)
                seen = discover_seen.later(local_seen, value, datetime.now(UTC))
                if seen == local_seen:
                    continue
                _ = cursor.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, seen),
                )
                updated += 1
                continue
            if (
                group_name == "paths"
                and key not in NON_PATH_SETTINGS_KEYS
                and not _is_host_path_setting(value.strip())
            ):
                continue
            if (
                not mirror
                and key in _COLLECTION_SETTING_KEYS
                and value.strip() in ("", "[]", "{}")
            ):
                continue
            if key == "collections" and not mirror:
                # Keep this machine's collections and add the backup's.
                try:
                    incoming = cast(object, json.loads(value))
                except ValueError:
                    incoming = []
                names = (
                    [
                        name
                        for name in cast(list[object], incoming)
                        if isinstance(name, str)
                    ]
                    if isinstance(incoming, list)
                    else []
                )
                if database.register_collection_names(cursor, names):
                    updated += 1
                continue
            if merge_mode == "fill_missing":
                # Both keys of the check frequency are one choice.
                local_key = (
                    LEGACY_FREQUENCY_SETTING if key == FREQUENCY_SETTING else key
                )
                row = cast(
                    tuple[object] | None,
                    cursor.execute(
                        "SELECT value FROM settings WHERE key = ?", (local_key,)
                    ).fetchone(),
                )
                local_value = str(row[0] or "").strip() if row else ""
                if local_value not in ("", "[]") or value.strip() in ("", "[]"):
                    continue
            _ = cursor.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = ?",
                (key, value, value),
            )
            updated += 1
    return updated


def import_library_backup(
    path: object,
    options: Mapping[str, object] | None = None,
    passphrase: str | None = None,
) -> dict[str, object]:
    backup = load_library_backup(path, passphrase)
    return apply_library_backup(backup, options)


def build_sync_backup(modified_at: str, device: str) -> dict[str, object]:
    backup = build_library_backup({"sections": SYNC_SECTIONS})
    synced_versions = database.get_synced_versions()
    # Kept also while this computer does not share its own covers.
    shared_covers = database.get_own_covers()
    # Cover files belong to this machine; only remote cover links can be shared.
    for raw_game in _coerce_sequence(backup.get("games")):
        metadata = _game_section(_coerce_mapping(raw_game), SECTION_METADATA)
        uid = str(_coerce_mapping(raw_game).get("uid") or "")
        if uid in synced_versions:
            metadata["version"] = synced_versions[uid]
        cover = str(metadata.get("cover_image_path") or "")
        if cover and not cover.startswith(("https://", "http://")):
            metadata["cover_image_path"] = ""
        cast(dict[str, object], raw_game)[SECTION_METADATA] = metadata
        if uid in shared_covers:
            cast(dict[str, object], raw_game)[own_covers.FILE_KEY] = shared_covers[
                uid
            ].payload()
    backup["selected_sections"] = list(SYNC_SECTIONS)
    backup["sync"] = {"modified_at": modified_at, "device": device}
    return backup


MERGE_MODES = ("overwrite", "fill_missing")
PlayMode = Literal["import", "combine", "replace"]


def _is_thread_less_fallback(
    cursor: sqlite3.Cursor,
    item: Mapping[str, object],
    imported_game: Mapping[str, object],
    local_id: int,
) -> bool:
    """True when a URL-less record matched a local game that has a thread.

    Title fallbacks can pair a record without a thread URL (a metadata-only
    backup or another app's library) with a local game that has one. The
    record's empty URL means the source never knew it, not a request to clear
    it. Sync identities are excluded: there an empty URL is the peer's edit.
    """
    if item.get("match_type") == "sync_uid":
        return False
    metadata = _game_section(imported_game, SECTION_METADATA)
    if normalize_thread_url(metadata.get("f95_url")) or lewdcorner.extract_thread_id(
        metadata.get("lc_url")
    ):
        return False
    row = cast(
        sqlite3.Row | None,
        cursor.execute(
            "SELECT f95_url, lc_url FROM games WHERE id = ?", (local_id,)
        ).fetchone(),
    )
    return row is not None and bool(
        cast(object, row["f95_url"]) or cast(object, row["lc_url"])
    )


def _filter_fill_missing(
    cursor: sqlite3.Cursor,
    game_id: int,
    fields: Mapping[str, object],
) -> dict[str, object]:
    """Keep only the imported fields that are empty on the stored row.

    The stored row is re-read for every match: an earlier game in the same
    import may already have applied a value, and fill-missing must see that
    instead of the snapshot taken before the import started.
    """
    row = cast(
        sqlite3.Row | None,
        cursor.execute("SELECT * FROM games WHERE id = ?", (game_id,)).fetchone(),
    )
    if row is None:
        return dict(fields)
    local_row = {str(key): cast(object, row[key]) for key in row.keys()}
    kept = {
        key: value
        for key, value in fields.items()
        if _is_fill_missing_empty(key, local_row.get(key))
    }
    # The review count belongs to its rating: never pair the local rating with
    # an imported count read from a different rating.
    if (
        "rating_count" in kept
        and "rating" not in kept
        and _coerce_text(fields.get("rating")).strip()
        != _coerce_text(local_row.get("rating")).strip()
    ):
        del kept["rating_count"]
    return kept


def _is_fill_missing_empty(field: str, local_value: object) -> bool:
    """True when a local value counts as missing for fill-missing merges."""
    if field in (
        database.SOURCE_LISTINGS_COLUMN,
        database.FIELD_CHOICES_COLUMN,
        database.PERSONAL_FIELDS_COLUMN,
        source_tags.TAG_POLICY_COLUMN,
        source_tags.TAG_EDITS_COLUMN,
        GALLERY_CHOICE_COLUMN,
        TRACKING_POLICY_COLUMN,
        DOWNLOAD_POLICY_COLUMN,
    ):
        # Blank is "never chosen"; "{}" / "[]" is an explicit choice of none.
        return _coerce_text(local_value).strip() == ""
    if field in ("collections", "note_links"):
        # Membership and note links are JSON lists; "[]" means none yet.
        return _coerce_text(local_value).strip() in ("", "[]")
    if field in (
        "screenshots",
        "user_screenshots",
        "personal_bookmarks",
        "aliases",
        "external_links",
        "ignored_sources",
        database.MATCH_REJECTIONS_COLUMN,
        database.LOCKED_FIELDS_COLUMN,
    ):
        return _coerce_text(local_value).strip() in ("", "[]")
    if field == "launch_mode":
        # New games start on the default mode, which nobody chose.
        text = _coerce_text(local_value).strip().lower()
        return text in ("", database.DEFAULT_LAUNCH_MODE)
    if field in ("gamemode", "mangohud", "gamescope"):
        return database.normalize_tool_override(local_value) == "default"
    if field == "html_player":
        return database.normalize_html_player(local_value) == ""
    if field == "display_server":
        return display_server.normalize_game_value(local_value) == "default"
    if (
        field in database.THREAD_STATE_COLUMNS
        or field == database.THREAD_STATES_AT_COLUMN
        or field == "rating_count"
    ):
        return local_value is None
    if field == "ownership":
        # Every existing entry already has an explicit or legacy classification.
        return False
    if field == "play_status":
        if local_value is None:
            return True
        text = str(local_value).strip()
        return text == "" or text == DEFAULT_PLAY_STATUS
    if (
        field in INTEGER_GAME_FIELDS
        or field in REAL_GAME_FIELDS
        or field in BOOLEAN_GAME_FIELDS
    ):
        try:
            return float(str(local_value if local_value is not None else 0)) == 0.0
        except (TypeError, ValueError):
            return True
    if local_value is None:
        return True
    return str(local_value).strip() == ""


def _resolve_merge_mode(
    options: Mapping[str, object] | None, merge_mode: str = "overwrite"
) -> str:
    resolved = str(merge_mode or "overwrite").strip().lower()
    if resolved == "overwrite":
        candidate = _coerce_mapping(options or {}).get("merge_mode")
        if isinstance(candidate, str) and candidate.strip():
            resolved = candidate.strip().lower()
    if resolved not in MERGE_MODES:
        raise BackupValidationError(
            msg("internal.library_backup.merge_mode_must_overwrite_or_fill"),
            "invalid_merge_mode",
        )
    return resolved


def _keep_attachments_of_mirrored_games(
    deleted_uids: Mapping[int, str], created_ids: Sequence[int]
) -> set[int]:
    """Hold attachments of games a mirror removed; give them back on re-create.

    Backups and snapshots never carry attachment files, so a snapshot restore
    finds them here by sync uid. A failure leaves the files where they are and
    marks the folder, so later prunes retry the hold instead of deleting it.
    Returns the IDs whose hold failed; the orphan prune must skip them.
    """
    from core.game_attachments import (
        hold_game_attachments,
        mark_pending_hold,
        pending_holds_by_uid,
        reclaim_held_attachments,
    )

    failed: set[int] = set()
    for game_id, uid in deleted_uids.items():
        try:
            _ = hold_game_attachments(game_id, uid)
        except OSError as exc:
            failed.add(game_id)
            print(f"[wLib] Failed to keep attachments of removed game {game_id}: {exc}")
            try:
                _ = mark_pending_hold(game_id, uid)
            except OSError as mark_exc:
                print(
                    f"[wLib] Failed to mark attachments of removed game {game_id}: {mark_exc}"
                )
    if not created_ids:
        return failed
    wanted = set(created_ids)
    created_uids = {
        int(str(game["id"])): str(game.get("sync_uid") or "")
        for game in _local_games()
        if int(str(game["id"])) in wanted
    }
    # One folder scan for every re-created game.
    pending = pending_holds_by_uid()
    for game_id, uid in created_uids.items():
        try:
            reclaim_held_attachments(game_id, uid, pending)
        except OSError as exc:
            print(f"[wLib] Failed to restore attachments of game {game_id}: {exc}")
    return failed


def _keep_covers_of_mirrored_games(
    removed: Sequence[tuple[str, str]], created_ids: Sequence[int]
) -> None:
    """Hold own covers of games a mirror removed; give them back on re-create.

    Like the attachments, no backup or snapshot carries the files.
    """
    from core.game_covers import held_cover_uids, hold_cover_file, take_held_covers

    for name, uid in removed:
        hold_cover_file(name, uid)
    if created_ids and held_cover_uids():
        wanted = set(created_ids)
        take_held_covers(
            game for game in _local_games() if int(str(game["id"])) in wanted
        )


def _prune_held_files() -> None:
    """Drop held attachments and covers once no sync snapshot names their game."""
    from core.game_attachments import held_attachment_uids, prune_held_attachments
    from core.game_covers import held_cover_uids, prune_held_covers

    if not held_attachment_uids() and not held_cover_uids():
        return
    keep: set[str] = set()
    folder = sync_snapshot_dir()
    try:
        names = [
            entry for entry in os.listdir(folder) if _SYNC_SNAPSHOT_RE.match(entry)
        ]
    except FileNotFoundError:
        names = []
    except OSError:
        return
    for name in names:
        try:
            backup = load_library_backup(os.path.join(folder, name))
        except (BackupValidationError, OSError):
            # An unreadable snapshot may still name a held game: keep all.
            return
        for game in _coerce_sequence(backup.get("games")):
            uid = valid_uid(_coerce_mapping(game).get("uid"))
            if uid:
                keep.add(uid)
    prune_held_attachments(keep)
    prune_held_covers(keep)


def _clears_cover_link(
    cursor: sqlite3.Cursor, game_id: int, imported_game: Mapping[str, object]
) -> bool:
    """True when the other computer has no cover link and this one has only a link.

    A cover path of this computer and a link with a temporary access key stay:
    the file never holds them, so a blank there says nothing about them.
    """
    from core.artwork import temporary_artwork_url

    metadata = _game_section(imported_game, SECTION_METADATA)
    if metadata.get(COVER_CLEARED_KEY) is not True:
        return False
    row = cast(
        tuple[object] | None,
        cursor.execute(
            "SELECT cover_image_path FROM games WHERE id = ?", (game_id,)
        ).fetchone(),
    )
    return (
        row is not None
        and str(row[0] or "").startswith(("https://", "http://"))
        and not temporary_artwork_url(row[0])
    )


def _changed_commands(
    cursor: sqlite3.Cursor, game_id: int | None, fields: Mapping[str, object]
) -> int:
    """How many commands in `fields` would set a new, non-empty command."""
    local: Mapping[str, object] = {}
    if game_id is not None:
        row = cast(
            sqlite3.Row | None,
            cursor.execute(
                "SELECT pre_launch_command, post_exit_command FROM games WHERE id = ?",
                (game_id,),
            ).fetchone(),
        )
        if row is not None:
            local = {key: row[key] for key in COMMAND_FIELDS}
    return sum(
        1
        for key in COMMAND_FIELDS
        if key in fields
        and str(fields[key] or "").strip()
        and str(fields[key] or "").strip() != str(local.get(key) or "").strip()
    )


def _setting_values(cursor: sqlite3.Cursor, keys: Sequence[str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for key in keys:
        row = cast(
            tuple[object] | None,
            cursor.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone(),
        )
        values[key] = str(row[0] or "") if row else ""
    return values


def _merge_imported_lc_tags(
    cursor: sqlite3.Cursor,
    game_id: int,
    imported_game: Mapping[str, object],
) -> None:
    """Merge private LC source tags from an external import into the game row."""
    raw_tags = imported_game.get("_lc_source_tags")
    if not isinstance(raw_tags, list):
        return
    lc_tags = source_tags.clean_tags(
        item for item in cast(list[object], raw_tags) if isinstance(item, str)
    )
    if not lc_tags:
        return
    row = cast(
        sqlite3.Row | None,
        cursor.execute(
            "SELECT tags, f95_tags, source_tags, user_f95_tags, tags_user_edited, "
            + f"{source_tags.TAG_POLICY_COLUMN}, {source_tags.TAG_EDITS_COLUMN}, "
            + f"{database.METADATA_LOCKED_COLUMN}, {database.LOCKED_FIELDS_COLUMN} "
            + "FROM games WHERE id = ?",
            (game_id,),
        ).fetchone(),
    )
    if row is None:
        return
    values = {str(key): cast(object, row[key]) for key in row.keys()}
    if database.is_field_locked(values, "tags"):
        return
    # Only called while "Add tags from other sources" is on.
    tag_updates = source_tags.reconcile_row(
        values, {"lc": lc_tags}, others_enabled=True
    )
    if tag_updates:
        _update_game_row(cursor, game_id, tag_updates)


def _time_after(value: str) -> str:
    """Now, or right after `value` when that is ahead of this clock."""
    now = datetime.now(UTC)
    base = play_history.moment(value)
    if base is not None and base >= now:
        now = base + timedelta(milliseconds=1)
    return now.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def combine_from_backup(backup: Mapping[str, object]) -> bool:
    """Take the play history and the newer own covers of a sync file that is
    about to be replaced.

    No other field of a library game changes. A played game that is only in the
    file becomes a kept history. Returns True when something changed here.
    """
    backup = validate_library_backup(backup)
    history = play_history.parse_file(backup)
    with closing(get_connection()) as conn, conn:
        cursor = conn.cursor()
        _ = cursor.execute("BEGIN IMMEDIATE")
        before = conn.total_changes
        for item in _build_import_plan(backup, sync=True):
            game = _coerce_mapping(item.get("game"))
            state = _game_section(game, SECTION_USER_STATE)
            copy = play_history.play_from_state(state)
            if item.get("status") == "matched":
                local_id = int(str(item.get("local_id", 0)))
                play_history.combine_into_game(cursor, local_id, copy)
                _ = database.combine_own_cover(
                    conn,
                    local_id,
                    own_covers.read_reference(game.get(own_covers.FILE_KEY)),
                )
                continue
            metadata = _game_section(game, SECTION_METADATA)
            removed = play_history.RemovedGame(
                uid=valid_uid(game.get("uid")),
                title=_coerce_text(metadata.get("title")).strip(),
                developer=_coerce_text(metadata.get("developer")).strip(),
                engine=_coerce_text(metadata.get("engine")).strip(),
                tags=_coerce_text(metadata.get("tags")),
                f95_url=normalize_thread_url(metadata.get("f95_url")),
                lc_url=lewdcorner.normalize_thread_url(metadata.get("lc_url")),
                links=tuple(
                    (link["source"], link["id"], link["url"])
                    for link in coerce_store_links(metadata.get("links"))
                ),
                play=copy,
                play_status=normalize_play_status(state.get("play_status")),
                completed_at=_coerce_text(state.get("completed_at")).strip(),
                date_added=_coerce_text(state.get("date_added")).strip(),
                removed_at=database.local_now_iso(),
            )
            play_history.keep_removed(
                cursor,
                removed
                if removed.uid
                else replace(removed, uid=play_history.identity_uid(removed)),
            )
        play_history.apply_file(cursor, history)
        _ = play_history.give_back(cursor)
        return conn.total_changes != before


def apply_library_backup(
    backup: Mapping[str, object],
    options: Mapping[str, object] | None = None,
    *,
    mirror: bool = False,
    sync: bool = False,
    sync_settings: Mapping[str, str] | None = None,
    expected_local_modified_at: str | None = None,
    merge_mode: str = "overwrite",
    source_covers: bool = False,
    snapshot_empty: bool = False,
    merge_imported_source_tags: bool = False,
    apply_block_network_default: bool = False,
    play_mode: PlayMode = "import",
) -> dict[str, object]:
    """Write a backup or sync file into the library.

    `play_mode` decides what happens to play history: "import" replaces the
    sessions of matched games, "combine" (sync) keeps those of both sides, and
    "replace" (a restored library copy) also replaces the kept histories of
    removed games.
    """
    backup = validate_library_backup(backup)
    merge_mode = _resolve_merge_mode(options, merge_mode)
    available_sections = _available_backup_sections(backup, source_covers=source_covers)
    sections = _select_sections(
        options,
        default_sections=available_sections,
        available_sections=available_sections,
        supported_sections=SUPPORTED_IMPORT_SECTIONS,
        reject_empty_selection=True,
    )
    warnings = _build_backup_warnings(backup)

    created = 0
    updated = 0
    skipped = 0
    ambiguous = 0
    settings_updated = 0
    deleted = 0
    tools_updated = tools_skipped = 0
    created_ids: list[int] = []
    updated_ids: list[int] = []
    copied_covers: list[str] = []
    replaced_covers: list[str] = []
    # Own covers of games that a mirror removed: (file name, sync uid).
    removed_covers: list[tuple[str, str]] = []
    deleted_uids: dict[int, str] = {}
    snapshot: str | None = None
    # Launch commands this import set: they wait for Allow before they run.
    commands_to_review = 0
    file_history = play_history.parse_file(backup)
    # Library games with their play data in the file, for a combining sync.
    file_play: list[tuple[int, play_history.PlayData]] = []
    # Games whose own cover is newer here than in the file, or not in it.
    covers_lacking = False
    combine_play = play_mode == "combine" and SECTION_USER_STATE in sections

    with closing(get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        try:
            _ = cursor.execute("BEGIN IMMEDIATE")
            if expected_local_modified_at is not None:
                from core.database import get_setting

                if (
                    get_setting("sync_local_modified_at") or ""
                ) != expected_local_modified_at:
                    raise BackupValidationError(
                        msg("backup.message.local_library_changed_during_sync"),
                        "sync_conflict",
                    )
            plan = _build_import_plan(backup, sync=sync)
            cover_files = _plan_cover_files(plan, sections, merge_mode, warnings)
            keep_ids = {
                int(str(item["local_id"]))
                for item in plan
                if item.get("status") == "matched"
            }
            for item in plan:
                keep_ids.update(
                    int(str(candidate))
                    for candidate in _coerce_sequence(item.get("candidate_ids"))
                )
            original_ids = {int(str(game["id"])) for game in _local_games()}
            if mirror or sync:
                # A mirror can delete games and a sync merge overwrites values;
                # either can be undone from these copies.
                snapshot = write_sync_snapshot(prune=False, keep_empty=snapshot_empty)

            if SECTION_SETTINGS_PATHS in sections:
                tools_updated, tools_skipped = _import_companion_tools(
                    cursor, backup, merge_mode
                )

            owners = {
                column: _ThreadOwners(cursor, column)
                for column in ("f95_url", "lc_url")
            }
            tags_enabled = False
            if merge_imported_source_tags:
                setting_row = cast(
                    sqlite3.Row | None,
                    cursor.execute(
                        "SELECT value FROM settings WHERE key = ?",
                        (source_tags.SETTING,),
                    ).fetchone(),
                )
                tags_enabled = source_tags.setting_enabled(
                    cast(object, setting_row["value"]) if setting_row else None
                )
            # A game split off a UID-matched row goes last, so that row first
            # gives up the thread the split game now holds.
            for item in sorted(plan, key=lambda entry: bool(entry.get("separate"))):
                imported_game = _coerce_mapping(item.get("game"))
                status = str(item.get("status") or "")
                if item.get("separate"):
                    # Never merge it back by thread; a thread the row keeps
                    # (fill-missing) stays there.
                    status = "sync_separate"
                if status == "ambiguous":
                    ambiguous += 1
                    if item.get("thread_conflict") or not (
                        sync and valid_uid(imported_game.get("uid"))
                    ):
                        skipped += 1
                        continue
                    # Skipping a synced game would drop it from the other
                    # device on the next push. Keep it as its own game, never
                    # merged into one of the candidates.
                    status = "sync_separate"

                local_id: int | None = None
                metadata_fill_only = False
                if status == "matched":
                    local_id = int(str(item.get("local_id", 0)))
                elif status != "sync_separate":
                    # A backup may repeat a thread (two copies of one game, or
                    # the same thread under an old and a new slug). A later
                    # copy merges into the row created earlier in this import
                    # instead of adding a second game for the same thread.
                    metadata = _game_section(imported_game, SECTION_METADATA)
                    matched = {
                        owner
                        for column, index in owners.items()
                        if (owner := index.owner(metadata.get(column))) is not None
                    }
                    if len(matched) > 1:
                        ambiguous += 1
                        skipped += 1
                        continue
                    local_id = next(iter(matched), None)

                if local_id is not None:
                    fields = _import_fields_for_game(
                        imported_game,
                        sections,
                        include_metadata=SECTION_METADATA in sections,
                    )
                    if combine_play:
                        for field in database.PLAY_TOTAL_FIELDS:
                            _ = fields.pop(field, None)
                    if (
                        sync
                        and not fields.get("cover_image_path")
                        and not (
                            mirror
                            and _clears_cover_link(cursor, local_id, imported_game)
                        )
                    ):
                        _ = fields.pop("cover_image_path", None)
                    if combine_play and database.keeps_cover_path(conn, local_id):
                        # wLib still has to make an own cover from this path.
                        _ = fields.pop("cover_image_path", None)
                    if fields.get("display_server") == "default":
                        # An inherited setting cannot erase an explicit local choice.
                        _ = fields.pop("display_server")
                    metadata_fill_only = _is_thread_less_fallback(
                        cursor, item, imported_game, local_id
                    )
                    if metadata_fill_only:
                        # A title fallback without a thread URL must not wipe
                        # the local game's thread, version or links; its
                        # metadata only fills fields that are empty here.
                        metadata_fields = {
                            key: value
                            for key, value in fields.items()
                            if key in METADATA_FIELDS
                        }
                        kept = _filter_fill_missing(cursor, local_id, metadata_fields)
                        fields = {
                            key: value
                            for key, value in fields.items()
                            if key not in METADATA_FIELDS or key in kept
                        }
                    if merge_mode == "fill_missing":
                        fields = _filter_fill_missing(cursor, local_id, fields)
                    for column, index in owners.items():
                        url_owner = index.owner(fields.get(column))
                        if url_owner is not None and url_owner != local_id:
                            _ = fields.pop(column)
                            title = _coerce_text(
                                _game_section(imported_game, SECTION_METADATA).get(
                                    "title"
                                )
                            )
                            warnings.append(
                                {
                                    "type": "duplicate_url",
                                    "scope": "game",
                                    "title": title,
                                    "message": msg(
                                        "backup.message.thread_url_kept",
                                        title=title or msg("common.message.game"),
                                    ),
                                }
                            )
                    if "version" in fields and database.store_synced_version(
                        cursor,
                        local_id,
                        _coerce_text(fields["version"]),
                        # A restored copy brings its executables along.
                        keep_files=sync and SECTION_EXECUTABLE_PATHS not in sections,
                    ):
                        _ = fields.pop("version")
                    changed_commands = _changed_commands(cursor, local_id, fields)
                    _update_game_row(cursor, local_id, fields)
                    if changed_commands:
                        commands_to_review += changed_commands
                        _ = cursor.execute(
                            "UPDATE games SET launch_commands_review = 1 WHERE id = ?",
                            (local_id,),
                        )
                    for column, index in owners.items():
                        if column in fields:
                            index.set(local_id, fields[column])
                    game_id = local_id
                    updated += 1
                    updated_ids.append(local_id)
                    if status != "matched":
                        # The URL matched a row that is only identical from
                        # the database's point of view; mirror sync must keep
                        # it because the backup also references it.
                        keep_ids.add(local_id)
                else:
                    fields = _import_fields_for_game(
                        imported_game,
                        sections,
                        include_metadata=True,
                    )
                    if status == "sync_separate":
                        for column, index in owners.items():
                            if index.owner(fields.get(column)) is not None:
                                _ = fields.pop(column)
                    changed_commands = _changed_commands(cursor, None, fields)
                    game_id = _insert_game(
                        cursor,
                        fields,
                        apply_block_network_default=apply_block_network_default,
                        # Its save backups, sandbox and web player data are
                        # still in the folders with its old number.
                        game_id=database.take_game_number(
                            cursor, valid_uid(imported_game.get("uid"))
                        ),
                    )
                    if changed_commands:
                        commands_to_review += changed_commands
                        _ = cursor.execute(
                            "UPDATE games SET launch_commands_review = 1 WHERE id = ?",
                            (game_id,),
                        )
                    for column, index in owners.items():
                        index.set(game_id, fields.get(column))
                    created += 1
                    created_ids.append(game_id)
                _adopt_sync_uid(cursor, game_id, imported_game.get("uid"))
                if sync and database.combine_own_cover(
                    conn,
                    game_id,
                    own_covers.read_reference(imported_game.get(own_covers.FILE_KEY)),
                ):
                    covers_lacking = True

                if id(item) in cover_files:
                    from core.game_covers import copy_cover_file, picture_to_share

                    row = cast(
                        sqlite3.Row | None,
                        cursor.execute(
                            "SELECT cover_local FROM games WHERE id = ?", (game_id,)
                        ).fetchone(),
                    )
                    if not (
                        merge_mode == "fill_missing"
                        and row is not None
                        and row["cover_local"]
                    ):
                        name = copy_cover_file(cover_files[id(item)])
                        copied_covers.append(name)
                        replaced_covers.append(
                            database.set_game_local_cover(
                                game_id,
                                name,
                                picture=picture_to_share(name, conn),
                                chosen=True,
                                connection=conn,
                            )
                        )

                metadata = _game_section(imported_game, SECTION_METADATA)
                if isinstance(metadata.get("links"), list) and (
                    local_id is None or SECTION_METADATA in sections
                ):
                    keep_links = (
                        merge_mode == "fill_missing" or metadata_fill_only
                    ) and cursor.execute(
                        "SELECT 1 FROM game_links WHERE game_id = ? LIMIT 1",
                        (game_id,),
                    ).fetchone() is not None
                    if not keep_links:
                        replace_game_links(
                            game_id,
                            "backup",
                            coerce_store_links(metadata["links"]),
                            connection=conn,
                            replace_all=True,
                            # Once at the end, after the sessions are written.
                            give_back=False,
                        )

                if (
                    merge_imported_source_tags
                    and tags_enabled
                    and (local_id is None or SECTION_METADATA in sections)
                ):
                    _merge_imported_lc_tags(cursor, game_id, imported_game)

                if SECTION_LAUNCH_CONFIG in sections:
                    _import_companion_overrides(
                        cursor, game_id, imported_game, merge_mode
                    )

                if combine_play:
                    file_copy = play_history.play_from_state(
                        _game_section(imported_game, SECTION_USER_STATE)
                    )
                    file_play.append((game_id, file_copy))
                    if local_id is not None:
                        play_history.combine_into_game(
                            cursor, game_id, file_copy, prefer_copy=True
                        )
                    else:
                        _replace_play_sessions(cursor, game_id, imported_game)
                elif SECTION_USER_STATE in sections:
                    keep_local_sessions = False
                    if merge_mode == "fill_missing" and local_id is not None:
                        _ = cursor.execute(
                            "SELECT 1 FROM play_sessions WHERE game_id = ? LIMIT 1",
                            (game_id,),
                        )
                        keep_local_sessions = cursor.fetchone() is not None
                    if not keep_local_sessions:
                        _replace_play_sessions(cursor, game_id, imported_game)

                if SECTION_LAUNCH_TARGETS in sections:
                    # Older backups have no key: the local name stays.
                    if "default_target_label" in imported_game:
                        imported_label = _coerce_text(
                            imported_game.get("default_target_label")
                        ).strip()
                        keep_local_label = False
                        if merge_mode == "fill_missing" and local_id is not None:
                            row = cast(
                                sqlite3.Row | None,
                                cursor.execute(
                                    "SELECT default_target_label FROM games WHERE id = ?",
                                    (game_id,),
                                ).fetchone(),
                            )
                            keep_local_label = bool(
                                row is not None and str(row[0] or "").strip()
                            )
                        if not keep_local_label:
                            _ = cursor.execute(
                                "UPDATE games SET default_target_label = ? WHERE id = ?",
                                (imported_label, game_id),
                            )
                    _import_default_launch_mode(
                        cursor,
                        game_id,
                        imported_game,
                        keep_local=merge_mode == "fill_missing"
                        and local_id is not None,
                    )
                    if SECTION_EXECUTABLE_PATHS in sections:
                        _import_default_part(cursor, game_id, imported_game)
                    if merge_mode == "fill_missing" and local_id is not None:
                        # Read through the import cursor so targets written
                        # earlier in this uncommitted transaction count.
                        _ = cursor.execute(
                            "SELECT 1 FROM game_launch_targets WHERE game_id = ? LIMIT 1",
                            (game_id,),
                        )
                        if cursor.fetchone() is not None:
                            continue
                    _replace_launch_targets(cursor, game_id, imported_game)

            was_off = set(sites_off())
            commands_before = _setting_values(cursor, COMMAND_FIELDS)
            settings_updated = _import_setting_groups(
                cursor, backup, sections, merge_mode, mirror, sync
            )
            commands_after = _setting_values(cursor, COMMAND_FIELDS)
            global_changed = sum(
                1
                for key in COMMAND_FIELDS
                if commands_after[key].strip()
                and commands_after[key].strip() != commands_before[key].strip()
            )
            if global_changed:
                commands_to_review += global_changed
                _ = cursor.execute(
                    "INSERT INTO settings (key, value) VALUES ('launch_commands_review', '1') "
                    + "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
                )
            if SECTION_USER_STATE in sections and not mirror:
                # Memberships of collections this machine lacks would stay
                # hidden, and the next export or sync would drop them.
                _ = database.register_collection_names(
                    cursor, _imported_membership_names(backup)
                )
            if mirror:
                for game_id in original_ids - keep_ids:
                    row = cast(
                        sqlite3.Row | None,
                        cursor.execute(
                            "SELECT cover_local, sync_uid FROM games WHERE id = ?",
                            (game_id,),
                        ).fetchone(),
                    )
                    if row is not None:
                        deleted_uids[game_id] = str(cast(object, row["sync_uid"]) or "")
                        removed_covers.append(
                            (
                                str(cast(object, row["cover_local"]) or ""),
                                deleted_uids[game_id],
                            )
                        )
                        database.keep_game_number(
                            cursor, deleted_uids[game_id], game_id
                        )
                    if play_mode != "replace":
                        # After the settings: a file that turns Stats off
                        # already counts for its own removals.
                        play_history.retire(cursor, game_id)
                    _ = cursor.execute("DELETE FROM games WHERE id = ?", (game_id,))
                    deleted += 1
            if SECTION_USER_STATE in sections:
                if play_mode == "replace" and play_history.BACKUP_KEY in backup:
                    play_history.replace_removed(cursor, file_history)
                else:
                    play_history.apply_file(cursor, file_history)
            _ = play_history.give_back(cursor)
            written_settings = dict(sync_settings or {})
            if (
                combine_play
                and "sync_local_modified_at" in written_settings
                and (
                    covers_lacking
                    or play_history.file_lacks(cursor, file_history, file_play)
                )
            ):
                # The sync then uploads what the file does not have.
                written_settings["sync_local_modified_at"] = _time_after(
                    written_settings["sync_local_modified_at"]
                )
            for key, value in written_settings.items():
                if key.startswith("sync_"):
                    _ = cursor.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (key, value),
                    )
            conn.commit()
        except Exception:
            conn.rollback()
            _discard_cover_files(copied_covers)
            discard_sync_snapshot(snapshot)
            raise

        if settings_updated:
            forget_sites_off()
        if created_ids or updated_ids:
            # The legacy columns this import or sync merge wrote win: the
            # F95 and LC state rows follow them (device-local, not synced).
            # Commit settings and clear the cache first: sites_off() reads
            # through another connection and must see the imported choice.
            from core.sources.state import reconcile_legacy_state

            with conn:
                _ = conn.execute("BEGIN IMMEDIATE")
                _ = reconcile_legacy_state(
                    [*created_ids, *updated_ids], connection=conn
                )
        if settings_updated:
            # A backup or sync that turned sites on or off: the latest
            # version of their games is picked again (design D11).
            now_off = set(sites_off())
            if now_off != was_off:
                try:
                    _ = database.repick_latest_for_sites(now_off ^ was_off)
                except sqlite3.Error as exc:
                    # The import is saved; the next check picks again.
                    print(
                        "[wLib] Applying the imported source choice failed: "
                        + type(exc).__name__
                    )

    if snapshot:
        prune_sync_snapshots()

    _discard_cover_files(replaced_covers)
    try:
        _keep_covers_of_mirrored_games(removed_covers, created_ids)
    except Exception as exc:
        print(f"[wLib] Failed to keep covers of removed games: {exc}")
    # Until the hold step reports otherwise, keep every removed game's folder.
    unheld_ids: set[int] = set(deleted_uids)
    try:
        unheld_ids = _keep_attachments_of_mirrored_games(deleted_uids, created_ids)
    except Exception as exc:
        print(f"[wLib] Failed to keep attachments of removed games: {exc}")
    if deleted > 0:
        try:
            from core.game_attachments import prune_orphan_attachments

            remaining_ids = {int(str(game["id"])) for game in _local_games()}
            prune_orphan_attachments(remaining_ids | unheld_ids)
        except Exception as exc:
            print(f"[wLib] Failed to prune orphan attachments: {exc}")
    if mirror:
        try:
            _prune_held_files()
        except Exception as exc:
            print(f"[wLib] Failed to prune held files: {exc}")

    return {
        "covers_copied": len(copied_covers),
        "created": created,
        "deleted": deleted,
        "updated": updated,
        "skipped": skipped,
        "ambiguous": ambiguous,
        "warnings": len(warnings),
        "warning_records": warnings,
        "settings_updated": settings_updated,
        "companion_tools_updated": tools_updated,
        "companion_tools_skipped": tools_skipped,
        "selected_sections": sorted(sections),
        "created_ids": created_ids,
        "updated_ids": updated_ids,
        "launch_commands_to_review": commands_to_review,
    }


EXTERNAL_IMPORT_SECTIONS = (
    SECTION_COVERS,
    SECTION_METADATA,
    SECTION_USER_STATE,
    SECTION_EXECUTABLE_PATHS,
    SECTION_LAUNCH_TARGETS,
)


def _external_import_options(
    options: Mapping[str, object] | None,
) -> dict[str, object]:
    """Normalize external-import options: metadata always applies to matches."""
    normalized = dict(options or {})
    has_section_option, raw_sections = _section_option(normalized)
    if not has_section_option:
        return normalized
    selected: set[str] = set()
    if isinstance(raw_sections, Mapping):
        section_map = cast(Mapping[object, object], raw_sections)
        for key, enabled in section_map.items():
            if _coerce_bool(enabled):
                selected.add(str(key))
    else:
        selected.update(str(section) for section in _coerce_sequence(raw_sections))
    selected.add(SECTION_METADATA)
    # Launch arguments belong with the executable they run.
    if SECTION_EXECUTABLE_PATHS in selected:
        selected.add(SECTION_LAUNCH_CONFIG)
    normalized["sections"] = sorted(selected)
    return normalized


def _has_source_executable(game: Mapping[str, object]) -> bool:
    executable_paths = _game_section(game, SECTION_EXECUTABLE_PATHS)
    return bool(_coerce_text(executable_paths.get("exe_path")).strip())


def inspect_external_library(source: object, path: object) -> dict[str, object]:
    from core.external_import import read_external_library

    backup, stats = read_external_library(source, path)
    plan = _build_import_plan(backup)
    warnings = _build_backup_warnings(backup)
    cover_files = _plan_cover_files(plan, {SECTION_COVERS}, "overwrite", warnings)
    # "Only fill missing" keeps local covers on matched games; the warnings
    # are the same as the overwrite pass, so they are not collected twice.
    fill_cover_files = _plan_cover_files(plan, {SECTION_COVERS}, "fill_missing", [])
    ambiguous_games = [item for item in plan if item.get("status") == "ambiguous"]
    wishlist_games = sum(
        1
        for item in plan
        if item.get("status") == "new"
        and not _has_source_executable(_coerce_mapping(item.get("game")))
    )

    return {
        "source": str(source or "").strip().lower(),
        "schema_version": stats.get("schema_version", ""),
        "available_sections": _available_backup_sections(backup, source_covers=True),
        "counts": {
            "total_games": len(plan) + int(str(stats.get("skipped_no_identity", 0))),
            "matched_games": sum(1 for item in plan if item.get("status") == "matched"),
            "new_games": sum(1 for item in plan if item.get("status") == "new"),
            "wishlist_games": wishlist_games,
            "ambiguous_games": len(ambiguous_games),
            "covers_to_copy": len(cover_files),
            "covers_to_fill": len(fill_cover_files),
            "skipped_no_identity": int(str(stats.get("skipped_no_identity", 0))),
            "skipped_unreadable": int(str(stats.get("skipped_unreadable", 0))),
            "unusable_folders": int(str(stats.get("unusable_folders", 0))),
            "dropped_paths": int(str(stats.get("dropped_paths", 0))),
            "warnings": len(warnings),
        },
        "warnings": warnings,
        "ambiguous_games": [
            {
                "title": item.get("title", ""),
                "reason": item.get("reason", ""),
                "candidate_count": item.get("candidate_count", 0),
            }
            for item in ambiguous_games
        ],
    }


def _imported_membership_names(backup: Mapping[str, object]) -> list[str]:
    names: list[str] = []
    for raw_game in _coerce_sequence(_coerce_mapping(backup).get("games")):
        user_state = _game_section(_coerce_mapping(raw_game), SECTION_USER_STATE)
        names_json = _collections_json_text(user_state.get("collections"))
        names.extend(cast(list[str], json.loads(names_json)))
    return names


def _register_imported_collections(backup: Mapping[str, object]) -> None:
    """Add collection names the source assigned to games but wLib lacks, since
    membership only shows for collections in the registry."""
    from core.database import create_collection, get_collections

    known = {name.casefold() for name in get_collections()}
    for raw_game in _coerce_sequence(_coerce_mapping(backup).get("games")):
        user_state = _game_section(_coerce_mapping(raw_game), SECTION_USER_STATE)
        names_json = _collections_json_text(user_state.get("collections"))
        for name in cast(list[str], json.loads(names_json)):
            if name.casefold() in known:
                continue
            try:
                _ = create_collection(name)
            except ValueError as exc:
                print(f"[wLib] Skipped imported collection {name!r}: {exc}")
                continue
            known.add(name.casefold())


def _pick_imported_latest(game_ids: Sequence[int]) -> None:
    """Pick the shown latest version from the imported LC latest version.

    The import writes `lc_latest_version` and the LC state row follows it;
    `latest_version` and `latest_site` are then picked by the normal site
    rules, the same as after an update check.
    """
    if not game_ids:
        return
    from core.sources.state import resolve_latest

    try:
        with closing(get_connection()) as conn, conn:
            _ = conn.execute("BEGIN IMMEDIATE")
            for game_id in game_ids:
                _ = resolve_latest(
                    game_id,
                    connection=conn,
                    columns=("latest_version", "latest_site"),
                )
    except sqlite3.Error as exc:
        # The import is saved; the update check after it picks again.
        print(
            "[wLib] Picking the imported latest version failed: " + type(exc).__name__
        )


def import_external_library(
    source: object, path: object, options: Mapping[str, object] | None = None
) -> dict[str, object]:
    from core.external_import import read_external_library

    backup, stats = read_external_library(source, path)
    raw_options = dict(options or {})
    include_not_installed = (
        _coerce_bool(raw_options["include_not_installed"])
        if "include_not_installed" in raw_options
        and raw_options["include_not_installed"] is not None
        else True
    )
    skipped_not_installed = 0
    if not include_not_installed:
        plan = _build_import_plan(backup)
        kept_games: list[dict[str, object]] = []
        for item in plan:
            source_game = _coerce_mapping(item.get("game"))
            if item.get("status") == "new" and not _has_source_executable(source_game):
                skipped_not_installed += 1
                continue
            kept_games.append(dict(source_game))
        backup = dict(backup)
        backup["games"] = kept_games

    result = apply_library_backup(
        backup,
        _external_import_options(options),
        source_covers=True,
        merge_imported_source_tags=True,
        apply_block_network_default=True,
    )
    if SECTION_USER_STATE in _coerce_sequence(result.get("selected_sections")):
        try:
            _register_imported_collections(backup)
        except Exception as exc:
            # The games are already committed; failing the whole call here would
            # report an import that happened as failed. A later import retries
            # the registry, and membership stays stored in the meantime.
            print(f"[wLib] Failed to register imported collections: {exc}")
    created_ids = {
        int(str(game_id)) for game_id in _coerce_sequence(result.get("created_ids"))
    }
    if str(source or "").strip().lower() == "lewdcorner_launcher":
        _pick_imported_latest(
            [
                *created_ids,
                *(
                    int(str(game_id))
                    for game_id in _coerce_sequence(result.get("updated_ids"))
                ),
            ]
        )
    wishlist_games = (
        sum(
            1
            for row in _local_games()
            if int(str(row.get("id", 0))) in created_ids
            and database.is_game_wishlisted(row)
        )
        if created_ids
        else 0
    )
    skipped_no_identity = int(str(stats.get("skipped_no_identity", 0)))
    result["skipped"] = (
        int(str(result.get("skipped", 0))) + skipped_no_identity + skipped_not_installed
    )
    result["skipped_no_identity"] = skipped_no_identity
    result["skipped_unreadable"] = int(str(stats.get("skipped_unreadable", 0)))
    result["skipped_not_installed"] = skipped_not_installed
    result["wishlist_games"] = wishlist_games
    result["unusable_folders"] = int(str(stats.get("unusable_folders", 0)))
    result["dropped_paths"] = int(str(stats.get("dropped_paths", 0)))
    result["schema_version"] = stats.get("schema_version", "")
    result["source"] = str(source or "").strip().lower()
    return result

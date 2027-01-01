# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
from contextlib import closing
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock

import pytest

from core.api import Api
from core.api_mixins.base import (
    SOURCES_RESOLVED_ONCE_SETTING,
    SOURCE_TAGS_MERGED_ONCE_SETTING,
)
from core import database
from core.database import (
    add_game,
    add_game_launch_target,
    create_collection,
    delete_game,
    get_all_games,
    get_collections,
    get_new_game_collection,
    get_connection,
    get_setting,
    init_db,
    list_game_launch_targets,
    set_game_collections,
    store_thread_update,
    update_game,
    update_setting,
)
from core.library_backup import (
    SUPPORTED_IMPORT_SECTIONS,
    BACKUP_FORMAT,
    BACKUP_FORMAT_VERSION,
    SECTION_METADATA,
    SECTION_EXECUTABLE_PATHS,
    SECTION_LAUNCH_CONFIG,
    SECTION_LAUNCH_TARGETS,
    SECTION_SETTINGS_GENERAL,
    SECTION_SETTINGS_PATHS,
    SECTION_USER_STATE,
    BackupValidationError,
    build_library_backup,
    build_sync_backup,
    encrypt_library_backup,
    decrypt_library_backup,
    load_library_backup,
    apply_library_backup,
    SYNC_SECTIONS,
)


def test_sandbox_backup_exports_preferences_without_storage(tmp_path, monkeypatch):
    monkeypatch.setattr("core.database.DATA_DIR", str(tmp_path))
    add_game("Sandboxed", "/games/game", sandbox_enabled=True)
    update_setting("sandbox_new_games", "true")
    update_setting("sandboxie_custom_path", r"C:\Tools\Sandboxie\Start.exe")
    sandbox = tmp_path / "sandbox" / "1" / "home"
    sandbox.mkdir(parents=True)
    (sandbox / "private-save").write_text("PRIVATE_SANDBOX_CONTENT")
    backup = build_library_backup(
        {
            "sections": [
                SECTION_METADATA,
                SECTION_LAUNCH_CONFIG,
                SECTION_SETTINGS_GENERAL,
                SECTION_SETTINGS_PATHS,
            ]
        }
    )
    assert backup["games"][0]["launch_config"]["sandbox_enabled"] == 1
    assert backup["settings"]["general"]["sandbox_new_games"] == "true"
    assert (
        backup["settings"]["paths"]["sandboxie_custom_path"]
        == r"C:\Tools\Sandboxie\Start.exe"
    )
    serialized = json.dumps(backup)
    assert str(sandbox) not in serialized
    assert "private-save" not in serialized
    assert "PRIVATE_SANDBOX_CONTENT" not in serialized
    sync = build_sync_backup("2026-10-25T00:00:00Z", "test-device")
    assert sync["settings"]["general"]["sandbox_new_games"] == "true"
    assert "sandboxie_custom_path" not in json.dumps(sync)
    assert "sandbox_enabled" not in json.dumps(sync)


def test_display_server_backup_and_sync_round_trip():
    game_id = add_game(
        "Display", "/game", f95_url="https://f95zone.to/threads/display.123/"
    )
    update_game(game_id, {"display_server": "x11"})
    options = {"sections": [SECTION_LAUNCH_CONFIG]}
    backup = build_library_backup(options)
    assert backup["games"][0]["launch_config"]["display_server"] == "x11"
    sync = build_sync_backup("2026-12-04T00:00:00Z", "peer")
    assert sync["games"][0]["user_state"]["display_server"] == "x11"

    delete_game(game_id)
    apply_library_backup(backup, options)
    game = get_all_games()[0]
    assert game["display_server"] == "x11"
    backup["games"][0]["launch_config"]["display_server"] = "default"
    apply_library_backup(backup, options)
    assert get_all_games()[0]["display_server"] == "x11"

    update_game(game["id"], {"display_server": "default"})
    apply_library_backup(
        sync, {"sections": SYNC_SECTIONS}, sync=True, merge_mode="fill_missing"
    )
    assert get_all_games()[0]["display_server"] == "x11"
    sync["games"][0]["user_state"]["display_server"] = "default"
    apply_library_backup(sync, {"sections": SYNC_SECTIONS}, sync=True)
    assert get_all_games()[0]["display_server"] == "x11"


@pytest.mark.parametrize("launch_config", [{}, {"display_server": "mir"}])
def test_display_server_backup_missing_or_unknown_value(launch_config):
    game_id = add_game(
        "Display", "/game", f95_url="https://f95zone.to/threads/display.123/"
    )
    update_game(game_id, {"display_server": "x11"})
    options = {"sections": [SECTION_LAUNCH_CONFIG]}
    backup = build_library_backup(options)
    backup["games"][0]["launch_config"] = {"run_wayland": 1, **launch_config}
    delete_game(game_id)
    apply_library_backup(backup, options)
    assert get_all_games()[0]["display_server"] == "default"
    assert get_all_games()[0]["run_wayland"] == 1


def test_global_display_server_is_device_local():
    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    api = Api()
    key = "game_display_server"
    assert api.get_settings()[key] == "auto"
    assert api.save_settings({key: "x11"})["success"]
    invalid = api.save_settings({key: "mir"})
    assert invalid == {
        "success": False,
        "field": key,
        "error": "Display server must be Auto, X11, or Wayland",
    }
    assert api.get_settings()[key] == "x11"

    backup = build_library_backup()
    sync = build_sync_backup("2026-12-04T00:00:00Z", "peer")
    for payload in (backup, sync):
        assert key not in json.dumps(payload)
        payload["settings"]["general"][key] = "wayland"
    apply_library_backup(backup, {"sections": [SECTION_SETTINGS_GENERAL]})
    apply_library_backup(sync, {"sections": SYNC_SECTIONS}, sync=True)
    assert api.get_settings()[key] == "x11"


def test_locale_emulator_path_is_a_path_setting():
    update_setting("locale_emulator_path", r"D:\Tools\LE\LEProc.exe")
    backup = build_library_backup({"sections": [SECTION_SETTINGS_PATHS]})
    assert (
        backup["settings"]["paths"]["locale_emulator_path"] == r"D:\Tools\LE\LEProc.exe"
    )
    sync = build_sync_backup("2026-11-19T00:00:00Z", "test-device")
    assert "locale_emulator_path" not in json.dumps(sync)


def _locale_emulator_backup(tmp_path):
    return write_backup(
        tmp_path / "locale.json",
        {
            **base_backup([]),
            "settings": {"paths": {"locale_emulator_path": r"D:\Tools\LE\LEProc.exe"}},
        },
    )


def test_locale_emulator_path_import_on_windows(tmp_path, monkeypatch):
    monkeypatch.setattr("core.library_backup.is_windows", lambda: True)
    update_setting("locale_emulator_path", "")
    path = _locale_emulator_backup(tmp_path)
    assert Api().import_library_backup(str(path))["success"]
    assert get_setting("locale_emulator_path") == r"D:\Tools\LE\LEProc.exe"


def test_locale_emulator_path_import_on_linux_is_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr("core.library_backup.is_windows", lambda: False)
    update_setting("locale_emulator_path", "local-value")
    path = _locale_emulator_backup(tmp_path)
    api = Api()
    inspection = api.inspect_library_backup(str(path))
    assert any(
        warning["type"] == "foreign_path" and warning["field"] == "locale_emulator_path"
        for warning in inspection["warnings"]
    )
    assert api.import_library_backup(str(path))["success"]
    assert get_setting("locale_emulator_path") == "local-value"


@pytest.mark.parametrize("stored", [False, True])
def test_old_backup_preserves_local_sandbox_preference(stored):
    add_game("Existing", "/game", sandbox_enabled=stored)
    backup = base_backup(
        [
            {
                "metadata": {"title": "Existing"},
                "launch_config": {"launch_mode": "native"},
            }
        ]
    )
    result = apply_library_backup(backup)
    assert result["updated"] == 1
    assert get_all_games()[0]["sandbox_enabled"] == int(stored)


@pytest.mark.parametrize("enabled", [False, True])
def test_backup_sandbox_value_overrides_local_default(enabled):
    update_setting("sandbox_new_games", "true" if not enabled else "false")
    backup = base_backup(
        [
            {
                "metadata": {"title": "Imported"},
                "launch_config": {"sandbox_enabled": enabled},
            }
        ]
    )
    assert apply_library_backup(backup)["created"] == 1
    assert get_all_games()[0]["sandbox_enabled"] == int(enabled)
    backup["games"][0]["launch_config"]["sandbox_enabled"] = not enabled
    assert apply_library_backup(backup)["updated"] == 1
    assert get_all_games()[0]["sandbox_enabled"] == int(not enabled)


@pytest.mark.parametrize("sync", [False, True])
def test_backup_and_sync_missing_block_network_stays_off_despite_default(
    sync, monkeypatch
):
    monkeypatch.setattr("core.database.is_windows", lambda: False)
    update_setting("block_network_new_games", "true")
    payload = base_backup(
        [
            {
                "metadata": {
                    "title": "Legacy Backup Game",
                    "f95_url": "https://f95zone.to/threads/legacy.321/",
                },
                "user_state": {"play_status": "Playing"},
                "launch_config": {"launch_mode": "native"},
            }
        ]
    )
    result = apply_library_backup(payload, sync=sync)
    assert result["created"] == 1
    assert get_all_games()[0]["block_network"] == 0


@pytest.mark.parametrize("sync", [False, True])
def test_backup_and_sync_without_block_network_default_keeps_local_setting(sync):
    update_setting("block_network_new_games", "true")
    payload = {
        **base_backup([]),
        "settings": {"general": {"sandbox_new_games": "false"}},
    }
    apply_library_backup(payload, {"sections": [SECTION_SETTINGS_GENERAL]}, sync=sync)
    assert get_setting("block_network_new_games") == "true"


def test_block_network_new_games_round_trips_in_backup_and_sync():
    update_setting("block_network_new_games", "true")
    backup = build_library_backup({"sections": [SECTION_SETTINGS_GENERAL]})
    sync = build_sync_backup("2026-12-24T00:00:00Z", "dev-a")
    assert backup["settings"]["general"]["block_network_new_games"] == "true"
    assert sync["settings"]["general"]["block_network_new_games"] == "true"
    update_setting("block_network_new_games", "false")
    apply_library_backup(backup, {"sections": [SECTION_SETTINGS_GENERAL]})
    assert get_setting("block_network_new_games") == "true"
    update_setting("block_network_new_games", "false")
    apply_library_backup(sync, {"sections": [SECTION_SETTINGS_GENERAL]}, sync=True)
    assert get_setting("block_network_new_games") == "true"


def test_sandboxie_path_import_on_linux_is_reported_and_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr("core.library_backup.is_windows", lambda: False)
    update_setting("sandboxie_custom_path", "local-value")
    path = write_backup(
        tmp_path / "sandbox.json",
        {
            **base_backup([]),
            "settings": {
                "general": {"sandbox_new_games": "true"},
                "paths": {"sandboxie_custom_path": r"C:\Sandboxie\Start.exe"},
            },
        },
    )
    api = Api()
    inspection = api.inspect_library_backup(str(path))
    assert any(
        warning["type"] == "foreign_path"
        and warning["field"] == "sandboxie_custom_path"
        for warning in inspection["warnings"]
    )
    assert api.import_library_backup(str(path))["success"]
    assert get_setting("sandboxie_custom_path") == "local-value"
    assert get_setting("sandbox_new_games") == "true"


def test_encryption_round_trip_and_fresh_nonce():
    payload = base_backup([{"metadata": {"title": "Private game"}}])
    first = encrypt_library_backup(payload, "test passphrase")
    second = encrypt_library_backup(payload, "test passphrase")
    assert decrypt_library_backup(first, "test passphrase") == payload
    assert first["nonce"] != second["nonce"]
    assert first["ciphertext"] != second["ciphertext"]
    assert "Private game" not in json.dumps(first)
    with pytest.raises(BackupValidationError, match="passphrase") as error:
        decrypt_library_backup(first)
    assert error.value.error_code == "passphrase_required"
    with pytest.raises(BackupValidationError) as error:
        decrypt_library_backup(first, "wrong")
    assert error.value.error_code == "decrypt_failed"


@pytest.mark.parametrize("tamper", ["ciphertext", "kdf", "nonce"])
def test_encryption_tampering_rejected(tamper):
    envelope = encrypt_library_backup(base_backup([]), "test")
    if tamper == "kdf":
        envelope["kdf"]["n"] = 2
    else:
        envelope[tamper] = "AAAA"
    with pytest.raises(BackupValidationError) as error:
        decrypt_library_backup(envelope, "test")
    assert error.value.error_code == "decrypt_failed"


def test_future_envelope_rejected():
    with pytest.raises(BackupValidationError) as error:
        decrypt_library_backup({"format": "wlib.encrypted", "format_version": 2})
    assert error.value.error_code == "unsupported_format_version"


def test_encrypted_backup_api(tmp_path, capsys):
    add_game(
        "Secret", "/local/game.exe", f95_url="https://f95zone.to/threads/secret.123/"
    )
    path = str(tmp_path / "encrypted.json")
    api = Api()
    result = api.export_library_backup(destination_path=path, passphrase="phrase")
    assert result["success"] and result["encrypted"]
    assert api.inspect_library_backup(path)["error_code"] == "passphrase_required"
    assert (
        api.import_library_backup(path, passphrase="wrong")["error_code"]
        == "decrypt_failed"
    )
    assert api.inspect_library_backup(path, "phrase")["counts"]["total_games"] == 1
    assert api.import_library_backup(path, passphrase="phrase")["success"]
    output = capsys.readouterr()
    assert "phrase" not in output.out + output.err


def test_sync_payload_excludes_machine_paths_and_secrets(tmp_path):
    game_id = add_game(
        "Game",
        "/secret/game.exe",
        cover_image="/secret/cover.png",
        custom_prefix="/secret/prefix",
    )
    add_game_launch_target(game_id, "Extra", "/secret/extra.exe")
    for key in (
        "sync_dropbox_refresh_token",
        "sync_encryption_key",
        "sync_encryption_salt",
        "sync_folder_path",
    ):
        update_setting(key, "SECRET_VALUE")
    update_setting("proton_path", "/secret/proton")
    sync = build_sync_backup("2026-10-09T00:00:00Z", "test-device")
    serialized = json.dumps(sync)
    assert "/secret" not in serialized and "SECRET_VALUE" not in serialized
    assert not any(
        section in sync["games"][0]
        for section in ("launch_config", "launch_targets", "executable_paths")
    )
    assert "paths" not in sync["settings"]
    assert load_library_backup(write_backup(tmp_path / "sync.json", sync)) == sync
    exported = json.dumps(
        build_library_backup(
            {
                "sections": [
                    *SYNC_SECTIONS,
                    SECTION_SETTINGS_PATHS,
                    SECTION_LAUNCH_CONFIG,
                    SECTION_EXECUTABLE_PATHS,
                    SECTION_LAUNCH_TARGETS,
                ]
            }
        )
    )
    assert "sync_" not in exported and "SECRET_VALUE" not in exported


def test_mirror_preserves_paths_deletes_targets_and_snapshots(tmp_path):
    keep = add_game("Manual", "/local/game.exe", launch_mode="native")
    remove = add_game("Gone", "/gone.exe")
    add_game_launch_target(keep, "Keep", "/keep.exe")
    add_game_launch_target(remove, "Remove", "/remove.exe")
    payload = base_backup(
        [
            {"metadata": {"title": "Manual"}, "user_state": {"rating": "8"}},
            {"metadata": {"title": "New", "developer": "Dev"}},
        ]
    )
    result = apply_library_backup(
        payload, {"sections": SYNC_SECTIONS}, mirror=True, sync=True
    )
    assert result["deleted"] == 1 and result["created"] == 1
    games = {game["title"]: game for game in get_all_games()}
    assert games["Manual"]["exe_path"] == "/local/game.exe"
    assert games["Manual"]["launch_mode"] == "native"
    assert games["Manual"]["rating"] == "8"
    assert games["New"]["exe_path"] == ""
    assert len(list_game_launch_targets(keep)) == 1
    assert list_game_launch_targets(remove) == []
    (snapshot,) = (tmp_path / "sync" / "snapshots").glob("*.json")
    assert len(load_library_backup(snapshot)["games"]) == 2


def test_mirror_keeps_ambiguous_manual_games():
    add_game("Duplicate", "/one.exe")
    add_game("Duplicate", "/two.exe")
    result = apply_library_backup(
        base_backup([{"metadata": {"title": "Duplicate"}}]),
        {"sections": SYNC_SECTIONS},
        mirror=True,
        sync=True,
    )
    assert result["ambiguous"] == 1
    assert result["deleted"] == 0
    assert len(get_all_games()) == 2


def test_sync_keeps_ambiguous_remote_game_as_its_own_entry():
    add_game("Duplicate", "/one.exe")
    add_game("Duplicate", "/two.exe")
    uid = "ab" * 16
    result = apply_library_backup(
        base_backup([{"uid": uid, "metadata": {"title": "Duplicate"}}]),
        {"sections": SYNC_SECTIONS},
        mirror=True,
        sync=True,
    )
    assert result["ambiguous"] == 1
    assert result["deleted"] == 0
    games = get_all_games()
    assert len(games) == 3
    # The remote game now has its own row, so the next push keeps it.
    assert [g for g in games if g.get("sync_uid") == uid]


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    db_file = tmp_path / "test_wlib_backup.db"
    monkeypatch.setattr("core.database.DB_PATH", str(db_file))
    init_db()
    # pytest removes tmp_path; deleting the file here races with background
    # threads that still hold it open, which Windows refuses.
    yield


def write_backup(path: Path, payload: dict[str, object]) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def base_backup(games: list[dict[str, object]]) -> dict[str, object]:
    return {
        "format": BACKUP_FORMAT,
        "format_version": BACKUP_FORMAT_VERSION,
        "exported_at": "2026-05-05T12:00:00",
        "app": {"name": "wLib", "version": "test"},
        "selected_sections": [
            SECTION_USER_STATE,
            SECTION_LAUNCH_CONFIG,
            SECTION_EXECUTABLE_PATHS,
            SECTION_LAUNCH_TARGETS,
            SECTION_SETTINGS_GENERAL,
            SECTION_SETTINGS_PATHS,
        ],
        "games": games,
    }


@pytest.mark.parametrize(
    "invalid", [None, 42, "bad", {}, {"metadata": "bad"}, {"metadata": {"title": " "}}]
)
def test_invalid_game_records_rejected_before_import(tmp_path, invalid):
    payload = base_backup([{"metadata": {"title": "Valid"}}])
    payload["games"] = [{"metadata": {"title": "Valid"}}, invalid]
    path = write_backup(tmp_path / "invalid.json", payload)
    api = Api()
    assert api.inspect_library_backup(str(path))["success"] is False
    assert api.import_library_backup(str(path))["success"] is False
    assert get_all_games() == []


@pytest.mark.parametrize(
    "targets",
    [[{"label": "Broken"}], None, "bad", [None], [{"label": "Broken", "exe_path": 42}]],
)
def test_invalid_targets_preserve_existing_targets(tmp_path, targets):
    url = "https://f95zone.to/threads/game.123/"
    game_id = add_game("Original", "", f95_url=url)
    assert game_id is not None
    add_game_launch_target(game_id, "Existing", "/game.sh")
    before = list_game_launch_targets(game_id)
    payload = base_backup(
        [{"metadata": {"title": "Changed", "f95_url": url}, "launch_targets": targets}]
    )
    path = write_backup(tmp_path / "invalid.json", payload)
    assert Api().import_library_backup(str(path))["success"] is False
    assert list_game_launch_targets(game_id) == before
    assert get_all_games()[0]["title"] == "Original"


@pytest.mark.parametrize("include_targets", [False, True])
def test_missing_targets_preserved_and_empty_targets_clear(tmp_path, include_targets):
    url = "https://f95zone.to/threads/game.123/"
    game_id = add_game("Original", "", f95_url=url)
    assert game_id is not None
    add_game_launch_target(game_id, "Existing", "/game.sh")
    game = {"metadata": {"title": "Original", "f95_url": url}}
    if include_targets:
        game["launch_targets"] = []
    path = write_backup(tmp_path / "targets.json", base_backup([game]))
    assert Api().import_library_backup(str(path))["success"] is True
    assert len(list_game_launch_targets(game_id)) == (0 if include_targets else 1)


def test_tag_colors_backup_selection_and_validation(tmp_path):
    from core.database import get_tag_colors

    add_game("Backup fixture", "/tmp/game.exe")
    api = Api()
    api.set_tag_color("Sandbox", "green")
    destination = tmp_path / "colors.json"
    assert api.export_library_backup(
        {"sections": [SECTION_SETTINGS_GENERAL, SECTION_METADATA]}, str(destination)
    )["success"]
    backup = json.loads(destination.read_text())
    assert json.loads(backup["settings"]["general"]["tag_colors"]) == {
        "sandbox": "green"
    }
    backup["settings"]["general"]["tag_colors"] = {"Sandbox": "blue", "bad": "magenta"}
    destination.write_text(json.dumps(backup))
    assert api.import_library_backup(
        str(destination), {"sections": [SECTION_METADATA]}
    )["success"]
    assert get_tag_colors() == {"sandbox": "green"}
    assert api.import_library_backup(
        str(destination), {"sections": [SECTION_SETTINGS_GENERAL]}
    )["success"]
    assert get_tag_colors() == {"sandbox": "blue"}


def test_library_filter_presets_round_trip_through_backup(tmp_path):
    api = Api()
    saved = api.save_library_filter_presets(
        [
            {
                "name": "Ren'Py now",
                "filterCollection": "Favorites",
                "filterStatuses": ["Playing"],
                "filterInstallState": "installed",
                "filterSources": ["dlsite"],
                "filterEngines": ["Ren'Py"],
                "filterTags": ["dating-sim"],
                "sortBy": "rating",
                "sortDir": "desc",
            }
        ]
    )
    assert saved["success"]

    sections = [SECTION_SETTINGS_GENERAL]
    destination = tmp_path / "presets.json"
    result = api.export_library_backup({"sections": sections}, str(destination))
    assert result["success"]
    backup = json.loads(destination.read_text(encoding="utf-8"))
    assert json.loads(backup["settings"]["general"]["library_filter_presets"]) == [
        {
            "name": "Ren'Py now",
            "filterCollection": "Favorites",
            "filterStatuses": ["Playing"],
            "filterOwnership": "",
            "filterInstallState": "installed",
            "filterMinRating": "",
            "filterThreadStates": [],
            "filterSourceIssues": [],
            "filterSources": ["dlsite"],
            "filterEngines": ["Ren'Py"],
            "filterTags": ["dating-sim"],
            "filterExcludedSources": [],
            "filterExcludedEngines": [],
            "filterExcludedTags": [],
            "filterSeries": [],
            "filterExcludedSeries": [],
            "filterTagMatch": "all",
            "filterSourceMatch": "any",
            "orGroups": [],
            "sortBy": "rating",
            "sortDir": "desc",
        }
    ]

    update_setting("library_filter_presets", "[]")
    result = api.import_library_backup(str(destination), {"sections": sections})
    assert result["success"]
    restored = api.get_settings()["library_filter_presets"]
    assert [preset["name"] for preset in restored] == ["Ren'Py now"]
    assert restored[0]["filterSources"] == ["dlsite"]


def test_library_filter_presets_keep_excluded_values_through_backup(tmp_path):
    api = Api()
    saved = api.save_library_filter_presets(
        [
            {
                "name": "No NTR",
                "filterTags": ["3dcg"],
                "filterExcludedTags": ["netorare"],
                "filterExcludedEngines": ["RPGM"],
                "filterExcludedSources": ["dlsite"],
            },
            {"name": "Old preset", "filterTags": ["sandbox"]},
        ]
    )
    assert saved["success"]

    sections = [SECTION_SETTINGS_GENERAL]
    destination = tmp_path / "excluded-presets.json"
    result = api.export_library_backup({"sections": sections}, str(destination))
    assert result["success"]

    update_setting("library_filter_presets", "[]")
    result = api.import_library_backup(str(destination), {"sections": sections})
    assert result["success"]
    restored = api.get_settings()["library_filter_presets"]
    assert [preset["name"] for preset in restored] == ["No NTR", "Old preset"]
    assert restored[0]["filterTags"] == ["3dcg"]
    assert restored[0]["filterExcludedTags"] == ["netorare"]
    assert restored[0]["filterExcludedEngines"] == ["RPGM"]
    assert restored[0]["filterExcludedSources"] == ["dlsite"]
    assert restored[1]["filterTags"] == ["sandbox"]
    assert restored[1]["filterExcludedTags"] == []
    assert restored[1]["filterExcludedEngines"] == []
    assert restored[1]["filterExcludedSources"] == []


def test_library_filter_presets_keep_or_groups_and_match_choices_through_backup(
    tmp_path,
):
    api = Api()
    saved = api.save_library_filter_presets(
        [
            {
                "name": "Up next",
                "filterInstallState": "installed",
                "filterStatuses": ["Plan to play"],
                "filterTagMatch": "any",
                "filterSourceMatch": "all",
                "filterTags": ["3dcg", "sandbox", "\u0000none"],
                "orGroups": [
                    {
                        "filterInstallState": "wishlist",
                        "filterStatuses": ["Not started"],
                        "filterSources": ["f95", "lc"],
                        "filterExcludedTags": ["\u0000none"],
                        "filterSourceMatch": "all",
                        "filterTagMatch": "any",
                    }
                ],
                "sortBy": "weighted_rating",
                "sortDir": "desc",
            }
        ]
    )
    assert saved["success"]

    sections = [SECTION_SETTINGS_GENERAL]
    destination = tmp_path / "or-group-presets.json"
    result = api.export_library_backup({"sections": sections}, str(destination))
    assert result["success"]

    update_setting("library_filter_presets", "[]")
    result = api.import_library_backup(str(destination), {"sections": sections})
    assert result["success"]
    restored = api.get_settings()["library_filter_presets"]
    assert len(restored) == 1
    preset = restored[0]
    assert preset["name"] == "Up next"
    assert preset["filterInstallState"] == "installed"
    assert preset["filterStatuses"] == ["Plan to play"]
    assert preset["filterTagMatch"] == "any"
    assert preset["filterTags"] == ["3dcg", "sandbox", "\u0000none"]
    assert preset["filterSourceMatch"] == "all"
    assert len(preset["orGroups"]) == 1
    assert preset["orGroups"][0]["filterOwnership"] == "wishlist"
    assert preset["orGroups"][0]["filterInstallState"] == ""
    assert preset["orGroups"][0]["filterStatuses"] == ["Not started"]
    assert preset["orGroups"][0]["filterSources"] == ["f95", "lc"]
    assert preset["orGroups"][0]["filterSourceMatch"] == "all"
    assert preset["orGroups"][0]["filterTagMatch"] == "any"
    assert preset["orGroups"][0]["filterExcludedTags"] == ["\u0000none"]


def test_collections_and_membership_round_trip(tmp_path):
    api = Api()
    game_id = add_game(
        "Collected",
        "/tmp/game.exe",
        f95_url="https://f95zone.to/threads/collected.123/",
    )
    assert game_id is not None
    create_collection("Backlog", game_id=game_id)
    create_collection("Best of")
    assert set_game_collections(game_id, ["Backlog", "Best of"]) == [
        "Backlog",
        "Best of",
    ]
    sections = [
        SECTION_USER_STATE,
        SECTION_SETTINGS_GENERAL,
    ]
    destination = tmp_path / "backup.json"
    result = api.export_library_backup({"sections": sections}, str(destination))
    assert result["success"]
    backup = json.loads(destination.read_text(encoding="utf-8"))
    exported_game = backup["games"][0]
    assert exported_game[SECTION_USER_STATE]["collections"] == ["Backlog", "Best of"]
    assert json.loads(backup["settings"]["general"]["collections"]) == [
        "Backlog",
        "Best of",
    ]

    # Wipe local state, then import restores collections and membership.
    update_setting("collections", "[]")
    conn = get_connection()
    conn.execute("UPDATE games SET collections = '[]'")
    conn.commit()
    conn.close()
    result = api.import_library_backup(str(destination), {"sections": sections})
    assert result["success"]
    assert get_collections() == ["Backlog", "Best of"]
    game = get_all_games()[0]
    assert game["collections"] == ["Backlog", "Best of"]


def test_older_backup_without_collections_leaves_them_unchanged(tmp_path):
    api = Api()
    game_id = add_game(
        "Legacy",
        "/tmp/legacy.exe",
        f95_url="https://f95zone.to/threads/legacy.124/",
    )
    assert game_id is not None
    create_collection("Backlog", game_id=game_id)

    older = tmp_path / "older.json"
    older.write_text(
        json.dumps(
            {
                "format": BACKUP_FORMAT,
                "format_version": BACKUP_FORMAT_VERSION,
                "exported_at": "2020-01-01T00:00:00",
                "app": {"name": "wLib", "version": "0.0.1"},
                "selected_sections": [SECTION_USER_STATE],
                "games": [
                    {
                        "metadata": {
                            "title": "Legacy",
                            "f95_url": "https://f95zone.to/threads/legacy.124/",
                        },
                        SECTION_USER_STATE: {"play_status": "Playing"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    result = api.import_library_backup(str(older))
    assert result["success"]
    assert get_collections() == ["Backlog"]
    game = get_all_games()[0]
    assert game["collections"] == ["Backlog"]


def test_imported_membership_registers_its_collection(tmp_path):
    api = Api()
    add_game(
        "Ghost member",
        "/tmp/ghost.exe",
        f95_url="https://f95zone.to/threads/ghost.125/",
    )
    create_collection("Backlog")

    source = tmp_path / "ghost.json"
    source.write_text(
        json.dumps(
            {
                "format": BACKUP_FORMAT,
                "format_version": BACKUP_FORMAT_VERSION,
                "exported_at": "2020-01-01T00:00:00",
                "app": {"name": "wLib", "version": "0.0.1"},
                "selected_sections": [SECTION_USER_STATE],
                "games": [
                    {
                        "metadata": {
                            "title": "Ghost member",
                            "f95_url": "https://f95zone.to/threads/ghost.125/",
                        },
                        SECTION_USER_STATE: {
                            "collections": ["Ghost", "Backlog"],
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    result = api.import_library_backup(str(source))
    assert result["success"]
    game = get_all_games()[0]
    # The membership stays visible (and in later exports) because the import
    # registers the collection it names.
    assert game["collections"] == ["Ghost", "Backlog"]
    assert get_collections() == ["Backlog", "Ghost"]


def test_custom_status_and_urm_settings_round_trip(tmp_path):
    api = Api()
    game_id = add_game(
        "Custom",
        "/tmp/game.exe",
        f95_url="https://f95zone.to/threads/custom.123/",
        launch_mode="custom",
        command_line_args="xsystem35",
    )
    assert game_id is not None
    update_game(game_id, {"play_status": "Backlog"})
    source_path = str(tmp_path / "URM.rpa")
    assert api.save_settings(
        {"custom_play_statuses": ["Backlog"], "urm_rpa_path": source_path}
    )["success"]
    sections = [
        SECTION_USER_STATE,
        SECTION_LAUNCH_CONFIG,
        SECTION_SETTINGS_GENERAL,
        SECTION_SETTINGS_PATHS,
    ]
    destination = tmp_path / "backup.json"
    result = api.export_library_backup({"sections": sections}, str(destination))
    assert result["success"]
    backup = json.loads(destination.read_text(encoding="utf-8"))
    assert "urm_rpa_path" not in backup["settings"]["general"]
    assert backup["settings"]["paths"]["urm_rpa_path"] == source_path
    update_game(game_id, {"play_status": "Playing", "launch_mode": "auto"})
    update_setting("custom_play_statuses", "[]")
    update_setting("urm_rpa_path", "")
    result = api.import_library_backup(str(destination), {"sections": sections})
    assert result["success"]
    game = get_all_games()[0]
    assert game["play_status"] == "Backlog"
    assert game["launch_mode"] == "custom"
    assert api.get_settings()["custom_play_statuses"] == ["Backlog"]
    assert api.get_settings()["urm_rpa_path"] == source_path


def test_export_writes_format_metadata_and_selected_sections(tmp_path):
    api = Api()
    game_id = add_game(
        title="Exported Game",
        exe_path="/tmp/exported/game.sh",
        f95_url="https://f95zone.to/threads/exported.12345/",
        version="1.0",
        cover_image="https://img.example/cover.jpg",
        tags="sandbox, romance",
        developer="Dev A",
        engine="Ren'Py",
    )
    assert game_id is not None
    update_game(game_id, {"play_status": "Playing", "is_favorite": True})
    add_game_launch_target(game_id, "Bonus", "/tmp/exported/bonus.sh")
    update_setting("wine_prefix_path", "/tmp/wlib-prefix")

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE games SET playtime_seconds = ?, progress = ? WHERE id = ?",
        (3661, "Chapter 4", game_id),
    )
    conn.commit()
    conn.close()

    result = api.export_library_backup(
        {
            "sections": [
                SECTION_USER_STATE,
                SECTION_LAUNCH_TARGETS,
                SECTION_SETTINGS_PATHS,
            ]
        },
        str(tmp_path / "library-export"),
    )

    assert result["success"] is True
    backup_path = Path(str(result["path"]))
    assert backup_path.name == "library-export.json"
    backup = json.loads(backup_path.read_text(encoding="utf-8"))
    assert backup["format"] == BACKUP_FORMAT
    assert backup["format_version"] == BACKUP_FORMAT_VERSION
    assert backup["app"]["version"]
    assert backup["selected_sections"] == [
        SECTION_LAUNCH_TARGETS,
        SECTION_SETTINGS_PATHS,
        SECTION_USER_STATE,
    ]

    exported_game = backup["games"][0]
    metadata = exported_game["metadata"]
    assert metadata["title"] == "Exported Game"
    assert metadata["developer"] == "Dev A"
    assert metadata["engine"] == "Ren'Py"
    assert metadata["tags"] == "sandbox, romance"
    assert metadata["f95_url"] == "https://f95zone.to/threads/exported.12345/"
    assert metadata["version"] == "1.0"
    assert metadata["cover_image_path"] == "https://img.example/cover.jpg"
    assert exported_game[SECTION_USER_STATE]["playtime_seconds"] == 3661
    assert exported_game[SECTION_LAUNCH_TARGETS][0]["label"] == "Bonus"
    assert "id" not in exported_game[SECTION_LAUNCH_TARGETS][0]
    assert SECTION_EXECUTABLE_PATHS not in exported_game
    assert "browser_session" not in json.dumps(backup)


def test_export_reports_invalid_destination(tmp_path):
    api = Api()
    result = api.export_library_backup({}, str(tmp_path / "missing" / "backup.json"))

    assert result["success"] is False
    assert result["error_code"] == "invalid_destination"


def test_export_is_synced_to_disk_before_replace(tmp_path, monkeypatch):
    destination = tmp_path / "backup.json"
    events: list[str] = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(fd: int) -> None:
        events.append("fsync")
        real_fsync(fd)

    def replace(src: str, dst: str) -> None:
        events.append("replace")
        real_replace(src, dst)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "replace", replace)
    result = Api().export_library_backup({}, str(destination))

    assert result["success"] is True
    assert events == ["fsync", "replace"]
    assert json.loads(destination.read_text(encoding="utf-8"))["format"]


def test_reimport_matches_games_without_url_or_developer(tmp_path):
    api = Api()
    add_game(title="Manual Game", exe_path="/games/manual/game.exe")
    add_game(title="Manual Game", exe_path="/games/other/game.exe")
    exported = api.export_library_backup({}, str(tmp_path / "backup.json"))

    result = api.import_library_backup(str(exported["path"]))

    assert result["success"] is True
    assert (result["created"], result["updated"]) == (0, 2)
    assert len(get_all_games()) == 2


def test_import_without_identity_sections_matches_unique_title(tmp_path):
    api = Api()
    game_id = add_game("Solo", "/solo.exe")
    assert game_id is not None
    # Exporting only user state leaves the record without any executable
    # identity, but the title is unique in the local library.
    destination = tmp_path / "user-state-only.json"
    exported = api.export_library_backup(
        {"sections": [SECTION_USER_STATE]}, str(destination)
    )
    assert exported["success"] is True

    result = api.import_library_backup(str(destination))

    assert result["success"] is True
    assert (result["created"], result["updated"]) == (0, 1)
    assert [game["id"] for game in get_all_games()] == [game_id]

    # Importing the same file again must not grow the library.
    again = api.import_library_backup(str(destination))
    assert (again["created"], again["updated"]) == (0, 1)
    assert len(get_all_games()) == 1


def test_reimport_without_executable_paths_does_not_duplicate_manual_game(
    tmp_path, monkeypatch
):
    """A game created without its backup path still matches the same record later."""
    api = Api()
    add_game(title="Manual Game", exe_path="/games/manual/game.exe")
    destination = tmp_path / "backup.json"
    assert api.export_library_backup({}, str(destination))["success"]

    # Simulate a second machine: an empty library that imports metadata only,
    # because executable paths are machine-specific and left unchecked.
    monkeypatch.setattr("core.database.DB_PATH", str(tmp_path / "fresh.db"))
    init_db()
    options = {"sections": [SECTION_METADATA]}
    first = api.import_library_backup(str(destination), options)
    assert (first["created"], first["updated"]) == (1, 0)
    assert get_all_games()[0]["exe_path"] == ""

    second = api.import_library_backup(str(destination), options)
    assert (second["created"], second["updated"]) == (0, 1)
    assert len(get_all_games()) == 1


def test_import_matches_exe_less_local_game_when_backup_path_differs(
    tmp_path, monkeypatch
):
    """A path the import will not write must not force a duplicate game."""
    api = Api()
    add_game(title="Manual Game", exe_path="/games/manual/game.exe")
    destination = tmp_path / "backup.json"
    assert api.export_library_backup({}, str(destination))["success"]

    monkeypatch.setattr("core.database.DB_PATH", str(tmp_path / "second.db"))
    init_db()
    add_game(title="Manual Game", exe_path="")
    result = api.import_library_backup(
        str(destination), {"sections": [SECTION_METADATA]}
    )
    assert (result["created"], result["updated"]) == (0, 1)
    assert len(get_all_games()) == 1


def test_import_records_without_identity_and_repeated_title_are_ambiguous(tmp_path):
    api = Api()
    add_game("Manual Game", "/games/manual/game.exe")
    add_game("Manual Game", "/games/other/game.exe")
    destination = tmp_path / "ambiguous.json"
    exported = api.export_library_backup(
        {"sections": [SECTION_USER_STATE]}, str(destination)
    )
    assert exported["success"] is True

    # The per-game identity tells this library's own copies apart.
    own = api.import_library_backup(str(destination))
    assert own["success"] is True
    assert (own["created"], own["updated"], own["ambiguous"]) == (0, 2, 0)

    # Without it (an older export) only the repeated title is left.
    payload = json.loads(destination.read_text(encoding="utf-8"))
    for game in payload["games"]:
        game.pop("uid", None)
    _ = write_backup(destination, payload)
    result = api.import_library_backup(str(destination))

    assert result["success"] is True
    assert result["created"] == 0
    assert result["ambiguous"] == 2
    assert len(get_all_games()) == 2


def test_import_with_url_matches_local_game_added_without_url(tmp_path):
    api = Api()
    local_id = add_game("Same Game", "/same.exe", developer="Same Dev")
    assert local_id is not None
    backup_path = write_backup(
        tmp_path / "with-url.json",
        base_backup(
            [
                {
                    "metadata": {
                        "title": "Same Game",
                        "developer": "Same Dev",
                        "f95_url": "https://f95zone.to/threads/same.4242/",
                    },
                    SECTION_USER_STATE: {"progress": "From backup"},
                }
            ]
        ),
    )

    result = api.import_library_backup(str(backup_path))

    assert result["success"] is True
    assert (result["created"], result["updated"]) == (0, 1)
    games = get_all_games()
    assert [game["id"] for game in games] == [local_id]
    assert games[0]["f95_url"] == "https://f95zone.to/threads/same.4242/"
    assert games[0]["exe_path"] == "/same.exe"


def test_import_with_url_keeps_local_game_with_another_thread(tmp_path):
    api = Api()
    local_id = add_game(
        "Same Game",
        "/same.exe",
        f95_url="https://f95zone.to/threads/same.4242/",
        developer="Same Dev",
    )
    assert local_id is not None
    backup_path = write_backup(
        tmp_path / "other-thread.json",
        base_backup(
            [
                {
                    "metadata": {
                        "title": "Same Game",
                        "developer": "Same Dev",
                        "f95_url": "https://f95zone.to/threads/same.9999/",
                    }
                }
            ]
        ),
    )

    result = api.import_library_backup(str(backup_path))

    assert result["success"] is True
    assert (result["created"], result["updated"]) == (1, 0)
    games = get_all_games()
    assert len(games) == 2
    assert {game["f95_url"] for game in games} == {
        "https://f95zone.to/threads/same.4242/",
        "https://f95zone.to/threads/same.9999/",
    }


def test_title_only_record_does_not_merge_into_game_with_thread(tmp_path):
    api = Api()
    url = "https://f95zone.to/threads/scraped.4343/"
    local_id = add_game("Shared Title", "/scraped.exe", f95_url=url, developer="Dev")
    assert local_id is not None
    backup_path = write_backup(
        tmp_path / "title-only.json",
        base_backup(
            [
                {
                    "metadata": {
                        "title": "Shared Title",
                        "f95_url": "",
                        "developer": "",
                    },
                    SECTION_USER_STATE: {"progress": "Manual copy"},
                }
            ]
        ),
    )

    result = api.import_library_backup(str(backup_path))

    assert result["success"] is True
    assert (result["created"], result["updated"]) == (1, 0)
    local = next(game for game in get_all_games() if game["id"] == local_id)
    assert (local["f95_url"], local["developer"]) == (url, "Dev")


def test_backup_without_manifest_ignores_empty_launch_target_lists(tmp_path):
    api = Api()
    path = tmp_path / "empty-targets.json"
    path.write_text(
        json.dumps(
            {
                "format": BACKUP_FORMAT,
                "format_version": BACKUP_FORMAT_VERSION,
                "exported_at": "2020-01-01T00:00:00",
                "app": {"name": "wLib", "version": "0.0.1"},
                "games": [{"metadata": {"title": "X"}, SECTION_LAUNCH_TARGETS: []}],
            }
        ),
        encoding="utf-8",
    )

    inspected = api.inspect_library_backup(str(path))

    assert inspected["success"] is True
    assert SECTION_LAUNCH_TARGETS not in cast(
        list[str], inspected["available_sections"]
    )


def test_backup_without_section_manifest_imports_present_sections(tmp_path):
    api = Api()
    game_id = add_game(
        "Legacy",
        "",
        f95_url="https://f95zone.to/threads/legacy.210/",
    )
    assert game_id is not None
    path = tmp_path / "no-manifest.json"
    path.write_text(
        json.dumps(
            {
                "format": BACKUP_FORMAT,
                "format_version": BACKUP_FORMAT_VERSION,
                "exported_at": "2020-01-01T00:00:00",
                "app": {"name": "wLib", "version": "0.0.1"},
                "games": [
                    {
                        "metadata": {
                            "title": "Legacy",
                            "f95_url": "https://f95zone.to/threads/legacy.210/",
                        },
                        SECTION_USER_STATE: {"progress": "Kept progress"},
                        SECTION_LAUNCH_TARGETS: [
                            {"label": "Bonus", "exe_path": "/backup/bonus.sh"}
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    inspected = api.inspect_library_backup(str(path))

    assert inspected["success"] is True
    assert SECTION_USER_STATE in cast(list[str], inspected["available_sections"])
    assert SECTION_LAUNCH_TARGETS in cast(list[str], inspected["available_sections"])

    result = api.import_library_backup(str(path))

    assert result["success"] is True
    game = get_all_games()[0]
    assert game["progress"] == "Kept progress"
    assert [target["label"] for target in list_game_launch_targets(game_id)] == [
        "Bonus"
    ]


def test_backup_with_utf8_bom_is_accepted(tmp_path):
    api = Api()
    add_game(
        "Bom",
        "/bom.exe",
        f95_url="https://f95zone.to/threads/bom.211/",
    )
    destination = tmp_path / "bom.json"
    exported = api.export_library_backup({}, str(destination))
    assert exported["success"] is True

    payload = destination.read_bytes()
    _ = destination.write_bytes(b"\xef\xbb\xbf" + payload)

    inspected = api.inspect_library_backup(str(destination))
    assert inspected["success"] is True
    assert inspected["counts"]["total_games"] == 1

    result = api.import_library_backup(str(destination))
    assert result["success"] is True
    assert result["updated"] == 1


def test_backup_with_invalid_utf8_bytes_is_reported_as_invalid_json(tmp_path):
    path = tmp_path / "bad-encoding.json"
    _ = path.write_bytes(b'{"format": "\xff\xfe"}')

    result = Api().inspect_library_backup(str(path))

    assert result["success"] is False
    assert result["error_code"] == "invalid_json"


def test_deeply_nested_backup_is_reported_as_invalid_json(tmp_path):
    path = tmp_path / "deep.json"
    _ = path.write_text("[" * 100_000 + "]" * 100_000, encoding="utf-8")

    result = Api().inspect_library_backup(str(path))

    assert result["success"] is False
    assert result["error_code"] == "invalid_json"


def test_inspect_validates_format_and_matches_games(tmp_path):
    api = Api()
    add_game(
        title="Thread Match",
        exe_path="/tmp/local-thread.sh",
        f95_url="https://f95zone.to/threads/old-slug.222/",
        developer="Dev T",
    )
    add_game(title="Fallback Match", exe_path="/tmp/fallback.sh", developer="Dev F")
    add_game(title="Ambiguous", exe_path="/tmp/a.sh", developer="Same Dev")
    add_game(title="Ambiguous", exe_path="/tmp/b.sh", developer="Same Dev")

    backup_path = write_backup(
        tmp_path / "backup.json",
        base_backup(
            [
                {
                    "metadata": {
                        "title": "Thread Match",
                        "developer": "Dev T",
                        "f95_url": "https://f95zone.to/threads/new-slug.222/page-2",
                    }
                },
                {
                    "metadata": {
                        "title": "Fallback Match",
                        "developer": "Dev F",
                        "f95_url": "",
                    }
                },
                {
                    "metadata": {
                        "title": "New Game",
                        "developer": "Dev N",
                        "f95_url": "",
                    }
                },
                {
                    "metadata": {
                        "title": "Ambiguous",
                        "developer": "Same Dev",
                        "f95_url": "",
                    }
                },
            ]
        ),
    )

    result = api.inspect_library_backup(str(backup_path))

    assert result["success"] is True
    counts = cast(dict[str, object], result["counts"])
    assert counts["total_games"] == 4
    assert counts["matched_games"] == 2
    assert counts["new_games"] == 1
    assert counts["ambiguous_games"] == 1
    assert SECTION_METADATA in cast(list[str], result["available_sections"])
    assert (
        cast(list[dict[str, object]], result["ambiguous_games"])[0]["title"]
        == "Ambiguous"
    )

    invalid_path = tmp_path / "invalid.json"
    invalid_path.write_text("not json", encoding="utf-8")
    invalid = api.inspect_library_backup(str(invalid_path))
    assert invalid["success"] is False
    assert invalid["error_code"] == "invalid_json"

    future = base_backup([])
    future["format_version"] = BACKUP_FORMAT_VERSION + 1
    future_path = write_backup(tmp_path / "future.json", future)
    future_result = api.inspect_library_backup(str(future_path))
    assert future_result["success"] is False
    assert future_result["error_code"] == "unsupported_format_version"


def test_import_merges_backup_values_and_preserves_unselected_fields(tmp_path):
    api = Api()
    local_id = add_game(
        title="Old Title",
        exe_path="/tmp/local/game.sh",
        f95_url="https://f95zone.to/threads/old.333/",
        developer="Old Dev",
        engine="Unity",
    )
    assert local_id is not None
    add_game_launch_target(local_id, "Old Target", "/tmp/local/old-target.sh")
    update_setting("enable_logging", "false")

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE games SET playtime_seconds = ?, progress = ?, play_status = ?, launch_mode = ? WHERE id = ?",
        (10, "Local progress", "Playing", "native", local_id),
    )
    conn.commit()
    conn.close()

    backup_path = write_backup(
        tmp_path / "import.json",
        {
            **base_backup(
                [
                    {
                        "metadata": {
                            "title": "New Title",
                            "developer": "New Dev",
                            "engine": "Ren'Py",
                            "tags": "tag-a, tag-b",
                            "f95_url": "https://f95zone.to/threads/new.333/",
                            "version": "2.0",
                            "latest_version": "2.1",
                            "cover_image_path": "https://img.example/new.jpg",
                        },
                        SECTION_USER_STATE: {
                            "play_status": "waiting_update",
                            "progress": "Imported progress",
                            "playtime_seconds": 99,
                            "is_favorite": True,
                        },
                        SECTION_LAUNCH_CONFIG: {
                            "launch_mode": "broken-mode",
                            "command_line_args": "--safe-mode",
                        },
                        SECTION_EXECUTABLE_PATHS: {"exe_path": "/tmp/backup/game.sh"},
                        SECTION_LAUNCH_TARGETS: [
                            {
                                "id": 999,
                                "game_id": 999,
                                "label": "Imported Target",
                                "exe_path": "/tmp/backup/target.sh",
                                "sort_order": 0,
                            }
                        ],
                    }
                ]
            ),
            "settings": {"general": {"enable_logging": "true"}},
        },
    )

    result = api.import_library_backup(
        str(backup_path),
        {
            "sections": [
                SECTION_USER_STATE,
                SECTION_LAUNCH_CONFIG,
                SECTION_LAUNCH_TARGETS,
                SECTION_SETTINGS_GENERAL,
            ]
        },
    )

    assert result["success"] is True
    assert result["created"] == 0
    assert result["updated"] == 1
    assert int(str(result["warnings"])) >= 1
    assert get_setting("enable_logging") == "true"

    game = get_all_games()[0]
    assert game["id"] == local_id
    assert game["title"] == "Old Title"
    assert game["developer"] == "Old Dev"
    assert game["engine"] == "Unity"
    assert game["f95_url"] == "https://f95zone.to/threads/old.333/"
    assert game["play_status"] == "Waiting For Update"
    assert game["progress"] == "Imported progress"
    assert game["playtime_seconds"] == 99
    assert game["launch_mode"] == "auto"
    assert game["command_line_args"] == "--safe-mode"
    assert game["exe_path"] == "/tmp/local/game.sh"

    targets = list_game_launch_targets(local_id)
    assert len(targets) == 1
    assert targets[0]["label"] == "Imported Target"
    assert targets[0]["game_id"] == local_id
    assert targets[0]["id"] != 999


def test_finished_version_exports_with_user_state(tmp_path):
    api = Api()
    game_id = add_game(
        title="Finished Game",
        exe_path="/tmp/finished/game.sh",
        f95_url="https://f95zone.to/threads/finished.777/",
        version="0.5",
    )
    assert game_id is not None
    update_game(game_id, {"play_status": "Completed"})

    result = api.export_library_backup(
        {"sections": [SECTION_USER_STATE]}, str(tmp_path / "export")
    )

    assert result["success"] is True
    backup = json.loads(Path(str(result["path"])).read_text(encoding="utf-8"))
    exported_game = backup["games"][0]
    assert exported_game[SECTION_USER_STATE]["finished_version"] == "0.5"


def test_import_finished_version_semantics(tmp_path):
    api = Api()
    local_id = add_game(
        title="Local Game",
        exe_path="/tmp/local/game.sh",
        f95_url="https://f95zone.to/threads/local.888/",
        version="0.7",
    )
    assert local_id is not None
    update_game(local_id, {"play_status": "Playing", "finished_version": "0.6"})

    def imported_finished_version(name: str, user_state: dict[str, object]) -> object:
        backup_path = write_backup(
            tmp_path / name,
            base_backup(
                [
                    {
                        "metadata": {
                            "title": "Local Game",
                            "f95_url": "https://f95zone.to/threads/local.888/",
                        },
                        SECTION_USER_STATE: user_state,
                    }
                ]
            ),
        )
        result = api.import_library_backup(
            str(backup_path), {"sections": [SECTION_USER_STATE]}
        )
        assert result["success"] is True
        game = next(g for g in get_all_games() if g["id"] == local_id)
        return game["finished_version"]

    # A backup finished_version is applied to the matched game.
    assert imported_finished_version("with.json", {"finished_version": "0.5"}) == "0.5"
    # A backup without the key keeps the local value...
    assert imported_finished_version("without.json", {"rating": "9"}) == "0.5"
    # ...even when the backup status is Completed.
    assert (
        imported_finished_version("completed.json", {"play_status": "Completed"})
        == "0.5"
    )


@pytest.mark.parametrize(
    ("host_is_windows", "foreign_path", "native_path"),
    [
        (False, r"C:\Users\me\Games\prefix", "/opt/proton"),
        (True, "/home/me/.local/share/wLib/prefix", r"D:\Games\Proton\proton"),
    ],
)
def test_import_skips_path_settings_from_other_os(
    tmp_path, monkeypatch, host_is_windows, foreign_path, native_path
):
    monkeypatch.setattr("core.library_backup.is_windows", lambda: host_is_windows)
    api = Api()
    update_setting("wine_prefix_path", "local-prefix")
    backup_path = write_backup(
        tmp_path / "import.json",
        {
            **base_backup([]),
            "settings": {
                "paths": {
                    "wine_prefix_path": foreign_path,
                    "proton_path": native_path,
                }
            },
        },
    )

    inspect = api.inspect_library_backup(str(backup_path))
    result = api.import_library_backup(
        str(backup_path), {"sections": [SECTION_SETTINGS_PATHS]}
    )

    assert result["success"] is True
    assert get_setting("wine_prefix_path") == "local-prefix"
    assert get_setting("proton_path") == native_path
    assert result["settings_updated"] == 1
    warnings = cast(list[dict[str, object]], inspect["warnings"])
    assert any(
        w["type"] == "foreign_path" and w["field"] == "wine_prefix_path"
        for w in warnings
    )


def test_legacy_browser_path_is_skipped_in_backups(tmp_path):
    api = Api()
    # Host-native path: the importer skips paths written for the other OS.
    proton_path = str(tmp_path / "proton")
    path = write_backup(
        tmp_path / "legacy.json",
        {
            **base_backup([]),
            "settings": {
                "paths": {
                    "playwright_browsers_path": "/legacy/cache",
                    "proton_path": proton_path,
                }
            },
        },
    )
    inspected = api.inspect_library_backup(str(path))
    assert inspected["success"] is True
    assert not any(
        w.get("field") == "playwright_browsers_path" for w in inspected["warnings"]
    )
    imported = api.import_library_backup(
        str(path), {"sections": [SECTION_SETTINGS_PATHS]}
    )
    assert imported["success"] is True
    assert get_setting("playwright_browsers_path") is None
    assert get_setting("proton_path") == proton_path
    update_setting("playwright_browsers_path", "/stale")
    exported_path = tmp_path / "export.json"
    assert (
        api.export_library_backup(
            {"sections": [SECTION_SETTINGS_PATHS]}, str(exported_path)
        )["success"]
        is True
    )
    assert "playwright_browsers_path" not in exported_path.read_text()


def test_import_rejects_empty_section_list_without_writes(tmp_path):
    api = Api()
    local_id = add_game(
        title="Keep Local",
        exe_path="/tmp/local/game.sh",
        f95_url="https://f95zone.to/threads/keep.444/",
        developer="Local Dev",
    )
    assert local_id is not None
    update_setting("enable_logging", "false")

    backup_path = write_backup(
        tmp_path / "empty-sections.json",
        {
            **base_backup(
                [
                    {
                        "metadata": {
                            "title": "Backup Title",
                            "developer": "Backup Dev",
                            "f95_url": "https://f95zone.to/threads/keep.444/",
                        },
                        SECTION_USER_STATE: {
                            "play_status": "completed",
                            "progress": "Imported progress",
                        },
                    }
                ]
            ),
            "settings": {"general": {"enable_logging": "true"}},
        },
    )

    result = api.import_library_backup(str(backup_path), {"sections": []})

    assert result["success"] is False
    assert result["error_code"] == "empty_selection"
    game = get_all_games()[0]
    assert game["title"] == "Keep Local"
    assert game["developer"] == "Local Dev"
    assert game["play_status"] == "Not Started"
    assert game["progress"] == ""
    assert get_setting("enable_logging") == "false"


def test_import_rejects_all_disabled_section_map_without_writes(tmp_path):
    api = Api()
    local_id = add_game(
        title="Map Local",
        exe_path="/tmp/local/map.sh",
        f95_url="https://f95zone.to/threads/map.445/",
    )
    assert local_id is not None

    backup_path = write_backup(
        tmp_path / "disabled-map.json",
        base_backup(
            [
                {
                    "metadata": {
                        "title": "Map Backup",
                        "f95_url": "https://f95zone.to/threads/map.445/",
                    },
                    SECTION_USER_STATE: {"progress": "Should not import"},
                }
            ]
        ),
    )

    result = api.import_library_backup(
        str(backup_path),
        {
            "sections": {
                SECTION_METADATA: False,
                SECTION_USER_STATE: False,
            }
        },
    )

    assert result["success"] is False
    assert result["error_code"] == "empty_selection"
    game = get_all_games()[0]
    assert game["title"] == "Map Local"
    assert game["progress"] == ""


def test_import_selected_metadata_updates_matched_game(tmp_path):
    api = Api()
    local_id = add_game(
        title="Old Metadata",
        exe_path="/tmp/local/metadata.sh",
        f95_url="https://f95zone.to/threads/meta.446/",
        developer="Old Dev",
        engine="Unity",
    )
    assert local_id is not None

    backup_path = write_backup(
        tmp_path / "metadata-import.json",
        base_backup(
            [
                {
                    "metadata": {
                        "title": "New Metadata",
                        "developer": "New Dev",
                        "engine": "Ren'Py",
                        "tags": "tag-a",
                        "f95_url": "https://f95zone.to/threads/meta.446/",
                        "version": "2.0",
                        "latest_version": "2.1",
                        "cover_image_path": "https://img.example/meta.jpg",
                    },
                    SECTION_USER_STATE: {
                        "progress": "Should stay local unless selected",
                    },
                }
            ]
        ),
    )

    result = api.import_library_backup(
        str(backup_path), {"sections": [SECTION_METADATA]}
    )

    assert result["success"] is True
    game = get_all_games()[0]
    assert game["title"] == "New Metadata"
    assert game["developer"] == "New Dev"
    assert game["engine"] == "Ren'Py"
    assert game["tags"] == "tag-a"
    assert game["version"] == "2.0"
    assert game["latest_version"] == "2.1"
    assert game["cover_image_path"] == "https://img.example/meta.jpg"
    assert game["progress"] == ""


def test_thread_completion_backup_round_trip_and_missing_field_preserves_local(
    tmp_path,
):
    game_id = add_game(
        "Finished thread", "", f95_url="https://f95zone.to/threads/finished.445/"
    )
    assert game_id is not None
    conn = get_connection()
    conn.execute("UPDATE games SET thread_completed = 1 WHERE id = ?", (game_id,))
    conn.commit()
    conn.close()

    api = Api()
    exported = api.export_library_backup(
        destination_path=str(tmp_path / "wishlist.json")
    )
    assert exported["success"] is True
    path = Path(str(exported["path"]))
    backup = json.loads(path.read_text(encoding="utf-8"))
    assert backup["games"][0]["metadata"]["thread_completed"] == 1

    conn = get_connection()
    conn.execute("UPDATE games SET thread_completed = 0 WHERE id = ?", (game_id,))
    conn.commit()
    conn.close()
    assert api.import_library_backup(str(path), {"sections": [SECTION_METADATA]})[
        "success"
    ]
    assert get_all_games()[0]["thread_completed"] == 1

    del backup["games"][0]["metadata"]["thread_completed"]
    path.write_text(json.dumps(backup), encoding="utf-8")
    assert api.import_library_backup(str(path), {"sections": [SECTION_METADATA]})[
        "success"
    ]
    assert get_all_games()[0]["thread_completed"] == 1


@pytest.mark.parametrize("sync", [False, True])
def test_imported_lc_thread_change_forgets_old_completion_read(sync):
    f95_url = "https://f95zone.to/threads/445/"
    old_lc_url = "https://lewdcorner.com/threads/1/"
    new_lc_url = "https://lewdcorner.com/threads/2/"
    game_id = add_game("Game", "", f95_url, lc_url=old_lc_url, lc_mode="on")
    assert game_id is not None
    assert store_thread_update(game_id, "lc", old_lc_url, None, lc_completed=False)
    backup = build_sync_backup("2026-11-20T00:00:00Z", "test-device")
    metadata = backup["games"][0]["metadata"]
    assert "lc_thread_completed" not in metadata
    metadata.update(lc_url=new_lc_url, thread_completed=1)

    assert (
        apply_library_backup(backup, {"sections": [SECTION_METADATA]}, sync=sync)[
            "updated"
        ]
        == 1
    )
    _ = Api()._update_thread_edit_metadata_for_url(f95_url, {"thread_completed": False})
    (game,) = get_all_games()
    assert game["lc_url"] == new_lc_url
    assert game["thread_completed"] == 1
    assert game["lc_thread_completed"] is None


def test_tags_user_edited_round_trip_and_missing_field_preserves_local(tmp_path):
    game_id = add_game("Tagged", "", f95_url="https://f95zone.to/threads/tagged.450/")
    assert game_id is not None
    conn = get_connection()
    conn.execute("UPDATE games SET tags_user_edited = 1 WHERE id = ?", (game_id,))
    conn.commit()
    conn.close()

    api = Api()
    exported = api.export_library_backup(destination_path=str(tmp_path / "t.json"))
    assert exported["success"] is True
    path = Path(str(exported["path"]))
    backup = json.loads(path.read_text(encoding="utf-8"))
    assert backup["games"][0]["metadata"]["tags_user_edited"] == 1

    conn = get_connection()
    conn.execute("UPDATE games SET tags_user_edited = 0 WHERE id = ?", (game_id,))
    conn.commit()
    conn.close()
    assert api.import_library_backup(str(path), {"sections": [SECTION_METADATA]})[
        "success"
    ]
    assert get_all_games()[0]["tags_user_edited"] == 1

    del backup["games"][0]["metadata"]["tags_user_edited"]
    path.write_text(json.dumps(backup), encoding="utf-8")
    assert api.import_library_backup(str(path), {"sections": [SECTION_METADATA]})[
        "success"
    ]
    assert get_all_games()[0]["tags_user_edited"] == 1


def test_f95_tags_and_rating_updated_at_round_trip(tmp_path):
    game_id = add_game("Rated", "", f95_url="https://f95zone.to/threads/rated.451/")
    assert game_id is not None
    conn = get_connection()
    conn.execute(
        "UPDATE games SET f95_tags = ?, rating = ?, rating_updated_at = ? WHERE id = ?",
        ("3dcg, rpg", "4.6/5 (120 reviews)", "2026-11-01T10:00:00+00:00", game_id),
    )
    conn.commit()
    conn.close()

    api = Api()
    exported = api.export_library_backup(destination_path=str(tmp_path / "r.json"))
    assert exported["success"] is True
    path = Path(str(exported["path"]))
    backup = json.loads(path.read_text(encoding="utf-8"))
    assert backup["games"][0]["metadata"]["f95_tags"] == "3dcg, rpg"
    assert (
        backup["games"][0]["user_state"]["rating_updated_at"]
        == "2026-11-01T10:00:00+00:00"
    )

    conn = get_connection()
    conn.execute(
        "UPDATE games SET f95_tags = NULL, rating = '', rating_updated_at = '' WHERE id = ?",
        (game_id,),
    )
    conn.commit()
    conn.close()
    assert api.import_library_backup(
        str(path), {"sections": [SECTION_METADATA, SECTION_USER_STATE]}
    )["success"]
    game = get_all_games()[0]
    assert game["f95_tags"] == "3dcg, rpg"
    assert game["rating"] == "4.6/5 (120 reviews)"
    assert game["rating_updated_at"] == "2026-11-01T10:00:00+00:00"


def test_rating_count_export_import_and_old_export_backfill(tmp_path):
    game_id = add_game("Counted", "", f95_url="https://f95zone.to/threads/counted.455/")
    assert game_id is not None
    _ = update_game(
        game_id,
        {
            "rating": "4.6/5 (120 reviews)",
            "rating_count": 120,
            "rating_updated_at": "2026-11-01T10:00:00+00:00",
        },
    )

    api = Api()
    exported = api.export_library_backup(destination_path=str(tmp_path / "rc.json"))
    assert exported["success"] is True
    path = Path(str(exported["path"]))
    backup = json.loads(path.read_text(encoding="utf-8"))
    assert backup["games"][0]["user_state"]["rating_count"] == 120

    # Clearing locally and re-importing restores the count.
    _ = update_game(
        game_id, {"rating": "", "rating_count": None, "rating_updated_at": ""}
    )
    assert api.import_library_backup(
        str(path), {"sections": [SECTION_METADATA, SECTION_USER_STATE]}
    )["success"]
    game = get_all_games()[0]
    assert game["rating"] == "4.6/5 (120 reviews)"
    assert game["rating_count"] == 120

    # Explicit null rating_count in a new export is kept as NULL (not parsed from text).
    null_path = write_backup(
        tmp_path / "explicit_null.json",
        base_backup(
            [
                {
                    "metadata": {
                        "title": "Explicit Null",
                        "f95_url": "https://f95zone.to/threads/explicit-null.456/",
                    },
                    "user_state": {
                        "rating": "4.2/5 (60 reviews)",
                        "rating_count": None,
                    },
                }
            ]
        ),
    )
    assert api.import_library_backup(
        str(null_path), {"sections": [SECTION_METADATA, SECTION_USER_STATE]}
    )["success"]
    by_title = {g["title"]: g for g in get_all_games()}
    assert by_title["Explicit Null"]["rating_count"] is None

    # Old export without rating_count key parses F95 rating text; LC-only stays NULL.
    old_path = write_backup(
        tmp_path / "old_rating.json",
        base_backup(
            [
                {
                    "metadata": {
                        "title": "Old F95",
                        "f95_url": "https://f95zone.to/threads/old-f95.457/",
                    },
                    "user_state": {"rating": "4.2/5 (60 reviews)"},
                },
                {
                    "metadata": {
                        "title": "Old F95 Plain",
                        "f95_url": "https://f95zone.to/threads/old-f95-plain.458/",
                    },
                    "user_state": {"rating": "4.3/5"},
                },
                {
                    "metadata": {
                        "title": "Old LC",
                        "lc_url": "https://lewdcorner.com/threads/old-lc.459/",
                    },
                    "user_state": {"rating": "4.8/5 (99 reviews)"},
                },
            ]
        ),
    )
    assert api.import_library_backup(
        str(old_path), {"sections": [SECTION_METADATA, SECTION_USER_STATE]}
    )["success"]
    by_title = {g["title"]: g for g in get_all_games()}
    assert by_title["Old F95"]["rating_count"] == 60
    assert by_title["Old F95 Plain"]["rating_count"] is None
    assert by_title["Old LC"]["rating_count"] is None


def test_old_export_without_f95_tags_imports_as_null(tmp_path):
    api = Api()
    path = write_backup(
        tmp_path / "old.json",
        base_backup(
            [
                {
                    "metadata": {
                        "title": "Old Export",
                        "f95_url": "https://f95zone.to/threads/old.452/",
                        "tags": "3dcg",
                    }
                }
            ]
        ),
    )
    assert api.import_library_backup(str(path), {"sections": [SECTION_METADATA]})[
        "success"
    ]
    game = get_all_games()[0]
    assert game["tags"] == "3dcg"
    assert game["f95_tags"] is None


def test_user_f95_tags_round_trip(tmp_path):
    game_id = add_game("Kept", "", f95_url="https://f95zone.to/threads/kept.453/")
    assert game_id is not None
    conn = get_connection()
    conn.execute(
        "UPDATE games SET tags = ?, f95_tags = ?, user_f95_tags = ? WHERE id = ?",
        ("rpg, sandbox", "rpg, sandbox", "sandbox", game_id),
    )
    conn.commit()
    conn.close()

    api = Api()
    exported = api.export_library_backup(destination_path=str(tmp_path / "k.json"))
    assert exported["success"] is True
    path = Path(str(exported["path"]))
    backup = json.loads(path.read_text(encoding="utf-8"))
    assert backup["games"][0]["metadata"]["user_f95_tags"] == "sandbox"

    conn = get_connection()
    conn.execute("UPDATE games SET user_f95_tags = '' WHERE id = ?", (game_id,))
    conn.commit()
    conn.close()
    assert api.import_library_backup(str(path), {"sections": [SECTION_METADATA]})[
        "success"
    ]
    assert get_all_games()[0]["user_f95_tags"] == "sandbox"


def test_old_export_without_user_f95_tags_keeps_local_value(tmp_path):
    url = "https://f95zone.to/threads/kept.454/"
    game_id = add_game("Kept", "", f95_url=url)
    assert game_id is not None
    conn = get_connection()
    conn.execute("UPDATE games SET user_f95_tags = 'sandbox' WHERE id = ?", (game_id,))
    conn.commit()
    conn.close()
    path = write_backup(
        tmp_path / "old.json",
        base_backup(
            [
                {
                    "metadata": {
                        "title": "Kept",
                        "f95_url": url,
                        "tags": "rpg, sandbox",
                    }
                },
                {
                    "metadata": {
                        "title": "New Game",
                        "f95_url": "https://f95zone.to/threads/new.455/",
                        "tags": "rpg",
                    }
                },
            ]
        ),
    )
    api = Api()
    assert api.import_library_backup(str(path), {"sections": [SECTION_METADATA]})[
        "success"
    ]
    assert api.source_resolver.wait_idle()
    games = {g["title"]: g for g in get_all_games()}
    assert games["Kept"]["user_f95_tags"] == "sandbox"
    assert games["New Game"]["user_f95_tags"] == ""

    # The first actual list still replaces the unedited legacy baseline.
    api._refresh_f95_info_for_url(url, {"tags": ["3dcg"]})
    games = {g["title"]: g for g in get_all_games()}
    assert games["Kept"]["tags"] == "3dcg"
    assert games["Kept"]["user_f95_tags"] == ""


def test_import_new_game_uses_metadata_without_metadata_section(tmp_path):
    api = Api()
    backup_path = write_backup(
        tmp_path / "new-game.json",
        base_backup(
            [
                {
                    "metadata": {
                        "title": "Created From Metadata",
                        "developer": "New Dev",
                        "engine": "Godot",
                        "f95_url": "https://f95zone.to/threads/new-game.447/",
                    },
                    SECTION_USER_STATE: {
                        "play_status": "playing",
                        "progress": "Chapter 2",
                    },
                }
            ]
        ),
    )

    result = api.import_library_backup(
        str(backup_path), {"sections": [SECTION_USER_STATE]}
    )

    assert result["success"] is True
    assert result["created"] == 1
    game = get_all_games()[0]
    assert game["title"] == "Created From Metadata"
    assert game["developer"] == "New Dev"
    assert game["engine"] == "Godot"
    assert game["play_status"] == "Playing"
    assert game["progress"] == "Chapter 2"


def test_import_invalid_file_does_not_partially_write(tmp_path):
    api = Api()
    local_id = add_game(title="Safe", exe_path="/tmp/safe.sh")
    assert local_id is not None
    invalid_path = tmp_path / "invalid.json"
    invalid_path.write_text("not json", encoding="utf-8")

    result = api.import_library_backup(
        str(invalid_path), {"sections": [SECTION_USER_STATE]}
    )

    assert result["success"] is False
    assert result["error_code"] == "invalid_json"
    games = get_all_games()
    assert len(games) == 1
    assert games[0]["title"] == "Safe"


def test_apply_merge_mode_overwrite_replaces_matched_values():
    url = "https://f95zone.to/threads/merge.999/"
    game_id = add_game("Local", "/local/game.sh", f95_url=url)
    assert game_id is not None
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE games SET rating_story = ?, play_status = ?, playtime_seconds = ? WHERE id = ?",
        (4.0, "Playing", 100, game_id),
    )
    conn.commit()
    conn.close()
    add_game_launch_target(game_id, "Existing", "/local/extra.sh")

    payload = base_backup(
        [
            {
                "metadata": {"title": "Local", "f95_url": url},
                SECTION_USER_STATE: {
                    "rating_story": 3.0,
                    "play_status": "Completed",
                    "playtime_seconds": 50,
                },
                SECTION_LAUNCH_TARGETS: [
                    {"label": "Imported", "exe_path": "/backup/extra.sh"}
                ],
            }
        ]
    )
    result = apply_library_backup(
        payload,
        {"sections": [SECTION_USER_STATE, SECTION_LAUNCH_TARGETS]},
        merge_mode="overwrite",
    )
    assert result["updated"] == 1
    game = get_all_games()[0]
    assert game["rating_story"] == 3.0
    assert game["play_status"] == "Completed"
    assert game["playtime_seconds"] == 50
    assert [target["label"] for target in list_game_launch_targets(game_id)] == [
        "Imported"
    ]


def test_apply_merge_mode_fill_missing_fills_blanks_and_keeps_values():
    url = "https://f95zone.to/threads/fill.998/"
    game_id = add_game("Local", "/local/game.sh", f95_url=url)
    assert game_id is not None
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE games SET rating_story = ?, play_status = ?, playtime_seconds = ? WHERE id = ?",
        (4.0, "Playing", 100, game_id),
    )
    conn.commit()
    conn.close()
    add_game_launch_target(game_id, "Existing", "/local/extra.sh")

    payload = base_backup(
        [
            {
                "metadata": {"title": "Local", "f95_url": url},
                SECTION_USER_STATE: {
                    "rating_story": 3.0,
                    "play_status": "Completed",
                    "playtime_seconds": 50,
                },
                SECTION_LAUNCH_TARGETS: [
                    {"label": "Imported", "exe_path": "/backup/extra.sh"}
                ],
            }
        ]
    )
    result = apply_library_backup(
        payload,
        {"sections": [SECTION_USER_STATE, SECTION_LAUNCH_TARGETS]},
        merge_mode="fill_missing",
    )
    assert result["updated"] == 1
    game = get_all_games()[0]
    assert game["rating_story"] == 4.0
    assert game["play_status"] == "Playing"
    assert game["playtime_seconds"] == 100
    assert [target["label"] for target in list_game_launch_targets(game_id)] == [
        "Existing"
    ]


def test_apply_merge_mode_fill_missing_keeps_review_count_with_its_rating():
    other_url = "https://f95zone.to/threads/other-rating.996/"
    same_url = "https://f95zone.to/threads/same-rating.997/"
    other_id = add_game("Other", "", f95_url=other_url)
    same_id = add_game("Same", "", f95_url=same_url)
    assert other_id is not None and same_id is not None
    _ = update_game(other_id, {"rating": "4.3/5"})
    _ = update_game(same_id, {"rating": "4.6/5 (120 reviews)"})

    payload = base_backup(
        [
            {
                "metadata": {"title": "Other", "f95_url": other_url},
                SECTION_USER_STATE: {
                    "rating": "4.6/5 (120 reviews)",
                    "rating_count": 120,
                },
            },
            {
                "metadata": {"title": "Same", "f95_url": same_url},
                SECTION_USER_STATE: {
                    "rating": "4.6/5 (120 reviews)",
                    "rating_count": 120,
                },
            },
        ]
    )
    _ = apply_library_backup(
        payload, {"sections": [SECTION_USER_STATE]}, merge_mode="fill_missing"
    )
    by_title = {game["title"]: game for game in get_all_games()}
    assert by_title["Other"]["rating"] == "4.3/5"
    assert by_title["Other"]["rating_count"] is None
    assert by_title["Same"]["rating_count"] == 120


def test_apply_merge_mode_fill_missing_keeps_local_play_sessions():
    from core import database

    url = "https://f95zone.to/threads/journal-fill.997/"
    kept_id = add_game("Played", "/local/played.sh", f95_url=url)
    empty_url = "https://f95zone.to/threads/journal-empty.996/"
    empty_id = add_game("Unplayed", "/local/unplayed.sh", f95_url=empty_url)
    assert kept_id is not None and empty_id is not None
    database.record_play_tick(
        kept_id, database.start_play_session(kept_id, "0.7"), 120, True
    )
    session = {
        "version": "0.6",
        "started_at": "2026-01-01T00:00:00",
        "ended_at": "2026-01-01T01:00:00",
        "duration_seconds": 3600,
    }
    payload = base_backup(
        [
            {
                "metadata": {"title": "Played", "f95_url": url},
                SECTION_USER_STATE: {"play_sessions": [session]},
            },
            {
                "metadata": {"title": "Unplayed", "f95_url": empty_url},
                SECTION_USER_STATE: {"play_sessions": [session]},
            },
        ]
    )
    _ = apply_library_backup(
        payload, {"sections": [SECTION_USER_STATE]}, merge_mode="fill_missing"
    )
    assert [s["version"] for s in database.get_play_sessions(kept_id)] == ["0.7"]
    assert [s["version"] for s in database.get_play_sessions(empty_id)] == ["0.6"]


def test_apply_merge_mode_fill_missing_fills_empty_collection_membership():
    url = "https://f95zone.to/threads/fill-collections.996/"
    game_id = add_game("Local", "", f95_url=url)
    assert game_id is not None
    update_setting("collections", '["Backlog"]')

    payload = base_backup(
        [
            {
                "metadata": {"title": "Local", "f95_url": url},
                SECTION_USER_STATE: {"collections": ["Backlog"]},
            }
        ]
    )
    result = apply_library_backup(
        payload,
        {"sections": [SECTION_USER_STATE]},
        merge_mode="fill_missing",
    )
    assert result["updated"] == 1
    game = get_all_games()[0]
    assert game["collections"] == ["Backlog"]


def test_apply_merge_mode_fill_missing_fills_default_status_and_zero_playtime():
    url = "https://f95zone.to/threads/fill-blank.997/"
    game_id = add_game("Blank", "", f95_url=url)
    assert game_id is not None
    assert get_all_games()[0]["play_status"] == "Not Started"
    assert get_all_games()[0]["playtime_seconds"] == 0

    payload = base_backup(
        [
            {
                "metadata": {"title": "Blank", "f95_url": url},
                SECTION_USER_STATE: {
                    "play_status": "Playing",
                    "playtime_seconds": 3600,
                },
                SECTION_EXECUTABLE_PATHS: {"exe_path": "/backup/game.sh"},
            }
        ]
    )
    result = apply_library_backup(
        payload,
        {"sections": [SECTION_USER_STATE, SECTION_EXECUTABLE_PATHS]},
        merge_mode="fill_missing",
    )
    assert result["updated"] == 1
    game = get_all_games()[0]
    assert game["play_status"] == "Playing"
    assert game["playtime_seconds"] == 3600
    assert game["exe_path"] == "/backup/game.sh"


def test_apply_returns_created_and_updated_ids():
    first_id = add_game(
        "First", "/first.sh", f95_url="https://f95zone.to/threads/first.111/"
    )
    assert first_id is not None
    payload = base_backup(
        [
            {
                "metadata": {
                    "title": "First",
                    "f95_url": "https://f95zone.to/threads/first.111/",
                },
                SECTION_USER_STATE: {"progress": "Chapter 2"},
            },
            {
                "metadata": {
                    "title": "Second",
                    "f95_url": "https://f95zone.to/threads/second.222/",
                },
            },
        ]
    )
    result = apply_library_backup(payload, {"sections": [SECTION_USER_STATE]})
    assert result["created"] == 1
    assert result["updated"] == 1
    games = {game["title"]: game for game in get_all_games()}
    assert result["created_ids"] == [games["Second"]["id"]]
    assert result["updated_ids"] == [first_id]
    assert games["First"]["progress"] == "Chapter 2"


def test_paths_export_includes_library_settings_excludes_dismissals(tmp_path):
    from core.library_backup import PATH_SETTINGS_KEYS, build_library_backup

    assert "library_folder" in PATH_SETTINGS_KEYS
    assert "library_folder_pattern" in PATH_SETTINGS_KEYS
    assert "downloads_folder" in PATH_SETTINGS_KEYS
    assert "download_detection_enabled" in PATH_SETTINGS_KEYS
    assert "dismissed_download_archives" not in PATH_SETTINGS_KEYS

    update_setting("library_folder", "/games")
    update_setting("downloads_folder", "/downloads")
    update_setting("dismissed_download_archives", '["old"]')
    backup = build_library_backup({"sections": [SECTION_SETTINGS_PATHS]})
    paths = backup["settings"]["paths"]
    assert paths["library_folder"] == "/games"
    assert "library_folder_pattern" in paths
    assert paths["downloads_folder"] == "/downloads"
    assert "dismissed_download_archives" not in paths


def test_non_path_settings_import_without_path_warnings(tmp_path):
    payload = base_backup([])
    payload["settings"] = {
        "paths": {
            "library_folder_pattern": "{title}/{version}",
            "download_detection_enabled": "false",
        }
    }
    backup_path = write_backup(tmp_path / "pattern.json", payload)
    api = Api()

    inspected = api.inspect_library_backup(str(backup_path))
    assert inspected["success"] is True
    assert not [
        w
        for w in inspected["warnings"]
        if w.get("field") in ("library_folder_pattern", "download_detection_enabled")
    ]

    result = api.import_library_backup(
        str(backup_path), options={"sections": [SECTION_SETTINGS_PATHS]}
    )
    assert result["success"] is True
    assert get_setting("library_folder_pattern") == "{title}/{version}"
    assert get_setting("download_detection_enabled") == "false"


def test_fill_missing_settings_keeps_local_values_and_fills_empty(tmp_path):
    update_setting("enable_logging", "true")
    update_setting("collections", "[]")

    payload = base_backup([])
    payload["settings"] = {
        "general": {"enable_logging": "false", "collections": '["Backup"]'}
    }
    backup_path = write_backup(tmp_path / "settings_fill.json", payload)

    result = Api().import_library_backup(
        str(backup_path),
        options={"sections": [SECTION_SETTINGS_GENERAL], "merge_mode": "fill_missing"},
    )

    assert result["success"] is True
    assert get_setting("enable_logging") == "true"
    assert get_setting("collections") == '["Backup"]'


def test_import_merges_backup_games_sharing_a_thread_url(tmp_path):
    """Backup rows repeating a thread URL must merge instead of aborting.

    Regression: games.f95_url carries a unique index, so a second INSERT of the
    same thread raised IntegrityError, rolled the whole transaction back and
    left the library untouched. Copies written under different F95 URL slugs
    (added after a thread rename) normalize to the same thread, so the local
    row and the multiplied backup rows all collapse onto one game.
    """
    api = Api()
    url = "https://f95zone.to/threads/duplicate.555/"
    local_id = add_game("Local Copy", "/local/game.sh", f95_url=url, version="1.0")
    assert local_id is not None
    add_game_launch_target(local_id, "Existing", "/local/existing.sh")

    backup_path = write_backup(
        tmp_path / "duplicate-url.json",
        base_backup(
            [
                {
                    "metadata": {
                        "title": "Backup Copy A",
                        "f95_url": "https://f95zone.to/threads/old-slug.555/",
                        "version": "2.0",
                    },
                    "user_state": {"progress": "From copy A"},
                    "launch_targets": [
                        {"label": "Target A", "exe_path": "/backup/a.sh"}
                    ],
                },
                {
                    "metadata": {
                        "title": "Backup Copy B",
                        "f95_url": url,
                        "version": "3.0",
                    },
                    "user_state": {"progress": "From copy B"},
                    "launch_targets": [
                        {"label": "Target B", "exe_path": "/backup/b.sh"}
                    ],
                },
                {
                    "metadata": {
                        "title": "Backup Copy C",
                        "f95_url": "https://f95zone.to/threads/duplicate.555/page-3/",
                    },
                    "user_state": {"progress": "From copy C"},
                },
            ]
        ),
    )

    result = api.import_library_backup(str(backup_path))

    assert result["success"] is True
    games = get_all_games()
    # The duplicated rows merge onto the one game that owns the thread.
    assert [game["id"] for game in games] == [local_id]
    assert games[0]["version"] == "3.0"
    assert games[0]["progress"] == "From copy C"
    targets = list_game_launch_targets(local_id)
    assert [target["game_id"] for target in targets] == [local_id]
    assert [target["label"] for target in targets] == ["Target B"]


def test_import_merges_duplicate_new_rows_added_within_one_backup(tmp_path):
    """A backup that repeats a URL that is not local must import one row."""
    api = Api()
    url = "https://f95zone.to/threads/repeated.556/"
    backup_path = write_backup(
        tmp_path / "repeated-new.json",
        base_backup(
            [
                {
                    "metadata": {"title": "First", "f95_url": url},
                    "user_state": {"progress": "First"},
                },
                {
                    "metadata": {"title": "Second", "f95_url": url},
                    "user_state": {"progress": "Second"},
                },
            ]
        ),
    )

    result = api.import_library_backup(str(backup_path))

    assert result["success"] is True
    assert result["created"] == 1
    games = get_all_games()
    assert len(games) == 1
    assert games[0]["progress"] == "Second"
    assert list_game_launch_targets(games[0]["id"]) == []


def test_import_duplicate_url_fill_missing_keeps_local_values(tmp_path):
    """fill-missing must still see local values for a duplicate-URL row."""
    api = Api()
    url = "https://f95zone.to/threads/fill-dup.557/"
    game_id = add_game("Local", "/local.exe", f95_url=url)
    assert game_id is not None
    conn = get_connection()
    conn.execute(
        "UPDATE games SET playtime_seconds = ?, progress = ? WHERE id = ?",
        (100, "Local progress", game_id),
    )
    conn.commit()
    conn.close()

    backup_path = write_backup(
        tmp_path / "fill-dup.json",
        base_backup(
            [
                {
                    "metadata": {"title": "Backup", "f95_url": url},
                    "user_state": {
                        "progress": "Backup progress",
                        "playtime_seconds": 5,
                    },
                }
            ]
        ),
    )

    result = api.import_library_backup(str(backup_path), {"merge_mode": "fill_missing"})

    assert result["success"] is True
    game = get_all_games()[0]
    assert game["id"] == game_id
    assert game["progress"] == "Local progress"
    assert game["playtime_seconds"] == 100


def test_import_oversized_playtime_value_is_clamped(tmp_path):
    """A huge numeric string must be clamped, not raise OverflowError."""
    api = Api()
    url = "https://f95zone.to/threads/huge.558/"
    backup_path = write_backup(
        tmp_path / "huge.json",
        base_backup(
            [
                {
                    "metadata": {"title": "Huge", "f95_url": url},
                    "user_state": {"playtime_seconds": "9" * 5000},
                }
            ]
        ),
    )

    result = api.import_library_backup(
        str(backup_path), {"sections": [SECTION_USER_STATE]}
    )

    assert result["success"] is True
    game = get_all_games()[0]
    assert game["playtime_seconds"] == 0


def test_validate_accepts_integer_valued_format_versions():
    from core.library_backup import validate_library_backup

    assert (
        validate_library_backup(
            {"format": BACKUP_FORMAT, "format_version": 1.0, "games": []}
        )["format_version"]
        == 1.0
    )
    assert (
        validate_library_backup(
            {"format": BACKUP_FORMAT, "format_version": "1.0", "games": []}
        )["format_version"]
        == "1.0"
    )
    with pytest.raises(BackupValidationError):
        validate_library_backup(
            {"format": BACKUP_FORMAT, "format_version": 1.5, "games": []}
        )
    with pytest.raises(BackupValidationError):
        validate_library_backup(
            {"format": BACKUP_FORMAT, "format_version": True, "games": []}
        )


def test_import_settings_preserves_json_types(tmp_path):
    """Native JSON settings must be stored JSON-encoded, not Python-repr."""
    api = Api()
    update_setting("collections", "[]")
    update_setting("custom_play_statuses", "[]")
    update_setting("library_filter_presets", "[]")

    backup_path = write_backup(
        tmp_path / "typed-settings.json",
        {
            **base_backup([]),
            "settings": {
                "general": {
                    "collections": ["Backlog", "Best of"],
                    "custom_play_statuses": ["Backlog"],
                    "library_filter_presets": [
                        {
                            "name": "Ren'Py now",
                            "filterCollection": "Favorites",
                            "filterStatuses": ["Playing"],
                            "filterInstallState": "installed",
                            "filterEngines": ["Ren'Py"],
                            "filterTags": ["dating-sim"],
                            "sortBy": "rating",
                            "sortDir": "desc",
                        }
                    ],
                    "enable_logging": True,
                    "auto_update_check": "hourly",
                }
            },
        },
    )

    result = api.import_library_backup(
        str(backup_path), {"sections": [SECTION_SETTINGS_GENERAL]}
    )

    assert result["success"] is True
    assert get_collections() == ["Backlog", "Best of"]
    settings = api.get_settings()
    assert settings["custom_play_statuses"] == ["Backlog"]
    assert settings["library_filter_presets"] == [
        {
            "name": "Ren'Py now",
            "filterCollection": "Favorites",
            "filterStatuses": ["Playing"],
            "filterOwnership": "",
            "filterInstallState": "installed",
            "filterMinRating": "",
            "filterThreadStates": [],
            "filterSourceIssues": [],
            "filterSources": [],
            "filterEngines": ["Ren'Py"],
            "filterTags": ["dating-sim"],
            "filterExcludedSources": [],
            "filterExcludedEngines": [],
            "filterExcludedTags": [],
            "filterSeries": [],
            "filterExcludedSeries": [],
            "filterTagMatch": "all",
            "filterSourceMatch": "any",
            "orGroups": [],
            "sortBy": "rating",
            "sortDir": "desc",
        }
    ]
    assert settings["enable_logging"] is True
    assert get_setting("auto_update_check") == "hourly"


@pytest.mark.parametrize(
    ("local", "general", "mode", "expected"),
    [
        # A file of an older wLib has only the old key.
        ("daily", {"auto_update_check": "weekly"}, "overwrite", "daily"),
        ("daily", {"auto_update_check": "off"}, "overwrite", "off"),
        ("off", {"auto_update_check": "monthly"}, "overwrite", "monthly"),
        # Never chosen there: the export writes a blank value.
        (
            "start",
            {"auto_update_check_frequency": "", "auto_update_check": "weekly"},
            "overwrite",
            "start",
        ),
        (
            "off",
            {"auto_update_check_frequency": "daily", "auto_update_check": "weekly"},
            "overwrite",
            "daily",
        ),
        (
            "",
            {"auto_update_check_frequency": "daily", "auto_update_check": "weekly"},
            "fill_missing",
            "weekly",
        ),
        (
            "off",
            {"auto_update_check_frequency": "daily", "auto_update_check": "weekly"},
            "fill_missing",
            "off",
        ),
        (
            "weekly",
            {"auto_update_check_frequency": "catalog", "auto_update_check": "off"},
            "overwrite",
            "catalog",
        ),
        # An older wLib exported Off, or turned the checks on.
        ("catalog", {"auto_update_check": "off"}, "overwrite", "catalog"),
        ("catalog", {"auto_update_check": "weekly"}, "overwrite", "weekly"),
    ],
)
def test_check_frequency_from_a_file(tmp_path, local, general, mode, expected):
    api = Api()
    if local:
        assert api.set_auto_check_setting(local)["success"] is True
    path = write_backup(
        tmp_path / "frequency.json",
        {**base_backup([]), "settings": {"general": general}},
    )
    result = api.import_library_backup(
        str(path), {"sections": [SECTION_SETTINGS_GENERAL], "merge_mode": mode}
    )
    assert result["success"] is True
    assert api.get_auto_check_setting()["frequency"] == expected


def test_import_settings_normalizes_boolean_strings(tmp_path):
    """Mixed-case booleans must be stored as the lowercase "true"/"false"."""
    api = Api()
    backup_path = write_backup(
        tmp_path / "bool-settings.json",
        {
            **base_backup([]),
            "settings": {
                "general": {"enable_logging": "TRUE"},
                "paths": {"download_detection_enabled": "False"},
            },
        },
    )

    result = api.import_library_backup(
        str(backup_path),
        {"sections": [SECTION_SETTINGS_GENERAL, SECTION_SETTINGS_PATHS]},
    )

    assert result["success"] is True
    assert api.get_settings()["enable_logging"] is True
    assert api.get_settings()["download_detection_enabled"] is False


def test_import_settings_reads_native_booleans(tmp_path):
    """Native JSON booleans and 0/1 values must keep their meaning."""
    api = Api()
    backup_path = write_backup(
        tmp_path / "native-bools.json",
        {
            **base_backup([]),
            "settings": {
                "general": {
                    "enable_logging": 1,
                    "sandbox_new_games": 1,
                    "update_notifications": False,
                },
                "paths": {"download_detection_enabled": 1},
            },
        },
    )

    result = api.import_library_backup(
        str(backup_path),
        {"sections": [SECTION_SETTINGS_GENERAL, SECTION_SETTINGS_PATHS]},
    )

    assert result["success"] is True
    settings = api.get_settings()
    assert settings["enable_logging"] is True
    assert settings["download_detection_enabled"] is True
    assert settings["sandbox_new_games"] is True
    assert settings["update_notifications"] is False


def test_import_settings_keeps_local_download_detection_for_blank(tmp_path):
    """A blank or null detection toggle was never set there: keep this one."""
    api = Api()
    for value in (None, ""):
        api.save_settings({"download_detection_enabled": False})
        backup_path = write_backup(
            tmp_path / "blank-detection.json",
            {
                **base_backup([]),
                "settings": {"paths": {"download_detection_enabled": value}},
            },
        )

        result = api.import_library_backup(
            str(backup_path), {"sections": [SECTION_SETTINGS_PATHS]}
        )

        assert result["success"] is True
        assert api.get_settings()["download_detection_enabled"] is False


def test_import_merges_new_rows_for_one_thread_under_different_slugs(tmp_path):
    """Copies of one non-local thread under old and new slugs import once."""
    api = Api()
    backup_path = write_backup(
        tmp_path / "renamed-thread.json",
        base_backup(
            [
                {
                    "metadata": {
                        "title": "Old Name",
                        "f95_url": "https://f95zone.to/threads/old-slug.557/",
                    },
                },
                {
                    "metadata": {
                        "title": "New Name",
                        "f95_url": "https://f95zone.to/threads/new-slug.557/",
                    },
                },
            ]
        ),
    )

    result = api.import_library_backup(str(backup_path))

    assert result["success"] is True
    assert result["created"] == 1
    games = get_all_games()
    assert len(games) == 1
    assert games[0]["title"] == "New Name"


def test_import_duplicate_url_fill_missing_keeps_targets_from_same_import(tmp_path):
    """fill-missing must see launch targets written earlier in the import."""
    api = Api()
    url = "https://f95zone.to/threads/targets.558/"
    local_id = add_game("Local", "/local/game.sh", f95_url=url)
    assert local_id is not None
    backup = base_backup(
        [
            {
                "metadata": {"title": "First", "f95_url": url},
                "launch_targets": [{"label": "First", "exe_path": "/b/first.sh"}],
            },
            {
                "metadata": {"title": "Second", "f95_url": url},
                "launch_targets": [{"label": "Second", "exe_path": "/b/second.sh"}],
            },
        ]
    )
    backup_path = write_backup(tmp_path / "targets.json", backup)

    result = api.import_library_backup(str(backup_path), {"merge_mode": "fill_missing"})

    assert result["success"] is True
    targets = list_game_launch_targets(local_id)
    assert [target["label"] for target in targets] == ["First"]


def test_import_out_of_range_playtime_is_clamped(tmp_path):
    """A finite value beyond SQLite's INTEGER range must not abort the import."""
    api = Api()
    url = "https://f95zone.to/threads/huge.559/"
    backup_path = write_backup(
        tmp_path / "huge.json",
        base_backup(
            [
                {
                    "metadata": {"title": "Huge", "f95_url": url},
                    "user_state": {"playtime_seconds": 10**30},
                }
            ]
        ),
    )

    result = api.import_library_backup(
        str(backup_path), {"sections": [SECTION_USER_STATE]}
    )

    assert result["success"] is True
    game = get_all_games()[0]
    assert game["playtime_seconds"] == 0


def test_screenshots_export_and_import_round_trip(tmp_path):
    import json as json_module

    from core.database import get_connection as _get_connection

    api = Api()
    url = "https://f95zone.to/threads/shots-backup.300/"
    game_id = add_game("Shots Backup", "/tmp/shots.exe", f95_url=url)
    assert game_id is not None
    conn = _get_connection()
    conn.execute(
        "UPDATE games SET screenshots = ? WHERE id = ?",
        (
            json_module.dumps(
                ["https://example.com/a.png", "https://example.com/b.png"]
            ),
            game_id,
        ),
    )
    conn.commit()
    conn.close()

    destination = tmp_path / "shots.json"
    exported = api.export_library_backup({}, str(destination))
    assert exported["success"] is True
    backup = json_module.loads(destination.read_text(encoding="utf-8"))
    assert backup["games"][0]["metadata"]["screenshots"] == [
        "https://example.com/a.png",
        "https://example.com/b.png",
    ]

    conn = _get_connection()
    conn.execute("UPDATE games SET screenshots = '[]' WHERE id = ?", (game_id,))
    conn.commit()
    conn.close()
    result = api.import_library_backup(str(destination))
    assert result["success"] is True
    assert get_all_games()[0]["screenshots"] == [
        "https://example.com/a.png",
        "https://example.com/b.png",
    ]


def test_screenshots_fill_missing_and_missing_field(tmp_path):
    import json as json_module

    api = Api()
    empty_url = "https://f95zone.to/threads/empty.301/"
    full_url = "https://f95zone.to/threads/full.302/"
    empty_id = add_game("Empty", "/tmp/empty.exe", f95_url=empty_url)
    full_id = add_game("Full", "/tmp/full.exe", f95_url=full_url)
    assert empty_id is not None and full_id is not None
    conn = get_connection()
    conn.execute(
        "UPDATE games SET screenshots = ? WHERE id = ?",
        (json_module.dumps(["https://example.com/kept.png"]), full_id),
    )
    conn.commit()
    conn.close()

    payload = base_backup(
        [
            {
                "metadata": {
                    "title": "Empty",
                    "f95_url": empty_url,
                    "screenshots": ["https://example.com/filled.png"],
                }
            },
            {
                "metadata": {
                    "title": "Full",
                    "f95_url": full_url,
                    "screenshots": ["https://example.com/new.png"],
                }
            },
        ]
    )
    path = write_backup(tmp_path / "fill.json", payload)
    result = api.import_library_backup(str(path), {"merge_mode": "fill_missing"})
    assert result["success"] is True
    games = {game["title"]: game for game in get_all_games()}
    assert games["Empty"]["screenshots"] == ["https://example.com/filled.png"]
    assert games["Full"]["screenshots"] == ["https://example.com/kept.png"]

    older = base_backup([{"metadata": {"title": "Full", "f95_url": full_url}}])
    older_path = write_backup(tmp_path / "older.json", older)
    result = api.import_library_backup(str(older_path))
    assert result["success"] is True
    assert get_all_games()[1]["screenshots"] == ["https://example.com/kept.png"]


def test_screenshots_malformed_values_dropped(tmp_path):
    from core.library_backup import _screenshots_json_text

    assert (
        _screenshots_json_text('["https://example.com/a.png", 7, "", "ftp://x/y"]')
        == '["https://example.com/a.png"]'
    )
    assert _screenshots_json_text("not json") == "[]"
    many = [f"https://example.com/{i}.png" for i in range(25)]
    assert len(json.loads(_screenshots_json_text(many))) == 20

    api = Api()
    url = "https://f95zone.to/threads/malformed.303/"
    game_id = add_game("Malformed", "/tmp/mal.exe", f95_url=url)
    assert game_id is not None
    payload = base_backup(
        [
            {
                "metadata": {
                    "title": "Malformed",
                    "f95_url": url,
                    "screenshots": ["not a url", 7, "https://example.com/ok.png"],
                }
            }
        ]
    )
    path = write_backup(tmp_path / "mal.json", payload)
    assert api.import_library_backup(str(path))["success"] is True
    assert get_all_games()[0]["screenshots"] == ["https://example.com/ok.png"]


def test_mirror_apply_prunes_deleted_game_attachments(tmp_path, monkeypatch):
    from core import database
    from core.game_attachments import add_attachment, attachments_dir, list_attachments

    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    monkeypatch.setenv("WLIB_DATA_DIR", str(data_dir))
    monkeypatch.setattr(database, "DATA_DIR", str(data_dir))

    keep_url = "https://f95zone.to/threads/keep.500/"
    gone_url = "https://f95zone.to/threads/gone.501/"
    keep_id = add_game("Keep", "/keep.exe", f95_url=keep_url)
    gone_id = add_game("Gone", "/gone.exe", f95_url=gone_url)
    assert keep_id is not None and gone_id is not None

    keep_source = tmp_path / "keep-guide.pdf"
    keep_source.write_bytes(b"%PDF-1.4 keep")
    gone_source = tmp_path / "gone-guide.pdf"
    gone_source.write_bytes(b"%PDF-1.4 gone")
    assert add_attachment(keep_id, str(keep_source))["name"] == "keep-guide.pdf"
    assert add_attachment(gone_id, str(gone_source))["name"] == "gone-guide.pdf"

    payload = base_backup([{"metadata": {"title": "Keep", "f95_url": keep_url}}])
    result = apply_library_backup(
        payload, {"sections": SYNC_SECTIONS}, mirror=True, sync=True
    )

    assert result["deleted"] == 1
    import os

    assert not os.path.exists(attachments_dir(gone_id))
    assert [item["name"] for item in list_attachments(keep_id)] == ["keep-guide.pdf"]


def test_export_carries_notes_but_not_attachments(tmp_path, monkeypatch):
    from core import database
    from core.game_attachments import add_attachment

    data_dir = tmp_path / "data"
    data_dir.mkdir(exist_ok=True)
    monkeypatch.setenv("WLIB_DATA_DIR", str(data_dir))
    monkeypatch.setattr(database, "DATA_DIR", str(data_dir))

    api = Api()
    game_id = add_game("Noted", "/noted.exe")
    assert game_id is not None
    update_game(game_id, {"progress": "# My notes\nSome **markdown**"})
    source = tmp_path / "walkthrough.pdf"
    source.write_bytes(b"%PDF-1.4 walkthrough contents")
    assert add_attachment(game_id, str(source))["name"] == "walkthrough.pdf"

    destination = tmp_path / "export.json"
    result = api.export_library_backup({}, str(destination))
    assert result["success"] is True
    exported_text = destination.read_text(encoding="utf-8")
    exported = json.loads(exported_text)
    assert (
        exported["games"][0]["user_state"]["progress"]
        == "# My notes\nSome **markdown**"
    )
    assert "walkthrough.pdf" not in exported_text
    assert "walkthrough contents" not in exported_text
    assert "%PDF" not in exported_text


def test_last_installed_at_export_requires_user_state():
    game_id = add_game("Installed game", "")
    installed_at = "2026-11-29T16:30:00+03:00"
    update_game(game_id, {"last_installed_at": installed_at})

    backup = build_library_backup({"sections": [SECTION_USER_STATE]})
    assert backup["games"][0]["user_state"]["last_installed_at"] == installed_at

    backup = build_library_backup({"sections": [SECTION_METADATA]})
    assert "last_installed_at" not in json.dumps(backup)


@pytest.mark.parametrize("incoming", [{}, {"last_installed_at": " "}])
def test_last_installed_at_import_preserves_local_without_a_value(incoming):
    game_id = add_game("Installed game", "")
    installed_at = "2026-11-29T16:30:00+03:00"
    update_game(game_id, {"last_installed_at": installed_at})
    backup = build_library_backup()
    backup["games"][0]["user_state"] = incoming

    assert apply_library_backup(backup)["updated"] == 1
    assert get_all_games()[0]["last_installed_at"] == installed_at


def test_journal_export_import_and_older_reader(tmp_path, monkeypatch):
    from core import database, library_backup

    game_id = add_game("Journal", "/game", version="0.7")
    session_id = database.start_play_session(game_id, "0.7")
    database.record_play_tick(game_id, session_id, 300, True)
    update_game(game_id, {"skipped_version": "0.8", "update_checks_off": True})
    backup = build_library_backup()
    state = backup["games"][0]["user_state"]
    assert state["last_played_version"] == "0.7"
    assert state["skipped_version"] == "0.8"
    assert state["update_checks_off"] is True
    assert len(state["play_sessions"]) == 1
    assert set(state["play_sessions"][0]) == {
        "version",
        "started_at",
        "ended_at",
        "duration_seconds",
    }
    assert "user_state" not in build_library_backup({"sections": []})["games"][0]
    path = write_backup(tmp_path / "journal.json", backup)
    database.record_play_tick(
        game_id, database.start_play_session(game_id, "0.7"), 60, True
    )
    assert Api().import_library_backup(str(path))["success"]
    assert len(database.get_play_sessions(game_id)) == 1

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "fresh.db"))
    init_db()
    assert Api().import_library_backup(str(path))["success"]
    imported = get_all_games()[0]
    assert imported["last_played_version"] == "0.7"
    assert imported["update_checks_off"] is True
    assert database.get_play_sessions(imported["id"])[0]["duration_seconds"] == 300

    # The previous reader only picks its known scalar fields from user_state.
    monkeypatch.setattr(
        library_backup,
        "USER_STATE_FIELDS",
        tuple(
            field
            for field in library_backup.USER_STATE_FIELDS
            if field
            not in ("last_played_version", "skipped_version", "update_checks_off")
        ),
    )
    fields = library_backup._import_fields_for_game(
        backup["games"][0], {SECTION_USER_STATE}, include_metadata=False
    )
    assert not {"play_sessions", "last_played_version", "skipped_version"}.intersection(
        fields
    )
    assert fields["playtime_seconds"] == 300


@pytest.mark.parametrize("older,select_user_state", [(True, True), (False, False)])
def test_journal_missing_fields_or_unselected_state_preserve_local(
    tmp_path, older, select_user_state
):
    from core import database

    game_id = add_game("Journal", "/game", version="0.7")
    session = database.start_play_session(game_id, "0.7")
    database.record_play_tick(game_id, session, 300, True)
    update_game(game_id, {"skipped_version": "0.8"})
    original = database.get_play_sessions(game_id)
    backup = build_library_backup()
    state = backup["games"][0]["user_state"]
    if older:
        for field in ("play_sessions", "last_played_version", "skipped_version"):
            del state[field]
    else:
        state.update(play_sessions=[], last_played_version="", skipped_version="")
    path = write_backup(tmp_path / "old.json", backup)
    options = {
        "sections": [SECTION_USER_STATE] if select_user_state else [SECTION_METADATA]
    }
    assert Api().import_library_backup(str(path), options)["success"]
    game = get_all_games()[0]
    assert game["last_played_version"] == "0.7"
    assert game["skipped_version"] == "0.8"
    assert database.get_play_sessions(game_id) == original


def test_invalid_play_sessions_are_skipped_with_a_warning(tmp_path):
    game_id = add_game("Journal", "/game")
    from core import database

    database.record_play_tick(
        game_id, database.start_play_session(game_id, "0.1"), 30, True
    )
    good = {
        "version": "1.0",
        "started_at": "2026-01-01T00:00:00",
        "ended_at": None,
        "duration_seconds": 60,
    }
    backup = build_library_backup()
    backup["games"][0]["metadata"]["title"] = "Changed"
    backup["games"][0]["user_state"]["play_sessions"] = [
        {"duration_seconds": -1},
        # Used to escape as OverflowError from the SQLite bind.
        {**good, "duration_seconds": 10**30},
        good,
    ]
    path = write_backup(tmp_path / "invalid-journal.json", backup)
    preview = Api().inspect_library_backup(str(path))
    assert any(w["type"] == "invalid_play_session" for w in preview["warnings"])
    # One bad session used to roll back the whole import.
    assert Api().import_library_backup(str(path))["success"]
    assert get_all_games()[0]["title"] == "Changed"
    assert [s["duration_seconds"] for s in database.get_play_sessions(game_id)] == [60]


def test_only_invalid_play_sessions_keep_local_history(tmp_path):
    game_id = add_game("Journal", "/game")
    from core import database

    database.record_play_tick(
        game_id, database.start_play_session(game_id, "0.1"), 30, True
    )
    backup = build_library_backup()
    backup["games"][0]["user_state"]["play_sessions"] = [{"duration_seconds": -1}]
    path = write_backup(tmp_path / "invalid-journal.json", backup)
    assert Api().import_library_backup(str(path))["success"]
    assert [s["version"] for s in database.get_play_sessions(game_id)] == ["0.1"]


def test_save_path_override_exports_only_with_launch_config(tmp_path):
    game_id = add_game("Saver", "/game.exe")
    assert game_id is not None
    update_game(game_id, {"save_path_override": "/home/me/saves"})

    with_config = build_library_backup(
        {"sections": [SECTION_METADATA, SECTION_LAUNCH_CONFIG]}
    )
    without_config = build_library_backup({"sections": [SECTION_METADATA]})

    assert (
        with_config["games"][0][SECTION_LAUNCH_CONFIG]["save_path_override"]
        == "/home/me/saves"
    )
    assert "/home/me/saves" not in json.dumps(without_config)


def test_missing_save_path_override_warns_and_is_still_imported(tmp_path):
    api = Api()
    missing = str(tmp_path / "does" / "not" / "exist")
    existing = tmp_path / "exists"
    existing.mkdir()
    path = write_backup(
        tmp_path / "saves.json",
        base_backup(
            [
                {
                    "metadata": {"title": "Missing saves"},
                    SECTION_LAUNCH_CONFIG: {"save_path_override": missing},
                },
                {
                    "metadata": {"title": "Present saves"},
                    SECTION_LAUNCH_CONFIG: {"save_path_override": str(existing)},
                },
            ]
        ),
    )

    inspect = api.inspect_library_backup(str(path))
    result = api.import_library_backup(str(path), {"sections": [SECTION_LAUNCH_CONFIG]})

    assert result["success"] is True
    warnings = [
        w
        for w in cast(list[dict[str, object]], inspect["warnings"])
        if w["field"] == "save_path_override"
    ]
    assert [(w["type"], w["title"], w["path"]) for w in warnings] == [
        ("missing_path", "Missing saves", missing)
    ]
    overrides = {g["title"]: g["save_path_override"] for g in get_all_games()}
    assert overrides == {"Missing saves": missing, "Present saves": str(existing)}


def test_importing_launch_config_without_override_keeps_local_value(tmp_path):
    game_id = add_game("Local", "/game.exe", f95_url="https://f95zone.to/threads/x.1/")
    assert game_id is not None
    update_game(game_id, {"save_path_override": "/local/saves"})
    path = write_backup(
        tmp_path / "old.json",
        base_backup(
            [
                {
                    "metadata": {
                        "title": "Local",
                        "f95_url": "https://f95zone.to/threads/x.1/",
                    },
                    SECTION_LAUNCH_CONFIG: {"command_line_args": "-x"},
                }
            ]
        ),
    )

    result = Api().import_library_backup(
        str(path), {"sections": [SECTION_LAUNCH_CONFIG]}
    )

    assert result["success"] is True
    assert get_all_games()[0]["save_path_override"] == "/local/saves"
    assert get_all_games()[0]["command_line_args"] == "-x"


@pytest.mark.parametrize("kind", ["relative", "backups_root", "file"])
def test_unusable_imported_save_path_override_keeps_local_value(tmp_path, kind):
    from core.host_platform import get_data_subdir

    a_file = tmp_path / "saves.txt"
    a_file.write_text("x")
    bad = {
        "relative": "saves/here",
        "backups_root": os.path.join(get_data_subdir("save-backups"), "1"),
        "file": str(a_file),
    }[kind]
    game_id = add_game("Local", "/game.exe", f95_url="https://f95zone.to/threads/x.1/")
    assert game_id is not None
    update_game(game_id, {"save_path_override": "/local/saves"})
    path = write_backup(
        tmp_path / "bad.json",
        base_backup(
            [
                {
                    "metadata": {
                        "title": "Local",
                        "f95_url": "https://f95zone.to/threads/x.1/",
                    },
                    SECTION_LAUNCH_CONFIG: {
                        "save_path_override": bad,
                        "command_line_args": "-x",
                    },
                },
                {
                    "metadata": {
                        "title": "New",
                        "f95_url": "https://f95zone.to/threads/y.2/",
                    },
                    SECTION_LAUNCH_CONFIG: {"save_path_override": bad},
                },
            ]
        ),
    )

    result = Api().import_library_backup(
        str(path), {"sections": [SECTION_LAUNCH_CONFIG], "merge_mode": "overwrite"}
    )

    assert result["success"] is True
    games = {g["title"]: g for g in get_all_games()}
    assert games["Local"]["save_path_override"] == "/local/saves"
    assert games["Local"]["command_line_args"] == "-x"
    assert not games["New"]["save_path_override"]


def test_backup_import_refreshes_steam_shortcuts(tmp_path):
    api = Api()
    api.steam_sync = MagicMock()
    path = write_backup(
        tmp_path / "steam.json", base_backup([{"metadata": {"title": "Steam game"}}])
    )

    assert api.import_library_backup(str(path))["success"] is True
    api.steam_sync.schedule.assert_called_once_with()


def test_companion_export_sections_and_no_ids():
    from core import database as db

    game = add_game("Companion export", "/game.exe")
    tool = db.save_companion_tool(
        dict(name="Cheat Engine", kind="command", arguments="cheat-engine")
    )
    db.set_game_companion_tool_override(game, tool["id"], False)
    backup = build_library_backup(
        {"sections": ["metadata", "launch_config", "settings_paths"]}
    )
    assert backup["settings"]["paths"]["companion_tools"] == [
        {key: value for key, value in tool.items() if key != "id"}
    ]
    assert backup["games"][0]["launch_config"]["companion_tools"] == {
        "Cheat Engine": False
    }
    assert "settings" not in build_library_backup(
        {"sections": ["metadata", "launch_config"]}
    )
    assert (
        "launch_config"
        not in build_library_backup({"sections": ["metadata"]})["games"][0]
    )


def test_companion_overrides_of_every_game_equal_the_single_game_reads():
    from core import database as db

    games = [add_game(f"Overrides {n}", f"/{n}.exe") for n in range(4)]
    tools = [
        db.save_companion_tool(
            dict(name=name, kind="command", arguments="x", sort_order=order)
        )
        for name, order in (("Late", 2), ("First", 0), ("Middle", 1))
    ]
    db.set_game_companion_tool_override(games[0], tools[0]["id"], False)
    db.set_game_companion_tool_override(games[0], tools[1]["id"], True)
    db.set_game_companion_tool_override(games[2], tools[2]["id"], False)
    exported = build_library_backup({"sections": ["metadata", "launch_config"]})
    by_title = {
        game["metadata"]["title"]: list(
            game["launch_config"]["companion_tools"].items()
        )
        for game in exported["games"]
    }
    assert by_title == {
        f"Overrides {n}": [
            (tool["name"], tool["visible"])
            for tool in db.get_game_companion_tools(game)
            if tool["overridden"]
        ]
        for n, game in enumerate(games)
    }
    assert by_title["Overrides 0"] == [("First", True), ("Late", False)]


@pytest.mark.parametrize("mode", ["overwrite", "fill_missing"])
def test_companion_import_merge_and_resolve_names(mode, tmp_path, monkeypatch):
    from core import database as db
    from core.library_backup import apply_library_backup, inspect_library_backup

    monkeypatch.setattr("core.library_backup.is_windows", lambda: False)

    game = add_game(
        "Companion merge", "/game.exe", f95_url="https://f95zone.to/threads/123/"
    )
    old = db.save_companion_tool(
        dict(name="Textractor", kind="command", arguments="old")
    )
    kept = db.save_companion_tool(
        dict(name="Local only", kind="command", arguments="local")
    )
    db.set_game_companion_tool_override(game, old["id"], False)
    db.set_game_companion_tool_override(game, kept["id"], False)
    backup = build_library_backup(
        {"sections": ["metadata", "launch_config", "settings_paths"]}
    )
    backup["settings"]["paths"]["companion_tools"] = [
        dict(
            name="textractor",
            kind="native",
            path="/new/textractor",
            arguments="",
            show_on_all_games=False,
        ),
        dict(name="New tool", kind="command", arguments="ENABLE=1 new-tool"),
        dict(name="Wrong host", kind="wine", path="C:\\Tools\\Textractor.exe"),
        dict(
            name="Wrong command host",
            kind="command",
            arguments='"C:\\Tools\\Helper.exe" --arg',
        ),
        {"kind": "native"},
        "broken",
        {"name": "bad quotes", "kind": "command", "arguments": 'tool "bad'},
    ]
    backup["games"][0]["launch_config"]["companion_tools"] = {
        "TEXTRACTOR": True,
        "new TOOL": False,
        "unknown": True,
        "Local only": "invalid",
    }
    path = write_backup(tmp_path / "companion.json", backup)
    inspected = inspect_library_backup(path)
    assert inspected["counts"]["companion_tools"] == 4
    assert any(
        warning["type"] == "invalid_companion_tool" for warning in inspected["warnings"]
    )
    report = apply_library_backup(backup, merge_mode=mode)
    assert report["companion_tools_skipped"] == 5
    local = db.get_companion_tool(old["id"])
    assert local["path"] == ("/new/textractor" if mode == "overwrite" else "")
    assert local["arguments"] == ("" if mode == "overwrite" else "old")
    assert db.get_companion_tool(kept["id"]) == kept
    rows = {tool["name"].lower(): tool for tool in db.get_game_companion_tools(game)}
    assert rows["textractor"]["visible"] == (mode == "overwrite")
    assert rows["textractor"]["overridden"]
    assert rows["new tool"]["overridden"] and not rows["new tool"]["visible"]
    assert rows["local only"]["overridden"] == (mode == "fill_missing")
    assert len(rows) == 3


def test_companion_import_on_windows_keeps_linux_tools(monkeypatch):
    from core import database as db
    from core.library_backup import apply_library_backup

    monkeypatch.setattr("core.library_backup.is_windows", lambda: True)
    game = add_game("Windows host", "C:\\Games\\game.exe")
    backup = build_library_backup(
        {"sections": ["metadata", "launch_config", "settings_paths"]}
    )
    backup["settings"]["paths"]["companion_tools"] = [
        dict(name="meikapop", kind="native", path="/home/u/bin/meikapop"),
        dict(name="Upscaler", kind="command", arguments="/usr/bin/upscaler"),
    ]
    backup["games"][0]["launch_config"]["companion_tools"] = {"meikapop": False}
    report = apply_library_backup(backup)
    assert report["companion_tools_updated"] == 2
    assert report["companion_tools_skipped"] == 0
    assert [tool["path"] for tool in db.list_companion_tools()] == [
        "/home/u/bin/meikapop",
        "",
    ]
    override = db.get_game_companion_tools(game)[0]
    assert override["overridden"] and not override["visible"]


@pytest.mark.parametrize("mode", ["overwrite", "fill_missing"])
def test_pre_companion_backup_preserves_local_data(mode):
    from core import database as db
    from core.library_backup import apply_library_backup

    game = add_game("Legacy companion", "/game.exe")
    tool = db.save_companion_tool(
        dict(name="Helper", kind="command", arguments="helper")
    )
    db.set_game_companion_tool_override(game, tool["id"], False)
    backup = build_library_backup(
        {"sections": ["metadata", "launch_config", "settings_paths"]}
    )
    del backup["settings"]["paths"]["companion_tools"]
    del backup["games"][0]["launch_config"]["companion_tools"]
    apply_library_backup(backup, merge_mode=mode)
    assert db.list_companion_tools() == [tool]
    assert db.get_game_companion_tools(game)[0]["overridden"]
    assert not db.get_game_companion_tools(game)[0]["visible"]


def test_companion_import_empty_overrides_and_unknown_names():
    from core import database as db
    from core.library_backup import apply_library_backup

    game = add_game("Reset overrides", "/game.exe")
    tool = db.save_companion_tool(
        dict(name="Helper", kind="command", arguments="helper")
    )
    db.set_game_companion_tool_override(game, tool["id"], False)
    backup = build_library_backup({"sections": ["metadata", "launch_config"]})
    backup["games"][0]["launch_config"]["companion_tools"] = {"Unknown": False}
    apply_library_backup(backup)
    assert not db.get_game_companion_tools(game)[0]["overridden"]
    backup["games"].append(
        {
            "metadata": {"title": "New Game"},
            "launch_config": {"companion_tools": {"helper": False}},
        }
    )
    apply_library_backup(backup)
    new_game = next(g for g in get_all_games() if g["title"] == "New Game")
    assert db.get_game_companion_tools(new_game["id"])[0]["overridden"]


def test_installed_catalog_stays_out_of_library_export(tmp_path, monkeypatch):
    monkeypatch.setattr("core.database.DATA_DIR", str(tmp_path))
    monkeypatch.setattr("core.database.DB_PATH", str(tmp_path / "wlib.db"))
    init_db()
    add_game("Exported", "/games/exported")
    update_setting("catalog_enabled", "1")
    (tmp_path / "catalog.db").write_bytes(b"CATALOG_DB_CONTENT")
    (tmp_path / "catalog.json").write_text(json.dumps({"last_error": "CATALOG_STATUS"}))
    backup = build_library_backup(
        {
            "sections": [
                SECTION_METADATA,
                SECTION_USER_STATE,
                SECTION_LAUNCH_CONFIG,
                SECTION_EXECUTABLE_PATHS,
                SECTION_LAUNCH_TARGETS,
                SECTION_SETTINGS_GENERAL,
                SECTION_SETTINGS_PATHS,
            ]
        }
    )
    text = json.dumps(backup)
    assert "catalog" not in text.lower()
    for marker in ("CATALOG_DB_CONTENT", "CATALOG_STATUS", "f95_threads", "vndb"):
        assert marker not in text
    assert "Exported" in text


def test_store_links_round_trip_and_match_before_title():
    from core.database import get_game_links, replace_game_links, delete_game

    game_id = add_game("Original", "", developer="One")
    replace_game_links(game_id, "page", [{"url": "https://vndb.org/v1"}])
    backup = build_library_backup({"sections": [SECTION_USER_STATE]})
    assert backup["games"][0]["metadata"]["links"][0]["id"] == "v1"
    delete_game(game_id)
    assert (
        apply_library_backup(backup, {"sections": [SECTION_METADATA]})["created"] == 1
    )
    restored_id = get_all_games()[0]["id"]
    assert get_game_links(restored_id)[0]["id"] == "v1"
    backup["games"][0]["metadata"]["title"] = "Renamed"
    backup["games"][0]["metadata"]["developer"] = "Two"
    backup["games"][0]["metadata"]["links"].append(
        {
            "source": "steam",
            "id": "123",
            "url": "https://store.steampowered.com/app/123/",
        }
    )
    assert (
        apply_library_backup(backup, {"sections": [SECTION_METADATA]})["updated"] == 1
    )
    assert len(get_all_games()) == 1
    assert {link["source"] for link in get_game_links(restored_id)} == {"vndb", "steam"}
    del backup["games"][0]["metadata"]["links"]
    assert (
        apply_library_backup(backup, {"sections": [SECTION_METADATA]})["updated"] == 1
    )
    assert len(get_game_links(restored_id)) == 2


def test_ambiguous_store_link_import_never_merges():
    from core.database import replace_game_links
    from core.library_backup import _match_imported_game

    for title in ("First", "Second"):
        replace_game_links(
            add_game(title, ""), "page", [{"url": "https://vndb.org/v1"}]
        )
    imported = {
        "metadata": {"title": "Third", "links": [{"url": "https://vndb.org/v1"}]}
    }
    result = _match_imported_game(imported, get_all_games())
    assert result["status"] == "ambiguous"
    assert result["candidate_count"] == 2


@pytest.mark.parametrize("malformed", ["garbage", None, {"url": "https://vndb.org/v2"}])
def test_malformed_links_do_not_clear_local_links(malformed):
    from core.database import get_game_links, replace_game_links

    game_id = add_game("Linked", "", f95_url="https://f95zone.to/threads/linked.910/")
    replace_game_links(game_id, "page", [{"url": "https://vndb.org/v1"}])
    backup = base_backup(
        [
            {
                "metadata": {
                    "title": "Linked",
                    "f95_url": "https://f95zone.to/threads/linked.910/",
                    "links": malformed,
                }
            }
        ]
    )
    assert (
        apply_library_backup(backup, {"sections": [SECTION_METADATA]})["updated"] == 1
    )
    assert [link["id"] for link in get_game_links(game_id)] == ["v1"]


def test_empty_backup_title_does_not_replace_matched_title():
    url = "https://f95zone.to/threads/real-title.911/"
    game_id = add_game("Real Title", "/real/game.sh", f95_url=url)
    assert game_id is not None
    payload = base_backup([{"metadata": {"title": "", "f95_url": url}}])
    result = apply_library_backup(payload, {"sections": [SECTION_METADATA]})
    assert result["updated"] == 1
    assert get_all_games()[0]["title"] == "Real Title"

    # A new game from a title-less record still gets the insert fallback.
    payload = base_backup(
        [{"metadata": {"title": "", "f95_url": "https://f95zone.to/threads/new.912/"}}]
    )
    result = apply_library_backup(payload, {"sections": [SECTION_METADATA]})
    assert result["created"] == 1
    titles = {game["title"] for game in get_all_games()}
    assert titles == {"Real Title", "Imported Game"}


def _foreign_folder(name: str) -> str:
    """A library folder written for the other OS, so this host rejects it."""
    from core.host_platform import is_windows

    return f"/mnt/other/{name}" if is_windows() else f"Z:\\{name}"


@pytest.mark.parametrize("mode", ["overwrite", "fill_missing"])
@pytest.mark.parametrize(
    "legacy,foreign_default", [(False, False), (False, True), (True, False)]
)
def test_library_folder_backup_roundtrip_and_host_filter(
    tmp_path, mode, legacy, foreign_default
):
    from core.database import get_library_folders

    first = str(tmp_path / "first")
    second = str(tmp_path / "second")
    update_setting("library_folders", json.dumps([first, second]))
    update_setting("library_folder", first)
    backup = build_library_backup({"sections": [SECTION_SETTINGS_PATHS]})
    paths = backup["settings"]["paths"]
    assert paths["library_folders"] == [first, second]
    if legacy:
        del paths["library_folders"]
    else:
        paths["library_folders"].append(_foreign_folder("Games"))
    if foreign_default:
        paths["library_folder"] = _foreign_folder("Games")
    local = str(tmp_path / "local")
    update_setting("library_folder", local if mode == "fill_missing" else "")
    update_setting(
        "library_folders", json.dumps([local]) if mode == "fill_missing" else "[]"
    )
    report = apply_library_backup(
        backup, {"sections": [SECTION_SETTINGS_PATHS], "merge_mode": mode}
    )
    assert get_library_folders() == (
        ([local], local)
        if mode == "fill_missing"
        else ([first] if legacy else [first, second], first)
    )
    if not legacy:
        assert any(
            w["type"] == "foreign_path" and w["field"] == "library_folders"
            for w in report["warning_records"]
        )


def test_library_folder_import_with_only_foreign_folders_keeps_local(tmp_path):
    from core.database import get_library_folders

    local = str(tmp_path / "local")
    update_setting("library_folders", json.dumps([local]))
    update_setting("library_folder", local)
    backup = build_library_backup({"sections": [SECTION_SETTINGS_PATHS]})
    paths = backup["settings"]["paths"]
    foreign = [_foreign_folder("Games"), _foreign_folder("More")]
    paths["library_folders"] = foreign
    paths["library_folder"] = foreign[0]

    report = apply_library_backup(
        backup, {"sections": [SECTION_SETTINGS_PATHS], "merge_mode": "overwrite"}
    )

    assert get_library_folders() == ([local], local)
    folder_warnings = [
        w
        for w in report["warning_records"]
        if w["type"] == "foreign_path" and w["field"].startswith("library_folder")
    ]
    assert [w["path"] for w in folder_warnings] == foreign


def test_cached_covers_never_export_or_import():
    from core import database
    from core.library_backup import (
        build_library_backup,
        build_sync_backup,
        apply_library_backup,
    )

    database.init_db()
    url = "https://attachments.f95zone.to/cache.png"
    game_id = database.add_game(
        "Device cache", "", "https://f95zone.to/threads/987654/", cover_image=url
    )
    name = "b" * 32 + ".png"
    assert database.set_game_cover_cache(game_id, url, name)
    before = database.get_setting("sync_local_modified_at")
    for payload in (build_library_backup(), build_sync_backup("now", "device")):
        assert "cover_cache" not in str(payload)
        assert name not in str(payload)
        apply_library_backup(payload, {"sections": ["metadata"]})
        assert database.get_game(game_id)["cover_cache"] == name
        assert database.get_game(game_id)["cover_cache_url"] == url
    assert database.get_setting("sync_local_modified_at") == before


def test_note_links_backup_round_trip_and_old_backup_preserves_local():
    game_id = add_game("Note link backup", "")
    links = [{"url": "https://example.com/guide", "label": "Guide"}]
    update_game(game_id, {"note_links": links})
    backup = build_library_backup()
    assert backup["games"][0]["user_state"]["note_links"] == links
    old = base_backup(
        [{"metadata": {"title": "Note link backup"}, "user_state": {"progress": "old"}}]
    )
    apply_library_backup(old)
    assert get_all_games()[0]["note_links"] == links
    update_game(game_id, {"note_links": []})
    apply_library_backup(backup)
    assert get_all_games()[0]["note_links"] == links


def test_note_links_fill_missing():
    game_id = add_game("Fill links", "")
    links = [{"url": "https://example.com", "label": ""}]
    backup = base_backup(
        [{"metadata": {"title": "Fill links"}, "user_state": {"note_links": links}}]
    )
    apply_library_backup(backup, merge_mode="fill_missing")
    assert next(g for g in get_all_games() if g["id"] == game_id)["note_links"] == links


def test_block_network_backup_and_sync_roundtrip():
    game_id = add_game("Offline", "", block_network=True)
    backup = build_library_backup()
    assert backup["games"][0]["launch_config"]["block_network"] == 1
    sync = build_sync_backup("2026-10-25T00:00:00Z", "device")
    assert sync["games"][0]["user_state"]["block_network"] == 1
    update_game(game_id, {"block_network": False})
    apply_library_backup(backup)
    assert get_all_games()[0]["block_network"] == 1
    old = base_backup([{"metadata": {"title": "Old"}, "launch_config": {}}])
    apply_library_backup(old)
    assert next(g for g in get_all_games() if g["title"] == "Old")["block_network"] == 0


def test_performance_tools_backup_and_old_import():
    game_id = add_game("Tools", "/game")
    update_game(game_id, {"mangohud": "off"})
    update_setting("gamemode_enabled", "true")
    update_setting("mangohud_enabled", "true")
    backup = build_library_backup(
        {
            "sections": [
                SECTION_METADATA,
                SECTION_LAUNCH_CONFIG,
                SECTION_SETTINGS_GENERAL,
            ]
        }
    )
    assert backup["games"][0]["launch_config"]["mangohud"] == "off"
    assert backup["settings"]["general"]["gamemode_enabled"] == "true"
    assert backup["settings"]["general"]["mangohud_enabled"] == "true"
    update_game(game_id, {"mangohud": "on"})
    update_setting("gamemode_enabled", "false")
    update_setting("mangohud_enabled", "false")
    apply_library_backup(backup)
    assert get_all_games()[0]["mangohud"] == "off"
    assert get_setting("gamemode_enabled") == "true"
    assert get_setting("mangohud_enabled") == "true"
    old = base_backup(
        [{"metadata": {"title": "Old"}, "launch_config": {"launch_mode": "native"}}]
    )
    apply_library_backup(old)
    imported = next(game for game in get_all_games() if game["title"] == "Old")
    assert imported["gamemode"] == imported["mangohud"] == "default"


def test_download_staging_not_exported(tmp_path, monkeypatch):
    monkeypatch.setattr("core.database.DATA_DIR", str(tmp_path))
    stage = tmp_path / "downloads"
    stage.mkdir()
    (stage / "private-update.zip").write_bytes(b"PRIVATE_DOWNLOAD_CONTENT")
    backup = json.dumps(build_library_backup({"sections": [SECTION_METADATA]}))
    sync = json.dumps(build_sync_backup("2026-11-03T00:00:00Z", "device"))
    assert "private-update.zip" not in backup + sync
    assert "PRIVATE_DOWNLOAD_CONTENT" not in backup + sync


def test_sync_follows_a_game_renamed_on_another_device():
    game_id = add_game("Old Name", "/games/old/run.sh")
    assert game_id is not None
    _ = add_game_launch_target(game_id, "Alt", "/games/old/alt.sh")
    update_game(game_id, {"command_line_args": "--foo"})
    payload = build_sync_backup("2030-01-01T00:00:00.000Z", "other")
    games = cast(list[dict[str, dict[str, object]]], payload["games"])
    games[0]["metadata"]["title"] = "New Name"
    games[0]["metadata"]["f95_url"] = "https://f95zone.to/threads/new.42/"

    result = apply_library_backup(
        payload, {"sections": SYNC_SECTIONS}, mirror=True, sync=True
    )

    assert (result["created"], result["deleted"], result["updated"]) == (0, 0, 1)
    [game] = get_all_games()
    assert game["id"] == game_id
    assert game["title"] == "New Name"
    assert game["exe_path"] == "/games/old/run.sh"
    assert game["command_line_args"] == "--foo"
    assert [t["label"] for t in list_game_launch_targets(game_id)] == ["Alt"]


def test_sync_adopts_the_remote_identity_for_a_metadata_match():
    game_id = add_game("Game", "/games/run.sh", "https://f95zone.to/threads/1/")
    assert game_id is not None
    payload = build_sync_backup("2030-01-01T00:00:00.000Z", "other")
    remote_uid = "ab" * 16
    cast(list[dict[str, object]], payload["games"])[0]["uid"] = remote_uid

    _ = apply_library_backup(
        payload, {"sections": SYNC_SECTIONS}, mirror=True, sync=True
    )

    assert get_all_games()[0]["sync_uid"] == remote_uid


def test_new_games_get_a_sync_identity():
    first = add_game("A", "/a")
    second = add_game("B", "/b")
    uids = {game["id"]: game["sync_uid"] for game in get_all_games()}
    assert len(str(uids[first])) == 32
    assert uids[first] != uids[second]


def test_repeated_thread_url_does_not_abort_import():
    local_id = add_game("Game", "")
    assert local_id is not None
    url = "https://f95zone.to/threads/game.5/"
    update_game(local_id, {"developer": "Dev"})
    from core.database import replace_game_links

    replace_game_links(
        local_id,
        "backup",
        [
            {
                "source": "steam",
                "id": "123",
                "url": "https://store.steampowered.com/app/123/",
            }
        ],
    )
    payload = base_backup(
        [
            {"metadata": {"title": "Copy", "developer": "Other", "f95_url": url}},
            {
                "metadata": {
                    "title": "Game",
                    "developer": "Dev",
                    "f95_url": url,
                    "links": [{"url": "https://store.steampowered.com/app/123/"}],
                }
            },
        ]
    )

    result = apply_library_backup(payload, {"sections": [SECTION_METADATA]})

    assert (result["created"], result["updated"]) == (1, 1)
    assert [w["type"] for w in result["warning_records"]] == ["duplicate_url"]


def test_mirror_sync_does_not_lock_itself_repairing_library_folders():
    _ = add_game("A", "/x")
    update_setting("library_folder", "")
    update_setting("library_folders", '["/games"]')
    payload = build_sync_backup("2030-01-01T00:00:00.000Z", "other")

    result = apply_library_backup(
        payload, {"sections": SYNC_SECTIONS}, mirror=True, sync=True
    )

    assert result["updated"] == 1


def test_init_db_backfills_missing_sync_identities():
    game_id = add_game("Legacy", "/legacy")
    # `with conn` only commits; close it too, or Windows can't delete the DB
    # file at teardown.
    conn = get_connection()
    try:
        with conn:
            _ = conn.execute(
                "UPDATE games SET sync_uid = NULL WHERE id = ?", (game_id,)
            )
    finally:
        conn.close()
    before = get_setting("sync_local_modified_at")

    init_db()

    assert len(str(get_all_games()[0]["sync_uid"])) == 32
    assert get_setting("sync_local_modified_at") == before


def test_sync_fallback_match_does_not_merge_into_uid_claimed_game():
    game_id = add_game(
        "Game X",
        "/x",
        f95_url="https://f95zone.to/threads/game-x.123/",
        developer="Dev",
    )
    local = next(game for game in get_all_games() if game["id"] == game_id)
    uid = local["sync_uid"]
    remote = build_sync_backup("2026-11-05T10:00:00.000Z", "dev1")
    copy = json.loads(json.dumps(remote["games"][0]))
    copy["uid"] = "b" * 32
    copy["metadata"]["f95_url"] = ""
    copy["metadata"]["links"] = []
    remote["games"].append(copy)

    result = apply_library_backup(
        remote, {"sections": SYNC_SECTIONS}, mirror=True, sync=True
    )

    assert result["created"] == 1 and result["updated"] == 1
    games = {game["sync_uid"]: game for game in get_all_games()}
    assert games[uid]["f95_url"] == "https://f95zone.to/threads/game-x.123/"
    assert games["b" * 32]["f95_url"] == ""


def test_export_adds_time_zone_to_old_local_times():
    from datetime import datetime

    from core.database import with_local_offset

    game_id = add_game(title="Zoned", exe_path="/tmp/zoned/game.sh")
    assert game_id is not None
    conn = get_connection()
    _ = conn.execute(
        "UPDATE games SET last_played = ?, date_added = ? WHERE id = ?",
        ("2026-01-02T03:04:05", "2026-01-02T03:04:05+09:00", game_id),
    )
    conn.commit()
    conn.close()
    backup = build_library_backup({"sections": ["user_state", "launch_targets"]})
    state = cast(
        dict[str, object],
        cast(list[dict[str, object]], backup["games"])[0]["user_state"],
    )
    last_played = datetime.fromisoformat(str(state["last_played"]))
    assert last_played.tzinfo is not None
    assert last_played == datetime(2026, 1, 2, 3, 4, 5).astimezone()
    assert state["date_added"] == "2026-01-02T03:04:05+09:00"
    assert with_local_offset("") == "" and with_local_offset(None) is None


def test_url_less_title_match_keeps_local_thread_data():
    from core.database import get_game_links, replace_game_links

    game_id = add_game(
        "Foo",
        "/foo",
        f95_url="https://f95zone.to/threads/foo.123/",
        developer="Bar",
    )
    assert game_id is not None
    update_game(game_id, {"latest_version": "1.0"})
    replace_game_links(game_id, "page", [{"url": "https://vndb.org/v1"}])
    backup = base_backup(
        [
            {
                "metadata": {
                    "title": "Foo",
                    "developer": "Bar",
                    "f95_url": "",
                    "latest_version": "",
                    "engine": "Ren'Py",
                    "links": [],
                }
            }
        ]
    )

    result = apply_library_backup(backup, {"sections": ["metadata"]})

    assert result["updated"] == 1 and result["created"] == 0
    game = next(game for game in get_all_games() if game["id"] == game_id)
    assert game["f95_url"] == "https://f95zone.to/threads/foo.123/"
    assert game["latest_version"] == "1.0"
    assert game["engine"] == "Ren'Py"
    assert [link["id"] for link in get_game_links(game_id)] == ["v1"]


def test_merge_import_keeps_local_collections_and_blank_lists():
    from core.library_backup import apply_library_backup, build_library_backup

    create_collection("Local")
    game_id = add_game(title="Mine", exe_path="/g/mine.exe")
    from core.database import set_game_collections

    set_game_collections(game_id, ["Local"])
    backup = build_library_backup(
        {"sections": [SECTION_USER_STATE, "settings_general"]}
    )
    backup["settings"]["general"]["collections"] = "[]"
    backup["settings"]["general"]["custom_play_statuses"] = ""
    backup["games"] = []
    _ = apply_library_backup(
        backup, {"sections": [SECTION_USER_STATE, "settings_general"]}
    )
    assert get_collections() == ["Local"]
    assert get_all_games()[0]["collections"] == ["Local"]


def test_fill_missing_fills_launch_defaults_nobody_chose():
    url = "https://f95zone.to/threads/launch-fill.990/"
    game_id = add_game("Launch", "/local/game.exe", f95_url=url)
    kept_url = "https://f95zone.to/threads/launch-kept.989/"
    kept_id = add_game("Kept", "/local/kept.exe", f95_url=kept_url)
    assert game_id is not None and kept_id is not None
    update_game(kept_id, {"launch_mode": "native", "gamemode": "off"})
    config = {"launch_mode": "wine_proton", "gamemode": "on", "mangohud": "on"}
    payload = base_backup(
        [
            {
                "metadata": {"title": "Launch", "f95_url": url},
                SECTION_LAUNCH_CONFIG: config,
            },
            {
                "metadata": {"title": "Kept", "f95_url": kept_url},
                SECTION_LAUNCH_CONFIG: config,
            },
        ]
    )
    _ = apply_library_backup(
        payload, {"sections": [SECTION_LAUNCH_CONFIG]}, merge_mode="fill_missing"
    )
    games = {game["id"]: game for game in get_all_games()}
    # "auto" and "default" are what a new game starts with, so they count as empty.
    assert games[game_id]["launch_mode"] == "wine_proton"
    assert games[game_id]["gamemode"] == "on"
    assert games[kept_id]["launch_mode"] == "native"
    assert games[kept_id]["gamemode"] == "off"
    assert games[kept_id]["mangohud"] == "on"


def test_two_weak_matches_do_not_merge_into_one_game():
    game_id = add_game("Twin", "/local/twin.exe")
    assert game_id is not None
    payload = base_backup(
        [
            {"metadata": {"title": "twin"}},
            {"metadata": {"title": "Twin"}},
        ]
    )
    from core.library_backup import _build_import_plan

    plan = _build_import_plan(payload)
    statuses = sorted(item["status"] for item in plan)
    assert statuses == ["matched", "new"]
    # The exact title keeps the match, even though it comes second.
    matched = next(item for item in plan if item["status"] == "matched")
    assert matched["game"]["metadata"]["title"] == "Twin"


def test_html_player_backup_sync_and_old_import():
    game_id = add_game("Web", "/game/index.html")
    update_game(game_id, {"html_player": "browser"})
    update_setting("html_builtin_player", "false")
    update_setting("html_player_notice_shown", "true")
    backup = build_library_backup(
        {
            "sections": [
                SECTION_METADATA,
                SECTION_LAUNCH_CONFIG,
                SECTION_SETTINGS_GENERAL,
            ]
        }
    )
    assert backup["games"][0]["launch_config"]["html_player"] == "browser"
    assert backup["settings"]["general"]["html_builtin_player"] == "false"
    # The note flag is device-local.
    assert "html_player_notice_shown" not in backup["settings"]["general"]
    sync = build_sync_backup("2026-10-25T00:00:00Z", "device")
    assert sync["games"][0]["user_state"]["html_player"] == "browser"
    update_game(game_id, {"html_player": "builtin"})
    update_setting("html_builtin_player", "true")
    apply_library_backup(backup)
    assert get_all_games()[0]["html_player"] == "browser"
    assert get_setting("html_builtin_player") == "false"
    bad = base_backup(
        [{"metadata": {"title": "Bad"}, "launch_config": {"html_player": "netscape"}}]
    )
    apply_library_backup(bad)
    assert next(g for g in get_all_games() if g["title"] == "Bad")["html_player"] == ""
    old = base_backup([{"metadata": {"title": "Old"}, "launch_config": {}}])
    apply_library_backup(old)
    assert next(g for g in get_all_games() if g["title"] == "Old")["html_player"] == ""


def test_web_player_devtools_setting_exports_imports_and_syncs():
    update_setting("web_player_devtools", "false")
    backup = build_library_backup({"sections": [SECTION_SETTINGS_GENERAL]})
    assert backup["settings"]["general"]["web_player_devtools"] == "false"
    sync = build_sync_backup("2026-11-13T00:00:00Z", "device")
    assert sync["settings"]["general"]["web_player_devtools"] == "false"
    update_setting("web_player_devtools", "true")
    apply_library_backup(backup)
    assert get_setting("web_player_devtools") == "false"
    update_setting("web_player_devtools", "true")
    apply_library_backup(sync, {"sections": SYNC_SECTIONS}, mirror=True, sync=True)
    assert get_setting("web_player_devtools") == "false"


def test_sync_payload_without_html_player_keeps_local_choice():
    game_id = add_game(
        "Web2", "/game/index.html", f95_url="https://f95zone.to/threads/web2.777/"
    )
    update_game(game_id, {"html_player": "browser"})
    payload = base_backup(
        [
            {
                "metadata": {
                    "title": "Web2",
                    "f95_url": "https://f95zone.to/threads/web2.777/",
                },
                "user_state": {"play_status": "Playing"},
            }
        ]
    )
    apply_library_backup(payload, {"sections": ["user_state"]})
    assert get_all_games()[0]["html_player"] == "browser"


def _label(game_id: int) -> str:
    return next(g for g in get_all_games() if g["id"] == game_id)[
        "default_target_label"
    ]


def test_default_target_label_round_trips_with_launch_targets_section(tmp_path):
    url = "https://f95zone.to/threads/seasons.321/"
    game_id = add_game("Seasons", "/s1/game.sh", f95_url=url)
    assert game_id is not None
    update_game(game_id, {"default_target_label": "  Season 1  "})
    api = Api()
    exported = api.export_library_backup(
        {"sections": [SECTION_METADATA, SECTION_LAUNCH_TARGETS]}, str(tmp_path / "with")
    )
    without = api.export_library_backup(
        {"sections": [SECTION_METADATA]}, str(tmp_path / "without")
    )
    assert (
        json.loads(Path(str(exported["path"])).read_text())["games"][0][
            "default_target_label"
        ]
        == "Season 1"
    )
    assert (
        "default_target_label"
        not in json.loads(Path(str(without["path"])).read_text())["games"][0]
    )

    # Section selected: the backup's name replaces the local one.
    update_game(game_id, {"default_target_label": "Local"})
    result = api.import_library_backup(
        str(exported["path"]), {"sections": [SECTION_METADATA, SECTION_LAUNCH_TARGETS]}
    )
    assert result["success"] is True
    assert _label(game_id) == "Season 1"

    # Section not selected: the local name stays.
    update_game(game_id, {"default_target_label": "Local"})
    result = api.import_library_backup(
        str(exported["path"]), {"sections": [SECTION_METADATA]}
    )
    assert result["success"] is True
    assert _label(game_id) == "Local"


def test_old_backup_without_default_target_label_keeps_local_name(tmp_path):
    url = "https://f95zone.to/threads/seasons.321/"
    game_id = add_game("Seasons", "/s1/game.sh", f95_url=url)
    assert game_id is not None
    update_game(game_id, {"default_target_label": "Local"})
    game = {
        "metadata": {"title": "Seasons", "f95_url": url},
        SECTION_LAUNCH_TARGETS: [],
    }
    path = write_backup(tmp_path / "old.json", base_backup([game]))
    assert Api().import_library_backup(str(path))["success"] is True
    assert _label(game_id) == "Local"


def test_torrent_export_settings_never_leave_the_device(tmp_path, monkeypatch):
    monkeypatch.setattr("core.database.DATA_DIR", str(tmp_path))
    init_db()
    watch = tmp_path / "watch-folder-SECRET"
    watch.mkdir()
    update_setting("torrent_watch_folder", str(watch))
    update_setting("torrent_export_warning_accepted", "true")
    backup = build_library_backup(
        {"sections": [SECTION_SETTINGS_GENERAL, SECTION_SETTINGS_PATHS]}
    )
    sync = build_sync_backup("2026-01-01T00:00:00Z", "device")
    text = json.dumps(backup) + json.dumps(sync)
    for value in (
        "torrent_watch_folder",
        "torrent_export_warning_accepted",
        "watch-folder-SECRET",
    ):
        assert value not in text


def test_gamescope_backup_round_trip_into_empty_library():
    from core.database import get_connection

    game_id = add_game(
        "Pixel", "/game/Game.exe", f95_url="https://f95zone.to/threads/pixel.4242/"
    )
    update_game(
        game_id,
        {
            "gamescope": "on",
            "gamescope_resolution": "816x624",
            "gamescope_scaler": "integer",
        },
    )
    update_setting("gamescope_enabled", "true")
    update_setting("gamescope_filter", "nearest")
    backup = build_library_backup(
        {
            "sections": [
                SECTION_METADATA,
                SECTION_LAUNCH_CONFIG,
                SECTION_SETTINGS_GENERAL,
            ]
        }
    )
    assert backup["games"][0]["launch_config"]["gamescope"] == "on"
    assert backup["games"][0]["launch_config"]["gamescope_resolution"] == "816x624"
    assert backup["settings"]["general"]["gamescope_filter"] == "nearest"
    # closing(): the connection's own context manager commits but leaves the
    # file open, and Windows cannot delete an open database in teardown.
    with closing(get_connection()) as conn:
        conn.execute("DELETE FROM games")
        conn.execute(
            "UPDATE settings SET value = 'false' WHERE key = 'gamescope_enabled'"
        )
        conn.execute(
            "UPDATE settings SET value = 'linear' WHERE key = 'gamescope_filter'"
        )
        conn.commit()
    apply_library_backup(backup)
    imported = get_all_games()[0]
    assert imported["gamescope"] == "on"
    assert imported["gamescope_resolution"] == "816x624"
    assert imported["gamescope_scaler"] == "integer"
    assert get_setting("gamescope_enabled") == "true"
    assert get_setting("gamescope_filter") == "nearest"


def test_gamescope_older_backup_and_invalid_values_import_as_defaults():
    old = base_backup(
        [{"metadata": {"title": "Old"}, "launch_config": {"launch_mode": "native"}}]
    )
    apply_library_backup(old)
    imported = next(game for game in get_all_games() if game["title"] == "Old")
    assert imported["gamescope"] == "default"
    assert [
        imported[c]
        for c in (
            "gamescope_resolution",
            "gamescope_scaler",
            "gamescope_filter",
            "gamescope_args",
        )
    ] == ["", "", "", ""]
    bad = base_backup(
        [
            {
                "metadata": {"title": "Bad"},
                "launch_config": {
                    "gamescope": "maybe",
                    "gamescope_scaler": "bogus",
                    "gamescope_resolution": "0x600",
                    "gamescope_args": "-- nope",
                },
            }
        ]
    )
    bad["settings"] = {
        "general": {
            "gamescope_scaler": "bogus",
            "gamescope_fps_limit": "9999",
            "gamescope_window_mode": "huge",
        }
    }
    apply_library_backup(
        bad,
        {
            "sections": [
                SECTION_METADATA,
                SECTION_LAUNCH_CONFIG,
                SECTION_SETTINGS_GENERAL,
            ]
        },
    )
    imported = next(game for game in get_all_games() if game["title"] == "Bad")
    assert imported["gamescope"] == "default"
    assert imported["gamescope_scaler"] == ""
    assert imported["gamescope_resolution"] == ""
    assert imported["gamescope_args"] == ""
    assert get_setting("gamescope_scaler") == "auto"
    assert get_setting("gamescope_fps_limit") == ""
    assert get_setting("gamescope_window_mode") == "fullscreen"


def test_gamescope_global_settings_sync_merge():
    update_setting("gamescope_enabled", "true")
    update_setting("gamescope_output_resolution", "2560x1440")
    sync = build_sync_backup("2026-11-13T00:00:00Z", "device")
    assert sync["settings"]["general"]["gamescope_enabled"] == "true"
    assert sync["settings"]["general"]["gamescope_output_resolution"] == "2560x1440"
    update_setting("gamescope_enabled", "false")
    update_setting("gamescope_output_resolution", "")
    apply_library_backup(sync, {"sections": list(sync["selected_sections"])})
    assert get_setting("gamescope_enabled") == "true"
    assert get_setting("gamescope_output_resolution") == "2560x1440"


def test_download_queue_and_its_settings_stay_out_of_backups_and_sync():
    from core.database import insert_download_job
    from core.downloads import queue_settings
    from core.library_backup import SECTION_COVERS

    init_db()
    game_id = add_game("Queued", "/games/queued/game.sh")
    insert_download_job(
        {
            "id": "QUEUEDJOB",
            "kind": "host",
            "game_id": game_id,
            "title": "QUEUEDTITLE",
            "version": "QUEUEDVERSION",
            "state": "queued",
            "source": json.dumps({"label": "QUEUEDBUILD", "host": "pixeldrain"}),
        }
    )
    for key, value in (
        (queue_settings.LIMIT_KEY, "4321"),
        (queue_settings.MAX_ACTIVE_KEY, "4"),
        (queue_settings.PAUSE_WHILE_PLAYING_KEY, "false"),
        (queue_settings.PAUSE_ON_BATTERY_KEY, "true"),
    ):
        update_setting(key, value)
    exported = json.dumps(
        build_library_backup(
            {
                "sections": [
                    SECTION_COVERS,
                    SECTION_METADATA,
                    SECTION_USER_STATE,
                    SECTION_LAUNCH_CONFIG,
                    SECTION_EXECUTABLE_PATHS,
                    SECTION_LAUNCH_TARGETS,
                    SECTION_SETTINGS_GENERAL,
                    SECTION_SETTINGS_PATHS,
                ]
            }
        )
    )
    synced = json.dumps(build_sync_backup("2026-11-13T00:00:00Z", "test-device"))
    for text in (exported, synced):
        assert "QUEUED" not in text.replace("Queued", "")
        assert "download_jobs" not in text
        for key in queue_settings.KEYS:
            assert key not in text


def test_blank_settings_in_a_backup_keep_local_values():
    from core.database import html_builtin_player_enabled

    add_game("Game", "/games/game.exe")
    # Nothing is set on the exporting device, so every setting is blank.
    backup = build_library_backup(
        {"sections": [SECTION_SETTINGS_GENERAL, SECTION_SETTINGS_PATHS]}
    )
    assert backup["settings"]["general"]["html_builtin_player"] == ""
    paths = backup["settings"]["paths"]
    for key in ("downloads_folder", "proton_path", "library_folder"):
        paths[key] = ""
    paths["library_folders"] = []
    update_setting("downloads_folder", "/home/me/Downloads")
    update_setting("proton_path", "/opt/proton")
    update_setting("library_folders", json.dumps(["/games"]))
    update_setting("library_folder", "/games")

    _ = apply_library_backup(
        backup, {"sections": [SECTION_SETTINGS_GENERAL, SECTION_SETTINGS_PATHS]}
    )

    # A blank yes/no setting is the default (on), not "false".
    assert get_setting("html_builtin_player") is None
    assert html_builtin_player_enabled()
    assert get_setting("downloads_folder") == "/home/me/Downloads"
    assert get_setting("proton_path") == "/opt/proton"
    assert json.loads(get_setting("library_folders") or "[]") == ["/games"]
    assert get_setting("library_folder") == "/games"


def test_blank_setting_in_a_sync_mirror_restores_the_default():
    from core.database import html_builtin_player_enabled

    add_game("Game", "/games/game.exe")
    payload = build_sync_backup("2026-10-09T10:00:00Z", "remote-device")
    update_setting("html_builtin_player", "false")

    _ = apply_library_backup(
        payload, {"sections": SYNC_SECTIONS}, mirror=True, sync=True
    )

    assert get_setting("html_builtin_player") == ""
    assert html_builtin_player_enabled()


LC_FEED_CURSORS = (
    "lc_feed_read_at",
    "lc_feed_read_at_ai",
    "lc_feed_read_at_ai_plus",
)


def test_lc_backup_round_trip_merge_and_restore(tmp_path, monkeypatch):
    lc = "https://lewdcorner.com/threads/21/"
    dismissed = "https://lewdcorner.com/threads/22/"
    game_id = add_game("LC source", "", lc_url=dismissed, lc_mode="off")
    versions = {
        "latest_version": "0.6",
        "f95_latest_version": "0.5",
        "f95_latest_at": "2026-11-01T00:00:00Z",
        "lc_latest_version": "0.6",
        "lc_latest_at": "2026-11-10T00:00:00Z",
        "latest_site": "lc",
    }
    update_game(game_id, {"lc_url": lc})
    assert get_all_games()[0]["lc_mode"] == "on"
    update_game(game_id, {"lc_mode": "off"})
    update_game(game_id, versions)
    for key in LC_FEED_CURSORS:
        update_setting(key, versions["lc_latest_at"])
    update_setting("lc_enabled", "1")
    update_setting("lc_plus", "1")
    update_setting("lc_plus_mode", "yes")
    backup = build_library_backup(
        {"sections": [SECTION_METADATA, SECTION_SETTINGS_GENERAL]}
    )
    assert backup["games"][0]["metadata"]["lc_dismissed"] == "22"
    assert backup["settings"]["general"]["lc_plus"] == "1"
    assert not set(LC_FEED_CURSORS) & set(backup["settings"]["general"])
    assert "lc_feed_read_at" not in json.dumps(backup)

    monkeypatch.setattr("core.database.DB_PATH", str(tmp_path / "restored.db"))
    init_db()
    result = apply_library_backup(
        backup, {"sections": [SECTION_METADATA, SECTION_SETTINGS_GENERAL]}
    )
    assert result["created"] == 1
    restored = get_all_games()[0]
    assert {key: restored[key] for key in versions} == versions
    assert [get_setting(key) for key in LC_FEED_CURSORS] == [None, None, None]
    assert restored["lc_url"] == lc
    assert restored["lc_mode"] == "off"
    assert restored["lc_dismissed"] == "22"
    assert get_setting("lc_enabled") == get_setting("lc_plus") == "1"

    incoming = base_backup(
        [
            {
                "metadata": {
                    "title": "Renamed",
                    "lc_url": "https://www.lewdcorner.com/threads/example.21/post-3",
                }
            }
        ]
    )
    result = apply_library_backup(incoming, {"sections": [SECTION_METADATA]})
    assert result["updated"] == 1
    assert get_all_games()[0]["title"] == "Renamed"
    assert get_all_games()[0]["lc_mode"] == "off"

    incoming["games"][0]["metadata"]["lc_mode"] = ""
    assert (
        apply_library_backup(incoming, {"sections": [SECTION_METADATA]})["updated"] == 1
    )
    assert get_all_games()[0]["lc_mode"] == ""

    old = base_backup([{"metadata": {"title": "Old backup game"}}])
    assert apply_library_backup(old, {"sections": [SECTION_METADATA]})["created"] == 1
    assert (
        next(game for game in get_all_games() if game["title"] == "Old backup game")[
            "lc_url"
        ]
        == ""
    )


def test_conflicting_lc_and_f95_matches_are_ambiguous():
    lc_url = "https://lewdcorner.com/threads/21/"
    f95_url = "https://f95zone.to/threads/101/"
    add_game("LC", "", lc_url=lc_url)
    add_game("F95", "", f95_url=f95_url)
    backup = base_backup(
        [{"metadata": {"title": "Conflicting", "f95_url": f95_url, "lc_url": lc_url}}]
    )
    result = apply_library_backup(backup, {"sections": [SECTION_METADATA]})
    assert result["ambiguous"] == result["skipped"] == 1
    assert {game["title"] for game in get_all_games()} == {"LC", "F95"}


def test_manual_backup_with_matching_uid_keeps_thread_conflict_ambiguous(tmp_path):
    lc_url = "https://lewdcorner.com/threads/21/"
    f95_url = "https://f95zone.to/threads/101/"
    lc_id = add_game("LC", "", lc_url=lc_url)
    add_game("F95", "", f95_url=f95_url)
    before = get_all_games()
    uid = next(game for game in before if game["id"] == lc_id)["sync_uid"]
    backup = base_backup(
        [
            {
                "uid": uid,
                "metadata": {
                    "title": "Conflicting",
                    "f95_url": f95_url,
                    "lc_url": lc_url,
                },
            }
        ]
    )
    path = write_backup(tmp_path / "conflicting.json", backup)

    api = Api()
    preview = api.inspect_library_backup(str(path))
    assert preview["counts"]["ambiguous_games"] == 1
    assert preview["counts"]["matched_games"] == 0
    result = api.import_library_backup(str(path), {"sections": [SECTION_METADATA]})
    assert result["ambiguous"] == result["skipped"] == 1
    assert get_all_games() == before


@pytest.mark.parametrize("mirror", [False, True])
def test_sync_uid_match_wins_over_thread_conflict(mirror):
    lc_url = "https://lewdcorner.com/threads/21/"
    f95_url = "https://f95zone.to/threads/101/"
    lc_id = add_game("LC", "", lc_url=lc_url)
    f95_id = add_game("F95", "/games/f95/run.sh", f95_url=f95_url)
    uid = next(game for game in get_all_games() if game["id"] == lc_id)["sync_uid"]
    backup = base_backup(
        [
            {
                "uid": uid,
                "metadata": {"title": "Synced", "f95_url": f95_url, "lc_url": lc_url},
            }
        ]
    )
    result = apply_library_backup(
        backup, {"sections": [SECTION_METADATA]}, mirror=mirror, sync=True
    )
    assert result["updated"] == 1
    assert result["ambiguous"] == result["skipped"] == result["deleted"] == 0
    games = {game["id"]: game for game in get_all_games()}
    assert len(games) == 2
    assert games[lc_id]["title"] == "Synced"
    assert games[lc_id]["lc_url"] == lc_url
    # The F95 thread stays with the game that already owns it.
    assert games[lc_id]["f95_url"] == ""
    assert games[f95_id]["f95_url"] == f95_url
    assert games[f95_id]["exe_path"] == "/games/f95/run.sh"


def test_legacy_backup_restores_f95_latest_as_an_undated_version():
    backup = base_backup(
        [
            {
                "metadata": {
                    "title": "Legacy F95 game",
                    "f95_url": "https://f95zone.to/threads/42/",
                    "latest_version": "0.5",
                }
            }
        ]
    )
    result = apply_library_backup(backup, {"sections": [SECTION_METADATA]})
    assert result["created"] == 1
    (restored,) = get_all_games()
    assert restored["f95_latest_version"] == restored["latest_version"] == "0.5"
    assert restored["latest_site"] == "f95"
    assert restored["f95_latest_at"] == ""


def test_thread_states_backup_round_trip_and_older_backup(tmp_path):
    ids = [
        add_game(
            f"State {i}", "", f95_url=f"https://f95zone.to/threads/state.{500 + i}/"
        )
        for i in range(3)
    ]
    from core.database import get_game, update_game

    update_game(ids[1], {"thread_onhold": 1, "thread_abandoned": 0})
    update_game(ids[2], {"thread_onhold": 0, "thread_abandoned": 1})
    api = Api()
    exported = api.export_library_backup(destination_path=str(tmp_path / "states.json"))
    path = Path(str(exported["path"]))
    backup = json.loads(path.read_text(encoding="utf-8"))
    by_title = {game["metadata"]["title"]: game["metadata"] for game in backup["games"]}
    assert (
        by_title["State 0"]["thread_onhold"],
        by_title["State 0"]["thread_abandoned"],
    ) == (None, None)
    assert (
        by_title["State 1"]["thread_onhold"],
        by_title["State 1"]["thread_abandoned"],
    ) == (1, 0)
    assert (
        by_title["State 2"]["thread_onhold"],
        by_title["State 2"]["thread_abandoned"],
    ) == (0, 1)

    # Overwrite import restores every value, including unknown.
    update_game(ids[0], {"thread_onhold": 1, "thread_abandoned": 1})
    update_game(ids[1], {"thread_onhold": None, "thread_abandoned": None})
    assert api.import_library_backup(str(path), {"sections": [SECTION_METADATA]})[
        "success"
    ]
    states = [
        (get_game(i)["thread_onhold"], get_game(i)["thread_abandoned"]) for i in ids
    ]
    assert states == [(None, None), (1, 0), (0, 1)]

    # A backup made before these states existed keeps the stored values.
    for game in backup["games"]:
        del game["metadata"]["thread_onhold"]
        del game["metadata"]["thread_abandoned"]
    path.write_text(json.dumps(backup), encoding="utf-8")
    assert api.import_library_backup(str(path), {"sections": [SECTION_METADATA]})[
        "success"
    ]
    assert [
        (get_game(i)["thread_onhold"], get_game(i)["thread_abandoned"]) for i in ids
    ] == states

    # The same older backup gives unknown states to new games.
    with closing(get_connection()) as conn:
        conn.execute("DELETE FROM games")
        conn.commit()
    assert api.import_library_backup(str(path), {"sections": [SECTION_METADATA]})[
        "success"
    ]
    assert {(g["thread_onhold"], g["thread_abandoned"]) for g in get_all_games()} == {
        (None, None)
    }


def _general_backup(general: dict[str, object]) -> dict[str, object]:
    backup = base_backup([])
    backup["selected_sections"] = [SECTION_SETTINGS_GENERAL]
    backup["settings"] = {"general": general}
    return backup


@pytest.mark.parametrize(
    ("old", "mode"), [("0", "auto"), ("1", "yes"), (False, "auto"), (True, "yes")]
)
def test_old_backup_lc_plus_maps_to_the_mode(old, mode):
    update_setting("lc_plus_mode", "no")
    apply_library_backup(
        _general_backup({"lc_plus": old}), {"sections": [SECTION_SETTINGS_GENERAL]}
    )
    assert get_setting("lc_plus_mode") == mode
    assert get_setting("lc_plus") == ("1" if mode == "yes" else "0")


def test_backup_lc_plus_mode_wins_and_unknown_is_auto():
    apply_library_backup(
        _general_backup({"lc_plus": "1", "lc_plus_mode": "no"}),
        {"sections": [SECTION_SETTINGS_GENERAL]},
    )
    assert (get_setting("lc_plus_mode"), get_setting("lc_plus")) == ("no", "0")
    apply_library_backup(
        _general_backup({"lc_plus_mode": "sometimes"}),
        {"sections": [SECTION_SETTINGS_GENERAL]},
    )
    assert get_setting("lc_plus_mode") == "auto"


def test_export_keeps_the_lc_plus_mode_but_not_the_detected_tier():
    update_setting("lc_plus_mode", "auto")
    update_setting("lc_plus_detected", "plus")
    update_setting("lc_plus_detected_at", "2026-11-19T10:00:00Z")
    general = build_library_backup({"sections": [SECTION_SETTINGS_GENERAL]})[
        "settings"
    ]["general"]
    assert general["lc_plus_mode"] == "auto"
    assert "lc_plus_detected" not in general and "lc_plus_detected_at" not in general
    assert "plus" not in json.dumps(general).replace("lc_plus", "")


def test_restore_maps_engine_other_to_others():
    backup = base_backup([{"metadata": {"title": "LC game", "engine": "Other"}}])
    assert (
        apply_library_backup(backup, {"sections": [SECTION_METADATA]})["created"] == 1
    )
    assert get_all_games()[0]["engine"] == "Others"


def test_onboarding_export_includes_state_and_excludes_step():
    update_setting("onboarding", "done")
    update_setting("onboarding_step", "extension")
    general = build_library_backup({"sections": [SECTION_SETTINGS_GENERAL]})[
        "settings"
    ]["general"]
    assert general["onboarding"] == "done"
    assert "onboarding_step" not in json.dumps(general)
    sync = build_sync_backup("2026-11-26T10:00:00Z", "device-a")
    assert sync["settings"]["general"]["onboarding"] == "done"
    assert "onboarding_step" not in json.dumps(sync)


@pytest.mark.parametrize("merge_mode", ["overwrite", "fill_missing"])
@pytest.mark.parametrize("mirror", [False, True])
@pytest.mark.parametrize("incoming", ["done", "skipped"])
def test_onboarding_import_marks_unfinished_device_finished(
    merge_mode, mirror, incoming
):
    update_setting("onboarding", "")
    apply_library_backup(
        _general_backup({"onboarding": incoming}),
        {"sections": [SECTION_SETTINGS_GENERAL], "merge_mode": merge_mode},
        mirror=mirror,
    )
    assert get_setting("onboarding") == incoming


@pytest.mark.parametrize("merge_mode", ["overwrite", "fill_missing"])
@pytest.mark.parametrize("mirror", [False, True])
@pytest.mark.parametrize("local", ["done", "skipped"])
@pytest.mark.parametrize("incoming", ["", "done", "skipped", "invalid", None, True])
def test_onboarding_import_never_clears_or_changes_finished_state(
    merge_mode, mirror, local, incoming
):
    update_setting("onboarding", local)
    apply_library_backup(
        _general_backup({"onboarding": incoming}),
        {"sections": [SECTION_SETTINGS_GENERAL], "merge_mode": merge_mode},
        mirror=mirror,
    )
    assert get_setting("onboarding") == local


@pytest.mark.parametrize("mirror", [False, True])
@pytest.mark.parametrize("incoming", ["", "   ", "in-progress", 123, True, None])
def test_onboarding_import_ignores_blank_or_invalid_values(mirror, incoming):
    update_setting("onboarding", "")
    apply_library_backup(
        _general_backup({"onboarding": incoming}),
        {"sections": [SECTION_SETTINGS_GENERAL]},
        mirror=mirror,
    )
    assert get_setting("onboarding") == ""


def test_source_choices_backup_round_trip_defaults_and_excludes_state():
    game_id = add_game(
        "Source Choice Game",
        "/games/choice.exe",
        f95_url="https://f95zone.to/threads/choice.901/",
    )
    assert game_id is not None
    update_game(
        game_id,
        {"primary_source": "dlsite", "ignored_sources": ["vndb:v100", "ryuugames:99"]},
    )
    with closing(get_connection()) as conn:
        conn.execute(
            """
            INSERT INTO game_source_state
                (game_id, source, external_id, origin, field_values, values_at, latest_version)
            VALUES (?, 'ryuugames', '99', 'own', '{"developer":"SECRET_STATE_DEV"}', '2026-01-01T00:00:00Z', '9.9')
            """,
            (game_id,),
        )
        conn.commit()

    backup = build_library_backup({"sections": [SECTION_METADATA]})
    serialized = json.dumps(backup)
    assert "SECRET_STATE_DEV" not in serialized
    assert "game_source_state" not in serialized
    meta = backup["games"][0]["metadata"]
    assert meta["primary_source"] == "dlsite"
    assert meta["ignored_sources"] == ["vndb:v100", "ryuugames:99"]

    # Import into a clean library restores both columns.
    with closing(get_connection()) as conn:
        conn.execute("DELETE FROM games")
        conn.commit()
    assert (
        apply_library_backup(backup, {"sections": [SECTION_METADATA]})["created"] == 1
    )
    restored = get_all_games()[0]
    assert restored["primary_source"] == "dlsite"
    assert restored["ignored_sources"] == ["vndb:v100", "ryuugames:99"]

    # A backup without primary_source / ignored_sources imports with defaults.
    old_backup = base_backup(
        [{"metadata": {"title": "Old Format Game", "developer": "Old Dev"}}]
    )
    assert (
        apply_library_backup(old_backup, {"sections": [SECTION_METADATA]})["created"]
        == 1
    )
    by_title = {game["title"]: game for game in get_all_games()}
    assert by_title["Old Format Game"]["primary_source"] == ""
    assert by_title["Old Format Game"]["ignored_sources"] == []


DLSITE_RJ01 = "https://www.dlsite.com/maniax/work/=/product_id/RJ01000001.html"


def _local(title: str, f95: str = "", links: tuple[str, ...] = ()) -> int:
    from core.database import replace_game_links

    game_id = add_game(title, "", f95_url=f95)
    assert game_id is not None
    if links:
        replace_game_links(game_id, "page", [{"url": url} for url in links])
    return game_id


def _imported(title: str, f95: str = "", links: tuple[str, ...] = ()) -> dict:
    return {
        "metadata": {
            "title": title,
            "f95_url": f95,
            "links": [{"url": url} for url in links],
        }
    }


def test_equal_identities_f95_match_with_no_other_identity_elsewhere():
    from core.library_backup import _match_imported_game

    game_a = _local("A", "https://f95zone.to/threads/a.100/")
    result = _match_imported_game(
        _imported("A", "https://f95zone.to/threads/a.100/", (DLSITE_RJ01,)),
        get_all_games(),
    )
    assert (result["status"], result["local_id"], result["match_type"]) == (
        "matched",
        game_a,
        "f95_url",
    )


@pytest.mark.parametrize("local_f95", ["", "https://f95zone.to/threads/a.100/"])
def test_equal_identities_store_link_matches_before_title(local_f95):
    from core.library_backup import _match_imported_game

    game_b = _local("Local title", local_f95, (DLSITE_RJ01,))
    _local("Imported title")
    imported_f95 = local_f95 or ""
    result = _match_imported_game(
        _imported("Imported title", imported_f95, (DLSITE_RJ01,)), get_all_games()
    )
    assert result["status"] == "matched"
    assert result["local_id"] == game_b
    assert result["match_type"] == ("f95_url" if local_f95 else "link:dlsite")


@pytest.mark.parametrize(
    ("local_f95", "allowed"),
    [
        ("https://f95zone.to/threads/local.100/", True),
        ("https://f95zone.to/threads/local.200/", False),
        ("", True),
    ],
)
def test_import_store_link_matching_agrees_with_add_for_f95(local_f95, allowed):
    from core.database import link_match_allowed
    from core.library_backup import _match_imported_game

    game_id = _local("Local", local_f95, (DLSITE_RJ01,))
    games = get_all_games()
    incoming = "https://f95zone.to/threads/incoming.100/"
    result = _match_imported_game(
        _imported("Incoming", incoming, (DLSITE_RJ01,)), games
    )
    assert link_match_allowed(games[0], incoming, "") is allowed
    assert result["status"] == ("matched" if allowed else "new")
    assert result.get("local_id") == (game_id if allowed else None)


def test_equal_identities_pointing_at_different_games_are_ambiguous(tmp_path):
    from core.library_backup import _match_imported_game

    game_a = _local("A", "https://f95zone.to/threads/a.100/")
    game_b = _local("B", "", (DLSITE_RJ01,))
    imported = _imported("A", "https://f95zone.to/threads/a.100/", (DLSITE_RJ01,))
    result = _match_imported_game(imported, get_all_games())
    assert result["status"] == "ambiguous"
    assert result["candidate_ids"] == sorted([game_a, game_b])
    # The import preview and the result report it; nothing merges.
    payload = base_backup([imported])
    path = tmp_path / "ambiguous.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    preview = Api().inspect_library_backup(str(path))
    assert preview["counts"]["ambiguous_games"] == 1
    applied = apply_library_backup(payload, {"sections": [SECTION_METADATA]})
    assert (applied["ambiguous"], applied["updated"], applied["created"]) == (1, 0, 0)
    assert {game["title"] for game in get_all_games()} == {"A", "B"}


def test_equal_identities_title_fallback_only_without_identity_match():
    from core.library_backup import _match_imported_game

    _local("Lonely", "https://f95zone.to/threads/lonely.300/")
    by_title = add_game("Same", "", developer="Dev")
    imported = _imported("Same")
    imported["metadata"]["developer"] = "Dev"
    imported["metadata"]["links"] = [{"url": "https://vndb.org/v9"}]
    result = _match_imported_game(imported, get_all_games())
    assert (result["status"], result["local_id"]) == ("matched", by_title)
    assert result["match_type"] == "title_developer"


def _two_games_on_one_store_link(with_uids: bool) -> tuple[int, list[dict]]:
    """Local game A with DLsite RJ01, and two imported games with that code."""
    game_a = _local("Game", "", (DLSITE_RJ01,))
    first = _imported("Game", "", (DLSITE_RJ01,))
    second = _imported("Game Deluxe", "", (DLSITE_RJ01,))
    if with_uids:
        first["uid"] = "1" * 32
        second["uid"] = "2" * 32
    return game_a, [first, second]


@pytest.mark.parametrize("with_uids", [False, True])
def test_two_imported_games_with_one_store_link_stay_two_games(with_uids: bool):
    from core.library_backup import _build_import_plan, _match_imported_game

    game_a, games = _two_games_on_one_store_link(with_uids)
    # Each game alone matches A by the store link ...
    for game in games:
        alone = _match_imported_game(game, get_all_games())
        assert (alone["status"], alone["local_id"]) == ("matched", game_a)
    # ... so the duplicate-claim step decides: one keeps A, the other is new
    # (a library can hold two games with one DLsite code), as in wLib 1.1.0.
    plan = _build_import_plan(base_backup(games), sync=False)
    assert sorted(str(item["status"]) for item in plan) == ["matched", "new"]
    result = apply_library_backup(base_backup(games), {"sections": [SECTION_METADATA]})
    assert (result["updated"], result["created"]) == (1, 1)
    assert sorted(game["title"] for game in get_all_games()) == [
        "Game",
        "Game Deluxe",
    ]


def test_store_link_claim_loses_a_row_a_thread_keeps_without_uids():
    from core.library_backup import _build_import_plan

    game_a = _local("Local A", "", (DLSITE_RJ01,))
    update_game(game_a, {"lc_url": "https://lewdcorner.com/threads/5/"})
    by_thread = {
        "metadata": {"title": "Via LC", "lc_url": "https://lewdcorner.com/threads/5/"}
    }
    by_link = _imported("Via DLsite", "", (DLSITE_RJ01,))
    plan = _build_import_plan(base_backup([by_thread, by_link]), sync=False)
    assert [item["status"] for item in plan] == ["matched", "new"]
    assert plan[0]["local_id"] == game_a
    result = apply_library_backup(
        base_backup([by_thread, by_link]), {"sections": [SECTION_METADATA]}
    )
    assert (result["updated"], result["created"]) == (1, 1)
    assert sorted(game["title"] for game in get_all_games()) == [
        "Via DLsite",
        "Via LC",
    ]


def test_series_export_import_and_missing_keys():
    from core.database import get_game
    from core.library_backup import build_library_backup

    saga = add_game("Saga One", "/saga/one.exe")
    plain = add_game("Plain", "/plain.exe")
    update_game(saga, {"series": "Saga", "series_order": "1"})
    exported = build_library_backup({"sections": list(SYNC_SECTIONS)})
    states = {g["metadata"]["title"]: g["user_state"] for g in exported["games"]}
    assert states["Saga One"]["series"] == "Saga"
    assert states["Saga One"]["series_order"] == "1"
    # Written also when empty, so a cleared series reaches other devices.
    assert states["Plain"]["series"] == "" and states["Plain"]["series_order"] == ""

    # A file from wLib 1.1.0 has no series keys: the local values stay.
    old_file = base_backup(
        [{"metadata": {"title": "Saga One"}, "user_state": {"rating": "8"}}]
    )
    _ = apply_library_backup(old_file, {"sections": list(SYNC_SECTIONS)})
    game = get_game(saga) or {}
    assert (game["series"], game["series_order"]) == ("Saga", "1")
    assert game["rating"] == "8"

    # An empty value clears; a long name is cut, never refused.
    _ = apply_library_backup(
        base_backup(
            [
                {
                    "metadata": {"title": "Saga One"},
                    "user_state": {"series": "", "series_order": ""},
                },
                {
                    "metadata": {"title": "Plain"},
                    "user_state": {"series": "n" * 90, "series_order": "o" * 30},
                },
            ]
        ),
        {"sections": list(SYNC_SECTIONS)},
    )
    game = get_game(saga) or {}
    assert (game["series"], game["series_order"]) == ("", "")
    plain_game = get_game(plain) or {}
    assert plain_game["series"] == "n" * 80
    assert plain_game["series_order"] == "o" * 20


def _command_backup(games, paths=None):
    backup = base_backup(games)
    if paths is not None:
        backup["settings"] = {"paths": paths}
    return backup


def test_imported_commands_wait_for_review():
    from core.database import get_game, get_setting

    same = add_game("Same", "/same.exe")
    changed = add_game("Changed", "/changed.exe")
    update_game(
        same, {"post_exit_command": "notify-send done"}, allow_launch_commands=True
    )
    update_game(changed, {"pre_launch_command": "old"}, allow_launch_commands=True)
    update_setting("post_exit_command", "notify-send all")
    sections = ["metadata", "launch_config", "settings_paths"]

    result = apply_library_backup(
        _command_backup(
            [
                {
                    "metadata": {"title": "Same"},
                    "launch_config": {"post_exit_command": "notify-send done"},
                },
                {
                    "metadata": {"title": "Changed"},
                    "launch_config": {
                        "pre_launch_command": "rclone sync remote:saves %game_dir%/save",
                        "post_exit_command": "",
                    },
                },
                {
                    "metadata": {"title": "New Game"},
                    "launch_config": {"post_exit_command": "notify-send\nnew"},
                },
            ],
            {
                "pre_launch_command": "notify-send before",
                "post_exit_command": "notify-send all",
            },
        ),
        {"sections": sections},
    )

    assert result["launch_commands_to_review"] == 3
    same_game = get_game(same) or {}
    assert same_game["launch_commands_review"] == 0
    changed_game = get_game(changed) or {}
    assert (
        changed_game["pre_launch_command"] == "rclone sync remote:saves %game_dir%/save"
    )
    assert changed_game["launch_commands_review"] == 1
    new_game = next(g for g in get_all_games() if g["title"] == "New Game")
    assert new_game["post_exit_command"] == "notify-send new"
    assert new_game["launch_commands_review"] == 1
    assert get_setting("pre_launch_command") == "notify-send before"
    assert get_setting("launch_commands_review") == "1"


def test_a_backup_without_commands_keeps_them_and_marks_nothing():
    from core.database import get_game, get_setting

    game_id = add_game("Kept", "/kept.exe")
    update_game(
        game_id, {"pre_launch_command": "notify-send hi"}, allow_launch_commands=True
    )
    update_setting("pre_launch_command", "notify-send all")
    result = apply_library_backup(
        _command_backup(
            [
                {
                    "metadata": {"title": "Kept"},
                    "launch_config": {"launch_mode": "native"},
                }
            ],
            {"proton_path": ""},
        ),
        {"sections": ["metadata", "launch_config", "settings_paths"]},
    )
    assert result["launch_commands_to_review"] == 0
    game = get_game(game_id) or {}
    assert game["pre_launch_command"] == "notify-send hi"
    assert game["launch_commands_review"] == 0
    assert get_setting("pre_launch_command") == "notify-send all"
    assert get_setting("launch_commands_review") in (None, "", "0")


def test_allow_launch_commands_bridge():
    from core.database import get_game, get_setting

    api = Api()
    game_id = add_game("Allowed", "/allowed.exe")
    update_game(
        game_id,
        {"pre_launch_command": "x", "launch_commands_review": 1},
        allow_launch_commands=True,
    )
    update_setting("launch_commands_review", "1")
    assert api.allow_launch_commands(game_id) == {
        "success": True,
        "changed_game_ids": [game_id],
    }
    assert (get_game(game_id) or {})["launch_commands_review"] == 0
    assert get_setting("launch_commands_review") == "1"
    assert api.allow_launch_commands(None) == {"success": True}
    assert get_setting("launch_commands_review") == "0"
    assert api.allow_launch_commands(99999)["error_code"] == "game_not_found"
    assert api.allow_launch_commands(True)["error_code"] == "game_not_found"


def test_clear_launch_commands_bridge():
    from core.database import get_game, get_setting

    api = Api()
    game_id = add_game("Cleared", "/cleared.exe")
    update_game(
        game_id,
        {
            "pre_launch_command": "x",
            "post_exit_command": "y",
            "launch_commands_review": 1,
        },
        allow_launch_commands=True,
    )
    update_setting("pre_launch_command", "a")
    update_setting("launch_commands_review", "1")
    assert api.clear_launch_commands(game_id) == {
        "success": True,
        "changed_game_ids": [game_id],
    }
    game = get_game(game_id) or {}
    assert (game["pre_launch_command"], game["post_exit_command"]) == ("", "")
    assert game["launch_commands_review"] == 0
    assert api.clear_launch_commands(None) == {"success": True}
    assert get_setting("pre_launch_command") == ""
    assert get_setting("launch_commands_review") == "0"
    assert api.clear_launch_commands("x")["error_code"] == "game_not_found"


def test_external_import_never_sets_commands():
    from core.library_backup import EXTERNAL_IMPORT_SECTIONS, SECTION_LAUNCH_CONFIG

    assert SECTION_LAUNCH_CONFIG not in EXTERNAL_IMPORT_SECTIONS


def test_ownership_backup_export_import_and_legacy_fallback(tmp_path):
    from contextlib import closing
    from core.database import get_all_games, get_connection, get_game
    from core.library_backup import (
        BACKUP_FORMAT,
        SECTION_METADATA,
        SECTION_USER_STATE,
        apply_library_backup,
        build_library_backup,
    )

    legacy_installed_id = add_game(
        "Legacy Installed",
        "/games/legacy/game.exe",
        "https://f95zone.to/threads/legacy-inst.9001/",
    )
    pathless_owned_id = add_game(
        "Pathless Owned",
        "",
        "https://f95zone.to/threads/pathless-owned.9002/",
        ownership="owned",
    )
    unknown_id = add_game(
        "Unknown Game",
        "/games/unknown/game.exe",
        "https://f95zone.to/threads/unknown-game.9003/",
        ownership="unknown",
    )
    # Simulate a pre-upgrade row whose raw ownership column is unset ''.
    with closing(get_connection()) as conn:
        conn.execute(
            "UPDATE games SET ownership = '' WHERE id = ?", (legacy_installed_id,)
        )
        conn.commit()

    # Export without executable_paths must resolve legacy ownership before path omission.
    backup = build_library_backup({"sections": [SECTION_METADATA, SECTION_USER_STATE]})
    by_title = {g["metadata"]["title"]: g for g in backup["games"]}
    assert by_title["Legacy Installed"]["user_state"]["ownership"] == "owned"
    assert "executable_paths" not in by_title["Legacy Installed"]
    assert by_title["Pathless Owned"]["user_state"]["ownership"] == "owned"
    assert by_title["Unknown Game"]["user_state"]["ownership"] == "unknown"

    # Older backup with missing or invalid ownership preserves existing choices.
    legacy_payload = {
        "format": BACKUP_FORMAT,
        "format_version": 1,
        "exported_at": "2026-01-01T00:00:00Z",
        "selected_sections": ["user_state", "executable_paths"],
        "games": [
            {
                "metadata": {
                    "title": "Pathless Owned",
                    "f95_url": "https://f95zone.to/threads/pathless-owned.9002/",
                },
                "user_state": {"play_status": "Completed"},
                "executable_paths": {"exe_path": ""},
            },
            {
                "metadata": {
                    "title": "Unknown Game",
                    "f95_url": "https://f95zone.to/threads/unknown-game.9003/",
                },
                "user_state": {"ownership": "invalid_value", "play_status": "Playing"},
                "executable_paths": {"exe_path": ""},
            },
            {
                "metadata": {
                    "title": "New Legacy Installed",
                    "f95_url": "https://f95zone.to/threads/new-legacy-inst.9004/",
                },
                "user_state": {"play_status": "Not Started"},
                "executable_paths": {"exe_path": "/games/new/game.exe"},
            },
            {
                "metadata": {
                    "title": "New Legacy Pathless",
                    "f95_url": "https://f95zone.to/threads/new-legacy-pathless.9005/",
                },
                "user_state": {"play_status": "Not Started"},
                "executable_paths": {"exe_path": ""},
            },
        ],
    }
    apply_library_backup(legacy_payload)
    assert get_game(pathless_owned_id)["ownership"] == "owned"
    assert get_game(unknown_id)["ownership"] == "unknown"

    all_by_title = {str(g["title"]): g for g in get_all_games()}
    assert all_by_title["New Legacy Installed"]["ownership"] == "owned"
    assert all_by_title["New Legacy Pathless"]["ownership"] == "wishlist"
    # Newly imported legacy rows are materialized in SQLite too.
    assert (
        get_game(int(str(all_by_title["New Legacy Installed"]["id"])))["ownership"]
        == "owned"
    )
    assert (
        get_game(int(str(all_by_title["New Legacy Pathless"]["id"])))["ownership"]
        == "wishlist"
    )

    # Fill-missing import preserves explicit Unknown and Owned.
    overwrite_attempt = {
        "format": BACKUP_FORMAT,
        "format_version": 1,
        "exported_at": "2026-01-02T00:00:00Z",
        "selected_sections": ["user_state"],
        "games": [
            {
                "metadata": {
                    "title": "Unknown Game",
                    "f95_url": "https://f95zone.to/threads/unknown-game.9003/",
                },
                "user_state": {"ownership": "wishlist"},
            }
        ],
    }
    apply_library_backup(overwrite_attempt, merge_mode="fill_missing")
    assert get_game(unknown_id)["ownership"] == "unknown"


def test_filter_presets_legacy_wishlist_and_ownership_survive_backup_and_sync():
    from core.database import get_library_filter_presets, update_setting
    from core.library_backup import (
        BACKUP_FORMAT,
        SECTION_SETTINGS_GENERAL,
        apply_library_backup,
        build_library_backup,
    )

    legacy_presets = [
        {
            "name": "Wanted RP",
            "filterInstallState": "wishlist",
            "filterStatuses": ["Not Started"],
            "filterSources": ["f95"],
            "sortBy": "rating",
            "sortDir": "desc",
            "orGroups": [
                {
                    "filterOwnership": "owned",
                    "filterInstallState": "not_installed",
                    "filterSources": ["dlsite"],
                }
            ],
        }
    ]
    payload = {
        "format": BACKUP_FORMAT,
        "format_version": 1,
        "exported_at": "2026-01-01T00:00:00Z",
        "selected_sections": [SECTION_SETTINGS_GENERAL],
        "games": [],
        "settings": {"general": {"library_filter_presets": json.dumps(legacy_presets)}},
    }
    apply_library_backup(payload)
    stored = get_library_filter_presets()
    assert len(stored) == 1
    assert stored[0]["filterOwnership"] == "wishlist"
    assert stored[0]["filterInstallState"] == ""
    assert stored[0]["filterStatuses"] == ["Not Started"]
    assert stored[0]["filterSources"] == ["f95"]
    assert stored[0]["orGroups"][0]["filterOwnership"] == "owned"
    assert stored[0]["orGroups"][0]["filterInstallState"] == "not_installed"
    assert stored[0]["orGroups"][0]["filterSources"] == ["dlsite"]

    # Round-trip export preserves both groups and independent ownership/install state.
    exported = build_library_backup({"sections": [SECTION_SETTINGS_GENERAL]})
    update_setting("library_filter_presets", "[]")
    apply_library_backup(exported)
    reloaded = get_library_filter_presets()
    assert reloaded == stored


def test_manual_details_round_trip_merge_rules_absent_keys_and_omitted_paths(
    tmp_path, monkeypatch
):
    from core.library_backup import (
        SECTION_USER_STATE,
        apply_library_backup,
        build_library_backup,
    )

    db_source = str(tmp_path / "source.db")
    db_target = str(tmp_path / "target.db")
    monkeypatch.setattr("core.database.DB_PATH", db_source)
    init_db()

    gid = add_game(
        "Manual Saga",
        "/games/manual-saga/run.sh",
        developer="Indie Dev",
        engine="Ren'Py",
        version="1.2",
        ownership="owned",
    )
    assert gid is not None
    update_game(
        gid,
        {
            "original_title": "手動サーガ",
            "publisher": "Indie Pub",
            "release_date": "2024-02-29",
            "language": "Japanese, English",
            "translation_status": "fan",
            "development_status": "ongoing",
            "overview": "Hand-written description.",
            "user_screenshots": [
                "https://cdn.example.com/s1.png",
                "https://cdn.example.com/s2.webp",
            ],
            "rating_story": 5,
            "progress": "Chapter 2 note",
        },
    )
    source_uid = str(get_all_games()[0]["sync_uid"])

    # Export without executable_paths (portable details only).
    exported = build_library_backup({"sections": [SECTION_USER_STATE]})
    assert "executable_paths" not in exported["games"][0]

    # Clean restore on fresh device: manual details survive and entry is uninstalled.
    monkeypatch.setattr("core.database.DB_PATH", db_target)
    init_db()
    restored_res = apply_library_backup(exported)
    assert (restored_res["created"], restored_res["updated"]) == (1, 0)
    restored = get_all_games()[0]
    assert restored["sync_uid"] == source_uid
    assert restored["exe_path"] == ""
    assert restored["ownership"] == "owned"
    assert restored["original_title"] == "手動サーガ"
    assert restored["publisher"] == "Indie Pub"
    assert restored["release_date"] == "2024-02-29"
    assert restored["language"] == "Japanese, English"
    assert restored["translation_status"] == "fan"
    assert restored["development_status"] == "ongoing"
    assert restored["overview"] == "Hand-written description."
    assert restored["user_screenshots"] == [
        "https://cdn.example.com/s1.png",
        "https://cdn.example.com/s2.webp",
    ]
    assert restored["rating_story"] == 5.0
    assert restored["progress"] == "Chapter 2 note"

    # Older backup without the five new keys never erases local manual details.
    older = json.loads(json.dumps(exported))
    for key in (
        "publisher",
        "release_date",
        "translation_status",
        "development_status",
        "user_screenshots",
    ):
        older["games"][0]["metadata"].pop(key, None)
    apply_library_backup(older, merge_mode="overwrite")
    after_old = get_all_games()[0]
    assert after_old["publisher"] == "Indie Pub"
    assert after_old["release_date"] == "2024-02-29"
    assert after_old["translation_status"] == "fan"
    assert after_old["development_status"] == "ongoing"
    assert after_old["user_screenshots"] == [
        "https://cdn.example.com/s1.png",
        "https://cdn.example.com/s2.webp",
    ]

    # Fill-missing keeps populated fields and fills cleared ones (including empty list).
    local_id = int(str(after_old["id"]))
    update_game(local_id, {"publisher": "", "user_screenshots": []})
    incoming = json.loads(json.dumps(exported))
    incoming["games"][0]["metadata"]["publisher"] = "Filled Pub"
    incoming["games"][0]["metadata"]["release_date"] = "2025-01-01"
    incoming["games"][0]["metadata"]["user_screenshots"] = [
        "https://cdn.example.com/filled.png"
    ]
    apply_library_backup(incoming, merge_mode="fill_missing")
    after_fill = get_all_games()[0]
    assert after_fill["publisher"] == "Filled Pub"
    assert after_fill["release_date"] == "2024-02-29"
    assert after_fill["user_screenshots"] == ["https://cdn.example.com/filled.png"]

    # Overwrite replaces all present manual fields.
    apply_library_backup(incoming, merge_mode="overwrite")
    after_overwrite = get_all_games()[0]
    assert after_overwrite["release_date"] == "2025-01-01"


def test_duplicate_titles_export_without_paths_clean_restore_second_sync_and_legacy_ambiguous(
    tmp_path, monkeypatch
):
    from core.library_backup import (
        SECTION_USER_STATE,
        apply_library_backup,
        build_library_backup,
        build_sync_backup,
        inspect_library_backup,
    )

    db_a = str(tmp_path / "device_a.db")
    db_b = str(tmp_path / "device_b.db")

    monkeypatch.setattr("core.database.DB_PATH", db_a)
    init_db()
    id_1 = add_game("Duplicate Title", "/games/dup1/game.sh", ownership="owned")
    id_2 = add_game("Duplicate Title", "/games/dup2/game.sh", ownership="wishlist")
    assert id_1 is not None and id_2 is not None
    update_game(
        id_1,
        {
            "progress": "Notes for original release",
            "publisher": "Pub Alpha",
            "release_date": "2022-05-10",
        },
    )
    update_game(
        id_2,
        {
            "progress": "Notes for remake",
            "publisher": "Pub Beta",
            "release_date": "2025-08-20",
        },
    )
    a_by_id = {int(str(g["id"])): g for g in get_all_games()}
    uid_1 = str(a_by_id[id_1]["sync_uid"])
    uid_2 = str(a_by_id[id_2]["sync_uid"])
    assert uid_1 and uid_2 and uid_1 != uid_2

    # 1. Export without executable paths.
    backup_file = tmp_path / "dup-no-paths.json"
    exported = build_library_backup({"sections": [SECTION_USER_STATE]})
    write_backup(backup_file, exported)
    assert all("executable_paths" not in g for g in exported["games"])

    # 2. Clean restore on fresh Device B.
    monkeypatch.setattr("core.database.DB_PATH", db_b)
    init_db()
    restored = apply_library_backup(exported)
    assert (restored["created"], restored["updated"], restored["ambiguous"]) == (
        2,
        0,
        0,
    )
    b_by_uid = {str(g["sync_uid"]): g for g in get_all_games()}
    assert set(b_by_uid) == {uid_1, uid_2}
    assert b_by_uid[uid_1]["exe_path"] == ""
    assert b_by_uid[uid_1]["ownership"] == "owned"
    assert b_by_uid[uid_1]["progress"] == "Notes for original release"
    assert b_by_uid[uid_1]["publisher"] == "Pub Alpha"
    assert b_by_uid[uid_2]["exe_path"] == ""
    assert b_by_uid[uid_2]["ownership"] == "wishlist"
    assert b_by_uid[uid_2]["progress"] == "Notes for remake"
    assert b_by_uid[uid_2]["publisher"] == "Pub Beta"

    # 3. Edit one copy on Device A and run a second sync onto Device B.
    monkeypatch.setattr("core.database.DB_PATH", db_a)
    update_game(id_1, {"progress": "Notes for original release — updated"})
    sync_payload = build_sync_backup("2026-12-16T12:00:00Z", "device-a")

    monkeypatch.setattr("core.database.DB_PATH", db_b)
    synced = apply_library_backup(
        sync_payload, {"sections": ["metadata", "user_state"]}, sync=True
    )
    assert (synced["created"], synced["updated"], synced["ambiguous"]) == (0, 2, 0)
    b_after_sync = {str(g["sync_uid"]): g for g in get_all_games()}
    assert len(b_after_sync) == 2
    assert b_after_sync[uid_1]["progress"] == "Notes for original release — updated"
    assert b_after_sync[uid_2]["progress"] == "Notes for remake"

    # 4. Legacy import (without UIDs) keeps existing ambiguous skip and report behavior.
    legacy = json.loads(backup_file.read_text(encoding="utf-8"))
    for item in legacy["games"]:
        item.pop("uid", None)
    legacy_file = tmp_path / "dup-legacy.json"
    write_backup(legacy_file, legacy)
    preview = inspect_library_backup(str(legacy_file))
    assert preview["counts"]["ambiguous_games"] == 2
    legacy_applied = apply_library_backup(legacy)
    assert (
        legacy_applied["created"],
        legacy_applied["updated"],
        legacy_applied["ambiguous"],
        legacy_applied["skipped"],
    ) == (0, 0, 2, 2)
    b_after_legacy = {str(g["sync_uid"]): g for g in get_all_games()}
    assert len(b_after_legacy) == 2
    assert b_after_legacy[uid_1]["progress"] == "Notes for original release — updated"
    assert b_after_legacy[uid_2]["progress"] == "Notes for remake"


SOURCE_LISTINGS_URL = "https://f95zone.to/threads/listing.4242/"


def _listing_game() -> int:
    game_id = add_game(
        "Listing Game", "/games/listing.exe", f95_url=SOURCE_LISTINGS_URL
    )
    assert game_id is not None
    return game_id


def _import_listings(value, *, merge_mode="overwrite", include=True):
    metadata: dict[str, object] = {
        "title": "Listing Game",
        "f95_url": SOURCE_LISTINGS_URL,
    }
    if include:
        metadata["source_listings"] = value
    return apply_library_backup(
        base_backup([{"metadata": metadata}]),
        {"sections": [SECTION_METADATA]},
        merge_mode=merge_mode,
    )


def _listings(game_id: int):
    return next(game for game in get_all_games() if game["id"] == game_id)[
        "source_listings"
    ]


def test_source_listings_export_never_chosen_choice_and_clear():
    game_id = _listing_game()
    meta = build_library_backup({"sections": [SECTION_METADATA]})["games"][0][
        "metadata"
    ]
    assert meta["source_listings"] is None
    update_game(game_id, {"source_listings": {"dlsite": "rj01748604", "f95": "1"}})
    meta = build_library_backup({"sections": [SECTION_METADATA]})["games"][0][
        "metadata"
    ]
    # F95 and LC never travel here; IDs keep their provider's form.
    assert meta["source_listings"] == {"dlsite": "RJ01748604"}
    update_game(game_id, {"source_listings": {}})
    meta = build_library_backup({"sections": [SECTION_METADATA]})["games"][0][
        "metadata"
    ]
    assert meta["source_listings"] == {}


def test_source_listings_import_keeps_choices_on_omission_and_null():
    game_id = _listing_game()
    update_game(game_id, {"source_listings": {"animesharing": "2100000"}})
    assert _import_listings(None, include=False)["updated"] == 1
    assert _listings(game_id) == {"animesharing": "2100000"}
    _import_listings(None)
    assert _listings(game_id) == {"animesharing": "2100000"}
    _import_listings("not an object")
    assert _listings(game_id) == {"animesharing": "2100000"}
    # An object with no usable entry is not a clear either.
    _import_listings({"f95": "5", "unknown": "x"})
    assert _listings(game_id) == {"animesharing": "2100000"}


def test_source_listings_import_explicit_clear_and_replace():
    game_id = _listing_game()
    update_game(game_id, {"source_listings": {"animesharing": "2100000"}})
    _import_listings({"dlsite": "RJ02"})
    assert _listings(game_id) == {"dlsite": "RJ02"}
    _import_listings({})
    assert _listings(game_id) == {}


def test_source_listings_fill_missing_keeps_an_explicit_clear():
    game_id = _listing_game()
    _import_listings({"dlsite": "RJ02"}, merge_mode="fill_missing")
    assert _listings(game_id) == {"dlsite": "RJ02"}
    update_game(game_id, {"source_listings": {}})
    _import_listings({"dlsite": "RJ03"}, merge_mode="fill_missing")
    assert _listings(game_id) == {}


def test_source_listings_round_trip_into_a_new_library():
    game_id = _listing_game()
    update_game(
        game_id,
        {"source_listings": {"dlsite": "RJ02", "animesharing": "2100000"}},
    )
    backup = build_library_backup({"sections": [SECTION_METADATA]})
    with closing(get_connection()) as conn:
        conn.execute("DELETE FROM games")
        conn.commit()
    assert (
        apply_library_backup(backup, {"sections": [SECTION_METADATA]})["created"] == 1
    )
    assert get_all_games()[0]["source_listings"] == {
        "dlsite": "RJ02",
        "animesharing": "2100000",
    }


def test_source_listings_undo_restores_never_chosen():
    game_id = _listing_game()
    update_game(game_id, {"source_listings": {"dlsite": "RJ02"}})
    update_game(game_id, {"source_listings": None})
    assert _listings(game_id) is None
    with closing(get_connection()) as conn:
        assert (
            conn.execute(
                "SELECT source_listings FROM games WHERE id = ?", (game_id,)
            ).fetchone()[0]
            == ""
        )


def test_source_health_excluded_from_backup_and_preserved_on_restore():
    from core.database import get_source_health, write_source_health

    game_id = _listing_game()
    write_source_health(
        [
            {
                "site": "lc",
                "operation": "versions",
                "state": "sign_in_required",
                "code": "lc_login_required",
                "retry_at": "",
                "game_ids": [game_id],
                "at": "2026-12-20T14:02:00Z",
            }
        ],
        bulk=True,
    )
    backup = build_library_backup(
        {
            "sections": [
                SECTION_METADATA,
                SECTION_USER_STATE,
                SECTION_LAUNCH_CONFIG,
                SECTION_SETTINGS_GENERAL,
                SECTION_SETTINGS_PATHS,
            ]
        }
    )
    serialized = json.dumps(backup)
    assert "source_health" not in serialized
    assert "lc_login_required" not in serialized
    assert "sign_in_required" not in serialized

    before = get_source_health()
    assert len(before) == 1
    assert before[0]["site"] == "lc"

    apply_library_backup(
        backup,
        {
            "sections": [
                SECTION_METADATA,
                SECTION_USER_STATE,
                SECTION_LAUNCH_CONFIG,
                SECTION_SETTINGS_GENERAL,
                SECTION_SETTINGS_PATHS,
            ]
        },
    )
    after = get_source_health()
    assert after == before


def test_version_targets_backup_round_trip_old_backup_unknown_kind_and_host_path(
    tmp_path, monkeypatch
):
    """Version target fields round-trip in backups, stay out of sync, check host paths, and handle old/future backups."""
    v08_dir = tmp_path / "Game" / "0.8"
    v08_dir.mkdir(parents=True)
    v08_exe = v08_dir / "Game.sh"
    v08_exe.write_text("#!/bin/sh\n", encoding="utf-8")

    game_id = add_game(
        "Versioned Game",
        str(tmp_path / "Game" / "0.9" / "Game.sh"),
        version="0.9",
        f95_url="https://f95zone.to/threads/ver-backup.888/",
    )
    assert game_id is not None
    add_game_launch_target(
        game_id,
        "v0.8",
        str(v08_exe),
        version="0.8",
        install_root=str(v08_dir),
        version_kind="kept",
    )
    add_game_launch_target(game_id, "Config", str(tmp_path / "Game" / "Config.sh"))

    # Library sync never carries launch targets or their version data.
    sync_payload = json.dumps(build_sync_backup("2026-12-20T00:00:00Z", "dev-a"))
    assert "version_kind" not in sync_payload
    assert "install_root" not in sync_payload

    # Round-trip export and import into a clean DB.
    api = Api()
    export_res = api.export_library_backup(
        {"sections": [SECTION_METADATA, SECTION_LAUNCH_TARGETS]}, str(tmp_path / "out")
    )
    assert export_res["success"] is True

    delete_game(game_id)
    assert get_all_games() == []

    applied = api.import_library_backup(
        str(export_res["path"]),
        {"sections": [SECTION_METADATA, SECTION_LAUNCH_TARGETS]},
    )
    assert applied["success"] is True
    imported_id = get_all_games()[0]["id"]
    restored = list_game_launch_targets(imported_id)
    assert len(restored) == 2
    by_label = {t["label"]: t for t in restored}
    assert by_label["v0.8"]["version"] == "0.8"
    assert by_label["v0.8"]["install_root"] == str(v08_dir)
    assert by_label["v0.8"]["version_kind"] == "kept"
    assert by_label["Config"]["version"] == ""
    assert by_label["Config"]["install_root"] == ""
    assert by_label["Config"]["version_kind"] == ""

    # Merging an old backup (missing version keys) keeps local version data on matched target.
    from core.library_backup import BACKUP_FORMAT

    old_backup = {
        "format": BACKUP_FORMAT,
        "format_version": 1,
        "selected_sections": [SECTION_METADATA, SECTION_LAUNCH_TARGETS],
        "games": [
            {
                "metadata": {
                    "title": "Versioned Game",
                    "f95_url": "https://f95zone.to/threads/ver-backup.888/",
                },
                SECTION_LAUNCH_TARGETS: [
                    {"label": "v0.8", "exe_path": str(v08_exe), "sort_order": 0},
                ],
            }
        ],
    }
    _ = apply_library_backup(
        old_backup, {"sections": [SECTION_METADATA, SECTION_LAUNCH_TARGETS]}
    )
    merged = list_game_launch_targets(imported_id)
    assert len(merged) == 1
    assert merged[0]["version"] == "0.8"
    assert merged[0]["install_root"] == str(v08_dir)
    assert merged[0]["version_kind"] == "kept"

    # Importing an old backup into a new game creates ordinary targets with empty version fields.
    delete_game(imported_id)
    _ = apply_library_backup(
        old_backup, {"sections": [SECTION_METADATA, SECTION_LAUNCH_TARGETS]}
    )
    fresh_id = get_all_games()[0]["id"]
    fresh_targets = list_game_launch_targets(fresh_id)
    assert fresh_targets[0]["version"] == ""
    assert fresh_targets[0]["install_root"] == ""
    assert fresh_targets[0]["version_kind"] == ""

    # Unknown version_kind from a newer wLib normalizes to 'installed', and foreign/missing install_root is checked.
    foreign_root = "/linux/only/root" if os.name == "nt" else r"C:\Games\Foreign\0.7"
    missing_root = str(tmp_path / "missing_06")
    future_backup = {
        "format": BACKUP_FORMAT,
        "format_version": 1,
        "selected_sections": [SECTION_METADATA, SECTION_LAUNCH_TARGETS],
        "games": [
            {
                "metadata": {
                    "title": "Versioned Game",
                    "f95_url": "https://f95zone.to/threads/ver-backup.888/",
                },
                SECTION_LAUNCH_TARGETS: [
                    {
                        "label": "v0.7",
                        "exe_path": str(v08_exe),
                        "sort_order": 0,
                        "version": "0.7",
                        "install_root": foreign_root,
                        "version_kind": "branch",
                    },
                    {
                        "label": "v0.6",
                        "exe_path": str(v08_exe),
                        "sort_order": 1,
                        "version": "0.6",
                        "install_root": missing_root,
                        "version_kind": "kept",
                    },
                ],
            }
        ],
    }
    future_path = tmp_path / "future.json"
    future_path.write_text(json.dumps(future_backup), encoding="utf-8")
    inspected = api.inspect_library_backup(str(future_path))
    warnings = cast(list[dict[str, object]], inspected["warnings"])
    assert any(
        w["type"] == "foreign_path"
        and w["scope"] == "launch_target"
        and w["field"] == "install_root"
        for w in warnings
    )
    assert any(
        w["type"] == "missing_path"
        and w["scope"] == "launch_target"
        and w["field"] == "install_root"
        for w in warnings
    )
    _ = apply_library_backup(
        future_backup, {"sections": [SECTION_METADATA, SECTION_LAUNCH_TARGETS]}
    )
    imported_future = {t["label"]: t for t in list_game_launch_targets(fresh_id)}
    assert imported_future["v0.7"]["version_kind"] == "installed"
    assert imported_future["v0.7"]["install_root"] == ""
    assert imported_future["v0.6"]["version_kind"] == "kept"
    assert imported_future["v0.6"]["install_root"] == missing_root


def test_previous_versions_keep_setting_is_device_local_and_validates(tmp_path):
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )
    from core.database import (
        PREVIOUS_VERSIONS_KEEP_SETTING,
        get_previous_versions_keep,
        update_setting,
    )
    from core.library_backup import (
        SECTION_SETTINGS_GENERAL,
        SECTION_SETTINGS_PATHS,
        build_library_backup,
        build_sync_backup,
    )

    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    api = Api()
    # Default is 1.
    assert get_previous_versions_keep() == 1
    assert api.get_settings()["previous_versions_keep"] == 1

    # Valid saves: 1..99 and "all".
    assert api.save_settings({"previous_versions_keep": 3})["success"] is True
    assert get_previous_versions_keep() == 3
    assert api.get_settings()["previous_versions_keep"] == 3

    assert api.save_settings({"previous_versions_keep": "all"})["success"] is True
    assert get_previous_versions_keep() is None
    assert api.get_settings()["previous_versions_keep"] == "all"

    # Invalid inputs rejected by save_settings.
    for bad in (0, -1, 100, "0", "100", "abc", True, False, None, "9" * 5000):
        res = api.save_settings({"previous_versions_keep": bad})
        assert res["success"] is False, f"expected failure for {bad!r}"

    # Invalid stored values read as 1.
    for bad_stored in ("", "0", "-2", "100", "invalid", "ALL", "9" * 5000):
        update_setting(PREVIOUS_VERSIONS_KEEP_SETTING, bad_stored)
        assert get_previous_versions_keep() == 1
        assert api.get_settings()["previous_versions_keep"] == 1

    # Device-local: absent from library backup exports and sync payloads.
    update_setting(PREVIOUS_VERSIONS_KEEP_SETTING, "5")
    exported = build_library_backup(
        {"sections": [SECTION_SETTINGS_GENERAL, SECTION_SETTINGS_PATHS]}
    )
    settings_section = cast(dict[str, object], exported.get("settings", {}))
    general = cast(dict[str, object], settings_section.get("general", {}))
    paths = cast(dict[str, object], settings_section.get("paths", {}))
    assert PREVIOUS_VERSIONS_KEEP_SETTING not in general
    assert PREVIOUS_VERSIONS_KEEP_SETTING not in paths

    sync_payload = build_sync_backup("2026-12-21T00:00:00Z", "dev-a")
    sync_settings = cast(dict[str, object], sync_payload.get("settings", {}))
    sync_general = cast(dict[str, object], sync_settings.get("general", {}))
    assert PREVIOUS_VERSIONS_KEEP_SETTING not in sync_general


def test_update_old_version_setting_is_device_local_and_validates(tmp_path):
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )
    from core.database import (
        UPDATE_OLD_VERSION_SETTING,
        get_update_old_version,
        update_setting,
    )
    from core.library_backup import (
        SECTION_SETTINGS_GENERAL,
        SECTION_SETTINGS_PATHS,
        build_library_backup,
        build_sync_backup,
    )

    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    api = Api()
    # Default is "remove".
    assert get_update_old_version() == "remove"
    assert api.get_settings()["update_old_version"] == "remove"

    for valid in ("try", "keep", "remove"):
        assert api.save_settings({"update_old_version": valid})["success"] is True
        assert get_update_old_version() == valid
        assert api.get_settings()["update_old_version"] == valid

    # Invalid inputs refused on save.
    for bad in ("leave", "auto", "", 1, True, False, None):
        res = api.save_settings({"update_old_version": bad})
        assert res["success"] is False, f"expected failure for {bad!r}"

    # Invalid stored values read as "remove".
    for bad_stored in ("", "leave", "invalid", "1"):
        update_setting(UPDATE_OLD_VERSION_SETTING, bad_stored)
        assert get_update_old_version() == "remove"
        assert api.get_settings()["update_old_version"] == "remove"

    # Device-local: absent from exports and sync files.
    update_setting(UPDATE_OLD_VERSION_SETTING, "try")
    exported = build_library_backup(
        {"sections": [SECTION_SETTINGS_GENERAL, SECTION_SETTINGS_PATHS]}
    )
    settings_section = cast(dict[str, object], exported.get("settings", {}))
    general = cast(dict[str, object], settings_section.get("general", {}))
    paths = cast(dict[str, object], settings_section.get("paths", {}))
    assert UPDATE_OLD_VERSION_SETTING not in general
    assert UPDATE_OLD_VERSION_SETTING not in paths

    sync_payload = build_sync_backup("2026-12-21T00:00:00Z", "dev-a")
    sync_settings = cast(dict[str, object], sync_payload.get("settings", {}))
    sync_general = cast(dict[str, object], sync_settings.get("general", {}))
    assert UPDATE_OLD_VERSION_SETTING not in sync_general


def test_backup_saves_on_version_switch_setting_default_export_sync_and_blank_backup():
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )
    from core.database import (
        BACKUP_SAVES_ON_VERSION_SWITCH_SETTING,
        backup_saves_on_version_switch_enabled,
        get_setting,
        update_setting,
    )
    from core.library_backup import (
        SECTION_SETTINGS_GENERAL,
        SYNC_SECTIONS,
        apply_library_backup,
        build_library_backup,
        build_sync_backup,
    )

    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    api = Api()

    # Default is on when the setting was never written.
    assert get_setting(BACKUP_SAVES_ON_VERSION_SWITCH_SETTING) is None
    assert backup_saves_on_version_switch_enabled() is True
    assert api.get_settings()["backup_saves_on_version_switch"] is True

    # A backup from a device where the setting is unset writes "".
    blank_backup = build_library_backup({"sections": [SECTION_SETTINGS_GENERAL]})
    blank_general = cast(
        dict[str, object],
        cast(dict[str, object], blank_backup["settings"])["general"],
    )
    assert blank_general[BACKUP_SAVES_ON_VERSION_SWITCH_SETTING] == ""

    # Saving off and on updates the DB and get_settings().
    assert (
        api.save_settings({"backup_saves_on_version_switch": False})["success"] is True
    )
    assert get_setting(BACKUP_SAVES_ON_VERSION_SWITCH_SETTING) == "false"
    assert backup_saves_on_version_switch_enabled() is False
    assert api.get_settings()["backup_saves_on_version_switch"] is False

    # Importing a blank backup keeps the local value ("false").
    _ = apply_library_backup(blank_backup, {"sections": [SECTION_SETTINGS_GENERAL]})
    assert get_setting(BACKUP_SAVES_ON_VERSION_SWITCH_SETTING) == "false"
    assert backup_saves_on_version_switch_enabled() is False

    # Export and sync include the explicit value.
    exported = build_library_backup({"sections": [SECTION_SETTINGS_GENERAL]})
    exported_general = cast(
        dict[str, object],
        cast(dict[str, object], exported["settings"])["general"],
    )
    assert exported_general[BACKUP_SAVES_ON_VERSION_SWITCH_SETTING] == "false"

    sync_payload = build_sync_backup("2026-12-21T00:00:00Z", "dev-a")
    sync_general = cast(
        dict[str, object],
        cast(dict[str, object], sync_payload["settings"])["general"],
    )
    assert sync_general[BACKUP_SAVES_ON_VERSION_SWITCH_SETTING] == "false"

    # Flip locally to on, then import the exported backup -> restores off.
    assert (
        api.save_settings({"backup_saves_on_version_switch": True})["success"] is True
    )
    assert backup_saves_on_version_switch_enabled() is True
    _ = apply_library_backup(exported, {"sections": [SECTION_SETTINGS_GENERAL]})
    assert get_setting(BACKUP_SAVES_ON_VERSION_SWITCH_SETTING) == "false"
    assert backup_saves_on_version_switch_enabled() is False

    # Mirror sync with a blank value restores the default (on), not "false".
    blank_sync = build_sync_backup("2026-12-21T01:00:00Z", "dev-b")
    cast(
        dict[str, object],
        cast(dict[str, object], blank_sync["settings"])["general"],
    )[BACKUP_SAVES_ON_VERSION_SWITCH_SETTING] = ""
    _ = apply_library_backup(
        blank_sync, {"sections": SYNC_SECTIONS}, mirror=True, sync=True
    )
    assert get_setting(BACKUP_SAVES_ON_VERSION_SWITCH_SETTING) == ""
    assert backup_saves_on_version_switch_enabled() is True
    assert api.get_settings()["backup_saves_on_version_switch"] is True


def test_version_events_never_export_sync_or_bump_sync_timestamp():
    from core import database
    from core.library_backup import (
        apply_library_backup,
        build_library_backup,
        build_sync_backup,
    )

    game_id = database.add_game(
        "Local Events",
        "/games/local-events/game.sh",
        "https://f95zone.to/threads/551122/",
        version="0.9",
    )
    assert game_id is not None

    before = database.get_setting("sync_local_modified_at")
    event_id = database.record_version_event(
        game_id, "0.9", "installed", at="2026-05-01T12:00:00+00:00"
    )
    assert event_id is not None
    assert database.get_setting("sync_local_modified_at") == before

    for payload in (
        build_library_backup(),
        build_sync_backup("2026-05-01T12:05:00Z", "dev-a"),
    ):
        text = json.dumps(payload)
        assert "version_events" not in text
        assert "game_version_events" not in text
        assert "made_default" not in text
        assert "2026-05-01T12:00:00+00:00" not in text
        apply_library_backup(payload, {"sections": ["user_state"]})
        events = database.get_version_events(game_id)
        assert len(events) == 1
        assert events[0]["id"] == event_id

    assert database.get_setting("sync_local_modified_at") == before


def test_new_game_collection_is_exported_and_restored(tmp_path):
    create_collection("Inbox")
    update_setting("new_game_collection", "Inbox")
    backup = build_library_backup({"sections": [SECTION_SETTINGS_GENERAL]})
    general = backup["settings"]["general"]
    assert general["new_game_collection"] == "Inbox"

    update_setting("new_game_collection", "")
    update_setting("collections", "[]")
    apply_library_backup(backup, {"sections": [SECTION_SETTINGS_GENERAL]})
    assert get_new_game_collection() == "Inbox"

    # A file with no choice (an older wLib, or None there) keeps the local one.
    del general["new_game_collection"]
    apply_library_backup(backup, {"sections": [SECTION_SETTINGS_GENERAL]})
    assert get_new_game_collection() == "Inbox"
    general["new_game_collection"] = ""
    apply_library_backup(backup, {"sections": [SECTION_SETTINGS_GENERAL]})
    assert get_new_game_collection() == "Inbox"


@pytest.mark.parametrize("sync", [False, True])
def test_restored_and_synced_games_skip_the_new_game_collection(sync):
    create_collection("Inbox")
    create_collection("Backlog")
    update_setting("new_game_collection", "Inbox")
    backup = base_backup(
        [
            {"metadata": {"title": "Plain"}, "user_state": {}},
            {
                "metadata": {"title": "Sorted"},
                "user_state": {"collections": ["Backlog"]},
            },
        ]
    )
    assert apply_library_backup(backup, None, sync=sync)["created"] == 2
    games = {game["title"]: game["collections"] for game in get_all_games()}
    assert games == {"Plain": [], "Sorted": ["Backlog"]}


def test_update_trial_columns_stay_device_local_and_survive_same_machine_import(
    tmp_path,
):
    v08_dir = tmp_path / "TrialBackupGame" / "0.8"
    v09_dir = tmp_path / "TrialBackupGame" / "0.9"
    v08_dir.mkdir(parents=True)
    v09_dir.mkdir(parents=True)
    v08_exe = v08_dir / "Game.sh"
    v09_exe = v09_dir / "Game.sh"
    v08_exe.write_text("#!/bin/sh\n", encoding="utf-8")
    v09_exe.write_text("#!/bin/sh\n", encoding="utf-8")

    game_id = add_game(
        "Trial Backup Game",
        str(v09_exe),
        version="0.9",
        f95_url="https://f95zone.to/threads/trial-backup.901/",
    )
    assert game_id is not None
    add_game_launch_target(
        game_id,
        "v0.8",
        str(v08_exe),
        version="0.8",
        install_root=str(v08_dir),
        version_kind="kept",
        trial_root=str(v09_dir),
        trial_seconds=185,
    )

    backup = build_library_backup(
        {"sections": [SECTION_METADATA, SECTION_LAUNCH_TARGETS]}
    )
    sync_payload = build_sync_backup("2026-12-20T00:00:00Z", "dev-a")
    exported_game = backup["games"][0]
    assert "update_trial" not in exported_game
    assert "update_trial" not in exported_game["metadata"]
    assert len(exported_game[SECTION_LAUNCH_TARGETS]) == 1
    exported_target = exported_game[SECTION_LAUNCH_TARGETS][0]
    assert "trial_root" not in exported_target
    assert "trial_seconds" not in exported_target
    for payload in (backup, sync_payload):
        dumped = json.dumps(payload)
        assert "trial_root" not in dumped
        assert "trial_seconds" not in dumped

    # Import on the same computer keeps the open question by executable.
    _ = apply_library_backup(
        backup, {"sections": [SECTION_METADATA, SECTION_LAUNCH_TARGETS]}
    )
    same_targets = list_game_launch_targets(game_id)
    assert len(same_targets) == 1
    assert same_targets[0]["trial_root"] == str(v09_dir)
    assert same_targets[0]["trial_seconds"] == 185
    assert get_all_games()[0]["update_trial"] is not None

    # Import into an empty library has no question.
    delete_game(game_id)
    assert get_all_games() == []
    _ = apply_library_backup(
        backup, {"sections": [SECTION_METADATA, SECTION_LAUNCH_TARGETS]}
    )
    fresh_game = get_all_games()[0]
    fresh_targets = list_game_launch_targets(int(str(fresh_game["id"])))
    assert len(fresh_targets) == 1
    assert fresh_targets[0]["version_kind"] == "kept"
    assert fresh_targets[0]["trial_root"] == ""
    assert fresh_targets[0]["trial_seconds"] == 0
    assert fresh_game["update_trial"] is None


def test_automatic_save_backup_settings_default_validation_export_and_sync():
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )
    from core.database import (
        auto_backup_saves_enabled,
        get_auto_save_backup_keep,
        get_setting,
        update_setting,
    )
    from core.library_backup import (
        SECTION_SETTINGS_GENERAL,
        SYNC_SECTIONS,
        apply_library_backup,
        build_library_backup,
        build_sync_backup,
    )

    def general(payload: object) -> dict[str, object]:
        settings = cast(dict[str, object], cast(dict[str, object], payload)["settings"])
        return cast(dict[str, object], settings["general"])

    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    api = Api()
    sections = {"sections": [SECTION_SETTINGS_GENERAL]}

    # Off, and 5, when nothing was ever stored.
    assert auto_backup_saves_enabled() is False
    assert get_auto_save_backup_keep() == 5
    assert api.get_settings()["auto_backup_saves"] is False
    assert api.get_settings()["auto_save_backup_keep"] == 5
    blank = build_library_backup(sections)
    assert general(blank)["auto_backup_saves"] == ""
    assert general(blank)["auto_save_backup_keep"] == ""

    for bad in ("0", 0, 100, -1, "x", 2.5, True, None, [5]):
        result = api.save_settings({"auto_save_backup_keep": bad})
        assert result["success"] is False, bad
        assert "Automatic backups to keep" in str(result["error"])
    assert get_setting("auto_save_backup_keep") is None
    # A value that another program stored is read as the default.
    for bad in ("0", "100", "x"):
        update_setting("auto_save_backup_keep", bad)
        assert get_auto_save_backup_keep() == 5

    assert api.save_settings({"auto_save_backup_keep": "all"})["success"] is True
    assert get_auto_save_backup_keep() is None
    assert api.get_settings()["auto_save_backup_keep"] == "all"
    assert api.save_settings({"auto_save_backup_keep": 7})["success"] is True
    assert api.get_settings()["auto_save_backup_keep"] == 7
    assert api.save_settings({"auto_backup_saves": True})["success"] is True
    assert auto_backup_saves_enabled() is True
    # Saving one field leaves the other limit alone.
    assert api.get_settings()["save_backup_keep"] == "all"

    # A blank value in a backup keeps the values of this device.
    _ = apply_library_backup(blank, sections)
    assert auto_backup_saves_enabled() is True
    assert get_auto_save_backup_keep() == 7

    exported = build_library_backup(sections)
    synced = build_sync_backup("2026-12-23T00:00:00Z", "dev-a")
    for payload in (exported, synced):
        assert general(payload)["auto_backup_saves"] == "true"
        assert general(payload)["auto_save_backup_keep"] == "7"

    update_setting("auto_backup_saves", "false")
    update_setting("auto_save_backup_keep", "2")
    _ = apply_library_backup(exported, sections)
    assert auto_backup_saves_enabled() is True
    assert get_auto_save_backup_keep() == 7

    # The switch must not come back as "false" from a blank mirrored value.
    general(synced)["auto_backup_saves"] = ""
    general(synced)["auto_save_backup_keep"] = ""
    _ = apply_library_backup(
        synced, {"sections": SYNC_SECTIONS}, mirror=True, sync=True
    )
    assert get_setting("auto_backup_saves") == ""
    assert get_auto_save_backup_keep() == 5


def test_the_save_backup_folder_never_leaves_the_device(tmp_path: Path):
    from core.database import update_setting
    from core.library_backup import (
        SUPPORTED_SECTIONS,
        build_library_backup,
        build_sync_backup,
    )

    for key, value in {
        "save_backup_folder": str(tmp_path / "secret-folder"),
        "save_backup_device_folder": "secret-host-1234abcd",
        "save_backup_move": '{"from": "secret-old"}',
    }.items():
        update_setting(key, value)
    for payload in (
        build_library_backup({"sections": list(SUPPORTED_SECTIONS)}),
        build_sync_backup("2026-12-23T00:00:00Z", "dev-a"),
    ):
        text = json.dumps(payload)
        assert "secret" not in text
        assert "save_backup_folder" not in text


HIDDEN_LOCAL = {
    "games": [{"title": "Local", "ids": ["f95:1"]}],
    "developers": ["Studio X"],
    "tags": [],
}
HIDDEN_INCOMING = {
    "games": [
        {"title": "Same game", "ids": ["f95:1", "lc:9"]},
        {"title": "Theirs", "ids": ["dlsite:RJ01234567"]},
    ],
    "developers": ["studio-x"],
    "tags": ["netorare"],
}


def _import_hidden(incoming: object, **options: object) -> object:
    payload = base_backup([])
    payload["settings"] = {"general": {"discover_hidden": incoming}, "paths": {}}
    mirror = options.pop("mirror", False) is True
    _ = apply_library_backup(
        payload,
        {"sections": ["settings_general"], **options},
        mirror=mirror,
        sync=mirror,
    )
    raw = get_setting("discover_hidden")
    return json.loads(raw) if raw else raw


@pytest.mark.parametrize("merge_mode", ["overwrite", "fill_missing"])
@pytest.mark.parametrize("native", [False, True])
def test_hidden_list_import_adds_and_removes_nothing(merge_mode, native):
    update_setting("discover_hidden", json.dumps(HIDDEN_LOCAL))
    incoming = HIDDEN_INCOMING if native else json.dumps(HIDDEN_INCOMING)
    assert _import_hidden(incoming, merge_mode=merge_mode) == {
        "games": [
            {"title": "Local", "ids": ["f95:1", "lc:9"]},
            HIDDEN_INCOMING["games"][1],
        ],
        "developers": ["Studio X"],
        "tags": ["netorare"],
    }


def test_hidden_list_mirror_matches_the_file_and_can_empty_the_list():
    update_setting("discover_hidden", json.dumps(HIDDEN_LOCAL))
    assert _import_hidden(json.dumps(HIDDEN_INCOMING), mirror=True) == HIDDEN_INCOMING
    empty = {"games": [], "developers": [], "tags": []}
    assert _import_hidden(json.dumps(empty)) == HIDDEN_INCOMING
    assert _import_hidden(json.dumps(empty), mirror=True) == empty


@pytest.mark.parametrize("mirror", [False, True])
@pytest.mark.parametrize(
    "incoming", ["", None, "not json", "[]", "{}", '{"tags": [1]}', 7, True]
)
def test_unreadable_hidden_list_keeps_the_local_one(mirror, incoming):
    update_setting("discover_hidden", json.dumps(HIDDEN_LOCAL))
    assert _import_hidden(incoming, mirror=mirror) == HIDDEN_LOCAL


@pytest.mark.parametrize("mirror", [False, True])
def test_file_without_a_hidden_list_keeps_the_local_one(mirror):
    update_setting("discover_hidden", json.dumps(HIDDEN_LOCAL))
    payload = base_backup([])
    payload["settings"] = {"general": {"enable_logging": "true"}, "paths": {}}
    _ = apply_library_backup(
        payload, {"sections": ["settings_general"]}, mirror=mirror, sync=mirror
    )
    assert json.loads(get_setting("discover_hidden")) == HIDDEN_LOCAL


def test_hidden_list_round_trip(tmp_path):
    update_setting("discover_hidden", json.dumps(HIDDEN_LOCAL, ensure_ascii=False))
    path = str(tmp_path / "hidden.json")
    sections = {"sections": ["settings_general"]}
    assert Api().export_library_backup(sections, path)["success"]
    update_setting("discover_hidden", "")
    assert Api().import_library_backup(path, sections)["success"]
    assert json.loads(get_setting("discover_hidden")) == HIDDEN_LOCAL


SEARCHES_LOCAL = {
    "searches": [{"name": "My VNs", "search": "local", "filters": {"sort": "title"}}],
    "default": "",
}
SEARCHES_INCOMING = {
    "searches": [
        {"name": "my vns", "search": "theirs", "filters": {}},
        {
            "name": "Sandbox",
            "search": "",
            # A site and a key of a newer wLib stay.
            "filters": {"includeSites": ["newsite"], "newKey": 3},
        },
    ],
    "default": "Sandbox",
}


def _import_searches(incoming: object, **options: object) -> object:
    payload = base_backup([])
    general = {"discover_saved_searches": incoming}
    payload["settings"] = {"general": general, "paths": {}}
    mirror = options.pop("mirror", False) is True
    _ = apply_library_backup(
        payload,
        {"sections": ["settings_general"], **options},
        mirror=mirror,
        sync=mirror,
    )
    raw = get_setting("discover_saved_searches")
    return json.loads(raw) if raw else raw


@pytest.mark.parametrize("merge_mode", ["overwrite", "fill_missing"])
@pytest.mark.parametrize("native", [False, True])
def test_saved_searches_import_changes_and_removes_nothing(merge_mode, native):
    update_setting("discover_saved_searches", json.dumps(SEARCHES_LOCAL))
    incoming = SEARCHES_INCOMING if native else json.dumps(SEARCHES_INCOMING)
    assert _import_searches(incoming, merge_mode=merge_mode) == {
        "searches": [
            SEARCHES_LOCAL["searches"][0],
            SEARCHES_INCOMING["searches"][1],
        ],
        "default": "Sandbox",
    }


def test_saved_searches_import_keeps_the_local_default():
    local = {**SEARCHES_LOCAL, "default": "My VNs"}
    update_setting("discover_saved_searches", json.dumps(local))
    merged = _import_searches(json.dumps(SEARCHES_INCOMING))
    assert merged["default"] == "My VNs"


def test_saved_searches_import_stops_at_the_limit():
    def entries(prefix, count):
        return [
            {"name": f"{prefix}{i}", "search": "", "filters": {}} for i in range(count)
        ]

    local = {"searches": entries("L", 49), "default": ""}
    update_setting("discover_saved_searches", json.dumps(local))
    incoming = {"searches": entries("F", 5), "default": "F4"}
    merged = _import_searches(json.dumps(incoming))
    assert [item["name"] for item in merged["searches"]][-2:] == ["L48", "F0"]
    assert (len(merged["searches"]), merged["default"]) == (50, "")


@pytest.mark.parametrize("mirror", [False, True])
def test_one_bad_saved_search_is_dropped(mirror):
    good = SEARCHES_INCOMING["searches"][1]
    incoming = {"searches": [{"search": "x", "filters": {}}, good], "default": ""}
    assert _import_searches(json.dumps(incoming), mirror=mirror) == {
        "searches": [good],
        "default": "",
    }


def test_saved_searches_mirror_matches_the_file_and_can_empty_the_list():
    update_setting("discover_saved_searches", json.dumps(SEARCHES_LOCAL))
    incoming = json.dumps(SEARCHES_INCOMING)
    assert _import_searches(incoming, mirror=True) == SEARCHES_INCOMING
    empty = {"searches": [], "default": ""}
    assert _import_searches(json.dumps(empty)) == SEARCHES_INCOMING
    assert _import_searches(json.dumps(empty), mirror=True) == empty


@pytest.mark.parametrize("mirror", [False, True])
@pytest.mark.parametrize(
    "incoming", ["", None, "not json", "[]", "{}", '{"searches": [1]}', 7, True]
)
def test_unreadable_saved_searches_keep_the_local_ones(mirror, incoming):
    update_setting("discover_saved_searches", json.dumps(SEARCHES_LOCAL))
    assert _import_searches(incoming, mirror=mirror) == SEARCHES_LOCAL


@pytest.mark.parametrize("mirror", [False, True])
def test_file_without_saved_searches_keeps_the_local_ones(mirror):
    update_setting("discover_saved_searches", json.dumps(SEARCHES_LOCAL))
    payload = base_backup([])
    payload["settings"] = {"general": {"enable_logging": "true"}, "paths": {}}
    _ = apply_library_backup(
        payload, {"sections": ["settings_general"]}, mirror=mirror, sync=mirror
    )
    assert json.loads(get_setting("discover_saved_searches")) == SEARCHES_LOCAL


def test_saved_searches_round_trip(tmp_path):
    update_setting("discover_saved_searches", json.dumps(SEARCHES_INCOMING))
    path = str(tmp_path / "searches.json")
    sections = {"sections": ["settings_general"]}
    assert Api().export_library_backup(sections, path)["success"]
    update_setting("discover_saved_searches", "")
    assert Api().import_library_backup(path, sections)["success"]
    assert json.loads(get_setting("discover_saved_searches")) == SEARCHES_INCOMING


TASTE_LOCAL = {"boost": ["strategy"], "ignore": ["sandbox"]}
TASTE_INCOMING = {"boost": ["Sandbox", "puzzle"], "ignore": ["Strategy", "ntr"]}


def _import_taste(incoming: object, **options: object) -> object:
    payload = base_backup([])
    payload["settings"] = {"general": {"discover_taste": incoming}, "paths": {}}
    mirror = options.pop("mirror", False) is True
    _ = apply_library_backup(
        payload,
        {"sections": ["settings_general"], **options},
        mirror=mirror,
        sync=mirror,
    )
    raw = get_setting("discover_taste")
    return json.loads(raw) if raw else raw


@pytest.mark.parametrize("merge_mode", ["overwrite", "fill_missing"])
@pytest.mark.parametrize("native", [False, True])
def test_taste_import_adds_and_keeps_the_local_choice(merge_mode, native):
    update_setting("discover_taste", json.dumps(TASTE_LOCAL))
    incoming = TASTE_INCOMING if native else json.dumps(TASTE_INCOMING)
    assert _import_taste(incoming, merge_mode=merge_mode) == {
        "boost": ["strategy", "puzzle"],
        "ignore": ["sandbox", "ntr"],
    }


def test_taste_import_into_an_untouched_library():
    assert _import_taste(json.dumps(TASTE_INCOMING)) == TASTE_INCOMING


def test_taste_import_stops_at_the_limit():
    local = {"boost": [f"local {i}" for i in range(199)], "ignore": []}
    update_setting("discover_taste", json.dumps(local))
    incoming = {"boost": [f"file {i}" for i in range(5)], "ignore": ["ntr"]}
    merged = _import_taste(json.dumps(incoming))
    assert merged == {"boost": [*local["boost"], "file 0"], "ignore": ["ntr"]}


def test_taste_mirror_matches_the_file_and_can_empty_the_lists():
    update_setting("discover_taste", json.dumps(TASTE_LOCAL))
    assert _import_taste(json.dumps(TASTE_INCOMING), mirror=True) == TASTE_INCOMING
    empty = json.dumps({"boost": [], "ignore": []})
    assert _import_taste(empty) == TASTE_INCOMING
    assert _import_taste(empty, mirror=True) == {"boost": [], "ignore": []}


@pytest.mark.parametrize("mirror", [False, True])
@pytest.mark.parametrize(
    "incoming", ["", None, "not json", "[]", "{}", '{"boost": [1]}', 7, True]
)
def test_unreadable_taste_keeps_the_local_choices(mirror, incoming):
    update_setting("discover_taste", json.dumps(TASTE_LOCAL))
    assert _import_taste(incoming, mirror=mirror) == TASTE_LOCAL


@pytest.mark.parametrize("mirror", [False, True])
def test_file_without_taste_keeps_the_local_choices(mirror):
    update_setting("discover_taste", json.dumps(TASTE_LOCAL))
    payload = base_backup([])
    payload["settings"] = {"general": {"enable_logging": "true"}, "paths": {}}
    _ = apply_library_backup(
        payload, {"sections": ["settings_general"]}, mirror=mirror, sync=mirror
    )
    assert json.loads(get_setting("discover_taste")) == TASTE_LOCAL


def test_taste_round_trip(tmp_path):
    update_setting("discover_taste", json.dumps(TASTE_LOCAL))
    path = str(tmp_path / "taste.json")
    sections = {"sections": ["settings_general"]}
    assert Api().export_library_backup(sections, path)["success"]
    update_setting("discover_taste", "")
    assert Api().import_library_backup(path, sections)["success"]
    assert json.loads(get_setting("discover_taste")) == TASTE_LOCAL


def test_the_data_folder_never_leaves_the_device():
    from core.data_folder_paths import ROOT_SETTING

    init_db()
    update_setting(ROOT_SETTING, "/mnt/data-folder-SECRET/wLib")
    options = {"sections": [SECTION_SETTINGS_GENERAL, SECTION_SETTINGS_PATHS]}
    backup = build_library_backup(options)
    sync = build_sync_backup("2026-01-01T00:00:00Z", "device")
    text = json.dumps(backup) + json.dumps(sync)
    assert ROOT_SETTING not in text and "data-folder-SECRET" not in text

    # A file from elsewhere cannot set it either.
    for section in ("settings_general", "settings_paths"):
        backup.setdefault(section, {})[ROOT_SETTING] = "/other"
    apply_library_backup(backup, options)
    assert get_setting(ROOT_SETTING) == "/mnt/data-folder-SECRET/wLib"


def test_close_and_download_settings_defaults_validation_export_and_sync():
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )
    from core.database import get_setting, update_setting
    from core.library_backup import (
        SECTION_SETTINGS_GENERAL,
        SECTION_SETTINGS_PATHS,
        SYNC_SECTIONS,
        apply_library_backup,
        build_library_backup,
        build_sync_backup,
    )

    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    api = Api()
    sections = {"sections": [SECTION_SETTINGS_GENERAL, SECTION_SETTINGS_PATHS]}

    def shown() -> tuple[object, ...]:
        settings = api.get_settings()
        return (
            settings["close_behavior"],
            settings["keep_awake_downloads"],
            settings["download_notifications"],
        )

    def general(payload: object) -> dict[str, object]:
        settings = cast(dict[str, object], cast(dict[str, object], payload)["settings"])
        return cast(dict[str, object], settings["general"])

    assert shown() == ("ask", False, True)
    assert api.get_settings()["tray_available"] is False  # no window, no tray
    blank = build_library_backup(sections)
    assert general(blank)["download_notifications"] == ""

    for key, bad in (
        ("close_behavior", "minimize"),
        ("close_behavior", None),
        ("close_behavior", ["ask"]),
        ("keep_awake_downloads", "true"),
        ("download_notifications", 0),
    ):
        result = api.save_settings({key: bad})
        assert (result["success"], result["field"]) == (False, key), bad
    assert shown() == ("ask", False, True)
    # A value from a newer wLib.
    update_setting("close_behavior", "sleep")
    assert shown()[0] == "ask"

    for choice in ("finish", "tray", "quit", "ask", "tray"):
        assert api.save_settings({"close_behavior": choice})["success"] is True
        assert shown()[0] == choice
    assert api.save_settings({"keep_awake_downloads": True})["success"] is True
    assert api.save_settings({"download_notifications": False})["success"] is True
    assert shown() == ("tray", True, False)
    api.stop_close_control()

    # A blank value in a backup keeps the value of this device.
    _ = apply_library_backup(blank, sections)
    assert shown() == ("tray", True, False)
    exported = build_library_backup(sections)
    synced = build_sync_backup("2026-12-23T00:00:00Z", "dev-a")
    for payload in (exported, synced):
        assert general(payload)["download_notifications"] == "off"
        text = json.dumps(payload)
        assert "close_behavior" not in text and "keep_awake_downloads" not in text

    update_setting("download_notifications", "on")
    _ = apply_library_backup(exported, sections)
    assert get_setting("download_notifications") == "off"
    # A blank mirrored value means "never set": on, not off.
    general(synced)["download_notifications"] = ""
    _ = apply_library_backup(
        synced, {"sections": SYNC_SECTIONS}, mirror=True, sync=True
    )
    assert shown() == ("tray", True, True)
    # A boolean from another tool.
    general(synced)["download_notifications"] = False
    _ = apply_library_backup(synced, {"sections": SYNC_SECTIONS}, sync=True)
    assert shown()[2] is False


def _game_with_older_default_part(root: str):
    from core.database import add_game_part

    url = "https://f95zone.to/threads/projekt.119199/"
    game_id = add_game("Projekt", f"{root}/s3/game.sh", f95_url=url, version="S3 v0.19")
    assert game_id is not None
    update_game(game_id, {"default_target_label": "Season 3"})
    _ = add_game_part(
        game_id,
        label="Season 1",
        exe_path=f"{root}/s1/game.sh",
        version="0.7",
        make_default=True,
        default_root=f"{root}/s3",
    )
    return game_id


def _parts_state(game_id: int):
    game = next(g for g in get_all_games() if g["id"] == game_id)
    return (
        game["default_target_label"],
        game["version"],
        game["default_target_version"],
        [(t["label"], t["version"], t["version_kind"]) for t in game["launch_targets"]],
    )


def test_game_parts_round_trip_in_a_backup(tmp_path):
    from core.library_backup import SECTION_EXECUTABLE_PATHS

    game_id = _game_with_older_default_part(str(tmp_path))
    want = ("Season 1", "S3 v0.19", "0.7", [("Season 3", "S3 v0.19", "part")])
    assert _parts_state(game_id) == want
    backup = build_library_backup({"sections": list(SUPPORTED_IMPORT_SECTIONS)})
    assert backup["games"][0]["default_part_version"] == "0.7"

    # Another computer: no game yet.
    delete_game(game_id)
    apply_library_backup(backup, {"sections": list(SUPPORTED_IMPORT_SECTIONS)})
    new_id = int(get_all_games()[0]["id"])
    assert _parts_state(new_id) == want

    # Without executable paths the key is ignored.
    delete_game(new_id)
    sections = [s for s in SUPPORTED_IMPORT_SECTIONS if s != SECTION_EXECUTABLE_PATHS]
    apply_library_backup(backup, {"sections": sections})
    assert get_all_games()[0]["default_part"] in ("", None)


def test_backup_without_an_older_default_part_has_no_key(tmp_path):
    game_id = add_game("Plain", str(tmp_path / "game.sh"), version="1.0")
    assert game_id is not None
    backup = build_library_backup({"sections": list(SUPPORTED_IMPORT_SECTIONS)})
    assert "default_part_version" not in backup["games"][0]
    # A backup without the key imports as before.
    apply_library_backup(backup, {"sections": list(SUPPORTED_IMPORT_SECTIONS)})
    assert _parts_state(game_id)[1:3] == ("1.0", "1.0")


def test_sync_files_hold_no_parts(tmp_path):
    _ = _game_with_older_default_part(str(tmp_path))
    text = json.dumps(build_library_backup({"sections": SYNC_SECTIONS}))
    assert "S3 v0.19" in text
    assert "launch_targets" not in text
    assert "default_part" not in text


SEEN_EARLIER, SEEN, SEEN_LATER = (
    f"2026-12-{day}T06:00:22Z" for day in ("10", "15", "20")
)


def _import_seen(incoming: object, **options: object) -> str | None:
    payload = base_backup([])
    payload["settings"] = {"general": {"discover_seen_until": incoming}, "paths": {}}
    mirror = options.pop("mirror", False) is True
    _ = apply_library_backup(
        payload,
        {"sections": ["settings_general"], **options},
        mirror=mirror,
        sync=mirror,
    )
    return get_setting("discover_seen_until")


@pytest.mark.parametrize(
    "options",
    [{"merge_mode": "overwrite"}, {"merge_mode": "fill_missing"}, {"mirror": True}],
)
def test_the_later_seen_date_wins(options):
    assert _import_seen(SEEN, **options) == SEEN
    assert _import_seen(SEEN_EARLIER, **options) == SEEN
    assert _import_seen(SEEN_LATER, **options) == SEEN_LATER


@pytest.mark.parametrize("mirror", [False, True])
@pytest.mark.parametrize(
    "incoming",
    ["", None, "soon", "2026-12-20", 7, True, [], {}, "2999-01-01T00:00:00Z"],
)
def test_an_unusable_seen_date_keeps_the_local_one(mirror, incoming):
    assert _import_seen(incoming, mirror=mirror) in (None, "")
    update_setting("discover_seen_until", SEEN)
    assert _import_seen(incoming, mirror=mirror) == SEEN


@pytest.mark.parametrize("mirror", [False, True])
def test_file_without_a_seen_date_keeps_the_local_one(mirror):
    update_setting("discover_seen_until", SEEN)
    payload = base_backup([])
    payload["settings"] = {"general": {"enable_logging": "true"}, "paths": {}}
    _ = apply_library_backup(
        payload, {"sections": ["settings_general"]}, mirror=mirror, sync=mirror
    )
    assert get_setting("discover_seen_until") == SEEN


def test_seen_date_round_trip_without_the_start_date(tmp_path):
    update_setting("discover_seen_until", SEEN)
    update_setting("discover_seen_start", SEEN_EARLIER)
    path = str(tmp_path / "seen.json")
    sections = {"sections": ["settings_general", "settings_paths"]}
    assert Api().export_library_backup(sections, path)["success"]
    text = Path(path).read_text(encoding="utf-8")
    assert SEEN in text
    assert "discover_seen_start" not in text and SEEN_EARLIER not in text
    update_setting("discover_seen_until", "")
    assert Api().import_library_backup(path, sections)["success"]
    assert get_setting("discover_seen_until") == SEEN
    assert get_setting("discover_seen_start") == SEEN_EARLIER


# ── A target's own launch mode ──

MODES_URL = "https://f95zone.to/threads/modes.322/"


def _modes_library(default_mode="", target_mode="", other_mode="") -> int:
    game_id = add_game("Modes", "/g/0.9/game.sh", f95_url=MODES_URL)
    assert game_id is not None
    update_game(game_id, {"default_launch_mode": default_mode})
    for label, mode in (("v0.8", target_mode), ("Config", other_mode)):
        database.add_game_launch_target(
            game_id, label, f"/g/{label}/game.exe", launch_mode=mode
        )
    return game_id


def _own_modes() -> tuple[object, dict[str, str]]:
    game = get_all_games()[0]
    return game["default_launch_mode"], {
        t["label"]: t["launch_mode"]
        for t in database.list_game_launch_targets(int(str(game["id"])))
    }


def _modes_backup(default_mode, target_mode) -> dict[str, object]:
    target: dict[str, object] = {"label": "v0.8", "exe_path": "/g/v0.8/game.exe"}
    game: dict[str, object] = {
        "metadata": {"title": "Modes", "f95_url": MODES_URL},
        SECTION_LAUNCH_TARGETS: [target],
    }
    if default_mode != "absent":
        game["default_launch_mode"] = default_mode
    if target_mode != "absent":
        target["launch_mode"] = target_mode
    return base_backup([game])


def test_own_launch_modes_round_trip_in_a_backup_and_never_sync():
    game_id = _modes_library("wine_proton", "native", "")
    update_game(game_id, {"launch_mode": "rpgmaker_linux"})
    sections = {"sections": [SECTION_METADATA, SECTION_LAUNCH_TARGETS]}
    backup = json.loads(json.dumps(build_library_backup(sections)))
    assert backup["format_version"] == 1
    sync = json.dumps(build_sync_backup("2026-01-01T00:00:00Z", "device")["games"])
    assert "launch_mode" not in sync
    without = build_library_backup({"sections": [SECTION_METADATA]})
    assert "launch_mode" not in json.dumps(without)

    # On this computer, and on another one.
    expected = ("wine_proton", {"v0.8": "native", "Config": ""})
    update_game(game_id, {"default_launch_mode": "auto"})
    for target in database.list_game_launch_targets(game_id):
        database.update_game_launch_target(target["id"], {"launch_mode": "auto"})
    apply_library_backup(backup, sections)
    assert _own_modes() == expected
    with database.get_connection() as conn:
        conn.execute("DELETE FROM game_launch_targets")
        conn.execute("DELETE FROM games")
        conn.commit()
    apply_library_backup(backup, sections)
    assert _own_modes() == expected
    assert get_all_games()[0]["launch_mode"] == "auto"


@pytest.mark.parametrize("merge_mode", ["overwrite", "fill_missing"])
def test_a_backup_without_own_launch_modes_keeps_the_local_ones(merge_mode):
    _modes_library("wine_proton", "native", "auto")
    apply_library_backup(_modes_backup("absent", "absent"), merge_mode=merge_mode)
    default, targets = _own_modes()
    assert (default, targets["v0.8"]) == ("wine_proton", "native")


def test_fill_missing_keeps_and_fills_own_launch_modes():
    game_id = _modes_library("wine_proton", "", "")
    apply_library_backup(_modes_backup("auto", "native"), merge_mode="fill_missing")
    # Local targets stay as they are, like their other fields.
    assert _own_modes() == ("wine_proton", {"v0.8": "", "Config": ""})
    update_game(game_id, {"default_launch_mode": ""})
    apply_library_backup(_modes_backup("auto", "native"), merge_mode="fill_missing")
    assert _own_modes()[0] == "auto"


@pytest.mark.parametrize("bad", ["custom", "future", 5, True, ["native"], {}])
def test_a_bad_own_launch_mode_in_a_backup_counts_as_none(bad):
    _modes_library("wine_proton", "native", "")
    apply_library_backup(_modes_backup(bad, bad))
    assert _own_modes() == ("", {"v0.8": ""})


def _game_with_own_screenshots(links: list[str], count: int) -> tuple[int, list[str]]:
    from core.user_screenshots import add_images

    init_db()
    game_id = add_game("Own", "/own.exe", f95_url="https://f95zone.to/threads/own.77/")
    assert game_id is not None
    _ = update_game(game_id, {"user_screenshots": links})
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    added = add_images(game_id, [(str(index), png) for index in range(count)]).added
    return game_id, [item.removeprefix("file:") for item in added]


def test_added_screenshot_files_leave_no_trace_in_backups_and_sync_files():
    links = ["https://img.example/b.png", "https://img.example/a.png"]
    _game, names = _game_with_own_screenshots(links, 2)
    exports = [
        build_library_backup({"sections": base_backup([])["selected_sections"]}),
        build_sync_backup("2026-12-16T10:00:00Z", "device-a"),
    ]
    for payload in exports:
        assert payload["games"][0]["metadata"]["user_screenshots"] == links
        text = json.dumps(payload)
        assert "user_screenshot_files" not in text
        assert not any(name in text for name in names)


def test_an_import_keeps_added_files_and_takes_the_order_of_the_links():
    from core.database import get_own_screenshots
    from core.user_screenshots import list_files, own_items

    a, b = "https://img.example/a.png", "https://img.example/b.png"
    game_id, [name] = _game_with_own_screenshots([a, b], 1)
    payload = build_sync_backup("2026-12-16T10:00:00Z", "device-b")
    payload["games"][0]["metadata"]["user_screenshots"] = [b, a]
    # A file can never name places or files of this device.
    payload["games"][0]["metadata"]["user_screenshot_files"] = []
    for options in ({"mirror": True, "sync": True}, {}):
        result = apply_library_backup(payload, {"sections": SYNC_SECTIONS}, **options)
        assert result["updated"] == 1
        stored = get_own_screenshots(game_id)
        assert stored is not None
        assert [item.value for item in own_items(game_id, *stored)] == [b, a, name]
        assert list_files(game_id) == [name]

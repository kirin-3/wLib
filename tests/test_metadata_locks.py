# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for per-game and per-field metadata locks (storage, validation, backup, sync)."""

from __future__ import annotations

import json
from contextlib import closing

import pytest

from core import database, library_backup
from core.api import Api
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)
from core.metadata_locks import (
    LOCKABLE_FIELDS,
    MetadataLockError,
    effective_locked_fields,
    is_field_locked,
    normalize_locked_fields,
    validate_locked_fields,
    validate_metadata_locked,
)


@pytest.fixture(autouse=True)
def _init_test_db() -> None:
    database.init_db()


def _new_api() -> Api:
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    return Api()


def _get_game_record(game_id: int) -> dict[str, object]:
    for game in database.get_all_games():
        if game["id"] == game_id:
            return game
    raise AssertionError(f"Game {game_id} not found")


class TestMetadataLockHelpers:
    def test_nested_choices_union_and_preservation(self) -> None:
        row = {"metadata_locked": 0, "locked_fields": ["cover_image_path"]}
        assert effective_locked_fields(row) == frozenset({"cover_image_path"})
        assert is_field_locked(row, "cover_image_path")
        assert not is_field_locked(row, "title")

        # Master switch masks every lockable descriptive field while keeping
        # operational fields unlocked.
        locked_all = {"metadata_locked": 1, "locked_fields": ["cover_image_path"]}
        assert effective_locked_fields(locked_all) == frozenset(LOCKABLE_FIELDS)
        assert is_field_locked(locked_all, "title")
        assert is_field_locked(locked_all, "rating_count")
        assert is_field_locked(locked_all, "f95_tags")
        assert not is_field_locked(locked_all, "version")
        assert not is_field_locked(locked_all, "latest_version")
        assert not is_field_locked(locked_all, "thread_completed")
        assert not is_field_locked(locked_all, "play_status")

        # Turning off master switch keeps the preserved cover lock.
        unlocked_all = {"metadata_locked": 0, "locked_fields": ["cover_image_path"]}
        assert effective_locked_fields(unlocked_all) == frozenset({"cover_image_path"})

    def test_normalize_drops_malformed_and_orders_canonically(self) -> None:
        raw = [
            "TAGS",
            "title",
            "bogus_field",
            123,
            None,
            "rating_count",
            "Title",
            "screenshots",
        ]
        assert normalize_locked_fields(raw) == ["title", "tags", "screenshots"]
        assert normalize_locked_fields(json.dumps(raw)) == [
            "title",
            "tags",
            "screenshots",
        ]
        assert normalize_locked_fields("not-json") == []
        assert normalize_locked_fields(42) == []

    def test_validate_rejects_malformed_ids_and_non_bool_master(self) -> None:
        assert validate_locked_fields(["tags", "TITLE", "tags"]) == ["title", "tags"]
        with pytest.raises(MetadataLockError) as exc_info:
            validate_locked_fields(["title", "bogus"])
        assert exc_info.value.code == "invalid_locked_fields"

        with pytest.raises(MetadataLockError):
            validate_locked_fields(["rating_count"])

        with pytest.raises(MetadataLockError):
            validate_locked_fields("title")

        with pytest.raises(MetadataLockError):
            validate_locked_fields([123])

        assert validate_metadata_locked(True) is True
        assert validate_metadata_locked(0) is False
        with pytest.raises(MetadataLockError) as master_exc:
            validate_metadata_locked("true")
        assert master_exc.value.code == "invalid_metadata_locked"


class TestMetadataLockStorageAndApi:
    def test_schema_defaults_nested_persistence_and_api_validation(self) -> None:
        api = _new_api()
        try:
            gid = database.add_game("Pinned Game", "/games/pinned/game.exe")
            assert gid is not None

            record = _get_game_record(gid)
            assert record["metadata_locked"] == 0
            assert record["locked_fields"] == []

            # Lock cover, then lock whole game, then unlock whole game.
            resp = api.update_game(gid, {"locked_fields": ["cover_image_path"]})
            assert resp["success"] is True
            assert _get_game_record(gid)["locked_fields"] == ["cover_image_path"]

            resp = api.update_game(gid, {"metadata_locked": True})
            assert resp["success"] is True
            rec = _get_game_record(gid)
            assert rec["metadata_locked"] == 1
            assert rec["locked_fields"] == ["cover_image_path"]

            resp = api.update_game(gid, {"metadata_locked": False})
            assert resp["success"] is True
            rec = _get_game_record(gid)
            assert rec["metadata_locked"] == 0
            assert rec["locked_fields"] == ["cover_image_path"]

            # Malformed field ID fails before writing and leaves existing locks intact.
            bad = api.update_game(gid, {"locked_fields": ["title", "nonexistent"]})
            assert bad["success"] is False
            assert bad["error_code"] == "invalid_locked_fields"
            assert _get_game_record(gid)["locked_fields"] == ["cover_image_path"]

            bad_master = api.update_game(gid, {"metadata_locked": "yes"})
            assert bad_master["success"] is False
            assert bad_master["error_code"] == "invalid_metadata_locked"
            assert _get_game_record(gid)["metadata_locked"] == 0
        finally:
            api.source_resolver.shutdown()

    def test_sync_trigger_tracks_lock_changes(self) -> None:
        gid = database.add_game("Sync Trigger Game", "/games/sync/game.exe")
        assert gid is not None
        before = database.get_setting("sync_local_modified_at") or ""

        _ = database.update_game(gid, {"locked_fields": ["title"]})
        after_field = database.get_setting("sync_local_modified_at") or ""
        assert after_field > before

        _ = database.update_game(gid, {"metadata_locked": True})
        after_master = database.get_setting("sync_local_modified_at") or ""
        assert after_master > after_field


class TestMetadataLockBackupAndSyncMerge:
    def test_backup_round_trip_and_new_device_restore(self) -> None:
        gid = database.add_game(
            "Locked Title",
            "/games/locked/game.exe",
            f95_url="https://f95zone.to/threads/locked.4200/",
        )
        assert gid is not None
        _ = database.update_game(
            gid,
            {
                "metadata_locked": True,
                "locked_fields": ["cover_image_path", "title"],
            },
        )
        backup = library_backup.build_library_backup()
        exported = backup["games"][0]["metadata"]
        assert exported["metadata_locked"] == 1
        assert exported["locked_fields"] == ["title", "cover_image_path"]

        # Simulate a new device database.
        database.delete_game(gid)
        assert database.get_all_games() == []
        _ = library_backup.apply_library_backup(backup)

        restored = database.get_all_games()[0]
        assert restored["title"] == "Locked Title"
        assert restored["metadata_locked"] == 1
        assert restored["locked_fields"] == ["title", "cover_image_path"]

    def test_older_backup_without_lock_keys_preserves_local_locks_and_applies_merge_rules(
        self,
    ) -> None:
        gid = database.add_game(
            "Local Locked Title",
            "/games/older/game.exe",
            f95_url="https://f95zone.to/threads/older.4201/",
        )
        assert gid is not None
        _ = database.update_game(
            gid,
            {
                "metadata_locked": True,
                "locked_fields": ["title", "overview"],
            },
        )
        uid = _get_game_record(gid)["sync_uid"]

        # Legacy backup omitting both metadata_locked and locked_fields.
        older_backup: dict[str, object] = {
            "format": library_backup.BACKUP_FORMAT,
            "format_version": 1,
            "exported_at": "2026-01-01T00:00:00+00:00",
            "app": {"name": "wLib", "version": "1.3.0"},
            "selected_sections": ["user_state"],
            "games": [
                {
                    "uid": uid,
                    "metadata": {
                        "title": "Restored Title From Older Backup",
                        "f95_url": "https://f95zone.to/threads/older.4201/",
                    },
                }
            ],
        }
        _ = library_backup.apply_library_backup(older_backup, merge_mode="overwrite")

        merged = _get_game_record(gid)
        # Existing overwrite merge precedence applies the title, while omitted
        # lock keys keep both individual and whole-game locks intact.
        assert merged["title"] == "Restored Title From Older Backup"
        assert merged["metadata_locked"] == 1
        assert merged["locked_fields"] == ["title", "overview"]

    def test_malformed_imported_lock_values_do_not_wipe_local_locks(self) -> None:
        gid = database.add_game(
            "Corrupt Merge Game",
            "/games/corrupt/game.exe",
            f95_url="https://f95zone.to/threads/corrupt.4202/",
        )
        assert gid is not None
        _ = database.update_game(
            gid,
            {
                "metadata_locked": True,
                "locked_fields": ["title", "cover_image_path"],
            },
        )
        uid = _get_game_record(gid)["sync_uid"]

        corrupt_backup: dict[str, object] = {
            "format": library_backup.BACKUP_FORMAT,
            "format_version": 1,
            "exported_at": "2026-06-01T00:00:00+00:00",
            "app": {"name": "wLib", "version": "1.4.0"},
            "selected_sections": ["user_state"],
            "games": [
                {
                    "uid": uid,
                    "metadata": {
                        "title": "Corrupt Merge Game",
                        "f95_url": "https://f95zone.to/threads/corrupt.4202/",
                        "metadata_locked": "not-a-bool",
                        "locked_fields": ["unknown_only", 999],
                    },
                }
            ],
        }
        _ = library_backup.apply_library_backup(corrupt_backup, merge_mode="overwrite")

        merged = _get_game_record(gid)
        assert merged["metadata_locked"] == 1
        assert merged["locked_fields"] == ["title", "cover_image_path"]

        # Explicit valid mixed list normalizes and keeps valid entries.
        mixed_backup = json.loads(json.dumps(corrupt_backup))
        mixed_backup["games"][0]["metadata"]["metadata_locked"] = False
        mixed_backup["games"][0]["metadata"]["locked_fields"] = [
            "overview",
            "bogus",
            "TITLE",
        ]
        _ = library_backup.apply_library_backup(mixed_backup, merge_mode="overwrite")
        merged = _get_game_record(gid)
        assert merged["metadata_locked"] == 0
        assert merged["locked_fields"] == ["title", "overview"]

        # Explicit empty list clears individual locks in overwrite mode.
        clear_backup = json.loads(json.dumps(corrupt_backup))
        clear_backup["games"][0]["metadata"]["metadata_locked"] = False
        clear_backup["games"][0]["metadata"]["locked_fields"] = []
        _ = library_backup.apply_library_backup(clear_backup, merge_mode="overwrite")
        merged = _get_game_record(gid)
        assert merged["metadata_locked"] == 0
        assert merged["locked_fields"] == []

    def test_fill_missing_preserves_existing_locks_and_fills_unset_locks(self) -> None:
        gid_locked = database.add_game(
            "Already Locked",
            "/games/a/game.exe",
            f95_url="https://f95zone.to/threads/a.4203/",
        )
        gid_open = database.add_game(
            "Unlocked Local",
            "/games/b/game.exe",
            f95_url="https://f95zone.to/threads/b.4204/",
        )
        assert gid_locked is not None and gid_open is not None
        _ = database.update_game(
            gid_locked,
            {"metadata_locked": True, "locked_fields": ["cover_image_path"]},
        )

        incoming: dict[str, object] = {
            "format": library_backup.BACKUP_FORMAT,
            "format_version": 1,
            "exported_at": "2026-06-01T00:00:00+00:00",
            "app": {"name": "wLib", "version": "1.4.0"},
            "selected_sections": ["user_state"],
            "games": [
                {
                    "uid": _get_game_record(gid_locked)["sync_uid"],
                    "metadata": {
                        "title": "Already Locked",
                        "f95_url": "https://f95zone.to/threads/a.4203/",
                        "metadata_locked": False,
                        "locked_fields": [],
                    },
                },
                {
                    "uid": _get_game_record(gid_open)["sync_uid"],
                    "metadata": {
                        "title": "Unlocked Local",
                        "f95_url": "https://f95zone.to/threads/b.4204/",
                        "metadata_locked": True,
                        "locked_fields": ["title", "tags"],
                    },
                },
            ],
        }
        _ = library_backup.apply_library_backup(incoming, merge_mode="fill_missing")

        rec_locked = _get_game_record(gid_locked)
        assert rec_locked["metadata_locked"] == 1
        assert rec_locked["locked_fields"] == ["cover_image_path"]

        rec_open = _get_game_record(gid_open)
        assert rec_open["metadata_locked"] == 1
        assert rec_open["locked_fields"] == ["title", "tags"]

    def test_sync_round_trip_preserves_locks_and_guards_imported_lc_tags(self) -> None:
        gid = database.add_game(
            "Sync Game",
            "/games/sync-game/game.exe",
            f95_url="https://f95zone.to/threads/sync.4205/",
            tags="custom-tag",
        )
        assert gid is not None
        _ = database.update_game(
            gid,
            {
                "metadata_locked": False,
                "locked_fields": ["tags", "screenshots"],
            },
        )
        sync_payload = library_backup.build_library_backup(
            {"sections": list(library_backup.SYNC_SECTIONS)}
        )
        exported_meta = sync_payload["games"][0]["metadata"]
        assert exported_meta["metadata_locked"] == 0
        assert exported_meta["locked_fields"] == ["tags", "screenshots"]

        # Simulate external import merging private _lc_source_tags into a tag-locked game.
        external_import = json.loads(json.dumps(sync_payload))
        external_import["games"][0]["_lc_source_tags"] = ["lc-extra-tag"]
        _ = library_backup.apply_library_backup(
            external_import,
            merge_mode="fill_missing",
            merge_imported_source_tags=True,
        )
        rec = _get_game_record(gid)
        assert rec["tags"] == "custom-tag"
        assert rec["source_tags"] is None

        # Verify column exists cleanly after repeated init_db migration.
        database.init_db()
        with closing(database.get_connection()) as conn:
            cols = {
                row[1] for row in conn.execute("PRAGMA table_info(games)").fetchall()
            }
        assert "metadata_locked" in cols
        assert "locked_fields" in cols


class TestTagScreenshotsAndThreadResets:
    def test_locked_tags_guard_incoming_tags_and_removed_source(self) -> None:
        from core.sources.base import SourceRef
        from core.sources.service import merge_game_tags

        row = {
            "tags": "rpg, my-custom-tag",
            "f95_tags": "rpg",
            "source_tags": json.dumps({"dlsite": ["moe"]}),
            "user_f95_tags": "",
            "tags_user_edited": 1,
            "metadata_locked": 0,
            "locked_fields": ["tags"],
        }
        # Incoming tags from an active source while locked: no change.
        assert (
            merge_game_tags(
                row,
                [SourceRef("dlsite", "RJ1", "https://dlsite.com/RJ1")],
                {"dlsite": {"tags": ["new-tag"]}},
                catalog_on=True,
                tags_enabled=True,
            )
            == {}
        )
        # Removed/ignored source while locked: tags and baselines stay frozen.
        assert (
            merge_game_tags(
                row,
                [],
                {},
                catalog_on=True,
                tags_enabled=True,
            )
            == {}
        )

    def test_delayed_gallery_refresh_and_site_off_display_policy(self) -> None:
        from core.source_choices import SOURCES_OFF_SETTING, forget_sites_off
        from core.sources.f95_checks import update_thread_edit_metadata

        url = "https://f95zone.to/threads/gallery-lock.9001/"
        gid = database.add_game(
            "Gallery Lock",
            "/games/gallery/game.exe",
            f95_url=url,
            screenshots=["https://attachments.f95zone.to/2026/01/kept.jpg"],
        )
        assert gid is not None
        _ = database.update_game(gid, {"locked_fields": ["screenshots"]})

        # Delayed F95 thread page read delivers new screenshots AND operational
        # edit/completion metadata.
        finished = update_thread_edit_metadata(
            url,
            {
                "thread_main_post_checked_at": "2026-12-16T00:00:00Z",
                "thread_main_post_last_edit_at": "2026-12-15T00:00:00Z",
                "thread_completed": True,
                "screenshots": ["https://attachments.f95zone.to/2026/12/new.jpg"],
            },
        )
        assert finished == [gid]
        row = database.get_game(gid)
        assert row is not None
        # Operational state advanced, while locked gallery stayed frozen.
        assert row["thread_completed"] == 1
        assert json.loads(str(row["screenshots"])) == [
            "https://attachments.f95zone.to/2026/01/kept.jpg"
        ]

        # Display time applies current sources_off policy without erasing stored URLs.
        api = _new_api()
        try:
            shown = api.get_game_screenshots(gid)
            assert shown["success"] is True
            assert len(shown["screenshots"]) == 1
            assert (
                shown["screenshots"][0]["full"]
                == "https://attachments.f95zone.to/2026/01/kept.jpg"
            )

            from core.sources.identity import thread_identity

            ref = thread_identity("f95", url)
            assert ref is not None
            database.update_game(gid, {"ignored_sources": [ref.key]})
            assert api.get_game_screenshots(gid)["screenshots"] == []
            database.update_game(gid, {"ignored_sources": []})
            assert api.get_game_screenshots(gid)["screenshots"] == shown["screenshots"]

            database.update_setting(SOURCES_OFF_SETTING, json.dumps(["f95"]))
            forget_sites_off()
            hidden = api.get_game_screenshots(gid)
            assert hidden["success"] is True
            assert hidden["screenshots"] == []
            # Underlying stored gallery is still preserved.
            assert json.loads(str(database.get_game(gid)["screenshots"])) == [
                "https://attachments.f95zone.to/2026/01/kept.jpg"
            ]
        finally:
            database.update_setting(SOURCES_OFF_SETTING, "[]")
            forget_sites_off()
            api.source_resolver.shutdown()

    def test_thread_change_and_migration_undo_preserve_locked_fields_and_version_checks(
        self, tmp_path, monkeypatch
    ) -> None:
        import sqlite3
        from catalog_server.store import CATALOG_SCHEMA
        from core import catalog_discover
        from core.catalog import CatalogClient

        monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
        monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
        database.init_db()
        database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
        database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
        database.update_setting("catalog_enabled", "1")
        monkeypatch.setattr(
            CatalogClient, "start_background", lambda self, force=False: True
        )

        # Build a tiny catalog with old removed thread 5001 and new live thread 5002.
        cat_path = tmp_path / "catalog.db"
        with closing(sqlite3.connect(cat_path)) as conn:
            conn.executescript(CATALOG_SCHEMA)
            conn.executescript(
                """
                INSERT INTO f95_threads (thread_id, title, creator, version, url, screens, first_seen, last_seen, removed_at) VALUES
                  (5001, 'Old Title', 'Old Dev', '1.0', 'https://f95zone.to/threads/5001/', '["https://attachments.f95zone.to/old.jpg"]', '2026-01-01', '2026-01-01', '2026-12-01T00:00:00Z'),
                  (5002, 'New Title', 'New Dev', '2.0', 'https://f95zone.to/threads/5002/', '["https://attachments.f95zone.to/new.jpg"]', '2026-01-01', '2026-12-01', NULL);
                INSERT INTO f95_thread_details (thread_id, overview, fetched_at, status) VALUES
                  (5001, 'Old overview', '2026-01-01T00:00:00Z', 'ok'),
                  (5002, 'New overview', '2026-12-01T00:00:00Z', 'ok');
                INSERT INTO game_groups (group_key, src, id) VALUES
                  ('g:new', 'f95', '5002');
                """
            )
            conn.commit()
        gid = database.add_game(
            "My Title",
            "/games/mig/game.exe",
            f95_url="https://f95zone.to/threads/5001/",
            version="1.0",
            screenshots=["https://attachments.f95zone.to/frozen.jpg"],
        )
        assert gid is not None
        _ = database.update_game(
            gid,
            {
                "overview": "Locked overview",
                "f95_latest_version": "1.5",
                "latest_version": "1.5",
                "latest_site": "f95",
                "thread_completed": 1,
                "thread_details_baseline": json.dumps(
                    {"overview": "Old overview", "language": "English"}
                ),
                "language": "English",
                "locked_fields": ["screenshots", "overview"],
            },
        )

        api = Api()
        monkeypatch.setattr(api.catalog, "installed_sha256", lambda: "sha")
        with closing(sqlite3.connect(api.discover_index.path)) as idx:
            idx.executescript(catalog_discover._SCHEMA)
            _ = idx.execute(
                f"INSERT INTO games VALUES ({','.join('?' * catalog_discover._GAME_COLUMNS)})",
                (
                    "g:new",
                    "New Title",
                    "new title",
                    "New Dev",
                    "2.0",
                    "f95",
                    "",
                    catalog_discover.SITE_BITS["f95"],
                    5002,
                    None,
                    "",
                    "",
                    "",
                    None,
                    None,
                    "",
                    None,
                    "2026-12-01",
                    "ongoing",
                    "Ren'Py",
                    4.5,
                    50,
                    100,
                    10,
                    "",
                    100,
                    "new title\nnew dev",
                    "new title",
                    "",
                    "",
                ),
            )
            _ = idx.executemany(
                "INSERT INTO meta (key, value) VALUES (?, ?)",
                [
                    (catalog_discover.META_FORMAT, str(catalog_discover.INDEX_FORMAT)),
                    (catalog_discover.META_BUILT_AT, "2026-12-01T00:00:00Z"),
                ],
            )
            idx.commit()
        try:
            res = api.apply_game_match(gid, "g:new", mode="replace")
            assert res["success"] is True
            assert api.source_resolver.wait_idle(timeout=5.0)
            row = database.get_game(gid)
            assert row is not None
            # Operational thread state cleared for the new thread.
            assert row["f95_url"] == "https://f95zone.to/threads/5002/"
            assert row["f95_latest_version"] == ""
            assert row["thread_completed"] == 0
            # Locked screenshots and overview stayed protected; unlocked language cleared.
            assert json.loads(str(row["screenshots"])) == [
                "https://attachments.f95zone.to/frozen.jpg"
            ]
            assert row["overview"] == "Locked overview"
            assert row["language"] == ""
            # Locked baseline entry preserved, unlocked baseline entry cleared.
            base = json.loads(str(row["thread_details_baseline"]))
            assert base.get("overview") == "Old overview"
            assert "language" not in base
            # Displayed gallery keeps frozen list rather than new thread catalog gallery.
            gallery = api.get_game_screenshots(gid)
            assert [item["full"] for item in gallery["screenshots"]] == [
                "https://attachments.f95zone.to/frozen.jpg"
            ]

            # Version tracking still works on the new thread while locked.
            stored_ver = database.store_thread_update(
                gid,
                "f95",
                "https://f95zone.to/threads/5002/",
                ("2.1", "2026-12-16T00:00:00Z"),
            )
            assert stored_ver is not None
            assert database.get_game(gid)["latest_version"] == "2.1"

            # User edits the locked overview after migrating, then clicks Undo:
            # Undo restores old URL & operational state without losing the protected edit.
            _ = api.update_game(gid, {"overview": "Edited while locked"})
            undo_res = api.undo_game_match(gid, token=res["undo_token"])
            assert undo_res["success"] is True
            assert api.source_resolver.wait_idle(timeout=5.0)
            after_undo = database.get_game(gid)
            assert after_undo is not None
            assert after_undo["f95_url"] == "https://f95zone.to/threads/5001/"
            assert after_undo["f95_latest_version"] == "1.5"
            assert after_undo["thread_completed"] == 1
            assert after_undo["overview"] == "Edited while locked"
            assert json.loads(str(after_undo["screenshots"])) == [
                "https://attachments.f95zone.to/frozen.jpg"
            ]
        finally:
            api.source_resolver.shutdown()


@pytest.mark.parametrize(
    "lock", [{"locked_fields": ["screenshots"]}, {"metadata_locked": True}]
)
def test_lock_freezes_visible_catalog_gallery_over_old_stored_copy(monkeypatch, lock):
    from core import game_lookup

    gid = database.add_game(
        "Gallery",
        "",
        "https://f95zone.to/threads/42/",
        screenshots=["https://old.example/a"],
    )
    assert gid is not None
    api = _new_api()
    monkeypatch.setattr(api, "_catalog_enabled", lambda: True)
    monkeypatch.setattr(
        game_lookup, "f95_thread_screenshots", lambda _: ["https://catalog.example/b"]
    )
    try:
        before = api.get_game_screenshots(gid)["screenshots"]
        assert before[0]["full"] == "https://catalog.example/b"
        assert api.update_game(gid, lock)["success"]
        monkeypatch.setattr(
            game_lookup, "f95_thread_screenshots", lambda _: ["https://new.example/c"]
        )
        # The same images; the credit becomes the saved gallery.
        assert [
            shot["full"] for shot in api.get_game_screenshots(gid)["screenshots"]
        ] == [shot["full"] for shot in before]
        assert json.loads(database.get_game(gid)["screenshots"]) == [
            "https://catalog.example/b"
        ]
    finally:
        api.source_resolver.shutdown()


# --- Commit-time checks (metadata-resolution foundations, task 2.2) ---

_THREAD = "https://f95zone.to/threads/100/"


def _page(game_id: int, values: dict[str, object], at: str) -> bool:
    from core.sources.resolve import store_page_values_for_game

    return store_page_values_for_game(game_id, "f95", "100", values, read_at=at)


def _resolve(game_id: int):
    from core.sources.service import resolve_games

    return resolve_games([game_id])


def _origin(game_id: int, field: str):
    return database.get_field_origins([game_id])[game_id].get(field)


def test_cleared_field_stays_blank_while_a_result_is_pending():
    game_id = database.add_game("Game", "", _THREAD)
    assert game_id is not None
    assert _page(game_id, {"overview": "Old text"}, "2026-11-01T00:00:00Z")
    _ = _resolve(game_id)
    assert database.get_game(game_id)["overview"] == "Old text"
    first = _origin(game_id, "overview")
    assert first is not None and first.value == "Old text"

    # The user clears the field; a newer read is already on its way.
    api = _new_api()
    assert api.update_game(game_id, {"overview": ""})["success"]
    assert _page(game_id, {"overview": "New text"}, "2026-11-02T00:00:00Z")
    _ = _resolve(game_id)
    assert database.get_game(game_id)["overview"] == ""
    # The former baseline did not authorize a refill; the origin did not move.
    assert _origin(game_id, "overview") == first
    api.source_resolver.shutdown()


@pytest.mark.parametrize("reset", [False, True])
def test_late_edit_between_read_and_commit_is_kept(monkeypatch, reset):
    from core.sources import service

    game_id = database.add_game("Game", "", _THREAD)
    assert game_id is not None
    assert _page(game_id, {"developer": "Dev"}, "2026-11-01T00:00:00Z")
    _ = _resolve(game_id)
    assert database.get_game(game_id)["developer"] == "Dev"
    assert _page(game_id, {"developer": "Dev 2"}, "2026-11-02T00:00:00Z")

    real_sources = service.sources_for_games_detailed
    edited = False

    def edit_while_reading(games, **kwargs):
        nonlocal edited
        found = real_sources(games, **kwargs)
        if not edited:
            edited = True
            _ = database.update_game(game_id, {"developer": "Typed by user"})
        return found

    monkeypatch.setattr(service, "sources_for_games_detailed", edit_while_reading)
    forced = {game_id: frozenset({"developer"})} if reset else None
    _ = service.resolve_games([game_id], force_fields=forced)
    assert edited
    assert database.get_game(game_id)["developer"] == "Typed by user"
    assert _origin(game_id, "developer").value == "Dev"


def test_locked_blank_is_never_filled_and_gets_no_origin():
    game_id = database.add_game("Game", "", _THREAD)
    assert game_id is not None
    _ = database.update_game(game_id, {"locked_fields": ["overview"]})
    assert _page(game_id, {"overview": "Source text"}, "2026-11-01T00:00:00Z")
    _ = _resolve(game_id)
    assert database.get_game(game_id)["overview"] == ""
    assert _origin(game_id, "overview") is None


def test_site_turned_off_gives_no_late_value(monkeypatch):
    from core.sources import service

    game_id = database.add_game("Game", "", _THREAD)
    assert game_id is not None
    assert _page(game_id, {"engine": "Ren'Py"}, "2026-11-01T00:00:00Z")

    real_sources = service.sources_for_games_detailed
    turned_off = False

    def turn_off_while_reading(games, **kwargs):
        nonlocal turned_off
        found = real_sources(games, **kwargs)
        if not turned_off:
            turned_off = True
            database.update_settings({"sources_off": json.dumps(["f95"])})
        return found

    monkeypatch.setattr(service, "sources_for_games_detailed", turn_off_while_reading)
    _ = _resolve(game_id)
    assert turned_off
    # Eligibility was checked again inside the write transaction.
    assert database.get_game(game_id)["engine"] == ""
    assert _origin(game_id, "engine") is None

    # A page answer that arrives after the site was turned off stores nothing.
    assert not _page(game_id, {"engine": "Unity"}, "2026-11-02T00:00:00Z")
    stored = [
        obs.value
        for obs in database.get_field_evidence([game_id])[game_id]
        if obs.field == "engine"
    ]
    assert stored == ["Ren'Py"]


def test_copied_equal_value_is_never_adopted_or_replaced():
    """configure-metadata-preferences: an explicit copy stays personal."""
    api = _new_api()
    try:
        game_id = database.add_game("Copy", "", _THREAD)
        assert game_id is not None
        # Copy before any automatic baseline exists.
        assert _page(game_id, {"overview": "Same text"}, "2026-11-01T00:00:00Z")
        assert api.copy_game_field_value(game_id, "overview", "f95")["success"]
        _ = _resolve(game_id)
        game = _get_game_record(game_id)
        assert game["overview"] == "Same text"
        assert game["metadata_personal_fields"] == ["overview"]
        raw = database.get_game(game_id)
        assert raw is not None
        baseline = json.loads(str(raw["thread_details_baseline"] or "{}"))
        assert "overview" not in baseline
        assert _origin(game_id, "overview") is None
        assert _page(game_id, {"overview": "New text"}, "2026-11-02T00:00:00Z")
        _ = _resolve(game_id)
        assert _get_game_record(game_id)["overview"] == "Same text"
        # Site ratings stay read-only: they cannot be copied.
        refused = api.copy_game_field_value(game_id, "rating", "f95")
        assert refused["error_code"] == "invalid_field"
    finally:
        api.source_resolver.shutdown()


def test_locked_blank_stays_blank_under_a_field_order():
    game_id = database.add_game("Game", "", _THREAD)
    assert game_id is not None
    _ = database.update_game(game_id, {"locked_fields": ["overview"]})
    database.update_setting("metadata_field_order", '{"overview": ["f95"]}')
    assert _page(game_id, {"overview": "Source text"}, "2026-11-01T00:00:00Z")
    _ = _resolve(game_id)
    assert _get_game_record(game_id)["overview"] == ""
    assert _origin(game_id, "overview") is None

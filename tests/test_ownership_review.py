# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the one-time legacy ownership upgrade review."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from core import database, dlsite_import
from core.api import Api
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)
from core.library_backup import (
    BACKUP_FORMAT,
    BACKUP_FORMAT_VERSION,
    build_library_backup,
    build_sync_backup,
    import_library_backup,
)
from core.library_sync import FolderLocation, SyncManager


def _create_pre_ownership_db(db_path: Path) -> None:
    """Create a schema matching pre-ownership wLib (no `games.ownership` column)."""
    with closing(sqlite3.connect(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE games (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                f95_url TEXT,
                exe_path TEXT NOT NULL,
                version TEXT,
                progress TEXT DEFAULT '',
                developer TEXT DEFAULT '',
                last_played TIMESTAMP,
                cover_image_path TEXT,
                playtime_seconds INTEGER DEFAULT 0,
                last_installed_at TIMESTAMP,
                play_status TEXT DEFAULT 'not_started'
            );
            CREATE TABLE settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE play_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
                version TEXT NOT NULL DEFAULT '',
                started_at TEXT NOT NULL,
                ended_at TEXT,
                duration_seconds INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        conn.commit()


def _make_api() -> Api:
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    return Api()


def _raw_ownership(db_path: Path, game_id: int) -> str:
    with closing(sqlite3.connect(db_path)) as conn:
        row = conn.execute(
            "SELECT ownership FROM games WHERE id = ?", (game_id,)
        ).fetchone()
    assert row is not None
    return str(row[0] or "")


def test_legacy_upgrade_captures_only_pathless_evidence_and_survives_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "legacy.db"
    _create_pre_ownership_db(db_path)

    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute(
            "INSERT INTO games (id, title, exe_path, playtime_seconds) VALUES (1, 'Installed Game', '/games/a/game.exe', 3600)"
        )
        conn.execute(
            "INSERT INTO games (id, title, exe_path, playtime_seconds) VALUES (2, 'Played Before', '', 1200)"
        )
        conn.execute(
            "INSERT INTO games (id, title, exe_path, playtime_seconds) VALUES (3, 'Session Only', '', 0)"
        )
        conn.execute(
            "INSERT INTO play_sessions (game_id, version, started_at, ended_at, duration_seconds) VALUES (3, '1.0', '2026-01-01T10:00:00Z', '2026-01-01T10:30:00Z', 1800)"
        )
        conn.execute(
            "INSERT INTO games (id, title, exe_path, last_installed_at) VALUES (4, 'Installed Before', '', '2026-02-15T12:00:00Z')"
        )
        conn.execute(
            "INSERT INTO games (id, title, exe_path, playtime_seconds) VALUES (5, 'Plain Wishlist', '', 0)"
        )
        conn.commit()

    monkeypatch.setattr(database, "DB_PATH", str(db_path))
    database.init_db()

    api = _make_api()
    review = api.get_ownership_review()
    assert review["success"] is True
    assert review["dismissed"] is False
    candidates = review["candidates"]
    assert isinstance(candidates, list)
    assert [c["id"] for c in candidates] == [4, 2, 3]  # alphabetical by title
    by_id = {c["id"]: c for c in candidates}
    assert by_id[2]["playtime_seconds"] == 1200
    assert by_id[3]["session_count"] == 1
    assert by_id[4]["last_installed_at"] == "2026-02-15T12:00:00Z"

    # No entry was auto-converted on upgrade.
    for gid in (1, 2, 3, 4, 5):
        assert _raw_ownership(db_path, gid) == ""
    games = {g["id"]: g for g in database.get_all_games()}
    assert games[1]["ownership"] == "owned"
    assert games[2]["ownership"] == "wishlist"
    assert games[3]["ownership"] == "wishlist"
    assert games[4]["ownership"] == "wishlist"
    assert games[5]["ownership"] == "wishlist"

    # Restart + forced second migration never recaptures or changes cohort.
    new_pathless = database.add_game(
        title="Added Later",
        exe_path="",
        ownership="wishlist",
    )
    database.update_game(new_pathless, {"playtime_seconds": 500})
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("PRAGMA user_version = 0")
        conn.commit()
    database.init_db()

    review_again = api.get_ownership_review()
    assert [c["id"] for c in review_again["candidates"]] == [4, 2, 3]


def test_review_rechecks_edited_installed_and_deleted_entries_and_selective_accept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "review_edits.db"
    _create_pre_ownership_db(db_path)

    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute(
            "INSERT INTO games (id, title, exe_path, playtime_seconds) VALUES (1, 'Keep Wishlist', '', 900)"
        )
        conn.execute(
            "INSERT INTO games (id, title, exe_path, playtime_seconds) VALUES (2, 'Accept Owned', ?, 1800)",
            (" \t\n",),
        )
        conn.execute(
            "INSERT INTO games (id, title, exe_path, playtime_seconds) VALUES (3, 'Edited Unknown', '', 600)"
        )
        conn.execute(
            "INSERT INTO games (id, title, exe_path, playtime_seconds) VALUES (4, 'Reinstalled', '', 600)"
        )
        conn.execute(
            "INSERT INTO games (id, title, exe_path, playtime_seconds) VALUES (5, 'Deleted', '', 600)"
        )
        conn.commit()

    monkeypatch.setattr(database, "DB_PATH", str(db_path))
    database.init_db()
    api = _make_api()

    # User edits three candidates while review is still open.
    database.update_game(3, {"ownership": "unknown"})
    database.update_game(4, {"exe_path": "/games/reinstalled/game.exe"})
    database.delete_game(5)

    review = api.get_ownership_review()
    assert review["dismissed"] is False
    assert [c["id"] for c in review["candidates"]] == [2, 1]

    # Submit includes edited/deleted IDs alongside accepted ID 2, omits ID 1.
    applied = api.apply_ownership_review([2, 3, 4, 5])
    assert applied["success"] is True
    assert applied["updated"] == 1
    assert applied["changed_game_ids"] == [2]

    # Only accepted candidate 2 changed; 1 stays legacy wishlist; 3 stays unknown.
    assert _raw_ownership(db_path, 2) == "owned"
    assert _raw_ownership(db_path, 1) == ""
    assert _raw_ownership(db_path, 3) == "unknown"

    # Review stays closed across restarts and rejects late submissions.
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("PRAGMA user_version = 0")
        conn.commit()
    database.init_db()

    after = api.get_ownership_review()
    assert after["dismissed"] is True
    assert after["candidates"] == []

    second_apply = api.apply_ownership_review([1])
    assert second_apply["success"] is True
    assert second_apply["updated"] == 0
    assert _raw_ownership(db_path, 1) == ""


def test_review_cohort_ignores_concurrent_first_sync_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Device A has an upgraded DB with one installed legacy game (raw ownership '')
    # and one pathless legacy game with playtime (raw ownership '').
    db_a = tmp_path / "device_a.db"
    _create_pre_ownership_db(db_a)
    with closing(sqlite3.connect(db_a)) as conn:
        conn.execute(
            "INSERT INTO games (id, title, exe_path, playtime_seconds) VALUES (1, 'Remote Installed', '/games/r/game.exe', 7200)"
        )
        conn.execute(
            "INSERT INTO games (id, title, exe_path, playtime_seconds) VALUES (2, 'Remote Pathless Played', '', 2400)"
        )
        conn.commit()

    monkeypatch.setattr(database, "DB_PATH", str(db_a))
    database.init_db()
    sync_dir = tmp_path / "sync_folder"
    sync_dir.mkdir()
    database.update_setting("sync_location", "folder")
    loc_a = FolderLocation(str(sync_dir))
    assert SyncManager(loc_a).run()["state"] == "idle"

    # Device B upgrades its own legacy DB with one local candidate, then runs first sync.
    db_b = tmp_path / "device_b.db"
    _create_pre_ownership_db(db_b)
    with closing(sqlite3.connect(db_b)) as conn:
        conn.execute(
            "INSERT INTO games (id, title, exe_path, playtime_seconds) VALUES (10, 'Local Legacy Candidate', '', 1500)"
        )
        conn.commit()

    monkeypatch.setattr(database, "DB_PATH", str(db_b))
    database.init_db()

    before_sync = database.get_ownership_review_candidates()
    assert before_sync["dismissed"] is False
    assert [c["id"] for c in before_sync["candidates"]] == [10]

    database.update_setting("sync_location", "folder")
    sync_b = SyncManager(FolderLocation(str(sync_dir)))
    assert sync_b.run()["state"] == "needs_choice"
    assert sync_b.run("merge-once")["state"] == "idle"

    # After sync, Device B has all three games, Remote Installed is Owned + Not installed,
    # and ONLY the pre-upgrade local candidate (id 10) is in the review cohort.
    games_by_title = {g["title"]: g for g in database.get_all_games()}
    assert set(games_by_title) == {
        "Local Legacy Candidate",
        "Remote Installed",
        "Remote Pathless Played",
    }
    assert games_by_title["Remote Installed"]["ownership"] == "owned"
    assert games_by_title["Remote Installed"]["exe_path"] == ""

    after_sync = database.get_ownership_review_candidates()
    assert after_sync["dismissed"] is False
    assert [c["id"] for c in after_sync["candidates"]] == [10]


def test_dismissed_and_empty_cohorts_stay_closed_across_imports_and_stay_device_local(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Case 1: Empty upgrade cohort (no pathless games with history).
    empty_db = tmp_path / "empty_cohort.db"
    _create_pre_ownership_db(empty_db)
    with closing(sqlite3.connect(empty_db)) as conn:
        conn.execute(
            "INSERT INTO games (id, title, exe_path, playtime_seconds) VALUES (1, 'Plain Wish', '', 0)"
        )
        conn.commit()

    monkeypatch.setattr(database, "DB_PATH", str(empty_db))
    database.init_db()
    api = _make_api()

    initial = api.get_ownership_review()
    assert initial["dismissed"] is True
    assert initial["candidates"] == []

    # Importing a backup with pathless playtime games cannot reopen review.
    backup_payload = {
        "format": BACKUP_FORMAT,
        "format_version": BACKUP_FORMAT_VERSION,
        "exported_at": "2026-03-01T00:00:00Z",
        "sections": ["games"],
        "games": [
            {
                "metadata": {"title": "Backup Pathless Played", "developer": "Dev"},
                "user_state": {"playtime_seconds": 3600},
            }
        ],
    }
    backup_file = tmp_path / "backup.json"
    backup_file.write_text(json.dumps(backup_payload), encoding="utf-8")
    import_library_backup(str(backup_file))
    assert api.get_ownership_review()["dismissed"] is True

    # DLsite purchase import cannot reopen review.
    purchase = {
        "workno": "RJ900001",
        "title": "DLsite Bought Game",
        "original_title": "",
        "developer": "Circle",
        "work_type": "RPG",
        "image_url": "",
        "dlsite_url": "https://www.dlsite.com/maniax/work/=/product_id/RJ900001.html",
    }
    dlsite_import.import_purchases({"RJ900001": purchase}, ["RJ900001"])
    assert api.get_ownership_review()["dismissed"] is True

    # Adding a new pathless game with playtime via wishlist/F95 import cannot reopen review.
    wish_id = database.add_game(
        title="Imported Wish",
        exe_path="",
        f95_url="https://f95zone.to/threads/990001/",
        ownership="wishlist",
    )
    database.update_game(wish_id, {"playtime_seconds": 900})
    assert api.get_ownership_review()["dismissed"] is True

    # Case 2: Non-empty cohort explicitly dismissed stays closed after imports and restart.
    dismiss_db = tmp_path / "dismissed.db"
    _create_pre_ownership_db(dismiss_db)
    with closing(sqlite3.connect(dismiss_db)) as conn:
        conn.execute(
            "INSERT INTO games (id, title, exe_path, playtime_seconds) VALUES (1, 'Legacy Played', '', 1200)"
        )
        conn.commit()
    monkeypatch.setattr(database, "DB_PATH", str(dismiss_db))
    database.init_db()
    api2 = _make_api()

    assert len(api2.get_ownership_review()["candidates"]) == 1
    assert api2.dismiss_ownership_review()["success"] is True
    assert _raw_ownership(dismiss_db, 1) == ""
    import_library_backup(str(backup_file))
    with closing(sqlite3.connect(dismiss_db)) as conn:
        conn.execute("PRAGMA user_version = 0")
        conn.commit()
    database.init_db()
    assert api2.get_ownership_review() == {
        "success": True,
        "dismissed": True,
        "candidates": [],
    }

    # Device-local review settings must never leak into backups or sync payloads.
    full_backup = build_library_backup()
    sync_backup = build_sync_backup("2026-03-01T00:00:00Z", "dev-1")
    for payload in (full_backup, sync_backup):
        settings = payload.get("settings") or {}
        for key in (
            database.OWNERSHIP_REVIEW_CAPTURED_SETTING,
            database.OWNERSHIP_REVIEW_CANDIDATES_SETTING,
            database.OWNERSHIP_REVIEW_DISMISSED_SETTING,
        ):
            assert key not in settings

    # Invalid input to apply_ownership_review fails cleanly without raising.
    bad = api2.apply_ownership_review("not-a-list")
    assert bad["success"] is False
    assert bad["error_code"] == "invalid_game_ids"
    assert json.loads(
        database.get_setting(database.OWNERSHIP_REVIEW_CANDIDATES_SETTING) or "[]"
    ) == [1]

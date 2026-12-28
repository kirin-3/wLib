# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
import errno
import json
import re
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
import os
from typing import cast
from core import database
from core.recommendations import LibraryGame
from core.database import (
    get_tag_colors,
    CANONICAL_PLAY_STATUSES,
    DEFAULT_PLAY_STATUS,
    PLAY_STATUS_LABELS,
    DEFAULT_LAUNCH_MODE,
    RPGMAKER_LINUX_RUNNER_SETTING,
    SYNC_GAME_COLUMNS,
    init_db,
    get_connection,
    add_game,
    insert_wishlist_game,
    add_game_launch_target,
    delete_game,
    delete_game_launch_target,
    find_game_by_f95_url,
    list_game_launch_targets,
    list_launch_targets_for_games,
    update_game,
    update_game_launch_target,
    get_all_games,
    get_game,
    get_collections,
    get_custom_play_statuses,
    get_library_filter_presets,
    get_library_folders,
    read_library_folders,
    get_save_backup_keep,
    get_setting,
    update_setting,
    normalize_launch_mode,
    normalize_play_status,
    play_status_label,
    reorder_game_launch_targets,
    update_custom_play_statuses,
    update_playtime,
    start_play_session,
    record_play_tick,
    get_play_sessions,
    create_collection,
    rename_collection,
    delete_collection,
    reorder_collections,
    set_game_collections,
    set_sandbox_for_all_games,
    set_sandbox_for_games,
    _coerce_sort_order,
    _read_collections,
    link_match_allowed,
    find_games_by_links,
    get_game_links,
    replace_game_links,
)


def test_game_links_migrate_existing_database_and_cascade():
    game_id = add_game("Existing game", "")
    with closing(get_connection()) as conn:
        conn.execute("DROP TABLE game_links")
        conn.commit()
    init_db()
    init_db()
    assert get_game_links(game_id) == []
    link = {"url": "https://store.steampowered.com/app/123/"}
    replace_game_links(game_id, "page", [link])
    with closing(get_connection()) as conn:
        assert [row[1] for row in conn.execute("PRAGMA table_info(game_links)")] == [
            "id",
            "game_id",
            "source",
            "external_id",
            "url",
            "origin",
            "created_at",
        ]
        assert [
            row[2] for row in conn.execute("PRAGMA index_info(idx_game_links_identity)")
        ] == ["source", "external_id"]
    delete_game(game_id)
    assert get_game_links(game_id) == []


def test_game_links_replace_only_origin_and_preserve_unchanged_rows():
    game_id = add_game("Links", "")
    steam = {"url": "https://store.steampowered.com/app/123/"}
    dlsite = {"url": "https://www.dlsite.com/maniax/work/=/product_id/RJ123.html"}
    vndb = {"url": "https://vndb.org/v123"}
    replace_game_links(game_id, "user", [steam])
    replace_game_links(game_id, "f95_post", [steam, dlsite, dlsite])
    assert len(get_game_links(game_id)) == 2
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    with closing(get_connection()) as conn:
        before = conn.execute("SELECT * FROM game_links ORDER BY id").fetchall()
    replace_game_links(game_id, "f95_post", [dlsite, steam])
    assert get_setting("sync_local_modified_at") == "2000-01-01T00:00:00Z"
    with closing(get_connection()) as conn:
        assert conn.execute("SELECT * FROM game_links ORDER BY id").fetchall() == before
    replace_game_links(game_id, "f95_post", [vndb])
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"
    assert [link["source"] for link in get_game_links(game_id)] == ["steam", "vndb"]
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    replace_game_links(game_id, "f95_post", [])
    assert [link["source"] for link in get_game_links(game_id)] == ["steam"]
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"


@pytest.mark.parametrize(
    ("local_f95", "local_lc", "incoming_f95", "incoming_lc", "allowed"),
    [
        ("100/", "10/", "100/", "10/", True),
        ("100/", "", "200/", "", False),
        ("100/", "10/", "100/", "20/", False),
        ("", "", "100/", "10/", True),
        ("100/", "10/", "", "", True),
        ("game-a.100/page-2", "", "100/", "", True),
    ],
)
def test_link_match_allowed_by_thread(
    local_f95, local_lc, incoming_f95, incoming_lc, allowed
):
    f95 = "https://f95zone.to/threads/"
    lc = "https://lewdcorner.com/threads/"
    local = {
        "f95_url": f95 + local_f95 if local_f95 else "",
        "lc_url": lc + local_lc if local_lc else "",
    }
    assert (
        link_match_allowed(
            local,
            f95 + incoming_f95 if incoming_f95 else "",
            lc + incoming_lc if incoming_lc else "",
        )
        is allowed
    )


def test_game_links_match_exact_work_ids_and_report_ambiguity():
    first = add_game("First", "")
    second = add_game("Second", "")
    links = [{"url": "https://store.steampowered.com/app/123/"}]
    for game_id in (first, second):
        replace_game_links(game_id, "page", links)
    assert find_games_by_links(links) == [first, second]
    assert (
        find_games_by_links([{"url": "https://store.steampowered.com/app/12/"}]) == []
    )
    creator_links = [
        {"url": "https://www.patreon.com/developer"},
        {"url": "https://subscribestar.adult/developer"},
        {"url": "https://developer.gumroad.com/l/game"},
        {"url": "https://example.com/developer"},
    ]
    replace_game_links(first, "user", creator_links)
    assert find_games_by_links(creator_links) == []


def test_game_links_filter_conflicting_threads():
    f95 = "https://f95zone.to/threads/"
    first = add_game("First", "", f95 + "100/")
    second = add_game("Second", "", f95 + "200/")
    links = [{"url": "https://dev.itch.io/game-a"}]
    for game_id in (first, second):
        replace_game_links(game_id, "f95_post", links)

    assert find_games_by_links(links, f95_url=f95 + "300/") == []
    assert find_games_by_links(links, f95_url=f95 + "100/") == [first]
    assert find_games_by_links(links) == [first, second]


def test_game_links_full_replace_keeps_identical_links_from_any_origin():
    game_id = add_game("Links", "")
    steam = {"url": "https://store.steampowered.com/app/123/"}
    vndb = {"url": "https://vndb.org/v123"}
    replace_game_links(game_id, "f95_post", [steam])
    replace_game_links(game_id, "page", [vndb])
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    replace_game_links(game_id, "backup", [steam, vndb], replace_all=True)
    assert get_setting("sync_local_modified_at") == "2000-01-01T00:00:00Z"
    replace_game_links(game_id, "backup", [vndb], replace_all=True)
    assert [link["source"] for link in get_game_links(game_id)] == ["vndb"]
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"


def test_game_links_url_changes_mark_sync_and_keep_other_origins():
    game_id = add_game("Links", "")
    replace_game_links(game_id, "page", [{"url": "https://vndb.org/v1"}])
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    replace_game_links(game_id, "page", [{"url": "https://vndb.org/v1/"}])
    assert get_game_links(game_id)[0]["url"] == "https://vndb.org/v1/"
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"
    with pytest.raises(ValueError, match="origin"):
        replace_game_links(game_id, "invalid", [])


def test_game_links_concurrent_origins_share_one_identity(monkeypatch):
    """Two saves of the same link must not race the unique constraint."""
    game_id = add_game("Concurrent links", "")
    real_get_connection = get_connection

    class SlowFetchCursor:
        def __init__(self, cursor):
            self._cursor = cursor

        def fetchall(self):
            rows = self._cursor.fetchall()
            # Give both threads time to finish reading before either writes.
            time.sleep(0.5)
            return rows

        def __getattr__(self, name):
            return getattr(self._cursor, name)

    class SlowReadConnection:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, sql, params=()):
            cursor = self._conn.execute(sql, params)
            if sql.startswith(
                "SELECT id, source, external_id, url, origin FROM game_links"
            ):
                return SlowFetchCursor(cursor)
            return cursor

        def __getattr__(self, name):
            return getattr(self._conn, name)

    monkeypatch.setattr(
        "core.database.get_connection",
        lambda: SlowReadConnection(real_get_connection()),
    )

    errors: list[BaseException] = []
    barrier = threading.Barrier(2)
    link = {"url": "https://store.steampowered.com/app/123/"}

    def save(origin: str) -> None:
        barrier.wait()
        try:
            replace_game_links(game_id, origin, [link])
        except Exception as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=save, args=("user",)),
        threading.Thread(target=save, args=("page",)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert [game_link["id"] for game_link in get_game_links(game_id)] == ["123"]


def test_tag_colors_validation_and_sync_tracking():
    assert get_tag_colors() == {}
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    update_setting(
        "tag_colors",
        json.dumps({" Sandbox ": "green", "": "red", "x": "magenta", "y": 1}),
    )
    assert get_tag_colors() == {"sandbox": "green"}
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"
    for invalid in ("not json", "[]", "null"):
        update_setting("tag_colors", invalid)
        assert get_tag_colors() == {}


def test_sync_change_tracking():
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    game_id = add_game("Tracking", "/game.exe")
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"
    for fields in ({"rating": "9"}, {"play_status": "Playing"}, {"is_favorite": True}):
        update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
        update_game(game_id, fields)
        assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    conn = get_connection()
    conn.execute("UPDATE games SET thread_completed = 1 WHERE id = ?", (game_id,))
    conn.commit()
    conn.close()
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    update_playtime(game_id, 3)
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    update_game(game_id, {"exe_path": "/new.exe", "launch_mode": "native"})
    update_setting("proton_path", "/proton")
    add_game_launch_target(game_id, "Extra", "/extra.exe")
    init_db()
    init_db()
    assert get_setting("sync_local_modified_at") == "2000-01-01T00:00:00Z"
    update_setting("enable_logging", "true")
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    delete_game(game_id)
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"


def test_unparseable_sync_timestamp_does_not_block_writes():
    from datetime import datetime

    malformed = "2026-W44-3T12:00:00+00:00"
    game_id = add_game("Timestamp", "/game.exe")
    session_id = start_play_session(game_id, "1.0")

    def assert_write_succeeds(action) -> None:
        update_setting("sync_local_modified_at", malformed)
        action()
        stored = get_setting("sync_local_modified_at") or ""
        assert stored != malformed
        datetime.fromisoformat(stored.replace("Z", "+00:00"))

    assert_write_succeeds(lambda: update_game(game_id, {"progress": "notes"}))
    assert_write_succeeds(lambda: add_game("Inserted", ""))
    assert_write_succeeds(lambda: update_setting("collections", "[]"))
    assert_write_succeeds(
        lambda: replace_game_links(game_id, "page", [{"url": "https://vndb.org/v1"}])
    )
    assert_write_succeeds(lambda: start_play_session(game_id, "1.0"))
    assert_write_succeeds(lambda: record_play_tick(game_id, session_id, 60, True))
    disposable = add_game("Delete me", "")
    assert_write_succeeds(lambda: delete_game(disposable))


def test_init_db_rebuilds_every_sync_trigger_with_safe_bump():
    with closing(get_connection()) as conn:
        names = [
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'sync_%'"
            ).fetchall()
        ]
        assert names
        for name in names:
            conn.execute(f"DROP TRIGGER {name}")
            conn.execute(
                f"CREATE TRIGGER {name} AFTER INSERT ON games BEGIN SELECT 1; END"
            )
        conn.commit()

    init_db()

    with closing(get_connection()) as conn:
        rows = conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'sync_%'"
        ).fetchall()
    assert rows
    assert all("86400000" in str(sql) and "unixepoch" in str(sql) for _, sql in rows)


def test_init_db_folds_itch_link_case_and_drops_duplicates():
    game_id = add_game("Itch game", "")
    with closing(get_connection()) as conn:
        for external_id in ("creator/My-Game", "creator/my-game", "creator/Other"):
            conn.execute(
                "INSERT INTO game_links (game_id, source, external_id, url, origin) VALUES (?, 'itch', ?, ?, 'page')",
                (
                    game_id,
                    external_id,
                    f"https://creator.itch.io/{external_id.split('/')[1]}",
                ),
            )
        conn.commit()
    init_db()
    with closing(get_connection()) as conn:
        ids = sorted(
            row[0]
            for row in conn.execute(
                "SELECT external_id FROM game_links WHERE source = 'itch'"
            )
        )
    assert ids == ["creator/my-game", "creator/other"]


def test_last_installed_at_migrates_old_schema():
    game_id = add_game("Older game", "")
    with closing(get_connection()) as conn:
        conn.execute("DROP TRIGGER sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN last_installed_at")
        conn.commit()

    init_db()
    init_db()

    with closing(get_connection()) as conn:
        columns = {row[1]: row[2] for row in conn.execute("PRAGMA table_info(games)")}
    assert columns["last_installed_at"] == "TIMESTAMP"
    assert get_all_games()[0]["id"] == game_id
    assert get_all_games()[0]["last_installed_at"] is None


def test_journal_migrates_old_schema_and_cascades():
    game_id = add_game("Older game", "/game")
    conn = get_connection()
    conn.execute("DROP TRIGGER sync_games_update")
    conn.execute("ALTER TABLE games DROP COLUMN last_played_version")
    conn.execute("ALTER TABLE games DROP COLUMN skipped_version")
    conn.execute("DROP TABLE play_sessions")
    conn.commit()
    conn.close()
    init_db()
    game = get_all_games()[0]
    assert game["last_played_version"] == game["skipped_version"] == ""
    assert get_play_sessions(game_id) == []
    start_play_session(game_id, "0.7")
    delete_game(game_id)
    assert get_play_sessions(game_id) == []


def test_session_ticks_sum_normalized_versions_and_finalize():
    game_id = add_game("Journal", "/game", version="0.8")
    first = start_play_session(game_id, "v0.8")
    assert record_play_tick(game_id, first, 180, True) == ""
    second = start_play_session(game_id, " V 0.8 ")
    assert record_play_tick(game_id, second, 119, False) == ""
    assert record_play_tick(game_id, second, 1, False) == " V 0.8 "
    assert record_play_tick(game_id, second, 0, True) == " V 0.8 "
    sessions = get_play_sessions(game_id)
    assert sessions[0]["duration_seconds"] == 120
    assert all(session["ended_at"] for session in sessions)
    assert get_all_games()[0]["playtime_seconds"] == 300
    record_play_tick(game_id, second, 60, True)
    assert get_all_games()[0]["playtime_seconds"] == 300
    unknown = start_play_session(game_id, "")
    assert record_play_tick(game_id, unknown, 600, True) == " V 0.8 "
    assert get_all_games()[0]["playtime_seconds"] == 900


def test_version_target_session_does_not_change_last_played_version():
    """Playing an older version target for 10 minutes adds playtime without changing last_played_version."""
    game_id = add_game("Journal", "/games/0.9/game.sh", version="0.9")
    assert game_id is not None
    # First reach 5 minutes on installed version 0.9 so last_played_version becomes 0.9.
    current_session = start_play_session(game_id, "0.9")
    assert record_play_tick(game_id, current_session, 300, True) == "0.9"
    # Playing an older version target (0.8) for 10 minutes must not overwrite last_played_version.
    older_session = start_play_session(game_id, "0.8")
    assert (
        record_play_tick(game_id, older_session, 600, True, update_last_played=False)
        == "0.9"
    )
    game = get_all_games()[0]
    assert game["last_played_version"] == "0.9"
    assert game["playtime_seconds"] == 900
    sessions = get_play_sessions(game_id)
    assert {s["version"] for s in sessions} == {"0.9", "0.8"}


def test_tick_for_replaced_session_still_counts_playtime():
    game_id = add_game("Journal", "/game", version="0.8")
    session = start_play_session(game_id, "0.8")
    conn = get_connection()
    _ = conn.execute("DELETE FROM play_sessions WHERE id = ?", (session,))
    conn.commit()
    conn.close()
    assert record_play_tick(game_id, session, 90, False) == ""
    assert get_all_games()[0]["playtime_seconds"] == 90
    assert get_play_sessions(game_id) == []


def test_sessions_and_skip_bump_sync_timestamp():
    game_id = add_game("Journal", "/game")
    before = get_setting("sync_local_modified_at")
    session = start_play_session(game_id, "0.8")
    inserted = get_setting("sync_local_modified_at")
    assert inserted > before
    record_play_tick(game_id, session, 0, True)
    updated = get_setting("sync_local_modified_at")
    assert updated > inserted
    update_game(game_id, {"skipped_version": "0.9"})
    skipped = get_setting("sync_local_modified_at")
    assert skipped > updated
    conn = get_connection()
    conn.execute("DELETE FROM play_sessions WHERE id = ?", (session,))
    conn.commit()
    conn.close()
    assert get_setting("sync_local_modified_at") > skipped


def test_version_change_clears_skip_but_normalized_spelling_preserves_it():
    game_id = add_game("Journal", "/game", version="0.7")
    update_game(game_id, {"skipped_version": "0.8"})
    update_game(game_id, {"version": " V 0.7 "})
    assert get_all_games()[0]["skipped_version"] == "0.8"
    assert update_game(game_id, {"version": "0.8"})["skipped_version"] == ""
    assert get_all_games()[0]["skipped_version"] == ""


def test_screenshot_only_update_does_not_bump_sync_time():
    game_id = add_game("Sync Shots", "/tmp/sync.exe")
    assert game_id is not None
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    conn = get_connection()
    conn.execute(
        "UPDATE games SET screenshots = ? WHERE id = ?",
        ('["https://example.com/a.png"]', game_id),
    )
    conn.commit()
    conn.close()
    assert get_setting("sync_local_modified_at") == "2000-01-01T00:00:00Z"


def assert_raises_value_error(message: str, callback):
    try:
        callback()
    except ValueError as exc:
        assert message in str(exc)
    else:
        raise AssertionError("Expected ValueError")


def test_init_db_removes_legacy_browser_path_and_preserves_other_settings():
    update_setting("playwright_browsers_path", "/shared/browser")
    update_setting("proton_path", "/custom/proton")
    update_setting("custom_key", "preserve")
    init_db()
    assert get_setting("playwright_browsers_path") is None
    assert get_setting("proton_path") == "/custom/proton"
    assert get_setting("custom_key") == "preserve"


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    """Fixture to provide a clean database for each test."""
    db_file = tmp_path / "test_wlib.db"
    monkeypatch.setattr("core.database.DB_PATH", str(db_file))
    init_db()
    # pytest removes tmp_path; deleting the file here races with background
    # threads that still hold it open, which Windows refuses.
    yield


def test_existing_database_gains_thread_completed_with_false_default():
    game_id = add_game("Older game", "")
    assert game_id is not None
    conn = get_connection()
    try:
        conn.execute("DROP TRIGGER sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN thread_completed")
        conn.commit()
    finally:
        conn.close()

    init_db()

    conn = get_connection()
    row = conn.execute(
        "SELECT thread_completed FROM games WHERE id = ?", (game_id,)
    ).fetchone()
    conn.close()
    assert row is not None and row[0] == 0


def test_sandbox_migration_preserves_existing_games_and_wal():
    game_id = add_game("Older game", "/game")
    conn = get_connection()
    try:
        conn.execute("ALTER TABLE games DROP COLUMN sandbox_enabled")
        conn.commit()
    finally:
        conn.close()
    update_setting("sandbox_new_games", "true")
    init_db()
    init_db()
    game = get_all_games()[0]
    assert game["id"] == game_id
    assert game["sandbox_enabled"] == 0
    update_game(game_id, {"sandbox_enabled": "true"})
    assert get_all_games()[0]["sandbox_enabled"] == 1
    update_game(game_id, {"sandbox_enabled": False})
    assert get_all_games()[0]["sandbox_enabled"] == 0
    conn = get_connection()
    try:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    finally:
        conn.close()


@pytest.mark.parametrize("default", ["false", "true"])
def test_new_games_follow_sandbox_default_with_explicit_override(default):
    assert get_setting("sandbox_new_games") == "false"
    assert get_setting("sandboxie_custom_path") == ""
    assert get_setting("locale_emulator_path") == ""
    update_setting("sandbox_new_games", default)
    add_game("Default", "/default")
    add_game("Explicit on", "/on", sandbox_enabled=True)
    add_game("Explicit off", "/off", sandbox_enabled=False)
    games = {game["title"]: game for game in get_all_games()}
    assert games["Default"]["sandbox_enabled"] == int(default == "true")
    assert games["Explicit on"]["sandbox_enabled"] == 1
    assert games["Explicit off"]["sandbox_enabled"] == 0
    update_setting("sandbox_new_games", "false" if default == "true" else "true")
    assert get_all_games() == list(games.values())


@pytest.mark.parametrize("default", ["false", "true"])
def test_new_games_follow_block_network_default_on_linux(default, monkeypatch):
    monkeypatch.setattr("core.database.is_windows", lambda: False)
    assert get_setting("block_network_new_games") == "false"
    update_setting("sandbox_new_games", "false")
    update_setting("block_network_new_games", default)
    add_game("Default", "/default")
    add_game("Explicit on", "/on", block_network=True)
    add_game("Explicit off", "/off", block_network=False)
    with closing(get_connection()) as conn:
        insert_wishlist_game(
            conn.cursor(),
            title="Wishlist",
            f95_url="https://f95zone.to/threads/wish.111/",
        )
        conn.commit()
    games = {game["title"]: game for game in get_all_games()}
    expected = int(default == "true")
    assert games["Default"]["sandbox_enabled"] == 0
    assert games["Default"]["block_network"] == expected
    assert games["Wishlist"]["sandbox_enabled"] == 0
    assert games["Wishlist"]["block_network"] == expected
    assert games["Explicit on"]["block_network"] == 1
    assert games["Explicit off"]["block_network"] == 0
    # Changing the default later leaves existing games unchanged.
    update_setting("block_network_new_games", "false" if default == "true" else "true")
    assert get_all_games() == list(games.values())


@pytest.mark.parametrize("sandbox_default", ["false", "true"])
def test_new_games_block_network_default_requires_sandbox_on_windows(
    sandbox_default, monkeypatch
):
    monkeypatch.setattr("core.database.is_windows", lambda: True)
    update_setting("sandbox_new_games", sandbox_default)
    update_setting("block_network_new_games", "true")
    add_game("Default", "/default")
    add_game("Explicit sandbox on", "/sb-on", sandbox_enabled=True)
    add_game("Explicit sandbox off", "/sb-off", sandbox_enabled=False)
    add_game("Explicit network on", "/net-on", block_network=True)
    add_game("Explicit network off", "/net-off", block_network=False)
    with closing(get_connection()) as conn:
        insert_wishlist_game(
            conn.cursor(),
            title="Wishlist",
            f95_url="https://f95zone.to/threads/win-wish.222/",
        )
        conn.commit()
    games = {game["title"]: game for game in get_all_games()}
    expected = int(sandbox_default == "true")
    assert games["Default"]["sandbox_enabled"] == expected
    assert games["Default"]["block_network"] == expected
    assert games["Wishlist"]["sandbox_enabled"] == expected
    assert games["Wishlist"]["block_network"] == expected
    assert games["Explicit sandbox on"]["block_network"] == 1
    assert games["Explicit sandbox off"]["block_network"] == 0
    assert games["Explicit network on"]["block_network"] == 1
    assert games["Explicit network off"]["block_network"] == 0


@pytest.mark.parametrize("enabled", [True, False])
def test_bulk_sandbox_undo_restores_each_games_choice(enabled):
    before = {
        add_game(f"Game {index}", "/game", sandbox_enabled=index % 3 == 0): index % 3
        == 0
        for index in range(9)
    }
    changed = set_sandbox_for_all_games(enabled)
    assert sorted(changed) == sorted(
        game_id for game_id, was in before.items() if was != enabled
    )
    assert set_sandbox_for_games(changed, not enabled) == len(changed)
    after = {game["id"]: bool(game["sandbox_enabled"]) for game in get_all_games()}
    assert after == before
    assert set_sandbox_for_games([], enabled) == 0


def test_bulk_sandbox_updates_only_changed_games():
    assert set_sandbox_for_all_games(True) == []
    for index in range(40):
        add_game(f"Game {index}", "/game", sandbox_enabled=index < 5)
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    assert len(set_sandbox_for_all_games(True)) == 35
    assert all(game["sandbox_enabled"] == 1 for game in get_all_games())
    assert set_sandbox_for_all_games(True) == []
    assert len(set_sandbox_for_all_games(False)) == 40
    assert all(game["sandbox_enabled"] == 0 for game in get_all_games())
    assert set_sandbox_for_all_games(False) == []
    # Launch configuration stays local and does not mark shared metadata changed.
    assert get_setting("sync_local_modified_at") == "2000-01-01T00:00:00Z"


def test_database_initialization():
    """Test if tables are created and pragma is applied."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = [row[0] for row in cursor.fetchall()]
    assert "games" in tables
    assert "settings" in tables
    assert "game_launch_targets" in tables

    # Check if the migration columns were added
    cursor.execute("PRAGMA table_info(games)")
    columns = [row[1] for row in cursor.fetchall()]
    assert "tags" in columns
    assert "run_wayland" in columns
    assert "thread_main_post_last_edit_at" in columns
    assert "thread_main_post_checked_at" in columns
    assert "launch_mode" in columns
    assert "thread_completed" in columns

    cursor.execute("PRAGMA table_info(game_launch_targets)")
    target_columns = [row[1] for row in cursor.fetchall()]
    assert "game_id" in target_columns
    assert "label" in target_columns
    assert "exe_path" in target_columns
    assert "sort_order" in target_columns
    assert "version" in target_columns
    assert "install_root" in target_columns
    assert "version_kind" in target_columns

    cursor.execute("PRAGMA foreign_keys")
    assert cursor.fetchone()[0] == 1

    cursor.execute(
        "SELECT value FROM settings WHERE key = ?",
        (RPGMAKER_LINUX_RUNNER_SETTING,),
    )
    runner_setting = cursor.fetchone()
    assert runner_setting is not None
    assert runner_setting[0] == ""

    conn.close()


def test_custom_mode_and_status_survive_update_and_startup():
    assert normalize_launch_mode("custom") == "custom"
    assert normalize_play_status(" ") == DEFAULT_PLAY_STATUS
    assert normalize_play_status("x" * 45) == "x" * 40
    game_id = add_game(
        "Custom", "/tmp/game.exe", launch_mode="custom", command_line_args="xsystem35"
    )
    assert game_id is not None
    update_game(game_id, {"play_status": "  Backlog  "})
    assert get_all_games()[0]["play_status"] == "Backlog"
    conn = get_connection()
    conn.execute("UPDATE games SET status = 'completed' WHERE id = ?", (game_id,))
    conn.commit()
    conn.close()
    init_db()
    game = get_all_games()[0]
    assert game["play_status"] == "Backlog"
    assert game["launch_mode"] == "custom"
    assert game["command_line_args"] == "xsystem35"


def test_custom_status_case_only_rename_keeps_games():
    game_id = add_game("Renamed", "/tmp/game.exe")
    assert game_id is not None
    update_custom_play_statuses(["backlog"])
    update_game(game_id, {"play_status": "backlog"})
    update_custom_play_statuses(["Backlog"])
    assert get_all_games()[0]["play_status"] == "backlog"
    update_custom_play_statuses([])
    assert get_all_games()[0]["play_status"] == DEFAULT_PLAY_STATUS


def test_removing_status_resets_game_changed_just_before_the_write(monkeypatch):
    from core import database

    game_id = add_game("Game", "")
    update_custom_play_statuses(["Backlog"])
    changed = False

    def change_status_before_write(statement):
        nonlocal changed
        if not changed and statement.startswith("BEGIN"):
            changed = True
            update_game(game_id, {"play_status": "backlog"})

    def traced_connection():
        conn = get_connection()
        conn.set_trace_callback(change_status_before_write)
        return conn

    monkeypatch.setattr(database, "get_connection", traced_connection)
    update_custom_play_statuses([])
    assert changed
    assert get_all_games()[0]["play_status"] == DEFAULT_PLAY_STATUS


def test_library_folder_read_and_repair_keep_legacy_text_coercion():
    with closing(get_connection()) as conn:
        conn.execute(
            "UPDATE settings SET value = ? WHERE key = 'library_folder'", (b"/old",)
        )
        conn.execute(
            "UPDATE settings SET value = ? WHERE key = 'library_folders'",
            (b'["/other"]',),
        )
        conn.commit()

    # The old setting reads stringified SQLite values before normalization.
    default = str(b"/old")
    assert read_library_folders() == ([default], default)
    assert get_library_folders() == ([default], default)
    assert get_setting("library_folders") == json.dumps([default])


def test_init_db_normalizes_legacy_f95_urls_without_merging_duplicates():
    conn = get_connection()
    conn.executemany(
        "INSERT INTO games (title, exe_path, f95_url) VALUES (?, ?, ?)",
        [
            ("Legacy", "/tmp/a.exe", "https://www.f95zone.to/threads/legacy.1/post-9"),
            ("Kept", "/tmp/b.exe", "https://f95zone.to/threads/dupe.2/"),
            ("Dupe", "/tmp/c.exe", "https://www.f95zone.to/threads/dupe.2"),
        ],
    )
    conn.commit()
    conn.close()
    init_db()
    urls = {game["title"]: game["f95_url"] for game in get_all_games()}
    assert urls == {
        "Legacy": "https://f95zone.to/threads/legacy.1/",
        "Kept": "https://f95zone.to/threads/dupe.2/",
        "Dupe": "https://www.f95zone.to/threads/dupe.2",
    }


def test_imported_custom_statuses_never_shadow_built_in_ones():
    game_id = add_game("Playing", "/tmp/game.exe")
    assert game_id is not None
    update_game(game_id, {"play_status": "Playing"})
    # An imported backup or sync file can hold any list.
    update_setting(
        "custom_play_statuses", '["playing", "replaying", " Backlog ", "backlog", 3]'
    )
    assert get_custom_play_statuses() == ["Backlog"]
    update_custom_play_statuses([])
    assert get_all_games()[0]["play_status"] == "Playing"


def test_add_and_get_game():
    """Test inserting and retrieving a game."""
    game_id = add_game(
        title="Test Game", exe_path="/tmp/game.exe", tags="visual novel, rpg"
    )
    assert game_id is not None

    games = get_all_games()
    assert len(games) == 1
    assert games[0]["title"] == "Test Game"
    assert games[0]["exe_path"] == "/tmp/game.exe"
    assert games[0]["tags"] == "visual novel, rpg"
    assert games[0]["play_status"] == DEFAULT_PLAY_STATUS
    assert games[0]["launch_mode"] == DEFAULT_LAUNCH_MODE
    assert games[0]["launch_targets"] == []


def test_launch_targets_crud_ordering_and_game_payload():
    """Test additional launch targets stay ordered under their parent game."""
    game_id = add_game(title="Multi Part", exe_path="/tmp/main.exe")
    assert game_id is not None

    part_one = add_game_launch_target(game_id, "Part 1", "/tmp/part1.exe")
    part_two = add_game_launch_target(game_id, "Part 2", "/tmp/part2.exe")
    bonus = add_game_launch_target(game_id, "Bonus", "/tmp/bonus.exe")

    assert [target["label"] for target in list_game_launch_targets(game_id)] == [
        "Part 1",
        "Part 2",
        "Bonus",
    ]

    updated = update_game_launch_target(
        part_two["id"], {"label": "Season 2", "exe_path": "/tmp/s2.exe"}
    )
    assert updated is not None
    assert updated["label"] == "Season 2"
    assert updated["exe_path"] == "/tmp/s2.exe"

    reordered = reorder_game_launch_targets(
        game_id, [bonus["id"], part_one["id"], part_two["id"]]
    )
    assert [target["label"] for target in reordered] == [
        "Bonus",
        "Part 1",
        "Season 2",
    ]

    game = get_all_games()[0]
    assert game["exe_path"] == "/tmp/main.exe"
    launch_targets = cast(list[dict[str, object]], game["launch_targets"])
    assert [target["label"] for target in launch_targets] == [
        "Bonus",
        "Part 1",
        "Season 2",
    ]

    assert delete_game_launch_target(part_one["id"]) is True
    assert [target["label"] for target in list_game_launch_targets(game_id)] == [
        "Bonus",
        "Season 2",
    ]


def test_launch_targets_load_past_old_sqlite_parameter_limit(monkeypatch):
    import sqlite3
    import core.database as database

    game_id = add_game(title="Last", exe_path="/tmp/main.exe")
    assert game_id is not None
    _ = add_game_launch_target(game_id, "Part 2", "/tmp/part2.exe")

    def old_sqlite_connection():
        conn = get_connection()
        _ = conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 999)
        return conn

    monkeypatch.setattr(database, "get_connection", old_sqlite_connection)
    targets = database.list_launch_targets_for_games([*range(100000, 101199), game_id])
    assert len(targets) == 1200
    assert [target["label"] for target in targets[game_id]] == ["Part 2"]


def test_launch_targets_validate_required_fields():
    """Test launch target labels and paths must be non-empty."""
    game_id = add_game(title="Invalid Target", exe_path="/tmp/main.exe")
    assert game_id is not None

    assert_raises_value_error(
        "label", lambda: add_game_launch_target(game_id, "   ", "/tmp/part.exe")
    )
    assert_raises_value_error(
        "path", lambda: add_game_launch_target(game_id, "Part", "   ")
    )

    target = add_game_launch_target(game_id, "Part", "/tmp/part.exe")

    assert_raises_value_error(
        "label", lambda: update_game_launch_target(target["id"], {"label": ""})
    )
    assert_raises_value_error(
        "path", lambda: update_game_launch_target(target["id"], {"exe_path": ""})
    )


def test_launch_targets_are_deleted_with_parent_game():
    """Test deleting a parent game cascades to its additional targets."""
    game_id = add_game(title="Delete Parent", exe_path="/tmp/main.exe")
    assert game_id is not None
    add_game_launch_target(game_id, "Part 1", "/tmp/part1.exe")
    add_game_launch_target(game_id, "Part 2", "/tmp/part2.exe")

    delete_game(game_id)

    assert list_game_launch_targets(game_id) == []


def test_reorder_launch_targets_rejects_missing_or_foreign_targets():
    """Test reordering requires exactly the parent game's additional targets."""
    game_id = add_game(title="Source", exe_path="/tmp/source.exe")
    other_id = add_game(title="Other", exe_path="/tmp/other.exe")
    assert game_id is not None
    assert other_id is not None
    first = add_game_launch_target(game_id, "First", "/tmp/first.exe")
    second = add_game_launch_target(game_id, "Second", "/tmp/second.exe")
    other = add_game_launch_target(other_id, "Other", "/tmp/other-part.exe")

    assert_raises_value_error(
        "include all targets",
        lambda: reorder_game_launch_targets(game_id, [first["id"]]),
    )
    assert_raises_value_error(
        "include all targets",
        lambda: reorder_game_launch_targets(game_id, [first["id"], other["id"]]),
    )
    assert_raises_value_error(
        "duplicate",
        lambda: reorder_game_launch_targets(
            game_id, [first["id"], first["id"], second["id"]]
        ),
    )


def test_launch_mode_is_persisted_and_normalized():
    """Test launch mode defaults, persistence, and invalid-value normalization."""
    native_id = add_game(
        title="Native Game", exe_path="/tmp/native.sh", launch_mode="native"
    )
    rpgmaker_id = add_game(
        title="RPGMaker Linux Game",
        exe_path="/tmp/rpgmaker/Game.exe",
        launch_mode="rpgmaker_linux",
    )
    default_id = add_game(title="Default Game", exe_path="/tmp/default.exe")
    assert native_id is not None
    assert rpgmaker_id is not None
    assert default_id is not None

    update_game(default_id, {"launch_mode": "wine_proton"})

    games_by_id = {game["id"]: game for game in get_all_games()}
    assert games_by_id[native_id]["launch_mode"] == "native"
    assert games_by_id[rpgmaker_id]["launch_mode"] == "rpgmaker_linux"
    assert games_by_id[default_id]["launch_mode"] == "wine_proton"

    update_game(native_id, {"launch_mode": "unsupported"})
    games_by_id = {game["id"]: game for game in get_all_games()}
    assert games_by_id[native_id]["launch_mode"] == DEFAULT_LAUNCH_MODE

    assert normalize_launch_mode(None) == DEFAULT_LAUNCH_MODE
    assert normalize_launch_mode("") == DEFAULT_LAUNCH_MODE
    assert normalize_launch_mode("rpgmaker_linux") == "rpgmaker_linux"
    assert normalize_launch_mode("unsupported") == DEFAULT_LAUNCH_MODE


def test_init_db_migrates_legacy_games_without_launch_mode():
    """Test existing databases gain launch_mode with the safe default."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("DROP TABLE games")
    cursor.execute("""
        CREATE TABLE games (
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
    cursor.execute(
        "INSERT INTO games (title, exe_path) VALUES (?, ?)",
        ("Legacy Native", "/tmp/legacy.sh"),
    )
    conn.commit()
    conn.close()

    init_db()

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("PRAGMA table_info(games)")
    columns = [row[1] for row in cursor.fetchall()]
    cursor.execute("SELECT launch_mode FROM games WHERE title = ?", ("Legacy Native",))
    row = cursor.fetchone()
    conn.close()

    assert "launch_mode" in columns
    assert row is not None
    assert row[0] == DEFAULT_LAUNCH_MODE


def test_display_server_migration_and_update():
    first = add_game("First older game", "/first")
    second = add_game("Second older game", "/second")
    with closing(get_connection()) as conn, conn:
        conn.execute("DROP TRIGGER sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN display_server")

    init_db()
    assert {game["id"]: game["display_server"] for game in get_all_games()} == {
        first: "default",
        second: "default",
    }
    update_game(first, {"display_server": "x11"})
    init_db()
    assert get_game(first)["display_server"] == "x11"
    assert get_game(second)["display_server"] == "default"
    update_game(first, {"display_server": "mir"})
    assert get_game(first)["display_server"] == "default"


def test_init_db_normalizes_invalid_stored_launch_modes():
    """Test migration startup cleans invalid launch_mode values in-place."""
    game_id = add_game(title="Invalid Mode", exe_path="/tmp/invalid.exe")
    assert game_id is not None

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE games SET launch_mode = ? WHERE id = ?",
        ("broken_mode", game_id),
    )
    conn.commit()
    conn.close()

    init_db()

    game = next(game for game in get_all_games() if game["id"] == game_id)
    assert game["launch_mode"] == DEFAULT_LAUNCH_MODE


def test_add_game_with_version():
    """Test that version is stored when provided at creation time."""
    game_id = add_game(
        title="Versioned Game",
        exe_path="/tmp/versioned.exe",
        f95_url="https://f95zone.to/threads/test.12345/",
        version="1.07",
        developer="Test Dev",
    )
    assert game_id is not None

    games = get_all_games()
    game = next(g for g in games if g["id"] == game_id)
    assert game["version"] == "1.07"
    assert game["developer"] == "Test Dev"


def test_update_game_fields():
    """Test updating arbitrary fields of a game."""
    game_id = add_game(title="Test Game 2", exe_path="/tmp/game2.exe")
    assert game_id is not None

    update_game(
        game_id, {"title": "Updated Game 2", "rating": "9/10", "run_wayland": True}
    )

    games = get_all_games()
    game = games[0]
    assert game["title"] == "Updated Game 2"
    assert game["rating"] == "9/10"
    assert game["run_wayland"] == 1


def test_update_invalid_field():
    """Test updating a non-existent field is ignored safely."""
    game_id = add_game(title="Test Game 3", exe_path="/tmp/game3.exe")
    assert game_id is not None

    # "invalid_column" is not in allowed fields
    update_game(game_id, {"title": "Changed Title", "invalid_column": "should ignore"})

    games = get_all_games()
    assert games[0]["title"] == "Changed Title"


def test_find_game_by_f95_url_matches_equivalent_thread_variants():
    game_id = add_game(
        title="Variant Match",
        exe_path="/tmp/variant.exe",
        f95_url="https://f95zone.to/threads/original-slug.12345/",
    )

    lookup_urls = [
        "https://f95zone.to/threads/renamed-slug.12345/",
        "https://f95zone.to/threads/renamed-slug.12345/page-2",
        "https://f95zone.to/threads/renamed-slug.12345/?latest=1",
        "https://f95zone.to/threads/renamed-slug.12345/#post-999",
    ]

    for lookup_url in lookup_urls:
        match = find_game_by_f95_url(lookup_url)
        assert match is not None
        assert match["id"] == game_id


def test_find_game_by_f95_url_returns_play_status_for_extension_matches():
    game_id = add_game(
        title="Status Match",
        exe_path="/tmp/status.exe",
        f95_url="https://f95zone.to/threads/status-slug.56789/",
    )
    assert game_id is not None

    update_game(game_id, {"play_status": "waiting_update"})

    match = find_game_by_f95_url(
        "https://f95zone.to/threads/renamed-status-slug.56789/page-3?latest=1#post-9"
    )

    assert match is not None
    assert match["id"] == game_id
    assert match["play_status"] == "Waiting For Update"


def test_init_db_recovers_legacy_statuses_and_preserves_existing_plan_to_play():
    waiting_game_id = add_game(title="Waiting", exe_path="/tmp/waiting.exe")
    abandoned_game_id = add_game(title="Abandoned", exe_path="/tmp/abandoned.exe")
    planned_game_id = add_game(title="Planned", exe_path="/tmp/planned.exe")
    missing_game_id = add_game(title="Missing", exe_path="/tmp/missing.exe")
    assert waiting_game_id is not None
    assert abandoned_game_id is not None
    assert planned_game_id is not None
    assert missing_game_id is not None

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE games SET play_status = ?, status = ? WHERE id = ?",
        ("On Hold", "waiting_update", waiting_game_id),
    )
    cursor.execute(
        "UPDATE games SET play_status = ?, status = ? WHERE id = ?",
        ("On Hold", "abandoned", abandoned_game_id),
    )
    cursor.execute(
        "UPDATE games SET play_status = ?, status = ? WHERE id = ?",
        ("Plan to Play", "", planned_game_id),
    )
    cursor.execute(
        "UPDATE games SET play_status = ?, status = ? WHERE id = ?",
        ("", "", missing_game_id),
    )
    conn.commit()
    conn.close()

    init_db()

    games_by_id = {game["id"]: game for game in get_all_games()}
    assert games_by_id[waiting_game_id]["play_status"] == "Waiting For Update"
    assert games_by_id[abandoned_game_id]["play_status"] == "Archived"
    assert games_by_id[planned_game_id]["play_status"] == "Plan to Play"
    assert games_by_id[missing_game_id]["play_status"] == DEFAULT_PLAY_STATUS
    assert games_by_id[waiting_game_id]["status"] == ""

    # Recovery is one-time: a status the user picks later survives restarts.
    update_game(waiting_game_id, {"play_status": "On Hold"})
    init_db()
    games_by_id = {game["id"]: game for game in get_all_games()}
    assert games_by_id[waiting_game_id]["play_status"] == "On Hold"


def test_update_game_normalizes_legacy_play_status_values():
    game_id = add_game(title="Legacy Update", exe_path="/tmp/legacy-update.exe")
    assert game_id is not None

    update_game(game_id, {"play_status": "waiting_update"})

    games = get_all_games()
    game = next(game for game in games if game["id"] == game_id)
    assert game["play_status"] == "Waiting For Update"


def test_thread_urls_ignore_non_f95_hosts():
    from core.f95zone import extract_thread_id, thread_urls_match

    f95 = "https://f95zone.to/threads/game.123/"
    assert extract_thread_id("https://www.f95zone.to/threads/game.123/") == "123"
    assert extract_thread_id("https://example.com/threads/game.123/") == ""
    assert extract_thread_id("https://f95zone.to.evil.test/threads/game.123/") == ""
    assert not thread_urls_match(f95, "https://example.com/threads/other.123/")
    assert thread_urls_match(f95, "https://www.f95zone.to/threads/renamed.123/page-2")


def test_finished_version_starts_empty_for_new_games():
    """New games get an empty finished version, and saves trim the value."""
    game_id = add_game(title="Fresh Finished", exe_path="/tmp/fresh.exe")
    assert game_id is not None

    game = next(game for game in get_all_games() if game["id"] == game_id)
    assert game["finished_version"] == ""

    update_game(game_id, {"finished_version": "  0.5  "})
    game = next(game for game in get_all_games() if game["id"] == game_id)
    assert game["finished_version"] == "0.5"


def test_init_db_migrates_finished_version_without_backfill():
    """Games from before the column existed stay empty, Completed or not."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("DROP TABLE games")
    cursor.execute("""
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
            play_status TEXT DEFAULT 'Not Started'
        )
    """)
    cursor.executemany(
        "INSERT INTO games (title, exe_path, version, play_status) VALUES (?, ?, ?, ?)",
        [
            ("Completed Legacy", "/tmp/a.exe", "0.5", "Completed"),
            ("Playing Legacy", "/tmp/b.exe", "0.7", "Playing"),
        ],
    )
    conn.commit()
    conn.close()

    init_db()

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("PRAGMA table_info(games)")
    columns = [row[1] for row in cursor.fetchall()]
    conn.close()
    assert "finished_version" in columns

    finished = {game["title"]: game["finished_version"] for game in get_all_games()}
    assert finished == {"Completed Legacy": "", "Playing Legacy": ""}


def test_sync_trigger_recreation_watches_finished_version():
    """A database with the pre-column trigger gets it recreated with the new column."""
    game_id = add_game(title="Trigger Watch", exe_path="/tmp/trigger.exe")
    assert game_id is not None

    conn = get_connection()
    old_columns = [
        column for column in SYNC_GAME_COLUMNS if column != "finished_version"
    ]
    columns_sql = ", ".join(old_columns)
    changed_sql = " OR ".join(
        f"OLD.{column} IS NOT NEW.{column}" for column in old_columns
    )
    conn.execute("DROP TRIGGER sync_games_update")
    conn.execute(
        f"CREATE TRIGGER sync_games_update AFTER UPDATE OF {columns_sql} ON games "
        f"WHEN {changed_sql} BEGIN "
        "UPDATE settings SET value = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
        "WHERE key = 'sync_local_modified_at'; END"
    )
    conn.commit()
    conn.close()

    init_db()

    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    update_game(game_id, {"finished_version": "0.5"})
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"


def test_updating_version_keeps_finished_version():
    """Editing the installed version never touches the finished version."""
    game_id = add_game(title="Version Keeps", exe_path="/tmp/keeps.exe", version="0.5")
    assert game_id is not None
    update_game(game_id, {"finished_version": "0.5"})

    update_game(game_id, {"version": "0.7"})

    game = next(game for game in get_all_games() if game["id"] == game_id)
    assert game["version"] == "0.7"
    assert game["finished_version"] == "0.5"


def test_completed_status_change_auto_fills_finished_version():
    """Moving to Completed records the installed version; leaving it keeps the value."""
    game_id = add_game(title="Auto Fill", exe_path="/tmp/autofill.exe", version="0.5")
    assert game_id is not None
    update_game(game_id, {"play_status": "Playing"})

    # Playing -> Completed records the installed version and reports it applied.
    applied = update_game(game_id, {"play_status": "Completed"})
    assert applied["finished_version"] == "0.5"
    game = next(game for game in get_all_games() if game["id"] == game_id)
    assert game["finished_version"] == "0.5"

    # Completed -> Completed leaves the recorded value alone.
    applied = update_game(game_id, {"play_status": "Completed"})
    assert "finished_version" not in applied
    game = next(game for game in get_all_games() if game["id"] == game_id)
    assert game["finished_version"] == "0.5"

    # Leaving Completed keeps the value.
    update_game(game_id, {"play_status": "Waiting For Update"})
    game = next(game for game in get_all_games() if game["id"] == game_id)
    assert game["finished_version"] == "0.5"

    # An explicit finished_version in the same change wins.
    applied = update_game(
        game_id, {"play_status": "Completed", "finished_version": "0.4"}
    )
    game = next(game for game in get_all_games() if game["id"] == game_id)
    assert game["finished_version"] == "0.4"

    # Completing again after an update records the incoming new version.
    update_game(game_id, {"play_status": "Waiting For Update"})
    applied = update_game(game_id, {"play_status": "Completed", "version": "0.7"})
    assert applied["finished_version"] == "0.7"
    game = next(game for game in get_all_games() if game["id"] == game_id)
    assert game["finished_version"] == "0.7"


def test_completed_status_change_without_stored_version_falls_back_to_incoming():
    """A Completed change with no stored version uses the incoming version."""
    game_id = add_game(title="No Stored", exe_path="/tmp/nostored.exe", version="")
    assert game_id is not None

    applied = update_game(game_id, {"play_status": "Completed", "version": "0.9"})

    assert applied["finished_version"] == "0.9"
    game = next(game for game in get_all_games() if game["id"] == game_id)
    assert game["finished_version"] == "0.9"


def test_completed_status_change_honors_an_explicitly_cleared_version():
    """Clearing the installed version while completing must not restore the old one."""
    game_id = add_game(
        title="Cleared Version", exe_path="/tmp/cleared.exe", version="0.5"
    )
    assert game_id is not None
    update_game(game_id, {"play_status": "Playing"})

    applied = update_game(game_id, {"play_status": "Completed", "version": ""})

    assert applied["finished_version"] == ""
    game = next(game for game in get_all_games() if game["id"] == game_id)
    assert game["version"] == ""
    assert game["finished_version"] == ""


def test_completed_status_change_trims_the_recorded_finished_version():
    """The auto-filled finished version follows the trimmed-save rule."""
    game_id = add_game(
        title="Spaced Version", exe_path="/tmp/spaced.exe", version=" 0.5 "
    )
    assert game_id is not None
    update_game(game_id, {"play_status": "Playing"})

    applied = update_game(game_id, {"play_status": "Completed"})

    assert applied["finished_version"] == "0.5"


def test_changing_the_f95_thread_clears_old_thread_metadata():
    """A new thread must not inherit the old thread's state."""
    game_id = add_game(
        title="Moved Thread",
        exe_path="/tmp/moved.exe",
        f95_url="https://f95zone.to/threads/old.111/",
    )
    assert game_id is not None
    conn = get_connection()
    conn.execute(
        "UPDATE games SET latest_version = ?, skipped_version = ?, "
        "thread_main_post_checked_at = ?, thread_main_post_last_edit_at = ?, "
        "thread_completed = 1, screenshots = ? WHERE id = ?",
        (
            "9.9",
            "9.9",
            "2026-01-01T00:00:00",
            "2026-01-02T00:00:00",
            '["https://example.com/old.png"]',
            game_id,
        ),
    )
    conn.commit()
    conn.close()

    # The detail modal also sends its current latest version; the new thread
    # must still start without the old thread's release state.
    update_game(
        game_id,
        {
            "f95_url": "https://f95zone.to/threads/new.222/",
            "latest_version": "9.9",
        },
    )

    game = get_game(game_id)
    assert game is not None
    assert game["f95_url"] == "https://f95zone.to/threads/new.222/"
    assert game["latest_version"] == ""
    assert game["skipped_version"] == ""
    assert game["thread_main_post_checked_at"] is None
    assert game["thread_main_post_last_edit_at"] is None
    assert game["thread_completed"] == 0
    assert game["screenshots"] == "[]"


def test_equivalent_f95_thread_variant_keeps_thread_metadata():
    """Slug, page, query, and fragment changes stay on the same thread."""
    game_id = add_game(
        title="Same Thread",
        exe_path="/tmp/same.exe",
        f95_url="https://f95zone.to/threads/old.111/",
    )
    assert game_id is not None
    conn = get_connection()
    conn.execute(
        "UPDATE games SET latest_version = ?, thread_completed = 1, "
        "thread_main_post_checked_at = ? WHERE id = ?",
        ("9.9", "2026-01-01T00:00:00", game_id),
    )
    conn.commit()
    conn.close()

    update_game(
        game_id,
        {"f95_url": "https://www.f95zone.to/threads/renamed.111/page-2?x=1#post-5"},
    )

    game = get_game(game_id)
    assert game is not None
    assert game["latest_version"] == "9.9"
    assert game["thread_completed"] == 1
    assert game["thread_main_post_checked_at"] == "2026-01-01T00:00:00"


def test_archive_install_settings_defaults_for_fresh_and_existing_db():
    from core.database import DEFAULT_LIBRARY_FOLDER_PATTERN

    assert get_setting("library_folder") == ""
    assert get_setting("library_folder_pattern") == DEFAULT_LIBRARY_FOLDER_PATTERN
    assert (
        (get_setting("downloads_folder") or "").replace("\\", "/").endswith("Downloads")
    )
    assert get_setting("download_detection_enabled") == "true"
    assert get_setting("dismissed_download_archives") == "[]"

    # Existing DB keeps custom values; missing keys still get defaults.
    update_setting("library_folder", "/games")
    conn = get_connection()
    conn.execute("DELETE FROM settings WHERE key = 'downloads_folder'")
    conn.commit()
    conn.close()
    init_db()
    assert get_setting("library_folder") == "/games"
    assert get_setting("library_folder_pattern") == DEFAULT_LIBRARY_FOLDER_PATTERN
    assert (
        (get_setting("downloads_folder") or "").replace("\\", "/").endswith("Downloads")
    )


def test_default_downloads_folder_ignores_xdg_home_fallback(monkeypatch):
    """xdg-user-dir prints $HOME when DOWNLOAD is unset; use ~/Downloads instead."""
    import shutil
    import subprocess

    from core.database import default_downloads_folder

    home = os.path.abspath(os.path.expanduser("~"))
    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/xdg-user-dir")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_a, **_k: subprocess.CompletedProcess([], 0, stdout=home + "\n"),
    )

    assert default_downloads_folder() == os.path.join(home, "Downloads")


def test_existing_database_gains_collections_with_empty_default():
    """Databases from before collections existed gain the column as []."""
    game_id = add_game("Older Collection Game", "/tmp/old.exe")
    assert game_id is not None
    conn = get_connection()
    try:
        conn.execute("DROP TRIGGER sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN collections")
        conn.commit()
    finally:
        conn.close()

    init_db()

    conn = get_connection()
    row = conn.execute(
        "SELECT collections FROM games WHERE id = ?", (game_id,)
    ).fetchone()
    conn.close()
    assert row is not None and row[0] == "[]"

    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    _ = set_game_collections(game_id, [])
    conn = get_connection()
    conn.execute(
        "UPDATE games SET collections = ? WHERE id = ?",
        ('["Backlog"]', game_id),
    )
    conn.commit()
    conn.close()
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"


def test_collections_crud_rename_keeps_members_and_delete_removes_membership():
    backlog_id = add_game("Backlogged", "/tmp/backlog.exe")
    best_id = add_game("Best Game", "/tmp/best.exe")
    assert backlog_id is not None
    assert best_id is not None

    create_collection("Backlog", game_id=backlog_id)
    create_collection("Best of", game_id=backlog_id)
    set_game_collections(best_id, ["Best of"])
    assert get_collections() == ["Backlog", "Best of"]

    games_by_title = {game["title"]: game for game in get_all_games()}
    assert games_by_title["Backlogged"]["collections"] == ["Backlog", "Best of"]
    assert games_by_title["Best Game"]["collections"] == ["Best of"]

    # Rename keeps members.
    rename_collection("Backlog", "To play")
    games_by_title = {game["title"]: game for game in get_all_games()}
    assert games_by_title["Backlogged"]["collections"] == ["To play", "Best of"]
    assert "Backlog" not in get_collections()

    # Delete keeps games and removes only that membership.
    delete_collection("Best of")
    games_by_title = {game["title"]: game for game in get_all_games()}
    assert games_by_title["Backlogged"]["collections"] == ["To play"]
    assert games_by_title["Best Game"]["collections"] == []
    assert get_collections() == ["To play"]

    # Reorder changes the stored order without touching membership.
    create_collection("Zed")
    reorder_collections(["Zed", "To play"])
    assert get_collections() == ["Zed", "To play"]
    assert {game["title"]: game for game in get_all_games()}["Backlogged"][
        "collections"
    ] == ["To play"]


def test_collection_names_are_validated_on_create_and_rename():
    create_collection("Backlog")
    for bad_name in ("", "   ", "All", "all", "x" * 41):
        with pytest.raises(ValueError, match="1–40|reserved"):
            create_collection(bad_name)
    with pytest.raises(ValueError, match="already exists"):
        create_collection("backlog")

    with pytest.raises(ValueError, match="already exists"):
        create_collection("backlog")

    # A case-only rename is allowed and keeps the single entry.
    rename_collection("Backlog", "BACKLOG")
    assert get_collections() == ["BACKLOG"]

    create_collection("Other")
    with pytest.raises(ValueError, match="already exists"):
        rename_collection("BACKLOG", "other")
    with pytest.raises(ValueError, match="does not exist"):
        rename_collection("Missing", "Whatever")
    with pytest.raises(ValueError, match="does not exist"):
        delete_collection("Missing")
    with pytest.raises(ValueError, match="1–40"):
        rename_collection("BACKLOG", "x" * 41)


def test_imported_collection_list_is_validated_and_stale_membership_filtered():
    game_id = add_game("Synced", "/tmp/synced.exe")
    assert game_id is not None
    # A sync or import can store any list, and any membership names.
    update_setting(
        "collections",
        json.dumps([" Backlog ", "backlog", "All", "x" * 41, 3, "Best"]),
    )
    conn = get_connection()
    conn.execute(
        "UPDATE games SET collections = ? WHERE id = ?",
        ('["backlog", "Ghost", "Best", 7]', game_id),
    )
    conn.commit()
    conn.close()

    assert get_collections() == ["Backlog", "Best"]
    # Membership is matched case-insensitively against the current list and
    # canonicalized; stale names are hidden.
    game = next(game for game in get_all_games() if game["id"] == game_id)
    assert game["collections"] == ["Backlog", "Best"]


def test_set_game_collections_validates_names_and_game():
    game_id = add_game("Member", "/tmp/member.exe")
    other_id = add_game("Other Member", "/tmp/other.exe")
    assert game_id is not None
    assert other_id is not None
    create_collection("Backlog")
    create_collection("Best of")

    assert set_game_collections(game_id, ["best of", "Backlog"]) == [
        "Best of",
        "Backlog",
    ]
    game = next(game for game in get_all_games() if game["id"] == game_id)
    assert game["collections"] == ["Best of", "Backlog"]

    with pytest.raises(ValueError, match="does not exist"):
        set_game_collections(game_id, ["Ghost"])
    with pytest.raises(ValueError, match="twice"):
        set_game_collections(game_id, ["Backlog", "BACKLOG"])
    with pytest.raises(ValueError, match="Game not found"):
        set_game_collections(999999, ["Backlog"])
    with pytest.raises(ValueError, match="Game not found"):
        create_collection("With game", game_id=999999)


def test_reorder_collections_requires_every_collection_once():
    create_collection("One")
    create_collection("Two")
    with pytest.raises(ValueError, match="every collection once"):
        reorder_collections(["One"])
    with pytest.raises(ValueError, match="every collection once"):
        reorder_collections(["One", "One", "Two"])
    with pytest.raises(ValueError, match="every collection once"):
        reorder_collections(["One", "Ghost"])
    assert reorder_collections(["two", "ONE"]) == ["Two", "One"]


def test_library_filter_presets_drop_invalid_entries_and_duplicates():
    update_setting(
        "library_filter_presets",
        json.dumps(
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
                },
                {"name": "   "},
                {"nope": True},
                "corrupt",
                {"name": "ren'py now", "sortBy": "title"},
                {
                    "name": "Broken enums",
                    "filterInstallState": "bogus",
                    "sortDir": "sideways",
                    "filterStatuses": "nope",
                    "filterEngines": [1, "Ren'Py"],
                },
            ]
        ),
    )
    presets = get_library_filter_presets()
    assert [preset["name"] for preset in presets] == ["Ren'Py now", "Broken enums"]
    assert presets[0]["filterStatuses"] == ["Playing"]
    assert presets[0]["filterSources"] == ["dlsite"]
    assert presets[0]["sortBy"] == "rating"
    assert presets[1]["filterInstallState"] == ""
    assert presets[1]["sortDir"] == ""
    assert presets[1]["filterStatuses"] == []
    assert presets[1]["filterEngines"] == ["Ren'Py"]

    update_setting("library_filter_presets", "not json")
    assert get_library_filter_presets() == []
    update_setting("library_filter_presets", '"also not a list"')
    assert get_library_filter_presets() == []


def test_library_filter_presets_keep_excluded_lists():
    update_setting(
        "library_filter_presets",
        json.dumps(
            [
                {
                    "name": "No NTR",
                    "filterExcludedTags": ["netorare", 3],
                    "filterExcludedEngines": ["RPGM"],
                    "filterExcludedSources": ["dlsite"],
                },
                {"name": "Broken", "filterExcludedTags": "netorare"},
                {"name": "Old", "filterTags": ["sandbox"]},
            ]
        ),
    )
    presets = get_library_filter_presets()
    assert presets[0]["filterExcludedTags"] == ["netorare"]
    assert presets[0]["filterExcludedEngines"] == ["RPGM"]
    assert presets[0]["filterExcludedSources"] == ["dlsite"]
    assert presets[1]["filterExcludedTags"] == []
    for key in ("filterExcludedTags", "filterExcludedEngines", "filterExcludedSources"):
        assert presets[2][key] == []


def test_library_filter_presets_validate_or_groups_and_match_choices():
    update_setting(
        "library_filter_presets",
        json.dumps(
            [
                {
                    "name": "Up next",
                    "filterInstallState": "installed",
                    "filterStatuses": ["Plan to play"],
                    "filterTagMatch": "any",
                    "filterSourceMatch": "all",
                    "orGroups": [
                        {
                            "filterInstallState": "wishlist",
                            "filterStatuses": ["Not started"],
                            "filterTags": ["3dcg", "sandbox"],
                            "filterTagMatch": "any",
                            "filterSourceMatch": "all",
                        }
                    ],
                },
                {
                    "name": "Malformed and capped",
                    "filterEngines": ["Ren'Py"],
                    "filterTagMatch": "some",
                    "filterSourceMatch": 42,
                    "orGroups": [
                        "not-a-dict",
                        None,
                        ["list"],
                        {"filterEngines": ["Unity"], "filterTagMatch": "bad"},
                        {"filterEngines": ["RPGM"], "filterSourceMatch": "bad"},
                        {"filterEngines": ["HTML"]},
                        {"filterEngines": ["Flash"]},
                    ],
                },
                {"name": "Legacy", "filterTags": ["sandbox"]},
            ]
        ),
    )
    presets = get_library_filter_presets()
    assert [p["name"] for p in presets] == ["Up next", "Malformed and capped", "Legacy"]

    up_next = presets[0]
    assert up_next["filterTagMatch"] == "any"
    assert up_next["filterSourceMatch"] == "all"
    assert len(up_next["orGroups"]) == 1
    assert up_next["orGroups"][0]["filterOwnership"] == "wishlist"
    assert up_next["orGroups"][0]["filterInstallState"] == ""
    assert up_next["orGroups"][0]["filterStatuses"] == ["Not started"]
    assert up_next["orGroups"][0]["filterTagMatch"] == "any"
    assert up_next["orGroups"][0]["filterSourceMatch"] == "all"

    dirty = presets[1]
    assert dirty["filterTagMatch"] == "all"
    assert dirty["filterSourceMatch"] == "any"
    assert [g["filterEngines"] for g in dirty["orGroups"]] == [
        ["Unity"],
        ["RPGM"],
        ["HTML"],
    ]
    assert dirty["orGroups"][0]["filterTagMatch"] == "all"
    assert dirty["orGroups"][1]["filterSourceMatch"] == "any"

    legacy = presets[2]
    assert legacy["filterTagMatch"] == "all"
    assert legacy["filterSourceMatch"] == "any"
    assert legacy["orGroups"] == []


def test_find_game_by_f95_url_includes_exe_path():
    game_id = add_game(
        title="Installed Game",
        exe_path="/games/installed/run.sh",
        f95_url="https://f95zone.to/threads/test-game.12345/",
    )
    assert game_id is not None
    found = find_game_by_f95_url("https://f95zone.to/threads/test-game.12345/")
    assert found is not None
    assert "exe_path" in found
    assert found["exe_path"] == "/games/installed/run.sh"


def test_update_custom_play_statuses_with_whitespace_preserves_games():
    game_id = add_game("Playing Game", "/tmp/game.exe")
    assert game_id is not None
    update_custom_play_statuses(["backlog"])
    update_game(game_id, {"play_status": "backlog"})
    assert get_all_games()[0]["play_status"] == "backlog"

    # Custom status passed with leading/trailing whitespace must not cause the
    # status to be treated as removed, which would reset games to DEFAULT_PLAY_STATUS.
    update_custom_play_statuses([" Backlog "])
    assert get_all_games()[0]["play_status"] == "backlog"


def test_list_launch_targets_for_games_with_duplicate_ids_across_chunks():
    game_id = add_game("Target Game", "/tmp/game.exe")
    assert game_id is not None
    add_game_launch_target(game_id, "Target 1", "/tmp/t1.exe")

    # Duplicate IDs spanning beyond chunk size (500) must not duplicate targets in result
    targets_by_game = list_launch_targets_for_games([game_id] * 505)
    assert game_id in targets_by_game
    assert len(targets_by_game[game_id]) == 1
    assert targets_by_game[game_id][0]["label"] == "Target 1"


def test_update_game_tags_list_and_thread_completed():
    game_id = add_game("Metadata Game", "/tmp/game.exe")
    assert game_id is not None

    # update_game should accept list of tags like add_game does
    applied = update_game(game_id, {"tags": ["visual novel", "rpg"]})
    assert applied.get("tags") == "visual novel, rpg"
    game = get_all_games()[0]
    assert game["tags"] == "visual novel, rpg"

    # update_game should support thread_completed
    applied_completed = update_game(game_id, {"thread_completed": True})
    assert applied_completed.get("thread_completed") == 1
    conn = get_connection()
    row = conn.execute(
        "SELECT thread_completed FROM games WHERE id = ?", (game_id,)
    ).fetchone()
    conn.close()
    assert row is not None and row[0] == 1


def test_update_game_ignores_legacy_status_field():
    """Legacy `status` must not be writable: it would overwrite play_status on restart."""
    game_id = add_game("Hold Game", "/tmp/hold.exe")
    assert game_id is not None
    update_game(game_id, {"play_status": "On Hold"})

    applied = update_game(game_id, {"status": "completed"})
    assert "status" not in applied

    conn = get_connection()
    row = conn.execute(
        "SELECT play_status, status FROM games WHERE id = ?", (game_id,)
    ).fetchone()
    conn.close()
    assert row is not None
    assert row[0] == "On Hold"
    assert row[1] == ""

    init_db()
    game = next(g for g in get_all_games() if g["id"] == game_id)
    assert game["play_status"] == "On Hold"


def test_update_game_coerces_boolean_fields():
    """String/number booleans must land as 0/1 ints, not truthy strings."""
    game_id = add_game("Bool Game", "/tmp/bool.exe")
    assert game_id is not None

    cases = [
        ("false", 0),
        ("true", 1),
        ("0", 0),
        ("1", 1),
        ("no", 0),
        ("yes", 1),
        ("", 0),
        (0, 0),
        (1, 1),
        (True, 1),
        (False, 0),
    ]
    for raw, expected in cases:
        update_game(game_id, {"thread_completed": raw})
        update_game(game_id, {"is_favorite": raw})
        update_game(game_id, {"run_wayland": raw})
        conn = get_connection()
        row = conn.execute(
            "SELECT thread_completed, is_favorite, run_wayland FROM games WHERE id = ?",
            (game_id,),
        ).fetchone()
        conn.close()
        assert row is not None
        assert row[0] == expected, f"thread_completed {raw!r} -> {row[0]!r}"
        assert row[1] == expected, f"is_favorite {raw!r} -> {row[1]!r}"
        assert row[2] == expected, f"run_wayland {raw!r} -> {row[2]!r}"


def test_coerce_sort_order_handles_floats_and_bools():
    assert _coerce_sort_order(2.7) == 2
    assert _coerce_sort_order("2.7") == 2
    assert _coerce_sort_order(True) == 1
    assert _coerce_sort_order(False) == 0
    assert _coerce_sort_order("3") == 3
    assert _coerce_sort_order(None) == 0
    assert _coerce_sort_order("") == 0
    assert _coerce_sort_order(-5) == 0
    assert _coerce_sort_order(float("inf")) == 0
    assert _coerce_sort_order("-inf") == 0
    assert _coerce_sort_order(float("nan")) == 0

    game_id = add_game("Order Game", "/tmp/order.exe")
    assert game_id is not None
    target = add_game_launch_target(game_id, "Float", "/tmp/f.exe", sort_order=2.7)
    assert target["sort_order"] == 2


def test_concurrent_collection_creates_keep_both(monkeypatch):
    """Two creates that read the old list must not overwrite each other."""
    real_read = _read_collections
    reads = 0
    reads_lock = threading.Lock()
    both_read = threading.Event()

    def slow_read(cursor):
        nonlocal reads
        result = real_read(cursor)
        with reads_lock:
            reads += 1
            if reads >= 2:
                both_read.set()
        # Without serialization both creates read the old list and then race
        # their writes; with BEGIN IMMEDIATE the second read waits for the
        # first commit, so this timeout only fires for the lock holder.
        both_read.wait(2)
        return result

    monkeypatch.setattr("core.database._read_collections", slow_read)
    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def worker(name: str) -> None:
        barrier.wait()
        try:
            create_collection(name)
        except BaseException as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=worker, args=("Alpha",)),
        threading.Thread(target=worker, args=("Beta",)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    assert set(get_collections()) == {"Alpha", "Beta"}


def test_create_collection_dedupes_stale_membership():
    """A stale game membership must not duplicate when the collection is created."""
    game_id = add_game("Stale Member", "/tmp/stale.exe")
    assert game_id is not None
    conn = get_connection()
    conn.execute(
        "UPDATE games SET collections = ? WHERE id = ?",
        ('["Backlog"]', game_id),
    )
    conn.commit()
    conn.close()
    assert get_collections() == []

    create_collection("Backlog", game_id=game_id)

    conn = get_connection()
    raw = conn.execute(
        "SELECT collections FROM games WHERE id = ?", (game_id,)
    ).fetchone()
    conn.close()
    assert raw is not None
    assert json.loads(str(raw[0])) == ["Backlog"]


def test_screenshots_migration_and_decoding():
    game_id = add_game("Screenshot Game", "/tmp/shot.exe")
    assert game_id is not None
    assert get_all_games()[0]["screenshots"] == []

    conn = get_connection()
    try:
        conn.execute("DROP TRIGGER sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN screenshots")
        conn.commit()
    finally:
        conn.close()

    init_db()

    conn = get_connection()
    row = conn.execute(
        "SELECT screenshots FROM games WHERE id = ?", (game_id,)
    ).fetchone()
    conn.close()
    assert row is not None and row[0] == "[]"
    assert get_all_games()[0]["screenshots"] == []

    conn = get_connection()
    conn.execute(
        "UPDATE games SET screenshots = ? WHERE id = ?",
        (
            '["https://example.com/a.png", "", 7, " https://example.com/b.png "]',
            game_id,
        ),
    )
    conn.commit()
    conn.close()
    assert get_all_games()[0]["screenshots"] == [
        "https://example.com/a.png",
        "https://example.com/b.png",
    ]

    conn = get_connection()
    conn.execute("UPDATE games SET screenshots = ? WHERE id = ?", ("not json", game_id))
    conn.commit()
    conn.close()
    assert get_all_games()[0]["screenshots"] == []

    conn = get_connection()
    conn.execute("UPDATE games SET screenshots = NULL WHERE id = ?", (game_id,))
    conn.commit()
    conn.close()
    assert get_all_games()[0]["screenshots"] == []

    applied = update_game(game_id, {"screenshots": ["https://example.com/c.png"]})
    assert "screenshots" not in applied
    assert get_all_games()[0]["screenshots"] == []
    assert "screenshots" not in SYNC_GAME_COLUMNS


def test_save_path_override_migration_and_update():
    game_id = add_game("Saves Game", "/tmp/saves.exe")
    assert game_id is not None
    conn = get_connection()
    try:
        conn.execute("DROP TRIGGER sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN save_path_override")
        conn.commit()
    finally:
        conn.close()

    init_db()

    assert get_all_games()[0]["save_path_override"] == ""
    applied = update_game(game_id, {"save_path_override": "/home/u/saves"})
    assert applied == {"save_path_override": "/home/u/saves"}
    assert get_all_games()[0]["save_path_override"] == "/home/u/saves"
    assert "save_path_override" not in SYNC_GAME_COLUMNS


def test_tags_user_edited_migration_and_update():
    game_id = add_game("Tagged", "/tmp/tagged.exe")
    assert game_id is not None
    conn = get_connection()
    try:
        conn.execute("DROP TRIGGER sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN tags_user_edited")
        conn.commit()
    finally:
        conn.close()

    init_db()

    assert get_all_games()[0]["tags_user_edited"] == 0
    applied = update_game(game_id, {"tags_user_edited": True})
    assert applied == {"tags_user_edited": 1}
    assert get_all_games()[0]["tags_user_edited"] == 1


def test_f95_tags_and_rating_updated_at_migration_and_update():
    game_id = add_game("Rated", "/tmp/rated.exe")
    assert game_id is not None
    init_db()
    conn = get_connection()
    try:
        conn.execute("DROP TRIGGER sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN f95_tags")
        conn.execute("ALTER TABLE games DROP COLUMN rating_updated_at")
        conn.commit()
    finally:
        conn.close()

    init_db()

    game = get_all_games()[0]
    assert game["f95_tags"] is None
    assert game["rating_updated_at"] == ""
    applied = update_game(
        game_id,
        {"f95_tags": "3dcg, rpg", "rating_updated_at": "2026-11-01T00:00:00+00:00"},
    )
    assert applied == {
        "f95_tags": "3dcg, rpg",
        "rating_updated_at": "2026-11-01T00:00:00+00:00",
    }
    game = get_all_games()[0]
    assert game["f95_tags"] == "3dcg, rpg"
    assert game["rating_updated_at"] == "2026-11-01T00:00:00+00:00"
    assert update_game(game_id, {"f95_tags": None}) == {"f95_tags": None}
    assert get_all_games()[0]["f95_tags"] is None
    assert "f95_tags" in SYNC_GAME_COLUMNS
    assert "rating_updated_at" in SYNC_GAME_COLUMNS


def test_rating_count_update_and_clear():
    game_id = add_game(
        "Counted",
        "/tmp/counted.exe",
        f95_url="https://f95zone.to/threads/counted.101/",
    )
    assert game_id is not None
    game = get_all_games()[0]
    assert game["rating_count"] is None
    assert "rating_count" in SYNC_GAME_COLUMNS

    applied = update_game(
        game_id,
        {"rating": "4.6/5 (120 reviews)", "rating_count": 120},
    )
    assert applied == {"rating": "4.6/5 (120 reviews)", "rating_count": 120}
    assert get_all_games()[0]["rating_count"] == 120

    # An update without rating leaves rating_count untouched.
    _ = update_game(game_id, {"title": "Counted v2"})
    assert get_all_games()[0]["rating_count"] == 120

    # An update with rating but no rating_count clears it to NULL.
    cleared = update_game(game_id, {"rating": "4.5"})
    assert cleared == {"rating": "4.5", "rating_count": None}
    assert get_all_games()[0]["rating_count"] is None

    # Explicit None and invalid/zero values store NULL.
    _ = update_game(game_id, {"rating": "4.6/5 (50 reviews)", "rating_count": 50})
    assert get_all_games()[0]["rating_count"] == 50
    _ = update_game(game_id, {"rating_count": None})
    assert get_all_games()[0]["rating_count"] is None
    _ = update_game(game_id, {"rating_count": 0})
    assert get_all_games()[0]["rating_count"] is None


def test_rating_count_migration_backfills_from_f95_rating_text():
    f95_with_count = add_game(
        "F95 Counted",
        "/tmp/f95_counted.exe",
        f95_url="https://f95zone.to/threads/f95-counted.201/",
        rating="4.6/5 (1,234 reviews)",
    )
    f95_no_count = add_game(
        "F95 Plain",
        "/tmp/f95_plain.exe",
        f95_url="https://f95zone.to/threads/f95-plain.202/",
        rating="4.3/5",
    )
    lc_only = add_game(
        "LC Only",
        "/tmp/lc_only.exe",
        lc_url="https://lewdcorner.com/threads/lc-only.303/",
        rating="4.8/5 (99 reviews)",
    )
    assert f95_with_count and f95_no_count and lc_only
    init_db()
    conn = get_connection()
    try:
        conn.execute("DROP TRIGGER sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN rating_count")
        conn.commit()
    finally:
        conn.close()

    init_db()

    by_id = {game["id"]: game for game in get_all_games()}
    assert by_id[f95_with_count]["rating_count"] == 1234
    assert by_id[f95_no_count]["rating_count"] is None
    assert by_id[lc_only]["rating_count"] is None


def test_user_f95_tags_migration_and_update():
    game_id = add_game("Kept", "/tmp/kept.exe")
    assert game_id is not None
    init_db()
    conn = get_connection()
    try:
        conn.execute("DROP TRIGGER sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN user_f95_tags")
        conn.commit()
    finally:
        conn.close()

    init_db()

    assert get_all_games()[0]["user_f95_tags"] == ""
    assert update_game(game_id, {"user_f95_tags": "sandbox"}) == {
        "user_f95_tags": "sandbox"
    }
    assert get_all_games()[0]["user_f95_tags"] == "sandbox"
    assert "user_f95_tags" in SYNC_GAME_COLUMNS


def test_save_backup_keep_validation():
    assert get_save_backup_keep() is None
    for raw, expected in (
        ("all", None),
        ("1", 1),
        ("99", 99),
        (" 5 ", 5),
        ("0", None),
        ("100", None),
        ("-3", None),
        ("2.5", None),
        ("abc", None),
        ("", None),
        ("\u0663", None),
    ):
        update_setting("save_backup_keep", raw)
        assert get_save_backup_keep() == expected, raw


def test_save_backup_keep_huge_numeric_value_is_invalid():
    update_setting("save_backup_keep", "9" * 5000)
    assert get_save_backup_keep() is None


def test_save_backup_keep_bumps_sync_timestamp():
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    update_setting("save_backup_keep", "3")
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"


def test_companion_migration_and_overrides(tmp_path):
    from core import database as db

    conn = get_connection()
    conn.execute("DROP TABLE game_companion_tools")
    conn.execute("DROP TABLE companion_tools")
    conn.commit()
    conn.close()
    init_db()
    assert db.list_companion_tools() == []
    with closing(db.get_connection()) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM game_companion_tools").fetchone()[0] == 0
        )
    game = add_game("Tools", "/game")
    other = add_game("Other", "/other")
    tool = db.save_companion_tool(dict(name="Luna", kind="command", arguments="luna"))
    opt_in = db.save_companion_tool(
        dict(
            name="OCR",
            kind="command",
            arguments="ocr",
            show_on_all_games=False,
            sort_order=1,
        )
    )
    assert [t["name"] for t in db.list_companion_tools()] == ["Luna", "OCR"]
    assert db.get_game_companion_tools(game)[0]["visible"]
    db.set_game_companion_tool_override(game, tool["id"], False)
    db.set_game_companion_tool_override(game, opt_in["id"], True)
    assert [t["visible"] for t in db.get_game_companion_tools(game)] == [False, True]
    assert [t["visible"] for t in db.get_game_companion_tools(other)] == [True, False]
    for default in (False, True):
        db.save_companion_tool({**tool, "show_on_all_games": default})
        assert not db.get_game_companion_tools(game)[0]["visible"]
    db.set_game_companion_tool_override(game, tool["id"], None)
    assert not db.get_game_companion_tools(game)[0]["overridden"]
    assert db.get_game_companion_tools(game)[0]["visible"]
    with pytest.raises(ValueError, match="Name is already used"):
        db.save_companion_tool(dict(name="luna", kind="command", arguments="other"))
    with pytest.raises(ValueError, match="Name is already used"):
        db.save_companion_tool({**opt_in, "name": "LUNA"})
    db.delete_companion_tool(opt_in["id"])
    db.set_game_companion_tool_override(game, tool["id"], True)
    db.delete_game(game)
    with closing(db.get_connection()) as conn:
        assert (
            conn.execute("SELECT COUNT(*) FROM game_companion_tools").fetchone()[0] == 0
        )


@pytest.mark.parametrize(
    "fields, message",
    [
        ({"name": " "}, "Name"),
        ({"kind": "invalid"}, "Kind"),
        ({"kind": "wine", "path": "/bin/true"}, ".exe or .bat"),
        ({"kind": "wine", "path": "/missing.exe"}, "existing file"),
        ({"kind": "native", "path": "/missing"}, "existing file"),
        ({"arguments": ""}, "must contain a command"),
        ({"arguments": "ONLY=env"}, "must contain a command"),
        ({"arguments": 'upscaler "--target'}, "cannot be parsed"),
    ],
)
def test_companion_validation(fields, message):
    from core.database import save_companion_tool

    with pytest.raises(ValueError, match=message):
        save_companion_tool(
            {"name": "Tool", "kind": "command", "arguments": "tool", **fields}
        )


def test_companion_file_kinds(tmp_path):
    from core.database import save_companion_tool

    for name, kind in (
        ("tool.EXE", "wine"),
        ("tool.bat", "wine"),
        ("script", "native"),
    ):
        path = tmp_path / name
        path.touch()
        assert save_companion_tool(dict(name=name, kind=kind, path=str(path)))[
            "path"
        ] == str(path)


@pytest.mark.parametrize(
    "folders,default,expected",
    [
        ([], "", ([], "")),
        ([], "/games", (["/games"], "/games")),
        (["/second"], "/first", (["/first", "/second"], "/first")),
        (["/second"], "", (["/second"], "/second")),
    ],
)
def test_library_folder_migration_and_read_repair(folders, default, expected):
    from core.database import get_library_folders

    update_setting("library_folders", json.dumps(folders))
    update_setting("library_folder", default)
    init_db()
    assert get_library_folders() == expected
    assert json.loads(get_setting("library_folders")) == expected[0]
    assert get_setting("library_folder") == expected[1]


def test_cover_cache_migration_guard_and_sync():
    from core import database

    init_db()
    with closing(get_connection()) as conn:
        conn.execute("ALTER TABLE games DROP COLUMN cover_cache")
        conn.execute("ALTER TABLE games DROP COLUMN cover_cache_url")
        conn.commit()
    init_db()
    game_id = add_game("Cached", "", "", cover_image="https://f95zone.to/old.png")
    before = get_setting("sync_local_modified_at")
    assert database.set_game_cover_cache(
        game_id, "https://f95zone.to/old.png", "a" * 32 + ".png"
    )
    assert get_setting("sync_local_modified_at") == before
    update_game(
        game_id,
        {"cover_image_path": "https://f95zone.to/new.png", "cover_cache": "forbidden"},
    )
    assert not database.set_game_cover_cache(
        game_id, "https://f95zone.to/old.png", "stale.png"
    )
    assert get_game(game_id)["cover_cache"] == "a" * 32 + ".png"
    assert "cover_cache" not in SYNC_GAME_COLUMNS
    assert "cover_cache_url" not in SYNC_GAME_COLUMNS
    before = get_setting("sync_local_modified_at")
    database.clear_game_cover_cache(game_id)
    assert get_setting("sync_local_modified_at") == before
    assert database.referenced_cover_cache_names() == set()


def test_note_links_migration_validation_and_sync_time():
    game_id = add_game("Note links", "")
    with closing(get_connection()) as conn:
        conn.execute("DROP TRIGGER sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN note_links")
        conn.commit()
    init_db()
    assert (
        next(game for game in get_all_games() if game["id"] == game_id)["note_links"]
        == []
    )
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    update_game(
        game_id,
        {
            "note_links": [
                {"url": " https://example.com/guide ", "label": " " + "x" * 201 + " "},
                {"url": "https://example.com/guide", "label": "duplicate"},
                {"url": "file:///tmp/a"},
                {"url": "javascript:alert(1)"},
                {"url": "example.com"},
                {"url": "https://bad host/"},
                {"url": "https://example.com:bad/"},
            ]
        },
    )
    game = next(game for game in get_all_games() if game["id"] == game_id)
    assert game["note_links"] == [
        {"url": "https://example.com/guide", "label": "x" * 200}
    ]
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"


def test_block_network_migrates_and_marks_sync():
    game_id = add_game("Old", "")
    with closing(get_connection()) as conn:
        conn.execute("DROP TRIGGER IF EXISTS sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN block_network")
        conn.commit()
    init_db()
    assert get_game(game_id)["block_network"] == 0
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    update_game(game_id, {"block_network": True})
    assert get_game(game_id)["block_network"] == 1
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"


def test_performance_tool_migration_and_overrides():
    game_id = add_game("Older game", "/game")
    with closing(get_connection()) as conn:
        conn.execute("ALTER TABLE games DROP COLUMN gamemode")
        conn.execute("ALTER TABLE games DROP COLUMN mangohud")
        conn.commit()
    init_db()
    assert get_game(game_id)["gamemode"] == "default"
    assert get_game(game_id)["mangohud"] == "default"
    for value, expected in [
        ("on", "on"),
        ("off", "off"),
        ("default", "default"),
        ("unknown", "default"),
    ]:
        update_game(game_id, {"gamemode": value, "mangohud": value})
        assert get_game(game_id)["gamemode"] == expected
        assert get_game(game_id)["mangohud"] == expected


def test_gamescope_columns_migrate_as_default_and_empty():
    game_id = add_game("Older gamescope game", "/game")
    columns = (
        "gamescope",
        "gamescope_resolution",
        "gamescope_scaler",
        "gamescope_filter",
        "gamescope_args",
    )
    with closing(get_connection()) as conn:
        for column in columns:
            conn.execute(f"ALTER TABLE games DROP COLUMN {column}")
        conn.execute("DELETE FROM settings WHERE key LIKE 'gamescope_%'")
        conn.commit()
    init_db()
    game = get_game(game_id)
    assert game["gamescope"] == "default"
    assert [game[column] for column in columns[1:]] == ["", "", "", ""]
    assert get_setting("gamescope_enabled") == "false"
    assert get_setting("gamescope_window_mode") == "fullscreen"
    assert get_setting("gamescope_scaler") == "auto"
    assert get_setting("gamescope_filter") == "linear"
    for key in (
        "gamescope_output_resolution",
        "gamescope_game_resolution",
        "gamescope_fps_limit",
        "gamescope_args",
    ):
        assert get_setting(key) == ""


def test_gamescope_fields_normalize_bad_values():
    game_id = add_game("Gamescope game", "/game")
    update_game(
        game_id,
        {
            "gamescope": "sometimes",
            "gamescope_resolution": "0x600",
            "gamescope_scaler": "bogus",
            "gamescope_filter": "blur",
            "gamescope_args": '--hdr-enabled "unclosed',
        },
    )
    game = get_game(game_id)
    assert game["gamescope"] == "default"
    assert game["gamescope_resolution"] == ""
    assert game["gamescope_scaler"] == ""
    assert game["gamescope_filter"] == ""
    assert game["gamescope_args"] == ""


def test_gamescope_fields_round_trip_valid_values():
    game_id = add_game("Gamescope game", "/game")
    update_game(
        game_id,
        {
            "gamescope": "On",
            "gamescope_resolution": " 816 x 624 ",
            "gamescope_scaler": "Integer",
            "gamescope_filter": "nearest",
            "gamescope_args": "--force-grab-cursor",
        },
    )
    game = get_game(game_id)
    assert game["gamescope"] == "on"
    assert game["gamescope_resolution"] == "816x624"
    assert game["gamescope_scaler"] == "integer"
    assert game["gamescope_filter"] == "nearest"
    assert game["gamescope_args"] == "--force-grab-cursor"


@pytest.mark.schema_fingerprint
def test_init_db_skips_migrations_when_the_schema_is_current(monkeypatch):
    from core import database

    fingerprint = database.schema_fingerprint()
    init_db()
    with closing(get_connection()) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        assert version == database._schema_state(conn, fingerprint) != 0
    # Wrapping _migrate_schema below changes the code the fingerprint hashes.
    monkeypatch.setattr(database, "schema_fingerprint", lambda: fingerprint)
    calls = []
    real = database._migrate_schema
    monkeypatch.setattr(
        database, "_migrate_schema", lambda conn: calls.append(1) or real(conn)
    )
    init_db()
    assert calls == []
    # Another wLib version that rewrote a trigger leaves a schema this one
    # did not, so the migrations run again and restore it.
    with closing(get_connection()) as conn:
        conn.execute("DROP TRIGGER sync_games_update")
        conn.commit()
    init_db()
    assert calls == [1]
    with closing(get_connection()) as conn:
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'sync_games_update'"
        ).fetchone()
    init_db()
    assert calls == [1]


def test_schema_fingerprint_is_stable_across_processes():
    import subprocess
    import sys

    # Set iteration order changes with the hash seed; the fingerprint must not.
    script = "from core import database; print(database.schema_fingerprint())"
    results = {
        subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "PYTHONHASHSEED": str(seed)},
            cwd=os.path.dirname(os.path.dirname(__file__)),
        ).stdout
        for seed in (1, 2)
    }
    assert len(results) == 1


def test_default_downloads_folder_follows_a_moved_windows_downloads(monkeypatch):
    import core.database as database

    monkeypatch.setattr(database, "is_windows", lambda: True)
    monkeypatch.setattr(
        database, "windows_known_folder", lambda _folder: r"D:\Downloads"
    )
    assert database.default_downloads_folder() == r"D:\Downloads"
    monkeypatch.setattr(database, "windows_known_folder", lambda _folder: "")
    assert database.default_downloads_folder().endswith("Downloads")


def test_html_player_migration_and_normalization():
    game_id = add_game("Older web game", "/game/index.html")
    with closing(get_connection()) as conn:
        conn.execute("DROP TRIGGER sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN html_player")
        conn.commit()
    init_db()
    assert get_game(game_id)["html_player"] == ""
    for value, expected in [
        ("builtin", "builtin"),
        ("browser", "browser"),
        (" Browser ", "browser"),
        ("firefox", ""),
        ("", ""),
    ]:
        update_game(game_id, {"html_player": value})
        assert get_game(game_id)["html_player"] == expected


def test_html_builtin_player_setting_defaults_on():
    from core.database import html_builtin_player_enabled

    assert get_setting("html_builtin_player") is None
    assert html_builtin_player_enabled()
    update_setting("html_builtin_player", "false")
    assert not html_builtin_player_enabled()


def test_web_player_devtools_setting_defaults_on():
    from core.database import web_player_devtools_enabled

    assert get_setting("web_player_devtools") is None
    assert web_player_devtools_enabled()
    update_setting("web_player_devtools", "false")
    assert not web_player_devtools_enabled()
    update_setting("web_player_devtools", "true")
    assert web_player_devtools_enabled()


def test_default_target_label_column_migrates_and_is_trimmed():
    game_id = add_game("Seasons", "/tmp/seasons.sh")
    assert game_id is not None
    conn = get_connection()
    try:
        conn.execute("DROP TRIGGER sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN default_target_label")
        conn.commit()
    finally:
        conn.close()

    init_db()

    assert get_all_games()[0]["default_target_label"] == ""
    update_game(game_id, {"default_target_label": "   "})
    assert get_all_games()[0]["default_target_label"] == ""
    update_game(game_id, {"default_target_label": "  Season 1 "})
    assert get_all_games()[0]["default_target_label"] == "Season 1"


@pytest.mark.schema_fingerprint
def test_init_db_copies_the_database_before_a_migration(monkeypatch):
    from core import database

    game_id = add_game("Kept Game", "/games/kept.exe")
    assert database.list_db_backups() == []
    init_db()
    assert database.list_db_backups() == [], "a current schema needs no copy"

    stamps = iter(f"wlib-2026010{day}-120000.db" for day in range(1, 9))
    real_backup = database._backup_before_migration

    def backup():
        target = real_backup()
        assert target is not None
        renamed = os.path.join(os.path.dirname(target), next(stamps))
        os.replace(target, renamed)
        return renamed

    monkeypatch.setattr(database, "_backup_before_migration", backup)
    monkeypatch.setattr(database, "schema_fingerprint", lambda: 12345)
    init_db()
    assert database.list_db_backups() == ["wlib-20260101-120000.db"]
    copy = os.path.join(database.db_backup_dir(), "wlib-20260101-120000.db")
    with closing(sqlite3.connect(copy)) as conn:
        assert conn.execute(
            "SELECT title FROM games WHERE id = ?", (game_id,)
        ).fetchone() == ("Kept Game",)

    for fingerprint in (2, 3, 4, 5):
        monkeypatch.setattr(
            database, "schema_fingerprint", lambda value=fingerprint: value
        )
        init_db()
    # The rename above runs after the prune, so one more copy than the limit
    # can be present; the oldest ones are gone.
    assert database.list_db_backups()[-database.DB_BACKUP_KEEP :] == [
        "wlib-20260103-120000.db",
        "wlib-20260104-120000.db",
        "wlib-20260105-120000.db",
    ]
    assert "wlib-20260101-120000.db" not in database.list_db_backups()


@pytest.mark.schema_fingerprint
@pytest.mark.skipif(os.name == "nt", reason="Exercises the Linux hard-link fallback")
@pytest.mark.parametrize("existing_copy", [False, True])
def test_migration_backup_works_without_hard_links(monkeypatch, existing_copy):
    from datetime import datetime as real_datetime

    from core import database

    class FixedClock(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 1, 1, 12, 0, 0)

    name = "wlib-20260101-120000.db"
    target = os.path.join(database.db_backup_dir(), name)

    def no_hard_links(_source, _target):
        if existing_copy:
            with closing(sqlite3.connect(target)) as conn:
                conn.execute("CREATE TABLE games (id INTEGER, title TEXT)")
                conn.execute("INSERT INTO games VALUES (1, 'Earlier copy')")
                conn.commit()
        raise OSError(errno.EOPNOTSUPP, "Hard links are not supported")

    monkeypatch.setattr(database, "datetime", FixedClock)
    monkeypatch.setattr(database.os, "link", no_hard_links)
    monkeypatch.setattr(database, "schema_fingerprint", lambda: 12345)
    _ = add_game("Live library", "")
    init_db()

    assert database.list_db_backups() == [name]
    with closing(sqlite3.connect(target)) as conn:
        expected = "Earlier copy" if existing_copy else "Live library"
        assert conn.execute("SELECT title FROM games").fetchall() == [(expected,)]
    assert os.listdir(database.db_backup_dir()) == [name]


@pytest.mark.schema_fingerprint
def test_a_second_update_in_the_same_second_keeps_the_first_copy(monkeypatch):
    from datetime import datetime as real_datetime

    from core import database

    class FixedClock(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 1, 1, 12, 0, 0)

    monkeypatch.setattr(database, "datetime", FixedClock)
    first = add_game("First", "/games/first.exe")
    monkeypatch.setattr(database, "schema_fingerprint", lambda: 11)
    init_db()
    second = add_game("Second", "/games/second.exe")
    monkeypatch.setattr(database, "schema_fingerprint", lambda: 12)
    init_db()
    assert database.list_db_backups() == ["wlib-20260101-120000.db"]
    copy = os.path.join(database.db_backup_dir(), "wlib-20260101-120000.db")
    with closing(sqlite3.connect(copy)) as conn:
        ids = [row[0] for row in conn.execute("SELECT id FROM games")]
    assert ids == [first] and second not in ids


@pytest.mark.schema_fingerprint
def test_init_db_makes_no_copy_of_a_new_database(tmp_path, monkeypatch):
    from core import database

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "fresh" / "wlib.db"))
    os.makedirs(tmp_path / "fresh")
    init_db()
    assert database.list_db_backups() == []
    assert not os.path.exists(database.db_backup_dir())


@pytest.mark.schema_fingerprint
def test_init_db_continues_when_the_copy_fails(monkeypatch, capsys):
    from core import database

    game_id = add_game("Kept Game", "/games/kept.exe")
    with open(database.db_backup_dir(), "w", encoding="utf-8") as blocker:
        _ = blocker.write("not a folder")
    monkeypatch.setattr(database, "schema_fingerprint", lambda: 12345)
    init_db()
    assert "Could not copy the database" in capsys.readouterr().out
    assert get_game(game_id)["title"] == "Kept Game"


def test_init_db_reports_a_damaged_database(tmp_path, monkeypatch):
    from core import database

    damaged = tmp_path / "damaged" / "wlib.db"
    damaged.parent.mkdir()
    _ = damaged.write_bytes(b"this is not an SQLite file, " * 200)
    monkeypatch.setattr(database, "DB_PATH", str(damaged))
    with pytest.raises(database.DatabaseDamagedError) as error:
        init_db()
    assert str(damaged) in str(error.value)
    assert "There is no local copy" in str(error.value)

    backups = damaged.parent / database.DB_BACKUP_DIR_NAME
    backups.mkdir()
    _ = (backups / "wlib-20260101-120000.db").write_bytes(b"")
    _ = (backups / "notes.txt").write_bytes(b"")
    with pytest.raises(database.DatabaseDamagedError) as error:
        init_db()
    assert "newest: wlib-20260101-120000.db" in str(error.value)
    assert damaged.read_bytes().startswith(b"this is not"), "the file is left as it is"


def test_lc_migration_and_identity():
    from core.database import find_game_by_lc_url

    first = add_game("Existing", "")
    with closing(get_connection()) as conn:
        conn.execute("DROP INDEX idx_games_lc_url_unique")
        conn.execute("DROP TRIGGER sync_games_update")
        for column in ("lc_url", "lc_mode", "lc_dismissed"):
            conn.execute(f"ALTER TABLE games DROP COLUMN {column}")
        conn.commit()
    init_db()
    assert get_setting("lc_enabled") == get_setting("lc_plus") == "0"
    assert get_game(first)["lc_mode"] == ""
    assert get_game(first)["lc_url"] == get_game(first)["lc_dismissed"] == ""

    old = "https://www.lewdcorner.com/threads/game.123/post-4"
    with closing(get_connection()) as conn:
        conn.execute("UPDATE games SET lc_url = ? WHERE id = ?", (old, first))
        conn.commit()
    init_db()
    assert find_game_by_lc_url(old)["id"] == first
    assert get_game(first)["lc_url"] == "https://lewdcorner.com/threads/123/"
    with pytest.raises(sqlite3.IntegrityError, match="LewdCorner thread"):
        add_game("Duplicate", "", lc_url=old)
    other = add_game("Other", "")
    with pytest.raises(sqlite3.IntegrityError, match="LewdCorner thread"):
        update_game(other, {"lc_url": old})
    update_game(
        first, {"lc_url": "https://lewdcorner.com/threads/456/", "lc_mode": " OFF "}
    )
    assert get_game(first)["lc_dismissed"] == "123"
    assert get_game(first)["lc_mode"] == "off"
    update_game(first, {"lc_url": ""})
    assert get_game(first)["lc_dismissed"] == "456"
    assert get_game(first)["lc_mode"] == ""
    with pytest.raises(ValueError, match="not a LewdCorner thread"):
        update_game(first, {"lc_url": "https://lewdcorner.com/forums/"})
    with pytest.raises(ValueError, match="Invalid LewdCorner mode"):
        add_game("Bad mode", "", lc_mode="invalid")


def test_changing_the_lc_thread_drops_its_screenshots_only():
    import json

    from core.database import add_game, get_game, update_game

    def shots(game_id):
        return json.loads(get_game(game_id)["screenshots"])

    lc_shot = "https://lewdcorner.com/attachments/a-png.1/"
    f95_shot = "https://attachments.f95zone.to/2024/01/a.png"
    game = add_game(
        "G",
        "",
        "https://f95zone.to/threads/5/",
        lc_url="https://lewdcorner.com/threads/21/",
        screenshots=[f95_shot, lc_shot],
    )
    update_game(game, {"lc_url": "https://lewdcorner.com/threads/21/"})
    assert shots(game) == [f95_shot, lc_shot]
    update_game(game, {"lc_url": "https://lewdcorner.com/threads/22/"})
    assert shots(game) == [f95_shot]
    lc_only = add_game(
        "L", "", lc_url="https://lewdcorner.com/threads/30/", screenshots=[lc_shot]
    )
    update_game(lc_only, {"lc_url": ""})
    assert shots(lc_only) == []


def test_site_versions_migrate_legacy_f95_games_once():
    f95 = add_game("F95", "", "https://f95zone.to/threads/123/")
    lc = add_game("LC", "", lc_url="https://lewdcorner.com/threads/456/")
    columns = (
        "f95_latest_version",
        "f95_latest_at",
        "lc_latest_version",
        "lc_latest_at",
        "latest_site",
    )
    with closing(get_connection()) as conn:
        conn.execute("DROP TRIGGER sync_games_update")
        for column in columns:
            conn.execute(f"ALTER TABLE games DROP COLUMN {column}")
        conn.execute("UPDATE games SET latest_version = '0.5'")
        conn.commit()
    init_db()
    init_db()
    assert (
        get_game(f95)["latest_version"] == get_game(f95)["f95_latest_version"] == "0.5"
    )
    assert get_game(f95)["latest_site"] == "f95"
    assert all(get_game(f95)[column] == "" for column in columns[1:-1])
    assert get_game(lc)["latest_version"] == "0.5"
    assert all(get_game(lc)[column] == "" for column in columns)


@pytest.mark.parametrize(
    "value", ["abandoned", "Abandoned", "ABANDONED", "archived", "Archived"]
)
def test_normalize_play_status_maps_abandoned_and_archived_to_archived(value):
    assert normalize_play_status(value) == "Archived"
    assert normalize_play_status("On Hold", "abandoned") == "Archived"


def test_settings_reject_abandoned_and_archived_as_custom_status_names():
    from core.api import Api

    api = Api()
    for name in ("abandoned", "Archived"):
        result = api.save_settings({"custom_play_statuses": [name]})
        assert result["success"] is False
        assert name in str(result["error"])
    assert get_custom_play_statuses() == []


def test_shown_play_status_names_equal_the_ui_list():
    root = Path(__file__).parent.parent
    source = (root / "ui" / "src" / "utils" / "playStatus.ts").read_text(
        encoding="utf-8"
    )
    english = json.loads((root / "locales" / "en.json").read_text(encoding="utf-8"))
    block = source.split("const PLAY_STATUS_TEXTS", 1)[1]
    block = block.split("{", 1)[1].split("}", 1)[0]
    shown = {
        (quoted or plain): english[name]
        for quoted, plain, name in re.findall(
            r'^\s*(?:"([^"]+)"|(\w+)): "([^"]+)",$', block, re.MULTILINE
        )
    }
    assert shown == PLAY_STATUS_LABELS
    assert tuple(PLAY_STATUS_LABELS) == CANONICAL_PLAY_STATUSES
    assert play_status_label("Completed") == "Finished"
    assert play_status_label("Backlog") == "Backlog"


@pytest.mark.schema_fingerprint
def test_second_start_with_finished_games_runs_no_migration(monkeypatch):
    init_db()
    # Read before the replacement below, which would change it.
    fingerprint = database.schema_fingerprint()
    game_id = add_game(title="Done", exe_path="")
    update_game(game_id, {"play_status": "Completed"})
    calls: list[int] = []
    monkeypatch.setattr(database, "_migrate_schema", lambda _conn: calls.append(1))
    monkeypatch.setattr(database, "schema_fingerprint", lambda: fingerprint)
    init_db()
    assert calls == []
    assert get_game(game_id)["play_status"] == "Completed"


def test_settings_refuse_the_shown_and_the_stored_name_of_finished():
    from core.api import Api

    api = Api()
    result = api.save_settings({"custom_play_statuses": ["finished"]})
    assert result == {
        "success": False,
        "error": "Play status 'finished' already exists",
    }
    for name in ("Completed", "completed"):
        result = api.save_settings({"custom_play_statuses": [name]})
        assert result == {
            "success": False,
            "error": f"Play status '{name}' is reserved",
        }
    assert get_custom_play_statuses() == []


def test_custom_finished_status_from_an_import_stays_until_removed():
    from core.api import Api

    api = Api()
    # An import or sync writes the list without the checks of Settings.
    update_setting("custom_play_statuses", '["Finished"]')
    own = add_game(title="Own", exe_path="")
    update_game(own, {"play_status": "Finished"})
    built_in = add_game(title="Built-in", exe_path="")
    update_game(built_in, {"play_status": "Completed"})
    init_db()
    assert get_custom_play_statuses() == ["Finished"]

    names = ["Finished", "Backlog"]
    assert api.save_settings({"custom_play_statuses": names})["success"] is True
    assert get_custom_play_statuses() == names
    doubled = api.save_settings({"custom_play_statuses": ["Finished", "finished"]})
    assert "already exists" in str(doubled["error"])
    assert get_game(own)["play_status"] == "Finished"

    assert api.save_settings({"custom_play_statuses": ["Backlog"]})["success"] is True
    assert get_game(own)["play_status"] == "Not Started"
    assert get_game(built_in)["play_status"] == "Completed"
    # It is gone now, so the name is taken again.
    assert api.save_settings({"custom_play_statuses": names})["success"] is False


def test_init_db_moves_abandoned_statuses_custom_list_and_presets_to_archived():
    ids = [add_game(title=f"Game {i}", exe_path="") for i in range(4)]
    with closing(get_connection()) as conn:
        for game_id, status in zip(
            ids, ["Abandoned", "abandoned", "archived", "Playing"], strict=True
        ):
            conn.execute(
                "UPDATE games SET play_status = ? WHERE id = ?", (status, game_id)
            )
        conn.executemany(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            [
                (
                    "custom_play_statuses",
                    json.dumps(["archived", "Backlog", "Abandoned"]),
                ),
                (
                    "library_filter_presets",
                    json.dumps(
                        [
                            {
                                "name": "Dropped",
                                "filterStatuses": ["Abandoned", "Playing", "archived"],
                            },
                            {"name": "Other", "filterStatuses": ["Playing"]},
                        ]
                    ),
                ),
            ],
        )
        conn.commit()

    init_db()

    statuses = {game["id"]: game["play_status"] for game in get_all_games()}
    assert [statuses[game_id] for game_id in ids] == [
        "Archived",
        "Archived",
        "Archived",
        "Playing",
    ]
    assert json.loads(get_setting("custom_play_statuses")) == ["Backlog"]
    stored_presets = json.loads(get_setting("library_filter_presets"))
    assert stored_presets[0]["filterStatuses"] == ["Archived", "Playing"]
    assert stored_presets[1]["filterStatuses"] == ["Playing"]

    before = (
        get_setting("custom_play_statuses"),
        get_setting("library_filter_presets"),
        statuses,
    )
    init_db()
    after = (
        get_setting("custom_play_statuses"),
        get_setting("library_filter_presets"),
        {game["id"]: game["play_status"] for game in get_all_games()},
    )
    assert after == before


def test_filter_presets_read_abandoned_as_archived():
    update_setting(
        "library_filter_presets",
        json.dumps([{"name": "Old", "filterStatuses": ["abandoned", "Archived"]}]),
    )
    assert get_library_filter_presets()[0]["filterStatuses"] == ["Archived"]


def test_thread_states_start_unknown_and_update_game_keeps_all_three_values():
    game_id = add_game("Stateful", "", f95_url="https://f95zone.to/threads/state.9/")
    game = get_game(game_id)
    assert game["thread_onhold"] is None
    assert game["thread_abandoned"] is None

    for value, stored in ((1, 1), (False, 0), ("1", 1), (0, 0), (None, None)):
        update_game(game_id, {"thread_onhold": value, "thread_abandoned": value})
        game = get_game(game_id)
        assert game["thread_onhold"] == stored
        assert game["thread_abandoned"] == stored

    # A new thread URL makes both states unknown again.
    update_game(game_id, {"thread_onhold": 1, "thread_abandoned": 0})
    update_game(game_id, {"f95_url": "https://f95zone.to/threads/other.10/"})
    game = get_game(game_id)
    assert game["thread_onhold"] is None
    assert game["thread_abandoned"] is None
    assert game["thread_states_at"] is None


def test_older_catalog_states_never_replace_a_newer_read():
    from core.database import ThreadStates, thread_state_fields

    game = {
        "thread_onhold": 0,
        "thread_abandoned": 1,
        "thread_states_at": "2025-11-19T10:00:00Z",
        "play_status": "Playing",
    }
    # The builder read the thread before the page read: ignored.
    stale = ThreadStates(False, False, "2025-11-18T05:16:36Z")
    assert thread_state_fields(game, stale) == ({}, False)
    # The builder read it after the page read: applied, with its time.
    newer = ThreadStates(False, False, "2025-11-20T05:00:00Z")
    assert thread_state_fields(game, newer) == (
        {"thread_abandoned": 0, "thread_states_at": "2025-11-20T05:00:00Z"},
        False,
    )
    # A live read always applies and records when it happened.
    fields, newly = thread_state_fields(
        {**game, "thread_abandoned": 0}, ThreadStates(False, True)
    )
    assert fields["thread_abandoned"] == 1 and newly is True
    assert fields["thread_states_at"] > "2025-11-19T10:00:00Z"
    # Without a stored time any catalog read applies; an unreadable time never does.
    assert (
        thread_state_fields({**game, "thread_states_at": None}, stale)[0][
            "thread_abandoned"
        ]
        == 0
    )
    assert thread_state_fields(game, ThreadStates(False, False, "yesterday")) == (
        {},
        False,
    )


def test_update_game_keeps_only_readable_thread_state_times():
    game_id = add_game("Timed", "", f95_url="https://f95zone.to/threads/state.11/")
    update_game(game_id, {"thread_states_at": "2026-11-19T10:00:00Z"})
    assert get_game(game_id)["thread_states_at"] == "2026-11-19T10:00:00Z"
    update_game(game_id, {"thread_states_at": "not a time"})
    assert get_game(game_id)["thread_states_at"] is None


def test_thread_states_reset_when_the_thread_they_came_from_changes():
    from core.database import ThreadStates, site_thread_states

    read = {
        "thread_onhold": 0,
        "thread_abandoned": 0,
        "thread_states_at": "2025-11-19T10:00:00Z",
    }
    unknown = {
        "thread_onhold": None,
        "thread_abandoned": None,
        "thread_states_at": None,
    }
    states = lambda game_id: {key: get_game(game_id)[key] for key in read}  # noqa: E731

    lc_only = add_game("LC only", "", lc_url="https://lewdcorner.com/threads/1/")
    update_game(lc_only, read)
    update_game(lc_only, {"lc_url": "https://lewdcorner.com/threads/1/"})
    assert states(lc_only) == read  # same thread
    update_game(lc_only, {"lc_url": "https://lewdcorner.com/threads/2/"})
    assert states(lc_only) == unknown
    update_game(lc_only, read)
    update_game(lc_only, {"lc_url": ""})
    assert states(lc_only) == unknown
    # States the same update sets stay.
    update_game(lc_only, {"lc_url": "https://lewdcorner.com/threads/3/"})
    update_game(lc_only, {**read, "lc_url": "https://lewdcorner.com/threads/4/"})
    assert states(lc_only) == read

    # A first F95 thread decides from now on.
    update_game(lc_only, {"f95_url": "https://f95zone.to/threads/reset.12/"})
    assert states(lc_only) == unknown

    # With an F95 thread, an LC change keeps the F95 states.
    both = add_game(
        "Both",
        "",
        f95_url="https://f95zone.to/threads/reset.13/",
        lc_url="https://lewdcorner.com/threads/5/",
    )
    update_game(both, read)
    update_game(both, {"lc_url": "https://lewdcorner.com/threads/6/"})
    assert states(both) == read

    # LC states fill a game on both sites only while its states are unknown.
    f95, lc = ThreadStates(False, True), ThreadStates(True, False)
    game = {
        "f95_url": "https://f95zone.to/threads/reset.13/",
        "lc_url": "https://lewdcorner.com/threads/6/",
        "thread_onhold": None,
        "thread_abandoned": None,
    }
    assert site_thread_states(game, None, lc) is lc
    assert site_thread_states({**game, "lc_mode": "off"}, None, lc) is None
    assert (
        site_thread_states(
            {**game, "thread_onhold": 0, "thread_abandoned": 1}, None, lc
        )
        is None
    )
    assert (
        site_thread_states({**game, "thread_onhold": 0, "thread_abandoned": 1}, f95, lc)
        is f95
    )
    assert (
        site_thread_states({**game, "f95_url": "", "thread_abandoned": 1}, None, lc)
        is lc
    )


def test_filter_presets_keep_known_thread_states():
    from core.database import normalize_filter_preset

    preset = normalize_filter_preset(
        {
            "name": "Binge",
            "filterThreadStates": ["abandoned", "finished", "bogus", 3, "finished"],
        }
    )
    assert preset is not None
    assert preset["filterThreadStates"] == ["finished", "abandoned"]
    # A preset saved before the Thread state section existed checks nothing.
    old = normalize_filter_preset({"name": "Old"})
    assert old is not None and old["filterThreadStates"] == []
    assert old["filterMinRating"] == ""

    rated = normalize_filter_preset({"name": "Good", "filterMinRating": "4.0"})
    assert rated is not None and rated["filterMinRating"] == "4.0"
    for invalid in ("3.0", "5.0", 4.0, None, ["4.0"]):
        bad = normalize_filter_preset({"name": "Bad", "filterMinRating": invalid})
        assert bad is not None and bad["filterMinRating"] == ""

    issues_preset = normalize_filter_preset(
        {
            "name": "Issues",
            "filterSourceIssues": [
                "source_off",
                "better_source",
                "bogus",
                5,
                "source_off",
            ],
        }
    )
    assert issues_preset is not None
    assert issues_preset["filterSourceIssues"] == ["better_source", "source_off"]
    assert old["filterSourceIssues"] == []

    # The "Additional source available" alias reads as its stored token.
    alias_preset = normalize_filter_preset(
        {"name": "Alias", "filterSourceIssues": ["additional_source", "source_gone"]}
    )
    assert alias_preset is not None
    assert alias_preset["filterSourceIssues"] == ["better_source", "source_gone"]


def test_caller_thread_states_trust_page_reads_only_for_lc_only_games():
    from core.database import caller_thread_states

    assert caller_thread_states(True, False, "", has_f95=True) is None
    page = caller_thread_states(True, False, "", has_f95=False)
    assert page is not None and page[:2] == (True, False) and page[2] > "2026-01-01"
    seen = "2025-11-18T05:00:00Z"
    assert caller_thread_states(False, True, seen, has_f95=True) == (False, True, seen)
    assert caller_thread_states(None, True, seen, has_f95=False) is None
    assert caller_thread_states(False, True, "garbage", has_f95=True) is None


@pytest.mark.parametrize(("old", "mode"), [("1", "yes"), ("0", "auto"), (None, "auto")])
def test_lc_plus_mode_comes_from_the_old_switch_once(old, mode):
    init_db()
    with closing(get_connection()) as conn:
        conn.execute("DELETE FROM settings WHERE key IN ('lc_plus', 'lc_plus_mode')")
        if old is not None:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES ('lc_plus', ?)", (old,)
            )
        conn.commit()
    init_db()
    assert get_setting("lc_plus_mode") == mode
    # A second start keeps the mode, even when the old switch changed meanwhile.
    update_setting("lc_plus", "0" if mode == "yes" else "1")
    init_db()
    assert get_setting("lc_plus_mode") == mode


def test_effective_lc_plus_reads_the_mode_and_the_detected_tier():
    from core.database import lc_plus_effective

    init_db()
    assert get_setting("lc_plus_mode") == "auto"
    assert lc_plus_effective() is False
    update_setting("lc_plus_detected", "plus")
    assert lc_plus_effective() is True
    update_setting("lc_plus_mode", "no")
    assert lc_plus_effective() is False
    update_setting("lc_plus_mode", "yes")
    update_setting("lc_plus_detected", "standard")
    assert lc_plus_effective() is True


def test_engine_other_becomes_others_at_start():
    init_db()
    game_id = add_game("LC game", "")
    with closing(get_connection()) as conn:
        conn.execute("UPDATE games SET engine = 'Other' WHERE id = ?", (game_id,))
        conn.commit()
    init_db()
    assert get_game(game_id)["engine"] == "Others"
    init_db()
    assert get_game(game_id)["engine"] == "Others"


def test_source_state_and_columns_migrate_old_database_preserving_rows(
    tmp_path, monkeypatch
):
    from core import database

    old_db = tmp_path / "old-wlib.db"
    monkeypatch.setattr(database, "DB_PATH", str(old_db))
    with closing(sqlite3.connect(old_db)) as conn:
        conn.execute(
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
                cover_image_path TEXT
            )
            """
        )
        conn.execute(
            "INSERT INTO games (title, f95_url, exe_path, version, developer) VALUES (?, ?, ?, ?, ?)",
            (
                "Legacy Game",
                "https://f95zone.to/threads/legacy.42/",
                "/games/legacy.exe",
                "0.5",
                "Old Dev",
            ),
        )
        conn.commit()

    init_db()

    with closing(get_connection()) as conn:
        table_cols = [
            row[1] for row in conn.execute("PRAGMA table_info(game_source_state)")
        ]
        assert table_cols == [
            "game_id",
            "source",
            "external_id",
            "origin",
            "field_values",
            "values_at",
            "latest_version",
            "latest_at",
            "dev_status",
            "status_at",
            "live_at",
        ]
        game_cols = {row[1] for row in conn.execute("PRAGMA table_info(games)")}
        assert {"primary_source", "ignored_sources"}.issubset(game_cols)

    games = get_all_games()
    assert len(games) == 1
    game = games[0]
    game_id = int(str(game["id"]))
    assert game["title"] == "Legacy Game"
    assert game["developer"] == "Old Dev"
    assert game["primary_source"] == ""
    assert game["ignored_sources"] == []

    # update_game allows primary_source, ignored_sources, and thread_details_baseline (including None).
    updated = update_game(
        game_id,
        {
            "primary_source": "DLsite",
            "ignored_sources": ["VNDB:v100", "vndb:v100", "bad-entry", "dlsite:RJ01"],
            "thread_details_baseline": json.dumps({"overview": "Old overview"}),
        },
    )
    assert updated["primary_source"] == "dlsite"
    assert updated["ignored_sources"] == ["vndb:v100", "dlsite:RJ01"]
    stored = get_game(game_id)
    assert stored is not None
    assert stored["primary_source"] == "dlsite"
    assert json.loads(str(stored["ignored_sources"])) == ["vndb:v100", "dlsite:RJ01"]
    assert (
        json.loads(str(stored["thread_details_baseline"]))["overview"] == "Old overview"
    )

    update_game(game_id, {"thread_details_baseline": None})
    assert get_game(game_id)["thread_details_baseline"] is None

    # game_source_state cascades on delete and does not bump sync time.
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    with closing(get_connection()) as conn:
        conn.execute(
            """
            INSERT INTO game_source_state
                (game_id, source, external_id, origin, field_values, values_at)
            VALUES (?, 'dlsite', 'RJ01', 'group', '{"title":"T"}', '2026-01-01T00:00:00Z')
            """,
            (game_id,),
        )
        conn.commit()
    assert get_setting("sync_local_modified_at") == "2000-01-01T00:00:00Z"
    delete_game(game_id)
    with closing(get_connection()) as conn:
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM game_source_state WHERE game_id = ?", (game_id,)
            ).fetchone()[0]
            == 0
        )


def test_ownership_migration_and_read_write_helpers(tmp_path, monkeypatch):
    import sqlite3
    from contextlib import closing
    import core.database as database
    from core.database import (
        add_game,
        game_ownership,
        get_all_games,
        get_connection,
        get_game,
        get_game_ownership,
        get_setting,
        init_db,
        is_game_installed,
        is_game_owned,
        is_game_ownership_unknown,
        is_game_wishlisted,
        parse_ownership,
        resolve_ownership,
        set_game_ownership,
        update_game,
        update_setting,
    )

    db_path = tmp_path / "legacy_ownership.db"
    monkeypatch.setattr(database, "DB_PATH", str(db_path))

    # Build a legacy database that predates the ownership column.
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute(
            """
            CREATE TABLE games (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                exe_path TEXT NOT NULL,
                f95_url TEXT,
                version TEXT,
                cover_image_path TEXT,
                progress TEXT,
                developer TEXT
            )
            """
        )
        conn.execute(
            "INSERT INTO games (title, exe_path) VALUES (?, ?)",
            ("Installed Legacy", "/games/installed/game.exe"),
        )
        conn.execute(
            "INSERT INTO games (title, exe_path) VALUES (?, ?)",
            ("Empty Path Legacy", ""),
        )
        conn.execute(
            "INSERT INTO games (title, exe_path) VALUES (?, ?)",
            ("Whitespace Path Legacy", "   \t  "),
        )
        conn.commit()

    init_db()
    # Second migration must be idempotent.
    with closing(get_connection()) as conn:
        conn.execute("PRAGMA user_version = 0")
        conn.commit()
    init_db()

    with closing(get_connection()) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(games)")}
        assert "ownership" in cols

    by_title = {str(g["title"]): g for g in get_all_games()}
    installed = by_title["Installed Legacy"]
    empty_path = by_title["Empty Path Legacy"]
    ws_path = by_title["Whitespace Path Legacy"]

    # Raw DB column keeps legacy unset sentinel '', while decoded records resolve it.
    assert get_game(int(str(installed["id"])))["ownership"] == ""
    assert get_game(int(str(empty_path["id"])))["ownership"] == ""
    assert get_game(int(str(ws_path["id"])))["ownership"] == ""

    assert installed["ownership"] == "owned"
    assert empty_path["ownership"] == "wishlist"
    assert ws_path["ownership"] == "wishlist"

    assert is_game_installed(installed) is True
    assert is_game_installed(empty_path) is False
    assert is_game_installed(ws_path) is False
    assert is_game_owned(installed) is True
    assert is_game_wishlisted(empty_path) is True
    assert is_game_wishlisted(ws_path) is True

    # Predicate helpers agree on raw rows and whitespace paths.
    assert resolve_ownership("", "   ") == "wishlist"
    assert resolve_ownership("", " /game.exe ") == "owned"
    assert resolve_ownership("unknown", "/game.exe") == "unknown"
    assert resolve_ownership("unknown", "") == "unknown"
    assert parse_ownership(" UNKNOWN ") == "unknown"
    assert parse_ownership("bogus") == ""
    assert parse_ownership(None) == ""

    # Explicit Unknown persists and survives both installed and pathless states.
    installed_id = int(str(installed["id"]))
    assert set_game_ownership(installed_id, "unknown") == "unknown"
    assert get_game_ownership(installed_id) == "unknown"
    raw_installed = get_game(installed_id)
    assert raw_installed is not None
    assert raw_installed["ownership"] == "unknown"
    assert game_ownership(raw_installed) == "unknown"
    assert is_game_ownership_unknown(raw_installed) is True
    assert is_game_installed(raw_installed) is True
    assert is_game_wishlisted(raw_installed) is False

    # Invalid ownership values do not overwrite an explicit choice.
    assert set_game_ownership(installed_id, "not-valid") is None
    assert update_game(installed_id, {"ownership": "not-valid"}) == {}
    assert get_game_ownership(installed_id) == "unknown"

    # Clearing path on an explicit Unknown game preserves Unknown.
    update_game(installed_id, {"exe_path": ""})
    assert get_game(installed_id)["ownership"] == "unknown"
    assert get_game_ownership(installed_id) == "unknown"

    # Clearing path on a legacy installed game materializes Owned.
    legacy_id = add_game("Another Legacy", "/games/another/game.exe")
    with closing(get_connection()) as conn:
        conn.execute("UPDATE games SET ownership = '' WHERE id = ?", (legacy_id,))
        conn.commit()
    update_game(legacy_id, {"exe_path": ""})
    assert get_game(legacy_id)["ownership"] == "owned"
    assert get_game_ownership(legacy_id) == "owned"

    # add_game accepts explicit ownership and defaults sensibly.
    pathless_owned_id = add_game("Pathless Owned", "", ownership="owned")
    installed_wish_id = add_game(
        "Installed Wish", "/games/wish/game.exe", ownership="wishlist"
    )
    pathless_unknown_id = add_game("Pathless Unknown", "", ownership="unknown")
    assert get_game(pathless_owned_id)["ownership"] == "owned"
    assert get_game(installed_wish_id)["ownership"] == "wishlist"
    assert get_game(pathless_unknown_id)["ownership"] == "unknown"

    # Updating ownership bumps sync_local_modified_at.
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    update_game(pathless_unknown_id, {"ownership": "owned"})
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"


def test_ownership_predicates_match_shared_fixture():
    from pathlib import Path
    from core.ownership import (
        game_ownership,
        is_game_installed,
        is_game_owned,
        is_game_ownership_unknown,
        is_game_wishlisted,
        resolve_ownership,
    )

    fixture_path = Path(__file__).parent / "fixtures" / "ownership_predicates.json"
    cases = json.loads(fixture_path.read_text(encoding="utf-8"))
    assert len(cases) >= 10
    for case in cases:
        game = case["game"]
        name = case["name"]
        assert is_game_installed(game) is case["installed"], name
        assert game_ownership(game) == case["ownership"], name
        assert (
            resolve_ownership(game.get("ownership"), game.get("exe_path"))
            == case["ownership"]
        ), name
        assert is_game_wishlisted(game) is case["wishlisted"], name
        assert is_game_owned(game) is case["owned"], name
        assert is_game_ownership_unknown(game) is case["unknown"], name


def test_filter_presets_convert_legacy_wishlist_and_round_trip_ownership():
    from core.database import normalize_filter_preset

    # Legacy Wishlist install state converts to filterOwnership="wishlist" while keeping other rules and sort.
    legacy = normalize_filter_preset(
        {
            "name": "Wanted RPGs",
            "filterInstallState": "wishlist",
            "filterEngines": ["RPGM"],
            "filterExcludedTags": ["netorare"],
            "sortBy": "rating",
            "sortDir": "desc",
            "orGroups": [
                {
                    "filterInstallState": "wishlist",
                    "filterStatuses": ["Not Started"],
                }
            ],
        }
    )
    assert legacy is not None
    assert legacy["filterOwnership"] == "wishlist"
    assert legacy["filterInstallState"] == ""
    assert legacy["filterEngines"] == ["RPGM"]
    assert legacy["filterExcludedTags"] == ["netorare"]
    assert legacy["sortBy"] == "rating"
    assert legacy["sortDir"] == "desc"
    assert legacy["orGroups"][0]["filterOwnership"] == "wishlist"
    assert legacy["orGroups"][0]["filterInstallState"] == ""
    assert legacy["orGroups"][0]["filterStatuses"] == ["Not Started"]

    # Independent Owned + Not installed round-trips cleanly.
    modern = normalize_filter_preset(
        {
            "name": "Owned Uninstalled",
            "filterOwnership": "owned",
            "filterInstallState": "not_installed",
            "filterSources": ["dlsite"],
        }
    )
    assert modern is not None
    assert modern["filterOwnership"] == "owned"
    assert modern["filterInstallState"] == "not_installed"
    assert modern["filterSources"] == ["dlsite"]


def test_source_health_table_migration_write_success_and_mark_seen():
    from core.database import (
        add_game,
        delete_game,
        get_setting,
        get_source_health,
        init_db,
        mark_source_health_seen,
        update_setting,
        write_source_health,
    )

    # Migration is safe to run again.
    init_db()
    init_db()
    assert get_source_health() == []

    g1 = add_game("Health Game 1", "")
    g2 = add_game("Health Game 2", "")
    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")

    pending = write_source_health(
        [
            {
                "site": "f95",
                "operation": "versions",
                "state": "cooldown",
                "code": "rate_limited",
                "retry_at": "2026-12-20T21:00:00Z",
                "game_ids": [g1, g2, g1],
                "at": "2026-12-20T20:55:00Z",
            },
            {
                "site": "vndb",
                "operation": "values",
                "state": "unreachable",
                "code": "network_error",
                "retry_at": "",
                "game_ids": [g1],
                "at": "2026-12-20T20:55:00Z",
            },
        ],
        bulk=True,
    )
    assert pending is True
    # Device-local table must never bump sync_local_modified_at.
    assert get_setting("sync_local_modified_at") == "2000-01-01T00:00:00Z"

    rows = get_source_health()
    assert len(rows) == 2
    by_key = {(row["site"], row["operation"]): row for row in rows}
    f95 = by_key[("f95", "versions")]
    assert f95["state"] == "cooldown"
    assert f95["code"] == "rate_limited"
    assert f95["first_failed_at"] == "2026-12-20T20:55:00Z"
    assert f95["last_failed_at"] == "2026-12-20T20:55:00Z"
    assert f95["last_success_at"] == ""
    assert f95["retry_at"] == "2026-12-20T21:00:00Z"
    assert f95["game_ids"] == [g1, g2]
    assert f95["pending"] is True

    # Deleted games are dropped by readers.
    delete_game(g2)
    by_key = {(row["site"], row["operation"]): row for row in get_source_health()}
    assert by_key[("f95", "versions")]["game_ids"] == [g1]

    # Mark seen clears pending on all rows.
    updated = mark_source_health_seen()
    assert updated == 2
    assert all(not row["pending"] for row in get_source_health())

    # Repeating the same failure keeps first_failed_at and does not re-mark pending.
    pending_again = write_source_health(
        [
            {
                "site": "f95",
                "operation": "versions",
                "state": "cooldown",
                "code": "rate_limited",
                "retry_at": "2026-12-20T21:10:00Z",
                "game_ids": [g1],
                "at": "2026-12-20T21:05:00Z",
            }
        ],
        bulk=True,
    )
    assert pending_again is False
    by_key = {(row["site"], row["operation"]): row for row in get_source_health()}
    assert by_key[("f95", "versions")]["first_failed_at"] == "2026-12-20T20:55:00Z"
    assert by_key[("f95", "versions")]["last_failed_at"] == "2026-12-20T21:05:00Z"
    assert by_key[("f95", "versions")]["pending"] is False

    # A success clears all failure fields and records last_success_at.
    write_source_health(
        [
            {
                "site": "f95",
                "operation": "versions",
                "state": "",
                "code": "",
                "retry_at": "",
                "game_ids": [],
                "at": "2026-12-20T21:20:00Z",
            }
        ],
        bulk=True,
    )
    by_key = {(row["site"], row["operation"]): row for row in get_source_health()}
    f95 = by_key[("f95", "versions")]
    assert f95["state"] == ""
    assert f95["code"] == ""
    assert f95["first_failed_at"] == ""
    assert f95["last_failed_at"] == ""
    assert f95["last_success_at"] == "2026-12-20T21:20:00Z"
    assert f95["retry_at"] == ""
    assert f95["game_ids"] == []
    assert f95["pending"] is False


def test_launch_target_version_columns_migrate_from_old_db_and_rerun(
    tmp_path, monkeypatch
):
    """Old databases without version columns migrate cleanly and rerun idempotently."""
    import sqlite3
    import core.database as database

    db_path = tmp_path / "old_targets.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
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
            cover_image_path TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE game_launch_targets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            game_id INTEGER NOT NULL,
            label TEXT NOT NULL,
            exe_path TEXT NOT NULL,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP,
            updated_at TIMESTAMP
        )
        """
    )
    conn.execute(
        "INSERT INTO games (id, title, exe_path) VALUES (1, 'Legacy Game', '/games/main.exe')"
    )
    conn.execute(
        "INSERT INTO game_launch_targets (id, game_id, label, exe_path, sort_order) VALUES (1, 1, 'Config', '/games/config.exe', 0)"
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(database, "DB_PATH", str(db_path))
    database.init_db()
    database.init_db()

    targets = database.list_game_launch_targets(1)
    assert len(targets) == 1
    assert targets[0]["label"] == "Config"
    assert targets[0]["version"] == ""
    assert targets[0]["install_root"] == ""
    assert targets[0]["version_kind"] == ""
    assert database.is_version_launch_target(targets[0]) is False


def test_launch_target_version_helpers_and_unknown_kind_read():
    """Add/update store version fields, validate kinds on write, and normalize unknown kinds on read."""
    import core.database as database

    game_id = add_game(title="Multi Version", exe_path="/games/dev/mv/0.9/Game.sh")
    assert game_id is not None

    kept = add_game_launch_target(
        game_id,
        "v0.8.2",
        "/games/dev/mv/0.8.2/Game.sh",
        version="0.8.2",
        install_root="/games/dev/mv/0.8.2",
        version_kind="kept",
    )
    assert kept["version"] == "0.8.2"
    assert kept["install_root"] == "/games/dev/mv/0.8.2"
    assert kept["version_kind"] == "kept"
    assert database.is_version_launch_target(kept) is True

    empty_ver_kept = add_game_launch_target(
        game_id,
        "Previous version",
        "/games/dev/mv/old/Game.sh",
        version="",
        install_root="/games/dev/mv/old",
        version_kind="kept",
    )
    assert empty_ver_kept["version"] == ""
    assert empty_ver_kept["version_kind"] == "kept"
    assert database.is_version_launch_target(empty_ver_kept) is True

    updated = update_game_launch_target(
        kept["id"],
        {
            "version": "0.8.3",
            "install_root": "/games/dev/mv/0.8.3",
            "version_kind": "installed",
        },
    )
    assert updated is not None
    assert updated["version"] == "0.8.3"
    assert updated["install_root"] == "/games/dev/mv/0.8.3"
    assert updated["version_kind"] == "installed"

    assert_raises_value_error(
        "version kind",
        lambda: add_game_launch_target(
            game_id, "Bad", "/games/bad.sh", version_kind="future_kind"
        ),
    )
    assert_raises_value_error(
        "version kind",
        lambda: update_game_launch_target(kept["id"], {"version_kind": "bad"}),
    )

    # Unknown kind written by a newer wLib reads as 'installed' so it stays a version target.
    conn = get_connection()
    conn.execute(
        "UPDATE game_launch_targets SET version_kind = 'branch' WHERE id = ?",
        (kept["id"],),
    )
    conn.commit()
    conn.close()

    reloaded = database.get_game_launch_target(kept["id"])
    assert reloaded is not None
    assert reloaded["version_kind"] == "installed"
    assert database.is_version_launch_target(reloaded) is True


def test_version_events_migration_idempotent_cascade_and_helpers():
    from core import database

    game_id = add_game("Version History", "/games/vh/game.sh", version="0.8")
    assert game_id is not None

    # Dropping the table and re-running init_db creates it and its index cleanly,
    # and a second migration run is safe and preserves existing events.
    with closing(get_connection()) as conn:
        conn.execute("DROP TABLE game_version_events")
        conn.commit()
    init_db()

    with closing(get_connection()) as conn:
        indexes = {
            row[1]
            for row in conn.execute("PRAGMA index_list(game_version_events)").fetchall()
        }
    assert "idx_game_version_events_game_at" in indexes

    first_id = database.add_version_event(
        game_id, " 0.8 ", "installed", at="2026-01-01T10:00:00+00:00"
    )
    second_id = database.record_version_event(
        game_id, "0.9", "installed", at="2026-01-02T10:00:00+00:00"
    )
    assert first_id > 0
    assert second_id is not None and second_id > first_id

    # Re-running init_db keeps the table and rows intact.
    init_db()
    events = database.get_version_events(game_id)
    assert [(e["version"], e["kind"], e["at"]) for e in events] == [
        ("0.9", "installed", "2026-01-02T10:00:00+00:00"),
        ("0.8", "installed", "2026-01-01T10:00:00+00:00"),
    ]

    # Same-connection write commits cleanly; invalid kind raises in add_version_event
    # and is swallowed in record_version_event.
    with closing(get_connection()) as conn:
        third_id = database.record_version_event(
            game_id,
            "0.8",
            "made_default",
            at="2026-01-03T10:00:00+00:00",
            conn=conn,
        )
        assert third_id is not None
        assert (
            database.record_version_event(game_id, "0.8", "not_a_kind", conn=conn)
            is None
        )
    with pytest.raises(ValueError, match="Unsupported version event kind"):
        database.add_version_event(game_id, "0.8", "not_a_kind")

    # Unknown kind written by a newer wLib still reads cleanly.
    with closing(get_connection()) as conn:
        conn.execute(
            "INSERT INTO game_version_events (game_id, version, kind, at) VALUES (?, ?, ?, ?)",
            (game_id, "1.0", "future_kind", "2026-01-04T10:00:00+00:00"),
        )
        conn.commit()
    assert database.get_version_events(game_id)[0]["kind"] == "future_kind"

    # Deleting the game cascades and removes all of its version events.
    delete_game(game_id)
    assert database.get_version_events(game_id) == []


def test_update_checks_off_migration():
    game_id = add_game("Older game", "/game")
    with closing(get_connection()) as conn:
        conn.execute("DROP TRIGGER sync_games_update")
        conn.execute("ALTER TABLE games DROP COLUMN update_checks_off")
        conn.commit()
    init_db()
    assert get_all_games()[0]["update_checks_off"] is False
    update_game(game_id, {"update_checks_off": True})
    with closing(get_connection()) as conn:
        conn.execute("PRAGMA user_version = 0")  # Force another migration.
        conn.commit()
    init_db()
    for fields in (
        {"play_status": "Archived"},
        {"play_status": "Playing"},
        {"version": "2"},
        {"f95_url": "https://f95zone.to/threads/123/"},
    ):
        update_game(game_id, fields)
        assert get_all_games()[0]["update_checks_off"] is True


@pytest.mark.parametrize("archived", [False, True])
@pytest.mark.parametrize("off", [False, True])
def test_updates_muted(archived, off):
    from core.database import updates_muted

    assert updates_muted(
        {"play_status": "Archived" if archived else "Playing", "update_checks_off": off}
    ) is (archived or off)


def test_new_games_join_the_chosen_collection():
    from core.database import create_collection, insert_wishlist_game

    def members(game_id):
        return next(g for g in get_all_games() if g["id"] == game_id)["collections"]

    def wishlist(title):
        with closing(get_connection()) as conn, conn:
            return insert_wishlist_game(conn.cursor(), title=title, f95_url="")

    create_collection("Inbox")
    create_collection("Best of")
    old = add_game("Before", "")
    assert members(old) == []
    assert members(wishlist("Before too")) == []

    update_setting("new_game_collection", "inbox")
    assert members(add_game("Default", "")) == ["Inbox"]
    assert members(add_game("Installed", "/game")) == ["Inbox"]
    assert members(wishlist("Wishlist")) == ["Inbox"]
    assert members(add_game("List", "", collections=["best of", "Best of"])) == [
        "Best of"
    ]
    assert members(add_game("Empty list", "", collections=[])) == []
    assert members(add_game("Lost name", "", collections=["Gone", "Best of"])) == [
        "Best of"
    ]
    assert members(old) == []

    # A later change leaves the games where they are.
    update_setting("new_game_collection", "")
    assert members(add_game("None", "")) == []
    assert sum(g["collections"] == ["Inbox"] for g in get_all_games()) == 3


def test_hidden_list_change_marks_a_local_sync_change():
    from core.database import DISCOVER_HIDDEN_SETTING, modify_setting

    update_setting("sync_local_modified_at", "2000-01-01T00:00:00Z")
    before, after = modify_setting(DISCOVER_HIDDEN_SETTING, lambda raw: raw)
    assert before == after
    assert get_setting("sync_local_modified_at") == "2000-01-01T00:00:00Z"
    value = '{"games": [], "developers": ["Studio X"], "tags": []}'
    _ = modify_setting(DISCOVER_HIDDEN_SETTING, lambda _raw: value)
    assert get_setting("sync_local_modified_at") != "2000-01-01T00:00:00Z"


def test_default_part_migration_runs_twice_and_is_device_local():
    from core.database import SYNC_GAME_COLUMNS, encode_default_part, get_game

    init_db()
    game_id = add_game("Seasons", "/s1/game.sh", version="S3 v0.19")
    assert game_id is not None
    with get_connection() as conn:
        conn.execute("ALTER TABLE games DROP COLUMN default_part")
        conn.commit()
    init_db()
    init_db()
    assert get_game(game_id)["default_part"] == ""
    assert "default_part" not in SYNC_GAME_COLUMNS

    before = get_setting("sync_local_modified_at")
    with get_connection() as conn:
        conn.execute(
            "UPDATE games SET default_part = ? WHERE id = ?",
            (encode_default_part("/s1/game.sh", "0.7"), game_id),
        )
        conn.commit()
    assert get_setting("sync_local_modified_at") == before


@pytest.mark.parametrize(
    "stored",
    [
        "",
        "not json",
        "[]",
        '{"version": "0.7"}',
        '{"exe_path": "/other.sh", "version": "0.7"}',
    ],
)
def test_default_part_that_does_not_fit_is_ignored(stored):
    from core.database import default_target_version

    game = {"exe_path": "/s1/game.sh", "version": "S3 v0.19", "default_part": stored}
    assert default_target_version(game) == "S3 v0.19"


def test_part_kind_is_stored_and_unknown_kinds_read_as_installed():
    from core.database import is_part_target, normalize_launch_target_version_kind

    assert normalize_launch_target_version_kind("part") == "part"
    assert normalize_launch_target_version_kind("something new") == "installed"
    assert is_part_target({"version_kind": "part"}) is True
    assert is_part_target({"version_kind": "kept"}) is False


# --- The library signals of "For you" (add-for-you-sort) ---


def test_library_signals_of_a_game():
    init_db()
    game_id = add_game(
        "Liked",
        "",
        f95_url="https://f95zone.to/threads/liked.10/",
        lc_url="https://lewdcorner.com/threads/liked.20/",
        tags="rpg, my own",
        developer="Dev",
    )
    steam = "https://store.steampowered.com/app/77/"
    database.add_game_links(game_id, [{"source": "steam", "id": "77", "url": steam}])
    update_game(
        game_id,
        {
            "is_favorite": True,
            "rating_story": 5,
            "rating_gameplay": 4,
            "play_status": "Completed",
        },
    )
    update_playtime(game_id, 7200)
    plain = add_game("Plain", "")
    archived = add_game("Archived", "")
    update_game(archived, {"play_status": "Archived"})
    (first, second, third) = database.get_library_signals()
    assert first.last_played
    assert replace(first, last_played="") == LibraryGame(
        id=game_id,
        title="Liked",
        tags="rpg, my own",
        developer="Dev",
        favorite=True,
        # Only the rated categories count.
        rating=4.5,
        playtime=7200,
        completed=True,
        f95_url=first.f95_url,
        lc_url=first.lc_url,
        links=(("steam", "77"),),
    )
    assert "10" in first.f95_url and "20" in first.lc_url
    assert second == LibraryGame(id=plain, title="Plain")
    assert third == LibraryGame(id=archived, title="Archived", archived=True)
    # A game that was finished once still counts as completed.
    update_game(game_id, {"play_status": "Playing"})
    assert database.get_library_signals()[0].completed


def test_library_signals_of_removed_games_need_stats():
    init_db()
    for number, title in enumerate(("Gone", "Forgotten"), start=1):
        game_id = add_game(
            title,
            "",
            f95_url=f"https://f95zone.to/threads/{number}/",
            lc_url=f"https://lewdcorner.com/threads/{number + 10}/",
            tags="rpg",
            developer="Dev",
        )
        database.add_game_links(
            game_id,
            [
                {
                    "source": "steam",
                    "id": str(number),
                    "url": f"https://store.steampowered.com/app/{number}/",
                }
            ],
        )
        update_game(game_id, {"play_status": "Completed"})
        session = start_play_session(game_id, "1.0")
        record_play_tick(game_id, session, 40 * 3600, True)
        delete_game(game_id)
    kept = {game.title: game for game in database.get_library_signals()}
    assert set(kept) == {"Gone", "Forgotten"}
    gone = kept["Gone"]
    assert gone.id < 0 and gone.removed_uid
    assert len({game.id for game in kept.values()}) == 2
    assert (gone.tags, gone.developer, gone.playtime) == ("rpg", "Dev", 40 * 3600)
    assert gone.completed and gone.last_played
    assert "/1/" in gone.f95_url and "11" in gone.lc_url
    assert gone.links == (("steam", "1"),)

    assert database.forget_removed_game(kept["Forgotten"].removed_uid)
    assert [game.title for game in database.get_library_signals()] == ["Gone"]

    library = add_game("Here", "")
    update_setting(database.STATS_SETTING, "false")
    assert [game.id for game in database.get_library_signals()] == [library]


def test_removed_games_are_not_read_while_stats_is_off(monkeypatch):
    def fail(*_args, **_kwargs):
        raise AssertionError("The history of removed games was read")

    init_db()
    update_setting(database.STATS_SETTING, "false")
    monkeypatch.setattr(database.play_history, "load_removed", fail)
    assert database.get_library_signals() == []

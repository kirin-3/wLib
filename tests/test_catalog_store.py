# SPDX-License-Identifier: GPL-3.0-or-later
import json
import sqlite3
import subprocess
import sys

from catalog_server.store import CatalogStore, StateStore, open_stores


def _tables(path):
    conn = sqlite3.connect(path)
    try:
        return {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    finally:
        conn.close()


def test_both_databases_are_created(tmp_path):
    catalog, state = open_stores(str(tmp_path / "data"))
    catalog.close()
    state.close()
    assert {
        "f95_threads",
        "dlsite_works",
        "ryuu_posts",
        "vndb_vns",
        "links",
        "f95_tag_names",
        "f95_prefix_names",
        "meta",
    } <= _tables(tmp_path / "data" / "catalog.sqlite")
    assert {"kv", "request_log", "runs", "run_sources", "source_status"} <= _tables(
        tmp_path / "data" / "state.sqlite"
    )
    conn = sqlite3.connect(tmp_path / "data" / "catalog.sqlite")
    assert conn.execute(
        "SELECT value FROM meta WHERE key='schema_version'"
    ).fetchone() == ("1",)
    for table in ("f95_threads", "dlsite_works", "ryuu_posts", "vndb_vns"):
        columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        assert {"first_seen", "last_seen", "removed_at"} <= columns
    conn.close()


def test_source_metadata_migration_preserves_existing_rows(tmp_path):
    path = str(tmp_path / "catalog.sqlite")
    old = CatalogStore(path)
    sources = (
        ("itch_games", "id", "studio/game", {}, {"created_at": None}),
        (
            "dlsite_works",
            "product_id",
            "RJ123456",
            {},
            {
                "rating": None,
                "rating_count": None,
                "genre_ids": "[]",
                "description": None,
                "description_checked_at": None,
            },
        ),
        (
            "vndb_vns",
            "vn_id",
            "v123",
            {},
            {
                "description": None,
                "rating": None,
                "votecount": None,
                "tag_ids": "[]",
            },
        ),
        (
            "ryuu_posts",
            "post_id",
            123,
            {"raw_title": "Raw title"},
            {"original_title": None, "language": None, "description": None},
        ),
    )
    for table, key, id_, fields, metadata in sources:
        old.upsert(
            table,
            key,
            [{key: id_, "title": "Existing", "url": "u", **fields}],
            "2026-10-26T00:00:00Z",
        )
        for column in metadata:
            old.conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    old.conn.execute("DROP TABLE tag_map")
    old.close()

    catalog = CatalogStore(path)
    try:
        assert "tag_map" in _tables(path)
        for table, key, id_, _, metadata in sources:
            columns = ", ".join(metadata)
            row = catalog.conn.execute(
                f"SELECT {key}, title, {columns} FROM {table}"
            ).fetchone()
            assert row == (id_, "Existing", *metadata.values())
    finally:
        catalog.close()


def test_upserted_vn_keeps_its_tag_ids(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    row = {"vn_id": "v1", "title": "A", "url": "u", "tag_ids": ["g133", "g7"]}
    catalog.upsert("vndb_vns", "vn_id", [row], "2026-01-01T00:00:00Z")
    catalog.upsert("vndb_vns", "vn_id", [{**row, "title": "B"}], "2026-02-01T00:00:00Z")
    assert catalog.conn.execute("SELECT title, tag_ids FROM vndb_vns").fetchone() == (
        "B",
        json.dumps(["g133", "g7"]),
    )
    catalog.close()


def test_upsert_keeps_first_seen_and_clears_removed(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    row = {"thread_id": 1, "title": "A", "tags": [1, 2], "url": "u"}
    catalog.upsert("f95_threads", "thread_id", [row], "2026-01-01T00:00:00Z")
    catalog.conn.execute("UPDATE f95_threads SET removed_at = 'x'")
    catalog.upsert(
        "f95_threads", "thread_id", [{**row, "title": "B"}], "2026-02-01T00:00:00Z"
    )
    assert catalog.conn.execute(
        "SELECT title, tags, first_seen, last_seen, removed_at FROM f95_threads"
    ).fetchone() == (
        "B",
        json.dumps([1, 2]),
        "2026-01-01T00:00:00Z",
        "2026-02-01T00:00:00Z",
        None,
    )


def test_f95_rating_count_migration_backfills_existing_details(tmp_path):
    path = str(tmp_path / "catalog.sqlite")
    now = "2026-10-26T00:00:00Z"
    catalog = CatalogStore(path)
    catalog.upsert(
        "f95_threads",
        "thread_id",
        [{"thread_id": 1, "title": "Existing game", "url": "u", "ts": 10}],
        now,
    )
    catalog.upsert_f95_details(
        1, 10, now, {"status": "ok", "overview": "Existing text"}
    )
    with catalog.conn:
        catalog.conn.execute(
            "ALTER TABLE f95_thread_details DROP COLUMN rating_count_attempted"
        )
        catalog.conn.execute("ALTER TABLE f95_thread_details DROP COLUMN rating_count")
    catalog.close()

    catalog = CatalogStore(path)
    try:
        assert catalog.conn.execute(
            "SELECT overview, rating_count FROM f95_thread_details WHERE thread_id = 1"
        ).fetchone() == ("Existing text", None)
        assert catalog.f95_details_queue(since_ts=20, limit=10) == [(1, 10)]
        catalog.upsert_f95_details(1, 10, now, {"status": "unreadable"})
        assert catalog.conn.execute(
            "SELECT overview, rating_count, rating_count_attempted FROM f95_thread_details"
        ).fetchone() == ("Existing text", None, 1)
        assert catalog.f95_details_queue(since_ts=20, limit=10) == []
        catalog.conn.execute("UPDATE f95_threads SET ts = 11 WHERE thread_id = 1")
        assert catalog.f95_details_queue(since_ts=20, limit=10) == [(1, 11)]
        catalog.upsert_f95_details(
            1,
            11,
            now,
            {"status": "ok", "overview": "Existing text", "rating_count": 12},
        )
        assert catalog.conn.execute(
            "SELECT overview, rating_count FROM f95_thread_details WHERE thread_id = 1"
        ).fetchone() == ("Existing text", 12)
        assert catalog.f95_details_queue(since_ts=20, limit=10) == []
    finally:
        catalog.close()


def test_failed_f95_read_keeps_the_stored_review_count(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    now = "2026-10-26T00:00:00Z"
    catalog.upsert(
        "f95_threads",
        "thread_id",
        [{"thread_id": 1, "title": "Game", "url": "u", "ts": 11}],
        now,
    )
    try:
        catalog.upsert_f95_details(
            1, 10, now, {"status": "ok", "overview": "Text", "rating_count": 12}
        )
        catalog.upsert_f95_details(1, 11, now, {"status": "unreadable"})
        assert catalog.conn.execute(
            "SELECT status, overview, rating_count, rating_count_attempted, "
            + "kept_after_failure FROM f95_thread_details WHERE thread_id = 1"
        ).fetchone() == ("ok", "Text", 12, 1, 1)
        assert catalog.f95_details_queue(since_ts=20, limit=10) == []
    finally:
        catalog.close()


def test_requeue_f95_missing_counts_takes_only_read_details_without_a_count(
    tmp_path,
):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    now = "2026-12-01T00:00:00Z"
    catalog.upsert(
        "f95_threads",
        "thread_id",
        [
            {"thread_id": i, "title": f"Game {i}", "url": "u", "ts": 10, "views": i}
            for i in range(1, 6)
        ],
        now,
    )
    try:
        # 1: read, no count (the old parser). 2: read with a count.
        # 3: F95 "not found". 4: no first post. 5: never tried for a count.
        catalog.upsert_f95_details(1, 10, now, {"status": "ok", "overview": "A"})
        catalog.upsert_f95_details(
            2, 10, now, {"status": "ok", "overview": "B", "rating_count": 7}
        )
        catalog.upsert_f95_details(3, 10, now, {"status": "missing"})
        catalog.upsert_f95_details(4, 10, now, {"status": "unreadable"})
        catalog.upsert_f95_details(5, 10, now, {"status": "ok", "overview": "E"})
        with catalog.conn:
            catalog.conn.execute(
                "UPDATE f95_thread_details SET rating_count_attempted = 0 "
                + "WHERE thread_id = 5"
            )
        assert catalog.f95_details_queue(since_ts=20, limit=10) == [(5, 10)]

        assert catalog.requeue_f95_missing_counts() == 1
        rows = catalog.conn.execute(
            "SELECT thread_id, status, rating_count, rating_count_attempted "
            + "FROM f95_thread_details ORDER BY thread_id"
        ).fetchall()
        assert rows == [
            (1, "ok", None, 0),
            (2, "ok", 7, 1),
            (3, "missing", None, 1),
            (4, "unreadable", None, 1),
            (5, "ok", None, 0),
        ]
        # No count first, most viewed first.
        assert catalog.f95_details_queue(since_ts=20, limit=10) == [(5, 10), (1, 10)]
        assert catalog.requeue_f95_missing_counts() == 0
    finally:
        catalog.close()


def test_tag_map_run_record_migration_preserves_history(tmp_path):
    path = str(tmp_path / "state.sqlite")
    state = StateStore(path)
    now = "2026-11-28T00:00:00Z"
    original_id = state.start_run(now)
    state.finish_run(original_id, now, "before.sqlite.xz")
    state.conn.execute("ALTER TABLE runs DROP COLUMN tag_map")
    state.close()

    state = StateStore(path)
    try:
        new_id = state.start_run(now)
        issues = {"rows": 1, "changed": ["Line 2"], "dropped": []}
        state.finish_run(new_id, now, "after.sqlite.xz", tag_map=issues)
        new, original = state.recent_runs()
        assert (new["id"], new["tag_map"]) == (new_id, issues)
        assert (original["id"], original["published"], original["tag_map"]) == (
            original_id,
            "before.sqlite.xz",
            None,
        )
    finally:
        state.close()


def test_old_request_log_gets_the_lane_column_and_counts_as_fresh(tmp_path):
    path = str(tmp_path / "state.sqlite")
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE request_log (id INTEGER PRIMARY KEY, site TEXT NOT NULL, "
        "at REAL NOT NULL, status INTEGER);"
        "INSERT INTO request_log (site, at, status) VALUES ('f95', 100.0, 200);"
    )
    conn.close()

    state = StateStore(path)
    try:
        state.log_request("f95", 200.0, 200, "background")
        assert state.request_times("f95", 0) == [100.0, 200.0]
        assert state.request_times("f95", 0, "fresh") == [100.0]
        assert state.request_times("f95", 0, "background") == [200.0]
    finally:
        state.close()


def test_pauses_are_stored_until_their_end(tmp_path):
    path = str(tmp_path / "state.sqlite")
    state = StateStore(path)
    state.set_pause("f95", 1000.0, "rate limited (HTTP 429)")
    state.close()

    state = StateStore(path)
    try:
        assert state.pause("f95", 999.0) == (1000.0, "rate limited (HTTP 429)")
        assert state.pause("f95", 1000.0) is None
        assert state.pause("dlsite", 0.0) is None
        assert state.pauses(500.0) == {"f95": (1000.0, "rate limited (HTTP 429)")}
        assert state.pauses(1500.0) == {}
    finally:
        state.close()


def test_state_values_round_trip(tmp_path):
    state = StateStore(str(tmp_path / "state.sqlite"))
    state.put("f95", "sweep_page", 12)
    state.put("dlsite", "sweep_cursor", [1, 3])
    assert state.get("f95", "sweep_page") == 12
    assert state.get("dlsite", "sweep_cursor") == [1, 3]
    state.put("f95", "sweep_page", None)
    assert state.get("f95", "sweep_page", "gone") == "gone"


def test_format_module_imports_nothing_from_the_app():
    code = (
        "import sys, core.catalog_format; "
        "bad = [m for m in sys.modules if m == 'webview' or (m.startswith('core.') "
        "and m != 'core.catalog_format')]; print(bad); raise SystemExit(1 if bad else 0)"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_a_later_success_clears_the_last_error(tmp_path):
    state = StateStore(str(tmp_path / "state.sqlite"))
    run_id = state.start_run("2026-01-01T00:00:00Z")
    state.record_source(
        run_id, "f95", "error", 0, 1, "timed out", "2026-01-01T00:01:00Z"
    )
    assert state.source_status("f95")["last_error"] == "timed out"
    state.record_source(run_id + 1, "f95", "ok", 5, 2, None, "2026-01-01T12:00:00Z")
    status = state.source_status("f95")
    assert (
        status["last_error"] is None
        and status["last_success_at"] == "2026-01-01T12:00:00Z"
    )


def test_imported_rows_survive_sweeps_until_the_source_lists_them(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    row = {"thread_id": 1, "title": "A", "url": "u"}
    catalog.upsert(
        "f95_threads", "thread_id", [row], "2026-01-01T00:00:00Z", origin="import"
    )
    assert (
        catalog.mark_removed("f95", "2026-02-01T00:00:00Z", "2026-02-01T00:00:00Z") == 0
    )
    catalog.upsert("f95_threads", "thread_id", [row], "2026-02-01T00:00:00Z")
    assert catalog.conn.execute("SELECT origin FROM f95_threads").fetchone() == (None,)
    assert (
        catalog.mark_removed("f95", "2026-03-01T00:00:00Z", "2026-03-01T00:00:00Z") == 1
    )


def test_older_catalogs_get_the_origin_column(tmp_path):
    path = tmp_path / "catalog.sqlite"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE f95_threads (thread_id INTEGER PRIMARY KEY, title TEXT NOT NULL, "
        + "url TEXT NOT NULL, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, removed_at TEXT)"
    )
    conn.commit()
    conn.close()
    catalog = CatalogStore(str(path))
    columns = {row[1] for row in catalog.conn.execute("PRAGMA table_info(f95_threads)")}
    catalog.close()
    assert "origin" in columns


def test_older_catalog_gets_nullable_screens(tmp_path):
    path = tmp_path / "old.sqlite"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE f95_threads (thread_id INTEGER PRIMARY KEY, title TEXT, url TEXT, first_seen TEXT, last_seen TEXT)"
    )
    conn.execute("INSERT INTO f95_threads VALUES (1, 'A', 'u', 'x', 'x')")
    conn.commit()
    conn.close()
    catalog = CatalogStore(str(path))
    assert catalog.conn.execute("SELECT screens FROM f95_threads").fetchone() == (None,)
    assert catalog.conn.execute(
        "SELECT value FROM meta WHERE key='schema_version'"
    ).fetchone() == ("1",)
    catalog.close()


LC_TABLES = {"lc_threads", "lc_prefix_names", "lc_thread_details"}


def _lc_row(thread_id, ts, views=0, **extra):
    return {
        "thread_id": thread_id,
        "title": f"T{thread_id}",
        "ts": ts,
        "views": views,
        "url": f"https://lewdcorner.com/threads/{thread_id}/",
        **extra,
    }


def test_new_and_existing_catalogs_get_the_lc_tables(tmp_path):
    CatalogStore(str(tmp_path / "new.sqlite")).close()
    assert LC_TABLES <= _tables(tmp_path / "new.sqlite")
    # A catalog from before LC: only the F95 table.
    path = tmp_path / "old.sqlite"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE f95_threads (thread_id INTEGER PRIMARY KEY, title TEXT NOT NULL, "
        + "url TEXT NOT NULL, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, removed_at TEXT)"
    )
    conn.commit()
    conn.close()
    CatalogStore(str(path)).close()
    assert LC_TABLES <= _tables(path)


def test_lc_count_ignores_removed_and_mark_removed_skips_imports(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    catalog.upsert(
        "lc_threads",
        "thread_id",
        [_lc_row(1, 10), _lc_row(2, 20)],
        "2026-01-01T00:00:00Z",
    )
    catalog.upsert(
        "lc_threads",
        "thread_id",
        [_lc_row(3, 30, tier="Premium")],
        "2026-01-01T00:00:00Z",
        origin="import",
    )
    catalog.upsert("lc_threads", "thread_id", [_lc_row(1, 10)], "2026-02-01T00:00:00Z")
    # The feed owns the Free threads; the manifest counts the whole table.
    assert catalog.count("lc") == 2
    assert catalog.count("lc", whole_table=True) == 3
    # Thread 2 was not seen after the sweep start; thread 3 is imported.
    assert (
        catalog.mark_removed("lc", "2026-01-15T00:00:00Z", "2026-02-01T00:00:00Z") == 1
    )
    assert catalog.count("lc") == 1
    removed = catalog.conn.execute(
        "SELECT thread_id FROM lc_threads WHERE removed_at IS NOT NULL"
    ).fetchall()
    assert removed == [(2,)]


def test_lc_details_queue_reads_changed_threads_before_never_read_ones(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    now = "2026-01-01T00:00:00Z"
    catalog.upsert(
        "lc_threads",
        "thread_id",
        [
            _lc_row(1, 100, views=5, cover_url="c"),
            _lc_row(2, 200, views=999, cover_url="c"),
            _lc_row(3, 300, views=1, cover_url="c"),
            _lc_row(4, 50, views=10, cover_url="c"),
        ],
        now,
    )
    # Thread 1 was read at ts 90 and changed since; thread 4 is up to date.
    catalog.upsert_lc_details(1, 90, now, {"status": "ok"})
    catalog.upsert_lc_details(4, 50, now, {"status": "missing"})
    # since=250: thread 3 is new after the first run; 2 is an old never-read thread.
    assert catalog.lc_details_queue(250, 10) == [(3, 300), (1, 100), (2, 200)]
    assert catalog.lc_details_queue(250, 10, "changed") == [(3, 300), (1, 100)]
    assert catalog.lc_details_queue(250, 10, "backfill") == [(2, 200)]
    assert catalog.lc_newest_ts() == 300
    assert catalog.count("lc_threads") == 2


def _lc_details(catalog, thread_id):
    return catalog.conn.execute(
        "SELECT thread_ts, status, overview, origin FROM lc_thread_details WHERE thread_id = ?",
        (thread_id,),
    ).fetchone()


def test_imported_lc_details_are_read_as_never_read(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    now = "2026-01-01T00:00:00Z"
    catalog.upsert(
        "lc_threads",
        "thread_id",
        [_lc_row(1, 100, views=5), _lc_row(2, 200, views=9)],
        now,
    )
    assert catalog.import_lc_details(
        {
            1: {"overview": "Atlas text"},
            2: {"overview": "Atlas two"},
            99: {"overview": "x"},
        },
        now,
    ) == (2, 0)
    assert _lc_details(catalog, 1) == (None, "ok", "Atlas text", "import")
    # since=250: neither is new; both count as never read, most viewed first.
    assert catalog.lc_details_queue(250, 10) == [(2, 200), (1, 100)]


def test_lc_page_details_replace_imported_ones_and_are_never_replaced(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    now = "2026-01-01T00:00:00Z"
    catalog.upsert("lc_threads", "thread_id", [_lc_row(1, 100)], now)
    catalog.import_lc_details({1: {"overview": "Atlas text"}}, now)
    catalog.upsert_lc_details(1, 100, now, {"status": "ok", "overview": "LC text"})
    assert _lc_details(catalog, 1) == (100, "ok", "LC text", None)
    assert catalog.import_lc_details({1: {"overview": "Atlas again"}}, now) == (0, 0)
    assert _lc_details(catalog, 1) == (100, "ok", "LC text", None)
    assert catalog.lc_details_queue(0, 10) == []


def test_a_refused_lc_page_keeps_imported_details(tmp_path):
    # A Plus thread a Standard account cannot open keeps Atlas's values.
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    now = "2026-01-01T00:00:00Z"
    catalog.upsert("lc_threads", "thread_id", [_lc_row(1, 100)], now)
    catalog.import_lc_details({1: {"overview": "Atlas text"}}, now)
    catalog.upsert_lc_details(1, 100, now, {"status": "missing"})
    assert _lc_details(catalog, 1) == (100, "ok", "Atlas text", "import")
    assert catalog.lc_details_queue(0, 10) == []
    # Importing again refreshes the values but keeps the read, so LC is not asked again.
    assert catalog.import_lc_details({1: {"overview": "Atlas new"}}, now) == (0, 1)
    assert _lc_details(catalog, 1) == (100, "ok", "Atlas new", "import")
    assert catalog.lc_details_queue(0, 10) == []
    # A change in the feed reads the page again.
    catalog.upsert("lc_threads", "thread_id", [_lc_row(1, 150)], now)
    assert catalog.lc_details_queue(0, 10) == [(1, 150)]


def test_a_failed_lc_reread_keeps_stored_page_details(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    now = "2026-01-01T00:00:00Z"
    catalog.upsert("lc_threads", "thread_id", [_lc_row(1, 100)], now)
    catalog.upsert_lc_details(1, 100, now, {"status": "ok", "overview": "LC text"})
    for status in ("missing", "unreadable"):
        catalog.upsert("lc_threads", "thread_id", [_lc_row(1, 150)], now)
        catalog.upsert_lc_details(1, 150, now, {"status": status})
        assert _lc_details(catalog, 1) == (150, "ok", "LC text", None)
        assert catalog.lc_details_queue(0, 10) == []


def test_a_failed_f95_reread_keeps_stored_details(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    now = "2026-01-01T00:00:00Z"
    catalog.upsert_f95_details(1, 100, now, {"status": "ok", "overview": "F95 text"})
    for status in ("missing", "unreadable"):
        catalog.upsert_f95_details(1, 150, now, {"status": status})
        row = catalog.conn.execute(
            "SELECT thread_ts, status, overview FROM f95_thread_details WHERE thread_id = 1"
        ).fetchone()
        assert row == (150, "ok", "F95 text")
    # A thread never read well still records the failed read.
    catalog.upsert_f95_details(2, 100, now, {"status": "missing"})
    row = catalog.conn.execute(
        "SELECT thread_ts, status FROM f95_thread_details WHERE thread_id = 2"
    ).fetchone()
    assert row == (100, "missing")


def test_old_catalogs_get_the_lc_details_origin_column(tmp_path):
    path = str(tmp_path / "catalog.sqlite")
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE lc_thread_details (thread_id INTEGER PRIMARY KEY, thread_ts INTEGER, "
        "fetched_at TEXT NOT NULL, status TEXT NOT NULL, overview TEXT, developer TEXT, "
        "release_text TEXT, released_at TEXT, language TEXT, "
        "languages TEXT NOT NULL DEFAULT '[]', os TEXT NOT NULL DEFAULT '[]', "
        "external_ids TEXT NOT NULL DEFAULT '{}')"
    )
    conn.execute(
        "INSERT INTO lc_thread_details (thread_id, thread_ts, fetched_at, status) "
        "VALUES (1, 5, 'x', 'ok')"
    )
    conn.commit()
    conn.close()
    catalog = CatalogStore(path)
    assert _lc_details(catalog, 1) == (5, "ok", None, None)


def test_lc_prefix_names_are_kept_by_id(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    catalog.upsert_lc_prefix_names({22: "Other", 29: "Other", 8: "RPGM"})
    catalog.upsert_lc_prefix_names({8: "RPGM"})
    assert catalog.lc_prefix_ids_by_name() == {"other": [22, 29], "rpgm": [8]}


def _removed(catalog):
    return [
        row[0]
        for row in catalog.conn.execute(
            "SELECT thread_id FROM lc_threads WHERE removed_at IS NOT NULL ORDER BY thread_id"
        )
    ]


def test_each_lc_sweep_marks_only_its_own_tier(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    jan, feb, mar = (
        "2026-01-01T00:00:00Z",
        "2026-02-01T00:00:00Z",
        "2026-03-01T00:00:00Z",
    )
    catalog.upsert(
        "lc_threads",
        "thread_id",
        [
            _lc_row(1, 10, tier="Free"),
            _lc_row(24724, 20, tier="Premium"),
            _lc_row(900, 30, tier="Premium"),
        ],
        jan,
    )
    catalog.upsert(
        "lc_threads",
        "thread_id",
        [_lc_row(5, 50, tier="Premium")],
        jan,
        origin="import",
    )
    # Without Plus the feed lists no Plus thread; its sweep leaves them alone.
    catalog.upsert("lc_threads", "thread_id", [_lc_row(1, 10)], mar)
    assert catalog.mark_removed("lc", feb, mar) == 0
    # The Plus listing never lists Free threads; it marks Plus thread 900,
    # which two sweeps did not see, and never the imported one.
    catalog.upsert("lc_threads", "thread_id", [_lc_row(24724, 20, tier="Premium")], mar)
    assert catalog.mark_removed("lc_plus", feb, mar) == 1
    assert _removed(catalog) == [900]
    # The imported Plus thread still counts.
    assert catalog.count("lc") == 1 and catalog.count("lc_plus") == 2
    assert catalog.changes_since("lc_plus", mar) == (0, 1)
    assert catalog.changes_since("lc", mar) == (0, 0)


def test_premium_page_values_replace_the_version_and_tags(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    now = "2026-01-01T00:00:00Z"
    catalog.upsert(
        "lc_threads",
        "thread_id",
        [
            _lc_row(24724, 100, tier="Premium", version=None, tags=["old"]),
            _lc_row(6, 100, tier="Free", version="0.5", tags=["3dcg"]),
        ],
        now,
    )
    catalog.upsert_lc_premium_details(
        24724, 100, now, {"status": "ok"}, "1.20", ["2dcg", "rpg"]
    )
    catalog.upsert_lc_premium_details(6, 100, now, {"status": "ok"}, "9.9", ["other"])
    found = dict(
        (row[0], row[1:])
        for row in catalog.conn.execute(
            "SELECT thread_id, version, tags FROM lc_threads"
        )
    )
    assert found[24724] == ("1.20", '["2dcg", "rpg"]')
    # A Free thread keeps the feed's version and tags.
    assert found[6] == ("0.5", '["3dcg"]')
    status = catalog.conn.execute(
        "SELECT status FROM lc_thread_details WHERE thread_id = 24724"
    ).fetchone()
    assert status == ("ok",)


def test_a_premium_page_without_a_version_or_tags_keeps_the_stored_ones(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    now = "2026-01-01T00:00:00Z"
    row = _lc_row(24724, 100, tier="Premium", version="1.1", tags=["rpg"])
    catalog.upsert("lc_threads", "thread_id", [row], now)

    def read(version, tags, ts=100):
        catalog.upsert_lc_premium_details(
            24724, ts, now, {"status": "ok"}, version, tags
        )
        return catalog.conn.execute("SELECT version, tags FROM lc_threads").fetchone()

    assert read(None, []) == ("1.1", '["rpg"]')
    assert read("1.2", []) == ("1.2", '["rpg"]')
    assert read(None, ["2dcg"]) == ("1.2", '["2dcg"]')
    # Read for another date: neither is written.
    assert read("0.9", ["old"], ts=90) == ("1.2", '["2dcg"]')


def test_a_plus_listing_fills_only_what_the_feed_does_not_give(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    jan, feb = "2026-01-01T00:00:00Z", "2026-02-01T00:00:00Z"
    feed = {
        "tier": "Premium",
        "creator": "Kogumaya",
        "version": "1.1",
        "updated_at": "x",
        "prefixes": [22],
        "tags": ["rpg"],
        "platforms": ["Windows"],
        "screens": ["s"],
        "likes": 3,
        "rating": 4.5,
    }
    catalog.upsert(
        "lc_threads",
        "thread_id",
        [
            _lc_row(1, 100, views=7, cover_url=None, **feed),
            _lc_row(2, 100, views=7, cover_url="old", **feed),
        ],
        jan,
    )
    assert catalog.mark_removed("lc_plus", feb, feb) == 2

    def stored():
        cursor = catalog.conn.execute("SELECT * FROM lc_threads ORDER BY thread_id")
        names = [column[0] for column in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]

    before = stored()
    state = catalog.lc_listing_state([1, 2])
    assert [(state[n].has_cover, state[n].has_forum) for n in (1, 2)] == [
        (False, False),
        (True, False),
    ]
    assert catalog.fill_lc_listing(119, "Premium", [(1, "new"), (2, None)], feb) == 2
    filled = {"node_id": 119, "last_seen": feb, "removed_at": None}
    assert stored() == [
        {**before[0], **filled, "cover_url": "new"},
        # A card without a cover keeps the stored one.
        {**before[1], **filled, "cover_url": "old"},
    ]
    assert catalog.lc_listing_state([1])[1] == (100, "Premium", None, True, True)


def test_threads_without_a_cover_are_read_once_more_after_changed_ones(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    now = "2026-01-01T00:00:00Z"
    catalog.upsert(
        "lc_threads",
        "thread_id",
        [
            _lc_row(1, 100, views=5, tier="Free", cover_url=None),
            _lc_row(2, 100, views=50, tier="Free", cover_url=None),
            _lc_row(3, 100, views=20, tier="Free", cover_url=None),
            _lc_row(4, 300, views=1, cover_url="c", tier="Free"),  # changed
            _lc_row(5, 100, views=999, cover_url="c", tier="Free"),
            _lc_row(6, 100, views=999, cover_url=None, tier="Premium"),
            _lc_row(7, 2000, views=1, tier="Free", cover_url=None),  # new, never read
            _lc_row(8, 1500, views=900, tier="Free", cover_url=None),  # new, never read
        ],
        now,
    )
    for thread_id in range(1, 7):
        catalog.upsert_lc_details(thread_id, 100, now, {"status": "ok"})
    # As stored before this step took images: only the Plus page counts as read.
    catalog.conn.execute(
        "UPDATE lc_thread_details SET screens_version = (thread_id = 6)"
    )
    catalog.conn.commit()

    def queue():
        return [n for n, _ts in catalog.lc_details_queue(1000, 10, "changed")]

    # New and changed threads newest first, then coverless ones by views.
    assert queue() == [7, 8, 4, 2, 3, 1]
    assert catalog.lc_details_queue(1000, 10, "backfill") == []
    catalog.upsert_lc_details(2, 100, now, {"status": "ok"}, "cover", ["shot"])
    catalog.upsert_lc_details(3, 100, now, {"status": "missing"})
    catalog.upsert_lc_details(1, 100, now, {"status": "unreadable"})
    assert queue() == [7, 8, 4]


def test_a_premium_page_read_for_an_older_date_keeps_the_version_empty(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    now = "2026-01-01T00:00:00Z"
    catalog.upsert(
        "lc_threads", "thread_id", [_lc_row(24724, 200, tier="Premium")], now
    )
    catalog.upsert_lc_premium_details(24724, 100, now, {"status": "ok"}, "1.20", [])
    assert catalog.conn.execute(
        "SELECT version FROM lc_threads WHERE thread_id = 24724"
    ).fetchone() == (None,)


def test_imported_or_refused_reads_are_marked_unread(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    now = "2026-01-01T00:00:00Z"
    catalog.upsert(
        "lc_threads",
        "thread_id",
        [
            _lc_row(1, 100, tier="Premium"),
            _lc_row(2, 100, tier="Premium"),
            _lc_row(3, 100, tier="Premium"),
            _lc_row(4, 100, tier="Premium"),
        ],
        now,
    )
    catalog.import_lc_details({1: {"overview": "Atlas"}}, now)
    # Plus reads, as the details step stores them.
    # Thread 1: imported details kept after a refused read. Thread 2: refused.
    # Thread 3: read from LC's page. Thread 4: a refused re-read.
    catalog.upsert_lc_premium_details(1, 100, now, {"status": "missing"}, None, [])
    catalog.upsert_lc_premium_details(2, 100, now, {"status": "missing"}, None, [])
    catalog.upsert_lc_premium_details(3, 100, now, {"status": "ok"}, None, [])
    catalog.upsert_lc_premium_details(
        4, 90, now, {"status": "ok", "overview": "LC text"}, None, []
    )
    catalog.upsert_lc_premium_details(4, 100, now, {"status": "missing"}, None, [])
    assert catalog.lc_details_queue(0, 10) == []
    assert catalog.mark_lc_pages_unread([1, 2, 3, 4]) == 3
    assert catalog.lc_details_queue(10_000, 10) == [(1, 100), (2, 100), (4, 100)]


def test_older_catalog_gets_dlsite_english_columns(tmp_path):
    path = tmp_path / "old.sqlite"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE dlsite_works (product_id TEXT PRIMARY KEY, site TEXT, "
        "title TEXT NOT NULL, circle_id TEXT, circle TEXT, work_type TEXT, "
        "age_category INTEGER, genres TEXT NOT NULL DEFAULT '[]', "
        "released_at TEXT, cover_url TEXT, url TEXT NOT NULL, "
        "first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, removed_at TEXT, origin TEXT)"
    )
    conn.execute(
        "INSERT INTO dlsite_works (product_id, title, url, first_seen, last_seen) "
        "VALUES ('RJ01609862', '日本語タイトル', 'u', 'x', 'x')"
    )
    conn.commit()
    conn.close()
    catalog = CatalogStore(str(path))
    try:
        columns = {
            row[1] for row in catalog.conn.execute("PRAGMA table_info(dlsite_works)")
        }
        assert {"title_en", "circle_en", "genres_en"} <= columns
        assert catalog.conn.execute(
            "SELECT title_en, circle_en, genres_en FROM dlsite_works "
            "WHERE product_id = 'RJ01609862'"
        ).fetchone() == (None, None, None)
        assert catalog.conn.execute(
            "SELECT value FROM meta WHERE key='schema_version'"
        ).fetchone() == ("1",)
    finally:
        catalog.close()


def test_state_dlsite_genres_round_trip_and_unknown_ids(tmp_path):
    state = StateStore(str(tmp_path / "state.sqlite"))
    try:
        assert not state.has_dlsite_genres()
        assert state.unknown_dlsite_genres(["113", "648", "113"]) == ["113", "648"]
        now = "2026-11-24T00:00:00Z"
        state.upsert_dlsite_genres({"113": "Dub-con", "648": "淫紋"}, now)
        assert state.has_dlsite_genres()
        assert state.dlsite_genre_names(["113", "648", "999"]) == {
            "113": "Dub-con",
            "648": "淫紋",
        }
        assert state.dlsite_genre_names() == {"113": "Dub-con", "648": "淫紋"}
        assert state.unknown_dlsite_genres(["113", "648", "269"]) == ["269"]
        # Updating a genre refreshes its English name.
        state.upsert_dlsite_genres({"113": "Coercion"}, "2026-11-25T00:00:00Z")
        assert state.dlsite_genre_names(["113"]) == {"113": "Coercion"}
    finally:
        state.close()


def test_details_from_before_dlsite_ids_are_read_again_last(tmp_path):
    path = str(tmp_path / "catalog.sqlite")
    now = "2026-11-24T00:00:00Z"
    catalog = CatalogStore(path)
    catalog.upsert(
        "f95_threads",
        "thread_id",
        [
            {
                "thread_id": thread_id,
                "title": f"T{thread_id}",
                "url": "u",
                "ts": ts,
                "views": views,
            }
            for thread_id, ts, views in ((1, 10, 999), (2, 20, 5), (3, 30, 1))
        ],
        now,
    )
    catalog.upsert(
        "lc_threads", "thread_id", [_lc_row(7, 70, views=9), _lc_row(8, 80)], now
    )
    # Thread 1 and LC thread 7 were read before DLsite IDs were kept.
    catalog.upsert_f95_details(1, 10, now, {"status": "ok", "rating_count": 3})
    catalog.upsert_f95_details(2, 15, now, {"status": "ok", "rating_count": 3})
    catalog.upsert_lc_details(7, 70, now, {"status": "ok"})
    with catalog.conn:
        for table in ("f95_thread_details", "lc_thread_details"):
            catalog.conn.execute(f"ALTER TABLE {table} DROP COLUMN ids_version")
    catalog.close()

    catalog = CatalogStore(path)
    try:
        # Changed (2), then never read (3), then the old IDs (1).
        assert catalog.f95_details_queue(since_ts=35, limit=10) == [
            (2, 20),
            (3, 30),
            (1, 10),
        ]
        assert catalog.f95_details_queue(35, 10, "changed") == [(2, 20)]
        assert catalog.f95_details_queue(35, 10, "backfill") == [(3, 30), (1, 10)]
        assert catalog.lc_details_queue(75, 10) == [(8, 80), (7, 70)]
        assert catalog.lc_details_queue(75, 10, "changed") == [(8, 80)]
        assert catalog.lc_details_queue(75, 10, "backfill") == [(7, 70)]
        catalog.upsert_f95_details(1, 10, now, {"status": "ok", "rating_count": 3})
        catalog.upsert_lc_details(7, 70, now, {"status": "unreadable"})
        assert catalog.f95_details_queue(since_ts=35, limit=10) == [(2, 20), (3, 30)]
        # A failed read keeps the old details and does not ask again.
        assert catalog.lc_details_queue(75, 10) == [(8, 80)]
    finally:
        catalog.close()


def _dlsite_work(product_id, released_at, site="maniax"):
    return {
        "product_id": product_id,
        "site": site,
        "title": product_id,
        "released_at": released_at,
        "url": f"https://www.dlsite.com/{site}/work/=/product_id/{product_id}.html",
    }


def _group(catalog, group_key, *members):
    with catalog.conn:
        catalog.conn.executemany(
            "INSERT INTO game_groups (src, id, group_key) VALUES (?, ?, ?)",
            [(src, entry, group_key) for src, entry in members],
        )


def test_dlsite_details_queue_splits_new_works_from_the_backlog(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    old, recent, now = (
        "2026-01-01T00:00:00Z",
        "2026-02-08T00:00:00Z",
        "2026-02-10T00:00:00Z",
    )
    catalog.upsert(
        "dlsite_works",
        "product_id",
        [
            _dlsite_work("RJ1", "2020-01-01 00:00:00"),
            _dlsite_work("RJ2", "2025-01-01 00:00:00"),
            _dlsite_work("RJ3", None),
            _dlsite_work("RJ4", "2024-01-01 00:00:00", site="appx"),
            _dlsite_work("RJ5", "2023-01-01 00:00:00"),
            _dlsite_work("RJ9", "2019-01-01 00:00:00"),
        ],
        old,
    )
    catalog.upsert(
        "dlsite_works", "product_id", [_dlsite_work("RJ6", "2019-01-01")], recent
    )
    catalog.upsert(
        "dlsite_works", "product_id", [_dlsite_work("RJ7", "2018-01-01")], now
    )
    # A read work (also an empty one) and a removed work are left out.
    catalog.set_dlsite_description("RJ5", None, now)
    with catalog.conn:
        catalog.conn.execute(
            "UPDATE dlsite_works SET removed_at = ? WHERE product_id = 'RJ9'", (now,)
        )
    assert catalog.dlsite_details_queue("changed", 10, now=now) == [
        ("RJ7", _dlsite_work("RJ7", None)["url"]),
        ("RJ6", _dlsite_work("RJ6", None)["url"]),
    ]
    # Newest release first; a work without a date comes last.
    assert [
        product_id
        for product_id, _url in catalog.dlsite_details_queue("backfill", 10, now=now)
    ] == ["RJ2", "RJ1", "RJ3"]
    assert [
        product_id
        for product_id, _url in catalog.dlsite_details_queue("backfill", 1, now=now)
    ] == ["RJ2"]
    # Eight days later RJ6 is part of the backlog.
    assert [
        product_id
        for product_id, _url in catalog.dlsite_details_queue(
            "backfill", 10, now="2026-02-16T00:00:01Z"
        )
    ] == ["RJ2", "RJ1", "RJ6", "RJ3"]


def test_dlsite_details_queue_leaves_out_works_that_another_source_covers(
    tmp_path,
):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    now = "2026-02-10T00:00:00Z"
    works = ["RJ10", "RJ11", "RJ12", "RJ13", "RJ14", "RJ15", "RJ16"]
    catalog.upsert(
        "dlsite_works",
        "product_id",
        [
            _dlsite_work(work, f"2020-01-{index + 1:02d}")
            for index, work in enumerate(works)
        ],
        "2026-01-01T00:00:00Z",
    )
    _group(catalog, "f95:1", ("f95", "1"), ("dlsite", "RJ10"))
    _group(catalog, "lc:2", ("lc", "2"), ("dlsite", "RJ11"))
    _group(catalog, "dlsite:RJ12", ("dlsite", "RJ12"), ("vndb", "v3"))
    _group(catalog, "dlsite:RJ13", ("dlsite", "RJ13"), ("ryuugames", "4"))
    # Grouped only with DLsite works, or with nothing: still read.
    _group(catalog, "dlsite:RJ14", ("dlsite", "RJ14"), ("dlsite", "RJ15"))
    _group(catalog, "dlsite:RJ16", ("dlsite", "RJ16"))
    queue = catalog.dlsite_details_queue("backfill", 10, now=now)
    assert [product_id for product_id, _url in queue] == ["RJ16", "RJ15", "RJ14"]
    # A rebuild that drops the last covering partner puts the work back.
    with catalog.conn:
        catalog.conn.execute("DELETE FROM game_groups WHERE src = 'f95'")
    queue = catalog.dlsite_details_queue("backfill", 10, now=now)
    assert [product_id for product_id, _url in queue] == [
        "RJ16",
        "RJ15",
        "RJ14",
        "RJ10",
    ]


def test_dlsite_details_queue_refuses_an_unknown_kind(tmp_path):
    import pytest

    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    with pytest.raises(ValueError, match="unknown queue kind"):
        catalog.dlsite_details_queue("all", 10)


def test_vndb_tag_tree_is_replaced_and_read_back(tmp_path):
    from catalog_server.store import VndbTag

    state = StateStore(str(tmp_path / "state.sqlite"))
    try:
        assert state.vndb_tags() == {}
        old = VndbTag("g1", "Old", "cont", False, True, ())
        assert state.replace_vndb_tags([old]) == 1
        tags = [
            VndbTag("g7", "Jealousy", "cont", False, True, ("g1",)),
            VndbTag("g8", "Grouping", "ero", True, False, ()),
            VndbTag("g9", "Netorare", "ero", False, True, ("g7", "g8")),
        ]
        assert state.replace_vndb_tags(tags) == 3
        assert state.vndb_tags() == {tag.tag_id: tag for tag in tags}
    finally:
        state.close()


def test_the_vndb_tag_tree_is_never_in_the_published_catalog(tmp_path):
    catalog, state = open_stores(str(tmp_path / "data"))
    catalog.close()
    state.close()
    assert "vndb_tags" in _tables(tmp_path / "data" / "state.sqlite")
    assert "vndb_tags" not in _tables(tmp_path / "data" / "catalog.sqlite")

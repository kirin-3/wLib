# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import lzma
import sqlite3
from contextlib import closing

from catalog_server.groups import rebuild_groups
from catalog_server.snapshot import build_snapshot, snapshot_name
from catalog_server.store import SOURCE_TABLES, open_stores
from core.catalog_format import SCHEMA_VERSION, SOURCES


def test_snapshot_decompresses_to_a_readable_catalog(tmp_path):
    catalog, state = open_stores(str(tmp_path / "data"))
    state.upsert_dlsite_genres({"1": "Genre"}, "2026-10-26T00:00:00Z")
    catalog.upsert(
        "f95_threads",
        "thread_id",
        [{"thread_id": 1, "title": "A", "url": "u"}],
        "2026-10-26T00:00:00Z",
    )
    catalog.upsert_f95_details(
        1, 10, "2026-10-26T00:00:00Z", {"status": "ok", "rating_count": 12}
    )
    rebuild_groups(catalog)
    snapshot = build_snapshot(catalog, str(tmp_path / "out"), "2026-10-27T05:12:09Z")
    assert snapshot.name == "catalog-20261027T051209Z.sqlite.xz"
    data = open(snapshot.path, "rb").read()
    assert len(data) == snapshot.size
    assert hashlib.sha256(data).hexdigest() == snapshot.sha256
    raw = lzma.decompress(data)
    assert len(raw) == snapshot.uncompressed_size
    db = tmp_path / "check.db"
    db.write_bytes(raw)
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    assert conn.execute("PRAGMA quick_check").fetchone() == ("ok",)
    assert SCHEMA_VERSION == 1
    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert "tag_map" in tables
    assert "dlsite_genres" not in tables
    for table, metadata in (
        (
            "dlsite_works",
            {
                "rating",
                "rating_count",
                "genre_ids",
                "description",
                "description_checked_at",
            },
        ),
        ("vndb_vns", {"description", "rating", "votecount", "languages", "olang"}),
        ("ryuu_posts", {"original_title", "language", "description"}),
    ):
        assert metadata <= {
            row[1] for row in conn.execute(f"PRAGMA table_info({table})")
        }
    assert dict(conn.execute("SELECT key, value FROM meta")) == {
        "schema_version": "1",
        "built_at": "2026-10-27T05:12:09Z",
    }
    assert conn.execute("SELECT title FROM f95_threads").fetchall() == [("A",)]
    assert conn.execute(
        "SELECT rating_count FROM f95_thread_details WHERE thread_id = 1"
    ).fetchone() == (12,)
    # Groups ride along without a schema change.
    assert conn.execute("SELECT src, id, group_key FROM game_groups").fetchall() == [
        ("f95", "1", "f95:1")
    ]
    conn.close()
    catalog.close()
    state.close()
    # Only the compressed file is left behind.
    assert sorted(path.name for path in (tmp_path / "out").iterdir()) == [snapshot.name]


def test_snapshot_names_sort_by_time():
    names = [
        snapshot_name(stamp)
        for stamp in (
            "2026-10-27T05:00:00Z",
            "2026-11-01T17:00:00Z",
            "2026-10-28T05:00:00Z",
        )
    ]
    assert sorted(names) == [names[0], names[2], names[1]]


def test_every_listing_keeps_the_time_it_was_first_seen(tmp_path):
    first, again, later = (
        "2026-12-01T05:00:00Z",
        "2026-12-08T05:00:00Z",
        "2026-12-15T05:00:00Z",
    )
    catalog, state = open_stores(str(tmp_path / "data"))
    rows = {
        "f95": {"thread_id": 1, "title": "A", "url": "u"},
        "lc": {"thread_id": 1, "title": "A", "url": "u", "tier": "Free"},
        "dlsite": {"product_id": "RJ01000001", "title": "A", "url": "u"},
        "ryuugames": {"post_id": 1, "title": "A", "raw_title": "A", "url": "u"},
        "vndb": {"vn_id": "v1", "title": "A", "url": "u"},
        "steam": {"app_id": 1, "title": "A", "url": "u"},
        "itch": {"id": "dev/a", "title": "A", "url": "u"},
        "animesharing": {"thread_id": 1, "raw_title": "A", "title": "A", "url": "u"},
    }
    assert set(rows) == set(SOURCES)

    def read(now):
        for source, row in rows.items():
            table, key = SOURCE_TABLES[source][0]
            catalog.upsert(table, key, [row], now)

    def dates(built_at):
        rebuild_groups(catalog)
        snapshot = build_snapshot(catalog, str(tmp_path / "out"), built_at)
        db = tmp_path / "check.db"
        with open(snapshot.path, "rb") as packed:
            db.write_bytes(lzma.decompress(packed.read()))
        with closing(sqlite3.connect(db)) as conn:
            return {
                source: conn.execute(
                    f"SELECT first_seen, removed_at FROM {SOURCE_TABLES[source][0][0]}"
                ).fetchall()
                for source in rows
            }

    read(first)
    assert dates(first) == {source: [(first, None)] for source in rows}
    read(again)
    assert dates(again) == {source: [(first, None)] for source in rows}
    # Gone from every source, then back.
    for source in rows:
        assert catalog.mark_removed(source, later, later) == 1
    assert dates(later) == {source: [(first, later)] for source in rows}
    read(STAMP)
    back = dates(STAMP)
    assert back == {source: [(first, None)] for source in rows}
    assert all(seen <= STAMP for ((seen, _),) in back.values())
    catalog.close()
    state.close()


STAMP = "2026-12-18T05:00:00Z"


def _itch_stores(tmp_path):
    """A core with three live itch.io games and one removed game, and staged
    screenshots for them plus an orphan and a stale revision."""
    catalog, state = open_stores(str(tmp_path / "data"))
    rows = [
        {
            "id": f"studio/{name}",
            "title": name.title(),
            "developers": ["Studio"],
            "url": f"https://studio.itch.io/{name}",
            "updated_at": f"2026-12-0{day}T00:00:00Z",
            # The revision staged screenshots bind to (opaque to the join).
            "asset_revision": f"2026-12-0{day}T00:00:00Z",
        }
        for name, day in (("alpha", 1), ("beta", 2), ("gamma", 3), ("gone", 4))
    ]
    catalog.upsert("itch_games", "id", rows, STAMP)
    _ = catalog.conn.execute(
        "UPDATE itch_games SET removed_at = ? WHERE id = 'studio/gone'", (STAMP,)
    )
    catalog.conn.commit()
    shared = "https://img.itch.zone/shared.png"
    state.put_itch_gallery(
        "studio/beta",
        "2026-12-02T00:00:00Z",
        [
            "https://img.itch.zone/b1.png",
            shared,
            "https://img.itch.zone/b1.png",
            "http://img.itch.zone/plain.png",
            "https://evil.example/x.png",
        ],
        STAMP,
    )
    state.put_itch_gallery(
        "studio/alpha",
        "2026-12-01T00:00:00Z",
        [shared, "https://img.itch.zone/a.png"],
        STAMP,
    )
    # The core moved on since this read: the old screenshots must not attach.
    state.put_itch_gallery("studio/gamma", "2026-11-01T00:00:00Z", [shared], STAMP)
    state.put_itch_gallery("studio/gone", "2026-12-04T00:00:00Z", [shared], STAMP)
    state.put_itch_gallery("nobody/orphan", "2026-12-05T00:00:00Z", [shared], STAMP)
    return catalog, state


def test_gallery_joins_current_listings_in_stable_order(tmp_path):
    from catalog_server.packages import gallery_listings

    catalog, state = _itch_stores(tmp_path)
    listings = gallery_listings(catalog, state)
    assert [(item.listing_id, item.revision, item.urls) for item in listings] == [
        (
            "studio/alpha",
            "2026-12-01T00:00:00Z",
            ("https://img.itch.zone/shared.png", "https://img.itch.zone/a.png"),
        ),
        (
            "studio/beta",
            "2026-12-02T00:00:00Z",
            ("https://img.itch.zone/b1.png", "https://img.itch.zone/shared.png"),
        ),
    ]
    catalog.close()
    state.close()


def test_gallery_package_deduplicates_and_keeps_attribution(tmp_path):
    from catalog_server.packages import build_gallery_package, gallery_listings

    catalog, state = _itch_stores(tmp_path)
    listings = gallery_listings(catalog, state)
    package = build_gallery_package(listings, str(tmp_path / "out"))
    assert package is not None
    assert (package.rows, package.assets, package.references) == (2, 3, 4)
    data = open(package.path, "rb").read()
    assert hashlib.sha256(data).hexdigest() == package.sha256
    assert package.name == f"gallery-{package.sha256}.sqlite.xz"
    db = tmp_path / "package.db"
    db.write_bytes(lzma.decompress(data))
    assert len(db.read_bytes()) == package.uncompressed_size
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    assert conn.execute("PRAGMA quick_check").fetchone() == ("ok",)
    assert dict(conn.execute("SELECT key, value FROM meta")) == {
        "package_kind": "gallery",
        "package_format": "1",
    }
    rows = conn.execute(
        "SELECT l.listing_id, l.position, a.provider, a.role, a.url "
        + "FROM gallery_listings l JOIN gallery_assets a USING (asset_id) "
        + "ORDER BY l.listing_id, l.position"
    ).fetchall()
    shared = "https://img.itch.zone/shared.png"
    assert rows == [
        ("studio/alpha", 0, "itch", "screenshot", shared),
        ("studio/alpha", 1, "itch", "screenshot", "https://img.itch.zone/a.png"),
        ("studio/beta", 0, "itch", "screenshot", "https://img.itch.zone/b1.png"),
        ("studio/beta", 1, "itch", "screenshot", shared),
    ]
    conn.close()
    # Same content, same file: a later core can declare these bytes again.
    again = build_gallery_package(listings, str(tmp_path / "again"))
    assert again is not None and again.sha256 == package.sha256
    catalog.close()
    state.close()


def test_core_snapshot_stays_complete_without_packages(tmp_path):
    from core.catalog_discover import build_index

    catalog, state = _itch_stores(tmp_path)
    rebuild_groups(catalog)
    snapshot = build_snapshot(catalog, str(tmp_path / "out"), STAMP)
    raw = lzma.decompress(open(snapshot.path, "rb").read())
    db = tmp_path / "core.db"
    db.write_bytes(raw)
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    # Lookup fields stay in the core; staged references and cursors do not.
    assert not tables & {"itch_gallery", "gallery_assets", "gallery_listings", "kv"}
    assert conn.execute(
        "SELECT id, updated_at FROM itch_games WHERE removed_at IS NULL ORDER BY id"
    ).fetchall() == [
        ("studio/alpha", "2026-12-01T00:00:00Z"),
        ("studio/beta", "2026-12-02T00:00:00Z"),
        ("studio/gamma", "2026-12-03T00:00:00Z"),
    ]
    conn.close()
    assert b"img.itch.zone" not in raw
    # Core-only Discover still indexes every live listing.
    assert build_index(str(db), tmp_path / "index.sqlite").entries == 3
    catalog.close()
    state.close()


def test_store_galleries_join_the_core_revision_and_keep_roles(tmp_path):
    """DLsite samples and Steam artwork reach the package only for a live core
    row with the staged revision, on the provider's image host, with roles."""
    from catalog_server.packages import build_gallery_package, store_gallery_listings
    from catalog_server.store import open_stores

    catalog, state = open_stores(str(tmp_path / "build"))
    catalog.upsert(
        "dlsite_works",
        "product_id",
        [
            {
                "product_id": pid,
                "title": pid,
                "url": f"https://www.dlsite.com/maniax/work/=/product_id/{pid}.html",
            }
            for pid in ("RJ01000001", "RJ01000002")
        ],
        STAMP,
    )
    _ = catalog.set_dlsite_details(
        "RJ01000001", {"description": None}, "2026-12-10T00:00:00Z"
    )
    _ = catalog.set_dlsite_details(
        "RJ01000002", {"description": None}, "2026-12-11T00:00:00Z"
    )
    catalog.upsert(
        "steam_apps",
        "app_id",
        [
            {
                "app_id": 339800,
                "title": "HuniePop",
                "url": "https://store.steampowered.com/app/339800/",
                "asset_revision": "1736461926",
            }
        ],
        STAMP,
    )
    sample = "https://img.dlsite.jp/modpub/images2/work/doujin/RJ01001000/RJ01000001_img_smp1.jpg"
    state.put_provider_gallery(
        "dlsite",
        "RJ01000001",
        "2026-12-10T00:00:00Z",
        [
            ("screenshot", sample),
            ("screenshot", "https://evil.example/x.jpg"),
            ("bogus_role", sample),
        ],
        STAMP,
    )
    # Read at another revision than the core row now has: left out.
    state.put_provider_gallery(
        "dlsite", "RJ01000002", "2026-01-01T00:00:00Z", [("screenshot", sample)], STAMP
    )
    art = "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/339800/header.jpg?t=1736461926"
    mature = "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/339800/ss_340f727959b23f39b0f5156aa6f100ca13675d19.jpg?t=1736461926"
    state.put_provider_gallery(
        "steam",
        "339800",
        "1736461926",
        [("header", art), ("screenshot_mature", mature)],
        STAMP,
    )
    listings = store_gallery_listings(catalog, state)
    assert [(item.provider, item.listing_id, item.assets()) for item in listings] == [
        ("dlsite", "RJ01000001", [("screenshot", sample)]),
        ("steam", "339800", [("header", art), ("screenshot_mature", mature)]),
    ]
    package = build_gallery_package(listings, str(tmp_path / "out"))
    assert package is not None
    db = tmp_path / "package.db"
    db.write_bytes(lzma.decompress(open(package.path, "rb").read()))
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    assert sorted(
        conn.execute("SELECT provider, role FROM gallery_assets").fetchall()
    ) == [
        ("dlsite", "screenshot"),
        ("steam", "header"),
        ("steam", "screenshot_mature"),
    ]
    conn.close()
    catalog.close()
    state.close()

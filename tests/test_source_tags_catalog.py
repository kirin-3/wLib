# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tags from LC, DLsite and VNDB: map reading, the resolve-pass merge, the
F95 paths, the setting and the first pass (multi-source-tags)."""

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from catalog_server.store import CATALOG_SCHEMA
from core import database, game_lookup, lewdcorner_plus
from core.api import Api
from core.catalog import CatalogClient
from core.catalog_format import META_BUILT_AT
from core.library_backup import (
    SUPPORTED_SECTIONS,
    build_library_backup,
    build_sync_backup,
)
from core.sources.resolve import extract_lc_page_values, store_page_values_for_game
from core.sources.service import resolve_games

F95_URL = "https://f95zone.to/threads/100/"
LC_URL = "https://lewdcorner.com/threads/200/"
DLSITE_TAGS = ["netorare", "pure love", "heartwarming"]


def _add_column(conn: sqlite3.Connection, table: str, column: str) -> None:
    names = {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in names:
        conn.execute(
            f"ALTER TABLE {table} ADD COLUMN {column} TEXT NOT NULL DEFAULT '[]'"
        )


def _write_catalog(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.executescript(CATALOG_SCHEMA)
    _add_column(conn, "dlsite_works", "genre_ids")
    _add_column(conn, "vndb_vns", "tag_ids")
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?)",
        (META_BUILT_AT, "2026-11-20T12:00:00Z"),
    )
    conn.executemany(
        "INSERT INTO f95_tag_names (id, name) VALUES (?, ?)",
        [(1, "3dcg"), (2, "big tits"), (3, "male protagonist"), (4, "netorare")],
    )
    conn.execute(
        """
        INSERT INTO f95_threads
            (thread_id, title, creator, version, rating, prefixes, tags, cover_url, url, first_seen, last_seen)
        VALUES (100, 'F95 Title', 'F95 Dev', '1.0', 4.5, '[]', '["3dcg", "sandbox"]',
                'https://f95/cover.jpg', 'https://f95zone.to/threads/100/', '', '')
        """
    )
    conn.execute(
        """
        INSERT INTO lc_threads
            (thread_id, title, creator, version, tier, rating, prefixes, tags, cover_url, url, first_seen, last_seen)
        VALUES (200, 'LC Title', 'LC Dev', '1.0', 'Free', 4.1, '[]', '["sandbox", "big-tits", "story-driven"]',
                'https://lc/cover.jpg', 'https://lewdcorner.com/threads/200/', '', '')
        """
    )
    dlsite_rows = [
        # IDs: a tag row, a keep row and an unlisted ID (the `*` row).
        (
            "RJ01",
            '["001", "002", "999"]',
            '["Cuckoldry (Netorare)", "Pure Love", "Heartwarming"]',
        ),
        # No genre IDs: the English names follow the rows with that name.
        ("RJ02", "[]", '["Cuckoldry (Netorare)", "Outdoor"]'),
        # Only a hint row: an empty list, which is an answer.
        ("RJ03", '["003"]', '["RPG Maker"]'),
        # No IDs and no names: no answer.
        ("RJ04", "[]", None),
    ]
    for product_id, genre_ids, genres_en in dlsite_rows:
        conn.execute(
            """
            INSERT INTO dlsite_works
                (product_id, title, title_en, circle, circle_en, cover_url, url,
                 genre_ids, genres_en, first_seen, last_seen)
            VALUES (?, 'タイトル', 'DLsite Title', 'サークル', 'Circle', '', 'https://www.dlsite.com/x', ?, ?, '', '')
            """,
            (product_id, genre_ids, genres_en),
        )
    conn.execute(
        """
        INSERT INTO vndb_vns
            (vn_id, title, alttitle, developers, cover_url, url, tag_ids, first_seen, last_seen)
        VALUES ('v77', 'VN Title', '原題', '["VN Dev"]', '', 'https://vndb.org/v77',
                '["g133", "g1", "g905"]', '', '')
        """
    )
    conn.execute(
        """
        INSERT INTO ryuu_posts
            (post_id, title, raw_title, developer, version, cover_url, url, first_seen, last_seen)
        VALUES (55, 'Ryuu Title', 'Ryuu Title', 'Ryuu Dev', '1.1', '', 'https://www.ryuugames.com/ryuu/', '', '')
        """
    )
    conn.executemany(
        "INSERT INTO tag_map (site, tag_id, name, action, target) VALUES (?, ?, ?, ?, ?)",
        [
            ("dlsite", "001", "Cuckoldry (Netorare)", "tag", "netorare"),
            ("dlsite", "002", "Pure Love", "keep", "Pure Love"),
            ("dlsite", "003", "RPG Maker", "hint", "engine:RPGM"),
            ("dlsite", "*", "", "keep", ""),
            ("vndb", "g133", "Male Protagonist", "tag", "male protagonist"),
            ("vndb", "g1", "Married Heroine", "keep", "Married Heroine"),
            ("vndb", "*", "", "drop", ""),
        ],
    )
    conn.executemany(
        "INSERT INTO game_groups (src, id, group_key) VALUES (?, ?, ?)",
        [("f95", "100", "grp-1"), ("dlsite", "RJ01", "grp-1")],
    )
    conn.commit()
    return conn


@pytest.fixture
def catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[sqlite3.Connection]:
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    database.init_db()
    database.update_setting("onboarding", "done")
    database.update_setting("sources_resolved_once", "1")
    database.update_setting("source_tags_merged_once", "1")
    database.update_setting("lc_enabled", "1")
    monkeypatch.setattr(
        CatalogClient, "start_background", lambda self, force=False: True
    )
    monkeypatch.setattr(CatalogClient, "installed_sha256", lambda self: "sha-1")
    monkeypatch.setattr(lewdcorner_plus, "start", lambda _trigger, **_kwargs: None)
    conn = _write_catalog(tmp_path / "catalog.db")
    yield conn
    conn.close()


def _game(game_id: int) -> dict[str, object]:
    game = database.get_game(game_id)
    assert game is not None
    return game


def _lists(game_id: int) -> dict[str, list[str]]:
    raw = _game(game_id)["source_tags"]
    return json.loads(str(raw)) if raw else {}


def _f95_game(**fields: object) -> int:
    game_id = database.add_game("F95 Title", "", F95_URL, tags="3dcg, male protagonist")
    assert game_id is not None
    _ = database.update_game(game_id, {"f95_tags": "3dcg, male protagonist", **fields})
    return game_id


# 3.1 The tag map reader


def test_tag_map_reader_with_and_without_the_table(catalog, tmp_path: Path):
    names = game_lookup.catalog_tag_names()
    assert set(names.sites) == {"dlsite", "vndb"}
    assert names.sites["dlsite"].default.action == "keep"
    assert names.sites["vndb"].default.action == "drop"
    assert names.f95_names["bigtits"] == "big tits"
    assert game_lookup.catalog_tag_names() is names  # cached per file

    catalog.execute("DELETE FROM tag_map WHERE site = 'vndb' AND tag_id = '*'")
    catalog.commit()
    assert set(game_lookup.catalog_tag_names().sites) == {"dlsite"}

    catalog.execute("DROP TABLE tag_map")
    catalog.commit()
    without = game_lookup.catalog_tag_names()
    assert without.sites == {}
    assert without.f95_names["bigtits"] == "big tits"
    assert "tags" not in game_lookup.source_catalog_values("dlsite", ["RJ01"])["RJ01"]


# 3.2 Tags in source_catalog_values


def test_dlsite_vndb_and_lc_catalog_tags(catalog):
    dlsite = game_lookup.source_catalog_values(
        "dlsite", ["RJ01", "RJ02", "RJ03", "RJ04"]
    )
    # A tag row, a keep row in lower case, and an unlisted genre by the `*` row.
    assert dlsite["RJ01"]["tags"] == DLSITE_TAGS
    # A work without genre IDs follows the rows with its English names.
    assert dlsite["RJ02"]["tags"] == ["netorare", "outdoor"]
    # IDs that map to nothing give an empty list; no IDs and no names give none.
    assert dlsite["RJ03"]["tags"] == []
    assert "tags" not in dlsite["RJ04"]
    # A VNDB tag row, a keep row, and an unlisted tag that the `*` row drops.
    vndb = game_lookup.source_catalog_values("vndb", ["v77"])
    assert vndb["v77"]["tags"] == ["male protagonist", "married heroine"]
    # An LC slug takes the F95 name with the same key, else spaces for hyphens.
    lc = game_lookup.source_catalog_values("lc", ["200"])
    assert lc["200"]["tags"] == ["sandbox", "big tits", "story driven"]
    assert "tags" not in game_lookup.source_catalog_values("f95", ["100"])["100"]
    assert "tags" not in game_lookup.source_catalog_values("ryuugames", ["55"])["55"]


def test_a_kept_name_with_a_comma_stays_one_tag(catalog):
    catalog.execute(
        "UPDATE dlsite_works SET genre_ids = '[\"500\"]', genres_en = ? WHERE product_id = 'RJ02'",
        ('["Junior / Senior (at work, school, etc)"]',),
    )
    catalog.commit()
    values = game_lookup.source_catalog_values("dlsite", ["RJ02"])["RJ02"]
    assert values["tags"] == ["junior / senior (at work school etc)"]


# 3.3 LC page tags


def test_a_newer_lc_page_read_wins_over_catalog_lc_tags(catalog):
    game_id = database.add_game("LC Title", "", lc_url=LC_URL)
    assert game_id is not None
    _ = resolve_games([game_id])
    assert _lists(game_id)["lc"] == ["sandbox", "big tits", "story driven"]
    page = extract_lc_page_values({"title": "LC Title", "tags": ["Big-Tits", "Ahegao"]})
    assert page["tags"] == ["big tits", "ahegao"]
    assert store_page_values_for_game(
        game_id, "lc", "200", page, read_at="2026-11-25T00:00:00Z"
    )
    _ = resolve_games([game_id])
    assert _lists(game_id)["lc"] == ["big tits", "ahegao"]
    assert _game(game_id)["tags"] == "big tits, ahegao"


# 4.1 The merge in the resolve pass


def test_a_game_on_f95_and_dlsite(catalog):
    game_id = _f95_game()
    result = resolve_games([game_id])
    assert game_id in result.visible_changed_ids
    assert _game(game_id)["tags"] == "3dcg, male protagonist, " + ", ".join(DLSITE_TAGS)
    assert _lists(game_id) == {"dlsite": DLSITE_TAGS}
    assert _game(game_id)["f95_tags"] == "3dcg, male protagonist"
    # The next pass with the same lists changes no tag column.
    columns = ("tags", "source_tags", "user_f95_tags", "f95_tags")
    before = {column: _game(game_id)[column] for column in columns}
    assert game_id not in resolve_games([game_id]).visible_changed_ids
    assert {column: _game(game_id)[column] for column in columns} == before


def test_new_catalog_snapshot_merges_new_vndb_tags(catalog):
    game_id = database.add_game("VN Title", "", tags="mine")
    assert game_id is not None
    database.replace_game_links(
        game_id,
        "user",
        [{"source": "vndb", "id": "v77", "url": "https://vndb.org/v77"}],
    )
    _ = database.update_game(game_id, {"tags_user_edited": 1, "f95_tags": ""})
    _ = resolve_games([game_id])
    assert _game(game_id)["tags"] == "male protagonist, married heroine, mine"
    catalog.execute("UPDATE vndb_vns SET tag_ids = '[\"g133\"]' WHERE vn_id = 'v77'")
    catalog.execute(
        "INSERT INTO tag_map VALUES ('vndb', 'g905', 'Netori', 'keep', 'Netori')"
    )
    catalog.execute(
        "UPDATE vndb_vns SET tag_ids = '[\"g133\", \"g905\"]' WHERE vn_id = 'v77'"
    )
    catalog.commit()
    _ = resolve_games([game_id])
    assert _game(game_id)["tags"] == "male protagonist, netori, mine"


def test_catalog_turned_off_changes_no_tags(catalog):
    game_id = _f95_game()
    _ = resolve_games([game_id])
    tags = _game(game_id)["tags"]
    database.update_setting("catalog_enabled", "0")
    _ = resolve_games([game_id])
    assert _game(game_id)["tags"] == tags
    assert _lists(game_id) == {"dlsite": DLSITE_TAGS}


def test_an_older_catalog_without_the_map_gives_no_dlsite_tags(catalog):
    catalog.execute("DROP TABLE tag_map")
    catalog.commit()
    game_id = _f95_game()
    _ = resolve_games([game_id])
    assert _game(game_id)["tags"] == "3dcg, male protagonist"
    assert _game(game_id)["source_tags"] is None


def test_ignored_source_takes_its_tags_and_undo_restores_them(catalog, monkeypatch):
    game_id = _f95_game()
    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
    assert api.source_resolver.wait_idle()
    _ = api.source_resolver.resolve_now([game_id])
    before = _game(game_id)
    assert "netorare" in str(before["tags"])

    res = api.set_game_source_ignored(game_id, "dlsite", "RJ01", True)
    assert res["success"] is True and res["changed"] is True
    after = _game(game_id)
    assert after["tags"] == "3dcg, male protagonist"
    assert _lists(game_id) == {"dlsite": []}

    # One Undo puts the ignore, the tags and the lists back.
    assert api.update_game(game_id, res["previous"])["success"] is True
    restored = _game(game_id)
    assert database.normalize_ignored_sources(restored["ignored_sources"]) == []
    assert restored["tags"] == before["tags"]
    assert restored["source_tags"] == before["source_tags"]
    assert restored["user_f95_tags"] == before["user_f95_tags"]


def test_lc_turned_off_for_the_game_takes_its_tags(catalog):
    game_id = database.add_game("Both", "", F95_URL, lc_url=LC_URL, tags="3dcg")
    assert game_id is not None
    _ = database.update_game(game_id, {"f95_tags": "3dcg"})
    _ = resolve_games([game_id])
    assert _game(game_id)["tags"] == (
        "3dcg, sandbox, big tits, story driven, " + ", ".join(DLSITE_TAGS)
    )
    _ = database.update_game(game_id, {"lc_mode": "off"})
    database.update_setting("catalog_enabled", "0")  # LC leaves also without a catalog
    _ = resolve_games([game_id])
    assert _game(game_id)["tags"] == "3dcg, " + ", ".join(DLSITE_TAGS)
    assert _lists(game_id) == {"lc": [], "dlsite": DLSITE_TAGS}


def test_a_ryuugames_source_adds_no_tags(catalog):
    game_id = database.add_game("Ryuu Title", "", tags="mine")
    assert game_id is not None
    database.replace_game_links(
        game_id,
        "user",
        [{"source": "ryuugames", "id": "55", "url": "https://www.ryuugames.com/ryuu/"}],
    )
    _ = resolve_games([game_id])
    assert _game(game_id)["tags"] == "mine"
    assert _game(game_id)["source_tags"] is None


# 5. F95 paths


def test_f95_refresh_keeps_dlsite_tags_as_source_tags(catalog, monkeypatch):
    game_id = _f95_game()
    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
    assert api.source_resolver.wait_idle()
    _ = api.source_resolver.resolve_now([game_id])
    _ = api._refresh_f95_info_for_url(F95_URL, {"tags": "3dcg, sandbox"})  # pyright: ignore[reportPrivateUsage]
    game = _game(game_id)
    assert game["tags"] == "3dcg, sandbox, " + ", ".join(DLSITE_TAGS)
    assert (game["f95_tags"], game["user_f95_tags"]) == ("3dcg, sandbox", "")


def test_catalog_f95_fill_puts_f95_tags_before_source_tags(catalog, monkeypatch):
    game_id = database.add_game("F95 Title", "", F95_URL)
    assert game_id is not None
    _ = database.update_game(
        game_id, {"tags": "moe", "source_tags": '{"dlsite": ["moe"]}'}
    )
    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
    assert api.source_resolver.wait_idle()
    assert api._fill_missing_f95_from_catalog([game_id]) == [game_id]  # pyright: ignore[reportPrivateUsage]
    game = _game(game_id)
    assert (game["tags"], game["f95_tags"]) == ("3dcg, sandbox, moe", "3dcg, sandbox")


def test_add_game_tags_keeps_source_tags_out_of_the_f95_baseline(catalog):
    game_id = database.add_game("Listed", "", F95_URL, tags="mine, moe")
    assert game_id is not None
    _ = database.update_game(game_id, {"source_tags": '{"dlsite": ["moe"]}'})
    with database.get_connection() as conn:
        assert database.add_game_tags(conn.cursor(), game_id, ["Watched on F95"])
        conn.commit()
    game = _game(game_id)
    assert (game["tags"], game["f95_tags"]) == ("mine, moe, Watched on F95", "mine")


# 6. LC tags leave the fill


def test_f95_and_lc_tags_join(catalog, monkeypatch):
    game_id = database.add_game("Both", "", F95_URL, lc_url=LC_URL)
    assert game_id is not None
    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
    assert api.source_resolver.wait_idle()
    catalog.execute("DELETE FROM game_groups")
    catalog.commit()
    _ = api._fill_missing_f95_from_catalog([game_id])  # pyright: ignore[reportPrivateUsage]
    _ = api._fill_thread_details_from_catalog([game_id])  # pyright: ignore[reportPrivateUsage]
    _ = api.source_resolver.resolve_now([game_id])
    assert _game(game_id)["tags"] == "3dcg, sandbox, big tits, story driven"
    # The Add Game dialog prefill still shows the LC tags.
    assert "big-tits" in str(game_lookup.lc_thread_entries(["200"])["200"]["tags"])


# 7.1 The setting


def test_turn_the_switch_off_and_on_again(catalog, monkeypatch):
    game_id = _f95_game()
    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
    assert api.source_resolver.wait_idle()
    _ = api.source_resolver.resolve_now([game_id])
    assert api.get_settings()["source_tags_enabled"] is True

    assert api.save_settings({"source_tags_enabled": False})["success"] is True
    assert api.source_resolver.wait_idle()
    assert database.get_setting("source_tags_enabled") == "false"
    assert api.get_settings()["source_tags_enabled"] is False
    assert _game(game_id)["tags"] == "3dcg, male protagonist"

    assert api.save_settings({"source_tags_enabled": True})["success"] is True
    assert api.source_resolver.wait_idle()
    assert _game(game_id)["tags"] == "3dcg, male protagonist, " + ", ".join(DLSITE_TAGS)


# 7.3 The first pass


def test_first_start_merges_every_game_once(catalog, monkeypatch):
    database.update_setting("source_tags_merged_once", "")
    game_id = _f95_game()
    api = Api()
    assert api.source_resolver.wait_idle()
    assert _game(game_id)["tags"] == "3dcg, male protagonist, " + ", ".join(DLSITE_TAGS)
    assert database.get_setting("source_tags_merged_once") == "1"
    for payload in (
        build_library_backup({"sections": list(SUPPORTED_SECTIONS)}),
        build_sync_backup("2026-11-29T00:00:00Z", "dev"),
    ):
        assert "source_tags_merged_once" not in json.dumps(payload)


def test_first_pass_waits_for_the_first_catalog_install(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    database.init_db()
    database.update_setting("onboarding", "done")
    monkeypatch.setattr(
        CatalogClient, "start_background", lambda self, force=False: True
    )
    monkeypatch.setattr(CatalogClient, "installed_sha256", lambda self: "sha-1")
    monkeypatch.setattr(lewdcorner_plus, "start", lambda _trigger, **_kwargs: None)
    game_id = _f95_game()
    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
    assert api.source_resolver.wait_idle()
    assert database.get_setting("source_tags_merged_once") in (None, "")

    _write_catalog(tmp_path / "catalog.db").close()
    monkeypatch.setattr(api, "_fill_lc_threads_from_catalog", lambda *_a, **_kw: 0)
    monkeypatch.setattr(api, "_fill_thread_details_from_catalog", lambda *_a, **_kw: 0)
    api._on_catalog_installed()  # pyright: ignore[reportPrivateUsage]
    assert api.source_resolver.wait_idle()
    assert database.get_setting("source_tags_merged_once") == "1"
    assert _game(game_id)["tags"] == "3dcg, male protagonist, " + ", ".join(DLSITE_TAGS)

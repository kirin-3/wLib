# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
import sqlite3

import pytest

from catalog_server.store import CATALOG_SCHEMA
from core import database
from core.game_lookup import f95_thread_cover, resolve_page


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()
    conn = sqlite3.connect(tmp_path / "catalog.db")
    conn.executescript(CATALOG_SCHEMA)
    conn.execute(
        "INSERT INTO dlsite_works (product_id,title,circle,genres,url,first_seen,last_seen) VALUES ('RJ123','Work','Circle','[\"RPG\"]','https://www.dlsite.com/maniax/work/=/product_id/RJ123.html','','')"
    )
    conn.execute(
        "INSERT INTO vndb_vns (vn_id,title,developers,tags,url,first_seen,last_seen) VALUES ('v1','Novel','[\"Developer\"]','[\"Fantasy\"]','https://vndb.org/v1','','')"
    )
    conn.execute(
        "INSERT INTO ryuu_posts (post_id,title,raw_title,version,rj_codes,url,first_seen,last_seen) VALUES (42,'Post','Post','1.2','[\"RJ123\"]','https://www.ryuugames.com/post/','','')"
    )
    conn.executemany(
        "INSERT INTO links VALUES (?,?,?,?,?)",
        [
            ("vndb", "v1", "dlsite", "RJ123", "vndb"),
            ("vndb", "v1", "steam", "321", "vndb"),
        ],
    )
    conn.commit()
    yield conn
    conn.close()


def test_vndb_one_hop_matches_dlsite_and_metadata(catalog):
    game_id = database.add_game("Different title", "")
    database.replace_game_links(
        game_id,
        "page",
        [{"url": "https://www.dlsite.com/maniax/work/=/product_id/RJ123.html"}],
    )
    result = resolve_page("https://vndb.org/v1")
    assert result["matches"] == [game_id]
    assert result["catalog_entry"]["developer"] == "Developer"
    assert result["catalog_entry"]["tags"] == "Fantasy"
    assert {link["id"] for link in result["ids"]} == {"v1", "RJ123", "321"}
    # RJ123 -> v1 -> Steam must not make a second hop.
    assert {
        link["id"]
        for link in resolve_page(
            "https://www.dlsite.com/maniax/work/=/product_id/RJ123.html"
        )["ids"]
    } == {"v1", "RJ123"}


def test_ryuu_permalink_and_page_post_id_match_rj_codes(catalog):
    game_id = database.add_game("Work", "")
    database.replace_game_links(
        game_id,
        "page",
        [{"url": "https://www.dlsite.com/maniax/work/=/product_id/RJ123.html"}],
    )
    assert resolve_page("https://www.ryuugames.com/post/")["matches"] == [game_id]
    result = resolve_page("https://www.ryuugames.com/changed-slug/", ["ryuugames:42"])
    assert result["matches"] == [game_id]
    assert result["catalog_entry"]["version"] == "1.2"


def test_off_missing_catalog_and_no_title_matching(catalog, tmp_path):
    database.add_game("Novel", "")
    assert resolve_page("https://vndb.org/v1")["matches"] == []
    database.update_setting("catalog_enabled", "0")
    assert [link["id"] for link in resolve_page("https://vndb.org/v1")["ids"]] == ["v1"]
    assert resolve_page("https://vndb.org/v1")["catalog_entry"] == {}
    database.update_setting("catalog_enabled", "1")
    catalog.close()  # Windows cannot delete a file that is still open.
    (tmp_path / "catalog.db").unlink()
    assert resolve_page("https://vndb.org/v1")["matches"] == []
    assert not (tmp_path / "catalog.db").exists()


def test_ambiguous_and_f95_priority_never_changes_games(catalog):
    for title in ("One", "Two"):
        game_id = database.add_game(title, "")
        database.replace_game_links(game_id, "page", [{"url": "https://vndb.org/v1"}])
    before = database.get_all_games()
    assert len(resolve_page("https://vndb.org/v1")["matches"]) == 2
    assert database.get_all_games() == before
    f95 = database.add_game("Thread", "", "https://f95zone.to/threads/123/")
    assert resolve_page("https://f95zone.to/threads/123/", ["vndb:v1"])["matches"] == [
        f95
    ]


@pytest.mark.parametrize(
    "source,identity,url",
    [
        ("itch", "creator/game", "https://creator.itch.io/game"),
        ("fanza", "d_123", "https://www.dmm.co.jp/dc/doujin/-/detail/=/cid=d_123/"),
    ],
)
def test_f95_page_ids_match_other_supported_work_sites(catalog, source, identity, url):
    game_id = database.add_game("Work", "")
    database.replace_game_links(game_id, "page", [{"url": url}])
    assert resolve_page("https://f95zone.to/threads/123/", [f"{source}:{identity}"])[
        "matches"
    ] == [game_id]


def test_shared_itch_link_matches_store_page_but_not_a_different_f95_thread(catalog):
    f95 = "https://f95zone.to/threads/"
    itch = "https://dev.itch.io/game-a"
    game_id = database.add_game("First", "", f95 + "100/")
    database.replace_game_links(game_id, "f95_post", [{"url": itch}])

    assert resolve_page(f95 + "200/", ["itch:dev/game-a"])["matches"] == []
    assert resolve_page(itch)["matches"] == [game_id]


def test_removed_catalog_rows_do_not_expand_stale_links(catalog):
    game_id = database.add_game("Steam work", "")
    database.replace_game_links(
        game_id,
        "page",
        [{"url": "https://store.steampowered.com/app/999/"}],
    )
    catalog.execute(
        "INSERT INTO links VALUES ('dlsite', 'RJ123', 'steam', '999', 'dlsite')"
    )
    catalog.execute(
        "UPDATE dlsite_works SET removed_at = '2026-10-27T00:00:00Z' "
        "WHERE product_id = 'RJ123'"
    )
    catalog.commit()

    result = resolve_page("https://www.dlsite.com/maniax/work/=/product_id/RJ123.html")
    # The live page keeps its own identity, but the removed row's stale
    # catalog link must not report a different library game as a match.
    assert [(link["source"], link["id"]) for link in result["ids"]] == [
        ("dlsite", "RJ123")
    ]
    assert result["catalog_entry"] == {}
    assert result["matches"] == []


def test_ryuu_store_code_is_never_a_version(catalog):
    catalog.execute(
        "INSERT INTO ryuu_posts (post_id,title,raw_title,version,url,first_seen,last_seen) VALUES (43,'Work','Work (VJ01002857)','VJ01002857','https://www.ryuugames.com/work/','','')"
    )
    catalog.commit()
    result = resolve_page("https://www.ryuugames.com/?p=43")
    assert result["catalog_entry"]["title"] == "Work"
    assert result["catalog_entry"]["version"] == ""


def test_f95_thread_cover_reads_catalog(catalog):
    catalog.executemany(
        "INSERT INTO f95_threads (thread_id,title,cover_url,url,first_seen,last_seen) VALUES (?,?,?,?,'','')",
        [
            (
                7,
                "Game",
                "https://preview.f95zone.to/2026/01/cover.png",
                "https://f95zone.to/threads/7/",
            ),
            (8, "No cover", None, "https://f95zone.to/threads/8/"),
        ],
    )
    catalog.commit()
    assert f95_thread_cover("7") == "https://preview.f95zone.to/2026/01/cover.png"
    assert f95_thread_cover("8") == ""
    assert f95_thread_cover("9") == ""
    assert f95_thread_cover("") == ""
    database.update_setting("catalog_enabled", "0")
    assert f95_thread_cover("7") == ""


def test_f95_thread_cover_without_database(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    assert f95_thread_cover("7") == ""


def test_catalog_screenshots_and_mapping(catalog, tmp_path):
    from core.game_lookup import f95_thread_screenshots, screenshot_urls

    catalog.execute(
        "INSERT INTO f95_threads (thread_id,title,url,first_seen,last_seen,screens) VALUES (123,'A','u','','',?)",
        ('["https://preview.f95zone.to/a", "http://bad", 1]',),
    )
    catalog.commit()
    assert f95_thread_screenshots("123") == ["https://preview.f95zone.to/a"]
    assert f95_thread_screenshots("124") is None
    catalog.execute("UPDATE f95_threads SET screens = 'invalid'")
    catalog.commit()
    assert f95_thread_screenshots("123") == []
    catalog.execute("UPDATE f95_threads SET screens = NULL")
    catalog.commit()
    assert f95_thread_screenshots("123") == []
    database.update_setting("catalog_enabled", "0")
    assert f95_thread_screenshots("123") is None
    database.update_setting("catalog_enabled", "1")
    assert screenshot_urls("https://preview.f95zone.to/a") == {
        "thumb": "https://preview.f95zone.to/a",
        "full": "https://attachments.f95zone.to/a",
    }
    assert (
        screenshot_urls("https://attachments.f95zone.to/a")["thumb"]
        == "https://preview.f95zone.to/a"
    )
    for url in ("https://i.imgur.com/a", "http://[bad"):
        assert screenshot_urls(url) == {"thumb": url, "full": url}
    catalog.execute("ALTER TABLE f95_threads DROP COLUMN screens")
    assert f95_thread_screenshots("123") is None


def test_f95_thread_ratings_reads_built_at_and_chunks(catalog, tmp_path):
    from core.game_lookup import f95_thread_ratings

    catalog.execute(
        "INSERT INTO meta (key, value) VALUES ('built_at', '2026-11-01T12:00:00Z')"
    )
    rows = [
        (
            thread_id,
            f"T{thread_id}",
            4.0 + (thread_id % 10) / 10,
            f"https://f95zone.to/threads/{thread_id}/",
        )
        for thread_id in range(1, 1201)
    ]
    catalog.executemany(
        "INSERT INTO f95_threads (thread_id, title, rating, url, first_seen, last_seen) VALUES (?,?,?,?,'','')",
        rows,
    )
    catalog.execute(
        "INSERT INTO f95_threads (thread_id, title, rating, url, first_seen, last_seen) VALUES (5000,'None',NULL,'u','','')"
    )
    catalog.commit()

    built_at, ratings = f95_thread_ratings([*range(1, 1201), 5000, 9999])
    assert built_at == "2026-11-01T12:00:00Z"
    assert len(ratings) == 1200
    assert ratings[3][0] == pytest.approx(4.3)
    assert ratings[3][1] is None
    assert 5000 not in ratings and 9999 not in ratings

    # Catalog with f95_thread_details.rating_count returns positive counts for ok rows.
    catalog.executemany(
        "INSERT INTO f95_thread_details (thread_id, fetched_at, status, rating_count) VALUES (?, 'x', ?, ?)",
        [
            (1, "ok", 85),
            (2, "ok", 0),
            (3, "ok", None),
            (4, "missing", 99),
        ],
    )
    catalog.commit()
    _, with_counts = f95_thread_ratings([1, 2, 3, 4, 5])
    assert with_counts[1] == (pytest.approx(4.1), 85)
    assert with_counts[2] == (pytest.approx(4.2), None)
    assert with_counts[3] == (pytest.approx(4.3), None)
    assert with_counts[4] == (pytest.approx(4.4), None)
    assert with_counts[5] == (pytest.approx(4.5), None)

    # An older catalog snapshot without rating_count returns None counts.
    catalog.execute("ALTER TABLE f95_thread_details DROP COLUMN rating_count")
    catalog.commit()
    _, old_catalog_ratings = f95_thread_ratings([1, 2])
    assert old_catalog_ratings[1] == (pytest.approx(4.1), None)
    assert old_catalog_ratings[2] == (pytest.approx(4.2), None)

    database.update_setting("catalog_enabled", "0")
    assert f95_thread_ratings([3]) == ("", {})
    database.update_setting("catalog_enabled", "1")
    catalog.close()
    (tmp_path / "catalog.db").unlink()
    assert f95_thread_ratings([3]) == ("", {})
    assert not (tmp_path / "catalog.db").exists()


@pytest.fixture
def lc_catalog(catalog):
    catalog.executemany(
        "INSERT INTO f95_threads(thread_id,title,url,first_seen,last_seen) VALUES (?, 'F95', '', '', '')",
        [(101,), (102,), (103,)],
    )
    catalog.executemany(
        "INSERT INTO lc_threads(thread_id,title,creator,version,tier,prefixes,tags,cover_url,rating,url,first_seen,last_seen) "
        "VALUES (?, ?, 'Creator', '1.1', ?, '[1,2,3]', '[\"Tag\"]', 'https://example.org/cover.webp', ?, '', '', '')",
        [
            (21, "Free game", "Free", 0),
            (22, "Plus game", "Premium", 4.1),
            (23, "Atlas game", "Free", 3.8),
        ],
    )
    catalog.executemany(
        "INSERT INTO lc_prefix_names VALUES (?,?)",
        [(1, "DAZ"), (2, "Ren'Py"), (3, "Completed")],
    )
    catalog.execute(
        "INSERT INTO lc_thread_details(thread_id,fetched_at,status,overview,language,external_ids,origin) "
        """VALUES (23,'today','ok','Atlas overview','English','{"steam":[{"id":"987"}]}','import')"""
    )
    catalog.executemany(
        "INSERT INTO links VALUES (?,?,?,?,?)",
        [
            ("lc", "21", "f95", "101", "title"),
            ("f95", "102", "lc", "22", "title"),
            ("lc", "23", "f95", "103", "import"),
        ],
    )
    catalog.commit()
    return catalog


def test_lc_partner_cardinality_and_availability(lc_catalog, tmp_path):
    from core.game_lookup import f95_for_lc, lc_for_f95

    assert lc_for_f95("101") == ("21", "Free")
    assert lc_for_f95("102") == ("22", "Premium")
    assert f95_for_lc("22") == "102"
    assert f95_for_lc("23") is None
    lc_catalog.execute("INSERT INTO links VALUES ('lc','21','f95','102','title')")
    lc_catalog.commit()
    assert lc_for_f95("101") is None
    assert lc_for_f95("102") is None
    assert f95_for_lc("22") is None
    lc_catalog.execute(
        "DELETE FROM links WHERE src_a='lc' AND id_a='21' AND id_b='102'"
    )
    lc_catalog.execute(
        "UPDATE lc_threads SET removed_at = 'yesterday' WHERE thread_id = 21"
    )
    lc_catalog.execute(
        "UPDATE f95_threads SET removed_at = 'yesterday' WHERE thread_id = 102"
    )
    lc_catalog.commit()
    assert lc_for_f95("101") is None
    assert f95_for_lc("22") is None
    database.update_setting("catalog_enabled", "0")
    assert f95_for_lc("22") is None
    database.update_setting("catalog_enabled", "1")
    lc_catalog.close()
    (tmp_path / "catalog.db").unlink()
    assert lc_for_f95("101") is None


def test_lc_metadata_and_matching(lc_catalog):
    from core.game_lookup import lc_thread_entries

    result = lc_thread_entries(["21", "22", "23"])
    assert result["21"]["engine"] == "Ren'Py"
    assert result["21"]["thread_completed"] is True
    assert result["21"]["rating"] == ""
    assert result["22"]["rating"] == 4.1
    assert result["22"]["coverImage"] == "https://example.org/cover.webp"
    assert result["23"]["overview"] == "Atlas overview"
    assert result["23"]["language"] == "English"
    assert result["23"]["links"] == [
        {
            "source": "steam",
            "id": "987",
            "url": "https://store.steampowered.com/app/987/",
        }
    ]

    lc_url = "https://lewdcorner.com/threads/21/"
    f95_game = database.add_game("F95 game", "", "https://f95zone.to/threads/101/")
    by_partner = resolve_page(lc_url)
    assert by_partner["matches"] == [f95_game]
    assert by_partner["attach_lc_available"]
    exact = database.add_game("Exact thread", "", lc_url=lc_url, lc_mode="off")
    by_thread = resolve_page(lc_url)
    assert by_thread["matches"] == [exact]
    assert not by_thread["attach_lc_available"]
    assert exact is not None
    database.replace_game_links(
        exact, "user", [{"url": "https://store.steampowered.com/app/987/"}]
    )
    by_store = resolve_page("https://lewdcorner.com/threads/23/")
    assert by_store["matches"] == []
    assert not by_store["attach_lc_available"]


def test_lc_page_checks_the_partners_f95_thread_when_matching_store_links(lc_catalog):
    game_id = database.add_game("Other", "", "https://f95zone.to/threads/200/")
    database.replace_game_links(
        game_id, "page", [{"url": "https://store.steampowered.com/app/987/"}]
    )

    result = resolve_page("https://lewdcorner.com/threads/21/", ["steam:987"])
    assert result["matches"] == []


def test_lc_thread_tiers_match_the_full_entries(lc_catalog):
    from core.game_lookup import lc_thread_entries, lc_thread_tiers

    ids = ["21", "22", "23", "999", "bad"]
    tiers = lc_thread_tiers(ids)
    assert tiers["21"] == "Free" and tiers["22"] == "Premium"
    assert tiers == {
        key: entry["tier"]
        for key, entry in lc_thread_entries(ids).items()
        if entry["tier"]
    }
    database.update_setting("catalog_enabled", "0")
    assert lc_thread_tiers(ids) == {}


def test_lc_prefill(lc_catalog):
    from core.game_lookup import lookup_lc_partner

    f95 = "https://f95zone.to/threads/101/"
    lc = "https://lewdcorner.com/threads/21/"
    premium_f95 = "https://f95zone.to/threads/102/"
    assert lookup_lc_partner(lc) == {"f95_url": f95}
    assert lookup_lc_partner(f95) == {}
    database.update_setting("lc_enabled", "1")
    assert lookup_lc_partner(f95) == {"lc_url": lc}
    assert lookup_lc_partner(premium_f95) == {}
    database.update_setting("lc_plus_mode", "yes")
    assert lookup_lc_partner(premium_f95) == {
        "lc_url": "https://lewdcorner.com/threads/22/"
    }
    database.add_game("F95", "", f95)
    database.add_game("LC", "", lc_url=lc)
    assert lookup_lc_partner(lc) == lookup_lc_partner(f95) == {}
    database.update_setting("catalog_enabled", "0")
    assert lookup_lc_partner(premium_f95) == {}


def test_lc_partners_are_offered_and_saved_only_on_request(lc_catalog, monkeypatch):
    from core.api import Api

    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
    free = database.add_game("Free", "", "https://f95zone.to/threads/101/")
    plus = database.add_game("Plus", "", "https://f95zone.to/threads/102/")
    existing = database.add_game(
        "Existing",
        "",
        "https://f95zone.to/threads/103/",
        lc_url="https://lewdcorner.com/threads/99/",
    )
    claimed = database.add_game(
        "Claimed", "", lc_url="https://lewdcorner.com/threads/21/"
    )

    def lc_row(game_id):
        sources = api.get_game_sources(game_id)["sources"]
        return next((row for row in sources if row["site"] == "lc"), None)

    assert lc_row(free) is None  # "Use LewdCorner" is off
    database.update_setting("lc_enabled", "1")
    # A preference change or catalog install writes no thread.
    api._apply_lc_setting_change(turned_on=True)
    assert database.get_game(free)["lc_url"] == ""

    # Claimed by another game: shown, but no attachment is offered.
    row = lc_row(free)
    assert row is not None and row["origin"] == "group" and row["external_id"] == "21"
    assert row["attachable"] is False
    assert api.attach_game_source(free, "lc", "21")["error_code"] == "conflict"
    database.delete_game(claimed)
    assert lc_row(free)["attachable"] is True

    # Premium without LC Plus: no suggestion. An existing pair stays.
    assert lc_row(plus) is None
    assert lc_row(existing)["origin"] == "own"
    assert database.get_game(existing)["lc_url"].endswith("/99/")

    # Saved only on request; another site's partner cannot be saved.
    assert api.attach_game_source(free, "lc", "22")["error_code"] == "not_eligible"
    assert api.attach_game_source(free, "lc", "21")["success"] is True
    assert database.get_game(free)["lc_url"].endswith("/21/")
    assert lc_row(free)["origin"] == "own"

    # A cleared thread is not suggested again; Plus offers the Premium one.
    database.update_game(free, {"lc_url": ""})
    assert database.get_game(free)["lc_dismissed"] == "21"
    assert lc_row(free) is None
    database.update_setting("lc_plus_mode", "yes")
    premium = lc_row(plus)
    assert premium is not None and premium["external_id"] == "22"
    assert premium["attachable"] is True
    assert database.get_game(plus)["lc_url"] == ""


def test_lc_catalog_fill_keeps_f95_and_edits(lc_catalog, monkeypatch):
    from core.api import Api

    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
    sha = ["first"]
    monkeypatch.setattr(api.catalog, "installed_sha256", lambda: sha[0])
    database.update_setting("lc_enabled", "1")
    lc_catalog.execute(
        "UPDATE f95_threads SET tags = '[\"F95 tag\"]' WHERE thread_id = 101"
    )
    lc_catalog.commit()
    both = database.add_game(
        "My library title",
        "",
        "https://f95zone.to/threads/101/",
        lc_url="https://lewdcorner.com/threads/21/",
    )
    lc_only = database.add_game(
        "LC only", "", lc_url="https://lewdcorner.com/threads/23/"
    )
    off = database.add_game(
        "Off", "", lc_url="https://lewdcorner.com/threads/22/", lc_mode="off"
    )

    assert api._fill_thread_details_from_catalog() == 2
    _ = api.source_resolver.resolve_now()
    # LC tags join the tags in the resolve pass (multi-source-tags); the
    # F95 tags come from the F95 paths, not from the LC fill.
    assert database.get_game(both)["tags"] == "tag"
    assert database.get_game(both)["title"] == "My library title"
    assert database.get_game(lc_only)["overview"] == "Atlas overview"
    assert database.get_game(lc_only)["thread_completed"] == 1
    assert database.get_game(lc_only)["engine"] == "Ren'Py"
    assert database.get_game_links(lc_only) == []
    assert database.get_game(off)["tags"] == ""
    database.update_game(lc_only, {"overview": "My own text"})
    lc_catalog.execute(
        "UPDATE lc_thread_details SET overview = 'New overview', language = 'French'"
    )
    lc_catalog.commit()
    sha[0] = "second"
    _ = api._fill_thread_details_from_catalog()
    _ = api.source_resolver.resolve_now()
    assert database.get_game(lc_only)["overview"] == "My own text"
    assert database.get_game(lc_only)["language"] == "French"


def test_add_lc_game_uses_catalog_and_attaches(lc_catalog, monkeypatch):
    from core.api import Api

    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
    monkeypatch.setattr(api.cover_cache, "wake", lambda: None)
    atlas_url = "https://www.lewdcorner.com/threads/atlas.23/post-2"
    result = api.add_game(exe_path="", lc_url=atlas_url)
    assert result["success"]
    assert not result["metadata_pending"]
    game = database.get_game(result["id"])
    assert game["title"] == "Atlas game"
    assert game["developer"] == "Creator"
    assert game["overview"] == "Atlas overview"
    assert game["version"] == "1.1"
    assert game["thread_completed"] == 1
    assert (
        api.add_game("Duplicate", "", lc_url=atlas_url)["error_code"] == "duplicate_url"
    )

    partner = database.add_game("Existing", "", "https://f95zone.to/threads/101/")
    result = api.add_game("Page name", "", lc_url="https://lewdcorner.com/threads/21/")
    assert result["attached_lc"]
    assert result["id"] == partner
    assert database.get_game(partner)["title"] == "Existing"
    assert database.get_game(partner)["lc_url"].endswith("/21/")


def test_lc_settings_trigger_catalog_fill(lc_catalog, monkeypatch):
    from core.api import Api

    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
    monkeypatch.setattr(
        "core.api_mixins.settings.threading.Thread",
        lambda target, kwargs=None, **_kw: type(
            "ImmediateThread",
            (),
            {"start": staticmethod(lambda: target(**(kwargs or {})))},
        )(),
    )
    monkeypatch.setattr(api.catalog, "installed_sha256", lambda: "installed")
    refreshes: list[bool] = []
    real_refresh = database.refresh_latest_versions
    monkeypatch.setattr(
        database,
        "refresh_latest_versions",
        lambda: refreshes.append(True) or real_refresh(),
    )
    free = database.add_game("Free", "", "https://f95zone.to/threads/101/")
    premium = database.add_game("Premium", "", "https://f95zone.to/threads/102/")
    # A game already linked to an LC thread can get its catalog details.
    both = database.add_game(
        "Both",
        "",
        "https://f95zone.to/threads/103/",
        lc_url="https://lewdcorner.com/threads/23/",
    )
    assert api._fill_thread_details_from_catalog() == 1
    api.source_resolver.resolve_now([both])
    assert database.get_game(both)["overview"] == "Atlas overview"
    assert api.save_settings({"lc_enabled": True})["success"]
    assert api.source_resolver.wait_idle()
    assert api.get_settings()["lc_enabled"] is True
    # The catalog partner is offered, never written by the setting change.
    assert database.get_game(free)["lc_url"] == ""
    assert _lc_offer(api, free) == "21"
    # The same change fills LC data now, not at the next catalog install.
    assert database.get_game(both)["overview"] == "Atlas overview"
    assert database.get_game(premium)["lc_url"] == ""
    assert api.save_settings({"lc_plus": True})["success"]
    assert api.get_settings()["lc_plus"] is True
    assert database.get_game(premium)["lc_url"] == ""
    assert _lc_offer(api, premium) == "22"
    # Turning discovery off does not recompute the newest version.
    refreshes.clear()
    assert api.save_settings({"lc_enabled": False})["success"]
    assert refreshes == []
    assert api.save_settings({"lc_enabled": False})["success"]
    assert refreshes == []


def test_version_lookups_distinguish_live_catalog_rows(lc_catalog):
    from core import lewdcorner
    from core.game_lookup import f95_thread_entries, lc_thread_entries

    lc_catalog.execute("UPDATE lc_threads SET origin = 'import' WHERE thread_id = 23")
    lc_catalog.execute("UPDATE lc_threads SET ts = 123 WHERE thread_id = 21")
    lc_catalog.execute(
        "UPDATE f95_threads SET version = '1.2', ts = 456 WHERE thread_id = 101"
    )
    lc_catalog.commit()
    entries = lc_thread_entries(["21", "22", "23"])
    assert (entries["21"]["version"], entries["21"]["ts"], entries["21"]["tier"]) == (
        "1.1",
        123,
        "Free",
    )
    assert entries["21"]["thread_completed"] is True
    assert lewdcorner.usable_catalog_entry(entries["21"])
    # A Plus row the builder listed is usable while it has a version.
    assert entries["22"]["tier"] == "Premium"
    assert lewdcorner.usable_catalog_entry(entries["22"])
    assert not lewdcorner.usable_catalog_entry({**entries["22"], "version": ""})
    assert entries["23"]["origin"] == "import"
    assert not lewdcorner.usable_catalog_entry(entries["23"])
    f95 = f95_thread_entries(["101"])["101"]
    assert (f95["version"], f95["ts"]) == ("1.2", 456)


@pytest.fixture
def state_catalog(lc_catalog):
    lc_catalog.executemany(
        "INSERT INTO f95_prefix_names VALUES (?,?,?)",
        [
            (7, "Ren'Py", "Engine"),
            (18, "Completed", "Status"),
            (20, "Onhold", "Status"),
            (22, "Abandoned", "Status"),
        ],
    )
    lc_catalog.executemany(
        "UPDATE f95_threads SET prefixes = ? WHERE thread_id = ?",
        [("[7]", 101), ("[7, 22]", 102), ("[999]", 103)],
    )
    lc_catalog.executemany(
        "INSERT INTO lc_prefix_names VALUES (?,?)",
        [
            (15, "On Hold"),
            (17, "Abandoned"),
            (22, "Other"),
            (29, "Other"),
            (9, "Ren'Py"),
        ],
    )
    lc_catalog.executemany(
        "UPDATE lc_threads SET prefixes = ? WHERE thread_id = ?",
        [("[17, 2]", 21), ("[15]", 22), ("[]", 23)],
    )
    lc_catalog.executemany(
        "INSERT INTO lc_threads(thread_id,title,creator,version,tier,prefixes,tags,url,first_seen,last_seen) "
        "VALUES (?, 'Render', 'Creator', '1.0', 'Free', ?, '[]', '', '', '')",
        [(13588, "[29]"), (623, "[29, 9]"), (624, "[22]")],
    )
    lc_catalog.commit()
    return lc_catalog


def test_catalog_thread_states(state_catalog):
    from core.game_lookup import (
        combined_thread_entry,
        f95_thread_entries,
        lc_thread_entries,
    )

    f95 = f95_thread_entries(["101", "102", "103"])
    assert (f95["101"]["thread_onhold"], f95["101"]["thread_abandoned"]) == (
        False,
        False,
    )
    assert (f95["102"]["thread_onhold"], f95["102"]["thread_abandoned"]) == (
        False,
        True,
    )
    # Unknown prefix ids give no prefix data.
    assert (f95["103"]["thread_onhold"], f95["103"]["thread_abandoned"]) == (None, None)

    lc = lc_thread_entries(["21", "22", "23"])
    assert (lc["21"]["thread_onhold"], lc["21"]["thread_abandoned"]) == (False, True)
    assert (lc["22"]["thread_onhold"], lc["22"]["thread_abandoned"]) == (True, False)
    assert (lc["23"]["thread_onhold"], lc["23"]["thread_abandoned"]) == (None, None)

    # F95 decides: not Abandoned on F95 wins over Abandoned on LC.
    assert combined_thread_entry(f95["101"], lc["21"])["thread_abandoned"] is False
    # Without F95 prefix data the LC states apply.
    assert combined_thread_entry(f95["103"], lc["21"])["thread_abandoned"] is True


def test_catalog_states_carry_the_time_of_their_source(state_catalog):
    from core.game_lookup import (
        combined_thread_entry,
        f95_thread_entries,
        lc_thread_entries,
    )

    state_catalog.execute("UPDATE f95_threads SET last_seen = '2026-11-18T05:00:00Z'")
    state_catalog.execute("UPDATE lc_threads SET last_seen = '2026-11-19T05:00:00Z'")
    state_catalog.commit()
    f95 = f95_thread_entries(["101", "103"])
    lc = lc_thread_entries(["21"])
    assert f95["101"]["thread_states_seen_at"] == "2026-11-18T05:00:00Z"
    assert f95["103"]["thread_states_seen_at"] is None
    # F95 states come with F95's time; LC states with LC's.
    assert (
        combined_thread_entry(f95["101"], lc["21"])["thread_states_seen_at"]
        == "2026-11-18T05:00:00Z"
    )
    assert (
        combined_thread_entry(f95["103"], lc["21"])["thread_states_seen_at"]
        == "2026-11-19T05:00:00Z"
    )


def test_catalog_render_other_prefix_sets_no_engine(state_catalog):
    from core.game_lookup import lc_thread_entries

    entries = lc_thread_entries(["13588", "623", "624"])
    assert entries["13588"]["engine"] == ""
    assert entries["623"]["engine"] == "Ren'Py"
    assert entries["624"]["engine"] == "Others"


def test_lc_plus_mode_setting_saves_and_fills(lc_catalog, monkeypatch):
    from core.api import Api

    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
    monkeypatch.setattr(
        "core.api_mixins.settings.threading.Thread",
        lambda target, kwargs=None, **_kw: type(
            "ImmediateThread",
            (),
            {"start": staticmethod(lambda: target(**(kwargs or {})))},
        )(),
    )
    detections = []
    monkeypatch.setattr(api, "_start_lc_plus_detection", detections.append)
    from core import extension_bridge

    monkeypatch.setattr(extension_bridge, "is_available", lambda site="f95": False)
    premium = database.add_game("Premium", "", "https://f95zone.to/threads/102/")
    assert api.save_settings({"lc_enabled": True})["success"]
    assert detections == ["settings"]
    settings = api.get_settings()
    assert (
        settings["lc_plus_mode"],
        settings["lc_plus"],
        settings["lc_plus_detected"],
    ) == ("auto", False, "")
    assert settings["lc_plus_check"] == "no_extension"
    assert database.get_game(premium)["lc_url"] == ""

    bad = api.save_settings({"lc_plus_mode": "maybe"})
    assert bad["success"] is False and bad["field"] == "lc_plus_mode"
    assert api.save_settings({"lc_plus_mode": True})["success"] is False
    assert database.get_setting("lc_plus_mode") == "auto"

    assert api.save_settings({"lc_plus_mode": "yes"})["success"]
    assert (database.get_setting("lc_plus_mode"), database.get_setting("lc_plus")) == (
        "yes",
        "1",
    )
    assert api.get_settings()["lc_plus"] is True
    assert database.get_game(premium)["lc_url"] == ""
    assert _lc_offer(api, premium) == "22"

    assert api.save_settings({"lc_plus_mode": "no"})["success"]
    assert (database.get_setting("lc_plus_mode"), database.get_setting("lc_plus")) == (
        "no",
        "0",
    )
    assert detections == ["settings"]
    # Back to Auto starts a detection.
    assert api.save_settings({"lc_plus_mode": "auto"})["success"]
    assert detections == ["settings", "settings"]


def test_lc_plus_check_needs_a_catalog(lc_catalog, monkeypatch):
    from core import extension_bridge
    from core.api import Api

    api = Api()
    monkeypatch.setattr(extension_bridge, "is_available", lambda site="f95": True)
    assert api.get_settings()["lc_plus_check"] == "ready"
    database.update_setting("catalog_enabled", "0")
    assert api.get_settings()["lc_plus_check"] == "no_catalog"


def test_premium_lc_threads_are_newest_first_with_imports_last(lc_catalog, tmp_path):
    from core.game_lookup import premium_lc_threads

    lc_catalog.executemany(
        "INSERT INTO lc_threads(thread_id,title,tier,url,ts,first_seen,last_seen,origin) VALUES (?,?,?,'',?,'','',?)",
        [
            (30, "Old plus", "Premium", 100, None),
            (31, "New plus", "Premium", 300, None),
            (32, "Imported plus", "Premium", 900, "import"),
            (33, "Free", "Free", 999, None),
            (34, "Gone plus", "Premium", 800, None),
        ],
    )
    lc_catalog.execute(
        "UPDATE lc_threads SET removed_at = 'yesterday' WHERE thread_id = 34"
    )
    lc_catalog.commit()
    assert premium_lc_threads(3) == ["31", "30", "22"]
    assert premium_lc_threads(1) == ["31"]
    # Imported rows only fill the rest.
    assert premium_lc_threads(5) == ["31", "30", "22", "32"]
    lc_catalog.execute(
        "UPDATE lc_threads SET origin = 'import' WHERE thread_id IN (22, 30, 31)"
    )
    lc_catalog.commit()
    assert premium_lc_threads(2) == ["32", "31"]
    database.update_setting("catalog_enabled", "0")
    assert premium_lc_threads(3) == []
    database.update_setting("catalog_enabled", "1")
    lc_catalog.close()
    (tmp_path / "catalog.db").unlink()
    assert premium_lc_threads(3) == []


def test_dlsite_catalog_prefers_english_and_keeps_japanese_original_title(
    catalog, tmp_path
):
    catalog.executemany(
        "INSERT INTO dlsite_works (product_id, title, title_en, circle, circle_en, "
        "genres, genres_en, url, first_seen, last_seen) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', '')",
        [
            (
                "RJ01609862",
                "なつまじょ！ -二人の魔女と真夏の田舎生活-",
                "Summer Witches! ~Midsummer Country Life with Two Witches~",
                "湯宮の森",
                "Yumiyanomori",
                '["既婚者", "人妻"]',
                '["Married Person", "Married Woman"]',
                "https://www.dlsite.com/maniax/work/=/product_id/RJ01609862.html",
            ),
            (
                "RJ01609863",
                "日本語だけの作品",
                None,
                "日本語サークル",
                None,
                '["巫女"]',
                '["Shrine Maiden"]',
                "https://www.dlsite.com/maniax/work/=/product_id/RJ01609863.html",
            ),
        ],
    )
    catalog.commit()

    english = resolve_page(
        "https://www.dlsite.com/maniax/work/=/product_id/RJ01609862.html"
    )["catalog_entry"]
    assert (
        english["title"] == "Summer Witches! ~Midsummer Country Life with Two Witches~"
    )
    assert english["original_title"] == "なつまじょ！ -二人の魔女と真夏の田舎生活-"
    assert english["developer"] == "Yumiyanomori"
    assert english["tags"] == "Married Person, Married Woman"

    jp_only = resolve_page(
        "https://www.dlsite.com/maniax/work/=/product_id/RJ01609863.html"
    )["catalog_entry"]
    assert jp_only["title"] == "日本語だけの作品"
    assert jp_only["original_title"] == ""
    assert jp_only["developer"] == "日本語サークル"
    assert jp_only["tags"] == "Shrine Maiden"

    # An older snapshot without the English columns falls back to Japanese values.
    for column in ("title_en", "circle_en", "genres_en"):
        catalog.execute(f"ALTER TABLE dlsite_works DROP COLUMN {column}")
    catalog.commit()
    old_snapshot = resolve_page(
        "https://www.dlsite.com/maniax/work/=/product_id/RJ01609862.html"
    )["catalog_entry"]
    assert old_snapshot["title"] == "なつまじょ！ -二人の魔女と真夏の田舎生活-"
    assert old_snapshot["original_title"] == ""
    assert old_snapshot["developer"] == "湯宮の森"
    assert old_snapshot["tags"] == "既婚者, 人妻"


def test_catalog_fills_keep_the_state_rows_in_step(lc_catalog, monkeypatch):
    from contextlib import closing

    from core.api import Api
    from core.sources.state import legacy_matches_rows

    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
    monkeypatch.setattr(api.catalog, "installed_sha256", lambda: "installed")
    database.update_setting("lc_enabled", "1")

    def rows(game_id):
        return database.get_game_source_states([game_id]).get(game_id, {})

    lc_only = database.add_game(
        "LC only", "", lc_url="https://lewdcorner.com/threads/23/"
    )
    free = database.add_game("Free", "", "https://f95zone.to/threads/101/")
    # add_game makes the rows of the new game's threads.
    assert rows(lc_only)["lc"]["dev_status"] == ""
    assert set(rows(free)) == {"f95"}

    _ = api._fill_thread_details_from_catalog()
    assert database.get_game(lc_only)["thread_completed"] == 1
    assert rows(lc_only)["lc"]["dev_status"] == "completed"

    assert api.attach_game_source(free, "lc", "21")["success"] is True
    assert rows(free)["lc"]["external_id"] == "21"
    with closing(database.get_connection()) as conn:
        for game_id in (lc_only, free):
            assert legacy_matches_rows(game_id, connection=conn) == {}


def test_manual_ryuugames_permalink_uses_the_catalog_post_id(catalog):
    from core.api import Api

    api = Api()
    result = api.add_game(
        "Catalog link",
        "",
        links=["https://www.ryuugames.com/post/"],
        fetch_metadata=False,
    )
    assert result["success"]
    (game,) = api.get_games()
    assert game["links"][0] == {
        "source": "ryuugames",
        "id": "42",
        "url": "https://www.ryuugames.com/?p=42",
    }


# --- Steam, itch.io and Anime-Sharing values (vndb-steam-providers, task 5.3) ---

_LATER_TABLES = """
CREATE TABLE steam_apps (
    app_id INTEGER PRIMARY KEY, title TEXT NOT NULL, developers TEXT NOT NULL DEFAULT '[]',
    publishers TEXT NOT NULL DEFAULT '[]', released_at TEXT, cover_url TEXT, header_url TEXT,
    description TEXT, rating REAL, review_count INTEGER, tag_ids TEXT NOT NULL DEFAULT '[]',
    descriptor_ids TEXT NOT NULL DEFAULT '[]', url TEXT NOT NULL,
    first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, removed_at TEXT, origin TEXT
);
CREATE TABLE itch_games (
    id TEXT PRIMARY KEY, itch_id INTEGER, title TEXT NOT NULL,
    developers TEXT NOT NULL DEFAULT '[]', cover_url TEXT, description TEXT,
    tag_slugs TEXT NOT NULL DEFAULT '[]', platforms TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT, nsfw INTEGER NOT NULL DEFAULT 0, url TEXT NOT NULL,
    first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, removed_at TEXT, origin TEXT
);
CREATE TABLE animesharing_threads (
    thread_id INTEGER PRIMARY KEY, raw_title TEXT NOT NULL, title TEXT NOT NULL,
    maker TEXT, posted_on TEXT, language TEXT, dlsite_codes TEXT NOT NULL DEFAULT '[]',
    fanza_codes TEXT NOT NULL DEFAULT '[]', version_text TEXT, last_post_at TEXT,
    url TEXT NOT NULL, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
    removed_at TEXT, origin TEXT
);
"""


@pytest.fixture
def later_catalog(catalog):
    for statement in ("steam_apps", "itch_games", "animesharing_threads"):
        catalog.execute(f"DROP TABLE IF EXISTS {statement}")
    catalog.executescript(_LATER_TABLES)
    catalog.execute(
        "INSERT INTO steam_apps (app_id, title, developers, cover_url, header_url, "
        + "description, rating, review_count, tag_ids, url, first_seen, last_seen) "
        + "VALUES (339800, 'HuniePop', '[\"HuniePot\"]', NULL, "
        + "'https://cdn/header.jpg', 'Dating sim.', 97, 1200, '[12095, 4085]', "
        + "'https://store.steampowered.com/app/339800/', '', '')"
    )
    catalog.execute(
        "INSERT INTO itch_games (id, title, developers, cover_url, description, "
        + "tag_slugs, url, first_seen, last_seen) VALUES ('studio/game', 'Itch Game', "
        + "'[\"Studio\"]', 'https://img.itch.zone/c.png', 'Short text.', "
        + "'[\"visual-novel\", \"no-ai\"]', 'https://studio.itch.io/game', '', '')"
    )
    catalog.executemany(
        "INSERT INTO animesharing_threads (thread_id, raw_title, title, maker, url, "
        + "first_seen, last_seen) VALUES (?, ?, ?, ?, ?, '', '')",
        [
            (2144998, "[261209][OKKSG] Title [RJ01748604]", "Title", "OKKSG", "u"),
            (2100000, "[261101][OKKSG] Older [RJ01748604]", "Older", "OKKSG", "u"),
        ],
    )
    catalog.execute(
        "INSERT INTO game_groups (group_key, src, id) VALUES "
        + "('animesharing:2144998', 'animesharing', '2144998')"
    )
    catalog.executemany(
        "INSERT INTO tag_map (site, tag_id, name, action, target) VALUES (?, ?, ?, ?, ?)",
        [
            ("steam", "*", "", "drop", ""),
            ("steam", "12095", "Sexual Content", "tag", "sexual content"),
            ("itch", "*", "", "drop", ""),
            ("itch", "visual-novel", "Visual Novel", "tag", "visual novel"),
        ],
    )
    catalog.commit()
    return catalog


def test_steam_values_from_the_catalog(later_catalog):
    from core.game_lookup import source_catalog_values

    values = source_catalog_values("steam", ["339800", "1"])
    assert set(values) == {"339800"}
    app = values["339800"]
    assert app["title"] == "HuniePop" and app["developer"] == "HuniePot"
    assert app["cover_image_path"] == "https://cdn/header.jpg"
    assert app["rating"] == "4.9/5 (1,200 reviews)" and app["rating_count"] == 1200
    assert app["overview"] == "Dating sim."
    assert app["tags"] == ["sexual content"]


def test_itch_values_from_the_catalog(later_catalog):
    from core.game_lookup import source_catalog_values

    game = source_catalog_values("itch", ["Studio/Game"])["studio/game"]
    assert game["title"] == "Itch Game" and game["developer"] == "Studio"
    assert game["cover_image_path"] == "https://img.itch.zone/c.png"
    assert game["overview"] == "Short text."
    # Unmapped slugs (`no-ai`) give no tag.
    assert game["tags"] == ["visual novel"]


def test_animesharing_gives_only_title_and_maker_of_a_placed_thread(later_catalog):
    from core.game_lookup import source_catalog_values

    values = source_catalog_values("animesharing", ["2144998", "2100000"])
    assert values == {
        "2144998": {"title": "Title", "developer": "OKKSG"},
    }


def test_a_catalog_without_the_new_tables_gives_nothing(catalog):
    from core.game_lookup import source_catalog_values

    for table in ("steam_apps", "itch_games", "animesharing_threads"):
        catalog.execute(f"DROP TABLE IF EXISTS {table}")
    catalog.commit()
    for site, external_id in (
        ("steam", "339800"),
        ("itch", "studio/game"),
        ("animesharing", "2144998"),
    ):
        assert source_catalog_values(site, [external_id]) == {}


def test_a_steam_page_fills_from_steam_apps(catalog):
    catalog.execute(
        "INSERT INTO steam_apps (app_id,title,developers,cover_url,header_url,rating,review_count,tag_ids,url,first_seen,last_seen) "
        + "VALUES (321,'Steam Game','[\"Studio\"]',NULL,'https://cdn/header.jpg',97,1200,'[]','https://store.steampowered.com/app/321/','','')"
    )
    catalog.commit()
    result = resolve_page("https://store.steampowered.com/app/321/Steam_Game/")
    assert result["catalog_entry"] == {
        "title": "Steam Game",
        "developer": "Studio",
        "coverImage": "https://cdn/header.jpg",
        "tags": "",
        "version": "",
    }
    # The VNDB link still expands from the Steam page.
    assert {link["id"] for link in result["ids"]} >= {"321", "v1"}
    # An app the catalog does not hold keeps the page values.
    assert (
        resolve_page("https://store.steampowered.com/app/999/")["catalog_entry"] == {}
    )
    # A removed row is not used.
    catalog.execute(
        "UPDATE steam_apps SET removed_at = '2026-12-01' WHERE app_id = 321"
    )
    catalog.commit()
    assert (
        resolve_page("https://store.steampowered.com/app/321/")["catalog_entry"] == {}
    )


def test_a_dlsite_page_links_only_the_placed_anime_sharing_thread(later_catalog):
    # Two threads name RJ123; the builder placed only the newer one.
    later_catalog.executemany(
        "INSERT INTO links VALUES (?, ?, 'dlsite', 'RJ123', 'animesharing')",
        [("animesharing", "2144998"), ("animesharing", "2100000")],
    )
    later_catalog.commit()
    ids = resolve_page("https://www.dlsite.com/maniax/work/=/product_id/RJ123.html")[
        "ids"
    ]
    threads = [link["id"] for link in ids if link["source"] == "animesharing"]
    assert threads == ["2144998"]


def test_removed_catalog_sources_handles_current_removed_unknown_and_missing_tables(
    catalog,
):
    from core.game_lookup import removed_catalog_sources

    catalog.execute(
        "INSERT INTO f95_threads (thread_id, title, url, first_seen, last_seen, removed_at) "
        "VALUES (100, 'Current F95', 'https://f95zone.to/threads/100/', '', '', NULL)"
    )
    catalog.execute(
        "INSERT INTO f95_threads (thread_id, title, url, first_seen, last_seen, removed_at) "
        "VALUES (101, 'Removed F95', 'https://f95zone.to/threads/101/', '', '', '2026-12-01T00:00:00Z')"
    )
    catalog.execute(
        "INSERT INTO lc_threads (thread_id, title, url, first_seen, last_seen, removed_at) "
        "VALUES (200, 'Current LC', 'https://lewdcorner.com/threads/200/', '', '', NULL)"
    )
    catalog.execute(
        "INSERT INTO lc_threads (thread_id, title, url, first_seen, last_seen, removed_at) "
        "VALUES (201, 'Removed LC', 'https://lewdcorner.com/threads/201/', '', '', '2026-12-01T00:00:00Z')"
    )
    catalog.execute(
        "INSERT INTO ryuu_posts (post_id, title, raw_title, url, first_seen, last_seen, removed_at) "
        "VALUES (43, 'Removed Ryuu', 'Removed Ryuu', 'https://www.ryuugames.com/gone/', '', '', '2026-12-01T00:00:00Z')"
    )
    catalog.commit()

    # Chunking: include > 500 IDs for one table to confirm chunk boundaries work.
    batch = [
        ("f95", "100"),
        ("f95", "101"),
        ("f95", "999999"),
        ("lc", "200"),
        ("lc", "201"),
        ("lc", "888888"),
        ("ryuugames", "42"),
        ("ryuugames", "43"),
        ("ryuugames", "777777"),
        ("dlsite", "RJ123"),
        *[("f95", str(10000 + i)) for i in range(600)],
    ]
    assert removed_catalog_sources(batch) == {
        ("f95", "101"),
        ("lc", "201"),
        ("ryuugames", "43"),
    }

    # Catalog disabled returns empty.
    database.update_setting("catalog_enabled", "0")
    assert removed_catalog_sources(batch) == set()
    database.update_setting("catalog_enabled", "1")

    # Old snapshot missing a table skips it cleanly without breaking the others.
    catalog.execute("DROP TABLE lc_threads")
    catalog.commit()
    assert removed_catalog_sources(batch) == {
        ("f95", "101"),
        ("ryuugames", "43"),
    }


def _lc_offer(api, game_id):
    """The LC partner the game shows as a catalog source, or None."""
    rows = api.get_game_sources(game_id)["sources"]
    return next(
        (
            row["external_id"]
            for row in rows
            if row["site"] == "lc" and row["origin"] == "group"
        ),
        None,
    )


def test_explicit_lc_add_does_not_save_catalog_store_links(lc_catalog, monkeypatch):
    from core.api import Api

    database.update_setting("lc_enabled", "1")
    api = Api()
    monkeypatch.setattr(api.catalog, "installed_sha256", lambda: "installed")
    result = api.add_game(
        "Atlas",
        "",
        lc_url="https://lewdcorner.com/threads/23/",
        links=[],
        fetch_metadata=False,
    )
    assert result["success"]
    game_id = result["id"]
    assert database.get_game_links(game_id) == []
    api._fill_thread_details_from_catalog()
    assert database.get_game_links(game_id) == []
    sources = api.get_game_sources(game_id)["sources"]
    assert any(
        row["site"] == "steam"
        and row["external_id"] == "987"
        and row["origin"] == "group"
        for row in sources
    )


def test_strict_f95_partner_of_explicit_lc_is_derived_without_game_groups(lc_catalog):
    from core.api import Api

    api = Api()
    game_id = database.add_game(
        "LC only", "", lc_url="https://lewdcorner.com/threads/21/"
    )
    sources = api.get_game_sources(game_id)["sources"]
    assert any(
        row["site"] == "f95"
        and row["external_id"] == "101"
        and row["origin"] == "group"
        for row in sources
    )
    assert not database.get_game(game_id)["f95_url"]


# --- Listing observations (enrich-community-provider-metadata) --------------

from core import catalog_format, source_choices  # noqa: E402
from core.game_lookup import (  # noqa: E402
    OBSERVATION_KEYS,
    catalog_listing_observations,
    source_catalog_values,
)

_SEEN = "2026-12-01T00:00:00Z"
_PREVIEW = "https://imgs.anime-sharing.com/_preview/b/plain/https%3A%2F%2Fimages.anime-sharing.com%2Fc.jpg"
_THUMB = "https://imgs.anime-sharing.com/_thumbnail/a/plain/https%3A%2F%2Fimages.anime-sharing.com%2Fc.jpg"


def _thread_row(thread_id, **extra):
    return {
        "thread_id": thread_id,
        "title": f"Thread {thread_id}",
        "ts": 10,
        "url": f"https://example.invalid/threads/{thread_id}/",
        **extra,
    }


@pytest.fixture
def community_catalog(tmp_path, monkeypatch):
    """A catalog built by the current builder store, with community evidence."""
    from catalog_server.store import CatalogStore

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()
    store = CatalogStore(str(tmp_path / "catalog.db"))
    store.upsert("f95_threads", "thread_id", [_thread_row(1), _thread_row(2)], _SEEN)
    store.upsert_f95_details(
        1,
        10,
        "2026-12-02T00:00:00Z",
        {
            "status": "ok",
            "os_text": "Windows, Linux",
            "platforms": ["windows", "linux"],
            "released_at": "2025-08-07",
            "thread_updated_at": "2026-11-17",
            "edited_at": "2026-12-01T12:15:00Z",
            "censored": "yes",
            "translator": "someone",
            "translation_hint": "machine",
        },
    )
    # Thread 2 was read before the labels existed: nothing is known.
    store.upsert_f95_details(2, 10, "2026-12-02T00:00:00Z", {"status": "ok"})
    store.upsert(
        "lc_threads",
        "thread_id",
        [_thread_row(6, tier="Free"), _thread_row(7, tier="Premium")],
        _SEEN,
    )
    for thread_id in (6, 7):
        store.upsert_lc_details(
            thread_id,
            10,
            "2026-12-03T00:00:00Z",
            {
                "status": "ok",
                "os": ["Windows", "MacOS"],
                "platforms": ["windows", "mac"],
                "released_at": "2019-04-27",
                "version_date": "2020-10-21",
                "warning_label": "Allow others to update?",
                "warning_text": "no",
                "translation_hint": "fan",
            },
        )
    store.upsert(
        "ryuu_posts",
        "post_id",
        [
            {
                "post_id": 42,
                "title": "Post",
                "raw_title": "Post",
                "url": "https://www.ryuugames.com/post/",
                "cover_url": None,
                "aliases": ["Other Name"],
                "released_at": "2023-07-16",
                "original_language": "Japanese",
                "official_languages": [],
                "translation": None,
            },
            {
                "post_id": 43,
                "title": "Bodied",
                "raw_title": "Bodied",
                "url": "https://www.ryuugames.com/b/",
                "cover_url": "https://www.ryuugames.com/wp-content/uploads/body.jpg",
                "aliases": [],
                "released_at": None,
                "original_language": None,
                "official_languages": [],
                "translation": None,
            },
        ],
        _SEEN,
    )
    store.conn.executemany(
        "UPDATE ryuu_posts SET featured_cover_url = ? WHERE post_id = ?",
        [
            ("https://www.ryuugames.com/wp-content/uploads/featured.jpg", 42),
            ("https://www.ryuugames.com/wp-content/uploads/other.jpg", 43),
        ],
    )
    store.upsert(
        "animesharing_threads",
        "thread_id",
        [
            {
                "thread_id": 2133123,
                "raw_title": "raw",
                "title": "AI幻想郷",
                "maker": "カネトバ",
                "language": "English",
                "title_languages": ["Japanese", "Chinese"],
                "version_text": "v1.4 JP/CN",
                "version": "1.4",
                "url": "https://www.anime-sharing.com/threads/2133123/",
            }
        ],
        _SEEN,
    )
    store.replace_listing_previews(
        "animesharing",
        ["2133123"],
        [
            {"id": "2133123", "variant": "thumbnail", "url": _THUMB},
            {"id": "2133123", "variant": "preview", "url": _PREVIEW},
        ],
        _SEEN,
    )
    store.conn.commit()
    store.close()
    database.update_setting("lc_enabled", "1")
    source_choices.forget_policy()
    yield tmp_path / "catalog.db"
    source_choices.forget_policy()


def _observe(*identities, **kwargs):
    return catalog_listing_observations(list(identities), **kwargs)


def test_forum_observations_are_scoped_to_their_listing(community_catalog):
    found = _observe(("f95", "1"), ("f95", "2"), ("lc", "6"), lc_plus=False)
    assert found[("f95", "1")] == {
        "platforms": ["windows", "linux"],
        "platform_text": "Windows, Linux",
        "release_date": "2025-08-07",
        "thread_updated": "2026-11-17",
        "edited_at": "2026-12-01T12:15:00Z",
        "censored": "yes",
        "translator": "someone",
        "translation": "machine",
        "observed_at": "2026-12-02T00:00:00Z",
    }
    # Missing evidence gives no entry, never a negative value.
    assert ("f95", "2") not in found
    lc = found[("lc", "6")]
    assert lc["version_date"] == "2020-10-21" and lc["release_date"] == "2019-04-27"
    assert lc["platform_text"] == "Windows, MacOS"
    # The LC `warning` field ("Allow others to update?") is not a content warning.
    assert not any("warning" in key for key in lc)
    assert set(lc) <= set(OBSERVATION_KEYS)


def test_lc_plus_threads_need_lc_plus(community_catalog):
    assert ("lc", "7") not in _observe(("lc", "7"), lc_plus=False)
    assert ("lc", "7") in _observe(("lc", "7"), lc_plus=True)


def test_disabled_providers_and_catalog_give_nothing(community_catalog):
    database.update_setting("sources_off", '["f95"]')
    source_choices.forget_policy()
    found = _observe(("f95", "1"), ("lc", "6"), lc_plus=False)
    assert ("f95", "1") not in found and ("lc", "6") in found
    database.update_setting("lc_enabled", "0")
    assert _observe(("lc", "6"), lc_plus=True) == {}
    database.update_setting("catalog_enabled", "0")
    assert _observe(("ryuugames", "42")) == {}


def test_ryuugames_observations_and_featured_cover(community_catalog):
    found = _observe(("ryuugames", "42"), ("ryuugames", "43"))
    assert found[("ryuugames", "42")] == {
        "aliases": ["Other Name"],
        "release_date": "2023-07-16",
        "original_language": "Japanese",
        "observed_at": _SEEN,
    }
    assert ("ryuugames", "43") not in found
    values = source_catalog_values("ryuugames", ["42", "43"])
    # The featured image fills a post without a body cover; the body cover wins.
    assert values["42"]["cover_image_path"].endswith("/featured.jpg")
    assert values["43"]["cover_image_path"].endswith("/body.jpg")
    # The original language never becomes an official translation value.
    assert "translation" not in found[("ryuugames", "42")]


def test_a_featured_cover_off_the_upload_path_is_refused(community_catalog):
    conn = sqlite3.connect(community_catalog)
    conn.execute(
        "UPDATE ryuu_posts SET featured_cover_url = 'https://evil.example/x.jpg' WHERE post_id = 42"
    )
    conn.commit()
    conn.close()
    assert "cover_image_path" not in source_catalog_values("ryuugames", ["42"])["42"]


def test_animesharing_evidence_and_previews_fail_closed(community_catalog, monkeypatch):
    found = _observe(("animesharing", "2133123"))[("animesharing", "2133123")]
    assert found == {
        "upload_language": "English",
        "title_languages": ["Japanese", "Chinese"],
        "version": "1.4",
        "observed_at": _SEEN,
    }
    # With an approved host the preview (not the thumbnail) is the one candidate.
    monkeypatch.setitem(
        catalog_format.PREVIEW_HOSTS, "animesharing", ("anime-sharing.com",)
    )
    found = _observe(("animesharing", "2133123"))[("animesharing", "2133123")]
    assert found["preview_url"] == _PREVIEW
    # Local only: no reference, so the window never contacts the image host.
    database.update_setting("local_only", "true")
    source_choices.forget_policy()
    assert (
        "preview_url"
        not in _observe(("animesharing", "2133123"))[("animesharing", "2133123")]
    )


def test_a_preview_that_leaves_the_approved_hosts_is_dropped(
    community_catalog, monkeypatch
):
    monkeypatch.setitem(
        catalog_format.PREVIEW_HOSTS, "animesharing", ("anime-sharing.com",)
    )
    conn = sqlite3.connect(community_catalog)
    conn.execute(
        "UPDATE listing_previews SET url = ?",
        (
            "https://imgs.anime-sharing.com/_preview/b/plain/https%3A%2F%2Fevil.example%2Fx.jpg",
        ),
    )
    conn.commit()
    conn.close()
    assert (
        "preview_url"
        not in _observe(("animesharing", "2133123"))[("animesharing", "2133123")]
    )


def test_an_old_snapshot_gives_no_observations_and_keeps_its_values(catalog):
    catalog.execute(
        "INSERT INTO f95_threads (thread_id,title,creator,url,first_seen,last_seen) "
        + "VALUES (5,'Old','Dev','https://f95zone.to/threads/5/','','')"
    )
    catalog.execute(
        "INSERT INTO animesharing_threads (thread_id,raw_title,title,maker,url,first_seen,last_seen) "
        + "VALUES (9,'r','AS Title','Maker','https://www.anime-sharing.com/threads/9/','','')"
    )
    catalog.execute("DROP TABLE listing_previews")
    for column in ("platforms", "censored", "released_at", "translation_hint"):
        catalog.execute(f"ALTER TABLE f95_thread_details DROP COLUMN {column}")
    catalog.execute(
        "INSERT INTO f95_thread_details (thread_id, thread_ts, fetched_at, status, overview) "
        + "VALUES (5, 1, 'x', 'ok', 'Old overview')"
    )
    catalog.commit()
    assert _observe(("f95", "5"), ("animesharing", "9"), ("ryuugames", "42")) == {}
    values = source_catalog_values("f95", ["5"])["5"]
    assert values["title"] == "Old" and values["overview"] == "Old overview"


def test_catalog_read_batch_reuses_and_closes_reader_even_on_error(
    catalog, monkeypatch
):
    from core import game_lookup

    opened = []
    connect = sqlite3.connect

    def tracked(path, *args, **kwargs):
        conn = connect(path, *args, **kwargs)
        if str(path).endswith("catalog.db?mode=ro"):
            opened.append(conn)
        return conn

    # The tag dictionary has its own cache keyed by catalog file metadata.
    game_lookup.catalog_tag_names()
    monkeypatch.setattr(sqlite3, "connect", tracked)
    with pytest.raises(RuntimeError, match="stop"):
        with game_lookup.catalog_read_batch():
            assert (
                game_lookup.source_catalog_values("vndb", ["v1"])["v1"]["title"]
                == "Novel"
            )
            assert not game_lookup.removed_catalog_sources([("vndb", "v1")])
            assert len(opened) == 1
            assert opened[0].row_factory is None
            raise RuntimeError("stop")
    with pytest.raises(sqlite3.ProgrammingError):
        opened[0].execute("SELECT 1")
    catalog.execute("UPDATE vndb_vns SET title = 'Changed' WHERE vn_id = 'v1'")
    catalog.commit()
    with game_lookup.catalog_read_batch():
        assert (
            game_lookup.source_catalog_values("vndb", ["v1"])["v1"]["title"]
            == "Changed"
        )

# SPDX-License-Identifier: GPL-3.0-or-later
import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest
from discover_catalog import (
    FIRST_SEEN,
    LANGUAGES_SQL,
    SHARED_ITCH_LINK_SQL,
    add_tagged_games,
    make_catalog,
)

from core import catalog_discover, database
from core.api import Api
from core.api_mixins.base import (
    SOURCES_RESOLVED_ONCE_SETTING,
    SOURCE_TAGS_MERGED_ONCE_SETTING,
)
from core.catalog import CatalogClient
from core.database import get_game, init_db, update_setting
from core.downloads.queue import QueueJob
from core.update_downloads import download_sites


@pytest.fixture(autouse=True)
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("core.database.DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    init_db()
    monkeypatch.setattr(
        CatalogClient, "start_background", lambda self, force=False: True
    )


def _api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, sql: str = "") -> Api:
    catalog = make_catalog(tmp_path)
    if sql:
        with closing(sqlite3.connect(catalog)) as conn, conn:
            _ = conn.executescript(sql)
    api = Api()
    monkeypatch.setattr(api.catalog, "installed_sha256", lambda: "sha")
    assert api.catalog.catalog_path == str(catalog)
    assert api.discover_index.ensure(catalog, "sha") is True

    def no_f95(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("Discover sent an F95 request")

    monkeypatch.setattr(api.scraper, "get_thread_metadata", no_f95)
    return api


def _links(game_id: int) -> set[tuple[str, str]]:
    with closing(database.get_connection()) as conn:
        return set(
            cast(
                list[tuple[str, str]],
                conn.execute(
                    "SELECT source, external_id FROM game_links WHERE game_id = ?",
                    (game_id,),
                ).fetchall(),
            )
        )


def _game_count() -> int:
    with closing(database.get_connection()) as conn:
        return cast(tuple[int], conn.execute("SELECT COUNT(*) FROM games").fetchone())[
            0
        ]


def test_status_reports_the_catalog_and_index(tmp_path, monkeypatch) -> None:
    api = _api(tmp_path, monkeypatch)
    status = api.get_discover_status()
    assert status["enabled"] and status["installed"] and status["ready"]
    assert not status["building"]
    update_setting("catalog_enabled", "0")
    off = api.get_discover_status()
    assert off["enabled"] is False and off["ready"] is False
    assert api.search_discover({})["error_code"] == "catalog_off"


def test_index_not_ready_gives_a_loading_error(tmp_path, monkeypatch) -> None:
    api = Api()
    result = api.search_discover({})
    assert result == {
        "success": False,
        "error": "The game catalog is still loading",
        "error_code": "not_ready",
    }


def test_search_filters_and_markers(tmp_path, monkeypatch) -> None:
    api = _api(tmp_path, monkeypatch)
    result = api.search_discover({"search": "echo", "include_sites": ["f95"]})
    assert result["success"] and result["total"] == 1
    game = cast(list[dict[str, object]], result["games"])[0]
    assert game["key"] == "f95:100" and game["library"] is None
    filters = api.get_discover_filters()
    assert filters["success"] and filters["tags"]
    added = api.add_discover_game("f95:100")
    after = api.search_discover({"search": "echo"})
    assert cast(list[dict[str, object]], after["games"])[0]["library"] == {
        "game_id": added["game_id"],
        "state": "wishlisted",
    }
    hidden = api.search_discover({"search": "echo", "hide_library": True})
    assert hidden["total"] == 0


def test_search_and_filters_with_languages(tmp_path, monkeypatch) -> None:
    api = _api(tmp_path, monkeypatch, sql=LANGUAGES_SQL)
    filters = api.get_discover_filters()
    counts = {
        item["name"]: item["count"]
        for item in cast(list[dict[str, object]], filters["languages"])
    }
    assert counts["English"] == 5 and filters["unknown_language_count"] == 3
    for name, count in counts.items():
        assert api.search_discover({"languages": [name]})["total"] == count
    both = api.search_discover({"languages": ["German"], "unknown_language": True})
    assert both["success"] and both["total"] == 1 + 3
    for bad in ("German", 7, None, [["German"]], ["nope"]):
        result = api.search_discover({"languages": bad, "unknown_language": 1})
        assert result["success"] and result["total"] == 10


def test_game_details_prefer_the_f95_overview(tmp_path, monkeypatch) -> None:
    api = _api(
        tmp_path,
        monkeypatch,
        sql="""
        UPDATE f95_thread_details SET overview = 'F95 story', languages = '["English"]';
        INSERT INTO lc_thread_details (thread_id, fetched_at, status, overview)
          VALUES (300, '2026-01-01', 'ok', 'LC story');
        UPDATE dlsite_works SET genres = '["巨乳"]', genres_en = '["Big Breasts"]';
        """,
    )
    game = cast(dict[str, object], api.get_discover_game("f95:100")["game"])
    assert game["overview"] == "F95 story"
    assert game["original_title"] == "エコーパーク"
    assert game["languages"] == ["English"]
    assert game["tags"] == ["big tits", "lc only tag", "sandbox"]
    entries = cast(list[dict[str, object]], game["entries"])
    assert [(entry["site"], entry.get("tier")) for entry in entries] == [
        ("f95", None),
        ("lc", "Premium"),
    ]
    assert entries[0]["url"] == "https://f95zone.to/threads/100/"
    assert game["download"] == {
        "available": True,
        "reason": "",
        "site": "f95",
        "identities": ["f95:100"],
    }
    dlsite = cast(dict[str, object], api.get_discover_game("dlsite:RJ01234567")["game"])
    assert "overview" not in dlsite
    assert dlsite["dlsite_genres"] == ["Big Breasts"]
    assert dlsite["title"] == "English Title"
    assert dlsite["download"] == {"available": False, "reason": ""}
    assert api.get_discover_game("f95:999")["error_code"] == "unknown_game"
    assert api.get_discover_game(5)["error_code"] == "unknown_game"


def test_lc_plus_thread_needs_lc_plus(tmp_path, monkeypatch) -> None:
    api = _api(
        tmp_path,
        monkeypatch,
        sql="UPDATE lc_threads SET tier = 'Premium' WHERE thread_id = 400;",
    )
    game = cast(dict[str, object], api.get_discover_game("lc:400")["game"])
    assert game["download"] == {
        "available": False,
        "reason": "Needs LC Plus",
        "download_code": "lc_plus",
    }
    update_setting("lc_plus_mode", "yes")
    game = cast(dict[str, object], api.get_discover_game("lc:400")["game"])
    assert game["download"] == {
        "available": True,
        "reason": "",
        "site": "lc",
        "identities": ["lc:400"],
    }


def test_download_saves_both_forum_threads(tmp_path, monkeypatch) -> None:
    api = _api(
        tmp_path,
        monkeypatch,
        sql="UPDATE lc_threads SET tier = 'Free' WHERE thread_id = 300;",
    )

    def download() -> dict[str, object]:
        game = cast(dict[str, object], api.get_discover_game("f95:100")["game"])
        return cast(dict[str, object], game["download"])

    # "Find LewdCorner threads" is off by default: no LC thread beside F95.
    assert download()["identities"] == ["f95:100"]
    update_setting("lc_enabled", "1")
    # A site that is off is not saved.
    update_setting("sources_off", '["lc"]')
    assert download()["identities"] == ["f95:100"]
    update_setting("sources_off", '["f95"]')
    assert download() == {
        "available": True,
        "reason": "",
        "site": "lc",
        "identities": ["lc:300"],
    }
    update_setting("sources_off", "[]")
    both = download()
    assert both == {
        "available": True,
        "reason": "",
        "site": "f95",
        "identities": ["f95:100", "lc:300"],
    }
    added = api.add_discover_game("f95:100", both["identities"])
    row = cast(dict[str, object], get_game(cast(int, added["game_id"])))
    assert row["f95_url"] == "https://f95zone.to/threads/100/"
    assert row["lc_url"] == "https://lewdcorner.com/threads/300/"
    # The build picker offers both sites.
    sites = download_sites(row, lc_enabled=True, lc_plus=False, catalog_tier="Free")
    assert [item["site"] for item in sites] == ["f95", "lc"]


def test_discover_uses_the_library_games_actual_builds(tmp_path, monkeypatch):
    api = _api(tmp_path, monkeypatch)
    gid = database.add_game("Manual title", "", "https://f95zone.to/threads/100/")
    assert gid is not None
    database.update_game(gid, {"ignored_sources": ["f95:100"]})
    game = api.get_discover_game("f95:100")["game"]
    assert game["library"]["game_id"] == gid
    assert game["download"] == {"available": False, "reason": ""}
    database.update_game(gid, {"ignored_sources": []})
    assert api.get_discover_game("f95:100")["game"]["download"]["site"] == "f95"


def test_download_follows_build_providers(tmp_path, monkeypatch) -> None:
    from core.database import replace_dlsite_purchases
    from core.downloads import credentials

    api = _api(tmp_path, monkeypatch)

    def download(key: str) -> dict[str, object]:
        game = cast(dict[str, object], api.get_discover_game(key)["game"])
        return cast(dict[str, object], game["download"])

    # A DLsite and VNDB game without a purchase: Wishlist only.
    assert download("dlsite:RJ01234567") == {"available": False, "reason": ""}
    # A purchase read on this device, but no stored account: still no build.
    replace_dlsite_purchases([{"workno": "RJ01234567"}])
    assert download("dlsite:RJ01234567")["available"] is False
    monkeypatch.setattr(
        credentials,
        "get",
        lambda key: "cookie" if key == credentials.DLSITE_SESSION else "",
    )
    owned = download("dlsite:RJ01234567")
    assert owned == {
        "available": True,
        "reason": "",
        "site": "dlsite",
        "identities": ["dlsite:RJ01234567"],
    }
    # Download saves only that identity: no forum partner is added.
    added = api.add_discover_game("dlsite:RJ01234567", owned["identities"])
    game_id = cast(int, added["game_id"])
    assert _links(game_id) == {("dlsite", "RJ01234567")}
    assert not cast(dict[str, object], get_game(game_id))["f95_url"]

    # A Ryuugames post offers its builds.
    assert download("ryuugames:5")["site"] == "ryuugames"
    # A site turned off in Settings offers nothing.
    update_setting("sources_off", '["ryuugames"]')
    from core.source_choices import forget_sites_off

    forget_sites_off()
    assert download("ryuugames:5")["available"] is False
    forget_sites_off()


def test_screenshots_use_the_preview_host_and_local_lc_addresses(
    tmp_path, monkeypatch
) -> None:
    api = _api(
        tmp_path,
        monkeypatch,
        sql="""
        UPDATE f95_threads SET screens = '["https://attachments.f95zone.to/2023/01/s.jpg"]'
          WHERE thread_id = 100;
        UPDATE lc_threads SET screens = '["https://lewdcorner.com/attachments/shot-jpg.123/"]'
          WHERE thread_id = 400;
        """,
    )
    f95 = api.get_discover_screenshots("f95:100")
    assert f95["screenshots"] == [
        {
            "thumb": "https://preview.f95zone.to/2023/01/s.jpg",
            "full": "https://attachments.f95zone.to/2023/01/s.jpg",
        }
    ]
    lc = cast(
        list[dict[str, str]], api.get_discover_screenshots("lc:400")["screenshots"]
    )
    assert len(lc) == 1
    assert lc[0]["thumb"].startswith("http://127.0.0.1:8183/lc-images/")
    key = lc[0]["thumb"].rsplit("/", 1)[1]
    assert (
        api.lc_image_keys.get(key) == "https://lewdcorner.com/attachments/shot-jpg.123/"
    )


def test_wishlist_an_f95_game_from_catalog_data(tmp_path, monkeypatch) -> None:
    api = _api(tmp_path, monkeypatch)
    started: list[object] = []
    monkeypatch.setattr(threading.Thread, "start", lambda self: started.append(self))
    result = api.add_discover_game("f95:100")
    assert result["success"] and result["created"] is True
    game_id = cast(int, result["game_id"])
    game = get_game(game_id)
    assert game is not None
    assert game["exe_path"] == ""
    assert game["f95_url"] == "https://f95zone.to/threads/100/"
    assert game["title"] == "Echo Park"
    assert game["version"] == "v0.5"
    assert game["developer"] == "EchoDev"
    assert game["engine"] == "Ren'Py"
    assert game["rating_count"] == 1200
    assert game["thread_completed"]
    # "Use LewdCorner" is off by default: no LC thread. Only the selected
    # identity (the default F95 thread) is saved; store partners stay derived.
    assert not game.get("lc_url")
    assert _links(game_id) == set()
    # No metadata scrape thread.
    assert started == []
    # A second add returns the same game.
    again = api.add_discover_game("f95:100")
    assert again == {"success": True, "game_id": game_id, "created": False}


def test_lc_partner_follows_the_lc_rules(tmp_path, monkeypatch) -> None:
    api = _api(tmp_path, monkeypatch)
    update_setting("lc_enabled", "1")
    # Premium thread without LC Plus: not attached.
    first = api.add_discover_game("f95:100")
    assert not cast(dict[str, object], get_game(cast(int, first["game_id"])))["lc_url"]
    assert api.delete_game(first["game_id"])["success"]
    update_setting("lc_plus_mode", "yes")
    # With LC Plus the Premium partner can be selected; unselected it stays unsaved.
    second = api.add_discover_game("f95:100")
    game = cast(dict[str, object], get_game(cast(int, second["game_id"])))
    assert not game["lc_url"]
    assert api.delete_game(second["game_id"])["success"]
    third = api.add_discover_game("f95:100", ["f95:100", "lc:300"])
    game = cast(dict[str, object], get_game(cast(int, third["game_id"])))
    assert game["lc_url"] == "https://lewdcorner.com/threads/300/"


def test_lc_only_game_keeps_its_thread(tmp_path, monkeypatch) -> None:
    api = _api(tmp_path, monkeypatch)
    result = api.add_discover_game("lc:400")
    game = cast(dict[str, object], get_game(cast(int, result["game_id"])))
    assert game["lc_url"] == "https://lewdcorner.com/threads/400/"
    assert game["title"] == "Only On LC"
    assert not game["f95_url"]


def test_wishlist_a_dlsite_only_game(tmp_path, monkeypatch) -> None:
    api = _api(tmp_path, monkeypatch)
    result = api.add_discover_game("dlsite:RJ01234567")
    game_id = cast(int, result["game_id"])
    game = cast(dict[str, object], get_game(game_id))
    assert game["title"] == "English Title" and game["exe_path"] == ""
    assert _links(game_id) == {("dlsite", "RJ01234567")}


def test_wishlist_a_fanza_only_animesharing_game(tmp_path, monkeypatch) -> None:
    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    api = _api(
        tmp_path,
        monkeypatch,
        sql="""
        INSERT INTO animesharing_threads (thread_id, raw_title, title, maker,
          fanza_codes, url, first_seen, last_seen) VALUES
          (500, 'FANZA game', 'FANZA game', 'Studio', '["d_123456"]',
           'https://www.anime-sharing.com/threads/500/', '2026-01-01', '2026-01-01');
        INSERT INTO game_groups (src, id, group_key) VALUES
          ('animesharing', '500', 'animesharing:500');
        """,
    )
    result = api.add_discover_game("animesharing:500")
    assert result["success"] and result["created"] is True
    game_id = cast(int, result["game_id"])
    game = get_game(game_id)
    assert game is not None and game["exe_path"] == ""
    assert _links(game_id) == {("animesharing", "500")}
    assert api.add_discover_game("animesharing:500") == {
        "success": True,
        "game_id": game_id,
        "created": False,
    }


def test_store_link_match_gets_the_f95_thread_attached(tmp_path, monkeypatch) -> None:
    api = _api(tmp_path, monkeypatch)
    existing = api.add_game(
        "Store game",
        "",
        links=[
            {
                "source": "dlsite",
                "id": "RJ01234567",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01234567.html",
            }
        ],
    )
    assert existing["success"]
    result = api.add_discover_game("f95:100")
    assert result == {"success": True, "game_id": existing["id"], "created": False}
    game = cast(dict[str, object], get_game(cast(int, existing["id"])))
    assert game["f95_url"] == "https://f95zone.to/threads/100/"
    assert _game_count() == 1


def test_wishlist_creates_a_separate_f95_game_with_a_shared_itch_link(
    tmp_path, monkeypatch
) -> None:
    api = _api(tmp_path, monkeypatch, sql=SHARED_ITCH_LINK_SQL)
    first = database.add_game("First", "", "https://f95zone.to/threads/100/")
    database.replace_game_links(
        first, "f95_post", [{"url": "https://dev.itch.io/game-a"}]
    )
    card = cast(dict[str, object], api.get_discover_game("f95:200")["game"])
    assert card["library"] is None

    result = api.add_discover_game("f95:200")
    assert result["success"] and result["created"] is True
    second = cast(int, result["game_id"])
    assert second != first and _game_count() == 2
    game = get_game(second)
    assert game is not None and game["f95_url"] == "https://f95zone.to/threads/200/"
    assert _links(first) == {("itch", "dev/game-a")}
    # The shared itch page is a catalog partner of the add: not saved.
    assert _links(second) == set()
    for thread, game_id in ((100, first), (200, second)):
        card = cast(dict[str, object], api.get_discover_game(f"f95:{thread}")["game"])
        assert card["library"] == {"game_id": game_id, "state": "wishlisted"}


def test_failed_add_leaves_the_library_unchanged(tmp_path, monkeypatch) -> None:
    api = _api(tmp_path, monkeypatch)

    def broken(*_args: object, **_kwargs: object) -> int:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("core.database.add_game", broken)
    result = api.add_discover_game("f95:200")
    assert result == {"success": False, "error": "database is locked"}
    assert _game_count() == 0


def test_discard_removes_only_an_unused_game_discover_created(
    tmp_path, monkeypatch
) -> None:
    api = _api(tmp_path, monkeypatch)
    created = cast(int, api.add_discover_game("f95:200")["game_id"])
    assert api.discard_discover_game(created) == {"success": True, "removed": True}
    assert get_game(created) is None
    # A game Discover did not create.
    own = cast(int, api.add_game("Mine", "")["id"])
    assert api.discard_discover_game(own) == {"success": True, "removed": False}
    assert get_game(own) is not None
    # A game that is no longer wishlisted.
    installed = cast(int, api.add_discover_game("f95:200")["game_id"])
    _ = database.update_game(installed, {"exe_path": "/games/solo/game.exe"})
    assert api.discard_discover_game(installed)["removed"] is False
    assert get_game(installed) is not None
    # A game with a download-queue job.
    queued = cast(int, api.add_discover_game("lc:400")["game_id"])

    class Queue:
        def jobs(self) -> list[QueueJob]:
            return [
                cast(QueueJob, cast(object, type("Job", (), {"game_id": queued})()))
            ]

    monkeypatch.setattr(api._update_downloads, "queue", Queue())
    assert api.discard_discover_game(queued)["removed"] is False
    assert get_game(queued) is not None
    assert api.discard_discover_game("junk") == {
        "success": False,
        "error": "Invalid game ID",
    }


def test_sites_turned_off_hide_games_found_only_on_them(tmp_path, monkeypatch) -> None:
    api = _api(tmp_path, monkeypatch)
    before = cast(list[dict[str, object]], api.search_discover({"limit": 200})["games"])
    single = [game for game in before if len(cast(list[str], game["sites"])) == 1]
    assert single
    site = cast(list[str], single[0]["sites"])[0]
    only_site = {
        game["key"] for game in before if cast(list[str], game["sites"]) == [site]
    }
    update_setting("sources_off", f'["{site}"]')
    after = cast(list[dict[str, object]], api.search_discover({"limit": 200})["games"])
    keys = {game["key"] for game in after}
    assert keys == {game["key"] for game in before} - only_site
    chosen = api.search_discover({"include_sites": [site], "limit": 200})
    assert {
        game["key"] for game in cast(list[dict[str, object]], chosen["games"])
    } == keys


# --- Effective site selection (respect-source-and-network-preferences 3.1) ---


def _wait_ready(api: Api) -> None:
    import time

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if api.discover_index.ready() and api.discover_index.is_current("sha"):
            return
        time.sleep(0.02)
    raise AssertionError("The Discover index was not rebuilt")


def test_site_change_rebuilds_the_index_and_stale_keys_fail(
    tmp_path, monkeypatch
) -> None:
    api = _api(tmp_path, monkeypatch)
    try:
        assert api.get_discover_game("f95:200")["success"] is True
        assert api.save_settings({"sources_off": ["f95"]})["success"] is True
        _wait_ready(api)

        # A preview key of a group that now has only turned-off entries.
        stale = api.get_discover_game("f95:200")
        assert stale["success"] is False and stale["error_code"] == "unknown_game"
        assert api.add_discover_game("f95:200")["error_code"] == "unknown_game"

        # A mixed group shows its enabled entry only, with no F95 action.
        mixed = api.get_discover_game("f95:100")
        game = cast(dict[str, object], mixed["game"])
        assert game["f95_id"] is None and game["sites"] == ["lc"]
        assert "f95" not in {
            str(row.get("site"))
            for row in cast(list[dict[str, object]], game.get("found_on") or [])
        }
        found = api.search_discover({"search": "echo town"})
        assert found["success"] is True and found["total"] == 0

        # A device override changes the index the same way, and clearing it
        # restores the shared selection.
        assert api.save_settings({"sources_off": []})["success"] is True
        _wait_ready(api)
        assert api.get_discover_game("f95:200")["success"] is True
        assert (
            api.save_settings(
                {"sources_override_enabled": True, "sources_off_override": ["f95"]}
            )["success"]
            is True
        )
        _wait_ready(api)
        assert api.get_discover_game("f95:200")["error_code"] == "unknown_game"
        assert api.save_settings({"sources_override_enabled": False})["success"] is True
        _wait_ready(api)
        assert api.get_discover_game("f95:200")["success"] is True
    finally:
        api.source_resolver.shutdown()
        api._download_queue.close()  # pyright: ignore[reportPrivateUsage]


def test_add_from_a_mixed_group_keeps_turned_off_partners_out(
    tmp_path, monkeypatch
) -> None:
    api = _api(tmp_path, monkeypatch)
    try:
        assert api.save_settings({"sources_off": ["f95", "steam"]})["success"] is True
        _wait_ready(api)
        added = api.add_discover_game("dlsite:RJ01234567")
        assert added["success"] is True
        game_id = cast(int, added["game_id"])
        stored = get_game(game_id)
        assert stored is not None and not stored.get("f95_url")
        assert {source for source, _id in _links(game_id)} <= {"dlsite", "vndb"}
    finally:
        api.source_resolver.shutdown()
        api._download_queue.close()  # pyright: ignore[reportPrivateUsage]


def test_preview_lists_identities_and_saves_only_the_selection(
    tmp_path, monkeypatch
) -> None:
    api = _api(tmp_path, monkeypatch)
    card = cast(dict[str, object], api.get_discover_game("f95:100")["game"])
    keys = [
        cast(dict[str, str], item)["key"]
        for item in cast(list[object], card["identities"])
    ]
    assert keys == ["f95:100", "dlsite:RJ01234567", "steam:943700"]
    assert card["selected"] == "f95:100"

    # Store selected: the work is saved without its partner thread.
    result = api.add_discover_game("f95:100", ["dlsite:RJ01234567"])
    assert result["success"] and result["created"] is True
    game = cast(dict[str, object], get_game(cast(int, result["game_id"])))
    assert not game["f95_url"] and not game["lc_url"]
    assert _links(cast(int, result["game_id"])) == {("dlsite", "RJ01234567")}
    assert game["title"] == "Echo Park"

    # The same group again, by any identity: the game itself, no second add.
    again = api.add_discover_game("f95:100", ["steam:943700"])
    assert again == {"success": True, "game_id": result["game_id"], "created": False}
    assert _game_count() == 1


def test_discover_add_refuses_a_selection_outside_the_game(
    tmp_path, monkeypatch
) -> None:
    api = _api(tmp_path, monkeypatch)
    # LC is off, so the LC partner is not eligible.
    refused = api.add_discover_game("f95:100", ["lc:300"])
    assert refused["error_code"] == "not_eligible"
    assert api.add_discover_game("f95:100", "f95:100")["success"] is False
    assert _game_count() == 0


def test_store_link_match_attaches_a_selected_thread_without_partners(
    tmp_path, monkeypatch
) -> None:
    api = _api(tmp_path, monkeypatch)
    existing = api.add_game(
        "Store game",
        "",
        links=[
            {
                "source": "steam",
                "id": "943700",
                "url": "https://store.steampowered.com/app/943700/",
            }
        ],
    )
    result = api.add_discover_game("f95:100", ["f95:100"])
    assert result == {"success": True, "game_id": existing["id"], "created": False}
    game = cast(dict[str, object], get_game(cast(int, existing["id"])))
    assert game["f95_url"] == "https://f95zone.to/threads/100/"
    # The DLsite partner was not saved by the attach.
    assert _links(cast(int, existing["id"])) == {("steam", "943700")}
    assert _game_count() == 1


def test_premium_metadata_stays_out_of_previews_and_drafts_without_access(
    tmp_path, monkeypatch
):
    api = _api(
        tmp_path,
        monkeypatch,
        sql="""
        UPDATE lc_threads SET tier = 'Premium',
            screens = '["https://lewdcorner.com/attachments/shot-jpg.123/"]'
            WHERE thread_id = 400;
        INSERT OR REPLACE INTO lc_thread_details (thread_id, fetched_at, status, overview)
          VALUES (400, '2026-01-01', 'ok', 'Premium story');
    """,
    )
    url = "https://lewdcorner.com/threads/400/"
    try:
        assert not api.get_discover_game("lc:400")["game"].get("overview")
        assert not api.get_discover_screenshots("lc:400")["screenshots"]
        assert not api.lookup_lc_partner(url).get("catalog_entry")
        update_setting("lc_plus_mode", "yes")
        assert api.get_discover_game("lc:400")["game"]["overview"] == "Premium story"
        assert api.get_discover_screenshots("lc:400")["screenshots"]
        assert (
            api.lookup_lc_partner(url)["catalog_entry"]["overview"] == "Premium story"
        )
    finally:
        api.source_resolver.shutdown()


def test_a_discover_add_joins_the_collection_for_new_games(
    tmp_path, monkeypatch
) -> None:
    api = _api(tmp_path, monkeypatch)
    _ = database.create_collection("Inbox")
    update_setting("new_game_collection", "Inbox")
    result = api.add_discover_game("f95:100")
    assert result["success"] and result["created"] is True
    game = next(g for g in database.get_all_games() if g["id"] == result["game_id"])
    assert game["collections"] == ["Inbox"]


# --- For you (add-for-you-sort) --------------------------------------------------


@pytest.fixture
def tagged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Api:
    """A catalog with 100 role-playing games and 100 dating sims; the user has
    six of the role-playing games."""
    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    add_tagged_games(make_catalog(tmp_path))
    api = Api()
    monkeypatch.setattr(api.catalog, "installed_sha256", lambda: "sha")
    assert api.discover_index.ensure(tmp_path / "catalog.db", "sha") is True
    for number in range(1000, 1006):
        _ = _own(number)
    return api


def _own(thread: int) -> int:
    return database.add_game(
        f"Mine {thread}",
        "/games/x",
        f95_url=f"https://f95zone.to/threads/{thread}/",
        tags="rpg, fantasy",
    )


def _for_you(api: Api, **params: object) -> tuple[list[str], object]:
    result = api.search_discover({"sort": "for_you", **params})
    assert result["success"], result
    games = cast(list[dict[str, object]], result["games"])
    return [str(game["key"]) for game in games], result["ranking"]


def _count_rankings(monkeypatch: pytest.MonkeyPatch) -> list[None]:
    made: list[None] = []
    rank = catalog_discover.rank_for_you

    def counted(*args: object, **kwargs: object) -> object:
        made.append(None)
        return rank(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(catalog_discover, "rank_for_you", counted)
    return made


def test_for_you_keeps_its_order_while_the_library_changes(
    tagged: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = _count_rankings(monkeypatch)
    before, token = _for_you(tagged)
    assert token and isinstance(token, str)
    assert tagged.add_discover_game(before[10])["success"]
    # A favorite of the other kind would change a new order.
    liked = _own(2000)
    assert database.update_game(liked, {"is_favorite": True})
    after, same = _for_you(tagged, ranking=token)
    assert same == token and len(made) == 1
    left = [key for key in before if key not in (before[10], "f95:2000")]
    assert after[: len(left)] == left
    # A hidden game leaves too.
    assert tagged.hide_in_discover("game", after[3])["success"]
    assert _for_you(tagged, ranking=token)[0][: len(left) - 1] == [
        key for key in left if key != after[3]
    ]
    # A new search works out the taste of now.
    fresh, other = _for_you(tagged)
    assert other != token and len(made) == 2
    assert fresh[:50] != after[:50]


def test_for_you_works_out_nothing_for_another_sort(
    tagged: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = _count_rankings(monkeypatch)
    monkeypatch.setattr(
        database, "get_library_signals", lambda: pytest.fail("read the signals")
    )
    result = tagged.search_discover({"sort": "rating", "ranking": "x"})
    assert result["success"] and not made
    assert "ranking" not in result and "enough" not in result


@pytest.mark.parametrize("token", ["", "unknown", 5, None, ["a"], {"a": "b"}, True])
def test_for_you_with_an_unknown_token(tagged: Api, token: object) -> None:
    keys, first = _for_you(tagged, ranking=token)
    assert first != token
    liked = _own(2000)
    assert database.update_game(liked, {"is_favorite": True})
    again, second = _for_you(tagged, ranking=token)
    # The taste of now.
    assert again != keys and second not in (first, token)


def test_a_new_filter_uses_the_order_of_an_unchanged_library(
    tagged: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = _count_rankings(monkeypatch)
    keys, token = _for_you(tagged)
    animated, same = _for_you(tagged, include_tags=["animated"])
    assert (len(made), same) == (1, token) and animated != keys
    assert tagged.set_discover_taste("romance", "boost")["success"]
    boosted, other = _for_you(tagged)
    assert (len(made), other != token) == (2, True) and boosted != keys


def test_for_you_says_whether_the_taste_is_known(tagged: Api) -> None:
    assert tagged.search_discover({"sort": "for_you"})["enough"] is True
    for game_id in list(database.get_all_game_ids())[:3]:
        database.delete_game(game_id)
    update_setting(database.STATS_SETTING, "false")
    assert tagged.search_discover({"sort": "for_you"})["enough"] is False


def test_a_new_index_drops_the_rankings(tagged: Api, tmp_path: Path) -> None:
    _, token = _for_you(tagged)
    assert _for_you(tagged, ranking=token)[1] == token
    assert tagged.discover_index.ensure(tmp_path / "catalog.db", "other") is True
    assert _for_you(tagged, ranking=token)[1] != token


def test_removed_games_count_only_while_stats_is_on(tagged: Api) -> None:
    game_id = _own(2001)
    database.update_game(game_id, {"title": "Gone", "tags": "dating sim, romance"})
    session = database.start_play_session(game_id, "1")
    database.record_play_tick(game_id, session, 40 * 3600, True)
    database.delete_game(game_id)
    result = tagged.search_discover({"sort": "for_you", "search": "sim"})
    games = cast(list[dict[str, object]], result["games"])
    assert "f95:2001" not in {game["key"] for game in games}
    assert {"kind": "played", "title": "Gone", "tags": []} in [
        game.get("reason") for game in games
    ]
    token = result["ranking"]

    assert tagged.save_settings({"stats_enabled": False})["success"]
    result = tagged.search_discover(
        {"sort": "for_you", "search": "sim", "ranking": token}
    )
    # The kept order with the title of the removed game is gone.
    assert result["ranking"] != token
    assert "Gone" not in str(result)
    games = cast(list[dict[str, object]], result["games"])
    assert "f95:2001" in {game["key"] for game in games}


def test_for_you_with_a_site_turned_off(tagged: Api) -> None:
    """Until the index is built again, the query leaves the site out."""
    update_setting("sources_off", '["f95"]')
    result = tagged.search_discover({"sort": "for_you"})
    games = cast(list[dict[str, object]], result["games"])
    assert result["success"] and games
    assert all(game["sites"] != ["f95"] for game in games)


def test_for_you_from_two_threads(tagged: Api) -> None:
    _, token = _for_you(tagged)
    answers: list[tuple[list[str], object]] = []

    def search(ranking: object) -> None:
        answers.append(_for_you(tagged, ranking=ranking))

    threads = [
        threading.Thread(target=search, args=(ranking,))
        for ranking in (token, None, token, None)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert len(answers) == 4
    assert all(keys == answers[0][0] for keys, _ in answers)


def test_a_failed_read_is_an_answer(
    tagged: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail() -> None:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(database, "get_library_signals", fail)
    result = tagged.search_discover({"sort": "for_you"})
    assert result["success"] is False and "disk I/O" in str(result["error"])


# --- The start date of "New games" ------------------------------------------

DAY_2, DAY_3 = "2026-01-02T06:00:22Z", "2026-01-03T06:00:22Z"


def _start() -> str | None:
    return database.get_setting("discover_seen_start")


def _install(api: Api, sha: str, sql: str) -> None:
    with closing(sqlite3.connect(api.catalog.catalog_path)) as conn, conn:
        _ = conn.executescript(sql)
    assert api.discover_index.ensure(api.catalog.catalog_path, sha) is True


def test_the_first_index_sets_the_start_date_once(tmp_path, monkeypatch) -> None:
    api = _api(tmp_path, monkeypatch)
    assert _start() == FIRST_SEEN
    assert api.search_discover({"new_only": True})["total"] == 0
    # The next catalog and the next start do not move it.
    _install(
        api, "2", f"UPDATE f95_threads SET first_seen = '{DAY_2}' WHERE thread_id = 200"
    )
    assert _start() == FIRST_SEEN
    assert api.discover_index.ensure(api.catalog.catalog_path, "2") is False
    assert _start() == FIRST_SEEN
    assert api.search_discover({"new_only": True})["total"] == 1


def test_a_catalog_without_dates_sets_no_start_date(tmp_path, monkeypatch) -> None:
    tables = ("f95_threads", "lc_threads", "dlsite_works", "vndb_vns", "ryuu_posts")
    api = _api(
        tmp_path,
        monkeypatch,
        sql="".join(f"UPDATE {table} SET first_seen = '';" for table in tables),
    )
    assert _start() is None
    assert api.get_discover_status()["dates"] is False
    # The first catalog with dates does.
    _install(api, "2", f"UPDATE f95_threads SET first_seen = '{DAY_2}'")
    assert _start() == DAY_2
    assert api.get_discover_status()["dates"] is True


def test_a_synced_date_wins_over_a_later_start_date(tmp_path, monkeypatch) -> None:
    api = _api(
        tmp_path,
        monkeypatch,
        sql=f"UPDATE f95_threads SET first_seen = '{DAY_3}' WHERE thread_id = 200;"
        + f"UPDATE lc_threads SET first_seen = '{DAY_2}' WHERE thread_id = 400;",
    )
    assert _start() == DAY_3
    assert api.search_discover({"new_only": True})["total"] == 0
    update_setting("discover_seen_until", FIRST_SEEN)
    result = api.search_discover({"new_only": True, "sort": "added"})
    assert [game["key"] for game in result["games"]] == ["f95:200", "lc:400"]
    assert result["added"] == {"since": FIRST_SEEN, "until": DAY_3, "any": True}


def test_a_start_date_that_cannot_be_stored_stops_nothing(
    tmp_path, monkeypatch
) -> None:
    api = _api(tmp_path, monkeypatch)
    update_setting("discover_seen_start", "")
    requested: list[str] = []
    monkeypatch.setattr(api.match_review, "request", requested.append)

    def fail(*_args: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(database, "update_setting", fail)
    api._on_discover_index_ready()
    assert len(requested) == 1
    # Without a date, no game is new.
    assert api.search_discover({"new_only": True})["total"] == 0

# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from core.store_links import coerce_store_links, parse_store_link


@pytest.mark.parametrize(
    "case",
    json.loads((Path(__file__).parent / "fixtures/store_links.json").read_text()),
)
def test_store_link_url_rules(case):
    link = parse_store_link(case["url"])
    if case["source"] is None:
        assert link is None
    else:
        assert link is not None
        assert (link["source"], link["id"]) == (case["source"], case["id"])
        assert not urlsplit(link["url"]).fragment
        assert parse_store_link(link["url"]) == link


def test_coerce_links_normalizes_ids_and_collapses_duplicates():
    url = "https://www.dlsite.com/maniax/work/=/product_id/RJ123.html"
    assert coerce_store_links(
        [
            {"source": "steam", "id": "999", "url": url},
            {"url": url + "?locale=en_US"},
            {"url": "javascript:alert(1)"},
            None,
        ]
    ) == [{"source": "dlsite", "id": "RJ123", "url": url}]
    assert coerce_store_links(None) == []


def test_lc_thread_is_not_stored_as_a_link(tmp_path, monkeypatch):
    from core import database

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()

    game = database.add_game("LC game", "")
    assert game is not None
    database.replace_game_links(
        game,
        "page",
        [
            {"url": "https://www.lewdcorner.com/threads/game.123/#post-1"},
            {"url": "https://vndb.org/v123"},
        ],
    )
    assert [link["source"] for link in database.get_game_links(game)] == ["vndb"]


@pytest.mark.parametrize(
    "url",
    [
        "https://www.anime-sharing.com/threads/some-title-rj01748604.2144998/",
        "https://anime-sharing.com/threads/2144998/",
        "https://www.anime-sharing.com/threads/2144998",
        "http://www.anime-sharing.com/threads/some-title.2144998/page-3#post-1",
    ],
)
def test_anime_sharing_thread_url_variants_give_one_id(url):
    assert parse_store_link(url) == {
        "source": "animesharing",
        "id": "2144998",
        "url": "https://www.anime-sharing.com/threads/2144998/",
    }


@pytest.mark.parametrize(
    "url",
    [
        "https://www.anime-sharing.com/forums/hentai-games.38/",
        "https://www.anime-sharing.com/members/lazymuffin.183764/",
        "https://www.anime-sharing.com/",
    ],
)
def test_anime_sharing_forum_and_member_pages_stay_other_links(url):
    link = parse_store_link(url)
    assert link is not None and link["source"] == "other"


def test_anime_sharing_other_link_from_an_older_backup_becomes_a_thread_link():
    # wLib 1.1.0 exports an Anime-Sharing thread as an `other` link.
    links = coerce_store_links(
        [
            {
                "source": "other",
                "id": "https://www.anime-sharing.com/threads/2144998/",
                "url": "https://www.anime-sharing.com/threads/2144998/",
            }
        ]
    )
    assert [(link["source"], link["id"]) for link in links] == [
        ("animesharing", "2144998")
    ]


def test_anime_sharing_is_matchable_and_buildable_from_its_id():
    from core.store_links import MATCHABLE_SOURCES, link_from_id

    assert "animesharing" in MATCHABLE_SOURCES
    link = link_from_id("animesharing", "2144998")
    assert link is not None and link["url"].endswith("/threads/2144998/")
    assert link_from_id("animesharing", "abc") is None


@pytest.mark.parametrize(
    ("source", "identity"),
    [
        ("itch", "some-creator/some_game"),
        ("fanza", "d_123456"),
        ("dlsite", "RJ01234567"),
        ("steam", "1234560"),
        ("vndb", "v9876"),
        ("ryuugames", "169625"),
        ("animesharing", "2144998"),
    ],
)
def test_a_link_built_from_an_id_has_that_id(source, identity):
    from core.store_links import link_from_id

    link = link_from_id(source, identity)
    assert link is not None and (link["source"], link["id"]) == (source, identity)
    assert parse_store_link(link["url"]) == link


@pytest.mark.parametrize(
    ("source", "identity"),
    [
        ("itch", "creator"),
        ("itch", "creator/game/devlog"),
        ("steam", "1234560/x"),
        ("vndb", "r1234"),
        ("other", "https://example.com/game"),
    ],
)
def test_no_link_is_built_from_a_wrong_id(source, identity):
    from core.store_links import link_from_id

    assert link_from_id(source, identity) is None


def test_parse_store_link_returns_a_new_dict_each_call():
    # The parse is cached; a caller that changes its result must not change
    # what the next call returns.
    url = "https://store.steampowered.com/app/4242/Some_Game/"
    first = parse_store_link(url)
    assert first == {
        "source": "steam",
        "id": "4242",
        "url": url,
    }
    first["id"] = "changed"
    first["url"] = "https://example.com/"
    second = parse_store_link(url)
    assert second == {
        "source": "steam",
        "id": "4242",
        "url": url,
    }
    assert second is not first
    assert parse_store_link("https://store.steampowered.com/search/") is None


def test_thread_identity_cache_keeps_results_equal():
    from core.sources.identity import thread_identity

    first = thread_identity("f95", "https://f95zone.to/threads/name.123/post-5")
    second = thread_identity("f95", "https://f95zone.to/threads/name.123/post-5")
    assert first == second and first is not None and first.external_id == "123"
    assert thread_identity("f95", None) is None
    assert thread_identity("lc", "  ") is None

# SPDX-License-Identifier: GPL-3.0-or-later
"""The shared Add game input: `lookup_add_game_input` and its parser."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from core.add_game_lookup import input_kind, rank_cards, split_lines, work_code_link
from core.api import Api
from core.api_mixins.base import (
    SOURCES_RESOLVED_ONCE_SETTING,
    SOURCE_TAGS_MERGED_ONCE_SETTING,
)
from core.catalog import CatalogClient
from core.database import add_game, init_db, update_setting
from core.source_choices import forget_sites_off
from tests.test_api_game_match import _write_index


@pytest.fixture(autouse=True)
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("core.database.DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    init_db()
    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    monkeypatch.setattr(
        CatalogClient, "start_background", lambda self, force=False: True
    )
    forget_sites_off()
    yield
    forget_sites_off()


def _api(monkeypatch: pytest.MonkeyPatch) -> Api:
    api = Api()
    monkeypatch.setattr(api.catalog, "installed_sha256", lambda: "sha")
    _write_index(api.discover_index.path)
    return api


def _sites_off(*sites: str) -> None:
    update_setting("sources_off", "[" + ", ".join(f'"{s}"' for s in sites) + "]")
    forget_sites_off()


# --- Parser ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("", "empty"),
        ("   ", "empty"),
        ("https://f95zone.to/threads/1/", "url"),
        ("f95zone.to/threads/game.12/", "url"),
        ("www.example.com", "url"),
        ("example.com/page", "url"),
        ("RJ123456", "code"),
        ("rj01234567", "code"),
        ("VJ012345", "code"),
        ("v17", "code"),
        ("RJ12", "text"),
        ("v0", "text"),
        ("vv1", "text"),
        ("Eternum", "text"),
        ("Eternum v0.8", "text"),
    ],
)
def test_input_kind_order(text: str, kind: str) -> None:
    assert input_kind(text) == kind


def test_split_lines_and_one_line_of_urls() -> None:
    assert split_lines("a\n\n b \n") == ["a", "b"]
    assert split_lines("https://a.com/x https://b.com/y") == [
        "https://a.com/x",
        "https://b.com/y",
    ]
    # Words of a title stay one line.
    assert split_lines("Alpha Quest") == ["Alpha Quest"]


def test_work_codes_make_exact_links() -> None:
    assert work_code_link("rj01234567") == {
        "source": "dlsite",
        "id": "RJ01234567",
        "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01234567.html",
    }
    assert work_code_link("V17") == {
        "source": "vndb",
        "id": "v17",
        "url": "https://vndb.org/v17",
    }
    assert work_code_link("Eternum") is None


def test_rank_cards_puts_exact_and_prefix_titles_first() -> None:
    cards: list[dict[str, object]] = [
        {"title": "The Alpha Remake"},
        {"title": "Alpha Quest"},
        {"title": "alpha"},
    ]
    assert [c["title"] for c in rank_cards("Alpha", cards)] == [
        "alpha",
        "Alpha Quest",
        "The Alpha Remake",
    ]


# --- Bridge ------------------------------------------------------------------


def test_rejects_non_string_query(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _api(monkeypatch)
    result = api.lookup_add_game_input(["x"])
    assert result["success"] is False
    assert result["error_code"] == "invalid_query"


def test_empty_query(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _api(monkeypatch)
    assert api.lookup_add_game_input("  ") == {
        "success": True,
        "catalog": "ready",
        "kind": "empty",
    }


def test_text_search_returns_capped_candidates_with_library_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _api(monkeypatch)
    game_id = add_game("Eternum", "", "https://f95zone.to/threads/1002/")
    result = api.lookup_add_game_input("Eternum")
    assert result["kind"] == "text"
    results = cast(list[dict[str, object]], result["results"])
    assert [r["title"] for r in results] == ["Eternum"]
    assert results[0]["library"] == {"game_id": game_id, "state": "wishlisted"}
    assert results[0]["key"] == "g:eternum"
    # Each result is a match candidate: selectable identities, one default.
    keys = [i["key"] for i in cast(list[dict[str, str]], results[0]["identities"])]
    assert "f95:1002" in keys
    assert results[0]["selected"] in keys

    many = api.lookup_add_game_input("Alpha Quest")
    assert len(cast(list[object], many["results"])) == 4


def test_text_search_needs_two_characters(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _api(monkeypatch)
    assert api.lookup_add_game_input("E")["results"] == []


def test_exact_code_comes_before_title_guesses(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _api(monkeypatch)
    result = api.lookup_add_game_input("rj01111111")
    assert result["kind"] == "identity"
    identity = cast(dict[str, object], result["identity"])
    assert identity["key"] == "dlsite:RJ01111111"
    assert identity["label"] == "DLsite"
    assert identity["enabled"] is True
    candidate = cast(dict[str, object], result["candidate"])
    assert candidate["key"] == "g:celsector"
    # The code that found the group is the default selection.
    assert candidate["selected"] == "dlsite:RJ01111111"
    assert "results" not in result


def test_code_not_in_catalog_still_identifies_the_site(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _api(monkeypatch)
    result = api.lookup_add_game_input("RJ09999999")
    assert result["kind"] == "identity"
    assert result["candidate"] is None
    assert cast(dict[str, object], result["identity"])["id"] == "RJ09999999"


def test_recognized_url_reports_existing_library_game(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _api(monkeypatch)
    game_id = add_game("CelSector", "", "https://f95zone.to/threads/1001/")
    result = api.lookup_add_game_input("https://f95zone.to/threads/celsector.1001/")
    assert result["kind"] == "identity"
    identity = cast(dict[str, object], result["identity"])
    assert identity["key"] == "f95:1001"
    assert identity["url"] == "https://f95zone.to/threads/celsector.1001/"
    assert result["existing"] == {"id": game_id, "title": "CelSector"}


def test_steam_url_selects_steam_in_its_group(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _api(monkeypatch)
    result = api.lookup_add_game_input("https://store.steampowered.com/app/555001/")
    candidate = cast(dict[str, object], result["candidate"])
    assert candidate["selected"] == "steam:555001"


def test_unknown_host_is_a_bookmark_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _api(monkeypatch)
    result = api.lookup_add_game_input("https://devblog.example.org/game?x=1")
    assert result["kind"] == "bookmark"
    assert result["bookmark"] == {
        "url": "https://devblog.example.org/game?x=1",
        "host": "devblog.example.org",
    }


def test_unsupported_page_of_known_site(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _api(monkeypatch)
    result = api.lookup_add_game_input("https://f95zone.to/members/someone.5/")
    assert result["kind"] == "unsupported"
    assert result["error_code"] == "malformed_known_site"
    bad = api.lookup_add_game_input("javascript://alert(1)")
    assert bad["kind"] == "invalid"


def test_site_turned_off_is_recognized_but_not_offered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _api(monkeypatch)
    _sites_off("dlsite")
    result = api.lookup_add_game_input("RJ01111111")
    identity = cast(dict[str, object], result["identity"])
    assert identity["enabled"] is False
    assert result["error_code"] == "site_off"
    assert result["candidate"] is None
    # A result found on other sites leaves the turned-off one out.
    text = api.lookup_add_game_input("CelSector")
    candidate = cast(list[dict[str, object]], text["results"])[0]
    sites = {i["site"] for i in cast(list[dict[str, str]], candidate["identities"])}
    assert "dlsite" not in sites
    assert "dlsite" not in cast(list[str], candidate["sites"])


def test_catalog_off_and_not_ready_keep_identities(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = Api()  # no index written: not ready
    not_ready = api.lookup_add_game_input("Eternum")
    assert not_ready == {
        "success": True,
        "catalog": "not_ready",
        "kind": "text",
        "results": [],
    }
    update_setting("catalog_enabled", "0")
    off = api.lookup_add_game_input("https://f95zone.to/threads/1002/")
    assert off["catalog"] == "off"
    assert off["kind"] == "identity"
    assert off["candidate"] is None
    assert api.lookup_add_game_input("Eternum")["results"] == []


def test_multi_line_paste_reports_each_row(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _api(monkeypatch)
    owner = add_game("Eternum", "", "https://f95zone.to/threads/1002/")
    result = api.lookup_add_game_input(
        "\n".join(
            [
                "https://store.steampowered.com/app/555001/",
                "https://f95zone.to/threads/1002/",
                "https://store.steampowered.com/app/555001",
                "https://devblog.example.org/x",
                "Some title",
                "v17",
            ]
        )
    )
    assert result["kind"] == "multi"
    rows = cast(list[dict[str, object]], result["rows"])
    assert [r["kind"] for r in rows] == [
        "identity",
        "identity",
        "repeat",
        "bookmark",
        "invalid",
        "identity",
    ]
    assert rows[1]["existing"] == {"id": owner, "title": "Eternum"}
    assert rows[2]["repeat_of"] == 0
    assert rows[4]["error_code"] == "not_a_link"
    assert [r["index"] for r in rows] == list(range(6))
    assert result["truncated"] is False


def test_multi_line_paste_caps_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _api(monkeypatch)
    text = "\n".join(f"https://vndb.org/v{n}" for n in range(1, 61))
    result = api.lookup_add_game_input(text)
    assert len(cast(list[object], result["rows"])) == 50
    assert result["truncated"] is True


def test_lookup_sends_no_web_request(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _api(monkeypatch)

    def refuse(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("the lookup must stay local")

    monkeypatch.setattr("urllib.request.urlopen", refuse)
    monkeypatch.setattr("urllib.request.OpenerDirector.open", refuse)
    for text in [
        "Eternum",
        "https://www.ryuugames.com/some-slug/",
        "https://f95zone.to/threads/1/\nhttps://vndb.org/v2",
    ]:
        assert api.lookup_add_game_input(text)["success"] is True


def test_vj_code_is_a_dlsite_work_not_a_vndb_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _api(monkeypatch)
    result = api.lookup_add_game_input("vj012345")
    assert result["kind"] == "identity"
    assert cast(dict[str, str], result["identity"])["key"] == "dlsite:VJ012345"


def test_direct_lc_does_not_select_another_site_when_discovery_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    update_setting("lc_enabled", "0")
    api = _api(monkeypatch)
    result = api.lookup_add_game_input("https://lewdcorner.com/threads/2001/")
    assert cast(dict[str, str], result["identity"])["key"] == "lc:2001"
    # A direct URL can still be saved independently of automatic LC discovery.
    assert result["candidate"] is None


def test_exact_title_wins_before_the_suggestion_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sqlite3
    from contextlib import closing

    api = _api(monkeypatch)
    with closing(sqlite3.connect(api.discover_index.path)) as conn, conn:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(games)")]
        fields = [
            {
                "key": "?",
                "title": "'Return of CelSector'",
                "sort_title": "'return of celsector'",
                "score": "5",
                "f95_id": "?",
            }.get(col, col)
            for col in columns
        ]
        conn.executemany(
            f"INSERT INTO games SELECT {','.join(fields)} FROM games WHERE key = 'g:celsector'",
            [(f"extra{i}", 9000 + i) for i in range(80)],
        )
    found = api.lookup_add_game_input("CelSector")
    assert cast(list[dict[str, object]], found["results"])[0]["key"] == "g:celsector"


def test_hidden_list_does_not_change_add_game_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _api(monkeypatch)
    queries = ("CelSector", "e", "RJ01111111", "devc")
    before = [api.lookup_add_game_input(text) for text in queries]
    assert cast(list[object], before[0]["results"])
    assert api.hide_in_discover("game", "g:celsector")["success"]
    assert api.hide_in_discover("developer", "Caribdis")["success"]
    assert api.search_discover({"search": "CelSector"})["total"] == 0
    assert [api.lookup_add_game_input(text) for text in queries] == before

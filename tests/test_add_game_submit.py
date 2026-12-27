# SPDX-License-Identifier: GPL-3.0-or-later
"""`add_game` rechecks of the Add game dialog: request IDs, chosen links, blanks."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest

from core.api import Api
from core.api_mixins.base import (
    SOURCES_RESOLVED_ONCE_SETTING,
    SOURCE_TAGS_MERGED_ONCE_SETTING,
)
from core.api_mixins.library import _ADD_REQUESTS  # pyright: ignore[reportPrivateUsage]
from core.catalog import CatalogClient
from core.database import get_all_games, get_game, init_db, update_setting
from core.source_choices import forget_sites_off
from core.sources.resolve import apply_choice
from core.thread_details import BASELINE_COLUMN
from tests.test_api_game_match import _write_index


@pytest.fixture(autouse=True)
def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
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


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> Api:
    api = Api()
    monkeypatch.setattr(api.catalog, "installed_sha256", lambda: "sha")
    _write_index(api.discover_index.path)
    return api


def _sites_off(*sites: str) -> None:
    update_setting("sources_off", json.dumps(list(sites)))
    forget_sites_off()


def _add(api: Api, title: str = "Title only", **kwargs: object) -> dict[str, object]:
    return api.add_game(title, "", fetch_metadata=False, **kwargs)  # pyright: ignore[reportArgumentType]


# --- Request IDs --------------------------------------------------------------


def test_a_repeated_submit_adds_one_game(api: Api) -> None:
    first = _add(api, request_id="draft-1")
    assert first["success"] is True
    again = _add(api, request_id="draft-1")
    assert again["success"] is True
    assert again["id"] == first["id"]
    assert again["repeated"] is True
    assert len(get_all_games()) == 1
    # Another draft with the same title is a separate entry.
    other = _add(api, request_id="draft-2")
    assert other["id"] != first["id"]
    assert len(get_all_games()) == 2
    # Without an ID nothing is remembered.
    _ = _add(api)
    _ = _add(api)
    assert len(get_all_games()) == 4


def test_a_failed_submit_can_be_sent_again(api: Api) -> None:
    failed = _add(api, "", request_id="row-3")
    assert failed["error_code"] == "invalid_title"
    fixed = _add(api, "Row three", request_id="row-3")
    assert fixed["success"] is True
    assert len(get_all_games()) == 1


def test_a_submit_still_running_is_refused(api: Api) -> None:
    assert _ADD_REQUESTS.begin("busy-1") is None
    try:
        result = _add(api, request_id="busy-1")
        assert result["error_code"] == "add_in_progress"
        assert get_all_games() == []
    finally:
        _ADD_REQUESTS.finish("busy-1", {})


def test_a_deleted_game_does_not_block_its_request_id(api: Api) -> None:
    first = _add(api, request_id="gone-1")
    assert api.delete_game(first["id"])["success"] is True
    again = _add(api, request_id="gone-1")
    assert again["success"] is True
    assert "repeated" not in again


@pytest.mark.parametrize("bad", [5, "x" * 101, "with space", "a/b", ["id"]])
def test_request_id_is_checked(api: Api, bad: object) -> None:
    result = _add(api, request_id=bad)
    assert result["error_code"] == "invalid_request_id"
    assert get_all_games() == []


# --- Chosen identities --------------------------------------------------------


def test_a_chosen_site_turned_off_before_submit_is_refused(api: Api) -> None:
    url = "https://www.dlsite.com/maniax/work/=/product_id/RJ09999999.html"
    _sites_off("dlsite")
    result = _add(api, links=[url], entered_identities=["dlsite:RJ09999999"])
    assert result["error_code"] == "site_off"
    assert result["site"] == "dlsite"
    assert get_all_games() == []
    # Older callers that send no chosen identities are unchanged.
    assert _add(api, links=[url])["success"] is True


def test_a_chosen_identity_missing_from_the_submit_is_stale(api: Api) -> None:
    result = _add(
        api,
        links=["https://vndb.org/v17"],
        entered_identities=["vndb:v17", "steam:42"],
    )
    assert result["error_code"] == "stale_selection"
    assert get_all_games() == []
    ok = _add(
        api, f95_url="https://f95zone.to/threads/77/", entered_identities=["f95:77"]
    )
    assert ok["success"] is True


@pytest.mark.parametrize("bad", ["f95:1", [1], ["no-colon"], ["x:" + "1" * 400]])
def test_entered_identities_are_checked(api: Api, bad: object) -> None:
    result = _add(api, entered_identities=bad)
    assert result["error_code"] == "invalid_entered_identities"


def test_a_stale_catalog_selection_is_refused(api: Api) -> None:
    lookup = api.lookup_add_game_input("RJ01111111")
    candidate = cast(dict[str, object], lookup["candidate"])
    url = "https://www.dlsite.com/maniax/work/=/product_id/RJ01111111.html"
    selection = {"key": candidate["key"], "selected": ["dlsite:RJ01111111"]}
    _sites_off("dlsite")
    result = _add(api, "CelSector", links=[url], catalog_match=selection)
    assert result["error_code"] == "stale_match"
    assert get_all_games() == []


def test_a_double_submit_of_a_catalog_choice_adds_one_game(api: Api) -> None:
    url = "https://store.steampowered.com/app/555001/"
    selection = {"key": "g:celsector", "selected": ["steam:555001"]}
    kwargs: dict[str, object] = {
        "links": [url],
        "catalog_match": selection,
        "entered_identities": ["steam:555001"],
        "request_id": "draft-steam",
    }
    first = _add(api, "CelSector", **kwargs)
    second = _add(api, "CelSector", **kwargs)
    assert first["success"] is True
    assert second["id"] == first["id"]
    assert len(get_all_games()) == 1
    # A new draft of the same work is a duplicate, not a second game.
    third = _add(api, "CelSector", **{**kwargs, "request_id": "draft-other"})
    assert third["success"] is False


# --- Deliberate blanks --------------------------------------------------------


def test_a_cleared_field_stays_empty_after_the_add(api: Api) -> None:
    result = _add(
        api,
        "Indie",
        cleared_fields={"developer": "Catalog Dev", "tags": "a, b", "rating": "4.5/5"},
    )
    game = get_game(cast(int, result["id"]))
    assert game is not None
    assert game["developer"] == ""
    assert game["tags"] == ""
    assert bool(game["tags_user_edited"]) is True
    baseline = json.loads(str(game[BASELINE_COLUMN]))
    assert baseline["developer"] == "Catalog Dev"
    # A later source value does not fill the cleared developer.
    assert "developer" not in apply_choice(game, {"developer": "Page Dev"})
    # A field that was not cleared is still filled.
    assert apply_choice(game, {"engine": "Ren'Py"})["engine"] == "Ren'Py"


@pytest.mark.parametrize(
    "bad", ["developer", ["developer"], {"publisher": "x"}, {"developer": 1}]
)
def test_cleared_fields_are_checked(api: Api, bad: object) -> None:
    result = _add(api, cleared_fields=bad)
    assert result["error_code"] == "invalid_cleared_fields"
    assert get_all_games() == []


def test_explicit_links_recheck_the_actual_provider_and_same_site_conflicts(
    api: Api,
) -> None:
    _sites_off("vndb")
    refused = _add(api, links=["https://vndb.org/v17"], entered_identities=["VNDB:v17"])
    assert refused["success"] is False
    _sites_off()
    refused = _add(
        api,
        links=["https://vndb.org/v17", "https://vndb.org/v18"],
        entered_identities=["vndb:v17", "vndb:v18"],
    )
    assert refused["success"] is False
    assert get_all_games() == []


def test_remote_lc_version_is_not_an_installed_version(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "core.game_lookup.lc_thread_entries",
        lambda ids: {i: {"version": "2.1"} for i in ids},
    )
    result = api.add_game(
        "Local copy",
        "/games/test/game.exe",
        lc_url="https://lewdcorner.com/threads/2001/",
        entered_identities=["lc:2001"],
        fetch_metadata=False,
    )
    assert result["success"] is True
    row = get_game(cast(int, result["id"]))
    assert row is not None and not row["version"]


# --- Collections --------------------------------------------------------------


@pytest.fixture
def sorted_api(api: Api) -> Api:
    """Collections "Inbox" (chosen for new games), "Backlog" and "Best of"."""
    for name in ("Inbox", "Backlog", "Best of"):
        assert api.create_collection(name)["success"]
    update_setting("new_game_collection", "Inbox")
    return api


def _members(game_id: object) -> object:
    return next(g for g in get_all_games() if g["id"] == game_id)["collections"]


@pytest.mark.parametrize(
    ("sent", "expected"),
    [
        ({}, ["Inbox"]),
        ({"collections": None}, ["Inbox"]),
        ({"collections": []}, []),
        ({"collections": ["best OF", "Backlog", "Backlog"]}, ["Best of", "Backlog"]),
    ],
)
def test_a_new_game_gets_the_ticked_collections(
    sorted_api: Api, sent: dict[str, object], expected: list[str]
) -> None:
    result = _add(sorted_api, **sent)
    assert result["success"] is True
    assert _members(result["id"]) == expected


@pytest.mark.parametrize("bad", ["Backlog", {"Backlog": True}, [1], ["Backlog", None]])
def test_collections_are_checked(sorted_api: Api, bad: object) -> None:
    result = _add(sorted_api, collections=bad)
    assert result["error_code"] == "invalid_collections"
    assert get_all_games() == []


def test_an_unknown_collection_adds_no_game_and_can_be_sent_again(
    sorted_api: Api,
) -> None:
    result = _add(sorted_api, collections=["Backlog", "Gone"], request_id="draft-c")
    assert result["error_code"] == "unknown_collection"
    assert result["collection"] == "Gone"
    assert "Gone" in str(result["error"])
    assert get_all_games() == []

    first = _add(sorted_api, collections=["Backlog"], request_id="draft-c")
    assert _members(first["id"]) == ["Backlog"]
    # A retry of the same request returns the first result and changes nothing.
    again = _add(sorted_api, collections=["Best of"], request_id="draft-c")
    assert again["repeated"] is True and again["id"] == first["id"]
    assert _members(first["id"]) == ["Backlog"]


@pytest.mark.parametrize(
    ("sent", "expected"),
    [
        ({}, ["Backlog"]),
        ({"collections": []}, ["Backlog"]),
        ({"collections": ["Inbox"]}, ["Backlog"]),
        ({"collections": ["Inbox", "Best of", "Backlog"]}, ["Backlog", "Best of"]),
    ],
)
@pytest.mark.parametrize("site", ["f95", "lc"])
def test_an_attached_game_only_gains_the_collections_ticked_by_hand(
    sorted_api: Api,
    monkeypatch: pytest.MonkeyPatch,
    site: str,
    sent: dict[str, object],
    expected: list[str],
) -> None:
    link = {"url": "https://www.dlsite.com/maniax/work/=/product_id/RJ123.html"}
    thread = "https://f95zone.to/threads/101/"
    if site == "f95":
        existing = _add(sorted_api, "Work", links=[link], collections=["Backlog"])
        result = _add(sorted_api, "Page", f95_url=thread, links=[link], **sent)
    else:
        monkeypatch.setattr("core.game_lookup.f95_for_lc", lambda _lc_id: "101")
        existing = _add(sorted_api, "Work", f95_url=thread, collections=["Backlog"])
        lc_url = "https://lewdcorner.com/threads/21/"
        result = _add(sorted_api, "Page", lc_url=lc_url, **sent)
        assert result["attached_lc"] is True
    assert result["success"] is True and result["attached"] is True
    assert result["id"] == existing["id"]
    assert _members(existing["id"]) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "steam:1",
        [1],
        ["unknown:1"],
        ["f95:123"],
        ["lc:123"],
        ["steam:x"],
        ["steam:1"] * 101,
    ],
)
def test_invalid_preview(api: Api, raw: object) -> None:
    assert api.get_add_game_values(raw)["error_code"] == "invalid_identities"


def test_preview_without_catalog(api: Api) -> None:
    assert api.get_add_game_values(["dlsite:RJ01077714"]) == {
        "success": True,
        "values": {},
    }


@pytest.mark.parametrize("bad", ["tag", [False], [""], ["a,b"], ["a"] * 501])
def test_invalid_site_tags(api: Api, bad: object) -> None:
    assert _add(api, site_tags=bad)["error_code"] == "invalid_site_tags"
    assert not get_all_games()


@pytest.mark.parametrize("mode", ["edited", "unedited", "cleared", "omitted"])
def test_site_tag_edits(api: Api, tmp_path: Path, mode: str) -> None:
    from contextlib import closing
    from tests.test_source_tags_catalog import _write_catalog
    from core.sources.service import resolve_games

    with closing(_write_catalog(tmp_path / "catalog.db")) as catalog:
        fields: dict[str, object] = {}
        if mode == "edited":
            fields.update(tags="outdoor, personal", site_tags=["netorare", "outdoor"])
        elif mode == "cleared":
            fields.update(cleared_fields={"tags": "netorare, outdoor"})
        elif mode == "unedited":
            fields.update(site_tags=[])
        result = _add(
            api,
            links=["https://www.dlsite.com/maniax/work/=/product_id/RJ02.html"],
            **fields,
        )
        assert result["success"], result
        gid = int(str(result["id"]))
        if mode != "edited":
            assert not get_all_games()[0]["tag_edits"]
        for _ in range(2):
            resolve_games([gid])
            row = get_game(gid)
            assert row
            expected = {"edited": "outdoor, personal", "cleared": ""}.get(
                mode, "netorare, outdoor"
            )
            assert row["tags"] == expected
            assert bool(row["tags_user_edited"]) == (mode == "cleared")
        catalog.execute(
            "UPDATE dlsite_works SET genres_en='[\"Cuckoldry (Netorare)\"]' WHERE product_id='RJ02'"
        )
        catalog.commit()
        resolve_games([gid])
        row = get_game(gid)
        assert row and row["tags"] == {"edited": "personal", "cleared": ""}.get(
            mode, "netorare"
        )


def test_attach_ignores_site_tags(api: Api) -> None:
    links = ["https://www.dlsite.com/maniax/work/=/product_id/RJ123.html"]
    _add(api, links=links, tags="original")
    result = _add(
        api, links=links, f95_url="https://f95zone.to/threads/101/", site_tags="invalid"
    )
    assert result["attached"]
    assert get_all_games()[0]["tags"] == "original"

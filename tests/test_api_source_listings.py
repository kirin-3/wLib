# SPDX-License-Identifier: GPL-3.0-or-later
"""Listing choices through the bridge (support-multiple-source-listings)."""

from contextlib import closing

import pytest

from catalog_server.groups import rebuild_groups
from catalog_server.links import rebuild_links
from catalog_server.store import CatalogStore
from core import database, lewdcorner_plus
from core.api import Api
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)
from core.catalog import CATALOG_FILE, CatalogClient
from core.catalog_discover import build_index
from core.library_backup import (
    SECTION_METADATA,
    apply_library_backup,
    build_library_backup,
)
from core.store_links import link_from_id

NOW = "2026-12-19T00:00:00Z"
F95_URL = "https://f95zone.to/threads/game.7/"


def _thread(store, thread_id, codes, language=None, title="t"):
    store.upsert(
        "animesharing_threads",
        "thread_id",
        [
            {
                "thread_id": thread_id,
                "raw_title": title,
                "title": title,
                "maker": "Maker",
                "dlsite_codes": list(codes),
                "fanza_codes": [],
                "language": language,
                "url": f"https://www.anime-sharing.com/threads/{thread_id}/",
            }
        ],
        NOW,
    )


def _f95(store, thread_id, codes, title):
    store.upsert(
        "f95_threads",
        "thread_id",
        [{"thread_id": thread_id, "title": title, "url": "u", "ts": 1}],
        NOW,
    )
    store.upsert_f95_details(
        thread_id,
        1,
        NOW,
        {
            "status": "ok",
            "external_ids": {"dlsite": [{"id": code, "url": "x"} for code in codes]},
        },
    )


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    database.init_db()
    database.update_setting("onboarding", "done")
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    monkeypatch.setattr(
        CatalogClient, "start_background", lambda self, force=False: True
    )
    monkeypatch.setattr(lewdcorner_plus, "start", lambda _trigger, **_kwargs: None)
    store = CatalogStore(str(tmp_path / CATALOG_FILE))
    store.upsert(
        "dlsite_works",
        "product_id",
        [
            {"product_id": code, "title": code, "url": "d", "site": "maniax"}
            for code in ("RJ01748604", "RJ01000002", "RJ02000000")
        ],
        NOW,
    )
    _f95(store, 7, ["RJ01748604"], "Wife Story")
    # A second F95 thread for another work, related to RJ01000002 only.
    _f95(store, 8, ["RJ01000002"], "Other Story")
    _f95(store, 9, ["RJ01000002"], "Other Story EN")
    _thread(store, 2144998, ["RJ01748604"], "Japanese", "JP")
    _thread(store, 2100000, ["RJ01748604"], "English", "EN")
    _thread(store, 1900000, ["RJ01748604", "RJ01000002"])
    rebuild_links(store)
    rebuild_groups(store)
    store.close()
    instance = Api()
    monkeypatch.setattr(instance.catalog, "installed_sha256", lambda: "sha")
    build_index(
        tmp_path / CATALOG_FILE, instance.discover_index.path, catalog_sha256="sha"
    )
    return instance


def _game(*links):
    game_id = database.add_game("Game", "", f95_url=F95_URL)
    assert game_id is not None
    if links:
        database.replace_game_links(
            game_id,
            "user",
            [link_from_id(site, ext_id) for site, ext_id in links],
            replace_all=True,
        )
    return game_id


def _listings(api, game_id):
    result = api.get_game_source_listings(game_id)
    assert result["success"] is True
    return {
        row["key"]: row
        for provider in result["providers"]
        for row in provider["listings"]
    }


def _source_keys(api, game_id):
    return [
        f"{row['site']}:{row['external_id']}"
        for row in api.get_game_sources(game_id)["sources"]
        if not row.get("turned_off")
    ]


def test_listings_group_every_relation_by_provider(api):
    game_id = _game()
    result = api.get_game_source_listings(game_id)
    assert [p["site"] for p in result["providers"]] == ["f95", "dlsite", "animesharing"]
    rows = _listings(api, game_id)
    assert rows["animesharing:2144998"]["default"] is True
    assert rows["animesharing:2100000"]["relation"] == "alternative"
    assert rows["animesharing:2100000"]["language"] == "English"
    assert rows["animesharing:2100000"]["selectable"] is True
    assert rows["animesharing:1900000"]["selectable"] is False
    assert rows["f95:7"]["own"] is True


def test_choose_follow_and_undo_without_a_link(api):
    game_id = _game()
    chosen = api.set_game_source_listing(game_id, "animesharing", "2100000")
    assert chosen["success"] is True and chosen["changed"] is True
    assert "animesharing:2100000" in _source_keys(api, game_id)
    rows = _listings(api, game_id)
    assert (
        rows["animesharing:2100000"]["chosen"]
        and rows["animesharing:2100000"]["default"]
    )
    assert database.get_game_links(game_id) == []
    # Undo restores "never chosen" through the validated update call.
    undone = api.update_game(game_id, chosen["previous"])
    assert undone["success"] is True
    assert database.get_all_games()[0]["source_listings"] is None
    assert "animesharing:2144998" in _source_keys(api, game_id)


def test_choices_are_validated(api):
    game_id = _game()
    database.update_game(game_id, {"f95_latest_version": "1.0"})
    for site, ext_id, code in (
        ("animesharing", "1900000", "not_eligible"),
        ("animesharing", "999", "not_eligible"),
        ("f95", "8", "needs_replacement"),
        ("lc", "1", "needs_replacement"),
    ):
        result = api.set_game_source_listing(game_id, site, ext_id)
        assert result["success"] is False and result["error_code"] == code
    assert api.set_game_source_listing(game_id, "nope", "1")["success"] is False
    assert api.set_game_source_listing(game_id, "dlsite", ["x"])["success"] is False
    assert api.set_game_source_listing("x", "dlsite", "RJ1")["success"] is False
    game = database.get_game(game_id)
    # Comparing another forum thread leaves the thread and its state alone.
    assert (game["f95_url"], game["f95_latest_version"]) == (F95_URL, "1.0")
    assert database.get_all_games()[0]["source_listings"] is None


def test_ignore_and_restore_check_eligibility_again(api):
    game_id = _game()
    api.set_game_source_listing(game_id, "animesharing", "2100000")
    api.set_game_source_ignored(game_id, "animesharing", "2100000", True)
    api.set_game_source_ignored(game_id, "animesharing", "1900000", True)
    result = api.get_game_source_listings(game_id)
    provider = next(p for p in result["providers"] if p["site"] == "animesharing")
    assert provider["dormant"] is True and provider["chosen_id"] == "2100000"
    assert "animesharing:2144998" in _source_keys(api, game_id)
    api.set_game_source_ignored(game_id, "animesharing", "2100000", False)
    assert "animesharing:2100000" in _source_keys(api, game_id)
    assert _listings(api, game_id)["animesharing:1900000"]["ignored"] is True


def test_same_provider_siblings_switch_and_keep_their_own_state(api):
    from core.sources.evidence import Observation
    from core.sources.fields import AcquisitionPath

    game_id = _game(("dlsite", "RJ02000000"), ("dlsite", "RJ01000002"))
    assert "dlsite:RJ02000000" in _source_keys(api, game_id)
    for workno, title in (("RJ02000000", "First"), ("RJ01000002", "Second")):
        database.record_field_evidence(
            game_id,
            [
                Observation(
                    site="dlsite",
                    external_id=workno,
                    field="title",
                    value=title,
                    path=AcquisitionPath.PAGE,
                    observed_at=NOW,
                )
            ],
        )
    switched = api.set_game_source_listing(game_id, "dlsite", "RJ01000002")
    assert switched["success"] is True
    assert "dlsite:RJ01000002" in _source_keys(api, game_id)
    row = database.get_game_source_states([game_id])[game_id]["dlsite"]
    assert row["external_id"] == "RJ01000002"
    # Each listing keeps its own evidence; nothing moved between them.
    evidence = {
        (obs.external_id, obs.value)
        for obs in database.get_field_evidence([game_id])[game_id]
        if obs.field == "title" and obs.path == AcquisitionPath.PAGE
    }
    assert evidence == {("RJ02000000", "First"), ("RJ01000002", "Second")}
    # Turning the chosen one off falls back to the first link.
    api.set_game_source_ignored(game_id, "dlsite", "RJ01000002", True)
    assert "dlsite:RJ02000000" in _source_keys(api, game_id)
    api.set_game_source_ignored(game_id, "dlsite", "RJ01000002", False)

    backup = build_library_backup({"sections": [SECTION_METADATA]})
    with closing(database.get_connection()) as conn:
        conn.execute("DELETE FROM games")
        conn.commit()
    assert (
        apply_library_backup(backup, {"sections": [SECTION_METADATA]})["created"] == 1
    )
    restored = database.get_all_games()[0]
    assert restored["source_listings"] == {"dlsite": "RJ01000002"}
    links = database.get_game_links(restored["id"])
    assert [(link["source"], link["id"]) for link in links] == [
        ("dlsite", "RJ02000000"),
        ("dlsite", "RJ01000002"),
    ]
    assert "dlsite:RJ01000002" in _source_keys(api, restored["id"])


def test_only_explicit_attachments_enter_links_after_reimport(api):
    game_id = _game()
    api.set_game_source_listing(game_id, "animesharing", "2100000")
    api.set_game_source_listing(game_id, "dlsite", "RJ01748604")
    backup = build_library_backup({"sections": [SECTION_METADATA]})
    meta = backup["games"][0]["metadata"]
    assert meta["links"] == []
    assert meta["source_listings"] == {
        "dlsite": "RJ01748604",
        "animesharing": "2100000",
    }
    with closing(database.get_connection()) as conn:
        conn.execute("DELETE FROM games")
        conn.commit()
    apply_library_backup(backup, {"sections": [SECTION_METADATA]})
    restored = database.get_all_games()[0]
    assert database.get_game_links(restored["id"]) == []
    assert "animesharing:2100000" in _source_keys(api, restored["id"])


def test_forum_replacement_goes_through_migrate(api):
    game_id = database.add_game("Other", "", f95_url="https://f95zone.to/threads/8/")
    database.update_game(game_id, {"f95_latest_version": "2.0"})
    rows = _listings(api, game_id)
    other = rows["f95:9"]
    assert other["replace_key"] == "f95:9" and other["selectable"] is False
    replaced = api.apply_game_match(
        game_id, other["replace_key"], "replace", True, ["f95:9"]
    )
    assert replaced["success"] is True, replaced
    game = database.get_game(game_id)
    assert game["f95_url"].rstrip("/").endswith("/9")
    # The old thread's version does not move to the new thread.
    assert game["f95_latest_version"] != "2.0"
    undone = api.undo_game_match(
        game_id, replaced.get("added"), replaced.get("undo_token", "")
    )
    assert undone["success"] is True
    assert database.get_game(game_id)["f95_url"] == "https://f95zone.to/threads/8/"


def test_link_also_present_in_group_is_listed_once_as_own(api):
    game_id = _game(("dlsite", "RJ01748604"))
    rows = api.get_game_source_listings(game_id)["providers"]
    (work,) = next(p["listings"] for p in rows if p["site"] == "dlsite")
    assert work["own"] and work["default"]
    assert sum(len(p["listings"]) for p in rows) == len(_listings(api, game_id))


def test_dormant_choice_can_be_cleared_even_without_a_fallback(api):
    game_id = _game()
    assert api.set_game_source_listing(game_id, "animesharing", "2100000")["success"]
    database.update_setting("catalog_enabled", "0")
    rows = api.get_game_source_listings(game_id)["providers"]
    missing = next(p for p in rows if p["site"] == "animesharing")
    assert missing["dormant"] and missing["chosen_id"] == "2100000"
    assert missing["listings"] == []
    assert api.set_game_source_listing(game_id, "animesharing", "")["success"]
    assert database.get_all_games()[0]["source_listings"] == {}


def test_disabled_anchor_cannot_supply_alternatives(api):
    game_id = _game()
    assert api.set_game_source_listing(game_id, "animesharing", "2100000")["success"]
    api.set_game_source_ignored(game_id, "f95", "7", True)
    assert _source_keys(api, game_id) == []
    api.set_game_source_ignored(game_id, "f95", "7", False)
    assert "animesharing:2100000" in _source_keys(api, game_id)


def test_rating_origin_can_be_a_followed_listing_beside_an_own_link(api):
    from core.sources.evidence_storage import FieldOrigin

    game_id = _game(("dlsite", "RJ02000000"))
    assert api.set_game_source_listing(game_id, "dlsite", "RJ01748604")["success"]
    database.update_game(game_id, {"rating": "4.5/5"})
    database.record_field_origins(
        game_id,
        {
            "rating": FieldOrigin(
                "rating", "dlsite", "RJ01748604", "catalog", "", "automatic", "4.5/5"
            )
        },
    )
    assert api.get_games()[0]["rating_site"] == "dlsite"
    database.update_game(game_id, {"ignored_sources": ["dlsite:RJ01748604"]})
    assert api.get_games()[0]["rating_site"] == ""


def test_listings_and_sources_carry_catalog_only_observations(api, tmp_path):
    import sqlite3

    conn = sqlite3.connect(tmp_path / CATALOG_FILE)
    conn.execute(
        "UPDATE animesharing_threads SET version = '1.4', "
        + "title_languages = '[\"English\"]' WHERE thread_id = 2100000"
    )
    conn.execute(
        "UPDATE f95_thread_details SET platforms = '[\"windows\"]', "
        + "released_at = '2025-08-07', censored = 'no' WHERE thread_id = 7"
    )
    conn.commit()
    conn.close()
    game_id = _game()
    before = database.get_game(game_id)
    rows = _listings(api, game_id)
    assert rows["animesharing:2100000"]["observations"] == {
        "upload_language": "English",
        "title_languages": ["English"],
        "version": "1.4",
        "observed_at": NOW,
    }
    assert rows["f95:7"]["observations"]["platforms"] == ["windows"]
    # A listing without evidence shows a placeholder: an empty object.
    assert rows["animesharing:1900000"]["observations"] == {}
    sources = {row["site"]: row for row in api.get_game_sources(game_id)["sources"]}
    assert sources["f95"]["observations"]["release_date"] == "2025-08-07"
    assert sources["f95"]["observations"]["censored"] == "no"
    # Ignored listings give no evidence.
    assert api.set_game_source_ignored(game_id, "animesharing", "2100000", True)[
        "success"
    ]
    assert _listings(api, game_id)["animesharing:2100000"]["observations"] == {}
    # Observations never change the game: no version, update or entitlement.
    after = database.get_game(game_id)
    for column in ("version", "latest_version", "f95_version", "update_available"):
        assert after.get(column) == before.get(column)


def test_store_gallery_uses_only_the_selected_product(api, monkeypatch):
    from core import game_lookup

    game_id = _game(("dlsite", "RJ02000000"), ("dlsite", "RJ01000002"))
    assert api.set_game_source_listing(game_id, "dlsite", "RJ01000002")["success"]
    calls = []

    def gallery(site, worknos, roles):
        calls.extend((site, workno) for workno in worknos)
        return {}

    monkeypatch.setattr(game_lookup, "store_gallery", gallery)
    assert api.get_game_screenshots(game_id)["success"]
    assert calls == [("dlsite", "RJ01000002")]

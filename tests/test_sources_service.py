# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for SourceResolveService, triggers, catalog fills, and first-start pass."""

import json
import sqlite3
import threading
import urllib.request

import pytest

from catalog_server.store import CATALOG_SCHEMA
from core import database, lewdcorner_plus
from core.api import Api
from core.catalog import CatalogClient
from core.catalog_format import META_BUILT_AT
from core.library_backup import (
    SUPPORTED_SECTIONS,
    build_library_backup,
    build_sync_backup,
    write_library_backup,
)
from core.sources.service import SourceResolveService, resolve_games


@pytest.fixture
def env_with_catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    database.init_db()
    database.update_setting("onboarding", "done")
    monkeypatch.setattr(
        CatalogClient, "start_background", lambda self, force=False: True
    )
    monkeypatch.setattr(CatalogClient, "installed_sha256", lambda self: "sha-1")
    monkeypatch.setattr(lewdcorner_plus, "start", lambda _trigger, **_kwargs: None)

    catalog_path = tmp_path / "catalog.db"
    conn = sqlite3.connect(catalog_path)
    conn.executescript(CATALOG_SCHEMA)
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?)",
        (META_BUILT_AT, "2026-11-20T12:00:00Z"),
    )
    conn.execute(
        """
        INSERT INTO f95_threads
            (thread_id, title, creator, version, rating, prefixes, tags, cover_url, url, first_seen, last_seen)
        VALUES (100, 'F95 Title', 'F95 Dev', '1.0', 4.5, '[]', '["f95tag"]',
                'https://f95/cover.jpg', 'https://f95zone.to/threads/100/', '', '')
        """
    )
    conn.execute(
        """
        INSERT INTO lc_threads
            (thread_id, title, creator, version, tier, rating, prefixes, tags, cover_url, url, first_seen, last_seen)
        VALUES (200, 'LC Title', 'LC Dev', '1.0', 'Free', 4.1, '[]', '["lctag"]',
                'https://lc/cover.jpg', 'https://lewdcorner.com/threads/200/', '', '')
        """
    )
    conn.execute(
        """
        INSERT INTO vndb_vns
            (vn_id, title, alttitle, developers, cover_url, url, first_seen, last_seen)
        VALUES ('v77', 'VN Title', '原題', '["VN Dev"]',
                'https://vndb/cover77.jpg', 'https://vndb.org/v77', '', '')
        """
    )
    conn.execute(
        """
        INSERT INTO ryuu_posts
            (post_id, title, raw_title, developer, version, cover_url, url, first_seen, last_seen)
        VALUES (55, 'Ryuu Title', 'Ryuu Title', 'Ryuu Dev', '1.1',
                'https://ryuu/cover55.jpg', 'https://www.ryuugames.com/ryuu/', '', '')
        """
    )
    conn.commit()
    yield conn, catalog_path
    conn.close()


def test_service_coalesces_all_games_preserves_concurrent_edit_and_sends_no_network(
    env_with_catalog, monkeypatch
):
    conn, _path = env_with_catalog

    # Block any accidental outbound HTTP request.
    def _no_network(*_args, **_kwargs):
        raise AssertionError("SourceResolveService must never make network requests")

    monkeypatch.setattr(urllib.request, "urlopen", _no_network)

    g1 = database.add_game("G1", "", "https://f95zone.to/threads/100/")
    g2 = database.add_game("G2", "")
    assert g1 is not None and g2 is not None
    database.replace_game_links(
        g2, "page", [{"url": "https://www.ryuugames.com/?p=55"}]
    )

    # Coalescing: while the worker is busy, queued ids coalesce and None replaces them.
    seen_batches: list[list[int] | None] = []
    entered = threading.Event()
    gate = threading.Event()

    def spy_resolve(game_ids=None, *, batch_size=200, **_kw):
        entered.set()
        gate.wait(timeout=2.0)
        seen_batches.append(list(game_ids) if game_ids is not None else None)
        return resolve_games(game_ids, batch_size=batch_size)

    monkeypatch.setattr("core.sources.service.resolve_games", spy_resolve)
    refreshed: list[list[int]] = []
    svc = SourceResolveService(on_change=refreshed.append)
    svc.enqueue([g1])
    assert entered.wait(timeout=2.0)
    # Worker is paused on the first batch; these three enqueues must coalesce into None.
    svc.enqueue([g1])
    svc.enqueue([g2])
    svc.enqueue(None)
    gate.set()
    assert svc.wait_idle()
    assert seen_batches == [[g1], None]
    assert refreshed and set(refreshed[-1]) == {g2}
    assert database.get_game(g2)["developer"] == "Ryuu Dev"
    assert database.get_game(g2)["cover_image_path"] == "https://ryuu/cover55.jpg"
    svc.shutdown()

    # Concurrent user edit during a pass is not overwritten.
    conn.execute(
        "UPDATE f95_threads SET creator = 'Catalog New Dev' WHERE thread_id = 100"
    )
    conn.commit()
    from core.sources.registry import get_provider

    f95_provider = get_provider("f95")
    real_catalog_values = f95_provider.catalog_values

    def edit_mid_pass(refs):
        values = real_catalog_values(refs)
        # Simulate a user edit landing between catalog read and BEGIN IMMEDIATE write.
        database.update_game(g1, {"developer": "User Typed Mid-Pass"})
        return values

    monkeypatch.setattr(f95_provider, "catalog_values", edit_mid_pass)
    _ = resolve_games([g1])
    assert database.get_game(g1)["developer"] == "User Typed Mid-Pass"


def test_triggers_enqueue_and_new_store_link_end_to_end(
    env_with_catalog, tmp_path, monkeypatch
):
    conn, _path = env_with_catalog
    database.update_setting("sources_resolved_once", "1")
    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
    monkeypatch.setattr(api.cover_cache, "wake", lambda: None)

    queued: list[list[int] | None] = []
    real_enqueue = api.source_resolver.enqueue

    def record_enqueue(game_ids=None, *, on_done=None):
        queued.append(list(game_ids) if game_ids is not None else None)
        real_enqueue(game_ids, on_done=on_done)

    monkeypatch.setattr(api.source_resolver, "enqueue", record_enqueue)

    # 1. Add game (non-F95) -> enqueues [game_id].
    added = api.add_game(
        "Ryuu Only", "/games/r.exe", links=[{"url": "https://www.ryuugames.com/?p=55"}]
    )
    assert added["success"]
    ryuu_id = int(str(added["id"]))
    assert [ryuu_id] in queued
    assert api.source_resolver.wait_idle()
    assert database.get_game(ryuu_id)["cover_image_path"] == "https://ryuu/cover55.jpg"

    # 2. Catalog install -> enqueues None.
    queued.clear()
    api._on_catalog_installed()
    assert None in queued
    assert api.source_resolver.wait_idle()

    # 3. update_game triggers for f95_url, lc_url, lc_mode, links, primary_source, ignored_sources.
    # Also verifies "A new store link" scenario end-to-end.
    conn.execute("UPDATE f95_threads SET cover_url = NULL WHERE thread_id = 100")
    conn.commit()
    g_id = database.add_game("No Cover F95", "", "https://f95zone.to/threads/100/")
    assert g_id is not None
    assert database.get_game(g_id)["cover_image_path"] == ""

    queued.clear()
    assert api.update_game(g_id, {"links": [{"url": "https://vndb.org/v77"}]})[
        "success"
    ]
    assert [g_id] in queued
    assert api.source_resolver.wait_idle()
    assert database.get_game(g_id)["cover_image_path"] == "https://vndb/cover77.jpg"

    for payload in (
        {"f95_url": "https://f95zone.to/threads/100/"},
        {"lc_url": "https://lewdcorner.com/threads/200/"},
        {"lc_mode": "on"},
        {"primary_source": "lc"},
        {"ignored_sources": ["vndb:v77"]},
    ):
        queued.clear()
        assert api.update_game(g_id, payload)["success"]
        assert [g_id] in queued
        assert api.source_resolver.wait_idle()

    # 4. lc_enabled / lc_plus settings change -> enqueues None.
    queued.clear()
    monkeypatch.setattr(
        "core.api_mixins.settings.threading.Thread",
        lambda target, kwargs=None, **_kw: type(
            "SyncThread", (), {"start": staticmethod(lambda: target(**(kwargs or {})))}
        )(),
    )
    assert api.save_settings({"lc_enabled": True})["success"]
    assert None in queued
    queued.clear()
    assert api.save_settings({"lc_plus_mode": "yes"})["success"]
    assert None in queued
    assert api.source_resolver.wait_idle()

    # 5. Thread page read -> enqueues affected game id.
    queued.clear()
    _ = api._record_f95_page_values(
        "https://f95zone.to/threads/100/",
        {"cover_image": "https://page/live.jpg"},
    )
    assert [g_id] in queued
    assert api.source_resolver.wait_idle()

    # 6. Import backup -> enqueues imported ids.
    backup_path = str(tmp_path / "b.json")
    _ = write_library_backup(backup_path)
    queued.clear()
    assert api.import_library_backup(backup_path)["success"]
    assert any(batch is not None and g_id in batch for batch in queued)
    assert api.source_resolver.wait_idle()

    # 7. Sync pull -> enqueues None.
    queued.clear()
    api._on_sync_pull()
    assert None in queued
    assert api.source_resolver.wait_idle()


def test_lc_primary_source_wins_cover_while_tags_stay_the_union(
    env_with_catalog, monkeypatch
):
    database.update_setting("lc_enabled", "1")
    database.update_setting("sources_resolved_once", "1")
    game_id = database.add_game(
        "Both Sites",
        "",
        "https://f95zone.to/threads/100/",
        lc_url="https://lewdcorner.com/threads/200/",
    )
    assert game_id is not None
    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)

    _ = api._fill_missing_f95_from_catalog([game_id])
    _ = api._fill_thread_details_from_catalog([game_id])
    _ = api.source_resolver.resolve_now([game_id])
    assert database.get_game(game_id)["cover_image_path"] == "https://f95/cover.jpg"
    assert database.get_game(game_id)["tags"] == "f95tag, lctag"

    # Make LC primary -> cover switches to LC, tags stay the F95 and LC union.
    database.update_game(game_id, {"primary_source": "lc"})
    _ = api.source_resolver.resolve_now([game_id])
    assert database.get_game(game_id)["cover_image_path"] == "https://lc/cover.jpg"
    assert database.get_game(game_id)["tags"] == "f95tag, lctag"


def test_first_start_pass_records_equal_cover_keeps_user_title_and_stays_local(
    env_with_catalog, monkeypatch
):
    conn, _path = env_with_catalog
    # Existing game before this version: cover equals catalog cover, title customized by user.
    game_id = database.add_game(
        "My Custom Title",
        "/games/x.exe",
        "https://f95zone.to/threads/100/",
        cover_image="https://f95/cover.jpg",
    )
    assert game_id is not None
    assert database.get_setting("sources_resolved_once") in (None, "")

    api = Api()
    assert api.source_resolver.wait_idle()
    assert database.get_setting("sources_resolved_once") == "1"
    # Title stays user's; cover got recorded in baseline so next snapshot updates it.
    assert database.get_game(game_id)["title"] == "My Custom Title"
    assert database.get_game(game_id)["cover_image_path"] == "https://f95/cover.jpg"

    conn.execute(
        "UPDATE f95_threads SET title = 'F95 New Title', cover_url = 'https://f95/cover-v2.jpg' WHERE thread_id = 100"
    )
    conn.commit()
    _ = api.source_resolver.resolve_now()
    assert database.get_game(game_id)["title"] == "My Custom Title"
    assert database.get_game(game_id)["cover_image_path"] == "https://f95/cover-v2.jpg"

    # Device-local setting is never exported or synced.
    for payload in (
        build_library_backup({"sections": list(SUPPORTED_SECTIONS)}),
        build_sync_backup("2026-11-28T00:00:00Z", "dev"),
    ):
        assert "sources_resolved_once" not in json.dumps(payload)


def test_first_start_waits_for_first_catalog_install(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    database.init_db()
    database.update_setting("onboarding", "done")
    monkeypatch.setattr(
        CatalogClient, "start_background", lambda self, force=False: True
    )
    monkeypatch.setattr(CatalogClient, "installed_sha256", lambda self: "sha-1")
    monkeypatch.setattr(lewdcorner_plus, "start", lambda _trigger, **_kwargs: None)

    game_id = database.add_game("Pending Game", "", "https://f95zone.to/threads/100/")
    assert game_id is not None

    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
    assert api.source_resolver.wait_idle()
    assert database.get_setting("sources_resolved_once") in (None, "")

    # Install a catalog now; _on_catalog_installed runs the first-start pass and marks the setting.
    conn = sqlite3.connect(tmp_path / "catalog.db")
    conn.executescript(CATALOG_SCHEMA)
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?)",
        (META_BUILT_AT, "2026-11-20T12:00:00Z"),
    )
    conn.execute(
        """
        INSERT INTO f95_threads
            (thread_id, title, creator, version, rating, prefixes, tags, cover_url, url, first_seen, last_seen)
        VALUES (100, 'F95 Title', 'F95 Dev', '1.0', 4.5, '[]', '["f95tag"]',
                'https://f95/cover.jpg', 'https://f95zone.to/threads/100/', '', '')
        """
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(api, "_fill_lc_threads_from_catalog", lambda *_a, **_kw: 0)
    monkeypatch.setattr(api, "_fill_missing_f95_from_catalog", lambda *_a, **_kw: 0)
    monkeypatch.setattr(api, "_fill_thread_details_from_catalog", lambda *_a, **_kw: 0)
    api._on_catalog_installed()
    assert api.source_resolver.wait_idle()
    assert database.get_setting("sources_resolved_once") == "1"
    assert database.get_game(game_id)["developer"] == "F95 Dev"


def _following_f95_game(api: Api) -> int:
    """An F95 game whose cover and rating follow the catalog."""
    database.update_setting("sources_resolved_once", "1")
    game_id = database.add_game("Follow", "", "https://f95zone.to/threads/100/")
    assert game_id is not None
    _ = api.source_resolver.resolve_now([game_id])
    game = database.get_game(game_id)
    assert game is not None
    assert game["cover_image_path"] == "https://f95/cover.jpg"
    assert str(game["rating"]).startswith("4.5/5")
    return game_id


def _publish_newer_catalog(conn: sqlite3.Connection, **thread_fields: object) -> None:
    sets = ", ".join(f"{key} = ?" for key in thread_fields)
    conn.execute(
        f"UPDATE f95_threads SET {sets} WHERE thread_id = 100",
        tuple(thread_fields.values()),
    )
    conn.execute(
        "UPDATE meta SET value = ? WHERE key = ?",
        ("2099-01-01T00:00:00Z", META_BUILT_AT),
    )
    conn.commit()


def test_f95_rating_store_keeps_the_rating_following_its_sources(
    env_with_catalog, monkeypatch
):
    conn, _path = env_with_catalog
    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
    game_id = _following_f95_game(api)
    url = "https://f95zone.to/threads/100/"

    previous = api._store_f95_rating_for_url(url, {"rating": 4.8})
    assert str(previous[game_id]["rating"]).startswith("4.5/5")
    assert database.get_game(game_id)["rating"] == "4.8/5"

    # A newer catalog rating still applies: the page write did not freeze it.
    _publish_newer_catalog(conn, rating=3.9)
    _ = api.source_resolver.resolve_now([game_id])
    assert database.get_game(game_id)["rating"] == "3.9/5"
    assert "rating" not in api.get_game_sources(game_id)["user_set"]


def test_f95_rating_is_never_frozen_as_a_user_value(env_with_catalog, monkeypatch):
    conn, _path = env_with_catalog
    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
    database.update_setting("sources_resolved_once", "1")
    # An older wLib stored another rating and no baseline.
    game_id = database.add_game("Old", "", "https://f95zone.to/threads/100/")
    assert game_id is not None
    database.update_game(game_id, {"rating": "4.0/5"})
    _ = api.source_resolver.resolve_now([game_id])
    assert database.get_game(game_id)["rating"] == "4.5/5"


def test_backfill_does_not_refill_a_cleared_cover(env_with_catalog, monkeypatch):
    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
    game_id = _following_f95_game(api)
    database.update_game(game_id, {"cover_image_path": "", "developer": ""})
    url = "https://f95zone.to/threads/100/"
    page = {"cover_image": "https://f95/page-cover.jpg", "title": "Follow [v1] [Dev]"}

    _ = api._record_f95_page_values(url, page, enqueue=False)
    _ = api._backfill_missing_metadata_for_url(url, page)

    game = database.get_game(game_id)
    assert game["cover_image_path"] == ""
    assert game["developer"] == ""


def test_refresh_f95_info_cover_follows_sources_and_undo_sticks(
    env_with_catalog, monkeypatch
):
    conn, _path = env_with_catalog
    api = Api()
    monkeypatch.setattr(api, "_refresh_synced_library", lambda: None)
    game_id = _following_f95_game(api)
    url = "https://f95zone.to/threads/100/"

    changes = api._refresh_f95_info_for_url(
        url, {"cover_image": "https://f95/page-cover.jpg"}
    )
    assert (
        database.get_game(game_id)["cover_image_path"] == "https://f95/page-cover.jpg"
    )
    assert changes[game_id]["cover_image_path"] == "https://f95/cover.jpg"

    # Undo puts the old cover back, and later passes keep it.
    _ = api.update_game(game_id, changes[game_id])
    _ = api.source_resolver.resolve_now([game_id])
    assert database.get_game(game_id)["cover_image_path"] == "https://f95/cover.jpg"

    # A new refresh replaces it again, and the cover then follows its source.
    _ = api._refresh_f95_info_for_url(
        url, {"cover_image": "https://f95/page-cover-2.jpg"}
    )
    assert (
        database.get_game(game_id)["cover_image_path"] == "https://f95/page-cover-2.jpg"
    )
    _publish_newer_catalog(conn, cover_url="https://f95/cover-v3.jpg")
    _ = api.source_resolver.resolve_now([game_id])
    assert database.get_game(game_id)["cover_image_path"] == "https://f95/cover-v3.jpg"


def test_resolve_keeps_the_state_of_an_inactive_lc_thread(env_with_catalog):
    _conn, _path = env_with_catalog
    game_id = database.add_game(
        "Both",
        "",
        "https://f95zone.to/threads/100/",
        lc_url="https://lewdcorner.com/threads/200/",
        lc_mode="off",
    )
    assert game_id is not None
    database.update_game(game_id, {"lc_latest_version": "0.4"})
    states = database.get_game_source_states([game_id])[game_id]
    assert states["lc"]["latest_version"] == "0.4"
    _ = resolve_games([game_id])
    states = database.get_game_source_states([game_id])[game_id]
    # LC is not active for the game, so it gives no values, but its row stays.
    assert states["lc"]["latest_version"] == "0.4"
    assert states["lc"]["field_values"] == {}
    assert "f95" in states


def test_resolve_games_respects_lock_placed_mid_refresh(env_with_catalog, monkeypatch):
    from core.sources.registry import get_provider

    _conn, _path = env_with_catalog
    game_id = database.add_game(
        "Old Title",
        "/games/mid/game.exe",
        "https://f95zone.to/threads/100/",
        cover_image="https://old/cover.jpg",
    )
    assert game_id is not None

    f95_provider = get_provider("f95")
    assert f95_provider is not None
    orig_catalog_values = f95_provider.catalog_values
    locked_mid_flight = False

    def racing_catalog_values(refs):
        nonlocal locked_mid_flight
        values = orig_catalog_values(refs)
        if not locked_mid_flight:
            locked_mid_flight = True
            # Simulate user locking cover after refresh began and before commit.
            _ = database.update_game(game_id, {"locked_fields": ["cover_image_path"]})
        return values

    monkeypatch.setattr(f95_provider, "catalog_values", racing_catalog_values)
    _ = resolve_games([game_id])

    row = database.get_game(game_id)
    assert row is not None
    # Cover stayed at the user's pre-refresh value because resolve_games
    # re-read locks inside BEGIN IMMEDIATE.
    assert row["cover_image_path"] == "https://old/cover.jpg"
    # Operational source observation still recorded the fresh cover in
    # game_source_state so unlocking can resolve fresh data later.
    states = database.get_game_source_states([game_id])[game_id]
    assert states["f95"]["field_values"]["cover_image_path"] != "https://old/cover.jpg"


def test_reset_game_fields_refuses_locked_and_respect_locks_guards_auto_write(
    env_with_catalog,
):
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )

    _conn, _path = env_with_catalog
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    game_id = database.add_game(
        "Custom Title",
        "/games/locked-reset/game.exe",
        "https://f95zone.to/threads/100/",
        engine="",
    )
    assert game_id is not None
    _ = database.update_game(game_id, {"locked_fields": ["title", "engine"]})

    # Automatic download/install metadata patch respects locks while still
    # writing operational install fields like version.
    _ = database.update_game(
        game_id,
        {"engine": "Ren'Py", "version": "2.0"},
        respect_locks=True,
    )
    row = database.get_game(game_id)
    assert row is not None
    assert row["engine"] == ""
    assert row["version"] == "2.0"

    api = Api()
    try:
        refused = api.reset_game_fields(game_id, ["title"])
        assert refused["success"] is False
        assert refused["error_code"] == "field_locked"
        assert refused["locked_fields"] == ["title"]
    finally:
        api.source_resolver.shutdown()

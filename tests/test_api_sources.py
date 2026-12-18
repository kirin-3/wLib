# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the SourcesMixin bridge API (Tasks 6.1 & 6.2)."""

import json
import sqlite3
from contextlib import closing

import pytest

from catalog_server.store import CATALOG_SCHEMA
from core import database, lewdcorner_plus
from core.api import Api
from core.catalog import CatalogClient
from core.catalog_format import META_BUILT_AT
from core.thread_details import BASELINE_COLUMN


@pytest.fixture
def sources_env(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    database.init_db()
    database.update_setting("onboarding", "done")
    database.update_setting("sources_resolved_once", "1")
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
        VALUES (100, 'F95 Title', 'F95 Dev', '1.0', 4.5, '["Ren''Py"]', '["f95tag"]',
                'https://f95/cover.jpg', 'https://f95zone.to/threads/100/', '', '')
        """
    )
    conn.execute(
        """
        INSERT INTO dlsite_works
            (product_id, title, title_en, circle, circle_en, cover_url, url, first_seen, last_seen)
        VALUES ('RJ123456', '日本語タイトル', 'DLsite EN Title', 'サークル', 'DLsite Circle',
                'https://dlsite/cover.jpg', 'https://www.dlsite.com/maniax/work/=/product_id/RJ123456.html', '', '')
        """
    )
    conn.execute(
        "INSERT INTO game_groups (src, id, group_key) VALUES ('f95', '100', 'grp-1')"
    )
    conn.execute(
        "INSERT INTO game_groups (src, id, group_key) VALUES ('dlsite', 'RJ123456', 'grp-1')"
    )
    conn.commit()
    conn.close()
    return tmp_path


def test_get_sources_primary_change_and_single_undo(sources_env):
    game_id = database.add_game(
        "F95 Title", "/games/g.exe", "https://f95zone.to/threads/100/"
    )
    assert game_id is not None

    api = Api()
    _ = api.source_resolver.resolve_now([game_id])

    info = api.get_game_sources(game_id)
    assert info["success"] is True
    assert info["primary_source"] == ""
    assert info["effective_primary"] == "f95"
    assert [s["site"] for s in info["sources"]] == ["f95", "dlsite"]
    assert info["sources"][0]["origin"] == "own"
    assert info["sources"][0]["primary"] is True
    assert info["sources"][0]["rating"] == "4.5/5"
    assert info["sources"][1]["origin"] == "group"
    assert info["sources"][1]["primary"] is False
    assert info["ignored_sources"] == []

    # Make DLsite primary -> resolves synchronously: title & cover switch immediately.
    before_baseline = database.get_game(game_id)[BASELINE_COLUMN]
    res = api.set_game_primary_source(game_id, "dlsite")
    assert res["success"] is True
    assert res["changed"] is True
    game_after = database.get_game(game_id)
    assert game_after["primary_source"] == "dlsite"
    assert game_after["title"] == "DLsite EN Title"
    assert game_after["developer"] == "DLsite Circle"
    assert game_after["cover_image_path"] == "https://dlsite/cover.jpg"

    # One Undo via update_game(previous) restores fields, baseline and primary_source.
    undo = api.update_game(game_id, res["previous"])
    assert undo["success"] is True
    restored = database.get_game(game_id)
    assert restored["primary_source"] == ""
    assert restored["title"] == "F95 Title"
    assert restored["developer"] == "F95 Dev"
    assert restored["cover_image_path"] == "https://f95/cover.jpg"
    assert json.loads(restored[BASELINE_COLUMN]) == json.loads(before_baseline)


def test_ignore_group_source_supports_undo(sources_env):
    game_id = database.add_game(
        "F95 Title", "/games/g.exe", "https://f95zone.to/threads/100/"
    )
    assert game_id is not None

    api = Api()
    _ = api.source_resolver.resolve_now([game_id])

    # First make DLsite primary, then ignore it -> falls back to F95 immediately.
    _ = api.set_game_primary_source(game_id, "dlsite")
    assert database.get_game(game_id)["title"] == "DLsite EN Title"

    res = api.set_game_source_ignored(game_id, "dlsite", "RJ123456", True)
    assert res["success"] is True
    assert res["changed"] is True
    assert database.get_game(game_id)["title"] == "F95 Title"

    info = api.get_game_sources(game_id)
    assert [s["site"] for s in info["sources"]] == ["f95"]
    assert len(info["ignored_sources"]) == 1
    assert info["ignored_sources"][0]["site"] == "dlsite"
    assert info["ignored_sources"][0]["ignored"] is True

    # Single Undo restores DLsite source, ignored_sources, fields, and baseline.
    undo = api.update_game(game_id, res["previous"])
    assert undo["success"] is True
    restored = database.get_game(game_id)
    assert restored["title"] == "DLsite EN Title"
    assert database.normalize_ignored_sources(restored["ignored_sources"]) == []
    info_after = api.get_game_sources(game_id)
    assert [s["site"] for s in info_after["sources"]] == ["f95", "dlsite"]
    assert info_after["ignored_sources"] == []

    # Stop ignoring also works explicitly.
    _ = api.set_game_source_ignored(game_id, "dlsite", "RJ123456", True)
    unignore = api.set_game_source_ignored(game_id, "dlsite", "RJ123456", False)
    assert unignore["success"] is True
    assert unignore["changed"] is True
    assert database.get_game(game_id)["title"] == "DLsite EN Title"


def test_reset_game_fields_and_undo(sources_env):
    game_id = database.add_game(
        "My Custom Title", "/games/g.exe", "https://f95zone.to/threads/100/"
    )
    assert game_id is not None

    api = Api()
    _ = api.source_resolver.resolve_now([game_id])

    info = api.get_game_sources(game_id)
    assert info["user_set"] == {"title": "F95 Title"}

    res = api.reset_game_fields(game_id, ["title"])
    assert res["success"] is True
    assert res["changed"] is True
    assert database.get_game(game_id)["title"] == "F95 Title"
    assert api.get_game_sources(game_id)["user_set"] == {}

    # Undo restores user's custom title and baseline.
    undo = api.update_game(game_id, res["previous"])
    assert undo["success"] is True
    assert database.get_game(game_id)["title"] == "My Custom Title"
    assert api.get_game_sources(game_id)["user_set"] == {"title": "F95 Title"}


def test_own_lc_choice_and_undo_restore_explicit_mode(sources_env):
    f95 = "https://f95zone.to/threads/100/"
    lc = "https://lewdcorner.com/threads/200/"
    game_id = database.add_game("F95 Title", "/games/g.exe", f95, lc_url=lc)
    assert game_id is not None
    with closing(database.get_connection()) as conn, conn:
        conn.execute("UPDATE games SET lc_mode = '' WHERE id = ?", (game_id,))
    database.update_setting("lc_enabled", "0")
    assert database.store_thread_update(game_id, "f95", f95, ("1.1", ""))
    assert database.store_thread_update(game_id, "lc", lc, ("1.2", ""))
    api = Api()
    assert api.set_game_primary_source(game_id, "lc")["success"]

    def lc_row():
        info = api.get_game_sources(game_id)
        return next(row for row in info["sources"] if row["site"] == "lc")

    assert lc_row()["primary"] and not lc_row()["turned_off"]
    off = api.set_game_source_ignored(game_id, "lc", "200", True)
    assert off["success"] and off["changed"]
    assert lc_row()["turned_off"] and not lc_row()["primary"]
    assert lc_row()["url"] == lc
    assert database.get_game(game_id)["lc_mode"] == "off"
    assert database.get_game(game_id)["latest_version"] == "1.1"
    assert database.get_game(game_id)["latest_site"] == "f95"
    assert api.get_game_sources(game_id)["ignored_sources"] == []
    assert off["previous"]["lc_mode"] == "on"

    assert api.update_game(game_id, off["previous"])["success"]
    assert database.get_game(game_id)["lc_mode"] == "on"
    assert database.get_game(game_id)["latest_version"] == "1.2"
    assert database.get_game(game_id)["latest_site"] == "lc"
    assert lc_row()["primary"]
    assert api.set_game_source_ignored(game_id, "lc", "200", True)["success"]
    on = api.set_game_source_ignored(game_id, "lc", "200", False)
    assert on["success"] and on["changed"]
    assert on["previous"]["lc_mode"] == "off"
    assert lc_row()["primary"]


@pytest.mark.parametrize(
    ("site", "external_id", "url"),
    [
        (
            "dlsite",
            "RJ123456",
            "https://www.dlsite.com/maniax/work/=/product_id/RJ123456.html",
        ),
        ("vndb", "v42", "https://vndb.org/v42"),
        ("ryuugames", "4242", "https://www.ryuugames.com/?p=4242"),
    ],
)
def test_own_store_link_can_be_turned_off_and_on(sources_env, site, external_id, url):
    from core.store_links import parse_store_link

    game_id = database.add_game("Own Link Game", "/games/g.exe", "")
    assert game_id is not None
    link = parse_store_link(url)
    assert link is not None
    database.replace_game_links(game_id, "user", [link])
    api = Api()

    def row():
        info = api.get_game_sources(game_id)
        return next(item for item in info["sources"] if item["site"] == site), info

    own, _info = row()
    assert own["origin"] == "own" and not own["turned_off"] and not own["site_off"]

    off = api.set_game_source_ignored(game_id, site, external_id, True)
    assert off["success"] and off["changed"]
    key = f"{site}:{external_id}"
    stored = database.get_game(game_id)
    assert key in database.normalize_ignored_sources(stored["ignored_sources"])
    assert [item["url"] for item in database.get_game_links(game_id)] == [link["url"]]
    own, info = row()
    assert own["turned_off"] and not own["site_off"]
    assert info["ignored_sources"] == []

    # Undo puts the old list back.
    assert api.update_game(game_id, off["previous"])["success"]
    own, _info = row()
    assert not own["turned_off"]

    _ = api.set_game_source_ignored(game_id, site, external_id, True)
    on = api.set_game_source_ignored(game_id, site, external_id, False)
    assert on["success"] and on["changed"]
    assert not row()[0]["turned_off"]


def _f95_row(api, game_id):
    info = api.get_game_sources(game_id)
    return next(row for row in info["sources"] if row["site"] == "f95"), info


def test_f95_thread_can_be_turned_off_and_on(sources_env):
    url = "https://f95zone.to/threads/100/"
    game_id = database.add_game("F95 Title", "/games/g.exe", url)
    assert game_id is not None
    api = Api()
    _ = api.source_resolver.resolve_now([game_id])
    row, _info = _f95_row(api, game_id)
    assert not row["turned_off"]

    off = api.set_game_source_ignored(game_id, "f95", "100", True)
    assert off["success"] and off["changed"]
    stored = database.get_game(game_id)
    # The URL stays saved; only the per-game choice changes.
    assert stored["f95_url"] == url
    assert database.normalize_ignored_sources(stored["ignored_sources"]) == ["f95:100"]
    row, info = _f95_row(api, game_id)
    assert row["turned_off"] and not row["site_off"] and not row["primary"]
    assert row["url"] == url
    assert info["effective_primary"] != "f95"
    assert info["ignored_sources"] == []

    # Undo puts the old list back.
    assert api.update_game(game_id, off["previous"])["success"]
    assert not _f95_row(api, game_id)[0]["turned_off"]

    _ = api.set_game_source_ignored(game_id, "f95", "100", True)
    on = api.set_game_source_ignored(game_id, "f95", "100", False)
    assert on["success"] and on["changed"]
    row, info = _f95_row(api, game_id)
    assert not row["turned_off"] and row["primary"]
    assert info["effective_primary"] == "f95"


def test_f95_off_falls_back_to_lc_and_restores_primary(sources_env):
    f95 = "https://f95zone.to/threads/100/"
    lc = "https://lewdcorner.com/threads/200/"
    game_id = database.add_game("F95 Title", "/games/g.exe", f95, lc_url=lc)
    assert game_id is not None
    assert database.store_thread_update(game_id, "f95", f95, ("1.3", ""))
    assert database.store_thread_update(game_id, "lc", lc, ("1.2", ""))
    api = Api()
    assert api.set_game_primary_source(game_id, "f95")["success"]
    assert database.get_game(game_id)["latest_site"] == "f95"
    assert database.get_game(game_id)["latest_version"] == "1.3"

    assert api.set_game_source_ignored(game_id, "f95", "100", True)["success"]
    game = database.get_game(game_id)
    assert game["latest_site"] == "lc"
    assert game["latest_version"] == "1.2"
    # The stored choice is kept while F95 is off ...
    assert game["primary_source"] == "f95"
    info = api.get_game_sources(game_id)
    assert info["effective_primary"] == "lc"

    # ... and wins again once F95 is turned back on.
    assert api.set_game_source_ignored(game_id, "f95", "100", False)["success"]
    game = database.get_game(game_id)
    assert game["latest_site"] == "f95"
    assert game["latest_version"] == "1.3"
    assert api.get_game_sources(game_id)["effective_primary"] == "f95"


def test_f95_off_keeps_duplicate_check_and_only_that_game(sources_env):
    from core.sources.checkers import F95VersionChecker
    from core.sources.registry import get_provider

    url = "https://f95zone.to/threads/100/"
    other_url = "https://f95zone.to/threads/101/"
    off_id = database.add_game("Off Game", "/games/a.exe", url)
    on_id = database.add_game("On Game", "/games/b.exe", other_url)
    assert off_id is not None and on_id is not None
    api = Api()
    assert api.set_game_source_ignored(off_id, "f95", "100", True)["success"]

    # The saved thread still marks the game as a duplicate.
    assert database.find_game_by_f95_url(url)["id"] == off_id

    games = [database.get_game(off_id), database.get_game(on_id)]
    checker = F95VersionChecker(object(), object())  # pyright: ignore[reportArgumentType]
    assert [game["id"] for game in checker.select(games)] == [on_id]
    provider = get_provider("f95")
    assert provider is not None
    option_off = provider.download_option(games[0], lc_enabled=False, lc_plus=False)
    option_on = provider.download_option(games[1], lc_enabled=False, lc_plus=False)
    assert option_off is None and option_on is not None


def test_f95_off_suppresses_thread_page_writes(sources_env):
    from core.sources.f95_checks import update_thread_edit_metadata

    url = "https://f95zone.to/threads/100/"
    game_id = database.add_game("F95 Title", "/games/g.exe", url)
    assert game_id is not None
    api = Api()
    assert api.set_game_source_ignored(game_id, "f95", "100", True)["success"]
    page = {"thread_completed": True, "thread_states": {"completed": True}}

    _ = update_thread_edit_metadata(url, page)
    assert not database.get_game(game_id)["thread_completed"]
    assert api._backfill_missing_metadata_for_url(url, {"engine": "Unity"}) == 0
    assert database.get_game(game_id)["engine"] != "Unity"

    assert api.set_game_source_ignored(game_id, "f95", "100", False)["success"]
    _ = update_thread_edit_metadata(url, page)
    assert database.get_game(game_id)["thread_completed"]


def test_f95_off_survives_backup_round_trip(sources_env):
    from core.library_backup import (
        SECTION_METADATA,
        apply_library_backup,
        build_library_backup,
    )

    url = "https://f95zone.to/threads/100/"
    game_id = database.add_game("F95 Title", "/games/g.exe", url)
    assert game_id is not None
    api = Api()
    assert api.set_game_source_ignored(game_id, "f95", "100", True)["success"]

    backup = build_library_backup({"sections": [SECTION_METADATA]})
    meta = backup["games"][0]["metadata"]
    assert meta["f95_url"] == url
    assert meta["ignored_sources"] == ["f95:100"]
    with closing(database.get_connection()) as conn:
        conn.execute("DELETE FROM games")
        conn.commit()
    result = apply_library_backup(backup, {"sections": [SECTION_METADATA]})
    assert result["created"] == 1
    restored = database.get_all_games()[0]
    assert restored["f95_url"] == url
    assert restored["ignored_sources"] == ["f95:100"]
    row, _info = _f95_row(api, restored["id"])
    assert row["turned_off"]


def test_readded_link_shows_turned_off(sources_env):
    from core.store_links import parse_store_link

    url = "https://www.dlsite.com/maniax/work/=/product_id/RJ123456.html"
    link = parse_store_link(url)
    assert link is not None
    game_id = database.add_game("Own Link Game", "/games/g.exe", "")
    database.replace_game_links(game_id, "user", [link])
    api = Api()
    assert api.set_game_source_ignored(game_id, "dlsite", "RJ123456", True)["success"]
    # Removing the link keeps the key; adding it back shows it turned off.
    assert api.update_game(game_id, {"links": []})["success"]
    assert database.get_game_links(game_id) == []
    assert api.update_game(game_id, {"links": [url]})["success"]
    info = api.get_game_sources(game_id)
    row = next(item for item in info["sources"] if item["site"] == "dlsite")
    assert row["turned_off"] and row["origin"] == "own"


def test_turned_off_ryuugames_link_gives_no_latest_version(sources_env):
    from core.sources.state import record_version
    from core.store_links import parse_store_link

    link = parse_store_link("https://www.ryuugames.com/?p=4242")
    assert link is not None
    game_id = database.add_game("Ryuu Game", "/games/g.exe", "", "1.0")
    database.replace_game_links(game_id, "user", [link])
    with closing(database.get_connection()) as conn, conn:
        _ = record_version(game_id, "ryuugames", "4242", "V1.2", at="", connection=conn)
    assert database.get_game(game_id)["latest_site"] == "ryuugames"
    api = Api()
    assert api.set_game_source_ignored(game_id, "ryuugames", "4242", True)["success"]
    game = database.get_game(game_id)
    assert (game["latest_version"], game["latest_site"]) == ("", "")
    assert api.set_game_source_ignored(game_id, "ryuugames", "4242", False)["success"]
    game = database.get_game(game_id)
    assert (game["latest_version"], game["latest_site"]) == ("V1.2", "ryuugames")


def test_site_off_rows_say_turned_off_in_settings(sources_env):
    game_id = database.add_game(
        "F95 Title", "/games/g.exe", "https://f95zone.to/threads/100/"
    )
    database.update_setting("sources_off", '["f95"]')
    api = Api()
    info = api.get_game_sources(game_id)
    f95_row = next(item for item in info["sources"] if item["site"] == "f95")
    assert f95_row["turned_off"] and f95_row["site_off"]


def test_sources_off_setting_drops_site_values_and_brings_them_back(
    sources_env, monkeypatch
):
    import threading

    game_id = database.add_game(
        "F95 Title", "/games/g.exe", "https://f95zone.to/threads/100/"
    )
    api = Api()
    _ = api.source_resolver.resolve_now([game_id])
    assert api.set_game_primary_source(game_id, "dlsite")["success"]
    assert database.get_game(game_id)["title"] == "DLsite EN Title"

    started: list[object] = []
    monkeypatch.setattr(
        threading,
        "Thread",
        lambda target, args=(), kwargs=None, daemon=None, name=None: type(
            "T", (), {"start": lambda self: started.append(target(*args))}
        )(),
    )
    bad = api.save_settings({"sources_off": "dlsite"})
    assert bad["success"] is False and bad["field"] == "sources_off"
    assert api.save_settings({"sources_off": ["dlsite", "fanza"]})["success"]
    assert api.get_settings()["sources_off"] == ["dlsite"]
    assert database.get_setting("sources_off") == '["dlsite"]'
    assert started  # the change was applied
    _ = api.source_resolver.resolve_now([game_id])
    assert database.get_game(game_id)["title"] == "F95 Title"
    info = api.get_game_sources(game_id)
    assert [row["site"] for row in info["sources"]] == ["f95"]
    assert info["ignored_sources"] == []

    assert api.save_settings({"sources_off": []})["success"]
    _ = api.source_resolver.resolve_now([game_id])
    assert database.get_game(game_id)["title"] == "DLsite EN Title"
    assert database.get_game(game_id)["primary_source"] == "dlsite"


def test_the_vndb_row_shows_its_status_and_new_sites_have_rows(sources_env):
    game_id = database.add_game("Novel", "/games/novel.exe")
    assert game_id is not None
    database.replace_game_links(
        game_id,
        "user",
        [
            {"url": "https://vndb.org/v17"},
            {"url": "https://store.steampowered.com/app/339800/"},
            {"url": "https://studio.itch.io/game"},
            {"url": "https://www.anime-sharing.com/threads/2144998/"},
        ],
    )
    database.upsert_game_source_state(
        game_id,
        "vndb",
        "v17",
        "own",
        dev_status="abandoned",
        status_at="2026-12-10T00:00:00Z",
    )
    api = Api()
    rows = {row["site"]: row for row in api.get_game_sources(game_id)["sources"]}
    assert set(rows) >= {"vndb", "steam", "itch", "animesharing"}
    assert rows["vndb"]["dev_status"] == "abandoned"
    assert [rows[s]["display_name"] for s in ("steam", "itch", "animesharing")] == [
        "Steam",
        "itch.io",
        "Anime-Sharing",
    ]
    assert all(rows[s]["dev_status"] == "" for s in ("steam", "itch", "animesharing"))
    # A status read for another VNDB ID is not this link's status.
    database.upsert_game_source_state(game_id, "vndb", "v18", "group")
    rows = {row["site"]: row for row in api.get_game_sources(game_id)["sources"]}
    assert rows["vndb"]["dev_status"] == ""


def test_source_undo_preserves_later_locked_edit_and_its_baseline(sources_env):
    game_id = database.add_game("F95 Title", "", "https://f95zone.to/threads/100/")
    assert game_id is not None
    api = Api()
    try:
        api.source_resolver.resolve_now([game_id])
        changed = api.set_game_primary_source(game_id, "dlsite")
        assert changed["changed"]
        assert api.update_game(game_id, {"locked_fields": ["title"]})["success"]
        assert api.update_game(game_id, {"title": "My pinned title"})["success"]
        assert api.update_game(game_id, changed["previous"])["success"]
        row = database.get_game(game_id)
        assert row["primary_source"] == ""
        assert row["developer"] == "F95 Dev"
        assert row["title"] == "My pinned title"
        assert json.loads(row[BASELINE_COLUMN])["title"] == "DLsite EN Title"
    finally:
        api.source_resolver.shutdown()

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
    monkeypatch.setattr(lewdcorner_plus, "start", lambda _trigger: None)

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


def test_ignore_group_source_rejects_own_and_supports_undo(sources_env):
    game_id = database.add_game(
        "F95 Title", "/games/g.exe", "https://f95zone.to/threads/100/"
    )
    assert game_id is not None

    api = Api()
    _ = api.source_resolver.resolve_now([game_id])

    # Own source cannot be ignored.
    bad = api.set_game_source_ignored(game_id, "f95", "100", True)
    assert bad["success"] is False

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

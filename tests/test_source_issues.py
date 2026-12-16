# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for device-local source issue detection (design D1)."""

from __future__ import annotations

import sqlite3

import pytest

from catalog_server.store import CATALOG_SCHEMA
from core import database
from core.source_choices import SOURCES_OFF_SETTING, forget_sites_off
from core.sources.issues import source_issues_for_games


@pytest.fixture
def issues_catalog(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()
    forget_sites_off()
    conn = sqlite3.connect(tmp_path / "catalog.db")
    conn.executescript(CATALOG_SCHEMA)
    yield conn
    conn.close()
    forget_sites_off()


def _ryuu_link(post_id: str) -> list[dict[str, str]]:
    return [
        {
            "source": "ryuugames",
            "id": post_id,
            "url": f"https://www.ryuugames.com/?p={post_id}",
        }
    ]


def test_better_source_for_ryuugames_game_with_group_f95_thread(issues_catalog):
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "ryuugames", "42"), ("g1", "f95", "100")],
    )
    issues_catalog.commit()
    game_id = database.add_game("Ryuu Game", "")
    database.replace_game_links(game_id, "page", _ryuu_link("42"))
    games = database.get_all_games()

    assert source_issues_for_games(games) == {game_id: ["better_source"]}


def test_better_source_skips_ignored_partner(issues_catalog):
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "ryuugames", "42"), ("g1", "f95", "100")],
    )
    issues_catalog.commit()
    game_id = database.add_game("Ryuu Game", "")
    database.replace_game_links(game_id, "page", _ryuu_link("42"))
    database.update_game(game_id, {"ignored_sources": ["f95:100"]})

    assert source_issues_for_games(database.get_all_games()) == {}


def test_better_source_skips_partner_held_by_another_game(issues_catalog):
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "ryuugames", "42"), ("g1", "f95", "100")],
    )
    issues_catalog.commit()
    ryuu_id = database.add_game("Ryuu Game", "")
    database.replace_game_links(ryuu_id, "page", _ryuu_link("42"))
    database.add_game("F95 Game", "", "https://f95zone.to/threads/100/")

    # Both full list and single-game slice must skip the claimed thread.
    assert source_issues_for_games(database.get_all_games()) == {}
    assert source_issues_for_games(database.get_games_by_ids([ryuu_id])) == {}


def test_better_source_respects_lc_rules_and_premium_tier(issues_catalog):
    issues_catalog.execute(
        "INSERT INTO lc_threads (thread_id, title, tier, url, first_seen, last_seen) "
        "VALUES (200, 'Free LC', 'free', 'https://lewdcorner.com/threads/200/', '', '')"
    )
    issues_catalog.execute(
        "INSERT INTO lc_threads (thread_id, title, tier, url, first_seen, last_seen) "
        "VALUES (201, 'Premium LC', 'premium', 'https://lewdcorner.com/threads/201/', '', '')"
    )
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [
            ("g_free", "ryuugames", "10"),
            ("g_free", "lc", "200"),
            ("g_prem", "ryuugames", "11"),
            ("g_prem", "lc", "201"),
        ],
    )
    issues_catalog.commit()
    free_id = database.add_game("Free LC Partner", "")
    database.replace_game_links(free_id, "page", _ryuu_link("10"))
    prem_id = database.add_game("Prem LC Partner", "")
    database.replace_game_links(prem_id, "page", _ryuu_link("11"))
    games = database.get_all_games()

    # LC disabled -> neither gets better_source.
    assert source_issues_for_games(games, lc_enabled=False, lc_plus=False) == {}
    # LC enabled, no Plus -> only free partner counts.
    assert source_issues_for_games(games, lc_enabled=True, lc_plus=False) == {
        free_id: ["better_source"]
    }
    # LC enabled + Plus -> both count.
    assert source_issues_for_games(games, lc_enabled=True, lc_plus=True) == {
        free_id: ["better_source"],
        prem_id: ["better_source"],
    }
    # Ignoring the LC partner excludes it from better_source.
    database.update_game(free_id, {"ignored_sources": ["lc:200"]})
    assert source_issues_for_games(
        database.get_all_games(), lc_enabled=True, lc_plus=True
    ) == {prem_id: ["better_source"]}


def test_source_gone_detected_and_cleared_when_thread_returns(issues_catalog):
    issues_catalog.execute(
        "INSERT INTO f95_threads (thread_id, title, url, first_seen, last_seen, removed_at) "
        "VALUES (300, 'Gone F95', 'https://f95zone.to/threads/300/', '', '', '2026-12-01T00:00:00Z')"
    )
    issues_catalog.execute(
        "INSERT INTO f95_threads (thread_id, title, url, first_seen, last_seen, removed_at) "
        "VALUES (301, 'Current F95', 'https://f95zone.to/threads/301/', '', '', NULL)"
    )
    issues_catalog.commit()

    gone_id = database.add_game("Gone", "", "https://f95zone.to/threads/300/")
    database.add_game("Current", "", "https://f95zone.to/threads/301/")
    database.add_game("Unknown", "", "https://f95zone.to/threads/999999/")

    assert source_issues_for_games(database.get_all_games()) == {
        gone_id: ["source_gone"]
    }

    # Thread comes back to current in a later catalog.
    issues_catalog.execute(
        "UPDATE f95_threads SET removed_at = NULL WHERE thread_id = 300"
    )
    issues_catalog.commit()
    assert source_issues_for_games(database.get_all_games()) == {}


def test_source_off_and_catalog_off(issues_catalog):
    issues_catalog.execute(
        "INSERT INTO f95_threads (thread_id, title, url, first_seen, last_seen, removed_at) "
        "VALUES (400, 'Gone F95', 'https://f95zone.to/threads/400/', '', '', '2026-12-01T00:00:00Z')"
    )
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [("g1", "ryuugames", "42"), ("g1", "f95", "401")],
    )
    issues_catalog.commit()

    ryuu_id = database.add_game("Ryuu Only", "")
    database.replace_game_links(ryuu_id, "page", _ryuu_link("42"))
    dual_id = database.add_game(
        "F95 + LC",
        "",
        "https://f95zone.to/threads/400/",
        lc_url="https://lewdcorner.com/threads/500/",
    )

    # Turn off Ryuugames and F95:
    # - ryuu_id: own source is off, no remaining check source -> source_off.
    #   F95 is also off, so group partner f95:401 cannot be used -> no better_source.
    # - dual_id: F95 is off, but LC is still in use -> no source_off; F95 is removed -> source_gone.
    database.update_setting(SOURCES_OFF_SETTING, '["ryuugames", "f95"]')
    forget_sites_off()
    assert source_issues_for_games(database.get_all_games()) == {
        ryuu_id: ["source_off"],
        dual_id: ["source_gone"],
    }

    # Turn only Ryuugames off (F95 back on): ryuu_id has both better_source and source_off.
    database.update_setting(SOURCES_OFF_SETTING, '["ryuugames"]')
    forget_sites_off()
    assert source_issues_for_games(database.get_all_games()) == {
        ryuu_id: ["better_source", "source_off"],
        dual_id: ["source_gone"],
    }

    # Catalog turned off: only source_off remains (no better_source, no source_gone).
    database.update_setting("catalog_enabled", "0")
    assert source_issues_for_games(database.get_all_games()) == {
        ryuu_id: ["source_off"]
    }


def test_api_get_games_and_get_games_by_ids_return_same_source_issues(issues_catalog):
    from core.api import Api
    from core.api_mixins.base import (
        SOURCES_RESOLVED_ONCE_SETTING,
        SOURCE_TAGS_MERGED_ONCE_SETTING,
    )

    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    issues_catalog.execute(
        "INSERT INTO f95_threads (thread_id, title, url, first_seen, last_seen, removed_at) "
        "VALUES (500, 'Gone', 'https://f95zone.to/threads/500/', '', '', '2026-12-01T00:00:00Z')"
    )
    issues_catalog.executemany(
        "INSERT INTO game_groups (group_key, src, id) VALUES (?, ?, ?)",
        [
            ("g1", "ryuugames", "10"),
            ("g1", "f95", "501"),
            ("g2", "ryuugames", "11"),
            ("g2", "f95", "502"),
        ],
    )
    issues_catalog.commit()

    better_id = database.add_game("Better", "")
    database.replace_game_links(better_id, "page", _ryuu_link("10"))
    claimed_ryuu_id = database.add_game("Claimed Partner", "")
    database.replace_game_links(claimed_ryuu_id, "page", _ryuu_link("11"))
    holder_id = database.add_game("Holder", "", "https://f95zone.to/threads/502/")
    gone_id = database.add_game("Gone", "", "https://f95zone.to/threads/500/")

    api = Api()
    try:
        all_by_id = {int(str(g["id"])): g for g in api.get_games()}
        for gid in (better_id, claimed_ryuu_id, holder_id, gone_id):
            partial = api.get_games_by_ids([gid])
            assert partial["success"] is True
            partial_game = partial["games"][0]
            assert partial_game.get("source_issues") == all_by_id[gid].get(
                "source_issues"
            )
        assert all_by_id[better_id]["source_issues"] == ["better_source"]
        assert all_by_id[gone_id]["source_issues"] == ["source_gone"]
        assert "source_issues" not in all_by_id[claimed_ryuu_id]
        assert "source_issues" not in all_by_id[holder_id]
    finally:
        if hasattr(api, "shutdown"):
            api.shutdown()

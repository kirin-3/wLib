# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for source migration matching, replace, unlink, version skip, and token undo."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest

from catalog_server.store import CATALOG_SCHEMA
from core import catalog_discover, database
from core.api import Api
from core.api_mixins.base import (
    SOURCES_RESOLVED_ONCE_SETTING,
    SOURCE_TAGS_MERGED_ONCE_SETTING,
)
from core.catalog import CatalogClient
from core.source_choices import SOURCES_OFF_SETTING, forget_sites_off
from core.sources.checkers import RyuugamesVersionChecker


@pytest.fixture(autouse=True)
def setup_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("core.database.DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    database.init_db()
    forget_sites_off()
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    database.update_setting("catalog_enabled", "1")
    database.update_setting("lc_enabled", "1")
    monkeypatch.setattr(
        CatalogClient, "start_background", lambda self, force=False: True
    )
    yield
    forget_sites_off()


def _make_catalog_and_index(tmp_path: Path) -> sqlite3.Connection:
    cat_path = tmp_path / "catalog.db"
    conn = sqlite3.connect(cat_path)
    conn.executescript(CATALOG_SCHEMA)
    # Current threads, removed threads, and Ryuugames posts.
    conn.executescript(
        """
        INSERT INTO f95_threads (thread_id, title, creator, version, url, first_seen, last_seen, removed_at) VALUES
          (1001, 'Partner Target', 'DevP', 'Ep.3 v0.5', 'https://f95zone.to/threads/1001/', '2026-01-01', '2026-01-01', NULL),
          (1002, 'Title Collision', 'DevT', 'v1.03', 'https://f95zone.to/threads/1002/', '2026-01-01', '2026-01-01', NULL),
          (1003, 'Final Edition', 'DevF', 'v1.02 Final', 'https://f95zone.to/threads/1003/', '2026-01-01', '2026-01-01', NULL),
          (1004, 'No Version Game', 'DevN', '', 'https://f95zone.to/threads/1004/', '2026-01-01', '2026-01-01', NULL),
          (1005, 'Removed Old Thread', 'DevR', '1.0', 'https://f95zone.to/threads/1005/', '2026-01-01', '2026-01-01', '2026-12-01T00:00:00Z'),
          (1006, 'Live Thread', 'DevL', '2.0', 'https://f95zone.to/threads/1006/', '2026-01-01', '2026-01-01', NULL),
          (1007, 'Off Site Thread', 'DevO', '1.5', 'https://f95zone.to/threads/1007/', '2026-01-01', '2026-01-01', NULL);
        INSERT INTO lc_threads (thread_id, title, creator, version, tier, url, first_seen, last_seen, removed_at) VALUES
          (2007, 'Off Site LC', 'DevO', '1.5', 'Free', 'https://lewdcorner.com/threads/2007/', '2026-01-01', '2026-01-01', NULL),
          (2008, 'Removed LC', 'DevRL', '1.0', 'Free', 'https://lewdcorner.com/threads/2008/', '2026-01-01', '2026-01-01', '2026-12-01T00:00:00Z');
        INSERT INTO ryuu_posts (post_id, title, raw_title, version, url, first_seen, last_seen, removed_at) VALUES
          (42, 'Title Collision', 'Title Collision', '1.0', 'https://www.ryuugames.com/?p=42', '2026-01-01', '2026-01-01', NULL);
        INSERT INTO game_groups (group_key, src, id) VALUES
          ('g:partner', 'ryuugames', '42'),
          ('g:partner', 'f95', '1001'),
          ('g:title', 'f95', '1002'),
          ('g:final', 'f95', '1003'),
          ('g:nover', 'f95', '1004'),
          ('g:live', 'f95', '1006'),
          ('g:offsite', 'f95', '1007'),
          ('g:offsite', 'lc', '2007');
        """
    )
    conn.commit()
    return conn


def _write_index(idx_path: Path) -> None:
    with closing(sqlite3.connect(idx_path)) as idx:
        idx.executescript(catalog_discover._SCHEMA)
        rows = [
            (
                "g:partner",
                "Partner Target",
                "partner target",
                "DevP",
                "Ep.3 v0.5",
                "f95",
                "",
                catalog_discover.SITE_BITS["f95"]
                | catalog_discover.SITE_BITS["ryuugames"],
                1001,
                None,
                "",
                "",
                "",
                42,
                555001,
                "",
                None,
                "",
                "ongoing",
                "Ren'Py",
                None,
                None,
                None,
                None,
                "",
                100,
                "partner target\ndevp",
            ),
            (
                "g:title",
                "Title Collision",
                "title collision",
                "DevT",
                "v1.03",
                "f95",
                "",
                catalog_discover.SITE_BITS["f95"],
                1002,
                None,
                "",
                "",
                "",
                None,
                None,
                "",
                None,
                "",
                "ongoing",
                "Ren'Py",
                None,
                None,
                None,
                None,
                "",
                100,
                "title collision\ndevt",
            ),
            (
                "g:final",
                "Final Edition",
                "final edition",
                "DevF",
                "v1.02 Final",
                "f95",
                "",
                catalog_discover.SITE_BITS["f95"],
                1003,
                None,
                "",
                "",
                "",
                None,
                None,
                "",
                None,
                "",
                "ongoing",
                "Ren'Py",
                None,
                None,
                None,
                None,
                "",
                100,
                "final edition\ndevf",
            ),
            (
                "g:nover",
                "No Version Game",
                "no version game",
                "DevN",
                "",
                "f95",
                "",
                catalog_discover.SITE_BITS["f95"],
                1004,
                None,
                "",
                "",
                "",
                None,
                None,
                "",
                None,
                "",
                "ongoing",
                "Ren'Py",
                None,
                None,
                None,
                None,
                "",
                100,
                "no version game\ndevn",
            ),
            (
                "g:live",
                "Live Thread",
                "live thread",
                "DevL",
                "2.0",
                "f95",
                "",
                catalog_discover.SITE_BITS["f95"],
                1006,
                None,
                "",
                "",
                "",
                None,
                None,
                "",
                None,
                "",
                "ongoing",
                "Ren'Py",
                None,
                None,
                None,
                None,
                "",
                100,
                "live thread\ndevl",
            ),
            (
                "g:offsite",
                "Off Site Thread",
                "off site thread",
                "DevO",
                "1.5",
                "f95",
                "",
                catalog_discover.SITE_BITS["f95"] | catalog_discover.SITE_BITS["lc"],
                1007,
                2007,
                "Free",
                "",
                "",
                None,
                None,
                "",
                None,
                "",
                "ongoing",
                "Ren'Py",
                None,
                None,
                None,
                None,
                "",
                100,
                "off site thread\ndevo",
            ),
        ]
        idx.executemany(
            f"INSERT INTO games VALUES ({','.join('?' * catalog_discover._GAME_COLUMNS)})",
            [(*row, row[2], "", "") for row in rows],
        )
        idx.executemany(
            "INSERT INTO entry_ids (kind, value, key) VALUES (?, ?, ?)",
            [
                ("steam", "555001", "g:partner"),
                ("ryuugames", "42", "g:partner"),
            ],
        )
        idx.executemany(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            [
                (catalog_discover.META_FORMAT, str(catalog_discover.INDEX_FORMAT)),
                (catalog_discover.META_BUILT_AT, "2026-12-01T00:00:00Z"),
            ],
        )
        idx.commit()


def _api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Api:
    api = Api()
    monkeypatch.setattr(api.catalog, "installed_sha256", lambda: "sha")
    _write_index(api.discover_index.path)
    return api


def test_match_library_games_modes_and_candidate_versions(tmp_path, monkeypatch):
    conn = _make_catalog_and_index(tmp_path)
    try:
        api = _api(tmp_path, monkeypatch)
        unlinked_id = database.add_game("Final Edition", "/games/Final/Game.exe")
        removed_id = database.add_game(
            "Title Collision",
            "/games/Removed/Game.exe",
            f95_url="https://f95zone.to/threads/1005/",
        )
        live_id = database.add_game(
            "Live Thread",
            "/games/Live/Game.exe",
            f95_url="https://f95zone.to/threads/1006/",
        )
        off_id = database.add_game(
            "Off Site Thread",
            "/games/Off/Game.exe",
            f95_url="https://f95zone.to/threads/1007/",
        )
        database.update_setting(SOURCES_OFF_SETTING, '["f95"]')
        forget_sites_off()

        # F95 is off -> off_id has only an off-site thread (mode=add), live_id also off-site!
        # Put live_id on LC so it stays a current thread in use (skipped).
        database.update_game(
            live_id, {"lc_url": "https://lewdcorner.com/threads/2007/"}
        )
        # Clear F95 off to test live F95 skipped, then test off-site separately.
        database.update_setting(SOURCES_OFF_SETTING, "[]")
        forget_sites_off()
        database.update_game(live_id, {"lc_url": ""})

        resp = api.match_library_games([unlinked_id, removed_id, live_id])
        assert resp["success"] is True
        # A working thread no longer skips the game; it gains nothing here.
        assert resp["skipped"] == []
        assert resp["no_additions"] == [live_id]
        results = cast(dict[str, dict[str, object]], resp["results"])
        assert results[str(unlinked_id)]["mode"] == "add"
        assert results[str(removed_id)]["mode"] == "replace"
        assert results[str(removed_id)]["removed_sites"] == ["f95"]
        cand = cast(dict[str, object], results[str(unlinked_id)]["match"])
        assert cand["version"] == "v1.02 Final"

        # With F95 turned off, off_id (only F95 thread) is accepted as mode=add
        # and gets the LC group partner (2007).
        database.update_setting(SOURCES_OFF_SETTING, '["f95"]')
        forget_sites_off()
        resp_off = api.match_library_games([off_id])
        assert resp_off["success"] is True
        assert resp_off["skipped"] == []
        off_res = cast(dict[str, dict[str, object]], resp_off["results"])[str(off_id)]
        assert off_res["mode"] == "add"
        assert off_res["status"] == "sure"
        assert cast(dict[str, object], off_res["match"])["lc_url"] == (
            "https://lewdcorner.com/threads/2007/"
        )

        # With include_live=True, a live game is accepted in mode=replace.
        database.update_setting(SOURCES_OFF_SETTING, "[]")
        forget_sites_off()
        resp_live = api.match_library_games([live_id], include_live=True)
        assert resp_live["success"] is True
        assert resp_live["skipped"] == []
        live_res = cast(dict[str, dict[str, object]], resp_live["results"])[
            str(live_id)
        ]
        assert live_res["mode"] == "replace"
    finally:
        conn.close()


def test_group_partner_wins_over_title_match_and_falls_back_when_none(
    tmp_path, monkeypatch
):
    conn = _make_catalog_and_index(tmp_path)
    try:
        api = _api(tmp_path, monkeypatch)
        # Title matches g:title ("Title Collision"), but Ryuugames link 42 is
        # grouped with g:partner (F95 1001). Group partner must win as the only candidate.
        ryuu_id = database.add_game("Title Collision", "/games/Ryuu/Game.exe")
        database.replace_game_links(
            ryuu_id,
            "page",
            [
                {
                    "source": "ryuugames",
                    "id": "42",
                    "url": "https://www.ryuugames.com/?p=42",
                }
            ],
        )
        # A second game with the same title and NO group partner uses name matching.
        plain_id = database.add_game("Title Collision", "/games/Plain/Game.exe")

        resp = api.match_library_games([ryuu_id, plain_id])
        assert resp["success"] is True
        results = cast(dict[str, dict[str, object]], resp["results"])
        ryuu_res = results[str(ryuu_id)]
        assert ryuu_res["status"] == "sure"
        assert len(cast(list[object], ryuu_res["candidates"])) == 1
        assert cast(dict[str, object], ryuu_res["match"])["key"] == "g:partner"

        plain_res = results[str(plain_id)]
        assert plain_res["status"] == "sure"
        assert cast(dict[str, object], plain_res["match"])["key"] == "g:title"
    finally:
        conn.close()


@pytest.mark.parametrize("second_group", [False, True])
def test_group_partner_requires_review_on_conflicting_store_evidence(
    tmp_path, monkeypatch, second_group
):
    with closing(_make_catalog_and_index(tmp_path)) as conn:
        if second_group:
            conn.execute(
                "INSERT INTO game_groups (group_key, src, id) VALUES ('g:title', 'steam', '555002')"
            )
            conn.commit()
        api = _api(tmp_path, monkeypatch)
        gid = database.add_game("Partner Target", "/games/Ryuu/Game.exe")
        database.replace_game_links(
            gid,
            "page",
            [
                {
                    "source": "ryuugames",
                    "id": "42",
                    "url": "https://www.ryuugames.com/?p=42",
                },
                {
                    "source": "steam",
                    "id": "555002",
                    "url": "https://store.steampowered.com/app/555002/",
                },
            ],
        )
        response = api.match_library_games([gid])
        result = cast(dict[str, dict[str, object]], response["results"])[str(gid)]
        assert result["status"] == "unsure"
        assert result["match"] is None
        assert "conflict" in cast(list[str], result["reasons"])
        candidates = cast(list[dict[str, str]], result["candidates"])
        expected = {"g:partner", "g:title"} if second_group else {"g:partner"}
        assert {c["key"] for c in candidates} == expected


def test_group_partner_disagrees_with_exact_folder_code(tmp_path, monkeypatch):
    with closing(_make_catalog_and_index(tmp_path)):
        api = _api(tmp_path, monkeypatch)
        with closing(sqlite3.connect(api.discover_index.path)) as idx:
            idx.execute(
                "INSERT INTO entry_ids (kind, value, key) VALUES ('dlsite', 'RJ123456', 'g:title')"
            )
            idx.commit()
        gid = database.add_game("Partner Target", "/games/RJ123456/Game.exe")
        database.replace_game_links(
            gid,
            "page",
            [
                {
                    "source": "ryuugames",
                    "id": "42",
                    "url": "https://www.ryuugames.com/?p=42",
                }
            ],
        )
        response = api.match_library_games([gid])
        result = cast(dict[str, dict[str, object]], response["results"])[str(gid)]
        assert result["status"] == "unsure"
        assert result["reasons"] == ["conflict"]
        candidates = cast(list[dict[str, str]], result["candidates"])
        assert {c["key"] for c in candidates} == {"g:partner", "g:title"}


def test_apply_replace_guard_busy_conflict_and_version_skip_rules(
    tmp_path, monkeypatch
):
    conn = _make_catalog_and_index(tmp_path)
    try:
        api = _api(tmp_path, monkeypatch)

        # Live thread refused without allow_live, allowed with allow_live=True.
        live_id = database.add_game(
            "Live Game",
            "/games/Live/Game.exe",
            f95_url="https://f95zone.to/threads/1006/",
            version="1.02",
        )
        refused = api.apply_game_match(live_id, "g:title", mode="replace")
        assert refused["success"] is False
        assert refused["error_code"] == "live_thread"

        # Busy game refused.
        monkeypatch.setattr(api, "_game_busy_reason", lambda _gid: "Game is running")
        busy = api.apply_game_match(live_id, "g:title", mode="replace", allow_live=True)
        assert busy["success"] is False
        assert busy["error_code"] == "game_busy"
        monkeypatch.setattr(api, "_game_busy_reason", lambda _gid: None)

        # Conflict with another game refused.
        other_id = database.add_game(
            "Other", "", f95_url="https://f95zone.to/threads/1002/"
        )
        conflict = api.apply_game_match(
            live_id, "g:title", mode="replace", allow_live=True
        )
        assert conflict["success"] is False
        assert conflict["error_code"] == "conflict"
        database.delete_game(other_id)

        # Live thread replaced with allow_live=True: 1.02 -> v1.03 (comparable, NOT skipped).
        ok_live = api.apply_game_match(
            live_id, "g:title", mode="replace", allow_live=True
        )
        assert ok_live["success"] is True
        assert ok_live["version_skipped"] == ""
        assert ok_live["undo_token"]
        g_live = cast(dict[str, object], database.get_game(live_id))
        assert g_live["f95_url"] == "https://f95zone.to/threads/1002/"
        assert not g_live["skipped_version"]

        # Removed thread replaced without allow_live: 1.02 -> Ep.3 v0.5 (unorderable -> SKIPPED).
        rem_id = database.add_game(
            "Removed Game",
            "/games/Rem/Game.exe",
            f95_url="https://f95zone.to/threads/1005/",
            version="1.02",
        )
        ok_rem = api.apply_game_match(rem_id, "g:partner", mode="replace")
        assert ok_rem["success"] is True
        assert ok_rem["version_skipped"] == "Ep.3 v0.5"
        g_rem = cast(dict[str, object], database.get_game(rem_id))
        assert g_rem["f95_url"] == "https://f95zone.to/threads/1001/"
        assert g_rem["skipped_version"] == "Ep.3 v0.5"

        # 1.02 -> v1.02 Final (same version spelled differently -> NOT skipped).
        final_id = database.add_game("Final", "", version="1.02")
        ok_final = api.apply_game_match(final_id, "g:final", mode="add")
        assert ok_final["success"] is True
        assert ok_final["version_skipped"] == ""
        assert not cast(dict[str, object], database.get_game(final_id))[
            "skipped_version"
        ]

        # No installed version -> NOT skipped even for Ep.3 v0.5.
        database.delete_game(rem_id)
        no_inst_id = database.add_game("No Installed", "", version="")
        ok_no_inst = api.apply_game_match(no_inst_id, "g:partner", mode="add")
        assert ok_no_inst["success"] is True
        assert ok_no_inst["version_skipped"] == ""

        # No catalog version -> NOT skipped.
        no_cat_id = database.add_game("No Cat Version", "", version="1.02")
        ok_no_cat = api.apply_game_match(no_cat_id, "g:nover", mode="add")
        assert ok_no_cat["success"] is True
        assert ok_no_cat["version_skipped"] == ""
    finally:
        conn.close()


def test_unlink_game_thread_and_ryuugames_fallback(tmp_path, monkeypatch):
    conn = _make_catalog_and_index(tmp_path)
    try:
        api = _api(tmp_path, monkeypatch)
        gid = database.add_game(
            "Fallback Game",
            "/games/Fallback/Game.exe",
            f95_url="https://f95zone.to/threads/1005/",
        )
        database.replace_game_links(
            gid,
            "page",
            [
                {
                    "source": "ryuugames",
                    "id": "42",
                    "url": "https://www.ryuugames.com/?p=42",
                }
            ],
        )

        # Live thread refused without allow_live.
        live_gid = database.add_game(
            "Live", "", f95_url="https://f95zone.to/threads/1006/"
        )
        assert api.unlink_game_thread(live_gid, "f95")["error_code"] == "live_thread"
        assert (
            api.unlink_game_thread(live_gid, "f95", allow_live=True)["success"] is True
        )

        # Removed F95 thread unlinked without allow_live.
        res = api.unlink_game_thread(gid, "f95")
        assert res["success"] is True
        assert res["undo_token"]
        game = cast(dict[str, object], database.get_game(gid))
        assert not game["f95_url"]
        assert [
            (link["source"], link["id"]) for link in database.get_game_links(gid)
        ] == [("ryuugames", "42")]

        # RyuugamesVersionChecker now selects the game!
        checker = RyuugamesVersionChecker()
        records = database.get_games_by_ids([gid])
        assert [g["id"] for g in checker.select(records)] == [gid]
    finally:
        conn.close()


def test_snapshot_covers_all_reset_columns_and_token_undo_restores_exact_state(
    tmp_path, monkeypatch
):
    conn = _make_catalog_and_index(tmp_path)
    try:
        api = _api(tmp_path, monkeypatch)
        # This test checks Undo's exact restore. The source resolver that a
        # link change wakes writes the same row from a background thread
        # (it rereads the game afterwards), so keep it out of the comparison.
        monkeypatch.setattr(api, "_game_links_changed", lambda _gid: None)
        assert api.source_resolver.wait_idle()
        gid = database.add_game(
            "Full State Game",
            "/games/Full/Game.exe",
            f95_url="https://f95zone.to/threads/1005/",
            version="1.02",
        )
        # Populate every reset column directly so we verify exact round-trip.
        with closing(database.get_connection()) as db_conn:
            db_conn.execute(
                "UPDATE games SET "
                "latest_version = '1.05', f95_latest_version = '1.05', "
                "f95_latest_at = '2026-11-01T00:00:00Z', latest_site = 'f95', "
                "skipped_version = '1.04', "
                "thread_main_post_last_edit_at = '2026-10-15T00:00:00Z', "
                "thread_main_post_checked_at = '2026-11-01T00:00:00Z', "
                "thread_completed = 1, thread_onhold = 1, thread_abandoned = 0, "
                "thread_states_at = '2026-11-01T00:00:00Z', "
                "screenshots = ?, overview = 'Old overview', "
                "original_title = 'Orig', aliases = ?, language = 'English', "
                "external_links = ?, f95_tags = 'rpg, 2d' "
                "WHERE id = ?",
                (
                    json.dumps(["https://attachments.f95zone.to/old1.jpg"]),
                    json.dumps(["Old Alias"]),
                    json.dumps(["https://patreon.com/dev"]),
                    gid,
                ),
            )
            db_conn.commit()
        database.replace_game_links(
            gid,
            "f95_post",
            [
                {
                    "source": "itch",
                    "id": "dev/old-post",
                    "url": "https://dev.itch.io/old-post",
                }
            ],
        )

        before_snap = database.snapshot_thread_reset_state(gid)
        assert before_snap is not None
        before_cols, before_posts = before_snap
        assert set(before_cols.keys()) == set(database.THREAD_RESET_COLUMNS)
        assert len(before_posts) == 1

        # 1. Replace removed thread and verify Undo restores every column & f95_post link.
        applied = api.apply_game_match(gid, "g:partner", mode="replace")
        assert applied["success"] is True
        token = str(applied["undo_token"])
        assert token
        mid = cast(dict[str, object], database.get_game(gid))
        assert mid["f95_url"] == "https://f95zone.to/threads/1001/"
        assert mid["overview"] == ""
        assert mid["skipped_version"] == "Ep.3 v0.5"
        # Undo restores source data only. Personal edits made since migration stay.
        database.update_game(
            gid, {"publisher": "New publisher", "development_status": "ongoing"}
        )

        undone = api.undo_game_match(gid, None, token)
        assert undone["success"] is True
        after_snap = database.snapshot_thread_reset_state(gid)
        assert after_snap == before_snap
        restored = cast(dict[str, object], database.get_game(gid))
        assert restored["publisher"] == "New publisher"
        assert restored["development_status"] == "ongoing"
        assert restored["f95_url"] == "https://f95zone.to/threads/1005/"
        assert {
            (link["source"], link["id"]) for link in database.get_game_links(gid)
        } == {("itch", "dev/old-post")}

        # 2. Unlink removed thread and verify Undo restores every column & f95_post link.
        unlinked = api.unlink_game_thread(gid, "f95")
        assert unlinked["success"] is True
        unlink_token = str(unlinked["undo_token"])
        assert not cast(dict[str, object], database.get_game(gid))["f95_url"]

        undone_unlink = api.undo_game_match(gid, None, unlink_token)
        assert undone_unlink["success"] is True
        assert database.snapshot_thread_reset_state(gid) == before_snap
        assert (
            cast(dict[str, object], database.get_game(gid))["f95_url"]
            == "https://f95zone.to/threads/1005/"
        )

        # 3. Later user edit to thread URL -> Undo refuses and keeps user's edit.
        applied2 = api.apply_game_match(gid, "g:partner", mode="replace")
        token2 = str(applied2["undo_token"])
        database.update_game(gid, {"f95_url": "https://f95zone.to/threads/77777/"})
        refused_undo = api.undo_game_match(gid, None, token2)
        assert refused_undo["success"] is False
        assert refused_undo["error_code"] == "thread_changed"
        assert (
            cast(dict[str, object], database.get_game(gid))["f95_url"]
            == "https://f95zone.to/threads/77777/"
        )
    finally:
        conn.close()


def test_replace_keeps_live_other_site_thread(tmp_path, monkeypatch):
    """Replacing a removed F95 thread keeps a current LC thread of another game copy."""
    conn = _make_catalog_and_index(tmp_path)
    try:
        api = _api(tmp_path, monkeypatch)
        gid = database.add_game(
            "Dead F95 Live LC",
            "/games/Dead/Game.exe",
            f95_url="https://f95zone.to/threads/1005/",
            lc_url="https://lewdcorner.com/threads/2999/",
            version="1.5",
        )
        result = api.apply_game_match(gid, "g:offsite", mode="replace")
        assert result["success"] is True
        game = cast(dict[str, object], database.get_game(gid))
        assert game["f95_url"] == "https://f95zone.to/threads/1007/"
        assert game["lc_url"] == "https://lewdcorner.com/threads/2999/"
    finally:
        conn.close()


def test_ignore_and_unlink_while_locked_reset_stale_observations_then_reconcile_on_unlock(
    tmp_path, monkeypatch
):
    """Ignoring or unlinking while locked clears stale observations without touching frozen values, then unlock re-resolves."""
    conn = _make_catalog_and_index(tmp_path)
    try:
        # Add a DLsite catalog entry with tag mapping and partner link to F95 1005.
        conn.executescript(
            """
            INSERT INTO meta (key, value) VALUES ('built_at', '2026-12-01T00:00:00Z');
            INSERT INTO f95_tag_names (id, name) VALUES (1, 'moe'), (2, 'rpg');
            INSERT INTO tag_map (site, tag_id, name, action, target) VALUES
              ('dlsite', '001', 'Moe', 'tag', 'moe'),
              ('dlsite', '*', '', 'keep', '');
            INSERT INTO dlsite_works (product_id, title, title_en, circle, circle_en, genres_en, url, first_seen, last_seen) VALUES
              ('RJ9001', 'タイトル', 'DLsite Title', 'サークル', 'DLsite Circle', '["Moe"]', 'https://www.dlsite.com/maniax/work/=/product_id/RJ9001.html', '2026-01-01', '2026-12-01');
            INSERT INTO game_groups (group_key, src, id) VALUES
              ('g:locked-combo', 'f95', '1005'),
              ('g:locked-combo', 'dlsite', 'RJ9001');
            """
        )
        conn.commit()

        api = _api(tmp_path, monkeypatch)
        try:
            gid = database.add_game(
                "Frozen User Title",
                "/games/LockedCombo/Game.exe",
                f95_url="https://f95zone.to/threads/1005/",
                tags="3dcg, moe, my-tag",
                screenshots=["https://attachments.f95zone.to/frozen-keep.jpg"],
                user_links=[
                    {
                        "source": "dlsite",
                        "id": "RJ9001",
                        "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ9001.html",
                    }
                ],
            )
            assert gid is not None
            _ = database.update_game(
                gid,
                {
                    "f95_tags": "3dcg",
                    "source_tags": json.dumps({"dlsite": ["moe"]}),
                    "f95_latest_version": "1.0",
                    "latest_version": "1.0",
                    "latest_site": "f95",
                    "overview": "Frozen user overview",
                    "locked_fields": ["title", "overview", "tags", "screenshots"],
                },
            )
            database.upsert_game_source_state(
                gid,
                "f95",
                "1005",
                "own",
                field_values={"title": "Removed Old Thread", "overview": "Stale F95"},
                values_at="2026-12-01T00:00:00Z",
                latest_version="1.0",
            )
            database.upsert_game_source_state(
                gid,
                "dlsite",
                "RJ9001",
                "own",
                field_values={"title": "DLsite Title", "tags": ["moe"]},
                values_at="2026-12-01T00:00:00Z",
            )

            # 1. Ignore DLsite while tags are locked: visible tags and edit baseline stay frozen.
            ignored_res = api.set_game_source_ignored(gid, "dlsite", "RJ9001", True)
            assert ignored_res["success"] is True
            row = cast(dict[str, object], database.get_game(gid))
            assert row["tags"] == "3dcg, moe, my-tag"
            assert json.loads(str(row["source_tags"])) == {"dlsite": ["moe"]}

            # 2. Unlink removed F95 thread while locked: stale F95 observation clears,
            # while frozen title, overview, tags and screenshots stay intact.
            unlinked = api.unlink_game_thread(gid, "f95")
            assert unlinked["success"] is True
            assert api.source_resolver.wait_idle(timeout=5.0)
            after_unlink = cast(dict[str, object], database.get_game(gid))
            assert after_unlink["f95_url"] == ""
            assert after_unlink["f95_latest_version"] == ""
            assert after_unlink["title"] == "Frozen User Title"
            assert after_unlink["overview"] == "Frozen user overview"
            assert after_unlink["tags"] == "3dcg, moe, my-tag"
            assert json.loads(str(after_unlink["screenshots"])) == [
                "https://attachments.f95zone.to/frozen-keep.jpg"
            ]
            states_after_unlink = database.get_game_source_states([gid]).get(gid, {})
            assert "f95" not in states_after_unlink

            # 3. Unlock tags -> reconciles against active sources (DLsite is ignored),
            # dropping "moe" while keeping F95's last "3dcg" and user's "my-tag".
            _ = api.update_game(
                gid, {"locked_fields": ["title", "overview", "screenshots"]}
            )
            assert api.source_resolver.wait_idle(timeout=5.0)
            after_unlock_tags = cast(dict[str, object], database.get_game(gid))
            assert after_unlock_tags["tags"] == "3dcg, my-tag"
            assert json.loads(str(after_unlock_tags["source_tags"])) == {"dlsite": []}
            # Locked title/overview still frozen.
            assert after_unlock_tags["title"] == "Frozen User Title"
            assert after_unlock_tags["overview"] == "Frozen user overview"

            # 4. Re-enable DLsite and unlock remaining fields -> manually edited title
            # retains implicit edit protection (no baseline -> user-set), while
            # DLsite's "moe" tag returns on active source reconciliation.
            _ = api.set_game_source_ignored(gid, "dlsite", "RJ9001", False)
            _ = api.update_game(gid, {"locked_fields": []})
            assert api.source_resolver.wait_idle(timeout=5.0)
            final = cast(dict[str, object], database.get_game(gid))
            assert final["title"] == "Frozen User Title"
            assert "moe" in str(final["tags"])
            assert "my-tag" in str(final["tags"])
        finally:
            api.source_resolver.shutdown()
    finally:
        conn.close()


def _add_vndb_partner_to_live_group(conn: sqlite3.Connection, api: Api) -> None:
    """Group VNDB v77 with the live F95 thread 1006 in catalog and index."""
    conn.execute(
        "INSERT INTO vndb_vns (vn_id, title, url, first_seen, last_seen) "
        "VALUES ('v77', 'Live Thread', 'https://vndb.org/v77', '', '')"
    )
    conn.execute(
        "INSERT INTO game_groups (group_key, src, id) VALUES ('g:live', 'vndb', 'v77')"
    )
    conn.commit()
    with closing(sqlite3.connect(api.discover_index.path)) as idx:
        idx.execute(
            "UPDATE games SET vndb_id = 'v77', sites = sites | ? WHERE key = 'g:live'",
            (catalog_discover.SITE_BITS["vndb"],),
        )
        idx.execute(
            "INSERT INTO entry_ids (kind, value, key) VALUES ('vndb', 'v77', 'g:live')"
        )
        idx.commit()


@pytest.mark.parametrize("include_live", [False, True])
def test_linked_game_reviews_additions_and_keeps_live_thread(
    tmp_path, monkeypatch, include_live
):
    conn = _make_catalog_and_index(tmp_path)
    try:
        api = _api(tmp_path, monkeypatch)
        _add_vndb_partner_to_live_group(conn, api)
        live_url = "https://f95zone.to/threads/1006/"
        live_id = database.add_game("Manual name", "/games/Custom/Game.exe", live_url)
        assert live_id is not None

        resp = api.match_library_games([live_id], include_live)
        assert resp["success"] is True
        assert resp["no_additions"] == []
        result = cast(dict[str, dict[str, object]], resp["results"])[str(live_id)]
        # A linked game is reviewed, never changed at once, and only adds.
        assert result["mode"] == "add"
        assert result["review_required"] is True
        candidate = cast(list[dict[str, object]], result["candidates"])[0]
        assert candidate["evidence"] == "group"
        assert candidate["selected"] == "vndb:v77"
        assert candidate["useful"] is True
        # The VNDB release status is new next to the F95 thread states.
        assert candidate["benefits"] == {"vndb:v77": ["status"]}

        applied = api.apply_game_match(
            live_id, candidate["key"], mode="add", selected=["vndb:v77"]
        )
        assert applied["success"] is True
        game = database.get_game(live_id)
        assert game["f95_url"] == live_url
        assert [link["id"] for link in database.get_game_links(live_id)] == ["v77"]

        undone = api.undo_game_match(live_id, applied.get("undo_token"))
        assert undone["success"] is True
        assert database.get_game_links(live_id) == []
        assert database.get_game(live_id)["f95_url"] == live_url
    finally:
        conn.close()


def test_add_never_replaces_a_live_thread(tmp_path, monkeypatch):
    conn = _make_catalog_and_index(tmp_path)
    try:
        api = _api(tmp_path, monkeypatch)
        live_url = "https://f95zone.to/threads/1006/"
        live_id = database.add_game("Live Thread", "/games/Live/Game.exe", live_url)
        assert live_id is not None
        _ = api.apply_game_match(live_id, "g:title", mode="add", selected=["f95:1002"])
        assert database.get_game(live_id)["f95_url"] == live_url
    finally:
        conn.close()


def test_rejected_addition_is_not_offered_again(tmp_path, monkeypatch):
    conn = _make_catalog_and_index(tmp_path)
    try:
        api = _api(tmp_path, monkeypatch)
        _add_vndb_partner_to_live_group(conn, api)
        live_id = database.add_game(
            "Live Thread", "/games/Live/Game.exe", "https://f95zone.to/threads/1006/"
        )
        assert live_id is not None
        database.update_game(live_id, {database.MATCH_REJECTIONS_COLUMN: ["vndb:v77"]})
        resp = api.match_library_games([live_id])
        assert resp["success"] is True
        assert resp["no_additions"] == [live_id]
        assert resp["results"] == {}
        stale = api.apply_game_match(live_id, "g:live", selected=["vndb:v77"])
        assert stale["success"] is False
        assert not database.get_game_links(live_id)
        database.update_game(
            live_id,
            {database.MATCH_REJECTIONS_COLUMN: [], "ignored_sources": ["vndb:v77"]},
        )
        assert api.match_library_games([live_id])["no_additions"] == [live_id]
        assert not api.apply_game_match(live_id, "g:live", selected=["vndb:v77"])[
            "success"
        ]
    finally:
        conn.close()


def test_linked_addition_skips_unordered_version_and_undo_is_guarded(
    tmp_path, monkeypatch
):
    conn = _make_catalog_and_index(tmp_path)
    try:
        api = _api(tmp_path, monkeypatch)
        ryuu_id = database.add_game("Partner Target", "/games/Ryuu/Game.exe")
        assert ryuu_id is not None
        database.update_game(ryuu_id, {"version": "1.02"})
        database.replace_game_links(
            ryuu_id,
            "page",
            [
                {
                    "source": "ryuugames",
                    "id": "42",
                    "url": "https://www.ryuugames.com/?p=42",
                }
            ],
        )
        resp = api.match_library_games([ryuu_id])
        result = cast(dict[str, dict[str, object]], resp["results"])[str(ryuu_id)]
        # A sure group partner of a linked game still goes to review.
        assert result["status"] == "sure"
        assert result["review_required"] is True
        match = cast(dict[str, object], result["match"])
        assert cast(dict[str, list[str]], match["benefits"])["f95:1001"] == ["status"]

        applied = api.apply_game_match(ryuu_id, "g:partner", mode="add")
        assert applied["success"] is True
        assert applied["version_skipped"] == "Ep.3 v0.5"
        assert database.get_game(ryuu_id)["skipped_version"] == "Ep.3 v0.5"

        # The user changes the thread afterwards: Undo leaves it alone.
        database.update_game(ryuu_id, {"f95_url": "https://f95zone.to/threads/1004/"})
        undone = api.undo_game_match(ryuu_id, applied.get("undo_token"))
        assert undone["success"] is False
        assert undone["error_code"] == "thread_changed"
        assert (
            database.get_game(ryuu_id)["f95_url"] == "https://f95zone.to/threads/1004/"
        )
    finally:
        conn.close()


def test_replace_keeps_locked_gallery_and_manual_edits(tmp_path, monkeypatch):
    conn = _make_catalog_and_index(tmp_path)
    try:
        api = _api(tmp_path, monkeypatch)
        monkeypatch.setattr(api, "_game_links_changed", lambda _gid: None)
        gid = database.add_game(
            "Locked Game",
            "/games/Locked/Game.exe",
            f95_url="https://f95zone.to/threads/1005/",
            version="1.02",
        )
        assert gid is not None
        gallery = ["https://attachments.f95zone.to/kept.jpg"]
        with closing(database.get_connection()) as db_conn:
            db_conn.execute(
                "UPDATE games SET screenshots = ?, thread_completed = 1, "
                "latest_version = '1.05', f95_latest_version = '1.05', "
                "latest_site = 'f95' WHERE id = ?",
                (json.dumps(gallery), gid),
            )
            db_conn.commit()
        database.update_game(
            gid,
            {
                "developer": "My Studio",
                database.LOCKED_FIELDS_COLUMN: ["screenshots", "developer"],
            },
        )

        applied = api.apply_game_match(gid, "g:partner", mode="replace")
        assert applied["success"] is True
        game = cast(dict[str, object], database.get_game(gid))
        assert game["f95_url"] == "https://f95zone.to/threads/1001/"
        # The locked gallery and the manual edit stay; tracking of the
        # removed thread is reset.
        assert json.loads(str(game["screenshots"])) == gallery
        assert game["developer"] == "My Studio"
        assert not game["thread_completed"]
        assert game["f95_latest_version"] != "1.05"

        undone = api.undo_game_match(gid, None, applied["undo_token"])
        assert undone["success"] is True
        game = cast(dict[str, object], database.get_game(gid))
        assert game["f95_url"] == "https://f95zone.to/threads/1005/"
        assert json.loads(str(game["screenshots"])) == gallery
        assert game["developer"] == "My Studio"
        assert game["thread_completed"]
    finally:
        conn.close()


def test_versionless_and_metadata_only_additions_keep_skips(tmp_path, monkeypatch):
    conn = _make_catalog_and_index(tmp_path)
    try:
        api = _api(tmp_path, monkeypatch)
        _add_vndb_partner_to_live_group(conn, api)

        # A thread without a catalog version leaves the skip alone.
        nover = database.add_game("No Version Game", "/games/NoVer/Game.exe")
        assert nover is not None
        database.update_game(nover, {"version": "1.0"})
        database.update_game(nover, {"skipped_version": "0.9"})
        assert database.get_game(nover)["skipped_version"] == "0.9"
        applied = api.apply_game_match(nover, "g:nover", mode="add")
        assert applied["success"] is True
        assert applied["version_skipped"] == ""
        assert database.get_game(nover)["skipped_version"] == "0.9"

        # A store link that gives no version leaves the skip alone, and Undo
        # keeps it too.
        live = database.add_game(
            "Live Thread", "/games/Live/Game.exe", "https://f95zone.to/threads/1006/"
        )
        assert live is not None
        database.update_game(live, {"version": "build 7"})
        database.update_game(live, {"skipped_version": "1.9"})
        added = api.apply_game_match(live, "g:live", mode="add", selected=["vndb:v77"])
        assert added["success"] is True
        assert added["version_skipped"] == ""
        assert database.get_game(live)["skipped_version"] == "1.9"
        assert api.undo_game_match(live, None, added["undo_token"])["success"]
        assert database.get_game(live)["skipped_version"] == "1.9"
        assert database.get_game_links(live) == []

        # An uninstalled game gets no skipped version.
        wish = database.add_game("Partner Target", "")
        assert wish is not None
        database.update_game(wish, {"version": "1.02"})
        wished = api.apply_game_match(wish, "g:partner", mode="add")
        assert wished["success"] is True
        assert wished["version_skipped"] == ""
        assert not database.get_game(wish)["skipped_version"]
    finally:
        conn.close()


def test_bulk_undo_restores_only_untouched_rows(tmp_path, monkeypatch):
    conn = _make_catalog_and_index(tmp_path)
    try:
        api = _api(tmp_path, monkeypatch)
        first = database.add_game("Final Edition", "/games/Final/Game.exe")
        second = database.add_game("Title Collision", "/games/Title/Game.exe")
        assert first is not None and second is not None
        one = api.apply_game_match(first, "g:final", mode="add")
        two = api.apply_game_match(second, "g:title", mode="add")
        assert one["success"] and two["success"]

        # The user edits the second game's thread before Undo.
        database.update_game(second, {"f95_url": "https://f95zone.to/threads/1004/"})
        assert api.undo_game_match(first, None, one["undo_token"])["success"] is True
        refused = api.undo_game_match(second, None, two["undo_token"])
        assert refused["success"] is False
        assert refused["error_code"] == "thread_changed"
        assert not database.get_game(first)["f95_url"]
        assert (
            database.get_game(second)["f95_url"] == "https://f95zone.to/threads/1004/"
        )
    finally:
        conn.close()


def test_selected_checker_uses_its_own_version_and_undo_protects_edits(
    tmp_path, monkeypatch
):
    with closing(_make_catalog_and_index(tmp_path)):
        api = _api(tmp_path, monkeypatch)
        gid = database.add_game("Partner Target", "/games/Target/Game.exe")
        assert gid is not None
        database.update_game(gid, {"version": "build 7"})
        match = api.match_library_games([gid])["results"][str(gid)]["match"]
        assert match["source_versions"] == {"f95": "Ep.3 v0.5", "ryuugames": "1.0"}
        applied = api.apply_game_match(gid, "g:partner", selected=["ryuugames:42"])
        assert applied["version_skipped"] == "1.0"
        database.replace_game_links(gid, "user", [])
        assert (
            api.undo_game_match(gid, None, applied["undo_token"])["error_code"]
            == "links_changed"
        )

        applied = api.apply_game_match(gid, "g:partner", selected=["f95:1001"])
        assert applied["version_skipped"] == "Ep.3 v0.5"
        database.update_game(gid, {"skipped_version": "2.0"})
        assert (
            api.undo_game_match(gid, None, applied["undo_token"])["error_code"]
            == "details_changed"
        )
        assert database.get_game(gid)["skipped_version"] == "2.0"

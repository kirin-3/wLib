# SPDX-License-Identifier: GPL-3.0-or-later
"""Bridge tests for game-thread matching (`match_game_names`, `match_library_games`,
`apply_game_match`, `undo_game_match`)."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest

from core import catalog_discover, database
from core.api import Api
from core.api_mixins.base import (
    SOURCES_RESOLVED_ONCE_SETTING,
    SOURCE_TAGS_MERGED_ONCE_SETTING,
)
from core.catalog import CatalogClient
from core.database import add_game, get_game, get_game_links, init_db, update_setting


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


def _write_index(path: Path) -> None:
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript(catalog_discover._SCHEMA)
        rows = [
            # CelSector: F95 + LC (Free) + Steam + DLsite
            (
                "g:celsector",
                "CelSector",
                "celsector",
                "DevC",
                "0.9.1",
                "f95",
                "",
                catalog_discover.SITE_BITS["f95"]
                | catalog_discover.SITE_BITS["lc"]
                | catalog_discover.SITE_BITS["steam"]
                | catalog_discover.SITE_BITS["dlsite"],
                1001,
                2001,
                "",
                "RJ01111111",
                "",
                None,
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
                "celsector\ndevc",
            ),
            # Eternum: F95 + LC (Premium)
            (
                "g:eternum",
                "Eternum",
                "eternum",
                "Caribdis",
                "0.8",
                "f95",
                "",
                catalog_discover.SITE_BITS["f95"] | catalog_discover.SITE_BITS["lc"],
                1002,
                2002,
                "Premium",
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
                "eternum\ncaribdis",
            ),
            # Three similar games for unsure candidate list
            (
                "g:alpha1",
                "Alpha Quest Chapter 1",
                "alpha quest chapter 1",
                "DevA",
                "1.0",
                "f95",
                "",
                catalog_discover.SITE_BITS["f95"],
                1011,
                None,
                "",
                "",
                "",
                None,
                None,
                "",
                None,
                "",
                "completed",
                "Ren'Py",
                None,
                None,
                None,
                None,
                "",
                100,
                "alpha quest chapter 1",
            ),
            (
                "g:alpha2",
                "Alpha Quest Chapter 2",
                "alpha quest chapter 2",
                "DevA",
                "1.0",
                "f95",
                "",
                catalog_discover.SITE_BITS["f95"],
                1012,
                None,
                "",
                "",
                "",
                None,
                None,
                "",
                None,
                "",
                "completed",
                "Ren'Py",
                None,
                None,
                None,
                None,
                "",
                100,
                "alpha quest chapter 2",
            ),
            (
                "g:alpha3",
                "Alpha Quest Chapter 3",
                "alpha quest chapter 3",
                "DevA",
                "1.0",
                "f95",
                "",
                catalog_discover.SITE_BITS["f95"],
                1013,
                None,
                "",
                "",
                "",
                None,
                None,
                "",
                None,
                "",
                "completed",
                "Ren'Py",
                None,
                None,
                None,
                None,
                "",
                100,
                "alpha quest chapter 3",
            ),
            (
                "g:alpha4",
                "Alpha Quest Chapter 4",
                "alpha quest chapter 4",
                "DevA",
                "1.0",
                "f95",
                "",
                catalog_discover.SITE_BITS["f95"],
                1014,
                None,
                "",
                "",
                "",
                None,
                None,
                "",
                None,
                "",
                "completed",
                "Ren'Py",
                None,
                None,
                None,
                None,
                "",
                100,
                "alpha quest chapter 4",
            ),
        ]
        conn.executemany(
            f"INSERT INTO games VALUES ({', '.join('?' * catalog_discover._GAME_COLUMNS)})",
            rows,
        )
        conn.executemany(
            "INSERT INTO entry_ids (kind, value, key) VALUES (?, ?, ?)",
            [
                ("f95", "1001", "g:celsector"),
                ("lc", "2001", "g:celsector"),
                ("steam", "555001", "g:celsector"),
                ("dlsite", "RJ01111111", "g:celsector"),
                ("f95", "1002", "g:eternum"),
                ("lc", "2002", "g:eternum"),
                ("f95", "1011", "g:alpha1"),
                ("f95", "1012", "g:alpha2"),
                ("f95", "1013", "g:alpha3"),
                ("f95", "1014", "g:alpha4"),
            ],
        )
        conn.executemany(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            [
                (catalog_discover.META_FORMAT, str(catalog_discover.INDEX_FORMAT)),
                (catalog_discover.META_CATALOG_SHA256, "sha"),
                (catalog_discover.META_BUILT_AT, "2026-12-01T00:00:00Z"),
            ],
        )
        conn.commit()


def _api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Api:
    api = Api()
    monkeypatch.setattr(api.catalog, "installed_sha256", lambda: "sha")
    _write_index(api.discover_index.path)
    return api


def _link_origins(game_id: int) -> list[tuple[str, str, str]]:
    with closing(database.get_connection()) as conn:
        return cast(
            list[tuple[str, str, str]],
            conn.execute(
                "SELECT source, external_id, origin FROM game_links WHERE game_id = ? ORDER BY source, external_id",
                (game_id,),
            ).fetchall(),
        )


# --- Task 2.2: match_game_names & match_library_games -----------------------


def test_match_unavailable_catalog_off_and_not_ready(tmp_path, monkeypatch):
    api = Api()
    assert api.match_game_names([{"name": "CelSector"}])["error_code"] == "not_ready"
    assert api.match_library_games([1])["error_code"] == "not_ready"

    update_setting("catalog_enabled", "0")
    assert api.match_game_names([{"name": "CelSector"}])["error_code"] == "catalog_off"
    assert api.match_library_games([1])["error_code"] == "catalog_off"


def test_match_input_validation_and_500_cap(tmp_path, monkeypatch):
    api = _api(tmp_path, monkeypatch)
    assert api.match_game_names("bad")["success"] is False
    assert api.match_library_games("bad")["success"] is False
    assert api.match_game_names([{"name": "x"}] * 501)["success"] is False
    assert api.match_library_games(list(range(1, 502)))["success"] is False


def test_match_game_names_sure_unsure_and_conflict(tmp_path, monkeypatch):
    update_setting("lc_enabled", "1")
    api = _api(tmp_path, monkeypatch)
    existing_id = add_game("Eternum", "", f95_url="https://f95zone.to/threads/1002/")

    resp = api.match_game_names(
        [
            {"name": "CelSector", "folder": "CelSector-0.9.1-pc"},
            {"name": "Alpha Quest", "folder": "Alpha Quest"},
            {"name": "Eternum", "folder": "Eternum-0.8-pc"},
            {"name": "Totally Unknown XYZ", "folder": ""},
        ]
    )
    assert resp["success"] is True
    results = cast(list[dict[str, object]], resp["results"])
    assert len(results) == 4

    # Sure match without conflict
    cel = results[0]
    assert cel["status"] == "sure"
    assert cel["version"] == "0.9.1"
    assert cel["conflict"] is None
    match = cast(dict[str, object], cel["match"])
    assert match["key"] == "g:celsector"
    assert match["f95_url"] == "https://f95zone.to/threads/1001/"
    assert match["lc_url"] == "https://lewdcorner.com/threads/2001/"
    assert match["sites"] == ["f95", "lc", "dlsite", "steam"]

    # Unsure match capped at 3 candidates
    alpha = results[1]
    assert alpha["status"] == "unsure"
    assert alpha["match"] is None
    assert len(cast(list[object], alpha["candidates"])) == 3

    # Sure match with library conflict
    et = results[2]
    assert et["status"] == "sure"
    assert et["conflict"] == {"id": existing_id, "title": "Eternum"}

    # No candidate
    none_res = results[3]
    assert none_res["status"] == "none"
    assert none_res["candidates"] == []


def test_match_library_games_skips_linked_and_uses_parent_for_x64(
    tmp_path, monkeypatch
):
    update_setting("lc_enabled", "1")
    api = _api(tmp_path, monkeypatch)

    linked_id = add_game(
        "Already Linked",
        "/games/Something/Game.exe",
        f95_url="https://f95zone.to/threads/9999/",
    )
    x64_id = add_game(
        "Untitled",
        "/games/CelSector-0.9.1-pc/x64/Game.exe",
    )

    resp = api.match_library_games([linked_id, x64_id])
    assert resp["success"] is True
    assert resp["skipped"] == [linked_id]
    results = cast(dict[str, dict[str, object]], resp["results"])
    assert str(linked_id) not in results
    entry = results[str(x64_id)]
    assert entry["status"] == "sure"
    assert entry["folder"] == "CelSector-0.9.1-pc"
    assert cast(dict[str, object], entry["match"])["key"] == "g:celsector"


# --- Task 2.3: apply_game_match & undo_game_match ---------------------------


def test_apply_fills_threads_and_store_links_with_user_origin_and_keeps_version(
    tmp_path, monkeypatch
):
    update_setting("lc_enabled", "1")
    api = _api(tmp_path, monkeypatch)
    gid = add_game("CelSector", "/games/CelSector/Game.exe", version="0.8.0")

    res = api.apply_game_match(gid, "g:celsector")
    assert res["success"] is True
    added = cast(dict[str, object], res["added"])
    assert added["f95_url"] == "https://f95zone.to/threads/1001/"
    assert added["lc_url"] == "https://lewdcorner.com/threads/2001/"
    assert len(cast(list[object], added["links"])) == 2

    game = cast(dict[str, object], get_game(gid))
    assert game["f95_url"] == "https://f95zone.to/threads/1001/"
    assert game["lc_url"] == "https://lewdcorner.com/threads/2001/"
    assert game["version"] == "0.8.0"
    assert _link_origins(gid) == [
        ("dlsite", "RJ01111111", "user"),
        ("steam", "555001", "user"),
    ]


def test_apply_keeps_existing_store_link_for_same_source(tmp_path, monkeypatch):
    update_setting("lc_enabled", "1")
    api = _api(tmp_path, monkeypatch)
    gid = add_game("CelSector", "/games/CelSector/Game.exe")
    database.add_game_links(
        gid,
        [
            {
                "source": "dlsite",
                "id": "RJ09999999",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ09999999.html",
            }
        ],
        origin="user",
    )

    res = api.apply_game_match(gid, "g:celsector")
    assert res["success"] is True
    added = cast(dict[str, object], res["added"])
    added_sources = {
        cast(dict[str, str], link)["source"]
        for link in cast(list[object], added["links"])
    }
    assert added_sources == {"steam"}

    links = {(link["source"], link["id"]) for link in get_game_links(gid)}
    assert links == {("dlsite", "RJ09999999"), ("steam", "555001")}
    game = cast(dict[str, object], get_game(gid))
    assert game["f95_url"] == "https://f95zone.to/threads/1001/"
    assert game["lc_url"] == "https://lewdcorner.com/threads/2001/"


def test_apply_follows_lc_enabled_and_lc_plus_rules(tmp_path, monkeypatch):
    api = _api(tmp_path, monkeypatch)

    # LC turned off -> only F95 + store links
    update_setting("lc_enabled", "0")
    g1 = add_game("CelSector", "/games/CelSector/Game.exe")
    res1 = api.apply_game_match(g1, "g:celsector")
    assert res1["success"] is True
    game1 = cast(dict[str, object], get_game(g1))
    assert game1["f95_url"] == "https://f95zone.to/threads/1001/"
    assert not game1["lc_url"]
    assert {(link["source"], link["id"]) for link in get_game_links(g1)} == {
        ("dlsite", "RJ01111111"),
        ("steam", "555001"),
    }

    # LC on, Premium thread without LC Plus -> only F95
    update_setting("lc_enabled", "1")
    update_setting("lc_plus_mode", "no")
    g2 = add_game("Eternum", "/games/Eternum/Game.exe")
    res2 = api.apply_game_match(g2, "g:eternum")
    assert res2["success"] is True
    game2 = cast(dict[str, object], get_game(g2))
    assert game2["f95_url"] == "https://f95zone.to/threads/1002/"
    assert not game2["lc_url"]

    # With LC Plus -> Premium LC thread is added too
    api.undo_game_match(g2, res2["added"])
    update_setting("lc_plus_mode", "yes")
    res3 = api.apply_game_match(g2, "g:eternum")
    assert res3["success"] is True
    game3 = cast(dict[str, object], get_game(g2))
    assert game3["lc_url"] == "https://lewdcorner.com/threads/2002/"


def test_apply_refuses_conflicts_by_f95_lc_and_store_link(tmp_path, monkeypatch):
    update_setting("lc_enabled", "1")
    api = _api(tmp_path, monkeypatch)

    # Conflict by F95 URL
    owner_f95 = add_game("Owner F95", "", f95_url="https://f95zone.to/threads/1001/")
    target = add_game("Target", "/games/CelSector/Game.exe")
    r1 = api.apply_game_match(target, "g:celsector")
    assert r1["success"] is False
    assert r1["error_code"] == "conflict"
    assert r1["conflict"] == {"id": owner_f95, "title": "Owner F95"}

    # Conflict by LC URL
    database.delete_game(owner_f95)
    owner_lc = add_game("Owner LC", "", lc_url="https://lewdcorner.com/threads/2001/")
    r2 = api.apply_game_match(target, "g:celsector")
    assert r2["success"] is False
    assert r2["error_code"] == "conflict"
    assert r2["conflict"] == {"id": owner_lc, "title": "Owner LC"}

    # Conflict by store link
    database.delete_game(owner_lc)
    owner_link = add_game("Owner Link", "")
    database.add_game_links(
        owner_link,
        [
            {
                "source": "steam",
                "id": "555001",
                "url": "https://store.steampowered.com/app/555001/",
            }
        ],
        origin="user",
    )
    r3 = api.apply_game_match(target, "g:celsector")
    assert r3["success"] is False
    assert r3["error_code"] == "conflict"
    assert r3["conflict"] == {"id": owner_link, "title": "Owner Link"}


def test_apply_and_undo_refuse_when_game_is_busy(tmp_path, monkeypatch):
    api = _api(tmp_path, monkeypatch)
    gid = add_game("CelSector", "/games/CelSector/Game.exe")
    monkeypatch.setattr(api, "_game_busy_reason", lambda _gid: "Updating files")

    r_apply = api.apply_game_match(gid, "g:celsector")
    assert r_apply["success"] is False
    assert r_apply["error_code"] == "game_busy"

    r_undo = api.undo_game_match(gid, {"f95_url": "https://f95zone.to/threads/1001/"})
    assert r_undo["success"] is False
    assert r_undo["error_code"] == "game_busy"


def test_undo_only_clears_unchanged_added_fields_and_links(tmp_path, monkeypatch):
    update_setting("lc_enabled", "1")
    api = _api(tmp_path, monkeypatch)
    gid = add_game("CelSector", "/games/CelSector/Game.exe")
    database.add_game_links(
        gid,
        [
            {
                "source": "itch",
                "id": "dev/custom",
                "url": "https://dev.itch.io/custom",
            }
        ],
        origin="user",
    )

    applied = api.apply_game_match(gid, "g:celsector")
    assert applied["success"] is True

    # User edits F95 URL to a different thread before clicking Undo.
    database.update_game(gid, {"f95_url": "https://f95zone.to/threads/99999/"})

    undone = api.undo_game_match(gid, applied["added"])
    assert undone["success"] is True
    removed = cast(dict[str, object], undone["removed"])
    assert removed["f95_url"] is False
    assert removed["lc_url"] is True
    assert removed["links"] == 2

    game = cast(dict[str, object], get_game(gid))
    # User's edited F95 URL stays; added LC URL and store links are removed;
    # pre-existing itch link stays.
    assert game["f95_url"] == "https://f95zone.to/threads/99999/"
    assert not game["lc_url"]
    assert {(link["source"], link["id"]) for link in get_game_links(gid)} == {
        ("itch", "dev/custom")
    }


def test_apply_and_undo_queue_the_source_resolver(tmp_path, monkeypatch):
    # Like a thread change in Game Detail, linking must resolve the game's sources.
    update_setting("lc_enabled", "1")
    api = _api(tmp_path, monkeypatch)
    queued: list[object] = []
    monkeypatch.setattr(api.source_resolver, "enqueue", queued.append)
    gid = add_game("CelSector", "/games/CelSector/Game.exe")

    res = api.apply_game_match(gid, "g:celsector")
    assert res["success"] is True
    assert res["changed_game_ids"] == [gid]
    assert queued == [[gid]]

    undo = api.undo_game_match(gid, res["added"])
    assert undo["success"] is True
    assert undo["changed_game_ids"] == [gid]
    assert queued == [[gid], [gid]]

# SPDX-License-Identifier: GPL-3.0-or-later
import os
import sqlite3
import time
from contextlib import closing

import pytest

from core import database
from core.library_backup import SYNC_SECTIONS, apply_library_backup, build_sync_backup
from core.source_choices import sites_off
from core.sources import state
from core.sources.base import DevStatus

F95 = "https://f95zone.to/threads/game.100/"
LC = "https://lewdcorner.com/threads/200/"
# The latest site values wLib 1.1.0 accepts ("" and "both" plus its providers).
V110_LATEST_SITES = {"", "both", "f95", "lc", "dlsite", "vndb", "ryuugames"}


def _game(game_id: int) -> dict[str, object]:
    game = database.get_game(game_id)
    assert game is not None
    return game


def _rows(game_id: int) -> dict[str, dict[str, object]]:
    return database.get_game_source_states([game_id]).get(game_id, {})


def _record(game_id: int, site: str, ext: str, version: str, at: str = "") -> None:
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        _ = state.record_version(game_id, site, ext, version, at=at, connection=conn)


def _status(game_id: int, site: str, ext: str, status: DevStatus, at: str = "") -> None:
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        _ = state.record_status(game_id, site, ext, status, at=at, connection=conn)


def _sync_time() -> str:
    return database.get_setting("sync_local_modified_at") or ""


@pytest.fixture
def both_sites() -> int:
    database.init_db()
    database.update_setting("lc_enabled", "true")
    game_id = database.add_game("Both", "/both", F95, "0.1", lc_url=LC, lc_mode="on")
    assert game_id is not None
    return game_id


def test_f95_version_writes_row_and_legacy_columns(both_sites: int):
    _record(both_sites, "f95", "100", "0.5", "2026-01-01T00:00:00Z")
    game = _game(both_sites)
    assert (game["f95_latest_version"], game["f95_latest_at"]) == (
        "0.5",
        "2026-01-01T00:00:00Z",
    )
    assert (game["latest_version"], game["latest_site"]) == ("0.5", "f95")
    assert _rows(both_sites)["f95"]["latest_version"] == "0.5"


@pytest.mark.parametrize(
    ("f95", "lc", "winner"),
    [
        (
            ("1.0", "2026-01-01T00:00:00Z"),
            ("1.0", "2026-01-02T00:00:00Z"),
            ("1.0", "both"),
        ),
        (
            ("1.0", "2026-01-01T00:00:00Z"),
            ("1.1", "2026-01-01T00:00:00Z"),
            ("1.1", "lc"),
        ),
        (
            ("1.2", "2026-01-01T00:00:00Z"),
            ("1.1", "2026-01-03T00:00:00Z"),
            ("1.2", "f95"),
        ),
        # Versions that do not compare: the one posted last wins.
        (
            ("final", "2026-01-01T00:00:00Z"),
            ("ep. 4", "2026-01-03T00:00:00Z"),
            ("ep. 4", "lc"),
        ),
    ],
)
def test_pick_latest_rules(both_sites: int, f95, lc, winner):
    _record(both_sites, "f95", "100", *f95)
    _record(both_sites, "lc", "200", *lc)
    game = _game(both_sites)
    assert (game["latest_version"], game["latest_site"]) == winner
    assert game["latest_site"] in V110_LATEST_SITES


def test_inactive_lc_does_not_decide_but_keeps_its_row(both_sites: int):
    database.update_game(both_sites, {"lc_mode": "off"})
    _record(both_sites, "f95", "100", "1.0")
    _record(both_sites, "lc", "200", "2.0")
    game = _game(both_sites)
    assert (game["latest_version"], game["latest_site"]) == ("1.0", "f95")
    assert game["lc_latest_version"] == "2.0"
    assert _rows(both_sites)["lc"]["latest_version"] == "2.0"


def test_ryuugames_decides_only_without_f95_and_active_lc():
    database.init_db()
    ryuu = database.add_game("Ryuu", "/ryuu")
    with_f95 = database.add_game("F95 and Ryuu", "/f", F95)
    assert ryuu is not None and with_f95 is not None
    link = {"source": "ryuugames", "id": "77", "url": "https://www.ryuugames.com/?p=77"}
    database.replace_game_links(ryuu, "user", [link])
    database.replace_game_links(with_f95, "user", [link])
    _record(ryuu, "ryuugames", "77", "1.3")
    _record(with_f95, "f95", "100", "0.2")
    _record(with_f95, "ryuugames", "77", "9.9")
    assert (_game(ryuu)["latest_version"], _game(ryuu)["latest_site"]) == (
        "1.3",
        "ryuugames",
    )
    assert (_game(with_f95)["latest_version"], _game(with_f95)["latest_site"]) == (
        "0.2",
        "f95",
    )


def test_f95_status_decides_for_both_sites_and_lc_completed_flag(both_sites: int):
    _status(both_sites, "lc", "200", "completed", "2026-01-01T00:00:00Z")
    game = _game(both_sites)
    # No F95 status yet: the flags stay as F95 left them, LC Completed is set.
    assert game["lc_thread_completed"] == 1
    _status(both_sites, "f95", "100", "abandoned", "2026-01-02T00:00:00Z")
    game = _game(both_sites)
    assert (
        game["thread_completed"],
        game["thread_abandoned"],
        game["thread_onhold"],
    ) == (
        0,
        1,
        0,
    )
    _status(both_sites, "f95", "100", "completed")
    assert _game(both_sites)["thread_completed"] == 1


def test_lc_status_decides_for_lc_only_game():
    database.init_db()
    game_id = database.add_game("LC only", "/lc", lc_url=LC)
    assert game_id is not None
    _status(game_id, "lc", "200", "onhold")
    game = _game(game_id)
    assert (
        game["thread_completed"],
        game["thread_onhold"],
        game["thread_abandoned"],
    ) == (
        0,
        1,
        0,
    )


def test_migration_runs_twice_on_a_v110_shaped_database():
    database.init_db()
    game_id = database.add_game("Kept", "/kept", F95)
    assert game_id is not None
    database.upsert_game_source_state(
        game_id, "dlsite", "RJ01", "own", field_values={"title": "Kept"}
    )
    with closing(database.get_connection()) as conn:
        # v1.1.0 had no status columns.
        _ = conn.execute("ALTER TABLE game_source_state DROP COLUMN dev_status")
        _ = conn.execute("ALTER TABLE game_source_state DROP COLUMN status_at")
        _ = conn.execute("PRAGMA user_version = 0")
        conn.commit()
    for _round in range(2):
        database.init_db()
        with closing(database.get_connection()) as conn:
            _ = conn.execute("PRAGMA user_version = 0")
            conn.commit()
    with closing(database.get_connection()) as conn:
        columns = [
            str(row[1])
            for row in conn.execute("PRAGMA table_info(game_source_state)").fetchall()
        ]
    assert columns.count("dev_status") == 1 and columns.count("status_at") == 1
    rows = _rows(game_id)
    assert rows["dlsite"]["field_values"] == {"title": "Kept"}
    assert rows["f95"]["external_id"] == "100"


def test_live_at_migration_is_additive_and_runs_twice():
    database.init_db()
    game_id = database.add_game("Live", "/live", "")
    assert game_id is not None
    database.upsert_game_source_state(
        game_id, "vndb", "v17", "own", field_values={"title": "Live"}
    )
    with closing(database.get_connection()) as conn:
        # Before vndb-steam-providers the table had no read time.
        _ = conn.execute("ALTER TABLE game_source_state DROP COLUMN live_at")
        _ = conn.execute("PRAGMA user_version = 0")
        conn.commit()
    for _round in range(2):
        database.init_db()
        with closing(database.get_connection()) as conn:
            _ = conn.execute("PRAGMA user_version = 0")
            conn.commit()
    with closing(database.get_connection()) as conn:
        columns = [
            str(row[1])
            for row in conn.execute("PRAGMA table_info(game_source_state)").fetchall()
        ]
    assert columns.count("live_at") == 1
    row = _rows(game_id)["vndb"]
    assert row["field_values"] == {"title": "Live"} and row["live_at"] == ""
    # A write keeps the read time unless it gives one; a new ID clears it.
    database.upsert_game_source_state(
        game_id, "vndb", "v17", "own", live_at="2026-12-10T00:00:00Z"
    )
    database.upsert_game_source_state(
        game_id, "vndb", "v17", "own", field_values={"title": "Again"}
    )
    assert _rows(game_id)["vndb"]["live_at"] == "2026-12-10T00:00:00Z"
    database.upsert_game_source_state(game_id, "vndb", "v18", "own")
    assert _rows(game_id)["vndb"]["live_at"] == ""


def test_live_read_time_never_travels_in_backups_or_sync():
    from core.library_backup import build_library_backup, SUPPORTED_SECTIONS

    database.init_db()
    game_id = database.add_game("Live", "/live", "")
    assert game_id is not None
    database.upsert_game_source_state(
        game_id,
        "vndb",
        "v17",
        "own",
        field_values={"title": "Live"},
        live_at="2026-12-10T01:02:03Z",
    )
    backup = build_library_backup({"sections": list(SUPPORTED_SECTIONS)})
    sync = build_sync_backup("2026-12-10T00:00:00Z", "device")
    for data in (backup, sync):
        text = str(data)
        assert "live_at" not in text and "2026-12-10T01:02:03Z" not in text


def test_prune_keeps_the_sites_it_is_given(both_sites: int):
    database.update_game(both_sites, {"lc_mode": "off", "lc_latest_version": "0.4"})
    assert _rows(both_sites)["lc"]["latest_version"] == "0.4"
    database.prune_game_source_states(both_sites, ["f95", "lc"])
    assert _rows(both_sites)["lc"]["latest_version"] == "0.4"
    database.prune_game_source_states(both_sites, ["f95"])
    assert "lc" not in _rows(both_sites)


def test_reconcile_takes_a_downgrade_edit(both_sites: int):
    _record(both_sites, "f95", "100", "0.5")
    with closing(database.get_connection()) as conn:
        # What wLib 1.1.0 does: it edits only the legacy columns.
        _ = conn.execute(
            "UPDATE games SET f95_latest_version = '0.6', thread_completed = 1 "
            + "WHERE id = ?",
            (both_sites,),
        )
        conn.commit()
    before = _sync_time()
    database.init_db()
    row = _rows(both_sites)["f95"]
    assert (row["latest_version"], row["dev_status"]) == ("0.6", "completed")
    assert _sync_time() == before
    # The columns were never written by the reconcile.
    assert _game(both_sites)["latest_version"] == "0.5"


def test_reconcile_after_sync_merge_from_older_peer(both_sites: int):
    _record(both_sites, "lc", "200", "0.7")
    payload = build_sync_backup("2030-01-01T00:00:00Z", "older-peer")
    games = payload["games"]
    assert isinstance(games, list)
    metadata = games[0]["metadata"]
    metadata["lc_latest_version"] = "0.8"
    metadata["lc_latest_at"] = "2026-05-01T00:00:00Z"
    _ = apply_library_backup(
        payload, {"sections": ["metadata", "user_state"]}, sync=True
    )
    row = _rows(both_sites)["lc"]
    assert (row["latest_version"], row["latest_at"]) == ("0.8", "2026-05-01T00:00:00Z")


def test_reconcile_leaves_sync_time_alone(both_sites: int):
    with closing(database.get_connection()) as conn:
        _ = conn.execute("DELETE FROM game_source_state")
        conn.commit()
    before = _sync_time()
    assert database.reconcile_source_state() == 2
    assert database.reconcile_source_state() == 0
    assert _sync_time() == before


def test_startup_probe_stops_at_first_difference_and_rechecks_before_writing(
    both_sites: int, monkeypatch
):
    from core.sources import legacy_state

    with closing(database.get_connection()) as conn:
        conn.execute("DELETE FROM game_source_state")
        conn.commit()
        original = legacy_state._site_state
        calls = []

        def counted(*args):
            calls.append(args[1])
            return original(*args)

        monkeypatch.setattr(legacy_state, "_site_state", counted)
        assert legacy_state.needs_legacy_reconcile(None, conn)
        assert len(calls) == 1
        assert not conn.in_transaction
        assert state.reconcile_legacy_state(connection=conn, dry_run=True) == 2
        assert not conn.in_transaction
        conn.execute(
            "UPDATE games SET f95_latest_version = 'later' WHERE id = ?", (both_sites,)
        )
        conn.commit()
    assert database.reconcile_source_state() == 2
    assert _rows(both_sites)["f95"]["latest_version"] == "later"
    assert database.reconcile_source_state() == 0


def test_reconcile_of_ten_thousand_games_is_fast():
    database.init_db()
    with closing(database.get_connection()) as conn:
        conn.executemany(
            "INSERT INTO games (title, exe_path, f95_url, lc_url, f95_latest_version, "
            + "lc_latest_version, thread_completed) VALUES (?, '', ?, ?, '1.0', '1.1', 0)",
            [
                (
                    f"Game {index}",
                    f"https://f95zone.to/threads/{index + 1}/",
                    f"https://lewdcorner.com/threads/{index + 1}/",
                )
                for index in range(10_000)
            ],
        )
        conn.commit()
    # The first start after the upgrade creates every row.
    started = time.perf_counter()
    assert database.reconcile_source_state() == 20_000
    first = time.perf_counter() - started
    assert first < (0.4 if not os.environ.get("CI") else 2.0), (
        f"first reconcile took {first:.3f}s"
    )
    # Every start runs it; a start with nothing to change must stay cheap.
    started = time.perf_counter()
    assert database.reconcile_source_state() == 0
    elapsed = time.perf_counter() - started
    limit = 0.2 if not os.environ.get("CI") else 1.0
    assert elapsed < limit, f"reconcile took {elapsed:.3f}s"


def test_upsert_resets_status_for_a_new_thread(both_sites: int):
    _status(both_sites, "f95", "100", "onhold", "2026-01-01T00:00:00Z")
    database.upsert_game_source_state(
        both_sites, "f95", "101", "own", latest_version="2"
    )
    row = _rows(both_sites)["f95"]
    assert (row["dev_status"], row["status_at"], row["latest_version"]) == ("", "", "2")


def test_missing_game_changes_nothing():
    database.init_db()
    with closing(database.get_connection()) as conn:
        assert state.resolve_latest(999, connection=conn) == {}
        assert state.legacy_matches_rows(999, connection=conn) == {}


@pytest.mark.parametrize(
    "flags",
    [
        # LC-only: the LC Completed flag disagrees with the Completed flag.
        {"thread_completed": 0, "lc_thread_completed": 1},
        {"thread_completed": 1, "lc_thread_completed": 0},
        # Several thread flags at once.
        {"thread_completed": 0, "thread_onhold": 1, "thread_abandoned": 1},
        {"thread_completed": 1, "thread_onhold": 1, "thread_abandoned": 0},
    ],
)
@pytest.mark.parametrize("f95", ["", F95])
@pytest.mark.parametrize("lc_mode", ["on", "off"])
def test_rows_read_back_to_the_same_columns(
    f95: str, flags: dict[str, int], lc_mode: str
):
    database.init_db()
    database.update_setting("lc_enabled", "true")
    game_id = database.add_game(
        "Flags", "/flags", f95, "0.1", lc_url=LC, lc_mode=lc_mode
    )
    assert game_id is not None
    with closing(database.get_connection()) as conn:
        _ = conn.execute(
            f"UPDATE games SET {', '.join(f'{name} = ?' for name in flags)} "
            + "WHERE id = ?",
            (*flags.values(), game_id),
        )
        conn.commit()
    _ = database.reconcile_source_state([game_id])
    with closing(database.get_connection()) as conn:
        assert state.legacy_matches_rows(game_id, connection=conn) == {}


@pytest.mark.parametrize("primary", ["f95", "lc"])
def test_lc_status_is_retained_without_overriding_f95(both_sites: int, primary: str):
    _ = database.update_game(both_sites, {"primary_source": primary})
    assert database.store_thread_update(
        both_sites, "f95", F95, ("1.0", ""), states=database.ThreadStates(False, False)
    )
    assert database.store_thread_update(
        both_sites, "lc", LC, ("1.1", ""), states=database.ThreadStates(False, True)
    )
    assert _rows(both_sites)["lc"]["dev_status"] == "abandoned"
    assert not _game(both_sites)["thread_abandoned"]
    assert database.reconcile_source_state([both_sites]) == 0
    assert database.store_thread_update(
        both_sites, "lc", LC, ("1.2", ""), states=database.ThreadStates(False, False)
    )
    assert _rows(both_sites)["lc"]["dev_status"] == ""
    assert _rows(both_sites)["lc"]["status_at"]
    assert database.reconcile_source_state([both_sites]) == 0


def test_version_never_writes_thread_flags():
    database.init_db()
    game_id = database.add_game("Ryuu", "/ryuu", "", "1.0", lc_url=LC, lc_mode="off")
    assert game_id is not None
    database.replace_game_links(
        game_id,
        "user",
        [{"source": "ryuugames", "id": "42", "url": "https://www.ryuugames.com/?p=42"}],
    )
    with closing(database.get_connection()) as conn, conn:
        # A row status the flags do not show (an edit not read back yet).
        _ = conn.execute(
            "UPDATE game_source_state SET dev_status = 'completed' "
            + "WHERE game_id = ? AND source = 'lc'",
            (game_id,),
        )
    _record(game_id, "ryuugames", "42", "1.3")
    game = _game(game_id)
    assert (game["latest_version"], game["latest_site"]) == ("1.3", "ryuugames")
    assert game["thread_completed"] == 0


def test_inserts_and_lc_pairing_make_the_rows():
    from core.update_downloads import download_sites

    database.init_db()
    database.update_setting("lc_enabled", "true")
    game_id = database.add_game("New", "/new", F95)
    assert game_id is not None
    assert set(_rows(game_id)) == {"f95"}
    with closing(database.get_connection()) as conn, conn:
        conn.row_factory = sqlite3.Row
        _ = conn.execute("BEGIN IMMEDIATE")
        wished = database.insert_wishlist_game(
            conn.cursor(),
            title="Wished",
            f95_url="https://f95zone.to/threads/wished.300/",
            thread_completed=True,
        )
    assert _rows(wished)["f95"]["dev_status"] == "completed"
    assert database.attach_lc_thread(game_id, LC, F95)
    assert _rows(game_id)["lc"]["external_id"] == "200"
    # A row of an older LC thread is not read as the current thread's version.
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute(
            "UPDATE game_source_state SET external_id = '199', latest_version = '9.9' "
            + "WHERE game_id = ? AND source = 'lc'",
            (game_id,),
        )
    game = _game(game_id)
    sites = download_sites(game, lc_enabled=True, lc_plus=True)
    assert [(item["site"], item["version"]) for item in sites] == [
        ("f95", ""),
        ("lc", ""),
    ]


def _set_sites_off(*sites: str) -> int:
    """Save the sites setting like Settings does and apply the change at once."""
    import json

    from core.api import Api

    was = set(json.loads(database.get_setting("sources_off") or "[]"))
    database.update_setting("sources_off", json.dumps(list(sites)))
    resolved: list[object] = []

    class _Resolver:
        def enqueue(self, ids: object) -> None:
            resolved.append(ids)

    api = Api.__new__(Api)
    api.source_resolver = _Resolver()  # pyright: ignore[reportAttributeAccessIssue]
    api._refresh_synced_library = lambda: None  # pyright: ignore[reportAttributeAccessIssue]
    changed = api._apply_sources_off_change(frozenset(was ^ set(sites)))  # pyright: ignore[reportPrivateUsage]
    assert resolved == [None]
    return changed


def _matches_rows(game_id: int) -> dict[str, tuple[object, object]]:
    with closing(database.get_connection()) as conn:
        return state.legacy_matches_rows(game_id, connection=conn)


def test_f95_only_version_clears_when_off_and_returns_when_on():
    database.init_db()
    game_id = database.add_game("F95 only", "/f95", F95, "0.1")
    assert game_id is not None
    _record(game_id, "f95", "100", "0.5", "2026-01-01T00:00:00Z")
    game = _game(game_id)
    assert (game["latest_version"], game["latest_site"]) == ("0.5", "f95")
    source_row = _rows(game_id)["f95"]

    assert _set_sites_off("f95") == 1
    game = _game(game_id)
    assert (game["latest_version"], game["latest_site"]) == ("", "")
    assert (game["f95_latest_version"], game["f95_latest_at"]) == (
        "0.5",
        "2026-01-01T00:00:00Z",
    )
    _ = database.reconcile_source_state([game_id])
    assert _rows(game_id)["f95"] == source_row

    assert _set_sites_off() == 1
    game = _game(game_id)
    assert (game["latest_version"], game["latest_site"]) == ("0.5", "f95")
    assert _rows(game_id)["f95"] == source_row
    assert _matches_rows(game_id) == {}


def test_f95_off_lets_lc_decide_version_and_status(both_sites: int):
    _record(both_sites, "f95", "100", "1.0", "2026-01-01T00:00:00Z")
    _record(both_sites, "lc", "200", "1.1", "2026-01-02T00:00:00Z")
    _status(both_sites, "f95", "100", "onhold", "2026-01-01T00:00:00Z")
    _status(both_sites, "lc", "200", "abandoned", "2026-01-02T00:00:00Z")
    assert _game(both_sites)["thread_onhold"] == 1
    assert _set_sites_off("f95", "dlsite") == 1
    game = _game(both_sites)
    assert (game["latest_version"], game["latest_site"]) == ("1.1", "lc")
    assert (game["thread_onhold"], game["thread_abandoned"]) == (0, 1)
    assert _matches_rows(both_sites) == {}
    # The F95 row keeps its own status while F95 is off.
    _ = database.reconcile_source_state()
    assert _rows(both_sites)["f95"]["dev_status"] == "onhold"
    assert _set_sites_off() == 1
    game = _game(both_sites)
    assert (game["latest_version"], game["latest_site"]) == ("1.1", "lc")
    assert (game["thread_onhold"], game["thread_abandoned"]) == (1, 0)


@pytest.mark.parametrize("f95_status", ["onhold", "abandoned"])
def test_f95_off_ongoing_lc_clears_old_status_flags(
    both_sites: int, f95_status: DevStatus
):
    _status(both_sites, "f95", "100", f95_status, "2026-01-01T00:00:00Z")
    _status(both_sites, "lc", "200", "", "2026-01-02T00:00:00Z")
    assert _rows(both_sites)["f95"]["dev_status"] == f95_status
    assert _rows(both_sites)["lc"]["dev_status"] == ""

    assert _set_sites_off("f95") == 1
    game = _game(both_sites)
    assert (
        game["thread_completed"],
        game["thread_onhold"],
        game["thread_abandoned"],
    ) == (0, 0, 0)
    _ = database.reconcile_source_state([both_sites])
    assert _rows(both_sites)["lc"]["dev_status"] == ""
    assert _rows(both_sites)["f95"]["dev_status"] == f95_status

    assert _set_sites_off() == 1
    game = _game(both_sites)
    assert (game["thread_onhold"], game["thread_abandoned"]) == (
        int(f95_status == "onhold"),
        int(f95_status == "abandoned"),
    )
    assert _rows(both_sites)["lc"]["dev_status"] == ""
    assert _matches_rows(both_sites) == {}


@pytest.mark.parametrize("f95_status", ["onhold", "abandoned"])
def test_f95_off_unknown_lc_status_keeps_old_status_flags(
    both_sites: int, f95_status: DevStatus
):
    _status(both_sites, "f95", "100", f95_status, "2026-01-01T00:00:00Z")
    assert _rows(both_sites)["lc"]["status_at"] == ""
    _ = _set_sites_off("f95")
    game = _game(both_sites)
    assert (game["thread_onhold"], game["thread_abandoned"]) == (
        int(f95_status == "onhold"),
        int(f95_status == "abandoned"),
    )


def test_every_thread_off_takes_the_ryuugames_version(both_sites: int):
    from core.store_links import parse_store_link

    link = parse_store_link("https://www.ryuugames.com/?p=4242")
    assert link is not None
    database.replace_game_links(both_sites, "user", [link])
    _record(both_sites, "f95", "100", "1.0", "2026-01-01T00:00:00Z")
    _record(both_sites, "ryuugames", "4242", "V1.2")
    assert _game(both_sites)["latest_site"] == "f95"
    _ = _set_sites_off("f95", "lc")
    game = _game(both_sites)
    assert (game["latest_version"], game["latest_site"]) == ("V1.2", "ryuugames")
    _ = _set_sites_off()
    assert _game(both_sites)["latest_site"] == "f95"


def test_f95_off_round_trip_with_the_reconcile(both_sites: int):
    _record(both_sites, "f95", "100", "1.0", "2026-01-01T00:00:00Z")
    _record(both_sites, "lc", "200", "1.1", "2026-01-02T00:00:00Z")
    _status(both_sites, "lc", "200", "completed", "2026-01-02T00:00:00Z")
    _ = _set_sites_off("f95")
    before = _game(both_sites)
    _ = database.reconcile_source_state()
    assert _matches_rows(both_sites) == {}
    after = _game(both_sites)
    assert {k: after[k] for k in before if k != "updated_at"} == {
        k: before[k] for k in before if k != "updated_at"
    }


def test_imported_sources_off_picks_the_latest_again(both_sites: int):
    _record(both_sites, "f95", "100", "1.2", "2026-01-01T00:00:00Z")
    _record(both_sites, "lc", "200", "1.1", "2026-01-02T00:00:00Z")
    assert _game(both_sites)["latest_site"] == "f95"
    backup = build_sync_backup("2026-01-03T00:00:00Z", "other-device")
    general = backup["settings"]["general"]
    general["sources_off"] = '["f95", "unknown-site"]'
    _ = apply_library_backup(backup, {"sections": ["settings_general"]})
    assert database.get_setting("sources_off") == '["f95"]'
    game = _game(both_sites)
    assert (game["latest_version"], game["latest_site"]) == ("1.1", "lc")


@pytest.mark.parametrize("remote_f95_off", [False, True])
@pytest.mark.parametrize("sync,mirror", [(False, False), (True, False), (True, True)])
@pytest.mark.parametrize("new_game", [False, True])
def test_import_reconciles_status_with_imported_source_choices(
    both_sites: int, remote_f95_off: bool, sync: bool, mirror: bool, new_game: bool
):
    _status(both_sites, "lc", "200", "completed", "2026-01-02T00:00:00Z")
    backup = build_sync_backup("2026-01-03T00:00:00Z", "other-device")
    # On the remote device these flags belong to LC if F95 is off, else F95.
    metadata = backup["games"][0]["metadata"]
    metadata["thread_completed"] = 1
    metadata["thread_states_at"] = "2026-01-02T00:00:00Z"
    backup["settings"]["general"]["sources_off"] = '["f95"]' if remote_f95_off else "[]"

    database.update_setting("sources_off", "[]" if remote_f95_off else '["f95"]')
    _ = database.repick_latest_for_sites({"f95"})
    assert sites_off() == (frozenset() if remote_f95_off else frozenset({"f95"}))
    if new_game:
        database.delete_game(both_sites)

    result = apply_library_backup(
        backup, {"sections": SYNC_SECTIONS}, sync=sync, mirror=mirror
    )
    assert result["created" if new_game else "updated"] == 1
    (game,) = database.get_all_games()
    game_id = int(str(game["id"]))
    assert sites_off() == (frozenset({"f95"}) if remote_f95_off else frozenset())
    assert game["thread_completed"] == 1
    rows = _rows(game_id)
    assert rows["f95"]["dev_status"] == ("" if remote_f95_off else "completed")
    # LC's separate Completed flag is device-local; a new row can recover it
    # from the imported thread flags only when LC decides them.
    assert rows["lc"]["dev_status"] == (
        "" if new_game and not remote_f95_off else "completed"
    )
    assert _matches_rows(game_id) == {}


def _ryuu_link(game_id: int) -> None:
    from core.store_links import parse_store_link

    link = parse_store_link("https://www.ryuugames.com/?p=4242")
    assert link is not None
    database.replace_game_links(game_id, "user", [link])


def test_f95_and_ryuugames_f95_wins_also_as_a_secondary_primary(both_sites: int):
    """F95 and Ryuugames: F95 wins, also when Ryuugames is the primary source (D8)."""
    database.update_game(both_sites, {"lc_url": "", "lc_mode": ""})
    _ryuu_link(both_sites)
    _record(both_sites, "f95", "100", "1.0", "2026-01-01T00:00:00Z")
    _record(both_sites, "ryuugames", "4242", "V9.9", "2026-02-01T00:00:00Z")
    assert (_game(both_sites)["latest_version"], _game(both_sites)["latest_site"]) == (
        "1.0",
        "f95",
    )
    database.update_game(both_sites, {"primary_source": "ryuugames"})
    _record(both_sites, "ryuugames", "4242", "V10.0", "2026-03-01T00:00:00Z")
    game = _game(both_sites)
    assert game["primary_source"] == "ryuugames"
    assert (game["latest_version"], game["latest_site"]) == ("1.0", "f95")


def test_lc_thread_turned_off_lets_ryuugames_win():
    """An LC-only game with its LC thread turned off takes the Ryuugames version."""
    from core.api import Api

    database.init_db()
    database.update_setting("lc_enabled", "true")
    game_id = database.add_game(
        "LC and Ryuu", "/lr", "", "0.1", lc_url=LC, lc_mode="on"
    )
    assert game_id is not None
    _ryuu_link(game_id)
    _record(game_id, "lc", "200", "1.0", "2026-01-01T00:00:00Z")
    _record(game_id, "ryuugames", "4242", "V2.0")
    assert _game(game_id)["latest_site"] == "lc"
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )

    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    api = Api()
    result = api.set_game_source_ignored(game_id, "lc", "200", True)
    assert result.get("success"), result
    game = _game(game_id)
    assert game["lc_mode"] == "off"
    assert (game["latest_version"], game["latest_site"]) == ("V2.0", "ryuugames")
    assert _matches_rows(game_id) == {}
    # Turning LC back on gives LC the version again.
    assert api.set_game_source_ignored(game_id, "lc", "200", False).get("success")
    assert _game(game_id)["latest_site"] == "lc"


def test_refreshing_lc_winners_keeps_a_ryuugames_version():
    """`refresh_latest_versions()` must not clear the version of a game without a thread in use."""
    database.init_db()
    game_id = database.add_game("LC off", "/lo", "", "0.1", lc_url=LC, lc_mode="off")
    assert game_id is not None
    _ryuu_link(game_id)
    _record(game_id, "ryuugames", "4242", "V3.0")
    assert _game(game_id)["latest_site"] == "ryuugames"
    _ = database.refresh_latest_versions()
    game = _game(game_id)
    assert (game["latest_version"], game["latest_site"]) == ("V3.0", "ryuugames")


# --- VNDB status for games without a thread (vndb-steam-providers, task 4.4) ---


def _vndb_only(vn_id: str = "v17", **kwargs: object) -> int:
    database.init_db()
    game_id = database.add_game("Novel", "/novel", "", "1.0", **kwargs)
    assert game_id is not None
    database.replace_game_links(game_id, "user", [{"url": f"https://vndb.org/{vn_id}"}])
    return game_id


def _flags(game_id: int) -> tuple[object, object, object]:
    game = _game(game_id)
    return (
        game["thread_completed"],
        game["thread_onhold"],
        game["thread_abandoned"],
    )


def test_vndb_finished_sets_completed_for_a_game_without_a_thread():
    game_id = _vndb_only()
    _status(game_id, "vndb", "v17", "completed")
    assert _flags(game_id)[0] == 1
    # In development again clears Completed, as a thread would.
    _status(game_id, "vndb", "v17", "")
    assert _flags(game_id)[0] == 0
    assert _game(game_id)["latest_site"] in V110_LATEST_SITES


def test_vndb_cancelled_sets_abandoned():
    game_id = _vndb_only()
    _status(game_id, "vndb", "v17", "abandoned")
    assert _flags(game_id) == (0, 0, 1)


def test_vndb_resumed_development_clears_abandoned():
    from core import vndb

    game_id = _vndb_only()
    cancelled = vndb.dev_status(2)
    ongoing = vndb.dev_status(1)
    assert cancelled == "abandoned" and ongoing == ""
    _status(game_id, "vndb", "v17", cancelled, "2026-01-01T00:00:00Z")
    assert _flags(game_id) == (0, 0, 1)

    _status(game_id, "vndb", "v17", ongoing, "2026-01-02T00:00:00Z")
    assert _flags(game_id) == (0, 0, 0)
    row = _rows(game_id)["vndb"]
    assert (row["dev_status"], row["status_at"]) == ("", "2026-01-02T00:00:00Z")
    assert _matches_rows(game_id) == {}


def test_vndb_does_not_decide_next_to_an_f95_thread():
    database.init_db()
    game_id = database.add_game("F95 And VNDB", "/both", F95, "1.0")
    assert game_id is not None
    database.replace_game_links(game_id, "user", [{"url": "https://vndb.org/v17"}])
    before = _flags(game_id)
    _status(game_id, "vndb", "v17", "completed")
    assert _flags(game_id) == before
    assert _rows(game_id)["vndb"]["dev_status"] == "completed"


def test_vndb_decides_when_the_only_lc_thread_is_turned_off():
    game_id = _vndb_only(lc_url=LC, lc_mode="off")
    _status(game_id, "vndb", "v17", "completed")
    assert _flags(game_id)[0] == 1
    # LC turned on again: LC decides, and its row has no status yet.
    database.update_game(game_id, {"lc_mode": "on"})
    _status(game_id, "lc", "200", "")
    assert _flags(game_id)[0] == 0


def test_vndb_turned_off_or_ignored_does_not_decide():
    game_id = _vndb_only()
    database.update_setting("sources_off", '["vndb"]')
    _status(game_id, "vndb", "v17", "completed")
    assert _flags(game_id)[0] == 0
    database.update_setting("sources_off", "[]")
    database.update_game(game_id, {"ignored_sources": ["vndb:v17"]})
    _status(game_id, "vndb", "v17", "completed")
    assert _flags(game_id)[0] == 0


def test_vndb_status_round_trips_through_the_reconcile():
    game_id = _vndb_only()
    _status(game_id, "vndb", "v17", "abandoned")
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        _ = state.reconcile_legacy_state(connection=conn)
    with closing(database.get_connection()) as conn:
        assert state.legacy_matches_rows(game_id, connection=conn) == {}
    assert _flags(game_id) == (0, 0, 1)
    # A sync from an older wLib that left the flags alone changes nothing.
    sync = build_sync_backup("2026-12-10T00:00:00Z", "device")
    _ = apply_library_backup(sync, {"sections": ["metadata", "user_state"]}, sync=True)
    with closing(database.get_connection()) as conn:
        assert state.legacy_matches_rows(game_id, connection=conn) == {}


# --- configure-independent-game-tracking: effective tracking decisions ------


def _tracking(game_id: int, policy: dict[str, object] | None = None):
    from core.sources.tracking import derive_tracking, read_global_policy

    if policy is not None:
        database.update_game(game_id, {"tracking_policy": policy})
    game = _game(game_id)
    game["links"] = database.get_game_links(game_id)
    return derive_tracking(game, _rows(game_id), read_global_policy())


def _version(mode: str, *sources: str) -> dict[str, object]:
    return {"version": {"mode": mode, "sources": list(sources)}}


def test_automatic_tracking_is_the_legacy_projection(both_sites: int):
    # No order between 0.8k and 0.75: the version posted last wins (LC rule).
    _record(both_sites, "f95", "100", "0.8k", "2026-11-01T00:00:00Z")
    _record(both_sites, "lc", "200", "0.75", "2026-11-10T00:00:00Z")
    result = _tracking(both_sites)
    assert not result.explicit
    assert (result.version.value, result.version.site) == ("0.75", "lc")
    assert result.version.automatic_value == _game(both_sites)["latest_version"]


def test_multiple_sources_never_rank_unordered_versions_by_time(both_sites: int):
    _record(both_sites, "f95", "100", "0.8k", "2026-11-01T00:00:00Z")
    _record(both_sites, "lc", "200", "0.75", "2026-11-10T00:00:00Z")
    result = _tracking(both_sites, _version("multiple", "f95", "lc"))
    assert (result.version.value, result.version.site) == ("0.8k", "f95")
    assert [(item.site, item.value) for item in result.version.conflicts] == [
        ("lc", "0.75")
    ]
    # The legacy columns keep the automatic (posted-last) winner.
    game = _game(both_sites)
    assert (game["latest_version"], game["latest_site"]) == ("0.75", "lc")


def test_multiple_sources_take_the_higher_version_and_tie_as_both(both_sites: int):
    _record(both_sites, "f95", "100", "1.1")
    _record(both_sites, "lc", "200", "1.2")
    result = _tracking(both_sites, _version("multiple", "f95", "lc"))
    assert (result.version.value, result.version.site) == ("1.2", "lc")
    assert result.version.conflicts == () and not result.version.fallback
    _record(both_sites, "f95", "100", "v1.2")
    result = _tracking(both_sites)
    assert (result.version.value, result.version.site) == ("v1.2", "both")


def test_a_preferred_forum_wins_over_a_higher_one(both_sites: int):
    _record(both_sites, "f95", "100", "1.2", "2026-11-01T00:00:00Z")
    _record(both_sites, "lc", "200", "1.1", "2026-11-10T00:00:00Z")
    result = _tracking(both_sites, _version("preferred", "lc"))
    assert (result.version.value, result.version.site) == ("1.1", "lc")
    assert (result.version.automatic_value, result.version.automatic_site) == (
        "1.2",
        "f95",
    )
    # An explicit single source keeps its provider on equal versions.
    _record(both_sites, "lc", "200", "1.2", "2026-11-10T00:00:00Z")
    result = _tracking(both_sites)
    assert result.version.site == "lc"
    assert _game(both_sites)["latest_site"] == "both"


def test_missing_and_turned_off_sources_fall_back_or_go_stale(both_sites: int):
    _record(both_sites, "f95", "100", "1.0")
    result = _tracking(both_sites, _version("preferred", "lc", "f95"))
    # LC has no version yet: the next listed source, marked as fallback.
    assert (result.version.value, result.version.site) == ("1.0", "f95")
    assert result.version.fallback and not result.version.stale
    _record(both_sites, "lc", "200", "0.9")
    database.update_game(both_sites, {"lc_mode": "off"})
    result = _tracking(both_sites, _version("preferred", "lc"))
    # Only LC is listed and it is turned off: its last version, marked stale.
    assert (result.version.value, result.version.site) == ("0.9", "lc")
    assert result.version.stale


def test_no_eligible_version_source_gives_nothing():
    database.init_db()
    game_id = database.add_game("Local", "/local")
    assert game_id is not None
    result = _tracking(game_id, _version("preferred", "ryuugames"))
    assert (result.version.value, result.version.site) == ("", "")
    assert not result.version.stale and not result.version.fallback


def test_conflicting_editions_stay_separate():
    database.init_db()
    game_id = database.add_game("Edition", "/edition", F95, "0.1")
    assert game_id is not None
    link = {"source": "ryuugames", "id": "77", "url": "https://www.ryuugames.com/?p=77"}
    database.replace_game_links(game_id, "user", [link])
    _record(game_id, "f95", "100", "0.5")
    _record(game_id, "ryuugames", "77", "Chapter 3")
    result = _tracking(game_id, _version("multiple", "ryuugames", "f95"))
    # A Ryuugames build is never ordered against a forum version.
    assert (result.version.value, result.version.site) == ("Chapter 3", "ryuugames")
    assert [(item.site, item.value) for item in result.version.conflicts] == [
        ("f95", "0.5")
    ]
    assert (_game(game_id)["latest_version"], _game(game_id)["latest_site"]) == (
        "0.5",
        "f95",
    )


def test_a_vndb_status_preference_overrides_the_thread_status_for_display():
    database.init_db()
    game_id = database.add_game("Novel", "/novel", F95, "0.1")
    assert game_id is not None
    database.replace_game_links(
        game_id,
        "user",
        [{"source": "vndb", "id": "v17", "url": "https://vndb.org/v17"}],
    )
    _status(game_id, "f95", "100", "", "2026-11-01T00:00:00Z")
    _status(game_id, "vndb", "v17", "completed", "2026-11-02T00:00:00Z")
    status = {"status": {"mode": "preferred", "sources": ["vndb", "f95"]}}
    result = _tracking(game_id, status)
    assert (result.status.value, result.status.site) == ("completed", "vndb")
    assert [(item.site, item.value) for item in result.status.conflicts] == [
        ("f95", "")
    ]
    # The thread keeps its own flags (the automatic result).
    assert not _game(game_id)["thread_completed"]
    assert result.status.automatic_value == ""
    # VNDB turned off for the game: the F95 status, marked as fallback.
    database.update_game(game_id, {"ignored_sources": ["vndb:v17"]})
    result = _tracking(game_id)
    assert (result.status.value, result.status.site) == ("", "f95")
    assert result.status.fallback

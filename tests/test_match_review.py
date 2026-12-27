# SPDX-License-Identifier: GPL-3.0-or-later
"""Catalog match review: durable choices, the background pass and approval."""

from __future__ import annotations

import socket
import sqlite3
import threading
import time
import urllib.request
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest

from core import catalog_discover, database, match_review
from core.api import Api
from core.api_mixins.base import (
    SOURCES_RESOLVED_ONCE_SETTING,
    SOURCE_TAGS_MERGED_ONCE_SETTING,
)
from core.catalog import CatalogClient
from core.database import add_game, get_game_links, init_db, update_setting
from core.library_backup import apply_library_backup, build_library_backup
from core.match_review import MatchReviewWorker, ReviewRow, ScanItem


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


# --- index and API helpers ---------------------------------------------------


type Group = tuple[str, str, int | None, str, Sequence[tuple[str, str]]]
"""(key, title, f95 thread id, DLsite code, extra entry ids)."""


def _row(key: str, title: str, f95: int | None, dlsite: str) -> tuple[object, ...]:
    sites = 0
    if f95 is not None:
        sites |= catalog_discover.SITE_BITS["f95"]
    if dlsite:
        sites |= catalog_discover.SITE_BITS["dlsite"]
    folded = title.casefold()
    return (
        key,
        title,
        folded,
        "Dev",
        "1.0",
        "f95" if f95 is not None else "dlsite",
        "",
        sites,
        f95,
        None,
        "",
        dlsite,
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
        folded,
        folded,
    )


def _write_index(
    path: Path,
    groups: Sequence[Group],
    *,
    hidden: Sequence[tuple[str, str, str]] = (),
    sites_off: str = "",
) -> None:
    path.unlink(missing_ok=True)
    with closing(sqlite3.connect(path)) as conn:
        _ = conn.executescript(catalog_discover._SCHEMA)  # pyright: ignore[reportPrivateUsage]
        ids: list[tuple[str, str, str]] = []
        for key, title, f95, dlsite, extra in groups:
            _ = conn.execute(
                f"INSERT INTO games VALUES ({', '.join('?' * catalog_discover._GAME_COLUMNS)})",  # pyright: ignore[reportPrivateUsage]
                (*_row(key, title, f95, dlsite), "", ""),
            )
            if f95 is not None:
                ids.append(("f95", str(f95), key))
            if dlsite:
                ids.append(("dlsite", dlsite, key))
            ids.extend((kind, value, key) for kind, value in extra)
        _ = conn.executemany(
            "INSERT INTO entry_ids (kind, value, key) VALUES (?, ?, ?)", ids
        )
        _ = conn.executemany(
            "INSERT INTO hidden_ids (kind, value, key) VALUES (?, ?, ?)", hidden
        )
        meta = [
            (catalog_discover.META_FORMAT, str(catalog_discover.INDEX_FORMAT)),
            (catalog_discover.META_CATALOG_SHA256, "sha"),
            (catalog_discover.META_BUILT_AT, "2026-12-01T00:00:00Z"),
        ]
        if sites_off:
            meta.append((catalog_discover.META_SITES_OFF, sites_off))
        _ = conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", meta)
        conn.commit()


_BASE_GROUPS: list[Group] = [
    ("g:celsector", "CelSector", 1001, "", ()),
    ("g:moonlit", "Moonlit Harbor", 1002, "", ()),
    ("g:starfall", "Starfall Academy", 1003, "", ()),
    ("g:quiet", "Quiet Lantern", None, "RJ01000001", ()),
]


def _api(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    groups: Sequence[Group] = _BASE_GROUPS,
) -> Api:
    api = Api()
    monkeypatch.setattr(api.catalog, "installed_sha256", lambda: "sha")
    _write_index(api.discover_index.path, groups)
    return api


def _wait(api: Api) -> None:
    deadline = time.monotonic() + 10
    while api.match_review.running:
        assert time.monotonic() < deadline, "the review pass did not finish"
        time.sleep(0.01)


def _review(api: Api) -> dict[int, dict[str, object]]:
    api._on_discover_index_ready()  # pyright: ignore[reportPrivateUsage]
    _wait(api)
    response = api.get_match_review()
    _wait(api)
    response = api.get_match_review()
    assert response["success"] is True
    rows = cast(list[dict[str, object]], response["rows"])
    return {int(str(row["game_id"])): row for row in rows}


def _candidate_keys(row: Mapping[str, object]) -> list[str]:
    result = cast(Mapping[str, object], row["result"])
    return [
        str(c["key"]) for c in cast(list[Mapping[str, object]], result["candidates"])
    ]


def _game(game_id: int) -> dict[str, object]:
    found = database.get_games_by_ids([game_id])
    assert found
    return found[0]


def _add(title: str, exe: str = "") -> int:
    game_id = add_game(title, exe or f"/games/{title}/game.exe")
    assert game_id is not None
    return game_id


@pytest.fixture
def stop_workers() -> Iterator[list[Api]]:
    apis: list[Api] = []
    yield apis
    for api in apis:
        api.match_review.shutdown()


# --- 1.1 durable decisions -------------------------------------------------


def test_new_columns_default_normalize_and_migrate_again():
    init_db()
    init_db()
    gid = _add("Plain")
    game = _game(gid)
    assert game["match_excluded"] is False
    assert game["match_rejections"] == []
    updated = database.update_game(
        gid,
        {
            "match_excluded": "true",
            "match_rejections": ["F95:1001", "f95:1001", "bad", "dlsite:RJ01"],
        },
    )
    assert updated["match_excluded"] is True
    assert updated["match_rejections"] == ["f95:1001", "dlsite:RJ01"]
    raw = database.get_game(gid)
    assert raw is not None
    assert raw["match_excluded"] == 1


def test_rejection_list_keeps_the_newest_keys():
    keys = [f"f95:{n}" for n in range(database.MATCH_REJECTIONS_MAX + 5)]
    kept = database.normalize_match_rejections(keys)
    assert len(kept) == database.MATCH_REJECTIONS_MAX
    assert kept[-1] == keys[-1]


def test_backup_round_trip_and_missing_keys_keep_local_choices(tmp_path, monkeypatch):
    gid = _add("CelSector")
    _ = database.update_game(
        gid, {"match_excluded": True, "match_rejections": ["f95:1001"]}
    )
    backup = build_library_backup()
    metadata = cast(
        Mapping[str, object],
        cast(list[Mapping[str, object]], backup["games"])[0]["metadata"],
    )
    assert metadata["match_excluded"] is True
    assert metadata["match_rejections"] == ["f95:1001"]

    # Into a new database.
    monkeypatch.setattr("core.database.DB_PATH", str(tmp_path / "other.db"))
    init_db()
    _ = apply_library_backup(backup)
    restored = database.get_all_games()[0]
    assert restored["match_excluded"] is True
    assert restored["match_rejections"] == ["f95:1001"]

    # A file from an older wLib has neither key: the local choices stay.
    games = cast(list[dict[str, object]], backup["games"])
    for game in games:
        old_metadata = dict(cast(Mapping[str, object], game["metadata"]))
        del old_metadata["match_excluded"]
        del old_metadata["match_rejections"]
        old_metadata["title"] = "CelSector"
        game["metadata"] = old_metadata
    _ = apply_library_backup(backup)
    again = database.get_all_games()[0]
    assert again["match_excluded"] is True
    assert again["match_rejections"] == ["f95:1001"]


# --- 2.1 background pass -----------------------------------------------------


def test_pass_runs_after_the_index_is_ready_and_writes_nothing(
    tmp_path, monkeypatch, stop_workers
):
    calls: list[str] = []

    def refuse(*_args: object, **_kwargs: object) -> object:
        calls.append("network")
        raise OSError("network is off in this test")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    cel = _add("CelSector")
    moon = _add("Moonlit Harbor")
    linked = add_game(
        "Starfall Academy",
        "/games/s/game.exe",
        f95_url="https://f95zone.to/threads/starfall.1003/",
    )
    assert linked is not None
    excluded = _add("Quiet Lantern")
    _ = database.update_game(excluded, {"match_excluded": True})
    with closing(database.get_connection()) as conn:
        before = conn.execute("SELECT * FROM games ORDER BY id").fetchall()
        links_before = conn.execute("SELECT * FROM game_links").fetchall()
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)

    rows = _review(api)

    assert set(rows) == {cel, moon}
    assert _candidate_keys(rows[cel]) == ["g:celsector"]
    result = cast(Mapping[str, object], rows[cel]["result"])
    assert result["status"] == "sure"
    candidate = cast(list[Mapping[str, object]], result["candidates"])[0]
    assert candidate["evidence"] == "name"
    assert candidate["selected"] == "f95:1001"
    with closing(database.get_connection()) as conn:
        assert conn.execute("SELECT * FROM games ORDER BY id").fetchall() == before
        assert conn.execute("SELECT * FROM game_links").fetchall() == links_before
    assert calls == []


def test_catalog_off_or_building_publishes_nothing(tmp_path, monkeypatch, stop_workers):
    _ = _add("CelSector")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    monkeypatch.setattr(api.discover_index, "_building", True)
    assert api.get_match_review()["state"] == "unavailable"
    monkeypatch.setattr(api.discover_index, "_building", False)
    assert _review(api)
    monkeypatch.setattr(api, "_catalog_enabled", lambda: False)
    response = api.get_match_review()
    assert response["state"] == "unavailable"
    assert response["rows"] == []
    assert api.match_review.count() == 0


class _Blocking:
    """A scan that yields the real items only after `release`."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.started: threading.Event = threading.Event()
        self.release: threading.Event = threading.Event()
        self.calls: int = 0
        self.active: int = 0
        self.most_active: int = 0
        real = match_review.scan_library

        def scan(
            index_path: str | Path,
            cache: object,
            cancel: threading.Event,
            checked: Mapping[int, str],
        ) -> Iterator[ScanItem]:
            self.calls += 1
            self.active += 1
            self.most_active = max(self.most_active, self.active)
            try:
                items = list(
                    real(
                        index_path,
                        cast(match_review.game_match.ExactNameCache, cache),
                        cancel,
                        checked,
                    )
                )
                self.started.set()
                assert self.release.wait(10)
                yield from items
            finally:
                self.active -= 1

        monkeypatch.setattr(match_review, "scan_library", scan)


def test_startup_callbacks_coalesce_and_passes_never_overlap(
    tmp_path, monkeypatch, stop_workers
):
    _ = _add("CelSector")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    blocking = _Blocking(monkeypatch)
    for _ in range(3):
        api._on_discover_index_ready()  # pyright: ignore[reportPrivateUsage]
    assert blocking.started.wait(10)
    assert api.match_review.request(api.match_review.generation, recheck=True)
    assert not api.match_review.request(api.match_review.generation, recheck=True)
    blocking.release.set()
    _wait(api)
    # One pass for the three callbacks, one queued recheck after it.
    assert blocking.calls == 2
    assert blocking.most_active == 1
    api._on_discover_index_ready()  # pyright: ignore[reportPrivateUsage]
    _wait(api)
    assert blocking.calls == 2


def test_rebuild_during_a_pass_drops_its_results(tmp_path, monkeypatch, stop_workers):
    _ = _add("CelSector")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    blocking = _Blocking(monkeypatch)
    api._on_discover_index_ready()  # pyright: ignore[reportPrivateUsage]
    assert blocking.started.wait(10)
    api.discover_index.remove()
    blocking.release.set()
    _wait(api)
    assert api.match_review.count() == 0
    assert api.match_review.generation == ""


def test_shutdown_stops_a_running_pass(tmp_path, monkeypatch, stop_workers):
    _ = _add("CelSector")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    blocking = _Blocking(monkeypatch)
    api._on_discover_index_ready()  # pyright: ignore[reportPrivateUsage]
    assert blocking.started.wait(10)
    releaser = threading.Timer(0.2, blocking.release.set)
    releaser.start()
    api.match_review.shutdown()
    releaser.join()
    assert not api.match_review.running
    assert api.match_review.count() == 0
    assert not api.match_review.request("later")


def test_worker_cancels_a_pass_for_an_old_generation():
    gate = threading.Event()
    seen: list[str] = []

    def scan(
        generation: str, cancel: threading.Event, _checked: Mapping[int, str]
    ) -> Iterator[ScanItem]:
        seen.append(generation)
        if generation == "old":
            assert gate.wait(10)
        yield ScanItem(1, "r", ReviewRow(1, "r", generation, "", {"candidates": []}))

    worker = MatchReviewWorker(scan)
    assert worker.request("old")
    deadline = time.monotonic() + 5
    while not seen:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    assert worker.request("new")
    gate.set()
    while worker.running:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    assert seen == ["old", "new"]
    rows = worker.rows()
    assert [row.title for row in rows] == ["new"]
    worker.shutdown()


def test_worker_drops_rows_of_deleted_games():
    items = [ScanItem(1, "a", ReviewRow(1, "a", "A", "", {})), ScanItem(2, "b", None)]

    def scan(
        _generation: str, _cancel: threading.Event, _checked: Mapping[int, str]
    ) -> Iterator[ScanItem]:
        yield from list(items)

    worker = MatchReviewWorker(scan)
    assert worker.request("g")
    while worker.running:
        time.sleep(0.01)
    assert worker.count() == 1
    items.clear()
    assert worker.request("g", recheck=True)
    while worker.running:
        time.sleep(0.01)
    assert worker.count() == 0
    worker.shutdown()


# --- 1.2 / 2.2 rejection, exclusion and review payload ------------------------


def test_one_game_rejects_a_candidate_another_still_sees_it(
    tmp_path, monkeypatch, stop_workers
):
    first = _add("CelSector", "/games/one/CelSector/game.exe")
    second = _add("CelSector", "/games/two/CelSector/game.exe")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    assert set(_review(api)) == {first, second}

    response = api.reject_match_suggestion(first, "g:celsector")
    assert response["success"] is True
    assert response["rejected"] == ["f95:1001"]
    _wait(api)
    rows = _review(api)
    assert set(rows) == {second}
    assert _game(first)["match_rejections"] == ["f95:1001"]

    # Explicit Find sources leaves the rejected group out too.
    found = api.match_library_games([first, second])
    results = cast(Mapping[str, Mapping[str, object]], found["results"])
    assert results[str(first)]["candidates"] == []
    assert results[str(second)]["status"] == "sure"

    # Reset in details brings it back.
    assert api.clear_game_match_rejections(first)["cleared"] == 1
    _wait(api)
    assert set(_review(api)) == {first, second}


def test_rejection_follows_stable_ids_through_rebuild_and_rename(
    tmp_path, monkeypatch, stop_workers
):
    gid = _add("CelSector")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    assert _review(api)
    _ = api.reject_match_suggestion(gid, "g:celsector")
    _wait(api)
    # A new snapshot: new group key and display title, same F95 thread.
    _write_index(
        api.discover_index.path,
        [("g:celsector-2", "CelSector", 1001, "", ()), *_BASE_GROUPS[1:]],
    )
    assert _review(api) == {}
    found = api.match_library_games([gid])
    assert (
        cast(Mapping[str, Mapping[str, object]], found["results"])[str(gid)][
            "candidates"
        ]
        == []
    )


def test_rejection_while_a_site_is_off_holds_after_it_is_on_again(
    tmp_path, monkeypatch, stop_workers
):
    gid = _add("Quiet Lantern")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    # Built with F95 off: the group's F95 thread is only in hidden_ids.
    update_setting("sources_off", '["f95"]')
    _write_index(
        api.discover_index.path,
        [("g:quiet", "Quiet Lantern", None, "RJ01000001", ())],
        hidden=[("f95", "1009", "g:quiet")],
        sites_off="f95",
    )
    assert _review(api)
    response = api.reject_match_suggestion(gid, "g:quiet")
    assert sorted(cast(list[str], response["rejected"])) == [
        "dlsite:RJ01000001",
        "f95:1009",
    ]
    # The rejection starts a pass; Windows cannot delete the index it reads.
    _wait(api)
    # F95 on again; the catalog now splits the work: an F95-only group with
    # the same thread is still suppressed for this game.
    update_setting("sources_off", "[]")
    _write_index(
        api.discover_index.path, [("g:quiet-f95", "Quiet Lantern", 1009, "", ())]
    )
    assert _review(api) == {}


def test_local_only_game_gets_no_suggestion_but_explicit_search_works(
    tmp_path, monkeypatch, stop_workers
):
    gid = _add("CelSector")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    assert set(_review(api)) == {gid}
    assert api.set_game_match_excluded(gid, True)["success"] is True
    assert _review(api) == {}
    found = api.match_library_games([gid])
    assert (
        cast(Mapping[str, Mapping[str, object]], found["results"])[str(gid)]["status"]
        == "sure"
    )
    # A local-only game stays a complete library entry.
    assert _game(gid)["title"] == "CelSector"
    assert api.set_game_match_excluded(gid, "yes")["success"] is False
    assert api.set_game_match_excluded(gid, False)["success"] is True
    _wait(api)
    assert set(_review(api)) == {gid}


def test_deferred_row_stays_and_regrouping_keeps_rejections(
    tmp_path, monkeypatch, stop_workers
):
    deferred = _add("CelSector")
    rejected = _add("Moonlit Harbor")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    assert set(_review(api)) == {deferred, rejected}
    _ = api.reject_match_suggestion(rejected, "g:moonlit")
    # Deferring is closing the review: the row is offered again.
    assert set(_review(api)) == {deferred}
    # Regroup: both works move into new groups with the same IDs.
    _write_index(
        api.discover_index.path,
        [
            ("g:new-cel", "CelSector", 1001, "", ()),
            ("g:new-moon", "Moonlit Harbor", 1002, "", ()),
        ],
    )
    rows = _review(api)
    assert set(rows) == {deferred}
    assert _candidate_keys(rows[deferred]) == ["g:new-cel"]


def test_a_delayed_pass_cannot_republish_a_rejected_row(
    tmp_path, monkeypatch, stop_workers
):
    gid = _add("CelSector")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    blocking = _Blocking(monkeypatch)
    api._on_discover_index_ready()  # pyright: ignore[reportPrivateUsage]
    assert blocking.started.wait(10)
    # The pass already matched the game; the user rejects before it publishes.
    _ = database.update_game(gid, {"match_rejections": ["f95:1001"]})
    blocking.release.set()
    _wait(api)
    response = api.get_match_review()
    _wait(api)
    assert response["rows"] == []
    assert api.get_match_review()["rows"] == []


# --- 2.3 / 2.4 approval and undo ---------------------------------------------


def _approve(api: Api, *items: tuple[int, str, list[str]]) -> dict[str, object]:
    return api.approve_match_review(
        [
            {"game_id": gid, "key": key, "selected": selected}
            for gid, key, selected in items
        ]
    )


def test_rows_start_unselected_and_only_selected_identities_save(
    tmp_path, monkeypatch, stop_workers
):
    cel = _add("CelSector")
    moon = _add("Moonlit Harbor")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    assert set(_review(api)) == {cel, moon}
    # Approving a subset touches only that game.
    response = _approve(api, (cel, "g:celsector", ["f95:1001"]))
    assert response["applied"] == [cel]
    assert response["failed"] == []
    assert "1001" in str(_game(cel)["f95_url"])
    assert _game(moon)["f95_url"] in ("", None)
    assert set(_review(api)) == {moon}
    # Nothing selected saves nothing.
    empty = _approve(api, (moon, "g:moonlit", []))
    assert empty["applied"] == []
    assert cast(list[Mapping[str, object]], empty["failed"])[0]["error_code"] == (
        "nothing_selected"
    )
    assert api.approve_match_review("bad")["success"] is False
    assert (
        api.approve_match_review([{"game_id": moon, "key": 3, "selected": []}])[
            "success"
        ]
        is False
    )


def test_approval_rechecks_claims_sites_and_edits(tmp_path, monkeypatch, stop_workers):
    claimed = _add("CelSector")
    site_off = _add("Moonlit Harbor")
    edited = _add("Starfall Academy")
    valid = _add("Quiet Lantern")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    assert set(_review(api)) == {claimed, site_off, edited, valid}

    # Another game claims the F95 thread while the review is open.
    other = add_game(
        "Other copy",
        "/games/other/game.exe",
        f95_url="https://f95zone.to/threads/celsector.1001/",
    )
    assert other is not None
    _ = database.update_game(edited, {"title": "Starfall Academy Renamed"})
    first = _approve(
        api,
        (claimed, "g:celsector", ["f95:1001"]),
        (edited, "g:starfall", ["f95:1003"]),
        (valid, "g:quiet", ["dlsite:RJ01000001"]),
    )
    failed = {
        int(str(item["game_id"])): item
        for item in cast(list[Mapping[str, object]], first["failed"])
    }
    assert first["applied"] == [valid]
    assert failed[claimed]["error_code"] == "conflict"
    assert "Other copy" in str(failed[claimed]["error"])
    assert failed[edited]["error_code"] == "changed"
    assert _game(claimed)["f95_url"] in ("", None)
    assert get_game_links(valid)[0]["id"] == "RJ01000001"
    # The conflict row stays for review.
    _wait(api)
    assert api.match_review.row(claimed) is not None

    # The site is turned off while the review is open.
    update_setting("sources_off", '["f95"]')
    second = _approve(api, (site_off, "g:moonlit", ["f95:1002"]))
    assert second["applied"] == []
    assert cast(list[Mapping[str, object]], second["failed"])[0]["error_code"] == (
        "site_off"
    )
    assert _game(site_off)["f95_url"] in ("", None)
    # The index no longer fits the sites in use: no row is offered.
    assert api.get_match_review()["state"] == "unavailable"


def test_eligibility_changes_while_review_is_open(tmp_path, monkeypatch, stop_workers):
    excluded = _add("CelSector")
    rejected = _add("Moonlit Harbor")
    linked = _add("Starfall Academy")
    valid = _add("Quiet Lantern")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    assert set(_review(api)) == {excluded, rejected, linked, valid}
    _ = database.update_game(excluded, {"match_excluded": True})
    _ = database.update_game(rejected, {"match_rejections": ["f95:1002"]})
    _ = database.update_game(
        linked, {"f95_url": "https://f95zone.to/threads/starfall.1003/"}
    )
    response = _approve(
        api,
        (excluded, "g:celsector", ["f95:1001"]),
        (rejected, "g:moonlit", ["f95:1002"]),
        (linked, "g:starfall", ["f95:1003"]),
        (valid, "g:quiet", ["dlsite:RJ01000001"]),
    )
    codes = {
        int(str(item["game_id"])): item["error_code"]
        for item in cast(list[Mapping[str, object]], response["failed"])
    }
    assert codes == {excluded: "excluded", rejected: "changed", linked: "linked"}
    assert response["applied"] == [valid]
    assert _game(rejected)["f95_url"] in ("", None)


def test_partial_undo_keeps_a_newer_edit(tmp_path, monkeypatch, stop_workers):
    cel = _add("CelSector")
    moon = _add("Moonlit Harbor")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    assert set(_review(api)) == {cel, moon}
    response = _approve(
        api, (cel, "g:celsector", ["f95:1001"]), (moon, "g:moonlit", ["f95:1002"])
    )
    assert sorted(cast(list[int], response["applied"])) == sorted([cel, moon])
    token = str(response["undo_token"])
    newer = "https://f95zone.to/threads/moonlit-remake.4444/"
    _ = database.update_game(moon, {"f95_url": newer})

    undo = api.undo_match_review(token)
    assert undo["restored"] == [cel]
    kept = cast(list[Mapping[str, object]], undo["kept"])
    assert [item["game_id"] for item in kept] == [moon]
    assert _game(cel)["f95_url"] in ("", None)
    assert _game(moon)["f95_url"] == newer
    assert api.undo_match_review(token)["error_code"] == "undo_expired"
    # The restored game is offered again.
    _wait(api)
    assert cel in _review(api)


def test_undo_after_a_store_only_approval_keeps_newer_update_results(
    tmp_path, monkeypatch, stop_workers
):
    gid = _add("Quiet Lantern")
    _ = database.update_game(gid, {"version": "build 7"})
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    assert set(_review(api)) == {gid}
    response = _approve(api, (gid, "g:quiet", ["dlsite:RJ01000001"]))
    assert response["applied"] == [gid]
    assert not _game(gid)["skipped_version"]
    # An update check writes after the approval.
    _ = database.update_game(gid, {"latest_version": "1.1"})
    undo = api.undo_match_review(str(response["undo_token"]))
    assert undo["restored"] == [gid]
    game = _game(gid)
    assert get_game_links(gid) == []
    assert game["latest_version"] == "1.1"
    assert game["skipped_version"] in ("", None)


def test_store_only_undo_from_find_sources_keeps_a_later_skip(
    tmp_path, monkeypatch, stop_workers
):
    gid = add_game("Quiet Lantern", "/games/q/game.exe")
    assert gid is not None
    _ = database.update_game(gid, {"version": "build 7", "links": []})
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    applied = api.apply_game_match(gid, "g:quiet", "add", False, ["dlsite:RJ01000001"])
    assert applied["version_skipped"] == ""
    _ = database.update_game(gid, {"skipped_version": "2.0"})
    undo = api.undo_game_match(gid, None, applied["undo_token"])
    assert undo["success"] is True
    # A skip the user changed later is kept.
    assert _game(gid)["skipped_version"] == "2.0"
    assert get_game_links(gid) == []


def test_review_bridge_validates_input(tmp_path, monkeypatch, stop_workers):
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    assert api.reject_match_suggestion("x", "g:celsector")["success"] is False
    gid = _add("CelSector")
    assert api.reject_match_suggestion(gid, "")["error_code"] == "unknown_game"
    assert api.reject_match_suggestion(gid, "g:missing")["error_code"] == "unknown_game"
    assert api.set_game_match_excluded(999, True)["error_code"] == "not_found"
    assert api.clear_game_match_rejections(gid)["cleared"] == 0
    assert api.undo_match_review("")["success"] is False
    assert api.undo_match_review("nope")["error_code"] == "undo_expired"


def test_review_reads_more_than_500_rows(tmp_path, monkeypatch, stop_workers):
    ids = [_add("CelSector", f"/games/{n}/CelSector/game.exe") for n in range(501)]
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    rows = _review(api)
    assert len(rows) == 501
    assert set(rows) == set(ids)


def test_review_undo_outlives_the_individual_migration_history(
    tmp_path, monkeypatch, stop_workers
):
    monkeypatch.setattr("core.api_mixins.discover._MIGRATE_UNDO_MAX", 1)
    cel = _add("CelSector")
    moon = _add("Moonlit Harbor")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    assert set(_review(api)) == {cel, moon}
    result = _approve(
        api, (cel, "g:celsector", ["f95:1001"]), (moon, "g:moonlit", ["f95:1002"])
    )
    undo = api.undo_match_review(result["undo_token"])
    assert undo["restored"] == [cel, moon]
    assert undo["kept"] == []


def test_review_batch_rechecks_each_game_after_earlier_writes(
    tmp_path, monkeypatch, stop_workers
):
    cel = _add("CelSector")
    moon = _add("Moonlit Harbor")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    assert set(_review(api)) == {cel, moon}

    def exclude_next(gid: int) -> None:
        if gid == cel:
            database.update_game(moon, {"match_excluded": True})

    monkeypatch.setattr(api, "_game_links_changed", exclude_next)
    result = _approve(
        api, (cel, "g:celsector", ["f95:1001"]), (moon, "g:moonlit", ["f95:1002"])
    )
    assert result["applied"] == [cel]
    assert _game(moon)["f95_url"] in ("", None)


def test_preview_revision_survives_worker_recheck(tmp_path, monkeypatch, stop_workers):
    gid = _add("CelSector")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    before = _review(api)[gid]
    database.update_game(gid, {"exe_path": "/games/new/CelSector/start.exe"})
    after = _review(api)[gid]
    assert after["revision"] != before["revision"]
    result = api.approve_match_review(
        [
            {
                "game_id": gid,
                "key": "g:celsector",
                "selected": ["f95:1001"],
                "revision": before["revision"],
            }
        ]
    )
    assert result["applied"] == []
    assert _game(gid)["f95_url"] in ("", None)


def test_review_undo_keeps_other_links_if_selected_store_link_replaced(
    tmp_path, monkeypatch, stop_workers
):
    gid = _add("CelSector")
    api = _api(tmp_path, monkeypatch, [("g:cel", "CelSector", 1001, "RJ01000001", ())])
    stop_workers.append(api)
    assert set(_review(api)) == {gid}
    result = _approve(api, (gid, "g:cel", ["f95:1001", "dlsite:RJ01000001"]))
    database.replace_game_links(
        gid,
        "user",
        [
            {
                "source": "dlsite",
                "id": "RJ01000002",
                "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01000002.html",
            }
        ],
    )
    undo = api.undo_match_review(result["undo_token"])
    assert undo["restored"] == []
    assert "1001" in str(_game(gid)["f95_url"])
    assert get_game_links(gid)[0]["id"] == "RJ01000002"


def test_reject_one_and_immediately_approve_other_candidate(
    tmp_path, monkeypatch, stop_workers
):
    gid = _add("CelSector")
    api = _api(
        tmp_path,
        monkeypatch,
        [("g:a", "CelSector", 1001, "", ()), ("g:b", "CelSector", 1002, "", ())],
    )
    stop_workers.append(api)
    before = _review(api)[gid]
    rejected = api.reject_match_suggestion(gid, "g:a", before["revision"])
    assert rejected["success"]
    result = api.approve_match_review(
        [
            {
                "game_id": gid,
                "key": "g:b",
                "selected": ["f95:1002"],
                "revision": rejected["revision"],
            }
        ]
    )
    assert result["applied"] == [gid]
    assert _game(gid)["match_rejections"] == ["f95:1001"]


def test_reused_group_key_cannot_reject_new_id_from_old_dialog(
    tmp_path, monkeypatch, stop_workers
):
    gid = _add("CelSector")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    before = _review(api)[gid]
    _write_index(api.discover_index.path, [("g:celsector", "CelSector", 2222, "", ())])
    assert _review(api)
    assert (
        api.reject_match_suggestion(gid, "g:celsector", before["revision"])[
            "error_code"
        ]
        == "stale"
    )
    assert _game(gid)["match_rejections"] == []


def test_review_undo_protects_later_thread_details(tmp_path, monkeypatch, stop_workers):
    gid = _add("CelSector")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    assert _review(api)
    response = _approve(api, (gid, "g:celsector", ["f95:1001"]))
    database.update_game(gid, {"latest_version": "2.3"})
    undo = api.undo_match_review(response["undo_token"])
    assert undo["restored"] == []
    assert _game(gid)["latest_version"] == "2.3"


def test_delayed_scan_does_not_publish_excluded_row(
    tmp_path, monkeypatch, stop_workers
):
    gid = _add("CelSector")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    blocking = _Blocking(monkeypatch)
    api._on_discover_index_ready()  # pyright: ignore[reportPrivateUsage]
    assert blocking.started.wait(10)
    assert api.set_game_match_excluded(gid, True)["success"]
    blocking.release.set()
    _wait(api)
    assert api.match_review.count() == 0


def test_index_error_mid_review_keeps_undo_for_earlier_success(
    tmp_path, monkeypatch, stop_workers
):
    cel = _add("CelSector")
    moon = _add("Moonlit Harbor")
    api = _api(tmp_path, monkeypatch)
    stop_workers.append(api)
    assert set(_review(api)) == {cel, moon}
    original = match_review.match_game

    def fail_second(conn, index_path, cache, game):
        if game["id"] == moon:
            raise sqlite3.OperationalError("Catalog unavailable")
        return original(conn, index_path, cache, game)

    with monkeypatch.context() as patch:
        patch.setattr(match_review, "match_game", fail_second)
        result = _approve(
            api, (cel, "g:celsector", ["f95:1001"]), (moon, "g:moonlit", ["f95:1002"])
        )
    assert result["applied"] == [cel]
    assert cast(list[dict[str, object]], result["failed"])[0]["game_id"] == moon
    assert api.undo_match_review(result["undo_token"])["restored"] == [cel]

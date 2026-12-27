# SPDX-License-Identifier: GPL-3.0-or-later
"""When a game was last checked for updates, and how that check ended."""

from __future__ import annotations

import json
from threading import Thread

import pytest

from core import database, vndb
from core.api import Api
from core.api_mixins.base import update_check_outcome
from core.library_backup import (
    apply_library_backup,
    build_library_backup,
    build_sync_backup,
)

F95 = "https://f95zone.to/threads/game.{}/"
LC = "https://lewdcorner.com/threads/{}/"
OLD = "2026-01-01T00:00:00Z"


@pytest.fixture(autouse=True)
def _library() -> None:
    database.init_db()


def _add(number: int, **fields: str) -> int:
    game_id = database.add_game(
        f"Game {number}", f"/games/{number}", F95.format(number), version="1.0"
    )
    assert game_id is not None
    if fields:
        _ = database.update_game(game_id, fields)
    return game_id


def _times(game_id: int) -> tuple[object, object]:
    game = next(game for game in database.get_all_games() if game["id"] == game_id)
    return game["update_checked_at"], game["update_check_failed_at"]


def _bulk(api: Api, monkeypatch: pytest.MonkeyPatch, answers: dict[str, object]):
    monkeypatch.setattr(
        api.scraper,
        "check_versions",
        lambda urls, callback: (
            {url: callback(url, answers[url]) for url in urls} and {}
        ),
    )
    monkeypatch.setattr(Thread, "start", lambda self: self.run())


def test_a_new_game_was_never_checked():
    assert _times(_add(1)) == ("", "")


def test_the_three_outcomes():
    game_id = _add(1)
    database.record_update_checks({game_id: "checked"}, at=OLD)
    assert _times(game_id) == (OLD, "")
    # A failed check keeps the time of the last good one.
    later = "2026-01-02T00:00:00Z"
    database.record_update_checks({game_id: "failed"}, at=later)
    assert _times(game_id) == (OLD, later)
    database.record_update_checks({game_id: "partial"}, at=later)
    assert _times(game_id) == (later, later)
    database.record_update_checks({game_id: "checked"}, at=later)
    assert _times(game_id) == (later, "")


def test_single_check_records_success_and_failure(monkeypatch):
    api = Api()
    game_id = _add(1)
    answer: dict[str, object] = {"success": True, "version": "1.0"}
    monkeypatch.setattr(api.scraper, "get_thread_version", lambda *a, **k: answer)
    assert api.check_game_for_updates(game_id)["success"] is True
    checked, failed = _times(game_id)
    assert checked and failed == ""

    database.record_update_checks({game_id: "checked"}, at=OLD)
    answer = {"success": False, "error": "Thread not found", "code": "not_found"}
    assert api.check_game_for_updates(game_id)["success"] is False
    checked, failed = _times(game_id)
    assert checked == OLD and str(failed) > OLD


def test_a_check_that_never_started_records_nothing(monkeypatch):
    api = Api()
    game_id = database.add_game("No source", "/games/none", version="1.0")
    assert game_id is not None
    assert api.check_game_for_updates(game_id)["error_code"] == "no_version_source"
    assert _times(game_id) == ("", "")

    linked = _add(2)
    database.update_setting("local_only", "true")
    monkeypatch.setattr(
        api.scraper, "get_thread_version", lambda *a, **k: pytest.fail("no request")
    )
    assert api.check_game_for_updates(linked)["success"] is False
    assert _times(linked) == ("", "")


def test_single_check_of_a_vndb_only_game_is_recorded(monkeypatch):
    api = Api()
    game_id = database.add_game("VN", "/vn")
    assert game_id is not None
    link = {"source": "vndb", "id": "v17", "url": "https://vndb.org/v17"}
    database.replace_game_links(game_id, "user", [link])
    monkeypatch.setattr(
        vndb,
        "read_vns",
        lambda ids, cancelled=None: vndb.VnReads(
            found={vid: vndb.parse_vn({"id": vid, "title": "Novel"}) for vid in ids}
        ),
    )
    assert api.check_game_for_updates(game_id)["no_version"] is True
    assert _times(game_id)[0] and _times(game_id)[1] == ""


def test_bulk_check_records_each_game_and_leaves_out_muted_ones(monkeypatch):
    api = Api()
    good, bad = _add(1), _add(2)
    muted = _add(3)
    _ = database.update_game(muted, {"update_checks_off": True})
    vn = database.add_game("VN", "/vn")
    assert vn is not None
    link = {"source": "vndb", "id": "v17", "url": "https://vndb.org/v17"}
    database.replace_game_links(vn, "user", [link])
    monkeypatch.setattr(
        vndb,
        "read_vns",
        lambda ids, cancelled=None: vndb.VnReads(
            found={vid: vndb.parse_vn({"id": vid, "title": "Novel"}) for vid in ids}
        ),
    )
    _bulk(
        api,
        monkeypatch,
        {
            F95.format(1): {"success": True, "version": "1.0"},
            F95.format(2): {"success": False, "error": "Gone", "code": "not_found"},
        },
    )
    assert api.check_all_updates()["success"]
    assert _times(good)[0] and _times(good)[1] == ""
    assert _times(bad)[0] == "" and _times(bad)[1]
    assert _times(vn)[0] and _times(vn)[1] == ""
    assert _times(muted) == ("", "")


def test_an_info_refresh_is_no_full_check(monkeypatch):
    api = Api()
    game_id = _add(1)
    _bulk(api, monkeypatch, {F95.format(1): {"success": True, "version": "1.0"}})
    monkeypatch.setattr(
        api.scraper, "get_thread_metadata", lambda url: {"success": True}
    )
    assert api.check_all_updates([game_id], refresh_info=True)["success"]
    assert _times(game_id) == ("", "")


@pytest.mark.parametrize(
    "change",
    [
        {"f95_url": F95.format(222)},
        {"lc_url": LC.format(5), "lc_mode": "on"},
    ],
)
def test_a_new_source_was_never_checked(change):
    game_id = _add(1)
    database.record_update_checks({game_id: "partial"}, at=OLD)
    applied = database.update_game(game_id, change)
    assert _times(game_id) == ("", "")
    assert applied["update_checked_at"] == ""


def test_other_edits_keep_the_check_time():
    game_id = _add(1, lc_url=LC.format(5), lc_mode="on")
    database.record_update_checks({game_id: "checked"}, at=OLD)
    _ = database.update_game(game_id, {"version": "2.0", "title": "New"})
    # The same thread in another spelling, and a source turned off.
    _ = database.update_game(
        game_id, {"f95_url": "https://f95zone.to/threads/renamed.1/page-2"}
    )
    _ = database.update_game(game_id, {"lc_mode": "off"})
    assert _times(game_id) == (OLD, "")
    # Turned on again: this device did not read it since.
    _ = database.update_game(game_id, {"lc_mode": "on"})
    assert _times(game_id) == ("", "")


def test_undo_of_a_thread_change_restores_the_check_time():
    game_id = _add(1)
    database.record_update_checks({game_id: "checked"}, at=OLD)
    snapshot = database.snapshot_thread_reset_state(game_id)
    assert snapshot is not None
    _ = database.update_game(game_id, {"f95_url": F95.format(2)})
    _ = database.update_game(game_id, {"f95_url": F95.format(1)})
    assert database.restore_thread_reset_state(game_id, *snapshot)
    assert _times(game_id) == (OLD, "")


def test_check_times_stay_on_the_device():
    game_id = _add(1)
    observation = ("0.6", "")
    assert database.store_thread_update(game_id, "f95", F95.format(1), observation)
    before = database.get_setting("sync_local_modified_at")
    database.record_update_checks({game_id: "failed"}, at=OLD)
    assert database.get_setting("sync_local_modified_at") == before
    payload = build_sync_backup("2026-12-01T00:00:00Z", "device-a")
    for data in (payload, build_library_backup()):
        assert "update_check_failed_at" not in json.dumps(data)
        assert "f95_full_version" not in json.dumps(data)

    # An incoming thread change drops the time; the same thread keeps it.
    _ = apply_library_backup(
        payload, {"sections": ["metadata", "user_state"]}, sync=True
    )
    assert _times(game_id) == ("", OLD)
    assert database.get_all_games()[0]["f95_full_version"] == ""
    moved = json.loads(json.dumps(payload).replace("game.1/", "moved.9/"))
    _ = apply_library_backup(moved, {"sections": ["metadata", "user_state"]}, sync=True)
    assert (
        database.get_all_games()[0]["f95_url"] == "https://f95zone.to/threads/moved.9/"
    )
    assert _times(game_id) == ("", "")
    assert database.get_all_games()[0]["f95_full_version"] is None


def test_a_note_means_one_source_could_not_be_read():
    assert update_check_outcome({"error": "", "note": ""}) == "checked"
    assert update_check_outcome({"error": "", "note": "LC failed"}) == "partial"
    assert update_check_outcome({"error": "Gone", "note": "LC failed"}) == "failed"

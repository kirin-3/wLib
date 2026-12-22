# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent version and status tracking (configure-independent-game-tracking)."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from typing import cast
from unittest.mock import MagicMock

import pytest

from core import database
from core.api import Api
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)
from core.library_backup import (
    SECTION_METADATA,
    SECTION_SETTINGS_GENERAL,
    SUPPORTED_SECTIONS,
    apply_library_backup,
    build_library_backup,
    build_sync_backup,
)
from core.sources import state
from core.sources.base import CheckRunResult, DevStatus
from core.sources.checkers import LcVersionChecker
from core.sources.registry import all_providers
from core.sources.base import Capability
from core.tracking_policy import (
    ROLE_PROVIDERS,
    TRACKING_POLICY_COLUMN,
    TRACKING_POLICY_SETTING,
    normalize_tracking_policy,
    tracking_policy_payload,
    tracking_policy_written,
)

F95 = "https://f95zone.to/threads/game.100/"
LC = "https://lewdcorner.com/threads/200/"
VNDB = {"source": "vndb", "id": "v17", "url": "https://vndb.org/v17"}


@pytest.fixture(autouse=True)
def _db() -> None:
    database.init_db()
    database.update_setting("lc_enabled", "1")


def _api() -> Api:
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    return Api()


def _game(game_id: int) -> dict[str, object]:
    game = database.get_game(game_id)
    assert game is not None
    return game


def _policy(game_id: int) -> dict[str, object] | None:
    stored = _game(game_id)[TRACKING_POLICY_COLUMN]
    if not tracking_policy_written(stored):
        return None
    return tracking_policy_payload(normalize_tracking_policy(stored))


def _record_of(api: Api, game_id: int) -> dict[str, object]:
    result = api.get_games_by_ids([game_id])
    games = cast(list[dict[str, object]], result["games"])
    return games[0]


def _version(game_id: int, site: str, ext: str, version: str, at: str = "") -> None:
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        _ = state.record_version(game_id, site, ext, version, at=at, connection=conn)


def _status(game_id: int, site: str, ext: str, status: DevStatus) -> None:
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        _ = state.record_status(
            game_id, site, ext, status, at=database.utc_now_iso(), connection=conn
        )


def _both(title: str = "Both", exe: str = "/both") -> int:
    game_id = database.add_game(title, exe, F95, "1.0", lc_url=LC, lc_mode="on")
    assert game_id is not None
    return game_id


def _preferred(*sources: str) -> dict[str, object]:
    return {"mode": "preferred", "sources": list(sources)}


class _InlineThread:
    def __init__(self, target, args=(), daemon=None):  # noqa: ANN001
        _ = daemon
        self._run = lambda: target(*args)

    def start(self) -> None:
        self._run()


# --- 1.1 policies -----------------------------------------------------------


def test_role_providers_follow_the_provider_capabilities():
    version = {
        provider.id
        for provider in all_providers()
        if Capability.VERSION in provider.capabilities
    }
    status = {
        provider.id
        for provider in all_providers()
        if Capability.THREAD_STATES in provider.capabilities
        or Capability.DEV_STATUS in provider.capabilities
    }
    assert set(ROLE_PROVIDERS["version"]) == version
    assert set(ROLE_PROVIDERS["status"]) == status


def test_defaults_are_automatic_and_records_stay_unchanged():
    api = _api()
    try:
        policy = api.get_tracking_policy()
        assert policy["policy"] == {
            "version": {"mode": "automatic", "sources": []},
            "status": {"mode": "automatic", "sources": []},
        }
        game_id = _both()
        _version(game_id, "f95", "100", "1.2")
        record = _record_of(api, game_id)
        assert "tracking" not in record
        assert (record["latest_version"], record["latest_site"]) == ("1.2", "f95")
        assert database.get_setting(TRACKING_POLICY_SETTING) is None
        assert _policy(game_id) is None
    finally:
        api.source_resolver.shutdown()


def test_games_inherit_the_global_policy_and_can_override_it():
    api = _api()
    try:
        game_id = _both()
        _version(game_id, "f95", "100", "1.2")
        _version(game_id, "lc", "200", "1.1")
        assert api.set_tracking_policy("version", _preferred("lc"))["success"]
        record = _record_of(api, game_id)
        assert (record["latest_version"], record["latest_site"]) == ("1.1", "lc")
        tracking = cast(dict[str, dict[str, object]], record["tracking"])
        assert tracking["version"]["from"] == "global"
        assert tracking["version"]["automatic_value"] == "1.2"
        # The status role stays automatic: no thread flag is rewritten.
        assert tracking["status"]["mode"] == "automatic"

        changed = api.set_game_tracking_policy(
            game_id, "version", {"mode": "automatic"}
        )
        assert changed["success"] and changed["previous"] == {
            TRACKING_POLICY_COLUMN: None
        }
        record = _record_of(api, game_id)
        assert "tracking" not in record and record["latest_version"] == "1.2"

        # Inherit again; Undo restores the earlier policy with update_game.
        inherit = api.set_game_tracking_policy(game_id, "version", None)
        assert _policy(game_id) == {}
        assert _record_of(api, game_id)["latest_version"] == "1.1"
        assert api.update_game(game_id, cast(dict[str, object], inherit["previous"]))[
            "success"
        ]
        assert _policy(game_id) == {"version": {"mode": "automatic", "sources": []}}
    finally:
        api.source_resolver.shutdown()


def test_reset_is_explicit_and_invalid_policies_write_nothing():
    api = _api()
    try:
        for role, policy in (
            ("build", _preferred("f95")),
            ("version", {"mode": "newest"}),
            ("version", _preferred("vndb")),
            ("status", _preferred("ryuugames")),
            ("version", _preferred("f95", "f95")),
            ("version", {"mode": "preferred", "sources": []}),
        ):
            result = api.set_tracking_policy(role, policy)
            assert not result["success"] and result["error_code"]
        assert database.get_setting(TRACKING_POLICY_SETTING) is None
        assert api.set_tracking_policy("status", _preferred("vndb", "f95"))["success"]
        assert api.set_tracking_policy("version", _preferred("lc"))["success"]
        reset = api.reset_tracking_policy()
        assert database.get_setting(TRACKING_POLICY_SETTING) == "{}"
        previous = cast(dict[str, object], reset["previous"])
        assert previous["status"] == _preferred("vndb", "f95")
        # Undo: set each role again.
        for role in ("version", "status"):
            assert api.set_tracking_policy(role, previous[role])["success"]
        assert normalize_tracking_policy(
            database.get_setting(TRACKING_POLICY_SETTING)
        ).keys() == {"version", "status"}
    finally:
        api.source_resolver.shutdown()


def test_metadata_primary_does_not_change_tracking():
    game_id = _both()
    database.update_game(
        game_id, {TRACKING_POLICY_COLUMN: {"version": _preferred("lc")}}
    )
    database.update_game(game_id, {"primary_source": "lc"})
    database.update_game(game_id, {"primary_source": "f95"})
    assert _policy(game_id) == {"version": _preferred("lc")}


def _import_metadata(extra: dict[str, object], *, merge_mode: str = "overwrite"):
    metadata: dict[str, object] = {"title": "Both", "f95_url": F95, **extra}
    backup = build_library_backup({"sections": [SECTION_METADATA]})
    backup["games"] = [{"metadata": metadata}]
    return apply_library_backup(
        backup, {"sections": [SECTION_METADATA]}, merge_mode=merge_mode
    )


def test_backup_carries_intent_without_observations_and_old_files_keep_it():
    game_id = _both()
    link = {"source": "ryuugames", "id": "77", "url": "https://www.ryuugames.com/?p=77"}
    database.replace_game_links(game_id, "user", [link, VNDB])
    _version(game_id, "ryuugames", "77", "V9.9-observed")
    _status(game_id, "vndb", "v17", "completed")
    policy = {"version": _preferred("ryuugames", "f95"), "status": _preferred("vndb")}
    database.update_game(game_id, {TRACKING_POLICY_COLUMN: policy})
    database.update_setting(
        TRACKING_POLICY_SETTING, json.dumps({"status": _preferred("f95")})
    )
    backup = build_library_backup({"sections": list(SUPPORTED_SECTIONS)})
    sync = build_sync_backup("2026-01-01T00:00:00Z", "device")
    for data in (backup, sync):
        text = json.dumps(data)
        # Only the intent travels; what Ryuugames and VNDB reported does not.
        assert "V9.9-observed" not in text
        games = cast(list[dict[str, dict[str, object]]], data["games"])
        assert games[0]["metadata"][TRACKING_POLICY_COLUMN] == policy
    general = cast(dict[str, dict[str, str]], backup["settings"])["general"]
    assert json.loads(general[TRACKING_POLICY_SETTING]) == {"status": _preferred("f95")}

    # An older file (no key or null) and unusable content keep the local policy.
    _import_metadata({})
    _import_metadata({TRACKING_POLICY_COLUMN: None})
    _import_metadata({TRACKING_POLICY_COLUMN: {"version": _preferred("itch")}})
    assert _policy(game_id) == policy
    _import_metadata(
        {TRACKING_POLICY_COLUMN: {"version": _preferred("lc")}},
        merge_mode="fill_missing",
    )
    assert _policy(game_id) == policy
    # An explicit empty object clears it.
    _import_metadata({TRACKING_POLICY_COLUMN: {}})
    assert _policy(game_id) == {}


def _import_setting(value: object | None):
    backup = build_library_backup({"sections": [SECTION_SETTINGS_GENERAL]})
    general = cast(dict[str, dict[str, object]], backup["settings"])["general"]
    if value is None:
        _ = general.pop(TRACKING_POLICY_SETTING, None)
    else:
        general[TRACKING_POLICY_SETTING] = value
    return apply_library_backup(backup, {"sections": [SECTION_SETTINGS_GENERAL]})


def test_global_policy_import_keeps_local_unless_explicitly_reset():
    stored = json.dumps({"version": _preferred("lc")}, separators=(",", ":"))
    database.update_setting(TRACKING_POLICY_SETTING, stored)
    for value in (None, "", '{"version": {"mode": "preferred", "sources": ["x"]}}'):
        _ = _import_setting(value)
        assert database.get_setting(TRACKING_POLICY_SETTING) == stored
    _ = _import_setting('{"status": {"mode": "preferred", "sources": ["vndb"]}}')
    assert normalize_tracking_policy(
        database.get_setting(TRACKING_POLICY_SETTING)
    ) == normalize_tracking_policy({"status": _preferred("vndb")})
    _ = _import_setting("{}")
    assert database.get_setting(TRACKING_POLICY_SETTING) == "{}"


def test_migration_adds_the_column_again_safely():
    game_id = _both()
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute("DROP TRIGGER IF EXISTS sync_games_update")
        _ = conn.execute(f"ALTER TABLE games DROP COLUMN {TRACKING_POLICY_COLUMN}")
    for _ in range(2):
        with closing(database.get_connection()) as conn, conn:
            conn.row_factory = sqlite3.Row
            database._migrate_schema(conn)  # pyright: ignore[reportPrivateUsage]
    assert _policy(game_id) is None


# --- 1.4 release events -----------------------------------------------------


def _no_lc_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(LcVersionChecker, "run", lambda *_args: CheckRunResult())


def _run_check(api: Api, monkeypatch: pytest.MonkeyPatch, f95: dict[str, object]):
    def check(urls, callback):  # noqa: ANN001
        for url in urls:
            callback(url, f95)
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", check)
    assert api.check_all_updates(automatic=True)["success"]
    return cast(list[dict[str, object]], api.get_update_status()["results"])


def test_policy_changes_are_not_releases(monkeypatch):
    sender = MagicMock()
    monkeypatch.setattr("core.desktop_notify.send_notification", sender)
    monkeypatch.setattr("threading.Thread", _InlineThread)
    _no_lc_reads(monkeypatch)
    api = _api()
    try:
        game_id = _both()
        _version(game_id, "f95", "100", "1.2", "2026-11-01T00:00:00Z")
        _version(game_id, "lc", "200", "1.1", "2026-11-02T00:00:00Z")
        database.update_game(game_id, {"finished_version": "0.9"})
        assert api.set_game_tracking_policy(game_id, "version", _preferred("lc"))[
            "success"
        ]
        record = _record_of(api, game_id)
        # Current actions target LC 1.1; the legacy columns keep F95 1.2.
        assert (record["latest_version"], record["latest_site"]) == ("1.1", "lc")
        assert (_game(game_id)["latest_version"], _game(game_id)["latest_site"]) == (
            "1.2",
            "f95",
        )
        database.update_game(game_id, {"skipped_version": "1.1"})

        # Switching to F95 1.2: the skip of 1.1 stays and does not hide 1.2.
        assert api.set_game_tracking_policy(game_id, "version", _preferred("f95"))[
            "success"
        ]
        game = _game(game_id)
        assert (game["version"], game["skipped_version"], game["finished_version"]) == (
            "1.0",
            "1.1",
            "0.9",
        )
        # Back to LC: still skipped, nothing announced.
        assert api.set_game_tracking_policy(game_id, "version", _preferred("lc"))[
            "success"
        ]
        results = _run_check(api, monkeypatch, {"success": True, "version": "1.2"})
        assert results[0]["latest_version"] == "1.1"
        assert results[0]["skipped"] is True and results[0]["has_update"] is False
        sender.assert_not_called()

        # A genuinely newer LC version ends the skip and alerts once.
        def lc_release(_self, selected, sink, _options):  # noqa: ANN001
            for game in selected:
                sink.record_version(int(str(game["id"])), "lc", "200", "1.4")
            return CheckRunResult()

        monkeypatch.setattr(LcVersionChecker, "run", lc_release)
        results = _run_check(api, monkeypatch, {"success": True, "version": "1.2"})
        assert results[0]["latest_version"] == "1.4" and results[0]["has_update"]
        sender.assert_called_once_with("1 game update", "Both")
        sender.reset_mock()
        _ = _run_check(api, monkeypatch, {"success": True, "version": "1.2"})
        sender.assert_not_called()
        # The installed, skipped and finished versions were never touched.
        game = _game(game_id)
        assert (game["version"], game["skipped_version"], game["finished_version"]) == (
            "1.0",
            "1.1",
            "0.9",
        )
    finally:
        api.source_resolver.shutdown()


def _fake_vndb(monkeypatch: pytest.MonkeyPatch, devstatus: list[int]) -> None:
    from core import vndb

    def read_vns(ids, *, cancelled=None):  # noqa: ANN001
        _ = cancelled
        return vndb.VnReads(
            found={
                vid: vndb.parse_vn(
                    {"id": vid, "title": "Novel", "devstatus": devstatus[0]}
                )
                for vid in ids
            }
        )

    monkeypatch.setattr(vndb, "read_vns", read_vns)


def _forget_vndb_read(game_id: int) -> None:
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute(
            "UPDATE game_source_state SET live_at = '' WHERE game_id = ?", (game_id,)
        )


@pytest.mark.parametrize("off", [True, False])
def test_status_alerts_follow_the_selected_source_only(monkeypatch, off):
    sender = MagicMock()
    monkeypatch.setattr("core.desktop_notify.send_notification", sender)
    monkeypatch.setattr("threading.Thread", _InlineThread)
    devstatus = [1]  # In development.
    _fake_vndb(monkeypatch, devstatus)
    api = _api()
    try:
        # A wishlisted game (no executable) with an F95 thread and VNDB.
        game_id = database.add_game("Novel", "", F95)
        assert game_id is not None
        database.replace_game_links(game_id, "user", [VNDB])
        database.update_game(
            game_id, {TRACKING_POLICY_COLUMN: {"status": _preferred("vndb")}}
        )
        completed = {"success": True, "version": "0.5", "thread_completed": True}
        # The thread completes; VNDB (selected) still says in development.
        results = _run_check(api, monkeypatch, completed)
        assert _game(game_id)["thread_completed"]
        assert results[0]["newly_finished"] is False
        sender.assert_not_called()
        record = _record_of(api, game_id)
        assert record["thread_completed"] == 0
        # VNDB reports it finished: one completion alert, then none.
        devstatus[0] = 0
        _forget_vndb_read(game_id)
        database.update_game(game_id, {"update_checks_off": off})
        api.set_window_focused(False)
        assert api.check_all_updates([game_id])["success"]
        if off:
            sender.assert_not_called()
        else:
            sender.assert_called_once_with("1 wishlist game completed", "Novel")
        database.update_game(game_id, {"update_checks_off": False})
        sender.reset_mock()
        _forget_vndb_read(game_id)
        _ = _run_check(api, monkeypatch, completed)
        sender.assert_not_called()
        assert _record_of(api, game_id)["thread_completed"] == 1
    finally:
        api.source_resolver.shutdown()


# --- 1.5 restart, sync and legacy reconciliation ----------------------------


def test_independent_choices_survive_restart_sync_and_legacy_edits(monkeypatch):
    sender = MagicMock()
    monkeypatch.setattr("core.desktop_notify.send_notification", sender)
    game_id = _both("Tracked", "")
    database.replace_game_links(game_id, "user", [VNDB])
    _version(game_id, "f95", "100", "1.2", "2026-11-01T00:00:00Z")
    _version(game_id, "lc", "200", "1.1", "2026-11-02T00:00:00Z")
    _status(game_id, "f95", "100", "")
    _status(game_id, "vndb", "v17", "completed")
    database.update_game(
        game_id,
        {
            "skipped_version": "1.1",
            TRACKING_POLICY_COLUMN: {
                "version": _preferred("lc"),
                "status": _preferred("vndb"),
            },
        },
    )

    def check(expected_version: str, expected_status: int) -> None:
        api = _api()
        try:
            record = _record_of(api, game_id)
            assert (record["latest_version"], record["latest_site"]) == (
                expected_version,
                "lc",
            )
            assert record["thread_completed"] == expected_status
            assert record["skipped_version"] == "1.1"
            game = _game(game_id)
            # The legacy columns keep the automatic F95 result for older wLib.
            assert (game["latest_version"], game["latest_site"]) == ("1.2", "f95")
            assert not game["thread_completed"]
        finally:
            api.source_resolver.shutdown()

    check("1.1", 1)
    # Restart: the start-up reconcile changes nothing.
    database.init_db()
    _ = database.reconcile_source_state([game_id])
    check("1.1", 1)

    # Sync from an older peer that edited only the legacy columns.
    payload = build_sync_backup("2030-01-01T00:00:00Z", "older-peer")
    games = cast(list[dict[str, dict[str, object]]], payload["games"])
    metadata = games[0]["metadata"]
    metadata["lc_latest_version"] = "1.15"
    metadata["lc_latest_at"] = "2026-11-05T00:00:00Z"
    _ = metadata.pop(TRACKING_POLICY_COLUMN)
    _ = apply_library_backup(
        payload, {"sections": ["metadata", "user_state"]}, sync=True
    )
    check("1.15", 1)

    # A fresh device gets the intent from the file but no VNDB observation.
    backup = build_library_backup({"sections": list(SUPPORTED_SECTIONS)})
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute("DELETE FROM game_source_state")
    _ = apply_library_backup(backup, {"sections": list(SUPPORTED_SECTIONS)})
    _ = database.reconcile_source_state(None)
    # The LC version comes back from the legacy columns; the VNDB status is
    # unknown until VNDB is read (no fallback is listed), and nothing alerted.
    check("1.15", 0)
    sender.assert_not_called()


# --- 2.3 one effective result ----------------------------------------------


def test_an_unselected_release_is_not_an_update(monkeypatch, tmp_path):
    sender = MagicMock()
    monkeypatch.setattr("core.desktop_notify.send_notification", sender)
    monkeypatch.setattr("threading.Thread", _InlineThread)
    _no_lc_reads(monkeypatch)
    api = _api()
    try:
        game_id = _both()
        database.update_game(game_id, {"version": "1.1"})
        _version(game_id, "f95", "100", "1.1", "2026-11-01T00:00:00Z")
        _version(game_id, "lc", "200", "1.1", "2026-11-01T00:00:00Z")
        assert api.set_game_tracking_policy(game_id, "version", _preferred("lc"))[
            "success"
        ]
        # F95 (not selected) releases 1.3: no update, no alert, no download.
        results = _run_check(api, monkeypatch, {"success": True, "version": "1.3"})
        assert results[0]["latest_version"] == "1.1"
        assert results[0]["has_update"] is False
        sender.assert_not_called()
        record = _record_of(api, game_id)
        assert (record["latest_version"], record["latest_site"]) == ("1.1", "lc")
        # Older wLib still sees the automatic F95 result.
        assert (_game(game_id)["latest_version"], _game(game_id)["latest_site"]) == (
            "1.3",
            "f95",
        )
        # Download folder offers follow the tracked version too: an archive
        # of the unselected 1.3 release is not offered as this game's update.
        from core.archive_install import match_download_offers, read_download_folder

        folder = tmp_path / "downloads"
        folder.mkdir()
        database.update_setting("downloads_folder", str(folder))
        archive = folder / "Both-1.3-pc.zip"
        archive.write_bytes(b"archive")
        reading = read_download_folder(now=archive.stat().st_mtime + 60)
        assert match_download_offers(reading) == []
        database.update_game(
            game_id, {TRACKING_POLICY_COLUMN: {"version": {"mode": "automatic"}}}
        )
        assert [offer["archive_path"] for offer in match_download_offers(reading)] == [
            str(archive)
        ]
    finally:
        api.source_resolver.shutdown()


def test_an_explicit_forum_choice_keeps_its_site_on_equal_versions():
    from core.sources.tracking import effective_game
    from core.update_downloads import default_download_site, download_sites

    game_id = _both()
    _version(game_id, "f95", "100", "v1.2")
    _version(game_id, "lc", "200", "1.2")
    assert _game(game_id)["latest_site"] == "both"
    database.update_game(
        game_id, {TRACKING_POLICY_COLUMN: {"version": _preferred("lc")}}
    )
    game = effective_game(game_id)
    assert game is not None
    assert (game["latest_version"], game["latest_site"]) == ("1.2", "lc")
    sites = download_sites(game, lc_enabled=True, lc_plus=True)
    # The build picker opens on the tracked forum, not on F95 for "both".
    assert default_download_site(game, sites) == "lc"
    # Compared together, the tie stays "both" with the F95 spelling.
    database.update_game(
        game_id,
        {
            TRACKING_POLICY_COLUMN: {
                "version": {"mode": "multiple", "sources": ["lc", "f95"]}
            }
        },
    )
    game = effective_game(game_id)
    assert game is not None
    assert (game["latest_version"], game["latest_site"]) == ("v1.2", "both")


def test_bulk_tracking_chunks_large_libraries(monkeypatch):
    from core.sources.tracking import check_baseline, finalize_check_results

    first = _both()
    second = database.add_game(
        "LC only",
        "/second",
        "",
        "1.0",
        lc_url="https://lewdcorner.com/threads/201/",
        lc_mode="on",
    )
    assert second is not None
    _version(first, "lc", "200", "1.3")
    _version(second, "lc", "201", "1.4")
    database.update_setting(
        TRACKING_POLICY_SETTING, json.dumps({"version": _preferred("lc")})
    )
    baseline = check_baseline(database.get_all_games())
    monkeypatch.setattr(database, "GAMES_BY_IDS_MAX", 1)
    results: list[dict[str, object]] = [{"id": first}, {"id": second}]
    _ = finalize_check_results(results, baseline)
    assert [row["latest_version"] for row in results] == ["1.3", "1.4"]


def test_version_only_row_does_not_mask_a_known_status():
    from core.sources.tracking import tracking_for_games

    gid = _both()
    _version(gid, "lc", "200", "1.2")
    _status(gid, "f95", "100", "completed")
    database.update_game(gid, {"tracking_policy": {"status": _preferred("lc", "f95")}})
    result = tracking_for_games(database.get_all_games())[gid].status
    assert (result.site, result.value, result.fallback) == ("f95", "completed", True)
    _status(gid, "lc", "200", "")
    result = tracking_for_games(database.get_all_games())[gid].status
    assert (result.site, result.value, result.fallback) == ("lc", "", False)


def test_role_undo_keeps_other_changes_and_syncs_explicit_inheritance():
    api = _api()
    try:
        gid = _both()
        assert api.set_game_tracking_policy(gid, "version", _preferred("lc"))["success"]
        assert api.set_game_tracking_policy(gid, "status", _preferred("vndb"))[
            "success"
        ]
        assert api.set_game_tracking_policy(gid, "version", None)["success"]
        assert _policy(gid) == {"status": _preferred("vndb")}
        assert api.set_game_tracking_policy(gid, "status", None)["success"]
        assert _policy(gid) == {}
    finally:
        api.source_resolver.shutdown()


def test_switch_during_check_and_older_evidence_are_not_release_events():
    from core.sources.tracking import check_baseline, finalize_check_results

    gid = _both(exe="")
    _version(gid, "f95", "100", "1.2")
    _version(gid, "lc", "200", "1.3")
    _status(gid, "f95", "100", "")
    _status(gid, "lc", "200", "completed")
    baseline = check_baseline(database.get_all_games())
    database.update_game(
        gid,
        {"tracking_policy": {"version": _preferred("f95"), "status": _preferred("lc")}},
    )
    results: list[dict[str, object]] = [{"id": gid, "newly_finished": True}]
    events = finalize_check_results(results, baseline)
    assert results[0]["latest_version"] == "1.2"
    assert gid in events.silent_versions and not results[0]["newly_finished"]
    baseline = check_baseline(database.get_all_games())
    _version(gid, "f95", "100", "1.1")
    assert gid in finalize_check_results(results, baseline).silent_versions

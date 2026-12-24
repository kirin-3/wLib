# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for Task 1.1 & 1.2: effective source overrides, Local only, partial
saves, sync while masked, and startup policy loading before services start.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pytest

from core import database, library_backup, source_choices
from core.api import Api
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)
from core.catalog import CATALOG_FILE, SIDECAR_FILE
from core.downloads.queue import (
    HELD,
    PAUSED,
    QUEUED,
    REASON_LOCAL_ONLY,
    RETRY_WAIT,
    DownloadQueue,
    WorkerState,
)


def _new_api() -> Api:
    database.init_db()
    database.update_settings(
        {
            SOURCES_RESOLVED_ONCE_SETTING: "1",
            SOURCE_TAGS_MERGED_ONCE_SETTING: "1",
            "onboarding": "done",
        }
    )
    return Api()


class _FakeWorker:
    def __init__(self, kind: str = "host") -> None:
        self.kind = kind
        self.started: list[str] = []
        self.prepared: list[str] = []
        self.stopped: list[str] = []

    def prepare(self, job, context) -> None:
        self.prepared.append(job.id)

    def start(self, job) -> None:
        self.started.append(job.id)

    def stop(self, job) -> None:
        self.stopped.append(job.id)

    def remove(self, job, *, keep_partial: bool = False) -> None:
        pass

    def forget(self, job) -> None:
        pass

    def snapshot(self, job) -> WorkerState:
        return WorkerState(phase="stopped")

    def restore(self, job) -> bool:
        return True

    def unclaimed(self, claimed: set[str]) -> list:
        return []

    def set_speed_share(self, kib: int, limited: bool) -> None:
        pass

    def cleanup(self, jobs: list) -> None:
        pass


def test_effective_policy_inheritance_and_empty_override() -> None:
    api = _new_api()
    try:
        # Shared disables F95 and LC; with override off, device inherits them.
        assert api.save_settings({"sources_off": ["f95", "lc"]})["success"] is True
        settings = api.get_settings()
        assert settings["sources_off"] == ["f95", "lc"]
        assert settings["sources_override_enabled"] is False
        assert settings["sources_off_override"] == []
        assert settings["effective_sources_off"] == ["f95", "lc"]
        assert source_choices.sites_off() == frozenset({"f95", "lc"})

        # Enabling override with an explicitly empty list enables EVERY site on
        # this device without changing the shared list.
        assert (
            api.save_settings(
                {"sources_override_enabled": True, "sources_off_override": []}
            )["success"]
            is True
        )
        settings = api.get_settings()
        assert settings["sources_off"] == ["f95", "lc"]
        assert settings["sources_override_enabled"] is True
        assert settings["sources_off_override"] == []
        assert settings["effective_sources_off"] == []
        assert source_choices.sites_off() == frozenset()

        # Partial save of local_only does not disturb override or shared sites.
        assert api.save_settings({"local_only": True})["success"] is True
        settings = api.get_settings()
        assert settings["local_only"] is True
        assert settings["sources_override_enabled"] is True
        assert settings["sources_off"] == ["f95", "lc"]
        assert settings["effective_sources_off"] == []

        # Turning override off restores inheritance from shared sources_off.
        assert api.save_settings({"sources_override_enabled": False})["success"] is True
        settings = api.get_settings()
        assert settings["sources_override_enabled"] is False
        assert settings["effective_sources_off"] == ["f95", "lc"]
        assert source_choices.sites_off() == frozenset({"f95", "lc"})
    finally:
        api.source_resolver.shutdown()
        api._download_queue.close()


def test_partial_save_validation_and_sync_while_masked() -> None:
    api = _new_api()
    try:
        bad = api.save_settings({"local_only": "yes"})
        assert bad["success"] is False
        assert bad.get("field") == "local_only"

        bad_override = api.save_settings({"sources_override_enabled": 1})
        assert bad_override["success"] is False
        assert bad_override.get("field") == "sources_override_enabled"

        bad_list = api.save_settings({"sources_off_override": "f95"})
        assert bad_list["success"] is False
        assert bad_list.get("field") == "sources_off_override"

        # Configure device override to keep only VNDB enabled (all others off)
        # and turn on Local only.
        only_vndb_off = [
            s for s in source_choices.BUILTIN_PROVIDER_ORDER if s != "vndb"
        ]
        assert (
            api.save_settings(
                {
                    "sources_off": ["dlsite"],
                    "sources_override_enabled": True,
                    "sources_off_override": only_vndb_off,
                    "local_only": True,
                }
            )["success"]
            is True
        )

        # Backup export must NEVER contain device-local policy keys.
        exported = library_backup.build_library_backup()
        general = cast(
            dict[str, object],
            cast(dict[str, object], exported["settings"])["general"],
        )
        assert general["sources_off"] == json.dumps(["dlsite"])
        assert "sources_override_enabled" not in general
        assert "sources_off_override" not in general
        assert "local_only" not in general

        # Simulate incoming sync/import that updates shared sources_off to ["steam"]
        # while device override is active.
        incoming = library_backup.build_library_backup()
        cast(
            dict[str, object],
            cast(dict[str, object], incoming["settings"])["general"],
        )["sources_off"] = json.dumps(["steam"])
        result = library_backup.apply_library_backup(
            incoming,
            {
                "sections": ["settings_general"],
                "merge_mode": "overwrite",
                "mirror": True,
                "sync": True,
            },
        )
        assert int(str(result["settings_updated"])) > 0

        # Underlying shared sources_off updated, while device override and Local
        # only stay intact and effective sites stay masked to VNDB alone.
        settings = api.get_settings()
        assert settings["sources_off"] == ["steam"]
        assert settings["sources_override_enabled"] is True
        assert settings["effective_sources_off"] == only_vndb_off
        assert settings["local_only"] is True
        assert source_choices.enabled_sites() == ("vndb",)

        # Clearing the override reveals the latest synced shared choice (["steam"]).
        assert api.save_settings({"sources_override_enabled": False})["success"] is True
        settings = api.get_settings()
        assert settings["effective_sources_off"] == ["steam"]
        assert source_choices.sites_off() == frozenset({"steam"})
    finally:
        api.source_resolver.shutdown()
        api._download_queue.close()


def test_startup_loads_policy_before_services_with_and_without_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def fail_opener(url: str, headers: object) -> object:
        calls.append(url)
        raise AssertionError(f"Unexpected catalog network request: {url}")

    monkeypatch.setattr("core.catalog._urllib_open", fail_opener)
    database.init_db()
    database.update_settings(
        {
            "onboarding": "done",
            "catalog_enabled": "1",
            source_choices.LOCAL_ONLY_SETTING: "true",
            SOURCES_RESOLVED_ONCE_SETTING: "1",
            SOURCE_TAGS_MERGED_ONCE_SETTING: "1",
        }
    )

    # Startup WITHOUT catalog copy: zero network calls, policy loaded before services.
    api_no_cat = Api()
    try:
        assert source_choices.local_only() is True
        assert calls == []
        assert api_no_cat.catalog.status()["installed"] is False
    finally:
        api_no_cat.source_resolver.shutdown()
        api_no_cat._download_queue.close()

    # Startup WITH an installed catalog copy: zero network calls, local copy stays intact.
    data_dir = Path(database.DB_PATH).parent
    catalog_path = data_dir / CATALOG_FILE
    sidecar_path = data_dir / SIDECAR_FILE
    catalog_path.write_bytes(b"placeholder-catalog")
    sidecar_path.write_text(
        json.dumps(
            {
                "manifest": {
                    "schema_version": 1,
                    "snapshot": {"sha256": "abc123", "path": "c.db.xz", "size": 10},
                }
            }
        ),
        encoding="utf-8",
    )

    api_with_cat = Api()
    try:
        assert source_choices.local_only() is True
        assert calls == []
        assert catalog_path.is_file()
        assert api_with_cat.catalog.installed_sha256() == "abc123"
    finally:
        api_with_cat.source_resolver.shutdown()
        api_with_cat._download_queue.close()


def test_policy_change_while_queue_has_pending_work() -> None:
    database.init_db()
    worker = _FakeWorker("host")
    now = [1000.0]
    queue = DownloadQueue(
        [worker],
        clock=lambda: now[0],
        run_thread=False,
    )
    job = queue.add("host", 1, "Game A", "1.0", {"site": "f95", "host": "pixeldrain"})
    # Put one job in RETRY_WAIT and one in PAUSED, plus one RUNNING.
    job.state = RETRY_WAIT
    job.retries = 1
    job.retry_at = 1005.0
    job2 = queue.add("host", 2, "Game B", "1.0", {"site": "f95", "host": "pixeldrain"})
    job2.state = PAUSED
    job3 = queue.add("host", 3, "Game C", "1.0", {"site": "f95", "host": "pixeldrain"})
    job3.state = QUEUED

    # Turn on Local only while work is queued / waiting retry.
    database.update_setting(source_choices.LOCAL_ONLY_SETTING, "true")
    queue.apply_policy()

    # Queued job becomes HELD(local_only); paused job stays PAUSED; retry job
    # does NOT fire even when retry_at passes and consumes no retry budget.
    assert job3.state == HELD
    assert job3.reason == REASON_LOCAL_ONLY
    assert job2.state == PAUSED
    now[0] = 2000.0
    queue.tick()
    assert job.state == RETRY_WAIT
    assert job.retries == 1
    assert worker.started == []

    # Turn off Local only: HELD job becomes QUEUED and starts; user-paused job
    # MUST stay PAUSED!
    database.update_setting(source_choices.LOCAL_ONLY_SETTING, "false")
    queue.apply_policy()
    assert job2.state == PAUSED
    assert job3.id in worker.started


def test_task_2_1_dispatch_gating_retries_and_stale_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Task 2.1: catalog, checks, account refresh, metadata backfills and
    extension-mediated requests are gated at dispatch; stale in-flight results
    are discarded and zero external calls occur when blocked.
    """
    from core import (
        dlsite_account,
        extension_bridge,
        lewdcorner_plus,
        ryuugames,
        scraper,
        steam_store,
        vndb,
    )
    from core.catalog import CatalogClient
    from core.dlsite_purchases import PurchaseRead, PurchaseReader
    from core.f95_lists import AccountReader
    from core.network_policy import NetworkPolicyBlockedError

    database.init_db()
    recorded: list[str] = []

    def fail_urlopen(req: object, *args: object, **kwargs: object) -> object:
        url = getattr(req, "full_url", str(req))
        recorded.append(str(url))
        raise AssertionError(f"Unexpected external transport call: {url}")

    monkeypatch.setattr("core.scraper.urlopen", fail_urlopen)
    monkeypatch.setattr("core.vndb.urlopen", fail_urlopen)
    monkeypatch.setattr("core.steam_store.urlopen", fail_urlopen)
    monkeypatch.setattr("core.ryuugames.urlopen", fail_urlopen)

    # 1. Under Local only, catalog check, auto update check, direct provider
    # transports, metadata backfill, LC Plus detection, and extension bridge
    # dispatch zero external calls.
    database.update_settings(
        {
            source_choices.LOCAL_ONLY_SETTING: "true",
            "onboarding": "done",
            SOURCES_RESOLVED_ONCE_SETTING: "1",
            SOURCE_TAGS_MERGED_ONCE_SETTING: "1",
        }
    )

    cat_calls: list[str] = []
    client = CatalogClient(
        str(tmp_path),
        app_version="1.0.0",
        opener=lambda url, headers: (cat_calls.append(url), None)[1],  # type: ignore[return-value]
    )
    cat_res = client.check(force=False)
    assert cat_res["skipped"] == "local_only"
    assert cat_calls == []

    with pytest.raises(vndb.VndbError):
        vndb._post({"filters": ["id", "=", "v1"]})
    with pytest.raises(steam_store.SteamError):
        steam_store._get(
            "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/"
        )
    with pytest.raises(ryuugames.RyuugamesError):
        ryuugames._get_json("https://www.ryuugames.com/wp-json/wp/v2/posts/1")
    with pytest.raises(NetworkPolicyBlockedError):
        extension_bridge.fetch("https://f95zone.to/threads/123/", site="f95")
    with pytest.raises(NetworkPolicyBlockedError):
        extension_bridge.fetch_image(
            "https://lewdcorner.com/attachments/a.1/", background=False
        )
    assert recorded == []

    api = _new_api()
    try:
        # Automatic update check is blocked under Local only.
        monkeypatch.setattr("core.background_schedule.has_network", lambda: True)
        monkeypatch.setattr(api, "_refresh_app_release", lambda: None)
        api.build_schedule().tick()
        assert api.get_update_status()["running"] is False
        assert database.get_setting("last_update_check_try") is None
        assert api.check_all_updates(automatic=True)["error_code"] == "local_only"

        # Adding a game with an F95 URL does not start background F95 metadata backfill.
        add_res = api.add_game(
            title="Offline Game",
            exe_path="",
            f95_url="https://f95zone.to/threads/12345/",
            fetch_metadata=True,
        )
        assert add_res["success"] is True
        assert add_res["metadata_pending"] is False

        # Explicit check without one-time approval asks for confirmation, zero calls.
        confirm_res = api.check_all_updates(automatic=False)
        assert confirm_res["success"] is False
        assert confirm_res["error_code"] == "local_only_confirm"

        # Account reads require confirmation under Local only and refuse disabled sites.
        assert api.start_f95_account_read()["error_code"] == "local_only_confirm"
        assert api.start_dlsite_purchase_read()["error_code"] == "local_only_confirm"
        assert api.check_lc_plus()["error_code"] == "local_only_confirm"
        assert api.check_catalog_now()["error_code"] == "local_only_confirm"
        assert recorded == []

        # 2. Stale in-flight metadata backfill is discarded if policy changes mid-request.
        database.update_setting(source_choices.LOCAL_ONLY_SETTING, "false")
        game_id = int(str(add_res["id"]))

        def slow_metadata(url: str) -> dict[str, object]:
            # Policy flips to Local only while request is in flight!
            database.update_setting(source_choices.LOCAL_ONLY_SETTING, "true")
            return {
                "success": True,
                "title": "Stale Title",
                "developer": "Stale Dev",
                "engine": "Ren'Py",
                "tags": ["stale-tag"],
            }

        monkeypatch.setattr(api.scraper, "get_thread_metadata", slow_metadata)
        api._fetch_added_game_metadata(
            game_id, "https://f95zone.to/threads/12345/", True
        )
        stored_game = database.get_game(game_id)
        assert stored_game is not None
        assert str(stored_game.get("developer") or "") == ""

        # 3. Stale in-flight F95 account read & DLsite purchase read are discarded
        # if the provider is turned off mid-flight.
        database.update_settings(
            {
                source_choices.LOCAL_ONLY_SETTING: "false",
                source_choices.SOURCES_OFF_SETTING: "[]",
            }
        )

        def fake_f95_fetch(url: str) -> tuple[int, str, str]:
            # Disable F95 mid-flight!
            database.update_setting(
                source_choices.SOURCES_OFF_SETTING, json.dumps(["f95"])
            )
            return (200, url, "<html></html>")

        f95_reader = AccountReader(fetch=fake_f95_fetch, preflight=lambda: None)
        started = f95_reader.start()
        assert started["success"] is True
        if f95_reader._thread is not None:
            f95_reader._thread.join(timeout=5)
        f95_status = f95_reader.status()
        assert f95_status["state"] in ("error", "cancelled")

        # Stale DLsite purchase read discarded when DLsite turns off mid-flight.
        database.update_setting(source_choices.SOURCES_OFF_SETTING, "[]")
        stored_purchases: list[object] = []
        monkeypatch.setattr(
            dlsite_account,
            "load_session",
            lambda: {"cookies": {}, "user_agent": "test"},
        )

        def fake_dlsite_read(**kwargs: object) -> PurchaseRead:
            database.update_setting(
                source_choices.SOURCES_OFF_SETTING, json.dumps(["dlsite"])
            )
            return PurchaseRead(
                games={"RJ012345": {"workno": "RJ012345", "title": "Stale"}},
                other_works=0,
                read_at="2026-01-01T00:00:00Z",
            )

        dlsite_reader = PurchaseReader(
            read=fake_dlsite_read,
            store=lambda items: stored_purchases.extend(items),
        )
        dl_started = dlsite_reader.start()
        assert dl_started["success"] is True
        import time as _time

        deadline = _time.monotonic() + 5.0
        while (
            dlsite_reader.status()["state"] == "running"
            and _time.monotonic() < deadline
        ):
            _time.sleep(0.02)
        assert dlsite_reader.status()["state"] == "error"
        assert stored_purchases == []

        # LC Plus detection skips when LC is disabled or Local only is on.
        database.update_setting(source_choices.SOURCES_OFF_SETTING, json.dumps(["lc"]))
        assert lewdcorner_plus.detect("connect")["skipped"] == "provider_disabled"
        assert (
            scraper.fetch_thread_download_links(
                "https://lewdcorner.com/threads/99/", site="lc"
            )["code"]
            == "provider_disabled"
        )
        assert recorded == []
    finally:
        api.source_resolver.shutdown()
        api._download_queue.close()


def test_task_2_5_startup_cover_fallback_and_sync_regression(
    monkeypatch: pytest.MonkeyPatch,
    posted_events: list[tuple[str, object]],
) -> None:
    """One check across startup, cover fallback and library sync under Local only."""
    from core import scraper
    from core.network_policy import renderer_url_allowed

    requests: list[str] = []

    def no_network(url: str, *_args: object, **_kwargs: object) -> object:
        requests.append(str(url))
        raise AssertionError(f"Unexpected game request: {url}")

    monkeypatch.setattr(scraper, "f95_get_bytes", no_network)
    monkeypatch.setattr("core.catalog._urllib_open", no_network)
    database.init_db()
    cover = "https://attachments.f95zone.to/2024/01/cover.jpg"
    game_id = database.add_game(
        "Cold", "", "https://f95zone.to/threads/cold.1/", cover_image=cover
    )
    database.update_settings(
        {
            SOURCES_RESOLVED_ONCE_SETTING: "1",
            SOURCE_TAGS_MERGED_ONCE_SETTING: "1",
            "onboarding": "done",
            "catalog_enabled": "1",
            "sources_off": json.dumps(["dlsite"]),
            source_choices.LOCAL_ONLY_SETTING: "true",
        }
    )

    def shared_state() -> tuple[object, str | None]:
        exported = library_backup.build_library_backup()
        general = cast(dict[str, object], exported["settings"])["general"]
        return general, database.get_setting("sync_local_modified_at")

    general_before, modified_before = shared_state()

    api = Api()
    try:
        # Startup: the policy is loaded before services, and nothing is fetched.
        assert source_choices.local_only() is True
        api.cover_cache._fill()  # pyright: ignore[reportPrivateUsage]
        assert requests == []

        # Cover fallback: no cached copy, so the window would fall back to the
        # remote URL; the renderer guard refuses it under Local only.
        game = next(g for g in api.get_games() if g["id"] == game_id)
        assert not game.get("cover_cache_url")
        assert game["cover_image_path"] == cover
        assert renderer_url_allowed(cover) is False

        # Device-only changes leave the shared payload and its change time alone.
        assert (
            api.save_settings(
                {
                    "sources_override_enabled": True,
                    "sources_off_override": ["f95"],
                    "local_only": True,
                }
            )["success"]
            is True
        )
        assert api.save_settings({"local_only": False})["success"] is True
        assert api.save_settings({"local_only": True})["success"] is True
        general_after, modified_after = shared_state()
        assert general_after == general_before
        assert modified_after == modified_before

        # Sync cannot lift the override or Local only, even from a crafted file.
        incoming = library_backup.build_library_backup()
        incoming_general = cast(
            dict[str, object], cast(dict[str, object], incoming["settings"])["general"]
        )
        incoming_general["sources_off"] = json.dumps([])
        incoming_general["local_only"] = "false"
        incoming_general["sources_override_enabled"] = "false"
        incoming_general["sources_off_override"] = json.dumps([])
        _ = library_backup.apply_library_backup(
            incoming,
            {
                "sections": ["settings_general"],
                "merge_mode": "overwrite",
                "mirror": True,
                "sync": True,
            },
        )
        monkeypatch.setattr(api, "window", object())
        api._on_sync_pull()  # pyright: ignore[reportPrivateUsage]
        assert (
            "wlib-network-policy-changed",
            {"sources_off": [], "local_only": True, "effective_sources_off": ["f95"]},
        ) in posted_events
        settings = api.get_settings()
        assert settings["sources_off"] == []
        assert settings["local_only"] is True
        assert settings["sources_override_enabled"] is True
        assert settings["effective_sources_off"] == ["f95"]
        assert source_choices.local_only() is True
        assert requests == []
    finally:
        api.source_resolver.shutdown()
        api._download_queue.close()  # pyright: ignore[reportPrivateUsage]


def test_stale_policy_read_cannot_replace_a_newer_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database.init_db()
    calls = 0

    def read() -> dict[str, object]:
        nonlocal calls
        calls += 1
        if calls == 1:
            source_choices.forget_policy()
            return {"local_only": "false"}
        return {"local_only": "true"}

    monkeypatch.setattr(source_choices, "_policy_reader", (read, lambda: "isolated"))
    source_choices.forget_policy()
    assert source_choices.local_only()
    assert source_choices.local_only()
    assert calls == 2

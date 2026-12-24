# SPDX-License-Identifier: GPL-3.0-or-later
import threading
import time

from core.api import Api
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)
from core import database


def _make_api() -> Api:
    database.init_db()
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    return Api()


def test_wait_for_first_library_load_times_out_without_report():
    api = _make_api()
    started = time.monotonic()
    assert api.wait_for_first_library_load(0.05) is False
    elapsed = time.monotonic() - started
    assert elapsed >= 0.04


def test_wait_for_first_library_load_returns_immediately_after_report():
    api = _make_api()
    assert api.report_first_library_load() == {"success": True}
    started = time.monotonic()
    assert api.wait_for_first_library_load(2.0) is True
    assert time.monotonic() - started < 0.2
    # A second report changes nothing and keeps the wait satisfied.
    assert api.report_first_library_load() == {"success": True}
    assert api.wait_for_first_library_load(0.0) is True


def test_wait_for_first_library_load_wakes_waiting_thread():
    api = _make_api()
    results: list[bool] = []

    def waiter() -> None:
        results.append(api.wait_for_first_library_load(2.0))

    thread = threading.Thread(target=waiter, daemon=True)
    thread.start()
    time.sleep(0.03)
    assert results == []
    assert api.report_first_library_load() == {"success": True}
    thread.join(timeout=1.0)
    assert results == [True]


class _RecordingService:
    def __init__(self, name: str, log: list[tuple[str, float]]) -> None:
        self._name = name
        self._log = log
        self.started = threading.Event()

    def start(self) -> None:
        self._log.append((self._name, time.monotonic()))
        self.started.set()


class _FakeLoadedApi:
    def __init__(self, log: list[tuple[str, float]]) -> None:
        self.controller_watcher = _RecordingService("controller_watcher", log)
        self.cover_cache = _RecordingService("cover_cache", log)
        self.cover_cards = _RecordingService("cover_cards", log)
        self._first_load = threading.Event()
        self.schedule: list[bool] = []
        self.followed = 0

    def start_schedule(self, *, hidden: bool = False) -> None:
        self.schedule.append(hidden)

    def follow_login_entry(self) -> None:
        self.followed += 1

    def report_first_library_load(self) -> None:
        self._first_load.set()

    def wait_for_first_library_load(self, timeout: float) -> bool:
        return self._first_load.wait(timeout)


def test_run_loaded_services_waits_for_report():
    import main as main_module

    log: list[tuple[str, float]] = []
    loaded = threading.Event()
    api = _FakeLoadedApi(log)
    thread = threading.Thread(
        target=main_module.run_loaded_services,
        args=(loaded, api),
        kwargs={"loaded_timeout": 2.0, "cover_start_limit": 2.0},
        daemon=True,
    )
    thread.start()
    loaded.set()
    assert api.controller_watcher.started.wait(1.0)
    time.sleep(0.05)
    # Cover services stay idle until the first load is reported.
    assert not api.cover_cache.started.is_set()
    assert not api.cover_cards.started.is_set()

    reported_at = time.monotonic()
    api.report_first_library_load()
    thread.join(timeout=1.0)
    assert not thread.is_alive()
    assert [name for name, _ in log] == [
        "controller_watcher",
        "cover_cache",
        "cover_cards",
    ]
    assert log[1][1] >= reported_at
    assert log[1][1] - reported_at < 0.3


def test_run_loaded_services_starts_after_limit_without_report():
    import main as main_module

    log: list[tuple[str, float]] = []
    loaded = threading.Event()
    api = _FakeLoadedApi(log)
    loaded.set()
    started_at = time.monotonic()
    main_module.run_loaded_services(
        loaded, api, loaded_timeout=1.0, cover_start_limit=0.1
    )
    assert [name for name, _ in log] == [
        "controller_watcher",
        "cover_cache",
        "cover_cards",
    ]
    assert log[0][1] - started_at < 0.05
    assert log[1][1] - log[0][1] >= 0.08
    assert main_module.COVER_SERVICES_START_LIMIT_SECONDS == 5.0


def test_the_checks_do_not_need_a_page():
    import main as main_module

    log: list[tuple[str, float]] = []
    api = _FakeLoadedApi(log)
    main_module.run_loaded_services(threading.Event(), api, loaded_timeout=0.01)
    assert log == []
    assert api.schedule == [False] and api.followed == 1


def test_a_hidden_start_begins_the_checks_before_the_page_loads(monkeypatch):
    import main as main_module

    monkeypatch.setattr(main_module, "HIDDEN_LOAD_LIMIT_SECONDS", 0.05)
    api = _FakeLoadedApi([])
    main_module.run_loaded_services(
        threading.Event(), api, hidden=True, loaded_timeout=0.01
    )
    # The first call counts (see start_schedule()).
    assert api.schedule[0] is True


def test_catalog_waits_for_renderer_after_first_list(monkeypatch):
    api = _make_api()
    monkeypatch.setattr(api, "window", object())
    api.get_games()
    assert not api._catalog_start_ready.is_set()
    api.report_first_library_load()
    assert api._catalog_start_ready.is_set()


def test_headless_first_list_releases_catalog_only():
    api = _make_api()
    assert not api._catalog_start_ready.is_set()
    api.get_games()
    assert api._catalog_start_ready.is_set()
    assert not api.wait_for_first_library_load(0)


def test_offline_index_waits_for_render_without_starting_a_check(monkeypatch):
    api = _make_api()
    entered = threading.Event()
    indexed = threading.Event()
    monkeypatch.setattr(api, "_catalog_held", False)
    monkeypatch.setattr(api, "_catalog_enabled", lambda: True)
    monkeypatch.setattr("core.source_choices.automatic_network_allowed", lambda: False)
    monkeypatch.setattr(api.catalog, "installed_sha256", lambda: "cached")
    monkeypatch.setattr(api.discover_index, "is_current", lambda sha: False)
    monkeypatch.setattr(api.discover_index, "ensure", lambda path, sha: indexed.set())
    wait = api.catalog.wait_for_startup

    def waiting():
        entered.set()
        wait()

    monkeypatch.setattr(api.catalog, "wait_for_startup", waiting)
    assert not api._start_catalog()
    assert entered.wait(1)
    assert not indexed.is_set()
    api.report_first_library_load()
    assert indexed.wait(1)

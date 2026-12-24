# SPDX-License-Identifier: GPL-3.0-or-later
"""Updates found in the game catalog (change find-updates-from-catalog)."""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest

from catalog_server.store import CATALOG_SCHEMA
from core import catalog_updates, database, desktop_notify, game_lookup
from core.api import Api
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)
from core.catalog import CatalogClient
from core.catalog_updates import compare_library, is_newer, usable_entry
from core.update_frequency import frequency_settings, parse_frequency

DAY = "2026-12-{:02}T12:00:00Z"
F95 = "https://f95zone.to/threads/{}/"
LC = "https://lewdcorner.com/threads/{}/"


def _ts(day: int) -> int:
    return int(datetime(2026, 12, day, 12, tzinfo=UTC).timestamp())


class Catalog:
    def __init__(self) -> None:
        self.path = Path(database.DB_PATH).parent / "catalog.db"
        with closing(sqlite3.connect(self.path)) as conn, conn:
            _ = conn.executescript(CATALOG_SCHEMA)
            _ = conn.execute(
                "INSERT INTO meta (key, value) VALUES ('built_at', '2026-12-24')"
            )

    def run(self, sql: str, *values: object) -> None:
        with closing(sqlite3.connect(self.path)) as conn, conn:
            _ = conn.execute(sql, values)

    def thread(
        self,
        thread_id: int,
        version: str | None,
        day: int | None = 20,
        *,
        site: str = "f95",
        origin: str | None = None,
        removed: str | None = None,
    ) -> None:
        self.run(
            f"INSERT OR REPLACE INTO {site}_threads (thread_id, title, version, ts, "
            + "url, first_seen, last_seen, origin, removed_at) "
            + "VALUES (?, 'T', ?, ?, 'u', '', '', ?, ?)",
            thread_id,
            version,
            None if day is None else _ts(day),
            origin,
            removed,
        )


@pytest.fixture
def catalog() -> Catalog:
    database.init_db()
    database.update_setting("onboarding", "done")
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    return Catalog()


def _game(
    title: str = "Alpha",
    thread: int | None = 1,
    known: str = "0.7",
    day: int | None = 10,
    *,
    installed: str = "0.7",
    lc: int | None = None,
    **fields: object,
) -> int:
    game_id = database.add_game(
        title,
        f"/games/{title}/game.sh" if installed else "",
        F95.format(thread) if thread else "",
        lc_url=LC.format(lc) if lc else "",
        version=installed,
    )
    assert game_id is not None
    if known:
        site, number = ("f95", thread) if thread else ("lc", lc)
        url = (F95 if thread else LC).format(number)
        at = DAY.format(day) if day else ""
        assert database.store_thread_update(game_id, site, url, (known, at))
    if fields:
        _ = database.update_game(game_id, fields)
    return game_id


def _row(game_id: int) -> dict[str, object]:
    row = database.get_game(game_id)
    assert row is not None
    return row


def _latest(game_id: int) -> object:
    return _row(game_id)["latest_version"]


# --- the rule (D2) ----------------------------------------------------------


@pytest.mark.parametrize(
    ("version", "at", "known", "known_at", "expected"),
    [
        # No stored version.
        ("0.8", "", "", "", True),
        ("0.8", DAY.format(3), None, None, True),
        ("0.8", DAY.format(3), "Unknown", DAY.format(6), True),
        # The same version, also in another spelling, with a later date.
        ("0.8", DAY.format(9), "0.8", DAY.format(6), False),
        ("v0.8 Final", DAY.format(9), "0.8", DAY.format(6), False),
        # A lower version, also with a later date.
        ("0.7", DAY.format(9), "0.8", DAY.format(6), False),
        # Both dates known: the later one.
        ("0.8", DAY.format(9), "0.7", DAY.format(6), True),
        ("0.8", DAY.format(6), "0.7", DAY.format(6), False),
        # The spelling case of the design.
        ("v0.752 Fixed", DAY.format(3), "0.752", DAY.format(6), False),
        # The developer corrected 1.0 to 0.10.
        ("1.0", DAY.format(3), "0.10", DAY.format(6), False),
        # No order between the two.
        ("Ch.5", DAY.format(10), "Ch.4", DAY.format(1), True),
        ("Ch.5", DAY.format(1), "Ch.4", DAY.format(10), False),
        # A missing date: only a higher number.
        ("0.6", DAY.format(3), "0.5", "", True),
        ("0.6", "", "0.5", DAY.format(3), True),
        ("0.6", "", "0.5", None, True),
        ("Ch.5", DAY.format(3), "Ch.4", "", False),
        ("Ch.5", "", "Ch.4", DAY.format(3), False),
    ],
)
def test_which_version_is_newer(version, at, known, known_at, expected):
    assert is_newer(version, at, known, known_at) is expected


# --- the entries (1.1) ------------------------------------------------------


@pytest.mark.parametrize("site", ["f95", "lc"])
def test_usable_entries(catalog: Catalog, site: str):
    read = (
        game_lookup.f95_thread_entries
        if site == "f95"
        else game_lookup.lc_thread_entries
    )
    catalog.thread(1, "0.8", site=site)
    catalog.thread(2, "0.8", site=site, origin="import")
    catalog.thread(3, "0.8", site=site, removed="2026-12-20")
    catalog.thread(4, "", site=site)
    catalog.thread(5, None, site=site)
    catalog.thread(6, "Unknown", site=site)
    entries = read(["1", "2", "3", "4", "5", "6"])
    assert {key for key, entry in entries.items() if usable_entry(entry)} == {"1"}
    assert entries["2"]["origin"] == "import"
    assert not usable_entry({})


def test_a_catalog_without_the_origin_column(catalog: Catalog):
    catalog.thread(1, "0.8")
    catalog.run("ALTER TABLE f95_threads DROP COLUMN origin")
    entry = game_lookup.f95_thread_entries(["1"])["1"]
    assert entry["origin"] is None
    assert usable_entry(entry)


def test_the_page_and_the_extension_do_not_get_the_f95_origin(catalog: Catalog):
    catalog.thread(1, "0.8", origin="import")
    catalog.thread(2, "0.8", site="lc")
    f95 = game_lookup.f95_thread_entries(["1"])["1"]
    lc = game_lookup.lc_thread_entries(["2"])["2"]
    assert "origin" not in game_lookup.combined_thread_entry(f95, {})
    # The LC origin was in the entry before, and F95's does not replace it.
    assert game_lookup.combined_thread_entry(f95, lc)["origin"] is None
    entry = Api().lookup_lc_partner(F95.format(1))["catalog_entry"]
    assert isinstance(entry, dict)
    assert entry["version"] == "0.8"
    assert "origin" not in entry


# --- the store (1.3) --------------------------------------------------------


def test_a_version_stored_in_between_is_kept(catalog: Catalog, monkeypatch):
    game_id = _game()
    catalog.thread(1, "0.8", 20)
    real = database.store_thread_update

    def later_check_first(*args, **kwargs):
        monkeypatch.setattr(database, "store_thread_update", real)
        assert real(game_id, "f95", F95.format(1), ("0.9", DAY.format(21)))
        return real(*args, **kwargs)

    monkeypatch.setattr(database, "store_thread_update", later_check_first)
    found = compare_library()
    assert (found.results, found.new_updates) == ([], [])
    assert _latest(game_id) == "0.9"
    assert _row(game_id)["f95_latest_at"] == DAY.format(21)


def test_the_winner_of_both_sites(catalog: Catalog):
    game_id = _game(lc=2)
    catalog.thread(1, "0.8", 20)
    catalog.thread(2, "0.9", 21, site="lc")
    assert compare_library().new_updates == ["Alpha"]
    row = _row(game_id)
    assert (row["latest_version"], row["latest_site"]) == ("0.9", "lc")
    assert (row["f95_latest_version"], row["lc_latest_version"]) == ("0.8", "0.9")
    assert (row["f95_latest_at"], row["lc_latest_at"]) == (
        DAY.format(20),
        DAY.format(21),
    )
    # The other site catches up: the same version is no news.
    catalog.thread(1, "0.9", 22)
    found = compare_library()
    assert (len(found.results), found.new_updates) == (1, [])
    assert _row(game_id)["latest_site"] == "both"


@pytest.mark.parametrize("site", ["f95", "lc"])
def test_only_the_versions_change(catalog: Catalog, site: str):
    game_id = _game(thread=1 if site == "f95" else None, lc=1 if site == "lc" else None)
    catalog.run(
        f"INSERT INTO {site}_prefix_names (id, name) VALUES (1, 'Completed'), (2, 'Abandoned')"
    )
    catalog.thread(1, "0.8", site=site)
    catalog.run(f"UPDATE {site}_threads SET prefixes = '[1, 2]'")
    database.record_update_checks({game_id: "checked"})
    before = _row(game_id)
    assert len(compare_library().results) == 1
    after = _row(game_id)
    assert {key for key in after if after[key] != before[key]} == {
        "latest_version",
        f"{site}_latest_version",
        f"{site}_latest_at",
    }


def test_a_version_from_an_older_wlib_is_a_known_one(catalog: Catalog):
    game_id = _game(known="", lc=2)
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute("UPDATE games SET latest_version = '0.9', latest_site = ''")
    catalog.thread(1, "0.8")
    catalog.thread(2, "0.8", site="lc")
    assert compare_library().results == []
    assert _latest(game_id) == "0.9"
    catalog.thread(1, "1.0")
    assert compare_library().new_updates == ["Alpha"]
    assert _latest(game_id) == "1.0"


# --- which games (2.1) ------------------------------------------------------


def test_the_result_row_has_the_shape_of_a_check(catalog: Catalog):
    game_id = _game()
    catalog.thread(1, "0.8")
    assert compare_library().results == [
        {
            "id": game_id,
            "title": "Alpha",
            "current_version": "0.7",
            "latest_version": "0.8",
            "latest_site": "f95",
            "has_update": True,
            "skipped": False,
            "archived": False,
            "checks_off": False,
            "error": "",
        }
    ]
    assert compare_library().results == []


@pytest.mark.parametrize(
    "left_out",
    [
        "archived",
        "checks off",
        "site off in settings",
        "site off for the game",
        "lc thread not active",
        "imported",
        "removed",
        "catalog off",
        "no catalog",
        "broken catalog",
    ],
)
def test_what_is_left_out(catalog: Catalog, left_out: str):
    if left_out == "lc thread not active":
        game_id = _game(thread=None, lc=1)
        _ = database.update_game(game_id, {"lc_mode": "off"})
        catalog.thread(1, "0.8", site="lc")
    else:
        game_id = _game()
        catalog.thread(
            1,
            "0.8",
            origin="import" if left_out == "imported" else None,
            removed="2026-12-20" if left_out == "removed" else None,
        )
    match left_out:
        case "archived":
            _ = database.update_game(game_id, {"play_status": "Archived"})
            assert database.is_archived(_row(game_id))
        case "checks off":
            _ = database.update_game(game_id, {"update_checks_off": 1})
        case "site off in settings":
            assert Api().save_settings({"sources_off": ["f95"]})["success"]
            # A thread picks the latest version again without F95.
            _until(lambda: _latest(game_id) == "")
        case "site off for the game":
            _ = database.update_game(game_id, {"ignored_sources": ["f95:1"]})
        case "catalog off":
            database.update_setting("catalog_enabled", "0")
        case "no catalog":
            catalog.path.unlink()
        case "broken catalog":
            _ = catalog.path.write_bytes(b"not a database" * 100)
        case _:
            pass
    before = _row(game_id)
    found = compare_library()
    assert (found.results, found.new_updates) == ([], [])
    assert _row(game_id) == before


def test_skipped_and_not_installed_games_are_stored_but_no_news(catalog: Catalog):
    skipped = _game("Skipped", 1, skipped_version="0.8")
    wishlist = _game("Wishlist", 2, installed="")
    _ = _game("Alpha", 3)
    for thread in (1, 2, 3):
        catalog.thread(thread, "0.8")
    assert compare_library().new_updates == ["Alpha"]
    assert (_latest(skipped), _latest(wishlist)) == ("0.8", "0.8")


def test_a_game_that_tracks_only_lewdcorner(catalog: Catalog):
    game_id = _game(lc=2)
    assert database.store_thread_update(
        game_id, "lc", LC.format(2), ("0.7", DAY.format(10))
    )
    _ = database.update_game(
        game_id,
        {"tracking_policy": {"version": {"mode": "preferred", "sources": ["lc"]}}},
    )
    from core.sources.tracking import effective_game

    catalog.thread(1, "0.8")
    catalog.thread(2, "0.7", site="lc")
    assert compare_library().new_updates == []
    assert (effective_game(game_id) or {})["latest_version"] == "0.7"
    catalog.thread(2, "0.8", site="lc")
    assert compare_library().new_updates == ["Alpha"]
    assert (effective_game(game_id) or {})["latest_version"] == "0.8"


def test_no_request_is_sent(catalog: Catalog, monkeypatch):
    import socket

    def refuse(*_args, **_kwargs):
        raise AssertionError("a request was sent")

    _ = _game(lc=2)
    catalog.thread(1, "0.8")
    catalog.thread(2, "0.9", site="lc")
    database.update_setting("local_only", "true")
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr("core.extension_bridge.fetch", refuse)
    assert compare_library().new_updates == ["Alpha"]


def test_a_write_that_fails_keeps_what_was_found_before(catalog: Catalog, monkeypatch):
    first, second = _game("Alpha", 1), _game("Beta", 2)
    catalog.thread(1, "0.8")
    catalog.thread(2, "0.8")
    real = database.store_thread_update

    def store(game_id, *args, **kwargs):
        if game_id == second:
            raise sqlite3.OperationalError("database is locked")
        return real(game_id, *args, **kwargs)

    monkeypatch.setattr(database, "store_thread_update", store)
    assert compare_library().new_updates == ["Alpha"]
    monkeypatch.setattr(database, "store_thread_update", real)
    assert (_latest(first), _latest(second)) == ("0.8", "0.7")
    assert compare_library().new_updates == ["Beta"]


# --- in the app (2.2 to 2.4, 3.2) -------------------------------------------


class App:
    """A real `Api` whose notifications and library refreshes are recorded."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.sent: list[tuple[str, str]] = []
        self.refreshes = 0
        monkeypatch.setattr(
            CatalogClient, "installed_sha256", lambda self: "installed-catalog"
        )
        monkeypatch.setattr(
            desktop_notify,
            "send_notification",
            lambda title, body, route="/updates": self.sent.append((title, body)),
        )
        self.api = Api()
        monkeypatch.setattr(
            self.api.discover_index, "ensure", lambda *_args, **_kwargs: False
        )
        monkeypatch.setattr(self.api, "_start_lc_plus_detection", lambda *_args: None)
        monkeypatch.setattr(self.api, "_refresh_synced_library", self._refresh)
        self.monkeypatch = monkeypatch

    def _refresh(self) -> None:
        self.refreshes += 1

    def install(self) -> None:
        """What the catalog thread does after an install and once per start."""
        self.api._on_catalog_installed()

    def answers(
        self, version: str, during: Callable[[], object] = lambda: None
    ) -> None:
        def check(urls, callback):
            for number, url in enumerate(urls):
                if number == 0:
                    _ = during()
                if callback(url, {"success": bool(version), "version": version}) is (
                    False
                ):
                    break
            return {}

        self.monkeypatch.setattr(self.api.scraper, "check_versions", check)

    def check(self, **options: bool) -> None:
        answer = self.api.check_all_updates(automatic=True, **options)
        assert answer["success"] is True, answer
        self.wait()

    def wait(self) -> None:
        _until(lambda: not self.api.get_update_status()["running"])
        # A comparison that waited runs after that.
        time.sleep(0.02)
        with self.api._catalog_compare_lock:
            pass


def _until(done: Callable[[], object]) -> None:
    deadline = time.monotonic() + 10
    while not done():
        assert time.monotonic() < deadline
        time.sleep(0.005)


@pytest.fixture
def app(catalog: Catalog, monkeypatch) -> App:
    return App(monkeypatch)


def test_one_find(app: App, catalog: Catalog):
    game_id = _game()
    app.install()
    assert (app.sent, app.refreshes) == ([], 0)
    catalog.thread(1, "0.8")
    app.api._window_focused = True
    app.install()
    assert _latest(game_id) == "0.8"
    assert app.sent == [("1 game update", "Alpha")]
    assert app.refreshes == 1
    # The same catalog again, also after a restart.
    app.install()
    App(app.monkeypatch).install()
    assert len(app.sent) == 1


@pytest.mark.parametrize("frequency", ["weekly", "off"])
def test_a_start_under_local_only(
    catalog: Catalog, monkeypatch: pytest.MonkeyPatch, frequency: str
):
    database.update_setting("local_only", "true")
    database.update_settings(frequency_settings(parse_frequency(frequency) or "off"))
    game_id = _game()
    catalog.thread(1, "0.8")
    started: list[bool] = []
    monkeypatch.setattr(
        CatalogClient, "start_background", lambda *_a, **_k: started.append(True)
    )
    app = App(monkeypatch)
    app.api._catalog_start_ready.set()
    for thread in threading.enumerate():
        if thread.name == "wlib-catalog-compare":
            thread.join(10)
    found = frequency == "weekly"
    assert _latest(game_id) == ("0.8" if found else "0.7")
    assert app.sent == ([("1 game update", "Alpha")] if found else [])
    # No look for a new catalog.
    assert started == []


def test_several_finds_are_one_notification(app: App, catalog: Catalog):
    for number, title in enumerate(("Alpha", "Beta", "Gamma"), 1):
        _ = _game(title, number)
        catalog.thread(number, "0.8")
    app.install()
    assert app.sent == [("3 game updates", "Alpha, Beta and 1 more")]


def test_notifications_off_and_a_wishlist_game(app: App, catalog: Catalog):
    wishlist = _game("Wishlist", 1, installed="")
    catalog.thread(1, "0.8")
    app.install()
    assert (_latest(wishlist), app.sent, app.refreshes) == ("0.8", [], 1)
    database.update_setting("update_notifications", "off")
    game_id = _game("Alpha", 2)
    catalog.thread(2, "0.8")
    app.install()
    assert (_latest(game_id), app.sent, app.refreshes) == ("0.8", [], 2)


@pytest.mark.parametrize("frequency", ["start", "daily", "weekly", "monthly"])
def test_every_choice_compares(app: App, catalog: Catalog, frequency: str):
    assert app.api.set_auto_check_setting(frequency)["success"]
    game_id = _game()
    catalog.thread(1, "0.8")
    app.install()
    assert _latest(game_id) == "0.8"


def test_off_does_not_compare(app: App, catalog: Catalog):
    assert app.api.set_auto_check_setting("off")["success"]
    game_id = _game()
    catalog.thread(1, "0.8")
    app.install()
    assert (_latest(game_id), app.sent, app.refreshes) == ("0.7", [], 0)


@pytest.mark.parametrize("spelling", ["0.8", "v0.8", "0.8 Final"])
def test_a_full_check_does_not_announce_it_again(
    app: App, catalog: Catalog, spelling: str
):
    _ = _game()
    catalog.thread(1, "0.8")
    app.install()
    app.answers(spelling)
    app.check()
    assert app.sent == [("1 game update", "Alpha")]
    app.answers("0.9")
    app.check()
    assert len(app.sent) == 2


def test_a_problem_never_reaches_the_catalog_thread(app: App, monkeypatch):
    def fail():
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(catalog_updates, "compare_library", fail)
    app.install()
    assert app.sent == []


@pytest.mark.parametrize("end", ["finished", "failed", "cancelled"])
def test_a_catalog_that_comes_during_a_check(app: App, catalog: Catalog, end: str):
    alpha = _game("Alpha", 1)
    beta = _game("Beta", 2, known="0.7", update_checks_off=0)
    catalog.thread(1, "0.8")
    catalog.thread(2, "0.8")
    during: list[object] = []

    def install() -> None:
        app.install()
        # It waits for the check.
        during.extend([_latest(alpha), _latest(beta), list(app.sent)])
        if end == "cancelled":
            _ = app.api.cancel_update_check()

    app.answers("" if end == "failed" else "0.8", install)
    app.check()
    assert during == ["0.7", "0.7", []]
    assert app.api.get_update_status()["outcome"] == (
        "completed" if end == "finished" else end
    )
    _until(lambda: app.sent)
    assert (_latest(alpha), _latest(beta)) == ("0.8", "0.8")
    # Whoever found them, one notification names both.
    assert app.sent == [("2 game updates", "Alpha, Beta")]


def test_a_check_that_starts_during_a_comparison(app: App, catalog: Catalog):
    _ = _game()
    catalog.thread(1, "0.8")
    app.answers("0.8")
    reading, go_on = threading.Event(), threading.Event()
    real = database.get_all_games

    def slow_compare():
        reading.set()
        assert go_on.wait(10)
        return compare_library()

    app.monkeypatch.setattr(catalog_updates, "compare_library", slow_compare)
    comparison = threading.Thread(target=app.install)
    comparison.start()
    assert reading.wait(10)
    # The check reads the games before the comparison stores the version.
    assert app.api.check_all_updates(automatic=True)["success"] is True
    assert real()[0]["latest_version"] == "0.7"
    go_on.set()
    comparison.join(10)
    app.wait()
    assert app.sent == [("1 game update", "Alpha")]


def test_a_comparison_is_no_check(app: App, catalog: Catalog):
    game_id = _game()
    app.answers("0.7")
    app.check()
    keys = ("last_update_check", "last_update_check_try", "last_update_check_failures")
    times = [database.get_setting(key) for key in keys]
    checked = _row(game_id)["update_checked_at"]
    assert all(times) and checked
    # A later catalog than the time of that check.
    catalog.thread(1, "0.8", None)
    app.install()
    assert _latest(game_id) == "0.8"
    assert [database.get_setting(key) for key in keys] == times
    assert _row(game_id)["update_checked_at"] == checked


@pytest.mark.parametrize("chosen", ["start", "daily", "weekly", "monthly", "catalog"])
def test_from_off_it_compares_at_once(app: App, catalog: Catalog, chosen: str):
    assert app.api.set_auto_check_setting("off")["success"]
    game_id = _game()
    catalog.thread(1, "0.8")
    assert app.api.set_auto_check_setting(chosen)["success"]
    _until(lambda: _latest(game_id) == "0.8")
    _until(lambda: app.sent)
    assert app.sent == [("1 game update", "Alpha")]


def test_other_changes_of_the_setting_do_not_compare(app: App, monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(app.api, "_compare_with_catalog", lambda: calls.append(1))
    for chosen in ("catalog", "weekly", "catalog", "off", "off"):
        assert app.api.set_auto_check_setting(chosen)["success"]
    time.sleep(0.05)
    assert calls == []


def test_the_setting_says_whether_the_catalog_is_on(app: App):
    assert app.api.set_auto_check_setting("catalog")["success"]
    assert app.api.get_auto_check_setting() == {
        "frequency": "catalog",
        "last_check": "",
        "catalog_enabled": True,
    }
    assert database.get_setting("auto_update_check") == "off"
    # The choice can come from another computer.
    database.update_setting("catalog_enabled", "0")
    assert app.api.set_auto_check_setting("catalog")["success"]
    setting = app.api.get_auto_check_setting()
    assert (setting["frequency"], setting["catalog_enabled"]) == ("catalog", False)

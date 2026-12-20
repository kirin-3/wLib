# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for registry-backed VersionCheckers and LatestSite validation (Tasks 5.1 & 5.2)."""

import json
import sqlite3
import time
from typing import cast

from catalog_server.store import CATALOG_SCHEMA
from core import database, game_lookup, lewdcorner, lewdcorner_plus
from core.api import Api
from core.catalog import CatalogClient
from core.catalog_format import META_BUILT_AT
from core.library_backup import (
    BACKUP_FORMAT,
    BACKUP_FORMAT_VERSION,
    SECTION_METADATA,
    apply_library_backup,
)
from core.sources.base import Capability, CheckOptions, CheckServices
from core.sources.checkers import (
    F95VersionChecker,
    LcVersionChecker,
    RyuugamesVersionChecker,
)
from core.sources.registry import PROVIDER_IDS, all_providers, version_checkers


def _sample_games():
    return [
        {
            "id": 1,
            "title": "F95 Only",
            "f95_url": "https://f95zone.to/threads/100/",
            "lc_url": "",
            "lc_mode": "",
            "links": [],
        },
        {
            "id": 2,
            "title": "LC Only",
            "f95_url": "",
            "lc_url": "https://lewdcorner.com/threads/200/",
            "lc_mode": "",
            "links": [],
        },
        {
            "id": 3,
            "title": "Dual F95 + LC",
            "f95_url": "https://f95zone.to/threads/300/",
            "lc_url": "https://lewdcorner.com/threads/301/",
            "lc_mode": "",
            "links": [],
        },
        {
            "id": 4,
            "title": "Ryuu Only",
            "f95_url": "",
            "lc_url": "",
            "lc_mode": "",
            "links": [
                {
                    "source": "ryuugames",
                    "id": "55",
                    "url": "https://www.ryuugames.com/?p=55",
                    "origin": "user",
                }
            ],
        },
        {
            "id": 5,
            "title": "F95 + Ryuu",
            "f95_url": "https://f95zone.to/threads/500/",
            "lc_url": "",
            "lc_mode": "",
            "links": [
                {
                    "source": "ryuugames",
                    "id": "56",
                    "url": "https://www.ryuugames.com/?p=56",
                    "origin": "user",
                }
            ],
        },
        {
            "id": 6,
            "title": "LC Forced On + Ryuu",
            "f95_url": "",
            "lc_url": "https://lewdcorner.com/threads/600/",
            "lc_mode": "on",
            "links": [
                {
                    "source": "ryuugames",
                    "id": "57",
                    "url": "https://www.ryuugames.com/?p=57",
                    "origin": "user",
                }
            ],
        },
        {
            "id": 7,
            "title": "Local Only",
            "f95_url": "",
            "lc_url": "",
            "lc_mode": "",
            "links": [],
        },
    ]


def _services() -> CheckServices:
    api = Api()
    return CheckServices(scraper=api.scraper, pages=api._f95_pages())  # pyright: ignore[reportPrivateUsage]


def test_registry_version_checkers_order_matches_version_providers():
    checkers = version_checkers(_services())
    assert [checker.site for checker in checkers] == [
        "lc",
        "f95",
        "ryuugames",
        "vndb",
        "steam",
    ]
    check_sites = {
        provider.id
        for provider in all_providers()
        if provider.capabilities
        & {Capability.VERSION, Capability.DEV_STATUS, Capability.LIVE_VALUES}
        and hasattr(provider, "make_checker")
    }
    assert {checker.site for checker in checkers} == check_sites


def test_lc_checker_select():
    checker = LcVersionChecker()
    games = _sample_games()
    # Discovery does not affect a game's own LC thread.
    off_ids = [g["id"] for g in checker.select(games, lc_enabled=False)]
    assert off_ids == [2, 3, 6]
    on_ids = [g["id"] for g in checker.select(games, lc_enabled=True)]
    assert on_ids == [2, 3, 6]
    assert checker.select(games, lc_enabled=True, refresh_info=True) == []


def test_f95_checker_select():
    services = _services()
    checker = F95VersionChecker(services.scraper, services.pages)
    games = _sample_games()
    ids = [g["id"] for g in checker.select(games, lc_enabled=False)]
    assert ids == [1, 3, 5]
    # refresh_info still selects F95 games.
    assert [g["id"] for g in checker.select(games, refresh_info=True)] == [1, 3, 5]


def test_ryuugames_checker_select():
    checker = RyuugamesVersionChecker()
    games = _sample_games()
    # Only games without a thread in use; read live, so the catalog does not matter.
    for catalog in (True, False):
        assert [
            g["id"]
            for g in checker.select(games, lc_enabled=False, catalog_enabled=catalog)
        ] == [4]
    assert (
        checker.select(games, lc_enabled=False, catalog_enabled=True, refresh_info=True)
        == []
    )
    # A game whose LC thread is turned off is checked; a turned-off link is not.
    lc_off = {**games[5], "lc_mode": "off"}
    turned_off = {**games[3], "ignored_sources": '["ryuugames:55"]'}
    assert [g["id"] for g in checker.select([lc_off, turned_off])] == [6]


class _Progress:
    def __init__(self) -> None:
        self.results: list[dict[str, object]] = []
        self.checked = 0

    def is_cancelled(self) -> bool:
        return False

    def set_current(self, title: str) -> None:
        _ = title

    def increment_checked(self) -> None:
        self.checked += 1

    def append_result(self, result: dict[str, object]) -> None:
        self.results.append(result)

    def finish_game(self, result: dict[str, object], next_title: str) -> None:
        _ = (result, next_title)


class _Sink:
    def __init__(self) -> None:
        self.progress = _Progress()
        self.versions: dict[int, tuple[str, str]] = {}

    def record_version(
        self, game_id: int, site: str, external_id: str, version: str, *, at: str = ""
    ) -> None:
        assert site == "ryuugames"
        _ = external_id
        self.versions[game_id] = (version, at)

    def record_values(self, *_args: object) -> None:
        pass

    def record_status(self, *_args: object, **_kwargs: object) -> None:
        pass

    def report_error(self, *_args: object) -> None:
        pass

    def report_source_failure(self, *_args: object, **_kwargs: object) -> None:
        pass

    def report_source_success(self, *_args: object, **_kwargs: object) -> None:
        pass


def _ryuu_games(count: int) -> list[dict[str, object]]:
    database.init_db()
    games: list[dict[str, object]] = []
    for number in range(1, count + 1):
        game_id = database.add_game(f"Ryuu {number}", "")
        assert game_id is not None
        url = f"https://www.ryuugames.com/?p={number}"
        database.replace_game_links(game_id, "user", [{"url": url}])
        games.append(
            {
                "id": game_id,
                "title": f"Ryuu {number}",
                "links": [
                    {
                        "source": "ryuugames",
                        "id": str(number),
                        "url": url,
                        "origin": "user",
                    }
                ],
            }
        )
    return games


def _options(catalog: bool) -> CheckOptions:
    return CheckOptions(
        game_ids=None,
        lc_enabled=False,
        catalog_enabled=catalog,
        refresh_info=False,
        automatic=False,
    )


def test_ryuugames_live_check_reads_100_posts_per_request(monkeypatch):
    from core import ryuugames

    asked: list[list[str]] = []

    def urlopen(request, timeout: float = 0):  # noqa: ANN001
        import io
        from email.message import Message
        from urllib.parse import parse_qs, urlsplit

        ids = parse_qs(urlsplit(request.full_url).query)["include"][0].split(",")
        asked.append(ids)
        body = json.dumps(
            [
                {
                    "id": int(i),
                    "title": {"rendered": f"Game (V1.{i})"},
                    "modified_gmt": "2026-11-01T10:00:00",
                }
                for i in ids
                if i != "7"  # A missing post keeps its stored version.
            ]
        ).encode()
        answer = io.BytesIO(body)
        answer.headers = Message()  # type: ignore[attr-defined]
        answer.headers["Content-Type"] = "application/json"  # type: ignore[attr-defined]
        return answer

    monkeypatch.setattr(ryuugames, "urlopen", urlopen)
    games = _ryuu_games(250)
    sink = _Sink()
    _ = RyuugamesVersionChecker().run(games, sink, _options(catalog=False))
    assert [len(ids) for ids in asked] == [100, 100, 50]
    assert sink.versions[cast(int, games[0]["id"])] == ("V1.1", "2026-11-01T10:00:00Z")
    assert cast(int, games[6]["id"]) not in sink.versions
    assert len(sink.versions) == 249 and sink.progress.checked == 250
    assert all(not result["error"] for result in sink.progress.results)


def test_ryuugames_failed_read_falls_back_to_the_catalog_only_when_on(monkeypatch):
    games = _ryuu_games(2)
    monkeypatch.setattr(
        game_lookup,
        "resolve_page",
        lambda url: {
            "catalog_entry": {"version": "V9.0" if url.endswith("=1") else ""}
        },
    )
    on = _Sink()
    _ = RyuugamesVersionChecker().run(games, on, _options(catalog=True))
    assert [version for version, _at in on.versions.values()] == ["V9.0"]
    off = _Sink()
    _ = RyuugamesVersionChecker().run(games, off, _options(catalog=False))
    assert off.versions == {} and off.progress.results == []


def test_ryuugames_check_skips_a_game_that_now_uses_a_thread(monkeypatch):
    games = _ryuu_games(1)
    database.update_game(
        cast(int, games[0]["id"]), {"f95_url": "https://f95zone.to/threads/9/"}
    )
    monkeypatch.setattr(
        game_lookup, "resolve_page", lambda url: {"catalog_entry": {"version": "V2"}}
    )
    sink = _Sink()
    _ = RyuugamesVersionChecker().run(games, sink, _options(catalog=True))
    assert sink.versions == {}


def test_ryuugames_update_check_sets_latest_site_and_source_state(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    database.init_db()
    database.update_setting("onboarding", "done")
    database.update_setting("sources_resolved_once", "1")
    monkeypatch.setattr(
        CatalogClient, "start_background", lambda self, force=False: True
    )
    monkeypatch.setattr(CatalogClient, "installed_sha256", lambda self: "sha-1")
    monkeypatch.setattr(lewdcorner_plus, "start", lambda _trigger, **_kwargs: None)

    catalog_path = tmp_path / "catalog.db"
    conn = sqlite3.connect(catalog_path)
    conn.executescript(CATALOG_SCHEMA)
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?)",
        (META_BUILT_AT, "2026-11-20T12:00:00Z"),
    )
    conn.execute(
        """
        INSERT INTO ryuu_posts
            (post_id, title, raw_title, developer, version, cover_url, url, first_seen, last_seen)
        VALUES (55, 'Ryuu Title', 'Ryuu Title', 'Ryuu Dev', '2.0',
                'https://ryuu/cover55.jpg', 'https://www.ryuugames.com/?p=55', '', '')
        """
    )
    conn.commit()
    conn.close()

    game_id = database.add_game("Ryuu Game", "/games/ryuu.exe", version="1.0")
    assert game_id is not None
    database.replace_game_links(
        game_id, "user", [{"url": "https://www.ryuugames.com/?p=55"}]
    )

    api = Api()
    started = api.check_all_updates([game_id])
    assert started["success"] is True

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        status = api.get_update_status()
        if not status.get("running"):
            break
        time.sleep(0.02)

    status = api.get_update_status()
    assert status["outcome"] == "completed"
    results = status["results"]
    assert len(results) == 1
    assert results[0]["latest_version"] == "2.0"
    assert results[0]["latest_site"] == "ryuugames"
    assert results[0]["has_update"] is True

    game = database.get_game(game_id)
    assert game is not None
    assert game["latest_version"] == "2.0"
    assert game["latest_site"] == "ryuugames"

    states = database.get_game_source_states([game_id]).get(game_id, {})
    assert "ryuugames" in states
    assert states["ryuugames"]["latest_version"] == "2.0"
    assert states["ryuugames"]["latest_at"]


def test_latest_site_validation_and_unknown_backup_value(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path))
    database.init_db()

    for valid in ("", "both", "f95", "lc", "dlsite", "vndb", "ryuugames"):
        assert lewdcorner.normalize_latest_site(valid) == valid
    # Sites wLib 1.1.0 does not know never become the latest site.
    for unknown in sorted(PROVIDER_IDS - {"f95", "lc", "dlsite", "vndb", "ryuugames"}):
        assert lewdcorner.normalize_latest_site(unknown) == ""
    assert lewdcorner.normalize_latest_site("RYUUGAMES") == "ryuugames"
    assert lewdcorner.normalize_latest_site("unknown_site") == ""
    assert lewdcorner.normalize_latest_site(None) == ""

    backup = {
        "format": BACKUP_FORMAT,
        "format_version": BACKUP_FORMAT_VERSION,
        "selected_sections": [SECTION_METADATA],
        "games": [
            {
                "metadata": {
                    "title": "From Old Future Backup",
                    "latest_version": "1.2",
                    "latest_site": "bogus_site",
                }
            },
            {
                "metadata": {
                    "title": "From Ryuu Backup",
                    "latest_version": "2.0",
                    "latest_site": "ryuugames",
                }
            },
        ],
    }
    _ = apply_library_backup(backup, {"mode": "merge", "sections": [SECTION_METADATA]})
    by_title = {g["title"]: g for g in database.get_all_games()}
    assert by_title["From Old Future Backup"]["latest_site"] == ""
    assert by_title["From Ryuu Backup"]["latest_site"] == "ryuugames"


# --- Live VNDB reads (vndb-steam-providers, task 4.3) ---


class _LiveSink:
    def __init__(self) -> None:
        self.progress = _Progress()
        self.values: dict[tuple[int, str], dict[str, object]] = {}
        self.statuses: dict[tuple[int, str], str] = {}

    def record_version(self, *_args: object, **_kwargs: object) -> None:
        raise AssertionError("live checkers never record a version")

    def record_values(
        self, game_id: int, site: str, external_id: str, values: object
    ) -> None:
        self.values[(game_id, f"{site}:{external_id}")] = dict(
            cast(dict[str, object], values)
        )

    def record_status(
        self, game_id: int, site: str, external_id: str, status: str, *, at: str = ""
    ) -> None:
        _ = at
        self.statuses[(game_id, f"{site}:{external_id}")] = status

    def report_error(self, *_args: object) -> None:
        raise AssertionError("live checkers report no errors")

    def report_source_failure(self, *_args: object, **_kwargs: object) -> None:
        pass

    def report_source_success(self, *_args: object, **_kwargs: object) -> None:
        pass


def _vndb_game(title: str, vn_id: str, **columns: object) -> dict[str, object]:
    database.init_db()
    game_id = database.add_game(title, "/games/vn.exe")
    assert game_id is not None
    url = f"https://vndb.org/{vn_id}"
    database.replace_game_links(game_id, "user", [{"url": url}])
    if columns:
        database.update_game(game_id, dict(columns))
    game = database.get_game(game_id)
    assert game is not None
    game["links"] = database.get_game_links(game_id)
    return game


def _fake_vndb(monkeypatch, status: int = 0) -> list[list[str]]:
    from core import vndb

    asked: list[list[str]] = []

    def read_vns(ids, *, cancelled=None):  # noqa: ANN001
        _ = cancelled
        asked.append(list(ids))
        return vndb.VnReads(
            found={
                vid: vndb.parse_vn(
                    {
                        "id": vid,
                        "title": f"Novel {vid}",
                        "developers": [{"name": "Studio"}],
                        "rating": 80,
                        "votecount": 400,
                        "devstatus": status,
                    }
                )
                for vid in ids
            }
        )

    monkeypatch.setattr(vndb, "read_vns", read_vns)
    return asked


def _vndb_checker():
    from core.sources.checkers import VndbChecker

    return VndbChecker()


def test_vndb_checker_reads_values_and_status_with_the_catalog_off(monkeypatch):
    asked = _fake_vndb(monkeypatch, status=2)
    game = _vndb_game("VNDB Only", "v17")
    database.update_setting("catalog_enabled", "0")
    checker = _vndb_checker()
    selected = checker.select([game], catalog_enabled=False)
    sink = _LiveSink()
    result = checker.run(selected, sink, _options(catalog=False))
    assert asked == [["v17"]]
    values = sink.values[(game["id"], "vndb:v17")]
    assert values["title"] == "Novel v17" and values["developer"] == "Studio"
    assert values["rating"] == "4.0/5 (400 reviews)"
    assert sink.statuses == {(game["id"], "vndb:v17"): "abandoned"}
    # No rows in the Updates list and no progress count of its own.
    assert sink.progress.results == [] and sink.progress.checked == 0
    assert result.game_results == {game["id"]: "v17"}
    row = database.get_game_source_states([game["id"]])[game["id"]]["vndb"]
    assert row["live_at"]


def test_vndb_checker_sends_nothing_with_vndb_off_or_the_source_ignored(monkeypatch):
    asked = _fake_vndb(monkeypatch)
    game = _vndb_game("VNDB Only", "v17")
    ignored = _vndb_game("Ignored", "v18", ignored_sources=["vndb:v18"])
    checker = _vndb_checker()
    assert [g["id"] for g in checker.select([game, ignored])] == [game["id"]]
    database.update_setting("sources_off", '["vndb"]')
    assert checker.select([game, ignored]) == []
    sink = _LiveSink()
    _ = checker.run([], sink, _options(catalog=True))
    assert asked == [] and sink.values == {}


def test_vndb_checker_reads_a_source_once_in_20_hours(monkeypatch):
    from datetime import UTC, datetime, timedelta

    asked = _fake_vndb(monkeypatch)
    fresh = _vndb_game("Fresh", "v1")
    stale = _vndb_game("Stale", "v2")
    never = _vndb_game("Never", "v3")
    now = datetime.now(UTC)
    for game, hours in ((fresh, 3), (stale, 21)):
        database.upsert_game_source_state(
            cast(int, game["id"]),
            "vndb",
            str(game["links"][0]["id"]),
            "own",
            live_at=(now - timedelta(hours=hours)).isoformat().replace("+00:00", "Z"),
        )
    checker = _vndb_checker()
    selected = checker.select([fresh, stale, never])
    _ = checker.run(selected, _LiveSink(), _options(catalog=True))
    assert asked == [["v2", "v3"]]
    # A single-game check always reads.
    single = CheckOptions(
        game_ids=[fresh["id"]],
        lc_enabled=False,
        catalog_enabled=True,
        refresh_info=False,
        automatic=False,
        single=True,
    )
    _ = checker.run(checker.select([fresh]), _LiveSink(), single)
    assert asked[-1] == ["v1"]


def test_vndb_failure_takes_the_status_from_the_catalog_only_when_on(
    tmp_path, monkeypatch
):
    from core import vndb

    monkeypatch.setattr(
        vndb, "read_vns", lambda ids, cancelled=None: vndb.VnReads(failed=set(ids))
    )
    game = _vndb_game("Unreachable", "v17")
    conn = sqlite3.connect(tmp_path / "catalog.db")
    conn.executescript(CATALOG_SCHEMA)
    if "devstatus" not in {
        row[1] for row in conn.execute("PRAGMA table_info(vndb_vns)").fetchall()
    }:
        conn.execute("ALTER TABLE vndb_vns ADD COLUMN devstatus INTEGER")
    conn.execute(
        "INSERT INTO vndb_vns (vn_id, title, url, devstatus, first_seen, last_seen) "
        + "VALUES ('v17', 'Novel', 'https://vndb.org/v17', 0, '', '')"
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()
    checker = _vndb_checker()
    on = _LiveSink()
    _ = checker.run(checker.select([game]), on, _options(catalog=True))
    assert on.statuses == {(game["id"], "vndb:v17"): "completed"}
    assert on.values == {}
    off = _LiveSink()
    _ = _vndb_checker().run(checker.select([game]), off, _options(catalog=False))
    assert off.statuses == {} and off.values == {}


# --- Live Steam reads (task 5.2) ---


def _steam_game(title: str, app_id: str, **columns: object) -> dict[str, object]:
    database.init_db()
    game_id = database.add_game(title, "/games/steam.exe")
    assert game_id is not None
    database.replace_game_links(
        game_id, "user", [{"url": f"https://store.steampowered.com/app/{app_id}/"}]
    )
    if columns:
        database.update_game(game_id, dict(columns))
    game = database.get_game(game_id)
    assert game is not None
    game["links"] = database.get_game_links(game_id)
    return game


def _fake_steam(monkeypatch) -> list[list[str]]:
    from core import steam_store

    asked: list[list[str]] = []

    def read_apps(ids, *, cancelled=None):  # noqa: ANN001
        _ = cancelled
        asked.append(list(ids))
        return steam_store.AppReads(
            found={
                app_id: steam_store.AppRead(
                    values={"title": f"App {app_id}", "overview": "Live overview"},
                    tag_ids=("12095",),
                )
                for app_id in ids
            }
        )

    monkeypatch.setattr(steam_store, "read_apps", read_apps)
    return asked


def test_steam_checker_sends_nothing_with_steam_off_or_the_link_ignored(monkeypatch):
    from core.sources.checkers import SteamChecker

    asked = _fake_steam(monkeypatch)
    game = _steam_game("Steam", "339800")
    ignored = _steam_game("Ignored", "1", ignored_sources=["steam:1"])
    checker = SteamChecker()
    selected = checker.select([game, ignored])
    assert [g["id"] for g in selected] == [game["id"]]
    sink = _LiveSink()
    _ = checker.run(selected, sink, _options(catalog=True))
    assert asked == [["339800"]]
    assert sink.values[(game["id"], "steam:339800")]["title"] == "App 339800"
    assert sink.statuses == {} and sink.progress.results == []
    database.update_setting("sources_off", '["steam"]')
    assert checker.select([game, ignored]) == []


def test_steam_checker_does_not_read_in_a_single_game_check(monkeypatch):
    from core.sources.checkers import SteamChecker

    asked = _fake_steam(monkeypatch)
    game = _steam_game("Steam", "339800")
    single = CheckOptions(
        game_ids=[game["id"]],
        lc_enabled=False,
        catalog_enabled=True,
        refresh_info=False,
        automatic=False,
        single=True,
    )
    checker = SteamChecker()
    _ = checker.run(checker.select([game]), _LiveSink(), single)
    assert asked == []


def test_steam_values_merge_by_time_with_catalog_values(monkeypatch):
    from core.api_mixins.base import UpdateCheckSink
    from core.sources.checkers import SteamChecker

    _ = _fake_steam(monkeypatch)
    game = _steam_game("Steam", "339800")
    game_id = cast(int, game["id"])
    # Catalog values from an older snapshot: a cover and an overview.
    database.upsert_game_source_state(
        game_id,
        "steam",
        "339800",
        "own",
        field_values={
            "cover_image_path": "https://cdn/cover.jpg",
            "overview": "Catalog overview",
        },
        values_at="2026-01-01T00:00:00Z",
    )
    api = Api()
    sink = UpdateCheckSink(api, _Progress())
    checker = SteamChecker()
    _ = checker.run(checker.select([game]), sink, _options(catalog=True))
    row = database.get_game_source_states([game_id])[game_id]["steam"]
    values = row["field_values"]
    # The newer live read wins per field; a field it lacks stays.
    assert values["overview"] == "Live overview"
    assert values["title"] == "App 339800"
    assert values["cover_image_path"] == "https://cdn/cover.jpg"
    assert row["live_at"]


# --- configure-independent-game-tracking: checker work by role -------------


def _tracked_ryuu_game() -> dict[str, object]:
    games = _ryuu_games(1)
    game_id = cast(int, games[0]["id"])
    database.update_game(game_id, {"f95_url": "https://f95zone.to/threads/9/"})
    game = database.get_game(game_id)
    assert game is not None
    game["links"] = database.get_game_links(game_id)
    return game


def test_explicit_ryuugames_is_checked_beside_a_forum_thread(monkeypatch):
    game = _tracked_ryuu_game()
    checker = RyuugamesVersionChecker()
    # Automatic: the thread decides, Ryuugames is not read.
    assert checker.select([game]) == []
    database.update_game(
        cast(int, game["id"]),
        {
            "tracking_policy": {
                "version": {"mode": "preferred", "sources": ["ryuugames"]}
            }
        },
    )
    game = {**database.get_game(cast(int, game["id"])), "links": game["links"]}  # pyright: ignore[reportUnknownMemberType]
    assert [g["id"] for g in checker.select([game])] == [game["id"]]
    monkeypatch.setattr(
        game_lookup, "resolve_page", lambda url: {"catalog_entry": {"version": "V2"}}
    )
    sink = _Sink()
    _ = checker.run(checker.select([game]), sink, _options(catalog=True))
    # Stored, but the thread's checker reports and counts the game.
    assert [version for version, _at in sink.versions.values()] == ["V2"]
    assert sink.progress.results == [] and sink.progress.checked == 0


def test_a_global_ryuugames_preference_also_checks_beside_a_thread():
    game = _tracked_ryuu_game()
    database.update_setting(
        "game_tracking_policy",
        json.dumps({"version": {"mode": "multiple", "sources": ["f95", "ryuugames"]}}),
    )
    assert [g["id"] for g in RyuugamesVersionChecker().select([game])] == [game["id"]]
    # A game that stays automatic keeps the thread rule.
    database.update_game(
        cast(int, game["id"]), {"tracking_policy": {"version": {"mode": "automatic"}}}
    )
    game = {**database.get_game(cast(int, game["id"])), "links": game["links"]}  # pyright: ignore[reportUnknownMemberType]
    assert RyuugamesVersionChecker().select([game]) == []


def test_a_preference_never_adds_a_live_check_without_an_own_link(monkeypatch):
    database.init_db()
    asked = _fake_vndb(monkeypatch)
    game_id = database.add_game("Forum only", "", "https://f95zone.to/threads/9/")
    assert game_id is not None
    database.update_game(
        game_id,
        {
            "tracking_policy": {
                "version": {"mode": "preferred", "sources": ["ryuugames"]},
                "status": {"mode": "preferred", "sources": ["vndb"]},
            }
        },
    )
    game = database.get_game(game_id)
    assert game is not None
    game["links"] = []
    assert RyuugamesVersionChecker().select([game]) == []
    vndb_checker = _vndb_checker()
    assert vndb_checker.select([game]) == []
    _ = vndb_checker.run([], _LiveSink(), _options(catalog=True))
    assert asked == []


def test_an_lc_preference_does_not_check_lc_turned_off_for_the_game():
    database.init_db()
    database.update_setting("lc_enabled", "true")
    game_id = database.add_game(
        "Both",
        "",
        "https://f95zone.to/threads/9/",
        lc_url="https://lewdcorner.com/threads/200/",
        lc_mode="off",
    )
    assert game_id is not None
    database.update_game(
        game_id,
        {"tracking_policy": {"version": {"mode": "preferred", "sources": ["lc"]}}},
    )
    game = database.get_game(game_id)
    assert game is not None
    game["links"] = []
    assert LcVersionChecker().select([game]) == []
    assert [g["id"] for g in F95VersionChecker(None, None).select([game])] == [game_id]  # pyright: ignore[reportArgumentType]


def test_a_vndb_status_preference_keeps_the_daily_read_limit(monkeypatch):
    from datetime import UTC, datetime, timedelta

    asked = _fake_vndb(monkeypatch)
    game = _vndb_game(
        "Tracked",
        "v5",
        f95_url="https://f95zone.to/threads/9/",
        tracking_policy={"status": {"mode": "preferred", "sources": ["vndb"]}},
    )
    database.upsert_game_source_state(
        cast(int, game["id"]),
        "vndb",
        "v5",
        "own",
        live_at=(datetime.now(UTC) - timedelta(hours=3))
        .isoformat()
        .replace("+00:00", "Z"),
    )
    checker = _vndb_checker()
    _ = checker.run(checker.select([game]), _LiveSink(), _options(catalog=True))
    assert asked == []


def test_ryuugames_discards_a_result_for_a_replaced_link(monkeypatch):
    from core import ryuugames

    games = _ryuu_games(1)
    gid = cast(int, games[0]["id"])

    def replace_link(ids: list[str]) -> ryuugames.PostVersions:
        database.replace_game_links(
            gid, "user", [{"url": "https://www.ryuugames.com/?p=999"}]
        )
        return ryuugames.PostVersions(found={ids[0]: ryuugames.PostVersion("V2", "")})

    monkeypatch.setattr(ryuugames, "post_versions", replace_link)
    sink = _Sink()
    _ = RyuugamesVersionChecker().run(games, sink, _options(catalog=False))
    assert not sink.versions and not sink.progress.results


def test_sink_and_checkers_report_site_and_source_state(monkeypatch):
    from core import lewdcorner, lewdcorner_updates
    from core.api import Api
    from core.api_mixins.base import UpdateCheckSink
    from core.sources.base import CheckError
    from core.sources.checkers import F95VersionChecker, LcVersionChecker

    database.init_db()
    lc_id = database.add_game("LC Signin Game", "")
    assert lc_id is not None
    database.update_game(lc_id, {"lc_url": "https://lewdcorner.com/threads/501/"})
    lc_game = database.get_game(lc_id)
    assert lc_game is not None

    monkeypatch.setattr(
        "core.extension_bridge.is_available", lambda *, site="": site == "lc"
    )
    monkeypatch.setattr(
        lewdcorner_updates,
        "read_feed",
        lambda *_args: (_ for _ in ()).throw(
            lewdcorner.LcUpdateError("lc_login_required")
        ),
    )
    monkeypatch.setattr(
        lewdcorner_updates,
        "check_thread",
        lambda *_args, **_kwargs: lewdcorner_updates.CheckResult(
            error=lewdcorner.LcUpdateError("lc_login_required")
        ),
    )

    api = Api()
    lc_progress = _Progress()
    lc_sink = UpdateCheckSink(api, lc_progress)
    _ = LcVersionChecker().run([lc_game], lc_sink, _options(catalog=False))
    assert len(lc_progress.results) == 1
    assert lc_progress.results[0]["site"] == "lc"
    assert lc_progress.results[0]["source_state"] == "sign_in_required"
    assert lc_sink.health.source_failures()[0]["state"] == "sign_in_required"

    # F95 not-found is a game failure: site is f95, no source_state, no provider failure.
    f95_progress = _Progress()
    f95_sink = UpdateCheckSink(api, f95_progress)
    f95_sink.report_error(
        {"id": 99, "title": "Gone", "version": "1.0"},
        "f95",
        CheckError("Thread not found", "not_found"),
    )
    assert f95_progress.results[0]["site"] == "f95"
    assert "source_state" not in f95_progress.results[0]
    assert f95_sink.health.source_failures() == []

    # F95 checker callback also tags not_found with site="f95" and no source_state.
    f95_id = database.add_game("F95 Missing", "")
    assert f95_id is not None
    database.update_game(f95_id, {"f95_url": "https://f95zone.to/threads/999/"})
    f95_game = database.get_game(f95_id)
    assert f95_game is not None

    class _NotFoundScraper:
        def check_versions(self, urls, callback=None):  # noqa: ANN001
            for url in urls:
                if callback:
                    callback(
                        url,
                        {
                            "success": False,
                            "code": "not_found",
                            "error": "Thread not found",
                        },
                    )
            return {}

        def get_thread_metadata(self, url):  # noqa: ANN001
            return {}

        def get_thread_version(self, url, *, include_metadata=False):  # noqa: ANN001
            return {}

    f95_cb_progress = _Progress()
    f95_cb_sink = UpdateCheckSink(api, f95_cb_progress)
    f95_cb_progress.finish_game = lambda result, _next: f95_cb_progress.results.append(  # type: ignore[method-assign]
        result
    )
    _ = F95VersionChecker(_NotFoundScraper(), api._f95_pages()).run(  # type: ignore[arg-type]
        [f95_game], f95_cb_sink, _options(catalog=False)
    )
    assert len(f95_cb_progress.results) == 1
    assert f95_cb_progress.results[0]["site"] == "f95"
    assert "source_state" not in f95_cb_progress.results[0]
    assert f95_cb_sink.health.source_failures() == []


def test_f95_rate_limit_recovery_and_persistent_cooldown(monkeypatch):
    from core import scraper
    from core.api import Api
    from core.api_mixins.base import UpdateCheckSink
    from core.sources.checkers import F95VersionChecker

    database.init_db()
    games: list[dict[str, object]] = []
    for idx in range(1, 43):
        gid = database.add_game(f"F95 Game {idx}", "")
        assert gid is not None
        database.update_game(gid, {"f95_url": f"https://f95zone.to/threads/{idx}/"})
        g = database.get_game(gid)
        assert g is not None
        games.append(g)

    api = Api()
    monkeypatch.setattr(scraper, "f95_cooldown_remaining", lambda: 55.0)

    # Case 1: 40 games rate-limited, then 2 games succeed.
    class _RecoveringScraper:
        def check_versions(self, urls, callback=None):  # noqa: ANN001
            for index, url in enumerate(urls):
                if callback:
                    if index < 40:
                        callback(
                            url,
                            {
                                "success": False,
                                "code": "rate_limited",
                                "http_status": 429,
                                "error": "Rate limited by F95Zone",
                            },
                        )
                    else:
                        callback(url, {"success": True, "version": "1.2"})
            return {}

        def get_thread_metadata(self, url):  # noqa: ANN001
            return {}

        def get_thread_version(self, url, *, include_metadata=False):  # noqa: ANN001
            return {}

    progress1 = _Progress()
    progress1.finish_game = lambda result, _next: progress1.results.append(result)  # type: ignore[method-assign]
    sink1 = UpdateCheckSink(api, progress1)
    _ = F95VersionChecker(_RecoveringScraper(), api._f95_pages()).run(  # type: ignore[arg-type]
        games, sink1, _options(catalog=False)
    )
    summary1 = sink1.health.source_failures()
    assert len(summary1) == 1
    assert summary1[0]["site"] == "f95"
    assert summary1[0]["state"] == "cooldown"
    assert len(summary1[0]["game_ids"]) == 40
    assert summary1[0]["ended_failed"] is False
    assert summary1[0]["retry_at"] != ""
    # Persisted record has no F95 failure (it recovered).
    database.write_source_health(sink1.health.outcomes(), bulk=True)
    rows = database.get_source_health()
    assert len(rows) == 1
    assert rows[0]["site"] == "f95"
    assert rows[0]["state"] == ""

    # Case 2: cooldown lasts to the end.
    class _CooldownAllScraper:
        def check_versions(self, urls, callback=None):  # noqa: ANN001
            for url in urls:
                if callback:
                    callback(
                        url,
                        {
                            "success": False,
                            "code": "rate_limited",
                            "http_status": 429,
                            "error": "Rate limited by F95Zone",
                        },
                    )
            return {}

        def get_thread_metadata(self, url):  # noqa: ANN001
            return {}

        def get_thread_version(self, url, *, include_metadata=False):  # noqa: ANN001
            return {}

    progress2 = _Progress()
    progress2.finish_game = lambda result, _next: progress2.results.append(result)  # type: ignore[method-assign]
    sink2 = UpdateCheckSink(api, progress2)
    _ = F95VersionChecker(
        _CooldownAllScraper(), api._f95_pages()
    ).run(  # type: ignore[arg-type]
        games[:5], sink2, _options(catalog=False)
    )
    database.write_source_health(sink2.health.outcomes(), bulk=True)
    rows2 = database.get_source_health()
    assert rows2[0]["site"] == "f95"
    assert rows2[0]["state"] == "cooldown"
    assert rows2[0]["retry_at"].endswith("Z")
    assert len(rows2[0]["game_ids"]) == 5


def test_vndb_steam_ryuugames_provider_failures(monkeypatch):
    from core import ryuugames, steam_store, vndb
    from core.api import Api
    from core.api_mixins.base import UpdateCheckSink
    from core.sources.checkers import SteamChecker

    database.init_db()
    api = Api()

    # 1. VNDB 429 for 34 games -> VNDB failure with 34 games, no failed game results, stored values kept.
    vn_games = [_vndb_game(f"VN {i}", f"v{100 + i}") for i in range(34)]
    first_id = cast(int, vn_games[0]["id"])
    database.upsert_game_source_state(
        first_id,
        "vndb",
        "v100",
        "own",
        field_values={"title": "Stored VN Title"},
    )
    monkeypatch.setattr(
        vndb,
        "read_vns",
        lambda ids, cancelled=None: vndb.VnReads(
            failed=set(ids),
            rate_limited=True,
            http_status=429,
            error_code="rate_limited",
        ),
    )
    vn_progress = _Progress()
    vn_sink = UpdateCheckSink(api, vn_progress)
    vn_checker = _vndb_checker()
    _ = vn_checker.run(vn_checker.select(vn_games), vn_sink, _options(catalog=False))
    assert vn_progress.results == []
    vn_failures = vn_sink.health.source_failures()
    assert len(vn_failures) == 1
    assert vn_failures[0]["site"] == "vndb"
    assert vn_failures[0]["state"] == "cooldown"
    assert len(vn_failures[0]["game_ids"]) == 34
    stored = database.get_game_source_states([first_id])[first_id]["vndb"]
    assert stored["field_values"]["title"] == "Stored VN Title"

    # 2. Steam 403 -> browser_check.
    steam_id = database.add_game("Steam Game", "")
    assert steam_id is not None
    database.replace_game_links(
        steam_id, "user", [{"url": "https://store.steampowered.com/app/555/"}]
    )
    steam_game = database.get_game(steam_id)
    assert steam_game is not None
    steam_game["links"] = database.get_game_links(steam_id)
    monkeypatch.setattr(
        steam_store,
        "read_apps",
        lambda ids, cancelled=None: steam_store.AppReads(
            failed=set(ids), refused=True, http_status=403, error_code="refused"
        ),
    )
    steam_sink = UpdateCheckSink(api, _Progress())
    steam_checker = SteamChecker()
    _ = steam_checker.run(
        steam_checker.select([steam_game]), steam_sink, _options(catalog=False)
    )
    steam_failures = steam_sink.health.source_failures()
    assert len(steam_failures) == 1
    assert steam_failures[0]["site"] == "steam"
    assert steam_failures[0]["state"] == "browser_check"
    assert steam_failures[0]["game_ids"] == [steam_id]

    # 3. Ryuugames failure with catalog on still stores catalog version and records provider failure.
    ryuu_games = _ryuu_games(1)
    monkeypatch.setattr(
        ryuugames,
        "post_versions",
        lambda ids: ryuugames.PostVersions(
            failed=set(ids), error_code="ryuugames_unreachable"
        ),
    )
    monkeypatch.setattr(
        game_lookup,
        "resolve_page",
        lambda _url: {"catalog_entry": {"version": "V3.0"}},
    )
    ryuu_progress = _Progress()
    ryuu_sink = UpdateCheckSink(api, ryuu_progress)
    _ = RyuugamesVersionChecker().run(ryuu_games, ryuu_sink, _options(catalog=True))
    ryuu_failures = ryuu_sink.health.source_failures()
    assert len(ryuu_failures) == 1
    assert ryuu_failures[0]["site"] == "ryuugames"
    assert ryuu_failures[0]["state"] == "unreachable"
    assert ryuu_progress.results[0]["latest_version"] == "V3.0"
    assert ryuu_progress.results[0]["error"] == ""


def test_automatic_check_records_no_failure_for_a_missing_lc_extension(monkeypatch):
    """An automatic check hides a missing extension, so it lights no dot either."""
    from dataclasses import replace

    from core import lewdcorner, lewdcorner_updates
    from core.api import Api
    from core.api_mixins.base import UpdateCheckSink
    from core.sources.checkers import LcVersionChecker

    database.init_db()
    lc_id = database.add_game("LC Plus Game", "")
    assert lc_id is not None
    database.update_game(lc_id, {"lc_url": "https://lewdcorner.com/threads/502/"})
    lc_game = database.get_game(lc_id)
    assert lc_game is not None

    monkeypatch.setattr("core.extension_bridge.is_available", lambda *, site="": False)
    monkeypatch.setattr(
        lewdcorner_updates,
        "check_thread",
        lambda *_args, **_kwargs: lewdcorner_updates.CheckResult(
            error=lewdcorner.LcUpdateError("lc_extension_unavailable")
        ),
    )

    api = Api()
    automatic_sink = UpdateCheckSink(api, _Progress())
    _ = LcVersionChecker().run(
        [lc_game], automatic_sink, replace(_options(catalog=False), automatic=True)
    )
    assert automatic_sink.health.source_failures() == []
    assert automatic_sink.health.outcomes() == []

    manual_sink = UpdateCheckSink(api, _Progress())
    _ = LcVersionChecker().run([lc_game], manual_sink, _options(catalog=False))
    assert [item["state"] for item in manual_sink.health.source_failures()] == [
        "extension_required"
    ]

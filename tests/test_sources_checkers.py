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
    assert [checker.site for checker in checkers] == ["lc", "f95", "ryuugames"]
    version_sites = {
        provider.id
        for provider in all_providers()
        if Capability.VERSION in provider.capabilities
    }
    assert {checker.site for checker in checkers} == version_sites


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
    monkeypatch.setattr(lewdcorner_plus, "start", lambda _trigger: None)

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

    for valid in ("", "both", *PROVIDER_IDS):
        assert lewdcorner.normalize_latest_site(valid) == valid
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

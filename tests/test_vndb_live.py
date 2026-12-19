# SPDX-License-Identifier: GPL-3.0-or-later
"""Live VNDB reads (`core/vndb.py`) over real kana answers in `fixtures/vndb/`."""

from __future__ import annotations

import io
import json
from email.message import Message
from pathlib import Path
from typing import Any
from urllib.error import HTTPError

import pytest

from catalog_server import config as catalog_config
from catalog_server.sources.vndb import parse_vn as builder_parse_vn
from catalog_server.store import CatalogStore
from core import database, game_lookup, vndb, vndb_text

FIXTURES = Path(__file__).parent / "fixtures" / "vndb"
THREE = json.loads((FIXTURES / "vn_three.json").read_text(encoding="utf-8"))
RATE_LIMITED = json.loads((FIXTURES / "rate_limited_429.json").read_text("utf-8"))
ITEMS = {item["id"]: item for item in THREE["results"]}


class _Answer(io.BytesIO):
    def __enter__(self) -> _Answer:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


@pytest.fixture
def requests(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Answer each POST from the fixture items; record the queries, never sleep."""
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(vndb, "_wait_turn", lambda *args: None)

    def urlopen(request: Any, timeout: float) -> _Answer:
        assert request.full_url == vndb.API_URL and timeout == vndb.TIMEOUT_SECONDS
        query = json.loads(request.data)
        sent.append(query)
        filters = query["filters"]
        clauses = filters[1:] if filters[0] == "or" else [filters]
        ids = [clause[2] for clause in clauses]
        found = [ITEMS[vid] for vid in ids if vid in ITEMS]
        return _Answer(json.dumps({"results": found, "more": False}).encode())

    monkeypatch.setattr(vndb, "urlopen", urlopen)
    return sent


def test_the_status_maps_finished_in_development_and_cancelled():
    assert vndb.parse_vn(ITEMS["v11"]).dev_status == "completed"
    assert vndb.parse_vn(ITEMS["v31929"]).dev_status == ""
    assert vndb.parse_vn(ITEMS["v20043"]).dev_status == "abandoned"
    assert vndb.dev_status(7) is None and vndb.dev_status(True) is None


def test_live_values_equal_the_catalog_values_of_the_same_vn(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    database.init_db()
    store = CatalogStore(str(tmp_path / "catalog.db"))
    rows = [builder_parse_vn(item) for item in THREE["results"]]
    _ = store.upsert("vndb_vns", "vn_id", rows, "2026-12-10T00:00:00Z")
    store.conn.close()
    catalog = game_lookup.source_catalog_values("vndb", list(ITEMS))
    assert set(catalog) == set(ITEMS)
    for vid, item in ITEMS.items():
        live = dict(vndb.parse_vn(item).values)
        stored = {
            key: value
            for key, value in catalog[vid].items()
            if key not in ("values_at", "observed_at")
        }
        stored.pop("tags", None)  # The fixture catalog has no tag map.
        assert live == stored, vid
        assert list(vndb.parse_vn(item).tag_ids) == builder_parse_vn(item)["tag_ids"]


def test_values_follow_the_builder_rules():
    read = vndb.parse_vn(ITEMS["v11"])
    assert read.values["title"] == "Fate/stay night"
    assert read.values["developer"] == "TYPE-MOON"
    assert read.values["cover_image_path"].startswith("https://t.vndb.org/")
    rating = ITEMS["v11"]["rating"] / 20
    assert read.values["rating"].startswith(f"{round(rating, 1):.1f}/5")
    assert read.values["rating_count"] == ITEMS["v11"]["votecount"]
    assert "[spoiler]" not in read.values["overview"]
    assert all(tag.startswith("g") for tag in read.tag_ids)


def test_rating_80_from_400_votes_is_four():
    read = vndb.parse_vn({"id": "v1", "rating": 80, "votecount": 400})
    assert read.values["rating"] == "4.0/5 (400 reviews)"
    assert read.values["rating_count"] == 400


def test_250_ids_make_three_requests(requests):
    ids = [f"v{n}" for n in range(1, 251)]
    result = vndb.read_vns(ids)
    assert len(requests) == 3
    assert [len(query["filters"]) - 1 for query in requests] == [100, 100, 50]
    assert requests[0]["fields"] == vndb.FIELDS
    assert set(result.found) == {"v11"} and not result.failed


def test_a_missing_vn_gives_nothing(requests):
    result = vndb.read_vns(["v11", "v999999"])
    assert set(result.found) == {"v11"}
    assert "v999999" not in result.failed and not result.rate_limited


def test_a_429_stops_the_reads(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(vndb, "_wait_turn", lambda *args: None)
    calls: list[object] = []

    def urlopen(request: Any, timeout: float) -> _Answer:
        _ = timeout
        calls.append(request)
        raise HTTPError(
            vndb.API_URL,
            RATE_LIMITED["status"],
            "Too Many Requests",
            Message(),
            io.BytesIO(RATE_LIMITED["body"].encode()),
        )

    monkeypatch.setattr(vndb, "urlopen", urlopen)
    ids = [f"v{n}" for n in range(1, 251)]
    result = vndb.read_vns(ids)
    assert len(calls) == 1
    assert result.rate_limited and result.failed == set(ids) and not result.found


def test_a_cancel_stops_before_the_next_request(requests):
    calls = iter([False, True])
    result = vndb.read_vns(
        [f"v{n}" for n in range(1, 201)], cancelled=lambda: next(calls)
    )
    assert len(requests) == 1 and len(result.failed) == 100


def test_the_throttle_keeps_one_second_and_150_per_five_minutes(monkeypatch):
    sleeps: list[float] = []
    clock = [1000.0]

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(vndb.time, "sleep", sleep)
    monkeypatch.setattr(vndb, "_throttle", vndb._Throttle())  # pyright: ignore[reportPrivateUsage]
    sent: list[float] = []
    for _ in range(vndb.WINDOW_REQUESTS + 1):
        vndb._wait_turn(lambda: clock[0])  # pyright: ignore[reportPrivateUsage]
        vndb._throttle.last = clock[0]  # pyright: ignore[reportPrivateUsage]
        vndb._throttle.sent.append(clock[0])  # pyright: ignore[reportPrivateUsage]
        sent.append(clock[0])
    assert all(wait <= vndb.WINDOW_SECONDS for wait in sleeps)
    assert all(b - a >= vndb.PACE_SECONDS for a, b in zip(sent, sent[1:], strict=False))
    # The 151st request waits until the first one is 5 minutes old.
    assert sent[-1] - sent[0] >= vndb.WINDOW_SECONDS


def test_the_description_limit_matches_the_catalog():
    assert vndb_text.DESCRIPTION_MAX_CHARS == catalog_config.DESCRIPTION_MAX_CHARS


# --- Live reads beside catalog enrichment (enrich-vndb-metadata) -------------

from test_api_catalog import _client, itch_setup, started  # noqa: E402
from test_catalog_vndb_lookup import _vndb_catalog, vndb_setup  # noqa: E402

__all__ = ["itch_setup", "started", "vndb_setup"]


def _live_check(game_id: int, read: vndb.VnReads, *, single: bool = True) -> int:
    """Run the VNDB checker once over `read` with the catalog on and resolve
    the game at once, as an update check does. Returns the read calls."""
    from typing import cast
    from unittest.mock import Mock

    from core.api_mixins.base import ApiBase, UpdateCheckSink
    from core.sources.base import CheckOptions, CheckProgress
    from core.sources.checkers import VndbChecker
    from core.sources.service import resolve_games

    checker = VndbChecker()
    calls = Mock(return_value=read)
    checker.read = calls  # type: ignore[method-assign]
    game = database.get_game(game_id)
    assert game is not None
    game["links"] = database.get_game_links(game_id)
    api = cast(
        ApiBase, Mock(source_resolver=Mock(enqueue=Mock(side_effect=resolve_games)))
    )
    sink = UpdateCheckSink(
        api, cast(CheckProgress, Mock(is_cancelled=Mock(return_value=False)))
    )
    _ = checker.run(
        checker.select([game], catalog_enabled=True),
        sink,
        CheckOptions(
            game_ids=[game_id] if single else None,
            lc_enabled=False,
            catalog_enabled=True,
            refresh_info=False,
            automatic=not single,
            single=single,
        ),
    )
    return calls.call_count


def _installed(setup, tmp_path, *, optional=True):
    _vndb_catalog(tmp_path, setup["server_dir"], "2026-12-19T05:00:00Z")
    assert _client(setup, optional).check(force=True)["success"] is True
    from core import source_choices

    source_choices.forget_policy()


def _observed():
    return game_lookup.catalog_listing_observations([("vndb", "v17")])[("vndb", "v17")]


def _vndb_values(game_id: int) -> dict[str, object]:
    """The VNDB source's merged values (live and catalog, per field)."""
    from core.sources.game_sources import sources_for_game
    from core.sources.service import source_values_for_game

    game = database.get_game(game_id)
    assert game is not None
    game["links"] = database.get_game_links(game_id)
    values = source_values_for_game(game, sources_for_game(game))
    return dict(values.get("vndb", {}))


def test_a_partial_live_result_keeps_catalog_artwork_credits_and_releases(
    vndb_setup, tmp_path
):
    # Spec scenario "Partial live result": a newer title without images.
    _installed(vndb_setup, tmp_path)
    game_id = vndb_setup["vndb_game"]
    before = _vndb_values(game_id)
    assert before["title"] == "Ever17 -the out of infinity-"
    live = vndb.parse_vn(
        {"id": "v17", "title": "Ever17 (Live title)", "description": "Live text."}
    )
    assert "cover_image_path" not in live.values and "developer" not in live.values
    assert _live_check(game_id, vndb.VnReads(found={"v17": live})) == 1
    after = _vndb_values(game_id)
    assert after["title"] == "Ever17 (Live title)"
    assert after["overview"] == "Live text."
    # The catalog's cover and credits stay where the live answer said nothing.
    assert after["cover_image_path"] == "https://t.vndb.org/cv/38/86738.jpg"
    assert after["developer"] == "KID"
    game = database.get_game(game_id)
    assert game is not None and game["overview"] == "Live text."
    # The catalog-only evidence is untouched by the live read.
    observed = _observed()
    assert [release["release_id"] for release in observed["releases"]] == [
        "r201",
        "r200",
        "r202",
    ]
    assert observed["screenshot_content"]["explicit"] == 1
    assert observed["attribution"] == "VNDB (vndb.org), Open Database License"


def test_missing_optional_packages_leave_live_and_core_values(vndb_setup, tmp_path):
    _installed(vndb_setup, tmp_path, optional=False)
    game_id = vndb_setup["vndb_game"]
    live = vndb.parse_vn({"id": "v17", "title": "Live", "rating": 80, "votecount": 400})
    assert _live_check(game_id, vndb.VnReads(found={"v17": live})) == 1
    values = _vndb_values(game_id)
    assert values["title"] == "Live" and values["rating"] == "4.0/5 (400 reviews)"
    assert values["developer"] == "KID"
    observed = _observed()
    assert not {"releases", "edition", "screenshot_content"} & set(observed)
    # Core work observations and their attribution still show.
    assert observed["aliases"] == ["E17", "Ever 17"]
    assert observed["attribution"] == "VNDB (vndb.org), Open Database License"


def test_full_checks_keep_the_daily_pace_with_release_evidence(vndb_setup, tmp_path):
    _installed(vndb_setup, tmp_path)
    game_id = vndb_setup["vndb_game"]
    read = vndb.VnReads(found={"v17": vndb.parse_vn({"id": "v17", "title": "T"})})
    assert _live_check(game_id, read, single=False) == 1
    # A second full check within 20 hours sends nothing to VNDB; the release
    # evidence never asks for a live release read either.
    assert _live_check(game_id, read, single=False) == 0
    # A single-game check always reads.
    assert _live_check(game_id, read, single=True) == 1


def test_status_rules_do_not_change_with_release_evidence(vndb_setup, tmp_path):
    from contextlib import closing

    from core.sources.state import record_status

    _installed(vndb_setup, tmp_path)
    game_id = vndb_setup["vndb_game"]
    # A trial and a partial patch are installed evidence; the status still
    # comes only from the work's development status.
    finished = vndb.parse_vn({"id": "v17", "title": "T", "devstatus": 0})
    _ = _live_check(game_id, vndb.VnReads(found={"v17": finished}))
    game = database.get_game(game_id)
    assert game is not None and game["thread_completed"] == 1
    # A game that uses an F95 thread keeps the thread's status.
    thread_game = database.add_game(
        "With thread", "", "https://f95zone.to/threads/x.123/", "1.0"
    )
    assert thread_game is not None
    database.replace_game_links(thread_game, "user", [{"url": "https://vndb.org/v17"}])
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        _ = record_status(
            thread_game,
            "vndb",
            "v17",
            "completed",
            at="2026-12-19T06:00:00Z",
            connection=conn,
        )
    other = database.get_game(thread_game)
    assert other is not None and other["thread_completed"] == 0

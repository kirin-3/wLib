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

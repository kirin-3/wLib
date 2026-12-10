# SPDX-License-Identifier: GPL-3.0-or-later
"""Live Steam store reads (`core/steam_store.py`) over real answers in `fixtures/steam/`."""

from __future__ import annotations

import io
import json
from email.message import Message
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from core import steam_store

FIXTURES = Path(__file__).parent / "fixtures" / "steam"


def _item(name: str) -> dict[str, Any]:
    data = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return data["response"]["store_items"][0]


ADULT = _item("getitems_339800_adult")
MAINSTREAM = _item("getitems_1145360_mainstream")
DELISTED = _item("getitems_105400_delisted")
NON_GAME = _item("getitems_365670_nongame")
ITEMS = {str(item["id"]): item for item in (ADULT, MAINSTREAM, DELISTED, NON_GAME)}


class _Answer(io.BytesIO):
    def __enter__(self) -> _Answer:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def _ids(url: str) -> list[str]:
    query = json.loads(parse_qs(urlsplit(url).query)["input_json"][0])
    return [str(entry["appid"]) for entry in query["ids"]]


@pytest.fixture
def requests(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Answer each request from the fixture items, unknown apps as Steam does."""
    asked: list[list[str]] = []

    def urlopen(request: Any, timeout: float) -> _Answer:
        assert timeout == steam_store.TIMEOUT_SECONDS
        assert len(request.full_url) <= steam_store.MAX_URL_CHARS
        ids = _ids(request.full_url)
        asked.append(ids)
        items = [
            ITEMS.get(
                app_id,
                {"id": int(app_id), "success": 15, "visible": False, "appid": 0},
            )
            for app_id in ids
        ]
        return _Answer(json.dumps({"response": {"store_items": items}}).encode())

    monkeypatch.setattr(steam_store, "urlopen", urlopen)
    return asked


def test_adult_app_values():
    read = steam_store.parse_item(ADULT)
    assert read is not None
    values = read.values
    assert values["title"] == "HuniePop"
    assert values["developer"] == "HuniePot"
    assert values["cover_image_path"] == (
        "https://shared.fastly.steamstatic.com/store_item_assets/"
        + "steam/apps/339800/library_600x900.jpg?t=1736461926"
    )
    assert values["rating"] == "4.8/5 (23,975 reviews)"
    assert values["rating_count"] == 23975
    assert values["overview"].startswith("HuniePop is a unique sim experience")
    assert read.tag_ids[:2] == ("6650", "12095")


def test_rating_97_percent_is_4_9():
    read = steam_store.parse_item(MAINSTREAM)
    assert read is not None
    assert read.values["rating"].startswith("4.9/5")


def test_delisted_and_non_game_apps_give_nothing():
    assert steam_store.parse_item(DELISTED) is None
    assert steam_store.parse_item(NON_GAME) is None


def test_read_matches_items_by_id_and_skips_unknown_apps(requests):
    result = steam_store.read_apps(["339800", "105400", "365670", "1145360", "7"])
    assert set(result.found) == {"339800", "1145360"}
    assert not result.failed and not result.refused
    assert requests == [["339800", "105400", "365670", "1145360", "7"]]


def test_batches_stay_under_the_url_limit(requests):
    ids = [str(3_000_000 + n) for n in range(450)]
    _ = steam_store.read_apps(ids)
    assert [len(batch) for batch in requests] == [200, 200, 50]


@pytest.mark.parametrize("code", [403, 429])
def test_a_refused_request_stops_the_reads(monkeypatch, code):
    calls: list[str] = []

    def urlopen(request: Any, timeout: float) -> _Answer:
        _ = timeout
        calls.append(request.full_url)
        raise HTTPError(request.full_url, code, "refused", Message(), io.BytesIO())

    monkeypatch.setattr(steam_store, "urlopen", urlopen)
    ids = [str(3_000_000 + n) for n in range(450)]
    result = steam_store.read_apps(ids)
    assert len(calls) == 1
    assert result.refused and result.failed == set(ids) and not result.found


def test_a_network_error_fails_only_its_batch(monkeypatch):
    answers = iter([OSError("down"), None])

    def urlopen(request: Any, timeout: float) -> _Answer:
        _ = timeout
        error = next(answers)
        if error is not None:
            raise error
        items = [
            ITEMS.get(app_id, {"id": int(app_id)}) for app_id in _ids(request.full_url)
        ]
        return _Answer(json.dumps({"response": {"store_items": items}}).encode())

    monkeypatch.setattr(steam_store, "urlopen", urlopen)
    monkeypatch.setattr(steam_store, "BATCH_SIZE", 1)
    result = steam_store.read_apps(["1145360", "339800"])
    assert result.failed == {"1145360"} and set(result.found) == {"339800"}
    assert not result.refused


def test_the_request_names_only_app_ids():
    url = steam_store.request_url(["339800"])
    assert url.startswith(steam_store.API_URL)
    query = json.loads(parse_qs(urlsplit(url).query)["input_json"][0])
    assert query["ids"] == [{"appid": 339800}]
    assert set(query) == {"ids", "context", "data_request"}
    assert "key" not in parse_qs(urlsplit(url).query)


def test_newer_apps_with_hashed_asset_names_get_a_cover():
    # Newer apps name assets with a hash folder (the 365670 answer shows it).
    item = {**ADULT, "assets": NON_GAME["assets"]}
    read = steam_store.parse_item(item)
    assert read is not None
    assert read.values["cover_image_path"] == (
        "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/365670/"
        + "e1aa69f72c34256032b974c9bcd8ce0536dbb5d9/library_capsule.jpg?t=1794327213"
    )


@pytest.mark.parametrize("name", ["../header.jpg", "a/b/header.jpg", "/header.jpg"])
def test_an_odd_asset_name_gives_no_cover(name: str):
    assets = {**ADULT["assets"], "library_capsule": name, "header": name}
    read = steam_store.parse_item({**ADULT, "assets": assets})
    assert read is not None
    assert "cover_image_path" not in read.values

# SPDX-License-Identifier: GPL-3.0-or-later
"""The builder's itch.io source over real answers in `fixtures/itch/`."""

import json
from pathlib import Path

import pytest

from catalog_fakes import FakeTransport, json_response, make_context, rows
from catalog_server.net import Response
from catalog_server.runner import background_step, fresh_step
from catalog_server.sources import STEPS, get_sources
from catalog_server.sources.itch import (
    FRESH_MAX_NAMED,
    NAMED_STEP,
    ItchSource,
    data_url,
    game_id,
    named_game_ids,
    parse_data,
    parse_feed,
)
from catalog_server.store import SOURCE_TABLES
from core.catalog_format import SOURCES

ITCH = Path(__file__).parent / "fixtures" / "itch"
PAGE1 = (ITCH / "nsfw_feed_page1.xml").read_bytes()
PAGE2 = (ITCH / "nsfw_feed_page2.xml").read_bytes()
EMPTY = (
    b'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title></channel></rss>'
)


def _data(name: str) -> dict:
    return json.loads((ITCH / f"{name}.json").read_text(encoding="utf-8"))


DATA = {
    data["_url"]: data
    for data in (
        _data("data_chu_va_chi"),
        _data("data_omission"),
        _data("data_monster_girl_clinic_demo"),
    )
}
REMOVED = _data("data_removed_game")


def _transport(pages: list[bytes], data: dict | None = None) -> FakeTransport:
    """Feed pages by number (an empty feed after the last); data.json from `data`,
    else Steam-like 404 `invalid game`."""
    answers = dict(DATA if data is None else data)
    transport = FakeTransport()

    def feed(request):
        page = int(request.url.rsplit("=", 1)[1])
        body = pages[page - 1] if page <= len(pages) else EMPTY
        return Response(200, body, {})

    def data_json(request):
        found = answers.get(request.url)
        if found is None:
            return json_response(REMOVED["body"], 404)
        return json_response(found["body"], found["_status"])

    transport.route("nsfw.xml", feed)
    transport.route("/data.json", data_json)
    return transport


def _sweep(source, ctx) -> None:
    while not background_step(source, ctx):
        pass


def _ids(ctx) -> set[str]:
    return {
        row[0]
        for row in rows(
            ctx.catalog, "SELECT id FROM itch_games WHERE removed_at IS NULL"
        )
    }


def _data_reads(transport) -> list[str]:
    return [r.url for r in transport.requests if r.url.endswith("/data.json")]


def _name_games(ctx, ids: list[str], thread_id: int = 5) -> None:
    """An F95 first post that names `ids` as itch games."""
    ctx.catalog.upsert(
        "f95_threads",
        "thread_id",
        [{"thread_id": thread_id, "title": "T", "url": "u"}],
        "2026-01-01T00:00:00Z",
    )
    ctx.catalog.upsert_f95_details(
        thread_id,
        1,
        "2026-01-01T00:00:00Z",
        {
            "status": "ok",
            "external_ids": {"itch": [{"id": i, "url": "u"} for i in ids]},
        },
    )


def _named_data(ids: list[str]) -> dict:
    return {
        data_url(i): {"_status": 200, "body": {"title": i, "authors": [], "id": 1}}
        for i in ids
    }


def test_the_step_and_source_are_registered():
    assert STEPS.index("itch") == STEPS.index("steam") + 1
    assert "itch" in SOURCES and "itch" in SOURCE_TABLES
    assert isinstance(get_sources()["itch"], ItchSource)


def test_parse_feed_gives_games_without_prices():
    games = parse_feed(PAGE1)
    assert len(games) == 36
    first = games[0]
    assert first == {
        "id": "frozit/chu-va-chi",
        "title": "Chu-Va-Chi",
        "cover_url": "https://img.itch.zone/aW1nLzMzMTUzODc0LnBuZw==/315x250%23c/uadbju.png",
        "description": "Rock, paper, scissors for your dreams",
        "platforms": ["html"],
        "updated_at": "2026-12-09T22:11:02Z",
        "nsfw": 1,
        "url": "https://frozit.itch.io/chu-va-chi",
    }
    # An item with only an image gives no description.
    clinic = next(g for g in games if g["id"].endswith("monster-girl-clinic-demo"))
    assert clinic["description"] is None
    assert not any("price" in game or "$" in str(game) for game in games)


def test_parse_feed_refuses_a_document_type():
    with pytest.raises(ValueError):
        _ = parse_feed(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><rss/>')


def test_parse_data_gives_authors_tags_and_id():
    data = parse_data(_data("data_omission")["body"])
    assert data is not None
    assert data["developers"] == ["Arora"] and data["itch_id"] == 5324625
    assert "interactive-fiction" in data["tag_slugs"]
    assert parse_data(REMOVED["body"]) is None


def test_game_ids():
    assert game_id("https://Frozit.itch.io/chu-va-chi/") == "frozit/chu-va-chi"
    assert game_id("studio/game") == "studio/game"
    assert game_id("studio") == "" and game_id("https://itch.io/games") == ""
    assert data_url("studio/game") == "https://studio.itch.io/game/data.json"


def test_feed_games_are_kept_with_authors_and_tags(tmp_path):
    transport = _transport([PAGE1, PAGE2])
    ctx, _ = make_context(tmp_path, transport)
    _sweep(ItchSource(), ctx)
    feed_ids = {g["id"] for g in parse_feed(PAGE1) + parse_feed(PAGE2)}
    assert _ids(ctx) == feed_ids
    row = rows(
        ctx.catalog,
        "SELECT developers, tag_slugs, itch_id, nsfw FROM itch_games WHERE id = ?",
        ("aroracat/omission",),
    )[0]
    assert json.loads(row[0]) == ["Arora"] and "horror" in json.loads(row[1])
    assert row[2] == 5324625 and row[3] == 1
    columns = {r[1] for r in rows(ctx.catalog, "PRAGMA table_info(itch_games)")}
    assert not any("price" in column for column in columns)


def test_an_unchanged_game_reads_no_data_json(tmp_path):
    transport = _transport([PAGE1])
    ctx, clock = make_context(tmp_path, transport)
    source = ItchSource()
    _sweep(source, ctx)
    first = len(_data_reads(transport))
    assert first == len(parse_feed(PAGE1))
    clock.sleep(8 * 24 * 3600)
    _sweep(source, ctx)
    assert len(_data_reads(transport)) == first


def test_a_named_non_nsfw_game_is_kept(tmp_path):
    named = {
        "https://studio.itch.io/named/data.json": {
            "_status": 200,
            "body": {"title": "Named Game", "authors": [{"name": "Studio"}], "id": 9},
        }
    }
    transport = _transport([], named)
    ctx, clock = make_context(tmp_path, transport)
    ctx.catalog.upsert(
        "f95_threads",
        "thread_id",
        [{"thread_id": 5, "title": "T", "url": "u"}],
        "2026-01-01T00:00:00Z",
    )
    ctx.catalog.upsert_f95_details(
        5,
        1,
        "2026-01-01T00:00:00Z",
        {
            "status": "ok",
            "external_ids": {
                "itch": [
                    {"id": "studio/named", "url": "u"},
                    {"id": "studio", "url": "u"},
                    {"id": "studio/gone", "url": "u"},
                ]
            },
        },
    )
    assert named_game_ids(ctx.catalog) == {"studio/named", "studio/gone"}
    source = ItchSource()
    # Before the first sweep the fresh lane leaves named games to the sweep.
    fresh_step(source, ctx)
    assert not transport.requests
    _sweep(source, ctx)
    assert _ids(ctx) == {"studio/named"}
    for _ in range(2):
        clock.sleep(8 * 24 * 3600)
        _sweep(source, ctx)
    # Read again in each sweep, so it is not marked removed; nsfw stays 0.
    assert _ids(ctx) == {"studio/named"}
    assert rows(ctx.catalog, "SELECT nsfw FROM itch_games")[0] == (0,)


def test_a_removed_game_is_marked_after_two_sweeps(tmp_path):
    pages = [PAGE1]
    transport = _transport(pages)
    ctx, clock = make_context(tmp_path, transport)
    source = ItchSource()
    _sweep(source, ctx)
    gone = parse_feed(PAGE1)[0]["id"]
    # The game leaves the NSFW listing.
    pages[0] = PAGE1.replace(
        b"https://frozit.itch.io/chu-va-chi", b"https://x.itch.io/y"
    )
    clock.sleep(8 * 24 * 3600)
    _sweep(source, ctx)
    assert gone in _ids(ctx)
    clock.sleep(8 * 24 * 3600)
    _sweep(source, ctx)
    assert gone not in _ids(ctx)


def test_the_fresh_lane_stops_at_games_older_than_its_last_run(tmp_path):
    transport = _transport([PAGE1, PAGE2])
    ctx, _ = make_context(tmp_path, transport)
    source = ItchSource()
    fresh_step(source, ctx)  # before the first sweep: no feed read
    assert not transport.requests
    _sweep(source, ctx)
    ctx.state.put("itch", "updated_since", "2026-12-09T21:00:00Z")
    before = len(transport.requests)
    fresh_step(source, ctx)
    feed_reads = [r.url for r in transport.requests[before:] if "nsfw.xml" in r.url]
    # Page 1 holds games updated before 21:00, so page 2 is not read.
    assert feed_reads == ["https://itch.io/games/newest/nsfw.xml?page=1"]


def test_the_sweep_reads_named_games_a_few_per_step(tmp_path):
    ids = [f"studio/game-{n:03d}" for n in range(2 * NAMED_STEP + 5)]
    transport = _transport([], _named_data(ids))
    ctx, _ = make_context(tmp_path, transport)
    _name_games(ctx, ids)
    source = ItchSource()
    steps = 0
    while not background_step(source, ctx):
        steps += 1
    # One step ends the feed and reads a batch; then one step per batch.
    assert steps == 2
    assert _ids(ctx) == set(ids)
    assert len(_data_reads(transport)) == len(ids)
    assert ctx.state.get("itch", "named_read") == sorted(ids)
    assert ctx.state.get("itch", "sweep_named_after") is None


def test_the_sweep_goes_on_after_the_cursor_and_skips_404s(tmp_path):
    ids = [f"studio/game-{n:03d}" for n in range(NAMED_STEP + 3)]
    # The first game is unknown to itch.io (404) and never stored.
    transport = _transport([], _named_data(ids[1:]))
    ctx, _ = make_context(tmp_path, transport)
    _name_games(ctx, ids)
    source = ItchSource()
    assert background_step(source, ctx) is False
    assert ctx.state.get("itch", "sweep_named_after") == ids[NAMED_STEP - 1]
    assert background_step(source, ctx) is True
    # The 404 game was read once, not again after the first step.
    assert _data_reads(transport).count(data_url(ids[0])) == 1
    assert len(_data_reads(transport)) == len(ids)


def test_the_fresh_lane_reads_a_few_new_named_games_after_a_sweep(tmp_path):
    transport = _transport([])
    ctx, _ = make_context(tmp_path, transport)
    source = ItchSource()
    _sweep(source, ctx)
    assert ctx.state.get("itch", "named_read") == []
    new = [f"studio/new-{n:03d}" for n in range(FRESH_MAX_NAMED + 4)]
    _name_games(ctx, new)
    before = len(_data_reads(transport))
    fresh_step(source, ctx)
    first = _data_reads(transport)[before:]
    assert first == [data_url(i) for i in new[:FRESH_MAX_NAMED]]
    # All were 404s; they are kept as read, so the next check reads the rest only.
    fresh_step(source, ctx)
    second = _data_reads(transport)[before + len(first) :]
    assert second == [data_url(i) for i in new[FRESH_MAX_NAMED:]]
    fresh_step(source, ctx)
    assert len(_data_reads(transport)) == before + len(new)

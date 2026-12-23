# SPDX-License-Identifier: GPL-3.0-or-later
"""The builder's itch.io source over real answers in `fixtures/itch/`."""

import json
import os
from pathlib import Path

import pytest

from catalog_fakes import FakeTransport, json_response, make_context, rows
from catalog_server.config import PAUSE_SECONDS
from catalog_server.net import HttpStatusError, RateLimited, Response
from catalog_server.runner import background_step, fresh_step
from catalog_server.sources import STEPS, get_sources
from catalog_server.sources.itch import (
    FRESH_MAX_NAMED,
    GALLERY_BACKFILL_KEY,
    MAX_SCREENSHOTS,
    NAMED_STEP,
    ItchSource,
    data_url,
    gallery_revision,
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
        "created_at": "2026-12-02T00:46:23Z",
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


# --- fair collection: both paths take turns (synthetic feed and data.json) ---

UPDATED = "Wed, 09 Dec 2026 22:11:02 GMT"
CREATED = "Wed, 02 Dec 2026 00:46:23 GMT"


def _item(
    identity: str,
    updated: str = UPDATED,
    created: str | None = CREATED,
    platforms: tuple[str, ...] = ("windows",),
) -> str:
    creator, game = identity.split("/")
    made = f"<createDate>{created}</createDate>" if created else ""
    systems = "".join(f"<{name}>yes</{name}>" for name in platforms)
    return (
        f"<item><plainTitle>{game}</plainTitle>"
        + f"<imageurl>https://img.itch.zone/c/{game}.png</imageurl>"
        + f"<link>https://{creator}.itch.io/{game}</link><description>d</description>"
        + f"<pubDate>{CREATED}</pubDate>{made}<updateDate>{updated}</updateDate>"
        + f"<platforms>{systems}</platforms></item>"
    )


def _feed(items: list[str]) -> bytes:
    return (
        '<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>'
        + "".join(items)
        + "</channel></rss>"
    ).encode()


def _body(identity: str, shots: int = 2) -> dict:
    game = identity.split("/")[1]
    return {
        "title": game,
        "authors": [{"name": "Dev"}],
        "tags": ["romance"],
        "id": 7,
        "cover_image": f"https://img.itch.zone/c/{game}.png",
        "screenshots": [
            f"https://img.itch.zone/s/{game}-{n}.png" for n in range(shots)
        ],
    }


def _site(
    pages: list[bytes],
    data: dict[str, dict],
    statuses: dict[str, list[int]] | None = None,
    cut: bool = False,
) -> FakeTransport:
    """Feed pages by number, then an empty page (a 404 with `cut`); data.json bodies by game ID
    (404 for others). `statuses` answers a game ID or `page=N` with these
    statuses first."""
    queued = statuses if statuses is not None else {}
    transport = FakeTransport()

    def answer(request):
        url = request.url
        if "nsfw.xml" in url:
            key = f"page={url.rsplit('=', 1)[1]}"
        else:
            key = game_id(url.removesuffix("/data.json"))
        if queued.get(key):
            return json_response({}, queued[key].pop(0))
        if "nsfw.xml" in url:
            page = int(url.rsplit("=", 1)[1])
            if cut and page > len(pages):
                return Response(404, b"<!DOCTYPE HTML><html></html>", {})
            return Response(200, pages[page - 1] if page <= len(pages) else EMPTY, {})
        body = data.get(key)
        return json_response(
            body if body else {"errors": ["invalid game"]}, 200 if body else 404
        )

    transport.route(lambda request: True, answer)
    return transport


def _reads(transport, identity: str) -> int:
    return _data_reads(transport).count(data_url(identity))


def _restart(tmp_path, ctx, transport, clock):
    """A new builder process on the same files."""
    ctx.catalog.close()
    ctx.state.close()
    new_ctx, _ = make_context(tmp_path, transport, clock)
    return new_ctx


def _feed_pages(count: int, per_page: int = 2) -> tuple[list[bytes], list[str]]:
    ids = [[f"feed/game-{p:02d}-{n}" for n in range(per_page)] for p in range(count)]
    return [_feed([_item(i) for i in page]) for page in ids], [
        i for page in ids for i in page
    ]


def test_named_games_get_turns_during_a_long_feed(tmp_path):
    pages, feed_ids = _feed_pages(40)
    named = [f"studio/named-{n:02d}" for n in range(2 * NAMED_STEP)]
    transport = _site(pages, {i: _body(i) for i in named + feed_ids})
    ctx, _ = make_context(tmp_path, transport)
    _name_games(ctx, named)
    source = ItchSource()
    for _ in range(4):
        assert background_step(source, ctx) is False
    # Feed page, named batch, feed page, named batch: the feed is far from done.
    assert ctx.state.get("itch", "sweep_feed_done") is None
    assert ctx.state.get("itch", "sweep_page") == 3
    assert set(named) <= _ids(ctx)
    _sweep(source, ctx)
    assert _ids(ctx) == set(named + feed_ids)
    assert len(_data_reads(transport)) == len(named) + len(feed_ids)


def test_a_restart_keeps_a_404_and_leaves_the_paused_game_pending(tmp_path):
    ids = ["studio/a", "studio/b", "studio/c"]
    # a: unknown to itch.io; b: three 429s in a row pause the source.
    transport = _site([], {i: _body(i) for i in ids[1:]}, {"studio/b": [429] * 3})
    ctx, clock = make_context(tmp_path, transport)
    _name_games(ctx, ids)
    source = ItchSource()
    with pytest.raises(RateLimited):
        background_step(source, ctx)
    assert ctx.state.source_status("itch")["sweep_completed_at"] is None
    ctx = _restart(tmp_path, ctx, transport, clock)
    sent = len(transport.requests)
    # Restarted during the pause: neither path sends a request.
    with pytest.raises(RateLimited):
        background_step(source, ctx)
    ctx.state.put("itch", "updated_since", "2026-12-01T00:00:00Z")
    with pytest.raises(RateLimited):
        fresh_step(source, ctx)
    assert len(transport.requests) == sent
    clock.sleep(PAUSE_SECONDS)
    ctx.state.put("itch", "updated_since", None)
    assert background_step(source, ctx) is True
    assert _reads(transport, "studio/a") == 1
    assert _reads(transport, "studio/b") == 4 and _reads(transport, "studio/c") == 1
    assert _ids(ctx) == {"studio/b", "studio/c"}
    assert ctx.state.source_status("itch")["sweep_completed_at"] is not None


def test_a_named_game_behind_the_cursor_is_read_on_the_next_pass(tmp_path):
    pages, feed_ids = _feed_pages(10)
    named = [f"studio/b-{n:03d}" for n in range(NAMED_STEP + 5)]
    early = "aaa/early"
    transport = _site(pages, {i: _body(i) for i in [*named, *feed_ids, early]})
    ctx, _ = make_context(tmp_path, transport)
    _name_games(ctx, named)
    source = ItchSource()
    background_step(source, ctx)  # feed
    background_step(source, ctx)  # named, first batch
    assert ctx.state.get("itch", "sweep_named_after") == named[NAMED_STEP - 1]
    _name_games(ctx, [early], thread_id=6)
    background_step(source, ctx)  # feed
    background_step(source, ctx)  # named: the rest after the cursor
    assert _reads(transport, early) == 0
    assert set(named) <= _ids(ctx)
    background_step(source, ctx)  # feed
    background_step(source, ctx)  # named: the next pass starts at the front
    assert _reads(transport, early) == 1
    _sweep(source, ctx)
    assert all(_reads(transport, i) == 1 for i in [*named, early])


def test_a_game_on_both_paths_is_read_once_and_keeps_both(tmp_path):
    for first in ("feed", "named"):
        folder = tmp_path / first
        folder.mkdir()
        shared = "dev/shared"
        transport = _site([_feed([_item(shared)])], {shared: _body(shared)})
        ctx, _ = make_context(folder, transport)
        _name_games(ctx, [shared])
        ctx.state.put("itch", "sweep_turn", first)
        _sweep(ItchSource(), ctx)
        assert _reads(transport, shared) == 1, first
        row = rows(
            ctx.catalog,
            "SELECT nsfw, developers, created_at, platforms FROM itch_games",
        )
        assert row == [(1, '["Dev"]', "2026-12-02T00:46:23Z", '["windows"]')]


def test_a_replayed_page_counts_each_game_once(tmp_path):
    games = ["feed/a", "feed/b", "feed/c"]
    named = "studio/n"
    transport = _site(
        [_feed([_item(i) for i in games])],
        {i: _body(i) for i in [*games, named]},
        {"feed/b": [429] * 3},
    )
    ctx, clock = make_context(tmp_path, transport)
    _name_games(ctx, [named])
    source = ItchSource()
    with pytest.raises(RateLimited):
        background_step(source, ctx)  # the feed's turn; b pauses the page
    assert "feed/a" in _ids(ctx) and ctx.state.get("itch", "sweep_page") is None
    ctx = _restart(tmp_path, ctx, transport, clock)
    clock.sleep(PAUSE_SECONDS)
    # The turn was saved before the page: the named game goes first.
    background_step(source, ctx)
    assert _reads(transport, named) == 1 and _reads(transport, "feed/c") == 0
    _sweep(source, ctx)
    assert _reads(transport, "feed/a") == 1 and _reads(transport, "feed/c") == 1
    stats = ctx.state.get("itch", "sweep_stats")
    # Each game counts once although page 1 was interrupted; the finished
    # sweep's report keeps its counts until the next sweep.
    assert stats["feed"]["outcomes"] == {"ok": 3} and stats["completed"] is True
    assert stats["feed"]["pages"] == 1 and stats["named"]["attempts"] == 1


def test_a_failed_detail_read_keeps_the_stored_authors(tmp_path):
    game = "feed/a"
    data = {game: _body(game)}
    pages = [_feed([_item(game)])]
    transport = _site(pages, data)
    ctx, clock = make_context(tmp_path, transport)
    source = ItchSource()
    _sweep(source, ctx)
    # The game changes, and its data.json now gives 404.
    pages[0] = _feed([_item(game, updated="Thu, 10 Dec 2026 10:00:00 GMT")])
    del data[game]
    clock.sleep(8 * 24 * 3600)
    _sweep(source, ctx)
    row = rows(
        ctx.catalog, "SELECT developers, tag_slugs, itch_id, updated_at FROM itch_games"
    )
    assert row == [('["Dev"]', '["romance"]', 7, "2026-12-10T10:00:00Z")]
    assert ctx.state.itch_gallery()[game][1] == [
        "https://img.itch.zone/s/a-0.png",
        "https://img.itch.zone/s/a-1.png",
    ]


def test_removals_wait_until_both_paths_complete(tmp_path):
    pages = [_feed([_item("feed/x")])]
    named = "studio/named"
    statuses: dict[str, list[int]] = {}
    transport = _site(
        pages, {i: _body(i) for i in ["feed/x", "feed/y", named]}, statuses
    )
    ctx, clock = make_context(tmp_path, transport)
    _name_games(ctx, [named])
    source = ItchSource()
    _sweep(source, ctx)
    pages[0] = _feed([_item("feed/y")])  # x leaves the listing
    clock.sleep(8 * 24 * 3600)
    _sweep(source, ctx)
    assert {"feed/x", named} <= _ids(ctx)
    clock.sleep(8 * 24 * 3600)
    statuses[named] = [429] * 3
    ctx.state.put("itch", "sweep_turn", "feed")
    background_step(source, ctx)  # the whole feed (one page)
    with pytest.raises(RateLimited):
        background_step(source, ctx)  # the named game pauses the sweep
    # The feed is done, the named path is not: nothing is marked removed.
    assert {"feed/x", named} <= _ids(ctx)
    clock.sleep(PAUSE_SECONDS)
    _sweep(source, ctx)
    assert "feed/x" not in _ids(ctx) and {named, "feed/y"} <= _ids(ctx)


def test_a_403_stops_both_paths_at_once(tmp_path):
    named = "studio/n"
    transport = _site(
        [_feed([_item("feed/a")])], {named: _body(named)}, {"page=1": [403]}
    )
    ctx, clock = make_context(tmp_path, transport)
    _name_games(ctx, [named])
    source = ItchSource()
    with pytest.raises(RateLimited, match="403"):
        background_step(source, ctx)
    assert len(transport.requests) == 1  # no retry
    ctx.state.put("itch", "updated_since", "2026-12-01T00:00:00Z")
    for step in (background_step, fresh_step):
        with pytest.raises(RateLimited):
            step(source, ctx)
    assert len(transport.requests) == 1
    assert ctx.state.get("itch", "sweep_stats")["stopped"] == "refused (HTTP 403)"
    clock.sleep(PAUSE_SECONDS)
    ctx.state.put("itch", "updated_since", None)
    _sweep(source, ctx)
    assert _ids(ctx) == {"feed/a", named}


def test_the_status_report_shows_both_paths_without_links(tmp_path, capsys):
    from catalog_server.__main__ import main

    pages, feed_ids = _feed_pages(5)
    named = ["studio/gone", "studio/kept", "studio/paused"]
    transport = _site(
        pages,
        {i: _body(i) for i in [*feed_ids, "studio/kept", "studio/paused"]},
        {"studio/paused": [429] * 3},
    )
    ctx, _ = make_context(tmp_path, transport)
    _name_games(ctx, named)
    source = ItchSource()
    background_step(source, ctx)  # one feed page
    with pytest.raises(RateLimited):
        background_step(source, ctx)  # named: a 404, a read, then a pause
    ctx.catalog.close()
    ctx.state.close()
    assert main(["--data-dir", str(tmp_path), "status"]) == 0
    report = json.loads(capsys.readouterr().out)
    itch = report["sources"]["itch"]["state"]
    stats = itch["sweep_stats"]
    assert stats["feed"]["pages"] == 1 and stats["feed"]["attempts"] == 3
    assert stats["feed"]["outcomes"] == {"ok": 2}
    assert "done" not in stats["feed"] and stats["feed"]["last_progress_at"]
    # Reads tried, not HTTP requests: the 429 retries are in the request log.
    assert stats["named"]["attempts"] == 3
    assert stats["named"]["outcomes"] == {"missing": 1, "ok": 1}
    assert stats["named"]["pending"] == 1  # only the paused game remains
    assert stats["stopped"] == "rate limited (HTTP 429)"
    assert report["pauses"]["itch"]["reason"] == "rate limited (HTTP 429)"
    # Counts and reasons only: no game links, and no game IDs in the report.
    text = json.dumps(stats)
    assert "://" not in text and "studio/" not in text and "feed/" not in text
    assert "://" not in json.dumps(itch)


# --- public metadata: screenshots, platforms and dates ---


def test_parse_data_keeps_safe_screenshots_in_order_without_the_cover():
    real = parse_data(_data("data_chu_va_chi")["body"])
    assert real is not None
    raw = _data("data_chu_va_chi")["body"]["screenshots"]
    assert real["screenshots"] == raw[:MAX_SCREENSHOTS]
    assert real["cover_url"] not in real["screenshots"]
    edge = parse_data(_data("data_edge_cases")["body"])
    assert edge is not None
    shots = edge["screenshots"]
    assert shots[:2] == [
        "https://img.itch.zone/aW1hZ2UvMS8x.png/347x500/first.png",
        "https://img.itch.zone/aW1hZ2UvMS80.gif/original/second.gif",
    ]
    assert len(shots) == MAX_SCREENSHOTS and len(set(shots)) == len(shots)
    assert shots[-1] == f"https://img.itch.zone/more/{MAX_SCREENSHOTS - 3:02d}.png"
    assert all(url.startswith("https://img.itch.zone/") for url in shots)
    assert edge["cover_url"] not in shots
    # No version, date or other field is taken from data.json.
    assert set(edge) == {
        "itch_id",
        "title",
        "developers",
        "tag_slugs",
        "cover_url",
        "screenshots",
    }
    for missing in ({"title": "T"}, {"title": "T", "screenshots": "x"}):
        found = parse_data(missing)
        assert found is not None and found["screenshots"] == []


def test_parse_feed_keeps_platforms_and_dates_and_skips_bad_ones():
    games = {
        game["id"]: game
        for game in parse_feed((ITCH / "nsfw_feed_edge_cases.xml").read_bytes())
    }
    assert set(games) == {"studio/no-dates", "studio/bad-dates", "studio/all-systems"}
    no_dates = games["studio/no-dates"]
    assert (no_dates["created_at"], no_dates["updated_at"]) == (None, None)
    assert no_dates["platforms"] == ["windows"] and no_dates["cover_url"] is None
    bad = games["studio/bad-dates"]
    assert (bad["created_at"], bad["updated_at"], bad["platforms"]) == (None, None, [])
    full = games["studio/all-systems"]
    assert full["platforms"] == ["windows", "linux", "osx", "android", "html"]
    assert full["created_at"] == "2026-01-05T10:00:00Z"
    assert full["updated_at"] == "2026-01-06T11:30:00Z"
    assert not any("version" in key for game in games.values() for key in game)


def test_a_sweep_stores_dates_and_stages_screenshots_outside_the_catalog(tmp_path):
    game = "feed/a"
    transport = _site(
        [_feed([_item(game, platforms=("windows", "linux"))])], {game: _body(game, 3)}
    )
    ctx, _ = make_context(tmp_path, transport)
    _sweep(ItchSource(), ctx)
    row = rows(
        ctx.catalog,
        "SELECT created_at, updated_at, platforms, cover_url FROM itch_games",
    )
    assert row == [
        (
            "2026-12-02T00:46:23Z",
            "2026-12-09T22:11:02Z",
            '["windows", "linux"]',
            "https://img.itch.zone/c/a.png",
        )
    ]
    shots = [f"https://img.itch.zone/s/a-{n}.png" for n in range(3)]
    # The gallery binds to the digest of its links, stored on the core row.
    assert ctx.state.itch_gallery() == {game: (gallery_revision(shots), shots)}
    assert rows(ctx.catalog, "SELECT asset_revision FROM itch_games") == [
        (gallery_revision(shots),)
    ]
    columns = {r[1] for r in rows(ctx.catalog, "PRAGMA table_info(itch_games)")}
    assert "created_at" in columns
    assert not any("screenshot" in c or "version" in c for c in columns)
    tables = {r[0] for r in rows(ctx.catalog, "SELECT name FROM sqlite_master")}
    assert "itch_gallery" not in tables and "sweep_outcomes" not in tables


def test_a_listing_without_channels_sends_no_version_or_file_request(tmp_path):
    game = "feed/a"
    transport = _site([_feed([_item(game)])], {game: _body(game)})
    ctx, _ = make_context(tmp_path, transport)
    _sweep(ItchSource(), ctx)
    urls = [request.url for request in transport.requests]
    assert all(url.endswith("/data.json") or "nsfw.xml" in url for url in urls)
    assert not any(
        word in url
        for url in urls
        for word in ("upload", "channel", "download", "purchase", "build")
    )


def test_an_unchanged_game_is_neither_read_nor_staged_again(tmp_path):
    games = ["feed/a", "feed/b"]
    transport = _site([_feed([_item(i) for i in games])], {i: _body(i) for i in games})
    ctx, clock = make_context(tmp_path, transport)
    source = ItchSource()
    _sweep(source, ctx)
    staged = rows(ctx.state, "SELECT game_id, revision, observed_at FROM itch_gallery")
    reads = len(_data_reads(transport))
    clock.sleep(8 * 24 * 3600)
    _sweep(source, ctx)
    assert len(_data_reads(transport)) == reads == 2
    assert (
        rows(ctx.state, "SELECT game_id, revision, observed_at FROM itch_gallery")
        == staged
    )
    assert ctx.state.get("itch", "sweep_stats")["feed"]["outcomes"] == {"unchanged": 2}


# --- staged screenshots for their later delivery (change 7) ---

STAGED_FIXTURE = ITCH / "staged_gallery.json"


def _staging_run(tmp_path):
    """Two sweeps over synthetic games with stable IDs: feed games with and
    without screenshots, a named game outside the feed, and an update that
    brings new screenshots or none."""
    pages = [
        _feed(
            [
                _item("alpha/first", updated="Tue, 01 Dec 2026 10:00:00 GMT"),
                _item("alpha/no-shots", updated="Tue, 01 Dec 2026 11:00:00 GMT"),
                _item("beta/updated", updated="Tue, 01 Dec 2026 12:00:00 GMT"),
                _item("beta/emptied", updated="Tue, 01 Dec 2026 13:00:00 GMT"),
            ]
        )
    ]
    data = {
        "alpha/first": _body("alpha/first", 3),
        "alpha/no-shots": _body("alpha/no-shots", 0),
        "beta/updated": _body("beta/updated", 2),
        "beta/emptied": _body("beta/emptied", 1),
        "gamma/named": _body("gamma/named", 2),
    }
    transport = _site(pages, data)
    ctx, clock = make_context(tmp_path, transport)
    _name_games(ctx, ["gamma/named"])
    source = ItchSource()
    _sweep(source, ctx)
    pages[0] = _feed(
        [
            _item("beta/updated", updated="Wed, 09 Dec 2026 09:00:00 GMT"),
            _item("beta/emptied", updated="Wed, 09 Dec 2026 10:00:00 GMT"),
            _item("alpha/first", updated="Tue, 01 Dec 2026 10:00:00 GMT"),
            _item("alpha/no-shots", updated="Tue, 01 Dec 2026 11:00:00 GMT"),
        ]
    )
    data["beta/updated"] = {
        **_body("beta/updated"),
        "screenshots": [
            f"https://img.itch.zone/s/updated-v2-{n}.png" for n in range(2)
        ],
    }
    data["beta/emptied"] = _body("beta/emptied", 0)
    clock.sleep(8 * 24 * 3600)
    _sweep(source, ctx)
    return ctx


def test_the_staged_screenshot_fixture_matches_the_builder(tmp_path):
    ctx = _staging_run(tmp_path)
    staged = {
        "_note": "Synthetic: itch screenshot links as the builder stages them in "
        + "state.sqlite (itch_gallery) for their later delivery. Rewrite with "
        + "WLIB_UPDATE_ITCH_STAGED=1 pytest tests/test_catalog_itch.py.",
        "games": [
            {"game_id": game_id_, "revision": revision, "screenshots": shots}
            for game_id_, (revision, shots) in ctx.state.itch_gallery().items()
        ],
    }
    if os.environ.get("WLIB_UPDATE_ITCH_STAGED") == "1":
        STAGED_FIXTURE.write_text(json.dumps(staged, indent=2) + "\n", encoding="utf-8")
    assert staged == json.loads(STAGED_FIXTURE.read_text(encoding="utf-8"))
    by_id = {game["game_id"]: game for game in staged["games"]}
    # No screenshots, nothing staged; an update without any keeps the old ones.
    assert "alpha/no-shots" not in by_id
    for game in staged["games"]:
        assert game["revision"] == gallery_revision(game["screenshots"])
    assert by_id["beta/updated"]["screenshots"][0].endswith("updated-v2-0.png")
    # A game that only a forum post names (no feed date) binds too.
    assert by_id["gamma/named"]["revision"] == gallery_revision(
        by_id["gamma/named"]["screenshots"]
    )


def test_the_published_snapshot_keeps_dates_and_leaves_staged_state_out(tmp_path):
    import lzma
    import sqlite3

    from catalog_server.groups import rebuild_groups
    from catalog_server.snapshot import build_snapshot
    from core.catalog_discover import build_index

    (tmp_path / "data").mkdir()
    ctx = _staging_run(tmp_path / "data")
    rebuild_groups(ctx.catalog)
    snapshot = build_snapshot(
        ctx.catalog, str(tmp_path / "out"), "2026-12-18T00:00:00Z"
    )
    raw = lzma.decompress(open(snapshot.path, "rb").read())
    # Not one staged screenshot link and no builder state is in the file.
    assert b"img.itch.zone/s/" not in raw and b"sweep_named_after" not in raw
    db = tmp_path / "check.sqlite"
    db.write_bytes(raw)
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    tables = {
        r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert not tables & {"itch_gallery", "sweep_outcomes", "kv", "request_log", "runs"}
    found = conn.execute(
        "SELECT id, platforms, created_at, updated_at FROM itch_games ORDER BY id"
    ).fetchall()
    assert found[0] == (
        "alpha/first",
        '["windows"]',
        "2026-12-02T00:46:23Z",
        "2026-12-01T10:00:00Z",
    )
    assert ("gamma/named", "[]", None, None) in found
    # The columns the app reads today are all there.
    assert conn.execute(
        "SELECT id, title, developers, cover_url, updated_at FROM itch_games "
        + "WHERE removed_at IS NULL"
    ).fetchall()
    conn.close()
    result = build_index(db, tmp_path / "index.sqlite")
    assert result.entries >= 5


def test_a_multiday_backlog_replay_moves_both_paths_through_pauses(tmp_path):
    """A first sweep like the December 18 one: a long feed, many named games,
    404s and 429 runs that pause the source for 6 hours, with no real site."""
    from catalog_server.net import BudgetExhausted

    pages, feed_ids = _feed_pages(60, per_page=3)
    named = [f"named/game-{n:03d}" for n in range(100)]
    missing = set(named[::10])  # 404s
    data = {i: _body(i) for i in feed_ids + named if i not in missing}
    # Three 429s in a row on these games: each pauses the source.
    statuses = {i: [429] * 3 for i in feed_ids[7::15] + named[3::20]}
    transport = _site(pages, data, statuses)
    ctx, clock = make_context(tmp_path, transport)
    _name_games(ctx, named)
    source = ItchSource()
    started = clock()
    pauses: list[tuple[float, float, str]] = []  # start, end, path that paused
    order: list[str] = []  # the path that progressed, per step

    def progress() -> tuple[int, int]:
        page = ctx.state.get("itch", "sweep_page", 1)
        named_done = len(
            ctx.state.outcomes(
                "itch", ctx.state.get("itch", "sweep_started_at") or "", "named"
            )
        )
        return (page if isinstance(page, int) else 1, named_done)

    named_at_end = None
    expect: str | None = None  # the path that must move first after a pause
    checked = 0
    for _ in range(2000):
        before = progress()
        done = paused = False
        try:
            done = background_step(source, ctx)
        except RateLimited:
            paused = True
        except BudgetExhausted:
            clock.sleep(600)
            continue
        after = progress() if not done else (before[0] + 1, before[1])
        moved = []
        if after[0] != before[0]:
            moved.append("feed")
        if after[1] != before[1]:
            moved.append("named")
        order.extend(moved)
        if expect is not None and moved and not paused:
            if before[1] < len(named) and not ctx.state.get("itch", "sweep_feed_done"):
                assert moved[0] == expect
                checked += 1
            expect = None
        if paused:
            turn = ctx.state.get("itch", "sweep_turn")
            end = ctx.pacer.pause_end("itch")
            assert end is not None
            pauses.append((clock(), end, str(turn)))
            # Both paths had work: the saved turn names the other path.
            expect = turn if isinstance(turn, str) else None
            clock.sleep(end - clock() + 1)
        if done:
            named_at_end = before[1]
            break
    else:
        raise AssertionError("the sweep did not finish")
    # It took days of 6-hour pauses, and the named games were all done long
    # before the feed ended.
    assert len(pauses) == len(statuses)
    assert clock() - started > 3 * 24 * 3600
    assert named_at_end == len(named)
    assert order[:2] == ["feed", "named"]
    assert checked >= 3
    # No request went out during a pause.
    times = ctx.state.request_times("itch", 0)
    for start, end, _path in pauses:
        assert not [t for t in times if start < t < end]
    # Every game is stored once; each 404 was read once and counted once.
    assert _ids(ctx) == set(feed_ids) | (set(named) - missing)
    assert all(_reads(transport, i) == 1 for i in missing)
    assert all(_reads(transport, i) == 4 for i in statuses)
    stats = ctx.state.get("itch", "sweep_stats")
    assert stats["named"]["outcomes"] == {
        "ok": len(named) - len(missing),
        "missing": len(missing),
    }
    assert stats["feed"]["outcomes"] == {"ok": len(feed_ids)}
    assert stats["feed"]["pages"] == 60 and stats["completed"] is True
    assert ctx.state.source_status("itch")["sweep_completed_at"] is not None


def test_restart_during_pause_preserves_turn_and_unfinished_feed_rows(tmp_path):
    games = ["feed/first", "feed/paused", "feed/last"]
    named = "studio/linked"
    pages = [_feed([_item(i) for i in games])]
    transport = _site(pages, {i: _body(i) for i in [*games, named]}, {games[1]: [403]})
    ctx, clock = make_context(tmp_path, transport)
    _name_games(ctx, [named])
    source = ItchSource()
    with pytest.raises(RateLimited):
        background_step(source, ctx)
    # Games shift out of the listing while the site is unavailable.
    pages[0] = _feed([_item(games[0])])
    ctx = _restart(tmp_path, ctx, transport, clock)
    with pytest.raises(RateLimited):
        background_step(source, ctx)
    assert ctx.state.get("itch", "sweep_turn") == "named"
    assert "://" not in json.dumps(ctx.state.items("itch"))
    clock.sleep(PAUSE_SECONDS)
    assert not background_step(source, ctx)
    assert _reads(transport, named) == 1
    _sweep(source, ctx)
    assert _ids(ctx) == {*games, named}
    assert [_reads(transport, i) for i in games] == [1, 2, 1]
    assert ctx.state.get("itch", "sweep_stats")["feed"]["outcomes"] == {"ok": 3}


def test_sparse_duplicate_feed_rows_keep_evidence_and_read_details_once(tmp_path):
    game = "feed/shared"
    item = _item(game, created="Wed, 02 Dec 2026 02:46:23 +0200")
    pages = [_feed([item, item])]
    data = {game: _body(game)}
    transport = _site(pages, data)
    ctx, clock = make_context(tmp_path, transport)
    source = ItchSource()
    _sweep(source, ctx)
    assert _reads(transport, game) == 1
    clock.sleep(8 * 24 * 3600)
    pages[0] = _feed(
        [
            "<item><plainTitle>Updated</plainTitle><link>https://feed.itch.io/shared</link><updateDate>Thu, 10 Dec 2026 10:00:00 GMT</updateDate></item>"
        ]
    )
    del data[game]
    _sweep(source, ctx)
    assert rows(
        ctx.catalog,
        "SELECT title, created_at, platforms, cover_url, description FROM itch_games",
    ) == [
        (
            "Updated",
            "2026-12-02T00:46:23Z",
            '["windows"]',
            "https://img.itch.zone/c/shared.png",
            "d",
        )
    ]


def test_named_miss_does_not_hide_feed_game_or_remove_linked_game(tmp_path):
    game = "studio/linked"
    pages = [_feed([_item(game)])]
    data = {game: _body(game)}
    transport = _site(pages, data, {game: [404]})
    ctx, clock = make_context(tmp_path, transport)
    _name_games(ctx, [game])
    ctx.state.put("itch", "sweep_turn", "named")
    source = ItchSource()
    _sweep(source, ctx)
    assert _reads(transport, game) == 2 and game in ctx.state.itch_gallery()
    pages[0] = _feed([_item("feed/other")])
    del data[game]
    for _ in range(2):
        clock.sleep(8 * 24 * 3600)
        _sweep(source, ctx)
    assert game in _ids(ctx)


def test_failed_detail_is_reported_without_game_url_and_can_resume(tmp_path, caplog):
    from catalog_server.runner import run_source

    game = "studio/private"
    transport = _site([], {game: _body(game)}, {game: [503] * 3})
    ctx, _ = make_context(tmp_path, transport)
    _name_games(ctx, [game])
    result = run_source(ItchSource(), ctx)
    assert result.status == "error" and "503" in result.detail
    assert data_url(game) not in result.detail + caplog.text
    stats = ctx.state.get("itch", "sweep_stats")
    assert stats["named"]["failures"] == 1 and stats["stopped"] == "HTTP 503"
    _sweep(ItchSource(), ctx)
    assert game in _ids(ctx)


def test_fresh_reads_share_named_outcomes_with_unfinished_sweep(tmp_path):
    game, missing = "studio/game", "studio/missing"
    pages = [_feed([_item("feed/one")]), _feed([_item(game)])]
    transport = _site(pages, {game: _body(game)})
    ctx, _ = make_context(tmp_path, transport)
    ctx.state.put("itch", "named_read", [])
    ctx.state.put("itch", "updated_since", "2026-12-01T00:00:00Z")
    source = ItchSource()
    assert not background_step(source, ctx)
    _name_games(ctx, [game, missing])
    fresh_step(source, ctx)
    _sweep(source, ctx)
    assert _reads(transport, game) == _reads(transport, missing) == 1
    assert rows(
        ctx.catalog, "SELECT nsfw FROM itch_games WHERE id = 'studio/game'"
    ) == [(1,)]


def test_upgrade_resumes_legacy_sweep_from_saved_page(tmp_path):
    game = "studio/linked"
    pages = [EMPTY] * 91 + [_feed([_item("feed/new")])]
    transport = _site(pages, {game: _body(game)})
    ctx, clock = make_context(tmp_path, transport)
    _name_games(ctx, [game])
    started = "2026-12-11T00:00:00Z"
    ctx.state.put("itch", "sweep_started_at", started)
    ctx.state.put("itch", "sweep_page", 92)
    ctx.pacer.pause("itch", "rate limited (HTTP 429)")
    ctx = _restart(tmp_path, ctx, transport, clock)
    source = ItchSource()
    with pytest.raises(RateLimited):
        background_step(source, ctx)
    assert not transport.requests
    clock.sleep(PAUSE_SECONDS)
    assert not background_step(source, ctx)
    assert transport.requests[0].url.endswith("?page=92")
    assert not background_step(source, ctx)
    assert game in _ids(ctx)
    assert ctx.state.get("itch", "sweep_stats")["generation"] == started
    assert ctx.state.get("itch", "sweep_page") == 93


class _Bucket:
    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def put_file(self, key, path, content_type, cache_control):
        with open(path, "rb") as handle:
            self.objects[key] = handle.read()

    def put_bytes(self, key, data, content_type, cache_control):
        self.objects[key] = data

    def list_keys(self, prefix):
        return [key for key in self.objects if key.startswith(prefix)]

    def delete(self, key):
        del self.objects[key]

    def get_bytes(self, key):
        return self.objects.get(key)


class _Body:
    def __init__(self, data: bytes):
        self.data, self.at = data, 0

    def read(self, amt=None):
        end = len(self.data) if amt is None else self.at + amt
        chunk, self.at = self.data[self.at : end], min(end, len(self.data))
        return chunk

    def close(self):
        pass


def test_itch_json_reaches_lookup_through_the_optional_package(tmp_path, monkeypatch):
    """A synthetic data.json answer goes through collection, publication with
    a gallery package, verified install and lookup, without the app ever
    contacting itch.io."""
    from catalog_server.runner import RunResult, publish_cycle
    from core.catalog import CatalogClient
    from core.catalog_packages import gallery_references

    game, sibling = "feed/a", "feed/b"
    transport = _site(
        [_feed([_item(game), _item(sibling)])],
        {game: _body(game, 3), sibling: _body(sibling, 0)},
    )
    (tmp_path / "builder").mkdir()
    ctx, _ = make_context(tmp_path / "builder", transport)
    _sweep(ItchSource(), ctx)
    builder_requests = len(transport.requests)

    bucket = _Bucket()
    result = publish_cycle(
        ctx.catalog,
        ctx.state,
        RunResult(run_id=ctx.state.start_run("2026-12-18T00:00:00Z")),
        storage=bucket,
        work_dir=str(tmp_path / "work"),
        now=lambda: "2026-12-18T05:00:00Z",
        force_publish=False,
        report=None,
    )
    manifest = result.manifest
    assert manifest is not None and len(manifest["packages"]) == 1
    assert manifest["packages"][0]["rows"] == 1  # the sibling has no screenshots

    app_requests: list[str] = []

    def opener(url, headers):
        app_requests.append(url)
        return _Body(bucket.objects[url.removeprefix("https://cdn.test/")])

    monkeypatch.setenv("WLIB_CATALOG_MANIFEST_URL", "https://cdn.test/v1/manifest.json")
    data_dir = str(tmp_path / "app")
    client = CatalogClient(
        data_dir, app_version="test", opener=opener, optional_enabled=lambda: True
    )
    outcome = client.check()
    assert outcome["updated"] is True
    assert outcome["optional"] == {"success": True, "installed": ["gallery"]}

    found = gallery_references(data_dir, "itch", [game, sibling, "other/game"])
    assert list(found) == [game]
    assert [ref["url"] for ref in found[game]] == [
        f"https://img.itch.zone/s/a-{n}.png" for n in range(3)
    ]
    assert {(ref["provider"], ref["listing_id"]) for ref in found[game]} == {
        ("itch", game)
    }

    client.remove_packages()
    assert gallery_references(data_dir, "itch", [game]) == {}
    # The core still answers for both listings.
    import sqlite3

    conn = sqlite3.connect(f"file:{client.catalog_path}?mode=ro", uri=True)
    assert conn.execute("SELECT id FROM itch_games ORDER BY id").fetchall() == [
        (game,),
        (sibling,),
    ]
    conn.close()
    # The app fetched only the catalog's own files; itch.io saw no request
    # after the builder's sweep.
    assert all(url.startswith("https://cdn.test/v1/") for url in app_requests)
    assert len(transport.requests) == builder_requests


def test_galleries_staged_under_the_feed_date_move_to_the_digest_once(tmp_path):
    ctx, _ = make_context(tmp_path, FakeTransport())
    ctx.catalog.upsert(
        "itch_games",
        "id",
        [
            {"id": f"studio/{name}", "title": name, "url": "u", "updated_at": day}
            for name, day in (
                ("current", "2026-12-01T00:00:00Z"),
                ("moved", "2026-12-05T00:00:00Z"),
            )
        ],
        "2026-12-10T00:00:00Z",
    )
    shots = ["https://img.itch.zone/s/one.png", "https://img.itch.zone/s/two.png"]
    # Staged by an older builder: revision = the feed date at the read.
    ctx.state.put_itch_gallery(
        "studio/current", "2026-12-01T00:00:00Z", shots, "2026-12-10T00:00:00Z"
    )
    ctx.state.put_itch_gallery(
        "studio/moved", "2026-12-02T00:00:00Z", shots, "2026-12-10T00:00:00Z"
    )
    source = ItchSource()
    source._backfill_gallery_revisions(ctx)  # pyright: ignore[reportPrivateUsage]
    digest = gallery_revision(shots)
    assert rows(
        ctx.catalog, "SELECT id, asset_revision FROM itch_games ORDER BY id"
    ) == [("studio/current", digest), ("studio/moved", None)]
    staged = ctx.state.itch_gallery()
    assert staged["studio/current"] == (digest, shots)
    # The core moved on since that read: it waits for the next read.
    assert staged["studio/moved"][0] == "2026-12-02T00:00:00Z"
    assert ctx.state.get("itch", GALLERY_BACKFILL_KEY) == "1"
    # Once only: a later run changes nothing.
    ctx.state.put_itch_gallery(
        "studio/moved", "2026-12-05T00:00:00Z", shots, "2026-12-11T00:00:00Z"
    )
    source._backfill_gallery_revisions(ctx)  # pyright: ignore[reportPrivateUsage]
    assert ctx.state.itch_gallery()["studio/moved"][0] == "2026-12-05T00:00:00Z"


# --- the feed's page limit ---


def test_a_404_after_the_last_page_ends_the_feed(tmp_path):
    pages, feed_ids = _feed_pages(2)
    named = "studio/named"
    transport = _site(pages, {i: _body(i) for i in [*feed_ids, named]}, cut=True)
    ctx, _ = make_context(tmp_path, transport)
    _name_games(ctx, [named])
    _sweep(ItchSource(), ctx)
    assert _ids(ctx) == {*feed_ids, named}
    stats = ctx.state.get("itch", "sweep_stats")
    assert stats["completed"] is True and stats["stopped"] is None
    assert stats["feed"]["cut"] is True and "failures" not in stats["feed"]
    # The fresh lane works from now on, and the next sweep starts clean.
    assert ctx.state.get("itch", "updated_since") is not None
    assert ctx.state.get("itch", "sweep_feed_cut") is None


def test_a_sweep_stuck_on_the_404_page_goes_on(tmp_path):
    """The state an older builder left: page cursor past the last page, and
    statistics without the check path."""
    pages, feed_ids = _feed_pages(2)
    transport = _site(pages, {i: _body(i) for i in feed_ids}, cut=True)
    ctx, _ = make_context(tmp_path, transport)
    source = ItchSource()
    background_step(source, ctx)
    background_step(source, ctx)
    stats = ctx.state.get("itch", "sweep_stats")
    del stats["check"]
    ctx.state.put("itch", "sweep_stats", stats)
    assert ctx.state.get("itch", "sweep_page") == 3
    assert background_step(source, ctx) is True


def test_a_404_for_the_first_page_is_an_error(tmp_path):
    ctx, _ = make_context(tmp_path, _site([], {}, cut=True))
    with pytest.raises(HttpStatusError):
        background_step(ItchSource(), ctx)
    assert ctx.state.get("itch", "sweep_feed_done") is None


def test_the_fresh_lane_stops_at_the_404_page(tmp_path):
    pages, feed_ids = _feed_pages(2)
    transport = _site(pages, {i: _body(i) for i in feed_ids}, cut=True)
    ctx, _ = make_context(tmp_path, transport)
    source = ItchSource()
    _sweep(source, ctx)
    ctx.state.put("itch", "updated_since", "2000-01-01T00:00:00Z")
    fresh_step(source, ctx)
    assert ctx.state.get("itch", "updated_since") != "2000-01-01T00:00:00Z"


def test_games_past_a_cut_feed_are_removed_only_when_gone(tmp_path):
    kept = [f"feed/kept-{n:02d}" for n in range(NAMED_STEP + 2)]
    gone = "feed/gone"
    pages = [_feed([_item(i) for i in [*kept, gone]])]
    data = {i: _body(i) for i in [*kept, gone, "feed/new"]}
    statuses: dict[str, list[int]] = {}
    transport = _site(pages, data, statuses, cut=True)
    ctx, clock = make_context(tmp_path, transport)
    source = ItchSource()
    _sweep(source, ctx)
    # Newer games push all of them past the last page; one is deleted.
    pages[0] = _feed([_item("feed/new")])
    del data[gone]
    clock.sleep(8 * 24 * 3600)
    reads = len(_data_reads(transport))
    _sweep(source, ctx)
    # Missing from one sweep: nothing to remove, so nothing to check.
    assert len(_data_reads(transport)) == reads + 1
    assert _ids(ctx) == {*kept, gone, "feed/new"}

    clock.sleep(8 * 24 * 3600)
    reads = len(_data_reads(transport))
    statuses[kept[-1]] = [429] * 3
    assert background_step(source, ctx) is False  # the feed page
    assert background_step(source, ctx) is False  # its end, and a first batch
    with pytest.raises(RateLimited):
        background_step(source, ctx)
    # The check is not complete: nothing is marked removed yet.
    assert _ids(ctx) == {*kept, gone, "feed/new"}
    clock.sleep(PAUSE_SECONDS)
    ctx = _restart(tmp_path, ctx, transport, clock)
    _sweep(source, ctx)
    assert _ids(ctx) == {*kept, "feed/new"}
    # Each game was checked once (the paused one after its three 429s).
    assert len(_data_reads(transport)) == reads + len(kept) + 1 + 3
    check = ctx.state.get("itch", "sweep_stats")["check"]
    assert check["outcomes"] == {"ok": len(kept), "missing": 1}
    assert check["pending"] == 0

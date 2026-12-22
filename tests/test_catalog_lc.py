# SPDX-License-Identifier: GPL-3.0-or-later
"""LewdCorner latest-updates feed (`lc`)."""

import copy
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from catalog_fakes import (
    lanes,
    FakeClock,
    fixture_bytes,
    fixture_json,
    json_response,
    make_context,
    rows,
)
from catalog_server.net import Pacer, RateLimited, Response
from catalog_server.runner import background_step, fresh_step, run_source
from catalog_server.sources.lc import (
    AI_PLUS,
    GAMES,
    LcCategoryError,
    LcSource,
    feed_url,
    parse_page,
)

PAGE = fixture_json("lc_latest_page.json")
COMPACT = fixture_json("lc_latest_page_compact.json")
CHALLENGE = b"<!DOCTYPE html><html><head><title>Just a moment...</title></head></html>"


def _items():
    return copy.deepcopy(PAGE["result"]["items"])


def _page(number, items, total_items):
    payload = copy.deepcopy(PAGE)
    payload["result"].update(
        {
            "items": items,
            "page": number,
            "total": total_items,
            "hasMore": number * 90 < total_items,
        }
    )
    return json_response(payload)


def _query(request):
    return parse_qs(urlsplit(request.url).query)


def _page_number(request):
    return int(_query(request)["page"][0])


def _category(request):
    return _query(request)["cat"][0]


def _item(thread_id, ts, *, plus=False):
    """A compact feed item."""
    return {
        **copy.deepcopy(COMPACT["result"]["items"][0]),
        "id": thread_id,
        "t": f"T{thread_id}",
        "ts": ts,
        "p": plus,
    }


class Feed:
    """The feed by category: (`total`, items of each page). `requested` holds
    each request as (category, page); a page past the end has no items."""

    def __init__(self, **changes):
        self.pages = {
            GAMES: (
                270,
                [[_item(1, 900), _item(2, 800)], [_item(3, 700)], [_item(4, 600)]],
            ),
            "AI": (100, [[_item(11, 890)], [_item(12, 300)]]),
            AI_PLUS: (2, [[_item(21, 500, plus=True), _item(22, 400, plus=True)]]),
            **{name.replace("_PLUS", "+"): value for name, value in changes.items()},
        }
        self.requested = []
        self.fail_on = None

    def __call__(self, request):
        key = (_category(request), _page_number(request))
        self.requested.append(key)
        if key == self.fail_on:
            return Response(429, b"")
        total, pages = self.pages[key[0]]
        items = pages[key[1] - 1] if key[1] <= len(pages) else []
        payload = {"items": items, "page": key[1], "hasMore": key[1] < len(pages)}
        if total is not None:
            payload["total"] = total
        return json_response({"status": "ok", "result": payload})


ALL_PAGES = [
    (GAMES, 1),
    (GAMES, 2),
    (GAMES, 3),
    ("AI", 1),
    ("AI", 2),
    (AI_PLUS, 1),
]


def _sweep(ctx):
    """Sweep steps up to the end of the sweep; the number of steps."""
    for step in range(1, 20):
        if LcSource().sweep_step(ctx):
            return step
    raise AssertionError("the sweep did not end")


def _ids(ctx):
    return [
        row[0]
        for row in rows(
            ctx.catalog,
            "SELECT thread_id FROM lc_threads WHERE removed_at IS NULL "
            + "ORDER BY thread_id",
        )
    ]


def test_feed_items_become_rows_with_tier_prefixes_and_screens():
    found, names, count, pages, has_more = parse_page(PAGE)
    assert (count, pages, has_more) == (90, 105, True)
    assert len(found) == 90
    row = next(row for row in found if row["thread_id"] == 25452)
    assert (
        row["title"]
        == "The Room You Can't Leave If You Have Sex With Your Female Friend"
    )
    assert (row["creator"], row["version"], row["node_id"], row["tier"]) == (
        "moguyo",
        "Final",
        6,
        "Free",
    )
    assert row["prefixes"] == [14, 8, 28]
    assert names[14] == "Completed" and names[8] == "RPGM" and names[28] == "Hand Drawn"
    assert row["updated_at"] == "2026-11-17T15:08:59Z" and row["ts"] == 1794928139
    assert row["tags"][:2] == ["2d-game", "2dcg"]
    assert row["platforms"] == ["Windows"]
    assert (
        row["cover_url"]
        == "https://lewdcorner.com/attachments/1794927833369-png.891449/"
    )
    assert row["cover_url"] not in row["screens"] and len(row["screens"]) == 2
    assert row["url"] == "https://lewdcorner.com/threads/25452/"
    ai_game = next(row for row in found if row["thread_id"] == 25050)
    assert ai_game["node_id"] == 212


def test_premium_items_and_other_forums(caplog):
    items = _items()[:3]
    items[0]["is_premium"] = True
    items[0]["node_id"] = 119
    items[1]["node_id"] = 215  # The test zone is not a game forum.
    payload = copy.deepcopy(PAGE)
    payload["result"]["items"] = items
    with caplog.at_level("INFO"):
        found, _names, count, _pages, _more = parse_page(payload)
    assert count == 3
    assert [(row["thread_id"], row["tier"]) for row in found] == [
        (25050, "Premium"),
        (25452, "Free"),
    ]
    assert "skipped 1 items outside the game forums: node 215: 1" in caplog.text


def test_sweep_stores_prefix_names_and_resumes_after_429(tmp_path):
    items = _items()
    # 135 items is two feed pages.
    pages = {1: _page(1, items[:45], 135), 2: _page(2, items[45:], 135)}
    small = {"AI": _page(1, items[:1], 1), AI_PLUS: _page(1, [], 0)}
    limited = {"on": True}

    def transport(request):
        if _category(request) != GAMES:
            return small[_category(request)]
        number = _page_number(request)
        if number == 2 and limited["on"]:
            return Response(429, b"")
        return pages[number]

    ctx, _ = make_context(tmp_path, transport)
    result = run_source(LcSource(), ctx)
    assert result.status == "rate_limited"
    assert ctx.catalog.count("lc") == 45
    assert ctx.state.get("lc", "sweep_page") == 2
    assert ctx.catalog.conn.execute(
        "SELECT name FROM lc_prefix_names WHERE id = 8"
    ).fetchone() == ("RPGM",)

    limited["on"] = False
    clock = FakeClock(start=1_900_000_000.0)
    ctx.pacer = Pacer(ctx.state, transport, clock=clock, sleep=clock.sleep)
    result = run_source(LcSource(), ctx)
    assert result.status == "ok" and result.sweep_completed
    assert ctx.catalog.count("lc") == 90


def test_incremental_stops_at_the_high_water_mark(tmp_path):
    items = _items()
    newest = items[0]["timestamp"]
    ai_page = _page(1, items[:1], 1)
    requested = []

    def transport(request):
        if _category(request) != GAMES:
            return _page(1, [], 0) if _category(request) == AI_PLUS else ai_page
        number = _page_number(request)
        requested.append(number)
        return _page(number, items[(number - 1) * 10 : number * 10], 9443)

    ctx, _ = make_context(tmp_path, transport)
    # The mark is inside page 2: page 2 still has newer items, page 3 does not.
    ctx.state.put("lc", "hwm_ts", items[15]["timestamp"])
    LcSource().incremental(ctx)
    assert requested == [1, 2, 3]
    assert ctx.state.get("lc", "hwm_ts") == newest


def test_an_empty_page_inside_the_sweep_is_an_error(tmp_path):
    ctx, _ = make_context(
        tmp_path, lambda request: _page(_page_number(request), [], 9443)
    )
    ctx.state.put("lc", "sweep_page", 3)
    ctx.state.put("lc", "sweep_total_pages", 105)
    result = run_source(LcSource(), ctx)
    assert result.status == "error" and "empty page 3 of 105" in (result.detail or "")
    assert ctx.state.get("lc", "sweep_page") == 3


def test_a_page_without_a_total_does_not_end_the_sweep(tmp_path):
    payload = copy.deepcopy(PAGE)
    del payload["result"]["total"]
    ctx, _ = make_context(tmp_path, lambda request: json_response(payload))
    result = run_source(LcSource(), ctx)
    assert result.status == "error" and "without a total" in (result.detail or "")
    assert ctx.state.source_status("lc")["sweep_completed_at"] is None


@pytest.mark.parametrize(
    "response",
    [
        Response(200, fixture_bytes("lc_feed_logged_out.json")),
        Response(403, CHALLENGE),
        Response(200, CHALLENGE),
        Response(401, b'{"status": "error"}'),
    ],
    ids=["logged-out-json", "challenge-403", "html-200", "http-401"],
)
def test_no_login_stores_nothing_and_ends_only_the_feed(tmp_path, response):
    ctx, _ = make_context(tmp_path, lambda request: response)
    result = run_source(LcSource(), ctx)
    assert result.status == "error" and "no LC login" in (result.detail or "")
    assert rows(ctx.catalog, "SELECT COUNT(*) FROM lc_threads") == [(0,)]
    # The guest steps still run after a lost login.
    assert "lc" not in ctx.pacer.paused
    # Imported rows and prefix names are not touched either.
    assert rows(ctx.catalog, "SELECT COUNT(*) FROM lc_prefix_names") == [(0,)]


def test_a_feed_listing_turns_an_imported_premium_row_into_a_free_row(tmp_path):
    items = _items()
    ctx, _ = make_context(tmp_path, lambda request: _page(1, items, 180))
    ctx.catalog.upsert(
        "lc_threads",
        "thread_id",
        [{"thread_id": 25452, "title": "Old", "tier": "Premium", "url": "u"}],
        "2026-01-01T00:00:00Z",
        origin="import",
    )
    assert LcSource().sweep_step(ctx) is False
    title, tier, origin, prefixes = rows(
        ctx.catalog,
        "SELECT title, tier, origin, prefixes FROM lc_threads WHERE thread_id = 25452",
    )[0]
    assert (tier, origin) == ("Free", None) and title.startswith("The Room")
    assert json.loads(prefixes) == [14, 8, 28]


def test_the_fresh_check_and_a_sweep_step_use_their_lanes(tmp_path):
    ctx, _ = make_context(tmp_path, Feed())
    ctx.state.put("lc", "hwm_ts", 900)
    ctx.state.put("lc", "hwm_ts_ai", 890)
    ctx.state.put("lc", "hwm_ts_ai_plus", 500)
    fresh_step(LcSource(), ctx)
    assert background_step(LcSource(), ctx) is False
    assert lanes(ctx.state, "lc") == ["fresh", "fresh", "fresh", "background"]


# Prefix names as the long feed stored them; "Other" and "AI" have two IDs.
STORED_PREFIXES = {
    2: "Flash",
    3: "HTML",
    8: "RPGM",
    9: "Ren'Py",
    10: "Unity",
    11: "Unreal Engine",
    14: "Completed",
    17: "Abandoned",
    18: "VN",
    19: "KN",
    22: "Other",
    24: "DAZ",
    25: "HS",
    26: "HS2",
    27: "Koikatsu",
    28: "Hand Drawn",
    29: "Other",
    30: "VAM",
    43: "AI",
    58: "AI",
    69: "Blender",
    95: "Godot",
}


def _prefix_ids():
    found = {}
    for prefix_id, name in sorted(STORED_PREFIXES.items()):
        found.setdefault(name.casefold(), []).append(prefix_id)
    return found


def test_compact_items_become_rows_with_stored_prefix_ids():
    found, names, count, pages, has_more = parse_page(COMPACT, _prefix_ids())
    assert (count, pages, has_more) == (90, 105, True)
    assert len(found) == 90 and names == {}
    row = next(row for row in found if row["thread_id"] == 2532)
    assert (row["title"], row["creator"], row["version"], row["tier"]) == (
        "Projekt: Passion",
        "Classy Lemon",
        "Season 3 - 0.19",
        "Free",
    )
    assert row["prefixes"] == [9, 24, 69]
    assert row["ts"] == 1796284058 and row["updated_at"] == "2026-12-03T07:47:38Z"
    assert row["tags"][:2] == ["3d-game", "3dcg"]
    assert row["platforms"] == ["Android", "Linux", "Mac", "Windows"]
    assert (row["views"], row["likes"], row["rating"]) == (17939, 16, 5)
    assert row["url"] == "https://lewdcorner.com/threads/2532/"
    # No forum and only thumbnails: the stored values stay.
    assert not {"node_id", "cover_url", "screens"} & set(row)
    by_id = {row["thread_id"]: row["prefixes"] for row in found}
    assert by_id[17966] == [18, 22, 29]  # VN, the "Other" engine and render style
    assert by_id[26019] == [14, 18, 10, 58]  # Completed, VN, Unity, AI render


def test_compact_badges_without_one_stored_id_are_dropped(caplog):
    with caplog.at_level("INFO"):
        found, *_ = parse_page(COMPACT, {})
    row = next(row for row in found if row["thread_id"] == 17966)
    assert row["prefixes"] == [22, 29]
    assert "dropped prefixes without one stored ID" in caplog.text


def test_a_page_of_unreadable_items_is_an_error_and_ends_no_sweep(tmp_path):
    payload = copy.deepcopy(COMPACT)
    for item in payload["result"]["items"]:
        item["name"] = item.pop("t")
    ctx, _ = make_context(tmp_path, lambda request: json_response(payload))
    ctx.state.put("lc", "sweep_page", 105)
    ctx.state.put("lc", "sweep_total_pages", 105)
    result = run_source(LcSource(), ctx)
    assert result.status == "error" and "unknown format" in (result.detail or "")
    assert ctx.state.source_status("lc")["sweep_completed_at"] is None
    assert rows(ctx.catalog, "SELECT COUNT(*) FROM lc_threads") == [(0,)]


def test_a_compact_listing_keeps_the_stored_forum_cover_and_screens(tmp_path):
    ctx, _ = make_context(tmp_path, lambda request: json_response(COMPACT))
    ctx.catalog.upsert_lc_prefix_names(STORED_PREFIXES)
    ctx.catalog.upsert(
        "lc_threads",
        "thread_id",
        [
            {
                "thread_id": 2532,
                "title": "Old",
                "node_id": 6,
                "cover_url": "https://lewdcorner.com/attachments/cover-png.1/",
                "screens": ["https://lewdcorner.com/attachments/shot-png.2/"],
                "url": "u",
            }
        ],
        "2026-01-01T00:00:00Z",
    )
    ctx.catalog.conn.execute(
        "UPDATE lc_threads SET removed_at = '2026-12-03T04:06:00Z' WHERE thread_id = 2532"
    )
    assert LcSource().sweep_step(ctx) is False
    title, node_id, cover, screens, prefixes, removed = rows(
        ctx.catalog,
        "SELECT title, node_id, cover_url, screens, prefixes, removed_at "
        + "FROM lc_threads WHERE thread_id = 2532",
    )[0]
    assert (title, node_id, removed) == ("Projekt: Passion", 6, None)
    assert cover == "https://lewdcorner.com/attachments/cover-png.1/"
    assert json.loads(screens) == ["https://lewdcorner.com/attachments/shot-png.2/"]
    assert json.loads(prefixes) == [9, 24, 69]
    assert ctx.catalog.count("lc") == 90


# --- The three categories ----------------------------------------------------


def test_the_category_is_encoded_in_the_url():
    assert "&cat=Games&" in feed_url(GAMES, 1)
    assert "?page=2&" in feed_url(AI_PLUS, 2) and "&cat=AI%2B&" in feed_url(AI_PLUS, 2)


def test_a_sweep_reads_all_three_categories_in_order(tmp_path):
    feed = Feed()
    ctx, _ = make_context(tmp_path, feed)
    # Complete only at the last page of the last category.
    assert _sweep(ctx) == 6
    assert feed.requested == ALL_PAGES
    assert _ids(ctx) == [1, 2, 3, 4, 11, 12, 21, 22]
    assert ctx.catalog.count("lc") == 6 and ctx.catalog.count("lc_plus") == 2
    LcSource().reset_sweep(ctx)
    assert not {"sweep_category", "sweep_page", "sweep_total_pages"} & set(
        ctx.state.items("lc")
    )


def test_a_sweep_resumes_in_its_category_after_a_rate_limit(tmp_path):
    feed = Feed()
    feed.fail_on = ("AI", 2)
    ctx, _ = make_context(tmp_path, feed)
    result = run_source(LcSource(), ctx)
    assert result.status == "rate_limited" and not result.sweep_completed
    assert ctx.state.get("lc", "sweep_category") == 1
    assert ctx.state.get("lc", "sweep_page") == 2

    feed.fail_on = None
    feed.requested.clear()
    clock = FakeClock(start=1_900_000_000.0)
    ctx.pacer = Pacer(ctx.state, feed, clock=clock, sleep=clock.sleep)
    assert _sweep(ctx) == 2
    assert feed.requested == [("AI", 2), (AI_PLUS, 1)]


def test_a_sweep_from_before_the_categories_goes_on_in_games(tmp_path):
    feed = Feed()
    ctx, _ = make_context(tmp_path, feed)
    ctx.state.put("lc", "hwm_ts", 900)
    ctx.state.put("lc", "sweep_page", 2)
    ctx.state.put("lc", "sweep_total_pages", 3)
    assert _sweep(ctx) == 5
    assert feed.requested == ALL_PAGES[1:]


def test_the_total_of_one_category_is_not_used_for_the_next(tmp_path):
    ctx, _ = make_context(tmp_path, Feed())
    ctx.state.put("lc", "sweep_page", 3)
    assert LcSource().sweep_step(ctx) is False
    assert ctx.state.get("lc", "sweep_category") == 1
    assert ctx.state.get("lc", "sweep_page") == 1
    assert ctx.state.get("lc", "sweep_total_pages") is None


def test_the_first_check_reads_all_ai_pages_and_games_to_its_mark(tmp_path):
    feed = Feed()
    ctx, _ = make_context(tmp_path, feed)
    ctx.state.put("lc", "hwm_ts", 750)
    LcSource().incremental(ctx)
    assert feed.requested == [
        (GAMES, 1),
        (GAMES, 2),
        ("AI", 1),
        ("AI", 2),
        (AI_PLUS, 1),
    ]
    assert ctx.state.get("lc", "hwm_ts") == 900
    assert ctx.state.get("lc", "hwm_ts_ai") == 890
    assert ctx.state.get("lc", "hwm_ts_ai_plus") == 500

    # From then on each category stops at its own mark.
    feed.requested.clear()
    feed.pages["AI"] = (100, [[_item(13, 895), _item(11, 890)], [_item(12, 300)]])
    LcSource().incremental(ctx)
    assert feed.requested == [(GAMES, 1), ("AI", 1), ("AI", 2), (AI_PLUS, 1)]
    assert ctx.state.get("lc", "hwm_ts_ai") == 895
    assert ctx.state.get("lc", "hwm_ts") == 900


def test_a_first_read_that_is_cut_off_stores_no_mark(tmp_path):
    feed = Feed()
    feed.fail_on = ("AI", 2)
    ctx, _ = make_context(tmp_path, feed)
    ctx.state.put("lc", "hwm_ts", 750)
    with pytest.raises(RateLimited):
        LcSource().incremental(ctx)
    # The new games are kept, with their mark.
    assert ctx.state.get("lc", "hwm_ts") == 900
    assert ctx.state.get("lc", "hwm_ts_ai") is None


def test_an_empty_page_inside_a_first_read_is_an_error(tmp_path):
    feed = Feed(AI=(100, [[_item(11, 890)], []]))
    ctx, _ = make_context(tmp_path, feed)
    ctx.state.put("lc", "hwm_ts", 750)
    with pytest.raises(ValueError, match="empty page 2 of 2 in AI"):
        LcSource().incremental(ctx)
    assert ctx.state.get("lc", "hwm_ts_ai") is None


def test_no_check_runs_before_the_first_sweep_started(tmp_path):
    feed = Feed()
    ctx, _ = make_context(tmp_path, feed)
    ctx.state.put("lc", "hwm_ts_ai", 1)
    LcSource().incremental(ctx)
    assert feed.requested == []


WRONG_ANSWERS = {
    "everything": (Feed(AI=(10_431, [[_item(90, 990)]])), "AI", "10431 threads"),
    "half-of-games": (Feed(AI=(135, [[_item(90, 990)]])), "AI", "135 threads"),
    "ai-without-total": (Feed(AI=(None, [[_item(90, 990)]])), "AI", "without a total"),
    "ai-empty": (Feed(AI=(0, [[]])), "AI", "total of 0"),
    "plus-without-total": (
        Feed(AI_PLUS=(None, [[_item(90, 990, plus=True)]])),
        AI_PLUS,
        "without a total",
    ),
    "not-plus": (
        Feed(AI_PLUS=(2, [[_item(91, 991, plus=True), _item(90, 990)]])),
        AI_PLUS,
        "not Plus",
    ),
}


@pytest.mark.parametrize("name", WRONG_ANSWERS)
def test_a_wrong_category_answer_is_refused(tmp_path, name):
    feed, category, reason = WRONG_ANSWERS[name]
    ctx, _ = make_context(tmp_path, feed)
    result = run_source(LcSource(), ctx)
    assert result.status == "error" and reason in (result.detail or "")
    # Nothing of the answer is stored and the sweep does not end.
    assert not {90, 91} & set(_ids(ctx))
    assert {1, 2, 3, 4} <= set(_ids(ctx))
    assert ctx.state.source_status("lc")["sweep_completed_at"] is None
    assert feed.requested[-1] == (category, 1)
    # The regular check refuses it too.
    with pytest.raises(LcCategoryError, match=reason):
        LcSource().incremental(ctx)
    assert not {90, 91} & set(_ids(ctx))


def test_an_ai_answer_is_refused_while_the_games_total_is_unknown(tmp_path):
    ctx, _ = make_context(tmp_path, Feed())
    ctx.state.put("lc", "sweep_category", 1)
    with pytest.raises(LcCategoryError, match="no Games total"):
        LcSource().sweep_step(ctx)
    assert _ids(ctx) == []


def test_an_empty_plus_ai_category_counts_as_read(tmp_path):
    feed = Feed(AI_PLUS=(0, [[]]))
    ctx, _ = make_context(tmp_path, feed)
    assert _sweep(ctx) == 6
    assert feed.requested == ALL_PAGES
    assert ctx.state.get("lc", "games_total") == 270
    LcSource().incremental(ctx)
    assert ctx.state.get("lc", "hwm_ts_ai_plus") is None


def test_a_removed_ai_thread_comes_back_with_its_cover_and_forum(tmp_path):
    ctx, _ = make_context(tmp_path, Feed())
    cover = "https://lewdcorner.com/attachments/cover-png.1/"
    ctx.catalog.upsert(
        "lc_threads",
        "thread_id",
        [
            {
                "thread_id": 12,
                "title": "Old",
                "version": "0.1",
                "ts": 200,
                "node_id": 212,
                "cover_url": cover,
                "url": "u",
            }
        ],
        "2026-01-01T00:00:00Z",
    )
    assert ctx.catalog.mark_removed("lc", "2026-12-12T00:00:00Z", "2026-12-12") == 1
    ctx.state.put("lc", "hwm_ts", 900)
    LcSource().incremental(ctx)
    assert rows(
        ctx.catalog,
        "SELECT title, ts, node_id, cover_url, removed_at FROM lc_threads "
        + "WHERE thread_id = 12",
    ) == [("T12", 300, 212, cover, None)]

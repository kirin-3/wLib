# SPDX-License-Identifier: GPL-3.0-or-later
import json
import re

import pytest

from catalog_fakes import (
    lanes,
    FakeTransport,
    fixture_bytes,
    fixture_json,
    json_response,
    make_context,
    rows,
)
from catalog_server.net import RateLimited, Response
from catalog_server.runner import run_source
from catalog_server.sources.base import Yield
from catalog_server.sources.f95 import F95Source, load_names, parse_page


def _page(number, entries, total=3):
    payload = fixture_json("f95_latest_page.json")
    payload["msg"]["data"] = entries
    payload["msg"]["pagination"] = {"page": number, "total": total}
    return json_response(payload)


def _entries():
    return fixture_json("f95_latest_page.json")["msg"]["data"]


def _page_number(request):
    return int(re.search(r"page=(\d+)", request.url).group(1))


def test_rows_store_ids_tags_and_prefixes(tmp_path):
    transport_pages = {1: _page(1, _entries(), total=1)}
    ctx, _ = make_context(
        tmp_path, lambda request: transport_pages[_page_number(request)]
    )
    assert F95Source().sweep_step(ctx) is True
    row = rows(
        ctx.catalog,
        "SELECT title, creator, version, tags, prefixes, cover_url, url, updated_at "
        "FROM f95_threads WHERE thread_id = 223393",
    )[0]
    title, creator, version, tags, prefixes, cover, url, updated_at = row
    assert (title, creator, url) == (
        "Sarah's House",
        "AceStudio",
        "https://f95zone.to/threads/223393/",
    )
    assert version.startswith("v")
    assert json.loads(tags) and all(isinstance(tag, int) for tag in json.loads(tags))
    assert json.loads(prefixes)
    assert cover.startswith("https://") and updated_at.endswith("Z")


def test_sweep_resumes_from_its_cursor_and_429_keeps_collected_rows(tmp_path):
    entries = _entries()
    pages = {
        1: _page(1, entries[:2]),
        2: _page(2, entries[2:4]),
        3: _page(3, entries[4:]),
    }
    limited = {"on": True}

    def transport(request):
        number = _page_number(request)
        if number == 2 and limited["on"]:
            return Response(429, fixture_bytes("f95_rate_limited.json"))
        return pages[number]

    ctx, _ = make_context(tmp_path, transport)
    result = run_source(F95Source(), ctx)
    assert result.status == "rate_limited"
    assert ctx.catalog.count("f95") == 2
    assert ctx.state.get("f95", "sweep_page") == 2

    # Next run: a new pacer (no pause), continues at page 2.
    limited["on"] = False
    from catalog_fakes import FakeClock
    from catalog_server.net import Pacer

    clock = FakeClock(start=1_900_000_000.0)
    ctx.pacer = Pacer(ctx.state, transport, clock=clock, sleep=clock.sleep)
    result = run_source(F95Source(), ctx)
    assert result.status == "ok" and result.sweep_completed
    assert ctx.catalog.count("f95") == 5


def test_rate_limit_body_with_200_counts_as_limit(tmp_path):
    ctx, _ = make_context(
        tmp_path, lambda request: Response(200, fixture_bytes("f95_rate_limited.json"))
    )
    try:
        F95Source().sweep_step(ctx)
    except RateLimited:
        pass
    else:
        raise AssertionError("expected RateLimited")


def test_a_truncated_page_does_not_complete_or_wipe_the_sweep(tmp_path):
    entries = _entries()
    pages = {
        1: _page(1, entries[:2]),
        2: _page(2, entries[2:4]),
        3: _page(3, entries[4:]),
    }
    truncated = {"on": False}

    def transport(request):
        number = _page_number(request)
        if truncated["on"] and number == 2:
            return _page(2, [], total=3)
        return pages[number]

    from catalog_server.net import Pacer

    ctx, clock = make_context(tmp_path, transport)
    seeded = run_source(F95Source(), ctx)
    assert seeded.status == "ok" and seeded.sweep_completed
    assert ctx.catalog.count("f95") == 5

    truncated["on"] = True
    for _ in range(2):
        clock.now += 3600
        ctx.pacer = Pacer(ctx.state, transport, clock=clock, sleep=clock.sleep)
        result = run_source(F95Source(), ctx)
        # A bad page is a failed run, not the end of the feed.
        assert result.status == "error" and not result.sweep_completed
        assert ctx.catalog.count("f95") == 5
        assert all(
            row[0] is None
            for row in rows(ctx.catalog, "SELECT removed_at FROM f95_threads")
        )

    # The cursor stayed on the bad page, so a later good run finishes the sweep.
    truncated["on"] = False
    clock.now += 3600
    ctx.pacer = Pacer(ctx.state, transport, clock=clock, sleep=clock.sleep)
    recovered = run_source(F95Source(), ctx)
    assert recovered.status == "ok" and recovered.sweep_completed
    assert ctx.catalog.count("f95") == 5


def test_incremental_stops_at_known_entries(tmp_path):
    entries = sorted(_entries(), key=lambda entry: -entry["ts"])
    fetched = []

    def transport(request):
        number = _page_number(request)
        fetched.append(number)
        return {
            1: _page(1, entries[:2], total=3),
            2: _page(2, entries[2:4], total=3),
            3: _page(3, entries[4:], total=3),
        }[number]

    ctx, _ = make_context(tmp_path, transport)
    # Everything up to entries[2] was collected before.
    ctx.state.put("f95", "hwm_ts", entries[2]["ts"])
    F95Source().incremental(ctx)
    # Page 1 is all newer, page 2 reaches the mark, page 3 is never asked for.
    assert fetched == [1, 2]
    assert ctx.state.get("f95", "hwm_ts") == entries[0]["ts"]


def test_incremental_does_nothing_on_first_install(tmp_path):
    ctx, _ = make_context(
        tmp_path, lambda request: (_ for _ in ()).throw(AssertionError("no request"))
    )
    F95Source().incremental(ctx)


def test_first_sweep_page_sets_the_high_water_mark(tmp_path):
    entries = _entries()
    ctx, _ = make_context(tmp_path, lambda request: _page(1, entries, total=2))
    assert F95Source().sweep_step(ctx) is False
    assert ctx.state.get("f95", "hwm_ts") == max(entry["ts"] for entry in entries)


def test_tag_map_names_known_ids_and_keeps_unknown_ones(tmp_path):
    entries = _entries()
    ctx, _ = make_context(tmp_path, lambda request: _page(1, entries, total=1))
    known_tag = entries[0]["tags"][0]
    known_prefix = entries[0]["prefixes"][0]
    tags_file = tmp_path / "f95_tags.json"
    tags_file.write_text(
        json.dumps(
            {
                "tags": {str(known_tag): "2dcg"},
                "prefixes": {
                    str(known_prefix): {"name": "Ren'Py", "category": "Engine"}
                },
            }
        )
    )
    load_names(ctx.catalog, str(tags_file))
    F95Source().sweep_step(ctx)
    stored = json.loads(
        rows(
            ctx.catalog,
            "SELECT tags FROM f95_threads WHERE thread_id = ?",
            (entries[0]["thread_id"],),
        )[0][0]
    )
    assert stored == entries[0]["tags"]
    named = dict(
        rows(
            ctx.catalog,
            "SELECT j.value, n.name FROM f95_threads t, json_each(t.tags) j "
            "LEFT JOIN f95_tag_names n ON n.id = j.value WHERE t.thread_id = ?",
            (entries[0]["thread_id"],),
        )
    )
    assert named[known_tag] == "2dcg"
    assert any(name is None for name in named.values())
    assert rows(ctx.catalog, "SELECT name, category FROM f95_prefix_names") == [
        ("Ren'Py", "Engine")
    ]


def test_a_missing_tag_map_keeps_the_names_already_in_the_catalog(tmp_path):
    ctx, _ = make_context(tmp_path, FakeTransport())
    ctx.catalog.replace_names({1: "Known"}, {2: ("Engine", "Engine")})
    load_names(ctx.catalog, str(tmp_path / "missing.json"))
    assert rows(ctx.catalog, "SELECT id, name FROM f95_tag_names") == [(1, "Known")]
    assert rows(ctx.catalog, "SELECT id, name, category FROM f95_prefix_names") == [
        (2, "Engine", "Engine")
    ]


def test_import_tool_converts_latest_updates_object(tmp_path):
    from catalog_server.tools.import_f95_tags import main

    page = tmp_path / "page.html"
    page.write_text(
        "<script>var latestUpdates = "
        + json.dumps(
            {
                "tags": {"130": "2dcg", "107": "3dcg"},
                "prefixes": {
                    "games": [
                        {
                            "id": 1,
                            "name": "Engine",
                            "prefixes": [
                                {"id": 7, "name": "Ren'Py", "class": "pre-renpy"}
                            ],
                        },
                        {
                            "id": 4,
                            "name": "Status",
                            "prefixes": [{"id": 18, "name": "Completed"}],
                        },
                    ]
                },
            }
        )
        + ";</script>"
    )
    output = tmp_path / "out.json"
    assert main([str(page), "--output", str(output)]) == 0
    data = json.loads(output.read_text())
    assert data["tags"] == {"107": "3dcg", "130": "2dcg"}
    assert data["prefixes"]["7"] == {"name": "Ren'Py", "category": "Engine"}
    assert data["prefixes"]["18"] == {"name": "Completed", "category": "Status"}


def test_feed_screens_replace_previous_list(tmp_path):
    entry = _entries()[0]
    entry["screens"] = [
        "https://preview.f95zone.to/a",
        "http://bad",
        1,
        "https://img/b",
    ]
    payload = fixture_json("f95_latest_page.json")
    payload["msg"]["data"] = [entry]
    parsed, _ = parse_page(payload)
    ctx, _ = make_context(tmp_path, FakeTransport())
    ctx.catalog.upsert("f95_threads", "thread_id", parsed, "now")
    assert json.loads(rows(ctx.catalog, "SELECT screens FROM f95_threads")[0][0]) == [
        "https://preview.f95zone.to/a",
        "https://img/b",
    ]
    entry["screens"] = []
    parsed, _ = parse_page(payload)
    ctx.catalog.upsert("f95_threads", "thread_id", parsed, "later")
    assert json.loads(rows(ctx.catalog, "SELECT screens FROM f95_threads")[0][0]) == []


def test_page_without_total_does_not_end_the_sweep():
    assert parse_page({"status": "ok", "msg": {"data": []}})[1] is None
    assert (
        parse_page({"status": "ok", "msg": {"data": [], "pagination": {"total": 0}}})[1]
        is None
    )


def test_first_page_without_total_fails_instead_of_completing(tmp_path):
    payload = fixture_json("f95_latest_page.json")
    payload["msg"].pop("pagination", None)
    ctx, _ = make_context(tmp_path, lambda request: json_response(payload))
    result = run_source(F95Source(), ctx)
    assert result.status == "error" and not result.sweep_completed
    # Later pages fall back to the count page 1 reported.
    entries = _entries()
    pages = {1: _page(1, entries[:2], total=2)}
    second = fixture_json("f95_latest_page.json")
    second["msg"]["data"] = entries[2:]
    second["msg"].pop("pagination", None)
    pages[2] = json_response(second)
    (tmp_path / "b").mkdir()
    ctx, _ = make_context(tmp_path / "b", lambda request: pages[_page_number(request)])
    assert F95Source().sweep_step(ctx) is False
    assert F95Source().sweep_step(ctx) is True


NEW_ACCOUNT = (
    "Latest Updates opens for new accounts a few days after they join F95zone."
)


def test_a_refused_feed_reports_f95s_reason(tmp_path):
    payload = {"status": "error", "msg": NEW_ACCOUNT}
    ctx, _ = make_context(tmp_path, lambda request: json_response(payload, status=403))
    result = run_source(F95Source(), ctx)
    assert result.status == "error" and not result.sweep_completed
    assert (
        result.detail
        == f"F95FeedRefused: F95 refused the feed (HTTP 403): {NEW_ACCOUNT}"
    )
    assert rows(ctx.catalog, "SELECT COUNT(*) FROM f95_threads") == [(0,)]


def test_a_logged_out_feed_reports_f95s_reason(tmp_path):
    payload = {
        "status": "error",
        "msg": "You have to be logged in to see Latest Updates.",
    }
    ctx, _ = make_context(tmp_path, lambda request: json_response(payload, status=403))
    result = run_source(F95Source(), ctx)
    assert result.detail == (
        "F95FeedRefused: F95 refused the feed (HTTP 403): "
        "You have to be logged in to see Latest Updates."
    )


def test_an_error_answer_with_200_reports_f95s_reason(tmp_path):
    payload = {"status": "error", "msg": NEW_ACCOUNT}
    ctx, _ = make_context(tmp_path, lambda request: json_response(payload))
    result = run_source(F95Source(), ctx)
    assert (
        result.detail
        == f"F95FeedRefused: F95 refused the feed (HTTP 200): {NEW_ACCOUNT}"
    )


def test_a_refusal_without_json_says_so(tmp_path):
    page = b"<html><head><title>Just a moment...</title></head></html>"
    ctx, _ = make_context(tmp_path, lambda request: Response(403, page))
    result = run_source(F95Source(), ctx)
    assert result.detail == (
        "F95FeedRefused: F95 refused the feed (HTTP 403) without its JSON answer"
    )


def test_the_fresh_check_and_the_sweep_use_their_lanes(tmp_path):
    entries = sorted(_entries(), key=lambda entry: -entry["ts"])

    def transport(request):
        number = _page_number(request)
        return _page(number, entries[(number - 1) * 2 : number * 2], total=3)

    ctx, _ = make_context(tmp_path, transport)
    ctx.state.put("f95", "hwm_ts", entries[2]["ts"])
    result = run_source(F95Source(), ctx)
    assert result.status == "ok" and result.sweep_completed
    # Pages 1-2 in the fresh check, the sweep's 3 pages, then the closing check.
    assert lanes(ctx.state, "f95") == [
        "fresh",
        "fresh",
        "background",
        "background",
        "background",
        "fresh",
    ]


def test_a_source_loop_checkpoints_after_each_page_and_a_yield_keeps_the_cursor(
    tmp_path,
):
    entries = sorted(_entries(), key=lambda entry: -entry["ts"])
    fetched = []

    def transport(request):
        number = _page_number(request)
        fetched.append(number)
        return _page(number, entries[(number - 1) * 2 : number * 2], total=3)

    ctx, _ = make_context(tmp_path, transport)
    checkpoints = []
    ctx.on_checkpoint = lambda: checkpoints.append(len(fetched))
    ctx.state.put("f95", "hwm_ts", 0)
    F95Source().incremental(ctx)
    # After pages 1 and 2; page 3 ends the step.
    assert checkpoints == [1, 2]

    def stop():
        raise Yield("stop")

    ctx.on_checkpoint = stop
    fetched.clear()
    with pytest.raises(Yield):
        F95Source().sweep_step(ctx)
    assert fetched == [1]
    assert ctx.state.get("f95", "sweep_page") == 2
    ctx.on_checkpoint = None
    assert F95Source().sweep_step(ctx) is False
    assert fetched == [1, 2]

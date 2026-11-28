# SPDX-License-Identifier: GPL-3.0-or-later
"""The DLsite description backfill: product.json reads, cleaning and the queue."""

import copy

import pytest

from catalog_fakes import FakeTransport, fixture_json, json_response, make_context, rows
from catalog_server.config import DESCRIPTION_MAX_CHARS
from catalog_server.net import HttpStatusError, Request, Response
from catalog_server.runner import run_source
from catalog_server.sources import STEPS, get_sources
from catalog_server.sources.base import SourceContext, cap_description
from catalog_server.sources.dlsite_details import (
    DlsiteDetailsSource,
    clean_description,
    is_english,
    parse_description,
    product_json_url,
)

EN = "dlsite_product_json_intro_en.json"
JA = "dlsite_product_json_intro_ja.json"


def _work(product_id: str, released_at: str = "2020-01-01 00:00:00", site="maniax"):
    return {
        "product_id": product_id,
        "site": site,
        "title": product_id,
        "released_at": released_at,
        "url": f"https://www.dlsite.com/pro/work/=/product_id/{product_id}.html",
    }


def _with_intro(name: str, product_id: str, intro: str | None = None) -> object:
    payload = copy.deepcopy(fixture_json(name))
    assert isinstance(payload, list)
    payload[0]["workno"] = payload[0]["product_id"] = product_id
    if intro is not None:
        payload[0]["intro_s"] = intro
    return payload


def _workno(request: Request) -> str:
    return request.url.split("workno=")[1].split("&")[0]


def _answers(answers: dict[str, object]):
    """A product.json route that answers each work from `answers`."""

    def respond(request: Request) -> Response:
        answer = answers[_workno(request)]
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, Response):
            return answer
        return json_response(answer)

    return respond


def _description(ctx: SourceContext, product_id: str):
    (row,) = rows(
        ctx.catalog,
        "SELECT description, description_checked_at FROM dlsite_works "
        + "WHERE product_id = ?",
        (product_id,),
    )
    return row


def _old_works(ctx: SourceContext, *works: dict[str, object]) -> None:
    """Works first seen long before the context's clock: the backlog."""
    ctx.rows += ctx.catalog.upsert(
        "dlsite_works", "product_id", list(works), "2020-01-01T00:00:00Z"
    )


def test_an_english_description_is_stored_with_its_line_breaks(tmp_path):
    transport = FakeTransport()
    transport.route("product.json", _answers({"RJ180940": fixture_json(EN)}))
    ctx, _ = make_context(tmp_path, transport)
    _old_works(ctx, _work("RJ180940"))
    source = DlsiteDetailsSource()
    assert source.backfill_step(ctx) is False
    description, checked = _description(ctx, "RJ180940")
    assert description == (
        "Let us live on this land so arid.\n18+ DLC (for the All Ages Version)"
    )
    assert checked == ctx.now()
    assert transport.requests[0].url == (
        "https://www.dlsite.com/pro/api/=/product.json?workno=RJ180940&locale=en_US"
    )
    # Read once: the backlog is empty now.
    assert source.backfill_step(ctx) is True
    assert len(transport.requests) == 1


def test_a_japanese_description(tmp_path):
    transport = FakeTransport()
    transport.route("product.json", _answers({"RJ01776743": fixture_json(JA)}))
    ctx, _ = make_context(tmp_path, transport)
    _old_works(ctx, _work("RJ01776743"))
    source = DlsiteDetailsSource()
    assert source.backfill_step(ctx) is False
    assert _description(ctx, "RJ01776743") == (None, ctx.now())
    assert not source.backfill_due(ctx)
    assert source.backfill_step(ctx) is True
    assert len(transport.requests) == 1


@pytest.mark.parametrize("answer", ["empty intro", "no intro", "no work"])
def test_an_empty_description(tmp_path, answer):
    payload: object
    if answer == "empty intro":
        payload = _with_intro(EN, "RJ1", "  <br>  ")
    elif answer == "no intro":
        payload = _with_intro(EN, "RJ1")
        assert isinstance(payload, list)
        del payload[0]["intro_s"]
    else:
        # DLsite has no such work any more.
        payload = []
    transport = FakeTransport()
    transport.route("product.json", _answers({"RJ1": payload}))
    ctx, _ = make_context(tmp_path, transport)
    _old_works(ctx, _work("RJ1"))
    source = DlsiteDetailsSource()
    assert source.backfill_step(ctx) is False
    assert _description(ctx, "RJ1") == (None, ctx.now())
    assert source.backfill_step(ctx) is True


@pytest.mark.parametrize(
    "answer",
    [
        ConnectionError("timed out"),
        Response(503, b"busy"),
        Response(404, b"gone"),
        Response(200, b"<html>not json</html>"),
        Response(200, b'{"error": "no list"}'),
    ],
    ids=["network", "5xx", "4xx", "not json", "not a list"],
)
def test_a_failed_read(tmp_path, answer):
    transport = FakeTransport()
    transport.route("product.json", _answers({"RJ1": answer}))
    ctx, _ = make_context(tmp_path, transport)
    _old_works(ctx, _work("RJ1"))
    result = run_source(DlsiteDetailsSource(), ctx)
    assert result.status == "error"
    assert _description(ctx, "RJ1") == (None, None)
    # The work stays in the queue for a later read, skipped for a day.
    assert [work for work, _url in ctx.catalog.dlsite_details_queue("backfill", 5)] == [
        "RJ1"
    ]
    assert not DlsiteDetailsSource().backfill_due(ctx)
    later = SourceContext(
        ctx.catalog, ctx.state, ctx.pacer, lambda: "2099-01-01T00:00:00Z"
    )
    assert DlsiteDetailsSource().backfill_due(later)


def test_a_failing_work_does_not_block_the_backlog(tmp_path):
    transport = FakeTransport()
    transport.route(
        "product.json",
        _answers({"RJ1": Response(404, b"gone"), "RJ2": _with_intro(EN, "RJ2")}),
    )
    ctx, _ = make_context(tmp_path, transport)
    _old_works(
        ctx,
        _work("RJ1", released_at="2024-01-01 00:00:00"),
        _work("RJ2", released_at="2023-01-01 00:00:00"),
    )
    source = DlsiteDetailsSource()
    with pytest.raises(HttpStatusError):
        _ = source.backfill_step(ctx)
    assert not source.backfill_step(ctx)
    assert _description(ctx, "RJ2")[0]
    assert _description(ctx, "RJ1") == (None, None)


def test_an_answer_for_another_work_is_a_failed_read():
    with pytest.raises(ValueError, match="answered RJ2"):
        parse_description(_with_intro(EN, "RJ2"), "RJ1")


def test_br_tags_become_line_breaks_and_entities_are_unescaped():
    text = clean_description(
        "Tom &amp; Jerry&#39;s <b>big</b> day&nbsp;out.<br>Line two<br/>"
        + "<br />\r\n\r\n<p>Paragraph &lt;3</p><div>Last</div>"
    )
    assert text == "Tom & Jerry's big day out.\nLine two\n\nParagraph <3\n\nLast"


def test_the_description_uses_the_shared_cap():
    long = " ".join(["word"] * 1000)
    payload = _with_intro(EN, "RJ1", long)
    description = parse_description(payload, "RJ1")
    assert description == cap_description(long)
    assert description is not None
    assert len(description) <= DESCRIPTION_MAX_CHARS
    assert description.endswith("word")


@pytest.mark.parametrize(
    ("text", "english"),
    [
        ("An RPG about a hero.", True),
        ("An RPG about a hero. 勇者のRPG", False),
        ("Half-width ｶﾀｶﾅ text", False),
        ("中文简介 RPG", False),
        ("한국어 RPG 소개", False),
        ("12345 !!!", False),
        ("", False),
    ],
)
def test_only_english_text_is_kept(text, english):
    assert is_english(text) is english


def test_the_product_json_url_follows_the_work_url():
    assert product_json_url(
        "VJ1", "https://www.dlsite.com/pro/work/=/product_id/VJ1.html"
    ) == ("https://www.dlsite.com/pro/api/=/product.json?workno=VJ1&locale=en_US")
    assert product_json_url("RJ1", "") == (
        "https://www.dlsite.com/maniax/api/=/product.json?workno=RJ1&locale=en_US"
    )


def test_the_source_runs_right_after_the_dlsite_listing():
    assert STEPS.index("dlsite_details") == STEPS.index("dlsite") + 1
    assert isinstance(get_sources()["dlsite_details"], DlsiteDetailsSource)


def _english_for_every_work(request: Request) -> Response:
    return json_response(
        _with_intro(EN, _workno(request), f"An English story {_workno(request)}.")
    )


def test_a_new_work(tmp_path):
    """New works are read in the fresh check, before the backlog."""
    from test_catalog_daemon import START, StepSource, _daemon

    transport = FakeTransport()
    transport.route("product.json", _english_for_every_work)
    transport.route(lambda request: True, json_response({"ok": True}))
    source = DlsiteDetailsSource()
    daemon, clock, state = _daemon(
        tmp_path, [StepSource("dlsite", sweep=False), source], transport=transport
    )
    catalog = daemon._catalog
    catalog.upsert(
        "dlsite_works",
        "product_id",
        [_work(f"RJ{n}", f"2024-01-{n:02d} 00:00:00") for n in range(1, 6)],
        "2020-01-01T00:00:00Z",
    )
    # Stored by the listing in this run, with older release dates; RJ91 last.
    catalog.upsert(
        "dlsite_works", "product_id", [_work("RJ90", "2001-01-01")], clock.iso()
    )
    clock.now += 60
    catalog.upsert(
        "dlsite_works", "product_id", [_work("RJ91", "2002-01-01")], clock.iso()
    )
    assert daemon.run(until=START + 10 * 60) == 0
    read = [
        _workno(request)
        for request in transport.requests
        if "product.json" in request.url
    ]
    assert read[:2] == ["RJ91", "RJ90"]
    # Then the backlog, newest release first, one step a minute.
    assert read[2:] == ["RJ5", "RJ4", "RJ3", "RJ2", "RJ1"]
    assert len(state.request_times("dlsite_details", 0, "fresh")) == 2
    assert len(state.request_times("dlsite_details", 0, "background")) == 5
    assert catalog.count("dlsite_details") == 7


def test_the_backlog(tmp_path):
    """At most 60 backlog reads in an hour, spread a minute apart, and the
    DLsite listing keeps its own spacing."""
    from itertools import pairwise

    from test_catalog_daemon import HOUR, START, StepSource, _daemon

    transport = FakeTransport()
    transport.route("product.json", _english_for_every_work)
    transport.route(lambda request: True, json_response({"ok": True}))
    listing = StepSource("dlsite", per_page=4)
    daemon, _clock, state = _daemon(
        tmp_path, [listing, DlsiteDetailsSource()], transport=transport
    )
    daemon._catalog.upsert(
        "dlsite_works",
        "product_id",
        [_work(f"RJ{n:05d}") for n in range(1, 401)],
        "2020-01-01T00:00:00Z",
    )
    assert daemon.run(until=START + 2 * HOUR) == 0

    backlog = state.request_times("dlsite_details", 0, "background")
    assert 100 <= len(backlog) <= 120
    for start in backlog:
        assert len([t for t in backlog if start <= t < start + HOUR]) <= 60
    assert all(gap >= 60 for gap in (b - a for a, b in pairwise(backlog)))
    # The listing's 4-request pages stay 2 minutes apart (120 per hour).
    pages = state.request_times("dlsite", 0, "background")[::4]
    gaps = [later - earlier for earlier, later in pairwise(pages)]
    assert gaps and all(115 <= gap <= 150 for gap in gaps)
    assert len(state.request_times("dlsite", 0, "background")) >= 220


def test_a_single_run_stops_the_backlog_at_its_background_budget(tmp_path):
    transport = FakeTransport()
    transport.route("product.json", _english_for_every_work)
    ctx, _ = make_context(tmp_path, transport)
    _old_works(ctx, *[_work(f"RJ{n:05d}") for n in range(1, 101)])
    result = run_source(DlsiteDetailsSource(), ctx)
    assert result.status == "budget"
    assert result.requests == 60
    assert ctx.catalog.count("dlsite_details") == 60
    assert ctx.pacer.remaining("dlsite_details") == 60
    # The listing's budget is untouched.
    assert ctx.pacer.remaining("dlsite") == 200

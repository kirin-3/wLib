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


# --- Details and enrichment (enrich-store-provider-metadata) ----------------

DETAILS = "dlsite_product_json_details.json"


def _details_columns(ctx: SourceContext, product_id: str) -> dict[str, object]:
    cursor = ctx.catalog.conn.execute(
        "SELECT description, description_language, creators, platforms, editions, "
        + "listing_updated_at, file_date, file_type, file_size, details_checked_at "
        + "FROM dlsite_works WHERE product_id = ?",
        (product_id,),
    )
    names = [column[0] for column in cursor.description]
    (row,) = cursor.fetchall()
    return dict(zip(names, row, strict=True))


def test_a_details_read_keeps_roles_dates_files_and_samples(tmp_path):
    import json

    transport = FakeTransport()
    transport.route("product.json", _answers({"RJ01795246": fixture_json(DETAILS)}))
    ctx, _ = make_context(tmp_path, transport)
    _old_works(ctx, _work("RJ01795246"))
    assert DlsiteDetailsSource().backfill_step(ctx) is False
    stored = _details_columns(ctx, "RJ01795246")
    # Japanese text: the legacy column stays empty, the text is kept apart.
    assert stored["description"] is None
    assert stored["description_language"] == "ja"
    assert ctx.state.provider_texts("dlsite", "RJ01795246") == {
        "ja": "テスト用の短い紹介文です。\n二行目。"
    }
    assert json.loads(str(stored["creators"])) == {
        "scenario": ["Writer A"],
        "illust": ["Artist B", "Artist C"],
        "voice": ["Voice D"],
    }
    assert json.loads(str(stored["platforms"])) == ["pc"]
    editions = json.loads(str(stored["editions"]))
    assert [edition["product_id"] for edition in editions] == [
        "RJ01795246",
        "RJ01795284",
    ]
    assert editions[1]["label"] == "Android版"
    assert editions[1]["languages"] == [
        "Japanese",
        "English",
        "Chinese (Simplified)",
        "Chinese (Traditional)",
        "Korean",
    ]
    # The listing edit and the content file keep their own dates.
    assert stored["listing_updated_at"] == "2026-12-18 22:08:34"
    assert stored["file_date"] == "2026-12-16 18:22:36"
    assert stored["file_type"] == "EXE"
    assert stored["file_size"] == 297419373
    assert stored["details_checked_at"] == ctx.now()
    # Verified samples in order, the off-host reference dropped.
    revision, assets = ctx.state.provider_gallery("dlsite")["RJ01795246"]
    assert revision == ctx.now()
    assert assets == [
        (
            "screenshot",
            "https://img.dlsite.jp/modpub/images2/work/doujin/RJ01796000/RJ01795246_img_smp1.jpg",
        ),
        (
            "screenshot",
            "https://img.dlsite.jp/modpub/images2/work/doujin/RJ01796000/RJ01795246_img_smp2.jpg",
        ),
    ]


def test_an_english_description_still_fills_the_legacy_column(tmp_path):
    transport = FakeTransport()
    transport.route(
        "product.json",
        _answers({"RJ1": _with_intro(DETAILS, "RJ1", "An English story.")}),
    )
    ctx, _ = make_context(tmp_path, transport)
    _old_works(ctx, _work("RJ1"))
    assert DlsiteDetailsSource().backfill_step(ctx) is False
    stored = _details_columns(ctx, "RJ1")
    assert stored["description"] == "An English story."
    assert stored["description_language"] == "en"
    # English text lives only in the legacy column.
    assert ctx.state.provider_texts("dlsite", "RJ1") == {}


def test_a_listing_edit_is_not_a_file_change():
    from catalog_server.sources.dlsite_details import parse_details

    payload = _with_intro(DETAILS, "RJ1")
    assert isinstance(payload, list)
    work = payload[0]
    work["update_date"] = "2026-12-20 10:00:00"
    del work["contents"]
    details = parse_details(payload, "RJ1")
    assert details["listing_updated_at"] == "2026-12-20 10:00:00"
    # No file date: the listing change alone gives no file revision.
    assert details["file_date"] is None
    work["file_date"] = "2026-12-19 09:00:00"
    assert parse_details(payload, "RJ1")["file_date"] == "2026-12-19 09:00:00"


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("An English story.", "en"),
        ("ひらがなの文", "ja"),
        ("한국어 소개", "ko"),
        ("中文简介", "und"),
        ("12345", "und"),
    ],
)
def test_text_language(text, language):
    from catalog_server.sources.dlsite_details import text_language

    assert text_language(text) == language


def test_a_partial_answer_keeps_stored_details(tmp_path):
    transport = FakeTransport()
    ctx, _ = make_context(tmp_path, transport)
    _old_works(ctx, _work("RJ01795246"))
    from catalog_server.sources.dlsite_details import parse_details

    full = parse_details(fixture_json(DETAILS), "RJ01795246")
    _ = ctx.catalog.set_dlsite_details("RJ01795246", full, ctx.now())
    partial = parse_details([{"workno": "RJ01795246", "intro_s": ""}], "RJ01795246")
    _ = ctx.catalog.set_dlsite_details("RJ01795246", partial, ctx.now())
    stored = _details_columns(ctx, "RJ01795246")
    assert stored["file_size"] == 297419373
    assert stored["platforms"] == '["pc"]'


def _place(ctx: SourceContext, *members: tuple[str, str, str]) -> None:
    """Put (src, id, group key) rows into `game_groups`."""
    with ctx.catalog.conn:
        ctx.catalog.conn.executemany(
            "INSERT INTO game_groups (src, id, group_key) VALUES (?, ?, ?)", members
        )


def test_the_enrichment_queue_reads_placed_works_the_ordinary_queue_skips(tmp_path):
    transport = FakeTransport()
    transport.route("product.json", _english_for_every_work)
    ctx, _ = make_context(tmp_path, transport)
    _old_works(
        ctx,
        _work("RJ1", "2024-01-01 00:00:00"),  # covered by an F95 thread
        _work("RJ2", "2023-01-01 00:00:00"),  # read before details were kept
        _work("RJ3", "2025-01-01 00:00:00", site="appx"),  # smartphone only
        _work("RJ4", "2022-01-01 00:00:00"),  # not placed in a group
        _work("RJ5", "2021-01-01 00:00:00"),  # DLsite-only: ordinary queue
    )
    _ = ctx.catalog.set_dlsite_description("RJ2", None, "2020-06-01T00:00:00Z")
    _place(
        ctx,
        ("dlsite", "RJ1", "g1"),
        ("f95", "100", "g1"),
        ("dlsite", "RJ2", "g2"),
        ("dlsite", "RJ3", "g3"),
        ("f95", "300", "g3"),
        ("dlsite", "RJ5", "g5"),
    )
    assert [work for work, _url in ctx.catalog.dlsite_enrichment_queue(10)] == [
        "RJ1",
        "RJ2",
    ]
    # The ordinary queue does not change.
    assert [
        work for work, _url in ctx.catalog.dlsite_details_queue("backfill", 10)
    ] == ["RJ4", "RJ5"]
    source = DlsiteDetailsSource()
    while not source.backfill_step(ctx):
        pass
    read = [_workno(request) for request in transport.requests]
    # The queues take turns: enrichment, ordinary, enrichment, ordinary.
    assert read == ["RJ1", "RJ4", "RJ2", "RJ5"]
    assert "RJ3" not in read
    # The covered work's description was read once and kept: one read serves both.
    assert _description(ctx, "RJ1")[0] == "An English story RJ1."


def test_enrichment_resumes_after_a_restart(tmp_path):
    transport = FakeTransport()
    transport.route("product.json", _english_for_every_work)
    ctx, _ = make_context(tmp_path, transport)
    _old_works(ctx, *[_work(f"RJ{n}", f"202{n}-01-01 00:00:00") for n in range(1, 4)])
    for n in range(1, 4):
        _ = ctx.catalog.set_dlsite_description(f"RJ{n}", None, "2020-06-01T00:00:00Z")
        _place(ctx, ("dlsite", f"RJ{n}", f"g{n}"))
    assert DlsiteDetailsSource().backfill_step(ctx) is False
    # A pause: new stores, same files. Completed evidence survives.
    from catalog_server.store import CatalogStore, StateStore

    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    state = StateStore(str(tmp_path / "state.sqlite"))
    later = SourceContext(catalog, state, ctx.pacer, ctx.now)
    assert [work for work, _url in catalog.dlsite_enrichment_queue(10)] == [
        "RJ2",
        "RJ1",
    ]
    source = DlsiteDetailsSource()
    while not source.backfill_step(later):
        pass
    assert [_workno(request) for request in transport.requests] == ["RJ3", "RJ2", "RJ1"]


def test_both_queues_share_the_background_cap(tmp_path):
    """60 background reads per hour across ordinary and enrichment reads,
    also when both queues have work."""
    transport = FakeTransport()
    transport.route("product.json", _english_for_every_work)
    ctx, _ = make_context(tmp_path, transport)
    works = [_work(f"RJ{n:05d}") for n in range(1, 101)]
    _old_works(ctx, *works)
    for n in range(1, 51):
        # The first 50 are covered: only the enrichment queue reads them.
        _place(ctx, ("dlsite", f"RJ{n:05d}", f"g{n}"), ("vndb", f"v{n}", f"g{n}"))
    result = run_source(DlsiteDetailsSource(), ctx)
    assert result.status == "budget"
    assert result.requests == 60
    read = [_workno(request) for request in transport.requests]
    enrichment = [work for work in read if int(work[2:]) <= 50]
    assert len(enrichment) == 30 and len(read) - len(enrichment) == 30
    assert ctx.pacer.remaining("dlsite_details") == 60


def test_fresh_reads_go_before_enrichment(tmp_path):
    """New works are read on the fresh lane first; enrichment waits for the
    background lane."""
    from test_catalog_daemon import START, StepSource, _daemon

    transport = FakeTransport()
    transport.route("product.json", _english_for_every_work)
    transport.route(lambda request: True, json_response({"ok": True}))
    daemon, clock, state = _daemon(
        tmp_path,
        [StepSource("dlsite", sweep=False), DlsiteDetailsSource()],
        transport=transport,
    )
    catalog = daemon._catalog
    catalog.upsert(
        "dlsite_works",
        "product_id",
        [_work("RJ1", "2024-01-01")],
        "2020-01-01T00:00:00Z",
    )
    with catalog.conn:
        catalog.conn.executemany(
            "INSERT INTO game_groups (src, id, group_key) VALUES (?, ?, ?)",
            [("dlsite", "RJ1", "g1"), ("lc", "5", "g1")],
        )
    catalog.upsert(
        "dlsite_works", "product_id", [_work("RJ90", "2001-01-01")], clock.iso()
    )
    assert daemon.run(until=START + 10 * 60) == 0
    read = [
        _workno(request)
        for request in transport.requests
        if "product.json" in request.url
    ]
    assert read == ["RJ90", "RJ1"]
    assert len(state.request_times("dlsite_details", 0, "fresh")) == 1
    assert len(state.request_times("dlsite_details", 0, "background")) == 1


def test_invalid_dates_and_sibling_samples_are_not_evidence():
    from catalog_server.sources.dlsite_details import parse_details

    data = fixture_json(DETAILS)
    data[0]["file_date"] = "2026-02-31"
    data[0]["contents"] = []
    data[0]["image_samples"][0]["workno"] = "RJ01795284"
    data[0]["image_samples"][1]["type"] = "banner"
    parsed = parse_details(data, "RJ01795246")
    assert parsed["file_date"] is None
    assert not parsed["samples"]


def test_a_missing_description_does_not_erase_english_text(tmp_path):
    from catalog_server.sources.dlsite_details import parse_details

    ctx, _ = make_context(tmp_path, FakeTransport())
    _old_works(ctx, _work("RJ01795246"))
    for data in [{"intro_s": "Story"}, {}]:
        details = parse_details([data], "RJ01795246")
        ctx.catalog.set_dlsite_details("RJ01795246", details, ctx.now())
    row = _details_columns(ctx, "RJ01795246")
    assert (row["description"], row["description_language"]) == ("Story", "en")


def test_failed_sample_staging_leaves_the_work_queued(tmp_path, monkeypatch):
    transport = FakeTransport()
    transport.route("product.json", _answers({"RJ01795246": fixture_json(DETAILS)}))
    ctx, _ = make_context(tmp_path, transport)
    _old_works(ctx, _work("RJ01795246"))

    def fail(*args):
        raise OSError("disk full")

    source = DlsiteDetailsSource()
    with monkeypatch.context() as patch:
        patch.setattr(ctx.state, "put_provider_gallery", fail)
        with pytest.raises(OSError, match="disk full"):
            source.backfill_step(ctx)
    assert source.backfill_due(ctx)
    assert _details_columns(ctx, "RJ01795246")["details_checked_at"] is None
    assert source.backfill_step(ctx) is False
    assert ctx.state.provider_gallery("dlsite")["RJ01795246"][1]

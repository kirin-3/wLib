# SPDX-License-Identifier: GPL-3.0-or-later
"""The builder's Anime-Sharing source over real list pages and titles in
`fixtures/animesharing/` (read 2026-12-10)."""

import json
from pathlib import Path

import pytest

from catalog_fakes import FakeTransport, make_context, rows
from catalog_server.links import rebuild_links
from catalog_server.net import RateLimited, Response
from catalog_server.runner import background_step, fresh_step
from catalog_server.sources import STEPS, get_sources
from catalog_server.sources.animesharing import (
    AnimeSharingSource,
    is_challenge,
    page_url,
    parse_list_page,
    parse_title,
    thread_rows,
)
from catalog_server.store import SOURCE_TABLES
from core.catalog_format import SOURCES

FIXTURES = Path(__file__).parent / "fixtures" / "animesharing"
PAGE1 = (FIXTURES / "list_page1.html").read_bytes()
PAGE2 = (FIXTURES / "list_page2.html").read_bytes()
TITLES = {
    thread["thread_id"]: thread
    for thread in json.loads((FIXTURES / "titles.json").read_text(encoding="utf-8"))[
        "threads"
    ]
}

# thread ID -> (title, maker, posted_on, language, DLsite codes, FANZA codes, version)
EXPECTED = {
    2144998: (
        "もみんちゅ！ ～個人マッサージ店はセイコウ中～",
        "OKKSG",
        "2026-12-09",
        "Japanese",
        ["RJ01748604"],
        [],
        None,
    ),
    2132863: (
        "AI幻想郷",
        "カネトバ",
        "2026-11-25",
        "Japanese",
        ["RJ01776345"],
        [],
        "Ver1.4",
    ),
    2142727: (
        "幼馴染がボくと同じくらい短小のやつに寝取られた",
        "小さいの愛心",
        "2026-11-25",
        "Japanese",
        ["RJ01772911"],
        [],
        "Ver2026.11.27",
    ),
    2140964: (
        "【フルモーションxフルボイス】妊活リフレ 〜人妻を触って堕とすお触りシミュレーション〜",
        "完堕ワイフ",
        "2026-11-27",
        "Japanese",
        [],
        ["d_849347"],
        None,
    ),
    2135988: (
        "おっさんサバイバー 〜魔王の指輪で女冒険者パーティを返り討ちハーレム〜",
        "Lunar Works",
        "2026-11-11",
        "Japanese",
        [],
        ["d_841652"],
        "Ver26.11.24",
    ),
    2125760: (
        "【通常版】転性魔王さまは勇者に勝てない！2",
        "くまのみそふと",
        "2026-11-19",
        "Japanese",
        ["VJ01006865"],
        [],
        None,
    ),
    2132608: (
        "Erotic girl monsters -LEGEND-",
        "藤札",
        "2025-08-05",
        "English",
        ["RJ01437386"],
        [],
        None,
    ),
    2133123: (
        "AI幻想郷",
        "カネトバ",
        "2026-11-25",
        "English, Japanese, Chinese, Other",
        ["RJ01776345"],
        [],
        "v1.4 JP/CN/KR/EN",
    ),
    2144923: (
        "Moving in with Alice-chan!",
        None,
        "2012-10-06",
        "Japanese",
        ["RJ103304"],
        [],
        None,
    ),
    2144692: (
        "Survive3～孤島の生存者達～",
        "星の夢",
        "2019-06-21",
        "Japanese",
        ["RJ251410"],
        [],
        "Ver2.03",
    ),
    2142753: (
        "女体化の甘い罠",
        "2990",
        "2025-07-26",
        "Japanese",
        ["RJ01418544"],
        [],
        None,
    ),
}
# Titles without a DLsite or FANZA code are skipped.
NO_CODE = [
    2139216,
    2137989,
    2135289,
    2132595,
    2132577,
    1797493,
    1051361,
    2145115,
    2145099,
    2145082,
    2143059,
    2143253,
    2143427,
    2084439,
    2145142,
    2144660,
]


def _transport(pages: list[bytes]) -> FakeTransport:
    transport = FakeTransport()

    def answer(request):
        url = request.url
        page = int(url.rsplit("page-", 1)[1]) if "page-" in url else 1
        # Past the last page XenForo shows the last page again.
        return Response(200, pages[min(page, len(pages)) - 1], {})

    transport.route("anime-sharing.com", answer)
    return transport


def _sweep(source, ctx) -> None:
    while not background_step(source, ctx):
        pass


def test_the_step_and_source_are_registered():
    assert STEPS.index("animesharing") == STEPS.index("itch") + 1
    assert "animesharing" in SOURCES and "animesharing" in SOURCE_TABLES
    assert isinstance(get_sources()["animesharing"], AnimeSharingSource)
    assert page_url(1) == "https://www.anime-sharing.com/forums/hentai-games.38/"
    assert page_url(3).endswith("/forums/hentai-games.38/page-3")


@pytest.mark.parametrize("thread_id", sorted(EXPECTED))
def test_each_title_gives_the_expected_fields(thread_id):
    thread = TITLES[thread_id]
    parsed = parse_title(thread["title"], thread["labels"])
    assert parsed is not None
    assert (
        parsed["title"],
        parsed["maker"],
        parsed["posted_on"],
        parsed["language"],
        parsed["dlsite_codes"],
        parsed["fanza_codes"],
        parsed["version_text"],
    ) == EXPECTED[thread_id]


@pytest.mark.parametrize("thread_id", NO_CODE)
def test_titles_without_a_code_are_skipped(thread_id):
    thread = TITLES[thread_id]
    assert parse_title(thread["title"], thread["labels"]) is None


def test_every_fixture_title_with_a_code_parses():
    for thread in TITLES.values():
        if thread["thread_id"] not in NO_CODE:
            assert parse_title(thread["title"], thread["labels"]) is not None


def test_list_pages_give_sticky_and_normal_threads():
    page1 = parse_list_page(PAGE1.decode("utf-8"))
    page2 = parse_list_page(PAGE2.decode("utf-8"))
    assert len(page1) == 55 and sum(bool(t["sticky"]) for t in page1) == 30
    assert len(page2) == 55 and not any(t["sticky"] for t in page2)
    first = page1[0]
    assert first["thread_id"] == 2144998 and first["labels"] == ["[Japanese]"]
    assert first["raw_title"] == TITLES[2144998]["title"]
    assert first["last_post_at"] == "2026-12-09T13:31:25Z"


def test_stored_rows_hold_no_url_but_the_thread_url(tmp_path):
    ctx, _ = make_context(tmp_path, _transport([PAGE1, PAGE2]))
    _sweep(AnimeSharingSource(), ctx)
    stored = rows(ctx.catalog, "SELECT * FROM animesharing_threads")
    assert stored
    columns = [
        r[1] for r in rows(ctx.catalog, "PRAGMA table_info(animesharing_threads)")
    ]
    url_index = columns.index("url")
    for row in stored:
        assert row[url_index] == f"https://www.anime-sharing.com/threads/{row[0]}/"
        others = [value for i, value in enumerate(row) if i != url_index]
        assert not any("http" in str(value) for value in others)


def test_the_sweep_ends_when_the_last_page_repeats(tmp_path):
    transport = _transport([PAGE1, PAGE2])
    ctx, _ = make_context(tmp_path, transport)
    _sweep(AnimeSharingSource(), ctx)
    assert len(transport.requests) == 3
    expected = {
        row["thread_id"]
        for page in (PAGE1, PAGE2)
        for row in thread_rows(parse_list_page(page.decode("utf-8")))
    }
    stored = {
        r[0] for r in rows(ctx.catalog, "SELECT thread_id FROM animesharing_threads")
    }
    assert stored == expected and 2144998 in stored and 1797493 not in stored


def test_codes_are_written_to_links(tmp_path):
    ctx, _ = make_context(tmp_path, _transport([PAGE1]))
    ctx.catalog.upsert(
        "dlsite_works",
        "product_id",
        [{"product_id": "RJ01748604", "title": "x", "url": "d", "site": "maniax"}],
        "2026-12-10T00:00:00Z",
    )
    _sweep(AnimeSharingSource(), ctx)
    rebuild_links(ctx.catalog)
    links = rows(
        ctx.catalog,
        "SELECT src_b, id_b FROM links WHERE src_a = 'animesharing' AND id_a = ?",
        ("2144998",),
    )
    assert links == [("dlsite", "RJ01748604")]
    fanza = rows(
        ctx.catalog,
        "SELECT id_a FROM links WHERE src_b = 'fanza' AND id_b = 'd_849347'",
    )
    assert fanza == [("2140964",)]


@pytest.mark.parametrize(
    "response",
    [
        Response(200, b"<html><head><title>Just a moment...</title></head></html>", {}),
        Response(
            200,
            b'<form id="challenge-form" action="/?__cf_chl_f_tk=x" class="cf-chl-x">',
            {},
        ),
        Response(403, b"Forbidden", {}),
    ],
)
def test_a_challenge_page_pauses_the_source(tmp_path, response):
    transport = FakeTransport()
    transport.route("anime-sharing.com", response)
    ctx, _ = make_context(tmp_path, transport)
    with pytest.raises(RateLimited):
        _sweep(AnimeSharingSource(), ctx)
    assert "animesharing" in ctx.pacer.paused
    # Paused: the next step sends nothing.
    sent = len(transport.requests)
    with pytest.raises(RateLimited):
        _sweep(AnimeSharingSource(), ctx)
    assert len(transport.requests) == sent


def test_a_normal_page_with_the_challenge_script_is_not_a_challenge():
    page = Response(
        200,
        b"<html><head><title>Hentai Games | Anime-Sharing</title>"
        + b'<script src="/cdn-cgi/challenge-platform/scripts/jsd/main.js"></script>',
        {},
    )
    assert not is_challenge(page)
    assert is_challenge(Response(503, b"", {}))


def test_the_fresh_lane_stops_at_older_threads(tmp_path):
    transport = _transport([PAGE1, PAGE2])
    ctx, _ = make_context(tmp_path, transport)
    source = AnimeSharingSource()
    fresh_step(source, ctx)  # before the first sweep: nothing read
    assert not transport.requests
    _sweep(source, ctx)
    normal = [
        str(t["last_post_at"])
        for t in parse_list_page(PAGE1.decode("utf-8"))
        if not t["sticky"]
    ]
    # Every normal thread of page 1 had a post after this time: page 2 is read.
    ctx.state.put("animesharing", "posted_since", min(normal))
    before = len(transport.requests)
    fresh_step(source, ctx)
    assert len(transport.requests) - before == 2
    # A thread of page 1 is older: page 1 is the last page read.
    ctx.state.put("animesharing", "posted_since", max(normal))
    before = len(transport.requests)
    fresh_step(source, ctx)
    assert len(transport.requests) - before == 1


def test_weekly_sweeps_leave_no_page_on_disk(tmp_path):
    """List pages are parsed in memory and never written to the server's disk:
    after two weekly runs that publish, the work folder holds only the two
    stores and an empty snapshots folder, and no stored byte is page HTML."""
    from test_catalog_publish import MemoryStorage

    from catalog_server.runner import run

    ctx, clock = make_context(tmp_path, _transport([PAGE1, PAGE2]))
    source = AnimeSharingSource()
    storage = MemoryStorage()
    for _ in range(2):
        result = run(
            ctx.catalog,
            ctx.state,
            ctx.pacer,
            {"animesharing": source},
            ["animesharing"],
            storage=storage,
            work_dir=str(tmp_path),
            now=clock.iso,
        )
        assert result.sources["animesharing"].sweep_completed
        assert result.manifest is not None
        clock.sleep(8 * 24 * 3600)
    files = sorted(
        path.relative_to(tmp_path).as_posix()
        for path in tmp_path.rglob("*")
        if path.is_file()
    )
    assert {name.split("-")[0] for name in files} == {
        "catalog.sqlite",
        "state.sqlite",
    }
    assert not any((tmp_path / "snapshots").iterdir())
    for name in files:
        data = (tmp_path / name).read_bytes()
        assert b"structItem" not in data and b"<div" not in data, name

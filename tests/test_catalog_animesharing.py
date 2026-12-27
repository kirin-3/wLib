# SPDX-License-Identifier: GPL-3.0-or-later
"""The builder's Anime-Sharing source over real list pages and titles in
`fixtures/animesharing/` (read 2026-12-10)."""

import json
from pathlib import Path

import pytest

from catalog_fakes import FakeTransport, make_context, rows
from catalog_server.links import rebuild_links
from catalog_server.net import HttpStatusError, RateLimited, Response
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
        Response(503, b"<title>Just a moment...</title>", {}),
        Response(503, b"", {"CF-Mitigated": "challenge"}),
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


def test_an_outage_does_not_pause_the_source(tmp_path):
    transport = FakeTransport()
    transport.route(
        "anime-sharing.com", Response(503, b"<h1>Backend fetch failed</h1>", {})
    )
    ctx, _ = make_context(tmp_path, transport)
    with pytest.raises(HttpStatusError):
        _sweep(AnimeSharingSource(), ctx)
    assert not ctx.pacer.paused
    saved = ctx.state.errors("animesharing")
    assert [error.status for error in saved] == [503, 503, 503]
    assert saved[0].text == "Backend fetch failed"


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


# --- Versions and language words (enrich-community-provider-metadata) --------


@pytest.mark.parametrize(
    ("raw", "version_text", "version", "title"),
    [
        ("[261125][Ver.1.3] Game [RJ01776345]", "Ver.1.3", "1.3", "Game"),
        ("[261125][X] Game (Ver.1.3) [RJ01776345]", "Ver.1.3", "1.3", "Game"),
        ("[261125][X] Game Ver1.2 [RJ01776345]", "Ver1.2", "1.2", "Game"),
        ("[261125][X] Game Ver.1.2 [RJ01776345]", "Ver.1.2", "1.2", "Game"),
        ("[261125][X] Game 【Ver.1.2】 [RJ01776345]", "Ver.1.2", "1.2", "Game"),
        ("[261125][X] Game [v1.4 JP/EN] [RJ01776345]", "v1.4 JP/EN", "1.4", "Game"),
        (
            "[261125][X] Game (Ver2026.11.27) [RJ01776345]",
            "Ver2026.11.27",
            "2026.11.27",
            "Game",
        ),
    ],
)
def test_explicit_version_markers(raw, version_text, version, title):
    parsed = parse_title(raw, ["[Japanese]"])
    assert (parsed["version_text"], parsed["version"], parsed["title"]) == (
        version_text,
        version,
        title,
    )


@pytest.mark.parametrize(
    "raw",
    [
        # A date in the title, a sequel number, a number word, an edition word.
        "[261125][X] Game (2026.11.27) [RJ01776345]",
        "[261125][X] 転性魔王さまは勇者に勝てない！2 [RJ01776345]",
        "[261125][X] Survive3～孤島～ [RJ01776345]",
        "[261125][X] Game Two Cover 2 [RJ01776345]",
        "[261125][X] Game 製品版 [RJ01776345]",
        "[261125][X] Game Version Two [RJ01776345]",
    ],
)
def test_dates_and_bare_numbers_are_not_versions(raw):
    parsed = parse_title(raw, ["[English]"])
    assert parsed["version_text"] is None and parsed["version"] is None
    # No language marker in these titles: no translation claim either.
    assert parsed["title_languages"] == []


def test_multiple_codes_and_language_alternatives():
    parsed = parse_title(
        "[261125][X] Game [RJ01776345][RJ01776346] [English ver.] JP/CN/KR",
        ["[English]"],
    )
    assert parsed["dlsite_codes"] == ["RJ01776345", "RJ01776346"]
    assert parsed["language"] == "English"
    assert parsed["title_languages"] == ["English", "Japanese", "Chinese", "Korean"]
    alternative = parse_title(TITLES[2133123]["title"], TITLES[2133123]["labels"])
    assert alternative["title_languages"] == [
        "Japanese",
        "Chinese",
        "Korean",
        "English",
    ]
    # The prefix labels stay the uploader's language.
    assert alternative["language"] == "English, Japanese, Chinese, Other"
    assert parse_title("[261125][X] ゲーム 英語版 [RJ01776345]")["title_languages"] == [
        "English"
    ]


def test_new_fields_leave_canonical_placement_unchanged(tmp_path):
    from catalog_server.groups import rebuild_groups

    ctx, _ = make_context(tmp_path, _transport([PAGE1, PAGE2]))
    _sweep(AnimeSharingSource(), ctx)
    rebuild_links(ctx.catalog)
    rebuild_groups(ctx.catalog)
    query = "SELECT src, id, group_key FROM game_groups ORDER BY src, id"
    relations = "SELECT * FROM listing_relations ORDER BY src, id, alt_src, alt_id"
    placed, related = rows(ctx.catalog, query), rows(ctx.catalog, relations)
    assert placed
    ctx.catalog.conn.execute(
        "UPDATE animesharing_threads SET version = NULL, title_languages = '[]'"
    )
    ctx.catalog.conn.commit()
    rebuild_groups(ctx.catalog)
    assert rows(ctx.catalog, query) == placed
    assert rows(ctx.catalog, relations) == related


# --- List previews -------------------------------------------------------------

from datetime import UTC, date, datetime  # noqa: E402

from catalog_server.sources.animesharing import (  # noqa: E402
    PREVIEW_QUALIFICATION,
    PreviewQualification,
    compare_preview_checks,
    preview_hosts,
    preview_rows,
    preview_sample,
)
from core import catalog_format  # noqa: E402

GOOD_THUMB = "https://imgs.anime-sharing.com/_thumbnail/a/plain/https%3A%2F%2Fimages.anime-sharing.com%2Fcover.jpg"
GOOD_PREVIEW = "https://imgs.anime-sharing.com/_preview/b/plain/https%3A%2F%2Fimages.anime-sharing.com%2Fcover.jpg"


def _qualified(**changes):
    record = {
        "first_check": date(2026, 12, 10),
        "repeat_check": date(2027, 1, 12),
        "sample_size": 40,
        "stable": True,
        "cover_role": True,
        "rights_reviewed": True,
        "hosts": ("anime-sharing.com",),
    }
    record.update(changes)
    return PreviewQualification(**record)


def _block(thread_id, *images):
    tags = "".join(f'<img src="{url}" />' for url in images)
    return (
        f'<div class="structItem structItem--thread js-threadListItem-{thread_id}">'
        + tags
        + '<div class="structItem-title">'
        + f'<a href="/threads/x.{thread_id}/" data-tp-primary="on">'
        + f"[261125][X] Game {thread_id} [RJ0177{thread_id:04d}]</a></div>"
        + '<time class="structItem-latestDate" data-timestamp="1796815094"></time></div>'
    )


def _page(*blocks):
    return (
        '<div class="structItemContainer-group js-threadList">' + "".join(blocks)
    ).encode()


def test_previews_are_off_without_a_qualification():
    assert PREVIEW_QUALIFICATION is None
    assert preview_hosts(None) == ()
    assert catalog_format.PREVIEW_HOSTS["animesharing"] == ()


def test_real_list_pages_give_deduplicated_variants_that_are_refused():
    threads = parse_list_page(PAGE2.decode("utf-8"))
    previews = threads[0]["previews"]
    assert [item["variant"] for item in previews] == ["thumbnail", "preview"]
    # Signed proxy to a third-party image host: refused even with the forum's host.
    for item in previews:
        assert not catalog_format.preview_url_allowed(
            "animesharing", item["url"], ("anime-sharing.com",)
        )
    assert (
        preview_rows(threads, [threads[0]["thread_id"]], ("anime-sharing.com",)) == []
    )


@pytest.mark.parametrize(
    "url",
    [
        # The nested target leaves the approved hosts.
        "https://imgs.anime-sharing.com/_preview/b/plain/https%3A%2F%2Fevil.example%2Fx.jpg",
        # Twice encoded, through the forum's own proxy.
        "https://imgs.anime-sharing.com/_preview/b/plain/https%3A%2F%2Fwww.anime-sharing.com%2Fproxy.php%3Fimage%3Dhttps%253A%252F%252Fevil.example%252Fx.jpg",
        # A plain http hop, a signed hop, an unknown outer host, credentials.
        "https://imgs.anime-sharing.com/_preview/b/plain/http%3A%2F%2Fimages.anime-sharing.com%2Fx.jpg",
        "https://imgs.anime-sharing.com/x.jpg?token=abc",
        "https://imgs.anime-sharing.com:0/x.jpg",
        "https://evil.example\\@imgs.anime-sharing.com/x.jpg",
        "https://cdn.example.com/_preview/x.jpg",
        "https://user:pw@imgs.anime-sharing.com/x.jpg",
    ],
)
def test_unapproved_hops_are_refused(url):
    assert not catalog_format.preview_url_allowed(
        "animesharing", url, ("anime-sharing.com",)
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"repeat_check": date(2026, 12, 20)},
        {"sample_size": 5},
        {"stable": False},
        {"cover_role": False},
        {"rights_reviewed": False},
        {"hosts": ()},
    ],
)
def test_an_unmet_condition_keeps_previews_off(changes, monkeypatch):
    monkeypatch.setitem(
        catalog_format.PREVIEW_HOSTS, "animesharing", ("anime-sharing.com",)
    )
    record = _qualified(**changes)
    assert record.unmet()
    assert preview_hosts(record) == ()


def test_a_qualified_preview_seen_twice_is_one_candidate(tmp_path, monkeypatch):
    import catalog_server.sources.animesharing as animesharing

    monkeypatch.setitem(
        catalog_format.PREVIEW_HOSTS, "animesharing", ("anime-sharing.com",)
    )
    monkeypatch.setattr(animesharing, "PREVIEW_HOSTS", catalog_format.PREVIEW_HOSTS)
    page = _page(
        _block(1, GOOD_THUMB, GOOD_PREVIEW, GOOD_PREVIEW),
        _block(
            2,
            "https://imgs.anime-sharing.com/_preview/c/plain/https%3A%2F%2Fevil.example%2Fx.jpg",
        ),
    )
    transport = _transport([page])
    ctx, _ = make_context(tmp_path, transport)
    source = AnimeSharingSource(_qualified())
    assert source.preview_hosts == ("anime-sharing.com",)
    _sweep(source, ctx)
    assert rows(
        ctx.catalog,
        "SELECT src, id, variant, url FROM listing_previews ORDER BY variant",
    ) == [
        ("animesharing", "1", "preview", GOOD_PREVIEW),
        ("animesharing", "1", "thumbnail", GOOD_THUMB),
    ]
    # Only list pages were asked for: no thread page and no image.
    assert transport.requests
    assert all("/forums/hentai-games.38/" in r.url for r in transport.requests)
    # Thread rows keep only the thread URL.
    for (url,) in rows(ctx.catalog, "SELECT url FROM animesharing_threads"):
        assert url.startswith("https://www.anime-sharing.com/threads/")
    assert not any(
        "imgs." in str(value)
        for row in rows(ctx.catalog, "SELECT * FROM animesharing_threads")
        for value in row
    )


def test_without_a_qualification_nothing_is_stored(tmp_path):
    ctx, _ = make_context(
        tmp_path, _transport([_page(_block(1, GOOD_THUMB, GOOD_PREVIEW))])
    )
    _sweep(AnimeSharingSource(), ctx)
    assert rows(ctx.catalog, "SELECT COUNT(*) FROM listing_previews") == [(0,)]


def test_the_sample_is_age_stratified_and_reproducible():
    now = datetime(2026, 12, 10, tzinfo=UTC)
    days = ["2026-12-01", "2026-06-01", "2025-06-01", "2019-06-01"]
    threads = [
        {
            "thread_id": n,
            "sticky": False,
            "last_post_at": f"{days[n // 30]}T00:00:00Z",
        }
        for n in range(120)
    ]
    sample = preview_sample(threads, now, seed="s")
    assert len(sample) == 40
    assert sample == preview_sample(list(reversed(threads)), now, seed="s")
    assert sample != preview_sample(threads, now, seed="other")
    for low in (0, 30, 60, 90):
        assert len([n for n in sample if low <= n < low + 30]) == 10


def test_the_comparison_reports_stability_pairs_and_refusals():
    first = {
        1: [
            {"variant": "preview", "url": GOOD_PREVIEW},
            {"variant": "thumbnail", "url": GOOD_THUMB},
        ],
        2: [{"variant": "preview", "url": GOOD_PREVIEW}],
    }
    second = {1: first[1], 2: [{"variant": "preview", "url": GOOD_PREVIEW + "x"}]}
    report = compare_preview_checks([1, 2, 3], first, second, ("anime-sharing.com",))
    assert report == {
        "sampled": 3,
        "stable": 1,
        "paired": 1,
        "refused": 0,
        "refused_ids": [],
    }
    assert compare_preview_checks([1], first, second, ())["refused_ids"] == [1]


def test_the_qualification_tool_reads_saved_pages_offline(tmp_path, capsys):
    from catalog_server.tools import preview_qualification

    for name in ("first", "second"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "page2.html").write_bytes(PAGE2)
    assert (
        preview_qualification.main(
            [
                str(tmp_path / "first"),
                str(tmp_path / "second"),
                "--now",
                "2026-12-10T00:00:00Z",
                "--seed",
                "x",
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["sampled"] > 0 and report["stable"] == report["sampled"]
    # The real references are refused: no approved host.
    assert report["refused"] == report["sampled"]

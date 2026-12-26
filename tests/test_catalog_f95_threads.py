# SPDX-License-Identifier: GPL-3.0-or-later
"""First-post details of F95 threads."""

import json

import pytest

from catalog_fakes import FakeTransport, fixture_bytes, make_context, rows
from catalog_server.__main__ import main
from catalog_server.net import Response
from catalog_server.runner import run_source
from catalog_server.sources.base import SourceContext
from catalog_server.sources.f95_threads import (
    COUNT_REREAD_KEY,
    F95ThreadsSource,
    first_post_html,
    parse_first_post,
    parse_languages,
)


def _read_queue(source: F95ThreadsSource, ctx: SourceContext) -> None:
    """The fresh check (changed threads), then the backfill to its end."""
    source.incremental(ctx)
    while not source.backfill_step(ctx):
        pass


def _ids(details: dict[str, object]) -> dict[str, list[str]]:
    ids = details["external_ids"]
    assert isinstance(ids, dict)
    return {kind: [entry["id"] for entry in entries] for kind, entries in ids.items()}


def _parse(name: str) -> dict[str, object]:
    return parse_first_post(first_post_html(fixture_bytes(name).decode("utf-8")))


def test_overview_language_and_developer_ids():
    details = _parse("f95_thread_25332.html")
    overview = str(details["overview"])
    assert overview.startswith("A young man from a low-income family")
    # The overview ends at the next section (here "Trailer").
    assert overview.endswith("alcohol, drugs and sex.")
    assert details["language"] == "English"
    assert details["languages"] == ["English"]
    assert details["original_title"] is None
    assert details["aliases"] == []
    # GOG, X and Bluesky links are not among the kept IDs; each ID keeps its link.
    assert details["external_ids"] == {
        "patreon": [
            {"id": "drpinkcake", "url": "https://www.patreon.com/DrPinkCake/overview"}
        ],
        "steam": [
            {
                "id": "1126320",
                "url": "https://store.steampowered.com/app/1126320/Being_a_DIK__Season_1/",
            }
        ],
        "discord": [{"id": "KyCc5E4", "url": "https://discordapp.com/invite/KyCc5E4"}],
    }


def test_original_name_and_aliases():
    details = _parse("f95_thread_323533.html")
    assert details["original_title"] == "欲望牢獄ギャルギャルシティ"
    assert details["aliases"] == ["Gyaru Gyaru City"]
    assert details["language"] == "English (Hoshi2Star MTL)"
    assert details["languages"] == ["English"]
    # Only the first post counts; the second one has its own labels.
    assert details["language"] != "German"


def test_overview_keeps_colons_and_hidden_spoiler_text():
    zelda = str(_parse("f95_thread_323603.html")["overview"])
    assert zelda.startswith("Zelda: Ocarina of Time Remake fan game is ready.\n")
    assert "Malon" in zelda
    janitor = str(_parse("f95_thread_319416.html")["overview"])
    assert "Spoiler" not in janitor
    assert "a game of leverage, temptation" in janitor


def test_translator_links_are_not_developer_ids():
    post = (
        '<div class="bbWrapper"><b>Overview</b>:<br>Text.<br>'
        + "<b>Original Title</b>: 原題<br>"
        + '<b>Developer</b>: Circle <a href="https://www.dlsite.com/maniax/circle/x">DLsite</a> - '
        + '<a href="https://ci-en.dlsite.com/creator/1">Ci-en</a><br>'
        + '<b>Translator</b>: Someone - <a href="https://ko-fi.com/translator">Ko-fi</a><br>'
        + '<b>Store</b>: <a href="https://store.steampowered.com/app/42/Game/">Steam</a><br>'
    )
    details = parse_first_post(post)
    assert details["original_title"] == "原題"
    assert details["overview"] == "Text."
    assert _ids(details) == {"steam": ["42"]}


@pytest.mark.parametrize(
    ("url", "kind", "value"),
    [
        ("https://www.patreon.com/cw/SomeDev", "patreon", "somedev"),
        ("https://patreon.com/SomeDev/posts", "patreon", "somedev"),
        ("https://www.patreon.com/user?u=12345", "patreon", "u:12345"),
        ("https://somedev.itch.io/", "itch", "somedev"),
        ("https://somedev.itch.io/cool-game", "itch", "somedev/cool-game"),
        ("https://itch.io/profile/SomeDev", "itch", "somedev"),
        ("https://subscribestar.adult/some-dev", "subscribestar", "some-dev"),
        ("https://www.subscribestar.com/SomeDev", "subscribestar", "somedev"),
        ("https://ko-fi.com/SomeDev", "kofi", "somedev"),
        ("https://discord.gg/AbC123", "discord", "AbC123"),
        ("https://discord.com/invite/AbC123", "discord", "AbC123"),
        ("https://steamcommunity.com/app/987/", "steam", "987"),
    ],
)
def test_external_id_forms(url, kind, value):
    post = f'<div class="bbWrapper"><b>Developer</b>: Dev <a href="{url}">link</a><br>'
    assert parse_first_post(post)["external_ids"] == {kind: [{"id": value, "url": url}]}


@pytest.mark.parametrize(
    "url",
    [
        "https://www.patreon.com/posts/123",
        "https://ko-fi.com/s/abc",
        "https://x.com/dev",
    ],
)
def test_links_that_are_not_ids_are_skipped(url):
    post = f'<div class="bbWrapper"><b>Developer</b>: Dev <a href="{url}">link</a><br>'
    assert parse_first_post(post)["external_ids"] == {}


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("English", ["English"]),
        ("English (Sonnet 5.5 & Opus 5.5)", ["English"]),
        ("English, Japanese", ["English", "Japanese"]),
        ("Japanese (Original) / English (MTL)", ["Japanese", "English"]),
        ("english + chinese", ["English", "Chinese"]),
        ("English MTL", ["English"]),
        ("Spanish and Portuguese", ["Spanish", "Portuguese"]),
        ("Other", []),
    ],
)
def test_language_names_from_the_free_text(text, names):
    assert parse_languages(text) == names


def test_language_keeps_the_free_text_with_link_names():
    post = (
        '<div class="bbWrapper"><b>Language</b>: English (<a href="https://x.test/a">Sonnet 5.5</a>'
        + ' &amp; <a href="https://x.test/b">Opus 5.5</a>), Japanese<br>'
    )
    details = parse_first_post(post)
    assert details["language"] == "English (Sonnet 5.5 & Opus 5.5), Japanese"
    assert details["languages"] == ["English", "Japanese"]


def test_a_page_without_posts_is_refused():
    with pytest.raises(ValueError, match="no post"):
        first_post_html("<html><body>Just a moment...</body></html>")


# --- The step ----------------------------------------------------------------


def _thread(thread_id: int, ts: int, views: int = 0) -> dict[str, object]:
    return {
        "thread_id": thread_id,
        "title": f"Game {thread_id}",
        "ts": ts,
        "views": views,
        "prefixes": [],
        "tags": [],
        "url": f"https://f95zone.to/threads/{thread_id}/",
    }


def _page(logged_in: bool = True) -> Response:
    body = fixture_bytes("f95_thread_323533.html")
    if not logged_in:
        body = body.replace(b'data-logged-in="true"', b'data-logged-in="false"')
    return Response(200, body)


def _thread_id(url: str) -> int:
    return int(url.rstrip("/").rsplit("/", 1)[1])


def _details(ctx) -> dict[int, tuple[object, ...]]:
    found = rows(
        ctx.catalog,
        "SELECT thread_id, thread_ts, status, original_title, aliases, languages "
        + "FROM f95_thread_details",
    )
    return {row[0]: row[1:] for row in found}


def test_changed_threads_first_then_most_viewed_old_ones(tmp_path):
    transport = FakeTransport()
    transport.route("/threads/", _page())
    ctx, _ = make_context(tmp_path, transport)
    ctx.upsert(
        "f95_threads",
        "thread_id",
        [_thread(1, 100, views=5), _thread(2, 200, views=50)],
    )
    source = F95ThreadsSource()
    # The first run takes the newest feed `ts` as "now": nothing has changed yet.
    _read_queue(source, ctx)
    assert [_thread_id(r.url) for r in transport.requests] == [2, 1]
    assert ctx.state.get("f95_threads", "since_ts") == 200
    status, original, aliases = _details(ctx)[1][1:4]
    assert (status, original, json.loads(str(aliases))) == (
        "ok",
        "欲望牢獄ギャルギャルシティ",
        ["Gyaru Gyaru City"],
    )

    # Thread 1 changes, 3 is new, 4 is old and never read: changed ones first.
    transport.requests.clear()
    ctx.upsert(
        "f95_threads",
        "thread_id",
        [_thread(1, 300, views=5), _thread(3, 250, views=1), _thread(4, 50, views=999)],
    )
    _read_queue(source, ctx)
    assert [_thread_id(r.url) for r in transport.requests] == [1, 3, 4]
    assert _details(ctx)[1][0] == 300

    transport.requests.clear()
    _read_queue(source, ctx)
    assert transport.requests == []


@pytest.mark.parametrize(
    ("rating", "expected"),
    [
        (b'<div class="f95rv-banner-count">1,234 reviews</div>', 1234),
        (b'<div class="f95rv-banner-count">No reviews yet</div>', 0),
        (b'<div class="f95rv-banner-count">0 reviews</div>', 0),
        # Fewer than 5 ratings: F95 shows the count with a note and no score.
        (
            b'<div class="f95rv-banner "><div class="f95rv-banner-side">'
            b'<a href="/threads/x.1/reviews/" class="f95rv-banner-count">'
            b"1 ratings &middot; a score shows from 5 ratings</a></div></div>",
            1,
        ),
        (
            b'<div class="br-widget bratr-rating">'
            b'<span class="bratr-vote-content">1 vote</span></div>',
            1,
        ),
        (b'<div class="f95rv-banner-count">4.7 out of 5</div>', None),
        (b'<div class="f95rv-banner-count">1,23 reviews</div>', None),
        (b'<div class="renamed-count">7 reviews</div>', None),
        (b"", None),
    ],
)
def test_thread_reader_collects_the_f95_review_count(tmp_path, rating, expected):
    transport = FakeTransport()
    page = _page()
    transport.route("/threads/1/", Response(200, page.text().encode() + rating))
    ctx, _ = make_context(tmp_path, transport)
    ctx.upsert("f95_threads", "thread_id", [_thread(1, 10)])
    _read_queue(F95ThreadsSource(), ctx)

    assert ctx.catalog.conn.execute(
        "SELECT rating_count, rating_count_attempted FROM f95_thread_details WHERE thread_id = 1"
    ).fetchone() == (expected, 1)
    assert ctx.catalog.f95_details_queue(since_ts=20, limit=10) == []
    assert len(transport.requests) == 1


def test_missing_and_unreadable_threads_are_kept_so_the_queue_moves(tmp_path):
    transport = FakeTransport()
    # F95's own "not found" page, logged in.
    transport.route(
        "/threads/1/", Response(404, b'<html data-logged-in="true">Not found</html>')
    )
    transport.route(
        "/threads/2/",
        Response(200, b'<html data-logged-in="true"><body></body></html>'),
    )
    transport.route("/threads/3/", _page())
    ctx, _ = make_context(tmp_path, transport)
    ctx.upsert(
        "f95_threads", "thread_id", [_thread(1, 30), _thread(2, 20), _thread(3, 10)]
    )
    _read_queue(F95ThreadsSource(), ctx)
    statuses = {thread_id: values[1] for thread_id, values in _details(ctx).items()}
    assert statuses == {1: "missing", 2: "unreadable", 3: "ok"}


def test_a_logged_out_page_stops_the_step_without_storing_it(tmp_path):
    transport = FakeTransport()
    transport.route("/threads/", _page(logged_in=False))
    ctx, _ = make_context(tmp_path, transport)
    ctx.upsert("f95_threads", "thread_id", [_thread(1, 10)])
    result = run_source(F95ThreadsSource(), ctx)
    assert result.status == "error"
    assert "no login" in str(result.detail)
    assert _details(ctx) == {}


def test_the_step_stops_at_its_own_budget(tmp_path):
    transport = FakeTransport()
    transport.route("/threads/", _page())
    ctx, _ = make_context(tmp_path, transport)
    # Every thread is new since the last check, so the fresh check reads them.
    ctx.state.put("f95_threads", "since_ts", 0)
    ctx.upsert("f95_threads", "thread_id", [_thread(n, n) for n in range(1, 101)])
    result = run_source(F95ThreadsSource(), ctx)
    assert result.status == "budget"
    assert result.requests == 70
    assert len(_details(ctx)) == 70
    # The feed's own budget is untouched.
    assert ctx.pacer.remaining("f95") == 70


def test_the_backfill_stops_at_its_background_budget(tmp_path):
    transport = FakeTransport()
    transport.route("/threads/", _page())
    ctx, _ = make_context(tmp_path, transport)
    ctx.upsert("f95_threads", "thread_id", [_thread(n, n) for n in range(1, 101)])
    result = run_source(F95ThreadsSource(), ctx)
    assert result.status == "budget"
    assert result.requests == 16
    assert len(ctx.state.request_times("f95_threads", 0, "background")) == 16
    assert ctx.pacer.remaining("f95_threads") == 54


def test_the_fresh_check_reads_changed_threads_and_a_background_step_one_old_one(
    tmp_path,
):
    transport = FakeTransport()
    transport.route("/threads/", _page())
    ctx, _ = make_context(tmp_path, transport)
    ctx.upsert("f95_threads", "thread_id", [_thread(1, 100, views=5)])
    ctx.state.put("f95_threads", "since_ts", 150)
    ctx.upsert(
        "f95_threads",
        "thread_id",
        [_thread(2, 200), _thread(3, 300), _thread(4, 50, views=9)],
    )
    source = F95ThreadsSource()
    assert ctx.catalog.f95_details_queue(150, 10, "changed") == [(3, 300), (2, 200)]
    assert ctx.catalog.f95_details_queue(150, 10, "backfill") == [(4, 50), (1, 100)]
    with ctx.pacer.using_lane("fresh"):
        source.incremental(ctx)
    assert [_thread_id(r.url) for r in transport.requests] == [3, 2]
    assert source.backfill_due(ctx)
    with ctx.pacer.using_lane("background"):
        assert source.backfill_step(ctx) is False
    assert [_thread_id(r.url) for r in transport.requests] == [3, 2, 4]
    assert len(ctx.state.request_times("f95_threads", 0, "fresh")) == 2
    assert len(ctx.state.request_times("f95_threads", 0, "background")) == 1


def test_cli_skips_thread_pages_without_the_login(tmp_path, monkeypatch, caplog):
    monkeypatch.delenv("WLIB_CATALOG_F95_COOKIE", raising=False)
    monkeypatch.delenv("WLIB_CATALOG_BROWSER_SITES", raising=False)
    transport = FakeTransport()
    caplog.set_level("INFO")
    code = main(
        [
            "--data-dir",
            str(tmp_path),
            "run",
            "--no-publish",
            "--sources",
            "f95_threads",
        ],
        transport=transport,
    )
    assert code == 0
    assert transport.requests == []
    assert "f95_threads: skipped" in caplog.text


def test_cli_reads_thread_pages_through_the_logged_in_browser(tmp_path, monkeypatch):
    from test_catalog_browser import COOKIE, FakeBrowser, FakePage

    from catalog_server.browser import BrowserTransport, f95_login_cookies
    from catalog_server.store import CatalogStore

    monkeypatch.setenv("WLIB_CATALOG_F95_COOKIE", COOKIE)
    monkeypatch.setenv("WLIB_CATALOG_BROWSER_SITES", "f95")
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    catalog.upsert("f95_threads", "thread_id", [_thread(7, 10)], "2026-11-17T00:00:00Z")
    catalog.close()
    browser = FakeBrowser(
        lambda url: FakePage(200, fixture_bytes("f95_thread_323533.html"))
    )
    plain = FakeTransport()
    code = main(
        [
            "--data-dir",
            str(tmp_path),
            "run",
            "--no-publish",
            "--sources",
            "f95_threads",
        ],
        transport=plain,
        browser=BrowserTransport(
            cookies=f95_login_cookies(COOKIE), session_factory=browser
        ),
        sleep=lambda seconds: None,
    )
    assert code == 0
    assert plain.requests == []
    assert browser.fetched == [(None, "https://f95zone.to/threads/7/")]
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    try:
        assert rows(catalog, "SELECT thread_id, status FROM f95_thread_details") == [
            (7, "ok")
        ]
    finally:
        catalog.close()


def test_details_from_before_the_languages_column_are_read_again(tmp_path):
    import sqlite3

    from catalog_server.store import CatalogStore

    path = tmp_path / "catalog.sqlite"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE f95_thread_details (thread_id INTEGER PRIMARY KEY, thread_ts INTEGER, "
        + "fetched_at TEXT NOT NULL, status TEXT NOT NULL, overview TEXT, original_title TEXT, "
        + "aliases TEXT NOT NULL DEFAULT '[]', language TEXT, "
        + "external_ids TEXT NOT NULL DEFAULT '{}')"
    )
    conn.execute(
        "INSERT INTO f95_thread_details (thread_id, thread_ts, fetched_at, status, external_ids) "
        + "VALUES (1, 10, 'x', 'ok', '{\"patreon\": [\"old\"]}')"
    )
    conn.commit()
    conn.close()
    catalog = CatalogStore(str(path))
    try:
        assert rows(catalog, "SELECT COUNT(*) FROM f95_thread_details") == [(0,)]
        catalog.upsert_f95_details(
            1, 10, "now", {"status": "ok", "languages": ["English"]}
        )
        assert rows(catalog, "SELECT languages FROM f95_thread_details") == [
            ('["English"]',)
        ]
    finally:
        catalog.close()


@pytest.mark.parametrize("status", [403, 404, 503])
def test_a_page_that_is_not_f95s_stops_the_step_without_storing(tmp_path, status):
    transport = FakeTransport()
    challenge = Response(status, b"<html><title>Just a moment...</title></html>")
    transport.route("/threads/", challenge)
    ctx, _ = make_context(tmp_path, transport)
    ctx.upsert("f95_threads", "thread_id", [_thread(1, 10)])
    result = run_source(F95ThreadsSource(), ctx)
    assert result.status == "error"
    # A 503 already fails in the Pacer after its retries.
    assert ("without its own page" if status != 503 else "HTTP 503") in str(
        result.detail
    )
    assert _details(ctx) == {}


def test_the_step_waits_while_f95_is_rate_limited(tmp_path):
    transport = FakeTransport()
    ctx, _ = make_context(tmp_path, transport)
    ctx.upsert("f95_threads", "thread_id", [_thread(1, 10)])
    ctx.pacer.pause("f95", "rate limited (HTTP 429)")
    result = run_source(F95ThreadsSource(), ctx)
    assert result.status == "rate_limited"
    assert transport.requests == []


def _quick_check(thread_id: int) -> Response:
    # F95's /quick-check/ returns HTTP 200 with a logged-in XenForo shell and no post.
    return Response(
        200,
        b'<html id="XF" data-logged-in="true"><body>Quick check</body></html>',
        url=f"https://f95zone.to/quick-check/?t={thread_id}",
    )


def test_quick_check_tries_one_more_page_then_pauses_24_hours(tmp_path):
    transport = FakeTransport()
    transport.route("/threads/1/", _quick_check(1))
    transport.route("/threads/2/", _quick_check(2))
    transport.route("/threads/3/", _page())
    ctx, clock = make_context(tmp_path, transport)
    ctx.upsert(
        "f95_threads",
        "thread_id",
        [_thread(1, 10, views=30), _thread(2, 20, views=20), _thread(3, 30, views=10)],
    )
    # Existing details on thread 1 must stay untouched (not marked kept_after_failure).
    ctx.catalog.upsert_f95_details(
        1, 5, "earlier", {"status": "ok", "overview": "Keep"}
    )
    ctx.state.put("f95_threads", "since_ts", 0)
    result = run_source(F95ThreadsSource(), ctx)
    assert result.status == "rate_limited"
    assert "/quick-check/" in str(result.detail)
    assert [req.url for req in transport.requests] == [
        "https://f95zone.to/threads/3/",
        "https://f95zone.to/threads/2/",
        "https://f95zone.to/threads/1/",
    ]
    assert "f95_threads" in ctx.pacer.paused
    assert "f95" not in ctx.pacer.paused
    assert ctx.pacer.pause_end("f95_threads") == pytest.approx(
        clock() + 24 * 3600, abs=10
    )
    # Neither thread 2 nor thread 1 was overwritten with unreadable / kept_after_failure.
    row1 = ctx.catalog.conn.execute(
        "SELECT status, overview, kept_after_failure FROM f95_thread_details WHERE thread_id = 1"
    ).fetchone()
    assert row1 == ("ok", "Keep", 0)
    assert ctx.catalog.conn.execute(
        "SELECT COUNT(*) FROM f95_thread_details WHERE thread_id = 2"
    ).fetchone() == (0,)
    # While paused, a follow-up run sends no requests.
    before = len(transport.requests)
    again = run_source(F95ThreadsSource(), ctx)
    assert again.status == "rate_limited"
    assert len(transport.requests) == before


def test_quick_check_in_backfill_tries_one_more_page_then_pauses_24_hours(tmp_path):
    transport = FakeTransport()
    transport.route("/threads/1/", _quick_check(1))
    transport.route("/threads/2/", _quick_check(2))
    ctx, clock = make_context(tmp_path, transport)
    ctx.upsert(
        "f95_threads",
        "thread_id",
        [_thread(1, 10, views=100), _thread(2, 20, views=50)],
    )
    result = run_source(F95ThreadsSource(), ctx)
    assert result.status == "rate_limited"
    assert [req.url for req in transport.requests] == [
        "https://f95zone.to/threads/1/",
        "https://f95zone.to/threads/2/",
    ]
    assert _details(ctx) == {}
    assert ctx.pacer.pause_end("f95_threads") == pytest.approx(
        clock() + 24 * 3600, abs=10
    )


def test_one_off_quick_check_does_not_pause_when_next_thread_succeeds(tmp_path):
    transport = FakeTransport()
    transport.route("/threads/2/", _quick_check(2))
    transport.route("/threads/1/", _page())
    ctx, _ = make_context(tmp_path, transport)
    ctx.upsert(
        "f95_threads",
        "thread_id",
        [_thread(2, 200), _thread(1, 100)],
    )
    ctx.state.put("f95_threads", "since_ts", 0)
    source = F95ThreadsSource()
    source.incremental(ctx)
    assert "f95_threads" not in ctx.pacer.paused
    assert [req.url for req in transport.requests] == [
        "https://f95zone.to/threads/2/",
        "https://f95zone.to/threads/1/",
    ]
    # Thread 1 was stored; thread 2 was left unread instead of unreadable.
    assert set(_details(ctx)) == {1}


def test_until_swept_all_means_the_sources_with_a_sweep():
    from catalog_server.__main__ import build_parser

    args = build_parser().parse_args(["run", "--until-swept", "all"])
    assert "f95_threads" not in args.until_swept
    with pytest.raises(SystemExit):
        build_parser().parse_args(["run", "--until-swept", "f95_threads"])


_STORE_POST = """
<article class="message message--post js-post" data-content="post-1">
<div class="bbWrapper">
<b>Developer</b>: Circle <a href="https://www.dlsite.com/maniax/circle/profile/=/maker_id/RG12345.html">DLsite</a>
 - <a href="https://ci-en.dlsite.com/creator/16683">Ci-en</a><br>
<b>Store</b>: <a href="https://www.dlsite.com/maniax/work/=/product_id/RJ01234567.html">DLsite</a>
 - <a href="https://www.dlsite.com/ecchi-eng/work/=/product_id/rj01234568.html/?locale=en_US">English</a>
 - <a href="https://www.dmm.co.jp/dc/doujin/-/detail/=/cid=d_123456/">FANZA</a><br>
</div>
</article>
"""


def test_dlsite_and_fanza_ids_from_developer_and_store_lines():
    ids = _ids(parse_first_post(first_post_html(_STORE_POST)))
    assert ids["dlsite"] == ["RJ01234567", "RJ01234568"]
    assert ids["dlsite_circle"] == ["RG12345"]
    assert ids["fanza"] == ["d_123456"]
    # Ci-en is a DLsite subdomain but not a work page.
    assert all("ci-en" not in kind for kind in ids)


def test_dlsite_ids_only_from_work_and_circle_pages():
    from catalog_server.sources.post_ids import external_ids

    found = external_ids(
        [
            "https://www.dlsite.com/pro/work/=/product_id/VJ01006293.html",
            "https://www.dlsite.com/home/announce/=/product_id/BJ123456.html",
            "https://www.dlsite.com/maniax/",
            "https://ci-en.dlsite.com/creator/16683",
            "https://www.dlsite.com/maniax/fsr/=/keyword/RJ01234567",
        ]
    )
    assert [entry["id"] for entry in found["dlsite"]] == ["VJ01006293", "BJ123456"]
    assert set(found) == {"dlsite"}


UNDER_FIVE_BANNER = (
    b'<div class="f95rv-banner "><div class="f95rv-banner-side">'
    b'<a href="/threads/x.1/reviews/" class="f95rv-banner-count">'
    b"1 ratings &middot; a score shows from 5 ratings</a></div></div>"
)


def _store_old_read(ctx, thread_id: int, thread_ts: int) -> None:
    """Details read before the parser knew the under-5 banner: ok, no count, tried."""
    ctx.catalog.upsert_f95_details(
        thread_id, thread_ts, "2026-12-01T00:00:00Z", {"status": "ok", "overview": "x"}
    )


def test_threads_read_without_a_count_are_read_again_once(tmp_path):
    transport = FakeTransport()
    page = _page().text().encode()
    transport.route("/threads/1/", Response(200, page + UNDER_FIVE_BANNER))
    transport.route("/threads/2/", Response(200, page))
    ctx, _ = make_context(tmp_path, transport)
    ctx.upsert("f95_threads", "thread_id", [_thread(1, 10), _thread(2, 10)])
    _store_old_read(ctx, 1, 10)
    _store_old_read(ctx, 2, 10)
    assert ctx.catalog.f95_details_queue(since_ts=20, limit=10) == []

    _read_queue(F95ThreadsSource(), ctx)

    assert sorted(_thread_id(r.url) for r in transport.requests) == [1, 2]
    assert rows(
        ctx.catalog,
        "SELECT thread_id, rating_count, rating_count_attempted "
        + "FROM f95_thread_details ORDER BY thread_id",
    ) == [(1, 1, 1), (2, None, 1)]
    assert ctx.state.get("f95_threads", COUNT_REREAD_KEY) == 1

    # Thread 2 still has no count: a later run does not take it again.
    transport.requests.clear()
    _read_queue(F95ThreadsSource(), ctx)
    assert transport.requests == []


def test_changed_threads_come_before_the_count_re_read(tmp_path):
    transport = FakeTransport()
    ctx, _ = make_context(tmp_path, transport)
    ctx.upsert(
        "f95_threads",
        "thread_id",
        [_thread(1, 10, views=999), _thread(3, 30, views=1)],
    )
    _store_old_read(ctx, 1, 10)
    ctx.catalog.upsert_f95_details(
        3,
        10,
        "2026-12-01T00:00:00Z",
        {"status": "ok", "overview": "x", "rating_count": 5},
    )

    since = F95ThreadsSource()._queue_since(ctx)

    assert ctx.catalog.f95_details_queue(since, 10) == [(3, 30), (1, 10)]


def test_old_reads_with_a_japanese_title_and_no_dlsite_link_come_early(tmp_path):
    ctx, _ = make_context(tmp_path, FakeTransport())
    now = "2026-12-01T00:00:00Z"
    ctx.upsert(
        "f95_threads",
        "thread_id",
        [_thread(n, 10, views=1000 - n) for n in range(1, 8)],
    )
    for thread_id, details in {
        1: {"rating_count": 5},
        2: {},
        3: {"rating_count": 5, "original_title": "亡国の姫"},
        4: {"rating_count": 5, "aliases": ["Night Bus", "夜のバス"]},
        5: {"rating_count": 5, "original_title": "繋がった作品"},
        6: {"rating_count": 5, "original_title": "新しい読み取り"},
    }.items():
        ctx.catalog.upsert_f95_details(
            thread_id, 10, now, {"status": "ok", "overview": "x", **details}
        )
    with ctx.catalog.conn:
        # 1 to 5 were read before DLsite IDs were kept; 6 was not. 7 was never read.
        ctx.catalog.conn.execute(
            "UPDATE f95_thread_details SET ids_version = 0, "
            + "rating_count_attempted = 0 WHERE thread_id <= 5"
        )
        ctx.catalog.conn.execute(
            "INSERT INTO links (src_a, id_a, src_b, id_b, origin) "
            + "VALUES ('f95', '5', 'dlsite', 'RJ01000001', 'title')"
        )

    queue = ctx.catalog.f95_details_queue(20, 10, "backfill")

    # Never read, then the unlinked Japanese titles, then no count, then the rest.
    assert [thread_id for thread_id, _ts in queue] == [7, 3, 4, 2, 1, 5]


# --- Optional first-post labels (enrich-community-provider-metadata) ---------


def test_optional_labels_from_real_first_posts():
    translated = _parse("f95_thread_323533.html")
    assert translated["os_text"] == "Windows"
    assert translated["platforms"] == ["windows"]
    assert translated["release_text"] == "2025-08-07"
    assert translated["released_at"] == "2025-08-07"
    assert translated["thread_updated_at"] == "2026-11-17"
    assert translated["censored_text"] == "Yes (Black Bars)"
    assert translated["censored"] == "yes"
    assert translated["translator"] == "baberuthless"
    # "MTL" in the language line is a hint, not a verified status.
    assert translated["translation_hint"] == "machine"
    native = _parse("f95_thread_25332.html")
    assert native["platforms"] == ["windows", "linux", "mac"]
    assert native["censored"] == "no"
    assert native["translator"] is None and native["translation_hint"] is None


def test_missing_labels_stay_unknown():
    details = parse_first_post('<div class="bbWrapper"><b>Overview</b>:<br>Text.<br>')
    for key in (
        "os_text",
        "release_text",
        "released_at",
        "thread_updated_text",
        "thread_updated_at",
        "edited_at",
        "censored_text",
        "censored",
        "translator",
        "translation_hint",
    ):
        assert details[key] is None, key
    assert details["platforms"] == []


@pytest.mark.parametrize(
    ("line", "raw", "censored"),
    [
        ("Censored: Not known", "Not known", None),
        ("Censored: No information", "No information", None),
        ("Censored: No", "No", "no"),
        ("Censored: Yes (Mosaic)", "Yes (Mosaic)", "yes"),
        ("Censorship: Mosaic", "Mosaic", "yes"),
        ("Censored: Depends on the patch", "Depends on the patch", None),
    ],
)
def test_censorship_keeps_the_text_and_only_clear_values(line, raw, censored):
    details = parse_first_post(f'<div class="bbWrapper">{line}<br>')
    assert (details["censored_text"], details["censored"]) == (raw, censored)


def test_unknown_platforms_and_odd_dates_give_no_normalized_value():
    details = parse_first_post(
        '<div class="bbWrapper">OS: PS Vita, Win64, Mac OS<br>'
        + "Release Date: Coming soon<br>Thread Updated: 2026-13-40<br>"
    )
    assert details["os_text"] == "PS Vita, Win64, Mac OS"
    assert details["platforms"] == ["windows", "mac"]
    assert details["release_text"] == "Coming soon" and details["released_at"] is None
    assert details["thread_updated_at"] is None


def test_an_edit_after_the_release_keeps_the_three_dates_apart():
    post = (
        '<div class="bbWrapper">Thread Updated: 2026-11-17<br>'
        + "Release Date: 2026-11-16<br>Version: 0.5<br></div>"
        + '<div class="message-lastEdit">Last edited: '
        + '<time datetime="2026-12-01T21:15:00+0900">Dec 1</time></div>'
    )
    details = parse_first_post(post)
    assert details["released_at"] == "2026-11-16"
    assert details["thread_updated_at"] == "2026-11-17"
    assert details["edited_at"] == "2026-12-01T12:15:00Z"
    # No version or release event comes from the edit.
    assert "version" not in details


def test_labels_are_stored_without_more_requests_and_an_edit_reads_once(tmp_path):
    transport = FakeTransport()
    transport.route("/threads/", _page())
    ctx, _ = make_context(tmp_path, transport)
    ctx.upsert("f95_threads", "thread_id", [_thread(1, 100, views=5)])
    source = F95ThreadsSource()
    _read_queue(source, ctx)
    assert len(transport.requests) == 1
    stored = rows(
        ctx.catalog,
        "SELECT platforms, released_at, thread_updated_at, censored, translator, "
        + "translation_hint FROM f95_thread_details WHERE thread_id = 1",
    )
    assert stored == [
        ('["windows"]', "2025-08-07", "2026-11-17", "yes", "baberuthless", "machine")
    ]
    # An edit moves the feed `ts`: one normal read, no extra request.
    ctx.upsert("f95_threads", "thread_id", [_thread(1, 200, views=5)])
    _read_queue(source, ctx)
    assert len(transport.requests) == 2
    assert rows(ctx.catalog, "SELECT version FROM f95_threads WHERE thread_id = 1") == [
        (None,)
    ]


def test_a_failed_read_keeps_the_stored_labels(tmp_path):
    transport = FakeTransport()
    transport.route("/threads/", _page())
    ctx, _ = make_context(tmp_path, transport)
    ctx.upsert("f95_threads", "thread_id", [_thread(1, 100)])
    source = F95ThreadsSource()
    _read_queue(source, ctx)
    transport.routes.clear()
    transport.route(
        "/threads/", Response(404, b'<html data-logged-in="true">Not found</html>')
    )
    ctx.upsert("f95_threads", "thread_id", [_thread(1, 200)])
    _read_queue(source, ctx)
    assert rows(
        ctx.catalog,
        "SELECT status, kept_after_failure, censored FROM f95_thread_details",
    ) == [("ok", 1, "yes")]


def test_label_columns_join_an_old_catalog_without_a_backfill(tmp_path):
    import sqlite3

    from catalog_server.store import F95_LABEL_COLUMNS, IDS_VERSION, CatalogStore

    path = tmp_path / "catalog.sqlite"
    catalog = CatalogStore(str(path))
    catalog.upsert(
        "f95_threads", "thread_id", [_thread(1, 100)], "2026-01-01T00:00:00Z"
    )
    catalog.upsert_f95_details(
        1, 100, "x", {"status": "ok", "languages": ["English"], "rating_count": 3}
    )
    catalog.close()
    conn = sqlite3.connect(path)
    for column in F95_LABEL_COLUMNS:
        conn.execute(f"ALTER TABLE f95_thread_details DROP COLUMN {column}")
    conn.commit()
    conn.close()

    catalog = CatalogStore(str(path))
    try:
        columns = {r[1] for r in rows(catalog, "PRAGMA table_info(f95_thread_details)")}
        assert set(F95_LABEL_COLUMNS) <= columns
        assert rows(
            catalog, "SELECT ids_version, platforms, censored FROM f95_thread_details"
        ) == [(IDS_VERSION, "[]", None)]
        # Nothing goes back to the queue: the labels wait for a normal read.
        assert catalog.f95_details_queue(since_ts=100, limit=10) == []
    finally:
        catalog.close()

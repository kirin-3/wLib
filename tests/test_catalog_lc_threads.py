# SPDX-License-Identifier: GPL-3.0-or-later
"""LewdCorner first-post details (`lc_threads`)."""

import json
import logging
import sqlite3

import pytest

from catalog_fakes import FakeTransport, fixture_bytes, make_context, rows
from catalog_server.net import RateLimited, Response
from catalog_server.runner import run_source
from catalog_server.sources.base import SourceContext
from catalog_server.sources.lc_threads import (
    LcThreadsSource,
    first_post_html,
    page_screenshots,
    parse_first_post,
)
from catalog_server.store import QUEUE_BACKFILL, QUEUE_CHANGED, CatalogStore

NOW = "2026-01-01T00:00:00Z"
CHALLENGE = b"<html><head><title>Just a moment...</title></head><body>cf</body></html>"
NGINX_404 = (
    b"<html>\r\n<head><title>404 Not Found</title></head>\r\n<body></body></html>"
)


def _read_queue(source: LcThreadsSource, ctx: SourceContext) -> None:
    """The fresh check (changed threads), then the backfill to its end."""
    source.incremental(ctx)
    while not source.backfill_step(ctx):
        pass


def _thread(thread_id, ts, views=0):
    return {
        "thread_id": thread_id,
        "title": f"T{thread_id}",
        "ts": ts,
        "views": views,
        "url": f"https://lewdcorner.com/threads/{thread_id}/",
    }


def _details(catalog):
    return {
        row[0]: row[1:]
        for row in rows(
            catalog,
            "SELECT thread_id, status, developer, external_ids FROM lc_thread_details",
        )
    }


def test_custom_fields_and_overview_are_parsed():
    page = fixture_bytes("lc_thread_6.html").decode()
    details = parse_first_post(first_post_html(page))
    assert details["developer"] == "Nun Ya and Fallen Angel Productions"
    assert details["release_text"] == "Apr 27, 2019"
    assert details["released_at"] == "2019-04-27"
    assert details["language"] == "English" and details["languages"] == ["English"]
    assert details["os"] == ["Windows", "Linux", "MacOS", "Android"]
    ids = details["external_ids"]
    assert ids["patreon"] == [
        {"id": "u:5648613", "url": "https://www.patreon.com/user?u=5648613"}
    ]
    assert ids["subscribestar"][0]["id"] == "dark-coven"
    overview = details["overview"]
    assert overview.startswith("You're the descendant of the infamous occultist")
    # Spoilers (genre, changelog) and the download section are not the overview.
    assert "3DCG" not in overview and "Lilith" not in overview
    assert "DOWNLOAD" not in overview and "example.invalid" not in overview


def test_threads_are_read_and_stored(tmp_path):
    transport = FakeTransport()
    transport.route("/threads/6/", Response(200, fixture_bytes("lc_thread_6.html")))
    ctx, _ = make_context(tmp_path, transport)
    ctx.catalog.upsert("lc_threads", "thread_id", [_thread(6, 100)], NOW)
    _read_queue(LcThreadsSource(), ctx)
    status, developer, ids = _details(ctx.catalog)[6]
    assert (status, developer) == ("ok", "Nun Ya and Fallen Angel Productions")
    assert json.loads(ids)["patreon"][0]["id"] == "u:5648613"
    assert [request.url for request in transport.requests] == [
        "https://lewdcorner.com/threads/6/"
    ]


@pytest.mark.parametrize(
    ("status", "body"),
    # LC's "no permission" page as a guest sees it.
    [
        (
            403,
            fixture_bytes("lc_no_permission.html").replace(
                b'data-logged-in="true"', b'data-logged-in="false"'
            ),
        ),
        (404, NGINX_404),
    ],
)
def test_no_permission_and_not_found_are_missing(tmp_path, status, body):
    transport = FakeTransport()
    transport.route("/threads/7/", Response(status, body))
    ctx, _ = make_context(tmp_path, transport)
    ctx.catalog.upsert("lc_threads", "thread_id", [_thread(7, 100)], NOW)
    _read_queue(LcThreadsSource(), ctx)
    assert _details(ctx.catalog)[7][0] == "missing"
    # The feed row stays as it was.
    assert rows(ctx.catalog, "SELECT title FROM lc_threads WHERE thread_id = 7") == [
        ("T7",)
    ]


@pytest.mark.parametrize("status", [200, 403])
def test_a_challenge_page_stops_the_step_and_stores_nothing(tmp_path, status):
    transport = FakeTransport()
    transport.route("/threads/", Response(status, CHALLENGE))
    ctx, _ = make_context(tmp_path, transport)
    ctx.catalog.upsert("lc_threads", "thread_id", [_thread(8, 100)], NOW)
    result = run_source(LcThreadsSource(), ctx)
    assert result.status == "error" and "without its own page" in (result.detail or "")
    assert _details(ctx.catalog) == {}


def test_queue_reads_changed_threads_first(tmp_path):
    transport = FakeTransport()
    transport.route("/threads/", Response(200, fixture_bytes("lc_thread_6.html")))
    ctx, _ = make_context(tmp_path, transport)
    ctx.catalog.upsert(
        "lc_threads",
        "thread_id",
        [_thread(1, 100, views=1), _thread(2, 200, views=500), _thread(3, 300)],
        NOW,
    )
    ctx.catalog.upsert_lc_details(3, 250, NOW, {"status": "ok"})
    ctx.state.put("lc_threads", "since_ts", 300)
    _read_queue(LcThreadsSource(), ctx)
    order = [request.url.rsplit("/", 2)[-2] for request in transport.requests]
    # Thread 3 changed since its details; then never-read threads by views.
    assert order == ["3", "2", "1"]


def test_skipped_while_the_lc_feed_is_paused(tmp_path):
    transport = FakeTransport()
    ctx, _ = make_context(tmp_path, transport)
    ctx.catalog.upsert("lc_threads", "thread_id", [_thread(1, 100)], NOW)
    ctx.pacer.pause("lc", "rate limited (HTTP 429)")
    with pytest.raises(RateLimited):
        _read_queue(LcThreadsSource(), ctx)
    assert transport.requests == []


def _premium(thread_id, ts, **extra):
    return {
        **_thread(thread_id, ts),
        "tier": "Premium",
        "version": None,
        "tags": [],
        **extra,
    }


def test_a_plus_page_read_as_a_guest_stores_its_version_and_tags(tmp_path):
    transport = FakeTransport()
    transport.route(
        "/threads/24724/", Response(200, fixture_bytes("lc_thread_24724.html"))
    )
    ctx, _ = make_context(tmp_path, transport)
    ctx.catalog.upsert("lc_threads", "thread_id", [_premium(24724, 100)], NOW)
    _read_queue(LcThreadsSource(), ctx)
    version, tags = rows(ctx.catalog, "SELECT version, tags FROM lc_threads")[0]
    # The Version field, not the "[v1.2.0]" of the listing title.
    assert version == "1.20"
    assert json.loads(tags)[:3] == ["2dcg", "adventure", "censored"]
    assert len(json.loads(tags)) == 18
    assert _details(ctx.catalog)[24724][:2] == ("ok", "opopoworld (おぽぽわーるど)")


def test_a_free_page_keeps_the_feed_version_and_tags(tmp_path):
    transport = FakeTransport()
    transport.route("/threads/6/", Response(200, fixture_bytes("lc_thread_6.html")))
    ctx, _ = make_context(tmp_path, transport)
    ctx.catalog.upsert(
        "lc_threads",
        "thread_id",
        [{**_thread(6, 100), "tier": "Free", "version": "v1.0", "tags": ["3dcg"]}],
        NOW,
    )
    _read_queue(LcThreadsSource(), ctx)
    assert rows(ctx.catalog, "SELECT version, tags FROM lc_threads") == [
        ("v1.0", '["3dcg"]')
    ]


def test_a_logged_in_page_stops_lc_and_stores_nothing(tmp_path):
    page = fixture_bytes("lc_thread_24724.html").replace(
        b'data-logged-in="false"', b'data-logged-in="true"'
    )
    transport = FakeTransport()
    transport.route("/threads/", Response(200, page))
    ctx, _ = make_context(tmp_path, transport)
    ctx.catalog.upsert(
        "lc_threads", "thread_id", [_premium(24724, 100), _premium(2, 50)], NOW
    )
    result = run_source(LcThreadsSource(), ctx)
    assert result.status == "error" and "logged-in" in (result.detail or "")
    assert len(transport.requests) == 1
    assert _details(ctx.catalog) == {}
    assert rows(
        ctx.catalog, "SELECT version FROM lc_threads WHERE thread_id = 24724"
    ) == [(None,)]
    assert "lc_threads" in ctx.pacer.paused


def test_a_lost_feed_login_does_not_stop_the_thread_pages(tmp_path):
    from catalog_server.sources.lc import LcSource

    transport = FakeTransport()
    transport.route(
        "/latest-updates/api", Response(200, fixture_bytes("lc_feed_logged_out.json"))
    )
    transport.route("/threads/6/", Response(200, fixture_bytes("lc_thread_6.html")))
    ctx, _ = make_context(tmp_path, transport)
    ctx.catalog.upsert("lc_threads", "thread_id", [_thread(6, 100)], NOW)
    ctx.state.put("lc", "hwm_ts", 1)
    assert run_source(LcSource(), ctx).status == "error"
    assert run_source(LcThreadsSource(), ctx).status == "ok"
    assert _details(ctx.catalog)[6][0] == "ok"


def test_a_rate_limit_on_the_plus_listing_stops_the_thread_pages(tmp_path):
    transport = FakeTransport()
    ctx, _ = make_context(tmp_path, transport)
    ctx.catalog.upsert("lc_threads", "thread_id", [_thread(1, 100)], NOW)
    ctx.pacer.pause("lc_plus", "rate limited (HTTP 429)")
    result = run_source(LcThreadsSource(), ctx)
    assert result.status == "rate_limited" and "lc_plus" in (result.detail or "")
    assert transport.requests == []


def test_dlsite_ids_from_the_developer_links():
    page = (
        fixture_bytes("lc_thread_6.html")
        .decode()
        .replace(
            "https://subscribestar.adult/dark-coven",
            "https://www.dlsite.com/maniax/work/=/product_id/RJ01234567.html",
        )
    )
    ids = parse_first_post(first_post_html(page))["external_ids"]
    assert ids["dlsite"] == [
        {
            "id": "RJ01234567",
            "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ01234567.html",
        }
    ]


# Thread 172 (2026-12): the cover, then 8 re-uploaded screenshots.
COVER_172 = "https://lewdcorner.com/attachments/cover-jpg.866470/"
SHOTS_172 = [
    f"https://lewdcorner.com/attachments/{name}/"
    for name in (
        "main_menu-png.866474",
        "mm1-png.866475",
        "mm2-png.866476",
        "mm3-png.866477",
        "mm4-png.866479",
        "mm5-png.866480",
        "mm6-png.866481",
        "mm7-2-png.866478",
    )
]
OLD_SHOTS = ["https://lewdcorner.com/attachments/main_menu-webp.2086/"]


def _post(body: str) -> str:
    return (
        '<article class="message message--post"><article class="message-body">'
        + f'<div class="bbWrapper">{body}</div></article></article>'
    )


def _image(url: str) -> str:
    return f'<a href="{url}" target="_blank"><img src="https://x.invalid/t.png" class="bbImage" /></a>'


def test_page_screenshots_are_the_full_attachments_of_the_first_post():
    page = fixture_bytes("lc_thread_172.html").decode()
    # No thumbnails, proxied images, non-image attachments or later posts.
    assert page_screenshots(first_post_html(page), COVER_172) == SHOTS_172


def test_page_screenshots_keep_the_first_image_when_the_cover_differs():
    page = fixture_bytes("lc_thread_172.html").decode()
    assert page_screenshots(first_post_html(page), None) == [COVER_172, *SHOTS_172]


def test_page_screenshots_with_only_offsite_images():
    post = _post(
        _image("https://i.example.invalid/a.png")
        + _image("https://lewdcorner.com/proxy.php?image=x&amp;hash=y")
    )
    assert page_screenshots(first_post_html(post), None) == []


def test_page_screenshots_keep_each_link_once_and_at_most_20():
    urls = [
        f"https://lewdcorner.com/attachments/s{n}-png.{1000 + n}/" for n in range(25)
    ]
    post = _post(_image(urls[0]) + "".join(_image(url) for url in urls))
    assert page_screenshots(first_post_html(post), None) == urls[:20]


def _plus_page(tmp_path, page=None, **row):
    transport = FakeTransport()
    transport.route(
        "/threads/172/",
        page or Response(200, fixture_bytes("lc_thread_172.html")),
    )
    ctx, _ = make_context(tmp_path, transport)
    ctx.catalog.upsert(
        "lc_threads",
        "thread_id",
        [_premium(172, 100, cover_url=COVER_172, screens=OLD_SHOTS, **row)],
        NOW,
    )
    return ctx, transport


def _screens(catalog, thread_id=172):
    found = rows(
        catalog, f"SELECT screens FROM lc_threads WHERE thread_id = {thread_id}"
    )
    return json.loads(found[0][0])


def _cover(catalog, thread_id=172):
    return rows(
        catalog, f"SELECT cover_url FROM lc_threads WHERE thread_id = {thread_id}"
    )[0][0]


def _screens_version(catalog, thread_id=172):
    return rows(
        catalog,
        f"SELECT screens_version FROM lc_thread_details WHERE thread_id = {thread_id}",
    )[0][0]


def test_a_plus_page_replaces_the_stored_screenshots(tmp_path):
    ctx, _ = _plus_page(tmp_path)
    _read_queue(LcThreadsSource(), ctx)
    assert _screens(ctx.catalog) == SHOTS_172
    assert _screens_version(ctx.catalog) == 1


def test_a_plus_page_without_images_keeps_the_stored_screenshots(tmp_path, caplog):
    page = fixture_bytes("lc_thread_172.html").replace(
        b"lewdcorner.com/attachments/", b"example.invalid/attachments/"
    )
    ctx, _ = _plus_page(tmp_path, Response(200, page))
    with caplog.at_level(logging.INFO, "catalog_server.sources.lc_threads"):
        _read_queue(LcThreadsSource(), ctx)
    assert _screens(ctx.catalog) == OLD_SHOTS
    assert _screens_version(ctx.catalog) == 1
    assert "1 Plus pages gave no attachment images" in caplog.text


def test_a_plus_page_with_images_logs_nothing_about_images(tmp_path, caplog):
    ctx, _ = _plus_page(tmp_path)
    with caplog.at_level(logging.INFO, "catalog_server.sources.lc_threads"):
        _read_queue(LcThreadsSource(), ctx)
    assert "no attachment images" not in caplog.text


def test_a_missing_plus_page_keeps_the_screenshots_and_counts_as_read(tmp_path):
    ctx, _ = _plus_page(tmp_path, Response(404, NGINX_404))
    _read_queue(LcThreadsSource(), ctx)
    assert _screens(ctx.catalog) == OLD_SHOTS
    assert _details(ctx.catalog)[172][0] == "missing"
    assert _screens_version(ctx.catalog) == 1


def test_a_free_page_keeps_the_feed_screenshots(tmp_path):
    transport = FakeTransport()
    transport.route("/threads/172/", Response(200, fixture_bytes("lc_thread_172.html")))
    ctx, _ = make_context(tmp_path, transport)
    ctx.catalog.upsert(
        "lc_threads",
        "thread_id",
        [
            {
                **_thread(172, 100),
                "tier": "Free",
                "cover_url": COVER_172,
                "screens": OLD_SHOTS,
            }
        ],
        NOW,
    )
    _read_queue(LcThreadsSource(), ctx)
    assert _cover(ctx.catalog) == COVER_172
    assert _screens(ctx.catalog) == OLD_SHOTS
    # Not a thread without a cover: read once for Plus if it moves there.
    assert _screens_version(ctx.catalog) == 0


def test_premium_screens_write_has_no_ts_guard_but_the_version_has(tmp_path):
    ctx, _ = _plus_page(tmp_path, version="0.6")
    # Read for ts 90 while the thread is at 100: the version is not this ts's.
    _ = ctx.catalog.upsert_lc_premium_details(
        172, 90, NOW, {"status": "ok"}, "0.7", ["x"], SHOTS_172
    )
    assert rows(ctx.catalog, "SELECT version FROM lc_threads") == [("0.6",)]
    assert _screens(ctx.catalog) == SHOTS_172
    _ = ctx.catalog.upsert_lc_premium_details(
        172, 100, NOW, {"status": "ok"}, "0.7", ["x"], []
    )
    assert rows(ctx.catalog, "SELECT version FROM lc_threads") == [("0.7",)]
    assert _screens(ctx.catalog) == SHOTS_172


def test_premium_screens_need_an_ok_status_and_a_premium_row(tmp_path):
    ctx, _ = _plus_page(tmp_path)
    _ = ctx.catalog.upsert_lc_premium_details(
        172, 100, NOW, {"status": "missing"}, None, [], SHOTS_172
    )
    assert _screens(ctx.catalog) == OLD_SHOTS
    ctx.catalog.upsert(
        "lc_threads",
        "thread_id",
        [{**_thread(5, 100), "tier": "Free", "screens": OLD_SHOTS}],
        NOW,
    )
    _ = ctx.catalog.upsert_lc_premium_details(
        5, 100, NOW, {"status": "ok"}, None, [], SHOTS_172
    )
    assert _screens(ctx.catalog, 5) == OLD_SHOTS


def test_screens_version_migration_runs_twice_on_an_old_file(tmp_path):
    path = str(tmp_path / "catalog.sqlite")
    CatalogStore(path).conn.close()
    conn = sqlite3.connect(path)
    _ = conn.execute("ALTER TABLE lc_thread_details DROP COLUMN screens_version")
    _ = conn.execute(
        "INSERT INTO lc_thread_details (thread_id, thread_ts, fetched_at, status) "
        + "VALUES (1, 10, 'x', 'ok')"
    )
    conn.commit()
    conn.close()
    for _ in range(2):
        store = CatalogStore(path)
        assert rows(store, "SELECT screens_version FROM lc_thread_details") == [(0,)]
        store.conn.close()


def _queue_ids(catalog, kind=QUEUE_CHANGED, since=10_000):
    return [thread_id for thread_id, _ts in catalog.lc_details_queue(since, 100, kind)]


def _read_plus(catalog, thread_id, ts, version=0):
    _ = catalog.upsert_lc_details(thread_id, ts, NOW, {"status": "ok"})
    _ = catalog.conn.execute(
        "UPDATE lc_thread_details SET screens_version = ?, ids_version = 2 "
        + "WHERE thread_id = ?",
        (version, thread_id),
    )
    catalog.conn.commit()


def test_plus_rereads_join_the_changed_queue_after_real_changes(tmp_path):
    ctx, _ = make_context(tmp_path, FakeTransport())
    catalog = ctx.catalog
    catalog.upsert(
        "lc_threads",
        "thread_id",
        [
            _premium(1, 100, views=10, cover_url="c"),
            _premium(2, 100, views=500, cover_url="c"),
            _premium(3, 100, views=50, cover_url="c"),
            _premium(4, 300, views=1, tier="Free", cover_url="c"),  # changed
            _premium(5, 100, views=9999, tier="Free", cover_url="c"),  # unchanged
            _premium(6, 200, views=1, cover_url="c"),  # Plus, changed
            _premium(7, 100, views=9999, cover_url="c"),  # Plus, read with screenshots
        ],
        NOW,
    )
    for thread_id in (1, 2, 3, 7):
        _read_plus(catalog, thread_id, 100, 1 if thread_id == 7 else 0)
    _read_plus(catalog, 4, 250)
    _read_plus(catalog, 5, 100)
    _read_plus(catalog, 6, 150)
    # Changed threads newest first, then Plus re-reads most viewed first.
    assert _queue_ids(catalog) == [4, 6, 2, 3, 1]
    assert _queue_ids(catalog, QUEUE_BACKFILL) == []


def test_a_thread_that_changes_during_the_reread_goes_first(tmp_path):
    transport = FakeTransport()
    transport.route("/threads/", Response(200, fixture_bytes("lc_thread_172.html")))
    ctx, _ = make_context(tmp_path, transport)
    catalog = ctx.catalog
    threads = [_premium(n, 100, views=n) for n in range(1, 4)]
    catalog.upsert(
        "lc_threads", "thread_id", [*threads, _premium(9, 100, tier="Free")], NOW
    )
    for thread_id in (1, 2, 3):
        _read_plus(catalog, thread_id, 100)
    _read_plus(catalog, 9, 100)
    source = LcThreadsSource()
    ctx.state.put("lc_threads", "since_ts", 100)
    # Chunks of one thread; thread 9 changes after the first chunk.
    original = catalog.lc_details_queue
    calls = []

    def one_at_a_time(since, limit, kind=None):
        calls.append(1)
        if len(calls) == 2:
            catalog.upsert(
                "lc_threads", "thread_id", [_premium(9, 400, tier="Free")], NOW
            )
        return original(since, 1, kind)

    catalog.lc_details_queue = one_at_a_time
    source.incremental(ctx)
    order = [int(request.url.rsplit("/", 2)[-2]) for request in transport.requests]
    assert order == [3, 9, 2, 1]
    # Each re-read thread left the queue after one read.
    catalog.lc_details_queue = original
    assert _queue_ids(catalog) == []
    assert all(_screens_version(catalog, n) == 1 for n in (1, 2, 3))


def test_never_read_and_old_id_threads_keep_their_order(tmp_path):
    ctx, _ = make_context(tmp_path, FakeTransport())
    catalog = ctx.catalog
    catalog.upsert(
        "lc_threads",
        "thread_id",
        [
            _premium(1, 100, views=5, tier="Free", cover_url="c"),
            _premium(2, 100, views=50, tier="Free", cover_url="c"),
            _premium(3, 100, views=9999, tier="Free", cover_url="c"),
            _premium(4, 100, views=1, cover_url="c"),
        ],
        NOW,
    )
    _ = catalog.upsert_lc_details(3, 100, NOW, {"status": "ok"})
    _ = catalog.conn.execute("UPDATE lc_thread_details SET ids_version = 0")
    catalog.conn.commit()
    _read_plus(catalog, 4, 100)
    assert _queue_ids(catalog, QUEUE_BACKFILL, since=1000) == [2, 1, 3]
    assert _queue_ids(catalog, QUEUE_CHANGED, since=1000) == [4]


def test_never_read_plus_threads_join_the_reread_unless_they_are_new(tmp_path):
    # Plus threads with no details, or details only from the Atlas import, have
    # screenshots from the feed or Atlas too: the fast re-read covers them.
    ctx, _ = make_context(tmp_path, FakeTransport())
    catalog = ctx.catalog
    catalog.upsert(
        "lc_threads",
        "thread_id",
        [
            _premium(1, 100, views=5, cover_url="c"),  # Plus, no details
            _premium(2, 100, views=50, cover_url="c"),  # Plus, Atlas details only
            _premium(3, 2000, views=1, cover_url="c"),  # Plus, new since `since_ts`
            # Free, no details
            _premium(4, 100, views=9999, tier="Free", cover_url="c"),
        ],
        NOW,
    )
    assert catalog.import_lc_details({2: {"overview": "Atlas text"}}, NOW) == (1, 0)
    # The new thread is a real change and goes first; the others follow by views.
    assert _queue_ids(catalog, QUEUE_CHANGED, since=1000) == [3, 2, 1]
    assert _queue_ids(catalog, QUEUE_BACKFILL, since=1000) == [4]
    for thread_id in (1, 2, 3):
        _ = catalog.upsert_lc_premium_details(
            thread_id,
            2000 if thread_id == 3 else 100,
            NOW,
            {"status": "missing"},
            None,
            [],
        )
    assert _queue_ids(catalog, QUEUE_CHANGED, since=1000) == []


# --- Images of Free threads --------------------------------------------------

IMAGES = [f"https://lewdcorner.com/attachments/s{n}-png.{1000 + n}/" for n in range(7)]


def _free_page(tmp_path, response, **row):
    """Thread 172 as a Free thread, read once; the context."""
    transport = FakeTransport()
    transport.route("/threads/172/", response)
    ctx, _ = make_context(tmp_path, transport)
    ctx.catalog.upsert(
        "lc_threads", "thread_id", [{**_thread(172, 100), "tier": "Free", **row}], NOW
    )
    _read_queue(LcThreadsSource(), ctx)
    # One read, whatever the page gave.
    assert len(transport.requests) == 1
    assert ctx.catalog.lc_details_queue(0, 10) == []
    return ctx


def _page_with(urls):
    page = '<html data-template="thread_view" data-logged-in="false"><body>'
    body = page + _post("".join(_image(url) for url in urls)) + "</body></html>"
    return Response(200, body.encode())


def test_a_new_free_thread_gets_its_cover_and_screenshots(tmp_path):
    ctx = _free_page(tmp_path, _page_with(IMAGES))
    assert _cover(ctx.catalog) == IMAGES[0]
    assert _screens(ctx.catalog) == IMAGES[1:]
    assert _screens_version(ctx.catalog) == 1


def test_a_free_thread_gets_at_most_20_screenshots_beside_its_cover(tmp_path):
    urls = [f"https://lewdcorner.com/attachments/s-png.{n}/" for n in range(30)]
    ctx = _free_page(tmp_path, _page_with(urls))
    assert _cover(ctx.catalog) == urls[0]
    assert _screens(ctx.catalog) == urls[1:21]


def test_a_stored_cover_is_kept_and_only_the_screenshots_are_filled(tmp_path):
    ctx = _free_page(tmp_path, _page_with(IMAGES), cover_url=IMAGES[2])
    assert _cover(ctx.catalog) == IMAGES[2]
    assert _screens(ctx.catalog) == [url for url in IMAGES if url != IMAGES[2]]


def test_stored_screenshots_are_kept_when_only_the_cover_is_missing(tmp_path):
    ctx = _free_page(tmp_path, _page_with(IMAGES), screens=OLD_SHOTS)
    assert _cover(ctx.catalog) == IMAGES[0]
    assert _screens(ctx.catalog) == OLD_SHOTS


@pytest.mark.parametrize(
    ("response", "status"),
    [
        (_page_with(["https://i.example.invalid/a.png"]), "ok"),
        (Response(404, NGINX_404), "missing"),
        (Response(200, b'<html data-logged-in="false"></html>'), "unreadable"),
    ],
    ids=["no-images", "missing", "unreadable"],
)
def test_a_page_without_images_is_not_read_again_until_it_changes(
    tmp_path, response, status
):
    ctx = _free_page(tmp_path, response)
    assert _details(ctx.catalog)[172][0] == status
    assert _cover(ctx.catalog) is None and _screens(ctx.catalog) == []
    assert _screens_version(ctx.catalog) == 1
    ctx.catalog.upsert("lc_threads", "thread_id", [_thread(172, 200)], NOW)
    assert ctx.catalog.lc_details_queue(0, 10) == [(172, 200)]


# --- Optional fields (enrich-community-provider-metadata) --------------------


def _labels(catalog, thread_id):
    return rows(
        catalog,
        "SELECT status, platforms, version_date, warning_label, warning_text, "
        + f"translation_hint FROM lc_thread_details WHERE thread_id = {thread_id}",
    )


def test_optional_fields_from_free_and_plus_pages():
    free = parse_first_post(first_post_html(fixture_bytes("lc_thread_6.html").decode()))
    assert free["platforms"] == ["windows", "linux", "mac", "android"]
    assert free["version_date_text"] == "Oct 21, 2020"
    assert free["version_date"] == "2020-10-21"
    # Released and updated stay apart.
    assert free["released_at"] == "2019-04-27"
    assert (free["warning_label"], free["warning_text"]) == (
        "Allow others to update?",
        "no",
    )
    assert free["translation_hint"] is None
    plus = parse_first_post(
        first_post_html(fixture_bytes("lc_thread_24724.html").decode())
    )
    assert plus["platforms"] == ["windows"]
    assert plus["version_date"] == "2026-10-13"
    assert plus["translation_hint"] == "fan"


def test_a_partial_page_leaves_missing_fields_unknown():
    page = fixture_bytes("lc_thread_172.html").decode()
    details = parse_first_post(first_post_html(page))
    assert details["platforms"] == []
    for key in (
        "version_date_text",
        "version_date",
        "warning_label",
        "warning_text",
        "translation_hint",
    ):
        assert details[key] is None, key


def test_free_and_plus_reads_store_the_optional_fields(tmp_path):
    transport = FakeTransport()
    transport.route("/threads/6/", Response(200, fixture_bytes("lc_thread_6.html")))
    transport.route(
        "/threads/24724/", Response(200, fixture_bytes("lc_thread_24724.html"))
    )
    ctx, _ = make_context(tmp_path, transport)
    ctx.catalog.upsert(
        "lc_threads", "thread_id", [_thread(6, 100), _premium(24724, 90)], NOW
    )
    _read_queue(LcThreadsSource(), ctx)
    assert len(transport.requests) == 2
    assert _labels(ctx.catalog, 6) == [
        (
            "ok",
            '["windows", "linux", "mac", "android"]',
            "2020-10-21",
            "Allow others to update?",
            "no",
            None,
        )
    ]
    assert _labels(ctx.catalog, 24724)[0][1:3] == ('["windows"]', "2026-10-13")


def test_a_denied_plus_page_keeps_the_stored_fields(tmp_path):
    transport = FakeTransport()
    transport.route(
        "/threads/24724/", Response(200, fixture_bytes("lc_thread_24724.html"))
    )
    ctx, _ = make_context(tmp_path, transport)
    ctx.catalog.upsert("lc_threads", "thread_id", [_premium(24724, 90)], NOW)
    source = LcThreadsSource()
    _read_queue(source, ctx)
    denied = fixture_bytes("lc_no_permission.html").replace(
        b'data-logged-in="true"', b'data-logged-in="false"'
    )
    transport.routes.clear()
    transport.route("/threads/24724/", Response(403, denied))
    ctx.catalog.upsert("lc_threads", "thread_id", [_premium(24724, 200)], NOW)
    _read_queue(source, ctx)
    assert _labels(ctx.catalog, 24724)[0][:3] == ("ok", '["windows"]', "2026-10-13")
    assert rows(
        ctx.catalog,
        "SELECT kept_after_failure FROM lc_thread_details WHERE thread_id = 24724",
    ) == [(1,)]


def test_a_denied_page_never_read_has_unknown_fields(tmp_path):
    denied = fixture_bytes("lc_no_permission.html").replace(
        b'data-logged-in="true"', b'data-logged-in="false"'
    )
    transport = FakeTransport()
    transport.route("/threads/7/", Response(403, denied))
    ctx, _ = make_context(tmp_path, transport)
    ctx.catalog.upsert("lc_threads", "thread_id", [_premium(7, 100)], NOW)
    _read_queue(LcThreadsSource(), ctx)
    # No warning value means unknown, never "no warning".
    assert _labels(ctx.catalog, 7) == [("missing", "[]", None, None, None, None)]


def test_imported_details_have_unknown_optional_fields(tmp_path):
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    try:
        catalog.upsert("lc_threads", "thread_id", [_thread(9, 100)], NOW)
        added, _refreshed = catalog.import_lc_details(
            {9: {"developer": "Dev", "os": ["Windows"], "language": "English"}}, NOW
        )
        assert added == 1
        assert _labels(catalog, 9) == [("ok", "[]", None, None, None, None)]
    finally:
        catalog.close()

# SPDX-License-Identifier: GPL-3.0-or-later
"""Run orchestration, removal marking and the CLI."""

import json
import lzma

import pytest

from catalog_fakes import (
    FakeClock,
    FakeTransport,
    fixture_bytes,
    held_run_lock,
    make_context,
    rows,
)
from catalog_server.__main__ import main
from catalog_server.net import Response
from catalog_server.runner import held_removals, run, run_source
from catalog_server.sources.base import SourceContext
from catalog_server.sources.dlsite import DlsiteSource
from catalog_server.sources.ryuugames import RyuugamesSource
from catalog_server.sources.vndb import VndbSource
from core.catalog_discover import build_index


class FakeSource:
    def __init__(self, name, table, key, *, fail=False):
        self.name = name
        self.table = table
        self.key = key
        self.fail = fail
        self.listed = []
        self.calls = []

    def incremental(self, ctx: SourceContext) -> None:
        self.calls.append("incremental")
        if self.fail:
            raise ConnectionError("timed out")

    def sweep_due(self, ctx):
        return True

    def sweep_step(self, ctx):
        self.calls.append("sweep")
        ctx.upsert(self.table, self.key, self.listed)
        return True

    def reset_sweep(self, ctx):
        pass


def _ryuu_row(post_id, title="T"):
    return {
        "post_id": post_id,
        "title": title,
        "raw_title": title,
        "url": f"u{post_id}",
    }


def test_failing_source_is_recorded_and_others_still_update(tmp_path):
    ctx, clock = make_context(tmp_path, FakeTransport())
    broken = FakeSource("dlsite", "dlsite_works", "product_id", fail=True)
    healthy = FakeSource("ryuugames", "ryuu_posts", "post_id")
    healthy.listed = [_ryuu_row(1)]
    ctx.catalog.upsert(
        "dlsite_works",
        "product_id",
        [{"product_id": "RJ1", "title": "old", "url": "u"}],
        "2026-01-01T00:00:00Z",
    )
    result = run(
        ctx.catalog,
        ctx.state,
        ctx.pacer,
        {"dlsite": broken, "ryuugames": healthy},
        ["dlsite", "ryuugames"],
        storage=None,
        work_dir=str(tmp_path),
        now=clock.iso,
    )
    assert result.sources["dlsite"].status == "error"
    assert "timed out" in (result.sources["dlsite"].detail or "")
    assert result.sources["ryuugames"].status == "ok"
    assert ctx.catalog.count("ryuugames") == 1
    # The failing source's previous data stays.
    assert ctx.catalog.count("dlsite") == 1
    history = ctx.state.recent_runs()[0]["sources"]
    assert {entry["source"]: entry["status"] for entry in history} == {
        "dlsite": "error",
        "ryuugames": "ok",
    }
    assert ctx.state.source_status("dlsite")["last_error"]
    assert ctx.state.source_status("dlsite")["last_success_at"] is None
    assert healthy.calls[0] == "incremental" and "sweep" in healthy.calls


def test_entries_missing_from_two_sweeps_are_marked_removed_and_cleared_on_return(
    tmp_path,
):
    ctx, clock = make_context(tmp_path, FakeTransport())
    source = FakeSource("ryuugames", "ryuu_posts", "post_id")
    sources = {"ryuugames": source}

    def sweep():
        run(
            ctx.catalog,
            ctx.state,
            ctx.pacer,
            sources,
            ["ryuugames"],
            storage=None,
            work_dir=str(tmp_path),
            now=clock.iso,
        )
        clock.now += 86400
        return dict(rows(ctx.catalog, "SELECT post_id, removed_at FROM ryuu_posts"))

    source.listed = [_ryuu_row(1), _ryuu_row(2)]
    assert sweep() == {1: None, 2: None}
    source.listed = [_ryuu_row(1)]
    # One missed sweep can be a page shift on a live feed, not a removal.
    assert sweep() == {1: None, 2: None}
    third = sweep()
    assert third[1] is None and third[2] is not None
    source.listed = [_ryuu_row(1), _ryuu_row(2)]
    assert sweep() == {1: None, 2: None}


@pytest.mark.parametrize("source_cls", [DlsiteSource, RyuugamesSource, VndbSource])
def test_full_resweeps_of_unbudgeted_sources_wait_a_week(tmp_path, source_cls):
    ctx, clock = make_context(tmp_path, FakeTransport())
    source = source_cls()
    assert source.sweep_due(ctx)  # first full load
    ctx.state.mark_sweep_completed(source.name, clock.iso())
    clock.now += 6 * 86400
    assert not source.sweep_due(ctx)
    clock.now += 86400
    assert source.sweep_due(ctx)


def test_interrupted_periodic_sweep_resumes_before_the_week_is_up(tmp_path):
    ctx, clock = make_context(tmp_path, FakeTransport())
    source = DlsiteSource()
    ctx.state.mark_sweep_completed(source.name, clock.iso())
    ctx.state.put(source.name, "sweep_started_at", clock.iso())
    assert source.sweep_due(ctx)


def test_cli_run_no_publish_ryuugames(tmp_path, capsys):
    transport = FakeTransport()
    transport.route(
        "/wp-json/wp/v2/posts",
        Response(200, fixture_bytes("ryuugames_posts.json"), {"X-WP-TotalPages": "1"}),
    )
    clock = FakeClock()
    code = main(
        ["--data-dir", str(tmp_path), "run", "--no-publish", "--sources", "ryuugames"],
        transport=transport,
        sleep=clock.sleep,
    )
    assert code == 0
    assert transport.requests and all(
        "ryuugames.com" in request.url for request in transport.requests
    )
    assert main(["--data-dir", str(tmp_path), "status"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["sources"]["ryuugames"]["rows"] == 3
    assert report["runs"][0]["sources"][0]["status"] == "ok"
    assert report["runs"][0]["published"] is None


def test_cli_publish_needs_credentials(tmp_path, monkeypatch):
    for name in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"):
        monkeypatch.delenv(name, raising=False)
    assert main(["--data-dir", str(tmp_path), "run", "--sources", "none"]) == 2


def test_cli_refuses_a_bad_proxy_setting(tmp_path, monkeypatch):
    monkeypatch.setenv("WLIB_CATALOG_DLSITE_PROXY", "socks5://127.0.0.1:1080")
    code = main(
        ["--data-dir", str(tmp_path), "run", "--no-publish", "--sources", "none"]
    )
    assert code == 2


def test_cli_sources_none_only_publishes(tmp_path):
    from test_catalog_publish import MemoryStorage

    storage = MemoryStorage()
    transport = FakeTransport()
    code = main(
        ["--data-dir", str(tmp_path), "run", "--sources", "none", "--force-publish"],
        transport=transport,
        storage_factory=lambda: storage,
    )
    assert code == 0 and transport.requests == []
    assert "v1/manifest.json" in storage.objects


@pytest.mark.parametrize("broken_file", [False, True])
def test_run_publishes_and_records_tag_map_issues(tmp_path, monkeypatch, broken_file):
    from test_catalog_publish import MemoryStorage

    ctx, clock = make_context(tmp_path, FakeTransport())
    path = tmp_path / "map.tsv"
    path.write_text(
        "malformed header\n"
        if broken_file
        else (
            "genre_id\taction\ttarget\tnote\n"
            "1\ttag\tbad F95 tag\tGenre name\n"
            "2\tbad-action\t\tDropped\n"
        ),
        encoding="utf-8",
    )
    vndb_path = tmp_path / "vndb.tsv"
    vndb_path.write_text("tag_id\taction\ttarget\tnote\n", encoding="utf-8")
    steam_path = tmp_path / "steam.tsv"
    steam_path.write_text("tag_id\taction\ttarget\tnote\n", encoding="utf-8")
    itch_path = tmp_path / "itch.tsv"
    itch_path.write_text("tag_slug\taction\ttarget\tnote\n", encoding="utf-8")
    monkeypatch.setattr(
        "catalog_server.runner.MAP_PATHS",
        {"dlsite": path, "vndb": vndb_path, "steam": steam_path, "itch": itch_path},
    )
    storage = MemoryStorage()
    result = run(
        ctx.catalog,
        ctx.state,
        ctx.pacer,
        {},
        [],
        storage=storage,
        work_dir=str(tmp_path),
        now=clock.iso,
        force_publish=True,
    )
    assert result.manifest is not None
    record = ctx.state.recent_runs()[0]["tag_map"]
    if broken_file:
        assert "TSV header" in record["file_problem"]
        assert rows(ctx.catalog, "SELECT site, tag_id FROM tag_map ORDER BY 1") == [
            ("dlsite", "*"),
            ("itch", "*"),
            ("steam", "*"),
            ("vndb", "*"),
        ]
    else:
        assert "unknown F95 tag" in record["changed"][0]
        assert "unknown action" in record["dropped"][0]
        assert rows(
            ctx.catalog,
            "SELECT tag_id, action, target FROM tag_map WHERE site = 'dlsite' "
            + "ORDER BY tag_id",
        ) == [("*", "keep", ""), ("001", "keep", "Genre name")]
    # No tag tree is stored yet, so the record names it.
    assert "no VNDB tag tree" in record["warnings"][0]


def test_cli_refuses_to_publish_an_empty_catalog(tmp_path):
    from test_catalog_publish import MemoryStorage

    storage = MemoryStorage()
    code = main(
        ["--data-dir", str(tmp_path), "run", "--sources", "none"],
        transport=FakeTransport(),
        storage_factory=lambda: storage,
    )
    assert code == 1
    assert storage.objects == {}
    assert not list((tmp_path / "snapshots").glob("*"))


def test_run_refuses_a_catalog_that_lost_most_of_a_source(tmp_path):
    import json

    from test_catalog_publish import MemoryStorage

    from catalog_server.publish import MANIFEST_KEY

    ctx, clock = make_context(tmp_path, FakeTransport())
    storage = MemoryStorage()
    previous = {"sources": {"f95": {"count": 1000, "updated_at": None}}}
    storage.put_bytes(
        MANIFEST_KEY, json.dumps(previous).encode(), "application/json", ""
    )
    ctx.catalog.conn.execute(
        "INSERT INTO f95_threads (thread_id, title, url, first_seen, last_seen) "
        + "VALUES (1, 'Only one', 'https://f95zone.to/threads/1/', 'now', 'now')"
    )
    ctx.catalog.conn.commit()

    result = run(
        ctx.catalog,
        ctx.state,
        ctx.pacer,
        {},
        [],
        storage=storage,
        work_dir=str(tmp_path),
        now=clock.iso,
    )

    assert result.publish_refused == "f95 dropped from 1000 to 1 rows"
    assert json.loads(storage.objects[MANIFEST_KEY]["data"]) == previous
    assert ctx.state.recent_runs()[0]["published"] is None


def test_failed_publish_still_finishes_the_run(tmp_path):
    import pytest

    from test_catalog_publish import MemoryStorage

    ctx, clock = make_context(tmp_path, FakeTransport())
    with pytest.raises(ConnectionError):
        run(
            ctx.catalog,
            ctx.state,
            ctx.pacer,
            {},
            [],
            storage=MemoryStorage(fail_on="v1/"),
            work_dir=str(tmp_path),
            now=clock.iso,
            force_publish=True,
        )
    latest = ctx.state.recent_runs()[0]
    assert latest["finished_at"] and latest["published"] is None
    assert not list((tmp_path / "snapshots").iterdir())


@pytest.mark.parametrize("command", ["run", "serve"])
def test_a_second_builder_exits_while_serve_holds_the_folder(tmp_path, caplog, command):
    from catalog_server.locks import serve_lock

    transport = FakeTransport()
    with serve_lock(str(tmp_path)) as acquired:
        assert acquired
        code = main(
            [
                "--data-dir",
                str(tmp_path),
                command,
                "--no-publish",
                "--sources",
                "ryuugames",
            ],
            transport=transport,
        )
    assert code == 1 and transport.requests == []
    assert "already runs on this data folder" in caplog.text


def test_failed_link_rebuild_still_finishes_the_run(tmp_path, monkeypatch):
    import pytest

    from catalog_server import runner

    def broken(_catalog, _imported=()):
        raise RuntimeError("links failed")

    monkeypatch.setattr(runner, "rebuild_links", broken)
    ctx, clock = make_context(tmp_path, FakeTransport())
    with pytest.raises(RuntimeError):
        run(
            ctx.catalog,
            ctx.state,
            ctx.pacer,
            {},
            [],
            storage=None,
            work_dir=str(tmp_path),
            now=clock.iso,
        )
    latest = ctx.state.recent_runs()[0]
    assert latest["finished_at"] and latest["published"] is None


def _lc_run(tmp_path, monkeypatch, lc_answer):
    """A CLI run of lc, lc_threads and ryuugames, publishing to memory."""
    from test_catalog_browser import FakeBrowser, FakePage
    from test_catalog_publish import MemoryStorage

    from catalog_server.browser import BrowserTransport

    monkeypatch.delenv("WLIB_CATALOG_F95_COOKIE", raising=False)
    monkeypatch.setenv("WLIB_CATALOG_LC_COOKIE", "1%2Ckey")
    monkeypatch.setenv("WLIB_CATALOG_BROWSER_SITES", "lc")
    transport = FakeTransport()
    transport.route(
        "/wp-json/wp/v2/posts",
        Response(200, fixture_bytes("ryuugames_posts.json"), {"X-WP-TotalPages": "1"}),
    )

    # The AI categories have no threads of their own here: `AI` repeats one
    # games thread, `AI+` is empty.
    page = json.loads(fixture_bytes("lc_latest_page.json"))
    one_item = {"items": page["result"]["items"][:1], "total": 1, "hasMore": False}
    no_items = {"items": [], "total": 0, "hasMore": False}

    def answer(url):
        for category, result in (("AI&", one_item), ("AI%2B&", no_items)):
            if f"cat={category}" in url:
                payload = {"status": "ok", "result": result}
                return FakePage(200, json.dumps(payload).encode())
        if "/latest-updates/api" in url:
            return lc_answer
        return FakePage(200, fixture_bytes("lc_thread_6.html"))

    browser = FakeBrowser(answer)
    storage = MemoryStorage()
    clock = FakeClock()
    code = main(
        ["--data-dir", str(tmp_path), "run", "--sources", "lc,lc_threads,ryuugames"],
        transport=transport,
        browser=BrowserTransport(session_factory=browser),
        sleep=clock.sleep,
        storage_factory=lambda: storage,
    )
    manifest = json.loads(storage.objects["v1/manifest.json"]["data"])
    # The website shows `games` as the number of games in Discover.
    raw = tmp_path / "published.sqlite"
    raw.write_bytes(
        lzma.decompress(storage.objects[manifest["snapshot"]["path"]]["data"])
    )
    cards = build_index(raw, tmp_path / "published-index.db").games
    assert manifest["games"] == cards > 0
    return code, manifest, browser


def test_a_failing_lc_feed_still_publishes_the_other_sources(tmp_path, monkeypatch):
    from test_catalog_browser import FakePage

    code, manifest, browser = _lc_run(
        tmp_path, monkeypatch, FakePage(200, fixture_bytes("lc_feed_logged_out.json"))
    )
    assert code == 1
    assert manifest["sources"]["ryuugames"]["count"] == 3
    assert manifest["sources"]["lc"] == {"count": 0, "updated_at": None}
    # lc_threads still runs after a lost feed login; no thread is queued.
    assert all("/latest-updates/api" in url for _, url in browser.fetched)


def test_manifest_lists_lc_with_its_count(tmp_path, monkeypatch):
    from test_catalog_browser import FakePage

    payload = json.loads(fixture_bytes("lc_latest_page.json"))
    payload["result"]["total"] = 90
    payload["result"]["hasMore"] = False
    code, manifest, browser = _lc_run(
        tmp_path, monkeypatch, FakePage(200, json.dumps(payload).encode())
    )
    assert code == 0
    assert manifest["sources"]["lc"]["count"] == 90
    assert manifest["sources"]["lc"]["updated_at"]
    assert any("/threads/" in url for _, url in browser.fetched)


def _plus_listing():
    """The AI Games+ fixture as a one-page listing."""
    import re

    page = fixture_bytes("lc_plus_213_page1.html").decode()
    return re.sub(r'<div class="pageNav">.*?</div>', "", page, flags=re.S).encode()


def test_only_the_lc_feed_is_skipped_without_the_lc_cookie(
    tmp_path, monkeypatch, caplog
):
    monkeypatch.delenv("WLIB_CATALOG_LC_COOKIE", raising=False)
    monkeypatch.delenv("WLIB_CATALOG_BROWSER_SITES", raising=False)
    transport = FakeTransport()
    transport.route(
        "/wp-json/wp/v2/posts",
        Response(200, fixture_bytes("ryuugames_posts.json"), {"X-WP-TotalPages": "1"}),
    )
    transport.route("lewdcorner.com/forums/", Response(200, _plus_listing()))
    transport.route(
        "lewdcorner.com/threads/", Response(200, fixture_bytes("lc_thread_24724.html"))
    )
    clock = FakeClock()
    with caplog.at_level("INFO"):
        code = main(
            [
                "--data-dir",
                str(tmp_path),
                "run",
                "--no-publish",
                "--sources",
                "lc,lc_plus,lc_threads,ryuugames",
            ],
            transport=transport,
            sleep=clock.sleep,
        )
    assert code == 0
    lc_urls = [
        request.url for request in transport.requests if "lewdcorner" in request.url
    ]
    assert not any("/latest-updates/api" in url for url in lc_urls)
    assert any("/forums/119/" in url for url in lc_urls)
    assert any("/forums/213/" in url for url in lc_urls)
    assert any("/threads/" in url for url in lc_urls)
    assert all("Cookie" not in request.headers for request in transport.requests)
    assert "lc: skipped, it needs the LC login cookie" in caplog.text
    assert (
        "lc_threads: skipped" not in caplog.text
        and "lc_plus: skipped" not in caplog.text
    )


def test_guest_lc_steps_send_no_login_cookie_through_the_browser(tmp_path, monkeypatch):
    from test_catalog_browser import FakeBrowser, FakePage

    from catalog_server.browser import BrowserTransport, lc_login_cookies

    monkeypatch.delenv("WLIB_CATALOG_F95_COOKIE", raising=False)
    monkeypatch.setenv("WLIB_CATALOG_LC_COOKIE", "1%2Ckey")
    monkeypatch.setenv("WLIB_CATALOG_BROWSER_SITES", "lc")
    listing = _plus_listing()

    def answer(url):
        if "/latest-updates/api" in url:
            return FakePage(200, fixture_bytes("lc_feed_logged_out.json"))
        if "/forums/" in url:
            return FakePage(200, listing)
        return FakePage(200, fixture_bytes("lc_thread_24724.html"))

    browser = FakeBrowser(answer)
    clock = FakeClock()
    code = main(
        [
            "--data-dir",
            str(tmp_path),
            "run",
            "--no-publish",
            "--sources",
            "lc,lc_plus,lc_threads",
        ],
        transport=FakeTransport(),
        browser=BrowserTransport(
            cookies=lc_login_cookies("1%2Ckey"), session_factory=browser
        ),
        sleep=clock.sleep,
    )
    # The feed lost its login; the guest steps still ran.
    assert code == 1
    assert [url for _, url in browser.fetched][0].endswith("sort=date")
    feed, guest = browser.sessions
    assert feed.options["cookies"][0]["name"] == "xf_user"
    assert guest.options["cookies"] == []
    assert any("/forums/" in url for _, url in browser.fetched)
    assert any("/threads/" in url for _, url in browser.fetched)


def test_status_shows_the_daemon_budgets_and_pauses(tmp_path, capsys):
    import time

    from catalog_server.locks import serve_lock
    from catalog_server.store import open_stores

    now = time.time()
    catalog, state = open_stores(str(tmp_path))
    for offset in (100, 200, 300):
        state.log_request("f95", now - offset, 200, "fresh")
    state.log_request("f95", now - 50, 200, "background")
    state.log_request("f95", now - 7200, 200, "background")
    state.set_pause("dlsite", now + 3600, "rate limited (HTTP 429)")
    state.put("daemon", "publish_slot", 1_800_000_000.0 - 2 * 3600)
    run_id = state.start_run("2027-01-15T06:00:00Z")
    state.finish_run(run_id, "2027-01-15T06:00:05Z", "catalog-x.sqlite.xz")
    catalog.close()
    state.close()

    with serve_lock(str(tmp_path)) as acquired:
        assert acquired
        assert main(["--data-dir", str(tmp_path), "status"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["daemon"] == {
        "running": True,
        "last_publish": "2027-01-15T06:00:05Z",
        "next_publish": "2027-01-15T12:00:00Z",
    }
    assert report["pauses"]["dlsite"]["reason"] == "rate limited (HTTP 429)"
    f95 = report["sources"]["f95"]
    assert (f95["requests_last_hour"], f95["background_requests_last_hour"]) == (4, 1)

    assert main(["--data-dir", str(tmp_path), "status"]) == 0
    assert json.loads(capsys.readouterr().out)["daemon"]["running"] is False


def _add_threads(ctx, first: int, count: int) -> None:
    ctx.catalog.conn.executemany(
        "INSERT INTO f95_threads (thread_id, title, url, first_seen, last_seen) "
        + "VALUES (?, ?, 'https://f95zone.to/threads/1/', 'now', 'now')",
        [
            (i, f"Game number {i} with a longer title")
            for i in range(first, first + count)
        ],
    )
    ctx.catalog.conn.commit()


def test_run_publishes_a_core_patch_from_the_live_core(tmp_path, monkeypatch):
    import json

    from test_catalog_publish import MemoryStorage

    from catalog_server.core_patch import load_base
    from catalog_server.publish import MANIFEST_KEY

    monkeypatch.setenv("WLIB_CATALOG_CORE_PATCHES", "1")
    (tmp_path / "state").mkdir()
    ctx, clock = make_context(tmp_path / "state", FakeTransport())
    storage = MemoryStorage()
    work = tmp_path / "work"

    def one_run(store=storage):
        clock.now += 3600
        return run(
            ctx.catalog,
            ctx.state,
            ctx.pacer,
            {},
            [],
            storage=store,
            work_dir=str(work),
            now=clock.iso,
        )

    _add_threads(ctx, 1, 400)
    first = one_run()
    assert "core_patches" not in first.manifest  # no base yet
    base = load_base(str(work))
    assert base is not None
    assert (base.snapshot_key, base.core_sha256) == (
        first.manifest["snapshot"]["path"],
        first.manifest["snapshot"]["sha256"],
    )

    _add_threads(ctx, 1000, 5)
    second = one_run()
    [descriptor] = second.manifest["core_patches"]
    assert descriptor["base_core_sha256"] == first.manifest["snapshot"]["sha256"]
    assert descriptor["target_core_sha256"] == second.manifest["snapshot"]["sha256"]
    assert descriptor["size"] < second.manifest["snapshot"]["size"]
    assert descriptor["path"] in storage.objects
    assert load_base(str(work)).core_sha256 == second.manifest["snapshot"]["sha256"]
    # Only the kept base stays in the work folder.
    assert not list((work / "snapshots").iterdir())
    assert not list((work / "patches").iterdir())

    # A run whose manifest upload fails keeps the live core as the base.
    _add_threads(ctx, 2000, 5)
    with pytest.raises(ConnectionError):
        one_run(MemoryStorage(fail_on=MANIFEST_KEY))
    assert load_base(str(work)).core_sha256 == second.manifest["snapshot"]["sha256"]
    assert json.loads(storage.objects[MANIFEST_KEY]["data"]) == second.manifest

    # Turning patches off drops the kept base.
    monkeypatch.delenv("WLIB_CATALOG_CORE_PATCHES")
    third = one_run()
    assert "core_patches" not in third.manifest
    assert load_base(str(work)) is None


# --- Held removals -------------------------------------------------------------


class SweepSource(FakeSource):
    """Lists `listed` LC threads (a range of IDs) in one sweep page."""

    def __init__(self, name="lc", tier="Free"):
        super().__init__(name, "lc_threads", "thread_id")
        self.tier = tier

    def list_threads(self, count):
        self.listed = [
            {"thread_id": n, "title": "T", "tier": self.tier, "url": "u"}
            for n in range(count)
        ]


def _sweeps(ctx, clock, source, *counts):
    """One complete sweep for each number of threads the site then lists."""
    for count in counts:
        source.list_threads(count)
        clock.now += 86400
        assert run_source(source, ctx).sweep_completed


def _marked(ctx):
    return rows(
        ctx.catalog, "SELECT COUNT(*) FROM lc_threads WHERE removed_at IS NOT NULL"
    )[0][0]


@pytest.mark.parametrize(("name", "tier"), [("lc", "Free"), ("lc_plus", "Premium")])
def test_an_unusually_large_lc_removal_is_held_until_the_threads_return(
    tmp_path, name, tier
):
    ctx, clock = make_context(tmp_path, FakeTransport())
    source = SweepSource(name, tier)
    _sweeps(ctx, clock, source, 9_900, 8_983)
    # Missing once: nothing to mark or hold yet.
    assert held_removals(ctx.state) == {}
    _sweeps(ctx, clock, source, 8_983)
    assert _marked(ctx) == 0 and ctx.catalog.count(name) == 9_900
    assert ctx.state.get(name, "held_removals") == {"count": 917, "at": clock.iso()}
    # It stays held, and counted, sweep after sweep.
    _sweeps(ctx, clock, source, 8_983)
    assert held_removals(ctx.state) == {name: 917} and _marked(ctx) == 0
    _sweeps(ctx, clock, source, 9_900)
    assert held_removals(ctx.state) == {} and _marked(ctx) == 0


@pytest.mark.parametrize("missing", [7, 50, 60, 198])
def test_usual_lc_removals_are_marked(tmp_path, missing):
    ctx, clock = make_context(tmp_path, FakeTransport())
    source = SweepSource()
    left = 9_900 - missing
    _sweeps(ctx, clock, source, 9_900, left, left)
    assert _marked(ctx) == missing and held_removals(ctx.state) == {}


def test_a_small_step_may_lose_up_to_50_threads(tmp_path):
    ctx, clock = make_context(tmp_path, FakeTransport())
    _sweeps(ctx, clock, SweepSource("lc_plus", "Premium"), 100, 50, 50)
    assert _marked(ctx) == 50


def test_other_sources_hold_no_removal(tmp_path):
    ctx, clock = make_context(tmp_path, FakeTransport())
    source = FakeSource("ryuugames", "ryuu_posts", "post_id")
    for count in (1_000, 100, 100):
        source.listed = [_ryuu_row(n) for n in range(count)]
        clock.now += 86400
        assert run_source(source, ctx).sweep_completed
    assert ctx.catalog.count("ryuugames") == 100
    assert ctx.state.get("ryuugames", "held_removals") is None


def _accept(tmp_path, step="lc"):
    return main(["--data-dir", str(tmp_path), "accept-removals", step])


def test_an_accepted_removal_is_marked_by_the_next_sweep(tmp_path, capsys):
    ctx, clock = make_context(tmp_path, FakeTransport())
    source = SweepSource()
    _sweeps(ctx, clock, source, 9_900, 8_983, 8_983)
    assert _accept(tmp_path) == 0
    assert "917 held entries" in capsys.readouterr().out
    # Accepted: reports no longer name it, and nothing is marked before the sweep.
    assert held_removals(ctx.state) == {} and _marked(ctx) == 0
    _sweeps(ctx, clock, source, 8_983)
    assert _marked(ctx) == 917 and held_removals(ctx.state) == {}
    # The acceptance is used up: the next large removal is held again.
    assert ctx.state.get("lc", "accepted_removals") is None
    _sweeps(ctx, clock, source, 8_066, 8_066)
    assert _marked(ctx) == 917 and held_removals(ctx.state) == {"lc": 917}


@pytest.mark.parametrize(
    ("missing", "marked"), [(1_008, 1_008), (1_009, 0), (3_000, 0)]
)
def test_an_accepted_removal_may_grow_by_ten_percent(tmp_path, missing, marked):
    ctx, clock = make_context(tmp_path, FakeTransport())
    source = SweepSource()
    left = 9_900 - missing
    _sweeps(ctx, clock, source, 9_900, 8_983, 8_983)
    # The site drops more threads: held sweep by sweep until the count is known.
    _sweeps(ctx, clock, source, left)
    assert _accept(tmp_path) == 0
    _sweeps(ctx, clock, source, left)
    assert _marked(ctx) == marked
    assert held_removals(ctx.state) == ({} if marked else {"lc": missing})
    assert ctx.state.get("lc", "accepted_removals") is None


def test_an_acceptance_is_used_up_when_the_threads_come_back(tmp_path):
    ctx, clock = make_context(tmp_path, FakeTransport())
    source = SweepSource()
    _sweeps(ctx, clock, source, 9_900, 8_983, 8_983)
    assert _accept(tmp_path) == 0
    _sweeps(ctx, clock, source, 9_900, 8_983, 8_983)
    assert _marked(ctx) == 0 and held_removals(ctx.state) == {"lc": 917}


def test_accepting_without_a_held_removal_fails_and_changes_nothing(tmp_path, caplog):
    ctx, clock = make_context(tmp_path, FakeTransport())
    _sweeps(ctx, clock, SweepSource(), 9_900, 8_983, 8_983)
    before = ctx.state.items("lc")
    assert _accept(tmp_path, "lc_plus") == 1
    assert "lc_plus holds no removal" in caplog.text
    assert ctx.state.items("lc_plus") == {} and ctx.state.items("lc") == before
    with pytest.raises(SystemExit):
        _accept(tmp_path, "f95")


def test_a_busy_builder_keeps_the_removal_held(tmp_path, monkeypatch, caplog):
    from catalog_server import locks

    ctx, clock = make_context(tmp_path, FakeTransport())
    _sweeps(ctx, clock, SweepSource(), 9_900, 8_983, 8_983)
    monkeypatch.setattr(locks, "TOOL_LOCK_TIMEOUT_SECONDS", 0.2)
    with held_run_lock(tmp_path):
        assert _accept(tmp_path) == 1
    assert "builder busy" in caplog.text
    assert held_removals(ctx.state) == {"lc": 917}
    assert ctx.state.get("lc", "accepted_removals") is None


def test_a_run_reports_held_removals_also_without_the_lc_steps(tmp_path):
    from test_catalog_publish import MemoryStorage

    ctx, clock = make_context(tmp_path, FakeTransport())
    _sweeps(ctx, clock, SweepSource(), 9_900, 8_983, 8_983)
    result = run(
        ctx.catalog,
        ctx.state,
        ctx.pacer,
        {},
        [],
        storage=MemoryStorage(),
        work_dir=str(tmp_path),
        now=clock.iso,
        force_publish=True,
    )
    assert result.held_removals == {"lc": 917}

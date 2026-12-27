# SPDX-License-Identifier: GPL-3.0-or-later
"""The long-running builder: schedule, publish slots, browser restart, stop, watchdog."""

import json
from itertools import pairwise

from catalog_fakes import FakeClock, FakeTransport, json_response
from catalog_server import runner
from catalog_server.__main__ import main
from catalog_server.config import SNAPSHOTS_TO_KEEP
from catalog_server.daemon import Daemon, Watchdog, slot_after, slot_at_or_before
from catalog_server.net import Pacer, Response
from catalog_server.store import CatalogStore, StateStore
from catalog_server.tag_map import TagMapResult
from test_catalog_publish import MemoryStorage

HOUR = 3600.0
# FakeClock starts at 2027-01-15 08:00:00 UTC.
START = 1_800_000_000.0
NOON = START + 4 * HOUR


class StepSource:
    """`fresh_pages` requests per fresh check; an endless sweep of `per_page`-request pages."""

    def __init__(self, name, *, fresh_pages=1, per_page=1, sweep=True):
        self.name = name
        self.fresh_pages = fresh_pages
        self.per_page = per_page
        self.sweep = sweep

    def incremental(self, ctx):
        for page in range(self.fresh_pages):
            ctx.pacer.request(self.name, f"https://{self.name}.invalid/fresh/{page}")
            if page + 1 < self.fresh_pages:
                ctx.checkpoint()

    def sweep_due(self, ctx):
        return self.sweep

    def sweep_step(self, ctx):
        page = ctx.state.get(self.name, "sweep_page", 1)
        for part in range(self.per_page):
            ctx.pacer.request(
                self.name, f"https://{self.name}.invalid/sweep/{page}/{part}"
            )
        ctx.rows += 1
        ctx.state.put(self.name, "sweep_page", page + 1)
        ctx.checkpoint()
        return False

    def reset_sweep(self, ctx):
        ctx.state.put(self.name, "sweep_page", None)


def _ok(transport=None):
    transport = transport or FakeTransport()
    transport.route(lambda request: True, json_response({"ok": True}))
    return transport


def _daemon(tmp_path, sources, *, clock=None, transport=None, **kwargs):
    clock = clock or FakeClock()
    catalog = CatalogStore(str(tmp_path / "catalog.sqlite"))
    state = StateStore(str(tmp_path / "state.sqlite"))
    transports = kwargs.pop("transports", None)
    pacer = Pacer(
        state,
        transport or _ok(),
        clock=clock,
        sleep=clock.sleep,
        may_wait=False,
        transports=transports,
    )
    kwargs.setdefault("storage", None)
    kwargs.setdefault("force_publish", True)
    kwargs.setdefault("sleep", clock.sleep)
    daemon = Daemon(
        catalog,
        state,
        pacer,
        {source.name: source for source in sources},
        [source.name for source in sources],
        work_dir=str(tmp_path),
        clock=clock,
        **kwargs,
    )
    return daemon, clock, state


def _times(state, site, lane=None):
    return state.request_times(site, 0, lane)


def test_publish_slots_are_six_hours_apart():
    assert slot_at_or_before(START) == START - 2 * HOUR
    assert slot_after(START) == NOON
    assert slot_after(NOON) == NOON + 6 * HOUR
    assert slot_at_or_before(NOON) == NOON
    assert slot_after(START + 16 * HOUR) == START + 22 * HOUR  # 00:00 next day


def test_fresh_checks_run_hourly_and_background_steps_are_spaced(tmp_path):
    f95 = StepSource("f95")
    dlsite = StepSource("dlsite", per_page=4)
    daemon, clock, state = _daemon(tmp_path, [f95, dlsite])
    assert daemon.run(until=START + 3 * HOUR - 60) == 0

    fresh = _times(state, "f95", "fresh")
    assert len(fresh) == 3
    for earlier, later in pairwise(fresh):
        assert HOUR <= later - earlier <= HOUR + 30
    # One F95 sweep page every 6 minutes (10 per hour).
    background = _times(state, "f95", "background")
    assert 25 <= len(background) <= 30
    gaps = [later - earlier for earlier, later in pairwise(background)]
    assert all(350 <= gap <= 400 for gap in gaps)
    # One 4-request DLsite page every 2 minutes (120 requests per hour).
    pages = _times(state, "dlsite", "background")[::4]
    gaps = [later - earlier for earlier, later in pairwise(pages)]
    assert all(120 <= gap <= 150 for gap in gaps)
    for start in range(0, len(pages)):
        window = [t for t in pages if pages[start] <= t < pages[start] + HOUR]
        assert len(window) * 4 <= 120


def test_an_idle_daemon_sleeps_until_the_next_due_item(tmp_path):
    clock = FakeClock()
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        clock.sleep(seconds)

    source = StepSource("f95", sweep=False)
    daemon, _, state = _daemon(tmp_path, [source], clock=clock, sleep=sleep)
    passes = []
    pick = daemon._pick

    def counted(now):
        passes.append(now)
        return pick(now)

    daemon._pick = counted
    daemon.run(until=START + HOUR + 10)
    # It wakes exactly when the next fresh check is due.
    assert _times(state, "f95", "fresh") == [START, START + HOUR]
    assert max(sleeps) <= 1.0
    # Between the two checks it looked at least once a minute.
    idle = [now for now in passes if START < now < START + HOUR]
    assert len(idle) >= 59
    assert all(b - a <= 61 for a, b in pairwise(idle))


def test_a_first_start_stores_its_publish_slot(tmp_path):
    from catalog_server.daemon import DAEMON_KEY, SLOT_KEY, slot_after

    daemon, clock, state = _daemon(tmp_path, [])
    stored = state.get(DAEMON_KEY, SLOT_KEY)
    assert isinstance(stored, (int, float))
    assert slot_after(float(stored)) == daemon.next_publish() > clock.now


def test_the_cycle_result_lists_every_served_source(tmp_path):
    daemon, _clock, state = _daemon(tmp_path, [StepSource("f95"), StepSource("vndb")])
    run_id = state.recent_runs()[0]["id"]
    assert isinstance(run_id, int)
    state.record_source(run_id, "f95", "ok", 3, 2, None, "2027-01-15T12:00:00Z")
    result = daemon.cycle_result()
    assert list(result.sources) == ["f95", "vndb"]
    idle = result.sources["vndb"]
    assert (idle.status, idle.rows, idle.requests) == ("ok", 0, 0)
    assert result.sources["f95"].requests == 2


def test_a_restart_keeps_the_hourly_schedule(tmp_path):
    daemon, clock, state = _daemon(tmp_path, [StepSource("f95", sweep=False)])
    daemon.run(until=START + 10)
    state.close()
    clock.now = START + 30 * 60
    daemon, _, state = _daemon(tmp_path, [StepSource("f95", sweep=False)], clock=clock)
    daemon.run(until=START + HOUR + 10)
    assert _times(state, "f95", "fresh") == [START, START + HOUR]


def test_a_publish_happens_at_the_first_page_boundary_after_the_slot(tmp_path):
    storage = MemoryStorage()
    reports = []
    daemon, clock, state = _daemon(
        tmp_path,
        [StepSource("f95"), StepSource("dlsite", per_page=4)],
        storage=storage,
        report=reports.append,
    )
    clock.now = NOON - 3 * 60
    daemon.run(until=NOON + 10 * 60)
    assert len(reports) == 1
    published = reports[0]
    assert published.manifest is not None
    finished = state.recent_runs()[1]["finished_at"]
    assert "2027-01-15T12:00:00Z" <= finished <= "2027-01-15T12:00:30Z"
    # The DLsite page in progress at 12:00 was finished, not cut off.
    dlsite = _times(state, "dlsite", "background")
    assert len(dlsite) % 4 == 0
    assert len(dlsite) == 4 * (state.get("dlsite", "sweep_page") - 1)
    # The run record covers the cycle: every request before the publish.
    sources = {row["source"]: row for row in published_record(state)["sources"]}
    before = [t for t in _times(state, "f95") if t < NOON + 30]
    assert sources["f95"]["requests"] == len(before)
    assert published.sources["f95"].requests == len(before)


def published_record(state):
    return next(run for run in state.recent_runs() if run["published"])


def test_every_publish_report_names_held_removals_until_they_are_accepted(
    tmp_path, monkeypatch
):
    from catalog_server.notify import COLOR_OK, COLOR_WARNING, build_report

    monkeypatch.setattr(runner, "publish_tag_map", lambda *_args: TagMapResult())
    embeds = []

    def report(result):
        payload = build_report(result, sources=frozenset({"lc"}), skipped={})
        embeds.append(payload["embeds"][0])
        if len(embeds) == 2:
            assert runner.accept_held_removals(state, "lc") == 917

    daemon, _clock, state = _daemon(
        tmp_path,
        [StepSource("lc", sweep=False)],
        storage=MemoryStorage(),
        report=report,
    )
    state.put("lc", "held_removals", {"count": 917, "at": "2027-01-15T07:00:00Z"})
    daemon.run(until=NOON + 12 * HOUR + 60)
    assert [embed["color"] for embed in embeds] == [
        COLOR_WARNING,
        COLOR_WARNING,
        COLOR_OK,
    ]
    problems = [
        next(f["value"] for f in embed["fields"] if f["name"] == "Problems")
        for embed in embeds
    ]
    for text in problems[:2]:
        assert "917 entries" in text and "accept-removals lc`" in text
    assert problems[2] == "None."


def test_a_failed_publish_retries_once_after_30_minutes(tmp_path):
    storage = MemoryStorage(fail_on="v1/snapshots/")
    reports = []
    daemon, clock, state = _daemon(
        tmp_path,
        [StepSource("f95", sweep=False)],
        storage=storage,
        report=reports.append,
    )
    clock.now = NOON - 60
    daemon.run(until=NOON + 6 * HOUR + 60)
    attempts = [result.finished_at for result in reports]
    assert [stamp[11:16] for stamp in attempts] == ["12:00", "12:30", "18:00"]
    assert all(result.manifest is None and result.error for result in reports)


def test_the_map_check_runs_once_per_publish_attempt(tmp_path, monkeypatch):
    calls = []

    def fake_map(catalog, state, path):
        calls.append(path)
        return TagMapResult(rows=len(calls), changed=[f"row {len(calls)}"])

    monkeypatch.setattr(runner, "publish_tag_map", fake_map)
    storage = MemoryStorage(fail_on="v1/snapshots/")
    reports = []

    def report(result):
        reports.append(result)
        storage.fail_on = None

    daemon, clock, state = _daemon(
        tmp_path, [StepSource("f95", sweep=False)], storage=storage, report=report
    )
    clock.now = NOON - 60
    daemon.run(until=NOON + HOUR)
    assert len(calls) == 2
    assert [result.tag_map.changed for result in reports] == [["row 1"], ["row 2"]]
    maps = [run["tag_map"] for run in reversed(state.recent_runs()) if run["tag_map"]]
    assert [entry["changed"] for entry in maps] == [["row 1"], ["row 2"]]
    assert reports[1].manifest is not None


def test_retention_keeps_eight_snapshots(tmp_path):
    assert SNAPSHOTS_TO_KEEP == 8
    storage = MemoryStorage()
    daemon, clock, _ = _daemon(
        tmp_path, [StepSource("f95", sweep=False)], storage=storage
    )
    daemon.run(until=START + 60 * HOUR)
    snapshots = storage.list_keys("v1/snapshots/")
    assert len(snapshots) == 8
    manifest = json.loads(storage.objects["v1/manifest.json"]["data"])
    assert manifest["snapshot"]["path"] == max(snapshots)


class FakeBrowser:
    def __init__(self, clock):
        self.clock = clock
        self.requests = []
        self.closed = []

    def __call__(self, request):
        self.requests.append((self.clock(), request.url))
        return json_response({"ok": True})

    def close(self):
        self.closed.append(self.clock())


def test_the_browser_restarts_hourly_and_at_a_publish_only_between_steps(tmp_path):
    clock = FakeClock()
    browser = FakeBrowser(clock)
    dlsite = StepSource("dlsite", per_page=4)
    daemon, _, state = _daemon(
        tmp_path,
        [dlsite],
        clock=clock,
        browser=browser,
        transports={"dlsite": browser},
        storage=MemoryStorage(),
    )
    daemon.run(until=NOON + 30 * 60)
    pages: dict[str, list[float]] = {}
    for at, url in browser.requests:
        if "/sweep/" in url:
            pages.setdefault(url.split("/sweep/")[1].split("/")[0], []).append(at)
    assert len(pages) > 50 and all(len(times) == 4 for times in pages.values())
    for closed in browser.closed:
        assert not any(times[0] < closed < times[-1] for times in pages.values())
    restarts = [t for t in browser.closed if t < NOON]
    # 09:00, 10:00 and 11:00, each at the first page boundary after the hour.
    assert len(restarts) == 3
    assert any(NOON <= t <= NOON + 60 for t in browser.closed)


def test_a_stop_during_a_page_stores_the_page_and_exits(tmp_path):
    transport = FakeTransport()
    holder = {}
    count = {"sent": 0}

    def answer(request):
        count["sent"] += 1
        if count["sent"] == 11:  # The second request of the third page.
            holder["daemon"].request_stop()
        return json_response({"ok": True})

    transport.route(lambda request: True, answer)
    daemon, _, state = _daemon(
        tmp_path, [StepSource("dlsite", per_page=4)], transport=transport
    )
    holder["daemon"] = daemon
    assert daemon.run(until=START + HOUR) == 0
    # The fresh request, then three whole pages; the cursor is on page 4.
    assert count["sent"] == 13
    assert state.get("dlsite", "sweep_page") == 4


def test_a_stop_during_a_publish_waits_for_the_publish(tmp_path):
    holder = {}

    class StoppingStorage(MemoryStorage):
        def put_file(self, key, path, content_type, cache_control):
            holder["daemon"].request_stop()
            super().put_file(key, path, content_type, cache_control)

    storage = StoppingStorage()
    daemon, clock, state = _daemon(
        tmp_path, [StepSource("f95", sweep=False)], storage=storage
    )
    holder["daemon"] = daemon
    clock.now = NOON - 30
    assert daemon.run(until=NOON + HOUR) == 0
    assert "v1/manifest.json" in storage.objects
    assert published_record(state)["published"]
    assert clock() < NOON + 60


def test_the_watchdog_fires_on_a_step_without_a_checkpoint(tmp_path):
    clock = FakeClock()
    fired = []
    watchdog = Watchdog(20 * 60, clock=clock, on_fire=lambda: fired.append(clock()))
    transport = FakeTransport()

    def hung(request):
        clock.now += 21 * 60  # A page that hangs for 21 minutes.
        watchdog.check()  # What the watchdog thread sees meanwhile.
        return json_response({"ok": True})

    transport.route(lambda request: True, hung)
    source = StepSource("dlsite", per_page=1)
    daemon, _, _ = _daemon(
        tmp_path, [source], clock=clock, transport=transport, watchdog=watchdog
    )
    daemon.run(until=START + 10)
    assert fired


def test_the_watchdog_stays_quiet_while_beats_come_or_the_builder_waits():
    clock = FakeClock()
    fired = []
    watchdog = Watchdog(20 * 60, clock=clock, on_fire=lambda: fired.append(1))
    for _ in range(5):
        clock.now += 10 * 60
        watchdog.beat()
        assert not watchdog.check()
    with watchdog.idle():
        clock.now += HOUR
        assert not watchdog.check()
    assert not watchdog.check()
    clock.now += 21 * 60
    assert watchdog.check() and fired == [1]


def test_sigterm_asks_serve_to_stop_at_the_next_boundary(tmp_path, monkeypatch):
    import signal

    from catalog_server import __main__ as cli

    seen = {}

    def fake_run(self, until=None):
        # Call the installed handler: on Windows, os.kill(SIGTERM) ends the
        # whole test process instead of running the handler.
        handler = signal.getsignal(signal.SIGTERM)
        assert callable(handler)
        handler(signal.SIGTERM, None)
        seen["stop"] = self.stop_requested
        return 0

    monkeypatch.setattr(cli.Daemon, "run", fake_run)
    before = signal.getsignal(signal.SIGTERM)
    code = cli.main(
        ["--data-dir", str(tmp_path), "serve", "--no-publish", "--sources", "vndb"],
        transport=_ok(),
    )
    assert code == 0 and seen == {"stop": True}
    assert signal.getsignal(signal.SIGTERM) is before


def test_a_waiting_tool_runs_in_the_checkpoint_gap(tmp_path):
    import threading

    from catalog_server.locks import StepLock, tool_lock

    order = []
    step_lock = StepLock(str(tmp_path))
    ready = threading.Event()

    def tool():
        ready.set()
        with tool_lock(str(tmp_path), timeout=5) as acquired:
            order.append(("tool", acquired))

    with step_lock.held():
        thread = threading.Thread(target=tool)
        thread.start()
        ready.wait()
        import time

        time.sleep(0.1)  # The tool now waits for the lock.
        order.append(("gap", None))
        step_lock.gap()
        order.append(("step goes on", None))
    thread.join()
    step_lock.close()
    assert order == [("gap", None), ("tool", True), ("step goes on", None)]


def test_a_background_pause_delays_both_lanes_until_it_ends(tmp_path):
    from catalog_server.net import RateLimited

    class PausingSource(StepSource):
        def __init__(self) -> None:
            super().__init__("f95_threads", fresh_pages=1, per_page=1, sweep=True)
            self.fresh_calls = 0

        def incremental(self, ctx):
            self.fresh_calls += 1
            super().incremental(ctx)

        def sweep_step(self, ctx):
            ctx.pacer.pause(self.name, "quick-check", duration=24 * HOUR)
            raise RateLimited(self.name, "quick-check")

    source = PausingSource()
    daemon, clock, _state = _daemon(tmp_path, [source])
    # Run 3 hours: initial fresh runs at START, then background trips a 24h pause;
    # fresh must NOT run again at START + 1h or START + 2h.
    assert daemon.run(until=START + 3 * HOUR) == 0
    assert source.fresh_calls == 1
    assert daemon._fresh_due["f95_threads"] >= START + 24 * HOUR
    assert daemon._background_due["f95_threads"] >= START + 24 * HOUR


def test_an_answer_a_step_cannot_use_is_saved(tmp_path, capsys):
    class Unreadable:
        name = "lc_plus"

        def incremental(self, ctx):
            ctx.pacer.request(self.name, "https://lewdcorner.com/forums/1/")
            raise ValueError("no list on the page")

        def sweep_due(self, ctx):
            return False

        def sweep_step(self, ctx):
            return True

        def reset_sweep(self, ctx):
            pass

    transport = FakeTransport()
    transport.route("lewdcorner.com", Response(200, b"<p>Under maintenance</p>", {}))
    daemon, _, _ = _daemon(tmp_path, [Unreadable()], transport=transport)
    daemon._step("lc_plus", "fresh")
    assert main(["--data-dir", str(tmp_path), "errors", "lc_plus"]) == 0
    (saved,) = json.loads(capsys.readouterr().out)
    assert saved["reason"] == "ValueError: no list on the page"
    assert (saved["status"], saved["text"]) == (200, "Under maintenance")
    assert main(["--data-dir", str(tmp_path), "errors", "dlsite"]) == 0
    assert json.loads(capsys.readouterr().out) == []

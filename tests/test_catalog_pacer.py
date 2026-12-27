# SPDX-License-Identifier: GPL-3.0-or-later
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from catalog_fakes import FakeClock, FakeTransport, json_response
from catalog_server.config import (
    PAUSE_SECONDS,
    SITE_LIMITS,
    USER_AGENT,
    SiteLimits,
    proxy_env_name,
    site_proxies_from_env,
)
from catalog_server.net import (
    BudgetExhausted,
    HttpStatusError,
    background_spacing,
    Pacer,
    RateLimited,
    Request,
    Response,
    urllib_transport,
)
from catalog_server.store import ERRORS_KEPT, StateStore


def _ok_transport():
    transport = FakeTransport()
    transport.route(lambda request: True, json_response({"ok": True}))
    return transport


def test_f95_budget_holds_across_two_runs(tmp_path):
    clock = FakeClock()
    transport = _ok_transport()
    state = StateStore(str(tmp_path / "state.sqlite"))
    first = Pacer(state, transport, clock=clock, sleep=clock.sleep)
    for _ in range(40):
        first.request("f95", "https://f95zone.to/a")
    # A second run in the same hour only gets what is left of the 70.
    state.close()
    state = StateStore(str(tmp_path / "state.sqlite"))
    second = Pacer(state, transport, clock=clock, sleep=clock.sleep)
    assert second.remaining("f95") == 30
    for _ in range(30):
        second.request("f95", "https://f95zone.to/a")
    with pytest.raises(BudgetExhausted):
        second.request("f95", "https://f95zone.to/a")
    assert len(transport.requests) == 70
    # Every 3 s apart, and never more than 70 in any rolling hour.
    times = state.request_times("f95", 0)
    assert all(b - a >= 3.0 for a, b in zip(times, times[1:], strict=False))


def test_waiting_for_budget_sleeps_until_the_window_frees(tmp_path):
    clock = FakeClock()
    state = StateStore(str(tmp_path / "state.sqlite"))
    pacer = Pacer(
        state, _ok_transport(), clock=clock, sleep=clock.sleep, wait_for_budget={"f95"}
    )
    for _ in range(71):
        pacer.request("f95", "https://f95zone.to/a")
    times = state.request_times("f95", 0)
    assert times[-1] - times[0] >= 3600
    for index in range(len(times)):
        window = [t for t in times if times[index] - 3600 < t <= times[index]]
        assert len(window) <= 70


def test_vndb_waits_out_its_150_per_five_minutes(tmp_path):
    clock = FakeClock()
    state = StateStore(str(tmp_path / "state.sqlite"))
    pacer = Pacer(state, _ok_transport(), clock=clock, sleep=clock.sleep)
    for _ in range(400):
        pacer.request("vndb", "https://api.vndb.org/kana/vn")
    times = state.request_times("vndb", 0)
    assert len(times) == 400
    for index in range(len(times)):
        assert len([t for t in times if times[index] - 300 < t <= times[index]]) <= 150


def test_429_pauses_only_that_source(tmp_path):
    clock = FakeClock()
    transport = FakeTransport()
    transport.route("f95zone", json_response({"status": "error"}, status=429))
    transport.route(lambda request: True, json_response([]))
    state = StateStore(str(tmp_path / "state.sqlite"))
    pacer = Pacer(state, transport, clock=clock, sleep=clock.sleep)
    with pytest.raises(RateLimited):
        pacer.request("f95", "https://f95zone.to/a")
    with pytest.raises(RateLimited):
        pacer.request("f95", "https://f95zone.to/b")
    assert len(transport.requests) == 1
    pacer.request("ryuugames", "https://www.ryuugames.com/wp-json/")
    assert "f95" in pacer.paused and "ryuugames" not in pacer.paused


def _answers_transport(statuses):
    """Answers with the given HTTP statuses in order, then 200."""
    answers = list(statuses)

    def transport(request):
        status = answers.pop(0) if answers else 200
        return json_response({}, status=status)

    return transport


def test_itch_retries_a_single_429_and_does_not_pause(tmp_path):
    clock = FakeClock()
    state = StateStore(str(tmp_path / "state.sqlite"))
    pacer = Pacer(state, _answers_transport([429]), clock=clock, sleep=clock.sleep)
    start = clock()
    assert pacer.request("itch", "https://itch.io/games/newest/nsfw.xml").status == 200
    assert pacer.sent["itch"] == 2
    assert "itch" not in pacer.paused
    # The retry waits `rate_limit_wait`, and both requests count in the budget.
    assert clock() - start >= SITE_LIMITS["itch"].rate_limit_wait
    assert len(state.request_times("itch", 0)) == 2


def test_itch_pauses_after_three_429s_in_a_row(tmp_path):
    clock = FakeClock()
    state = StateStore(str(tmp_path / "state.sqlite"))
    pacer = Pacer(
        state, _answers_transport([429, 429, 429]), clock=clock, sleep=clock.sleep
    )
    start = clock()
    with pytest.raises(RateLimited):
        pacer.request("itch", "https://itch.io/games/newest/nsfw.xml")
    assert pacer.sent["itch"] == 3
    assert "itch" in pacer.paused
    # Waits of 1x and 2x `rate_limit_wait` between the three requests.
    assert clock() - start >= 3 * SITE_LIMITS["itch"].rate_limit_wait


def test_itch_pauses_at_once_on_a_403_without_a_retry(tmp_path):
    clock = FakeClock()
    state = StateStore(str(tmp_path / "state.sqlite"))
    pacer = Pacer(state, _answers_transport([403]), clock=clock, sleep=clock.sleep)
    start = clock()
    with pytest.raises(RateLimited, match="HTTP 403"):
        pacer.request("itch", "https://itch.io/games/newest/nsfw.xml")
    assert pacer.sent["itch"] == 1 and clock() - start < 1
    assert pacer.paused["itch"] == "refused (HTTP 403)"
    # Other sites keep a 403 as a plain error.
    assert SITE_LIMITS["steam"].pause_statuses == frozenset()


def test_itch_pause_after_three_429s_holds_across_a_restart(tmp_path):
    clock = FakeClock()
    transport = _answers_transport([429, 429, 429])
    state = StateStore(str(tmp_path / "state.sqlite"))
    pacer = Pacer(state, transport, clock=clock, sleep=clock.sleep)
    with pytest.raises(RateLimited):
        pacer.request("itch", "https://studio.itch.io/game/data.json")
    paused_at = clock()
    state.close()
    sent = [0]

    def counting(request):
        sent[0] += 1
        return json_response({})

    state = StateStore(str(tmp_path / "state.sqlite"))
    restarted = Pacer(state, counting, clock=clock, sleep=clock.sleep)
    clock.sleep(PAUSE_SECONDS - (clock() - paused_at) - 1)
    for url in (
        "https://itch.io/games/newest/nsfw.xml",
        "https://a.itch.io/b/data.json",
    ):
        with pytest.raises(RateLimited):
            restarted.request("itch", url)
    assert sent[0] == 0
    clock.sleep(2)
    assert (
        restarted.request("itch", "https://itch.io/games/newest/nsfw.xml").status == 200
    )
    assert sent[0] == 1


def test_itch_limits_stay_as_they_are():
    # Fair turns between the feed and the named games use the same budget.
    assert SITE_LIMITS["itch"] == SiteLimits(
        min_delay=4.0,
        budget=600,
        window=3600.0,
        background_budget=400,
        rate_limit_retries=2,
        rate_limit_wait=60.0,
        pause_statuses=frozenset({403}),
    )


def test_rate_limit_retries_skip_rate_limit_bodies(tmp_path):
    clock = FakeClock()
    limits = {"x": SiteLimits(min_delay=0.0, rate_limit_retries=2)}
    pacer = Pacer(
        StateStore(str(tmp_path / "state.sqlite")),
        _answers_transport([]),
        clock=clock,
        sleep=clock.sleep,
        limits=limits,
    )
    with pytest.raises(RateLimited):
        pacer.request("x", "https://x.invalid/", is_rate_limited=lambda r: True)
    assert pacer.sent["x"] == 1


def test_rate_limit_body_pauses_the_source(tmp_path):
    clock = FakeClock()
    transport = _ok_transport()
    state = StateStore(str(tmp_path / "state.sqlite"))
    pacer = Pacer(state, transport, clock=clock, sleep=clock.sleep)
    with pytest.raises(RateLimited):
        pacer.request(
            "f95", "https://f95zone.to/a", is_rate_limited=lambda response: True
        )


def test_user_agent_is_on_every_request(tmp_path):
    clock = FakeClock()
    transport = _ok_transport()
    pacer = Pacer(
        StateStore(str(tmp_path / "state.sqlite")),
        transport,
        clock=clock,
        sleep=clock.sleep,
    )
    for site in ("f95", "dlsite", "ryuugames"):
        pacer.request(site, f"https://example.invalid/{site}")
    pacer.request(
        "vndb", "https://api.vndb.org/kana/vn", method="POST", json_body={"a": 1}
    )
    assert transport.requests
    for request in transport.requests:
        assert request.headers["User-Agent"] == USER_AGENT
    assert "wLib" in USER_AGENT and "github.com/kirin-3/wLib" in USER_AGENT


def test_timeouts_and_5xx_are_retried_within_the_budget(tmp_path):
    clock = FakeClock()
    answers = [
        ConnectionError("timed out"),
        json_response({}, status=502),
        json_response({"ok": True}),
    ]

    def transport(request):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    state = StateStore(str(tmp_path / "state.sqlite"))
    pacer = Pacer(state, transport, clock=clock, sleep=clock.sleep)
    assert pacer.request("f95", "https://f95zone.to/a").status == 200
    assert pacer.sent["f95"] == 3
    assert len(state.request_times("f95", 0)) == 3


def test_retries_give_up_after_three_attempts(tmp_path):
    clock = FakeClock()

    def transport(request):
        raise ConnectionError("down")

    pacer = Pacer(
        StateStore(str(tmp_path / "state.sqlite")),
        transport,
        clock=clock,
        sleep=clock.sleep,
    )
    with pytest.raises(ConnectionError):
        pacer.request("dlsite", "https://www.dlsite.com/x")
    assert pacer.sent["dlsite"] == 3


def test_urllib_transport_turns_a_truncated_read_into_a_retryable_error(monkeypatch):
    from http.client import IncompleteRead

    from catalog_server import net

    class Truncated:
        status = 200
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def read(self):
            raise IncompleteRead(b"partial", 10)

    monkeypatch.setattr(net, "urlopen", lambda *_a, **_k: Truncated())
    with pytest.raises(ConnectionError):
        net.urllib_transport(net.Request("GET", "https://example.com/x"))


def test_only_sites_with_a_proxy_send_through_it(tmp_path):
    clock = FakeClock()
    transport = _ok_transport()
    state = StateStore(str(tmp_path / "state.sqlite"))
    pacer = Pacer(
        state,
        transport,
        clock=clock,
        sleep=clock.sleep,
        proxies={"dlsite": "http://127.0.0.1:8888"},
    )
    pacer.request("dlsite", "https://www.dlsite.com/maniax/")
    pacer.request("f95", "https://f95zone.to/a")
    assert [request.proxy for request in transport.requests] == [
        "http://127.0.0.1:8888",
        None,
    ]


def test_urllib_transport_sends_through_the_proxy():
    seen: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(self.path)
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        proxy = f"http://127.0.0.1:{server.server_address[1]}"
        response = urllib_transport(
            Request(
                "GET",
                "http://catalog.invalid/page",
                {"User-Agent": USER_AGENT},
                proxy=proxy,
            )
        )
    finally:
        server.shutdown()
        server.server_close()
    assert response.json() == {"ok": True}
    # A proxy gets the absolute URL; a direct request would have failed to resolve.
    assert seen == ["http://catalog.invalid/page"]


def test_site_proxies_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("WLIB_CATALOG_DLSITE_PROXY", " http://127.0.0.1:8888 ")
    monkeypatch.delenv("WLIB_CATALOG_F95_PROXY", raising=False)
    # The DLsite descriptions use the DLsite proxy; there is no env of their own.
    assert site_proxies_from_env() == {
        "dlsite": "http://127.0.0.1:8888",
        "dlsite_details": "http://127.0.0.1:8888",
    }


def test_dlsite_details_has_its_own_budgets_and_the_dlsite_proxy_env():
    assert SITE_LIMITS["dlsite_details"] == SiteLimits(
        min_delay=3.0, budget=120, window=3600.0, background_budget=60
    )
    assert proxy_env_name("dlsite_details") == "WLIB_CATALOG_DLSITE_PROXY"
    assert proxy_env_name("dlsite") == "WLIB_CATALOG_DLSITE_PROXY"
    assert proxy_env_name("f95") == "WLIB_CATALOG_F95_PROXY"


def test_dlsite_details_sends_through_the_dlsite_proxy(tmp_path, monkeypatch):
    monkeypatch.setenv("WLIB_CATALOG_DLSITE_PROXY", "http://127.0.0.1:8888")
    transport = _ok_transport()
    clock = FakeClock()
    pacer = Pacer(
        StateStore(str(tmp_path / "state.sqlite")),
        transport,
        clock=clock,
        sleep=clock.sleep,
        proxies=site_proxies_from_env(),
    )
    pacer.request("dlsite_details", "https://www.dlsite.com/maniax/api/=/product.json")
    assert transport.requests[0].proxy == "http://127.0.0.1:8888"


def test_dlsite_details_budgets_are_apart_from_the_listing(tmp_path):
    clock = FakeClock()
    state = StateStore(str(tmp_path / "state.sqlite"))
    pacer = Pacer(state, _ok_transport(), clock=clock, sleep=clock.sleep)
    for _ in range(60):
        pacer.request("dlsite_details", "https://www.dlsite.com/a", lane="background")
    with pytest.raises(BudgetExhausted):
        pacer.request("dlsite_details", "https://www.dlsite.com/a", lane="background")
    assert pacer.remaining("dlsite_details") == 60
    assert pacer.remaining("dlsite") == 200
    assert pacer.remaining("dlsite", "background") == 120
    for _ in range(60):
        pacer.request("dlsite_details", "https://www.dlsite.com/a", lane="fresh")
    with pytest.raises(BudgetExhausted):
        pacer.request("dlsite_details", "https://www.dlsite.com/a", lane="fresh")


@pytest.mark.parametrize(
    "value",
    [
        "socks5://127.0.0.1:1080",
        "http://user:secret@127.0.0.1:8888",
        "127.0.0.1:8888",
        "http:///x",
    ],
)
def test_site_proxies_refuse_unsupported_urls(monkeypatch, value):
    monkeypatch.setenv("WLIB_CATALOG_DLSITE_PROXY", value)
    with pytest.raises(ValueError, match="WLIB_CATALOG_DLSITE_PROXY"):
        site_proxies_from_env()


def _limits(**kwargs):
    values = {"min_delay": 3.0, "budget": 20, "window": 3600.0, "background_budget": 5}
    values.update(kwargs)
    return {"f95": SiteLimits(**values), "dlsite": SiteLimits(**values)}


def test_background_cap_leaves_the_fresh_lane_working(tmp_path):
    clock = FakeClock()
    transport = _ok_transport()
    state = StateStore(str(tmp_path / "state.sqlite"))
    pacer = Pacer(state, transport, clock=clock, sleep=clock.sleep, limits=_limits())
    for _ in range(5):
        pacer.request("f95", "https://f95zone.to/a", lane="background")
    with pytest.raises(BudgetExhausted):
        pacer.request("f95", "https://f95zone.to/a", lane="background")
    for _ in range(4):
        pacer.request("f95", "https://f95zone.to/a", lane="fresh")
    assert pacer.remaining("f95") == 11
    assert pacer.remaining("f95", "background") == 0
    assert len(state.request_times("f95", 0, "background")) == 5
    assert len(state.request_times("f95", 0, "fresh")) == 4
    # The oldest background request leaves the hour first.
    first = state.request_times("f95", 0, "background")[0]
    assert pacer.free_at("f95", "background") == first + 3600
    assert pacer.free_at("f95", "fresh") is None


def test_full_total_budget_blocks_the_background_lane(tmp_path):
    clock = FakeClock()
    state = StateStore(str(tmp_path / "state.sqlite"))
    pacer = Pacer(
        state, _ok_transport(), clock=clock, sleep=clock.sleep, limits=_limits()
    )
    for _ in range(20):
        pacer.request("f95", "https://f95zone.to/a", lane="fresh")
    with pytest.raises(BudgetExhausted):
        pacer.request("f95", "https://f95zone.to/a", lane="background")
    assert state.request_times("f95", 0, "background") == []


def test_using_lane_sets_the_lane_of_requests_that_name_none(tmp_path):
    clock = FakeClock()
    state = StateStore(str(tmp_path / "state.sqlite"))
    pacer = Pacer(state, _ok_transport(), clock=clock, sleep=clock.sleep)
    with pacer.using_lane("background"):
        pacer.request("dlsite", "https://www.dlsite.com/a")
    pacer.request("dlsite", "https://www.dlsite.com/b")
    assert len(state.request_times("dlsite", 0, "background")) == 1
    assert len(state.request_times("dlsite", 0, "fresh")) == 1
    assert pacer.lane == "fresh"


def test_until_swept_skips_the_background_cap(tmp_path):
    clock = FakeClock()
    transport = _ok_transport()
    state = StateStore(str(tmp_path / "state.sqlite"))
    pacer = Pacer(
        state,
        transport,
        clock=clock,
        sleep=clock.sleep,
        wait_for_budget={"dlsite"},
        limits=_limits(),
    )
    for _ in range(25):
        pacer.request("dlsite", "https://www.dlsite.com/a", lane="background")
    # It waits out the total budget of 20 but not the lane cap of 5.
    times = state.request_times("dlsite", 0)
    assert len(times) == 25
    assert times[-1] - times[0] >= 3600


def test_a_pause_survives_a_new_pacer_and_ends_after_six_hours(tmp_path):
    clock = FakeClock()
    transport = FakeTransport()
    transport.route("f95zone", json_response({}, status=429))
    path = str(tmp_path / "state.sqlite")
    state = StateStore(path)
    first = Pacer(state, transport, clock=clock, sleep=clock.sleep)
    with pytest.raises(RateLimited):
        first.request("f95", "https://f95zone.to/a")
    state.close()

    state = StateStore(path)
    transport.routes.clear()
    transport.route(lambda request: True, json_response({"ok": True}))
    second = Pacer(state, transport, clock=clock, sleep=clock.sleep)
    assert "f95" in second.paused
    assert second.pause_end("f95") == pytest.approx(clock() + 6 * 3600, abs=10)
    assert second.pause_end("f95_threads") == second.pause_end("f95")
    with pytest.raises(RateLimited):
        second.request("f95", "https://f95zone.to/b")
    assert len(transport.requests) == 1
    clock.now += 6 * 3600
    assert second.paused == {}
    second.request("f95", "https://f95zone.to/c")
    assert len(transport.requests) == 2


def test_a_429_on_one_key_does_not_pause_an_unrelated_key(tmp_path):
    clock = FakeClock()
    transport = FakeTransport()
    transport.route("details", json_response({}, status=429))
    transport.route(lambda request: True, json_response({"ok": True}))
    state = StateStore(str(tmp_path / "state.sqlite"))
    pacer = Pacer(state, transport, clock=clock, sleep=clock.sleep)
    with pytest.raises(RateLimited):
        pacer.request("dlsite_details", "https://www.dlsite.com/details")
    pacer.request("dlsite", "https://www.dlsite.com/listing")
    assert set(pacer.paused) == {"dlsite_details"}
    assert pacer.pause_end("dlsite") is None


def test_pause_accepts_a_custom_duration(tmp_path):
    clock = FakeClock()
    state = StateStore(str(tmp_path / "state.sqlite"))
    pacer = Pacer(state, _ok_transport(), clock=clock, sleep=clock.sleep)
    pacer.pause("f95_threads", "quick-check", duration=24 * 3600)
    assert pacer.pause_end("f95_threads") == pytest.approx(clock() + 24 * 3600, abs=1)
    clock.now += 23 * 3600
    assert "f95_threads" in pacer.paused
    clock.now += 3600
    assert "f95_threads" not in pacer.paused


def test_background_spacing_spreads_the_lane_over_the_hour():
    assert background_spacing(1, SITE_LIMITS["f95"]) == 6 * 60
    assert background_spacing(4, SITE_LIMITS["dlsite"]) == 2 * 60
    assert background_spacing(3, SITE_LIMITS["vndb"]) == 0


def test_every_site_has_its_hourly_budgets():
    budgets = {
        site: (
            limits.budget,
            limits.window,
            limits.background_budget,
            limits.daily_budget,
        )
        for site, limits in SITE_LIMITS.items()
    }
    assert budgets == {
        "f95": (70, 3600.0, 10, None),
        "f95_threads": (70, 3600.0, 7, 280),
        "lc": (70, 3600.0, 10, None),
        "lc_threads": (60, 3600.0, 10, None),
        "lc_plus": (40, 3600.0, 5, None),
        "dlsite": (200, 3600.0, 120, None),
        "dlsite_details": (120, 3600.0, 60, None),
        "ryuugames": (60, 3600.0, 20, None),
        "vndb": (150, 300.0, None, None),
        "steam": (300, 3600.0, 200, None),
        "itch": (600, 3600.0, 400, None),
        "animesharing": (400, 3600.0, 250, None),
    }


def test_daily_budget_caps_both_lanes_over_24_hours(tmp_path):
    clock = FakeClock()
    state = StateStore(str(tmp_path / "state.sqlite"))
    limits = {
        "f95_threads": SiteLimits(
            min_delay=5.0,
            budget=70,
            window=3600.0,
            background_budget=7,
            daily_budget=10,
        )
    }
    pacer = Pacer(state, _ok_transport(), clock=clock, sleep=clock.sleep, limits=limits)
    # 6 background + 4 fresh across two hours = 10 total, well under the hourly cap of 70.
    for _ in range(6):
        pacer.request("f95_threads", "https://f95zone.to/threads/1/", lane="background")
    first = state.request_times("f95_threads", 0)[0]
    clock.now += 2 * 3600
    for _ in range(4):
        pacer.request("f95_threads", "https://f95zone.to/threads/2/", lane="fresh")

    assert pacer.remaining("f95_threads", "fresh") == 0
    assert pacer.remaining("f95_threads", "background") == 0
    assert pacer.free_at("f95_threads", "fresh") == first + 86400.0
    assert pacer.free_at("f95_threads", "background") == first + 86400.0
    with pytest.raises(BudgetExhausted):
        pacer.request("f95_threads", "https://f95zone.to/threads/3/", lane="fresh")
    with pytest.raises(BudgetExhausted):
        pacer.request("f95_threads", "https://f95zone.to/threads/4/", lane="background")

    # Once the oldest request leaves the 24-hour window, one slot opens.
    clock.now = first + 86400.0 + 1.0
    assert pacer.remaining("f95_threads", "fresh") == 1
    assert pacer.free_at("f95_threads", "fresh") is None
    pacer.request("f95_threads", "https://f95zone.to/threads/5/", lane="fresh")
    assert pacer.remaining("f95_threads", "fresh") == 0


def test_free_at_for_several_requests(tmp_path):
    clock = FakeClock()
    state = StateStore(str(tmp_path / "state.sqlite"))
    pacer = Pacer(
        state, _ok_transport(), clock=clock, sleep=clock.sleep, limits=_limits()
    )
    assert pacer.free_at("dlsite", "background", 9) is None
    for _ in range(3):
        pacer.request("dlsite", "https://www.dlsite.com/a", lane="background")
    times = state.request_times("dlsite", 0, "background")
    # Room for 4 more of the cap of 5 once the two oldest have left.
    assert pacer.free_at("dlsite", "background", 4) == times[1] + 3600
    assert pacer.free_at("dlsite", "background", 2) is None


def _error_pacer(tmp_path, answer):
    clock = FakeClock()
    transport = FakeTransport()
    transport.route(lambda request: True, answer)
    state = StateStore(str(tmp_path / "state.sqlite"))
    return Pacer(state, transport, clock=clock, sleep=clock.sleep), state


def test_a_failed_answer_is_saved_without_secrets(tmp_path):
    key = "0123456789ABCDEF0123456789ABCDEF"
    page = (
        "<html><head><title>Denied</title><script>var token = 1;</script></head>"
        + f"<body><!-- hidden --><p>Bad &amp; old key {key}</p></body></html>"
    )
    pacer, state = _error_pacer(
        tmp_path,
        Response(403, page.encode(), {"Server": "nginx", "Set-Cookie": "session=1"}),
    )
    with pytest.raises(HttpStatusError):
        pacer.request("steam", f"https://api.steampowered.com/list?key={key}")
    (saved,) = state.errors()
    assert (saved.site, saved.status, saved.reason) == ("steam", 403, "HTTP 403")
    assert saved.url == "https://api.steampowered.com/list"
    assert saved.headers == {"server": "nginx"}
    assert saved.text == "Denied Bad & old key [removed]"
    # The same answer is not saved again when the step reports its error.
    pacer.save_error("steam", "HttpStatusError")
    assert len(state.errors()) == 1


def test_connection_errors_are_saved(tmp_path):
    def fail(request):
        raise ConnectionError("timed out")

    pacer, state = _error_pacer(tmp_path, fail)
    with pytest.raises(ConnectionError):
        pacer.request("vndb", "https://api.vndb.org/kana/vn")
    saved = state.errors("vndb")
    assert [(error.status, error.text) for error in saved] == [(None, "timed out")] * 3
    assert saved[0].reason == "no answer, try 3 of 3"


def test_expected_answers_and_the_quick_check_gate_are_not_saved(tmp_path):
    pacer, state = _error_pacer(tmp_path, Response(404, b"gone", {}))
    pacer.request("itch", "https://a.itch.io/b/data.json", ok_statuses={404})
    assert state.errors() == []
    gate = Response(403, b"Quick check", {}, "https://f95zone.to/quick-check/?x=1")
    pacer, state = _error_pacer(tmp_path, gate)
    with pytest.raises(HttpStatusError):
        pacer.request("f95_threads", "https://f95zone.to/threads/1/")
    assert state.errors() == []


def test_each_source_keeps_its_newest_errors(tmp_path):
    state = StateStore(str(tmp_path / "state.sqlite"))
    state.save_error("vndb", 0.0, 500, "HTTP 500", "", {}, "")
    for number in range(ERRORS_KEPT + 5):
        state.save_error("lc", float(number), 500, "HTTP 500", "", {}, str(number))
    kept = state.errors("lc", limit=1000)
    assert len(kept) == ERRORS_KEPT
    assert kept[0].text == str(ERRORS_KEPT + 4)
    assert len(state.errors("vndb")) == 1

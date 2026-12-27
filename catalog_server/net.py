# SPDX-License-Identifier: GPL-3.0-or-later
"""Outgoing requests: one at a time per site, paced, with budgets kept in state.sqlite."""

import html
import json
import logging
import re
import ssl
import time
from collections.abc import Callable, Collection, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from http.client import HTTPException, HTTPResponse
from typing import cast
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlsplit
from urllib.request import HTTPSHandler, ProxyHandler, build_opener, urlopen
from urllib.request import Request as UrllibRequest

from .config import (
    BACKGROUND_WINDOW,
    DAILY_WINDOW,
    PAUSE_SECONDS,
    SITE_LIMITS,
    USER_AGENT,
    SiteLimits,
)
from .store import LANE_BACKGROUND, LANE_FRESH, StateStore

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Request:
    method: str
    url: str
    headers: Mapping[str, str] = field(default_factory=dict[str, str])
    body: bytes | None = None
    # An http:// proxy for this request; HTTPS goes through it with CONNECT.
    proxy: str | None = None


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict[str, str])
    # Final URL after redirects, when the transport reports one.
    url: str = ""

    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> object:
        return cast(object, json.loads(self.body))

    def header(self, name: str) -> str | None:
        lowered = name.lower()
        for key, value in self.headers.items():
            if key.lower() == lowered:
                return value
        return None


Transport = Callable[[Request], Response]


# Timeouts and 5xx answers are retried; each retry is paced and budgeted.
RETRY_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS = 30.0


class RateLimited(Exception):
    def __init__(self, site: str, reason: str) -> None:
        super().__init__(f"{site}: {reason}")
        self.site: str = site
        self.reason: str = reason


@dataclass(frozen=True)
class PauseEvent:
    """A pause that starts now, for `Pacer.on_pause`."""

    site: str
    reason: str
    until: float
    # Requests to the site so far: this UTC day, and the last 24 hours.
    sent_today: int
    sent_last_day: int


class BudgetExhausted(Exception):
    def __init__(self, site: str) -> None:
        super().__init__(f"{site}: request budget used up")
        self.site: str = site


def loggable_url(url: str) -> str:
    """`url` without its query string and fragment, for logs and errors.

    A query can hold a secret (the Steam Web API key), and errors end up in
    the request log, the run report and Discord messages.
    """
    return url.split("?", 1)[0].split("#", 1)[0]


class HttpStatusError(Exception):
    def __init__(self, site: str, status: int, url: str) -> None:
        # itch.io detail URLs identify individual games in run reports.
        location = "" if site == "itch" else f" for {loggable_url(url)}"
        super().__init__(f"{site}: HTTP {status}{location}")
        self.status: int = status


def is_quick_check(response: Response) -> bool:
    """True when F95 redirected the thread request to its /quick-check/ gate."""
    return urlsplit(response.url).path.startswith("/quick-check")


# What a saved error keeps: enough to tell an outage from a block.
ERROR_BODY_BYTES = 65536
ERROR_TEXT_CHARS = 2000
# Headers that name who answered and why; never cookies.
ERROR_HEADERS = (
    "cf-mitigated",
    "cf-ray",
    "content-type",
    "retry-after",
    "server",
    "via",
    "x-cache",
)
_HIDDEN_HTML_RE = re.compile(
    r"<(script|style)\b.*?(?:</\1\s*>|\Z)|<!--.*?(?:-->|\Z)", re.S | re.I
)
_HTML_TAG_RE = re.compile(r"<[^>]*>")


def error_text(url: str, text: str) -> str:
    """The readable part of an error answer, without the secrets of `url`."""
    # An error page can repeat the request, and a query can hold the Steam key.
    for _name, value in parse_qsl(urlsplit(url).query):
        if len(value) >= 16:
            text = text.replace(value, "[removed]")
    text = _HTML_TAG_RE.sub(" ", _HIDDEN_HTML_RE.sub(" ", text))
    return " ".join(html.unescape(text).split())[:ERROR_TEXT_CHARS]


def urllib_transport(request: Request) -> Response:
    raw = UrllibRequest(
        request.url,
        data=request.body,
        headers=dict(request.headers),
        method=request.method,
    )
    context = ssl.create_default_context()
    try:
        if request.proxy is None:
            opened = cast(HTTPResponse, urlopen(raw, timeout=60, context=context))
        else:
            opener = build_opener(
                ProxyHandler({"http": request.proxy, "https": request.proxy}),
                HTTPSHandler(context=context),
            )
            opened = cast(HTTPResponse, opener.open(raw, timeout=60))
        with opened as response:
            return Response(
                response.status,
                response.read(),
                dict(response.headers),
                response.url,
            )
    except HTTPError as exc:
        with exc:
            return Response(exc.code, exc.read(), dict(exc.headers), exc.url)
    except (TimeoutError, URLError, HTTPException) as exc:
        # HTTPException covers IncompleteRead (a truncated body) and a dropped
        # connection, so they are retried like a timeout.
        raise ConnectionError(f"{loggable_url(request.url)}: {exc}") from exc


# Pacer keys that stop while another key is paused: thread pages follow
# their feed, and every LC step follows the others (`sources.lc.lc_pause`).
PAUSE_FOLLOWS: Mapping[str, tuple[str, ...]] = {
    "f95_threads": ("f95",),
    "lc_plus": ("lc", "lc_threads"),
    "lc_threads": ("lc", "lc_plus"),
}


def background_spacing(requests: int, limits: SiteLimits) -> float:
    """Seconds from the start of a background step that sent `requests` to the
    next one, so the lane spreads its hourly budget evenly; 0 without a lane."""
    if limits.background_budget is None or limits.background_budget <= 0:
        return 0.0
    return requests * BACKGROUND_WINDOW / limits.background_budget


class Pacer:
    """Sends every builder request; enforces delay and budgets per site.

    Each request goes through a lane: `fresh` (changes since the last check)
    or `background` (sweeps and backfills). Both lanes count against the
    site's total budget and optional 24-hour `daily_budget`; the background
    lane also has its own hourly cap.
    After a 429, a rate-limit body or an LC challenge the site stays paused
    for `PAUSE_SECONDS`; a site with `rate_limit_retries` first retries a
    plain 429 that many times. A status in the site's `pause_statuses` pauses
    it at once, with no retry. The pause is kept in state.sqlite, so a new Pacer
    (a restarted builder) sees it too.
    """

    def __init__(
        self,
        state: StateStore,
        transport: Transport = urllib_transport,
        *,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
        wait_for_budget: Collection[str] = (),
        limits: Mapping[str, SiteLimits] = SITE_LIMITS,
        proxies: Mapping[str, str] | None = None,
        transports: Mapping[str, Transport] | None = None,
        may_wait: bool = True,
        on_pause: Callable[[PauseEvent], None] | None = None,
    ) -> None:
        self._state: StateStore = state
        self._transport: Transport = transport
        self._clock: Callable[[], float] = clock
        self._sleep: Callable[[float], None] = sleep
        # Sites whose budget is waited out instead of ending the source's
        # step, for a first load. They skip the background cap.
        self.wait_for_budget: frozenset[str] = frozenset(wait_for_budget)
        self._limits: Mapping[str, SiteLimits] = limits
        # Per-site proxy URL, e.g. DLsite through a host outside its blocked regions.
        self._proxies: Mapping[str, str] = dict(proxies or {})
        # Per-site transport in place of `transport`, e.g. the headless browser.
        self._transports: Mapping[str, Transport] = dict(transports or {})
        # False in the daemon: a full budget ends the step instead of sleeping
        # in it, also for sites with `wait`, so the loop works on other sites.
        self._may_wait: bool = may_wait
        # Called once when a pause starts, not while it lasts or after a restart.
        self.on_pause: Callable[[PauseEvent], None] | None = on_pause
        # The lane of requests that do not name one; see `using_lane`.
        self.lane: str = LANE_FRESH
        self.sent: dict[str, int] = {}
        # Each site's last answer (or connection error), until `save_error` takes it.
        self._last: dict[str, tuple[str, Response | ConnectionError]] = {}

    def clock(self) -> float:
        return self._clock()

    @contextmanager
    def using_lane(self, lane: str) -> Generator[None]:
        """Send the requests inside the block through `lane`."""
        previous = self.lane
        self.lane = lane
        try:
            yield
        finally:
            self.lane = previous

    @property
    def paused(self) -> dict[str, str]:
        """The reason of every active pause, by pacer key."""
        return {
            site: reason
            for site, (_until, reason) in self._state.pauses(self._clock()).items()
        }

    def pause(self, site: str, reason: str, *, duration: float = PAUSE_SECONDS) -> None:
        """Stop requests to `site` for `duration` seconds; kept across restarts."""
        now = self._clock()
        until = now + duration
        self._state.set_pause(site, until, reason)
        log.warning("%s paused for %d hours: %s", site, round(duration / 3600), reason)
        if self.on_pause is None:
            return
        times = self._state.request_times(site, now - DAILY_WINDOW)
        midnight = now - now % DAILY_WINDOW
        event = PauseEvent(
            site,
            reason,
            until,
            sent_today=sum(at >= midnight for at in times),
            sent_last_day=len(times),
        )
        try:
            self.on_pause(event)
        except Exception as exc:  # noqa: BLE001 - an alert must not stop the step
            # Only the type: the text could hold the webhook URL.
            log.warning("%s: the pause alert failed: %s", site, type(exc).__name__)

    def save_error(self, site: str, reason: str) -> None:
        """Keep what `site` last answered in state.sqlite, to look up later.

        Does nothing when that answer is saved already, or when it is F95's
        /quick-check/ gate, whose cause is known.
        """
        last = self._last.pop(site, None)
        if last is None:
            return
        url, answer = last
        status: int | None = None
        headers: dict[str, str] = {}
        if isinstance(answer, Response):
            if is_quick_check(answer):
                return
            status = answer.status
            for name in ERROR_HEADERS:
                if (value := answer.header(name)) is not None:
                    headers[name] = value
            text = answer.text()
        else:
            text = str(answer)
        self._state.save_error(
            site,
            self._clock(),
            status,
            reason,
            # itch.io detail URLs identify individual games.
            "" if site == "itch" else loggable_url(url),
            headers,
            error_text(url, text),
        )

    def pause_end(self, site: str) -> float | None:
        """When `site` and the keys it follows are all out of their pause, or None."""
        now = self._clock()
        ends = [
            pause[0]
            for key in (site, *PAUSE_FOLLOWS.get(site, ()))
            if (pause := self._state.pause(key, now)) is not None
        ]
        return max(ends) if ends else None

    def remaining(self, site: str, lane: str | None = None) -> int | None:
        """Requests `site` may still send in this window; the lane cap too for `background`."""
        limits = self._limits[site]
        now = self._clock()
        left: list[int] = []
        if limits.budget is not None:
            used = len(self._state.request_times(site, now - limits.window))
            left.append(max(0, limits.budget - used))
        if limits.daily_budget is not None:
            used = len(self._state.request_times(site, now - DAILY_WINDOW))
            left.append(max(0, limits.daily_budget - used))
        if self._lane_capped(site, lane or LANE_FRESH):
            assert limits.background_budget is not None
            used = len(
                self._state.request_times(
                    site, now - BACKGROUND_WINDOW, LANE_BACKGROUND
                )
            )
            left.append(max(0, limits.background_budget - used))
        return min(left) if left else None

    def _lane_capped(self, site: str, lane: str) -> bool:
        return (
            lane == LANE_BACKGROUND
            and self._limits[site].background_budget is not None
            and site not in self.wait_for_budget
        )

    def free_at(
        self, site: str, lane: str | None = None, count: int = 1
    ) -> float | None:
        """When `count` more requests of `site` in `lane` fit its budgets; None when they fit now.

        At that moment the oldest request that is in the way is still at the
        window's edge; a request is sent only after it."""
        limits = self._limits[site]
        now = self._clock()
        ends: list[float] = []

        def room(times: list[float], cap: int, window: float) -> None:
            over = len(times) + count - cap
            # With an empty window nothing can leave it: a step bigger than
            # the cap goes now and stops at the cap.
            if over > 0 and times:
                # The `over` oldest requests must leave the window first.
                ends.append(times[min(over, len(times)) - 1] + window)

        if limits.budget is not None:
            room(
                self._state.request_times(site, now - limits.window),
                limits.budget,
                limits.window,
            )
        if limits.daily_budget is not None:
            room(
                self._state.request_times(site, now - DAILY_WINDOW),
                limits.daily_budget,
                DAILY_WINDOW,
            )
        if self._lane_capped(site, lane or self.lane):
            cap = limits.background_budget
            assert cap is not None
            room(
                self._state.request_times(
                    site, now - BACKGROUND_WINDOW, LANE_BACKGROUND
                ),
                cap,
                BACKGROUND_WINDOW,
            )
        return max(ends) if ends else None

    def _wait_turn(self, site: str, lane: str) -> None:
        limits = self._limits[site]
        while True:
            free = self.free_at(site, lane)
            if free is None:
                break
            waits = site in self.wait_for_budget or (limits.wait and self._may_wait)
            if not waits:
                raise BudgetExhausted(site)
            self._sleep(max(1.0, free - self._clock() + 0.5))
        last = self._state.last_request_at(site)
        if last is not None:
            remaining = limits.min_delay - (self._clock() - last)
            if remaining > 0:
                self._sleep(remaining)

    def request(
        self,
        site: str,
        url: str,
        *,
        lane: str | None = None,
        method: str = "GET",
        json_body: object = None,
        is_rate_limited: Callable[[Response], bool] | None = None,
        ok_statuses: Collection[int] = (),
    ) -> Response:
        lane = lane or self.lane
        pause = self._state.pause(site, self._clock())
        if pause is not None:
            raise RateLimited(site, pause[1])
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json, */*"}
        body = None
        if json_body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(json_body).encode()
        limits = self._limits[site]
        rate_retries = 0
        while True:
            response = self._send(site, Request(method, url, headers, body), lane)
            if response.status != 429 or rate_retries >= limits.rate_limit_retries:
                break
            rate_retries += 1
            wait = limits.rate_limit_wait * rate_retries
            log.info(
                "%s: HTTP 429, retry %d of %d in %.0f s",
                site,
                rate_retries,
                limits.rate_limit_retries,
                wait,
            )
            self._sleep(wait)
        if response.status in limits.pause_statuses:
            reason = f"refused (HTTP {response.status})"
            self.save_error(site, reason)
            self.pause(site, reason)
            raise RateLimited(site, reason)
        if response.status == 429 or (
            is_rate_limited is not None and is_rate_limited(response)
        ):
            reason = f"rate limited (HTTP {response.status})"
            self.save_error(site, reason)
            self.pause(site, reason)
            raise RateLimited(site, reason)
        if response.status >= 400 and response.status not in ok_statuses:
            self.save_error(site, f"HTTP {response.status}")
            raise HttpStatusError(site, response.status, url)
        return response

    def _send(self, site: str, request: Request, lane: str) -> Response:
        """Send `request` paced and budgeted; retry timeouts and 5xx answers."""
        attempt = 0
        while True:
            attempt += 1
            self._wait_turn(site, lane)
            status: int | None = None
            try:
                transport = self._transports.get(site, self._transport)
                response = transport(replace(request, proxy=self._proxies.get(site)))
                status = response.status
                self._last[site] = (
                    request.url,
                    replace(response, body=response.body[:ERROR_BODY_BYTES]),
                )
            except ConnectionError as exc:
                self._last[site] = (request.url, exc)
                self.save_error(site, f"no answer, try {attempt} of {RETRY_ATTEMPTS}")
                if attempt >= RETRY_ATTEMPTS:
                    raise
                self._sleep(RETRY_BACKOFF_SECONDS * attempt)
                continue
            finally:
                self._state.log_request(site, self._clock(), status, lane)
                self.sent[site] = self.sent.get(site, 0) + 1
            if response.status < 500:
                return response
            self.save_error(
                site, f"HTTP {response.status}, try {attempt} of {RETRY_ATTEMPTS}"
            )
            if attempt >= RETRY_ATTEMPTS:
                return response
            self._sleep(RETRY_BACKOFF_SECONDS * attempt)

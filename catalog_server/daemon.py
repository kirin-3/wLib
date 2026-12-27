# SPDX-License-Identifier: GPL-3.0-or-later
"""The long-running builder (`catalog_server serve`).

Each pass picks the first due item, in this order:

1. a publish, when the clock passed the next slot (00, 06, 12 and 18 UTC) or
   the retry time after a failed publish;
2. a fresh check of a source, 60 minutes after its last one;
3. a background step (one sweep page or one first-post backfill), round
   robin over the sources, each source spaced so its background lane spreads
   its hourly budget over the hour.

With nothing due it sleeps until the earliest due time, at most 60 seconds
at a time. Each publish closes the cycle's run record (all steps since the
previous publish) and sends one report. Sources end a step early at a
checkpoint (`Yield`) for a publish, a stop or a browser restart.
"""

import logging
import os
import threading
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from typing import Protocol, cast

from .config import (
    BROWSER_RESTART_SECONDS,
    FRESH_INTERVAL_SECONDS,
    MAX_IDLE_SECONDS,
    PUBLISH_HOURS_UTC,
    PUBLISH_RETRY_SECONDS,
    SITE_LIMITS,
    WATCHDOG_SECONDS,
    SiteLimits,
)
from .net import BudgetExhausted, Pacer, RateLimited, background_spacing
from .publish import Storage
from .runner import (
    RunResult,
    SourceResult,
    StepLockLike,
    background_due,
    background_step,
    fresh_step,
    publish_cycle,
)
from .sources import Source, SourceContext, Yield
from .sources.base import YIELD_PUBLISH, YIELD_RESTART, YIELD_STOP
from .sources.f95 import load_names
from .store import LANE_BACKGROUND, LANE_FRESH, SOURCE_TABLES, CatalogStore, StateStore

log = logging.getLogger("catalog_server.daemon")

# kv rows of the daemon itself.
DAEMON_KEY = "daemon"
RUN_ID_KEY = "run_id"
SLOT_KEY = "publish_slot"
RETRY_KEY = "publish_retry_at"
# kv row of each source: when its last complete fresh check started.
FRESH_KEY = "fresh_checked_at"

# A source without background work (no sweep due, an empty backfill) is asked again after this.
BACKGROUND_RECHECK_SECONDS = 10 * 60
# A step that failed with an error is tried again after this.
ERROR_RETRY_SECONDS = FRESH_INTERVAL_SECONDS
# A rate-limited step whose pause has no stored end is tried again after this.
RATE_LIMIT_RETRY_SECONDS = 15 * 60


def iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slots_around(seconds: float) -> list[float]:
    day = datetime.fromtimestamp(seconds, UTC).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return [
        (day + timedelta(days=offset, hours=hour)).timestamp()
        for offset in (-1, 0, 1)
        for hour in sorted(PUBLISH_HOURS_UTC)
    ]


def slot_at_or_before(seconds: float) -> float:
    """The latest publish time at or before `seconds`."""
    return max(slot for slot in _slots_around(seconds) if slot <= seconds)


def slot_after(seconds: float) -> float:
    """The first publish time after `seconds`."""
    return min(slot for slot in _slots_around(seconds) if slot > seconds)


class Closable(Protocol):
    def close(self) -> None: ...


class Watchdog:
    """Ends the process when no step boundary happens for `limit` seconds.

    A hung browser page would otherwise block every later publish. systemd
    (`Restart=always`) starts the builder again; the cursors make that safe."""

    def __init__(
        self,
        limit: float = WATCHDOG_SECONDS,
        *,
        clock: Callable[[], float] = time.monotonic,
        on_fire: Callable[[], None] | None = None,
    ) -> None:
        self._limit: float = limit
        self._clock: Callable[[], float] = clock
        self._on_fire: Callable[[], None] = on_fire or _exit_hung
        self._last: float = clock()
        self._idle: int = 0
        self._stopped: threading.Event = threading.Event()
        self._thread: threading.Thread | None = None

    def beat(self) -> None:
        self._last = self._clock()

    @contextmanager
    def idle(self) -> Generator[None]:
        """A wait that is not a hang, e.g. for an operator tool to end."""
        self._idle += 1
        try:
            yield
        finally:
            self._idle -= 1
            self.beat()

    def check(self) -> bool:
        """Fire when the last beat is too old; True when it fired."""
        if self._idle or self._clock() - self._last < self._limit:
            return False
        self._on_fire()
        return True

    def start(self) -> None:
        def watch() -> None:
            while not self._stopped.wait(30.0):
                if self.check():
                    return

        self._thread = threading.Thread(target=watch, name="watchdog", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stopped.set()


def _exit_hung() -> None:
    log.critical(
        "no step boundary for %d minutes; exiting so systemd restarts the builder",
        WATCHDOG_SECONDS // 60,
    )
    logging.shutdown()
    os._exit(1)


class Daemon:
    def __init__(
        self,
        catalog: CatalogStore,
        state: StateStore,
        pacer: Pacer,
        sources: Mapping[str, Source],
        selected: Sequence[str],
        *,
        storage: Storage | None,
        work_dir: str,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
        browser: Closable | None = None,
        report: Callable[[RunResult], None] | None = None,
        step_lock: StepLockLike | None = None,
        watchdog: Watchdog | None = None,
        force_publish: bool = False,
        limits: Mapping[str, SiteLimits] = SITE_LIMITS,
    ) -> None:
        self._catalog: CatalogStore = catalog
        self._state: StateStore = state
        self._pacer: Pacer = pacer
        self._sources: Mapping[str, Source] = sources
        self._selected: list[str] = list(selected)
        self._storage: Storage | None = storage
        self._work_dir: str = work_dir
        self._clock: Callable[[], float] = clock
        self._sleep: Callable[[float], None] = sleep
        self._browser: Closable | None = browser
        self._report: Callable[[RunResult], None] | None = report
        self._step_lock: StepLockLike | None = step_lock
        self._watchdog: Watchdog | None = watchdog
        self._force_publish: bool = force_publish
        self._limits: Mapping[str, SiteLimits] = limits
        self.stop_requested: bool = False

        now = clock()
        self._fresh_due: dict[str, float] = {}
        self._background_due: dict[str, float] = dict.fromkeys(self._selected, now)
        for name in self._selected:
            last = state.get(name, FRESH_KEY)
            self._fresh_due[name] = (
                float(last) + FRESH_INTERVAL_SECONDS
                if isinstance(last, (int, float))
                else now
            )
        self._next_background: int = 0
        # Requests of each source's last background step: the room the next needs.
        self._step_size: dict[str, int] = {}
        # The browser restarts an hour after the step that may have opened it.
        self._browser_since: float | None = None

        slot = state.get(DAEMON_KEY, SLOT_KEY)
        # The first start publishes at the next slot, not at once.
        self._slot_done: float = (
            float(slot) if isinstance(slot, (int, float)) else slot_at_or_before(now)
        )
        if not isinstance(slot, (int, float)):
            # Stored at once, so `status` shows the next publish before the first one.
            state.put(DAEMON_KEY, SLOT_KEY, self._slot_done)
        retry = state.get(DAEMON_KEY, RETRY_KEY)
        self._retry_at: float | None = (
            float(retry) if isinstance(retry, (int, float)) else None
        )
        run_id = state.get(DAEMON_KEY, RUN_ID_KEY)
        record = state.run_record(run_id) if isinstance(run_id, int) else None
        if record is None or record["finished_at"] is not None:
            self._run_id: int = self._start_cycle()
        else:
            # A restart goes on with the open cycle.
            self._run_id = cast(int, record["id"])

    # --- Scheduling ----------------------------------------------------------

    def _now_iso(self) -> str:
        return iso(self._clock())

    def _beat(self) -> None:
        if self._watchdog is not None:
            self._watchdog.beat()

    def next_publish(self) -> float:
        """The next slot, or the retry time when it comes first."""
        slot = slot_after(self._slot_done)
        if self._retry_at is not None:
            return min(slot, self._retry_at)
        return slot

    def _publish_due(self, now: float) -> bool:
        return now >= self.next_publish()

    def _restart_due(self, now: float) -> bool:
        return (
            self._browser is not None
            and self._browser_since is not None
            and now - self._browser_since >= BROWSER_RESTART_SECONDS
        )

    def _next_due(self) -> float:
        times = [self.next_publish()]
        times.extend(self._fresh_due[name] for name in self._selected)
        times.extend(self._background_due[name] for name in self._selected)
        return min(times)

    def _pick(self, now: float) -> tuple[str, str] | None:
        for name in self._selected:
            if self._fresh_due[name] <= now:
                return name, LANE_FRESH
        count = len(self._selected)
        for offset in range(count):
            index = (self._next_background + offset) % count
            name = self._selected[index]
            if self._background_due[name] > now:
                continue
            # A step starts only when all its requests fit the hard caps, so
            # a DLsite page is never cut off half-way.
            ready = self._pacer.free_at(
                name, LANE_BACKGROUND, self._step_size.get(name, 1)
            )
            if ready is not None and ready + 1.0 > now:
                self._background_due[name] = ready + 1.0
                continue
            ctx = SourceContext(self._catalog, self._state, self._pacer, self._now_iso)
            if not background_due(self._sources[name], ctx):
                self._background_due[name] = now + BACKGROUND_RECHECK_SECONDS
                continue
            self._next_background = (index + 1) % count
            return name, LANE_BACKGROUND
        return None

    # --- Steps ---------------------------------------------------------------

    def _checkpoint(self) -> None:
        self._beat()
        if self._step_lock is not None:
            self._step_lock.gap()
        now = self._clock()
        if self.stop_requested:
            raise Yield(YIELD_STOP)
        if self._publish_due(now):
            raise Yield(YIELD_PUBLISH)
        if self._restart_due(now):
            raise Yield(YIELD_RESTART)

    def _held(self) -> AbstractContextManager[None]:
        if self._step_lock is None:
            return nullcontext()
        return self._step_lock.held()

    def _step(self, name: str, lane: str) -> None:
        source = self._sources[name]
        ctx = SourceContext(
            self._catalog,
            self._state,
            self._pacer,
            self._now_iso,
            on_checkpoint=self._checkpoint,
        )
        started = self._clock()
        if self._browser is not None and self._browser_since is None:
            self._browser_since = started
        sent_before = self._pacer.sent.get(name, 0)
        status, detail = "ok", None
        try:
            with self._held():
                if lane == LANE_FRESH:
                    fresh_step(source, ctx)
                    self._fresh_due[name] = started + FRESH_INTERVAL_SECONDS
                    self._state.put(name, FRESH_KEY, started)
                else:
                    _ = background_step(source, ctx)
        except Yield as exc:
            log.info("%s: %s step ends early for a %s", name, lane, exc.reason)
        except BudgetExhausted as exc:
            # A second past the moment the oldest request leaves the window,
            # so the next try always finds room.
            free = self._pacer.free_at(exc.site, lane) or self._clock() + 60.0
            self._delay(name, lane, max(free, self._clock()) + 1.0)
            if lane == LANE_FRESH:
                status = "budget"
                detail = "the fresh check was cut off by the budget"
        except RateLimited as exc:
            status, detail = "rate_limited", exc.reason
            end = self._pacer.pause_end(name)
            until = end or self._clock() + RATE_LIMIT_RETRY_SECONDS
            # A pause blocks the whole site, not only the lane that hit it.
            self._fresh_due[name] = max(self._fresh_due[name], until)
            self._background_due[name] = max(self._background_due[name], until)
        except Exception as exc:  # one failing source must not stop the others
            log.exception("%s: %s step failed", name, lane)
            status, detail = "error", f"{type(exc).__name__}: {exc}"
            if self._pacer.sent.get(name, 0) > sent_before:
                self._pacer.save_error(name, detail)
            self._delay(name, lane, self._clock() + ERROR_RETRY_SECONDS)
        finally:
            requests = self._pacer.sent.get(name, 0) - sent_before
            if lane == LANE_BACKGROUND and requests:
                self._step_size[name] = requests
                spacing = background_spacing(requests, self._limits[name])
                self._background_due[name] = max(
                    self._background_due[name], started + spacing
                )
            if requests or ctx.rows or status != "ok":
                self._state.record_source(
                    self._run_id,
                    name,
                    status,
                    ctx.rows,
                    requests,
                    detail,
                    self._now_iso(),
                )
            if requests or status != "ok":
                log.info(
                    "%s %s: %s, %d rows, %d requests%s",
                    name,
                    lane,
                    status,
                    ctx.rows,
                    requests,
                    f" ({detail})" if detail else "",
                )

    def _delay(self, name: str, lane: str, until: float) -> None:
        due = self._fresh_due if lane == LANE_FRESH else self._background_due
        due[name] = max(due[name], until)
        if lane == LANE_FRESH:
            # The site cannot do background work before its fresh check either.
            self._background_due[name] = max(self._background_due[name], until)

    def _close_browser(self) -> None:
        if self._browser is not None:
            self._browser.close()
        self._browser_since = None

    # --- Publish -------------------------------------------------------------

    def _start_cycle(self) -> int:
        run_id = self._state.start_run(self._now_iso())
        self._state.put(DAEMON_KEY, RUN_ID_KEY, run_id)
        return run_id

    def cycle_result(self) -> RunResult:
        """The open cycle's run record as a run result, for the publish and report."""
        record = self._state.run_record(self._run_id)
        started_at = str(record["started_at"]) if record else self._now_iso()
        result = RunResult(run_id=self._run_id, started_at=started_at)
        rows = cast(list[dict[str, object]], record["sources"]) if record else []
        by_name = {str(row["source"]): row for row in rows}
        # Every served source, also one that had no work in this cycle, so
        # the report always shows each source's total.
        order = list(self._selected)
        order += sorted(set(by_name) - set(order))
        for name in order:
            row = by_name.get(name)
            outcome = (
                SourceResult(
                    status=str(row["status"]),
                    rows=cast(int, row["rows"]),
                    requests=cast(int, row["requests"]),
                    detail=cast(str | None, row["detail"]),
                )
                if row is not None
                else SourceResult(status="ok")
            )
            completed = self._state.source_status(name)["sweep_completed_at"]
            outcome.sweep_completed = completed is not None and completed >= started_at
            if name in SOURCE_TABLES:
                outcome.added, outcome.removed = self._catalog.changes_since(
                    name, started_at
                )
            outcome.total = self._catalog.count(name)
            result.sources[name] = outcome
        return result

    def publish(self) -> RunResult:
        now = self._clock()
        slot = slot_after(self._slot_done)
        is_retry = now < slot
        attempt_slot = self._slot_done if is_retry else slot_at_or_before(now)
        self._close_browser()
        result = self.cycle_result()
        failed = False
        log.info(
            "publishing for the %s slot%s",
            iso(attempt_slot),
            " (retry)" if is_retry else "",
        )
        try:
            with self._held():
                load_names(self._catalog)
                _ = publish_cycle(
                    self._catalog,
                    self._state,
                    result,
                    storage=self._storage,
                    work_dir=self._work_dir,
                    now=self._now_iso,
                    force_publish=self._force_publish,
                    report=self._report,
                    beat=self._beat,
                )
        except Exception:  # noqa: BLE001 - the daemon goes on and tries again
            log.exception("the publish failed")
            failed = True
        if is_retry:
            self._retry_at = None
        else:
            self._slot_done = slot_at_or_before(now)
            retry = now + PUBLISH_RETRY_SECONDS
            # Tried once again, unless the next slot comes first.
            self._retry_at = (
                retry if failed and retry < slot_after(self._slot_done) else None
            )
        self._state.put(DAEMON_KEY, SLOT_KEY, self._slot_done)
        self._state.put(DAEMON_KEY, RETRY_KEY, self._retry_at)
        self._run_id = self._start_cycle()
        return result

    # --- Loop ----------------------------------------------------------------

    def request_stop(self) -> None:
        """Stop at the next checkpoint or between steps (SIGTERM)."""
        self.stop_requested = True

    def _idle(self, seconds: float) -> None:
        # In one-second parts, so a stop request is seen within a second.
        while seconds > 0 and not self.stop_requested:
            part = min(1.0, seconds)
            self._sleep(part)
            seconds -= part

    def run(self, until: float | None = None) -> int:
        """Run until a stop request (or `until`, for tests); returns the exit code."""
        log.info(
            "serving %s; next publish at %s UTC",
            ", ".join(self._selected),
            iso(self.next_publish()),
        )
        load_names(self._catalog)
        if self._watchdog is not None:
            self._watchdog.start()
        try:
            while not self.stop_requested:
                self._beat()
                now = self._clock()
                if until is not None and now >= until:
                    break
                if self._publish_due(now):
                    _ = self.publish()
                    continue
                if self._restart_due(now):
                    log.info("restarting the browser")
                    self._close_browser()
                picked = self._pick(now)
                if picked is not None:
                    self._step(*picked)
                    continue
                wait = min(MAX_IDLE_SECONDS, max(0.0, self._next_due() - now))
                if until is not None:
                    wait = min(wait, max(0.0, until - now))
                self._idle(wait or 0.0)
        finally:
            if self._watchdog is not None:
                self._watchdog.stop()
            self._close_browser()
        log.info("stopped")
        return 0

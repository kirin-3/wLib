# SPDX-License-Identifier: GPL-3.0-or-later
"""The automatic checks that repeat while wLib runs (change all-day-tray, D1, D2).

One thread wakes once a minute and starts what is due: the game update check,
the catalog check and the look for a new wLib release. The page starts none of
them, because a hidden page is frozen and later unloaded.

`BackgroundSchedule.tick()` has the rules. Its clock, its network test and its
jobs are functions, so tests need no thread and no waiting. The limits here
hold whatever a job does: a site is never asked again early because a check
failed, the clock jumped, the computer woke up or wLib restarted.
"""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import cast, final

from core.update_frequency import Frequency

HOUR = 3600.0
DAY = 24 * HOUR
TICK_SECONDS = 60.0
# A tick that comes later than this after the last one: the computer slept.
SLEPT_SECONDS = 120.0
# After a wake-up the network needs a moment, and so does the user.
QUIET_SECONDS = 180.0
# The network often comes up only after the login.
HIDDEN_START_SECONDS = 120.0
FIRST_LOAD_SECONDS = 60.0
# Between a full game check (or a failed one) and the next automatic one.
MIN_GAME_GAP = HOUR
RELEASE_INTERVAL = DAY
RELEASE_RETRY = HOUR

_INTERVALS: dict[Frequency, float] = {
    "start": DAY,
    "daily": DAY,
    "weekly": 7 * DAY,
    "monthly": 30 * DAY,
}
# Any public address does: connecting a UDP socket only asks the system for a
# route, it sends nothing.
_ROUTE_TESTS = (
    (socket.AF_INET, "1.1.1.1"),
    (socket.AF_INET6, "2606:4700:4700::1111"),
)


def _uptime() -> float:
    """Seconds since some start that no clock change moves, with the time that
    the computer slept (Windows counts it in its monotonic clock too)."""
    boot_time = cast(int | None, getattr(time, "CLOCK_BOOTTIME", None))
    return time.monotonic() if boot_time is None else time.clock_gettime(boot_time)


def has_network() -> bool:
    """Whether the computer has a route to the internet. Sends nothing."""
    for family, address in _ROUTE_TESTS:
        try:
            with socket.socket(family, socket.SOCK_DGRAM) as test:
                test.connect((address, 53))
                return True
        except OSError:
            continue
    return False


@dataclass(frozen=True)
class GameJob:
    """The library-wide update check. Times are seconds since the epoch."""

    # Local only and the first setup stop this check and the catalog.
    allowed: Callable[[], bool]
    frequency: Callable[[], Frequency]
    running: Callable[[], bool]
    # When the last full check ended that read at least one game.
    last_check: Callable[[], float | None]
    # When a full or automatic check last worked, however it ended. Stored, so
    # that a restart does not forget it.
    last_try: Callable[[], float | None]
    mark_try: Callable[[float], None]
    start: Callable[[], object]
    # The failed checks in a row, or None after the user cancelled an automatic
    # one: that counts as done.
    failures: Callable[[], int | None] = lambda: 0


@dataclass(frozen=True)
class ReleaseJob:
    """The look for a new wLib release."""

    # An update of wLib downloads or waits to be installed.
    busy: Callable[[], bool]
    last_success: Callable[[], float | None]
    last_failure: Callable[[], float | None]
    look: Callable[[], object]


@final
class _Gap:
    """Whether some time has passed since a moment, also when the clock was set
    back and the moment is now in the future. Nobody knows then how long ago it
    was, so the time counts from when that was noticed."""

    def __init__(self, seconds: float) -> None:
        self._seconds = seconds
        self._moment: float | None = None
        self._noticed = 0.0

    def passed(
        self, moment: float | None, now: float, seconds: float | None = None
    ) -> bool:
        needed = self._seconds if seconds is None else seconds
        if moment is None:
            return True
        if moment <= now:
            return now - moment >= needed
        if moment != self._moment or self._noticed > now:
            self._moment = moment
            self._noticed = now
        return now - self._noticed >= needed


@final
class BackgroundSchedule:
    def __init__(
        self,
        games: GameJob,
        catalog: Callable[[], object],
        release: ReleaseJob,
        *,
        clock: Callable[[], float] = time.time,
        uptime: Callable[[], float] = _uptime,
        network: Callable[[], bool] = has_network,
    ) -> None:
        """`catalog` starts a catalog check; it decides itself whether one is
        due (every six hours, 15 minutes after a failure)."""
        self._games = games
        self._catalog = catalog
        self._release = release
        self._clock = clock
        self._uptime = uptime
        self._network = network
        self._last_tick: float | None = None
        self._quiet_until: float | None = None
        # "Every start": the last full check when this wLib started.
        self._check_at_start: float | None = None
        self._try_at_start: float | None = None
        self._start_known = False
        self._after_check = _Gap(MIN_GAME_GAP)
        self._after_try = _Gap(MIN_GAME_GAP)
        self._after_release_failure = _Gap(RELEASE_RETRY)
        # The hours of this run by the uptime, which nobody can set.
        self._game_at: float | None = None
        self._look_at: float | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # --- the rules --------------------------------------------------------

    def tick(self) -> None:
        now = self._clock()
        quiet = self._is_quiet(now)
        self._guard(
            "game update check", lambda: self._check_games(now, quiet)
        )  # i18n-ignore: for the log
        if quiet or not self._online():
            return
        self._guard("catalog check", self._check_catalog)  # i18n-ignore: for the log
        self._guard(
            "release check", lambda: self._look_for_release(now)
        )  # i18n-ignore: for the log

    def _is_quiet(self, now: float) -> bool:
        """Whether the computer woke up, or the clock jumped, a moment ago."""
        last, self._last_tick = self._last_tick, now
        if last is not None and not 0 <= now - last <= SLEPT_SECONDS:
            self._quiet_until = now + QUIET_SECONDS
        if self._quiet_until is not None and now >= self._quiet_until:
            self._quiet_until = None
        return self._quiet_until is not None

    def _online(self) -> bool:
        try:
            return self._network()
        except Exception as exc:
            print(f"[wLib] Could not test the network: {exc}")
            return False

    @staticmethod
    def _guard(name: str, job: Callable[[], object]) -> None:
        """A problem of one job must not end the schedule."""
        try:
            _ = job()
        except Exception as exc:
            print(f"[wLib] The automatic {name} failed: {type(exc).__name__}: {exc}")

    def _check_games(self, now: float, quiet: bool) -> None:
        games = self._games
        last_check = games.last_check()
        if not self._start_known:
            self._start_known = True
            self._check_at_start = last_check
            self._try_at_start = games.last_try()
        if games.running():
            # The hour after a check counts from its end.
            self._game_at = self._uptime()
            games.mark_try(now)
            return
        frequency = games.frequency()
        last_try = games.last_try()
        # All three, so that they notice a clock that was set back together.
        hour_passed = [
            self._waited(self._game_at, MIN_GAME_GAP),
            self._after_check.passed(last_check, now),
            self._after_try.passed(
                last_try, now, self._gap_after_try(frequency, last_try)
            ),
        ]
        if (
            quiet
            or not all(hour_passed)
            or not games.allowed()
            or not self._game_check_due(frequency, last_check, now)
            or not self._online()
        ):
            return
        # Before the start: a check that fails at once waits its hour too.
        self._game_at = self._uptime()
        games.mark_try(now)
        _ = games.start()

    def _gap_after_try(self, frequency: Frequency, last_try: float | None) -> float:
        """How long the next automatic check waits after the last one: an hour,
        and twice as long after each failure in a row, up to a day."""
        if frequency == "start" and last_try == self._try_at_start:
            # "Every start" also checks after a start that follows a failure.
            return MIN_GAME_GAP
        failures = self._games.failures()
        if failures is None:
            return _INTERVALS.get(frequency, DAY)
        return min(MIN_GAME_GAP * 2.0 ** min(max(failures - 1, 0), 10), DAY)

    def _waited(self, since: float | None, seconds: float) -> bool:
        return since is None or self._uptime() - since >= seconds

    def _game_check_due(
        self, frequency: Frequency, last: float | None, now: float
    ) -> bool:
        interval = _INTERVALS.get(frequency)
        if interval is None:
            return False
        if last is None or last > now or now - last >= interval:
            return True
        return frequency == "start" and last == self._check_at_start

    def _check_catalog(self) -> None:
        if self._games.allowed():
            _ = self._catalog()

    def _look_for_release(self, now: float) -> None:
        release = self._release
        last = release.last_success()
        if (
            release.busy()
            or (last is not None and 0 <= now - last < RELEASE_INTERVAL)
            or not self._waited(self._look_at, RELEASE_RETRY)
            or not self._after_release_failure.passed(release.last_failure(), now)
        ):
            return
        self._look_at = self._uptime()
        _ = release.look()

    # --- the thread -------------------------------------------------------

    def start(self, wait: Callable[[], object]) -> None:
        """Run the checks from now on. `wait` holds the first one back."""
        if self._thread is not None:
            return

        def run() -> None:
            _ = wait()
            while not self._stop.is_set():
                self.tick()
                _ = self._stop.wait(TICK_SECONDS)

        self._thread = threading.Thread(target=run, name="wlib-schedule", daemon=True)
        self._thread.start()

    def sleep(self, seconds: float) -> None:
        """Wait, but not longer than wLib runs."""
        _ = self._stop.wait(seconds)

    def stop(self) -> None:
        self._stop.set()

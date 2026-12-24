# SPDX-License-Identifier: GPL-3.0-or-later
"""The rules of the repeating checks, with a fake clock (all-day-tray D1, D2)."""

from __future__ import annotations

import errno
import socket
from collections.abc import Callable
from typing import final

import pytest

from core import background_schedule as bs
from core.background_schedule import DAY, HOUR, BackgroundSchedule, GameJob, ReleaseJob
from core.update_frequency import FREQUENCIES, Frequency

MINUTE = 60.0
START = 1_800_000_000.0


@final
class World:
    """A computer with a clock, a network and the sites."""

    def __init__(self, frequency: Frequency = "weekly") -> None:
        self.now = START
        # Real time, which no clock change moves.
        self.real = 0.0
        self.online = True
        self.allowed = True
        self.frequency: Frequency = frequency
        self.works = True
        self.cancels = False
        self.failures: int | None = 0
        self.release_works = True
        self.updating = False
        self.check_seconds = 0.0
        self.last_check: float | None = None
        self.last_try: float | None = None
        self.checks: list[float] = []
        self.catalog = 0
        self.looks: list[float] = []
        self.release_ok: float | None = None
        self.release_failed: float | None = None
        self._ends: float | None = None
        self.network_tests = 0
        self.schedule = self.restart()

    def restart(self) -> BackgroundSchedule:
        """wLib starts again: only the stored times stay."""
        self.release_ok = self.release_failed = None
        self._ends = None
        self.schedule = BackgroundSchedule(
            GameJob(
                allowed=lambda: self.allowed,
                frequency=lambda: self.frequency,
                running=lambda: self._ends is not None,
                last_check=lambda: self.last_check,
                last_try=lambda: self.last_try,
                mark_try=self._mark,
                start=self._check,
                failures=lambda: self.failures,
            ),
            self._catalog,
            ReleaseJob(
                busy=lambda: self.updating,
                last_success=lambda: self.release_ok,
                last_failure=lambda: self.release_failed,
                look=self._look,
            ),
            clock=lambda: self.now,
            uptime=lambda: self.real,
            network=self._network,
        )
        return self.schedule

    def _network(self) -> bool:
        self.network_tests += 1
        return self.online

    def _mark(self, at: float) -> None:
        self.last_try = at

    def _check(self) -> None:
        self.checks.append(self.real)
        self._ends = self.real + self.check_seconds
        self._finish()

    def _finish(self) -> None:
        if self._ends is not None and self.real >= self._ends:
            self._ends = None
            # `check_all_updates()` stores both when it ends.
            self.last_try = self.now
            if self.cancels:
                self.failures = None
            elif self.works:
                self.last_check = self.now
                self.failures = 0
            else:
                self.failures = (self.failures or 0) + 1

    def _catalog(self) -> None:
        self.catalog += 1

    def _look(self) -> None:
        self.looks.append(self.real)
        if self.release_works:
            self.release_ok = self.now
        else:
            self.release_failed = self.now

    def run(self, seconds: float, each: Callable[[], None] | None = None) -> None:
        end = self.real + seconds
        while self.real < end:
            self.schedule.tick()
            if each is not None:
                each()
            self.pass_time(MINUTE)

    def pass_time(self, seconds: float) -> None:
        self.now += seconds
        self.real += seconds
        self._finish()

    def gaps(self) -> list[float]:
        return [b - a for a, b in zip(self.checks, self.checks[1:], strict=False)]


@pytest.mark.parametrize(
    ("frequency", "expected"),
    [
        ("start", 28),
        ("daily", 28),
        ("weekly", 4),
        ("monthly", 1),
        ("catalog", 0),
        ("off", 0),
    ],
)
def test_four_weeks_without_a_restart(frequency: Frequency, expected: int):
    world = World(frequency)
    world.run(28 * DAY)
    assert len(world.checks) == expected
    assert all(gap >= {"weekly": 7 * DAY}.get(frequency, DAY) for gap in world.gaps())
    assert 27 <= len(world.looks) <= 28
    # Every tick asks the catalog, which has its own limit.
    assert world.catalog == 28 * 24 * 60


def test_two_months_with_catalog_only():
    world = World("catalog")
    world.run(30 * DAY)
    _ = world.restart()
    world.run(30 * DAY)
    assert world.checks == []
    # wLib still looks for a new catalog, which has its own six hours.
    assert world.catalog == 60 * 24 * 60


@pytest.mark.parametrize("frequency", FREQUENCIES)
def test_four_weeks_with_a_site_that_is_down(frequency: Frequency):
    world = World(frequency)
    world.works = world.release_works = False
    world.check_seconds = 20 * MINUTE
    world.run(28 * DAY)
    if frequency in ("catalog", "off"):
        assert world.checks == []
    else:
        # The hour counts from the end of the failed check.
        assert min(world.gaps()) >= HOUR + world.check_seconds
        # Less and less often, down to once a day.
        assert 28 <= len(world.checks) <= 34
    looks = world.looks
    assert min(b - a for a, b in zip(looks, looks[1:], strict=False)) >= HOUR


def test_weekly_check_runs_on_the_eighth_day():
    world = World("weekly")
    world.last_check = START - 2 * MINUTE
    world.run(7 * DAY - 10 * MINUTE)
    assert world.checks == []
    world.run(DAY)
    assert len(world.checks) == 1


def test_daily_counts_from_a_manual_check():
    world = World("daily")
    world.last_check = START - 2 * HOUR
    world.run(21.9 * HOUR)
    assert world.checks == []
    world.run(HOUR)
    assert len(world.checks) == 1


def test_every_start_checks_after_each_start():
    world = World("start")
    world.last_check = START - 5 * HOUR
    world.run(HOUR)
    assert len(world.checks) == 1
    world.pass_time(8 * HOUR)
    _ = world.restart()
    world.run(HOUR)
    assert len(world.checks) == 2


def test_every_start_waits_after_a_restart_within_the_hour():
    world = World("start")
    world.last_check = START - 10 * MINUTE
    world.run(49 * MINUTE)
    assert world.checks == []
    world.run(3 * MINUTE)
    assert len(world.checks) == 1
    # Many restarts still leave an hour between the checks.
    for _ in range(100):
        _ = world.restart()
        world.run(5 * MINUTE)
    assert min(world.gaps()) >= HOUR


def test_a_failed_check_waits_its_hour_also_over_restarts():
    world = World("daily")
    world.works = False
    for _ in range(100):
        world.run(7 * MINUTE)
        _ = world.restart()
    # A restart does not forget the failures either: after 1, 2 and 4 hours.
    assert len(world.checks) == 4
    assert min(world.gaps()) >= HOUR


def test_a_restart_in_the_middle_of_a_check_waits_from_there():
    world = World("daily")
    world.check_seconds = 3 * HOUR
    world.run(2 * HOUR)
    killed = world.real
    _ = world.restart()
    world.run(3 * HOUR)
    assert len(world.checks) == 2
    assert world.checks[1] - killed >= HOUR - MINUTE


def test_wake_up_after_a_week_checks_once_some_minutes_later():
    world = World("weekly")
    world.last_check = START - DAY
    world.run(HOUR)
    looks = len(world.looks)
    woke = world.real + 8 * DAY
    world.pass_time(8 * DAY)
    catalog = world.catalog
    world.run(2 * MINUTE + 1)
    assert world.checks == [] and world.catalog == catalog
    assert len(world.looks) == looks
    world.run(DAY)
    assert len(world.checks) == 1
    assert 3 * MINUTE <= world.checks[0] - woke <= 5 * MINUTE
    assert len(world.looks) == looks + 1


def test_no_network_starts_nothing_and_checks_when_it_is_back():
    world = World("daily")
    world.online = False
    world.run(DAY)
    assert (world.checks, world.looks, world.catalog) == ([], [], 0)
    # No try was made, so no hour has to pass.
    assert world.last_try is None
    world.online = True
    world.run(2 * MINUTE)
    assert (len(world.checks), len(world.looks)) == (1, 1)


def test_local_only_stops_games_and_catalog_but_not_the_release():
    world = World("start")
    world.allowed = False
    world.run(30 * DAY)
    assert (world.checks, world.catalog) == ([], 0)
    assert len(world.looks) >= 29


def test_the_network_is_not_tested_for_a_check_that_is_not_due():
    world = World("off")
    world.allowed = False
    world.schedule.tick()
    # Once for the release and the catalog together.
    assert world.network_tests == 1


@pytest.mark.parametrize("frequency", ["start", "daily", "weekly", "monthly"])
def test_a_clock_that_jumps_back_does_not_block_for_long(frequency: Frequency):
    world = World(frequency)
    world.run(HOUR)
    assert len(world.checks) == 1
    # The clock was a year ahead.
    world.now -= 365 * DAY
    world.run(HOUR + 5 * MINUTE)
    assert len(world.checks) == 2
    assert world.gaps()[0] >= HOUR
    assert len(world.looks) == 2
    world.run(DAY - 2 * HOUR)
    assert len(world.checks) == 2


def test_a_clock_that_was_set_back_before_the_start_waits_an_hour():
    world = World("weekly")
    world.last_check = world.last_try = START + 40 * DAY
    world.run(59 * MINUTE)
    assert world.checks == []
    world.run(5 * MINUTE)
    assert len(world.checks) == 1


def test_a_clock_that_jumps_all_the_time_never_checks_twice_in_an_hour():
    world = World("start")
    turn = 0

    def jump() -> None:
        nonlocal turn
        turn += 1
        if turn % 7 == 0:
            world.now += (1, -1, 3, -3)[turn // 7 % 4] * DAY

    world.run(14 * DAY, jump)
    assert min(world.gaps(), default=HOUR) >= HOUR
    looks = world.looks
    assert min(b - a for a, b in zip(looks, looks[1:], strict=False)) >= HOUR


@pytest.mark.parametrize("seed", range(6))
def test_nothing_is_asked_too_often_in_a_wild_month(seed: int):
    """Sleep, clock jumps, failures, no network and restarts in any order."""
    import random

    pick = random.Random(seed)
    world = World(pick.choice(("start", "daily", "weekly")))
    world.check_seconds = pick.choice((0.0, 5 * MINUTE, 90 * MINUTE))
    restarts: list[float] = []

    def event() -> None:
        roll = pick.random()
        if roll < 0.004:
            world.pass_time(pick.uniform(1, 12) * HOUR)
        elif roll < 0.006:
            world.now -= pick.uniform(0, 3) * DAY
        elif roll < 0.010:
            restarts.append(world.real)
            _ = world.restart()
        elif roll < 0.03:
            world.works = pick.random() < 0.5
            world.release_works = pick.random() < 0.5
            world.online = pick.random() < 0.8

    world.run(30 * DAY, event)
    assert len(world.checks) > 5
    assert min(world.gaps()) >= HOUR - MINUTE
    # A start may look for a release; between two starts an hour passes.
    for first, second in zip(world.looks, world.looks[1:], strict=False):
        assert second - first >= HOUR or any(first <= at <= second for at in restarts)


def test_a_manual_check_that_runs_blocks_the_automatic_one_for_an_hour():
    world = World("daily")
    world.works = False
    world._ends = 30 * MINUTE
    world.run(80 * MINUTE)
    assert world.checks == []
    world.run(15 * MINUTE)
    assert len(world.checks) == 1


def test_no_release_look_during_an_app_update():
    world = World("off")
    world.updating = True
    world.run(3 * DAY)
    assert world.looks == []
    world.updating = False
    world.run(MINUTE)
    assert len(world.looks) == 1


def test_a_job_that_raises_does_not_stop_the_others(capsys: pytest.CaptureFixture[str]):
    world = World("daily")

    def broken() -> object:
        raise RuntimeError("disk full")

    schedule = BackgroundSchedule(
        GameJob(
            allowed=lambda: True,
            frequency=lambda: "daily",
            running=lambda: False,
            last_check=lambda: None,
            last_try=lambda: None,
            mark_try=lambda _at: None,
            start=broken,
        ),
        broken,
        ReleaseJob(
            busy=lambda: False,
            last_success=lambda: None,
            last_failure=lambda: None,
            look=lambda: world.looks.append(world.now),
        ),
        clock=lambda: world.now,
        uptime=lambda: world.real,
        network=lambda: True,
    )
    for _ in range(30):
        schedule.tick()
        world.pass_time(MINUTE)
    # Also a job that records nothing is not asked again within the hour.
    assert len(world.looks) == 1
    text = capsys.readouterr().out
    assert text.count("game update check failed") == 1
    assert "catalog check failed" in text


def test_a_try_that_cannot_be_stored_starts_no_check():
    world = World("daily")

    def full(_at: float) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    world._mark = full
    schedule = world.restart()
    schedule.tick()
    assert world.checks == []


def test_the_network_test_sends_nothing(monkeypatch: pytest.MonkeyPatch):
    made: list[tuple[int, int]] = []
    fails: set[int] = set()

    class FakeSocket:
        def __init__(self, family: int, kind: int) -> None:
            self.family = family
            made.append((family, kind))

        def __enter__(self) -> FakeSocket:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        # No send method: using one would fail the test.
        def connect(self, _address: object) -> None:
            if self.family in fails:
                raise OSError(errno.ENETUNREACH, "Network is unreachable")

    monkeypatch.setattr(bs.socket, "socket", FakeSocket)
    assert bs.has_network() is True
    assert made == [(socket.AF_INET, socket.SOCK_DGRAM)]
    fails.add(socket.AF_INET)
    assert bs.has_network() is True
    fails.add(socket.AF_INET6)
    assert bs.has_network() is False


def test_the_thread_waits_first_and_ends():
    import threading

    world = World("daily")
    order: list[str] = []
    ticked = threading.Event()

    def tick() -> None:
        order.append("tick")
        ticked.set()

    world.schedule.tick = tick
    world.schedule.start(lambda: order.append("wait"))
    world.schedule.start(lambda: order.append("again"))
    assert ticked.wait(5)
    world.schedule.stop()
    thread = world.schedule._thread
    assert thread is not None
    thread.join(5)
    assert not thread.is_alive()
    assert order == ["wait", "tick"]


# --- after failures and a cancel ---------------------------------------------


def test_each_failure_in_a_row_doubles_the_wait_up_to_a_day():
    world = World("monthly")
    world.works = False
    world.run(6 * DAY)
    hours = [round(gap / HOUR) for gap in world.gaps()]
    assert hours[:6] == [1, 2, 4, 8, 16, 24]
    assert set(hours[5:]) == {24}
    # A check that works ends it.
    world.works = True
    world.run(2 * DAY)
    assert world.failures == 0
    count = len(world.checks)
    world.run(28 * DAY)
    assert len(world.checks) == count


@pytest.mark.parametrize(("frequency", "days"), [("daily", 1), ("weekly", 7)])
def test_a_check_that_the_user_cancelled_counts_as_done(
    frequency: Frequency, days: int
):
    world = World(frequency)
    world.cancels = True
    world.run(MINUTE)
    world.restart()
    world.run(days * DAY - HOUR)
    assert len(world.checks) == 1
    world.run(2 * HOUR)
    assert len(world.checks) == 2


@pytest.mark.parametrize("cancels", [True, False])
def test_every_start_also_checks_after_a_failure_or_a_cancel(cancels: bool):
    world = World("start")
    world.works = False
    world.cancels = cancels
    world.failures = 5
    world.run(MINUTE)
    world.restart()
    world.run(HOUR - 2 * MINUTE)
    assert len(world.checks) == 1
    world.run(5 * MINUTE)
    assert len(world.checks) == 2
    # Once per start, then the longer wait counts again.
    world.run(20 * HOUR)
    assert len(world.checks) == 2

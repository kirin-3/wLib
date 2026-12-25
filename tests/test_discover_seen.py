# SPDX-License-Identifier: GPL-3.0-or-later
"""The seen date of the Discover page: format, which one counts, import rule."""

from datetime import UTC, datetime

import pytest

from core import discover_seen
from core.discover_seen import effective, later, parse

DAY_1, DAY_2, DAY_3 = (f"2026-12-0{day}T06:00:22Z" for day in (1, 2, 3))
NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize("raw", [DAY_1, f" {DAY_1}\n"])
def test_a_time_of_the_builder(raw: str) -> None:
    assert parse(raw) == DAY_1


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        " ",
        7,
        True,
        [DAY_1],
        {"until": DAY_1},
        "soon",
        "2026-12-01",
        "2026-12-01T06:00:22",
        "2026-12-01T06:00:22+00:00",
        "2026-12-01T06:00:22.5Z",
        "2026-12-01 06:00:22Z",
        "2026-13-01T06:00:22Z",
        "2026-02-30T06:00:22Z",
        "2026-12-01T25:00:22Z",
        "０026-12-01T06:00:22Z",
        DAY_1 + "\n" + DAY_1,
    ],
)
def test_anything_else_is_no_date(raw: object) -> None:
    assert parse(raw) == ""


def test_the_date_that_counts() -> None:
    assert effective(DAY_2, DAY_1, DAY_3) == DAY_2
    # The user's own date wins, also when it is older than the start date.
    assert effective(DAY_1, DAY_2, DAY_3) == DAY_1
    for unset in (None, "", "soon"):
        assert effective(unset, DAY_1, DAY_3) == DAY_1
        # Without any date, nothing is new.
        assert effective(unset, unset, DAY_3) == DAY_3
    assert effective(None, None, "") == ""


def test_the_later_date_wins() -> None:
    assert later(DAY_1, DAY_2, NOW) == DAY_2
    assert later(DAY_2, DAY_1, NOW) == DAY_2
    assert later("", DAY_1, NOW) == DAY_1
    assert later("soon", DAY_1, NOW) == DAY_1
    for nothing in (None, "", "soon", 7):
        assert later(DAY_1, nothing, NOW) == DAY_1
    assert later(None, None, NOW) == ""


def test_a_date_in_the_future_is_dropped() -> None:
    # Clocks differ: up to a day is fine.
    assert later(DAY_1, "2026-12-26T12:00:00Z", NOW) == "2026-12-26T12:00:00Z"
    assert later(DAY_1, "2026-12-26T12:00:01Z", NOW) == DAY_1
    assert later("", "9999-12-31T23:59:59Z", NOW) == ""
    assert discover_seen.FUTURE.days == 1

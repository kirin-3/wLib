# SPDX-License-Identifier: GPL-3.0-or-later
"""The two keys of the automatic check frequency (all-day-tray D3)."""

import datetime

import pytest

from core.update_frequency import (
    FREQUENCIES,
    effective_frequency,
    frequency_settings,
    legacy_frequency,
    parse_frequency,
    parse_moment,
)


@pytest.mark.parametrize(
    ("new", "old", "expected"),
    [
        # The table in the design.
        ("daily", "weekly", "daily"),
        ("daily", "off", "off"),
        (None, "monthly", "monthly"),
        ("hourly", "monthly", "monthly"),
        ("off", "weekly", "weekly"),
        # The table of "Catalog only" (find-updates-from-catalog D5).
        ("catalog", "off", "catalog"),
        ("catalog", "weekly", "weekly"),
        ("catalog", "monthly", "monthly"),
        # The other pairs.
        ("start", "weekly", "start"),
        ("start", "monthly", "monthly"),
        ("weekly", "weekly", "weekly"),
        ("weekly", "monthly", "monthly"),
        ("monthly", "monthly", "monthly"),
        ("monthly", "weekly", "weekly"),
        ("off", "off", "off"),
        ("", "off", "off"),
        # A damaged or missing old key counts as its default.
        ("daily", None, "daily"),
        ("daily", "hourly", "daily"),
        ("monthly", "", "weekly"),
        (None, None, "weekly"),
        (None, "daily", "weekly"),
        (" Daily ", "WEEKLY", "daily"),
        (["daily"], 5, "weekly"),
    ],
)
def test_which_key_counts(new, old, expected):
    assert effective_frequency(new, old) == expected


@pytest.mark.parametrize("frequency", FREQUENCIES)
def test_what_is_written_reads_back_and_older_versions_know_it(frequency):
    stored = frequency_settings(frequency)
    assert set(stored) == {"auto_update_check_frequency", "auto_update_check"}
    assert stored["auto_update_check"] in ("weekly", "monthly", "off")
    assert effective_frequency(*stored.values()) == frequency
    assert legacy_frequency(frequency) == stored["auto_update_check"]


def test_parse_frequency_accepts_only_known_text():
    assert [parse_frequency(value) for value in (None, 1, "", "hourly")] == [None] * 4


def test_parse_moment():
    local = datetime.datetime(2026, 12, 24, 10, 0)
    assert parse_moment("2026-12-24T10:00:00") == local.timestamp()
    assert parse_moment("2026-12-24T10:00:00+02:00") == parse_moment(
        "2026-12-24T08:00:00Z"
    )
    assert [parse_moment(value) for value in (None, "", " ", "soon", 5)] == [None] * 5

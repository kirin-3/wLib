# SPDX-License-Identifier: GPL-3.0-or-later
"""Rules of the play statistics, checked with generated sessions."""

from datetime import timedelta

from hypothesis import given
from hypothesis import strategies as st

from core.play_stats import MAX_SESSION_DAYS, session_days


@given(st.datetimes(), st.integers(0, 3 * 86400) | st.integers(0, 10**12))
def test_the_days_of_a_session_add_up_to_it(start, seconds):
    parts = session_days(start, seconds)
    assert sum(part for _, part in parts) == seconds
    assert len(parts) <= MAX_SESSION_DAYS
    days = [day for day, _ in parts]
    assert days == [start.date() + timedelta(days=at) for at in range(len(parts))]

# SPDX-License-Identifier: GPL-3.0-or-later
"""Rules of combining play histories, checked with generated histories."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from core import database, play_history
from core.play_history import (
    PlayData,
    RemovedGame,
    Session,
    combine,
    combine_removed,
    moment,
    same_play,
    same_removed,
)

START = datetime(2026, 5, 1, tzinfo=UTC)


def _at(hour: int, offset: int) -> str:
    zone = timezone(timedelta(hours=offset))
    return (START + timedelta(hours=hour)).astimezone(zone).isoformat()


# Few moments in three time zones, so two copies often hold the same session.
hours = st.integers(0, 4)
offsets = st.sampled_from((0, 3, -5))
times = st.builds(_at, hours, offsets)


@st.composite
def _sessions(draw: st.DrawFn) -> Session:
    hour = draw(hours)
    return Session(
        # As in the app, one session has one version on every computer.
        version=f"1.{hour}",
        started_at=_at(hour, draw(offsets)),
        ended_at=draw(st.none() | times),
        duration=draw(st.integers(0, 5000)),
    )


@st.composite
def _plays(draw: st.DrawFn) -> PlayData:
    sessions = tuple(draw(st.lists(_sessions(), max_size=4)))
    longest: dict[object, int] = {}
    for session in sessions:
        start = moment(session.started_at)
        longest[start] = max(longest.get(start, 0), session.duration)
    without_session = draw(st.integers(0, 5000))
    return PlayData(
        playtime=without_session + sum(longest.values()),
        last_played=draw(st.just("") | times),
        sessions=sessions,
    )


plays = _plays()
removed_games = st.builds(
    RemovedGame,
    uid=st.just("a" * 32),
    title=st.sampled_from(("", "A", "B")),
    play=plays,
    completed_at=st.just("") | times,
    removed_at=st.sampled_from(("", "long ago")) | times,
)


@given(plays, plays)
def test_two_computers_settle_after_one_exchange(first, second):
    combined = combine(first, second)
    assert same_play(combined, combine(second, first))
    for known in (first, second, combined):
        assert same_play(combined, combine(combined, known))


@given(plays, plays, plays)
def test_three_computers_settle_in_any_order(first, second, third):
    assert same_play(
        combine(combine(first, second), third), combine(first, combine(second, third))
    )


def test_the_total_of_a_very_old_file_can_count_twice():
    """Accepted: only files from wLib 0.4.0 or older have no session list."""
    played = Session("1.0", _at(0, 0), _at(1, 0), 3600)
    with_sessions = PlayData(playtime=3600, sessions=(played,))
    old_file = PlayData(playtime=3600, sessions=None)
    empty = PlayData()
    assert combine(combine(with_sessions, old_file), empty).playtime == 3600
    assert combine(combine(empty, old_file), with_sessions).playtime == 7200


@given(removed_games, removed_games)
def test_the_earlier_removal_describes_the_game(first, second):
    combined = combine_removed(first, second)
    assert same_removed(combined, combine_removed(second, first))
    dated = [
        (at, game.title)
        for game in (first, second)
        if (at := moment(game.removed_at)) is not None
    ]
    if dated:
        assert (moment(combined.removed_at), combined.title) == min(dated)


@pytest.fixture(scope="module")
def library(tmp_path_factory):
    """One database for all examples; each example takes back what it wrote."""
    path = str(tmp_path_factory.mktemp("library") / "wlib.db")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(database, "DB_PATH", path)
        database.init_db()
        game_id = database.add_game("Game", "")
    return path, game_id


@settings(deadline=None)
@given(local=plays, copy=plays, prefer_copy=st.booleans())
def test_the_library_stores_what_combine_says(library, local, copy, prefer_copy):
    path, game_id = library
    # Closing without a commit rolls back.
    with closing(sqlite3.connect(path)) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE games SET playtime_seconds = ?, last_played = ? WHERE id = ?",
            (local.playtime, local.last_played or None, game_id),
        )
        # As raw rows, because a library can hold two rows with one start.
        cursor.executemany(
            "INSERT INTO play_sessions"
            " (game_id, version, started_at, ended_at, duration_seconds)"
            " VALUES (?, ?, ?, ?, ?)",
            [
                (game_id, row.version, row.started_at, row.ended_at, row.duration)
                for row in local.sessions
            ],
        )
        before = play_history.load_play(cursor, game_id)
        assert same_play(before, local)

        play_history.combine_into_game(cursor, game_id, copy, prefer_copy=prefer_copy)

        after = play_history.load_play(cursor, game_id)
        combined = combine(local, copy)
        assert same_play(after, combined)
        if not same_play(local, combined):
            assert len(after.sessions) == len(combined.sessions)

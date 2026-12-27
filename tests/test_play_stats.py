# SPDX-License-Identifier: GPL-3.0-or-later
"""The numbers of the Stats page (core/play_stats.py)."""

import sqlite3
import threading
from contextlib import closing
from datetime import date, datetime, timedelta

import pytest

from core import database, play_stats
from core.play_stats import ALL_TIME, Period, StatsGame, StatsSession, tag_profile

HOUR = 3600
NOW = datetime(2027, 6, 15, 12, 0)


def s(start: str, seconds: int = HOUR, version: str = "") -> StatsSession:
    """A session; a plain date starts at noon UTC."""
    if len(start) == 10:
        start += "T12:00:00+00:00"
    return StatsSession(version, start, seconds)


_ids = iter(range(1, 1_000_000))


def game(title: str = "Game", *sessions: StatsSession, rest: int = 0, **fields):
    fields.setdefault("game_id", next(_ids))
    fields.setdefault("playtime", sum(item.duration for item in sessions) + rest)
    return StatsGame(title=title, sessions=sessions, **fields)


def removed(title: str, *sessions: StatsSession, uid: str = "a" * 32, **fields):
    return game(title, *sessions, game_id=None, uid=uid, **fields)


def stats(*games: StatsGame, period: Period = ALL_TIME, now: datetime = NOW):
    return play_stats.play_stats(games, period, now)


def year(value: int) -> Period:
    return Period("year", value)


def month(value: int, number: int) -> Period:
    return Period("month", value, number)


def calendar_days(result) -> dict[str, int]:
    return {day["date"]: day["seconds"] for day in result["calendar"]["days"]}


def days_in_a_row(first: str, count: int, seconds: int = HOUR) -> list[StatsSession]:
    start = date.fromisoformat(first)
    return [
        s((start + timedelta(days=i)).isoformat(), seconds=seconds)
        for i in range(count)
    ]


# ── Sessions, days and periods ──


def test_a_session_over_new_year_gives_each_day_its_part():
    played = game("A", s("2026-12-31T23:00:00+03:00", 9000))
    old = stats(played, period=year(2026))
    new = stats(played, period=year(2027))
    assert (old["totals"]["seconds"], new["totals"]["seconds"]) == (3600, 5400)
    assert (old["totals"]["sessions"], new["totals"]["sessions"]) == (1, 0)
    # Played in both years.
    assert (old["totals"]["games"], new["totals"]["games"]) == (1, 1)
    assert calendar_days(new) == {"2027-01-01": 5400}


def test_the_parts_of_a_session_add_up():
    start = datetime(2027, 1, 1, 22, 30, 15, 999_999)
    parts = play_stats.session_days(start, 200_000)
    assert [day.day for day, _ in parts] == [1, 2, 3, 4]
    assert sum(seconds for _, seconds in parts) == 200_000
    assert parts[1][1] == 86_400
    # Exactly up to midnight leaves nothing for the next day.
    assert play_stats.session_days(datetime(2027, 1, 1, 23), 3600) == [
        (date(2027, 1, 1), 3600)
    ]
    assert play_stats.session_days(datetime(2027, 1, 1, 23, 59, 30), 60) == [
        (date(2027, 1, 1), 30),
        (date(2027, 1, 2), 30),
    ]


def test_the_day_is_the_one_on_the_clock_of_the_player():
    # One moment on three clocks.
    result = stats(
        game("A", s("2027-05-01T01:00:00+09:00")),
        game("B", s("2027-04-30T16:00:00Z")),
        game("C", s("2027-04-30T09:00:00-07:00", 1800)),
    )
    assert calendar_days(result) == {"2027-05-01": 3600, "2027-04-30": 5400}


def test_a_change_of_clocks_keeps_the_clock_of_the_start():
    # 1:30 before the clocks go forward: 2 hours, one day.
    result = stats(game("A", s("2027-03-28T01:30:00+01:00", 7200)))
    assert calendar_days(result) == {"2027-03-28": 7200}


def test_a_time_without_an_offset_is_read_as_it_stands():
    result = stats(game("A", s("2027-05-01T23:30:00", 3600)))
    assert calendar_days(result) == {"2027-05-01": 1800, "2027-05-02": 1800}


@pytest.mark.parametrize("started", ["", "yesterday", "2027-13-01T00:00:00"])
def test_a_time_nobody_can_read_has_no_date(started):
    result = stats(game("A", StatsSession("", started, 600)))
    assert result["totals"]["seconds"] == 600
    assert result["totals"]["undated_seconds"] == 600
    assert result["totals"]["sessions"] == 0
    assert calendar_days(result) == {}


@pytest.mark.parametrize(
    "started",
    ["9999-12-31T23:00:00+00:00", "0001-01-01T00:00:00+14:00", "2027-05-01T00:00:00"],
)
def test_a_damaged_session_ends(started):
    result = stats(game("A", s(started, 2**62)))
    assert result["totals"]["seconds"] == 2**62


def test_period_limits():
    assert Period("month", 2028, 2).bounds == (date(2028, 2, 1), date(2028, 2, 29))
    assert year(2027).bounds == (date(2027, 1, 1), date(2027, 12, 31))
    assert ALL_TIME.bounds is None
    played = game(
        "A", s("2027-04-30"), s("2027-05-01"), s("2027-05-31"), s("2027-06-01")
    )
    assert stats(played, period=month(2027, 5))["totals"]["seconds"] == 2 * HOUR


def test_headline_numbers_of_a_year():
    games = [
        game(
            "A", s("2027-01-02", 20 * HOUR), completed=True, completed_at="2027-02-01"
        ),
        game("B", s("2027-02-02", 5 * HOUR), completed_at="2027-03-01T10:00:00+02:00"),
        game("C", s("2027-03-02", 4 * HOUR), completed_at="2026-03-01"),
        removed("D", s("2027-04-02", HOUR)),
        game("E", s("2026-04-02", HOUR)),
    ]
    assert stats(*games, period=year(2027))["totals"] == {
        "seconds": 30 * HOUR,
        "sessions": 4,
        "games": 4,
        "completed": 2,
        "undated_seconds": 0,
    }


def test_games_completed_without_a_date_count_for_all_time_only():
    games = [game(str(i), completed=True) for i in range(3)]
    assert stats(*games)["totals"]["completed"] == 3
    assert stats(*games, period=year(2027))["totals"]["completed"] == 0
    # The day is the one of the player.
    late = game("L", completed_at="2026-12-31T23:30:00-08:00")
    assert stats(late, period=year(2026))["totals"]["completed"] == 1


def test_short_play_counts_as_time_only():
    quick = game("A", s("2027-05-01", 40))
    result = stats(quick, period=month(2027, 5))
    assert result["totals"]["seconds"] == 40
    assert result["totals"]["sessions"] == result["totals"]["games"] == 0
    assert result["games"] == []
    assert result["records"] == {
        "longest_session": None,
        "longest_streak": None,
        "best_day": None,
        "busiest_month": None,
        "current_streak": None,
    }
    assert calendar_days(result) == {"2027-05-01": 40}

    def counts(*seconds: int):
        totals = stats(game("A", *(s("2027-05-01", item) for item in seconds)))
        return totals["totals"]["sessions"], totals["totals"]["games"]

    assert counts(299) == (0, 0)
    assert counts(300) == (1, 1)
    # Three short launches are no session, but the game was played.
    assert counts(100, 100, 100) == (0, 1)


def test_playtime_without_a_date():
    played = game(
        "A", s("2026-05-01", 4 * HOUR), s("2027-05-01", 6 * HOUR), rest=40 * HOUR
    )
    result = stats(played)
    assert result["totals"]["seconds"] == 50 * HOUR
    assert result["totals"]["undated_seconds"] == 40 * HOUR
    assert result["games"][0]["seconds"] == 50 * HOUR
    assert sum(calendar_days(result).values()) == 6 * HOUR
    years = [stats(played, period=year(value))["totals"] for value in (2026, 2027)]
    assert [item["seconds"] for item in years] == [4 * HOUR, 6 * HOUR]
    assert [item["undated_seconds"] for item in years] == [0, 0]


def test_a_total_below_its_sessions_gives_no_negative_time():
    result = stats(game("A", s("2027-05-01", 600), playtime=100))
    assert result["totals"]["seconds"] == 600
    assert result["totals"]["undated_seconds"] == 0


def test_an_empty_history():
    result = stats(game("A"), game("B", installed=True))
    assert result["played_ever"] is False
    assert result["first_month"] == "2027-06"
    assert result["totals"]["seconds"] == 0
    assert result["games"] == result["tags"]["top"] == result["removed"] == []
    assert result["records"]["current_streak"] == 0
    assert [badge["level"] for badge in result["badges"]] == [0] * 10
    assert stats()["library"]["games"] == 0
    recap = stats(period=year(2027))["recap"]
    assert recap["top_games"] == recap["first_played"] == recap["completed"] == []


def test_first_month():
    assert stats(game("A", s("2026-03-31", 40)))["first_month"] == "2026-03"
    # A wrong clock wrote a day that is still to come.
    assert stats(game("A", s("2099-03-31")))["first_month"] == "2027-06"


# ── Calendar, games, records and recap ──


def test_calendar_ranges():
    played = game("A", *days_in_a_row("2026-06-14", 4))
    result = stats(played)["calendar"]
    assert (result["start"], result["end"]) == ("2026-06-16", "2027-06-15")
    assert [day["date"] for day in result["days"]] == ["2026-06-16", "2026-06-17"]
    in_year = stats(played, period=year(2026))["calendar"]
    assert (in_year["start"], in_year["end"]) == ("2026-01-01", "2026-12-31")
    assert len(in_year["days"]) == 4
    in_month = stats(played, period=month(2028, 2))["calendar"]
    assert (in_month["start"], in_month["end"]) == ("2028-02-01", "2028-02-29")
    today = game("B", s("2027-06-15"))
    assert calendar_days(stats(today)) == {"2027-06-15": HOUR}
    leap = stats(played, now=datetime(2028, 2, 29))["calendar"]
    assert (leap["start"], leap["end"]) == ("2027-03-01", "2028-02-29")


def test_most_played_games():
    games = [game(f"G{i:02d}", s("2027-05-01", (i + 1) * 600)) for i in range(12)]
    gone = removed("Gone", s("2027-05-01", 10 * HOUR))
    ranked = stats(*games, gone)["games"]
    assert len(ranked) == 10
    assert ranked[0] == {
        "game_id": None,
        "title": "Gone",
        "removed": True,
        "seconds": 10 * HOUR,
    }
    assert [item["title"] for item in ranked[1:3]] == ["G11", "G10"]
    assert ranked[1]["game_id"] == games[11].game_id
    assert ranked[1]["removed"] is False


def test_records():
    result = stats(
        game("A", *days_in_a_row("2027-01-30", 3), s("2027-03-01", 5 * HOUR)),
        removed("B", s("2027-03-05T23:00:00+00:00", 6 * HOUR)),
    )["records"]
    assert result["longest_session"] == {
        "game_id": None,
        "title": "B",
        "removed": True,
        "seconds": 6 * HOUR,
        "date": "2027-03-05",
    }
    assert result["longest_streak"] == {
        "days": 3,
        "start": "2027-01-30",
        "end": "2027-02-01",
    }
    # 1 hour of the long session was on the 5th, 5 hours on the 6th.
    assert result["best_day"] == {"date": "2027-03-01", "seconds": 5 * HOUR}
    assert result["busiest_month"] == {"month": "2027-03", "seconds": 11 * HOUR}
    assert result["current_streak"] == 0


def test_the_busiest_month_is_not_always_the_last_one():
    played = game("A", s("2027-01-10", 5 * HOUR), s("2027-02-10"))
    result = stats(played)["records"]["busiest_month"]
    assert result == {"month": "2027-01", "seconds": 5 * HOUR}


def test_records_of_a_month_hold_only_that_month():
    played = game("A", *days_in_a_row("2027-04-28", 6))
    result = stats(played, period=month(2027, 5))["records"]
    assert result["longest_streak"]["days"] == 3
    assert result["busiest_month"] is None
    assert result["current_streak"] is None
    assert stats(played, period=year(2027))["records"]["current_streak"] is None


def test_the_current_streak_lasts_until_the_end_of_the_next_day():
    played = game("A", *days_in_a_row("2027-06-11", 4))  # up to yesterday
    assert stats(played)["records"]["current_streak"] == 4
    late = datetime(2027, 6, 15, 23, 59)
    assert stats(played, now=late)["records"]["current_streak"] == 4
    after = datetime(2027, 6, 16, 0, 0)
    assert stats(played, now=after)["records"]["current_streak"] == 0
    # Under 5 minutes today does not add a day and does not end it.
    quick = game("B", s("2027-06-15", 60))
    assert stats(played, quick)["records"]["current_streak"] == 4


def test_a_streak_day_adds_up_all_play_of_the_day():
    games = [
        game("A", s("2027-05-01", 200), s("2027-05-02", 299)),
        game("B", s("2027-05-01", 100)),
    ]
    assert stats(*games)["records"]["longest_streak"]["days"] == 1


def test_recap_of_a_past_year():
    games = [game(f"G{i}", s("2027-05-01", (i + 1) * HOUR)) for i in range(6)] + [
        game("Old", s("2026-05-01", 5 * HOUR), s("2027-02-01", HOUR)),
        game("Done", completed_at="2027-07-01"),
    ]
    recap = stats(*games, period=year(2027), now=datetime(2029, 1, 1))["recap"]
    assert recap["finished"] is True
    assert (recap["seconds"], recap["seconds_before"]) == (22 * HOUR, 5 * HOUR)
    assert [item["title"] for item in recap["top_games"]] == [
        "G5", "G4", "G3", "G2", "G1",
    ]  # fmt: skip
    assert [item["title"] for item in recap["first_played"]] == [
        f"G{i}" for i in range(6)
    ]
    assert [item["title"] for item in recap["completed"]] == ["Done"]
    assert recap["longest_streak"]["days"] == 1
    assert recap["busiest_month"]["month"] == "2027-05"


def test_recap_of_the_running_and_the_first_year():
    recap = stats(game("A", s("2027-05-01")), period=year(2027))["recap"]
    assert recap["finished"] is False
    assert recap["seconds_before"] is None
    assert stats(period=ALL_TIME)["recap"] is None
    assert stats(period=month(2027, 5))["recap"] is None


def test_first_time_played():
    def names(*games: StatsGame):
        recap = stats(*games, period=year(2027))["recap"]
        return [item["title"] for item in recap["first_played"]]

    assert names(game("A", s("2027-02-01"))) == ["A"]
    assert names(game("A", s("2027-01-01"))) == ["A"]
    # Imported playtime can be older.
    assert names(game("A", s("2027-02-01"), rest=6 * HOUR)) == []
    assert names(game("A", s("2026-02-01"), s("2027-02-01"))) == []
    # A quick test launch the year before was no play.
    assert names(game("A", s("2026-02-01", 40), s("2027-02-01"))) == ["A"]
    assert names(game("A", s("2027-02-01", 40))) == []


# ── Tags ──


def test_playtime_by_tag():
    result = stats(
        game("A", s("2027-05-01", 10 * HOUR), tags="sandbox, 2dcg"),
        game("B", s("2027-05-01", 5 * HOUR), tags="sandbox"),
        removed("C", s("2027-05-01", 5 * HOUR), tags="adventure"),
    )["tags"]["top"]
    assert (result[0]["name"], result[0]["seconds"], result[0]["share"]) == (
        "sandbox", 15 * HOUR, 0.75,
    )  # fmt: skip
    assert result[0]["in_library"] is True
    # Equal time: by name.
    assert [tag["name"] for tag in result[1:]] == [
        "2dcg",
        "adventure",
    ]
    assert result[2]["in_library"] is False


def test_the_time_of_games_without_tags_counts_in_the_share():
    games = [
        game("A", s("2027-05-01", 3 * HOUR), tags="sandbox"),
        game("B", s("2027-05-01", HOUR)),
    ]
    assert stats(*games)["tags"]["top"][0]["share"] == 0.75


def test_only_ten_tags_and_none_without_play():
    many = ", ".join(f"tag{i}" for i in range(14))
    result = stats(game("A", s("2027-05-01"), tags=many), game("B", tags="never"))
    assert len(result["tags"]["top"]) == 10
    assert "never" not in [tag["name"] for tag in result["tags"]["top"]]


def test_spellings_are_one_tag():
    games = [
        game("A", tags="Big Tits, big-tits"),
        game("B", tags="big tits"),
        game("C", tags="big tits,, "),
    ]
    (tag,) = tag_profile(games, [100, 200, 300])
    assert (tag.name, tag.seconds, tag.known_games) == ("big tits", 600, 3)


def test_tags_in_every_script_count():
    games = [
        game("A", tags="触手, お気に入り, ★"),
        game("B", tags="国产RPG"),
        game("C", tags="RPG, Ｒｐｇ"),
        game("D", tags="любимое 2, другое 2"),
    ]
    tags = tag_profile(games, [40, 30, 2, 20])
    assert {tag.name: tag.seconds for tag in tags} == {
        "触手": 40,
        "お気に入り": 40,
        "★": 40,
        "国产RPG": 30,
        "RPG": 2,
        "любимое 2": 20,
        "другое 2": 20,
    }


def test_games_without_tags_do_not_hide_the_tags_of_later_games():
    games = [game("A"), game("B", tags="sandbox")]
    (tag,) = tag_profile(games, [100, 200])
    assert (tag.name, tag.seconds, tag.library_share) == ("sandbox", 200, 1.0)


def test_a_tag_is_in_the_library_with_one_library_game():
    here = game("A", s("2027-05-01"), tags="sandbox")
    gone = removed("B", s("2027-05-01"), tags="sandbox, gone")
    tags = stats(here, gone)["tags"]["top"]
    assert {tag["name"]: tag["in_library"] for tag in tags} == {
        "sandbox": True,
        "gone": False,
    }


def standout_library(on_library: int, total: int, played: int) -> list[StatsGame]:
    """`total` games, `on_library` with the tag, `played` of them with 80 %."""
    games = [
        game(f"T{i}", *([s("2027-05-01", 2 * HOUR)] if i < played else []), tags="rare")
        for i in range(on_library)
    ]
    return games + [
        game(f"O{i}", *([s("2027-05-01", 2 * HOUR)] if i < 1 else []), tags="other")
        for i in range(total - on_library)
    ]


def test_tags_that_stand_out():
    tags = stats(*standout_library(5, 20, 4))["tags"]
    (tag,) = tags["standout"]
    assert (tag["name"], tag["share"], tag["library_share"]) == ("rare", 0.8, 0.25)
    assert tags["games_missing"] == 0


def test_a_common_tag_does_not_stand_out():
    games = [
        game(f"C{i}", s("2027-05-01", HOUR if i else 4 * HOUR), tags="common")
        for i in range(9)
    ] + [game("O", s("2027-05-01", HOUR), tags="other")]
    result = stats(*games)["tags"]
    assert result["top"][0]["share"] > 0.9
    assert result["standout"] == []


def test_the_difference_is_at_least_10_points():
    def shares(seconds: int) -> list[object]:
        # The tag is on half of the library.
        games = [game(f"A{i}", s("2027-05-01", seconds), tags="a") for i in range(5)]
        games += [game(f"B{i}", s("2027-05-01", 4000), tags="b") for i in range(5)]
        return stats(*games)["tags"]["standout"]

    assert len(shares(6000)) == 1  # 60 % against 50 %
    assert shares(5999) == []


def test_minimum_counts_of_tags_that_stand_out():
    # Two played games with the tag are too few.
    games = standout_library(2, 20, 2) + [
        game(f"X{i}", s("2027-05-01", 600), tags="x") for i in range(3)
    ]
    assert "rare" not in [tag["name"] for tag in stats(*games)["tags"]["standout"]]
    enough = stats(*standout_library(3, 20, 3), game("X", s("2027-05-01"), tags="x"))
    assert "rare" in [tag["name"] for tag in enough["tags"]["standout"]]
    few = stats(*standout_library(5, 20, 3))["tags"]
    assert (few["standout"], few["games_missing"]) == ([], 1)
    # Games without tags do not count.
    untagged = [game(f"U{i}", s("2027-05-01")) for i in range(9)]
    more = stats(*standout_library(5, 20, 3), *untagged)["tags"]
    assert (more["standout"], more["games_missing"]) == ([], 1)
    same = stats(*standout_library(5, 20, 4), *untagged)["tags"]["standout"]
    assert (same[0]["share"], same[0]["library_share"]) == (0.8, 0.25)


def test_removed_games_count_for_the_share_of_the_library():
    games = standout_library(5, 20, 4)
    gone = [
        removed(item.title, *item.sessions, tags=item.tags, uid=f"{i:032x}")
        for i, item in enumerate(games[:4])
    ]
    (tag,) = stats(*gone, *games[4:])["tags"]["standout"]
    assert tag["library_share"] == 0.25


def test_at_most_eight_tags_stand_out_the_largest_difference_first():
    tags = ", ".join(f"tag{i}" for i in range(9))
    games = [game(f"A{i}", s("2027-05-01"), tags=tags) for i in range(4)]
    games += [game("B", s("2027-05-01"), tags="most, tag1")]
    games += [game(f"C{i}", tags="none") for i in range(10)]
    result = stats(*games, period=year(2027))
    names = [tag["name"] for tag in result["tags"]["standout"]]
    assert result["recap"]["tags"] == result["tags"]["standout"]
    assert len(names) == 8
    assert names[:2] == ["tag1", "tag0"]


# ── The library and removed games ──


def test_the_library_as_it_is_now():
    games = [
        game("A", s("2027-05-01"), installed=True, play_status="Playing"),
        game(
            "B", s("2027-05-01", 60), wishlisted=True, play_status="Waiting For Update"
        ),
        game("C", wishlisted=True, play_status="Waiting For Update"),
        game("D", rest=HOUR, play_status="playing"),
        game("E", play_status="Waiting For Update"),
        removed("F", s("2027-05-01"), completed=True),
    ]
    expected = {
        "games": 5,
        "installed": 1,
        "wishlisted": 2,
        "never_played": 3,
        "statuses": [
            {"status": "Waiting For Update", "games": 3},
            {"status": "Playing", "games": 2},
        ],
    }
    for period in (ALL_TIME, year(2020), month(2027, 5)):
        assert stats(*games, period=period)["library"] == expected


def test_removed_games_newest_first():
    result = stats(
        removed(
            "Old", s("2027-05-01"), uid="1", removed_at="2027-05-02T23:00:00+00:00"
        ),
        # 03:00 UTC on the 3rd.
        removed("New", rest=60, uid="2", removed_at="2027-05-02T20:00:00-07:00"),
        removed("Odd", uid="3", removed_at="?"),
        game("Here"),
    )["removed"]
    assert [item["title"] for item in result] == ["New", "Old", "Odd"]
    assert result[1] == {
        "uid": "1",
        "title": "Old",
        "seconds": HOUR,
        "removed_at": "2027-05-02T23:00:00+00:00",
    }


# ── Badges ──


def badge(name: str, *games: StatsGame, **options):
    for item in stats(*games, **options)["badges"]:
        if item["id"] == name:
            return item["level"], item["value"]
    raise AssertionError(name)


def test_the_ten_badges():
    badges = stats()["badges"]
    assert [item["id"] for item in badges] == [
        "time_well_spent",
        "around_the_block",
        "going_steady",
        "regular",
        "one_more_scene",
        "night_owl",
        "happy_ending",
        "patch_notes_fan",
        "old_flame",
        "backlog_buster",
    ]
    assert all(set(item) == {"id", "levels", "value", "level"} for item in badges)


@pytest.mark.parametrize(
    ("hours", "level"),
    [(10, 1), (32, 1), (50, 2), (200, 3), (240, 3)],
)
def test_time_well_spent(hours, level):
    assert badge("time_well_spent", game("A", rest=hours * HOUR))[0] == level


@pytest.mark.parametrize(("hours", "level"), [(10, 1), (50, 2), (200, 3)])
def test_time_well_spent_just_below(hours, level):
    games = [game("A", rest=hours * HOUR - 1 - 60), removed("B", s("2027-05-01", 60))]
    assert badge("time_well_spent", *games)[0] == level - 1


@pytest.mark.parametrize(
    ("count", "level"), [(4, 0), (5, 1), (14, 1), (15, 2), (16, 2), (39, 2), (40, 3)]
)
def test_around_the_block(count, level):
    games = [game(f"A{i}", rest=300) for i in range(count)]
    games += [game(f"B{i}", s("2027-05-01", 299)) for i in range(9)]
    assert badge("around_the_block", *games) == (level, count)


@pytest.mark.parametrize(("hours", "level"), [(5, 1), (15, 2), (40, 3)])
def test_going_steady(hours, level):
    other = game("B", rest=4 * HOUR)
    assert badge("going_steady", game("A", rest=hours * HOUR), other)[0] == level
    below = game("A", rest=hours * HOUR - 1)
    assert badge("going_steady", below, other)[0] == level - 1


@pytest.mark.parametrize(
    ("days", "level"), [(2, 0), (3, 1), (6, 1), (7, 2), (29, 2), (30, 3)]
)
def test_regular(days, level):
    played = game("A", *days_in_a_row("2026-12-20", days), s("2027-06-15"))
    assert badge("regular", played) == (level, days)
    short = game("A", *days_in_a_row("2026-12-20", days, seconds=299))
    assert badge("regular", short) == (0, 0)


@pytest.mark.parametrize(("hours", "level"), [(2, 1), (4, 2), (8, 3)])
def test_one_more_scene(hours, level):
    assert badge("one_more_scene", game("A", s("2027-05-01", hours * HOUR)))[0] == level
    below = [s("2027-05-01", hours * HOUR - 1), s("2027-05-02", 600)]
    assert badge("one_more_scene", game("A", *below))[0] == level - 1


def test_night_owl():
    def night(count: int, clock: str = "00:00:00", seconds: int = 600):
        start = date(2027, 1, 1)
        return game(
            "A",
            *(
                s(f"{start + timedelta(days=i)}T{clock}-07:00", seconds)
                for i in range(count)
            ),
        )

    assert badge("night_owl", night(6)) == (0, 6)
    assert badge("night_owl", night(9)) == (0, 9)
    assert badge("night_owl", night(10)) == (1, 10)
    assert badge("night_owl", night(10, "04:59:59")) == (1, 10)
    assert badge("night_owl", night(10, "05:00:00")) == (0, 0)
    assert badge("night_owl", night(10, "23:59:59")) == (0, 0)
    assert badge("night_owl", night(10, seconds=299)) == (0, 0)


@pytest.mark.parametrize(
    ("count", "level"), [(0, 0), (1, 1), (9, 1), (10, 2), (24, 2), (25, 3)]
)
def test_happy_ending(count, level):
    games = [
        # An archived game keeps its date.
        game(f"A{i}", completed_at="2027-01-01", play_status="Archived")
        if i % 2
        else removed(f"A{i}", completed=True, uid=str(i))
        for i in range(count)
    ]
    assert badge("happy_ending", *games, game("Open")) == (level, count)


@pytest.mark.parametrize(
    ("count", "level"), [(2, 0), (3, 1), (4, 1), (5, 2), (9, 2), (10, 3)]
)
def test_patch_notes_fan(count, level):
    sessions = [s("2027-05-01", version=f"0.{i}") for i in range(count)]
    assert badge("patch_notes_fan", game("A", *sessions)) == (level, count)


def test_equal_versions_are_one():
    played = [s("2027-05-01", version=item) for item in ("0.8", "v0.8", "0.9", "", " ")]
    assert badge("patch_notes_fan", game("A", *played)) == (0, 2)
    # Versions of two games do not add up, and a quick look is not play.
    more = [s("2027-05-01", version="1"), s("2027-05-01", 60, version="2")]
    assert badge("patch_notes_fan", game("A", *played), game("B", *more)) == (0, 2)
    # Two quick looks at one version can add up to play.
    twice = [s("2027-05-01", 200, version="3"), s("2027-05-02", 200, version="v3")]
    assert badge("patch_notes_fan", game("A", *twice)) == (0, 1)


def test_old_flame():
    first = s("2026-01-01T12:00:00+00:00", HOUR)
    # 180 days after the end of the first session.
    at = datetime(2026, 1, 1, 13) + timedelta(days=180)
    back = s(f"{at.isoformat()}+00:00")
    early = s(f"{(at - timedelta(seconds=1)).isoformat()}+00:00")
    assert badge("old_flame", game("A", first, back)) == (1, 1)
    assert badge("old_flame", game("A", back, first)) == (1, 1)
    assert badge("old_flame", game("A", first, early)) == (0, 0)
    # A quick launch in between is no session; two games do not count together.
    quick = s("2026-04-01", 60)
    assert badge("old_flame", game("A", first, quick, back)) == (1, 1)
    assert badge("old_flame", game("A", first), game("B", back)) == (0, 0)
    assert badge("old_flame", removed("A", s("2026-01-05"), s("2026-09-05"))) == (1, 1)


def test_backlog_buster():
    added = "2026-05-01T12:00:00+00:00"
    late = s("2027-06-01")
    assert badge("backlog_buster", game("A", late, date_added=added)) == (1, 1)
    exact = s("2027-05-01T12:00:00+00:00")
    assert badge("backlog_buster", game("A", exact, date_added=added)) == (0, 0)
    after = s("2027-05-01T12:00:01+00:00")
    assert badge("backlog_buster", game("A", after, date_added=added)) == (1, 1)
    imported = game("A", late, rest=3 * HOUR, date_added=added)
    assert badge("backlog_buster", imported) == (0, 0)
    played = game("A", s("2026-06-01"), late, date_added=added)
    assert badge("backlog_buster", played) == (0, 0)
    assert badge("backlog_buster", game("A", late)) == (0, 0)


def test_badges_ignore_the_period_and_follow_forgetting():
    kept = removed("Gone", s("2020-05-01", 10 * HOUR), date_added="2015-01-01")
    everything = stats(kept)["badges"]
    assert stats(kept, period=month(2027, 6))["badges"] == everything
    assert badge("time_well_spent", kept)[0] == 1
    assert badge("time_well_spent")[0] == 0


# ── Reading the records ──


@pytest.fixture
def fresh_database(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "library.db"))
    database.init_db()


def write(sql: str, *values: object) -> None:
    with closing(database.get_connection()) as conn, conn:
        conn.execute(sql, values)


def test_records_of_the_library_and_of_removed_games(fresh_database):
    here = database.add_game("Here", "", tags="a, b")
    gone = database.add_game("Gone", "/games/gone/run.sh", tags="c")
    for game_id in (here, gone):
        write(
            "INSERT INTO play_sessions (game_id, version, started_at, duration_seconds) VALUES (?, '1.0', '2027-05-01T12:00:00+00:00', 600)",
            game_id,
        )
        write("UPDATE games SET playtime_seconds = 900 WHERE id = ?", game_id)
    database.update_game(gone, {"play_status": "Completed"})
    first, second = database.get_stats_records()
    assert (first.title, first.tags, first.playtime) == ("Here", "a, b", 900)
    assert (first.installed, first.wishlisted) == (False, True)
    assert (second.installed, second.wishlisted, second.completed) == (
        True,
        False,
        True,
    )
    assert second.sessions == (StatsSession("1.0", "2027-05-01T12:00:00+00:00", 600),)

    database.delete_game(gone)
    first, second = database.get_stats_records()
    assert (second.title, second.game_id, second.tags) == ("Gone", None, "c")
    assert (len(second.uid), second.completed, second.playtime) == (32, True, 900)
    assert second.removed_at and second.completed_at and second.date_added
    assert len(second.sessions) == 1
    assert database.count_removed_games() == 1


def test_the_read_sees_one_state(fresh_database):
    """A tick writes the total and the session together; both or none show."""
    game_id = database.add_game("A", "")
    write(
        "INSERT INTO play_sessions (game_id, started_at, duration_seconds) VALUES (?, '2027-05-01T12:00:00+00:00', 0)",
        game_id,
    )
    stop = threading.Event()

    def ticks() -> None:
        with closing(sqlite3.connect(database.DB_PATH, timeout=30)) as conn:
            while not stop.is_set():
                with conn:
                    conn.execute(
                        "UPDATE games SET playtime_seconds = playtime_seconds + 1"
                    )
                    conn.execute(
                        "UPDATE play_sessions SET duration_seconds = duration_seconds + 1"
                    )

    writer = threading.Thread(target=ticks)
    writer.start()
    try:
        for _ in range(200):
            (record,) = database.get_stats_records()
            assert record.playtime == record.sessions[0].duration
    finally:
        stop.set()
        writer.join()

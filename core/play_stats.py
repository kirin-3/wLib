# SPDX-License-Identifier: GPL-3.0-or-later
"""The numbers of the Stats page, worked out from play history.

Pure: the caller gives the records, a period and the local time. Nothing here
reads the database, the clock or a setting, and nothing is stored.

- A session belongs to the days on the clock where it was played (the UTC offset
  of its start). Its counted duration is used, not its end, because a crash
  leaves the end empty. A time without an offset is read as it stands.
- Play under 5 minutes does not count as playing: not as a session, a game
  played, a version played or a day of a streak. Its time still counts.
- Playtime without a session, such as imported playtime, has no date. It counts
  for All time only.
"""

from __future__ import annotations

import calendar
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import cached_property
from typing import Literal

from core.tag_keys import color_key
from core.versions import normalize_version

PeriodKind = Literal["month", "year", "all"]

MIN_PLAY_SECONDS = 300
TOP_GAMES = 10
TOP_TAGS = 10
RECAP_GAMES = 5
STANDOUT_TAGS = 8
STANDOUT_POINTS = 10
STANDOUT_TAG_GAMES = 3
STANDOUT_PLAYED_GAMES = 5
NIGHT_ENDS_AT_HOUR = 5
OLD_FLAME_BREAK = timedelta(days=180)
BACKLOG_AGE = timedelta(days=365)
# A damaged file can claim a session of millions of years. The rest of such a
# session counts for its last day.
MAX_SESSION_DAYS = 366

_HOUR = 3600
_DAY = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class StatsSession:
    version: str
    started_at: str
    duration: int


@dataclass(frozen=True, slots=True)
class StatsGame:
    """A library game (`game_id`) or the kept history of a removed one (`uid`)."""

    title: str
    game_id: int | None = None
    uid: str = ""
    removed_at: str = ""
    tags: str = ""
    playtime: int = 0
    date_added: str = ""
    completed_at: str = ""
    completed: bool = False
    installed: bool = False
    wishlisted: bool = False
    play_status: str = ""
    sessions: tuple[StatsSession, ...] = ()


@dataclass(frozen=True, slots=True)
class Period:
    kind: PeriodKind
    year: int = 0
    month: int = 0

    @property
    def bounds(self) -> tuple[date, date] | None:
        """The first and last day, or None for All time."""
        if self.kind == "all":
            return None
        first_month, last_month = (
            (self.month, self.month) if self.kind == "month" else (1, 12)
        )
        last_day = calendar.monthrange(self.year, last_month)[1]
        return (
            date(self.year, first_month, 1),
            date(self.year, last_month, last_day),
        )

    def has(self, day: date) -> bool:
        bounds = self.bounds
        return bounds is None or bounds[0] <= day <= bounds[1]


ALL_TIME = Period("all")


# ── Sessions and days ──


@dataclass(frozen=True, slots=True)
class _Clock:
    """A stored time: what the clock showed, and an order across offsets."""

    wall: datetime
    order: datetime


def _clock(value: str) -> _Clock | None:
    try:
        at = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        wall = at.replace(tzinfo=None)
        return _Clock(wall, wall - (at.utcoffset() or timedelta()))
    except (ValueError, OverflowError):
        return None


def _day_of(value: str) -> date | None:
    at = _clock(value)
    return at.wall.date() if at is not None else None


def session_days(start: datetime, seconds: int) -> list[tuple[date, int]]:
    """The part of a session on each day it touches."""
    parts: list[tuple[date, int]] = []
    day = start.date()
    left = seconds
    # Whole seconds, so that the parts add up to the duration.
    room = 24 * _HOUR - (start.hour * _HOUR + start.minute * 60 + start.second)
    while left > room and len(parts) < MAX_SESSION_DAYS - 1 and day < date.max:
        parts.append((day, room))
        left -= room
        day += _DAY
        room = 24 * _HOUR
    parts.append((day, left))
    return parts


@dataclass(frozen=True, slots=True)
class _Played:
    """A session with a readable start."""

    start: _Clock
    seconds: int
    version: str
    days: tuple[tuple[date, int], ...]

    @property
    def counts(self) -> bool:
        return self.seconds >= MIN_PLAY_SECONDS

    @property
    def day(self) -> date:
        return self.start.wall.date()


class _Game:
    """A record with its sessions on days, the oldest first."""

    def __init__(self, record: StatsGame) -> None:
        self.record: StatsGame = record
        played: list[_Played] = []
        for session in record.sessions:
            start = _clock(session.started_at)
            if start is not None and session.duration >= 0:
                days = session_days(start.wall, session.duration)
                played.append(
                    _Played(start, session.duration, session.version, tuple(days))
                )
        played.sort(key=lambda item: item.start.order)
        self.sessions: tuple[_Played, ...] = tuple(played)
        dated = sum(item.seconds for item in played)
        self.undated: int = max(0, record.playtime - dated)
        self.total: int = dated + self.undated

    @cached_property
    def counted(self) -> tuple[_Played, ...]:
        return tuple(item for item in self.sessions if item.counts)

    @property
    def completed(self) -> bool:
        return self.record.completed or bool(self.record.completed_at.strip())

    def seconds_in(self, period: Period) -> int:
        if period.kind == "all":
            return self.total
        return sum(
            seconds
            for session in self.sessions
            for day, seconds in session.days
            if period.has(day)
        )

    def completed_in(self, period: Period) -> bool:
        if period.kind == "all":
            return self.completed
        day = _day_of(self.record.completed_at)
        return day is not None and period.has(day)

    def reference(self) -> dict[str, object]:
        return {
            "game_id": self.record.game_id,
            "title": self.record.title,
            "removed": self.record.game_id is None,
        }


def _seconds_by_day(games: Iterable[_Game]) -> Counter[date]:
    days: Counter[date] = Counter()
    for game in games:
        for session in game.sessions:
            for day, seconds in session.days:
                if seconds:
                    days[day] += seconds
    return days


@dataclass(frozen=True, slots=True)
class _Streak:
    days: int
    first: date
    last: date

    def payload(self) -> dict[str, object]:
        return {
            "days": self.days,
            "start": self.first.isoformat(),
            "end": self.last.isoformat(),
        }


def _streaks(days: Mapping[date, int]) -> list[_Streak]:
    """Days in a row with at least 5 minutes of play, in order."""
    found: list[_Streak] = []
    for day in sorted(day for day, seconds in days.items() if _is_play(seconds)):
        if found and day - found[-1].last == _DAY:
            found[-1] = _Streak(found[-1].days + 1, found[-1].first, day)
        else:
            found.append(_Streak(1, day, day))
    return found


def _is_play(seconds: int) -> bool:
    return seconds >= MIN_PLAY_SECONDS


def _longest(streaks: Iterable[_Streak]) -> _Streak | None:
    return max(streaks, key=lambda streak: streak.days, default=None)


# ── Tags ──


@dataclass(frozen=True, slots=True)
class TagStats:
    """One tag over the games that have tags."""

    key: str
    name: str
    seconds: int
    played_games: int
    # Library games, and removed games with history: a removed favorite must not
    # make its tags stand out only because it is gone.
    known_games: int
    library_games: int
    playtime_share: float
    library_share: float
    # `playtime_share` is at least STANDOUT_POINTS above `library_share`.
    above_library: bool


def _tag_names(tags: str) -> dict[str, str]:
    """Each tag of a game once, by key."""
    names: dict[str, str] = {}
    for raw in tags.split(","):
        name = raw.strip()
        key = color_key(name)
        if key:
            _ = names.setdefault(key, name)
    return names


def tag_profile(
    games: Sequence[StatsGame], seconds_by_game: Sequence[int]
) -> list[TagStats]:
    """What the games with each tag were played, against the whole library.

    `seconds_by_game` has the playtime of each game of `games`. A game's full
    time counts for each of its tags. Games without tags are left out of both
    shares.
    """
    spellings: dict[str, Counter[str]] = {}
    seconds: Counter[str] = Counter()
    played: Counter[str] = Counter()
    known: Counter[str] = Counter()
    library: Counter[str] = Counter()
    all_seconds = all_games = 0
    for game, game_seconds in zip(games, seconds_by_game, strict=True):
        names = _tag_names(game.tags)
        if not names:
            continue
        all_games += 1
        all_seconds += game_seconds
        for key, name in names.items():
            spellings.setdefault(key, Counter())[name] += 1
            known[key] += 1
            seconds[key] += game_seconds
            played[key] += _is_play(game_seconds)
            library[key] += game.game_id is not None
    return [
        TagStats(
            key=key,
            name=min(names, key=lambda name: (-names[name], name)),
            seconds=seconds[key],
            played_games=played[key],
            known_games=known[key],
            library_games=library[key],
            playtime_share=seconds[key] / all_seconds if all_seconds else 0.0,
            library_share=known[key] / all_games,
            # In whole numbers: a difference of exactly 10 points counts.
            above_library=all_seconds > 0
            and 100 * (seconds[key] * all_games - known[key] * all_seconds)
            >= STANDOUT_POINTS * all_seconds * all_games,
        )
        for key, names in spellings.items()
    ]


def _tag_payload(tag: TagStats, share: float) -> dict[str, object]:
    return {
        "name": tag.name,
        "seconds": tag.seconds,
        "share": share,
        "library_share": tag.library_share,
        "played_games": tag.played_games,
        "in_library": tag.library_games > 0,
    }


def _top_tags(profile: Iterable[TagStats], playtime: int) -> list[dict[str, object]]:
    """The tags with the most hours; the share is of all playtime."""
    ranked = sorted(
        (tag for tag in profile if tag.seconds),
        key=lambda tag: (-tag.seconds, tag.name.casefold()),
    )
    return [_tag_payload(tag, tag.seconds / playtime) for tag in ranked[:TOP_TAGS]]


def _standout_tags(
    profile: Iterable[TagStats], played_games: int
) -> list[dict[str, object]]:
    if played_games < STANDOUT_PLAYED_GAMES:
        return []
    ranked = sorted(
        (
            tag
            for tag in profile
            if tag.above_library and tag.played_games >= STANDOUT_TAG_GAMES
        ),
        key=lambda tag: (tag.library_share - tag.playtime_share, tag.name.casefold()),
    )
    return [_tag_payload(tag, tag.playtime_share) for tag in ranked[:STANDOUT_TAGS]]


# ── Badges ──


def _level(value: int, levels: Sequence[int]) -> int:
    return sum(value >= level for level in levels)


def _hours(*hours: int) -> tuple[int, ...]:
    return tuple(_HOUR * value for value in hours)


def _versions_played(game: _Game) -> int:
    seconds: Counter[str] = Counter()
    for session in game.sessions:
        if version := normalize_version(session.version):
            seconds[version] += session.seconds
    return sum(map(_is_play, seconds.values()))


def _returned(game: _Game) -> bool:
    """A session long after the one before it."""
    return any(
        later.start.order - earlier.start.order - timedelta(seconds=earlier.seconds)
        >= OLD_FLAME_BREAK
        for earlier, later in zip(game.counted, game.counted[1:], strict=False)
        # Shorter than any break that counts, so the subtraction cannot overflow.
        if earlier.seconds < MAX_SESSION_DAYS * 24 * _HOUR
    )


def _waited(game: _Game) -> bool:
    """A first session long after the game was added."""
    added = _clock(game.record.date_added)
    return (
        added is not None
        and not game.undated
        and bool(game.counted)
        and game.counted[0].start.order - added.order > BACKLOG_AGE
    )


def _badges(
    games: Sequence[_Game], days: Mapping[date, int]
) -> list[dict[str, object]]:
    sessions = [session for game in games for session in game.counted]
    streak = _longest(_streaks(days))
    rules: list[tuple[str, tuple[int, ...], int]] = [
        ("time_well_spent", _hours(10, 50, 200), sum(game.total for game in games)),
        (
            "around_the_block",
            (5, 15, 40),
            sum(_is_play(game.total) for game in games),
        ),
        (
            "going_steady",
            _hours(5, 15, 40),
            max((game.total for game in games), default=0),
        ),
        ("regular", (3, 7, 30), streak.days if streak else 0),
        (
            "one_more_scene",
            _hours(2, 4, 8),
            max((session.seconds for session in sessions), default=0),
        ),
        (
            "night_owl",
            (10,),
            sum(session.start.wall.hour < NIGHT_ENDS_AT_HOUR for session in sessions),
        ),
        ("happy_ending", (1, 10, 25), sum(game.completed for game in games)),
        (
            "patch_notes_fan",
            (3, 5, 10),
            max((_versions_played(game) for game in games), default=0),
        ),
        ("old_flame", (1,), sum(map(_returned, games))),
        ("backlog_buster", (1,), sum(map(_waited, games))),
    ]
    return [
        {
            "id": name,
            "levels": list(levels),
            "value": value,
            "level": _level(value, levels),
        }
        for name, levels, value in rules
    ]


# ── The parts of an answer ──


def _library(games: Iterable[_Game]) -> dict[str, object]:
    library = [game for game in games if game.record.game_id is not None]
    # The library filter compares statuses without case.
    statuses: dict[str, tuple[str, int]] = {}
    for game in library:
        status = game.record.play_status
        name, count = statuses.get(status.lower(), (status, 0))
        statuses[status.lower()] = (name, count + 1)
    return {
        "games": len(library),
        "installed": sum(game.record.installed for game in library),
        "wishlisted": sum(game.record.wishlisted for game in library),
        "never_played": sum(not _is_play(game.total) for game in library),
        "statuses": [
            {"status": name, "games": count}
            for name, count in sorted(statuses.values(), key=lambda item: -item[1])
        ],
    }


def _removed(games: Iterable[_Game]) -> list[dict[str, object]]:
    def order(game: _Game) -> datetime:
        at = _clock(game.record.removed_at)
        return at.order if at is not None else datetime.min

    return [
        {
            "uid": game.record.uid,
            "title": game.record.title,
            "seconds": game.total,
            "removed_at": game.record.removed_at,
        }
        for game in sorted(games, key=order, reverse=True)
        if game.record.game_id is None
    ]


def _busiest_month(days: Mapping[date, int]) -> dict[str, object] | None:
    months: Counter[tuple[int, int]] = Counter()
    for day, seconds in days.items():
        months[day.year, day.month] += seconds
    best = max(sorted(months), key=lambda month: months[month], default=None)
    if best is None or not _is_play(months[best]):
        return None
    return {"month": f"{best[0]:04d}-{best[1]:02d}", "seconds": months[best]}


def _records(
    games: Iterable[_Game], days: Mapping[date, int], period: Period, today: date
) -> dict[str, object]:
    longest = max(
        (
            (session, game)
            for game in games
            for session in game.counted
            if period.has(session.day)
        ),
        key=lambda item: item[0].seconds,
        default=None,
    )
    streaks = _streaks(days)
    streak = _longest(streaks)
    best_day = max(sorted(days), key=lambda day: days[day], default=None)
    # It lasts until the end of the day after the last day played.
    current = streaks[-1] if streaks and today - streaks[-1].last <= _DAY else None
    return {
        "longest_session": {
            **longest[1].reference(),
            "seconds": longest[0].seconds,
            "date": longest[0].day.isoformat(),
        }
        if longest
        else None,
        "longest_streak": streak.payload() if streak else None,
        "best_day": {"date": best_day.isoformat(), "seconds": days[best_day]}
        if best_day is not None and _is_play(days[best_day])
        else None,
        "busiest_month": None if period.kind == "month" else _busiest_month(days),
        "current_streak": (current.days if current else 0)
        if period.kind == "all"
        else None,
    }


def _calendar(
    days: Mapping[date, int], period: Period, today: date
) -> dict[str, object]:
    if (bounds := period.bounds) is not None:
        first, last = bounds
    else:
        # The last 12 months: from the day after the same day last year.
        last = today
        last_year = today.year - 1
        first = date(
            last_year,
            today.month,
            min(today.day, calendar.monthrange(last_year, today.month)[1]),
        )
        first += _DAY
    return {
        "start": first.isoformat(),
        "end": last.isoformat(),
        "days": [
            {"date": day.isoformat(), "seconds": days[day]}
            for day in sorted(days)
            if first <= day <= last
        ],
    }


def _ranked(
    games: Sequence[_Game], seconds: Sequence[int], limit: int
) -> list[dict[str, object]]:
    ranked = sorted(
        (
            (game_seconds, game)
            for game_seconds, game in zip(seconds, games, strict=True)
            if _is_play(game_seconds)
        ),
        key=lambda item: (-item[0], item[1].record.title.casefold()),
    )
    return [
        {**game.reference(), "seconds": game_seconds}
        for game_seconds, game in ranked[:limit]
    ]


def _first_played_in(game: _Game, period: Period) -> bool:
    bounds = period.bounds
    if bounds is None or game.undated or not _is_play(game.seconds_in(period)):
        return False
    before = sum(
        seconds
        for session in game.sessions
        for day, seconds in session.days
        if day < bounds[0]
    )
    return not _is_play(before)


def _recap(
    games: Sequence[_Game],
    seconds: Sequence[int],
    days: Mapping[date, int],
    all_days: Mapping[date, int],
    standouts: list[dict[str, object]],
    period: Period,
    today: date,
) -> dict[str, object]:
    year_before = sum(
        day_seconds
        for day, day_seconds in all_days.items()
        if day.year == period.year - 1
    )
    streak = _longest(_streaks(days))
    by_title = sorted(games, key=lambda game: game.record.title.casefold())
    return {
        "finished": period.year < today.year,
        "seconds": sum(seconds),
        "seconds_before": year_before or None,
        "top_games": _ranked(games, seconds, RECAP_GAMES),
        "tags": standouts,
        "first_played": [
            game.reference() for game in by_title if _first_played_in(game, period)
        ],
        "completed": [
            game.reference() for game in by_title if game.completed_in(period)
        ],
        "longest_streak": streak.payload() if streak else None,
        "busiest_month": _busiest_month(days),
    }


def play_stats(
    records: Sequence[StatsGame], period: Period, now: datetime
) -> dict[str, object]:
    """The numbers of one period. `now` is the local time of this computer."""
    today = now.date()
    games = [_Game(record) for record in records]
    all_days = _seconds_by_day(games)
    days = {day: seconds for day, seconds in all_days.items() if period.has(day)}
    seconds = [game.seconds_in(period) for game in games]
    playtime = sum(seconds)

    profile = tag_profile(records, seconds)
    played_with_tags = sum(
        _is_play(game_seconds) and bool(_tag_names(record.tags))
        for record, game_seconds in zip(records, seconds, strict=True)
    )
    standouts = _standout_tags(profile, played_with_tags)

    current_month = f"{today.year:04d}-{today.month:02d}"
    first_day = min(all_days, default=today)
    return {
        "period": {"kind": period.kind, "year": period.year, "month": period.month},
        "today": today.isoformat(),
        "first_month": min(
            f"{first_day.year:04d}-{first_day.month:02d}", current_month
        ),
        "played_ever": any(game.total for game in games),
        "totals": {
            "seconds": playtime,
            "sessions": sum(
                period.has(session.day) for game in games for session in game.counted
            ),
            "games": sum(map(_is_play, seconds)),
            "completed": sum(game.completed_in(period) for game in games),
            "undated_seconds": sum(game.undated for game in games)
            if period.kind == "all"
            else 0,
        },
        "calendar": _calendar(all_days, period, today),
        "games": _ranked(games, seconds, TOP_GAMES),
        "tags": {
            "top": _top_tags(profile, playtime),
            "standout": standouts,
            "games_missing": max(0, STANDOUT_PLAYED_GAMES - played_with_tags),
        },
        "records": _records(games, days, period, today),
        "recap": _recap(games, seconds, days, all_days, standouts, period, today)
        if period.kind == "year"
        else None,
        "library": _library(games),
        "badges": _badges(games, all_days),
        "removed": _removed(games),
    }

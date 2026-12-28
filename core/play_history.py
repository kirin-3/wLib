# SPDX-License-Identifier: GPL-3.0-or-later
"""Play history that outlives a library entry, and how two copies combine.

A game that leaves the library keeps its title, tags, links, sessions and
playtime in `removed_games` / `removed_play_sessions` (`retire()`). Adding the
game again gives them back (`give_back()`). Forgetting is final: the random
sync identity goes into `forgotten_games`, and no copy with that identity is
kept again.

Sync combines instead of replacing. The rules give the same result in both
orders, and combining the same data again changes nothing, so two computers
settle after one exchange:

- A session is identified by its start moment. If two copies give it different
  versions, which the app never writes, the first copy's version stays.
- Playtime is the sum of the combined sessions plus the playtime without a
  session, for which the larger value of the two copies counts.

One case does depend on the order: a file from wLib 0.4.0 or older has a total
but no sessions. A computer without the sessions takes the total as playtime
without a session, so a later sync with the computer that has them counts the
same hours twice. Only such old files do this, so it is accepted.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import cast

from core import lewdcorner
from core.backup_format import SQLITE_INTEGER_MAX
from core.f95zone import normalize_thread_url, thread_match_key
from core.iso_times import local_now_iso, with_local_offset
from core.store_links import (
    MATCHABLE_SOURCES,
    StoreLink,
    coerce_store_links,
    link_match_allowed,
)

BACKUP_KEY = "play_history"
STATS_SETTING = "stats_enabled"
COMPLETED_PLAY_STATUS = "Completed"  # i18n-ignore: saved values and SQL


@dataclass(frozen=True, slots=True)
class Session:
    version: str
    started_at: str
    ended_at: str | None
    duration: int


@dataclass(frozen=True, slots=True)
class PlayData:
    """One copy of a game's play history.

    `sessions` is None for a copy from before the play journal, which knows
    only the total.
    """

    playtime: int = 0
    last_played: str = ""
    last_played_version: str = ""
    sessions: tuple[Session, ...] | None = ()


@dataclass(frozen=True, slots=True)
class RemovedGame:
    uid: str
    title: str = ""
    developer: str = ""
    engine: str = ""
    tags: str = ""
    f95_url: str = ""
    lc_url: str = ""
    links: tuple[tuple[str, str, str], ...] = ()
    play: PlayData = PlayData()
    play_status: str = ""
    completed_at: str = ""
    date_added: str = ""
    removed_at: str = ""


@dataclass(frozen=True, slots=True)
class FileHistory:
    """The kept histories and forgotten identities of a backup or sync file."""

    removed: dict[str, RemovedGame]
    forgotten: dict[str, str]


# ── Times ──


def moment(value: object) -> datetime | None:
    """The UTC moment of a stored time; without an offset it is local time."""
    zoned = with_local_offset(value)
    if not isinstance(zoned, str) or not zoned.strip():
        return None
    try:
        return datetime.fromisoformat(zoned.strip().replace("Z", "+00:00")).astimezone(
            UTC
        )
    except (ValueError, OverflowError):
        return None


def _time_key(value: object) -> str:
    """Equal for two texts of one moment; a time nobody can read stays text."""
    at = moment(value)
    return at.isoformat() if at is not None else str(value or "").strip()


def _later(first: str, second: str) -> str:
    """The later time; `first` for equal ones, a readable one before others."""
    left, right = moment(first), moment(second)
    if left is not None and right is not None:
        return second if right > left else first
    if left is None and right is None:
        return max(first, second)
    return first if left is not None else second


def _text(value: object) -> str:
    return str(value or "")


def _zoned(value: object) -> str:
    return _text(with_local_offset(value))


# ── Combining ──


def _combine_session(first: Session, second: Session) -> Session:
    ended = _later(first.ended_at or "", second.ended_at or "")
    return Session(
        # Both known and different: the first copy is the side that is used.
        version=first.version or second.version,
        started_at=first.started_at,
        ended_at=ended or None,
        duration=max(first.duration, second.duration),
    )


def _by_start(sessions: Iterable[Session]) -> dict[str, Session]:
    found: dict[str, Session] = {}
    for session in sessions:
        key = _time_key(session.started_at)
        found[key] = _combine_session(found[key], session) if key in found else session
    return found


def _total(sessions: Iterable[Session]) -> int:
    return sum(session.duration for session in sessions)


def combine(first: PlayData, second: PlayData) -> PlayData:
    """Both copies' play history. `first` is the side whose texts are used
    where both copies name the same moment."""
    if first.sessions is None or second.sessions is None:
        kept = second.sessions if first.sessions is None else first.sessions
        sessions = None if kept is None else tuple(_by_start(kept).values())
        playtime = max(first.playtime, second.playtime, _total(sessions or ()))
    else:
        left, right = _by_start(first.sessions), _by_start(second.sessions)
        merged = {
            key: _combine_session(left[key], right[key])
            if key in left and key in right
            else left.get(key) or right[key]
            for key in sorted({*left, *right})
        }
        sessions = tuple(merged.values())
        rest = max(
            0,
            first.playtime - _total(left.values()),
            second.playtime - _total(right.values()),
        )
        playtime = rest + _total(sessions)
    last_played = _later(first.last_played, second.last_played)
    newer, older = (
        (first, second) if last_played == first.last_played else (second, first)
    )
    return PlayData(
        playtime=min(playtime, SQLITE_INTEGER_MAX),
        last_played=last_played,
        last_played_version=newer.last_played_version or older.last_played_version,
        sessions=sessions,
    )


def _play_key(play: PlayData) -> tuple[object, ...]:
    sessions = (
        None
        if play.sessions is None
        else sorted(
            (key, session.version, _time_key(session.ended_at), session.duration)
            for key, session in _by_start(play.sessions).items()
        )
    )
    return (
        play.playtime,
        _time_key(play.last_played),
        play.last_played_version,
        sessions,
    )


def same_play(first: PlayData, second: PlayData) -> bool:
    """True when both copies say the same, whatever offsets their times have."""
    return _play_key(first) == _play_key(second)


def _descriptive(game: RemovedGame) -> list[object]:
    return [
        game.title,
        game.developer,
        game.engine,
        game.tags,
        game.f95_url,
        game.lc_url,
        sorted(game.links),
        game.play_status,
        _time_key(game.date_added),
    ]


def _removed_key(game: RemovedGame) -> tuple[object, ...]:
    return (
        game.uid,
        _descriptive(game),
        _time_key(game.completed_at),
        _time_key(game.removed_at),
        _play_key(game.play),
    )


def same_removed(first: RemovedGame, second: RemovedGame) -> bool:
    return _removed_key(first) == _removed_key(second)


def combine_removed(first: RemovedGame, second: RemovedGame) -> RemovedGame:
    """Two kept histories of one game: the earlier removal describes it, so a
    computer that applies a removal ends up with the data of the file."""

    def order(game: RemovedGame) -> tuple[bool, str, str]:
        at = moment(game.removed_at)
        return (
            at is None,
            at.isoformat() if at is not None else game.removed_at,
            json.dumps(_descriptive(game), ensure_ascii=False),
        )

    base, other = (first, second) if order(first) <= order(second) else (second, first)
    return replace(
        base,
        play=combine(base.play, other.play),
        completed_at=_later(base.completed_at, other.completed_at),
    )


# ── File entries ──


def valid_uid(value: object) -> str:
    """A well-formed per-game sync identity, or an empty string."""
    if not isinstance(value, str):
        return ""
    text = value.strip().lower()
    if len(text) != 32 or any(char not in "0123456789abcdef" for char in text):
        return ""
    return text


def _is_count(value: object) -> bool:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        # SQLite raises OverflowError past INTEGER's range at bind time.
        and 0 <= value <= SQLITE_INTEGER_MAX
    )


def parse_session(raw: object) -> Session | None:
    """A valid session of a file, else None."""
    if not isinstance(raw, Mapping):
        return None
    record = cast(Mapping[str, object], raw)
    version = record.get("version")
    started_at = record.get("started_at")
    ended_at = record.get("ended_at")
    duration = record.get("duration_seconds")
    if (
        not isinstance(version, str)
        or not isinstance(started_at, str)
        or not started_at.strip()
        or (ended_at is not None and not isinstance(ended_at, str))
        or not isinstance(duration, int)
        or not _is_count(duration)
    ):
        return None
    return Session(version, started_at, ended_at, duration)


def _parse_sessions(raw: object) -> tuple[Session, ...] | None:
    if not isinstance(raw, list):
        return None
    parsed = (parse_session(item) for item in cast(list[object], raw))
    return tuple(session for session in parsed if session is not None)


def play_from_state(state: Mapping[str, object]) -> PlayData:
    """The play data in the user state of a game record; bad values are left out."""
    playtime = state.get("playtime_seconds")
    last_played = state.get("last_played")
    version = state.get("last_played_version")
    return PlayData(
        playtime=playtime if isinstance(playtime, int) and _is_count(playtime) else 0,
        last_played=last_played if isinstance(last_played, str) else "",
        last_played_version=version if isinstance(version, str) else "",
        sessions=_parse_sessions(state.get("play_sessions")),
    )


_TEXT_FIELDS = (
    "title",
    "developer",
    "engine",
    "tags",
    "f95_url",
    "lc_url",
    "last_played",
    "last_played_version",
    "play_status",
    "completed_at",
    "date_added",
    "removed_at",
)


def parse_removed(raw: object) -> RemovedGame | None:
    """A kept history of a file, or None when it has no valid identity or a
    value of the wrong type."""
    if not isinstance(raw, Mapping):
        return None
    record = cast(Mapping[str, object], raw)
    uid = valid_uid(record.get("uid"))
    # A missing key reads as empty; a wrong type makes the entry unusable.
    texts = {field: record.get(field, "") for field in _TEXT_FIELDS}
    playtime = record.get("playtime_seconds", 0)
    links = record.get("links", [])
    sessions = record.get("play_sessions", [])
    if (
        not uid
        or not all(isinstance(value, str) for value in texts.values())
        or not isinstance(playtime, int)
        or not _is_count(playtime)
        or not isinstance(links, list)
        or not isinstance(sessions, list)
    ):
        return None
    values = cast(dict[str, str], texts)
    return RemovedGame(
        uid=uid,
        title=values["title"].strip(),
        developer=values["developer"].strip(),
        engine=values["engine"].strip(),
        tags=values["tags"],
        f95_url=normalize_thread_url(values["f95_url"]),
        lc_url=lewdcorner.normalize_thread_url(values["lc_url"]),
        links=_link_rows(coerce_store_links(cast(object, links))),
        play=PlayData(
            playtime,
            values["last_played"],
            values["last_played_version"],
            _parse_sessions(cast(object, sessions)),
        ),
        play_status=values["play_status"].strip(),
        completed_at=values["completed_at"],
        date_added=values["date_added"],
        removed_at=values["removed_at"],
    )


def parse_file(backup: Mapping[str, object]) -> FileHistory:
    """The usable entries of a file. A forgotten identity has no history."""
    raw = backup.get(BACKUP_KEY)
    empty: Mapping[str, object] = {}
    section = cast(Mapping[str, object], raw) if isinstance(raw, Mapping) else empty
    forgotten: dict[str, str] = {}
    entries = section.get("forgotten")
    for item in cast(list[object], entries) if isinstance(entries, list) else []:
        if isinstance(item, Mapping):
            record = cast(Mapping[str, object], item)
            uid, at = valid_uid(record.get("uid")), record.get("at", "")
            if uid and isinstance(at, str):
                forgotten[uid] = _earlier(forgotten.get(uid, ""), at)
    removed: dict[str, RemovedGame] = {}
    entries = section.get("removed_games")
    for item in cast(list[object], entries) if isinstance(entries, list) else []:
        game = parse_removed(item)
        if game is not None and game.uid not in forgotten:
            known = removed.get(game.uid)
            removed[game.uid] = combine_removed(known, game) if known else game
    return FileHistory(removed, forgotten)


def _earlier(first: str, second: str) -> str:
    if moment(first) is None or moment(second) is None:
        return _later(first, second)
    return first if _later(first, second) == second else second


def _link_rows(links: Iterable[StoreLink]) -> tuple[tuple[str, str, str], ...]:
    return tuple((link["source"], link["id"], link["url"]) for link in links)


def _links_payload(game: RemovedGame) -> list[dict[str, str]]:
    return [
        {"source": source, "id": identity, "url": url}
        for source, identity, url in game.links
    ]


def _removed_payload(game: RemovedGame) -> dict[str, object]:
    return {
        "uid": game.uid,
        "title": game.title,
        "developer": game.developer,
        "engine": game.engine,
        "tags": game.tags,
        "f95_url": game.f95_url,
        "lc_url": game.lc_url,
        "links": _links_payload(game),
        "playtime_seconds": game.play.playtime,
        "last_played": _zoned(game.play.last_played),
        "last_played_version": game.play.last_played_version,
        "play_status": game.play_status,
        "completed_at": _zoned(game.completed_at),
        "date_added": _zoned(game.date_added),
        "removed_at": _zoned(game.removed_at),
        "play_sessions": [
            {
                "version": session.version,
                "started_at": _zoned(session.started_at),
                "ended_at": with_local_offset(session.ended_at),
                "duration_seconds": session.duration,
            }
            for session in game.play.sessions or ()
        ],
    }


def file_payload(cursor: sqlite3.Cursor) -> dict[str, object]:
    """The `play_history` section of a backup or sync file."""
    removed, forgotten = load_removed(cursor), load_forgotten(cursor)
    return {
        "removed_games": [_removed_payload(game) for game in removed.values()],
        "forgotten": [{"uid": uid, "at": at} for uid, at in sorted(forgotten.items())],
    }


# ── Database ──


def stats_enabled(cursor: sqlite3.Cursor) -> bool:
    """The Stats setting: on unless it was switched off."""
    row = cast(
        tuple[object] | None,
        cursor.execute(
            "SELECT value FROM settings WHERE key = ?", (STATS_SETTING,)
        ).fetchone(),
    )
    return enabled_value(row[0] if row else None)


def enabled_value(value: object) -> bool:
    return _text(value).strip().lower() not in ("false", "0", "off", "no")


def _session_rows(
    cursor: sqlite3.Cursor, table: str, owner: str, value: object
) -> list[tuple[int, Session]]:
    rows = cast(
        list[tuple[int, object, object, object, object]],
        cursor.execute(
            f"SELECT id, version, started_at, ended_at, duration_seconds FROM {table} "
            + f"WHERE {owner} = ? ORDER BY started_at, id",
            (value,),
        ).fetchall(),
    )
    return [
        (
            row_id,
            Session(
                _text(version),
                _text(started),
                None if ended is None else _text(ended),
                int(_text(duration) or 0),
            ),
        )
        for row_id, version, started, ended, duration in rows
    ]


_REMOVED_COLUMNS = (
    "uid",
    "title",
    "developer",
    "engine",
    "tags",
    "f95_url",
    "lc_url",
    "links",
    "playtime_seconds",
    "last_played",
    "last_played_version",
    "play_status",
    "completed_at",
    "date_added",
    "removed_at",
)


def _parsed_links(raw: object) -> tuple[tuple[str, str, str], ...]:
    try:
        value = cast(object, json.loads(_text(raw) or "[]"))
    except ValueError:
        return ()
    return _link_rows(coerce_store_links(value))


def load_removed(
    cursor: sqlite3.Cursor, uid: str | None = None, *, with_sessions: bool = True
) -> dict[str, RemovedGame]:
    """The kept histories by identity, the oldest removal first."""
    where, values = ("WHERE uid = ? ", (uid,)) if uid is not None else ("", ())
    rows = cast(
        list[tuple[object, ...]],
        cursor.execute(
            f"SELECT {', '.join(_REMOVED_COLUMNS)} FROM removed_games "
            + where
            + "ORDER BY removed_at, uid",
            values,
        ).fetchall(),
    )
    found: dict[str, RemovedGame] = {}
    for row in rows:
        record = dict(zip(_REMOVED_COLUMNS, row, strict=True))
        key = _text(record["uid"])
        sessions = (
            _session_rows(cursor, "removed_play_sessions", "uid", key)
            if with_sessions
            else []
        )
        found[key] = RemovedGame(
            uid=key,
            title=_text(record["title"]),
            developer=_text(record["developer"]),
            engine=_text(record["engine"]),
            tags=_text(record["tags"]),
            f95_url=_text(record["f95_url"]),
            lc_url=_text(record["lc_url"]),
            links=_parsed_links(record["links"]),
            play=PlayData(
                int(_text(record["playtime_seconds"]) or 0),
                _text(record["last_played"]),
                _text(record["last_played_version"]),
                tuple(session for _, session in sessions),
            ),
            play_status=_text(record["play_status"]),
            completed_at=_text(record["completed_at"]),
            date_added=_text(record["date_added"]),
            removed_at=_text(record["removed_at"]),
        )
    return found


def load_forgotten(cursor: sqlite3.Cursor) -> dict[str, str]:
    rows = cast(
        list[tuple[object, object]],
        cursor.execute("SELECT uid, at FROM forgotten_games").fetchall(),
    )
    return {_text(uid): _text(at) for uid, at in rows}


def _is_forgotten(cursor: sqlite3.Cursor, uid: str) -> bool:
    row = cast(
        object,
        cursor.execute(
            "SELECT 1 FROM forgotten_games WHERE uid = ?", (uid,)
        ).fetchone(),
    )
    return row is not None


def _drop_removed(cursor: sqlite3.Cursor, uid: str) -> None:
    _ = cursor.execute("DELETE FROM removed_play_sessions WHERE uid = ?", (uid,))
    _ = cursor.execute("DELETE FROM removed_games WHERE uid = ?", (uid,))


def _keep(cursor: sqlite3.Cursor, game: RemovedGame) -> None:
    """Store a history, combined with the one that is kept already."""
    known = load_removed(cursor, game.uid).get(game.uid)
    if known is not None:
        game = combine_removed(known, game)
        if same_removed(known, game):
            return
        _drop_removed(cursor, game.uid)
    _ = cursor.execute(
        f"INSERT INTO removed_games ({', '.join(_REMOVED_COLUMNS)}) "
        + f"VALUES ({', '.join('?' for _ in _REMOVED_COLUMNS)})",
        (
            game.uid,
            game.title,
            game.developer,
            game.engine,
            game.tags,
            game.f95_url,
            game.lc_url,
            json.dumps(_links_payload(game), ensure_ascii=False),
            game.play.playtime,
            _zoned(game.play.last_played),
            game.play.last_played_version,
            game.play_status,
            _zoned(game.completed_at),
            _zoned(game.date_added),
            _zoned(game.removed_at),
        ),
    )
    _ = cursor.executemany(
        "INSERT INTO removed_play_sessions (uid, version, started_at, ended_at, duration_seconds) VALUES (?, ?, ?, ?, ?)",
        [
            (
                game.uid,
                session.version,
                _zoned(session.started_at),
                with_local_offset(session.ended_at),
                session.duration,
            )
            for session in game.play.sessions or ()
        ],
    )


def _forget(cursor: sqlite3.Cursor, uid: str, at: str = "") -> None:
    """Delete a kept history and remember only its random identity."""
    _drop_removed(cursor, uid)
    stored = cast(
        tuple[object] | None,
        cursor.execute(
            "SELECT at FROM forgotten_games WHERE uid = ?", (uid,)
        ).fetchone(),
    )
    when = at or local_now_iso()
    if stored is None:
        _ = cursor.execute(
            "INSERT INTO forgotten_games (uid, at) VALUES (?, ?)", (uid, when)
        )
    elif (first := _earlier(_text(stored[0]), when)) != _text(stored[0]):
        _ = cursor.execute(
            "UPDATE forgotten_games SET at = ? WHERE uid = ?", (first, uid)
        )


def _was_played(play: PlayData, play_status: str, completed_at: str) -> bool:
    return bool(
        play.playtime
        or play.sessions
        or completed_at
        or play_status == COMPLETED_PLAY_STATUS
    )


def load_play(cursor: sqlite3.Cursor, game_id: int) -> PlayData | None:
    """The play history of a library game, or None for an unknown game."""
    row = cast(
        tuple[object, object, object] | None,
        cursor.execute(
            "SELECT playtime_seconds, last_played, last_played_version FROM games WHERE id = ?",
            (game_id,),
        ).fetchone(),
    )
    if row is None:
        return None
    return PlayData(
        int(_text(row[0]) or 0),
        _text(row[1]),
        _text(row[2]),
        tuple(
            session
            for _, session in _session_rows(cursor, "play_sessions", "game_id", game_id)
        ),
    )


def combine_into_game(
    cursor: sqlite3.Cursor, game_id: int, copy: PlayData, *, prefer_copy: bool = False
) -> None:
    """Add a copy's play history to a library game.

    Session rows keep their ID, so a running game goes on writing to its open
    session. Nothing is written when the copy adds nothing.
    """
    local = load_play(cursor, game_id)
    if local is None:
        return
    combined = combine(copy, local) if prefer_copy else combine(local, copy)
    if same_play(local, combined):
        return
    wanted = _by_start(combined.sessions or ())
    rows = _session_rows(cursor, "play_sessions", "game_id", game_id)
    # Of two rows with one start, keep the open one: a game may write to it.
    rows.sort(key=lambda row: (row[1].ended_at is not None, row[0]))
    for row_id, session in rows:
        target = wanted.pop(_time_key(session.started_at), None)
        if target is None:
            _ = cursor.execute("DELETE FROM play_sessions WHERE id = ?", (row_id,))
        elif (session.version, session.duration, _time_key(session.ended_at)) != (
            target.version,
            target.duration,
            _time_key(target.ended_at),
        ):
            _ = cursor.execute(
                "UPDATE play_sessions SET version = ?, ended_at = ?, duration_seconds = ? WHERE id = ?",
                (
                    target.version,
                    with_local_offset(target.ended_at),
                    target.duration,
                    row_id,
                ),
            )
    _ = cursor.executemany(
        "INSERT INTO play_sessions (game_id, version, started_at, ended_at, duration_seconds) VALUES (?, ?, ?, ?, ?)",
        [
            (
                game_id,
                session.version,
                _zoned(session.started_at),
                with_local_offset(session.ended_at),
                session.duration,
            )
            for session in wanted.values()
        ],
    )
    last_played = (
        local.last_played
        if _time_key(local.last_played) == _time_key(combined.last_played)
        else _zoned(combined.last_played)
    )
    _ = cursor.execute(
        "UPDATE games SET playtime_seconds = ?, last_played = ?, last_played_version = ? WHERE id = ?",
        (
            combined.playtime,
            last_played or None,
            combined.last_played_version,
            game_id,
        ),
    )


# ── Remove, give back, forget ──


def keep_removed(cursor: sqlite3.Cursor, game: RemovedGame) -> None:
    """Keep the history of a game that is not in the library.

    Only a game that was played or completed has one. While Stats is off,
    only its identity is remembered: without that, another computer would
    keep its copy and send it back.
    """
    if not _was_played(game.play, game.play_status, game.completed_at):
        return
    if not stats_enabled(cursor):
        _forget(cursor, game.uid)
    elif not _is_forgotten(cursor, game.uid):
        _keep(cursor, game)


def retire(cursor: sqlite3.Cursor, game_id: int) -> None:
    """Keep a game's play history right before its row is deleted."""
    play = load_play(cursor, game_id)
    if play is None:
        return
    row = cast(
        tuple[object, ...],
        cursor.execute(
            "SELECT sync_uid, title, developer, engine, tags, f95_url, lc_url, play_status, completed_at, date_added FROM games WHERE id = ?",
            (game_id,),
        ).fetchone(),
    )
    uid, title, developer, engine, tags, f95_url, lc_url, status, done, added = (
        _text(value) for value in row
    )
    links = tuple(
        cast(
            list[tuple[str, str, str]],
            cursor.execute(
                "SELECT source, external_id, url FROM game_links WHERE game_id = ? ORDER BY id",
                (game_id,),
            ).fetchall(),
        )
    )
    # Every row gets an identity from a trigger; a broken one is replaced.
    uid = valid_uid(uid) or secrets.token_hex(16)
    # A mark of a game that is in the library is out of date.
    _ = cursor.execute("DELETE FROM forgotten_games WHERE uid = ?", (uid,))
    keep_removed(
        cursor,
        RemovedGame(
            uid=uid,
            title=title,
            developer=developer,
            engine=engine,
            tags=tags,
            f95_url=f95_url,
            lc_url=lc_url,
            links=links,
            play=play,
            play_status=status,
            completed_at=done,
            date_added=added,
            removed_at=local_now_iso(),
        ),
    )


def identity_uid(game: RemovedGame) -> str:
    """The identity for a record of a very old file, equal on every computer."""
    f95, lc = thread_match_key(game.f95_url), lewdcorner.extract_thread_id(game.lc_url)
    if f95:
        name = f"f95:{f95}"
    elif lc:
        name = f"lc:{lc}"
    elif game.links:
        source, identity, _ = min(game.links)
        name = f"link:{source}:{identity}"
    else:
        name = "title:" + "|".join(_title_key(game.title, game.developer))
    return hashlib.sha256(name.encode()).hexdigest()[:32]


def _title_key(title: object, developer: object) -> tuple[str, str]:
    return (
        " ".join(_text(title).lower().split()),
        " ".join(_text(developer).lower().split()),
    )


@dataclass(frozen=True, slots=True)
class _LibraryGame:
    game_id: int
    uid: str
    title_key: tuple[str, str]
    f95_url: str
    lc_url: str
    links: frozenset[tuple[str, str]]


def _library_games(
    cursor: sqlite3.Cursor, game_ids: Sequence[int] | None
) -> list[_LibraryGame]:
    links: dict[int, set[tuple[str, str]]] = {}
    rows: list[tuple[object, ...]] = []
    link_rows: list[tuple[int, str, str]] = []
    columns = "id, sync_uid, title, developer, f95_url, lc_url"  # i18n-ignore: saved values and SQL
    if game_ids is None:
        rows = cast(
            list[tuple[object, ...]],
            cursor.execute(f"SELECT {columns} FROM games").fetchall(),
        )
        link_rows = cast(
            list[tuple[int, str, str]],
            cursor.execute(
                "SELECT game_id, source, external_id FROM game_links"
            ).fetchall(),
        )
    else:
        for game_id in game_ids:
            rows += cast(
                list[tuple[object, ...]],
                cursor.execute(
                    f"SELECT {columns} FROM games WHERE id = ?", (game_id,)
                ).fetchall(),
            )
            link_rows += cast(
                list[tuple[int, str, str]],
                cursor.execute(
                    "SELECT game_id, source, external_id FROM game_links WHERE game_id = ?",
                    (game_id,),
                ).fetchall(),
            )
    for owner, source, identity in link_rows:
        links.setdefault(owner, set()).add((source, identity))
    return [
        _LibraryGame(
            game_id=int(_text(row[0])),
            uid=_text(row[1]),
            title_key=_title_key(row[2], row[3]),
            f95_url=_text(row[4]),
            lc_url=_text(row[5]),
            links=frozenset(links.get(int(_text(row[0])), ())),
        )
        for row in rows
    ]


def _matches(
    histories: Iterable[RemovedGame], games: Sequence[_LibraryGame]
) -> list[tuple[RemovedGame, _LibraryGame]]:
    """Every history and library game that name the same game exactly."""
    index: dict[tuple[str, ...], list[_LibraryGame]] = {}
    for game in games:
        keys: list[tuple[str, ...]] = [("uid", game.uid)]
        if f95 := thread_match_key(game.f95_url):
            keys.append(("f95", f95))
        if lc := lewdcorner.extract_thread_id(game.lc_url):
            keys.append(("lc", lc))
        keys += [("link", *link) for link in game.links]
        if not (game.f95_url.strip() or game.lc_url.strip() or game.links):
            keys.append(("title", *game.title_key))
        for key in keys:
            index.setdefault(key, []).append(game)
    pairs: list[tuple[RemovedGame, _LibraryGame]] = []
    for history in histories:
        same_uid = index.get(("uid", history.uid), [])
        if same_uid:
            pairs += [(history, game) for game in same_uid[:1]]
            continue
        found: dict[int, _LibraryGame] = {}
        if f95 := thread_match_key(history.f95_url):
            found.update((game.game_id, game) for game in index.get(("f95", f95), ()))
        if lc := lewdcorner.extract_thread_id(history.lc_url):
            found.update((game.game_id, game) for game in index.get(("lc", lc), ()))
        for source, identity, _ in history.links:
            if source in MATCHABLE_SOURCES:
                found.update(
                    (game.game_id, game)
                    for game in index.get(("link", source, identity), ())
                    # A store link cannot name two threads of one site.
                    if link_match_allowed(
                        {"f95_url": game.f95_url, "lc_url": game.lc_url},
                        history.f95_url,
                        history.lc_url,
                    )
                )
        if not (history.f95_url or history.lc_url or history.links) and history.title:
            title_key = _title_key(history.title, history.developer)
            found.update(
                (game.game_id, game) for game in index.get(("title", *title_key), ())
            )
        pairs += [(history, game) for game in found.values()]
    return pairs


def give_back(
    cursor: sqlite3.Cursor, game_ids: Sequence[int] | None = None
) -> set[int]:
    """Move kept histories into the library games they belong to.

    `game_ids` are the games that are new or got a thread or link; None means
    all. Nothing happens unless exactly one history and one game match.
    Returns the games that got a history.
    """
    if cursor.execute("SELECT 1 FROM removed_games LIMIT 1").fetchone() is None:
        return set()
    histories = list(load_removed(cursor, with_sessions=False).values())
    pairs = _matches(histories, _library_games(cursor, game_ids))
    if not pairs:
        return set()
    if game_ids is not None:
        # Another library game can match the same history.
        pairs = _matches(histories, _library_games(cursor, None))
    given: set[int] = set()
    # The same identity is certain, so it never waits for another candidate.
    certain = {game.game_id for history, game in pairs if history.uid == game.uid}
    for history, game in pairs:
        if game_ids is not None and game.game_id not in game_ids:
            continue
        if history.uid != game.uid and (
            game.game_id in certain
            or sum(1 for other, _ in pairs if other.uid == history.uid) > 1
            or sum(1 for _, other in pairs if other.game_id == game.game_id) > 1
        ):
            continue
        _give(cursor, history.uid, game)
        given.add(game.game_id)
    return given


def _give(cursor: sqlite3.Cursor, uid: str, game: _LibraryGame) -> None:
    history = load_removed(cursor, uid)[uid]
    before = cast(
        tuple[object, object],
        cursor.execute(
            "SELECT last_played_version, completed_at FROM games WHERE id = ?",
            (game.game_id,),
        ).fetchone(),
    )
    combine_into_game(cursor, game.game_id, history.play)
    version, completed_at = _text(before[0]), _text(before[1])
    if version:
        _ = cursor.execute(
            "UPDATE games SET last_played_version = ? WHERE id = ? AND last_played_version IS NOT ?",
            (version, game.game_id, version),
        )
    if not completed_at and history.completed_at:
        _ = cursor.execute(
            "UPDATE games SET completed_at = ? WHERE id = ?",
            (history.completed_at, game.game_id),
        )
    if uid == game.uid:
        _drop_removed(cursor, uid)
    else:
        # The mark stops a computer that cannot match the two from sending
        # the history back at every sync.
        _forget(cursor, uid)


def forget(cursor: sqlite3.Cursor, uid: str) -> bool:
    """Delete one kept history for good; False when there is none."""
    if uid not in load_removed(cursor, uid, with_sessions=False):
        return False
    _forget(cursor, uid)
    return True


def forget_all(cursor: sqlite3.Cursor) -> int:
    """Delete every kept history for good; returns how many there were."""
    uids = list(load_removed(cursor, with_sessions=False))
    for uid in uids:
        _forget(cursor, uid)
    return len(uids)


# ── Files ──


def _library_uids(cursor: sqlite3.Cursor) -> set[str]:
    rows = cast(
        list[tuple[object]], cursor.execute("SELECT sync_uid FROM games").fetchall()
    )
    return {_text(row[0]) for row in rows}


def apply_file(cursor: sqlite3.Cursor, history: FileHistory) -> None:
    """Combine a file's kept histories and forgotten identities with ours.

    A forgotten identity wins over every history; the mark of a game that is
    in the library is dropped.
    """
    living = _library_uids(cursor)
    for uid in sorted(living & load_forgotten(cursor).keys()):
        _ = cursor.execute("DELETE FROM forgotten_games WHERE uid = ?", (uid,))
    for uid, at in history.forgotten.items():
        if uid not in living:
            _forget(cursor, uid, at)
    for uid, game in history.removed.items():
        if not _is_forgotten(cursor, uid):
            _keep(cursor, game)


def replace_removed(cursor: sqlite3.Cursor, history: FileHistory) -> None:
    """Put the kept histories of a restored library copy in place of ours."""
    current = load_removed(cursor)
    for uid, game in current.items():
        copy = history.removed.get(uid)
        if copy is None or not same_removed(game, copy):
            _drop_removed(cursor, uid)
    # Its forgotten identities stay out: ours are newer.
    apply_file(cursor, FileHistory(history.removed, {}))


def file_lacks(
    cursor: sqlite3.Cursor,
    history: FileHistory,
    games: Iterable[tuple[int, PlayData]],
) -> bool:
    """True when the file does not hold all play history of this library.

    `games` pairs library games with their copy in the file. The sync must
    then upload; combining the same data again changes nothing, so the
    exchange ends there.
    """
    for game_id, copy in games:
        local = load_play(cursor, game_id)
        if local is not None and not same_play(local, copy):
            # A copy without a session list differs only by what we add.
            if copy.sessions is not None or local.sessions:
                return True
            if not same_play(replace(local, sessions=None), copy):
                return True
    if load_forgotten(cursor).keys() - history.forgotten.keys():
        return True
    removed = load_removed(cursor)
    return removed.keys() != history.removed.keys() or any(
        not same_removed(game, history.removed[uid]) for uid, game in removed.items()
    )

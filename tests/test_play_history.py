# SPDX-License-Identifier: GPL-3.0-or-later
"""Play history of removed games, and how two copies combine."""

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import datetime

import pytest

from core import database, play_history
from core.api import Api
from core.extension_server import ExtensionRequestHandler
from core.library_backup import (
    apply_library_backup,
    build_library_backup,
    inspect_library_backup,
    load_library_backup,
    write_library_backup,
)
from core.play_history import PlayData, RemovedGame, Session

F95 = "https://f95zone.to/threads/game.100/"
LC = "https://lewdcorner.com/threads/200/"
STEAM = {"url": "https://store.steampowered.com/app/440"}


@pytest.fixture(autouse=True)
def fresh_database(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "library.db"))
    database.init_db()


def at(hour: int, day: int = 1, offset: str = "+00:00") -> str:
    return f"2026-05-{day:02d}T{hour:02d}:00:00.000001{offset}"


def session(hour: int, duration: int = 600, day: int = 1, version: str = "1.0"):
    return Session(version, at(hour, day), at(hour + 1, day), duration)


def play(*sessions: Session, rest: int = 0) -> PlayData:
    total = sum(item.duration for item in sessions) + rest
    return PlayData(
        total, sessions[-1].ended_at or "" if sessions else "", "1.0", sessions
    )


def rows(table: str) -> int:
    with closing(database.get_connection()) as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def kept() -> dict[str, RemovedGame]:
    with closing(database.get_connection()) as conn:
        return play_history.load_removed(conn.cursor())


def forgotten() -> set[str]:
    with closing(database.get_connection()) as conn:
        return set(play_history.load_forgotten(conn.cursor()))


def write(sql: str, *values: object) -> None:
    with closing(database.get_connection()) as conn, conn:
        conn.execute(sql, values)


def played(title: str = "Game", sessions: int = 2, **fields: object) -> int:
    """A library game with `sessions` sessions of 10 minutes and 1 hour more."""
    links = fields.pop("user_links", ())
    game_id = database.add_game(title, "", user_links=links, **fields)
    for hour in range(sessions):
        write(
            "INSERT INTO play_sessions (game_id, version, started_at, ended_at, duration_seconds) VALUES (?, '1.0', ?, ?, 600)",
            game_id,
            at(hour),
            at(hour + 1),
        )
    write(
        "UPDATE games SET playtime_seconds = ?, last_played = ?, last_played_version = '1.0' WHERE id = ?",
        600 * sessions + 3600,
        at(sessions),
        game_id,
    )
    return game_id


def game(game_id: int) -> dict[str, object]:
    found = database.get_game(game_id)
    assert found is not None
    return found


def uid_of(game_id: int) -> str:
    return str(game(game_id)["sync_uid"])


# ── Storage (1.1, 1.2) ──

TABLES = ("removed_games", "removed_play_sessions", "forgotten_games")


def schema() -> list[tuple[object, ...]]:
    with closing(database.get_connection()) as conn:
        return conn.execute(
            "SELECT type, name, sql FROM sqlite_master ORDER BY type, name"
        ).fetchall()


def migrate_again() -> None:
    write("PRAGMA user_version = 0")
    database.init_db()


def test_new_and_upgraded_databases_have_the_tables_and_a_second_start_is_equal():
    new = schema()
    names = {str(name) for _kind, name, _sql in new}
    assert set(TABLES) <= names
    for table in TABLES:
        assert {f"sync_{table}_{a}" for a in ("insert", "update", "delete")} <= names
    # A database of an older wLib has none of them.
    for table in reversed(TABLES):
        write(f"DROP TABLE {table}")
    write("DROP TRIGGER sync_games_update")
    write("ALTER TABLE games DROP COLUMN completed_at")
    migrate_again()
    assert {str(name) for _kind, name, _sql in schema()} == names
    assert "completed_at" in game(played())
    before = schema()
    migrate_again()
    assert schema() == before


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO removed_games (uid) VALUES ('b')",
        "UPDATE removed_games SET title = 'x'",
        "DELETE FROM removed_games",
        "INSERT INTO removed_play_sessions (uid, started_at) VALUES ('a', 'y')",
        "UPDATE removed_play_sessions SET duration_seconds = 5",
        "DELETE FROM removed_play_sessions",
        "INSERT INTO forgotten_games (uid) VALUES ('b')",
        "UPDATE forgotten_games SET at = 'x'",
        "DELETE FROM forgotten_games",
        "UPDATE games SET completed_at = 'x'",
    ],
)
def test_each_write_counts_as_a_local_change(statement):
    database.add_game("Game", "")
    write("INSERT INTO removed_games (uid) VALUES ('a')")
    write("INSERT INTO removed_play_sessions (uid, started_at) VALUES ('a', 'x')")
    write("INSERT INTO forgotten_games (uid) VALUES ('a')")
    old = "2000-01-01T00:00:00.000Z"
    database.update_setting("sync_local_modified_at", old)
    write(statement)
    assert str(database.get_setting("sync_local_modified_at")) > old


def test_old_session_times_get_their_offset_once_without_a_local_change():
    game_id = database.add_game("Game", "")
    naive = "2025-01-02T03:04:05.678901"
    zoned = "2025-01-02T03:04:05.678901-07:00"
    sql = "INSERT INTO play_sessions (game_id, started_at, ended_at) VALUES (?, ?, ?)"
    write(sql, game_id, naive, naive)
    write(sql, game_id, zoned, None)
    write(sql, game_id, "not a time", "2025-01-02T03:04:05Z")
    old = "2000-01-01T00:00:00.000Z"
    database.update_setting("sync_local_modified_at", old)

    def times() -> list[tuple[object, ...]]:
        with closing(database.get_connection()) as conn:
            return conn.execute(
                "SELECT started_at, ended_at FROM play_sessions ORDER BY id"
            ).fetchall()

    migrate_again()
    local = datetime.fromisoformat(naive).astimezone().isoformat()
    expected = [
        (local, local),
        (zoned, None),
        ("not a time", "2025-01-02T03:04:05Z"),
    ]
    assert times() == expected
    migrate_again()
    assert times() == expected
    assert database.get_setting("sync_local_modified_at") == old
    # The trigger is back afterwards.
    write("UPDATE play_sessions SET duration_seconds = 1")
    assert str(database.get_setting("sync_local_modified_at")) > old


# ── Combining (1.3) ──


def settles(first: PlayData, second: PlayData) -> PlayData:
    """Combine in both orders and once more; the result must not change."""
    combined = play_history.combine(first, second)
    assert play_history.same_play(combined, play_history.combine(second, first))
    for copy in (first, second, combined):
        assert play_history.same_play(combined, play_history.combine(combined, copy))
        assert play_history.same_play(combined, play_history.combine(copy, combined))
    return combined


def test_combining_keeps_every_session_of_both_sides():
    shared = [session(hour) for hour in (1, 2, 3)]
    combined = settles(play(*shared, session(5), session(6)), play(*shared, session(8)))
    assert combined.sessions is not None and len(combined.sessions) == 6
    assert combined.playtime == 6 * 600


def test_playtime_is_the_sessions_plus_the_larger_rest():
    hour = 3600
    both = session(1, 2 * hour)
    combined = settles(
        play(both, session(5, hour), rest=8 * hour),
        play(both, session(9, 2 * hour), rest=8 * hour),
    )
    assert combined.playtime == 13 * hour


def test_open_session_takes_the_known_end_and_the_longer_duration():
    opened = Session("", at(1), None, 600)
    closed = Session("1.0", at(1), at(2), 2700)
    combined = settles(play(opened), play(closed))
    assert combined.sessions == (closed,)
    assert combined.playtime == 2700


def test_equal_moments_with_other_offsets_are_one_session():
    here = Session("1.0", at(12), at(13), 600)
    there = Session("1.0", at(14, offset="+02:00"), at(15, offset="+02:00"), 600)
    first = PlayData(600, at(13), "1.0", (here,))
    second = PlayData(600, at(15, offset="+02:00"), "1.0", (there,))
    assert play_history.same_play(first, second)
    combined = settles(first, second)
    assert combined.sessions is not None and len(combined.sessions) == 1
    # One microsecond apart is another session.
    other = replace(here, started_at="2026-05-01T12:00:00.000002+00:00")
    assert len(settles(first, play(other)).sessions or ()) == 2


def test_unreadable_start_times_compare_as_text():
    odd = Session("1.0", "long ago", None, 60)
    combined = settles(play(odd), play(odd, session(1)))
    assert combined.sessions is not None and len(combined.sessions) == 2


def test_playtime_without_sessions_on_one_or_both_sides():
    assert settles(PlayData(500), PlayData(900)).playtime == 900
    assert settles(PlayData(500), play(session(1, 600))).playtime == 1100
    assert settles(PlayData(500), play(session(1, 600), rest=700)).playtime == 1300


def test_a_copy_without_a_session_list_only_raises_the_total():
    local = play(session(1, 600), rest=100)
    old = PlayData(5000, sessions=None)
    combined = settles(local, old)
    assert combined.sessions == local.sessions and combined.playtime == 5000
    assert settles(local, replace(old, playtime=10)).playtime == 700
    assert settles(old, replace(old, playtime=10)).sessions is None


def test_two_rows_with_one_start_keep_the_total():
    double = PlayData(1200, at(2), "1.0", (session(1), session(1)))
    combined = settles(double, double)
    assert len(combined.sessions or ()) == 1 and combined.playtime == 1200


def test_the_open_row_of_two_with_one_start_stays():
    # A running game goes on writing to it.
    game_id = played(sessions=0)
    for ended_at in (at(2), None):
        write(
            "INSERT INTO play_sessions (game_id, version, started_at, ended_at, duration_seconds) VALUES (?, '1.0', ?, ?, 600)",
            game_id,
            at(1),
            ended_at,
        )
    with closing(database.get_connection()) as conn, conn:
        ids = [row[0] for row in conn.execute("SELECT id FROM play_sessions")]
        play_history.combine_into_game(conn.cursor(), game_id, play(session(5)))
        left = conn.execute("SELECT id, started_at FROM play_sessions ORDER BY id")
        assert [tuple(row) for row in left][0] == (max(ids), at(1))


@pytest.mark.parametrize("prefer_copy", [False, True])
def test_the_preferred_side_names_the_version_of_a_shared_session(prefer_copy):
    game_id = played(sessions=1)
    copy = play(session(0, version="2.0"), session(5, version="2.0"))
    with closing(database.get_connection()) as conn, conn:
        cursor = conn.cursor()
        play_history.combine_into_game(cursor, game_id, copy, prefer_copy=prefer_copy)
        after = play_history.load_play(cursor, game_id)
    assert after is not None
    versions = [item.version for item in after.sessions or ()]
    assert versions == ["2.0" if prefer_copy else "1.0", "2.0"]


def test_last_played_is_the_later_one_with_its_version():
    early = PlayData(last_played=at(1), last_played_version="1.0")
    late = PlayData(last_played=at(2), last_played_version="2.0")
    combined = settles(early, late)
    assert (combined.last_played, combined.last_played_version) == (at(2), "2.0")
    # Played for less than five minutes: that side has no version yet.
    combined = settles(early, replace(late, last_played_version=""))
    assert (combined.last_played, combined.last_played_version) == (at(2), "1.0")
    assert settles(early, PlayData()).last_played == at(1)


def test_combining_two_kept_histories_describes_the_earlier_removal():
    uid = "a" * 32
    first = RemovedGame(
        uid, "First", play=play(session(1)), completed_at=at(1), removed_at=at(1, 2)
    )
    second = RemovedGame(
        uid, "Second", play=play(session(3)), completed_at=at(5), removed_at=at(1, 3)
    )
    for combined in (
        play_history.combine_removed(first, second),
        play_history.combine_removed(second, first),
    ):
        assert (combined.title, combined.removed_at) == ("First", at(1, 2))
        assert combined.completed_at == at(5)
        assert len(combined.play.sessions or ()) == 2
        assert play_history.same_removed(
            combined, play_history.combine_removed(combined, second)
        )


def entry(uid: str = "a" * 32, **changes: object) -> dict[str, object]:
    record: dict[str, object] = {
        "uid": uid,
        "title": "Gone",
        "f95_url": F95,
        "links": [STEAM],
        "playtime_seconds": 700,
        "removed_at": at(9),
        "play_sessions": [
            {
                "version": "1.0",
                "started_at": at(1),
                "ended_at": None,
                "duration_seconds": 600,
            }
        ],
    }
    return {**record, **changes}


def test_file_entries_are_checked_one_by_one():
    good = play_history.parse_removed(entry())
    assert good is not None and good.play.playtime == 700 and good.developer == ""
    for bad in (
        entry("nope"),
        entry(title=5),
        entry(completed_at=None),
        entry(playtime_seconds=-1),
        entry(playtime_seconds=True),
        entry(playtime_seconds=2**70),
        entry(links={}),
        entry(play_sessions="x"),
        "text",
        None,
    ):
        assert play_history.parse_removed(bad) is None
    sessions = [*entry()["play_sessions"], {"started_at": 5}, None]
    one_bad = play_history.parse_removed(entry(play_sessions=sessions))
    assert one_bad is not None and len(one_bad.play.sessions or ()) == 1


def test_two_entries_of_one_game_in_a_file_are_combined():
    uid, gone = "a" * 32, "b" * 32
    other = {**entry()["play_sessions"][0], "started_at": at(3)}
    parsed = play_history.parse_file(
        {
            "play_history": {
                "removed_games": [
                    entry(uid),
                    entry(uid, title="Later", removed_at=at(10), play_sessions=[other]),
                ],
                "forgotten": [{"uid": gone, "at": at(9)}, {"uid": gone, "at": at(5)}],
            }
        }
    )
    (history,) = parsed.removed.values()
    assert (history.title, len(history.play.sessions or ())) == ("Gone", 2)
    assert parsed.forgotten == {gone: at(5)}


def test_the_identity_of_an_old_record_depends_on_what_names_the_game():
    steam = ("steam", "440", STEAM["url"])
    records = [
        RemovedGame("", "Game", f95_url=F95),
        RemovedGame("", "Game", lc_url=LC),
        RemovedGame("", "Game", links=(steam,)),
        RemovedGame("", "Game"),
        RemovedGame("", "Other"),
        RemovedGame("", "Game", developer="Dev"),
    ]
    found = [play_history.identity_uid(record) for record in records]
    assert len(set(found)) == len(records)
    assert all(play_history.valid_uid(uid) for uid in found)
    # Every computer finds the same one, whatever title the game has there.
    renamed = RemovedGame("", "New title", f95_url=F95 + "page-2", links=(steam,))
    assert play_history.identity_uid(renamed) == found[0]
    assert play_history.identity_uid(RemovedGame("", " GAME ")) == found[3]


@pytest.mark.parametrize(
    "section", [None, [], "x", {}, {"removed_games": 5, "forgotten": {"a": 1}}]
)
def test_a_broken_section_is_empty(section):
    parsed = play_history.parse_file({"play_history": section})
    assert parsed == play_history.FileHistory({}, {})


# ── Remove (2.2) ──


def test_removing_a_played_game_keeps_its_history_and_nothing_else():
    game_id = played(
        "Gone", 12, f95_url=F95, developer="Dev", engine="RPGM", tags="a, b"
    )
    database.replace_game_links(game_id, "user", [STEAM])
    database.update_game(
        game_id, {"play_status": "Completed", "progress": "my note", "rating": "9"}
    )
    before, uid = game(game_id), uid_of(game_id)
    database.delete_game(game_id)
    assert rows("games") == rows("play_sessions") == rows("forgotten_games") == 0
    history = kept()[uid]
    assert (history.title, history.developer, history.engine, history.tags) == (
        "Gone",
        "Dev",
        "RPGM",
        "a, b",
    )
    assert history.f95_url == before["f95_url"]
    assert [link[:2] for link in history.links] == [("steam", "440")]
    assert history.play.playtime == before["playtime_seconds"]
    assert len(history.play.sessions or ()) == 12
    assert history.play_status == "Completed"
    assert history.completed_at == before["completed_at"] != ""
    assert history.date_added == before["date_added"]
    assert play_history.moment(history.removed_at) is not None
    with closing(database.get_connection()) as conn:
        dump = "\n".join(conn.iterdump())
    assert "my note" not in dump


def test_removing_a_completed_game_without_playtime_keeps_it():
    game_id = database.add_game("Done", "")
    database.update_game(game_id, {"play_status": "Completed"})
    database.delete_game(game_id)
    (history,) = kept().values()
    assert history.completed_at and history.play.sessions == ()
    # Completed before the date existed.
    game_id = database.add_game("Old", "")
    write("UPDATE games SET play_status = 'Completed' WHERE id = ?", game_id)
    database.delete_game(game_id)
    assert {item.title for item in kept().values()} == {"Done", "Old"}


def test_removing_a_game_that_was_never_played_keeps_nothing():
    database.delete_game(database.add_game("Wish", "", ownership="wishlist"))
    database.delete_game(999)
    assert [rows(table) for table in TABLES] == [0, 0, 0]


def test_removing_with_stats_off_keeps_only_the_identity():
    game_id = played()
    uid = uid_of(game_id)
    database.update_setting("stats_enabled", "false")
    database.delete_game(game_id)
    assert not kept() and forgotten() == {uid}
    with closing(database.get_connection()) as conn:
        assert play_history.stats_enabled(conn.cursor()) is False


def test_removing_a_game_with_an_old_forgotten_mark_keeps_its_history():
    game_id = played()
    uid = uid_of(game_id)
    write("INSERT INTO forgotten_games (uid) VALUES (?)", uid)
    database.delete_game(game_id)
    assert set(kept()) == {uid} and not forgotten()


def test_a_failed_removal_leaves_the_game_and_no_history():
    game_id = played()
    write(
        "CREATE TRIGGER fail BEFORE DELETE ON games BEGIN SELECT RAISE(ABORT, 'no'); END"
    )
    with pytest.raises(sqlite3.Error):
        database.delete_game(game_id)
    assert game(game_id)["title"] == "Game" and rows("play_sessions") == 2
    assert not kept() and not forgotten()


# ── Give back (2.3) ──


def assert_given(game_id: int, sessions: int = 2) -> None:
    assert not kept()
    assert len(database.get_play_sessions(game_id)) == sessions
    assert game(game_id)["playtime_seconds"] == 600 * sessions + 3600


def test_the_same_thread_added_again_gets_its_history_back():
    game_id = played(f95_url=F95)
    database.update_game(game_id, {"play_status": "Completed"})
    before, uid = game(game_id), uid_of(game_id)
    database.delete_game(game_id)
    again = database.add_game(
        "New title", "", f95_url="https://f95zone.to/threads/other-slug.100/page-2"
    )
    assert_given(again)
    after = game(again)
    for field in ("completed_at", "last_played", "last_played_version"):
        assert after[field] == before[field]
    assert after["play_status"] == database.DEFAULT_PLAY_STATUS
    assert after["title"] == "New title"
    # A computer that cannot match the two must not send it back.
    assert forgotten() == {uid} and uid_of(again) != uid


def test_lc_thread_store_link_and_wishlist_add_match():
    database.delete_game(played(lc_url=LC))
    assert_given(database.add_game("Game", "", lc_url=LC))
    database.delete_game(database.get_all_games()[0]["id"])

    database.delete_game(played("Linked", user_links=[STEAM]))
    assert_given_link = database.add_game("Other name", "", user_links=[STEAM])
    assert len(database.get_play_sessions(assert_given_link)) == 2

    database.delete_game(played("Wish", 3, f95_url=F95))
    with closing(database.get_connection()) as conn, conn:
        wish = database.insert_wishlist_game(conn.cursor(), title="W", f95_url=F95)
    assert len(database.get_play_sessions(wish)) == 3


def test_a_thread_or_link_set_later_gives_the_history_back():
    database.delete_game(played(f95_url=F95))
    game_id = database.add_game("Game", "")
    assert rows("play_sessions") == 0
    applied = database.update_game(game_id, {"f95_url": F95})
    assert_given(game_id)
    assert applied["playtime_seconds"] == 4800

    database.delete_game(played("Linked", user_links=[STEAM]))
    other = database.add_game("Other", "", f95_url="https://f95zone.to/threads/300/")
    database.add_game_links(other, [STEAM])
    assert_given(other)


def test_attaching_an_lc_thread_gives_the_history_back():
    database.delete_game(played(lc_url=LC))
    game_id = database.add_game("Game", "", f95_url=F95)
    assert database.attach_lc_thread(game_id, LC, F95)
    assert_given(game_id)


def test_another_thread_or_a_title_alone_does_not_match():
    database.delete_game(played(f95_url=F95))
    database.add_game("Game", "", f95_url="https://f95zone.to/threads/game.200/")
    database.add_game("Game", "")
    assert len(kept()) == 1 and rows("play_sessions") == 0


def test_a_store_link_does_not_join_two_threads_of_one_site():
    database.delete_game(played(f95_url=F95, user_links=[STEAM]))
    database.add_game(
        "Game", "", f95_url="https://f95zone.to/threads/200/", user_links=[STEAM]
    )
    assert len(kept()) == 1


def test_a_manual_game_matches_by_title_and_developer():
    database.delete_game(played("My  Game", developer="Dev"))
    database.add_game("My Game", "", developer="Somebody")
    assert len(kept()) == 1
    assert_given(database.add_game("my game", "", developer="DEV"))


def test_two_candidates_change_nothing():
    for game_id in [played(title, user_links=[STEAM]) for title in ("One", "Two")]:
        database.delete_game(game_id)
    game_id = database.add_game("Three", "", user_links=[STEAM])
    assert len(kept()) == 2 and not database.get_play_sessions(game_id)

    # Two library games for one history.
    for uid in kept():
        assert database.forget_removed_game(uid)
    database.delete_game(played("Four", user_links=[{"url": "https://vndb.org/v7"}]))
    link = [{"url": "https://vndb.org/v7"}]
    with closing(database.get_connection()) as conn, conn:
        ids = [
            conn.execute(
                "INSERT INTO games (title, exe_path) VALUES (?, '')", (title,)
            ).lastrowid
            for title in ("Five", "Six")
        ]
        for game_id in ids:
            database.replace_game_links(
                game_id, "user", link, connection=conn, give_back=False
            )
        assert play_history.give_back(conn.cursor(), [ids[0]]) == set()
        assert play_history.give_back(conn.cursor()) == set()
    assert len(kept()) == 1


def test_giving_back_reads_once_when_nothing_is_kept():
    game_id = database.add_game("Game", "", f95_url=F95)
    statements: list[str] = []
    with closing(database.get_connection()) as conn:
        conn.set_trace_callback(statements.append)
        assert play_history.give_back(conn.cursor(), [game_id]) == set()
    assert len(statements) == 1


def test_giving_back_combines_with_a_game_that_was_played():
    database.delete_game(played(f95_url=F95))
    game_id = database.add_game("Game", "")
    running = database.start_play_session(game_id, "2.0")
    database.record_play_tick(game_id, running, 400, False)
    write("UPDATE games SET completed_at = 'mine' WHERE id = ?", game_id)
    database.update_game(game_id, {"f95_url": F95})
    database.record_play_tick(game_id, running, 100, True)
    after = game(game_id)
    assert after["playtime_seconds"] == 4800 + 500
    assert after["last_played_version"] == "2.0"
    assert after["completed_at"] == "mine"
    assert len(database.get_play_sessions(game_id)) == 3


def test_giving_back_later_play_leaves_the_last_played_version():
    database.delete_game(played(f95_url=F95, sessions=5))
    game_id = played("Another", sessions=1)
    write("UPDATE games SET last_played_version = '0.9' WHERE id = ?", game_id)
    database.update_game(game_id, {"f95_url": F95})
    after = game(game_id)
    assert after["last_played"] == at(5)
    assert after["last_played_version"] == "0.9"


# ── Forget (2.4) ──


@pytest.mark.parametrize(
    ("known", "again", "expected"),
    [
        (at(5), at(9), at(5)),
        (at(9), at(5), at(5)),
        # 09:00 at +05:00 is 04:00 UTC.
        (at(5), at(9, offset="+05:00"), at(9, offset="+05:00")),
        ("", at(5), at(5)),
        (at(5), "", at(5)),
    ],
)
def test_a_game_forgotten_twice_keeps_the_earlier_time(known, again, expected):
    uid = "a" * 32
    with closing(database.get_connection()) as conn, conn:
        cursor = conn.cursor()
        for time in (known, again):
            mark = play_history.FileHistory(removed={}, forgotten={uid: time})
            play_history.apply_file(cursor, mark)
        assert play_history.load_forgotten(cursor) == {uid: expected}


def test_forgetting_leaves_only_the_random_identity():
    ids = [played("One", f95_url=F95), played("Two", lc_url=LC), played("Three")]
    uids = [uid_of(game_id) for game_id in ids]
    for game_id in ids:
        database.delete_game(game_id)
    assert database.forget_removed_game(uids[0]) is True
    assert database.forget_removed_game(uids[0]) is False
    assert database.forget_removed_game("unknown") is False
    assert set(kept()) == set(uids[1:]) and forgotten() == {uids[0]}
    assert rows("removed_play_sessions") == 4
    assert database.forget_removed_games() == 2
    assert database.forget_removed_games() == 0
    assert not kept() and rows("removed_play_sessions") == 0
    assert forgotten() == set(uids)


def test_a_forgotten_game_starts_empty_and_is_kept_again():
    database.delete_game(played(f95_url=F95))
    database.forget_removed_games()
    game_id = database.add_game("Game", "", f95_url=F95)
    assert game(game_id)["playtime_seconds"] == 0 and rows("play_sessions") == 0
    running = database.start_play_session(game_id, "1.0")
    database.record_play_tick(game_id, running, 60, True)
    database.delete_game(game_id)
    (history,) = kept().values()
    assert history.play.playtime == 60


# ── Out of the library (2.5) ──


def test_removed_games_appear_nowhere():
    stays = database.add_game("Stays", "/g", f95_url="https://f95zone.to/threads/1/")
    gone = played("Gone")
    write("UPDATE games SET exe_path = '/x', f95_url = ? WHERE id = ?", F95, gone)
    assert [item["title"] for item in database.get_recent_games(5)] == ["Gone"]
    api = Api()
    assert api.delete_game(gone)["success"] is True
    assert len(kept()) == 1
    assert [item["id"] for item in api.get_games()] == [stays]
    assert database.get_game_count() == 1 and database.get_all_game_ids() == {stays}
    assert database.get_recent_games(5) == []
    assert database.find_game_by_f95_url(F95) is None
    assert database.get_library_thread_keys() == {("f95", "1")}
    # The update check and the duplicate search start from this list.
    assert [item["title"] for item in database.get_all_games()] == ["Stays"]
    handler = ExtensionRequestHandler.__new__(ExtensionRequestHandler)
    assert handler._build_check_payload(F95) == {"exists": False}


# ── Completion date (3.1, 3.2) ──


def test_completing_a_game_records_the_date(monkeypatch):
    now = "2027-05-03T10:00:00+02:00"
    monkeypatch.setattr(database, "local_now_iso", lambda: now)
    game_id = database.add_game("Game", "", version="")
    assert game(game_id)["completed_at"] == ""
    applied = database.update_game(game_id, {"play_status": "Completed"})
    assert applied["completed_at"] == game(game_id)["completed_at"] == now

    now = "2028-01-01T10:00:00+02:00"
    database.update_game(game_id, {"play_status": "Completed", "rating": "5"})
    assert game(game_id)["completed_at"].startswith("2027")
    database.update_game(game_id, {"play_status": "Archived"})
    assert game(game_id)["completed_at"].startswith("2027")
    database.update_game(game_id, {"play_status": "Completed"})
    assert game(game_id)["completed_at"] == now


def test_games_completed_before_the_upgrade_have_no_date():
    game_id = database.add_game("Game", "")
    write("UPDATE games SET play_status = 'Completed' WHERE id = ?", game_id)
    migrate_again()
    assert game(game_id)["completed_at"] == ""
    # An empty finished version that was empty before clears nothing.
    database.update_game(game_id, {"completed_at": at(1)})
    database.update_game(game_id, {"finished_version": ""})
    assert game(game_id)["completed_at"] == at(1)


def test_emptying_the_finished_version_clears_the_date():
    game_id = database.add_game("Game", "", version="0.5")
    database.update_game(game_id, {"play_status": "Completed"})
    database.update_game(game_id, {"play_status": "Playing"})
    assert game(game_id)["completed_at"]
    database.update_game(game_id, {"finished_version": "0.4"})
    assert game(game_id)["completed_at"]
    database.update_game(game_id, {"finished_version": ""})
    assert game(game_id)["completed_at"] == ""


@pytest.mark.parametrize("date", ["", at(4)])
def test_undo_of_a_status_change_restores_the_date(date):
    api = Api()
    game_id = database.add_game("Game", "", version="1")
    database.update_game(game_id, {"finished_version": "0.5", "completed_at": date})
    assert api.update_game(game_id, {"play_status": "Completed"})["success"]
    assert game(game_id)["completed_at"] not in ("", date)
    undo = {
        "play_status": "Not Started",
        "finished_version": "0.5",
        "completed_at": date,
    }
    assert api.update_game(game_id, undo)["success"]
    assert game(game_id)["completed_at"] == date
    refused = api.update_game(game_id, {"completed_at": "yesterday"})
    assert refused["success"] is False


# ── Setting (2.1) ──


def test_stats_setting_is_on_unless_switched_off():
    api = Api()
    assert api.get_settings()["stats_enabled"] is True
    for value in ("false", "0"):
        refused = api.save_settings({"stats_enabled": value})
        assert refused["success"] is False and refused["field"] == "stats_enabled"
    assert api.save_settings({"stats_enabled": False})["success"] is True
    assert database.get_setting("stats_enabled") == "false"
    assert api.get_settings()["stats_enabled"] is False
    database.update_setting("stats_enabled", "")
    assert api.get_settings()["stats_enabled"] is True
    assert "stats_enabled" in database.GENERAL_SETTINGS_KEYS


# ── Backup files (4.1 to 4.3) ──


def use_database(monkeypatch, path) -> None:
    monkeypatch.setattr(database, "DB_PATH", str(path))
    database.init_db()


def library_with_histories() -> set[str]:
    ids = [played("One", 3, f95_url=F95, tags="a, b"), played("Two", lc_url=LC)]
    lost = played("Lost")
    uids = {uid_of(game_id) for game_id in ids}
    for game_id in (*ids, lost):
        database.delete_game(game_id)
    for uid in kept().keys() - uids:
        database.forget_removed_game(uid)
    done = database.add_game("Done", "")
    database.update_game(done, {"play_status": "Completed"})
    return uids


def test_export_holds_the_histories_only_with_user_state():
    uids = library_with_histories()
    backup = build_library_backup({"sections": ["user_state"]})
    section = backup["play_history"]
    assert {item["uid"] for item in section["removed_games"]} == uids
    one = next(item for item in section["removed_games"] if item["title"] == "One")
    assert one["tags"] == "a, b" and len(one["play_sessions"]) == 3
    assert [item["uid"] for item in section["forgotten"]] == sorted(forgotten())
    assert backup["games"][0]["user_state"]["completed_at"]
    json.dumps(backup)

    without = build_library_backup({"sections": ["settings_general"]})
    assert "play_history" not in without
    assert "completed_at" not in json.dumps(without)


@pytest.mark.parametrize("passphrase", [None, "secret"])
def test_restore_on_a_new_computer(tmp_path, monkeypatch, passphrase):
    uids = library_with_histories()
    histories, marks = kept(), forgotten()
    path = tmp_path / "export.json"
    write_library_backup(str(path), passphrase=passphrase)
    use_database(monkeypatch, tmp_path / "new.db")
    assert inspect_library_backup(str(path), passphrase)["counts"]["removed_games"] == 2
    apply_library_backup(load_library_backup(str(path), passphrase))
    assert set(kept()) == uids and forgotten() == marks
    for uid, history in kept().items():
        assert play_history.same_removed(history, histories[uid])
    assert game(1)["completed_at"]


def test_import_adds_histories_and_forgets_the_forgotten_ones():
    mine = played("Mine")
    dropped = played("Dropped")
    mine_uid, dropped_uid = uid_of(mine), uid_of(dropped)
    database.delete_game(mine)
    database.delete_game(dropped)
    backup = build_library_backup()
    backup["play_history"] = {
        "removed_games": [entry("b" * 32), entry("bad"), entry("c" * 32, lc_url="")],
        "forgotten": [{"uid": dropped_uid, "at": at(1)}, {"uid": 5}, "x"],
    }
    apply_library_backup(backup)
    assert set(kept()) == {mine_uid, "b" * 32, "c" * 32}
    assert forgotten() == {dropped_uid}

    # A file of an older wLib changes neither.
    del backup["play_history"]
    apply_library_backup(backup)
    assert set(kept()) == {mine_uid, "b" * 32, "c" * 32}
    assert forgotten() == {dropped_uid}


def test_import_does_not_bring_a_forgotten_history_back():
    game_id = played()
    uid = uid_of(game_id)
    database.delete_game(game_id)
    backup = build_library_backup()
    database.forget_removed_game(uid)
    apply_library_backup(backup)
    assert not kept() and forgotten() == {uid}


def test_an_imported_history_goes_to_its_library_game():
    game_id = database.add_game("Game", "", f95_url=F95)
    backup = build_library_backup()
    backup["play_history"] = {"removed_games": [entry()], "forgotten": []}
    apply_library_backup(backup)
    assert not kept() and game(game_id)["playtime_seconds"] == 700


def test_an_imported_game_gets_its_kept_history_back():
    game_id = played(f95_url=F95)
    backup = build_library_backup()
    database.delete_game(game_id)
    backup["games"][0]["uid"] = "d" * 32
    backup["games"][0]["user_state"] |= {
        "play_sessions": [],
        "playtime_seconds": 3600,
    }
    del backup["play_history"]
    apply_library_backup(backup)
    (again,) = database.get_all_games()
    assert_given(again["id"])


def test_a_manual_import_still_replaces_the_sessions_of_a_shared_game():
    game_id = played(sessions=4)
    backup = build_library_backup()
    state = backup["games"][0]["user_state"]
    state["play_sessions"] = state["play_sessions"][:1]
    state["playtime_seconds"] = 600
    apply_library_backup(backup)
    assert len(database.get_play_sessions(game_id)) == 1
    assert game(game_id)["playtime_seconds"] == 600


@pytest.mark.parametrize(
    ("value", "expected"),
    [("", ""), (None, ""), ("nonsense", at(1)), (at(5), at(5)), ("missing", at(1))],
)
def test_import_of_the_completion_date(value, expected):
    game_id = database.add_game("Game", "", f95_url=F95)
    database.update_game(game_id, {"completed_at": at(1)})
    backup = build_library_backup()
    state = backup["games"][0]["user_state"]
    if value == "missing":
        del state["completed_at"]
    else:
        state["completed_at"] = value
    apply_library_backup(backup)
    assert game(game_id)["completed_at"] == expected

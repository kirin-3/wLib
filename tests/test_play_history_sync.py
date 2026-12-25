# SPDX-License-Identifier: GPL-3.0-or-later
"""Two computers with their own data folders and one sync folder."""

import json
import os
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest

from core import database, play_history
from core.library_sync import SyncConflict, SyncError, SyncManager

F95 = "https://f95zone.to/threads/game.100/"
OLD = "https://f95zone.to/threads/old.300/"
STEAM = {"url": "https://store.steampowered.com/app/440"}


class Computer:
    def __init__(self, root: Path, name: str, folder: Path, monkeypatch) -> None:
        self.name = name
        self.path = root / name / "library.db"
        self.path.parent.mkdir()
        self.patch = monkeypatch
        self.use()
        database.init_db()
        self.manager = SyncManager()
        assert self.manager.set_folder(str(folder))["state"] == "idle"

    def use(self) -> "Computer":
        self.patch.setattr(database, "DB_PATH", str(self.path))
        return self

    def sync(self, choice: str | None = None) -> str:
        self.use()
        return str(self.manager.run(choice)["state"])

    def settle(self, choice: str = "use-remote") -> None:
        """Sync, answering the question when there is one."""
        if self.sync() == "needs_choice":
            assert self.sync(choice) == "idle"
        assert self.manager.status()["last_error"] == ""

    def add(self, title: str = "Game", **fields: object) -> int:
        self.use()
        game_id = database.add_game(title, "", **fields)
        assert game_id is not None
        return game_id

    def play(self, game_id: int, seconds: int, version: str = "1.0") -> int:
        self.use()
        session = database.start_play_session(game_id, version)
        database.record_play_tick(game_id, session, seconds, True)
        return session

    def game(self, title: str = "Game") -> dict[str, object]:
        self.use()
        return next(g for g in database.get_all_games() if g["title"] == title)

    def remove(self, title: str = "Game") -> None:
        database.delete_game(int(str(self.game(title)["id"])))

    def data(self) -> dict[str, object]:
        """All play data, in a form that is equal on equal computers."""
        self.use()
        with closing(database.get_connection()) as conn:
            cursor = conn.cursor()
            games = {}
            for game_id, uid in cursor.execute(
                "SELECT id, sync_uid FROM games"
            ).fetchall():
                play = play_history.load_play(cursor, game_id)
                assert play is not None
                games[uid] = play_history._play_key(play)
            return {
                "games": games,
                "removed": {
                    uid: play_history._removed_key(game)
                    for uid, game in play_history.load_removed(cursor).items()
                },
                "forgotten": set(play_history.load_forgotten(cursor)),
            }

    def durations(self, title: str = "Game") -> list[int]:
        game_id = int(str(self.game(title)["id"]))
        return sorted(
            int(str(row["duration_seconds"]))
            for row in database.get_play_sessions(game_id)
        )


@pytest.fixture
def pair(tmp_path, monkeypatch):
    folder = tmp_path / "shared"
    folder.mkdir()
    return (
        Computer(tmp_path, "a", folder, monkeypatch),
        Computer(tmp_path, "b", folder, monkeypatch),
        folder / "wlib-library.json",
    )


@pytest.fixture
def shared(pair):
    """Both computers have one game with a 600 s session."""
    a, b, path = pair
    a.play(a.add(f95_url=F95), 600)
    a.settle()
    b.settle()
    assert b.durations() == [600]
    return a, b, path


def file(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def assert_settled(a: Computer, b: Computer, path: Path) -> None:
    """After two more syncs each, both are equal and nothing is written."""
    for computer in (a, b, a, b):
        computer.settle()
    assert a.data() == b.data()
    before = os.stat(path).st_mtime_ns, path.read_bytes()
    for computer in (a, b):
        assert computer.sync() == "idle"
        assert not computer.manager.local_changed()
    assert (os.stat(path).st_mtime_ns, path.read_bytes()) == before


# ── Pull and the three answers ──


def test_a_plain_pull_brings_the_new_sessions_and_uploads_nothing(shared):
    a, b, path = shared
    a.play(a.game()["id"], 700)
    a.settle()
    b.settle()
    assert b.durations() == [600, 700]
    assert not b.manager.local_changed()
    assert_settled(a, b, path)


@pytest.mark.parametrize("choice", ["use-remote", "use-local", "merge-once"])
def test_every_answer_keeps_the_sessions_of_both(shared, choice):
    a, b, path = shared
    database.update_setting("stats_enabled", "true")
    a.play(a.game()["id"], 700)
    database.update_game(a.game()["id"], {"rating": "1"})
    b.play(b.game()["id"], 800)
    database.update_game(b.game()["id"], {"rating": "2", "progress": "mine"})
    a.settle()
    assert b.sync() == "needs_choice"
    b.use()
    before = database.get_game(b.game()["id"])
    assert b.sync(choice) == "idle"
    assert b.durations() == [600, 700, 800]
    after = b.game()
    assert after["playtime_seconds"] == 2100
    if choice == "use-local":
        # Everything else is the value of this machine.
        stored = database.get_game(after["id"])
        changed = {key for key, value in before.items() if stored[key] != value}
        assert changed == {"playtime_seconds"}
        assert after["rating"] == "2"
    else:
        assert after["rating"] == "1"
    # The file lacked our session, so the same run uploads it.
    assert len(file(path)["games"][0]["user_state"]["play_sessions"]) == 3
    assert not b.manager.local_changed()
    assert_settled(a, b, path)
    assert a.durations() == [600, 700, 800]


def test_playtime_without_sessions_is_not_added_twice(shared):
    a, b, path = shared
    for computer in (a, b):
        computer.use()
        with closing(database.get_connection()) as conn, conn:
            conn.execute("UPDATE games SET playtime_seconds = 8 * 3600 + 600")
    a.play(a.game()["id"], 3600)
    b.play(b.game()["id"], 7200)
    assert_settled(a, b, path)
    assert a.game()["playtime_seconds"] == 8 * 3600 + 600 + 3600 + 7200


@pytest.mark.parametrize("choice", ["use-remote", "use-local", "merge-once"])
def test_first_connection_keeps_the_sessions_of_both(pair, choice):
    a, b, path = pair
    a.play(a.add(f95_url=F95), 600)
    a.play(a.add("Only A", developer="Dev"), 100)
    a.settle()
    b.play(b.add(f95_url=F95), 700)
    assert b.sync() == "needs_choice"
    assert b.sync(choice) == "idle"
    assert b.durations() == [600, 700]
    if choice == "use-local":
        assert [game["title"] for game in database.get_all_games()] == ["Game"]
        (history,) = b.data()["removed"].values()
        assert history[1][0] == "Only A"
        assert file(path)["play_history"]["removed_games"][0]["title"] == "Only A"
    assert_settled(a, b, path)


def test_first_connection_to_a_file_without_games_keeps_its_histories(pair):
    a, b, path = pair
    a.play(a.add("Gone", f95_url=OLD), 600)
    a.settle()
    a.remove("Gone")
    a.settle()
    b.play(b.add(), 700)
    assert b.sync() == "idle"
    assert len(b.data()["removed"]) == 1 and len(file(path)["games"]) == 1
    assert_settled(a, b, path)


def test_use_this_machine_with_an_unplayed_or_very_old_record(shared):
    a, b, path = shared
    a.add("Wish", f95_url=OLD)
    a.settle()
    document = file(path)
    # A record of a very old wLib: no identity and no session list.
    document["games"].append(
        {
            "metadata": {"title": "Ancient", "developer": "Dev"},
            "user_state": {"playtime_seconds": 900, "play_status": "Playing"},
        }
    )
    del document["play_history"]
    document["sync"]["modified_at"] = "2099-01-01T00:00:00Z"
    path.write_text(json.dumps(document), encoding="utf-8")
    b.play(b.game()["id"], 700)
    assert b.sync() == "needs_choice"
    assert b.sync("use-local") == "idle"
    ((uid, history),) = b.data()["removed"].items()
    assert history[1][0] == "Ancient" and len(uid) == 32
    assert file(path)["play_history"]["removed_games"][0]["playtime_seconds"] == 900
    assert_settled(a, b, path)


def test_a_running_game_goes_on_with_its_open_session(shared):
    a, b, path = shared
    a.play(a.game()["id"], 700)
    a.settle()
    game_id = b.game()["id"]
    running = database.start_play_session(game_id, "1.0")
    database.record_play_tick(game_id, running, 60, False)
    b.settle()
    database.record_play_tick(game_id, running, 90, True)
    assert b.durations() == [150, 600, 700]
    assert b.game()["playtime_seconds"] == 1450
    assert_settled(a, b, path)
    assert a.durations() == [150, 600, 700]


def test_a_failed_upload_after_the_answer_does_not_ask_again(shared, monkeypatch):
    a, b, path = shared
    a.play(a.game()["id"], 700)
    a.settle()
    b.play(b.game()["id"], 800)
    assert b.sync() == "needs_choice"
    push = b.manager._push

    for error, state in (
        (SyncConflict(), "idle"),
        (SyncError("Full", "location_full"), "error"),
    ):
        monkeypatch.setattr(b.manager, "_push", Mock(side_effect=error))
        assert b.sync("use-remote" if state == "idle" else None) == state
        assert b.durations() == [600, 700, 800] and b.manager.local_changed()
    monkeypatch.setattr(b.manager, "_push", push)
    assert_settled(a, b, path)
    assert a.durations() == [600, 700, 800]


# ── Removals ──


def test_a_removal_leaves_the_same_history_on_both(shared):
    a, b, path = shared
    a.remove()
    a.settle()
    b.settle()  # 1 of 1 games would go, so wLib asks first.
    b.use()
    assert database.get_game_count() == 0
    assert a.data() == b.data() and len(b.data()["removed"]) == 1
    assert not b.manager.local_changed()
    assert_settled(a, b, path)


def test_a_removal_keeps_local_sessions_the_other_side_never_saw(shared):
    a, b, path = shared
    b.play(b.game()["id"], 700)
    a.remove()
    a.settle()
    b.settle()
    (history,) = b.data()["removed"].values()
    assert [item[3] for item in history[4][3]] == [600, 700]
    assert_settled(a, b, path)


def test_a_removal_with_stats_off_leaves_nothing_anywhere(shared):
    a, b, path = shared
    a.use()
    # The other computer learns of the setting in the same file.
    database.update_setting("stats_enabled", "false")
    a.remove()
    a.settle()
    b.settle()
    assert database.get_setting("stats_enabled") == "false"
    data = b.data()
    assert data["removed"] == data["games"] == {} and len(data["forgotten"]) == 1
    assert "Game" not in path.read_text(encoding="utf-8")
    assert_settled(a, b, path)


def test_forgetting_reaches_the_other_computer_for_good(shared):
    a, b, path = shared
    a.remove()
    assert_settled(a, b, path)
    (uid,) = b.data()["removed"]
    a.use()
    assert database.forget_removed_game(uid)
    # B still has the history and changes something else before it syncs.
    b.add("Other", f95_url=OLD)
    assert_settled(a, b, path)
    for computer in (a, b):
        data = computer.data()
        assert data["removed"] == {} and data["forgotten"] == {uid}


def test_a_game_added_again_on_one_side(shared):
    a, b, path = shared
    a.remove()
    assert_settled(a, b, path)
    b.play(b.add("Game", f95_url=F95), 50)
    assert b.durations() == [50, 600]
    assert_settled(a, b, path)
    assert a.durations() == [50, 600]
    assert a.data()["removed"] == {}


def test_a_game_added_again_on_both_sides(shared):
    a, b, path = shared
    a.remove()
    assert_settled(a, b, path)
    a.play(a.add("Game", f95_url=F95), 50)
    b.play(b.add("Game", f95_url=F95), 70)
    assert_settled(a, b, path)
    assert a.durations() == [50, 70, 600]
    assert a.game()["playtime_seconds"] == 720


def test_an_ambiguous_match_on_one_side_ends(shared):
    a, b, path = shared
    a.play(a.add("One", user_links=[STEAM]), 100)
    a.settle()
    b.settle()
    # B alone has a second history with the same store link.
    b.play(b.add("Two", user_links=[STEAM]), 200)
    b.remove("Two")
    a.remove("One")
    a.add("Again", user_links=[STEAM])
    assert a.durations("Again") == [100]
    assert_settled(a, b, path)
    assert a.data()["removed"] == {}
    assert sum(a.durations("Again")) == 300


def test_two_candidates_stay_kept_on_both_sides(shared):
    a, b, path = shared
    games = [a.add(title, user_links=[STEAM]) for title in ("One", "Two")]
    for game_id in games:
        a.play(game_id, 100)
    for title in ("One", "Two"):
        a.remove(title)
    a.settle()
    b.settle()
    b.add("Again", user_links=[STEAM])
    assert b.durations("Again") == []
    assert_settled(a, b, path)
    assert len(a.data()["removed"]) == 2


def test_an_older_file_keeps_the_histories_and_gets_them_again(shared):
    a, b, path = shared
    a.add("Other", f95_url=OLD)
    a.remove()
    assert_settled(a, b, path)
    document = file(path)
    del document["play_history"]
    for game in document["games"]:
        del game["user_state"]["completed_at"]
    document["settings"]["general"].pop("stats_enabled")
    document["sync"]["modified_at"] = "2099-01-01T00:00:00Z"
    path.write_text(json.dumps(document), encoding="utf-8")
    assert a.sync() == "idle"
    assert len(a.data()["removed"]) == 1
    assert len(file(path)["play_history"]["removed_games"]) == 1
    assert_settled(a, b, path)


def test_the_completion_date_and_its_undo_reach_the_other_computer(shared):
    a, b, path = shared
    database.update_game(a.game()["id"], {"play_status": "Completed"})
    done = a.game()["completed_at"]
    a.settle()
    b.settle()
    assert b.game()["completed_at"] == done != ""
    database.update_game(a.game()["id"], {"play_status": "Playing", "completed_at": ""})
    a.settle()
    b.settle()
    assert b.game()["completed_at"] == ""


# ── Restore ──


def test_a_restore_replaces_play_history_here(shared):
    a, b, path = shared
    b.remove()
    b.add("Stays", f95_url=OLD)
    b.settle()
    # Each pull saves a copy first: this one has the game with 1 session.
    a.settle()
    copy = a.manager.list_snapshots()["snapshots"][0]["name"]
    a.play(a.add("New"), 40)
    (uid,) = a.data()["removed"]
    assert database.forget_removed_game(uid)
    assert a.manager.restore_snapshot(copy)["success"] is True
    # The game that was forgotten comes back with the sessions of the copy.
    assert a.durations() == [600]
    data = a.data()
    assert data["removed"] == {} and data["forgotten"] == set()
    assert [game["title"] for game in database.get_all_games()] == ["Game"]


def test_a_restore_does_not_combine_sessions_or_revive_forgotten_ones(shared):
    a, b, path = shared
    for title in ("Kept", "Forgotten"):
        a.play(a.add(title), 100)
        a.remove(title)
    a.settle()
    b.settle()
    b.add("Wish")
    b.settle()
    a.settle()
    copy = a.manager.list_snapshots()["snapshots"][0]["name"]
    a.play(a.game()["id"], 700)
    a.play(a.add("Later"), 10)
    a.remove("Later")
    uids = {key[1][0]: uid for uid, key in a.data()["removed"].items()}
    assert database.forget_removed_game(uids["Forgotten"])
    assert a.manager.restore_snapshot(copy)["success"] is True
    assert a.durations() == [600]
    data = a.data()
    assert set(data["removed"]) == {uids["Kept"]}
    assert data["forgotten"] == {uids["Forgotten"]}

    # A copy from an older wLib leaves the kept histories alone.
    stored = a.path.parent / "sync" / "snapshots" / copy
    document = file(stored)
    del document["play_history"]
    stored.write_text(json.dumps(document), encoding="utf-8")
    assert a.manager.restore_snapshot(copy)["success"] is True
    assert set(a.data()["removed"]) == {uids["Kept"]}

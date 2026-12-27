# SPDX-License-Identifier: GPL-3.0-or-later
"""The first F95 check after an upgrade from a wLib that cut "0.6 Part 1" to "0.6"."""

from contextlib import closing

import pytest

from core import database
from core.lewdcorner_updates import store_f95_version
from core.versions import has_update

URL = "https://f95zone.to/threads/game.1/"
SINCE = "2026-12-20T00:00:00Z"
BEFORE = "2026-12-10T00:00:00Z"
FIRST_SEEN = "2026-12-01T00:00:00Z"


@pytest.fixture(autouse=True)
def _upgraded():
    database.init_db()
    database.update_setting(database.F95_FULL_VERSIONS_SINCE_SETTING, SINCE)


def _game(checked_at: str = BEFORE, **fields: object) -> int:
    game_id = database.add_game("Game", "/games/g.exe", URL, "0.6")
    assert game_id is not None
    stored = {
        "f95_latest_version": "0.6",
        "f95_latest_at": FIRST_SEEN,
        "latest_version": "0.6",
        "latest_site": "f95",
        **fields,
    }
    _ = database.update_game(game_id, stored)
    if checked_at:
        database.record_update_checks({game_id: "checked"}, at=checked_at)
    return game_id


def _check(
    game_id: int, version: str, entry: dict[str, object] | None = None
) -> dict[str, object]:
    stored = store_f95_version(game_id, URL, version, entry or {})
    assert stored is not None
    game = database.get_game(game_id)
    assert game is not None
    assert {key: stored[0][key] for key in ("version", "latest_version")} == {
        key: game[key] for key in ("version", "latest_version")
    }
    return game


def _shows_update(game: dict[str, object]) -> bool:
    return has_update(game["version"], game["latest_version"], game["skipped_version"])


@pytest.mark.parametrize("checked_at", [BEFORE, ""])
def test_an_up_to_date_game_stays_up_to_date(checked_at):
    game_id = _game(checked_at, finished_version="0.6", last_played_version="0.6")
    with closing(database.get_connection()) as conn, conn:
        conn.execute("UPDATE games SET last_played_version = '0.6'")
    game = _check(game_id, "0.6 Part 1")
    assert not _shows_update(game)
    assert game["latest_version"] == game["version"] == "0.6 Part 1"
    # No "new since you finished" or "unplayed update" either.
    assert game["finished_version"] == game["last_played_version"] == "0.6 Part 1"
    # The version is not newer than it was.
    assert game["f95_latest_at"] == FIRST_SEEN
    # From here on, the words count.
    database.record_update_checks({game_id: "checked"})
    assert _shows_update(_check(game_id, "0.6 Part 2"))


def test_a_pending_update_stays():
    pending = _check(_game(version="0.5"), "0.6 Part 1")
    assert pending["version"] == "0.5" and _shows_update(pending)


def test_a_skipped_update_stays_skipped():
    game_id = _game(version="0.5")
    _ = database.update_game(game_id, {"skipped_version": "0.6"})
    game = _check(game_id, "0.6 Part 1")
    assert game["skipped_version"] == "0.6 Part 1" and not _shows_update(game)


def test_an_install_of_an_older_wlib_stops_showing_its_own_version():
    game_id = _game(version="v0.6 Part 1")
    assert _shows_update(database.get_game(game_id) or {})
    game = _check(game_id, "0.6 Part 1")
    assert game["version"] == "v0.6 Part 1" and not _shows_update(game)


def test_a_release_after_the_last_check_is_an_update():
    # 1797552000 is 2026-12-18, between the last check and the upgrade.
    entry: dict[str, object] = {"version": "v0.6 Part 2", "ts": 1797552000}
    game = _check(_game(), "0.6 Part 2", entry)
    assert game["version"] == "0.6" and _shows_update(game)


def test_words_that_a_later_check_finds_are_an_update():
    game_id = _game()
    assert not _shows_update(_check(game_id, "0.6"))
    game = _check(game_id, "0.6 Part 2")
    assert game["version"] == "0.6" and _shows_update(game)


def test_a_new_source_does_not_hide_a_later_update():
    # The new source clears the check time, but this wLib has read the thread.
    game_id = _game()
    _ = _check(game_id, "0.6")
    database.record_update_checks({game_id: "checked"})
    _ = database.update_game(
        game_id, {"lc_url": "https://lewdcorner.com/threads/game.2/"}
    )
    game = database.get_game(game_id)
    assert game is not None and game["update_checked_at"] == ""
    game = _check(game_id, "0.6 Part 2")
    assert game["version"] == "0.6" and _shows_update(game)


@pytest.mark.parametrize("checked_at", ["2026-12-21T00:00:00Z", ""])
def test_the_first_f95_read_can_come_after_a_check_without_f95(checked_at):
    # The check read only the other sources, or a new source cleared its time.
    # 1795824000 is 2026-11-28, before the stored version was first seen.
    entry: dict[str, object] = {"version": "v0.6 Part 1", "ts": 1795824000}
    game = _check(_game(checked_at), "0.6 Part 1", entry)
    assert game["version"] == "0.6 Part 1" and not _shows_update(game)
    # 1797552000 is 2026-12-18.
    entry = {"version": "v0.6 Part 2", "ts": 1797552000}
    database.delete_game(int(str(game["id"])))
    game = _check(_game(checked_at), "0.6 Part 2", entry)
    assert game["version"] == "0.6" and _shows_update(game)


def test_another_thread_starts_again():
    game_id = _game()
    assert _check(game_id, "0.6 Part 1")["f95_full_version"] == "0.6 Part 1"
    _ = database.update_game(game_id, {"f95_url": "https://f95zone.to/threads/2/"})
    game = database.get_game(game_id)
    assert game is not None and game["f95_full_version"] is None


@pytest.mark.parametrize("version", ["0.7 Part 1", "0.7", "S2 v0.1 Public"])
def test_another_version_is_an_update(version):
    game = _check(_game(), version)
    assert game["version"] == "0.6" and _shows_update(game)


def test_the_installed_version_stays_while_another_source_decides():
    game_id = _game(
        lc_url="https://lewdcorner.com/threads/game.2/",
        lc_latest_version="0.6",
        lc_latest_at="2026-12-05T00:00:00Z",
        tracking_policy={"version": {"mode": "preferred", "sources": ["lc", "f95"]}},
    )
    game = _check(game_id, "0.6 Part 1")
    assert game["version"] == "0.6"


def test_the_part_with_the_installed_release_follows():
    game_id = _game()
    _ = database.add_game_part(
        game_id,
        label="Season 1",
        exe_path="/games/s1.exe",
        version="1.0",
        make_default=True,
        default_label="Main",
    )
    game = _check(game_id, "0.6 Part 1")
    assert game["version"] == "0.6 Part 1"
    targets = database.list_game_launch_targets(game_id)
    assert [target["version"] for target in targets] == ["0.6 Part 1"]


def test_the_upgrade_time_is_kept():
    database.init_db()
    assert database.get_setting(database.F95_FULL_VERSIONS_SINCE_SETTING) == SINCE

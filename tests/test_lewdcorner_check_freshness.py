# SPDX-License-Identifier: GPL-3.0-or-later
"""LC feed cursor and Completed flag freshness during update checks."""

import json

from core import database, extension_bridge, lewdcorner
from core.api import Api

A_URL = "https://lewdcorner.com/threads/1/"
B_URL = "https://lewdcorner.com/threads/2/"
MARK = 1794000000


class _InlineThread:
    def __init__(self, target, args=(), daemon=None):
        _ = daemon
        self._run = lambda: target(*args)

    def start(self):
        self._run()


def _item(thread_id, version, timestamp):
    return {"id": thread_id, "node_id": 6, "version": version, "timestamp": timestamp}


def _mock_feed(monkeypatch, feed, catalog=None):
    def fetch(url, *, site):
        assert site == "lc" and "/latest-updates/api?" in url
        body = json.dumps({"status": "ok", "result": {"items": feed, "hasMore": False}})
        return extension_bridge.BridgeResponse(200, url, body)

    monkeypatch.setattr(
        extension_bridge, "is_available", lambda *, site="f95": site == "lc"
    )
    monkeypatch.setattr(extension_bridge, "fetch", fetch)
    monkeypatch.setattr("core.game_lookup.lc_thread_entries", lambda ids: catalog or {})
    monkeypatch.setattr("threading.Thread", _InlineThread)


def test_selected_game_check_keeps_the_feed_cursor(monkeypatch):
    api = Api()
    a = database.add_game("A", "/a", lc_url=A_URL)
    b = database.add_game("B", "/b", lc_url=B_URL)
    assert a and b
    database.store_thread_update(
        b, "lc", B_URL, ("1.0", lewdcorner.timestamp_iso(MARK - 50))
    )
    database.update_setting("lc_feed_read_at", lewdcorner.timestamp_iso(MARK))
    _mock_feed(monkeypatch, [_item(1, "3.0", MARK + 200), _item(2, "2.0", MARK + 100)])

    assert api.check_all_updates([a])["success"]
    # B was not checked, so its feed item must stay unread.
    assert database.get_setting("lc_feed_read_at") == lewdcorner.timestamp_iso(MARK)
    assert database.get_game(b)["lc_latest_version"] == "1.0"

    assert api.check_all_updates()["success"]
    assert database.get_game(b)["lc_latest_version"] == "2.0"
    assert database.get_setting("lc_feed_read_at") == lewdcorner.timestamp_iso(
        MARK + 200
    )


def test_cancelled_check_keeps_the_feed_cursor(monkeypatch):
    api = Api()
    a = database.add_game("A", "/a", lc_url=A_URL)
    assert a
    database.update_setting("lc_feed_read_at", lewdcorner.timestamp_iso(MARK))
    _mock_feed(monkeypatch, [_item(1, "3.0", MARK + 200)])
    from core import lewdcorner_updates

    real_read = lewdcorner_updates.read_feed

    def read_then_cancel(cancelled):
        read = real_read(cancelled)
        api._update_cancelled = True
        return read

    monkeypatch.setattr(lewdcorner_updates, "read_feed", read_then_cancel)
    _ = api.check_all_updates()
    assert database.get_setting("lc_feed_read_at") == lewdcorner.timestamp_iso(MARK)


def test_stale_catalog_does_not_mark_the_game_completed(monkeypatch):
    api = Api()
    game_id = database.add_game("LC only", "", lc_url=A_URL)
    assert game_id
    # A live read stored 2.0 without Completed.
    database.store_thread_update(
        game_id,
        "lc",
        A_URL,
        ("2.0", lewdcorner.timestamp_iso(MARK)),
        keep_newer=True,
        lc_completed=False,
    )
    _mock_feed(
        monkeypatch,
        [],
        catalog={
            "1": {
                "version": "1.8",
                "ts": MARK - 1000,
                "tier": "Free",
                "thread_completed": True,
            }
        },
    )
    database.update_setting("lc_feed_read_at", lewdcorner.timestamp_iso(MARK + 10))

    assert api.check_all_updates()["success"]
    game = database.get_game(game_id)
    assert game["lc_latest_version"] == "2.0"
    assert not game["thread_completed"]
    assert not any(
        result.get("newly_finished") for result in api.get_update_status()["results"]
    )


def test_current_catalog_still_marks_the_game_completed(monkeypatch):
    api = Api()
    game_id = database.add_game("LC only", "", lc_url=A_URL)
    assert game_id
    database.store_thread_update(
        game_id,
        "lc",
        A_URL,
        ("2.0", lewdcorner.timestamp_iso(MARK)),
        keep_newer=True,
    )
    _mock_feed(
        monkeypatch,
        [],
        catalog={
            "1": {
                "version": "2.0",
                "ts": MARK,
                "tier": "Free",
                "thread_completed": True,
            }
        },
    )
    database.update_setting("lc_feed_read_at", lewdcorner.timestamp_iso(MARK + 10))

    assert api.check_all_updates()["success"]
    game = database.get_game(game_id)
    assert game["thread_completed"] and game["lc_thread_completed"]


CURSORS = ("lc_feed_read_at", "lc_feed_read_at_ai", "lc_feed_read_at_ai_plus")


def _mock_feeds(monkeypatch, games, ai, ai_plus=(), catalog=None):
    """Serve one page per category; an exception for `ai` is raised."""
    _mock_feed(monkeypatch, [], catalog)

    def answer(url, items, total):
        if isinstance(items, Exception):
            raise items
        result = {"items": list(items), "hasMore": False, "total": total}
        body = json.dumps({"status": "ok", "result": result})
        return extension_bridge.BridgeResponse(200, url, body)

    def fetch(url, *, site):
        assert site == "lc" and "&cat=Games&" in url
        return answer(url, games, 9291)

    def fetch_ai(url):
        if "&cat=AI&" in url:
            return answer(url, ai, 1306)
        assert "&cat=AI%2B&" in url
        return answer(url, ai_plus, len(ai_plus))

    monkeypatch.setattr(extension_bridge, "fetch", fetch)
    monkeypatch.setattr(extension_bridge, "fetch_lc_ai_feed", fetch_ai)
    monkeypatch.setattr(extension_bridge, "can_fetch_lc_ai_feed", lambda: True)


def _set_cursors():
    for key in CURSORS:
        database.update_setting(key, lewdcorner.timestamp_iso(MARK))


def _cursors():
    return [database.get_setting(key) for key in CURSORS]


def _ai_plus_item(thread_id, version, timestamp):
    return _item(thread_id, version, timestamp) | {"node_id": 213, "is_premium": True}


def test_feed_cursors_are_saved_only_by_a_library_wide_check(monkeypatch):
    api = Api()
    a = database.add_game("A", "/a", lc_url=A_URL)
    assert a and database.add_game("B", "/b", lc_url=B_URL)
    _set_cursors()
    unchanged = _cursors()
    _mock_feeds(
        monkeypatch,
        [_item(1, "3.0", MARK + 300)],
        [_item(2, "2.0", MARK + 200)],
        [_ai_plus_item(3, "1.0", MARK + 100)],
    )
    assert api.check_all_updates([a])["success"]
    assert _cursors() == unchanged

    assert api.check_all_updates()["success"]
    assert _cursors() == [
        lewdcorner.timestamp_iso(MARK + age) for age in (300, 200, 100)
    ]


def test_cancelled_check_keeps_all_feed_cursors(monkeypatch):
    from core import lewdcorner_updates

    api = Api()
    assert database.add_game("A", "/a", lc_url=A_URL)
    _set_cursors()
    unchanged = _cursors()
    _mock_feeds(
        monkeypatch, [_item(1, "3.0", MARK + 300)], [_item(2, "2.0", MARK + 200)]
    )
    real_read = lewdcorner_updates.read_feed

    def read_then_cancel(cancelled):
        read = real_read(cancelled)
        assert len(read.cursors) == 2
        api._update_cancelled = True
        return read

    monkeypatch.setattr(lewdcorner_updates, "read_feed", read_then_cancel)
    _ = api.check_all_updates()
    assert _cursors() == unchanged


def test_failed_ai_feed_keeps_only_its_own_cursor(monkeypatch):
    api = Api()
    assert database.add_game("A", "/a", lc_url=A_URL)
    _set_cursors()
    old = lewdcorner.timestamp_iso(MARK)
    failure = extension_bridge.BridgeFailed("extension did not answer in time")
    _mock_feeds(monkeypatch, [_item(1, "3.0", MARK + 300)], failure)
    assert api.check_all_updates()["success"]
    assert _cursors() == [lewdcorner.timestamp_iso(MARK + 300), old, old]

    # The next check still sees what the failed read missed.
    b = database.add_game("B", "/b", lc_url=B_URL)
    assert b
    _mock_feeds(monkeypatch, [], [_item(2, "2.0", MARK + 200)])
    assert api.check_all_updates()["success"]
    assert database.get_game(b)["lc_latest_version"] == "2.0"
    assert _cursors()[1] == lewdcorner.timestamp_iso(MARK + 200)


def test_muted_ai_game_gets_its_feed_item(monkeypatch):
    api = Api()
    assert database.add_game("A", "/a", lc_url=A_URL)
    muted = database.add_game("Muted AI", "/b", lc_url=B_URL)
    assert muted
    database.store_thread_update(
        muted, "lc", B_URL, ("1.0", lewdcorner.timestamp_iso(MARK - 50))
    )
    assert database.update_game(muted, {"play_status": "Archived"})
    _set_cursors()
    _mock_feeds(
        monkeypatch, [_item(1, "3.0", MARK + 300)], [_item(2, "2.0", MARK + 200)]
    )
    assert api.check_all_updates()["success"]
    assert api.get_update_status()["total"] == 1
    assert database.get_game(muted)["lc_latest_version"] == "2.0"
    assert _cursors()[1] == lewdcorner.timestamp_iso(MARK + 200)


AI_CATALOG = {"2": {"version": "0.4", "ts": MARK - 1000, "tier": "Free"}}


def test_ai_feed_version_wins_over_the_older_catalog(monkeypatch):
    api = Api()
    game_id = database.add_game("AI game", "/b", lc_url=B_URL)
    assert game_id
    _mock_feeds(monkeypatch, [], [_item(2, "0.5", MARK)], catalog=AI_CATALOG)
    assert api.check_all_updates()["success"]
    assert database.get_game(game_id)["lc_latest_version"] == "0.5"


def test_failed_ai_feed_uses_the_catalog_without_an_error(monkeypatch):
    api = Api()
    game_id = database.add_game("AI game", "/b", lc_url=B_URL)
    assert game_id
    failure = extension_bridge.BridgeFailed("extension did not answer in time")
    _mock_feeds(monkeypatch, [_item(1, "3.0", MARK)], failure, catalog=AI_CATALOG)
    assert api.check_all_updates()["success"]
    assert database.get_game(game_id)["lc_latest_version"] == "0.4"
    status = api.get_update_status()
    results = status["results"]
    assert [(r["id"], r["error"], r["error_code"]) for r in results] == [
        (game_id, "", "")
    ]
    assert not results[0].get("note")
    assert not status.get("source_failures")

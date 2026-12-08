# SPDX-License-Identifier: GPL-3.0-or-later
from email.message import Message
from io import BytesIO
import os
import time
from unittest.mock import MagicMock

import pytest

from core import extension_server as server_module


def _handler(path):
    handler = server_module.ExtensionRequestHandler.__new__(
        server_module.ExtensionRequestHandler
    )
    handler.path = path
    handler.headers = Message()
    handler.__dict__["wfile"] = BytesIO()
    handler.send_response = MagicMock()
    handler.send_header = MagicMock()
    handler.end_headers = MagicMock()
    handler.send_error = MagicMock()
    return handler


def test_screenshot_keys_are_random_and_stable_for_a_session():
    from core.game_covers import LC_KEY_RE, LcImageKeys, lc_image_key

    url = "https://lewdcorner.com/attachments/shot-png.1/"
    keys = LcImageKeys()
    key = keys.add(url)
    assert LC_KEY_RE.fullmatch(key)
    assert key != lc_image_key(url)
    assert keys.add(url) == key
    assert keys.get(key) == url
    assert keys.get(lc_image_key(url)) is None
    assert LcImageKeys().add(url) != key


def test_evicted_url_gets_a_new_key():
    from core.game_covers import LcImageKeys

    keys = LcImageKeys()
    keys.LIMIT = 2
    first = keys.add("https://lewdcorner.com/attachments/a-png.1/")
    _ = keys.add("https://lewdcorner.com/attachments/b-png.2/")
    _ = keys.add("https://lewdcorner.com/attachments/c-png.3/")
    assert keys.get(first) is None
    again = keys.add("https://lewdcorner.com/attachments/a-png.1/")
    assert (
        again != first
        and keys.get(again) == "https://lewdcorner.com/attachments/a-png.1/"
    )


def test_hash_of_a_known_url_does_not_open_the_image(tmp_path, monkeypatch):
    from core import database, game_covers

    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path))
    url = "https://lewdcorner.com/attachments/shot-png.1/"
    png = b"\x89PNG\r\n\x1a\nimage\x00\x00\x00\x00IEND\xaeB`\x82"
    fetched = []
    monkeypatch.setattr(
        game_covers, "fetch_lc_image", lambda u, *, background: fetched.append(u) or png
    )
    api = MagicMock()
    api.lc_image_keys = game_covers.LcImageKeys()
    api.lc_image_failures = game_covers.LcImageFailures()
    api.cover_cache = game_covers.CoverCacheService()
    monkeypatch.setattr(server_module, "api_ref", api)
    token = api.lc_image_keys.add(url)

    # Another local program can compute the hash of a URL it knows.
    guessed = _handler("/lc-images/" + game_covers.lc_image_key(url))
    guessed.do_GET()
    guessed.send_error.assert_called_once_with(404)
    assert fetched == []

    handler = _handler("/lc-images/" + token)
    handler.do_GET()
    handler.send_response.assert_called_once_with(200)
    assert handler.wfile.getvalue() == png and fetched == [url]
    # The disk copy keeps its hash name, so a later session finds it.
    assert game_covers.lc_copy_file(game_covers.lc_image_key(url)) is not None
    assert game_covers.lc_copy_file(token) is None

    guessed = _handler("/lc-images/" + game_covers.lc_image_key(url))
    guessed.do_GET()
    guessed.send_error.assert_called_once_with(404)


PNG = b"\x89PNG\r\n\x1a\nimage\x00\x00\x00\x00IEND\xaeB`\x82"
DEAD = "https://lewdcorner.com/attachments/dead-png.1/"


@pytest.fixture
def lc_server(tmp_path, monkeypatch):
    """A handler setup with an API stub; `answers` decides each bridge fetch."""
    from core import database, game_covers

    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path))
    fetched = []
    answers = []

    def fetch(url, *, background):
        fetched.append(url)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(game_covers, "fetch_lc_image", fetch)
    api = MagicMock()
    api.lc_image_keys = game_covers.LcImageKeys()
    api.lc_image_failures = game_covers.LcImageFailures()
    api.cover_cache = game_covers.CoverCacheService()
    monkeypatch.setattr(server_module, "api_ref", api)

    def get(url):
        handler = _handler("/lc-images/" + api.lc_image_keys.add(url))
        handler.do_GET()
        return handler

    return get, answers, fetched


def _bridge_failed(code):
    from core.extension_bridge import BridgeFailed

    return BridgeFailed(code)


def test_lc_error_answer_is_not_fetched_again(lc_server):
    get, answers, fetched = lc_server
    answers.append(ValueError("LewdCorner answered HTTP 404"))
    get(DEAD).send_error.assert_called_once_with(404)
    get(DEAD).send_error.assert_called_once_with(404)
    assert fetched == [DEAD]


@pytest.mark.parametrize("code", ["too_large", "offsite_redirect", "refused"])
def test_extension_errors_from_lc_answers_are_remembered(lc_server, code):
    get, answers, fetched = lc_server
    answers.append(_bridge_failed(code))
    get(DEAD)
    get(DEAD)
    assert fetched == [DEAD]


@pytest.mark.parametrize(
    "error",
    ["timeout", "network", "extension did not answer in time", "no_extension", "os"],
)
def test_passing_failures_are_fetched_again(lc_server, error):
    from core.extension_bridge import BridgeUnavailable

    get, answers, fetched = lc_server
    if error == "no_extension":
        answers.append(BridgeUnavailable("no extension"))
    elif error == "os":
        answers.append(OSError("disk full"))
    else:
        answers.append(_bridge_failed(error))
    answers.append(PNG)
    get(DEAD).send_error.assert_called_once_with(404)
    get(DEAD).send_response.assert_called_once_with(200)
    assert fetched == [DEAD, DEAD]


def test_lc_failure_is_tried_again_after_24_hours(lc_server, monkeypatch):
    from core import game_covers

    clock = [5000.0]
    monkeypatch.setattr(game_covers.time, "monotonic", lambda: clock[0])
    get, answers, fetched = lc_server
    answers.extend([ValueError("LewdCorner answered HTTP 404"), PNG])
    get(DEAD)
    clock[0] += game_covers.LC_FAILURE_RETRY_SECONDS - 1
    get(DEAD)
    assert fetched == [DEAD]
    clock[0] += 1
    get(DEAD).send_response.assert_called_once_with(200)
    assert fetched == [DEAD, DEAD]


def test_a_served_copy_older_than_a_day_gets_a_new_mtime(lc_server):
    from core import game_covers

    get, _answers, fetched = lc_server
    old_url = "https://lewdcorner.com/attachments/old-png.2/"
    new_url = "https://lewdcorner.com/attachments/new-png.3/"
    old = game_covers.store_lc_copy(game_covers.lc_image_key(old_url), PNG)
    new = game_covers.store_lc_copy(game_covers.lc_image_key(new_url), PNG)
    two_days = time.time() - 2 * 24 * 3600
    hours = time.time() - 5 * 3600
    os.utime(old, (two_days, two_days))
    os.utime(new, (hours, hours))
    get(old_url).send_response.assert_called_once_with(200)
    get(new_url).send_response.assert_called_once_with(200)
    assert fetched == []
    assert old.stat().st_mtime > time.time() - 60
    assert abs(new.stat().st_mtime - hours) < 1

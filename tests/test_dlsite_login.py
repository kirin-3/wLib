# SPDX-License-Identifier: GPL-3.0-or-later
import json

import pytest

from core import dlsite_login
from core.dlsite_login import SessionCookie


def _cookie(name: str, domain: str, path: str = "/", value: str = "v") -> SessionCookie:
    return {
        "name": name,
        "value": value,
        "domain": domain,
        "path": path,
        "expires": None,
        "secure": True,
    }


@pytest.mark.parametrize(
    ("url", "done"),
    [
        ("https://play.dlsite.com/", True),
        ("https://play.dlsite.com/library?sort=new", True),
        ("https://play.dlsite.com/login", False),
        ("https://play.dlsite.com/login/callback?code=x", False),
        ("https://login.dlsite.com/login", False),
        ("http://play.dlsite.com/", False),
        ("https://play.dlsite.com.evil.example/", False),
        ("https://www.dlsite.com/maniax/", False),
    ],
)
def test_done_rule(url: str, done: bool) -> None:
    assert dlsite_login.is_login_complete(url) is done


def test_cookie_filter_keeps_only_dlsite_and_the_last_copy() -> None:
    cookies = [
        _cookie("a", ".dlsite.com"),
        _cookie("b", "play.dlsite.com"),
        _cookie("c", "dlsite.com.evil.example"),
        _cookie("d", "notdlsite.com"),
        _cookie("e", ".google.com"),
        _cookie("a", ".dlsite.com", value="newer"),
    ]
    kept = dlsite_login.filter_cookies(cookies)
    assert [(c["name"], c["value"]) for c in kept] == [("a", "newer"), ("b", "v")]


def test_result_line_round_trip_and_bad_lines() -> None:
    line = dlsite_login.result_line(
        [_cookie("a", ".dlsite.com"), _cookie("x", ".example.com")], "UA/1"
    )
    assert "\n" not in line
    parsed = dlsite_login.parse_result("Qt says hello\n" + line + "\n")
    assert parsed == {"cookies": [_cookie("a", ".dlsite.com")], "user_agent": "UA/1"}
    assert dlsite_login.parse_result("") is None
    assert dlsite_login.parse_result("{not json") is None
    assert (
        dlsite_login.parse_result(json.dumps({"cookies": "x", "user_agent": 1})) is None
    )
    bad_cookie = {"name": "a", "value": 1, "domain": ".dlsite.com", "path": "/"}
    assert dlsite_login.parse_result(
        json.dumps({"cookies": [bad_cookie], "user_agent": "UA"})
    ) == {"cookies": [], "user_agent": "UA"}

# SPDX-License-Identifier: GPL-3.0-or-later
import io
import json
from email.message import Message
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from core import database, dlsite_account, library_backup
from core.dlsite_login import SessionCookie, SignInResult
from core.downloads import accounts, credentials

SECRET = "s3cret-cookie-value"


def _session(*extra: SessionCookie) -> SignInResult:
    return {
        "cookies": [
            {
                "name": "__DLsite_SID",
                "value": SECRET,
                "domain": ".dlsite.com",
                "path": "/",
                "expires": None,
                "secure": True,
            },
            *extra,
        ],
        "user_agent": "UA/1 (sign-in window)",
    }


@pytest.fixture(autouse=True)
def _db(monkeypatch: pytest.MonkeyPatch) -> None:
    database.init_db()
    monkeypatch.setattr(dlsite_account, "PACE_SECONDS", 0.0)


class _Response(io.BytesIO):
    def __init__(self, body: bytes, url: str) -> None:
        super().__init__(body)
        self.url: str = url


class _Opener:
    """Records requests and answers them in order."""

    def __init__(self, *answers: object) -> None:
        self.answers: list[object] = list(answers)
        self.requests: list[Request] = []

    def open(self, request: Request, timeout: float = 0) -> object:
        _ = timeout
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def _use(monkeypatch: pytest.MonkeyPatch, opener: _Opener) -> list[object]:
    handlers: list[object] = []

    def build(*args: object) -> _Opener:
        handlers.extend(args)
        return opener

    monkeypatch.setattr(dlsite_account, "build_opener", build)
    return handlers


def _store(session: SignInResult | None = None) -> None:
    credentials.put(
        {
            credentials.DLSITE_SESSION: json.dumps(session or _session()),
            credentials.DLSITE_SESSION_STATE: "connected",
        }
    )


def test_cookies_go_only_to_dlsite_hosts() -> None:
    other: SessionCookie = {
        "name": "track",
        "value": "x",
        "domain": ".example.com",
        "path": "/",
        "expires": None,
        "secure": False,
    }
    jar = dlsite_account._jar(_session(other)["cookies"])
    for url, sent in (
        ("https://play.dlsite.com/api/v3/content/count", True),
        ("https://www.dlsite.com/maniax/download/=/product_id/RJ1.html", True),
        ("https://download.dlsite.com/get/RJ1.zip", True),
        ("https://cdn.example.com/RJ1.zip", False),
        ("https://dlsite.com.evil.example/x", False),
        ("http://www.dlsite.com/x", False),
    ):
        request = Request(url)
        jar.add_cookie_header(request)
        assert (SECRET in (request.get_header("Cookie") or "")) is sent, url
    assert "track" not in {cookie.name for cookie in jar}


def test_cookies_without_the_secure_flag_never_go_over_plain_http() -> None:
    plain: SessionCookie = {
        "name": "plain",
        "value": "plain-value",
        "domain": ".dlsite.com",
        "path": "/",
        "expires": None,
        "secure": False,
    }
    jar = dlsite_account._jar([plain])
    for url, sent in (
        ("https://www.dlsite.com/x", True),
        ("http://www.dlsite.com/x", False),
        ("http://download.dlsite.com/get/RJ1.zip", False),
    ):
        request = Request(url)
        jar.add_cookie_header(request)
        assert ("plain-value" in (request.get_header("Cookie") or "")) is sent, url
    assert not dlsite_account.is_dlsite_host("http://www.dlsite.com/x")
    with pytest.raises(ValueError):
        _ = dlsite_account.open_response("http://www.dlsite.com/x")


def test_request_uses_the_window_user_agent_and_keeps_set_cookie(monkeypatch) -> None:
    _store()
    opener = _Opener(_Response(b'{"user": 0}', dlsite_account.COUNT_URL))
    handlers = _use(monkeypatch, opener)
    real_open = opener.open

    def open_with_set_cookie(request: Request, timeout: float = 0) -> object:
        # What HTTPCookieProcessor does with a `Set-Cookie: fresh=1` answer.
        jar = handlers[0].cookiejar  # pyright: ignore[reportAttributeAccessIssue]
        fresh = dlsite_account._jar(
            [
                {
                    "name": "fresh",
                    "value": "1",
                    "domain": ".dlsite.com",
                    "path": "/",
                    "expires": None,
                    "secure": True,
                }
            ]
        )
        for cookie in fresh:
            jar.set_cookie(cookie)
        return real_open(request, timeout)

    opener.open = open_with_set_cookie  # type: ignore[method-assign]
    assert dlsite_account.request_json(dlsite_account.COUNT_URL) == {"user": 0}
    assert opener.requests[0].get_header("User-agent") == "UA/1 (sign-in window)"
    stored = json.loads(credentials.get(credentials.DLSITE_SESSION))
    assert {cookie["name"] for cookie in stored["cookies"]} == {"__DLsite_SID", "fresh"}


def test_401_marks_the_session_expired(monkeypatch) -> None:
    _store()
    error = HTTPError(dlsite_account.COUNT_URL, 401, "Unauthorized", Message(), None)
    _use(monkeypatch, _Opener(error))
    with pytest.raises(dlsite_account.DlsiteError) as raised:
        _ = dlsite_account.request_json(dlsite_account.COUNT_URL)
    assert raised.value.code == "expired"
    assert str(raised.value) == dlsite_account.EXPIRED_MESSAGE
    assert accounts.status()["dlsite"] == {
        "connected": False,
        "expired": True,
        "purchases": 0,
        "read_at": "",
    }


@pytest.mark.parametrize(
    "final_url",
    [
        "https://www.dlsite.com/maniax/regist/user/=/_query/abc",
        "https://login.dlsite.com/login?redirect=x",
    ],
)
def test_redirect_to_sign_in_marks_expired(monkeypatch, final_url: str) -> None:
    _store()
    _use(monkeypatch, _Opener(_Response(b"<html>", final_url)))
    with pytest.raises(dlsite_account.DlsiteError) as raised:
        _ = dlsite_account.request(
            "https://www.dlsite.com/maniax/download/=/product_id/RJ01609862.html"
        )
    assert raised.value.code == "expired"
    assert dlsite_account.session_state() == "expired"


def test_no_session_and_foreign_urls_are_refused(monkeypatch) -> None:
    _use(monkeypatch, _Opener())
    with pytest.raises(dlsite_account.DlsiteError) as raised:
        _ = dlsite_account.request(dlsite_account.COUNT_URL)
    assert raised.value.code == "not_connected"
    _store()
    with pytest.raises(ValueError):
        _ = dlsite_account.request("https://example.com/")


def test_status_holds_no_cookie_and_keys_stay_on_this_device() -> None:
    _store()
    status = json.dumps(accounts.status())
    assert SECRET not in status
    assert json.loads(status)["dlsite"]["connected"] is True
    assert credentials.DLSITE_SESSION not in database.GENERAL_SETTINGS_KEYS
    assert credentials.DLSITE_SESSION_STATE not in database.GENERAL_SETTINGS_KEYS
    backup = library_backup.build_library_backup(
        {"sections": list(library_backup.SUPPORTED_SECTIONS)}
    )
    sync = library_backup.build_sync_backup("2026-01-01T00:00:00Z", "device")
    for payload in (backup, sync):
        text = json.dumps(payload)
        assert SECRET not in text
        assert "dlsite_session" not in text


def test_connect_stores_a_checked_session(monkeypatch) -> None:
    _use(monkeypatch, _Opener(_Response(b'{"user": 3}', dlsite_account.COUNT_URL)))
    assert dlsite_account.connect(lambda: _session()) == {"success": True}
    assert dlsite_account.session_state() == "connected"


def test_connect_closed_window_and_refused_session(monkeypatch) -> None:
    assert dlsite_account.connect(lambda: None)["success"] is False
    assert dlsite_account.session_state() == ""
    error = HTTPError(dlsite_account.COUNT_URL, 401, "Unauthorized", Message(), None)
    _use(monkeypatch, _Opener(error))
    result = dlsite_account.connect(lambda: _session())
    assert result == {
        "success": False,
        "error": "DLsite did not accept the sign-in. Try again.",
    }
    assert dlsite_account.session_state() == ""


def test_disconnect_forgets_the_session_and_purchases() -> None:
    _store()
    database.replace_dlsite_purchases([{"workno": "RJ01609862", "name_en": "Game"}])
    assert database.dlsite_purchase_summary()[0] == 1
    dlsite_account.disconnect()
    assert dlsite_account.session_state() == ""
    assert database.dlsite_purchase_summary() == (0, "")
    assert accounts.status()["dlsite"]["connected"] is False


def test_sign_in_window_is_asked_for_its_result_through_the_pipe(monkeypatch) -> None:
    """Only wLib's own start sets the marker; a manual run prints no cookies."""
    from core import dlsite_login

    monkeypatch.delenv(dlsite_login.RESULT_PIPE_ENV, raising=False)
    env = dlsite_account._sign_in_env()  # pyright: ignore[reportPrivateUsage]
    assert env[dlsite_login.RESULT_PIPE_ENV] == "1"
    assert dlsite_login.RESULT_PIPE_ENV not in __import__("os").environ

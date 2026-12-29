# SPDX-License-Identifier: GPL-3.0-or-later
"""The DLsite session: sign-in, storage, and the one opener for DLsite requests.

Design D1. The session (cookies and the sign-in window's User-Agent) stays on
this device in `credentials.DLSITE_SESSION`; it is never in backups, sync,
diagnostics or the log. Every DLsite request goes through `request()`: cookies
go only to `dlsite.com` hosts, requests run one at a time at least
`PACE_SECONDS` apart, and `Set-Cookie` answers update the stored session.
"""

from __future__ import annotations

import json
import os
import ssl
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from http.client import HTTPResponse
from http.cookiejar import Cookie, CookieJar, DefaultCookiePolicy
from typing import cast, final, override
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener

from core import dlsite_login
from core.dlsite_login import SessionCookie, SignInResult
from core.downloads import credentials
from core.host_platform import no_console_window
from core.i18n import language_arguments
from core.messages import msg

API_ROOT = "https://play.dlsite.com/api/v3"
COUNT_URL = f"{API_ROOT}/content/count"
PACE_SECONDS = 1.0
TIMEOUT_SECONDS = 30
# The window gives up after 10 minutes; wait a little longer for it to exit.
SIGN_IN_WAIT_SECONDS = dlsite_login.TIME_LIMIT_SECONDS + 30

CONNECTED = "connected"
EXPIRED = "expired"

EXPIRED_MESSAGE = msg("add.dlsite.dlsite_sign_in_expired")
NOT_CONNECTED_MESSAGE = msg("add.dlsite.sign_in_to_dlsite_in_settings")
UNREACHABLE_MESSAGE = msg("add.dlsite.dlsite_could_not_reached")

_ALLOWED_DOMAINS = ["dlsite.com", ".dlsite.com"]


class DlsiteError(Exception):
    """A DLsite request failed; `code` is 'expired', 'not_connected' or 'network'."""

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code: str = code


def is_dlsite_host(url: str) -> bool:
    """An HTTPS URL on `dlsite.com` or a subdomain: the only place the session goes."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and (
        host == "dlsite.com" or host.endswith(".dlsite.com")
    )


def is_expired_redirect(url: str) -> bool:
    """A redirect that means the session is gone (recorded 2026-12-09)."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host == "login.dlsite.com":
        return True
    return host == "www.dlsite.com" and "/regist/user/" in parts.path


# --- stored session -------------------------------------------------------


def load_session() -> SignInResult | None:
    raw = credentials.get(credentials.DLSITE_SESSION)
    if not raw:
        return None
    return dlsite_login.parse_result(raw)


def session_state() -> str:
    """'connected', 'expired' or '' (no session)."""
    if not credentials.get(credentials.DLSITE_SESSION):
        return ""
    state = credentials.get(credentials.DLSITE_SESSION_STATE)
    return EXPIRED if state == EXPIRED else CONNECTED


def _store(session: SignInResult, state: str) -> None:
    credentials.put(
        {
            credentials.DLSITE_SESSION: json.dumps(session, separators=(",", ":")),
            credentials.DLSITE_SESSION_STATE: state,
        }
    )


def mark_expired() -> None:
    if credentials.get(credentials.DLSITE_SESSION):
        credentials.put({credentials.DLSITE_SESSION_STATE: EXPIRED})


def forget_session() -> None:
    credentials.put(
        {credentials.DLSITE_SESSION: "", credentials.DLSITE_SESSION_STATE: ""}
    )


# --- cookie jar -------------------------------------------------------------


class _HttpsOnlyPolicy(DefaultCookiePolicy):
    """DLsite cookies go only over HTTPS, also after a redirect to plain HTTP."""

    @override
    def return_ok(self, cookie: Cookie, request: Request) -> bool:
        if request.type != "https":
            return False
        return super().return_ok(cookie, request)


def _jar(cookies: list[SessionCookie]) -> CookieJar:
    jar = CookieJar(_HttpsOnlyPolicy(allowed_domains=_ALLOWED_DOMAINS))
    # `set_cookie` skips the policy: keep only DLsite cookies here.
    for item in dlsite_login.filter_cookies(cookies):
        domain = item["domain"]
        expires = item["expires"]
        jar.set_cookie(
            Cookie(
                version=0,
                name=item["name"],
                value=item["value"],
                port=None,
                port_specified=False,
                domain=domain,
                domain_specified=domain.startswith("."),
                domain_initial_dot=domain.startswith("."),
                path=item["path"] or "/",
                path_specified=True,
                secure=item["secure"],
                expires=None if expires is None else int(expires),
                discard=expires is None,
                comment=None,
                comment_url=None,
                rest={},
            )
        )
    return jar


def _jar_cookies(jar: CookieJar) -> list[SessionCookie]:
    return dlsite_login.filter_cookies(
        {
            "name": cookie.name,
            "value": cookie.value or "",
            "domain": cookie.domain,
            "path": cookie.path or "/",
            "expires": None if cookie.expires is None else float(cookie.expires),
            "secure": bool(cookie.secure),
        }
        for cookie in jar
    )


# --- the opener -------------------------------------------------------------


@final
class _Pacer:
    """One DLsite request at a time, at least `PACE_SECONDS` apart."""

    def __init__(self) -> None:
        self.lock: threading.Lock = threading.Lock()
        self.last: float = 0.0

    def wait(self) -> None:
        delay = self.last + PACE_SECONDS - time.monotonic()
        if delay > 0:
            time.sleep(delay)


_pacer = _Pacer()


def open_response(
    url: str,
    *,
    method: str = "GET",
    body: bytes | None = None,
    headers: Mapping[str, str] | None = None,
) -> HTTPResponse:
    """Open one DLsite request with the stored session; the caller closes the answer.

    The pacing holds only while the request opens, so a long file transfer
    does not block other DLsite requests. Raises `DlsiteError`:
    'not_connected' without a session, 'expired' on a 401 or a redirect to
    the sign-in page (the state is stored), 'network' for any other failure.
    An HTTP error other than 401 is raised as `HTTPError` so callers can tell
    403 and 404 apart. Cookies go only to `dlsite.com` hosts, also after a
    redirect to a file host.
    """
    from core.network_policy import (
        GameRequestGuard,
        NetworkPolicyBlockedError,
        assert_network_allowed,
    )

    try:
        assert_network_allowed(site="dlsite", url=url)
    except NetworkPolicyBlockedError as exc:
        raise DlsiteError(exc.message, exc.code) from exc
    if not is_dlsite_host(url):
        raise ValueError(
            msg("internal.dlsite_account.only_https_dlsite_urls_use_dlsite")
        )
    session = load_session()
    if session is None:
        raise DlsiteError(NOT_CONNECTED_MESSAGE, "not_connected")
    jar = _jar(session["cookies"])
    opener = build_opener(HTTPCookieProcessor(jar), GameRequestGuard("dlsite"))
    prepared = Request(url, data=body, method=method)
    prepared.add_header("User-Agent", session["user_agent"] or "Mozilla/5.0")
    for name, value in (headers or {}).items():
        prepared.add_header(name, value)
    with _pacer.lock:
        _pacer.wait()
        try:
            response = cast(
                HTTPResponse,
                opener.open(prepared, timeout=TIMEOUT_SECONDS),
            )
        except HTTPError as exc:
            if exc.code == 401:
                exc.close()
                mark_expired()
                raise DlsiteError(EXPIRED_MESSAGE, "expired") from None
            raise
        except (URLError, OSError, ssl.SSLError) as exc:
            raise DlsiteError(UNREACHABLE_MESSAGE, "network") from exc
        finally:
            _pacer.last = time.monotonic()
    if is_expired_redirect(response.url):
        response.close()
        mark_expired()
        raise DlsiteError(EXPIRED_MESSAGE, "expired")
    _save_cookies(session, jar)
    return response


def request(
    url: str,
    *,
    method: str = "GET",
    body: bytes | None = None,
    headers: Mapping[str, str] | None = None,
    read: Callable[[HTTPResponse], object] | None = None,
) -> tuple[str, object]:
    """Send one DLsite request and read the answer.

    Returns the final URL and `read(response)` (the body bytes when `read` is
    None). Raises as `open_response()` does.
    """
    response = open_response(url, method=method, body=body, headers=headers)
    with response:
        try:
            value: object = read(response) if read is not None else response.read()
        except (OSError, ssl.SSLError) as exc:
            raise DlsiteError(UNREACHABLE_MESSAGE, "network") from exc
        return response.url, value


def _save_cookies(session: SignInResult, jar: CookieJar) -> None:
    """Keep `Set-Cookie` answers: store the jar when it changed."""
    updated = _jar_cookies(jar)
    if updated != session["cookies"] and credentials.get(credentials.DLSITE_SESSION):
        state = credentials.get(credentials.DLSITE_SESSION_STATE) or CONNECTED
        _store({"cookies": updated, "user_agent": session["user_agent"]}, state)


def request_json(
    url: str, *, method: str = "GET", payload: object | None = None
) -> object:
    body = None if payload is None else json.dumps(payload).encode()
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    try:
        _, raw = request(url, method=method, body=body, headers=headers)
    except HTTPError as exc:
        exc.close()
        raise DlsiteError(UNREACHABLE_MESSAGE, "network") from None
    try:
        return cast(object, json.loads(cast(bytes, raw)))
    except ValueError:
        raise DlsiteError(UNREACHABLE_MESSAGE, "network") from None


# --- sign-in ------------------------------------------------------------------


def _sign_in_command() -> list[str]:
    from core.launcher import self_command

    return self_command("--dlsite-sign-in")


def _sign_in_env() -> dict[str, str]:
    from core.launcher import self_env

    return {**self_env(dict(os.environ)), dlsite_login.RESULT_PIPE_ENV: "1"}


def run_sign_in_window() -> SignInResult | None:
    """Start the sign-in window, wait for it, and read its result (None: cancelled)."""
    try:
        completed = subprocess.run(
            [*_sign_in_command(), *language_arguments()],
            env=_sign_in_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=SIGN_IN_WAIT_SECONDS,
            check=False,
            creationflags=no_console_window(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != dlsite_login.EXIT_DONE:
        return None
    return dlsite_login.parse_result(completed.stdout.decode("utf-8", "replace"))


def connect(
    sign_in: Callable[[], SignInResult | None] = run_sign_in_window,
) -> dict[str, object]:
    """Sign in through the window, check the session, and store it."""
    result = sign_in()
    if result is None:
        return {"success": False, "error": msg("add.dlsite.dlsite_sign_in_closed")}
    if not result["cookies"]:
        return {"success": False, "error": msg("add.dlsite.dlsite_gave_no_sign")}
    previous = credentials.get(credentials.DLSITE_SESSION)
    previous_state = credentials.get(credentials.DLSITE_SESSION_STATE)
    _store(result, CONNECTED)
    try:
        answer = request_json(COUNT_URL)
    except DlsiteError as exc:
        # Keep the session that was there before a failed sign-in.
        credentials.put(
            {
                credentials.DLSITE_SESSION: previous,
                credentials.DLSITE_SESSION_STATE: previous_state,
            }
        )
        message = (
            msg("add.dlsite.dlsite_did_not_accept_sign")
            if exc.code == "expired"
            else str(exc)
        )
        return {"success": False, "error": message}
    if not isinstance(answer, dict):
        forget_session()
        return {"success": False, "error": UNREACHABLE_MESSAGE}
    return {"success": True}


def disconnect() -> None:
    """Forget the session and every cached purchase (design D1)."""
    from core import database

    forget_session()
    database.clear_dlsite_purchases()

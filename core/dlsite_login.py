# SPDX-License-Identifier: GPL-3.0-or-later
"""The DLsite sign-in window (`wlib --dlsite-sign-in`, design D1).

A small Qt WebEngine process with an off-the-record profile: the window keeps
nothing on disk. The user signs in on DLsite's own page. When the page reaches
DLsite Play outside the login path, the process writes the DLsite cookies and
the profile's User-Agent as one JSON line to stdout and exits. Closing the
window cancels; after `TIME_LIMIT_SECONDS` it gives up.

The helpers above `run()` need no display or Qt, so tests import them.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Iterable
from typing import TypedDict, cast
from urllib.parse import urlsplit

LOGIN_URL = "https://play.dlsite.com/login"
PLAY_HOST = "play.dlsite.com"
TIME_LIMIT_SECONDS = 600
# Cookies can arrive just after the last redirect; wait this long before writing.
SETTLE_MS = 1500

EXIT_DONE = 0
EXIT_CANCELLED = 1
EXIT_TIMED_OUT = 3
# wLib sets this when it starts the window and reads its stdout through a pipe.
# Without it the window prints no cookies: a manual run through the release
# launcher sends stdout to the launch log.
RESULT_PIPE_ENV = "WLIB_DLSITE_SIGN_IN_PIPE"


class SessionCookie(TypedDict):
    name: str
    value: str
    domain: str
    path: str
    # Unix time, or None for a session cookie.
    expires: float | None
    secure: bool


class SignInResult(TypedDict):
    cookies: list[SessionCookie]
    user_agent: str


def is_login_complete(url: str) -> bool:
    """The sign-in is done when the page is DLsite Play outside the login path."""
    parts = urlsplit(url)
    if parts.scheme != "https" or (parts.hostname or "").lower() != PLAY_HOST:
        return False
    path = parts.path or "/"
    return not path.lower().startswith("/login")


def is_dlsite_domain(domain: str) -> bool:
    """Only cookies for `dlsite.com` or its subdomains are kept."""
    host = domain.strip().lower().lstrip(".")
    return host == "dlsite.com" or host.endswith(".dlsite.com")


def filter_cookies(cookies: Iterable[SessionCookie]) -> list[SessionCookie]:
    """DLsite cookies, the last one of each (domain, path, name) kept."""
    kept: dict[tuple[str, str, str], SessionCookie] = {}
    for cookie in cookies:
        if cookie["name"] and is_dlsite_domain(cookie["domain"]):
            kept[(cookie["domain"].lower(), cookie["path"], cookie["name"])] = cookie
    return list(kept.values())


def result_line(cookies: Iterable[SessionCookie], user_agent: str) -> str:
    result: SignInResult = {
        "cookies": filter_cookies(cookies),
        "user_agent": user_agent,
    }
    return json.dumps(result, separators=(",", ":"))


def parse_result(text: str) -> SignInResult | None:
    """The sign-in result from the child's stdout (its last JSON line), or None."""
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = cast(object, json.loads(line))
        except ValueError:
            return None
        return _checked_result(data)
    return None


def _checked_result(data: object) -> SignInResult | None:
    if not isinstance(data, dict):
        return None
    record = cast(dict[str, object], data)
    raw = record.get("cookies")
    agent = record.get("user_agent")
    if not isinstance(raw, list) or not isinstance(agent, str):
        return None
    cookies: list[SessionCookie] = []
    for item in cast(list[object], raw):
        cookie = checked_cookie(item)
        if cookie is not None:
            cookies.append(cookie)
    return {"cookies": filter_cookies(cookies), "user_agent": agent}


def checked_cookie(item: object) -> SessionCookie | None:
    """A cookie record with the right types, else None."""
    if not isinstance(item, dict):
        return None
    fields = cast(dict[str, object], item)
    name, value = fields.get("name"), fields.get("value")
    domain, path = fields.get("domain"), fields.get("path")
    expires, secure = fields.get("expires"), fields.get("secure")
    if not (
        isinstance(name, str)
        and isinstance(value, str)
        and isinstance(domain, str)
        and isinstance(path, str)
        and isinstance(secure, bool)
    ):
        return None
    if expires is not None and (
        isinstance(expires, bool) or not isinstance(expires, (int, float))
    ):
        return None
    return {
        "name": name,
        "value": value,
        "domain": domain,
        "path": path or "/",
        "expires": None if expires is None else float(expires),
        "secure": secure,
    }


class _Outcome:
    def __init__(self) -> None:
        self.code: int = EXIT_CANCELLED
        self.finishing: bool = False


def run() -> int:
    """Open the sign-in window and block until it is done, closed or timed out."""
    # Qt types are imported here so the helpers above need no display or Qt.
    from PyQt6.QtCore import QTimer, QUrl
    from PyQt6.QtNetwork import QNetworkCookie
    from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWidgets import QApplication

    app = QApplication([sys.argv[0]])
    app.setApplicationName("wLib DLsite sign-in")

    # A profile without a storage name is off the record: nothing on disk.
    profile = QWebEngineProfile(app)
    cookies: dict[tuple[str, str, str], SessionCookie] = {}

    def as_record(cookie: QNetworkCookie) -> SessionCookie:
        expiry = cookie.expirationDate()
        return {
            "name": bytes(cookie.name().data()).decode("utf-8", "replace"),
            "value": bytes(cookie.value().data()).decode("utf-8", "replace"),
            "domain": cookie.domain(),
            "path": cookie.path() or "/",
            "expires": None
            if cookie.isSessionCookie() or not expiry.isValid()
            else expiry.toSecsSinceEpoch(),
            "secure": cookie.isSecure(),
        }

    def added(cookie: QNetworkCookie) -> None:
        record = as_record(cookie)
        cookies[(record["domain"].lower(), record["path"], record["name"])] = record

    def removed(cookie: QNetworkCookie) -> None:
        record = as_record(cookie)
        _ = cookies.pop(
            (record["domain"].lower(), record["path"], record["name"]), None
        )

    store = profile.cookieStore()
    if store is not None:
        _ = store.cookieAdded.connect(added)  # pyright: ignore[reportUnknownMemberType]
        _ = store.cookieRemoved.connect(removed)  # pyright: ignore[reportUnknownMemberType]

    page = QWebEnginePage(profile, app)
    view = QWebEngineView()
    view.setPage(page)
    view.setWindowTitle("Sign in to DLsite")
    view.resize(520, 760)

    outcome = _Outcome()

    def finish() -> None:
        if os.environ.get(RESULT_PIPE_ENV) == "1":
            print(result_line(cookies.values(), profile.httpUserAgent()), flush=True)
        outcome.code = EXIT_DONE
        app.quit()

    def url_changed(url: QUrl) -> None:
        if outcome.finishing or not is_login_complete(url.toString()):
            return
        outcome.finishing = True
        QTimer.singleShot(SETTLE_MS, finish)  # pyright: ignore[reportUnknownMemberType]

    def timed_out() -> None:
        if not outcome.finishing:
            outcome.code = EXIT_TIMED_OUT
            app.quit()

    _ = page.urlChanged.connect(url_changed)  # pyright: ignore[reportUnknownMemberType]
    QTimer.singleShot(TIME_LIMIT_SECONDS * 1000, timed_out)  # pyright: ignore[reportUnknownMemberType]
    view.load(QUrl(LOGIN_URL))
    view.show()
    # Closing the window ends the loop with the "cancelled" code unless done.
    app.setQuitOnLastWindowClosed(True)
    _ = app.exec()
    # Delete the page now, before the profile it uses (Qt warns otherwise;
    # deleteLater() would not run once the event loop has ended).
    from PyQt6 import sip

    view.setPage(None)
    sip.delete(page)
    return outcome.code

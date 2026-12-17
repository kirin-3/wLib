# SPDX-License-Identifier: GPL-3.0-or-later
"""Network policy for requests from the main window's Qt WebEngine page.

The Vue UI already skips remote images it may not load (`networkPolicy.ts`),
but a guard only in the renderer code misses fallbacks, CSS images and
embedded pages. pywebview's Qt backend installs one `RequestInterceptor` on
the main window's profile before the first page load; wLib wraps its
`interceptRequest` so every renderer request first passes
`network_policy.renderer_url_allowed()`: under Local only nothing leaves the
device except loopback, inline and file URLs, and a turned-off site's hosts
are blocked. Cached media keeps loading, because the app serves it from the
loopback page and extension servers.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from typing import Protocol

from core.network_policy import renderer_url_allowed

_GUARD_MARK = "_wlib_network_guard"


class _QUrl(Protocol):
    def toString(self) -> str: ...  # noqa: N802 (Qt method name)


class _RequestInfo(Protocol):
    def requestUrl(self) -> _QUrl: ...  # noqa: N802 (Qt method name)

    def block(self, shouldBlock: bool, /) -> None: ...  # noqa: N803 (Qt name)


def request_blocked(info: _RequestInfo) -> bool:
    """Block `info` when the policy refuses its URL; True when it was blocked."""
    try:
        url = str(info.requestUrl().toString())
    except Exception:
        return False
    if not url or renderer_url_allowed(url):
        return False
    info.block(True)
    return True


def install_renderer_network_guard() -> bool:
    """Wrap pywebview's Qt request interceptor. False when it cannot.

    Call it before the first window opens; calling it again changes nothing.
    """
    try:
        qt_backend = importlib.import_module("webview.platforms.qt")
    except Exception:
        return False
    browser_view: object = getattr(qt_backend, "BrowserView", None)
    interceptor: object = getattr(browser_view, "RequestInterceptor", None)
    original: object = getattr(interceptor, "interceptRequest", None)
    if not isinstance(interceptor, type) or not callable(original):
        return False
    if getattr(original, _GUARD_MARK, False):
        return True
    forward = original

    def intercept_request(self: object, info: _RequestInfo) -> None:
        if request_blocked(info):
            return
        call: Callable[[object, _RequestInfo], None] = forward  # pyright: ignore[reportAssignmentType]
        call(self, info)

    setattr(intercept_request, _GUARD_MARK, True)
    setattr(interceptor, "interceptRequest", intercept_request)
    return True

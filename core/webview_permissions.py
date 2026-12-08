# SPDX-License-Identifier: GPL-3.0-or-later
"""Feature permission answers for the main window's Qt WebEngine page.

pywebview's Qt backend answers every feature permission request with a plain
int (`setFeaturePermission(url, feature, 2)`). PyQt6 needs the
`PermissionPolicy` enum, so the handler raises a TypeError, the request is never
answered, and `navigator.clipboard.writeText()` waits until the UI's own
timeout gives up. wLib replaces that handler before the window opens.

The main window shows only wLib's own UI, from a loopback address. That page
may use the clipboard. Every other feature (camera, microphone, location,
notifications, screen capture, mouse lock, local fonts) is refused, as is any
request from a page that is not on a loopback address.
"""

from __future__ import annotations

import importlib
from typing import Protocol

# QWebEnginePage.Feature names that the UI may use. Names, not enum values,
# so the rule can be tested without Qt.
ALLOWED_FEATURES = frozenset({"ClipboardReadWrite"})
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})


def feature_allowed(host: str, feature_name: str) -> bool:
    """True when the page at `host` may use the feature named `feature_name`."""
    return host.strip().lower() in LOOPBACK_HOSTS and feature_name in ALLOWED_FEATURES


class _Url(Protocol):
    def host(self) -> str: ...


class _Feature(Protocol):
    @property
    def name(self) -> str: ...


class _Page(Protocol):
    def setFeaturePermission(  # noqa: N802 (Qt method name)
        self, securityOrigin: object, feature: object, policy: object, /
    ) -> None: ...


def install_qt_feature_permission_handler() -> bool:
    """Replace pywebview's Qt permission handler. False when it cannot.

    Call it before the first window opens: each page connects the handler
    when it is created.
    """
    try:
        qt_backend = importlib.import_module("webview.platforms.qt")
        web_engine = importlib.import_module("PyQt6.QtWebEngineCore")
    except Exception:
        return False
    browser_view: object = getattr(qt_backend, "BrowserView", None)
    web_page: object = getattr(browser_view, "WebPage", None)
    page_class: object = getattr(web_engine, "QWebEnginePage", None)
    policy_enum: object = getattr(page_class, "PermissionPolicy", None)
    granted: object = getattr(policy_enum, "PermissionGrantedByUser", None)
    denied: object = getattr(policy_enum, "PermissionDeniedByUser", None)
    if (
        not isinstance(web_page, type)
        or not hasattr(web_page, "onFeaturePermissionRequested")
        or granted is None
        or denied is None
    ):
        return False

    def on_feature_permission_requested(
        self: _Page, url: _Url, feature: _Feature
    ) -> None:
        try:
            allowed = feature_allowed(url.host(), str(feature.name))
        except Exception:
            allowed = False
        self.setFeaturePermission(url, feature, granted if allowed else denied)

    setattr(web_page, "onFeaturePermissionRequested", on_feature_permission_requested)
    return True

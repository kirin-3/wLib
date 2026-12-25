# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import importlib
import inspect
import os
import re
from types import SimpleNamespace

import pytest

from core.webview_permissions import (
    AUTO_ACCEPT_MEDIA_FLAG,
    feature_allowed,
    install_qt_feature_permission_handler,
    stop_automatic_media_access,
)


@pytest.mark.parametrize(
    ("host", "feature", "expected"),
    [
        ("127.0.0.1", "ClipboardReadWrite", True),
        ("localhost", "ClipboardReadWrite", True),
        ("LOCALHOST", "ClipboardReadWrite", True),
        ("::1", "ClipboardReadWrite", True),
        ("f95zone.to", "ClipboardReadWrite", False),
        ("", "ClipboardReadWrite", False),
        ("127.0.0.1", "MediaAudioCapture", False),
        ("127.0.0.1", "MediaVideoCapture", False),
        ("127.0.0.1", "Geolocation", False),
        ("127.0.0.1", "Notifications", False),
        ("127.0.0.1", "DesktopVideoCapture", False),
    ],
)
def test_only_the_clipboard_is_allowed_for_loopback_pages(
    host: str, feature: str, expected: bool
) -> None:
    assert feature_allowed(host, feature) is expected


def _qt_web_page() -> tuple[type, object]:
    try:
        qt_backend = importlib.import_module("webview.platforms.qt")
        web_engine = importlib.import_module("PyQt6.QtWebEngineCore")
    except Exception as exc:  # pragma: no cover - depends on the Qt install
        pytest.skip(f"Qt WebEngine backend not importable: {exc}")
    return qt_backend.BrowserView.WebPage, web_engine.QWebEnginePage


class _FakePage:
    def __init__(self) -> None:
        self.calls: list[tuple[object, object, object]] = []

    def setFeaturePermission(  # noqa: N802 (Qt method name)
        self, origin: object, feature: object, policy: object
    ) -> None:
        self.calls.append((origin, feature, policy))


def test_installed_handler_answers_with_qt_enums(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    web_page, page_class = _qt_web_page()
    # Keep pywebview's class as it was for the other tests.
    monkeypatch.setattr(
        web_page, "onFeaturePermissionRequested", web_page.onFeaturePermissionRequested
    )
    assert install_qt_feature_permission_handler() is True
    handler = web_page.onFeaturePermissionRequested
    policy = page_class.PermissionPolicy
    feature = page_class.Feature

    page = _FakePage()
    app_url = SimpleNamespace(host=lambda: "127.0.0.1")
    site_url = SimpleNamespace(host=lambda: "f95zone.to")
    handler(page, app_url, feature.ClipboardReadWrite)
    handler(page, app_url, feature.MediaAudioCapture)
    handler(page, site_url, feature.ClipboardReadWrite)

    assert [call[2] for call in page.calls] == [
        policy.PermissionGrantedByUser,
        policy.PermissionDeniedByUser,
        policy.PermissionDeniedByUser,
    ]
    # The original pywebview handler passed a plain int here, which PyQt6 rejects.
    assert all(isinstance(call[2], policy) for call in page.calls)


def test_handler_denies_when_the_request_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    web_page, page_class = _qt_web_page()
    monkeypatch.setattr(
        web_page, "onFeaturePermissionRequested", web_page.onFeaturePermissionRequested
    )
    assert install_qt_feature_permission_handler() is True

    def broken_host() -> str:
        raise RuntimeError("no host")

    page = _FakePage()
    web_page.onFeaturePermissionRequested(
        page, SimpleNamespace(host=broken_host), page_class.Feature.ClipboardReadWrite
    )
    assert page.calls[0][2] == page_class.PermissionPolicy.PermissionDeniedByUser


def test_install_reports_a_missing_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = importlib.import_module

    def fake_import(name: str, package: str | None = None) -> object:
        if name == "webview.platforms.qt":
            raise ImportError("no Qt backend")
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", fake_import)
    assert install_qt_feature_permission_handler() is False
    assert stop_automatic_media_access() is False


def test_chromium_does_not_accept_media_requests_by_itself(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ = _qt_web_page()
    qt_backend = importlib.import_module("webview.platforms.qt")
    # Keep pywebview's function as it was for the other tests.
    monkeypatch.setattr(qt_backend, "environ_append", qt_backend.environ_append)
    monkeypatch.setenv("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox")

    assert stop_automatic_media_access() is True
    installed = qt_backend.environ_append
    assert stop_automatic_media_access() is True
    assert qt_backend.environ_append is installed

    # The call pywebview makes when it creates a window.
    qt_backend.environ_append(
        "QTWEBENGINE_CHROMIUM_FLAGS",
        AUTO_ACCEPT_MEDIA_FLAG,
        "--enable-features=AutoplayIgnoreWebAudio",
    )
    assert os.environ["QTWEBENGINE_CHROMIUM_FLAGS"].split() == [
        "--no-sandbox",
        "--enable-features=AutoplayIgnoreWebAudio",
    ]


def test_pywebview_adds_the_media_flag_where_wlib_filters_it() -> None:
    # A pywebview release that adds the flag in another way would open camera
    # and microphone again, so this must fail then.
    _ = _qt_web_page()
    qt_backend = importlib.import_module("webview.platforms.qt")
    source = inspect.getsource(qt_backend)
    call = re.search(
        r"environ_append\([^)]*" + re.escape(AUTO_ACCEPT_MEDIA_FLAG), source
    )
    assert (AUTO_ACCEPT_MEDIA_FLAG in source) == (call is not None)
    assert source.count(AUTO_ACCEPT_MEDIA_FLAG) <= 1

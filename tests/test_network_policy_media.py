# SPDX-License-Identifier: GPL-3.0-or-later
"""Task 2.3: Local only and turned-off sites for covers and renderer requests.

A warm cache hides leaks, so each check runs cold (no copy) and warm (a copy).
"""

from __future__ import annotations

import json
import sys
import types

import pytest

from core import database, game_covers, source_choices
from core.renderer_network_guard import install_renderer_network_guard

PNG = b"\x89PNG\r\n\x1a\nimage" + b"\x00\x00\x00\x00IEND\xaeB`\x82"


def _local_only(enabled: bool) -> None:
    database.update_setting(
        source_choices.LOCAL_ONLY_SETTING, "true" if enabled else "false"
    )


def test_cover_cache_under_local_only_fetches_nothing_and_keeps_copies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core import scraper

    database.init_db()
    cold_url = "https://attachments.f95zone.to/cold.png"
    warm_url = "https://attachments.f95zone.to/warm.png"
    cold = database.add_game("Cold", "", "", cover_image=cold_url)
    warm = database.add_game("Warm", "", "", cover_image=warm_url)
    name = game_covers.store_cached_cover(PNG)
    assert database.set_game_cover_cache(warm, warm_url, name)
    calls: list[str] = []

    def fetch(url: str, _limit: int) -> bytes:
        calls.append(url)
        return PNG

    monkeypatch.setattr(scraper, "f95_get_bytes", fetch)
    service = game_covers.CoverCacheService()
    _local_only(True)
    service._fill()  # pyright: ignore[reportPrivateUsage]
    assert calls == []
    assert database.get_game(cold)["cover_cache"] is None
    warm_copy = game_covers.cached_cover_path(database.get_game(warm)["cover_cache"])
    assert warm_copy is not None and warm_copy.is_file()
    # No retry timer while Local only is on.
    assert service._next_retry_in() is None  # pyright: ignore[reportPrivateUsage]

    _local_only(False)
    service._fill()  # pyright: ignore[reportPrivateUsage]
    assert calls == [cold_url]
    assert database.get_game(cold)["cover_cache"]


def test_cover_cache_skips_a_turned_off_site_without_a_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    from urllib.request import Request

    from core import artwork

    database.init_db()
    vndb_url = "https://t.vndb.org/cv/1.jpg"
    steam_url = "https://shared.steamstatic.com/a.png"
    _ = database.add_game("VNDB", "", "", cover_image=vndb_url)
    steam_id = database.add_game("Steam", "", "", cover_image=steam_url)
    calls: list[str] = []

    def fetch(request: Request, provider: str, content: str) -> io.BytesIO:
        calls.append(request.full_url)
        return io.BytesIO(PNG)

    monkeypatch.setattr(artwork, "_open", fetch)
    database.update_setting(source_choices.SOURCES_OFF_SETTING, json.dumps(["vndb"]))
    service = game_covers.CoverCacheService()
    service._fill()  # pyright: ignore[reportPrivateUsage]
    assert calls == [steam_url]
    assert database.get_game(steam_id)["cover_cache"]
    assert vndb_url not in service._failed  # pyright: ignore[reportPrivateUsage]


class _Url:
    def __init__(self, text: str) -> None:
        self.text = text

    def toString(self) -> str:  # noqa: N802 (Qt method name)
        return self.text


class _Info:
    def __init__(self, url: str) -> None:
        self.url = _Url(url)
        self.blocked = False

    def requestUrl(self) -> _Url:  # noqa: N802 (Qt method name)
        return self.url

    def block(self, should_block: bool, /) -> None:
        self.blocked = should_block


def test_renderer_guard_blocks_game_requests_before_pywebview_sees_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    forwarded: list[str] = []

    class RequestInterceptor:
        def interceptRequest(self, info: _Info) -> None:  # noqa: N802 (Qt name)
            forwarded.append(info.url.text)

    class BrowserView:
        pass

    setattr(BrowserView, "RequestInterceptor", RequestInterceptor)
    fake = types.ModuleType("webview.platforms.qt")
    setattr(fake, "BrowserView", BrowserView)
    monkeypatch.setitem(sys.modules, "webview.platforms.qt", fake)
    assert install_renderer_network_guard() is True
    # A second install keeps one wrapper.
    assert install_renderer_network_guard() is True
    database.init_db()
    interceptor = RequestInterceptor()

    def request(url: str) -> bool:
        info = _Info(url)
        interceptor.interceptRequest(info)
        return info.blocked

    local = "http://127.0.0.1:8183/covers/cache/a.jpg"
    page = "http://127.0.0.1:47291/index.html"
    f95 = "https://preview.f95zone.to/2023/01/a.jpg"
    other = "https://example.com/picture.png"

    assert not request(f95) and not request(other) and not request(local)

    database.update_setting(source_choices.SOURCES_OFF_SETTING, json.dumps(["f95"]))
    assert request(f95)
    assert not request(other)

    database.update_setting(source_choices.SOURCES_OFF_SETTING, json.dumps([]))
    _local_only(True)
    assert request(f95) and request(other)
    assert not request(local) and not request(page)
    assert not request("data:image/png;base64,AAAA")
    assert forwarded == [
        f95,
        other,
        local,
        other,
        local,
        page,
        "data:image/png;base64,AAAA",
    ]


def test_policy_checks_both_request_origin_and_destination() -> None:
    from core.network_policy import (
        explicit_network_scope,
        renderer_url_allowed,
        request_allowed,
    )

    database.init_db()
    _local_only(True)
    for url in (
        "//example.org/a",
        r"\\example.org\a",
        "file://example.org/share/a",
        "HTTPS://example.org/a",
    ):
        assert not renderer_url_allowed(url), url
    for url in ("//localhost/a", "file:///tmp/a", "icons/a", "blob:http://localhost/a"):
        assert renderer_url_allowed(url), url
    database.update_setting(source_choices.SOURCES_OFF_SETTING, '["f95"]')
    with explicit_network_scope(sites=("lc",)):
        assert (
            request_allowed(site="lc", url="https://preview.f95zone.to./a")[1]
            == "provider_disabled"
        )
        assert (
            request_allowed(site="f95", url="https://lewdcorner.com/a")[1]
            == "provider_disabled"
        )
        assert request_allowed(site="lc", url="https://t.vndb.org/a")[1] == "local_only"


def test_cover_result_discarded_when_policy_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core import scraper

    database.init_db()
    url = "https://preview.f95zone.to/late.png"
    game = database.add_game("Late", "", "", cover_image=url)

    def fetch(url: str, limit: int) -> bytes:
        _local_only(True)
        return PNG

    monkeypatch.setattr(scraper, "f95_get_bytes", fetch)
    service = game_covers.CoverCacheService()
    service._fill()  # pyright: ignore[reportPrivateUsage]
    assert not database.get_game(game)["cover_cache"]
    assert not service._failed  # pyright: ignore[reportPrivateUsage]


def test_redirect_guard_rechecks_destination_and_origin() -> None:
    from urllib.error import URLError
    from urllib.request import Request

    from core.network_policy import GameRequestGuard, explicit_network_scope

    database.init_db()
    guard = GameRequestGuard("lc")
    target = Request("https://preview.f95zone.to/image.png")
    assert guard.https_request(target) is target
    _local_only(True)
    with pytest.raises(URLError, match="Local only"):
        guard.https_request(target)
    with explicit_network_scope():
        database.update_setting(source_choices.SOURCES_OFF_SETTING, '["f95"]')
        with pytest.raises(URLError, match="F95Zone"):
            guard.https_request(target)
        database.update_setting(source_choices.SOURCES_OFF_SETTING, '["lc"]')
        with pytest.raises(URLError, match="LewdCorner"):
            guard.http_request(target)

# SPDX-License-Identifier: GPL-3.0-or-later
"""Backend tests for changelog fetching, BuildRead passthrough, cache and Api bridge."""

from __future__ import annotations

import logging
import time
from typing import cast

import pytest

from core import database, extension_bridge, scraper
from core.api import Api
from core.api_mixins.base import (
    SOURCES_RESOLVED_ONCE_SETTING,
    SOURCE_TAGS_MERGED_ONCE_SETTING,
)
from core.changelog import ParsedChangelog
from core.update_downloads import (
    CHANGELOG_CACHE_MAX_ITEMS,
    CHANGELOG_CACHE_TTL_SECONDS,
)


def _spoiler(body: str, title: str = "") -> str:
    label = (
        f'<span>Spoiler: <span class="bbCodeSpoiler-button-title">{title}</span></span>'
        if title
        else "<span>Spoiler</span>"
    )
    return (
        '<div class="bbCodeSpoiler">'
        '<button type="button" class="button bbCodeSpoiler-button">'
        f'<span class="button-text">{label}</span></button>'
        '<div class="bbCodeSpoiler-content">'
        '<div class="bbCodeBlock bbCodeBlock--spoiler">'
        f'<div class="bbCodeBlock-content">{body}</div>'
        "</div></div></div>"
    )


def _f95_html(
    *,
    logged_in: bool = True,
    version: str = "0.10",
    changelog_body: str
    | None = "<b>v0.10</b><br>New scene.<br><b>v0.9</b><br>Old scene.",
    include_download: bool = True,
) -> str:
    flag = "true" if logged_in else "false"
    cl_html = (
        f"<b>Changelog:</b><br>{_spoiler(changelog_body)}<br>"
        if changelog_body is not None
        else ""
    )
    dl_html = (
        '<br><b>DOWNLOAD</b><br><b>Win</b>: <a href="https://f95zone.to/dl/1/win">Pixeldrain</a>'
        if include_download
        else ""
    )
    return (
        f'<!DOCTYPE html><html id="XF" data-logged-in="{flag}">'
        f"<head><title>Sample Game [{version}] | F95zone</title></head><body>"
        f'<h1 class="p-title-value">Sample Game [{version}]</h1>'
        '<article class="message message--post message-threadStarterPost">'
        f'<div class="message-body"><div class="bbWrapper">{cl_html}{dl_html}</div></div>'
        "</article></body></html>"
    )


def _lc_html(
    *,
    logged_in: bool = True,
    version: str = "0.10",
    changelog_body: str
    | None = "<b>v0.10</b><br>LC new scene.<br><b>v0.9</b><br>LC old scene.",
    include_download: bool = True,
) -> str:
    flag = "true" if logged_in else "false"
    cl_html = (
        _spoiler(changelog_body, title="Changelog")
        if changelog_body is not None
        else ""
    )
    dl_html = (
        "<br><b>DOWNLOAD</b><br><b>Win</b>: "
        '<a href="https://lewdcorner.com/masked/out?t=tok&r=1">Pixeldrain</a>'
        if include_download
        else ""
    )
    return (
        f'<!DOCTYPE html><html data-template="thread_view" data-logged-in="{flag}">'
        f'<body><h1 class="p-title-value">Sample Game [{version}] [Dev]</h1>'
        '<article class="message message--post">'
        f'<dl data-field="version"><dd>{version}</dd></dl>'
        '<article class="message-body"><div class="bbWrapper">'
        f"{cl_html}{dl_html}"
        "</div></article></article></body></html>"
    )


def _make_api() -> Api:
    database.init_db()
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    return Api()


def _add_game(
    *,
    title: str = "Test Game",
    f95_url: str = "https://f95zone.to/threads/test-game.12345/",
    lc_url: str = "",
    lc_mode: str = "",
    installed: str = "0.9",
    latest: str = "0.10",
    latest_site: str = "f95",
) -> int:
    gid = database.add_game(
        title=title,
        exe_path="/tmp/fake-game.sh",
        f95_url=f95_url,
        version=installed,
    )
    assert isinstance(gid, int)
    database.update_game(
        gid,
        {
            "lc_url": lc_url,
            "lc_mode": lc_mode,
            "latest_version": latest,
            "latest_site": latest_site,
        },
    )
    return gid


# --- Task 2.1: fetch_thread_changelog signed-out rules ---


def test_fetch_thread_changelog_f95_signed_out_returns_login_required(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    html = _f95_html(logged_in=False)
    monkeypatch.setattr(extension_bridge, "is_available", lambda site="f95": True)
    monkeypatch.setattr(scraper, "_f95_get_via_extension", lambda url: (200, html))

    res = scraper.fetch_thread_changelog(
        "https://f95zone.to/threads/12345/", site="f95"
    )
    assert res["success"] is False
    assert res["code"] == "login_required"


def test_fetch_thread_changelog_lc_signed_out_rules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    visible_html = _lc_html(logged_in=False)
    monkeypatch.setattr(
        extension_bridge,
        "fetch",
        lambda url, site="f95": extension_bridge.BridgeResponse(200, url, visible_html),
    )
    res = scraper.fetch_thread_changelog(
        "https://lewdcorner.com/threads/555/", site="lc"
    )
    assert res["success"] is True
    parsed = res["changelog"]
    assert isinstance(parsed, ParsedChangelog)
    assert parsed.entries[0]["version"] == "v0.10"

    # Signed-out LC page with messageHide -> lc_login_required.
    hidden_html = _lc_html(
        logged_in=False,
        changelog_body='<div class="messageHide">Sign in to view</div>',
    )
    monkeypatch.setattr(
        extension_bridge,
        "fetch",
        lambda url, site="f95": extension_bridge.BridgeResponse(200, url, hidden_html),
    )
    res_hidden = scraper.fetch_thread_changelog(
        "https://lewdcorner.com/threads/555/", site="lc"
    )
    assert res_hidden["success"] is False
    assert res_hidden["code"] == "lc_login_required"

    # Signed-out LC page with no visible changelog -> lc_login_required.
    empty_html = _lc_html(logged_in=False, changelog_body=None)
    monkeypatch.setattr(
        extension_bridge,
        "fetch",
        lambda url, site="f95": extension_bridge.BridgeResponse(200, url, empty_html),
    )
    res_empty = scraper.fetch_thread_changelog(
        "https://lewdcorner.com/threads/555/", site="lc"
    )
    assert res_empty["success"] is False
    assert res_empty["code"] == "lc_login_required"

    # Signed-in LC page with no changelog -> success=True, changelog=None.
    signed_in_empty = _lc_html(logged_in=True, changelog_body=None)
    monkeypatch.setattr(
        extension_bridge,
        "fetch",
        lambda url, site="f95": extension_bridge.BridgeResponse(
            200, url, signed_in_empty
        ),
    )
    res_none = scraper.fetch_thread_changelog(
        "https://lewdcorner.com/threads/555/", site="lc"
    )
    assert res_none["success"] is True
    assert res_none["changelog"] is None


# --- Task 2.2: BuildRead passthrough & parser exception isolation ---


def test_build_picker_passes_changelog_and_survives_parser_exception(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    api = _make_api()
    gid = _add_game()
    secret_text = "SECRET_ADULT_POST_TEXT_MUST_NOT_LOG"
    html = _f95_html(
        logged_in=True,
        changelog_body=f"<b>v0.10</b><br>{secret_text}<br><b>v0.9</b><br>Old",
    )
    monkeypatch.setattr(extension_bridge, "is_available", lambda site="f95": True)
    monkeypatch.setattr(scraper, "_f95_get_via_extension", lambda url: (200, html))

    res = api.get_update_download_links(gid, "f95")
    assert res["success"] is True
    assert len(cast(list[object], res["builds"])) == 1
    cl = cast(dict[str, object], res["changelog"])
    assert cl is not None
    assert cast(list[dict[str, str]], cl["shown"]) == [
        {"version": "v0.10", "text": secret_text}
    ]

    # Now make parse_changelog blow up with an error containing post text;
    # builds must still succeed and logs must contain no post text.
    import core.changelog as cl_mod

    def boom(_html: str, *, site: str = "f95") -> ParsedChangelog | None:
        raise RuntimeError(f"boom with {secret_text}")

    monkeypatch.setattr(cl_mod, "parse_changelog", boom)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="wlib.scraper"):
        res_err = api.get_update_download_links(gid, "f95")

    assert res_err["success"] is True
    assert len(cast(list[object], res_err["builds"])) == 1
    assert res_err["changelog"] is None
    joined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "12345" in joined_logs
    assert "RuntimeError" in joined_logs
    assert secret_text not in joined_logs


def test_build_picker_survives_a_failed_changelog_selection(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    api = _make_api()
    gid = _add_game()
    html = _f95_html(logged_in=True, changelog_body="<b>v0.10</b><br>SECRET_TEXT")
    monkeypatch.setattr(extension_bridge, "is_available", lambda site="f95": True)
    monkeypatch.setattr(scraper, "_f95_get_via_extension", lambda url: (200, html))

    def boom(*_args: object) -> object:
        raise RuntimeError("boom with SECRET_TEXT")

    monkeypatch.setattr("core.update_downloads.select_changelog", boom)
    with caplog.at_level(logging.WARNING, logger="wlib.scraper"):
        res = api.get_update_download_links(gid, "f95")
    assert res["success"] is True
    assert len(cast(list[object], res["builds"])) == 1
    assert res["changelog"] is None
    assert "SECRET_TEXT" not in caplog.text


# --- Task 2.3: Memory cache (reuse, 30 min, 20 items, latest change, picker fill, failures) ---


def test_changelog_memory_cache_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _make_api()
    gid = _add_game(installed="0.9", latest="0.10")
    html = _f95_html(logged_in=True)
    calls = 0

    def fake_fetch(url: str, site: str = "f95") -> dict[str, object]:
        nonlocal calls
        calls += 1
        return {
            "success": True,
            "changelog": ParsedChangelog(
                entries=(
                    {"version": "v0.10", "text": "Ten"},
                    {"version": "v0.9", "text": "Nine"},
                    {"version": "v0.8", "text": "Eight"},
                ),
                split=True,
                truncated=False,
            ),
        }

    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    monkeypatch.setattr(scraper, "fetch_thread_changelog", fake_fetch)

    # 1. First read fetches; second read reuses cache.
    r1 = api.get_game_changelog(gid, "f95")
    r2 = api.get_game_changelog(gid, "f95")
    assert r1["success"] is True and r2["success"] is True
    assert calls == 1

    # 2. Changing installed version reuses cache but recalculates selection.
    database.update_game(gid, {"version": "0.8"})
    r3 = api.get_game_changelog(gid, "f95")
    assert calls == 1
    assert r3["installed"] == "0.8"
    shown = cast(
        list[dict[str, str]], cast(dict[str, object], r3["changelog"])["shown"]
    )
    assert [e["version"] for e in shown] == ["v0.10", "v0.9"]

    # 3. Changing latest_version changes the cache key and fetches again.
    database.update_game(gid, {"latest_version": "0.11"})
    _ = api.get_game_changelog(gid, "f95")
    assert calls == 2

    # 4. After 30 minutes, entry expires and fetches again.
    now[0] += CHANGELOG_CACHE_TTL_SECONDS + 1
    _ = api.get_game_changelog(gid, "f95")
    assert calls == 3

    # 5. Fill from build picker, close picker, then open changelog -> no extra fetch!
    gid2 = _add_game(
        title="Picker Game",
        f95_url="https://f95zone.to/threads/picker.22222/",
        installed="0.9",
        latest="0.10",
    )
    monkeypatch.setattr(extension_bridge, "is_available", lambda site="f95": True)
    monkeypatch.setattr(scraper, "_f95_get_via_extension", lambda url: (200, html))
    picker_res = api.get_update_download_links(gid2, "f95")
    assert picker_res["success"] is True
    _ = api.close_update_download_links(gid2)
    calls_before = calls
    cl_after_picker = api.get_game_changelog(gid2, "f95")
    assert cl_after_picker["success"] is True
    assert calls == calls_before

    # 6. 20-item limit evicts oldest entry.
    extra_ids: list[int] = []
    for idx in range(CHANGELOG_CACHE_MAX_ITEMS + 1):
        egid = _add_game(
            title=f"Bulk {idx}",
            f95_url=f"https://f95zone.to/threads/bulk.{30000 + idx}/",
            installed="0.9",
            latest="0.10",
        )
        extra_ids.append(egid)
        _ = api.get_game_changelog(egid, "f95")
    before_evicted = calls
    # First of the 21 extra items was evicted; reading it again must re-fetch.
    _ = api.get_game_changelog(extra_ids[0], "f95")
    assert calls == before_evicted + 1

    # 7. Failures are NOT cached.
    fail_gid = _add_game(
        title="Fail Game",
        f95_url="https://f95zone.to/threads/fail.44444/",
    )
    fail_calls = 0

    def fail_then_ok(url: str, site: str = "f95") -> dict[str, object]:
        nonlocal fail_calls
        fail_calls += 1
        if fail_calls == 1:
            return {
                "success": False,
                "code": "extension_unavailable",
                "error": "No ext",
            }
        return {"success": True, "changelog": None}

    monkeypatch.setattr(scraper, "fetch_thread_changelog", fail_then_ok)
    f1 = api.get_game_changelog(fail_gid, "f95")
    f2 = api.get_game_changelog(fail_gid, "f95")
    assert f1["success"] is False
    assert f2["success"] is True
    assert f2["changelog"] is None
    assert fail_calls == 2


# --- Task 2.4: get_game_changelog input validation, network gate, update check ---


def test_get_game_changelog_validation_and_network_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _make_api()
    gid = _add_game(
        f95_url="https://f95zone.to/threads/one.77777/",
        lc_url="",
    )

    # Wrong game IDs.
    for bad_id in ("abc", None, True, -5, 999999):
        res = api.get_game_changelog(bad_id, "f95")
        assert res["success"] is False

    # Wrong sites.
    for bad_site in ("", "dlsite", "ryuugames", 123, None):
        res = api.get_game_changelog(gid, bad_site)
        assert res["success"] is False
        assert res["code"] == "invalid_site"

    # Site the game does not use.
    res_no_lc = api.get_game_changelog(gid, "lc")
    assert res_no_lc["success"] is False
    assert res_no_lc["code"] == "no_thread"

    # Turned-off site.
    database.update_setting("sources_off", '["f95"]')
    from core import source_choices

    _ = source_choices.load_policy()
    fetch_called = False

    def fail_if_called(*_args: object, **_kwargs: object) -> dict[str, object]:
        nonlocal fetch_called
        fetch_called = True
        return {"success": True, "changelog": None}

    monkeypatch.setattr(scraper, "fetch_thread_changelog", fail_if_called)
    res_off = api.get_game_changelog(gid, "f95")
    assert res_off["success"] is False
    assert res_off["error_code"] == "provider_disabled"
    assert not fetch_called

    # Re-enable F95, turn on Local only.
    database.update_setting("sources_off", "[]")
    database.update_setting("local_only", "true")
    _ = source_choices.load_policy()

    res_local = api.get_game_changelog(gid, "f95")
    assert res_local["success"] is False
    assert res_local["error_code"] == "local_only_confirm"
    assert not fetch_called

    # With one-time permit -> allowed!
    res_permit = api.get_game_changelog(gid, "f95", allow_network_once=True)
    assert res_permit["success"] is True
    assert fetch_called is True

    # Turn off Local only for extension & rate limit tests.
    database.update_setting("local_only", "false")
    _ = source_choices.load_policy()


def test_get_game_changelog_no_extension_and_rate_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _make_api()
    gid = _add_game(f95_url="https://f95zone.to/threads/ext.88888/")

    # No extension connected.
    monkeypatch.setattr(extension_bridge, "is_available", lambda site="f95": False)
    res_no_ext = api.get_game_changelog(gid, "f95")
    assert res_no_ext["success"] is False
    assert res_no_ext["code"] == "extension_unavailable"

    # Rate limit cooldown.
    monkeypatch.setattr(extension_bridge, "is_available", lambda site="f95": True)
    monkeypatch.setattr(scraper, "_f95_cooldown_until", time.monotonic() + 30.0)
    res_rl = api.get_game_changelog(gid, "f95")
    assert res_rl["success"] is False
    assert res_rl["code"] == "rate_limited"


def test_update_check_sends_no_changelog_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _make_api()
    gid = _add_game(
        f95_url="https://f95zone.to/threads/upd.99999/",
        installed="0.9",
        latest="0.9",
    )
    changelog_calls = 0

    def spy_changelog(*_args: object, **_kwargs: object) -> dict[str, object]:
        nonlocal changelog_calls
        changelog_calls += 1
        return {"success": True, "changelog": None}

    monkeypatch.setattr(scraper, "fetch_thread_changelog", spy_changelog)
    monkeypatch.setattr(
        scraper.Scraper,
        "get_thread_version",
        lambda self, url, include_metadata=False: {"success": True, "version": "0.10"},
    )
    res = api.check_game_for_updates(gid)
    assert res["success"] is True
    assert changelog_calls == 0

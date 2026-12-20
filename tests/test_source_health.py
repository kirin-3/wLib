# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for core.sources.health classification, accumulator, and pending rules."""

from __future__ import annotations

import pytest

from core.sources.health import CheckHealth, classify_failure, next_pending


@pytest.mark.parametrize(
    ("site", "code", "http_status", "browser_fallback", "expected"),
    [
        # cooldown
        ("f95", "rate_limited", None, None, "cooldown"),
        ("f95", "", 429, None, "cooldown"),
        ("vndb", "rate_limited", None, None, "cooldown"),
        ("steam", "refused", 429, None, "cooldown"),
        # browser_check
        ("f95", "blocked", None, None, "browser_check"),
        ("lc", "blocked", None, None, "browser_check"),
        ("f95", "scraper_error", 403, None, "browser_check"),
        ("steam", "refused", 403, None, "browser_check"),
        # extension_required
        ("f95", "blocked", None, "unavailable", "extension_required"),
        ("lc", "lc_extension_unavailable", None, None, "extension_required"),
        # sign_in_required
        ("lc", "lc_login_required", None, None, "sign_in_required"),
        ("f95", "login_required", None, "logged_out", "sign_in_required"),
        # unreachable
        ("f95", "navigation_timeout", None, None, "unreachable"),
        ("f95", "timeout", None, None, "unreachable"),
        ("f95", "dns_error", None, None, "unreachable"),
        ("f95", "connection_error", None, None, "unreachable"),
        ("f95", "tls_error", None, None, "unreachable"),
        ("f95", "scraper_error", None, None, "unreachable"),
        ("ryuugames", "ryuugames_unreachable", None, None, "unreachable"),
        ("vndb", "vndb_error", None, None, "unreachable"),
        ("steam", "steam_error", None, None, "unreachable"),
        # server_error
        ("f95", "server_error", None, None, "server_error"),
        ("f95", "", 500, None, "server_error"),
        ("f95", "scraper_error", 503, None, "server_error"),
        ("vndb", "vndb_error", 502, None, "server_error"),
        # game failures -> None
        ("f95", "not_found", None, None, None),
        ("f95", "extract_failed", None, None, None),
        ("lc", "lc_extract_failed", None, None, None),
        ("f95", "login_required", None, None, None),
        ("lc", "lc_plus_required", None, None, None),
        ("f95", "db_write_failed", None, None, None),
        ("f95", "no_version_source", None, None, None),
        # skipped providers -> None
        ("vndb", "disabled", None, None, None),
        ("steam", "local_only", None, None, None),
        ("f95", "setup_pending", None, None, None),
        # unknown code -> game failure (None)
        ("f95", "brand_new_weird_code", None, None, None),
        ("lc", "", None, None, None),
    ],
)
def test_classify_failure_d2_table(
    site: str,
    code: str,
    http_status: int | None,
    browser_fallback: str | None,
    expected: str | None,
):
    assert (
        classify_failure(
            site,
            code,
            http_status=http_status,
            browser_fallback=browser_fallback,
        )
        == expected
    )


def test_check_health_failure_then_success_clears_recorded_failure_but_keeps_summary():
    health = CheckHealth()
    health.record_failure(
        "f95",
        "versions",
        "cooldown",
        [10, 11, 12],
        code="rate_limited",
        retry_at="2026-12-20T21:00:00Z",
    )
    health.record_success("f95", "versions")

    summary = health.source_failures()
    assert len(summary) == 1
    assert summary[0] == {
        "site": "f95",
        "operation": "versions",
        "state": "cooldown",
        "code": "rate_limited",
        "game_ids": [10, 11, 12],
        "retry_at": "2026-12-20T21:00:00Z",
        "ended_failed": False,
    }

    outcomes = health.outcomes(at="2026-12-20T20:59:00Z")
    assert outcomes == [
        {
            "site": "f95",
            "operation": "versions",
            "state": "",
            "code": "",
            "retry_at": "",
            "game_ids": [],
            "at": "2026-12-20T20:59:00Z",
        }
    ]


def test_check_health_persists_failure_when_check_ends_failed():
    health = CheckHealth()
    health.record_failure(
        "f95",
        "versions",
        "cooldown",
        [1, 2],
        code="rate_limited",
        retry_at="2026-12-20T21:05:00Z",
    )
    health.record_failure(
        "f95",
        "versions",
        "cooldown",
        [2, 3],
        code="rate_limited",
        retry_at="2026-12-20T21:06:00Z",
    )

    outcomes = health.outcomes(at="2026-12-20T21:00:00Z")
    assert outcomes == [
        {
            "site": "f95",
            "operation": "versions",
            "state": "cooldown",
            "code": "rate_limited",
            "retry_at": "2026-12-20T21:06:00Z",
            "game_ids": [1, 2, 3],
            "at": "2026-12-20T21:00:00Z",
        }
    ]


def test_next_pending_rules():
    # First failure in a bulk check sets pending.
    assert next_pending(None, "cooldown", bulk=True) is True
    assert next_pending({"state": "", "pending": False}, "cooldown", bulk=True) is True

    # Same failure again after being seen stays False.
    seen_same = {
        "state": "cooldown",
        "last_failed_at": "2026-12-20T10:00:00Z",
        "last_success_at": "2026-12-19T10:00:00Z",
        "pending": False,
    }
    assert next_pending(seen_same, "cooldown", bulk=True) is False

    # Same failure again while still unseen keeps True.
    unseen_same = {**seen_same, "pending": True}
    assert next_pending(unseen_same, "cooldown", bulk=True) is True

    # Changed state sets pending.
    assert next_pending(seen_same, "browser_check", bulk=True) is True

    # A success after the previous failure sets pending again.
    succeeded_between = {
        "state": "cooldown",
        "last_failed_at": "2026-12-20T10:00:00Z",
        "last_success_at": "2026-12-20T12:00:00Z",
        "pending": False,
    }
    assert next_pending(succeeded_between, "cooldown", bulk=True) is True

    # Single-game check never sets pending and never clears it.
    assert next_pending(None, "cooldown", bulk=False) is False
    assert next_pending(seen_same, "browser_check", bulk=False) is False
    assert next_pending(unseen_same, "browser_check", bulk=False) is True

# SPDX-License-Identifier: GPL-3.0-or-later
"""Provider failure classification, per-check health accumulator, and pending rule."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal, TypedDict

from core.sources.base import builtin_provider_order

type HealthState = Literal[
    "cooldown",
    "sign_in_required",
    "extension_required",
    "browser_check",
    "unreachable",
    "server_error",
]
type HealthOperation = Literal["versions", "values"]

HEALTH_STATES: tuple[HealthState, ...] = (
    "cooldown",
    "sign_in_required",
    "extension_required",
    "browser_check",
    "unreachable",
    "server_error",
)

HEALTH_OPERATIONS: tuple[HealthOperation, ...] = ("versions", "values")

_SKIPPED_CODES: frozenset[str] = frozenset(
    {
        "disabled",
        "site_disabled",
        "local_only",
        "setup_pending",
        "network_blocked",
        "network_unconfirmed",
    }
)

_GAME_FAILURE_CODES: frozenset[str] = frozenset(
    {
        "not_found",
        "extract_failed",
        "lc_extract_failed",
        "lc_plus_required",
        "db_write_failed",
        "no_version_source",
        "invalid_url",
    }
)

_UNREACHABLE_CODES: frozenset[str] = frozenset(
    {
        "navigation_timeout",
        "timeout",
        "dns_error",
        "connection_error",
        "tls_error",
        "ssl_error",
        "network_error",
        "scraper_error",
        "ryuugames_unreachable",
        "vndb_error",
        "vndb_unreachable",
        "steam_error",
        "read_error",
    }
)


class CheckSourceFailure(TypedDict):
    """Per-site provider failure summary returned by `get_update_status()`."""

    site: str
    operation: str
    state: HealthState
    code: str
    game_ids: list[int]
    retry_at: str
    ended_failed: bool


class RecordedOutcome(TypedDict):
    """One `(site, operation)` outcome to persist at the end of a check."""

    site: str
    operation: str
    state: str
    code: str
    retry_at: str
    game_ids: list[int]
    at: str


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_utc(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def classify_failure(
    site: str,
    code: str = "",
    http_status: int | None = None,
    browser_fallback: str | None = None,
) -> HealthState | None:
    """Classify an update-check failure as a provider state or `None` (game failure).

    Unknown codes return `None` so a new per-game code never makes a false
    provider banner. Skipped providers (`disabled`, `local_only`, etc.) also
    return `None`.
    """
    site_key = str(site or "").strip().lower()
    code_key = str(code or "").strip().lower()
    fallback_key = str(browser_fallback or "").strip().lower()

    if code_key in _SKIPPED_CODES:
        return None

    if code_key == "login_required":
        if site_key == "f95" and fallback_key == "logged_out":
            return "sign_in_required"
        return None

    if code_key in _GAME_FAILURE_CODES:
        return None

    if code_key in {"lc_extension_unavailable", "extension_unavailable"}:
        return "extension_required"

    if code_key == "blocked" and fallback_key == "unavailable":
        return "extension_required"

    if code_key == "lc_login_required":
        return "sign_in_required"

    if site_key == "f95" and fallback_key == "logged_out":
        return "sign_in_required"

    if code_key == "rate_limited" or http_status == 429:
        return "cooldown"

    if code_key == "blocked":
        return "browser_check"

    if http_status == 403 and site_key in {"f95", "steam"}:
        return "browser_check"

    if code_key == "server_error" or (
        http_status is not None and 500 <= http_status <= 599
    ):
        return "server_error"

    if code_key in _UNREACHABLE_CODES:
        if http_status is not None and 400 <= http_status < 500:
            return None
        return "unreachable"

    return None


def is_new_failure(
    prev_state: str,
    prev_last_failed_at: str,
    prev_last_success_at: str,
    new_state: str,
) -> bool:
    """Whether `new_state` counts as a new failure for the navigation dot (D5)."""
    if not prev_state or prev_state != new_state:
        return True
    if not prev_last_success_at:
        return False
    if not prev_last_failed_at:
        return True
    success_dt = _parse_utc(prev_last_success_at)
    failed_dt = _parse_utc(prev_last_failed_at)
    if success_dt is not None and failed_dt is not None:
        return success_dt > failed_dt
    return prev_last_success_at > prev_last_failed_at


def next_pending(
    previous: Mapping[str, object] | None,
    new_state: str,
    *,
    bulk: bool,
) -> bool:
    """Compute the `pending` flag for a failure write (design D5).

    A single-game check (`bulk=False`) never sets `pending` to True and never
    clears an existing True value.
    """
    prev_pending = bool(previous.get("pending")) if previous else False
    if not new_state:
        return False
    if not bulk:
        return prev_pending
    if not previous:
        return True
    prev_state = str(previous.get("state") or "")
    prev_last_failed = str(previous.get("last_failed_at") or "")
    prev_last_success = str(previous.get("last_success_at") or "")
    if is_new_failure(prev_state, prev_last_failed, prev_last_success, new_state):
        return True
    return prev_pending


@dataclass
class _Entry:
    site: str
    operation: HealthOperation
    game_ids: list[int] = field(default_factory=list)
    _game_id_set: set[int] = field(default_factory=set)
    last_failure_state: HealthState | None = None
    last_failure_code: str = ""
    last_retry_at: str = ""
    ended_failed: bool = False
    had_outcome: bool = False

    def add_failure(
        self,
        state: HealthState,
        game_ids: Iterable[int],
        *,
        code: str = "",
        retry_at: str = "",
    ) -> None:
        self.had_outcome = True
        self.ended_failed = True
        self.last_failure_state = state
        self.last_failure_code = code
        if retry_at:
            self.last_retry_at = retry_at
        elif state != "cooldown":
            self.last_retry_at = ""
        for gid in game_ids:
            if gid > 0 and gid not in self._game_id_set:
                self._game_id_set.add(gid)
                self.game_ids.append(gid)

    def add_success(self) -> None:
        self.had_outcome = True
        self.ended_failed = False


class CheckHealth:
    """In-memory accumulator of provider outcomes for one update check (D1, D3)."""

    def __init__(self) -> None:
        self._entries: dict[tuple[str, HealthOperation], _Entry] = {}

    def _entry(self, site: str, operation: HealthOperation) -> _Entry:
        site_key = str(site or "").strip().lower()
        key = (site_key, operation)
        entry = self._entries.get(key)
        if entry is None:
            entry = _Entry(site=site_key, operation=operation)
            self._entries[key] = entry
        return entry

    def record_failure(
        self,
        site: str,
        operation: HealthOperation,
        state: HealthState,
        game_ids: Sequence[int] = (),
        *,
        code: str = "",
        retry_at: str = "",
    ) -> None:
        site_key = str(site or "").strip().lower()
        if not site_key:
            return
        self._entry(site_key, operation).add_failure(
            state, game_ids, code=code, retry_at=retry_at
        )

    def record_success(self, site: str, operation: HealthOperation) -> None:
        site_key = str(site or "").strip().lower()
        if not site_key:
            return
        self._entry(site_key, operation).add_success()

    def source_failures(self) -> list[CheckSourceFailure]:
        """Per-site provider failures seen in this check, for `get_update_status()`."""
        by_site: dict[str, CheckSourceFailure] = {}
        for entry in self._entries.values():
            if entry.last_failure_state is None:
                continue
            existing = by_site.get(entry.site)
            if existing is None:
                by_site[entry.site] = {
                    "site": entry.site,
                    "operation": entry.operation,
                    "state": entry.last_failure_state,
                    "code": entry.last_failure_code,
                    "game_ids": list(entry.game_ids),
                    "retry_at": entry.last_retry_at,
                    "ended_failed": entry.ended_failed,
                }
                continue
            seen = set(existing["game_ids"])
            for gid in entry.game_ids:
                if gid not in seen:
                    seen.add(gid)
                    existing["game_ids"].append(gid)
            if entry.ended_failed and not existing["ended_failed"]:
                existing["state"] = entry.last_failure_state
                existing["code"] = entry.last_failure_code
                existing["operation"] = entry.operation
                existing["retry_at"] = entry.last_retry_at
                existing["ended_failed"] = True
            elif entry.ended_failed == existing["ended_failed"] and entry.last_retry_at:
                existing["retry_at"] = entry.last_retry_at
        return sorted(
            by_site.values(), key=lambda item: builtin_provider_order(item["site"])
        )

    def outcomes(self, *, at: str = "") -> list[RecordedOutcome]:
        """Final per `(site, operation)` outcomes to write to `source_health`."""
        now = at or utc_now_iso()
        results: list[RecordedOutcome] = []
        for entry in self._entries.values():
            if not entry.had_outcome:
                continue
            if entry.ended_failed and entry.last_failure_state is not None:
                results.append(
                    {
                        "site": entry.site,
                        "operation": entry.operation,
                        "state": entry.last_failure_state,
                        "code": entry.last_failure_code,
                        "retry_at": entry.last_retry_at,
                        "game_ids": list(entry.game_ids),
                        "at": now,
                    }
                )
            else:
                results.append(
                    {
                        "site": entry.site,
                        "operation": entry.operation,
                        "state": "",
                        "code": "",
                        "retry_at": "",
                        "game_ids": [],
                        "at": now,
                    }
                )
        results.sort(
            key=lambda item: (builtin_provider_order(item["site"]), item["operation"])
        )
        return results

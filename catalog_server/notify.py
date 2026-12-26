# SPDX-License-Identifier: GPL-3.0-or-later
"""Discord webhook messages: a report after each publish (or publish attempt),
and an alert at once when F95 stops the thread reads with /quick-check/.

The daemon sends one report per publish, built from the cycle's run record:
all steps since the previous publish. The report gives each step's new,
removed and total rows, the requests it sent, and every problem: failed or
rate-limited steps, lost logins, steps skipped for a missing cookie, removals
held for the operator, a refused publish, an error that ended the publish, the tag map rows (DLsite
and VNDB) that this publish's map check changed or dropped, an unreadable map
file, and problems with the VNDB tag tree.
"""

import json
import logging
import time
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import cast

from core.catalog_format import MANIFEST_SNAPSHOT, SNAPSHOT_PATH, SNAPSHOT_SIZE

from .config import USER_AGENT
from .net import PauseEvent, Request, Transport, urllib_transport
from .runner import RunResult, SourceResult
from .sources.f95_threads import NO_LOGIN as F95_NO_LOGIN
from .sources.f95_threads import QUICK_CHECK_REASON
from .sources.lc import NO_LOGIN as LC_NO_LOGIN

log = logging.getLogger("catalog_server.notify")

COLOR_OK = 0x2ECC71
COLOR_WARNING = 0xE67E22
COLOR_FAILED = 0xE74C3C

# Discord's limits are 1024 characters per field value and 4096 per description.
_FIELD_LIMIT = 1024
_DETAIL_LIMIT = 300

# An alert has no later copy like a report, so a failed send is tried again.
ALERT_ATTEMPTS = 3
ALERT_RETRY_SECONDS = 10.0

_LOGIN_TEXTS = (F95_NO_LOGIN, LC_NO_LOGIN)


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _is_login_problem(outcome: SourceResult) -> bool:
    return any(text in (outcome.detail or "") for text in _LOGIN_TEXTS)


def _duration(start: str, end: str) -> str:
    try:
        seconds = int(
            (
                datetime.fromisoformat(end) - datetime.fromisoformat(start)
            ).total_seconds()
        )
    except ValueError:
        return "?"
    hours, rest = divmod(max(seconds, 0), 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}h {minutes}m" if hours else f"{minutes}m {seconds}s"


def _step_line(name: str, outcome: SourceResult, is_source: bool) -> str:
    if is_source:
        counts = f"+{outcome.added:,} new · −{outcome.removed:,} removed · {outcome.total:,} total"
    else:
        counts = f"{outcome.rows:,} pages read · {outcome.total:,} total"
    sweep = " · sweep done" if outcome.sweep_completed else ""
    return f"**{name}** ({outcome.status}): {counts} · {outcome.requests:,} req{sweep}"


def build_report(
    result: RunResult,
    *,
    sources: frozenset[str],
    skipped: Mapping[str, str],
) -> dict[str, object]:
    """The webhook payload. `sources` are the steps with their own rows (not
    detail steps); `skipped` maps steps left out of the run to the reason."""
    problems: list[str] = []
    notes: list[str] = []
    # First, so a long list of other problems never cuts them off.
    for name, count in result.held_removals.items():
        problems.append(
            f"**{name}** holds the removal of {count:,} entries. If they are really "
            + f"gone: `python -m catalog_server accept-removals {name}`"
        )
    for name, outcome in result.sources.items():
        detail = _cut(outcome.detail or "", _DETAIL_LIMIT)
        if outcome.status == "ok":
            continue
        if _is_login_problem(outcome):
            problems.append(f"🔑 **{name}** lost its login: {detail}")
        elif outcome.status == "budget":
            notes.append(f"{name}: {detail}")
        else:
            problems.append(f"**{name}** {outcome.status}: {detail}")
    for name, reason in skipped.items():
        problems.append(f"🔑 **{name}** skipped: {reason}")
    if result.publish_refused:
        problems.append(f"Publish refused: {result.publish_refused}")
    if result.error:
        problems.append(f"Run failed: {_cut(result.error, _DETAIL_LIMIT)}")
    tag_map = result.tag_map
    map_issues = (
        [
            ("File", tag_map.file_problem.splitlines()),
            ("Changed", tag_map.changed),
            ("Dropped", tag_map.dropped),
            ("Warnings", tag_map.warnings),
        ]
        if tag_map
        else []
    )
    map_issues = [(action, rows) for action, rows in map_issues if rows]
    if map_issues:
        problems.append("The tag map has problems. See the tag map field.")

    published = result.manifest is not None
    if not published:
        title, color = "Catalog not published", COLOR_FAILED
    elif problems:
        title, color = "Catalog published, with problems", COLOR_WARNING
    else:
        title, color = "Catalog published", COLOR_OK

    lines = [
        f"Run #{result.run_id} · {_duration(result.started_at, result.finished_at)}"
    ]
    if result.manifest is not None:
        snapshot = result.manifest.get(MANIFEST_SNAPSHOT)
        if isinstance(snapshot, dict):
            info = cast(dict[str, object], snapshot)
            path = info.get(SNAPSHOT_PATH)
            size = info.get(SNAPSHOT_SIZE)
            megabytes = f" ({size / 1_000_000:.1f} MB)" if isinstance(size, int) else ""
            lines.append(f"Snapshot `{path}`{megabytes}")
    if result.links is not None:
        lines.append(f"Links: {result.links:,}")

    steps = [
        _step_line(name, outcome, name in sources)
        for name, outcome in result.sources.items()
    ]
    fields: list[dict[str, object]] = [
        {
            "name": "Sources",
            "value": _cut("\n".join(steps) or "No sources ran.", _FIELD_LIMIT),
        },
        {
            "name": "Problems",
            "value": _cut("\n".join(problems) or "None.", _FIELD_LIMIT),
        },
    ]
    if notes:
        fields.append({"name": "Notes", "value": _cut("\n".join(notes), _FIELD_LIMIT)})
    if map_issues:
        # Each part gets an equal share, so one long list cannot hide the others.
        share = (_FIELD_LIMIT - 2 * (len(map_issues) - 1)) // len(map_issues)
        lines_by_action = [
            _cut(f"**{action} ({len(rows)})**\n" + "\n".join(rows), share)
            for action, rows in map_issues
        ]
        fields.append({"name": "Tag map", "value": "\n\n".join(lines_by_action)})
    return {
        "username": "wLib catalog",
        # Text from sites and errors must never ping anyone.
        "allowed_mentions": {"parse": []},
        "embeds": [
            {
                "title": title,
                "color": color,
                "description": "\n".join(lines),
                "fields": fields,
                "timestamp": result.finished_at or None,
            }
        ],
    }


def send_report(
    webhook: str, payload: Mapping[str, object], transport: Transport = urllib_transport
) -> bool:
    """POST the report; a failure is logged and never raised. The log never shows the URL."""
    request = Request(
        "POST",
        webhook,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        body=json.dumps(payload).encode(),
    )
    try:
        response = transport(request)
    except ConnectionError as exc:
        log.warning("the Discord report was not sent: %s", type(exc).__name__)
        return False
    if response.status >= 300:
        log.warning("Discord refused the report: HTTP %s", response.status)
        return False
    return True


def build_quick_check_alert(event: PauseEvent) -> dict[str, object]:
    """The webhook payload for F95's /quick-check/ gate."""
    until = int(event.until)
    return {
        "username": "wLib catalog",
        "allowed_mentions": {"parse": []},
        "embeds": [
            {
                "title": "F95 blocked the thread reads (/quick-check/)",
                "color": COLOR_FAILED,
                # Discord shows <t:…> in the reader's own time zone.
                "description": (
                    "F95 sent two thread pages in a row to /quick-check/. Thread reads "
                    + f"are paused until <t:{until}:f> (<t:{until}:R>). The F95 feed "
                    + "and the other sources go on."
                ),
                "fields": [
                    {
                        "name": "Thread requests",
                        "value": f"{event.sent_today:,} today (UTC) · "
                        + f"{event.sent_last_day:,} in the last 24 hours",
                    }
                ],
            }
        ],
    }


def quick_check_alert(
    webhook: str,
    transport: Transport = urllib_transport,
    sleep: Callable[[float], None] = time.sleep,
) -> Callable[[PauseEvent], None]:
    """A `Pacer.on_pause` that posts to Discord when /quick-check/ is the reason."""

    def alert(event: PauseEvent) -> None:
        if event.reason != QUICK_CHECK_REASON:
            return
        payload = build_quick_check_alert(event)
        for attempt in range(ALERT_ATTEMPTS):
            if attempt:
                sleep(ALERT_RETRY_SECONDS)
            if send_report(webhook, payload, transport):
                return

    return alert

# SPDX-License-Identifier: GPL-3.0-or-later
"""Until when the user has seen the games of the catalog.

A game is new on the Discover page when the catalog added it after the seen
date. Two settings hold a date each:

- `discover_seen_until`: from "Mark all as seen". Exports, backups and sync
  carry it with the general settings.
- `discover_seen_start`: the start date of this device. It never leaves the
  device: a fresh install would else send today's date to the other devices
  and clear their lists.

All dates are UTC times as the catalog builder writes them
(`2026-12-25T06:00:22Z`), so text order is time order. This module is pure: the
index, the database, the backup import and the bridge call it with values.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
# How far in the future the date of a file may be: clocks differ a little.
FUTURE = timedelta(days=1)


def parse(raw: object) -> str:
    """A time in the format of the catalog builder, else ""."""
    if not isinstance(raw, str):
        return ""
    text = raw.strip()
    if not _TIME.fullmatch(text):
        return ""
    try:
        _ = datetime.fromisoformat(text)
    except ValueError:
        return ""
    return text


def effective(until: object, start: object, newest: object) -> str:
    """The seen date that counts: games added after it are new.

    The user's own date wins, also when it is older than the start date.
    Without any date nothing is new (`newest`: the newest date of the index).
    """
    return parse(until) or parse(start) or parse(newest)


def later(local: object, incoming: object, now: datetime) -> str:
    """The import rule: the later date, or "" when there is none.

    An unreadable incoming date, or one more than a day after `now`, says
    nothing: it would hide every new game on all devices.
    """
    mine, theirs = parse(local), parse(incoming)
    latest = (now.astimezone(UTC) + FUTURE).strftime("%Y-%m-%dT%H:%M:%SZ")
    return mine if theirs > latest else max(mine, theirs)

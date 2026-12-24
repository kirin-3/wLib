# SPDX-License-Identifier: GPL-3.0-or-later
"""How often wLib checks the library for game updates by itself.

wLib 2.0.0 and older know only `weekly`, `monthly` and `off` in the synced
setting `auto_update_check`, and never check by themselves with another value
there. So the choice has its own synced key, and the old key always holds a
value they know. The new key counts only while the old one still has the value
that belongs to it: if not, an older wLib or an old backup changed the old key,
and the old key wins (change all-day-tray, design D3).

`catalog` ("Catalog only") starts no check: updates come only from the game
catalog (core/catalog_updates.py). Older versions get `off` for it. Every
choice except `off` compares the catalog with the library.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

FREQUENCY_SETTING = "auto_update_check_frequency"
LEGACY_FREQUENCY_SETTING = "auto_update_check"
LAST_CHECK_SETTING = "last_update_check"
# When a full check last worked, however it ended: the hour before the next
# automatic one counts from here, also after a restart. Device-local, like
# `last_update_check`.
LAST_TRY_SETTING = "last_update_check_try"
# How that check ended: the number of failures in a row, or CANCELLED when the
# user stopped an automatic one. Device-local.
FAILURES_SETTING = "last_update_check_failures"
CANCELLED = "cancelled"

Frequency = Literal["start", "daily", "weekly", "monthly", "catalog", "off"]
FREQUENCIES: tuple[Frequency, ...] = (
    "start",
    "daily",
    "weekly",
    "monthly",
    "catalog",
    "off",
)
DEFAULT_FREQUENCY: Frequency = "weekly"
_LEGACY: tuple[Frequency, ...] = ("weekly", "monthly", "off")


def parse_frequency(value: object) -> Frequency | None:
    text = value.strip().lower() if isinstance(value, str) else ""
    return next((known for known in FREQUENCIES if known == text), None)


def legacy_frequency(frequency: Frequency) -> Frequency:
    """The value that older versions get for `frequency`."""
    if frequency == "catalog":
        return "off"
    return "weekly" if frequency in ("start", "daily") else frequency


def effective_frequency(value: object, legacy: object) -> Frequency:
    """The frequency that counts, from the stored values of both keys."""
    old = parse_frequency(legacy)
    if old not in _LEGACY:
        old = DEFAULT_FREQUENCY
    new = parse_frequency(value)
    if new is not None and legacy_frequency(new) == old:
        return new
    return old


def frequency_settings(frequency: Frequency) -> dict[str, str]:
    """Both keys for `frequency`; always write them together."""
    return {
        FREQUENCY_SETTING: frequency,
        LEGACY_FREQUENCY_SETTING: legacy_frequency(frequency),
    }


def parse_moment(value: object) -> float | None:
    """A stored time as seconds since the epoch; an old one has no offset and
    is local time."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def read_frequency() -> Frequency:
    from core.database import get_setting

    return effective_frequency(
        get_setting(FREQUENCY_SETTING), get_setting(LEGACY_FREQUENCY_SETTING)
    )

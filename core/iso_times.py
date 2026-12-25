# SPDX-License-Identifier: GPL-3.0-or-later
"""Stored times: local time with its UTC offset."""

from __future__ import annotations

from datetime import datetime


def local_now_iso() -> str:
    """Local time with its UTC offset, so synced times read the same anywhere."""
    return datetime.now().astimezone().isoformat()


def with_local_offset(value: object) -> object:
    """Add this device's offset to a stored time written without one."""
    if not isinstance(value, str) or not value.strip():
        return value
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return value
    if moment.tzinfo is not None:
        return value
    return moment.astimezone().isoformat()

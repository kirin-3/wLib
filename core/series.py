# SPDX-License-Identifier: GPL-3.0-or-later
"""Series name and position rules (library-features, design decision 1).

A game is in one series (a free name of 1 to 80 characters) or in none
(`''`). Its position is a free label of up to 20 characters. The names are
the distinct `games.series` values; there is no registry.
"""

from __future__ import annotations

from core.messages import msg

SERIES_NAME_MAX = 80
SERIES_ORDER_MAX = 20


class SeriesError(ValueError):
    """A series name or position the rules refuse."""


def clean_series_text(value: str) -> str:
    """Whitespace collapsed and control characters removed. The UI's "No
    series" filter value starts with a NUL, so it is never a series name."""
    printable = "".join(
        " " if ch.isspace() else ch for ch in value if ch.isprintable() or ch.isspace()
    )
    return " ".join(printable.split())


def normalize_series_name(value: object) -> str:
    """The stored form of a series name: trimmed, `''` for no series."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise SeriesError(msg("internal.series.series_name_must_text"))
    name = clean_series_text(value)
    if len(name) > SERIES_NAME_MAX:
        raise SeriesError(
            msg("library.series.series_name_is_too_long", max=SERIES_NAME_MAX)
        )
    return name


def normalize_series_order(value: object) -> str:
    """The stored form of a position label: trimmed, `''` for none."""
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        raise SeriesError(msg("internal.series.position_must_text"))
    label = value.strip()
    if len(label) > SERIES_ORDER_MAX:
        raise SeriesError(
            msg("library.series.position_is_too_long_characters", max=SERIES_ORDER_MAX)
        )
    return label

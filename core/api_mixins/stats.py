# SPDX-License-Identifier: GPL-3.0-or-later
"""PyWebView bridge methods of the Stats page.

`core/play_stats.py` works the numbers out. While Stats is off, nothing is
read; forgetting works then too, because the question that turns Stats off
offers it.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import MAXYEAR, MINYEAR, datetime

from core import database
from core.api_mixins.base import ApiBase
from core.messages import msg
from core.play_history import STATS_SETTING, enabled_value, valid_uid
from core.play_stats import ALL_TIME, Period, play_stats

_log = logging.getLogger("wlib.stats")


def _error(code: str, error: str) -> dict[str, object]:
    return {"success": False, "error": error, "error_code": code}


def _whole(value: object, first: int, last: int) -> int | None:
    """A whole number in a range; JavaScript numbers can arrive as 2027.0."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if first <= value <= last else None


def _period(kind: object, year: object, month: object) -> Period | None:
    if kind == "all":
        return ALL_TIME
    wanted_year = _whole(year, MINYEAR, MAXYEAR)
    if wanted_year is None:
        return None
    if kind == "year":
        return Period("year", wanted_year)
    wanted_month = _whole(month, 1, 12)
    if kind != "month" or wanted_month is None:
        return None
    return Period("month", wanted_year, wanted_month)


class StatsMixin(ApiBase):
    def get_play_stats(
        self, kind: object = "all", year: object = 0, month: object = 0
    ) -> dict[str, object]:
        """The numbers of a month, a year or all time."""
        if not enabled_value(database.get_setting(STATS_SETTING)):
            return _error("stats_off", msg("stats.message.stats_turned_off"))
        period = _period(kind, year, month)
        if period is None:
            return _error(
                "bad_period", msg("stats.message.choose_month_year_or_all_time")
            )
        try:
            records = database.get_stats_records()
        except sqlite3.Error as exc:
            _log.exception("The play history could not be read")
            return _error(
                "read_failed",
                msg("stats.message.play_history_could_not_read", reason=exc),
            )
        return {"success": True, **play_stats(records, period, datetime.now())}

    def forget_removed_game(self, uid: object) -> dict[str, object]:
        """Delete the kept play history of one removed game for good."""
        wanted = valid_uid(uid)
        try:
            found = bool(wanted) and database.forget_removed_game(wanted)
        except sqlite3.Error as exc:
            _log.exception("A kept play history could not be deleted")
            return _error(
                "write_failed",
                msg("stats.message.history_could_not_deleted", reason=exc),
            )
        if not found:
            return _error("not_found", msg("stats.message.history_already_gone"))
        return {"success": True}

    def forget_removed_games(self) -> dict[str, object]:
        """Delete the kept play history of all removed games for good."""
        try:
            count = database.forget_removed_games()
        except sqlite3.Error as exc:
            _log.exception("The kept play histories could not be deleted")
            return _error(
                "write_failed",
                msg("stats.message.histories_could_not_deleted", reason=exc),
            )
        return {"success": True, "forgotten": count}

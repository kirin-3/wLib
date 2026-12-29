# SPDX-License-Identifier: GPL-3.0-or-later
"""Marking the new games of the Discover page as seen, and the Undo.

`core/discover_seen.py` owns the date format and says which date counts. Each
write is one read-modify-write transaction, so a date that a sync brings in
between is never moved back.
"""

from __future__ import annotations

import sqlite3

from core import catalog_discover, database, discover_seen
from core.api_mixins.discover import DiscoverMixin
from core.messages import msg

_BAD_DATE = msg("internal.discover_seen.unknown_date")
_NO_DATES = msg("discover.message.game_catalog_does_not_say_when")
_SAVE_FAILED = msg("discover.message.could_not_mark_games_as_seen")
_UNDO_FAILED = msg("discover.message.could_not_bring_back_new_games")


def _failed(error: str, code: str = "") -> dict[str, object]:
    reply: dict[str, object] = {"success": False, "error": error}
    if code:
        reply["error_code"] = code
    return reply


class DiscoverSeenMixin(DiscoverMixin):
    def mark_discover_seen(self, until: object = "") -> dict[str, object]:
        """Mark every game added up to `until` as seen: `{since, previous, count}`.

        `until` is the `added.until` that the page got with its results. A
        catalog that was installed since then has newer games; they stay new.
        `previous` is the user's own date before ("" for none), for the Undo.
        `count` is the number of games marked, without the Hidden list.
        """
        wanted = discover_seen.parse(until)
        if not wanted:
            return _failed(_BAD_DATE, "invalid_date")
        if problem := self._discover_unavailable():
            return problem
        path = self.discover_index.path
        newest = catalog_discover.added_until(path)
        if not newest:
            return _failed(_NO_DATES, "no_dates")
        wanted = min(wanted, newest)
        previous = since = ""

        def rewrite(raw: str | None) -> str | None:
            nonlocal previous, since
            previous = discover_seen.parse(raw)
            since = discover_seen.effective(previous, start, newest)
            # Nothing new, or a later date came in: never move it back.
            return wanted if wanted > since else None

        try:
            start = database.get_setting(database.DISCOVER_SEEN_START_SETTING)
            # Before the write: a catalog that cannot be read marks nothing.
            count = catalog_discover.new_game_count(
                path,
                self._discover_seen_date(newest),
                wanted,
                self._discover_hidden_list(),
            )
            _ = database.modify_setting(database.DISCOVER_SEEN_UNTIL_SETTING, rewrite)
        except (sqlite3.Error, OSError) as exc:
            return _failed(str(exc) or _SAVE_FAILED)
        return {
            "success": True,
            "since": max(since, wanted),
            "previous": previous,
            "count": count,
        }

    def restore_discover_seen(
        self, until: object = "", previous: object = ""
    ) -> dict[str, object]:
        """Undo: put the date `previous` back ("" for none). Needs no catalog.

        `until` is the `since` of the mark. A later date that came in since
        then, for example from another device, stays.
        """
        marked, before = discover_seen.parse(until), discover_seen.parse(previous)
        if not marked or (previous != "" and not before) or before > marked:
            return _failed(_BAD_DATE, "invalid_date")

        def rewrite(raw: str | None) -> str | None:
            return before if discover_seen.parse(raw) == marked else None

        try:
            _ = database.modify_setting(database.DISCOVER_SEEN_UNTIL_SETTING, rewrite)
            newest = catalog_discover.added_until(self.discover_index.path)
            since = self._discover_seen_date(newest)
        except sqlite3.Error as exc:
            return _failed(str(exc) or _UNDO_FAILED)
        return {"success": True, "since": since}

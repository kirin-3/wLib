# SPDX-License-Identifier: GPL-3.0-or-later
"""The taste window of the Discover page: read, boost, ignore, reset and Undo.

`core/discover_taste.py` owns the format; the choices live in one synced
setting. Each write is one read-modify-write transaction, so two quick changes
both stay. A refused change also returns the stored choices, so the window
shows what is there now.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

from core import catalog_discover, database, discover_taste
from core.api_mixins.discover import DiscoverMixin
from core.discover_taste import Change, TasteChoices
from core.messages import msg

_READ_FAILED = msg("discover.taste.could_not_read_your_taste")
_SAVE_FAILED = msg("discover.taste.could_not_save_the_change")


def _reply(change: Callable[[TasteChoices], Change]) -> dict[str, object]:
    """Change the stored choices in one write transaction."""
    result = Change(discover_taste.empty())

    def rewrite(raw: str | None) -> str | None:
        nonlocal result
        before = discover_taste.stored(raw)
        result = change(before)
        return None if result.taste == before else discover_taste.encode(result.taste)

    try:
        _ = database.modify_setting(database.DISCOVER_TASTE_SETTING, rewrite)
    except sqlite3.Error as exc:
        return {"success": False, "error": str(exc) or _SAVE_FAILED}
    if result.error:
        return {
            "success": False,
            "error": result.error,
            "error_code": result.error_code,
            "taste": result.taste,
        }
    return {"success": True, "taste": result.taste}


class DiscoverTasteMixin(DiscoverMixin):
    def get_discover_taste(self) -> dict[str, object]:
        """`{taste, tags, games, enough}`; see `catalog_discover.taste_overview()`."""
        if problem := self._discover_unavailable():
            return problem
        try:
            taste = self._discover_taste_choices()
            overview = catalog_discover.taste_overview(
                self.discover_index.path,
                database.get_library_signals(),
                taste,
                self._discover_hidden_list(),
            )
        except (sqlite3.Error, OSError) as exc:
            return {"success": False, "error": str(exc) or _READ_FAILED}
        return {"success": True, "taste": taste, **overview}

    def set_discover_taste(
        self, tag: object = "", choice: object = ""
    ) -> dict[str, object]:
        """`choice` is `boost`, `ignore` or `normal`. Needs no catalog."""
        return _reply(lambda taste: discover_taste.set_choice(taste, tag, choice))

    def reset_discover_taste(self) -> dict[str, object]:
        """All tags back to normal; `removed` is what the Undo sends back."""
        removed = discover_taste.empty()

        def change(taste: TasteChoices) -> Change:
            nonlocal removed
            removed = taste
            return Change(discover_taste.empty())

        reply = _reply(change)
        if reply["success"]:
            reply["removed"] = removed
        return reply

    def restore_discover_taste(self, taste: object = None) -> dict[str, object]:
        """Undo of a reset. A choice made since then wins."""
        return _reply(lambda now: discover_taste.restore(now, taste))

# SPDX-License-Identifier: GPL-3.0-or-later
"""The saved searches of the Discover page: read, save, rename, delete, default.

`core/discover_searches.py` owns the format; they live in one synced setting.
Each method changes one search in one read-modify-write transaction, so a sync
or a second quick action is never written over. A refused change also returns
the stored searches, so the page shows what is there now.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

from core import database, discover_searches
from core.api_mixins.base import ApiBase
from core.discover_searches import Change, SavedSearches
from core.messages import msg

_READ_FAILED = msg("discover.saved.could_not_read_saved_searches")
_SAVE_FAILED = msg("discover.taste.could_not_save_the_change")


def _write(change: Callable[[SavedSearches], SavedSearches]) -> None:
    def rewrite(raw: str | None) -> str | None:
        before = discover_searches.stored(raw)
        after = change(before)
        return None if after == before else discover_searches.encode(after)

    _ = database.modify_setting(database.DISCOVER_SEARCHES_SETTING, rewrite)


def _reply(change: Callable[[SavedSearches], Change]) -> dict[str, object]:
    result = Change(discover_searches.empty())

    def apply(saved: SavedSearches) -> SavedSearches:
        nonlocal result
        result = change(saved)
        return result.saved

    try:
        _write(apply)
    except sqlite3.Error as exc:
        return {"success": False, "error": str(exc) or _SAVE_FAILED}
    if result.error:
        return {
            "success": False,
            "error": result.error,
            "error_code": result.error_code,
            "saved": result.saved,
        }
    return {"success": True, "saved": result.saved}


class DiscoverSearchesMixin(ApiBase):
    def get_discover_searches(self) -> dict[str, object]:
        """`{saved: {searches, default}}`; needs no catalog."""
        try:
            raw = database.get_setting(database.DISCOVER_SEARCHES_SETTING)
        except sqlite3.Error as exc:
            return {"success": False, "error": str(exc) or _READ_FAILED}
        return {"success": True, "saved": discover_searches.stored(raw)}

    def save_discover_search(
        self,
        name: object = "",
        search: object = "",
        filters: object = None,
        mode: object = "create",
    ) -> dict[str, object]:
        """`mode` is `create`, `replace` (the user agreed) or `update`."""
        return _reply(
            lambda saved: discover_searches.save(saved, name, search, filters, mode)
        )

    def rename_discover_search(
        self, name: object = "", new_name: object = ""
    ) -> dict[str, object]:
        return _reply(lambda saved: discover_searches.rename(saved, name, new_name))

    def delete_discover_search(self, name: object = "") -> dict[str, object]:
        """`{removed, index, was_default}` is what the Undo sends back."""
        removal = discover_searches.remove(discover_searches.empty(), "")

        def change(saved: SavedSearches) -> Change:
            nonlocal removal
            removal = discover_searches.remove(saved, name)
            if removal.removed is None:
                return discover_searches.not_found(saved)
            return Change(removal.saved)

        reply = _reply(change)
        if reply["success"]:
            reply |= {
                "removed": removal.removed,
                "index": removal.place,
                "was_default": removal.was_default,
            }
        return reply

    def restore_discover_search(
        self, entry: object = None, index: object = 0, was_default: object = False
    ) -> dict[str, object]:
        """Undo of a delete."""
        return _reply(
            lambda saved: discover_searches.restore(saved, entry, index, was_default)
        )

    def set_default_discover_search(self, name: object = "") -> dict[str, object]:
        """The search that Discover loads first; a blank name leaves none."""
        return _reply(lambda saved: discover_searches.set_default(saved, name))

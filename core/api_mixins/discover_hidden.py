# SPDX-License-Identifier: GPL-3.0-or-later
"""The Hidden list of the Discover page: read, hide, unhide and Undo.

`core/discover_hidden.py` owns the format; the list lives in one synced
setting. Each write is one read-modify-write transaction, so two quick hides
never lose one another.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

from core import catalog_discover, database, discover_hidden
from core.api_mixins.discover import DiscoverMixin
from core.discover_hidden import HIDDEN_KINDS, HiddenEntry, HiddenKind, HiddenList
from core.messages import msg

_UNKNOWN_GAME = msg("add.match_review.game_no_longer_in_catalog")
_BAD_KIND = msg("internal.discover_hidden.unknown_kind_of_hidden_list_entry")
_SAVE_FAILED = msg("discover.hidden.could_not_save_hidden_list")
_READ_FAILED = msg("common.message.could_not_read_catalog")


def _kind(value: object) -> HiddenKind | None:
    return next((kind for kind in HIDDEN_KINDS if kind == value), None)


def _failed(error: str, code: str = "") -> dict[str, object]:
    reply: dict[str, object] = {"success": False, "error": error}
    if code:
        reply["error_code"] = code
    return reply


def _change(change: Callable[[HiddenList], HiddenList]) -> None:
    """Rewrite the stored list in one write transaction."""

    def rewrite(raw: str | None) -> str | None:
        before = discover_hidden.stored(raw)
        after = change(before)
        return None if after == before else discover_hidden.encode(after)

    _ = database.modify_setting(database.DISCOVER_HIDDEN_SETTING, rewrite)


def _add(kind: HiddenKind, value: object) -> discover_hidden.AddResult:
    result = discover_hidden.AddResult(discover_hidden.empty(), None, False)

    def change(hidden: HiddenList) -> HiddenList:
        nonlocal result
        result = discover_hidden.add(hidden, kind, value)
        return result.hidden

    _change(change)
    return result


class DiscoverHiddenMixin(DiscoverMixin):
    def get_discover_hidden(self) -> dict[str, object]:
        """The list; needs no catalog."""
        try:
            return {"success": True, "hidden": self._discover_hidden_list()}
        except sqlite3.Error as exc:
            return _failed(
                str(exc) or msg("discover.hidden.could_not_read_hidden_list")
            )

    def hide_in_discover(
        self, kind: object = "", value: object = ""
    ) -> dict[str, object]:
        """Hide a game (`value` is its card key), a developer or a tag.

        `{hidden, entry, added, matched}`: `added` is False when the entry was
        already there, and `matched` counts the catalog games of the entry.
        """
        wanted = _kind(kind)
        if wanted is None:
            return _failed(_BAD_KIND, "invalid_kind")
        if problem := self._discover_unavailable():
            return problem
        path = self.discover_index.path
        try:
            entry: object = value
            if wanted == "game":
                card = self._discover_card(value)
                if card is None:
                    return _failed(_UNKNOWN_GAME, "unknown_game")
                entry = {
                    "title": str(card["title"]),
                    "ids": catalog_discover.own_listing_ids(card),
                }
            alone = discover_hidden.add(discover_hidden.empty(), wanted, entry)
            if not alone.added:
                return _failed(alone.error, alone.error_code)
            # Before the write: a catalog that cannot be read hides nothing.
            matched = catalog_discover.hidden_match_count(path, alone.hidden)
        except (sqlite3.Error, OSError, ValueError) as exc:
            return _failed(str(exc) or _READ_FAILED)
        try:
            result = _add(wanted, entry)
        except sqlite3.Error as exc:
            return _failed(str(exc) or _SAVE_FAILED)
        if result.error:
            return _failed(result.error, result.error_code)
        return {
            "success": True,
            "hidden": result.hidden,
            "entry": result.entry,
            "added": result.added,
            "matched": matched,
        }

    def unhide_in_discover(
        self, kind: object = "", value: object = ""
    ) -> dict[str, object]:
        """Remove an entry; for a game, `value` is one of its listing IDs.

        `{hidden, removed}`: `removed` is null when the entry was not there.
        """
        wanted = _kind(kind)
        if wanted is None:
            return _failed(_BAD_KIND, "invalid_kind")
        removed: HiddenEntry | None = None
        after = discover_hidden.empty()

        def change(hidden: HiddenList) -> HiddenList:
            nonlocal removed, after
            after, removed = discover_hidden.remove(hidden, wanted, value)
            return after

        try:
            _change(change)
        except sqlite3.Error as exc:
            return _failed(str(exc) or _SAVE_FAILED)
        return {"success": True, "hidden": after, "removed": removed}

    def restore_discover_hidden(
        self, kind: object = "", entry: object = None
    ) -> dict[str, object]:
        """Undo of a removal: put an entry back as it was. Needs no catalog."""
        wanted = _kind(kind)
        if wanted is None:
            return _failed(_BAD_KIND, "invalid_kind")
        try:
            result = _add(wanted, entry)
        except sqlite3.Error as exc:
            return _failed(str(exc) or _SAVE_FAILED)
        if result.error:
            return _failed(result.error, result.error_code)
        return {"success": True, "hidden": result.hidden, "added": result.added}

    def search_discover_developers(self, text: object = "") -> dict[str, object]:
        """Catalog developers by name, at most 50: `{name, count}` each."""
        if problem := self._discover_unavailable():
            return problem
        # A lone surrogate from the page cannot go into a query.
        query = (
            text[:200].encode("utf-8", "ignore").decode()
            if isinstance(text, str)
            else ""
        )
        try:
            developers = catalog_discover.search_developers(
                self.discover_index.path, query
            )
        except (sqlite3.Error, OSError, ValueError) as exc:
            return _failed(str(exc) or _READ_FAILED)
        return {"success": True, "developers": developers}

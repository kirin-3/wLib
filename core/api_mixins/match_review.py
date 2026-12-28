# SPDX-License-Identifier: GPL-3.0-or-later
"""Review of catalog matches that the background pass found for unlinked games.

The pass (core/match_review.py) only suggests. Every write here starts from a
user action and checks the game, the catalog and the user's choices again.
"""

from __future__ import annotations

import secrets
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import replace
from typing import cast

from core import database, game_match, match_review
from core.api_mixins.discover import DiscoverMixin
from core.api_mixins.types import MigrateUndoSnapshot
from core.messages import msg
from core.source_choices import sites_off

_MAX_REVIEW_ITEMS = 500
_REVIEW_UNDO_MAX = 50
_STALE = msg("common.message.suggestion_no_longer_current")


class MatchReviewMixin(DiscoverMixin):
    def _recheck_match_review(self) -> None:
        """Match changed games again for the current generation, if any."""
        _ = self.match_review.request(self._match_review_generation(), recheck=True)

    def get_match_review(self, include_rows: object = True) -> dict[str, object]:
        """The current suggestions, after dropping rows whose game changed.

        `state` is `unavailable` (catalog off or index not ready), `running`
        or `ready`. Reading never writes the library.
        """
        generation = self._match_review_generation()
        if not generation:
            self.match_review.invalidate()
            return {"success": True, "state": "unavailable", "count": 0, "rows": []}
        if generation != self.match_review.generation:
            _ = self.match_review.request(generation)
        rows = self.match_review.rows()
        ids = [row.game_id for row in rows]
        games: dict[int, dict[str, object]] = {}
        for offset in range(0, len(ids), database.GAMES_BY_IDS_MAX):
            chunk = ids[offset : offset + database.GAMES_BY_IDS_MAX]
            for game in database.get_games_by_ids(chunk):
                games[int(str(game["id"]))] = game
        stale: list[int] = []
        current: list[match_review.ReviewRow] = []
        for row in rows:
            game = games.get(row.game_id)
            if (
                game is None
                or not match_review.review_eligible(game)
                or match_review.game_revision(game) != row.revision
            ):
                stale.append(row.game_id)
            else:
                current.append(row)
        if stale:
            self.match_review.forget(stale)
            self._recheck_match_review()
        payload: dict[str, object] = {
            "success": True,
            "state": "running" if self.match_review.running else "ready",
            "count": len(current),
        }
        payload["rows"] = (
            [row.payload(generation) for row in current]
            if include_rows is not False
            else []
        )
        return payload

    def reject_match_suggestion(
        self, game_id: object = None, key: object = "", revision: object = ""
    ) -> dict[str, object]:
        """Never suggest this catalog group, or one sharing an ID with it, for the game."""
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        if not isinstance(key, str) or not key or len(key) > 200:
            return {
                "success": False,
                "error": msg("add.match_review.game_no_longer_in_catalog"),
                "error_code": "unknown_game",
            }
        if problem := self._discover_unavailable():
            return problem
        generation = self._match_review_generation()
        row = self.match_review.row(gid)
        if not isinstance(revision, str) or (
            revision
            and (
                row is None
                or generation != self.match_review.generation
                or revision != row.preview_revision(generation)
            )
        ):
            return {"success": False, "error_code": "stale", "error": _STALE}
        games = database.get_games_by_ids([gid])
        game = games[0] if games else None
        if game is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "not_found",
            }
        try:
            with closing(game_match.open_index(self.discover_index.path)) as conn:
                identities = game_match.group_identity_keys(conn, key)
        except (sqlite3.Error, OSError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("common.message.could_not_read_catalog"),
            }
        if not identities:
            return {
                "success": False,
                "error": msg("add.match_review.game_no_longer_in_catalog"),
                "error_code": "unknown_game",
            }
        if (
            row is None
            or match_review.game_revision(game) != row.revision
            or not any(
                item.get("key") == key
                for item in cast(list[dict[str, object]], row.result["candidates"])
            )
            or generation != self.match_review.generation
            or not generation
        ):
            return {"success": False, "error_code": "stale", "error": _STALE}
        current = database.normalize_match_rejections(
            game.get(database.MATCH_REJECTIONS_COLUMN)
        )
        known = {item.casefold() for item in current}
        added = [value for folded, value in identities.items() if folded not in known]
        if added:
            try:
                _ = database.update_game(
                    gid, {database.MATCH_REJECTIONS_COLUMN: [*current, *added]}
                )
            except (sqlite3.Error, ValueError) as exc:
                return {
                    "success": False,
                    "error": str(exc) or msg("common.message.could_not_save"),
                }
        # Preserve the other choices immediately, even during a long pass.
        game[database.MATCH_REJECTIONS_COLUMN] = [*current, *added]
        try:
            with closing(game_match.open_index(self.discover_index.path)) as conn:
                remaining = match_review.review_row(
                    conn, self.discover_index.path, self._game_match_cache, game
                )
        except (sqlite3.Error, OSError):
            remaining = None
        if remaining and self.match_review.replace_row(row, remaining):
            next_revision = remaining.preview_revision(generation)
        else:
            self.match_review.forget([gid])
            self._recheck_match_review()
            next_revision = ""
        return {
            "success": True,
            "revision": next_revision,
            "changed_game_ids": [gid] if added else [],
            "rejected": added,
        }

    def set_game_match_excluded(
        self, game_id: object = None, excluded: object = True
    ) -> dict[str, object]:
        """Mark a game local only: no unsolicited suggestions, explicit search still works."""
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        if not isinstance(excluded, bool):
            return {
                "success": False,
                "error": msg("internal.match_review.invalid_value"),
            }
        if database.get_game(gid) is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "not_found",
            }
        try:
            _ = database.update_game(gid, {database.MATCH_EXCLUDED_COLUMN: excluded})
        except (sqlite3.Error, ValueError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("common.message.could_not_save"),
            }
        self.match_review.forget([gid])
        if not excluded:
            self._recheck_match_review()
        return {"success": True, "changed_game_ids": [gid], "excluded": excluded}

    def clear_game_match_rejections(self, game_id: object = None) -> dict[str, object]:
        """Forget every catalog match the user rejected for this game."""
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        game = database.get_game(gid)
        if game is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "not_found",
            }
        cleared = len(
            database.normalize_match_rejections(
                game.get(database.MATCH_REJECTIONS_COLUMN)
            )
        )
        if cleared:
            try:
                _ = database.update_game(gid, {database.MATCH_REJECTIONS_COLUMN: []})
            except (sqlite3.Error, ValueError) as exc:
                return {
                    "success": False,
                    "error": str(exc) or msg("common.message.could_not_save"),
                }
            self.match_review.forget([gid])
            self._recheck_match_review()
        return {
            "success": True,
            "changed_game_ids": [gid] if cleared else [],
            "cleared": cleared,
        }

    @staticmethod
    def _parse_review_items(
        items: object,
    ) -> list[tuple[object, str, list[str], str]] | None:
        if not isinstance(items, list):
            return None
        parsed: list[tuple[object, str, list[str], str]] = []
        for raw in cast(list[object], items):
            if not isinstance(raw, Mapping):
                return None
            item = cast(Mapping[str, object], raw)
            key = item.get("key")
            selected = item.get("selected")
            if not isinstance(key, str) or not key or len(key) > 200:
                return None
            if not isinstance(selected, list) or not all(
                isinstance(value, str) for value in cast(list[object], selected)
            ):
                return None
            revision = item.get("revision", "")
            if not isinstance(revision, str):
                return None
            parsed.append(
                (item.get("game_id"), key, cast(list[str], selected), revision)
            )
        return parsed

    def approve_match_review(self, items: object = None) -> dict[str, object]:
        """Save the selected identities of approved suggestions.

        `items` holds `{game_id, key, selected, revision}`. Each row is checked again:
        the game is still unlinked, not local only and unchanged since the
        pass; the catalog still offers the match without a rejected ID; no
        other game owns it; every selected identity belongs to it on a site
        in use. A row that fails changes nothing; the others still apply.
        """
        if problem := self._discover_unavailable():
            return problem
        parsed = self._parse_review_items(items)
        if parsed is None:
            return {
                "success": False,
                "error": msg("internal.match_review.invalid_review_items"),
            }
        if len(parsed) > _MAX_REVIEW_ITEMS:
            return {
                "success": False,
                "error": msg(
                    "add.match_review.too_many_games_maximum", limit=_MAX_REVIEW_ITEMS
                ),
            }
        applied: list[int] = []
        failed: list[dict[str, object]] = []
        snapshots: list[MigrateUndoSnapshot] = []
        forget: list[int] = []

        def fail(gid: int | None, code: str, error: str, **extra: object) -> None:
            failed.append({"game_id": gid, "error": error, "error_code": code, **extra})
            if gid is not None and code != "conflict":
                forget.append(gid)

        try:
            with closing(game_match.open_index(self.discover_index.path)) as conn:
                for raw_id, key, selected, revision in parsed:
                    gid = self._coerce_db_id(raw_id)
                    games = database.get_games_by_ids([gid]) if gid is not None else []
                    game = games[0] if games else None
                    if gid is None or game is None:
                        fail(gid, "not_found", msg("common.message.game_not_found_3"))
                        continue
                    row = self.match_review.row(gid)
                    if row is None:
                        fail(gid, "stale", _STALE)
                        continue
                    if match_review.is_excluded(game):
                        fail(gid, "excluded", msg("add.match_review.game_marked_local"))
                        continue
                    if not match_review.is_unlinked(game):
                        fail(
                            gid,
                            "linked",
                            msg("add.match_review.game_already_has_source"),
                        )
                        continue
                    if (
                        revision
                        and revision
                        != row.preview_revision(self.match_review.generation)
                    ) or match_review.game_revision(game) != row.revision:
                        fail(
                            gid,
                            "changed",
                            msg("add.match_review.game_changed_after_review"),
                        )
                        continue
                    fresh = match_review.match_game(
                        conn, self.discover_index.path, self._game_match_cache, game
                    )
                    raw_candidates = fresh.get("candidates")
                    candidate = next(
                        (
                            cast(Mapping[str, object], c)
                            for c in (
                                cast(list[object], raw_candidates)
                                if isinstance(raw_candidates, list)
                                else []
                            )
                            if isinstance(c, Mapping)
                            and cast(Mapping[str, object], c).get("key") == key
                        ),
                        None,
                    )
                    if candidate is None:
                        fail(gid, "stale", _STALE)
                        continue
                    raw_conflict = candidate.get("conflict")
                    if isinstance(raw_conflict, Mapping):
                        conflict = cast(Mapping[str, object], raw_conflict)
                        _ = self.match_review.replace_row(
                            row, replace(row, result=fresh)
                        )
                        title = conflict.get("title")
                        fail(
                            gid,
                            "conflict",
                            msg("add.form.already_in_your_library_hint", title=title),
                            conflict=conflict,
                        )
                        continue
                    sites: dict[str, str] = {}
                    raw_identities = candidate.get("identities")
                    if isinstance(raw_identities, list):
                        for raw_identity in cast(list[object], raw_identities):
                            if isinstance(raw_identity, Mapping):
                                identity = cast(Mapping[str, object], raw_identity)
                                sites[str(identity.get("key"))] = str(
                                    identity.get("site")
                                )
                    if not selected:
                        fail(
                            gid,
                            "nothing_selected",
                            msg("add.match_review.no_link_selected"),
                        )
                        continue
                    if any(item not in sites for item in selected):
                        fail(
                            gid,
                            "not_eligible",
                            msg("add.match_review.selected_link_does_not_belong"),
                        )
                        continue
                    off = sites_off()
                    if any(sites[item] in off for item in selected):
                        fail(
                            gid,
                            "site_off",
                            msg("add.match_review.selected_site_turned_off"),
                        )
                        continue
                    if (
                        self.match_review.row(gid) is not row
                        or self._match_review_generation()
                        != self.match_review.generation
                    ):
                        fail(gid, "stale", _STALE)
                        continue
                    response = self._apply_game_match(
                        gid,
                        key,
                        "add",
                        False,
                        selected,
                        review_revision=row.revision,
                        review_undo=snapshots,
                    )
                    if response.get("success") is not True:
                        fail(
                            gid,
                            str(response.get("error_code") or "failed"),
                            str(
                                response.get("error")
                                or msg("add.match_review.could_not_save_links")
                            ),
                        )
                        continue
                    if not response.get("changed_game_ids"):
                        fail(gid, "unchanged", msg("add.match_review.nothing_saved"))
                        continue
                    applied.append(gid)
                    forget.append(gid)
        except (sqlite3.Error, OSError) as exc:
            # An unavailable index must not strand earlier successes without Undo.
            message = str(exc) or msg("common.message.could_not_read_catalog")
            if not snapshots:
                return {"success": False, "error": message}
            for raw_id, *_ in parsed[len(applied) + len(failed) :]:
                fail(self._coerce_db_id(raw_id), "failed", message)
        if forget:
            self.match_review.forget(forget)
            self._recheck_match_review()
        undo_token = ""
        if snapshots:
            undo_token = secrets.token_urlsafe(24)
            with self._migrate_undo_lock:
                self._match_review_undo_store[undo_token] = tuple(snapshots)
                while len(self._match_review_undo_store) > _REVIEW_UNDO_MAX:
                    _ = self._match_review_undo_store.popitem(last=False)
        return {
            "success": True,
            "applied": applied,
            "failed": failed,
            "changed_game_ids": applied,
            "undo_token": undo_token,
        }

    def undo_match_review(self, token: object = "") -> dict[str, object]:
        """Undo an approved batch; a game edited since then keeps its newer links."""
        if not isinstance(token, str) or not token.strip():
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_undo_token"),
            }
        with self._migrate_undo_lock:
            entries = self._match_review_undo_store.pop(token.strip(), None)
        if entries is None:
            return {
                "success": False,
                "error": msg("add.match_review.undo_information_no_longer_available"),
                "error_code": "undo_expired",
            }
        restored: list[int] = []
        kept: list[dict[str, object]] = []
        for snapshot in entries:
            gid = snapshot.game_id
            response = self._undo_game_match(gid, review_snapshot=snapshot)
            if response.get("success") is True:
                restored.append(gid)
            else:
                kept.append(
                    {
                        "game_id": gid,
                        "error": str(
                            response.get("error")
                            or msg("add.match_review.could_not_undo")
                        ),
                        "error_code": str(response.get("error_code") or "failed"),
                    }
                )
        if restored:
            self._recheck_match_review()
        return {
            "success": True,
            "restored": restored,
            "kept": kept,
            "changed_game_ids": restored,
        }

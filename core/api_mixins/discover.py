# SPDX-License-Identifier: GPL-3.0-or-later
"""The Discover page: browse the installed catalog and add games from it."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing, suppress
from typing import cast

from core.source_choices import sites_off
from core import catalog_discover, database, f95zone, game_match, lewdcorner
from core.api_mixins.library import LibraryMixin
from core.catalog_discover import LibraryIdentity

_NOT_READY = "The game catalog is still loading"
_CATALOG_OFF = "The game catalog is turned off"
_UNKNOWN_GAME = "This game is no longer in the catalog"
_MAX_MATCH_ITEMS = 500
# Store link kinds that a Discover add copies into the library.
_LINK_KINDS = ("dlsite", "vndb", "steam", "ryuugames", "fanza", "itch", "animesharing")
_SITE_DISPLAY_ORDER = (*catalog_discover.SITE_ORDER, "fanza")


class DiscoverMixin(LibraryMixin):
    def _discover_unavailable(self) -> dict[str, object] | None:
        if not self._catalog_enabled():
            return {
                "success": False,
                "error": _CATALOG_OFF,
                "error_code": "catalog_off",
            }
        if not self.discover_index.ready():
            return {"success": False, "error": _NOT_READY, "error_code": "not_ready"}
        return None

    @staticmethod
    def _library_identities() -> list[LibraryIdentity]:
        try:
            with closing(database.get_connection()) as conn:
                return catalog_discover.library_identities(conn)
        except sqlite3.Error:
            return []

    def get_discover_status(self) -> dict[str, object]:
        enabled = self._catalog_enabled()
        installed = bool(enabled and self.catalog.installed_sha256())
        index = self.discover_index
        return {
            "success": True,
            "enabled": enabled,
            "installed": installed,
            "ready": installed and index.ready(),
            "building": installed and (index.building or not index.ready()),
            "error": index.error,
            "built_at": self.catalog.status().get("built_at") if installed else None,
        }

    def get_discover_filters(self) -> dict[str, object]:
        if problem := self._discover_unavailable():
            return problem
        try:
            return {
                "success": True,
                **catalog_discover.filters(self.discover_index.path),
            }
        except (sqlite3.Error, OSError) as exc:
            return {"success": False, "error": str(exc) or "Could not read the catalog"}

    def search_discover(self, params: object = None) -> dict[str, object]:
        if problem := self._discover_unavailable():
            return problem
        query = catalog_discover.parse_query(params)
        # Sites turned off in Settings (design D11): a game found only on
        # them is hidden, and they are no filter choice.
        off = sites_off()
        if off:
            query.include_sites = [s for s in query.include_sites if s not in off]
            query.exclude_sites = sorted({*query.exclude_sites, *off})
        try:
            return {
                "success": True,
                **catalog_discover.search(
                    self.discover_index.path, query, self._library_identities()
                ),
            }
        except (sqlite3.Error, OSError) as exc:
            return {"success": False, "error": str(exc) or "Could not read the catalog"}

    def _discover_card(self, key: object) -> dict[str, object] | None:
        if not isinstance(key, str) or not key or len(key) > 200:
            return None
        return catalog_discover.game_card(
            self.discover_index.path, key, self._library_identities()
        )

    @staticmethod
    def _download_state(card: dict[str, object]) -> dict[str, object]:
        """Whether Download is offered, and why not when it is disabled."""
        if card.get("f95_id") is not None:
            return {"available": True, "reason": ""}
        if card.get("lc_id") is None:
            return {"available": False, "reason": ""}
        if str(card.get("lc_tier") or "").casefold() == "premium" and not (
            database.lc_plus_effective()
        ):
            return {"available": False, "reason": "Needs LC Plus"}
        return {"available": True, "reason": ""}

    def get_discover_game(self, key: object = "") -> dict[str, object]:
        if problem := self._discover_unavailable():
            return problem
        try:
            card = self._discover_card(key)
            if card is None:
                return {
                    "success": False,
                    "error": _UNKNOWN_GAME,
                    "error_code": "unknown_game",
                }
            details = catalog_discover.entry_details(self.catalog.catalog_path, card)
        except (sqlite3.Error, OSError, ValueError) as exc:
            return {"success": False, "error": str(exc) or "Could not read the catalog"}
        return {
            "success": True,
            "game": {**card, **details, "download": self._download_state(card)},
        }

    def get_discover_screenshots(self, key: object = "") -> dict[str, object]:
        from core.game_covers import LC_IMAGE_ADDRESS
        from core.game_lookup import (
            f95_thread_screenshots,
            lc_thread_screenshots,
            screenshot_urls,
        )

        if problem := self._discover_unavailable():
            return problem
        try:
            card = self._discover_card(key)
        except (sqlite3.Error, OSError) as exc:
            return {"success": False, "error": str(exc) or "Could not read the catalog"}
        if card is None:
            return {
                "success": False,
                "error": _UNKNOWN_GAME,
                "error_code": "unknown_game",
            }
        f95_id, lc_id = card.get("f95_id"), card.get("lc_id")
        urls = f95_thread_screenshots(str(f95_id)) if f95_id is not None else None
        lc_allowed = f95_id is None or lewdcorner.setting_enabled(
            database.get_setting("lc_enabled")
        )
        if not urls and lc_id is not None and lc_allowed:
            urls = lc_thread_screenshots(str(lc_id))
        screenshots: list[dict[str, str]] = []
        for url in urls or []:
            if lewdcorner.hosts_url(url):
                if not lewdcorner.fetchable_image_url(url):
                    continue
                # The window never loads LC URLs; the local address fetches the
                # image through the browser extension, for this thread only.
                local = f"{LC_IMAGE_ADDRESS}{self.lc_image_keys.add(url)}"
                screenshots.append({"thumb": local, "full": local})
            else:
                screenshots.append(screenshot_urls(url))
        return {"success": True, "screenshots": screenshots}

    @staticmethod
    def _discover_card_links(
        card: Mapping[str, object],
        *,
        drop_claimed_lc: bool = True,
        lc_requires_enabled: bool = False,
    ) -> tuple[str, str, list[dict[str, str]]]:
        """Thread URLs and store links for a Discover card, with LC rules applied."""
        from core.store_links import link_from_id

        f95_id = str(card["f95_id"]) if card.get("f95_id") is not None else ""
        lc_id = str(card["lc_id"]) if card.get("lc_id") is not None else ""
        f95_url = f"https://f95zone.to/threads/{f95_id}/" if f95_id else ""
        lc_url = f"https://lewdcorner.com/threads/{lc_id}/" if lc_id else ""
        if lc_url and (f95_url or lc_requires_enabled):
            # The library's rules for LC threads: "Use LewdCorner" on, LC Plus
            # for a Premium thread, and (on Discover add) not yet claimed.
            premium = str(card.get("lc_tier") or "").casefold() == "premium"
            if (
                not lewdcorner.setting_enabled(database.get_setting("lc_enabled"))
                or (premium and not database.lc_plus_effective())
                or (
                    drop_claimed_lc
                    and bool(f95_url)
                    and bool(database.find_game_by_lc_url(lc_url))
                )
            ):
                lc_url = ""
        links: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for item in cast(list[dict[str, str]], card.get("entry_ids") or []):
            if item["kind"] in _LINK_KINDS and (
                link := link_from_id(item["kind"], item["value"])
            ):
                identity = (link["source"], link["id"])
                if identity not in seen:
                    seen.add(identity)
                    links.append(cast(dict[str, str], cast(object, link)))
        return f95_url, lc_url, links

    def _discover_add_arguments(self, card: dict[str, object]) -> dict[str, object]:
        """`add_game` arguments for a Discover card, from catalog data only."""
        from core.game_lookup import (
            combined_thread_entry,
            f95_thread_entries,
            lc_thread_entries,
        )

        f95_url, lc_url, links = self._discover_card_links(card)
        f95_id = str(card["f95_id"]) if card.get("f95_id") is not None else ""
        lc_id = str(card["lc_id"]) if card.get("lc_id") is not None else ""
        f95_entry = f95_thread_entries([f95_id]).get(f95_id, {}) if f95_id else {}
        lc_entry = lc_thread_entries([lc_id]).get(lc_id, {}) if lc_url else {}
        entry = combined_thread_entry(f95_entry, lc_entry)
        arguments: dict[str, object] = {
            "title": str(entry.get("title") or card.get("title") or ""),
            "exe_path": "",
            "f95_url": f95_url,
            "lc_url": lc_url,
            "version": str(entry.get("version") or card.get("version") or ""),
            "cover_image": str(entry.get("coverImage") or card.get("cover_url") or ""),
            "tags": str(entry.get("tags") or ""),
            "developer": str(entry.get("developer") or card.get("developer") or ""),
            "engine": str(entry.get("engine") or card.get("engine") or ""),
            "links": links,
        }
        for key in ("thread_completed", "thread_onhold", "thread_abandoned"):
            if isinstance(entry.get(key), bool):
                arguments[key] = entry[key]
        if isinstance(entry.get("thread_states_seen_at"), str):
            arguments["thread_states_seen_at"] = entry["thread_states_seen_at"]
        return arguments

    def add_discover_game(self, key: object = "") -> dict[str, object]:
        """Add a catalog game as wishlisted; `{game_id, created}`.

        A game that already matches a library game is not added again.
        Sends no F95 request: the fields come from the catalog.
        """
        if problem := self._discover_unavailable():
            return problem
        try:
            card = self._discover_card(key)
        except (sqlite3.Error, OSError) as exc:
            return {"success": False, "error": str(exc) or "Could not read the catalog"}
        if card is None:
            return {
                "success": False,
                "error": _UNKNOWN_GAME,
                "error_code": "unknown_game",
            }
        library = card.get("library")
        if isinstance(library, dict):
            from core.database import get_game
            from core.sources.identity import has_identity

            game_id = cast(int, cast(dict[str, object], library)["game_id"])
            stored = get_game(game_id)
            # A match by store links alone (no thread) gets the F95 thread
            # attached by the add below; any other match is the game itself.
            if (
                card.get("f95_id") is None
                or not stored
                or has_identity(stored, "f95")
                or has_identity(stored, "lc")
            ):
                return {"success": True, "game_id": game_id, "created": False}
        try:
            arguments = self._discover_add_arguments(card)
        except (sqlite3.Error, OSError, KeyError) as exc:
            return {"success": False, "error": str(exc) or "Could not read the catalog"}
        result = self.add_game(**arguments, fetch_metadata=False)  # pyright: ignore[reportArgumentType]
        if not result.get("success"):
            return result
        game_id = cast(int, result["id"])
        created = not result.get("attached")
        if created:
            with self._discover_lock:
                self._discover_created.add(game_id)
        self._fill_discover_game(game_id, arguments, card)
        return {"success": True, "game_id": game_id, "created": created}

    def _fill_discover_game(
        self, game_id: int, arguments: dict[str, object], card: dict[str, object]
    ) -> None:
        """Fill the catalog fields an F95 add would get from the thread page."""
        f95_url = str(arguments.get("f95_url") or "")
        rating, count = card.get("rating"), card.get("rating_count")
        with suppress(Exception):  # catalog details are optional
            completed = arguments.get("thread_completed")
            if isinstance(completed, bool) and not arguments.get("lc_url"):
                # The thread page read would set it; add_game sets it only
                # for a game with an LC thread.
                _ = database.update_game(game_id, {"thread_completed": completed})
            if f95_url and isinstance(rating, float) and isinstance(count, int):
                _ = self._store_f95_rating_for_url(
                    f95_url, {"rating": rating, "rating_count": f"{count} reviews"}
                )
            _ = self._fill_missing_f95_from_catalog([game_id])
            _ = self._fill_thread_details_from_catalog([game_id])
            _ = self.source_resolver.resolve_now([game_id])
        self.cover_cache.wake()

    def discard_discover_game(self, game_id: object = None) -> dict[str, object]:
        """Remove a game Discover added for a download that never started.

        Removes it only when Discover created it in this session, it is still
        wishlisted and it has no download-queue job; otherwise keeps it.
        """
        from core.database import get_game

        game = self._coerce_db_id(game_id)
        if game is None:
            return {"success": False, "error": "Invalid game id"}
        games = self._discover_created
        with self._discover_lock:
            if game not in games:
                return {"success": True, "removed": False}
            stored = get_game(game)
            queue = self._update_downloads.queue
            queued = queue is not None and any(
                job.game_id == game for job in queue.jobs()
            )
            if stored is None or str(stored.get("exe_path") or "").strip() or queued:
                games.discard(game)
                return {"success": True, "removed": False}
            result = self.delete_game(game)
            if not result.get("success"):
                return result
            games.discard(game)
        return {"success": True, "removed": True}

    @staticmethod
    def _match_card_from_conn(
        conn: sqlite3.Connection, key: str
    ) -> dict[str, object] | None:
        row = cast(
            tuple[str, str, int | None, int | None, str] | None,
            conn.execute(
                "SELECT key, title, f95_id, lc_id, lc_tier FROM games WHERE key = ?",
                (key,),
            ).fetchone(),
        )
        if row is None:
            return None
        ids = cast(
            list[tuple[str, str]],
            conn.execute(
                "SELECT kind, value FROM entry_ids WHERE key = ? ORDER BY kind, value",
                (key,),
            ).fetchall(),
        )
        return {
            "key": row[0],
            "title": row[1],
            "f95_id": row[2],
            "lc_id": row[3],
            "lc_tier": row[4],
            "entry_ids": [{"kind": kind, "value": value} for kind, value in ids],
        }

    @staticmethod
    def _find_match_conflict(
        f95_url: str,
        lc_url: str,
        links: list[dict[str, str]],
        *,
        exclude_id: int | None = None,
    ) -> dict[str, object] | None:
        if f95_url:
            if owner := database.find_game_by_f95_url(f95_url, exclude_id=exclude_id):
                return {"id": owner["id"], "title": str(owner.get("title") or "")}
        if lc_url:
            if owner := database.find_game_by_lc_url(lc_url, exclude_id=exclude_id):
                return {"id": owner["id"], "title": str(owner.get("title") or "")}
        if links:
            for owner_id in database.find_games_by_links(
                links, f95_url=f95_url, lc_url=lc_url
            ):
                if exclude_id is not None and owner_id == exclude_id:
                    continue
                if owner := database.get_game(owner_id):
                    return {"id": owner["id"], "title": str(owner.get("title") or "")}
        return None

    @staticmethod
    def _candidate_sites(
        f95_url: str, lc_url: str, links: list[dict[str, str]]
    ) -> list[str]:
        present: set[str] = set()
        if f95_url:
            present.add("f95")
        if lc_url:
            present.add("lc")
        for link in links:
            source = str(link.get("source") or "")
            if source:
                present.add(source)
        return [site for site in _SITE_DISPLAY_ORDER if site in present]

    def _build_match_candidate(
        self,
        conn: sqlite3.Connection,
        scored: game_match.ScoredCandidate,
        *,
        exclude_id: int | None = None,
    ) -> dict[str, object] | None:
        card = self._match_card_from_conn(conn, scored.key)
        if card is None:
            return None
        f95_url, lc_url, links = self._discover_card_links(
            card, drop_claimed_lc=False, lc_requires_enabled=True
        )
        if not f95_url and not lc_url and not links:
            return None
        conflict = self._find_match_conflict(
            f95_url, lc_url, links, exclude_id=exclude_id
        )
        return {
            "key": scored.key,
            "title": str(card["title"]),
            "sites": self._candidate_sites(f95_url, lc_url, links),
            "score": round(scored.score, 4),
            "f95_url": f95_url,
            "lc_url": lc_url,
            "links": links,
            "conflict": conflict,
        }

    def _build_match_result(
        self,
        conn: sqlite3.Connection,
        decision: game_match.Decision,
        version: str,
        *,
        exclude_id: int | None = None,
        folder: str | None = None,
    ) -> dict[str, object]:
        candidates: list[dict[str, object]] = []
        for scored in decision.candidates:
            candidate = self._build_match_candidate(conn, scored, exclude_id=exclude_id)
            if candidate is not None:
                candidates.append(candidate)
        status = decision.status
        match: dict[str, object] | None = None
        if status == "sure" and decision.match is not None:
            match = next(
                (c for c in candidates if c["key"] == decision.match.key), None
            )
            if match is None:
                status = "unsure" if candidates else "none"
        elif not candidates:
            status = "none"
        conflict = match["conflict"] if match is not None else None
        payload: dict[str, object] = {
            "status": status,
            "version": version,
            "match": match,
            "candidates": candidates,
            "conflict": conflict,
        }
        if folder is not None:
            payload["folder"] = folder
        return payload

    def match_game_names(self, items: object = None) -> dict[str, object]:
        """Match up to 500 `{name, folder}` items against the local Discover index."""
        if problem := self._discover_unavailable():
            return problem
        if not isinstance(items, list):
            return {"success": False, "error": "Invalid items list"}
        raw_items = cast(list[object], items)
        if len(raw_items) > _MAX_MATCH_ITEMS:
            return {
                "success": False,
                "error": f"Too many items (maximum {_MAX_MATCH_ITEMS})",
            }
        results: list[dict[str, object]] = []
        try:
            with closing(game_match.open_index(self.discover_index.path)) as conn:
                for entry in raw_items:
                    if isinstance(entry, Mapping):
                        mapping = cast(Mapping[str, object], entry)
                        raw_name = mapping.get("name")
                        raw_folder = mapping.get("folder")
                        name = raw_name if isinstance(raw_name, str) else ""
                        folder = raw_folder if isinstance(raw_folder, str) else ""
                    else:
                        name, folder = "", ""
                    decision, version = game_match.match_against_conn(
                        conn,
                        self.discover_index.path,
                        self._game_match_cache,
                        name=name,
                        folder=folder,
                    )
                    results.append(self._build_match_result(conn, decision, version))
        except (sqlite3.Error, OSError) as exc:
            return {"success": False, "error": str(exc) or "Could not read the catalog"}
        return {"success": True, "results": results}

    def match_library_games(self, game_ids: object = None) -> dict[str, object]:
        """Match up to 500 library games without F95/LC threads against the Discover index."""
        from core.sources.identity import has_identity

        if problem := self._discover_unavailable():
            return problem
        if not isinstance(game_ids, list):
            return {"success": False, "error": "Invalid game_ids list"}
        raw_ids = cast(list[object], game_ids)
        if len(raw_ids) > _MAX_MATCH_ITEMS:
            return {
                "success": False,
                "error": f"Too many games (maximum {_MAX_MATCH_ITEMS})",
            }
        ids: list[int] = []
        seen_ids: set[int] = set()
        for raw_id in raw_ids:
            gid = self._coerce_db_id(raw_id)
            if gid is not None and gid not in seen_ids:
                seen_ids.add(gid)
                ids.append(gid)
        results: dict[str, dict[str, object]] = {}
        skipped: list[int] = []
        try:
            with closing(game_match.open_index(self.discover_index.path)) as conn:
                for gid in ids:
                    game = database.get_game(gid)
                    if game is None:
                        continue
                    if has_identity(game, "f95") or has_identity(game, "lc"):
                        skipped.append(gid)
                        continue
                    title = str(game.get("title") or "")
                    exe_path = str(game.get("exe_path") or "")
                    folder = game_match.folder_name_for_exe(exe_path)
                    decision, version = game_match.match_against_conn(
                        conn,
                        self.discover_index.path,
                        self._game_match_cache,
                        name=title,
                        folder=folder,
                        path=exe_path,
                    )
                    results[str(gid)] = self._build_match_result(
                        conn, decision, version, exclude_id=gid, folder=folder
                    )
        except (sqlite3.Error, OSError) as exc:
            return {"success": False, "error": str(exc) or "Could not read the catalog"}
        return {"success": True, "results": results, "skipped": skipped}

    def _game_links_changed(self, game_id: int) -> None:
        """Follow-up work after a game's threads or links change, as Game Detail does."""
        self.source_resolver.enqueue([game_id])
        self.cover_cache.wake()
        self._schedule_steam_sync()

    def apply_game_match(
        self, game_id: object = None, key: object = ""
    ) -> dict[str, object]:
        """Link a catalog match onto a library game, filling only empty links."""
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {"success": False, "error": "Invalid game id"}
        if problem := self._discover_unavailable():
            return problem
        if not isinstance(key, str) or not key or len(key) > 200:
            return {
                "success": False,
                "error": _UNKNOWN_GAME,
                "error_code": "unknown_game",
            }
        game = database.get_game(gid)
        if game is None:
            return {
                "success": False,
                "error": "Game not found",
                "error_code": "not_found",
            }
        with self._status_lock:
            busy = self._game_busy_reason(gid)
        if busy:
            return {"success": False, "error": busy, "error_code": "game_busy"}
        try:
            card = self._discover_card(key)
        except (sqlite3.Error, OSError) as exc:
            return {"success": False, "error": str(exc) or "Could not read the catalog"}
        if card is None:
            return {
                "success": False,
                "error": _UNKNOWN_GAME,
                "error_code": "unknown_game",
            }
        f95_url, lc_url, links = self._discover_card_links(
            card, drop_claimed_lc=False, lc_requires_enabled=True
        )
        if conflict := self._find_match_conflict(
            f95_url, lc_url, links, exclude_id=gid
        ):
            return {
                "success": False,
                "error": f"Already in your library as {conflict['title']}",
                "error_code": "conflict",
                "conflict": conflict,
            }
        existing_f95 = str(game.get("f95_url") or "").strip()
        existing_lc = str(game.get("lc_url") or "").strip()
        existing_sources = {link["source"] for link in database.get_game_links(gid)}
        add_f95 = f95_url if (f95_url and not existing_f95) else ""
        add_lc = lc_url if (lc_url and not existing_lc) else ""
        links_to_add = [
            link for link in links if link["source"] not in existing_sources
        ]
        updates: dict[str, object] = {}
        if add_f95:
            updates["f95_url"] = add_f95
        if add_lc:
            updates["lc_url"] = add_lc
        try:
            if updates:
                applied = database.update_game(gid, updates)
                if add_f95:
                    add_f95 = str(applied.get("f95_url") or add_f95)
                if add_lc:
                    add_lc = str(applied.get("lc_url") or add_lc)
            if links_to_add:
                database.add_game_links(gid, links_to_add, origin="user")
        except sqlite3.IntegrityError as exc:
            return self._integrity_error_response(exc)
        except (sqlite3.Error, ValueError) as exc:
            return {"success": False, "error": str(exc) or "Could not save game links"}
        changed = bool(updates or links_to_add)
        if changed:
            self._game_links_changed(gid)
        return {
            "success": True,
            "changed_game_ids": [gid] if changed else [],
            "added": {
                "f95_url": add_f95,
                "lc_url": add_lc,
                "links": links_to_add,
            },
        }

    def undo_game_match(
        self, game_id: object = None, added: object = None
    ) -> dict[str, object]:
        """Remove only the links `apply_game_match` added, if still unchanged."""
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {"success": False, "error": "Invalid game id"}
        if not isinstance(added, Mapping):
            return {"success": False, "error": "Invalid undo payload"}
        game = database.get_game(gid)
        if game is None:
            return {
                "success": False,
                "error": "Game not found",
                "error_code": "not_found",
            }
        with self._status_lock:
            busy = self._game_busy_reason(gid)
        if busy:
            return {"success": False, "error": busy, "error_code": "game_busy"}
        payload = cast(Mapping[str, object], added)
        raw_f95 = payload.get("f95_url")
        raw_lc = payload.get("lc_url")
        added_f95 = raw_f95.strip() if isinstance(raw_f95, str) else ""
        added_lc = raw_lc.strip() if isinstance(raw_lc, str) else ""
        current_f95 = str(game.get("f95_url") or "").strip()
        current_lc = str(game.get("lc_url") or "").strip()
        updates: dict[str, object] = {}
        if (
            added_f95
            and current_f95
            and f95zone.thread_urls_match(current_f95, added_f95)
        ):
            updates["f95_url"] = ""
        if (
            added_lc
            and current_lc
            and lewdcorner.thread_urls_match(current_lc, added_lc)
        ):
            updates["lc_url"] = ""
        identities: list[tuple[str, str]] = []
        raw_links = payload.get("links")
        if isinstance(raw_links, list):
            for entry in cast(list[object], raw_links):
                if not isinstance(entry, Mapping):
                    continue
                link_map = cast(Mapping[str, object], entry)
                source = link_map.get("source")
                identity = link_map.get("id")
                if (
                    isinstance(source, str)
                    and source.strip()
                    and isinstance(identity, str)
                    and identity.strip()
                ):
                    identities.append((source.strip(), identity.strip()))
        try:
            if updates:
                _ = database.update_game(gid, updates)
            removed_links = (
                database.remove_game_links(gid, identities, origin="user")
                if identities
                else 0
            )
        except sqlite3.IntegrityError as exc:
            return self._integrity_error_response(exc)
        except (sqlite3.Error, ValueError) as exc:
            return {"success": False, "error": str(exc) or "Could not undo game links"}
        changed = bool(updates or removed_links)
        if changed:
            self._game_links_changed(gid)
        return {
            "success": True,
            "changed_game_ids": [gid] if changed else [],
            "removed": {
                "f95_url": "f95_url" in updates,
                "lc_url": "lc_url" in updates,
                "links": removed_links,
            },
        }

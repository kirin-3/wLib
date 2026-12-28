# SPDX-License-Identifier: GPL-3.0-or-later
"""The Discover page: browse the installed catalog and add games from it."""

from __future__ import annotations

import secrets
import sqlite3
from collections.abc import Collection, Mapping
from contextlib import closing, suppress
from datetime import date
from typing import Literal, cast

from core.source_choices import sites_off
from core import (
    catalog_discover,
    database,
    discover_hidden,
    discover_seen,
    discover_taste,
    f95zone,
    game_lookup,
    game_match,
    match_selection,
    lewdcorner,
    page_marks,
)
from core.api_mixins.library import LibraryMixin
from core.api_mixins.types import MigrateUndoSnapshot
from core.bridge_exposure import python_only
from core.catalog_discover import DiscoverQuery, LibraryIdentity, RankingInputs
from core.discover_hidden import HiddenList
from core.discover_taste import TasteChoices
from core.match_review import game_revision, rejected_keys
from core.messages import msg
from core.sources.base import THREAD_COLUMNS, SourceRef
from core.sources.identity import (
    game_identities,
    source_in_use,
    sources_in_use,
    thread_identity,
)
from core.versions import actionable_remote_version, compare_versions

_NOT_READY = msg("discover.message.game_catalog_still_loading")
_CATALOG_OFF = msg("common.message.game_catalog_turned_off")
_UNKNOWN_GAME = msg("add.match_review.game_no_longer_in_catalog")
_MAX_MATCH_ITEMS = 500
_MIGRATE_UNDO_MAX = 200


def _needs_lc_plus() -> dict[str, object]:
    return {
        "available": False,
        "reason": msg("discover.message.needs_lc_plus"),
        "download_code": "lc_plus",
    }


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

    @staticmethod
    def _discover_hidden_list() -> HiddenList:
        """The stored Hidden list, never one from the page."""
        return discover_hidden.stored(
            database.get_setting(database.DISCOVER_HIDDEN_SETTING)
        )

    @staticmethod
    def _discover_taste_choices() -> TasteChoices:
        return discover_taste.stored(
            database.get_setting(database.DISCOVER_TASTE_SETTING)
        )

    @staticmethod
    def _discover_seen_date(newest: str) -> str:
        """Games added after this date are new; `newest` is the index's date."""
        return discover_seen.effective(
            database.get_setting(database.DISCOVER_SEEN_UNTIL_SETTING),
            database.get_setting(database.DISCOVER_SEEN_START_SETTING),
            newest,
        )

    @python_only
    def get_page_marks(self, threads: list[page_marks.Thread]) -> dict[str, object]:
        """The icons and tag colors of one site page, for the browser extension."""
        ready = self._discover_unavailable() is None
        return page_marks.page_marks(
            threads, self.discover_index.path if ready else None
        )

    def get_discover_status(self) -> dict[str, object]:
        enabled = self._catalog_enabled()
        installed = bool(enabled and self.catalog.installed_sha256())
        index = self.discover_index
        ready = installed and index.ready()
        return {
            "success": True,
            "enabled": enabled,
            "installed": installed,
            "ready": ready,
            "building": installed and (index.building or not index.ready()),
            "error": index.error,
            # Whether the catalog says since when it has its games.
            "dates": ready and bool(catalog_discover.added_until(index.path)),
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
            return {
                "success": False,
                "error": str(exc) or msg("common.message.could_not_read_catalog"),
            }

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
        raw = cast(dict[str, object], params) if isinstance(params, dict) else {}
        try:
            # Read before the search: when a newer index replaces this one in
            # between, its games stay new after "Mark all as seen".
            until = catalog_discover.added_until(self.discover_index.path)
            since = self._discover_seen_date(until)
            if raw.get("new_only") is True and until:
                query.added_after = since
            if query.sort == catalog_discover.ADDED and not until:
                query.sort = "updated"
            added: dict[str, object] = {
                "since": since if until else "",
                "until": until,
                "any": bool(until)
                and catalog_discover.has_new_games(self.discover_index.path, since),
            }
            if query.sort == catalog_discover.FOR_YOU:
                return {
                    **self._search_for_you(query, raw.get("ranking")),
                    "added": added,
                }
            return {
                "success": True,
                "added": added,
                **catalog_discover.search(
                    self.discover_index.path,
                    query,
                    self._library_identities(),
                    hidden=self._discover_hidden_list(),
                ),
            }
        except (sqlite3.Error, OSError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("common.message.could_not_read_catalog"),
            }

    def _search_for_you(self, query: DiscoverQuery, token: object) -> dict[str, object]:
        """One page of "For you", with `ranking` (the token of the order) and
        `enough` (whether the taste is known).

        A known token keeps its order, whatever happened to the library since.
        Else the order follows the taste of now.
        """
        path = self.discover_index.path
        # Read before the ranking: an index replaced meanwhile drops it.
        stat = path.stat()
        games = database.get_library_signals()
        inputs = RankingInputs(
            (stat.st_mtime_ns, stat.st_size),
            games,
            self._discover_taste_choices(),
            date.today().isoformat(),
        )
        kept = self._for_you_rankings.find(token, inputs)
        if kept:
            token, ranking = kept
        else:
            ranking = catalog_discover.rank_for_you(path, games, inputs.choices)
            token = self._for_you_rankings.add(inputs, ranking)
        return {
            "success": True,
            **catalog_discover.search(
                path,
                query,
                catalog_discover.signal_identities(games),
                hidden=self._discover_hidden_list(),
                ranking=ranking,
            ),
            "ranking": token,
            "enough": ranking.taste.enough,
        }

    def get_add_game_values(self, identities: object = None) -> dict[str, object]:
        """Preview selected store links without saving or contacting a site."""
        from core.sources.service import preview_source_values
        from core.store_links import StoreLink, link_from_id

        invalid: dict[str, object] = {
            "success": False,
            "error": msg("discover.message.choose_valid_store_links"),
            "error_code": "invalid_identities",
        }
        if (
            not isinstance(identities, list)
            or len(cast(list[object], identities)) > 100
        ):
            return invalid
        links: list[StoreLink] = []
        for key in cast(list[object], identities):
            if not isinstance(key, str) or len(key) > 300:
                return invalid
            site, _, external_id = key.partition(":")
            if site not in {"dlsite", "vndb", "steam", "itch", "ryuugames"}:
                return invalid
            link = link_from_id(site, external_id)
            if not link or link["id"] != external_id:
                return invalid
            links.append(link)
        return {"success": True, "values": preview_source_values(links)}

    def lookup_add_game_input(self, query: object = "") -> dict[str, object]:
        """Read the shared Add game input from local data only.

        See `core/add_game_lookup.py` for the order (several links, web
        address, work code, title search) and `docs/backend.md` for the
        reply. A title search needs the Discover index; without it the
        reply still says what the text is, with no results.
        """
        from core.add_game_lookup import CatalogState, lookup_input
        from core.api_mixins.library import resolve_ryuugames_permalink

        catalog: CatalogState = (
            "off"
            if not self._catalog_enabled()
            else "ready"
            if self.discover_index.ready()
            else "not_ready"
        )
        try:
            return lookup_input(
                query,
                catalog=catalog,
                index_path=str(self.discover_index.path)
                if catalog == "ready"
                else None,
                off=sites_off(),
                library_identities=self._library_identities()
                if catalog == "ready"
                else (),
                resolve_ryuu=resolve_ryuugames_permalink,
            )
        except (sqlite3.Error, OSError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("common.message.could_not_read_catalog"),
                "error_code": "catalog_error",
            }

    def _discover_card(
        self, key: object, hidden: HiddenList | None = None
    ) -> dict[str, object] | None:
        if not isinstance(key, str) or not key or len(key) > 200:
            return None
        return catalog_discover.game_card(
            self.discover_index.path, key, self._library_identities(), hidden=hidden
        )

    @staticmethod
    def _download_state(card: dict[str, object]) -> dict[str, object]:
        """Whether Download is offered, from the providers that offer a build.

        The first provider in provider order that would offer a build once
        the game holds that identity: an F95 thread, an LC thread (a Premium
        one only with LC Plus), a DLsite work the stored account bought (a
        purchase read on this device) or a Ryuugames post. `identities` are
        what Download saves: every forum thread that offers a build, so the
        build picker has both sites, else the one other identity, so a
        non-forum build adds no forum partner. Without one, `reason` says why
        ("Needs LC Plus", `download_code` "lc_plus") or is "".
        """
        from core.sources.issues import owned_dlsite_worknos
        from core.update_downloads import download_sites

        off = sites_off()
        lc_plus = database.lc_plus_effective()
        needs_lc_plus = False
        library = card.get("library")
        if isinstance(library, dict):
            # The picker opens on the existing game. No catalog partner is
            # attached in this path, so only the game's actual builds count.
            gid = cast(dict[str, object], library).get("game_id")
            records = database.get_games_by_ids([gid]) if isinstance(gid, int) else []
            if not records:
                return {"available": False, "reason": ""}
            record = records[0]
            lc = thread_identity("lc", record.get("lc_url"))
            tier = (
                game_lookup.lc_thread_tiers([lc.external_id]).get(lc.external_id, "")
                if lc
                else ""
            )
            options = download_sites(
                record,
                lc_enabled=lewdcorner.setting_enabled(
                    database.get_setting("lc_enabled")
                ),
                lc_plus=lc_plus,
                catalog_tier=tier,
                states={},
            )
            if options:
                return {"available": True, "reason": "", "site": options[0]["site"]}
            if (
                lc
                and source_in_use(record, lc, off=off)
                and tier.casefold() == "premium"
                and not lc_plus
            ):
                return _needs_lc_plus()
            return {"available": False, "reason": ""}

        f95_url, lc_url, links = match_selection.discover_card_links(card)
        offered: list[dict[str, str]] = []
        for item in match_selection.match_identities(f95_url, lc_url, links):
            site = item["site"]
            if site in off:
                continue
            if site == "lc":
                premium = str(card.get("lc_tier") or "").casefold() == "premium"
                if premium and not lc_plus:
                    needs_lc_plus = True
                    continue
            elif site == "dlsite":
                if item["id"].upper() not in owned_dlsite_worknos():
                    continue
            elif site not in ("f95", "ryuugames"):
                continue
            offered.append(item)
        if not offered:
            if needs_lc_plus:
                return _needs_lc_plus()
            return {"available": False, "reason": ""}
        threads = [item for item in offered if item["site"] in THREAD_COLUMNS]
        saved = threads or offered[:1]
        return {
            "available": True,
            "reason": "",
            "site": saved[0]["site"],
            "identities": [item["key"] for item in saved],
        }

    def get_discover_game(self, key: object = "") -> dict[str, object]:
        if problem := self._discover_unavailable():
            return problem
        try:
            card = self._discover_card(key, self._discover_hidden_list())
            if card is None:
                return {
                    "success": False,
                    "error": _UNKNOWN_GAME,
                    "error_code": "unknown_game",
                }
            details = catalog_discover.entry_details(
                self.catalog.catalog_path, card, lc_plus=database.lc_plus_effective()
            )
        except (sqlite3.Error, OSError, ValueError) as exc:
            if reason := str(exc):
                return {"success": False, "error": reason}
            return {
                "success": False,
                "error": msg("common.message.could_not_read_catalog"),
                "error_code": "catalog_unreadable",
            }
        identities = match_selection.match_identities(
            *match_selection.discover_card_links(card)
        )
        return {
            "success": True,
            "game": {
                **card,
                **details,
                "download": self._download_state(card),
                # The identities Wishlist can save, and the one it saves by default.
                "identities": identities,
                "selected": match_selection.default_identity(identities, None),
            },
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
            return {
                "success": False,
                "error": str(exc) or msg("common.message.could_not_read_catalog"),
            }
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
        if (
            str(card.get("lc_tier") or "").casefold() == "premium"
            and not database.lc_plus_effective()
        ):
            lc_allowed = False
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

    def _discover_add_arguments(
        self, card: dict[str, object], chosen: Collection[str] | None = None
    ) -> dict[str, object]:
        """`add_game` arguments for a Discover card, from catalog data only.

        Only the identities in `chosen` (keys `site:id`; all when None) are
        saved. The other catalog identities go in `match_links` and the
        metadata, never in the game's links.
        """
        from core.game_lookup import (
            combined_thread_entry,
            f95_thread_entries,
            lc_thread_entries,
        )

        f95_url, lc_url, all_links = match_selection.discover_card_links(card)
        keep = (
            None
            if chosen is None
            else {
                item["key"]
                for item in match_selection.match_identities(f95_url, lc_url, all_links)
            }
            & set(chosen)
        )
        links = [
            link
            for link in all_links
            if keep is None or f"{link['source']}:{link['id']}" in keep
        ]
        partner_lc_url = lc_url
        if keep is not None:
            if not any(key.startswith("f95:") for key in keep):
                f95_url = ""
            if not any(key.startswith("lc:") for key in keep):
                lc_url = ""
        f95_id = str(card["f95_id"]) if card.get("f95_id") is not None else ""
        lc_id = str(card["lc_id"]) if card.get("lc_id") is not None else ""
        f95_entry = f95_thread_entries([f95_id]).get(f95_id, {}) if f95_id else {}
        lc_entry = lc_thread_entries([lc_id]).get(lc_id, {}) if partner_lc_url else {}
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
        arguments["ownership"] = database.OWNERSHIP_WISHLIST
        return arguments

    def add_discover_game(
        self, key: object = "", selected: object = None
    ) -> dict[str, object]:
        """Add a catalog game as wishlisted; `{game_id, created}`.

        `selected` lists the identity keys (`site:id`, from the preview's
        `identities`) to save; without it the preview's default is saved.
        Unselected catalog partners stay derived. A game that already matches a
        library game by any identity is not added again. Sends no F95 request:
        the fields come from the catalog.
        """
        if problem := self._discover_unavailable():
            return problem
        try:
            card = self._discover_card(key)
        except (sqlite3.Error, OSError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("common.message.could_not_read_catalog"),
            }
        if card is None:
            return {
                "success": False,
                "error": _UNKNOWN_GAME,
                "error_code": "unknown_game",
            }
        identities = match_selection.match_identities(
            *match_selection.discover_card_links(card)
        )
        if selected is None:
            default = match_selection.default_identity(identities, None)
            chosen = [default] if default else []
        elif isinstance(selected, list) and all(
            isinstance(item, str) for item in cast(list[object], selected)
        ):
            chosen = list(dict.fromkeys(cast(list[str], selected)))
            if not set(chosen) <= {item["key"] for item in identities}:
                return {
                    "success": False,
                    "error": msg("add.match_review.selected_link_does_not_belong"),
                    "error_code": "not_eligible",
                }
        else:
            return {
                "success": False,
                "error": msg("internal.discover.invalid_selected_links"),
            }
        library = card.get("library")
        if isinstance(library, dict):
            from core.database import get_game
            from core.sources.identity import has_identity

            game_id = cast(int, cast(dict[str, object], library)["game_id"])
            stored = get_game(game_id)
            # A match by store links alone (no thread) gets a selected F95
            # thread attached by the add below; any other match is the game
            # itself.
            if (
                not any(item.startswith("f95:") for item in chosen)
                or not stored
                or has_identity(stored, "f95")
                or has_identity(stored, "lc")
            ):
                return {"success": True, "game_id": game_id, "created": False}
        try:
            arguments = self._discover_add_arguments(card, chosen)
            _f95, _lc, partner_links = match_selection.discover_card_links(card)
        except (sqlite3.Error, OSError, KeyError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("common.message.could_not_read_catalog"),
            }
        result = self.add_game(
            **arguments,  # pyright: ignore[reportArgumentType]
            fetch_metadata=False,
            match_links=partner_links,
        )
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
                    f95_url,
                    {
                        "rating": rating,
                        "rating_count": f"{count} reviews",  # i18n-ignore: as the site writes it
                    },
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
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        games = self._discover_created
        with self._discover_lock:
            if game not in games:
                return {"success": True, "removed": False}
            stored = get_game(game)
            queue = self._update_downloads.queue
            queued = queue is not None and any(
                job.game_id == game for job in queue.jobs()
            )
            if (
                stored is None
                or database.is_game_installed(stored)
                or not database.is_game_wishlisted(stored)
                or queued
            ):
                games.discard(game)
                return {"success": True, "removed": False}
            result = self.delete_game(game)
            if not result.get("success"):
                return result
            games.discard(game)
        return {"success": True, "removed": True}

    def _group_partner_decision(
        self,
        conn: sqlite3.Connection,
        game: Mapping[str, object],
        own: list[SourceRef],
        partners_by_identity: Mapping[tuple[str, str], list[tuple[str, str]]],
        *,
        mode: Literal["add", "replace"],
        off: frozenset[str],
        gid: int,
    ) -> game_match.Decision | None:
        """Find a partner by catalog identity, even for a manually renamed game."""
        held = {(ref.site, ref.external_id) for ref in own}
        held_sites = {ref.site for ref in own}
        ignored_keys = set(
            database.normalize_ignored_sources(game.get("ignored_sources"))
        )
        choices: dict[str, game_match.ScoredCandidate] = {}
        for own_ref in own:
            partners = partners_by_identity.get((own_ref.site, own_ref.external_id), ())
            for partner_site, partner_id in partners:
                if (partner_site, partner_id) in held:
                    continue
                if partner_site in held_sites and (
                    mode == "add" or partner_site not in THREAD_COLUMNS
                ):
                    continue
                if not source_in_use(
                    game,
                    SourceRef(partner_site, partner_id, "", origin="group"),
                    off=off,
                ):
                    continue
                if f"{partner_site}:{partner_id}" in ignored_keys:
                    continue
                if partner_site in THREAD_COLUMNS:
                    if not partner_id.isascii() or not partner_id.isdigit():
                        continue
                    col = "f95_id" if partner_site == "f95" else "lc_id"
                    rows = conn.execute(
                        f"SELECT key, title FROM games WHERE {col} = ?",
                        (int(partner_id),),
                    )
                else:
                    rows = conn.execute(
                        "SELECT games.key, games.title FROM entry_ids JOIN games USING (key) "
                        + "WHERE kind = ? AND value = ?",
                        (partner_site, partner_id),
                    )
                row = cast(tuple[str, str] | None, rows.fetchone())
                if row is None:
                    continue
                scored = game_match.ScoredCandidate(
                    key=row[0],
                    title=row[1],
                    score=1.0,
                    exact=True,
                    supplied=(partner_site, partner_id),
                )
                candidate = match_selection.build_match_candidate(
                    conn, scored, exclude_id=gid
                )
                if candidate is None:
                    continue
                if partner_site == "f95" and not candidate.get("f95_url"):
                    continue
                if partner_site == "lc" and not candidate.get("lc_url"):
                    continue
                _ = choices.setdefault(scored.key, scored)
        if not choices:
            return None
        return game_match.decide_partners(
            conn,
            list(choices.values()),
            known_ids=[
                (ref.site, ref.external_id)
                for ref in own
                if ref.site not in THREAD_COLUMNS
            ],
            name=str(game.get("title") or ""),
            path=str(game.get("exe_path") or ""),
        )

    def _own_live_exclude_keys(
        self,
        conn: sqlite3.Connection,
        own: list[SourceRef],
        off: frozenset[str],
    ) -> set[str]:
        """Discover keys that hold only the game's current live threads (no new target)."""
        own_f95 = next(
            (ref.external_id for ref in own if ref.site == "f95"),
            "",
        )
        own_lc = next(
            (ref.external_id for ref in own if ref.site == "lc"),
            "",
        )
        lc_enabled = lewdcorner.setting_enabled(database.get_setting("lc_enabled"))
        lc_plus = database.lc_plus_effective()
        exclude: set[str] = set()
        for site, thread_id in (("f95", own_f95), ("lc", own_lc)):
            if not thread_id or not thread_id.isascii() or not thread_id.isdigit():
                continue
            col = "f95_id" if site == "f95" else "lc_id"
            rows = cast(
                list[tuple[str, int | None, int | None, str]],
                conn.execute(
                    f"SELECT key, f95_id, lc_id, lc_tier FROM games WHERE {col} = ?",
                    (int(thread_id),),
                ).fetchall(),
            )
            for key, f95_id, lc_id, lc_tier in rows:
                has_other_f95 = (
                    f95_id is not None and "f95" not in off and str(f95_id) != own_f95
                )
                lc_usable = (
                    lc_id is not None
                    and "lc" not in off
                    and lc_enabled
                    and (str(lc_tier or "").casefold() != "premium" or lc_plus)
                )
                has_other_lc = lc_usable and str(lc_id) != own_lc
                if not has_other_f95 and not has_other_lc:
                    exclude.add(key)
        return exclude

    def match_game_names(self, items: object = None) -> dict[str, object]:
        """Match up to 500 `{name, folder}` items against the local Discover index."""
        if problem := self._discover_unavailable():
            return problem
        if not isinstance(items, list):
            return {
                "success": False,
                "error": msg("internal.discover.invalid_items_list"),
            }
        raw_items = cast(list[object], items)
        if len(raw_items) > _MAX_MATCH_ITEMS:
            return {
                "success": False,
                "error": msg(
                    "discover.message.too_many_items_maximum", limit=_MAX_MATCH_ITEMS
                ),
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
                    results.append(
                        match_selection.build_match_result(conn, decision, version)
                    )
        except (sqlite3.Error, OSError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("common.message.could_not_read_catalog"),
            }
        return {"success": True, "results": results}

    def match_library_games(
        self, game_ids: object = None, include_live: object = False
    ) -> dict[str, object]:
        """Match up to 500 library games against catalog groups and the Discover index."""
        if problem := self._discover_unavailable():
            return problem
        if not isinstance(game_ids, list):
            return {
                "success": False,
                "error": msg("internal.discover.invalid_game_ids_list"),
            }
        raw_ids = cast(list[object], game_ids)
        if len(raw_ids) > _MAX_MATCH_ITEMS:
            return {
                "success": False,
                "error": msg(
                    "add.match_review.too_many_games_maximum", limit=_MAX_MATCH_ITEMS
                ),
            }
        include_live_flag = include_live is True
        ids: list[int] = []
        seen_ids: set[int] = set()
        for raw_id in raw_ids:
            gid = self._coerce_db_id(raw_id)
            if gid is not None and gid not in seen_ids:
                seen_ids.add(gid)
                ids.append(gid)

        games_by_id = {
            int(str(record["id"])): record
            for record in (database.get_games_by_ids(ids) if ids else [])
        }
        loaded: list[tuple[int, dict[str, object], list[SourceRef]]] = []
        thread_identities: list[tuple[str, str]] = []
        for gid in ids:
            game = games_by_id.get(gid)
            if game is None:
                continue
            own = game_identities(game)
            loaded.append((gid, game, own))
            for ref in own:
                if ref.site in THREAD_COLUMNS:
                    thread_identities.append((ref.site, ref.external_id))

        removed: set[tuple[str, str]] = (
            game_lookup.removed_catalog_sources(thread_identities)
            if thread_identities
            else set()
        )
        off = sites_off()

        eligible: list[
            tuple[
                int,
                dict[str, object],
                list[SourceRef],
                Literal["add", "replace"],
                list[str],
            ]
        ] = []
        all_own_identities: list[tuple[str, str]] = []
        skipped: list[int] = []
        for gid, game, own in loaded:
            own_threads = [ref for ref in own if ref.site in THREAD_COLUMNS]
            removed_sites = [
                ref.site
                for ref in own_threads
                if (ref.site, ref.external_id) in removed
            ]
            mode: Literal["add", "replace"]
            if not own_threads:
                mode = "add"
            elif removed_sites:
                mode = "replace"
            elif all(ref.site in off for ref in own_threads):
                mode = "add"
            elif include_live_flag:
                mode = "replace"
            else:
                # A working thread stays; the game can still gain additions.
                mode = "add"
            eligible.append((gid, game, own, mode, removed_sites))
            for ref in own:
                all_own_identities.append((ref.site, ref.external_id))

        partners_by_identity = (
            game_lookup.catalog_group_partners(all_own_identities)
            if all_own_identities
            else {}
        )

        from core.dlsite_import import owned_game_ids

        from core.sources.game_sources import sources_for_games_detailed

        records = list(games_by_id.values())
        dlsite_owned = owned_game_ids(records)
        details = sources_for_games_detailed(records)
        shown_by_id: dict[int, set[tuple[str, str]]] = {}
        unseen: dict[str, set[str]] = {}
        no_additions: list[int] = []
        results: dict[str, dict[str, object]] = {}
        try:
            with closing(game_match.open_index(self.discover_index.path)) as conn:
                for gid, game, own, mode, removed_sites in eligible:
                    title = str(game.get("title") or "")
                    exe_path = str(game.get("exe_path") or "")
                    folder = game_match.folder_name_for_exe(exe_path)
                    partner_decision = self._group_partner_decision(
                        conn,
                        game,
                        own,
                        partners_by_identity,
                        mode=mode,
                        off=off,
                        gid=gid,
                    )
                    if partner_decision is not None:
                        _fc, folder_version = (
                            game_match.query_name(folder) if folder else ("", "")
                        )
                        _nc, name_version = (
                            game_match.query_name(title) if title else ("", "")
                        )
                        decision = partner_decision
                        if (
                            mode == "replace"
                            and not removed_sites
                            and all(
                                c.supplied and c.supplied[0] not in THREAD_COLUMNS
                                for c in decision.candidates
                            )
                        ):
                            mode = "add"
                        version = folder_version or name_version
                    else:
                        exclude_keys: set[str] = (
                            self._own_live_exclude_keys(conn, own, off)
                            if include_live_flag and mode == "replace"
                            else set()
                        )
                        decision, version = game_match.match_against_conn(
                            conn,
                            self.discover_index.path,
                            self._game_match_cache,
                            name=title,
                            folder=folder,
                            path=exe_path,
                            exclude_keys=exclude_keys,
                            known_ids=[
                                (ref.site, ref.external_id)
                                for ref in own
                                if ref.site not in THREAD_COLUMNS
                            ],
                        )
                    result = match_selection.build_match_result(
                        conn,
                        decision,
                        version,
                        exclude_id=gid,
                        folder=folder,
                        mode=mode,
                        removed_sites=removed_sites,
                        own_sites={ref.site for ref in own},
                        rejected=rejected_keys(game),
                        game=game,
                        off=off,
                    )
                    if mode == "add":
                        detail = details.get(gid)
                        shown = (
                            {
                                (ref.site, ref.external_id)
                                for ref in detail.sources
                                if ref.origin == "group"
                            }
                            if detail
                            else set[tuple[str, str]]()
                        )
                        shown_by_id[gid] = shown
                        held = {ref.site for ref in own}
                        for candidate in cast(
                            list[dict[str, object]], result["candidates"]
                        ):
                            for item in cast(
                                list[dict[str, str]], candidate["identities"]
                            ):
                                if (
                                    item["site"] not in held
                                    and (item["site"], item["id"]) not in shown
                                ):
                                    unseen.setdefault(item["site"], set()).add(
                                        item["id"]
                                    )
                    results[str(gid)] = result
        except (sqlite3.Error, OSError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("common.message.could_not_read_catalog"),
            }
        from core.sources.issues import owned_dlsite_worknos, partner_values

        values = partner_values(unseen)
        owned_worknos: frozenset[str] = (
            owned_dlsite_worknos() if "dlsite" in unseen else frozenset()
        )
        for gid, game, own in loaded:
            if gid not in shown_by_id:
                continue
            result = results[str(gid)]
            adds = _annotate_additions(
                game,
                own,
                result,
                shown=shown_by_id[gid],
                values=values,
                off=off,
                dlsite_owned=gid in dlsite_owned,
                owned_worknos=owned_worknos,
            )
            if own:
                # Review linked games, including conflicts, without applying automatically.
                if adds:
                    result["review_required"] = True
                elif include_live_flag and any(
                    ref.site in THREAD_COLUMNS for ref in own
                ):
                    # Keep the confirmed Unlink action available in Game Detail.
                    result.update(
                        mode="replace",
                        status="none",
                        match=None,
                        candidates=[],
                        conflict=None,
                    )
                else:
                    no_additions.append(gid)
                    del results[str(gid)]
        return {
            "success": True,
            "results": results,
            "skipped": skipped,
            "no_additions": no_additions,
        }

    def _game_links_changed(self, game_id: int) -> None:
        """Follow-up work after a game's threads or links change, as Game Detail does."""
        self.source_resolver.enqueue([game_id])
        self.cover_cache.wake()
        self._schedule_steam_sync()

    def _store_migrate_undo(self, snapshot: MigrateUndoSnapshot) -> str:
        token = secrets.token_urlsafe(24)
        with self._migrate_undo_lock:
            self._migrate_undo_store[token] = snapshot
            while len(self._migrate_undo_store) > _MIGRATE_UNDO_MAX:
                _ = self._migrate_undo_store.popitem(last=False)
        return token

    def apply_game_match(
        self,
        game_id: object = None,
        key: object = "",
        mode: object = "add",
        allow_live: object = False,
        selected: object = None,
    ) -> dict[str, object]:
        """Link or replace a catalog match onto a library game.

        `selected` lists the identity keys (`site:id`, from the candidate's
        `identities`) to store; the others stay catalog partners. Without it,
        only the preview's default identity is stored. An empty list
        stores nothing. Each key must belong to the match.
        """
        return self._apply_game_match(game_id, key, mode, allow_live, selected)

    def _apply_game_match(
        self,
        game_id: object,
        key: object,
        mode: object,
        allow_live: object,
        selected: object,
        *,
        review_revision: str = "",
        review_undo: list[MigrateUndoSnapshot] | None = None,
    ) -> dict[str, object]:
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        if problem := self._discover_unavailable():
            return problem
        if not isinstance(key, str) or not key or len(key) > 200:
            return {
                "success": False,
                "error": _UNKNOWN_GAME,
                "error_code": "unknown_game",
            }
        mode_value: Literal["add", "replace"] = (
            "replace" if mode == "replace" else "add"
        )
        allow_live_flag = allow_live is True
        records = database.get_games_by_ids([gid])
        game = records[0] if records else None
        if game is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "not_found",
            }
        with self._status_lock:
            busy = self._game_busy_reason(gid)
        if busy:
            return {"success": False, "error": busy, "error_code": "game_busy"}
        try:
            card = self._discover_card(key)
            rejected = rejected_keys(game)
            if rejected:
                with closing(game_match.open_index(self.discover_index.path)) as conn:
                    if not rejected.isdisjoint(
                        game_match.group_identity_keys(conn, key)
                    ):
                        return {
                            "success": False,
                            "error_code": "not_eligible",
                            "error": msg("discover.message.match_rejected"),
                        }
        except (sqlite3.Error, OSError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("common.message.could_not_read_catalog"),
            }
        if card is None:
            return {
                "success": False,
                "error": _UNKNOWN_GAME,
                "error_code": "unknown_game",
            }
        f95_url, lc_url, links = match_selection.discover_card_links(
            card, drop_claimed_lc=False, lc_requires_enabled=True
        )
        if conflict := match_selection.find_match_conflict(
            f95_url, lc_url, links, exclude_id=gid
        ):
            return {
                "success": False,
                "error": msg(
                    "add.form.already_in_your_library_hint", title=conflict["title"]
                ),
                "error_code": "conflict",
                "conflict": conflict,
            }
        off = sites_off()
        identities = match_selection.eligible_identities(
            game, match_selection.match_identities(f95_url, lc_url, links), off
        )
        eligible = {item["key"] for item in identities}
        if selected is None:
            own_sites = {ref.site for ref in game_identities(game)}
            default = match_selection.default_identity(
                identities,
                None,
                own_sites=own_sites,
                prefer_sites=(
                    [site for site in own_sites if site in THREAD_COLUMNS]
                    if mode_value == "replace"
                    else ()
                ),
            )
            chosen = {default} if default else set[str]()
        elif isinstance(selected, list) and all(
            isinstance(item, str) for item in cast(list[object], selected)
        ):
            chosen = set(cast(list[str], selected))
            if not chosen <= eligible:
                return {
                    "success": False,
                    "error": msg("add.match_review.selected_link_does_not_belong"),
                    "error_code": "not_eligible",
                }
        else:
            return {
                "success": False,
                "error": msg("internal.discover.invalid_selected_links"),
            }
        if not any(
            item["site"] == "f95" and item["key"] in chosen for item in identities
        ):
            f95_url = ""
        if not any(
            item["site"] == "lc" and item["key"] in chosen for item in identities
        ):
            lc_url = ""
        links = [link for link in links if f"{link['source']}:{link['id']}" in chosen]
        existing_f95 = str(game.get("f95_url") or "").strip()
        existing_lc = str(game.get("lc_url") or "").strip()
        existing_f95_ref = thread_identity("f95", existing_f95)
        existing_lc_ref = thread_identity("lc", existing_lc)

        add_f95 = ""
        add_lc = ""
        if mode_value == "add":
            add_f95 = f95_url if (f95_url and not existing_f95) else ""
            add_lc = lc_url if (lc_url and not existing_lc) else ""
        else:
            check_identities: list[tuple[str, str]] = []
            if (
                not allow_live_flag
                and f95_url
                and existing_f95
                and not f95zone.thread_urls_match(existing_f95, f95_url)
                and existing_f95_ref is not None
            ):
                check_identities.append(("f95", existing_f95_ref.external_id))
            if (
                not allow_live_flag
                and lc_url
                and existing_lc
                and not lewdcorner.thread_urls_match(existing_lc, lc_url)
                and existing_lc_ref is not None
            ):
                check_identities.append(("lc", existing_lc_ref.external_id))
            removed: set[tuple[str, str]] = (
                game_lookup.removed_catalog_sources(check_identities)
                if check_identities
                else set()
            )
            # A current thread is kept unless `allow_live`; the call fails only
            # when it would then change no thread at all.
            refused_label = ""
            if f95_url:
                if not existing_f95:
                    add_f95 = f95_url
                elif not f95zone.thread_urls_match(existing_f95, f95_url):
                    if allow_live_flag or (
                        existing_f95_ref is not None
                        and ("f95", existing_f95_ref.external_id) in removed
                    ):
                        add_f95 = f95_url
                    else:
                        refused_label = "F95Zone"
            if lc_url:
                if not existing_lc:
                    add_lc = lc_url
                elif not lewdcorner.thread_urls_match(existing_lc, lc_url):
                    if allow_live_flag or (
                        existing_lc_ref is not None
                        and ("lc", existing_lc_ref.external_id) in removed
                    ):
                        add_lc = lc_url
                    else:
                        refused_label = refused_label or "LewdCorner"
            if refused_label and not add_f95 and not add_lc:
                return {
                    "success": False,
                    "error": msg(
                        "discover.message.cannot_replace_current_thread",
                        site=refused_label,
                    ),
                    "error_code": "live_thread",
                }

        updates: dict[str, object] = {}
        if add_f95:
            updates["f95_url"] = add_f95
        if add_lc:
            updates["lc_url"] = add_lc

        if review_revision:
            # The match and owner lookups can take time. Do not apply a
            # review to a game changed while those checks were running.
            current = database.get_games_by_ids([gid])
            if not current or game_revision(current[0]) != review_revision:
                return {
                    "success": False,
                    "error_code": "changed",
                    "error": msg("add.match_review.game_changed_after_review"),
                }
        snapshot_state = database.snapshot_thread_reset_state(gid)
        if snapshot_state is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "not_found",
            }
        snapshot_cols, snapshot_f95_posts = snapshot_state

        links_to_add: list[dict[str, str]] = []
        try:
            if updates:
                applied = database.update_game(gid, updates)
                if add_f95:
                    add_f95 = str(applied.get("f95_url") or add_f95)
                if add_lc:
                    add_lc = str(applied.get("lc_url") or add_lc)
            existing_sources = {link["source"] for link in database.get_game_links(gid)}
            links_to_add = [
                link for link in links if link["source"] not in existing_sources
            ]
            if links_to_add:
                database.add_game_links(gid, links_to_add, origin="user")
        except sqlite3.IntegrityError as exc:
            return self._integrity_error_response(exc)
        except (sqlite3.Error, ValueError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("discover.message.could_not_save_game_links"),
            }

        changed = bool(updates or links_to_add)
        version_skipped = ""
        if changed:
            installed_version = str(game.get("version") or "").strip()
            added_sites = {link["source"] for link in links_to_add} | {
                site for site, col in THREAD_COLUMNS.items() if col in updates
            }
            if added_sites & THREAD_COLUMNS.keys() or any(
                ref.site in THREAD_COLUMNS for ref in sources_in_use(game, off=off)
            ):
                added_sites.discard("ryuugames")
            catalog_version = next(
                (
                    value
                    for site, value in match_selection.source_versions(
                        card, identities
                    ).items()
                    if site in added_sites and value
                ),
                "",
            )
            if (
                database.is_game_installed(game)
                and installed_version
                and catalog_version
                and actionable_remote_version(catalog_version)
                and compare_versions(installed_version, catalog_version) is None
            ):
                _ = database.update_game(gid, {"skipped_version": catalog_version})
                version_skipped = catalog_version

        undo_token = ""
        if changed:
            after_f95 = add_f95 if add_f95 else existing_f95
            after_lc = add_lc if add_lc else existing_lc
            after_state = database.snapshot_thread_reset_state(gid) if updates else None
            snapshot = MigrateUndoSnapshot(
                review_after=after_state[0] if after_state else None,
                game_id=gid,
                before_f95_url=existing_f95,
                before_lc_url=existing_lc,
                after_f95_url=after_f95,
                after_lc_url=after_lc,
                columns=snapshot_cols,
                f95_post_links=tuple(snapshot_f95_posts),
                added_links=tuple(
                    (link["source"], link["id"]) for link in links_to_add
                ),
                version_skipped=version_skipped,
            )
            if review_undo is None:
                undo_token = self._store_migrate_undo(snapshot)
            else:
                review_undo.append(snapshot)
            self._game_links_changed(gid)
        return {
            "success": True,
            "changed_game_ids": [gid] if changed else [],
            "undo_token": undo_token,
            "version_skipped": version_skipped,
            "added": {
                "f95_url": add_f95,
                "lc_url": add_lc,
                "links": links_to_add,
            },
        }

    def unlink_game_thread(
        self,
        game_id: object = None,
        site: object = "",
        allow_live: object = False,
    ) -> dict[str, object]:
        """Remove a game's F95 or LC thread, keeping its other sources."""
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        site_key = site.strip().lower() if isinstance(site, str) else ""
        if site_key not in THREAD_COLUMNS:
            return {
                "success": False,
                "error": msg("internal.discover.invalid_thread_site"),
            }
        allow_live_flag = allow_live is True
        game = database.get_game(gid)
        if game is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "not_found",
            }
        with self._status_lock:
            busy = self._game_busy_reason(gid)
        if busy:
            return {"success": False, "error": busy, "error_code": "game_busy"}

        existing_f95 = str(game.get("f95_url") or "").strip()
        existing_lc = str(game.get("lc_url") or "").strip()
        existing_url = existing_f95 if site_key == "f95" else existing_lc
        if not existing_url:
            return {
                "success": True,
                "changed_game_ids": [],
                "undo_token": "",
                "site": site_key,
            }
        existing_ref = thread_identity(site_key, existing_url)
        if not allow_live_flag:
            removed: set[tuple[str, str]] = (
                game_lookup.removed_catalog_sources(
                    [(site_key, existing_ref.external_id)]
                )
                if existing_ref is not None
                else set()
            )
            if (
                existing_ref is None
                or (site_key, existing_ref.external_id) not in removed
            ):
                label = "F95Zone" if site_key == "f95" else "LewdCorner"
                return {
                    "success": False,
                    "error": msg(
                        "discover.message.cannot_unlink_current_thread", site=label
                    ),
                    "error_code": "live_thread",
                }

        snapshot_state = database.snapshot_thread_reset_state(gid)
        if snapshot_state is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "not_found",
            }
        snapshot_cols, snapshot_f95_posts = snapshot_state

        column = THREAD_COLUMNS[site_key]
        try:
            _ = database.update_game(gid, {column: ""})
        except sqlite3.IntegrityError as exc:
            return self._integrity_error_response(exc)
        except (sqlite3.Error, ValueError) as exc:
            return {
                "success": False,
                "error": str(exc)
                or msg("discover.message.could_not_unlink_game_thread"),
            }

        after_f95 = "" if site_key == "f95" else existing_f95
        after_lc = "" if site_key == "lc" else existing_lc
        after_state = database.snapshot_thread_reset_state(gid)
        undo_token = self._store_migrate_undo(
            MigrateUndoSnapshot(
                review_after=after_state[0] if after_state else None,
                game_id=gid,
                before_f95_url=existing_f95,
                before_lc_url=existing_lc,
                after_f95_url=after_f95,
                after_lc_url=after_lc,
                columns=snapshot_cols,
                f95_post_links=tuple(snapshot_f95_posts),
                added_links=(),
            )
        )
        self._game_links_changed(gid)
        return {
            "success": True,
            "changed_game_ids": [gid],
            "undo_token": undo_token,
            "site": site_key,
        }

    @staticmethod
    def _thread_field_matches(site: str, current: str, expected: str) -> bool:
        if not current and not expected:
            return True
        if not current or not expected:
            return False
        if site == "f95":
            return f95zone.thread_urls_match(current, expected)
        return lewdcorner.thread_urls_match(current, expected)

    def undo_game_match(
        self, game_id: object = None, added: object = None, token: object = ""
    ) -> dict[str, object]:
        """Undo an `apply_game_match` or `unlink_game_thread`, if still unchanged."""
        return self._undo_game_match(game_id, added, token)

    def _undo_game_match(
        self,
        game_id: object,
        added: object = None,
        token: object = "",
        *,
        review_snapshot: MigrateUndoSnapshot | None = None,
    ) -> dict[str, object]:
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }

        resolved_token = ""
        if isinstance(token, str) and token.strip():
            resolved_token = token.strip()
        elif isinstance(added, str) and added.strip():
            resolved_token = added.strip()
        elif isinstance(added, Mapping):
            raw_tok = cast(Mapping[str, object], added).get("undo_token")
            if isinstance(raw_tok, str) and raw_tok.strip():
                resolved_token = raw_tok.strip()

        game = database.get_game(gid)
        if game is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "not_found",
            }
        with self._status_lock:
            busy = self._game_busy_reason(gid)
        if busy:
            return {"success": False, "error": busy, "error_code": "game_busy"}

        if resolved_token or review_snapshot is not None:
            snapshot = review_snapshot
            if snapshot is None:
                with self._migrate_undo_lock:
                    snapshot = self._migrate_undo_store.get(resolved_token)
            if snapshot is None or snapshot.game_id != gid:
                return {
                    "success": False,
                    "error": msg(
                        "add.match_review.undo_information_no_longer_available"
                    ),
                    "error_code": "undo_expired",
                }
            current_f95 = str(game.get("f95_url") or "").strip()
            current_lc = str(game.get("lc_url") or "").strip()
            if not self._thread_field_matches(
                "f95", current_f95, snapshot.after_f95_url
            ) or not self._thread_field_matches(
                "lc", current_lc, snapshot.after_lc_url
            ):
                return {
                    "success": False,
                    "error": msg(
                        "discover.message.games_threads_changed_after_migrate"
                    ),
                    "error_code": "thread_changed",
                }
            # A normal migration restores tracking for the previous thread.
            # A refresh of the new thread and edits to protected fields are safe:
            # restore_thread_reset_state preserves the current locked values.
            # Approval from automatic review keeps its stricter snapshot guard.
            if snapshot.review_after is not None and any(
                game.get(field) != value
                for field, value in snapshot.review_after.items()
                if review_snapshot is not None
                or field in ("skipped_version", "lc_mode")
            ):
                return {
                    "success": False,
                    "error_code": "details_changed",
                    "error": msg(
                        "discover.message.games_thread_details_changed_after_approval"
                    ),
                }
            if review_snapshot is not None or snapshot.added_links:
                # Review starts from an unlinked game. A later store link
                # edit protects the entire row, including any added thread.
                links = {
                    (link["source"], link["id"])
                    for link in database.get_game_links(gid)
                }
                if not links.issuperset(snapshot.added_links) or (
                    review_snapshot is not None and links != set(snapshot.added_links)
                ):
                    return {
                        "success": False,
                        "error_code": "links_changed",
                        "error": msg(
                            "discover.message.games_links_changed_after_approval"
                        ),
                    }
            url_updates: dict[str, object] = {}
            if not self._thread_field_matches(
                "f95", current_f95, snapshot.before_f95_url
            ):
                url_updates["f95_url"] = snapshot.before_f95_url
            if not self._thread_field_matches("lc", current_lc, snapshot.before_lc_url):
                url_updates["lc_url"] = snapshot.before_lc_url
            threads_kept = self._thread_field_matches(
                "f95", snapshot.before_f95_url, snapshot.after_f95_url
            ) and self._thread_field_matches(
                "lc", snapshot.before_lc_url, snapshot.after_lc_url
            )
            try:
                if url_updates:
                    _ = database.update_game(gid, url_updates)
                if not threads_kept:
                    _ = database.restore_thread_reset_state(
                        gid, snapshot.columns, snapshot.f95_post_links
                    )
                elif snapshot.version_skipped and (
                    str(game.get("skipped_version") or "").strip()
                    == snapshot.version_skipped
                ):
                    # Store links only: no thread state was reset, so newer
                    # update-check results stay. Only the skip goes back.
                    _ = database.update_game(
                        gid,
                        {
                            "skipped_version": str(
                                snapshot.columns.get("skipped_version") or ""
                            )
                        },
                    )
                removed_links = (
                    database.remove_game_links(
                        gid, list(snapshot.added_links), origin="user"
                    )
                    if snapshot.added_links
                    else 0
                )
            except sqlite3.IntegrityError as exc:
                return self._integrity_error_response(exc)
            except (sqlite3.Error, ValueError) as exc:
                return {
                    "success": False,
                    "error": str(exc)
                    or msg("discover.message.could_not_undo_game_migration"),
                }
            if resolved_token:
                with self._migrate_undo_lock:
                    _ = self._migrate_undo_store.pop(resolved_token, None)
            self._game_links_changed(gid)
            return {
                "success": True,
                "changed_game_ids": [gid],
                "restored": True,
                "removed": {
                    "f95_url": "f95_url" in url_updates and not snapshot.before_f95_url,
                    "lc_url": "lc_url" in url_updates and not snapshot.before_lc_url,
                    "links": removed_links,
                },
            }

        if not isinstance(added, Mapping):
            return {
                "success": False,
                "error": msg("internal.discover.invalid_undo_payload"),
            }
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
            return {
                "success": False,
                "error": str(exc) or msg("discover.message.could_not_undo_game_links"),
            }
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


def _annotate_additions(
    game: Mapping[str, object],
    own: Collection[SourceRef],
    result: dict[str, object],
    *,
    shown: set[tuple[str, str]],
    values: Mapping[tuple[str, str], Mapping[str, object]],
    off: Collection[str],
    dlsite_owned: bool,
    owned_worknos: Collection[str],
) -> bool:
    """Give each candidate the benefits of its identities on empty sites.

    Each candidate gets `benefits` (`{identity key: [benefit, ...]}`) and
    `useful` (it is not owned by another game and adds at least one
    benefit). Returns whether any candidate adds a benefit, owned
    elsewhere or not.
    """
    from core.sources.issues import addition_benefits, addition_context

    raw_candidates = result.get("candidates")
    if not isinstance(raw_candidates, list):
        return False
    candidates = cast(list[dict[str, object]], raw_candidates)
    held = {ref.site for ref in own}
    context = addition_context(sources_in_use(game, off=off), dlsite_owned=dlsite_owned)
    open_ids: list[tuple[dict[str, object], dict[str, str]]] = []
    for candidate in candidates:
        for item in cast(list[dict[str, str]], candidate.get("identities") or []):
            if item["site"] not in held and item["site"] not in off:
                open_ids.append((candidate, item))
    any_benefit = False
    for candidate in candidates:
        candidate["benefits"] = {}
        candidate["useful"] = False
    for candidate, item in open_ids:
        benefits = addition_benefits(
            game,
            context,
            item["site"],
            item["id"],
            shown=(item["site"], item["id"]) in shown,
            values=values.get((item["site"], item["id"]), {}),
            owned_worknos=owned_worknos,
        )
        if not benefits:
            continue
        cast(dict[str, list[str]], candidate["benefits"])[item["key"]] = list(benefits)
        any_benefit = True
        if candidate.get("conflict") is None:
            candidate["useful"] = True
    if own:
        for candidate in candidates:
            choices = cast(dict[str, list[str]], candidate["benefits"])
            if choices and candidate.get("selected") not in choices:
                candidate["selected"] = next(iter(choices))
    return any_benefit

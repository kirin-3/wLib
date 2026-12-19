# SPDX-License-Identifier: GPL-3.0-or-later
"""PyWebView bridge methods for game sources, primary source, ignore and field reset (design D9)."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import cast

from core import database, lewdcorner
from core.catalog_format import RELATION_AMBIGUOUS
from core.api_mixins.base import ApiBase
from core.metadata_locks import effective_locked_fields, is_metadata_locked
from core.metadata_preferences import (
    PERSONAL_FIELDS_COLUMN,
    effective_order,
    field_choices,
    personal_fields,
    read_field_orders,
)
from core.sources.base import RESOLVED_FIELDS, Capability, SourceProvider, SourceRef
from core.sources.game_sources import (
    LISTING_OWN,
    SourceListing,
    sources_for_games_detailed,
)
from core.source_choices import (
    FORUM_PROVIDERS,
    SOURCE_LISTINGS_COLUMN,
    normalize_listing_id,
    sites_off,
)
from core.sources.identity import (
    game_identities,
    listing_choices,
    same_listing,
    source_in_use,
)
from core.sources.registry import PROVIDER_IDS, get_provider, provider_order
from core.sources.resolve import (
    choose,
    decide,
    effective_primary,
    user_set_fields,
    values_equal,
)
from core.sources.service import (
    effective_source_state,
    snapshot_game_undo_fields,
    source_values_for_game,
)


def _load_game_with_links(game_id: int) -> dict[str, object] | None:
    game = database.get_game(game_id)
    if game is None:
        return None
    game["links"] = database.get_game_links(game_id)
    return game


def _attach_problem(game: Mapping[str, object], ref: SourceRef) -> str:
    """Why a catalog partner cannot be saved to the game ("" when it can).

    A partner fills only an empty site, and never one another game owns.
    """
    from core.store_links import link_from_id

    gid = int(str(game["id"]))
    if ref.site == "f95":
        if str(game.get("f95_url") or "").strip():
            return "The game already has an F95Zone thread"
        if database.find_game_by_f95_url(ref.url, exclude_id=gid):
            return "Another game in your library has this thread"
        return ""
    if ref.site == "lc":
        if str(game.get("lc_url") or "").strip():
            return "The game already has a LewdCorner thread"
        if database.find_game_by_lc_url(ref.url, exclude_id=gid):
            return "Another game in your library has this thread"
        return ""
    link = link_from_id(ref.site, ref.external_id)
    if link is None:
        return "This link cannot be saved"
    links = cast(list[Mapping[str, object]], game.get("links") or [])
    if any(str(item.get("source") or "") == ref.site for item in links):
        return "The game already has a link for this site"
    if [
        other
        for other in database.find_games_by_links([cast(Mapping[str, object], link)])
        if other != gid
    ]:
        return "Another game in your library has this link"
    return ""


def _dev_status(
    provider: SourceProvider | None, ref: SourceRef, row: Mapping[str, object] | None
) -> str:
    """A status source's last status for this ID: `completed`, `abandoned`,
    `ongoing` (read, neither of them) or "" (never read)."""
    if provider is None or Capability.DEV_STATUS not in provider.capabilities:
        return ""
    if row is None or str(row.get("external_id") or "") != ref.external_id:
        return ""
    if not row.get("status_at"):
        return ""
    status = str(row.get("dev_status") or "")
    return status if status in ("completed", "abandoned") else "ongoing"


class SourcesMixin(ApiBase):
    """Bridge methods exposed for the Game Details Sources section and field resets."""

    def get_game_sources(self, game_id: object) -> dict[str, object]:
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {"success": False, "error": "Invalid game id"}
        game = _load_game_with_links(gid)
        if game is None:
            return {
                "success": False,
                "error": "Game not found",
                "error_code": "game_not_found",
            }

        detail = sources_for_games_detailed([game]).get(gid)
        active = detail.sources if detail is not None else []
        ignored = detail.ignored if detail is not None else []

        stored_primary = database.normalize_primary_source(game.get("primary_source"))
        active_primary = effective_primary(active, stored_primary)
        values = source_values_for_game(game, active)
        chosen = choose(game, active, values, primary=stored_primary)
        user_set = user_set_fields(game, chosen)

        source_rows: list[dict[str, object]] = []
        states = database.get_game_source_states([gid]).get(gid, {})
        off = sites_off()
        turned_off = [
            ref
            for ref in game_identities(game)
            if not source_in_use(game, ref, off=off)
        ]
        own_keys = {ref.key for ref in turned_off}
        from core import game_lookup

        # Optional community evidence of each active listing (catalog only).
        observations = game_lookup.catalog_listing_observations(
            [(ref.site, ref.external_id) for ref in active]
        )
        for ref in sorted(
            [*active, *turned_off], key=lambda ref: provider_order(ref.site)
        ):
            provider = get_provider(ref.site)
            src_vals: Mapping[str, object] = (
                {} if ref in turned_off else values.get(ref.site, {})
            )
            source_rows.append(
                {
                    "site": ref.site,
                    "display_name": provider.display_name if provider else ref.site,
                    "external_id": ref.external_id,
                    "url": ref.url,
                    "origin": ref.origin,
                    "primary": ref.site == active_primary,
                    "ignored": False,
                    "turned_off": ref in turned_off,
                    # Turned off for every game in Settings, not for this one.
                    "site_off": ref.site in off,
                    "rating": str(src_vals.get("rating") or ""),
                    "rating_count": database.coerce_rating_count(
                        src_vals.get("rating_count")
                    ),
                    "dev_status": _dev_status(provider, ref, states.get(ref.site)),
                    # A catalog partner the user can save to the game.
                    "attachable": ref.origin == "group"
                    and ref.site not in off
                    and not _attach_problem(game, ref),
                    "observations": {}
                    if ref in turned_off
                    else observations.get((ref.site, ref.external_id), {}),
                }
            )

        ignored_rows: list[dict[str, object]] = []
        for ref in ignored:
            if ref.key in own_keys or ref.site in off:
                continue
            provider = get_provider(ref.site)
            ignored_rows.append(
                {
                    "site": ref.site,
                    "display_name": provider.display_name if provider else ref.site,
                    "external_id": ref.external_id,
                    "url": ref.url,
                    "origin": "group",
                    "primary": False,
                    "ignored": True,
                    "rating": "",
                    "rating_count": None,
                }
            )

        return {
            "success": True,
            "game_id": gid,
            "primary_source": stored_primary,
            "effective_primary": active_primary,
            # True only for a primary the user saved; a built-in default is
            # shown but never saved as the primary.
            "primary_explicit": bool(stored_primary)
            and stored_primary == active_primary,
            "sources": source_rows,
            "ignored_sources": ignored_rows,
            "user_set": user_set,
        }

    def get_game_field_explanations(self, game_id: object) -> dict[str, object]:
        """Why each shared field shows its value, from local data only.

        Reads the library, the stored evidence and the local catalog; it never
        sends a request, enables a site or reveals values of a source the game
        cannot use (sites turned off, ignored or restricted sources give no
        candidate).
        """
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {"success": False, "error": "Invalid game id"}
        game = _load_game_with_links(gid)
        if game is None:
            return {
                "success": False,
                "error": "Game not found",
                "error_code": "game_not_found",
            }
        detail = sources_for_games_detailed([game]).get(gid)
        active = detail.sources if detail is not None else []
        stored_primary = database.normalize_primary_source(game.get("primary_source"))
        values, evidence = effective_source_state(game, active)
        from core.sources.field_state import blocked_cover, unavailable_origins

        by_game = database.get_field_origins([gid])
        origins = by_game.get(gid, {})
        blocked = unavailable_origins(by_game)
        if blocked_cover(game, origins, blocked):
            game["cover_image_path"] = ""
        chosen = choose(game, active, values, primary=stored_primary)
        protected = (effective_locked_fields(game) & set(RESOLVED_FIELDS)) | set(
            user_set_fields(game, chosen)
        )
        orders = read_field_orders()
        decisions, candidates = decide(
            game,
            active,
            values,
            primary=stored_primary,
            evidence=evidence,
            protected=frozenset(protected),
            orders=orders,
        )
        choices = field_choices(game)
        copied = personal_fields(game)
        locked = effective_locked_fields(game)
        user_set = user_set_fields(game, chosen)
        fields: list[dict[str, object]] = []
        for name in RESOLVED_FIELDS:
            decision = decisions[name]
            provider = get_provider(decision.site) if decision.site else None
            origin = origins.get(name)
            if origin and (origin.site, origin.external_id) in blocked:
                origin = None
            compared: list[dict[str, object]] = []
            for item in candidates:
                raw_value = item.values.get(name)
                text = raw_value.strip() if isinstance(raw_value, str) else ""
                if not text:
                    continue
                item_provider = get_provider(item.site)
                seen = item.evidence.get(name)
                compared.append(
                    {
                        "site": item.site,
                        "external_id": item.external_id,
                        "display_name": item_provider.display_name
                        if item_provider
                        else item.site,
                        "value": text,
                        "rating_count": database.coerce_rating_count(
                            item.values.get("rating_count")
                        )
                        if name == "rating"
                        else None,
                        "path": seen.path if seen else "",
                        "observed_at": seen.observed_at if seen else "",
                        # The choice that following this listing would save.
                        "choice": item.site
                        if item.site in FORUM_PROVIDERS
                        else f"{item.site}:{item.external_id}",
                    }
                )
            fields.append(
                {
                    "field": name,
                    # This game's choice for the field ("" inherits) and, when
                    # it gave no value, the same choice reported as dormant.
                    "choice": choices.get(name, ""),
                    "dormant": decision.dormant,
                    "personal": name in copied,
                    "user_set": name in user_set,
                    "locked": name in locked,
                    "order": effective_order(name, orders),
                    "candidates": compared,
                    "reason": decision.reason,
                    "value": decision.value,
                    "rating_count": decision.rating_count,
                    "candidate": decision.candidate,
                    "site": decision.site,
                    "display_name": provider.display_name if provider else "",
                    "external_id": decision.external_id,
                    "path": decision.path,
                    "observed_at": decision.observed_at,
                    # Where the stored value was last applied from; None when
                    # unknown (applied before field origins were kept).
                    "origin": {
                        "site": origin.site,
                        "external_id": origin.external_id,
                        "path": origin.path,
                        "observed_at": origin.observed_at,
                        "reason": origin.reason,
                        "current": values_equal(name, game.get(name), origin.value),
                    }
                    if origin is not None
                    else None,
                }
            )
        active_primary = effective_primary(active, stored_primary)
        return {
            "success": True,
            "game_id": gid,
            "primary_source": stored_primary,
            "effective_primary": active_primary,
            "primary_explicit": bool(stored_primary)
            and stored_primary == active_primary,
            "fields": fields,
        }

    def set_game_primary_source(
        self, game_id: object, site: object
    ) -> dict[str, object]:
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {"success": False, "error": "Invalid game id"}
        game = _load_game_with_links(gid)
        if game is None:
            return {
                "success": False,
                "error": "Game not found",
                "error_code": "game_not_found",
            }

        raw_site = str(site or "").strip().lower()
        if raw_site and raw_site not in PROVIDER_IDS:
            return {"success": False, "error": f"Unknown source site: {raw_site}"}
        normalized_site = database.normalize_primary_source(raw_site)

        previous = snapshot_game_undo_fields(game)
        old_primary = database.normalize_primary_source(game.get("primary_source"))
        if normalized_site != old_primary:
            _ = database.update_game(gid, {"primary_source": normalized_site})

        resolved = self.source_resolver.resolve_now([gid])
        changed = (normalized_site != old_primary) or (gid in resolved.changed_ids)
        if changed:
            self.cover_cache.wake()
            self._schedule_steam_sync()
        return {
            "success": True,
            "changed": changed,
            "previous": previous,
            "changed_game_ids": sorted({gid, *resolved.changed_ids}),
        }

    def set_game_source_ignored(
        self,
        game_id: object,
        site: object,
        external_id: object,
        ignored: object,
    ) -> dict[str, object]:
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {"success": False, "error": "Invalid game id"}
        game = _load_game_with_links(gid)
        if game is None:
            return {
                "success": False,
                "error": "Game not found",
                "error_code": "game_not_found",
            }

        normalized_site = str(site or "").strip().lower()
        ext_id = str(external_id or "").strip()
        if normalized_site not in PROVIDER_IDS or not ext_id:
            return {"success": False, "error": "Invalid source identity"}

        if not isinstance(ignored, bool):
            return {"success": False, "error": "Invalid source choice"}
        entry_key = f"{normalized_site}:{ext_id}"
        own = next((ref for ref in game_identities(game) if ref.key == entry_key), None)
        own_lc = own if own is not None and own.site == "lc" else None

        previous = snapshot_game_undo_fields(game, own_lc=own_lc)
        changed = False
        if own_lc is not None:
            # The game's own choice, apart from sites turned off in Settings.
            if source_in_use(game, own_lc, off=()) == ignored:
                updated = database.update_game(
                    gid,
                    {"lc_mode": lewdcorner.mode_for_write(own_lc.url, ignored)},
                    expected_lc_thread_id=own_lc.external_id,
                )
                if not updated:
                    return {"success": False, "error": "LewdCorner thread changed"}
                changed = True
        else:
            # A catalog-group source, the game's own F95 thread or its own
            # store link: its key in ignored sources turns it off (D7). The
            # F95 URL stays saved, so turning it on again restores it.
            old_ignored = database.normalize_ignored_sources(
                game.get("ignored_sources")
            )
            if ignored:
                next_ignored = database.normalize_ignored_sources(
                    [*old_ignored, entry_key]
                )
            else:
                next_ignored = [item for item in old_ignored if item != entry_key]
            if next_ignored != old_ignored:
                _ = database.update_game(gid, {"ignored_sources": next_ignored})
                changed = True

        resolved = self.source_resolver.resolve_now([gid])
        changed = changed or gid in resolved.changed_ids
        if changed:
            self.cover_cache.wake()
            self._schedule_steam_sync()
        return {
            "success": True,
            "changed": changed,
            "previous": previous,
        }

    def attach_game_source(
        self, game_id: object, site: object, external_id: object
    ) -> dict[str, object]:
        """Save a catalog partner the game shows as a source to the game itself.

        Only a partner the game currently derives (its catalog group, the LC
        rules, not cleared or ignored) on a site the game has no own identity
        for, and that no other game owns, is saved.
        """
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {"success": False, "error": "Invalid game id"}
        game = _load_game_with_links(gid)
        if game is None:
            return {
                "success": False,
                "error": "Game not found",
                "error_code": "game_not_found",
            }
        normalized_site = str(site or "").strip().lower()
        ext_id = str(external_id or "").strip()
        if normalized_site not in PROVIDER_IDS or not ext_id:
            return {"success": False, "error": "Invalid source identity"}
        detail = sources_for_games_detailed([game]).get(gid)
        ref = next(
            (
                item
                for item in (detail.sources if detail is not None else [])
                if item.origin == "group"
                and item.site == normalized_site
                and item.external_id == ext_id
            ),
            None,
        )
        if ref is None or ref.site in sites_off():
            return {
                "success": False,
                "error": "This source is not a catalog partner of the game",
                "error_code": "not_eligible",
            }
        if problem := _attach_problem(game, ref):
            return {"success": False, "error": problem, "error_code": "conflict"}
        from core.store_links import link_from_id

        try:
            if ref.site == "f95":
                _ = database.update_game(gid, {"f95_url": ref.url})
            elif ref.site == "lc":
                _ = database.update_game(
                    gid,
                    {"lc_url": ref.url, "lc_mode": lewdcorner.mode_for_write(ref.url)},
                )
            else:
                link = link_from_id(ref.site, ref.external_id)
                if link is None:
                    return {"success": False, "error": "This link cannot be saved"}
                database.add_game_links(
                    gid, [cast(Mapping[str, object], link)], origin="user"
                )
        except (sqlite3.Error, ValueError) as exc:
            return {"success": False, "error": str(exc) or "Could not save the source"}
        _ = self.source_resolver.resolve_now([gid])
        self.cover_cache.wake()
        self._schedule_steam_sync()
        return {"success": True, "changed_game_ids": [gid]}

    def get_game_source_listings(self, game_id: object) -> dict[str, object]:
        """Every listing the game can show, grouped by provider.

        Own identities (several per provider are allowed), catalog group
        partners and related catalog listings (`listing_relations`), each
        with its relation, whether it is the provider's default, the saved
        choice, ignored, and whether it can be chosen. Forum threads other
        than the game's own carry `replace_key`, the catalog match that
        replaces the thread through Migrate; they are only compared here.
        """
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {"success": False, "error": "Invalid game id"}
        game = _load_game_with_links(gid)
        if game is None:
            return {
                "success": False,
                "error": "Game not found",
                "error_code": "game_not_found",
            }
        detail = sources_for_games_detailed([game], with_listings=True).get(gid)
        listings = detail.listings if detail is not None else []
        dormant = detail.dormant if detail is not None else {}
        choices = listing_choices(game)
        from core import game_lookup

        forum = [
            (item.ref.site, item.ref.external_id)
            for item in listings
            if item.ref.site in FORUM_PROVIDERS
            and item.relation not in (LISTING_OWN, RELATION_AMBIGUOUS)
            and not item.ignored
        ]
        replace_keys = game_lookup.catalog_group_keys(forum) if forum else {}
        # Optional community evidence to compare listings; ignored ones give none.
        observations = game_lookup.catalog_listing_observations(
            [
                (item.ref.site, item.ref.external_id)
                for item in listings
                if not item.ignored
            ],
            # Other store listings are comparison candidates, not selections.
            active_stores={(ref.site, ref.external_id) for ref in detail.sources}
            if detail
            else set(),
        )
        # Keep the reset action reachable even if the catalog or the entire
        # provider disappears and there is no fallback listing.
        by_site: dict[str, list[SourceListing]] = {site: [] for site in choices}
        for item in listings:
            by_site.setdefault(item.ref.site, []).append(item)
        providers: list[dict[str, object]] = []
        for site in sorted(by_site, key=provider_order):
            provider = get_provider(site)
            choice = choices.get(site, "")
            rows: list[dict[str, object]] = []
            for item in by_site[site]:
                ref = item.ref
                rows.append(
                    {
                        "site": ref.site,
                        "external_id": ref.external_id,
                        "key": ref.key,
                        "url": ref.url,
                        "relation": item.relation,
                        "evidence": item.evidence,
                        "language": item.language,
                        "own": item.relation == LISTING_OWN,
                        "ignored": item.ignored,
                        "selectable": item.selectable,
                        "default": item.default,
                        "chosen": bool(choice) and same_listing(ref, site, choice),
                        "replace_key": replace_keys.get(
                            (ref.site, ref.external_id), ""
                        ),
                        "observations": {}
                        if item.ignored
                        else observations.get((ref.site, ref.external_id), {}),
                    }
                )
            providers.append(
                {
                    "site": site,
                    "display_name": provider.display_name if provider else site,
                    "chosen_id": choice,
                    "dormant": site in dormant,
                    "listings": rows,
                }
            )
        return {"success": True, "game_id": gid, "providers": providers}

    def set_game_source_listing(
        self, game_id: object, site: object, external_id: object
    ) -> dict[str, object]:
        """Choose the listing a provider uses for this game ("" clears the choice).

        Only a listing the game can show now (its own link or a catalog
        listing that is not ambiguous, not ignored and on a site in use) can
        be chosen. A catalog listing is followed for values only: it is never
        saved as a link and never grants a purchase or a live check. F95 and
        LC threads are never chosen here; another thread replaces the game's
        thread only through Migrate (`error_code` `needs_replacement`).
        `previous` restores the earlier choice with `update_game` (Undo).
        """
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {"success": False, "error": "Invalid game id"}
        if not isinstance(site, str) or not isinstance(external_id, str | int):
            return {"success": False, "error": "Invalid source identity"}
        normalized_site = site.strip().lower()
        if normalized_site not in PROVIDER_IDS:
            return {"success": False, "error": f"Unknown source site: {site}"}
        if normalized_site in FORUM_PROVIDERS:
            return {
                "success": False,
                "error": "Use Migrate to replace this game's thread",
                "error_code": "needs_replacement",
            }
        listing_id = normalize_listing_id(normalized_site, external_id)
        if str(external_id).strip() and not listing_id:
            return {"success": False, "error": "Invalid source identity"}
        game = _load_game_with_links(gid)
        if game is None:
            return {
                "success": False,
                "error": "Game not found",
                "error_code": "game_not_found",
            }
        with self._status_lock:
            busy = self._game_busy_reason(gid)
        if busy:
            return {"success": False, "error": busy, "error_code": "game_busy"}
        if listing_id:
            detail = sources_for_games_detailed([game], with_listings=True).get(gid)
            eligible = any(
                item.selectable and same_listing(item.ref, normalized_site, listing_id)
                for item in (detail.listings if detail is not None else [])
            )
            if not eligible:
                return {
                    "success": False,
                    "error": "This listing cannot be used for this game now",
                    "error_code": "not_eligible",
                }
        previous = snapshot_game_undo_fields(game)
        choices = listing_choices(game)
        next_choices = dict(choices)
        if listing_id:
            next_choices[normalized_site] = listing_id
        else:
            _ = next_choices.pop(normalized_site, None)
        changed = next_choices != choices
        if changed:
            try:
                _ = database.update_game(gid, {SOURCE_LISTINGS_COLUMN: next_choices})
            except (sqlite3.Error, ValueError) as exc:
                return {"success": False, "error": str(exc) or "Could not save"}
        resolved = self.source_resolver.resolve_now([gid])
        changed = changed or gid in resolved.changed_ids
        if changed:
            self.cover_cache.wake()
            self._schedule_steam_sync()
        return {
            "success": True,
            "changed": changed,
            "previous": previous,
            "changed_game_ids": sorted({gid, *resolved.changed_ids}),
        }

    def reset_game_fields(self, game_id: object, fields: object) -> dict[str, object]:
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {"success": False, "error": "Invalid game id"}
        game = _load_game_with_links(gid)
        if game is None:
            return {
                "success": False,
                "error": "Game not found",
                "error_code": "game_not_found",
            }

        raw_fields: list[str]
        if isinstance(fields, str):
            raw_fields = [fields]
        elif isinstance(fields, list | tuple | set):
            raw_fields = [
                str(item)
                for item in cast(
                    list[object] | tuple[object, ...] | set[object], fields
                )
            ]
        else:
            return {"success": False, "error": "Fields must be a list of field names"}

        valid_fields = [field for field in raw_fields if field in RESOLVED_FIELDS]
        if not valid_fields:
            return {"success": False, "error": "No resettable fields specified"}

        locked = effective_locked_fields(game)
        blocked_fields = [field for field in valid_fields if field in locked]
        if blocked_fields:
            reason = (
                "Turn off Lock all metadata before resetting protected fields."
                if is_metadata_locked(game)
                else "Unlock protected fields before resetting to source values."
            )
            return {
                "success": False,
                "error": reason,
                "error_code": "field_locked",
                "locked_fields": blocked_fields,
            }

        before = database.field_snapshot(game, valid_fields)
        # Reset ends a copy too: the field follows its sources again.
        copied = personal_fields(game)
        kept_copies = sorted(copied - set(valid_fields))
        unmarked = len(kept_copies) != len(copied)
        if unmarked:
            _ = database.update_game(gid, {PERSONAL_FIELDS_COLUMN: kept_copies})
        resolved = self.source_resolver.resolve_now(
            [gid], force_fields={gid: frozenset(valid_fields)}
        )
        changed = unmarked or gid in resolved.changed_ids
        if changed:
            self.cover_cache.wake()
            self._schedule_steam_sync()
        return {
            "success": True,
            "changed": changed,
            "previous": self._remember_game_field_undo(before),
            "changed_game_ids": sorted({gid, *resolved.changed_ids}),
        }

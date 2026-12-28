# SPDX-License-Identifier: GPL-3.0-or-later
"""PyWebView bridge methods for game sources, primary source, ignore and field reset (design D9)."""

from __future__ import annotations

import sqlite3
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import cast

from core import database, lewdcorner
from core.catalog_format import RELATION_AMBIGUOUS
from core.api_mixins.base import ApiBase
from core.messages import msg
from core.metadata_locks import effective_locked_fields, is_metadata_locked
from core.metadata_preferences import (
    PERSONAL_FIELDS_COLUMN,
    effective_order,
    field_choices,
    personal_fields,
    read_field_orders,
)
from core.sources.base import RESOLVED_FIELDS, Capability, SourceProvider, SourceRef
from core.sources.evidence_storage import FieldOrigin
from core.sources.issues import SourceSuggestion
from core.sources.selection import Candidate, FieldDecision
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
from core.versions import actionable_remote_version


def _load_game_with_links(game_id: int) -> dict[str, object] | None:
    game = database.get_game(game_id)
    if game is None:
        return None
    game["links"] = database.get_game_links(game_id)
    return game


def _store_catalog_thread_version(
    game_id: int, site: lewdcorner.Site, ref: SourceRef
) -> None:
    """Give a thread just saved to a tracked game its catalog version.

    The build picker compares it with the tracked version at once, not only
    after the next update check. A game without a tracked version waits for
    that check: the catalog version of one thread must not become its target.
    """
    from core import game_lookup

    game = database.get_game(game_id)
    if game is None or not actionable_remote_version(game.get("latest_version")):
        return
    read = (
        game_lookup.lc_thread_entries
        if site == "lc"
        else game_lookup.f95_thread_entries
    )
    entry = read([ref.external_id]).get(ref.external_id, {})
    version = str(entry.get("version") or "").strip()
    if not lewdcorner.usable_catalog_entry(entry) or not actionable_remote_version(
        version
    ):
        return
    try:
        _ = database.store_thread_update(
            game_id,
            site,
            ref.url,
            (version, lewdcorner.timestamp_iso(entry.get("ts"))),
            keep_newer=True,
        )
    except sqlite3.Error:
        # The thread is saved; the next update check stores its version.
        return


def _attach_problem(game: Mapping[str, object], ref: SourceRef) -> str:
    """Why a catalog partner cannot be saved to the game ("" when it can).

    A partner fills only an empty site, and never one another game owns.
    """
    from core.store_links import link_from_id

    gid = int(str(game["id"]))
    if ref.site == "f95":
        if str(game.get("f95_url") or "").strip():
            return msg("game.message.game_already_has_f95zone_thread")
        if database.find_game_by_f95_url(ref.url, exclude_id=gid):
            return msg("game.message.another_game_in_library_has_thread")
        return ""
    if ref.site == "lc":
        if str(game.get("lc_url") or "").strip():
            return msg("game.message.game_already_has_lewdcorner_thread")
        if database.find_game_by_lc_url(ref.url, exclude_id=gid):
            return msg("game.message.another_game_in_library_has_thread")
        return ""
    link = link_from_id(ref.site, ref.external_id)
    if link is None:
        return msg("game.message.link_cannot_saved")
    links = cast(list[Mapping[str, object]], game.get("links") or [])
    if any(str(item.get("source") or "") == ref.site for item in links):
        return msg("add.match.game_already_has_a_link")
    if [
        other
        for other in database.find_games_by_links([cast(Mapping[str, object], link)])
        if other != gid
    ]:
        return msg("game.message.another_game_in_library_has_link")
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


@dataclass(frozen=True)
class _FieldState:
    decisions: Mapping[str, FieldDecision]
    candidates: Sequence[Candidate]
    chosen: Mapping[str, object]
    origins: Mapping[str, FieldOrigin]
    blocked: Collection[tuple[str, str]]
    orders: Mapping[str, list[str]]


def _field_state(
    game: dict[str, object], active: Sequence[SourceRef], stored_primary: str
) -> _FieldState:
    """Each shared field's decision from local data (clears a blocked cover)."""
    from core.sources.field_state import blocked_cover, unavailable_origins

    gid = int(str(game["id"]))
    values, evidence = effective_source_state(game, active)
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
    return _FieldState(decisions, candidates, chosen, origins, blocked, orders)


class SourcesMixin(ApiBase):
    """Bridge methods exposed for the Game Details Sources section and field resets."""

    def _reviewed_suggestions(
        self, game: Mapping[str, object]
    ) -> list[tuple[SourceSuggestion, str]]:
        """The game's suggestions computed again now, each with its revision.

        Reads the current library (claims), catalog and settings; never a
        request or a write.
        """
        from core.dlsite_import import owned_game_ids
        from core.sources.issues import source_issue_report, suggestion_revision

        gid = int(str(game["id"]))
        off = sites_off()
        report = source_issue_report(
            [game], off=off, dlsite_owned_ids=owned_game_ids([game])
        )
        try:
            sha = self.catalog.installed_sha256() or ""
        except (OSError, sqlite3.Error):
            sha = ""
        return [
            (row, suggestion_revision(game, row, catalog_sha256=sha, off=off))
            for row in report.suggestions.get(gid, [])
        ]

    def get_game_sources(self, game_id: object) -> dict[str, object]:
        with database.settings_snapshot():
            return self._get_game_sources_snapshot(game_id)

    def _get_game_sources_snapshot(self, game_id: object) -> dict[str, object]:
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        game = _load_game_with_links(gid)
        if game is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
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

    def get_game_source_summary(self, game_id: object) -> dict[str, object]:
        """Each provider the game uses and its effective roles, in one call.

        Composes the readers behind the detailed views (sources, listings,
        field decisions, tracking) from local data only: no request, no
        write. Alternate listings are counted under their provider. A field
        whose saved choice gives no value names its fallback; when the
        chosen site is off or restricted on this device the reason is only
        `policy`, so a hidden provider is never named.
        """
        with database.settings_snapshot():
            return self._get_game_source_summary_snapshot(game_id)

    def _get_game_source_summary_snapshot(self, game_id: object) -> dict[str, object]:
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        game = _load_game_with_links(gid)
        if game is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "game_not_found",
            }
        from core import game_lookup
        from core.sources.tracking import read_global_policy, tracking_for_games

        detail = sources_for_games_detailed([game], with_listings=True).get(gid)
        active = detail.sources if detail is not None else []
        ignored = detail.ignored if detail is not None else []
        listings = detail.listings if detail is not None else []
        off = sites_off()
        stored_primary = database.normalize_primary_source(game.get("primary_source"))
        active_primary = effective_primary(active, stored_primary)
        state = _field_state(game, active, stored_primary)
        tracking = tracking_for_games([game], global_policy=read_global_policy()).get(
            gid
        )
        values = source_values_for_game(game, active)

        own_off = [
            ref
            for ref in game_identities(game)
            if not source_in_use(game, ref, off=off)
        ]
        fields_by_site: dict[str, list[str]] = {}
        fallbacks: list[dict[str, object]] = []
        for name in RESOLVED_FIELDS:
            decision = state.decisions[name]
            if decision.site and decision.reason != "protected":
                fields_by_site.setdefault(decision.site, []).append(name)
            if not decision.dormant:
                continue
            chosen_site = decision.dormant.split(":", 1)[0]
            current = get_provider(decision.site) if decision.site else None
            # Off or unknown here: never named (a restricted provider).
            hidden = chosen_site in off or get_provider(chosen_site) is None
            chosen_provider = None if hidden else get_provider(chosen_site)
            fallbacks.append(
                {
                    "field": name,
                    # `policy`: the choice cannot be used on this device.
                    "reason": "policy" if hidden else "no_value",
                    "choice_name": chosen_provider.display_name
                    if chosen_provider
                    else "",
                    "site": decision.site,
                    "display_name": current.display_name if current else "",
                }
            )

        listing_counts: dict[str, int] = {}
        for item in listings:
            if not item.ignored and item.ref.site not in off:
                listing_counts[item.ref.site] = listing_counts.get(item.ref.site, 0) + 1

        providers: list[dict[str, object]] = []
        for ref in sorted(
            [*active, *own_off], key=lambda ref: provider_order(ref.site)
        ):
            provider = get_provider(ref.site)
            is_off = ref in own_off
            roles: list[str] = []
            fields = [] if is_off else fields_by_site.get(ref.site, [])
            if not is_off:
                if ref.site == active_primary:
                    roles.append("primary")
                if any(f not in ("cover_image_path", "rating") for f in fields):
                    roles.append("details")
                if "cover_image_path" in fields:
                    roles.append("cover")
                if "rating" in fields:
                    roles.append("rating")
                if tracking is not None and tracking.version.site == ref.site:
                    roles.append("version")
                if tracking is not None and tracking.status.site == ref.site:
                    roles.append("status")
            src_vals: Mapping[str, object] = {} if is_off else values.get(ref.site, {})
            count = listing_counts.get(ref.site, 0)
            providers.append(
                {
                    "site": ref.site,
                    "display_name": provider.display_name if provider else ref.site,
                    "external_id": ref.external_id,
                    "url": ref.url,
                    "origin": ref.origin,
                    "primary": not is_off and ref.site == active_primary,
                    "turned_off": is_off,
                    "site_off": ref.site in off,
                    "rating": str(src_vals.get("rating") or ""),
                    "roles": roles,
                    "fields": fields,
                    "alternates": max(0, count - 1),
                    "attachable": ref.origin == "group"
                    and ref.site not in off
                    and not _attach_problem(game, ref),
                }
            )
        own_keys = {ref.key for ref in own_off}
        return {
            "success": True,
            "game_id": gid,
            # `missing`: no readable catalog; only the game's own IDs show.
            "catalog": "ready" if game_lookup.catalog_readable() else "missing",
            "effective_primary": active_primary,
            "primary_explicit": bool(stored_primary)
            and stored_primary == active_primary,
            "providers": providers,
            "ignored_count": sum(
                1 for ref in ignored if ref.key not in own_keys and ref.site not in off
            ),
            "fallbacks": fallbacks,
            # Computed again for this review; approve with `revision`.
            "suggestions": [
                {**row.as_payload(), "revision": revision}
                for row, revision in self._reviewed_suggestions(game)
            ],
        }

    def get_game_field_explanations(self, game_id: object) -> dict[str, object]:
        """Why each shared field shows its value, from local data only.

        Reads the library, the stored evidence and the local catalog; it never
        sends a request, enables a site or reveals values of a source the game
        cannot use (sites turned off, ignored or restricted sources give no
        candidate).
        """
        with database.settings_snapshot():
            return self._get_game_field_explanations_snapshot(game_id)

    def _get_game_field_explanations_snapshot(
        self, game_id: object
    ) -> dict[str, object]:
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        game = _load_game_with_links(gid)
        if game is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "game_not_found",
            }
        detail = sources_for_games_detailed([game]).get(gid)
        active = detail.sources if detail is not None else []
        stored_primary = database.normalize_primary_source(game.get("primary_source"))
        state = _field_state(game, active, stored_primary)
        decisions, candidates = state.decisions, state.candidates
        origins, blocked, chosen = state.origins, state.blocked, state.chosen
        orders = state.orders
        choices = field_choices(game)
        off_here = sites_off()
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
            choice = choices.get(name, "")
            # A choice of a site off or unknown on this device is never named:
            # only `dormant_policy` says a saved choice waits (it stays saved).
            chosen_site = choice.split(":", 1)[0]
            hidden = bool(choice) and (
                chosen_site in off_here or get_provider(chosen_site) is None
            )
            fields.append(
                {
                    "field": name,
                    # This game's choice for the field ("" inherits) and, when
                    # it gave no value, the same choice reported as dormant.
                    "choice": "" if hidden else choice,
                    "dormant": "" if hidden else decision.dormant,
                    "dormant_policy": hidden,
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
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        game = _load_game_with_links(gid)
        if game is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "game_not_found",
            }

        raw_site = str(site or "").strip().lower()
        if raw_site and raw_site not in PROVIDER_IDS:
            return {
                "success": False,
                "error": msg("game.message.unknown_source_site", site=raw_site),
            }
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
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        game = _load_game_with_links(gid)
        if game is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "game_not_found",
            }

        normalized_site = str(site or "").strip().lower()
        ext_id = str(external_id or "").strip()
        if normalized_site not in PROVIDER_IDS or not ext_id:
            return {
                "success": False,
                "error": msg("internal.sources.invalid_source_identity"),
            }

        if not isinstance(ignored, bool):
            return {
                "success": False,
                "error": msg("internal.sources.invalid_source_choice"),
            }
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
                    return {
                        "success": False,
                        "error": msg("game.message.lewdcorner_thread_changed"),
                    }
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
        self,
        game_id: object,
        site: object,
        external_id: object,
        revision: object = "",
    ) -> dict[str, object]:
        """Save a current catalog partner or an explicitly reviewed suggestion.

        Without a revision only active group partners qualify. Both paths
        require an empty site and an unclaimed listing. With the `revision` of a
        reviewed suggestion (`get_game_source_summary`), the suggestion is
        computed again first: when the game, the library, the catalog or the
        settings changed what it offers, nothing is saved (`stale`).
        """
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        game = _load_game_with_links(gid)
        if game is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
                "error_code": "game_not_found",
            }
        normalized_site = str(site or "").strip().lower()
        ext_id = str(external_id or "").strip()
        if normalized_site not in PROVIDER_IDS or not ext_id:
            return {
                "success": False,
                "error": msg("internal.sources.invalid_source_identity"),
            }
        if not isinstance(revision, str) or len(revision) > 64:
            return {
                "success": False,
                "error": msg("internal.sources.invalid_suggestion_revision"),
            }
        if revision and not any(
            row.site == normalized_site
            and row.external_id == ext_id
            and current == revision
            for row, current in self._reviewed_suggestions(game)
        ):
            return {
                "success": False,
                "error": msg("common.message.suggestion_no_longer_current"),
                "error_code": "stale",
            }
        if revision:
            # The freshly verified partner may come only from a retained,
            # inactive link. It has no row among the game's active sources.
            provider = get_provider(normalized_site)
            url = provider.url_for_id(ext_id) if provider else ""
            ref = (
                SourceRef(normalized_site, ext_id, url, origin="group") if url else None
            )
        else:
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
                "error": msg("game.message.source_not_catalog_partner_of_game"),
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
                    return {
                        "success": False,
                        "error": msg("game.message.link_cannot_saved"),
                    }
                database.add_game_links(
                    gid, [cast(Mapping[str, object], link)], origin="user"
                )
        except (sqlite3.Error, ValueError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("game.message.could_not_save_source"),
            }
        if ref.site == "f95" or ref.site == "lc":
            _store_catalog_thread_version(gid, ref.site, ref)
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
        with database.settings_snapshot():
            return self._get_game_source_listings_snapshot(game_id)

    def _get_game_source_listings_snapshot(self, game_id: object) -> dict[str, object]:
        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        game = _load_game_with_links(gid)
        if game is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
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
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        if not isinstance(site, str) or not isinstance(external_id, str | int):
            return {
                "success": False,
                "error": msg("internal.sources.invalid_source_identity"),
            }
        normalized_site = site.strip().lower()
        if normalized_site not in PROVIDER_IDS:
            return {
                "success": False,
                "error": msg("game.message.unknown_source_site", site=site),
            }
        if normalized_site in FORUM_PROVIDERS:
            return {
                "success": False,
                "error": msg("game.message.use_migrate_to_replace_games_thread"),
                "error_code": "needs_replacement",
            }
        listing_id = normalize_listing_id(normalized_site, external_id)
        if str(external_id).strip() and not listing_id:
            return {
                "success": False,
                "error": msg("internal.sources.invalid_source_identity"),
            }
        game = _load_game_with_links(gid)
        if game is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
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
                    "error": msg("game.message.listing_cannot_used_for_game_now"),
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
                return {
                    "success": False,
                    "error": str(exc) or msg("common.message.could_not_save"),
                }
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
            return {
                "success": False,
                "error": msg("internal.arguments.invalid_game_id"),
            }
        game = _load_game_with_links(gid)
        if game is None:
            return {
                "success": False,
                "error": msg("common.message.game_not_found_3"),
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
            return {
                "success": False,
                "error": msg("internal.sources.fields_must_list_of_field_names"),
            }

        valid_fields = [field for field in raw_fields if field in RESOLVED_FIELDS]
        if not valid_fields:
            return {
                "success": False,
                "error": msg("game.message.no_resettable_fields_specified"),
            }

        locked = effective_locked_fields(game)
        blocked_fields = [field for field in valid_fields if field in locked]
        if blocked_fields:
            reason = (
                msg("game.message.turn_off_lock_all_metadata")
                if is_metadata_locked(game)
                else msg("game.message.unlock_protected_fields_before_resetting")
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

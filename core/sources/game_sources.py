# SPDX-License-Identifier: GPL-3.0-or-later
"""Compute the active and ignored sources of library games (design D2)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from core import database, game_lookup, lewdcorner
from core.sources.base import SourceRef
from core.store_links import coerce_store_links
from core.source_choices import sites_off
from core.sources.identity import source_in_use, sources_in_use
from core.sources.registry import get_provider, provider_order


@dataclass(frozen=True)
class GameSourcesDetail:
    """Active sources and ignored catalog-group sources for one game."""

    sources: list[SourceRef]
    ignored: list[SourceRef]


def sources_for_games_detailed(
    games: Sequence[Mapping[str, object]],
    *,
    lc_enabled: bool | None = None,
    lc_plus: bool | None = None,
) -> dict[int, GameSourcesDetail]:
    """Compute active and ignored catalog-group sources for each game.

    Reads catalog `game_groups` in one batched query across all games.
    A game has at most one source per site, and its own source always wins
    over a catalog-group partner.
    """
    if not games:
        return {}

    if lc_enabled is None:
        lc_enabled = lewdcorner.setting_enabled(database.get_setting("lc_enabled"))
    if lc_plus is None:
        lc_plus = database.lc_plus_effective()
    # Sites turned off in Settings give no source, own or from a group (D11).
    off = sites_off()

    own_by_game: dict[int, list[SourceRef]] = {}
    ignored_keys_by_game: dict[int, set[str]] = {}
    game_by_id: dict[int, Mapping[str, object]] = {}
    all_identities: list[tuple[str, str]] = []

    for game in games:
        raw_id = game.get("id")
        if raw_id is None:
            continue
        game_id = int(str(raw_id))
        game_by_id[game_id] = game
        own = sources_in_use(game, off=off)
        own_by_game[game_id] = own
        ignored_keys_by_game[game_id] = set(
            database.normalize_ignored_sources(game.get("ignored_sources"))
        )
        for ref in own:
            all_identities.append((ref.site, ref.external_id))

    partners_by_identity = (
        game_lookup.catalog_group_partners(all_identities) if all_identities else {}
    )

    lc_partner_ids = sorted(
        {
            partner_id
            for partners in partners_by_identity.values()
            for partner_site, partner_id in partners
            if partner_site == "lc"
        }
    )
    lc_tiers = (
        game_lookup.lc_thread_tiers(lc_partner_ids)
        if lc_enabled and lc_partner_ids
        else {}
    )

    # Older catalogs may have no group for a strict one-to-one thread
    # pair. Derive both directions without writing either partner.
    own_lc_ids = [value for site, value in all_identities if site == "lc"]
    all_lc = set(own_lc_ids)
    strict_lc: dict[str, tuple[str, str]] = {}
    if (
        "lc" not in off
        and "f95" not in off
        and (
            own_lc_ids
            or (lc_enabled and any(site == "f95" for site, _ in all_identities))
        )
    ):
        for f95_id, lc_id, tier in game_lookup.lc_partners():
            if lc_enabled:
                strict_lc[f95_id] = (lc_id, tier)
            if lc_id in all_lc:
                partners_by_identity.setdefault(("lc", lc_id), []).append(
                    ("f95", f95_id)
                )

    # Catalog-only store IDs from LC used to be copied into game_links.
    # Keep them available for metadata and explicit attachment instead.
    if own_lc_ids:
        for lc_id, entry in game_lookup.lc_thread_entries(own_lc_ids).items():
            partners = partners_by_identity.setdefault(("lc", lc_id), [])
            for link in coerce_store_links(entry.get("links")):
                partners.append((link["source"], link["id"]))

    result: dict[int, GameSourcesDetail] = {}
    for game_id, own in own_by_game.items():
        game = game_by_id[game_id]
        ignored_keys = ignored_keys_by_game[game_id]
        by_site: dict[str, SourceRef] = {ref.site: ref for ref in own}
        ignored_refs: dict[str, SourceRef] = {}

        for own_ref in own:
            partners = partners_by_identity.get((own_ref.site, own_ref.external_id), ())
            for partner_site, partner_id in partners:
                provider = get_provider(partner_site)
                if provider is None or provider.id in off:
                    continue
                candidate = SourceRef(
                    site=provider.id,
                    external_id=partner_id,
                    url=provider.url_for_id(partner_id),
                    origin="group",
                )
                if partner_site == "lc":
                    if not lc_enabled or not source_in_use(game, candidate, off=off):
                        continue
                    # A thread the user cleared is not suggested again.
                    if partner_id == str(game.get("lc_dismissed") or ""):
                        continue
                    tier = lc_tiers.get(partner_id, "")
                    if tier.casefold() == "premium" and not lc_plus:
                        continue
                if candidate.key in ignored_keys:
                    # Only track as an ignored group source when the game does
                    # not already hold its own source for that site.
                    if (
                        provider.id not in by_site
                        or by_site[provider.id].origin != "own"
                    ):
                        _ = ignored_refs.setdefault(candidate.key, candidate)
                    continue
                if provider.id in by_site:
                    continue
                by_site[provider.id] = candidate

        own_f95 = next((ref for ref in own if ref.site == "f95"), None)
        strict = strict_lc.get(own_f95.external_id) if own_f95 else None
        lc_provider = get_provider("lc")
        if strict is not None and "lc" not in by_site and lc_provider is not None:
            lc_id, tier = strict
            candidate = SourceRef(
                site="lc",
                external_id=lc_id,
                url=lc_provider.url_for_id(lc_id),
                origin="group",
            )
            if (
                source_in_use(game, candidate, off=off)
                and lc_id != str(game.get("lc_dismissed") or "")
                and (tier.casefold() != "premium" or lc_plus)
            ):
                if candidate.key in ignored_keys:
                    _ = ignored_refs.setdefault(candidate.key, candidate)
                else:
                    by_site["lc"] = candidate

        active = sorted(by_site.values(), key=lambda ref: provider_order(ref.site))
        ignored = sorted(
            ignored_refs.values(),
            key=lambda ref: (provider_order(ref.site), ref.external_id),
        )
        result[game_id] = GameSourcesDetail(sources=active, ignored=ignored)

    return result


def sources_for_games(
    games: Sequence[Mapping[str, object]],
    *,
    lc_enabled: bool | None = None,
    lc_plus: bool | None = None,
) -> dict[int, list[SourceRef]]:
    """Compute active sources for each game in default provider order."""
    detailed = sources_for_games_detailed(games, lc_enabled=lc_enabled, lc_plus=lc_plus)
    return {game_id: detail.sources for game_id, detail in detailed.items()}


def sources_for_game(
    game: Mapping[str, object],
    *,
    lc_enabled: bool | None = None,
    lc_plus: bool | None = None,
) -> list[SourceRef]:
    """Compute active sources for a single game."""
    raw_id = game.get("id")
    if raw_id is None:
        return []
    game_id = int(str(raw_id))
    return sources_for_games([game], lc_enabled=lc_enabled, lc_plus=lc_plus).get(
        game_id, []
    )

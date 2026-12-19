# SPDX-License-Identifier: GPL-3.0-or-later
"""Compute the active and ignored sources of library games (design D2)."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from core import database, game_lookup, lewdcorner
from core.catalog_format import RELATION_AMBIGUOUS
from core.sources.base import SourceRef
from core.store_links import coerce_store_links
from core.source_choices import FORUM_PROVIDERS, sites_off
from core.sources.identity import (
    listing_choices,
    own_listings,
    same_listing,
    source_in_use,
    sources_in_use,
)
from core.sources.registry import get_provider, provider_order

# `SourceListing.relation`: the game's own identity, a member of its catalog
# group, or a catalog listing related by `listing_relations`
# (`game_lookup.RelatedListing.relation`).
LISTING_OWN = "own"
LISTING_PARTNER = "partner"


@dataclass(frozen=True)
class SourceListing:
    """One listing a game can show for a provider (design: one default each).

    `selectable`: it can be chosen as the provider's default now (not a forum
    thread, not ambiguous, not ignored, its site on). `default`: it is the
    provider's effective default.
    """

    ref: SourceRef
    relation: str
    evidence: str = ""
    language: str = ""
    ignored: bool = False
    selectable: bool = False
    default: bool = False


@dataclass(frozen=True)
class GameSourcesDetail:
    """Active sources and ignored catalog-group sources for one game.

    `fallback` is the default of each site without a catalog-only choice:
    the game's own identity, else its canonical partner. Purchases and live
    checks use it, never a listing the game only follows. `dormant` holds the
    saved choices that are not eligible now; they stay saved. `listings` is
    filled only when asked for (`with_listings`).
    """

    sources: list[SourceRef]
    ignored: list[SourceRef]
    fallback: list[SourceRef] = field(default_factory=list)
    dormant: dict[str, str] = field(default_factory=dict)
    listings: list[SourceListing] = field(default_factory=list)


def _selectable(
    ref: SourceRef, relation: str, ignored: Collection[str], off: Collection[str]
) -> bool:
    return (
        ref.site not in FORUM_PROVIDERS
        and ref.site not in off
        and relation != RELATION_AMBIGUOUS
        and ref.key not in ignored
        and bool(ref.url)
    )


def sources_for_games_detailed(
    games: Sequence[Mapping[str, object]],
    *,
    lc_enabled: bool | None = None,
    lc_plus: bool | None = None,
    with_listings: bool = False,
) -> dict[int, GameSourcesDetail]:
    """Compute active and ignored catalog-group sources for each game.

    Reads catalog `game_groups` in one batched query across all games.
    A game has at most one source per site: an eligible listing the user
    chose (`source_listings`) wins, then the game's own identity, then a
    catalog-group partner. A chosen catalog listing only supplies values; it
    is never saved to the game and never replaces an F95 or LC thread.
    Related listings (`listing_relations`) are read only for games with a
    saved choice, or for every game with `with_listings`.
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
    choices_by_game: dict[int, dict[str, str]] = {}
    listings_by_game: dict[int, list[SourceRef]] = {}
    related_identities: list[tuple[str, str]] = []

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
        choices = listing_choices(game)
        choices_by_game[game_id] = choices
        if choices or with_listings:
            listings_by_game[game_id] = own_listings(game)
            related_identities.extend(
                (ref.site, ref.external_id)
                for ref in listings_by_game[game_id]
                if source_in_use(game, ref, off=off)
            )

    related_by_identity = (
        game_lookup.catalog_related_listings(related_identities)
        if related_identities
        else {}
    )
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
        | {
            item.external_id
            for listings in related_by_identity.values()
            for item in listings
            if item.site == "lc"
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

    def lc_available(game: Mapping[str, object], ref: SourceRef, tier: str) -> bool:
        return (
            lc_enabled
            and source_in_use(game, ref, off=off)
            and ref.external_id != str(game.get("lc_dismissed") or "")
            and (tier.casefold() != "premium" or lc_plus)
        )

    result: dict[int, GameSourcesDetail] = {}
    for game_id, own in own_by_game.items():
        game = game_by_id[game_id]
        ignored_keys = ignored_keys_by_game[game_id]
        by_site: dict[str, SourceRef] = {ref.site: ref for ref in own}
        ignored_refs: dict[str, SourceRef] = {}

        candidates: dict[str, SourceListing] = {}
        all_own = listings_by_game.get(game_id, [])
        own_keys = {ref.key for ref in all_own}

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
                if partner_site == "lc" and not lc_available(
                    game, candidate, lc_tiers.get(partner_id, "")
                ):
                    continue
                if all_own and candidate.key not in own_keys:
                    candidates[candidate.key] = SourceListing(
                        candidate,
                        LISTING_PARTNER,
                        selectable=_selectable(
                            candidate, LISTING_PARTNER, ignored_keys, off
                        ),
                        ignored=candidate.key in ignored_keys,
                    )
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
            if lc_available(game, candidate, tier):
                if candidate.key in ignored_keys:
                    _ = ignored_refs.setdefault(candidate.key, candidate)
                else:
                    by_site["lc"] = candidate

        fallback = sorted(by_site.values(), key=lambda ref: provider_order(ref.site))

        # Related listings may supplement eligible partners, never duplicate
        # an own identity or bypass the same access rules.
        for listing in all_own:
            if not source_in_use(game, listing, off=off):
                continue
            for item in related_by_identity.get(
                (listing.site, listing.external_id), ()
            ):
                provider = get_provider(item.site)
                if provider is None or provider.id in off:
                    continue
                ref = SourceRef(
                    provider.id,
                    item.external_id,
                    provider.url_for_id(item.external_id),
                    "group",
                )
                if ref.key in own_keys:
                    continue
                if ref.site == "lc" and not lc_available(
                    game, ref, lc_tiers.get(ref.external_id, "")
                ):
                    continue
                current = candidates.get(ref.key)
                if current is not None and (
                    current.relation != RELATION_AMBIGUOUS
                    or item.relation == RELATION_AMBIGUOUS
                ):
                    continue
                candidates[ref.key] = SourceListing(
                    ref,
                    item.relation,
                    evidence=item.evidence,
                    language=item.language,
                    ignored=ref.key in ignored_keys,
                    selectable=_selectable(ref, item.relation, ignored_keys, off),
                )

        # A saved choice wins when it is eligible; else it stays dormant.
        dormant: dict[str, str] = {}
        for site, choice in choices_by_game[game_id].items():
            own_pick = next(
                (ref for ref in own if same_listing(ref, site, choice)),
                None,
            )
            if own_pick is not None:
                continue  # game_identities() already made it the default.
            pick = next(
                (
                    item.ref
                    for item in candidates.values()
                    if item.selectable and same_listing(item.ref, site, choice)
                ),
                None,
            )
            if pick is None:
                dormant[site] = choice
            else:
                by_site[site] = pick

        active = sorted(by_site.values(), key=lambda ref: provider_order(ref.site))
        ignored = sorted(
            ignored_refs.values(),
            key=lambda ref: (provider_order(ref.site), ref.external_id),
        )
        listings: list[SourceListing] = []
        if with_listings:
            active_keys = {ref.key for ref in active}
            for ref in all_own:
                if ref.site in off:
                    continue
                in_use = source_in_use(game, ref, off=off)
                listings.append(
                    SourceListing(
                        ref,
                        LISTING_OWN,
                        ignored=not in_use,
                        selectable=in_use and ref.site not in FORUM_PROVIDERS,
                        default=ref.key in active_keys,
                    )
                )
            for item in candidates.values():
                listings.append(
                    SourceListing(
                        item.ref,
                        item.relation,
                        evidence=item.evidence,
                        language=item.language,
                        ignored=item.ignored,
                        selectable=item.selectable,
                        default=item.ref.key in active_keys,
                    )
                )
            listings.sort(
                key=lambda item: (
                    provider_order(item.ref.site),
                    item.relation != LISTING_OWN,
                    item.ref.external_id,
                )
            )
        result[game_id] = GameSourcesDetail(
            sources=active,
            ignored=ignored,
            fallback=fallback,
            dormant=dormant,
            listings=listings,
        )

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


def sources_for_checks(
    games: Sequence[Mapping[str, object]],
    *,
    lc_enabled: bool | None = None,
    lc_plus: bool | None = None,
) -> dict[int, list[SourceRef]]:
    """The sources an update check may read live, by game id.

    The active sources, without a listing the game only follows by choice:
    a chosen catalog listing never authorizes a live read, and reading the
    site's other listing would rebind its state row away from the choice.
    """
    detailed = sources_for_games_detailed(games, lc_enabled=lc_enabled, lc_plus=lc_plus)
    return {
        game_id: [ref for ref in detail.sources if ref in detail.fallback]
        for game_id, detail in detailed.items()
    }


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

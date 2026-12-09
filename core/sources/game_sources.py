# SPDX-License-Identifier: GPL-3.0-or-later
"""Compute the active and ignored sources of library games (design D2)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from core import database, game_lookup, lewdcorner
from core.sources.base import SourceRef
from core.sources.identity import game_identities
from core.sources.registry import get_provider, provider_order


@dataclass(frozen=True)
class GameSourcesDetail:
    """Active sources and ignored catalog-group sources for one game."""

    sources: list[SourceRef]
    ignored: list[SourceRef]


def _own_sources(game: Mapping[str, object], lc_enabled: bool) -> list[SourceRef]:
    """The game's identities that give values: an LC thread only while LC is active."""
    return [
        ref
        for ref in game_identities(game)
        if ref.site != "lc" or lewdcorner.lc_active(game, lc_enabled)
    ]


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
        own = _own_sources(game, lc_enabled)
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

    result: dict[int, GameSourcesDetail] = {}
    for game_id, own in own_by_game.items():
        game = game_by_id[game_id]
        ignored_keys = ignored_keys_by_game[game_id]
        by_site: dict[str, SourceRef] = {ref.site: ref for ref in own}
        ignored_refs: dict[str, SourceRef] = {}
        lc_mode = str(game.get("lc_mode") or "").strip().lower()
        allow_lc_group = lc_enabled and lc_mode != "off"

        for own_ref in own:
            partners = partners_by_identity.get((own_ref.site, own_ref.external_id), ())
            for partner_site, partner_id in partners:
                provider = get_provider(partner_site)
                if provider is None:
                    continue
                if partner_site == "lc":
                    if not allow_lc_group:
                        continue
                    tier = lc_tiers.get(partner_id, "")
                    if tier.casefold() == "premium" and not lc_plus:
                        continue
                candidate = SourceRef(
                    site=provider.id,
                    external_id=partner_id,
                    url=provider.url_for_id(partner_id),
                    origin="group",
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

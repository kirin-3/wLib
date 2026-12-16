# SPDX-License-Identifier: GPL-3.0-or-later
"""Compute device-local source issues for library games (design D1)."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Literal

from core import database, game_lookup, lewdcorner
from core.source_choices import sites_off
from core.sources.base import THREAD_COLUMNS, SourceRef
from core.sources.identity import game_identities, has_check_source, source_in_use

SourceIssue = Literal["better_source", "source_gone", "source_off"]

_REMOVED_SITES = frozenset(("f95", "lc", "ryuugames"))


def source_issues_for_games(
    games: Sequence[Mapping[str, object]],
    *,
    lc_enabled: bool | None = None,
    lc_plus: bool | None = None,
    off: Collection[str] | None = None,
    library_thread_keys: Collection[tuple[str, str]] | None = None,
) -> dict[int, list[SourceIssue]]:
    """Compute source issues for a batch of library game records.

    Issues are returned in canonical order: `better_source`, `source_gone`,
    `source_off`. Games with no issues are omitted from the returned map.
    Never performs network requests. When the catalog is off, missing or
    unreadable, only `source_off` can be produced.
    """
    if not games:
        return {}

    if lc_enabled is None:
        lc_enabled = lewdcorner.setting_enabled(database.get_setting("lc_enabled"))
    if lc_plus is None:
        lc_plus = database.lc_plus_effective()
    off_set = sites_off() if off is None else frozenset(off)

    own_by_game: dict[int, list[SourceRef]] = {}
    game_by_id: dict[int, Mapping[str, object]] = {}
    ignored_keys_by_game: dict[int, set[str]] = {}
    identities_for_removed: list[tuple[str, str]] = []
    identities_for_partners: list[tuple[str, str]] = []
    has_own_thread_by_game: dict[int, bool] = {}

    for game in games:
        raw_id = game.get("id")
        if raw_id is None:
            continue
        game_id = int(str(raw_id))
        own = game_identities(game)
        own_by_game[game_id] = own
        game_by_id[game_id] = game
        ignored_keys_by_game[game_id] = set(
            database.normalize_ignored_sources(game.get("ignored_sources"))
        )
        has_own_thread = any(ref.site in THREAD_COLUMNS for ref in own)
        has_own_thread_by_game[game_id] = has_own_thread
        for ref in own:
            if ref.site in _REMOVED_SITES:
                identities_for_removed.append((ref.site, ref.external_id))
            if not has_own_thread:
                identities_for_partners.append((ref.site, ref.external_id))

    removed: set[tuple[str, str]] = (
        game_lookup.removed_catalog_sources(identities_for_removed)
        if identities_for_removed
        else set()
    )
    partners_by_identity = (
        game_lookup.catalog_group_partners(identities_for_partners)
        if identities_for_partners
        else {}
    )

    lc_tiers: dict[str, str] = {}
    claimed_threads: set[tuple[str, str]] = set()
    if partners_by_identity:
        if lc_enabled and "lc" not in off_set:
            lc_partner_ids = sorted(
                {
                    partner_id
                    for partners in partners_by_identity.values()
                    for partner_site, partner_id in partners
                    if partner_site == "lc"
                }
            )
            if lc_partner_ids:
                lc_tiers = game_lookup.lc_thread_tiers(lc_partner_ids)
        if library_thread_keys is not None:
            claimed_threads = set(library_thread_keys)
        else:
            claimed_threads = database.get_library_thread_keys()

    result: dict[int, list[SourceIssue]] = {}
    for game_id, own in own_by_game.items():
        game = game_by_id[game_id]
        issues: list[SourceIssue] = []

        if not has_own_thread_by_game[game_id] and partners_by_identity:
            ignored_keys = ignored_keys_by_game[game_id]
            has_better = False
            for own_ref in own:
                partners = partners_by_identity.get(
                    (own_ref.site, own_ref.external_id), ()
                )
                for partner_site, partner_id in partners:
                    if partner_site not in THREAD_COLUMNS or partner_site in off_set:
                        continue
                    if partner_site == "lc":
                        if not lc_enabled or not source_in_use(
                            game,
                            SourceRef("lc", partner_id, "", origin="group"),
                            off=off_set,
                        ):
                            continue
                        tier = lc_tiers.get(partner_id, "")
                        if tier.casefold() == "premium" and not lc_plus:
                            continue
                    if f"{partner_site}:{partner_id}" in ignored_keys:
                        continue
                    if (partner_site, partner_id) in claimed_threads:
                        continue
                    has_better = True
                    break
                if has_better:
                    break
            if has_better:
                issues.append("better_source")

        if removed and any((ref.site, ref.external_id) in removed for ref in own):
            issues.append("source_gone")

        if (
            off_set
            and any(ref.site in off_set for ref in own)
            and not has_check_source(game, off=off_set)
        ):
            issues.append("source_off")

        if issues:
            result[game_id] = issues

    return result

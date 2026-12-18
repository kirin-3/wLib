# SPDX-License-Identifier: GPL-3.0-or-later
"""Compute device-local source issues for library games (design D1).

"Additional source available" keeps its stored token `better_source`, so
saved filters and smart collections of older wLib still read it. A game gets
it only for an eligible catalog partner that adds a concrete capability the
game does not have now (`SourceSuggestion.benefits`). A partner whose values
the game already shows through its catalog group adds no artwork or metadata.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, cast

from core import database, game_lookup, lewdcorner
from core.metadata_locks import is_field_locked
from core.source_choices import sites_off
from core.sources.base import THREAD_COLUMNS, Capability, SourceRef
from core.sources.identity import (
    game_identities,
    has_check_source,
    source_in_use,
    sources_in_use,
)
from core.sources.registry import get_provider

SourceIssue = Literal["better_source", "source_gone", "source_off"]
# What attaching a partner adds, in the order the UI lists them.
SourceBenefit = Literal["version", "status", "build", "artwork", "metadata"]
BENEFIT_ORDER: tuple[SourceBenefit, ...] = (
    "version",
    "status",
    "build",
    "artwork",
    "metadata",
)

_REMOVED_SITES = frozenset(("f95", "lc", "ryuugames"))
# Empty game fields a partner that is not yet shown can fill.
_METADATA_FIELDS = ("developer", "overview", "engine", "tags")
# Sites whose builds the build picker reads only from the game's own source.
_OWN_BUILD_SITES = frozenset(("f95", "lc", "ryuugames"))


@dataclass(frozen=True)
class SourceSuggestion:
    """An eligible catalog partner and what attaching it would add."""

    site: str
    external_id: str
    benefits: tuple[SourceBenefit, ...]

    def as_payload(self) -> dict[str, object]:
        return {
            "site": self.site,
            "external_id": self.external_id,
            "benefits": list(self.benefits),
        }


@dataclass(frozen=True)
class SourceIssueReport:
    issues: dict[int, list[SourceIssue]]
    suggestions: dict[int, list[SourceSuggestion]]


def _is_excluded(game: Mapping[str, object]) -> bool:
    value = game.get(database.MATCH_EXCLUDED_COLUMN)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _rejected(game: Mapping[str, object]) -> frozenset[str]:
    return frozenset(
        key.casefold()
        for key in database.normalize_match_rejections(
            game.get(database.MATCH_REJECTIONS_COLUMN)
        )
    )


def _has_capability(sites: Collection[str], *capabilities: Capability) -> bool:
    for site in sites:
        provider = get_provider(site)
        if provider is not None and any(
            capability in provider.capabilities for capability in capabilities
        ):
            return True
    return False


@dataclass(frozen=True)
class AdditionContext:
    """What a game has now, to judge what a partner would add."""

    checks: bool
    # A source in use reads a development status (VNDB) or thread states.
    has_dev_status: bool
    has_thread_states: bool
    has_builds: bool


def addition_context(
    in_use: Sequence[SourceRef],
    *,
    dlsite_owned: bool,
) -> AdditionContext:
    """`in_use` are the game's own sources in use (`sources_in_use()`)."""
    sites = {ref.site for ref in in_use}
    return AdditionContext(
        checks=_has_capability(sites, Capability.VERSION),
        has_dev_status=_has_capability(sites, Capability.DEV_STATUS),
        has_thread_states=_has_capability(sites, Capability.THREAD_STATES),
        has_builds=dlsite_owned or bool(sites & _OWN_BUILD_SITES),
    )


def addition_benefits(
    game: Mapping[str, object],
    context: AdditionContext,
    site: str,
    external_id: str,
    *,
    shown: bool,
    values: Mapping[str, object],
    owned_worknos: Collection[str],
) -> tuple[SourceBenefit, ...]:
    """What saving this partner to the game would add, in `BENEFIT_ORDER`.

    `shown`: the game already shows the partner's values through its catalog
    group, so artwork and metadata are no new benefit. `values` are the
    partner's catalog values. A DLsite build counts only for a purchase read
    on this device (`owned_worknos`, upper case); never a guess.
    """
    provider = get_provider(site)
    if provider is None:
        return ()
    caps = provider.capabilities
    benefits: set[SourceBenefit] = set()
    if Capability.VERSION in caps and not context.checks:
        benefits.add("version")
    # A release status (VNDB) is new next to forum thread states; thread
    # states are new only where no status is read at all.
    if (Capability.DEV_STATUS in caps and not context.has_dev_status) or (
        Capability.THREAD_STATES in caps
        and not context.has_dev_status
        and not context.has_thread_states
    ):
        benefits.add("status")
    if not context.has_builds and Capability.BUILDS in caps:
        if site in _OWN_BUILD_SITES or (
            site == "dlsite" and not shown and external_id.upper() in owned_worknos
        ):
            benefits.add("build")
    if not shown:
        if (
            values.get("cover_image_path")
            and not is_field_locked(game, "cover_image_path")
            and not str(game.get("cover_image_path") or "").strip()
        ):
            benefits.add("artwork")
        if any(
            values.get(field)
            and not is_field_locked(game, field)
            and not str(game.get(field) or "").strip()
            for field in _METADATA_FIELDS
        ):
            benefits.add("metadata")
    return tuple(item for item in BENEFIT_ORDER if item in benefits)


def owned_dlsite_worknos() -> frozenset[str]:
    """DLsite worknos the stored account bought, upper case (local read only)."""
    from core.dlsite_import import owned_worknos

    from core.downloads import credentials

    if not credentials.get(credentials.DLSITE_SESSION):
        return frozenset()
    return frozenset(item.upper() for item in owned_worknos())


def partner_values(
    unseen: Mapping[str, set[str]],
) -> dict[tuple[str, str], Mapping[str, object]]:
    """Read missing partner data once per site for an entire review."""
    unseen_values: dict[tuple[str, str], Mapping[str, object]] = {}
    for site, ids in unseen.items():
        provider = get_provider(site)
        if provider is None:
            continue
        refs = [SourceRef(site, partner_id, "") for partner_id in sorted(ids)]
        for partner_id, values in provider.catalog_values(refs).items():
            unseen_values[(site, partner_id)] = cast(Mapping[str, object], values)
    return unseen_values


def source_issue_report(
    games: Sequence[Mapping[str, object]],
    *,
    lc_enabled: bool | None = None,
    lc_plus: bool | None = None,
    off: Collection[str] | None = None,
    library_thread_keys: Collection[tuple[str, str]] | None = None,
    dlsite_owned_ids: Collection[int] | None = None,
) -> SourceIssueReport:
    """Source issues and partner suggestions for a batch of library games.

    Never performs network requests. When the catalog is off, missing or
    unreadable, only `source_off` can be produced. Catalog and library reads
    are batched across the whole list. `dlsite_owned_ids` are the games whose
    DLsite purchase the build picker already offers (`owned_game_ids()`).
    """
    if not games:
        return SourceIssueReport({}, {})

    if lc_enabled is None:
        lc_enabled = lewdcorner.setting_enabled(database.get_setting("lc_enabled"))
    if lc_plus is None:
        lc_plus = database.lc_plus_effective()
    off_set = sites_off() if off is None else frozenset(off)
    owned_build_ids = set(dlsite_owned_ids or ())

    own_by_game: dict[int, list[SourceRef]] = {}
    in_use_by_game: dict[int, list[SourceRef]] = {}
    game_by_id: dict[int, Mapping[str, object]] = {}
    lookup: list[tuple[str, str]] = []

    for game in games:
        raw_id = game.get("id")
        if raw_id is None:
            continue
        game_id = int(str(raw_id))
        own = game_identities(game)
        own_by_game[game_id] = own
        in_use_by_game[game_id] = sources_in_use(game, off=off_set)
        game_by_id[game_id] = game
        # Retained IDs (a site turned off, a source turned off) still find
        # the game's catalog group; they are never used as sources here.
        lookup.extend((ref.site, ref.external_id) for ref in own)

    partners_by_identity = game_lookup.catalog_group_partners(lookup) if lookup else {}
    removed_lookup = {
        identity for identity in lookup if identity[0] in _REMOVED_SITES
    } | {
        partner
        for partners in partners_by_identity.values()
        for partner in partners
        if partner[0] in _REMOVED_SITES
    }
    removed: set[tuple[str, str]] = (
        game_lookup.removed_catalog_sources(sorted(removed_lookup))
        if removed_lookup
        else set()
    )

    # Candidate partners per game, before claims and values are read.
    raw_candidates: dict[int, list[tuple[str, str, bool]]] = {}
    lc_ids: set[str] = set()
    link_keys: set[tuple[str, str]] = set()
    for game_id, own in own_by_game.items():
        game = game_by_id[game_id]
        if _is_excluded(game) or not partners_by_identity:
            continue
        held = {ref.site for ref in own}
        ignored = set(database.normalize_ignored_sources(game.get("ignored_sources")))
        rejected = _rejected(game)
        in_use_keys = {(ref.site, ref.external_id) for ref in in_use_by_game[game_id]}
        seen: dict[tuple[str, str], bool] = {}
        for own_ref in own:
            identity = (own_ref.site, own_ref.external_id)
            for site, partner_id in partners_by_identity.get(identity, ()):
                provider = get_provider(site)
                if provider is None or site in off_set or site in held:
                    continue
                key = f"{site}:{partner_id}"
                if key in ignored or key.casefold() in rejected:
                    continue
                if (site, partner_id) in removed:
                    continue
                if site == "lc":
                    if not lc_enabled or not source_in_use(
                        game,
                        SourceRef("lc", partner_id, "", origin="group"),
                        off=off_set,
                    ):
                        continue
                    if partner_id == str(game.get("lc_dismissed") or ""):
                        continue
                    lc_ids.add(partner_id)
                elif site not in THREAD_COLUMNS:
                    link_keys.add((site, partner_id))
                # Shown already when a source in use found it.
                shown = identity in in_use_keys
                seen[(site, partner_id)] = seen.get((site, partner_id), False) or shown
        if seen:
            raw_candidates[game_id] = [
                (site, partner_id, shown) for (site, partner_id), shown in seen.items()
            ]

    lc_tiers = game_lookup.lc_thread_tiers(sorted(lc_ids)) if lc_ids else {}
    claimed_threads: set[tuple[str, str]] = set()
    claimed_links: set[tuple[str, str]] = set()
    if raw_candidates:
        claimed_threads = (
            set(library_thread_keys)
            if library_thread_keys is not None
            else database.get_library_thread_keys()
        )
        claimed_links = database.get_claimed_game_link_keys(link_keys)

    # Catalog values only for partners the game does not show yet.
    unseen: dict[str, set[str]] = {}
    for candidates in raw_candidates.values():
        for site, partner_id, shown in candidates:
            if not shown:
                unseen.setdefault(site, set()).add(partner_id)
    unseen_values = partner_values(unseen)
    owned_worknos: frozenset[str] = (
        owned_dlsite_worknos() if "dlsite" in unseen else frozenset()
    )

    suggestions: dict[int, list[SourceSuggestion]] = {}
    for game_id, candidates in raw_candidates.items():
        game = game_by_id[game_id]
        context = addition_context(
            in_use_by_game[game_id],
            dlsite_owned=game_id in owned_build_ids,
        )
        rows: list[SourceSuggestion] = []
        for site, partner_id, shown in sorted(
            candidates, key=lambda item: (_order(item[0]), item[1])
        ):
            if site in THREAD_COLUMNS:
                if (site, partner_id) in claimed_threads:
                    continue
                if (
                    site == "lc"
                    and lc_tiers.get(partner_id, "").casefold() == "premium"
                    and not lc_plus
                ):
                    continue
            elif (site, partner_id.casefold()) in claimed_links:
                continue
            benefits = addition_benefits(
                game,
                context,
                site,
                partner_id,
                shown=shown,
                values=unseen_values.get((site, partner_id), {}),
                owned_worknos=owned_worknos,
            )
            if benefits:
                rows.append(SourceSuggestion(site, partner_id, benefits))
        if rows:
            suggestions[game_id] = rows

    issues: dict[int, list[SourceIssue]] = {}
    for game_id, own in own_by_game.items():
        game = game_by_id[game_id]
        found: list[SourceIssue] = []
        if game_id in suggestions:
            found.append("better_source")
        if removed and any((ref.site, ref.external_id) in removed for ref in own):
            found.append("source_gone")
        if (
            off_set
            and any(ref.site in off_set for ref in own)
            and not has_check_source(game, off=off_set)
        ):
            found.append("source_off")
        if found:
            issues[game_id] = found
    return SourceIssueReport(issues, suggestions)


def _order(site: str) -> int:
    from core.sources.registry import provider_order

    return provider_order(site)


def source_issues_for_games(
    games: Sequence[Mapping[str, object]],
    *,
    lc_enabled: bool | None = None,
    lc_plus: bool | None = None,
    off: Collection[str] | None = None,
    library_thread_keys: Collection[tuple[str, str]] | None = None,
) -> dict[int, list[SourceIssue]]:
    """Compute source issues for a batch of library game records.

    Issues are returned in canonical order: `better_source` (shown as
    "Additional source available"), `source_gone`, `source_off`. Games with
    no issues are omitted from the returned map.
    """
    return source_issue_report(
        games,
        lc_enabled=lc_enabled,
        lc_plus=lc_plus,
        off=off,
        library_thread_keys=library_thread_keys,
    ).issues

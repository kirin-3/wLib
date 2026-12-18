# SPDX-License-Identifier: GPL-3.0-or-later
"""Turn stored evidence into selector candidates for one library game.

`game_source_state` stays the compatibility projection: older wLib reads its
merged `field_values`. The resolver prefers per-field evidence
(`source_field_evidence`) and falls back to the projection only for fields
with no evidence yet, whose origin then stays unknown.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from typing import cast

from core.sources.base import Capability, SourceRef, SourceValues
from core.sources.evidence import (
    EVIDENCE_FIELDS,
    Observation,
    freshest,
    observations_from_values,
)
from core.sources.evidence_storage import FieldOrigin
from core.sources.fields import AcquisitionPath
from core.sources.registry import get_provider
from core.sources.selection import FieldDecision, FieldEvidence
from core.thread_details import normalize_detail

_PAGE_SITES = frozenset({"f95", "lc"})


def reads_own_values(
    ref: SourceRef, owned: Collection[str], row: Mapping[str, object] | None
) -> bool:
    """Whether the projection row holds values wLib read itself.

    F95 and LC page reads, DLsite works the signed-in account owns, and
    sources of a provider with `live_values` that an update check read live.
    These values stay usable with the catalog off.
    """
    if ref.site in _PAGE_SITES or (
        ref.site == "dlsite" and ref.external_id.upper() in owned
    ):
        return True
    provider = get_provider(ref.site)
    return (
        row is not None
        and bool(str(row.get("live_at") or ""))
        and provider is not None
        and Capability.LIVE_VALUES in provider.capabilities
    )


def allowed_paths(
    ref: SourceRef,
    *,
    catalog_on: bool,
    owned: Collection[str],
    row: Mapping[str, object] | None,
    withdrawn: bool = False,
) -> frozenset[AcquisitionPath]:
    """The acquisition paths whose evidence this listing may use now.

    A withdrawn listing (removed at the source) uses none, even when cached.
    Catalog copies need the catalog on; a purchase needs the work still owned.
    """
    if withdrawn:
        return frozenset()
    paths: set[AcquisitionPath] = {
        AcquisitionPath.PAGE,
        AcquisitionPath.EXTENSION,
        AcquisitionPath.LIVE,
    }
    if catalog_on:
        paths.add(AcquisitionPath.CATALOG)
    if ref.site == "dlsite" and ref.external_id.upper() in owned:
        paths.add(AcquisitionPath.PURCHASE)
    if catalog_on or reads_own_values(ref, owned, row):
        paths.add(AcquisitionPath.UNKNOWN)
    return frozenset(paths)


def seed_observations(
    ref: SourceRef,
    stored: Mapping[str, object],
    stored_at: str,
    *,
    own_reads: bool,
) -> list[Observation]:
    """Evidence for a listing that has none yet, from its projection row.

    The path stays unknown. The row's time is kept only when the row holds
    wLib's own reads; a catalog-only row's time is a snapshot time, so its
    observations get an unknown time instead.
    """
    return [
        obs
        for obs in observations_from_values(
            ref.site,
            ref.external_id,
            stored,
            AcquisitionPath.UNKNOWN,
            observed_at=stored_at if own_reads else "",
        )
        if obs.usable
    ]


def overlay_evidence(
    base: Mapping[str, object] | None,
    observations: Iterable[Observation],
    allowed: frozenset[AcquisitionPath],
) -> tuple[SourceValues | None, dict[str, FieldEvidence]]:
    """A listing's effective values: freshest usable evidence over the projection.

    Observations of another edition (non-empty scope) stay qualified and never
    replace this listing's value. With no allowed path the listing gives
    nothing, projection included.
    """
    if not allowed:
        return None, {}
    by_field: dict[str, list[Observation]] = {}
    merged: dict[str, object] = dict(base or {})
    for obs in observations:
        if obs.scope:
            continue
        # The legacy projection is a copy, not an independent observation.
        # Once we know a field's path it must pass the same permission check.
        _ = merged.pop(obs.field, None)
        if obs.field == "rating":
            _ = merged.pop("rating_count", None)
        if obs.path in allowed:
            by_field.setdefault(obs.field, []).append(obs)
    evidence: dict[str, FieldEvidence] = {}
    for name in EVIDENCE_FIELDS:
        best = freshest(by_field.get(name, ()))
        if best is not None:
            merged[name] = best.value
            if name == "rating":
                merged["rating_count"] = best.rating_count
            evidence[name] = FieldEvidence(str(best.path), best.observed_at)
        elif isinstance(merged.get(name), str) and str(merged[name]).strip():
            evidence[name] = FieldEvidence(str(AcquisitionPath.UNKNOWN), "")
    if base is None and not evidence:
        return None, {}
    return cast(SourceValues, cast(object, merged)), evidence


def origins_for(
    decisions: Mapping[str, FieldDecision],
    accepted: Collection[str],
) -> dict[str, FieldOrigin]:
    """Origins of the fields whose chosen value the baseline rules accepted."""
    found: dict[str, FieldOrigin] = {}
    for name in accepted:
        decision = decisions.get(name)
        if decision is None or not decision.has_candidate:
            continue
        found[name] = FieldOrigin(
            name,
            decision.site,
            decision.external_id,
            decision.path,
            decision.observed_at,
            decision.reason,
            str(normalize_detail(name, decision.candidate)),
        )
    return found


def unavailable_origins(
    origins: Mapping[int, Mapping[str, FieldOrigin]],
) -> set[tuple[str, str]]:
    """Batch-check applied origins before exposing cached provider data."""
    from core import game_lookup
    from core.source_choices import sites_off

    keys = {
        (origin.site, origin.external_id)
        for fields in origins.values()
        for origin in fields.values()
    }
    if not keys:
        return set()
    off = sites_off()
    return game_lookup.unavailable_metadata_sources(sorted(keys)) | {
        key for key in keys if key[0] in off
    }


def blocked_cover(
    game: Mapping[str, object],
    origins: Mapping[str, FieldOrigin],
    blocked: set[tuple[str, str]],
) -> bool:
    """Hide an unavailable provider's applied URL, preserving later edits."""
    from core.sources.identity import source_in_use
    from core.sources.resolve import values_equal

    origin = origins.get("cover_image_path")
    if origin is None or not values_equal(
        "cover_image_path", game.get("cover_image_path"), origin.value
    ):
        return False

    return (origin.site, origin.external_id) in blocked or not source_in_use(
        game, SourceRef(origin.site, origin.external_id, ""), off=()
    )

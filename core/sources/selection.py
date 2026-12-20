# SPDX-License-Identifier: GPL-3.0-or-later
"""The shared candidate selector (metadata-resolution foundations).

One pure function decides each descriptive field (and the rating pair) for the
library, Discover cards, Add Game drafts and lookups. Callers pass explicit
inputs; nothing here reads settings, the database or the network:

- `candidates`: one per eligible listing, already filtered for sites turned
  off, ignored identities, LC tier and withdrawals.
- `protected`: fields whose current library value stays (locks, user edits).
- `field_choice`: the game's per-field choice, a provider id or an exact
  listing `"site:id"` (library only; Discover and drafts pass none).
- `explicit_primary`: the user's saved primary site, '' when none was saved.
- `field_orders`: the user's global order per field (`metadata_field_order`).
- `restricted`: `(site, field)` pairs this context cannot use (Discover never
  loads LewdCorner images, for example).
- `current`: the library's current values, for retained explanations.

Each decision says why its value won: `protected`, `selected` (per-field
choice), `inherited` (explicit primary), `ordered` (the user's field order),
`automatic` (the built-in order) or `retained` (no eligible candidate; the
current value stays). A built-in default is never reported as an explicit
primary. A per-field choice that gave nothing stays stored (dormant) and is
named in `FieldDecision.dormant` so the UI can explain the fallback.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from core import database
from core.source_choices import normalize_listing_id
from core.sources.base import RESOLVED_FIELDS, builtin_provider_order
from core.sources.fields import AcquisitionPath

Reason = Literal[
    "protected", "selected", "inherited", "ordered", "automatic", "retained"
]


@dataclass(frozen=True)
class FieldEvidence:
    """Where one candidate value was observed ('' path or time when unknown)."""

    path: str = str(AcquisitionPath.UNKNOWN)
    observed_at: str = ""


@dataclass(frozen=True)
class Candidate:
    """The usable values of one exact listing."""

    site: str
    external_id: str
    values: Mapping[str, object]
    evidence: Mapping[str, FieldEvidence] = field(
        default_factory=lambda: dict[str, FieldEvidence]()
    )


@dataclass(frozen=True)
class SelectionInputs:
    candidates: Sequence[Candidate]
    protected: frozenset[str] = frozenset()
    field_choice: Mapping[str, str] = field(default_factory=lambda: dict[str, str]())
    explicit_primary: str = ""
    field_orders: Mapping[str, Sequence[str]] = field(
        default_factory=lambda: dict[str, Sequence[str]]()
    )
    restricted: frozenset[tuple[str, str]] = frozenset()
    current: Mapping[str, object] = field(default_factory=lambda: dict[str, object]())
    fields: Sequence[str] = RESOLVED_FIELDS


@dataclass(frozen=True)
class FieldDecision:
    """The outcome for one field.

    `value` (and `rating_count`) is what the field shows: the candidate's value,
    or the current library value for `protected` and `retained`. `candidate`
    holds the winning candidate's value even when the field is protected, so
    callers can show that a source differs.
    """

    field: str
    reason: Reason
    value: str
    candidate: str = ""
    rating_count: int | None = None
    site: str = ""
    external_id: str = ""
    path: str = ""
    observed_at: str = ""
    # The per-field choice that could not supply a value ('' when none).
    dormant: str = ""

    @property
    def has_candidate(self) -> bool:
        return bool(self.site)


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _ordered(
    by_builtin: Sequence[Candidate], primary: str, order: Sequence[str]
) -> list[tuple[Candidate, Reason]]:
    """Apply the explicit primary, then this field's global provider order."""
    user_order = [str(site).strip().lower() for site in order if str(site).strip()]
    preferred: list[tuple[str, Reason]] = [
        *([(primary, "inherited")] if primary else []),
        *((site, "ordered") for site in user_order),
    ]
    ordered: list[tuple[Candidate, Reason]] = []
    seen: set[int] = set()
    for site, reason in preferred:
        for index, item in enumerate(by_builtin):
            if index not in seen and item.site == site:
                ordered.append((item, reason))
                seen.add(index)
    for index, item in enumerate(by_builtin):
        if index not in seen:
            ordered.append((item, "automatic"))
    return ordered


def choice_matches(item: Candidate, choice: str) -> bool:
    """Whether a per-field choice (`"site"` or `"site:id"`) names `item`."""
    site, sep, external_id = choice.partition(":")
    if item.site != site:
        return False
    return not sep or normalize_listing_id(site, item.external_id) == (
        normalize_listing_id(site, external_id)
    )


def select_fields(inputs: SelectionInputs) -> dict[str, FieldDecision]:
    """Decide every field in `inputs.fields`; deterministic for equal inputs."""
    decisions: dict[str, FieldDecision] = {}
    unknown = FieldEvidence()
    # Every field has the same deterministic tie-break and most share
    # the default order. A field override never mutates that shared order.
    by_builtin = sorted(
        inputs.candidates,
        key=lambda item: (
            builtin_provider_order(item.site),
            item.site,
            item.external_id,
        ),
    )
    primary = database.normalize_primary_source(inputs.explicit_primary)
    default = _ordered(by_builtin, primary, ())
    for name in inputs.fields:
        order = inputs.field_orders.get(name)
        slots: list[tuple[Candidate, Reason]] = (
            _ordered(by_builtin, primary, order) if order else default
        )
        winner: tuple[Candidate, Reason] | None = None
        choice = ""
        raw = inputs.field_choice.get(name)
        if raw:
            # An artwork role picks the asset value before selection.
            site, sep, ext = str(raw).strip().partition("@")[0].partition(":")
            choice = f"{site.lower()}{sep}{ext}"
            if choice:
                slots = [
                    *(
                        (item, "selected")
                        for item, _ in slots
                        if choice_matches(item, choice)
                    ),
                    *slots,
                ]
        for item, reason in slots:
            if (item.site, name) in inputs.restricted:
                continue
            if _text(item.values.get(name)):
                winner = (item, reason)
                break
        current = _text(inputs.current.get(name))
        current_count = (
            database.coerce_rating_count(inputs.current.get("rating_count"))
            if name == "rating"
            else None
        )
        if winner is None:
            decisions[name] = FieldDecision(
                name, "retained", current, rating_count=current_count, dormant=choice
            )
            continue
        item, reason = winner
        dormant = choice if choice and reason != "selected" else ""
        value = _text(item.values.get(name))
        # Rating and review count stay one pair: a missing count stays unknown.
        count = (
            database.coerce_rating_count(item.values.get("rating_count"))
            if name == "rating"
            else None
        )
        evidence = item.evidence.get(name, unknown)
        protected = name in inputs.protected
        decisions[name] = FieldDecision(
            name,
            "protected" if protected else reason,
            current if protected else value,
            value,
            current_count if protected else count,
            item.site,
            item.external_id,
            evidence.path,
            evidence.observed_at,
            dormant,
        )
    return decisions


def catalog_values(
    candidates: Sequence[Candidate],
    fields: Sequence[str],
    orders: Mapping[str, Sequence[str]],
) -> dict[str, str]:
    """Values only, for catalog cards with no overrides, locks or current row."""
    if len(candidates) == 1:
        # No competing provider, even with a global order. Skip building
        # explanations for fields the index stores only as text.
        values = candidates[0].values
        return {name: _text(values.get(name)) for name in fields}
    decisions = select_fields(
        SelectionInputs(candidates, field_orders=orders, fields=fields)
    )
    return {name: decisions[name].value for name in fields}


def chosen_values(
    decisions: Mapping[str, FieldDecision],
    candidates: Sequence[Candidate],
) -> dict[str, object]:
    """The legacy `choose()` result: each field's winning candidate value.

    Protected fields still report the candidate (the caller's baseline rules
    decide whether it applies); retained fields are left out. A rating brings
    its count and the candidate's `values_at`.
    """
    by_key = {(item.site, item.external_id): item for item in candidates}
    result: dict[str, object] = {}
    for name, decision in decisions.items():
        if not decision.has_candidate or not decision.candidate:
            continue
        result[name] = decision.candidate
        if name == "rating":
            item = by_key.get((decision.site, decision.external_id))
            values: Mapping[str, object] = item.values if item is not None else {}
            result["rating_count"] = database.coerce_rating_count(
                values.get("rating_count")
            )
            result["rating_updated_at"] = _text(values.get("values_at"))
    return result

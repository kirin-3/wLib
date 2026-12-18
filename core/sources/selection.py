# SPDX-License-Identifier: GPL-3.0-or-later
"""The shared candidate selector (metadata-resolution foundations).

One pure function decides each descriptive field (and the rating pair) for the
library, Discover cards, Add Game drafts and lookups. Callers pass explicit
inputs; nothing here reads settings, the database or the network:

- `candidates`: one per eligible listing, already filtered for sites turned
  off, ignored identities, LC tier and withdrawals.
- `protected`: fields whose current library value stays (locks, user edits).
- `field_choice`: a per-field site choice (empty until source preferences).
- `explicit_primary`: the user's saved primary site, '' when none was saved.
- `global_order`: the user's site order (empty until source preferences).
- `restricted`: `(site, field)` pairs this context cannot use (Discover never
  loads LewdCorner images, for example).
- `current`: the library's current values, for retained explanations.

Each decision says why its value won: `protected`, `selected` (per-field
choice), `inherited` (explicit primary or the user's order), `automatic` (the
built-in order) or `retained` (no eligible candidate; the current value stays).
A built-in default is never reported as an explicit primary.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from core import database
from core.sources.base import RESOLVED_FIELDS, builtin_provider_order
from core.sources.fields import AcquisitionPath

Reason = Literal["protected", "selected", "inherited", "automatic", "retained"]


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
    global_order: Sequence[str] = ()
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

    @property
    def has_candidate(self) -> bool:
        return bool(self.site)


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _ordered(inputs: SelectionInputs) -> list[tuple[Candidate, Reason]]:
    """Candidates in priority order with the reason a win in that slot gets.

    Sorted first, so the input order never matters: built-in provider order,
    then site and listing id.
    """
    by_builtin = sorted(
        inputs.candidates,
        key=lambda item: (
            builtin_provider_order(item.site),
            item.site,
            item.external_id,
        ),
    )
    primary = database.normalize_primary_source(inputs.explicit_primary)
    user_order = [
        str(site).strip().lower() for site in inputs.global_order if str(site).strip()
    ]
    preferred: list[str] = [*([primary] if primary else []), *user_order]
    ordered: list[tuple[Candidate, Reason]] = []
    seen: set[int] = set()
    for site in preferred:
        for index, item in enumerate(by_builtin):
            if index not in seen and item.site == site:
                ordered.append((item, "inherited"))
                seen.add(index)
    for index, item in enumerate(by_builtin):
        if index not in seen:
            ordered.append((item, "automatic"))
    return ordered


def select_fields(inputs: SelectionInputs) -> dict[str, FieldDecision]:
    """Decide every field in `inputs.fields`; deterministic for equal inputs."""
    ordered = _ordered(inputs)
    decisions: dict[str, FieldDecision] = {}
    for name in inputs.fields:
        winner: tuple[Candidate, Reason] | None = None
        choice = str(inputs.field_choice.get(name) or "").strip().lower()
        slots: list[tuple[Candidate, Reason]] = [
            *(
                (item, "selected")
                for item, _ in ordered
                if choice and item.site == choice
            ),
            *ordered,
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
                name, "retained", current, rating_count=current_count
            )
            continue
        item, reason = winner
        value = _text(item.values.get(name))
        # Rating and review count stay one pair: a missing count stays unknown.
        count = (
            database.coerce_rating_count(item.values.get("rating_count"))
            if name == "rating"
            else None
        )
        evidence = item.evidence.get(name, FieldEvidence())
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
        )
    return decisions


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

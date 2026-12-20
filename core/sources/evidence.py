# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-field source evidence (metadata-resolution foundations).

An observation is what one acquisition path said about one field of one exact
listing at one time: a usable value, or why there is none. Catalog snapshots,
thread pages, live API reads, DLsite purchases and extension payloads are all
normalized into the same shape, so freshness is compared field by field and
listing by listing instead of per source row.

Freshness rule (`newer_than`), used for storage and for selection alike:

1. A known observation time outranks an unknown one.
2. A later known time wins.
3. Equal times (or two unknown times) prefer direct evidence to a catalog copy
   (`PATH_RANK`), then the same path replaces itself (a re-read is the current
   state of that path).

Publishing, importing or reopening a snapshot does not change a catalog row's
`last_seen`, so it cannot promote an unchanged observation over a fresher one.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from functools import cmp_to_key
from typing import cast

from core.field_evidence import Observation as Observation
from core.sources.fields import (
    FIELD_SPECS,
    PATH_RANK,
    SELECTED_FAMILIES,
    AcquisitionPath,
    Availability,
    field_contract,
)

# The fields the shared selector reads from evidence (descriptive, media and
# the rating pair), in `RESOLVED_FIELDS` order.
EVIDENCE_FIELDS: tuple[str, ...] = tuple(
    name for name, spec in FIELD_SPECS.items() if spec.family in SELECTED_FAMILIES
)


def decode_value(field: str, raw: object) -> tuple[str, int | None]:
    """The value and (for `rating`) review count of a stored observation."""
    if not isinstance(raw, str) or not raw:
        return "", None
    try:
        decoded = cast(object, json.loads(raw))
    except ValueError:
        return "", None
    if field == "rating" and isinstance(decoded, dict):
        data = cast(dict[str, object], decoded)
        return (
            str(data.get("rating") or "").strip(),
            _rating_count(data.get("rating_count")),
        )
    if isinstance(decoded, str):
        return decoded.strip(), None
    return "", None


_RATING_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def rating_tenths(value: object) -> int | None:
    """A rating text's value in tenths (4.62/5 -> 46), or None."""
    match = _RATING_NUMBER.search(str(value or ""))
    if not match:
        return None
    try:
        return round(float(match.group()) * 10)
    except (ValueError, OverflowError):
        return None


def _rating_count(value: object) -> int | None:
    """A positive review count, else None (the `coerce_rating_count()` rule)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, int) and 0 < value <= 2**63 - 1:
        return value
    return None


def _moment(value: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def path_rank(path: str) -> int:
    try:
        return PATH_RANK[AcquisitionPath(path)]
    except ValueError:
        return PATH_RANK[AcquisitionPath.UNKNOWN]


def newer_than(
    incoming_at: str, incoming_path: str, stored_at: str, stored_path: str
) -> bool:
    """Whether an incoming observation replaces a stored one for the same key."""
    by_time = _compare_times(incoming_at, stored_at)
    if by_time:
        return by_time > 0
    return path_rank(incoming_path) >= path_rank(stored_path)


def _compare_times(left: str, right: str) -> int:
    """-1, 0 or 1 for two observation times; a known time beats an unknown one."""
    a, b = _moment(left), _moment(right)
    if a is None or b is None:
        return int(a is not None) - int(b is not None)
    return (a > b) - (a < b)


def _fresher(left: Observation, right: Observation) -> int:
    """Total order: time, then path rank, then the smaller listing identity."""
    by_time = _compare_times(left.observed_at, right.observed_at)
    if by_time:
        return by_time
    by_path = path_rank(left.path) - path_rank(right.path)
    if by_path:
        return 1 if by_path > 0 else -1
    left_id = (left.site, left.external_id, left.scope)
    right_id = (right.site, right.external_id, right.scope)
    return (left_id < right_id) - (left_id > right_id)


def freshest(observations: Iterable[Observation]) -> Observation | None:
    """The newest usable observation among several for one field.

    Deterministic whatever the input order: freshness rule first, then the
    path rank, then the smaller listing identity.
    """
    usable = [obs for obs in observations if obs.usable]
    if not usable:
        return None
    if len(usable) == 1:
        return usable[0]
    return max(usable, key=cmp_to_key(_fresher))


def observations_from_values(
    site: str,
    external_id: str,
    values: Mapping[str, object],
    path: AcquisitionPath,
    *,
    observed_at: str = "",
    include_missing: bool = True,
) -> list[Observation]:
    """Normalize one read of one listing into per-field observations.

    A field the provider supports through `path` but the read left empty is
    `MISSING` (it never erases a stored value); a field outside the contract
    is skipped. Per-field times in `values["observed_at"]` win over
    `observed_at`.
    """
    raw_times = values.get("observed_at")
    times: Mapping[str, object] = (
        cast(Mapping[str, object], raw_times) if isinstance(raw_times, Mapping) else {}
    )
    found: list[Observation] = []
    for name in EVIDENCE_FIELDS:
        raw = values.get(name)
        text = raw.strip() if isinstance(raw, str) else ""
        if not include_missing and not text:
            continue
        contract = field_contract(site, name)
        if contract is None or (
            path is not AcquisitionPath.UNKNOWN and path not in contract.paths
        ):
            continue
        at = str(times.get(name) or observed_at or "").strip()
        if not text:
            found.append(
                Observation(
                    site,
                    external_id,
                    name,
                    path,
                    at,
                    availability=Availability.MISSING,
                )
            )
            continue
        found.append(
            Observation(
                site,
                external_id,
                name,
                path,
                at,
                text,
                _rating_count(values.get("rating_count")) if name == "rating" else None,
            )
        )
    return found

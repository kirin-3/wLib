# SPDX-License-Identifier: GPL-3.0-or-later
"""Plain types of per-field source evidence (metadata-resolution foundations).

A leaf module: it imports nothing from `core`, so `core.database` can name
these types without an import cycle. `core.sources.fields`,
`core.sources.evidence` and `core.sources.evidence_storage` re-export them.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum


class AcquisitionPath(StrEnum):
    """How wLib obtained an observation."""

    CATALOG = "catalog"  # The shared catalog snapshot (a copy of a site read).
    PAGE = "page"  # wLib read the site page itself (F95 and LC threads).
    LIVE = "live"  # A site API read during an update check (VNDB, Steam).
    PURCHASE = "purchase"  # The signed-in DLsite account's purchase list.
    EXTENSION = "extension"  # The browser extension sent the page it read.
    # Values a wLib version before field evidence stored, path unknown.
    UNKNOWN = "unknown"


# Direct evidence beats a catalog copy of the same moment; the order of the
# rest is a stable, documented tie break (docs/backend.md).
PATH_RANK: Mapping[AcquisitionPath, int] = {
    AcquisitionPath.PURCHASE: 5,
    AcquisitionPath.LIVE: 4,
    AcquisitionPath.PAGE: 3,
    AcquisitionPath.EXTENSION: 2,
    AcquisitionPath.CATALOG: 1,
    AcquisitionPath.UNKNOWN: 0,
}


class Availability(StrEnum):
    """What one read says about one field of one listing."""

    USABLE = "usable"  # A value the resolver may use.
    MISSING = "missing"  # Supported, but this read had no value.
    UNSUPPORTED = "unsupported"  # The provider never supplies the field.
    RESTRICTED = "restricted"  # The device lacks the access (LC Plus, account).
    DISABLED = "disabled"  # The site is turned off on this device.
    UNAVAILABLE = "unavailable"  # Temporarily unreachable or failed read.
    WITHDRAWN = "withdrawn"  # The listing was removed at the source.


@dataclass(frozen=True)
class Observation:
    """One field of one listing as one read saw it.

    `scope` qualifies the observation inside its listing: '' is the listing's
    own (selected) edition; anything else (such as `release:<id>`) belongs to
    another edition and is kept but never selected for this one.
    `rating_count` travels with `rating` only.
    """

    site: str
    external_id: str
    field: str
    path: AcquisitionPath
    observed_at: str = ""
    value: str = ""
    rating_count: int | None = None
    availability: Availability = Availability.USABLE
    scope: str = ""

    @property
    def usable(self) -> bool:
        return self.availability is Availability.USABLE and bool(self.value)

    def encoded_value(self) -> str:
        """The stored form of the value (JSON; the rating keeps its count)."""
        if self.field == "rating":
            return json.dumps(
                {"rating": self.value, "rating_count": self.rating_count},
                ensure_ascii=False,
            )
        return json.dumps(self.value, ensure_ascii=False)


@dataclass(frozen=True)
class FieldOrigin:
    """Where an applied field value came from."""

    field: str
    site: str
    external_id: str
    path: str
    observed_at: str
    reason: str
    value: str
    scope: str = ""

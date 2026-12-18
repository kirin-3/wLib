# SPDX-License-Identifier: GPL-3.0-or-later
"""Field contracts of the source providers (metadata-resolution foundations).

A provider's broad capabilities (`Capability.VALUES`, ...) cannot explain why a
field is missing or why two sites disagree. The contracts here describe, for
each built-in provider and field, the kind of value, its scope, the merge
family that decides it, the acquisition paths that can supply it and the access
the device needs. Support, collection and presence stay separate questions:

- a field outside a provider's contract is *unsupported* there;
- a supported field one read did not include is *missing* on that listing;
- a supported field the device cannot reach (LC Plus, a DLsite account, a site
  turned off) is *restricted* or *disabled*, never "missing".

Reading these contracts never sends a request, enables a provider or reveals a
restricted value: they are constants.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from core.field_evidence import PATH_RANK as PATH_RANK
from core.field_evidence import AcquisitionPath as AcquisitionPath
from core.field_evidence import Availability as Availability


FieldScope = Literal["work", "listing", "release"]
FieldType = Literal["text", "url", "rating", "list", "flag", "enum"]
# How a field is decided. Only "descriptive", "media" and "rating" take part
# in the shared candidate selection; the others follow their own rules.
MergeFamily = Literal[
    "descriptive", "media", "rating", "tags", "version", "status", "entitlement"
]
# Access a device needs for a provider field; "" is open access.
Access = Literal["", "lc_plus", "account"]


@dataclass(frozen=True)
class FieldSpec:
    """What one field is, whatever provider supplies it."""

    name: str
    type: FieldType
    scope: FieldScope
    family: MergeFamily


FIELD_SPECS: Mapping[str, FieldSpec] = {
    spec.name: spec
    for spec in (
        FieldSpec("title", "text", "work", "descriptive"),
        FieldSpec("original_title", "text", "work", "descriptive"),
        FieldSpec("developer", "text", "work", "descriptive"),
        FieldSpec("cover_image_path", "url", "listing", "media"),
        FieldSpec("overview", "text", "listing", "descriptive"),
        # An engine or a language can differ between editions of one game.
        FieldSpec("engine", "text", "release", "descriptive"),
        FieldSpec("language", "text", "release", "descriptive"),
        # Rating and its review count are one atomic pair.
        FieldSpec("rating", "rating", "listing", "rating"),
        FieldSpec("tags", "list", "listing", "tags"),
        FieldSpec("version", "text", "release", "version"),
        FieldSpec("dev_status", "enum", "work", "status"),
        FieldSpec("entitlement", "flag", "listing", "entitlement"),
    )
}

# Families the shared selector decides (`core/sources/selection.py`).
SELECTED_FAMILIES: frozenset[MergeFamily] = frozenset(
    {"descriptive", "media", "rating"}
)


@dataclass(frozen=True)
class FieldContract:
    """How one provider supplies one field."""

    field: str
    paths: frozenset[AcquisitionPath]
    access: Access = ""

    @property
    def spec(self) -> FieldSpec:
        return FIELD_SPECS[self.field]


def _contracts(
    paths_by_field: Mapping[str, frozenset[AcquisitionPath]], access: Access = ""
) -> Mapping[str, FieldContract]:
    return {
        name: FieldContract(name, paths, access)
        for name, paths in paths_by_field.items()
    }


_C = AcquisitionPath.CATALOG
_P = AcquisitionPath.PAGE
_E = AcquisitionPath.EXTENSION
_L = AcquisitionPath.LIVE
_B = AcquisitionPath.PURCHASE

_THREAD = frozenset({_C, _P, _E})
_CATALOG = frozenset({_C})
_CATALOG_LIVE = frozenset({_C, _L})

# The fields each built-in provider can supply, from the readers in
# `core/game_lookup.py` (catalog), `core/sources/resolve.py` (thread pages and
# the extension), `core/vndb.py` and `core/steam_store.py` (live) and
# `core/dlsite_import.py` (purchases). Anything else is unsupported there.
PROVIDER_FIELDS: Mapping[str, Mapping[str, FieldContract]] = {
    "f95": _contracts(
        {
            "title": _THREAD,
            "developer": _THREAD,
            "cover_image_path": _THREAD,
            "rating": _THREAD,
            "engine": _THREAD,
            "overview": _THREAD,
            "original_title": _THREAD,
            "language": _THREAD,
            "tags": frozenset({_C, _P}),
            "version": frozenset({_C, _P}),
            "dev_status": frozenset({_C, _P}),
        }
    ),
    # A Premium thread needs LC Plus on this device; a Free one does not.
    "lc": _contracts(
        {
            "title": _THREAD,
            "developer": _THREAD,
            "cover_image_path": _THREAD,
            "rating": _THREAD,
            "engine": _THREAD,
            "overview": _THREAD,
            "original_title": _CATALOG,
            "language": _THREAD,
            "tags": _THREAD,
            "version": frozenset({_C, _P}),
            "dev_status": frozenset({_C, _P}),
        },
        access="lc_plus",
    ),
    "dlsite": {
        **_contracts(
            {
                "title": frozenset({_C, _B}),
                "original_title": frozenset({_C, _B}),
                "developer": frozenset({_C, _B}),
                "cover_image_path": frozenset({_C, _B}),
                "rating": _CATALOG,
                "overview": _CATALOG,
                "tags": frozenset({_C, _B}),
            }
        ),
        "entitlement": FieldContract("entitlement", frozenset({_B}), "account"),
    },
    "vndb": _contracts(
        {
            "title": _CATALOG_LIVE,
            "original_title": _CATALOG_LIVE,
            "developer": _CATALOG_LIVE,
            "cover_image_path": _CATALOG_LIVE,
            "rating": _CATALOG_LIVE,
            "overview": _CATALOG_LIVE,
            "tags": _CATALOG_LIVE,
            "dev_status": _CATALOG_LIVE,
        }
    ),
    "ryuugames": _contracts(
        {
            "title": _CATALOG,
            "developer": _CATALOG,
            "cover_image_path": _CATALOG,
            "original_title": _CATALOG,
            "language": _CATALOG,
            "overview": _CATALOG,
            "version": _CATALOG,
        }
    ),
    # Steam supports languages even before all catalog rows collect them.
    "steam": _contracts(
        {
            "language": _CATALOG,
            "title": _CATALOG_LIVE,
            "developer": _CATALOG_LIVE,
            "cover_image_path": _CATALOG_LIVE,
            "rating": _CATALOG_LIVE,
            "overview": _CATALOG_LIVE,
            "tags": _CATALOG_LIVE,
        }
    ),
    "itch": _contracts(
        {
            "title": _CATALOG,
            "developer": _CATALOG,
            "cover_image_path": _CATALOG,
            "overview": _CATALOG,
            "tags": _CATALOG,
        }
    ),
    "animesharing": _contracts(
        {
            "title": _CATALOG,
            "developer": _CATALOG,
        }
    ),
}


def field_contract(site: str, field: str) -> FieldContract | None:
    """The contract of `field` at `site`, or None when the site never supplies it."""
    return PROVIDER_FIELDS.get(site, {}).get(field)


def supports(site: str, field: str, path: AcquisitionPath | None = None) -> bool:
    """Whether `site` can supply `field` (through `path`, when given)."""
    contract = field_contract(site, field)
    if contract is None:
        return False
    return path is None or path in contract.paths or path is AcquisitionPath.UNKNOWN


@dataclass(frozen=True)
class DeviceAccess:
    """What this device may read, for availability checks.

    Built by the caller from settings it already holds; nothing here reads
    settings or the network.
    """

    sites_off: frozenset[str] = frozenset()
    lc_enabled: bool = True
    lc_plus: bool = False
    dlsite_account: bool = False


def field_availability(
    site: str,
    field: str,
    access: DeviceAccess,
    *,
    premium: bool = False,
) -> Availability:
    """Whether `field` of a `site` listing can contribute on this device.

    Returns `USABLE` when the field is supported and reachable (a read may still
    have no value, which the observation reports as `MISSING`).
    """
    contract = field_contract(site, field)
    if contract is None:
        return Availability.UNSUPPORTED
    if site in access.sites_off or (site == "lc" and not access.lc_enabled):
        return Availability.DISABLED
    if contract.access == "lc_plus" and premium and not access.lc_plus:
        return Availability.RESTRICTED
    if contract.access == "account" and not access.dlsite_account:
        return Availability.RESTRICTED
    return Availability.USABLE


def provider_field_table() -> list[dict[str, object]]:
    """The contracts as plain rows (docs, tests and inspection; no side effects)."""
    rows: list[dict[str, object]] = []
    for site, contracts in PROVIDER_FIELDS.items():
        for name in FIELD_SPECS:
            contract = contracts.get(name)
            rows.append(
                {
                    "site": site,
                    "field": name,
                    "supported": contract is not None,
                    "paths": sorted(str(path) for path in contract.paths)
                    if contract
                    else [],
                    "access": contract.access if contract else "",
                    "scope": FIELD_SPECS[name].scope,
                    "family": FIELD_SPECS[name].family,
                }
            )
    return rows

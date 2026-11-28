# SPDX-License-Identifier: GPL-3.0-or-later
"""Static registry of game metadata source providers in default priority order.

Link-only store sites (`steam`, `itch`, `fanza`, `patreon`, `subscribestar`,
`gumroad`, `other`) stay in `core/store_links.py` and are not providers.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import final

from core import f95zone, game_lookup, lewdcorner
from core.sources.base import (
    Capability,
    SourceProvider,
    SourceRef,
    SourceValues,
    VersionChecker,
)
from core.store_links import link_from_id, parse_store_link


@final
class F95Provider:
    id: str = "f95"
    display_name: str = "F95Zone"
    order: int = 0
    capabilities: frozenset[Capability] = frozenset(
        {
            Capability.IDENTIFY,
            Capability.VALUES,
            Capability.VERSION,
            Capability.THREAD_STATES,
        }
    )

    def identify(self, url: str) -> SourceRef | None:
        normalized = f95zone.normalize_thread_url(url)
        if not normalized.startswith("https://f95zone.to/threads/"):
            return None
        thread_id = f95zone.extract_thread_id(normalized)
        if not thread_id:
            return None
        return SourceRef(
            site=self.id, external_id=thread_id, url=normalized, origin="own"
        )

    def url_for_id(self, external_id: str) -> str:
        text = external_id.strip()
        return f"https://f95zone.to/threads/{text}/" if text else ""

    def catalog_values(self, refs: Sequence[SourceRef]) -> dict[str, SourceValues]:
        ids = [ref.external_id for ref in refs if ref.site == self.id]
        return game_lookup.source_catalog_values(self.id, ids)


@final
class LcProvider:
    id: str = "lc"
    display_name: str = "LewdCorner"
    order: int = 1
    capabilities: frozenset[Capability] = frozenset(
        {
            Capability.IDENTIFY,
            Capability.VALUES,
            Capability.VERSION,
            Capability.THREAD_STATES,
        }
    )

    def identify(self, url: str) -> SourceRef | None:
        thread_id = lewdcorner.extract_thread_id(url)
        if not thread_id:
            return None
        normalized = lewdcorner.normalize_thread_url(url)
        return SourceRef(
            site=self.id, external_id=thread_id, url=normalized, origin="own"
        )

    def url_for_id(self, external_id: str) -> str:
        text = external_id.strip()
        return f"https://lewdcorner.com/threads/{text}/" if text else ""

    def catalog_values(self, refs: Sequence[SourceRef]) -> dict[str, SourceValues]:
        ids = [ref.external_id for ref in refs if ref.site == self.id]
        return game_lookup.source_catalog_values(self.id, ids)


class _StoreLinkProvider:
    """Provider whose URL parsing and canonical URLs come from `core/store_links.py`."""

    id: str
    display_name: str
    order: int
    capabilities: frozenset[Capability]

    def __init__(
        self,
        site_id: str,
        display_name: str,
        order: int,
        capabilities: frozenset[Capability],
    ) -> None:
        self.id = site_id
        self.display_name = display_name
        self.order = order
        self.capabilities = capabilities

    def identify(self, url: str) -> SourceRef | None:
        link = parse_store_link(url)
        if link is None or link["source"] != self.id:
            return None
        return SourceRef(
            site=self.id, external_id=link["id"], url=link["url"], origin="own"
        )

    def url_for_id(self, external_id: str) -> str:
        link = link_from_id(self.id, external_id.strip())
        return link["url"] if link is not None else ""

    def catalog_values(self, refs: Sequence[SourceRef]) -> dict[str, SourceValues]:
        ids = [ref.external_id for ref in refs if ref.site == self.id]
        return game_lookup.source_catalog_values(self.id, ids)


PROVIDERS: tuple[SourceProvider, ...] = (
    F95Provider(),
    LcProvider(),
    _StoreLinkProvider(
        "dlsite",
        "DLsite",
        2,
        frozenset({Capability.IDENTIFY, Capability.VALUES}),
    ),
    _StoreLinkProvider(
        "vndb",
        "VNDB",
        3,
        frozenset({Capability.IDENTIFY, Capability.VALUES}),
    ),
    _StoreLinkProvider(
        "ryuugames",
        "Ryuugames",
        4,
        frozenset({Capability.IDENTIFY, Capability.VALUES, Capability.VERSION}),
    ),
)

_BY_ID: dict[str, SourceProvider] = {provider.id: provider for provider in PROVIDERS}
PROVIDER_ORDER: tuple[str, ...] = tuple(provider.id for provider in PROVIDERS)
PROVIDER_IDS: frozenset[str] = frozenset(PROVIDER_ORDER)
_ORDER_INDEX: dict[str, int] = {provider.id: provider.order for provider in PROVIDERS}


def all_providers() -> tuple[SourceProvider, ...]:
    """All registered source providers in default priority order."""
    return PROVIDERS


def get_provider(site: str) -> SourceProvider | None:
    """Return the registered provider for `site`, or None."""
    return _BY_ID.get(str(site or "").strip().lower())


def provider_order(site: str) -> int:
    """Sort key for a provider id (unknown ids sort after all built-ins)."""
    return _ORDER_INDEX.get(str(site or "").strip().lower(), len(PROVIDERS))


def identify_url(url: str) -> SourceRef | None:
    """Identify `url` with the first matching registered provider, or None."""
    for provider in PROVIDERS:
        ref = provider.identify(url)
        if ref is not None:
            return ref
    return None


def version_checkers() -> tuple[VersionChecker, ...]:
    """Return version checkers for providers with `Capability.VERSION`, in check order."""
    from core.sources.checkers import (
        F95VersionChecker,
        LcVersionChecker,
        RyuugamesVersionChecker,
    )

    by_site: dict[str, VersionChecker] = {
        "lc": LcVersionChecker(),
        "f95": F95VersionChecker(),
        "ryuugames": RyuugamesVersionChecker(),
    }
    active = [
        by_site[provider.id]
        for provider in PROVIDERS
        if Capability.VERSION in provider.capabilities and provider.id in by_site
    ]
    return tuple(sorted(active, key=lambda checker: checker.check_order))

# SPDX-License-Identifier: GPL-3.0-or-later
"""Static registry of game metadata source providers in default priority order.

Link-only store sites (`steam`, `itch`, `fanza`, `patreon`, `subscribestar`,
`gumroad`, `other`) stay in `core/store_links.py` and are not providers.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import cast, final

from core import f95zone, game_lookup, lewdcorner
from core.sources.base import (
    BuildSite,
    Capability,
    CheckServices,
    DownloadOption,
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
            Capability.BUILDS,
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

    def make_version_checker(self, services: CheckServices) -> VersionChecker:
        from core.sources.checkers import F95VersionChecker

        return F95VersionChecker(services.scraper, services.pages)

    def download_option(
        self,
        game: Mapping[str, object],
        *,
        lc_enabled: bool,
        lc_plus: bool,
        catalog_tier: str = "",
    ) -> DownloadOption | None:
        """A game with an F95 thread can download from it."""
        _ = (lc_enabled, lc_plus, catalog_tier)
        if not game.get("f95_url"):
            return None
        return {"site": self.id, "version": "", "older": False}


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
            Capability.BUILDS,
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

    def make_version_checker(self, services: CheckServices) -> VersionChecker:
        _ = services
        from core.sources.checkers import LcVersionChecker

        return LcVersionChecker()

    def download_option(
        self,
        game: Mapping[str, object],
        *,
        lc_enabled: bool,
        lc_plus: bool,
        catalog_tier: str = "",
    ) -> DownloadOption | None:
        """An active LC thread, unless it is a Plus thread without LC Plus."""
        if not lewdcorner.lc_active(game, lc_enabled):
            return None
        if not lc_plus and catalog_tier.casefold() == "premium":
            return None
        return {"site": self.id, "version": "", "older": False}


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


@final
class RyuugamesProvider(_StoreLinkProvider):
    """Ryuugames store links; its version comes from the catalog."""

    def __init__(self) -> None:
        super().__init__(
            "ryuugames",
            "Ryuugames",
            4,
            frozenset({Capability.IDENTIFY, Capability.VALUES, Capability.VERSION}),
        )

    def make_version_checker(self, services: CheckServices) -> VersionChecker:
        _ = services
        from core.sources.checkers import RyuugamesVersionChecker

        return RyuugamesVersionChecker()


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
    RyuugamesProvider(),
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


def version_checkers(
    services: CheckServices,
    providers: Sequence[SourceProvider] | None = None,
) -> tuple[VersionChecker, ...]:
    """Version checkers of the providers with `Capability.VERSION`, in check order.

    Each provider makes its own checker (`make_version_checker()`); a
    provider that declares the capability without the hook has no checker.
    """
    active: list[VersionChecker] = []
    for provider in PROVIDERS if providers is None else providers:
        if Capability.VERSION not in provider.capabilities:
            continue
        make = cast(
            Callable[[CheckServices], VersionChecker | None] | None,
            getattr(provider, "make_version_checker", None),
        )
        checker = make(services) if make is not None else None
        if checker is not None:
            active.append(checker)
    return tuple(sorted(active, key=lambda checker: checker.check_order))


def build_providers(
    providers: Sequence[SourceProvider] | None = None,
) -> tuple[SourceProvider, ...]:
    """Providers with `Capability.BUILDS`, in provider order."""
    return tuple(
        provider
        for provider in (PROVIDERS if providers is None else providers)
        if Capability.BUILDS in provider.capabilities
    )


def build_site(value: object) -> BuildSite | None:
    """`value` when it names a provider with `Capability.BUILDS`, else None.

    Checks a site that comes from the UI or a saved download job.
    """
    if not isinstance(value, str):
        return None
    return (
        value if any(provider.id == value for provider in build_providers()) else None
    )

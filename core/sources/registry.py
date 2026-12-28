# SPDX-License-Identifier: GPL-3.0-or-later
"""Static registry of game metadata source providers in default priority order.

Link-only store sites (`fanza`, `patreon`, `subscribestar`, `gumroad`,
`other`) stay in `core/store_links.py` and are not providers.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import cast, final

from core import game_lookup
from core.messages import msg
from core.sources.base import (
    THREAD_COLUMNS,
    BuildRead,
    BuildServices,
    BuildSite,
    build_read_failure,
    build_read_from_thread,
    CHECK_CAPABILITIES,
    Capability,
    CheckServices,
    DownloadOption,
    SourceProvider,
    SourceRef,
    SourceValues,
    VersionChecker,
)
from core.sources.fields import PROVIDER_FIELDS, FieldContract
from core.store_links import link_from_id, parse_store_link
from core.source_choices import normalize_ignored_sources, sites_off
from core.sources.identity import (
    sources_in_use,
    thread_identity,
    uses_source,
)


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

    fields: Mapping[str, FieldContract] = PROVIDER_FIELDS["f95"]

    def identify(self, url: str) -> SourceRef | None:
        return thread_identity(self.id, url)

    def url_for_id(self, external_id: str) -> str:
        text = external_id.strip()
        return f"https://f95zone.to/threads/{text}/" if text else ""

    def catalog_values(self, refs: Sequence[SourceRef]) -> dict[str, SourceValues]:
        ids = [ref.external_id for ref in refs if ref.site == self.id]
        return game_lookup.source_catalog_values(self.id, ids)

    def make_checker(self, services: CheckServices) -> VersionChecker:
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
        """A game that uses its F95 thread can download from it."""
        _ = (lc_enabled, lc_plus, catalog_tier)
        if not uses_source(game, self.id):
            return None
        return {"site": self.id, "version": "", "older": False}

    def read_builds(
        self, game: Mapping[str, object], services: BuildServices
    ) -> BuildRead:
        """The F95 thread's builds, read through the signed-in browser."""
        url = str(game.get(THREAD_COLUMNS[self.id]) or "")
        return build_read_from_thread(services.threads.fetch_thread_download_links(url))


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

    fields: Mapping[str, FieldContract] = PROVIDER_FIELDS["lc"]

    def identify(self, url: str) -> SourceRef | None:
        return thread_identity(self.id, url)

    def url_for_id(self, external_id: str) -> str:
        text = external_id.strip()
        return f"https://lewdcorner.com/threads/{text}/" if text else ""

    def catalog_values(self, refs: Sequence[SourceRef]) -> dict[str, SourceValues]:
        ids = [ref.external_id for ref in refs if ref.site == self.id]
        return game_lookup.source_catalog_values(self.id, ids)

    def make_checker(self, services: CheckServices) -> VersionChecker:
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
        _ = lc_enabled
        if not uses_source(game, self.id):
            return None
        if not lc_plus and catalog_tier.casefold() == "premium":
            return None
        return {"site": self.id, "version": "", "older": False}

    def read_builds(
        self, game: Mapping[str, object], services: BuildServices
    ) -> BuildRead:
        """The LC thread's builds, read through the signed-in browser."""
        url = str(game.get(THREAD_COLUMNS[self.id]) or "")
        return build_read_from_thread(
            services.threads.fetch_thread_download_links(url, site="lc")
        )


class _StoreLinkProvider:
    """Provider whose URL parsing and canonical URLs come from `core/store_links.py`."""

    id: str
    display_name: str
    order: int
    capabilities: frozenset[Capability]
    fields: Mapping[str, FieldContract]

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
        self.fields = PROVIDER_FIELDS.get(site_id, {})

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


DLSITE_BUILD_LABEL = msg("downloads.build_label.dlsite")


def _ryuugames_build_label(version: str) -> str:
    if not version:
        return msg("downloads.build_label.ryuugames")
    return msg("downloads.build_label.ryuugames_version", version=version)


def shown_build_label(site: object, label: str) -> str:
    """The message of a label that a download keeps in English."""
    if site == "dlsite" and label == DLSITE_BUILD_LABEL:
        return DLSITE_BUILD_LABEL
    if site == "ryuugames":
        match = re.fullmatch(r"Ryuugames post(?: \((.*)\))?", label)
        if match:
            return _ryuugames_build_label(match[1] or "")
    return label


def _dlsite_source_ids(game: Mapping[str, object]) -> tuple[list[str], bool]:
    """The DLsite IDs that may be the game's purchase, in order, and if they are exact.

    Exact: the game's own DLsite links. A group partner is a related listing
    (it can be another edition or a translation), so it is not exact.

    The rule of `game_sources.py` for one site, repeated here because that
    module imports this one (`tests/test_dlsite_builds.py` checks they agree):
    the own links in use (the default first, then link order); without one,
    the first group partner of a source in use that the game does not ignore,
    unless the site is turned off. A catalog listing the game only follows by
    choice (`source_listings`) is never a purchase.
    """
    from core.sources.identity import own_listings, source_in_use

    off = sites_off()
    own = sources_in_use(game, off=off)
    ids = [ref.external_id for ref in own if ref.site == "dlsite"]
    for ref in own_listings(game):
        if (
            ref.site == "dlsite"
            and ref.external_id not in ids
            and source_in_use(game, ref, off=off)
        ):
            ids.append(ref.external_id)
    if ids or "dlsite" in off:
        return ids, True
    ignored = set(normalize_ignored_sources(game.get("ignored_sources")))
    identities = [(ref.site, ref.external_id) for ref in own]
    partners = game_lookup.catalog_group_partners(identities) if identities else {}
    for identity in identities:
        for site, partner_id in partners.get(identity, ()):
            if site == "dlsite" and f"dlsite:{partner_id}" not in ignored:
                return [partner_id], False
    return [], True


def dlsite_purchase_match(
    game: Mapping[str, object],
) -> tuple[dict[str, object], bool] | None:
    """The purchase the game may download and whether it is exact.

    Exact means the purchase is one of the game's own DLsite links. Library
    ownership never counts: only the local purchase cache does.
    """
    from core import database

    purchases = database.get_dlsite_purchases()
    if not purchases:
        return None
    ids, exact = _dlsite_source_ids(game)
    for workno in ids:
        if (work := purchases.get(workno.upper())) is not None:
            return work, exact
    return None


def _owned_dlsite_work(game: Mapping[str, object]) -> dict[str, object] | None:
    """The purchase of a DLsite listing the game may download (own or group).

    With several own DLsite links, the first one the account bought: the
    purchase stays the download target whichever listing is the default.
    """
    match = dlsite_purchase_match(game)
    return match[0] if match is not None else None


def _dlsite_session_stored() -> bool:
    from core.downloads import credentials

    return bool(credentials.get(credentials.DLSITE_SESSION))


@final
class DlsiteProvider(_StoreLinkProvider):
    """DLsite store links; a purchased work downloads with the account (design D4)."""

    def __init__(self) -> None:
        super().__init__(
            "dlsite",
            "DLsite",
            2,
            frozenset({Capability.IDENTIFY, Capability.VALUES, Capability.BUILDS}),
        )

    def download_option(
        self,
        game: Mapping[str, object],
        *,
        lc_enabled: bool,
        lc_plus: bool,
        catalog_tier: str = "",
    ) -> DownloadOption | None:
        """Offered for a work the stored account bought; it has no version."""
        _ = (lc_enabled, lc_plus, catalog_tier)
        if not _dlsite_session_stored() or _owned_dlsite_work(game) is None:
            return None
        return {"site": self.id, "version": "", "older": False}

    def read_builds(
        self, game: Mapping[str, object], services: BuildServices
    ) -> BuildRead:
        """One build: the purchase, every file of it in one download."""
        _ = services
        from core.downloads.hosts import dlsite as dlsite_host
        from core.downloads.transfer import DownloadError

        work = _owned_dlsite_work(game)
        if work is None:
            return build_read_failure(
                dlsite_host.NOT_OFFERED_MESSAGE, "dlsite_not_owned"
            )
        workno = str(work.get("workno") or "")
        site_id = str(work.get("site_id") or "") or "maniax"
        try:
            parts = dlsite_host.part_urls(site_id, workno)
        except DownloadError as exc:
            from core.dlsite_account import EXPIRED_MESSAGE

            code = "dlsite_expired" if str(exc) == EXPIRED_MESSAGE else "dlsite_failed"
            return build_read_failure(str(exc), code)
        count = len(parts)
        label = (
            "DLsite"
            if count == 1
            else msg("downloads.build_label.dlsite_files", count=count)
        )
        build: dict[str, object] = {
            "label": DLSITE_BUILD_LABEL,
            "section": "",
            "platform": "windows",
            "kind": "full",
            "mirrors": [
                {
                    "url": dlsite_host.page_url(site_id, workno),
                    "host": "dlsite",
                    "label": label,
                    "part": "",
                    "split": False,
                }
            ],
        }
        return {
            "success": True,
            "version": "",
            "builds": [build],
            "archive_password": "",
            "version_fallback": False,
            "error": "",
            "code": "",
        }


def _own_ryuugames_ref(game: Mapping[str, object]) -> SourceRef | None:
    return next(
        (
            ref
            for ref in sources_in_use(game)
            if ref.site == "ryuugames" and ref.origin == "own"
        ),
        None,
    )


@final
class RyuugamesProvider(_StoreLinkProvider):
    """Ryuugames store links; its version comes from the catalog."""

    def __init__(self) -> None:
        super().__init__(
            "ryuugames",
            "Ryuugames",
            4,
            frozenset(
                {
                    Capability.IDENTIFY,
                    Capability.VALUES,
                    Capability.VERSION,
                    Capability.BUILDS,
                }
            ),
        )

    def download_option(
        self,
        game: Mapping[str, object],
        *,
        lc_enabled: bool,
        lc_plus: bool,
        catalog_tier: str = "",
    ) -> DownloadOption | None:
        """Offered for a game that uses an own Ryuugames link (design D9)."""
        _ = (lc_enabled, lc_plus, catalog_tier)
        if _own_ryuugames_ref(game) is None:
            return None
        return {"site": self.id, "version": "", "older": False}

    def read_builds(
        self, game: Mapping[str, object], services: BuildServices
    ) -> BuildRead:
        """One build: the post's download section, read live."""
        _ = services
        from core import ryuugames

        ref = _own_ryuugames_ref(game)
        if ref is None:
            return build_read_failure(
                msg("updates.message.game_has_no_ryuugames_post"), "no_post"
            )
        page = ref.url or self.url_for_id(ref.external_id)
        try:
            post = ryuugames.read_post(ref.external_id, page)
        except ryuugames.RyuugamesError:
            return build_read_failure(
                ryuugames.UNREACHABLE_MESSAGE, "ryuugames_unreachable"
            )
        if not post.mirrors:
            return build_read_failure(
                msg("updates.message.ryuugames_post_lists_no_download"),
                "ryuugames_no_links",
            )
        build: dict[str, object] = {
            "label": _ryuugames_build_label(post.version),
            "section": "",
            "platform": "windows",
            "kind": "full",
            "mirrors": [
                {
                    "url": mirror.url,
                    "host": mirror.host,
                    "label": mirror.label,
                    "part": "",
                    "split": False,
                }
                for mirror in post.mirrors
            ],
        }
        return {
            "success": True,
            "version": post.version,
            "builds": [build],
            "archive_password": post.password,
            "version_fallback": False,
            "error": "",
            "code": "",
        }

    def make_checker(self, services: CheckServices) -> VersionChecker:
        _ = services
        from core.sources.checkers import RyuugamesVersionChecker

        return RyuugamesVersionChecker()


@final
class VndbProvider(_StoreLinkProvider):
    """VNDB visual novels: values from the catalog and VNDB's API, and the
    development status (Completed or Abandoned for a game without a thread)."""

    def __init__(self) -> None:
        super().__init__(
            "vndb",
            "VNDB",
            3,
            frozenset(
                {
                    Capability.IDENTIFY,
                    Capability.VALUES,
                    Capability.LIVE_VALUES,
                    Capability.DEV_STATUS,
                }
            ),
        )

    def make_checker(self, services: CheckServices) -> VersionChecker:
        from core.sources.checkers import VndbChecker

        return VndbChecker(services.sources)


@final
class SteamProvider(_StoreLinkProvider):
    """Steam store apps: values from the catalog and Steam's store API.

    No versions, builds or thread states: nothing downloads or launches
    through Steam, and Steam never writes the latest site.
    """

    def __init__(self) -> None:
        super().__init__(
            "steam",
            "Steam",
            5,
            frozenset({Capability.IDENTIFY, Capability.VALUES, Capability.LIVE_VALUES}),
        )

    def make_checker(self, services: CheckServices) -> VersionChecker:
        from core.sources.checkers import SteamChecker

        return SteamChecker(services.sources)


PROVIDERS: tuple[SourceProvider, ...] = (
    F95Provider(),
    LcProvider(),
    DlsiteProvider(),
    VndbProvider(),
    RyuugamesProvider(),
    SteamProvider(),
    # Catalog values only: no live reads (itch.io has no batch endpoint and
    # Anime-Sharing sits behind Cloudflare). Anime-Sharing threads only open
    # in the browser; wLib never downloads from them.
    _StoreLinkProvider(
        "itch",
        "itch.io",
        6,
        frozenset({Capability.IDENTIFY, Capability.VALUES}),
    ),
    _StoreLinkProvider(
        "animesharing",
        "Anime-Sharing",
        7,
        frozenset({Capability.IDENTIFY, Capability.VALUES}),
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


def checkers(
    services: CheckServices,
    providers: Sequence[SourceProvider] | None = None,
) -> tuple[VersionChecker, ...]:
    """Update checkers of the providers that check something, in check order.

    A provider with `Capability.VERSION`, `Capability.DEV_STATUS` or
    `Capability.LIVE_VALUES` makes its own checker (`make_checker()`); a
    provider that declares one of them without the hook has no checker.
    """
    active: list[VersionChecker] = []
    for provider in PROVIDERS if providers is None else providers:
        if not provider.capabilities & CHECK_CAPABILITIES:
            continue
        make = cast(
            Callable[[CheckServices], VersionChecker | None] | None,
            getattr(provider, "make_checker", None),
        )
        checker = make(services) if make is not None else None
        if checker is not None:
            active.append(checker)
    return tuple(sorted(active, key=lambda checker: checker.check_order))


# The name before update checkers came from three capabilities.
version_checkers = checkers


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

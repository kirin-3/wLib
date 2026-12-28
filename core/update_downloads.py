# SPDX-License-Identifier: GPL-3.0-or-later
"""In-memory, short-lived download links exposed only through opaque IDs."""

from __future__ import annotations

import logging
import re
import sqlite3
from collections import OrderedDict
from urllib.parse import urlsplit
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Literal, NamedTuple, cast, final
from collections.abc import Callable, Mapping, Sequence

from core import database, extension_bridge, game_lookup, lewdcorner, scraper
from core.changelog import ChangelogView, ParsedChangelog, select_changelog
from core.download_policy import (
    DOWNLOAD_POLICY_COLUMN,
    DOWNLOAD_POLICY_SETTING,
    DownloadPolicy,
    effective_download_policy,
    normalize_download_policy,
)
from core.download_ranking import (
    LC_PLUS,
    NO_LINK,
    NO_THREAD,
    PURCHASE_EXPIRED,
    PURCHASE_MISSING,
    PURCHASE_SIGNED_OUT,
    SITE_OFF,
    Ranking,
    automatic_site,
    rank_download_sites,
    review_of,
    review_message,
    target_of,
    tracked_reason,
)
from core.downloads import failures
from core.downloads.hosts import dlsite as dlsite_host
from core.downloads.hosts import mega, pixeldrain
from core.downloads.manager import DownloadManager, Resolve
from core.downloads.queue import (
    BROWSER_KIND,
    GAME_PART_CURRENT_KEY,
    GAME_PART_KEY,
    MOD_PURPOSE,
    READY,
    DownloadQueue,
    QueueJob,
)
from core.downloads.transfer import DownloadError
from core.messages import msg
from core.sources.base import (
    BuildRead,
    BuildServices,
    BuildSite,
    DownloadOption,
    build_read_failure,
)
from core.sources.identity import game_identities, uses_source
from core.sources.registry import build_providers, build_site
from core.sources.tracking import effective_game
from core.versions import actionable_remote_version


# A build identity: what a saved download stores instead of its link.
# `kind` keeps an old-version build apart from the current one with the same label.
# `mirror` is the mirror's own label and `copy` counts earlier mirrors with the
# same identity in one thread read, so two Pixeldrain links in one row differ.
class _LinkKey(NamedTuple):
    site: BuildSite
    label: str
    section: str
    platform: str
    kind: str
    host: str
    part: str
    mirror: str
    copy: int


KEY_FIELDS = _LinkKey._fields
LINK_SECONDS = 300
CHANGELOG_CACHE_TTL_SECONDS = 30 * 60
CHANGELOG_CACHE_MAX_ITEMS = 20


@dataclass(frozen=True)
class _CachedChangelog:
    parsed: ParsedChangelog | None
    stored_at: float


@dataclass
class _Link:
    game_id: int
    key: _LinkKey
    url: str
    created: float
    version: str = ""
    # Which thread read made this link; a later read replaces older links only.
    fetch: int = 0
    password: str = ""
    # The release came from the thread read's rules (a bare title version or
    # the starter post), not from a bracketed title version.
    version_fallback: bool = False
    listing: str = ""
    target: tuple[str, str] | None = None
    # The part of the game (season, episode) that the build is, if the thread
    # has several. Not in the key: jobs of older wLib versions have no part.
    game_part: str = ""
    game_part_current: bool = False

    @property
    def site(self) -> BuildSite:
        return self.key.site


DownloadSite = DownloadOption


def _site_version(
    game: Mapping[str, object],
    site: BuildSite,
    rows: Mapping[str, Mapping[str, object]],
) -> str:
    """The site's latest version from its state row, else its legacy column.

    A row of another thread than the game's current one (left from an older
    thread until the next reconcile or prune) is not read.
    """
    row = rows.get(site)
    current = next(
        (ref.external_id for ref in game_identities(game) if ref.site == site), ""
    )
    if row is not None and current and str(row.get("external_id") or "") == current:
        return str(row.get("latest_version") or "")
    return str(game.get(f"{site}_latest_version") or "")


def _state_rows(game: Mapping[str, object]) -> dict[str, dict[str, object]]:
    raw_id = game.get("id")
    if not isinstance(raw_id, int) or isinstance(raw_id, bool):
        return {}
    try:
        return database.get_game_source_states([raw_id]).get(raw_id, {})
    except sqlite3.Error:
        return {}


def download_sites(
    game: Mapping[str, object],
    *,
    lc_enabled: bool,
    lc_plus: bool,
    catalog_tier: str = "",
    states: Mapping[str, Mapping[str, object]] | None = None,
) -> list[DownloadSite]:
    """The build picker's sites: each provider with `Capability.BUILDS` that offers one.

    The version comes from the site's state row (`states`, read for the game
    when not given). A forum build is "older" only when its version compares
    lower than the tracked version (configure-game-download-sources): never
    by site alone, and never DLsite or Ryuugames.
    """
    rows = _state_rows(game) if states is None else states
    found: list[tuple[BuildSite, str]] = []
    for provider in build_providers():
        make = cast(
            Callable[..., DownloadOption | None] | None,
            getattr(provider, "download_option", None),
        )
        option = (
            make(
                game,
                lc_enabled=lc_enabled,
                lc_plus=lc_plus,
                catalog_tier=catalog_tier,
            )
            if make is not None
            else None
        )
        if option is None:
            continue
        site = option["site"]
        found.append((site, _site_version(game, site, rows)))
    target, target_site = target_of(game, dict(found))
    return [
        {
            "site": site,
            "version": version,
            "older": review_of(site, version, target, target_site)[0],
        }
        for site, version in found
    ]


def default_download_site(
    game: Mapping[str, object], sites: list[DownloadSite]
) -> BuildSite | None:
    """The automatic opening site (design D5), before download preferences.

    The latest version's site; F95 when both threads have it or its site is
    not known; else the primary source's site; else the first offered site.
    `rank_sites()` applies the user's download order on top.
    """
    primary = database.normalize_primary_source(game.get("primary_source"))
    return automatic_site(game, [item["site"] for item in sites], primary)


def unavailable_reasons(
    game: Mapping[str, object],
    offered: Sequence[str],
    *,
    lc_plus: bool,
    catalog_tier: str,
) -> dict[str, str]:
    """Why each build site the game does not offer is missing.

    Read only for the picker's fallback line: a preferred site that cannot
    give a usable build is explained, and no site is turned on for it.
    """
    from core import dlsite_account
    from core.source_choices import sites_off

    off = sites_off()
    reasons: dict[str, str] = {}
    for provider in build_providers():
        site = provider.id
        if site in offered:
            continue
        if site in off:
            reasons[site] = SITE_OFF
        elif site in ("f95", "lc"):
            if not uses_source(game, site):
                reasons[site] = NO_THREAD
            elif site == "lc" and catalog_tier.casefold() == "premium" and not lc_plus:
                reasons[site] = LC_PLUS
        elif site == "dlsite":
            if dlsite_account.session_state() == dlsite_account.EXPIRED:
                reasons[site] = PURCHASE_EXPIRED
            elif not dlsite_account.session_state():
                reasons[site] = PURCHASE_SIGNED_OUT
            else:
                reasons[site] = PURCHASE_MISSING
        elif site == "ryuugames":
            reasons[site] = NO_LINK
    return reasons


def _global_download_policy() -> DownloadPolicy:
    try:
        stored = database.get_setting(DOWNLOAD_POLICY_SETTING)
    except sqlite3.Error:
        # No settings table yet (a fresh or test database): automatic.
        return DownloadPolicy()
    return normalize_download_policy(stored)


def rank_sites(
    game: Mapping[str, object],
    sites: Sequence[DownloadSite],
    *,
    lc_plus: bool,
    catalog_tier: str = "",
) -> Ranking:
    """The one ranking the picker and Download selected use (configure-game-download-sources)."""
    from core.sources.registry import dlsite_purchase_match
    from core import dlsite_account

    if (
        any(item["site"] == "dlsite" for item in sites)
        and dlsite_account.session_state() == dlsite_account.EXPIRED
    ):
        sites = [item for item in sites if item["site"] != "dlsite"]
    policy = effective_download_policy(
        normalize_download_policy(game.get(DOWNLOAD_POLICY_COLUMN)),
        _global_download_policy(),
    )
    offered = [item["site"] for item in sites]
    purchase = ""
    if "dlsite" in offered:
        match = dlsite_purchase_match(game)
        purchase = "" if match is None else ("exact" if match[1] else "related")
    return rank_download_sites(
        game,
        cast(Sequence[Mapping[str, object]], sites),
        policy,
        primary=database.normalize_primary_source(game.get("primary_source")),
        purchase=purchase,
        unavailable=unavailable_reasons(
            game, offered, lc_plus=lc_plus, catalog_tier=catalog_tier
        ),
    )


def read_site_builds(game: Mapping[str, object], site: BuildSite) -> BuildRead:
    """Ask the site's provider for the game's builds (design D5)."""
    provider = next((item for item in build_providers() if item.id == site), None)
    read = cast(
        Callable[[Mapping[str, object], BuildServices], BuildRead] | None,
        getattr(provider, "read_builds", None),
    )
    if read is None:
        return build_read_failure(msg("downloads.message.site_offers_no_downloads"))
    # The scraper module itself: its functions are looked up at call time.
    return read(game, BuildServices(threads=scraper))


def _in_app(host: str, url: str) -> bool:
    """Whether wLib can download this mirror itself.

    Only hosts in IN_APP_HOSTS have adapters. Buzzheavier needs a masked link
    so the extension can open the share page. A direct Pixeldrain or MEGA link
    must be a single file; the adapters do not download folders. A masked link
    stays eligible until the browser resolves it.
    """
    from core.download_links import IN_APP_HOSTS, host_of_domain, masked_download_site

    if host not in IN_APP_HOSTS:
        return False
    if host == "dlsite":
        return dlsite_host.matches(url)
    if masked_download_site(url) is not None:
        return True
    if host == "buzzheavier":
        return False
    try:
        domain = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    if host_of_domain(domain) != host:
        # A link to another site (a Ryuugames post page behind a mirror
        # button) is not the host's own file link.
        return False
    if host == "pixeldrain":
        return pixeldrain.is_file_link(url)
    if host == "mega":
        return not mega.is_folder_link(url)
    return False


def _not_in_app_error(host: str) -> str:
    if host == "pixeldrain":
        return msg("downloads.message.pixeldrain_folder_links_not_supported")
    if host == "mega":
        return msg("downloads.message.unsupported_mega_link_2")
    if host == "buzzheavier":
        return msg("downloads.message.buzzheavier_link_cannot_downloaded_in_app")
    return msg("downloads.message.mirror_cannot_downloaded_in_app")


@final
class UpdateDownloads:
    def __init__(
        self, manager: DownloadManager, queue: DownloadQueue | None = None
    ) -> None:
        self.manager = manager
        self.queue = queue
        self.lock = threading.RLock()
        self.links: dict[str, _Link] = {}
        self._browser_windows: dict[str | int, str] = {}
        # Bumped only when the picker closes (`clear`).
        self.generations: dict[int, int] = {}
        self.fetches: dict[int, int] = {}
        self.picker_fetches: dict[int, int] = {}
        self._changelog_cache: OrderedDict[
            tuple[int, str, str, str], _CachedChangelog
        ] = OrderedDict()

    def _evict_expired_changelogs(self, now: float) -> None:
        expired = [
            key
            for key, item in self._changelog_cache.items()
            if now - item.stored_at >= CHANGELOG_CACHE_TTL_SECONDS
        ]
        for key in expired:
            del self._changelog_cache[key]

    def _get_cached_changelog(
        self, key: tuple[int, str, str, str]
    ) -> tuple[bool, ParsedChangelog | None]:
        now = time.monotonic()
        with self.lock:
            self._evict_expired_changelogs(now)
            item = self._changelog_cache.get(key)
            if item is None:
                return False, None
            self._changelog_cache.move_to_end(key)
            return True, item.parsed

    def _store_cached_changelog(
        self, key: tuple[int, str, str, str], parsed: ParsedChangelog | None
    ) -> None:
        now = time.monotonic()
        with self.lock:
            self._evict_expired_changelogs(now)
            self._changelog_cache[key] = _CachedChangelog(parsed=parsed, stored_at=now)
            self._changelog_cache.move_to_end(key)
            while len(self._changelog_cache) > CHANGELOG_CACHE_MAX_ITEMS:
                _ = self._changelog_cache.popitem(last=False)

    def _picker_changelog(
        self,
        game_id: int,
        game: Mapping[str, object],
        site: BuildSite,
        listing: str,
        read: BuildRead,
    ) -> ChangelogView | None:
        """The changelog of the page the picker just read, also kept for the dialog.

        Any problem gives None: it must never stop the page's downloads.
        """
        parsed = read.get("changelog")
        if site not in ("f95", "lc") or "changelog" not in read:
            return None
        latest = str(game.get("latest_version") or "")
        if listing:
            self._store_cached_changelog((game_id, site, listing, latest), parsed)
        if parsed is None:
            return None
        installed = (
            str(game.get("version") or "") if database.is_game_installed(game) else ""
        )
        if actionable_remote_version(read["version"]):
            latest = read["version"]
        try:
            return select_changelog(parsed, installed, latest)
        except Exception as exc:
            logging.getLogger("wlib.scraper").warning(
                "Game %s (%s): changelog selection failed (%s)",
                game_id,
                site,
                type(exc).__name__,
            )
            return None

    def get_changelog(
        self, game_id: int, site: Literal["f95", "lc"]
    ) -> dict[str, object]:
        """Return the selected changelog for a game's F95 or LC thread."""
        try:
            game = effective_game(game_id)
        except sqlite3.Error:
            game = database.get_game(game_id)
        if not game:
            return {
                "success": False,
                "code": "not_found",
                "error": msg("common.message.game_not_found_3"),
            }
        if not uses_source(game, site):
            return {
                "success": False,
                "code": "no_thread",
                "error": msg("downloads.message.game_does_not_use_site"),
            }
        ref = next((item for item in game_identities(game) if item.site == site), None)
        if ref is None or not ref.url:
            return {
                "success": False,
                "code": "no_thread",
                "error": msg("downloads.message.game_does_not_use_site"),
            }
        installed = (
            str(game.get("version") or "") if database.is_game_installed(game) else ""
        )
        latest = str(game.get("latest_version") or "")
        cache_key = (game_id, site, ref.external_id, latest)
        hit, parsed = self._get_cached_changelog(cache_key)
        if not hit:
            fetched = scraper.fetch_thread_changelog(ref.url, site=site)
            if not fetched.get("success"):
                code = fetched.get("code")
                return {
                    "success": False,
                    "site": site,
                    "installed": installed,
                    "latest": latest,
                    "code": code if isinstance(code, str) else None,
                    "error": str(
                        fetched.get("error")
                        or msg("downloads.message.could_not_load_changelog")
                    ),
                }
            raw_parsed = fetched.get("changelog")
            parsed = raw_parsed if isinstance(raw_parsed, ParsedChangelog) else None
            self._store_cached_changelog(cache_key, parsed)
        view: ChangelogView | None = (
            select_changelog(parsed, installed, latest)
            if isinstance(parsed, ParsedChangelog)
            else None
        )
        return {
            "success": True,
            "site": site,
            "installed": installed,
            "latest": latest,
            "changelog": view,
        }

    def get_links(
        self, game_id: int, site: str = "", *, picker: bool = True
    ) -> dict[str, object]:
        """Read the thread's builds and hold their links.

        `picker` is False for a background read (a queued job's relink): it
        neither fails when the picker closes nor makes the picker's read fail.
        """
        # Store-link sites (DLsite, Ryuugames) are found through the links,
        # and the tracked version decides the default site (an explicit
        # version policy can track another site than the legacy columns).
        try:
            game = effective_game(game_id)
        except sqlite3.Error:
            game = database.get_game(game_id)
        if not game:
            return {"success": False, "error": msg("common.message.game_not_found_3")}
        lc_id = lewdcorner.extract_thread_id(game.get("lc_url"))
        catalog = game_lookup.lc_thread_entries([lc_id]).get(lc_id, {}) if lc_id else {}
        lc_enabled = bool(lc_id) and lewdcorner.setting_enabled(
            database.get_setting("lc_enabled")
        )
        lc_plus = bool(lc_id) and database.lc_plus_effective()
        tier = str(catalog.get("tier") or "")
        offered = download_sites(
            game, lc_enabled=lc_enabled, lc_plus=lc_plus, catalog_tier=tier
        )
        ranking = rank_sites(game, offered, lc_plus=lc_plus, catalog_tier=tier)
        sites = ranking["sites"]
        selected: BuildSite | None
        if site:
            wanted = build_site(site)
            selected = next(
                (item["site"] for item in sites if item["site"] == wanted), None
            )
        else:
            selected = ranking["recommended"]
        review = next(
            (
                {"code": item["review"], "message": item["review_message"]}
                for item in sites
                if item["site"] == selected and item["review"]
            ),
            None,
        )
        decision: dict[str, object] = {
            "sites": sites,
            "ranking": {key: value for key, value in ranking.items() if key != "sites"},
            "review": review,
        }
        if selected is None:
            if any(item["site"] == "dlsite" for item in offered) and not any(
                item["site"] == "dlsite" for item in sites
            ):
                from core import dlsite_account

                return {
                    "success": False,
                    "error": dlsite_account.EXPIRED_MESSAGE,
                    "code": "dlsite_expired",
                    **decision,
                }
            error = (
                msg("downloads.picker.this_is_an_lc_plus")
                if site in ("", "lc")
                and tier.casefold() == "premium"
                and not lc_plus
                and uses_source(game, "lc")
                else msg("downloads.message.game_has_no_available_thread")
            )
            return {"success": False, "error": error, **decision}
        with self.lock:
            generation = self.generations.get(game_id, 0)
            fetch = self.fetches.get(game_id, 0) + 1
            self.fetches[game_id] = fetch
            if picker:
                self.picker_fetches[game_id] = fetch
        result = read_site_builds(game, selected)
        if not result["success"]:
            return {
                "success": False,
                "site": selected,
                **decision,
                "code": result["code"] or None,
                "error": result["error"]
                or msg("common.message.could_not_load_download_links"),
            }
        # The freshly read release replaces the stored observation used to open
        # the picker, whether it agrees with the requested target or not. A
        # page without a version replaces it only when that needs review.
        if selected != "dlsite":
            live = result["version"]
            older, code = review_of(
                selected, live, ranking["target_version"], ranking["target_site"]
            )
            if code or actionable_remote_version(live):
                message = review_message(
                    code, selected, live, ranking["target_version"]
                )
                decision["review"] = (
                    {"code": code, "message": message} if code else None
                )
                if (
                    review
                    and not code
                    and selected == ranking["recommended"]
                    and ranking["reason_code"] == "automatic"
                ):
                    # The reason said that no site has a verified match.
                    decision["ranking"] = {
                        **cast(dict[str, object], decision["ranking"]),
                        "reason_code": "tracked",
                        "reason": tracked_reason(selected, ranking["target_version"]),
                    }
                for option in sites:
                    if option["site"] == selected:
                        option.update(
                            version=live,
                            older=older,
                            review=code,
                            review_message=message,
                        )
        listing = next(
            (ref.external_id for ref in game_identities(game) if ref.site == selected),
            "",
        )
        from core.download_links import Build

        builds = cast(list[Build], result["builds"])
        archive_password = result["archive_password"]
        output: list[dict[str, object]] = []
        now = time.monotonic()
        new_links: dict[str, _Link] = {}
        copies: dict[tuple[str, ...], int] = {}
        for build in builds:
            mirrors: list[dict[str, object]] = []
            for mirror in build["mirrors"]:
                identifier = uuid.uuid4().hex
                base = (
                    selected,
                    build["label"],
                    build["section"],
                    build["platform"],
                    build["kind"],
                    mirror["host"],
                    mirror["part"],
                    mirror["label"],
                )
                copy = copies.get(base, 0)
                copies[base] = copy + 1
                key = _LinkKey(*base, copy)
                new_links[identifier] = _Link(
                    game_id,
                    key,
                    mirror["url"],
                    now,
                    result["version"],
                    fetch,
                    archive_password,
                    result["version_fallback"],
                    listing,
                    (
                        str(game.get("latest_version") or ""),
                        str(game.get("latest_site") or ""),
                    ),
                    build.get("part", ""),
                    build.get("part_current", False),
                )
                mirrors.append(
                    {
                        "link_id": identifier,
                        "host": mirror["host"],
                        "label": mirror["label"],
                        "part": mirror["part"],
                        "split": mirror["split"],
                        # A split part stays browser-only: wLib downloads
                        # one file per job. The UI reads only this flag.
                        "in_app": not mirror["split"]
                        and _in_app(mirror["host"], mirror["url"]),
                    }
                )
            output.append(
                {
                    # Only forum threads list several parts of one game.
                    "part": "",
                    "part_current": False,
                    **{k: v for k, v in build.items() if k != "mirrors"},
                    "mirrors": mirrors,
                }
            )
        with self.lock:
            if picker and self.generations.get(game_id, 0) != generation:
                return {
                    "success": False,
                    "error": msg("downloads.message.download_picker_closed"),
                }
            if picker and self.picker_fetches.get(game_id) != fetch:
                return {
                    "success": False,
                    "error": msg("downloads.message.picker_has_changed_download_sites"),
                }
            # Retain stale identities for refresh matching, but discard their URLs.
            # A read that finished after a newer one keeps the newer links.
            for link in self.links.values():
                if link.game_id == game_id and link.fetch < fetch:
                    link.url = ""
            self.links.update(new_links)
        identifiers = tuple(new_links)

        def expire() -> None:
            with self.lock:
                for identifier in identifiers:
                    item = self.links.get(identifier)
                    if item is not None:
                        item.url = ""

        timer = threading.Timer(LINK_SECONDS, expire)
        timer.daemon = True
        timer.start()
        changelog_view = self._picker_changelog(
            game_id, game, selected, listing, result
        )
        return {
            "success": True,
            "site": selected,
            **decision,
            "version": result["version"],
            "archive_password": archive_password,
            "builds": output,
            "changelog": changelog_view,
        }

    def clear(self, game_id: int) -> None:
        with self.lock:
            self.generations[game_id] = self.generations.get(game_id, 0) + 1
            _ = self.picker_fetches.pop(game_id, None)
            for link in self.links.values():
                if link.game_id == game_id:
                    link.url = ""
            self.links = {
                key: link for key, link in self.links.items() if link.game_id != game_id
            }

    def _find(self, game_id: int, link_id: str) -> _Link:
        with self.lock:
            link = self.links.get(link_id)
            if not link or link.game_id != game_id:
                raise DownloadError(msg("downloads.message.download_link_unavailable"))
            if link.url and time.monotonic() - link.created < LINK_SECONDS:
                return link
            key, version = link.key, link.version
            link.url = ""
        result = self.get_links(game_id, link.site)
        if not result.get("success"):
            raise DownloadError(
                str(
                    result.get("error")
                    or msg("downloads.message.could_not_reload_links")
                )
            )
        with self.lock:
            matches = self._matches(game_id, _full_match(key), version)
        if not matches:
            raise DownloadError(_gone(version))
        return matches[0]

    def _matches(
        self,
        game_id: int,
        same: Callable[[_LinkKey], bool],
        version: str,
        fresh: bool = False,
    ) -> list[_Link]:
        """Held links with a URL for this build, mirror and release (call with the lock held)."""
        now = time.monotonic()
        wanted = version.strip().casefold()
        return [
            candidate
            for candidate in self.links.values()
            if candidate.game_id == game_id
            and candidate.url
            and same(candidate.key)
            # A refreshed thread that now offers another release is not this download.
            and (
                not wanted
                or candidate.version.strip().casefold() == wanted
                # Saved before downloads read the thread's own version: such a
                # job stored "Unknown" where the thread now gives a fallback one.
                or (wanted == "unknown" and candidate.version_fallback)
            )
            and (not fresh or now - candidate.created < LINK_SECONDS)
        ]

    @staticmethod
    def _resolver(url: str, host: str) -> Resolve:
        from core.download_links import masked_download_site

        def resolve(
            progress: Callable[[str], None], cancel: threading.Event
        ) -> dict[str, object]:
            site = masked_download_site(url)
            if site == "f95":
                return scraper.resolve_download_link(url, host, progress, cancel)
            if site == "lc":
                try:
                    result = scraper.resolve_download_link(
                        url, host, progress, cancel, site=site
                    )
                except extension_bridge.BridgeUnavailable as exc:
                    if not extension_bridge.is_available(site="lc"):
                        raise DownloadError(
                            msg("common.message.open_browser_with_wlib_extension")
                        ) from exc
                    raise DownloadError(
                        msg("downloads.picker.turn_on_lewdcorner_downloads")
                    ) from exc
                except extension_bridge.BridgeFailed as exc:
                    if "time" in str(exc).lower():
                        raise DownloadError(
                            msg("downloads.picker.finish_the_lewdcorner_check")
                        ) from exc
                    raise
                if result.get("ok") is not True:
                    error = str(result.get("error") or "")
                    if "timed out" in error or (
                        error == "cancelled" and not cancel.is_set()
                    ):
                        raise DownloadError(
                            msg("downloads.picker.finish_the_lewdcorner_check")
                        )
                    if "LewdCorner downloads" in error:
                        raise DownloadError(error)
                return result
            return {"ok": True, "url": url, "host": host}

        return resolve

    def start(
        self,
        game_id: int,
        link_id: str,
        replaces: str | None = None,
        *,
        mod: bool = False,
        allow_network_once: bool = False,
    ) -> QueueJob:
        """Add the chosen mirror to the download queue; it resolves at once.

        `mod` makes a mod download (core/game_mods.py): it may run beside the
        game's own download and is added as a mod when it is ready.
        """
        from core.downloads.workers import HostContext
        from core.network_policy import provider_display_name
        from core.source_choices import site_enabled

        if self.queue is None:
            raise DownloadError(msg("downloads.message.downloads_not_ready_yet"))
        link = self._find(game_id, link_id)
        if not site_enabled(link.key.site):
            raise DownloadError(
                msg("add.lookup.site_off", site=provider_display_name(link.key.site))
            )
        if link.key.part:
            raise DownloadError(
                msg("downloads.message.split_archives_not_supported_yet")
            )
        url, host = link.url, link.key.host
        if not _in_app(host, url):
            raise DownloadError(_not_in_app_error(host))
        game = database.get_game(game_id) or {}
        if link.target is not None:
            current = effective_game(game_id)
            if (
                current is None
                or (
                    str(current.get("latest_version") or ""),
                    str(current.get("latest_site") or ""),
                )
                != link.target
            ):
                raise DownloadError(msg("downloads.message.tracked_version_changed"))
            if link.site == "lc":
                lc_id = lewdcorner.extract_thread_id(current.get("lc_url"))
                if lc_id and not database.lc_plus_effective():
                    tier = (
                        game_lookup.lc_thread_entries([lc_id])
                        .get(lc_id, {})
                        .get("tier")
                    )
                    if str(tier).casefold() == "premium":
                        raise DownloadError(
                            msg("downloads.message.thread_requires_lc_plus")
                        )
            if link.site != "dlsite" and link.listing:
                if not uses_source(current, link.site) or not any(
                    ref.site == link.site and ref.external_id == link.listing
                    for ref in game_identities(current)
                ):
                    raise DownloadError(
                        msg("downloads.message.download_source_changed")
                    )
        source = _link_source(link)
        resolve = self._resolver(url, host)
        if host == "dlsite":
            work = _dlsite_work(url)
            if work is None:
                raise DownloadError(dlsite_host.NOT_OFFERED_MESSAGE)
            _ = check_dlsite_access(game_id, *work)
            source["workno"], source["site_id"] = work
            resolve = _dlsite_resolver(*work)
        if mod:
            source["purpose"] = MOD_PURPOSE
        from core.download_links import masked_download_site

        if masked_download_site(url) == "f95":
            source["f95_handoff"] = True
        return self.queue.add(
            "host",
            game_id,
            str(game.get("title") or ""),
            link.version,
            source,
            HostContext(resolve),
            replaces=replaces,
            allow_network_once=allow_network_once,
        )

    def relink(self, job: QueueJob, user_action: bool = False) -> Resolve:
        """A resolve for a saved job: the held link when it is fresh, else the thread read again.

        Raises DownloadError when the thread cannot be read or no longer offers the mirror.
        A DLsite purchase reads its file links again (no thread, no browser).
        """
        from core.network_policy import provider_display_name
        from core.source_choices import site_enabled

        site = build_site(job.source.get("site")) or (
            "dlsite" if job.source.get("host") == "dlsite" else "f95"
        )
        if not site_enabled(site):
            raise DownloadError(
                msg("add.lookup.site_off", site=provider_display_name(site))
            )
        if job.source.get("host") == "dlsite":
            workno = str(job.source.get("workno") or "")
            site_id = str(job.source.get("site_id") or "")
            if not dlsite_host.valid_work(workno, site_id):
                raise DownloadError(dlsite_host.NOT_OFFERED_MESSAGE)
            return _dlsite_resolver(workno, site_id)
        if (
            not user_action
            and job.source.get("site") != "lc"
            and (
                job.source.get("f95_handoff") is True
                or job.source.get("host") == "buzzheavier"
            )
        ):
            raise DownloadError(failures.MSG_NEEDS_BROWSER)
        from core.download_links import masked_download_site

        chosen = self._find_saved_mirror(job)
        if masked_download_site(chosen.url) == "f95":
            if not user_action:
                raise DownloadError(failures.MSG_NEEDS_BROWSER)
            job.source["f95_handoff"] = True
        if chosen.password:
            job.source["archive_password"] = chosen.password
        else:
            _ = job.source.pop("archive_password", None)
        return self._resolver(chosen.url, chosen.key.host)

    def _find_saved_mirror(self, job: QueueJob, *, refresh: bool = False) -> _Link:
        source = job.source
        # A job saved by any wLib names "f95" or "lc"; anything else is F95.
        site: BuildSite = build_site(source.get("site")) or "f95"
        fields: dict[str, str] = {
            "site": site,
            **{
                name: str(source.get(name) or "")
                for name in ("label", "section", "platform", "host", "part")
            },
        }
        saved_copy = source.get("copy")
        copy = (
            saved_copy
            if isinstance(saved_copy, int)
            and not isinstance(saved_copy, bool)
            and "mirror" in source
            else None
        )
        same: Callable[[_LinkKey], bool]
        if copy is not None and "kind" in source:
            same = _full_match(
                _LinkKey(
                    site,
                    fields["label"],
                    fields["section"],
                    fields["platform"],
                    str(source.get("kind") or ""),
                    fields["host"],
                    fields["part"],
                    str(source.get("mirror") or ""),
                    copy,
                )
            )
        else:
            # Older job identities omit the build kind, and may omit the mirror.
            if "mirror" in source:
                fields["mirror"] = str(source.get("mirror") or "")
            same = lambda key: all(  # noqa: E731
                getattr(key, name) == value for name, value in fields.items()
            )
        with self.lock:
            links = (
                []
                if refresh
                else self._matches(job.game_id, same, job.version, fresh=True)
            )
        if not links:
            result = self.get_links(job.game_id, site, picker=False)
            if not result.get("success"):
                raise DownloadError(
                    str(
                        result.get("error")
                        or msg("downloads.message.could_not_reload_links")
                    )
                )
            with self.lock:
                links = self._matches(job.game_id, same, job.version)
        if not links:
            # A newer parser can give the same build another kind or section.
            # Match without them, but never let an old build stand in for a
            # current one, and never guess between two candidates.
            saved_kind = str(source.get("kind") or "")
            loose = {
                name: fields[name]
                for name in ("site", "label", "platform", "host", "part")
            }
            if "mirror" in source:
                loose["mirror"] = str(source.get("mirror") or "")

            def similar(key: _LinkKey) -> bool:
                return (key.kind != "old" or saved_kind == "old") and all(
                    getattr(key, name) == value for name, value in loose.items()
                )

            with self.lock:
                links = self._matches(job.game_id, similar, job.version)
            if len({link.key for link in links}) > 1:
                # The same row below another heading is another part's build.
                links = [
                    link
                    for link in links
                    if link.key.section == fields["section"]
                    and (copy is None or link.key.copy == copy)
                ] or links
            if len({link.key for link in links}) > 1:
                raise DownloadError(
                    msg("downloads.message.mirror_no_longer_available_3")
                )
        if not links:
            raise DownloadError(_gone(job.version))
        if len({link.key for link in links}) > 1:
            if (
                copy is None
                or "kind" in source
                or len({link.key.kind for link in links}) > 1
            ):
                raise DownloadError(
                    msg("downloads.message.mirror_no_longer_available_3")
                )
            # Within a single kind, legacy copy numbers use the same order.
            links = [link for link in links if link.key.copy == copy]
            if not links:
                raise DownloadError(_gone(job.version))
        return links[0]

    def reopen_browser(
        self, job: QueueJob, open_url: Callable[..., Mapping[str, object]]
    ) -> tuple[dict[str, object], str]:
        from core.network_policy import provider_display_name
        from core.source_choices import site_enabled

        site = build_site(job.source.get("site")) or "f95"
        if not site_enabled(site):
            raise DownloadError(
                msg("add.lookup.site_off", site=provider_display_name(site))
            )
        chosen = self._find_saved_mirror(job, refresh=True)
        if not site_enabled(chosen.key.site):
            raise DownloadError(
                msg("add.lookup.site_off", site=provider_display_name(chosen.key.site))
            )
        response, open_id = self._open_browser_url(chosen.url, open_url)
        if response.get("success"):
            self._track_browser_row(job, open_id)
        return response, chosen.password

    def browser_link(self, game_id: int, link_id: str) -> str:
        return self._find(game_id, link_id).url

    @staticmethod
    def _open_browser_url(
        url: str, open_url: Callable[..., Mapping[str, object]]
    ) -> tuple[dict[str, object], str | None]:
        open_id = extension_bridge.open_download(url)
        if open_id:
            return {"success": True}, open_id
        return dict(open_url(url, kind="download")), None

    def _track_browser_window(self, key: str | int, open_id: str | None) -> None:
        with self.lock:
            previous = self._browser_windows.pop(key, None)
            if open_id is not None:
                self._browser_windows[key] = open_id
        if previous is not None:
            extension_bridge.close_download(previous)

    def _track_browser_row(self, job: QueueJob, open_id: str | None) -> None:
        self._track_browser_window(job.id, open_id)
        if self.queue is not None:
            # Detection or removal can finish while the browser is opening.
            current = self.queue.get(job.id)
            if current is None or current.state == READY:
                self.close_browser_window(job.id)

    def close_browser_window(self, key: str | int) -> None:
        self._track_browser_window(key, None)

    def open_browser(
        self,
        game_id: int,
        link_id: str,
        open_url: Callable[..., Mapping[str, object]],
        replaces: str | None = None,
        *,
        mod: bool = False,
    ) -> tuple[dict[str, object], QueueJob | None]:
        """Open the mirror; an uninstalled game, or any game's mod, also gets a browser row."""
        from core.network_policy import provider_display_name
        from core.source_choices import site_enabled

        link = self._find(game_id, link_id)
        if not site_enabled(link.key.site):
            raise DownloadError(
                msg("add.lookup.site_off", site=provider_display_name(link.key.site))
            )
        response, open_id = self._open_browser_url(link.url, open_url)
        if not response.get("success"):
            return response, None
        game = database.get_game(game_id)
        if game is None or (not mod and database.is_game_installed(game)):
            if game is not None:
                self._track_browser_window(game_id, open_id)
            return response, None
        if self.queue is None:
            raise DownloadError(msg("downloads.message.downloads_not_ready_yet"))
        source = _link_source(link)
        if mod:
            source["purpose"] = MOD_PURPOSE
        if database.get_setting("download_detection_enabled") == "false":
            source["detection_disabled"] = True
        job = self.queue.add(
            BROWSER_KIND,
            game_id,
            str(game.get("title") or ""),
            link.version,
            source,
            replaces=replaces,
        )
        self._track_browser_row(job, open_id)
        return response, job


def _dlsite_work(url: str) -> tuple[str, str] | None:
    """(workno, site_id) of a DLsite download page URL."""
    match = re.match(
        r"^https://www\.dlsite\.com/([a-z0-9_-]+)/download/=/product_id/([A-Z]{2}\d+)\.html$",
        url,
    )
    if match is None or not dlsite_host.valid_work(match.group(2), match.group(1)):
        return None
    return match.group(2), match.group(1)


PURCHASE_CHANGED_MESSAGE = msg("downloads.message.dlsite_purchase_no_longer_available")


def check_dlsite_access(game_id: int, workno: str, site_id: str) -> list[str]:
    """Check the exact purchase right before it is queued; returns its file URLs.

    The session must still be signed in, the purchase cache must still list
    this work for this game, and DLsite must still offer its files. Any
    failure raises DownloadError with a plain next step; wLib never switches
    to another edition or site by itself.
    """
    from core import dlsite_account
    from core.sources.registry import dlsite_purchase_match

    state = dlsite_account.session_state()
    if not state:
        raise DownloadError(dlsite_account.NOT_CONNECTED_MESSAGE)
    if state == dlsite_account.EXPIRED:
        raise DownloadError(dlsite_account.EXPIRED_MESSAGE)
    try:
        game = effective_game(game_id)
    except sqlite3.Error:
        game = None
    match = dlsite_purchase_match(game) if game is not None else None
    if match is None or str(match[0].get("workno") or "").upper() != workno:
        raise DownloadError(PURCHASE_CHANGED_MESSAGE)
    if (str(match[0].get("site_id") or "maniax")) != site_id:
        raise DownloadError(PURCHASE_CHANGED_MESSAGE)
    parts = dlsite_host.part_urls(site_id, workno)
    if not parts:
        raise DownloadError(dlsite_host.NOT_OFFERED_MESSAGE)
    return parts


def _dlsite_resolver(workno: str, site_id: str) -> Resolve:
    """Read the purchase's file links when the job starts (design D4)."""

    def resolve(
        progress: Callable[[str], None], cancel: threading.Event
    ) -> dict[str, object]:
        _ = (progress, cancel)
        parts = dlsite_host.part_urls(site_id, workno)
        return {"ok": True, "url": parts[0], "parts": parts, "workno": workno}

    return resolve


def _link_source(link: _Link) -> dict[str, object]:
    source: dict[str, object] = dict(zip(KEY_FIELDS, link.key, strict=True))
    if link.password:
        source["archive_password"] = link.password
    if link.game_part:
        source[GAME_PART_KEY] = link.game_part
        source[GAME_PART_CURRENT_KEY] = link.game_part_current
    return source


def _full_match(key: _LinkKey) -> Callable[[_LinkKey], bool]:
    return lambda candidate: candidate == key


def _gone(version: str) -> str:
    if version.strip():
        return msg(
            "downloads.message.mirror_no_longer_available_2", version=version.strip()
        )
    return msg("downloads.message.mirror_no_longer_available")

# SPDX-License-Identifier: GPL-3.0-or-later
"""One ranking of a game's download sites (configure-game-download-sources).

The build picker and Download selected both use `rank_download_sites()`, so
they choose the same site for the same reason. The order of work:

1. The requested version comes from effective tracking (`latest_version` and
   `latest_site` of `core.sources.tracking.effective_game`), never from the
   download preference.
2. Only offered sites take part: a provider that is turned off, has no
   thread or link, needs LC Plus, or has no matching DLsite purchase on this
   device is not offered (`download_sites()`), and its reason is kept.
3. Each offered site is compared with the requested version by evidence
   (its own reported version), not by provider ID. A site with another,
   unknown or incomparable version, or a related (not exact) DLsite purchase,
   needs review.
4. The game's order, else the global order, puts sites first; unranked sites
   follow the automatic rule (the newest version's site). An enabled
   purchase preference moves an exact DLsite purchase to the front only when
   it needs no review. A site that needs review follows every site that
   does not.

Platform, archive kind, mirror and RPDL choices stay inside the chosen site.
Nothing here reads builds or sends a request.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TypedDict

from core.download_policy import EffectiveDownloadPolicy
from core.sources.base import THREAD_COLUMNS, BuildSite
from core.versions import actionable_remote_version, compare_versions

SITE_NAMES: dict[str, str] = {
    "f95": "F95Zone",
    "lc": "LewdCorner",
    "dlsite": "DLsite",
    "ryuugames": "Ryuugames",
}

# Review codes: a download from the site is not a verified match of the
# requested version, so it needs an explicit choice.
OLDER_VERSION = "older_version"
DIFFERENT_VERSION = "different_version"
UNKNOWN_VERSION = "unknown_version"
INCOMPARABLE = "incomparable"
EDITION_UNCERTAIN = "edition_uncertain"


class RankedSite(TypedDict):
    """One site of the picker's switch, with its review state."""

    site: BuildSite
    version: str
    older: bool
    # "" when the site matches the requested version (or none is requested).
    review: str
    review_message: str
    # DLsite only: "exact" (the game's own listing) or "related".
    purchase: str


class Ranking(TypedDict):
    sites: list[RankedSite]
    recommended: BuildSite | None
    # purchase, game_order, global_order, tracked or automatic.
    reason_code: str
    reason: str
    # Why the preferred site is not the one chosen; "" when it is.
    fallback: str
    target_version: str
    target_site: str
    order: list[str]
    order_from: str
    prefer_purchases: bool
    purchases_from: str


def _name(site: str) -> str:
    return SITE_NAMES.get(site, site)


def tracked_reason(site: str, target: str) -> str:
    return f"{_name(site)} has the tracked version {target}."


def target_of(
    game: Mapping[str, object], versions: Mapping[str, str]
) -> tuple[str, str]:
    """(requested version, its site) from effective tracking.

    Without a stored `latest_version`, the version of the tracked site.
    """
    site = str(game.get("latest_site") or "")
    version = str(game.get("latest_version") or "").strip()
    if not version:
        version = versions.get("f95" if site == "both" else site, "").strip()
    if not actionable_remote_version(version):
        version = ""
    return version, site


def review_of(
    site: str, version: str, target: str, target_site: str
) -> tuple[bool, str]:
    """(older, review code) of one offered site against the requested version."""
    if not target:
        # Nothing specific is requested (a first download without a tracked
        # version): any offered build is the requested one.
        return False, ""
    if site == "dlsite":
        # A purchase never reports a version.
        return False, UNKNOWN_VERSION
    if not actionable_remote_version(version):
        return False, UNKNOWN_VERSION
    if site != target_site and "ryuugames" in (site, target_site):
        # Ryuugames numbers its own releases (translations).
        return False, INCOMPARABLE
    order = compare_versions(version, target)
    if order == 0:
        return False, ""
    if order is None:
        return False, INCOMPARABLE
    if order < 0:
        return site in THREAD_COLUMNS, OLDER_VERSION
    return False, DIFFERENT_VERSION


def review_message(code: str, site: str, version: str, target: str) -> str:
    name = _name(site)
    if code == OLDER_VERSION:
        return f"{name} has {version}, older than the tracked version {target}."
    if code == DIFFERENT_VERSION:
        return f"{name} has {version}, not the tracked version {target}."
    if code == UNKNOWN_VERSION:
        if site == "dlsite":
            return (
                "Your DLsite purchase gives no version, so it may not be the "
                f"tracked version {target}."
            )
        return (
            f"{name} gives no version, so it may not be the tracked version {target}."
        )
    if code == INCOMPARABLE:
        return (
            f"{name} has {version}, which wLib cannot compare with the tracked "
            f"version {target}."
        )
    if code == EDITION_UNCERTAIN:
        return (
            "This DLsite purchase is a related listing, not this game's own "
            "DLsite link. It can be another edition or language."
        )
    return ""


def automatic_site(
    game: Mapping[str, object], offered: Sequence[str], primary: str
) -> BuildSite | None:
    """The automatic opening site (design D5).

    The latest version's site; F95 when both threads have it or its site is
    not known; else the primary source's site; else the first offered site.
    """
    latest = str(game.get("latest_site") or "")
    if latest in offered:
        return latest
    if latest in ("", "both") and "f95" in offered:
        return "f95"
    if primary in offered:
        return primary
    return offered[0] if offered else None


def rank_download_sites(
    game: Mapping[str, object],
    options: Sequence[Mapping[str, object]],
    policy: EffectiveDownloadPolicy,
    *,
    primary: str = "",
    purchase: str = "",
    unavailable: Mapping[str, str] | None = None,
) -> Ranking:
    """Rank the offered sites (see the module docstring).

    `options` are `download_sites()` results in switch order. `purchase` is
    "exact" or "related" when DLsite is offered. `unavailable` maps a site
    that is not offered to the reason, for the fallback line.
    """
    why_not = unavailable or {}
    versions = {
        str(item.get("site")): str(item.get("version") or "") for item in options
    }
    target, target_site = target_of(game, versions)
    sites: list[RankedSite] = []
    for item in options:
        site = str(item.get("site"))
        version = str(item.get("version") or "")
        older, code = review_of(site, version, target, target_site)
        if site == "dlsite" and purchase == "related":
            code = EDITION_UNCERTAIN
        sites.append(
            {
                "site": site,
                "version": version,
                "older": older,
                "review": code,
                "review_message": review_message(code, site, version, target),
                "purchase": purchase if site == "dlsite" else "",
            }
        )
    offered = [item["site"] for item in sites]
    by_site = {item["site"]: item for item in sites}
    automatic = automatic_site(game, offered, primary)
    automatic_order = ([automatic] if automatic else []) + [
        site for site in offered if site != automatic
    ]
    ordered = [site for site in policy.order if site in by_site]
    order = ordered + [site for site in automatic_order if site not in ordered]
    promoted = (
        policy.prefer_purchases
        and "dlsite" in by_site
        and by_site["dlsite"]["purchase"] == "exact"
        and not by_site["dlsite"]["review"]
    )
    if promoted:
        order = ["dlsite"] + [site for site in order if site != "dlsite"]
    # A site that needs review never comes before a verified match.
    order = [site for site in order if not by_site[site]["review"]] + [
        site for site in order if by_site[site]["review"]
    ]
    ranked = [by_site[site] for site in order]
    recommended = ranked[0]["site"] if ranked else None

    reason_code = ""
    reason = ""
    if recommended is not None:
        name = _name(recommended)
        if promoted and recommended == "dlsite":
            reason_code = "purchase"
            reason = "Your verified DLsite purchase comes first."
        elif recommended in ordered:
            scope = " for this game" if policy.order_from == "game" else ""
            reason_code = (
                "game_order" if policy.order_from == "game" else "global_order"
            )
            reason = (
                f"{name} is the first available site in your download order{scope}."
            )
        elif not target:
            reason_code = "automatic"
            reason = f"{name} opens first by default."
        elif not by_site[recommended]["review"]:
            reason_code = "tracked"
            reason = tracked_reason(recommended, target)
        else:
            reason_code = "automatic"
            reason = f"{name} is the only site with downloads for this game."
            if len(ranked) > 1:
                reason = f"No site has a verified match; {name} opens first."

    fallback = _fallback(
        policy,
        recommended,
        by_site,
        why_not,
        target=target,
        target_site=target_site,
    )
    return {
        "sites": [by_site[site] for site in offered],
        "recommended": recommended,
        "reason_code": reason_code,
        "reason": reason,
        "fallback": fallback,
        "target_version": target,
        "target_site": target_site,
        "order": list(policy.order),
        "order_from": policy.order_from,
        "prefer_purchases": policy.prefer_purchases,
        "purchases_from": policy.purchases_from,
    }


def _fallback(
    policy: EffectiveDownloadPolicy,
    chosen: str | None,
    by_site: Mapping[str, RankedSite],
    why_not: Mapping[str, str],
    *,
    target: str,
    target_site: str,
) -> str:
    """Why the site the user prefers (or the tracked site) is not the chosen one."""
    notes: list[str] = []
    if policy.prefer_purchases and chosen != "dlsite":
        if "dlsite" in by_site:
            item = by_site["dlsite"]
            if item["review"]:
                notes.append(
                    f"Your DLsite purchase is not chosen: {item['review_message']}"
                )
        elif why_not.get("dlsite"):
            notes.append(
                f"No verified DLsite purchase can be used: {why_not['dlsite']}."
            )
    first = policy.order[0] if policy.order else ""
    if first and first != chosen and not (first == "dlsite" and notes):
        name = _name(first)
        if first in by_site:
            message = by_site[first]["review_message"]
            if message:
                notes.append(
                    f"{name} is first in your download order, but {_lower(message)}"
                )
        elif why_not.get(first):
            notes.append(
                f"{name} is first in your download order, but {why_not[first]}."
            )
    if (
        not policy.order
        and target
        and target_site in SITE_NAMES
        and target_site != chosen
        and target_site not in by_site
        and why_not.get(target_site)
    ):
        notes.append(
            f"{_name(target_site)} has the tracked version, but {why_not[target_site]}."
        )
    return " ".join(notes)


def _lower(message: str) -> str:
    """A sentence as a clause: "Your DLsite…" → "your DLsite…" (names stay)."""
    if message.startswith(("Your ", "This ")):
        return message[0].lower() + message[1:]
    return message

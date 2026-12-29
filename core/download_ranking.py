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
from core.messages import msg, msg_join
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

# Why a site that the game could use is not offered.
SITE_OFF = "off"
NO_THREAD = "no_thread"
LC_PLUS = "lc_plus"
NO_LINK = "no_link"
PURCHASE_EXPIRED = "purchase_expired"
PURCHASE_SIGNED_OUT = "purchase_signed_out"
PURCHASE_MISSING = "purchase_missing"

# The end of the names of the texts in `downloads.ranking`. `first_but_` and
# `tracked_but_` go before them, and before the reasons above.
_REVIEW_TEXTS: dict[str, str] = {
    OLDER_VERSION: "older",
    DIFFERENT_VERSION: "different",
    UNKNOWN_VERSION: "no_version",
    INCOMPARABLE: "incomparable",
    EDITION_UNCERTAIN: "related_purchase",
}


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
    return msg("downloads.ranking.has_tracked", name=_name(site), target=target)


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


def _review_text(code: str, site: str) -> str:
    """The text of a review code, as `en.json` names it; "" for none."""
    if code == UNKNOWN_VERSION and site == "dlsite":
        return "purchase_no_version"
    return _REVIEW_TEXTS.get(code, "")


def review_message(code: str, site: str, version: str, target: str) -> str:
    text = _review_text(code, site)
    if not text:
        return ""
    return msg(
        f"downloads.ranking.{text}", name=_name(site), version=version, target=target
    )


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
    that is not offered to the reason (`SITE_OFF` and the others), for the
    fallback line.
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
            reason = msg("downloads.ranking.purchase_first")
        elif recommended in ordered:
            if policy.order_from == "game":
                reason_code = "game_order"
                reason = msg("downloads.ranking.first_in_game_order", name=name)
            else:
                reason_code = "global_order"
                reason = msg("downloads.ranking.first_in_order", name=name)
        elif not target:
            reason_code = "automatic"
            reason = msg("downloads.ranking.opens_first", name=name)
        elif not by_site[recommended]["review"]:
            reason_code = "tracked"
            reason = tracked_reason(recommended, target)
        else:
            reason_code = "automatic"
            reason = msg("downloads.ranking.only_site", name=name)
            if len(ranked) > 1:
                reason = msg("downloads.ranking.no_match", name=name)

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
                    msg(
                        "downloads.ranking.purchase_not_chosen",
                        reason=item["review_message"],
                    )
                )
        elif why_not.get("dlsite") == SITE_OFF:
            notes.append(msg("downloads.ranking.purchase_off"))
        elif why_not.get("dlsite"):
            notes.append(msg(f"downloads.ranking.{why_not['dlsite']}"))
    first = policy.order[0] if policy.order else ""
    if first and first != chosen and not (first == "dlsite" and notes):
        if first in by_site:
            item = by_site[first]
            text = _review_text(item["review"], first)
            version = item["version"]
        else:
            text, version = why_not.get(first, ""), ""
        if text:
            notes.append(
                msg(
                    f"downloads.ranking.first_but_{text}",
                    name=_name(first),
                    version=version,
                    target=target,
                )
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
            msg(
                f"downloads.ranking.tracked_but_{why_not[target_site]}",
                name=_name(target_site),
            )
        )
    return msg_join(notes)

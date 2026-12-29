# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared catalog identity selection for previews, imports and library writes."""

from __future__ import annotations

import sqlite3
from collections.abc import Collection, Mapping
from collections.abc import Set as AbstractSet
from contextlib import closing
from typing import Literal, cast

from core import catalog_discover, database, game_lookup, game_match, lewdcorner
from core.messages import msg
from core.source_choices import sites_off
from core.sources.base import THREAD_COLUMNS, SourceRef
from core.sources.identity import source_in_use, thread_identity

# Store link kinds that a Discover add copies into the library.
_LINK_KINDS = ("dlsite", "vndb", "steam", "ryuugames", "fanza", "itch", "animesharing")
_NO_KEYS: frozenset[str] = frozenset()
SITE_DISPLAY_ORDER = (*catalog_discover.SITE_ORDER, "fanza")


def discover_card_links(
    card: Mapping[str, object],
    *,
    drop_claimed_lc: bool = True,
    lc_requires_enabled: bool = False,
) -> tuple[str, str, list[dict[str, str]]]:
    """Thread URLs and store links for a Discover card, with LC rules applied."""
    from core.store_links import link_from_id

    f95_id = str(card["f95_id"]) if card.get("f95_id") is not None else ""
    lc_id = str(card["lc_id"]) if card.get("lc_id") is not None else ""
    f95_url = f"https://f95zone.to/threads/{f95_id}/" if f95_id else ""
    lc_url = f"https://lewdcorner.com/threads/{lc_id}/" if lc_id else ""
    if lc_url and (f95_url or lc_requires_enabled):
        # The library's rules for LC threads: "Use LewdCorner" on, LC Plus
        # for a Premium thread, and (on Discover add) not yet claimed.
        premium = str(card.get("lc_tier") or "").casefold() == "premium"
        if (
            not lewdcorner.setting_enabled(database.get_setting("lc_enabled"))
            or (premium and not database.lc_plus_effective())
            or (
                drop_claimed_lc
                and bool(f95_url)
                and bool(database.find_game_by_lc_url(lc_url))
            )
        ):
            lc_url = ""
    links: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in cast(list[dict[str, str]], card.get("entry_ids") or []):
        if item["kind"] in _LINK_KINDS and (
            link := link_from_id(item["kind"], item["value"])
        ):
            identity = (link["source"], link["id"])
            if identity not in seen:
                seen.add(identity)
                links.append(cast(dict[str, str], cast(object, link)))
    return f95_url, lc_url, links


def match_card_from_conn(
    conn: sqlite3.Connection, key: str
) -> dict[str, object] | None:
    row = cast(
        tuple[str, str, str, int | None, int | None, str, str, str, str] | None,
        conn.execute(
            "SELECT key, title, version, f95_id, lc_id, lc_tier, developer, engine, version_site "
            + "FROM games WHERE key = ?",
            (key,),
        ).fetchone(),
    )
    if row is None:
        return None
    ids = cast(
        list[tuple[str, str]],
        conn.execute(
            "SELECT kind, value FROM entry_ids WHERE key = ? ORDER BY kind, value",
            (key,),
        ).fetchall(),
    )
    return {
        "key": row[0],
        "title": row[1],
        "version": row[2],
        "f95_id": row[3],
        "lc_id": row[4],
        "lc_tier": row[5],
        "developer": row[6],
        "engine": row[7],
        "version_site": row[8],
        "entry_ids": [{"kind": kind, "value": value} for kind, value in ids],
    }


def match_identities(
    f95_url: str, lc_url: str, links: list[dict[str, str]]
) -> list[dict[str, str]]:
    """Eligible identities of a match, `{key, site, id, url}`, in site order."""
    found: list[dict[str, str]] = []
    for site, url in (("f95", f95_url), ("lc", lc_url)):
        ref = thread_identity(site, url) if url else None
        if ref is not None:
            found.append(
                {
                    "key": f"{site}:{ref.external_id}",
                    "site": site,
                    "id": ref.external_id,
                    "url": url,
                }
            )
    for link in links:
        found.append(
            {
                "key": f"{link['source']}:{link['id']}",
                "site": link["source"],
                "id": link["id"],
                "url": link["url"],
            }
        )
    order = {site: index for index, site in enumerate(SITE_DISPLAY_ORDER)}
    return sorted(
        found, key=lambda item: (order.get(item["site"], len(order)), item["id"])
    )


def eligible_identities(
    game: Mapping[str, object], identities: list[dict[str, str]], off: Collection[str]
) -> list[dict[str, str]]:
    """Apply current game and site choices to both preview and approval."""
    ignored = database.normalize_ignored_sources(game.get("ignored_sources"))
    return [
        item
        for item in identities
        if item["key"] not in ignored
        and source_in_use(
            game,
            SourceRef(item["site"], item["id"], item["url"], origin="group"),
            off=off,
        )
        and not (
            item["site"] == "lc" and item["id"] == str(game.get("lc_dismissed") or "")
        )
    ]


def source_versions(
    card: Mapping[str, object], identities: list[dict[str, str]]
) -> dict[str, str]:
    """The display version belongs to just one site. Preserve its priority."""
    site = str(card.get("version_site") or "")
    choices = [
        (item["site"], item["id"])
        for item in identities
        if item["site"] in ("f95", "lc", "ryuugames")
    ]
    versions = (
        {site: str(card.get("version") or "").strip()}
        if any(kind == site for kind, _ in choices)
        else {}
    )
    others = [pair for pair in choices if pair[0] != site]
    for (kind, _), version in game_lookup.catalog_source_versions(others).items():
        versions[kind] = version
    return versions


def find_match_conflict(
    f95_url: str,
    lc_url: str,
    links: list[dict[str, str]],
    *,
    exclude_id: int | None = None,
) -> dict[str, object] | None:
    if f95_url:
        if owner := database.find_game_by_f95_url(f95_url, exclude_id=exclude_id):
            return {"id": owner["id"], "title": str(owner.get("title") or "")}
    if lc_url:
        if owner := database.find_game_by_lc_url(lc_url, exclude_id=exclude_id):
            return {"id": owner["id"], "title": str(owner.get("title") or "")}
    if links:
        for owner_id in database.find_games_by_links(
            links, f95_url=f95_url, lc_url=lc_url
        ):
            if exclude_id is not None and owner_id == exclude_id:
                continue
            if owner := database.get_game(owner_id):
                return {"id": owner["id"], "title": str(owner.get("title") or "")}
    return None


def validate_add_match(
    index: catalog_discover.DiscoverIndex,
    enabled: bool,
    proposal: object,
    submitted: set[str],
) -> dict[str, object] | None:
    """Recheck a file or folder match before add_game can attach or merge it."""
    stale: dict[str, object] = {
        "success": False,
        "error_code": "stale_match",
        "error": msg("add.match.catalog_match_changed"),
    }
    if not enabled or not index.ready() or not isinstance(proposal, dict):
        return stale
    data = cast(dict[str, object], proposal)
    key, raw = data.get("key"), data.get("selected")
    if (
        not isinstance(key, str)
        or not key
        or len(key) > 200
        or not isinstance(raw, list)
    ):
        return stale
    selected = cast(list[object], raw)
    if not selected or not all(
        isinstance(item, str) and item in submitted for item in selected
    ):
        return stale
    try:
        with closing(game_match.open_index(index.path)) as conn:
            card = match_card_from_conn(conn, key)
        if card is None:
            return stale
        fields = discover_card_links(
            card, drop_claimed_lc=False, lc_requires_enabled=True
        )
        off = sites_off()
        eligible = {
            item["key"] for item in match_identities(*fields) if item["site"] not in off
        }
        if not set(cast(list[str], raw)) <= eligible:
            return stale
        if conflict := find_match_conflict(*fields):
            return {
                "success": False,
                "error_code": "conflict",
                "error": msg(
                    "add.form.already_in_your_library_hint", title=conflict["title"]
                ),
                "conflict": conflict,
            }
    except (sqlite3.Error, OSError):
        return stale
    return None


def default_identity(
    identities: list[dict[str, str]],
    supplied: tuple[str, str] | None,
    *,
    own_sites: Collection[str] = (),
    prefer_sites: Collection[str] = (),
) -> str:
    """The one identity a preview selects by default ("" for none).

    A site to replace comes first, then the identity that found the match,
    then the first in site order. A site the game already has is never
    the default, because a match fills only empty sites.
    """
    open_ids = [item for item in identities if item["site"] not in own_sites]
    for item in identities:
        if item["site"] in prefer_sites:
            return item["key"]
    if supplied is not None:
        site, value = supplied
        for item in open_ids:
            if item["site"] == site and item["id"].casefold() == value.casefold():
                return item["key"]
    return open_ids[0]["key"] if open_ids else ""


def candidate_sites(
    f95_url: str, lc_url: str, links: list[dict[str, str]]
) -> list[str]:
    present: set[str] = set()
    if f95_url:
        present.add("f95")
    if lc_url:
        present.add("lc")
    for link in links:
        source = str(link.get("source") or "")
        if source:
            present.add(source)
    return [site for site in SITE_DISPLAY_ORDER if site in present]


def build_match_candidate(
    conn: sqlite3.Connection,
    scored: game_match.ScoredCandidate,
    *,
    exclude_id: int | None = None,
    own_sites: Collection[str] = (),
    prefer_sites: Collection[str] = (),
    game: Mapping[str, object] | None = None,
    off: Collection[str] = (),
) -> dict[str, object] | None:
    card = match_card_from_conn(conn, scored.key)
    if card is None:
        return None
    f95_url, lc_url, links = discover_card_links(
        card, drop_claimed_lc=False, lc_requires_enabled=True
    )
    if not f95_url and not lc_url and not links:
        return None
    conflict = find_match_conflict(f95_url, lc_url, links, exclude_id=exclude_id)
    identities = match_identities(f95_url, lc_url, links)
    if game is not None:
        identities = eligible_identities(game, identities, off)
        if not identities:
            return None
    if scored.supplied is not None:
        evidence = "id" if scored.dlsite else "group"
    else:
        evidence = "name" if scored.exact else "similar_name"
    return {
        "key": scored.key,
        "title": str(card["title"]),
        "version": str(card.get("version") or ""),
        "source_versions": source_versions(card, identities)
        if exclude_id is not None
        else {},
        "developer": str(card.get("developer") or ""),
        "engine": str(card.get("engine") or ""),
        "sites": candidate_sites(f95_url, lc_url, links),
        "score": round(scored.score, 4),
        "f95_url": f95_url,
        "lc_url": lc_url,
        "links": links,
        "identities": identities,
        "selected": default_identity(
            identities,
            scored.supplied,
            own_sites=own_sites,
            prefer_sites=prefer_sites,
        ),
        "evidence": evidence,
        "conflict": conflict,
    }


def build_match_result(
    conn: sqlite3.Connection,
    decision: game_match.Decision,
    version: str,
    *,
    exclude_id: int | None = None,
    folder: str | None = None,
    mode: Literal["add", "replace"] | None = None,
    removed_sites: list[str] | None = None,
    own_sites: Collection[str] = (),
    rejected: AbstractSet[str] = _NO_KEYS,
    game: Mapping[str, object] | None = None,
    off: Collection[str] = (),
) -> dict[str, object]:
    """`rejected` holds casefolded `kind:id` keys the user rejected for the
    game: a group sharing one is left out. The decision itself is kept, so
    a rejected rival never turns a tie into a sure match."""
    # A Replace row selects the thread it replaces.
    prefer_sites: Collection[str] = removed_sites or (
        [site for site in own_sites if site in THREAD_COLUMNS]
        if mode == "replace"
        else ()
    )
    candidates: list[dict[str, object]] = []
    for scored in decision.candidates:
        if rejected and not rejected.isdisjoint(
            game_match.group_identity_keys(conn, scored.key)
        ):
            continue
        candidate = build_match_candidate(
            conn,
            scored,
            exclude_id=exclude_id,
            own_sites=own_sites,
            prefer_sites=prefer_sites,
            game=game,
            off=off,
        )
        if candidate is not None:
            candidates.append(candidate)
    status = decision.status
    match: dict[str, object] | None = None
    if status == "sure" and decision.match is not None:
        match = next((c for c in candidates if c["key"] == decision.match.key), None)
        if match is None:
            status = "unsure" if candidates else "none"
    elif not candidates:
        status = "none"
    conflict = match["conflict"] if match is not None else None
    payload: dict[str, object] = {
        "status": status,
        "version": version,
        "match": match,
        "candidates": candidates,
        "conflict": conflict,
        "reasons": list(decision.reasons) if status == "unsure" else [],
    }
    if folder is not None:
        payload["folder"] = folder
    if mode is not None:
        payload["mode"] = mode
    if removed_sites is not None:
        payload["removed_sites"] = removed_sites
    return payload

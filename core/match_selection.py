# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared catalog identity selection for previews, imports and library writes."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from typing import cast

from core import catalog_discover, database, game_match, lewdcorner
from core.source_choices import sites_off
from core.sources.identity import thread_identity

# Store link kinds that a Discover add copies into the library.
_LINK_KINDS = ("dlsite", "vndb", "steam", "ryuugames", "fanza", "itch", "animesharing")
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
        tuple[str, str, str, int | None, int | None, str, str, str] | None,
        conn.execute(
            "SELECT key, title, version, f95_id, lc_id, lc_tier, developer, engine "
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
        "error": "This catalog match changed. Remove the suggested links or match again.",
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
                "error": f"Already in your library as {conflict['title']}",
                "conflict": conflict,
            }
    except (sqlite3.Error, OSError):
        return stale
    return None

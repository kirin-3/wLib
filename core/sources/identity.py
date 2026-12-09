# SPDX-License-Identifier: GPL-3.0-or-later
"""Every provider identity of a library game, read in one place.

F95 and LC identities stay stored in `games.f95_url` and `games.lc_url`
(never as `game_links` rows, which older wLib would show and export); the
other provider identities are store links. Code that asks "which sites does
this game have" reads them here instead of testing the two columns.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from typing import cast

from core.sources.base import SourceRef
from core.sources.legacy_state import THREAD_COLUMNS
from core.sources.registry import all_providers, get_provider, provider_order
from core.store_links import parse_store_link


def _thread_ref(site: str, raw: object) -> SourceRef | None:
    provider = get_provider(site)
    if provider is None or not isinstance(raw, str) or not raw.strip():
        return None
    return provider.identify(raw)


def _link_ref(provider_id: str, link: Mapping[str, object]) -> SourceRef | None:
    provider = get_provider(provider_id)
    if provider is None:
        return None
    external_id = str(link.get("id") or "").strip()
    url = str(link.get("url") or "").strip()
    if not external_id and url:
        parsed = parse_store_link(url)
        if parsed is None or parsed["source"] != provider.id:
            return None
        external_id, url = parsed["id"], parsed["url"]
    if not external_id:
        return None
    return SourceRef(
        site=provider.id,
        external_id=external_id,
        url=url or provider.url_for_id(external_id),
        origin="own",
    )


def game_identities(game: Mapping[str, object]) -> list[SourceRef]:
    """The game's provider identities, in provider order, at most one per site.

    The F95 thread, the LC thread (whatever `lc_active()` says) and the first
    store link of each other provider site. Links of non-provider sites
    (Patreon, Steam, ...) and unreadable URLs are left out.
    """
    by_site: dict[str, SourceRef] = {}
    for site, column in THREAD_COLUMNS.items():
        ref = _thread_ref(site, game.get(column))
        if ref is not None:
            by_site[ref.site] = ref
    raw_links = game.get("links")
    if isinstance(raw_links, list):
        for raw_link in cast(list[object], raw_links):
            if not isinstance(raw_link, Mapping):
                continue
            link = cast(Mapping[str, object], raw_link)
            source = str(link.get("source") or "").strip().lower()
            if source in THREAD_COLUMNS or source in by_site:
                continue
            ref = _link_ref(source, link)
            if ref is not None:
                by_site[ref.site] = ref
    return sorted(by_site.values(), key=lambda ref: provider_order(ref.site))


def identity_sites(game: Mapping[str, object]) -> list[str]:
    """The provider ids of the game's identities, in provider order."""
    return [ref.site for ref in game_identities(game)]


def has_identity(game: Mapping[str, object], site: str) -> bool:
    """Whether the game has an identity on `site`."""
    return any(ref.site == site for ref in game_identities(game))


def game_identities_for(
    game_ids: Sequence[int],
    *,
    connection: sqlite3.Connection | None = None,
) -> dict[int, list[SourceRef]]:
    """`game_identities()` for each id, read in two queries per 500 games."""
    unique_ids = sorted({int(game_id) for game_id in game_ids})
    result: dict[int, list[SourceRef]] = {game_id: [] for game_id in unique_ids}
    if not unique_ids:
        return result
    if connection is None:
        from core import database

        with closing(database.get_connection()) as conn:
            return game_identities_for(unique_ids, connection=conn)
    provider_ids = {provider.id for provider in all_providers()}
    for offset in range(0, len(unique_ids), 500):
        chunk = unique_ids[offset : offset + 500]
        marks = ",".join("?" for _ in chunk)
        games: dict[int, dict[str, object]] = {}
        for game_id, f95_url, lc_url in cast(
            list[tuple[int, object, object]],
            connection.execute(
                f"SELECT id, f95_url, lc_url FROM games WHERE id IN ({marks})", chunk
            ).fetchall(),
        ):
            games[int(game_id)] = {"f95_url": f95_url, "lc_url": lc_url, "links": []}
        for game_id, source, external_id, url in cast(
            list[tuple[int, str, str, str]],
            connection.execute(
                "SELECT game_id, source, external_id, url FROM game_links "
                + f"WHERE game_id IN ({marks}) ORDER BY id",
                chunk,
            ).fetchall(),
        ):
            game = games.get(int(game_id))
            if game is None or source not in provider_ids:
                continue
            cast(list[dict[str, object]], game["links"]).append(
                {"source": source, "id": external_id, "url": url}
            )
        for game_id, game in games.items():
            result[game_id] = game_identities(game)
    return result

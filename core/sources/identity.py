# SPDX-License-Identifier: GPL-3.0-or-later
"""Every provider identity of a library game, read in one place.

F95 and LC identities stay stored in `games.f95_url` and `games.lc_url`
(never as `game_links` rows, which older wLib would show and export); the
other provider identities are store links. Code that asks "which sites does
this game have" reads them here instead of testing the two columns.
"""

from __future__ import annotations

import functools
import json
import sqlite3
from collections.abc import Collection, Mapping, Sequence
from typing import cast

from core import f95zone, lewdcorner
from core.sources.base import (
    BUILTIN_PROVIDER_IDS,
    THREAD_COLUMNS,
    SourceRef,
    builtin_provider_order,
)
from core.source_choices import (
    FORUM_PROVIDERS,
    SOURCE_LISTINGS_COLUMN,
    normalize_ignored_sources,
    normalize_listing_id,
    normalize_source_listings,
    sites_off,
)
from core.store_links import link_from_id, parse_store_link


def thread_identity(site: str, raw: object) -> SourceRef | None:
    """Identify a thread URL using its provider's normalizer."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    return _thread_identity(site, raw)


# A pure function of its two strings that returns an immutable SourceRef, so
# the library list does not parse every thread URL again on each load. The
# bound is more than ten libraries' worth of thread URLs.
@functools.lru_cache(maxsize=16384)
def _thread_identity(site: str, raw: str) -> SourceRef | None:
    if site == "f95":
        url = f95zone.normalize_thread_url(raw)
        if not url.startswith("https://f95zone.to/threads/"):
            return None
        external_id = f95zone.extract_thread_id(url)
    elif site == "lc":
        url = lewdcorner.normalize_thread_url(raw)
        external_id = lewdcorner.extract_thread_id(url)
    else:
        return None
    return SourceRef(site, external_id, url) if external_id else None


def _link_ref(provider_id: str, link: Mapping[str, object]) -> SourceRef | None:
    if provider_id not in BUILTIN_PROVIDER_IDS:
        return None
    external_id = str(link.get("id") or "").strip()
    url = str(link.get("url") or "").strip()
    if not external_id and url:
        parsed = parse_store_link(url)
        if parsed is None or parsed["source"] != provider_id:
            return None
        external_id, url = parsed["id"], parsed["url"]
    if not external_id:
        return None
    if not url:
        link_from_identity = link_from_id(provider_id, external_id)
        url = link_from_identity["url"] if link_from_identity is not None else ""
    return SourceRef(provider_id, external_id, url)


def own_listings(game: Mapping[str, object]) -> list[SourceRef]:
    """Every own provider identity of the game, in provider order.

    The F95 thread, the LC thread and each store link of another provider
    site, in link order within a site (a game may hold several listings of
    one provider). Links of non-provider sites and unreadable URLs are left
    out, and so are repeats of one identity.
    """
    refs: list[SourceRef] = []
    seen: set[str] = set()
    for site, column in THREAD_COLUMNS.items():
        ref = thread_identity(site, game.get(column))
        if ref is not None:
            seen.add(ref.key)
            refs.append(ref)
    raw_links = game.get("links")
    if isinstance(raw_links, list):
        for raw_link in cast(list[object], raw_links):
            if not isinstance(raw_link, Mapping):
                continue
            link = cast(Mapping[str, object], raw_link)
            source = str(link.get("source") or "").strip().lower()
            if source in THREAD_COLUMNS:
                continue
            ref = _link_ref(source, link)
            if ref is not None and ref.key not in seen:
                seen.add(ref.key)
                refs.append(ref)
    # sorted() is stable, so links of one site keep their order.
    return sorted(refs, key=lambda ref: builtin_provider_order(ref.site))


def listing_choices(game: Mapping[str, object]) -> dict[str, str]:
    """The listing the user chose as each non-forum provider's default."""
    return normalize_source_listings(game.get(SOURCE_LISTINGS_COLUMN))


def same_listing(ref: SourceRef, site: str, external_id: str) -> bool:
    """Whether `ref` is the listing `site`/`external_id` (IDs in provider form)."""
    return ref.site == site and normalize_listing_id(
        site, ref.external_id
    ) == normalize_listing_id(site, external_id)


def game_identities(game: Mapping[str, object]) -> list[SourceRef]:
    """The game's default own identity of each site, in provider order.

    The F95 thread, the LC thread and, for each other provider, one of its
    own links: the one the user chose as the default (`source_listings`) when
    it is not ignored for the game, else the first one not ignored, else the
    first. Other links of the site stay listings (`own_listings()`).
    """
    listings = own_listings(game)
    if len(listings) == len({ref.site for ref in listings}):
        return listings
    ignored = _ignored_keys(game)
    choices = listing_choices(game)
    by_site: dict[str, list[SourceRef]] = {}
    for ref in listings:
        by_site.setdefault(ref.site, []).append(ref)
    chosen: list[SourceRef] = []
    for site, refs in by_site.items():
        usable = [ref for ref in refs if ref.key not in ignored]
        choice = choices.get(site, "") if site not in FORUM_PROVIDERS else ""
        picked = next(
            (ref for ref in usable if choice and same_listing(ref, site, choice)),
            None,
        )
        chosen.append(picked or (usable[0] if usable else refs[0]))
    return chosen


def identity_sites(game: Mapping[str, object]) -> list[str]:
    """The provider ids of the game's identities, in provider order."""
    return [ref.site for ref in game_identities(game)]


def has_identity(game: Mapping[str, object], site: str) -> bool:
    """Whether the game has an identity on `site`."""
    return any(ref.site == site for ref in game_identities(game))


def _ignored_keys(game: Mapping[str, object]) -> set[str]:
    raw = game.get("ignored_sources")
    if not raw or raw == "[]":
        return set()
    return set(normalize_ignored_sources(raw))


def source_in_use(
    game: Mapping[str, object],
    ref: SourceRef,
    *,
    off: Collection[str] | None = None,
) -> bool:
    """Whether the game uses this source (the one rule, design D7 and D11).

    No source of a site turned off in Settings (`off`, read from the setting
    when not given); else the LC thread unless turned off for the game (its
    LC mode), and any other source, the F95 thread included, unless its key
    is in the game's ignored sources.
    """
    if ref.site in (sites_off() if off is None else off):
        return False
    if ref.site == "lc":
        return game.get("lc_mode") != "off"
    return ref.key not in _ignored_keys(game)


def f95_turned_off(game: Mapping[str, object]) -> bool:
    """Whether the user turned the game's own F95 thread off for this game.

    Only the per-game choice: the thread URL stays saved (duplicates, exports
    and older wLib still read it), but no F95 data is written to the game.
    """
    ref = thread_identity("f95", game.get(THREAD_COLUMNS["f95"]))
    return ref is not None and ref.key in _ignored_keys(game)


def sources_in_use(
    game: Mapping[str, object], *, off: Collection[str] | None = None
) -> list[SourceRef]:
    """The game's own provider identities that it uses, in provider order."""
    current = sites_off() if off is None else off
    return [
        ref for ref in game_identities(game) if source_in_use(game, ref, off=current)
    ]


def uses_source(
    game: Mapping[str, object], site: str, *, off: Collection[str] | None = None
) -> bool:
    """Whether the game uses an identity on the given provider site."""
    return any(ref.site == site for ref in sources_in_use(game, off=off))


def uses_thread(
    game: Mapping[str, object], *, off: Collection[str] | None = None
) -> bool:
    """Whether the game uses its F95 or LC thread."""
    return any(ref.site in THREAD_COLUMNS for ref in sources_in_use(game, off=off))


def has_check_source(
    game: Mapping[str, object],
    *,
    off: Collection[str] | None = None,
    sources: Sequence[SourceRef] | None = None,
) -> bool:
    """Whether the game can be checked on its own (a single-game check).

    An F95 or LC thread in use; else, for a game that uses no thread, a
    Ryuugames link in use (its version is read live, catalog on or off) or a
    VNDB source in use (its values and status are read live). `sources` are
    the game's sources with its catalog-group partners
    (`game_sources.sources_for_game()`); without them only its own count.
    """
    refs = sources_in_use(game, off=off) if sources is None else sources
    sites = {ref.site for ref in refs}
    if sites & THREAD_COLUMNS.keys():
        return True
    return "vndb" in sites or any(
        ref.site == "ryuugames" and ref.origin == "own" for ref in refs
    )


# A `WHERE` condition that leaves out games that turned their F95 thread off;
# its one parameter is `f95_off_marker()` of the thread URL.
F95_NOT_TURNED_OFF_SQL = "instr(COALESCE(ignored_sources, ''), ?) = 0"


def f95_off_marker(url: object) -> str:
    """The text a game's `ignored_sources` holds when this F95 thread is off.

    Keys are stored as a JSON list, so the quoted key matches only that
    exact thread. An unreadable URL gives a marker that matches nothing.
    """
    ref = thread_identity("f95", url)
    return json.dumps(ref.key) if ref is not None else "\x00"


def game_identities_for(
    game_ids: Sequence[int],
    *,
    connection: sqlite3.Connection,
) -> dict[int, list[SourceRef]]:
    """`game_identities()` for each id, read in two queries per 500 games."""
    unique_ids = sorted({int(game_id) for game_id in game_ids})
    result: dict[int, list[SourceRef]] = {game_id: [] for game_id in unique_ids}
    if not unique_ids:
        return result
    for offset in range(0, len(unique_ids), 500):
        chunk = unique_ids[offset : offset + 500]
        marks = ",".join("?" for _ in chunk)
        games: dict[int, dict[str, object]] = {}
        for game_id, f95_url, lc_url, ignored, listings in cast(
            list[tuple[int, object, object, object, object]],
            connection.execute(
                "SELECT id, f95_url, lc_url, ignored_sources, "
                + f"{SOURCE_LISTINGS_COLUMN} FROM games WHERE id IN ({marks})",
                chunk,
            ).fetchall(),
        ):
            games[int(game_id)] = {
                "f95_url": f95_url,
                "lc_url": lc_url,
                "ignored_sources": ignored,
                SOURCE_LISTINGS_COLUMN: listings,
                "links": [],
            }
        for game_id, source, external_id, url in cast(
            list[tuple[int, str, str, str]],
            connection.execute(
                "SELECT game_id, source, external_id, url FROM game_links "
                + f"WHERE game_id IN ({marks}) ORDER BY id",
                chunk,
            ).fetchall(),
        ):
            game = games.get(int(game_id))
            if game is None or source not in BUILTIN_PROVIDER_IDS:
                continue
            cast(list[dict[str, object]], game["links"]).append(
                {"source": source, "id": external_id, "url": url}
            )
        for game_id, game in games.items():
            result[game_id] = game_identities(game)
    return result

# SPDX-License-Identifier: GPL-3.0-or-later
"""Group catalog entries that are the same game across sites.

Every current entry (DLsite smartphone editions, `site = 'appx'`, left out)
gets exactly one group. Two entries are joined only on one-to-one evidence:

1. Evidence comes from `links` and from Steam app IDs. A Steam ID joins the
   entries that state it only when each site has at most one of them.
2. Evidence is used in tiers: stated (source links and Steam IDs), then title
   matches, then imported pairs. Within a tier an edge counts only when each
   end has exactly one partner on the other end's site in that tier.
3. A group holds at most one entry per site; a join that would break that is
   skipped, so stronger tiers win.

The primary entry is the first by site order (F95, LC, DLsite, VNDB,
Ryuugames), and the group key is `<site>:<id>` of that entry. A missed join is
accepted; a wrong one is not.

Steam apps, itch.io games and Anime-Sharing threads are placed after those
groups are built, in that order, so the groups of the five sites keep their
members, primary entry and key (older apps read only those five sites):

- A Steam app (itch.io game) joins the one group that holds every current
  entry stating its app ID (itch ID), when that group has no entry of its
  site yet; otherwise it is a group of its own, `steam:<id>` (`itch:<id>`).
- An Anime-Sharing thread joins the group of the DLsite work its title
  names, when that group has no thread yet; otherwise it is a group of its
  own, `animesharing:<id>`. Of several threads naming one code, only the
  newest (highest thread ID) is placed; the others get no group.

`listing_relations` keeps the exact listings that the one-per-site rule
leaves out, beside the groups and without changing them
(`build_relations()`): an older Anime-Sharing thread that names one code is an
alternative of that code's canonical entry, and an F95 or LC thread whose
first post states one DLsite work outside the thread's group is an
alternative of that work. A listing that names several works is related to
each of them only as ambiguous (for review, never a default).
"""

import json
from collections import defaultdict
from collections.abc import Iterable
from typing import cast

from core.catalog_format import (
    EVIDENCE_STATED_LINK,
    EVIDENCE_WORK_CODE,
    RELATION_ALTERNATIVE,
    RELATION_AMBIGUOUS,
    ListingRelation,
)

from .store import ALIAS_ORIGIN, IMPORT_ORIGIN, CatalogStore

SITE_ORDER: tuple[str, ...] = (
    "f95",
    "lc",
    "dlsite",
    "vndb",
    "ryuugames",
    "steam",
    "itch",
    "animesharing",
)
TITLE_ORIGIN = "title"
STEAM = "steam"
ITCH = "itch"
ANIMESHARING = "animesharing"

Node = tuple[str, str]
Edge = tuple[Node, Node]

_NODE_QUERIES: dict[str, str] = {
    "f95": "SELECT CAST(thread_id AS TEXT) FROM f95_threads WHERE removed_at IS NULL",
    "lc": "SELECT CAST(thread_id AS TEXT) FROM lc_threads WHERE removed_at IS NULL",
    "dlsite": "SELECT product_id FROM dlsite_works WHERE removed_at IS NULL "
    + "AND COALESCE(site, '') != 'appx'",
    "vndb": "SELECT vn_id FROM vndb_vns WHERE removed_at IS NULL",
    "ryuugames": "SELECT CAST(post_id AS TEXT) FROM ryuu_posts WHERE removed_at IS NULL",
}


def _nodes(catalog: CatalogStore) -> set[Node]:
    found: set[Node] = set()
    for site, query in _NODE_QUERIES.items():
        for (identity,) in cast(
            list[tuple[str]], catalog.conn.execute(query).fetchall()
        ):
            found.add((site, str(identity)))
    return found


def _post_statements(
    catalog: CatalogStore, kind: str, stated: dict[str, set[Node]]
) -> None:
    """Add the `kind` IDs (steam, itch) that F95 and LC first posts state."""
    for site, table in (("f95", "f95_thread_details"), ("lc", "lc_thread_details")):
        for thread_id, raw in cast(
            list[tuple[int, str | None]],
            catalog.conn.execute(
                f"SELECT thread_id, external_ids FROM {table} "
                + "WHERE status = 'ok' AND kept_after_failure = 0"
                + (" AND origin IS NULL" if site == "lc" else "")
            ).fetchall(),
        ):
            try:
                ids = cast(object, json.loads(raw or "{}"))
            except ValueError:
                continue
            if not isinstance(ids, dict):
                continue
            entries = cast(dict[str, object], ids).get(kind)
            if not isinstance(entries, list):
                continue
            for entry in cast(list[object], entries):
                if isinstance(entry, dict):
                    value = cast(dict[str, object], entry).get("id")
                    if isinstance(value, str) and value:
                        stated[value].add((site, str(thread_id)))


def _steam_statements(catalog: CatalogStore, nodes: set[Node]) -> dict[str, set[Node]]:
    """Steam app ID -> the current entries that state it."""
    stated: dict[str, set[Node]] = defaultdict(set)
    for src, identity, steam_id in cast(
        list[tuple[str, str, str]],
        catalog.conn.execute(
            "SELECT src_a, id_a, id_b FROM links WHERE src_b = 'steam'"
        ).fetchall(),
    ):
        stated[str(steam_id)].add((src, str(identity)))
    _post_statements(catalog, STEAM, stated)
    return {
        steam_id: {node for node in entries if node in nodes}
        for steam_id, entries in stated.items()
    }


def _tiers(catalog: CatalogStore, nodes: set[Node]) -> list[set[Edge]]:
    stated: set[Edge] = set()
    title: set[Edge] = set()
    imported: set[Edge] = set()
    alias: set[Edge] = set()
    for src_a, id_a, src_b, id_b, origin in cast(
        list[tuple[str, str, str, str, str]],
        catalog.conn.execute(
            "SELECT src_a, id_a, src_b, id_b, origin FROM links WHERE src_b != 'steam'"
        ).fetchall(),
    ):
        a, b = (src_a, str(id_a)), (src_b, str(id_b))
        if a not in nodes or b not in nodes or src_a == src_b:
            continue
        edge = (min(a, b), max(a, b))
        if origin == TITLE_ORIGIN:
            title.add(edge)
        elif origin == IMPORT_ORIGIN:
            imported.add(edge)
        elif origin == ALIAS_ORIGIN:
            alias.add(edge)
        else:
            stated.add(edge)
    for entries in _steam_statements(catalog, nodes).values():
        sites = [site for site, _ in entries]
        if len(entries) < 2 or len(set(sites)) != len(sites):
            continue
        ordered = sorted(entries)
        for index, a in enumerate(ordered):
            for b in ordered[index + 1 :]:
                stated.add((a, b))
    return [stated, title, imported, alias]


def _one_to_one(edges: Iterable[Edge]) -> list[Edge]:
    """Edges whose ends each have exactly one partner on the other end's site."""
    edges = sorted(set(edges))
    partners: dict[tuple[Node, str], int] = defaultdict(int)
    for a, b in edges:
        partners[(a, b[0])] += 1
        partners[(b, a[0])] += 1
    return [
        (a, b)
        for a, b in edges
        if partners[(a, b[0])] == 1 and partners[(b, a[0])] == 1
    ]


def build_groups(catalog: CatalogStore) -> dict[Node, str]:
    """Each current entry -> its group key."""
    nodes = _nodes(catalog)
    parent: dict[Node, Node] = {node: node for node in nodes}
    sites: dict[Node, set[str]] = {node: {node[0]} for node in nodes}

    def find(node: Node) -> Node:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for tier in _tiers(catalog, nodes):
        for a, b in _one_to_one(tier):
            root_a, root_b = find(a), find(b)
            if root_a == root_b or sites[root_a] & sites[root_b]:
                continue
            parent[root_b] = root_a
            sites[root_a] |= sites.pop(root_b)
    members: dict[Node, list[Node]] = defaultdict(list)
    for node in nodes:
        members[find(node)].append(node)
    keys: dict[Node, str] = {}
    for group in members.values():
        primary = min(group, key=lambda node: SITE_ORDER.index(node[0]))
        key = f"{primary[0]}:{primary[1]}"
        for node in group:
            keys[node] = key
    _place_stated(
        keys,
        STEAM,
        _ids(catalog, "steam_apps", "app_id"),
        _steam_statements(catalog, nodes),
    )
    itch_stated: dict[str, set[Node]] = defaultdict(set)
    _post_statements(catalog, ITCH, itch_stated)
    _place_stated(keys, ITCH, _ids(catalog, "itch_games", "id"), itch_stated)
    _place_threads(catalog, keys)
    return keys


def _tables(catalog: CatalogStore) -> set[str]:
    return {
        str(name)
        for (name,) in cast(
            list[tuple[str]],
            catalog.conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall(),
        )
    }


def _ids(catalog: CatalogStore, table: str, key: str) -> list[str]:
    """Current entries of a later site's table, oldest first; none without the table."""
    if table not in _tables(catalog):
        return []
    return [
        str(identity)
        for (identity,) in cast(
            list[tuple[object]],
            catalog.conn.execute(
                f"SELECT {key} FROM {table} WHERE removed_at IS NULL ORDER BY {key}"
            ).fetchall(),
        )
    ]


def _place_stated(
    keys: dict[Node, str],
    site: str,
    identities: Iterable[str],
    stated: dict[str, set[Node]],
) -> None:
    taken: set[str] = set()
    for identity in identities:
        groups = {keys[node] for node in stated.get(identity, ()) if node in keys}
        if len(groups) == 1 and not groups & taken:
            (key,) = groups
            keys[(site, identity)] = key
            taken.add(key)
        else:
            keys[(site, identity)] = f"{site}:{identity}"


def _codes(raw: object) -> list[str]:
    try:
        value = cast(object, json.loads(str(raw or "[]")))
    except ValueError:
        return []
    if not isinstance(value, list):
        return []
    return [
        item for item in cast(list[object], value) if isinstance(item, str) and item
    ]


# An Anime-Sharing thread: ID, DLsite codes, FANZA codes, language.
_Thread = tuple[int, list[str], list[str], str | None]


def _threads(catalog: CatalogStore) -> list[_Thread]:
    """Current Anime-Sharing threads, newest first; none without the table."""
    if "animesharing_threads" not in _tables(catalog):
        return []
    return [
        (int(thread_id), _codes(dlsite), _codes(fanza), _text(language))
        for thread_id, dlsite, fanza, language in cast(
            list[tuple[int, object, object, object]],
            catalog.conn.execute(
                "SELECT thread_id, dlsite_codes, fanza_codes, language "
                + "FROM animesharing_threads "
                + "WHERE removed_at IS NULL ORDER BY thread_id DESC"
            ).fetchall(),
        )
    ]


def _text(value: object) -> str | None:
    text = str(value).strip() if isinstance(value, str) else ""
    return text or None


def _thread_codes(dlsite: Iterable[str], fanza: Iterable[str]) -> set[str]:
    return {f"dlsite:{code}" for code in dlsite} | {f"fanza:{code}" for code in fanza}


def _place_threads(catalog: CatalogStore, keys: dict[Node, str]) -> None:
    claimed: set[str] = set()
    taken: set[str] = set()
    for thread_id, dlsite, fanza, _language in _threads(catalog):
        codes = _thread_codes(dlsite, fanza)
        if codes & claimed:
            # A newer thread names one of these codes.
            continue
        claimed |= codes
        identity = str(thread_id)
        groups = {keys[node] for code in dlsite if (node := ("dlsite", code)) in keys}
        if len(groups) == 1 and not groups & taken:
            (key,) = groups
            keys[(ANIMESHARING, identity)] = key
            taken.add(key)
        else:
            keys[(ANIMESHARING, identity)] = f"{ANIMESHARING}:{identity}"


def _relation(
    anchor: Node,
    listing: Node,
    relation: str,
    evidence: str,
    language: str | None = None,
) -> ListingRelation:
    return {
        "src": anchor[0],
        "id": anchor[1],
        "alt_src": listing[0],
        "alt_id": listing[1],
        "relation": relation,
        "evidence": evidence,
        "language": language,
        "edition": None,
    }


def _thread_relations(
    catalog: CatalogStore, keys: dict[Node, str]
) -> list[ListingRelation]:
    """Unplaced Anime-Sharing threads and ambiguous multi-work posts.

    Each code's canonical entry is its DLsite work when the catalog has it,
    else the newest thread naming the code (the one that was placed).
    """
    threads = _threads(catalog)
    newest: dict[str, Node] = {}
    bundles: set[Node] = set()
    for thread_id, dlsite, fanza, _language in threads:
        node = (ANIMESHARING, str(thread_id))
        if node not in keys:
            continue
        codes = _thread_codes(dlsite, fanza)
        if len(codes) > 1:
            bundles.add(node)
        for code in codes:
            _ = newest.setdefault(code, node)
    relations: list[ListingRelation] = []
    for thread_id, dlsite, fanza, language in threads:
        node = (ANIMESHARING, str(thread_id))
        if node in keys and node not in bundles:
            continue
        codes = sorted(_thread_codes(dlsite, fanza))
        for code in codes:
            site, _, value = code.partition(":")
            anchor = (site, value) if (site, value) in keys else newest.get(code)
            if anchor is not None and keys.get(node) != keys[anchor]:
                relation = (
                    RELATION_ALTERNATIVE
                    if len(codes) == 1 and anchor not in bundles
                    else RELATION_AMBIGUOUS
                )
                relations.append(
                    _relation(anchor, node, relation, EVIDENCE_WORK_CODE, language)
                )
    return relations


def _forum_relations(
    catalog: CatalogStore, keys: dict[Node, str]
) -> list[ListingRelation]:
    """F95 and LC threads that state a DLsite work outside their own group."""
    stated: dict[Node, set[str]] = defaultdict(set)
    for src, thread_id, product_id in cast(
        list[tuple[str, str, str]],
        catalog.conn.execute(
            "SELECT src_a, id_a, id_b FROM links WHERE src_a IN ('f95', 'lc') "
            + "AND src_b = 'dlsite' AND origin = src_a"
        ).fetchall(),
    ):
        stated[(src, str(thread_id))].add(str(product_id))
    relations: list[ListingRelation] = []
    for node, works in sorted(stated.items()):
        if node not in keys:
            continue
        relation = RELATION_ALTERNATIVE if len(works) == 1 else RELATION_AMBIGUOUS
        for product_id in sorted(works):
            work = ("dlsite", product_id)
            if work in keys and keys[work] != keys[node]:
                relations.append(_relation(work, node, relation, EVIDENCE_STATED_LINK))
    return relations


def build_relations(
    catalog: CatalogStore, keys: dict[Node, str]
) -> list[ListingRelation]:
    """The `listing_relations` rows for the groups `keys` (see the module doc)."""
    rows: dict[tuple[str, str, str, str], ListingRelation] = {}
    for row in [*_thread_relations(catalog, keys), *_forum_relations(catalog, keys)]:
        _ = rows.setdefault((row["src"], row["id"], row["alt_src"], row["alt_id"]), row)
    return [rows[key] for key in sorted(rows)]


def rebuild_groups(catalog: CatalogStore) -> int:
    """Rewrite `game_groups` and `listing_relations`; returns the number of groups."""
    keys = build_groups(catalog)
    relations = build_relations(catalog, keys)
    with catalog.conn:
        _ = catalog.conn.execute("DELETE FROM game_groups")
        _ = catalog.conn.executemany(
            "INSERT INTO game_groups (src, id, group_key) VALUES (?, ?, ?)",
            ((src, identity, key) for (src, identity), key in sorted(keys.items())),
        )
        _ = catalog.conn.execute("DELETE FROM listing_relations")
        _ = catalog.conn.executemany(
            "INSERT INTO listing_relations (src, id, alt_src, alt_id, relation, "
            + "evidence, language, edition) VALUES (:src, :id, :alt_src, :alt_id, "
            + ":relation, :evidence, :language, :edition)",
            relations,
        )
    return len(set(keys.values()))

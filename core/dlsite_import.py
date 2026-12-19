# SPDX-License-Identifier: GPL-3.0-or-later
"""Match DLsite purchases to the library, preview them and import them (design D3).

A purchase matches a library game by exact DLsite ID only: an own DLsite link
(also one turned off for the game) or a catalog-group DLsite source in use.
After each read, games with a DLsite source the account owns get the
purchase's values merged into their DLsite state row.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Collection, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from typing import cast

from core import database, game_lookup
from core.source_choices import sites_off
from core.sources.base import SourceRef, SourceValues
from core.sources.evidence import observations_from_values
from core.sources.fields import AcquisitionPath
from core.sources.game_sources import sources_for_games_detailed
from core.sources.identity import own_listings, source_in_use
from core.sources.resolve import merge_source_values
from core.store_links import StoreLink, link_from_id, parse_store_link

NEW = "new"
LINK = "link"
LINKED = "linked"
AMBIGUOUS = "ambiguous"


@dataclass
class Match:
    """The library games a purchase matches, and whether one has an own link."""

    game_ids: set[int] = field(default_factory=set)
    own: set[int] = field(default_factory=set)

    @property
    def group(self) -> str:
        if not self.game_ids:
            return NEW
        if len(self.game_ids) > 1:
            return AMBIGUOUS
        return LINKED if self.own else LINK


def purchase_title(row: Mapping[str, object]) -> str:
    return (
        str(row.get("name_en") or "").strip() or str(row.get("name_ja") or "").strip()
    )


def match_purchases(
    worknos: Collection[str], games: Sequence[Mapping[str, object]]
) -> dict[str, Match]:
    """Library matches for each workno, by exact DLsite ID only."""
    wanted = {workno.upper() for workno in worknos}
    matches = {workno: Match() for workno in wanted}
    for game in games:
        raw_id = game.get("id")
        if not isinstance(raw_id, int) or isinstance(raw_id, bool):
            continue
        # Own links, turned off or not: the game is the same game.
        for ref in own_listings(game):
            if ref.site == "dlsite" and ref.external_id.upper() in wanted:
                match = matches[ref.external_id.upper()]
                match.game_ids.add(raw_id)
                match.own.add(raw_id)
    # A catalog listing the game only follows by choice is not a match.
    for game_id, detail in sources_for_games_detailed(games).items():
        for ref in detail.fallback:
            if ref.site == "dlsite" and ref.external_id.upper() in wanted:
                matches[ref.external_id.upper()].game_ids.add(game_id)
    return matches


def _purchase_candidates(
    games: Sequence[Mapping[str, object]],
) -> dict[int, tuple[list[SourceRef], set[str]]]:
    """The DLsite listings that may be a game's purchase, and its active keys.

    Own DLsite links in use (the default first, then link order), then the
    canonical group partner. Never a catalog listing the game only follows by
    choice: a chosen listing changes the values shown, not the purchase.
    """
    off = sites_off()
    by_id = {
        int(str(game["id"])): game
        for game in games
        if isinstance(game.get("id"), int) and not isinstance(game.get("id"), bool)
    }
    result: dict[int, tuple[list[SourceRef], set[str]]] = {}
    for game_id, detail in sources_for_games_detailed(list(by_id.values())).items():
        game = by_id.get(game_id)
        if game is None:
            continue
        refs: list[SourceRef] = []
        default = [ref for ref in detail.fallback if ref.site == "dlsite"]
        own = [
            ref
            for ref in own_listings(game)
            if ref.site == "dlsite" and source_in_use(game, ref, off=off)
        ]
        for ref in [*default, *own]:
            if ref.key not in {item.key for item in refs}:
                refs.append(ref)
        result[game_id] = (refs, {ref.key for ref in detail.sources})
    return result


def build_preview(
    purchases: Mapping[str, Mapping[str, object]],
    other_works: int,
    games: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    """The preview groups: new, link will be added, already linked, ambiguous."""
    titles = {
        cast(int, game["id"]): str(game.get("title") or "")
        for game in games
        if isinstance(game.get("id"), int)
    }
    matches = match_purchases(purchases.keys(), games)
    groups: dict[str, list[dict[str, object]]] = {
        NEW: [],
        LINK: [],
        LINKED: [],
        AMBIGUOUS: [],
    }
    for workno in sorted(
        purchases, key=lambda key: purchase_title(purchases[key]).casefold()
    ):
        row = purchases[workno]
        match = matches.get(workno, Match())
        item: dict[str, object] = {
            "workno": workno,
            "title": purchase_title(row),
            "original_title": str(row.get("name_ja") or ""),
            "developer": str(row.get("maker_name") or ""),
            "image_url": str(row.get("image_url") or ""),
        }
        if match.group in (LINK, LINKED):
            game_id = next(iter(match.game_ids))
            item["game_id"] = game_id
            item["game_title"] = titles.get(game_id, "")
        groups[match.group].append(item)
    return {
        "groups": groups,
        "other_works": other_works,
        "total": len(purchases),
    }


def purchase_link(row: Mapping[str, object]) -> StoreLink | None:
    """The work's DLsite store link, in the work's own site folder when known."""
    workno = str(row.get("workno") or "").upper()
    site_id = str(row.get("site_id") or "").strip().lower()
    if site_id.isalnum():
        link = parse_store_link(
            f"https://www.dlsite.com/{site_id}/work/=/product_id/{workno}.html"
        )
        if link is not None and link["source"] == "dlsite":
            return link
    return link_from_id("dlsite", workno)


def import_purchases(
    purchases: Mapping[str, Mapping[str, object]], worknos: Sequence[str]
) -> dict[str, object]:
    """Add each selected new purchase as an owned pathless game; link matched games.

    Matches are read again here, so a game added or linked since the preview
    is not added twice. Raises `sqlite3.Error`; the transaction rolls back.
    """
    selected = [w.upper() for w in worknos if w.upper() in purchases]
    games = database.get_all_games()
    matches = match_purchases(selected, games)
    added_ids: list[int] = []
    linked_ids: list[int] = []
    with closing(database.get_connection()) as conn:
        _ = conn.execute("BEGIN IMMEDIATE")
        try:
            cursor = conn.cursor()
            for workno in dict.fromkeys(selected):
                row = purchases[workno]
                link = purchase_link(row)
                if link is None:
                    continue
                match = matches.get(workno, Match())
                if match.group == NEW:
                    title = purchase_title(row) or workno
                    game_id = database.insert_wishlist_game(
                        cursor,
                        title=title,
                        f95_url="",
                        developer=str(row.get("maker_name") or ""),
                        cover_image=str(row.get("image_url") or ""),
                        ownership=database.OWNERSHIP_OWNED,
                    )
                    database.add_game_link(game_id, link, connection=conn)
                    added_ids.append(game_id)
                elif match.group == LINK:
                    game_id = next(iter(match.game_ids))
                    database.add_game_link(game_id, link, connection=conn)
                    linked_ids.append(game_id)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    return {
        "added": len(added_ids),
        "linked": len(linked_ids),
        "added_ids": added_ids,
        "linked_ids": linked_ids,
    }


# --- values -----------------------------------------------------------------


def purchase_values(row: Mapping[str, object]) -> SourceValues:
    """Title, original title, developer, cover and mapped tags of one purchase."""
    values: SourceValues = {}
    name_en = str(row.get("name_en") or "").strip()
    name_ja = str(row.get("name_ja") or "").strip()
    title = name_en or name_ja
    if title:
        values["title"] = title
    if name_ja and name_ja != title:
        values["original_title"] = name_ja
    maker = str(row.get("maker_name") or "").strip()
    if maker:
        values["developer"] = maker
    image = str(row.get("image_url") or "").strip()
    if image:
        values["cover_image_path"] = image
    tags = _mapped_tags(row.get("genre_ids"))
    if tags:
        values["tags"] = tags
    return values


def _mapped_tags(raw: object) -> list[str]:
    """Genre ids through the catalog's DLsite tag map, when it knows the id."""
    if database.get_setting("catalog_enabled") == "0":
        return []
    try:
        ids = cast(object, json.loads(raw)) if isinstance(raw, str) else raw
    except ValueError:
        return []
    if not isinstance(ids, list):
        return []
    site_map = game_lookup.catalog_tag_names().sites.get("dlsite")
    if site_map is None:
        return []
    known = [
        str(item)
        for item in cast(list[object], ids)
        if isinstance(item, int) and str(item).casefold() in site_map.by_id
    ]
    return game_lookup.mapped_source_tags(site_map, known, []) if known else []


def record_purchase_values(
    purchases: Mapping[str, Mapping[str, object]],
    read_at: str,
    games: Sequence[Mapping[str, object]] | None = None,
) -> list[int]:
    """Merge purchase values into the DLsite rows of games that use an owned work.

    Returns the ids of games whose row changed (for the resolver).
    """
    if not purchases:
        return []
    library = database.get_all_games() if games is None else games
    owned: dict[int, tuple[str, str, bool]] = {}
    for game_id, (refs, active) in _purchase_candidates(library).items():
        ref = next((ref for ref in refs if ref.external_id.upper() in purchases), None)
        if ref is not None:
            owned[game_id] = (ref.external_id, ref.origin, ref.key in active)
    if not owned:
        return []
    states = database.get_game_source_states(list(owned))
    changed: list[int] = []
    with closing(database.get_connection()) as conn, conn:
        for game_id, (external_id, origin, active) in owned.items():
            existing = states.get(game_id, {}).get("dlsite")
            same = (
                existing is not None
                and str(existing.get("external_id") or "") == external_id
            )
            stored: Mapping[str, object] = (
                cast(Mapping[str, object], existing.get("field_values") or {})
                if same and existing is not None
                else {}
            )
            stored_at = (
                str(existing.get("values_at") or "")
                if same and existing is not None
                else ""
            )
            incoming = purchase_values(purchases[external_id.upper()])
            merged, merged_at = merge_source_values(
                stored, stored_at, incoming, read_at
            )
            # The purchase read is direct evidence, per field, with its time.
            evidence_written = database.record_field_evidence(
                game_id,
                observations_from_values(
                    "dlsite",
                    external_id,
                    cast(Mapping[str, object], incoming),
                    AcquisitionPath.PURCHASE,
                    observed_at=read_at,
                ),
                connection=conn,
            )
            if not active or (same and merged == stored and merged_at == stored_at):
                # A purchase of a listing the game does not show (another
                # listing is the default) keeps its own evidence only: the
                # shown listing's state row is never overwritten with it.
                if evidence_written:
                    changed.append(game_id)
                continue
            database.upsert_game_source_state(
                game_id,
                "dlsite",
                external_id,
                origin,
                field_values=merged,
                values_at=merged_at,
                connection=conn,
            )
            changed.append(game_id)
    return changed


def owned_worknos() -> frozenset[str]:
    """The worknos of the cached purchases (empty without a read)."""
    try:
        return frozenset(database.get_dlsite_purchases())
    except sqlite3.Error:
        return frozenset()


def owned_game_ids(games: Sequence[Mapping[str, object]]) -> set[int]:
    """Library games whose DLsite source the stored account bought (design D4).

    The same games the build picker offers DLsite for, so the library can
    show "Set up" and "Download update" for them. Empty without a stored
    session or a purchase read.
    """
    from core.downloads import credentials

    if not credentials.get(credentials.DLSITE_SESSION):
        return set()
    owned = owned_worknos()
    if not owned:
        return set()
    return {
        game_id
        for game_id, (refs, _active) in _purchase_candidates(games).items()
        if any(ref.external_id.upper() in owned for ref in refs)
    }

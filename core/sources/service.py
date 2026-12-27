# SPDX-License-Identifier: GPL-3.0-or-later
"""Background coalescing resolver service for multi-source game metadata (design D6)."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import closing, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast, final

from core import database, lewdcorner
from core.catalog import CATALOG_FILE
from core.metadata_locks import is_field_locked
from core.metadata_preferences import FIELD_ORDER_SETTING, normalize_field_orders
from core import game_lookup
from core.source_choices import sites_off
from core.sources.base import RESOLVED_FIELDS, SourceRef, SourceValues
from core.sources.evidence import Observation, observations_from_values
from core.sources.evidence_storage import (
    prune_evidence,
    read_evidence,
    record_observations,
    record_origins,
)
from core.sources.field_state import (
    allowed_paths,
    origins_for,
    overlay_evidence,
    reads_own_values,
    seed_observations,
)
from core.sources.fields import AcquisitionPath
from core.sources.game_sources import sources_for_games, sources_for_games_detailed
from core.sources.selection import FieldEvidence, chosen_values
from core.sources.identity import (
    has_identity,
    own_listings,
    source_in_use,
    uses_source,
)
from core.sources.registry import get_provider
from core.sources.resolve import (
    apply_choice_detailed,
    choose,
    decide,
    merge_source_values,
    resolution_write_lock,
)
from core.source_tags import (
    OTHER_SITES,
    SETTING as SOURCE_TAGS_SETTING,
    SOURCE_TAGS_COLUMN,
    TAG_EDITS_COLUMN,
    last_lists,
    reconcile_row,
    setting_enabled as source_tags_enabled,
)
from core.store_links import StoreLink
from core.thread_details import BASELINE_COLUMN

BATCH_SIZE = 200
_PAGE_SITES = frozenset({"f95", "lc"})


def _read_values(
    ref: SourceRef, owned: frozenset[str], row: Mapping[str, object] | None = None
) -> bool:
    """Whether the row holds values wLib read itself, kept with the catalog off."""
    return reads_own_values(ref, owned, row)


def _owned_dlsite_worknos() -> frozenset[str]:
    try:
        return frozenset(database.get_dlsite_purchases())
    except Exception:
        return frozenset()


# Columns a tag merge writes that the library does not show.
_HIDDEN_TAG_COLUMNS = frozenset({SOURCE_TAGS_COLUMN, "user_f95_tags", TAG_EDITS_COLUMN})


@dataclass
class ResolveResult:
    """Outcome of a synchronous or batched source resolve pass."""

    changed_ids: list[int] = field(default_factory=list)
    visible_changed_ids: list[int] = field(default_factory=list)
    previous_by_game: dict[int, dict[str, object]] = field(default_factory=dict)


def _catalog_available() -> bool:
    if database.get_setting("catalog_enabled") == "0":
        return False
    return (Path(database.DB_PATH).parent / CATALOG_FILE).is_file()


def _load_target_ids(game_ids: Sequence[int] | None) -> list[int]:
    if game_ids is not None:
        return sorted({int(gid) for gid in game_ids})
    with closing(database.get_connection()) as conn:
        rows = cast(
            list[tuple[int]],
            conn.execute("SELECT id FROM games ORDER BY id").fetchall(),
        )
    return [gid for (gid,) in rows]


def _game_rows(
    conn: sqlite3.Connection, ids: Sequence[int], *, eligibility_only: bool = False
) -> dict[int, dict[str, object]]:
    """Materialize wide game rows without a linear name lookup per column."""
    marks = ",".join("?" for _ in ids)
    columns = ", ".join(("id", *_ELIGIBILITY_COLUMNS)) if eligibility_only else "*"
    cursor = conn.execute(
        f"SELECT {columns} FROM games WHERE id IN ({marks}) ORDER BY id", ids
    )
    names = [column[0] for column in cursor.description]
    games: dict[int, dict[str, object]] = {}
    for row in cast(Iterable[tuple[object, ...]], cursor):
        game = dict(zip(names, row, strict=True))
        games[int(str(game["id"]))] = game
    return games


def _load_games_with_links(
    ids: Sequence[int],
    *,
    eligibility_only: bool = False,
) -> list[dict[str, object]]:
    if not ids:
        return []
    with closing(database.get_connection()) as conn:
        _ = conn.execute("BEGIN")
        try:
            games = _game_rows(conn, ids, eligibility_only=eligibility_only)
            links = _links_in(conn, ids)
        finally:
            conn.rollback()
    for gid, game in games.items():
        game["links"] = links.get(gid, [])
    return list(games.values())


def merge_game_tags(
    row: Mapping[str, object],
    active_refs: Sequence[SourceRef],
    values: Mapping[str, SourceValues],
    *,
    catalog_on: bool,
    tags_enabled: bool,
) -> dict[str, object]:
    """Column updates that merge the LC, DLsite, VNDB, Steam and itch.io tags.

    Each of these sources gives its tag list when it is an active source with
    tags. A source with a last list that is no longer a source gives an empty
    list: with the catalog on (it left the game or its group), or for LC when
    LC is off for the game. The switch "Add tags from other sources" and the
    game's tag policy decide which last lists count; a source they leave out
    keeps its list, so its tags come back when it counts again. F95 tags keep
    their own triggers (`f95-tag-refresh`).
    """
    if is_field_locked(row, "tags"):
        return {}
    last = last_lists(row.get("f95_tags"), row.get(SOURCE_TAGS_COLUMN))
    active_sites = {ref.site for ref in active_refs}
    answers: dict[str, list[str]] = {}
    for site in OTHER_SITES:
        if site in active_sites:
            if not tags_enabled:
                # Gated: the list is neither read nor replaced.
                continue
            tags = values.get(site, {}).get("tags")
            if isinstance(tags, list):
                answers[site] = tags
        elif last[site] is not None and (
            catalog_on
            or (site == "lc" and has_identity(row, "lc") and not uses_source(row, "lc"))
        ):
            answers[site] = []
    return reconcile_row(row, answers, others_enabled=tags_enabled, last=last)


def _links_in(
    conn: sqlite3.Connection, ids: Sequence[int]
) -> dict[int, list[StoreLink]]:
    if not ids:
        return {}
    marks = ",".join("?" for _ in ids)
    rows = cast(
        list[tuple[int, str, str, str]],
        conn.execute(
            f"SELECT game_id, source, external_id, url FROM game_links WHERE game_id IN ({marks}) ORDER BY id",
            list(ids),
        ).fetchall(),
    )
    links: dict[int, list[StoreLink]] = {}
    for gid, source, external_id, url in rows:
        links.setdefault(gid, []).append(
            {"source": source, "id": external_id, "url": url}
        )
    return links


# The game columns that decide which sources a game uses (with its links).
_ELIGIBILITY_COLUMNS = (
    "f95_url",
    "lc_url",
    "lc_mode",
    "lc_dismissed",
    "ignored_sources",
    database.SOURCE_LISTINGS_COLUMN,
)


def _eligibility_key(game: Mapping[str, object]) -> tuple[object, ...]:
    raw_links = game.get("links")
    # In link order: the first link of a site not ignored is its default.
    links = (
        [
            (str(item.get("source") or ""), str(item.get("id") or ""))
            for item in cast(list[Mapping[str, object]], raw_links)
        ]
        if isinstance(raw_links, list)
        else []
    )
    return (*(game.get(column) for column in _ELIGIBILITY_COLUMNS), tuple(links))


@dataclass(frozen=True)
class _Eligibility:
    """The device settings that decide eligibility, read at one moment."""

    off: frozenset[str]
    lc_enabled: bool
    lc_plus: bool

    @classmethod
    def now(cls) -> _Eligibility:
        return cls(
            frozenset(sites_off()),
            lewdcorner.setting_enabled(database.get_setting("lc_enabled")),
            database.lc_plus_effective(),
        )


def _catalog_observations(
    ref: SourceRef, values: SourceValues, *, include_missing: bool = True
) -> list[Observation]:
    return observations_from_values(
        ref.site,
        ref.external_id,
        cast(Mapping[str, object], values),
        AcquisitionPath.CATALOG,
        include_missing=include_missing,
    )


def preview_source_values(identities: Sequence[StoreLink]) -> dict[str, str]:
    """Resolve a new game's selected links against the local catalog only."""
    if not identities or not _catalog_available():
        return {}
    game: dict[str, object] = {"id": 0, "links": identities}
    with database.settings_snapshot(), game_lookup.catalog_read_batch():
        settings = _Eligibility.now()
        refs = sources_for_games_detailed(
            [game], lc_enabled=settings.lc_enabled, lc_plus=settings.lc_plus
        )[0].sources
        withdrawn = game_lookup.unavailable_metadata_sources(
            [(ref.site, ref.external_id) for ref in refs]
        )
        values: dict[str, SourceValues] = {}
        for ref in refs:
            if (ref.site, ref.external_id) in withdrawn:
                continue
            provider = get_provider(ref.site)
            if provider is not None:
                entry = provider.catalog_values([ref]).get(ref.external_id)
                if entry:
                    values[ref.site] = entry
        if not values:
            return {}
        chosen = choose(
            game,
            refs,
            values,
            orders=normalize_field_orders(database.get_setting(FIELD_ORDER_SETTING)),
        )
        tags = merge_game_tags(
            game,
            refs,
            values,
            catalog_on=True,
            tags_enabled=source_tags_enabled(database.get_setting(SOURCE_TAGS_SETTING)),
        )
        return {
            "title": str(chosen.get("title") or ""),
            "developer": str(chosen.get("developer") or ""),
            "engine": str(chosen.get("engine") or ""),
            "coverImage": str(chosen.get("cover_image_path") or ""),
            "rating": str(chosen.get("rating") or ""),
            "tags": str(tags.get("tags") or ""),
        }


def resolve_games(
    game_ids: Sequence[int] | None = None,
    *,
    batch_size: int = BATCH_SIZE,
    force_fields: Mapping[int, frozenset[str]] | None = None,
    snapshot_previous: bool = False,
    background: bool = False,
) -> ResolveResult:
    """Resolve shared metadata fields for the requested games (or all games).

    Reads catalog data read-only outside the write lock, then re-reads each
    batch inside `BEGIN IMMEDIATE` so concurrent user edits are never
    overwritten. Eligibility (sites turned off, LC settings, ignored and
    removed identities) is checked again inside the transaction: a source
    that stopped being eligible meanwhile gives no value. Never sends any
    network request.

    A `background` pass follows something other than the user's action on these
    games (a sync, a new catalog), so its values are no change to upload.
    """
    result = ResolveResult()
    target_ids = _load_target_ids(game_ids)
    if not target_ids:
        return result

    chunk_size = max(1, int(batch_size))
    catalog_on = _catalog_available()
    before = _Eligibility.now()
    tags_enabled = source_tags_enabled(database.get_setting(SOURCE_TAGS_SETTING))

    for offset in range(0, len(target_ids), chunk_size):
        chunk_ids = target_ids[offset : offset + chunk_size]
        # A reset also needs the original values to detect concurrent edits.
        chunk_games = _load_games_with_links(
            chunk_ids, eligibility_only=not force_fields
        )
        if not chunk_games:
            continue

        with database.settings_snapshot(), game_lookup.catalog_read_batch():
            details_by_game = sources_for_games_detailed(
                chunk_games, lc_enabled=before.lc_enabled, lc_plus=before.lc_plus
            )
            sources_by_game = {
                game_id: detail.sources for game_id, detail in details_by_game.items()
            }
            loaded_by_id: dict[int, Mapping[str, object]] = {
                int(str(game["id"])): game for game in chunk_games
            }

            # Fetch catalog values once per provider for the whole chunk, outside
            # any write transaction on wlib.db.
            refs_by_site: dict[str, list[SourceRef]] = {}
            for refs in sources_by_game.values():
                for ref in refs:
                    refs_by_site.setdefault(ref.site, []).append(ref)

            catalog_by_site: dict[str, dict[str, SourceValues]] = {}
            withdrawn: set[tuple[str, str]] = set()
            if catalog_on:
                for site, refs in refs_by_site.items():
                    provider = get_provider(site)
                    if provider is not None:
                        catalog_by_site[site] = provider.catalog_values(refs)

        with resolution_write_lock, closing(database.get_connection()) as conn, conn:
            _ = conn.execute("BEGIN IMMEDIATE")
            fresh_rows = _game_rows(conn, chunk_ids)
            fresh_links = _links_in(conn, list(fresh_rows))
            existing_states = database.get_game_source_states(
                list(fresh_rows), connection=conn
            )
            stored_evidence = read_evidence(list(fresh_rows), connection=conn)
            # Settings changed while the catalog was read: decide again.
            with database.settings_snapshot():
                now = _Eligibility.now()
                # The global field orders as they are at commit time.
                orders = normalize_field_orders(
                    database.get_setting(FIELD_ORDER_SETTING)
                )
                if catalog_on != _catalog_available():
                    # A catalog toggle invalidates the batch, including group links.
                    continue
                owned = _owned_dlsite_worknos()
                if catalog_on:
                    withdrawn = game_lookup.unavailable_metadata_sources(
                        [
                            (ref.site, ref.external_id)
                            for refs in refs_by_site.values()
                            for ref in refs
                        ]
                    )

            for gid, fresh_row in fresh_rows.items():
                linked: dict[str, object] = {
                    **fresh_row,
                    "links": fresh_links.get(gid, []),
                }
                active_refs = sources_by_game.get(gid, [])
                loaded = loaded_by_id.get(gid)
                if now != before or (
                    loaded is not None
                    and _eligibility_key(loaded) != _eligibility_key(linked)
                ):
                    eligible = {
                        ref.key
                        for ref in sources_for_games(
                            [linked], lc_enabled=now.lc_enabled, lc_plus=now.lc_plus
                        ).get(gid, [])
                    }
                    # Only sources read before the transaction can give values.
                    active_refs = [ref for ref in active_refs if ref.key in eligible]
                game_states = existing_states.get(gid, {})
                effective_values: dict[str, SourceValues] = {}
                evidence_by_site: dict[str, dict[str, FieldEvidence]] = {}
                for ref in active_refs:
                    if (ref.site, ref.external_id) in withdrawn:
                        continue
                    # The batch was read under BEGIN IMMEDIATE. Keep this
                    # listing current as seed and catalog writes succeed.
                    listing = {
                        (obs.scope, obs.field): obs
                        for obs in stored_evidence.get(gid, ())
                        if obs.site == ref.site and obs.external_id == ref.external_id
                    }
                    cat_vals: SourceValues | None = None
                    existing = game_states.get(ref.site)
                    same_id = (
                        existing is not None
                        and str(existing.get("external_id") or "") == ref.external_id
                    )
                    stored_vals: Mapping[str, object] = (
                        cast(Mapping[str, object], existing.get("field_values") or {})
                        if same_id and existing is not None
                        else {}
                    )
                    stored_at = (
                        str(existing.get("values_at") or "")
                        if same_id and existing is not None
                        else ""
                    )
                    state_row = existing if same_id else None
                    own_reads = _read_values(ref, owned, state_row)
                    base: SourceValues | None = None

                    if catalog_on:
                        cat_vals = catalog_by_site.get(ref.site, {}).get(
                            ref.external_id
                        )
                        if cat_vals:
                            cat_at = str(cat_vals.get("values_at") or "")
                            merged, merged_at = merge_source_values(
                                stored_vals,
                                stored_at,
                                cat_vals,
                                cat_at,
                                replace_on_newer=not own_reads,
                            )
                            needs_upsert = (
                                not same_id
                                or existing is None
                                or str(existing.get("origin") or "") != ref.origin
                                or merged != stored_vals
                                or merged_at != stored_at
                            )
                            if needs_upsert:
                                database.upsert_game_source_state(
                                    gid,
                                    ref.site,
                                    ref.external_id,
                                    ref.origin,
                                    field_values=merged,
                                    values_at=merged_at,
                                    connection=conn,
                                )
                            # First evidence for this listing: keep what the
                            # projection row knew, so a catalog copy cannot
                            # replace a fresher page read stored before.
                            if stored_vals and not listing:
                                _ = record_observations(
                                    gid,
                                    seed_observations(
                                        ref, stored_vals, stored_at, own_reads=own_reads
                                    ),
                                    connection=conn,
                                    listing=listing,
                                )
                            _ = record_observations(
                                gid,
                                _catalog_observations(
                                    ref, cat_vals, include_missing=False
                                ),
                                connection=conn,
                                listing=listing,
                            )
                            base = cast(
                                SourceValues,
                                cast(object, {**merged, "values_at": merged_at}),
                            )
                        elif stored_vals and own_reads:
                            base = cast(
                                SourceValues,
                                cast(object, {**stored_vals, "values_at": stored_at}),
                            )
                    elif stored_vals and own_reads:
                        # Spec: when the catalog is off/missing/unreadable,
                        # catalog sources give no values and change nothing.
                        base = cast(
                            SourceValues,
                            cast(object, {**stored_vals, "values_at": stored_at}),
                        )
                    paths = allowed_paths(
                        ref,
                        catalog_on=catalog_on,
                        owned=owned,
                        row=state_row,
                        withdrawn=(ref.site, ref.external_id) in withdrawn,
                    )
                    observations = list(listing.values())
                    # A purchase may be newer than the public listing but
                    # no longer accessible. Keep the eligible catalog fallback.
                    if cat_vals and any(obs.path not in paths for obs in observations):
                        observations.extend(_catalog_observations(ref, cat_vals))
                    if not paths or (base is None and not observations):
                        continue
                    values, evidence = overlay_evidence(base, observations, paths)
                    if values is not None:
                        effective_values[ref.site] = values
                        evidence_by_site[ref.site] = evidence

                if catalog_on:
                    # Rows of every identity stay, active or not (an LC
                    # thread keeps its version while LC is off for it).
                    # A turned-off own link keeps its row too (design D7).
                    active_keys = {(ref.site, ref.external_id) for ref in active_refs}
                    active_sites = {ref.site for ref in active_refs}
                    if game_states.keys() - active_sites or any(
                        (obs.site, obs.external_id) not in active_keys
                        for obs in stored_evidence.get(gid, ())
                    ):
                        own = own_listings(linked)
                        kept_sites = active_sites.union(ref.site for ref in own)
                        if game_states.keys() - kept_sites:
                            database.prune_game_source_states(
                                gid, list(kept_sites), connection=conn
                            )
                        # Include inactive own listings and catalog fallbacks.
                        detail = details_by_game.get(gid)
                        kept = active_keys.union(
                            (ref.site, ref.external_id) for ref in own
                        )
                        if detail is not None:
                            kept.update(
                                (ref.site, ref.external_id) for ref in detail.fallback
                            )
                        prune_evidence(gid, kept, connection=conn)

                tag_updates = merge_game_tags(
                    fresh_row,
                    active_refs,
                    effective_values,
                    catalog_on=catalog_on,
                    tags_enabled=tags_enabled,
                )
                if not effective_values and not tag_updates:
                    continue

                updates: dict[str, object] = {}
                if effective_values:
                    decisions, candidates = decide(
                        fresh_row,
                        active_refs,
                        effective_values,
                        evidence=evidence_by_site,
                        orders=orders,
                    )
                    chosen = chosen_values(decisions, candidates)
                    forced = force_fields.get(gid) if force_fields else None
                    if forced and loaded is not None:
                        # A reset cannot authorize overwriting a later edit.
                        forced = frozenset(
                            name
                            for name in forced
                            if loaded.get(name) == fresh_row.get(name)
                        )
                    updates, accepted = apply_choice_detailed(
                        fresh_row, chosen, force_fields=forced
                    )
                    # Only accepted values move their origin (device-local).
                    _ = record_origins(
                        gid, origins_for(decisions, accepted), connection=conn
                    )
                updates.update(tag_updates)
                if not updates:
                    continue

                if snapshot_previous:
                    previous: dict[str, object] = {
                        "primary_source": database.normalize_primary_source(
                            fresh_row.get("primary_source")
                        ),
                        "ignored_sources": database.normalize_ignored_sources(
                            fresh_row.get("ignored_sources")
                        ),
                        BASELINE_COLUMN: fresh_row.get(BASELINE_COLUMN),
                    }
                    for key in updates:
                        if key not in previous:
                            previous[key] = fresh_row.get(key)
                    result.previous_by_game[gid] = previous

                assignments = ", ".join(f"{col} = ?" for col in updates)
                with database.no_sync_change(conn) if background else nullcontext():
                    _ = conn.execute(
                        f"UPDATE games SET {assignments} WHERE id = ?",
                        (*updates.values(), gid),
                    )
                result.changed_ids.append(gid)
                if set(updates) - {BASELINE_COLUMN} - _HIDDEN_TAG_COLUMNS:
                    result.visible_changed_ids.append(gid)

    return result


def effective_source_state(
    game: Mapping[str, object],
    sources: Sequence[SourceRef],
    *,
    catalog: Mapping[str, Mapping[str, SourceValues]] | None = None,
    catalog_on: bool | None = None,
    owned: frozenset[str] | None = None,
) -> tuple[dict[str, SourceValues], dict[str, dict[str, FieldEvidence]]]:
    """Current effective values and their evidence per active source (read-only).

    The same rules as a resolve pass, without writing anything and without
    any network request: catalog values are read from the local catalog.
    A caller that checks many games passes `catalog` (values per site and
    listing id, read in batches), `catalog_on` and `owned` once.
    """
    raw_id = game.get("id")
    gid = int(str(raw_id)) if raw_id is not None else -1
    if catalog_on is None:
        catalog_on = _catalog_available()
    if owned is None:
        owned = _owned_dlsite_worknos()
    stored_states = (
        database.get_game_source_states([gid]).get(gid, {}) if gid > 0 else {}
    )
    stored_evidence = database.get_field_evidence([gid]).get(gid, []) if gid > 0 else []
    withdrawn: set[tuple[str, str]] = (
        game_lookup.unavailable_metadata_sources(
            [(ref.site, ref.external_id) for ref in sources]
        )
        if catalog_on and sources
        else set()
    )
    effective: dict[str, SourceValues] = {}
    evidence_by_site: dict[str, dict[str, FieldEvidence]] = {}
    for ref in sources:
        if (ref.site, ref.external_id) in withdrawn:
            continue
        existing = stored_states.get(ref.site)
        same_id = (
            existing is not None
            and str(existing.get("external_id") or "") == ref.external_id
        )
        state_row = existing if same_id else None
        stored_vals: Mapping[str, object] = (
            cast(Mapping[str, object], existing.get("field_values") or {})
            if same_id and existing is not None
            else {}
        )
        stored_at = (
            str(existing.get("values_at") or "")
            if same_id and existing is not None
            else ""
        )
        own_reads = _read_values(ref, owned, state_row)
        observations = [
            obs
            for obs in stored_evidence
            if obs.site == ref.site and obs.external_id == ref.external_id
        ]
        cat_vals: SourceValues = {}
        if catalog_on and catalog is not None:
            cat_vals = catalog.get(ref.site, {}).get(ref.external_id, {})
        elif catalog_on:
            provider = get_provider(ref.site)
            if provider is not None:
                cat_vals = provider.catalog_values([ref]).get(ref.external_id, {})
        base: SourceValues | None = None
        if cat_vals:
            cat_at = str(cat_vals.get("values_at") or "")
            merged, merged_at = merge_source_values(
                stored_vals,
                stored_at,
                cat_vals,
                cat_at,
                replace_on_newer=not own_reads,
            )
            base = cast(SourceValues, cast(object, {**merged, "values_at": merged_at}))
            if stored_vals and not observations:
                observations = seed_observations(
                    ref, stored_vals, stored_at, own_reads=own_reads
                )
            observations = [*observations, *_catalog_observations(ref, cat_vals)]
        elif stored_vals and (catalog_on or own_reads):
            base = cast(
                SourceValues, cast(object, {**stored_vals, "values_at": stored_at})
            )
        paths = allowed_paths(
            ref,
            catalog_on=catalog_on,
            owned=owned,
            row=state_row,
            withdrawn=(ref.site, ref.external_id) in withdrawn,
        )
        if base is None and not observations:
            continue
        values, evidence = overlay_evidence(base, observations, paths)
        if values is not None:
            effective[ref.site] = values
            evidence_by_site[ref.site] = evidence
    return effective, evidence_by_site


def source_values_for_game(
    game: Mapping[str, object],
    sources: Sequence[SourceRef],
) -> dict[str, SourceValues]:
    """Read current effective `SourceValues` per active source for one game (read-only)."""
    values, _evidence = effective_source_state(game, sources)
    return values


def snapshot_game_undo_fields(
    game: Mapping[str, object],
    fields: Sequence[str] = (),
    *,
    own_lc: SourceRef | None = None,
) -> dict[str, object]:
    """Build a `previous` payload that restores source choices and fields via `update_game`."""
    previous: dict[str, object] = {
        "primary_source": database.normalize_primary_source(game.get("primary_source")),
        "ignored_sources": database.normalize_ignored_sources(
            game.get("ignored_sources")
        ),
        # None restores "never chosen".
        database.SOURCE_LISTINGS_COLUMN: (
            database.normalize_source_listings(
                game.get(database.SOURCE_LISTINGS_COLUMN)
            )
            if database.source_listings_chosen(
                game.get(database.SOURCE_LISTINGS_COLUMN)
            )
            else None
        ),
        BASELINE_COLUMN: game.get(BASELINE_COLUMN),
    }
    if own_lc is not None:
        previous["lc_mode"] = lewdcorner.mode_for_write(
            own_lc.url, not source_in_use(game, own_lc, off=())
        )
    keys = (
        set(fields)
        | set(RESOLVED_FIELDS)
        | {"rating_count", "rating_updated_at", "tags", *_HIDDEN_TAG_COLUMNS}
    )
    for key in keys - {database.SOURCE_LISTINGS_COLUMN}:
        if key in game:
            value = game.get(key)
            if isinstance(value, str) and key == "ignored_sources":
                previous[key] = json.loads(value or "[]")
            else:
                previous[key] = value
    return previous


@final
class SourceResolveService:
    """Coalescing background worker that resolves multi-source game fields."""

    def __init__(
        self,
        *,
        on_change: Callable[[list[int]], None] | None = None,
        batch_size: int = BATCH_SIZE,
    ) -> None:
        self._on_change = on_change
        self._batch_size = max(1, int(batch_size))
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._pending_all = False
        self._pending_ids: set[int] = set()
        self._pending_callbacks: list[Callable[[], None]] = []
        self._running = False
        self._worker_active = False
        self._closed = False
        self._pending_db_path = ""
        self._thread: threading.Thread | None = None

    def enqueue(
        self,
        game_ids: Sequence[int] | None = None,
        *,
        on_done: Callable[[], None] | None = None,
    ) -> None:
        """Schedule games for background resolution; `None` means all games."""
        should_start = False
        with self._cond:
            if self._closed:
                return
            self._pending_db_path = database.DB_PATH
            if game_ids is None:
                self._pending_all = True
                self._pending_ids.clear()
            else:
                ids = [int(gid) for gid in game_ids]
                if not ids and on_done is None:
                    return
                if not self._pending_all:
                    self._pending_ids.update(ids)
            if on_done is not None:
                self._pending_callbacks.append(on_done)
            if not self._worker_active:
                self._worker_active = True
                should_start = True
            self._cond.notify_all()
        if should_start:
            thread = threading.Thread(target=self._worker, daemon=True)
            with self._cond:
                self._thread = thread
            thread.start()

    def resolve_now(
        self,
        game_ids: Sequence[int] | None = None,
        *,
        force_fields: Mapping[int, frozenset[str]] | None = None,
        snapshot_previous: bool = False,
    ) -> ResolveResult:
        """Run a resolve pass synchronously on the caller's thread."""
        return resolve_games(
            game_ids,
            batch_size=self._batch_size,
            force_fields=force_fields,
            snapshot_previous=snapshot_previous,
        )

    def wait_idle(self, timeout: float = 10.0) -> bool:
        """Wait until all queued resolve passes finish; returns True when idle."""
        with self._cond:
            return self._cond.wait_for(
                lambda: (
                    not self._running
                    and not self._pending_all
                    and not self._pending_ids
                    and not self._pending_callbacks
                ),
                timeout=timeout,
            )

    def shutdown(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()
            thread = self._thread
        is_alive = getattr(thread, "is_alive", None)
        if thread is not None and callable(is_alive) and is_alive():
            thread.join(timeout=2.0)

    def _worker(self) -> None:
        try:
            while True:
                with self._cond:
                    if self._closed or (
                        not self._pending_all
                        and not self._pending_ids
                        and not self._pending_callbacks
                    ):
                        self._worker_active = False
                        self._cond.notify_all()
                        return
                    run_all = self._pending_all
                    batch_ids: list[int] | None = (
                        None if run_all else sorted(self._pending_ids)
                    )
                    callbacks = list(self._pending_callbacks)
                    target_db_path = self._pending_db_path
                    self._pending_all = False
                    self._pending_ids.clear()
                    self._pending_callbacks.clear()
                    self._running = True

                try:
                    if target_db_path and database.DB_PATH != target_db_path:
                        continue
                    if run_all or batch_ids:
                        result = resolve_games(
                            batch_ids, batch_size=self._batch_size, background=True
                        )
                        if result.visible_changed_ids and self._on_change is not None:
                            try:
                                self._on_change(result.visible_changed_ids)
                            except Exception as exc:
                                print(f"[wLib] Source resolve notify failed: {exc}")
                    for callback in callbacks:
                        try:
                            callback()
                        except Exception as exc:
                            print(f"[wLib] Source resolve callback failed: {exc}")
                except Exception as exc:
                    print(f"[wLib] Source resolve failed: {exc}")
                finally:
                    with self._cond:
                        self._running = False
                        self._cond.notify_all()
        finally:
            with self._cond:
                self._worker_active = False
                self._running = False
                self._cond.notify_all()

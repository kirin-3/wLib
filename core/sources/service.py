# SPDX-License-Identifier: GPL-3.0-or-later
"""Background coalescing resolver service for multi-source game metadata (design D6)."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast, final

from core import database, lewdcorner
from core.catalog import CATALOG_FILE
from core.metadata_locks import is_field_locked
from core.sources.base import RESOLVED_FIELDS, Capability, SourceRef, SourceValues
from core.sources.game_sources import sources_for_games
from core.sources.identity import (
    game_identities,
    has_identity,
    source_in_use,
    uses_source,
)
from core.sources.registry import get_provider
from core.sources.resolve import (
    apply_choice,
    choose,
    merge_source_values,
)
from core.source_tags import (
    OTHER_SITES,
    SETTING as SOURCE_TAGS_SETTING,
    SOURCE_TAGS_COLUMN,
    encode_source_tags,
    join_tags,
    last_lists,
    merge_source_tags,
    normalize_source_tags,
    setting_enabled as source_tags_enabled,
    split_tags,
)
from core.store_links import StoreLink
from core.thread_details import BASELINE_COLUMN

BATCH_SIZE = 200
_PAGE_SITES = frozenset({"f95", "lc"})


def _read_values(
    ref: SourceRef, owned: frozenset[str], row: Mapping[str, object] | None = None
) -> bool:
    """Whether the row holds values wLib read itself, kept with the catalog off.

    F95 and LC page reads, DLsite works the signed-in account owns (the
    purchase read gives their values, design D3), and sources of a provider
    with `live_values` that an update check read live (`live_at`).
    """
    if ref.site in _PAGE_SITES or (
        ref.site == "dlsite" and ref.external_id.upper() in owned
    ):
        return True
    provider = get_provider(ref.site)
    return (
        row is not None
        and bool(str(row.get("live_at") or ""))
        and provider is not None
        and Capability.LIVE_VALUES in provider.capabilities
    )


def _owned_dlsite_worknos() -> frozenset[str]:
    try:
        return frozenset(database.get_dlsite_purchases())
    except Exception:
        return frozenset()


# Columns a tag merge writes that the library does not show.
_HIDDEN_TAG_COLUMNS = frozenset({SOURCE_TAGS_COLUMN, "user_f95_tags"})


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


def _load_games_with_links(
    ids: Sequence[int],
) -> list[dict[str, object]]:
    if not ids:
        return []
    marks = ",".join("?" for _ in ids)
    with closing(database.get_connection()) as conn:
        conn.row_factory = sqlite3.Row
        _ = conn.execute("BEGIN")
        try:
            game_rows = cast(
                list[sqlite3.Row],
                conn.execute(
                    f"SELECT * FROM games WHERE id IN ({marks}) ORDER BY id", ids
                ).fetchall(),
            )
            link_rows = cast(
                list[tuple[int, str, str, str]],
                conn.execute(
                    f"SELECT game_id, source, external_id, url FROM game_links WHERE game_id IN ({marks}) ORDER BY id",
                    ids,
                ).fetchall(),
            )
        finally:
            conn.rollback()
    links_by_game: dict[int, list[StoreLink]] = {}
    for gid, source, external_id, url in link_rows:
        links_by_game.setdefault(gid, []).append(
            {"source": source, "id": external_id, "url": url}
        )
    games: list[dict[str, object]] = []
    for row in game_rows:
        entry = {str(key): cast(object, row[key]) for key in row.keys()}
        gid = int(str(entry["id"]))
        entry["links"] = links_by_game.get(gid, [])
        games.append(entry)
    return games


def merge_game_tags(
    row: Mapping[str, object],
    active_refs: Sequence[SourceRef],
    values: Mapping[str, SourceValues],
    *,
    catalog_on: bool,
    tags_enabled: bool,
) -> dict[str, object]:
    """Column updates that merge the LC, DLsite and VNDB tags of one game.

    Each of these sources gives its tag list when it is an active source with
    tags. A source with a last list that is no longer a source gives an empty
    list: with the catalog on (it left the game or its group), or for LC when
    LC is off for the game. With the setting off every last list becomes
    empty. F95 tags keep their own triggers (`f95-tag-refresh`).
    """
    if is_field_locked(row, "tags"):
        return {}
    last = last_lists(row.get("f95_tags"), row.get(SOURCE_TAGS_COLUMN))
    active_sites = {ref.site for ref in active_refs}
    answers: dict[str, list[str]] = {}
    for site in OTHER_SITES:
        if not tags_enabled:
            if last[site] is not None:
                answers[site] = []
        elif site in active_sites:
            tags = values.get(site, {}).get("tags")
            if isinstance(tags, list):
                answers[site] = tags
        elif last[site] is not None and (
            catalog_on
            or (site == "lc" and has_identity(row, "lc") and not uses_source(row, "lc"))
        ):
            answers[site] = []
    if not answers:
        return {}
    stored_tags = split_tags(row.get("tags")) or []
    stored_kept = split_tags(row.get("user_f95_tags")) or []
    merged = merge_source_tags(
        stored_tags,
        last,
        answers,
        bool(row.get("tags_user_edited")),
        stored_kept,
    )
    updates: dict[str, object] = {}
    if join_tags(merged.tags) != join_tags(stored_tags):
        updates["tags"] = join_tags(merged.tags)
    lists = encode_source_tags({site: merged.last[site] for site in OTHER_SITES})
    if lists != normalize_source_tags(row.get(SOURCE_TAGS_COLUMN)):
        updates[SOURCE_TAGS_COLUMN] = lists
    if join_tags(merged.kept) != join_tags(stored_kept):
        updates["user_f95_tags"] = join_tags(merged.kept)
    return updates


def resolve_games(
    game_ids: Sequence[int] | None = None,
    *,
    batch_size: int = BATCH_SIZE,
    force_fields: Mapping[int, frozenset[str]] | None = None,
    snapshot_previous: bool = False,
) -> ResolveResult:
    """Resolve shared metadata fields for the requested games (or all games).

    Reads catalog data read-only outside the write lock, then re-reads each
    batch inside `BEGIN IMMEDIATE` so concurrent user edits are never overwritten.
    Never sends any network request.
    """
    result = ResolveResult()
    target_ids = _load_target_ids(game_ids)
    if not target_ids:
        return result

    chunk_size = max(1, int(batch_size))
    catalog_on = _catalog_available()
    owned = _owned_dlsite_worknos()
    lc_enabled = lewdcorner.setting_enabled(database.get_setting("lc_enabled"))
    lc_plus = database.lc_plus_effective()
    tags_enabled = source_tags_enabled(database.get_setting(SOURCE_TAGS_SETTING))

    for offset in range(0, len(target_ids), chunk_size):
        chunk_ids = target_ids[offset : offset + chunk_size]
        chunk_games = _load_games_with_links(chunk_ids)
        if not chunk_games:
            continue

        sources_by_game = sources_for_games(
            chunk_games, lc_enabled=lc_enabled, lc_plus=lc_plus
        )
        links_by_id: dict[int, object] = {
            int(str(game["id"])): game.get("links") for game in chunk_games
        }

        # Fetch catalog values once per provider for the whole chunk, outside
        # any write transaction on wlib.db.
        refs_by_site: dict[str, list[SourceRef]] = {}
        for refs in sources_by_game.values():
            for ref in refs:
                refs_by_site.setdefault(ref.site, []).append(ref)

        catalog_by_site: dict[str, dict[str, SourceValues]] = {}
        if catalog_on:
            for site, refs in refs_by_site.items():
                provider = get_provider(site)
                if provider is not None:
                    catalog_by_site[site] = provider.catalog_values(refs)

        marks = ",".join("?" for _ in chunk_ids)
        with closing(database.get_connection()) as conn, conn:
            conn.row_factory = sqlite3.Row
            _ = conn.execute("BEGIN IMMEDIATE")
            fresh_rows = {
                int(str(cast(object, row["id"]))): {
                    str(key): cast(object, row[key]) for key in row.keys()
                }
                for row in cast(
                    list[sqlite3.Row],
                    conn.execute(
                        f"SELECT * FROM games WHERE id IN ({marks})", chunk_ids
                    ).fetchall(),
                )
            }
            existing_states = database.get_game_source_states(
                list(fresh_rows), connection=conn
            )

            for gid, fresh_row in fresh_rows.items():
                active_refs = sources_by_game.get(gid, [])
                game_states = existing_states.get(gid, {})
                effective_values: dict[str, SourceValues] = {}

                for ref in active_refs:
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
                                replace_on_newer=not _read_values(
                                    ref, owned, existing if same_id else None
                                ),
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
                            effective_values[ref.site] = cast(
                                SourceValues,
                                cast(object, {**merged, "values_at": merged_at}),
                            )
                        elif stored_vals and _read_values(
                            ref, owned, existing if same_id else None
                        ):
                            effective_values[ref.site] = cast(
                                SourceValues,
                                cast(object, {**stored_vals, "values_at": stored_at}),
                            )
                    else:
                        # Spec: when the catalog is off/missing/unreadable,
                        # catalog sources give no values and change nothing.
                        if stored_vals and _read_values(
                            ref, owned, existing if same_id else None
                        ):
                            effective_values[ref.site] = cast(
                                SourceValues,
                                cast(object, {**stored_vals, "values_at": stored_at}),
                            )

                if catalog_on:
                    # Rows of every identity stay, active or not (an LC
                    # thread keeps its version while LC is off for it).
                    # `fresh_row` has no links; the loaded game has them, so
                    # a turned-off own link keeps its row too (design D7).
                    linked: dict[str, object] = {
                        **fresh_row,
                        "links": links_by_id.get(gid),
                    }
                    kept_sites = [
                        *(ref.site for ref in active_refs),
                        *(ref.site for ref in game_identities(linked)),
                    ]
                    if set(game_states) - set(kept_sites):
                        database.prune_game_source_states(
                            gid, kept_sites, connection=conn
                        )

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
                    chosen = choose(fresh_row, active_refs, effective_values)
                    forced = force_fields.get(gid) if force_fields else None
                    updates = apply_choice(fresh_row, chosen, force_fields=forced)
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
                _ = conn.execute(
                    f"UPDATE games SET {assignments} WHERE id = ?",
                    (*updates.values(), gid),
                )
                result.changed_ids.append(gid)
                if set(updates) - {BASELINE_COLUMN} - _HIDDEN_TAG_COLUMNS:
                    result.visible_changed_ids.append(gid)

    return result


def source_values_for_game(
    game: Mapping[str, object],
    sources: Sequence[SourceRef],
) -> dict[str, SourceValues]:
    """Read current effective `SourceValues` per active source for one game (read-only)."""
    raw_id = game.get("id")
    gid = int(str(raw_id)) if raw_id is not None else -1
    catalog_on = _catalog_available()
    owned = _owned_dlsite_worknos()
    stored_states = (
        database.get_game_source_states([gid]).get(gid, {}) if gid > 0 else {}
    )
    effective: dict[str, SourceValues] = {}
    for ref in sources:
        existing = stored_states.get(ref.site)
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
        cat_vals: SourceValues = {}
        if catalog_on:
            provider = get_provider(ref.site)
            if provider is not None:
                cat_vals = provider.catalog_values([ref]).get(ref.external_id, {})
        if cat_vals:
            cat_at = str(cat_vals.get("values_at") or "")
            merged, merged_at = merge_source_values(
                stored_vals,
                stored_at,
                cat_vals,
                cat_at,
                replace_on_newer=not _read_values(
                    ref, owned, existing if same_id else None
                ),
            )
            effective[ref.site] = cast(
                SourceValues, cast(object, {**merged, "values_at": merged_at})
            )
        elif stored_vals and (
            catalog_on or _read_values(ref, owned, existing if same_id else None)
        ):
            effective[ref.site] = cast(
                SourceValues, cast(object, {**stored_vals, "values_at": stored_at})
            )
    return effective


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
    for key in keys:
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
                        result = resolve_games(batch_ids, batch_size=self._batch_size)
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

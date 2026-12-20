# SPDX-License-Identifier: GPL-3.0-or-later
"""Read and write per-field source evidence and applied origins.

Both tables are device-local and additive (docs/database.md): never exported,
synced or backed up, and no sync trigger watches them, so writing them never
moves the library's sync time. Older wLib versions ignore them.

- `source_field_evidence` keeps the current (freshest) observation per game,
  provider, listing, scope and field.
- `game_field_origins` keeps, per game and field, where the last accepted
  value came from and why. A field with no row has an unknown origin.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from typing import cast

from core.field_evidence import FieldOrigin as FieldOrigin
from core.field_evidence import Observation
from core.sources.evidence import newer_than
from core.sources.fields import AcquisitionPath, Availability

EVIDENCE_TABLE = "source_field_evidence"
ORIGINS_TABLE = "game_field_origins"

SCHEMA_STATEMENTS: tuple[str, ...] = (
    f"""
    CREATE TABLE IF NOT EXISTS {EVIDENCE_TABLE} (
        game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
        source TEXT NOT NULL,
        external_id TEXT NOT NULL,
        scope TEXT NOT NULL DEFAULT '',
        field TEXT NOT NULL,
        path TEXT NOT NULL,
        observed_at TEXT NOT NULL DEFAULT '',
        value TEXT NOT NULL DEFAULT '',
        availability TEXT NOT NULL DEFAULT 'usable',
        PRIMARY KEY (game_id, source, external_id, scope, field)
    )
    """,
    f"""
    CREATE TABLE IF NOT EXISTS {ORIGINS_TABLE} (
        game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
        field TEXT NOT NULL,
        source TEXT NOT NULL,
        external_id TEXT NOT NULL,
        scope TEXT NOT NULL DEFAULT '',
        path TEXT NOT NULL,
        observed_at TEXT NOT NULL DEFAULT '',
        reason TEXT NOT NULL,
        value TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (game_id, field)
    )
    """,
)


def create_tables(cursor: sqlite3.Cursor) -> None:
    """Create both tables; safe to run again (`_migrate_schema`)."""
    for statement in SCHEMA_STATEMENTS:
        _ = cursor.execute(statement)


def _chunks(ids: Sequence[int]) -> Iterable[list[int]]:
    unique = sorted({int(gid) for gid in ids})
    for offset in range(0, len(unique), 500):
        yield unique[offset : offset + 500]


def read_evidence(
    game_ids: Sequence[int], *, connection: sqlite3.Connection
) -> dict[int, list[Observation]]:
    """Stored observations by game id (every listing, scope and field)."""
    from core.sources.evidence import decode_value

    result: dict[int, list[Observation]] = {int(gid): [] for gid in game_ids}
    for chunk in _chunks(game_ids):
        marks = ",".join("?" for _ in chunk)
        rows = cast(
            list[tuple[int, str, str, str, str, str, str, str, str]],
            connection.execute(
                "SELECT game_id, source, external_id, scope, field, path, "
                + "observed_at, value, availability "
                + f"FROM {EVIDENCE_TABLE} WHERE game_id IN ({marks})",
                chunk,
            ).fetchall(),
        )
        for gid, site, ext, scope, name, path, at, raw, availability in rows:
            value, count = decode_value(name, raw)
            try:
                acquired = AcquisitionPath(path)
            except ValueError:
                acquired = AcquisitionPath.UNKNOWN
            try:
                state = Availability(availability)
            except ValueError:
                state = Availability.UNAVAILABLE
            result.setdefault(gid, []).append(
                Observation(site, ext, name, acquired, at, value, count, state, scope)
            )
    return result


def record_observations(
    game_id: int,
    observations: Iterable[Observation],
    *,
    connection: sqlite3.Connection,
    listing: dict[tuple[str, str], Observation] | None = None,
) -> int:
    """Keep each usable observation that is fresher than the stored one.

    When supplied, listing is the complete (scope, field) index for this
    one game and listing, loaded in this write transaction. Keep it in sync.
    Missing, unsupported or failed reads never erase a stored observation.
    Returns the number of rows written (0 when nothing changed).
    """
    written = 0
    for obs in observations:
        if not obs.usable:
            continue
        key = (obs.scope, obs.field)
        if listing is not None:
            previous = listing.get(key)
            if previous == obs:
                continue
            stored = (
                None
                if previous is None
                else (
                    str(previous.path),
                    previous.observed_at,
                    previous.encoded_value(),
                    str(previous.availability),
                )
            )
        else:
            stored = cast(
                tuple[str, str, str, str] | None,
                connection.execute(
                    f"SELECT path, observed_at, value, availability FROM {EVIDENCE_TABLE} "
                    + "WHERE game_id = ? AND source = ? AND external_id = ? "
                    + "AND scope = ? AND field = ?",
                    (game_id, obs.site, obs.external_id, obs.scope, obs.field),
                ).fetchone(),
            )
        encoded = obs.encoded_value()
        if stored is not None:
            path, at, value, availability = stored
            if (
                path == str(obs.path)
                and at == obs.observed_at
                and value == encoded
                and availability == str(obs.availability)
            ):
                continue
            if availability == str(Availability.USABLE) and not newer_than(
                obs.observed_at, str(obs.path), at, path
            ):
                continue
            if (
                obs.field == "rating"
                and availability == str(Availability.USABLE)
                and _same_rating_without_count(obs, value)
            ):
                # A newer read of the same listing with the same rating and
                # no review count keeps the known count.
                continue
        _ = connection.execute(
            f"INSERT INTO {EVIDENCE_TABLE} (game_id, source, external_id, scope, "
            + "field, path, observed_at, value, availability) "
            + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            + "ON CONFLICT (game_id, source, external_id, scope, field) DO UPDATE SET "
            + "path = excluded.path, observed_at = excluded.observed_at, "
            + "value = excluded.value, availability = excluded.availability",
            (
                game_id,
                obs.site,
                obs.external_id,
                obs.scope,
                obs.field,
                str(obs.path),
                obs.observed_at,
                encoded,
                str(obs.availability),
            ),
        )
        if listing is not None:
            listing[key] = obs
        written += 1
    return written


def _same_rating_without_count(obs: Observation, stored_value: str) -> bool:
    from core.sources.evidence import decode_value, rating_tenths

    if obs.rating_count is not None:
        return False
    stored_rating, stored_count = decode_value("rating", stored_value)
    new_tenths = rating_tenths(obs.value)
    return (
        stored_count is not None
        and new_tenths is not None
        and new_tenths == rating_tenths(stored_rating)
    )


def prune_evidence(
    game_id: int,
    kept: Iterable[tuple[str, str]],
    *,
    connection: sqlite3.Connection,
) -> None:
    """Remove the evidence of listings no longer on the game (retention)."""
    keep = {(site, external_id) for site, external_id in kept}
    rows = cast(
        list[tuple[str, str]],
        connection.execute(
            f"SELECT DISTINCT source, external_id FROM {EVIDENCE_TABLE} WHERE game_id = ?",
            (game_id,),
        ).fetchall(),
    )
    for site, external_id in rows:
        if (site, external_id) not in keep:
            _ = connection.execute(
                f"DELETE FROM {EVIDENCE_TABLE} WHERE game_id = ? AND source = ? "
                + "AND external_id = ?",
                (game_id, site, external_id),
            )


def read_origins(
    game_ids: Sequence[int], *, connection: sqlite3.Connection
) -> dict[int, dict[str, FieldOrigin]]:
    """Applied origins by game id and field."""
    result: dict[int, dict[str, FieldOrigin]] = {int(gid): {} for gid in game_ids}
    for chunk in _chunks(game_ids):
        marks = ",".join("?" for _ in chunk)
        rows = cast(
            list[tuple[int, str, str, str, str, str, str, str, str]],
            connection.execute(
                "SELECT game_id, field, source, external_id, scope, path, "
                + "observed_at, reason, value "
                + f"FROM {ORIGINS_TABLE} WHERE game_id IN ({marks})",
                chunk,
            ).fetchall(),
        )
        for gid, name, site, ext, scope, path, at, reason, value in rows:
            result.setdefault(gid, {})[name] = FieldOrigin(
                name, site, ext, path, at, reason, value, scope
            )
    return result


def record_origins(
    game_id: int,
    origins: Mapping[str, FieldOrigin],
    *,
    connection: sqlite3.Connection,
) -> int:
    """Store the origins of newly accepted values; unchanged rows are not rewritten."""
    if not origins:
        return 0
    stored = read_origins([game_id], connection=connection).get(game_id, {})
    written = 0
    for name, origin in origins.items():
        if stored.get(name) == origin:
            continue
        _ = connection.execute(
            f"INSERT INTO {ORIGINS_TABLE} (game_id, field, source, external_id, "
            + "scope, path, observed_at, reason, value) "
            + "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            + "ON CONFLICT (game_id, field) DO UPDATE SET source = excluded.source, "
            + "external_id = excluded.external_id, scope = excluded.scope, "
            + "path = excluded.path, observed_at = excluded.observed_at, "
            + "reason = excluded.reason, value = excluded.value",
            (
                game_id,
                name,
                origin.site,
                origin.external_id,
                origin.scope,
                origin.path,
                origin.observed_at,
                origin.reason,
                origin.value,
            ),
        )
        written += 1
    return written

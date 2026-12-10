# SPDX-License-Identifier: GPL-3.0-or-later
"""Read and write provider state using the caller's SQLite connection."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from typing import cast


def get_game_source_states(
    game_ids: Sequence[int],
    *,
    connection: sqlite3.Connection,
) -> dict[int, dict[str, dict[str, object]]]:
    """Read `game_source_state` rows grouped as `{game_id: {source: row}}`."""
    unique_ids = sorted({int(gid) for gid in game_ids})
    result: dict[int, dict[str, dict[str, object]]] = {gid: {} for gid in unique_ids}
    if not unique_ids:
        return result
    for offset in range(0, len(unique_ids), 500):
        chunk = unique_ids[offset : offset + 500]
        marks = ",".join("?" for _ in chunk)
        rows = cast(
            list[tuple[int, str, str, str, str, str, str, str, str, str, str]],
            connection.execute(
                "SELECT game_id, source, external_id, origin, field_values, values_at, "
                + "latest_version, latest_at, dev_status, status_at, live_at "
                + f"FROM game_source_state WHERE game_id IN ({marks})",
                chunk,
            ).fetchall(),
        )
        for (
            gid,
            source,
            external_id,
            origin,
            raw_values,
            values_at,
            latest_version,
            latest_at,
            dev_status,
            status_at,
            live_at,
        ) in rows:
            parsed: dict[str, object] = {}
            try:
                decoded = cast(object, json.loads(raw_values or "{}"))
                if isinstance(decoded, dict):
                    parsed = {
                        str(k): v
                        for k, v in cast(dict[object, object], decoded).items()
                    }
            except ValueError:
                parsed = {}
            result.setdefault(gid, {})[source] = {
                "game_id": gid,
                "source": source,
                "external_id": external_id,
                "origin": origin,
                "field_values": parsed,
                "values_at": values_at or "",
                "latest_version": latest_version or "",
                "latest_at": latest_at or "",
                "dev_status": dev_status or "",
                "status_at": status_at or "",
                "live_at": live_at or "",
            }
    return result


def upsert_game_source_state(
    game_id: int,
    source: str,
    external_id: str,
    origin: str,
    *,
    field_values: Mapping[str, object] | None = None,
    values_at: str | None = None,
    latest_version: str | None = None,
    latest_at: str | None = None,
    dev_status: str | None = None,
    status_at: str | None = None,
    live_at: str | None = None,
    connection: sqlite3.Connection,
) -> None:
    """Insert or update one device-local `game_source_state` row.

    A value left as None keeps the stored one; a new external id starts
    from empty values.
    """
    existing = cast(
        tuple[str, str, str, str, str, str, str, str] | None,
        connection.execute(
            "SELECT external_id, field_values, values_at, latest_version, latest_at, "
            + "dev_status, status_at, live_at "
            + "FROM game_source_state WHERE game_id = ? AND source = ?",
            (game_id, source),
        ).fetchone(),
    )
    if existing is not None and existing[0] == external_id:
        stored_values_json = existing[1]
        stored_values_at = existing[2]
        stored_latest_version = existing[3]
        stored_latest_at = existing[4]
        stored_dev_status = existing[5]
        stored_status_at = existing[6]
        stored_live_at = existing[7]
    else:
        stored_values_json = "{}"
        stored_values_at = ""
        stored_latest_version = ""
        stored_latest_at = ""
        stored_dev_status = ""
        stored_status_at = ""
        stored_live_at = ""

    next_values_json = (
        json.dumps(dict(field_values), ensure_ascii=False)
        if field_values is not None
        else stored_values_json
    )
    next_values_at = values_at if values_at is not None else stored_values_at
    next_latest_version = (
        latest_version if latest_version is not None else stored_latest_version
    )
    next_latest_at = latest_at if latest_at is not None else stored_latest_at
    next_dev_status = dev_status if dev_status is not None else stored_dev_status
    next_status_at = status_at if status_at is not None else stored_status_at
    next_live_at = live_at if live_at is not None else stored_live_at

    _ = connection.execute(
        """
        INSERT INTO game_source_state
            (game_id, source, external_id, origin, field_values, values_at,
             latest_version, latest_at, dev_status, status_at, live_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(game_id, source) DO UPDATE SET
            external_id = excluded.external_id,
            origin = excluded.origin,
            field_values = excluded.field_values,
            values_at = excluded.values_at,
            latest_version = excluded.latest_version,
            latest_at = excluded.latest_at,
            dev_status = excluded.dev_status,
            status_at = excluded.status_at,
            live_at = excluded.live_at
        """,
        (
            game_id,
            source,
            external_id,
            origin,
            next_values_json,
            next_values_at,
            next_latest_version,
            next_latest_at,
            next_dev_status,
            next_status_at,
            next_live_at,
        ),
    )

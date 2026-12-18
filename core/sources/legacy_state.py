# SPDX-License-Identifier: GPL-3.0-or-later
"""The F95 and LC state rows that the legacy `games` columns describe.

Kept apart from `core/sources/state.py` so `core/database.py` can call the
reconcile without importing the provider registry: this module needs only
the F95 and LC URL readers. See `state.py` for the rules.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping, Sequence

from core import f95zone, lewdcorner
from core.source_choices import sites_off
from core.sources.base import DEV_STATUSES, THREAD_COLUMNS, DevStatus, SourceRef
from core.sources.identity import source_in_use

# The game columns the rules here read.
_GAME_COLUMNS = (
    "id",
    "f95_url",
    "lc_url",
    "lc_mode",
    "f95_latest_version",
    "f95_latest_at",
    "lc_latest_version",
    "lc_latest_at",
    "latest_version",
    "latest_site",
    "thread_completed",
    "thread_onhold",
    "thread_abandoned",
    "thread_states_at",
    "lc_thread_completed",
    "lc_thread_completed_at",
    # Own links turned off for the game (design D7).
    "ignored_sources",
)
_STATE_KEYS = ("latest_version", "latest_at", "dev_status", "status_at")

type StateRow = Mapping[str, object]


def text(value: object) -> str:
    return value if isinstance(value, str) else ("" if value is None else str(value))


def _flag(value: object) -> bool:
    return value is not None and value not in (0, "0", "", False)


def status_from_flags(game: Mapping[str, object]) -> DevStatus:
    """The dev status the thread flags give: Completed, then Abandoned, then On Hold."""
    if _flag(game.get("thread_completed")):
        return "completed"
    if _flag(game.get("thread_abandoned")):
        return "abandoned"
    if _flag(game.get("thread_onhold")):
        return "onhold"
    return ""


def coerce_dev_status(value: object) -> DevStatus:
    wanted = text(value).strip().lower()
    for status in DEV_STATUSES:
        if status == wanted:
            return status
    return ""


# Stored thread URLs are normalized on write; reading their id without URL
# parsing keeps the start-up reconcile of a large library fast. Anything else
# goes through the provider, which gives the same id for these forms.
_STORED_THREAD_URL = {
    "f95": re.compile(r"https://f95zone\.to/threads/(?:[^/?#]+\.)?(\d+)/"),
    "lc": re.compile(r"https://lewdcorner\.com/threads/(?:[^/?#]+\.)?([1-9]\d{0,17})/"),
}


def thread_id(game: Mapping[str, object], site: str) -> str:
    """The F95 or LC thread id of the game's stored URL, as the provider reads it."""
    raw = game.get(THREAD_COLUMNS[site])
    if not isinstance(raw, str) or not raw.strip():
        return ""
    if match := _STORED_THREAD_URL[site].fullmatch(raw):
        return match[1]
    if site == "lc":
        return lewdcorner.extract_thread_id(raw)
    # The same reading as `F95Provider.identify()`.
    normalized = f95zone.normalize_thread_url(raw)
    if not normalized.startswith("https://f95zone.to/threads/"):
        return ""
    return f95zone.extract_thread_id(normalized)


def legacy_site_state(
    game: Mapping[str, object], site: str, row: StateRow | None = None
) -> dict[str, str] | None:
    """The F95 or LC state row the legacy columns describe, or None.

    None when the game has no identity on `site`. The thread flags
    (`thread_completed`, `thread_abandoned`, `thread_onhold`, in that order)
    are the status of the site that decides them: F95 when the game uses its
    F95 thread, else LC. For a game on both sites the legacy columns hold
    only the LC Completed flag, so the LC row keeps its own On Hold or
    Abandoned status unless that flag says Completed.
    `core.sources.state.legacy_from_rows()` reads these rows back to the same
    columns.
    """
    off = sites_off()
    f95_id = thread_id(game, "f95")
    external_id = f95_id if site == "f95" else thread_id(game, site)
    if not external_id:
        return None
    return _site_state(game, site, external_id, row, _uses_f95(game, f95_id, off), off)


def _uses_f95(game: Mapping[str, object], f95_id: str, off: frozenset[str]) -> bool:
    return bool(f95_id) and source_in_use(
        game, SourceRef("f95", f95_id, text(game.get(THREAD_COLUMNS["f95"]))), off=off
    )


def _site_state(
    game: Mapping[str, object],
    site: str,
    external_id: str,
    row: StateRow | None,
    f95_on: bool,
    off: frozenset[str],
) -> dict[str, str]:
    same_thread = row is not None and text(row.get("external_id")) == external_id
    if site == "f95":
        state = {
            "external_id": external_id,
            "latest_version": text(game.get("f95_latest_version")),
            "latest_at": text(game.get("f95_latest_at")),
            "dev_status": status_from_flags(game),
            "status_at": text(game.get("thread_states_at")),
        }
        if not f95_on:
            # F95 is turned off in Settings: the flags are LC's status, and
            # the F95 row keeps its own until F95 is used again.
            state["dev_status"] = (
                coerce_dev_status(row.get("dev_status")) if same_thread and row else ""
            )
            state["status_at"] = (
                text(row.get("status_at")) if same_thread and row else ""
            )
        return state
    state = {
        "external_id": external_id,
        "latest_version": text(game.get("lc_latest_version")),
        "latest_at": text(game.get("lc_latest_at")),
    }
    if not f95_on:
        lc_on = source_in_use(
            game,
            SourceRef("lc", external_id, text(game.get(THREAD_COLUMNS["lc"]))),
            off=off,
        )
        # LC decides the thread flags of an LC-only game; they are its status
        # (its LC Completed flag is not read back for it).
        state["dev_status"] = status_from_flags(game)
        state["status_at"] = text(game.get("thread_states_at"))
        if not lc_on and same_thread and row is not None and not state["status_at"]:
            if not state["dev_status"]:
                state["dev_status"] = coerce_dev_status(row.get("dev_status"))
                state["status_at"] = text(row.get("status_at"))
    elif _flag(game.get("lc_thread_completed")):
        state["dev_status"] = "completed"
        state["status_at"] = text(game.get("lc_thread_completed_at"))
    else:
        kept = coerce_dev_status(row.get("dev_status")) if same_thread and row else ""
        if kept == "completed":
            kept = ""
        state["dev_status"] = kept
        state["status_at"] = text(row.get("status_at")) if same_thread and row else ""
    return state


def read_games(
    connection: sqlite3.Connection, game_ids: Sequence[int] | None
) -> list[dict[str, object]]:
    columns = ", ".join(_GAME_COLUMNS)
    raw: list[Sequence[object]] = []
    if game_ids is None:
        raw = connection.execute(f"SELECT {columns} FROM games").fetchall()
    else:
        unique = sorted({int(game_id) for game_id in game_ids})
        for offset in range(0, len(unique), 500):
            chunk = unique[offset : offset + 500]
            marks = ",".join("?" for _ in chunk)
            raw.extend(
                connection.execute(
                    f"SELECT {columns} FROM games WHERE id IN ({marks})", chunk
                ).fetchall()
            )
    return [dict(zip(_GAME_COLUMNS, tuple(row), strict=True)) for row in raw]


def _read_rows(
    connection: sqlite3.Connection,
    game_ids: Sequence[int] | None,
    sites: Sequence[str],
) -> dict[tuple[int, str], dict[str, str]]:
    site_marks = ",".join("?" for _ in sites)
    query = (
        "SELECT game_id, source, external_id, latest_version, latest_at, "
        + "dev_status, status_at FROM game_source_state "
        + f"WHERE source IN ({site_marks})"
    )
    raw: list[tuple[object, ...]] = []
    if game_ids is None:
        raw = connection.execute(query, tuple(sites)).fetchall()
    else:
        unique = sorted({int(game_id) for game_id in game_ids})
        for offset in range(0, len(unique), 500):
            chunk = unique[offset : offset + 500]
            marks = ",".join("?" for _ in chunk)
            raw.extend(
                connection.execute(
                    query + f" AND game_id IN ({marks})", (*sites, *chunk)
                ).fetchall()
            )
    rows: dict[tuple[int, str], dict[str, str]] = {}
    for game_id, source, *values in raw:
        rows[(int(str(game_id)), text(source))] = dict(
            zip(("external_id", *_STATE_KEYS), (text(v) for v in values), strict=True)
        )
    return rows


def reconcile_legacy_state(
    game_ids: Sequence[int] | None = None,
    *,
    connection: sqlite3.Connection,
    dry_run: bool = False,
) -> int:
    """Make the F95 and LC state rows follow the legacy `games` columns.

    Creates a missing row and changes a row that differs. Never writes the
    legacy columns, never touches another site's row and sends no request.
    Returns how many rows it wrote (with `dry_run`, would write, writing
    nothing). Without `game_ids` it checks every game. The caller's
    transaction holds the writes.
    """
    games = read_games(connection, game_ids)
    if not games:
        return 0
    rows = _read_rows(
        connection,
        None if game_ids is None else [int(str(game["id"])) for game in games],
        tuple(THREAD_COLUMNS),
    )
    writes: list[tuple[object, ...]] = []
    # Read the same device policy for the entire transaction. Both rows
    # depend on the same per-game F95 decision, including ignored links.
    off = sites_off()
    for game in games:
        game_id = int(str(game["id"]))
        f95_id = thread_id(game, "f95")
        f95_on = _uses_f95(game, f95_id, off)
        for site in THREAD_COLUMNS:
            external_id = f95_id if site == "f95" else thread_id(game, site)
            if not external_id:
                continue
            row = rows.get((game_id, site))
            wanted = _site_state(game, site, external_id, row, f95_on, off)
            if row is not None and all(
                row.get(key) == wanted[key] for key in ("external_id", *_STATE_KEYS)
            ):
                continue
            writes.append(
                (
                    game_id,
                    site,
                    wanted["external_id"],
                    *(wanted[key] for key in _STATE_KEYS),
                )
            )
    if not writes or dry_run:
        return len(writes)
    # A new external id starts from empty values, as upsert_game_source_state does.
    _ = connection.executemany(
        """
        INSERT INTO game_source_state
            (game_id, source, external_id, origin, latest_version, latest_at,
             dev_status, status_at)
        VALUES (?1, ?2, ?3, 'own', ?4, ?5, ?6, ?7)
        ON CONFLICT(game_id, source) DO UPDATE SET
            field_values = CASE WHEN external_id = excluded.external_id
                THEN field_values ELSE '{}' END,
            values_at = CASE WHEN external_id = excluded.external_id
                THEN values_at ELSE '' END,
            origin = CASE WHEN external_id = excluded.external_id
                THEN origin ELSE 'own' END,
            external_id = excluded.external_id,
            latest_version = excluded.latest_version,
            latest_at = excluded.latest_at,
            dev_status = excluded.dev_status,
            status_at = excluded.status_at
        """,
        writes,
    )
    return len(writes)

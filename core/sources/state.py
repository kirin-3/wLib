# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-source version and dev status, and the legacy `games` columns.

Every provider identity of a game has a device-local `game_source_state` row
with its latest version, the time of it, its dev status and the time of the
status. Older wLib reads and edits only the legacy columns of `games`
(`f95_latest_version`, `lc_latest_version`, `latest_version`, `latest_site`,
`thread_completed`, `thread_onhold`, `thread_abandoned`,
`lc_thread_completed`, ...), and backups and sync carry only those, so:

- every write here sets the rows and the legacy columns in one transaction
  (`record_version()`, `record_status()`, `resolve_latest()`);
- the F95 and LC thread writer `database.store_thread_update()` keeps its
  detailed rules for the legacy columns and then makes the rows follow them;
- for F95 and LC the legacy columns win: `reconcile_legacy_state()` sets the
  rows from them after a start, a sync merge or a backup import, and never
  writes the columns.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Collection, Mapping
from typing import cast

from core import lewdcorner
from core.messages import msg
from core.source_choices import normalize_ignored_sources, sites_off
from core.sources.base import LATEST_SITE_IDS, THREAD_COLUMNS, DevStatus
from core.sources.identity import sources_in_use, uses_source
from core.sources.state_storage import get_game_source_states, upsert_game_source_state
from core.sources.legacy_state import (
    StateRow,
    coerce_dev_status,
    legacy_site_state,
    read_games,
    reconcile_legacy_state,
    status_from_flags,
)
from core.sources.legacy_state import (
    text as _text,
    thread_id as _thread_id,
)

__all__ = [
    "THREAD_COLUMNS",
    "legacy_from_rows",
    "legacy_matches_rows",
    "legacy_site_state",
    "reconcile_legacy_state",
    "record_status",
    "record_version",
    "resolve_latest",
    "version_identities",
]


def _same(stored: object, wanted: object, *, write: bool = False) -> bool:
    """Whether a stored column already holds `wanted`.

    NULL counts as ''. It counts as 0 too, except for a write: there an
    unknown thread state (NULL) becomes a known 0.
    """
    if stored == wanted:
        return True
    if stored is None and wanted == "":
        return True
    return not write and stored is None and wanted == 0


def _pick_ryuugames(
    game: Mapping[str, object], rows: Mapping[str, StateRow]
) -> tuple[str, str] | None:
    ryuu = next((ref for ref in sources_in_use(game) if ref.site == "ryuugames"), None)
    row = rows.get("ryuugames")
    if ryuu is None or row is None or _text(row.get("external_id")) != ryuu.external_id:
        return None
    version = _text(row.get("latest_version"))
    return (version, "ryuugames") if version.strip() else None


def _vndb_status_row(
    game: Mapping[str, object], rows: Mapping[str, StateRow]
) -> StateRow | None:
    """The state row of the VNDB source the game uses, or None.

    Its own VNDB link when it uses one; else the row of a catalog-group VNDB
    source (rows of sources the game no longer uses are pruned with the
    catalog on). Never with VNDB turned off in Settings or the source turned
    off for the game.
    """
    row = rows.get("vndb")
    if row is None or "vndb" in sites_off():
        return None
    vn_id = _text(row.get("external_id"))
    if not vn_id or f"vndb:{vn_id}" in normalize_ignored_sources(
        game.get("ignored_sources")
    ):
        return None
    own = next((ref for ref in sources_in_use(game) if ref.site == "vndb"), None)
    if own is not None and own.external_id != vn_id:
        return None
    return row


def legacy_from_rows(
    game: Mapping[str, object],
    rows: Mapping[str, StateRow],
    *,
    lc_choice_changed: bool = False,
) -> dict[str, object]:
    """The legacy columns that the game's state rows decide.

    Uses the rules of wLib 1.1.0: the newest of the F95 and the active LC
    version with the tie (`both`) and posted-last rules of `pick_latest()`;
    Ryuugames only for a game without an F95 thread and an active LC thread;
    the F95 status decides the thread flags of a game with an F95 thread,
    else the LC status, else (a game that uses no thread) the status of the
    VNDB source it uses. It is the inverse of `legacy_site_state()`: rows the
    reconcile built from the columns give the same columns back. A column
    the rows cannot decide is left out: the versions of a site with no row
    for its thread (the stored ones count), the thread flags when they
    already give the deciding row's status (several flags can be set at
    once), an unknown On Hold or Abandoned state, the LC Completed flag of an
    LC-only game, the winner of a game no row has a version for.
    """
    result: dict[str, object] = {}
    f95_id, lc_id = _thread_id(game, "f95"), _thread_id(game, "lc")

    def own_row(site: str, external_id: str) -> StateRow | None:
        row = rows.get(site)
        if not external_id or row is None:
            return None
        return row if _text(row.get("external_id")) == external_id else None

    f95_row, lc_row = own_row("f95", f95_id), own_row("lc", lc_id)
    versions: dict[str, tuple[str, str]] = {}
    for site, external_id, row in (("f95", f95_id, f95_row), ("lc", lc_id, lc_row)):
        if not external_id:
            continue
        if row is None:
            # No row for this thread yet: the stored columns stay.
            versions[site] = (
                _text(game.get(f"{site}_latest_version")),
                _text(game.get(f"{site}_latest_at")),
            )
            continue
        versions[site] = (_text(row.get("latest_version")), _text(row.get("latest_at")))
        result[f"{site}_latest_version"], result[f"{site}_latest_at"] = versions[site]

    lc_on = uses_source(game, "lc")
    # "In use" follows the user's choices (design D7, D11): with F95 turned
    # off in Settings, LC decides the version and the status.
    f95_on = bool(f95_id) and uses_source(game, "f95")
    if f95_on or lc_on:
        latest, site = lewdcorner.pick_latest(
            versions.get("f95") if f95_on else None,
            versions.get("lc") if lc_on else None,
        )
        # A game with no winner yet keeps a version an older wLib stored.
        if site or _text(game.get("latest_site")):
            result["latest_version"], result["latest_site"] = latest, site
    elif (ryuu := _pick_ryuugames(game, rows)) is not None:
        result["latest_version"], result["latest_site"] = ryuu

    elif lc_choice_changed and (
        game.get("latest_site") in ("f95", "lc", "both")
        or (
            game.get("latest_site") == "ryuugames"
            and not uses_source(game, "ryuugames")
        )
    ):
        # The source of the stored latest version was turned off.
        result["latest_version"], result["latest_site"] = "", ""

    # A game that uses no thread takes the status of the VNDB source it uses
    # (vndb-steam-providers, design D4); F95, then LC, decide otherwise.
    deciding = f95_row if f95_on else lc_row if lc_on else _vndb_status_row(game, rows)
    if deciding is not None:
        status = coerce_dev_status(deciding.get("dev_status"))
        if status != status_from_flags(game):
            result["thread_completed"] = 1 if status == "completed" else 0
            if status in ("onhold", "abandoned") or (
                status == "" and _text(deciding.get("status_at"))
            ):
                result["thread_onhold"] = 1 if status == "onhold" else 0
                result["thread_abandoned"] = 1 if status == "abandoned" else 0
    if (
        f95_id
        and lc_row is not None
        and coerce_dev_status(lc_row.get("dev_status")) == "completed"
    ):
        result["lc_thread_completed"] = 1
    site_value = result.get("latest_site")
    if site_value not in (None, "", "both") and site_value not in LATEST_SITE_IDS:
        raise ValueError(
            msg("internal.state.latest_site_unknown_to_older", site=repr(site_value))
        )
    return result


def _game_with_links(
    game_id: int, connection: sqlite3.Connection
) -> dict[str, object] | None:
    games = read_games(connection, [game_id])
    if not games:
        return None
    game = games[0]
    links = cast(
        list[tuple[str, str, str]],
        connection.execute(
            "SELECT source, external_id, url FROM game_links WHERE game_id = ? ORDER BY id",
            (game_id,),
        ).fetchall(),
    )
    game["links"] = [
        {"source": source, "id": external_id, "url": url}
        for source, external_id, url in links
    ]
    return game


def _game_and_rows(
    game_id: int, connection: sqlite3.Connection
) -> tuple[dict[str, object], dict[str, dict[str, object]]] | None:
    game = _game_with_links(game_id, connection)
    if game is None:
        return None
    rows = get_game_source_states([game_id], connection=connection).get(game_id, {})
    return game, rows


def version_identities(
    game_id: int, *, connection: sqlite3.Connection
) -> frozenset[tuple[str, str]]:
    """The (site, id) pairs whose version an update check of the game reads.

    Its F95 and LC threads in use; for a game that uses no thread, its
    Ryuugames link in use.
    """
    game = _game_with_links(game_id, connection)
    if game is None:
        return frozenset()
    refs = sources_in_use(game)
    threads = frozenset(
        (ref.site, ref.external_id) for ref in refs if ref.site in THREAD_COLUMNS
    )
    return threads or frozenset(
        (ref.site, ref.external_id) for ref in refs if ref.site == "ryuugames"
    )


# The legacy columns a version or a dev status of one site decides.
_WINNER_COLUMNS = frozenset({"latest_version", "latest_site"})
_STATUS_COLUMNS = frozenset(
    {"thread_completed", "thread_onhold", "thread_abandoned", "lc_thread_completed"}
)


def _version_columns(site: str) -> frozenset[str]:
    if site in THREAD_COLUMNS:
        return _WINNER_COLUMNS | {f"{site}_latest_version", f"{site}_latest_at"}
    return _WINNER_COLUMNS


def resolve_latest(
    game_id: int,
    *,
    connection: sqlite3.Connection,
    columns: Collection[str] | None = None,
    lc_choice_changed: bool = False,
) -> dict[str, object]:
    """Write the legacy columns the game's state rows decide; return the changes.

    With `columns`, only those columns are written: a new version never
    touches the thread flags, and a new status never touches the versions.
    Runs in the caller's transaction, so the rows and the columns change
    together. The sync triggers on `games` see the change like any edit.
    """
    loaded = _game_and_rows(game_id, connection)
    if loaded is None:
        return {}
    game, rows = loaded
    wanted = legacy_from_rows(game, rows, lc_choice_changed=lc_choice_changed)
    changes = {
        column: value
        for column, value in wanted.items()
        if (columns is None or column in columns)
        and not _same(game.get(column), value, write=True)
    }
    if changes:
        assignments = ", ".join(f"{column} = ?" for column in changes)
        _ = connection.execute(
            f"UPDATE games SET {assignments} WHERE id = ?", (*changes.values(), game_id)
        )
    return changes


def _write_row(
    game_id: int,
    site: str,
    external_id: str,
    connection: sqlite3.Connection,
    **values: str,
) -> None:
    if not external_id:
        raise ValueError(msg("internal.state.state_row_needs_external_id"))
    upsert_game_source_state(
        game_id,
        site,
        external_id,
        "own",
        latest_version=values.get("latest_version"),
        latest_at=values.get("latest_at"),
        dev_status=values.get("dev_status"),
        status_at=values.get("status_at"),
        connection=connection,
    )


def record_version(
    game_id: int,
    site: str,
    external_id: str,
    version: str,
    *,
    at: str,
    connection: sqlite3.Connection,
) -> dict[str, object]:
    """Store one identity's latest version and write the legacy columns with it."""
    _write_row(
        game_id, site, external_id, connection, latest_version=version, latest_at=at
    )
    return resolve_latest(
        game_id, connection=connection, columns=_version_columns(site)
    )


def record_status(
    game_id: int,
    site: str,
    external_id: str,
    status: DevStatus,
    *,
    at: str,
    connection: sqlite3.Connection,
) -> dict[str, object]:
    """Store one identity's dev status and write the legacy columns with it."""
    _write_row(
        game_id,
        site,
        external_id,
        connection,
        dev_status=coerce_dev_status(status),
        status_at=at,
    )
    return resolve_latest(game_id, connection=connection, columns=_STATUS_COLUMNS)


def legacy_matches_rows(
    game_id: int, *, connection: sqlite3.Connection
) -> dict[str, tuple[object, object]]:
    """The legacy columns that differ from what the rows decide (column: (stored, wanted))."""
    loaded = _game_and_rows(game_id, connection)
    if loaded is None:
        return {}
    game, rows = loaded
    wanted = legacy_from_rows(game, rows)
    return {
        column: (game.get(column), value)
        for column, value in wanted.items()
        if not _same(game.get(column), value)
    }

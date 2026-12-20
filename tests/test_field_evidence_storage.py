# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
"""Device-local field evidence and applied origins (metadata-resolution, task 1.3)."""

import json
import sqlite3
from contextlib import closing

import pytest

from core import database
from core.library_backup import (
    SUPPORTED_SECTIONS,
    build_library_backup,
    build_sync_backup,
)
from core.sources.evidence import Observation
from core.sources.evidence_storage import EVIDENCE_TABLE, ORIGINS_TABLE, FieldOrigin
from core.sources.fields import AcquisitionPath


@pytest.fixture(autouse=True)
def _db():
    database.init_db()


def _sync_time() -> str:
    return database.get_setting("sync_local_modified_at")


def _tables() -> set[str]:
    with closing(database.get_connection()) as conn:
        return {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }


def _observation(value: str, at: str, path=AcquisitionPath.CATALOG) -> Observation:
    return Observation("f95", "100", "overview", path, at, value)


def test_repeated_migration_keeps_evidence_and_origins():
    game_id = database.add_game("G", "", "https://f95zone.to/threads/100/")
    assert game_id is not None
    assert database.record_field_evidence(
        game_id, [_observation("Overview", "2026-11-01T00:00:00Z")]
    )
    origin = FieldOrigin(
        "overview",
        "f95",
        "100",
        "catalog",
        "2026-11-01T00:00:00Z",
        "automatic",
        "Overview",
    )
    assert database.record_field_origins(game_id, {"overview": origin}) == 1

    for _ in range(2):
        with closing(database.get_connection()) as conn, conn:
            conn.row_factory = sqlite3.Row
            database._migrate_schema(conn)  # pyright: ignore[reportPrivateUsage]
        database.init_db()

    assert {EVIDENCE_TABLE, ORIGINS_TABLE} <= _tables()
    stored = database.get_field_evidence([game_id])[game_id]
    assert [(obs.value, obs.observed_at) for obs in stored] == [
        ("Overview", "2026-11-01T00:00:00Z")
    ]
    assert database.get_field_origins([game_id])[game_id]["overview"] == origin
    # Unchanged origins are not rewritten.
    assert database.record_field_origins(game_id, {"overview": origin}) == 0


def test_fresher_evidence_wins_and_missing_reads_erase_nothing():
    game_id = database.add_game("G", "", "https://f95zone.to/threads/100/")
    assert game_id is not None
    newer = _observation("Newer", "2026-11-10T00:00:00Z")
    assert database.record_field_evidence(game_id, [newer]) == 1
    # Older and unknown-time copies do not replace a known newer observation.
    assert not database.record_field_evidence(
        game_id,
        [
            _observation("Older", "2026-11-01T00:00:00Z"),
            _observation("Unknown", ""),
            Observation(
                "f95", "100", "overview", AcquisitionPath.PAGE, "2026-12-01T00:00:00Z"
            ),
        ],
    )
    # Equal time: direct evidence beats the catalog copy, not the reverse.
    assert database.record_field_evidence(
        game_id,
        [_observation("Page", "2026-11-10T00:00:00Z", AcquisitionPath.PAGE)],
    )
    assert not database.record_field_evidence(
        game_id, [_observation("Catalog again", "2026-11-10T00:00:00Z")]
    )
    stored = database.get_field_evidence([game_id])[game_id]
    assert [(obs.value, str(obs.path)) for obs in stored] == [("Page", "page")]


def test_evidence_writes_never_move_the_sync_time():
    game_id = database.add_game("G", "", "https://f95zone.to/threads/100/")
    assert game_id is not None
    before = _sync_time()
    assert before
    assert database.record_field_evidence(
        game_id, [_observation("Overview", "2026-11-01T00:00:00Z")]
    )
    _ = database.record_field_origins(
        game_id,
        {
            "overview": FieldOrigin(
                "overview", "f95", "100", "catalog", "", "automatic", "Overview"
            )
        },
    )
    assert _sync_time() == before


def test_evidence_and_origins_stay_out_of_exports_and_sync_files():
    game_id = database.add_game("G", "", "https://f95zone.to/threads/100/")
    assert game_id is not None
    marker = "evidence-marker-overview"
    assert database.record_field_evidence(
        game_id, [_observation(marker, "2026-11-01T00:00:00Z")]
    )
    _ = database.record_field_origins(
        game_id,
        {
            "overview": FieldOrigin(
                "overview", "f95", "100", "catalog", "", "automatic", marker
            )
        },
    )
    for payload in (
        build_library_backup({"sections": list(SUPPORTED_SECTIONS)}),
        build_sync_backup("2026-11-28T00:00:00Z", "dev"),
    ):
        text = json.dumps(payload, ensure_ascii=False)
        assert marker not in text
        assert EVIDENCE_TABLE not in text
        assert ORIGINS_TABLE not in text


def test_deleting_a_game_removes_its_evidence_and_origins():
    game_id = database.add_game("G", "", "https://f95zone.to/threads/100/")
    assert game_id is not None
    assert database.record_field_evidence(
        game_id, [_observation("Overview", "2026-11-01T00:00:00Z")]
    )
    _ = database.record_field_origins(
        game_id,
        {
            "overview": FieldOrigin(
                "overview", "f95", "100", "catalog", "", "automatic", "Overview"
            )
        },
    )
    database.delete_game(game_id)
    with closing(database.get_connection()) as conn:
        for table in (EVIDENCE_TABLE, ORIGINS_TABLE):
            count = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE game_id = ?", (game_id,)
            ).fetchone()
            assert count == (0,), table


def test_older_wlib_schema_ignores_the_new_tables():
    """Additive only: the games and source state tables keep their columns."""
    with closing(sqlite3.connect(database.DB_PATH)) as conn:
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(game_source_state)")
        }
    assert "field_values" in columns and "values_at" in columns


def test_batch_keeps_rating_count_and_separate_edition_while_seeding():
    from core.sources.evidence_storage import record_observations

    gid = database.add_game("G", "", "https://f95zone.to/threads/100/")
    assert gid is not None
    seed = Observation(
        "f95", "100", "rating", AcquisitionPath.UNKNOWN, "2026-11-01", "4.5", 23
    )
    missing_count = Observation(
        "f95", "100", "rating", AcquisitionPath.CATALOG, "2026-11-02", "4.5"
    )
    edition = Observation(
        "f95",
        "100",
        "rating",
        AcquisitionPath.CATALOG,
        "2026-11-02",
        "3.5",
        10,
        scope="release:2",
    )
    older = _observation("Old", "2026-11-01")
    newer = _observation("New", "2026-11-02")
    with closing(database.get_connection()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        listing = {}
        assert (
            record_observations(gid, [seed, newer], connection=conn, listing=listing)
            == 2
        )
        assert (
            record_observations(
                gid, [missing_count, edition, older], connection=conn, listing=listing
            )
            == 1
        )
        assert listing == {
            ("", "rating"): seed,
            ("release:2", "rating"): edition,
            ("", "overview"): newer,
        }
    assert set(database.get_field_evidence([gid])[gid]) == set(listing.values())

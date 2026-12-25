#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Time the Stats page answers for a large library in a temporary data folder.

Fails when an answer takes one second or more."""

import os
import random
import sys
import tempfile
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

GAMES = 1000
SESSIONS = 20_000
TAGS_PER_GAME = 23
LIMIT_SECONDS = 1.0


def fill(database) -> None:
    rng = random.Random(1)
    tags = [f"tag {number}" for number in range(150)]
    start = datetime(2020, 1, 1, tzinfo=UTC)
    with closing(database.get_connection()) as conn, conn:
        _ = conn.executemany(
            "INSERT INTO games (title, exe_path, tags, play_status, date_added) VALUES (?, '', ?, 'Playing', ?)",
            [
                (
                    f"Game {number}",
                    ", ".join(rng.sample(tags, TAGS_PER_GAME)),
                    start.isoformat(),
                )
                for number in range(GAMES)
            ],
        )
        ids = [row[0] for row in conn.execute("SELECT id FROM games")]
        _ = conn.executemany(
            "INSERT INTO play_sessions (game_id, version, started_at, duration_seconds) VALUES (?, ?, ?, ?)",
            [
                (
                    rng.choice(ids),
                    f"0.{rng.randrange(20)}",
                    (
                        start + timedelta(minutes=rng.randrange(60 * 24 * 365 * 6))
                    ).isoformat(),
                    rng.randrange(30, 6 * 3600),
                )
                for _ in range(SESSIONS)
            ],
        )
        _ = conn.execute(
            "UPDATE games SET playtime_seconds = (SELECT COALESCE(SUM(duration_seconds), 0) FROM play_sessions WHERE game_id = games.id)"
        )


def main() -> int:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        # Before the import, which decides the data folder.
        for name in ("HOME", "USERPROFILE", "XDG_DATA_HOME", "LOCALAPPDATA"):
            os.environ[name] = folder
        from core import database
        from core.play_stats import Period, play_stats

        if not os.path.realpath(database.DB_PATH).startswith(os.path.realpath(folder)):
            raise SystemExit(f"Refusing to write to {database.DB_PATH}")
        database.init_db()
        fill(database)
        slowest = 0.0
        for period in (Period("all"), Period("year", 2024), Period("month", 2024, 5)):
            begin = time.perf_counter()
            records = database.get_stats_records()
            read = time.perf_counter()
            _ = play_stats(records, period, datetime(2026, 6, 1))
            end = time.perf_counter()
            slowest = max(slowest, end - begin)
            print(
                f"{period.kind:5} read {read - begin:.3f} s, numbers {end - read:.3f} s"
            )
    print(f"{GAMES} games, {SESSIONS} sessions: slowest answer {slowest:.3f} s")
    return 0 if slowest < LIMIT_SECONDS else 1


if __name__ == "__main__":
    raise SystemExit(main())

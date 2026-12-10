# SPDX-License-Identifier: GPL-3.0-or-later
"""A full mocked update check writes the legacy columns as before.

The fixture library is the v1.1.0 backup of `fixtures/`, with additional
games seeded by the probe. The check uses
mocked F95, LewdCorner, Ryuugames and VNDB answers, so it sends no request.
The games of `probe.VNDB_STATUS_GAMES` may differ only by the flags VNDB's
status gives them (listed, not failed). The
legacy version and status columns and the result list after the check must
equal `expected/update-check.json`, which was recorded on `master` before the
update-check sink (decouple-source-core group 4). Each game's legacy columns
must also equal what `core.sources.state.resolve_latest()` computes from its
per-source state rows.

    WLIB_UPDATE_COMPAT_EXPECTED=1 pytest tests/compat/test_legacy_invariant.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

COMPAT_DIR = Path(__file__).resolve().parent
FIXTURE = COMPAT_DIR / "fixtures" / "backup-v1.1.0.json"
EXPECTED = COMPAT_DIR / "expected" / "update-check.json"
UPDATE = os.environ.get("WLIB_UPDATE_COMPAT_EXPECTED") == "1"

if str(COMPAT_DIR) not in sys.path:
    sys.path.insert(0, str(COMPAT_DIR))

import probe  # noqa: E402

LEGACY_COLUMNS = (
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
)
RESULT_KEYS = (
    "title",
    "current_version",
    "latest_version",
    "latest_site",
    "has_update",
    "skipped",
    "archived",
    "newly_finished",
    "newly_abandoned",
    "error",
    "error_code",
    "note",
)


def _run_check(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[dict[str, dict[str, object]], list[dict[str, object]]]:
    from core import database
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )

    database.init_db()
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    _ = probe.import_file(str(FIXTURE), "backup")
    _ = probe.seed(probe.UPDATE_CHECK_GAMES)
    status = probe.mocked_update_check(monkeypatch.setattr)
    assert status["outcome"] in ("completed", "failed")
    games = {
        str(game["title"]): {column: game.get(column) for column in LEGACY_COLUMNS}
        for game in database.get_all_games()
    }
    results = sorted(
        (
            {key: result.get(key) for key in RESULT_KEYS if key in result}
            for result in status["results"]
        ),
        key=lambda item: str(item.get("title")),
    )
    return games, results


def test_full_check_writes_legacy_columns_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    games, results = _run_check(monkeypatch)
    actual = json.loads(json.dumps({"games": games, "results": results}))
    if UPDATE:
        _ = EXPECTED.write_text(
            json.dumps(actual, indent=1, sort_keys=True) + "\n", encoding="utf-8"
        )
        return
    expected = json.loads(EXPECTED.read_text(encoding="utf-8"))
    assert actual["results"] == expected["results"]
    for title, columns in expected["games"].items():
        vndb_flags = probe.VNDB_STATUS_GAMES.get(title)
        if vndb_flags is not None and actual["games"][title] != columns:
            # VNDB decides the flags of a game that uses no thread; wLib 1.1.0
            # left them unset. Listed, not failed; any other change fails.
            assert actual["games"][title] == {**columns, **vndb_flags}, title
            print(f"VNDB status decided the flags of {title}: {vndb_flags}")
            continue
        assert actual["games"][title] == columns, title


def test_legacy_columns_follow_state_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import closing

    from core import database
    from core.sources.state import legacy_matches_rows

    _ = _run_check(monkeypatch)
    with closing(database.get_connection()) as conn:
        for game in database.get_all_games():
            game_id = int(str(game["id"]))
            assert legacy_matches_rows(game_id, connection=conn) == {}, game["title"]
            if game["title"] == "Compat LC Primary":
                sources = database.get_game_source_states([game_id], connection=conn)
                assert sources[game_id]["lc"]["dev_status"] == "abandoned"
                assert not game["thread_abandoned"]


# Games the reconcile and `legacy_from_rows()` must read back unchanged: an
# LC-only game whose LC Completed flag disagrees with its Completed flag, and
# one with On Hold and Abandoned both set. LC is off for both, so only the
# Ryuugames checker checks them, and wLib 1.1.0 wrote only their latest
# version and site.
EXTRA_GAMES: dict[str, dict[str, object]] = {
    "Compat Ryuu LC Completed Flag": {
        "lc_url": "https://lewdcorner.com/threads/200101/",
        "ryuu": "https://www.ryuugames.com/?p=4301",
        "columns": {"thread_completed": 0, "lc_thread_completed": 1},
    },
    "Compat Ryuu On Hold And Abandoned": {
        "lc_url": "https://lewdcorner.com/threads/200102/",
        "ryuu": "https://www.ryuugames.com/?p=4302",
        "columns": {
            "thread_completed": 0,
            "thread_onhold": 1,
            "thread_abandoned": 1,
            "thread_states_at": "2026-01-02T03:04:05Z",
        },
    },
}
STATUS_COLUMNS = (
    "thread_completed",
    "thread_onhold",
    "thread_abandoned",
    "thread_states_at",
    "lc_thread_completed",
    "lc_thread_completed_at",
    "lc_latest_version",
    "lc_latest_at",
)


def test_check_keeps_flags_the_rows_read_back(monkeypatch: pytest.MonkeyPatch) -> None:
    from contextlib import closing

    from core import database
    from core.store_links import parse_store_link

    database.init_db()
    ids: dict[str, int] = {}
    for title, spec in EXTRA_GAMES.items():
        game_id = database.add_game(title, "/games/extra/game.exe", "", "1.0")
        assert game_id is not None
        ids[title] = game_id
        columns = {"lc_url": spec["lc_url"], "lc_mode": "off", **spec["columns"]}
        with closing(database.get_connection()) as conn:
            _ = conn.execute(
                f"UPDATE games SET {', '.join(f'{name} = ?' for name in columns)} "
                + "WHERE id = ?",
                (*columns.values(), game_id),
            )
            conn.commit()
        link = parse_store_link(str(spec["ryuu"]))
        assert link is not None
        database.replace_game_links(game_id, "user", [link])
    # The rows a start builds from the columns (this tree only; the test also
    # runs on wLib 1.1.0 code to confirm what it wrote).
    reconcile = getattr(database, "reconcile_source_state", None)
    if reconcile is not None:
        _ = reconcile()
    before = {
        title: {column: database.get_game(game_id)[column] for column in STATUS_COLUMNS}
        for title, game_id in ids.items()
    }
    status = probe.mocked_update_check(monkeypatch.setattr)
    assert status["outcome"] in ("completed", "failed")
    for title, game_id in ids.items():
        game = database.get_game(game_id)
        assert game is not None
        assert (game["latest_version"], game["latest_site"]) == ("1.3", "ryuugames")
        assert {column: game[column] for column in STATUS_COLUMNS} == before[title]
    if (Path(database.__file__).parent / "sources" / "state.py").is_file():
        from core.sources.state import legacy_matches_rows

        with closing(database.get_connection()) as conn:
            for title, game_id in ids.items():
                assert legacy_matches_rows(game_id, connection=conn) == {}, title

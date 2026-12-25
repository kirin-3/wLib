# SPDX-License-Identifier: GPL-3.0-or-later
"""Old backups and sync files still import with the same result.

Each fixture in `fixtures/` was exported by a released wLib (see
`scripts/compat_make_fixtures.py`). The test imports it into an empty and
into a seeded library on this tree and compares every game field with
`expected/<tag>.json`, which was written from `master` before the
decouple-source-core change. To write the expected files again (only for a
reviewed, intended change), run:

    WLIB_UPDATE_COMPAT_EXPECTED=1 pytest tests/compat/test_old_files.py
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Mapping
from pathlib import Path

import pytest

COMPAT_DIR = Path(__file__).resolve().parent
FIXTURES_DIR = COMPAT_DIR / "fixtures"
EXPECTED_DIR = COMPAT_DIR / "expected"
UPDATE = os.environ.get("WLIB_UPDATE_COMPAT_EXPECTED") == "1"

if str(COMPAT_DIR) not in sys.path:
    sys.path.insert(0, str(COMPAT_DIR))

import probe  # noqa: E402

# Columns whose value is the time of the import or a row id, not data.
VOLATILE_COLUMNS = frozenset(
    {
        "id",
        "sync_local_modified_at",
        "sync_modified_at",
        "updated_at",
        "created_at",
        "metadata_resolved_at",
    }
)
# Settings that hold the time or device of the run.
VOLATILE_SETTINGS_PREFIXES = ("schema_", "sync_", "db_", "app_")


def _tags() -> list[str]:
    tags = sorted(
        {
            path.stem.split("-", 1)[1]
            for path in FIXTURES_DIR.glob("backup-v*.json")
            if (FIXTURES_DIR / f"sync-{path.stem.split('-', 1)[1]}.json").is_file()
        },
        key=lambda tag: tuple(int(part) for part in tag[1:].split(".")),
    )
    return tags


def _normalize_game(
    game: Mapping[str, object], known_uids: set[str]
) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in game.items():
        if key in VOLATILE_COLUMNS or key in ("source_state", "sessions"):
            continue
        if key == "sync_uid" and value and value not in known_uids:
            # A UID this run generated (a new or seeded game).
            value = "<generated>"
        result[key] = value
    return result


def _file_uids(path: Path) -> set[str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    games = data.get("games") if isinstance(data, dict) else None
    return {
        str(game.get("uid"))
        for game in (games if isinstance(games, list) else [])
        if isinstance(game, dict) and game.get("uid")
    }


def _snapshot(result: Mapping[str, object], known_uids: set[str]) -> dict[str, object]:
    dumped = probe.dump()
    games = dumped["games"]
    assert isinstance(games, list)
    normalized = sorted(
        (_normalize_game(game, known_uids) for game in games),
        key=lambda game: (str(game.get("title")), str(game.get("f95_url"))),
    )
    summary = {
        key: result.get(key)
        for key in ("created", "updated", "deleted", "skipped", "ambiguous")
        if isinstance(result.get(key), int)
    }
    return {"result": summary, "games": normalized}


def _run(tag: str, kind: str, library: str) -> dict[str, object]:
    if library == "seeded":
        _ = probe.seed()
    mode = "sync" if kind == "sync" else "backup"
    path = FIXTURES_DIR / f"{kind}-{tag}.json"
    result = probe.import_file(str(path), mode)
    assert isinstance(result, Mapping)
    return _snapshot(result, _file_uids(path))


@pytest.fixture(autouse=True)
def _utc_clock():
    """Imports store times in local time; pin the zone so CI and desktops agree."""
    if not hasattr(time, "tzset"):
        pytest.skip("time zones cannot be pinned on this OS")
    old = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    try:
        yield
    finally:
        if old is None:
            _ = os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old
        time.tzset()


@pytest.mark.parametrize("library", ["empty", "seeded"])
@pytest.mark.parametrize("kind", ["backup", "sync"])
@pytest.mark.parametrize("tag", _tags())
def test_old_file_imports_like_before(tag: str, kind: str, library: str) -> None:
    actual = _run(tag, kind, library)
    expected_path = EXPECTED_DIR / f"{tag}.json"
    stored: dict[str, object] = {}
    if expected_path.is_file():
        stored = json.loads(expected_path.read_text(encoding="utf-8"))
    key = f"{kind}/{library}"
    if UPDATE:
        stored[key] = json.loads(json.dumps(actual, default=str))
        EXPECTED_DIR.mkdir(parents=True, exist_ok=True)
        _ = expected_path.write_text(
            json.dumps(stored, indent=1, sort_keys=True, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return
    assert key in stored, f"no expected result for {tag} {key}"
    expected = stored[key]
    assert isinstance(expected, dict)
    actual_json = json.loads(json.dumps(actual, default=str))
    assert actual_json["result"] == expected["result"]
    expected_games = expected["games"]
    assert isinstance(expected_games, list)
    assert len(actual_json["games"]) == len(expected_games)
    for got, want in zip(actual_json["games"], expected_games, strict=True):
        assert got == want, f"{tag} {key}: {want.get('title')} differs"

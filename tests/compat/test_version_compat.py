# SPDX-License-Identifier: GPL-3.0-or-later
"""Compatibility tests for game version targets, events and settings.

`probe.seed_game_versions()` writes a game with default 0.9, a kept version
folder ("v0.8"), an installed version ("JP 0.9"), an ordinary launch target
("Config"), version events and both version settings (`previous_versions_keep`
and `backup_saves_on_version_switch`). Committed fixture files exported by this
tree live beside the old-release fixtures in `tests/compat/fixtures/`.
`scripts/compat_check.py --only game-versions` crosses the same library with
the baseline release.
"""

from __future__ import annotations

import copy
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import cast

COMPAT_DIR = Path(__file__).resolve().parent
FIXTURES_DIR = COMPAT_DIR / "fixtures"
SCRIPTS_DIR = COMPAT_DIR.parent.parent / "scripts"
for path in (COMPAT_DIR, SCRIPTS_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import compat_check  # noqa: E402
import probe  # noqa: E402

BACKUP_FIXTURE = FIXTURES_DIR / "backup-game-versions.json"
SYNC_FIXTURE = FIXTURES_DIR / "sync-game-versions.json"


def _targets_by_label(state: Mapping[str, object]) -> dict[str, dict[str, object]]:
    raw = state["launch_targets"]
    assert isinstance(raw, list)
    return {str(t["label"]): dict(t) for t in raw}


def _events(state: Mapping[str, object]) -> list[tuple[str, str, str]]:
    raw = state["version_events"]
    assert isinstance(raw, list)
    return [(str(e["version"]), str(e["kind"]), str(e["at"])) for e in raw]


def _reset_library() -> None:
    from contextlib import closing

    from core import database

    database.init_db()
    with closing(database.get_connection()) as conn:
        _ = conn.execute("DELETE FROM games")
        _ = conn.execute("DELETE FROM game_launch_targets")
        _ = conn.execute("DELETE FROM game_version_events")
        _ = conn.execute(
            "DELETE FROM settings WHERE key IN ('previous_versions_keep', 'backup_saves_on_version_switch')"
        )
        conn.commit()


def _export(tmp_path: Path) -> tuple[dict[str, object], dict[str, object]]:
    backup, sync = tmp_path / "backup.json", tmp_path / "sync.json"
    probe.export(str(backup), str(sync))
    return (
        json.loads(backup.read_text(encoding="utf-8")),
        json.loads(sync.read_text(encoding="utf-8")),
    )


def _write(tmp_path: Path, name: str, data: object) -> str:
    path = tmp_path / name
    _ = path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def test_committed_fixtures_import_into_empty_and_seeded_library() -> None:
    assert BACKUP_FIXTURE.is_file(), "missing backup-game-versions.json fixture"
    assert SYNC_FIXTURE.is_file(), "missing sync-game-versions.json fixture"

    backup_text = BACKUP_FIXTURE.read_text(encoding="utf-8")
    sync_text = SYNC_FIXTURE.read_text(encoding="utf-8")
    for text in (backup_text, sync_text):
        assert "previous_versions_keep" not in text
        assert "game_version_events" not in text
        assert "version_events" not in text

    # Empty library: backup imports all three launch targets and the general switch.
    _ = probe.import_file(str(BACKUP_FIXTURE), "backup")
    state = probe.versions_state()
    targets = _targets_by_label(state)
    assert set(targets) == {"v0.8", "JP 0.9", "Config"}
    assert targets["v0.8"]["version"] == "0.8"
    assert targets["v0.8"]["version_kind"] == "kept"
    assert targets["JP 0.9"]["version"] == "0.9-jp"
    assert targets["JP 0.9"]["version_kind"] == "installed"
    assert targets["Config"]["version"] == ""
    assert targets["Config"]["version_kind"] == ""
    if sys.platform != "win32":
        assert targets["v0.8"]["install_root"] == "/games/compat-versions/kept-0.8"
        assert (
            targets["JP 0.9"]["install_root"]
            == "/games/compat-versions/installed-0.9-jp"
        )
    else:
        assert targets["v0.8"]["install_root"] == ""
        assert targets["JP 0.9"]["install_root"] == ""
    settings = cast(Mapping[str, object], state["settings"])
    assert settings["backup_saves_on_version_switch"] == "false"
    assert settings["previous_versions_keep"] is None
    assert _events(state) == []

    # Sync fixture into empty library brings the game and general switch, no targets.
    _reset_library()
    _ = probe.import_file(str(SYNC_FIXTURE), "sync")
    sync_state = probe.versions_state()
    assert _targets_by_label(sync_state) == {}
    sync_settings = cast(Mapping[str, object], sync_state["settings"])
    assert sync_settings["backup_saves_on_version_switch"] == "false"
    assert sync_settings["previous_versions_keep"] is None


def test_seeded_versions_round_trip_and_device_local_isolation(tmp_path: Path) -> None:
    folders_root = tmp_path / "version-folders"
    _ = probe.seed_game_versions(root_dir=str(folders_root), create_files=True)
    assert (folders_root / "kept-0.8" / "kept-marker.txt").is_file()

    original = probe.versions_state()
    original_targets = _targets_by_label(original)
    assert _events(original) == list(probe.GAME_VERSIONS_EVENTS)

    backup, sync = _export(tmp_path)
    assert "launch_targets" not in json.dumps(sync)
    for data in (backup, sync):
        text = json.dumps(data)
        assert "previous_versions_keep" not in text
        assert "game_version_events" not in text

    # Full backup round trip into an empty library preserves every version target.
    _reset_library()
    _ = probe.import_file(_write(tmp_path, "backup.json", backup), "backup")
    after = probe.versions_state()
    after_targets = _targets_by_label(after)
    for label in ("v0.8", "JP 0.9", "Config"):
        for col in ("exe_path", "version", "install_root", "version_kind"):
            assert after_targets[label][col] == original_targets[label][col]
    after_settings = cast(Mapping[str, object], after["settings"])
    assert after_settings["backup_saves_on_version_switch"] == "false"
    assert after_settings["previous_versions_keep"] is None
    assert _events(after) == []


def test_older_backup_without_version_keys_preserves_local_version_data(
    tmp_path: Path,
) -> None:
    folders_root = tmp_path / "version-folders"
    _ = probe.seed_game_versions(root_dir=str(folders_root), create_files=True)
    original = probe.versions_state()
    original_targets = _targets_by_label(original)
    backup, _sync = _export(tmp_path)

    # Simulate wLib 1.3.0: strip the new version keys from launch_targets and
    # remove one ordinary target, leaving the kept folder intact on disk.
    older = copy.deepcopy(backup)
    games = older["games"]
    assert isinstance(games, list)
    for game in games:
        targets = game.get("launch_targets")
        assert isinstance(targets, list)
        kept_list = []
        for target in targets:
            if target.get("label") == "Config":
                continue
            for key in ("version", "install_root", "version_kind"):
                _ = target.pop(key, None)
            kept_list.append(target)
        game["launch_targets"] = kept_list

    _ = probe.import_file(_write(tmp_path, "older-backup.json", older), "backup")
    after = probe.versions_state()
    after_targets = _targets_by_label(after)
    assert set(after_targets) == {"v0.8", "JP 0.9"}
    for label in ("v0.8", "JP 0.9"):
        for col in ("exe_path", "version", "install_root", "version_kind"):
            assert after_targets[label][col] == original_targets[label][col]
    # Device-local events and keep limit survive the import untouched.
    assert _events(after) == list(probe.GAME_VERSIONS_EVENTS)
    assert (
        cast(Mapping[str, object], after["settings"])["previous_versions_keep"] == "2"
    )
    assert (folders_root / "kept-0.8" / "kept-marker.txt").is_file()


def test_schema_diff_requires_version_columns_and_table() -> None:
    current_schema = probe.schema()
    assert (
        compat_check._schema_problems(
            "schema", compat_check.REQUIRED_VERSION_SCHEMA, current_schema
        )
        == []
    )
    # Dropping or renaming a version column of game_launch_targets must fail.
    broken = copy.deepcopy(current_schema)
    launch_targets = cast(dict[str, object], broken["table:game_launch_targets"])
    cols = cast(dict[str, object], launch_targets["columns"])
    _ = cols.pop("version_kind")
    problems = compat_check._schema_problems(
        "schema", compat_check.REQUIRED_VERSION_SCHEMA, broken
    )
    assert any("game_launch_targets.version_kind" in item for item in problems)

# SPDX-License-Identifier: GPL-3.0-or-later
"""Smoke tests of the source-rich compatibility fixtures.

`probe.seed_source_rich()` writes every per-game preference column of the
multisource milestone, protected blanks, two DLsite editions of one game, an
offline local game and device-local account data
(verify-multisource-metadata-integration). These tests run on this tree only:
the fixture survives its own round trip, a file an older wLib writes (no newer
keys) keeps the newer choices, an explicit clear still clears, and account
data never leaves the device. `scripts/compat_check.py --only source-rich`
crosses the same library with the baseline release.
"""

from __future__ import annotations

import copy
import json
import sys
from collections.abc import Mapping
from pathlib import Path

import pytest

COMPAT_DIR = Path(__file__).resolve().parent
if str(COMPAT_DIR) not in sys.path:
    sys.path.insert(0, str(COMPAT_DIR))

import probe  # noqa: E402

RICH_SETTINGS = (
    "metadata_field_order",
    "game_tracking_policy",
    "download_policy",
    "discover_hidden",
    "discover_saved_searches",
    "discover_taste",
    "discover_seen_until",
    "stats_enabled",
)
# `latest_site` values the oldest supported release (v1.1.0) knows.
LEGACY_LATEST_SITES = frozenset(
    {"", "both", "f95", "lc", "dlsite", "vndb", "ryuugames"}
)
RICH_TITLE = "Compat Rich Choices"


def _value(raw: object) -> object:
    """A stored value in comparable form: JSON text decoded, blank kept apart."""
    if isinstance(raw, str) and raw.strip()[:1] in ("{", "["):
        return json.loads(raw)
    return raw


def _rich(dump: Mapping[str, object]) -> dict[str, dict[str, object]]:
    games = dump["games"]
    assert isinstance(games, list)
    titles = {str(game["title"]) for game in games}
    assert len(titles) == len(games), "a round trip made a duplicate game"
    return {
        str(game["title"]): {
            column: _value(game.get(column)) for column in probe.RICH_COLUMNS
        }
        for game in games
    }


def _settings(dump: Mapping[str, object]) -> dict[str, object]:
    settings = dump["settings"]
    assert isinstance(settings, Mapping)
    return {key: _value(settings.get(key)) for key in RICH_SETTINGS}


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


def _game(data: Mapping[str, object], title: str) -> dict[str, object]:
    games = data["games"]
    assert isinstance(games, list)
    for game in games:
        if game["metadata"].get("title") == title:
            return game
    raise AssertionError(f"{title} is not in the file")


def _reset_library() -> None:
    from contextlib import closing

    from core import database

    database.init_db()
    with closing(database.get_connection()) as conn:
        _ = conn.execute("DELETE FROM games")
        _ = conn.execute("DELETE FROM game_links")
        for table in ("removed_play_sessions", "removed_games", "forgotten_games"):
            _ = conn.execute(f"DELETE FROM {table}")
        _ = conn.execute(
            "DELETE FROM settings WHERE key IN ({})".format(
                ", ".join("?" for _ in RICH_SETTINGS)
            ),
            RICH_SETTINGS,
        )
        conn.commit()


def _history(dump: Mapping[str, object]) -> dict[str, object]:
    """The kept play history and every completion date."""
    games = dump["games"]
    assert isinstance(games, list)
    history = dump["play_history"]
    assert isinstance(history, dict)
    return {**history, "completed": {g["title"]: g["completed_at"] for g in games}}


def _strip_newer_keys(data: dict[str, object]) -> dict[str, object]:
    """The file as wLib 1.3.0 writes it: no key of the multisource milestone."""
    old = copy.deepcopy(data)
    games = old["games"]
    assert isinstance(games, list)
    for game in games:
        for column in probe.RICH_COLUMNS:
            _ = game["metadata"].pop(column, None)
        _ = game["user_state"].pop("completed_at", None)
    _ = old.pop("play_history", None)
    settings = old.get("settings")
    if isinstance(settings, dict):
        general = settings.get("general")
        if isinstance(general, dict):
            for key in RICH_SETTINGS:
                _ = general.pop(key, None)
    return old


@pytest.fixture
def rich(
    tmp_path: Path,
) -> tuple[dict[str, object], dict[str, object], dict[str, object]]:
    _ = probe.seed_source_rich()
    original = probe.dump()
    backup, sync = _export(tmp_path)
    return original, backup, sync


@pytest.mark.parametrize("kind", ["backup", "sync"])
def test_fixture_survives_its_own_round_trip(
    tmp_path: Path,
    rich: tuple[dict[str, object], dict[str, object], dict[str, object]],
    kind: str,
) -> None:
    original, backup, sync = rich
    data = backup if kind == "backup" else sync
    _reset_library()
    _ = probe.import_file(_write(tmp_path, f"{kind}.json", data), kind)
    after = probe.dump()
    assert _rich(after) == _rich(original)
    assert _settings(after) == _settings(original)
    assert _history(after) == _history(original)
    assert [game["uid"] for game in after["play_history"]["removed"]] == [
        probe.KEPT_UID
    ]
    assert after["play_history"]["forgotten"] == [probe.FORGOTTEN_UID]
    # Protected blanks stay apart: never written is not an explicit clear.
    cleared = _rich(after)["Compat Rich Cleared"]
    blank = _rich(after)["Compat Rich Never Written"]
    assert cleared["tracking_policy"] == {} and blank["tracking_policy"] in ("", None)
    assert cleared["metadata_personal_fields"] == []
    # Both DLsite editions arrive; the chosen one stays chosen.
    game = next(g for g in after["games"] if g["title"] == RICH_TITLE)
    editions = sorted(
        link["id"] for link in game["links"] if link["source"] == "dlsite"
    )
    assert editions == ["RJ01000201", "RJ01000202"]
    assert _value(game["source_listings"]) == {"dlsite": "RJ01000202"}


def test_files_hold_no_account_data_and_legacy_values_only(
    rich: tuple[dict[str, object], dict[str, object], dict[str, object]],
) -> None:
    _original, backup, sync = rich
    for data in (backup, sync):
        text = json.dumps(data)
        assert probe.ACCOUNT_MARKER not in text
        assert "dlsite_session" not in text and "pixeldrain_api_key" not in text
        assert "dlsite_purchases" not in text
        games = data["games"]
        assert isinstance(games, list)
        for game in games:
            metadata = game["metadata"]
            assert str(metadata.get("latest_site") or "") in LEGACY_LATEST_SITES
            # F95 and LC identities travel only in f95_url and lc_url.
            sources = {str(link.get("source")) for link in metadata.get("links") or []}
            assert not sources & {"f95", "lc"}, metadata["title"]
        rich_game = _game(data, RICH_TITLE)["metadata"]
        assert rich_game["f95_url"].endswith(".100201/")
        assert rich_game["lc_url"] == "https://lewdcorner.com/threads/200201/"
    assert probe.account_state() == {
        "settings": ["dlsite_session", "pixeldrain_api_key"],
        "purchases": 1,
    }


@pytest.mark.parametrize("kind", ["backup", "sync"])
def test_older_file_keeps_newer_choices_and_takes_legacy_edit(
    tmp_path: Path,
    rich: tuple[dict[str, object], dict[str, object], dict[str, object]],
    kind: str,
) -> None:
    original, backup, sync = rich
    old = _strip_newer_keys(backup if kind == "backup" else sync)
    # The older device marked the game completed.
    user_state = _game(old, RICH_TITLE)["user_state"]
    assert isinstance(user_state, dict)
    user_state["play_status"] = "Completed"
    user_state["finished_version"] = "1.1"
    if kind == "sync":
        # A sync merge takes the newer side.
        _game(old, RICH_TITLE)["sync_modified_at"] = "2099-01-01T00:00:00Z"
    _ = probe.import_file(_write(tmp_path, "old.json", old), kind)
    after = probe.dump()
    assert _rich(after) == _rich(original)
    assert _settings(after) == _settings(original)
    assert _history(after) == _history(original)
    game = next(g for g in after["games"] if g["title"] == RICH_TITLE)
    assert game["play_status"] == "Completed"
    assert game["finished_version"] == "1.1"
    assert probe.account_state()["purchases"] == 1


@pytest.mark.parametrize("kind", ["backup", "sync"])
def test_explicit_clear_travels_and_null_keeps(
    tmp_path: Path,
    rich: tuple[dict[str, object], dict[str, object], dict[str, object]],
    kind: str,
) -> None:
    original, backup, sync = rich
    data = copy.deepcopy(backup if kind == "backup" else sync)
    cleared = _game(data, RICH_TITLE)["metadata"]
    assert isinstance(cleared, dict)
    for column in probe.RICH_COLUMNS:
        if column in ("metadata_locked", "locked_fields"):
            continue
        cleared[column] = [] if column == "metadata_personal_fields" else {}
    blank = _game(data, "Compat Rich Offline Local")["metadata"]
    assert isinstance(blank, dict)
    for column in ("tracking_policy", "gallery_choice"):
        blank[column] = None
    if kind == "sync":
        for title in (RICH_TITLE, "Compat Rich Offline Local"):
            _game(data, title)["sync_modified_at"] = "2099-01-01T00:00:00Z"
    _ = probe.import_file(_write(tmp_path, "clear.json", data), kind)
    after = _rich(probe.dump())
    want = _rich(original)
    for column, value in after[RICH_TITLE].items():
        if column in ("metadata_locked", "locked_fields"):
            assert value == want[RICH_TITLE][column]
        elif column == "tag_edits":
            assert value == {"removed": [], "added": []}
        elif column in ("gallery_choice", "tag_policy"):
            # The stored form of an explicit return to automatic.
            assert value == {}, column
        else:
            assert value in ({}, []), column
    assert after["Compat Rich Offline Local"] == want["Compat Rich Offline Local"]

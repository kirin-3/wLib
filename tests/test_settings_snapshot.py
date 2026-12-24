# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for database.settings_snapshot() and single-read Api.get_settings()."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from core import database
from core.api import Api
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)
from core.render_mode import GRAPHICS_FALLBACK_SETTING, GRAPHICS_RENDERING_SETTING


@pytest.fixture(autouse=True)
def _init_test_db() -> None:
    database.init_db()


def test_settings_snapshot_reads_values_and_missing_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database.update_settings({"alpha": "1", "beta": "hello"})

    connections = 0
    real_get_connection = database.get_connection

    def counting_get_connection():
        nonlocal connections
        connections += 1
        return real_get_connection()

    monkeypatch.setattr(database, "get_connection", counting_get_connection)

    with database.settings_snapshot():
        assert database.get_setting("alpha") == "1"
        assert database.get_setting("beta") == "hello"
        assert database.get_setting("missing_key") is None
        assert connections == 1


def test_settings_snapshot_does_not_leak_to_other_threads() -> None:
    database.update_setting("shared_key", "before")
    inside_snapshot = threading.Event()
    other_thread_done = threading.Event()
    other_thread_result: list[str | None] = []

    def worker() -> None:
        inside_snapshot.wait(timeout=5)
        database.update_setting("shared_key", "from_other_thread")
        other_thread_result.append(database.get_setting("shared_key"))
        other_thread_done.set()

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    try:
        with database.settings_snapshot():
            assert database.get_setting("shared_key") == "before"
            inside_snapshot.set()
            assert other_thread_done.wait(timeout=5)
            # This context keeps its own snapshot; the other thread did not see it.
            assert database.get_setting("shared_key") == "before"
            assert other_thread_result == ["from_other_thread"]
    finally:
        thread.join(timeout=5)

    # After exiting the snapshot, reads see the updated database value.
    assert database.get_setting("shared_key") == "from_other_thread"


def test_settings_snapshot_write_inside_block_clears_snapshot() -> None:
    database.update_settings({"k1": "old1", "k2": "old2"})

    with database.settings_snapshot():
        assert database.get_setting("k1") == "old1"
        database.update_setting("k1", "new1")
        assert database.get_setting("k1") == "new1"

    with database.settings_snapshot():
        assert database.get_setting("k2") == "old2"
        database.update_settings({"k2": "new2", "k3": "added"})
        assert database.get_setting("k2") == "new2"
        assert database.get_setting("k3") == "added"


def _make_api() -> Api:
    database.update_settings(
        {
            SOURCES_RESOLVED_ONCE_SETTING: "1",
            SOURCE_TAGS_MERGED_ONCE_SETTING: "1",
        }
    )
    return Api()


def _compare_with_and_without_snapshot(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> tuple[dict[str, object], int]:
    real_get_connection = database.get_connection
    connections = 0

    def counting_get_connection():
        nonlocal connections
        connections += 1
        return real_get_connection()

    monkeypatch.setattr(database, "get_connection", counting_get_connection)
    with_snap = api.get_settings()
    snap_connections = connections

    @contextmanager
    def noop_snapshot() -> Iterator[dict[str, str]]:
        yield {}

    monkeypatch.setattr(database, "settings_snapshot", noop_snapshot)
    without_snap = api.get_settings()
    assert with_snap == without_snap
    return with_snap, snap_connections


def test_get_settings_matches_without_snapshot_on_empty_db(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = _make_api()
    payload, connections = _compare_with_and_without_snapshot(api, monkeypatch)
    assert isinstance(payload["providers"], list)
    assert connections <= 10


def test_get_settings_matches_without_snapshot_with_stored_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lib_dir = tmp_path / "games"
    dl_dir = tmp_path / "downloads"
    in_app_dir = tmp_path / "in-app"
    lib_dir.mkdir()
    dl_dir.mkdir()
    in_app_dir.mkdir()

    database.update_settings(
        {
            "proton_path": str(tmp_path / "proton"),
            "wine_prefix_path": str(tmp_path / "prefix"),
            "custom_play_statuses": json.dumps(["Replay", "Favorites"]),
            "collections": json.dumps(["Sci-Fi", "Short"]),
            "library_filter_presets": json.dumps(
                [{"id": "p1", "name": "Unplayed", "filters": {"status": "Not Started"}}]
            ),
            "tag_colors": json.dumps({"rpg": "teal"}),
            "save_backup_keep": "5",
            "enable_logging": "true",
            "sandbox_new_games": "true",
            "block_network_new_games": "true",
            "gamemode_enabled": "true",
            "mangohud_enabled": "true",
            "html_builtin_player": "false",
            "web_player_devtools": "false",
            "pre_launch_command": "echo pre",
            "post_exit_command": "echo post",
            "launch_commands_review": "1",
            "update_notifications": "off",
            "library_folders": json.dumps([str(lib_dir)]),
            "library_folder": str(lib_dir),
            "library_folder_pattern": "{title} ({version})",
            "downloads_folder": str(dl_dir),
            "in_app_download_folder": str(in_app_dir),
            "download_detection_enabled": "false",
            "storage_recount_after_changes": "true",
            "catalog_enabled": "0",
            "lc_enabled": "true",
            "lc_plus_mode": "yes",
            "lc_plus_detected": "plus",
            "lc_plus_detected_at": "2026-12-01T12:00:00Z",
            GRAPHICS_RENDERING_SETTING: "software",
            GRAPHICS_FALLBACK_SETTING: json.dumps(
                {"at": "2026-12-01T10:00:00Z", "reason": "crash", "message": "boom"}
            ),
            "whats_new_seen_version": "1.2.0",
        }
    )

    api = _make_api()
    payload, connections = _compare_with_and_without_snapshot(api, monkeypatch)
    assert payload["enable_logging"] is True
    assert payload["block_network_new_games"] is True
    assert payload["save_backup_keep"] == 5
    assert payload["collections"] == ["Sci-Fi", "Short"]
    assert payload["downloads_folder_exists"] is True
    assert payload["lc_plus"] is True
    assert connections <= 10


def test_gallery_game_links_and_settings_share_one_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database.update_setting("alpha", "first")
    gid = database.add_game("G", "")
    assert gid is not None
    database.replace_game_links(gid, "user", [{"url": "https://vndb.org/v77"}])
    links = database.get_game_links(gid)
    assert links
    connect = database.get_connection
    opened = []

    def track_connection():
        conn = connect()
        opened.append(conn)
        return conn

    monkeypatch.setattr(database, "get_connection", track_connection)
    with database.game_with_settings(gid) as game:
        assert game and game["links"] == links and game["title"] == "G"
        assert database.get_setting("alpha") == "first"
        assert len(opened) == 1
        assert not opened[0].in_transaction
    database.update_setting("alpha", "next")
    with database.game_with_settings(gid):
        assert database.get_setting("alpha") == "next"

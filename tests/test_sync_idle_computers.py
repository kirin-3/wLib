# SPDX-License-Identifier: GPL-3.0-or-later
"""Two synced computers that work out different values from a game's sites.

Each has its own choice of sites, catalog and page reads. The values that a
background pass works out after a sync are no change of the user: uploading
them would make the computers take turns forever.
"""

import json
import shutil
import sqlite3
from contextlib import closing

import pytest

from core import database, source_choices
from core.sources.resolve import extract_f95_page_values, store_page_values_for_url
from core.sources.service import SourceResolveService, resolve_games
from tests.test_play_history_sync import Computer
from tests.test_sources_service import (  # noqa: F401  (a fixture)
    env_with_catalog,  # pyright: ignore[reportUnusedImport]
)

F95 = "https://f95zone.to/threads/100/"
LC = "https://lewdcorner.com/threads/200/"


@pytest.fixture
def pair(tmp_path, monkeypatch, env_with_catalog):  # noqa: F811
    folder = tmp_path / "cloud"
    folder.mkdir()
    a = Computer(tmp_path, "a", folder, monkeypatch)
    b = Computer(tmp_path, "b", folder, monkeypatch)
    resolver = SourceResolveService()

    def pulled() -> None:
        # What the app does after each download.
        source_choices.forget_sites_off()
        resolver.enqueue(None)
        assert resolver.wait_idle()

    for computer in (a, b):
        computer.manager._on_pull = pulled
        _ = shutil.copy(env_with_catalog[1], computer.path.parent / "catalog.db")
    a.add("Alpha", f95_url=F95, lc_url=LC)
    database.update_setting("lc_enabled", "1")
    source_choices.forget_sites_off()
    _ = resolve_games()
    yield a, b, folder / "wlib-library.json"
    resolver.shutdown()
    source_choices.forget_sites_off()


def rounds(a: Computer, b: Computer, path, count: int = 4) -> list[bytes]:
    """The sync file after each turn of the two computers."""
    files = []
    for _ in range(count):
        for computer in (a, b):
            computer.use()
            source_choices.forget_sites_off()
            assert computer.sync() == "idle"
            files.append(path.read_bytes())
    return files


def test_a_site_turned_off_on_one_computer_causes_no_uploads(pair):
    a, b, path = pair
    b.use()
    database.update_setting("sources_override_enabled", "true")
    database.update_setting("sources_off_override", json.dumps(["lc"]))
    assert len(set(rounds(a, b, path))) == 1
    assert "lctag" in str(a.game("Alpha")["tags"])
    assert "lctag" not in str(b.game("Alpha")["tags"])


def test_a_newer_catalog_on_one_computer_causes_no_uploads(pair):
    a, b, path = pair
    with closing(sqlite3.connect(b.path.parent / "catalog.db")) as conn, conn:
        _ = conn.execute("UPDATE f95_threads SET creator = 'New Dev'")
    assert len(set(rounds(a, b, path))) == 1
    assert a.game("Alpha")["developer"] == "F95 Dev"
    assert b.game("Alpha")["developer"] == "New Dev"


def test_a_page_read_on_one_computer_is_uploaded_once(pair):
    a, b, path = pair
    _ = rounds(a, b, path)
    a.use()
    store_page_values_for_url("f95", F95, extract_f95_page_values({"rating": 4.7}))
    # The user refreshed the game's information on this computer.
    assert resolve_games().changed_ids
    assert a.manager.local_changed()
    assert len(set(rounds(a, b, path))) == 1
    assert str(a.game("Alpha")["rating"]).startswith("4.7")

    # A real edit still reaches the other computer, in both directions.
    a.use()
    database.update_game(1, {"progress": "from A"})
    _ = rounds(a, b, path, 1)
    assert b.game("Alpha")["progress"] == "from A"
    database.update_game(1, {"progress": "from B"})
    after = rounds(a, b, path, 2)
    assert a.game("Alpha")["progress"] == "from B"
    assert len(set(after[1:])) == 1


def test_an_edit_that_waits_for_its_upload_survives_a_background_pass(pair):
    a, _b, _path = pair
    a.sync()
    a.use()
    database.update_game(1, {"progress": "typed"})
    before = database.get_setting("sync_local_modified_at")
    store_page_values_for_url("f95", F95, extract_f95_page_values({"rating": 4.7}))
    assert resolve_games(background=True).changed_ids == [1]
    assert database.get_setting("sync_local_modified_at") == before
    assert a.manager.local_changed()


def test_no_sync_change_leaves_a_missing_time_missing(pair):
    a, _b, _path = pair
    a.use()
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute("DELETE FROM settings WHERE key = 'sync_local_modified_at'")
        _ = conn.execute("BEGIN IMMEDIATE") if not conn.in_transaction else None
        with database.no_sync_change(conn):
            _ = conn.execute("UPDATE games SET developer = 'Someone'")
    assert database.get_setting("sync_local_modified_at") is None


def test_a_cover_link_that_the_user_cleared_is_not_filled_again(pair):
    a, b, path = pair
    _ = rounds(a, b, path)
    assert b.game("Alpha")["cover_image_path"] == "https://f95/cover.jpg"
    a.use()
    database.update_game(1, {"cover_image_path": ""})
    _ = rounds(a, b, path)
    assert a.game("Alpha")["cover_image_path"] == ""
    assert b.game("Alpha")["cover_image_path"] == ""

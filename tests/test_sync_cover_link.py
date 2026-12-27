# SPDX-License-Identifier: GPL-3.0-or-later
"""A cover link that the user clears stays cleared on every synced computer."""

import json

import pytest

from core import database
from core.library_backup import COVER_CLEARED_KEY, build_library_backup
from tests.test_play_history_sync import Computer

LINK = "https://img.example/cover.jpg"


@pytest.fixture
def pair(tmp_path, monkeypatch):
    folder = tmp_path / "cloud"
    folder.mkdir()
    a = Computer(tmp_path, "a", folder, monkeypatch)
    b = Computer(tmp_path, "b", folder, monkeypatch)
    game_id = a.add()
    database.update_game(game_id, {"cover_image_path": LINK})
    a.sync()
    b.sync()
    return a, b, folder / "wlib-library.json"


def change(computer: Computer, **fields: object) -> None:
    database.update_game(int(str(computer.game()["id"])), fields)


def cover(computer: Computer) -> str:
    return str(computer.game()["cover_image_path"] or "")


def test_a_cleared_link_reaches_the_other_computer_and_never_comes_back(pair):
    a, b, _path = pair
    assert cover(b) == LINK
    change(a, cover_image_path="")
    a.sync()
    b.sync()
    assert cover(b) == ""
    change(b, progress="hello")
    b.sync()
    a.sync()
    assert cover(a) == ""
    # A new link travels again.
    change(b, cover_image_path=LINK + "?2")
    b.sync()
    a.sync()
    assert cover(a) == LINK + "?2"


def test_a_blank_link_from_an_older_wlib_clears_nothing(pair):
    a, b, path = pair
    change(a, cover_image_path="")
    a.sync()
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["games"][0]["metadata"].pop(COVER_CLEARED_KEY) is True
    path.write_text(json.dumps(document), encoding="utf-8")
    b.sync()
    assert cover(b) == LINK


def test_a_cover_file_of_one_computer_changes_no_other_cover(pair):
    a, b, path = pair
    change(a, cover_image_path="/home/a/cover.jpg")
    a.sync()
    metadata = json.loads(path.read_text(encoding="utf-8"))["games"][0]["metadata"]
    assert metadata["cover_image_path"] == ""
    assert COVER_CLEARED_KEY not in metadata
    b.sync()
    assert cover(b) == LINK
    # The other computer clears its link: the file of this one stays.
    change(b, cover_image_path="")
    b.sync()
    a.sync()
    assert cover(a) == "/home/a/cover.jpg"


def test_a_link_with_a_temporary_key_survives_an_edit_on_the_other_computer(pair):
    a, b, _path = pair
    signed = LINK + "?token=abc&expires=1"
    change(b, cover_image_path="")
    b.sync()
    a.sync()
    change(b, cover_image_path=signed)
    b.sync()
    a.sync()
    # The link never leaves its computer, so the other one has no cover link.
    assert cover(a) == ""
    change(a, progress="hello")
    a.sync()
    b.sync()
    assert b.game()["progress"] == "hello"
    assert cover(b) == signed


def test_merge_once_keeps_a_link(pair):
    a, b, _path = pair
    change(a, cover_image_path="")
    change(b, progress="both sides changed")
    a.sync()
    assert b.sync() == "needs_choice"
    assert b.sync("merge-once") == "idle"
    assert cover(b) == LINK


def test_a_restored_copy_brings_the_blank_link_back(pair):
    a, b, _path = pair
    change(a, cover_image_path="")
    a.sync()
    b.sync()
    change(a, cover_image_path=LINK)
    a.sync()
    b.sync()
    assert cover(b) == LINK
    copy = b.manager.list_snapshots()["snapshots"][0]["name"]
    assert b.manager.restore_snapshot(copy)["success"] is True
    assert cover(b) == ""


def test_the_mark_stands_only_beside_a_blank_link(pair):
    a, _b, _path = pair
    a.use()
    assert COVER_CLEARED_KEY not in build_library_backup({})["games"][0]["metadata"]
    change(a, cover_image_path="")
    metadata = build_library_backup({})["games"][0]["metadata"]
    assert metadata[COVER_CLEARED_KEY] is True
    assert metadata["cover_image_path"] == ""

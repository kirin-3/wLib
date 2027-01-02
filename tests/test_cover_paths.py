# SPDX-License-Identifier: GPL-3.0-or-later
"""Paths in the cover link become own covers while own covers sync."""

from __future__ import annotations

import json
import os
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest

from core import cover_paths, cover_sync, database, game_covers
from core.cover_paths import full_path
from core.thread_details import BASELINE_COLUMN
from tests.cover_computers import CoverComputer, png, references
from tests.test_cover_sync import Clock, clock  # noqa: F401

LINK = "https://attachments.f95zone.to/2024/01/1_cover.png"


@pytest.mark.parametrize(
    ("text", "windows", "path"),
    [
        ("/covers/a.png", False, "/covers/a.png"),
        (" /covers/a.png ", False, "/covers/a.png"),
        ("file:///covers/a%20b.png", False, "/covers/a b.png"),
        ("file://localhost/covers/a.png", False, "/covers/a.png"),
        ("file://NAS/covers/a.png", False, None),
        (r"Z:\covers\a.png", False, r"Z:\covers\a.png"),
        (r"Z:\covers\a.png", True, r"Z:\covers\a.png"),
        ("file:///Z:/covers/a%20b.png", True, r"Z:\covers\a b.png"),
        ("file://NAS/covers/a.png", True, r"\\NAS\covers\a.png"),
        (r"\\NAS\covers\a.png", True, r"\\NAS\covers\a.png"),
        ("cover.png", False, None),
        ("../cover.png", True, None),
        ("file:cover.png", False, None),
    ],
)
def test_full_path(text: str, windows: bool, path: str | None) -> None:
    assert full_path(text, windows=windows) == path


@pytest.fixture
def places(tmp_path: Path) -> tuple[Path, Path]:
    folder, drive = tmp_path / "cloud", tmp_path / "drive"
    folder.mkdir()
    drive.mkdir()
    return folder, drive


def picture(drive: Path, content: str, *, hours: float = 48) -> Path:
    file = drive / f"{content}.png"
    _ = file.write_bytes(png(content))
    stamp = time.time() - hours * 3600
    os.utime(file, (stamp, stamp))
    return file


def type_path(computer: CoverComputer, path: object, title: str = "Game") -> None:
    """A cover link as an older wLib stored it."""
    number = computer.number(title)
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute(
            "UPDATE games SET cover_image_path = ? WHERE id = ?", (str(path), number)
        )


def switch_on(computer: CoverComputer) -> None:
    computer.use()
    computer.manager.covers.turned_on()
    computer.share(True)
    computer.settle()
    computer.settle()


def computer(
    root: Path, name: str, folder: Path, patch: pytest.MonkeyPatch
) -> CoverComputer:
    return CoverComputer(root, name, folder, patch, share=False)


def test_a_path_becomes_an_own_cover_on_both_computers(
    tmp_path: Path, places: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, drive = places
    file = picture(drive, "typed")
    before = file.read_bytes(), file.stat().st_mtime_ns
    a, b = (computer(tmp_path, name, folder, monkeypatch) for name in "ab")
    _ = a.add()
    a.settle()
    b.settle()
    for one in (a, b):
        type_path(one, file)
        one.settle("use-local")
    switch_on(a)
    assert a.shown() == png("typed")
    assert a.game()["cover_image_path"] == ""
    assert a.manager.covers.paths.left() == []
    switch_on(b)
    for one in (a, b, a, b):
        one.settle()
        assert not one.changed()
    assert a.known() == b.known(), "the same file is the same picture and time"
    assert b.shown() == png("typed") and b.game()["cover_image_path"] == ""
    assert (file.read_bytes(), file.stat().st_mtime_ns) == before
    # The file is not needed any more.
    file.unlink()
    a.settle()
    assert a.shown() == png("typed")


def test_the_link_follows_the_sources_again(
    tmp_path: Path, places: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, drive = places
    a = computer(tmp_path, "a", folder, monkeypatch)
    _ = a.add()
    type_path(a, picture(drive, "typed"))
    number = a.number()
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute(
            f"UPDATE games SET {BASELINE_COLUMN} = ?, {database.PERSONAL_FIELDS_COLUMN} = ? WHERE id = ?",
            (
                json.dumps({"cover_image_path": LINK, "developer": "Kept"}),
                json.dumps(["cover_image_path", "developer"]),
                number,
            ),
        )
    resolved: list[tuple[object, ...]] = []
    monkeypatch.setattr(
        "core.sources.service.resolve_games",
        lambda ids, **options: resolved.append((list(ids), options)),
    )
    switch_on(a)
    game = a.game()
    assert game["cover_image_path"] == ""
    assert json.loads(str(game[BASELINE_COLUMN])) == {"developer": "Kept"}
    assert "cover_image_path" not in str(game[database.PERSONAL_FIELDS_COLUMN])
    assert resolved == [([number], {"background": True})]


@pytest.mark.parametrize("lock", ["whole", "field"])
def test_a_locked_link_is_only_emptied(
    tmp_path: Path,
    places: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    lock: str,
) -> None:
    folder, drive = places
    a = computer(tmp_path, "a", folder, monkeypatch)
    _ = a.add()
    type_path(a, picture(drive, "typed"))
    column, value = (
        ("metadata_locked", 1)
        if lock == "whole"
        else ("locked_fields", json.dumps(["cover"]))
    )
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute(f"UPDATE games SET {column} = ?", (value,))
    before = a.game()[column]
    switch_on(a)
    assert a.shown() == png("typed")
    assert a.game()["cover_image_path"] == "" and a.game()[column] == before


def test_a_game_with_a_local_cover_keeps_it(
    tmp_path: Path, places: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, drive = places
    a = computer(tmp_path, "a", folder, monkeypatch)
    _ = a.add()
    a.set_cover("picked")
    type_path(a, drive / "not there.png")
    switch_on(a)
    assert a.shown() == png("picked") and a.game()["cover_image_path"] == ""
    assert a.manager.covers.paths.left() == []


def test_a_drive_that_is_gone_and_comes_back(
    tmp_path: Path,
    places: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    clock: Clock,  # noqa: F811
) -> None:
    folder, drive = places
    a, b = (computer(tmp_path, name, folder, monkeypatch) for name in "ab")
    for title in ("Game", "Text", "Broken"):
        _ = a.add(title)
    a.settle()
    b.settle()
    path = drive / "later.png"
    type_path(a, path)
    type_path(a, "just words", "Text")
    broken = drive / "broken.png"
    _ = broken.write_text("no image")
    type_path(a, broken, "Broken")
    switch_on(a)
    assert a.manager.status()["state"] == "idle"
    left = {str(row["title"]): row for row in a.manager.covers.paths.left()}
    assert list(left) == ["Broken", "Game", "Text"]
    assert all(row["reason"] for row in left.values())
    assert len({str(row["reason"]) for row in left.values()}) == 3
    # Another computer brings a link for the game: the path stays.
    database.update_game(b.number(), {"cover_image_path": LINK})
    b.settle()
    a.settle()
    assert a.game()["cover_image_path"] == str(path)
    _ = picture(drive, "later")
    a.settle()
    a.settle()
    assert a.shown() == png("later") and a.game()["cover_image_path"] != str(path)
    assert [row["title"] for row in a.manager.covers.paths.left()] == ["Broken", "Text"]
    reference = references(folder / "wlib-library.json")["Game"]
    known = a.known()
    assert known is not None and reference == known.payload()


def test_without_the_switch_a_link_replaces_a_path(
    tmp_path: Path, places: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, drive = places
    a, b = (computer(tmp_path, name, folder, monkeypatch) for name in "ab")
    _ = a.add()
    a.settle()
    b.settle()
    type_path(a, picture(drive, "typed"))
    a.settle()
    b.settle()
    database.update_game(b.number(), {"cover_image_path": LINK})
    b.settle()
    a.settle()
    assert a.game()["cover_image_path"] == LINK and a.shown() is None


def test_a_read_that_blocks_holds_up_nothing(
    tmp_path: Path, places: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, drive = places
    a = computer(tmp_path, "a", folder, monkeypatch)
    _ = a.add()
    _ = a.add("Second")
    a.set_cover("picked", "Second")
    type_path(a, picture(drive, "typed"))
    go_on, original = threading.Event(), game_covers.read_cover_preview

    def slow(path: str) -> tuple[bytes, int]:
        assert go_on.wait(20)
        return original(path)

    monkeypatch.setattr(cover_sync, "PATH_WAIT_SECONDS", 0.2)
    monkeypatch.setattr(cover_paths.game_covers, "read_cover_preview", slow)
    before = time.monotonic()
    switch_on(a)
    assert time.monotonic() - before < 5
    assert len(list((folder / "wlib-covers").iterdir())) == 1, "the other cover is up"
    assert [row["reason"] for row in a.manager.covers.paths.left()] == [""]
    go_on.set()
    thread = a.manager.covers.paths._thread
    assert thread is not None
    thread.join(20)
    a.settle()
    a.settle()
    assert a.shown() == png("typed")
    assert len(list((folder / "wlib-covers").iterdir())) == 2


def test_an_edit_during_the_read_wins(
    tmp_path: Path, places: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, drive = places
    a = computer(tmp_path, "a", folder, monkeypatch)
    number = a.add()
    type_path(a, picture(drive, "typed"))
    original = game_covers.read_cover_preview

    def edited(path: str) -> tuple[bytes, int]:
        database.update_game(number, {"cover_image_path": LINK})
        return original(path)

    monkeypatch.setattr(cover_paths.game_covers, "read_cover_preview", edited)
    switch_on(a)
    assert a.game()["cover_image_path"] == LINK and a.shown() is None
    assert not list(game_covers.covers_dir().glob("*.png"))

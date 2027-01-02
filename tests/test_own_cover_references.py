# SPDX-License-Identifier: GPL-3.0-or-later
"""The sync file says which own cover belongs to a game; the newest choice wins."""

from __future__ import annotations

import os
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from core import database, game_covers, library_backup
from core.library_backup import apply_library_backup, load_library_backup
from core.own_covers import utc_text
from tests.cover_computers import (
    CoverComputer,
    document,
    references,
    without_references,
)

Three = tuple[CoverComputer, CoverComputer, CoverComputer, Path]


@pytest.fixture
def three(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Three:
    """Three computers with the same game and no covers yet."""
    folder = tmp_path / "cloud"
    folder.mkdir()
    a, b, c = (CoverComputer(tmp_path, name, folder, monkeypatch) for name in "abc")
    _ = a.add()
    for computer in (a, b, c):
        computer.settle()
    return a, b, c, folder / "wlib-library.json"


def in_an_hour() -> str:
    return utc_text(datetime.now(UTC) + timedelta(hours=1))


def assert_quiet(*computers: CoverComputer, path: Path) -> None:
    """Every computer knows the same covers, and no sync writes again."""
    for computer in computers * 2:
        computer.settle()
    before = os.stat(path).st_mtime_ns, path.read_bytes()
    for computer in computers * 2:
        assert computer.sync() == "idle" and not computer.changed()
    assert (os.stat(path).st_mtime_ns, path.read_bytes()) == before
    assert len({str(computer.known()) for computer in computers}) == 1


def test_a_cover_reaches_the_other_computers(three: Three) -> None:
    a, b, c, path = three
    a.set_cover("one")
    a.settle()
    known = a.known()
    assert known is not None and references(path) == {"Game": known.payload()}
    b.settle()
    assert b.known() == known and not b.changed()
    assert_quiet(a, b, c, path=path)


def test_a_later_choice_wins_in_each_direction(three: Three) -> None:
    a, b, c, path = three
    a.set_cover("one")
    a.settle()
    b.settle()
    b.set_cover("two")
    newest = b.known()
    b.settle()
    a.settle()
    assert a.known() == newest
    assert_quiet(a, b, c, path=path)
    a.clear_cover()
    a.settle()
    b.settle()
    removed = b.known()
    assert removed is not None and removed.sha256 == ""
    assert_quiet(a, b, c, path=path)


@pytest.mark.parametrize("choice", ["use-remote", "use-local", "merge-once"])
@pytest.mark.parametrize("newest", ["here", "there"])
def test_every_answer_keeps_the_newest_cover(
    three: Three, choice: str, newest: str
) -> None:
    a, b, c, path = three
    first, second = (b, a) if newest == "here" else (a, b)
    first.set_cover("older")
    second.set_cover("newer")
    wanted = second.known()
    database.update_game(a.number(), {"progress": "from a"})
    database.update_game(b.number(), {"progress": "from b"})
    b.settle()
    assert a.sync() == "needs_choice"
    assert a.sync(choice) == "idle"
    assert a.known() == wanted
    assert references(path) == {"Game": wanted.payload() if wanted else None}
    # The library itself is the one of the answer.
    notes = {"use-remote": "from b", "use-local": "from a", "merge-once": "from b"}
    assert a.game()["progress"] == notes[choice]
    assert_quiet(a, b, c, path=path)


def test_the_first_connection_keeps_the_newest_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for choice in ("use-remote", "use-local", "merge-once"):
        root = tmp_path / choice
        folder = root / "cloud"
        folder.mkdir(parents=True)
        a = CoverComputer(root, "a", folder, monkeypatch)
        b = CoverComputer(root, "b", folder, monkeypatch)
        _ = b.add(f95_url="https://f95zone.to/threads/game.100/")
        b.set_cover("newer")
        wanted = b.known()
        b.settle()
        _ = a.add(f95_url="https://f95zone.to/threads/game.100/")
        assert a.sync() == "needs_choice" and a.sync(choice) == "idle"
        assert a.known() == wanted
        assert_quiet(a, b, path=folder / "wlib-library.json")


def test_a_computer_with_the_switch_off_passes_the_covers_on(three: Three) -> None:
    a, b, c, path = three
    c.share(False)
    a.set_cover("one")
    a.settle()
    wanted = references(path)
    c.settle()
    c.set_cover("only here")
    assert not c.changed()
    database.update_game(c.number(), {"rating_story": 5})
    c.settle()
    assert references(path) == wanted
    a.settle()
    b.settle()
    assert a.game()["rating_story"] == b.game()["rating_story"] == 5
    assert a.known() == b.known() == c.known()
    assert c.shown() is not None and c.shown() != a.shown()
    assert_quiet(a, b, c, path=path)


@pytest.mark.parametrize("sharing", [True, False])
def test_a_file_from_an_older_wlib_removes_nothing(three: Three, sharing: bool) -> None:
    a, b, c, path = three
    a.set_cover("one")
    a.settle()
    wanted = references(path)
    without_references(path, at=in_an_hour())
    assert references(path) == {"Game": None}
    # Also a computer that only passes the covers on puts them back.
    a.share(sharing)
    a.settle()
    assert a.known() is not None and a.shown() is not None
    assert references(path) == wanted
    assert_quiet(a, b, c, path=path)


def test_an_older_reference_in_the_file_leads_to_one_upload(three: Three) -> None:
    a, b, c, path = three
    a.set_cover("one")
    a.settle()
    older = path.read_bytes()
    a.set_cover("two")
    wanted = a.known()
    a.settle()
    # An old wLib uploads a library from before: an old reference, a new time.
    _ = path.write_bytes(older)
    content = document(path)
    content["sync"]["modified_at"] = in_an_hour()
    _ = path.write_text(library_backup.json.dumps(content), encoding="utf-8")
    writes: list[int] = []
    push = a.manager._push
    a.manager._push = lambda location, revision: (  # pyright: ignore[reportAttributeAccessIssue]
        writes.append(1),
        push(location, revision),
    )[1]
    for _ in range(3):
        a.settle()
    assert len(writes) == 1 and a.known() == wanted
    assert references(path) == {"Game": wanted.payload() if wanted else None}
    assert_quiet(a, b, c, path=path)


def test_a_reference_that_is_not_valid_changes_nothing(three: Three) -> None:
    a, b, c, path = three
    a.set_cover("one")
    a.settle()
    wanted = references(path)
    content = document(path)
    content["games"][0]["own_cover"]["sha256"] = "../../etc/passwd"
    content["sync"]["modified_at"] = in_an_hour()
    _ = path.write_text(library_backup.json.dumps(content), encoding="utf-8")
    a.settle()
    assert references(path) == wanted
    b.settle()
    assert b.known() == a.known()


def test_a_game_that_cannot_be_matched_keeps_its_own_cover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two local games have the title of the one in the file."""
    folder = tmp_path / "cloud"
    folder.mkdir()
    a = CoverComputer(tmp_path, "a", folder, monkeypatch)
    b = CoverComputer(tmp_path, "b", folder, monkeypatch)
    _ = a.add("Same", developer="Dev")
    a.set_cover("from a", "Same")
    a.settle()
    numbers = [b.add("Same", developer="Dev"), b.add("Same", developer="Dev")]
    for number in numbers:
        _ = b.files.joinpath("x.png").write_bytes(b"\x89PNG\r\n\x1a\n%d" % number)
        _ = game_covers.set_cover(number, str(b.files / "x.png"))
    before = {number: _known(number) for number in numbers}
    # wLib says that it kept the games apart; the sync itself worked.
    assert b.sync() == "needs_choice" and b.sync("merge-once") == "error"
    assert {number: _known(number) for number in numbers} == before
    shared = [game["own_cover"]["sha256"] for game in document(a_path(folder))["games"]]
    assert len(shared) == 3 and len(set(shared)) == 3


def _known(number: int) -> object:
    with closing(database.get_connection()) as conn:
        return database.get_own_cover(conn, number)


def a_path(folder: Path) -> Path:
    return folder / "wlib-library.json"


def test_a_deleted_game_takes_its_reference_along(three: Three) -> None:
    a, b, c, path = three
    _ = a.add("Stays")
    a.set_cover("one")
    a.settle()
    b.settle()
    a.remove()
    a.settle()
    b.settle()
    assert references(path) == {"Stays": None}
    assert [game["title"] for game in database.get_all_games()] == ["Stays"]
    for computer in (a, b, c, a, b, c):
        computer.settle()
        assert not computer.changed()


def test_a_sync_file_imported_by_hand_changes_no_cover(three: Three) -> None:
    a, b, _c, path = three
    a.set_cover("one")
    a.settle()
    b.use()
    _ = apply_library_backup(load_library_backup(str(path)))
    assert b.known() is None and b.shown() is None


def test_an_earlier_library_keeps_the_present_covers(three: Three) -> None:
    a, b, c, path = three
    b.set_cover("one")
    b.settle()
    a.settle()
    database.update_game(b.number(), {"progress": "new"})
    b.use()
    database.update_game(b.number(), {"progress": "new"})
    b.settle()
    a.settle()
    a.set_cover("two")
    wanted, shown = a.known(), a.shown()
    snapshots = a.manager.list_snapshots()["snapshots"]
    assert isinstance(snapshots, list) and snapshots
    assert a.manager.restore_snapshot(snapshots[-1]["name"])["success"]
    assert a.known() == wanted and a.shown() == shown
    assert_quiet(a, b, c, path=path)

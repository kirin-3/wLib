# SPDX-License-Identifier: GPL-3.0-or-later
"""The pictures of own covers move after the library, in the background."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import cover_sync, database, game_covers
from core.cover_store import FolderCoverStore
from core.library_sync import SyncManager
from core.own_covers import ENCRYPTION_OVERHEAD, utc_text
from core.sync_errors import SyncError
from tests.cover_computers import CoverComputer, png, references

Pair = tuple[CoverComputer, CoverComputer, Path]


class Clock:
    """The clock of the cover worker, which a test can move on."""

    def __init__(self) -> None:
        self.ahead: float = 0.0

    def monotonic(self) -> float:
        return time.monotonic() + self.ahead

    def time(self) -> float:
        return time.time() + self.ahead


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    fake = Clock()
    monkeypatch.setattr(
        cover_sync, "time", SimpleNamespace(monotonic=fake.monotonic, time=fake.time)
    )
    return fake


@pytest.fixture
def requests(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every request to the folder with the pictures, in order."""
    seen: list[str] = []
    for name in ("list", "get", "put", "delete"):
        original = getattr(FolderCoverStore, name)

        def call(
            self: FolderCoverStore,
            *args: object,
            _name: str = name,
            _original: Callable[..., object] = original,
        ) -> object:
            seen.append(_name)
            return _original(self, *args)

        monkeypatch.setattr(FolderCoverStore, name, call)
    return seen


@pytest.fixture
def pair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Pair:
    """Two computers that share covers, with the same game and no covers yet."""
    folder = tmp_path / "cloud"
    folder.mkdir()
    a, b = (CoverComputer(tmp_path, name, folder, monkeypatch) for name in "ab")
    _ = a.add()
    for computer in (a, b):
        computer.settle()
    return a, b, folder / "wlib-covers"


def files(folder: Path) -> list[str]:
    return sorted(os.listdir(folder)) if folder.exists() else []


def age(path: Path, hours: float = 2) -> None:
    stamp = time.time() - hours * 3600
    os.utime(path, (stamp, stamp))


def exchange(a: CoverComputer, b: CoverComputer) -> None:
    for computer in (a, b, a):
        computer.settle()


def retire_days_ago(days: float) -> None:
    since = utc_text(datetime.now(UTC) - timedelta(days=days))
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute("UPDATE retired_covers SET since = ?", (since,))


# Moving covers.


def test_a_cover_is_set_replaced_and_removed_on_both(pair: Pair) -> None:
    a, b, folder = pair
    assert files(folder) == [] and not folder.exists()
    a.set_cover("one")
    exchange(a, b)
    assert b.shown() == png("one")
    known = b.known()
    assert known is not None and files(folder) == [f"{known.sha256}.png"]
    b.set_cover("two")
    exchange(b, a)
    assert a.shown() == png("two")
    # The replaced file is gone here, and stays in the location for now.
    assert len(list(game_covers.covers_dir().glob("*.png"))) == 1
    assert len(files(folder)) == 2
    a.clear_cover()
    exchange(a, b)
    assert b.shown() is None and not list(game_covers.covers_dir().glob("*.png"))


def test_a_received_cover_has_the_time_of_the_choice(pair: Pair) -> None:
    a, b, _folder = pair
    a.set_cover("one")
    file = game_covers.cover_file(a.game()["cover_local"])
    assert file is not None
    a.settle()
    chosen = a.known()
    time.sleep(0.05)
    b.settle()
    got = game_covers.cover_file(b.game()["cover_local"])
    assert got is not None and chosen is not None
    assert cover_sync.own_covers.time_of_file(got[1].st_mtime) == chosen.changed_at


def test_a_received_cover_is_not_newer_after_a_new_connection(
    pair: Pair, tmp_path: Path
) -> None:
    a, b, folder = pair
    a.set_cover("one")
    exchange(a, b)
    b.use()
    _ = b.manager.disconnect()
    assert b.known() is None and b.shown() == png("one")
    a.set_cover("two")
    a.settle()
    b.use()
    assert b.manager.set_folder(str(folder.parent))["state"] == "idle"
    assert not database.own_covers_synced(), "off again at a new connection"
    b.share(True)
    b.settle("use-local")
    exchange(a, b)
    assert a.shown() == b.shown() == png("two") and a.known() == b.known()


def test_one_picture_of_two_games_moves_once(pair: Pair, requests: list[str]) -> None:
    a, b, folder = pair
    _ = a.add("Second")
    a.set_cover("one")
    a.set_cover("one", "Second")
    a.settle()
    assert requests.count("put") == 1 and len(files(folder)) == 1
    b.settle()
    assert requests.count("get") == 1
    assert b.shown() == b.shown("Second") == png("one")
    # A game that gets a picture this computer already has needs no download.
    _ = a.add("Third")
    a.set_cover("one", "Third")
    a.settle()
    b.settle()
    assert b.shown("Third") == png("one") and requests.count("get") == 1


def test_many_covers_are_one_notice(pair: Pair) -> None:
    a, b, _folder = pair
    notices: list[int] = []
    b.manager.covers._on_covers = lambda: notices.append(1)
    for number in range(30):
        _ = a.add(f"Game {number}")
        a.set_cover(f"cover {number}", f"Game {number}")
    a.settle()
    b.settle()
    assert all(b.shown(f"Game {n}") == png(f"cover {n}") for n in range(30))
    assert notices == [1]


def test_a_cover_that_cannot_be_deleted_is_no_error(
    pair: Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b, _folder = pair
    a.set_cover("one")
    exchange(a, b)
    a.set_cover("two")
    a.settle()
    b.use()

    def busy(_name: object) -> None:
        raise PermissionError("open in another program")

    with monkeypatch.context() as patch:
        patch.setattr(game_covers, "delete_cover_file", busy)
        b.settle()
    assert b.shown() == png("two")
    assert b.manager.status()["state"] == "idle"
    assert b.manager.covers.status()["problem"] == ""


def test_the_switch_off_moves_nothing(pair: Pair, requests: list[str]) -> None:
    a, b, folder = pair
    b.share(False)
    a.set_cover("one")
    exchange(a, b)
    requests.clear()
    b.set_cover("own")
    assert not b.changed()
    exchange(b, a)
    assert b.shown() == png("own") and a.shown() == png("one")
    assert requests == [] and len(files(folder)) == 1


def test_the_switch_on_again_brings_a_shared_cover_back(pair: Pair) -> None:
    a, b, _folder = pair
    a.set_cover("one")
    exchange(a, b)
    b.share(False)
    b.clear_cover()
    b.settle()
    assert b.shown() is None
    b.manager.covers.turned_on()
    b.share(True)
    b.settle()
    assert b.shown() == png("one")
    assert a.sync() == "idle" and a.shown() == png("one")


# Files that are missing, late or wrong.


def test_an_idle_computer_sends_no_request(
    pair: Pair, requests: list[str], clock: Clock
) -> None:
    a, b, _folder = pair
    exchange(a, b)
    assert requests == [], "no covers, no request"
    a.set_cover("one")
    exchange(a, b)
    requests.clear()
    for _ in range(5):
        clock.ahead += 4000
        exchange(a, b)
    assert requests == []
    # After a start, one look at the location is enough.
    a.use()
    a.manager = SyncManager()
    for _ in range(3):
        a.settle()
    assert requests == ["list"]


def test_a_picture_that_arrives_late_or_in_part(
    pair: Pair, clock: Clock, requests: list[str]
) -> None:
    a, b, folder = pair
    a.set_cover("old")
    exchange(a, b)
    a.set_cover("new")
    a.settle()
    known = a.known()
    assert known is not None
    file = folder / f"{known.sha256}.png"
    content = file.read_bytes()
    file.unlink()
    b.settle()
    assert b.shown() == png("old")
    assert b.manager.status()["state"] == "idle" and b.known() == known
    status = b.manager.covers.status()
    assert (status["not_there"], status["to_download"]) == (1, 0)
    _ = file.write_bytes(content[:-1])
    requests.clear()
    b.settle()
    assert b.shown() == png("old")
    # A file with the right size and a wrong content is read once.
    _ = file.write_bytes(png("neq"))
    clock.ahead += 700
    b.settle()
    clock.ahead += 1300
    b.settle()
    assert b.shown() == png("old") and requests == ["list", "list", "get", "list"]
    _ = file.write_bytes(content)
    clock.ahead += 3600
    b.settle()
    assert b.shown() == png("new")
    assert b.manager.covers.status()["not_there"] == 0


def test_the_wait_for_a_picture_that_never_comes_grows(
    pair: Pair, clock: Clock, requests: list[str]
) -> None:
    a, b, folder = pair
    a.set_cover("one")
    a.settle()
    for name in files(folder):
        (folder / name).unlink()
    requests.clear()
    listed: list[int] = []
    for minute in range(0, 300, 5):
        b.settle()
        if requests:
            listed.append(minute)
            requests.clear()
        clock.ahead += 300
    gaps = [later - earlier for earlier, later in zip(listed, listed[1:], strict=False)]
    assert gaps[0] == 5 and gaps == sorted(gaps) and max(gaps) in (60, 65)
    assert len(listed) < 10
    # Another new cover does not wait, and the user's own "Sync now" neither.
    _ = a.add("Second")
    a.set_cover("two", "Second")
    a.settle()
    # A had the first picture and put it back.
    first = b.known()
    assert first is not None
    (folder / f"{first.sha256}.png").unlink()
    b.settle()
    assert b.shown("Second") == png("two")
    requests.clear()
    b.settle()
    assert requests == []
    b.manager.covers.try_again()
    b.settle()
    assert requests == ["list"]


def test_a_sync_file_that_names_something_else(pair: Pair) -> None:
    """The named file exists with the right checksum, but it is no picture."""
    a, b, folder = pair
    a.set_cover("one")
    a.settle()
    data = b"MZ no picture at all"
    sha256 = cover_sync.own_covers.hashlib.sha256(data).hexdigest()
    _ = (folder / f"{sha256}.png").write_bytes(data)
    reference = cover_sync.OwnCover(
        sha256, "png", len(data), utc_text(datetime.now(UTC))
    )
    a.use()
    with closing(database.get_connection()) as conn, conn:
        database.set_own_cover(conn, a.number(), reference)
    a.settle()
    b.settle()
    assert b.known() == reference and b.shown() is None


def test_a_missing_or_short_file_is_uploaded_again(pair: Pair, clock: Clock) -> None:
    a, _b, folder = pair
    a.set_cover("one")
    a.settle()
    (file,) = folder.iterdir()
    content = file.read_bytes()

    def restart() -> None:
        a.use()
        a.manager = SyncManager()
        a.settle()

    file.unlink()
    restart()
    assert file.read_bytes() == content
    _ = file.write_bytes(content[:5])
    restart()
    assert file.read_bytes() == content[:5], "another program may still write it"
    age(file)
    clock.ahead += 700
    a.settle()
    assert file.read_bytes() == content


def test_a_local_file_deleted_outside_wlib_comes_back(pair: Pair) -> None:
    a, b, _folder = pair
    a.set_cover("one")
    exchange(a, b)
    file = game_covers.cover_path(b.game()["cover_local"])
    assert file is not None
    file.unlink()
    b.settle()
    assert b.shown() == png("one")
    assert not b.changed()


def test_a_local_file_changed_outside_wlib_is_never_shared_as_the_old_one(
    pair: Pair,
) -> None:
    a, b, folder = pair
    a.set_cover("one")
    exchange(a, b)
    for name in files(folder):
        (folder / name).unlink()
    file = game_covers.cover_path(a.game()["cover_local"])
    assert file is not None
    _ = file.write_bytes(png("changed by hand"))
    a.use()
    a.manager = SyncManager()
    for _ in range(3):
        a.settle()
    assert all(
        cover_sync.own_covers.hashlib.sha256((folder / name).read_bytes()).hexdigest()
        == name.partition(".")[0]
        for name in files(folder)
    )


# Problems of the location.


def test_a_full_location_stops_uploads_only(
    pair: Pair, monkeypatch: pytest.MonkeyPatch, clock: Clock
) -> None:
    a, b, folder = pair
    _ = a.add("Second")
    a.settle()
    b.settle()
    b.set_cover("from b", "Second")
    b.settle()
    a.set_cover("from a")
    a.settle()
    a.set_cover("bigger")
    original = FolderCoverStore.put

    def full(*_args: object) -> None:
        raise SyncError("The disk with the sync folder is full.", "folder_full")

    monkeypatch.setattr(FolderCoverStore, "put", full)
    a.settle()
    assert a.manager.status()["state"] == "idle"
    status = a.manager.covers.status()
    assert status["problem_code"] == "folder_full" and status["to_upload"] == 1
    assert a.shown("Second") == png("from b")
    assert len(files(folder)) == 2
    monkeypatch.setattr(FolderCoverStore, "put", original)
    clock.ahead += 700
    a.settle()
    assert len(files(folder)) == 3
    assert a.manager.covers.status()["problem"] == ""


def test_an_unreachable_location_waits_like_the_library(
    pair: Pair, monkeypatch: pytest.MonkeyPatch, clock: Clock, requests: list[str]
) -> None:
    a, _b, _folder = pair
    original = FolderCoverStore.list

    def gone(_self: object) -> None:
        requests.append("list")
        raise SyncError("The sync folder is unavailable.")

    monkeypatch.setattr(FolderCoverStore, "list", gone)
    a.set_cover("one")
    for _ in range(4):
        a.settle()
    assert requests == ["list"]
    clock.ahead += 61
    a.settle()
    a.settle()
    assert requests == ["list", "list"]
    assert a.manager.covers.status()["problem_code"] == "location_unavailable"
    monkeypatch.setattr(FolderCoverStore, "list", original)
    clock.ahead += 121
    a.settle()
    assert a.manager.covers.status()["problem"] == ""


def test_a_short_rate_limit_passes_inside_the_run(
    pair: Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, _b, folder = pair
    original = FolderCoverStore.put
    answers = [0.01, 0.01]

    def limited(self: FolderCoverStore, name: str, data: bytes) -> None:
        if answers:
            raise SyncError("slow down", "rate_limited", answers.pop())
        original(self, name, data)

    monkeypatch.setattr(FolderCoverStore, "put", limited)
    a.set_cover("one")
    a.settle()
    assert len(files(folder)) == 1


# Stop conditions. Each one ends the pass before the next file.


def stop_by(name: str, computer: CoverComputer) -> None:
    manager = computer.manager
    if name == "close":
        manager._stop.set()
    elif name == "pause":
        _ = manager.pause()
    elif name == "switch":
        database.update_setting(database.SYNC_OWN_COVERS_SETTING, "")
    elif name == "passphrase":
        assert manager.set_passphrase("secret")["success"]
    else:
        _ = manager.disconnect()


@pytest.mark.parametrize(
    "reason", ["close", "pause", "switch", "passphrase", "disconnect"]
)
def test_the_worker_stops_before_the_next_file(
    pair: Pair, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    a, _b, folder = pair
    for number in range(5):
        _ = a.add(f"Game {number}")
        a.set_cover(f"cover {number}", f"Game {number}")
    a.manager = a.use().manager
    original = FolderCoverStore.put
    second, go_on = threading.Event(), threading.Event()
    sent: list[str] = []

    def put(self: FolderCoverStore, name: str, data: bytes) -> None:
        sent.append(name)
        if len(sent) == 2:
            second.set()
            assert go_on.wait(20)
        original(self, name, data)

    monkeypatch.setattr(FolderCoverStore, "put", put)
    # The library is done and its lock is free while a picture is still moving.
    assert a.manager.run()["state"] == "idle"
    assert second.wait(20)
    stop_by(reason, a)
    go_on.set()
    assert a.manager.covers.wait(20)
    assert len(sent) == 2 and len(files(folder)) == 2
    assert all(".tmp." not in name for name in files(folder))


def test_closing_does_not_wait_and_the_next_start_goes_on(
    pair: Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, _b, folder = pair
    for number in range(5):
        _ = a.add(f"Game {number}")
        a.set_cover(f"cover {number}", f"Game {number}")
    original = FolderCoverStore.put
    started, go_on = threading.Event(), threading.Event()

    def put(self: FolderCoverStore, name: str, data: bytes) -> None:
        started.set()
        assert go_on.wait(20)
        original(self, name, data)

    monkeypatch.setattr(FolderCoverStore, "put", put)
    assert a.manager.run()["state"] == "idle" and started.wait(20)
    before = time.monotonic()
    a.manager.finish()
    assert time.monotonic() - before < 2
    go_on.set()
    assert a.manager.covers.wait(20) and len(files(folder)) == 1
    a.manager = SyncManager()
    a.settle()
    assert len(files(folder)) == 5


def test_nothing_moves_while_a_choice_waits(pair: Pair, requests: list[str]) -> None:
    a, b, _folder = pair
    a.set_cover("one")
    database.update_game(a.number(), {"progress": "a"})
    a.settle()
    database.update_game(b.number(), {"progress": "b"})
    requests.clear()
    assert b.sync() == "needs_choice"
    assert requests == [] and b.manager._cover_connection() is None
    assert b.sync("use-remote") == "idle"
    assert b.shown() == png("one")


# Turning the switch on.


def library(root: Path, name: str, folder: Path, patch: pytest.MonkeyPatch):
    return CoverComputer(root, name, folder, patch, share=False)


def switch_on(computer: CoverComputer) -> None:
    """What the Sync page does, and its sync as one step."""
    computer.use()
    computer.manager.covers.turned_on()
    computer.share(True)
    computer.settle()


def test_covers_from_before_the_switch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "cloud"
    folder.mkdir()
    a, b = (library(tmp_path, name, folder, monkeypatch) for name in "ab")
    for title in ("A newer", "B newer", "Equal", "Only A", "Only B", "None"):
        _ = a.add(title)
    a.settle()
    b.settle()

    def put(computer: CoverComputer, title: str, content: str, hours: float) -> str:
        computer.set_cover(content, title)
        name = str(computer.game(title)["cover_local"])
        found = game_covers.cover_path(name)
        assert found is not None
        age(found, hours)
        return name

    _ = put(a, "A newer", "a", 1)
    _ = put(b, "A newer", "b", 5)
    _ = put(a, "B newer", "a", 5)
    _ = put(b, "B newer", "b", 1)
    kept = put(a, "Equal", "same", 5), put(b, "Equal", "same", 1)
    _ = put(a, "Only A", "a", 3)
    _ = put(b, "Only B", "b", 3)
    for computer in (a, b):
        computer.settle()
        assert not computer.changed() and not (folder / "wlib-covers").exists()
    switch_on(a)
    a.settle()
    switch_on(b)
    exchange(b, a)
    for computer in (a, b):
        assert computer.shown("A newer") == png("a")
        assert computer.shown("B newer") == png("b")
        assert computer.shown("Equal") == png("same")
        assert computer.shown("Only A") == png("a")
        assert computer.shown("Only B") == png("b")
        assert computer.shown("None") is None
        assert computer.sync() == "idle" and not computer.changed()
    names = a.game("Equal")["cover_local"], b.game("Equal")["cover_local"]
    assert names == kept, "the same picture is not replaced"


def test_turning_on_while_another_library_waits_asks_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Covers from before count only after this computer has the newest library."""
    folder = tmp_path / "cloud"
    folder.mkdir()
    a, b = (library(tmp_path, name, folder, monkeypatch) for name in "ab")
    _ = a.add()
    a.settle()
    b.settle()
    b.set_cover("mine")
    database.update_game(a.number(), {"progress": "newer"})
    a.settle()
    b.use()
    b.manager.covers.turned_on()
    b.share(True)
    assert b.manager.run(push_only=True)["state"] == "idle"
    assert b.manager.covers.wait(20) and not b.changed()
    assert b.sync() == "idle" and b.changed()
    b.settle()
    assert b.game()["progress"] == "newer" and list(references(b_file(folder))) == [
        "Game"
    ]


def b_file(folder: Path) -> Path:
    return folder / "wlib-library.json"


def test_a_game_from_a_restored_copy_shares_its_cover_again(pair: Pair) -> None:
    a, b, folder = pair
    a.set_cover("one")
    _ = a.add("Other")
    exchange(a, b)
    a.remove("Game")
    a.settle()
    b.settle()
    assert [game["title"] for game in database.get_all_games()] == ["Other"]
    snapshots = b.manager.list_snapshots()["snapshots"]
    assert isinstance(snapshots, list)
    assert b.manager.restore_snapshot(snapshots[0]["name"])["success"]
    assert b.shown() == png("one") and b.known() is None
    exchange(b, a)
    exchange(b, a)
    assert a.shown() == b.shown() == png("one") and a.known() == b.known()
    assert a.known() is not None and len(files(folder)) == 1


# Encryption and clean-up.


def unlock(computer: CoverComputer, passphrase: str) -> None:
    assert computer.sync() == "needs_passphrase"
    assert computer.manager.unlock(passphrase)["success"]
    computer.settle()


def test_encryption_replaces_the_plain_files(pair: Pair) -> None:
    a, b, folder = pair
    _ = a.add("Second")
    a.set_cover("one")
    a.set_cover("two", "Second")
    exchange(a, b)
    plain = files(folder)
    assert len(plain) == 2
    a.use()
    assert a.manager.set_passphrase("secret")["success"]
    a.settle()
    names = files(folder)
    assert len(names) == 2 and not set(names) & set(plain)
    for name in names:
        assert name.endswith(".wlibcover")
        content = (folder / name).read_bytes()
        assert b"PNG" not in content and len(content) == 11 + ENCRYPTION_OVERHEAD
        assert all(old.partition(".")[0] not in name for old in plain)
    unlock(b, "secret")
    a.set_cover("three")
    exchange(a, b)
    assert b.shown() == png("three") and b.shown("Second") == png("two")


def test_a_plain_file_stays_until_its_encrypted_one_is_there(
    pair: Pair, monkeypatch: pytest.MonkeyPatch, clock: Clock
) -> None:
    a, _b, folder = pair
    a.set_cover("one")
    a.settle()
    plain = files(folder)
    original = FolderCoverStore.put

    def full(*_args: object) -> None:
        raise SyncError("full", "folder_full")

    monkeypatch.setattr(FolderCoverStore, "put", full)
    assert a.manager.set_passphrase("secret")["success"]
    a.settle()
    assert files(folder) == plain
    monkeypatch.setattr(FolderCoverStore, "put", original)
    clock.ahead += 700
    a.settle()
    assert len(files(folder)) == 1 and files(folder) != plain


def test_a_picture_that_is_there_only_plain_is_taken_and_encrypted(pair: Pair) -> None:
    a, b, folder = pair
    a.set_cover("one")
    a.settle()
    plain = files(folder)
    a.share(False)
    assert a.manager.set_passphrase("secret")["success"]
    a.settle()
    assert files(folder) == plain
    unlock(b, "secret")
    assert b.shown() == png("one")
    assert len(files(folder)) == 1 and files(folder)[0].endswith(".wlibcover")


@pytest.mark.parametrize("setter_shares", [True, False])
@pytest.mark.parametrize("new", ["second", None])
def test_a_new_passphrase_leaves_no_old_file(
    pair: Pair, setter_shares: bool, new: str | None, clock: Clock
) -> None:
    a, b, folder = pair
    a.set_cover("one")
    a.settle()
    assert a.manager.set_passphrase("first")["success"]
    a.settle()
    unlock(b, "first")
    b.settle()
    old = files(folder)
    a.share(setter_shares)
    assert a.manager.set_passphrase(new)["success"]
    a.settle()
    assert setter_shares or files(folder) == old
    if new is None:
        b.settle()
    else:
        unlock(b, new)
    clock.ahead += 700
    exchange(b, a)
    assert len(files(folder)) == 1 and files(folder) != old
    b.set_cover("two")
    b.settle()
    a.share(True)
    a.settle()
    a.settle()
    assert a.shown() == png("two")


def test_a_replaced_picture_goes_after_30_days(pair: Pair, clock: Clock) -> None:
    a, b, folder = pair
    a.set_cover("one")
    exchange(a, b)
    (first,) = files(folder)
    a.set_cover("two")
    exchange(a, b)
    b.use()
    retire_days_ago(29)
    b.settle()
    assert first in files(folder)
    retire_days_ago(31)
    foreign = folder / f"{'c' * 64}.png"
    _ = foreign.write_bytes(png("not known here"))
    b.settle()
    assert first not in files(folder) and foreign.exists()
    assert len(files(folder)) == 2 and database.get_retired_covers() == []


def test_a_picture_that_is_used_again_stays(pair: Pair) -> None:
    a, b, folder = pair
    a.set_cover("one")
    exchange(a, b)
    a.set_cover("two")
    exchange(a, b)
    a.set_cover("one")
    exchange(a, b)
    for computer in (a, b):
        computer.use()
        retire_days_ago(31)
        for _ in range(2):
            computer.settle()
    assert b.shown() == png("one")
    known = b.known()
    assert known is not None and files(folder) == [f"{known.sha256}.png"]


def test_a_deleted_game_lets_its_picture_go(pair: Pair) -> None:
    a, b, folder = pair
    a.set_cover("one")
    exchange(a, b)
    a.remove()
    a.settle()
    retire_days_ago(31)
    a.settle()
    assert files(folder) == []


def test_a_new_computer_deletes_nothing_after_an_old_wlib_wrote(
    pair: Pair, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.cover_computers import without_references

    a, _b, folder = pair
    a.set_cover("one")
    a.settle()
    before = files(folder)
    without_references(
        folder.parent / "wlib-library.json",
        at=utc_text(datetime.now(UTC) + timedelta(minutes=1)),
    )
    c = CoverComputer(tmp_path, "c", folder.parent, monkeypatch)
    for _ in range(3):
        c.settle()
    assert c.known() is None and files(folder) == before


def test_the_switch_itself(pair: Pair) -> None:
    a, _b, folder = pair
    a.share(False)
    manager = a.manager
    a.set_cover("from before")
    a.settle()
    assert manager.set_own_covers(True)["success"]
    assert manager._worker is not None
    manager._worker.join(20)
    assert manager.covers.wait(20)
    # The cover counts after the full sync, and the next one tells the others.
    assert a.changed() and len(files(folder)) == 1
    a.settle()
    known = a.known()
    assert known is not None
    assert references(folder.parent / "wlib-library.json")["Game"] == known.payload()
    assert manager.set_own_covers(False)["success"]
    a.settle()
    assert a.shown() == png("from before") and len(files(folder)) == 1
    _ = manager.disconnect()
    answer = manager.set_own_covers(True)
    assert (answer["success"], answer["error_code"]) == (False, "sync_off")


def test_the_switch_during_a_sync_waits_for_no_timer(
    pair: Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow sync that began before the switch must not put off the next one."""
    a, _b, _folder = pair
    a.share(False)
    a.set_cover("one")
    a.settle()
    manager = a.manager
    began, go_on = threading.Event(), threading.Event()
    original = manager._run_once

    def slow(*args: object, **kwargs: object) -> None:
        began.set()
        assert go_on.wait(20)
        original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(manager, "_run_once", slow)
    _ = manager.start_run()
    assert began.wait(20)
    assert manager.set_own_covers(True)["success"]
    go_on.set()
    assert manager._worker is not None
    manager._worker.join(20)
    assert covers_of(a)["checked"] is False
    manager._watch_tick()
    manager._worker.join(20)
    assert manager.covers.wait(20)
    assert counts(a) == (1, 0, 0, 0) and covers_of(a)["checked"] is True


def test_received_covers_reach_the_page_and_steam(
    monkeypatch: pytest.MonkeyPatch, posted_events: list[tuple[str, object]]
) -> None:
    from core.api import Api

    api = Api()
    api.window = SimpleNamespace()
    done: list[str] = []
    monkeypatch.setattr(api.cover_cards, "sweep", lambda: done.append("sweep"))
    monkeypatch.setattr(api.cover_cards, "wake", lambda: done.append("cards"))
    monkeypatch.setattr(api, "_schedule_steam_sync", lambda: done.append("steam"))
    monkeypatch.setattr(
        api.source_resolver, "enqueue", lambda *_args: done.append("resolve")
    )
    posted_events.clear()
    api.library_sync.covers._on_covers()
    assert done == ["sweep", "cards", "steam"]
    assert [event[0] for event in posted_events] == ["wlib-refresh-library"]


# What the Sync page gets.


def covers_of(computer: CoverComputer) -> dict[str, object]:
    computer.use()
    covers = computer.manager.status()["covers"]
    assert isinstance(covers, dict)
    return covers


def counts(computer: CoverComputer) -> tuple[object, ...]:
    covers = covers_of(computer)
    return tuple(
        covers[name] for name in ("total", "to_upload", "to_download", "not_there")
    )


def test_the_status_without_the_switch(pair: Pair) -> None:
    a, _b, _folder = pair
    a.share(False)
    assert covers_of(a) == {"available": True, "on": False}
    _ = a.manager.disconnect()
    assert covers_of(a) == {"available": False, "on": False}


def test_the_status_counts_what_is_left(
    pair: Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b, folder = pair
    _ = a.add("Second")
    _ = a.add("Third")
    a.set_cover("one")
    a.set_cover("two", "Second")
    assert covers_of(a)["checked"] is False
    a.settle()
    assert counts(a) == (2, 0, 0, 0) and covers_of(a)["checked"] is True
    for name in files(folder)[:1]:
        (folder / name).unlink()
    b.settle()
    assert counts(b) == (2, 0, 0, 1)
    b.set_cover("three", "Third")
    assert counts(b) == (3, 1, 0, 1)
    _ = b.manager.pause()
    assert covers_of(b)["waiting"] is True
    assert b.manager.status()["state"] == "paused"


def test_a_cover_without_its_file_is_nothing_to_upload(pair: Pair) -> None:
    """The page would otherwise say that it still checks or uploads, forever."""
    a, _b, folder = pair

    def lose_the_file() -> None:
        file = game_covers.cover_path(a.game()["cover_local"])
        assert file is not None
        file.unlink()

    a.share(False)
    a.set_cover("one")
    lose_the_file()
    a.share(True)
    a.settle()
    assert counts(a) == (0, 0, 0, 0) and covers_of(a)["checked"] is True

    a.set_cover("two")
    a.settle()
    assert counts(a) == (1, 0, 0, 0)
    lose_the_file()
    for name in files(folder):
        (folder / name).unlink()
    a.manager = SyncManager()
    a.settle()
    assert counts(a) == (1, 0, 0, 1)


def test_the_bridge_methods_of_the_switch(tmp_path: Path) -> None:
    from core.api import Api

    api = Api()
    image = tmp_path / "typed.png"
    _ = image.write_bytes(png("typed"))
    first, second, third = (database.add_game(name, "") for name in ("a", "b", "c"))
    assert first is not None and second is not None and third is not None
    picked = tmp_path / "picked.png"
    _ = picked.write_bytes(png("picked one"))
    _ = game_covers.set_cover(first, str(picked))
    with closing(database.get_connection()) as conn, conn:
        for game_id, path in ((second, image), (third, tmp_path / "gone.png")):
            _ = conn.execute(
                "UPDATE games SET cover_image_path = ? WHERE id = ?",
                (str(path), game_id),
            )
    assert api.get_own_covers_amount() == {
        "success": True,
        "count": 3,
        "bytes": len(png("typed")) + len(png("picked one")),
        "paths": 2,
    }
    for wrong in (1, "true", None):
        assert api.set_sync_own_covers(wrong)["success"] is False
    answer = api.set_sync_own_covers(True)
    assert (answer["success"], answer["error_code"]) == (False, "sync_off")
    assert not database.own_covers_synced()

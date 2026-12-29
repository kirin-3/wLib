# SPDX-License-Identifier: GPL-3.0-or-later
"""The move of the data folder: nothing is lost, whatever stops it."""

from __future__ import annotations

import json
import os
import random
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from core import data_folder as df
from core import data_folder_move as mv
from core import data_folder_start as start
from core.instance_lock import DATA_USE_LOCK_FILE, acquire_instance_lock, lock_file
from core.messages import msg
from tests.data_folder_helpers import (
    GAMES,
    fill,
    fill_linux,
    library_games,
    make_library,
    snapshot,
)

FIXED = (
    *mv.BASE_ENTRIES,
    "wlib.db",
    "wlib.db-wal",
    "wlib.db-shm",
)
LINUX = sys.platform != "win32"
linux_only = pytest.mark.skipif(not LINUX, reason="links and signals")


@pytest.fixture(autouse=True)
def _fresh_choice():
    df.forget_choices()
    yield
    df.forget_choices()


@pytest.fixture
def base(tmp_path: Path) -> Path:
    folder = tmp_path / "default" / "wLib"
    fill(folder)
    if LINUX:
        fill_linux(folder)
    return folder


def request(source: Path, target: Path, **changes: object) -> df.MoveRecord:
    record = df.MoveRecord(str(source), str(target))
    return replace(record, **changes)  # pyright: ignore[reportArgumentType]


def move(base: Path, record: df.MoveRecord) -> mv.DataMove:
    """What the move process does after it has its locks."""
    df.write_record(str(base), record)
    work = mv.DataMove(str(base), record)
    start.perform_move(str(base), work)
    df.forget_choices()
    return work


def in_use(base: Path) -> Path:
    df.forget_choices()
    return Path(df.chosen_folder(str(base)) or base)


def no_marks(folder: Path) -> bool:
    return not any(p.name.startswith(mv.MARKER_PREFIX) for p in folder.iterdir())


def test_move_and_back(base: Path, tmp_path: Path) -> None:
    before = snapshot(base, skip=FIXED)
    fixed = {name: snapshot(base / name) for name in ("steam", "extension")}
    target = tmp_path / "big drive" / "wLib"
    target.parent.mkdir()

    _ = move(base, request(base, target))

    assert in_use(base) == target
    assert library_games(target) == library_games(base) == GAMES
    after = snapshot(target, skip=FIXED)
    expected = dict(before)
    if LINUX:
        windows = "prefix/drive_c/windows"
        expected[f"{windows}/absolute.dll"] = (
            "link",
            str(target / "proton/GE/files/wine"),
        )
        expected[f"{windows}/root"] = ("link", str(target))
    marker = mv.marker_name(df.read_record(str(base)).token)  # type: ignore[union-attr]
    assert after.pop(marker)
    assert after == expected
    # Nothing goes before the library opened in the new folder.
    old = snapshot(base, skip=FIXED)
    assert old.pop(marker)
    assert old == before

    done = mv.finish(str(base))
    assert done is not None and done.state == "ended" and done.result == "done"
    assert snapshot(base, skip=FIXED) == {}
    assert not (base / "wlib.db").exists()
    assert {name: snapshot(base / name) for name in fixed} == fixed
    assert (base / "wlib-launch.log").read_text() == "log\n"
    assert not (target / "steam").exists() and not (target / "extension").exists()
    assert no_marks(base) and no_marks(target)
    if LINUX:
        assert (target / "wlib.db").stat().st_mode & 0o777 == 0o600
        files = target / "proton/GE/files"
        assert (files / "wine").stat().st_ino == (files / "wine64").stat().st_ino

    df.mark_seen(str(base))
    assert df.read_record(str(base)) is None

    created = df.current_choice(str(base)).created
    assert created
    _ = move(base, request(target, base, source_created=created))
    assert in_use(base) == base
    back = mv.finish(str(base))
    assert back is not None and back.state == "ended"
    assert snapshot(base, skip=FIXED) == before
    assert library_games(base) == GAMES
    assert not target.exists()
    assert target.parent.is_dir()
    assert not (base / df.CHOICE_FILE).exists()


def test_files_of_others_in_the_new_folder_stay(base: Path, tmp_path: Path) -> None:
    target = tmp_path / "used"
    target.mkdir()
    _ = (target / "photo.jpg").write_text("mine")
    before = snapshot(base)

    _ = move(base, request(base, target))

    record = df.read_record(str(base))
    assert record is not None and record.result == "failed"
    assert "not empty" in record.error
    assert (target / "photo.jpg").read_text() == "mine"
    assert in_use(base) == base
    assert library_games(base) == GAMES
    after = snapshot(base)
    assert {
        k: v for k, v in after.items() if k in before and not k.startswith("wlib.db")
    } == {k: v for k, v in before.items() if not k.startswith("wlib.db")}


@pytest.mark.parametrize("step", ["copying", "checking", "database"])
def test_cancel_leaves_the_new_folder_empty(
    base: Path, tmp_path: Path, step: str
) -> None:
    target = tmp_path / "new"
    target.mkdir()
    record = request(base, target)
    df.write_record(str(base), record)

    def on_progress(current: mv.Step, _done: int, _total: int) -> None:
        if current == step:
            assert work.cancel()

    work = mv.DataMove(str(base), record, on_progress=on_progress)
    start.perform_move(str(base), work)

    ended = df.read_record(str(base))
    assert ended is not None
    assert (ended.state, ended.result) == ("ended", "cancelled")
    assert list(target.iterdir()) == []
    assert in_use(base) == base
    assert library_games(base) == GAMES
    assert no_marks(base)


def test_cancel_is_refused_after_the_switch_began(base: Path, tmp_path: Path) -> None:
    work = move(base, request(base, tmp_path / "new"))
    assert not work.cancel()
    assert in_use(base) == tmp_path / "new"


def test_a_folder_that_wlib_made_goes_after_a_failure(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_args: object) -> tuple[int, int]:
        raise OSError(28, "No space left on device", "wlib.db")

    monkeypatch.setattr(mv, "copy_database", full)
    target = tmp_path / "usb" / "wLib"
    target.parent.mkdir()
    _ = move(base, request(base, target))

    record = df.read_record(str(base))
    assert record is not None and record.result == "failed"
    assert "No space left on device" in record.error
    assert not target.exists() and target.parent.is_dir()


@linux_only
def test_a_copy_that_differs_stops_the_move(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "new"
    real = mv.DataMove._compare  # pyright: ignore[reportPrivateUsage]

    def damage(self: mv.DataMove, *args: object) -> None:
        path = next((target / "covers").rglob("*.png"))
        data = bytearray(path.read_bytes())
        data[100] ^= 1
        info = path.stat()
        _ = path.write_bytes(bytes(data))
        # A bad drive does not change the time.
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        real(self, *args)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(mv.DataMove, "_compare", damage)
    _ = move(base, request(base, target))
    record = df.read_record(str(base))
    assert record is not None and "not equal" in record.error
    assert in_use(base) == base and not target.exists()


@pytest.mark.parametrize("change", ["new", "changed", "gone"])
def test_a_program_that_writes_during_the_move_stops_it(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    real = mv.copy_database

    def write(
        source: str, target: str, on_ready: Callable[[tuple[int, int]], None]
    ) -> tuple[int, int]:
        path = Path(source, "webview", "Local Storage", "log")
        if change == "new":
            _ = path.with_name("later").write_text("x")
        elif change == "changed":
            _ = path.write_text("theme=light")
        else:
            path.unlink()
        return real(source, target, on_ready)

    monkeypatch.setattr(mv, "copy_database", write)
    _ = move(base, request(base, tmp_path / "new"))
    record = df.read_record(str(base))
    assert record is not None and "Another program changed" in record.error
    assert in_use(base) == base and not (tmp_path / "new").exists()


@linux_only
def test_links_that_leave_the_folder_keep_their_file(tmp_path: Path) -> None:
    source, target = tmp_path / "a" / "wLib", tmp_path / "b" / "c" / "wLib"
    make_library(source)
    _ = (tmp_path / "a" / "outside.txt").write_text("x")
    (source / "sub").mkdir()
    os.symlink("../../outside.txt", source / "sub" / "leaves")
    os.symlink("../wlib.db", source / "sub" / "stays")
    # The user made the data folder itself a link to another drive.
    alias = tmp_path / "alias"
    os.symlink(source, alias)
    os.symlink(source / "sub", source / "real")
    os.symlink(alias / "sub", source / "by-alias")

    _ = move(source, request(alias, target))

    record = df.read_record(str(source))
    assert record is not None and record.result == "done", record
    assert os.readlink(target / "sub" / "leaves") == str(tmp_path / "a" / "outside.txt")
    assert os.readlink(target / "sub" / "stays") == "../wlib.db"
    assert os.readlink(target / "real") == str(target / "sub")
    assert os.readlink(target / "by-alias") == str(target / "sub")


# ── Recovery ─────────────────────────────────────────────────────────────


class Stopped(BaseException):
    """Stands for a power cut: no handler of the move sees it."""


def stop_at(
    monkeypatch: pytest.MonkeyPatch, owner: object, name: str, when: str
) -> None:
    real = getattr(owner, name)

    def stop(*args: object, **kwargs: object) -> object:
        if when == "before":
            raise Stopped
        _ = real(*args, **kwargs)
        raise Stopped

    monkeypatch.setattr(owner, name, stop)


BEFORE_SWITCH = [
    (mv, "list_data", "before"),
    (mv, "write_list", "after"),
    (mv.DataMove, "_prepare_target", "before"),
    (mv.DataMove, "_prepare_target", "after"),
    (mv.DataMove, "_copy_files", "after"),
    (mv.DataMove, "_compare", "after"),
    (mv, "copy_database", "before"),
    (mv, "copy_database", "after"),
    (mv.DataMove, "_check_unchanged", "after"),
    (df, "write_choice", "before"),
]


@pytest.mark.parametrize(("owner", "name", "when"), BEFORE_SWITCH)
def test_a_stop_before_the_switch_keeps_the_old_folder(
    base: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    owner: object,
    name: str,
    when: str,
) -> None:
    before = snapshot(base, skip=FIXED)
    target = tmp_path / "drive" / "wLib"
    target.parent.mkdir()
    record = request(base, target)
    df.write_record(str(base), record)
    work = mv.DataMove(str(base), record)
    with monkeypatch.context() as patch:
        stop_at(patch, owner, name, when)
        with pytest.raises(Stopped):
            work.run()
    work.release()

    # The next start.
    assert in_use(base) == base
    left = df.read_record(str(base))
    assert left is not None
    if left.state == "moving":
        start.resolve_interrupted(str(base), left)
        ended = mv.finish(str(base))
        assert ended is not None and ended.result == "failed"
        assert "stopped before" in ended.error
        started = (tmp_path / "drive" / "wLib").exists()
        assert not started, "the partial copy must go"
    after = snapshot(base, skip=FIXED)
    assert after == before
    assert library_games(base) == GAMES


@pytest.mark.parametrize("reachable", [True, False])
def test_a_stop_between_the_two_markers_comes_to_an_end(
    base: Path, tmp_path: Path, reachable: bool
) -> None:
    """The old folder has its marker, the new one not: nothing was copied."""
    target = tmp_path / "drive"
    if reachable:
        target.mkdir()
    record = request(base, target, state="moving")
    df.write_record(str(base), record)
    mv.write_list(
        str(base), record.token, mv.list_data(str(base), is_base=True).entries
    )
    (base / mv.marker_name(record.token)).touch()
    start.resolve_interrupted(str(base), record)
    ended = mv.finish(str(base))
    assert ended is not None and (ended.state, ended.result) == ("ended", "failed")
    assert no_marks(base) and library_games(base) == GAMES
    assert target.exists() is reachable


def test_a_stop_after_the_last_step_of_a_move_back(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "new"
    _ = move(base, request(base, target))
    _ = mv.finish(str(base))
    _ = move(base, request(target, base, source_created=True))
    with monkeypatch.context() as patch:
        # The choice file is gone, and the record does not say so yet.
        stop_at(patch, df, "change_record", "before")
        with pytest.raises(Stopped):
            _ = mv.finish(str(base))
    assert not (base / df.CHOICE_FILE).exists() and not target.exists()
    ended = mv.finish(str(base))
    assert ended is not None and (ended.state, ended.result) == ("ended", "done")
    assert in_use(base) == base and library_games(base) == GAMES


def test_a_stop_after_the_switch_uses_the_new_folder(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "new"
    record = request(base, target)
    df.write_record(str(base), record)
    work = mv.DataMove(str(base), record)
    with monkeypatch.context() as patch:
        stop_at(patch, df, "write_choice", "after")
        with pytest.raises(Stopped):
            work.run()
    work.release()

    assert in_use(base) == target
    assert library_games(target) == library_games(base) == GAMES
    left = df.read_record(str(base))
    assert left is not None and left.state == "moving"
    start.resolve_interrupted(str(base), left)
    ended = mv.finish(str(base))
    assert ended is not None and (ended.state, ended.result) == ("ended", "done")
    assert snapshot(base, skip=FIXED) == {}


def test_a_stop_during_the_deletion_goes_on_at_the_next_start(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "new"
    _ = move(base, request(base, target))
    real, count = os.remove, 0

    def remove(path: str) -> None:
        nonlocal count
        count += 1
        if count == 8:
            raise Stopped
        real(path)

    with monkeypatch.context() as patch:
        patch.setattr(mv.os, "remove", remove)
        with pytest.raises(Stopped):
            _ = mv.finish(str(base))
    # A half deleted folder never looks like a library.
    assert not (base / "wlib.db").exists()
    assert library_games(target) == GAMES
    ended = mv.finish(str(base))
    assert ended is not None and ended.state == "ended"
    assert snapshot(base, skip=FIXED) == {}


@linux_only
@pytest.mark.skipif(LINUX and os.geteuid() == 0, reason="root deletes everything")
def test_a_file_that_cannot_be_deleted_is_named_and_tried_again(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "new"
    _ = move(base, request(base, target))
    real = mv._delete_file  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(
        mv, "_delete_file", lambda path: not path.endswith(".png") and real(path)
    )
    left = mv.finish(str(base))
    assert left is not None
    assert (left.state, left.result) == ("moved", "done")
    assert left.left_in == str(base) and left.left_count == 20
    assert in_use(base) == target
    df.mark_seen(str(base))
    monkeypatch.setattr(mv, "_delete_file", real)
    # The user read it, so nothing is left to show.
    _ = mv.finish(str(base))
    assert df.read_record(str(base)) is None
    assert snapshot(base, skip=FIXED) == {}


@pytest.mark.parametrize("empty_mount_point", [False, True])
def test_an_unreachable_drive_keeps_the_record(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, empty_mount_point: bool
) -> None:
    drive = tmp_path / "usb"
    drive.mkdir()
    record = request(base, drive)
    df.write_record(str(base), record)
    work = mv.DataMove(str(base), record)
    with monkeypatch.context() as patch:
        stop_at(patch, mv.DataMove, "_copy_files", "after")
        with pytest.raises(Stopped):
            work.run()
    work.release()
    away = tmp_path / "away"
    _ = drive.rename(away)
    if empty_mount_point:
        drive.mkdir()

    left = df.read_record(str(base))
    assert left is not None
    start.resolve_interrupted(str(base), left)
    waiting = mv.finish(str(base))
    assert waiting is not None and waiting.state == "undo"
    assert not drive.exists() or list(drive.iterdir()) == []

    if empty_mount_point:
        drive.rmdir()
    _ = away.rename(drive)
    ended = mv.finish(str(base))
    assert ended is not None and ended.state == "ended"
    assert list(drive.iterdir()) == []


def test_the_old_library_stays_when_another_wlib_used_it(
    base: Path, tmp_path: Path
) -> None:
    _ = move(base, request(base, tmp_path / "new"))
    with sqlite3.connect(base / "wlib.db") as conn:
        _ = conn.execute("INSERT INTO games (title) VALUES ('from the old version')")
    conn.close()
    left = mv.finish(str(base))
    assert left is not None and left.left == ("wlib.db",)
    assert library_games(base) == GAMES + 1
    assert len(list((base / "covers").rglob("*.png"))) == 20


def test_changed_and_new_files_of_the_old_folder_stay(
    base: Path, tmp_path: Path
) -> None:
    _ = move(base, request(base, tmp_path / "new"))
    cover = next((base / "covers").rglob("*.png"))
    _ = cover.write_text("changed later")
    _ = (base / "covers" / "mine.txt").write_text("new")
    left = mv.finish(str(base))
    assert left is not None and left.left_count
    assert cover.read_text() == "changed later"
    assert (base / "covers" / "mine.txt").read_text() == "new"


def test_nothing_is_deleted_without_the_proof_of_the_switch(
    base: Path, tmp_path: Path
) -> None:
    target = tmp_path / "new"
    _ = move(base, request(base, target))
    record = df.read_record(str(base))
    assert record is not None
    # The user chose the folder by hand; this is not the switch of the move.
    df.write_choice(str(base), str(target))
    with pytest.raises(mv.MoveError):
        _ = mv.delete_old_copy(str(base), record)
    assert library_games(base) == GAMES
    # An undo never touches the folder in use.
    df.write_choice(str(base), str(target), token=record.token)
    with pytest.raises(mv.MoveError):
        _ = mv.undo(str(base), record)
    # Without its library in the new folder the old copy stays too.
    (target / "wlib.db").unlink()
    with pytest.raises(mv.MoveError):
        _ = mv.delete_old_copy(str(base), record)
    assert library_games(base) == GAMES


@linux_only
def test_the_deletion_never_follows_a_link(base: Path, tmp_path: Path) -> None:
    _ = move(base, request(base, tmp_path / "new"))
    precious = tmp_path / "precious"
    _ = (base / "covers").rename(precious)
    os.symlink(precious, base / "covers")
    before = snapshot(precious)
    left = mv.finish(str(base))
    assert left is not None and left.left_count
    assert snapshot(precious) == before


def test_a_list_with_other_paths_is_refused(base: Path) -> None:
    record = request(base, base / "x")
    for bad in ("../out", "/etc/passwd", "a/../../b", "a//b", ""):
        mv.write_list(str(base), record.token, [mv.Entry("file", bad)])
        assert mv.read_list(str(base), record.token) is None
    mv.write_list(str(base), record.token, [mv.Entry("file", "a/b\nc", 1, 2)])
    assert mv.read_list(str(base), record.token) == [mv.Entry("file", "a/b\nc", 1, 2)]
    assert mv.read_list(str(base), df.new_token()) is None


# ── Real processes ───────────────────────────────────────────────────────

MOVE_SCRIPT = """
import sys
from dataclasses import replace
from core import data_folder as df, data_folder_move as mv, data_folder_start as st
base = sys.argv[1]
record = df.read_record(base)
if record is not None and record.state == "moving":
    st.resolve_interrupted(base, record)
elif record is not None and record.state == "requested":
    st.perform_move(base, mv.DataMove(base, record))
print("ready", flush=True)
mv.finish(base)
"""


def run_step(base: Path, kill_after: float | None) -> bool:
    """One start of wLib that moves, recovers and deletes. False when killed."""
    root = Path(__file__).resolve().parents[1]
    process = subprocess.Popen(
        [sys.executable, "-c", MOVE_SCRIPT, str(base)],
        cwd=root,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        _, stderr = process.communicate(timeout=kill_after)
    except subprocess.TimeoutExpired:
        process.kill()
        _ = process.communicate(timeout=30)
        return False
    assert process.returncode == 0, stderr.decode()
    return True


@linux_only
@pytest.mark.slow
def test_kill_at_random_times_always_leaves_a_complete_library(
    base: Path, tmp_path: Path
) -> None:
    """The full loop with many rounds is run by hand: WLIB_KILL_ROUNDS=300."""
    rounds = int(os.environ.get("WLIB_KILL_ROUNDS", "6"))
    seed = int(os.environ.get("WLIB_KILL_SEED", str(time.time_ns() % 10**6)))
    chance = random.Random(seed)
    for index in range(200):
        folder = base / "many" / str(index % 7)
        folder.mkdir(parents=True, exist_ok=True)
        _ = (folder / f"{index}.bin").write_bytes(chance.randbytes(30_000))
    target = tmp_path / "drive" / "wLib"
    target.parent.mkdir()
    # Every folder that this test deletes from is below its own folder.
    for folder in (base, target.parent):
        assert tmp_path in folder.resolve().parents
    content = {
        key: value
        for key, value in snapshot(base, skip=FIXED).items()
        if isinstance(value, tuple) and value[0] == "file"
    }
    kills = moves = 0
    current, other = base, target
    # The time of a start without work, and of a whole move.
    begun = time.monotonic()
    assert run_step(base, None)
    idle = time.monotonic() - begun
    df.write_record(str(base), request(current, other))
    begun = time.monotonic()
    assert run_step(base, None)
    full = time.monotonic() - begun
    current, other = other, current
    df.write_record(str(base), request(current, other, source_created=True))
    for _round in range(rounds):
        killed = not run_step(base, chance.uniform(idle * 0.7, full * 1.05))
        kills += killed
        used = in_use(base)
        assert library_games(used) == GAMES, f"seed {seed}"
        have = snapshot(used, skip=FIXED)
        for name, value in content.items():
            assert have.get(name) == value, f"seed {seed}: {name}"
        if not killed:
            record = df.read_record(str(base))
            assert record is None or record.state == "ended", f"seed {seed}: {record}"
            if used == other:
                moves += 1
                current, other = other, current
            created = df.current_choice(str(base)).created
            df.write_record(str(base), request(current, other, source_created=created))
    print(f"rounds={rounds} kills={kills} moves={moves} seed={seed}")
    # And it always comes to an end.
    for _attempt in range(3):
        assert run_step(base, None)
    record = df.read_record(str(base))
    assert record is not None and record.state == "ended"
    unused = target if in_use(base) == base else base
    assert not unused.exists() or snapshot(unused, skip=FIXED) == {}


@linux_only
def test_locks_between_a_move_a_runner_and_a_second_start(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("WLIB_DATA_DIR", raising=False)
    monkeypatch.setenv("WLIB_DEFAULT_DATA_DIR", str(base))
    told: list[str] = []
    monkeypatch.setattr(start, "_tell", lambda title, _text: told.append(title))
    use_lock = str(base / DATA_USE_LOCK_FILE)

    # A runner blocks the move, and wLib then starts normally with the reason.
    monkeypatch.setattr(start, "_runner_lock", None)
    assert start.prepare_runner(0) == ""
    assert start.prepare_runner(0) == "", "two runners at once"
    assert start.runner_problem(str(base)) == start.MSG_RUNNER
    df.write_record(str(base), request(base, tmp_path / "new"))
    start.run([])
    record = df.read_record(str(base))
    assert record is not None and (record.state, record.error) == (
        "ended",
        start.MSG_RUNNER,
    )
    lock = start._runner_lock  # pyright: ignore[reportPrivateUsage]
    assert lock is not None
    lock.close()
    assert start.runner_problem(str(base)) == ""

    # A move blocks a runner and a second start at once.
    df.write_record(str(base), request(base, tmp_path / "new", state="moving"))
    moving = lock_file(use_lock)
    assert moving is not None
    assert "moving its data" in start.prepare_runner(0)
    begun = time.monotonic()
    with pytest.raises(SystemExit) as stopped:
        start.run([])
    assert stopped.value.code == 1 and time.monotonic() - begun < 1
    assert told == ["wLib is moving its data"]
    moving.close()


@linux_only
def test_a_killed_process_leaves_no_lock(base: Path) -> None:
    code = (
        "import sys, time\n"
        "from core.instance_lock import *\n"
        "a = acquire_instance_lock(sys.argv[1])\n"
        "b = lock_file(sys.argv[1] + '/' + DATA_USE_LOCK_FILE)\n"
        "assert a and b\n"
        "print('held', flush=True)\n"
        "time.sleep(60)\n"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", code, str(base)],
        cwd=Path(__file__).resolve().parents[1],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    assert process.stdout.readline().strip() == "held"
    assert acquire_instance_lock(str(base)) is None
    assert lock_file(str(base / DATA_USE_LOCK_FILE)) is None
    process.send_signal(signal.SIGKILL)
    _ = process.wait(timeout=30)
    process.stdout.close()
    for lock in (
        acquire_instance_lock(str(base)),
        lock_file(str(base / DATA_USE_LOCK_FILE)),
    ):
        assert lock is not None
        lock.close()


def test_the_move_holds_the_lock_of_the_new_folder(base: Path, tmp_path: Path) -> None:
    target = tmp_path / "new"
    seen: list[bool] = []

    def on_progress(step: mv.Step, _done: int, _total: int) -> None:
        if step == "checking" and not seen:
            seen.append(acquire_instance_lock(str(target)) is None)

    record = request(base, target)
    df.write_record(str(base), record)
    start.perform_move(
        str(base), mv.DataMove(str(base), record, on_progress=on_progress)
    )
    assert seen == [True]
    lock = acquire_instance_lock(str(target))
    assert lock is not None
    lock.close()


def test_records_survive_a_write_and_a_broken_file(base: Path) -> None:
    record = request(
        base, base / "x", database=(5, 6), left=("a", "b"), left_count=9, error="e"
    )
    df.write_record(str(base), record)
    assert df.read_record(str(base)) == record
    assert json.loads((base / df.RECORD_FILE).read_text())["version"] == 1
    _ = (base / df.RECORD_FILE).write_text("{broken")
    assert df.read_record(str(base)) is None
    threads = [
        threading.Thread(target=df.write_record, args=(str(base), record))
        for _ in range(5)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert df.read_record(str(base)) == record


@linux_only
def test_the_copy_is_flushed_on_every_kind_of_drive(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    synced: list[str] = []
    real = os.fsync

    def fsync(handle: int) -> None:
        synced.append(os.readlink(f"/proc/self/fd/{handle}"))
        real(handle)

    monkeypatch.setattr(mv.os, "fsync", fsync)
    target = tmp_path / "new"
    covers = [f"{target}/covers/{index % 5}/cover {index} ü.png" for index in range(20)]
    # syncfs() of a FUSE drive proves nothing: each file is flushed.
    monkeypatch.setattr(mv, "filesystem_type", lambda _path: "fuseblk")
    _ = move(base, request(base, target))
    assert set(covers) <= set(synced)
    assert in_use(base) == target
    _ = mv.finish(str(base))

    synced.clear()
    monkeypatch.setattr(mv, "filesystem_type", lambda _path: "ext4")
    _ = move(base, request(target, base, source_created=True))
    assert not any(path.endswith(".png") for path in synced)
    assert in_use(base) == base


# ── Folders that somebody used in the meantime ───────────────────────────


def add_games(folder: Path, count: int = 1) -> None:
    """What an older wLib does: it knows neither the choice nor its settings."""
    if not (folder / "wlib.db").exists():
        make_library(folder, 0)
    with closing(sqlite3.connect(folder / "wlib.db")) as conn, conn:
        for _index in range(count):
            _ = conn.execute("INSERT INTO games (title) VALUES ('added later')")


def stop_move(base: Path, record: df.MoveRecord, step: str) -> None:
    """The computer stops at the begin of `step`; the next start sees the rest."""
    df.write_record(str(base), record)
    work = mv.DataMove(str(base), record)

    def stop(*_args: object) -> None:
        raise Stopped

    setattr(work, step, stop)
    with pytest.raises(Stopped):
        work.run()
    work.release()
    left = df.read_record(str(base))
    assert left is not None and left.state == "moving"
    start.resolve_interrupted(str(base), left)


@pytest.mark.parametrize("step", ["_compare", "_check_unchanged"])
@pytest.mark.parametrize("back", [True, False])
def test_an_undo_keeps_a_library_that_another_wlib_made_or_used(
    base: Path, tmp_path: Path, step: str, back: bool
) -> None:
    """The stop comes before or after the library was copied. Then an older wLib
    opens the folder: the default one after a move back."""
    source, target = base, tmp_path / "new"
    if back:
        _ = move(base, request(base, target))
        _ = mv.finish(str(base))
        source, target = target, base
    stop_move(base, request(source, target), step)
    had = max(0, library_games(target))
    add_games(target, 2)

    ended = mv.finish(str(base))
    assert ended is not None
    assert (ended.state, ended.left_kept, ended.left_in) == ("ended", True, str(target))
    assert library_games(target) == had + 2
    assert library_games(source) == GAMES and in_use(base) == source
    assert no_marks(source) and no_marks(target)
    # It is settled: the next start does not try again.
    _ = mv.finish(str(base))
    assert library_games(target) == had + 2


def test_an_undo_waits_while_another_wlib_runs_there(
    base: Path, tmp_path: Path
) -> None:
    target = tmp_path / "new"
    stop_move(base, request(base, target), "_check_unchanged")
    lock = acquire_instance_lock(str(target))
    assert lock is not None
    waiting = mv.finish(str(base))
    assert waiting is not None and waiting.state == "undo"
    assert library_games(target) == GAMES
    lock.close()
    ended = mv.finish(str(base))
    assert ended is not None and ended.state == "ended"
    assert not target.exists()


@linux_only
def test_an_undo_keeps_a_copy_that_the_user_finished_by_hand(
    base: Path, tmp_path: Path
) -> None:
    target = tmp_path / "new"
    stop_move(base, request(base, target), "_compare")
    # It cannot write in a read-only folder that is already there.
    _ = subprocess.run(["cp", "-a", f"{base}/.", str(target)], check=False)
    ended = mv.finish(str(base))
    assert ended is not None and ended.left_kept
    assert library_games(target) == library_games(base) == GAMES
    assert len(list((target / "covers").rglob("*.png"))) == 20


def test_an_undo_keeps_files_that_somebody_wrote(base: Path, tmp_path: Path) -> None:
    target = tmp_path / "new"
    stop_move(base, request(base, target), "_compare")
    cover = next((target / "covers").rglob("*.png"))
    _ = cover.write_text("new")
    _ = (target / "covers" / "mine.txt").write_text("mine")
    left = mv.finish(str(base))
    assert left is not None and left.state == "undo" and left.left_count
    assert cover.read_text() == "new"
    assert (target / "covers" / "mine.txt").read_text() == "mine"


def test_the_old_library_stays_while_an_older_wlib_uses_it(
    base: Path, tmp_path: Path
) -> None:
    target = tmp_path / "new"
    _ = move(base, request(base, target))
    lock = acquire_instance_lock(str(base))
    assert lock is not None
    waiting = mv.finish(str(base))
    assert waiting is not None and waiting.state == "moved"
    assert library_games(base) == GAMES
    lock.close()

    # It was killed: its changes are only in the WAL file.
    conn = sqlite3.connect(base / "wlib.db")
    _ = conn.execute("PRAGMA wal_autocheckpoint=0")
    _ = conn.execute("INSERT INTO games (title) VALUES ('in the WAL')")
    conn.commit()
    assert (base / "wlib.db-wal").stat().st_size
    ended = mv.finish(str(base))
    conn.close()
    assert ended is not None and (ended.state, ended.left_kept) == ("ended", True)
    assert library_games(base) == GAMES + 1
    assert in_use(base) == target and no_marks(target)


@pytest.mark.parametrize("windows", [False, True])
def test_folders_of_the_user_with_wlib_names_are_never_deleted(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, windows: bool
) -> None:
    """The user chose a folder and later installed Steam in it."""
    chosen, target = tmp_path / "Games", tmp_path / "other"
    chosen.mkdir()
    _ = move(base, request(base, chosen))
    _ = mv.finish(str(base))
    own = ["steam/steamapps/save.dat", "venv/project.py", "extension/mine.txt"]
    if windows:
        if LINUX:
            # Names such as `c:` are refused there.
            shutil.rmtree(chosen / "prefix" / "dosdevices")
        monkeypatch.setattr(mv, "is_windows", lambda: True)
        own.append("cache/mine.txt")
    for name in own:
        (chosen / name).parent.mkdir(parents=True, exist_ok=True)
        _ = (chosen / name).write_text("the only copy")
    _ = move(base, request(chosen, target))
    ended = mv.finish(str(base))
    assert ended is not None and (ended.state, ended.result) == ("ended", "done")
    for name in own:
        places = [folder / name for folder in (chosen, target)]
        assert any(p.is_file() and p.read_text() == "the only copy" for p in places)
    assert not (target / "steam").exists()
    # And such a folder is not empty for the next choice.
    assert mv.other_content(str(chosen), is_base=False)


def test_the_windows_cache_stays_in_the_default_folder(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Qt writes there while wLib runs, whatever data folder is in use."""
    if LINUX:
        shutil.rmtree(base / "prefix" / "dosdevices")
    monkeypatch.setattr(mv, "is_windows", lambda: True)
    index = base / "cache" / "QtWebEngine" / "pywebview" / "index"
    index.parent.mkdir(parents=True)
    _ = index.write_text("in use")
    target = tmp_path / "new"
    for source, new in ((base, target), (target, base)):
        assert mv.other_content(str(base), is_base=True) == [] or source == base
        _ = move(base, request(source, new))
        ended = mv.finish(str(base))
        assert ended is not None
        assert (ended.state, ended.result, ended.left_count) == ("ended", "done", 0)
        assert in_use(base) == new and index.read_text() == "in use"
        assert not (target / "cache").exists()


# ── Drives that go away, full drives ─────────────────────────────────────


@linux_only
@pytest.mark.parametrize("lost", ["source", "target"])
def test_a_drive_that_goes_away_during_the_copy(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lost: str
) -> None:
    """The real failure path: from a USB drive back to the default folder, and
    from there to the drive."""
    drive, away = tmp_path / "usb", tmp_path / "away"
    drive.mkdir()
    source, target = base, drive
    if lost == "source":
        _ = move(base, request(base, drive))
        _ = mv.finish(str(base))
        source, target = drive, base
    before = snapshot(source, skip=FIXED)
    real = mv.DataMove._compare  # pyright: ignore[reportPrivateUsage]

    def go(self: mv.DataMove, *args: object) -> None:
        _ = drive.rename(away)
        real(self, *args)  # pyright: ignore[reportArgumentType]

    with monkeypatch.context() as patch:
        patch.setattr(mv.DataMove, "_compare", go)
        _ = move(base, request(source, target))
    record = df.read_record(str(base))
    assert record is not None and (record.state, record.result) == ("undo", "failed")
    assert in_use(base) == source
    # The library's own drive is away: the copy may be all that there is.
    waiting = mv.finish(str(base))
    assert waiting is not None and waiting.state == "undo"
    if lost == "source":
        assert len(list((base / "covers").rglob("*.png"))) == 20

    _ = away.rename(drive)
    ended = mv.finish(str(base))
    assert ended is not None and ended.state == "ended"
    assert snapshot(target, skip=FIXED) == {}
    assert snapshot(source, skip=FIXED) == before
    assert library_games(source) == GAMES


def test_the_copy_never_goes_to_another_drive(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The drive goes away between the question and the copy."""
    target = tmp_path / "usb" / "wLib"
    device = df.drive_of(str(target))
    assert device is not None
    _ = move(base, request(base, target, device=device + 1))
    record = df.read_record(str(base))
    assert record is not None and record.state == "ended"
    assert "not available any more" in record.error
    assert not (tmp_path / "usb").exists()

    monkeypatch.setattr(
        mv.shutil, "disk_usage", lambda _path: type("Usage", (), {"free": 10})
    )
    _ = move(base, request(base, target, device=device))
    record = df.read_record(str(base))
    assert record is not None and "not enough free space" in record.error
    assert not (tmp_path / "usb").exists()


@pytest.mark.parametrize("can_delete", [True, False])
def test_a_full_system_drive_causes_no_restart_loop(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, can_delete: bool
) -> None:
    monkeypatch.delenv("WLIB_DATA_DIR", raising=False)
    monkeypatch.setenv("WLIB_DEFAULT_DATA_DIR", str(base))
    told: list[str] = []
    restarts: list[int] = []

    def restart() -> None:
        restarts.append(1)
        raise SystemExit(0)

    def full(*_args: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(start, "_tell", lambda _title, text: told.append(text))
    monkeypatch.setattr(start, "_restart", restart)
    # The temporary folder of the tests can be in memory.
    monkeypatch.setattr(start, "is_memory_folder", lambda _path: False)
    monkeypatch.setitem(sys.modules, "core.data_folder_ui", None)
    df.write_record(str(base), request(base, tmp_path / "new"))
    monkeypatch.setattr(df, "write_text_atomic", full)
    if not can_delete:
        monkeypatch.setattr(df, "remove_record", full)
    with pytest.raises(SystemExit) as ended:
        start.run([])
    assert len(told) == 1 and "No space left" in told[0]
    assert library_games(base) == GAMES
    if can_delete:
        assert restarts == [1] and not df.needs_start_step()
    else:
        # The same would happen again, so wLib does not start itself.
        assert restarts == [] and ended.value.code == 1


def test_a_failed_write_leaves_no_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(_handle: int) -> None:
        raise OSError(28, "No space left on device")

    path = tmp_path / "record.json"
    _ = path.write_text("old")
    monkeypatch.setattr(df.os, "fsync", full)
    with pytest.raises(OSError):
        df.write_text_atomic(str(path), "new")
    assert [item.name for item in tmp_path.iterdir()] == ["record.json"]
    assert path.read_text() == "old"


@linux_only
def test_a_stopped_move_is_not_forgotten_while_a_game_runs(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("WLIB_DATA_DIR", raising=False)
    monkeypatch.setenv("WLIB_DEFAULT_DATA_DIR", str(base))
    target = tmp_path / "new"
    stop_move(base, request(base, target), "_compare")
    record = df.read_record(str(base))
    assert record is not None
    df.write_record(str(base), replace(record, state="moving", result="", error=""))
    monkeypatch.setattr(start, "_runner_lock", None)
    assert start.prepare_runner(0) == ""
    start.run([])
    ended = mv.finish(str(base))
    lock = start._runner_lock  # pyright: ignore[reportPrivateUsage]
    assert lock is not None
    lock.close()
    assert ended is not None and (ended.state, ended.result) == ("ended", "failed")
    assert not target.exists()

    # Also when the start itself could not store it.
    stop_move(base, request(base, target), "_compare")
    record = df.read_record(str(base))
    assert record is not None
    df.write_record(str(base), replace(record, state="moving"))
    ended = mv.finish(str(base))
    assert ended is not None and ended.state == "ended"
    assert not target.exists()


@linux_only
def test_no_file_is_open_to_others_during_the_copy(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "new"
    target.mkdir(mode=0o755)
    modes: set[int] = set()
    real = mv._copy_attributes  # pyright: ignore[reportPrivateUsage]

    def look(source: str, copy: str) -> None:
        if os.path.isfile(copy):
            modes.add(os.stat(copy).st_mode & 0o077)
        real(source, copy)

    monkeypatch.setattr(mv, "_copy_attributes", look)
    _ = move(base, request(base, target))
    assert modes == {0}
    assert in_use(base) == target


def test_what_the_move_says_at_the_start_is_translated(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, in_language
) -> None:
    said = msg("window.data_folder.move_cancelled")
    monkeypatch.setattr(start, "perform_move", lambda _base, _move: said)
    monkeypatch.setattr(
        "core.data_folder_ui.run_with_progress",
        lambda _target, make, run: run(make(lambda *_step: None)),
    )
    record = request(base, tmp_path / "new")
    problem = start._move(str(base), record)  # pyright: ignore[reportPrivateUsage]
    assert in_language()(problem) == f"⟦{said}⟧"

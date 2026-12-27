# SPDX-License-Identifier: GPL-3.0-or-later
"""Copies of a folder import: the checks and the copy job (core/game_files.py)."""

import json
import os
import shutil
import sys
import threading
import time

import pytest

import core.database
import core.game_files as gf
from core.archive_install import ArchiveInstallError
from core.database import add_game, get_game, init_db


class _Crash(BaseException):
    """Stands for wLib being killed: nothing after it runs."""


@pytest.fixture
def places(tmp_path, monkeypatch):
    init_db()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    library, source = tmp_path / "Library", tmp_path / "old"
    library.mkdir()
    source.mkdir()
    ctx = gf.FilesContext(
        library_folders=[str(library)],
        downloads_folder=str(tmp_path / "Downloads"),
        pattern="{creator}/{title}/{version}",
    )
    return library, source, ctx


def _game(folder, exe="Game.exe"):
    path = folder / exe
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"MZ")
    (folder / "data").mkdir(exist_ok=True)
    (folder / "data" / "a.bin").write_bytes(b"x" * 1000)
    old = time.time() - 5000
    os.utime(folder / "data" / "a.bin", (old, old))
    game_id = add_game(title=folder.name, exe_path=str(path))
    assert game_id is not None
    return game_id


def _snapshot(root):
    return {
        os.path.relpath(os.path.join(base, name), root): (
            os.lstat(os.path.join(base, name)).st_mtime_ns,
            open(os.path.join(base, name), "rb").read(),
        )
        for base, _dirs, names in os.walk(root)
        for name in names
    }


def _copy(places, game_id, folder, **changes):
    library, _source, ctx = places
    hooks = gf.MoveHooks(
        running=changes.pop("running", lambda _gid: False),
        busy=changes.pop("busy", lambda _gid: None),
        moved=changes.pop("moved", lambda _gid: None),
    )
    dest = str(changes.pop("dest", library))
    job = gf.MoveJob(
        game_id, dest, keep_source=True, source_root=str(folder), **changes
    )
    return gf.run_move_job(
        job,
        changes.get("cancel") or threading.Event(),
        lambda _n: None,
        lambda _n: None,
        hooks,
        ctx,
    )


def _exe(game_id):
    row = get_game(game_id)
    assert row is not None
    return row["exe_path"]


# ── Checks ──


def test_copy_problems(places, tmp_path):
    library, source, ctx = places
    (tmp_path / "home").mkdir()
    game = source / "Game"
    game.mkdir()
    inside = library / "Here"
    inside.mkdir()
    taken = source / "Taken"
    taken.mkdir()
    (library / "Taken").mkdir()

    def problem(folder):
        return gf.copy_problem(str(folder), str(library), ctx.library_folders)

    assert problem(game) == ""
    assert problem(source / "missing") == gf.COPY_FILES_MISSING
    assert problem(inside) == gf.COPY_IN_LIBRARY
    assert problem(taken) == gf.TARGET_EXISTS
    # Shared folders: a drive root, the home folder, and a parent of a library folder.
    assert problem(os.path.abspath(os.sep)) == gf.COPY_SHARED_FOLDER
    assert problem(tmp_path / "home") == gf.COPY_SHARED_FOLDER
    assert problem(tmp_path) == gf.COPY_SHARED_FOLDER
    assert problem(library) == gf.COPY_SHARED_FOLDER


def test_a_game_in_the_downloads_folder_can_be_copied(places, tmp_path):
    library, _source, ctx = places
    folder = tmp_path / "Downloads" / "Game"
    game_id = _game(folder)
    assert gf.copy_problem(str(folder), str(library), ctx.library_folders) == ""
    assert _copy(places, game_id, folder).status == "copied"


def test_plan_gives_sizes_and_problems_in_order(places):
    library, source, ctx = places
    _ = _game(source / "A")
    _ = _game(source / "B")
    (library / "A").mkdir()
    plan = gf.plan_import_copy(
        [str(source / "A"), str(source / "B")], str(library), ctx
    )
    assert plan == [
        {"folder": str(source / "A"), "problem": gf.TARGET_EXISTS, "size_bytes": None},
        {"folder": str(source / "B"), "problem": "", "size_bytes": 1002},
    ]


def test_target_keeps_the_path_below_the_scanned_folder(tmp_path):
    root, library = tmp_path / "old", tmp_path / "Library"

    def target(folder, scanned=root):
        return gf.import_copy_target(str(folder), str(scanned), str(library))

    assert target(root / "Quest") == str(library / "Quest")
    assert target(root / "Dev" / "Quest" / "0.8") == str(
        library / "Dev" / "Quest" / "0.8"
    )
    # The scanned folder itself, its parent and a folder beside it.
    assert target(root) == target(tmp_path) == target(tmp_path / "old2" / "Q") == ""
    # A name that only starts with two dots is a normal name.
    assert target(root / "..Quest") == str(library / "..Quest")
    # An older caller sends no scanned folder: the name of the folder.
    assert gf.import_copy_target(str(root / "Dev" / "Quest"), "", str(library)) == str(
        library / "Quest"
    )


def test_target_on_another_drive_is_refused(monkeypatch):
    def two_drives(*_args):
        raise ValueError("path is on mount 'D:', start on mount 'C:'")

    monkeypatch.setattr(gf.os.path, "relpath", two_drives)
    assert gf.import_copy_target("/games/Quest", "/games", "/library") == ""


def test_problems_of_the_folders_above_a_copy(places):
    library, source, ctx = places
    game = source / "Dev" / "Quest" / "0.8"
    game.mkdir(parents=True)

    def problem():
        return gf.copy_problem(
            str(game), str(library / "Dev" / "Quest"), ctx.library_folders
        )

    assert problem() == ""
    # Folders that hold only folders and other files are not games.
    (library / "Dev" / "Quest").mkdir(parents=True)
    (library / "Dev" / "readme.txt").write_text("notes")
    # A launch file directly in the library folder does not matter.
    (library / "Tool.exe").write_bytes(b"MZ")
    assert problem() == ""
    (library / "Dev" / "Quest" / "Quest.exe").write_bytes(b"MZ")
    assert problem() == gf.COPY_INSIDE_GAME
    shutil.rmtree(library / "Dev" / "Quest")
    (library / "Dev" / "Quest").write_text("a file")
    assert problem() == gf.COPY_PARENT_IS_FILE


def test_plan_with_the_scanned_folder(places):
    library, source, ctx = places
    old, new = source / "Dev" / "Quest" / "0.8", source / "Dev" / "Quest" / "0.9"
    _ = _game(old), _game(new)
    (library / "0.8").mkdir()
    (library / "Dev" / "Quest" / "0.9").mkdir(parents=True)
    folders = [str(old), str(new), str(library.parent / "beside")]

    plan = gf.plan_import_copy(folders, str(library), ctx, str(source))

    assert [row["problem"] for row in plan] == [
        "",
        gf.TARGET_EXISTS,
        gf.COPY_FILES_MISSING,
    ]


# ── The job ──


@pytest.mark.parametrize("other_drive", [False, True])
def test_copy_keeps_the_original_and_points_the_game_at_the_copy(
    places, monkeypatch, other_drive
):
    library, source, _ctx = places
    folder = source / "Game A"
    game_id = _game(folder, "build/Game.exe")
    (folder / "save").mkdir()
    (folder / "save" / "1.sav").write_text("save")
    (folder / "Thumbs.db").write_bytes(b"junk")
    before = _snapshot(folder)
    if other_drive:
        monkeypatch.setattr(gf, "_same_device", lambda _a, _b: False)
    moved = []

    outcome = _copy(places, game_id, folder, moved=moved.append)

    assert outcome == gf.MoveOutcome("copied")
    assert _snapshot(folder) == before
    copy = library / "Game A"
    after = _snapshot(copy)
    del before["Thumbs.db"]
    assert {name: data for name, (_time, data) in after.items()} == {
        name: data for name, (_time, data) in before.items()
    }
    name = os.path.join("data", "a.bin")
    assert after[name][0] == pytest.approx(before[name][0], abs=10_000_000)
    assert _exe(game_id) == str(copy / "build" / "Game.exe")
    assert moved == [game_id]
    assert gf.list_jobs("move") == [] and gf.list_renames() == []
    assert list(library.iterdir()) == [copy]


@pytest.mark.skipif(sys.platform == "win32", reason="needs symbolic links")
def test_linked_folder_is_copied_under_the_name_of_the_link(places, tmp_path):
    library, source, _ctx = places
    real = tmp_path / "store" / "xyz"
    game_id = _game(real)
    link = source / "My Game"
    link.symlink_to(real)
    _ = core.database.update_game(game_id, {"exe_path": str(link / "Game.exe")})

    assert _copy(places, game_id, link).status == "copied"

    copy = library / "My Game"
    assert copy.is_dir() and not copy.is_symlink()
    assert _exe(game_id) == str(copy / "Game.exe")
    assert link.is_symlink() and (real / "Game.exe").is_file()


def _assert_kept(places, game_id, folder, outcome, status, reason):
    library, _source, _ctx = places
    assert (outcome.status, outcome.reason) == (status, reason) or (
        outcome.status == status and reason in outcome.reason
    )
    assert _exe(game_id) == str(folder / "Game.exe")
    assert list(library.iterdir()) == []
    assert gf.list_jobs("move") == []


def test_cancel_in_the_middle(places, monkeypatch):
    _library, source, _ctx = places
    folder = source / "Game"
    game_id = _game(folder)
    real = gf.copy_tree_parallel

    def cancelled(src, dst, workers, cancel, on_bytes):
        count = real(src, dst, workers, None, on_bytes)
        cancel.set()
        return count

    monkeypatch.setattr(gf, "copy_tree_parallel", cancelled)
    outcome = _copy(places, game_id, folder)
    _assert_kept(places, game_id, folder, outcome, "cancelled", "")


def test_write_error_in_the_middle(places, monkeypatch):
    _library, source, _ctx = places
    folder = source / "Game"
    game_id = _game(folder)
    before = _snapshot(folder)

    def full(src, dst, *_args):
        shutil.copy(os.path.join(src, "Game.exe"), dst)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(gf, "copy_tree_parallel", full)
    outcome = _copy(places, game_id, folder)
    _assert_kept(places, game_id, folder, outcome, "failed", "No space left on device")
    assert _snapshot(folder) == before


def test_not_enough_space_also_on_the_same_drive(places, monkeypatch):
    _library, source, _ctx = places
    folder = source / "Game"
    game_id = _game(folder)
    asked = []

    def check(_dest, size):
        asked.append(size)
        raise ArchiveInstallError("Not enough free space: need 2.0 GB, have 1.0 GB.")

    monkeypatch.setattr(gf, "ensure_free_space", check)
    outcome = _copy(places, game_id, folder)
    _assert_kept(places, game_id, folder, outcome, "skipped", "Not enough free space")
    assert asked == [1002]


def test_copy_without_the_launch_file_is_refused(places, monkeypatch):
    _library, source, _ctx = places
    folder = source / "Game"
    game_id = _game(folder)

    def lost(_src, dst, *_args):
        with open(os.path.join(dst, "other.txt"), "w", encoding="utf-8"):
            pass
        return 1

    monkeypatch.setattr(gf, "copy_tree_parallel", lost)
    outcome = _copy(places, game_id, folder)
    _assert_kept(places, game_id, folder, outcome, "failed", gf.COPY_FILES_MISSING)


def test_failed_library_update_removes_the_copy(places, monkeypatch):
    _library, source, _ctx = places
    folder = source / "Game"
    game_id = _game(folder)

    def locked(*_args):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(core.database, "repoint_game_paths", locked)
    outcome = _copy(places, game_id, folder)
    _assert_kept(places, game_id, folder, outcome, "failed", "database is locked")
    assert (folder / "Game.exe").is_file()


def test_original_removed_while_the_copy_waited(places):
    _library, source, _ctx = places
    folder = source / "Game"
    game_id = _game(folder)
    shutil.rmtree(folder)
    outcome = _copy(places, game_id, folder)
    _assert_kept(places, game_id, folder, outcome, "skipped", gf.COPY_FILES_MISSING)


def test_running_busy_and_used_games_are_skipped(places, monkeypatch):
    _library, source, _ctx = places
    folder = source / "Game"
    game_id = _game(folder)
    outcome = _copy(places, game_id, folder, running=lambda _gid: True)
    _assert_kept(places, game_id, folder, outcome, "skipped", gf.COPY_RUNNING)
    outcome = _copy(places, game_id, folder, busy=lambda _gid: "Busy.")
    _assert_kept(places, game_id, folder, outcome, "skipped", "Busy.")
    monkeypatch.setattr(
        gf, "folder_users", lambda _root: [gf.FolderUser(1, "Game.exe", True)]
    )
    outcome = _copy(places, game_id, folder)
    _assert_kept(places, game_id, folder, outcome, "skipped", "Game.exe still runs")


def test_name_taken_while_the_copy_waited(places):
    library, source, _ctx = places
    folder = source / "Game"
    game_id = _game(folder)
    (library / "Game").mkdir()
    assert _copy(places, game_id, folder).reason == gf.TARGET_EXISTS
    assert list((library / "Game").iterdir()) == []
    assert _exe(game_id) == str(folder / "Game.exe")


def test_library_folder_that_does_not_exist_yet_is_created(places):
    library, source, _ctx = places
    library.rmdir()
    folder = source / "Game"
    game_id = _game(folder)
    assert _copy(places, game_id, folder).status == "copied"
    assert _exe(game_id) == str(library / "Game" / "Game.exe")


def test_next_start_deletes_a_copy_that_a_crash_left(places, monkeypatch):
    library, source, ctx = places
    folder = source / "Game"
    game_id = _game(folder)
    before = _snapshot(folder)

    def killed(src, dst, *_args):
        shutil.copy(os.path.join(src, "Game.exe"), dst)
        raise _Crash()

    monkeypatch.setattr(gf, "copy_tree_parallel", killed)
    with pytest.raises(_Crash):
        _ = _copy(places, game_id, folder)
    (partial,) = library.iterdir()
    # Only keys that wLib 2.0.0 reads, so it also cleans up after a downgrade.
    with open(gf._jobs_path(), encoding="utf-8") as handle:
        jobs = json.load(handle)
    assert set(jobs) <= {"trash", "move", "devices"}
    assert jobs["move"] == [str(partial)]

    assert gf.sweep_leftovers(ctx.library_folders) >= 1
    deadline = time.monotonic() + 5
    while (partial.exists() or gf.list_jobs("move")) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not partial.exists() and gf.list_jobs("move") == []
    assert _snapshot(folder) == before
    assert _exe(game_id) == str(folder / "Game.exe")


# ── Copies that keep their developer and title folders ──


def test_versions_of_one_game_are_copied_beside_each_other(places):
    library, source, _ctx = places
    for version in ("0.8", "0.9"):
        folder = source / "Dev" / "Quest" / version
        game_id = _game(folder)
        dest = library / "Dev" / "Quest"
        assert _copy(places, game_id, folder, dest=dest).status == "copied"
        assert _exe(game_id) == str(dest / version / "Game.exe")
        assert (folder / "Game.exe").is_file()


@pytest.mark.parametrize("problem", ["cancel", "error", "space"])
def test_a_copy_that_stops_removes_only_the_folders_it_made(
    places, monkeypatch, problem
):
    library, source, _ctx = places
    folder = source / "Dev" / "Quest" / "0.8"
    game_id = _game(folder)
    (library / "Dev").mkdir()

    def stop(_src, _dst, _workers, cancel, _on_bytes):
        if problem == "error":
            raise OSError(28, "No space left on device")
        cancel.set()
        return 0

    def no_space(_dest, _size):
        raise ArchiveInstallError("Not enough free space.")

    monkeypatch.setattr(gf, "copy_tree_parallel", stop)
    if problem == "space":
        monkeypatch.setattr(gf, "ensure_free_space", no_space)
    outcome = _copy(places, game_id, folder, dest=library / "Dev" / "Quest")

    assert (
        outcome.status
        == {
            "cancel": "cancelled",
            "error": "failed",
            "space": "skipped",
        }[problem]
    )
    # "Dev" was there before the copy, "Quest" was not.
    assert list(library.iterdir()) == [library / "Dev"]
    assert list((library / "Dev").iterdir()) == []
    assert _exe(game_id) == str(folder / "Game.exe")


def test_a_made_folder_that_holds_something_else_stays(places, monkeypatch):
    library, source, _ctx = places
    folder = source / "Dev" / "Quest" / "0.8"
    game_id = _game(folder)
    dest = library / "Dev" / "Quest"

    def stop(_src, _dst, _workers, cancel, _on_bytes):
        (library / "Dev" / "mine.txt").write_text("keep")
        cancel.set()
        return 0

    monkeypatch.setattr(gf, "copy_tree_parallel", stop)
    assert _copy(places, game_id, folder, dest=dest).status == "cancelled"
    assert not dest.exists()
    assert (library / "Dev" / "mine.txt").read_text() == "keep"


def test_a_failed_copy_does_not_remove_the_library_folder(places, monkeypatch):
    library, source, _ctx = places
    library.rmdir()
    folder = source / "Dev" / "Quest"
    game_id = _game(folder)

    def full(*_args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(gf, "copy_tree_parallel", full)
    assert _copy(places, game_id, folder, dest=library / "Dev").status == "failed"
    assert library.is_dir() and list(library.iterdir()) == []


def test_next_start_deletes_a_partial_copy_in_deep_folders(places, monkeypatch):
    library, source, ctx = places
    folder = source / "Dev" / "Quest" / "0.8"
    game_id = _game(folder)
    dest = library / "Dev" / "Quest"

    def killed(src, dst, *_args):
        shutil.copy(os.path.join(src, "Game.exe"), dst)
        raise _Crash()

    monkeypatch.setattr(gf, "copy_tree_parallel", killed)
    with pytest.raises(_Crash):
        _ = _copy(places, game_id, folder, dest=dest)
    (partial,) = dest.iterdir()
    with open(gf._jobs_path(), encoding="utf-8") as handle:
        jobs = json.load(handle)
    assert set(jobs) <= {"trash", "move", "devices"}
    assert jobs["move"] == [str(partial)]

    assert gf.sweep_leftovers(ctx.library_folders) >= 1
    deadline = time.monotonic() + 5
    while (partial.exists() or gf.list_jobs("move")) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not partial.exists() and gf.list_jobs("move") == []
    assert _exe(game_id) == str(folder / "Game.exe")


def test_uninstall_finds_the_whole_folder_of_a_deep_copy(places):
    library, source, ctx = places
    folder = source / "Dev" / "Quest" / "0.8"
    game_id = _game(folder, "bin/Game.exe")
    values = {"title": "Quest", "developer": "Dev", "version": "0.8"}
    assert core.database.update_game(game_id, values)
    dest = library / "Dev" / "Quest"
    assert _copy(places, game_id, folder, dest=dest).status == "copied"
    row = get_game(game_id)
    assert row is not None
    assert gf.detect_root(row, ctx) == (str(dest / "0.8"), "pattern")


# ── The queue ──


def test_queue_with_moves_and_copies():
    gate = threading.Event()

    def runner(job, _cancel, _on_bytes, _set_total):
        assert gate.wait(5)
        return gf.MoveOutcome("copied" if job.keep_source else "moved")

    queue = gf.MoveQueue(runner)
    copy = gf.MoveJob(1, "/d", keep_source=True, source_root="/s")
    assert queue.enqueue([copy, gf.MoveJob(2, "/d")]) == [1, 2]
    assert queue.enqueue([gf.MoveJob(1, "/d")]) == []
    assert queue.active_ids("copy") == {1} and queue.active_ids("move") == {2}
    assert queue.busy_reason(1) == gf.COPYING_BUSY
    assert queue.busy_reason(2) == gf.MOVING_BUSY
    assert queue.busy_reason(3) == ""
    assert queue.status()["copies"] == [1]
    gate.set()
    deadline = time.monotonic() + 5
    while queue.active_ids("move") and time.monotonic() < deadline:
        time.sleep(0.01)
    while (status := queue.status())["running"]:
        time.sleep(0.01)
    assert status["summary"]["moved"] == 1 and status["summary"]["copied"] == 1
    assert status["copies"] == []

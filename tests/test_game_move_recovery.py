# SPDX-License-Identifier: GPL-3.0-or-later
"""Recovery of interrupted moves, offline-drive job records and unread move summaries."""

import json
import threading
import time

import pytest

import core.database
import core.game_files as gf
from core.database import add_game, get_game, init_db


class _Crash(BaseException):
    """Stands for wLib being killed: nothing after it runs."""


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    init_db()
    library = tmp_path / "Library"
    library.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    return gf.FilesContext(
        library_folders=[str(library)],
        downloads_folder=str(tmp_path / "Downloads"),
        pattern="{creator}/{title}/{version}",
    )


def _hooks():
    return gf.MoveHooks(running=lambda gid: False, busy=lambda gid: None)


def _game(root):
    root.mkdir(parents=True)
    (root / "Game.exe").write_bytes(b"MZ")
    game_id = add_game(title="Game", exe_path=str(root / "Game.exe"), developer="Dev")
    assert game_id is not None
    return game_id


def test_next_start_finishes_a_move_stopped_before_the_library_update(
    ctx, tmp_path, monkeypatch
):
    root = tmp_path / "Library" / "Game"
    game_id = _game(root)
    dest = tmp_path / "new"
    dest.mkdir()
    real_repoint = core.database.repoint_game_paths

    def killed(*_args):
        raise _Crash()

    monkeypatch.setattr(core.database, "repoint_game_paths", killed)
    with pytest.raises(_Crash):
        _ = gf.run_move_job(
            gf.MoveJob(game_id, str(dest)),
            threading.Event(),
            lambda _n: None,
            lambda _n: None,
            _hooks(),
            ctx,
        )
    # The files moved, the library did not.
    assert (dest / "Game" / "Game.exe").is_file()
    assert not root.exists()
    row = get_game(game_id)
    assert row is not None and row["exe_path"] == str(root / "Game.exe")
    assert len(gf.list_renames()) == 1

    monkeypatch.setattr(core.database, "repoint_game_paths", real_repoint)
    _ = gf.sweep_leftovers(ctx.library_folders)
    row = get_game(game_id)
    assert row is not None and row["exe_path"] == str(dest / "Game" / "Game.exe")
    assert gf.list_renames() == []


def test_same_device_move_leaves_no_rename_record(ctx, tmp_path):
    game_id = _game(tmp_path / "Library" / "Game")
    dest = tmp_path / "new"
    dest.mkdir()
    outcome = gf.run_move_job(
        gf.MoveJob(game_id, str(dest)),
        threading.Event(),
        lambda _n: None,
        lambda _n: None,
        _hooks(),
        ctx,
    )
    assert outcome.status == "moved"
    assert gf.list_renames() == []


@pytest.mark.parametrize("copy", [False, True])
def test_the_list_of_installed_files_still_matches_after_a_move(
    ctx, tmp_path, monkeypatch, copy
):
    from core import added_files

    root = tmp_path / "Library" / "Game"
    game_id = _game(root)
    (root / "data").mkdir()
    for number in range(5):
        (root / "data" / f"{number}.dat").write_bytes(b"x")
    assert added_files.save_installed_list(str(root), added_files.scan_files(str(root)))
    dest = tmp_path / "new"
    dest.mkdir()
    if copy:
        monkeypatch.setattr(gf, "_same_device", lambda _a, _b: False)
        time.sleep(0.01)
    outcome = gf.run_move_job(
        gf.MoveJob(game_id, str(dest)),
        threading.Event(),
        lambda _n: None,
        lambda _n: None,
        _hooks(),
        ctx,
    )
    assert outcome.status == "moved", outcome
    moved = dest / "Game"
    assert added_files.read_list(str(moved)) == added_files.scan_files(str(moved)).files
    (moved / "added.txt").write_bytes(b"x")
    found = added_files.find_added_files(str(moved), str(moved), [str(dest)])
    assert found == added_files.AddedFiles(keep=[added_files.FoundFile("added.txt", 1)])


def test_rename_record_without_the_rename_is_dropped(ctx, tmp_path):
    src = tmp_path / "Library" / "Game"
    src.mkdir(parents=True)
    dest = tmp_path / "new"
    dest.mkdir()
    _ = gf.add_rename(1, str(src), str(dest / "Game"))
    _ = gf.sweep_leftovers(ctx.library_folders)
    assert gf.list_renames() == []
    assert src.is_dir()


def test_rename_record_of_an_offline_drive_stays(ctx, tmp_path):
    _ = gf.add_rename(
        1, str(tmp_path / "gone" / "Game"), str(tmp_path / "offline" / "Game")
    )
    _ = gf.sweep_leftovers(ctx.library_folders)
    assert len(gf.list_renames()) == 1


def _set_recorded_device(path, device):
    with open(gf._jobs_path(), encoding="utf-8") as handle:
        data = json.load(handle)
    data["devices"][path] = device
    with open(gf._jobs_path(), "w", encoding="utf-8") as handle:
        json.dump(data, handle)


def test_record_on_an_unmounted_drive_stays(ctx, tmp_path):
    # The mount point folder is there, but the drive is not mounted on it.
    mount_point = tmp_path / "mnt-drive"
    mount_point.mkdir()
    trash = str(mount_point / ".wlib-trash-1")
    gf.add_job("trash", trash)
    real_device = mount_point.stat().st_dev
    _set_recorded_device(trash, real_device + 1)

    _ = gf.sweep_leftovers(ctx.library_folders)
    assert gf.list_jobs("trash") == [trash]

    # Back on the recorded device, the folder is gone, so the record goes.
    _set_recorded_device(trash, real_device)
    _ = gf.sweep_leftovers(ctx.library_folders)
    assert gf.list_jobs("trash") == []


def test_record_from_an_older_file_without_devices(ctx, tmp_path):
    parent = tmp_path / "Elsewhere"
    parent.mkdir()
    trash = str(parent / ".wlib-trash-1")
    with open(gf._jobs_path(), "w", encoding="utf-8") as handle:
        json.dump({"trash": [trash], "move": []}, handle)
    _ = gf.sweep_leftovers(ctx.library_folders)
    assert gf.list_jobs("trash") == []


def _wait_worker_gone(queue, timeout=5.0):
    # Waits without status(), which would read the summary.
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with queue._lock:
            if queue._thread is None and queue._current is None and not queue._queue:
                return
        time.sleep(0.01)
    raise AssertionError("queue did not finish")


def test_new_move_keeps_an_unread_failure():
    def runner(job, cancel, on_bytes, set_total):
        if job.game_id == 1:
            return gf.MoveOutcome("failed", "Disk full")
        return gf.MoveOutcome("moved")

    queue = gf.MoveQueue(runner)
    assert queue.enqueue([gf.MoveJob(1, "/d")]) == [1]
    _wait_worker_gone(queue)
    # The user queues another move before the UI polls.
    assert queue.enqueue([gf.MoveJob(2, "/d")]) == [2]
    _wait_worker_gone(queue)
    status = queue.status()
    assert status["summary"] == {
        "moved": 1,
        "copied": 0,
        "skipped": 0,
        "cancelled": 0,
        "failed": 1,
        "first_reason": "Disk full",
    }
    assert "summary" not in queue.status()


@pytest.mark.parametrize("copy", [False, True])
def test_version_move(ctx, tmp_path, monkeypatch, copy):
    import ntpath

    root = tmp_path / "Library" / "current"
    gid = _game(root)
    old = root.parent / "previous"
    old.mkdir()
    (old / "game.exe").touch()
    core.database.add_game_launch_target(
        gid,
        "previous",
        str(old / "game.exe"),
        install_root=str(old),
        version_kind="kept",
    )
    dest = tmp_path / "dest"
    dest.mkdir()
    clash = dest / old.name
    clash.mkdir()

    def move():
        return gf.run_move_job(
            gf.MoveJob(gid, str(dest)),
            threading.Event(),
            lambda n: None,
            lambda n: None,
            _hooks(),
            ctx,
        )

    assert move().status == "skipped" and root.exists() and old.exists()
    clash.rmdir()
    if copy:
        monkeypatch.setattr(gf, "_same_device", lambda a, b: False)
        assert move().status == "moved"
    else:
        repoint = core.database.repoint_game_paths

        def fail_second(game_id, src, dst):
            if src == str(old):
                raise _Crash
            return repoint(game_id, src, dst)

        monkeypatch.setattr(core.database, "repoint_game_paths", fail_second)
        with pytest.raises(_Crash):
            move()
        monkeypatch.setattr(core.database, "repoint_game_paths", repoint)
        gf.sweep_leftovers(ctx.library_folders)
    target = core.database.list_game_launch_targets(gid)[0]
    assert target["install_root"] == str(clash)
    assert target["exe_path"] == str(clash / "game.exe")
    with monkeypatch.context() as patch:
        patch.setattr(
            core.database,
            "os",
            __import__("types").SimpleNamespace(path=ntpath, sep=ntpath.sep),
        )
        patch.setattr(core.database, "_resolved_path", lambda path: path)
        assert (
            core.database._moved_path(r"C:\Old\Game.exe", r"c:\old", r"D:\Old")
            == r"D:\Old\Game.exe"
        )


def test_move_takes_a_version_inside_the_default(ctx, tmp_path):
    root = tmp_path / "Library" / "current"
    gid = _game(root)
    inner = root / "v2"
    inner.mkdir()
    (inner / "game.exe").touch()
    core.database.add_game_launch_target(
        gid,
        "v2",
        str(inner / "game.exe"),
        install_root=str(inner),
        version_kind="installed",
    )
    dest = tmp_path / "dest"
    dest.mkdir()
    outcome = gf.run_move_job(
        gf.MoveJob(gid, str(dest)),
        threading.Event(),
        lambda n: None,
        lambda n: None,
        _hooks(),
        ctx,
    )
    assert outcome.status == "moved", outcome
    target = core.database.list_game_launch_targets(gid)[0]
    assert target["install_root"] == str(dest / "current" / "v2")
    assert target["exe_path"] == str(dest / "current" / "v2" / "game.exe")
    assert (dest / "current" / "v2" / "game.exe").exists()


def test_move_rebases_trial_root_when_default_or_both_folders_move(ctx, tmp_path):
    root = tmp_path / "Library" / "current"
    gid = _game(root)
    old = root.parent / "previous"
    old.mkdir()
    (old / "game.exe").touch()
    kept = core.database.add_game_launch_target(
        gid,
        "v0.8",
        str(old / "game.exe"),
        version="0.8",
        install_root=str(old),
        version_kind="kept",
        trial_root=str(root),
        trial_seconds=90,
    )

    # Moving only the default folder rebases trial_root on the kept row whose exe did not move.
    moved_default = tmp_path / "Library" / "current_moved"
    moved_default.mkdir(parents=True)
    (moved_default / "Game.exe").write_bytes(b"MZ")
    res = core.database.repoint_game_paths(gid, str(root), str(moved_default))
    assert res["targets"] == 1
    target_after_default = core.database.get_game_launch_target(kept["id"])
    assert target_after_default is not None
    assert target_after_default["exe_path"] == str(old / "game.exe")
    assert target_after_default["trial_root"] == str(moved_default)
    assert target_after_default["trial_seconds"] == 90
    game_rec = core.database.get_games_by_ids([gid])[0]
    assert game_rec["update_trial"] is not None
    assert game_rec["update_trial"]["target_id"] == kept["id"]

    # Moving both folders through run_move_job keeps the trial open at the new destination.
    dest = tmp_path / "dest_both"
    dest.mkdir()
    outcome = gf.run_move_job(
        gf.MoveJob(gid, str(dest)),
        threading.Event(),
        lambda n: None,
        lambda n: None,
        _hooks(),
        ctx,
    )
    assert outcome.status == "moved", outcome
    target_after_both = core.database.get_game_launch_target(kept["id"])
    assert target_after_both is not None
    assert target_after_both["exe_path"] == str(dest / "previous" / "game.exe")
    assert target_after_both["install_root"] == str(dest / "previous")
    assert target_after_both["trial_root"] == str(dest / "current_moved")
    game_after_both = core.database.get_games_by_ids([gid])[0]
    assert game_after_both["update_trial"] is not None
    assert game_after_both["update_trial"]["target_id"] == kept["id"]

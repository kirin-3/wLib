"""Process classification for move and uninstall plans."""

import os
import subprocess
import sys
import threading

import pytest

import core.game_files as gf
from core.database import add_game, init_db

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="the /proc check is Linux only"
)


def _hooks():
    return gf.GameHooks(running=lambda _gid: False, busy=lambda _gid: None)


@pytest.fixture
def lib(tmp_path, monkeypatch):
    init_db()
    library = tmp_path / "Library"
    library.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    ctx = gf.FilesContext(
        library_folders=[str(library)],
        downloads_folder=str(tmp_path / "Downloads"),
        pattern="{creator}/{title}/{version}",
    )
    return library, ctx


def _install(folder):
    exe = folder / "Game.exe"
    folder.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    game_id = add_game(title="Game", exe_path=str(exe), developer="Dev")
    assert game_id is not None
    return game_id


def _fake_proc(proc, pid, comm, *, exe="", cwd="", cmdline=()):
    entry = proc / str(pid)
    entry.mkdir(parents=True)
    (entry / "comm").write_text(comm + "\n")
    if exe:
        os.symlink(exe, entry / "exe")
    if cwd:
        os.symlink(cwd, entry / "cwd")
    (entry / "cmdline").write_bytes(b"\0".join(w.encode() for w in cmdline) + b"\0")


def test_folder_users_classifies_and_sorts_processes(tmp_path):
    game = tmp_path / "Game"
    game.mkdir()
    exe = game / "Game.EXE"
    exe.touch()
    script = game / "run"
    script.touch(mode=0o755)
    readme = game / "readme.txt"
    readme.touch()
    proc = tmp_path / "proc"

    wine_word = "Z:" + str(exe).replace("/", "\\")
    _fake_proc(proc, 101, "native", exe=str(game / "native (deleted)"))
    _fake_proc(proc, 102, "Game.EXE", cmdline=("wine", wine_word))
    _fake_proc(proc, 103, "sh", cmdline=("sh", str(script)))
    _fake_proc(proc, 104, "loader", exe="/usr/bin/wine64-preloader", cwd=str(game))
    _fake_proc(proc, 105, "DriveD.exe", cwd=str(game), cmdline=(r"D:\Game.exe",))
    _fake_proc(proc, 106, "bash", cwd=str(game))
    _fake_proc(proc, 107, "dolphin", cmdline=("dolphin", str(game)))
    _fake_proc(proc, 108, "gamescopereaper", cmdline=("gamescopereaper", str(exe)))
    _fake_proc(proc, 109, "WineDevice.EXE", exe=str(exe), cwd=str(game))
    _fake_proc(proc, 110, "sibling", cwd=str(tmp_path / "Game2"))
    _fake_proc(proc, 111, "editor", cmdline=("editor", str(readme)))
    # RPG Maker Linux runner: outside the root, started in it, names the folder.
    _fake_proc(
        proc,
        112,
        "nwjs",
        exe="/opt/runner/nw",
        cwd=str(game),
        cmdline=("/opt/runner/nw", "--gamepath", str(game)),
    )
    _fake_proc(proc, os.getpid(), "wlib", exe=str(exe))

    assert gf.folder_users(str(game), str(proc)) == [
        gf.FolderUser(105, "DriveD.exe", True),
        gf.FolderUser(102, "Game.EXE", True),
        gf.FolderUser(104, "loader", True),
        gf.FolderUser(101, "native", True),
        gf.FolderUser(112, "nwjs", True),
        gf.FolderUser(103, "sh", True),
        gf.FolderUser(106, "bash", False),
        gf.FolderUser(107, "dolphin", False),
        gf.FolderUser(111, "editor", False),
    ]


def test_folder_use_messages_list_unique_names(lib, monkeypatch):
    library, ctx = lib
    game_id = _install(library / "Game")
    names = ["bash", "bash", "dolphin", "editor", "sleep", "terminal"]
    assert gf.folder_in_use_reason(names) == (
        "bash, dolphin, editor +2 more still run from this folder. Close it first."
    )
    monkeypatch.setattr(
        gf,
        "folder_users",
        lambda _root: [
            gf.FolderUser(pid, name, False) for pid, name in enumerate(names)
        ],
    )
    entries = gf.plan_uninstall([game_id, 9999], {}, _hooks(), ctx)
    assert entries[0]["in_use_warning"] == (
        "Open in bash, dolphin, editor +2 more. wLib can still delete it."
    )
    assert entries[1]["in_use_warning"] == ""


def test_plans_warn_about_another_process_with_cwd_in_root(lib, tmp_path):
    library, ctx = lib
    root = library / "Game"
    game_id = _install(root)
    dest = tmp_path / "dest"
    dest.mkdir()
    proc = subprocess.Popen(["sleep", "30"], cwd=root)
    try:
        uninstall = gf.plan_uninstall([game_id], {}, _hooks(), ctx)[0]
        move = gf.plan_move([game_id], str(dest), {}, _hooks(), ctx)[0]
        assert uninstall["in_use_warning"] == "Open in sleep. wLib can still delete it."
        assert move["in_use_warning"] == "Open in sleep. wLib can still move it."
        assert gf.entry_problem(uninstall) == gf.entry_problem(move) == ""
    finally:
        proc.kill()
        _ = proc.wait()
    assert gf.plan_uninstall([game_id], {}, _hooks(), ctx)[0]["in_use_warning"] == ""


def test_plans_block_a_live_game_script(lib, tmp_path):
    library, ctx = lib
    root = library / "Game"
    game_id = _install(root)
    dest = tmp_path / "dest"
    dest.mkdir()
    script = root / "run-game"
    script.write_text("#!/bin/sh\nread -r line\n")
    script.chmod(0o755)
    # Keep the script alive without starting a child or relying on its cwd.
    proc = subprocess.Popen([str(script)], cwd=tmp_path, stdin=subprocess.PIPE)
    try:
        uninstall = gf.plan_uninstall([game_id], {}, _hooks(), ctx)[0]
        move = gf.plan_move([game_id], str(dest), {}, _hooks(), ctx)[0]
        for entry in (uninstall, move):
            assert entry["blocked_reason"] == (
                "run-game still runs from this folder. Close it first."
            )
            assert entry["in_use_warning"] == ""
    finally:
        proc.kill()
        _ = proc.communicate()
    assert gf.plan_uninstall([game_id], {}, _hooks(), ctx)[0]["blocked_reason"] == ""


def _whole(text):
    """One text of the language, without English around it."""
    return text.startswith("⟦") and text.endswith("⟧")


def test_a_blocked_move_is_one_sentence_in_the_language_in_use(
    lib, tmp_path, monkeypatch, in_language
):
    library, ctx = lib
    game_id = _install(library / "Game")
    dest = tmp_path / "dest"
    dest.mkdir()
    shown = in_language()
    for games, english in (
        (["Game.exe"], "Game.exe still runs from this folder. Close it first."),
        (["A", "B"], "A, B still run from this folder. Close it first."),
    ):
        users = [gf.FolderUser(pid, name, True) for pid, name in enumerate(games)]
        monkeypatch.setattr(gf, "folder_users", lambda _root, users=users: users)
        entry = gf.plan_move([game_id], str(dest), {}, _hooks(), ctx)[0]
        assert entry["blocked_reason"] == english
        assert _whole(shown(entry)["blocked_reason"])


def test_a_move_that_keeps_files_says_so_in_the_language_in_use(
    lib, tmp_path, monkeypatch, in_language
):
    library, ctx = lib
    root = library / "Game"
    game_id = _install(root)
    dest = tmp_path / "dest"
    dest.mkdir()
    monkeypatch.setattr(gf, "_same_device", lambda _a, _b: False)
    monkeypatch.setattr(gf, "trash_root", lambda _root, _folders: "kept")
    shown = in_language()
    outcome = gf.run_move_job(
        gf.MoveJob(game_id, str(dest)),
        threading.Event(),
        lambda _done: None,
        lambda _total: None,
        gf.MoveHooks(running=lambda _gid: False, busy=lambda _gid: None),
        ctx,
    )
    assert outcome.status == "moved"
    assert outcome.warning.startswith(f"The old folder {root} could not be moved")
    assert _whole(shown(outcome.warning))

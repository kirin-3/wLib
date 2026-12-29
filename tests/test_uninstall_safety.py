# SPDX-License-Identifier: GPL-3.0-or-later
"""Uninstall refuses link roots, keeps the game when no rename works, and
backs up loose save files next to the executable."""

import os

import pytest

import core.game_files as gf
from core.database import add_game, get_game, init_db
from core.game_saves import backup_saves, game_backup_dir, list_backups


@pytest.fixture
def lib(tmp_path, monkeypatch):
    init_db()
    library = tmp_path / "Library"
    library.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    ctx = gf.FilesContext(
        library_folders=[str(library)],
        downloads_folder=str(tmp_path / "Downloads"),
        pattern="{creator}/{title}/{version}",
    )
    return library, ctx


def _add(exe):
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b"MZ")
    game_id = add_game(title="Game", exe_path=str(exe), developer="Dev")
    assert game_id is not None
    return game_id


def _hooks(**extra):
    return gf.UninstallHooks(
        running=lambda _gid: False,
        busy=lambda _gid: None,
        saves_folder=lambda _gid: "",
        **extra,
    )


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_link_root_is_refused_and_real_root_works(lib, tmp_path):
    library, ctx = lib
    real = tmp_path / "OtherDrive" / "Game"
    real.mkdir(parents=True)
    exe = real / "Game.exe"
    link = library / "Game"
    link.symlink_to(real, target_is_directory=True)
    game_id = _add(link / "Game.exe")

    plan = gf.plan_uninstall([game_id], {}, _hooks(), ctx)[0]
    assert plan["root"] == str(link)
    assert plan["removable"] is False
    assert str(real) in str(plan["reason"])

    results = gf.run_uninstall(
        [game_id], {}, backup=False, remove_from_library=False, hooks=_hooks(), ctx=ctx
    )
    assert results[0]["success"] is False
    assert link.is_symlink() and exe.exists()
    game = get_game(game_id)
    assert game is not None and game["exe_path"]

    results = gf.run_uninstall(
        [game_id],
        {game_id: str(real)},
        backup=False,
        remove_from_library=False,
        hooks=_hooks(),
        ctx=ctx,
    )
    assert results[0]["success"] is True
    assert not real.exists()


def test_failed_renames_keep_files_and_entry(lib, monkeypatch):
    library, ctx = lib
    root = library / "Game"
    game_id = _add(root / "Game.exe")
    real_rename = os.rename

    def refuse(src, dst):
        if os.path.basename(str(dst)).startswith(gf.UNINSTALL_PREFIX):
            raise PermissionError(13, "Read-only file system")
        real_rename(src, dst)

    monkeypatch.setattr(gf.os, "rename", refuse)
    results = gf.run_uninstall(
        [game_id], {}, backup=False, remove_from_library=False, hooks=_hooks(), ctx=ctx
    )
    assert results[0]["success"] is False
    assert "nothing was deleted" in str(results[0]["error"])
    assert "Read-only file system" in str(results[0]["error"])
    assert (root / "Game.exe").exists()
    game = get_game(game_id)
    assert game is not None and game["exe_path"] == str(root / "Game.exe")


def test_loose_saves_are_planned_and_backed_up(lib, tmp_path):
    library, ctx = lib
    root = library / "Game"
    game_id = _add(root / "Game.exe")
    (root / "Save01.rvdata2").write_bytes(b"save")
    (root / "Data.rvdata2x").write_bytes(b"x")

    plan = gf.plan_uninstall([game_id], {}, _hooks(), ctx)[0]
    assert plan["saves_folder"] == str(root)
    assert plan["saves_inside_root"] is True
    assert plan["save_files"] == ["Save01.rvdata2"]

    backups_root = tmp_path / "backups"
    calls = []

    def backup_files(gid, folder, files):
        calls.append((gid, folder, list(files)))
        _ = backup_saves(folder, str(backups_root), gid, None, files=files)
        return None

    results = gf.run_uninstall(
        [game_id],
        {},
        backup=True,
        remove_from_library=False,
        hooks=_hooks(backup_save_files=backup_files),
        ctx=ctx,
    )
    assert results[0]["success"] is True
    assert calls == [(game_id, str(root), ["Save01.rvdata2"])]
    backup_dir = game_backup_dir(str(backups_root), game_id)
    names = list_backups(backup_dir)
    assert len(names) == 1
    assert sorted(os.listdir(os.path.join(backup_dir, names[0]))) == ["Save01.rvdata2"]


def test_loose_save_backup_error_keeps_files(lib):
    library, ctx = lib
    root = library / "Game"
    game_id = _add(root / "Game.exe")
    (root / "Save01.rvdata2").write_bytes(b"save")
    results = gf.run_uninstall(
        [game_id],
        {},
        backup=True,
        remove_from_library=False,
        hooks=_hooks(backup_save_files=lambda _g, _f, _n: "disk full"),
        ctx=ctx,
    )
    assert results[0]["success"] is False
    assert "disk full" in str(results[0]["error"])
    assert (root / "Save01.rvdata2").exists()


def test_version_guard_and_crash(lib, monkeypatch):
    from core import database

    library, ctx = lib
    main = library / "current" / "game.exe"
    gid = _add(main)
    tid = database.add_game_launch_target(
        gid, "shared", str(main.parent / "other.exe"), version_kind="installed"
    )["id"]
    assert (
        "default version"
        in gf.plan_uninstall([gid], {}, _hooks(), ctx, tid)[0]["blocked_reason"]
    )
    old = library / "old" / "game.exe"
    old.parent.mkdir()
    old.touch()
    tid = database.add_game_launch_target(gid, "old", str(old), version_kind="kept")[
        "id"
    ]

    def crash(_tid):
        raise KeyboardInterrupt

    monkeypatch.setattr(database, "delete_game_launch_target", crash)
    with pytest.raises(KeyboardInterrupt):
        gf.run_uninstall(
            [gid],
            {},
            backup=False,
            remove_from_library=False,
            hooks=_hooks(),
            ctx=ctx,
            target_id=tid,
        )
    gf.sweep_leftovers(ctx.library_folders)
    assert main.exists() and list(library.glob(".wlib-uninstall-*/game.exe"))


def test_version_stage_failure_restores_default(lib, monkeypatch):
    from core import database

    library, ctx = lib
    main = library / "current" / "game.exe"
    gid = _add(main)
    old = library / "old" / "game.exe"
    old.parent.mkdir()
    old.touch()
    database.add_game_launch_target(gid, "old", str(old), version_kind="kept")
    stage = gf.stage_removal

    def fail_old(root, folders):
        if root == str(old.parent):
            assert not main.exists()
            return gf.StagedRemoval(root, error="in use")
        return stage(root, folders)

    monkeypatch.setattr(gf, "stage_removal", fail_old)
    result = gf.run_uninstall(
        [gid], {}, backup=False, remove_from_library=False, hooks=_hooks(), ctx=ctx
    )
    assert "in use" in result[0]["error"]
    assert main.exists() and old.exists()
    assert database.list_game_launch_targets(gid)


def test_a_warning_about_every_version_is_translated(lib, monkeypatch, in_language):
    from core import database

    library, ctx = lib
    main = library / "current" / "game.exe"
    gid = _add(main)
    old = library / "old" / "game.exe"
    old.parent.mkdir()
    old.write_bytes(b"MZ")
    database.add_game_launch_target(gid, "old", str(old), version_kind="kept")
    monkeypatch.setattr(
        gf,
        "folder_users",
        lambda root: [gf.FolderUser(1, os.path.basename(str(root)), False)],
    )
    warning = gf.plan_uninstall([gid], {}, _hooks(), ctx)[0]["in_use_warning"]
    assert warning == (
        "Open in current. wLib can still delete it. "
        "Open in old. wLib can still delete it."
    )
    assert in_language()(warning) == (
        "⟦Open in current. wLib can still delete it.⟧ "
        "⟦Open in old. wLib can still delete it.⟧"
    )


def test_full_uninstall_takes_a_version_inside_the_default(lib):
    from core import database

    library, ctx = lib
    main = library / "current" / "game.exe"
    gid = _add(main)
    inner = main.parent / "v2" / "game.exe"
    inner.parent.mkdir()
    inner.write_bytes(b"MZ")
    tid = database.add_game_launch_target(
        gid, "v2", str(inner), version_kind="installed", install_root=str(inner.parent)
    )["id"]
    alone = gf.plan_uninstall([gid], {}, _hooks(), ctx, tid)[0]
    assert "inside the default" in str(alone["blocked_reason"])
    plan = gf.plan_uninstall([gid], {}, _hooks(), ctx)[0]
    assert plan["blocked_reason"] == ""
    assert [v["covered"] for v in plan["versions"]] == [True]
    results = gf.run_uninstall(
        [gid], {}, backup=False, remove_from_library=False, hooks=_hooks(), ctx=ctx
    )
    assert results[0]["success"] is True, results
    assert not main.parent.exists()
    assert database.list_game_launch_targets(gid) == []


def test_full_uninstall_refuses_a_version_that_holds_the_default(lib):
    from core import database

    library, ctx = lib
    main = library / "Dev" / "current" / "game.exe"
    gid = _add(main)
    outer = library / "Dev" / "game.exe"
    outer.write_bytes(b"MZ")
    database.add_game_launch_target(
        gid, "v0", str(outer), version_kind="installed", install_root=str(outer.parent)
    )
    plan = gf.plan_uninstall([gid], {}, _hooks(), ctx)[0]
    assert plan["blocked_reason"] == "v0: This folder holds the default version."

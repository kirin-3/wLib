# SPDX-License-Identifier: GPL-3.0-or-later
"""Adding mods: staging, root detection, preview and confirm (core/game_mods.py)."""

import os
import shutil
import subprocess
import sys
import threading
import zipfile

import pytest

import core.game_mods as gm
import core.game_mods_staging as gms
from core.archive_install import ArchiveInstallError, ArchivePasswordRequired


def _write(root, rel, text="x"):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def _files(root):
    result = {}
    for current, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != gm.MODS_DIR]
        for name in files:
            path = os.path.join(current, name)
            with open(path, encoding="utf-8") as handle:
                result[os.path.relpath(path, root).replace(os.sep, "/")] = handle.read()
    return result


def _zip(path, entries):
    with zipfile.ZipFile(path, "w") as archive:
        for name, text in entries.items():
            archive.writestr(name, text)
    return str(path)


def _folder(root, files):
    for rel, text in files.items():
        _write(root, rel, text)
    return root


@pytest.fixture
def renpy(tmp_path):
    root = str(tmp_path / "Ren")
    _folder(
        root,
        {
            "Game.sh": "sh",
            "renpy/common.rpy": "c",
            "game/script.rpy": "game script",
            "game/script.rpyc": "game compiled",
            "game/images/bg.png": "bg",
        },
    )
    return root


@pytest.fixture
def mv(tmp_path):
    root = str(tmp_path / "MV")
    _folder(
        root,
        {
            "Game.exe": "exe",
            "www/index.html": "html",
            "www/js/plugins.js": "game plugins",
            "www/img/pictures/a.png": "a",
            "www/data/System.json": "{}",
        },
    )
    return root


def _staging_exists(root):
    return os.path.isdir(os.path.join(root, gm.MODS_DIR, "staging"))


# ── 2.1 staging ──


def test_zip_is_extracted_into_staging(renpy, tmp_path):
    archive = _zip(tmp_path / "m.zip", {"MyMod v2/game/mod.rpy": "mod"})
    staged = gms.stage_archive(renpy, archive)
    staging = gm.staging_dir(renpy, staged)
    assert gm.staged_files(staging) == ["MyMod v2/game/mod.rpy"]
    assert os.path.isfile(archive)
    gm.discard_staged(renpy, staged)
    assert not os.path.exists(os.path.join(renpy, gm.MODS_DIR))


def test_unsafe_zip_is_rejected_and_changes_nothing(renpy, tmp_path):
    before = _files(renpy)
    archive = _zip(tmp_path / "evil.zip", {"../evil.rpy": "evil", "game/a.rpy": "a"})
    with pytest.raises(ArchiveInstallError):
        gms.stage_archive(renpy, archive)
    assert _files(renpy) == before
    assert not _staging_exists(renpy)
    assert not os.path.exists(tmp_path / "evil.rpy")


@pytest.mark.skipif(shutil.which("7z") is None, reason="7z not installed")
def test_password_zip(renpy, tmp_path):
    src = tmp_path / "src"
    _write(str(src), "game/mod.rpy", "mod")
    archive = tmp_path / "p.zip"
    subprocess.run(
        ["7z", "a", "-tzip", "-pSecret1", "-mem=AES256", str(archive), "game"],
        cwd=str(src),
        check=True,
        capture_output=True,
    )
    with pytest.raises(ArchivePasswordRequired) as info:
        gms.stage_archive(renpy, str(archive))
    assert "password" in str(info.value).lower()
    assert not _staging_exists(renpy)
    staged = gms.stage_archive(renpy, str(archive), password="Secret1")
    assert gm.staged_files(gm.staging_dir(renpy, staged)) == ["game/mod.rpy"]


def test_cancel_deletes_staging(renpy, tmp_path):
    archive = _zip(tmp_path / "m.zip", {f"game/f{i}.rpy": "x" for i in range(50)})
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(gm.ModError) as info:
        gms.stage_archive(renpy, archive, cancel=cancel)
    assert str(info.value) == gm.CANCELLED
    assert not _staging_exists(renpy)


def test_folder_is_copied_and_source_kept(renpy, tmp_path):
    source = _folder(str(tmp_path / "ModFolder"), {"game/mod.rpy": "mod"})
    seen = []
    staged = gms.stage_folder(renpy, source, bytes_cb=lambda d, t: seen.append((d, t)))
    assert gm.staged_files(gm.staging_dir(renpy, staged)) == ["game/mod.rpy"]
    assert os.path.isfile(os.path.join(source, "game", "mod.rpy"))
    assert seen and seen[-1] == (3, 3)


def test_folder_copy_cancel_deletes_staging(renpy, tmp_path):
    source = _folder(str(tmp_path / "ModFolder"), {"game/mod.rpy": "mod"})
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(gm.ModError):
        gms.stage_folder(renpy, source, cancel=cancel)
    assert not _staging_exists(renpy)


def test_folder_inside_game_is_refused(renpy):
    with pytest.raises(gm.ModError):
        gms.stage_folder(renpy, os.path.join(renpy, "game"))


# ── 2.2 root detection ──


def _detect(game, tmp_path, files):
    staging = _folder(str(tmp_path / "staging"), files)
    return gm.detect_mod_root(staging, game)


def test_wrapper_folder(renpy, tmp_path):
    result = _detect(renpy, tmp_path, {"MyMod v2/game/mod.rpy": "m"})
    assert result.clear
    assert (result.best.root, result.best.target) == ("MyMod v2", "")


def test_loose_renpy_files_go_to_game(renpy, tmp_path):
    result = _detect(renpy, tmp_path, {"mod.rpy": "m", "mod2.rpyc": "c"})
    assert result.clear
    assert (result.best.root, result.best.target) == ("", "game")


def test_mv_folders_without_www(mv, tmp_path):
    result = _detect(mv, tmp_path, {"js/plugins.js": "p", "img/pictures/b.png": "b"})
    assert result.clear
    assert (result.best.root, result.best.target) == ("", "www")


def test_mv_folders_with_www(mv, tmp_path):
    result = _detect(mv, tmp_path, {"Mod/www/js/plugins.js": "p"})
    assert result.clear
    assert (result.best.root, result.best.target) == ("Mod", "")


def test_no_clear_match(renpy, tmp_path):
    result = _detect(renpy, tmp_path, {"stuff/a.txt": "a", "other/b.png": "b"})
    assert not result.clear
    assert not result.not_drop_in


def test_two_equal_candidates_are_not_clear(mv, tmp_path):
    result = _detect(mv, tmp_path, {"A/www/x.txt": "a", "B/www/y.txt": "b"})
    assert not result.clear
    assert {c.root for c in result.candidates[:2]} == {"A", "B"}


def test_patcher_is_not_a_drop_in_mod(renpy, tmp_path):
    result = _detect(renpy, tmp_path, {"Patcher.exe": "MZ", "readme.txt": "r"})
    assert result.not_drop_in
    assert result.best is None


# ── 2.3 preview ──


def _stage(root, tmp_path, files):
    return gms.stage_folder(root, _folder(str(tmp_path / "src"), files))


def test_preview_counts(mv, tmp_path):
    files = {f"www/img/pictures/new{i}.png": "n" for i in range(12)}
    files.update(
        {"www/js/plugins.js": "p", "www/img/pictures/a.png": "a", "www/index.html": "h"}
    )
    staged = _stage(mv, tmp_path, files)
    before = _files(mv)
    preview = gm.build_preview(mv, staged, "", "", gm.read_state(mv))
    assert (preview.files, preview.new, preview.replaced, preview.shared) == (
        15,
        12,
        3,
        0,
    )
    assert _files(mv) == before


def test_preview_recounts_for_another_target(mv, tmp_path):
    staged = _stage(mv, tmp_path, {"js/plugins.js": "p", "js/new.js": "n"})
    at_root = gm.build_preview(mv, staged, "", "", gm.read_state(mv))
    in_www = gm.build_preview(mv, staged, "", "www", gm.read_state(mv))
    assert (at_root.new, at_root.replaced) == (2, 0)
    assert (in_www.new, in_www.replaced) == (1, 1)


def test_preview_counts_files_enabled_mods_give(mv, tmp_path):
    first = _stage(mv, tmp_path, {"www/js/plugins.js": "1"})
    gm.add_staged_mod(
        mv,
        1,
        first,
        mod_root="",
        target="",
        name="One",
        made_for="",
        source="",
        added_at="",
        enable=True,
    )
    shutil.rmtree(tmp_path / "src")
    second = _stage(mv, tmp_path, {"www/js/plugins.js": "2", "www/js/z.js": "z"})
    preview = gm.build_preview(mv, second, "", "", gm.read_state(mv))
    assert (preview.new, preview.replaced, preview.shared) == (1, 1, 1)
    assert preview.shared_with == ["One"]


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="Windows folders cannot hold two names that differ only in case",
)
def test_preview_case_warning(mv, tmp_path):
    staging = gm.staging_dir(mv, "abc123")
    _folder(staging, {"www/img/Pictures/A.png": "1", "www/img/Pictures/a.png": "2"})
    preview = gm.build_preview(mv, "abc123", "", "", gm.read_state(mv))
    assert preview.files == 1
    assert preview.case_duplicates == ["www/img/Pictures/a.png"]
    assert preview.replaced == 1


def test_preview_compiled_warning(renpy, tmp_path):
    staged = _stage(renpy, tmp_path, {"game/script.rpyc": "c", "game/other.rpyc": "o"})
    preview = gm.build_preview(renpy, staged, "", "", gm.read_state(renpy))
    assert preview.compiled_warnings == ["game/script.rpyc"]


def test_preview_refuses_paths_outside(renpy, tmp_path):
    staged = _stage(renpy, tmp_path, {"game/a.rpy": "a"})
    for bad in ("../x", "/etc", ".wlib-mods", "C:\\x"):
        with pytest.raises(gm.ModError):
            gm.build_preview(renpy, staged, "", bad, gm.read_state(renpy))
    with pytest.raises(gm.ModError):
        gm.build_preview(renpy, staged, "../..", "", gm.read_state(renpy))


# ── 2.4 confirm ──


def test_add_mod_changes_no_game_file(renpy, tmp_path):
    before = _files(renpy)
    staged = gms.stage_archive(
        renpy,
        _zip(
            tmp_path / "m.zip",
            {"MyMod/game/script.rpy": "mod", "MyMod/readme.txt": "r"},
        ),
    )
    mod = gm.add_staged_mod(
        renpy,
        1,
        staged,
        mod_root="MyMod",
        target="",
        name=" My mod ",
        made_for="0.5",
        source="m.zip",
        added_at="t",
    )
    assert _files(renpy) == before
    state = gm.read_state(renpy)
    assert [m.id for m in state.mods] == [mod.id]
    assert (mod.name, mod.enabled, mod.made_for, mod.files) == (
        "My mod",
        False,
        "0.5",
        ["game/script.rpy", "readme.txt"],
    )
    assert mod.size == 4
    assert os.path.isfile(
        os.path.join(renpy, gm.MODS_DIR, "mods", mod.id, "game", "script.rpy")
    )
    assert not _staging_exists(renpy)


def test_add_and_turn_on_is_last(renpy, tmp_path):
    a = _stage(renpy, tmp_path, {"game/a.rpy": "a"})
    gm.add_staged_mod(
        renpy,
        1,
        a,
        mod_root="",
        target="",
        name="A",
        made_for="",
        source="",
        added_at="",
    )
    shutil.rmtree(tmp_path / "src")
    b = _stage(renpy, tmp_path, {"game/script.rpy": "b"})
    mod = gm.add_staged_mod(
        renpy,
        1,
        b,
        mod_root="",
        target="",
        name="B",
        made_for="",
        source="",
        added_at="",
        enable=True,
    )
    state = gm.read_state(renpy)
    assert [m.name for m in state.mods] == ["A", "B"]
    assert state.mods[-1].enabled and mod.enabled
    with open(os.path.join(renpy, "game", "script.rpy"), encoding="utf-8") as handle:
        assert handle.read() == "b"


def test_patcher_cannot_be_added(renpy, tmp_path):
    staged = _stage(renpy, tmp_path, {"Patcher.exe": "MZ", "readme.txt": "r"})
    with pytest.raises(gm.ModError) as info:
        gm.add_staged_mod(
            renpy,
            1,
            staged,
            mod_root="",
            target="",
            name="P",
            made_for="",
            source="",
            added_at="",
        )
    assert str(info.value) == gm.NOT_DROP_IN


def test_remove_enabled_mod_restores_game(renpy, tmp_path):
    before = _files(renpy)
    staged = _stage(renpy, tmp_path, {"game/script.rpy": "mod", "game/new.rpy": "n"})
    mod = gm.add_staged_mod(
        renpy,
        1,
        staged,
        mod_root="",
        target="",
        name="M",
        made_for="",
        source="",
        added_at="",
        enable=True,
    )
    _write(renpy, "game/script.rpyc", "from mod")
    gm.remove_mod(renpy, 1, mod.id)
    assert _files(renpy) == before
    assert gm.read_state(renpy).mods == []
    assert not os.path.exists(os.path.join(renpy, gm.MODS_DIR, "mods", mod.id))


def test_remove_works_when_a_mod_file_was_deleted(renpy, tmp_path):
    before = _files(renpy)
    staged = _stage(renpy, tmp_path, {"game/script.rpy": "mod", "game/new.rpy": "n"})
    mod = gm.add_staged_mod(
        renpy,
        1,
        staged,
        mod_root="",
        target="",
        name="M",
        made_for="",
        source="",
        added_at="",
        enable=True,
    )
    os.remove(os.path.join(renpy, "game", "new.rpy"))
    gm.remove_mod(renpy, 1, mod.id)
    assert _files(renpy) == before


def test_turn_on_clears_update_note(renpy, tmp_path):
    staged = _stage(renpy, tmp_path, {"game/a.rpy": "a"})
    mod = gm.add_staged_mod(
        renpy,
        1,
        staged,
        mod_root="",
        target="",
        name="A",
        made_for="",
        source="",
        added_at="",
    )
    state = gm.read_state(renpy)
    state.mods[0].note = gm.UpdateNote("0.5", "0.6", [])
    state.restore_set = [mod.id]
    gm.write_state(renpy, state)
    state = gm.set_enabled(renpy, 1, mod.id, True)
    assert state.mods[0].note is None and state.restore_set == []
    assert gm.read_state(renpy).mods[0].note is None


def test_order_must_list_every_mod(renpy, tmp_path):
    staged = _stage(renpy, tmp_path, {"game/a.rpy": "a"})
    mod = gm.add_staged_mod(
        renpy,
        1,
        staged,
        mod_root="",
        target="",
        name="A",
        made_for="",
        source="",
        added_at="",
    )
    with pytest.raises(gm.ModError):
        gm.set_order(renpy, 1, [mod.id, mod.id])
    with pytest.raises(gm.ModError):
        gm.set_order(renpy, 1, [])


def test_readme_in_game_and_mod_is_no_match(mv, tmp_path):
    _write(mv, "readme.txt", "game readme")
    unclear = _detect(mv, tmp_path, {"A/readme.txt": "a", "B/notes.txt": "b"})
    assert not unclear.clear and unclear.best is None
    shutil.rmtree(tmp_path / "staging")
    patcher = _detect(mv, tmp_path, {"Patcher.exe": "MZ", "readme.txt": "r"})
    assert patcher.not_drop_in

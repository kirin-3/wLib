# SPDX-License-Identifier: GPL-3.0-or-later

import builtins
import ctypes
import io
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

import core.archive_install as ai
import core.game_files as game_files
import core.game_mods as mods
import core.game_mods_staging as mod_staging
from core import database
from core.archive_install import (
    ArchiveSafetyError,
    copy_tree_parallel,
    extract_archive,
    extract_tar,
    extract_with_tool,
    extract_zip,
    install_archive,
    junk_paths,
)


def test_junk_paths_uses_case_insensitive_names_and_same_folder_siblings():
    junk = {
        "Game/.DS_Store",
        "Game/www/tHumbs.Db",
        "Game/www/desktop.INI",
        "__MACOSX/",
        "__MACOSX/a/b",
        "Game/www/._IMG.png",
    }
    kept = {
        "Game/www/img.png",
        "Game/www/._config",
        "Game/config",
        "Game/www/._standalone",
        "Game/www/._folder/",
        "Game/www/folder/",
        "Game/.itch.toml",
    }
    assert junk_paths([*junk, *kept]) == junk


def test_extract_zip_skips_junk_in_every_folder(tmp_path):
    archive = tmp_path / "game.zip"
    with ZipFile(archive, "w") as zip_file:
        for name in (
            "Game.exe",
            "www/.DS_Store",
            "www/Thumbs.db",
            "www/img.png",
            "www/._IMG.png",
            "www/._keep",
            "__MACOSX/www/._img.png",
        ):
            zip_file.writestr(name, name)
    output = tmp_path / "output"
    assert extract_zip(str(archive), str(output), workers=2) == 3
    assert {path.name for path in output.iterdir()} == {"Game.exe", "www"}
    assert {path.name for path in (output / "www").iterdir()} == {"img.png", "._keep"}


@pytest.mark.parametrize("unsafe", ["../.DS_Store", "__MACOSX/file/child"])
def test_extract_zip_checks_junk_before_writing(tmp_path, unsafe):
    archive = tmp_path / "unsafe.zip"
    with ZipFile(archive, "w") as zip_file:
        zip_file.writestr("Game.exe", "")
        zip_file.writestr("__MACOSX/file", "")
        zip_file.writestr(unsafe, "")
    output = tmp_path / "output"
    with pytest.raises(ArchiveSafetyError):
        extract_zip(str(archive), str(output))
    assert not list(output.iterdir())


def test_copy_tree_filters_before_grouping_hard_links(tmp_path):
    source = tmp_path / "source"
    (source / "www").mkdir(parents=True)
    (source / "www" / "__MACOSX").mkdir()
    (source / "www" / "__MACOSX" / "hidden").write_bytes(b"junk")
    junk = source / ".DS_Store"
    junk.write_bytes(b"game data")
    os.link(junk, source / "www" / "img.png")
    os.link(junk, source / "www" / "other.png")
    (source / "www" / "._img.png").write_bytes(b"junk")
    (source / "www" / "._keep").write_bytes(b"keep")
    output = tmp_path / "output"
    output.mkdir()

    assert copy_tree_parallel(str(source), str(output), 2, hard_links=True) == 3

    assert {path.name for path in output.iterdir()} == {"www"}
    www = output / "www"
    assert {path.name for path in www.iterdir()} == {"img.png", "other.png", "._keep"}
    assert (www / "img.png").samefile(www / "other.png")


def _add_tar_file(archive, name):
    member = tarfile.TarInfo(name)
    member.size = 1
    archive.addfile(member, io.BytesIO(b"x"))


@pytest.mark.parametrize(("suffix", "mode"), [(".tar", "w"), (".tar.gz", "w:gz")])
def test_extract_tar_skips_fixed_junk(tmp_path, suffix, mode):
    archive = tmp_path / f"game{suffix}"
    with tarfile.open(archive, mode) as tar:
        for name in (
            "Game.exe",
            "www/.DS_Store",
            "www/dEsktop.ini",
            "www/img.png",
            "www/._img.png",
            "www/__MACOSX/data/Thumbs.db",
        ):
            _add_tar_file(tar, name)
    output = tmp_path / "output"
    assert extract_tar(str(archive), str(output)) == 3
    assert {path.name for path in output.iterdir()} == {"Game.exe", "www"}
    assert {path.name for path in (output / "www").iterdir()} == {
        "img.png",
        "._img.png",
    }


@pytest.mark.parametrize("kind", ["path", "link", "special"])
def test_extract_tar_checks_skipped_members(tmp_path, kind):
    archive = tmp_path / "unsafe.tar"
    with tarfile.open(archive, "w") as tar:
        if kind == "path":
            _add_tar_file(tar, "../.DS_Store")
        else:
            member = tarfile.TarInfo(".DS_Store")
            member.type = tarfile.SYMTYPE if kind == "link" else tarfile.FIFOTYPE
            member.linkname = "../outside"
            tar.addfile(member)
    output = tmp_path / "output"
    with pytest.raises(ArchiveSafetyError):
        extract_tar(str(archive), str(output))
    assert not list(output.iterdir())


@pytest.mark.parametrize("install", [True, False])
def test_tar_post_pass_drops_appledouble_with_a_sibling(tmp_path, install):
    archive = tmp_path / "game.tar"
    with tarfile.open(archive, "w") as tar:
        for name in ("Game.exe", "www/._IMG.png", "www/img.png", "www/._config"):
            _add_tar_file(tar, name)
    library = tmp_path / "lib"
    library.mkdir()
    if install:
        database.init_db()
        result = install_archive(
            str(archive), library_folder=str(library), pattern="{title}", title="Game"
        )
        assert result["success"] is True
        output = library / "Game"
    else:
        output = library / "staging"
        extract_archive(str(archive), str(output), library_folder=str(library))
    assert {path.name for path in (output / "www").iterdir()} == {"img.png", "._config"}


def _tool(name):
    tool = shutil.which(name)
    if tool is None:
        pytest.skip(f"{name} is not installed")
    return tool


def _make_tool_archive(tmp_path, format, password=""):
    source = tmp_path / "source"
    paths = (
        "Game.exe",
        ".dS_Store",
        "www/THumBs.DB",
        "www/desKtop.ini",
        "www/img.png",
        "www/._IMG.png",
        "www/._config",
        "www/__MaCoSx/inside/other",
        "__MACOSX/www/._img.png",
    )
    for name in paths:
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name, encoding="utf-8")
    archive = tmp_path / f"game.{format}"
    if format == "rar":
        command = [_tool("rar"), "a", "-r"]
    else:
        command = [_tool("7z"), "a", f"-t{format}"]
    if password:
        command.append(f"-p{password}")
        if format == "zip":
            command.append("-mem=AES256")
    subprocess.run(
        [*command, str(archive), "."], cwd=source, capture_output=True, check=True
    )
    return archive


@pytest.mark.parametrize(
    ("tool_name", "format", "password"),
    [("7z", "7z", ""), ("7z", "7z", "secret"), ("bsdtar", "zip", "secret")],
)
def test_external_tool_excludes_fixed_junk(tmp_path, tool_name, format, password):
    tool = _tool(tool_name)
    archive = _make_tool_archive(tmp_path, format, password)
    output = tmp_path / "output"
    extract_with_tool(tool, str(archive), str(output), password=password)
    assert {path.name for path in output.iterdir()} == {"Game.exe", "www"}
    assert {path.name for path in (output / "www").iterdir()} == {
        "img.png",
        "._IMG.png",
        "._config",
    }


def test_bsdtar_still_checks_junk_metadata(tmp_path):
    tool = _tool("bsdtar")
    archive = tmp_path / "metadata.tar"
    with tarfile.open(archive, "w") as tar:
        _add_tar_file(tar, "Game.exe")
        link = tarfile.TarInfo(".DS_Store")
        link.type = tarfile.SYMTYPE
        link.linkname = "../outside"
        tar.addfile(link)
    output = tmp_path / "output"
    with pytest.raises(ArchiveSafetyError, match="outside"):
        extract_with_tool(tool, str(archive), str(output))
    assert not list(output.iterdir())


@pytest.mark.skipif(
    sys.platform == "win32", reason="Needs a Unix symlink to pack with 7-Zip"
)
def test_7zip_skips_checked_junk_symlink(tmp_path):
    tool = _tool("7z")
    (tmp_path / "data").write_bytes(b"data")
    (tmp_path / ".DS_Store").symlink_to("data")
    archive = tmp_path / "symlink.7z"
    packed = subprocess.run(
        [tool, "a", "-snl", str(archive), "data", ".DS_Store"],
        cwd=tmp_path,
        capture_output=True,
    )
    if packed.returncode == 7:
        pytest.skip("This 7-Zip does not support storing symlinks in 7z archives")
    packed.check_returncode()
    listing = subprocess.run(
        [tool, "l", "-slt", str(archive)], capture_output=True, check=True, text=True
    ).stdout
    if "lrwx" not in listing and "Symbolic Link = " not in listing:
        pytest.skip("This 7-Zip stores the symlink as a regular file")
    links = []
    assert set(ai.list_tool_entries(tool, str(archive), links)) == {"data", ".DS_Store"}
    assert links == [(".DS_Store", "data", False)]
    output = tmp_path / "output"
    extract_with_tool(tool, str(archive), str(output))
    assert list(output.iterdir()) == [output / "data"]


def test_unrar_only_excludes_junk_at_extraction(tmp_path, monkeypatch):
    calls = []

    def run(tool, args, env):
        calls.append(args)
        names = "Game.exe\n.DS_Store\nwww/__MaCoSx/nested/anything\nwww/._keep\n"
        return subprocess.CompletedProcess(
            args, 0, names if args[0] == "lb" else "", ""
        )

    archive = str(tmp_path / "game.rar")
    output = str(tmp_path / "output")
    monkeypatch.setattr(ai, "_run_tool", run)
    extract_with_tool("unrar", archive, output)
    assert calls == [
        ["lb", "-p-", archive],
        ["lt", "-p-", archive],
        [
            "x",
            "-o+",
            "-p-",
            "-x.DS_Store",
            "-x*/.DS_Store",
            "-x.DS_Store/",
            "-x.DS_Store/*",
            "-x*/.DS_Store/*",
            "-x__MaCoSx",
            "-x*/__MaCoSx",
            "-x__MaCoSx/",
            "-x__MaCoSx/*",
            "-x*/__MaCoSx/*",
            archive,
            output + os.sep,
        ],
    ]


@pytest.mark.skipif(shutil.which("unrar") is None, reason="unrar is not installed")
def test_real_unrar_excludes_fixed_junk(tmp_path):
    archive = _make_tool_archive(tmp_path, "rar")
    output = tmp_path / "output"
    extract_with_tool(_tool("unrar"), str(archive), str(output))
    assert {path.name for path in output.iterdir()} == {"Game.exe", "www"}
    assert {path.name for path in (output / "www").iterdir()} == {
        "img.png",
        "._IMG.png",
        "._config",
    }


@pytest.mark.parametrize("tool_name", ["7z", "bsdtar"])
def test_tool_output_post_pass_keeps_only_unpaired_appledouble(
    tmp_path, monkeypatch, tool_name
):
    tool = _tool(tool_name)
    archive = _make_tool_archive(tmp_path, "7z")
    output = tmp_path / "output"
    monkeypatch.setattr(ai, "detect_archive_tool", lambda *args, **kwargs: (tool, ""))
    extract_archive(str(archive), str(output), library_folder=str(tmp_path))
    assert {path.name for path in (output / "www").iterdir()} == {"img.png", "._config"}


@pytest.fixture
def veto_share(tmp_path, monkeypatch):
    share = tmp_path / "share"
    share.mkdir()
    builtin_open = builtins.open
    os_open = os.open

    def check(path):
        if isinstance(path, (str, bytes, os.PathLike)):
            absolute = Path(os.path.abspath(os.fsdecode(path)))
            if absolute.is_relative_to(share) and (
                absolute.name.casefold() in ai._JUNK_NAMES
                or absolute.name.startswith("._")
            ):
                raise PermissionError(f"Share refuses to create {absolute.name}")

    def checked_open(file, mode="r", *args, **kwargs):
        if any(flag in mode for flag in "wax"):
            check(file)
        return builtin_open(file, mode, *args, **kwargs)

    def checked_os_open(path, flags, *args, **kwargs):
        if flags & os.O_CREAT:
            check(path)
        return os_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", checked_open)
    monkeypatch.setattr(os, "open", checked_os_open)
    return share


def test_veto_share_refuses_junk_creation_only_inside_share(tmp_path, veto_share):
    with pytest.raises(PermissionError, match="Share refuses"):
        open(veto_share / ".DS_Store", "w").close()
    nested = veto_share / "nested"
    nested.mkdir()
    with pytest.raises(PermissionError, match="Share refuses"):
        os.close(os.open(nested / "._data", os.O_CREAT | os.O_WRONLY))
    open(tmp_path / ".DS_Store", "w").close()
    os.close(os.open(nested / "data", os.O_CREAT | os.O_WRONLY))


def _wait_for_empty_trash(root):
    deadline = time.monotonic() + 5
    while list(root.glob(".wlib-trash-*")) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not list(root.glob(".wlib-trash-*"))


def test_install_and_remove_old_version_on_veto_share(
    tmp_path, veto_share, monkeypatch
):
    database.init_db()
    monkeypatch.setattr(ai, "is_network_filesystem", lambda _path: True)

    def install(version, **options):
        archive = tmp_path / f"game-{version}.zip"
        with ZipFile(archive, "w") as zip_file:
            for name in (
                "Game/Game.exe",
                "Game/.DS_Store",
                "Game/www/.DS_Store",
                "Game/www/img.png",
                "Game/www/._img.png",
                "__MACOSX/Game/unused",
            ):
                zip_file.writestr(name, version)
        result = install_archive(
            str(archive),
            library_folder=str(veto_share),
            pattern="{title}/{version}",
            title="Game",
            version=version,
            **options,
        )
        assert result["success"] is True
        output = veto_share / "Game" / version
        assert {
            p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file()
        } == {"Game.exe", "www/img.png", ".wlib-files.json"}
        return result

    first = install("1.0")
    second = install("2.0", game_id=first["game_id"], remove_old=True)
    assert second["removed_old"] is True
    assert not (veto_share / "Game" / "1.0").exists()
    _wait_for_empty_trash(veto_share)


@pytest.mark.parametrize("same_device", [False, True])
def test_move_to_veto_share_filters_only_when_copying(
    tmp_path, veto_share, monkeypatch, same_device
):
    database.init_db()
    library = tmp_path / "library"
    root = library / "Game"
    (root / "www").mkdir(parents=True)
    for name in ("Game.exe", ".DS_Store", "Thumbs.db", "www/img.png", "www/._img.png"):
        (root / name).write_bytes(b"data")
    game_id = database.add_game(title="Game", exe_path=str(root / "Game.exe"))
    monkeypatch.setattr(game_files, "_same_device", lambda *_: same_device)
    outcome = game_files.run_move_job(
        game_files.MoveJob(game_id, str(veto_share)),
        threading.Event(),
        lambda _: None,
        lambda _: None,
        game_files.MoveHooks(running=lambda _: False, busy=lambda _: None),
        game_files.FilesContext([str(library)], str(tmp_path / "downloads"), "{title}"),
    )
    assert outcome.status == "moved", outcome
    dest = veto_share / "Game"
    assert (dest / "Game.exe").is_file()
    assert (dest / "www" / "img.png").is_file()
    for name in (".DS_Store", "Thumbs.db", "www/._img.png"):
        assert (dest / name).exists() == same_device
    assert not root.exists()
    _wait_for_empty_trash(library)


@pytest.mark.parametrize("source_kind", ["zip", "folder", "tar"])
def test_mod_stages_and_enables_on_veto_share(
    tmp_path, veto_share, monkeypatch, source_kind
):
    root = veto_share / "Game"
    root.mkdir()
    if source_kind == "folder":
        source = tmp_path / "mod"
        entries = ("www/img/pic.png", "www/img/Thumbs.db", "www/img/._pic.png")
        for name in entries:
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"mod")
        staged = mod_staging.stage_folder(str(root), str(source))
    else:
        source = tmp_path / f"mod.{source_kind}"
        entries = (
            "game/script.rpy",
            "game/.DS_Store",
            "game/._script.rpy",
            "__MACOSX/game/._script.rpy",
        )
        if source_kind == "tar":
            with tarfile.open(source, "w") as tar:
                for name in entries:
                    _add_tar_file(tar, name)
            monkeypatch.setattr(ai, "is_network_filesystem", lambda _path: True)
        else:
            with ZipFile(source, "w") as zip_file:
                for name in entries:
                    zip_file.writestr(name, "mod")
        staged = mod_staging.stage_archive(str(root), str(source))
    assert mods.staged_files(mods.staging_dir(str(root), staged)) == [entries[0]]
    mods.add_staged_mod(
        str(root),
        1,
        staged,
        mod_root="",
        target="",
        name="Example",
        made_for="",
        source="",
        added_at="",
        enable=True,
    )
    assert (root / entries[0]).is_file()
    assert all(not (root / name).exists() for name in entries[1:])


def test_mod_preview_counts_only_game_files(tmp_path):
    root = tmp_path / "Game"
    folder = root / "game"
    folder.mkdir(parents=True)
    (folder / "script.rpy").write_bytes(b"original")
    (folder / ".DS_Store").write_bytes(b"existing junk")
    archive = tmp_path / "mod.zip"
    with ZipFile(archive, "w") as zip_file:
        for name in (
            "game/script.rpy",
            "game/add.rpy",
            "game/.DS_Store",
            "game/Thumbs.db",
            "game/._add.rpy",
            "__MACOSX/game/._script.rpy",
        ):
            zip_file.writestr(name, "mod")
    staged = mod_staging.stage_archive(str(root), str(archive))
    preview = mods.build_preview(str(root), staged, "", "", mods.read_state(str(root)))
    assert (preview.files, preview.new, preview.replaced) == (2, 1, 1)


@pytest.mark.parametrize(
    ("path", "existing", "drive", "expected", "probed"),
    [
        (r"Z:\Games", r"Z:\Games", 4, True, r"Z:\Games"),
        (r"Z:\Games\New", r"Z:\Games", 4, True, r"Z:\Games"),
        (r"\\?\Z:\Games", r"Z:\Games", 4, True, r"Z:\Games"),
        (r"D:\Games", r"D:\Games", 3, False, r"D:\Games"),
        (r"Z:\Games", "", 4, False, None),
        (r"Z:\Games", r"Z:\Games", 0, False, r"Z:\Games"),
        (r"Z:\Games", r"Z:\Games", None, False, r"Z:\Games"),
        (r"\\nas\games\Library", "", 0, True, None),
        (r"\\?\UNC\nas\games\Library", "", 0, True, None),
    ],
)
def test_windows_network_filesystem(
    monkeypatch, path, existing, drive, expected, probed
):
    calls = []

    def volume_path(folder, root, size):
        calls.append(folder)
        if drive is None:
            raise OSError("Windows volume query failed")
        if drive == 0:
            return 0
        root.value = folder[:3]
        return 1

    def drive_type(root):
        assert root == existing[:3]
        return drive

    monkeypatch.setattr(ai, "_is_windows", lambda: True)
    monkeypatch.setattr(os.path, "isdir", lambda folder: folder == existing)
    monkeypatch.setattr(
        ctypes,
        "WinDLL",
        lambda _: SimpleNamespace(
            GetVolumePathNameW=volume_path, GetDriveTypeW=drive_type
        ),
        raising=False,
    )
    assert ai.is_network_filesystem(path) is expected
    assert calls == ([probed] if probed else [])
    assert ai.filesystem_type(path) == ""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows link fallback")
def test_windows_copy_uses_target_when_the_share_rejects_symlinks(
    tmp_path, monkeypatch
):
    source = tmp_path / "source"
    source.mkdir()
    (source / "data").write_bytes(b"data")
    (source / "alias").touch()
    lstat = os.lstat

    def fake_lstat(path, *args, **kwargs):
        if os.fspath(path) == str(source / "alias"):
            return SimpleNamespace(st_mode=stat.S_IFLNK, st_file_attributes=0)
        return lstat(path, *args, **kwargs)

    def refuse_symlink(*args, **kwargs):
        raise PermissionError("Symbolic links are not permitted on the share")

    monkeypatch.setattr(os, "lstat", fake_lstat)
    monkeypatch.setattr(os, "readlink", lambda _: "data")
    monkeypatch.setattr(os, "symlink", refuse_symlink)
    output = tmp_path / "output"
    output.mkdir()
    assert copy_tree_parallel(str(source), str(output), 2) == 2
    assert (output / "alias").read_bytes() == b"data"

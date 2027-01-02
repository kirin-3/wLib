# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
import shutil
import stat
import subprocess
import sys
import threading
import time
import zipfile
import zlib
from pathlib import Path
from typing import cast

import pytest

from core.archive_install import (
    ArchiveInstallError,
    ArchiveSafetyError,
    apply_execute_bits,
    build_destination,
    can_remove_old_folder,
    check_archive_entry_safe,
    check_symlinks_inside_staging,
    cleanup_stale_staging,
    copy_infolder_saves,
    create_staging_dir,
    cleanup_staging_dir,
    detect_archive_tool,
    ensure_free_space,
    extract_with_tool,
    extract_zip,
    flatten_single_wrapper,
    infolder_save_relpaths,
    relocate_launch_targets,
)


def _join(*parts: str) -> str:
    return os.path.join(*parts)


def test_default_pattern():
    dest = build_destination(
        "/games", "{creator}/{title}/{version}", "Caribdis", "Eternum", "0.8", ""
    )
    assert dest == _join(os.path.abspath("/games"), "Caribdis", "Eternum", "0.8")


def test_missing_creator_omitted():
    dest = build_destination(
        "/games", "{creator}/{title}/{version}", "", "Eternum", "0.8", ""
    )
    assert dest == _join(os.path.abspath("/games"), "Eternum", "0.8")


def test_invalid_characters_sanitized():
    dest = build_destination("/games", "{title}", "", "Re:Birth?", "1", "")
    name = os.path.basename(dest)
    assert "?" not in name and ":" not in name
    assert name == "Re_Birth_"


def test_reserved_name_prefixed():
    dest = build_destination("/games", "{title}", "", "CON", "1", "")
    assert dest.endswith("_CON")


def test_trailing_dots_stripped():
    dest = build_destination("/games", "{title}", "", "Game...   ", "1", "")
    assert dest.endswith("Game")


def test_all_empty_pattern_falls_back():
    dest = build_destination("/games", "{creator}/{version}", "", "", "", "")
    assert dest == _join(os.path.abspath("/games"), "game")


def test_token_separators_stay_in_one_segment():
    base = os.path.abspath("/games")
    assert build_destination(
        "/games", "[{creator}] {title}", "One/Two", "Sample", "", ""
    ) == _join(base, "[One_Two] Sample")
    assert build_destination(
        "/games", "{creator}/{title}/{version}", "Band", r"AC\DC", "1.0", ""
    ) == _join(base, "Band", "AC_DC", "1.0")
    assert build_destination(
        "/games", "{creator}/{title}", "Caribdis", "Eternum", "", ""
    ) == _join(base, "Caribdis", "Eternum")
    assert build_destination(
        "/games",
        "[{creator}] {title}",
        "One/Two",
        "Sample",
        "",
        "",
        split_values=True,
    ) == _join(base, "[One", "Two] Sample")


def test_destination_forms_includes_legacy_only_when_different():
    from core.archive_install import destination_forms

    base = os.path.abspath("/games")
    assert destination_forms(
        "/games", "[{creator}] {title}", "Caribdis", "Eternum", "", ""
    ) == [_join(base, "[Caribdis] Eternum")]
    assert destination_forms(
        "/games", "[{creator}] {title}", "One/Two", "Sample", "", ""
    ) == [
        _join(base, "[One_Two] Sample"),
        _join(base, "[One", "Two] Sample"),
    ]


def test_suggest_library_folder_matches_new_and_legacy_split_forms(tmp_path):
    from core.archive_install import suggest_library_folder

    root = tmp_path / "data"
    pattern = "[{creator}] {title}/{version}"
    legacy_exe = root / "[One" / "Two] Sample" / "0.1" / "Game.exe"
    new_exe = root / "[One_Two] Sample" / "0.1" / "Game.exe"
    assert suggest_library_folder(
        str(legacy_exe), pattern, "One/Two", "Sample", "0.1", ""
    ) == str(root)
    assert suggest_library_folder(
        str(new_exe), pattern, "One/Two", "Sample", "0.1", ""
    ) == str(root)


def _which_stub(mapping):
    def _which(name):
        return mapping.get(name)

    return _which


def test_tool_detection_zip_needs_no_tool(monkeypatch):
    monkeypatch.setattr("shutil.which", _which_stub({}))
    tool, error = detect_archive_tool("game.zip")
    assert tool is None and error is None


def test_tool_detection_rar_with_only_unrar(monkeypatch):
    monkeypatch.setattr("shutil.which", _which_stub({"unrar": "/usr/bin/unrar"}))
    tool, error = detect_archive_tool("game.rar", platform="linux")
    assert tool == "/usr/bin/unrar" and error is None


def test_tool_detection_7z_with_only_bsdtar(monkeypatch):
    monkeypatch.setattr("shutil.which", _which_stub({"bsdtar": "/usr/bin/bsdtar"}))
    tool, error = detect_archive_tool("game.7z", platform="linux")
    assert tool == "/usr/bin/bsdtar" and error is None


def test_tool_detection_windows_program_files(monkeypatch, tmp_path):
    monkeypatch.setattr("shutil.which", _which_stub({}))
    seven_zip = tmp_path / "7-Zip" / "7z.exe"
    seven_zip.parent.mkdir(parents=True)
    seven_zip.write_bytes(b"x")
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path))
    tool, error = detect_archive_tool("game.7z", platform="win32")
    assert tool == str(seven_zip) and error is None


def test_tool_detection_nothing_available(monkeypatch, tmp_path):
    monkeypatch.setattr("shutil.which", _which_stub({}))
    monkeypatch.setattr("os.path.isfile", lambda _p: False)
    _tool, error = detect_archive_tool("game.7z", platform="linux")
    assert error and "7-Zip" in error or "bsdtar" in error


@pytest.mark.parametrize("extension", ["7z", "rar"])
@pytest.mark.parametrize(
    "flatpak,bundled,archive_visible,library_writable",
    [
        (True, True, True, True),
        (True, False, True, True),
        (False, True, True, True),
        (True, True, False, True),
        (True, True, True, False),
    ],
)
def test_tool_detection_bundled_and_host_fallback(
    monkeypatch,
    tmp_path,
    extension,
    flatpak,
    bundled,
    archive_visible,
    library_writable,
):
    import core.archive_install as ai

    _simulate_flatpak_archive(monkeypatch, enabled=flatpak)
    bundled_tool = tmp_path / "7zz"
    monkeypatch.setattr(ai, "BUNDLED_7ZZ", str(bundled_tool))
    if bundled:
        bundled_tool.touch()
    archive = tmp_path / f"game.{extension}"
    if archive_visible:
        archive.touch()
    library = tmp_path / "library"
    library.mkdir()
    monkeypatch.setattr(ai.os, "access", lambda path, mode: library_writable)
    searched = []

    def host_which(name):
        searched.append(name)
        return "/usr/bin/bsdtar" if name == "bsdtar" else None

    monkeypatch.setattr(ai, "host_which", host_which)
    tool, error = ai.detect_archive_tool(str(archive), library_folder=str(library))
    if flatpak and bundled and archive_visible and library_writable:
        assert tool == str(bundled_tool)
        assert searched == []
    else:
        assert tool == "/usr/bin/bsdtar"
        unrar = ["unrar"] if extension == "rar" else []
        assert searched == ["7zz", "7z", "7za", *unrar, "bsdtar"]
    assert error is None


def _make_zip(path, entries):
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)


def test_zip_extract_normal(tmp_path):
    archive = tmp_path / "game.zip"
    _make_zip(str(archive), {"Game.exe": b"x", "readme.txt": b"hi"})
    staging = tmp_path / "staging"
    count = extract_zip(str(archive), str(staging))
    assert count == 2
    assert (staging / "Game.exe").is_file()


def test_zip_extract_traversal_aborts(tmp_path):
    for evil in ("../evil.txt", "/abs.txt", "a/../../evil.txt"):
        archive = tmp_path / "evil.zip"
        _make_zip(str(archive), {evil: b"x", "ok.txt": b"y"})
        staging = tmp_path / f"staging-{abs(hash(evil)) % 100000}"
        staging.mkdir()
        with pytest.raises(ArchiveSafetyError):
            extract_zip(str(archive), str(staging))
        assert not list(staging.iterdir())
        # Nothing written outside staging.
        assert not (tmp_path / "evil.txt").exists()


def test_zip_extract_restores_mode(tmp_path):
    archive = tmp_path / "mode.zip"
    info = zipfile.ZipInfo("run.sh")
    info.external_attr = 0o755 << 16
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(info, "#!/bin/sh\n")
    staging = tmp_path / "staging-mode"
    extract_zip(str(archive), str(staging))
    if os.name != "nt":
        assert os.stat(staging / "run.sh").st_mode & 0o111


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
@pytest.mark.parametrize(
    ("archive_mode", "expected"),
    [
        (0o4333, 0o733),
        (0o4755, 0o755),
        (0o2644, 0o644),
        (0o1777, 0o777),
        (0o444, 0o444),
    ],
)
def test_zip_extract_drops_special_bits_and_keeps_owner_read(
    tmp_path, archive_mode, expected
):
    archive = tmp_path / "odd-mode.zip"
    info = zipfile.ZipInfo("data.bin")
    info.external_attr = archive_mode << 16
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(info, "x")
    staging = tmp_path / "staging-odd-mode"
    extract_zip(str(archive), str(staging))
    assert stat.S_IMODE(os.stat(staging / "data.bin").st_mode) == expected


def test_zip_extract_ignores_mode_on_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    archive = tmp_path / "ro.zip"
    info = zipfile.ZipInfo("data.txt")
    info.external_attr = 0o444 << 16
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(info, "x")
    staging = tmp_path / "staging-ro"
    extract_zip(str(archive), str(staging))
    assert os.access(staging / "data.txt", os.W_OK)


def test_zip_symlink_entry_written_as_file(tmp_path):
    archive = tmp_path / "link.zip"
    info = zipfile.ZipInfo("link")
    info.external_attr = (0o120777) << 16
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(info, "/etc/passwd")
    staging = tmp_path / "staging-zlink"
    extract_zip(str(archive), str(staging))
    assert not os.path.islink(staging / "link")
    assert (staging / "link").read_text() == "/etc/passwd"


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_staging_dir_is_world_readable(tmp_path):
    staging = create_staging_dir(str(tmp_path))
    assert os.stat(staging).st_mode & 0o777 == 0o755


@pytest.mark.skipif(os.name == "nt", reason="symlinks need Linux")
def test_symlink_escape_rejected(tmp_path):
    staging = tmp_path / "staging-link"
    staging.mkdir()
    (staging / "evil-link").symlink_to("/etc/passwd")
    with pytest.raises(ArchiveSafetyError):
        check_symlinks_inside_staging(str(staging))


def test_external_tool_traversal_rejected_before_run(monkeypatch, tmp_path):
    import core.archive_install as ai

    monkeypatch.setattr(
        ai,
        "list_tool_entries",
        lambda _t, _a, _links=None, password="", listing=None: [
            "ok.txt",
            "../../evil.txt",
        ],
    )
    called = []

    def _fail(cmd, **kwargs):
        called.append(cmd)
        raise AssertionError("subprocess must not run")

    monkeypatch.setattr(ai.subprocess, "run", _fail)
    staging = tmp_path / "staging-ext"
    with pytest.raises(ArchiveSafetyError):
        extract_with_tool("/usr/bin/7z", "game.7z", str(staging))
    assert called == []


def test_external_tool_nonzero_exit_fails(monkeypatch, tmp_path):
    import core.archive_install as ai

    monkeypatch.setattr(
        ai,
        "list_tool_entries",
        lambda _t, _a, _links=None, password="", listing=None: ["ok.txt"],
    )

    class _Result:
        returncode = 1
        stdout = ""
        stderr = "boom"

    monkeypatch.setattr(ai.subprocess, "run", lambda *a, **k: _Result())
    with pytest.raises(Exception, match="boom"):
        extract_with_tool("/usr/bin/7z", "game.7z", str(tmp_path / "s"))


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux only")
def test_execute_bits_for_sh_and_elf(tmp_path):
    sh = tmp_path / "Game.sh"
    sh.write_text("#!/bin/sh\n")
    sh.chmod(0o644)
    elf = tmp_path / "game.bin"
    elf.write_bytes(b"\x7fELF" + b"\x00" * 100)
    elf.chmod(0o644)
    txt = tmp_path / "notes.txt"
    txt.write_text("hi")
    txt.chmod(0o644)
    changed = apply_execute_bits(str(tmp_path))
    assert os.access(sh, os.X_OK)
    assert os.access(elf, os.X_OK)
    assert not os.access(txt, os.X_OK)
    assert changed >= 2


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux only")
def test_permission_pass_gives_read_only_files_owner_write(tmp_path):
    import stat

    save = tmp_path / "save.rpgsave"
    save.write_text("{}")
    save.chmod(0o444)
    launcher = tmp_path / "Game.sh"
    launcher.write_text("#!/bin/sh\n")
    launcher.chmod(0o444)
    changed = apply_execute_bits(str(tmp_path))
    assert stat.S_IMODE(save.stat().st_mode) == 0o644
    assert stat.S_IMODE(launcher.stat().st_mode) == 0o755
    # Only files made executable are counted.
    assert changed == 1


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux only")
def test_install_zip_gives_read_only_members_owner_write(tmp_path):
    import stat

    archive = tmp_path / "g.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        info = zipfile.ZipInfo("Game/www/save/config.rpgsave")
        info.external_attr = (stat.S_IFREG | 0o444) << 16
        zf.writestr(info, "{}")
    out = tmp_path / "out"
    _ = extract_zip(str(archive), str(out), exec_bits=True)
    target = out / "Game/www/save/config.rpgsave"
    assert stat.S_IMODE(target.stat().st_mode) == 0o644


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux only")
def test_permission_pass_repairs_special_bits_and_unreadable_files(tmp_path):
    script = tmp_path / "Game.sh"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o4333)
    data = tmp_path / "data.pck"
    data.write_text("x")
    data.chmod(0o4232)
    assert apply_execute_bits(str(tmp_path)) == 0
    script_mode = stat.S_IMODE(os.stat(script).st_mode)
    data_mode = stat.S_IMODE(os.stat(data).st_mode)
    assert not script_mode & stat.S_ISUID
    assert not data_mode & stat.S_ISUID
    assert os.access(script, os.R_OK | os.X_OK)
    assert os.access(data, os.R_OK)
    assert not os.access(data, os.X_OK)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux only")
def test_permission_pass_finds_unreadable_elf_without_extension(tmp_path):
    binary = tmp_path / "Game"
    binary.write_bytes(b"\x7fELF" + b"\0" * 12)
    binary.chmod(0o200)
    assert apply_execute_bits(str(tmp_path)) == 1
    assert stat.S_IMODE(os.stat(binary).st_mode) == 0o700


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux only")
def test_permission_pass_keeps_group_write(tmp_path):
    shared = tmp_path / "shared.txt"
    shared.write_text("x")
    shared.chmod(0o664)
    apply_execute_bits(str(tmp_path))
    assert stat.S_IMODE(os.stat(shared).st_mode) == 0o664


def test_flatten_wrapper_vs_multi(tmp_path):
    single = tmp_path / "single"
    single.mkdir()
    wrapper = single / "Game-1.0-pc"
    wrapper.mkdir()
    (wrapper / "Game.exe").write_text("x")
    assert flatten_single_wrapper(str(single)) is True
    assert (single / "Game.exe").is_file()

    multi = tmp_path / "multi"
    multi.mkdir()
    (multi / "a.txt").write_text("a")
    (multi / "b").mkdir()
    assert flatten_single_wrapper(str(multi)) is False


def test_staging_cleanup_and_stale(tmp_path):
    staging = create_staging_dir(str(tmp_path))
    assert os.path.isdir(staging)
    cleanup_staging_dir(staging)
    assert not os.path.exists(staging)
    stale = tmp_path / ".wlib-staging-old"
    stale.mkdir()
    assert cleanup_stale_staging(str(tmp_path)) >= 1
    assert not stale.exists()


def test_free_space_check(monkeypatch, tmp_path):
    class _Usage:
        total = 100
        used = 90
        free = 5

    monkeypatch.setattr("shutil.disk_usage", lambda _p: _Usage())
    with pytest.raises(Exception, match="free space"):
        ensure_free_space(str(tmp_path), 1000)


def test_infolder_saves_carry_over_and_overwrite(tmp_path):
    old = tmp_path / "old"
    new = tmp_path / "new"
    renpy_saves = old / "game" / "saves"
    renpy_saves.mkdir(parents=True)
    (renpy_saves / "1-1-LT1.save").write_text("old-save")
    rpgm_saves = old / "www" / "save"
    rpgm_saves.mkdir(parents=True)
    (rpgm_saves / "file1.rpgsave").write_text("old-rpgm")
    (old / "notes.dat").write_text("data-should-not-copy")
    (new / "game" / "saves").mkdir(parents=True)
    (new / "game" / "saves" / "1-1-LT1.save").write_text("shipped")
    copied = copy_infolder_saves(str(old), str(new))
    assert (new / "game" / "saves" / "1-1-LT1.save").read_text() == "old-save"
    assert (new / "www" / "save" / "file1.rpgsave").read_text() == "old-rpgm"
    assert not (new / "notes.dat").exists()
    assert any("game" in p and "saves" in p for p in copied)
    # .dat loose files are excluded from the helper.
    assert "notes.dat" not in infolder_save_relpaths(str(old))


def test_infolder_saves_found_when_install_path_has_brackets(tmp_path):
    root = tmp_path / "Game [v1.0]"
    root.mkdir()
    (root / "slot1.sav").write_text("save")
    assert infolder_save_relpaths(str(root)) == ["slot1.sav"]


def test_can_remove_old_folder_guards(tmp_path):
    lib = tmp_path / "lib"
    lib.mkdir()
    new_dest = lib / "Game" / "2.0"
    new_dest.mkdir(parents=True)
    old = lib / "Game" / "1.0"
    old.mkdir(parents=True)
    (old / "Game.exe").write_text("x")
    other_exe = lib / "Other" / "Other.exe"
    other_exe.parent.mkdir(parents=True)
    other_exe.write_text("x")

    allowed = can_remove_old_folder(
        str(old),
        str(new_dest),
        [str(lib)],
        str(tmp_path / "Downloads"),
        [str(other_exe)],
        str(old / "Game.exe"),
    )
    assert allowed == {"removable": True, "reason": ""}

    assert can_remove_old_folder("/", str(new_dest))["removable"] is False
    assert (
        can_remove_old_folder(
            str(
                tmp_path.home()
                if hasattr(tmp_path, "home")
                else os.path.expanduser("~")
            ),
            str(new_dest),
        )["removable"]
        is False
    )
    assert (
        can_remove_old_folder(str(lib), str(new_dest), [str(lib)])["removable"] is False
    )
    downloads = tmp_path / "Downloads"
    downloads.mkdir(exist_ok=True)
    assert (
        can_remove_old_folder(
            str(downloads), str(new_dest), [str(lib)], str(downloads)
        )["removable"]
        is False
    )
    assert (
        can_remove_old_folder(str(lib / "Game"), str(new_dest), [str(lib)])["removable"]
        is False
    )
    shared = tmp_path / "shared"
    shared.mkdir(exist_ok=True)
    (shared / "Game.exe").write_text("x")
    (shared / "Other.exe").write_text("x")
    assert (
        can_remove_old_folder(
            str(shared),
            str(new_dest),
            [str(lib)],
            "",
            [str(shared / "Other.exe")],
            str(shared / "Game.exe"),
        )["removable"]
        is False
    )
    assert (
        can_remove_old_folder(
            str(old), str(new_dest), [str(lib)], "", [], str(old / "Missing.exe")
        )["removable"]
        is False
    )


def test_archive_stem_strips_a_multipart_suffix():
    from core.archive_install import archive_stem
    from core.game_scan import guess_title_and_version

    assert archive_stem("/downloads/Eternum-0.8.part1.rar") == "Eternum-0.8"
    assert archive_stem("Eternum-0.8.PART12.RAR") == "Eternum-0.8"
    assert archive_stem("Eternum-0.8-pc.zip") == "Eternum-0.8-pc"
    assert guess_title_and_version(archive_stem("Eternum-0.8.part1.rar")) == (
        "Eternum",
        "0.8",
    )


def test_can_remove_old_folder_refuses_a_mounted_drive_root(tmp_path, monkeypatch):
    import core.archive_install as ai

    drive = tmp_path / "drive"
    drive.mkdir()
    old_exe = drive / "Game.exe"
    old_exe.write_text("x")
    # A mounted filesystem's root (an external drive, a tmpfs) is a filesystem
    # root for that drive even though it is not the OS root.
    monkeypatch.setattr(
        ai.os.path, "ismount", lambda value: os.path.abspath(value) == str(drive)
    )

    result = can_remove_old_folder(
        str(drive),
        str(tmp_path / "lib" / "Game" / "2.0"),
        [str(tmp_path / "lib")],
        "",
        [],
        str(old_exe),
    )

    assert result["removable"] is False
    assert "mount" in str(result["reason"]).lower()


def test_relocate_launch_targets(tmp_path):
    old = tmp_path / "old"
    new = tmp_path / "new"
    (old / "sub").mkdir(parents=True)
    (new / "sub").mkdir(parents=True)
    (old / "sub" / "Config.exe").write_text("x")
    (new / "sub" / "Config.exe").write_text("x")
    targets = [
        {"label": "Config", "exe_path": str(old / "sub" / "Config.exe")},
        {"label": "Missing", "exe_path": str(old / "sub" / "Gone.exe")},
        {"label": "Outside", "exe_path": "/usr/bin/other"},
    ]
    updated, unmoved = relocate_launch_targets(str(old), str(new), targets)
    assert updated[0]["exe_path"] == str(new / "sub" / "Config.exe")
    assert updated[1]["exe_path"] == str(old / "sub" / "Gone.exe")
    assert updated[2]["exe_path"] == "/usr/bin/other"
    assert [t["label"] for t in unmoved] == ["Missing"]


def _isolated_db(tmp_path, monkeypatch):
    import core.database as database

    db_file = tmp_path / "archive-install-test.db"
    monkeypatch.setattr(database, "DB_PATH", str(db_file))
    database.init_db()
    return database


def _write_game_zip(path, files):
    import zipfile as _zf

    with _zf.ZipFile(str(path), "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)


def test_install_new_game(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    installed_at = "2026-11-29T16:30:00+03:00"
    monkeypatch.setattr(db, "local_now_iso", lambda: installed_at)
    lib = tmp_path / "lib"
    lib.mkdir()
    archive = tmp_path / "Eternum-0.8-pc.zip"
    _write_game_zip(archive, {"Eternum.exe": b"x"})
    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="Eternum",
        version="0.8",
    )
    assert result["success"] is True
    assert os.path.isfile(str(result["exe_path"]))
    games = db.get_all_games()
    assert len(games) == 1 and games[0]["version"] == "0.8"
    assert games[0]["last_installed_at"] == installed_at


def test_install_prefers_title_executable_over_alphabetically_earlier_tool(
    tmp_path, monkeypatch
):
    # The destination folder is named by version, so the title has to come from
    # the install request; otherwise "Config.exe" wins over "Eternum.exe".
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    lib = tmp_path / "lib"
    archive = tmp_path / "Eternum-0.8-pc.zip"
    _write_game_zip(archive, {"Config.exe": b"config", "Eternum.exe": b"game"})
    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="Eternum",
        version="0.8",
    )
    expected = str(lib / "Eternum" / "0.8" / "Eternum.exe")
    assert result["exe_path"] == expected
    assert db.get_all_games()[0]["exe_path"] == expected


def test_install_update_removes_old_and_keeps_when_unticked(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    lib = tmp_path / "lib"
    old_dir = lib / "Game" / "1.0"
    old_dir.mkdir(parents=True)
    old_exe = old_dir / "Game.exe"
    old_exe.write_text("old")
    game_id = db.add_game("Game", str(old_exe), version="1.0")
    assert game_id is not None

    db.update_game(
        game_id,
        {"skipped_version": "2.0", "last_installed_at": "2026-01-01T10:00:00+03:00"},
    )
    installed_at = "2026-11-29T16:30:00+03:00"
    monkeypatch.setattr(db, "local_now_iso", lambda: installed_at)

    archive = tmp_path / "Game-2.0.zip"
    _write_game_zip(archive, {"Game.exe": b"new"})
    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="Game",
        version="2.0",
        game_id=int(game_id),
        remove_old=True,
    )
    assert result["success"] is True
    assert not old_dir.exists()
    assert db.get_all_games()[0]["version"] == "2.0"
    assert db.get_all_games()[0]["skipped_version"] == ""
    assert db.get_all_games()[0]["last_installed_at"] == installed_at

    # Keep-old path.
    old_dir2 = lib / "Game" / "2.0"
    archive2 = tmp_path / "Game-3.0.zip"
    _write_game_zip(archive2, {"Game.exe": b"newer"})
    result2 = install_archive(
        str(archive2),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="Game",
        version="3.0",
        game_id=int(game_id),
        remove_old=False,
    )
    assert result2["success"] is True
    assert old_dir2.exists()


def test_install_update_expands_tilde_in_stored_game_paths(tmp_path, monkeypatch):
    # Games added with a typed "~/..." path are launched through expanduser, so
    # the stored value must be resolved the same way when updating; otherwise
    # the old folder is not recognised, saves are not carried, and the guard
    # claims the executable is missing.
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    old_dir = home / "games" / "Game" / "1.0"
    (old_dir / "saves").mkdir(parents=True)
    (old_dir / "Game.exe").write_text("old")
    (old_dir / "saves" / "slot1.sav").write_text("keep")
    (old_dir / "MySaves").mkdir()
    (old_dir / "MySaves" / "a.save").write_text("override")
    game_id = db.add_game("Game", "~/games/Game/1.0/Game.exe", version="1.0")
    assert game_id is not None
    _ = db.update_game(int(game_id), {"save_path_override": "~/games/Game/1.0/MySaves"})

    lib = tmp_path / "lib"
    archive = tmp_path / "Game-2.0.zip"
    _write_game_zip(archive, {"Game.exe": b"new"})
    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="Game",
        version="2.0",
        game_id=int(game_id),
        remove_old=True,
    )

    assert result["success"] is True
    assert result["removed_old"] is True
    assert result["kept_old_folder_reason"] == ""
    assert not old_dir.exists()
    assert (lib / "Game" / "2.0" / "saves" / "slot1.sav").read_text() == "keep"
    assert (lib / "Game" / "2.0" / "MySaves" / "a.save").read_text() == "override"
    assert db.get_all_games()[0]["save_path_override"] == str(
        lib / "Game" / "2.0" / "MySaves"
    )


def test_install_same_folder_pattern_replaces_safely(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    lib = tmp_path / "lib"
    dest = lib / "Game"
    dest.mkdir(parents=True)
    old_exe = dest / "Game.exe"
    old_exe.write_text("old")
    (dest / "game" / "saves").mkdir(parents=True)
    (dest / "game" / "saves" / "1.save").write_text("keep")
    game_id = db.add_game("Game", str(old_exe), version="1.0")
    assert game_id is not None
    archive = tmp_path / "Game-2.0.zip"
    _write_game_zip(archive, {"Game.exe": b"new"})
    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}",
        title="Game",
        version="2.0",
        game_id=int(game_id),
    )
    assert result["success"] is True
    assert (dest / "Game.exe").read_bytes() == b"new"
    assert (dest / "game" / "saves" / "1.save").read_text() == "keep"
    # The renamed previous contents are removed, not left as .wlib-old-*.
    assert result["removed_old"] is True
    assert result["kept_old_folder_reason"] == ""
    # Windows moves the old folder to the trash and deletes it in the background.
    deadline = time.monotonic() + 5
    while len(list(lib.iterdir())) > 1 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert [p.name for p in lib.iterdir()] == ["Game"]


def test_install_same_folder_pattern_when_old_folder_is_gone(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    lib = tmp_path / "lib"
    lib.mkdir()
    dest = lib / "Game"
    # The library still points at a folder the user deleted or moved away.
    game_id = db.add_game("Game", str(dest / "Game.exe"), version="1.0")
    assert game_id is not None
    archive = tmp_path / "Game-2.0.zip"
    _write_game_zip(archive, {"Game.exe": b"new"})
    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}",
        title="Game",
        version="2.0",
        game_id=int(game_id),
    )
    assert result["success"] is True, result
    assert (dest / "Game.exe").read_bytes() == b"new"
    assert [p.name for p in lib.iterdir()] == ["Game"]
    game = db.get_game(int(game_id))
    assert game and os.path.normpath(game["exe_path"]) == str(dest / "Game.exe")


def test_install_same_folder_pattern_keeps_backup_when_unticked(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    lib = tmp_path / "lib"
    dest = lib / "Game"
    dest.mkdir(parents=True)
    old_exe = dest / "Game.exe"
    old_exe.write_text("old")
    game_id = db.add_game("Game", str(old_exe), version="1.0")
    assert game_id is not None
    archive = tmp_path / "Game-2.0.zip"
    _write_game_zip(archive, {"Game.exe": b"new"})
    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}",
        title="Game",
        version="2.0",
        game_id=int(game_id),
        remove_old=False,
    )
    backups = [p for p in lib.iterdir() if ".wlib-old-" in p.name]
    assert result["removed_old"] is False
    assert len(backups) == 1
    assert (backups[0] / "Game.exe").read_text() == "old"
    assert str(backups[0]) in str(result["kept_old_folder_reason"])


def test_new_install_without_launcher_still_adds_game_and_deletes_archive(
    tmp_path, monkeypatch
):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    lib = tmp_path / "lib"
    lib.mkdir()
    archive = tmp_path / "Game-1.0.zip"
    _write_game_zip(archive, {"a/readme.txt": b"x", "b/data.bin": b"x"})

    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}",
        title="Game",
        version="1.0",
        creator="Some Dev",
        delete_archive=True,
    )

    assert result["needs_executable"] is True
    assert result["exe_path"] == ""
    games = db.get_all_games()
    assert len(games) == 1
    assert games[0]["developer"] == "Some Dev"
    assert games[0]["version"] == "1.0"
    assert (lib / "Game" / "a" / "readme.txt").exists()
    assert not archive.exists()


def test_new_install_finds_launcher_nested_several_folders_deep(tmp_path, monkeypatch):
    _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    lib = tmp_path / "lib"
    lib.mkdir()
    archive = tmp_path / "Game-1.0.zip"
    _write_game_zip(archive, {"readme.txt": b"x", "Game/Game 1.0/win/Game.exe": b"exe"})

    result = install_archive(
        str(archive), library_folder=str(lib), pattern="{title}", title="Game"
    )

    assert result["needs_executable"] is False
    assert str(result["exe_path"]).endswith(
        os.path.join("Game", "Game 1.0", "win", "Game.exe")
    )


def test_install_into_wishlisted_game_sets_executable(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    game_id = db.add_game("Game", "", developer="Dev", version="0.9")
    assert game_id is not None
    lib = tmp_path / "lib"
    lib.mkdir()
    archive = tmp_path / "Game-1.0.zip"
    _write_game_zip(archive, {"Game.exe": b"exe"})

    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}",
        title="Game",
        version="1.0",
        game_id=game_id,
        delete_archive=True,
    )

    assert result["game_id"] == game_id
    assert result["needs_executable"] is False
    games = db.get_all_games()
    assert len(games) == 1
    assert str(games[0]["exe_path"]).endswith("Game.exe")
    assert games[0]["version"] == "1.0"
    assert not archive.exists()


def test_install_into_wishlisted_game_without_launcher_keeps_folder(
    tmp_path, monkeypatch
):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    game_id = db.add_game("Game", "")
    assert game_id is not None
    lib = tmp_path / "lib"
    lib.mkdir()
    archive = tmp_path / "Game-1.0.zip"
    _write_game_zip(archive, {"a/readme.txt": b"x", "b/data.bin": b"x"})

    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}",
        title="Game",
        version="1.0",
        game_id=game_id,
        delete_archive=True,
    )

    assert result["game_id"] == game_id
    assert result["needs_executable"] is True
    assert (lib / "Game" / "a" / "readme.txt").exists()
    assert not archive.exists()
    assert len(db.get_all_games()) == 1
    assert db.get_game_ownership(game_id) == "wishlist"
    launcher = lib / "Game" / "Game.exe"
    launcher.write_bytes(b"")
    db.update_game(game_id, {"exe_path": str(launcher)})
    assert db.get_game_ownership(game_id) == "owned"


def test_install_same_folder_no_launcher_restores_previous_install(
    tmp_path, monkeypatch
):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    lib = tmp_path / "lib"
    dest = lib / "Game"
    dest.mkdir(parents=True)
    (dest / "Game.exe").write_text("old")
    (dest / "user-notes.txt").write_text("mine")
    game_id = db.add_game("Game", str(dest / "Game.exe"), version="1.0")
    assert game_id is not None
    installed_at = "2026-01-01T10:00:00+03:00"
    db.update_game(game_id, {"last_installed_at": installed_at})
    archive = tmp_path / "Game-2.0.zip"
    _write_game_zip(archive, {"readme.txt": b"no launcher", "data/x.bin": b"x"})

    with pytest.raises(ArchiveInstallError, match="No launchable file"):
        install_archive(
            str(archive),
            library_folder=str(lib),
            pattern="{title}",
            title="Game",
            version="2.0",
            game_id=int(game_id),
        )

    # An archive with no launch file is refused before anything changes.
    assert (dest / "Game.exe").read_text() == "old"
    assert (dest / "user-notes.txt").read_text() == "mine"
    assert db.get_all_games()[0]["exe_path"] == str(dest / "Game.exe")
    assert db.get_all_games()[0]["last_installed_at"] == installed_at
    assert sorted(path.name for path in lib.iterdir()) == ["Game"]


def test_install_same_folder_db_failure_restores_previous_install(
    tmp_path, monkeypatch
):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    lib = tmp_path / "lib"
    dest = lib / "Game"
    dest.mkdir(parents=True)
    (dest / "Game.exe").write_text("old")
    game_id = db.add_game("Game", str(dest / "Game.exe"), version="1.0")
    assert game_id is not None
    archive = tmp_path / "Game-2.0.zip"
    _write_game_zip(archive, {"Game.exe": b"new"})

    def failing_update(*_args, **_kwargs):
        raise OSError("database is locked")

    monkeypatch.setattr("core.database.update_game", failing_update)
    with pytest.raises(ArchiveInstallError, match="database is locked"):
        install_archive(
            str(archive),
            library_folder=str(lib),
            pattern="{title}",
            title="Game",
            version="2.0",
            game_id=int(game_id),
        )

    assert (dest / "Game.exe").read_text() == "old"
    assert db.get_all_games()[0]["exe_path"] == str(dest / "Game.exe")
    kept = [path for path in lib.iterdir() if ".wlib-new-" in path.name]
    assert len(kept) == 1
    assert (kept[0] / "Game.exe").read_text() == "new"


def test_install_save_copy_failure_leaves_db_untouched(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    import core.archive_install as ai

    lib = tmp_path / "lib"
    old_dir = lib / "Game" / "1.0"
    old_dir.mkdir(parents=True)
    old_exe = old_dir / "Game.exe"
    old_exe.write_text("old")
    game_id = db.add_game("Game", str(old_exe), version="1.0")
    assert game_id is not None
    archive = tmp_path / "Game-2.0.zip"
    _write_game_zip(archive, {"Game.exe": b"new"})

    def _boom(_old, _new, **_kwargs):
        raise ai.ArchiveInstallError("save copy boom")

    monkeypatch.setattr(ai, "copy_infolder_saves", _boom)
    with pytest.raises(ai.ArchiveInstallError):
        ai.install_archive(
            str(archive),
            library_folder=str(lib),
            pattern="{title}/{version}",
            title="Game",
            version="2.0",
            game_id=int(game_id),
        )
    assert old_exe.read_text() == "old"
    assert db.get_all_games()[0]["version"] == "1.0"
    assert not (lib / "Game" / "2.0").exists()


def test_install_rmtree_failure_reports_but_update_stands(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    import core.archive_install as ai

    lib = tmp_path / "lib"
    old_dir = lib / "Game" / "1.0"
    old_dir.mkdir(parents=True)
    old_exe = old_dir / "Game.exe"
    old_exe.write_text("old")
    game_id = db.add_game("Game", str(old_exe), version="1.0")
    assert game_id is not None
    archive = tmp_path / "Game-2.0.zip"
    _write_game_zip(archive, {"Game.exe": b"new"})
    monkeypatch.setattr(ai, "remove_tree_collect", lambda _p: ["busy"])
    # Windows would first try the trash, then delete in the background.
    monkeypatch.setattr(ai, "defer_remove_tree", lambda _p, _t: False)
    result = ai.install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="Game",
        version="2.0",
        game_id=int(game_id),
        remove_old=True,
    )
    assert result["success"] is True
    assert db.get_all_games()[0]["version"] == "2.0"
    assert result["kept_old_folder_reason"]


def test_find_download_offers_match_and_filters(tmp_path, monkeypatch):
    import time as _time

    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import dismiss_download_offer, find_download_offers

    downloads = tmp_path / "dl"
    downloads.mkdir()
    db.update_setting("downloads_folder", str(downloads))
    db.update_setting("download_detection_enabled", "true")
    game_id = db.add_game("Eternum", "/games/Eternum/0.7/Eternum.exe", version="0.7")
    assert game_id is not None
    db.update_game(int(game_id), {"latest_version": "0.8"})
    # A game with no pending update never produces offers.
    quiet_id = db.add_game("Quiet Game", "/games/Quiet/1.0/Game.exe", version="1.0")
    assert quiet_id is not None
    newer_id = db.add_game("Newer Game", "/games/Newer/1.3.0/Game.exe", version="1.3.0")
    assert newer_id is not None
    db.update_game(int(newer_id), {"latest_version": "1.2.1"})

    def _touch(name, age=60):
        p = downloads / name
        p.write_bytes(b"x" * 16)
        old = _time.time() - age
        os.utime(p, (old, old))
        return p

    match = _touch("Eternum-0.8-pc.zip")
    _touch("Eternum-0.8-pc.zip.crdownload")
    fresh = downloads / "Eternum-0.8-fresh.zip"
    fresh.write_bytes(b"y" * 16)
    _touch("Unrelated-9.9.zip")
    _touch("Game-1.0.part2.rar")
    _touch("Quiet-Game-2.0.zip")
    _touch("Newer-Game-1.2.1.zip")
    offers = find_download_offers()
    assert [o["archive_path"] for o in offers] == [str(match)]

    # Same version as installed is dropped.
    same = _touch("Eternum-0.7-pc.zip")
    offers = find_download_offers()
    assert str(match) in [o["archive_path"] for o in offers]
    assert str(same) not in [o["archive_path"] for o in offers]

    # Dismissed file is hidden; replacing it re-offers.
    dismiss_download_offer(offers[0]["key"])
    assert str(match) not in [o["archive_path"] for o in find_download_offers()]
    match.write_bytes(b"z" * 32)
    old = _time.time() - 60
    os.utime(match, (old, old))
    assert str(match) in [o["archive_path"] for o in find_download_offers()]

    # Missing folder → empty list.
    db.update_setting("downloads_folder", str(tmp_path / "nope"))
    assert find_download_offers() == []


def test_download_offers_skip_owned_archive_until_released(tmp_path, monkeypatch):
    from core.archive_install import match_download_offers, read_download_folder

    db = _isolated_db(tmp_path, monkeypatch)
    db.update_setting("downloads_folder", str(tmp_path))
    game_id = db.add_game("Eternum", "/games/Eternum.exe", version="0.7")
    assert game_id is not None
    db.update_game(int(game_id), {"latest_version": "0.8"})
    archive = tmp_path / "Eternum-0.8-pc.zip"
    archive.write_bytes(b"archive")
    reading = read_download_folder(now=archive.stat().st_mtime + 60)

    for mute, resume in [
        ({"play_status": "Archived"}, {"play_status": "Playing"}),
        ({"update_checks_off": True}, {"update_checks_off": False}),
    ]:
        db.update_game(game_id, mute)
        assert match_download_offers(reading) == []
        db.update_game(game_id, resume)
        assert len(match_download_offers(reading)) == 1
    assert match_download_offers(reading, {str(archive)}) == []
    assert [offer["archive_path"] for offer in match_download_offers(reading)] == [
        str(archive)
    ]


def test_download_offers_skip_placeholder_of_running_download(tmp_path, monkeypatch):
    from core.archive_install import match_download_offers, read_download_folder

    db = _isolated_db(tmp_path, monkeypatch)
    db.update_setting("downloads_folder", str(tmp_path))
    game_id = db.add_game("Eternum", "/games/Eternum.exe", version="0.7")
    assert game_id is not None
    db.update_game(int(game_id), {"latest_version": "0.8"})
    # Firefox keeps an empty file under the final name next to the `.part` file.
    placeholder = tmp_path / "Eternum-0.8-pc.zip"
    placeholder.write_bytes(b"")
    partial = tmp_path / "Eternum-0.8-pc.zip.part"
    partial.write_bytes(b"x" * 16)
    reading = read_download_folder(now=placeholder.stat().st_mtime + 60)
    assert match_download_offers(reading) == []

    # Firefox writes the finished file under the final name and drops `.part`.
    partial.unlink()
    placeholder.write_bytes(b"x" * 16)
    reading = read_download_folder(now=placeholder.stat().st_mtime + 60)
    assert [offer["archive_path"] for offer in match_download_offers(reading)] == [
        str(placeholder)
    ]


def test_find_download_offers_skips_skipped_update_and_wishlisted_game(
    tmp_path, monkeypatch
):
    import time as _time

    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import find_download_offers

    downloads = tmp_path / "dl"
    downloads.mkdir()
    db.update_setting("downloads_folder", str(downloads))

    skipped_id = db.add_game("Eternum", "/games/Eternum/0.7/Eternum.exe", version="0.7")
    assert skipped_id is not None
    db.update_game(
        int(skipped_id), {"latest_version": "0.8", "skipped_version": "v0.8"}
    )
    wishlist_id = db.add_game("Wanted", "", version="")
    assert wishlist_id is not None
    db.update_game(int(wishlist_id), {"latest_version": "1.0"})

    old = _time.time() - 60
    for name in ("Eternum-0.8-pc.zip", "Wanted-1.0.zip"):
        file = downloads / name
        file.write_bytes(b"x" * 16)
        os.utime(file, (old, old))

    # Neither game has an available update, so no archive is offered for them.
    assert find_download_offers() == []

    # The same archive is offered once the skip is cleared.
    db.update_game(int(skipped_id), {"skipped_version": ""})
    offers = find_download_offers()
    assert [offer["game_id"] for offer in offers] == [int(skipped_id)]


def test_find_download_offers_keeps_non_latin_titles_apart(tmp_path, monkeypatch):
    import time as _time

    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import find_download_offers

    downloads = tmp_path / "dl"
    downloads.mkdir()
    db.update_setting("downloads_folder", str(downloads))
    for title in ("エターナム", "別のゲーム"):
        game_id = db.add_game(title, f"/games/{title}/old/Game.exe", version="0.7")
        assert game_id is not None
        db.update_game(int(game_id), {"latest_version": "0.8"})

    old = _time.time() - 60

    def _touch(name):
        file = downloads / name
        file.write_bytes(b"x" * 16)
        os.utime(file, (old, old))
        return file

    # Every non-Latin title used to squash to the same empty key, so an
    # unrelated archive matched all of them.
    _touch("全然関係ない-9.9.zip")
    assert find_download_offers() == []

    match = _touch("エターナム-0.8-pc.zip")
    offers = find_download_offers()
    assert [offer["archive_path"] for offer in offers] == [str(match)]
    assert [offer["game_title"] for offer in offers] == ["エターナム"]


def test_find_download_offers_skips_older_and_same_versions(tmp_path, monkeypatch):
    import time as _time

    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import find_download_offers

    downloads = tmp_path / "dl"
    downloads.mkdir()
    db.update_setting("downloads_folder", str(downloads))
    game_id = db.add_game("Eternum", "/games/Eternum/0.6/Eternum.exe", version="0.6")
    assert game_id is not None
    db.update_game(int(game_id), {"latest_version": "0.7"})

    old = _time.time() - 60

    def _touch(name):
        file = downloads / name
        file.write_bytes(b"x" * 16)
        os.utime(file, (old, old))
        return file

    older = _touch("Eternum-0.5-pc.zip")
    same = _touch("Eternum-0.6-pc.zip")
    same_spelling = _touch("Eternum-v0.6-pc.zip")
    latest = _touch("Eternum-0.7-pc.zip")
    newer = _touch("Eternum-0.8-pc.zip")
    no_version = _touch("Eternum-pc.zip")
    # 0.06 and 0.6 cannot be ordered, so the old equality rule applies.
    unordered = _touch("Eternum-0.06-pc.zip")

    paths = {str(offer["archive_path"]) for offer in find_download_offers()}
    assert str(older) not in paths
    assert str(same) not in paths
    assert str(same_spelling) not in paths
    assert paths == {str(latest), str(newer), str(no_version), str(unordered)}


def test_find_download_offers_offers_versions_that_cannot_be_ordered(
    tmp_path, monkeypatch
):
    import time as _time

    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import find_download_offers

    downloads = tmp_path / "dl"
    downloads.mkdir()
    db.update_setting("downloads_folder", str(downloads))
    game_id = db.add_game(
        "Eternum", "/games/Eternum/ch3/Eternum.exe", version="Chapter 3"
    )
    assert game_id is not None
    db.update_game(int(game_id), {"latest_version": "Chapter 4"})

    archive = downloads / "Eternum-0.5-pc.zip"
    archive.write_bytes(b"x" * 16)
    old = _time.time() - 60
    os.utime(archive, (old, old))

    # "0.5" and "Chapter 3" have no order and are not equal: offered as before.
    offers = find_download_offers()
    assert [offer["archive_path"] for offer in offers] == [str(archive)]
    assert [offer["archive_version"] for offer in offers] == ["0.5"]


def test_7z_listing_skips_archive_self_entry(monkeypatch, tmp_path):
    import core.archive_install as ai

    archive = str(tmp_path / "game.7z")

    class _Listing:
        returncode = 0
        stderr = ""

        def __init__(self, archive_path: str) -> None:
            self.stdout = (
                f"Path = {archive_path}\nType = 7z\n"
                "Path = Game-1.0\nFolder = +\n"
                "Path = Game-1.0/Game.exe\n"
            )

    class _Extract:
        returncode = 0
        stdout = ""
        stderr = ""

    calls: list[list[str]] = []

    def _run(cmd, **kwargs):
        calls.append(list(cmd))
        if cmd[1] == "l":
            return _Listing(archive)
        return _Extract()

    monkeypatch.setattr(ai.subprocess, "run", _run)
    entries = ai.list_tool_entries("/usr/bin/7z", archive)
    assert entries == ["Game-1.0", "Game-1.0/Game.exe"]
    staging = tmp_path / "staging-7z-self"
    assert ai.extract_with_tool("/usr/bin/7z", archive, str(staging)) == 2
    # list-entries ("l") runs once directly and once inside extract ("l", "x").
    assert [c[1] for c in calls] == ["l", "l", "x"]


def test_check_archive_entry_safe_drive_relative_and_reserved_names():
    for bad in ("D:evil.txt", "c:secret.txt", "D:\\evil.txt", "d:/evil.txt"):
        with pytest.raises(ArchiveSafetyError):
            check_archive_entry_safe(bad)

    for reserved in (
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "COM1",
        "COM9",
        "LPT1",
        "LPT9",
        "con.txt",
        "nul.tar",
        "CON ",
        "NUL .txt",
        "dir/aux",
        # A colon before the first dot bypasses the split-at-dot check and
        # names a device/stream (COM1:data opens the serial port on Windows).
        "CON:foo",
        "dir/prn:stream",
        "COM1:data",
        "NUL:$DATA",
    ):
        with pytest.raises(ArchiveSafetyError):
            check_archive_entry_safe(reserved)

    for invalid in ("", "   ", "evil\x00file.txt", "sub/\x00/file"):
        with pytest.raises(ArchiveSafetyError):
            check_archive_entry_safe(invalid)


def test_check_archive_entry_rejects_parent_with_trailing_spaces():
    # Windows trims trailing dots/spaces per component, so ".. " is the parent.
    for bad in (
        ".. /evil.txt",
        "dir/..  /evil.txt",
        "..  /evil.txt",
        "dir/.. . /evil.txt",
        ".../evil.txt",
    ):
        with pytest.raises(ArchiveSafetyError, match="unsafe"):
            check_archive_entry_safe(bad)
    # A normal name with trailing spaces is still allowed on Linux.
    check_archive_entry_safe("notes.txt ")


def test_zip_extract_drive_relative_and_reserved_traversal_aborts(tmp_path):
    for evil in ("D:evil.txt", "CON", "NUL"):
        archive = tmp_path / f"evil_{abs(hash(evil)) % 10000}.zip"
        _make_zip(str(archive), {evil: b"x", "ok.txt": b"y"})
        staging = tmp_path / f"staging_{abs(hash(evil)) % 10000}"
        staging.mkdir()
        with pytest.raises(ArchiveSafetyError):
            extract_zip(str(archive), str(staging))
        assert not list(staging.iterdir())


def test_zip_encrypted_archive_raises_install_error(tmp_path):
    import io

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("secret.txt", b"secret data")
    raw = bytearray(buf.getvalue())
    cd_idx = raw.find(b"PK\x01\x02")
    assert cd_idx != -1
    raw[cd_idx + 8] |= 0x1

    archive = tmp_path / "encrypted.zip"
    archive.write_bytes(raw)

    staging = tmp_path / "staging_enc"
    staging.mkdir()
    with pytest.raises(ArchiveInstallError, match=r"encrypted|password"):
        extract_zip(str(archive), str(staging))


def test_zip_extract_cp437_utf8_filename(tmp_path):
    import io

    # Write a zip where UTF-8 bytes were written into an archive with bit 11 cleared.
    ascii_placeholder = b"cafe__game.exe"
    utf8_target = "café_game.exe".encode()
    assert len(ascii_placeholder) == len(utf8_target)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(ascii_placeholder.decode("ascii"), b"game payload")

    raw = bytearray(buf.getvalue().replace(ascii_placeholder, utf8_target))
    archive = tmp_path / "cp437.zip"
    archive.write_bytes(raw)

    staging = tmp_path / "staging_cp437"
    staging.mkdir()
    count = extract_zip(str(archive), str(staging))
    assert count == 1
    assert (staging / "café_game.exe").is_file()


def test_hardlink_escape_detected(tmp_path):
    staging = tmp_path / "staging_hardlink"
    staging.mkdir()
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("outside data")
    try:
        os.link(str(outside), str(staging / "link.txt"))
    except (OSError, NotImplementedError):
        pytest.skip("Hard links not supported in this environment")

    with pytest.raises(ArchiveSafetyError, match=r"outside the destination"):
        check_symlinks_inside_staging(str(staging))


def test_uncompressed_size_7z_with_tool(monkeypatch, tmp_path):
    import core.archive_install as ai

    archive = str(tmp_path / "game.7z")
    (tmp_path / "game.7z").touch()

    monkeypatch.setattr(
        ai, "detect_archive_tool", lambda _p, **_kw: ("/usr/bin/7z", None)
    )

    class _Listing:
        returncode = 0
        stdout = (
            "Path = game.7z\n"
            "Type = 7z\n"
            "----\n"
            "Path = Game.exe\n"
            "Size = 10485760\n"
            "Path = data.bin\n"
            "Size = 5242880\n"
        )
        stderr = ""

    monkeypatch.setattr(ai.subprocess, "run", lambda *a, **k: _Listing())
    size = ai.uncompressed_size(archive)
    assert size == 10485760 + 5242880


def test_7z_tool_non_interactive_flags_passed(monkeypatch, tmp_path):
    import core.archive_install as ai

    archive = str(tmp_path / "game.7z")
    staging = tmp_path / "staging_tool"
    staging.mkdir()

    calls: list[dict[str, object]] = []

    def _mock_run(cmd, **kwargs):
        calls.append({"cmd": list(cmd), "kwargs": kwargs})

        class _Res:
            returncode = 0
            stdout = "Path = game.7z\nType = 7z\nPath = Game.exe\n"
            stderr = ""

        return _Res()

    monkeypatch.setattr(ai.subprocess, "run", _mock_run)
    ai.extract_with_tool("/usr/bin/7z", archive, str(staging))

    extract_call = next(c for c in calls if "x" in c["cmd"])
    assert "-p" in extract_call["cmd"]
    assert "-y" in extract_call["cmd"]
    assert extract_call["kwargs"].get("stdin") == ai.subprocess.DEVNULL


def test_flatten_single_wrapper_ignores_macosx(tmp_path):
    staging = tmp_path / "staging_mac"
    staging.mkdir()
    game_dir = staging / "Game-1.0"
    game_dir.mkdir()
    (game_dir / "Game.exe").write_text("game payload")

    macosx_dir = staging / "__MACOSX"
    macosx_dir.mkdir()
    (macosx_dir / "._Game-1.0").write_text("metadata")

    (staging / ".DS_Store").write_text("ds_store")

    assert flatten_single_wrapper(str(staging)) is True
    assert (staging / "Game.exe").is_file()
    assert not (staging / "__MACOSX").exists()


def _simulate_flatpak_archive(monkeypatch, enabled=True):
    import core.host_platform as host_platform

    real_isfile = os.path.isfile

    def _isfile(path):
        if path == host_platform.FLATPAK_INFO_PATH:
            return enabled
        try:
            return real_isfile(path)
        except OSError:
            return False

    monkeypatch.setattr(os.path, "isfile", _isfile)
    monkeypatch.setattr(host_platform.os.path, "isfile", _isfile)


def test_extract_with_tool_flatpak_argv_and_default_path(monkeypatch, tmp_path):
    import core.archive_install as ai

    staging = tmp_path / "staging-flatpak"
    staging.mkdir()
    archive = str(tmp_path / "game.7z")

    monkeypatch.setattr(
        ai,
        "list_tool_entries",
        lambda _t, _a, _links=None, password="", listing=None: ["Game.exe"],
    )

    calls: list[list[str]] = []

    class _Res:
        returncode = 0
        stdout = ""
        stderr = ""

    def _run(cmd, **kwargs):
        calls.append(list(cmd))
        return _Res()

    monkeypatch.setattr(ai.subprocess, "run", _run)
    # Flatpak is Linux; on a Windows test host 7-Zip would gain -sccUTF-8.
    monkeypatch.setattr(ai, "_is_windows", lambda platform=None: False)

    # Default path is unchanged outside Flatpak.
    _simulate_flatpak_archive(monkeypatch, enabled=False)
    assert ai.extract_with_tool("/usr/bin/7z", archive, str(staging)) == 1
    assert calls[-1][0] == "/usr/bin/7z"

    # Inside Flatpak the extractor runs on the host.
    _simulate_flatpak_archive(monkeypatch, enabled=True)
    assert ai.extract_with_tool("/usr/bin/7z", archive, str(staging)) == 1
    assert calls[-1][:6] == [
        "env",
        "-u",
        "LD_LIBRARY_PATH",
        "flatpak-spawn",
        "--host",
        "--watch-bus",
    ]
    sep = calls[-1].index("--")
    inner = calls[-1][sep + 1 :]
    assert inner[0] == "/usr/bin/7z"
    assert inner[1] == "x"
    assert inner[2] == archive


@pytest.mark.parametrize("bundled", [True, False])
def test_flatpak_tool_execution_for_listing_extraction_and_size(
    monkeypatch, tmp_path, bundled
):
    import core.archive_install as ai

    _simulate_flatpak_archive(monkeypatch)
    tool = ai.BUNDLED_7ZZ if bundled else "/usr/bin/7zz"
    monkeypatch.setattr(ai, "detect_archive_tool", lambda _p, **_kw: (tool, None))
    if bundled:

        def unexpected_host_env():
            raise AssertionError("Bundled tool must inherit the sandbox environment")

        monkeypatch.setattr(ai, "build_host_open_env", unexpected_host_env)
    else:
        monkeypatch.setattr(ai, "build_host_open_env", lambda: {"WLIB_TEST": "host"})
    archive = str(tmp_path / "game.7z")
    calls = []

    def run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return ai.subprocess.CompletedProcess(
            cmd, 0, stdout=f"Path = {archive}\nPath = Game.exe\nSize = 42\n", stderr=""
        )

    monkeypatch.setattr(ai.subprocess, "run", run)
    assert ai.list_tool_entries(tool, archive) == ["Game.exe"]
    assert ai.extract_with_tool(tool, archive, str(tmp_path / "staging")) == 1
    assert ai.uncompressed_size(archive) == 42
    assert len(calls) == 4  # listing, extraction pre-check, extraction, size listing
    for argv, kwargs in calls:
        if bundled:
            assert argv[0] == tool
            assert "flatpak-spawn" not in argv
            assert kwargs["env"] is None
        else:
            assert argv[:6] == [
                "env",
                "-u",
                "LD_LIBRARY_PATH",
                "flatpak-spawn",
                "--host",
                "--watch-bus",
            ]
            assert argv[argv.index("--") + 1] == tool
            assert "--env=WLIB_TEST=host" in argv
            assert kwargs["env"] == {"WLIB_TEST": "host"}


def test_install_checks_destination_when_selecting_tool(monkeypatch, tmp_path):
    import core.archive_install as ai

    _isolated_db(tmp_path, monkeypatch)
    library = tmp_path / "library"
    archive = tmp_path / "game.7z"
    archive.touch()
    checked_folders = []

    def detect(path, *, library_folder, password=""):
        checked_folders.append(library_folder)
        return "/usr/bin/7z", None

    def extract(tool, path, staging, cancel=None, *, password="", **_kwargs):
        from pathlib import Path

        (Path(staging) / "Game.exe").write_bytes(b"game")
        return 1

    monkeypatch.setattr(ai, "detect_archive_tool", detect)
    monkeypatch.setattr(ai, "extract_with_tool", extract)
    monkeypatch.setattr(
        ai.subprocess,
        "run",
        lambda *a, **kw: ai.subprocess.CompletedProcess(a[0], 0, stdout="Size = 4\n"),
    )
    result = ai.install_archive(
        str(archive), library_folder=str(library), pattern="{title}", title="Game"
    )
    assert result["success"] is True
    assert checked_folders == [str(library), str(library)]


def test_dot_entries_rejected(tmp_path):
    for evil in (".", "./", "/"):
        with pytest.raises(ArchiveSafetyError):
            check_archive_entry_safe(evil)
    archive = tmp_path / "dot.zip"
    _make_zip(str(archive), {".": b"x", "ok.txt": b"y"})
    staging = tmp_path / "staging-dot"
    staging.mkdir()
    with pytest.raises(ArchiveSafetyError):
        extract_zip(str(archive), str(staging))
    assert not list(staging.iterdir())


def test_duplicate_zip_entries_rejected(tmp_path):
    archive = tmp_path / "dup.zip"
    with zipfile.ZipFile(str(archive), "w") as zf:
        zf.writestr("a.txt", b"first")
        zf.writestr("a.txt", b"second")
    staging = tmp_path / "staging-dup"
    staging.mkdir()
    with pytest.raises(ArchiveSafetyError, match="duplicate"):
        extract_zip(str(archive), str(staging))
    assert not list(staging.iterdir())


@pytest.mark.parametrize("alias", ["./a.txt", "dir//a.txt", "dir/./a.txt"])
def test_dot_segment_aliases_collide(alias):
    from core.archive_install import check_archive_entries_no_collisions

    first = "a.txt" if alias.startswith("./") else "dir/a.txt"
    with pytest.raises(ArchiveSafetyError, match="duplicate"):
        check_archive_entries_no_collisions([first, alias])


def test_case_insensitive_collision_rejected(tmp_path):
    archive = tmp_path / "case.zip"
    _make_zip(str(archive), {"Game.exe": b"upper", "game.exe": b"lower"})
    staging = tmp_path / "staging-case"
    staging.mkdir()
    with pytest.raises(ArchiveSafetyError, match="[Cc]ollide|duplicate"):
        extract_zip(str(archive), str(staging))
    assert not list(staging.iterdir())


def test_external_tool_duplicate_precheck(monkeypatch, tmp_path):
    import core.archive_install as ai

    monkeypatch.setattr(
        ai,
        "list_tool_entries",
        lambda _t, _a, _links=None, password="", listing=None: ["a.txt", "a.txt"],
    )
    called = []

    def _fail(cmd, **kwargs):
        called.append(cmd)
        raise AssertionError("subprocess must not run")

    monkeypatch.setattr(ai.subprocess, "run", _fail)
    with pytest.raises(ArchiveSafetyError, match="duplicate"):
        ai.extract_with_tool("/usr/bin/7z", "game.7z", str(tmp_path / "s"))
    assert called == []


def test_external_tool_case_collision_precheck(monkeypatch, tmp_path):
    import core.archive_install as ai

    monkeypatch.setattr(
        ai,
        "list_tool_entries",
        lambda _t, _a, _links=None, password="", listing=None: ["Game.exe", "game.exe"],
    )

    def _fail(cmd, **kwargs):
        raise AssertionError("subprocess must not run")

    monkeypatch.setattr(ai.subprocess, "run", _fail)
    with pytest.raises(ArchiveSafetyError, match="[Cc]ollide"):
        ai.extract_with_tool("/usr/bin/7z", "game.7z", str(tmp_path / "s2"))


def test_install_same_folder_preserves_custom_exe(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    lib = tmp_path / "lib"
    dest = lib / "MyAdventure"
    dest.mkdir(parents=True)
    (dest / "Custom.exe").write_text("old")
    (dest / "MyAdventure.exe").write_text("old-title")
    game_id = db.add_game("MyAdventure", str(dest / "Custom.exe"), version="1.0")
    assert game_id is not None
    archive = tmp_path / "upd.zip"
    _write_game_zip(archive, {"Custom.exe": b"new", "MyAdventure.exe": b"newtitle"})
    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}",
        title="MyAdventure",
        version="2.0",
        game_id=int(game_id),
    )
    assert result["success"] is True
    assert str(result["exe_path"]).endswith("Custom.exe")


def test_install_same_folder_reports_dropped_target(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    lib = tmp_path / "lib"
    dest = lib / "MyAdventure"
    dest.mkdir(parents=True)
    (dest / "MyAdventure.exe").write_text("old")
    (dest / "Extra.exe").write_text("old")
    game_id = db.add_game("MyAdventure", str(dest / "MyAdventure.exe"), version="1.0")
    assert game_id is not None
    _ = db.add_game_launch_target(int(game_id), "Extra", str(dest / "Extra.exe"))
    archive = tmp_path / "upd.zip"
    _write_game_zip(archive, {"MyAdventure.exe": b"new"})
    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}",
        title="MyAdventure",
        version="2.0",
        game_id=int(game_id),
    )
    assert result["success"] is True
    unmoved = cast(list[dict[str, object]], result["unmoved_targets"])
    assert [t["label"] for t in unmoved] == ["Extra"]


def test_install_unknown_game_id_rejected(tmp_path, monkeypatch):
    _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    lib = tmp_path / "lib"
    lib.mkdir()
    archive = tmp_path / "g.zip"
    _write_game_zip(archive, {"Game.exe": b"x"})
    with pytest.raises(ArchiveInstallError, match="not found"):
        install_archive(
            str(archive),
            library_folder=str(lib),
            pattern="{title}/{version}",
            title="Game",
            version="1.0",
            game_id=9999,
        )
    assert not (lib / "Game").exists()


@pytest.mark.skipif(os.name == "nt", reason="symlinks need Linux")
def test_flatten_relative_symlink_rechecked(tmp_path, monkeypatch):
    import core.archive_install as ai

    _isolated_db(tmp_path, monkeypatch)
    lib = tmp_path / "lib"
    lib.mkdir()
    archive = tmp_path / "wrap.zip"
    _write_game_zip(archive, {"Game/Game.exe": b"x"})
    real_extract = ai.extract_zip

    def _plant_symlink(archive_path, staging_dir, **kwargs):
        _ = real_extract(archive_path, staging_dir, **kwargs)
        os.symlink("../evil", os.path.join(staging_dir, "Game", "link"))
        return 2

    monkeypatch.setattr(ai, "extract_zip", _plant_symlink)
    with pytest.raises(ArchiveSafetyError, match="outside"):
        ai.install_archive(
            str(archive),
            library_folder=str(lib),
            pattern="{title}",
            title="Game",
            version="1.0",
        )
    assert not (lib / "Game").exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX FIFOs need Linux")
def test_apply_execute_bits_skips_fifo(tmp_path):
    import concurrent.futures

    fifo = tmp_path / "blocker"
    os.mkfifo(str(fifo))
    (tmp_path / "run.sh").write_text("#!/bin/sh\n")
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(apply_execute_bits, str(tmp_path))
        changed = future.result(timeout=5)
    assert isinstance(changed, int)


def _override_game(tmp_path, monkeypatch, override_rel=None, override_abs=None):
    db = _isolated_db(tmp_path, monkeypatch)
    lib = tmp_path / "lib"
    old_dir = lib / "Game" / "1.0"
    old_dir.mkdir(parents=True)
    old_exe = old_dir / "Game.exe"
    old_exe.write_text("old")
    game_id = db.add_game("Game", str(old_exe), version="1.0")
    assert game_id is not None
    override = override_abs or (str(old_dir / override_rel) if override_rel else "")
    if override:
        db.update_game(int(game_id), {"save_path_override": override})
    archive = tmp_path / "Game-2.0.zip"
    _write_game_zip(archive, {"Game.exe": b"new"})
    return db, lib, old_dir, int(game_id), archive


def _update(archive, lib, game_id, **kwargs):
    from core.archive_install import install_archive

    return install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="Game",
        version="2.0",
        game_id=game_id,
        remove_old=False,
        **kwargs,
    )


def test_install_carries_override_inside_old_root_and_repoints(tmp_path, monkeypatch):
    db, lib, old_dir, game_id, archive = _override_game(
        tmp_path, monkeypatch, override_rel="MySaves"
    )
    (old_dir / "MySaves" / "sub").mkdir(parents=True)
    (old_dir / "MySaves" / "a.save").write_text("user")
    (old_dir / "MySaves" / "sub" / "b.save").write_text("deep")

    result = _update(archive, lib, game_id)

    new_dir = lib / "Game" / "2.0"
    assert result["success"] is True
    assert (new_dir / "MySaves" / "a.save").read_text() == "user"
    assert (new_dir / "MySaves" / "sub" / "b.save").read_text() == "deep"
    assert db.get_all_games()[0]["save_path_override"] == str(new_dir / "MySaves")


def test_install_user_override_files_win_over_shipped_ones(tmp_path, monkeypatch):
    db, lib, old_dir, game_id, archive = _override_game(
        tmp_path, monkeypatch, override_rel="saves-x"
    )
    (old_dir / "saves-x").mkdir()
    (old_dir / "saves-x" / "a.save").write_text("user")
    _write_game_zip(archive, {"Game.exe": b"new", "saves-x/a.save": b"shipped"})

    assert _update(archive, lib, game_id)["success"] is True

    assert (lib / "Game" / "2.0" / "saves-x" / "a.save").read_text() == "user"


def test_install_leaves_override_outside_old_root_alone(tmp_path, monkeypatch):
    outside = tmp_path / "elsewhere" / "saves"
    outside.mkdir(parents=True)
    (outside / "a.save").write_text("keep")
    db, lib, _old, game_id, archive = _override_game(
        tmp_path, monkeypatch, override_abs=str(outside)
    )

    assert _update(archive, lib, game_id)["success"] is True

    assert db.get_all_games()[0]["save_path_override"] == str(outside)
    assert (outside / "a.save").read_text() == "keep"
    assert not (lib / "Game" / "2.0" / "saves").exists()


def test_install_override_missing_on_disk_is_still_repointed(tmp_path, monkeypatch):
    db, lib, _old, game_id, archive = _override_game(
        tmp_path, monkeypatch, override_rel="NotCreatedYet"
    )

    assert _update(archive, lib, game_id)["success"] is True

    assert db.get_all_games()[0]["save_path_override"] == str(
        lib / "Game" / "2.0" / "NotCreatedYet"
    )


def test_install_override_copy_failure_leaves_game_on_old_version(
    tmp_path, monkeypatch
):
    db, lib, old_dir, game_id, archive = _override_game(
        tmp_path, monkeypatch, override_rel="MySaves"
    )
    (old_dir / "MySaves").mkdir()
    (old_dir / "MySaves" / "a.save").write_text("user")
    import core.archive_install as ai
    import core.game_saves as gs

    def _boom(_src, _dst, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(gs.shutil, "copy2", _boom)
    with pytest.raises(ai.ArchiveInstallError, match="carry saves"):
        _update(archive, lib, game_id)

    row = db.get_all_games()[0]
    assert row["version"] == "1.0"
    assert row["save_path_override"] == str(old_dir / "MySaves")
    assert (old_dir / "MySaves" / "a.save").read_text() == "user"
    assert not (lib / "Game" / "2.0").exists()


def test_install_nested_game_folder_carries_saves_targets_and_override(
    tmp_path, monkeypatch
):
    # A readme beside the game folder keeps the wrapper from being flattened,
    # so the executable sits one level below the archive root. Saves, the
    # saves override and launch targets are relative to the executable's
    # folder, not to the archive root.
    from pathlib import Path

    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    lib = tmp_path / "lib"
    archive = tmp_path / "Game-1.0.zip"
    _write_game_zip(
        archive,
        {"readme.txt": b"hi", "Game/Game.exe": b"v1", "Game/Config.exe": b"cfg1"},
    )
    first = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="Game",
        version="1.0",
    )
    old_dir = Path(str(first["exe_path"])).parent
    game_id = int(str(first["game_id"]))
    assert old_dir == lib / "Game" / "1.0" / "Game"
    assert db.add_game_launch_target(game_id, "Config", str(old_dir / "Config.exe"))
    db.update_game(game_id, {"save_path_override": str(old_dir / "MySaves")})
    renpy_saves = old_dir / "game" / "saves"
    renpy_saves.mkdir(parents=True)
    (renpy_saves / "1-1-LT1.save").write_text("mysave")
    (old_dir / "slot1.sav").write_text("loose")
    (old_dir / "MySaves").mkdir()
    (old_dir / "MySaves" / "a.save").write_text("user")

    update = tmp_path / "Game-2.0.zip"
    _write_game_zip(
        update,
        {"readme.txt": b"hi", "Game/Game.exe": b"v2", "Game/Config.exe": b"cfg2"},
    )
    result = install_archive(
        str(update),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="Game",
        version="2.0",
        game_id=game_id,
    )
    new_dir = Path(str(result["exe_path"])).parent
    assert result["success"] is True
    assert new_dir == lib / "Game" / "2.0" / "Game"
    assert result["unmoved_targets"] == []
    assert not old_dir.exists()
    assert (new_dir / "game" / "saves" / "1-1-LT1.save").read_text() == "mysave"
    assert (new_dir / "slot1.sav").read_text() == "loose"
    assert (new_dir / "MySaves" / "a.save").read_text() == "user"
    row = db.get_game(game_id)
    assert row["save_path_override"] == str(new_dir / "MySaves")
    targets = db.list_game_launch_targets(game_id)
    assert [target["exe_path"] for target in targets] == [str(new_dir / "Config.exe")]
    assert (new_dir / "Config.exe").is_file()


def test_install_same_folder_swap_keeps_override(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    lib = tmp_path / "lib"
    dest = lib / "Game"
    dest.mkdir(parents=True)
    old_exe = dest / "Game.exe"
    old_exe.write_text("old")
    (dest / "MySaves").mkdir()
    (dest / "MySaves" / "a.save").write_text("user")
    game_id = db.add_game("Game", str(old_exe), version="1.0")
    assert game_id is not None
    db.update_game(int(game_id), {"save_path_override": str(dest / "MySaves")})
    archive = tmp_path / "Game-2.0.zip"
    _write_game_zip(archive, {"Game.exe": b"new"})

    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}",
        title="Game",
        version="2.0",
        game_id=int(game_id),
    )

    assert result["success"] is True
    assert db.get_all_games()[0]["save_path_override"] == str(dest / "MySaves")
    assert (dest / "MySaves" / "a.save").read_text() == "user"


def test_install_override_equal_to_old_root_is_repointed_not_copied(
    tmp_path, monkeypatch
):
    db, lib, old_dir, game_id, archive = _override_game(
        tmp_path, monkeypatch, override_abs=""
    )
    db.update_game(game_id, {"save_path_override": str(old_dir)})
    (old_dir / "slot.sav").write_text("loose")

    assert _update(archive, lib, game_id)["success"] is True

    new_dir = lib / "Game" / "2.0"
    assert db.get_all_games()[0]["save_path_override"] == str(new_dir)
    assert (
        new_dir / "Game.exe"
    ).read_bytes() == b"new"  # not clobbered by the old copy


def test_install_keeps_old_folder_when_override_is_the_game_folder(
    tmp_path, monkeypatch
):
    db, lib, old_dir, game_id, archive = _override_game(tmp_path, monkeypatch)
    db.update_game(game_id, {"save_path_override": str(old_dir)})
    (old_dir / "slot1.dat").write_text("unknown save")

    from core.archive_install import install_archive

    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="Game",
        version="2.0",
        game_id=game_id,
        remove_old=True,
    )

    assert result["removed_old"] is False
    assert "saves folder" in str(result["kept_old_folder_reason"])
    assert (old_dir / "slot1.dat").read_text() == "unknown save"


@pytest.mark.parametrize(
    "name",
    ["Save01.rvdata2", "Save1.rvdata", "Save1.rxdata", "Save01.lsd", "SLOT1.SAV"],
)
def test_infolder_saves_include_classic_rpg_maker_files(tmp_path, name):
    root = tmp_path / "game"
    root.mkdir()
    (root / name).write_text("save")
    (root / "Game.ini").write_text("x")
    assert infolder_save_relpaths(str(root)) == [name]


@pytest.mark.parametrize("known_engine", [True, False])
def test_install_detects_engine_before_destination(tmp_path, monkeypatch, known_engine):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    archive = tmp_path / "Game.zip"
    files = {"Wrapper/Game.exe": b"x", "Wrapper/readme.txt": b"hi"}
    if known_engine:
        files["Wrapper/renpy/__init__.py"] = b""
    _write_game_zip(archive, files)
    result = install_archive(
        str(archive),
        library_folder=str(tmp_path / "lib"),
        pattern="{engine}/{title}/{version}",
        title="Game",
        version="1.0",
    )
    engine = "Ren'Py" if known_engine else ""
    expected = tmp_path / "lib"
    if engine:
        expected /= engine
    assert result["destination"] == str(expected / "Game/1.0")
    assert db.get_all_games()[0]["engine"] == engine


def test_install_detects_rpg_maker_2003_engine(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    archive = tmp_path / "Game.zip"
    _write_game_zip(
        archive,
        {
            "Wrapper/RPG_RT.exe": b"x",
            "Wrapper/RPG_RT.ldb": b"",
            "Wrapper/RPG_RT.lmt": b"",
        },
    )
    result = install_archive(
        str(archive),
        library_folder=str(tmp_path / "lib"),
        pattern="{engine}/{title}/{version}",
        title="Game",
        version="1.0",
    )
    assert result["destination"] == str(tmp_path / "lib/RPGM/Game/1.0")
    assert db.get_all_games()[0]["engine"] == "RPGM"


def test_detected_destination_collision_cleans_staging(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import ArchiveInstallError, install_archive

    destination = tmp_path / "lib/Ren'Py/Game/1.0"
    destination.mkdir(parents=True)
    (destination / "keep.txt").write_text("keep")
    archive = tmp_path / "Game.zip"
    _write_game_zip(archive, {"Wrapper/Game.exe": b"x", "Wrapper/renpy/init.py": b""})
    with pytest.raises(ArchiveInstallError, match="already exists"):
        install_archive(
            str(archive),
            library_folder=str(tmp_path / "lib"),
            pattern="{engine}/{title}/{version}",
            title="Game",
            version="1.0",
        )
    assert (destination / "keep.txt").read_text() == "keep"
    assert not list((tmp_path / "lib").glob(".wlib-staging-*"))
    assert db.get_all_games() == []


def test_install_metadata_only_applied_to_new_games(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    archive = tmp_path / "Game.zip"
    _write_game_zip(archive, {"Game.exe": b"x"})
    options = dict(
        library_folder=str(tmp_path / "lib"), pattern="{title}/{version}", title="Game"
    )
    first = install_archive(
        str(archive),
        **options,
        version="1",
        cover_image="https://img.example/cover.jpg",
        tags=["3d"],
        rating="4.5",
    )
    install_archive(
        str(archive),
        **options,
        game_id=first["game_id"],
        version="2",
        cover_image="https://img.example/other.jpg",
        tags="other",
        rating="1",
    )
    game = db.get_all_games()[0]
    assert game["cover_image_path"] == "https://img.example/cover.jpg"
    assert game["tags"] == "3d"
    assert game["rating"] == "4.5"


def test_update_without_engine_keeps_stored_engine(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    first_archive = tmp_path / "Game-1.zip"
    _write_game_zip(first_archive, {"Game.exe": b"x"})
    first = install_archive(
        str(first_archive),
        library_folder=str(tmp_path / "lib"),
        pattern="{engine}/{title}/{version}",
        title="Game",
        version="1",
        engine="RPGM",
    )
    update_archive = tmp_path / "Game-2.zip"
    _write_game_zip(update_archive, {"Game.exe": b"y", "renpy/__init__.py": b""})
    result = install_archive(
        str(update_archive),
        library_folder=str(tmp_path / "lib"),
        pattern="{engine}/{title}/{version}",
        title="Game",
        version="2",
        game_id=first["game_id"],
    )
    assert result["destination"] == str(tmp_path / "lib/RPGM/Game/2")
    assert db.get_all_games()[0]["engine"] == "RPGM"


def test_bundled_tool_used_when_library_folder_not_created_yet(monkeypatch, tmp_path):
    import core.archive_install as ai

    bundled = tmp_path / "7zz"
    bundled.write_bytes(b"")
    archive = tmp_path / "Game.7z"
    archive.write_bytes(b"")
    monkeypatch.setattr(ai, "BUNDLED_7ZZ", str(bundled))
    monkeypatch.setattr(ai, "is_flatpak", lambda: True)
    monkeypatch.setattr(ai, "host_which", lambda _name: None)

    tool, error = ai.detect_archive_tool(
        str(archive), library_folder=str(tmp_path / "missing" / "library")
    )
    assert (tool, error) == (str(bundled), None)


def test_non_default_library_folder_cannot_be_removed(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    second.mkdir()
    result = can_remove_old_folder(
        str(second), str(first / "Game"), [str(first), str(second)]
    )
    assert result["removable"] is False
    assert "library folder" in result["reason"]


@pytest.mark.parametrize("nested_default", [False, True])
def test_update_selected_part_preserves_or_relocates_default(
    tmp_path, monkeypatch, nested_default
):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    old = tmp_path / "old"
    part = old / "Ep2"
    part.mkdir(parents=True)
    default = part / "Default.exe" if nested_default else old / "Ep1" / "Game.exe"
    default.parent.mkdir(exist_ok=True)
    default.write_bytes(b"ep1")
    (part / "Game.exe").write_bytes(b"ep2")
    (part / "saves").mkdir()
    (part / "saves" / "slot.sav").write_bytes(b"saved")
    gid = db.add_game("Title", str(default))
    tid = db.add_game_launch_target(gid, "Ep2", str(part / "Game.exe"))
    archive = tmp_path / "update.zip"
    _write_game_zip(archive, {"Game.exe": b"new", "Default.exe": b"new default"})
    lib = tmp_path / "second"
    db.update_setting(
        "library_folders", json.dumps([str(tmp_path / "first"), str(lib)])
    )
    db.update_setting("library_folder", str(tmp_path / "first"))
    stages = []
    checks = []
    import core.archive_install as ai

    original = ai.create_staging_dir
    monkeypatch.setattr(
        ai,
        "create_staging_dir",
        lambda folder: stages.append(folder) or original(folder),
    )
    monkeypatch.setattr(
        ai, "ensure_free_space", lambda folder, size: checks.append(folder)
    )
    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="Title",
        version="2",
        game_id=gid,
        target_id=tid["id"],
    )
    destination = lib / "Title" / "2"
    assert result["success"] is True
    assert stages == checks == [str(lib)]
    assert db.list_game_launch_targets(gid)[0]["exe_path"] == str(
        destination / "Game.exe"
    )
    assert (destination / "saves" / "slot.sav").read_bytes() == b"saved"
    assert db.get_game(gid)["exe_path"] == str(
        destination / "Default.exe" if nested_default else default
    )
    assert not part.exists()
    if not nested_default:
        assert default.read_bytes() == b"ep1"


@pytest.mark.parametrize(
    "helper_present,update_fails", [(False, False), (True, False), (True, True)]
)
def test_cleanup_waits_for_own_target_relocation(
    tmp_path, monkeypatch, helper_present, update_fails
):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    old = tmp_path / "old"
    old.mkdir()
    (old / "Game.exe").write_bytes(b"old")
    helper = old / "Config.exe" if helper_present else old / "Ep2" / "Game.exe"
    helper.parent.mkdir(exist_ok=True)
    helper.write_bytes(b"helper")
    gid = db.add_game("Title", str(old / "Game.exe"))
    db.add_game_launch_target(gid, "Config" if helper_present else "Ep2", str(helper))
    archive = tmp_path / "update.zip"
    _write_game_zip(
        archive,
        {
            "Game.exe": b"new",
            **({"Config.exe": b"new config"} if helper_present else {}),
        },
    )
    if update_fails:

        def fail_update(*_args, **_kwargs):
            raise OSError("Cannot update target")

        monkeypatch.setattr(db, "update_game_launch_target", fail_update)
    result = install_archive(
        str(archive),
        library_folder=str(tmp_path / "lib"),
        pattern="{title}",
        title="Title",
        game_id=gid,
    )
    removed = helper_present and not update_fails
    assert result["removed_old"] is removed
    assert old.exists() is not removed
    if not removed:
        assert ('"Config"' if helper_present else '"Ep2"') in result[
            "kept_old_folder_reason"
        ]
        assert helper.read_bytes() == b"helper"


def test_install_rejects_target_owned_by_another_game(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    gid = db.add_game("Title", "")
    other = db.add_game("Other", "")
    tid = db.add_game_launch_target(other, "Other", str(tmp_path / "Other.exe"))
    archive = tmp_path / "update.zip"
    _write_game_zip(archive, {"Game.exe": b"new"})
    with pytest.raises(ArchiveInstallError, match="does not belong"):
        install_archive(
            str(archive),
            library_folder=str(tmp_path / "lib"),
            pattern="{title}",
            title="Title",
            game_id=gid,
            target_id=tid["id"],
        )
    assert not (tmp_path / "lib").exists()


def test_install_and_inspect_reject_version_target_as_update_destination(
    tmp_path, monkeypatch
):
    from core.api import Api
    from core.archive_install import install_archive

    db = _isolated_db(tmp_path, monkeypatch)
    old_v09 = tmp_path / "lib" / "Title" / "0.9"
    old_v08 = tmp_path / "lib" / "Title" / "0.8"
    old_v09.mkdir(parents=True)
    old_v08.mkdir(parents=True)
    exe_09 = old_v09 / "Game.exe"
    exe_08 = old_v08 / "Game.exe"
    exe_09.write_bytes(b"0.9")
    exe_08.write_bytes(b"0.8")

    gid = db.add_game("Title", str(exe_09), version="0.9")
    ver_target = db.add_game_launch_target(
        gid,
        "v0.8",
        str(exe_08),
        version="0.8",
        install_root=str(old_v08),
        version_kind="kept",
    )
    archive = tmp_path / "Title-1.0.zip"
    _write_game_zip(archive, {"Game.exe": b"1.0"})

    with pytest.raises(ArchiveInstallError, match="Version targets"):
        install_archive(
            str(archive),
            library_folder=str(tmp_path / "lib"),
            pattern="{title}/{version}",
            title="Title",
            version="1.0",
            game_id=gid,
            target_id=ver_target["id"],
        )

    api = Api()
    inspected = api.inspect_archive(str(archive), gid, ver_target["id"])
    assert inspected["success"] is False
    assert "Version targets" in str(inspected["error"])
    assert exe_08.read_bytes() == b"0.8"


def _install_nested(tmp_path, pattern, version, game_id=None, name="Game-1.0.zip"):
    from core.archive_install import install_archive

    archive = tmp_path / name
    _write_game_zip(
        archive,
        {"readme.txt": b"hi", "Game/Game.exe": version.encode()},
    )
    return install_archive(
        str(archive),
        library_folder=str(tmp_path / "lib"),
        pattern=pattern,
        title="Game",
        version=version,
        game_id=game_id,
    )


def test_update_removes_whole_old_install_when_exe_is_nested(tmp_path, monkeypatch):
    _isolated_db(tmp_path, monkeypatch)
    first = _install_nested(tmp_path, "{title}/{version}", "1.0")
    game_id = int(str(first["game_id"]))
    lib = tmp_path / "lib"
    (lib / "Game" / "1.0" / "DLC").mkdir()

    result = _install_nested(
        tmp_path, "{title}/{version}", "2.0", game_id, "Game-2.0.zip"
    )

    assert result["removed_old"] is True
    assert result["old_folder"] == str(lib / "Game" / "1.0")
    assert not (lib / "Game" / "1.0").exists()
    assert (lib / "Game" / "2.0" / "Game" / "Game.exe").read_bytes() == b"2.0"


def test_update_finds_and_removes_legacy_split_install_root(tmp_path, monkeypatch):
    from core.archive_install import install_archive, old_install_root

    db = _isolated_db(tmp_path, monkeypatch)
    lib = tmp_path / "lib"
    pattern = "[{creator}] {title}/{version}"
    old_root = lib / "[One" / "Two] Sample" / "0.1"
    old_exe = old_root / "Game" / "Game.exe"
    old_exe.parent.mkdir(parents=True)
    old_exe.write_bytes(b"0.1")
    (old_root / "DLC").mkdir()
    game_id = db.add_game("Sample", str(old_exe), version="0.1", developer="One/Two")
    assert game_id is not None

    old_game = db.get_all_games()[0]
    detected = old_install_root(
        str(old_exe),
        old_game,
        [str(lib)],
        pattern,
        [("One/Two", "Sample")],
        "",
        int(game_id),
    )
    assert detected == str(old_root)

    archive = tmp_path / "Sample-0.2.zip"
    _write_game_zip(archive, {"Game/Game.exe": b"0.2", "DLC/pack.txt": b"x"})
    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern=pattern,
        creator="One/Two",
        title="Sample",
        version="0.2",
        game_id=int(game_id),
        remove_old=True,
    )

    new_root = lib / "[One_Two] Sample" / "0.2"
    assert result["success"] is True, result
    assert result["old_folder"] == str(old_root)
    assert result["destination"] == str(new_root)
    assert result["removed_old"] is True
    assert not old_root.exists()
    assert (new_root / "Game" / "Game.exe").read_bytes() == b"0.2"


def test_update_carries_saves_beside_a_nested_exe(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    first = _install_nested(tmp_path, "{title}/{version}", "1.0")
    game_id = int(str(first["game_id"]))
    old = tmp_path / "lib" / "Game" / "1.0"
    (old / "save").mkdir()
    (old / "save" / "file1.rmmzsave").write_text("slot")
    (old / "UserSaves").mkdir()
    (old / "UserSaves" / "a.dat").write_text("user")
    db.update_game(game_id, {"save_path_override": str(old / "UserSaves")})

    result = _install_nested(
        tmp_path, "{title}/{version}", "2.0", game_id, "Game-2.0.zip"
    )

    new = tmp_path / "lib" / "Game" / "2.0"
    assert result["removed_old"] is True
    assert (new / "save" / "file1.rmmzsave").read_text() == "slot"
    assert (new / "UserSaves" / "a.dat").read_text() == "user"
    assert db.get_all_games()[0]["save_path_override"] == str(new / "UserSaves")


def test_in_place_update_works_when_exe_is_nested(tmp_path, monkeypatch):
    _isolated_db(tmp_path, monkeypatch)
    first = _install_nested(tmp_path, "{title}", "1.0")
    game_id = int(str(first["game_id"]))

    result = _install_nested(tmp_path, "{title}", "2.0", game_id, "Game-2.0.zip")

    assert result["success"] is True
    exe = tmp_path / "lib" / "Game" / "Game" / "Game.exe"
    assert exe.read_bytes() == b"2.0"
    assert result["exe_path"] == str(exe)


@pytest.mark.skipif(
    not sys.platform.startswith("linux") or os.geteuid() == 0,
    reason="needs Linux permissions as a regular user",
)
def test_symlink_check_sees_links_in_unreadable_folders(tmp_path):
    staging = tmp_path / "staging-locked"
    locked = staging / "Game" / "locked"
    locked.mkdir(parents=True)
    (locked / "escape").symlink_to("/etc")
    locked.chmod(0)
    try:
        with pytest.raises(ArchiveSafetyError, match="outside"):
            check_symlinks_inside_staging(str(staging))
    finally:
        locked.chmod(0o755)


@pytest.mark.skipif(
    not sys.platform.startswith("linux") or os.geteuid() == 0,
    reason="needs Linux permissions as a regular user",
)
def test_symlink_check_makes_unreadable_folders_usable(tmp_path):
    staging = tmp_path / "staging-locked-ok"
    locked = staging / "Game" / "data"
    locked.mkdir(parents=True)
    (locked / "save.dat").write_text("x")
    locked.chmod(0)
    check_symlinks_inside_staging(str(staging))
    assert (locked / "save.dat").read_text() == "x"


def test_archive_link_precheck_rejects_escaping_and_written_through_links():
    from core.archive_install import check_archive_links_safe

    entries = ["Game", "Game/lib", "Game/lib/a.so", "Game/a.so.1"]
    # Links that stay inside the archive are allowed.
    check_archive_links_safe(
        [("Game/lib/a.so", "../a.so.1", False), ("Game/copy", "Game/a.so.1", True)],
        entries,
    )
    for links in (
        [("Game/esc", "/etc", False)],
        [("Game/esc", "../../etc", False)],
        [("Game/esc", "C:\\Windows", False)],
        [("Game/hard", "../outside", True)],
    ):
        with pytest.raises(ArchiveSafetyError, match="outside"):
            check_archive_links_safe(links, entries)
    with pytest.raises(ArchiveSafetyError, match="through a link"):
        check_archive_links_safe(
            [("Game/dir", "lib", False)], [*entries, "Game/dir", "Game/dir/x.txt"]
        )


def test_external_tool_link_escape_rejected_before_extraction(monkeypatch, tmp_path):
    import core.archive_install as ai

    listing = "\n".join(
        [
            "----------",
            "Path = Game",
            "Folder = +",
            "Symbolic Link = ",
            "",
            "Path = Game/esc",
            "Folder = -",
            "Symbolic Link = /home/user/.config",
            "",
            "Path = Game/esc/autostart.desktop",
            "Folder = -",
            "Symbolic Link = ",
        ]
    )
    calls: list[list[str]] = []

    class _Listing:
        returncode = 0
        stdout = listing
        stderr = ""

    def _run(cmd, **kwargs):
        calls.append(list(cmd))
        if cmd[1] != "l":
            raise AssertionError("extractor must not run")
        return _Listing()

    monkeypatch.setattr(ai.subprocess, "run", _run)
    monkeypatch.setattr(ai, "host_command", lambda cmd, env=None: cmd)
    with pytest.raises(ArchiveSafetyError, match="outside"):
        ai.extract_with_tool("/usr/bin/7z", "game.tar", str(tmp_path / "s"))
    assert [c[1] for c in calls] == ["l"]


@pytest.mark.skipif(
    not sys.platform.startswith("linux") or not os.path.exists("/usr/bin/7z"),
    reason="needs 7z",
)
def test_7z_listing_reports_tar_symlinks(tmp_path, monkeypatch):
    import tarfile

    import core.archive_install as ai

    monkeypatch.setattr(ai, "host_command", lambda cmd, env=None: cmd)
    archive = tmp_path / "game.tar"
    with tarfile.open(archive, "w") as tar:
        info = tarfile.TarInfo("Game/esc")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc"
        tar.addfile(info)
    links: list[tuple[str, str, bool]] = []
    assert ai.list_tool_entries("/usr/bin/7z", str(archive), links) == ["Game/esc"]
    assert links == [("Game/esc", "/etc", False)]


def test_install_same_folder_refuses_when_another_game_is_inside(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import ArchiveInstallError, install_archive

    lib = tmp_path / "lib"
    dest = lib / "Game"
    nested = dest / "DLC"
    nested.mkdir(parents=True)
    (dest / "Game.exe").write_text("old")
    (nested / "DLC.exe").write_text("dlc")
    game_id = db.add_game("Game", str(dest / "Game.exe"), version="1.0")
    assert game_id is not None
    assert db.add_game("DLC", str(nested / "DLC.exe"))
    archive = tmp_path / "Game-2.0.zip"
    _write_game_zip(archive, {"Game.exe": b"new"})
    with pytest.raises(ArchiveInstallError, match="another library game"):
        _ = install_archive(
            str(archive),
            library_folder=str(lib),
            pattern="{title}",
            title="Game",
            version="2.0",
            game_id=int(game_id),
        )
    assert (dest / "Game.exe").read_text() == "old"
    assert (nested / "DLC.exe").read_text() == "dlc"
    assert [p.name for p in lib.iterdir()] == ["Game"]


def test_install_same_folder_keeps_backup_for_target_outside_exe_folder(
    tmp_path, monkeypatch
):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    lib = tmp_path / "lib"
    dest = lib / "Game"
    (dest / "Bin").mkdir(parents=True)
    (dest / "Tools").mkdir()
    (dest / "Bin" / "Game.exe").write_text("old")
    (dest / "Tools" / "Mod.exe").write_text("mod")
    game_id = db.add_game("Game", str(dest / "Bin" / "Game.exe"), version="1.0")
    assert game_id is not None
    assert db.add_game_launch_target(
        int(game_id), "Mod", str(dest / "Tools" / "Mod.exe")
    )
    archive = tmp_path / "Game-2.0.zip"
    _write_game_zip(archive, {"Bin/Game.exe": b"new", "Bin/data.bin": b"x"})
    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}",
        title="Game",
        version="2.0",
        game_id=int(game_id),
    )
    assert result["success"] is True, result
    assert result["removed_old"] is False
    backups = [p for p in lib.iterdir() if ".wlib-old-" in p.name]
    assert len(backups) == 1
    assert (backups[0] / "Tools" / "Mod.exe").read_text() == "mod"
    mod = next(
        t for t in db.list_game_launch_targets(int(game_id)) if t["label"] == "Mod"
    )
    assert mod["exe_path"] == str(backups[0] / "Tools" / "Mod.exe")
    unmoved = cast(list[dict[str, object]], result["unmoved_targets"])
    assert [t["label"] for t in unmoved] == ["Mod"]
    assert unmoved[0]["backup_folder"] == str(backups[0])
    assert "Mod" in str(result["kept_old_folder_reason"])


# Runs on every platform, so Windows CI checks parallel zip writes for real.
@pytest.mark.parametrize("workers", [1, 4])
def test_extract_zip_is_byte_exact(tmp_path, workers):
    import core.archive_install as ai

    payloads = {
        f"Game/d{i % 3}/f{i}.bin": b"line\nwin\r\nnul\x00end\n" * (i + 1)
        + os.urandom(64)
        for i in range(12)
    }
    archive = tmp_path / "g.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in payloads.items():
            zf.writestr(name, data)
    out = tmp_path / "out"
    assert ai.extract_zip(str(archive), str(out), workers=workers, exec_bits=True) == 12
    for name, data in payloads.items():
        assert (out / name).read_bytes() == data


def test_windows_name_key_folds_what_windows_folds():
    import core.archive_install as ai

    key = ai._windows_name_key
    assert key("S/Game/A.txt") == key("S/game/a.txt.") == key("S/GAME /a.txt:zone")
    assert key("S/Game/a.txt") != key("S/Game/b.txt")


def test_extract_zip_windows_aliases_fall_back_to_one_worker(tmp_path, monkeypatch):
    import core.archive_install as ai

    archive = tmp_path / "g.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("Game/a.txt", b"first")
        zf.writestr("Game/a.txt.", b"second")
        zf.writestr("Game/b.txt", b"other")
    seen = []
    real_run = ai._run_parallel

    def spy(func, items, workers):
        seen.append(workers)
        return real_run(func, items, workers)

    monkeypatch.setattr(ai, "_run_parallel", spy)
    monkeypatch.setattr(ai, "_is_windows", lambda platform=None: True)
    _ = ai.extract_zip(str(archive), str(tmp_path / "out"), workers=4)
    assert seen == [1]

    seen.clear()
    _ = ai.extract_zip(str(archive), str(tmp_path / "out2"), workers=4)
    monkeypatch.setattr(ai, "_is_windows", lambda platform=None: False)
    _ = ai.extract_zip(str(archive), str(tmp_path / "out3"), workers=4)
    assert seen == [1, 4]


def _patch_compress_type(path, method):
    # Rewrite every member's method in both headers; data stays stored.
    data = bytearray(path.read_bytes())
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
    for info in infos:
        data[info.header_offset + 8 : info.header_offset + 10] = method.to_bytes(
            2, "little"
        )
    start = data.find(b"PK\x01\x02")
    while start != -1:
        data[start + 10 : start + 12] = method.to_bytes(2, "little")
        start = data.find(b"PK\x01\x02", start + 4)
    path.write_bytes(bytes(data))


def test_extract_zip_reports_unsupported_method(tmp_path):
    from core.archive_install import ZipMethodUnsupportedError

    archive = tmp_path / "g.zip"
    _make_zip(archive, {"a.txt": b"hello"})
    _patch_compress_type(archive, 9)  # Deflate64
    with pytest.raises(ZipMethodUnsupportedError):
        _ = extract_zip(str(archive), str(tmp_path / "s"))


def test_extract_zip_rejects_file_and_folder_with_same_name(tmp_path):
    archive = tmp_path / "g.zip"
    _make_zip(archive, {"a": b"file", "a/b.txt": b"child"})
    with pytest.raises(ArchiveSafetyError, match="same name"):
        _ = extract_zip(str(archive), str(tmp_path / "s"), workers=4)


def test_uncompressed_size_of_broken_zip_is_unknown(tmp_path):
    from core.archive_install import uncompressed_size

    archive = tmp_path / "g.zip"
    archive.write_bytes(b"not a zip")
    assert uncompressed_size(str(archive)) is None


@pytest.mark.skipif(
    not any(shutil.which(tool) for tool in ("7zz", "7z", "7za")),
    reason="7-Zip is not installed",
)
def test_install_falls_back_to_7zip_for_deflate64(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    lib = tmp_path / "lib"
    lib.mkdir()
    import subprocess

    seven = next(shutil.which(t) for t in ("7zz", "7z", "7za") if shutil.which(t))
    src = tmp_path / "src"
    src.mkdir()
    (src / "Game.exe").write_bytes(b"x" * 4096)
    archive = tmp_path / "Game-1.0-pc.zip"
    _ = subprocess.run(
        [seven, "a", "-tzip", "-mm=Deflate64", str(archive), "Game.exe"],
        cwd=src,
        check=True,
        capture_output=True,
    )
    with zipfile.ZipFile(archive) as zf:
        assert zf.infolist()[0].compress_type == 9
    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="Game",
        version="1.0",
    )
    assert result["success"] is True
    assert open(str(result["exe_path"]), "rb").read() == b"x" * 4096
    assert len(db.get_all_games()) == 1


def test_extract_zip_decodes_shift_jis_names(tmp_path):
    import zipfile as zf_module

    from core.archive_install import extract_zip

    archive = tmp_path / "jp.zip"
    name = "ゲーム/セーブ.txt"
    encoded = name.encode("cp932")
    placeholder = "p" * len(encoded)
    with zf_module.ZipFile(archive, "w") as zf:
        zf.writestr(placeholder, b"data")
    # Store the name as Shift-JIS bytes without the UTF-8 flag, as Japanese
    # Windows archivers do.
    archive.write_bytes(archive.read_bytes().replace(placeholder.encode(), encoded))
    staging = tmp_path / "out"
    extract_zip(str(archive), str(staging))
    assert (staging / "ゲーム" / "セーブ.txt").read_bytes() == b"data"


def test_install_cancelled_during_extraction_changes_nothing(tmp_path, monkeypatch):
    import threading

    db = _isolated_db(tmp_path, monkeypatch)
    from core import archive_install

    lib = tmp_path / "lib"
    lib.mkdir()
    archive = tmp_path / "Eternum-0.8-pc.zip"
    _write_game_zip(
        archive, {f"file{n}.dat": b"x" * 10 for n in range(5)} | {"Eternum.exe": b"x"}
    )
    cancel = threading.Event()
    real_write = archive_install._check_cancel
    seen = []

    def check(event):
        # Cancel while the third file is about to be written.
        seen.append(1)
        if len(seen) == 3:
            cancel.set()
        real_write(event)

    monkeypatch.setattr(archive_install, "_check_cancel", check)
    with pytest.raises(archive_install.InstallCancelled):
        archive_install.install_archive(
            str(archive),
            library_folder=str(lib),
            pattern="{title}/{version}",
            title="Eternum",
            version="0.8",
            cancel=cancel,
        )
    assert db.get_all_games() == []
    # Staging is removed and nothing was installed.
    assert [p.name for p in lib.iterdir() if not p.name.startswith(".wlib-trash")] == []


def test_extract_with_tool_kills_the_extractor_on_cancel(tmp_path, monkeypatch):
    import threading
    import time

    from core import archive_install

    monkeypatch.setattr(
        archive_install,
        "list_tool_entries",
        lambda tool, path, links, password="", listing=None: ["a.txt"],
    )
    monkeypatch.setattr(
        archive_install,
        "_tool_argv",
        lambda tool, args, env=None: [
            sys.executable,
            "-c",
            "import time; time.sleep(30)",
        ],
    )
    cancel = threading.Event()
    threading.Timer(0.3, cancel.set).start()
    started = time.monotonic()
    with pytest.raises(archive_install.InstallCancelled):
        archive_install.extract_with_tool(
            "7z", str(tmp_path / "a.7z"), str(tmp_path / "out"), cancel
        )
    assert time.monotonic() - started < 10


def test_extract_meter_reports_bytes_written(tmp_path):
    import time

    from core.archive_install import _ExtractMeter

    reports = []
    (tmp_path / "f").write_bytes(b"x" * 100)
    with _ExtractMeter(
        str(tmp_path), 1000, lambda done, total: reports.append((done, total))
    ):
        time.sleep(1.3)
    assert reports and reports[-1] == (100, 1000)


@pytest.mark.parametrize(
    ("names", "chosen", "first", "missing"),
    [
        (
            ["G.part1.rar", "G.part2.rar", "G.part3.rar"],
            "G.part2.rar",
            "G.part1.rar",
            (),
        ),
        (["G.part01.rar", "G.part03.rar"], "G.part01.rar", "G.part01.rar", (2,)),
        (["G.7z.001", "G.7z.002"], "G.7z.002", "G.7z.001", ()),
        (["G.zip.002"], "G.zip.002", "", (1,)),
        (["G.rar", "G.r00", "G.r01"], "G.r01", "G.rar", ()),
        (["G.r00"], "G.r00", "", (1,)),
        (["G.zip", "G.z01", "G.z02"], "G.z01", "G.zip", ()),
        (["G.z01", "G.z02"], "G.z02", "", (3,)),
    ],
)
def test_volume_set_finds_every_part(tmp_path, names, chosen, first, missing):
    from core.archive_install import volume_set

    for name in names:
        (tmp_path / name).write_bytes(b"x")
    volumes = volume_set(str(tmp_path / chosen))
    assert volumes is not None
    assert volumes.first == (str(tmp_path / first) if first else "")
    assert volumes.missing == missing
    assert sorted(volumes.parts) == sorted(str(tmp_path / name) for name in names)


def test_single_archives_are_not_volume_sets(tmp_path):
    from core.archive_install import archive_format, archive_stem, volume_set

    for name in ("Game.zip", "Game.7z", "Game.rar", "Game.part1.rar", "Game.7z.001"):
        (tmp_path / name).write_bytes(b"x")
        assert volume_set(str(tmp_path / name)) is None, name
    assert archive_format("Game.7z.001") == "7z"
    assert archive_format("Game.zip.001") == "7z"
    assert archive_stem("Eternum-0.8.7z.001") == "Eternum-0.8"
    assert archive_stem("Eternum-0.8.part1.rar") == "Eternum-0.8"
    (tmp_path / "Span.zip").write_bytes(b"x")
    (tmp_path / "Span.z01").write_bytes(b"x")
    # A spanned zip needs 7-Zip; zipfile cannot read it.
    assert archive_format(str(tmp_path / "Span.zip")) == "7z"


def test_install_refuses_a_set_with_parts_missing(tmp_path, monkeypatch):
    _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import ArchiveInstallError, install_archive

    (tmp_path / "G.part1.rar").write_bytes(b"x")
    (tmp_path / "G.part3.rar").write_bytes(b"x")
    lib = tmp_path / "lib"
    lib.mkdir()
    with pytest.raises(
        ArchiveInstallError, match="Part 2 of this multi-part archive is missing"
    ):
        install_archive(
            str(tmp_path / "G.part3.rar"),
            library_folder=str(lib),
            pattern="{title}",
            title="G",
        )


def test_install_of_a_set_starts_at_part_one_and_deletes_every_part(
    tmp_path, monkeypatch
):
    db = _isolated_db(tmp_path, monkeypatch)
    from core import archive_install

    parts = [tmp_path / f"Game-1.0.part{n}.rar" for n in (1, 2)]
    for part in parts:
        part.write_bytes(b"Rar!\x1a\x07")
    lib = tmp_path / "lib"
    lib.mkdir()
    seen = []

    def extract(tool, path, staging, cancel=None, *, password="", **_kwargs):
        seen.append(path)
        os.makedirs(staging, exist_ok=True)
        with open(os.path.join(staging, "Game.exe"), "wb") as handle:
            handle.write(b"x")
        return 1

    monkeypatch.setattr(
        archive_install, "detect_archive_tool", lambda *a, **k: ("/usr/bin/7z", None)
    )
    monkeypatch.setattr(archive_install, "uncompressed_size", lambda *a, **k: 1)
    monkeypatch.setattr(archive_install, "extract_with_tool", extract)
    result = archive_install.install_archive(
        str(parts[1]),
        library_folder=str(lib),
        pattern="{title}",
        title="Game",
        delete_archive=True,
    )
    assert result["success"] is True
    assert seen == [str(parts[0])]
    assert not any(part.exists() for part in parts)
    assert len(db.get_all_games()) == 1


def test_offers_wait_for_every_part(tmp_path, monkeypatch):
    import time as _time

    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import find_download_offers

    downloads = tmp_path / "dl"
    downloads.mkdir()
    db.update_setting("downloads_folder", str(downloads))
    db.update_setting("download_detection_enabled", "true")
    game_id = db.add_game("Eternum", "/games/Eternum/0.7/Eternum.exe", version="0.7")
    db.update_game(int(game_id), {"latest_version": "0.8"})

    def put(name, size):
        path = downloads / name
        path.write_bytes(b"x" * size)
        old = _time.time() - 60
        os.utime(path, (old, old))
        return path

    first = put("Eternum-0.8.part1.rar", 100)
    put("Eternum-0.8.part2.rar", 100)
    # Same-size parts: more are probably coming.
    assert find_download_offers() == []
    put("Eternum-0.8.part3.rar.crdownload", 10)
    put("Eternum-0.8.part3.rar", 40)
    # The next part is still downloading under the browser's name.
    assert find_download_offers() == []
    (downloads / "Eternum-0.8.part3.rar.crdownload").unlink()
    offers = find_download_offers()
    assert [o["archive_path"] for o in offers] == [str(first)]


@pytest.mark.parametrize(
    ("first", "loading", "rest"),
    [
        ("Eternum-0.8.part1.rar", "", ["Eternum-0.8.part2.rar"]),
        ("Eternum-0.8.part1.rar", "Eternum-0.8.part2.rar", ["Eternum-0.8.part2.rar"]),
        ("Eternum-0.8.7z.001", "", ["Eternum-0.8.7z.002"]),
        ("Eternum-0.8.7z.001", "Eternum-0.8.7z.002", ["Eternum-0.8.7z.002"]),
        ("Eternum-0.8.rar", "Eternum-0.8.r00", ["Eternum-0.8.r00"]),
        ("Eternum-0.8.zip", "Eternum-0.8.z01", ["Eternum-0.8.z01"]),
        # Another archive that still loads says nothing about these.
        ("Eternum-0.8.zip", "Other-1.0.z01", None),
        ("Eternum-0.8.rar", "Eternum-0.7.r00", None),
    ],
)
def test_first_part_is_offered_when_the_rest_is_there(
    tmp_path, monkeypatch, first, loading, rest
):
    from core.archive_install import find_download_offers

    db = _isolated_db(tmp_path, monkeypatch)
    downloads = tmp_path / "dl"
    downloads.mkdir()
    db.update_setting("downloads_folder", str(downloads))
    db.update_setting("download_detection_enabled", "true")
    game_id = db.add_game("Eternum", "/games/Eternum/0.7/Eternum.exe", version="0.7")
    db.update_game(int(game_id), {"latest_version": "0.8"})

    def put(name, size):
        path = downloads / name
        path.write_bytes(b"x" * size)
        old = time.time() - 60
        os.utime(path, (old, old))
        return path

    archive = put(first, 100)
    # Single game files wait for the archive that is on its way.
    put("Eternum-0.8.exe", 100)
    if loading:
        put(f"{loading}.crdownload", 10)

    offers = find_download_offers()
    assert [o["archive_path"] for o in offers] == ([] if rest else [str(archive)])

    if loading:
        (downloads / f"{loading}.crdownload").unlink()
    for name in rest or []:
        put(name, 40)
    offers = find_download_offers()
    assert [o["archive_path"] for o in offers] == [str(archive)]


SPLIT_7Z_LISTING = """
7-Zip 26.05 (x64)

Scanning the drive for archives:
1 file, 2048 bytes (2 KiB)

Listing archive: G.7z.001

--
Path = G.7z.001
Type = Split
Volumes = 4
----
Path = G.7z
Size = 6400
--
Path = G.7z
Type = 7z
Physical Size = 6400

----------
Path = G
Folder = +
Size = 0

Path = G/Game.exe
Size = 6000
"""


def test_seven_zip_listing_skips_split_set_headers(monkeypatch):
    from core import archive_install

    def fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout=SPLIT_7Z_LISTING, stderr="")

    monkeypatch.setattr(archive_install.subprocess, "run", fake_run)
    assert archive_install.list_tool_entries("7z", "/x/G.7z.001") == ["G", "G/Game.exe"]
    monkeypatch.setattr(
        archive_install, "detect_archive_tool", lambda *a, **k: ("7z", None)
    )
    assert archive_install.uncompressed_size("/x/G.7z.001") == 6000


def test_seven_zip_prints_utf8_names_on_windows(monkeypatch):
    from core import archive_install

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(archive_install, "_is_windows", lambda platform=None: True)
    monkeypatch.setattr(archive_install.subprocess, "run", fake_run)
    archive_install.list_tool_entries(r"C:\Program Files\7-Zip\7z.exe", "a.7z")
    cmd, kwargs = calls[-1]
    assert cmd[1:3] == ["l", "-sccUTF-8"]
    assert kwargs["encoding"] == "utf-8" and kwargs["errors"] == "replace"
    # The windowed Windows app must not flash a terminal per 7-Zip run.
    assert kwargs["creationflags"] == archive_install.no_console_window()
    # unrar has no such switch.
    before = len(calls)
    archive_install.list_tool_entries("unrar.exe", "a.rar")
    assert all("-sccUTF-8" not in cmd for cmd, _ in calls[before:])


def _real_seven_zip():
    from core import archive_install

    tool, _error = archive_install.detect_archive_tool("x.7z")
    return tool if tool and "7z" in os.path.basename(tool).lower() else None


@pytest.mark.skipif(_real_seven_zip() is None, reason="needs 7-Zip")
def test_real_seven_zip_keeps_non_ascii_names_and_split_sets(tmp_path):
    from core import archive_install

    tool = _real_seven_zip()
    assert tool is not None
    source = tmp_path / "src" / "ゲーム"
    source.mkdir(parents=True)
    for name in ("ア.txt", "イ.txt", "café.txt"):
        (source / name).write_text("x", encoding="utf-8")
    (source / "big.bin").write_bytes(os.urandom(6000))
    single = tmp_path / "jp.7z"
    split = tmp_path / "split.7z"
    for archive, extra in ((single, []), (split, ["-v2k", "-mx0"])):
        completed = subprocess.run(
            [tool, "a", *extra, str(archive), str(source)],
            capture_output=True,
            check=False,
        )
        assert completed.returncode == 0, completed
    expected = {
        "ゲーム",
        "ゲーム/ア.txt",
        "ゲーム/イ.txt",
        "ゲーム/café.txt",
        "ゲーム/big.bin",
    }
    for archive in (single, tmp_path / "split.7z.001"):
        entries = archive_install.list_tool_entries(tool, str(archive))
        assert {entry.replace("\\", "/") for entry in entries} == expected
        out = tmp_path / f"out-{archive.name}"
        assert archive_install.extract_with_tool(tool, str(archive), str(out)) == 5
        assert (out / "ゲーム" / "イ.txt").read_text(encoding="utf-8") == "x"


def test_update_explains_a_folder_windows_keeps_in_use(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core import archive_install

    lib = tmp_path / "lib"
    dest = lib / "Game"
    dest.mkdir(parents=True)
    old_exe = dest / "Game.exe"
    old_exe.write_text("old")
    game_id = db.add_game("Game", str(old_exe), version="1.0")
    assert game_id is not None
    archive = tmp_path / "Game-2.0.zip"
    _write_game_zip(archive, {"Game.exe": b"new"})
    real_rename = os.rename

    def rename(src, dst):
        if os.path.abspath(src) == str(dest):
            error = PermissionError(32, "The process cannot access the file")
            error.winerror = 32  # pyright: ignore[reportAttributeAccessIssue]
            raise error
        real_rename(src, dst)

    monkeypatch.setattr(archive_install.os, "rename", rename)
    with pytest.raises(
        archive_install.ArchiveInstallError, match="is in use. Close the game"
    ):
        archive_install.install_archive(
            str(archive),
            library_folder=str(lib),
            pattern="{title}",
            title="Game",
            version="2.0",
            game_id=int(game_id),
        )
    assert old_exe.read_text() == "old"
    assert [p.name for p in lib.iterdir()] == ["Game"]


def test_windows_path_length_failure_gets_a_clear_message(monkeypatch):
    from core import archive_install

    monkeypatch.setattr(archive_install, "_is_windows", lambda platform=None: True)
    long_name = "C:\\Library\\" + "x" * 250
    message = archive_install._windows_long_path_error(
        FileNotFoundError(3, "missing", long_name)
    )
    assert "longer than Windows allows" in message
    assert (
        archive_install._windows_long_path_error(
            FileNotFoundError(3, "missing", "C:\\a")
        )
        == ""
    )
    assert (
        archive_install._long_path_safe("C:\\Library\\Game")
        == "\\\\?\\C:\\Library\\Game"
    )
    monkeypatch.setattr(archive_install, "_is_windows", lambda platform=None: False)
    assert (
        archive_install._windows_long_path_error(
            FileNotFoundError(3, "missing", long_name)
        )
        == ""
    )


def test_old_seven_zip_without_the_utf8_switch_still_lists(monkeypatch):
    from core import archive_install

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        if "-sccUTF-8" in cmd:
            return subprocess.CompletedProcess(
                cmd, 7, stdout="", stderr="Unsupported switch"
            )
        return subprocess.CompletedProcess(
            cmd, 0, stdout="Path = Game.exe\n", stderr=""
        )

    tool = r"C:\Old 7-Zip\7z.exe"
    monkeypatch.setattr(archive_install, "_is_windows", lambda platform=None: True)
    monkeypatch.setattr(archive_install.subprocess, "run", fake_run)
    monkeypatch.setattr(archive_install, "_NO_UTF8_SWITCH", set())
    assert archive_install.list_tool_entries(tool, "a.7z") == ["Game.exe"]
    assert "-sccUTF-8" in calls[0] and "-sccUTF-8" not in calls[1]
    # Later runs skip the switch straight away.
    calls.clear()
    assert archive_install.list_tool_entries(tool, "a.7z") == ["Game.exe"]
    assert len(calls) == 1 and "-sccUTF-8" not in calls[0]


def _ddb_game(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    lib = tmp_path / "lib"
    dest = lib / "DDB"
    dest.mkdir(parents=True)
    (dest / "Game.exe").write_text("old")
    (dest / "save.sav").write_text("save")
    game_id = db.add_game("DDB", str(dest / "Game.exe"), version="1.0")
    assert game_id is not None
    return db, lib, dest, int(game_id)


def test_list_launch_candidates_filters_and_limits(tmp_path):
    from core.archive_install import list_launch_candidates

    (tmp_path / "DDB").mkdir()
    (tmp_path / "DDB" / "Game.exe").write_text("x")
    (tmp_path / "DDB" / "unins000.exe").write_text("x")
    (tmp_path / "DDB" / "notes.txt").write_text("x")
    (tmp_path / "a" / "b" / "c" / "d" / "e").mkdir(parents=True)
    (tmp_path / "a" / "b" / "c" / "d" / "e" / "Deep.exe").write_text("x")
    assert list_launch_candidates(str(tmp_path)) == ["DDB/Game.exe"]
    for index in range(60):
        (tmp_path / f"run{index:02d}.sh").write_text("x")
    assert len(list_launch_candidates(str(tmp_path))) == 50


def test_list_launch_candidates_keeps_updater_scripts(tmp_path):
    from core.archive_install import list_launch_candidates

    (tmp_path / "Game.exe").write_text("x")
    (tmp_path / "Game Update_linux.sh").write_text("#!/bin/sh\n")
    assert list_launch_candidates(str(tmp_path)) == [
        "Game Update_linux.sh",
        "Game.exe",
    ]


def test_update_picks_exe_over_updater_script_when_previous_relpath_is_gone(
    tmp_path, monkeypatch
):
    import core.game_scan as game_scan
    from core.archive_install import install_archive

    monkeypatch.setattr(game_scan, "is_linux", lambda: True)
    db = _isolated_db(tmp_path, monkeypatch)
    lib = tmp_path / "lib"
    pattern = "{title}/{version}"
    old_root = lib / "Sample" / "1.0"
    old_exe = old_root / "Old" / "Game.exe"
    old_exe.parent.mkdir(parents=True)
    old_exe.write_bytes(b"old")
    game_id = db.add_game("Sample", str(old_exe), version="1.0")
    assert game_id is not None

    archive = tmp_path / "Sample-2.0.zip"
    _write_game_zip(
        archive,
        {
            "Game.exe": b"new",
            "Game Update_linux.sh": b"#!/bin/sh\n",
        },
    )
    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern=pattern,
        title="Sample",
        version="2.0",
        game_id=int(game_id),
        remove_old=True,
    )

    expected_exe = str(lib / "Sample" / "2.0" / "Game.exe")
    assert result["success"] is True, result
    assert result["exe_path"] == expected_exe
    assert db.get_all_games()[0]["exe_path"] == expected_exe


def test_update_without_pick_lists_candidates_and_changes_nothing(
    tmp_path, monkeypatch
):
    from core.archive_install import NoLauncherChosenError, install_archive

    db, lib, dest, game_id = _ddb_game(tmp_path, monkeypatch)
    archive = tmp_path / "DDB-2.0.zip"
    # Two game folders and no title match: no automatic pick.
    _write_game_zip(archive, {"PC/DDB/Game.exe": b"n", "Mac/DDB/Game.exe": b"m"})
    before = db.get_all_games()[0]["exe_path"]
    with pytest.raises(NoLauncherChosenError) as info:
        install_archive(
            str(archive),
            library_folder=str(lib),
            pattern="{title}",
            title="Other",
            version="2.0",
            game_id=game_id,
        )
    assert sorted(info.value.candidates) == ["Mac/DDB/Game.exe", "PC/DDB/Game.exe"]
    assert db.get_all_games()[0]["exe_path"] == before
    assert (dest / "Game.exe").read_text() == "old"
    assert sorted(p.name for p in lib.iterdir()) == ["DDB"]


def test_update_with_chosen_exe_relpath_completes(tmp_path, monkeypatch):
    from core.archive_install import install_archive

    db, lib, dest, game_id = _ddb_game(tmp_path, monkeypatch)
    archive = tmp_path / "DDB-2.0.zip"
    _write_game_zip(archive, {"PC/DDB/Game.exe": b"n", "Mac/DDB/Game.exe": b"m"})
    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}",
        title="Other",
        version="2.0",
        game_id=game_id,
        exe_relpath="PC/DDB/Game.exe",
        remove_old=True,
    )
    assert result["success"] is True, result
    assert result["exe_path"] == str(lib / "Other" / "PC" / "DDB" / "Game.exe")
    assert db.get_all_games()[0]["exe_path"] == result["exe_path"]


@pytest.mark.parametrize(
    "bad", ["/etc/passwd", "../x.exe", "a/../../x.exe", "missing.exe", "C:/x.exe", "PC"]
)
def test_update_rejects_invalid_exe_relpath(tmp_path, monkeypatch, bad):
    from core.archive_install import install_archive

    db, lib, dest, game_id = _ddb_game(tmp_path, monkeypatch)
    archive = tmp_path / "DDB-2.0.zip"
    _write_game_zip(archive, {"PC/DDB/Game.exe": b"n", "Mac/DDB/Game.exe": b"m"})
    with pytest.raises(ArchiveInstallError):
        install_archive(
            str(archive),
            library_folder=str(lib),
            pattern="{title}",
            title="Other",
            version="2.0",
            game_id=game_id,
            exe_relpath=bad,
        )
    assert (dest / "Game.exe").read_text() == "old"


def test_update_archive_without_launch_file_changes_nothing(tmp_path, monkeypatch):
    from core.archive_install import NoLauncherChosenError, install_archive

    db, lib, dest, game_id = _ddb_game(tmp_path, monkeypatch)
    archive = tmp_path / "DDB-2.0.zip"
    _write_game_zip(archive, {"readme.txt": b"x"})
    with pytest.raises(ArchiveInstallError, match="No launchable file") as info:
        install_archive(
            str(archive),
            library_folder=str(lib),
            pattern="{title}",
            title="DDB",
            version="2.0",
            game_id=game_id,
        )
    assert not isinstance(info.value, NoLauncherChosenError)
    assert (dest / "Game.exe").read_text() == "old"


def test_update_season_layout_refuses_without_changes(tmp_path, monkeypatch):
    from core.archive_install import install_archive

    db = _isolated_db(tmp_path, monkeypatch)
    lib = tmp_path / "lib"
    root = lib / "[Dev] Title"
    (root / "Season 1").mkdir(parents=True)
    (root / "Season 2").mkdir()
    (root / "Season 1" / "game.sh").write_text("s1")
    (root / "Season 2" / "game.sh").write_text("s2")
    game_id = db.add_game("Title", str(root / "Season 1" / "game.sh"), version="1")
    assert game_id is not None
    assert db.add_game_launch_target(
        int(game_id), "Season 2", str(root / "Season 2" / "game.sh")
    )
    archive = tmp_path / "Title-2.zip"
    _write_game_zip(archive, {"game.sh": b"new", "data.bin": b"x"})
    with pytest.raises(ArchiveInstallError, match="destination folder already exists"):
        install_archive(
            str(archive),
            library_folder=str(lib),
            pattern="[{creator}] {title}",
            title="Title",
            creator="Dev",
            version="2",
            game_id=int(game_id),
        )
    assert (root / "Season 1" / "game.sh").read_text() == "s1"
    assert (root / "Season 2" / "game.sh").read_text() == "s2"
    assert sorted(p.name for p in lib.iterdir()) == ["[Dev] Title"]
    assert db.get_all_games()[0]["exe_path"] == str(root / "Season 1" / "game.sh")
    targets = db.list_game_launch_targets(int(game_id))
    assert [t["exe_path"] for t in targets] == [str(root / "Season 2" / "game.sh")]


def test_update_missing_sibling_target_points_at_backup(tmp_path, monkeypatch):
    from core.archive_install import install_archive

    db = _isolated_db(tmp_path, monkeypatch)
    lib = tmp_path / "lib"
    dest = lib / "Title"
    (dest / "Ep2").mkdir(parents=True)
    (dest / "Game.sh").write_text("old")
    (dest / "Ep2" / "Game.sh").write_text("ep2")
    game_id = db.add_game("Title", str(dest / "Game.sh"), version="1")
    assert game_id is not None
    assert db.add_game_launch_target(int(game_id), "Ep2", str(dest / "Ep2" / "Game.sh"))
    archive = tmp_path / "Title-2.zip"
    _write_game_zip(archive, {"Game.sh": b"new", "data.bin": b"x"})
    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}",
        title="Title",
        version="2",
        game_id=int(game_id),
        remove_old=True,
    )
    assert result["success"] is True, result
    backups = [p for p in lib.iterdir() if ".wlib-old-" in p.name]
    assert len(backups) == 1
    ep2 = db.list_game_launch_targets(int(game_id))[0]
    assert ep2["exe_path"] == str(backups[0] / "Ep2" / "Game.sh")
    assert os.path.isfile(str(ep2["exe_path"]))
    unmoved = cast(list[dict[str, object]], result["unmoved_targets"])
    assert [t["label"] for t in unmoved] == ["Ep2"]
    assert unmoved[0]["backup_folder"] == str(backups[0])
    assert result["removed_old"] is False
    assert "Ep2" in str(result["kept_old_folder_reason"])


def test_update_keeps_default_target_label_and_names_it_in_results(
    tmp_path, monkeypatch
):
    from core.archive_install import install_archive

    db = _isolated_db(tmp_path, monkeypatch)
    lib = tmp_path / "lib"
    root = lib / "Title"
    (root / "S1").mkdir(parents=True)
    (root / "S2").mkdir()
    (root / "S1" / "Game.sh").write_text("s1")
    (root / "S2" / "Game.sh").write_text("s2")
    game_id = db.add_game("Title", str(root / "S1" / "Game.sh"), version="1")
    assert game_id is not None
    db.update_game(int(game_id), {"default_target_label": "Season 1"})
    assert db.add_game_launch_target(
        int(game_id), "Season 2", str(root / "S2" / "Game.sh")
    )
    target_id = db.list_game_launch_targets(int(game_id))[0]["id"]
    archive = tmp_path / "Title-2.zip"
    _write_game_zip(archive, {"Game.sh": b"new"})
    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="Title",
        version="2",
        game_id=int(game_id),
        target_id=target_id,
        remove_old=False,
    )
    assert result["success"] is True, result
    game = db.get_all_games()[0]
    assert game["default_target_label"] == "Season 1"
    # The renamed default (outside the replaced folder) is never labelled "Default".
    assert "Default" not in [
        t.get("label") for t in cast(list[dict[str, object]], result["unmoved_targets"])
    ]


@pytest.mark.parametrize(
    ("holds", "reason"),
    [
        ("library", "contains a library folder"),
        ("downloads", "contains the Downloads folder"),
        ("home", "contains your home folder"),
    ],
)
def test_parent_of_protected_folder_cannot_be_removed(
    tmp_path, monkeypatch, holds, reason
):
    from core.archive_install import can_remove_old_folder

    games = tmp_path / "Games"
    exe = games / "Foo.sh"
    games.mkdir()
    exe.write_text("#!/bin/sh\n")
    library = tmp_path / "Lib"
    downloads = tmp_path / "Downloads"
    home = tmp_path / "home"
    if holds == "library":
        library = games / "Library"
    elif holds == "downloads":
        downloads = games / "Downloads"
    else:
        home = games / "me"
    for folder in (library, downloads, home):
        folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv(
        "USERPROFILE", str(home)
    )  # expanduser("~") reads this on Windows
    guard = can_remove_old_folder(
        str(games), "", [str(library)], str(downloads), [], str(exe)
    )
    assert guard["removable"] is False
    assert reason in str(guard["reason"])


def test_copy_tree_stops_at_a_folder_it_cannot_read(tmp_path):
    from core.archive_install import copy_tree_parallel

    if os.name != "posix" or os.geteuid() == 0:
        pytest.skip("needs a non-root POSIX user")
    src = tmp_path / "src"
    locked = src / "locked"
    locked.mkdir(parents=True)
    (locked / "save.dat").write_bytes(b"x")
    dst = tmp_path / "dst"
    dst.mkdir()
    locked.chmod(0)
    try:
        with pytest.raises(PermissionError):
            _ = copy_tree_parallel(str(src), str(dst), 1)
    finally:
        locked.chmod(0o755)


def test_scratch_copy_honours_cancel(tmp_path, monkeypatch):
    import core.archive_install as ai

    monkeypatch.setattr(ai, "_scratch_parent", lambda: str(tmp_path / "scratch"))
    archive = tmp_path / "a.7z"
    archive.write_bytes(b"x")
    staging = tmp_path / "staging"
    staging.mkdir()
    cancel = threading.Event()

    def fake_extract(_tool, _archive, dest, _cancel, *, password=""):
        for i in range(3):
            (Path(dest) / f"f{i}").write_bytes(b"x")
        return 0

    real_copy = ai.copy_tree_parallel

    def copy_then_cancel(src, dst, workers, cancel_arg=None, on_bytes=None, **kwargs):
        assert cancel_arg is cancel
        cancel.set()
        return real_copy(src, dst, workers, cancel_arg, on_bytes, **kwargs)

    monkeypatch.setattr(ai, "extract_with_tool", fake_extract)
    monkeypatch.setattr(ai, "copy_tree_parallel", copy_then_cancel)
    with pytest.raises(ai.InstallCancelled):
        ai._extract_tool_via_local_scratch(
            lambda dest, _stop: ai.extract_with_tool("7z", str(archive), dest, cancel),
            str(archive),
            str(staging),
            1,
            10,
            cancel,
        )
    assert list(staging.iterdir()) == []


@pytest.mark.parametrize("in_place", [True, False])
def test_failed_game_row_update_restores_the_launch_target(
    tmp_path, monkeypatch, in_place
):
    import sqlite3

    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    lib = tmp_path / "lib"
    old = lib / "Title" if in_place else tmp_path / "old"
    old.mkdir(parents=True)
    (old / "Game.exe").write_bytes(b"old")
    (old / "Old.exe").write_bytes(b"old alt")
    gid = db.add_game("Title", str(old / "Game.exe"))
    target = db.add_game_launch_target(gid, "Alt", str(old / "Old.exe"))
    archive = tmp_path / "update.zip"
    _write_game_zip(archive, {"New.exe": b"new"})

    def locked(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(db, "update_game", locked)
    with pytest.raises((ArchiveInstallError, sqlite3.OperationalError)):
        install_archive(
            str(archive),
            library_folder=str(lib),
            pattern="{title}",
            title="Title",
            version="2.0",
            game_id=gid,
            target_id=target["id"],
            exe_relpath="New.exe",
        )
    targets = db.list_game_launch_targets(gid)
    assert [t["exe_path"] for t in targets] == [str(old / "Old.exe")]
    assert (old / "Old.exe").read_bytes() == b"old alt"


def _zip_with_unicode_path_field(archive, name: str, stored: bytes) -> None:
    """Write one entry stored as `stored` bytes without the UTF-8 flag, plus an
    Info-ZIP Unicode Path extra field (0x7075) that holds the real `name`."""
    import struct

    placeholder = "p" * len(stored)
    field = struct.pack("<BL", 1, zlib.crc32(stored)) + name.encode("utf-8")
    info = zipfile.ZipInfo(placeholder)
    info.extra = struct.pack("<HH", 0x7075, len(field)) + field
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(info, b"data")
    archive.write_bytes(archive.read_bytes().replace(placeholder.encode(), stored))


def test_extract_zip_uses_unicode_path_field_with_non_cp437_letters(tmp_path):
    # A Turkish letter (ı) is not in cp437. zipfile returns it from the
    # Unicode Path field; encoding that name back to cp437 used to fail with
    # "'charmap' codec can't encode character 'ı'".
    archive = tmp_path / "tr.zip"
    name = "Game/www/img/Kılıç.png"
    _zip_with_unicode_path_field(archive, name, name.encode("utf-8"))
    staging = tmp_path / "out"
    assert extract_zip(str(archive), str(staging)) == 1
    assert (staging / "Game" / "www" / "img" / "Kılıç.png").read_bytes() == b"data"


def test_extract_zip_does_not_decode_unicode_path_name_again(tmp_path):
    # "é" is in cp437. The name from the Unicode Path field is already right
    # and must not be decoded a second time as cp932.
    archive = tmp_path / "fr.zip"
    name = "Caféine/save.txt"
    _zip_with_unicode_path_field(archive, name, name.encode("cp1252"))
    staging = tmp_path / "out"
    assert extract_zip(str(archive), str(staging)) == 1
    assert (staging / "Caféine" / "save.txt").read_bytes() == b"data"


# --- tar archives -----------------------------------------------------------

import io as _io  # noqa: E402
import tarfile as _tarfile  # noqa: E402

_TAR_MODES = {".tar": "w", ".tar.gz": "w:gz", ".tar.bz2": "w:bz2", ".tar.xz": "w:xz"}


def _tar_entry(tf, name, data=b"", *, mode=0o644, kind=None, linkname=""):
    info = _tarfile.TarInfo(name)
    info.mode = mode
    if kind is not None:
        info.type = kind
        info.linkname = linkname
        tf.addfile(info)
        return
    if name.endswith("/"):
        info.type = _tarfile.DIRTYPE
        info.mode = 0o755
        tf.addfile(info)
        return
    info.size = len(data)
    tf.addfile(info, _io.BytesIO(data))


def _write_tar(path, entries, compression=".tar"):
    """entries: list of (name, data) or (name, data, kwargs)."""
    with _tarfile.open(str(path), _TAR_MODES[compression]) as tf:
        for entry in entries:
            name, data, *rest = entry
            _tar_entry(tf, name, data, **(rest[0] if rest else {}))
    return path


def test_archive_format_and_stem_for_tar(tmp_path):
    from core.archive_install import archive_format, archive_stem
    from core.game_scan import guess_title_and_version

    assert archive_format("Eternum-0.8-linux.tar.bz2") == "tar"
    assert archive_format("Eternum-0.8-linux.TGZ") == "tar"
    assert archive_format("Eternum-0.8-linux.txz") == "tar"
    assert archive_format("Eternum-0.8-linux.bz2") == ""
    assert archive_format("Eternum-0.8.zip") == "zip"
    assert archive_format("Eternum-0.8.part1.rar") == "rar"
    assert archive_format("Eternum-0.8.7z.001") == "7z"
    assert archive_stem("Eternum-0.8-linux.tar.bz2") == "Eternum-0.8-linux"
    assert archive_stem("/dl/Eternum-0.8-linux.tar.gz") == "Eternum-0.8-linux"
    assert archive_stem("Eternum-0.8.7z.001") == "Eternum-0.8"
    title, version = guess_title_and_version(archive_stem("Eternum-0.8-linux.tar.gz"))
    assert title == "Eternum"
    assert ".tar" not in title and ".tar" not in version
    assert "0.8" in version


def test_detect_archive_tool_needs_no_tool_for_tar(monkeypatch):
    import core.archive_install as ai

    def no_lookup(_name):
        raise AssertionError("no tool lookup for a tarball")

    monkeypatch.setattr(ai, "host_which", no_lookup)
    monkeypatch.setattr(ai, "_windows_7zip", lambda: no_lookup("7z"))
    for name in ("Game.tar", "Game.tar.gz", "Game.tar.bz2", "Game.tar.xz", "Game.tgz"):
        assert detect_archive_tool(name) == (None, None)


@pytest.mark.parametrize("compression", [".tar", ".tar.gz", ".tar.bz2", ".tar.xz"])
def test_extract_tar_formats(tmp_path, compression):
    from core.archive_install import extract_tar

    archive = _write_tar(
        tmp_path / f"Game{compression}",
        [
            ("Game/", b""),
            ("Game/game/script.rpy", b"label start:"),
            ("Game/readme.txt", b"hi"),
        ],
        compression,
    )
    staging = tmp_path / "staging"
    assert extract_tar(str(archive), str(staging)) == 3
    assert (staging / "Game" / "game" / "script.rpy").read_bytes() == b"label start:"
    assert (staging / "Game" / "readme.txt").read_bytes() == b"hi"


def test_extract_tar_accepts_dot_root_entry(tmp_path):
    """`tar -C dir .` stores the root as "./" and every name under "./"."""
    from core.archive_install import extract_tar

    archive = _write_tar(
        tmp_path / "Game-1.0-linux.tar.bz2",
        [("./", b""), ("./Game/", b""), ("./Game/Game.sh", b"#!/bin/sh\n")],
        ".tar.bz2",
    )
    staging = tmp_path / "staging"
    assert extract_tar(str(archive), str(staging)) == 2
    assert os.listdir(staging) == ["Game"]
    assert (staging / "Game" / "Game.sh").read_bytes() == b"#!/bin/sh\n"


def test_extract_tar_reads_compression_from_content(tmp_path):
    from core.archive_install import extract_tar

    bz2_data = _write_tar(tmp_path / "real.tar.bz2", [("a.txt", b"bz2")], ".tar.bz2")
    misnamed = tmp_path / "Game-1.0.tar.gz"
    bz2_data.rename(misnamed)
    staging = tmp_path / "staging"
    _ = extract_tar(str(misnamed), str(staging))
    assert (staging / "a.txt").read_bytes() == b"bz2"


def test_extract_tar_corrupt_archive_reports_failure(tmp_path):
    from core.archive_install import extract_tar

    archive = tmp_path / "Game.tar.gz"
    archive.write_bytes(b"\x1f\x8b" + os.urandom(200))
    with pytest.raises(ArchiveInstallError, match="Extraction failed"):
        _ = extract_tar(str(archive), str(tmp_path / "staging"))


def test_extract_tar_disk_full_reports_free_space(tmp_path, monkeypatch):
    import errno

    from core.archive_install import extract_tar

    archive = _write_tar(tmp_path / "Game.tar.xz", [("a.txt", b"x")], ".tar.xz")

    def full(*_a, **_k):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(_tarfile.TarFile, "extract", full)
    with pytest.raises(ArchiveInstallError, match="Not enough free space"):
        _ = extract_tar(str(archive), str(tmp_path / "staging"))


@pytest.mark.parametrize(
    "entries",
    [
        [("ok.txt", b"x"), ("../evil.txt", b"x")],
        [("/tmp/wlib-abs-evil.txt", b"x")],
        [("Game/data", b"", {"kind": _tarfile.SYMTYPE, "linkname": "/home"})],
        [("Game/data", b"", {"kind": _tarfile.SYMTYPE, "linkname": "../../outside"})],
        [("Game/a.txt", b"", {"kind": _tarfile.LNKTYPE, "linkname": "../outside.txt"})],
        [("Game/a.txt", b"", {"kind": _tarfile.LNKTYPE, "linkname": "/etc/passwd"})],
        [
            (
                "Game/a.txt",
                b"",
                {"kind": _tarfile.LNKTYPE, "linkname": "Game/missing.txt"},
            )
        ],
        [("Game/tty", b"", {"kind": _tarfile.CHRTYPE})],
        [("Game/disk", b"", {"kind": _tarfile.BLKTYPE})],
        [("Game/pipe", b"", {"kind": _tarfile.FIFOTYPE})],
        [("Game/a.txt", b"one"), ("Game/a.txt", b"two")],
    ],
    ids=[
        "dotdot",
        "absolute",
        "symlink-home",
        "symlink-up",
        "hardlink-up",
        "hardlink-abs",
        "hardlink-missing",
        "chardev",
        "blockdev",
        "fifo",
        "duplicate",
    ],
)
def test_extract_tar_rejects_unsafe_entries(tmp_path, entries):
    from core.archive_install import extract_tar

    work = tmp_path / "work"
    work.mkdir()
    archive = _write_tar(work / "Game.tar.gz", entries, ".tar.gz")
    staging = work / "staging"
    before = set(os.listdir(tmp_path))
    with pytest.raises(ArchiveSafetyError):
        _ = extract_tar(str(archive), str(staging))
    assert set(os.listdir(tmp_path)) == before
    assert not (tmp_path / "outside").exists()
    assert not (work / "evil.txt").exists()
    assert not os.path.exists("/tmp/wlib-abs-evil.txt")


def test_extract_tar_keeps_hard_link_to_earlier_member(tmp_path):
    from core.archive_install import extract_tar

    archive = _write_tar(
        tmp_path / "Game.tar",
        [
            ("Game/a.txt", b"data"),
            ("Game/b.txt", b"", {"kind": _tarfile.LNKTYPE, "linkname": "Game/a.txt"}),
            ("Game/c", b"", {"kind": _tarfile.SYMTYPE, "linkname": "a.txt"}),
        ],
    )
    staging = tmp_path / "staging"
    _ = extract_tar(str(archive), str(staging))
    assert (staging / "Game" / "b.txt").read_bytes() == b"data"
    assert (staging / "Game" / "c").read_bytes() == b"data"


def test_extract_tar_rejects_case_collisions_on_windows(tmp_path, monkeypatch):
    import core.archive_install as ai

    monkeypatch.setattr(ai, "_is_windows", lambda platform=None: False)
    archive = _write_tar(
        tmp_path / "Game.tar", [("Game/Game.exe", b"1"), ("Game/game.exe", b"2")]
    )
    # Both names are distinct files on Linux.
    _ = ai.extract_tar(str(archive), str(tmp_path / "linux"))
    monkeypatch.setattr(ai, "_is_windows", lambda platform=None: True)
    with pytest.raises(ArchiveSafetyError):
        _ = ai.extract_tar(str(archive), str(tmp_path / "windows"))


@pytest.mark.skipif(sys.platform == "win32", reason="Unix modes")
def test_extract_tar_keeps_modes_and_clears_unsafe_bits(tmp_path):
    from core.archive_install import extract_tar

    archive = _write_tar(
        tmp_path / "Game.tar.bz2",
        [
            ("Game/Game.sh", b"#!/bin/sh\n", {"mode": 0o755}),
            ("Game/suid", b"x", {"mode": 0o4755}),
            ("Game/shared.txt", b"x", {"mode": 0o666}),
        ],
        ".tar.bz2",
    )
    staging = tmp_path / "staging"
    _ = extract_tar(str(archive), str(staging))
    assert stat.S_IMODE(os.stat(staging / "Game" / "Game.sh").st_mode) == 0o755
    assert stat.S_IMODE(os.stat(staging / "Game" / "suid").st_mode) == 0o755
    assert stat.S_IMODE(os.stat(staging / "Game" / "shared.txt").st_mode) == 0o644


def test_extract_tar_reports_progress_up_to_archive_size(tmp_path):
    from core.archive_install import extract_tar

    archive = _write_tar(
        tmp_path / "Game.tar.gz",
        [(f"Game/f{i}.bin", os.urandom(200_000)) for i in range(10)],
        ".tar.gz",
    )
    size = os.path.getsize(archive)
    reports: list[tuple[int, int]] = []
    _ = extract_tar(
        str(archive),
        str(tmp_path / "staging"),
        progress=lambda d, t: reports.append((d, t)),
    )
    assert reports
    done = [d for d, _t in reports]
    assert done == sorted(done)
    assert all(t == size for _d, t in reports)
    assert reports[-1] == (size, size)


def test_extract_tar_cancel_stops_inside_a_large_member(tmp_path):
    from core.archive_install import InstallCancelled, extract_tar

    big = 8 * 1024 * 1024
    archive = _write_tar(tmp_path / "Game.tar", [("Game/archive.rpa", os.urandom(big))])
    cancel = threading.Event()
    staging = tmp_path / "staging"
    with pytest.raises(InstallCancelled):
        _ = extract_tar(
            str(archive),
            str(staging),
            progress=lambda _d, _t: cancel.set(),
            cancel=cancel,
        )
    partial = staging / "Game" / "archive.rpa"
    assert not partial.exists() or partial.stat().st_size < big


def test_extract_tar_reports_missing_codec(tmp_path, monkeypatch):
    from core.archive_install import extract_tar

    archive = _write_tar(tmp_path / "Game.tar.bz2", [("a.txt", b"x")], ".tar.bz2")
    monkeypatch.setitem(sys.modules, "bz2", None)
    with pytest.raises(ArchiveInstallError, match=r"cannot read \.tar\.bz2 archives"):
        _ = extract_tar(str(archive), str(tmp_path / "staging"))


def test_install_tar_reports_missing_codec_before_staging(tmp_path, monkeypatch):
    _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    archive = _write_tar(tmp_path / "Game-1.0.tar.xz", [("a.txt", b"x")], ".tar.xz")
    monkeypatch.setitem(sys.modules, "lzma", None)
    lib = tmp_path / "lib"
    with pytest.raises(ArchiveInstallError, match=r"cannot read \.tar\.xz archives"):
        _ = install_archive(
            str(archive), library_folder=str(lib), pattern="{title}", title="Game"
        )
    assert not lib.exists() or not any(lib.iterdir())


def test_uncompressed_size_for_tar(tmp_path):
    from core.archive_install import uncompressed_size

    plain = _write_tar(
        tmp_path / "Game.tar", [("a.bin", b"x" * 1000), ("b.bin", b"y" * 500)]
    )
    assert uncompressed_size(str(plain)) == 1500
    packed = _write_tar(tmp_path / "Game.tar.gz", [("a.bin", b"x" * 1000)], ".tar.gz")
    assert uncompressed_size(str(packed)) is None


def test_compressed_tar_needs_its_own_size_free(tmp_path, monkeypatch):
    import types

    import core.archive_install as ai

    _isolated_db(tmp_path, monkeypatch)
    archive = _write_tar(
        tmp_path / "Game-1.0.tar.bz2", [("Game/Game.sh", os.urandom(3000))], ".tar.bz2"
    )
    size = os.path.getsize(archive)
    monkeypatch.setattr(
        ai.shutil,
        "disk_usage",
        lambda _p: types.SimpleNamespace(total=size * 10, used=0, free=size * 2 // 3),
    )
    called = []
    monkeypatch.setattr(ai, "extract_tar", lambda *a, **k: called.append(a))
    lib = tmp_path / "lib"
    with pytest.raises(ArchiveInstallError, match="Not enough free space"):
        _ = ai.install_archive(
            str(archive), library_folder=str(lib), pattern="{title}", title="Game"
        )
    assert called == []
    assert not any(name.startswith(ai.STAGING_PREFIX) for name in os.listdir(lib))


@pytest.mark.skipif(sys.platform == "win32", reason="Unix modes")
def test_install_new_game_from_tar_bz2(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    archive = _write_tar(
        tmp_path / "Eternum-0.8-linux.tar.bz2",
        [
            ("Eternum-0.8-linux/", b""),
            ("Eternum-0.8-linux/Eternum.sh", b"#!/bin/sh\n", {"mode": 0o755}),
            ("Eternum-0.8-linux/game/script.rpy", b"label start:"),
        ],
        ".tar.bz2",
    )
    lib = tmp_path / "lib"
    progress: list[tuple[int, int]] = []
    result = install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="Eternum",
        version="0.8",
        bytes_cb=lambda d, t: progress.append((d, t)),
    )
    exe = lib / "Eternum" / "0.8" / "Eternum.sh"
    assert result["exe_path"] == str(exe)
    assert os.access(exe, os.X_OK)
    assert (lib / "Eternum" / "0.8" / "game" / "script.rpy").is_file()
    assert progress and progress[-1][1] == os.path.getsize(archive)
    assert db.get_all_games()[0]["version"] == "0.8"


@pytest.mark.skipif(sys.platform == "win32", reason="Unix modes")
def test_update_from_tar_gz_carries_renpy_saves(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    lib = tmp_path / "lib"

    def install(version, game_id=None):
        archive = _write_tar(
            tmp_path / f"Game-{version}-linux.tar.gz",
            [
                (f"Game-{version}-linux/Game.sh", b"#!/bin/sh\n", {"mode": 0o755}),
                (f"Game-{version}-linux/game/script.rpy", version.encode()),
            ],
            ".tar.gz",
        )
        return install_archive(
            str(archive),
            library_folder=str(lib),
            pattern="{title}/{version}",
            title="Game",
            version=version,
            game_id=game_id,
        )

    first = install("1.0")
    old = lib / "Game" / "1.0"
    (old / "game" / "saves").mkdir()
    (old / "game" / "saves" / "1-1-LT1.save").write_text("slot")
    result = install("2.0", int(str(first["game_id"])))
    new = lib / "Game" / "2.0"
    assert result["exe_path"] == str(new / "Game.sh")
    assert (new / "game" / "saves" / "1-1-LT1.save").read_text() == "slot"
    assert (new / "game" / "script.rpy").read_bytes() == b"2.0"
    assert db.get_all_games()[0]["version"] == "2.0"


def test_find_download_offers_includes_tarballs(tmp_path, monkeypatch):
    import time as _time

    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import find_download_offers

    downloads = tmp_path / "dl"
    downloads.mkdir()
    db.update_setting("downloads_folder", str(downloads))
    db.update_setting("download_detection_enabled", "true")
    game_id = db.add_game("Eternum", "/games/Eternum/0.7/Eternum.sh", version="0.7")
    assert game_id is not None
    db.update_game(int(game_id), {"latest_version": "0.8"})
    old = _time.time() - 60
    for name in (
        "Eternum-0.8-linux.tar.bz2",
        "Eternum-0.8-linux.tar.bz2.crdownload",
        "Eternum-0.8.bz2",
    ):
        path = downloads / name
        path.write_bytes(b"x" * 16)
        os.utime(path, (old, old))
    offers = find_download_offers()
    assert [o["archive_path"] for o in offers] == [
        str(downloads / "Eternum-0.8-linux.tar.bz2")
    ]
    assert offers[0]["archive_version"] and ".tar" not in str(
        offers[0]["archive_version"]
    )
    assert offers[0]["guessed_title"] == "Eternum"


def test_archive_install_ownership_transitions_and_cancellation(tmp_path, monkeypatch):
    import threading
    import zipfile
    from core.archive_install import InstallCancelled, install_archive

    db = _isolated_db(tmp_path, monkeypatch)
    library = tmp_path / "lib"
    library.mkdir()
    db.update_setting("library_folder", str(library))

    archive = tmp_path / "Demo-1.0.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("Demo/game.exe", b"MZ")

    wish_id = db.add_game("Wish Demo", "", ownership="wishlist")
    unknown_id = db.add_game("Unknown Demo", "", ownership="unknown")
    assert wish_id is not None and unknown_id is not None

    # Cancelled setup leaves both wishlist and unknown unchanged.
    cancelled = threading.Event()
    cancelled.set()
    for gid, expected in ((wish_id, "wishlist"), (unknown_id, "unknown")):
        with pytest.raises(InstallCancelled):
            install_archive(
                str(archive),
                library_folder=str(library),
                pattern="{title}/{version}",
                title="Demo",
                version="1.0",
                game_id=gid,
                cancel=cancelled,
            )
        row = db.get_game(gid)
        assert row is not None
        assert row["ownership"] == expected
        assert row["exe_path"] == ""

    # Successful setup of a wish defaults to Owned.
    install_archive(
        str(archive),
        library_folder=str(library),
        pattern="{title}/{version}",
        title="Wish Demo",
        version="1.0",
        game_id=wish_id,
    )
    wish_row = db.get_game(wish_id)
    assert wish_row is not None
    assert wish_row["ownership"] == "owned"
    assert str(wish_row["exe_path"]).strip() != ""

    # Successful setup of an explicit Unknown game preserves Unknown.
    install_archive(
        str(archive),
        library_folder=str(library),
        pattern="{title}/{version}",
        title="Unknown Demo",
        version="1.0",
        game_id=unknown_id,
    )
    unknown_row = db.get_game(unknown_id)
    assert unknown_row is not None
    assert unknown_row["ownership"] == "unknown"
    assert str(unknown_row["exe_path"]).strip() != ""


def test_old_version_choice_resolution_and_can_keep(tmp_path):
    from core.archive_install import (
        ArchiveInstallError,
        can_keep_old_version,
        resolve_old_version_choice,
    )

    assert resolve_old_version_choice(None, True) == "remove"
    assert resolve_old_version_choice(None, False) == "leave"
    assert resolve_old_version_choice("", True) == "remove"
    assert resolve_old_version_choice("keep", True) == "keep"
    assert resolve_old_version_choice("remove", False) == "remove"
    assert resolve_old_version_choice("leave", True) == "leave"
    with pytest.raises(ArchiveInstallError):
        resolve_old_version_choice("invalid", True)

    old_dir = tmp_path / "Game" / "0.8"
    new_dir = tmp_path / "Game" / "0.9"
    old_dir.mkdir(parents=True)
    new_dir.mkdir(parents=True)

    assert can_keep_old_version(None, str(old_dir), str(new_dir)) is True
    assert can_keep_old_version(None, str(old_dir), str(old_dir)) is False
    assert can_keep_old_version(42, str(old_dir), str(new_dir)) is False
    assert can_keep_old_version(None, "", str(new_dir)) is False
    assert can_keep_old_version(None, str(old_dir), "") is False

    if os.name == "posix":
        link_dir = tmp_path / "Game" / "0.8-link"
        link_dir.symlink_to(old_dir)
        assert can_keep_old_version(None, str(old_dir), str(link_dir)) is False


def test_keep_previous_version_default_in_place_and_ordinary_target(
    tmp_path, monkeypatch
):
    from core.archive_install import install_archive

    db = _isolated_db(tmp_path, monkeypatch)
    lib = tmp_path / "lib"
    lib.mkdir()
    db.update_setting("library_folders", json.dumps([str(lib)]))
    db.update_setting("library_folder", str(lib))

    # 1) Default target into a new folder: keeps previous version as a kept target.
    old_root = lib / "Dev" / "Game" / "0.8"
    old_root.mkdir(parents=True)
    old_exe = old_root / "Game.exe"
    old_exe.write_bytes(b"v0.8")
    (old_root / "Config.exe").write_bytes(b"cfg 0.8")
    gid = db.add_game("Game", str(old_exe), version="0.8", developer="Dev")
    assert gid is not None
    cfg_target = db.add_game_launch_target(gid, "Config", str(old_root / "Config.exe"))

    upd_zip = tmp_path / "Game-0.9.zip"
    _make_zip(
        upd_zip,
        {"Game.exe": b"v0.9", "Config.exe": b"cfg 0.9"},
    )
    res = install_archive(
        str(upd_zip),
        library_folder=str(lib),
        pattern="{creator}/{title}/{version}",
        title="Game",
        creator="Dev",
        version="0.9",
        game_id=gid,
        old_version="keep",
    )
    assert res["success"] is True
    assert res["removed_old"] is False
    assert old_root.is_dir()
    game = db.get_game(gid)
    assert game is not None
    assert game["version"] == "0.9"
    assert str(game["exe_path"]) == str(lib / "Dev" / "Game" / "0.9" / "Game.exe")

    targets = db.list_game_launch_targets(gid)
    kept = [t for t in targets if t["version_kind"] == "kept"]
    assert len(kept) == 1
    assert kept[0]["label"] == "v0.8"
    assert kept[0]["version"] == "0.8"
    assert kept[0]["exe_path"] == str(old_exe)
    assert kept[0]["install_root"] == str(old_root)
    assert res["kept_version_target"] == kept[0]

    # Ordinary target relocated to 0.9 while kept version stayed at 0.8.
    cfg_after = next(t for t in targets if t["id"] == cfg_target["id"])
    assert cfg_after["exe_path"] == str(lib / "Dev" / "Game" / "0.9" / "Config.exe")

    # 2) Empty old version -> label is "Previous version".
    no_ver_root = lib / "Dev" / "NoVer" / "old"
    no_ver_root.mkdir(parents=True)
    (no_ver_root / "NoVer.exe").write_bytes(b"old")
    gid2 = db.add_game(
        "NoVer", str(no_ver_root / "NoVer.exe"), version="", developer="Dev"
    )
    assert gid2 is not None
    nover_zip = tmp_path / "NoVer-1.0.zip"
    _make_zip(nover_zip, {"NoVer.exe": b"1.0"})
    res2 = install_archive(
        str(nover_zip),
        library_folder=str(lib),
        pattern="{creator}/{title}/{version}",
        title="NoVer",
        creator="Dev",
        version="1.0",
        game_id=gid2,
        old_version="keep",
    )
    assert res2["success"] is True
    kept2 = [
        t for t in db.list_game_launch_targets(gid2) if t["version_kind"] == "kept"
    ]
    assert len(kept2) == 1
    assert kept2[0]["label"] == "Previous version"
    assert kept2[0]["version"] == ""

    # 3) In-place update cannot keep as a version target.
    inplace_root = lib / "InPlace"
    inplace_root.mkdir(parents=True)
    (inplace_root / "Game.exe").write_bytes(b"1.0")
    gid3 = db.add_game("InPlace", str(inplace_root / "Game.exe"), version="1.0")
    assert gid3 is not None
    inplace_zip = tmp_path / "InPlace-2.0.zip"
    _make_zip(inplace_zip, {"Game.exe": b"2.0"})
    res3 = install_archive(
        str(inplace_zip),
        library_folder=str(lib),
        pattern="{title}",
        title="InPlace",
        version="2.0",
        game_id=gid3,
        old_version="keep",
    )
    assert res3["success"] is True
    assert res3["kept_version_target"] is None
    assert db.list_game_launch_targets(gid3) == []
    assert any(".wlib-old-" in p.name for p in lib.iterdir())

    # 4) Ordinary-target update cannot keep as a version target.
    main_root = lib / "Multi" / "1.0"
    extra_root = lib / "Extra" / "1.0"
    main_root.mkdir(parents=True)
    extra_root.mkdir(parents=True)
    (main_root / "Main.exe").write_bytes(b"m1")
    (extra_root / "Extra.exe").write_bytes(b"e1")
    gid4 = db.add_game("Multi", str(main_root / "Main.exe"), version="1.0")
    assert gid4 is not None
    extra_target = db.add_game_launch_target(
        gid4, "Bonus", str(extra_root / "Extra.exe")
    )
    extra_zip = tmp_path / "Extra-2.0.zip"
    _make_zip(extra_zip, {"Extra.exe": b"e2"})
    res4 = install_archive(
        str(extra_zip),
        library_folder=str(lib),
        pattern="Extra/{version}",
        title="Multi",
        version="2.0",
        game_id=gid4,
        target_id=extra_target["id"],
        old_version="keep",
    )
    assert res4["success"] is True
    assert res4["kept_version_target"] is None
    assert extra_root.is_dir()
    assert [t for t in db.list_game_launch_targets(gid4) if t["version_kind"]] == []


def test_keep_previous_version_prunes_oldest_kept_beyond_limit(tmp_path, monkeypatch):
    from core.archive_install import install_archive

    db = _isolated_db(tmp_path, monkeypatch)
    lib = tmp_path / "lib"
    lib.mkdir()
    db.update_setting("library_folders", json.dumps([str(lib)]))
    db.update_setting("library_folder", str(lib))

    root07 = lib / "Dev" / "Game" / "0.7"
    root07.mkdir(parents=True)
    (root07 / "Game.exe").write_bytes(b"v0.7")
    jp_root = lib / "Dev" / "Game" / "jp"
    jp_root.mkdir(parents=True)
    (jp_root / "Game.exe").write_bytes(b"jp")
    gid = db.add_game("Game", str(root07 / "Game.exe"), version="0.7", developer="Dev")
    assert gid is not None
    installed = db.add_game_launch_target(
        gid,
        "Japanese",
        str(jp_root / "Game.exe"),
        version="0.5",
        install_root=str(jp_root),
        version_kind="installed",
    )

    def update(version: str) -> dict[str, object]:
        archive = tmp_path / f"Game-{version}.zip"
        _make_zip(archive, {"Game.exe": f"v{version}".encode()})
        return install_archive(
            str(archive),
            library_folder=str(lib),
            pattern="{creator}/{title}/{version}",
            title="Game",
            creator="Dev",
            version=version,
            game_id=gid,
            old_version="keep",
        )

    # Limit 1 (default): the second keep removes v0.7 and its folder.
    first = update("0.8")
    assert first["success"] is True
    assert first["pruned_versions"] == []
    second = update("0.9")
    assert second["success"] is True
    assert [p["label"] for p in second["pruned_versions"]] == ["v0.7"]
    assert second["prune_notes"] == []
    assert not root07.exists()
    versions = [
        (t["label"], t["version_kind"])
        for t in db.list_game_launch_targets(gid)
        if t["version_kind"]
    ]
    assert sorted(versions) == [("Japanese", "installed"), ("v0.8", "kept")]
    assert jp_root.is_dir()
    assert db.get_game_launch_target(installed["id"]) is not None

    # Keep all: nothing is pruned.
    db.update_setting("previous_versions_keep", "all")
    third = update("1.0")
    assert third["success"] is True
    assert third["pruned_versions"] == []
    kept = sorted(
        t["label"]
        for t in db.list_game_launch_targets(gid)
        if t["version_kind"] == "kept"
    )
    assert kept == ["v0.8", "v0.9"]


def test_keep_previous_version_leaves_no_target_on_failure(tmp_path, monkeypatch):
    import sqlite3
    import core.archive_install as ai

    db = _isolated_db(tmp_path, monkeypatch)
    lib = tmp_path / "lib"
    lib.mkdir()
    db.update_setting("library_folders", json.dumps([str(lib)]))
    db.update_setting("library_folder", str(lib))

    old_root = lib / "Dev" / "Game" / "0.8"
    old_root.mkdir(parents=True)
    old_exe = old_root / "Game.exe"
    old_exe.write_bytes(b"v0.8")
    gid = db.add_game("Game", str(old_exe), version="0.8", developer="Dev")
    assert gid is not None

    # 1) Failed extraction leaves no version target.
    bad_zip = tmp_path / "corrupt.zip"
    bad_zip.write_bytes(b"PK\x03\x04 corrupt")
    with pytest.raises(ai.ArchiveInstallError):
        ai.install_archive(
            str(bad_zip),
            library_folder=str(lib),
            pattern="{creator}/{title}/{version}",
            title="Game",
            creator="Dev",
            version="0.9",
            game_id=gid,
            old_version="keep",
        )
    assert db.list_game_launch_targets(gid) == []
    assert db.get_game(gid)["exe_path"] == str(old_exe)

    # 2) Failed save carry leaves no version target.
    good_zip = tmp_path / "Game-0.9.zip"
    _make_zip(good_zip, {"Game.exe": b"v0.9"})

    def fail_saves(*_args, **_kwargs):
        raise OSError("save copy failed")

    with monkeypatch.context() as mp:
        mp.setattr(ai, "copy_infolder_saves", fail_saves)
        with pytest.raises(OSError):
            ai.install_archive(
                str(good_zip),
                library_folder=str(lib),
                pattern="{creator}/{title}/{version}",
                title="Game",
                creator="Dev",
                version="0.9",
                game_id=gid,
                old_version="keep",
            )
    assert db.list_game_launch_targets(gid) == []
    assert db.get_game(gid)["exe_path"] == str(old_exe)

    # 3) Failed library write (target insert fails inside same transaction) rolls back game row too.
    def fail_insert(*_args, **_kwargs):
        raise sqlite3.OperationalError("simulated target insert failure")

    with monkeypatch.context() as mp:
        mp.setattr(db, "_insert_game_launch_target", fail_insert)
        with pytest.raises(sqlite3.OperationalError):
            ai.install_archive(
                str(good_zip),
                library_folder=str(lib),
                pattern="{creator}/{title}/{version}",
                title="Game",
                creator="Dev",
                version="0.9",
                game_id=gid,
                old_version="keep",
            )
    assert db.list_game_launch_targets(gid) == []
    assert db.get_game(gid)["exe_path"] == str(old_exe)
    assert db.get_game(gid)["version"] == "0.8"


def test_inspect_archive_reports_prune_versions_for_limits(tmp_path, monkeypatch):
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )

    db = _isolated_db(tmp_path, monkeypatch)
    db.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    db.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    lib = tmp_path / "lib"
    lib.mkdir()
    db.update_setting("library_folders", json.dumps([str(lib)]))
    db.update_setting("library_folder", str(lib))
    db.update_setting("library_folder_pattern", "{creator}/{title}/{version}")

    current_root = lib / "Dev" / "Game" / "0.8"
    current_root.mkdir(parents=True)
    (current_root / "Game.exe").write_bytes(b"0.8")
    gid = db.add_game(
        "Game", str(current_root / "Game.exe"), version="0.8", developer="Dev"
    )
    assert gid is not None

    # Three kept versions (oldest -> newest) plus one installed version (never pruned).
    kept_ids = []
    for ver in ("0.5", "0.6", "0.7"):
        root = lib / "Dev" / "Game" / ver
        root.mkdir(parents=True)
        exe = root / "Game.exe"
        exe.write_bytes(ver.encode())
        t = db.add_game_launch_target(
            gid,
            f"v{ver}",
            str(exe),
            version=ver,
            install_root=str(root),
            version_kind="kept",
        )
        kept_ids.append(t["id"])
    jp_root = lib / "Dev" / "Game" / "jp"
    jp_root.mkdir(parents=True)
    (jp_root / "Game.exe").write_bytes(b"jp")
    _ = db.add_game_launch_target(
        gid,
        "Japanese",
        str(jp_root / "Game.exe"),
        version="0.8-jp",
        install_root=str(jp_root),
        version_kind="installed",
    )

    archive = tmp_path / "Game-0.9.zip"
    _make_zip(archive, {"Game.exe": b"0.9"})
    api = Api()

    # Limit 1 -> adding 0.8 would make 4 kept, so all 3 oldest kept versions are pruned.
    db.update_setting("previous_versions_keep", "1")
    info_1 = api.inspect_archive(str(archive), gid)
    assert info_1["success"] is True
    assert info_1["can_keep_old_version"] is True
    assert [
        v["label"] for v in cast(list[dict[str, object]], info_1["prune_versions"])
    ] == [
        "v0.5",
        "v0.6",
        "v0.7",
    ]

    # Limit 3 -> adding 0.8 would make 4 kept, so only the oldest ("v0.5") is pruned.
    db.update_setting("previous_versions_keep", "3")
    info_3 = api.inspect_archive(str(archive), gid)
    assert [
        v["label"] for v in cast(list[dict[str, object]], info_3["prune_versions"])
    ] == [
        "v0.5",
    ]

    # Keep all -> nothing is pruned.
    db.update_setting("previous_versions_keep", "all")
    info_all = api.inspect_archive(str(archive), gid)
    assert info_all["prune_versions"] == []


def test_install_another_version_is_independent(tmp_path, monkeypatch):
    from core import archive_install, game_mods

    db, lib, old, gid = _ddb_game(tmp_path, monkeypatch)
    extra = db.add_game_launch_target(gid, "Tools", str(old / "Tools.exe"))
    before = db.get_game(gid)
    archive = tmp_path / "game.zip"
    _write_game_zip(archive, {"Game.exe": b"new"})

    def forbidden(*args, **kwargs):
        pytest.fail("Ran an update operation")

    for name in (
        "copy_infolder_saves",
        "copy_override_saves",
        "relocate_launch_targets",
        "remove_tree_collect",
        "defer_remove_tree",
    ):
        monkeypatch.setattr(archive_install, name, forbidden)
    monkeypatch.setattr(game_mods, "has_mod_state", forbidden)
    result = archive_install.install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}-{version}",
        title="DDB",
        version="1.2",
        game_id=gid,
        mode="version",
        version_name="Japanese",
        remove_old=True,
    )
    assert db.get_game(gid) == before
    assert (old / "save.sav").read_text() == "save"
    assert (old / "Game.exe").read_text() == "old"
    assert not (lib / "DDB-1.2" / "save.sav").exists()
    assert not result["removed_old"]
    original, target = db.list_game_launch_targets(gid)
    assert original == extra
    assert target == result["installed_target"]
    assert (target["version_kind"], target["label"], target["version"]) == (
        "installed",
        "Japanese",
        "1.2",
    )
    assert target["install_root"] == str(lib / "DDB-1.2")
    assert Path(target["exe_path"]).read_bytes() == b"new"


def test_failed_version_extraction_leaves_no_target(tmp_path, monkeypatch):
    from core import archive_install

    db, lib, old, gid = _ddb_game(tmp_path, monkeypatch)
    archive = tmp_path / "game.zip"
    _write_game_zip(archive, {"Game.exe": b"new"})

    def fail(path, staging, *args, **kwargs):
        (Path(staging) / "partial").write_bytes(b"x")
        raise ArchiveInstallError("Interrupted")

    monkeypatch.setattr(archive_install, "extract_zip", fail)
    with pytest.raises(ArchiveInstallError, match="Interrupted"):
        archive_install.install_archive(
            str(archive),
            library_folder=str(lib),
            pattern="{title}-{version}",
            title="DDB",
            version="1.2",
            game_id=gid,
            mode="version",
            version_name="Japanese",
        )
    assert not db.list_game_launch_targets(gid)
    assert list(lib.iterdir()) == [old]


def test_archive_install_records_version_events_for_new_update_keep_and_added(
    tmp_path, monkeypatch
):
    from core import archive_install, database as db

    lib = tmp_path / "Library"
    lib.mkdir()
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "wlib.db"))
    db.init_db()
    db.update_setting("library_folders", json.dumps([str(lib)]))
    db.update_setting("library_folder", str(lib))
    db.update_setting("previous_versions_keep", "5")

    z08 = tmp_path / "game-0.8.zip"
    _write_game_zip(z08, {"Game.exe": b"0.8"})
    res_new = archive_install.install_archive(
        str(z08),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="HistGame",
        version="0.8",
    )
    gid = int(res_new["game_id"])
    assert [(e["version"], e["kind"]) for e in db.get_version_events(gid)] == [
        ("0.8", "installed")
    ]

    # Update 0.8 -> 0.9 with keep: records "kept" for 0.8 and "installed" for 0.9.
    z09 = tmp_path / "game-0.9.zip"
    _write_game_zip(z09, {"Game.exe": b"0.9"})
    archive_install.install_archive(
        str(z09),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="HistGame",
        version="0.9",
        game_id=gid,
        old_version="keep",
    )
    events = [(e["version"], e["kind"]) for e in db.get_version_events(gid)]
    assert events[:2] == [("0.9", "installed"), ("0.8", "kept")]

    # Update 0.9 -> 1.0 without keep: records "installed" for 1.0 only.
    z10 = tmp_path / "game-1.0.zip"
    _write_game_zip(z10, {"Game.exe": b"1.0"})
    archive_install.install_archive(
        str(z10),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="HistGame",
        version="1.0",
        game_id=gid,
        old_version="remove",
    )
    events = [(e["version"], e["kind"]) for e in db.get_version_events(gid)]
    assert events[0] == ("1.0", "installed")
    assert events.count(("0.9", "kept")) == 0
    assert events.count(("0.9", "removed")) == 0

    # Another version: records "added".
    z12 = tmp_path / "game-1.2.zip"
    _write_game_zip(z12, {"Game.exe": b"1.2"})
    archive_install.install_archive(
        str(z12),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="HistGame",
        version="1.2",
        game_id=gid,
        mode="version",
        version_name="Beta 1.2",
    )
    assert [(e["version"], e["kind"]) for e in db.get_version_events(gid)][0] == (
        "1.2",
        "added",
    )


def test_archive_install_succeeds_when_version_event_write_fails(
    tmp_path, monkeypatch, caplog
):
    import sqlite3
    from core import archive_install, database as db

    lib = tmp_path / "Library"
    lib.mkdir()
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "wlib.db"))
    db.init_db()
    db.update_setting("library_folders", json.dumps([str(lib)]))
    db.update_setting("library_folder", str(lib))

    def boom(*_args, **_kwargs):
        raise sqlite3.OperationalError("events table locked")

    monkeypatch.setattr(db, "add_version_event", boom)

    z1 = tmp_path / "fail-ev-1.zip"
    _write_game_zip(z1, {"Game.exe": b"1"})
    res = archive_install.install_archive(
        str(z1),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="Resilient",
        version="1.0",
    )
    assert res["success"] is True
    gid = int(res["game_id"])
    assert db.get_game(gid)["version"] == "1.0"
    assert db.get_version_events(gid) == []

    z2 = tmp_path / "fail-ev-2.zip"
    _write_game_zip(z2, {"Game.exe": b"2"})
    res2 = archive_install.install_archive(
        str(z2),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="Resilient",
        version="2.0",
        game_id=gid,
        mode="version",
        version_name="v2",
    )
    assert res2["success"] is True
    assert len(db.list_game_launch_targets(gid)) == 1
    assert "Failed to record version event" in caplog.text


def test_install_puts_only_a_new_game_in_collections(tmp_path, monkeypatch):
    db = _isolated_db(tmp_path, monkeypatch)
    from core.archive_install import install_archive

    for name in ("Inbox", "Backlog", "Best of"):
        db.create_collection(name)
    db.update_setting("new_game_collection", "Inbox")

    def install(title, version="1.0", **kwargs):
        archive = tmp_path / f"{title}-{version}.zip"
        _write_game_zip(archive, {f"{title}.exe": b"x"})
        result = install_archive(
            str(archive),
            library_folder=str(tmp_path / "lib"),
            pattern="{title}/{version}",
            title=title,
            version=version,
            **kwargs,
        )
        assert result["success"] is True
        return result["game_id"]

    def members(game_id):
        games = {game["id"]: game["collections"] for game in db.get_all_games()}
        return games[game_id]

    default = install("Default")
    assert members(default) == ["Inbox"]
    assert members(install("Empty", collections=[])) == []

    def delete_backlog(stage):
        if stage == "extracting" and "Backlog" in db.get_collections():
            db.delete_collection("Backlog")

    lost = install(
        "Lost", collections=["Backlog", "Best of"], progress_cb=delete_backlog
    )
    assert db.get_collections() == ["Inbox", "Best of"]
    assert members(lost) == ["Best of"]

    # An update leaves the collections alone.
    assert install("Default", "2.0", game_id=default, collections=["Best of"])
    assert members(default) == ["Inbox"]


def test_update_with_try_keeps_version_mods_events_and_limit_like_keep(
    tmp_path, monkeypatch
):
    from core import game_mods, game_mods_staging
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )

    db = _isolated_db(tmp_path, monkeypatch)
    db.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    db.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    lib = tmp_path / "lib"
    lib.mkdir()
    db.update_setting("library_folders", json.dumps([str(lib)]))
    db.update_setting("library_folder", str(lib))
    db.update_setting("library_folder_pattern", "{title}/{version}")
    db.update_setting("previous_versions_keep", "1")

    # Existing kept v0.7 and current v0.8 with an enabled mod.
    v07_root = lib / "TryGame" / "0.7"
    v07_root.mkdir(parents=True)
    (v07_root / "Game.exe").write_bytes(b"0.7")
    v08_root = lib / "TryGame" / "0.8"
    v08_root.mkdir(parents=True)
    (v08_root / "Game.exe").write_bytes(b"0.8")
    (v08_root / "data.txt").write_text("orig", encoding="utf-8")

    gid = db.add_game("TryGame", str(v08_root / "Game.exe"), version="0.8")
    assert gid is not None

    mod_src = tmp_path / "mod_src"
    mod_src.mkdir()
    (mod_src / "data.txt").write_text("modded", encoding="utf-8")
    staged = game_mods_staging.stage_folder(str(v08_root), str(mod_src))
    _ = game_mods.add_staged_mod(
        str(v08_root),
        gid,
        staged,
        mod_root="",
        target="",
        name="PatchMod",
        made_for="0.8",
        source="PatchMod",
        added_at="2026-12-01T10:00:00",
        enable=True,
    )
    assert (v08_root / "data.txt").read_text(encoding="utf-8") == "modded"
    v07_target = db.add_game_launch_target(
        gid,
        "v0.7",
        str(v07_root / "Game.exe"),
        version="0.7",
        install_root=str(v07_root),
        version_kind="kept",
    )

    v09_zip = tmp_path / "TryGame-0.9.zip"
    _make_zip(v09_zip, {"Game.exe": b"0.9", "data.txt": b"new-orig"})

    api = Api()
    res = api.install_archive(
        {
            "archive_path": str(v09_zip),
            "game_id": gid,
            "title": "TryGame",
            "version": "0.9",
            "library_folder": str(lib),
            "old_version": "try",
        }
    )
    assert res["success"] is True, res
    kept = res["kept_version_target"]
    assert kept is not None
    assert kept["version"] == "0.8"
    assert kept["version_kind"] == "kept"
    assert kept["trial_root"] == str(lib / "TryGame" / "0.9")
    assert kept["trial_seconds"] == 0

    # Limit 1 pruned v0.7 just like keep does.
    pruned = cast(list[dict[str, object]], res["pruned_versions"])
    assert [p["id"] for p in pruned] == [v07_target["id"]]
    assert not v07_root.exists()

    # Mods copied to 0.9 (disabled) and restored in kept 0.8.
    assert (v08_root / "data.txt").read_text(encoding="utf-8") == "modded"
    assert game_mods.has_mod_state(str(lib / "TryGame" / "0.9"))
    assert (lib / "TryGame" / "0.9" / "data.txt").read_text(
        encoding="utf-8"
    ) == "new-orig"

    # History events recorded kept + installed.
    events = [(e["kind"], e["version"]) for e in db.get_version_events(gid)]
    assert ("kept", "0.8") in events
    assert ("installed", "0.9") in events

    # Game record exposes open update_trial.
    game_rec = db.get_games_by_ids([gid])[0]
    assert game_rec["update_trial"] == {
        "target_id": kept["id"],
        "version": "0.9",
        "old_version": "0.8",
        "old_label": "v0.8",
    }


@pytest.mark.parametrize("choice", ["try", "keep", "remove", "leave", "same_folder"])
@pytest.mark.parametrize("prior", ["none", "open", "paused"])
def test_update_trial_transition_matrix(tmp_path, monkeypatch, choice, prior):
    from core.archive_install import install_archive

    db = _isolated_db(tmp_path, monkeypatch)
    lib = tmp_path / "lib"
    lib.mkdir()
    db.update_setting("library_folders", json.dumps([str(lib)]))
    db.update_setting("library_folder", str(lib))
    db.update_setting("previous_versions_keep", "all")

    v08_root = lib / "Matrix" / "0.8"
    v09_root = lib / "Matrix" / "0.9"
    other_root = lib / "Matrix" / "other"
    for root, label in ((v08_root, b"0.8"), (v09_root, b"0.9"), (other_root, b"o")):
        root.mkdir(parents=True)
        (root / "Game.exe").write_bytes(label)

    gid = db.add_game("Matrix", str(v09_root / "Game.exe"), version="0.9")
    assert gid is not None

    prior_target = None
    if prior != "none":
        prior_target = db.add_game_launch_target(
            gid,
            "v0.8",
            str(v08_root / "Game.exe"),
            version="0.8",
            install_root=str(v08_root),
            version_kind="kept",
            trial_root=str(v09_root if prior == "open" else other_root),
            trial_seconds=250,
        )

    v10_zip = tmp_path / "Matrix-1.0.zip"
    _make_zip(v10_zip, {"Game.exe": b"1.0"})

    if choice == "same_folder":
        pattern = "{title}/0.9"
        old_version_arg = "remove"
        expected_dest = str(v09_root)
    else:
        pattern = "{title}/{version}"
        old_version_arg = choice
        expected_dest = str(lib / "Matrix" / "1.0")

    res = install_archive(
        str(v10_zip),
        library_folder=str(lib),
        pattern=pattern,
        title="Matrix",
        version="1.0",
        game_id=gid,
        old_version=old_version_arg,
    )
    assert res["success"] is True, res
    targets = db.list_game_launch_targets(gid)
    game_rec = db.get_games_by_ids([gid])[0]

    if choice == "try":
        # Older open/paused cleared; new kept row has trial_root = dest, trial_seconds = 0.
        if prior_target is not None:
            old_row = db.get_game_launch_target(prior_target["id"])
            assert old_row is not None
            assert old_row["trial_root"] == ""
            assert old_row["trial_seconds"] == 0
        kept = res["kept_version_target"]
        assert kept is not None
        assert kept["trial_root"] == expected_dest
        assert kept["trial_seconds"] == 0
        assert game_rec["update_trial"] == {
            "target_id": kept["id"],
            "version": "1.0",
            "old_version": "0.9",
            "old_label": "v0.9",
        }
    elif choice == "keep":
        # Older open/paused cleared; new kept row has no question.
        assert all(t["trial_root"] == "" and t["trial_seconds"] == 0 for t in targets)
        assert game_rec["update_trial"] is None
    else:
        # remove, leave, same_folder: open follows to new destination with trial_seconds = 0; paused cleared.
        if prior == "open":
            assert prior_target is not None
            refreshed = db.get_game_launch_target(prior_target["id"])
            assert refreshed is not None
            assert refreshed["trial_root"] == expected_dest
            assert refreshed["trial_seconds"] == 0
            assert game_rec["update_trial"] == {
                "target_id": prior_target["id"],
                "version": "1.0",
                "old_version": "0.8",
                "old_label": "v0.8",
            }
        else:
            assert all(
                t["trial_root"] == "" and t["trial_seconds"] == 0 for t in targets
            )
            assert game_rec["update_trial"] is None


def test_failed_library_write_leaves_update_trial_unchanged(tmp_path, monkeypatch):
    import sqlite3
    from core.archive_install import install_archive

    db = _isolated_db(tmp_path, monkeypatch)
    lib = tmp_path / "lib"
    lib.mkdir()
    db.update_setting("library_folders", json.dumps([str(lib)]))
    db.update_setting("library_folder", str(lib))

    v08_root = lib / "FailTrial" / "0.8"
    v09_root = lib / "FailTrial" / "0.9"
    for root, b in ((v08_root, b"0.8"), (v09_root, b"0.9")):
        root.mkdir(parents=True)
        (root / "Game.exe").write_bytes(b)

    gid = db.add_game("FailTrial", str(v09_root / "Game.exe"), version="0.9")
    assert gid is not None
    kept = db.add_game_launch_target(
        gid,
        "v0.8",
        str(v08_root / "Game.exe"),
        version="0.8",
        install_root=str(v08_root),
        version_kind="kept",
        trial_root=str(v09_root),
        trial_seconds=180,
    )

    # Make the insert inside update_game fail so the transaction rolls back.
    def boom(*_args, **_kwargs):
        raise sqlite3.OperationalError("simulated failure")

    monkeypatch.setattr(db, "_insert_game_launch_target", boom)
    v10_zip = tmp_path / "FailTrial-1.0.zip"
    _make_zip(v10_zip, {"Game.exe": b"1.0"})

    with pytest.raises(sqlite3.OperationalError):
        install_archive(
            str(v10_zip),
            library_folder=str(lib),
            pattern="{title}/{version}",
            title="FailTrial",
            version="1.0",
            game_id=gid,
            old_version="try",
        )

    after = db.get_game_launch_target(kept["id"])
    assert after is not None
    assert after["trial_root"] == str(v09_root)
    assert after["trial_seconds"] == 180
    assert db.get_games_by_ids([gid])[0]["update_trial"] is not None


def test_inspect_archive_returns_old_version_default_and_marks_open_trial_in_prune(
    tmp_path, monkeypatch
):
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )

    db = _isolated_db(tmp_path, monkeypatch)
    db.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    db.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    lib = tmp_path / "lib"
    lib.mkdir()
    db.update_setting("library_folders", json.dumps([str(lib)]))
    db.update_setting("library_folder", str(lib))
    db.update_setting("library_folder_pattern", "{title}/{version}")

    v08_root = lib / "TrialInspect" / "0.8"
    v09_root = lib / "TrialInspect" / "0.9"
    for root, b in ((v08_root, b"0.8"), (v09_root, b"0.9")):
        root.mkdir(parents=True)
        (root / "Game.exe").write_bytes(b)

    gid = db.add_game("TrialInspect", str(v09_root / "Game.exe"), version="0.9")
    assert gid is not None
    v08 = db.add_game_launch_target(
        gid,
        "v0.8",
        str(v08_root / "Game.exe"),
        version="0.8",
        install_root=str(v08_root),
        version_kind="kept",
        trial_root=str(v09_root),
        trial_seconds=60,
    )

    v091_zip = tmp_path / "TrialInspect-0.9.1.zip"
    _make_zip(v091_zip, {"Game.exe": b"0.9.1"})
    api = Api()

    # Default setting is remove; changing setting updates old_version_default.
    db.update_setting("previous_versions_keep", "1")
    info_1 = api.inspect_archive(str(v091_zip), gid)
    assert info_1["success"] is True
    assert info_1["old_version_default"] == "remove"
    pruned_1 = cast(list[dict[str, object]], info_1["prune_versions"])
    assert len(pruned_1) == 1
    assert pruned_1[0]["id"] == v08["id"]
    assert pruned_1[0]["is_update_trial"] is True

    # Limit 3 -> nothing pruned, and old_version_default reflects updated setting.
    db.update_setting("previous_versions_keep", "3")
    db.update_setting("update_old_version", "try")
    info_3 = api.inspect_archive(str(v091_zip), gid)
    assert info_3["old_version_default"] == "try"
    assert info_3["prune_versions"] == []


def _make_rpgm_folder(folder: Path, plugins_entries: list[dict[str, object]]) -> None:
    (folder / "data").mkdir(parents=True, exist_ok=True)
    (folder / "data" / "System.json").write_text("{}", encoding="utf-8")
    (folder / "js" / "plugins").mkdir(parents=True, exist_ok=True)
    (folder / "js" / "rmmz_managers.js").write_text(
        "Utils.extractFileName(plugin.name);\n", encoding="utf-8"
    )
    rows = [
        json.dumps(item, ensure_ascii=False, separators=(",", ":"))
        for item in plugins_entries
    ]
    (folder / "js" / "plugins.js").write_text(
        "var $plugins =\n[\n" + ",\n".join(rows) + "\n];\n", encoding="utf-8"
    )
    (folder / "Game.exe").write_bytes(b"mz")


def test_update_saves_added_rpgm_plugin_entries_and_never_fails(
    tmp_path, monkeypatch, caplog
):
    from core import host_platform, rpgm_plugin_shelf, rpgm_plugins
    from core.archive_install import install_archive

    db = _isolated_db(tmp_path, monkeypatch)
    lib = tmp_path / "lib"
    lib.mkdir()
    db.update_setting("library_folders", json.dumps([str(lib)]))
    db.update_setting("library_folder", str(lib))
    db.update_setting("library_folder_pattern", "{title}/{version}")

    # 1. Hand-changed setting + off state saved on update
    v1 = lib / "RpgmGame" / "1.0"
    _make_rpgm_folder(
        v1, [{"name": "Base", "status": True, "description": "", "parameters": {}}]
    )
    (v1 / "js" / "plugins" / "Base.js").write_text("// base\n", encoding="utf-8")
    gid = db.add_game("RpgmGame", str(v1 / "Game.exe"), version="1.0")
    assert gid is not None
    game = db.get_game(gid)
    assert game is not None
    uid = str(game["sync_uid"])

    src = tmp_path / "FpsLimit.js"
    src.write_text(
        "/*:\n * @target MZ\n * @plugindesc FPS\n * @param Limit\n * @default 60\n */\n",
        encoding="utf-8",
    )
    prev = rpgm_plugins.inspect_plugin(str(v1), {"path": str(src)})
    _ = rpgm_plugins.add_plugin(
        str(v1),
        {"path": str(src)},
        name="FpsLimit",
        sha256=str(prev["sha256"]),
        revision=str(prev["revision"]),
        sync_uid=uid,
    )
    # User edits Limit to 30 and sets status false by hand in js/plugins.js
    list_path = v1 / "js" / "plugins.js"
    list_path.write_text(
        list_path.read_text(encoding="utf-8")
        .replace('"Limit":"60"', '"Limit":"30"')
        .replace('"name":"FpsLimit","status":true', '"name":"FpsLimit","status":false'),
        encoding="utf-8",
    )

    upd_zip = tmp_path / "RpgmGame-2.0.zip"
    _make_zip(
        upd_zip,
        {
            "Game.exe": b"mz2",
            "data/System.json": b"{}",
            "js/rmmz_managers.js": b"Utils.extractFileName(plugin.name);\n",
            "js/plugins.js": b'var $plugins = [\n{"name":"Base","status":true,"description":"","parameters":{}}\n];\n',
            "js/plugins/Base.js": b"// base v2\n",
        },
    )
    res = install_archive(
        str(upd_zip),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="RpgmGame",
        version="2.0",
        game_id=gid,
    )
    assert res["game_id"] == gid
    recs = rpgm_plugin_shelf.get_game_records(uid)
    assert len(recs) == 1
    assert recs[0].entry["status"] is False
    assert recs[0].entry["parameters"] == {"Limit": "30"}

    # 2. Unreadable list on next update: update still succeeds and keeps saved entry
    v2 = lib / "RpgmGame" / "2.0"
    (v2 / "js" / "plugins.js").write_text("var $plugins = [broken", encoding="utf-8")
    upd3_zip = tmp_path / "RpgmGame-3.0.zip"
    _make_zip(
        upd3_zip,
        {
            "Game.exe": b"mz3",
            "data/System.json": b"{}",
            "js/rmmz_managers.js": b"Utils.extractFileName(plugin.name);\n",
            "js/plugins.js": b'var $plugins = [\n{"name":"Base","status":true,"description":"","parameters":{}}\n];\n',
        },
    )
    res3 = install_archive(
        str(upd3_zip),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="RpgmGame",
        version="3.0",
        game_id=gid,
    )
    assert res3["game_id"] == gid
    recs_after = rpgm_plugin_shelf.get_game_records(uid)
    assert recs_after[0].entry["parameters"] == {"Limit": "30"}

    # 3. Failing shelf write logs warning and never stops update
    v3 = lib / "RpgmGame" / "3.0"
    state3 = rpgm_plugins.load_plugins(str(v3), sync_uid=uid)
    _ = rpgm_plugins.add_plugins_again(str(v3), str(state3["revision"]), sync_uid=uid)
    with monkeypatch.context() as mp:

        def boom(*_a: object, **_k: object) -> int:
            raise OSError(28, "No space left")

        mp.setattr(rpgm_plugin_shelf, "update_game_entries", boom)
        upd4_zip = tmp_path / "RpgmGame-4.0.zip"
        _make_zip(
            upd4_zip,
            {
                "Game.exe": b"mz4",
                "data/System.json": b"{}",
                "js/rmmz_managers.js": b"Utils.extractFileName(plugin.name);\n",
                "js/plugins.js": b'var $plugins = [\n{"name":"Base","status":true,"description":"","parameters":{}}\n];\n',
            },
        )
        with caplog.at_level("WARNING", logger="wlib.rpgm_plugins"):
            res4 = install_archive(
                str(upd4_zip),
                library_folder=str(lib),
                pattern="{title}/{version}",
                title="RpgmGame",
                version="4.0",
                game_id=gid,
            )
        assert res4["game_id"] == gid
        assert any(
            "Could not save RPG Maker plugin entries" in r.message
            for r in caplog.records
        )

    # 4. Adding another version (mode="version") reads from default version's folder
    v4 = lib / "RpgmGame" / "4.0"
    state4 = rpgm_plugins.load_plugins(str(v4), sync_uid=uid)
    _ = rpgm_plugins.add_plugins_again(str(v4), str(state4["revision"]), sync_uid=uid)
    v4_list = v4 / "js" / "plugins.js"
    v4_list.write_text(
        v4_list.read_text(encoding="utf-8").replace('"Limit":"30"', '"Limit":"45"'),
        encoding="utf-8",
    )
    alt_zip = tmp_path / "RpgmGame-alt.zip"
    _make_zip(
        alt_zip,
        {
            "Game.exe": b"mz-alt",
            "data/System.json": b"{}",
            "js/rmmz_managers.js": b"Utils.extractFileName(plugin.name);\n",
            "js/plugins.js": b"var $plugins = [];\n",
        },
    )
    res_ver = install_archive(
        str(alt_zip),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="RpgmGame",
        version="4.1",
        game_id=gid,
        mode="version",
        version_name="Alt",
    )
    assert res_ver["installed_target"] is not None
    assert rpgm_plugin_shelf.get_game_records(uid)[0].entry["parameters"] == {
        "Limit": "45"
    }

    # 5. Game without records saves no plugin entry (and does not touch shelf.json)
    shelf_path = Path(host_platform.get_rpgm_plugins_dir()) / "shelf.json"
    shelf_before = shelf_path.read_bytes()
    plain_v1 = lib / "PlainRpgm" / "1.0"
    _make_rpgm_folder(
        plain_v1,
        [{"name": "Base", "status": True, "description": "", "parameters": {}}],
    )
    plain_gid = db.add_game("PlainRpgm", str(plain_v1 / "Game.exe"), version="1.0")
    assert plain_gid is not None
    plain_zip = tmp_path / "PlainRpgm-2.0.zip"
    _make_zip(
        plain_zip,
        {
            "Game.exe": b"mz2",
            "data/System.json": b"{}",
            "js/plugins.js": b"var $plugins = [];\n",
        },
    )
    _ = install_archive(
        str(plain_zip),
        library_folder=str(lib),
        pattern="{title}/{version}",
        title="PlainRpgm",
        version="2.0",
        game_id=plain_gid,
    )
    assert shelf_path.read_bytes() == shelf_before


# --- The list of installed files (core/added_files.py) ---


_LISTED = {"Game.exe": b"exe", "game/script.rpy": b"s"}


@pytest.fixture
def listed_library(tmp_path):
    import core.database as db

    db.init_db()
    lib = tmp_path / "lib"
    lib.mkdir()
    db.update_setting("library_folder", str(lib))
    return lib


def _listed_archive(tmp_path, kind, monkeypatch):
    import tarfile

    import core.archive_install as ai

    if kind == "tar":
        path = tmp_path / "Game.tar"
        with tarfile.open(path, "w") as archive:
            for rel, data in _LISTED.items():
                source = tmp_path / "source" / rel
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_bytes(data)
                archive.add(source, f"Wrapper/{rel}")
        return path
    if kind == "zip":
        path = tmp_path / "Game.zip"
        _make_zip(path, {f"Wrapper/{rel}": data for rel, data in _LISTED.items()})
        return path
    path = tmp_path / "Game.7z"
    path.write_bytes(b"7z\xbc\xaf\x27\x1c")

    def extract(_tool, _archive, staging, *_args, **_kwargs):
        for rel, data in _LISTED.items():
            target = Path(staging, "Wrapper", rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return []

    monkeypatch.setattr(ai, "detect_archive_tool", lambda *_a, **_k: ("7z", None))
    monkeypatch.setattr(ai, "uncompressed_size", lambda *_a, **_k: None)
    monkeypatch.setattr(ai, "extract_with_tool", extract)
    return path


def _list_matches(folder, names):
    from core import added_files

    listed = added_files.read_list(str(folder))
    on_disk = added_files.scan_files(str(folder)).files
    assert listed is not None and sorted(listed) == sorted(names)
    assert {name: on_disk[name] for name in listed} == listed


@pytest.mark.parametrize("kind", ["zip", "tar", "7z"])
def test_install_saves_a_list_of_the_files(tmp_path, listed_library, monkeypatch, kind):
    from core.archive_install import install_archive

    result = install_archive(
        str(_listed_archive(tmp_path, kind, monkeypatch)),
        library_folder=str(listed_library),
        pattern="{title}/{version}",
        title="Game",
        version="1.0",
    )
    _list_matches(result["destination"], _LISTED)


@pytest.mark.parametrize("pattern", ["{title}/{version}", "{title}"])
def test_update_list_has_no_carried_saves(tmp_path, listed_library, pattern):
    from core.archive_install import install_archive

    archive = tmp_path / "Game.zip"
    _make_zip(archive, _LISTED)
    options = {
        "library_folder": str(listed_library),
        "pattern": pattern,
        "title": "Game",
    }
    first = install_archive(str(archive), version="1.0", **options)
    save = Path(str(first["destination"]), "game", "saves", "1-1-LT1.save")
    save.parent.mkdir()
    save.write_bytes(b"save")
    second = install_archive(
        str(archive), version="2.0", game_id=int(str(first["game_id"])), **options
    )
    folder = Path(str(second["destination"]))
    assert (folder / "game" / "saves" / "1-1-LT1.save").is_file()
    _list_matches(folder, _LISTED)
    assert second["added_files_kept"] == 0 and second["added_files_error"] == ""


@pytest.mark.parametrize("mode", ["version", "part"])
def test_another_version_and_a_part_get_their_own_list(tmp_path, listed_library, mode):
    from core.archive_install import install_archive

    archive = tmp_path / "Game.zip"
    _make_zip(archive, _LISTED)
    options = {
        "library_folder": str(listed_library),
        "pattern": "{title}/{version}",
        "title": "Game",
    }
    first = install_archive(str(archive), version="1.0", **options)
    second = install_archive(
        str(archive),
        version="2.0",
        game_id=int(str(first["game_id"])),
        mode=mode,
        version_name="Alt",
        part="Season 2" if mode == "part" else "",
        installed_part="Season 1" if mode == "part" else "",
        **options,
    )
    assert first["destination"] != second["destination"]
    _list_matches(first["destination"], _LISTED)
    _list_matches(second["destination"], _LISTED)


def test_install_succeeds_when_the_list_cannot_be_written(
    tmp_path, listed_library, monkeypatch
):
    from core import added_files
    from core.archive_install import install_archive

    def refuse(*_args):
        raise OSError(30, "Read-only file system")

    monkeypatch.setattr(added_files, "write_list", refuse)
    archive = tmp_path / "Game.zip"
    _make_zip(archive, _LISTED)
    result = install_archive(
        str(archive),
        library_folder=str(listed_library),
        pattern="{title}",
        title="Game",
        version="1.0",
    )
    assert result["success"] is True
    assert not os.path.exists(os.path.join(result["destination"], ".wlib-files.json"))

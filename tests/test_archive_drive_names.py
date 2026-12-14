# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for Windows/FAT/exFAT filename handling in archive and mod installs."""

from __future__ import annotations

import io
import logging
import os
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

import core.archive_install as ai
from core.archive_install import (
    ArchiveInstallError,
    ArchiveSafetyError,
    extract_archive,
    extract_tar,
    extract_with_tool,
    extract_zip,
)
from core.game_mods import staging_dir
from core.game_mods_staging import stage_archive


def _make_zip(path: Path, entries: list[tuple[str, bytes]]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return path


def _make_tar_gz(
    path: Path, members: list[tuple[tarfile.TarInfo, bytes | None]]
) -> Path:
    with tarfile.open(path, "w:gz") as tf:
        for info, data in members:
            if data is None:
                tf.addfile(info)
            else:
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
    return path


# ── Task 2.1: extract_archive / install_archive call drive_limits_names once ──


def test_extract_archive_probes_staging_once_and_forwards_limit_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    probed: list[str] = []

    def fake_probe(folder: str) -> bool:
        probed.append(folder)
        return True

    monkeypatch.setattr(ai, "drive_limits_names", fake_probe)
    monkeypatch.setattr(ai, "is_network_filesystem", lambda _p: False)

    # 1) zip
    zip_path = _make_zip(tmp_path / "g.zip", [("Game/ok.txt", b"ok")])
    seen_zip: list[bool] = []
    real_zip = ai.extract_zip

    def spy_zip(archive_path, staging_dir, **kwargs):
        seen_zip.append(bool(kwargs.get("limit_names")))
        return real_zip(archive_path, staging_dir, **kwargs)

    monkeypatch.setattr(ai, "extract_zip", spy_zip)
    staging_zip = tmp_path / "staging_zip"
    extract_archive(str(zip_path), str(staging_zip), library_folder=str(tmp_path))
    assert probed == [str(staging_zip)]
    assert seen_zip == [True]

    # 2) tar
    probed.clear()
    info = tarfile.TarInfo("Game/ok.txt")
    tar_path = _make_tar_gz(tmp_path / "g.tar.gz", [(info, b"ok")])
    seen_tar: list[bool] = []
    real_tar = ai.extract_tar

    def spy_tar(archive_path, staging_dir, **kwargs):
        seen_tar.append(bool(kwargs.get("limit_names")))
        return real_tar(archive_path, staging_dir, **kwargs)

    monkeypatch.setattr(ai, "extract_tar", spy_tar)
    staging_tar = tmp_path / "staging_tar"
    extract_archive(str(tar_path), str(staging_tar), library_folder=str(tmp_path))
    assert probed == [str(staging_tar)]
    assert seen_tar == [True]

    # 3) 7z via network local scratch: probe still runs on staging (the share),
    #    and limit_names + target_folder are forwarded to extract_with_tool.
    probed.clear()
    monkeypatch.setattr(ai, "is_network_filesystem", lambda _p: True)
    scratch_parent = tmp_path / "scratch"
    monkeypatch.setattr(ai, "_scratch_parent", lambda: str(scratch_parent))
    monkeypatch.setattr(
        ai, "detect_archive_tool", lambda *_a, **_k: ("/usr/bin/7z", None)
    )
    monkeypatch.setattr(ai, "uncompressed_size", lambda *_a, **_k: 10)
    seven_z = tmp_path / "g.7z"
    seven_z.write_bytes(b"7z\xbc\xaf\x27\x1c")
    seen_tool: dict[str, object] = {}

    def fake_tool(
        tool,
        archive_path,
        dest,
        cancel=None,
        *,
        password="",
        limit_names=False,
        target_folder="",
    ):
        seen_tool["dest"] = dest
        seen_tool["limit_names"] = limit_names
        seen_tool["target_folder"] = target_folder
        Path(dest, "ok.txt").write_bytes(b"ok")
        return 1

    monkeypatch.setattr(ai, "extract_with_tool", fake_tool)
    staging_7z = tmp_path / "staging_7z"
    extract_archive(str(seven_z), str(staging_7z), library_folder=str(tmp_path))
    assert probed == [str(staging_7z)]
    assert str(seen_tool["dest"]).startswith(str(scratch_parent))
    assert seen_tool["limit_names"] is True
    assert seen_tool["target_folder"] == str(tmp_path)


def test_install_archive_probes_staging_once_and_maps_zip_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from core import database as db

    db.init_db()
    probed: list[str] = []

    def fake_probe(folder: str) -> bool:
        probed.append(folder)
        return True

    monkeypatch.setattr(ai, "drive_limits_names", fake_probe)
    monkeypatch.setattr(ai, "is_network_filesystem", lambda _p: False)

    archive = _make_zip(
        tmp_path / "Game-1.0.zip",
        [
            ("Game/Game.exe", b"MZ"),
            ("Game/what?.txt", b"hello"),
            ("Game/CON.txt", b"dev"),
        ],
    )
    lib = tmp_path / "lib"
    result = ai.install_archive(
        str(archive),
        library_folder=str(lib),
        pattern="{title}",
        title="Game",
    )
    assert result["success"] is True
    assert len(probed) == 1
    assert os.path.dirname(probed[0]) == str(lib)
    dest = Path(str(result["destination"]))
    assert (dest / "what_.txt").read_bytes() == b"hello"
    assert (dest / "_CON.txt").read_bytes() == b"dev"


# ── Task 2.2: extract_zip name mapping, numbering, collisions, junk ──


def test_extract_zip_maps_names_and_handles_collisions(tmp_path: Path):
    archive = _make_zip(
        tmp_path / "names.zip",
        [
            ("Game/what?.txt", b"question"),
            ("Game/Chapter 1: start.txt", b"0123456789"),
            ("Game/CON.txt", b"console"),
            ("Game/notes.", b"trailing"),
            ("Game/What?/a.txt", b"folder-char"),
            ("Game/x?/one.txt", b"one"),
            ("Game/x*/two.txt", b"two"),
            ("Game/a?.txt", b"first-a"),
            ("Game/a*.txt", b"second-a"),
            ("Game/b_.txt", b"b-plain"),
            ("Game/b_ (2).txt", b"b-two"),
            ("Game/b?.txt", b"b-three"),
        ],
    )
    staging = tmp_path / "staging"
    count = extract_zip(str(archive), str(staging), limit_names=True)
    assert count == 12

    game = staging / "Game"
    assert (game / "what_.txt").read_bytes() == b"question"
    assert (game / "Chapter 1_ start.txt").read_bytes() == b"0123456789"
    assert not (game / "Chapter 1").exists()
    assert (game / "_CON.txt").read_bytes() == b"console"
    assert (game / "notes").read_bytes() == b"trailing"
    assert (game / "What_" / "a.txt").read_bytes() == b"folder-char"
    assert (game / "x_" / "one.txt").read_bytes() == b"one"
    assert (game / "x_" / "two.txt").read_bytes() == b"two"
    assert (game / "a_.txt").read_bytes() == b"first-a"
    assert (game / "a_ (2).txt").read_bytes() == b"second-a"
    assert (game / "b_.txt").read_bytes() == b"b-plain"
    assert (game / "b_ (2).txt").read_bytes() == b"b-two"
    assert (game / "b_ (3).txt").read_bytes() == b"b-three"


def test_extract_zip_numbers_folder_that_matches_an_earlier_file(tmp_path: Path):
    archive = _make_zip(
        tmp_path / "file-then-folder.zip",
        [("Game/a?", b"file"), ("Game/a*/x.txt", b"inside")],
    )
    staging = tmp_path / "staging"
    assert extract_zip(str(archive), str(staging), limit_names=True) == 2
    assert (staging / "Game" / "a_").read_bytes() == b"file"
    assert (staging / "Game" / "a_ (2)" / "x.txt").read_bytes() == b"inside"


def test_extract_zip_rejects_exact_and_case_duplicates_even_with_limit_names(
    tmp_path: Path,
):
    dup = _make_zip(
        tmp_path / "dup.zip",
        [("Game/a.txt", b"1"), ("Game/a.txt", b"2")],
    )
    with pytest.raises(ArchiveSafetyError, match="duplicate"):
        extract_zip(str(dup), str(tmp_path / "s1"), limit_names=True)

    case_dup = _make_zip(
        tmp_path / "case.zip",
        [("Game/a?.txt", b"1"), ("Game/A?.txt", b"2")],
    )
    with pytest.raises(ArchiveSafetyError, match="collide"):
        extract_zip(str(case_dup), str(tmp_path / "s2"), limit_names=True)


def test_extract_zip_junk_uses_original_names_with_limit_names(tmp_path: Path):
    archive = _make_zip(
        tmp_path / "junk.zip",
        [
            ("Game/What?/what?.txt", b"real"),
            ("Game/What?/._what?.txt", b"appledouble"),
            ("Game/What?/.DS_Store", b"ds"),
            ("__MACOSX/Game/What?/._what?.txt", b"mac"),
        ],
    )
    staging = tmp_path / "staging"
    assert extract_zip(str(archive), str(staging), limit_names=True) == 1
    assert list((staging / "Game" / "What_").iterdir()) == [
        staging / "Game" / "What_" / "what_.txt"
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows forbids ? in filenames")
def test_extract_zip_limit_names_off_keeps_original_name(tmp_path: Path):
    archive = _make_zip(tmp_path / "orig.zip", [("Game/what?.txt", b"kept")])
    staging = tmp_path / "staging"
    assert extract_zip(str(archive), str(staging), limit_names=False) == 1
    assert (staging / "Game" / "what?.txt").read_bytes() == b"kept"


# ── Task 2.3: extract_tar mapping, hard links, symlinks ──


def test_extract_tar_maps_names_hard_links_and_symlinks(tmp_path: Path):
    f1 = tarfile.TarInfo("Game/save?.dat")
    f2 = tarfile.TarInfo("Game/a?.txt")
    f3 = tarfile.TarInfo("Game/a*.txt")
    f4 = tarfile.TarInfo("Game/Chapter 1: start.txt")
    f5 = tarfile.TarInfo("Game/CON.txt")

    hard = tarfile.TarInfo("Game/hard_copy.txt")
    hard.type = tarfile.LNKTYPE
    hard.linkname = "Game/a*.txt"

    sym = tarfile.TarInfo("Game/latest.dat")
    sym.type = tarfile.SYMTYPE
    sym.linkname = "save?.dat"

    archive = _make_tar_gz(
        tmp_path / "game.tar.gz",
        [
            (f1, b"save-data"),
            (f2, b"first"),
            (f3, b"second"),
            (f4, b"0123456789"),
            (f5, b"console"),
            (hard, None),
            (sym, None),
        ],
    )
    staging = tmp_path / "staging"
    count = extract_tar(str(archive), str(staging), limit_names=True)
    assert count == 7

    game = staging / "Game"
    assert (game / "save_.dat").read_bytes() == b"save-data"
    assert (game / "a_.txt").read_bytes() == b"first"
    assert (game / "a_ (2).txt").read_bytes() == b"second"
    assert (game / "Chapter 1_ start.txt").read_bytes() == b"0123456789"
    assert not (game / "Chapter 1").exists()
    assert (game / "_CON.txt").read_bytes() == b"console"
    assert (game / "hard_copy.txt").read_bytes() == b"second"
    assert (game / "latest.dat").read_bytes() == b"save-data"
    if sys.platform != "win32":
        assert os.readlink(game / "latest.dat") == "save_.dat"


def test_extract_tar_windows_refused_symlink_copies_mapped_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    f1 = tarfile.TarInfo("Game/save?.dat")
    sym = tarfile.TarInfo("Game/latest.dat")
    sym.type = tarfile.SYMTYPE
    sym.linkname = "save?.dat"
    archive = _make_tar_gz(tmp_path / "sym.tar.gz", [(f1, b"save-bytes"), (sym, None)])

    monkeypatch.setattr(ai, "_is_windows", lambda _p=None: True)

    def _refuse_symlink(*_args, **_kwargs):
        raise OSError("privilege not held")

    monkeypatch.setattr(os, "symlink", _refuse_symlink)
    staging = tmp_path / "staging"
    extract_tar(str(archive), str(staging), limit_names=True)

    link_copy = staging / "Game" / "latest.dat"
    assert link_copy.is_file() and not link_copy.is_symlink()
    assert link_copy.read_bytes() == b"save-bytes"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows forbids ? in filenames")
def test_extract_tar_limit_names_off_keeps_original_name(tmp_path: Path):
    f1 = tarfile.TarInfo("Game/save?.dat")
    archive = _make_tar_gz(tmp_path / "orig.tar.gz", [(f1, b"raw")])
    staging = tmp_path / "staging"
    assert extract_tar(str(archive), str(staging), limit_names=False) == 1
    assert (staging / "Game" / "save?.dat").read_bytes() == b"raw"


# ── Task 2.4: extract_with_tool on Linux with limit_names stops before extracting ──


@pytest.mark.skipif(sys.platform == "win32", reason="Linux-only early stop")
def test_extract_with_tool_linux_limit_names_stops_before_extraction(tmp_path: Path):
    seven_z = shutil.which("7z") or shutil.which("7zz")
    if not seven_z:
        pytest.skip("7z is not installed")

    src = tmp_path / "src"
    (src / "Game").mkdir(parents=True)
    (src / "Game" / "what?.txt").write_bytes(b"hello")
    (src / "Game" / "ok.txt").write_bytes(b"world")
    archive = tmp_path / "bad.7z"
    subprocess.run(
        [seven_z, "a", str(archive), "Game"],
        cwd=str(src),
        check=True,
        capture_output=True,
    )

    staging = tmp_path / "staging"
    staging.mkdir()
    lib_folder = str(tmp_path / "exfat_lib")
    with pytest.raises(ArchiveInstallError) as exc_info:
        extract_with_tool(
            seven_z,
            str(archive),
            str(staging),
            limit_names=True,
            target_folder=lib_folder,
        )
    message = str(exc_info.value)
    assert lib_folder in message
    assert "what?.txt" in message
    assert "different drive" in message
    assert list(staging.iterdir()) == []


# ── Task 2.5: 7-Zip on Windows adds -aou to x arguments ──


def test_extract_with_tool_windows_7zip_passes_aou_and_allows_reserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(ai, "_is_windows", lambda _p=None: True)
    monkeypatch.setattr(
        ai,
        "list_tool_entries",
        lambda *_a, **_k: ["Game/a?.txt", "Game/a*.txt", "Game/CON.txt"],
    )
    captured: list[list[str]] = []

    def fake_run(tool: str, args, env):
        captured.append(list(args))
        return subprocess.CompletedProcess([tool, *args], 0, "", "")

    monkeypatch.setattr(ai, "_run_tool", fake_run)
    staging = tmp_path / "staging"
    count = extract_with_tool(
        r"C:\Program Files\7-Zip\7z.exe",
        str(tmp_path / "game.7z"),
        str(staging),
        limit_names=True,
    )
    assert count == 3
    assert len(captured) == 1
    assert captured[0][0] == "x"
    assert "-y" in captured[0]
    assert "-aou" in captured[0]


def test_extract_with_tool_linux_7zip_does_not_pass_aou(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(ai, "_is_windows", lambda _p=None: False)
    monkeypatch.setattr(ai, "list_tool_entries", lambda *_a, **_k: ["Game/ok.txt"])
    captured: list[list[str]] = []

    def fake_run(tool: str, args, env):
        captured.append(list(args))
        return subprocess.CompletedProcess([tool, *args], 0, "", "")

    monkeypatch.setattr(ai, "_run_tool", fake_run)
    staging = tmp_path / "staging"
    extract_with_tool("/usr/bin/7z", str(tmp_path / "game.7z"), str(staging))
    assert len(captured) == 1
    assert "-aou" not in captured[0]


# ── Task 2.6: Mod installs via stage_archive ──


def test_stage_archive_maps_mod_names_when_drive_limits_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(ai, "drive_limits_names", lambda _folder: True)
    game_root = tmp_path / "game"
    game_root.mkdir()
    mod_zip = _make_zip(tmp_path / "mod.zip", [("mod/what?.rpy", b"label mod:\n")])

    staged_id = stage_archive(str(game_root), str(mod_zip))
    staged = Path(staging_dir(str(game_root), staged_id))
    assert (staged / "mod" / "what_.rpy").read_bytes() == b"label mod:\n"


# ── Task 2.7: Logging renamed entries ──


def test_extract_zip_logs_summary_with_up_to_five_examples(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    archive = _make_zip(
        tmp_path / "many.zip",
        [(f"Game/file{i}?.txt", b"x") for i in range(6)],
    )
    staging = tmp_path / "staging"
    with caplog.at_level(logging.INFO, logger="wlib.archive"):
        extract_zip(str(archive), str(staging), limit_names=True)

    info_lines = [r.message for r in caplog.records if r.levelno == logging.INFO]
    assert len(info_lines) == 1
    line = info_lines[0]
    assert "6" in line
    for i in range(5):
        assert f"Game/file{i}?.txt -> Game/file{i}_.txt" in line
    assert "Game/file5?.txt" not in line
    assert "…" in line


def test_extract_zip_does_not_log_when_no_names_changed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    archive = _make_zip(tmp_path / "clean.zip", [("Game/ok.txt", b"x")])
    staging = tmp_path / "staging"
    with caplog.at_level(logging.INFO, logger="wlib.archive"):
        extract_zip(str(archive), str(staging), limit_names=True)
    assert [r for r in caplog.records if r.levelno == logging.INFO] == []


def test_extract_zip_and_tar_map_reserved_names_when_abspath_resolves_dos_device(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    real_abspath = os.path.abspath

    def windows_device_abspath(path: os.PathLike[str] | str) -> str:
        # Windows GetFullPathNameW turns paths ending in a DOS device name
        # like CON.txt into \\.\CON.
        text = os.fspath(path)
        base = os.path.basename(text.replace("\\", "/")).split(".", 1)[0].upper()
        if base == "CON":
            return r"\\.\CON"
        return real_abspath(text)

    monkeypatch.setattr(os.path, "abspath", windows_device_abspath)

    zip_path = _make_zip(tmp_path / "dev.zip", [("Game/CON.txt", b"zip-dev")])
    zip_staging = tmp_path / "zip-staging"
    assert extract_zip(str(zip_path), str(zip_staging), limit_names=True) == 1
    assert (zip_staging / "Game" / "_CON.txt").read_bytes() == b"zip-dev"

    tar_path = _make_tar_gz(
        tmp_path / "dev.tar.gz", [(tarfile.TarInfo("Game/CON.txt"), b"tar-dev")]
    )
    tar_staging = tmp_path / "tar-staging"
    assert extract_tar(str(tar_path), str(tar_staging), limit_names=True) == 1
    assert (tar_staging / "Game" / "_CON.txt").read_bytes() == b"tar-dev"

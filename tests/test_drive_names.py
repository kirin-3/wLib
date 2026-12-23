# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for core.drive_names."""

from __future__ import annotations

import ast
import errno
import os
import sys
from pathlib import Path

import pytest

from core import drive_names
from core.drive_names import (
    NameMapper,
    drive_limits_names,
    has_unsafe_drive_part,
    path_needs_drive_mapping,
    windows_safe_link_target,
    windows_safe_part,
)


def test_drive_names_has_no_app_imports():
    source = Path(drive_names.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("core")
        elif isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith("core")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("CON.txt", "_CON.txt"),
        ("con", "_con"),
        ("Con.tar.gz", "_Con.tar.gz"),
        ("PRN", "_PRN"),
        ("AUX.dat", "_AUX.dat"),
        ("NUL", "_NUL"),
        ("NUL .txt", "_NUL .txt"),
        ("CON ", "_CON"),
        ("COM1", "_COM1"),
        ("com9.log", "_com9.log"),
        ("LPT1.txt", "_LPT1.txt"),
        ("LPT9", "_LPT9"),
        ("CONSOLE.txt", "CONSOLE.txt"),
        ("COM0", "COM0"),
        ("COM10", "COM10"),
        ("LPT0", "LPT0"),
        ("notes.", "notes"),
        ("notes...", "notes"),
        ("notes   ", "notes"),
        ("notes. . ", "notes"),
        ("  leading", "  leading"),
        ("what?.txt", "what_.txt"),
        ("Chapter 1: start.txt", "Chapter 1_ start.txt"),
        ('a<b>c:d"e|f?g*h', "a_b_c_d_e_f_g_h"),
        ("a??b", "a__b"),
        ("tab\there\nline\x00\x01\x1f.txt", "tab_here_line___.txt"),
        ("", "_"),
        ("...", "_"),
        ("   ", "_"),
        (". . ", "_"),
        ("normal-file_1.0.txt", "normal-file_1.0.txt"),
    ],
)
def test_windows_safe_part(raw: str, expected: str):
    assert windows_safe_part(raw) == expected


def test_name_mapper_numbering_and_existing_numbered_names():
    mapper = NameMapper()
    assert mapper.map("Game/a_.txt") == "Game/a_.txt"
    assert mapper.map("Game/a_ (2).txt") == "Game/a_ (2).txt"
    assert mapper.map("Game/a?.txt") == "Game/a_ (3).txt"
    assert mapper.map("Game/a*.txt") == "Game/a_ (4).txt"
    assert mapper.changes == [
        ("Game/a?.txt", "Game/a_ (3).txt"),
        ("Game/a*.txt", "Game/a_ (4).txt"),
    ]


def test_name_mapper_no_extension_and_last_extension():
    mapper = NameMapper()
    assert mapper.map("noext?") == "noext_"
    assert mapper.map("noext*") == "noext_ (2)"
    assert mapper.map("archive?.tar.gz") == "archive_.tar.gz"
    assert mapper.map("archive*.tar.gz") == "archive_.tar (2).gz"
    assert mapper.map(".hidden?") == ".hidden_"
    assert mapper.map(".hidden*") == ".hidden_ (2)"


def test_name_mapper_merges_folders_and_preserves_first_case():
    mapper = NameMapper()
    assert mapper.map("Game/X?/one.txt") == "Game/X_/one.txt"
    assert mapper.map("Game/x*/two.txt") == "Game/X_/two.txt"
    assert mapper.map("Game/x?/", is_dir=True) == "Game/X_"
    # File colliding with an earlier folder gets numbered.
    assert mapper.map("Game/x?") == "Game/x_ (2)"


def test_name_mapper_numbers_folder_after_earlier_file():
    mapper = NameMapper()
    assert mapper.map("Game/a?") == "Game/a_"
    assert mapper.map("Game/a*/x.txt") == "Game/a_ (2)/x.txt"
    # Later members of the same mapped folder reuse the numbered folder.
    assert mapper.map("Game/a*/", is_dir=True) == "Game/a_ (2)"
    assert mapper.map("Game/a</y.txt") == "Game/a_ (2)/y.txt"
    # A later file named like the numbered folder is numbered past it.
    assert mapper.map("Game/a_ (2)") == "Game/a_ (2) (2)"


def test_name_mapper_case_only_collision_after_mapping():
    mapper = NameMapper()
    assert mapper.map("Game/a?.txt") == "Game/a_.txt"
    assert mapper.map("Game/A*.txt") == "Game/A_ (2).txt"


def test_name_mapper_lookup_returns_earlier_mapped_path():
    mapper = NameMapper()
    assert mapper.map("Game/a?.txt") == "Game/a_.txt"
    assert mapper.map("Game/a*.txt") == "Game/a_ (2).txt"
    assert mapper.lookup("./Game/a*.txt") == "Game/a_ (2).txt"
    assert mapper.lookup("Game\\a?.txt") == "Game/a_.txt"
    assert mapper.lookup("Game/missing.txt") is None


def test_windows_safe_link_target_keeps_dot_segments():
    assert windows_safe_link_target("../What?/save?.dat") == "../What_/save_.dat"
    assert windows_safe_link_target("./CON.txt") == "./_CON.txt"
    assert windows_safe_link_target("a/b/c.txt") == "a/b/c.txt"


def test_has_unsafe_drive_part_and_path_needs_drive_mapping():
    assert has_unsafe_drive_part(["Game", "what?.txt"])
    assert not has_unsafe_drive_part(["Game", "what_.txt"])
    assert path_needs_drive_mapping("Game/Chapter 1: start.txt")
    assert path_needs_drive_mapping("Game/CON.txt")
    assert not path_needs_drive_mapping("Game/ok.txt")


def test_drive_limits_names_always_true_on_windows(tmp_path, monkeypatch):
    def _fail_open(*_args, **_kwargs):
        raise AssertionError("os.open should not be called on Windows")

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "open", _fail_open)
    assert drive_limits_names(str(tmp_path)) is True


def test_drive_limits_names_probe_einval_and_eilseq(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    seen: list[tuple[str, int]] = []

    def _raise_einval(path: str, flags: int, _mode: int = 0o777) -> int:
        seen.append((path, flags))
        raise OSError(errno.EINVAL, "Invalid argument")

    monkeypatch.setattr(os, "open", _raise_einval)
    assert drive_limits_names(str(tmp_path)) is True
    assert len(seen) == 1
    probe_name = os.path.basename(seen[0][0])
    assert probe_name.startswith(".wlib-name-probe-")
    for ch in '<>:"|?*':
        assert ch in probe_name
    assert seen[0][1] & os.O_CREAT
    assert seen[0][1] & os.O_EXCL

    if hasattr(errno, "EILSEQ"):

        def _raise_eilseq(*_args, **_kwargs) -> int:
            raise OSError(errno.EILSEQ, "Invalid or incomplete multibyte")

        monkeypatch.setattr(os, "open", _raise_eilseq)
        assert drive_limits_names(str(tmp_path)) is True


def test_drive_limits_names_probe_eacces_returns_false(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")

    def _raise_eacces(*_args, **_kwargs) -> int:
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(os, "open", _raise_eacces)
    assert drive_limits_names(str(tmp_path)) is False


def test_drive_limits_names_probe_success_cleans_up_file(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    created_paths: list[str] = []
    real_open = os.open

    # os.open is patched for the whole process: leave other callers alone.
    def _is_probe(path: object) -> bool:
        return os.path.dirname(str(path)) == str(tmp_path)

    def _recording_open(
        path: str, flags: int, mode: int = 0o777, *, dir_fd: int | None = None
    ) -> int:
        if not _is_probe(path):
            return real_open(path, flags, mode, dir_fd=dir_fd)
        created_paths.append(path)
        if os.name == "nt":
            # Windows cannot create <>:"|?* on disk; create a stand-in file to test cleanup.
            standin = str(tmp_path / "probe-standin")
            created_paths[-1] = standin
            return real_open(standin, flags, mode)
        return real_open(path, flags, mode)

    real_unlink = os.unlink

    def _recording_unlink(path: str, *, dir_fd: int | None = None) -> None:
        if os.name == "nt" and _is_probe(path):
            real_unlink(created_paths[-1])
        else:
            real_unlink(path, dir_fd=dir_fd)

    monkeypatch.setattr(os, "open", _recording_open)
    monkeypatch.setattr(os, "unlink", _recording_unlink)

    assert drive_limits_names(str(tmp_path)) is False
    assert len(created_paths) == 1
    assert not os.path.exists(created_paths[0])
    assert list(tmp_path.iterdir()) == []

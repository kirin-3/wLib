# SPDX-License-Identifier: GPL-3.0-or-later
"""Hints about a single game file that may not be the whole game."""

from __future__ import annotations

import builtins
import io
import os
import struct
import sys
import zipfile
from pathlib import Path

import pytest

from core import single_file
from core.single_file import INSTALLER, NEEDS_FILES, SELF_EXTRACTOR, source_hints

SEVEN_ZIP = b"7z\xbc\xaf\x27\x1c" + b"\0" * 32
RAR = b"Rar!\x1a\x07\x01\0" + b"\0" * 32


def build_pe(body: bytes = b"\0" * 512, overlay: bytes = b"") -> bytes:
    """A minimal PE file: one section that holds `body`, then `overlay`."""
    pe_at, optional = 0x80, 0xE0
    header = bytearray(0x200)
    header[:2] = b"MZ"
    header[0x3C:0x40] = struct.pack("<I", pe_at)
    header[pe_at : pe_at + 4] = b"PE\0\0"
    struct.pack_into("<HH", header, pe_at + 4, 0x14C, 1)
    struct.pack_into("<H", header, pe_at + 20, optional)
    table = pe_at + 24 + optional
    header[table : table + 5] = b".text"
    struct.pack_into("<II", header, table + 16, len(body), len(header))
    return bytes(header) + body + overlay


def _write(folder: Path, data: bytes, name: str = "Game.exe") -> str:
    path = folder / name
    _ = path.write_bytes(data)
    return str(path)


@pytest.mark.parametrize(
    ("data", "hints"),
    [
        (build_pe(), []),
        (build_pe(overlay=SEVEN_ZIP), [SELF_EXTRACTOR]),
        (build_pe(overlay=RAR), [SELF_EXTRACTOR]),
        (build_pe(overlay=b"\0" * 300 + SEVEN_ZIP), [SELF_EXTRACTOR]),
        (
            build_pe(
                overlay=b"\xef\xbb\xbf;!@Install@!UTF-8!\r\nTitle=x\r\n"
                + b";!@InstallEnd@!\r\n"
                + SEVEN_ZIP
            ),
            [SELF_EXTRACTOR],
        ),
        # Archive bytes somewhere else are game data.
        (build_pe(body=SEVEN_ZIP + b"\0" * 480), []),
        (build_pe(overlay=b"game data" + SEVEN_ZIP), []),
        (build_pe(body=b"\0" * 64 + b'name="JR.Inno.Setup"'), [INSTALLER]),
        (
            build_pe(
                body="This installation was built with Inno Setup.".encode("utf-16-le")
            ),
            [INSTALLER],
        ),
        (
            build_pe(overlay=b"\0" * 4 + b"\xef\xbe\xad\xdeNullsoftInst" + b"\0" * 16),
            [INSTALLER],
        ),
    ],
)
def test_program_hints(tmp_path: Path, data: bytes, hints: list[str]) -> None:
    assert source_hints(_write(tmp_path, data)) == hints


def test_zip_at_the_end_gives_no_hint(tmp_path: Path) -> None:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as zf:
        zf.writestr("game.dat", b"x" * 100)
    path = _write(tmp_path, build_pe(overlay=packed.getvalue()))
    assert zipfile.is_zipfile(path)
    assert source_hints(path) == []


@pytest.mark.parametrize(
    "beside",
    [
        ("UnityPlayer.dll",),
        ("Game_Data/",),
        ("renpy/", "lib/", "game/"),
        ("Game.pck",),
        ("www/",),
    ],
)
def test_files_beside_the_program(tmp_path: Path, beside: tuple[str, ...]) -> None:
    for name in beside:
        if name.endswith("/"):
            (tmp_path / name).mkdir()
        else:
            _ = (tmp_path / name).write_bytes(b"x")
    assert source_hints(_write(tmp_path, build_pe())) == [NEEDS_FILES]


def test_web_page_with_its_files_folder(tmp_path: Path) -> None:
    path = _write(tmp_path, b"<html>", "Story.html")
    assert source_hints(path) == []
    (tmp_path / "Story_files").mkdir()
    assert source_hints(path) == [NEEDS_FILES]


def test_unrelated_files_beside_the_program(tmp_path: Path) -> None:
    for name in ("Other.exe", "Other.zip", "Other.pck", "Notes.txt", "Movie.swf"):
        _ = (tmp_path / name).write_bytes(b"x")
    (tmp_path / "Other_Data").mkdir()
    assert source_hints(_write(tmp_path, build_pe())) == []
    assert source_hints(_write(tmp_path, b"FWS", "Game.swf")) == []


@pytest.mark.parametrize("length", [0, 1, 2, 0x3F, 0x40, 0x82, 0x90, 0x170, 0x200])
def test_truncated_file_gives_no_hint(tmp_path: Path, length: int) -> None:
    assert source_hints(_write(tmp_path, build_pe()[:length])) == []


def test_broken_headers_give_no_hint(tmp_path: Path) -> None:
    data = bytearray(build_pe(overlay=SEVEN_ZIP))
    data[0x3C:0x40] = b"\xff\xff\xff\xff"
    assert source_hints(_write(tmp_path, bytes(data))) == []
    data = bytearray(build_pe(overlay=SEVEN_ZIP))
    struct.pack_into("<H", data, 0x86, 65535)
    assert source_hints(_write(tmp_path, bytes(data))) == []


def test_unreadable_and_missing_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert source_hints(str(tmp_path / "gone" / "Game.exe")) == []
    path = _write(tmp_path, build_pe(overlay=SEVEN_ZIP))

    def refused(*_args: object, **_kwargs: object) -> object:
        raise PermissionError("no")

    monkeypatch.setattr(builtins, "open", refused)
    assert source_hints(path) == []


@pytest.mark.skipif(sys.platform == "win32", reason="NTFS files are not sparse here")
def test_large_file_is_read_in_part(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    size = 3 * 1024**3
    path = _write(tmp_path, build_pe(overlay=SEVEN_ZIP))
    os.truncate(path, size)
    read = 0

    class Counting(io.FileIO):
        def read(self, count: int | None = -1, /) -> bytes:
            nonlocal read
            data = super().read(count)
            read += len(data or b"")
            return data or b""

    def counting_open(name: str, _mode: str = "r") -> Counting:
        return Counting(name)

    monkeypatch.setattr(single_file, "open", counting_open, raising=False)
    assert source_hints(path) == [SELF_EXTRACTOR]
    assert 0 < read <= 2 * single_file.READ_LIMIT_BYTES

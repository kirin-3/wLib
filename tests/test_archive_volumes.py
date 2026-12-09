# SPDX-License-Identifier: GPL-3.0-or-later
"""DLsite's split format: `Game.part1.exe` (self-extracting) with `Game.partN.rar`."""

from __future__ import annotations

from pathlib import Path

import pytest

from core import archive_install
from core.archive_formats import (
    archive_family,
    archive_suffix,
    is_sfx_part,
    looks_like_archive,
)
from core.archive_install import archive_format, archive_stem, check_volume_set
from core.archive_volumes import volume_set

# The 1.1 file names DLsite gives a split work (Lutris and the recorded page).
NAMES = ("RJ01609862.part1.exe", "RJ01609862.part2.rar", "RJ01609862.part3.rar")


def _write(folder: Path, names: tuple[str, ...]) -> None:
    for name in names:
        (folder / name).write_bytes(
            b"MZ stub" if name.endswith(".exe") else b"Rar!\x1a\x07\x01\x00"
        )


def test_sfx_first_part_with_rar_parts_is_one_set(tmp_path: Path) -> None:
    _write(tmp_path, NAMES)
    for name in NAMES:
        volumes = volume_set(str(tmp_path / name))
        assert volumes is not None, name
        assert volumes.kind == "rar_parts"
        assert volumes.first == str(tmp_path / NAMES[0])
        assert volumes.parts == tuple(str(tmp_path / n) for n in NAMES)
        assert volumes.complete
    check_volume_set(volume_set(str(tmp_path / NAMES[1])))  # type: ignore[arg-type]


def test_missing_part_is_reported(tmp_path: Path) -> None:
    _write(tmp_path, (NAMES[0], NAMES[2]))
    volumes = volume_set(str(tmp_path / NAMES[0]))
    assert volumes is not None and volumes.missing == (2,)
    with pytest.raises(archive_install.ArchiveInstallError):
        check_volume_set(volumes)


def test_lone_part1_exe_is_a_program_not_a_set(tmp_path: Path) -> None:
    (tmp_path / "Setup.part1.exe").write_bytes(b"MZ")
    assert volume_set(str(tmp_path / "Setup.part1.exe")) is None


def test_sfx_part_names_and_signature() -> None:
    assert archive_suffix("RJ1.part1.exe") == ".exe"
    assert archive_family("RJ1.PART1.EXE") == "rar"
    assert is_sfx_part("RJ1.part12.exe") and not is_sfx_part("Game.exe")
    assert archive_suffix("Game.exe") == ""
    assert looks_like_archive(b"MZ\x90\x00", ".exe")
    assert not looks_like_archive(b"PK\x03\x04", ".exe")
    assert archive_format("/x/RJ01609862.part1.exe") == "rar"
    assert archive_stem("/x/RJ01609862.part1.exe") == "RJ01609862"


def test_install_opens_the_self_extracting_first_part(
    tmp_path: Path, monkeypatch
) -> None:
    _write(tmp_path, NAMES)
    opened: list[str] = []

    def tool(path: str, **_kwargs: object) -> tuple[str, str]:
        opened.append(path)
        return "", "stop here"

    monkeypatch.setattr(archive_install, "detect_archive_tool", tool)
    with pytest.raises(archive_install.ArchiveInstallError, match="stop here"):
        archive_install.extract_archive(
            str(tmp_path / NAMES[2]),
            str(tmp_path / "staging"),
            library_folder=str(tmp_path),
        )
    assert opened == [str(tmp_path / NAMES[0])]

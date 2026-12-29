# SPDX-License-Identifier: GPL-3.0-or-later
"""Errors of an install in another language: no part of them stays English."""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

import pytest

from core import archive_install as ai
from core import database


def _install(archive: Path, library: Path, password: str = "") -> str:
    with pytest.raises(ai.ArchiveInstallError) as failed:
        _ = ai.install_archive(
            str(archive),
            library_folder=str(library),
            pattern="{title}",
            title="Game",
            password=password,
        )
    return str(failed.value)


@pytest.fixture
def library(tmp_path: Path) -> Path:
    database.init_db()
    folder = tmp_path / "library"
    folder.mkdir()
    _ = database.update_setting("library_folder", str(folder))
    _ = database.update_setting("library_folders", f'["{folder}"]')
    return folder


@pytest.mark.parametrize(
    ("parts", "start"),
    [
        ((1, 3), "Part 2 of this multi-part archive is missing."),
        (
            (1, 9),
            "Parts 2⟦, ⟧3⟦, ⟧4⟦, ⟧5⟦, ⟧6… of this multi-part archive are missing.",
        ),
    ],
)
def test_missing_parts(tmp_path, library, in_language, parts, start):
    for number in parts:
        (tmp_path / f"game.7z.{number:03d}").write_bytes(b"7z\xbc\xaf\x27\x1c")
    shown = in_language()
    assert (
        shown(_install(tmp_path / "game.7z.001", library))
        == f"⟦{start} Download every part into the same folder first.⟧"
    )


def test_a_wrong_password(tmp_path, library, in_language):
    archive = tmp_path / "game.zip"
    with zipfile.ZipFile(archive, "w") as made:
        made.writestr("Game.exe", b"MZ" + bytes(200))
    data = bytearray(archive.read_bytes())
    # Bit 0 of the flags, in both headers of the file: it is encrypted.
    data[data.index(b"PK\x03\x04") + 6] |= 1
    data[data.index(b"PK\x01\x02") + 8] |= 1
    _ = archive.write_bytes(data)
    shown = in_language()
    assert shown(_install(archive, library)).startswith("⟦This archive needs")
    assert (
        shown(_install(archive, library, "other")) == "⟦The archive password is wrong.⟧"
    )


def test_too_little_space(tmp_path, library, in_language, monkeypatch):
    archive = tmp_path / "game.zip"
    with zipfile.ZipFile(archive, "w") as made:
        made.writestr("Game.exe", b"MZ")
    monkeypatch.setattr(ai, "uncompressed_size", lambda *_args, **_kwargs: 3 * 1024**3)
    usage = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(
        shutil, "disk_usage", lambda _path: usage._replace(free=1024**3)
    )
    shown = in_language("tr", {"common.units.gb": "{{number}} Go"})
    english = _install(archive, library)
    assert english.startswith("Not enough free space: need 3.")
    assert english.endswith(" GB, have 1.0 GB.")
    assert shown(english) == english.replace(" GB", " Go").replace(".0", ",0")


def test_an_install_step_in_the_language(in_language):
    from core.api import Api

    api = Api()
    api._set_archive_install_status(
        running=True, stage=ai.msg("add.progress.extracting"), done=1, total=4
    )
    status = api.get_archive_install_status()
    assert status["cancellable"] and status["measured"]
    assert in_language()(status)["stage"] == "⟦extracting⟧"

# SPDX-License-Identifier: GPL-3.0-or-later
"""RAR archives and tools that cannot unpack them."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

import core.archive_install as ai

# RAR 5, made with `rar a -ma5 -m3`: Game/game.sh and a compressed Game/data.txt.
COMPRESSED = Path(__file__).parent / "fixtures" / "rar" / "compressed-rar5.rar"

# `7z i` of Debian's 7zip, cut down: the formats list RAR either way.
INFO_WITHOUT_RAR = """
Formats:
 0  ......................  Rar5     rar r00   R a r ! 1A 07 01 00

Codecs:
 0  ED     30101 LZMA
"""
INFO_WITH_RAR = INFO_WITHOUT_RAR + " 1   D     40303 Rar3\n 1   D     40305 Rar5\n"


@pytest.fixture
def tools(monkeypatch):
    """Install tools by name; `7zz` has RAR support, `7z` has not."""
    installed: dict[str, str] = {}

    def run_tool(tool, args, _env):
        assert args == ["i"]
        info = INFO_WITH_RAR if tool.endswith("7zz") else INFO_WITHOUT_RAR
        return subprocess.CompletedProcess([tool], 0, info, "")

    monkeypatch.setattr(ai, "is_flatpak", lambda: False)
    monkeypatch.setattr(ai, "host_which", installed.get)
    monkeypatch.setattr(ai, "_run_tool", run_tool)
    return installed


@pytest.mark.parametrize(
    ("installed", "expected"),
    [
        (["7z", "7zz", "unrar", "bsdtar"], "7zz"),
        (["7z", "unrar", "bsdtar"], "unrar"),
        (["7z", "bsdtar"], "bsdtar"),
        # It still unpacks archives stored without compression.
        (["7z"], "7z"),
    ],
)
def test_rar_uses_a_tool_that_unpacks_it(tools, installed, expected):
    tools.update({name: f"/usr/bin/{name}" for name in installed})
    tool, error = ai.detect_archive_tool("game.rar", platform="linux")
    assert (tool, error) == (f"/usr/bin/{expected}", None)


def test_7z_archives_use_any_seven_zip(tools):
    tools.update({"7z": "/usr/bin/7z", "bsdtar": "/usr/bin/bsdtar"})
    tool, _error = ai.detect_archive_tool("game.7z", platform="linux")
    assert tool == "/usr/bin/7z"


@pytest.mark.skipif(sys.platform == "win32", reason="Debian's alternatives link")
def test_unrar_free_is_not_unrar(tools, tmp_path):
    (tmp_path / "unrar-free").touch()
    (tmp_path / "unrar").symlink_to(tmp_path / "unrar-free")
    tools["unrar"] = str(tmp_path / "unrar")
    tool, error = ai.detect_archive_tool("game.rar", platform="linux")
    assert tool is None
    assert error is not None and "Install unrar" in error


def test_installed_tools_unpack_a_compressed_rar_or_say_what_to_install(tmp_path):
    tool, error = ai.detect_archive_tool(str(COMPRESSED))
    if tool is None:
        pytest.skip(str(error))
    staging = tmp_path / "staging"
    try:
        ai.extract_archive(str(COMPRESSED), str(staging), library_folder=str(tmp_path))
    except ai.ArchiveInstallError as exc:
        assert "Install unrar" in str(exc)
    else:
        assert (staging / "Game" / "data.txt").stat().st_size == 17620


# `7z i` of Fedora's 7zip, cut down: no RAR format and no RAR codec.
INFO_WITHOUT_RAR_FORMAT = """
Formats:
 0  ...F..................  7z       7z            7 z BC AF 27 1C

Codecs:
 0  ED     30101 LZMA
"""


@pytest.mark.parametrize(
    ("name", "password", "info", "expected"),
    [
        ("game.rar", "", INFO_WITHOUT_RAR_FORMAT, "RPM Fusion) or bsdtar."),
        # bsdtar reads no password-protected or multi-part RAR archives.
        ("game.rar", "pw", INFO_WITHOUT_RAR_FORMAT, "RPM Fusion)."),
        ("game.part1.rar", "", INFO_WITHOUT_RAR_FORMAT, "RPM Fusion)."),
        # This 7-Zip knows the format, so the archive is damaged.
        ("game.rar", "", INFO_WITHOUT_RAR, "Cannot open the file as archive)"),
        ("game.7z", "", INFO_WITHOUT_RAR_FORMAT, "Cannot open the file as archive)"),
    ],
)
def test_listing_error_names_a_missing_rar_format(
    monkeypatch, tmp_path, name, password, info, expected
):
    archive = tmp_path / name
    archive.touch()
    (tmp_path / "game.part2.rar").touch()

    def run_tool(tool, args, _env):
        if args == ["i"]:
            return subprocess.CompletedProcess([tool], 0, info, "")
        error = f"ERROR: {name} : Cannot open the file as archive"
        return subprocess.CompletedProcess([tool], 2, "", error)

    monkeypatch.setattr(ai, "_run_tool", run_tool)
    with pytest.raises(ai.ArchiveInstallError) as caught:
        ai.list_tool_entries("/usr/bin/7z", str(archive), password=password)
    assert str(caught.value).endswith(expected)

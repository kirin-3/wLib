# SPDX-License-Identifier: GPL-3.0-or-later
"""An extraction tool the system kills: 7-Zip prints no error then, so the
message must not be its banner."""

from __future__ import annotations

import subprocess
import sys

import pytest

import core.archive_install as ai
from core import unpack_memory as um

MiB = um.MiB

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="processes end by signals on POSIX only"
)

# 7-Zip's output up to the moment the out-of-memory killer ended it.
BANNER = """
7-Zip 25.01 (x64) : Copyright (c) 1999-2025 Igor Pavlov : 2025-08-03

 64-bit locale=C.UTF-8 Threads:6 OPEN_MAX:1024, ASM

Scanning the drive for archives:
1 file, 1286670229 bytes (1228 MiB)

Extracting archive: /mnt/fctemp/game.7z
"""


def _killed(returncode: int = -9) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(["7z", "x"], returncode, BANNER, "")


def _failure(returncode: int, tool: str = "/usr/bin/7z", need: int = 0) -> str | None:
    error = ai._killed_failure(  # pyright: ignore[reportPrivateUsage]
        _killed(returncode), "Extraction failed", tool, need
    )
    return None if error is None else str(error)


@pytest.mark.parametrize("tool", ["/usr/bin/7z", "/usr/bin/unrar"])
def test_a_killed_tool_says_memory_and_how_much(tool):
    message = _failure(-9, tool, 1536 * MiB)
    assert message is not None
    assert "ran out of memory" in message and "SIGKILL" in message
    assert "about 1.5 GiB of memory" in message
    assert "Copyright" not in message


@pytest.mark.parametrize("need", [0, 16 * MiB])
def test_a_small_or_unknown_need_is_not_named(need):
    message = _failure(-9, need=need)
    assert message is not None and "needs about" not in message


def test_other_signals_and_exit_codes():
    assert _failure(-15) == "Extraction failed: 7z was stopped (SIGTERM)."
    assert _failure(2) is None
    assert _failure(137) is None


def test_a_host_tool_killed_from_the_flatpak(monkeypatch):
    """flatpak-spawn exits with 128 + the signal of the host process."""
    monkeypatch.setattr(ai, "is_flatpak", lambda: True)
    message = _failure(137)
    assert message is not None and "SIGKILL" in message
    assert _failure(2) is None
    assert _failure(255) is None  # 7-Zip: stopped by the user
    # The bundled 7-Zip runs in the sandbox, not through flatpak-spawn.
    assert _failure(137, ai.BUNDLED_7ZZ) is None


def test_extraction_reports_the_kill(tmp_path, monkeypatch):
    archive = tmp_path / "game.7z"
    _ = archive.write_bytes(b"7z")
    calls: list[str] = []

    def run(tool, args, env):
        calls.append(args[0])
        if args[0] == "l":
            listing = (
                f"Path = {archive}\nType = 7z\n\n----------\n"
                + f"Path = Game.exe\nSize = {4096 * MiB}\nMethod = LZMA2:2g\n"
            )
            return subprocess.CompletedProcess([tool, *args], 0, listing, "")
        return _killed()

    monkeypatch.setattr(ai, "_run_tool", run)
    monkeypatch.setattr(um, "measure", lambda platform=None: None)
    with pytest.raises(ai.ArchiveInstallError) as caught:
        _ = ai.extract_with_tool("7z", str(archive), str(tmp_path / "out"))
    assert "about 2.0 GiB of memory" in str(caught.value)
    assert calls == ["l", "x"]  # listed once

# SPDX-License-Identifier: GPL-3.0-or-later
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from core import exit_watchdog

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_SCRIPT = """
import sys, threading, time
from core import exit_watchdog

log_path, timeout, mode = sys.argv[1], float(sys.argv[2]), sys.argv[3]
assert exit_watchdog.arm(log_path, timeout)
if mode == "stuck":
    # A non-daemon thread that never ends holds interpreter exit.
    threading.Thread(target=lambda: time.sleep(600), name="stuck-worker").start()
"""


def _run(tmp_path: Path, timeout: float, mode: str) -> tuple[int, float, str, str]:
    log_path = tmp_path / "wlib.log"
    started = time.monotonic()
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT, str(log_path), str(timeout), mode],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": ROOT},
        capture_output=True,
        text=True,
        timeout=30,
    )
    log = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
    return result.returncode, time.monotonic() - started, log, result.stdout


def test_stuck_exit_is_dumped_and_ended(tmp_path: Path) -> None:
    code, elapsed, log, stdout = _run(tmp_path, 1.0, "stuck")

    assert code == 1
    assert elapsed < 10
    assert "Exit watchdog armed (1 s)." in stdout
    assert "Timeout (0:00:01)!" in log
    # One stack per thread: the stuck worker's sleep and the main thread's join.
    assert log.count("Thread 0x") >= 2
    assert "File " in log


def test_fast_exit_leaves_no_timeout_in_the_log(tmp_path: Path) -> None:
    code, elapsed, log, _stdout = _run(tmp_path, 5.0, "fast")

    assert code == 0
    assert elapsed < 5
    assert "Timeout" not in log


def test_arm_never_raises_when_the_log_cannot_be_opened(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "no-such-folder" / "wlib.log"

    assert exit_watchdog.arm(str(missing), 1.0) is False

    out = capsys.readouterr().out
    assert "Exit watchdog armed (1 s)." in out
    assert "Could not arm the exit watchdog" in out

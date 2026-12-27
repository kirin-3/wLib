# SPDX-License-Identifier: GPL-3.0-or-later
"""launches_blocked(): nothing starts while an NW.js version is removed."""

import os
import subprocess
import sys
import threading

import pytest

from core.game_run_lock import acquire_launch_lock, launches_blocked

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="flock is POSIX only")


def test_a_running_game_is_seen_and_does_not_hold_back_others():
    held = acquire_launch_lock(1)
    assert held is not None
    with launches_blocked() as idle:
        assert idle is False
        other = acquire_launch_lock(2)
        assert other is not None
    os.close(other)
    os.close(held)
    with launches_blocked() as idle:
        assert idle is True


def test_a_start_waits():
    result: list[int | None] = []
    worker = threading.Thread(target=lambda: result.append(acquire_launch_lock(1)))
    with launches_blocked() as idle:
        assert idle
        worker.start()
        worker.join(0.3)
        assert worker.is_alive()
    worker.join(5)
    assert result
    assert result[0] is not None
    os.close(result[0])


def test_a_game_of_another_process_is_seen():
    """The Steam runner is another process."""
    code = (
        "import sys; from core.game_run_lock import acquire_launch_lock as lock; "
        "from core import database; database.DB_PATH = sys.argv[1]; "
        "assert lock(5) is not None; print('held', flush=True); input()"
    )
    from core import database

    child = subprocess.Popen(
        [sys.executable, "-c", code, database.DB_PATH],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert child.stdin
    assert child.stdout
    assert child.stdout.readline() == "held\n"
    with launches_blocked() as idle:
        assert idle is False
    _ = child.communicate("\n", timeout=10)
    with launches_blocked() as idle:
        assert idle is True

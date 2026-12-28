# SPDX-License-Identifier: GPL-3.0-or-later
"""Cross-process game launch locks."""

from __future__ import annotations

import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from core.messages import msg

# Held alone while no game may start; each launch passes it once.
_GATE_NAME = "launch-gate"


def _runs_folder() -> Path:
    from core.database import DB_PATH

    folder = Path(DB_PATH).parent / "runs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _open(path: Path) -> int:
    return os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)


def acquire_launch_lock(game_id: int) -> int | None:
    """Reserve a game across GUI and runner processes for the full launch.

    Waits while `launches_blocked()` holds launches back.
    """
    import fcntl

    if game_id <= 0:
        raise ValueError(msg("internal.arguments.invalid_game_id_capital"))
    folder = _runs_folder()
    fd = _open(folder / f"{game_id}.lock")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # After the game's own lock: launches_blocked() takes the gate first
        # and then looks at the games, so one of the two sees the other.
        gate = _open(folder / _GATE_NAME)
        try:
            fcntl.flock(gate, fcntl.LOCK_SH)
        finally:
            os.close(gate)
        return fd
    except BlockingIOError:
        os.close(fd)
        return None
    except BaseException:
        os.close(fd)
        raise


@contextmanager
def launches_blocked() -> Generator[bool]:
    """Hold back new launches of every wLib process, also from Steam.

    Yields False when a game already runs or starts; launches go on then.
    """
    import fcntl

    folder = _runs_folder()
    gate = _open(folder / _GATE_NAME)
    try:
        fcntl.flock(gate, fcntl.LOCK_EX)
        idle = True
        for path in folder.glob("*.lock"):
            fd = _open(path)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                idle = False
                break
            finally:
                os.close(fd)
        if not idle:
            fcntl.flock(gate, fcntl.LOCK_UN)
        yield idle
    finally:
        os.close(gate)

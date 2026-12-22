# SPDX-License-Identifier: GPL-3.0-or-later
"""Long host programs (installers) that the user can cancel."""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress

from core.host_platform import host_command

# The Flatpak host supervisor sends SIGKILL to its group 4 seconds after SIGTERM,
# and looks once a second if the group is gone. Give it time to do that: once
# flatpak-spawn itself is killed, nothing here reaches the host processes.
_STOP_GRACE_SECONDS = 8.0
_POLL_SECONDS = 0.25


class JobCancelled(Exception):
    """The user cancelled the job."""


def check_cancel(cancel: threading.Event) -> None:
    if cancel.is_set():
        raise JobCancelled


def _group_alive(process: subprocess.Popen[bytes]) -> bool:
    _ = process.poll()  # reaps the leader, which would keep the group alive
    try:
        os.killpg(process.pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _stop_group(process: subprocess.Popen[bytes]) -> None:
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    deadline = time.monotonic() + _STOP_GRACE_SECONDS
    while _group_alive(process) and time.monotonic() < deadline:
        time.sleep(0.1)
    # Whatever ignored SIGTERM, also after the leader ended.
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    with suppress(subprocess.TimeoutExpired):
        _ = process.wait(timeout=5)


def run_host_job(
    command: Sequence[str],
    env: Mapping[str, str],
    cancel: threading.Event,
    *,
    stop_prefix: Callable[[], None],
    timeout: float | None = None,
) -> int:
    """Run `command` on the host and return its exit code.

    A set `cancel` stops the whole process tree and raises `JobCancelled`;
    running longer than `timeout` seconds stops it too and raises
    `subprocess.TimeoutExpired`. `stop_prefix` then ends what left the process
    group: the wineserver and Windows programs with their own session. A
    program that ends by itself returns its exit code, also with `cancel` set.
    """
    check_cancel(cancel)
    process = subprocess.Popen(
        host_command(command, env=env, supervise=True, keep_exit_code=True),
        env=dict(env),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        # Its own group, so the stop reaches every child and not wLib itself.
        start_new_session=True,
    )
    deadline = None if timeout is None else time.monotonic() + timeout
    while (exit_code := process.poll()) is None:
        cancelled = cancel.wait(_POLL_SECONDS)
        timed_out = deadline is not None and time.monotonic() >= deadline
        if (cancelled or timed_out) and process.poll() is None:
            _stop_group(process)
            stop_prefix()
            if cancelled:
                raise JobCancelled
            raise subprocess.TimeoutExpired(list(command), timeout or 0)
    return exit_code

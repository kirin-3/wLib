# SPDX-License-Identifier: GPL-3.0-or-later
"""The builder's lock files in the data folder.

- `serve.lock`: held for the whole life of `serve` and `run`, without
  waiting, so only one collecting process works on a data folder.
- `run.lock`: held during each step (one page or first post, or a publish).
  The builder gives it up for a moment at each checkpoint. Operator tools wait
  for it, up to `TOOL_LOCK_TIMEOUT_SECONDS`, and then run while the builder
  waits.
"""

import os
import sys
import threading
import time
from collections.abc import Callable, Generator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from typing import IO

from .config import LOCK_GAP_SECONDS, TOOL_LOCK_TIMEOUT_SECONDS

SERVE_LOCK = "serve.lock"
RUN_LOCK = "run.lock"

BUSY_MESSAGE = "builder busy: its current step did not end within {minutes} minutes"


def try_lock(handle: IO[str]) -> bool:
    """Take the lock without waiting; False when another holder has it."""
    # The builder runs on Linux; the Windows branch keeps the tests importable there.
    if sys.platform == "win32":
        import msvcrt  # pyright: ignore[reportUnreachable]

        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl

    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def unlock(handle: IO[str]) -> None:
    if sys.platform == "win32":
        import msvcrt  # pyright: ignore[reportUnreachable]

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return
    import fcntl

    fcntl.flock(handle, fcntl.LOCK_UN)


def _poll_lock(handle: IO[str], timeout: float | None) -> bool:
    deadline = None if timeout is None else time.monotonic() + timeout
    while not try_lock(handle):
        if deadline is not None and time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


class _LockTimeout(Exception):
    pass


def _raise_timeout(_signum: int, _frame: object) -> None:
    raise _LockTimeout


def wait_lock(handle: IO[str], timeout: float | None) -> bool:
    """Take the lock, waiting at most `timeout` seconds (None: no limit).

    It waits in a blocking `flock`, which the kernel wakes as soon as the
    holder lets go, so a short gap is enough. A `SIGALRM` timer ends the wait.
    """
    if sys.platform == "win32" or threading.current_thread() is not (
        threading.main_thread()
    ):
        # Signals reach only the main thread; elsewhere poll instead.
        return _poll_lock(handle, timeout)
    import fcntl
    import signal

    if timeout is None:
        fcntl.flock(handle, fcntl.LOCK_EX)
        return True
    previous = signal.signal(signal.SIGALRM, _raise_timeout)
    try:
        try:
            _ = signal.setitimer(signal.ITIMER_REAL, max(timeout, 0.001))
            fcntl.flock(handle, fcntl.LOCK_EX)
        finally:
            _ = signal.setitimer(signal.ITIMER_REAL, 0)
    except _LockTimeout:
        # The alarm may come just after the lock was taken; a second try
        # tells (flock on the same handle succeeds when it is ours).
        return try_lock(handle)
    finally:
        _ = signal.signal(signal.SIGALRM, previous)
    return True


def _open(folder: str, name: str) -> IO[str]:
    os.makedirs(folder, exist_ok=True)
    return open(os.path.join(folder, name), "a")


@contextmanager
def serve_lock(folder: str) -> Generator[bool]:
    """Yield False when another `serve` or `run` holds the data folder."""
    with _open(folder, SERVE_LOCK) as handle:
        yield try_lock(handle)


def serve_lock_held(folder: str) -> bool:
    """Whether a `serve` or `run` holds the data folder now."""
    if not os.path.exists(os.path.join(folder, SERVE_LOCK)):
        return False
    with _open(folder, SERVE_LOCK) as handle:
        if try_lock(handle):
            unlock(handle)
            return False
    return True


@contextmanager
def tool_lock(folder: str, timeout: float | None = None) -> Generator[bool]:
    """Wait for the builder's current step to end, then hold `run.lock`.

    Yields False when the step did not end within `timeout` seconds
    (default `TOOL_LOCK_TIMEOUT_SECONDS`)."""
    limit = TOOL_LOCK_TIMEOUT_SECONDS if timeout is None else timeout
    with _open(folder, RUN_LOCK) as handle:
        yield wait_lock(handle, limit)


def busy_message() -> str:
    return BUSY_MESSAGE.format(minutes=max(1, round(TOOL_LOCK_TIMEOUT_SECONDS / 60)))


class StepLock:
    """`run.lock`, held by the builder during each step.

    `gap()` (at each checkpoint) lets go of it for `gap_seconds`, so a tool
    waiting in `tool_lock` takes it, and then waits until the tool is done.
    `while_waiting` wraps each wait for the lock, e.g. to tell the watchdog
    that the builder waits for a tool and is not hung."""

    def __init__(
        self,
        folder: str,
        *,
        gap_seconds: float = LOCK_GAP_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        while_waiting: Callable[[], AbstractContextManager[object]] | None = None,
    ) -> None:
        self._handle: IO[str] = _open(folder, RUN_LOCK)
        self._gap: float = gap_seconds
        self._sleep: Callable[[float], None] = sleep
        self._while_waiting: Callable[[], AbstractContextManager[object]] = (
            while_waiting or nullcontext
        )
        self._held: bool = False

    def _acquire(self) -> None:
        if try_lock(self._handle):
            self._held = True
            return
        with self._while_waiting():
            _ = wait_lock(self._handle, None)
        self._held = True

    def _release(self) -> None:
        self._held = False
        unlock(self._handle)

    @contextmanager
    def held(self) -> Generator[None]:
        self._acquire()
        try:
            yield
        finally:
            self._release()

    def gap(self) -> None:
        if not self._held:
            return
        self._release()
        self._sleep(self._gap)
        self._acquire()

    def close(self) -> None:
        if self._held:
            self._release()
        self._handle.close()

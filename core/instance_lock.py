# SPDX-License-Identifier: GPL-3.0-or-later
"""The locks that keep two processes off one data folder.

Standard library only: main.py and the data folder step take these locks
before the rest of wLib is imported. The kernel frees a lock when its process
ends, also after a crash.
"""

from __future__ import annotations

import errno
import os
import sys
from typing import IO

from core.data_folder import make_data_folder
from core.host_platform import is_windows

INSTANCE_LOCK_FILE = ".wlib-instance.lock"
# In the default data folder. A Steam runner holds it shared for its whole
# life; a move of the data folder needs it alone.
DATA_USE_LOCK_FILE = ".wlib-data-use.lock"

# flock() errors that mean "this filesystem has no locks", not "already locked".
_NO_LOCK_SUPPORT = frozenset({errno.ENOLCK, errno.EOPNOTSUPP, errno.ENOSYS})


def lock_file(path: str, *, shared: bool = False) -> IO[bytes] | None:
    """Lock `path` until the returned file is closed; None when another process
    holds it. Creates the file, not its folder. Windows has no shared locks."""
    # Keep the lock file in place so all processes lock the same file.
    lock = open(path, "a+b")
    try:
        if sys.platform == "win32":
            import msvcrt  # pyright: ignore[reportUnreachable]

            _ = lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            kind = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
            fcntl.flock(lock.fileno(), kind | fcntl.LOCK_NB)
    except BaseException as exc:
        if (
            isinstance(exc, OSError)
            and exc.errno in _NO_LOCK_SUPPORT
            and not is_windows()
        ):
            # Some network and FUSE filesystems refuse file locks. Start
            # without the lock; the extension port still stops a second copy.
            print(
                f"[wLib] Data folder cannot be locked ({exc.strerror or exc}); continuing without the lock."
            )
            return lock
        lock.close()
        if isinstance(exc, BlockingIOError) or (
            isinstance(exc, OSError) and exc.errno == errno.EACCES and is_windows()
        ):
            return None
        raise
    return lock


def acquire_instance_lock(path: str) -> IO[bytes] | None:
    """Hold the data directory until the returned file is closed.

    Raises OSError also when it is a chosen folder that is missing."""
    make_data_folder(path)
    return lock_file(os.path.join(path, INSTANCE_LOCK_FILE))


def wait_for_previous_instance(argv: list[str]) -> None:
    """`--after-update <pid>`: let the old wLib finish its shutdown first (60 s limit)."""
    from core.app_update import parse_after_update_pid, wait_for_pid_exit

    pid = parse_after_update_pid(argv)
    if pid is None or pid == os.getpid():
        return
    print(f"[wLib] Waiting for the previous wLib (pid {pid}) to close...")
    if not wait_for_pid_exit(pid):
        print("[wLib] The previous wLib is still running; starting anyway.")

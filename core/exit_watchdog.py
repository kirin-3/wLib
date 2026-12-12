# SPDX-License-Identifier: GPL-3.0-or-later
"""End a wLib process that does not exit after its shutdown work is done.

`faulthandler` runs its timer on its own C thread, so it fires even when
Python threads are stuck or one holds the GIL. When the time is up it writes
`Timeout (0:00:20)!` and the stack of every thread to the app log, then
calls `_exit(1)`. A fast exit never reaches it.
"""

from __future__ import annotations

import faulthandler
from typing import TextIO

EXIT_LIMIT_SECONDS = 20.0

# faulthandler writes to the file's descriptor; keep the file open until exit.
_dump_file: TextIO | None = None


def arm(log_path: str, timeout: float = EXIT_LIMIT_SECONDS) -> bool:
    """Start the exit timer; True when it is armed. Never raises."""
    global _dump_file

    print(f"[wLib] Exit watchdog armed ({timeout:g} s).", flush=True)
    try:
        dump_file = open(log_path, "a", encoding="utf-8")
    except OSError as exc:
        print(f"[wLib] Could not arm the exit watchdog: {exc}", flush=True)
        return False
    try:
        faulthandler.dump_traceback_later(timeout, exit=True, file=dump_file)
    except (OSError, ValueError, RuntimeError) as exc:
        dump_file.close()
        print(f"[wLib] Could not arm the exit watchdog: {exc}", flush=True)
        return False
    if _dump_file is not None:
        _dump_file.close()
    _dump_file = dump_file
    return True

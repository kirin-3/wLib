# SPDX-License-Identifier: GPL-3.0-or-later
"""The library list of a start, built while the window still loads.

The page asks for the list about half a second after the database is ready.
Building it in that time saves the page the wait. The prepared list is handed
out once, and only when no connection, of any process, changed the database
since it was read; the caller builds a new one otherwise."""

from __future__ import annotations

import logging
import sqlite3
import sys
import threading
from collections.abc import Callable, Generator
from contextlib import closing, contextmanager
from typing import cast, final

from core import database

# A page that never asks must not keep the list in memory.
KEEP_SECONDS = 30.0


# The build runs beside the start of the window, which holds the main thread.
# With Python's 5 ms, each return from Qt to Python there waits that long.
_SWITCH_SECONDS = 0.0002


@contextmanager
def _yield_often() -> Generator[None]:
    before = sys.getswitchinterval()
    sys.setswitchinterval(_SWITCH_SECONDS)
    try:
        yield
    finally:
        sys.setswitchinterval(before)


def _data_version(conn: sqlite3.Connection) -> int:
    """Changes when another connection commits a change to the database."""
    row = cast(tuple[int], conn.execute("PRAGMA data_version").fetchone())
    return row[0]


@final
class FirstLibrary[Answer]:
    def __init__(self, *, keep_seconds: float = KEEP_SECONDS) -> None:
        self._keep_seconds = keep_seconds
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._wanted = threading.Event()
        self._answer: Answer | None = None

    def start(self, build: Callable[[], Answer]) -> None:
        thread = threading.Thread(
            target=self._run, args=(build,), name="first-library", daemon=True
        )
        with self._lock:
            self._thread = thread
        thread.start()

    def take(self) -> Answer | None:
        """The prepared answer, once; None when there is none or it is old."""
        with self._lock:
            thread, self._thread = self._thread, None
        if thread is None:
            return None
        self._wanted.set()
        thread.join()
        answer, self._answer = self._answer, None
        return answer

    def _run(self, build: Callable[[], Answer]) -> None:
        # The connection stays in this thread, also for the check at the end.
        try:
            with closing(database.get_connection()) as conn:
                before = _data_version(conn)
                with _yield_often():
                    answer = build()
                if (
                    self._wanted.wait(self._keep_seconds)
                    and _data_version(conn) == before
                ):
                    self._answer = answer
        except Exception:
            # get_games() builds the list itself and reports what is wrong.
            logging.exception("Failed to prepare the first library list")

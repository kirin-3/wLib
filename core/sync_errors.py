# SPDX-License-Identifier: GPL-3.0-or-later
"""Errors of a sync location, for the library file and for the pictures beside it."""

from __future__ import annotations

import errno
from collections.abc import Generator
from contextlib import contextmanager

from core.messages import msg

# A temporary file this old belongs to a wLib that was stopped while it wrote.
STALE_TEMPORARY_SECONDS = 60 * 60


class SyncError(Exception):
    def __init__(
        self,
        message: str,
        error_code: str = "location_unavailable",
        retry_after: float = 0.0,
    ) -> None:
        super().__init__(message)
        self.error_code: str = error_code
        # Seconds the provider asked us to wait before the next request.
        self.retry_after: float = retry_after


FOLDER_UNAVAILABLE = msg("sync.message.sync_folder_unavailable")
# EDQUOT is missing on Windows.
_FOLDER_FULL_ERRNOS = frozenset({errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)})
_FOLDER_NOT_WRITABLE_ERRNOS = frozenset({errno.EACCES, errno.EPERM, errno.EROFS})


def folder_error(exc: OSError) -> SyncError:
    """Turn a raw folder OSError into a SyncError the user can read.

    A disconnected network or FUSE mount raises ENOTCONN, EIO, ESTALE or
    EHOSTDOWN; those and every other errno mean the folder cannot be reached.
    """
    if exc.errno in _FOLDER_FULL_ERRNOS:
        return SyncError(msg("sync.message.disk_with_sync_folder_full"), "folder_full")
    if exc.errno in _FOLDER_NOT_WRITABLE_ERRNOS:
        return SyncError(
            msg("sync.message.wlib_cannot_write_to_sync_folder"),
            "folder_not_writable",
        )
    return SyncError(FOLDER_UNAVAILABLE, "location_unavailable")


@contextmanager
def folder_errors() -> Generator[None]:
    try:
        yield
    except OSError as exc:
        raise folder_error(exc) from exc

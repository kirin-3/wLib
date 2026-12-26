# SPDX-License-Identifier: GPL-3.0-or-later
"""Failure codes for queued downloads.

The workers report failures as user-facing strings. The queue turns them into
one of the codes below; the UI owns the sentence and the actions for each code
(`ui/src/utils/downloadQueue.ts`). Only `network` retries automatically.
"""

from __future__ import annotations

NETWORK = "network"
REMOVED = "removed"
QUOTA = "quota"
CHALLENGE = "challenge"
INVALID = "invalid"
FILE_TYPE = "file_type"
DISK = "disk"
WRITE = "write"
DOWNLOAD_ROOT_MISSING = "download_root_missing"
SIGN_IN = "sign_in"
EXTENSION = "extension"
NEEDS_BROWSER = "needs_browser"
CHECK_TIMEOUT = "check_timeout"
PERMISSION = "permission"
MIRROR_GONE = "mirror_gone"
NO_FILE = "no_file"
ENGINE = "engine"
UNKNOWN = "unknown"

MSG_NEEDS_BROWSER = "Continue in browser to get a new download link"

CODES = (
    NETWORK,
    REMOVED,
    QUOTA,
    CHALLENGE,
    INVALID,
    FILE_TYPE,
    DISK,
    WRITE,
    DOWNLOAD_ROOT_MISSING,
    SIGN_IN,
    EXTENSION,
    NEEDS_BROWSER,
    CHECK_TIMEOUT,
    PERMISSION,
    MIRROR_GONE,
    NO_FILE,
    ENGINE,
    UNKNOWN,
)
RETRYABLE = frozenset({NETWORK})

# (code, prefixes): the first message prefix that matches, case-insensitively, wins.
_PREFIXES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        NETWORK,
        (
            "network error",
            "rpdl is unavailable",
            "f95zone returned http",
        ),
    ),
    (
        REMOVED,
        (
            "link expired or removed",
            "rpdl torrent not found",
        ),
    ),
    (
        QUOTA,
        (
            "transfer quota or rate limit reached",
            "rpdl rate limit reached",
        ),
    ),
    (CHALLENGE, ("blocked by a challenge",)),
    (
        INVALID,
        (
            "file invalid",
            "invalid torrent",
            "rpdl sent an invalid response",
            "unsupported",
            "mega link is missing its key",
            "invalid mega download url",
            "pixeldrain folder links are not supported",
            "pixeldrain returned an unexpected response",
            "split archives are not supported",
            "this buzzheavier link cannot be downloaded in-app",
        ),
    ),
    (FILE_TYPE, ("file type not supported",)),
    (DISK, ("not enough disk space", "free disk space")),
    (WRITE, ("could not save the download", "files could not be written")),
    (DOWNLOAD_ROOT_MISSING, ("download folder not available",)),
    (NO_FILE, ("no file found",)),
    (
        SIGN_IN,
        (
            "sign in to rpdl",
            "sign in to f95zone",
            "sign in to lewdcorner",
            "mega session expired",
            "pixeldrain rejected your api key",
        ),
    ),
    (
        EXTENSION,
        (
            "open a browser with",
            "update the wlib extension",
            "the browser extension disconnected",
        ),
    ),
    (NEEDS_BROWSER, (MSG_NEEDS_BROWSER.lower(),)),
    (
        CHECK_TIMEOUT,
        (
            "resolving the link timed out",
            "the browser window was closed before the link resolved",
            "finish the lewdcorner check",
        ),
    ),
    (PERMISSION, ("enable buzzheavier downloads", "turn on lewdcorner downloads")),
    (
        MIRROR_GONE,
        (
            "mirror no longer available",
            "download link is unavailable",
            "game has no f95zone thread",
            "this game has no available thread for downloads",
            "lewdcorner thread not found",
        ),
    ),
    (
        ENGINE,
        (
            "torrent downloads are unavailable",
            "torrent engine keeps stopping",
        ),
    ),
)


def classify(message: str) -> str:
    """The failure code for a worker's error message."""
    lower = message.strip().lower()
    for code, prefixes in _PREFIXES:
        if lower.startswith(prefixes):
            return code
    return UNKNOWN


def retryable(code: str) -> bool:
    return code in RETRYABLE

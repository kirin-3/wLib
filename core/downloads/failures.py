# SPDX-License-Identifier: GPL-3.0-or-later
"""Failure codes for queued downloads.

The workers report failures as user-facing strings. The queue turns them into
one of the codes below; the UI owns the sentence and the actions for each code
(`ui/src/utils/downloadQueue.ts`). Only `network` retries automatically.
"""

from __future__ import annotations

import re

from core.messages import Message, msg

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

MSG_NEEDS_BROWSER = msg("downloads.message.continue_in_browser_to_get_new")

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
    (
        DISK,
        (
            "not enough disk space",
            "free disk space",
        ),
    ),
    (
        WRITE,
        (
            "could not save the download",
            "files could not be written",
        ),
    ),
    (
        DOWNLOAD_ROOT_MISSING,
        ("download folder not available",),
    ),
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
    (
        PERMISSION,
        (
            "enable buzzheavier downloads",
            "turn on lewdcorner downloads",
        ),
    ),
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


# (hint, words): what the page says and offers beside the code. It cannot read
# the text itself, which is in the language of the user. The first one that has
# one of its words in the message wins, so the most specific ones come first.
_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("lc_check", ("lewdcorner check",)),
    ("lc_sign_in", ("lc_login_required", "sign in to lewdcorner")),
    ("lc_downloads_off", ("lewdcorner downloads",)),
    ("lc_plus", ("lc_plus_required", "lc plus thread")),
    # The error says all there is to say.
    ("lc_switch", ("lewdcorner switch",)),
    ("complete", ("local only", "turned off in settings")),
    ("disk_space", ("disk space",)),
    ("not_saved", ("could not save the download",)),
    ("quota", ("quota",)),
    ("buzzheavier_off", ("permission", "buzzheavier downloads")),
    ("sign_in", ("sign in", "login")),
    ("timed_out", ("timed out",)),
    ("challenge", ("challenge",)),
    ("open_in_browser", ("unsupported", "open in browser", "split archive")),
    ("extension", ("extension", "open a browser")),
)
_OLD_EXTENSION = "update the wlib extension"
# `file_type_problem()` names its messages so. `_alone` is the reason as a sentence.
_FILE_TYPE = "downloads.file_type."
_FILE_TYPE_PREFIX = re.compile(r"^file type not supported:?\s*", re.I)


def hint(message: str) -> str:
    """What a worker's error message is about, for the page; "" for nothing special."""
    lower = message.strip().lower()
    if lower.startswith(_OLD_EXTENSION):
        return "old_extension"
    for name, words in _HINTS:
        if any(word in lower for word in words):
            if name != "sign_in":
                return name
            if "rpdl" in lower:
                return "rpdl_sign_in"
            return "f95_sign_in" if "f95zone" in lower else name
    return ""


def with_hint(answer: dict[str, object]) -> dict[str, object]:
    """A refusal with the `error_hint` of its error."""
    if answer.get("success") or not answer.get("error"):
        return answer
    found = hint(str(answer["error"]))
    return {**answer, "error_hint": found} if found else answer


def file_type_detail(message: str) -> str:
    """Why wLib cannot install this type of file, as a sentence of its own."""
    if isinstance(message, Message) and message.name.startswith(_FILE_TYPE):
        kind = message.name.removeprefix(_FILE_TYPE)
        return msg(f"downloads.file_type.{kind}_alone", **message.values)
    prefix = _FILE_TYPE_PREFIX.match(message)
    if prefix is None:
        return ""
    # From a wLib that did not save the name of the message.
    detail = message[prefix.end() :].removesuffix(".")
    if not detail:
        return ""
    if not detail.startswith("wLib"):
        detail = detail[0].upper() + detail[1:]
    return f"{detail}."


def retryable(code: str) -> bool:
    return code in RETRYABLE

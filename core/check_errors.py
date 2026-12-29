# SPDX-License-Identifier: GPL-3.0-or-later
"""What a failed update check is about, for the page.

The page explains a failed check in plain words (`updateCheckErrorText()` in
`ui/src/utils/updateCheck.ts`). It cannot read the error itself, which is in
the language of the user, so this module recognizes the English one, and the
errors of Python, and names the case.
"""

from __future__ import annotations

import re

from core.messages import Message

RATE_LIMITED = "rate_limited"
BLOCKED = "blocked"
LOGIN_REQUIRED = "login_required"
NOT_FOUND = "not_found"
TIMEOUT = "navigation_timeout"
NETWORK_ERROR = "network_error"

_HTTP_STATUS = re.compile(r"\bHTTP(?: Error)? (\d{3})\b", re.I)
_WAIT_SECONDS = re.compile(r"try again in (\d+) seconds?", re.I)
_LEWDCORNER = re.compile(r"lewdcorner", re.I)
_RATE_LIMIT = re.compile(r"rate limit|too many requests", re.I)
_TIMED_OUT = re.compile(r"timed out|timeout", re.I)
_NETWORK = re.compile(
    r"name or service not known|temporary failure in name resolution|getaddrinfo"
    + r"|nodename nor servname|network is unreachable|no route to host"
    + r"|connection (?:refused|reset|aborted)|remote end closed|urlopen error"
    + r"|certificate|ssl|eof occurred",
    re.I,
)
_NO_ANSWER = re.compile(r"could not be reached|did not answer", re.I)
_CHECK_FAILED = re.compile(r"^update check failed(?: to start)?:\s*", re.I)

# (error code, words): only F95Zone, in the order in which the page asks. The
# codes and HTTP numbers that decide before some of them stand in `_f95_code()`.
_F95_BLOCKED = re.compile(r"anti-bot|challenge|cloudflare|just a moment", re.I)
_F95_LOGIN = re.compile(r"login is required|must be logged.in|sign in to f95zone", re.I)
_F95_NOT_FOUND = re.compile(r"thread not found|could not be found", re.I)
_F95_OTHER: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("unexpected_reply", re.compile(r"unexpected reply", re.I)),
    (NETWORK_ERROR, _NETWORK),
    ("check_interrupted", re.compile(r"^update check interrupted", re.I)),
    ("run_failed", re.compile(r"^update check failed", re.I)),
    ("some_failed", re.compile(r"^some games could not be checked", re.I)),
    ("batch_no_answer", re.compile(r"^batch update check failed", re.I)),
)
# A provider that gave no answer. The page has one sentence for them.
_UNREACHABLE = frozenset(
    {
        "ryuugames_unreachable",
        "vndb_unreachable",
        "vndb_error",
        "steam_error",
        "scraper_error",
    }
)


def _provider_code(error: str, code: str, status: int) -> str:
    """The case of a site other than F95Zone and LewdCorner."""
    if code == RATE_LIMITED or status == 429:
        return code
    if _RATE_LIMIT.search(error):
        return RATE_LIMITED
    if code in (BLOCKED, "server_error") or status == 403 or status >= 500:
        return code
    if code in (TIMEOUT, "timeout"):
        return code
    if _TIMED_OUT.search(error):
        return TIMEOUT
    if _NETWORK.search(error):
        return NETWORK_ERROR
    if code in _UNREACHABLE:
        return code
    if code == NETWORK_ERROR or _NO_ANSWER.search(error):
        return "unreachable"
    return code


def _f95_code(error: str, code: str, status: int) -> str:
    if code == RATE_LIMITED or status == 429:
        return code
    if _RATE_LIMIT.search(error):
        return RATE_LIMITED
    if code == BLOCKED or _F95_BLOCKED.search(error):
        return BLOCKED
    if code == LOGIN_REQUIRED or _F95_LOGIN.search(error):
        return LOGIN_REQUIRED
    if code == NOT_FOUND or status == 404:
        return code
    if _F95_NOT_FOUND.search(error):
        return NOT_FOUND
    if status == 403:
        return code
    if code == TIMEOUT or _TIMED_OUT.search(error):
        return TIMEOUT
    if status >= 500 or code in ("server_error", "extract_failed", "db_write_failed"):
        return code
    for name, words in _F95_OTHER:
        if words.search(error):
            return name
    # Not the network, by what the error says.
    return "" if code == NETWORK_ERROR else code


def error_fields(error: str, code: str = "", site: str = "") -> dict[str, object]:
    """`error_code` of a failed check, with what the page needs beside it:

    - `http_status` when the error names one,
    - `retry_after`, the seconds that F95Zone asked for,
    - `error_reason`, the part of a failed run that says why.
    """
    raw = str(error).strip()
    fields: dict[str, object] = {"error_code": code}
    if not raw:
        return fields
    match = _HTTP_STATUS.search(raw)
    status = int(match[1]) if match else 0
    if status:
        fields["http_status"] = status
    if site == "lc" or code.startswith("lc_"):
        return fields
    if _LEWDCORNER.search(raw):
        fields["error_code"] = "lc_check"
        return fields
    if site and site != "f95":
        fields["error_code"] = _provider_code(raw, code, status)
        return fields
    fields["error_code"] = found = _f95_code(raw, code, status)
    if found == RATE_LIMITED or status == 429:
        wait = _WAIT_SECONDS.search(raw)
        if wait:
            fields["retry_after"] = int(wait[1])
    elif found == "run_failed":
        reason = _CHECK_FAILED.sub("", raw)
        if isinstance(error, Message):
            # Without a reason, the message itself.
            found_reason = error.values.get("reason", error)
            reason = found_reason if isinstance(found_reason, str) else reason
        fields["error_reason"] = reason
    return fields


def explained(result: dict[str, object]) -> dict[str, object]:
    """A result of a check with the fields of its error, if it has one."""
    error = result.get("error")
    if not isinstance(error, str) or not error:
        return result
    code, site = result.get("error_code"), result.get("site")
    return {
        **result,
        **error_fields(
            error,
            code if isinstance(code, str) else "",
            site if isinstance(site, str) else "",
        ),
    }

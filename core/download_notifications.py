# SPDX-License-Identifier: GPL-3.0-or-later
"""Desktop notifications about downloads (change close-to-tray, design D9).

The hidden page is frozen, so Python tells the user that a download is ready
or needs them. The queue reports each change (`on_attention`); changes within
`GROUP_SECONDS` share one notification.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import final

from core.downloads import failures

DOWNLOAD_NOTIFICATIONS_SETTING = "download_notifications"
DOWNLOADS_ROUTE = "/downloads"
GROUP_SECONDS = 3.0

# The page has the full sentence with its actions (`failureInfo()` in
# `ui/src/utils/downloadQueue.ts`); this is the short reason.
REASONS: dict[str, str] = {
    failures.NETWORK: "the host stopped responding",
    failures.REMOVED: "the file is no longer available",
    failures.QUOTA: "the host's transfer limit was reached",
    failures.CHALLENGE: "the host asks for a check in the browser",
    failures.INVALID: "the file cannot be used",
    failures.FILE_TYPE: "wLib cannot install this file type",
    failures.DISK: "there is not enough disk space",
    failures.WRITE: "wLib could not write the file",
    failures.DOWNLOAD_ROOT_MISSING: "the download folder is not available",
    failures.SIGN_IN: "you need to sign in again",
    failures.EXTENSION: "it needs the browser extension",
    failures.NEEDS_BROWSER: "it continues in the browser",
    failures.CHECK_TIMEOUT: "the check in the browser was not finished",
    failures.PERMISSION: "a permission in the browser extension is off",
    failures.MIRROR_GONE: "the download link is no longer offered",
    failures.NO_FILE: "no downloaded file was found",
    failures.ENGINE: "the torrent engine stopped",
}
BROWSER_CHECK_REASON = "the host asks for a check in the browser"
OTHER_REASON = "the download failed"


@dataclass(frozen=True)
class Change:
    title: str
    ready: bool
    mod: bool = False
    reason: str = ""
    # The part of the game ("Season 2"), when the download names one.
    part: str = ""

    @property
    def name(self) -> str:
        return f"{self.title} ({self.part})" if self.part else self.title


def change_from_job(info: Mapping[str, object], title: str) -> Change:
    ready = info.get("state") == "ready"
    code = str(info.get("error_code") or "")
    if ready:
        reason = ""
    elif not code and info.get("reason") == "browser_check":
        reason = BROWSER_CHECK_REASON
    else:
        reason = REASONS.get(code, OTHER_REASON)
    part = info.get("part")
    return Change(
        title or "A game",
        ready,
        info.get("mod") is True,
        reason,
        part if isinstance(part, str) else "",
    )


def _names(changes: Sequence[Change]) -> str:
    titles = list(dict.fromkeys(change.name for change in changes))
    text = ", ".join(titles[:2])
    return text + (f" and {len(titles) - 2} more" if len(titles) > 2 else "")


def _ready_text(changes: Sequence[Change]) -> str:
    if len(changes) == 1:
        change = changes[0]
        return (
            f"A mod for {change.title} is ready"
            if change.mod
            else f"{change.name} is ready to install"
        )
    if all(change.mod for change in changes):
        return f"{len(changes)} mods are ready"
    kind = "downloads" if any(change.mod for change in changes) else "games"
    return f"{len(changes)} {kind} are ready to install"


def build_notification(changes: Sequence[Change]) -> tuple[str, str] | None:
    """Title and body for the collected changes."""
    ready = [change for change in changes if change.ready]
    stuck = [change for change in changes if not change.ready]
    if stuck and not ready:
        if len(stuck) == 1:
            change = stuck[0]
            name = f"A mod for {change.title}" if change.mod else change.name
            return "Download needs you", f"{name}: {change.reason}"
        return f"{len(stuck)} downloads need you", _names(stuck)
    if not ready:
        return None
    if stuck:
        more = (
            f"{stuck[0].name} needs you: {stuck[0].reason}"
            if len(stuck) == 1
            else f"{len(stuck)} downloads need you: {_names(stuck)}"
        )
        return _ready_text(ready), more
    if len(ready) == 1:
        return "Download finished", _ready_text(ready)
    return _ready_text(ready), _names(ready)


@final
class DownloadNotifier:
    def __init__(
        self,
        read: Callable[[str], Change | None],
        send: Callable[[str, str], None],
        wanted: Callable[[], bool],
        *,
        start_timer: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        """`read` gives the text parts of a job, `wanted` says whether the user
        is away and the setting is on."""
        self._read = read
        self._send = send
        self._wanted = wanted
        self._start_timer = start_timer or _start_timer
        self._lock = threading.Lock()
        # The last state of each job that changed.
        self._waiting: dict[str, str] = {}

    def on_attention(self, job_id: str, state: str) -> None:
        """Runs on a queue thread; returns at once."""
        with self._lock:
            first = not self._waiting
            self._waiting[job_id] = state
        if first:
            self._start_timer(self.flush)

    def flush(self) -> None:
        """Send what was collected now (also before wLib quits)."""
        with self._lock:
            waiting, self._waiting = self._waiting, {}
        if not waiting:
            return
        try:
            if not self._wanted():
                return
            changes = [
                change
                for job_id, state in waiting.items()
                # A retry or a removal in the meantime needs no notification.
                if (change := self._read(job_id)) is not None
                and change.ready == (state == "ready")
            ]
            text = build_notification(changes)
            if text is not None:
                self._send(*text)
        except Exception as exc:
            print(f"[wLib] Could not send a download notification: {exc}")


def _start_timer(run: Callable[[], None]) -> None:
    timer = threading.Timer(GROUP_SECONDS, run)
    timer.daemon = True
    timer.start()

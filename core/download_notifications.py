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

from core.desktop_notify import some_names
from core.downloads import failures
from core.messages import msg, msg_count

DOWNLOAD_NOTIFICATIONS_SETTING = "download_notifications"
DOWNLOADS_ROUTE = "/downloads"
GROUP_SECONDS = 3.0

# The page has the full sentence with its actions (`failureInfo()` in
# `ui/src/utils/downloadQueue.ts`); this is the short reason.
REASONS: dict[str, str] = {
    failures.NETWORK: msg("notice.reason.network"),
    failures.REMOVED: msg("notice.reason.removed"),
    failures.QUOTA: msg("notice.reason.quota"),
    failures.CHALLENGE: msg("notice.reason.browser_check"),
    failures.INVALID: msg("notice.reason.unusable"),
    failures.FILE_TYPE: msg("notice.reason.file_type"),
    failures.DISK: msg("notice.reason.disk"),
    failures.WRITE: msg("notice.reason.write"),
    failures.DOWNLOAD_ROOT_MISSING: msg("notice.reason.folder_missing"),
    failures.SIGN_IN: msg("notice.reason.sign_in"),
    failures.EXTENSION: msg("notice.reason.needs_extension"),
    failures.NEEDS_BROWSER: msg("notice.reason.needs_browser"),
    failures.CHECK_TIMEOUT: msg("notice.reason.check_timeout"),
    failures.PERMISSION: msg("notice.reason.permission"),
    failures.MIRROR_GONE: msg("notice.reason.link_gone"),
    failures.NO_FILE: msg("notice.reason.no_file"),
    failures.ENGINE: msg("notice.reason.torrent_engine"),
}
BROWSER_CHECK_REASON = msg("notice.reason.browser_check")
OTHER_REASON = msg("notice.reason.other")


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
        title or msg("common.message.a_game"),
        ready,
        info.get("mod") is True,
        reason,
        part if isinstance(part, str) else "",
    )


def _names(changes: Sequence[Change]) -> str:
    return some_names(list(dict.fromkeys(change.name for change in changes)))


def _ready_text(changes: Sequence[Change]) -> str:
    if len(changes) == 1:
        change = changes[0]
        if change.mod:
            return msg("notice.mod_ready", title=change.title)
        return msg("notice.game_ready", title=change.name)
    if all(change.mod for change in changes):
        return msg_count("notice.mods_ready", len(changes))
    if any(change.mod for change in changes):
        return msg_count("notice.downloads_ready", len(changes))
    return msg_count("notice.games_ready", len(changes))


def build_notification(changes: Sequence[Change]) -> tuple[str, str] | None:
    """Title and body for the collected changes."""
    ready = [change for change in changes if change.ready]
    stuck = [change for change in changes if not change.ready]
    if stuck and not ready:
        if len(stuck) == 1:
            change = stuck[0]
            name = (
                msg("notice.mod_for", title=change.title) if change.mod else change.name
            )
            return (
                msg("notice.download_needs_you"),
                msg("common.named_reason", name=name, reason=change.reason),
            )
        return msg_count("notice.downloads_need_you", len(stuck)), _names(stuck)
    if not ready:
        return None
    if stuck:
        more = (
            msg(
                "notice.needs_you_because",
                title=stuck[0].name,
                reason=stuck[0].reason,
            )
            if len(stuck) == 1
            else msg_count(
                "notice.downloads_need_you_named", len(stuck), names=_names(stuck)
            )
        )
        return _ready_text(ready), more
    if len(ready) == 1:
        return msg("notice.download_finished"), _ready_text(ready)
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

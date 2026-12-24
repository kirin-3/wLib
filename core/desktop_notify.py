# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import html
import json
import logging
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable, Sequence

from core.host_platform import host_command, host_which, is_windows

logger = logging.getLogger(__name__)


def build_update_summary(
    updated_titles: Sequence[str],
    completed_titles: Sequence[str],
    abandoned_titles: Sequence[str] = (),
) -> tuple[str, str] | None:
    counts: list[str] = []
    if updated_titles:
        counts.append(
            f"{len(updated_titles)} game update{'s' if len(updated_titles) != 1 else ''}"
        )
    if completed_titles:
        counts.append(
            f"{len(completed_titles)} wishlist game{'s' if len(completed_titles) != 1 else ''} completed"
        )
    if abandoned_titles:
        counts.append(
            f"{len(abandoned_titles)} game{'s' if len(abandoned_titles) != 1 else ''} abandoned"
        )
    if not counts:
        return None
    # A game can be in two lists (a new build and the Abandoned prefix); name it once.
    titles = list(
        dict.fromkeys([*updated_titles, *completed_titles, *abandoned_titles])
    )
    body = ", ".join(titles[:2])
    if len(titles) > 2:
        body += f" and {len(titles) - 2} more"
    return ", ".join(counts), body


def build_nothing_new(checked: int, failed: int, error: str = "") -> tuple[str, str]:
    """The end of a check from the tray that found nothing."""
    if failed and not checked:
        return "Update check failed", "No game could be checked."
    if error and not failed:
        return "Update check failed", error
    body = f"wLib checked {checked} game{'s' if checked != 1 else ''}."
    if failed:
        body += f" {failed} could not be checked."
    return "No new game updates", body


def _send(title: str, body: str) -> None:
    try:
        notify_send = host_which("notify-send")
        if notify_send:
            try:
                result = subprocess.run(
                    host_command(
                        [notify_send, "--app-name=wLib", "--", title, html.escape(body)]
                    ),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
                if result.returncode == 0:
                    return
            except (OSError, subprocess.TimeoutExpired):
                logger.debug("notify-send failed", exc_info=True)
        # Prefer the runtime's gdbus: Flatpak grants direct session-bus access.
        gdbus = shutil.which("gdbus")
        host_gdbus = False
        if not gdbus:
            gdbus = host_which("gdbus")
            host_gdbus = True
        if not gdbus:
            return
        command = [
            gdbus,
            "call",
            "--session",
            "--dest",
            "org.freedesktop.Notifications",
            "--object-path",
            "/org/freedesktop/Notifications",
            "--method",
            "org.freedesktop.Notifications.Notify",
            "--",
            "wLib",
            "0",
            "",
            json.dumps(title, ensure_ascii=False),
            json.dumps(html.escape(body), ensure_ascii=False),
            "[]",
            "{}",
            "-1",
        ]
        result = subprocess.run(
            host_command(command) if host_gdbus else command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=5,
            check=False,
        )
        if result.returncode != 0:
            logger.debug("Desktop notification service unavailable")
    except Exception:
        logger.debug("Desktop notification failed", exc_info=True)


# On Windows the tray icon shows the notification (core/tray.py). It gets the
# title, the body and the page that a click opens.
_tray_sender: Callable[[str, str, str], None] | None = None


def set_tray_sender(sender: Callable[[str, str, str], None] | None) -> None:
    global _tray_sender
    _tray_sender = sender


def send_notification(title: str, body: str, route: str = "/updates") -> None:
    """Best effort. `route` is the page of the app that a click opens, where
    the system tells wLib about clicks (Windows)."""
    if is_windows():
        sender = _tray_sender
        if sender is not None:
            try:
                sender(title, body, route)
            except Exception:
                logger.debug("Windows notification failed", exc_info=True)
        return
    if not sys.platform.startswith("linux"):
        return
    try:
        threading.Thread(target=_send, args=(title, body), daemon=True).start()
    except Exception:
        logger.debug("Could not start desktop notification sender", exc_info=True)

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
from core.i18n import shown
from core.messages import msg, msg_count, msg_join, msg_list

logger = logging.getLogger(__name__)


def build_update_summary(
    updated_titles: Sequence[str],
    completed_titles: Sequence[str],
    abandoned_titles: Sequence[str] = (),
) -> tuple[str, str] | None:
    counts: list[str] = []
    if updated_titles:
        counts.append(msg_count("notice.game_updates", len(updated_titles)))
    if completed_titles:
        counts.append(msg_count("notice.wishlist_completed", len(completed_titles)))
    if abandoned_titles:
        counts.append(msg_count("notice.games_abandoned", len(abandoned_titles)))
    if not counts:
        return None
    # A game can be in two lists (a new build and the Abandoned prefix); name it once.
    titles = list(
        dict.fromkeys([*updated_titles, *completed_titles, *abandoned_titles])
    )
    return msg_list(counts), some_names(titles)


def some_names(names: Sequence[str]) -> str:
    """ "A, B and 3 more"."""
    text = msg_list(names[:2])
    if len(names) <= 2:
        return text
    return msg("common.names_and_more", names=text, number=len(names) - 2)


def build_nothing_new(checked: int, failed: int, error: str = "") -> tuple[str, str]:
    """The end of a check from the tray that found nothing."""
    if failed and not checked:
        return msg("notice.update_check_failed"), msg("notice.no_game_checked")
    if error and not failed:
        return msg("notice.update_check_failed"), error
    body: list[str] = [msg_count("notice.checked_games", checked)]
    if failed:
        body.append(msg_count("notice.games_not_checked", failed))
    return msg("notice.no_new_updates"), msg_join(body)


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
    the system tells wLib about clicks (Windows). It shows in the language in
    use."""
    title, body = shown(title), shown(body)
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

# SPDX-License-Identifier: GPL-3.0-or-later
"""Whether the page of a window in the tray may be unloaded, and what it needs
to come back as it was.

The page is the only one that knows about unsaved input, so it says itself
whether it may go (ui/src/utils/pageResume.ts), each few seconds until it is
frozen. A frozen page cannot change its answer. No answer means no.

The state to come back to stays in memory: a new start of wLib never restores
an old view. core/ui_events.py does the unloading.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from typing import cast, final

MAX_STATE_BYTES = 256 * 1024
# The reason of a page that only waits for an answer (utils/pageResume.ts).
REQUEST_OPEN = "a request has no answer yet"  # i18n-ignore: for the log


def _fits(state: object) -> bool:
    try:
        return len(json.dumps(state)) <= MAX_STATE_BYTES
    except (TypeError, ValueError):
        return False


@final
class PageUnload:
    """The methods may be called from any thread."""

    def __init__(self, idle: Callable[[], str]) -> None:
        """`idle` is the backend's part of the rule: "", or what still needs a
        loaded page."""
        self._idle = idle
        self._lock = threading.Lock()
        self._allowed = False
        self._reason = "the page has not answered"  # i18n-ignore: for the log
        self._state: object = None
        # A page was unloaded, and the next one continues it.
        self._resume = False
        # The page loads again, and the next one has not asked for its state.
        self._loads = False
        self._told = ""

    # --- the page ---------------------------------------------------------

    def report(self, allowed: bool, reason: str, state: object) -> None:
        if allowed and not _fits(state):
            allowed, reason = (
                False,
                "its state is too large",
            )  # i18n-ignore: for the log
        with self._lock:
            if self._loads:
                # Chromium hides a page before it goes, so the old one still
                # says what it says in the tray.
                return
            self._allowed = allowed
            self._reason = reason or "the page says no"  # i18n-ignore: for the log
            self._state = state if allowed else None
            self._resume = False

    def load_again(self, state: object) -> None:
        """The visible page loads once more, for example in another language.
        It said before that nothing would be lost. Without a state that fits,
        the next page is a fresh one."""
        if state is not None and not _fits(state):
            state = None
        with self._lock:
            self._allowed = False
            self._reason = "the page has not answered"  # i18n-ignore: for the log
            self._resume = state is not None
            self._state = state
            self._loads = True

    def stays(self) -> None:
        """The page could not load again after all."""
        with self._lock:
            self._resume = self._loads = False
            self._state = None

    def window_shown(self) -> None:
        """The user can use the page again: its answer is worth nothing now."""
        with self._lock:
            if self._resume:
                return
            self._allowed = False
            self._reason = "the page has not answered"  # i18n-ignore: for the log
            self._state = None

    def take_resume(self) -> dict[str, object]:
        """For a page that loads. The state stays until the new page reports,
        so a page that had to load twice still gets it."""
        with self._lock:
            self._loads = False
            return {
                "success": True,
                "resumed": self._resume,
                "state": self._state if self._resume else None,
            }

    # --- the window -------------------------------------------------------

    def may_unload(self) -> bool:
        with self._lock:
            allowed, reason = self._allowed, self._reason
        if allowed:
            try:
                reason = self._idle()
            except Exception as exc:
                reason = f"{type(exc).__name__}: {exc}"
            allowed = not reason
        if not allowed and reason != self._told:
            print(f"[wLib] The hidden page stays loaded: {reason}.")
        self._told = "" if allowed else reason
        return allowed

    def answer_is_old(self) -> bool:
        """The page froze while one request was on its way. Its next answer can
        be yes, but a frozen page gives none."""
        with self._lock:
            return not self._allowed and self._reason == REQUEST_OPEN

    def unloaded(self) -> bool:
        """The page goes now. False when its answer changed meanwhile."""
        with self._lock:
            if not self._allowed:
                return False
            self._allowed = False
            self._resume = True
            return True


def page_state(value: object) -> dict[str, object] | None:
    """The state from the page, or None when it is no JSON object."""
    if not isinstance(value, dict):
        return None
    return cast(dict[str, object], value)

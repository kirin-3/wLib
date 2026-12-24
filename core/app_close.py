# SPDX-License-Identifier: GPL-3.0-or-later
"""What closing the main window does (change close-to-tray, designs D1 to D5).

PyWebView ends every window through the same `closing` event: the X button,
a shutdown signal and a restart of wLib. `CloseController.on_closing()` is the
only handler that may refuse it, and `request_quit()` is the only way to end
wLib from code: it marks the exit first, so it can never end in the tray.

The controller has no Qt and no database code. `main.py` and the bridge give
it its effects as functions.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal, final

from core.running_work import WorkItem

CLOSE_BEHAVIOR_SETTING = "close_behavior"
CloseChoice = Literal["ask", "finish", "tray", "quit"]
CloseDecision = Literal["quit", "ask", "finish", "tray"]
CHOICES: tuple[CloseChoice, ...] = ("ask", "finish", "tray", "quit")
DEFAULT_CHOICE: CloseChoice = "ask"

# The page has this long to show the question. Work slows the computer down,
# and a page that misses the limit loses that work.
ASK_SECONDS = 8.0
CHECK_SECONDS = 2.0
# No work for this long ends a wLib that runs only to finish its work. The gap
# covers one job that starts after another, or downloads that wait for a game.
IDLE_SECONDS = 10.0
# A panel that restarts brings its tray back within seconds.
TRAY_GONE_SECONDS = 60.0
# After the desktop said that the session ends, a close is part of that.
SESSION_END_SECONDS = 60.0


def normalize_choice(value: object) -> CloseChoice:
    """The stored value; an unknown one counts as "ask"."""
    for choice in CHOICES:
        if choice == value:
            return choice
    return DEFAULT_CHOICE


def decide_close(
    choice: CloseChoice,
    work: Sequence[WorkItem],
    tray_available: bool,
    gaming_mode: bool,
    quitting: bool,
) -> CloseDecision:
    if quitting or gaming_mode or choice == "quit":
        return "quit"
    if choice == "tray" and tray_available:
        return "tray"
    if not work:
        return "quit"
    # Without a tray, "always keep in the tray" only finishes the work.
    return "ask" if choice == "ask" else "finish"


def _nothing() -> None:
    return None


@dataclass
class CloseEffects:
    """What the controller does to the app. None of them may block."""

    work: Callable[[], Sequence[WorkItem]]
    hide: Callable[[], None]
    show: Callable[[], None]
    destroy: Callable[[], None]
    # Post the question to the page; may read titles from the database.
    ask: Callable[[Sequence[WorkItem]], None]
    tray_available: Callable[[], bool] = lambda: False
    gaming_mode: Callable[[], bool] = lambda: False
    # wLib works on without a window and without a tray icon. No work: it waits
    # for downloads that the user paused in the tray.
    notify_running: Callable[[Sequence[WorkItem]], None] = lambda _work: None
    # The window was hidden or shown, or the choice changed.
    changed: Callable[[], None] = _nothing


@final
class CloseController:
    def __init__(
        self,
        effects: CloseEffects,
        choice: object = DEFAULT_CHOICE,
        *,
        clock: Callable[[], float] = time.monotonic,
        run_thread: bool = True,
    ) -> None:
        self._effects = effects
        self._clock = clock
        self._run_thread = run_thread
        # Re-entrant: hiding the window can call back into the controller.
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._choice: CloseChoice = normalize_choice(choice)
        self._quitting = False
        self._session_end: float | None = None
        self._ask_until: float | None = None
        self._asking = False
        self._hidden = False
        # Hidden only until the work is done ("finish"), not in the tray.
        self._finishing = False
        # Started without a window: it stays also without work, and without a
        # tray it shows its window instead of quitting.
        self._started_hidden = False
        self._tray_gone_since: float | None = None
        self._idle_since: float | None = None
        self._notified = False
        self._paused_from_tray = False

    # --- state ------------------------------------------------------------

    @property
    def choice(self) -> CloseChoice:
        return self._choice

    @property
    def hidden(self) -> bool:
        return self._hidden

    @property
    def quitting(self) -> bool:
        return self._quitting

    @property
    def asking(self) -> bool:
        return self._asking

    @property
    def finishing(self) -> bool:
        """wLib runs without its window only until its work is done."""
        return (
            self._hidden
            and not self._started_hidden
            and (self._finishing or self._tray_lost())
        )

    def tray_wanted(self) -> bool:
        """The rule for the tray icon: while hidden, or always for "tray"."""
        return not self._quitting and (self._hidden or self._choice == "tray")

    def set_choice(self, value: object) -> None:
        with self._lock:
            self._choice = normalize_choice(value)
        self._effects.changed()

    # --- closing ----------------------------------------------------------

    def on_closing(self) -> bool:
        """The window is about to close. False keeps wLib running.

        Runs on the GUI thread, so it reads memory only.
        """
        with self._lock:
            quitting = self._quitting or self._session_ends()
            if self._asking and not quitting:
                # Still one question. A page that died meanwhile answers
                # neither, so this close has its own time limit. The window can
                # be minimized by now, and a frozen page shows nothing.
                self._effects.show()
                self._ask(self._effects.work())
                return False
            work = () if quitting else self._effects.work()
            decision = decide_close(
                self._choice,
                work,
                self._effects.tray_available(),
                self._effects.gaming_mode(),
                quitting,
            )
            if decision == "quit":
                self._quitting = True
                self._asking = False
                self._wake.set()
                return True
            if decision == "ask":
                # A question in a minimized window would not be seen.
                self._effects.show()
                self._ask(work)
            else:
                self._hide(finishing=decision == "finish", work=work)
            return False

    def session_ending(self) -> bool:
        """The desktop session ends, and wLib with it."""
        with self._lock:
            return self._session_ends()

    def _session_ends(self) -> bool:
        return (
            self._session_end is not None
            and self._clock() - self._session_end < SESSION_END_SECONDS
        )

    def _ask(self, work: Sequence[WorkItem]) -> None:
        self._asking = True
        self._ask_until = self._clock() + ASK_SECONDS
        ask = self._effects.ask
        if self._run_thread:
            threading.Thread(
                target=ask, args=(work,), name="wlib-close-ask", daemon=True
            ).start()
        else:
            ask(work)
        self._start()

    def question_shown(self) -> bool:
        """The page shows the question: no time limit any more."""
        with self._lock:
            if not self._asking:
                return False
            self._ask_until = None
            return True

    def answer(self, answer: object) -> bool:
        """The answer to the question: "keep", "quit" or anything else (cancel).
        False when there is no question."""
        with self._lock:
            if not self._asking:
                return False
            self._asking = False
            self._ask_until = None
            if answer == "keep":
                self._hide(finishing=True, work=self._effects.work())
        if answer == "quit":
            self.request_quit()
        return True

    # --- hidden -----------------------------------------------------------

    def start_hidden(self) -> None:
        """wLib starts without its window (`--hidden`): like "tray", until the
        user opens it."""
        with self._lock:
            self._hidden = True
            self._started_hidden = True
            self._finishing = False
        self._effects.changed()
        self._start()

    def _hide(self, *, finishing: bool, work: Sequence[WorkItem]) -> None:
        self._hidden = True
        self._started_hidden = False
        self._finishing = finishing
        self._idle_since = None
        self._notified = False
        self._paused_from_tray = False
        self._tray_gone_since = None
        self._effects.hide()
        self._effects.changed()
        if finishing and work and not self._effects.tray_available():
            self._notify(work)
        self._start()

    def window_shown(self) -> None:
        """The window is visible again: nothing quits by itself any more."""
        with self._lock:
            was_hidden = self._hidden
            self._hidden = False
            self._started_hidden = False
            self._finishing = False
            self._paused_from_tray = False
        if was_hidden:
            self._effects.changed()

    def paused_from_tray(self, paused: bool) -> None:
        """ "Pause all" in the tray keeps wLib running until "Resume all"."""
        with self._lock:
            self._paused_from_tray = paused
            self._idle_since = None

    def _notify(self, work: Sequence[WorkItem]) -> None:
        if not self._notified:
            self._notified = True
            self._effects.notify_running(work)

    # --- quitting ---------------------------------------------------------

    def request_quit(self) -> None:
        """End wLib. The one way to do it from code; never hides, never asks."""
        with self._lock:
            self._quitting = True
            self._asking = False
            self._ask_until = None
            self._wake.set()
        self._effects.changed()
        self._effects.destroy()

    def session_ends(self) -> None:
        """The desktop session ends (Qt's `commitDataRequest`): a close that
        follows is not the user's. The user can still stop a shutdown."""
        with self._lock:
            self._session_end = self._clock()

    # --- the checks while hidden or asking --------------------------------

    def _tray_lost(self) -> bool:
        return (
            self._tray_gone_since is not None
            and self._clock() - self._tray_gone_since >= TRAY_GONE_SECONDS
        )

    def _start(self) -> None:
        if self._run_thread and self._thread is None:
            self._thread = threading.Thread(
                target=self._watch, name="wlib-close", daemon=True
            )
            self._thread.start()
        self._wake.set()

    def _watch(self) -> None:
        while True:
            self.check()
            with self._lock:
                if self._quitting or not (self._hidden or self._asking):
                    self._thread = None
                    return
                wait = CHECK_SECONDS
                if self._ask_until is not None:
                    wait = min(wait, max(0.0, self._ask_until - self._clock()))
                self._wake.clear()
            _ = self._wake.wait(wait)

    def check(self) -> None:
        """One check. The thread calls it about every two seconds."""
        # Read before the lock: the GUI thread takes it when the window shows.
        work = self._read_work()
        with self._lock:
            if self._quitting:
                return
            if self._ask_until is not None and self._clock() >= self._ask_until:
                print(
                    "[wLib] The window did not show the question about running "
                    + "work in time; quitting."
                )
            elif not self._hidden:
                return
            elif not self._finished(work):
                if self._started_hidden and self._tray_lost():
                    # A wLib that nobody can see must not run on.
                    print("[wLib] This desktop has no tray; showing the window.")
                    self._effects.show()
                return
            else:
                print("[wLib] The work is done; quitting.")
        self.request_quit()

    def _read_work(self) -> Sequence[WorkItem] | None:
        """The work, or None when no rule needs it now."""
        if not self._hidden or not (
            self._finishing or self._tray_gone_since is not None
        ):
            return None
        if self._started_hidden:
            return None
        try:
            return self._effects.work()
        except Exception as exc:
            print(f"[wLib] Could not read the running work: {exc}")
            return ()

    def _finished(self, work: Sequence[WorkItem] | None) -> bool:
        """Whether a wLib without its window has nothing left to wait for."""
        now = self._clock()
        if self._effects.tray_available():
            self._tray_gone_since = None
        elif self._tray_gone_since is None:
            self._tray_gone_since = now
        if work is None or not self.finishing:
            self._idle_since = None
            return False
        if work:
            if self._tray_lost():
                self._notify(work)
            self._idle_since = None
            return False
        if self._paused_from_tray:
            if self._tray_lost():
                self._notify(work)
            self._idle_since = None
            return False
        if self._idle_since is None:
            self._idle_since = now
        return now - self._idle_since >= IDLE_SECONDS

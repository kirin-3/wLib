# SPDX-License-Identifier: GPL-3.0-or-later
"""The question "Keep wLib running?" (core/app_close.py)."""

from __future__ import annotations

from collections.abc import Callable

from core.api_mixins.base import ApiBase
from core.background import OPEN_PAGE_EVENT, UPDATES_ROUTE
from core.app_close import CLOSE_BEHAVIOR_SETTING, CloseController
from core.bridge_exposure import python_only
from core.messages import msg
from core.page_unload import page_state

# What "Remember my choice" stores for an answer; Cancel stores nothing.
_REMEMBERED = {"keep": "finish", "quit": "quit"}


class ClosingMixin(ApiBase):
    @python_only
    def install_close_control(
        self,
        window: object,
        *,
        destroy: Callable[[], None],
        hide: Callable[[], None],
        icon_path: str,
        gaming_mode: Callable[[], bool],
        start_hidden: bool = False,
        session_end: Callable[[], None] = lambda: None,
    ) -> CloseController:
        """Connect the main window and the tray. `main.py` calls it once."""
        return self._background.install(
            window,
            destroy=destroy,
            hide=hide,
            icon_path=icon_path,
            gaming_mode=gaming_mode,
            start_hidden=start_hidden,
            session_end=session_end,
        )

    @python_only
    def show_failed_app_update(self) -> None:
        """A hidden wLib restarted for an update that did not happen."""
        self._post_ui_event(OPEN_PAGE_EVENT, {"path": UPDATES_ROUTE})

    @python_only
    def stop_close_control(self) -> None:
        self._background.stop()

    def report_page_state(
        self, may_unload: object = None, reason: object = None, state: object = None
    ) -> dict[str, object]:
        """The hidden page says whether it may be unloaded. `state` is what it
        needs to come back as it was (core/page_unload.py)."""
        known = page_state(state)
        self._background.page.report(
            may_unload is True and known is not None,
            reason if isinstance(reason, str) else "",
            known,
        )
        return {"success": True}

    def take_page_resume(self) -> dict[str, object]:
        """For a page that loads: `resumed` when wLib had unloaded the one
        before, with its state."""
        return self._background.page.take_resume()

    def close_request_shown(self) -> dict[str, object]:
        """The page shows the question. Without this call wLib quits after a
        few seconds, so a page that hangs cannot block closing."""
        close = self._background.close
        return {"success": close is not None and close.question_shown()}

    def answer_close_request(
        self, answer: object = None, remember: object = False
    ) -> dict[str, object]:
        """`answer` is "keep", "quit" or "cancel"."""
        if answer not in ("keep", "quit", "cancel"):
            return {"success": False, "error": msg("internal.closing.choose_answer")}
        close = self._background.close
        if close is None or not close.asking:
            return {"success": False, "error": msg("frame.message.wlib_not_closing")}
        choice = _REMEMBERED.get(str(answer))
        if remember is True and choice is not None:
            from core.database import update_setting

            try:
                update_setting(CLOSE_BEHAVIOR_SETTING, choice)
                close.set_choice(choice)
            except Exception as exc:
                # The answer still counts.
                print(f"[wLib] Could not remember the close choice: {exc}")
        return {"success": close.answer(answer)}

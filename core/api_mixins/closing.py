# SPDX-License-Identifier: GPL-3.0-or-later
"""The question "Keep wLib running?" (core/app_close.py)."""

from __future__ import annotations

from collections.abc import Callable

from core.api_mixins.base import ApiBase
from core.app_close import CLOSE_BEHAVIOR_SETTING, CloseController
from core.bridge_exposure import python_only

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
    ) -> CloseController:
        """Connect the main window and the tray. `main.py` calls it once."""
        return self._background.install(
            window,
            destroy=destroy,
            hide=hide,
            icon_path=icon_path,
            gaming_mode=gaming_mode,
        )

    @python_only
    def stop_close_control(self) -> None:
        self._background.stop()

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
            return {"success": False, "error": "Choose an answer"}
        close = self._background.close
        if close is None or not close.asking:
            return {"success": False, "error": "wLib is not closing"}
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

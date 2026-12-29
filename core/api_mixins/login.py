# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings: "Start wLib when I log in" (core/login_entry.py)."""

from __future__ import annotations

from core.api_mixins.base import ApiBase
from core.bridge_exposure import python_only
from core.messages import msg


class LoginMixin(ApiBase):
    def get_login_entry(self) -> dict[str, object]:
        """What the system does at login. `reason` says why it cannot be turned
        on ("" when it can); an entry of this wLib can always be turned off."""
        from core.login_entry import this_wlib

        state = this_wlib().state()
        tray = self._background.tray_available()
        return {
            "success": True,
            "enabled": state.enabled,
            "reason": state.reason or ("" if tray else "tray"),
            "other_copy": state.other_copy,
            "tray_available": tray,
        }

    def set_login_entry(self, enabled: object = None) -> dict[str, object]:
        from core.login_entry import LoginEntryError, this_wlib

        if not isinstance(enabled, bool):
            return {"success": False, "error": msg("internal.login.choose_on_or_off")}
        if enabled and not self._background.tray_available():
            return {
                "success": False,
                "error": msg("settings.message.desktop_has_no_tray"),
            }
        entry = this_wlib()
        try:
            if enabled:
                entry.turn_on()
            else:
                entry.turn_off()
        except LoginEntryError as exc:
            return {"success": False, "error": str(exc)}
        return self.get_login_entry()

    @python_only
    def follow_login_entry(self) -> None:
        """Once per start, off the start path: it can ask Flatpak or the host."""
        from core.login_entry import this_wlib

        try:
            _ = this_wlib().follow()
        except Exception as exc:
            print(f"[wLib] Could not check the login entry: {exc}")

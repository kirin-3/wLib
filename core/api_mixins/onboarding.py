# SPDX-License-Identifier: GPL-3.0-or-later
"""First-run setup state, the feature introduction and the startup hold."""

from __future__ import annotations

import sqlite3

from core.api_mixins.base import ApiBase
from core.bridge_exposure import python_only
from core.database import (
    LEGACY_ONBOARDING_STEPS,
    ONBOARDING_FINISHED_STATES,
    ONBOARDING_INTRO_SETTING,
    ONBOARDING_STEPS,
    get_setting,
    update_setting,
    update_settings,
)
from core.messages import msg


class OnboardingMixin(ApiBase):
    @python_only
    def setup_unfinished(self) -> bool:
        """The first setup waits for the user, so wLib shows its window."""
        return self._onboarding_profile in ("fresh", "pending")

    def get_onboarding_state(self) -> dict[str, object]:
        try:
            raw_status = str(get_setting("onboarding") or "").strip().lower()
            status = raw_status if raw_status in ONBOARDING_FINISHED_STATES else ""
            # Step ids of the six-step setup map to the nearest step now.
            raw_step = str(get_setting("onboarding_step") or "").strip().lower()
            step = LEGACY_ONBOARDING_STEPS.get(raw_step, "")
            intro_mark = str(get_setting(ONBOARDING_INTRO_SETTING) or "").strip()
            profile = self._onboarding_profile
            with self._onboarding_lock:
                held = self._catalog_held
            return {
                "success": True,
                "status": status,
                "step": step,
                "catalog_held": held,
                # fresh / pending open setup; existing / finished do not.
                "profile": profile,
                "intro": profile in ("existing", "finished") and intro_mark != "seen",
            }
        except sqlite3.Error as exc:
            return {
                "success": False,
                "error": str(exc)
                or msg("setup.message.could_not_read_onboarding_state"),
            }

    def set_onboarding_step(self, step: object = None) -> dict[str, object]:
        if not isinstance(step, str) or step not in LEGACY_ONBOARDING_STEPS:
            return {
                "success": False,
                "error": msg("internal.onboarding.invalid_onboarding_step"),
            }
        mapped = LEGACY_ONBOARDING_STEPS[step]
        if mapped not in ONBOARDING_STEPS:
            return {
                "success": False,
                "error": msg("internal.onboarding.invalid_onboarding_step"),
            }
        try:
            update_setting("onboarding_step", mapped)
            return {"success": True, "step": mapped}
        except sqlite3.Error as exc:
            return {
                "success": False,
                "error": str(exc)
                or msg("setup.message.could_not_save_onboarding_step"),
            }

    def finish_onboarding(self, status: object = None) -> dict[str, object]:
        if not isinstance(status, str) or status not in ONBOARDING_FINISHED_STATES:
            return {
                "success": False,
                "error": msg("internal.onboarding.invalid_onboarding_status"),
            }
        try:
            # The hold stays when this write fails, so nothing goes out
            # before the choice is stored.
            update_settings(
                {
                    "onboarding": status,
                    "onboarding_step": "",
                    ONBOARDING_INTRO_SETTING: "seen",
                }
            )
            _, started = self._release_catalog_hold()
            return {
                "success": True,
                "status": status,
                "catalog_started": started,
            }
        except (sqlite3.Error, OSError, RuntimeError) as exc:
            return {
                "success": False,
                "error": str(exc) or msg("setup.message.could_not_finish_onboarding"),
            }

    def dismiss_onboarding_intro(self) -> dict[str, object]:
        """Hide the one-time feature introduction on this device."""
        try:
            update_setting(ONBOARDING_INTRO_SETTING, "seen")
            return {"success": True}
        except sqlite3.Error as exc:
            return {
                "success": False,
                "error": str(exc)
                or msg("setup.message.could_not_save_introduction_state"),
            }

    def release_catalog_hold(self) -> dict[str, object]:
        try:
            released, started = self._release_catalog_hold()
            return {
                "success": True,
                "released": released,
                "started": started,
            }
        except (sqlite3.Error, OSError, RuntimeError) as exc:
            return {
                "success": False,
                "error": str(exc)
                or msg("setup.message.could_not_release_catalog_hold"),
            }

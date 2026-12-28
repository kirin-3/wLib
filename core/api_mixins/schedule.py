# SPDX-License-Identifier: GPL-3.0-or-later
"""The checks that repeat while wLib runs (core/background_schedule.py)."""

from __future__ import annotations

import time
from itertools import batched

from core import database
from core.api_mixins.app_update import AppUpdateMixin
from core.api_mixins.updates import UpdatesMixin
from core.app_update import is_newer_version
from core.app_version import APP_VERSION
from core.background_schedule import (
    FIRST_LOAD_SECONDS,
    HIDDEN_START_SECONDS,
    BackgroundSchedule,
    GameJob,
    ReleaseJob,
)
from core.bridge_exposure import python_only
from core.source_choices import automatic_network_allowed
from core.update_frequency import (
    CANCELLED,
    FAILURES_SETTING,
    LAST_CHECK_SETTING,
    LAST_TRY_SETTING,
    parse_moment,
    read_frequency,
)

GAMES_TO_CHECK_SECONDS = 60.0


class ScheduleMixin(UpdatesMixin, AppUpdateMixin):
    """Extends both mixins whose checks it repeats; Api lists it first."""

    @python_only
    def build_schedule(self) -> BackgroundSchedule:
        """The repeating checks of this library, not started."""

        def stored(key: str) -> float | None:
            return parse_moment(database.get_setting(key))

        def failures() -> int | None:
            value = database.get_setting(FAILURES_SETTING) or ""
            if value == CANCELLED:
                return None
            return int(value) if value.isdecimal() else 0

        return BackgroundSchedule(
            GameJob(
                allowed=automatic_network_allowed,
                frequency=read_frequency,
                running=self._update_check_running,
                last_check=lambda: stored(LAST_CHECK_SETTING),
                last_try=lambda: stored(LAST_TRY_SETTING),
                mark_try=self._store_update_try,
                start=lambda: self.check_all_updates(automatic=True),
                failures=failures,
            ),
            self._start_catalog,
            ReleaseJob(
                busy=self._app_update_pending,
                last_success=lambda: self._app_release_at,
                last_failure=lambda: self._app_release_failed_at,
                look=self._refresh_app_release,
            ),
        )

    @staticmethod
    def _store_update_try(at: float) -> None:
        """Unlike `_mark_update_try()` it raises: a check whose time cannot be
        stored must not start."""
        database.update_setting(LAST_TRY_SETTING, database.iso_from_epoch(at))

    @python_only
    def start_schedule(self, *, hidden: bool = False) -> None:
        """Begin the repeating checks: after the library is on screen, or two
        minutes after a hidden start."""
        schedule = self._schedule
        if schedule is not None:
            return
        schedule = self.build_schedule()
        self._schedule: BackgroundSchedule | None = schedule
        schedule.start(
            (lambda: schedule.sleep(HIDDEN_START_SECONDS))
            if hidden
            else lambda: self._first_library_loaded.wait(FIRST_LOAD_SECONDS)
        )

    # --- the tray (core/tray.py) ------------------------------------------

    @python_only
    def check_from_tray(self) -> dict[str, object]:
        """The same as "Check all games" on the Updates page."""
        return self.check_all_updates(from_tray=True)

    @python_only
    def has_games_to_check(self) -> bool:
        """The tray asks every few seconds; the answer rarely changes."""
        from core.sources.identity import has_check_source

        now = time.monotonic()
        known = self._games_to_check
        if known is not None and now - known[0] < GAMES_TO_CHECK_SECONDS:
            return known[1]

        def look() -> bool:
            # A few at a time: mostly one of the first games answers it.
            return any(
                not database.updates_muted(game) and has_check_source(game)
                for some in batched(database.get_all_game_ids(), 100)
                for game in database.get_games_by_ids(some)
            )

        found = database.read_while_unchanged(
            "games to check", look
        )  # i18n-ignore: for the log
        self._games_to_check: tuple[float, bool] | None = (now, found)
        return found

    @python_only
    def newer_app_version(self) -> str:
        """The known release of wLib that is newer than this one, without the
        "v", or ""."""
        version = str(self.get_known_app_release().get("version") or "")
        return (
            version.removeprefix("v") if is_newer_version(version, APP_VERSION) else ""
        )

    @python_only
    def stop_schedule(self) -> None:
        if self._schedule is not None:
            self._schedule.stop()

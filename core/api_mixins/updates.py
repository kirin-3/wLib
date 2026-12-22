# SPDX-License-Identifier: GPL-3.0-or-later
"""Game update checks and the automatic check."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import closing
from typing import cast

from core import database
from core.api_mixins.base import ApiBase, UpdateCheckSink, update_check_outcome


class _SingleCheckProgress:
    """Collect the selected game's result without changing the bulk progress."""

    def __init__(self) -> None:
        self.result: dict[str, object] = {}

    def is_cancelled(self) -> bool:
        return False

    def set_current(self, title: str) -> None:
        _ = title

    def increment_checked(self) -> None:
        pass

    def append_result(self, result: dict[str, object]) -> None:
        self.result = result

    def finish_game(self, result: dict[str, object], next_title: str) -> None:
        _ = next_title
        self.append_result(result)


class UpdatesMixin(ApiBase):
    def check_game_for_updates(
        self, game_id: object, allow_network_once: object = False
    ) -> Mapping[str, object]:
        """Check the version sources of one library game."""
        from dataclasses import replace

        from core.network_policy import (
            explicit_network_scope,
            require_explicit_network_action,
        )
        from core.sources.base import CheckOptions, CheckServices
        from core.sources.game_sources import sources_for_checks
        from core.sources.identity import has_check_source
        from core.sources.registry import checkers, get_provider

        gid = self._coerce_db_id(game_id)
        if gid is None:
            return {
                "success": False,
                "error": "Invalid game id",
                "error_code": "invalid_game_id",
            }
        # How the check ended, once one started (database.record_update_checks).
        outcome: database.UpdateCheckOutcome | None = None
        try:
            game = database.get_game(gid)
            if game is None:
                return {
                    "success": False,
                    "error": "Game not found",
                    "error_code": "game_not_found",
                }
            game["links"] = database.get_game_links(gid)
            catalog_enabled = self._catalog_enabled()
            sources = sources_for_checks([game]).get(gid, [])
            if not has_check_source(game, sources=sources):
                return {
                    "success": False,
                    "error": "This game has no update source",
                    "error_code": "no_version_source",
                }
            if blocked := require_explicit_network_action(
                action="update check",
                allow_network_once=allow_network_once,
            ):
                return blocked

            from core.sources.tracking import check_baseline, finalize_check_results

            baseline = check_baseline([game])
            progress = _SingleCheckProgress()
            sink = UpdateCheckSink(self, progress)
            options = CheckOptions(
                game_ids=[gid],
                lc_enabled=False,
                catalog_enabled=catalog_enabled,
                refresh_info=False,
                automatic=False,
                single=True,
            )
            earlier: dict[str, Mapping[int, object]] = {}

            def _run_all() -> None:
                for checker in checkers(
                    CheckServices(self.scraper, self._f95_pages(), sources_for_checks)
                ):
                    selected = checker.select([game], catalog_enabled=catalog_enabled)
                    if selected:
                        run = checker.run(
                            selected, sink, replace(options, earlier_results=earlier)
                        )
                        earlier[checker.site] = run.game_results

            outcome = "failed"
            if allow_network_once is True:
                with explicit_network_scope():
                    _run_all()
            else:
                _run_all()
            outcomes = sink.health.outcomes()
            if outcomes:
                try:
                    pending = database.write_source_health(outcomes, bulk=False)
                    self._post_ui_event("wlib-source-health", {"pending": pending})
                except Exception as exc:
                    print(f"[wLib] Failed to save source health: {exc}")
            result = progress.result
            if result:
                # The tracked version of an explicit policy.
                _ = finalize_check_results([result], baseline)
            if result.get("error"):
                return {"success": False, **result}
            ended_failures = [
                item for item in sink.health.source_failures() if item["ended_failed"]
            ]
            version = str(result.get("latest_version") or "")
            if not version and any(ref.site == "vndb" for ref in sources):
                # VNDB gives values and a status, never a version.
                if not earlier.get("vndb"):
                    vndb_failure = next(
                        (item for item in ended_failures if item["site"] == "vndb"),
                        None,
                    )
                    if vndb_failure is not None:
                        state = vndb_failure["state"]
                        err_code = (
                            "vndb_unreachable"
                            if state == "unreachable"
                            else (vndb_failure["code"] or state)
                        )
                        err_msg = (
                            "VNDB limited requests. Try again later; stored details were kept."
                            if state == "cooldown"
                            else "VNDB could not be reached. Try again later."
                        )
                        return {
                            "success": False,
                            "error": err_msg,
                            "error_code": err_code,
                            "site": "vndb",
                            "source_state": state,
                        }
                    return {
                        "success": False,
                        "error": "VNDB could not be reached. Try again later.",
                        "error_code": "vndb_unreachable",
                        "site": "vndb",
                        "source_state": "unreachable",
                    }
                self.source_resolver.enqueue([gid])
                outcome = "checked"
                return {
                    "success": True,
                    "version": "",
                    "has_update": False,
                    "checks_off": bool(game.get("update_checks_off")),
                    "archived": database.is_archived(game),
                    "no_version": True,
                    "note": "Checked VNDB; no version to compare.",
                    "changed_game_ids": [gid],
                }
            if not version:
                if ended_failures:
                    failure = ended_failures[0]
                    site = failure["site"]
                    state = failure["state"]
                    err_code = failure["code"] or (
                        "ryuugames_unreachable"
                        if site == "ryuugames" and state == "unreachable"
                        else state
                    )
                    provider = get_provider(site)
                    name = provider.display_name if provider is not None else site
                    return {
                        "success": False,
                        "error": f"{name} could not be reached. Try again later."
                        if state == "unreachable"
                        else f"The {name} check failed. Try again later.",
                        "error_code": err_code,
                        "site": site,
                        "source_state": state,
                    }
                return {
                    "success": False,
                    "error": "Could not find an update version",
                    "error_code": "extract_failed",
                }

            metadata_updated = 0
            f95_metadata = self._coerce_string_key_dict(earlier.get("f95", {}).get(gid))
            if f95_metadata is not None:
                metadata_updated = self._backfill_missing_metadata_for_url(
                    str(game.get("f95_url") or ""), f95_metadata
                )
            if result.get("latest_site") in ("lc", "both") or earlier.get("lc"):
                self.source_resolver.enqueue([gid])
            response: dict[str, object] = {
                **result,
                "success": True,
                "version": version,
                "metadata_updated": metadata_updated,
            }
            # F95 thread URLs are unique in the library, so the page values
            # change only this game; more than one changed game (an older
            # library with a duplicate) asks for a full refresh.
            if metadata_updated <= 1:
                response["changed_game_ids"] = [gid]
            outcome = update_check_outcome(result)
            return response
        except Exception as exc:
            return {"success": False, "error": str(exc), "error_code": "check_failed"}
        finally:
            if outcome is not None:
                self._record_update_checks({gid: outcome})

    def get_update_status(self) -> dict[str, object]:
        """Get the current status of the bulk update check."""
        with self._update_lock:
            return {
                "running": getattr(self, "_update_running", False),
                "cancelling": self._update_running and self._update_cancelled,
                "outcome": self._update_outcome,
                "error": self._update_error,
                "total": getattr(self, "_update_total", 0),
                "checked": getattr(self, "_update_checked", 0),
                "current": getattr(self, "_update_current", ""),
                "results": list(getattr(self, "_update_results", [])),
                "source_failures": list(getattr(self, "_update_source_failures", [])),
                "delay_seconds": getattr(self, "_update_delay_seconds", 2),
                "refresh_info": getattr(self, "_update_refresh_info", False),
            }

    def get_source_health(self) -> dict[str, object]:
        """Read the device-local provider outcome record and pending dot state."""
        try:
            rows = database.get_source_health()
            return {
                "success": True,
                "rows": rows,
                "pending": any(row["pending"] for row in rows),
            }
        except Exception as exc:
            return {"success": False, "error": str(exc), "rows": [], "pending": False}

    def mark_source_health_seen(self) -> dict[str, object]:
        """Clear `pending` on all recorded provider failures and notify the UI."""
        try:
            updated = database.mark_source_health_seen()
            self._post_ui_event("wlib-source-health", {"pending": False})
            return {"success": True, "updated": updated, "pending": False}
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def take_abandoned_notices(self) -> list[dict[str, object]]:
        """Games a catalog fill found newly abandoned since the last call, once each."""
        with self._abandoned_notices_lock:
            notices = list(self._abandoned_notices)
            self._abandoned_notices.clear()
        return notices

    def cancel_update_check(self) -> dict[str, bool]:
        """Cancel an in-progress bulk update check."""
        with self._update_lock:
            self._update_cancelled: bool = True
        return {"success": True}

    def get_auto_check_setting(self) -> dict[str, str]:
        """Get the auto update check frequency setting."""
        from core.database import get_connection

        get_connection_fn = get_connection

        with closing(get_connection_fn()) as conn:
            cursor = conn.cursor()
            _ = cursor.execute(
                "SELECT value FROM settings WHERE key = 'auto_update_check'"
            )
            row = cast(object, cursor.fetchone())
            freq = "weekly"
            if isinstance(row, Sequence) and len(row) > 0 and row[0] is not None:
                freq = str(row[0])
            _ = cursor.execute(
                "SELECT value FROM settings WHERE key = 'last_update_check'"
            )
            row2 = cast(object, cursor.fetchone())
            last = ""
            if isinstance(row2, Sequence) and len(row2) > 0 and row2[0] is not None:
                last = str(row2[0])
        return {"frequency": freq, "last_check": last}

    def set_auto_check_setting(self, frequency: object = "") -> dict[str, object]:
        """Set auto update check frequency: 'weekly', 'monthly', or 'off'."""
        import sqlite3

        from core.database import update_setting

        if not isinstance(frequency, str):
            return {
                "success": False,
                "error": "Frequency must be weekly, monthly or off",
            }
        normalized = frequency.strip().lower()
        if normalized not in {"weekly", "monthly", "off"}:
            return {
                "success": False,
                "error": "Frequency must be weekly, monthly or off",
            }
        try:
            update_setting("auto_update_check", normalized)
        except sqlite3.Error as exc:
            return {
                "success": False,
                "error": str(exc) or "Could not save update frequency",
            }
        return {"success": True}

    def maybe_auto_check(self) -> dict[str, object]:
        """Check if auto update should run based on frequency and last check time."""
        from datetime import datetime, timedelta

        from core.database import get_connection
        from core.source_choices import local_only

        if local_only():
            return {"triggered": False, "reason": "Local only is enabled"}

        get_connection_fn = get_connection

        conn = get_connection_fn()
        cursor = conn.cursor()
        _ = cursor.execute("SELECT value FROM settings WHERE key = 'auto_update_check'")
        row = cast(object, cursor.fetchone())
        freq = "weekly"
        if isinstance(row, Sequence) and len(row) > 0 and row[0] is not None:
            freq = str(row[0])

        if freq == "off":
            conn.close()
            return {"triggered": False, "reason": "Auto-check is disabled"}

        _ = cursor.execute("SELECT value FROM settings WHERE key = 'last_update_check'")
        row2 = cast(object, cursor.fetchone())
        last_check_str = ""
        if isinstance(row2, Sequence) and len(row2) > 0 and row2[0] is not None:
            last_check_str = str(row2[0])
        conn.close()

        now = datetime.now()
        should_check = False

        if not last_check_str:
            should_check = True
        else:
            try:
                last_check = datetime.fromisoformat(last_check_str)
                if last_check.tzinfo is not None:
                    last_check = last_check.astimezone().replace(tzinfo=None)
                if freq == "weekly" and now - last_check > timedelta(weeks=1):
                    should_check = True
                elif freq == "monthly" and now - last_check > timedelta(days=30):
                    should_check = True
            except ValueError:
                should_check = True

        if should_check:
            result = self.check_all_updates(automatic=True)
            return {"triggered": True, "result": result}

        return {"triggered": False, "reason": f"Last checked: {last_check_str}"}

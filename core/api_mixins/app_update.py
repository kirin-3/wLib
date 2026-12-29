# SPDX-License-Identifier: GPL-3.0-or-later
"""In-app update of wLib itself: download, check, install and restart.

The pure steps are in ``core/app_update.py``. One worker thread runs an update;
the Updates page polls ``get_app_update_status``.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping

from core import app_update as au
from core.api_mixins.settings import SettingsMixin
from core.app_version import APP_VERSION
from core.bridge_exposure import python_only
from core.host_platform import host_open_env, host_which, no_console_window
from core.messages import msg
from core.running_work import file_jobs

# The states the Updates page shows (design D12).
ACTIVE_STATES = frozenset({"downloading", "verifying", "staging"})
READY_STATES = frozenset({"ready", "waiting_idle"})
PACKAGE_WAIT_STATES = frozenset({"waiting_installer", "manual_install"})
VERSION_WATCH_SECONDS = 3.0
GIO_TIMEOUT_SECONDS = 15


def _idle_status() -> dict[str, object]:
    return {
        "state": "idle",
        "kind": "",
        "method": "",
        "version": "",
        "bytes_done": 0,
        "bytes_total": 0,
        "error": "",
        "error_code": "",
        "manual_path": "",
        "manual_command": "",
        "installer_app": "",
        "busy_reason": "",
        "busy_kind": "",
        "failure": None,
    }


def _run_tool(command: list[str], env: Mapping[str, str]) -> tuple[int, str]:
    """Run a host tool; (exit code, stdout). A missing tool gives (127, "")."""
    try:
        completed = subprocess.run(
            command,
            env=dict(env),
            capture_output=True,
            text=True,
            timeout=GIO_TIMEOUT_SECONDS,
            check=False,
            creationflags=no_console_window(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return 127, ""
    return completed.returncode, completed.stdout or ""


class AppUpdateMixin(SettingsMixin):
    """Extends SettingsMixin for check_app_updates(); Api lists it first."""

    # Tests replace these with fakes.
    _app_update_run_tool: Callable[[list[str], Mapping[str, str]], tuple[int, str]] = (
        staticmethod(_run_tool)
    )
    _app_update_spawn: Callable[[list[str]], int] = staticmethod(au.spawn_detached)

    # ── Paths and helpers ──────────────────────────────────────────────────

    @staticmethod
    def _app_update_paths() -> au.UpdatePaths:
        return au.default_paths()

    @staticmethod
    def _app_update_kind() -> au.InstallKind:
        return au.detect_install_kind()

    def _app_update_set(self, **fields: object) -> None:
        with self._app_update_lock:
            self._app_update_status.update(fields)

    def _app_update_reset_locked(self) -> None:
        """Back to idle; keeps the failure found at start. Caller holds the lock."""
        failure = self._app_update_status.get("failure")
        kind = self._app_update_status.get("kind")
        self._app_update_status.clear()
        self._app_update_status.update(_idle_status(), failure=failure, kind=kind)

    def _app_update_state(self) -> str:
        with self._app_update_lock:
            return str(self._app_update_status.get("state") or "idle")

    def _app_update_pending(self) -> bool:
        """Whether an update downloads, or waits for its install or restart."""
        return self._app_update_state() not in ("idle", "failed")

    def _app_update_busy(self) -> tuple[str, str]:
        """(kind, reason) when the restart must wait now, else ("", "") (D11).

        kind is "game", "import" or "files". Downloads never count: they resume.
        """
        if self.get_running_games():
            return "game", msg("news.message.game_running")
        jobs = file_jobs(self)
        if jobs.importing:
            return "import", msg("news.message.library_import_running")
        if jobs:
            return "files", msg("news.message.wlib_changing_game_files")
        return "", ""

    def _app_update_busy_reason(self) -> str:
        return self._app_update_busy()[1]

    # ── Bridge methods ─────────────────────────────────────────────────────

    def start_app_update(self) -> dict[str, object]:
        """Download, check and stage the newest release; poll get_app_update_status."""
        release = self.check_app_updates()
        if release.get("success") is not True:
            return {
                "success": False,
                "error": str(
                    release.get("error") or msg("news.message.no_release_found")
                ),
            }
        tag = str(release.get("tag") or release.get("version") or "")
        if not au.is_newer_version(tag, APP_VERSION):
            return {"success": False, "error": msg("news.message.wlib_up_to_date")}
        kind = self._app_update_kind()
        assets = au.parse_release_assets(release.get("assets"))
        plan = au.plan_update(kind, tag, assets)
        if isinstance(plan, str):
            return {"success": False, "error": plan, "error_code": "not_updatable"}
        problem = au.update_target_problem(
            kind, plan.asset.size, self._app_update_paths()
        )
        if problem:
            return {"success": False, "error": problem, "error_code": "not_updatable"}
        with self._app_update_lock:
            state = str(self._app_update_status.get("state") or "idle")
            if state not in ("idle", "failed"):
                return {
                    "success": False,
                    "error": msg("news.message.update_already_running"),
                }
            self._app_update_status.clear()
            self._app_update_status.update(_idle_status())
            self._app_update_status.update(
                state="downloading",
                kind=kind,
                method=plan.method,
                version=plan.version,
                bytes_total=plan.asset.size,
            )
            self._app_update_cancel.clear()
            self._app_update_watch_stop.set()
            cancel = self._app_update_cancel
            thread = threading.Thread(
                target=self._app_update_work,
                args=(kind, plan, cancel),
                name="wlib-app-update",
                daemon=True,
            )
            self._app_update_thread: threading.Thread | None = thread
        thread.start()
        return {"success": True}

    def get_app_update_status(self) -> dict[str, object]:
        state = self._app_update_state()
        if state in READY_STATES:
            busy_kind, busy = self._app_update_busy()
            self._app_update_set(
                state="waiting_idle" if busy else "ready",
                busy_reason=busy,
                busy_kind=busy_kind,
            )
        with self._app_update_lock:
            return {"success": True, **self._app_update_status}

    def cancel_app_update(self) -> dict[str, object]:
        with self._app_update_lock:
            state = str(self._app_update_status.get("state") or "idle")
            if state in ACTIVE_STATES:
                self._app_update_cancel.set()
                return {"success": True}
            if state in PACKAGE_WAIT_STATES or state == "failed":
                self._app_update_watch_stop.set()
                self._app_update_reset_locked()
                return {"success": True}
        return {"success": False, "error": msg("news.message.no_update_running")}

    def restart_app_for_update(self, force: object = False) -> dict[str, object]:
        """Restart into the installed update (design D10); refuses while busy unless forced."""
        with self._app_update_lock:
            state = str(self._app_update_status.get("state") or "idle")
            kind = str(self._app_update_status.get("kind") or "")
        if state not in READY_STATES:
            return {"success": False, "error": msg("news.message.no_update_ready")}
        busy_kind, busy = self._app_update_busy()
        # Only a running game may be overridden (its play time is lost); a job
        # that changes game files must finish first.
        if busy and (force is not True or busy_kind != "game"):
            self._app_update_set(
                state="waiting_idle", busy_reason=busy, busy_kind=busy_kind
            )
            return {"success": False, "error": busy, "error_code": "busy"}
        self._app_update_mark_hidden()
        if kind in ("windows-portable", "windows-msi"):
            pending_path = self._app_update_paths().pending
            pending = au.read_pending(pending_path)
            if pending is None:
                self._app_update_clear_hidden()
                return {
                    "success": False,
                    "error": msg("news.message.staged_update_missing"),
                }
            pending.relaunch = True
            try:
                au.write_pending(pending_path, pending)
            except OSError as exc:
                self._app_update_clear_hidden()
                return {
                    "success": False,
                    "error": msg("news.message.could_not_save_update", reason=exc),
                }
        else:
            command = self._app_update_restart_command(kind)
            if not command:
                self._app_update_clear_hidden()
                return {
                    "success": False,
                    "error": msg("news.message.wlib_cannot_find_new_version"),
                }
            try:
                _ = self._app_update_spawn(command)
            except OSError as exc:
                self._app_update_clear_hidden()
                return {
                    "success": False,
                    "error": msg("common.message.could_not_start", reason=exc),
                }
        self._app_update_set(state="restarting", busy_reason="", busy_kind="")
        timer = threading.Timer(0.3, self._app_update_close_window)
        timer.daemon = True
        timer.start()
        return {"success": True}

    def _app_update_mark_hidden(self) -> None:
        """A wLib without its window comes back without it."""
        close = self._background.close
        path = self._app_update_paths().hidden_restart
        if close is None or not close.hidden or not path:
            return
        with self._app_update_lock:
            version = str(self._app_update_status.get("version") or "")
        try:
            au.write_hidden_restart(path, version, time.time())
        except OSError as exc:
            print(f"[wLib] The new version will show its window: {exc}")

    def _app_update_clear_hidden(self) -> None:
        au.remove_file(self._app_update_paths().hidden_restart)

    def open_app_update_installer(self) -> dict[str, object]:
        """Open the downloaded deb/rpm in the installer app again."""
        with self._app_update_lock:
            state = str(self._app_update_status.get("state") or "")
            path = str(self._app_update_status.get("manual_path") or "")
            kind = str(self._app_update_status.get("kind") or "")
        if state not in PACKAGE_WAIT_STATES or not path or not os.path.isfile(path):
            return {
                "success": False,
                "error": msg("news.message.downloaded_package_missing"),
            }
        self._app_update_handoff(kind, path)
        state = self._app_update_state()
        if state == "waiting_installer":
            return {"success": True}
        return {
            "success": False,
            "error": msg("news.message.no_installer_app_found"),
            "error_code": "no_installer",
        }

    def reveal_app_update_file(self) -> dict[str, object]:
        with self._app_update_lock:
            path = str(self._app_update_status.get("manual_path") or "")
        if not path or not os.path.exists(path):
            return {
                "success": False,
                "error": msg("news.message.downloaded_package_missing"),
            }
        result = self._open_path_with_system_handler(os.path.dirname(path))
        return dict(result)

    def recheck_app_update_install(self) -> dict[str, object]:
        """Read the installed version now (design D9)."""
        if self._app_update_state() not in PACKAGE_WAIT_STATES:
            return {
                "success": False,
                "error": msg("news.message.wlib_not_waiting_for_install"),
            }
        installed = self._app_update_check_installed()
        return {"success": True, "installed": installed}

    # ── Python-only start and exit hooks ───────────────────────────────────

    @python_only
    def prepare_app_update_on_start(self) -> None:
        """Read what the last update left, show a failure, and remove leftovers."""
        kind = self._app_update_kind()
        pending_path = self._app_update_paths().pending
        result_path = self._app_update_paths().result
        outcome = au.resolve_startup_outcome(
            au.read_pending(pending_path), au.read_result(result_path), APP_VERSION
        )
        au.remove_file(result_path)
        if outcome.pending is None:
            au.remove_file(pending_path)
        removed = au.cleanup_stale_update_files(
            staging_dir=self._app_update_paths().staging_dir,
            keep=outcome.keep_paths,
            appimage=self._app_update_paths().appimage if kind == "appimage" else "",
            portable_install=(
                self._app_update_paths().exe_dir if kind == "windows-portable" else ""
            ),
        )
        for path in removed:
            print(f"[wLib] Removed update leftover: {path}")
        with self._app_update_lock:
            self._app_update_status.clear()
            self._app_update_status.update(_idle_status())
            self._app_update_status["kind"] = kind
            self._app_update_status["failure"] = outcome.failure
            if outcome.pending is not None:
                self._app_update_status.update(
                    state="ready",
                    method=au.update_method_for(outcome.pending.kind),
                    version=outcome.pending.version,
                    kind=outcome.pending.kind,
                )
        if outcome.failure:
            print(f"[wLib] The last wLib update failed: {outcome.failure['error']}")

    @python_only
    def finish_app_update_on_exit(self) -> None:
        """Run a staged Windows update after wLib closed (design D6, D7)."""
        pending_path = self._app_update_paths().pending
        pending = au.read_pending(pending_path)
        if pending is None or pending.launched:
            return
        if not os.path.exists(pending.path):
            au.remove_file(pending_path)
            return
        command = au.finish_command(pending, os.getpid())
        pending.launched = True
        try:
            au.write_pending(pending_path, pending)
            _ = self._app_update_spawn(command)
        except OSError as exc:
            pending.launched = False
            try:
                au.write_pending(pending_path, pending)
            except OSError:
                pass
            print(f"[wLib] Could not start the update: {exc}")
            return
        print(f"[wLib] Finishing the update to {pending.version} after exit.")

    # ── Worker ─────────────────────────────────────────────────────────────

    def _app_update_work(
        self, kind: str, plan: au.UpdatePlan, cancel: threading.Event
    ) -> None:
        cleanup: list[str] = []
        try:
            sums = au.fetch_text(plan.sums.url)
            expected = au.expected_sha256(sums, plan.asset.name)
            dest = self._app_update_download_path(kind, plan)
            cleanup.append(dest)

            def progress(done: int, total: int) -> None:
                self._app_update_set(bytes_done=done, bytes_total=total)

            au.download_file(
                plan.asset.url,
                dest,
                on_progress=progress,
                cancel=cancel,
                expected_size=plan.asset.size,
            )
            self._app_update_set(state="verifying")
            au.verify_sha256(dest, expected, cancel)
            if cancel.is_set():
                raise au.DownloadCancelled()
            self._app_update_set(state="staging")
            self._app_update_stage(kind, plan, dest, cancel, cleanup)
        except au.DownloadCancelled:
            self._app_update_discard(cleanup)
            with self._app_update_lock:
                self._app_update_reset_locked()
        except au.AppUpdateError as exc:
            self._app_update_discard(cleanup)
            self._app_update_set(state="failed", error=str(exc), error_code=exc.code)
        except Exception as exc:
            self._app_update_discard(cleanup)
            print(f"[wLib] The app update failed: {exc}")
            self._app_update_set(
                state="failed",
                error=msg("news.message.update_failed", reason=exc),
                error_code="update_failed",
            )

    @staticmethod
    def _app_update_discard(paths: list[str]) -> None:
        import shutil

        for path in paths:
            if os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)
            else:
                au.remove_file(path)
                au.remove_file(path + au.PART_SUFFIX)

    def _app_update_download_path(self, kind: str, plan: au.UpdatePlan) -> str:
        if kind == "appimage":
            return au.appimage_part_path(
                self._app_update_paths().appimage, plan.version
            )
        if kind in ("deb", "rpm"):
            return os.path.join(au.downloads_dir(), plan.asset.name)
        staging = self._app_update_paths().staging_dir
        os.makedirs(staging, exist_ok=True)
        return os.path.join(staging, plan.asset.name)

    def _app_update_stage(
        self,
        kind: str,
        plan: au.UpdatePlan,
        dest: str,
        cancel: threading.Event,
        cleanup: list[str],
    ) -> None:
        if kind == "appimage":
            au.install_appimage(dest, self._app_update_paths().appimage)
            cleanup.clear()
            self._app_update_set(state="ready")
            return
        if kind == "windows-portable":
            install = self._app_update_paths().exe_dir
            staged = au.portable_staging_path(install)
            needed = au.zip_uncompressed_size(dest)
            problem = au.writable_folder_problem(install, needed * 2)
            if problem:
                raise au.AppUpdateError(problem, "no_space")
            cleanup.append(staged)
            au.extract_zip(dest, staged, cancel)
            if not os.path.isfile(os.path.join(staged, "wLib.exe")):
                raise au.AppUpdateError(
                    msg("news.message.update_archive_has_no_wlib_exe")
                )
            au.remove_file(dest)
            au.write_pending(
                self._app_update_paths().pending,
                au.PendingUpdate(
                    kind=kind,
                    version=plan.version,
                    from_version=APP_VERSION,
                    path=staged,
                    install=install,
                ),
            )
            cleanup.clear()
            self._app_update_set(state="ready")
            return
        if kind == "windows-msi":
            log_path = os.path.join(
                self._app_update_paths().staging_dir, f"msi-{plan.version}.log"
            )
            au.write_pending(
                self._app_update_paths().pending,
                au.PendingUpdate(
                    kind=kind,
                    version=plan.version,
                    from_version=APP_VERSION,
                    path=dest,
                    log_path=log_path,
                ),
            )
            cleanup.clear()
            self._app_update_set(state="ready")
            return
        # deb and rpm: the package stays in Downloads for the installer app.
        cleanup.clear()
        family = au.os_family(au.read_os_release())
        self._app_update_set(
            manual_path=dest,
            manual_command=au.manual_install_command(family, dest),
        )
        self._app_update_handoff(kind, dest)
        self._app_update_start_watch()

    def _app_update_handoff(self, kind: str, path: str) -> None:
        """Open the package in a known installer app, or show the manual card (D8)."""
        family = au.os_family(au.read_os_release())
        app = ""
        if family != "suse":
            app = self._app_update_launch_installer(kind, path)
        if app:
            self._app_update_set(state="waiting_installer", installer_app=app)
        else:
            self._app_update_set(state="manual_install", installer_app="")

    def _app_update_launch_installer(self, kind: str, path: str) -> str:
        """The installer app that `gio launch` started, or ""."""
        gio = host_which("gio")
        mime = au.PACKAGE_MIME_TYPES.get(kind, "")
        if not gio or not mime:
            return ""
        # host_open_env also drops the bundle's Qt plugin and QML paths: a
        # system Qt installer (Discover) that reads them aborts on start.
        env = host_open_env()
        env["LC_ALL"] = "C"
        code, output = self._app_update_run_tool([gio, "mime", mime], env)
        if code != 0:
            return ""
        app = au.pick_installer(au.parse_gio_mime(output))
        desktop = au.find_desktop_file(app) if app else None
        if not app or not desktop:
            return ""
        code, _ = self._app_update_run_tool([gio, "launch", desktop, path], env)
        return app if code == 0 else ""

    def _app_update_start_watch(self) -> None:
        stop = threading.Event()
        with self._app_update_lock:
            self._app_update_watch_stop.set()
            self._app_update_watch_stop: threading.Event = stop

        def watch() -> None:
            while not stop.wait(VERSION_WATCH_SECONDS):
                if self._app_update_state() not in PACKAGE_WAIT_STATES:
                    return
                if self._app_update_check_installed():
                    return

        threading.Thread(
            target=watch, name="wlib-app-update-watch", daemon=True
        ).start()

    def _app_update_check_installed(self) -> bool:
        """True when a newer version is on disk; then the package is deleted (D9)."""
        installed = au.read_installed_version(self._app_update_paths().exe_dir)
        if not au.is_newer_version(installed, APP_VERSION):
            return False
        with self._app_update_lock:
            if str(self._app_update_status.get("state")) not in PACKAGE_WAIT_STATES:
                return False
            path = str(self._app_update_status.get("manual_path") or "")
            self._app_update_status.update(
                state="ready", version=installed, manual_path="", manual_command=""
            )
            self._app_update_watch_stop.set()
        if path:
            au.remove_file(path)
        return True

    def _app_update_restart_command(self, kind: str) -> list[str]:
        own_pid = str(os.getpid())
        if kind == "appimage":
            appimage = self._app_update_paths().appimage
            return [appimage, au.AFTER_UPDATE_ARG, own_pid] if appimage else []
        if kind in ("deb", "rpm"):
            launcher = os.environ.get("WLIB_LAUNCHER", "")
            if not launcher or not os.path.isfile(launcher):
                launcher = sys.executable
            return [launcher, au.AFTER_UPDATE_ARG, own_pid]
        return []

    def _app_update_close_window(self) -> None:
        """Quit for a restart. Never hides the window (core/app_close.py)."""
        try:
            self._background.request_quit()
        except Exception as exc:
            print(f"[wLib] Could not close the window for the update: {exc}")

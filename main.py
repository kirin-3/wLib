# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import hashlib
import importlib
import io
import json
import os
import ssl
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from enum import Enum
from typing import IO, TYPE_CHECKING, Protocol, cast, final, override
from collections.abc import Buffer, Callable, Mapping, MutableMapping
from urllib.parse import quote

# Windows writes redirected output in the system code page. A path with other
# letters must not stop the start: write such letters as escapes.
for _stream in (sys.stdout, sys.stderr):
    if isinstance(_stream, io.TextIOWrapper):
        _stream.reconfigure(errors="backslashreplace")

# --smoke-test must never touch the user's real library. core.database resolves
# the data directory at import time, so pick an isolated temporary one before
# importing it when the caller did not provide WLIB_DATA_DIR.
_smoke_data_dir = ""
if "--smoke-test" in sys.argv and not (os.environ.get("WLIB_DATA_DIR") or "").strip():
    _smoke_data_dir = tempfile.mkdtemp(prefix="wlib-smoke-")
    os.environ["WLIB_DATA_DIR"] = _smoke_data_dir

# The Windows uninstaller runs this before it removes the files.
if __name__ == "__main__" and "--remove-login-entry" in sys.argv:
    from core.login_entry import remove_own_entry

    raise SystemExit(remove_own_entry())

# Runner dispatch precedes importing the API, WebView, Qt, and server setup.
if __name__ == "__main__" and "--launch" in sys.argv:
    from core.data_folder_start import prepare_runner

    try:
        launch_id = int(sys.argv[sys.argv.index("--launch") + 1])
        if launch_id <= 0 or sys.platform != "linux":
            raise ValueError
    except (ValueError, IndexError):
        print("Usage: wlib --launch <game id>", file=sys.stderr)
        raise SystemExit(2) from None
    # Before the log and the database: neither may be made in a missing folder.
    _runner_problem = prepare_runner()
    from core.steam_runner import run, show_error_in_app

    if _runner_problem:
        show_error_in_app(launch_id, _runner_problem)
        raise SystemExit(1)
    from core.app_log import setup_app_log
    from core.host_platform import get_data_dir

    # The running app owns rotation of the shared log.
    _ = setup_app_log(get_data_dir(), rotate=False)
    raise SystemExit(run(launch_id))

# The built-in web game player is its own process: it never loads the API,
# the database or the extension server.
if __name__ == "__main__" and "--play-web" in sys.argv:
    from core import web_player

    try:
        _player_args = web_player.parse_args(
            sys.argv[sys.argv.index("--play-web") + 1 :]
        )
    except web_player.UsageError as exc:
        print(f"{exc}\n{web_player.USAGE}", file=sys.stderr)
        raise SystemExit(2) from None
    raise SystemExit(web_player.run(_player_args))

# The DLsite sign-in window is its own process with an off-the-record
# profile: it writes the session as one JSON line and exits (design D1).
if __name__ == "__main__" and "--dlsite-sign-in" in sys.argv:
    from core import dlsite_login

    from core.i18n import LANGUAGE_ARGUMENT

    _language = (
        sys.argv[sys.argv.index(LANGUAGE_ARGUMENT) + 1 :][:1]
        if LANGUAGE_ARGUMENT in sys.argv
        else []
    )
    raise SystemExit(dlsite_login.run("".join(_language)))

# The torrent engine runs in its own process so a native crash cannot take the
# app down. It loads neither the API, the database nor Qt.
if __name__ == "__main__" and "--torrent-helper" in sys.argv:
    from core.app_log import setup_app_log
    from core.downloads import torrent_helper
    from core.host_platform import get_data_dir

    _ = setup_app_log(get_data_dir(), rotate=False)
    raise SystemExit(torrent_helper.run())

# The Windows portable update helper (`--apply-update`) runs from the staged
# new version, with no window. It replaces wLib's own files after the old wLib
# exits. The options are a contract between versions (core/app_update.py).
if __name__ == "__main__" and "--apply-update" in sys.argv:
    from core import app_update
    from core.app_log import setup_app_log
    from core.host_platform import get_data_dir

    _ = setup_app_log(get_data_dir(), rotate=False)
    _apply_args = app_update.parse_apply_update_args(sys.argv)
    if _apply_args is None:
        print(
            "Usage: wLib --apply-update <install folder> --wait-pid <pid> [--relaunch]",
            file=sys.stderr,
        )
        raise SystemExit(2)
    raise SystemExit(
        app_update.run_apply_update_helper(
            _apply_args,
            staging=os.path.dirname(os.path.abspath(sys.executable)),
            result_path=os.path.join(get_data_dir(), app_update.RESULT_FILE_NAME),
            spawn=app_update.spawn_detached,
            own_pid=os.getpid(),
        )
    )

# The data folder must be known before core.database reads it, at import. A
# waiting move or a missing folder gets its own window here, and then wLib
# starts again.
if __name__ == "__main__" and "--smoke-test" not in sys.argv:
    from core.data_folder import needs_start_step

    if needs_start_step():
        from core import data_folder_start

        data_folder_start.run(sys.argv)

from core.api import APP_VERSION, Api  # noqa: E402
from core.app_log import setup_app_log  # noqa: E402
from core.diagnostics import record_renderer_stage  # noqa: E402
from core import exit_watchdog  # noqa: E402
from core.instance_lock import acquire_instance_lock, wait_for_previous_instance  # noqa: E402
from core.login_entry import HIDDEN_ARG  # noqa: E402
from core.page_server import install_page_server_adapter  # noqa: E402
from core import i18n, render_mode  # noqa: E402
from core.webview_threads import (  # noqa: E402
    guard_bridge_replies,
    install_daemon_bridge_threads,
    install_shown_answers,
)
from core.webview_permissions import (  # noqa: E402
    install_qt_feature_permission_handler,
    stop_automatic_media_access,
)
from core.renderer_network_guard import install_renderer_network_guard  # noqa: E402
from core import extension_server as extension_server_module  # noqa: E402
from core.extension_server import (  # noqa: E402
    DEV_MODE,
    EXTENSION_REQUEST_HEADER,
    VITE_DEV_SERVER,
    ExtensionServer,
    bind_extension_server,
)
from core.host_platform import (  # noqa: E402
    get_cache_root,
    get_data_dir,
    get_legacy_browser_dirs,
    is_linux,
    is_packaged_ca_bundle,
    is_windows,
    mark_wlib_owned,
)
from core.i18n import shown, t  # noqa: E402
from core.messages import msg, msg_join, msg_list  # noqa: E402
from core.smooth_scrolling import add_smooth_scrolling_flag  # noqa: E402

APP_DATA_DIR = get_data_dir()
PYWEBVIEW_STORAGE_DIR_NAME = "webview"
PYWEBVIEW_CACHE_VERSION_MARKER = ".webview-cache-version"
PACKAGED_WEBVIEW_CACHE_DIR_NAME = "wlib-bin"
PACKAGED_EXECUTABLE_NAMES = {"wlib-bin", "wlib"}
QTWEBENGINE_CACHE_DIR_NAME = "QtWebEngine"
PYWEBVIEW_QT_PROFILE_NAME = "pywebview"
PYWEBVIEW_HTTP_PORT = 42001
RENDERER_DIAGNOSTICS_LOG = os.path.join(APP_DATA_DIR, "renderer-diagnostics.log")
RENDERER_DIAGNOSTICS_MAX_BYTES = 512 * 1024
# The smallest window the UI is laid out for. It fits a Steam Deck screen
# (1280x800) and half of a 1920 px wide screen. Below 900 CSS px the sidebar
# collapses to its icon rail, and below 1080 the Library filters open as a drawer.
MIN_WINDOW_SIZE = (800, 600)
COVER_SERVICES_START_LIMIT_SECONDS = 5.0
HIDDEN_LOAD_LIMIT_SECONDS = 600.0
# Windows ends a program about five seconds after it said that the session ends.
SESSION_END_SYNC_SECONDS = 3.0
renderer_log_lock = threading.Lock()

if TYPE_CHECKING:
    from PyQt6.QtCore import QRect, Qt
    from webview import Window


class WebviewModule(Protocol):
    def create_window(
        self,
        title: str,
        url: str,
        *,
        js_api: Api,
        width: int,
        height: int,
        min_size: tuple[int, int],
        background_color: str,
        hidden: bool = False,
    ) -> Window: ...

    def start(
        self,
        func: Callable[..., None] | None = None,
        args: tuple[object, ...] | None = None,
        *,
        gui: str,
        debug: bool,
        http_server: bool,
        icon: str | None = None,
        http_port: int | None = None,
        private_mode: bool = True,
        storage_path: str | None = None,
    ) -> None: ...


class WaitEvent(Protocol):
    def wait(self, timeout: float | None = None) -> bool: ...


class _StartableService(Protocol):
    def start(self) -> None: ...


class _LoadedServicesApi(Protocol):
    @property
    def controller_watcher(self) -> _StartableService: ...

    @property
    def cover_cache(self) -> _StartableService: ...

    @property
    def cover_cards(self) -> _StartableService: ...

    def wait_for_first_library_load(self, timeout: float) -> bool: ...

    def start_schedule(self, *, hidden: bool = False) -> None: ...

    def follow_login_entry(self) -> None: ...


class _Launcher(Protocol):
    def shutdown(self) -> None: ...


class _LibrarySync(Protocol):
    def finish(self, timeout: float = 10) -> None: ...


class _SessionEndApi(Protocol):
    @property
    def launcher(self) -> _Launcher: ...

    @property
    def library_sync(self) -> _LibrarySync: ...


def run_loaded_services(
    loaded: WaitEvent,
    api: _LoadedServicesApi,
    *,
    hidden: bool = False,
    loaded_timeout: float = 60.0,
    cover_start_limit: float = COVER_SERVICES_START_LIMIT_SECONDS,
) -> None:
    """Start what waits for the page. `loaded` stays set, so this runs once per
    start of wLib, not for a page that loads again after it was unloaded."""
    if hidden:
        # Nobody waits for the page, and a login can take minutes.
        api.start_schedule(hidden=True)
        loaded_timeout = max(loaded_timeout, HIDDEN_LOAD_LIMIT_SECONDS)
    if loaded.wait(loaded_timeout):
        api.controller_watcher.start()
        _ = api.wait_for_first_library_load(cover_start_limit)
        api.cover_cache.start()
        api.cover_cards.start()
    # Also without a page: neither needs one.
    api.start_schedule()
    api.follow_login_entry()


class RendererEvents(Protocol):
    shown: WaitEvent
    loaded: WaitEvent


class RuntimeQtProfile(Protocol):
    def persistentStoragePath(self) -> str: ...

    def cachePath(self) -> str: ...

    def httpUserAgent(self) -> str: ...


class RuntimeQtPage(Protocol):
    def profile(self) -> RuntimeQtProfile: ...


class RuntimeQtWebView(Protocol):
    def page(self) -> RuntimeQtPage: ...


class RuntimeQtWindow(Protocol):
    webview: RuntimeQtWebView


class RendererDiagnosticsWindow(Protocol):
    events: RendererEvents
    native: RuntimeQtWindow | None

    def evaluate_js(self, script: str) -> object: ...


webview: WebviewModule | None = None

window_ref: Window | None = None


def get_packaged_webview_cache_path() -> str:
    return os.path.join(get_cache_root(), PACKAGED_WEBVIEW_CACHE_DIR_NAME)


def get_qtwebengine_cache_root() -> str:
    return os.path.join(get_cache_root(), QTWEBENGINE_CACHE_DIR_NAME)


def get_webview_storage_path(*, create: bool = True) -> str:
    storage_path = os.path.join(APP_DATA_DIR, PYWEBVIEW_STORAGE_DIR_NAME)
    if create:
        os.makedirs(storage_path, exist_ok=True)
    return storage_path


def get_packaged_webview_profile_cache_paths() -> list[str]:
    if is_linux():
        # Qt puts the cache under $XDG_CACHE_HOME/<application name> on Linux.
        # PyWebView leaves Qt's application name as the executable basename
        # (wlib-bin in packaged builds), so the profile cache is
        # ~/.cache/wlib-bin/QtWebEngine/pywebview, not ~/.cache/QtWebEngine.
        application_name = os.path.splitext(os.path.basename(sys.executable))[0]
        return [
            os.path.join(
                get_cache_root(),
                application_name,
                QTWEBENGINE_CACHE_DIR_NAME,
                PYWEBVIEW_QT_PROFILE_NAME,
            ),
        ]
    return [
        os.path.join(get_qtwebengine_cache_root(), PYWEBVIEW_QT_PROFILE_NAME),
    ]


def get_webview_cache_version_marker_path(profile_cache_path: str) -> str:
    # The marker sits next to the cache it describes, not in the data folder.
    # Builds that share a cache folder but not a data folder (a local test
    # build, Flatpak beside a native package) then still see each other's UI.
    return os.path.join(
        os.path.dirname(profile_cache_path), PYWEBVIEW_CACHE_VERSION_MARKER
    )


def get_legacy_webview_cache_version_marker_path() -> str:
    # Builds before the marker moved keep it in the data folder. While it
    # exists, an older build may have filled the cache since our last run.
    return os.path.join(APP_DATA_DIR, PYWEBVIEW_CACHE_VERSION_MARKER)


def is_packaged_wlib_runtime() -> bool:
    return bool(getattr(sys, "frozen", False)) and (
        os.path.splitext(os.path.basename(sys.executable))[0].lower()
        in PACKAGED_EXECUTABLE_NAMES
    )


def _clear_webview_cache_path(cache_path: str) -> None:
    if not os.path.lexists(cache_path):
        return
    # Remove a symlinked cache path itself; rmtree() refuses links, which would
    # leave a stale cache behind, and must never touch the link target.
    if os.path.islink(cache_path):
        os.remove(cache_path)
        return
    if os.path.isdir(cache_path):
        shutil.rmtree(cache_path)
        return
    os.remove(cache_path)


def get_webview_cache_key() -> str:
    # Rebuilds that keep APP_VERSION still ship a new UI, so key on its index.html too.
    try:
        index_html = os.path.join(get_bundle_root(), "ui", "dist", "index.html")
        with open(index_html, "rb") as f:
            return APP_VERSION + "+" + hashlib.sha256(f.read()).hexdigest()[:12]
    except OSError:
        return APP_VERSION


def ensure_packaged_webview_cache_fresh() -> None:
    if not is_packaged_wlib_runtime():
        print("[wLib] Skipping WebView cache cleanup: not packaged wlib-bin runtime")
        return

    profile_cache_paths = get_packaged_webview_profile_cache_paths()
    if not profile_cache_paths:
        print("[wLib] Failed to identify packaged WebView profile cache paths")
        return

    legacy_cache_path = get_packaged_webview_cache_path()
    marker_path = get_webview_cache_version_marker_path(profile_cache_paths[0])
    legacy_marker_path = get_legacy_webview_cache_version_marker_path()
    legacy_marker_present = os.path.lexists(legacy_marker_path)
    cache_key = get_webview_cache_key()
    recorded_version = ""

    try:
        with open(marker_path, encoding="utf-8") as marker_file:
            recorded_version = marker_file.read().strip()
    except FileNotFoundError:
        recorded_version = ""
    except Exception as e:
        print(f"[wLib] Failed to read WebView cache version marker: {e}")

    if recorded_version == cache_key and not legacy_marker_present:
        print(f"[wLib] WebView cache already fresh for version {cache_key}")
        return

    print(
        "[wLib] Clearing packaged WebView cache "
        + f"(previous_version={recorded_version or '<none>'}, "
        + f"legacy_marker={'present' if legacy_marker_present else 'absent'}, "
        + f"current_version={cache_key}, "
        + f"profile_paths={profile_cache_paths}, legacy_path={legacy_cache_path})"
    )

    active_cache_path = ""
    try:
        for cache_path in profile_cache_paths:
            active_cache_path = cache_path
            _clear_webview_cache_path(cache_path)
    except Exception as e:
        print(
            "[wLib] Failed to clear packaged WebView cache at "
            + f"{active_cache_path or '<unknown>'}: {e}"
        )
        return

    try:
        if legacy_cache_path not in profile_cache_paths:
            _clear_webview_cache_path(legacy_cache_path)
    except Exception as e:
        print(
            "[wLib] Failed to clear legacy packaged WebView cache at "
            + f"{legacy_cache_path}: {e}"
        )

    try:
        os.makedirs(os.path.dirname(marker_path), exist_ok=True)
        with open(marker_path, "w", encoding="utf-8") as marker_file:
            _ = marker_file.write(cache_key + "\n")
    except Exception as e:
        print(f"[wLib] Failed to write WebView cache version marker: {e}")
        return

    if legacy_marker_present:
        # An older build that runs next finds no marker and clears the cache.
        try:
            os.remove(legacy_marker_path)
        except FileNotFoundError:
            pass
        except Exception as e:
            print(f"[wLib] Failed to remove legacy WebView cache marker: {e}")

    print(f"[wLib] Packaged WebView cache is fresh for version {cache_key}")


def configure_ssl_certificates() -> str | None:
    runtime_dir = os.path.dirname(os.path.abspath(sys.executable))
    bundled_certifi_path = os.path.join(
        runtime_dir, "_internal", "certifi", "cacert.pem"
    )
    existing_cert_file = (os.environ.get("SSL_CERT_FILE") or "").strip()
    existing_requests_bundle = (os.environ.get("REQUESTS_CA_BUNDLE") or "").strip()
    existing_curl_bundle = (os.environ.get("CURL_CA_BUNDLE") or "").strip()
    selected_cert_file: str | None = None

    # A stale path in one of these variables overrides OpenSSL's built-in CA
    # locations (a missing SSL_CERT_FILE leaves zero trusted roots), so drop
    # values that do not point at a readable file instead of only logging them.
    for env_name, value in (
        ("SSL_CERT_FILE", existing_cert_file),
        ("REQUESTS_CA_BUNDLE", existing_requests_bundle),
        ("CURL_CA_BUNDLE", existing_curl_bundle),
    ):
        if value and not os.path.isfile(value):
            print(f"[wLib] Ignoring missing {env_name}: {value}")
            _ = os.environ.pop(env_name, None)
        # After an in-app update, older versions pass on the path inside their
        # own AppImage mount. It still exists now but is gone once they exit.
        elif is_packaged_ca_bundle(value) and os.path.realpath(
            value
        ) != os.path.realpath(bundled_certifi_path):
            print(f"[wLib] Ignoring {env_name} from another wLib: {value}")
            _ = os.environ.pop(env_name, None)
    existing_cert_file = (os.environ.get("SSL_CERT_FILE") or "").strip()
    existing_requests_bundle = (os.environ.get("REQUESTS_CA_BUNDLE") or "").strip()
    existing_curl_bundle = (os.environ.get("CURL_CA_BUNDLE") or "").strip()

    if existing_cert_file:
        selected_cert_file = existing_cert_file
    else:
        certifi_path = ""
        try:
            certifi_module = importlib.import_module("certifi")
            where_fn = getattr(certifi_module, "where", None)
            if callable(where_fn):
                certifi_candidate = where_fn()
                if isinstance(certifi_candidate, str):
                    certifi_path = certifi_candidate
        except Exception as e:
            print(f"[wLib] Failed to resolve certifi CA bundle: {e}")

        candidate_paths = [
            existing_requests_bundle,
            existing_curl_bundle,
            bundled_certifi_path,
            certifi_path,
            "/etc/ssl/certs/ca-certificates.crt",
            "/etc/ssl/cert.pem",
        ]
        for candidate in candidate_paths:
            if candidate and os.path.isfile(candidate):
                selected_cert_file = candidate
                break

    if selected_cert_file:
        os.environ["SSL_CERT_FILE"] = selected_cert_file
        os.environ["REQUESTS_CA_BUNDLE"] = selected_cert_file
        os.environ["CURL_CA_BUNDLE"] = selected_cert_file

    default_verify_paths = ssl.get_default_verify_paths()
    ssl_summary = (
        "[wLib] SSL certificates: "  # i18n-ignore: for the log
        + f"ssl_cert_file={os.environ.get('SSL_CERT_FILE') or '<unset>'}, "
        + f"requests_ca_bundle={os.environ.get('REQUESTS_CA_BUNDLE') or '<unset>'}, "
        + f"default_cafile={default_verify_paths.cafile or '<unset>'}, "
        + f"default_capath={default_verify_paths.capath or '<unset>'}"
    )
    print(ssl_summary)

    return selected_cert_file


# glibc mallopt() parameter that caps the number of malloc arenas.
_M_ARENA_MAX = -8
WLIB_MALLOC_ARENAS = 2


def limit_malloc_arenas() -> bool:
    """Cap glibc malloc arenas for the wLib process; True when the cap is set.

    glibc gives each busy thread its own arena (up to 8 per CPU core) and each
    arena keeps memory it freed. Qt WebEngine and the Python worker threads
    then hold about 15 MiB more at idle. Call this before threads start. It is
    a mallopt() call, not MALLOC_ARENA_MAX, so games and tools do not inherit it.
    """
    if not is_linux() or os.environ.get("MALLOC_ARENA_MAX"):
        return False
    import ctypes

    try:
        libc = ctypes.CDLL(None)
        # mallopt(M_ARENA_MAX) is glibc only; musl has a mallopt that ignores it.
        _ = libc.gnu_get_libc_version
        mallopt = libc.mallopt
    except (OSError, AttributeError):
        return False
    mallopt.argtypes = [ctypes.c_int, ctypes.c_int]
    mallopt.restype = ctypes.c_int
    return cast(int, mallopt(_M_ARENA_MAX, WLIB_MALLOC_ARENAS)) == 1


def add_no_zygote_flag(environ: MutableMapping[str, str]) -> bool:
    """Start Qt WebEngine without zygote helpers when its sandbox is off.

    The zygote only prepares sandboxed renderers. With the sandbox off it is
    two idle processes (about 13 MiB). Chromium refuses to start with
    --no-zygote while the sandbox is on, so the flag is added only when
    --no-sandbox or QTWEBENGINE_DISABLE_SANDBOX=1 already turned it off.
    """
    if not is_linux():
        return False
    flags = (environ.get("QTWEBENGINE_CHROMIUM_FLAGS") or "").split()
    sandbox_off = (
        "--no-sandbox" in flags or environ.get("QTWEBENGINE_DISABLE_SANDBOX") == "1"
    )
    if not sandbox_off or "--no-zygote" in flags:
        return False
    environ["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join([*flags, "--no-zygote"])
    return True


# V8 normally lets a page's old generation grow to a large size before its
# first full garbage collection. Library renders and scrolling make garbage
# fast, so with 1500 games the renderer held about 760 MiB, of which about
# 100 MiB was live. A small start size makes V8 collect early; it is not a
# limit, because V8 still grows the heap when live data needs it.
RENDERER_JS_FLAGS = "--initial-old-space-size=32"


def add_renderer_heap_flag(environ: MutableMapping[str, str]) -> bool:
    """Give the page renderer a small V8 start heap; keep the user's --js-flags."""
    flags = (environ.get("QTWEBENGINE_CHROMIUM_FLAGS") or "").split()
    if any(flag.startswith("--js-flags") for flag in flags):
        return False
    environ["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(
        [*flags, f"--js-flags={RENDERER_JS_FLAGS}"]
    )
    return True


def configure_qt_runtime_environment() -> dict[str, str]:
    session_type = (os.environ.get("XDG_SESSION_TYPE") or "").strip().lower()
    wayland_display = (os.environ.get("WAYLAND_DISPLAY") or "").strip()
    display = (os.environ.get("DISPLAY") or "").strip()

    override_platform = (os.environ.get("WLIB_QPA_PLATFORM") or "").strip()
    existing_platform = (os.environ.get("QT_QPA_PLATFORM") or "").strip()
    linux_host = is_linux()

    if override_platform:
        # The override replaces a user QT_QPA_PLATFORM too, so host programs
        # get neither value; the user chose a wLib-only setting.
        os.environ["QT_QPA_PLATFORM"] = override_platform
        mark_wlib_owned(os.environ, "QT_QPA_PLATFORM")
        selected_platform = override_platform
        source = "override"
    elif existing_platform:
        selected_platform = existing_platform
        source = "existing"
    elif linux_host and (session_type == "wayland" or wayland_display):
        selected_platform = ""
        source = "auto-wayland"
    elif linux_host and (session_type == "x11" or display):
        selected_platform = "xcb"
        os.environ["QT_QPA_PLATFORM"] = selected_platform
        mark_wlib_owned(os.environ, "QT_QPA_PLATFORM")
        source = "auto-x11"
    else:
        selected_platform = ""
        # Windows and other hosts keep Qt's native platform selection.
        source = "auto-default" if linux_host else "auto-native"

    platform_label = selected_platform or "<unset>"
    print(
        f"[wLib] Qt runtime environment: session={session_type or '<unknown>'}, wayland_display={wayland_display or '<unset>'}, display={display or '<unset>'}, qt_qpa_platform={platform_label}, source={source}"
    )

    return {
        "session_type": session_type,
        "wayland_display": wayland_display,
        "display": display,
        "qt_qpa_platform": selected_platform,
        "source": source,
    }


def _format_renderer_log_value(value: object) -> str:
    if value is None:
        return "<unset>"

    if isinstance(value, bool):
        return "true" if value else "false"

    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, sort_keys=True, default=str)

    text = str(value).strip()
    return text or "<unset>"


def _renderer_log_targets() -> list[str]:
    targets = [RENDERER_DIAGNOSTICS_LOG]
    launch_log = (os.environ.get("WLIB_LAUNCH_LOG") or "").strip()
    if launch_log and launch_log not in targets:
        targets.append(launch_log)
    appimage_log = (os.environ.get("WLIB_APPIMAGE_LAUNCH_LOG") or "").strip()
    if appimage_log and appimage_log not in targets:
        targets.append(appimage_log)
    return targets


def _trim_renderer_log_file(path: str) -> None:
    # Keep only the newest half once the log passes the cap. Never rewrite
    # through a symlink: that would truncate whatever file it points at.
    try:
        if (
            os.path.islink(path)
            or os.path.getsize(path) <= RENDERER_DIAGNOSTICS_MAX_BYTES
        ):
            return
        with open(path, "rb") as log_file:
            _ = log_file.seek(-(RENDERER_DIAGNOSTICS_MAX_BYTES // 2), os.SEEK_END)
            tail = log_file.read()
        newline = tail.find(b"\n")
        if newline != -1:
            tail = tail[newline + 1 :]
        with open(path, "wb") as log_file:
            _ = log_file.write(tail)
    except OSError as e:
        print(f"[wLib] Failed to trim renderer diagnostics {path}: {e}")


def log_renderer_diagnostics(stage: str, details: dict[str, object]) -> None:
    record_renderer_stage(stage, details)
    timestamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    header = f"[wLib] Renderer diagnostics ({stage})"  # i18n-ignore: for the log
    lines = [header]
    for key, value in details.items():
        lines.append(f"  {key}={_format_renderer_log_value(value)}")

    print("\n".join(lines))

    entry_lines = [f"=== {timestamp} | renderer:{stage} ==="]
    for key, value in details.items():
        entry_lines.append(f"{key}={_format_renderer_log_value(value)}")

    entry_text = "\n".join(entry_lines) + "\n"
    with renderer_log_lock:
        for target in _renderer_log_targets():
            try:
                target_dir = os.path.dirname(target)
                if target_dir:
                    os.makedirs(target_dir, exist_ok=True)
                with open(target, "a", encoding="utf-8") as log_file:
                    _ = log_file.write(entry_text)
                _trim_renderer_log_file(target)
            except OSError as e:
                print(f"[wLib] Failed to write renderer diagnostics to {target}: {e}")


def collect_renderer_environment_snapshot(*, dev_mode: bool) -> dict[str, object]:
    crash_guard_path = os.path.join(APP_DATA_DIR, ".gpu_crash_guard")
    return {
        "dev_mode": dev_mode,
        "session_type": os.environ.get("XDG_SESSION_TYPE") or "",
        "display": os.environ.get("DISPLAY") or "",
        "wayland_display": os.environ.get("WAYLAND_DISPLAY") or "",
        "qt_qpa_platform": os.environ.get("QT_QPA_PLATFORM") or "",
        "qt_quick_backend": os.environ.get("QT_QUICK_BACKEND") or "",
        "qsg_rhi_backend": os.environ.get("QSG_RHI_BACKEND") or "",
        "qt_opengl": os.environ.get("QT_OPENGL") or "",
        "qtwebengine_flags": os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS") or "",
        "libgl_always_software": os.environ.get("LIBGL_ALWAYS_SOFTWARE") or "",
        "gallium_driver": os.environ.get("GALLIUM_DRIVER") or "",
        "wlib_qpa_platform_override": os.environ.get("WLIB_QPA_PLATFORM") or "",
        "gpu_crash_guard_path": crash_guard_path,
        "gpu_crash_guard_present": os.path.isfile(crash_guard_path),
        "renderer_log": RENDERER_DIAGNOSTICS_LOG,
        "launch_log": os.environ.get("WLIB_LAUNCH_LOG") or "",
        "appimage_launch_log": os.environ.get("WLIB_APPIMAGE_LAUNCH_LOG") or "",
    }


def collect_pywebview_module_snapshot(
    webview_module: WebviewModule | None,
) -> dict[str, object]:
    qt_backend_path = ""
    qt_backend_renderer = ""
    qt_backend_webengine = ""

    try:
        qt_backend_module = importlib.import_module("webview.platforms.qt")
        qt_backend_path = str(getattr(qt_backend_module, "__file__", "") or "")
        qt_backend_renderer = str(getattr(qt_backend_module, "renderer", "") or "")
        qt_backend_webengine = str(getattr(qt_backend_module, "is_webengine", "") or "")
    except Exception as e:
        qt_backend_path = f"<error: {e}>"

    return {
        "pywebview_module_path": getattr(webview_module, "__file__", "")
        if webview_module
        else "",
        "pywebview_renderer": getattr(webview_module, "renderer", "")
        if webview_module
        else "",
        "pywebview_qt_backend_path": qt_backend_path,
        "pywebview_qt_backend_renderer": qt_backend_renderer,
        "pywebview_qt_backend_is_webengine": qt_backend_webengine,
    }


def _extract_native_renderer_details(
    window: RendererDiagnosticsWindow,
) -> dict[str, object]:
    native_window = window.native
    native_webview: RuntimeQtWebView | None = None
    native_page = None
    native_profile = None
    native_error = ""

    try:
        if native_window is not None:
            native_webview = native_window.webview
    except Exception as e:
        native_error = str(e)

    if native_webview is not None:
        try:
            native_page = native_webview.page()
        except Exception as e:
            native_error = str(e)

    if native_page is not None:
        try:
            native_profile = native_page.profile()
        except Exception as e:
            native_error = str(e)

    details: dict[str, object] = {
        "native_window_class": type(native_window).__name__ if native_window else "",
        "native_webview_class": type(native_webview).__name__ if native_webview else "",
        "native_page_class": type(native_page).__name__ if native_page else "",
        "native_profile_class": type(native_profile).__name__ if native_profile else "",
    }
    if native_error:
        details["native_introspection_error"] = native_error

    if native_profile is not None:
        try:
            details["qt_profile_storage_path"] = native_profile.persistentStoragePath()
        except Exception as e:
            details["qt_profile_storage_path_error"] = str(e)

        try:
            details["qt_profile_cache_path"] = native_profile.cachePath()
        except Exception as e:
            details["qt_profile_cache_path_error"] = str(e)

        try:
            details["qt_profile_http_user_agent"] = native_profile.httpUserAgent()
        except Exception as e:
            details["qt_profile_http_user_agent_error"] = str(e)

    return details


def _strip_url_query(value: object) -> object:
    # The window URL carries the extension import/open query, which can hold a
    # game title and F95 URL. Diagnostics must never expose library content.
    if not isinstance(value, str) or not value:
        return value
    from urllib.parse import unquote, urlsplit, urlunsplit

    parsed = urlsplit(value)
    # Decode the file path too so redact_paths() can match a home folder that
    # contains spaces or non-ASCII characters (%20, ...).
    path = unquote(parsed.path) if parsed.scheme == "file" else parsed.path
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def _probe_browser_renderer(window: RendererDiagnosticsWindow) -> dict[str, object]:
    probe_script = """
(() => {
  const probe = (kind) => {
    try {
      const canvas = document.createElement('canvas');
      const gl = canvas.getContext(kind, { antialias: true, failIfMajorPerformanceCaveat: false });
      if (!gl) {
        return null;
      }

      const debug = gl.getExtension('WEBGL_debug_renderer_info');
      const result = {
        context: kind,
        vendor: String(gl.getParameter(gl.VENDOR) || ''),
        renderer: String(gl.getParameter(gl.RENDERER) || ''),
        version: String(gl.getParameter(gl.VERSION) || ''),
        shadingLanguageVersion: String(gl.getParameter(gl.SHADING_LANGUAGE_VERSION) || ''),
      };

      if (debug) {
        result.unmaskedVendor = String(gl.getParameter(debug.UNMASKED_VENDOR_WEBGL) || '');
        result.unmaskedRenderer = String(gl.getParameter(debug.UNMASKED_RENDERER_WEBGL) || '');
      }

      return result;
    } catch (error) {
      return { context: kind, error: String(error) };
    }
  };

  return {
    location: window.location.href,
    userAgent: navigator.userAgent,
    hardwareConcurrency: navigator.hardwareConcurrency || null,
    webgl2: probe('webgl2'),
    webgl: probe('webgl'),
  };
})()
"""  # i18n-ignore: for the log

    try:
        probe_result = window.evaluate_js(probe_script)
    except Exception as e:
        return {"browser_probe_error": str(e)}

    if not isinstance(probe_result, dict):
        return {"browser_probe_result": probe_result}

    typed_probe_result = cast(dict[str, object], probe_result)

    details: dict[str, object] = {
        "page_location": _strip_url_query(typed_probe_result.get("location")),
        "js_user_agent": typed_probe_result.get("userAgent"),
        "js_hardware_concurrency": typed_probe_result.get("hardwareConcurrency"),
    }

    webgl2 = typed_probe_result.get("webgl2")
    webgl = typed_probe_result.get("webgl")
    selected_probe: dict[str, object] | None = None
    if isinstance(webgl2, dict):
        selected_probe = cast(dict[str, object], webgl2)
    elif isinstance(webgl, dict):
        selected_probe = cast(dict[str, object], webgl)

    details["webgl2_probe"] = webgl2
    details["webgl_probe"] = webgl
    if selected_probe is not None:
        details["detected_webgl_context"] = selected_probe.get("context")
        details["detected_webgl_vendor"] = selected_probe.get(
            "unmaskedVendor"
        ) or selected_probe.get("vendor")
        details["detected_webgl_renderer"] = selected_probe.get(
            "unmaskedRenderer"
        ) or selected_probe.get("renderer")
        details["detected_webgl_version"] = selected_probe.get("version")

    return details


def log_runtime_renderer_diagnostics() -> None:
    window = cast(RendererDiagnosticsWindow | None, window_ref)
    if window is None:
        log_renderer_diagnostics(
            "runtime", {"error": "window_ref is not available"}
        )  # i18n-ignore: for the log
        return

    if not window.events.shown.wait(30):
        log_renderer_diagnostics(
            "runtime",
            {
                "error": "timed out waiting for window to show"  # i18n-ignore: for the log
            },
        )
        return

    if not window.events.loaded.wait(60):
        log_renderer_diagnostics(
            "runtime",
            {
                "error": "timed out waiting for webview content to load",  # i18n-ignore: for the log
                **_extract_native_renderer_details(window),
            },
        )
        return

    runtime_details = {
        "pywebview_renderer": getattr(load_webview_module(), "renderer", ""),
        **_extract_native_renderer_details(window),
        **_probe_browser_renderer(window),
    }
    log_renderer_diagnostics("runtime", runtime_details)


def load_webview_module() -> WebviewModule | None:
    global webview

    if webview is not None:
        return webview

    try:
        webview = cast(WebviewModule, cast(object, importlib.import_module("webview")))
    except Exception as e:
        print(f"[wLib] Failed to import pywebview: {e}")
        webview = None

    return webview


_screen_tracker: object | None = None


def track_screen_size() -> None:
    """Record the wLib window's screen size (physical pixels) for gamescope.

    Runs once the window shows, then on the GUI thread whenever the window
    moves to another screen. Qt objects are read only on the GUI thread.
    """
    global _screen_tracker
    window = cast(RendererDiagnosticsWindow | None, window_ref)
    if window is None or not window.events.shown.wait(30):
        return
    native = cast(object, window.native)
    try:
        from PyQt6 import QtCore as qt_core
        from PyQt6.QtCore import QCoreApplication, QObject, Qt, pyqtSignal
        from PyQt6.QtGui import QScreen, QWindow
    except Exception:
        return
    app = QCoreApplication.instance()
    if app is None or native is None:
        return
    from core import display_info

    # pyqtSlot has no type hints; give it one so the methods keep theirs.
    slot = cast(
        Callable[..., Callable[[Callable[..., None]], Callable[..., None]]],
        cast(object, getattr(qt_core, "pyqtSlot")),
    )

    @final
    class _ScreenTracker(QObject):
        attach = pyqtSignal()

        def __init__(self) -> None:
            super().__init__()
            # Queued: the slot runs on the GUI thread, which owns this object.
            connect = cast(
                Callable[[object, Qt.ConnectionType], object], self.attach.connect
            )
            _ = connect(self._attach, Qt.ConnectionType.QueuedConnection)

        # Real Qt slots: a queued call to a plain Python method would run in
        # the thread that connected it, not in this object's (GUI) thread.
        @slot()
        def _attach(self) -> None:
            handle_getter = getattr(native, "windowHandle", None)
            handle = handle_getter() if callable(handle_getter) else None
            if not isinstance(handle, QWindow):
                return
            connect = cast(Callable[[object], object], handle.screenChanged.connect)
            _ = connect(self._update)
            self._update(handle.screen())

        @slot(QScreen)
        def _update(self, screen: QScreen | None) -> None:
            if screen is None:
                display_info.set_screen_size(None, None)
                return
            size = screen.geometry().size()
            ratio = screen.devicePixelRatio()
            display_info.set_screen_size(
                round(size.width() * ratio), round(size.height() * ratio)
            )

    tracker = _ScreenTracker()
    _ = tracker.moveToThread(app.thread())
    _screen_tracker = tracker
    tracker.attach.emit()


def start_runtime_renderer_diagnostics() -> None:
    # PyWebView runs the ``func`` passed to start() on a non-daemon thread and
    # Python waits for it at exit. The probe waits up to 30 s + 60 s for window
    # events, so closing the window before the page loads would keep the
    # process alive for over a minute. Run the probe on a daemon thread.
    threading.Thread(
        target=log_runtime_renderer_diagnostics,
        name="wlib-renderer-diagnostics",
        daemon=True,
    ).start()


def wait_for_port_free(port: int, timeout: float = 10.0) -> bool:
    """Wait until nothing listens on 127.0.0.1:port; True once it is free.

    A wLib that is still closing keeps its page server on this port after it
    released the single-instance port, and a window started meanwhile loads
    from the old server or none at all."""
    deadline = time.monotonic() + timeout
    while True:
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            # POSIX: let a port in TIME_WAIT count as free. Windows: the option
            # would let the probe bind a port that another socket listens on.
            if sys.platform != "win32":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", port))
            return True
        except OSError:
            if time.monotonic() >= deadline:
                return False
        finally:
            probe.close()
        time.sleep(0.2)


LEGACY_WEBVIEW_STORAGE = os.path.join("~", ".pywebview")
LEGACY_WEBVIEW_CACHE_DIRS = (
    "Cache",  # i18n-ignore: name of a folder
    "Code Cache",  # i18n-ignore: name of a folder
    "GPUCache",
    "DawnGraphiteCache",
    "DawnWebGPUCache",
    "GrShaderCache",
    "ShaderCache",
)


def adopt_legacy_webview_storage(storage_path: str) -> bool:
    """Copy the profile older versions left in ~/.pywebview, once.

    pywebview's Qt backend reads its storage path when it is imported, and
    the startup diagnostics imported it before start(), so the profile
    (saved UI state, cookies) went to ~/.pywebview instead. Copied, not
    moved: other pywebview apps use that folder too.
    """
    legacy = os.path.expanduser(LEGACY_WEBVIEW_STORAGE)
    try:
        if os.listdir(storage_path) or not os.path.isdir(
            os.path.join(legacy, "Local Storage")
        ):
            return False
        _ = shutil.copytree(
            legacy,
            storage_path,
            dirs_exist_ok=True,
            # Chromium rebuilds its caches; only the profile data is worth copying.
            ignore=shutil.ignore_patterns(*LEGACY_WEBVIEW_CACHE_DIRS),
        )
    except OSError as exc:
        print(f"[wLib] Could not copy the old WebView profile: {exc}")
        return False
    return True


def point_qt_backend_at_storage(storage_path: str) -> None:
    """Make an already-imported Qt backend use wLib's storage folder."""
    qt_backend = sys.modules.get("webview.platforms.qt")
    if qt_backend is not None:
        setattr(qt_backend, "_profile_storage_path", storage_path)


class PageServerPortBusyError(RuntimeError):
    """The fixed page server port is still taken; wLib must not open its window."""


PAGE_SERVER_PORT_BUSY_MESSAGE = msg(
    "window.start.port_in_use", port=PYWEBVIEW_HTTP_PORT
)


def prepare_render_mode(
    data_dir: str, environ: MutableMapping[str, str] | None = None
) -> render_mode.RenderDecision:
    """Choose GPU or software rendering before Qt starts (design D3, D4).

    A crash guard left by an earlier run means its window renderer failed:
    switch the Graphics rendering setting to Software and record when and why.
    The setting stays until the user chooses Automatic. The database must be
    ready (Api() created).
    """
    import sqlite3

    from core.database import get_setting, update_settings

    env = os.environ if environ is None else environ
    path = render_mode.guard_path(data_dir)
    record = render_mode.read_guard(path)
    found_fallback: dict[str, str] | None = None
    if record is not None and not record.means_gpu_failure:
        # The renderer had run well before the process ended without a clean
        # close (power cut, hard reset, killed process): not a GPU failure.
        print("[wLib] The last run did not close cleanly after its window loaded.")
        _ = render_mode.take_guard(path)
        record = None
    if record is not None:
        found_fallback = render_mode.fallback_from_guard(record)
        print(
            "[wLib] The last start failed in the GPU renderer "
            + f"({found_fallback['reason']}: {found_fallback['message'] or 'no message'}); "
            + "using software rendering until Graphics rendering is set to Automatic."
        )
        try:
            update_settings(
                {
                    render_mode.GRAPHICS_RENDERING_SETTING: render_mode.RENDERING_SOFTWARE,
                    render_mode.GRAPHICS_FALLBACK_SETTING: json.dumps(found_fallback),
                }
            )
        except (sqlite3.Error, OSError) as exc:
            # Keep the guard: the next start tries to record it again.
            print(f"[wLib] Could not save the software rendering fallback: {exc}")
        else:
            _ = render_mode.take_guard(path)
    try:
        setting = get_setting(render_mode.GRAPHICS_RENDERING_SETTING)
        fallback_value: object = get_setting(render_mode.GRAPHICS_FALLBACK_SETTING)
    except (sqlite3.Error, OSError) as exc:
        print(f"[wLib] Could not read the Graphics rendering setting: {exc}")
        setting, fallback_value = None, None
    if found_fallback is not None:
        setting, fallback_value = render_mode.RENDERING_SOFTWARE, found_fallback
    decision = render_mode.decide_render_mode(env, setting, fallback_value)
    render_mode.apply_render_decision(env, decision)
    return decision


def render_decision_details(
    decision: render_mode.RenderDecision,
) -> dict[str, object]:
    """The rendering fields of the startup renderer stage (Diagnostics)."""
    return {
        "render_mode": decision.mode,
        "render_mode_reason": decision.reason,
        "render_mode_detail": decision.detail,
        "render_fallback_at": decision.fallback_at,
    }


def watch_gpu_guard_stable(
    window: object,
    guard_file: str,
    delay: float = render_mode.STABLE_AFTER_SECONDS,
) -> bool:
    """Mark the crash guard stable once the page has loaded and run for `delay`.

    GPU failures happen while the renderer starts. A guard left after a run
    that got this far (power cut, hard reset, killed process) must not switch
    the device to software rendering for good. Returns False when the window
    has no `loaded` event.
    """
    events = cast(object, getattr(window, "events", None))
    hook = cast(_EventHook | None, getattr(events, "loaded", None))
    if hook is None:
        return False
    started = threading.Event()

    def mark() -> None:
        try:
            if render_mode.mark_guard_stable(guard_file):
                print("[wLib] GPU renderer ran well; crash guard marked stable.")
        except OSError as exc:
            print(f"[wLib] Could not mark the GPU crash guard stable: {exc}")

    def on_loaded() -> None:
        if started.is_set():
            return
        started.set()
        timer = threading.Timer(delay, mark)
        timer.daemon = True
        timer.start()

    hook += on_loaded
    return True


def install_qt_message_handler(guard_file: str) -> Callable[[], None]:
    """Record Qt GPU failure messages in the crash guard (design D2).

    Every message still goes to stderr in Qt's own format. Returns the step
    that puts Qt's default handler back.
    """
    try:
        from PyQt6 import QtCore
    except Exception as exc:
        print(f"[wLib] Could not install the Qt message handler: {exc}")
        return lambda: None

    def formatter(message_type: object, context: object, message: str) -> str:
        return QtCore.qFormatLogMessage(
            cast(QtCore.QtMsgType, message_type),
            cast(QtCore.QMessageLogContext, context),
            message,
        )

    def report(message: str) -> None:
        print(f"[wLib] GPU failure message from Qt: {message}", file=sys.stderr)

    handler = render_mode.make_qt_message_handler(guard_file, formatter, None, report)
    try:
        install = cast(Callable[[object], object], QtCore.qInstallMessageHandler)
        _ = install(handler)
    except Exception as exc:
        print(f"[wLib] Could not install the Qt message handler: {exc}")
        return lambda: None

    def restore() -> None:
        with suppress(Exception):
            _ = install(None)

    return restore


def start_webview(
    webview_module: WebviewModule,
    *,
    dev_mode: bool,
    icon_path: str | None,
    arm_gpu_guard: bool = False,
) -> None:
    storage_path = get_webview_storage_path()
    _ = adopt_legacy_webview_storage(storage_path)
    point_qt_backend_at_storage(storage_path)
    # The startup snapshot (collect_pywebview_module_snapshot) imported the Qt
    # backend, and that import can add --no-sandbox.
    # Qt WebEngine reads its flags later, in webview.start().
    _ = add_no_zygote_flag(os.environ)
    _ = add_renderer_heap_flag(os.environ)
    _ = add_smooth_scrolling_flag(os.environ)
    # pywebview's own handler raises on PyQt6, so clipboard writes hang.
    if not install_qt_feature_permission_handler():
        print("[wLib] Could not replace the WebView permission handler.")
    if not stop_automatic_media_access():
        print("[wLib] Could not turn off automatic camera and microphone access.")
    # Local only and turned-off sites also apply to the window's own requests.
    if not install_renderer_network_guard():
        print("[wLib] Could not install the WebView network guard.")
    # An open connection to the page server, or a bridge call that ends after
    # the window closed, must not keep wLib alive.
    _ = install_page_server_adapter(sys.modules.get("webview.http"))
    _ = install_daemon_bridge_threads(sys.modules.get("webview.util"))
    _ = install_shown_answers(sys.modules.get("webview.util"))

    if not dev_mode and not wait_for_port_free(PYWEBVIEW_HTTP_PORT):
        # The fixed port keeps the page origin, and so its saved UI state, the
        # same across runs. pywebview turns a missing port into this same port,
        # so there is no fallback: a window on another process's server cannot
        # read or keep its UI state.
        raise PageServerPortBusyError(PAGE_SERVER_PORT_BUSY_MESSAGE)

    def run_window() -> None:
        if dev_mode:
            webview_module.start(
                func=start_runtime_renderer_diagnostics,
                gui="qt",
                debug=False,
                http_server=True,
                private_mode=False,
                storage_path=storage_path,
                icon=icon_path,
            )
            return
        webview_module.start(
            func=start_runtime_renderer_diagnostics,
            gui="qt",
            debug=False,
            http_server=True,
            http_port=PYWEBVIEW_HTTP_PORT,
            private_mode=False,
            storage_path=storage_path,
            icon=icon_path,
        )

    # The crash guard covers only the window renderer: it is written right
    # before Qt starts and removed after the window closed. An error before
    # this point (database, busy port) is not a GPU failure.
    guard_file = render_mode.guard_path(APP_DATA_DIR)
    restore_message_handler = install_qt_message_handler(guard_file)
    armed = False
    if arm_gpu_guard:
        try:
            render_mode.arm_guard(guard_file)
            armed = True
        except OSError as exc:
            print(f"[wLib] Could not write the GPU crash guard: {exc}")
    try:
        run_window()
    finally:
        restore_message_handler()
    if armed and not render_mode.disarm_guard(guard_file):
        print(
            "[wLib] Qt reported a GPU failure; the next start uses software rendering."
        )


class _DestroyableWindow(Protocol):
    def destroy(self) -> None: ...


class _EventHook(Protocol):
    def __iadd__(self, handler: Callable[[], None]) -> _EventHook: ...


class _GeometryWidget(Protocol):
    def saveGeometry(self) -> Buffer: ...  # noqa: N802

    def restoreGeometry(self, geometry: bytes) -> bool: ...  # noqa: N802

    def isVisible(self) -> bool: ...  # noqa: N802

    def isMinimized(self) -> bool: ...  # noqa: N802

    def isMaximized(self) -> bool: ...  # noqa: N802

    def isFullScreen(self) -> bool: ...  # noqa: N802

    def normalGeometry(self) -> QRect: ...  # noqa: N802

    def windowState(self) -> Qt.WindowState: ...  # noqa: N802

    def setWindowState(self, state: Qt.WindowState) -> None: ...  # noqa: N802

    def width(self) -> int: ...

    def height(self) -> int: ...

    def resize(self, width: int, height: int) -> None: ...

    def hide(self) -> None: ...


# Keeps the main window's resize filter alive; Qt holds no Python reference.
_window_resize_filter: object | None = None


def _watch_resizes(widget: object, callback: Callable[[bool], None]) -> None:
    """Call ``callback(state_changed)`` on the GUI thread after each resize
    (False) or window state change (True) of ``widget``. Call this on the GUI
    thread."""
    global _window_resize_filter
    from PyQt6.QtCore import QEvent, QObject

    @final
    class _ResizeFilter(QObject):
        @override
        def eventFilter(self, a0: QObject | None, a1: QEvent | None) -> bool:  # noqa: N802
            if a1 is not None:
                kind = a1.type()
                if kind == QEvent.Type.Resize:
                    callback(False)
                elif kind == QEvent.Type.WindowStateChange:
                    callback(True)
            return False

    resize_filter = _ResizeFilter()
    cast(QObject, widget).installEventFilter(resize_filter)
    _window_resize_filter = resize_filter


def qt_platform_name() -> str:
    from PyQt6.QtGui import QGuiApplication

    return QGuiApplication.platformName()


def _has_normal_size(widget: _GeometryWidget, size: tuple[int, int]) -> bool:
    """Whether an expanded widget shows again with this normal size. On Linux
    Qt still reports it while hidden, but forgets it at the show."""
    if qt_platform_name() != "windows":
        return False
    normal = widget.normalGeometry()
    return (normal.width(), normal.height()) == size


def _on_a_screen(widget: _GeometryWidget) -> bool:
    from PyQt6.QtGui import QGuiApplication

    normal = widget.normalGeometry()
    return any(
        screen.geometry().intersects(normal) for screen in QGuiApplication.screens()
    )


def _set_normal_size(widget: _GeometryWidget, size: tuple[int, int]) -> None:
    """Make ``size`` the normal size of a hidden maximized or fullscreen
    widget, so "restore down" goes back to it."""
    from PyQt6.QtCore import Qt

    if _has_normal_size(widget, size):
        # The position would be lost.
        return
    state = widget.windowState()
    widget.setWindowState(Qt.WindowState.WindowNoState)
    widget.resize(*size)
    widget.setWindowState(state)


@dataclass(frozen=True)
class HiddenWindow:
    """Hide the main window and get it ready to show again. GUI thread only."""

    hide: Callable[[], None]
    prepare: Callable[[], None]


def track_window_state(window: object, *, start_hidden: bool = False) -> HiddenWindow:
    """Restore the main window's last size and maximized state before it
    first shows, and save them when it closes or hides.

    pywebview runs before_show and closing handlers on the GUI thread. Gaming
    Mode (gamescope) sizes the window itself, so it neither restores nor saves.

    With the Qt Wayland plugin, a maximize that the compositor starts makes Qt
    keep the maximized size as the normal size. So wLib records the last
    normal size itself and saves it next to Qt's geometry.

    With `start_hidden` the window is not shown at the start. Until its first
    show nothing is saved, and that show restores the saved state again: the
    screens can be other ones by then.
    """
    from core import steam_env, window_state

    def hide_only() -> None:
        widget = cast(_GeometryWidget | None, getattr(window, "native", None))
        if widget is not None:
            widget.hide()

    if steam_env.gaming_mode():
        return HiddenWindow(hide_only, lambda: None)
    events = cast(object, getattr(window, "events", None))
    # While hidden, a widget can report a wrong size: neither remember nor
    # save one. This is Qt's geometry from before.
    hidden: tuple[bytes, tuple[int, int] | None] | None = None
    never_shown = start_hidden
    # The last two sizes the window had while not maximized, fullscreen or
    # minimized, newest last.
    normal_sizes: list[tuple[int, int]] = []

    def native() -> _GeometryWidget | None:
        return cast(_GeometryWidget | None, getattr(window, "native", None))

    def expanded(widget: _GeometryWidget) -> bool:
        return widget.isMaximized() or widget.isFullScreen()

    def remember_normal_size(state_changed: bool = False) -> None:
        widget = native()
        if widget is None or widget.isMinimized() or hidden is not None or never_shown:
            return
        size = (widget.width(), widget.height())
        if not expanded(widget):
            if not normal_sizes or normal_sizes[-1] != size:
                normal_sizes[:] = [*normal_sizes[-1:], size]
        elif (
            state_changed
            and len(normal_sizes) == 2
            and normal_sizes[-1] == size
            and qt_platform_name() == "wayland"
        ):
            # Qt Wayland resizes to the maximized size before it reports the
            # maximized state, so that newest size was never a normal one.
            # Elsewhere the state can come first, with the normal size.
            _ = normal_sizes.pop()

    def normal_size(widget: _GeometryWidget) -> tuple[int, int] | None:
        """The size that "restore down" gives a maximized or fullscreen window."""
        if not normal_sizes or not expanded(widget):
            return None
        if normal_sizes[-1] == (widget.width(), widget.height()):
            # The resize came before the state on another platform too.
            return normal_sizes[0]
        return normal_sizes[-1]

    def restore_saved(widget: _GeometryWidget) -> None:
        saved = window_state.load()
        if saved is not None:
            if not widget.restoreGeometry(saved.geometry):
                print("[wLib] Ignoring saved window state that Qt did not accept")
            elif saved.normal_size is not None and expanded(widget):
                _set_normal_size(widget, saved.normal_size)
                normal_sizes[:] = [saved.normal_size]
        remember_normal_size()

    def restore() -> None:
        try:
            widget = native()
            if widget is None:
                return
            restore_saved(widget)
            _watch_resizes(widget, remember_normal_size)
        except Exception as e:
            print(f"[wLib] Failed to restore window state: {e}")

    def save() -> None:
        try:
            widget = native()
            # A minimized state must never come back; keep the last saved one.
            if (
                widget is None
                or widget.isMinimized()
                or hidden is not None
                or never_shown
            ):
                return
            window_state.save(bytes(widget.saveGeometry()), normal_size(widget))
        except Exception as e:
            print(f"[wLib] Failed to save window state: {e}")

    def hide() -> None:
        nonlocal hidden, never_shown
        if never_shown:
            shown = native()
            if shown is None or not shown.isVisible():
                return
            # Something showed it without prepare().
            never_shown = False
        # Again, because the window can change while the question is open.
        save()
        widget = native()
        if widget is not None:
            hidden = (bytes(widget.saveGeometry()), normal_size(widget))
            widget.hide()

    def prepare() -> None:
        """Before the hidden window shows, as at a start: Qt forgets the normal
        size of a maximized window on Linux, and `restoreGeometry()` moves a
        window whose screen is gone to another one."""
        nonlocal hidden, never_shown
        try:
            widget = native()
            if widget is None:
                return
            if never_shown:
                never_shown = False
                restore_saved(widget)
                return
            if hidden is None:
                return
            geometry, size = hidden
            if (
                size is not None
                and _has_normal_size(widget, size)
                and _on_a_screen(widget)
            ):
                # `restoreGeometry()` breaks the normal size of a maximized
                # window that Windows only hid.
                return
            _ = widget.restoreGeometry(geometry)
            if size is not None and expanded(widget):
                _set_normal_size(widget, size)
        except Exception as e:
            print(f"[wLib] Failed to prepare the window: {e}")
        finally:
            hidden = None

    for name, handler in (("before_show", restore), ("closing", save)):
        hook = cast(_EventHook | None, getattr(events, name, None))
        if hook is not None:
            hook += handler
    return HiddenWindow(hide, prepare)


def prepare_first_paint(hidden: HiddenWindow) -> None:
    """Right before a hidden window shows; on the GUI thread."""
    from core import ui_events

    ui_events.wake_page()
    hidden.prepare()


def focus_running_instance(*, hidden: bool = False) -> bool:
    """Ask the process serving port 8183 to show its window. A hidden start
    only asks whether it is a wLib."""
    import urllib.request

    request = urllib.request.Request(
        "http://127.0.0.1:8183/api/open" + ("?hidden=1" if hidden else ""),
        headers={EXTENSION_REQUEST_HEADER: "1"},
    )
    # Never route this loopback call through a configured HTTP proxy.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with cast(IO[bytes], opener.open(request, timeout=3)) as response:
            payload = cast(object, json.loads(response.read()))
            return isinstance(payload, dict) and "success" in cast(
                dict[str, object], payload
            )
    except Exception:
        # The server might still be starting or belong to another application.
        return False


def build_keyed_start_url(url: str, cache_key: str) -> str:
    """Give each UI build its own page URL.

    PyWebView serves index.html without working cache headers, so the WebView
    can keep an index.html from another build whose hashed assets this build
    does not have, and show a blank page. A new URL has no cached copy.
    """
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}build={quote(cache_key, safe='')}"


def gaming_mode_start_url(url: str, gaming_mode: bool) -> str:
    """Make the Gaming Mode flag available before the frontend mounts."""
    if not gaming_mode:
        return url
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}gamingMode=1"


def language_start_url(url: str, query: Mapping[str, str]) -> str:
    """Tell the page its language before it draws text (core/i18n.py). An
    English page has no part for it."""
    for name, value in query.items():
        if value:
            separator = "&" if "?" in url else "?"
            url = f"{url}{separator}{name}={quote(value, safe='')}"
    return url


def start_vite_dev_server() -> subprocess.Popen[bytes] | None:
    print("Starting Vite dev server...")
    # Change dir to the 'ui' folder relative to main.py
    ui_dir = os.path.join(os.path.dirname(__file__), "ui")
    if os.path.exists(ui_dir):
        # We start process and let it run
        return subprocess.Popen(
            ["npm.cmd" if os.name == "nt" else "npm", "run", "dev"],
            cwd=ui_dir,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    return None


def stop_vite_dev_server(process: subprocess.Popen[bytes] | None) -> None:
    if process is None:
        return
    try:
        process.terminate()
    except Exception as e:
        print(f"[wLib] Failed to stop Vite dev server: {e}")


def get_bundle_root() -> str:
    if getattr(sys, "frozen", False):
        return str(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))))
    return os.path.dirname(os.path.abspath(__file__))


def cleanup_legacy_browser_data() -> None:
    data_dir = os.path.realpath(get_data_dir())
    for path in get_legacy_browser_dirs():
        try:
            resolved = os.path.realpath(path)
            if (
                os.path.commonpath([data_dir, resolved]) != data_dir
                or resolved == data_dir
            ):
                print(
                    f"[wLib] Skipping legacy browser directory outside data directory: {path}"
                )
                continue
            if os.path.isdir(path):
                shutil.rmtree(path)
                print(f"[wLib] Removed legacy browser directory: {path}")
        except Exception as exc:
            print(f"[wLib] Failed to remove legacy browser directory {path}: {exc}")


def _startup_cleanup() -> None:
    cleanup_legacy_browser_data()
    try:
        from core.game_sandbox import prune_removed_sandboxes

        _ = prune_removed_sandboxes()
    except Exception as exc:
        print(f"[wLib] Failed to prune removed sandboxes: {exc}")
    try:
        from core.game_files import load_context, sweep_leftovers

        # Trash and move folders left by a crash or a quit during a move.
        _ = sweep_leftovers(load_context().library_folders)
    except Exception as exc:
        print(f"[wLib] Failed to sweep leftover game folders: {exc}")


def cleanup_legacy_browser_data_async() -> None:
    threading.Thread(target=_startup_cleanup, daemon=True).start()


def run_packaged_smoke_test() -> int:
    """Validate a source or frozen runtime without opening the desktop UI."""
    diagnostics: dict[str, object] = {
        "success": False,
        "frozen": bool(getattr(sys, "frozen", False)),
        "executable": sys.executable,
        "bundle_root": get_bundle_root(),
        "data_dir": APP_DATA_DIR,
    }
    try:
        for module_name in (
            "certifi",
            "webview",
            # Loads the Qt WebEngine binaries; a Qt core / WebEngine version
            # mismatch only fails here, not on `import webview`.
            "PyQt6.QtWebEngineWidgets",
            "cryptography.hazmat.primitives.ciphers.aead",
            # Keep awake (core/keep_awake.py).
            *(("PyQt6.QtDBus",) if is_linux() else ()),
        ):
            _ = importlib.import_module(module_name)

        from core.database import init_db

        init_db()
        bundle_root = get_bundle_root()
        required_assets = (
            os.path.join(bundle_root, "ui", "dist", "index.html"),
            os.path.join(bundle_root, "extension", "manifest.json"),
            os.path.join(bundle_root, "wlib.png"),
            os.path.join(bundle_root, "wlib-tray.png"),
            os.path.join(bundle_root, "locales", "en.json"),
        )
        missing_assets = [path for path in required_assets if not os.path.isfile(path)]
        if missing_assets:
            raise FileNotFoundError(
                msg(
                    "window.start.missing_packaged_assets",
                    files=msg_list(missing_assets),
                )
            )

        diagnostics.update(
            {
                "success": True,
                "assets": list(required_assets),
            }
        )
        print(json.dumps(diagnostics, ensure_ascii=False))
        return 0
    except Exception as error:
        diagnostics["error"] = str(error)
        print(json.dumps(diagnostics, ensure_ascii=False), file=sys.stderr)
        return 1
    finally:
        if _smoke_data_dir:
            shutil.rmtree(_smoke_data_dir, ignore_errors=True)


def data_dir_problem(path: str) -> str | None:
    """Why wLib cannot keep its library in `path`, or None when it can."""
    from core.data_folder import make_data_folder

    try:
        make_data_folder(path)
        with tempfile.NamedTemporaryFile(dir=path, prefix=".wlib-write-check-"):
            pass
    except OSError as exc:
        reason = exc.strerror or str(exc)
        return msg(
            "window.start.wlib_cannot_write_to_data_folder", path=path, reason=reason
        )
    return None


def show_fatal_startup_error(message: str) -> None:
    """Tell the user why wLib quit before its window could open.

    The app log may be what cannot be written, so this uses stderr and the
    desktop's own dialog or notification tools, whichever exists.
    """
    print(f"[wLib] {message}", file=sys.stderr)
    title, message = t("window.start.wlib_cannot_start"), shown(message)
    if is_windows():
        # The Windows build has no console, so stderr goes nowhere.
        try:
            import ctypes

            load_dll = cast(type[ctypes.CDLL], getattr(ctypes, "WinDLL"))
            message_box = load_dll("user32").MessageBoxW
            # MB_OK | MB_ICONERROR | MB_SETFOREGROUND
            _ = cast(object, message_box(None, message, title, 0x10 | 0x10000))
        except (OSError, AttributeError):
            pass
        return
    for command in (
        ["zenity", "--error", f"--title={title}", f"--text={message}"],
        ["kdialog", "--title", title, "--error", message],
        ["notify-send", "--urgency=critical", title, message],
    ):
        if shutil.which(command[0]) is None:
            continue
        try:
            done = subprocess.run(command, check=False, timeout=600)
            if done.returncode == 255:
                # zenity shows nothing when the locale of the computer is not
                # installed and a text is not ASCII, as most translations are.
                env = {**os.environ, "LC_ALL": "C.UTF-8"}
                _ = subprocess.run(command, check=False, timeout=600, env=env)
        except (OSError, subprocess.SubprocessError):
            continue
        return


def install_shutdown_signals(close: Callable[[], None]) -> bool:
    """Close the window on SIGTERM, SIGHUP or SIGINT, so shutdown runs.

    Python runs signal handlers only between bytecodes of the main thread,
    which the Qt event loop does not give back. The C-level handler still
    writes the signal number to the wakeup fd at once, so a thread waiting
    on that pipe closes the window, and the normal shutdown path saves
    playtime and finishes the last sync. A signal repeated after five
    seconds (a stuck shutdown) exits at once.
    """
    import signal

    if os.name == "nt" or threading.current_thread() is not threading.main_thread():
        return False
    read_fd, write_fd = os.pipe()
    os.set_blocking(write_fd, False)
    _ = signal.set_wakeup_fd(write_fd, warn_on_full_buffer=False)
    numbers = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
    for number in numbers:
        _ = signal.signal(number, lambda _signum, _frame: None)

    def watch() -> None:
        first: float | None = None
        while True:
            try:
                data = os.read(read_fd, 1)
            except OSError:
                return
            if not data:
                return
            if data[0] not in numbers:
                continue
            now = time.monotonic()
            if first is None:
                first = now
                print(f"[wLib] Received signal {data[0]}; closing.")
                try:
                    close()
                except Exception as exc:
                    print(f"[wLib] Could not close the window: {exc}")
            elif now - first >= 5:
                # A terminal closing sends SIGHUP and the launcher script
                # forwards SIGTERM; only a later repeat means "quit now".
                os._exit(128 + data[0])

    threading.Thread(target=watch, name="shutdown-signals", daemon=True).start()
    return True


def restore_ctrl_c() -> None:
    """Let Ctrl+C stop startup even when the launcher started wLib with it ignored.

    `wlib.sh` runs the app as a background job so it can forward SIGTERM, and
    a shell starts background jobs with SIGINT ignored; Python then leaves it
    ignored. Once the window exists, `install_shutdown_signals` takes over.
    """
    import signal

    if threading.current_thread() is threading.main_thread() and (
        signal.getsignal(signal.SIGINT) is signal.SIG_IGN
    ):
        _ = signal.signal(signal.SIGINT, signal.default_int_handler)


class InstanceWait(Enum):
    FOCUSED = "focused"
    TIMED_OUT = "timed_out"


INSTANCE_WAIT_SECONDS = 45.0
STILL_CLOSING_MESSAGE = msg("window.start.another_wlib_for_data_folder_still")

# The single-instance lock. It stays open until the process ends, so a wLib
# that is still closing keeps blocking a second copy; the OS frees it on exit.
_instance_lock: IO[bytes] | None = None


def wait_for_instance_lock(
    path: str,
    timeout: float = INSTANCE_WAIT_SECONDS,
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    lock_interval: float = 0.25,
    focus_interval: float = 2.0,
    hidden: bool = False,
) -> IO[bytes] | InstanceWait:
    """Wait for another wLib to let go of the data folder.

    Asks it to show its window first, and again about every two seconds: a
    copy that is still starting answers once its extension server runs.
    Returns the lock, FOCUSED when the other copy showed its window, or
    TIMED_OUT. A `hidden` start leaves the window of the other copy alone and
    gets FOCUSED when that copy runs.
    """
    deadline = clock() + timeout
    next_focus = clock()
    told = False
    while True:
        if clock() >= next_focus:
            if focus_running_instance(hidden=hidden):
                return InstanceWait.FOCUSED
            next_focus = clock() + focus_interval
        lock = acquire_instance_lock(path)
        if lock is not None:
            return lock
        if clock() >= deadline:
            return InstanceWait.TIMED_OUT
        if not told:
            print("[wLib] Waiting for the other wLib to close...")
            told = True
        sleep(lock_interval)


def main() -> None:
    global _instance_lock

    # Before any thread starts, so no thread gets an arena above the cap.
    _ = limit_malloc_arenas()
    restore_ctrl_c()
    # A window that says why wLib cannot start; the settings come later.
    i18n.start_from_computer()
    ssl_summary = configure_ssl_certificates()
    wait_for_previous_instance(sys.argv)
    hidden = HIDDEN_ARG in sys.argv

    try:
        instance_lock = acquire_instance_lock(APP_DATA_DIR)
        if instance_lock is None:
            print("[wLib] wLib is already running for this data folder.")
            waited = wait_for_instance_lock(APP_DATA_DIR, hidden=hidden)
            if waited is InstanceWait.FOCUSED:
                return
            if waited is InstanceWait.TIMED_OUT:
                if hidden:
                    # Nobody waits for this start.
                    return
                show_fatal_startup_error(STILL_CLOSING_MESSAGE)
                raise SystemExit(1)
            instance_lock = waited
    except OSError as exc:
        show_fatal_startup_error(
            msg(
                "window.start.wlib_cannot_lock_data_folder",
                folder=APP_DATA_DIR,
                reason=exc.strerror or exc,
            )
        )
        raise SystemExit(1) from exc
    _instance_lock = instance_lock

    try:
        finish_update = start_desktop(ssl_summary)
        # A staged Windows update runs after the final sync. The lock stays
        # held: the update helper waits for this process to end.
        if finish_update is not None:
            finish_update()
    finally:
        # Only Python and Qt teardown and atexit work remain; bound them.
        _ = exit_watchdog.arm(os.path.join(APP_DATA_DIR, "logs", "wlib.log"))


def finish_with_session(api: _SessionEndApi) -> None:
    """Windows shuts down, restarts or logs off: it ends wLib a few seconds from
    now, before the clean-up of `start_desktop()` runs. The quick steps first."""
    steps: tuple[tuple[str, Callable[[], object]], ...] = (
        (
            "clear the graphics guard",  # i18n-ignore: for the log
            lambda: render_mode.disarm_guard(render_mode.guard_path(APP_DATA_DIR)),
        ),
        ("save the playtime", api.launcher.shutdown),  # i18n-ignore: for the log
        (
            "finish the sync",  # i18n-ignore: for the log
            lambda: api.library_sync.finish(timeout=SESSION_END_SYNC_SECONDS),
        ),
    )
    for name, step in steps:
        try:
            _ = step()
        except Exception as exc:
            print(f"[wLib] Could not {name} at the end of the session: {exc}")


def wants_hidden_start(argv: list[str], restart: str, data_dir: str) -> bool:
    """Whether wLib starts in the tray: at login, or after an update that
    restarted a hidden wLib (`restart` is from `take_hidden_restart()`)."""
    from core import steam_env

    return (
        (HIDDEN_ARG in argv or restart == "hidden")
        and restart != "failed"
        and not steam_env.gaming_mode()
        # This start shows a message about the graphics.
        and not render_mode.last_run_failed(data_dir)
    )


def start_desktop(ssl_summary: str | None) -> Callable[[], None] | None:
    """Run the app; returns the step that finishes a staged update after exit."""
    global window_ref

    problem = data_dir_problem(APP_DATA_DIR)
    if problem:
        show_fatal_startup_error(
            msg_join([problem, msg("window.start.make_folder_writable")])
        )
        raise SystemExit(1)

    extension_server = bind_extension_server()
    # Older wLib processes only advertise ownership through the extension port.
    if extension_server is None and focus_running_instance(
        hidden=HIDDEN_ARG in sys.argv
    ):
        print("[wLib] wLib is already running; showing its window instead.")
        return

    _ = setup_app_log(APP_DATA_DIR)
    if is_linux():
        from core.steam_script import ensure_launch_script

        try:
            _ = ensure_launch_script()
        except OSError as exc:
            print(f"[wLib] Failed to update Steam launch script: {exc}")
    print(f"[wLib] SSL certificates: {ssl_summary or 'system defaults'}")
    database_ready = threading.Event()
    if extension_server is not None:
        # Serve focus requests before the slow WebView/API startup.
        print("Starting extension HTTP receiver on port 8183...")
        cast(ExtensionServer, extension_server).database_ready = database_ready
        threading.Thread(target=extension_server.serve_forever, daemon=True).start()
    _ = configure_qt_runtime_environment()
    ensure_packaged_webview_cache_fresh()
    webview_module = load_webview_module()

    if webview_module is None:
        raise RuntimeError(msg("window.start.pywebview_required_to_run"))

    startup_details: dict[str, object] = {
        **collect_renderer_environment_snapshot(dev_mode=DEV_MODE),
        **collect_pywebview_module_snapshot(webview_module),
    }
    log_renderer_diagnostics("startup", startup_details)

    from core.database import DatabaseDamagedError

    from core import app_update, steam_env

    restart = app_update.take_hidden_restart(
        app_update.default_paths().hidden_restart, APP_VERSION, time.time()
    )
    hidden = wants_hidden_start(sys.argv, restart, APP_DATA_DIR)
    try:
        api = Api(hidden_start=hidden)
    except DatabaseDamagedError as exc:
        if extension_server is not None:
            extension_server.server_close()
        show_fatal_startup_error(str(exc))
        raise SystemExit(1) from exc
    api.start_language()
    hidden = hidden and not api.setup_unfinished()
    if hidden:
        print("[wLib] Starting in the tray, without a window.")
    else:
        api.prepare_first_library()
    # The database is ready, and Qt has not read its variables yet.
    render_decision = prepare_render_mode(APP_DATA_DIR)
    record_renderer_stage(
        "startup",
        {
            **startup_details,
            **render_decision_details(render_decision),
            "qt_quick_backend": os.environ.get("QT_QUICK_BACKEND") or "",
        },
    )
    print(
        f"[wLib] Rendering: {render_decision.mode} ({render_decision.reason}"
        + (f": {render_decision.detail}" if render_decision.detail else "")
        + ")"
    )
    api._start_steam_sync(os.path.join(get_bundle_root(), "wlib.png"))  # pyright: ignore[reportPrivateUsage]
    try:
        api.prepare_app_update_on_start()
    except Exception as exc:
        print(f"[wLib] Failed to read the last app update: {exc}")
    # Only now, with the library open in its folder, an old copy may go.
    api.finish_data_folder_move_on_start()
    extension_server_module.api_ref = api
    database_ready.set()
    sync_result = api.sync_extension_files()
    api.set_startup_extension_sync_status(sync_result)
    if sync_result.get("success") is False:
        print(
            f"[wLib] Failed to sync browser extension files on startup: {sync_result.get('error', 'Unknown error')}"
        )
    elif sync_result.get("updated"):
        print(
            f"[wLib] Synced browser extension files on startup: {sync_result.get('installed_version') or '?'} (reason={sync_result.get('reason', 'unknown')})"
        )

    # Resolve base path for bundled assets (PyInstaller vs dev source)
    script_dir = get_bundle_root()

    url = build_keyed_start_url(
        os.path.join(script_dir, "ui", "dist", "index.html"), get_webview_cache_key()
    )
    vite_process = None

    if DEV_MODE:
        url = VITE_DEV_SERVER
        vite_process = start_vite_dev_server()
        # Give Vite a second to start
        time.sleep(2)

    url = gaming_mode_start_url(url, steam_env.gaming_mode())
    url = language_start_url(url, i18n.page_query())

    library_sync_started = False
    try:
        window = webview_module.create_window(
            "wLib - Game Manager",  # i18n-ignore: the name of the app
            url,
            js_api=api,
            width=1200,
            height=800,
            min_size=MIN_WINDOW_SIZE,
            background_color="#101014",
            hidden=hidden,
        )
        guard_bridge_replies(window)
        window_ref = window
        extension_server_module.window_ref = window
        from core import main_window

        main_window.install(window, starts_hidden=hidden)
        hidden_window = track_window_state(window, start_hidden=hidden)
        main_window.set_hooks(
            hide=hidden_window.hide,
            prepare=lambda: prepare_first_paint(hidden_window),
        )
        icon_path = os.path.join(script_dir, "wlib.png")
        # After track_window_state(), so the state is saved before a close
        # hides the window. From here on only `request_quit()` ends wLib.
        closing = api.install_close_control(
            window,
            destroy=cast(_DestroyableWindow, cast(object, window)).destroy,
            hide=hidden_window.hide,
            icon_path=os.path.join(script_dir, "wlib-tray.png"),
            gaming_mode=steam_env.gaming_mode,
            start_hidden=hidden,
            session_end=lambda: finish_with_session(api),
        )
        if install_shutdown_signals(closing.request_quit):
            main_window.signals_are_watched()
        # Events to the page go through the GUI-thread dispatcher (design D5),
        # so no sender waits for the page.
        from core import ui_events

        ui_events.install(window)
        # Desktop drops on this window only; the page gets single-use tokens.
        from core import native_drop

        _ = native_drop.install(window)
        if not render_decision.software:
            _ = watch_gpu_guard_stable(window, render_mode.guard_path(APP_DATA_DIR))
        api.set_window(window)
        if restart == "failed":
            api.show_failed_app_update()
        cleanup_legacy_browser_data_async()

        if extension_server is not None:
            cast(ExtensionServer, extension_server).sync_api = api
            api.library_sync.server_available = True

        def start_loaded_services() -> None:
            run_loaded_services(
                cast(RendererDiagnosticsWindow, cast(object, window)).events.loaded,
                api,
                hidden=hidden,
            )

        threading.Thread(target=start_loaded_services, daemon=True).start()
        threading.Thread(target=track_screen_size, daemon=True).start()
        api.library_sync.start()
        library_sync_started = True

        # Start the PyWebView UI loop
        # We set debug=False so it doesn't open the Web Inspector automatically
        try:
            start_webview(
                webview_module,
                dev_mode=DEV_MODE,
                icon_path=icon_path if os.path.exists(icon_path) else None,
                # In software mode there is nothing to fall back to.
                arm_gpu_guard=not render_decision.software,
            )
        except PageServerPortBusyError as exc:
            show_fatal_startup_error(str(exc))
            raise SystemExit(1) from exc
    finally:
        api.stop_close_control()
        api.stop_schedule()
        if api.steam_sync is not None:
            api.steam_sync.stop()
        api.controller_watcher.stop()
        api.cover_cache.stop()
        api.cover_cards.stop()
        # Release the port while the data-directory lock still protects final sync.
        if extension_server is not None:
            try:
                extension_server.shutdown()
                extension_server.server_close()
            except Exception as e:
                print(f"[wLib] Failed to stop extension HTTP server: {e}")
        # The UI loop has ended. Stop playtime UI events and write the final
        # playtime delta before the final library sync can take ten seconds;
        # atexit already does this, but that is too late for the last sync and
        # can race a playtime tick against a closed window.
        try:
            api.launcher.shutdown()
        except Exception as e:
            print(f"[wLib] Failed to flush playtime on shutdown: {e}")
        if library_sync_started:
            try:
                api.library_sync.finish(timeout=10)
            except Exception as e:  # e.g. the drive of the data folder is gone
                print(f"[wLib] Failed to finish the sync: {e}")
        # Cleanup Vite server when startup fails or the window closes,
        # otherwise the npm dev process leaks.
        stop_vite_dev_server(vite_process)
    return api.finish_app_update_on_exit


if __name__ == "__main__":
    if "--smoke-test" in sys.argv:
        raise SystemExit(run_packaged_smoke_test())
    main()

# SPDX-License-Identifier: GPL-3.0-or-later
import builtins
import http.client
from collections.abc import Callable
from io import BytesIO
import os
import subprocess
import sys
import json
import threading
from unittest.mock import MagicMock
from urllib.error import URLError

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import main

_real_install_shutdown_signals = main.install_shutdown_signals
_real_data_dir_problem = main.data_dir_problem
_real_install_page_server_adapter = main.install_page_server_adapter


@pytest.fixture(autouse=True)
def _no_process_wide_startup_effects(monkeypatch):
    """main() must not replace pytest's signal handlers or probe the real data dir."""
    monkeypatch.setattr(main, "install_shutdown_signals", lambda close: False)
    monkeypatch.setattr(main, "data_dir_problem", lambda path: None)
    # The page server patch changes pywebview for the whole test process.
    monkeypatch.setattr(main, "install_page_server_adapter", lambda _module: True)
    monkeypatch.setattr(main, "install_daemon_bridge_threads", lambda _module: True)
    monkeypatch.setattr(main, "install_shown_answers", lambda _module: True)
    # start_webview() adds Chromium flags; restore them after each test.
    monkeypatch.setenv(
        "QTWEBENGINE_CHROMIUM_FLAGS", os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    )
    monkeypatch.setenv("WLIB_SMOOTH_SCROLLING", "")
    monkeypatch.delenv("WLIB_SMOOTH_SCROLLING")


def _configure_packaged_webview_cache_runtime(monkeypatch, tmp_path):
    app_data_dir = tmp_path / "data"
    cache_home = tmp_path / "cache"
    monkeypatch.setattr(main, "APP_DATA_DIR", str(app_data_dir))
    monkeypatch.setattr(main, "get_cache_root", lambda: str(cache_home))
    monkeypatch.setattr(main, "is_linux", lambda: True)
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache_home))
    monkeypatch.setattr(main.sys, "frozen", True, raising=False)
    monkeypatch.setattr(main.sys, "executable", "/tmp/wlib-bin")
    monkeypatch.setattr(main, "get_bundle_root", lambda: str(tmp_path / "bundle"))
    webview_storage = app_data_dir / main.PYWEBVIEW_STORAGE_DIR_NAME
    qt_cache_dir = cache_home / "wlib-bin" / main.QTWEBENGINE_CACHE_DIR_NAME
    return {
        "app_data_dir": app_data_dir,
        "cache_path": qt_cache_dir / main.PYWEBVIEW_QT_PROFILE_NAME,
        "legacy_cache_path": cache_home / main.PACKAGED_WEBVIEW_CACHE_DIR_NAME,
        "marker_path": qt_cache_dir / main.PYWEBVIEW_CACHE_VERSION_MARKER,
        "legacy_marker_path": app_data_dir / main.PYWEBVIEW_CACHE_VERSION_MARKER,
        "webview_storage": webview_storage,
    }


def test_configure_qt_runtime_environment_prefers_wayland(monkeypatch):
    monkeypatch.setattr(main, "is_linux", lambda: True)
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.delenv("WLIB_QPA_PLATFORM", raising=False)
    monkeypatch.delenv("WLIB_OWNED_ENV", raising=False)

    result = main.configure_qt_runtime_environment()

    assert result["qt_qpa_platform"] == ""
    assert result["source"] == "auto-wayland"
    assert "QT_QPA_PLATFORM" not in os.environ
    assert "WLIB_OWNED_ENV" not in os.environ


def test_configure_qt_runtime_environment_sets_xcb_for_x11(monkeypatch):
    monkeypatch.setattr(main, "is_linux", lambda: True)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.delenv("WLIB_QPA_PLATFORM", raising=False)
    monkeypatch.delenv("WLIB_OWNED_ENV", raising=False)

    result = main.configure_qt_runtime_environment()

    assert result["qt_qpa_platform"] == "xcb"
    assert result["source"] == "auto-x11"
    assert os.environ["QT_QPA_PLATFORM"] == "xcb"
    assert os.environ["WLIB_OWNED_ENV"] == "QT_QPA_PLATFORM"


def test_configure_qt_runtime_environment_keeps_native_platform_on_windows(
    monkeypatch,
):
    monkeypatch.setattr(main, "is_linux", lambda: False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.delenv("WLIB_QPA_PLATFORM", raising=False)
    monkeypatch.delenv("WLIB_OWNED_ENV", raising=False)

    result = main.configure_qt_runtime_environment()

    assert result["qt_qpa_platform"] == ""
    assert result["source"] == "auto-native"
    assert "QT_QPA_PLATFORM" not in os.environ


def test_configure_qt_runtime_environment_honors_override(monkeypatch):
    monkeypatch.setattr(main, "is_linux", lambda: True)
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("WLIB_QPA_PLATFORM", "xcb")
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.delenv("WLIB_OWNED_ENV", raising=False)

    result = main.configure_qt_runtime_environment()

    assert result["qt_qpa_platform"] == "xcb"
    assert result["source"] == "override"
    assert os.environ["QT_QPA_PLATFORM"] == "xcb"
    assert os.environ["WLIB_OWNED_ENV"] == "QT_QPA_PLATFORM"


def test_configure_qt_runtime_environment_keeps_user_platform_unmarked(monkeypatch):
    monkeypatch.setattr(main, "is_linux", lambda: True)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("QT_QPA_PLATFORM", "wayland")
    monkeypatch.delenv("WLIB_QPA_PLATFORM", raising=False)
    monkeypatch.delenv("WLIB_OWNED_ENV", raising=False)

    result = main.configure_qt_runtime_environment()

    assert result["source"] == "existing"
    assert os.environ["QT_QPA_PLATFORM"] == "wayland"
    assert "WLIB_OWNED_ENV" not in os.environ


def test_configure_ssl_certificates_drops_missing_configured_bundles(
    monkeypatch, tmp_path
):
    missing = str(tmp_path / "missing-bundle.pem")
    for name in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
        monkeypatch.setenv(name, missing)
    monkeypatch.setattr(main.os.path, "isfile", lambda _path: False)

    assert main.configure_ssl_certificates() is None

    for name in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
        assert name not in os.environ


def test_configure_ssl_certificates_uses_a_valid_requests_bundle(monkeypatch, tmp_path):
    bundle = tmp_path / "corporate-ca.pem"
    bundle.write_text("certificate", encoding="utf-8")
    # setenv first so monkeypatch restores all three after the test:
    # configure_ssl_certificates() writes them to os.environ directly, and
    # delenv of an unset name records nothing. A leaked SSL_CERT_FILE that
    # names this fake bundle breaks every later ssl.create_default_context().
    for name in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
        monkeypatch.setenv(name, "")
    monkeypatch.delenv("SSL_CERT_FILE")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", str(bundle))
    monkeypatch.delenv("CURL_CA_BUNDLE")

    assert main.configure_ssl_certificates() == str(bundle)

    assert os.environ["SSL_CERT_FILE"] == str(bundle)
    assert os.environ["REQUESTS_CA_BUNDLE"] == str(bundle)
    assert os.environ["CURL_CA_BUNDLE"] == str(bundle)


def _packaged_ca_bundle(root) -> str:
    path = root / "_internal" / "certifi" / "cacert.pem"
    path.parent.mkdir(parents=True)
    path.write_text("certificate", encoding="utf-8")
    return str(path)


def test_configure_ssl_certificates_ignores_the_bundle_of_another_wlib(
    monkeypatch, tmp_path
):
    """After an in-app update the old AppImage mount is still there at startup (#164)."""
    old = _packaged_ca_bundle(tmp_path / ".mount_wLib-vOLD" / "usr" / "bin")
    new_dir = tmp_path / ".mount_wLib-vNEW" / "usr" / "bin"
    new = _packaged_ca_bundle(new_dir)
    monkeypatch.setattr(main.sys, "executable", str(new_dir / "wlib-bin"))
    for name in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
        monkeypatch.setenv(name, old)

    assert main.configure_ssl_certificates() == new

    for name in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
        assert os.environ[name] == new


def test_cleanup_legacy_browser_data_removes_owned_dirs_only(monkeypatch, tmp_path):
    data = tmp_path / "data"
    monkeypatch.setenv("WLIB_DATA_DIR", str(data))
    owned = [data / "browser_session", data / "playwright"]
    shared = tmp_path / "cache" / "ms-playwright"
    for path in [*owned, shared]:
        path.mkdir(parents=True)
        (path / "keep.txt").write_text("data")
    monkeypatch.setenv("WLIB_PLAYWRIGHT_BROWSERS_PATH", str(shared))
    main.cleanup_legacy_browser_data()
    assert all(not path.exists() for path in owned)
    assert (shared / "keep.txt").exists()


def test_cleanup_legacy_browser_data_logs_failure_and_continues(
    monkeypatch, tmp_path, capsys
):
    data = tmp_path / "data"
    monkeypatch.setenv("WLIB_DATA_DIR", str(data))
    for name in ("browser_session", "playwright"):
        (data / name).mkdir(parents=True)
    removal = MagicMock(side_effect=[PermissionError("locked"), None])
    monkeypatch.setattr(main.shutil, "rmtree", removal)
    main.cleanup_legacy_browser_data()
    assert removal.call_count == 2
    assert "locked" in capsys.readouterr().out


def test_cleanup_legacy_browser_data_refuses_outside_paths(monkeypatch, tmp_path):
    data = tmp_path / "data"
    shared = tmp_path / "shared"
    shared.mkdir()
    monkeypatch.setenv("WLIB_DATA_DIR", str(data))
    monkeypatch.setattr(main, "get_legacy_browser_dirs", lambda: [str(shared)])
    removal = MagicMock()
    monkeypatch.setattr(main.shutil, "rmtree", removal)
    main.cleanup_legacy_browser_data()
    removal.assert_not_called()


def test_get_packaged_webview_cache_path_uses_xdg_cache_home(monkeypatch, tmp_path):
    cache_home = tmp_path / "xdg-cache"
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache_home))
    monkeypatch.setattr("core.host_platform.sys.platform", "linux")

    cache_path = main.get_packaged_webview_cache_path()

    assert cache_path == os.path.join(
        str(cache_home), main.PACKAGED_WEBVIEW_CACHE_DIR_NAME
    )


def test_get_packaged_webview_profile_cache_paths_uses_qt_profile_cache_location(
    monkeypatch, tmp_path
):
    cache_home = tmp_path / "xdg-cache"
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache_home))
    monkeypatch.setattr("core.host_platform.sys.platform", "linux")
    monkeypatch.setattr(main, "is_linux", lambda: True)
    monkeypatch.setattr(main.sys, "executable", "/opt/wlib/wlib-bin")

    cache_paths = main.get_packaged_webview_profile_cache_paths()

    assert cache_paths == [
        os.path.join(
            str(cache_home),
            "wlib-bin",
            main.QTWEBENGINE_CACHE_DIR_NAME,
            main.PYWEBVIEW_QT_PROFILE_NAME,
        )
    ]


def test_get_packaged_webview_profile_cache_paths_on_windows(monkeypatch, tmp_path):
    cache_home = tmp_path / "cache"
    monkeypatch.setattr(main, "is_linux", lambda: False)
    monkeypatch.setattr(main, "get_cache_root", lambda: str(cache_home))

    assert main.get_packaged_webview_profile_cache_paths() == [
        os.path.join(
            str(cache_home),
            main.QTWEBENGINE_CACHE_DIR_NAME,
            main.PYWEBVIEW_QT_PROFILE_NAME,
        )
    ]


def test_ensure_packaged_webview_cache_fresh_clears_first_launch_cache(
    monkeypatch, tmp_path
):
    paths = _configure_packaged_webview_cache_runtime(monkeypatch, tmp_path)
    paths["cache_path"].mkdir(parents=True, exist_ok=True)
    (paths["cache_path"] / "stale-cache").write_text("old", encoding="utf-8")
    paths["webview_storage"].mkdir(parents=True, exist_ok=True)
    (paths["webview_storage"] / "prefs").write_text("keep", encoding="utf-8")

    main.ensure_packaged_webview_cache_fresh()

    assert not paths["cache_path"].exists()
    assert paths["marker_path"].read_text(encoding="utf-8").strip() == main.APP_VERSION
    assert (paths["webview_storage"] / "prefs").read_text(encoding="utf-8") == "keep"


def test_ensure_packaged_webview_cache_fresh_clears_legacy_cache(monkeypatch, tmp_path):
    paths = _configure_packaged_webview_cache_runtime(monkeypatch, tmp_path)
    paths["cache_path"].mkdir(parents=True, exist_ok=True)
    (paths["cache_path"] / "profile-cache").write_text("old", encoding="utf-8")
    paths["legacy_cache_path"].mkdir(parents=True, exist_ok=True)
    (paths["legacy_cache_path"] / "legacy-cache").write_text("old", encoding="utf-8")

    main.ensure_packaged_webview_cache_fresh()

    assert not paths["cache_path"].exists()
    # On Linux the legacy cache folder holds the marker, written after clearing.
    assert not (paths["legacy_cache_path"] / "legacy-cache").exists()
    assert paths["marker_path"].read_text(encoding="utf-8").strip() == main.APP_VERSION


def test_ensure_packaged_webview_cache_fresh_updates_changed_version(
    monkeypatch, tmp_path
):
    paths = _configure_packaged_webview_cache_runtime(monkeypatch, tmp_path)
    paths["cache_path"].mkdir(parents=True, exist_ok=True)
    (paths["cache_path"] / "old-cache").write_text("old", encoding="utf-8")
    paths["marker_path"].parent.mkdir(parents=True, exist_ok=True)
    paths["marker_path"].write_text("0.0.1\n", encoding="utf-8")

    main.ensure_packaged_webview_cache_fresh()

    assert not paths["cache_path"].exists()
    assert paths["marker_path"].read_text(encoding="utf-8").strip() == main.APP_VERSION


def test_ensure_packaged_webview_cache_fresh_preserves_unchanged_version_cache(
    monkeypatch, tmp_path
):
    paths = _configure_packaged_webview_cache_runtime(monkeypatch, tmp_path)
    paths["cache_path"].mkdir(parents=True, exist_ok=True)
    cache_file = paths["cache_path"] / "current-cache"
    cache_file.write_text("current", encoding="utf-8")
    paths["marker_path"].parent.mkdir(parents=True, exist_ok=True)
    paths["marker_path"].write_text(main.APP_VERSION + "\n", encoding="utf-8")

    main.ensure_packaged_webview_cache_fresh()

    assert cache_file.read_text(encoding="utf-8") == "current"
    assert paths["marker_path"].read_text(encoding="utf-8").strip() == main.APP_VERSION


def test_ensure_packaged_webview_cache_fresh_clears_cache_for_rebuilt_ui(
    monkeypatch, tmp_path
):
    paths = _configure_packaged_webview_cache_runtime(monkeypatch, tmp_path)
    paths["cache_path"].mkdir(parents=True, exist_ok=True)
    (paths["cache_path"] / "old-ui").write_text("old", encoding="utf-8")
    paths["marker_path"].parent.mkdir(parents=True, exist_ok=True)
    paths["marker_path"].write_text(main.APP_VERSION + "\n", encoding="utf-8")
    index_html = tmp_path / "bundle" / "ui" / "dist" / "index.html"
    index_html.parent.mkdir(parents=True)
    index_html.write_text("<script src=new.js>", encoding="utf-8")

    main.ensure_packaged_webview_cache_fresh()

    assert not paths["cache_path"].exists()
    marker = paths["marker_path"].read_text(encoding="utf-8").strip()
    assert marker.startswith(main.APP_VERSION + "+")

    (paths["cache_path"] / "new-ui").parent.mkdir(parents=True)
    (paths["cache_path"] / "new-ui").write_text("new", encoding="utf-8")
    main.ensure_packaged_webview_cache_fresh()
    assert (paths["cache_path"] / "new-ui").exists()


def test_ensure_packaged_webview_cache_fresh_sees_builds_with_other_data_folder(
    monkeypatch, tmp_path
):
    paths = _configure_packaged_webview_cache_runtime(monkeypatch, tmp_path)
    index_html = tmp_path / "bundle" / "ui" / "dist" / "index.html"
    index_html.parent.mkdir(parents=True)
    index_html.write_text("<script src=installed.js>", encoding="utf-8")
    main.ensure_packaged_webview_cache_fresh()
    paths["cache_path"].mkdir(parents=True)
    (paths["cache_path"] / "installed-ui").write_text("ok", encoding="utf-8")

    # A test build with its own data folder shares the cache folder.
    monkeypatch.setattr(main, "APP_DATA_DIR", str(tmp_path / "other-data"))
    index_html.write_text("<script src=test-build.js>", encoding="utf-8")
    main.ensure_packaged_webview_cache_fresh()
    assert not paths["cache_path"].exists()
    paths["cache_path"].mkdir(parents=True)
    (paths["cache_path"] / "test-build-ui").write_text("ok", encoding="utf-8")

    monkeypatch.setattr(main, "APP_DATA_DIR", str(paths["app_data_dir"]))
    index_html.write_text("<script src=installed.js>", encoding="utf-8")
    main.ensure_packaged_webview_cache_fresh()

    assert not paths["cache_path"].exists()
    assert paths["marker_path"].read_text(encoding="utf-8").strip() == (
        main.get_webview_cache_key()
    )


def test_ensure_packaged_webview_cache_fresh_clears_after_legacy_marker(
    monkeypatch, tmp_path
):
    paths = _configure_packaged_webview_cache_runtime(monkeypatch, tmp_path)
    paths["cache_path"].mkdir(parents=True)
    (paths["cache_path"] / "older-build-ui").write_text("old", encoding="utf-8")
    paths["marker_path"].write_text(main.APP_VERSION + "\n", encoding="utf-8")
    # An older build keeps its marker in the data folder and may have filled
    # the cache since this build last ran.
    paths["legacy_marker_path"].parent.mkdir(parents=True)
    paths["legacy_marker_path"].write_text(main.APP_VERSION + "\n", encoding="utf-8")

    main.ensure_packaged_webview_cache_fresh()

    assert not paths["cache_path"].exists()
    assert not paths["legacy_marker_path"].exists()
    assert paths["marker_path"].read_text(encoding="utf-8").strip() == main.APP_VERSION

    paths["cache_path"].mkdir(parents=True)
    (paths["cache_path"] / "current-ui").write_text("keep", encoding="utf-8")
    main.ensure_packaged_webview_cache_fresh()
    assert (paths["cache_path"] / "current-ui").read_text(encoding="utf-8") == "keep"


def test_ensure_packaged_webview_cache_fresh_keeps_legacy_marker_on_delete_failure(
    monkeypatch, tmp_path
):
    paths = _configure_packaged_webview_cache_runtime(monkeypatch, tmp_path)
    paths["cache_path"].mkdir(parents=True)
    paths["legacy_marker_path"].parent.mkdir(parents=True)
    paths["legacy_marker_path"].write_text("0.0.1\n", encoding="utf-8")

    def fail_rmtree(path: str) -> None:
        raise OSError(f"locked: {path}")

    monkeypatch.setattr(main.shutil, "rmtree", fail_rmtree)

    main.ensure_packaged_webview_cache_fresh()

    assert paths["legacy_marker_path"].exists()
    assert not paths["marker_path"].exists()


def test_ensure_packaged_webview_cache_fresh_skips_source_runtime(
    monkeypatch, tmp_path
):
    paths = _configure_packaged_webview_cache_runtime(monkeypatch, tmp_path)
    paths["cache_path"].mkdir(parents=True, exist_ok=True)
    cache_file = paths["cache_path"] / "source-cache"
    cache_file.write_text("keep", encoding="utf-8")
    monkeypatch.setattr(main.sys, "frozen", False, raising=False)
    monkeypatch.setattr(main.sys, "executable", sys.executable)

    main.ensure_packaged_webview_cache_fresh()

    assert cache_file.read_text(encoding="utf-8") == "keep"
    assert not paths["marker_path"].exists()


def test_ensure_packaged_webview_cache_fresh_skips_unexpected_frozen_executable(
    monkeypatch, tmp_path
):
    paths = _configure_packaged_webview_cache_runtime(monkeypatch, tmp_path)
    paths["cache_path"].mkdir(parents=True, exist_ok=True)
    cache_file = paths["cache_path"] / "other-cache"
    cache_file.write_text("keep", encoding="utf-8")
    monkeypatch.setattr(main.sys, "executable", "/tmp/other-bin")

    main.ensure_packaged_webview_cache_fresh()

    assert cache_file.read_text(encoding="utf-8") == "keep"
    assert not paths["marker_path"].exists()


def test_ensure_packaged_webview_cache_fresh_marks_missing_cache_success(
    monkeypatch, tmp_path
):
    paths = _configure_packaged_webview_cache_runtime(monkeypatch, tmp_path)

    main.ensure_packaged_webview_cache_fresh()

    assert not paths["cache_path"].exists()
    assert paths["marker_path"].read_text(encoding="utf-8").strip() == main.APP_VERSION


def test_ensure_packaged_webview_cache_fresh_keeps_marker_when_cache_unknown(
    monkeypatch, tmp_path, capsys
):
    paths = _configure_packaged_webview_cache_runtime(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "get_packaged_webview_profile_cache_paths", lambda: [])

    main.ensure_packaged_webview_cache_fresh()

    output = capsys.readouterr().out
    assert "Failed to identify packaged WebView profile cache paths" in output
    assert not paths["marker_path"].exists()


def test_ensure_packaged_webview_cache_fresh_keeps_marker_on_delete_failure(
    monkeypatch, tmp_path, capsys
):
    paths = _configure_packaged_webview_cache_runtime(monkeypatch, tmp_path)
    paths["cache_path"].mkdir(parents=True, exist_ok=True)
    paths["marker_path"].parent.mkdir(parents=True, exist_ok=True)
    paths["marker_path"].write_text("0.0.1\n", encoding="utf-8")

    def fail_rmtree(path: str) -> None:
        raise OSError(f"locked: {path}")

    monkeypatch.setattr(main.shutil, "rmtree", fail_rmtree)

    main.ensure_packaged_webview_cache_fresh()

    output = capsys.readouterr().out
    assert "Failed to clear packaged WebView cache" in output
    assert paths["cache_path"].exists()
    assert paths["marker_path"].read_text(encoding="utf-8").strip() == "0.0.1"


def test_ensure_packaged_webview_cache_fresh_continues_on_marker_write_failure(
    monkeypatch, tmp_path, capsys
):
    paths = _configure_packaged_webview_cache_runtime(monkeypatch, tmp_path)
    paths["cache_path"].mkdir(parents=True, exist_ok=True)
    (paths["cache_path"] / "stale-cache").write_text("old", encoding="utf-8")
    real_open = builtins.open

    def fail_marker_write(path, mode="r", *args, **kwargs):
        if os.fspath(path) == str(paths["marker_path"]) and "w" in mode:
            raise OSError("read-only marker")
        return real_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", fail_marker_write)

    main.ensure_packaged_webview_cache_fresh()

    output = capsys.readouterr().out
    assert "Failed to write WebView cache version marker" in output
    assert not paths["cache_path"].exists()
    assert not paths["marker_path"].exists()


def test_renderer_probe_strips_library_content_from_page_location():
    window = MagicMock()
    window.evaluate_js.return_value = {
        "location": (
            "file:///opt/wlib/ui/dist/index.html#/?action=import"
            "&f95url=https%3A%2F%2Ff95zone.to%2Fthreads%2Fsecret-game.123%2F"
            "&title=Secret+Game"
        ),
        "userAgent": "Test agent",
        "webgl2": None,
        "webgl": None,
    }

    details = main._probe_browser_renderer(window)

    assert details["page_location"] == "file:///opt/wlib/ui/dist/index.html"
    assert "Secret" not in json.dumps(details)
    assert "f95zone" not in json.dumps(details)


def test_renderer_probe_decodes_file_paths_for_home_redaction():
    window = MagicMock()
    window.evaluate_js.return_value = {
        "location": (
            "file:///home/John%20Doe/wLib/ui/dist/index.html#/?action=import"
            "&title=Hidden"
        ),
        "userAgent": "Test agent",
        "webgl2": None,
        "webgl": None,
    }

    details = main._probe_browser_renderer(window)

    assert details["page_location"] == "file:///home/John Doe/wLib/ui/dist/index.html"
    assert "Hidden" not in json.dumps(details)


def test_extract_native_renderer_details_includes_profile_cache_path():
    class FakeProfile:
        def persistentStoragePath(self):
            return "/tmp/wlib-storage"

        def cachePath(self):
            return "/tmp/wlib-cache"

        def httpUserAgent(self):
            return "Fake User Agent"

    class FakePage:
        def profile(self):
            return FakeProfile()

    class FakeWebView:
        def page(self):
            return FakePage()

    class FakeNativeWindow:
        webview = FakeWebView()

    window = MagicMock()
    window.native = FakeNativeWindow()

    details = main._extract_native_renderer_details(window)

    assert details["qt_profile_storage_path"] == "/tmp/wlib-storage"
    assert details["qt_profile_cache_path"] == "/tmp/wlib-cache"
    assert details["qt_profile_http_user_agent"] == "Fake User Agent"


class _StartApi:
    """The parts of `Api` that `start_desktop()` uses for a hidden start."""

    def __init__(self, *, hidden_start: bool = False) -> None:
        self.hidden_start = hidden_start

    def start_language(self) -> None:
        pass

    def setup_unfinished(self) -> bool:
        return False

    def prepare_first_library(self) -> None: ...

    def start_schedule(self, *, hidden: bool = False) -> None: ...

    def stop_schedule(self) -> None: ...

    def follow_login_entry(self) -> None: ...


def test_main_runs_webview_cache_cleanup_before_importing_webview(monkeypatch):
    call_order: list[str] = []
    fake_window = MagicMock()
    fake_webview = MagicMock()
    fake_webview.create_window.return_value = fake_window

    class FakeApi(_StartApi):
        steam_sync = None
        _start_steam_sync = MagicMock()
        install_close_control = MagicMock()
        stop_close_control = MagicMock()
        cover_cache = MagicMock()
        controller_watcher = MagicMock()
        cover_cards = MagicMock()
        library_sync = MagicMock()
        launcher = MagicMock()
        prepare_app_update_on_start = MagicMock()
        finish_data_folder_move_on_start = MagicMock()
        finish_app_update_on_exit = MagicMock()

        def sync_extension_files(self):
            return {"success": True}

        def set_startup_extension_sync_status(self, _status):
            return None

        def set_window(self, _window):
            return None

        def wait_for_first_library_load(self, _timeout):
            return True

    class FakeThread:
        def __init__(self, *, target, daemon):
            self.target = target
            self.daemon = daemon

        def start(self):
            return None

    monkeypatch.setattr(main, "configure_ssl_certificates", lambda: None)
    monkeypatch.setattr(main, "setup_app_log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(main, "configure_qt_runtime_environment", lambda: {})
    monkeypatch.setattr(
        main,
        "ensure_packaged_webview_cache_fresh",
        lambda: call_order.append("cleanup"),
    )
    monkeypatch.setattr(
        main,
        "load_webview_module",
        lambda: call_order.append("load_webview") or fake_webview,
    )
    monkeypatch.setattr(
        main, "log_renderer_diagnostics", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(
        main, "collect_renderer_environment_snapshot", lambda dev_mode: {}
    )
    monkeypatch.setattr(main, "collect_pywebview_module_snapshot", lambda _module: {})
    monkeypatch.setattr(main, "Api", FakeApi)
    monkeypatch.setattr(main, "cleanup_legacy_browser_data_async", lambda: None)
    monkeypatch.setattr(main.threading, "Thread", FakeThread)
    monkeypatch.setattr(main, "bind_extension_server", MagicMock())
    monkeypatch.setattr(
        main, "start_webview", lambda *_args, **_kwargs: call_order.append("start")
    )
    monkeypatch.setattr(main, "DEV_MODE", False)
    monkeypatch.setattr(main.sys, "argv", ["main.py"])

    main.main()

    assert call_order[:2] == ["cleanup", "load_webview"]


def test_extension_server_starts_before_slow_webview_startup(monkeypatch):
    order: list[str] = []
    server = MagicMock()
    server.serve_forever.side_effect = lambda **_kwargs: order.append("serve")
    fake_webview = MagicMock()
    fake_webview.create_window.return_value = MagicMock()
    fake_webview.create_window.return_value.events.loaded.wait.side_effect = (
        lambda _timeout: order.append("window loaded") or True
    )

    class FakeApi(_StartApi):
        steam_sync = None
        _start_steam_sync = MagicMock()
        install_close_control = MagicMock()
        stop_close_control = MagicMock()
        cover_cache = MagicMock()
        controller_watcher = MagicMock()
        cover_cards = MagicMock()
        library_sync = MagicMock()
        launcher = MagicMock()
        prepare_app_update_on_start = MagicMock()
        finish_data_folder_move_on_start = MagicMock()
        finish_app_update_on_exit = MagicMock()

        def sync_extension_files(self):
            return {"success": True}

        def set_startup_extension_sync_status(self, _status):
            return None

        def set_window(self, _window):
            return None

        def wait_for_first_library_load(self, _timeout):
            return True

    FakeApi.controller_watcher.start.side_effect = lambda: order.append(
        "watcher started"
    )
    FakeApi.controller_watcher.stop.side_effect = lambda: order.append(
        "watcher stopped"
    )

    class FakeThread:
        def __init__(self, *, target, daemon):
            self.target = target
            self.daemon = daemon

        def start(self):
            self.target()

    monkeypatch.setattr(main, "configure_ssl_certificates", lambda: None)
    monkeypatch.setattr(main, "setup_app_log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(main, "configure_qt_runtime_environment", lambda: {})
    monkeypatch.setattr(main, "ensure_packaged_webview_cache_fresh", lambda: None)
    monkeypatch.setattr(
        main,
        "load_webview_module",
        lambda: order.append("load") or fake_webview,
    )
    monkeypatch.setattr(main, "log_renderer_diagnostics", lambda *_a, **_k: None)
    monkeypatch.setattr(
        main, "collect_renderer_environment_snapshot", lambda dev_mode: {}
    )
    monkeypatch.setattr(main, "collect_pywebview_module_snapshot", lambda _m: {})
    monkeypatch.setattr(main, "Api", FakeApi)
    monkeypatch.setattr(main, "cleanup_legacy_browser_data_async", lambda: None)
    monkeypatch.setattr(main.threading, "Thread", FakeThread)
    monkeypatch.setattr(main, "bind_extension_server", lambda: server)
    monkeypatch.setattr(
        main, "start_webview", lambda *_args, **_kwargs: order.append("start")
    )
    monkeypatch.setattr(main, "DEV_MODE", False)
    monkeypatch.setattr(main.sys, "argv", ["main.py"])

    main.main()

    # A second launch during WebView startup must reach the server and exit;
    # otherwise both copies open windows and share the database.
    assert "serve" in order
    assert order.index("serve") < order.index("load")
    assert order.index("window loaded") < order.index("watcher started")
    assert order.index("watcher started") < order.index("watcher stopped")


def test_get_webview_storage_path_creates_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "APP_DATA_DIR", str(tmp_path))

    storage_path = main.get_webview_storage_path()

    assert storage_path == os.path.join(str(tmp_path), main.PYWEBVIEW_STORAGE_DIR_NAME)
    assert os.path.isdir(storage_path)


def test_start_webview_uses_persistent_storage_for_packaged_runtime(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(main, "APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        main,
        "RENDERER_DIAGNOSTICS_LOG",
        os.path.join(str(tmp_path), "renderer-diagnostics.log"),
    )
    webview_module = MagicMock()

    main.start_webview(webview_module, dev_mode=False, icon_path="/tmp/wlib.png")

    webview_module.start.assert_called_once()
    kwargs = webview_module.start.call_args.kwargs
    assert kwargs["http_server"] is True
    assert kwargs["http_port"] == main.PYWEBVIEW_HTTP_PORT
    assert kwargs["private_mode"] is False
    assert kwargs["storage_path"] == os.path.join(
        str(tmp_path), main.PYWEBVIEW_STORAGE_DIR_NAME
    )
    assert kwargs["icon"] == "/tmp/wlib.png"
    assert kwargs["func"] is main.start_runtime_renderer_diagnostics


def test_start_webview_preserves_dev_mode_without_fixed_http_port(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(main, "APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        main,
        "RENDERER_DIAGNOSTICS_LOG",
        os.path.join(str(tmp_path), "renderer-diagnostics.log"),
    )
    webview_module = MagicMock()

    main.start_webview(webview_module, dev_mode=True, icon_path=None)

    webview_module.start.assert_called_once()
    kwargs = webview_module.start.call_args.kwargs
    assert kwargs["http_server"] is True
    assert kwargs["private_mode"] is False
    assert kwargs["storage_path"] == os.path.join(
        str(tmp_path), main.PYWEBVIEW_STORAGE_DIR_NAME
    )
    assert "http_port" not in kwargs
    assert kwargs["icon"] is None
    assert kwargs["func"] is main.start_runtime_renderer_diagnostics


def test_start_webview_runs_renderer_diagnostics_on_a_daemon_thread(monkeypatch):
    started = threading.Event()
    release = threading.Event()
    observed: list[bool] = []

    def probe() -> None:
        observed.append(threading.current_thread().daemon)
        started.set()
        assert release.wait(5)

    monkeypatch.setattr(main, "log_runtime_renderer_diagnostics", probe)
    webview_module = MagicMock()

    main.start_webview(webview_module, dev_mode=False, icon_path=None)

    func = webview_module.start.call_args.kwargs["func"]
    assert func is main.start_runtime_renderer_diagnostics
    assert func is not probe
    func()
    assert started.wait(2)
    assert observed == [True]
    release.set()


def test_renderer_log_targets_include_appimage_log(monkeypatch, tmp_path):
    renderer_log = tmp_path / "renderer-diagnostics.log"
    appimage_log = tmp_path / "appimage-launch.log"
    monkeypatch.setattr(main, "RENDERER_DIAGNOSTICS_LOG", str(renderer_log))
    monkeypatch.setenv("WLIB_APPIMAGE_LAUNCH_LOG", str(appimage_log))

    assert main._renderer_log_targets() == [str(renderer_log), str(appimage_log)]


def test_renderer_log_targets_include_shared_launcher_log(monkeypatch, tmp_path):
    renderer_log = tmp_path / "renderer-diagnostics.log"
    launch_log = tmp_path / "wlib-launch.log"
    appimage_log = tmp_path / "appimage-launch.log"
    monkeypatch.setattr(main, "RENDERER_DIAGNOSTICS_LOG", str(renderer_log))
    monkeypatch.setenv("WLIB_LAUNCH_LOG", str(launch_log))
    monkeypatch.setenv("WLIB_APPIMAGE_LAUNCH_LOG", str(appimage_log))

    assert main._renderer_log_targets() == [
        str(renderer_log),
        str(launch_log),
        str(appimage_log),
    ]


def test_log_renderer_diagnostics_writes_renderer_and_launcher_logs(
    monkeypatch, tmp_path, capsys
):
    app_data_dir = tmp_path / "appdata"
    renderer_log = app_data_dir / "renderer-diagnostics.log"
    launch_log = tmp_path / "wlib-launch.log"
    monkeypatch.setattr(main, "APP_DATA_DIR", str(app_data_dir))
    monkeypatch.setattr(main, "RENDERER_DIAGNOSTICS_LOG", str(renderer_log))
    monkeypatch.setenv("WLIB_LAUNCH_LOG", str(launch_log))

    main.log_renderer_diagnostics(
        "startup",
        {
            "qt_qpa_platform": "xcb",
            "qt_quick_backend": "opengl",
            "gpu_crash_guard_present": False,
        },
    )

    output = capsys.readouterr().out
    assert "Renderer diagnostics (startup)" in output
    assert "qt_qpa_platform=xcb" in output
    assert "qt_quick_backend=opengl" in renderer_log.read_text(encoding="utf-8")
    assert "qt_quick_backend=opengl" in launch_log.read_text(encoding="utf-8")


def test_collect_renderer_environment_snapshot_reports_crash_guard(
    monkeypatch, tmp_path
):
    app_data_dir = tmp_path / "appdata"
    crash_guard = app_data_dir / ".gpu_crash_guard"
    app_data_dir.mkdir()
    crash_guard.write_text("", encoding="utf-8")
    monkeypatch.setattr(main, "APP_DATA_DIR", str(app_data_dir))
    monkeypatch.setattr(
        main,
        "RENDERER_DIAGNOSTICS_LOG",
        str(app_data_dir / "renderer-diagnostics.log"),
    )
    monkeypatch.setenv("QT_QPA_PLATFORM", "xcb")
    monkeypatch.setenv("QT_QUICK_BACKEND", "opengl")

    snapshot = main.collect_renderer_environment_snapshot(dev_mode=False)

    assert snapshot["qt_qpa_platform"] == "xcb"
    assert snapshot["qt_quick_backend"] == "opengl"
    assert snapshot["gpu_crash_guard_present"] is True
    assert snapshot["gpu_crash_guard_path"] == str(crash_guard)


def test_main_focuses_running_instance_instead_of_starting(monkeypatch):
    load_webview = MagicMock()
    setup_log = MagicMock()
    monkeypatch.setattr(main, "setup_app_log", setup_log)
    monkeypatch.setattr(main, "configure_ssl_certificates", lambda: None)
    monkeypatch.setattr(main, "bind_extension_server", lambda: None)
    monkeypatch.setattr(main, "focus_running_instance", lambda **_k: True)
    monkeypatch.setattr(main, "load_webview_module", load_webview)
    monkeypatch.setattr(main.sys, "argv", ["main.py"])

    main.main()

    load_webview.assert_not_called()
    setup_log.assert_not_called()


def test_packaged_smoke_does_not_create_logs(tmp_path, monkeypatch):
    from core import database

    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "wlib.db"))
    monkeypatch.setattr(main, "APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "get_bundle_root", lambda: str(tmp_path))
    # Qt WebEngine needs system GL libraries that CI runners do not ship.
    import_module = main.importlib.import_module
    monkeypatch.setattr(
        main.importlib,
        "import_module",
        lambda name: MagicMock() if name.startswith("PyQt6.") else import_module(name),
    )
    for relative in (
        "ui/dist/index.html",
        "extension/manifest.json",
        "wlib.png",
        "wlib-tray.png",
        "locales/en.json",
    ):
        asset = tmp_path / relative
        asset.parent.mkdir(parents=True, exist_ok=True)
        asset.write_text("fixture")
    assert main.run_packaged_smoke_test() == 0
    (tmp_path / "locales" / "en.json").unlink()
    assert main.run_packaged_smoke_test() == 1
    assert not (tmp_path / "logs").exists()


def test_renderer_stage_is_recorded(tmp_path, monkeypatch):
    from core.diagnostics import get_renderer_stages

    monkeypatch.setattr(
        main, "_renderer_log_targets", lambda: [str(tmp_path / "renderer.log")]
    )
    main.log_renderer_diagnostics("startup", {"gpu_vendor": "test GPU"})
    assert get_renderer_stages()["startup"] == {"gpu_vendor": "test GPU"}


def test_start_vite_dev_server_uses_platform_npm_command(monkeypatch):
    process = MagicMock()
    popen = MagicMock(return_value=process)
    monkeypatch.setattr(main.subprocess, "Popen", popen)
    assert main.start_vite_dev_server() is process
    assert popen.call_args.args[0] == [
        "npm.cmd" if os.name == "nt" else "npm",
        "run",
        "dev",
    ]


@pytest.mark.parametrize(
    "reply,expected",
    [
        (b'{"success": true}', True),
        (b'{"success": false, "error": "Application window is not ready"}', True),
        (b"<html>other app</html>", False),
        (b'["success"]', False),
        (URLError("refused"), False),
        (http.client.BadStatusLine("garbage"), False),
    ],
)
def test_focus_running_instance_only_trusts_wlib_replies(monkeypatch, reply, expected):
    opener = MagicMock()
    if isinstance(reply, Exception):
        opener.open.side_effect = reply
    else:
        opener.open.return_value = BytesIO(reply)
    monkeypatch.setattr("urllib.request.build_opener", lambda *_handlers: opener)

    assert main.focus_running_instance() is expected
    request = opener.open.call_args.args[0]
    assert request.full_url == "http://127.0.0.1:8183/api/open"
    assert request.get_header("X-wlib-extension") == "1"


def test_focus_running_instance_treats_a_truncated_reply_as_not_wlib(monkeypatch):
    response = MagicMock()
    response.__enter__.return_value = response
    response.read.side_effect = http.client.IncompleteRead(b"partial")
    opener = MagicMock()
    opener.open.return_value = response
    monkeypatch.setattr("urllib.request.build_opener", lambda *_handlers: opener)

    assert main.focus_running_instance() is False


def test_log_renderer_diagnostics_does_not_kill_startup_when_data_dir_unwritable(
    monkeypatch, tmp_path, capsys
):
    data_file = tmp_path / "file-not-dir"
    data_file.write_text("x", encoding="utf-8")
    monkeypatch.setattr(main, "APP_DATA_DIR", str(data_file))
    monkeypatch.setattr(
        main, "RENDERER_DIAGNOSTICS_LOG", str(data_file / "renderer.log")
    )

    # Must not raise even though APP_DATA_DIR cannot be created.
    main.log_renderer_diagnostics("startup", {"k": "v"})

    assert "Renderer diagnostics (startup)" in capsys.readouterr().out


def test_main_terminates_vite_when_webview_fails(monkeypatch):
    vite_process = MagicMock()
    extension_server = MagicMock()
    monkeypatch.setattr(main, "configure_ssl_certificates", lambda: None)
    monkeypatch.setattr(main, "setup_app_log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(main, "configure_qt_runtime_environment", lambda: {})
    monkeypatch.setattr(main, "ensure_packaged_webview_cache_fresh", lambda: None)
    monkeypatch.setattr(main, "log_renderer_diagnostics", lambda *_a, **_k: None)
    monkeypatch.setattr(
        main, "collect_renderer_environment_snapshot", lambda dev_mode: {}
    )
    monkeypatch.setattr(main, "collect_pywebview_module_snapshot", lambda _m: {})
    monkeypatch.setattr(main, "bind_extension_server", lambda: extension_server)
    fake_webview = MagicMock()
    fake_webview.create_window.return_value = MagicMock()
    monkeypatch.setattr(main, "load_webview_module", lambda: fake_webview)
    monkeypatch.setattr(main, "cleanup_legacy_browser_data_async", lambda: None)
    monkeypatch.setattr(main, "DEV_MODE", True)
    monkeypatch.setattr(main, "start_vite_dev_server", lambda: vite_process)
    monkeypatch.setattr(main.sys, "argv", ["main.py"])

    class FakeApi(_StartApi):
        steam_sync = None
        _start_steam_sync = MagicMock()
        install_close_control = MagicMock()
        stop_close_control = MagicMock()
        cover_cache = MagicMock()
        controller_watcher = MagicMock()
        cover_cards = MagicMock()
        library_sync = MagicMock()
        launcher = MagicMock()
        prepare_app_update_on_start = MagicMock()
        finish_data_folder_move_on_start = MagicMock()
        finish_app_update_on_exit = MagicMock()

        def sync_extension_files(self):
            return {"success": True}

        def set_startup_extension_sync_status(self, _s):
            return None

        def set_window(self, _w):
            return None

    monkeypatch.setattr(main, "Api", FakeApi)

    class FakeThread:
        def __init__(self, *, target, daemon):
            self.target = target

        def start(self):
            return None

    monkeypatch.setattr(main.threading, "Thread", FakeThread)

    def fail_webview(*_a, **_k):
        raise RuntimeError("webview failed")

    monkeypatch.setattr(main, "start_webview", fail_webview)

    with pytest.raises(RuntimeError, match="webview failed"):
        main.main()

    vite_process.terminate.assert_called_once()
    extension_server.shutdown.assert_called_once()
    extension_server.server_close.assert_called_once()


def test_main_flushes_playtime_before_the_final_sync(monkeypatch):
    order: list[str] = []
    fake_webview = MagicMock()
    fake_webview.create_window.return_value = MagicMock()

    class FakeApi(_StartApi):
        steam_sync = None
        _start_steam_sync = MagicMock()
        install_close_control = MagicMock()
        stop_close_control = MagicMock()
        cover_cache = MagicMock()
        controller_watcher = MagicMock()
        cover_cards = MagicMock()
        library_sync = MagicMock()
        launcher = MagicMock()
        prepare_app_update_on_start = MagicMock()
        finish_data_folder_move_on_start = MagicMock()
        finish_app_update_on_exit = MagicMock()

        def sync_extension_files(self):
            return {"success": True}

        def set_startup_extension_sync_status(self, _status):
            return None

        def set_window(self, _window):
            return None

        def wait_for_first_library_load(self, _timeout):
            return True

    FakeApi.launcher.shutdown.side_effect = lambda: order.append("playtime")
    FakeApi.library_sync.finish.side_effect = lambda timeout: order.append("sync")

    class FakeThread:
        def __init__(self, *, target, daemon):
            self.target = target

        def start(self):
            return None

    monkeypatch.setattr(main, "configure_ssl_certificates", lambda: None)
    monkeypatch.setattr(main, "setup_app_log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(main, "configure_qt_runtime_environment", lambda: {})
    monkeypatch.setattr(main, "ensure_packaged_webview_cache_fresh", lambda: None)
    monkeypatch.setattr(main, "log_renderer_diagnostics", lambda *_a, **_k: None)
    monkeypatch.setattr(
        main, "collect_renderer_environment_snapshot", lambda dev_mode: {}
    )
    monkeypatch.setattr(main, "collect_pywebview_module_snapshot", lambda _m: {})
    monkeypatch.setattr(main, "Api", FakeApi)
    monkeypatch.setattr(main, "cleanup_legacy_browser_data_async", lambda: None)
    monkeypatch.setattr(main.threading, "Thread", FakeThread)
    monkeypatch.setattr(main, "bind_extension_server", lambda: None)
    monkeypatch.setattr(main, "load_webview_module", lambda: fake_webview)
    monkeypatch.setattr(main, "start_webview", lambda *_a, **_k: None)
    monkeypatch.setattr(main, "DEV_MODE", False)
    monkeypatch.setattr(main.sys, "argv", ["main.py"])

    main.main()

    assert order == ["playtime", "sync"]


def test_main_gives_the_extension_server_the_api_and_the_window(monkeypatch):
    from core import extension_server as server_module

    window = MagicMock()
    fake_webview = MagicMock()
    fake_webview.create_window.return_value = window
    seen: dict[str, object] = {}

    class FakeApi(_StartApi):
        steam_sync = None
        _start_steam_sync = MagicMock()
        install_close_control = MagicMock()
        stop_close_control = MagicMock()
        cover_cache = MagicMock()
        controller_watcher = MagicMock()
        cover_cards = MagicMock()
        library_sync = MagicMock()
        launcher = MagicMock()
        prepare_app_update_on_start = MagicMock()
        finish_data_folder_move_on_start = MagicMock()
        finish_app_update_on_exit = MagicMock()

        def sync_extension_files(self):
            return {"success": True}

        def set_startup_extension_sync_status(self, _status):
            return None

        def set_window(self, _window):
            return None

        def wait_for_first_library_load(self, _timeout):
            return True

    class FakeThread:
        def __init__(self, *, target, daemon):
            self.target = target

        def start(self):
            return None

    class RecordingEvent(threading.Event):
        def set(self):
            # The handler waits on this event, then reads api_ref.
            seen["api_at_ready"] = server_module.api_ref
            super().set()

    def fake_start_webview(*_args, **_kwargs):
        seen["api"] = server_module.api_ref
        seen["window"] = server_module.window_ref

    monkeypatch.setattr(server_module, "api_ref", None)
    monkeypatch.setattr(server_module, "window_ref", None)
    monkeypatch.setattr(main, "configure_ssl_certificates", lambda: None)
    monkeypatch.setattr(main, "setup_app_log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(main, "configure_qt_runtime_environment", lambda: {})
    monkeypatch.setattr(main, "ensure_packaged_webview_cache_fresh", lambda: None)
    monkeypatch.setattr(main, "log_renderer_diagnostics", lambda *_a, **_k: None)
    monkeypatch.setattr(
        main, "collect_renderer_environment_snapshot", lambda dev_mode: {}
    )
    monkeypatch.setattr(main, "collect_pywebview_module_snapshot", lambda _m: {})
    monkeypatch.setattr(main, "Api", FakeApi)
    monkeypatch.setattr(main, "cleanup_legacy_browser_data_async", lambda: None)
    monkeypatch.setattr(main.threading, "Thread", FakeThread)
    monkeypatch.setattr(main.threading, "Event", RecordingEvent)
    monkeypatch.setattr(main, "bind_extension_server", lambda: None)
    monkeypatch.setattr(main, "load_webview_module", lambda: fake_webview)
    monkeypatch.setattr(main, "start_webview", fake_start_webview)
    monkeypatch.setattr(main, "DEV_MODE", False)
    monkeypatch.setattr(main.sys, "argv", ["main.py"])

    main.main()

    assert isinstance(seen["api"], FakeApi)
    assert seen["api_at_ready"] is seen["api"]
    assert seen["window"] is window
    min_width, min_height = fake_webview.create_window.call_args.kwargs["min_size"]
    # Fits a Steam Deck screen and half of a 1920 px wide screen.
    assert min_width <= 960 and min_height <= 800


def test_main_terminates_vite_when_window_creation_fails(monkeypatch):
    vite_process = MagicMock()
    extension_server = MagicMock()
    fake_webview = MagicMock()
    fake_webview.create_window.side_effect = RuntimeError("no display")

    class FakeApi(_StartApi):
        steam_sync = None
        _start_steam_sync = MagicMock()
        install_close_control = MagicMock()
        stop_close_control = MagicMock()
        cover_cache = MagicMock()
        controller_watcher = MagicMock()
        cover_cards = MagicMock()
        library_sync = MagicMock()
        launcher = MagicMock()
        prepare_app_update_on_start = MagicMock()
        finish_data_folder_move_on_start = MagicMock()
        finish_app_update_on_exit = MagicMock()

        def sync_extension_files(self):
            return {"success": True}

        def set_startup_extension_sync_status(self, _status):
            return None

        def set_window(self, _window):
            return None

        def wait_for_first_library_load(self, _timeout):
            return True

    class FakeThread:
        def __init__(self, *, target, daemon):
            self.target = target

        def start(self):
            return None

    monkeypatch.setattr(main, "configure_ssl_certificates", lambda: None)
    monkeypatch.setattr(main, "setup_app_log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(main, "configure_qt_runtime_environment", lambda: {})
    monkeypatch.setattr(main, "ensure_packaged_webview_cache_fresh", lambda: None)
    monkeypatch.setattr(main, "log_renderer_diagnostics", lambda *_a, **_k: None)
    monkeypatch.setattr(
        main, "collect_renderer_environment_snapshot", lambda dev_mode: {}
    )
    monkeypatch.setattr(main, "collect_pywebview_module_snapshot", lambda _m: {})
    monkeypatch.setattr(main, "Api", FakeApi)
    monkeypatch.setattr(main.threading, "Thread", FakeThread)
    monkeypatch.setattr(main, "bind_extension_server", lambda: extension_server)
    monkeypatch.setattr(main, "load_webview_module", lambda: fake_webview)
    monkeypatch.setattr(main, "start_vite_dev_server", lambda: vite_process)
    monkeypatch.setattr(main, "DEV_MODE", True)
    monkeypatch.setattr(main.sys, "argv", ["main.py"])

    with pytest.raises(RuntimeError, match="no display"):
        main.main()

    vite_process.terminate.assert_called_once()
    extension_server.shutdown.assert_called_once()
    extension_server.server_close.assert_called_once()
    FakeApi.library_sync.finish.assert_not_called()


def test_log_renderer_diagnostics_bounds_log_size(monkeypatch, tmp_path):
    renderer_log = tmp_path / "renderer-diagnostics.log"
    monkeypatch.setattr(main, "RENDERER_DIAGNOSTICS_LOG", str(renderer_log))
    monkeypatch.delenv("WLIB_LAUNCH_LOG", raising=False)
    monkeypatch.delenv("WLIB_APPIMAGE_LAUNCH_LOG", raising=False)
    with open(renderer_log, "w", encoding="utf-8") as f:
        for i in range(20000):
            _ = f.write(f"old-line-{i:05d} padding-padding-padding-padding\n")
    assert renderer_log.stat().st_size > main.RENDERER_DIAGNOSTICS_MAX_BYTES

    main.log_renderer_diagnostics("startup", {"probe": "new-entry"})

    content = renderer_log.read_text(encoding="utf-8")
    assert "probe=new-entry" in content
    assert content.startswith("old-line-")
    assert renderer_log.stat().st_size <= main.RENDERER_DIAGNOSTICS_MAX_BYTES


def test_trim_renderer_log_does_not_follow_symlinks(monkeypatch, tmp_path):
    log_path = str(tmp_path / "linked.log")
    monkeypatch.setattr(main.os.path, "islink", lambda p: p == log_path)
    monkeypatch.setattr(main.os.path, "getsize", lambda p: pytest.fail("followed link"))

    main._trim_renderer_log_file(log_path)


def test_clear_webview_cache_path_removes_symlink_not_target(monkeypatch, tmp_path):
    link_path = str(tmp_path / "cache-link")
    monkeypatch.setattr(main.os.path, "lexists", lambda p: p == link_path)
    monkeypatch.setattr(main.os.path, "islink", lambda p: p == link_path)
    monkeypatch.setattr(main.os.path, "isdir", lambda p: p == link_path)
    removed: list[str] = []
    monkeypatch.setattr(main.os, "remove", removed.append)
    monkeypatch.setattr(
        main.shutil, "rmtree", lambda *a, **k: pytest.fail("rmtree called")
    )

    main._clear_webview_cache_path(link_path)

    assert removed == [link_path]


def test_build_keyed_start_url_gives_each_build_its_own_page_url():
    url = main.build_keyed_start_url("/opt/wlib/ui/dist/index.html", "1.1.0+abc123")
    assert url == "/opt/wlib/ui/dist/index.html?build=1.1.0%2Babc123"
    assert main.gaming_mode_start_url(url, True) == url + "&gamingMode=1"
    assert main.build_keyed_start_url("/a/index.html?x=1", "1.0") == (
        "/a/index.html?x=1&build=1.0"
    )


def test_the_page_address_names_the_language(test_languages):
    from core import i18n

    url = main.gaming_mode_start_url(
        main.build_keyed_start_url("/a/index.html", "1.0"), True
    )
    i18n.start("en", "")
    assert main.language_start_url(url, i18n.page_query()) == url
    i18n.start("de", "")
    assert main.language_start_url(url, i18n.page_query()) == url + "&lang=de"
    assert (
        main.language_start_url("/a/index.html", i18n.page_query())
        == "/a/index.html?lang=de"
    )
    i18n.start("", str(test_languages / "pl.json"))
    assert main.language_start_url(url, i18n.page_query()) == (
        url + "&lang=pl&langFile=1"
    )


def test_build_keyed_start_url_resolves_on_the_ui_server(tmp_path):
    from urllib.parse import urljoin

    from webview.util import is_local_url

    index_html = tmp_path / "ui" / "dist" / "index.html"
    index_html.parent.mkdir(parents=True)
    index_html.write_text("<!doctype html>", encoding="utf-8")
    url = main.build_keyed_start_url(str(index_html), "1.1.0+abc123")

    # Same steps as PyWebView's BottleServer.start_server and Window._resolve_url.
    assert is_local_url(url)
    common_path = os.path.commonpath([url.split("#")[0]])
    if not os.path.isdir(common_path):
        common_path = os.path.dirname(common_path)
    assert common_path == str(index_html.parent)
    resolved = urljoin("http://127.0.0.1:42001/", os.path.relpath(url, common_path))
    assert resolved == "http://127.0.0.1:42001/index.html?build=1.1.0%2Babc123"


def test_gaming_mode_start_url_for_production_and_dev():
    for url in ("/tmp/ui/dist/index.html", "http://localhost:5173"):
        assert main.gaming_mode_start_url(url, True) == f"{url}?gamingMode=1"
        assert main.gaming_mode_start_url(url, False) == url


def test_wait_for_port_free_waits_for_a_closing_instance():
    import socket as socket_module

    holder = socket_module.socket()
    holder.bind(("127.0.0.1", 0))
    holder.listen()
    port = holder.getsockname()[1]
    try:
        assert main.wait_for_port_free(port, timeout=0.3) is False
    finally:
        holder.close()
    assert main.wait_for_port_free(port, timeout=1) is True


def test_data_dir_problem_reports_a_read_only_folder(tmp_path):
    assert _real_data_dir_problem(str(tmp_path / "new")) is None
    blocker = tmp_path / "file"
    blocker.write_text("x")
    problem = _real_data_dir_problem(str(blocker / "data"))
    assert problem and str(blocker / "data") in problem


def test_main_shows_an_error_when_the_data_dir_is_read_only(monkeypatch):
    shown = []
    monkeypatch.setattr(main, "configure_ssl_certificates", lambda: "")
    monkeypatch.setattr(main, "bind_extension_server", lambda: None)
    monkeypatch.setattr(main, "focus_running_instance", lambda **_k: False)
    monkeypatch.setattr(main, "data_dir_problem", lambda path: "cannot write")
    monkeypatch.setattr(main, "show_fatal_startup_error", shown.append)
    monkeypatch.setattr(main, "setup_app_log", lambda *_a, **_k: pytest.fail("logged"))
    with pytest.raises(SystemExit) as exit_info:
        main.main()
    assert exit_info.value.code == 1
    assert shown and shown[0].startswith("cannot write")


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
def test_sigterm_closes_the_window_through_the_shutdown_path(tmp_path):
    import subprocess

    script = (
        "import os, signal, sys, threading, time\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import main\n"
        "closed = threading.Event()\n"
        "assert main.install_shutdown_signals(closed.set)\n"
        "os.kill(os.getpid(), signal.SIGTERM)\n"
        "print('closed' if closed.wait(5) else 'not closed', flush=True)\n"
    )
    root = os.path.dirname(os.path.dirname(__file__))
    result = subprocess.run(
        [sys.executable, "-c", script, root],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "WLIB_DATA_DIR": str(tmp_path)},
        check=False,
    )
    # The process survives the signal and closes the window instead.
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith("closed")
    assert "not closed" not in result.stdout


def test_fatal_startup_error_uses_a_message_box_on_windows(monkeypatch):
    import ctypes

    shown = []

    class _User32:
        def MessageBoxW(self, hwnd, text, title, flags):  # noqa: N802
            shown.append((text, title))
            return 1

    monkeypatch.setattr(main, "is_windows", lambda: True)
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: _User32(), raising=False)
    monkeypatch.setattr(
        main.shutil, "which", lambda _name: pytest.fail("no Linux tools")
    )
    main.show_fatal_startup_error("The data folder is read-only.")
    assert shown == [("The data folder is read-only.", "wLib cannot start")]


@pytest.mark.parametrize(("status", "locales"), [(0, [""]), (255, ["", "C.UTF-8"])])
def test_fatal_startup_error_shows_without_the_locale_of_the_computer(
    monkeypatch, status, locales
):
    used = []

    def run(command, env=None, **_kwargs):
        assert command[0] == "zenity"
        used.append((env or {}).get("LC_ALL", ""))
        return subprocess.CompletedProcess(command, status if len(used) == 1 else 0)

    monkeypatch.setattr(main, "is_windows", lambda: False)
    monkeypatch.setattr(main.shutil, "which", lambda name: name)
    monkeypatch.setattr(main.subprocess, "run", run)
    main.show_fatal_startup_error("Schließe es.")
    assert used == locales


def test_webview_profile_goes_to_the_data_folder(tmp_path, monkeypatch):
    import types

    home = tmp_path / "home"
    legacy = home / ".pywebview"
    (legacy / "Local Storage").mkdir(parents=True)
    (legacy / "Local Storage" / "leveldb").write_text("ui state")
    (legacy / "GPUCache").mkdir()
    (legacy / "GPUCache" / "data_0").write_bytes(b"cache")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    storage = tmp_path / "data" / "webview"
    storage.mkdir(parents=True)

    assert main.adopt_legacy_webview_storage(str(storage)) is True
    assert (storage / "Local Storage" / "leveldb").read_text() == "ui state"
    assert (legacy / "Local Storage" / "leveldb").exists()  # copied, not moved
    assert not (storage / "GPUCache").exists()  # caches are rebuilt, not copied
    # Once the data folder has a profile it is never overwritten.
    (legacy / "Local Storage" / "leveldb").write_text("other app")
    assert main.adopt_legacy_webview_storage(str(storage)) is False
    assert (storage / "Local Storage" / "leveldb").read_text() == "ui state"

    backend = types.ModuleType("webview.platforms.qt")
    backend._profile_storage_path = str(legacy)  # pyright: ignore[reportAttributeAccessIssue]
    monkeypatch.setitem(sys.modules, "webview.platforms.qt", backend)
    main.point_qt_backend_at_storage(str(storage))
    assert backend._profile_storage_path == str(storage)  # pyright: ignore[reportAttributeAccessIssue]


def test_main_reports_a_damaged_database_and_exits(monkeypatch):
    from core.database import DatabaseDamagedError

    shown = []
    server = MagicMock()

    def damaged_api(**_kwargs):
        raise DatabaseDamagedError("The library database is damaged.")

    monkeypatch.setattr(main, "configure_ssl_certificates", lambda: None)
    monkeypatch.setattr(main, "setup_app_log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(main, "configure_qt_runtime_environment", lambda: {})
    monkeypatch.setattr(main, "ensure_packaged_webview_cache_fresh", lambda: None)
    monkeypatch.setattr(main, "load_webview_module", lambda: MagicMock())
    monkeypatch.setattr(main, "log_renderer_diagnostics", lambda *_a, **_k: None)
    monkeypatch.setattr(
        main, "collect_renderer_environment_snapshot", lambda dev_mode: {}
    )
    monkeypatch.setattr(main, "collect_pywebview_module_snapshot", lambda _module: {})
    monkeypatch.setattr(main, "Api", damaged_api)
    monkeypatch.setattr(main.threading, "Thread", MagicMock())
    monkeypatch.setattr(main, "bind_extension_server", lambda: server)
    monkeypatch.setattr(main, "show_fatal_startup_error", shown.append)
    monkeypatch.setattr(main, "start_webview", lambda *_a, **_k: pytest.fail("started"))
    monkeypatch.setattr(main.sys, "argv", ["main.py"])

    with pytest.raises(SystemExit) as exit_info:
        main.main()

    assert exit_info.value.code == 1
    assert shown == ["The library database is damaged."]
    server.server_close.assert_called_once()


def test_unusable_data_folder_reaches_the_startup_check(tmp_path):
    # Importing the app must not fail before main() can show the dialog.
    import subprocess

    blocker = tmp_path / "file"
    blocker.write_text("x")
    env = {**os.environ, "WLIB_DATA_DIR": str(blocker / "wlib")}
    code = "import main; print(main.data_dir_problem(main.APP_DATA_DIR))"
    result = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "cannot write to its data folder" in result.stdout


class _FakeEvent:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self

    def fire(self):
        return [handler() for handler in self.handlers]


class _FakeNative:
    """Records Qt calls; the state is "normal", "maximized" or "minimized"."""

    def __init__(self, geometry=b"saved-geometry", state="normal", accept=True):
        self.geometry = geometry
        self.state = state
        self.accept = accept
        self.size = (1200, 800)
        # What Qt remembers of a maximized window; None: Qt lost it (Linux).
        self.normal = None
        self.calls = []

    def saveGeometry(self):  # noqa: N802
        return bytearray(self.geometry)

    def restoreGeometry(self, geometry):  # noqa: N802
        self.calls.append(("restoreGeometry", geometry))
        if self.accept and geometry.startswith(b"max"):
            self.state = "maximized"
        return self.accept

    def isVisible(self):  # noqa: N802
        return False

    def isMinimized(self):  # noqa: N802
        return self.state == "minimized"

    def isMaximized(self):  # noqa: N802
        return self.state == "maximized"

    def isFullScreen(self):  # noqa: N802
        return False

    def normalGeometry(self):  # noqa: N802
        from PyQt6.QtCore import QRect

        return QRect(300, 150, *(self.normal or self.size))

    def windowState(self):  # noqa: N802
        return self.state

    def setWindowState(self, state):  # noqa: N802
        self.calls.append(("setWindowState", state))

    def width(self):
        return self.size[0]

    def height(self):
        return self.size[1]

    def resize(self, width, height):
        self.calls.append(("resize", width, height))

    def hide(self):
        self.calls.append("hide")


class _FakeStateWindow:
    def __init__(self, native):
        self.native = native
        self.events = MagicMock()
        self.events.before_show = _FakeEvent()
        self.events.closing = _FakeEvent()


@pytest.fixture
def state_window(monkeypatch):
    """Not in Gaming Mode; the resize filter callback is kept in ``watched``."""
    from core import steam_env

    monkeypatch.setattr(steam_env, "gaming_mode", lambda: False)
    watched = []
    monkeypatch.setattr(
        main, "_watch_resizes", lambda widget, callback: watched.append(callback)
    )

    def make(native):
        window = _FakeStateWindow(native)
        main.track_window_state(window)
        return window, watched

    return make


def test_track_window_state_restores_saved_geometry(state_window):
    from core import window_state

    window_state.save(b"from-last-close")
    window, watched = state_window(_FakeNative())

    window.events.before_show.fire()

    assert window.native.calls == [("restoreGeometry", b"from-last-close")]
    assert len(watched) == 1


def test_track_window_state_keeps_default_without_saved_state(state_window):
    window, watched = state_window(_FakeNative())

    window.events.before_show.fire()

    assert window.native.calls == []
    assert len(watched) == 1


def test_track_window_state_logs_geometry_qt_refused(state_window, capsys):
    from core import window_state

    window_state.save(b"old-qt-bytes", (1500, 900))
    window, _ = state_window(_FakeNative(accept=False))

    window.events.before_show.fire()

    assert "did not accept" in capsys.readouterr().out
    assert [call[0] for call in window.native.calls] == ["restoreGeometry"]


def test_track_window_state_sets_normal_size_of_maximized_restore(state_window):
    from PyQt6.QtCore import Qt

    from core import window_state

    window_state.save(b"maximized", (1500, 900))
    window, _ = state_window(_FakeNative())

    window.events.before_show.fire()

    assert window.native.calls == [
        ("restoreGeometry", b"maximized"),
        ("setWindowState", Qt.WindowState.WindowNoState),
        ("resize", 1500, 900),
        ("setWindowState", "maximized"),
    ]


def test_track_window_state_skips_normal_size_when_not_maximized(state_window):
    from core import window_state

    window_state.save(b"normal", (1500, 900))
    window, _ = state_window(_FakeNative())

    window.events.before_show.fire()

    assert window.native.calls == [("restoreGeometry", b"normal")]


def test_track_window_state_saves_on_close(state_window):
    from core import window_state

    window, _ = state_window(_FakeNative(geometry=b"closing-geometry"))
    window.events.before_show.fire()
    results = window.events.closing.fire()

    assert window_state.load() == window_state.SavedWindowState(b"closing-geometry")
    # pywebview cancels the close when a closing handler returns False.
    assert False not in results


def test_track_window_state_saves_normal_size_when_closed_maximized(state_window):
    from core import window_state

    native = _FakeNative(geometry=b"max-bytes")
    window, watched = state_window(native)
    window.events.before_show.fire()
    native.size = (1500, 900)
    watched[0](False)
    # Qt Wayland resizes to the maximized size before it reports the state.
    native.size = (1920, 1010)
    watched[0](False)
    native.state = "maximized"
    watched[0](True)

    window.events.closing.fire()

    assert window_state.load() == window_state.SavedWindowState(
        b"max-bytes", (1500, 900)
    )


def test_track_window_state_keeps_restored_normal_size_while_maximized(state_window):
    from core import window_state

    window_state.save(b"maximized", (1500, 900))
    native = _FakeNative(geometry=b"maximized-again")
    window, watched = state_window(native)
    window.events.before_show.fire()
    native.size = (1920, 1010)
    watched[0](False)

    window.events.closing.fire()

    assert window_state.load() == window_state.SavedWindowState(
        b"maximized-again", (1500, 900)
    )


def test_track_window_state_records_latest_normal_size(state_window):
    from core import window_state

    native = _FakeNative(geometry=b"max-bytes")
    window, watched = state_window(native)
    window.events.before_show.fire()
    for size in [(1300, 800), (1400, 850), (1400, 850)]:
        native.size = size
        watched[0](False)
    # A state change while not maximized keeps the newest size.
    watched[0](True)
    native.state = "maximized"
    native.size = (1920, 1010)
    watched[0](True)

    window.events.closing.fire()

    assert window_state.load().normal_size == (1400, 850)


def test_track_window_state_skips_save_when_minimized(state_window):
    from core import window_state

    window_state.save(b"maximized-before")
    window, _ = state_window(_FakeNative(geometry=b"minimized", state="minimized"))

    window.events.closing.fire()

    assert window_state.load() == window_state.SavedWindowState(b"maximized-before")


def test_track_window_state_does_nothing_in_gaming_mode(monkeypatch):
    from core import steam_env

    monkeypatch.setattr(steam_env, "gaming_mode", lambda: True)
    window = _FakeStateWindow(_FakeNative())

    main.track_window_state(window)

    assert window.events.before_show.handlers == []
    assert window.events.closing.handlers == []


def test_track_window_state_errors_do_not_propagate(state_window, monkeypatch, capsys):
    from core import window_state

    def broken(*_args, **_kwargs):
        raise OSError("disk gone")

    monkeypatch.setattr(window_state, "load", broken)
    monkeypatch.setattr(window_state, "save", broken)
    window, _ = state_window(_FakeNative())

    window.events.before_show.fire()
    results = window.events.closing.fire()

    assert False not in results
    out = capsys.readouterr().out
    assert "Failed to restore window state: disk gone" in out
    assert "Failed to save window state: disk gone" in out


def test_watch_resizes_reports_resize_and_state_change():
    from PyQt6.QtCore import QEvent, QObject

    calls = []
    target = QObject()
    main._watch_resizes(target, calls.append)
    resize_filter = main._window_resize_filter

    for kind in (QEvent.Type.Resize, QEvent.Type.WindowStateChange, QEvent.Type.Move):
        assert resize_filter.eventFilter(target, QEvent(kind)) is False

    assert calls == [False, True]


def _free_port() -> int:
    import socket as socket_module

    with socket_module.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_start_webview_installs_the_daemon_page_server(monkeypatch, tmp_path):
    import webview.http as webview_http

    from core import page_server

    original = webview_http.ThreadedAdapter
    monkeypatch.setattr(webview_http, "ThreadedAdapter", original)
    monkeypatch.setattr(
        main, "install_page_server_adapter", _real_install_page_server_adapter
    )
    monkeypatch.setattr(main, "APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "adopt_legacy_webview_storage", lambda _p: False)
    monkeypatch.setattr(main, "wait_for_port_free", lambda _port: True)
    webview_module = MagicMock()

    main.start_webview(webview_module, dev_mode=False, icon_path=None)

    installed = webview_http.ThreadedAdapter
    assert installed is not original
    assert issubclass(installed, original)
    webview_module.start.assert_called_once()
    # Installing twice keeps the same adapter.
    assert page_server.install_page_server_adapter(webview_http) is True
    assert webview_http.ThreadedAdapter is installed

    made: list[dict[str, object]] = []

    server = MagicMock()

    def fake_make_server(host, port, app, **kwargs):
        made.append({"host": host, "port": port, **kwargs})
        return server

    monkeypatch.setattr(page_server, "make_server", fake_make_server)
    adapter = installed(host="127.0.0.1", port=4321)
    adapter.quiet = True
    adapter.run(lambda _environ, _start: [])

    assert made[0]["server_class"] is page_server.PageServer
    assert made[0]["handler_class"] is page_server.QuietPageRequestHandler
    assert page_server.PageServer.daemon_threads is True
    assert page_server.PageServer.block_on_close is False
    assert page_server.PageServer.allow_reuse_address is (sys.platform != "win32")
    assert page_server.PageRequestHandler.timeout == page_server.REQUEST_TIMEOUT
    # Nothing stops this server, so it must not wake wLib to look.
    server.serve_forever.assert_called_once_with(poll_interval=3600.0)


def test_missing_page_server_patch_point_logs_and_continues(capsys):
    from types import ModuleType

    from core import page_server

    assert page_server.install_page_server_adapter(None) is False
    assert page_server.install_page_server_adapter(ModuleType("webview.http")) is False
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 2
    assert all("ThreadedAdapter" in line for line in lines)


def test_pywebview_still_reads_its_threaded_adapter_slot(monkeypatch, tmp_path):
    """Fails when a pywebview update moves the slot wLib patches."""
    import webview.http as webview_http

    assert isinstance(getattr(webview_http, "ThreadedAdapter", None), type)

    class Marker(webview_http.ThreadedAdapter):
        pass

    used = threading.Event()
    servers: list[object] = []

    def fake_run(**kwargs):
        servers.append(kwargs.get("server"))
        used.set()

    monkeypatch.setattr(webview_http, "ThreadedAdapter", Marker)
    monkeypatch.setattr(webview_http.bottle, "run", fake_run)
    page = tmp_path / "index.html"
    page.write_text("<html></html>")

    _ = webview_http.BottleServer.start_server([str(page)], _free_port())

    assert used.wait(5)
    assert servers == [Marker]


_IDLE_CONNECTION_SCRIPT = """
import socket, sys, threading, time
import webview.http as http
from core.page_server import install_page_server_adapter

if sys.argv[2] == "patched":
    assert install_page_server_adapter(http)
port = int(sys.argv[1])
adapter = http.ThreadedAdapter(host="127.0.0.1", port=port)
adapter.quiet = True
threading.Thread(
    target=adapter.run, args=(lambda environ, start: [],), daemon=True
).start()
deadline = time.monotonic() + 10
while True:
    try:
        idle = socket.create_connection(("127.0.0.1", port), timeout=1)
        break
    except OSError:
        if time.monotonic() > deadline:
            raise
        time.sleep(0.05)
# main thread + server thread + the request thread reading the idle connection
while threading.active_count() < 3:
    if time.monotonic() > deadline:
        raise SystemExit("no request thread")
    time.sleep(0.05)
print("ready", flush=True)
"""


@pytest.mark.parametrize("variant", ["patched", "unpatched"])
def test_idle_page_server_connection_does_not_keep_the_process_alive(variant):
    import subprocess
    import time

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = {**os.environ, "PYTHONPATH": root}
    process = subprocess.Popen(
        [sys.executable, "-c", _IDLE_CONNECTION_SCRIPT, str(_free_port()), variant],
        cwd=root,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.stdout is not None
        assert process.stdout.readline().strip() == "ready"
        started = time.monotonic()
        if variant == "patched":
            assert process.wait(timeout=5) == 0
            assert time.monotonic() - started < 5
        else:
            # pywebview's own adapter: the idle connection holds the exit.
            with pytest.raises(subprocess.TimeoutExpired):
                process.wait(timeout=1.5)
    finally:
        if process.poll() is None:
            process.kill()
        _ = process.communicate(timeout=10)


def test_wait_for_port_free_sees_a_listener_that_allows_address_reuse():
    import socket as socket_module

    # wsgiref, and so old wLib page servers, listen with SO_REUSEADDR.
    holder = socket_module.socket()
    holder.setsockopt(socket_module.SOL_SOCKET, socket_module.SO_REUSEADDR, 1)
    holder.bind(("127.0.0.1", 0))
    holder.listen()
    try:
        assert main.wait_for_port_free(holder.getsockname()[1], timeout=0.3) is False
    finally:
        holder.close()


def test_start_webview_refuses_a_busy_page_server_port(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "adopt_legacy_webview_storage", lambda _p: False)
    monkeypatch.setattr(main, "wait_for_port_free", lambda _port: False)
    webview_module = MagicMock()

    with pytest.raises(main.PageServerPortBusyError, match="42001"):
        main.start_webview(webview_module, dev_mode=False, icon_path=None)

    webview_module.start.assert_not_called()


def test_main_shows_an_error_when_the_page_server_port_stays_busy(
    monkeypatch, tmp_path
):
    shown: list[str] = []
    extension_server = MagicMock()
    library_sync = MagicMock()
    monkeypatch.setattr(main, "APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "configure_ssl_certificates", lambda: None)
    monkeypatch.setattr(main, "setup_app_log", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(main, "configure_qt_runtime_environment", lambda: {})
    monkeypatch.setattr(main, "ensure_packaged_webview_cache_fresh", lambda: None)
    monkeypatch.setattr(main, "log_renderer_diagnostics", lambda *_a, **_k: None)
    monkeypatch.setattr(
        main, "collect_renderer_environment_snapshot", lambda dev_mode: {}
    )
    monkeypatch.setattr(main, "collect_pywebview_module_snapshot", lambda _m: {})
    monkeypatch.setattr(main, "bind_extension_server", lambda: extension_server)
    fake_webview = MagicMock()
    fake_webview.create_window.return_value = MagicMock()
    monkeypatch.setattr(main, "load_webview_module", lambda: fake_webview)
    monkeypatch.setattr(main, "cleanup_legacy_browser_data_async", lambda: None)
    monkeypatch.setattr(main, "adopt_legacy_webview_storage", lambda _p: False)
    monkeypatch.setattr(main, "wait_for_port_free", lambda _port: False)
    monkeypatch.setattr(main, "show_fatal_startup_error", shown.append)
    monkeypatch.setattr(main, "DEV_MODE", False)
    monkeypatch.setattr(main.sys, "argv", ["main.py"])

    class FakeApi(_StartApi):
        steam_sync = None
        _start_steam_sync = MagicMock()
        install_close_control = MagicMock()
        stop_close_control = MagicMock()
        cover_cache = MagicMock()
        controller_watcher = MagicMock()
        cover_cards = MagicMock()
        launcher = MagicMock()
        prepare_app_update_on_start = MagicMock()
        finish_data_folder_move_on_start = MagicMock()
        finish_app_update_on_exit = MagicMock()

        def __init__(self, *, hidden_start: bool = False):
            super().__init__(hidden_start=hidden_start)
            self.library_sync = library_sync

        def sync_extension_files(self):
            return {"success": True}

        def set_startup_extension_sync_status(self, _s):
            return None

        def set_window(self, _w):
            return None

    monkeypatch.setattr(main, "Api", FakeApi)

    class FakeThread:
        def __init__(self, *, target, daemon):
            self.target = target

        def start(self):
            return None

    monkeypatch.setattr(main.threading, "Thread", FakeThread)

    with pytest.raises(SystemExit) as exit_info:
        main.main()

    assert exit_info.value.code == 1
    fake_webview.start.assert_not_called()
    assert len(shown) == 1 and "42001" in shown[0]
    # The normal shutdown work still ran.
    extension_server.shutdown.assert_called_once()
    library_sync.finish.assert_called_once_with(timeout=10)


@pytest.mark.parametrize(
    ("flags", "sandbox_env", "expected"),
    [
        ("--no-sandbox --no-sandbox", None, "--no-sandbox --no-sandbox --no-zygote"),
        ("", "1", "--no-zygote"),
        ("--no-sandbox --no-zygote", None, "--no-sandbox --no-zygote"),
        # The sandbox is on: Chromium would refuse --no-zygote.
        ("--disable-gpu", None, "--disable-gpu"),
        ("", "0", ""),
    ],
)
def test_add_no_zygote_flag_only_when_sandbox_is_off(
    monkeypatch, flags, sandbox_env, expected
):
    monkeypatch.setattr(main, "is_linux", lambda: True)
    environ = {"QTWEBENGINE_CHROMIUM_FLAGS": flags}
    if sandbox_env is not None:
        environ["QTWEBENGINE_DISABLE_SANDBOX"] = sandbox_env

    added = main.add_no_zygote_flag(environ)

    assert added == (expected != flags)
    assert environ["QTWEBENGINE_CHROMIUM_FLAGS"] == expected


def test_add_no_zygote_flag_skips_windows(monkeypatch):
    monkeypatch.setattr(main, "is_linux", lambda: False)
    environ = {"QTWEBENGINE_CHROMIUM_FLAGS": "--no-sandbox"}

    assert main.add_no_zygote_flag(environ) is False
    assert environ["QTWEBENGINE_CHROMIUM_FLAGS"] == "--no-sandbox"


def test_limit_malloc_arenas_keeps_user_value(monkeypatch):
    monkeypatch.setattr(main, "is_linux", lambda: True)
    monkeypatch.setenv("MALLOC_ARENA_MAX", "4")

    assert main.limit_malloc_arenas() is False


def test_limit_malloc_arenas_skips_windows(monkeypatch):
    monkeypatch.setattr(main, "is_linux", lambda: False)
    monkeypatch.delenv("MALLOC_ARENA_MAX", raising=False)

    assert main.limit_malloc_arenas() is False


@pytest.mark.skipif(sys.platform != "linux", reason="glibc mallopt is Linux only")
def test_limit_malloc_arenas_sets_cap_without_env(monkeypatch):
    monkeypatch.delenv("MALLOC_ARENA_MAX", raising=False)

    assert main.limit_malloc_arenas() is True
    # A cap, not an environment variable: games and tools must not inherit it.
    assert "MALLOC_ARENA_MAX" not in os.environ


def test_start_webview_adds_no_zygote_before_qt_starts(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "is_linux", lambda: True)
    # The Qt backend import added --no-sandbox, as pywebview does on Arch.
    monkeypatch.setenv("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox")
    monkeypatch.setattr("core.smooth_scrolling.smooth_scrolling_wanted", lambda: True)
    flags_at_start: list[str] = []
    webview_module = MagicMock()
    webview_module.start.side_effect = lambda **_kwargs: flags_at_start.append(
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"]
    )

    main.start_webview(webview_module, dev_mode=True, icon_path=None)

    assert flags_at_start == [
        f"--no-sandbox --no-zygote --js-flags={main.RENDERER_JS_FLAGS} --enable-smooth-scrolling"
    ]


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        ("", f"--js-flags={main.RENDERER_JS_FLAGS}"),
        ("--no-sandbox", f"--no-sandbox --js-flags={main.RENDERER_JS_FLAGS}"),
        # The user's own V8 flags win.
        ("--js-flags=--max-old-space-size=512", "--js-flags=--max-old-space-size=512"),
    ],
)
def test_add_renderer_heap_flag(flags, expected):
    environ = {"QTWEBENGINE_CHROMIUM_FLAGS": flags}

    added = main.add_renderer_heap_flag(environ)

    assert added == (expected != flags)
    assert environ["QTWEBENGINE_CHROMIUM_FLAGS"] == expected


# --- GPU crash guard and rendering decision (renderer-gpu-fallback) ---


def _guard_webview(monkeypatch, tmp_path):
    from core import render_mode

    monkeypatch.setattr(main, "APP_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "adopt_legacy_webview_storage", lambda _p: False)
    monkeypatch.setattr(main, "wait_for_port_free", lambda _port: True)
    monkeypatch.setattr(main, "install_qt_message_handler", lambda _path: lambda: None)
    return render_mode.guard_path(str(tmp_path))


def test_startup_error_before_the_window_leaves_no_guard(monkeypatch, tmp_path):
    guard = _guard_webview(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "wait_for_port_free", lambda _port: False)
    webview_module = MagicMock()

    with pytest.raises(main.PageServerPortBusyError):
        main.start_webview(
            webview_module, dev_mode=False, icon_path=None, arm_gpu_guard=True
        )

    webview_module.start.assert_not_called()
    assert not os.path.exists(guard)


def test_normal_close_removes_the_guard(monkeypatch, tmp_path):
    from core import render_mode

    guard = _guard_webview(monkeypatch, tmp_path)
    seen: dict[str, object] = {}
    webview_module = MagicMock()
    webview_module.start.side_effect = lambda **_kw: seen.setdefault(
        "record", render_mode.read_guard(guard)
    )

    main.start_webview(
        webview_module, dev_mode=False, icon_path=None, arm_gpu_guard=True
    )

    record = seen["record"]
    assert isinstance(record, render_mode.GuardRecord)
    assert record.pid == os.getpid()
    assert record.messages == []
    assert not os.path.exists(guard)


def test_software_mode_does_not_arm_the_guard(monkeypatch, tmp_path):
    guard = _guard_webview(monkeypatch, tmp_path)
    webview_module = MagicMock()
    webview_module.start.side_effect = lambda **_kw: (
        pytest.fail("guard armed") if os.path.exists(guard) else None
    )

    main.start_webview(webview_module, dev_mode=True, icon_path=None)

    webview_module.start.assert_called_once()
    assert not os.path.exists(guard)


def test_a_recorded_gpu_message_keeps_the_guard(monkeypatch, tmp_path):
    from core import render_mode

    guard = _guard_webview(monkeypatch, tmp_path)
    webview_module = MagicMock()
    webview_module.start.side_effect = lambda **_kw: render_mode.record_guard_message(
        guard, "Failed to create OpenGL context"
    )

    main.start_webview(
        webview_module, dev_mode=False, icon_path=None, arm_gpu_guard=True
    )

    record = render_mode.read_guard(guard)
    assert record is not None
    assert record.messages == ["Failed to create OpenGL context"]


def test_a_crash_in_the_window_keeps_the_guard(monkeypatch, tmp_path):
    guard = _guard_webview(monkeypatch, tmp_path)
    restored: list[bool] = []
    monkeypatch.setattr(
        main, "install_qt_message_handler", lambda _p: lambda: restored.append(True)
    )
    webview_module = MagicMock()
    webview_module.start.side_effect = RuntimeError("renderer died")

    with pytest.raises(RuntimeError):
        main.start_webview(
            webview_module, dev_mode=False, icon_path=None, arm_gpu_guard=True
        )

    assert os.path.exists(guard)
    assert restored == [True]


def test_a_found_guard_switches_to_software_and_is_removed(tmp_path):
    from core import render_mode
    from core.database import get_setting, init_db, update_setting
    from core.host_platform import WLIB_OWNED_ENV

    init_db()
    update_setting(render_mode.GRAPHICS_RENDERING_SETTING, "auto")
    guard = render_mode.guard_path(str(tmp_path))
    render_mode.arm_guard(guard, pid=99)
    _ = render_mode.record_guard_message(guard, "Failed to create GBM buffer")
    environ: dict[str, str] = {}

    decision = main.prepare_render_mode(str(tmp_path), environ)

    assert not os.path.exists(guard)
    assert decision.mode == "software"
    assert decision.reason == "fallback"
    assert decision.detail == "Failed to create GBM buffer"
    assert get_setting(render_mode.GRAPHICS_RENDERING_SETTING) == "software"
    stored = json.loads(get_setting(render_mode.GRAPHICS_FALLBACK_SETTING) or "{}")
    assert stored["reason"] == "qt-message"
    assert stored["message"] == "Failed to create GBM buffer"
    assert stored["at"] == decision.fallback_at
    assert environ["QT_QUICK_BACKEND"] == "software"
    assert environ[WLIB_OWNED_ENV] == "QT_QUICK_BACKEND"
    # The next start stays on software without a guard.
    again: dict[str, str] = {}
    assert main.prepare_render_mode(str(tmp_path), again).reason == "fallback"
    assert again["QT_QUICK_BACKEND"] == "software"


def test_an_old_launcher_guard_counts_as_a_crash(tmp_path):
    from core import render_mode
    from core.database import get_setting, init_db, update_setting

    init_db()
    update_setting(render_mode.GRAPHICS_RENDERING_SETTING, "auto")
    guard = tmp_path / ".gpu_crash_guard"
    guard.write_text("4242\n", encoding="utf-8")

    decision = main.prepare_render_mode(str(tmp_path), {})

    assert decision.software and decision.reason == "fallback"
    assert not guard.exists()
    stored = json.loads(get_setting(render_mode.GRAPHICS_FALLBACK_SETTING) or "{}")
    assert stored["reason"] == "crash"


def test_no_guard_and_automatic_uses_the_gpu(tmp_path):
    from core import render_mode
    from core.database import init_db, update_setting
    from core.host_platform import WLIB_OWNED_ENV

    init_db()
    update_setting(render_mode.GRAPHICS_RENDERING_SETTING, "auto")
    environ = {"QT_QUICK_BACKEND": "software", WLIB_OWNED_ENV: "QT_QUICK_BACKEND"}

    decision = main.prepare_render_mode(str(tmp_path), environ)

    assert decision == render_mode.RenderDecision("gpu", "automatic")
    assert "QT_QUICK_BACKEND" not in environ
    assert main.render_decision_details(decision)["render_mode"] == "gpu"


def test_a_guard_stays_when_the_database_cannot_be_written(monkeypatch, tmp_path):
    import sqlite3

    from core import database, render_mode

    guard = render_mode.guard_path(str(tmp_path))
    render_mode.arm_guard(guard)

    def fail(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(database, "update_settings", fail)
    monkeypatch.setattr(database, "get_setting", fail)

    decision = main.prepare_render_mode(str(tmp_path), {})

    assert decision.software
    assert os.path.exists(guard)


def test_a_stable_guard_after_a_power_cut_keeps_the_gpu(tmp_path):
    from core import render_mode
    from core.database import get_setting, init_db, update_setting

    init_db()
    update_setting(render_mode.GRAPHICS_RENDERING_SETTING, "auto")
    guard = render_mode.guard_path(str(tmp_path))
    render_mode.arm_guard(guard, pid=77)
    assert render_mode.mark_guard_stable(guard, pid=77)

    decision = main.prepare_render_mode(str(tmp_path), {})

    assert decision == render_mode.RenderDecision("gpu", "automatic")
    assert not os.path.exists(guard)
    assert get_setting(render_mode.GRAPHICS_RENDERING_SETTING) == "auto"
    assert not get_setting(render_mode.GRAPHICS_FALLBACK_SETTING)


def test_a_stable_guard_with_a_gpu_message_still_falls_back(tmp_path):
    from core import render_mode
    from core.database import init_db, update_setting

    init_db()
    update_setting(render_mode.GRAPHICS_RENDERING_SETTING, "auto")
    guard = render_mode.guard_path(str(tmp_path))
    render_mode.arm_guard(guard, pid=77)
    assert render_mode.mark_guard_stable(guard, pid=77)
    assert render_mode.record_guard_message(guard, "Failed to create QRhi")

    decision = main.prepare_render_mode(str(tmp_path), {})

    assert decision.software and decision.reason == "fallback"
    assert decision.detail == "Failed to create QRhi"


class _LoadedHook:
    def __init__(self) -> None:
        self.handlers: list[Callable[[], None]] = []

    def __iadd__(self, handler: Callable[[], None]) -> "_LoadedHook":
        self.handlers.append(handler)
        return self


def test_watch_gpu_guard_stable_marks_the_guard_after_load(monkeypatch, tmp_path):
    import threading
    import types

    from core import render_mode

    guard = render_mode.guard_path(str(tmp_path))
    render_mode.arm_guard(guard)
    hook = _LoadedHook()
    window = types.SimpleNamespace(events=types.SimpleNamespace(loaded=hook))
    marked = threading.Event()
    original = render_mode.mark_guard_stable

    def mark(path: str, pid: int | None = None) -> bool:
        result = original(path, pid)
        marked.set()
        return result

    monkeypatch.setattr(render_mode, "mark_guard_stable", mark)
    assert main.watch_gpu_guard_stable(window, guard, delay=0.01)
    assert len(hook.handlers) == 1
    hook.handlers[0]()
    hook.handlers[0]()  # a second load starts no second timer
    assert marked.wait(5)

    record = render_mode.read_guard(guard)
    assert record is not None and record.stable is True


def test_watch_gpu_guard_stable_needs_a_loaded_event(tmp_path):
    import types

    assert (
        main.watch_gpu_guard_stable(types.SimpleNamespace(), str(tmp_path / "g"))
        is False
    )


class _ClosableWindow:
    """PyWebView's rule: a closing handler that returns False stops a close."""

    def __init__(self):
        self.events = MagicMock()
        self.events.before_show = _FakeEvent()
        self.events.closing = _FakeEvent()
        self.native = None
        self.closed = False

    def close(self):
        self.closed = self.closed or False not in self.events.closing.fire()

    destroy = close


@pytest.fixture
def close_control(monkeypatch):
    """An Api with a window, a tray and one running download."""
    from core.api import Api
    from core.running_work import WorkItem

    monkeypatch.setattr(
        "core.background.running_work", lambda _api: [WorkItem("download", 1)]
    )
    monkeypatch.setattr("core.tray.TrayIcon.available", lambda _tray: True)

    def make(choice, gaming_mode=False):
        api = Api()
        assert api.save_settings({"close_behavior": choice})["success"]
        window = _ClosableWindow()
        hidden = []
        monkeypatch.setattr(
            "core.background.main_window.run_on_gui", lambda call, **_k: call()
        )
        monkeypatch.setattr(
            "core.tray.main_window.run_on_gui", lambda call, **_k: call()
        )
        api.install_close_control(
            window,
            destroy=window.destroy,
            hide=lambda: hidden.append(True),
            icon_path="",
            gaming_mode=lambda: gaming_mode,
        )
        made.append(api)
        return api, window, hidden

    made = []
    yield make
    for api in made:
        # Ends the threads of the controller and the tray.
        api._background.request_quit()
        api.stop_close_control()


def test_close_to_the_tray_hides_the_window(close_control):
    api, window, hidden = close_control("tray")
    window.close()
    assert not window.closed and hidden == [True]
    # A page that is frozen cannot report that it lost the focus.
    assert api._window_focused is False


@pytest.mark.parametrize(
    "leave",
    [
        # The tray's Quit and the shutdown signals.
        lambda api: api._background.close.request_quit(),
        # The restart after an app update or a data folder change.
        lambda api: api._app_update_close_window(),
    ],
)
@pytest.mark.parametrize("hidden_first", [False, True])
def test_these_exits_always_quit(close_control, leave, hidden_first):
    api, window, hidden = close_control("tray")
    if hidden_first:
        window.close()
        assert not window.closed
    hidden.clear()
    leave(api)
    assert window.closed and hidden == []


def test_the_end_of_the_session_always_quits(close_control):
    api, window, hidden = close_control("tray")
    api._background.close.session_ends()
    window.close()
    assert window.closed and hidden == []


def test_closing_in_gaming_mode_always_quits(close_control):
    _api, window, hidden = close_control("tray", gaming_mode=True)
    window.close()
    assert window.closed and hidden == []


def test_the_choice_applies_from_the_next_close(close_control):
    api, window, _hidden = close_control("tray")
    assert api.save_settings({"close_behavior": "quit"})["success"]
    window.close()
    assert window.closed


def test_the_answer_to_the_question(close_control, posted_events):
    api, window, hidden = close_control("ask")
    api.set_window(window)
    assert api.close_request_shown() == {"success": False}
    assert not api.answer_close_request("keep")["success"]
    window.close()
    assert not window.closed and hidden == []
    assert api.close_request_shown() == {"success": True}
    assert not api.answer_close_request("later")["success"]
    assert api.answer_close_request("cancel", True) == {"success": True}
    assert api.get_settings()["close_behavior"] == "ask"

    window.close()
    assert api.answer_close_request("keep", True) == {"success": True}
    assert hidden == [True] and not window.closed
    assert api.get_settings()["close_behavior"] == "finish"
    requests = [event for event in posted_events if event[0] == "wlib-close-request"]
    assert requests[0][1]["work"][0]["kind"] == "download"


def test_quit_now_can_be_remembered(close_control):
    api, window, _hidden = close_control("ask")
    window.close()
    assert api.answer_close_request("quit", True) == {"success": True}
    assert window.closed
    assert api.get_settings()["close_behavior"] == "quit"


def test_only_the_close_control_ends_the_main_window():
    """Any other caller could end up in the tray instead of quitting: use
    `request_quit()` (core/app_close.py)."""
    import ast
    from pathlib import Path

    root = Path(main.__file__).parent
    found = []
    for path in [root / "main.py", *sorted((root / "core").rglob("*.py"))]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            named = isinstance(node, ast.Attribute) and node.attr == "destroy"
            by_name = isinstance(node, ast.Constant) and node.value == "destroy"
            if named or by_name:
                found.append(path.relative_to(root).as_posix())
    # main.py hands the window's destroy() to the close control, which calls it
    # in request_quit() only.
    assert found == ["main.py", "core/app_close.py"]


def test_a_hidden_window_keeps_its_state(monkeypatch):
    from core import steam_env, window_state

    monkeypatch.setattr(steam_env, "gaming_mode", lambda: False)
    watched = []
    monkeypatch.setattr(
        main, "_watch_resizes", lambda _widget, callback: watched.append(callback)
    )
    native = _FakeNative(geometry=b"max-bytes")
    window = _FakeStateWindow(native)
    hidden = main.track_window_state(window)
    window.events.before_show.fire()
    native.size = (1500, 900)
    watched[0](False)
    native.state = "maximized"
    native.size = (1920, 1010)
    watched[0](True)

    hidden.hide()
    assert native.calls[-1] == "hide"
    saved = window_state.SavedWindowState(b"max-bytes", (1500, 900))
    assert window_state.load() == saved

    # A hidden widget reports a wrong size; a quit now keeps the saved state.
    native.size = (640, 480)
    native.geometry = b"wrong"
    native.state = "normal"
    watched[0](False)
    window.events.closing.fire()
    assert window_state.load() == saved

    native.state = "maximized"
    native.calls.clear()
    hidden.prepare()
    assert ("restoreGeometry", b"max-bytes") in native.calls
    assert ("resize", 1500, 900) in native.calls

    # Windows: Qt still knows the normal size, so nothing may touch it.
    monkeypatch.setattr(main, "qt_platform_name", lambda: "windows")
    monkeypatch.setattr(main, "_on_a_screen", lambda _widget: True)
    native.normal = (1500, 900)
    hidden.hide()
    native.calls.clear()
    hidden.prepare()
    assert native.calls == []

    # But a window without a screen moves to another one.
    monkeypatch.setattr(main, "_on_a_screen", lambda _widget: False)
    hidden.hide()
    native.calls.clear()
    hidden.prepare()
    assert native.calls == [("restoreGeometry", b"wrong")]


def test_redirected_output_takes_letters_outside_the_code_page(tmp_path):
    # Windows writes redirected output in the system code page.
    import subprocess

    env = {
        **os.environ,
        "PYTHONUTF8": "0",
        "PYTHONIOENCODING": "cp1252",
        "WLIB_DATA_DIR": str(tmp_path / "data"),
    }
    result = subprocess.run(
        [sys.executable, "-c", "import main; print('folder \u591c')"],
        cwd=os.path.dirname(os.path.abspath(main.__file__)),
        env=env,
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert b"folder \\u591c" in result.stdout

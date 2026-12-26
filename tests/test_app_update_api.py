# SPDX-License-Identifier: GPL-3.0-or-later
"""The app update bridge (core/api_mixins/app_update.py) against a local release server."""

import hashlib
import http.server
import json
import os
import sys
import threading
import time

import pytest

from core import app_update as au
from core.api import Api
from core.api_mixins import app_update as mixin
from core.api_mixins import settings as settings_mixin

TAG = "v1.2.0"
NAMES = {
    "appimage": "wLib-v1.2.0-x86_64.AppImage",
    "windows-portable": "wLib-1.2.0-windows-x64-portable.zip",
    "windows-msi": "wLib-1.2.0-windows-x64.msi",
    "deb": "wLib-v1.2.0-linux-x86_64.deb",
    "rpm": "wLib-v1.2.0-linux-x86_64.rpm",
}
PAYLOAD = os.urandom(300_000)


class ReleaseServer:
    """Serves the releases API, the assets and SHA256SUMS.txt on 127.0.0.1."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {name: PAYLOAD for name in NAMES.values()}
        self.with_sums = True
        self.bad_hash: set[str] = set()
        self.mode = "normal"  # "slow" or "drop"
        self.release_gate = threading.Event()
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                owner.handle(self)

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url(self, name: str) -> str:
        return f"{self.base}/kirin-3/wLib/releases/download/{TAG}/{name}"

    def sums(self) -> bytes:
        lines = []
        for name, data in self.files.items():
            digest = hashlib.sha256(data).hexdigest()
            if name in self.bad_hash:
                digest = "0" * 64
            lines.append(f"{digest}  {name}")
        return ("\n".join(lines) + "\n").encode()

    def release(self) -> list[dict[str, object]]:
        assets = [
            {"name": n, "browser_download_url": self.url(n), "size": len(d)}
            for n, d in self.files.items()
        ]
        if self.with_sums:
            assets.append(
                {
                    "name": "SHA256SUMS.txt",
                    "browser_download_url": self.url("SHA256SUMS.txt"),
                    "size": len(self.sums()),
                }
            )
        return [
            {
                "tag_name": TAG,
                "draft": False,
                "prerelease": False,
                "html_url": f"https://github.com/kirin-3/wLib/releases/tag/{TAG}",
                "body": "",
                "published_at": "2026-12-01T00:00:00Z",
                "assets": assets,
            }
        ]

    def handle(self, req: http.server.BaseHTTPRequestHandler) -> None:
        path = req.path.split("?")[0]
        if path == "/repos/kirin-3/wLib/releases":
            body = json.dumps(self.release()).encode()
        elif path.endswith("/SHA256SUMS.txt"):
            body = self.sums()
        else:
            name = path.rsplit("/", 1)[-1]
            if name not in self.files:
                req.send_response(404)
                req.end_headers()
                return
            body = self.files[name]
            req.send_response(200)
            req.send_header("Content-Length", str(len(body)))
            req.end_headers()
            if self.mode == "drop":
                req.wfile.write(body[: len(body) // 2])
                req.wfile.flush()
                req.close_connection = True
                return
            if self.mode == "slow":
                req.wfile.write(body[:65536])
                req.wfile.flush()
                self.release_gate.wait(10)
            try:
                req.wfile.write(body[65536:] if self.mode == "slow" else body)
            except OSError:
                pass
            return
        req.send_response(200)
        req.send_header("Content-Length", str(len(body)))
        req.end_headers()
        req.wfile.write(body)

    def close(self) -> None:
        self.release_gate.set()
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def server(monkeypatch):
    srv = ReleaseServer()
    monkeypatch.setenv(au.TEST_SERVER_ENV, srv.base)
    yield srv
    srv.close()


@pytest.fixture
def paths(tmp_path):
    exe_dir = tmp_path / "install" / "wLib"
    exe_dir.mkdir(parents=True)
    (exe_dir / "wLib.exe").write_text("old")
    appimage = tmp_path / "apps" / "wLib.AppImage"
    appimage.parent.mkdir()
    appimage.write_bytes(b"old appimage")
    return au.UpdatePaths(
        exe_dir=str(exe_dir),
        appimage=str(appimage),
        staging_dir=str(tmp_path / "cache" / "app-update"),
        pending=str(tmp_path / "data" / au.PENDING_FILE_NAME),
        result=str(tmp_path / "data" / au.RESULT_FILE_NAME),
    )


@pytest.fixture
def make_api(monkeypatch, paths, tmp_path):
    monkeypatch.setattr(settings_mixin, "APP_VERSION", "1.0.0")
    monkeypatch.setattr(mixin, "APP_VERSION", "1.0.0")
    downloads = tmp_path / "Downloads"
    monkeypatch.setattr(au, "downloads_dir", lambda *a, **k: str(downloads))
    monkeypatch.setattr(au, "default_paths", lambda: paths)
    monkeypatch.setattr(
        au, "read_os_release", lambda *a, **k: {"ID": "ubuntu", "ID_LIKE": "debian"}
    )
    monkeypatch.setattr(mixin, "host_which", lambda name: "/usr/bin/" + name)
    spawned: list[list[str]] = []
    created: list[Api] = []

    def make(kind: str) -> tuple[Api, list[list[str]]]:
        monkeypatch.setattr(au, "detect_install_kind", lambda **_k: kind)
        api = Api()
        api._app_update_kind = lambda: kind  # type: ignore[method-assign]
        api._app_update_spawn = lambda cmd: spawned.append(cmd) or 4321  # type: ignore[method-assign]
        api.get_running_games = lambda: []  # type: ignore[method-assign]
        created.append(api)
        return api, spawned

    yield make
    for api in created:
        api._app_update_cancel.set()
        api._app_update_watch_stop.set()
        thread = api._app_update_thread
        if thread is not None:
            thread.join(10)


def wait_state(api: Api, states: set[str], timeout: float = 15) -> dict[str, object]:
    deadline = time.monotonic() + timeout
    status = api.get_app_update_status()
    while status["state"] not in states:
        if time.monotonic() > deadline:
            raise AssertionError(f"state stayed {status}")
        time.sleep(0.02)
        status = api.get_app_update_status()
    return status


# ── 4.1 release check fields ────────────────────────────────────────────────


@pytest.mark.parametrize("kind", list(NAMES))
def test_release_check_fields_per_kind(server, make_api, kind):
    api, _ = make_api(kind)
    result = api.check_app_updates()
    assert result["success"] is True
    assert result["update_method"] == kind
    assert result["update_asset"] == {
        "name": NAMES[kind],
        "url": server.url(NAMES[kind]),
        "size": len(PAYLOAD),
    }
    assert result["install_kind"] == kind


def test_release_check_without_sums_gives_release_page(server, make_api):
    server.with_sums = False
    api, _ = make_api("appimage")
    result = api.check_app_updates()
    assert result["update_method"] == "release-page"
    assert result["update_asset"] is None
    assert "checksum" in str(result["update_blocked_reason"])


def test_release_check_other_kind(server, make_api, monkeypatch):
    monkeypatch.setattr(au, "other_install_hint", lambda: "Update it with Nix.")
    api, _ = make_api("other")
    result = api.check_app_updates()
    assert result["update_method"] == "release-page"
    assert result["update_blocked_reason"] == "Update it with Nix."


# ── 4.2 download, verify, stage ─────────────────────────────────────────────


@pytest.mark.skipif(sys.platform == "win32", reason="AppImage is Linux only")
def test_appimage_update_progress_and_replace(server, make_api, paths):
    api, _ = make_api("appimage")
    seen: list[tuple[int, int]] = []
    original = api._app_update_set

    def record(**fields):
        if "bytes_done" in fields:
            seen.append((fields["bytes_done"], fields["bytes_total"]))
        original(**fields)

    api._app_update_set = record  # type: ignore[method-assign]
    assert api.start_app_update() == {"success": True}
    status = wait_state(api, {"ready", "failed"})
    assert status["state"] == "ready", status
    assert status["version"] == "1.2.0"
    with open(paths.appimage, "rb") as f:
        assert f.read() == PAYLOAD
    assert os.access(paths.appimage, os.X_OK)
    assert seen[0] == (0, len(PAYLOAD))
    assert seen[-1] == (len(PAYLOAD), len(PAYLOAD))
    assert [done for done, _ in seen] == sorted(done for done, _ in seen)
    leftovers = [
        n for n in os.listdir(os.path.dirname(paths.appimage)) if n.endswith(".part")
    ]
    assert leftovers == []


def test_cancel_removes_partial_file(server, make_api, paths):
    server.mode = "slow"
    api, _ = make_api("windows-msi")
    assert api.start_app_update()["success"] is True
    deadline = time.monotonic() + 10
    while api.get_app_update_status()["bytes_done"] == 0:
        assert time.monotonic() < deadline
        time.sleep(0.02)
    part = os.path.join(paths.staging_dir, NAMES["windows-msi"] + ".part")
    assert os.path.exists(part), (
        api.get_app_update_status(),
        os.listdir(paths.staging_dir),
    )
    assert api.cancel_app_update() == {"success": True}
    server.release_gate.set()
    status = wait_state(api, {"idle"})
    assert status["error"] == ""
    assert not os.path.exists(part)
    assert not os.path.exists(os.path.join(paths.staging_dir, NAMES["windows-msi"]))


def test_dropped_connection_fails_without_partial(server, make_api, paths):
    server.mode = "drop"
    api, _ = make_api("windows-msi")
    assert api.start_app_update()["success"] is True
    status = wait_state(api, {"failed"})
    assert status["error_code"] == "network"
    assert os.listdir(paths.staging_dir) == []


def test_hash_mismatch_deletes_file(server, make_api, paths):
    server.bad_hash.add(NAMES["windows-msi"])
    api, _ = make_api("windows-msi")
    assert api.start_app_update()["success"] is True
    status = wait_state(api, {"failed"})
    assert status["error_code"] == "checksum_mismatch"
    assert "damaged" in str(status["error"])
    assert os.listdir(paths.staging_dir) == []
    assert au.read_pending(paths.pending) is None


@pytest.mark.skipif(sys.platform == "win32", reason="AppImage is Linux only")
def test_appimage_hash_mismatch_leaves_old_file(server, make_api, paths):
    server.bad_hash.add(NAMES["appimage"])
    api, _ = make_api("appimage")
    assert api.start_app_update()["success"] is True
    wait_state(api, {"failed"})
    with open(paths.appimage, "rb") as f:
        assert f.read() == b"old appimage"
    assert [
        n for n in os.listdir(os.path.dirname(paths.appimage)) if n.startswith(".")
    ] == []


def test_msi_stages_pending_record(server, make_api, paths):
    api, _ = make_api("windows-msi")
    assert api.start_app_update()["success"] is True
    wait_state(api, {"ready"})
    pending = au.read_pending(paths.pending)
    assert pending is not None
    assert pending.kind == "windows-msi"
    assert pending.from_version == "1.0.0"
    assert pending.version == "1.2.0"
    assert pending.path == os.path.join(paths.staging_dir, NAMES["windows-msi"])
    assert not pending.launched and not pending.relaunch


def test_portable_extracts_inside_install(server, make_api, paths):
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("wLib.exe", "new")
        archive.writestr("_internal/lib.txt", "lib")
        archive.writestr("VERSION", "1.2.0\n")
    server.files[NAMES["windows-portable"]] = buffer.getvalue()
    api, _ = make_api("windows-portable")
    assert api.start_app_update()["success"] is True
    wait_state(api, {"ready"})
    staged = os.path.join(paths.exe_dir, ".wlib-app-update")
    with open(os.path.join(staged, "wLib.exe")) as f:
        assert f.read() == "new"
    pending = au.read_pending(paths.pending)
    assert pending is not None and pending.path == staged
    assert pending.install == paths.exe_dir
    assert os.listdir(paths.staging_dir) == []  # The ZIP is removed after extracting.


def test_not_writable_target_refuses_start(server, make_api, monkeypatch):
    api, _ = make_api("windows-msi")
    monkeypatch.setattr(
        au, "writable_folder_problem", lambda *_a: "wLib cannot write to X."
    )
    result = api.start_app_update()
    assert result == {
        "success": False,
        "error": "wLib cannot write to X.",
        "error_code": "not_updatable",
    }
    api._app_release = None
    check = api.check_app_updates()
    assert check["update_method"] == "release-page"
    assert check["update_blocked_reason"] == "wLib cannot write to X."


# ── 4.3 busy state and restart ──────────────────────────────────────────────


def set_ready(api: Api, kind: str) -> None:
    with api._app_update_lock:
        api._app_update_status.update(state="ready", kind=kind, version="1.2.0")


def test_busy_for_running_game(make_api):
    api, spawned = make_api("appimage")
    api.get_running_games = lambda: [7]  # type: ignore[method-assign]
    set_ready(api, "appimage")
    status = api.get_app_update_status()
    assert status["state"] == "waiting_idle"
    assert "game is running" in str(status["busy_reason"])
    assert status["busy_kind"] == "game"
    result = api.restart_app_for_update()
    assert result["error_code"] == "busy"
    assert spawned == []


def test_busy_for_game_file_job(make_api):
    api, _ = make_api("appimage")
    with api._status_lock:
        api._uninstalling.add(3)
    assert "game files" in api._app_update_busy_reason()
    with api._status_lock:
        api._uninstalling.discard(3)
    with api._tool_lock:
        api._tool_status[4] = {"running": True}
    assert "game files" in api._app_update_busy_reason()
    with api._tool_lock:
        api._tool_status.clear()
    with api._library_import_running():
        assert "import" in api._app_update_busy_reason()
    assert api._app_update_busy_reason() == ""


def test_force_does_not_override_a_game_file_job(make_api):
    api, spawned = make_api("appimage")
    with api._status_lock:
        api._uninstalling.add(3)
    set_ready(api, "appimage")
    result = api.restart_app_for_update(True)
    assert result["error_code"] == "busy"
    assert spawned == []
    assert api.get_app_update_status()["busy_kind"] == "files"


def test_not_busy_for_active_download(make_api, monkeypatch):
    api, _ = make_api("appimage")
    monkeypatch.setattr(
        api._download_queue, "status", lambda *a, **k: {"running": True}, raising=False
    )
    assert api._app_update_busy_reason() == ""


@pytest.mark.parametrize("kind", ["appimage", "deb", "rpm"])
def test_restart_spawns_new_process(make_api, paths, monkeypatch, kind):
    monkeypatch.setenv("WLIB_LAUNCHER", "")
    api, spawned = make_api(kind)
    closed: list[bool] = []
    api._app_update_close_window = lambda: closed.append(True)  # type: ignore[method-assign]
    set_ready(api, kind)
    assert api.restart_app_for_update() == {"success": True}
    expected = paths.appimage if kind == "appimage" else sys.executable
    assert spawned == [[expected, "--after-update", str(os.getpid())]]
    assert api.get_app_update_status()["state"] == "restarting"
    deadline = time.monotonic() + 5
    while not closed:
        assert time.monotonic() < deadline
        time.sleep(0.02)


def test_restart_forced_while_game_runs(make_api):
    api, spawned = make_api("appimage")
    api.get_running_games = lambda: [7]  # type: ignore[method-assign]
    api._app_update_close_window = lambda: None  # type: ignore[method-assign]
    set_ready(api, "appimage")
    assert api.restart_app_for_update(True) == {"success": True}
    assert len(spawned) == 1


@pytest.mark.parametrize("kind", ["windows-portable", "windows-msi"])
def test_restart_windows_records_relaunch_and_exit_runs_finish(make_api, paths, kind):
    api, spawned = make_api(kind)
    api._app_update_close_window = lambda: None  # type: ignore[method-assign]
    staged = (
        au.portable_staging_path(paths.exe_dir)
        if kind == "windows-portable"
        else paths.pending + ".msi"
    )
    os.makedirs(os.path.dirname(paths.pending), exist_ok=True)
    if kind == "windows-portable":
        os.makedirs(staged)
    else:
        with open(staged, "w") as f:
            f.write("msi")
    au.write_pending(
        paths.pending,
        au.PendingUpdate(
            kind, "1.2.0", "1.0.0", staged, install=paths.exe_dir, log_path="l"
        ),
    )
    set_ready(api, kind)
    assert api.restart_app_for_update() == {"success": True}
    assert spawned == []  # Windows finishes after exit.
    pending = au.read_pending(paths.pending)
    assert pending is not None and pending.relaunch
    api.finish_app_update_on_exit()
    assert spawned == [au.finish_command(pending, os.getpid())]
    assert "--relaunch" in spawned[0] or "WLIB_RELAUNCH=1" in spawned[0]
    assert au.read_pending(paths.pending).launched
    api.finish_app_update_on_exit()  # Runs once.
    assert len(spawned) == 1


def test_exit_without_restart_applies_without_relaunch(make_api, paths):
    api, spawned = make_api("windows-msi")
    msi = os.path.join(paths.staging_dir, "wLib.msi")
    os.makedirs(paths.staging_dir)
    with open(msi, "w") as f:
        f.write("msi")
    au.write_pending(
        paths.pending,
        au.PendingUpdate("windows-msi", "1.2.0", "1.0.0", msi, log_path="l"),
    )
    api.finish_app_update_on_exit()
    assert spawned and "WLIB_RELAUNCH=0" in spawned[0]


def test_start_reads_failure_and_cleans(make_api, paths):
    api, _ = make_api("windows-portable")
    os.makedirs(os.path.dirname(paths.result), exist_ok=True)
    au.write_json_atomic(paths.result, {"success": False, "error": "A file is in use"})
    os.makedirs(os.path.join(paths.exe_dir, ".wlib-app-old-5"))
    os.makedirs(au.portable_staging_path(paths.exe_dir))
    api.prepare_app_update_on_start()
    status = api.get_app_update_status()
    assert status["state"] == "idle"
    assert status["failure"] == {
        "error": "A file is in use",
        "log_path": "",
        "version": "",
    }
    assert not os.path.exists(paths.result)
    assert os.listdir(paths.exe_dir) == ["wLib.exe"]


def test_start_keeps_staged_update_not_launched(make_api, paths):
    api, _ = make_api("windows-msi")
    msi = os.path.join(paths.staging_dir, "wLib.msi")
    os.makedirs(paths.staging_dir)
    with open(msi, "w") as f:
        f.write("msi")
    with open(os.path.join(paths.staging_dir, "old.msi"), "w") as f:
        f.write("x")
    au.write_pending(
        paths.pending, au.PendingUpdate("windows-msi", "1.2.0", "1.0.0", msi)
    )
    api.prepare_app_update_on_start()
    assert os.path.exists(msi)
    assert not os.path.exists(os.path.join(paths.staging_dir, "old.msi"))
    assert api.get_app_update_status()["state"] == "ready"


# ── 4.4 deb and rpm ─────────────────────────────────────────────────────────

GIO_GNOME = (
    "Default application for “application/vnd.debian.binary-package”: "
    "org.gnome.FileRoller.desktop\n"
    "Registered applications:\n"
    "\torg.gnome.FileRoller.desktop\n"
    "\tgnome-software-local-file-packagekit.desktop\n"
)


@pytest.fixture
def desktop_dirs(tmp_path, monkeypatch):
    apps = tmp_path / "share" / "applications"
    apps.mkdir(parents=True)
    (apps / "gnome-software-local-file-packagekit.desktop").write_text(
        "[Desktop Entry]\n"
    )
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "home-share"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "share"))
    return apps


def fake_tool(calls, gio_output=GIO_GNOME, launch_code=0):
    def run(command, env):
        calls.append((list(command), env.get("LC_ALL")))
        if command[1] == "mime":
            return 0, gio_output
        return launch_code, ""

    return run


@pytest.mark.skipif(sys.platform == "win32", reason="deb/rpm updates are Linux-only")
def test_deb_opens_installer_and_version_watch_reaches_ready(
    server, make_api, paths, desktop_dirs, monkeypatch, tmp_path
):
    monkeypatch.setattr(mixin, "VERSION_WATCH_SECONDS", 0.05)
    api, _ = make_api("deb")
    calls: list[tuple[list[str], object]] = []
    api._app_update_run_tool = fake_tool(calls)  # type: ignore[method-assign]
    assert api.start_app_update()["success"] is True
    status = wait_state(api, {"waiting_installer", "manual_install", "failed"})
    assert status["state"] == "waiting_installer", status
    package = str(tmp_path / "Downloads" / NAMES["deb"])
    assert status["manual_path"] == package
    assert status["manual_command"] == f"sudo apt install {package}"
    assert status["installer_app"] == "gnome-software-local-file-packagekit.desktop"
    assert calls[0] == (
        ["/usr/bin/gio", "mime", "application/vnd.debian.binary-package"],
        "C",
    )
    assert calls[1][0] == [
        "/usr/bin/gio",
        "launch",
        str(desktop_dirs / "gnome-software-local-file-packagekit.desktop"),
        package,
    ]
    assert os.path.exists(package)
    # The installer app is still open: the version did not change.
    assert api.recheck_app_update_install() == {"success": True, "installed": False}
    with open(os.path.join(paths.exe_dir, "VERSION"), "w") as f:
        f.write("1.2.0\n")
    status = wait_state(api, {"ready"}, timeout=5)
    assert status["version"] == "1.2.0"
    assert not os.path.exists(package)


def test_deb_archive_manager_only_shows_manual_card(
    server, make_api, desktop_dirs, tmp_path
):
    api, _ = make_api("deb")
    calls: list[tuple[list[str], object]] = []
    only_archive = (
        "Default application for “application/vnd.debian.binary-package”: "
        "org.gnome.FileRoller.desktop\nRegistered applications:\n\torg.gnome.FileRoller.desktop\n"
    )
    api._app_update_run_tool = fake_tool(calls, only_archive)  # type: ignore[method-assign]
    assert api.start_app_update()["success"] is True
    status = wait_state(api, {"manual_install", "waiting_installer", "failed"})
    assert status["state"] == "manual_install"
    assert len(calls) == 1  # Never launched.
    assert status["manual_command"].startswith("sudo apt install ")
    # The recheck works from the manual card too.
    assert api.recheck_app_update_install()["success"] is True


@pytest.mark.skipif(sys.platform == "win32", reason="deb/rpm updates are Linux-only")
def test_rpm_on_opensuse_skips_installer_app(
    server, make_api, desktop_dirs, monkeypatch, tmp_path
):
    monkeypatch.setattr(
        au,
        "read_os_release",
        lambda *a, **k: {"ID": "opensuse-tumbleweed", "ID_LIKE": "opensuse suse"},
    )
    api, _ = make_api("rpm")
    calls: list[tuple[list[str], object]] = []
    api._app_update_run_tool = fake_tool(calls)  # type: ignore[method-assign]
    assert api.start_app_update()["success"] is True
    status = wait_state(api, {"manual_install", "waiting_installer", "failed"})
    assert status["state"] == "manual_install"
    assert calls == []
    package = str(tmp_path / "Downloads" / NAMES["rpm"])
    assert (
        status["manual_command"]
        == f"sudo zypper install --allow-unsigned-rpm {package}"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="deb/rpm updates are Linux-only")
def test_installer_launch_drops_bundle_qt_paths(
    server, make_api, desktop_dirs, monkeypatch, tmp_path
):
    # A system Qt installer (Discover) that gets the bundle's Qt plugin path
    # loads the bundled platform plugin and aborts on start.
    bundle = tmp_path / "bundle"
    bundle_plugins = str(bundle / "qt" / "plugins")
    user_plugins = str(tmp_path / "user-plugins")
    monkeypatch.setenv("APPDIR", str(bundle))
    monkeypatch.setenv(
        "QT_PLUGIN_PATH", os.pathsep.join([bundle_plugins, user_plugins])
    )
    monkeypatch.setenv("QML2_IMPORT_PATH", str(bundle / "qml"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "xcb")
    monkeypatch.setenv("WLIB_OWNED_ENV", "QT_QPA_PLATFORM")
    api, _ = make_api("deb")
    envs: list[dict[str, str]] = []

    def run(command, env):
        envs.append(dict(env))
        if command[1] == "mime":
            return 0, GIO_GNOME
        return 0, ""

    api._app_update_run_tool = run  # type: ignore[method-assign]
    assert api.start_app_update()["success"] is True
    status = wait_state(api, {"waiting_installer", "manual_install", "failed"})
    assert status["state"] == "waiting_installer", status
    assert len(envs) == 2
    for env in envs:
        assert env["QT_PLUGIN_PATH"] == user_plugins
        assert "QML2_IMPORT_PATH" not in env
        assert "QT_QPA_PLATFORM" not in env
        assert "APPDIR" not in env
        assert env["LC_ALL"] == "C"


def test_failed_launch_gives_manual_card(server, make_api, desktop_dirs):
    api, _ = make_api("deb")
    calls: list[tuple[list[str], object]] = []
    api._app_update_run_tool = fake_tool(calls, launch_code=1)  # type: ignore[method-assign]
    assert api.start_app_update()["success"] is True
    status = wait_state(api, {"manual_install", "waiting_installer", "failed"})
    assert status["state"] == "manual_install"
    assert api.open_app_update_installer()["error_code"] == "no_installer"

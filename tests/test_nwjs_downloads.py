# SPDX-License-Identifier: GPL-3.0-or-later
"""Downloading and removing NW.js versions, with a local test server."""

import errno
import gzip
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from core import nwjs_downloads, nwjs_versions
from core.api import Api
from core.database import add_game, get_game, update_game
from core.game_run_lock import acquire_launch_lock
from core.host_platform import get_data_dir

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="The RPG Maker Linux runner runs only on Linux"
)


def entry(version, files=("linux-x64",), flavors=("normal", "sdk"), chromium="1.2.3"):
    return {
        "version": version,
        "date": "2024/08/23",
        "files": list(files),
        "flavors": list(flavors),
        "components": {"node": "22", "chromium": chromium},
    }


LIST = {
    "latest": "v0.112.0",
    "versions": [
        entry("v0.111.1"),
        entry("v0.112.0", chromium="148.0.1.2"),
        entry("v0.111.3"),
        entry("v0.111.2"),
        entry("v0.113.0-beta1"),
        entry("v0.110.0", files=("win-x64", "linux-ia32")),
        entry("v0.109.0", flavors=("sdk",)),
        entry("v0.90.0"),
        entry("v0.31.5"),
        entry("v0.31.10"),
        entry("v0.30.5"),
        entry("v0.12.3"),
        {"version": 5},
        "x",
    ],
}


class Server:
    """Serves `files`; `hold` keeps the end of an archive back."""

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.requests: list[str] = []
        self.hold = threading.Event()
        self.hold.set()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.requests.append(self.path)
                body = outer.files.get(self.path)
                if body is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                half = len(body) // 2
                try:
                    self.wfile.write(body[:half])
                    self.wfile.flush()
                    if self.path.endswith(".gz"):
                        _ = outer.hold.wait(10)
                    self.wfile.write(body[half:])
                except OSError:
                    pass

            def log_message(self, format, *args):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.http.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def add(self, version, members=None, checksum=None, padding=0):
        name = f"nwjs-v{version}-linux-x64"
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as bundle:
            for path, content in (
                members
                or {
                    f"{name}/nw": b"binary",
                    f"{name}/lib/libnw.so": os.urandom(padding) or b"library",
                }
            ).items():
                info = tarfile.TarInfo(path)
                info.size, info.mode = len(content), 0o755
                bundle.addfile(info, io.BytesIO(content))
        archive = gzip.compress(buffer.getvalue(), 1)
        checksum = checksum or hashlib.sha256(archive).hexdigest()
        self.files[f"/v{version}/{name}.tar.gz"] = archive
        self.files[f"/v{version}/SHASUMS256.txt"] = (
            f"{'0' * 64}  nwjs-sdk-v{version}-linux-x64.tar.gz\n"
            + f"{checksum}  {name}.tar.gz\n{'1' * 64}  {name}/nw\n"
        ).encode()


@pytest.fixture
def server(monkeypatch):
    fake = Server()
    monkeypatch.setattr(nwjs_downloads, "DOWNLOAD_URL", fake.url)
    monkeypatch.setattr(nwjs_downloads, "VERSIONS_URL", f"{fake.url}/versions.json")
    monkeypatch.setattr("platform.machine", lambda: "x86_64")
    yield fake
    fake.hold.set()
    fake.http.shutdown()
    fake.http.server_close()


@pytest.fixture
def files_dir(tmp_path, monkeypatch):
    home = tmp_path / "home"
    folder = home / "desktopapps" / "nwjs" / "nwjs"
    (folder / "packagefiles").mkdir(parents=True)
    start = folder / "packagefiles" / "nwjsstart-cicpoffs.sh"
    start.write_text("#!/bin/sh\n")
    start.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr("core.launcher.host_which", lambda _name: None)
    add_version(folder, "0.112.0")
    return folder


def add_version(folder: Path, version: str, sdk="") -> Path:
    path = folder / "nwjs" / f"nwjs-{sdk}v{version}-linux-x64"
    (path / "lib").mkdir(parents=True)
    (path / "nw").write_text("binary")
    return path


def wait(api, state):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        status = api.get_nwjs_download_status()
        if status["state"] == state:
            return status
        time.sleep(0.02)
    raise AssertionError(f"expected {state}: {api.get_nwjs_download_status()}")


def installed(folder):
    return [v.version for v in nwjs_versions.installed_versions(str(folder))]


def leftovers(folder: Path) -> list[str]:
    downloads = Path(get_data_dir()) / "downloads"
    names = [n for n in os.listdir(folder) if n.startswith(".")]
    return names + (os.listdir(downloads) if downloads.exists() else [])


def test_the_list_has_one_stable_version_for_each_line(server):
    server.files["/versions.json"] = json.dumps(LIST).encode()
    result = Api().get_nwjs_downloads()
    assert result["success"]
    assert [v["version"] for v in result["versions"]] == [
        "0.112.0",
        "0.111.3",
        "0.90.0",
        "0.31.10",
    ]
    assert result["versions"][0] == {
        "version": "0.112.0",
        "date": "2024-08-23",
        "chromium": "148",
    }


def test_the_list_without_a_connection(server, monkeypatch):
    api = Api()
    server.files["/versions.json"] = b"<html>"
    assert "Check your connection" in api.get_nwjs_downloads()["error"]
    server.files["/versions.json"] = b"[]"
    assert api.get_nwjs_downloads()["success"] is False
    monkeypatch.setattr(nwjs_downloads, "VERSIONS_URL", "http://127.0.0.1:9/")
    assert "Check your connection" in api.get_nwjs_downloads()["error"]


def test_a_download_becomes_the_choice_of_the_game(server, files_dir, posted_events):
    api = Api()
    api.window = MagicMock()
    game_id, other = add_game("A", "/a/Game.exe"), add_game("B", "/b/Game.exe")
    server.add("0.90.0")
    assert api.download_nwjs_version("v0.90.0", game_id) == {"success": True}
    status = wait(api, "done")
    assert (status["version"], status["error"]) == ("0.90.0", "")
    assert installed(files_dir) == ["0.112.0", "0.90.0"]
    assert (get_game(game_id) or {})["nwjs_version"] == "0.90.0"
    assert (get_game(other) or {})["nwjs_version"] == ""
    folder = files_dir / "nwjs" / "nwjs-v0.90.0-linux-x64"
    assert os.access(folder / "nw", os.X_OK)
    # The runner alone starts the folder with the newest time: not this one.
    assert folder.stat().st_mtime < time.time() - 365 * 24 * 3600
    assert leftovers(files_dir) == []
    assert ("wlib-refresh-library", {"game_id": game_id}) in [
        tuple(event)[:2] for event in posted_events
    ]
    again = api.download_nwjs_version("0.90.0", game_id)
    assert again["error_code"] == "installed"


@pytest.mark.parametrize("version", ["", "latest", "0.30.5", "../0.90.0", None, 90])
def test_only_offered_versions_download(server, files_dir, version):
    assert Api().download_nwjs_version(version)["success"] is False
    assert server.requests == []


def test_failed_checks_install_nothing(server, files_dir):
    api = Api()
    game_id = add_game("A", "/a/Game.exe")
    server.add("0.90.0", checksum="a" * 64)
    assert api.download_nwjs_version("0.90.0", game_id)["success"]
    assert "SHA-256" in wait(api, "error")["error"]

    server.files["/v0.90.0/SHASUMS256.txt"] = b"b  other.tar.gz\n"
    assert api.download_nwjs_version("0.90.0", game_id)["success"]
    assert "no published checksum" in wait(api, "error")["error"]
    del server.files["/v0.90.0/SHASUMS256.txt"]
    assert api.download_nwjs_version("0.90.0", game_id)["success"]
    assert "no published checksum" in wait(api, "error")["error"]
    assert [r for r in server.requests if r.endswith(".gz")] == [
        "/v0.90.0/nwjs-v0.90.0-linux-x64.tar.gz"
    ]
    assert installed(files_dir) == ["0.112.0"]
    assert leftovers(files_dir) == []
    assert (get_game(game_id) or {})["nwjs_version"] == ""


def test_an_archive_cannot_write_outside_its_folder(server, files_dir, tmp_path):
    api = Api()
    name = "nwjs-v0.90.0-linux-x64"
    good = {f"{name}/nw": b"x", f"{name}/lib/a": b"x"}
    server.add("0.90.0", {**good, "../../../../planted": b"x"})
    assert api.download_nwjs_version("0.90.0")["success"]
    assert "not a valid archive" in wait(api, "error")["error"]
    server.add("0.90.0", {"other/nw": b"x", "other/lib/a": b"x"})
    assert api.download_nwjs_version("0.90.0")["success"]
    assert "holds no NW.js 0.90.0" in wait(api, "error")["error"]
    assert not list(tmp_path.rglob("planted"))
    assert installed(files_dir) == ["0.112.0"]
    assert leftovers(files_dir) == []


def test_cancel(server, files_dir):
    api = Api()
    assert api.cancel_nwjs_download()["error_code"] == "not_running"
    server.add("0.90.0", padding=4_000_000)
    server.hold.clear()
    assert api.download_nwjs_version("0.90.0")["success"]
    deadline = time.monotonic() + 10
    while not api.get_nwjs_download_status()["done"] and time.monotonic() < deadline:
        time.sleep(0.02)
    status = api.get_nwjs_download_status()
    assert 0 < status["done"] < status["total"]
    assert api._data_folder_busy().startswith("wLib is installing something")
    assert api.download_nwjs_version("0.80.0")["error_code"] == "busy"
    assert api.cancel_nwjs_download() == {"success": True}
    assert api.get_nwjs_download_status()["cancelling"] is True
    server.hold.set()
    _ = wait(api, "cancelled")
    assert installed(files_dir) == ["0.112.0"]
    assert leftovers(files_dir) == []


def test_a_full_disk(server, files_dir, monkeypatch):
    def full(*_args):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(nwjs_downloads, "_unpack", full)
    api = Api()
    server.add("0.90.0")
    assert api.download_nwjs_version("0.90.0")["success"]
    assert "not enough free space" in wait(api, "error")["error"]
    assert installed(files_dir) == ["0.112.0"]
    assert leftovers(files_dir) == []


def test_leftovers_of_a_killed_download(server, files_dir):
    """The runner lists the folders in nwjs/ with `ls -p`."""
    half = files_dir / ".wlib-nwjs-dead" / "nwjs-v0.90.0-linux-x64"
    (half / "lib").mkdir(parents=True)
    (half / "nw").touch()
    archive = Path(get_data_dir()) / "downloads" / "rpgm-nwjs-dead"
    archive.parent.mkdir(exist_ok=True)
    archive.touch()
    (archive.parent / "game.zip").touch()
    assert installed(files_dir) == ["0.112.0"]
    seen = subprocess.run(
        ["ls", "-p", str(files_dir / "nwjs")], capture_output=True, text=True
    ).stdout.split()
    assert seen == ["nwjs-v0.112.0-linux-x64/"]
    api = Api()
    server.add("0.80.0")
    assert api.download_nwjs_version("0.80.0")["success"]
    _ = wait(api, "done")
    assert leftovers(files_dir) == ["game.zip"]


# --- removing ------------------------------------------------------------------


def test_remove(files_dir, tmp_path, posted_events):
    api = Api()
    assert "only NW.js version" in api.remove_nwjs_version("0.112.0")["error"]
    old = add_version(files_dir, "0.90.0")
    sdk = add_version(files_dir, "0.90.0", "sdk-")
    game = tmp_path / "game"
    game.mkdir()
    (game / "save.rpgsave").write_text("precious")
    (old / "www").symlink_to(game)
    ids = [add_game(name, f"/{name}/Game.exe") for name in "AB"]
    for game_id in ids:
        update_game(game_id, {"nwjs_version": "0.90.0"})
    listed = api.get_nwjs_versions()["versions"]
    assert [(v["version"], v["games"]) for v in listed] == [
        ("0.112.0", 0),
        ("0.90.0", 2),
    ]
    assert listed[1]["size"] == 2 * len("binary")
    assert api.remove_nwjs_version("0.90.0") == {"success": True, "games": 2}
    assert installed(files_dir) == ["0.112.0"]
    assert not old.exists()
    assert not sdk.exists()
    assert (game / "save.rpgsave").read_text() == "precious"
    assert [(get_game(g) or {})["nwjs_version"] for g in ids] == ["", ""]
    assert leftovers(files_dir) == []
    assert "not installed" in api.remove_nwjs_version("0.90.0")["error"]


def test_no_removal_while_a_game_runs(files_dir):
    _ = add_version(files_dir, "0.90.0")
    api = Api()
    # The lock is the same for a game that Steam started.
    held = acquire_launch_lock(3)
    assert held is not None
    assert "A game is running" in api.remove_nwjs_version("0.90.0")["error"]
    os.close(held)
    # A game that kept running after wLib was closed holds no lock.
    nw = files_dir / "nwjs" / "nwjs-v0.90.0-linux-x64" / "nw"
    shutil.copy2(shutil.which("sleep") or "/bin/sleep", nw)
    process = subprocess.Popen([str(nw), "30"])
    try:
        assert "A game is running" in api.remove_nwjs_version("0.90.0")["error"]
    finally:
        process.kill()
        _ = process.wait()
    assert installed(files_dir) == ["0.112.0", "0.90.0"]
    assert api.remove_nwjs_version("0.90.0")["success"]


def test_a_start_during_the_removal_waits(files_dir):
    _ = add_version(files_dir, "0.90.0")
    started: list[int | None] = []
    worker = threading.Thread(target=lambda: started.append(acquire_launch_lock(4)))

    def removed():
        worker.start()
        worker.join(0.2)
        assert worker.is_alive()

    nwjs_downloads.remove_version(str(files_dir), "0.90.0", removed)
    worker.join(5)
    assert started
    assert started[0] is not None
    os.close(started[0])


def test_a_mounted_game_is_never_deleted(files_dir, monkeypatch):
    old = add_version(files_dir, "0.90.0")
    mounted = old / "www"
    mounted.mkdir()
    (mounted / "save.rpgsave").touch()
    real = os.path.ismount
    monkeypatch.setattr(
        "os.path.ismount", lambda path: str(path).endswith("/www") or real(path)
    )
    assert "mounted" in Api().remove_nwjs_version("0.90.0")["error"]
    assert (mounted / "save.rpgsave").exists()
    assert nwjs_versions.folder_size(str(old)) == len("binary")


# --- the options of a game ------------------------------------------------------


def make_game(folder: Path, engine: str) -> str:
    root = folder / "www" if engine == "mv" else folder
    (root / "js").mkdir(parents=True)
    (root / "data").mkdir()
    (root / "js" / "plugins.js").touch()
    (folder / "package.json").touch()
    (folder / "Game.exe").touch()
    return str(folder / "Game.exe")


def options(api, *targets, **values):
    return api.get_rpgmaker_runner_options(
        {
            "targets": [{"exe_path": p, "launch_mode": m} for p, m in targets],
            **values,
        }
    )


def test_options_of_a_game(files_dir, tmp_path):
    scripts = files_dir / "packagefiles" / "jspatches" / "js-scripts"
    scripts.mkdir(parents=True)
    (scripts / "cheatbuttons.js").touch()
    api = Api()
    assert api.save_settings({"rpgmaker_runner_scripts": "save_slots,cheat_menu"})[
        "success"
    ]
    mv, mz = make_game(tmp_path / "mv", "mv"), make_game(tmp_path / "mz", "mz")

    auto = options(api, (mz, "auto"))
    assert (auto["engine"], auto["uses_runner"]) == ("mz", True)
    assert auto["runner_available"] is True
    assert auto["versions"] == ["0.112.0"]
    assert auto["default_scripts"] == ["cheat_menu"]
    assert [s["id"] for s in auto["scripts"] if s["available"]] == ["cheat_buttons"]
    assert "save_slots" not in [s["id"] for s in auto["scripts"]]

    wine = options(api, (mv, "auto"), custom_prefix="/p")
    assert (wine["engine"], wine["uses_runner"]) == ("mv", False)
    assert "save_slots" in [s["id"] for s in wine["scripts"]]
    assert options(api, (mv, "wine_proton"))["uses_runner"] is False
    # Only another version uses the runner, and it decides the engine.
    both = options(api, (mv, "wine_proton"), (mz, "rpgmaker_linux"))
    assert (both["engine"], both["uses_runner"]) == ("mz", True)
    other = options(api, (str(tmp_path / "none" / "a.sh"), "auto"))
    assert (other["engine"], other["uses_runner"]) == ("", False)
    # Settings asks without a game; bad values are no error.
    assert len(api.get_rpgmaker_runner_options()["scripts"]) == 5
    assert options(api, (None, None))["engine"] == ""
    assert api.get_rpgmaker_runner_options({"targets": [5]})["success"]

    shutil.rmtree(files_dir)
    missing = options(api, (mv, "rpgmaker_linux"))
    assert missing["runner_available"] is False
    assert (missing["engine"], missing["uses_runner"]) == ("mv", False)
    assert api.get_nwjs_versions()["versions"] == []
    assert api.download_nwjs_version("0.90.0")["error_code"] == "runner_missing"


def test_other_computers_cannot_download(files_dir, monkeypatch):
    monkeypatch.setattr("platform.machine", lambda: "aarch64")
    api = Api()
    assert "aarch64" in api.get_rpgmaker_runner_options()["download_error"]
    assert api.get_nwjs_downloads()["error_code"] == "unsupported"
    assert api.download_nwjs_version("0.90.0")["error_code"] == "unsupported"

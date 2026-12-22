# SPDX-License-Identifier: GPL-3.0-or-later
"""Cancel for the long installs of Settings: Winetricks, RTP and GE-Proton."""

import hashlib
import io
import json
import os
import signal
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from core.api import Api
from core.database import get_setting, init_db, update_setting
from core.host_jobs import JobCancelled, run_host_job
from api_patching import patch_api_name

linux_only = pytest.mark.skipif(
    sys.platform == "win32", reason="Wine and Proton installs run only on Linux hosts"
)


def _wait(condition: Callable[[], bool], timeout: float = 15) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def _alive(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as handle:
            return handle.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def _pids(folder: Path, count: int) -> list[int]:
    _wait(lambda: len(list(folder.glob("*.pid"))) == count)
    return [int(path.name.removesuffix(".pid")) for path in folder.glob("*.pid")]


# Starts a child and a grandchild that ignores SIGTERM. Each names itself in $1.
_TREE = """
touch "$1/$$.pid"
sh -c 'touch "$1/$$.pid"; sh -c "trap \\"\\" TERM; touch \\"\\$1/\\$\\$.pid\\"; while :; do sleep 1; done" sh "$1" & wait' sh "$1" &
wait
"""


# --- The process tree -----------------------------------------------------


@linux_only
def test_cancel_stops_the_whole_process_tree(tmp_path, monkeypatch):
    monkeypatch.setattr("core.host_jobs._STOP_GRACE_SECONDS", 0.5)
    cancel = threading.Event()
    stopped: list[bool] = []
    errors: list[BaseException] = []

    def run() -> None:
        try:
            _ = run_host_job(
                ["sh", "-c", _TREE, "sh", str(tmp_path)],
                dict(os.environ),
                cancel,
                stop_prefix=lambda: stopped.append(True),
            )
        except JobCancelled as exc:
            errors.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    pids = _pids(tmp_path, 3)
    assert all(_alive(pid) for pid in pids)
    cancel.set()
    thread.join(timeout=15)
    assert not thread.is_alive()
    assert len(errors) == 1
    assert stopped == [True]
    _wait(lambda: not any(_alive(pid) for pid in pids))


@linux_only
def test_cancel_before_the_start_runs_nothing(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("started a process")

    monkeypatch.setattr("subprocess.Popen", refuse)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(JobCancelled):
        _ = run_host_job(["true"], {}, cancel, stop_prefix=lambda: None)


@linux_only
def test_job_exit_code_and_timeout(monkeypatch):
    monkeypatch.setattr("core.host_jobs._STOP_GRACE_SECONDS", 0.5)
    env = dict(os.environ)
    stopped: list[bool] = []

    def run(script: str, timeout: float | None = None) -> int:
        return run_host_job(
            ["sh", "-c", script],
            env,
            threading.Event(),
            stop_prefix=lambda: stopped.append(True),
            timeout=timeout,
        )

    assert run("exit 3") == 3
    assert stopped == []
    with pytest.raises(subprocess.TimeoutExpired):
        _ = run("sleep 60", timeout=0.3)
    assert stopped == [True]


@linux_only
def test_flatpak_supervisor_stops_the_tree_and_keeps_the_exit_code(
    tmp_path, monkeypatch
):
    """flatpak-spawn hands SIGTERM to the host supervisor, which ends the group."""
    import core.host_platform as host_platform

    monkeypatch.setattr(host_platform, "is_flatpak", lambda: True)

    def host_part(*command: str) -> list[str]:
        argv = host_platform.host_command(command, supervise=True, keep_exit_code=True)
        assert argv[:5] == ["env", "-u", "LD_LIBRARY_PATH", "flatpak-spawn", "--host"]
        return argv[argv.index("--") + 1 :]

    assert subprocess.run(host_part("sh", "-c", "exit 3"), check=False).returncode == 3
    assert subprocess.run(host_part("true"), check=False).returncode == 0

    # Its own session, like the host side of flatpak-spawn: only the SIGTERM
    # to the supervisor itself reaches it.
    supervisor = subprocess.Popen(
        host_part("sh", "-c", _TREE, "sh", str(tmp_path)), start_new_session=True
    )
    pids = _pids(tmp_path, 3)
    supervisor.send_signal(signal.SIGTERM)
    _ = supervisor.wait(timeout=8)  # the grace time of core.host_jobs
    _wait(lambda: not any(_alive(pid) for pid in pids), timeout=2)


# --- Winetricks and RTP ---------------------------------------------------


@pytest.fixture
def wine_api(tmp_path, monkeypatch):
    """An Api whose Wine tools are scripts that log to tmp_path/log."""
    monkeypatch.setattr("core.host_jobs._STOP_GRACE_SECONDS", 1.0)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "log"
    log.touch()
    hold = tmp_path / "hold"  # a tool blocks while this file exists
    for name in ("wine", "winetricks", "wineserver"):
        script = bin_dir / name
        wait = (
            "" if name == "wineserver" else f'while [ -e "{hold}" ]; do sleep 0.1; done'
        )
        _ = script.write_text(
            f'#!/bin/sh\necho "{name} $* [$WINEPREFIX]" >> "{log}"\n{wait}\n'
        )
        script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    init_db()
    update_setting("proton_path", str(bin_dir / "wine"))
    return Api(), tmp_path / "prefix", log, hold


def _progress(api: Api, prefix: Path, job: str) -> dict[str, object]:
    return cast(dict[str, object], api.get_install_status(str(prefix), "")[job])


@linux_only
def test_cancel_winetricks_in_the_middle(wine_api):
    api, prefix, log, hold = wine_api
    hold.touch()
    assert api.install_rpgmaker_dependencies(str(prefix), "")["success"] is True
    _wait(lambda: "winetricks -q corefonts" in log.read_text())
    # Everything that marks a finished install exists already.
    for path in (
        "windows/Fonts/arial.ttf",
        "windows/system32/d3dcompiler_47.dll",
        "windows/system32/msvcr120.dll",
        "windows/system32/vcruntime140.dll",
        "windows/Microsoft.NET/Framework/v4.0.30319",
    ):
        target = prefix / "drive_c" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()

    assert api.cancel_runtime_install("rtps")["error_code"] == "not_running"
    assert api.cancel_runtime_install("deps") == {"success": True}
    status = _progress(api, prefix, "deps")
    assert status["cancelling"] is True or status["cancelled"] is True
    _wait(lambda: not _progress(api, prefix, "deps")["running"])

    # A page that opens now reads the same state.
    status = _progress(api, prefix, "deps")
    assert status["cancelled"] is True
    assert status["cancelling"] is False
    assert status["prefix_changed"] is True
    assert status["prefix"] == str(prefix)
    assert status["error"] == ""
    lines = log.read_text().splitlines()
    assert lines == [f"winetricks -q corefonts [{prefix}]", f"wineserver -k [{prefix}]"]
    # The marker files do not make a cancelled install look finished.
    assert api.get_install_status(str(prefix), "")["dlls_installed"] is False
    other = prefix.parent / "other"
    assert api.get_install_status(str(other), "")["dlls_installed"] is False

    # The user can run it again, and the new run starts clean.
    hold.unlink()
    assert api.install_rpgmaker_dependencies(str(prefix), "")["success"] is True
    assert _progress(api, prefix, "deps")["cancelled"] is False
    assert api.cancel_runtime_install("deps")["success"] is True
    _wait(lambda: not _progress(api, prefix, "deps")["running"])


@linux_only
def test_cancel_winetricks_at_the_start(wine_api, monkeypatch):
    api, prefix, log, _hold = wine_api
    started: list[Callable[[], None]] = []

    class HeldThread:
        def __init__(self, target, daemon=None):
            started.append(target)

        def start(self):
            pass

    with monkeypatch.context() as patch:
        patch.setattr("threading.Thread", HeldThread)
        assert api.install_rpgmaker_dependencies(str(prefix), "")["success"] is True
    assert api.cancel_runtime_install("deps")["success"] is True
    # Still running until the job saw the cancel, so no other install starts.
    assert _progress(api, prefix, "deps")["running"] is True
    assert "already running" in str(api.install_rpgmaker_rtp(str(prefix), "")["error"])
    started[-1]()
    status = _progress(api, prefix, "deps")
    assert (status["running"], status["cancelled"]) == (False, True)
    assert status["prefix_changed"] is False
    assert log.read_text() == ""


@linux_only
def test_cancel_after_winetricks_finished(wine_api, monkeypatch):
    api, prefix, _log, _hold = wine_api
    patch_api_name(monkeypatch, "run_host_job", lambda *_args, **_kwargs: 0)
    assert api.install_rpgmaker_dependencies(str(prefix), "")["success"] is True
    _wait(lambda: not _progress(api, prefix, "deps")["running"])
    before = _progress(api, prefix, "deps")
    result = api.cancel_runtime_install("deps")
    assert result["success"] is False
    assert result["error_code"] == "not_running"
    assert _progress(api, prefix, "deps") == before
    assert before["cancelled"] is False


def test_cancel_runtime_install_checks_its_input(monkeypatch):
    api = Api()
    patch_api_name(monkeypatch, "is_linux", lambda: True)
    for job in (None, "", 3, {"job": "deps"}, "proton"):
        assert api.cancel_runtime_install(job)["success"] is False
    patch_api_name(monkeypatch, "is_linux", lambda: False)
    assert api.cancel_runtime_install("deps")["code"] == "unsupported_platform"
    assert api.cancel_proton_download()["code"] == "unsupported_platform"


def _rtp_setup(api: Api, tmp_path: Path, monkeypatch) -> Path:
    rtp_dir = tmp_path / "rtp"
    patch_api_name(monkeypatch, "get_rtp_dir", lambda: str(rtp_dir))
    packages = api._get_rtp_packages()[:2]
    monkeypatch.setattr(api, "_get_rtp_packages", lambda: packages)
    return rtp_dir


def _setup_zip() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("Setup.exe", b"MZ")
    return buffer.getvalue()


@linux_only
def test_cancel_rtp_during_the_download(wine_api, tmp_path, monkeypatch):
    api, prefix, log, _hold = wine_api
    rtp_dir = _rtp_setup(api, tmp_path, monkeypatch)

    class Endless(io.BytesIO):
        def read(self, size=-1):
            time.sleep(0.01)
            return b"x" * 10

    monkeypatch.setattr(
        api, "_open_url_with_targeted_tls_fallback", lambda *_a, **_k: Endless()
    )
    assert api.install_rpgmaker_rtp(str(prefix), "")["success"] is True
    _wait(lambda: (rtp_dir / "vxace_rtp.zip.part").exists())
    assert api.cancel_runtime_install("rtps")["success"] is True
    _wait(lambda: not _progress(api, prefix, "rtps")["running"])
    status = _progress(api, prefix, "rtps")
    assert status["cancelled"] is True
    assert status["prefix_changed"] is False  # no setup ran
    assert status["error"] == ""
    assert list(rtp_dir.iterdir()) == []
    assert log.read_text() == ""


@linux_only
def test_cancel_rtp_during_a_setup(wine_api, tmp_path, monkeypatch):
    api, prefix, log, hold = wine_api
    rtp_dir = _rtp_setup(api, tmp_path, monkeypatch)
    monkeypatch.setattr(
        api,
        "_open_url_with_targeted_tls_fallback",
        lambda *_a, **_k: io.BytesIO(_setup_zip()),
    )
    hold.touch()
    assert api.install_rpgmaker_rtp(str(prefix), "")["success"] is True
    _wait(lambda: "Setup.exe" in log.read_text())
    assert api.cancel_runtime_install("rtps")["success"] is True
    _wait(lambda: not _progress(api, prefix, "rtps")["running"])
    status = _progress(api, prefix, "rtps")
    assert (status["cancelled"], status["prefix_changed"]) == (True, True)
    lines = log.read_text().splitlines()
    # The second package never started, and the complete download stays.
    assert len(lines) == 2 and lines[1] == f"wineserver -k [{prefix}]"
    assert zipfile.is_zipfile(rtp_dir / "vxace_rtp.zip")


@linux_only
def test_cancel_spares_a_prefix_with_a_running_game(wine_api, monkeypatch):
    api, prefix, log, _hold = wine_api
    env, target = api._build_runtime_install_env(str(prefix), "")
    monkeypatch.setattr(api.launcher, "game_using_prefix", lambda _prefix: "Game")
    api._stop_install_prefix(target, env)
    assert log.read_text() == ""


@linux_only
def test_cancel_uses_the_wineserver_of_the_proton_build(
    wine_api, tmp_path, monkeypatch
):
    monkeypatch.setattr("core.api_mixins.rpgm_runtime._PROTON_EXIT_SECONDS", 0)
    api, _prefix, log, _hold = wine_api
    build = tmp_path / "GE-Proton-test"
    wineserver = build / "files" / "bin" / "wineserver"
    wineserver.parent.mkdir(parents=True)
    _ = wineserver.write_text(f'#!/bin/sh\necho "proton $* [$WINEPREFIX]" >> "{log}"\n')
    wineserver.chmod(0o755)
    (build / "proton").touch()
    pfx = tmp_path / "compat" / "pfx"
    pfx.mkdir(parents=True)
    api._stop_install_prefix(
        {
            "base_prefix": str(pfx.parent),
            "resolved_prefix": str(pfx),
            "proton_path": str(build / "proton"),
            "is_proton": True,
        },
        dict(os.environ),
    )
    assert log.read_text() == f"proton -k [{pfx}]\n"


# --- GE-Proton ------------------------------------------------------------


def _proton_release(monkeypatch, tmp_path: Path, payload: bytes = b"new") -> Path:
    """Serve a release whose tarball holds a few files. Returns the builds folder."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name in ("proton", "files/a", "files/b"):
            member = tarfile.TarInfo(f"GE-Proton-test/{name}")
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))
    tarball = buffer.getvalue()
    names = ("GE-Proton-test.tar.gz", "GE-Proton-test.sha512sum")
    release = {
        "tag_name": "GE-Proton-test",
        "assets": [
            {"name": name, "browser_download_url": f"https://example.com/{name}"}
            for name in names
        ],
    }
    bodies = {
        names[0]: tarball,
        names[1]: hashlib.sha512(tarball).hexdigest().encode(),
    }

    def urlopen(request, **_kwargs):
        name = request.full_url.rsplit("/", 1)[1]
        return io.BytesIO(bodies.get(name) or json.dumps(release).encode())

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    patch_api_name(monkeypatch, "is_linux", lambda: True)
    builds = tmp_path / "proton"
    patch_api_name(monkeypatch, "get_proton_dir", lambda: str(builds))
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(temp))
    init_db()
    return builds


@pytest.mark.parametrize(
    "stage",
    [
        "Fetching release info",
        "Downloading GE-Proton-test",
        "Verifying download",
        "Extracting",
    ],
)
@pytest.mark.parametrize("installed", [False, True])
def test_cancel_proton_download_changes_nothing(
    monkeypatch, tmp_path, stage, installed
):
    builds = _proton_release(monkeypatch, tmp_path)
    if installed:  # the same version is there already
        (builds / "GE-Proton-test").mkdir(parents=True)
        _ = (builds / "GE-Proton-test" / "proton").write_bytes(b"old")
    update_setting("proton_path", "/the/default/runner")
    api = Api()
    results: list[dict[str, object]] = []

    def cancel() -> None:
        results.append(api.cancel_proton_download())
        status = api.get_proton_download_status()
        assert status["running"] is True and status["cancelling"] is True

    original = api._set_proton_download_stage

    def set_stage(name: str, done: int = 0, total: int = 0) -> None:
        original(name, done, total)
        if name == stage and not results:
            cancel()

    monkeypatch.setattr(api, "_set_proton_download_stage", set_stage)
    if stage == "Fetching release info":
        download = api._download_proton_ge

        def cancel_first(event):
            cancel()
            return download(event)

        monkeypatch.setattr(api, "_download_proton_ge", cancel_first)

    result = api.download_proton_ge()

    assert results == [{"success": True}]
    assert result["success"] is False and result["cancelled"] is True
    status = api.get_proton_download_status()
    assert (status["running"], status["cancelled"]) == (False, True)
    assert get_setting("proton_path") == "/the/default/runner"
    left = sorted(entry.name for entry in builds.iterdir()) if builds.exists() else []
    assert left == (["GE-Proton-test"] if installed else [])
    if installed:
        assert (builds / "GE-Proton-test" / "proton").read_bytes() == b"old"
    assert list((tmp_path / "temp").iterdir()) == []


def test_cancel_proton_download_right_before_the_move(monkeypatch, tmp_path):
    builds = _proton_release(monkeypatch, tmp_path)
    api = Api()
    extract = tarfile.TarFile.extractall

    def extract_then_cancel(self, *args, **kwargs):
        extract(self, *args, **kwargs)
        assert api.cancel_proton_download()["success"] is True

    monkeypatch.setattr(tarfile.TarFile, "extractall", extract_then_cancel)
    assert api.download_proton_ge()["cancelled"] is True
    assert list(builds.iterdir()) == []
    assert get_setting("proton_path") == ""


def test_proton_download_replaces_the_same_build_and_cancel_comes_too_late(
    monkeypatch, tmp_path
):
    import core.database

    builds = _proton_release(monkeypatch, tmp_path)
    (builds / "GE-Proton-test").mkdir(parents=True)
    _ = (builds / "GE-Proton-test" / "stale").write_bytes(b"old")
    api = Api()
    late: list[dict[str, object]] = []
    save = core.database.update_setting

    def save_and_cancel(key, value):
        late.append(api.cancel_proton_download())
        return save(key, value)

    monkeypatch.setattr("core.database.update_setting", save_and_cancel)
    result = api.download_proton_ge()

    executable = builds / "GE-Proton-test" / "proton"
    assert result == {"success": True, "path": str(executable)}
    assert late[0]["error_code"] == "not_cancellable"
    assert executable.read_bytes() == b"new"
    assert not (builds / "GE-Proton-test" / "stale").exists()
    assert [entry.name for entry in builds.iterdir()] == ["GE-Proton-test"]
    assert get_setting("proton_path") == str(executable)
    # After the end there is nothing to cancel, and the state says so.
    assert api.cancel_proton_download()["error_code"] == "not_running"
    status = api.get_proton_download_status()
    assert (status["running"], status["cancelled"]) == (False, False)

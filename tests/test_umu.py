import os
import sys
from unittest.mock import patch

import pytest

from core import launcher, umu

assert launcher


def test_locate_umu_prefers_host_path(tmp_path, monkeypatch):
    copy = tmp_path / "umu" / "umu-run"
    copy.parent.mkdir()
    copy.write_text("local")
    copy.chmod(0o755)
    monkeypatch.setattr(umu, "get_data_dir", lambda: str(tmp_path))
    monkeypatch.setattr(umu, "host_which", lambda name: "/host/bin/umu-run")
    assert umu.locate_umu() == ("/host/bin/umu-run", "system")


def test_locate_umu_uses_download_or_reports_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(umu, "get_data_dir", lambda: str(tmp_path))
    monkeypatch.setattr(umu, "host_which", lambda name: None)
    assert umu.locate_umu() == ("", "")
    copy = tmp_path / "umu" / "umu-run"
    copy.parent.mkdir()
    copy.write_text("local")
    copy.chmod(0o755)
    assert umu.locate_umu() == (os.fspath(copy), "wlib")


def test_status_uses_host_lookup_and_command(tmp_path, monkeypatch):
    bundle = str(tmp_path / "_internal")
    monkeypatch.setattr(sys, "_MEIPASS", bundle, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", os.pathsep.join([bundle, "/home/u/lib"]))
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)
    monkeypatch.setenv("PYTHONPATH", bundle)
    monkeypatch.setattr(
        umu,
        "host_which",
        lambda name: {"umu-run": "/host/umu-run", "python3": "/host/python3"}.get(name),
    )
    monkeypatch.setattr(
        umu, "host_command", lambda argv: ["flatpak-spawn", "--host", *argv]
    )
    with patch.object(umu.subprocess, "run") as run:
        run.return_value.returncode = 0
        run.return_value.stdout = "umu 1.4.4\n"
        assert umu.get_umu_status() == {
            "source": "system",
            "path": "/host/umu-run",
            "version": "umu 1.4.4",
            "python3": True,
        }
        assert run.call_args.args[0] == [
            "flatpak-spawn",
            "--host",
            "/host/umu-run",
            "--version",
        ]
        # umu-run starts through the host /usr/bin/env: no bundled libraries
        # or Python paths, but the user's own library folder stays.
        env = run.call_args.kwargs["env"]
        assert env["LD_LIBRARY_PATH"] == "/home/u/lib"
        assert "PYTHONPATH" not in env


@pytest.mark.skipif(sys.platform == "win32", reason="umu runs only on Linux hosts")
def test_download_archive_validation(tmp_path, monkeypatch):
    import hashlib
    import io
    import json
    import tarfile

    import pytest

    class Response(io.BytesIO):
        headers = {}

    def archive_for(member_name, kind=tarfile.REGTYPE):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w") as tar:
            member = tarfile.TarInfo(member_name)
            member.type = kind
            if kind == tarfile.REGTYPE:
                member.size = 4
                tar.addfile(member, io.BytesIO(b"good"))
            else:
                member.linkname = "elsewhere"
                tar.addfile(member)
        return stream.getvalue()

    monkeypatch.setattr(umu, "get_data_dir", lambda: str(tmp_path))
    for name, kind, digest_mode, succeeds in [
        ("umu/umu-run", tarfile.REGTYPE, "good", True),
        ("umu/umu-run", tarfile.REGTYPE, "bad", False),
        ("umu/umu-run", tarfile.REGTYPE, "missing", False),
        ("umu/umu-run", tarfile.SYMTYPE, "good", False),
        ("umu/umu-run", tarfile.LNKTYPE, "good", False),
        ("/umu/umu-run", tarfile.REGTYPE, "good", False),
        ("../umu/umu-run", tarfile.REGTYPE, "good", False),
    ]:
        data = archive_for(name, kind)
        digest = hashlib.sha256(data).hexdigest()
        asset = {
            "name": "umu-launcher-test-zipapp.tar",
            "browser_download_url": "https://example.test/archive",
        }
        if digest_mode != "missing":
            asset["digest"] = "sha256:" + ("0" * 64 if digest_mode == "bad" else digest)
        release = json.dumps({"assets": [asset]}).encode()
        monkeypatch.setattr(
            umu.urllib.request,
            "urlopen",
            lambda request, **kwargs: Response(
                release if request.full_url == umu._RELEASE_URL else data  # noqa: B023 - runs in this iteration
            ),
        )
        destination = tmp_path / "umu" / "umu-run"
        if destination.exists():
            destination.unlink()
        if succeeds:
            assert umu.download_release(lambda *_: None) == str(destination)
            assert destination.read_bytes() == b"good"
            assert destination.stat().st_mode & 0o777 == 0o755
        else:
            with pytest.raises(ValueError):
                umu.download_release(lambda *_: None)
            assert not destination.exists()
        assert (
            not list((tmp_path / "umu").glob(".umu-*"))
            if (tmp_path / "umu").exists()
            else True
        )


def test_download_checks_optional_checksum(tmp_path, monkeypatch):
    import hashlib
    import io
    import json
    import tarfile

    import pytest

    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as tar:
        member = tarfile.TarInfo("umu/umu-run")
        member.size = 4
        tar.addfile(member, io.BytesIO(b"good"))
    data = stream.getvalue()
    name = "umu-launcher-test-zipapp.tar"
    release = json.dumps(
        {
            "assets": [
                {
                    "name": name,
                    "browser_download_url": "https://example.test/archive",
                    "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
                },
                {
                    "name": name + ".sha512sum",
                    "browser_download_url": "https://example.test/checksum",
                },
            ]
        }
    ).encode()

    class Response(io.BytesIO):
        headers = {}

    monkeypatch.setattr(umu, "get_data_dir", lambda: str(tmp_path))
    checksum = hashlib.sha512(data).hexdigest()

    def fake_urlopen(request, **kwargs):
        return Response(
            {
                umu._RELEASE_URL: release,
                "https://example.test/archive": data,
                "https://example.test/checksum": (checksum + "  " + name).encode(),
            }[request.full_url]
        )

    monkeypatch.setattr(umu.urllib.request, "urlopen", fake_urlopen)
    destination = tmp_path / "umu" / "umu-run"
    umu.download_release(lambda *_: None)
    assert destination.read_bytes() == b"good"
    checksum = "0" * 128
    with pytest.raises(ValueError, match="sha512"):
        umu.download_release(lambda *_: None)
    assert destination.read_bytes() == b"good"
    assert not list(destination.parent.glob(".umu-*"))


def test_required_runtime_and_installed_folders(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    runner = tmp_path / "runner"
    runner.mkdir()
    manifest = runner / "toolmanifest.vdf"
    # umu installs sniper builds' runtime under its variant folder, steamrt3.
    for appid, runtime, codename in [
        ("4183110", "steamrt4", "steamrt4"),
        ("1628350", "steamrt3", "sniper"),
    ]:
        manifest.write_text(f'"require_tool_appid" "{appid}"')
        status = umu.runtime_status(str(runner / "proton"))
        assert status["runtime"] == runtime
        assert status["path"] == str(tmp_path / "umu" / runtime)
        assert not status["ready"]
        platform = tmp_path / "umu" / runtime / (codename + "_platform_test")
        platform.mkdir(parents=True)
        # A platform folder alone may be a half-finished install.
        assert not umu.runtime_status(str(runner / "proton"))["ready"]
        (tmp_path / "umu" / runtime / "_v2-entry-point").write_text("")
        assert umu.runtime_status(str(runner / "proton"))["ready"]
    marker_only = tmp_path / "umu" / "steamrt4"
    for path in marker_only.iterdir():
        if path.is_file():
            path.unlink()
    (marker_only / ".installed.ok").write_text("ok")
    manifest.write_text('"require_tool_appid" "4183110"')
    assert umu.runtime_status(str(runner / "proton"))["ready"]
    monkeypatch.setattr(umu, "resolve_codename", _raise_missing)
    assert umu.required_runtime("GE-Proton") == "steamrt4"
    assert umu.required_runtime("UMU-Proton") == "steamrt4"
    assert umu.required_runtime("") == "steamrt4"


def _raise_missing(runner):
    raise ValueError(runner)


def test_codename_runtime_follows_installed_build(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    builds = {}
    for name in ("GE-Proton10-25", "UMU-Proton-9.0-4"):
        build = tmp_path / name
        build.mkdir()
        (build / "toolmanifest.vdf").write_text('"require_tool_appid" "1628350"')
        builds[name.split("-")[0] + "-Proton"] = str(build)
    seen = []

    def fake_resolve(runner):
        seen.append(runner)
        return builds[runner]

    monkeypatch.setattr(umu, "resolve_codename", fake_resolve)
    assert umu.required_runtime("GE-Proton") == "steamrt3"
    assert umu.required_runtime("UMU-Proton") == "steamrt3"
    # Without PROTONPATH umu downloads and uses the latest UMU-Proton.
    assert umu.required_runtime("") == "steamrt3"
    assert seen == ["GE-Proton", "UMU-Proton", "UMU-Proton"]
    runtime = tmp_path / "umu" / "steamrt3"
    (runtime / "sniper_platform_3.0").mkdir(parents=True)
    (runtime / "_v2-entry-point").write_text("")
    assert umu.runtime_status("GE-Proton") == {
        "runtime": "steamrt3",
        "path": str(runtime),
        "ready": True,
    }


CREATEPREFIX_NO_EXECUTABLE = b"ShellExecuteEx failed: File not found."

PREPARE_FAILURES = [
    (1, b"No space left on device", "disk"),
    (1, b"network connection failed", "network"),
    (127, b"python3: not found", "python"),
    (1, b"unknown problem", "other"),
]


def test_prepare_reports_failure_classes_and_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/wlib/_internal")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/host/lib")
    monkeypatch.setattr(umu, "host_command", lambda cmd, **kwargs: cmd)
    monkeypatch.setattr(umu, "umu_data_dir", lambda: str(tmp_path / "umu"))
    cases = [*PREPARE_FAILURES, (1, CREATEPREFIX_NO_EXECUTABLE, "other")]
    for returncode, output, expected in cases:

        class FakeProcess:
            pid = 123

            def __init__(self, command, **kwargs):
                assert command == ["/host/umu-run", "createprefix"]
                assert kwargs["env"]["WINEPREFIX"] == str(tmp_path / "prefix")
                assert kwargs["env"]["PROTONPATH"] == "GE-Proton"
                # The host value from before the bundle changed it comes back.
                assert kwargs["env"]["LD_LIBRARY_PATH"] == "/host/lib"
                kwargs["stdout"].write(output)  # noqa: B023 - runs in this iteration
                self.returncode = returncode  # noqa: B023 - runs in this iteration

            def poll(self):
                return self.returncode

        monkeypatch.setattr(umu.subprocess, "Popen", FakeProcess)
        job = umu.UmuRuntimePrepare()
        job._run("/host/umu-run", str(tmp_path / "prefix"), "GE-Proton")
        assert job.status()["error_class"] == expected
        assert not job.status()["running"]


def _prepare_with_installed_runtime(
    tmp_path,
    monkeypatch,
    returncode,
    output,
    *,
    preinstalled=True,
    installs=False,
    builds_prefix=True,
):
    monkeypatch.setattr(umu, "host_command", lambda cmd, **kwargs: cmd)
    monkeypatch.setattr(umu, "umu_data_dir", lambda: str(tmp_path / "umu"))
    proton = tmp_path / "GE-Proton11"
    proton.mkdir()
    (proton / "toolmanifest.vdf").write_text('"require_tool_appid" "4183110"')
    runtime = tmp_path / "umu" / "steamrt4"
    runtime.mkdir(parents=True)
    marker = runtime / ".installed.ok"
    if preinstalled:
        marker.write_text("")
        os.utime(marker, ns=(1_000_000_000, 1_000_000_000))
    prefix = tmp_path / "prefix"

    class FakeProcess:
        pid = 123

        def __init__(self, command, **kwargs):
            kwargs["stdout"].write(output)
            self.returncode = returncode
            if installs:
                marker.write_text("")
            if builds_prefix:
                prefix.mkdir(exist_ok=True)
                (prefix / "system.reg").write_text("")

        def poll(self):
            return returncode

    monkeypatch.setattr(umu.subprocess, "Popen", FakeProcess)
    job = umu.UmuRuntimePrepare()
    job._run("/host/umu-run", str(prefix), str(proton / "proton"))
    return job.status()


def test_prepare_succeeds_when_createprefix_exits_nonzero_after_installing(
    tmp_path, monkeypatch
):
    status = _prepare_with_installed_runtime(
        tmp_path, monkeypatch, 1, CREATEPREFIX_NO_EXECUTABLE
    )
    assert status["error"] == ""
    assert status["error_class"] == ""


def test_prepare_succeeds_when_this_run_installed_the_runtime(tmp_path, monkeypatch):
    status = _prepare_with_installed_runtime(
        tmp_path,
        monkeypatch,
        1,
        b"unknown problem",
        preinstalled=False,
        installs=True,
    )
    assert status["error"] == ""


def test_prepare_finds_the_wine_exit_line_before_long_output(tmp_path, monkeypatch):
    output = CREATEPREFIX_NO_EXECUTABLE + b"\n" + b"fixme:ole:stub\n" * 2000
    status = _prepare_with_installed_runtime(tmp_path, monkeypatch, 1, output)
    assert status["error"] == ""


def test_prepare_reports_an_early_update_failure_with_an_older_runtime(
    tmp_path, monkeypatch
):
    output = (
        b"urlopen error: connection refused\n"
        + b"fixme:ole:stub\n" * 2000
        + CREATEPREFIX_NO_EXECUTABLE
    )
    status = _prepare_with_installed_runtime(tmp_path, monkeypatch, 1, output)
    assert status["error"]


def test_prepare_reports_the_wine_exit_when_no_prefix_was_built(tmp_path, monkeypatch):
    status = _prepare_with_installed_runtime(
        tmp_path,
        monkeypatch,
        1,
        CREATEPREFIX_NO_EXECUTABLE,
        builds_prefix=False,
    )
    assert status["error"] == CREATEPREFIX_NO_EXECUTABLE.decode()


@pytest.mark.parametrize(
    ("returncode", "output", "expected"),
    [
        *PREPARE_FAILURES,
        (137, CREATEPREFIX_NO_EXECUTABLE, "other"),
        (1, b"No space left on device\n" + CREATEPREFIX_NO_EXECUTABLE, "disk"),
    ],
)
def test_prepare_reports_failures_even_when_an_older_runtime_is_installed(
    tmp_path, monkeypatch, returncode, output, expected
):
    status = _prepare_with_installed_runtime(tmp_path, monkeypatch, returncode, output)
    assert status["error"] == output.decode()
    assert status["error_class"] == expected


@pytest.mark.skipif(sys.platform == "win32", reason="umu runs only on Linux hosts")
def test_prepare_reports_a_failure_in_flatpak(tmp_path, monkeypatch, flatpak_host):
    """The host supervisor used to end with 0, so a failed run looked finished."""
    monkeypatch.setattr(umu, "umu_data_dir", lambda: str(tmp_path / "umu"))
    tool = tmp_path / "umu-run"
    tool.write_text("#!/bin/sh\necho network connection failed\nexit 1\n")
    tool.chmod(0o755)
    job = umu.UmuRuntimePrepare()
    job._run(str(tool), str(tmp_path / "prefix"), "GE-Proton")
    assert job.status()["error"] == "network connection failed"
    assert job.status()["error_class"] == "network"


def test_prepare_with_plain_wine_runner_uses_umu_proton(tmp_path, monkeypatch):
    monkeypatch.setattr(umu, "host_command", lambda cmd, **kwargs: cmd)
    monkeypatch.setattr(umu, "umu_data_dir", lambda: str(tmp_path / "umu"))
    monkeypatch.setenv("PROTONPATH", "/stale")
    environments = []

    class FakeProcess:
        pid = 123
        returncode = 0

        def __init__(self, command, **kwargs):
            environments.append(kwargs["env"])

        def poll(self):
            return 0

    monkeypatch.setattr(umu.subprocess, "Popen", FakeProcess)
    job = umu.UmuRuntimePrepare()
    job._run("/host/umu-run", str(tmp_path / "prefix"), "wine")
    assert "PROTONPATH" not in environments[0]
    assert not job.status()["error"]


def test_proton_path_value():
    assert umu.proton_path_value("GE-Proton") == "GE-Proton"
    assert umu.proton_path_value("UMU-Proton") == ""
    assert umu.proton_path_value("") == ""
    assert umu.proton_path_value("wine") == ""
    assert umu.proton_path_value("/usr/bin/wine") == ""
    assert (
        umu.proton_path_value("/runners/GE-Proton11/proton") == "/runners/GE-Proton11"
    )


@pytest.mark.skipif(sys.platform == "win32", reason="umu runs only on Linux hosts")
def test_prepare_cancel_terminates_process(tmp_path, monkeypatch):
    monkeypatch.setattr(umu, "host_command", lambda cmd, **kwargs: cmd)
    monkeypatch.setattr(umu, "umu_data_dir", lambda: str(tmp_path / "umu"))
    signals = []
    monkeypatch.setattr(umu.os, "killpg", lambda pid, sig: signals.append((pid, sig)))

    class FakeProcess:
        pid = 123
        returncode = None

        def __init__(self, *args, **kwargs):
            pass

        def poll(self):
            return None

        def wait(self, timeout=None):
            self.returncode = -15
            return self.returncode

    monkeypatch.setattr(umu.subprocess, "Popen", FakeProcess)
    job = umu.UmuRuntimePrepare()
    job._cancel.set()
    job._run("/host/umu-run", str(tmp_path / "prefix"), "UMU-Proton")
    assert job.status()["cancelled"]
    assert signals == [(123, umu.signal.SIGTERM)]


@pytest.mark.skipif(sys.platform == "win32", reason="umu runs only on Linux hosts")
def test_umu_invocation_prefix_environment_and_guard(tmp_path, monkeypatch):
    import pytest

    monkeypatch.setattr(umu, "get_data_dir", lambda: str(tmp_path / "data"))
    monkeypatch.setattr(umu, "locate_umu", lambda: ("/usr/bin/umu-run", "system"))
    prefix = tmp_path / "wine"
    (prefix / "drive_c").mkdir(parents=True)
    command, env = umu.build_umu_invocation(
        "/games/demo.exe",
        prefix=str(prefix),
        runner="/runner/proton",
        game_id=7,
        game_dir="/games",
        environment={
            "UMU_ID": "old",
            "STEAM_COMPAT_CLIENT_INSTALL_PATH": "bad",
            "WINEDLLOVERRIDES": "x",
        },
        log_dir="/logs",
    )
    assert command[0] == "python3" and command[-1] == "/games/demo.exe"
    assert env["WINEPREFIX"] == str(prefix / "proton_compat")
    assert env["PROTONPATH"] == "/runner"
    assert env["GAMEID"] == "umu-wlib7" and env["UMU_CONTAINER_NSENTER"] == "1"
    assert (
        env["PROTON_VERB"] == "waitforexitandrun" and env["UMU_RUNTIME_UPDATE"] == "0"
    )
    assert env["PROTON_LOG_DIR"] == "/logs" and env["WINEDLLOVERRIDES"] == "x"
    assert "UMU_ID" not in env and "STEAM_COMPAT_CLIENT_INSTALL_PATH" not in env
    compat = prefix / "proton_compat"
    (compat / "pfx").symlink_to(".")
    assert env["STEAM_COMPAT_INSTALL_PATH"] == "/games"
    _, env = umu.build_umu_invocation(
        "/games/demo.exe", prefix=str(prefix), runner="GE-Proton", sandboxed=False
    )
    assert env["PROTONPATH"] == "GE-Proton"
    _, env = umu.build_umu_invocation(
        "winetricks",
        prefix=str(prefix),
        runner="/runner/proton",
        environment={
            "STEAM_COMPAT_INSTALL_PATH": "/stale",
            "UMU_CONTAINER_NSENTER": "1",
        },
    )
    # Installers have no game folder or game id: umu picks the install path
    # and the call never tries to join another container.
    assert "STEAM_COMPAT_INSTALL_PATH" not in env
    assert "UMU_CONTAINER_NSENTER" not in env and env["GAMEID"] == "umu-default"
    (compat / "pfx").unlink()
    (compat / "pfx").symlink_to(tmp_path)
    with pytest.raises(ValueError, match="would replace"):
        umu.build_umu_invocation(
            "/games/demo.exe", prefix=str(prefix), runner="UMU-Proton"
        )
    (compat / "pfx").unlink()
    (compat / "pfx").mkdir()
    _, env = umu.build_umu_invocation(
        "/games/demo.exe",
        prefix=str(prefix),
        runner="/runner/proton",
        sandboxed=True,
        environment={"UMU_CONTAINER_NSENTER": "1"},
    )
    assert env["PROTONPATH"] == "/runner" and "UMU_CONTAINER_NSENTER" not in env
    _, env = umu.build_umu_invocation(
        "/games/demo.exe", prefix=str(prefix), runner="UMU-Proton", environment={}
    )
    assert "PROTONPATH" not in env


def test_resolve_runner_and_sandbox_codename(tmp_path, monkeypatch):
    import pytest

    monkeypatch.setattr(umu, "host_which", lambda name: "/usr/bin/wine")
    assert umu.resolve_runner("") == "wine"
    monkeypatch.setattr(umu, "host_which", lambda name: None)
    assert umu.resolve_runner("") == "UMU-Proton"
    monkeypatch.setattr(umu, "get_data_dir", lambda: str(tmp_path))
    monkeypatch.setattr(umu, "umu_data_dir", lambda: str(tmp_path / "umu"))
    monkeypatch.setattr(
        umu.os.path,
        "expanduser",
        lambda path: str(tmp_path / "emptyhome") if path == "~" else path,
    )
    with pytest.raises(ValueError, match="Settings"):
        umu.resolve_codename("GE-Proton")
    build = tmp_path / "proton" / "GE-Proton11-11"
    build.mkdir(parents=True)
    (build / "proton").write_text("")
    assert umu.resolve_codename("GE-Proton") == str(build)


def test_wrapper_keeps_existing_install_marker_offline(tmp_path):
    import subprocess
    import sys

    package = tmp_path / "umu"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "umu_util.py").write_text(
        "import os\ndef has_runtime_installed(local):\n return os.environ.get('INSTALLED') == '1'\n"
    )
    (package / "umu_run.py").write_text(
        "def setup_umu(local, *args):\n pass\n"
        "def write_install_marker(path):\n print('marker written')\n"
    )
    entry = tmp_path / "umu-run"
    entry.write_text("from umu import umu_run\numu_run.write_install_marker('rt')\n")
    wrapper = tmp_path / "wrapper.py"
    wrapper.write_text(
        (
            __import__("pathlib").Path(umu.__file__).parent / "umu_launch_wrapper.py"
        ).read_text()
    )
    env = dict(
        os.environ,
        WLIB_UMU_RUN=str(entry),
        PYTHONPATH=str(tmp_path),
        UMU_RUNTIME_UPDATE="0",
        INSTALLED="1",
    )

    def run():
        return subprocess.run(
            [sys.executable, str(wrapper)],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    assert "marker written" not in run()
    env["INSTALLED"] = "0"
    assert "marker written" in run()


def test_wrapper_uses_runtime_check_when_available(tmp_path):
    import subprocess
    import sys

    package = tmp_path / "umu"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "umu_run.py").write_text(
        "def setup_umu(local, *args):\n print('original setup')\n"
    )
    (package / "umu_util.py").write_text(
        "import os\ndef has_runtime_installed(local):\n return os.environ.get('INSTALLED') == '1'\n"
    )
    entry = tmp_path / "umu-run"
    entry.write_text(
        "from umu.umu_run import setup_umu\nsetup_umu('runtime')\nprint('entry ran')\n"
    )
    wrapper = tmp_path / "wrapper.py"
    wrapper.write_text(
        (
            __import__("pathlib").Path(umu.__file__).parent / "umu_launch_wrapper.py"
        ).read_text()
    )
    env = dict(
        os.environ,
        WLIB_UMU_RUN=str(entry),
        PYTHONPATH=str(tmp_path),
        UMU_RUNTIME_UPDATE="0",
        INSTALLED="1",
    )

    def run():
        return subprocess.run(
            [sys.executable, str(wrapper)],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    output = run()
    assert (
        "check skipped" in output
        and "original setup" not in output
        and "entry ran" in output
    )
    env["INSTALLED"] = "0"
    assert "original setup" in run()
    env["INSTALLED"] = "1"
    env["UMU_RUNTIME_UPDATE"] = "1"
    assert "original setup" in run()
    env["UMU_RUNTIME_UPDATE"] = "0"
    (package / "umu_util.py").write_text("")
    assert "patch unavailable" in run() and "original setup" in run()


def test_umu_invocation_reports_overridden_launch_values(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(umu, "get_data_dir", lambda: str(tmp_path / "data"))
    monkeypatch.setattr(umu, "locate_umu", lambda: ("/usr/bin/umu-run", "system"))
    prefix = tmp_path / "wine"
    (prefix / "drive_c").mkdir(parents=True)
    _, env = umu.build_umu_invocation(
        "/games/demo.exe",
        prefix=str(prefix),
        runner="/runner/proton",
        game_id=7,
        environment={"PROTONPATH": "/other", "PROTON_VERB": "run"},
    )
    assert env["PROTONPATH"] == "/runner" and env["PROTON_VERB"] == "waitforexitandrun"
    out = capsys.readouterr().out
    assert "Ignoring PROTONPATH=/other" in out and "Ignoring PROTON_VERB=run" in out
    # Values wLib sets itself are not reported.
    _ = umu.build_umu_invocation(
        "/games/demo.exe",
        prefix=str(prefix),
        runner="/runner/proton",
        game_id=7,
        environment={"PROTONPATH": "/runner", "PROTON_VERB": "waitforexitandrun"},
    )
    assert "Ignoring" not in capsys.readouterr().out


def test_umu_data_dir_flatpak_and_umu_folders_path(tmp_path, monkeypatch):
    from core import host_platform

    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("HOST_XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("UMU_FOLDERS_PATH", raising=False)

    # Flatpak without HOST_XDG_DATA_HOME -> ~/.local/share/umu, ignoring sandbox XDG & UMU_FOLDERS_PATH.
    monkeypatch.setattr(host_platform, "is_flatpak", lambda: True)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "sandbox-data"))
    monkeypatch.setenv("UMU_FOLDERS_PATH", str(tmp_path / "sandbox-umu"))
    assert umu.umu_data_dir() == os.path.join(str(home), ".local", "share", "umu")

    # Flatpak with HOST_XDG_DATA_HOME -> <HOST_XDG_DATA_HOME>/umu.
    host_xdg = tmp_path / "host-xdg"
    monkeypatch.setenv("HOST_XDG_DATA_HOME", str(host_xdg))
    assert umu.umu_data_dir() == os.path.join(str(host_xdg), "umu")

    # runtime_status() reports ready for a complete runtime in the Flatpak host folder.
    monkeypatch.delenv("HOST_XDG_DATA_HOME", raising=False)
    runner = tmp_path / "runner"
    runner.mkdir()
    (runner / "toolmanifest.vdf").write_text('"require_tool_appid" "1628350"')
    runtime = home / ".local" / "share" / "umu" / "steamrt3"
    (runtime / "sniper_platform_3.0").mkdir(parents=True)
    (runtime / "_v2-entry-point").write_text("")
    status = umu.runtime_status(str(runner / "proton"))
    assert status == {"runtime": "steamrt3", "path": str(runtime), "ready": True}

    # Non-Flatpak: UMU_FOLDERS_PATH wins over XDG_DATA_HOME.
    monkeypatch.setattr(host_platform, "is_flatpak", lambda: False)
    custom_umu = tmp_path / "custom-umu"
    monkeypatch.setenv("UMU_FOLDERS_PATH", str(custom_umu))
    assert umu.umu_data_dir() == os.path.join(str(custom_umu), "umu")

    # Non-Flatpak relative XDG_DATA_HOME falls back to ~/.local/share/umu.
    monkeypatch.delenv("UMU_FOLDERS_PATH", raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", os.path.join("relative", "path"))
    assert umu.umu_data_dir() == os.path.join(str(home), ".local", "share", "umu")


def test_resolve_codename_searches_umu_download_folders(tmp_path, monkeypatch):
    from core import host_platform

    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(umu, "get_data_dir", lambda: str(tmp_path / "data"))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("HOST_XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("UMU_FOLDERS_PATH", raising=False)

    # GE-Proton build only under Flatpak host Steam/compatibilitytools.d resolves.
    monkeypatch.setattr(host_platform, "is_flatpak", lambda: True)
    host_xdg = tmp_path / "host-xdg"
    monkeypatch.setenv("HOST_XDG_DATA_HOME", str(host_xdg))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "sandbox-xdg"))
    ge_build = host_xdg / "Steam" / "compatibilitytools.d" / "GE-Proton10-25"
    ge_build.mkdir(parents=True)
    (ge_build / "proton").write_text("")
    assert umu.resolve_codename("GE-Proton") == str(ge_build)

    # UMU-Proton build under $UMU_FOLDERS_PATH/umu/compatibilitytools resolves.
    monkeypatch.setattr(host_platform, "is_flatpak", lambda: False)
    umu_folders = tmp_path / "umu-folders"
    monkeypatch.setenv("UMU_FOLDERS_PATH", str(umu_folders))
    umu_build = umu_folders / "umu" / "compatibilitytools" / "UMU-Proton-9.0-4"
    umu_build.mkdir(parents=True)
    (umu_build / "proton").write_text("")
    assert umu.resolve_codename("UMU-Proton") == str(umu_build)


def test_umu_invocation_ignores_umu_folders_path_override(
    tmp_path, monkeypatch, capsys
):
    from core import host_platform

    monkeypatch.setattr(umu, "get_data_dir", lambda: str(tmp_path / "data"))
    monkeypatch.setattr(umu, "locate_umu", lambda: ("/usr/bin/umu-run", "system"))
    prefix = tmp_path / "wine"
    (prefix / "drive_c").mkdir(parents=True)

    # Outside Flatpak without process UMU_FOLDERS_PATH: override removed and logged.
    monkeypatch.setattr(host_platform, "is_flatpak", lambda: False)
    monkeypatch.delenv("UMU_FOLDERS_PATH", raising=False)
    _, env = umu.build_umu_invocation(
        "/games/demo.exe",
        prefix=str(prefix),
        runner="/runner/proton",
        game_id=7,
        environment={"UMU_FOLDERS_PATH": "/x"},
    )
    assert "UMU_FOLDERS_PATH" not in env
    out = capsys.readouterr().out
    assert "Ignoring UMU_FOLDERS_PATH=/x for umu launch" in out

    # Outside Flatpak with process UMU_FOLDERS_PATH: different value replaced and logged.
    monkeypatch.setenv("UMU_FOLDERS_PATH", "/host/umu")
    _, env = umu.build_umu_invocation(
        "/games/demo.exe",
        prefix=str(prefix),
        runner="/runner/proton",
        game_id=7,
        environment={"UMU_FOLDERS_PATH": "/x"},
    )
    assert env["UMU_FOLDERS_PATH"] == "/host/umu"
    assert "Ignoring UMU_FOLDERS_PATH=/x for umu launch" in capsys.readouterr().out

    # Process value outside Flatpak is kept with no log line.
    _, env = umu.build_umu_invocation(
        "/games/demo.exe",
        prefix=str(prefix),
        runner="/runner/proton",
        game_id=7,
        environment={"UMU_FOLDERS_PATH": "/host/umu"},
    )
    assert env["UMU_FOLDERS_PATH"] == "/host/umu"
    assert "Ignoring" not in capsys.readouterr().out

    # Inside Flatpak: kept value is none, even if process env sets UMU_FOLDERS_PATH.
    monkeypatch.setattr(host_platform, "is_flatpak", lambda: True)
    _, env = umu.build_umu_invocation(
        "/games/demo.exe",
        prefix=str(prefix),
        runner="/runner/proton",
        game_id=7,
        environment={"UMU_FOLDERS_PATH": "/x"},
    )
    assert "UMU_FOLDERS_PATH" not in env
    assert "Ignoring UMU_FOLDERS_PATH=/x for umu launch" in capsys.readouterr().out

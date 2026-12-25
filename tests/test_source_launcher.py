# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
BASH = shutil.which("bash")


def test_source_launcher_venv_is_gitignored():
    ignored = (REPOSITORY_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()

    assert "venv/" in ignored


def test_source_launcher_installs_frontend_from_the_lockfile():
    script = (REPOSITORY_ROOT / "wlib.sh").read_text(encoding="utf-8")

    assert "npm ci" in script
    assert "npm install" not in script


@pytest.mark.skipif(sys.platform == "win32" or BASH is None, reason="bash launcher")
@pytest.mark.parametrize(
    ("data_dir_value", "expected_base"),
    [
        ("~/wlib-data", "home"),
        ("relative-wlib-data", "cwd"),
    ],
)
def test_packaged_launcher_resolves_data_dir_like_python(
    tmp_path, data_dir_value, expected_base
):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    shutil.copy2(REPOSITORY_ROOT / "packaging" / "wlib-launcher", app_dir / "wlib")
    fake_binary = app_dir / "wlib-bin"
    # Records the data directory the app process receives, from the app dir.
    fake_binary.write_text(
        '#!/bin/sh\nprintf %s "$WLIB_DATA_DIR" > seen-data-dir\n', encoding="utf-8"
    )
    fake_binary.chmod(0o755)

    cwd = tmp_path / "cwd"
    cwd.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "WLIB_DATA_DIR": data_dir_value,
        "WLIB_LAUNCHER_NAME": "test",
    }

    result = subprocess.run(
        [str(app_dir / "wlib")],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    base = home if expected_base == "home" else cwd
    relative = data_dir_value.removeprefix("~/")
    assert (base / relative / "wlib-launch.log").is_file()
    seen = (app_dir / "seen-data-dir").read_text(encoding="utf-8")
    assert seen == str(base / relative)
    assert not (cwd / "~").exists()
    assert not (app_dir / "relative-wlib-data").exists()


@pytest.mark.skipif(sys.platform == "win32" or BASH is None, reason="bash launcher")
def test_wlib_sh_installs_the_pyproject_dependencies(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    shutil.copy2(REPOSITORY_ROOT / "wlib.sh", project / "wlib.sh")
    shutil.copy2(REPOSITORY_ROOT / "pyproject.toml", project / "pyproject.toml")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("dirname", "mkdir"):
        executable = shutil.which(tool)
        assert executable is not None
        (bin_dir / tool).symlink_to(executable)
    (bin_dir / "python3").symlink_to(sys.executable)

    # An existing venv whose pip records the requirements and then fails, so
    # the launcher stops before it builds the frontend or starts the app.
    venv_bin = project / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    (venv_bin / "activate").write_text(f'PATH="{venv_bin}:$PATH"\n', encoding="utf-8")
    (venv_bin / "python").symlink_to(sys.executable)
    fake_pip = venv_bin / "pip"
    fake_pip.write_text(
        "#!/bin/sh\n"
        'while [ "$#" -gt 0 ]; do\n'
        f'  if [ "$1" = -r ]; then "{sys.executable}" -c '
        f"'import shutil, sys; shutil.copy(sys.argv[1], sys.argv[2])' \"$2\" "
        f'"{project / "seen-requirements.txt"}"; exit 1; fi\n'
        "  shift\n"
        "done\n",
        encoding="utf-8",
    )
    fake_pip.chmod(0o755)

    result = subprocess.run(
        [BASH, str(project / "wlib.sh")],
        cwd=project,
        env={"PATH": str(bin_dir), "HOME": str(tmp_path / "home")},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode != 0, result.stdout + result.stderr
    assert "Failed to install Python dependencies" in result.stdout
    seen = (project / "seen-requirements.txt").read_text(encoding="utf-8").splitlines()
    wanted = tomllib.loads((project / "pyproject.toml").read_text(encoding="utf-8"))
    pins = [r for r in wanted["project"]["dependencies"] if r.startswith("PyQt6==")]
    assert len(pins) == 1
    assert pins[0] in seen
    assert "Pillow>=10.0.0; sys_platform == 'win32'" in seen
    assert not any(line.startswith(("basedpyright", "pytest", "ruff")) for line in seen)


@pytest.mark.skipif(sys.platform == "win32" or BASH is None, reason="bash launcher")
def test_wlib_sh_rejects_python_older_than_312(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    shutil.copy2(REPOSITORY_ROOT / "wlib.sh", project / "wlib.sh")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("dirname", "mkdir"):
        executable = shutil.which(tool)
        assert executable is not None
        (bin_dir / tool).symlink_to(executable)

    # This is what an unsupported interpreter looks like to the version probe.
    fake_python = bin_dir / "python3"
    fake_python.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    fake_python.chmod(0o755)

    env = {
        "PATH": str(bin_dir),
        "HOME": str(tmp_path / "home"),
    }
    result = subprocess.run(
        [BASH, str(project / "wlib.sh")],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert "3.12" in output
    assert "Using Python" not in output
    assert not (project / "venv").exists()
    assert not (project / ".venv").exists()


@pytest.mark.skipif(sys.platform == "win32" or BASH is None, reason="bash launcher")
def test_packaged_launcher_passes_sigterm_to_the_app(tmp_path):
    import signal
    import time

    app_dir = tmp_path / "app"
    app_dir.mkdir()
    shutil.copy2(REPOSITORY_ROOT / "packaging" / "wlib-launcher", app_dir / "wlib")
    fake_binary = app_dir / "wlib-bin"
    # Stands in for wLib: on SIGTERM it records a clean shutdown and exits 0.
    fake_binary.write_text(
        "#!/bin/sh\n"
        "trap 'echo closed > closed; exit 0' TERM\n"
        "echo started > started\n"
        "while :; do sleep 0.1; done\n",
        encoding="utf-8",
    )
    fake_binary.chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "WLIB_DATA_DIR": str(tmp_path / "data"),
        "WLIB_LAUNCHER_NAME": "test",
    }
    process = subprocess.Popen([str(app_dir / "wlib")], cwd=tmp_path, env=env)
    deadline = time.monotonic() + 20
    while not (app_dir / "started").exists():
        assert time.monotonic() < deadline, "the app never started"
        time.sleep(0.05)
    process.send_signal(signal.SIGTERM)
    assert process.wait(timeout=20) == 0
    assert (app_dir / "closed").read_text().strip() == "closed"
    log = (tmp_path / "data" / "wlib-launch.log").read_text(encoding="utf-8")
    assert "exit_code=0" in log


def _launcher_with_stub(tmp_path: Path, stub: str) -> tuple[Path, Path, dict[str, str]]:
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    shutil.copy2(REPOSITORY_ROOT / "packaging" / "wlib-launcher", app_dir / "wlib")
    fake_binary = app_dir / "wlib-bin"
    fake_binary.write_text(stub, encoding="utf-8")
    fake_binary.chmod(0o755)
    data_dir = tmp_path / "data"
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "WLIB_DATA_DIR": str(data_dir),
        "WLIB_LAUNCHER_NAME": "test",
    }
    return app_dir, data_dir, env


@pytest.mark.skipif(sys.platform == "win32" or BASH is None, reason="bash launcher")
def test_packaged_launcher_leaves_the_crash_guard_to_wlib(tmp_path):
    # An error exit after the window closed (or before it opened) is not a GPU
    # crash: the launcher writes no guard, so the next start keeps the GPU.
    app_dir, data_dir, env = _launcher_with_stub(
        tmp_path, '#!/bin/sh\nls -a "$WLIB_DATA_DIR" > seen-files\nexit 3\n'
    )

    result = subprocess.run(
        [str(app_dir / "wlib")], env=env, capture_output=True, text=True, timeout=30
    )

    assert result.returncode == 3
    assert ".gpu_crash_guard" not in (app_dir / "seen-files").read_text(
        encoding="utf-8"
    )
    assert not (data_dir / ".gpu_crash_guard").exists()
    log = (data_dir / "wlib-launch.log").read_text(encoding="utf-8")
    assert "gpu_detection_reason=" in log
    assert "gpu_detection_reason=uninitialized" not in log
    assert "exit_code=3" in log
    assert "crash_guard" not in log


@pytest.mark.skipif(sys.platform == "win32" or BASH is None, reason="bash launcher")
def test_packaged_launcher_passes_its_software_reason_to_wlib(tmp_path):
    app_dir, data_dir, env = _launcher_with_stub(
        tmp_path,
        "#!/bin/sh\n"
        'printf "%s|%s|%s" "$QT_QUICK_BACKEND" "$WLIB_GPU_REASON" "$WLIB_OWNED_ENV"'
        " > seen-env\n",
    )
    env["LIBGL_ALWAYS_SOFTWARE"] = "1"

    result = subprocess.run(
        [str(app_dir / "wlib")], env=env, capture_output=True, text=True, timeout=30
    )

    assert result.returncode == 0, result.stdout + result.stderr
    backend, reason, owned = (
        (app_dir / "seen-env").read_text(encoding="utf-8").split("|")
    )
    assert backend == "software"
    assert reason == "env:LIBGL_ALWAYS_SOFTWARE"
    assert {"QT_QUICK_BACKEND", "WLIB_GPU_REASON"} <= set(owned.split(","))
    log = (data_dir / "wlib-launch.log").read_text(encoding="utf-8")
    assert "gpu_detection_reason=env:LIBGL_ALWAYS_SOFTWARE" in log
    assert not (data_dir / ".gpu_crash_guard").exists()


@pytest.mark.skipif(sys.platform == "win32" or BASH is None, reason="bash launcher")
def test_packaged_launcher_keeps_an_old_guard_for_wlib(tmp_path):
    # A guard from an older launcher's crash stays for wLib to read.
    app_dir, data_dir, env = _launcher_with_stub(tmp_path, "#!/bin/sh\nexit 0\n")
    data_dir.mkdir()
    (data_dir / ".gpu_crash_guard").write_text("1234\n", encoding="utf-8")

    result = subprocess.run(
        [str(app_dir / "wlib")], env=env, capture_output=True, text=True, timeout=30
    )

    assert result.returncode == 0
    assert (data_dir / ".gpu_crash_guard").read_text(encoding="utf-8") == "1234\n"


@pytest.mark.skipif(sys.platform == "win32" or BASH is None, reason="bash launcher")
@pytest.mark.parametrize("inherited", ["other-wlib", "user"])
def test_packaged_launcher_ignores_the_ca_bundle_of_another_wlib(tmp_path, inherited):
    app_dir = tmp_path / "new"
    own = app_dir / "_internal" / "certifi" / "cacert.pem"
    old = tmp_path / ".mount_old" / "_internal" / "certifi" / "cacert.pem"
    user = tmp_path / "corporate-ca.pem"
    for path in (own, old, user):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("certificate", encoding="utf-8")
    shutil.copy2(REPOSITORY_ROOT / "packaging" / "wlib-launcher", app_dir / "wlib")
    fake_binary = app_dir / "wlib-bin"
    fake_binary.write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$SSL_CERT_FILE" "$REQUESTS_CA_BUNDLE" "$CURL_CA_BUNDLE"'
        " > seen-ca\n",
        encoding="utf-8",
    )
    fake_binary.chmod(0o755)
    value = str(old if inherited == "other-wlib" else user)

    result = subprocess.run(
        [str(app_dir / "wlib")],
        env={
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(tmp_path),
            "WLIB_DATA_DIR": str(tmp_path / "data"),
            "SSL_CERT_FILE": value,
            "REQUESTS_CA_BUNDLE": value,
            "CURL_CA_BUNDLE": value,
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    expected = str(own if inherited == "other-wlib" else user)
    seen = (app_dir / "seen-ca").read_text(encoding="utf-8").splitlines()
    assert seen == [expected] * 3


# ── Default folder and the user's own folder ─────────────────────────────

SHOW_ENV = (
    "#!/bin/sh\n"
    'printf "%s|%s" "${WLIB_DEFAULT_DATA_DIR-unset}" "${WLIB_DATA_DIR-unset}"'
    ' > "$SEEN"\n'
)


def _run_launcher(
    kind: str, tmp_path: Path, extra: dict[str, str]
) -> tuple[Path, list[str]]:
    """Run a real launcher with a stub app; returns HOME and what the app saw."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    app = tmp_path / "app"
    app.mkdir()
    seen = tmp_path / "seen"
    if kind == "source":
        shutil.copy2(REPOSITORY_ROOT / "wlib.sh", app / "wlib.sh")
        _ = (app / "main.py").write_text("", encoding="utf-8")
        (app / "ui" / "dist").mkdir(parents=True)
        _ = (app / "ui" / "dist" / "index.html").write_text("x", encoding="utf-8")
        # A finished environment, so the script installs nothing.
        python = app / "venv" / "bin" / "python"
        python.parent.mkdir(parents=True)
        _ = (python.parent / "activate").write_text(
            f'PATH="{python.parent}:$PATH"\n', encoding="utf-8"
        )
        (app / "venv" / ".deps_installed").touch()
        _ = python.write_text(SHOW_ENV, encoding="utf-8")
        python.chmod(0o755)
        command = [str(BASH), str(app / "wlib.sh")]
    else:
        shutil.copy2(REPOSITORY_ROOT / "packaging" / "wlib-launcher", app / "wlib")
        binary = app / "wlib-bin"
        _ = binary.write_text(SHOW_ENV, encoding="utf-8")
        binary.chmod(0o755)
        command = [str(app / "wlib")]
    result = subprocess.run(
        command,
        cwd=tmp_path,
        env={
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(home),
            "SEEN": str(seen),
            "WLIB_LAUNCHER_NAME": "test",
            **extra,
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert seen.is_file(), result.stdout + result.stderr
    return home, seen.read_text(encoding="utf-8").split("|")


launchers = pytest.mark.parametrize("kind", ["packaged", "source"])
bash_only = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None, reason="bash launcher"
)


@bash_only
@launchers
@pytest.mark.parametrize("folder", ["home", "xdg", "legacy"])
def test_launcher_names_the_default_folder_and_sets_no_override(
    tmp_path: Path, kind: str, folder: str
) -> None:
    home, xdg = tmp_path / "home", tmp_path / "xdg"
    legacy = home / ".local" / "share" / "wLib"
    if folder == "legacy":
        legacy.mkdir(parents=True)
    extra = {} if folder == "home" else {"XDG_DATA_HOME": str(xdg)}
    _, seen = _run_launcher(kind, tmp_path, extra)
    assert seen == [str(xdg / "wLib" if folder == "xdg" else legacy), "unset"]


@bash_only
@launchers
@pytest.mark.parametrize("value", ["~/mine", "relative/mine", "/absolute"])
def test_launcher_passes_the_users_own_folder(
    tmp_path: Path, kind: str, value: str
) -> None:
    if value == "/absolute":
        value = str(tmp_path / "absolute")
    home, seen = _run_launcher(kind, tmp_path, {"WLIB_DATA_DIR": value})
    expected = {
        "~/mine": str(home / "mine"),
        # The source launcher leaves this to get_data_dir(), as before.
        "relative/mine": value
        if kind == "source"
        else str(tmp_path / "relative" / "mine"),
    }.get(value, value)
    assert seen == [str(home / ".local/share/wLib"), expected]


@bash_only
@launchers
def test_launcher_with_the_value_of_an_old_launcher(tmp_path: Path, kind: str) -> None:
    """A wLib before the data folder setting exported the default folder. The
    new one gets it when the old one starts it, for example after an update."""
    from core import data_folder as df
    from core import host_platform as hp

    default = tmp_path / "home" / ".local" / "share" / "wLib"
    _, seen = _run_launcher(kind, tmp_path, {"WLIB_DATA_DIR": str(default)})
    assert seen == [str(default), str(default)]
    chosen = tmp_path / "drive"
    chosen.mkdir()
    (chosen / "wlib.db").touch()
    df.forget_choices()
    df.write_choice(str(default), str(chosen))
    environ = {"WLIB_DEFAULT_DATA_DIR": seen[0], "WLIB_DATA_DIR": seen[1]}
    assert hp.get_data_dir(environ=environ) == str(chosen)
    df.forget_choices()


@bash_only
@launchers
def test_launcher_makes_nothing_in_a_chosen_folder(tmp_path: Path, kind: str) -> None:
    default = tmp_path / "home" / ".local" / "share" / "wLib"
    default.mkdir(parents=True)
    missing = tmp_path / "drive" / "wLib"
    _ = (default / "data-location.json").write_text(
        f'{{"version": 1, "path": "{missing}"}}', encoding="utf-8"
    )
    _, seen = _run_launcher(kind, tmp_path, {})
    assert seen == [str(default), "unset"]
    assert not missing.parent.exists()

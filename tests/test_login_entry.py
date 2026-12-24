# SPDX-License-Identifier: GPL-3.0-or-later
"""The entry that starts wLib at login (core/login_entry.py)."""

import os
import re
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from core import login_entry as le
from core.api import Api

LINUX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="Linux desktops")
GENERATOR = "/usr/lib/systemd/user-generators/systemd-xdg-autostart-generator"
FLATPAK = ["flatpak", "run", "io.github.kirin_3.wLib"]
NAMES = [
    "wLib.AppImage",
    "with space",
    "quo'te",
    'double"quote',
    "100% %f %%",
    "back\\slash",
    "dollar$HOME`id`",
    "semi;amp&star*?(x)#~",
    "Ünïcode ゲーム",
]


# --- the Linux file ---------------------------------------------------------


@pytest.mark.parametrize("name", NAMES)
def test_every_path_survives_the_file(tmp_path, name):
    argv = [f"/games/{name}/wLib", "--hidden"]
    store = le.AutostartFile(str(tmp_path / "new" / "autostart" / "wlib.desktop"))
    assert store.read() is None
    store.write(argv)
    assert store.read() == le.Entry(tuple(argv))
    assert os.listdir(tmp_path / "new" / "autostart") == ["wlib.desktop"]
    store.remove()
    store.remove()
    assert store.read() is None


def test_the_quoting_of_the_specification():
    assert le.quote_exec(["/a/wLib", "--hidden"]) == "/a/wLib --hidden"
    assert le.quote_exec(["/a b/50%"]) == '"/a b/50%%"'
    # Two levels: Exec= quotes the $, and the file escapes the backslash.
    assert le.quote_exec(["/a$b"]) == '"/a\\\\$b"'
    assert le.quote_exec(["/a\\b"]) == '"/a\\\\\\\\b"'
    # The codes that other programs add go away.
    assert le.split_exec("wlib %U --hidden") == ("wlib", "--hidden")


@pytest.mark.parametrize(
    ("line", "active"),
    [
        ("", True),
        ("Hidden=true", False),
        ("Hidden=false", True),
        ("X-GNOME-Autostart-enabled=false", False),
        ("X-GNOME-Autostart-enabled=true", True),
        ("[Desktop Action x]\nHidden=true", True),
    ],
)
def test_an_entry_that_the_desktop_switched_off(tmp_path, line, active):
    path = tmp_path / "wlib.desktop"
    path.write_text(le.desktop_entry(["/a/wLib", "--hidden"]) + line + "\n")
    entry = le.AutostartFile(str(path)).read()
    assert entry is not None and entry.active is active


@pytest.mark.parametrize("text", ["", "junk", "[Desktop Entry]\nName=x\n", "\x00\xff"])
def test_a_damaged_file_is_no_entry(tmp_path, text):
    path = tmp_path / "wlib.desktop"
    path.write_text(text, encoding="latin-1")
    assert le.AutostartFile(str(path)).read() is None


@LINUX_ONLY
@pytest.mark.skipif(
    shutil.which("desktop-file-validate") is None, reason="desktop-file-utils"
)
@pytest.mark.parametrize("name", NAMES)
def test_the_validator_accepts_the_file(tmp_path, name):
    for argv in ([f"/games/{name}/wLib", "--hidden"], [*FLATPAK, "--hidden"]):
        path = tmp_path / "wlib.desktop"
        le.AutostartFile(str(path)).write(argv)
        done = subprocess.run(
            ["desktop-file-validate", str(path)], capture_output=True, text=True
        )
        assert done.returncode == 0 and "error" not in done.stdout, done.stdout


@LINUX_ONLY
@pytest.mark.skipif(shutil.which("gio") is None, reason="GLib tools")
@pytest.mark.parametrize("name", NAMES)
def test_glib_starts_the_program_of_the_entry(tmp_path, name):
    folder = tmp_path / name
    folder.mkdir()
    program = folder / "wLib start"
    program.write_text('#!/bin/sh\nprintf "%s|" "$0" "$@" > "$(dirname "$0")/ran"\n')
    program.chmod(0o755)
    path = tmp_path / "entry.desktop"
    le.AutostartFile(str(path)).write([str(program), "--hidden"])
    env = {**os.environ, "HOME": str(tmp_path), "DBUS_SESSION_BUS_ADDRESS": ""}
    subprocess.run(["gio", "launch", str(path)], env=env, timeout=20, check=True)
    ran = folder / "ran"
    for _ in range(200):
        if ran.exists() and ran.read_text().endswith("--hidden|"):
            break
        subprocess.run(["sleep", "0.02"])
    assert ran.read_text() == f"{program}|--hidden|"


def _systemd_words(command: str) -> list[str]:
    """By systemd's own rules: \\' is a ', \\303 is a byte, and %% is a %."""

    def plain(word: str) -> str:
        raw = re.sub(
            rb"\\([0-7]{3}|.)",
            lambda m: bytes([int(m[1], 8)]) if len(m[1]) == 3 else m[1],
            word.encode(),
        )
        return raw.decode().replace("%%", "%")

    words = re.findall(r'"((?:[^"\\]|\\.)*)"|(\S+)', command)
    return [plain(quoted or bare) for quoted, bare in words]


@LINUX_ONLY
@pytest.mark.skipif(
    not os.path.exists(GENERATOR) or shutil.which("systemd-analyze") is None,
    reason="systemd",
)
@pytest.mark.parametrize(
    "name",
    ["wLib-2.0_x86,64+a:b@c=d", *(n for n in NAMES if not set(n) & le._IMPOSSIBLE)],
)
@pytest.mark.parametrize("file", ["wLib", "wLib start"])
def test_systemd_accepts_the_entry(tmp_path, name, file):
    """Plasma and GNOME start the entries this way."""
    folder = tmp_path / name
    folder.mkdir()
    program = folder / file
    program.write_text("#!/bin/sh\n")
    program.chmod(0o755)
    config, out = tmp_path / "config", tmp_path / "out"
    out.mkdir()
    le.AutostartFile(str(config / "autostart" / "wlib.desktop")).write(
        [str(program), "--hidden"]
    )
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "XDG_CONFIG_HOME": str(config),
        "XDG_CONFIG_DIRS": str(tmp_path / "none"),
        "XDG_RUNTIME_DIR": str(tmp_path),
        "XDG_CURRENT_DESKTOP": "KDE",
    }
    subprocess.run([GENERATOR, *[str(out)] * 3], env=env, check=True, timeout=20)
    unit = out / "app-wlib@autostart.service"
    start = next(
        line for line in unit.read_text().splitlines() if line.startswith("ExecStart=")
    )
    words = _systemd_words(start.partition(":")[2])
    assert words[-2:] == [str(program), "--hidden"]
    done = subprocess.run(
        ["systemd-analyze", "--user", "--man=no", "verify", str(unit)],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert "has a bad unit file setting" not in done.stderr, done.stderr
    assert done.returncode == 0, done.stderr


# --- the Windows Run key ----------------------------------------------------


class FakeRegistry:
    def __init__(self):
        self.values = {}

    def read(self, key, name):
        return self.values.get((key, name))

    def write(self, key, name, value):
        self.values[key, name] = value

    def delete(self, key, name):
        self.values.pop((key, name), None)


RUN = (le.RUN_KEY, "wLib")
APPROVED = (le.APPROVED_KEY, "wLib")
EXE = r"C:\Users\Kim Lee\AppData\Local\Programs\wLib\wLib.exe"


def test_the_run_value():
    registry = FakeRegistry()
    store = le.RunKey(registry)
    assert store.read() is None
    store.write([EXE, "--hidden"])
    assert registry.values == {RUN: f'"{EXE}" --hidden'}
    assert store.read() == le.Entry((EXE, "--hidden"))
    # An entry that somebody else wrote.
    registry.values[RUN] = r"C:\wLib\wLib.exe --hidden"
    assert store.read() == le.Entry((r"C:\wLib\wLib.exe", "--hidden"))


@pytest.mark.parametrize(
    ("approved", "active"),
    [
        (b"\x02" + b"\x00" * 11, True),
        (b"\x06" + b"\x00" * 11, True),
        (b"\x03\x00\x00\x00" + b"\x11" * 8, False),
        (b"\x07" + b"\x00" * 11, False),
        (b"", True),
        (None, True),
    ],
)
def test_task_manager(approved, active):
    registry = FakeRegistry()
    store = le.RunKey(registry)
    store.write([EXE, "--hidden"])
    if approved is not None:
        registry.values[APPROVED] = approved
    entry = store.read()
    assert entry is not None and entry.active is active
    # Turning it on again clears what Task Manager stored.
    store.write([EXE, "--hidden"])
    assert store.read().active
    registry.values[APPROVED] = b"\x03"
    store.remove()
    assert registry.values == {}


# --- which command ----------------------------------------------------------


def test_the_command_of_each_install():
    assert le.login_command(["/a/wLib.AppImage"]) == ["/a/wLib.AppImage", "--hidden"]
    assert le.login_command(FLATPAK) == [*FLATPAK, "--hidden"]
    # A run from source.
    assert le.login_command(["/usr/bin/python3", "/src/main.py"]) is None


@LINUX_ONLY
def test_nix_uses_the_link_of_the_profile(tmp_path, monkeypatch):
    """The real store path is always below /nix/store."""
    stores = {}
    for version in ("1", "2"):
        store = tmp_path / f"{version}-wlib"
        for folder in ("bin", "share/wlib"):
            (store / folder).mkdir(parents=True)
            program = store / folder / "wlib"
            program.write_text("#!/bin/sh\n")
            program.chmod(0o755)
        stores[version] = store
    profile = tmp_path / "profile"
    profile.symlink_to(stores["1"])

    def command(version):
        # The launcher puts its own folder first.
        folder = stores[version] / "share" / "wlib"
        path = os.pathsep.join([str(folder), str(profile / "bin")])
        return le._nix_command(str(folder / "wlib"), {"PATH": path})

    assert command("1") == str(profile / "bin" / "wlib")
    # Not the wLib of the profile, such as `nix run`.
    assert command("2") == str(stores["2"] / "share" / "wlib" / "wlib")


# --- the rules --------------------------------------------------------------


class Places:
    """Two copies of wLib and one entry."""

    def __init__(self, tmp_path):
        self.store = le.AutostartFile(str(tmp_path / "autostart" / "wlib.desktop"))
        self.programs = {}
        self.folder = tmp_path

    def program(self, name):
        path = self.folder / name
        path.write_text("")
        return str(path)

    def copy(self, program, reason=""):
        return le.LoginEntry(self.store, [program, "--hidden"], reason)


@pytest.fixture
def places(tmp_path):
    return Places(tmp_path)


def test_turn_on_and_off(places):
    wlib = places.copy(places.program("one"))
    off = le.LoginState(enabled=False, reason="", other_copy=False)
    assert wlib.state() == off
    wlib.turn_on()
    assert wlib.state().enabled
    wlib.turn_off()
    assert wlib.state() == off


def test_two_copies(places):
    one = places.copy(places.program("one"))
    two = places.copy(places.program("two"))
    one.turn_on()
    assert two.state() == le.LoginState(enabled=False, reason="", other_copy=True)
    # Neither a start nor "off" of the second copy touches the entry.
    assert two.follow() is False
    two.turn_off()
    assert one.state().enabled
    two.turn_on()
    assert two.state().enabled and one.state().other_copy


def test_a_moved_program_is_followed(places, capsys):
    old = places.program("old")
    places.copy(old).turn_on()
    os.rename(old, places.folder / "new")
    moved = places.copy(str(places.folder / "new"))
    assert moved.state() == le.LoginState(enabled=False, reason="", other_copy=False)
    assert moved.follow() is True
    assert moved.state().enabled
    assert moved.follow() is False


def test_a_wlib_that_cannot_start_at_login_follows_nothing(places):
    gone = str(places.folder / "gone")
    places.store.write([gone, "--hidden"])
    here = places.copy(places.program("here"), reason="environment")
    assert here.follow() is False
    with pytest.raises(le.LoginEntryError):
        here.turn_on()
    # Its own entry can still be removed.
    places.store.write([str(places.folder / "here"), "--hidden"])
    assert here.state() == le.LoginState(
        enabled=True, reason="environment", other_copy=False
    )
    here.turn_off()
    assert places.store.read() is None


def test_an_entry_that_is_off_stays_off(places):
    program = places.program("one")
    wlib = places.copy(program)
    wlib.turn_on()
    with open(places.store.path, "a") as file:
        file.write("Hidden=true\n")
    assert wlib.state() == le.LoginState(enabled=False, reason="", other_copy=False)
    os.rename(program, places.folder / "moved")
    moved = places.copy(str(places.folder / "moved"))
    assert moved.follow() is False
    assert not places.store.read().active
    moved.turn_on()
    assert moved.state().enabled


def test_an_old_command_of_this_copy_is_renewed(places):
    program = places.program("one")
    places.store.write([program, "--hidden", "--old"])
    wlib = places.copy(program)
    assert wlib.state().enabled
    assert wlib.follow() is True
    assert places.store.read().argv == (program, "--hidden")


def test_an_entry_of_the_user_without_hidden_is_not_changed(places):
    program = places.program("one")
    places.store.write([program])
    wlib = places.copy(program)
    assert wlib.state().enabled
    assert wlib.follow() is False
    assert places.store.read().argv == (program,)


def test_a_write_error_is_told(places, monkeypatch):
    wlib = places.copy(places.program("one"))
    monkeypatch.setattr(os, "replace", lambda *_a: (_ for _ in ()).throw(OSError("no")))
    with pytest.raises(le.LoginEntryError, match="Could not write"):
        wlib.turn_on()
    assert os.listdir(places.folder / "autostart") == []


def test_unknown_means_the_other_copy_is_there(monkeypatch):
    """In the sandbox a missing path can still be on the host."""
    answers = []

    def run(argv, **_options):
        answers.append(argv)
        if code is None:
            raise subprocess.TimeoutExpired(argv, 10)
        return SimpleNamespace(returncode=code)

    monkeypatch.setattr(le.subprocess, "run", run)
    monkeypatch.setattr(le, "is_flatpak", lambda: True)
    gone = le.Entry((os.path.abspath("/opt/wlib-gone/wlib"), "--hidden"))
    for code, exists in ((0, True), (1, False), (127, True), (None, True)):  # noqa: B007
        assert le.program_exists(gone) is exists
    monkeypatch.setattr(le, "is_flatpak", lambda: False)
    asked = len(answers)
    assert le.program_exists(gone) is False
    assert len(answers) == asked


def test_the_flatpak_next_to_another_copy(monkeypatch, places):
    places.store.write([*FLATPAK, "--hidden"])
    other = places.copy(places.program("one"))
    code = 0
    monkeypatch.setattr(le.shutil, "which", lambda *_a, **_k: "/usr/bin/flatpak")
    monkeypatch.setattr(
        le.subprocess, "run", lambda *_a, **_k: SimpleNamespace(returncode=code)
    )
    assert other.state().other_copy and not other.follow()
    code = 1  # uninstalled
    assert not other.state().other_copy
    assert other.follow()


# --- this wLib, and the bridge ----------------------------------------------


@pytest.fixture
def installed(places, monkeypatch):
    """An installed wLib with a tray."""
    program = places.program("wLib")
    monkeypatch.setattr(le, "start_command", lambda: [program])
    monkeypatch.setattr(le, "_own_store", lambda: places.store)
    monkeypatch.setattr(le, "data_dir_override", lambda: "")
    api = Api()
    monkeypatch.setattr(api._background, "tray_available", lambda: True)
    return api, places, program


def test_the_switch(installed):
    api, places, program = installed
    off = {
        "success": True,
        "enabled": False,
        "reason": "",
        "other_copy": False,
        "tray_available": True,
    }
    assert api.get_login_entry() == off
    assert api.set_login_entry(True) == {**off, "enabled": True}
    assert places.store.read().argv == (program, "--hidden")
    os.remove(places.store.path)  # in the settings of the desktop
    assert api.get_login_entry() == off
    assert api.set_login_entry("yes")["success"] is False


def test_no_tray(installed, monkeypatch):
    api, places, _program = installed
    assert api.set_login_entry(True)["enabled"] is True
    monkeypatch.setattr(api._background, "tray_available", lambda: False)
    state = api.get_login_entry()
    assert state["reason"] == "tray" and state["enabled"] is True
    assert api.set_login_entry(False)["enabled"] is False
    assert api.set_login_entry(True) == {
        "success": False,
        "error": "This desktop has no tray",
    }
    assert places.store.read() is None


def test_a_run_from_source_and_a_data_folder_of_the_environment(installed, monkeypatch):
    api, places, _program = installed
    if sys.platform != "win32":
        monkeypatch.setattr(le, "start_command", lambda: ["/games/$x/wLib"])
        assert api.get_login_entry()["reason"] == "path"
    monkeypatch.setattr(le, "data_dir_override", lambda: "/data")
    assert api.get_login_entry()["reason"] == "environment"
    assert api.set_login_entry(True)["success"] is False
    monkeypatch.setattr(le, "start_command", lambda: ["/usr/bin/python3", "/s/main.py"])
    assert api.get_login_entry()["reason"] == "source"
    assert api.set_login_entry(True)["success"] is False
    assert places.store.read() is None


def test_the_uninstaller_removes_only_its_own_entry(installed):
    _api, places, program = installed
    places.store.write([places.program("portable"), "--hidden"])
    assert le.remove_own_entry() == 0
    assert places.store.read() is not None
    places.store.write([program, "--hidden"])
    assert le.remove_own_entry() == 0
    assert places.store.read() is None


def test_the_uninstaller_never_fails(monkeypatch):
    def broken():
        raise RuntimeError("no registry")

    monkeypatch.setattr(le, "this_wlib", broken)
    assert le.remove_own_entry() == 0


@LINUX_ONLY
def test_remove_login_entry_loads_neither_qt_nor_the_data_folder(tmp_path):
    """The real program, from source: it owns no entry and touches nothing."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(le.__file__)))
    config = tmp_path / "config"
    store = le.AutostartFile(str(config / "autostart" / le.AUTOSTART_FILE))
    store.write([str(tmp_path / "wLib"), "--hidden"])
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path / "home"),
        "XDG_CONFIG_HOME": str(config),
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "PYTHONPROFILEIMPORTTIME": "1",
    }
    done = subprocess.run(
        [sys.executable, os.path.join(root, "main.py"), "--remove-login-entry"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert store.read() is not None
    assert not (tmp_path / "data").exists() and not (tmp_path / "home").exists()
    for heavy in ("PyQt6", "webview", "core.database"):
        assert heavy not in done.stderr, heavy

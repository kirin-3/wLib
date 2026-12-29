# SPDX-License-Identifier: GPL-3.0-or-later
"""The entry that starts wLib at login, hidden in the tray.

Linux: a file in the autostart folder. Windows: a value of the user's Run key.
The entry in the system is the only record: every read looks at it, so Settings
never shows a state that the system does not have. All kinds of installs share
one entry, so at most one wLib starts.

`main.py --remove-login-entry` runs before Qt and the database: import nothing
heavy here.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol, cast, final

from core.app_update import FLATPAK_APP_ID, start_command
from core.host_platform import (
    data_dir_override,
    host_command,
    host_config_home,
    host_tool_env,
    is_flatpak,
    is_linux,
    is_windows,
)
from core.messages import msg

# Start in the tray, without a window. wLib 2.0.0 and older ignore it.
HIDDEN_ARG = "--hidden"
REMOVE_ARG = "--remove-login-entry"

AUTOSTART_FILE = f"{FLATPAK_APP_ID}.desktop"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
# Task Manager and Windows Settings switch an entry off here.
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
RUN_VALUE = "wLib"

Reason = Literal["", "unsupported", "source", "environment", "path"]


class LoginEntryError(Exception):
    """The entry could not be changed. The message is for the user."""


@dataclass(frozen=True)
class Entry:
    """What the system starts at login."""

    argv: tuple[str, ...]
    # False when the user switched it off in the system's own settings.
    active: bool = True

    @property
    def program(self) -> str:
        return self.argv[0] if self.argv else ""

    @property
    def hidden(self) -> bool:
        """wLib writes only such entries. One without it is the user's own."""
        return HIDDEN_ARG in self.argv


class Store(Protocol):
    """Where the system keeps the entry."""

    def read(self) -> Entry | None: ...

    def write(self, argv: Sequence[str]) -> None: ...

    def remove(self) -> None: ...


# --- the Linux file ---------------------------------------------------------

_RESERVED = set(" \t\n\"'\\><~|&;$*?#()`%")


def quote_exec(argv: Sequence[str]) -> str:
    """The value of an `Exec=` key, by the Desktop Entry Specification."""
    words: list[str] = []
    for argument in argv:
        word = argument.replace("%", "%%")
        if not argument or _RESERVED & set(argument):
            for char in '\\"`$':
                word = word.replace(char, "\\" + char)
            word = f'"{word}"'
        words.append(word)
    return _escape(" ".join(words))


def _escape(value: str) -> str:
    """Escapes of every string value, on top of the ones of `Exec=`."""
    return value.replace("\\", "\\\\")


def _unescape(value: str) -> str:
    codes = {"s": " ", "n": "\n", "t": "\t", "r": "\r", "\\": "\\"}
    out: list[str] = []
    chars = iter(value)
    for char in chars:
        if char == "\\":
            code = next(chars, "")
            char = codes.get(code, "\\" + code)
        out.append(char)
    return "".join(out)


def split_exec(value: str) -> tuple[str, ...]:
    """The arguments of an `Exec=` value; `%` codes of the desktop go away."""
    argv: list[str] = []
    word: list[str] | None = None
    quoted = False
    chars = iter(_unescape(value))
    for char in chars:
        if quoted and char == "\\":
            char = next(chars, "")
        elif char == '"':
            quoted = not quoted
            word = [] if word is None else word
            continue
        elif char in " \t\n" and not quoted:
            if word is not None:
                argv.append("".join(word))
            word = None
            continue
        elif char == "%":
            code = next(chars, "")
            if code != "%":
                continue
        word = [] if word is None else word
        word.append(char)
    if word is not None:
        argv.append("".join(word))
    return tuple(argv)


# systemd, which starts the entries on Plasma and GNOME, refuses a program with
# a quote or a `%` in its path, and GLib does not find one with a `%`. systemd
# 249 (Ubuntu 22.04) also loses the quotes around a program, so it cuts a path
# with a space. As an argument all of them work; `nice` with 0 only starts it.
_STARTER = ("nice", "-n", "0")
_PLAIN_PATH = re.compile(r"[\w/.,:+@=-]*", re.ASCII)
# These do not survive the way through systemd, also not as an argument.
_IMPOSSIBLE = frozenset("\\$`")


def desktop_entry(argv: Sequence[str]) -> str:
    starter = () if _PLAIN_PATH.fullmatch(argv[0]) else _STARTER
    flatpak = list(argv[:3]) == _FLATPAK_COMMAND
    lines = [
        "[Desktop Entry]",  # i18n-ignore: text of a file for the system
        "Type=Application",
        "Name=wLib",
        "Comment=Start wLib in the tray",  # i18n-ignore: text of a file for the system
        f"Exec={quote_exec([*starter, *argv])}",
        # An entry whose program is gone does nothing.
        f"TryExec={_escape(argv[0])}",
        f"Icon={FLATPAK_APP_ID if flatpak else 'wlib'}",
        "Terminal=false",
        "StartupNotify=false",
    ]
    if flatpak:
        lines.append(f"X-Flatpak={FLATPAK_APP_ID}")
    return "\n".join(lines) + "\n"


def _parse_desktop_entry(text: str) -> Entry | None:
    values: dict[str, str] = {}
    group = ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            group = line
        elif group == "[Desktop Entry]" and "=" in line and not line.startswith("#"):
            key, _, value = line.partition("=")
            _ = values.setdefault(key.strip(), value.strip())
    argv = split_exec(values.get("Exec", ""))
    if argv[: len(_STARTER)] == _STARTER:
        argv = argv[len(_STARTER) :]
    if not argv:
        return None
    # GNOME writes the second key, KDE and most others the first.
    off = (
        values.get("Hidden", "").lower() == "true"
        or values.get("X-GNOME-Autostart-enabled", "").lower() == "false"
    )
    return Entry(argv, active=not off)


@final
class AutostartFile:
    def __init__(self, path: str) -> None:
        self.path = path

    def read(self) -> Entry | None:
        try:
            with open(self.path, encoding="utf-8", errors="surrogateescape") as file:
                return _parse_desktop_entry(file.read())
        except FileNotFoundError:
            return None

    def write(self, argv: Sequence[str]) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        # Another program may read the folder at any time.
        temporary = f"{self.path}.{os.getpid()}.tmp"
        try:
            with open(
                temporary, "w", encoding="utf-8", errors="surrogateescape"
            ) as file:
                _ = file.write(desktop_entry(argv))
            os.replace(temporary, self.path)
        except OSError:
            try:
                os.remove(temporary)
            except OSError:
                pass
            raise

    def remove(self) -> None:
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass


# --- the Windows Run key ----------------------------------------------------


class Registry(Protocol):
    """Values below HKEY_CURRENT_USER."""

    def read(self, key: str, name: str) -> object: ...

    def write(self, key: str, name: str, value: str) -> None: ...

    def delete(self, key: str, name: str) -> None: ...


@final
class WindowsRegistry:
    def read(self, key: str, name: str) -> object:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownVariableType]
                return cast(
                    tuple[object, int],
                    winreg.QueryValueEx(handle, name),  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
                )[0]
        except FileNotFoundError:
            return None

    def write(self, key: str, name: str, value: str) -> None:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as handle:  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType, reportUnknownVariableType]
            winreg.SetValueEx(handle, name, 0, winreg.REG_SZ, value)  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]

    def delete(self, key: str, name: str) -> None:
        import winreg

        try:
            with winreg.OpenKey(  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
                winreg.HKEY_CURRENT_USER,  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
                key,
                0,
                winreg.KEY_SET_VALUE,  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
            ) as handle:  # pyright: ignore[reportUnknownVariableType]
                winreg.DeleteValue(handle, name)  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]
        except FileNotFoundError:
            pass


def _split_command_line(line: str) -> tuple[str, ...]:
    """The program and its arguments. wLib's own arguments have no quotes."""
    line = line.strip()
    if line.startswith('"'):
        program, _, rest = line[1:].partition('"')
    else:
        program, _, rest = line.partition(" ")
    return (program, *rest.split()) if program else ()


@final
class RunKey:
    def __init__(self, registry: Registry) -> None:
        self._registry = registry

    def read(self) -> Entry | None:
        value = self._registry.read(RUN_KEY, RUN_VALUE)
        argv = _split_command_line(value) if isinstance(value, str) else ()
        if not argv:
            return None
        # The first byte is even for "on" and odd for "off".
        approved = self._registry.read(APPROVED_KEY, RUN_VALUE)
        off = isinstance(approved, bytes) and bool(approved) and approved[0] % 2 == 1
        return Entry(argv, active=not off)

    def write(self, argv: Sequence[str]) -> None:
        line = " ".join([f'"{argv[0]}"', *argv[1:]])
        self._registry.write(RUN_KEY, RUN_VALUE, line)
        self._registry.delete(APPROVED_KEY, RUN_VALUE)

    def remove(self) -> None:
        self._registry.delete(RUN_KEY, RUN_VALUE)
        self._registry.delete(APPROVED_KEY, RUN_VALUE)


# --- this wLib --------------------------------------------------------------

_FLATPAK_COMMAND = ["flatpak", "run", FLATPAK_APP_ID]


def _nix_command(launcher: str, environ: Mapping[str, str]) -> str:
    """The `wlib` of the user's profile, which stays when an update brings a
    new store path; the launcher itself when that is another wLib."""
    folder = os.path.dirname(launcher)
    # The launcher puts its own folder first.
    folders = [
        path
        for path in str(environ.get("PATH") or "").split(os.pathsep)
        if path and os.path.realpath(path) != os.path.realpath(folder)
    ]
    found = shutil.which("wlib", path=os.pathsep.join(folders))
    # <store path>/bin/wlib starts <store path>/share/wlib/wlib.
    if found and os.path.realpath(found) == os.path.join(
        os.path.dirname(os.path.dirname(os.path.realpath(folder))), "bin", "wlib"
    ):
        return found
    return launcher


def login_command(
    command: Sequence[str], environ: Mapping[str, str] | None = None
) -> list[str] | None:
    """The command of the entry from `start_command()`, or None for a run from
    source."""
    if not command or len(command) == 2:
        return None
    program = command[0]
    if len(command) == 1 and program.startswith("/nix/store/"):
        program = _nix_command(program, os.environ if environ is None else environ)
    return [program, *command[1:], HIDDEN_ARG]


def _host_has(argv: Sequence[str]) -> bool:
    """Whether a check on the host succeeds. No answer counts as yes: an entry
    is only taken from a program that is gone for sure."""
    try:
        done = subprocess.run(
            host_command(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            env=host_tool_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return True
    return done.returncode != 1


def program_exists(entry: Entry) -> bool:
    """Whether the program that the entry starts is still there."""
    if list(entry.argv[:3]) == _FLATPAK_COMMAND:
        if is_flatpak():
            return True
        return shutil.which("flatpak") is not None and _host_has(
            ["flatpak", "info", FLATPAK_APP_ID]
        )
    if not os.path.isabs(entry.program):
        # A name that the system finds through PATH: the user's own entry.
        return True
    if os.path.lexists(entry.program):
        return os.path.exists(entry.program)
    # The sandbox hides /usr of the host.
    return is_flatpak() and _host_has(["test", "-e", entry.program])


def _same_program(left: Sequence[str], right: Sequence[str]) -> bool:
    if list(left[:3]) == _FLATPAK_COMMAND or list(right[:3]) == _FLATPAK_COMMAND:
        return list(left[:3]) == list(right[:3])
    if not left or not right:
        return False
    if os.path.normcase(left[0]) == os.path.normcase(right[0]):
        return True
    try:
        return os.path.samefile(left[0], right[0])
    except OSError:
        return False


@dataclass(frozen=True)
class LoginState:
    enabled: bool
    # Why this wLib cannot be started at login; "" when it can. The tray is
    # not looked at here.
    reason: Reason
    # Another wLib starts at login.
    other_copy: bool


@final
class LoginEntry:
    def __init__(
        self,
        store: Store | None,
        command: Sequence[str] | None,
        reason: Reason = "",
        *,
        exists: Callable[[Entry], bool] = program_exists,
    ) -> None:
        self._store = store
        self._command = list(command) if command else None
        self._reason: Reason = reason
        self._exists = exists

    def _read(self) -> Entry | None:
        if self._store is None:
            return None
        try:
            return self._store.read()
        except OSError as exc:
            print(f"[wLib] Could not read the login entry: {exc}")
            return None

    def _mine(self, entry: Entry) -> bool:
        return self._command is not None and _same_program(entry.argv, self._command)

    def state(self) -> LoginState:
        entry = self._read()
        mine = entry is not None and self._mine(entry)
        on = entry is not None and entry.active
        return LoginState(
            enabled=on and mine,
            reason=self._reason,
            other_copy=entry is not None and on and not mine and self._exists(entry),
        )

    def turn_on(self) -> None:
        """Also takes over the entry of another copy."""
        if self._store is None or self._command is None or self._reason:
            raise LoginEntryError(msg("settings.message.wlib_cannot_start_at_login"))
        try:
            self._store.write(self._command)
        except OSError as exc:
            raise LoginEntryError(
                msg("settings.message.could_not_write_login_entry", reason=exc)
            ) from exc

    def turn_off(self) -> None:
        """Remove the entry of this copy; another one stays."""
        entry = self._read()
        if self._store is None or entry is None or not self._mine(entry):
            return
        try:
            self._store.remove()
        except OSError as exc:
            raise LoginEntryError(
                msg("settings.message.could_not_remove_login_entry", reason=exc)
            ) from exc

    def follow(self) -> bool:
        """At each start: point the entry to this wLib when its program is gone
        (a moved AppImage or folder), and renew an old command of this wLib.
        True when it was written."""
        if self._store is None or self._command is None or self._reason:
            return False
        entry = self._read()
        if (
            entry is None
            or not entry.active
            or not entry.hidden
            or list(entry.argv) == self._command
        ):
            return False
        if not self._mine(entry) and self._exists(entry):
            return False
        try:
            self._store.write(self._command)
        except OSError as exc:
            print(f"[wLib] Could not renew the login entry: {exc}")
            return False
        print("[wLib] The login entry now starts this wLib.")
        return True


def _own_store() -> Store | None:
    if is_windows():
        return RunKey(WindowsRegistry())
    if is_linux():
        return AutostartFile(
            os.path.join(host_config_home(), "autostart", AUTOSTART_FILE)
        )
    return None


def this_wlib() -> LoginEntry:
    store = _own_store()
    command = login_command(start_command())
    reason: Reason = ""
    if store is None:
        reason = "unsupported"
    elif command is None:
        reason = "source"
    elif data_dir_override():
        # A start at login has no such variable and would open another library.
        reason = "environment"
    elif not is_windows() and any(
        char in _IMPOSSIBLE or ord(char) < 32 for char in command[0]
    ):
        reason = "path"
    return LoginEntry(store, command, reason)


def remove_own_entry() -> int:
    """`--remove-login-entry`: the Windows uninstaller runs it before the files
    go. Never fails: an uninstall must not stop for it."""
    try:
        this_wlib().turn_off()
    except Exception as exc:
        print(f"[wLib] {exc}", file=sys.stderr)
    return 0

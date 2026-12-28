# SPDX-License-Identifier: GPL-3.0-or-later
"""Installed web browser discovery, default browser lookup and launch argv."""

from __future__ import annotations

import importlib
import os
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, cast

from core.host_platform import (
    host_command,
    host_open_env,
    is_flatpak,
    is_linux,
    is_windows,
)
from core.messages import msg

CACHE_TTL_SECONDS = 30.0

_PRIVATE_ACTION_NAMES: tuple[str, ...] = (
    "new-private-window",
    "new-incognito-window",
    "private-window",
)

_GECKO_PRIVATE_BASENAMES = frozenset(
    {"firefox", "librewolf", "zen", "zen-bin", "waterfox", "floorp"}
)
_CHROMIUM_INCOGNITO_PREFIXES = (
    "google-chrome",
    "chromium",
    "brave",
    "vivaldi",
)
_URL_FIELD_CODES = frozenset({"%u", "%U", "%f", "%F"})
_REMOVED_FIELD_CODES = frozenset({"%i", "%c", "%k"})
_FLATPAK_MARKERS = frozenset({"@@u", "@@"})
_PRIVATE_INSERT_STOP_TOKENS = _URL_FIELD_CODES | _FLATPAK_MARKERS

_START_MENU_INTERNET_KEY = r"SOFTWARE\Clients\StartMenuInternet"
# Windows 11 still registers Internet Explorer, but iexplore.exe opens no
# usable browser there, so it is never offered.
_IGNORED_START_MENU_KEYS = frozenset({"iexplore.exe"})
_HTTPS_USER_CHOICE_KEY = (
    r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"
)

_cache_lock = threading.Lock()
_cached_browsers: list[BrowserInfo] | None = None
_cached_at: float = float("-inf")
_cached_host_xdg_data_dirs: str | None = None
_host_xdg_data_dirs_loaded = False


@dataclass(frozen=True)
class BrowserInfo:
    """One installed web browser and its launch command templates."""

    id: str
    name: str
    command: tuple[str, ...]
    private_command: tuple[str, ...] | None = None

    @property
    def supports_private(self) -> bool:
        return self.private_command is not None


class RegistryReader(Protocol):
    """Read-only view of the Windows registry for browser discovery."""

    def enum_subkeys(self, hive: str, subkey: str) -> Sequence[str]: ...

    def get_value(self, hive: str, subkey: str, name: str = "") -> str | None: ...


def clear_cache() -> None:
    """Clear the cached browser list and host XDG data dirs (used by tests)."""
    global _cached_browsers, _cached_at, _cached_host_xdg_data_dirs
    global _host_xdg_data_dirs_loaded
    with _cache_lock:
        _cached_browsers = None
        _cached_at = float("-inf")
        _cached_host_xdg_data_dirs = None
        _host_xdg_data_dirs_loaded = False


def parse_desktop_exec(exec_line: str) -> tuple[str, ...]:
    """Split a Desktop Entry ``Exec`` value into argv template tokens.

    Follows the Desktop Entry specification quoting rules (double quotes and
    backslash escapes) and handles desktop string escapes such as ``\\s``.
    Field codes remain in the returned template so ``browser_argv()`` can
    expand them for a specific URL.
    """
    tokens: list[str] = []
    current: list[str] = []
    in_quote = False
    in_token = False
    i = 0
    length = len(exec_line)

    while i < length:
        ch = exec_line[i]
        if not in_quote:
            if ch in (" ", "\t", "\r", "\n"):
                if in_token:
                    tokens.append("".join(current))
                    current = []
                    in_token = False
                i += 1
                continue
            if ch == '"':
                in_quote = True
                in_token = True
                i += 1
                continue
            if ch == "\\" and i + 1 < length:
                nxt = exec_line[i + 1]
                if nxt == "s":
                    current.append(" ")
                elif nxt == "n":
                    current.append("\n")
                elif nxt == "t":
                    current.append("\t")
                elif nxt == "r":
                    current.append("\r")
                elif nxt == "\\":
                    current.append("\\")
                else:
                    current.append(nxt)
                in_token = True
                i += 2
                continue
            current.append(ch)
            in_token = True
            i += 1
            continue

        # Inside double quotes
        if ch == '"':
            in_quote = False
            i += 1
            continue
        if ch == "\\" and i + 1 < length:
            nxt = exec_line[i + 1]
            if (
                nxt == "\\"
                and i + 2 < length
                and exec_line[i + 2] in ('"', "`", "$", "\\")
            ):
                current.append(exec_line[i + 2])
                i += 3
                continue
            if nxt == "s":
                current.append(" ")
            elif nxt == "n":
                current.append("\n")
            elif nxt == "t":
                current.append("\t")
            elif nxt == "r":
                current.append("\r")
            elif nxt in ('"', "`", "$", "\\"):
                current.append(nxt)
            else:
                current.append("\\")
                current.append(nxt)
            i += 2
            continue
        current.append(ch)
        i += 1

    if in_token:
        tokens.append("".join(current))
    return tuple(tokens)


def browser_argv(browser: BrowserInfo, url: str, private: bool = False) -> list[str]:
    """Build the launch argv for ``browser`` opening ``url``.

    Expands Desktop Entry field codes (``%u``/``%U``/``%f``/``%F`` -> ``url``,
    removes ``%i``/``%c``/``%k`` and Flatpak ``@@u``/``@@`` markers, turns
    ``%%`` into ``%``). Appends ``url`` at the end when the template has no
    URL field code. The URL stays a single argv element.
    """
    template = browser.private_command if private else browser.command
    if not template:
        if private:
            raise ValueError(
                msg(
                    "internal.browsers.has_no_private_window_command", name=browser.name
                )
            )
        raise ValueError(
            msg("internal.browsers.has_no_launch_command", name=browser.name)
        )

    argv: list[str] = []
    url_inserted = False

    for token in template:
        if token in _FLATPAK_MARKERS or token in _REMOVED_FIELD_CODES:
            continue
        if token in _URL_FIELD_CODES:
            argv.append(url)
            url_inserted = True
            continue
        if "%" not in token:
            argv.append(token)
            continue

        out: list[str] = []
        removed_code = False
        i = 0
        length = len(token)
        while i < length:
            ch = token[i]
            if ch == "%" and i + 1 < length:
                code = token[i + 1]
                if code == "%":
                    out.append("%")
                    i += 2
                    continue
                if code in ("u", "U", "f", "F"):
                    out.append(url)
                    url_inserted = True
                    i += 2
                    continue
                if code in ("i", "c", "k"):
                    removed_code = True
                    i += 2
                    continue
            out.append(ch)
            i += 1
        expanded = "".join(out)
        if expanded or not removed_code:
            argv.append(expanded)

    if not url_inserted:
        argv.append(url)
    return argv


def _path_basename(token: str) -> str:
    """Basename of a Linux or Windows path token."""
    normalized = token.replace("\\", "/").rstrip("/")
    if not normalized:
        return ""
    return normalized.rsplit("/", 1)[-1]


def _command_executable_basename(command: Sequence[str]) -> str:
    """Return the normalized executable basename for private-flag lookup."""
    i = 0
    length = len(command)
    while i < length:
        token = command[i]
        base = _path_basename(token).lower()
        if base == "env":
            i += 1
            while i < length:
                part = command[i]
                if part == "--":
                    i += 1
                    break
                if part in ("-u", "--unset", "-C", "--chdir", "-S", "--split-string"):
                    i += 2
                    continue
                if part.startswith("-"):
                    i += 1
                    continue
                if "=" in part and not part.startswith(("/", "./", "../")):
                    i += 1
                    continue
                break
            continue

        if base == "flatpak":
            for part in command[i + 1 :]:
                if part.startswith("--command="):
                    cmd_val = part.split("=", 1)[1].strip()
                    if cmd_val:
                        base = _path_basename(cmd_val).lower()
                        break
            break

        break

    else:
        return ""

    if base.endswith(".exe"):
        base = base[:-4]
    return base


def private_flag_for_executable(executable_or_basename: str) -> str | None:
    """Look up the private-window CLI flag by executable basename (design D4)."""
    base = _path_basename(executable_or_basename).lower()
    if base.endswith(".exe"):
        base = base[:-4]
    if not base:
        return None
    if base in _GECKO_PRIVATE_BASENAMES:
        return "--private-window"
    if base == "chrome" or base.startswith(_CHROMIUM_INCOGNITO_PREFIXES):
        return "--incognito"
    if base == "msedge" or base.startswith("microsoft-edge"):
        return "--inprivate"
    if base.startswith("opera"):
        return "--private"
    return None


def _private_command_from_flag_table(
    command: tuple[str, ...],
) -> tuple[str, ...] | None:
    flag = private_flag_for_executable(_command_executable_basename(command))
    if flag is None:
        return None
    insert_at = len(command)
    for idx, token in enumerate(command):
        if token in _PRIVATE_INSERT_STOP_TOKENS or any(
            code in token for code in _URL_FIELD_CODES
        ):
            insert_at = idx
            break
    return (*command[:insert_at], flag, *command[insert_at:])


def _parse_desktop_file(path: str) -> dict[str, dict[str, str]] | None:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()
    except OSError:
        return None

    sections: dict[str, dict[str, str]] = {}
    current_section: dict[str, str] | None = None
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            section_name = line[1:-1].strip()
            current_section = sections.setdefault(section_name, {})
            continue
        if current_section is None or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key and key not in current_section:
            current_section[key] = value.strip()
    return sections


def _semicolon_values(raw: str) -> set[str]:
    return {item.strip() for item in raw.split(";") if item.strip()}


def _find_private_action_exec(
    sections: Mapping[str, Mapping[str, str]],
) -> tuple[str, ...] | None:
    action_sections: dict[str, Mapping[str, str]] = {}
    prefix = "Desktop Action "  # i18n-ignore: name in the system
    for name, entries in sections.items():
        if name.startswith(prefix):
            action_id = name[len(prefix) :].strip().lower()
            action_sections[action_id] = entries
    for action_name in _PRIVATE_ACTION_NAMES:
        entries = action_sections.get(action_name)
        if entries is None:
            continue
        raw_exec = entries.get("Exec", "").strip()
        if not raw_exec:
            continue
        parsed = parse_desktop_exec(raw_exec)
        if parsed:
            return parsed
    return None


def _browser_from_desktop_file(
    desktop_id: str, path: str
) -> tuple[bool, BrowserInfo | None]:
    """Parse one ``.desktop`` file.

    Returns ``(claimed, browser)`` where ``claimed`` is True whenever the file
    was readable (so an earlier folder with ``Hidden=true`` hides a lower
    folder's entry with the same desktop id).
    """
    sections = _parse_desktop_file(path)
    if sections is None:
        return False, None

    entry = sections.get("Desktop Entry")
    if entry is None:
        return True, None
    if entry.get("Hidden", "").lower() == "true":
        return True, None
    if entry.get("Type", "") != "Application":
        return True, None

    categories = _semicolon_values(entry.get("Categories", ""))
    if "WebBrowser" not in categories:
        return True, None

    mime_types = _semicolon_values(entry.get("MimeType", ""))
    if (
        "x-scheme-handler/https" not in mime_types
        and "x-scheme-handler/http" not in mime_types
    ):
        return True, None

    name = entry.get("Name", "").strip()
    raw_exec = entry.get("Exec", "").strip()
    if not name or not raw_exec:
        return True, None

    command = parse_desktop_exec(raw_exec)
    if not command:
        return True, None

    private_command = _find_private_action_exec(sections)
    if private_command is None:
        private_command = _private_command_from_flag_table(command)

    return True, BrowserInfo(
        id=desktop_id,
        name=name,
        command=command,
        private_command=private_command,
    )


def _read_host_xdg_data_dirs() -> str:
    """Read the host's ``XDG_DATA_DIRS`` once through ``host_command()`` in Flatpak."""
    global _cached_host_xdg_data_dirs, _host_xdg_data_dirs_loaded
    with _cache_lock:
        if _host_xdg_data_dirs_loaded:
            return _cached_host_xdg_data_dirs or ""

    value = ""
    try:
        completed = subprocess.run(
            host_command(["sh", "-c", 'printf "%s" "$XDG_DATA_DIRS"']),
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=5,
        )
        if completed.returncode == 0:
            value = (completed.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        value = ""

    with _cache_lock:
        _cached_host_xdg_data_dirs = value
        _host_xdg_data_dirs_loaded = True
    return value


def _linux_application_dirs(
    *,
    environ: Mapping[str, str] | None = None,
    home: str | None = None,
    flatpak: bool | None = None,
    host_xdg_data_dirs_reader: Callable[[], str] | None = None,
) -> list[str]:
    env = os.environ if environ is None else environ
    resolved_home = os.path.abspath(os.path.expanduser(home or "~"))
    in_flatpak = is_flatpak() if flatpak is None else flatpak

    raw_dirs: list[str] = []
    if in_flatpak:
        host_xdg_home = str(env.get("HOST_XDG_DATA_HOME") or "").strip()
        if host_xdg_home and os.path.isabs(host_xdg_home):
            user_data = host_xdg_home
        else:
            user_data = os.path.join(resolved_home, ".local", "share")
        raw_dirs.append(os.path.join(user_data, "applications"))
        reader = (
            _read_host_xdg_data_dirs
            if host_xdg_data_dirs_reader is None
            else host_xdg_data_dirs_reader
        )
        host_dirs = reader()
        if host_dirs:
            for item in host_dirs.split(":"):
                cleaned = item.strip()
                if not cleaned or not os.path.isabs(cleaned):
                    continue
                if cleaned == "/usr" or cleaned.startswith("/usr/"):
                    cleaned = "/run/host" + cleaned
                raw_dirs.append(os.path.join(cleaned, "applications"))
        raw_dirs.append("/run/host/usr/local/share/applications")
        raw_dirs.append("/run/host/usr/share/applications")
    else:
        xdg_data_home = str(env.get("XDG_DATA_HOME") or "").strip()
        if xdg_data_home and os.path.isabs(xdg_data_home):
            user_data = xdg_data_home
        else:
            user_data = os.path.join(resolved_home, ".local", "share")
        raw_dirs.append(os.path.join(user_data, "applications"))

        xdg_data_dirs = str(env.get("XDG_DATA_DIRS") or "").strip()
        if not xdg_data_dirs:
            xdg_data_dirs = "/usr/local/share:/usr/share"
        for item in xdg_data_dirs.split(":"):
            cleaned = item.strip()
            if cleaned:
                raw_dirs.append(os.path.join(cleaned, "applications"))

    raw_dirs.extend(
        (
            os.path.join(
                resolved_home,
                ".local",
                "share",
                "flatpak",
                "exports",
                "share",
                "applications",
            ),
            "/var/lib/flatpak/exports/share/applications",
            "/var/lib/snapd/desktop/applications",
        )
    )

    deduped: list[str] = []
    seen: set[str] = set()
    for folder in raw_dirs:
        normalized = os.path.normpath(folder)
        if normalized not in seen:
            seen.add(normalized)
            deduped.append(normalized)
    return deduped


def _discover_linux_browsers(
    application_dirs: Sequence[str] | None = None,
) -> list[BrowserInfo]:
    dirs = (
        _linux_application_dirs()
        if application_dirs is None
        else list(application_dirs)
    )
    seen_ids: set[str] = set()
    browsers: list[BrowserInfo] = []

    for folder in dirs:
        try:
            entries = sorted(os.listdir(folder))
        except OSError:
            continue
        for filename in entries:
            if not filename.endswith(".desktop"):
                continue
            if filename in seen_ids:
                continue
            full_path = os.path.join(folder, filename)
            if not os.path.isfile(full_path):
                continue
            claimed, browser = _browser_from_desktop_file(filename, full_path)
            if claimed:
                seen_ids.add(filename)
            if browser is not None:
                browsers.append(browser)

    browsers.sort(key=lambda item: (item.name.casefold(), item.id.casefold()))
    return browsers


def _run_linux_default_query(cmd: Sequence[str]) -> str | None:
    try:
        completed = subprocess.run(
            host_command(cmd),
            env=host_open_env(),
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    for line in (completed.stdout or "").splitlines():
        cleaned = line.strip()
        if cleaned:
            return cleaned
    return None


def _linux_default_browser_id() -> str | None:
    result = _run_linux_default_query(["xdg-settings", "get", "default-web-browser"])
    if result:
        return result
    return _run_linux_default_query(
        ["xdg-mime", "query", "default", "x-scheme-handler/https"]
    )


def _parse_windows_command_exe(raw_command: str) -> str:
    """Extract the executable path from a Windows ``shell\\open\\command`` string."""
    text = raw_command.strip()
    if not text:
        return ""
    if text.startswith('"'):
        end = text.find('"', 1)
        if end > 1:
            return text[1:end].strip()
        return text[1:].strip()

    lower = text.lower()
    exe_idx = lower.find(".exe")
    while exe_idx != -1:
        after = exe_idx + 4
        if after == len(text) or text[after] in (" ", "\t"):
            return text[:after].strip()
        exe_idx = lower.find(".exe", after)

    return text.split()[0]


class _WinregReader:
    """``RegistryReader`` backed by Python's ``winreg`` module on Windows."""

    def _module(self) -> object:
        return importlib.import_module("winreg")

    def _hive(self, hive: str) -> int:
        reg = self._module()
        if hive == "HKCU":
            return int(cast(int, getattr(reg, "HKEY_CURRENT_USER")))
        if hive == "HKLM":
            return int(cast(int, getattr(reg, "HKEY_LOCAL_MACHINE")))
        raise ValueError(msg("internal.browsers.unsupported_registry_hive", name=hive))

    def enum_subkeys(self, hive: str, subkey: str) -> Sequence[str]:
        reg = self._module()
        open_key = cast(Callable[[int, str], object], getattr(reg, "OpenKey"))
        enum_key = cast(Callable[[object, int], str], getattr(reg, "EnumKey"))
        names: list[str] = []
        try:
            key = open_key(self._hive(hive), subkey)
        except OSError:
            return names
        try:
            idx = 0
            while True:
                try:
                    names.append(enum_key(key, idx))
                    idx += 1
                except OSError:
                    break
        finally:
            close = getattr(key, "Close", None)
            if callable(close):
                _ = close()
        return names

    def get_value(self, hive: str, subkey: str, name: str = "") -> str | None:
        reg = self._module()
        open_key = cast(Callable[[int, str], object], getattr(reg, "OpenKey"))
        query_value = cast(
            Callable[[object, str], tuple[object, int]], getattr(reg, "QueryValueEx")
        )
        try:
            key = open_key(self._hive(hive), subkey)
        except OSError:
            return None
        try:
            value, _value_type = query_value(key, name)
            return str(value) if isinstance(value, str) else None
        except OSError:
            return None
        finally:
            close = getattr(key, "Close", None)
            if callable(close):
                _ = close()


def _discover_windows_browsers(reader: RegistryReader) -> list[BrowserInfo]:
    seen_lower: set[str] = set()
    browsers: list[BrowserInfo] = []

    for hive in ("HKCU", "HKLM"):
        for key_name in reader.enum_subkeys(hive, _START_MENU_INTERNET_KEY):
            key_lower = key_name.casefold()
            if key_lower in seen_lower or key_lower in _IGNORED_START_MENU_KEYS:
                continue
            key_path = f"{_START_MENU_INTERNET_KEY}\\{key_name}"
            raw_command = reader.get_value(
                hive, f"{key_path}\\shell\\open\\command", ""
            )
            exe = _parse_windows_command_exe(raw_command or "")
            if not exe:
                continue
            seen_lower.add(key_lower)
            name = (reader.get_value(hive, key_path, "") or "").strip()
            if not name:
                name = (
                    reader.get_value(
                        hive, f"{key_path}\\Capabilities", "ApplicationName"
                    )
                    or ""
                ).strip()
            if not name:
                name = key_name
            command = (exe,)
            private_command = _private_command_from_flag_table(command)
            browsers.append(
                BrowserInfo(
                    id=key_name,
                    name=name,
                    command=command,
                    private_command=private_command,
                )
            )

    browsers.sort(key=lambda item: (item.name.casefold(), item.id.casefold()))
    return browsers


def _windows_default_browser_id(reader: RegistryReader) -> str | None:
    prog_id = (reader.get_value("HKCU", _HTTPS_USER_CHOICE_KEY, "ProgId") or "").strip()
    if not prog_id:
        return None
    prog_id_lower = prog_id.casefold()

    seen_lower: set[str] = set()
    for hive in ("HKCU", "HKLM"):
        for key_name in reader.enum_subkeys(hive, _START_MENU_INTERNET_KEY):
            key_lower = key_name.casefold()
            if key_lower in seen_lower:
                continue
            key_path = f"{_START_MENU_INTERNET_KEY}\\{key_name}"
            raw_command = reader.get_value(
                hive, f"{key_path}\\shell\\open\\command", ""
            )
            if not _parse_windows_command_exe(raw_command or ""):
                continue
            seen_lower.add(key_lower)
            https_prog = (
                reader.get_value(
                    hive, f"{key_path}\\Capabilities\\URLAssociations", "https"
                )
                or ""
            ).strip()
            if https_prog.casefold() == prog_id_lower:
                return key_name
    return None


def list_browsers(*, force_refresh: bool = False) -> list[BrowserInfo]:
    """Return installed web browsers on this host, cached for 30 seconds."""
    global _cached_browsers, _cached_at
    now = time.monotonic()
    with _cache_lock:
        if (
            not force_refresh
            and _cached_browsers is not None
            and (now - _cached_at) < CACHE_TTL_SECONDS
        ):
            return list(_cached_browsers)

    if is_windows():
        discovered = _discover_windows_browsers(_WinregReader())
    elif is_linux():
        discovered = _discover_linux_browsers()
    else:
        discovered = []

    refreshed_at = time.monotonic()
    with _cache_lock:
        _cached_browsers = list(discovered)
        _cached_at = refreshed_at
    return discovered


def default_browser_id() -> str | None:
    """Return the system default browser's id, or ``None`` when unknown."""
    if is_windows():
        return _windows_default_browser_id(_WinregReader())
    if is_linux():
        return _linux_default_browser_id()
    return None


def find_browser(
    browser_id: str, browsers: Sequence[BrowserInfo] | None = None
) -> BrowserInfo | None:
    """Look up ``browser_id`` in ``browsers`` (or the current discovered list)."""
    if not browser_id:
        return None
    items = list_browsers() if browsers is None else browsers
    for browser in items:
        if browser.id == browser_id:
            return browser
    if is_windows():
        target = browser_id.casefold()
        for browser in items:
            if browser.id.casefold() == target:
                return browser
    return None

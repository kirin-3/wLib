# SPDX-License-Identifier: GPL-3.0-or-later
"""Discover the local Steam installation and session."""

from __future__ import annotations

import os
import re
from pathlib import Path


def steam_root(home: Path | None = None) -> Path | None:
    home = home or Path.home()
    for path in (home / ".steam/steam", home / ".local/share/Steam"):
        if path.is_dir():
            return path.resolve()
    return None


def flatpak_steam_only(home: Path | None = None) -> bool:
    home = home or Path.home()
    return (
        steam_root(home) is None
        and (home / ".var/app/com.valvesoftware.Steam").is_dir()
    )


def accounts(root: Path) -> list[str]:
    userdata = root / "userdata"
    if not userdata.is_dir():
        return []
    return sorted(
        p.name
        for p in userdata.iterdir()
        if p.name.isdecimal() and (p / "config").is_dir()
    )


_VDF_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])|//[^\n]*|([^\s{}"]+)', re.DOTALL)
_VDF_ESCAPE = re.compile(r"\\(.)", re.DOTALL)
_VDF_ESCAPES = {"n": "\n", "t": "\t"}


def _login_users(root: Path) -> dict[str, dict[str, str]]:
    """The accounts in Steam's `loginusers.vdf`: account ID to its fields.

    The field names are in lower case. A missing or damaged file gives what
    could be read. The values are personal data: never log them.
    """
    try:
        data = (root / "config/loginusers.vdf").read_bytes()
    except OSError:
        return {}
    users: dict[str, dict[str, str]] = {}
    path: list[str] = []
    key: str | None = None
    for match in _VDF_TOKEN.finditer(data.decode("utf-8-sig", errors="replace")):
        quoted, brace, bare = match.groups()
        if brace == "{":
            path.append(key or "")
            key = None
        elif brace == "}":
            if path:
                _ = path.pop()
            key = None
        elif quoted is None and bare is None:
            continue  # A comment.
        else:
            text = (
                _VDF_ESCAPE.sub(
                    lambda m: _VDF_ESCAPES.get(m.group(1), m.group(1)), quoted
                )
                if quoted is not None
                else bare
            )
            if key is None:
                key = text
                continue
            # users > SteamID64 > field. The account ID is its low 32 bits.
            if len(path) == 2 and re.fullmatch(r"[0-9]{17,20}", path[1]):
                account = str(int(path[1]) & 0xFFFFFFFF)
                users.setdefault(account, {})[key.lower()] = text
            key = None
    return users


def account_names(root: Path) -> dict[str, str]:
    """The name Steam shows for each account that has one, by account ID.

    `PersonaName` is the profile name the user sees in Steam. `AccountName` is
    the sign-in name, so it is only the fallback.
    """
    names: dict[str, str] = {}
    known = set(accounts(root))
    for account, fields in _login_users(root).items():
        if account not in known:
            continue
        for field in ("personaname", "accountname"):
            text = " ".join(fields.get(field, "").split())
            name = "".join(char for char in text if char.isprintable()).strip()
            if name:
                names[account] = name[:64]
                break
    return names


def most_recent_account(root: Path) -> str | None:
    known = accounts(root)
    for account, fields in _login_users(root).items():
        if fields.get("mostrecent") == "1" and account in known:
            return account
    return None


def steam_running(
    root: Path, proc: Path | None = None, home: Path | None = None
) -> bool:
    proc = proc or Path("/proc")
    # Native Steam normally writes ~/.steam/steam.pid outside the resolved root.
    for pid_file in ((home or Path.home()) / ".steam/steam.pid", root / "steam.pid"):
        try:
            pid = int(pid_file.read_text().strip())
            if pid > 0 and (proc / str(pid) / "comm").read_text().strip() == "steam":
                return True
        except (OSError, ValueError):
            continue
    return False


def is_deck(os_release: Path | None = None) -> bool:
    os_release = os_release or Path("/etc/os-release")
    override = os.environ.get("WLIB_STEAM_DECK")
    if override in ("0", "1"):
        return override == "1"
    try:
        fields = dict(
            line.split("=", 1)
            for line in os_release.read_text().splitlines()
            if "=" in line and not line.startswith("#")
        )
    except OSError:
        return False
    return (
        fields.get("ID", "").strip("\"'").lower() == "steamos"
        or fields.get("VARIANT_ID", "").strip("\"'").lower() == "steamdeck"
    )


def gaming_mode() -> bool:
    return (
        "gamescope" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
        or bool(os.environ.get("GAMESCOPE_WAYLAND_DISPLAY"))
        or any(key.startswith("STEAM_GAMESCOPE_") for key in os.environ)
    )


def launched_app_id() -> int:
    """The app ID of the Steam entry that started wLib, or 0.

    `SteamAppId` is 0 for a shortcut. Its `SteamGameId` has the ID in the high
    32 bits; that of a Steam game is the ID itself. The Flatpak script passes the
    value under its own name too (core/steam_script.py).
    """
    value = os.environ.get("SteamGameId") or os.environ.get("WLIB_HOST_SteamGameId")
    if not value or not (value.isascii() and value.isdigit()):
        return 0
    game_id = int(value)
    return (game_id >> 32 or game_id) & 0xFFFFFFFF


def effective_mode(value: str | None, deck: bool | None = None) -> str:
    if value in ("off", "all-installed", "marked"):
        return value
    return "all-installed" if (is_deck() if deck is None else deck) else "off"

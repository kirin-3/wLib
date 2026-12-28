# SPDX-License-Identifier: GPL-3.0-or-later
"""Resolve the display settings for Linux game launches."""

import os
import re
import stat
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from .host_platform import host_command, is_flatpak, no_console_window

DisplayMode = Literal["auto", "x11", "wayland"]
GameDisplayValue = Literal["default", "auto", "x11", "wayland"]
DisplayRuntime = Literal["native", "nwjs", "wine", "proton", "runner"]
X11_UNAVAILABLE = "display_x11_unavailable"
# The default depends on the device's desktop session and stays out of backup and sync.
GAME_DISPLAY_SERVER_SETTING = "game_display_server"
_RENPY_VERSION_TUPLE = re.compile(
    rb"(?m)^version_tuple\s*=\s*\(\s*([0-9]{1,2})\s*,\s*([0-9]{1,2})\s*,"
)


@dataclass(frozen=True)
class DisplayPlan:
    set: dict[str, str] = field(default_factory=dict)
    unset: tuple[str, ...] = ()
    argv_extra: tuple[str, ...] = ()
    log: list[str] = field(default_factory=list)
    error: str | None = None


def normalize_game_value(value: object) -> GameDisplayValue:
    if value == "auto":
        return "auto"
    if value == "x11":
        return "x11"
    if value == "wayland":
        return "wayland"
    return "default"


def normalize_setting_value(value: object) -> DisplayMode:
    normalized = normalize_game_value(value)
    return "auto" if normalized == "default" else normalized


def effective_mode(game_value: object, global_value: object) -> DisplayMode:
    normalized = normalize_game_value(game_value)
    return (
        normalize_setting_value(global_value) if normalized == "default" else normalized
    )


def _wine_driver_paths(wine: Path) -> tuple[Path, ...]:
    root = wine.parent.parent
    driver = Path("wine/x86_64-unix/winewayland.so")
    return (root / "lib" / driver, root / "lib64" / driver, root / "files/lib" / driver)


def _wine_has_wayland(wine_path: str) -> bool:
    if not wine_path:
        return False
    wine = Path(wine_path)
    if not is_flatpak():
        return any(
            path.is_file()
            for binary in (wine, Path(os.path.realpath(wine)))
            for path in _wine_driver_paths(binary)
        )

    # Resolve and inspect the host's Wine, which can be outside Flatpak's mounts.
    try:
        result = subprocess.run(
            host_command(
                [
                    "sh",
                    "-c",
                    """resolved=$(readlink -f -- "$1"); shift
                    for path; do [ ! -f "$path" ] || exit 0; done
                    [ -n "$resolved" ] || exit 1
                    root=${resolved%/*/*}
                    for dir in lib lib64 files/lib; do
                        [ ! -f "$root/$dir/wine/x86_64-unix/winewayland.so" ] || exit 0
                    done
                    exit 1""",  # i18n-ignore: a script
                    "sh",
                    wine_path,
                    *(str(path) for path in _wine_driver_paths(wine)),
                ]
            ),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=5,
            creationflags=no_console_window(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def _legacy_renpy_sdl(game_dir: str) -> bool:
    if not game_dir:
        return False
    # Read the bundled version declaration without running any game code.
    path = os.path.join(game_dir, "renpy", "__init__.py")
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0)
    try:
        fd = os.open(path, flags)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return False
            version = _RENPY_VERSION_TUPLE.search(os.read(fd, 8192))
        finally:
            os.close(fd)
    except OSError:
        return False
    return version is not None and (int(version[1]), int(version[2])) < (7, 5)


def display_env_changes(
    mode: DisplayMode,
    env: Mapping[str, str],
    runtime: DisplayRuntime,
    *,
    game_dir: str = "",
    wine_path: str = "",
    user_args: Sequence[str] = (),
) -> DisplayPlan:
    if mode == "auto":
        return DisplayPlan()
    if mode == "wayland":
        return _wayland_plan(env, runtime, game_dir, wine_path, user_args)
    if not env.get("DISPLAY"):
        return DisplayPlan(error=X11_UNAVAILABLE)
    return DisplayPlan(
        set={
            "XDG_SESSION_TYPE": "x11",
            "SDL_VIDEODRIVER": "x11",
            "SDL_VIDEO_DRIVER": "x11",
            "GDK_BACKEND": "x11",
            "QT_QPA_PLATFORM": "xcb",
            "ELECTRON_OZONE_PLATFORM_HINT": "x11",
        },
        unset=(
            "WAYLAND_DISPLAY",
            "WAYLAND_SOCKET",
            "PROTON_ENABLE_WAYLAND",
            "PROTON_USE_WAYLAND",
        ),
    )


def _wayland_plan(
    env: Mapping[str, str],
    runtime: DisplayRuntime,
    game_dir: str,
    wine_path: str,
    user_args: Sequence[str],
) -> DisplayPlan:
    display = env.get("WAYLAND_DISPLAY")
    directory = env.get("XDG_RUNTIME_DIR")
    if not display or not (
        (directory or os.path.isabs(display))
        and os.path.exists(os.path.join(directory or "", display))
    ):
        return DisplayPlan(
            log=["Display mode skipped: no Wayland display found"]
        )  # i18n-ignore: log of a launch

    plan = DisplayPlan(
        set={
            "SDL_VIDEODRIVER": "wayland,x11",
            "SDL_VIDEO_DRIVER": "wayland,x11",
            "GDK_BACKEND": "wayland,x11",
            "QT_QPA_PLATFORM": "wayland;xcb",
            "ELECTRON_OZONE_PLATFORM_HINT": "auto",
        }
    )
    if runtime == "native" and _legacy_renpy_sdl(game_dir):
        del plan.set["SDL_VIDEODRIVER"]
        del plan.set["SDL_VIDEO_DRIVER"]
        plan.log.append(
            "Using the bundled SDL display defaults for this Ren'Py build"
        )  # i18n-ignore: log of a launch
    if runtime == "proton":
        plan.set["PROTON_ENABLE_WAYLAND"] = "1"
    elif runtime == "wine":
        if _wine_has_wayland(wine_path):
            return DisplayPlan(set=plan.set, unset=("DISPLAY",))
        plan.log.append(
            "Wine Wayland driver not found. Keeping the X display available."  # i18n-ignore: log of a launch
        )
    elif runtime == "nwjs" and not any(
        arg == "--ozone-platform" or arg.startswith("--ozone-platform=")
        for arg in user_args
    ):
        return DisplayPlan(set=plan.set, argv_extra=("--ozone-platform-hint=auto",))
    return plan

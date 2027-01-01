# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import os
import ntpath
import shutil
import subprocess
import sys
from collections.abc import Mapping, MutableMapping, Sequence
from typing import Literal, TypedDict, cast, final

from core import steam_env
from core.data_choice import chosen_folder
from core.messages import msg, msg_join


MOD_CHANGES_FILE = "mod-changes.json"

# Set by the Linux launchers (packaging/wlib-launcher, wlib.sh).
DEFAULT_DATA_DIR_VAR = "WLIB_DEFAULT_DATA_DIR"

HostName = Literal["linux", "windows", "unsupported"]


class PlatformCapabilities(TypedDict):
    platform: HostName
    sandbox: str | None
    native_windows_launch: bool
    wine_proton: bool
    japanese_locale: bool
    runtime_installers: bool
    wayland: bool
    gaming_mode: bool
    rpgmaker_linux: bool
    companion_tools: bool
    cheat_engine_injection: bool
    launch_modes: list[str]
    data_dir: str
    cache_dir: str
    extension_dir: str


def get_host_name(platform: str | None = None) -> HostName:
    value = (platform or sys.platform).lower()
    if value.startswith("win"):
        return "windows"
    if value.startswith("linux"):
        return "linux"
    return "unsupported"


def is_windows(platform: str | None = None) -> bool:
    return get_host_name(platform) == "windows"


def is_linux(platform: str | None = None) -> bool:
    return get_host_name(platform) == "linux"


def _environment(environ: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if environ is None else environ


def _home(home: str | None) -> str:
    return os.path.abspath(os.path.expanduser(home or "~"))


def _default_data_dir(
    platform: str | None, env: Mapping[str, str], home: str | None
) -> str:
    # The Linux launchers name the default folder here: Flatpak changes
    # XDG_DATA_HOME, so only they know the host's one.
    named = str(env.get(DEFAULT_DATA_DIR_VAR) or "").strip()
    if named:
        return os.path.abspath(os.path.expanduser(named))
    host = get_host_name(platform)
    if host == "windows":
        base = str(env.get("LOCALAPPDATA") or "").strip()
        if not base:
            base = os.path.join(_home(home), "AppData", "Local")
    else:
        legacy_dir = os.path.join(_home(home), ".local", "share", "wLib")
        xdg_home = str(env.get("XDG_DATA_HOME") or "").strip()
        if not xdg_home:
            return legacy_dir
        xdg_dir = os.path.abspath(os.path.join(os.path.expanduser(xdg_home), "wLib"))
        # Releases before XDG support always used ~/.local/share/wLib; keep
        # using an existing library there instead of starting empty.
        if not os.path.isdir(xdg_dir) and os.path.isdir(legacy_dir):
            return legacy_dir
        return xdg_dir
    return os.path.abspath(os.path.join(os.path.expanduser(base), "wLib"))


def data_dir_override(
    *,
    platform: str | None = None,
    environ: Mapping[str, str] | None = None,
    home: str | None = None,
) -> str:
    """The folder the user set with `WLIB_DATA_DIR`, or "".

    The default folder does not count: launchers before the data folder
    setting exported it, and an updated wLib inherits that value.
    """
    env = _environment(environ)
    override = str(env.get("WLIB_DATA_DIR") or "").strip()
    if not override:
        return ""
    folder = os.path.abspath(os.path.expanduser(override))
    if os.path.normcase(folder) == os.path.normcase(
        _default_data_dir(platform, env, home)
    ):
        return ""
    return folder


def get_base_data_dir(
    *,
    platform: str | None = None,
    environ: Mapping[str, str] | None = None,
    home: str | None = None,
) -> str:
    """The default data folder of this device, or the user's `WLIB_DATA_DIR`.

    It holds the choice of the data folder (core/data_choice.py) and the files
    that other programs point to: the Steam script and the extension files.
    """
    env = _environment(environ)
    return data_dir_override(
        platform=platform, environ=env, home=home
    ) or _default_data_dir(platform, env, home)


def get_data_dir(
    *,
    platform: str | None = None,
    environ: Mapping[str, str] | None = None,
    home: str | None = None,
) -> str:
    """Where the library and all other wLib data are: the folder that the user
    chose in Settings, else `get_base_data_dir()`."""
    env = _environment(environ)
    override = data_dir_override(platform=platform, environ=env, home=home)
    if override:
        return override
    base = _default_data_dir(platform, env, home)
    return chosen_folder(base) or base


def get_cache_root(
    *,
    platform: str | None = None,
    environ: Mapping[str, str] | None = None,
    home: str | None = None,
) -> str:
    env = _environment(environ)
    override = str(env.get("WLIB_CACHE_DIR") or "").strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))

    host = get_host_name(platform)
    if host == "windows":
        # Qt puts its caches there too, whatever data folder the user chose.
        return os.path.join(
            get_base_data_dir(platform=platform, environ=env, home=home), "cache"
        )

    base = str(env.get("XDG_CACHE_HOME") or "").strip()
    if not base:
        base = os.path.join(_home(home), ".cache")
    return os.path.abspath(os.path.expanduser(base))


def get_cache_dir(
    *,
    platform: str | None = None,
    environ: Mapping[str, str] | None = None,
    home: str | None = None,
) -> str:
    return os.path.join(
        get_cache_root(platform=platform, environ=environ, home=home), "wLib"
    )


def get_data_subdir(name: str, *, platform: str | None = None) -> str:
    return os.path.join(get_data_dir(platform=platform), name)


def get_browser_session_dir() -> str:
    return get_data_subdir("browser_session")


def get_legacy_browser_dirs() -> list[str]:
    return [get_browser_session_dir(), get_data_subdir("playwright")]


def get_extension_dir(*, platform: str | None = None) -> str:
    """In the default folder: a browser derives the extension's ID from its path."""
    return os.path.join(get_base_data_dir(platform=platform), "extension")


def get_steam_script_path() -> str:
    """In the default folder: Steam shortcuts hold the absolute path."""
    return os.path.join(get_base_data_dir(), "steam", "wlib-steam")


def get_default_wine_prefix() -> str:
    return get_data_subdir("prefix")


def proton_compat_data_path(prefix: str) -> str:
    """Keep Proton data separate when the configured prefix is plain Wine."""
    path_module = ntpath if is_windows() else os.path
    if os.path.isdir(path_module.join(prefix, "drive_c")) and not os.path.isdir(
        path_module.join(prefix, "pfx")
    ):
        return path_module.join(prefix, "proton_compat")
    return prefix


def get_proton_dir() -> str:
    return get_data_subdir("proton")


def get_rtp_dir() -> str:
    return get_data_subdir("rtp")


def get_cheat_engine_dir() -> str:
    return get_data_subdir("CheatEngine")


def get_recipes_dir() -> str:
    """Install recipes, one `<id>.json` each (core/recipes.py). Device-local."""
    return get_data_subdir("recipes")


def get_easyrpg_dir() -> str:
    """wLib's own EasyRPG Player copies, one folder per version (core/easyrpg.py)."""
    return get_data_subdir("easyrpg")


def get_rpgm_plugins_dir() -> str:
    """RPG Maker plugin shelf and per-game added plugin records (core/rpgm_plugin_shelf.py). Device-local."""
    return get_data_subdir("rpgm-plugins")


def get_platform_capabilities(platform: str | None = None) -> PlatformCapabilities:
    from core import steam_env

    host = get_host_name(platform)
    linux = host == "linux"
    windows = host == "windows"
    return {
        "platform": host,
        "sandbox": "bwrap" if linux else "sandboxie" if windows else None,
        "native_windows_launch": windows,
        "wine_proton": linux,
        "japanese_locale": linux or windows,
        "runtime_installers": linux,
        "wayland": linux,
        "gaming_mode": linux and steam_env.gaming_mode(),
        "rpgmaker_linux": linux,
        "companion_tools": linux,
        "cheat_engine_injection": linux,
        "launch_modes": ["auto", "native", "wine_proton", "rpgmaker_linux", "custom"]
        if linux
        else ["auto"],
        "data_dir": get_data_dir(platform=platform),
        "cache_dir": get_cache_root(platform=platform),
        "extension_dir": get_extension_dir(platform=platform),
    }


def unsupported_on_host(message: str) -> dict[str, object]:
    """`message` says what is only available on Linux."""
    return {
        "success": False,
        "error": message,
        "code": "unsupported_platform",
        "error_code": "unsupported_platform",
    }


FLATPAK_INFO_PATH = "/.flatpak-info"
RUNNER_INSTALL_CONFIG_REL = os.path.join(".config", "defrpgmakerlinuxpath.txt")


def runner_install_config_path(home: str | None = None) -> str:
    """Path to the upstream RPG Maker Linux runner's custom install folder file."""
    base_home = os.path.expanduser("~") if home is None else home
    return os.path.join(base_home, RUNNER_INSTALL_CONFIG_REL)


def runner_install_dir(home: str | None = None) -> str:
    """The RPG Maker Linux runner's install folder: `~/.config/defrpgmakerlinuxpath.txt` or `~/desktopapps`."""
    base_home = os.path.expanduser("~") if home is None else home
    default_dir = os.path.abspath(os.path.join(base_home, "desktopapps"))
    config_path = runner_install_config_path(base_home)
    try:
        with open(config_path, encoding="utf-8") as config_file:
            configured = config_file.readline().strip()
    except OSError:
        return default_dir

    if not configured:
        return default_dir

    trimmed = configured.rstrip("/") or "/"
    if trimmed == "~":
        expanded = base_home
    elif trimmed.startswith("~/"):
        expanded = os.path.join(base_home, trimmed[2:])
    else:
        expanded = os.path.expanduser(trimmed)
    return os.path.abspath(expanded)


def mkxpz_dir(install_dir: str | None = None, *, home: str | None = None) -> str:
    """Path to the RPG Maker Linux runner's mkxp-z module folder."""
    base_dir = runner_install_dir(home=home) if install_dir is None else install_dir
    return os.path.join(base_dir, "mkxp-z")


# PyInstaller points LD_LIBRARY_PATH at the bundled libraries. flatpak-spawn is
# the runtime's binary, and the bundle's older libmount makes its GIO fail to
# load, so the variable must not reach it. The host command never sees it.
_FLATPAK_SPAWN = ("env", "-u", "LD_LIBRARY_PATH", "flatpak-spawn", "--host")


def _host_directory_arg(cwd: str | None = None) -> str:
    """The `--directory` option every `flatpak-spawn --host` call must pass.

    Without it the host gets the sandbox's working folder (`/app/lib/wlib`,
    set by the launcher). That folder does not exist on the host, so the
    portal refuses to start the command. The home folder has the same path
    inside and outside the sandbox.
    """
    return f"--directory={cwd or os.path.expanduser('~')}"


# `kill -0 $g` covers the window before the child has called setsid (no group
# yet). The trap escalates to SIGKILL on the host because flatpak-spawn cannot
# forward the sandbox-side SIGKILL from Launcher.stop().
_HOST_SUPERVISOR_SCRIPT = (
    'setsid "$@" & g=$!; '  # i18n-ignore: a script
    'trap "kill -TERM -$g 2>/dev/null; (sleep 4; kill -KILL -$g 2>/dev/null) &" TERM INT HUP; '
    "while kill -0 $g 2>/dev/null || kill -0 -$g 2>/dev/null; do sleep 1; done"
)
# The loop above always ends with 0. This gives the command's own exit code.
_HOST_SUPERVISOR_EXIT_CODE = '; wait "$g"'


def is_flatpak() -> bool:
    """True when running inside a Flatpak sandbox (design D4).

    Uses `os.path.isfile` (the marker is a file) so blanket
    `patch("os.path.exists", return_value=True)` fixtures in unrelated tests
    do not flip sandbox mode on.
    """
    try:
        return os.path.isfile(FLATPAK_INFO_PATH)
    except OSError:
        return False


def _host_xdg_home(
    variable: str,
    fallback_parts: tuple[str, ...],
    environ: Mapping[str, str] | None = None,
    home: str | None = None,
) -> str:
    env = _environment(environ)
    key = f"HOST_{variable}" if is_flatpak() else variable
    value = str(env.get(key) or "").strip()
    if value and os.path.isabs(value):
        return value
    return os.path.join(_home(home), *fallback_parts)


def host_data_home(
    environ: Mapping[str, str] | None = None,
    home: str | None = None,
) -> str:
    """The host's XDG data folder, ignoring the Flatpak sandbox's override."""
    return _host_xdg_home("XDG_DATA_HOME", (".local", "share"), environ, home)


def host_config_home(
    environ: Mapping[str, str] | None = None,
    home: str | None = None,
) -> str:
    """The host's XDG config folder, ignoring the Flatpak sandbox's override."""
    return _host_xdg_home("XDG_CONFIG_HOME", (".config",), environ, home)


def _is_sandbox_only_env_var(name: str) -> bool:
    if name == "LD_LIBRARY_PATH":
        return True
    return name.startswith(("QT_", "PYTHON", "FLATPAK_", "QTWEBENGINE_"))


def host_tool_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """Environment for host tools such as ffmpeg, without the bundle's libraries.

    PyInstaller and AppImage builds point LD_LIBRARY_PATH at their own
    libraries; host binaries that load them can fail to start. The value from
    before the bundle changed it (LD_LIBRARY_PATH_ORIG) is restored, or the
    variable is removed.
    """
    clean = dict(os.environ if environ is None else environ)
    for var in (
        "APPIMAGE",
        "APPDIR",
        "ARGV0",
        "APPIMAGE_SILENT_INSTALL",
        "OWD",
        "APPIMAGE_EXTRACT_AND_RUN",
    ):
        _ = clean.pop(var, None)
    original = str(clean.pop("LD_LIBRARY_PATH_ORIG", "") or "").strip()
    if original:
        clean["LD_LIBRARY_PATH"] = original
    else:
        _ = clean.pop("LD_LIBRARY_PATH", None)
    return clean


# Startup points all three at one CA file (configure_ssl_certificates in main.py).
CA_BUNDLE_VARS = ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE")


def is_packaged_ca_bundle(path: str) -> bool:
    """True for the certifi file inside a packaged wLib, this one or another."""
    return path.replace("\\", "/").endswith("/_internal/certifi/cacert.pem")


def without_packaged_ca_bundle(environ: Mapping[str, str]) -> dict[str, str]:
    """`environ` without CA paths inside a wLib package; the user's own stay.

    An AppImage's files disappear when it exits, so a process that outlives
    this wLib must not inherit them.
    """
    return {
        name: value
        for name, value in environ.items()
        if name not in CA_BUNDLE_VARS or not is_packaged_ca_bundle(value.strip())
    }


# Names of the variables that wLib set and the user did not, comma separated.
# The launcher scripts, main.py and the web player launch write it; host
# programs must not inherit those values (see host_open_env).
WLIB_OWNED_ENV = "WLIB_OWNED_ENV"

# The PyInstaller PyQt6 hook points these at the bundled Qt. A system Qt
# program that reads them can load a bundled platform plugin and abort.
_BUNDLE_PATH_VARS = ("QT_PLUGIN_PATH", "QML2_IMPORT_PATH")


def mark_wlib_owned(env: MutableMapping[str, str], name: str) -> None:
    """Record in `env` that wLib set `name`, so host programs do not get it."""
    names = [item for item in env.get(WLIB_OWNED_ENV, "").split(",") if item]
    if name not in names:
        names.append(name)
    env[WLIB_OWNED_ENV] = ",".join(names)


def _bundle_roots(environ: Mapping[str, str]) -> tuple[str, ...]:
    roots: list[str] = []
    for root in (
        str(getattr(sys, "_MEIPASS", "") or "").strip(),
        str(environ.get("APPDIR") or "").strip(),
    ):
        if root:
            roots.append(os.path.realpath(root))
    return tuple(roots)


def _is_inside(path: str, roots: Sequence[str]) -> bool:
    real = os.path.realpath(path)
    for root in roots:
        try:
            if os.path.commonpath((real, root)) == root:
                return True
        except ValueError:
            continue
    return False


def host_open_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """Environment for host openers, file pickers and archive tools.

    Starts from host_tool_env and also removes what wLib or its bundle set:
    plugin and QML path entries inside the bundle, every name listed in
    WLIB_OWNED_ENV, wLib's own WLIB_QPA_PLATFORM and the empty
    QT_STYLE_OVERRIDE that pywebview sets. Values the user set stay.
    """
    source = dict(os.environ if environ is None else environ)
    # Read APPDIR before host_tool_env removes it.
    roots = _bundle_roots(source)
    clean = host_tool_env(source)
    for var in _BUNDLE_PATH_VARS:
        value = clean.get(var)
        if value is None:
            continue
        kept = [
            entry
            for entry in value.split(os.pathsep)
            if entry and not _is_inside(entry, roots)
        ]
        if kept:
            clean[var] = os.pathsep.join(kept)
        else:
            _ = clean.pop(var, None)
    for name in clean.pop(WLIB_OWNED_ENV, "").split(","):
        if name.strip():
            _ = clean.pop(name.strip(), None)
    _ = clean.pop("WLIB_QPA_PLATFORM", None)
    if clean.get("QT_STYLE_OVERRIDE") == "":
        _ = clean.pop("QT_STYLE_OVERRIDE", None)
    return clean


# How long an opener may run before wLib counts it as started. An opener that
# exits with an error in this time is a failure and the next one is tried.
OPENER_START_WAIT_SECONDS = 2.0
_OPENER_POLL_SECONDS = 0.05
_HOST_OPENERS: tuple[tuple[str, ...], ...] = (
    ("xdg-open",),
    ("gio", "open"),
    ("kde-open5",),
    ("kde-open",),
    ("gnome-open",),
)


def _reap_in_background(process: subprocess.Popen[bytes]) -> None:
    import threading

    threading.Thread(
        target=process.wait, name="wlib-opener-reaper", daemon=True
    ).start()


def _start_and_wait_host_process(
    argv: Sequence[str],
    *,
    env: Mapping[str, str],
    label: str,
) -> tuple[bool, str]:
    """Start a Linux host process and wait briefly for an early exit error.

    Counts as started when it exits with code 0, or is still running after
    OPENER_START_WAIT_SECONDS.
    """
    import time

    cmd = [str(part) for part in argv]
    if not cmd:
        return False, msg("common.message.no_command_to_run")
    try:
        process = subprocess.Popen(
            cmd,
            env=dict(env),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return False, f"{cmd[0]}: {exc}"
    deadline = time.monotonic() + OPENER_START_WAIT_SECONDS
    returncode = process.poll()
    while returncode is None and time.monotonic() < deadline:
        time.sleep(_OPENER_POLL_SECONDS)
        returncode = process.poll()
    if returncode is None:
        _reap_in_background(process)
        return True, ""
    if returncode == 0:
        return True, ""
    return False, msg(
        "common.message.exited_with_code", name=label or cmd[0], code=returncode
    )


def open_on_host(target: str, missing_opener_error: str) -> tuple[bool, str]:
    """Open a path or URL with the first host opener that works (Linux).

    An opener counts as started when it exits with code 0, or is still
    running after OPENER_START_WAIT_SECONDS. When it exits with another code
    first (kde-open that aborts, for example), the next opener is tried.
    """
    env = host_open_env()
    errors: list[str] = []
    for command in _HOST_OPENERS:
        binary = shutil.which(command[0], path=env.get("PATH"))
        if not binary:
            continue
        opened, error = _start_and_wait_host_process(
            [binary, *command[1:], target],
            env=env,
            label=command[0],
        )
        if opened:
            return True, ""
        errors.append(error)
    if errors:
        return False, msg_join(errors, "; ")
    return False, missing_opener_error


def launch_browser_on_host(argv: Sequence[str], *, label: str = "") -> tuple[bool, str]:
    """Start a chosen browser on Linux with ``host_open_env()`` (host in Flatpak)."""
    env = host_open_env()
    # No --watch-bus: the browser must stay open when wLib quits.
    cmd = host_command(argv, watch_bus=False)
    return _start_and_wait_host_process(
        cmd,
        env=env,
        label=label or (argv[0] if argv else "browser"),
    )


def launch_browser_on_windows(argv: Sequence[str]) -> tuple[bool, str]:
    """Start a chosen browser executable on Windows without a console window."""
    cmd = [str(part) for part in argv]
    if not cmd:
        return False, msg("common.message.no_browser_command_to_run")
    try:
        _ = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=no_console_window(),
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    return True, ""


def host_which(name: str) -> str | None:
    """Find `name` on the host PATH (design D4).

    Outside Flatpak this is `shutil.which`. Inside, the sandbox PATH is
    invisible, so resolve via a host login shell plus common per-user folders.
    """
    cleaned = (name or "").strip()
    if not cleaned:
        return None
    if not is_flatpak():
        return shutil.which(cleaned)
    try:
        completed = subprocess.run(
            [
                *_FLATPAK_SPAWN,
                _host_directory_arg(),
                "sh",
                "-lc",
                'PATH="$PATH:$HOME/.local/bin:$HOME/.nix-profile/bin:'
                + "/nix/var/nix/profiles/default/bin:/home/linuxbrew/.linuxbrew/bin:"
                + '/run/current-system/sw/bin"; command -v "$1"',
                "sh",
                cleaned,
            ],
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    # A login profile may print text first; `command -v` writes the last line.
    lines = [line.strip() for line in (completed.stdout or "").splitlines()]
    path = next((line for line in reversed(lines) if line), "")
    if not path.startswith("/"):
        return None
    return path


_SYSTEM_LINK_PATHS = ("/bin", "/sbin", "/lib", "/lib64", "/lib32")


def host_system_layout() -> tuple[bool, dict[str, str]]:
    """Return (is NixOS, merged-/usr symlinks) as the host sees them.

    Inside Flatpak the sandbox's own /lib and /nix say nothing about the host
    that bubblewrap runs on, so ask the host instead.
    """
    if not is_flatpak():
        links: dict[str, str] = {}
        for path in _SYSTEM_LINK_PATHS:
            try:
                if os.path.islink(path):
                    links[path] = os.readlink(path)
            except OSError:
                continue
        return os.path.isdir("/nix/store"), links
    script = (
        "[ -d /nix/store ] && echo nix; "  # i18n-ignore: a script
        'for p in "$@"; do [ -L "$p" ] && printf "link %s %s\\n" "$p" "$(readlink "$p")"; done'
    )
    try:
        completed = subprocess.run(
            [
                *_FLATPAK_SPAWN,
                _host_directory_arg(),
                "sh",
                "-c",
                script,
                "sh",
                *_SYSTEM_LINK_PATHS,
            ],
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False, {}
    nixos = False
    host_links: dict[str, str] = {}
    for line in (completed.stdout or "").splitlines():
        parts = line.strip().split(" ", 2)
        if parts == ["nix"]:
            nixos = True
        elif (
            len(parts) == 3
            and parts[0] == "link"
            and parts[1] in _SYSTEM_LINK_PATHS
            and parts[2]
        ):
            host_links[parts[1]] = parts[2]
    return nixos, host_links


_X11_SOCKET_DIR = "/tmp/.X11-unix"


def _is_x11_socket_name(name: str) -> bool:
    return (
        len(name) > 1 and name[0] == "X" and name[1:].isascii() and name[1:].isdigit()
    )


def host_x11_sockets() -> tuple[str, ...]:
    """Return the X display socket names (`X0`, `X1`, ...) in the host's /tmp/.X11-unix.

    Inside Flatpak the sandbox's own folder holds the Flatpak's display, not
    the host's, so ask the host instead. Any failure gives an empty tuple.
    """
    if not is_flatpak():
        try:
            names = os.listdir(_X11_SOCKET_DIR)
        except OSError:
            return ()
    else:
        script = 'for p in "$1"/*; do [ -S "$p" ] && printf "%s\\n" "${p##*/}"; done; :'  # i18n-ignore: a script
        try:
            completed = subprocess.run(
                [
                    *_FLATPAK_SPAWN,
                    _host_directory_arg(),
                    "sh",
                    "-c",
                    script,
                    "sh",
                    _X11_SOCKET_DIR,
                ],
                capture_output=True,
                text=True,
                check=False,
                stdin=subprocess.DEVNULL,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            return ()
        if completed.returncode != 0:
            return ()
        names = [line.strip() for line in (completed.stdout or "").splitlines()]
    return tuple(sorted(name for name in names if _is_x11_socket_name(name)))


# A host command gets its environment from Flatpak's session helper. SteamOS
# starts that helper in Gaming Mode without DISPLAY and the rest of the
# gamescope session, so wLib passes them on.
_GAMING_MODE_ENV = frozenset(
    (
        "DISPLAY",
        "ENABLE_GAMESCOPE_WSI",
        "SDL_VIDEO_MINIMIZE_ON_FOCUS_LOSS",
        "VKD3D_SWAPCHAIN_LATENCY_FRAMES",
        "XDG_CURRENT_DESKTOP",
        "XDG_SESSION_TYPE",
        "vk_xwayland_wait_ready",
    )
)
_GAMING_MODE_ENV_PREFIXES = ("GAMESCOPE_", "STEAM_GAMESCOPE_")


def _is_gaming_mode_env_var(name: str) -> bool:
    return name in _GAMING_MODE_ENV or name.startswith(_GAMING_MODE_ENV_PREFIXES)


def _steam_reaper_command() -> list[str]:
    """Steam's own wrapper that ties a program to the app Steam started.

    In Gaming Mode gamescope only shows windows of the app that Steam runs, and
    finds the app by the `reaper SteamLaunch AppId=` process above the window's
    process. A host command of the Flatpak is not below the one Steam started,
    so it gets its own. Empty when Steam did not start wLib.
    """
    app_id = steam_env.launched_app_id()
    root = steam_env.steam_root() if app_id else None
    if root is None:
        return []
    reaper = root / "ubuntu12_32/reaper"
    if not os.access(reaper, os.X_OK):
        return []
    return [str(reaper), "SteamLaunch", f"AppId={app_id}", "--"]


def host_command(
    cmd: Sequence[str],
    env: Mapping[str, str] | None = None,
    cwd: str | None = None,
    supervise: bool = False,
    *,
    keep_exit_code: bool = False,
    watch_bus: bool = True,
) -> list[str]:
    """Prefix `cmd` so it runs on the host when inside Flatpak (design D4/D5).

    `watch_bus=False` leaves out `--watch-bus`, so the host process keeps
    running after wLib quits (a browser that wLib started, for example).

    Outside Flatpak the command is returned unchanged. Inside, the result is
    `env -u LD_LIBRARY_PATH flatpak-spawn --host --watch-bus --directory=<cwd or home>
    [--env=K=V ...] -- <cmd>`, where only env vars that differ from `os.environ` are passed and
    sandbox-only vars are never forwarded. With `supervise=True` the host-side
    command is wrapped in a small `sh`/`setsid` supervisor so process-group
    tracking keeps working across the sandbox boundary. The supervisor exits
    with 0; with `keep_exit_code=True` it exits with the command's exit code.
    A caller that reads the exit code needs that, or each failure looks like a
    success.

    In Steam's Gaming Mode the variables of the gamescope session are passed too,
    and a supervised command runs under Steam's reaper, so its window shows.
    """
    base = [str(part) for part in cmd]
    if not is_flatpak():
        return base
    gaming_mode = steam_env.gaming_mode()
    if gaming_mode and supervise:
        base = [*_steam_reaper_command(), *base]
    inner: list[str] = base
    if supervise:
        script = _HOST_SUPERVISOR_SCRIPT
        if keep_exit_code:
            script += _HOST_SUPERVISOR_EXIT_CODE
        inner = ["sh", "-c", script, "sh", *base]
    argv: list[str] = [
        *_FLATPAK_SPAWN,
        *(["--watch-bus"] if watch_bus else []),
        _host_directory_arg(cwd),
    ]
    if env:
        for key, value in env.items():
            if _is_sandbox_only_env_var(key):
                continue
            if (
                os.environ.get(key) == value
                and key not in ("LD_PRELOAD", "SteamAppId", "SteamGameId")
                and not (gaming_mode and _is_gaming_mode_env_var(key))
            ):
                continue
            argv.append(f"--env={key}={value}")
    argv.append("--")
    argv.extend(inner)
    return argv


def no_console_window() -> int:
    """`creationflags` that keep a console helper tool from opening a window.

    The Windows build is a windowed app with no console, so every console
    program it starts (7z, SbieIni, taskkill, powershell) would otherwise
    pop up its own terminal window. Zero everywhere else.
    """
    if not is_windows():
        return 0
    return int(cast(int, getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)))


# SHGetKnownFolderPath IDs; the user can move these folders (OneDrive moves
# Documents by default), so a path under the profile can be the wrong one.
WINDOWS_FOLDER_DOCUMENTS = "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"
WINDOWS_FOLDER_SAVED_GAMES = "{4C5C32FF-BB9D-43B0-B5B4-2D72E54EAAA4}"
WINDOWS_FOLDER_DOWNLOADS = "{374DE290-123F-4565-9164-39C4925E467B}"


def windows_known_folder(folder_id: str) -> str:
    """The current path of a Windows known folder, or "" when unavailable."""
    if not is_windows():
        return ""
    try:
        import ctypes
        import uuid
        from ctypes import wintypes

        @final
        class _Guid(ctypes.Structure):
            _fields_ = [
                ("data1", wintypes.DWORD),
                ("data2", wintypes.WORD),
                ("data3", wintypes.WORD),
                ("data4", ctypes.c_ubyte * 8),
            ]

        raw = uuid.UUID(folder_id).bytes_le
        guid = _Guid.from_buffer_copy(raw)
        load_dll = cast(type[ctypes.CDLL], getattr(ctypes, "WinDLL"))
        shell32 = load_dll("shell32")
        ole32 = load_dll("ole32")
        path = ctypes.c_wchar_p()
        result = cast(
            int,
            shell32.SHGetKnownFolderPath(
                ctypes.byref(guid), 0, None, ctypes.byref(path)
            ),
        )
        try:
            if result != 0 or not path.value:
                return ""
            return str(path.value)
        finally:
            _ = cast(object, ole32.CoTaskMemFree(path))
    except Exception:
        return ""


def _posix_language(locale: str) -> str:
    """ "de-AT" for "de_AT.UTF-8@euro"."""
    name, _, variant = locale.partition("@")
    language, *region = name.partition(".")[0].replace("-", "_").split("_")
    script = {"latin": "Latn", "cyrillic": "Cyrl"}.get(
        variant.lower()
    )  # i18n-ignore: codes of scripts
    return "-".join([language, *([script] if script else []), *region])


def _windows_languages() -> list[str]:
    """The preferred display languages of the user, the first one first."""
    import ctypes

    load_dll = cast(type[ctypes.CDLL], getattr(ctypes, "WinDLL"))
    kernel32 = load_dll("kernel32")
    names_like_en_us = 0x8  # MUI_LANGUAGE_NAME
    count, size = ctypes.c_ulong(), ctypes.c_ulong()
    arguments = (names_like_en_us, ctypes.byref(count))
    if not cast(
        int,
        kernel32.GetUserPreferredUILanguages(*arguments, None, ctypes.byref(size)),
    ):
        return []
    # Names with a zero after each, and one more zero at the end.
    names = ctypes.create_unicode_buffer(size.value)
    if not cast(
        int,
        kernel32.GetUserPreferredUILanguages(*arguments, names, ctypes.byref(size)),
    ):
        return []
    return [name for name in ctypes.wstring_at(names, size.value).split("\0") if name]


def preferred_languages(
    *, platform: str | None = None, environ: Mapping[str, str] | None = None
) -> list[str]:
    """The languages that the user chose for this computer, like "de-AT", the
    first one first. Empty when the computer names none."""
    if is_windows(platform):
        try:
            return _windows_languages()
        except Exception as exc:
            print(f"[wLib] Could not read the languages of Windows: {exc}")
            return []
    env = _environment(environ)
    # The order of gettext: the first variable that is set is the locale, and
    # LANGUAGE is a list that goes first, but not for the locale C.
    names = ("LC_ALL", "LC_MESSAGES", "LANG")
    locale = next((value for name in names if (value := env.get(name))), "")
    if _is_c_locale(locale):
        return []
    found: list[str] = []
    for entry in [*env.get("LANGUAGE", "").split(":"), locale]:
        if not entry.strip():
            continue
        if _is_c_locale(entry):
            # The user wants untranslated text before what follows.
            found.append("en")
            break
        found.append(_posix_language(entry.strip()))
    return list(dict.fromkeys(found))


def _is_c_locale(locale: str) -> bool:
    return locale.strip().partition(".")[0].upper() in {"", "C", "POSIX"}


def open_windows_system_target(
    target: str, *, platform: str | None = None
) -> tuple[bool, str]:
    if not is_windows(platform):
        return False, msg(
            "settings.message.windows_system_associations_unavailable_on_host"
        )

    startfile = getattr(os, "startfile", None)
    if not callable(startfile):
        return False, msg("settings.message.windows_system_association_api_unavailable")

    try:
        _ = startfile(target)
    except OSError as exc:
        return False, str(exc)
    return True, ""

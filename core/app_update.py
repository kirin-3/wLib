# SPDX-License-Identifier: GPL-3.0-or-later
"""In-app update of wLib itself: the pure logic, with no bridge imports.

The bridge mixin (``core/api_mixins/app_update.py``) runs these steps on its
worker thread. ``main.py`` uses the start options and the portable swap helper.

The start options ``--after-update <pid>`` and
``--apply-update <install> --wait-pid <pid> [--relaunch]`` are a contract
between versions: version N starts version N+1 with them. Later versions may
add options, but must accept these.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Literal, Protocol, cast
from urllib.parse import quote, urlsplit

from core.messages import (
    Message,
    msg,
    read_message,
    size_text,
    to_record,
)

REPO = "kirin-3/wLib"
SUMS_ASSET = "SHA256SUMS.txt"
TEST_SERVER_ENV = "WLIB_UPDATE_TEST_SERVER"
INSTALL_KIND_FILE = "install-kind"
VERSION_FILE = "VERSION"
MSI_REGISTRY_KEY = r"Software\wLib\wLib"
MSI_REGISTRY_VALUE = "InstallPath"
STAGING_DIR_NAME = "app-update"
PENDING_FILE_NAME = "app-update-pending.json"
RESULT_FILE_NAME = "app-update-result.json"
APPIMAGE_PART_PREFIX = ".wlib-update-"
PART_SUFFIX = ".part"
# The portable copy can share its folder with the user's own files: its ZIP has
# no folder of its own, so "Extract here" puts wLib.exe beside the games. An
# update may move or delete only these names, and its own two folders below.
PORTABLE_NAMES = ("_internal", "wLib.exe", INSTALL_KIND_FILE)
# Both are inside the install folder, under names that only wLib uses.
PORTABLE_STAGED_NAME = ".wlib-app-update"
PORTABLE_OLD_PREFIX = ".wlib-app-old-"
# Versions up to 2.0.0 stage in `<install>.update`, beside the install folder.
LEGACY_UPDATE_SUFFIX = ".update"
# Written before a restart for an update while the window is hidden, so the new
# version starts hidden too. The arguments of the helper and the MSI are a
# contract between versions; this file is not.
HIDDEN_RESTART_FILE_NAME = "app-update-hidden.json"
HIDDEN_RESTART_SECONDS = 15 * 60.0
AFTER_UPDATE_ARG = "--after-update"
APPLY_UPDATE_ARG = "--apply-update"
WAIT_PID_ARG = "--wait-pid"
RELAUNCH_ARG = "--relaunch"
PID_WAIT_SECONDS = 60.0
USER_AGENT = "wLib-AppUpdater"

InstallKind = Literal[
    "appimage", "windows-portable", "windows-msi", "deb", "rpm", "other"
]
UpdateMethod = Literal[
    "appimage", "windows-portable", "windows-msi", "deb", "rpm", "release-page"
]
OsFamily = Literal["debian", "fedora", "suse", "unknown"]

UPDATABLE_KINDS: frozenset[str] = frozenset(
    {"appimage", "windows-portable", "windows-msi", "deb", "rpm"}
)

# The release asset name ends with this for each install kind. The Linux
# names come from scripts/build.sh (`wLib-vX.Y.Z-linux-x86_64.deb`), the
# Windows names from scripts/build-windows.ps1.
ASSET_SUFFIXES: dict[str, str] = {
    "appimage": "-x86_64.AppImage",
    "windows-portable": "-windows-x64-portable.zip",
    "windows-msi": "-windows-x64.msi",
    "deb": "-linux-x86_64.deb",
    "rpm": "-linux-x86_64.rpm",
}

PACKAGE_MIME_TYPES: dict[str, str] = {
    "deb": "application/vnd.debian.binary-package",
    "rpm": "application/x-rpm",
}

# Installer apps that are known to install a local package file. Anything
# else (archive managers, App Center) is never used.
INSTALLER_ALLOWLIST: tuple[str, ...] = (
    "gnome-software-local-file-packagekit.desktop",
    "org.kde.discover.desktop",
    "gdebi.desktop",
    "captain.desktop",
    "qapt-deb-installer.desktop",
)


class AppUpdateError(Exception):
    """An update step failed; the message is plain words for the UI."""

    def __init__(self, message: str, code: str = "update_failed") -> None:
        super().__init__(message)
        self.code: str = code


class DownloadCancelled(AppUpdateError):
    def __init__(self) -> None:
        super().__init__(msg("news.message.update_canceled"), "cancelled")


# ── Install kind ────────────────────────────────────────────────────────────


def _default_flatpak() -> bool:
    from core.host_platform import is_flatpak

    return is_flatpak()


def read_msi_install_path() -> str | None:
    """`HKCU\\Software\\wLib\\wLib\\InstallPath`, which the MSI writes, or None."""
    if sys.platform != "win32":
        return None
    try:
        import winreg  # pyright: ignore[reportUnreachable]

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, MSI_REGISTRY_KEY) as key:
            value = cast(
                tuple[object, int], winreg.QueryValueEx(key, MSI_REGISTRY_VALUE)
            )[0]
    except OSError:
        return None
    return value if isinstance(value, str) and value.strip() else None


def _same_folder(left: str, right: str) -> bool:
    def norm(path: str) -> str:
        return os.path.normcase(os.path.normpath(os.path.abspath(path.strip())))

    return norm(left) == norm(right)


def read_install_marker(exe_dir: str) -> str:
    """The text of `<exe folder>/install-kind`, or "" when it is missing."""
    try:
        with open(os.path.join(exe_dir, INSTALL_KIND_FILE), encoding="utf-8") as f:
            return f.read(64).strip().lower()
    except (OSError, UnicodeDecodeError):
        return ""


def detect_install_kind(
    *,
    environ: Mapping[str, str] | None = None,
    frozen: bool | None = None,
    executable: str | None = None,
    platform: str | None = None,
    flatpak: bool | None = None,
    read_registry: Callable[[], str | None] | None = None,
) -> InstallKind:
    """How this wLib was installed (design D1). Unsure means "other"."""
    env = os.environ if environ is None else environ
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    exe = sys.executable if executable is None else executable
    host = sys.platform if platform is None else platform
    in_flatpak = _default_flatpak() if flatpak is None else flatpak
    if in_flatpak or not is_frozen:
        return "other"
    exe_dir = os.path.dirname(os.path.abspath(exe))
    if host == "win32":
        registry = read_msi_install_path if read_registry is None else read_registry
        install_path = registry()
        if install_path and _same_folder(install_path, exe_dir):
            return "windows-msi"
        if read_install_marker(exe_dir) == "portable":
            return "windows-portable"
        return "other"
    if str(env.get("APPIMAGE") or "").strip():
        return "appimage"
    marker = read_install_marker(exe_dir)
    if marker == "deb":
        return "deb"
    if marker == "rpm":
        return "rpm"
    return "other"


NIX_STORE_PREFIX = "/nix/store/"
PACMAN_LOCAL_DB = "/var/lib/pacman/local"
SYSTEM_APP_DIR = "/opt/wlib"
_PACMAN_WLIB_ENTRY = re.compile(r"^wlib(?:-bin|-git)?-\d")


def _pacman_has_wlib(db: str) -> bool:
    """True when pacman lists a wLib package (the AUR `wlib-bin`, for example)."""
    try:
        names = os.listdir(db)
    except OSError:
        return False
    return any(_PACMAN_WLIB_ENTRY.match(name) for name in names)


def other_install_hint(
    *,
    frozen: bool | None = None,
    executable: str | None = None,
    platform: str | None = None,
    flatpak: bool | None = None,
    source_file: str | None = None,
    pacman_db: str = PACMAN_LOCAL_DB,
) -> str:
    """How the user updates an install that wLib cannot update by itself.

    The card shows it after "wLib cannot update itself here.".
    """
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    exe = os.path.abspath(sys.executable if executable is None else executable)
    host = sys.platform if platform is None else platform
    in_flatpak = _default_flatpak() if flatpak is None else flatpak
    source = os.path.abspath(__file__ if source_file is None else source_file)
    if in_flatpak:
        return msg("news.message.install_new_flatpak_file_from_release")
    if host != "win32" and (
        source.startswith(NIX_STORE_PREFIX) or exe.startswith(NIX_STORE_PREFIX)
    ):
        return msg("news.message.update_with_nix")
    if not is_frozen:
        return msg("news.message.runs_from_source")
    if (
        host != "win32"
        and os.path.dirname(exe) == SYSTEM_APP_DIR
        and _pacman_has_wlib(pacman_db)
    ):
        return msg("news.message.update_with_aur_helper_for_example")
    return msg("news.message.download_new_version_from_release_page")


def update_method_for(kind: str) -> UpdateMethod:
    if kind == "appimage":
        return "appimage"
    if kind == "windows-portable":
        return "windows-portable"
    if kind == "windows-msi":
        return "windows-msi"
    if kind == "deb":
        return "deb"
    if kind == "rpm":
        return "rpm"
    return "release-page"


# ── Release URLs and asset choice ──────────────────────────────────────────


def update_test_server(environ: Mapping[str, str] | None = None) -> str | None:
    """`WLIB_UPDATE_TEST_SERVER` when it is `http://127.0.0.1:<port>`, else None."""
    env = os.environ if environ is None else environ
    raw = str(env.get(TEST_SERVER_ENV) or "").strip().rstrip("/")
    if not raw:
        return None
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "http" or parts.hostname != "127.0.0.1" or port is None:
        return None
    if parts.path or parts.query or parts.fragment or parts.username:
        return None
    return f"http://127.0.0.1:{port}"


def releases_api_url(environ: Mapping[str, str] | None = None) -> str:
    base = update_test_server(environ) or "https://api.github.com"
    return f"{base}/repos/{REPO}/releases?per_page=30"


def asset_url_prefix(tag: str, environ: Mapping[str, str] | None = None) -> str:
    base = update_test_server(environ) or "https://github.com"
    return f"{base}/{REPO}/releases/download/{quote(tag, safe='')}/"


def asset_url_allowed(
    url: str, tag: str, name: str, environ: Mapping[str, str] | None = None
) -> bool:
    """True only for `<prefix>/<tag>/<name>` of the wLib repository (design D3)."""
    if not name or "/" in name or "\\" in name or name in {".", ".."}:
        return False
    prefix = asset_url_prefix(tag, environ)
    return url in {prefix + name, prefix + quote(name, safe="")}


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    url: str
    size: int


@dataclass(frozen=True)
class UpdatePlan:
    method: UpdateMethod
    version: str
    tag: str
    asset: ReleaseAsset
    sums: ReleaseAsset


def parse_release_assets(assets: object) -> list[ReleaseAsset]:
    parsed: list[ReleaseAsset] = []
    if not isinstance(assets, list):
        return parsed
    for item in cast(list[object], assets):
        if not isinstance(item, dict):
            continue
        asset = cast(dict[str, object], item)
        size = asset.get("size")
        parsed.append(
            ReleaseAsset(
                name=str(asset.get("name") or ""),
                url=str(asset.get("browser_download_url") or asset.get("url") or ""),
                size=size if isinstance(size, int) and size >= 0 else 0,
            )
        )
    return parsed


def plan_update(
    kind: str,
    tag: str,
    assets: Sequence[ReleaseAsset],
    environ: Mapping[str, str] | None = None,
) -> UpdatePlan | str:
    """The asset to download for `kind`, or the reason the release page is used."""
    suffix = ASSET_SUFFIXES.get(kind)
    if suffix is None:
        return msg("news.message.wlib_cannot_update_kind_of_install")
    matches = [asset for asset in assets if asset.name.endswith(suffix)]
    if not matches:
        return msg("news.message.release_has_no_file_for_install")
    if len(matches) > 1:
        return msg("news.message.release_has_more_than_one_file")
    asset = matches[0]
    sums = [a for a in assets if a.name == SUMS_ASSET]
    if len(sums) != 1:
        return msg("news.message.release_has_no_checksum_file")
    for item in (asset, sums[0]):
        if not asset_url_allowed(item.url, tag, item.name, environ):
            return msg("news.message.release_file_not_on_wlib_release")
    return UpdatePlan(
        method=update_method_for(kind),
        version=tag.removeprefix("v"),
        tag=tag,
        asset=asset,
        sums=sums[0],
    )


# ── Checksums ───────────────────────────────────────────────────────────────

_SUMS_LINE = re.compile(r"^([0-9a-fA-F]{64}) [ *](.+)$")


def parse_sha256sums(text: str) -> dict[str, list[str]]:
    """File name to the hashes listed for it (a name can be listed twice)."""
    result: dict[str, list[str]] = {}
    for raw in text.splitlines():
        line = raw.strip("\r\n").lstrip("﻿")
        match = _SUMS_LINE.match(line.strip())
        if match is None:
            continue
        name = match.group(2).strip()
        result.setdefault(name, []).append(match.group(1).lower())
    return result


def expected_sha256(text: str, name: str) -> str:
    """The one hash for `name`; raises AppUpdateError when there is not exactly one."""
    hashes = parse_sha256sums(text).get(name, [])
    if not hashes:
        raise AppUpdateError(
            msg("news.message.checksum_file_does_not_list_update"), "checksum_missing"
        )
    if len(hashes) > 1:
        raise AppUpdateError(
            msg("news.message.checksum_file_lists_update_file_more"),
            "checksum_missing",
        )
    return hashes[0]


def sha256_file(path: str, cancel: threading.Event | None = None) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            if cancel is not None and cancel.is_set():
                raise DownloadCancelled()
            digest.update(chunk)
    return digest.hexdigest()


def verify_sha256(
    path: str, expected: str, cancel: threading.Event | None = None
) -> None:
    """Delete `path` and raise when its SHA-256 differs from `expected`."""
    actual = sha256_file(path, cancel)
    if actual != expected.lower():
        remove_file(path)
        raise AppUpdateError(
            msg("news.message.download_damaged_checksum_does_not_match"),
            "checksum_mismatch",
        )


# ── Download ────────────────────────────────────────────────────────────────


class _Response(Protocol):
    status: int
    headers: Mapping[str, str]

    def read(self, amt: int = ..., /) -> bytes: ...
    def read1(self, amt: int = ..., /) -> bytes: ...
    def __enter__(self) -> _Response: ...
    def __exit__(self, *args: object) -> None: ...


Opener = Callable[[urllib.request.Request, float], _Response]


def _default_opener(request: urllib.request.Request, timeout: float) -> _Response:
    return cast(_Response, urllib.request.urlopen(request, timeout=timeout))


def fetch_text(
    url: str, *, opener: Opener | None = None, timeout: float = 30, limit: int = 1 << 20
) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    open_url = _default_opener if opener is None else opener
    try:
        with open_url(request, timeout) as response:
            data = response.read(limit + 1)
    except OSError as exc:
        raise AppUpdateError(
            msg("news.message.could_not_download_checksum_file", reason=exc), "network"
        ) from exc
    if len(data) > limit:
        raise AppUpdateError(msg("news.message.checksum_file_too_large"), "network")
    return data.decode("utf-8", errors="replace")


def download_file(
    url: str,
    dest: str,
    *,
    on_progress: Callable[[int, int], None],
    cancel: threading.Event,
    expected_size: int = 0,
    opener: Opener | None = None,
    timeout: float = 30,
) -> None:
    """Download `url` to `dest` through `dest.part`; no partial file is left on failure."""
    part = dest + PART_SUFFIX
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    open_url = _default_opener if opener is None else opener
    done = 0
    try:
        with open_url(request, timeout) as response:
            header = str(response.headers.get("Content-Length") or "")
            total = int(header) if header.isdigit() else expected_size
            on_progress(0, total)
            with open(part, "wb") as out:
                while True:
                    if cancel.is_set():
                        raise DownloadCancelled()
                    # read1 returns what has arrived, so progress and Cancel
                    # do not wait for a full 256 KiB on a slow connection.
                    chunk = response.read1(256 * 1024)
                    if not chunk:
                        break
                    _ = out.write(chunk)
                    done += len(chunk)
                    on_progress(done, total)
        if total and done != total:
            raise AppUpdateError(
                msg("news.message.download_stopped_before_complete"), "network"
            )
        os.replace(part, dest)
    except AppUpdateError:
        remove_file(part)
        raise
    except OSError as exc:
        remove_file(part)
        if exc.errno == errno.ENOSPC:
            raise AppUpdateError(msg("news.message.disk_full"), "no_space") from exc
        raise AppUpdateError(
            msg("news.message.download_failed", reason=exc), "network"
        ) from exc
    except BaseException:
        remove_file(part)
        raise


def remove_file(path: str) -> None:
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError:
        pass


# ── Folders and space ───────────────────────────────────────────────────────


def writable_folder_problem(folder: str, needed_bytes: int = 0) -> str | None:
    """Why wLib cannot write `needed_bytes` into `folder`, or None."""
    if not os.path.isdir(folder):
        return msg("news.message.folder_does_not_exist", folder=folder)
    probe = os.path.join(folder, f".wlib-write-test-{os.getpid()}")
    try:
        with open(probe, "wb"):
            pass
    except OSError:
        return msg("news.message.wlib_cannot_write", folder=folder)
    finally:
        remove_file(probe)
    if needed_bytes > 0:
        try:
            free = shutil.disk_usage(folder).free
        except OSError:
            free = needed_bytes
        if free < needed_bytes:
            need_mb = max(1, needed_bytes // (1024 * 1024))
            return msg(
                "news.message.needs_free_space",
                folder=folder,
                size=size_text(need_mb, "mb", 0),
            )
    return None


# ── Linux distribution and manual install command ──────────────────────────


def parse_os_release(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        try:
            parts = shlex.split(value)
        except ValueError:
            parts = [value.strip("\"'")]
        values[key.strip()] = " ".join(parts)
    return values


def read_os_release(
    paths: Sequence[str] = ("/etc/os-release", "/usr/lib/os-release"),
) -> dict[str, str]:
    for path in paths:
        try:
            with open(path, encoding="utf-8") as f:
                return parse_os_release(f.read())
        except (OSError, UnicodeDecodeError):
            continue
    return {}


def os_family(release: Mapping[str, str]) -> OsFamily:
    words = set(f"{release.get('ID', '')} {release.get('ID_LIKE', '')}".lower().split())
    if any("suse" in word for word in words):
        return "suse"
    if words & {"debian", "ubuntu", "linuxmint", "pop", "elementary"}:
        return "debian"
    if words & {"fedora", "rhel", "centos", "rocky", "almalinux", "nobara"}:
        return "fedora"
    return "unknown"


def manual_install_command(family: str, path: str) -> str:
    """The install command for `path`, or "" for an unknown family."""
    quoted = shlex.quote(path)
    if family == "debian":
        return f"sudo apt install {quoted}"  # i18n-ignore: a command
    if family == "fedora":
        return f"sudo dnf install {quoted}"  # i18n-ignore: a command
    if family == "suse":
        return f"sudo zypper install --allow-unsigned-rpm {quoted}"  # i18n-ignore: a command
    return ""


# ── Installer app choice (gio) ─────────────────────────────────────────────


def parse_gio_mime(output: str) -> list[str]:
    """Default app, then the registered apps, in order, from `gio mime <type>`."""
    apps: list[str] = []
    section = ""
    for raw in output.splitlines():
        if not raw.strip():
            continue
        if raw[0] in " \t":
            if section == "registered":
                apps.append(raw.strip())
            continue
        line = raw.strip()
        lowered = line.lower()
        if lowered.startswith("default application for"):
            section = ""
            _, sep, app = line.rpartition(": ")
            if sep and app.strip():
                apps.append(app.strip())
        elif lowered.startswith("registered applications"):
            section = "registered"
        else:
            section = ""
    seen: set[str] = set()
    ordered: list[str] = []
    for app in apps:
        if app not in seen:
            seen.add(app)
            ordered.append(app)
    return ordered


def pick_installer(apps: Sequence[str]) -> str | None:
    for app in apps:
        if app in INSTALLER_ALLOWLIST:
            return app
    return None


def application_dirs(
    environ: Mapping[str, str] | None = None, home: str | None = None
) -> list[str]:
    env = os.environ if environ is None else environ
    user_home = os.path.expanduser(home or "~")
    data_home = str(env.get("XDG_DATA_HOME") or "").strip() or os.path.join(
        user_home, ".local", "share"
    )
    data_dirs = (
        str(env.get("XDG_DATA_DIRS") or "").strip() or "/usr/local/share:/usr/share"
    )
    roots = [data_home, *[d for d in data_dirs.split(":") if d]]
    return [os.path.join(root, "applications") for root in roots]


def find_desktop_file(
    app_id: str, environ: Mapping[str, str] | None = None, home: str | None = None
) -> str | None:
    if not app_id or "/" in app_id or not app_id.endswith(".desktop"):
        return None
    for folder in application_dirs(environ, home):
        candidate = os.path.join(folder, app_id)
        if os.path.isfile(candidate):
            return candidate
    return None


def downloads_dir(
    environ: Mapping[str, str] | None = None, home: str | None = None
) -> str:
    """`XDG_DOWNLOAD_DIR` from `user-dirs.dirs`, else `~/Downloads`."""
    env = os.environ if environ is None else environ
    user_home = os.path.abspath(os.path.expanduser(home or "~"))
    config_home = str(env.get("XDG_CONFIG_HOME") or "").strip() or os.path.join(
        user_home, ".config"
    )
    fallback = os.path.join(user_home, "Downloads")
    try:
        with open(os.path.join(config_home, "user-dirs.dirs"), encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError):
        return fallback
    for raw in text.splitlines():
        line = raw.strip()
        if not line.startswith("XDG_DOWNLOAD_DIR="):
            continue
        value = line.partition("=")[2].strip().strip('"')
        if value.startswith("$HOME"):
            value = user_home + value[len("$HOME") :]
        if not os.path.isabs(value) or os.path.normpath(value) == user_home:
            return fallback
        return os.path.normpath(value)
    return fallback


# ── AppImage ────────────────────────────────────────────────────────────────


def appimage_part_path(appimage: str, version: str) -> str:
    safe = re.sub(r"[^0-9A-Za-z._-]", "_", version)
    return os.path.join(
        os.path.dirname(os.path.abspath(appimage)),
        f"{APPIMAGE_PART_PREFIX}{safe}{PART_SUFFIX}",
    )


def install_appimage(new_file: str, appimage: str) -> None:
    """Make `new_file` executable and put it at the AppImage path in one step."""
    try:
        mode = stat.S_IMODE(os.stat(appimage).st_mode)
    except OSError:
        mode = 0o755
    os.chmod(new_file, mode | 0o755)
    os.replace(new_file, appimage)


# ── Windows portable swap ──────────────────────────────────────────────────


@dataclass
class SwapResult:
    success: bool
    error: str = ""


def _retry(
    action: Callable[[], None],
    *,
    attempts: int,
    sleep: Callable[[float], None],
    delay: float,
) -> None:
    for attempt in range(1, attempts + 1):
        try:
            action()
            return
        except OSError:
            if attempt == attempts:
                raise
            sleep(delay)


def _copy_item(src: str, dst: str) -> object:
    if os.path.isdir(src):
        return shutil.copytree(src, dst)
    return shutil.copy2(src, dst)


def portable_staging_path(install: str) -> str:
    return os.path.join(os.path.normpath(install), PORTABLE_STAGED_NAME)


def apply_portable_swap(
    install: str,
    staging: str,
    *,
    wait_for_exit: Callable[[], bool],
    sleep: Callable[[float], None] = time.sleep,
    attempts: int = 10,
    delay: float = 0.5,
    copy_item: Callable[[str, str], object] = _copy_item,
    rename: Callable[[str, str], None] = os.rename,
) -> SwapResult:
    """Replace wLib's own files in `install` with a copy of `staging`. Rolls back
    on failure.

    The install folder itself is never renamed: it can hold the user's files, and
    Windows refuses while it is the working directory of a process. This helper
    has it as its own when the user started wLib with a double-click."""
    install = os.path.normpath(install)
    if not wait_for_exit():
        return SwapResult(False, msg("news.message.old_wlib_did_not_close"))
    try:
        new_names = os.listdir(staging)
    except OSError:
        new_names = []
    if "wLib.exe" not in new_names:
        return SwapResult(False, msg("news.message.new_version_missing"))
    old = os.path.join(install, f"{PORTABLE_OLD_PREFIX}{os.getpid()}")
    moved: list[str] = []

    def move(src: str, dst: str) -> None:
        _retry(lambda: rename(src, dst), attempts=attempts, sleep=sleep, delay=delay)

    def restore() -> str:
        """Put the moved files back; returns why that failed, or ""."""
        try:
            while moved:
                move(os.path.join(old, moved[-1]), os.path.join(install, moved[-1]))
                _ = moved.pop()
        except OSError as exc:
            return msg(
                "news.message.update_failed_and_old_version", folder=old, reason=exc
            )
        with contextlib.suppress(OSError):
            os.rmdir(old)
        return ""

    try:
        shutil.rmtree(old, ignore_errors=True)
        os.mkdir(old)
        for name in dict.fromkeys((*PORTABLE_NAMES, *new_names)):
            if os.path.lexists(os.path.join(install, name)):
                move(os.path.join(install, name), os.path.join(old, name))
                moved.append(name)
    except OSError as exc:
        return SwapResult(
            False,
            restore() or msg("news.message.file_in_use", reason=exc.strerror or exc),
        )
    try:
        for name in new_names:
            _ = copy_item(os.path.join(staging, name), os.path.join(install, name))
    except (OSError, shutil.Error) as exc:
        for name in new_names:
            _ = _remove_path(os.path.join(install, name))
        return SwapResult(
            False,
            restore() or msg("news.message.could_not_copy_new_version", reason=exc),
        )
    return SwapResult(True)


# ── Pending update and result files ────────────────────────────────────────


@dataclass
class PendingUpdate:
    """A Windows update staged to finish after wLib exits (portable or MSI)."""

    kind: str
    version: str
    from_version: str
    # Portable: the folder with the unpacked new version. MSI: the MSI file.
    path: str
    install: str = ""
    log_path: str = ""
    relaunch: bool = False
    launched: bool = False


def _read_json(path: str) -> dict[str, object] | None:
    try:
        with open(path, encoding="utf-8") as f:
            data = cast(object, json.load(f))
    except (OSError, ValueError):
        return None
    return cast(dict[str, object], data) if isinstance(data, dict) else None


def write_json_atomic(path: str, payload: Mapping[str, object]) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dict(payload), f)
    os.replace(tmp, path)


def read_pending(path: str) -> PendingUpdate | None:
    data = _read_json(path)
    if data is None:
        return None
    kind = data.get("kind")
    if kind not in ("windows-portable", "windows-msi"):
        return None
    return PendingUpdate(
        kind=str(kind),
        version=str(data.get("version") or ""),
        from_version=str(data.get("from_version") or ""),
        path=str(data.get("path") or ""),
        install=str(data.get("install") or ""),
        log_path=str(data.get("log_path") or ""),
        relaunch=data.get("relaunch") is True,
        launched=data.get("launched") is True,
    )


def write_pending(path: str, pending: PendingUpdate) -> None:
    write_json_atomic(path, cast(dict[str, object], asdict(pending)))


def read_result(path: str) -> dict[str, object] | None:
    return _read_json(path)


def write_hidden_restart(path: str, version: str, now: float) -> None:
    write_json_atomic(path, {"version": version, "at": now})


HiddenRestart = Literal["none", "hidden", "failed"]


def take_hidden_restart(path: str, running_version: str, now: float) -> HiddenRestart:
    """Read and remove what a hidden wLib left before it restarted for an
    update: "failed" when another version runs than the one it restarted for."""
    data = _read_json(path)
    remove_file(path)
    if data is None:
        return "none"
    at = data.get("at")
    if not isinstance(at, (int, float)) or not 0 <= now - at <= HIDDEN_RESTART_SECONDS:
        return "none"
    wanted = version_key(str(data.get("version") or ""))
    if wanted is not None and wanted == version_key(running_version):
        return "hidden"
    return "failed"


def finish_command(pending: PendingUpdate, pid: int) -> list[str]:
    """The command that finishes a staged Windows update after wLib exits."""
    if pending.kind == "windows-portable":
        command = [
            os.path.join(pending.path, "wLib.exe"),
            APPLY_UPDATE_ARG,
            pending.install,
            WAIT_PID_ARG,
            str(pid),
        ]
        if pending.relaunch:
            command.append(RELAUNCH_ARG)
        return command
    return [
        "msiexec",
        "/i",
        pending.path,
        "/passive",
        "/norestart",
        f"WLIB_RELAUNCH={1 if pending.relaunch else 0}",
        "/l*v",
        pending.log_path,
    ]


@dataclass
class StartupOutcome:
    """What the last update left behind, for the card (`failure`) and cleanup."""

    failure: dict[str, str] | None
    # The staged update is still waiting (wLib exited before it ran).
    pending: PendingUpdate | None
    keep_paths: list[str]


def resolve_startup_outcome(
    pending: PendingUpdate | None,
    result: Mapping[str, object] | None,
    running_version: str,
) -> StartupOutcome:
    failure: dict[str, str] | None = None
    keep: list[str] = []
    still_pending: PendingUpdate | None = None
    if result is not None and result.get("success") is False:
        failure = {
            "error": read_message(
                str(result.get("error") or ""), result.get("error_message")
            )
            or msg("news.message.update_did_not_finish"),
            "log_path": str(result.get("log_path") or ""),
            "version": str(result.get("version") or ""),
        }
    if pending is not None:
        if not pending.launched:
            # wLib closed before it could run the finish step (a crash). Keep
            # the staged files so the user can restart into the update.
            if pending.path and os.path.exists(pending.path):
                still_pending = pending
                keep.append(pending.path)
                if pending.log_path:
                    keep.append(pending.log_path)
        elif pending.kind == "windows-msi" and running_version == pending.from_version:
            failure = failure or {
                "error": msg("news.message.installer_did_not_finish"),
                "log_path": pending.log_path,
                "version": pending.version,
            }
            if pending.log_path:
                keep.append(pending.log_path)
    return StartupOutcome(failure=failure, pending=still_pending, keep_paths=keep)


# ── Startup cleanup ─────────────────────────────────────────────────────────


def _remove_path(path: str) -> bool:
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.remove(path)
    except FileNotFoundError:
        return False
    except OSError:
        return False
    return True


def _holds_only_wlib(folder: str) -> bool:
    """`folder` is an unpacked portable wLib with nothing else in it."""
    try:
        names = set(os.listdir(folder))
    except OSError:
        return False
    return "wLib.exe" in names and names <= set(PORTABLE_NAMES)


def cleanup_stale_update_files(
    *,
    staging_dir: str,
    keep: Sequence[str] = (),
    appimage: str = "",
    portable_install: str = "",
) -> list[str]:
    """Remove update leftovers that no pending update names (design D4)."""
    keep_norm = {os.path.normcase(os.path.normpath(path)) for path in keep if path}

    def kept(path: str) -> bool:
        return os.path.normcase(os.path.normpath(path)) in keep_norm

    removed: list[str] = []
    candidates: list[str] = []
    if appimage:
        folder = os.path.dirname(os.path.abspath(appimage))
        try:
            names = os.listdir(folder)
        except OSError:
            names = []
        candidates.extend(
            os.path.join(folder, name)
            for name in names
            if name.startswith(APPIMAGE_PART_PREFIX) and name.endswith(PART_SUFFIX)
        )
    if portable_install:
        base = os.path.normpath(portable_install)
        try:
            names = os.listdir(base)
        except OSError:
            names = []
        candidates.extend(
            os.path.join(base, name)
            for name in names
            if name == PORTABLE_STAGED_NAME or name.startswith(PORTABLE_OLD_PREFIX)
        )
        if _holds_only_wlib(base + LEGACY_UPDATE_SUFFIX):
            candidates.append(base + LEGACY_UPDATE_SUFFIX)
    try:
        staged = os.listdir(staging_dir)
    except OSError:
        staged = []
    candidates.extend(os.path.join(staging_dir, name) for name in staged)
    for path in candidates:
        if kept(path) or not os.path.lexists(path):
            continue
        if _remove_path(path):
            removed.append(path)
    return removed


# ── Version file and processes ─────────────────────────────────────────────


def read_installed_version(exe_dir: str) -> str:
    """The version in `<exe folder>/VERSION`, or ""."""
    try:
        with open(os.path.join(exe_dir, VERSION_FILE), encoding="utf-8") as f:
            return f.read(64).strip().removeprefix("v")
    except (OSError, UnicodeDecodeError):
        return ""


def version_key(version: str) -> tuple[int, int, int] | None:
    match = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", version.strip())
    if match is None:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def is_newer_version(candidate: str, running: str) -> bool:
    new, old = version_key(candidate), version_key(running)
    return new is not None and old is not None and new > old


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import _winapi  # pyright: ignore[reportUnreachable]

        synchronize = 0x00100000
        try:
            handle = _winapi.OpenProcess(synchronize, False, pid)
        except OSError:
            return False
        try:
            return _winapi.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT
        finally:
            _winapi.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
            fields = f.read().rpartition(")")[2].split()
        if fields and fields[0] in {"Z", "X"}:
            return False
    except OSError:
        pass
    return True


def wait_for_pid_exit(
    pid: int,
    timeout: float = PID_WAIT_SECONDS,
    *,
    alive: Callable[[int], bool] = pid_alive,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    interval: float = 0.2,
) -> bool:
    """True when `pid` exited within `timeout` seconds."""
    deadline = clock() + timeout
    while alive(pid):
        if clock() >= deadline:
            return False
        sleep(interval)
    return True


def parse_after_update_pid(argv: Sequence[str]) -> int | None:
    if AFTER_UPDATE_ARG not in argv:
        return None
    index = argv.index(AFTER_UPDATE_ARG)
    try:
        pid = int(argv[index + 1])
    except (IndexError, ValueError):
        return None
    return pid if pid > 0 else None


@dataclass(frozen=True)
class ApplyUpdateArgs:
    install: str
    wait_pid: int
    relaunch: bool


def parse_apply_update_args(argv: Sequence[str]) -> ApplyUpdateArgs | None:
    try:
        install = argv[argv.index(APPLY_UPDATE_ARG) + 1]
        wait_pid = int(argv[argv.index(WAIT_PID_ARG) + 1])
    except (ValueError, IndexError):
        return None
    if not install or install.startswith("--") or wait_pid <= 0:
        return None
    return ApplyUpdateArgs(install, wait_pid, RELAUNCH_ARG in argv)


def run_apply_update_helper(
    args: ApplyUpdateArgs,
    *,
    staging: str,
    result_path: str,
    spawn: Callable[[list[str]], int],
    own_pid: int,
    wait_for_exit: Callable[[], bool] | None = None,
) -> int:
    """The `--apply-update` helper: swap folders, write the result, maybe relaunch."""
    waiter = (
        (lambda: wait_for_pid_exit(args.wait_pid))
        if wait_for_exit is None
        else wait_for_exit
    )
    result = apply_portable_swap(args.install, staging, wait_for_exit=waiter)
    payload: dict[str, object] = {
        "success": result.success,
        "error": result.error,
        "version": read_installed_version(staging),
        "kind": "windows-portable",
    }
    if isinstance(result.error, Message):
        payload["error_message"] = to_record(result.error)
    try:
        write_json_atomic(result_path, payload)
    except OSError:
        pass
    if args.relaunch or not result.success:
        exe = os.path.join(args.install, "wLib.exe")
        if os.path.isfile(exe):
            try:
                _ = spawn([exe, AFTER_UPDATE_ARG, str(own_pid)])
            except OSError:
                pass
    return 0 if result.success else 1


def extract_zip(zip_path: str, dest: str, cancel: threading.Event) -> None:
    """Extract `zip_path` into a new `dest` folder; no partial folder stays on failure."""
    import zipfile

    if os.path.lexists(dest):
        shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest)
    root = os.path.realpath(dest)
    try:
        with zipfile.ZipFile(zip_path) as archive:
            for info in archive.infolist():
                if cancel.is_set():
                    raise DownloadCancelled()
                target = os.path.realpath(os.path.join(dest, info.filename))
                if target != root and not target.startswith(root + os.sep):
                    raise AppUpdateError(msg("news.message.update_archive_not_valid"))
                _ = archive.extract(info, dest)
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise


def zip_uncompressed_size(zip_path: str) -> int:
    import zipfile

    with zipfile.ZipFile(zip_path) as archive:
        return sum(info.file_size for info in archive.infolist())


# ── Paths and the release check fields ─────────────────────────────────────


@dataclass(frozen=True)
class UpdatePaths:
    """Where an update of this install is staged and recorded."""

    exe_dir: str
    appimage: str
    staging_dir: str
    pending: str
    result: str
    hidden_restart: str = ""


def default_paths() -> UpdatePaths:
    from core.host_platform import get_cache_dir, get_data_dir

    data = get_data_dir()
    return UpdatePaths(
        exe_dir=os.path.dirname(os.path.abspath(sys.executable)),
        appimage=str(os.environ.get("APPIMAGE") or ""),
        staging_dir=os.path.join(get_cache_dir(), STAGING_DIR_NAME),
        pending=os.path.join(data, PENDING_FILE_NAME),
        result=os.path.join(data, RESULT_FILE_NAME),
        hidden_restart=os.path.join(data, HIDDEN_RESTART_FILE_NAME),
    )


def _ensure_folder(folder: str) -> str | None:
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as exc:
        return msg(
            "news.message.wlib_cannot_create", folder=folder, reason=exc.strerror or exc
        )
    return None


def update_target_problem(kind: str, size: int, paths: UpdatePaths) -> str | None:
    """Why wLib cannot stage an update of `size` bytes for `kind`, or None (D4)."""
    if kind == "appimage":
        if not paths.appimage:
            return msg("news.message.wlib_cannot_find_appimage_file")
        return writable_folder_problem(
            os.path.dirname(os.path.abspath(paths.appimage)), size
        )
    if kind in ("windows-portable", "windows-msi"):
        if kind == "windows-portable":
            # The extracted copy and the old folder kept for a rollback.
            problem = writable_folder_problem(paths.exe_dir, size * 3)
            if problem:
                return problem
        return _ensure_folder(paths.staging_dir) or writable_folder_problem(
            paths.staging_dir, size
        )
    if kind in ("deb", "rpm"):
        downloads = downloads_dir()
        return _ensure_folder(downloads) or writable_folder_problem(downloads, size)
    return msg("news.message.wlib_cannot_update_kind_of_install")


def release_update_fields(
    kind: str, tag: str, assets: Sequence[ReleaseAsset], paths: UpdatePaths
) -> dict[str, object]:
    """`update_method` and the chosen asset for the app release check."""
    fields: dict[str, object] = {
        "install_kind": kind,
        "update_method": "release-page",
        "update_asset": None,
        "update_blocked_reason": "",
    }
    if kind not in UPDATABLE_KINDS:
        fields["update_blocked_reason"] = other_install_hint()
        return fields
    plan = plan_update(kind, tag, assets)
    if isinstance(plan, str):
        fields["update_blocked_reason"] = plan
        return fields
    problem = update_target_problem(kind, plan.asset.size, paths)
    if problem:
        fields["update_blocked_reason"] = problem
        return fields
    fields["update_method"] = plan.method
    fields["update_asset"] = {
        "name": plan.asset.name,
        "url": plan.asset.url,
        "size": plan.asset.size,
    }
    return fields


FLATPAK_APP_ID = "io.github.kirin_3.wLib"


def start_command(
    *,
    environ: Mapping[str, str] | None = None,
    frozen: bool | None = None,
    executable: str | None = None,
    platform: str | None = None,
    flatpak: bool | None = None,
    source_dir: str | None = None,
) -> list[str]:
    """The command that starts this wLib, for every kind of install. For
    Flatpak it is a command of the host."""
    env = os.environ if environ is None else environ
    exe = sys.executable if executable is None else executable
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    host = sys.platform if platform is None else platform
    if _default_flatpak() if flatpak is None else flatpak:
        return ["flatpak", "run", FLATPAK_APP_ID]
    if host == "win32" and is_frozen:
        return [exe]
    appimage = str(env.get("APPIMAGE") or "").strip()
    if is_frozen and appimage:
        return [appimage]
    folder = (
        os.path.dirname(os.path.abspath(exe))
        if is_frozen
        else source_dir or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )
    # Packages, also the Nix one, which is not frozen. A source run can inherit
    # the variable from another wLib.
    launcher = str(env.get("WLIB_LAUNCHER") or "").strip()
    if (
        launcher
        and os.path.isfile(launcher)
        and os.path.realpath(os.path.dirname(launcher)) == os.path.realpath(folder)
    ):
        return [launcher]
    if is_frozen:
        return [exe]
    return [exe, os.path.join(folder, "main.py")]


def restart_command(
    pid: int,
    *,
    environ: Mapping[str, str] | None = None,
    frozen: bool | None = None,
    executable: str | None = None,
    platform: str | None = None,
    flatpak: bool | None = None,
    source_dir: str | None = None,
) -> list[str]:
    """The command that starts this wLib again once process `pid` has ended."""
    from core.host_platform import host_command

    in_flatpak = _default_flatpak() if flatpak is None else flatpak
    command = start_command(
        environ=environ,
        frozen=frozen,
        executable=executable,
        platform=platform,
        flatpak=in_flatpak,
        source_dir=source_dir,
    )
    if in_flatpak:
        # The sandbox, with all its processes, ends with its first one, so the
        # host starts a new one. Process numbers mean nothing there: the new
        # wLib waits for the lock of the data folder.
        return host_command(command, watch_bus=False)
    return [*command, AFTER_UPDATE_ARG, str(pid)]


def spawn_detached(command: list[str]) -> int:
    """Start a process that outlives wLib, with no console window; returns its pid."""
    from core.host_platform import (
        host_tool_env,
        no_console_window,
        without_packaged_ca_bundle,
    )

    if sys.platform == "win32":
        flags = (  # pyright: ignore[reportUnreachable]
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            | no_console_window()
        )
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=flags,
        )
    else:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
            env=without_packaged_ca_bundle(host_tool_env()),
        )
    return process.pid

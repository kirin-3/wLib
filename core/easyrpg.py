# SPDX-License-Identifier: GPL-3.0-or-later
"""EasyRPG Player: find it, and install the pinned official build on request.

EasyRPG Player runs RPG Maker 2000/2003 games natively. wLib looks for the
player in this order: the Settings path, `easyrpg-player` on the host (Linux),
then wLib's own copy in `<data dir>/easyrpg/<version>/`. Flatpak installs of
EasyRPG are not used: they cannot run inside wLib's sandbox.

`install_easyrpg()` downloads the pinned official build only when the user asks
for it. The SHA-256 is checked before anything is extracted, the archive must
hold exactly the one expected file, and a failed install leaves nothing behind.
"""

from __future__ import annotations

import hashlib
import os
import platform as platform_module
import shutil
import ssl
import stat
import tarfile
import tempfile
import threading
import urllib.request
import zipfile
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from http.client import HTTPResponse
from typing import Literal, Protocol, TypedDict, cast

from core.host_platform import (
    get_default_wine_prefix,
    get_easyrpg_dir,
    get_host_name,
    host_which,
)
from core.messages import msg

EASYRPG_VERSION = "0.8.1.1"
EASYRPG_DOWNLOADS_PAGE = "https://easyrpg.org/player/downloads/"
PLAYER_PATH_SETTING = "easyrpg_player_path"
RTP_2000_SETTING = "easyrpg_rtp_2000"
RTP_2003_SETTING = "easyrpg_rtp_2003"
HOST_COMMAND = "easyrpg-player"

_DOWNLOAD_CHUNK_SIZE = 256 * 1024
# The archives are 5.7 MB and 6.4 MB; the players 16 MB and 21 MB.
_MAX_DOWNLOAD_BYTES = 64 * 1024 * 1024
_MAX_PLAYER_BYTES = 128 * 1024 * 1024


@dataclass(frozen=True)
class PinnedDownload:
    url: str
    sha256: str
    member: str
    kind: Literal["tar", "zip"]


# Checked on 10 Dec 2026 (openspec library-features, design Context).
DOWNLOADS: dict[str, PinnedDownload] = {
    "linux": PinnedDownload(
        url=f"https://easyrpg.org/downloads/player/{EASYRPG_VERSION}/easyrpg-player-{EASYRPG_VERSION}-linux.tar.gz",
        sha256="f6dcd61b83c18b8836daac11e68b3c4b0e02d7d7b7e16d276037a93b913f4881",
        member="easyrpg-player",
        kind="tar",
    ),
    "windows": PinnedDownload(
        url=f"https://easyrpg.org/downloads/player/{EASYRPG_VERSION}/easyrpg-player-{EASYRPG_VERSION}-windows.zip",
        sha256="ce38bacb365a576b6109da922c3e4754abcb72d397a765304d28f24edb0959ec",
        member="Player.exe",
        kind="zip",
    ),
}

ProgressCallback = Callable[[str, int, int], None]
PlayerSource = Literal["settings", "host", "own", ""]


class EasyRpgStatus(TypedDict):
    available: bool
    path: str
    source: PlayerSource
    version: str
    can_install: bool
    installed: bool
    reason: str


class EasyRpgError(RuntimeError):
    """An install step failed; the message is plain words for the UI."""


def _folder_names(game_dir: str) -> set[str]:
    try:
        return {entry.lower() for entry in os.listdir(game_dir)}
    except OSError:
        return set()


def is_rm2k_folder(game_dir: str) -> bool:
    """True for an RPG Maker 2000/2003 game folder (RPG_RT.ldb and RPG_RT.lmt)."""
    names = _folder_names(game_dir)
    return "rpg_rt.ldb" in names and "rpg_rt.lmt" in names


def uses_dynrpg(game_dir: str) -> bool:
    """True when the game uses DynRPG plugins, which EasyRPG does not run."""
    try:
        entries = os.listdir(game_dir)
    except OSError:
        return False
    for entry in entries:
        lowered = entry.lower()
        if lowered == "dynloader.dll":
            return True
        if lowered == "dynplugins" and os.path.isdir(os.path.join(game_dir, entry)):
            return True
    return False


def _host(platform: str | None) -> str:
    return get_host_name(platform)


def own_player_path(*, platform: str | None = None) -> str:
    download = DOWNLOADS.get(_host(platform))
    member = download.member if download else DOWNLOADS["linux"].member
    return os.path.join(get_easyrpg_dir(), EASYRPG_VERSION, member)


def _is_player_file(path: str, *, windows: bool) -> bool:
    if not os.path.isfile(path):
        return False
    return windows or os.access(path, os.X_OK)


def install_support(
    *, platform: str | None = None, machine: str | None = None
) -> tuple[bool, str]:
    """Whether wLib can download the official build on this host, and why not."""
    host = _host(platform)
    arch = (platform_module.machine() if machine is None else machine).strip().lower()
    if host == "linux":
        if arch not in ("x86_64", "amd64"):
            return (
                False,
                msg(
                    "settings.message.official_build_for_x86_64_linux",
                    computer=arch or "unknown",
                ),
            )
        return True, ""
    if host == "windows":
        if arch not in ("amd64", "x86_64", "x86", "i386", "i686"):
            return (
                False,
                msg(
                    "settings.message.official_build_for_x86_windows_computer",
                    computer=arch or "unknown",
                ),
            )
        return True, ""
    return False, msg("settings.message.easyrpg_player_install_available_on_linux")


def easyrpg_status(
    settings_path: str = "",
    *,
    platform: str | None = None,
    machine: str | None = None,
    which: Callable[[str], str | None] | None = None,
) -> EasyRpgStatus:
    """Find the player: Settings path, then the host command (Linux), then wLib's copy."""
    host = _host(platform)
    windows = host == "windows"
    can_install, install_reason = install_support(platform=platform, machine=machine)
    own = own_player_path(platform=platform)
    installed = _is_player_file(own, windows=windows)
    status: EasyRpgStatus = {
        "available": False,
        "path": "",
        "source": "",
        "version": "",
        "can_install": can_install and not installed,
        "installed": installed,
        "reason": "",
    }
    configured = (settings_path or "").strip()
    if configured:
        expanded = os.path.expanduser(configured)
        if _is_player_file(expanded, windows=windows):
            return {**status, "available": True, "path": expanded, "source": "settings"}
        status["reason"] = msg("settings.message.easyrpg_player_path_in_settings")
        return status
    if host == "linux":
        found = (which or host_which)(HOST_COMMAND)
        if found:
            return {**status, "available": True, "path": found, "source": "host"}
    if installed:
        return {
            **status,
            "available": True,
            "path": own,
            "source": "own",
            "version": EASYRPG_VERSION,
        }
    status["reason"] = (
        msg("game.easyrpg.easy_rpg_player") if can_install else install_reason
    )
    return status


def _ssl_context() -> ssl.SSLContext:
    cafile = (os.environ.get("SSL_CERT_FILE") or "").strip()
    if cafile and not os.path.isfile(cafile):
        cafile = ""
    return ssl.create_default_context(cafile=cafile or None)


def _download(
    download: PinnedDownload, dest_dir: str, progress: ProgressCallback
) -> str:
    """Download to a temporary file in `dest_dir`; the SHA-256 must match."""
    path = ""
    try:
        digest = hashlib.sha256()
        request = urllib.request.Request(download.url, headers={"User-Agent": "wLib"})
        with tempfile.NamedTemporaryFile(
            prefix=".download-", dir=dest_dir, delete=False
        ) as output:
            path = output.name
            progress(msg("settings.message.downloading_easyrpg_player"), 0, 0)
            with cast(
                HTTPResponse,
                urllib.request.urlopen(request, context=_ssl_context(), timeout=60),
            ) as response:
                total = int(response.headers.get("Content-Length", "0") or 0)
                done = 0
                while chunk := response.read(_DOWNLOAD_CHUNK_SIZE):
                    done += len(chunk)
                    if done > _MAX_DOWNLOAD_BYTES:
                        raise EasyRpgError(
                            msg("settings.message.download_larger_than_expected")
                        )
                    _ = output.write(chunk)
                    digest.update(chunk)
                    progress(
                        msg("settings.message.downloading_easyrpg_player"), done, total
                    )
        progress(msg("updates.app.checking_the_download"), 0, 0)
        if digest.hexdigest().lower() != download.sha256.lower():
            raise EasyRpgError(
                msg(
                    "settings.message.download_does_not_match_expected_file",
                    address=EASYRPG_DOWNLOADS_PAGE,
                )
            )
        return path
    except Exception:
        if path:
            with suppress(OSError):
                os.remove(path)
        raise


def _member_name(name: str) -> str:
    return name.replace("\\", "/").removeprefix("./").strip("/")


def _extract_one(archive: str, download: PinnedDownload, target: str) -> None:
    """Write the archive's one expected file to `target`; anything else is refused."""

    def copy(source: object) -> None:
        reader = cast("_Readable", source)
        written = 0
        with open(target, "xb") as output:
            while chunk := reader.read(_DOWNLOAD_CHUNK_SIZE):
                written += len(chunk)
                if written > _MAX_PLAYER_BYTES:
                    raise EasyRpgError(
                        msg("settings.message.player_file_larger_than_expected")
                    )
                _ = output.write(chunk)

    unexpected = msg("settings.message.download_holds_other_files_than_player")
    if download.kind == "tar":
        with tarfile.open(archive, "r:*") as bundle:
            members = [m for m in bundle.getmembers() if _member_name(m.name)]
            if len(members) != 1 or _member_name(members[0].name) != download.member:
                raise EasyRpgError(unexpected)
            member = members[0]
            if not member.isfile():
                raise EasyRpgError(unexpected)
            source = bundle.extractfile(member)
            if source is None:
                raise EasyRpgError(unexpected)
            with source:
                copy(source)
        return
    with zipfile.ZipFile(archive) as bundle:
        entries = [i for i in bundle.infolist() if _member_name(i.filename)]
        if len(entries) != 1 or _member_name(entries[0].filename) != download.member:
            raise EasyRpgError(unexpected)
        if entries[0].is_dir():
            raise EasyRpgError(unexpected)
        with bundle.open(entries[0]) as source:
            copy(source)


class _Readable(Protocol):
    def read(self, size: int = ..., /) -> bytes: ...


def install_easyrpg(
    progress: ProgressCallback | None = None,
    *,
    platform: str | None = None,
    machine: str | None = None,
    downloads: Mapping[str, PinnedDownload] | None = None,
) -> str:
    """Download, check and install the pinned player; return its path."""
    notify: ProgressCallback = progress or (lambda _stage, _done, _total: None)
    host = _host(platform)
    supported, reason = install_support(platform=platform, machine=machine)
    download = (downloads or DOWNLOADS).get(host)
    if not supported or download is None:
        raise EasyRpgError(
            reason or msg("settings.message.easyrpg_player_install_not_available_here")
        )
    base = get_easyrpg_dir()
    os.makedirs(base, exist_ok=True)
    archive = ""
    scratch = ""
    try:
        archive = _download(download, base, notify)
        notify(msg("settings.message.installing_easyrpg_player"), 0, 0)
        scratch = tempfile.mkdtemp(prefix=".install-", dir=base)
        player = os.path.join(scratch, download.member)
        try:
            _extract_one(archive, download, player)
        except (tarfile.TarError, zipfile.BadZipFile, EOFError) as exc:
            raise EasyRpgError(
                msg("settings.message.download_not_valid_archive")
            ) from exc
        if host != "windows":
            mode = os.stat(player).st_mode
            os.chmod(player, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        final = os.path.join(base, EASYRPG_VERSION)
        if os.path.isdir(final):
            shutil.rmtree(final)
        os.replace(scratch, final)
        scratch = ""
        return os.path.join(final, download.member)
    finally:
        if archive:
            with suppress(OSError):
                os.remove(archive)
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)


class InstallJobStatus(TypedDict):
    state: Literal["idle", "running", "done", "error"]
    stage: str
    done: int
    total: int
    error: str
    path: str


class EasyRpgInstaller:
    """One install at a time on a daemon thread, with a status to poll."""

    def __init__(self, run: Callable[[ProgressCallback], str] | None = None) -> None:
        self._run: Callable[[ProgressCallback], str] = run or (
            lambda progress: install_easyrpg(progress)
        )
        self._lock: threading.Lock = threading.Lock()
        self._status: InstallJobStatus = {
            "state": "idle",
            "stage": "",
            "done": 0,
            "total": 0,
            "error": "",
            "path": "",
        }

    def status(self) -> InstallJobStatus:
        with self._lock:
            return self._status.copy()

    def start(self) -> bool:
        """Start an install; False when one already runs."""
        with self._lock:
            if self._status["state"] == "running":
                return False
            self._status = {
                "state": "running",
                "stage": msg("settings.message.starting"),
                "done": 0,
                "total": 0,
                "error": "",
                "path": "",
            }
        threading.Thread(
            target=self._work, name="wlib-easyrpg-install", daemon=True
        ).start()
        return True

    def _progress(self, stage: str, done: int, total: int) -> None:
        with self._lock:
            self._status.update({"stage": stage, "done": done, "total": total})

    def _work(self) -> None:
        try:
            path = self._run(self._progress)
        except EasyRpgError as exc:
            self._finish(error=str(exc))
        except OSError as exc:
            self._finish(
                error=msg(
                    "settings.message.could_not_install_easyrpg_player",
                    reason=exc.strerror or exc,
                )
            )
        except Exception as exc:  # noqa: BLE001 - reported to the UI, never raised
            self._finish(
                error=msg(
                    "settings.message.could_not_install_easyrpg_player",
                    reason=type(exc).__name__,
                )
            )
        else:
            self._finish(path=path)

    def _finish(self, *, path: str = "", error: str = "") -> None:
        with self._lock:
            self._status.update(
                {
                    "state": "error" if error else "done",
                    "stage": "",
                    "error": error,
                    "path": path,
                }
            )


# Where the RTP installer puts the 2003 RTP in a Wine prefix (the sentinels of
# `_get_rtp_packages()` in core/api_mixins/rpgm_runtime.py).
RTP_2003_PREFIX_FOLDERS = (
    "drive_c/Program Files/Common Files/ASCII/RPG2003",
    "drive_c/Program Files (x86)/Common Files/ASCII/RPG2003",
    "drive_c/Program Files/Common Files/ASCII/RPG2003RTP",
    "drive_c/Program Files (x86)/Common Files/ASCII/RPG2003RTP",
    "drive_c/Program Files/Common Files/Enterbrain/RTP/2003",
    "drive_c/Program Files (x86)/Common Files/Enterbrain/RTP/2003",
    "drive_c/users/{user}/AppData/Roaming/KADOKAWA/Common/RPG Maker 2003 RTP",
)


def default_rtp_2003(prefix: str | None = None) -> str:
    """The 2003 RTP folder in the default Wine prefix, or "" (Linux only)."""
    if get_host_name() != "linux":
        return ""
    if prefix is None:
        from core.database import get_setting

        prefix = (
            str(get_setting("wine_prefix_path") or "").strip()
            or get_default_wine_prefix()
        )
    root = os.path.abspath(os.path.expanduser(prefix))
    users_dir = os.path.join(root, "drive_c", "users")
    for relative in RTP_2003_PREFIX_FOLDERS:
        if "{user}" in relative:
            try:
                users = sorted(os.listdir(users_dir))
            except OSError:
                continue
            candidates = [
                os.path.join(root, relative.replace("{user}", user)) for user in users
            ]
        else:
            candidates = [os.path.join(root, relative)]
        for candidate in candidates:
            if os.path.isdir(candidate):
                return candidate
    return ""


def rtp_environment(
    rtp_2000: str = "", rtp_2003: str = "", *, real_paths: bool = False
) -> tuple[dict[str, str], tuple[str, ...]]:
    """Environment variables and folders for the RTP of one launch.

    `RPG2K_RTP_PATH` and `RPG2K3_RTP_PATH` are set only for folders that
    exist. An empty 2003 setting uses the default Wine prefix's 2003 RTP.
    With `real_paths` (sandbox), symlinks are resolved so the binds match.
    """
    env: dict[str, str] = {}
    folders: list[str] = []
    for variable, configured, fallback in (
        ("RPG2K_RTP_PATH", rtp_2000, ""),
        ("RPG2K3_RTP_PATH", rtp_2003, None),
    ):
        folder = os.path.expanduser((configured or "").strip())
        if not folder:
            folder = default_rtp_2003() if fallback is None else fallback
        if not folder or not os.path.isdir(folder):
            continue
        folder = os.path.realpath(folder) if real_paths else os.path.abspath(folder)
        env[variable] = folder
        if folder not in folders:
            folders.append(folder)
    return env, tuple(folders)

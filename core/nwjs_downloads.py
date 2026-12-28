# SPDX-License-Identifier: GPL-3.0-or-later
"""Downloading and removing NW.js versions of the RPG Maker Linux runner.

wLib contacts NW.js only when the user opens the list or picks a version.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import platform
import re
import shutil
import tarfile
import tempfile
import threading
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from contextlib import suppress
from http.client import HTTPException, HTTPResponse
from typing import Literal, TypedDict, cast

from core.host_jobs import JobCancelled, check_cancel
from core.host_platform import get_data_subdir, is_linux
from core.messages import msg
from core.nwjs_versions import (
    installed_versions,
    is_version_folder,
    normalize_version,
    version_key,
    versions_dir,
)

_log = logging.getLogger("wlib.nwjs_downloads")

VERSIONS_URL = "https://nwjs.io/versions.json"
DOWNLOAD_URL = "https://dl.nwjs.io"
MANUAL_URL = "https://nwjs.io/downloads"
# 0.31.5 has a published checksum, 0.30.5 and older have none.
OLDEST_VERSION = "0.31.0"
_MAX_TEXT_BYTES = 8 * 1024 * 1024
# Unpacked or removed folders wait here, one level above the versions: the
# runner takes every folder beside the versions for a version.
_STAGING_PREFIX = ".wlib-nwjs-"
_ARCHIVE_PREFIX = "rpgm-nwjs-"
# 2000-01-01: the runner's own default is the folder with the newest time.
_OLD_TIME = 946_684_800


class AvailableVersion(TypedDict):
    version: str
    date: str
    chromium: str


class NwjsError(Exception):
    """A plain sentence for the user."""


def download_support() -> str:
    """Why this computer cannot download versions, or ""."""
    if not is_linux():
        return msg("settings.message.nw_js_versions_only_available")
    machine = platform.machine().strip()
    if machine != "x86_64":
        return msg(
            "settings.message.downloading_nw_js_only_available",
            computer=machine or "unknown",
        )
    return ""


def parse_versions(data: object) -> list[AvailableVersion]:
    """The newest stable version of each release line, newest first."""
    raw = cast(dict[str, object], data).get("versions") if isinstance(data, dict) else 0
    if not isinstance(raw, list):
        raise NwjsError(msg("internal.nwjs_downloads.nw_js_version_list_has_another"))
    lines: dict[tuple[int, ...], AvailableVersion] = {}
    for item in cast(list[object], raw):
        if not isinstance(item, dict):
            continue
        entry = cast(dict[str, object], item)
        version = normalize_version(entry.get("version"))
        files, flavors = entry.get("files"), entry.get("flavors")
        if (
            not version
            or version_key(version) < version_key(OLDEST_VERSION)
            or not isinstance(files, list)
            or "linux-x64" not in files
            or not isinstance(flavors, list)
            or "normal" not in flavors
        ):
            continue
        line = version_key(version)[:2]
        known = lines.get(line)
        if known and version_key(known["version"]) >= version_key(version):
            continue
        components = entry.get("components")
        chromium = (
            cast(dict[str, object], components).get("chromium")
            if isinstance(components, dict)
            else ""
        )
        date = str(entry.get("date") or "")
        lines[line] = {
            "version": version,
            "date": date.replace("/", "-")
            if re.fullmatch(r"\d{4}/\d\d/\d\d", date)
            else "",
            "chromium": str(chromium or "").split(".", 1)[0],
        }
    return [lines[line] for line in sorted(lines, reverse=True)]


def _read_text(url: str) -> str:
    from core.rpgmaker_runner import download_ssl_context

    request = urllib.request.Request(url, headers={"User-Agent": "wLib"})
    with cast(
        HTTPResponse,
        urllib.request.urlopen(request, context=download_ssl_context(), timeout=30),
    ) as response:
        content = response.read(_MAX_TEXT_BYTES + 1)
    if len(content) > _MAX_TEXT_BYTES:
        raise ValueError(msg("internal.nwjs_downloads.answer_larger_than_expected"))
    return content.decode("utf-8")


def fetch_versions() -> list[AvailableVersion]:
    """Load the list from nwjs.io. Raises NwjsError. Nothing is stored."""
    try:
        return parse_versions(cast(object, json.loads(_read_text(VERSIONS_URL))))
    except (OSError, HTTPException, ValueError) as exc:
        _log.info("Could not load the NW.js version list: %s", exc)
        raise NwjsError(msg("settings.message.could_not_load_list_of_nw")) from exc


def _published_checksum(version: str, file_name: str) -> str:
    try:
        text = _read_text(f"{DOWNLOAD_URL}/v{version}/SHASUMS256.txt")
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        text = ""
    for line in text.splitlines():
        checksum, _space, name = line.strip().partition(" ")
        if name.strip().removeprefix("*") == file_name:
            if re.fullmatch(r"[0-9a-fA-F]{64}", checksum):
                return checksum.lower()
            break
    raise NwjsError(
        msg("settings.message.nw_js_has_no_published_checksum", version=version)
    )


def _staging_folder(files_dir: str) -> str:
    return tempfile.mkdtemp(prefix=_STAGING_PREFIX, dir=files_dir)


def _foreign_mount(folder: str) -> str:
    """A folder of another file system inside `folder`, or "".

    With `--mounttype cicpoffs` the runner mounts the game in the version
    folder. A mount that stayed there would lead a removal into the game.
    """
    for root, folders, _files in os.walk(folder):
        for name in folders:
            path = os.path.join(root, name)
            if not os.path.islink(path) and os.path.ismount(path):
                return path
    return ""


def _remove_tree(folder: str) -> None:
    """Delete a folder. Links in it are removed, never followed."""
    if _foreign_mount(folder):
        _log.warning("Did not remove %s: something is mounted in it", folder)
        return
    shutil.rmtree(folder, ignore_errors=True)


def remove_leftovers(files_dir: str) -> None:
    """Remove what a download that was cut off left behind."""
    for folder, prefix in (
        (files_dir, _STAGING_PREFIX),
        (get_data_subdir("downloads"), _ARCHIVE_PREFIX),
    ):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            path = os.path.join(folder, name)
            if not name.startswith(prefix) or os.path.islink(path):
                continue
            if os.path.isdir(path):
                _remove_tree(path)
            else:
                with suppress(OSError):
                    os.remove(path)


def _unpack(archive: str, folder: str, cancel: threading.Event) -> None:
    with tarfile.open(archive, "r:gz") as bundle:
        for member in bundle:
            check_cancel(cancel)
            bundle.extract(member, folder, filter="data")


ProgressCallback = Callable[[str, int, int], None]


def install_version(
    files_dir: str, version: str, cancel: threading.Event, progress: ProgressCallback
) -> None:
    """Download, check, unpack and add a version. Raises NwjsError or JobCancelled."""
    from core.rpgmaker_runner import download_verified

    name = f"nwjs-v{version}-linux-x64"
    target = os.path.join(versions_dir(files_dir), name)
    archive = staging = ""
    remove_leftovers(files_dir)
    try:
        progress(msg("updates.app.checking_the_download"), 0, 0)
        checksum = _published_checksum(version, f"{name}.tar.gz")
        check_cancel(cancel)
        archive = download_verified(
            f"{DOWNLOAD_URL}/v{version}/{name}.tar.gz",
            checksum,
            dest_dir=get_data_subdir("downloads"),
            prefix=_ARCHIVE_PREFIX,
            stage=msg("settings.message.downloading_nw_js", version=version),
            progress=progress,
            cancel=cancel,
            manual_url=MANUAL_URL,
        )
        progress(msg("settings.message.unpacking_nw_js", version=version), 0, 0)
        staging = _staging_folder(files_dir)
        _unpack(archive, staging, cancel)
        unpacked = os.path.join(staging, name)
        if os.path.islink(unpacked) or not is_version_folder(unpacked):
            raise NwjsError(
                msg("settings.message.download_holds_no_nw_js", version=version)
            )
        os.utime(unpacked, (_OLD_TIME, _OLD_TIME))
        check_cancel(cancel)
        os.makedirs(versions_dir(files_dir), exist_ok=True)
        if os.path.lexists(target):
            if is_version_folder(target):
                raise NwjsError(
                    msg("settings.message.nw_js_already_installed", version=version)
                )
            # A half folder from another program.
            os.rename(target, os.path.join(staging, "broken"))
        os.rename(unpacked, target)
    except (tarfile.TarError, EOFError) as exc:
        raise NwjsError(msg("settings.message.download_not_valid_archive")) from exc
    except urllib.error.URLError as exc:
        raise NwjsError(
            msg(
                "settings.message.could_not_download_nw_js_check_connection",
                version=version,
            )
        ) from exc
    except OSError as exc:
        if exc.errno in (errno.ENOSPC, errno.EDQUOT):
            raise NwjsError(
                msg("settings.message.not_enough_free_space_for_nw_js", version=version)
            ) from exc
        raise NwjsError(
            msg(
                "settings.message.could_not_install_nw_js",
                version=version,
                reason=exc.strerror or exc,
            )
        ) from exc
    except (HTTPException, ValueError) as exc:
        raise NwjsError(
            str(exc)
            or msg("settings.message.could_not_download_nw_js", version=version)
        ) from exc
    finally:
        if archive:
            with suppress(OSError):
                os.remove(archive)
        if staging:
            _remove_tree(staging)


class DownloadStatus(TypedDict):
    state: Literal["idle", "running", "done", "cancelled", "error"]
    version: str
    stage: str
    done: int
    total: int
    cancelling: bool
    error: str


class NwjsDownloader:
    """One download at a time on a daemon thread, with a status to poll."""

    def __init__(self) -> None:
        self._lock: threading.Lock = threading.Lock()
        self._cancel: threading.Event = threading.Event()
        self._status: DownloadStatus = self._new_status("idle", "")

    @staticmethod
    def _new_status(state: Literal["idle", "running"], version: str) -> DownloadStatus:
        return {
            "state": state,
            "version": version,
            "stage": msg("settings.message.starting") if state == "running" else "",
            "done": 0,
            "total": 0,
            "cancelling": False,
            "error": "",
        }

    def status(self) -> DownloadStatus:
        with self._lock:
            return self._status.copy()

    def running(self) -> bool:
        return self.status()["state"] == "running"

    def start(
        self, files_dir: str, version: str, finished: Callable[[str], None]
    ) -> bool:
        """Start a download; False when one runs. `finished` gets the version."""
        with self._lock:
            if self._status["state"] == "running":
                return False
            self._cancel = threading.Event()
            self._status = self._new_status("running", version)
        threading.Thread(
            target=self._work,
            args=(files_dir, version, self._cancel, finished),
            name="wlib-nwjs-download",
            daemon=True,
        ).start()
        return True

    def cancel(self) -> bool:
        with self._lock:
            if self._status["state"] != "running":
                return False
            self._status["cancelling"] = True
            self._cancel.set()
            return True

    def _progress(self, stage: str, done: int, total: int) -> None:
        with self._lock:
            self._status.update({"stage": stage, "done": done, "total": total})

    def _work(
        self,
        files_dir: str,
        version: str,
        cancel: threading.Event,
        finished: Callable[[str], None],
    ) -> None:
        state: Literal["done", "cancelled", "error"] = "done"
        error = ""
        try:
            install_version(files_dir, version, cancel, self._progress)
            try:
                finished(version)
            except Exception as exc:
                _log.exception("Could not choose NW.js %s for the game", version)
                raise NwjsError(
                    msg("settings.message.nw_js_installed_but", version=version)
                ) from exc
        except JobCancelled:
            state = "cancelled"
        except NwjsError as exc:
            state, error = "error", str(exc)
        except Exception as exc:
            _log.exception("The download of NW.js %s failed", version)
            state, error = (
                "error",
                msg(
                    "settings.message.could_not_install_nw_js",
                    version=version,
                    reason=exc,
                ),
            )
        with self._lock:
            self._status.update(
                {"state": state, "stage": "", "cancelling": False, "error": error}
            )


# --- removing ------------------------------------------------------------------


def _process_in(folders: Iterable[str]) -> bool:
    """Whether a program of these folders runs, also one that wLib lost track of."""
    roots = tuple(os.path.realpath(folder) + os.sep for folder in folders)
    try:
        pids = [name for name in os.listdir("/proc") if name.isdigit()]
    except OSError:
        return False
    for pid in pids:
        with suppress(OSError):
            if os.readlink(f"/proc/{pid}/exe").startswith(roots):
                return True
    return False


def remove_version(files_dir: str, version: str, removed: Callable[[], None]) -> None:
    """Remove every folder of a version. Raises NwjsError.

    `removed` runs while no game can start: it clears the choice of the games.
    """
    from core.game_run_lock import launches_blocked

    staging = ""
    try:
        with launches_blocked() as idle:
            versions = installed_versions(files_dir)
            choice = next((item for item in versions if item.version == version), None)
            if choice is None:
                raise NwjsError(
                    msg("settings.message.nw_js_not_installed", version=version)
                )
            if len(versions) < 2:
                raise NwjsError(msg("settings.message.only_nw_js_version"))
            if not idle or _process_in(choice.folders):
                raise NwjsError(msg("settings.message.game_running"))
            if any(_foreign_mount(folder) for folder in choice.folders):
                raise NwjsError(msg("settings.message.files_of_game_still_mounted"))
            staging = _staging_folder(files_dir)
            for folder in choice.folders:
                os.rename(folder, os.path.join(staging, os.path.basename(folder)))
            removed()
    except OSError as exc:
        raise NwjsError(
            msg(
                "settings.message.could_not_remove_nw_js",
                version=version,
                reason=exc.strerror or exc,
            )
        ) from exc
    finally:
        if staging:
            _remove_tree(staging)

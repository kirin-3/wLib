# SPDX-License-Identifier: GPL-3.0-or-later
"""Discovery and preparation of the host's umu-launcher."""

from __future__ import annotations

import os
import hashlib
import glob
import importlib
import json
import logging
import re
import signal
import ssl
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.request
from collections.abc import Callable
from http.client import HTTPResponse
from pathlib import PurePosixPath
from typing import TypedDict, cast, final

from core import host_platform
from core.host_platform import (
    get_data_dir,
    host_command,
    host_which,
    proton_compat_data_path,
)
from core.messages import msg

_log = logging.getLogger("wlib.umu")


class UmuStatus(TypedDict):
    source: str
    path: str
    version: str
    python3: bool


def locate_umu() -> tuple[str, str]:
    """Prefer the host package over the copy downloaded by wLib."""
    system = host_which("umu-run")
    if system:
        return system, "system"
    downloaded = os.path.join(get_data_dir(), "umu", "umu-run")
    if os.path.isfile(downloaded) and os.access(downloaded, os.X_OK):
        return downloaded, "wlib"
    return "", ""


def _host_umu_env() -> dict[str, str]:
    """Environment for umu-run, cleaned the same way as for game launches.

    umu-run starts through /usr/bin/env, a host program. With the bundle's
    LD_LIBRARY_PATH it loads bundled libraries (for example an old
    libsystemd) and fails to start on newer distributions.
    """
    # core.launcher imports this module, so load it at call time (same as
    # rpgmaker_runner._clean_host_env).
    launcher_mod = importlib.import_module("core.launcher")
    cleaner = cast(
        Callable[[dict[str, str]], dict[str, str]],
        getattr(launcher_mod, "without_packaged_runtime_env"),
    )
    return cleaner(dict(os.environ))


def get_umu_status() -> UmuStatus:
    path, source = locate_umu()
    version = ""
    if path:
        try:
            result = subprocess.run(
                host_command([path, "--version"]),
                env=_host_umu_env(),
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
                stdin=subprocess.DEVNULL,
            )
            if result.returncode == 0:
                version = (result.stdout or result.stderr).strip().splitlines()[0]
        except (OSError, subprocess.TimeoutExpired, IndexError):
            pass
    return {
        "path": path,
        "source": source,
        "version": version,
        "python3": bool(host_which("python3")),
    }


def _umu_base() -> str:
    # Matches umu 1.4.4 (umu_consts.py): UMU_FOLDERS_PATH when set outside
    # Flatpak, else the host's XDG data folder. Inside Flatpak, host_command()
    # does not forward a sandbox value equal to os.environ, so host umu never
    # sees a sandbox UMU_FOLDERS_PATH.
    if not host_platform.is_flatpak():
        override = os.environ.get("UMU_FOLDERS_PATH", "").strip()
        if override:
            return os.path.expanduser(override)
    return host_platform.host_data_home()


def umu_data_dir() -> str:
    # Matches umu 1.4.4 (umu_consts.py): UMU_LOCAL = <base>/umu.
    return os.path.join(_umu_base(), "umu")


# umu installs each runtime under its variant folder, keyed by the
# require_tool_appid of the Proton build's toolmanifest.vdf.
_RUNTIME_FOLDERS = {
    "1391110": "steamrt2",
    "1628350": "steamrt3",
    "4183110": "steamrt4",
}


class _RuntimeManifestError(ValueError):
    pass


def required_runtime(runner: str) -> str:
    # A runner that is not a Proton build (plain Wine, or none) launches and
    # prepares with umu's UMU-Proton default; see proton_path_value.
    if not proton_path_value(runner):
        runner = "UMU-Proton"
    # umu resolves codenames to a concrete build before it reads the manifest,
    # so a GE-Proton build may still need sniper (steamrt3).
    if runner in ("GE-Proton", "UMU-Proton"):
        try:
            runner = resolve_codename(runner)
        except ValueError:
            return "steamrt4"
    folder = runner if os.path.isdir(runner) else os.path.dirname(runner)
    manifest_path = os.path.join(folder, "toolmanifest.vdf")
    try:
        with open(manifest_path, encoding="utf-8") as manifest:
            content = manifest.read()
    except OSError:
        return "steamrt4"
    except UnicodeDecodeError as exc:
        raise _RuntimeManifestError(
            msg(
                "settings.message.proton_manifest_contains_invalid_utf_8",
                path=manifest_path,
            )
        ) from exc
    match = re.search(r'"require_tool_appid"\s*"(\d+)"', content)
    return _RUNTIME_FOLDERS.get(match.group(1) if match else "", "steamrt4")


def _runtime_installed(root: str) -> bool:
    # umu writes .installed.ok after a complete install; older releases did
    # not, so fall back to the entry point that only a finished install has.
    # The platform folder keeps the runtime's codename (sniper_platform_*).
    return os.path.isfile(os.path.join(root, ".installed.ok")) or (
        os.path.isfile(os.path.join(root, "_v2-entry-point"))
        and any(
            os.path.isdir(path)
            for path in glob.glob(os.path.join(root, "*_platform_*"))
        )
    )


def runtime_status(runner: str) -> dict[str, object]:
    try:
        runtime = required_runtime(runner)
    except _RuntimeManifestError as exc:
        return {"runtime": "", "path": "", "ready": False, "error": str(exc)}
    root = os.path.join(umu_data_dir(), runtime)
    return {"runtime": runtime, "path": root, "ready": _runtime_installed(root)}


def proton_path_value(runner: str) -> str:
    """PROTONPATH for a runner; empty when umu should use its UMU-Proton default."""
    if runner == "GE-Proton":
        return runner
    if not runner or runner == "UMU-Proton":
        return ""
    if "proton" not in os.path.basename(runner.rstrip(os.sep)).lower():
        return ""
    return runner if os.path.isdir(runner) else os.path.dirname(runner)


def resolve_runner(runner: str) -> str:
    return runner or ("wine" if host_which("wine") else "UMU-Proton")


def resolve_codename(runner: str) -> str:
    if runner not in ("GE-Proton", "UMU-Proton"):
        return runner
    home = os.path.expanduser("~")
    umu_dir = umu_data_dir()
    roots = [
        os.path.join(get_data_dir(), "proton"),
        os.path.join(umu_dir, "compatibilitytools"),
        os.path.join(os.path.dirname(umu_dir), "Steam", "compatibilitytools.d"),
        *(
            os.path.join(home, root, "compatibilitytools.d")
            for root in (
                ".steam/root",
                ".steam/steam",
                ".local/share/Steam",
                ".var/app/com.valvesoftware.Steam/data/Steam",
                ".var/app/com.valvesoftware.Steam/.local/share/Steam",
            )
        ),
    ]
    prefix = "ge-proton" if runner == "GE-Proton" else "umu-"
    candidates: list[str] = []
    for root in roots:
        for candidate in glob.glob(os.path.join(root, "*", "proton")):
            if os.path.isfile(candidate) and os.path.basename(
                os.path.dirname(candidate)
            ).lower().startswith(prefix):
                candidates.append(candidate)

    def version_key(path: str) -> list[tuple[int, object]]:
        return [
            (1, int(part)) if part.isdigit() else (0, part.casefold())
            for part in re.split(r"(\d+)", os.path.basename(os.path.dirname(path)))
        ]

    if not candidates:
        raise ValueError(msg("settings.message.no_installed_build_found", name=runner))
    return os.path.dirname(max(candidates, key=version_key))


def _wrapper_path() -> str:
    source = os.path.join(os.path.dirname(__file__), "umu_launch_wrapper.py")
    folder = os.path.join(get_data_dir(), "umu")
    destination = os.path.join(folder, "umu-run-wlib")
    os.makedirs(folder, exist_ok=True)
    with open(source, "rb") as handle:
        content = handle.read()
    try:
        with open(destination, "rb") as handle:
            matches = handle.read() == content
    except FileNotFoundError:
        matches = False
    if not matches:
        with tempfile.NamedTemporaryFile(
            prefix=".umu-wrapper-", dir=folder, delete=False
        ) as handle:
            temporary = handle.name
        # Close the file before the rename: Windows refuses to rename an open file.
        try:
            with open(temporary, "wb") as handle:
                _ = handle.write(content)
            os.chmod(temporary, 0o755)
            os.replace(temporary, destination)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    else:
        os.chmod(destination, 0o755)
    return destination


def build_umu_invocation(
    executable: str,
    *,
    prefix: str,
    runner: str,
    game_id: int | None = None,
    game_dir: str = "",
    environment: dict[str, str] | None = None,
    sandboxed: bool = False,
    log_dir: str = "",
) -> tuple[list[str], dict[str, str]]:
    umu, _ = locate_umu()
    if not umu:
        raise ValueError(msg("game.message.umu_launcher_missing"))
    compat = proton_compat_data_path(prefix)
    pfx = os.path.join(compat, "pfx")
    if os.path.islink(pfx) and os.path.realpath(pfx) != os.path.realpath(compat):
        raise ValueError(
            msg("settings.message.pfx_link_in_points_elsewhere", folder=compat)
        )
    os.makedirs(compat, exist_ok=True)
    selected = (
        resolve_codename(runner)
        if sandboxed and runner in ("GE-Proton", "UMU-Proton")
        else runner
    )
    env = dict(os.environ if environment is None else environment)
    # wLib picks the runner and needs umu to wait for the game, so these
    # values from the launch arguments cannot apply. Say so in the log.
    proton_path = proton_path_value(selected)
    umu_folders_path = (
        "" if host_platform.is_flatpak() else os.environ.get("UMU_FOLDERS_PATH", "")
    )
    for key, kept, reason in (
        (
            "PROTONPATH",
            proton_path,
            "select the Proton version in the game's settings instead",  # i18n-ignore: for the log
        ),
        (
            "PROTON_VERB",
            "waitforexitandrun",
            "wLib needs it to track playtime",  # i18n-ignore: for the log
        ),
        (
            "UMU_FOLDERS_PATH",
            umu_folders_path,
            "the shared runtime folder is set before launch; prepare it in Settings",  # i18n-ignore: for the log
        ),
    ):
        value = env.get(key)
        if value and value != kept:
            print(f"[wLib] Ignoring {key}={value} for umu launch: {reason}.")
    env.update(
        WINEPREFIX=compat,
        GAMEID=f"umu-wlib{game_id}" if game_id is not None else "umu-default",
        PROTON_VERB="waitforexitandrun",
        UMU_RUNTIME_UPDATE="0",
        UMU_HTTP_TIMEOUT="3",
        UMU_HTTP_RETRIES="0",
        WLIB_UMU_RUN=umu,
    )
    for key in ("STEAM_COMPAT_CLIENT_INSTALL_PATH", "UMU_ID", "STEAM_COMPAT_DATA_PATH"):
        _ = env.pop(key, None)
    if umu_folders_path:
        env["UMU_FOLDERS_PATH"] = umu_folders_path
    else:
        _ = env.pop("UMU_FOLDERS_PATH", None)
    # Without a game folder umu derives the install path from the executable;
    # a placeholder or verb such as "winetricks" would otherwise point it at
    # wLib's working directory.
    if game_dir:
        env["STEAM_COMPAT_INSTALL_PATH"] = game_dir
    else:
        _ = env.pop("STEAM_COMPAT_INSTALL_PATH", None)
    if proton_path:
        env["PROTONPATH"] = proton_path
    else:
        _ = env.pop("PROTONPATH", None)
    # Only a library game's own container can be joined: installers and
    # launches without a game id share umu-default and must not attach to it.
    if sandboxed or game_id is None:
        _ = env.pop("UMU_CONTAINER_NSENTER", None)
    else:
        env["UMU_CONTAINER_NSENTER"] = "1"
    if log_dir:
        env.update(UMU_LOG="1", PROTON_LOG="1", PROTON_LOG_DIR=log_dir)
    return ["python3", _wrapper_path(), executable], env


_MAX_ARCHIVE = 16 * 1024 * 1024
_MAX_EXECUTABLE = 8 * 1024 * 1024
_RELEASE_URL = (
    "https://api.github.com/repos/Open-Wine-Components/umu-launcher/releases/latest"
)


def download_release(progress: Callable[[str, int, int], None]) -> str:
    """Verify the release archive before installing its single executable."""
    context = ssl.create_default_context()

    def request(url: str) -> HTTPResponse:
        return cast(
            HTTPResponse,
            urllib.request.urlopen(
                urllib.request.Request(url, headers={"User-Agent": "wLib"}),
                context=context,
                timeout=30,
            ),
        )

    progress(msg("settings.message.fetching_release_info"), 0, 0)
    with request(_RELEASE_URL) as response:
        release = cast(object, json.load(response))
    if not isinstance(release, dict):
        raise ValueError(msg("internal.umu.invalid_release_metadata"))
    release_data = cast(dict[str, object], release)
    raw_assets = release_data.get("assets")
    if not isinstance(raw_assets, list):
        raise ValueError(msg("internal.umu.invalid_release_assets"))
    assets: list[dict[str, str]] = []
    for item in cast(list[object], raw_assets):
        if isinstance(item, dict):
            raw = cast(dict[str, object], item)
            assets.append({k: v for k, v in raw.items() if isinstance(v, str)})
    archive = next(
        (a for a in assets if a.get("name", "").endswith("-zipapp.tar")), None
    )
    if not archive:
        raise ValueError(msg("internal.umu.release_has_no_zipapp_archive"))
    name = archive["name"]
    digest = archive.get("digest") or ""
    if not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest):
        raise ValueError(msg("internal.umu.release_has_no_valid_sha_256"))
    expected: dict[str, str] = {"sha256": digest[7:].lower()}
    for algorithm in ("sha512", "sha256"):
        checksum = next(
            (
                a
                for a in assets
                if a.get("name")
                in (
                    name + f".{algorithm}sum",
                    name.removesuffix(".tar") + f".{algorithm}sum",
                )
            ),
            None,
        )
        if checksum:
            with request(checksum["browser_download_url"]) as response:
                checksum_text = response.read(4097).decode("utf-8", "strict")
            match = re.fullmatch(
                rf"\s*([0-9a-fA-F]{{{128 if algorithm == 'sha512' else 64}}})(?:\s+\*?[^\s]+)?\s*",
                checksum_text,
            )
            if not match:
                raise ValueError(
                    msg("internal.umu.invalid_checksum_file", name=algorithm)
                )
            value = match.group(1).lower()
            if algorithm == "sha256" and value != expected["sha256"]:
                raise ValueError(msg("settings.message.release_sha_256_checksums_do"))
            expected[algorithm] = value

    folder = os.path.join(get_data_dir(), "umu")
    os.makedirs(folder, exist_ok=True)
    archive_path = ""
    executable_path = ""
    try:
        with tempfile.NamedTemporaryFile(
            prefix=".umu-archive-", dir=folder, delete=False
        ) as output:
            archive_path = output.name
            with request(archive["browser_download_url"]) as response:
                total = int(response.headers.get("Content-Length", "0") or 0)
                done = 0
                while chunk := response.read(1024 * 1024):
                    done += len(chunk)
                    if done > _MAX_ARCHIVE:
                        raise ValueError(msg("settings.message.umu_archive_too_large"))
                    _ = output.write(chunk)
                    progress(msg("settings.message.downloading_umu"), done, total)
        progress(msg("settings.message.verifying_download"), 0, 0)
        for algorithm, value in expected.items():
            with open(archive_path, "rb") as source:
                actual = hashlib.file_digest(source, algorithm).hexdigest()
            if actual != value:
                raise ValueError(
                    msg("settings.message.umu_archive_failed_check", name=algorithm)
                )
        progress(msg("settings.message.extracting"), 0, 0)
        with tarfile.open(archive_path, "r:*") as tar:
            selected = None
            for member in tar:
                path = PurePosixPath(member.name)
                if path.is_absolute() or ".." in path.parts:
                    raise ValueError(msg("internal.umu.unsafe_path_in_umu_archive"))
                if member.name == "umu/umu-run":
                    if (
                        selected is not None
                        or not member.isfile()
                        or member.size <= 0
                        or member.size > _MAX_EXECUTABLE
                    ):
                        raise ValueError(
                            msg("internal.umu.invalid_umu_run_archive_member")
                        )
                    selected = member
            if selected is None:
                raise ValueError(msg("internal.umu.umu_archive_does_not_contain_umu"))
            source = tar.extractfile(selected)
            if source is None:
                raise ValueError(msg("internal.umu.cannot_read_umu_run_from_archive"))
            with (
                source,
                tempfile.NamedTemporaryFile(
                    prefix=".umu-run-", dir=folder, delete=False
                ) as output,
            ):
                executable_path = output.name
                remaining = selected.size
                while remaining:
                    chunk = source.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ValueError(
                            msg("internal.umu.incomplete_umu_run_archive_member")
                        )
                    _ = output.write(chunk)
                    remaining -= len(chunk)
        os.chmod(executable_path, 0o755)
        destination = os.path.join(folder, "umu-run")
        os.replace(executable_path, destination)
        executable_path = ""
        return destination
    finally:
        for path in (archive_path, executable_path):
            if path and os.path.exists(path):
                os.unlink(path)


@final
class UmuDownload:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._status: dict[str, object] = {
            "running": False,
            "stage": "",
            "done": 0,
            "total": 0,
            "error": "",
        }

    def status(self) -> dict[str, object]:
        with self._lock:
            return self._status.copy()

    def start(self) -> dict[str, object]:
        with self._lock:
            if self._status["running"]:
                return {
                    "success": False,
                    "error": msg("settings.message.umu_already_downloading"),
                }
            self._status.update(
                running=True,
                stage=msg("settings.message.fetching_release_info"),
                done=0,
                total=0,
                error="",
            )
        threading.Thread(target=self._run, daemon=True).start()
        return {"success": True}

    def _progress(self, stage: str, done: int, total: int) -> None:
        with self._lock:
            self._status.update(stage=stage, done=done, total=total)

    def _run(self) -> None:
        try:
            _ = download_release(self._progress)
        except Exception as exc:
            with self._lock:
                self._status.update(error=str(exc))
        finally:
            with self._lock:
                self._status.update(running=False, stage="")


def _folder_size(path: str) -> int:
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def _prepare_failure(returncode: int, output: str) -> str:
    text = output.lower()
    if "no space left" in text or "disk full" in text:
        return "disk"
    if (
        returncode == 127
        or "python3: not found" in text
        or "python3: no such file" in text
    ):
        return "python"
    if any(
        word in text
        for word in (
            "network",
            "connection",
            "timed out",  # i18n-ignore: words of errors
            "name resolution",  # i18n-ignore: words of errors
            "http error",  # i18n-ignore: words of errors
            "urlopen error",  # i18n-ignore: words of errors
        )
    ):
        return "network"
    return "other"


_OUTPUT_TAIL = 8192


def _runtime_stamp(root: str) -> int | None:
    """Modification time of the marker that a finished runtime install writes."""
    for name in (".installed.ok", "_v2-entry-point"):
        try:
            return os.stat(os.path.join(root, name)).st_mtime_ns
        except OSError:
            pass
    return None


def _prefix_built(wineprefix: str) -> bool:
    # umu links pfx to the prefix itself; plain Proton keeps it under pfx/.
    return any(
        os.path.isfile(os.path.join(wineprefix, *parts))
        for parts in (("system.reg",), ("pfx", "system.reg"))
    )


def _createprefix_succeeded(
    returncode: int,
    output: str,
    runner: str,
    wineprefix: str,
    stamp_before: int | None,
) -> bool:
    """Judge a non-zero createprefix exit by what the run left on disk.

    umu-run createprefix can exit non-zero after it installed the runtime and
    built the prefix, because Wine has no executable to start
    ("ShellExecuteEx failed: File not found.").
    """
    if returncode < 0 or returncode > 128:  # killed by a signal
        return False
    if _prepare_failure(returncode, output[-_OUTPUT_TAIL:]) != "other":
        return False
    status = runtime_status(runner)
    if not status["ready"] or not _prefix_built(wineprefix):
        return False
    if _runtime_stamp(str(status["path"])) != stamp_before:
        return True  # this run installed or updated the runtime
    # Nothing new on disk: accept only umu's known Wine exit, and only when no
    # earlier output (for example a failed runtime update) shows a problem.
    return (
        "shellexecuteex failed" in output.lower()
        and _prepare_failure(returncode, output) == "other"
    )


@final
class UmuRuntimePrepare:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._process: subprocess.Popen[bytes] | None = None
        self._status: dict[str, object] = {
            "running": False,
            "stage": "",
            "done": 0,
            "error": "",
            "error_class": "",
            "cancelled": False,
        }

    def status(self) -> dict[str, object]:
        with self._lock:
            return self._status.copy()

    def start(self, prefix: str, runner: str) -> dict[str, object]:
        path, _ = locate_umu()
        if not path:
            return {
                "success": False,
                "error": msg("settings.message.umu_launcher_missing"),
            }
        with self._lock:
            if self._status["running"]:
                return {
                    "success": False,
                    "error": msg(
                        "settings.message.runtime_preparation_already_running"
                    ),
                }
            self._cancel.clear()
            self._status.update(
                running=True,
                stage=msg("settings.message.preparing_runtime"),
                done=0,
                error="",
                error_class="",
                cancelled=False,
            )
        threading.Thread(
            target=self._run, args=(path, prefix, runner), daemon=True
        ).start()
        return {"success": True}

    def cancel(self) -> dict[str, object]:
        with self._lock:
            if not self._status["running"]:
                return {
                    "success": False,
                    "error": msg("settings.message.runtime_preparation_not_running"),
                }
            self._cancel.set()
        return {"success": True}

    def _run(self, path: str, prefix: str, runner: str) -> None:
        environment = _host_umu_env()
        environment["WINEPREFIX"] = proton_compat_data_path(prefix)
        environment["GAMEID"] = "umu-default"
        _ = environment.pop("UMU_RUNTIME_UPDATE", None)
        _ = environment.pop("UMU_CONTAINER_NSENTER", None)
        # A plain Wine global runner prepares the runtime with UMU-Proton.
        proton_path = proton_path_value(runner)
        if proton_path:
            environment["PROTONPATH"] = proton_path
        else:
            _ = environment.pop("PROTONPATH", None)
        try:
            runtime = runtime_status(runner)
            if error := runtime.get("error"):
                with self._lock:
                    self._status.update(error=error, error_class="other")
                return
            runtime_path = str(runtime["path"])
            stamp_before = _runtime_stamp(runtime_path)
            with tempfile.TemporaryFile() as output:
                process = subprocess.Popen(
                    host_command(
                        [path, "createprefix"],
                        env=environment,
                        supervise=True,
                        keep_exit_code=True,
                    ),
                    env=environment,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
                with self._lock:
                    self._process = process
                while process.poll() is None:
                    if self._cancel.is_set():
                        try:
                            os.killpg(process.pid, signal.SIGTERM)
                        except ProcessLookupError:
                            pass
                        try:
                            _ = process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            os.killpg(process.pid, signal.SIGKILL)
                            _ = process.wait()
                        break
                    with self._lock:
                        self._status["done"] = _folder_size(runtime_path)
                    time.sleep(0.5)
                _ = output.seek(0)
                text = output.read().decode("utf-8", "replace")
                tail = text[-_OUTPUT_TAIL:]
                if self._cancel.is_set():
                    with self._lock:
                        self._status["cancelled"] = True
                elif process.returncode:
                    if _createprefix_succeeded(
                        process.returncode,
                        text,
                        runner,
                        environment["WINEPREFIX"],
                        stamp_before,
                    ):
                        _log.info(
                            "umu createprefix exited %s after preparing the runtime and prefix:\n%s",
                            process.returncode,
                            "\n".join(tail.strip().splitlines()[-5:]),
                        )
                    else:
                        with self._lock:
                            self._status.update(
                                error=tail.strip()
                                or msg("settings.umu.runtime_preparation_failed"),
                                error_class=_prepare_failure(process.returncode, tail),
                            )
        except OSError as exc:
            with self._lock:
                self._status.update(
                    error=str(exc),
                    error_class="python"
                    if isinstance(exc, FileNotFoundError)
                    else _prepare_failure(1, str(exc)),
                )
        finally:
            with self._lock:
                self._process = None
                self._status.update(running=False, stage="")

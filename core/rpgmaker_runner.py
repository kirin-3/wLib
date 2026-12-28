# SPDX-License-Identifier: GPL-3.0-or-later
"""RPG Maker Linux runner detection, engine rules, and pinned installers."""

from __future__ import annotations

import hashlib
import importlib
import logging
import os
import platform
import shutil
import ssl
import stat
import subprocess
import tarfile
import tempfile
import threading
import urllib.request
import zipfile
from collections.abc import Callable
from contextlib import suppress
from http.client import HTTPResponse
from pathlib import PurePosixPath
from typing import Literal, TypedDict, cast

from core import game_sandbox
from core.host_jobs import check_cancel
from core.host_platform import (
    RUNNER_INSTALL_CONFIG_REL as RUNNER_INSTALL_CONFIG_REL,
    get_data_subdir,
    host_command,
    host_which,
    is_linux,
    mkxpz_dir as mkxpz_dir,
    runner_install_config_path as runner_install_config_path,
    runner_install_dir as runner_install_dir,
)
from core.messages import msg

_log = logging.getLogger("wlib.rpgmaker_runner")


RunnerEngine = Literal["mv", "mz", "mkxpz", ""]
# "rm2k": an RPG Maker 2000/2003 game, which EasyRPG Player runs (core/easyrpg.py).
AutoEngine = Literal["mv", "mz", "mkxpz", "rm2k", ""]
AutoRuntimeKind = Literal["rpgmaker_linux", "easyrpg", "default"]

RPGMAKER_LINUX_REPO_URL = "https://github.com/bakustarver/rpgmakermlinux-cicpoffs"
RUNNER_VERSION = "1.1.9"
RUNNER_TARBALL_URL_X86_64 = (
    "https://github.com/bakustarver/rpgmakermlinux-cicpoffs/releases/download/"
    + f"v{RUNNER_VERSION}/rpgmakerlinux-x86_64-v{RUNNER_VERSION}.tar.gz"
)
RUNNER_TARBALL_SHA256_X86_64 = (
    "d926a07e0c0f70bebe8671e7b0ac952a949ecb022e66992e2ccd64d372ecaf12"
)
MKXPZ_ZIP_URL_X86_64 = (
    "https://github.com/bakustarver/rpgmakermlinux-cicpoffs/releases/download/"
    + "libraries/mkxp-z.x86_64.zip"
)
MKXPZ_ZIP_SHA256_X86_64 = (
    "1791b5f6006a5df208112e4ced21fb473c5c8fdf95c65fd5d8d38fcafbc0fb04"
)
_DOWNLOAD_CHUNK_SIZE = 256 * 1024
_MAX_DOWNLOAD_BYTES = 1024 * 1024 * 1024  # 1 GiB upper bound


class MkxpzStatus(TypedDict):
    installed: bool
    path: str


class RunnerInstallability(TypedDict):
    supported: bool
    can_install: bool
    missing_tools: list[str]
    reason: str


class AutoRuntime(TypedDict):
    runtime: AutoRuntimeKind
    engine: AutoEngine
    reason: str


ProgressCallback = Callable[[str, int, int], None]


def _noop_progress(_stage: str, _done: int, _total: int) -> None:
    return None


def mkxpz_status(
    *,
    install_dir: str | None = None,
    machine: str | None = None,
    home: str | None = None,
) -> MkxpzStatus:
    """Whether `<install_dir>/mkxp-z/mkxp-z.<machine>` exists and is executable."""
    arch = (platform.machine() if machine is None else machine).strip()
    if not arch:
        return {"installed": False, "path": ""}
    candidate = os.path.join(mkxpz_dir(install_dir, home=home), f"mkxp-z.{arch}")
    if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
        return {"installed": True, "path": candidate}
    return {"installed": False, "path": ""}


def normalize_runner_game_dir(game_dir: str) -> str:
    """Normalize `game_dir`, moving up from `www/` when `../package.json` exists."""
    if not game_dir:
        return ""
    resolved = os.path.abspath(os.path.expanduser(game_dir))
    if os.path.basename(resolved).lower() == "www":
        parent_dir = os.path.dirname(resolved)
        if os.path.isfile(os.path.join(parent_dir, "package.json")):
            return parent_dir
    return resolved


def runner_engine(game_dir: str) -> RunnerEngine:
    """Detect the RPG Maker engine using the upstream runner's `checkgamefilesfd` rules."""
    resolved = normalize_runner_game_dir(game_dir)
    if not resolved or not os.path.isdir(resolved):
        return ""
    if (
        os.path.isdir(os.path.join(resolved, "www"))
        and os.path.exists(os.path.join(resolved, "package.json"))
        and os.path.exists(os.path.join(resolved, "www", "js", "plugins.js"))
    ):
        return "mv"
    if (
        os.path.isdir(os.path.join(resolved, "data"))
        and os.path.exists(os.path.join(resolved, "package.json"))
        and os.path.exists(os.path.join(resolved, "js", "plugins.js"))
    ):
        return "mz"
    if os.path.exists(os.path.join(resolved, "Game.ini")) and os.path.exists(
        os.path.join(resolved, "Game.exe")
    ):
        return "mkxpz"
    return ""


def runner_files_dir() -> str:
    """The runner's files (`packagefiles/`, `nwjs/`).

    The runner always uses the ones of its install folder, also when wLib
    starts a copy of its script from another place.
    """
    return os.path.join(runner_install_dir(), "nwjs", "nwjs")


def _get_launcher_runner_status() -> dict[str, object]:
    launcher_mod = importlib.import_module("core.launcher")
    launcher_cls = cast(type[object], getattr(launcher_mod, "Launcher"))
    launcher = launcher_cls()
    getter = cast(
        Callable[[], dict[str, object]],
        getattr(launcher, "get_rpgmaker_linux_runner_status"),
    )
    return dict(getter())


def _clean_host_env(env: dict[str, str]) -> dict[str, str]:
    launcher_mod = importlib.import_module("core.launcher")
    cleaner = cast(
        Callable[[dict[str, str]], dict[str, str]],
        getattr(launcher_mod, "without_packaged_runtime_env"),
    )
    return cleaner(env)


def _default_runner_available() -> bool:
    return bool(_get_launcher_runner_status().get("available"))


def resolve_auto_runtime(
    exe_path: str,
    *,
    auto_inject_ce: bool = False,
    custom_prefix: str = "",
    proton_version: str = "",
    sandboxed: bool = False,
    runner_available: bool | Callable[[], bool] | None = None,
    bwrap: str | None = None,
    easyrpg_mode: str = "",
    easyrpg_available: bool | Callable[[], bool] | None = None,
) -> AutoRuntime:
    """Decide whether Auto Detect launches `exe_path` via RPGMaker Linux,
    EasyRPG Player (RPG Maker 2000/2003) or the default path (Wine/Proton).

    EasyRPG runs an RPG Maker 2000/2003 game when the player is available,
    `easyrpg_mode` is not "off", the game has no Wine settings and does not
    use DynRPG; otherwise the reason says why (design Decision 8)."""
    if not is_linux():
        # Windows: the engine says if "Play with EasyRPG" applies.
        from core import easyrpg

        cleaned = os.path.expanduser((exe_path or "").strip())
        rm2k = (
            bool(cleaned)
            and os.path.splitext(cleaned)[1].lower() == ".exe"
            and easyrpg.is_rm2k_folder(os.path.dirname(os.path.abspath(cleaned)))
        )
        return {
            "runtime": "default",
            "engine": "rm2k" if rm2k else "",
            "reason": "non_linux",
        }

    cleaned_exe = (exe_path or "").strip()
    if not cleaned_exe:
        return {"runtime": "default", "engine": "", "reason": "not_exe"}

    expanded_exe = os.path.expanduser(cleaned_exe)
    if os.path.splitext(expanded_exe)[1].lower() != ".exe":
        return {"runtime": "default", "engine": "", "reason": "not_exe"}

    from core import easyrpg

    rm2k_dir = os.path.dirname(os.path.abspath(expanded_exe))
    if easyrpg.is_rm2k_folder(rm2k_dir):
        if (
            auto_inject_ce
            or bool((custom_prefix or "").strip())
            or bool((proton_version or "").strip())
        ):
            return {"runtime": "default", "engine": "rm2k", "reason": "wine_settings"}
        if (easyrpg_mode or "").strip().lower() == "off":
            return {"runtime": "default", "engine": "rm2k", "reason": "easyrpg_off"}
        if easyrpg.uses_dynrpg(rm2k_dir):
            return {"runtime": "default", "engine": "rm2k", "reason": "dynrpg"}
        if easyrpg_available is None:
            from core.database import get_setting

            has_player = easyrpg.easyrpg_status(
                str(get_setting(easyrpg.PLAYER_PATH_SETTING) or "")
            )["available"]
        elif callable(easyrpg_available):
            has_player = bool(easyrpg_available())
        else:
            has_player = bool(easyrpg_available)
        if not has_player:
            return {"runtime": "default", "engine": "rm2k", "reason": "easyrpg_missing"}
        return {"runtime": "easyrpg", "engine": "rm2k", "reason": ""}

    if (
        auto_inject_ce
        or bool((custom_prefix or "").strip())
        or bool((proton_version or "").strip())
    ):
        return {"runtime": "default", "engine": "", "reason": "wine_settings"}

    game_dir = os.path.dirname(os.path.abspath(expanded_exe))
    engine = runner_engine(game_dir)
    if not engine:
        return {"runtime": "default", "engine": "", "reason": "not_rpgmaker"}

    if runner_available is None:
        has_runner = _default_runner_available()
    elif callable(runner_available):
        has_runner = bool(runner_available())
    else:
        has_runner = bool(runner_available)

    if not has_runner:
        return {"runtime": "default", "engine": engine, "reason": "runner_missing"}

    if engine == "mkxpz":
        if not mkxpz_status()["installed"]:
            return {"runtime": "default", "engine": engine, "reason": "mkxpz_missing"}
        if sandboxed:
            if bwrap is None:
                sandbox_status = game_sandbox.get_sandbox_status()
                bwrap_path = (
                    sandbox_status["path"]
                    if sandbox_status["status"] == "ready"
                    else ""
                )
            else:
                bwrap_path = bwrap
            if not game_sandbox.runner_overlay_supported(bwrap_path, mkxpz_dir()):
                return {
                    "runtime": "default",
                    "engine": engine,
                    "reason": "mkxpz_sandbox_overlay_unsupported",
                }

    return {"runtime": "rpgmaker_linux", "engine": engine, "reason": ""}


def runner_installability(
    *, machine: str | None = None, check_tools: bool = True
) -> RunnerInstallability:
    """Whether this host supports the pinned runner/mkxp-z installers and has required tools.

    `check_tools=False` skips the host `bash`/`file` lookups (a host shell per
    lookup in Flatpak); only the runner installer needs them.
    """
    if not is_linux():
        return {
            "supported": False,
            "can_install": False,
            "missing_tools": [],
            "reason": msg("common.message.rpg_maker_linux_runner_only_available"),
        }
    arch = (platform.machine() if machine is None else machine).strip()
    if arch != "x86_64":
        return {
            "supported": False,
            "can_install": False,
            "missing_tools": [],
            "reason": msg(
                "settings.message.automatic_installation_only_available_on_x86",
                computer=arch or "unknown",
            ),
        }
    missing = (
        [tool for tool in ("bash", "file") if not host_which(tool)]
        if check_tools
        else []
    )
    if missing:
        joined = ", ".join(missing)
        return {
            "supported": True,
            "can_install": False,
            "missing_tools": missing,
            "reason": msg(
                "settings.message.missing_required_host_command", name=joined
            ),
        }
    return {
        "supported": True,
        "can_install": True,
        "missing_tools": [],
        "reason": "",
    }


def download_ssl_context() -> ssl.SSLContext:
    cafile = (os.environ.get("SSL_CERT_FILE") or "").strip()
    if cafile and not os.path.isfile(cafile):
        cafile = ""
    return ssl.create_default_context(cafile=cafile or None)


def download_verified(
    url: str,
    expected_sha256: str,
    *,
    dest_dir: str,
    prefix: str,
    stage: str,
    progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
    manual_url: str = RPGMAKER_LINUX_REPO_URL,
) -> str:
    """Stream `url` to a temporary file in `dest_dir` and verify its SHA-256 before returning.

    A set `cancel` removes the file and raises `JobCancelled`.
    """
    os.makedirs(dest_dir, exist_ok=True)
    archive_path = ""
    notify: ProgressCallback = progress or _noop_progress
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "wLib"})
        context = download_ssl_context()
        digest = hashlib.sha256()
        with tempfile.NamedTemporaryFile(
            prefix=prefix, dir=dest_dir, delete=False
        ) as output:
            archive_path = output.name
            notify(stage, 0, 0)
            with cast(
                HTTPResponse,
                urllib.request.urlopen(request, context=context, timeout=60),
            ) as response:
                total = int(response.headers.get("Content-Length", "0") or 0)
                done = 0
                while chunk := response.read(_DOWNLOAD_CHUNK_SIZE):
                    if cancel is not None:
                        check_cancel(cancel)
                    done += len(chunk)
                    if done > _MAX_DOWNLOAD_BYTES:
                        raise ValueError(
                            msg(
                                "settings.message.downloaded_archive_exceeded_size_limit"
                            )
                        )
                    _ = output.write(chunk)
                    digest.update(chunk)
                    notify(stage, done, total)
        notify(msg("settings.message.verifying_sha_256_checksum"), 0, 0)
        actual = digest.hexdigest().lower()
        if actual != expected_sha256.lower():
            raise ValueError(
                msg(
                    "settings.message.downloaded_archive_failed_sha_256_hash",
                    expected=expected_sha256[:16],
                    actual=actual[:16],
                    address=manual_url,
                )
            )
        return archive_path
    except Exception:
        if archive_path:
            with suppress(OSError):
                os.remove(archive_path)
        raise


def _find_extracted_install_script(scratch_dir: str) -> str:
    real_scratch = os.path.realpath(scratch_dir)
    candidates = [os.path.join(scratch_dir, "install.sh")]
    try:
        for entry in sorted(os.listdir(scratch_dir)):
            child = os.path.join(scratch_dir, entry)
            if os.path.isdir(child) and not os.path.islink(child):
                candidates.append(os.path.join(child, "install.sh"))
    except OSError:
        pass
    for candidate in candidates:
        if os.path.isfile(candidate) and not os.path.islink(candidate):
            real_candidate = os.path.realpath(candidate)
            if real_candidate.startswith(real_scratch + os.sep):
                return real_candidate
    raise RuntimeError(
        msg("internal.rpgmaker_runner.runner_archive_does_not_contain_install")
    )


def install_runner(progress: ProgressCallback | None = None) -> dict[str, object]:
    """Download, verify, extract, and run the pinned upstream RPG Maker Linux runner installer."""
    notify: ProgressCallback = progress or _noop_progress
    if not is_linux():
        raise ValueError(msg("settings.message.rpg_maker_linux_runner_installation"))
    arch = platform.machine().strip()
    if arch != "x86_64":
        raise ValueError(
            msg(
                "settings.message.automatic_runner_installation_only_supported",
                computer=arch or "unknown",
            )
        )
    if _default_runner_available():
        raise ValueError(
            msg("settings.message.rpg_maker_linux_runner_already_installed")
        )
    for tool in ("bash", "file"):
        if not host_which(tool):
            raise ValueError(
                msg("settings.message.required_host_command_not_found", name=tool)
            )

    archive_path = ""
    scratch_dir = ""
    try:
        archive_path = download_verified(
            RUNNER_TARBALL_URL_X86_64,
            RUNNER_TARBALL_SHA256_X86_64,
            dest_dir=get_data_subdir("downloads"),
            prefix="rpgm-runner-",
            stage=msg(
                "settings.message.downloading_rpg_maker_linux_runner_v",
                version=RUNNER_VERSION,
            ),
            progress=notify,
        )
        scratch_parent = get_data_subdir("install-scratch")
        os.makedirs(scratch_parent, exist_ok=True)
        scratch_dir = tempfile.mkdtemp(prefix="rpgm-runner-", dir=scratch_parent)
        notify(msg("settings.message.extracting_runner_archive"), 0, 0)
        with tarfile.open(archive_path, "r:*") as archive:
            archive.extractall(path=scratch_dir, filter="data")

        install_script = _find_extracted_install_script(scratch_dir)
        notify(msg("settings.message.running_upstream_installer"), 0, 0)
        clean_env = _clean_host_env(dict(os.environ))
        command = host_command(["bash", install_script], env=clean_env)
        _log.info("Running RPG Maker Linux runner installer: %s", command)
        result = subprocess.run(
            command,
            env=clean_env,
            capture_output=True,
            text=True,
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=300,
            check=False,
        )
        if result.stdout:
            _log.info("RPG Maker runner install.sh stdout:\n%s", result.stdout.strip())
        if result.stderr:
            _log.info("RPG Maker runner install.sh stderr:\n%s", result.stderr.strip())
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip().splitlines()
            tail = (
                detail[-1]
                if detail
                else msg("settings.message.exit_code", code=result.returncode)
            )
            raise RuntimeError(
                msg(
                    "settings.message.upstream_install_sh_failed_exit_code",
                    code=result.returncode,
                    reason=tail,
                )
            )

        notify(msg("settings.message.checking_runner_status"), 0, 0)
        status = _get_launcher_runner_status()
        if not status.get("available"):
            raise RuntimeError(
                str(status.get("error") or "")
                or msg("settings.message.rpg_maker_linux_runner_not_detected")
            )
        return status
    finally:
        if archive_path:
            with suppress(OSError):
                os.remove(archive_path)
        if scratch_dir:
            shutil.rmtree(scratch_dir, ignore_errors=True)


def _safe_zip_member_path(dest_root: str, member_name: str) -> str:
    if not member_name or "\x00" in member_name or "\\" in member_name:
        raise ValueError(
            msg(
                "internal.rpgmaker_runner.unsafe_path_in_mkxp_z_archive",
                path=repr(member_name),
            )
        )
    pure = PurePosixPath(member_name)
    if pure.is_absolute() or ".." in pure.parts:
        raise ValueError(
            msg(
                "internal.rpgmaker_runner.unsafe_path_in_mkxp_z_archive",
                path=repr(member_name),
            )
        )
    rel_parts = [part for part in pure.parts if part not in ("", ".")]
    if not rel_parts:
        return dest_root
    target = os.path.join(dest_root, *rel_parts)
    real_root = os.path.realpath(dest_root)
    real_target = os.path.realpath(os.path.abspath(target))
    if real_target != real_root and not real_target.startswith(real_root + os.sep):
        raise ValueError(
            msg(
                "internal.rpgmaker_runner.path_escapes_destination_in_mkxp_z",
                path=repr(member_name),
            )
        )
    return target


def install_mkxpz(progress: ProgressCallback | None = None) -> MkxpzStatus:
    """Download, verify, unpack, and configure mkxp-z in the runner's install folder."""
    notify: ProgressCallback = progress or _noop_progress
    if not is_linux():
        raise ValueError(msg("settings.message.mkxp_z_installation_only_available"))
    arch = platform.machine().strip()
    if arch != "x86_64":
        raise ValueError(
            msg(
                "settings.message.automatic_mkxp_z_installation_only_supported",
                computer=arch or "unknown",
            )
        )
    if not _default_runner_available():
        raise ValueError(
            msg("settings.message.install_rpg_maker_linux_runner_before_mkxp_z")
        )
    install_dir = runner_install_dir()
    target_dir = mkxpz_dir(install_dir)
    if mkxpz_status(install_dir=install_dir, machine=arch)["installed"]:
        raise ValueError(msg("settings.message.mkxp_z_already_installed"))

    archive_path = ""
    partial_dir = ""
    backup_dir = ""
    try:
        archive_path = download_verified(
            MKXPZ_ZIP_URL_X86_64,
            MKXPZ_ZIP_SHA256_X86_64,
            dest_dir=get_data_subdir("downloads"),
            prefix="rpgm-mkxpz-",
            stage=msg("settings.message.downloading_mkxp_z"),
            progress=notify,
        )
        os.makedirs(install_dir, exist_ok=True)
        partial_dir = tempfile.mkdtemp(prefix="mkxp-z.partial-", dir=install_dir)
        notify(msg("settings.message.unpacking_mkxp_z"), 0, 0)
        with zipfile.ZipFile(archive_path, "r") as zf:
            for info in zf.infolist():
                dest_path = _safe_zip_member_path(partial_dir, info.filename)
                unix_mode = info.external_attr >> 16
                if stat.S_ISLNK(unix_mode):
                    raise ValueError(
                        msg(
                            "internal.rpgmaker_runner.unsafe_symlink_entry_in_mkxp_z",
                            path=repr(info.filename),
                        )
                    )
                if info.is_dir():
                    os.makedirs(dest_path, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(dest_path), exist_ok=True)
                with zf.open(info, "r") as src, open(dest_path, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                perm = stat.S_IMODE(unix_mode)
                if perm:
                    os.chmod(dest_path, perm & 0o777)

        mkxp_json = os.path.join(partial_dir, "mkxp.json")
        if os.path.isfile(mkxp_json):
            notify(msg("settings.message.configuring_mkxp_json"), 0, 0)
            with open(mkxp_json, encoding="utf-8") as fh:
                content = fh.read()
            updated = content.replace('"RGSS', f'"{target_dir}/RGSS').replace(
                '"Kawariki-patches', f'"{target_dir}/Kawariki-patches'
            )
            with open(mkxp_json, "w", encoding="utf-8") as fh:
                _ = fh.write(updated)

        if os.path.lexists(target_dir):
            backup_dir = f"{partial_dir}.old"
            os.rename(target_dir, backup_dir)
        os.rename(partial_dir, target_dir)
        partial_dir = ""
        if backup_dir:
            shutil.rmtree(backup_dir, ignore_errors=True)
            backup_dir = ""

        notify(msg("settings.message.checking_mkxp_z_status"), 0, 0)
        status = mkxpz_status(install_dir=install_dir, machine=arch)
        if not status["installed"]:
            raise RuntimeError(
                msg(
                    "settings.message.mkxp_z_executable_not_found",
                    folder=os.path.join(target_dir, f"mkxp-z.{arch}"),
                )
            )
        return status
    except Exception:
        if backup_dir and not os.path.lexists(target_dir):
            with suppress(OSError):
                os.rename(backup_dir, target_dir)
        raise
    finally:
        if archive_path:
            with suppress(OSError):
                os.remove(archive_path)
        if partial_dir:
            shutil.rmtree(partial_dir, ignore_errors=True)

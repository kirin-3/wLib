# SPDX-License-Identifier: GPL-3.0-or-later
"""UMU, Proton, Wine prefix tools, system dependencies and Cheat Engine."""

from __future__ import annotations

import hashlib
import io
import os
import subprocess
import threading
from contextlib import suppress
from typing import cast, override

from core.host_jobs import JobCancelled, check_cancel
from core.host_platform import (
    get_cheat_engine_dir,
    get_proton_dir,
    host_command,
    host_which,
    is_linux,
    unsupported_on_host,
)
from core.api_mixins.base import ApiBase
from core.api_mixins.types import (
    URLResponseContext,
    proton_download_status,
)
from core.messages import msg, msg_join

# Lunar.Engine.zip from visibou/lunarengine v.7.2 (uploaded 2020-11-29, 29738666 bytes).
LUNAR_ENGINE_SHA256 = "c208f52ca1873007df3f7ef71b61f3c2870a58ad0ddadff7944785f6bf36de23"
_UMU_ONLY_ON_LINUX = msg("common.message.only_available_on_linux", name="umu-launcher")


class _CancellableReader(io.BufferedReader):
    """Stops an extraction at its next read of the archive."""

    def __init__(self, path: str, cancel: threading.Event) -> None:
        super().__init__(io.FileIO(path))
        self._cancel: threading.Event = cancel

    @override
    def read(self, size: int | None = -1, /) -> bytes:
        check_cancel(self._cancel)
        return super().read(size)


class RuntimesMixin(ApiBase):
    def open_wine_prefix_tool(
        self,
        tool: str,
        prefix_path: str = "",
        proton_path: str = "",
        game_id: object = None,
    ) -> dict[str, object]:
        if not is_linux():
            return unsupported_on_host(
                msg("settings.message.wine_prefix_tools_only_available")
            )
        if tool not in ("winecfg", "winetricks"):
            return {
                "success": False,
                "error": msg("settings.message.unknown_wine_prefix_tool"),
            }
        try:
            env, target = self._build_runtime_install_env(
                prefix_path, proton_path, game_id
            )
            if tool == "winetricks":
                # The selected Wine build, which winetricks runs (not PATH wine).
                if not target["is_proton"] and not self._plain_wine_binary(target):
                    raise ValueError(msg("game.message.wine_not_installed"))
                if not (host_which("zenity") or host_which("kdialog")):
                    raise ValueError(
                        msg("settings.message.winetricks_requires_zenity_or_kdialog")
                    )
                cmd, env = self._winetricks_command(target, env)
                cmd.append("--gui")
            elif target["is_proton"]:
                from core.umu import build_umu_invocation

                cmd, env = build_umu_invocation(
                    "winecfg",
                    prefix=target["base_prefix"],
                    runner=target["proton_path"],
                    environment=env,
                )
            else:
                wine = self._plain_wine_binary(target)
                if not wine:
                    raise ValueError(msg("game.message.wine_not_installed"))
                cmd = [wine, "winecfg"]
            from core.game_sandbox import normalize_prefix

            prefix = normalize_prefix(env["WINEPREFIX"])
            with self._status_lock:
                if (
                    self._deps_install_status["running"]
                    or self._rtp_install_status["running"]
                ):
                    return {
                        "success": False,
                        "error": msg("settings.message.another_install_running"),
                    }
                if self._prefix_tool_running():
                    return {
                        "success": False,
                        "error": msg(
                            "settings.message.close_open_wine_prefix_tool_first"
                        ),
                    }
                title = self.launcher.game_using_prefix(prefix)
                if title:
                    return {
                        "success": False,
                        "error": msg(
                            "settings.message.already_running_on_wine_prefix",
                            title=title,
                        ),
                    }
                self._prefix_tool: subprocess.Popen[bytes] | None = subprocess.Popen(
                    host_command(cmd, env=env, supervise=True),
                    env=env,
                    start_new_session=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self._prefix_tool_prefix: str = prefix
                self._prefix_tool_name: str = (
                    "Winecfg" if tool == "winecfg" else "Winetricks"
                )
            return {"success": True}
        except (OSError, ValueError) as exc:
            return {"success": False, "error": str(exc)}

    def get_umu_status(self) -> dict[str, object]:
        if not is_linux():
            return unsupported_on_host(_UMU_ONLY_ON_LINUX)
        from core.umu import get_umu_status

        return {"success": True, **get_umu_status()}

    def download_umu(self) -> dict[str, object]:
        if not is_linux():
            return unsupported_on_host(_UMU_ONLY_ON_LINUX)
        return self._umu_download.start()

    def get_umu_download_status(self) -> dict[str, object]:
        if not is_linux():
            return unsupported_on_host(_UMU_ONLY_ON_LINUX)
        return {"success": True, **self._umu_download.status()}

    def prepare_umu_runtime(self) -> dict[str, object]:
        if not is_linux():
            return unsupported_on_host(_UMU_ONLY_ON_LINUX)
        target = self._resolve_runtime_install_target()
        return self._umu_prepare.start(target["base_prefix"], target["proton_path"])

    def get_umu_runtime_status(self) -> dict[str, object]:
        if not is_linux():
            return unsupported_on_host(_UMU_ONLY_ON_LINUX)
        from core.umu import runtime_status

        target = self._resolve_runtime_install_target()
        preparation = self._umu_prepare.status()
        runtime = runtime_status(target["proton_path"])
        if error := runtime.get("error"):
            preparation.update(error=error, error_class="other")
        if preparation["cancelled"] or preparation["error"]:
            runtime["ready"] = False
        return {"success": True, **runtime, **preparation}

    def cancel_umu_runtime_prepare(self) -> dict[str, object]:
        if not is_linux():
            return unsupported_on_host(_UMU_ONLY_ON_LINUX)
        return self._umu_prepare.cancel()

    def download_proton_ge(self) -> dict[str, object]:
        """
        Downloads the latest Proton-GE release and extracts it to the local share directory.
        """
        if not is_linux():
            return unsupported_on_host(
                msg("settings.message.proton_ge_installation_only_available")
            )
        with self._status_lock:
            if self._proton_download_status["running"]:
                return {
                    "success": False,
                    "error": msg("settings.message.ge_proton_already_downloading"),
                }
            cancel = threading.Event()
            self._proton_download_cancel: threading.Event = cancel
            self._proton_download_status: dict[str, object] = proton_download_status(
                running=True, stage=msg("settings.message.fetching_release_info")
            )
        cancelled = False
        try:
            return self._download_proton_ge(cancel)
        except JobCancelled:
            cancelled = True
            return {
                "success": False,
                "cancelled": True,
                "error": msg("settings.message.ge_proton_download_cancelled"),
            }
        finally:
            with self._status_lock:
                self._proton_download_status = proton_download_status(
                    cancelled=cancelled
                )

    def cancel_proton_download(self) -> dict[str, object]:
        """Stop the GE-Proton download while the new build is not in place yet."""
        if not is_linux():
            return unsupported_on_host(
                msg("settings.message.proton_ge_installation_only_available")
            )
        with self._status_lock:
            status = self._proton_download_status
            if not status["running"]:
                return {
                    "success": False,
                    "error": msg("settings.message.no_ge_proton_download_running"),
                    "error_code": "not_running",
                }
            if not status["cancellable"]:
                return {
                    "success": False,
                    "error": msg("settings.message.new_build_already_moved_into_place"),
                    "error_code": "not_cancellable",
                }
            self._proton_download_cancel.set()
            status["cancelling"] = True
        return {"success": True}

    def get_proton_download_status(self) -> dict[str, object]:
        with self._status_lock:
            return dict(self._proton_download_status)

    def _set_proton_download_stage(
        self, stage: str, done: int = 0, total: int = 0
    ) -> None:
        with self._status_lock:
            self._proton_download_status.update(stage=stage, done=done, total=total)

    def _download_proton_ge(self, cancel: threading.Event) -> dict[str, object]:
        import json
        import shutil
        import tarfile
        import tempfile
        import urllib.request

        tar_path = ""
        staging_dir = ""
        try:
            print("Fetching latest GE-Proton release info...")
            api_url = "https://api.github.com/repos/GloriousEggroll/proton-ge-custom/releases/latest"
            req = urllib.request.Request(api_url, headers={"User-Agent": "wLib"})

            import ssl

            ctx = ssl.create_default_context()

            with cast(
                URLResponseContext,
                urllib.request.urlopen(req, context=ctx, timeout=30),
            ) as response:
                data = self._coerce_string_key_dict(
                    cast(object, json.loads(response.read().decode()))
                )
            if data is None:
                data = {}

            release_name = str(data.get("tag_name") or "proton-ge")
            assets = data.get("assets")
            asset_urls: dict[str, str] = {}
            for asset_obj in (
                cast(list[object], assets) if isinstance(assets, list) else []
            ):
                asset = self._coerce_string_key_dict(asset_obj)
                if asset:
                    asset_urls[str(asset.get("name") or "")] = str(
                        asset.get("browser_download_url") or ""
                    )

            # Newer releases ship one tarball per architecture
            # (e.g. GE-Proton11-7-x86_64.tar.gz and -aarch64.tar.gz);
            # older ones ship a single unsuffixed tarball.
            import platform

            arch = platform.machine().lower()
            arch = {"amd64": "x86_64", "arm64": "aarch64"}.get(arch, arch)
            tarballs = [name for name in asset_urls if name.endswith(".tar.gz")]
            tarball = next(
                (name for name in tarballs if name.endswith(f"-{arch}.tar.gz")),
                tarballs[0] if len(tarballs) == 1 else "",
            )
            download_url = asset_urls.get(tarball, "")
            checksum_url = asset_urls.get(
                tarball.removesuffix(".tar.gz") + ".sha512sum", ""
            )

            if not download_url:
                return {
                    "success": False,
                    "error": msg(
                        "settings.message.could_not_find_valid_release_tarball"
                    ),
                }
            if not checksum_url:
                return {
                    "success": False,
                    "error": msg("settings.message.release_has_no_sha512sum_file"),
                }

            check_cancel(cancel)
            wlib_share_dir = get_proton_dir()
            os.makedirs(wlib_share_dir, exist_ok=True)

            # A predictable name in the shared temp directory can be pre-created
            # as a symlink by another local user, so create the file exclusively.
            tar_fd, tar_path = tempfile.mkstemp(prefix="wlib-proton-", suffix=".tar.gz")
            os.close(tar_fd)

            # The .sha512sum file reads "<hash>  <tarball name>".
            checksum_req = urllib.request.Request(
                checksum_url, headers={"User-Agent": "wLib"}
            )
            with cast(
                URLResponseContext,
                urllib.request.urlopen(checksum_req, context=ctx, timeout=30),
            ) as response:
                checksum_text = response.read().decode("utf-8", "replace")
            expected_sha512 = (checksum_text.split() or [""])[0].lower()

            print(f"Downloading {release_name} from {download_url}...")
            # We must use urlopen with our context here instead of urlretrieve
            # because urlretrieve doesn't easily accept a custom SSL context.
            download_req = urllib.request.Request(
                download_url, headers={"User-Agent": "wLib"}
            )
            with (
                cast(
                    URLResponseContext,
                    urllib.request.urlopen(download_req, context=ctx, timeout=30),
                ) as response,
                open(tar_path, "wb") as out_file,
            ):
                # http.client.HTTPResponse.length holds Content-Length before reading.
                length = cast(object, getattr(response, "length", None))
                total = length if isinstance(length, int) else 0
                done = 0
                stage = msg("settings.message.downloading", name=release_name)
                self._set_proton_download_stage(stage, 0, total)
                while chunk := response.read(64 * 1024):
                    check_cancel(cancel)
                    _ = out_file.write(chunk)
                    done += len(chunk)
                    self._set_proton_download_stage(stage, done, total)

            self._set_proton_download_stage(msg("settings.message.verifying_download"))

            with open(tar_path, "rb") as tar_file:
                actual_sha512 = hashlib.file_digest(tar_file, "sha512").hexdigest()
            if actual_sha512 != expected_sha512:
                return {
                    "success": False,
                    "error": msg(
                        "settings.message.downloaded_ge_proton_archive_failed_sha"
                    ),
                }

            print(f"Extracting {tar_path}...")
            self._set_proton_download_stage(msg("settings.message.extracting"))
            # Unpack beside the builds and move the finished build into place, so
            # a cancelled or failed run never leaves a partial one to pick.
            staging_dir = tempfile.mkdtemp(prefix=".download-", dir=wlib_share_dir)
            with (
                _CancellableReader(tar_path, cancel) as tar_source,
                tarfile.open(fileobj=tar_source, mode="r:gz") as tar,
            ):
                members = tar.getmembers()
                # Find the root extracted folder name (usually GE-Proton-X)
                root_dir = members[0].name.split("/")[0]
                tar.extractall(path=staging_dir, filter="tar")

            build_dir = os.path.join(wlib_share_dir, root_dir)
            proton_executable = os.path.join(build_dir, "proton")
            staged_build = os.path.join(staging_dir, root_dir)
            if not os.path.exists(os.path.join(staged_build, "proton")):
                return {
                    "success": False,
                    "error": msg(
                        "settings.message.proton_executable_not_found",
                        path=proton_executable,
                    ),
                }

            with self._status_lock:
                check_cancel(cancel)
                self._proton_download_status.update(
                    stage=msg("settings.message.installing"),
                    done=0,
                    total=0,
                    cancellable=False,
                )
            replaced = os.path.join(staging_dir, "replaced-build")
            if os.path.lexists(build_dir):
                os.rename(build_dir, replaced)
            try:
                os.rename(staged_build, build_dir)
            except OSError:
                if os.path.lexists(replaced):
                    os.rename(replaced, build_dir)
                raise

            from core.database import update_setting

            update_setting("proton_path", proton_executable)

            print(f"Successfully installed GE-Proton to {proton_executable}")
            return {"success": True, "path": proton_executable}
        except JobCancelled:
            raise
        except Exception as e:
            # The user cancelled; the error came from that or no longer matters.
            check_cancel(cancel)
            return {"success": False, "error": str(e)}
        finally:
            # mkstemp names are unique, so a failed attempt would otherwise
            # leave a new partial tarball behind in the temp dir every time.
            if tar_path:
                with suppress(OSError):
                    os.remove(tar_path)
            if staging_dir:
                shutil.rmtree(staging_dir, ignore_errors=True)

    def _find_cheat_engine_executable(self, install_dir: str) -> str:
        import os

        candidates = (
            os.path.join(install_dir, "Lunar Engine", "lunarengine-x86_64.exe"),
            os.path.join(install_dir, "lunarengine-x86_64.exe"),
        )
        for candidate in candidates:
            if os.path.isfile(candidate):
                return candidate
        return ""

    def is_cheat_engine_installed(self) -> dict[str, object]:
        """Checks if Cheat Engine (Lunar Engine) is installed in the wLib data directory."""
        if not is_linux():
            return {"installed": False, "path": "", "supported": False}

        ce_dir = get_cheat_engine_dir()
        executable_path = self._find_cheat_engine_executable(ce_dir)
        if executable_path:
            return {"installed": True, "path": executable_path}
        return {"installed": False, "path": ""}

    def _restore_cheat_engine_backup(self, ce_dir: str, backup_dir: str | None) -> str:
        if not backup_dir:
            return ""

        import os
        import shutil

        if not os.path.exists(backup_dir):
            return ""

        try:
            if os.path.exists(ce_dir):
                shutil.rmtree(ce_dir)
            _ = shutil.move(backup_dir, ce_dir)
        except Exception as e:
            return msg(
                "settings.message.failed_to_restore_previous_cheat_engine", reason=e
            )
        return ""

    def download_cheat_engine(self) -> dict[str, object]:
        """
        Downloads a safe, portable build of Cheat Engine (Lunar Engine v7.2).
        Lunar Engine is an undetected CE fork that works perfectly in Wine.
        """
        if not is_linux():
            return unsupported_on_host(
                msg("settings.message.cheat_engine_injection_support_only_available")
            )

        import os
        import shutil
        import tempfile
        import urllib.request
        import zipfile

        url = "https://github.com/visibou/lunarengine/releases/download/v.7.2/Lunar.Engine.zip"
        ce_dir = get_cheat_engine_dir()
        parent_dir = os.path.dirname(ce_dir)
        stage_dir: str | None = None
        backup_dir: str | None = None
        replacement_finished = False

        try:
            os.makedirs(parent_dir, exist_ok=True)
            stage_dir = tempfile.mkdtemp(prefix="CheatEngine-download-", dir=parent_dir)
            extract_dir = os.path.join(stage_dir, "install")
            os.makedirs(extract_dir, exist_ok=True)
            zip_path = os.path.join(stage_dir, "ce.zip")

            print(f"Downloading Cheat Engine from {url}...")

            req = urllib.request.Request(url, headers={"User-Agent": "wLib"})
            with (
                cast(
                    URLResponseContext, urllib.request.urlopen(req, timeout=30)
                ) as response,
                open(zip_path, "wb") as out_file,
            ):
                _ = out_file.write(response.read())

            with open(zip_path, "rb") as zip_file:
                if (
                    hashlib.file_digest(zip_file, "sha256").hexdigest()
                    != LUNAR_ENGINE_SHA256
                ):
                    return {
                        "success": False,
                        "error": msg(
                            "settings.message.downloaded_cheat_engine_archive_failed_sha"
                        ),
                    }

            print(f"Extracting Cheat Engine to staging directory {extract_dir}...")
            with zipfile.ZipFile(zip_path, "r") as zip_ref:
                zip_ref.extractall(extract_dir)

            os.remove(zip_path)  # cleanup

            staged_executable = self._find_cheat_engine_executable(extract_dir)
            if not staged_executable:
                return {
                    "success": False,
                    "error": msg(
                        "settings.message.extracted_successfully_but_could_not_find"
                    ),
                }

            if os.path.exists(ce_dir):
                backup_dir = tempfile.mkdtemp(
                    prefix="CheatEngine-backup-", dir=parent_dir
                )
                os.rmdir(backup_dir)
                _ = shutil.move(ce_dir, backup_dir)

            _ = shutil.move(extract_dir, ce_dir)

            check = self.is_cheat_engine_installed()
            if check["installed"]:
                print("Cheat Engine successfully installed!")
                cleanup_errors: list[str] = []
                for cleanup_path in (backup_dir, stage_dir):
                    if not cleanup_path or not os.path.exists(cleanup_path):
                        continue
                    try:
                        shutil.rmtree(cleanup_path)
                    except Exception as cleanup_error:
                        cleanup_errors.append(str(cleanup_error))

                replacement_finished = True
                if cleanup_errors:
                    return {
                        "success": False,
                        "path": check["path"],
                        "error": msg(
                            "settings.message.cheat_engine_installed_but_cleanup_failed",
                            reason=msg_join(cleanup_errors, "; "),
                        ),
                    }
                return {"success": True, "path": check["path"]}

            restore_error = self._restore_cheat_engine_backup(ce_dir, backup_dir)
            backup_dir = None
            error = msg("settings.message.extracted_successfully_but_could_not_find")
            if restore_error:
                error = msg_join((error, restore_error), "; ")
            return {
                "success": False,
                "error": error,
            }

        except Exception as e:
            restore_error = self._restore_cheat_engine_backup(ce_dir, backup_dir)
            error = str(e)
            if restore_error:
                error = msg_join((error, restore_error), "; ")
            return {"success": False, "error": error}
        finally:
            if not replacement_finished and stage_dir and os.path.exists(stage_dir):
                try:
                    shutil.rmtree(stage_dir)
                except Exception:
                    pass

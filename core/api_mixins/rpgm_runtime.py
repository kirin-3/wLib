# SPDX-License-Identifier: GPL-3.0-or-later
"""RPG Maker RTP and dependency installs into Wine prefixes."""

from __future__ import annotations

import os
import ssl
import threading
import time
from contextlib import suppress
from typing import cast


from core.host_jobs import JobCancelled, check_cancel, run_host_job
from core.host_platform import (
    get_rtp_dir,
    host_command,
    host_which,
    is_flatpak,
    is_linux,
    unsupported_on_host,
)
from core.api_mixins.base import ApiBase
from core.api_mixins.types import (
    ProgressStatus,
    RuntimeInstallTarget,
    URLResponseContext,
    new_progress_status,
)
from core.messages import msg, msg_join

RTP_DOWNLOADS_PAGE_URL = "https://www.rpgmakerweb.com/run-time-package"
KOMODO_RTP_DOWNLOAD_HOSTS = {"dl.komodo.jp"}
# dl.komodo.jp omits its intermediate. Since its May 2026 renewal the leaf is issued by
# "Sectigo Public Server Authentication CA DV R36"; the older "Sectigo RSA Domain
# Validation Secure Server CA" stays in case the host switches back.
KOMODO_SECTIGO_INTERMEDIATE_CERT_PEM = """-----BEGIN CERTIFICATE-----
MIIGTDCCBDSgAwIBAgIQOXpmzCdWNi4NqofKbqvjsTANBgkqhkiG9w0BAQwFADBf
MQswCQYDVQQGEwJHQjEYMBYGA1UEChMPU2VjdGlnbyBMaW1pdGVkMTYwNAYDVQQD
Ey1TZWN0aWdvIFB1YmxpYyBTZXJ2ZXIgQXV0aGVudGljYXRpb24gUm9vdCBSNDYw
HhcNMjEwMzIyMDAwMDAwWhcNMzYwMzIxMjM1OTU5WjBgMQswCQYDVQQGEwJHQjEY
MBYGA1UEChMPU2VjdGlnbyBMaW1pdGVkMTcwNQYDVQQDEy5TZWN0aWdvIFB1Ymxp
YyBTZXJ2ZXIgQXV0aGVudGljYXRpb24gQ0EgRFYgUjM2MIIBojANBgkqhkiG9w0B
AQEFAAOCAY8AMIIBigKCAYEAljZf2HIz7+SPUPQCQObZYcrxLTHYdf1ZtMRe7Yeq
RPSwygz16qJ9cAWtWNTcuICc++p8Dct7zNGxCpqmEtqifO7NvuB5dEVexXn9RFFH
12Hm+NtPRQgXIFjx6MSJcNWuVO3XGE57L1mHlcQYj+g4hny90aFh2SCZCDEVkAja
EMMfYPKuCjHuuF+bzHFb/9gV8P9+ekcHENF2nR1efGWSKwnfG5RawlkaQDpRtZTm
M64TIsv/r7cyFO4nSjs1jLdXYdz5q3a4L0NoabZfbdxVb+CUEHfB0bpulZQtH1Rv
38e/lIdP7OTTIlZh6OYL6NhxP8So0/sht/4J9mqIGxRFc0/pC8suja+wcIUna0HB
pXKfXTKpzgis+zmXDL06ASJf5E4A2/m+Hp6b84sfPAwQ766rI65mh50S0Di9E3Pn
2WcaJc+PILsBmYpgtmgWTR9eV9otfKRUBfzHUHcVgarub/XluEpRlTtZudU5xbFN
xx/DgMrXLUAPaI60fZ6wA+PTAgMBAAGjggGBMIIBfTAfBgNVHSMEGDAWgBRWc1hk
lfmSGrASKgRieaFAFYghSTAdBgNVHQ4EFgQUaMASFhgOr872h6YyV6NGUV3LBycw
DgYDVR0PAQH/BAQDAgGGMBIGA1UdEwEB/wQIMAYBAf8CAQAwHQYDVR0lBBYwFAYI
KwYBBQUHAwEGCCsGAQUFBwMCMBsGA1UdIAQUMBIwBgYEVR0gADAIBgZngQwBAgEw
VAYDVR0fBE0wSzBJoEegRYZDaHR0cDovL2NybC5zZWN0aWdvLmNvbS9TZWN0aWdv
UHVibGljU2VydmVyQXV0aGVudGljYXRpb25Sb290UjQ2LmNybDCBhAYIKwYBBQUH
AQEEeDB2ME8GCCsGAQUFBzAChkNodHRwOi8vY3J0LnNlY3RpZ28uY29tL1NlY3Rp
Z29QdWJsaWNTZXJ2ZXJBdXRoZW50aWNhdGlvblJvb3RSNDYucDdjMCMGCCsGAQUF
BzABhhdodHRwOi8vb2NzcC5zZWN0aWdvLmNvbTANBgkqhkiG9w0BAQwFAAOCAgEA
YtOC9Fy+TqECFw40IospI92kLGgoSZGPOSQXMBqmsGWZUQ7rux7cj1du6d9rD6C8
ze1B2eQjkrGkIL/OF1s7vSmgYVafsRoZd/IHUrkoQvX8FZwUsmPu7amgBfaY3g+d
q1x0jNGKb6I6Bzdl6LgMD9qxp+3i7GQOnd9J8LFSietY6Z4jUBzVoOoz8iAU84OF
h2HhAuiPw1ai0VnY38RTI+8kepGWVfGxfBWzwH9uIjeooIeaosVFvE8cmYUB4TSH
5dUyD0jHct2+8ceKEtIoFU/FfHq/mDaVnvcDCZXtIgitdMFQdMZaVehmObyhRdDD
4NQCs0gaI9AAgFj4L9QtkARzhQLNyRf87Kln+YU0lgCGr9HLg3rGO8q+Y4ppLsOd
unQZ6ZxPNGIfOApbPVf5hCe58EZwiWdHIMn9lPP6+F404y8NNugbQixBber+x536
WrZhFZLjEkhp7fFXf9r32rNPfb74X/U90Bdy4lzp3+X1ukh1BuMxA/EEhDoTOS3l
7ABvc7BYSQubQ2490OcdkIzUh3ZwDrakMVrbaTxUM2p24N6dB+ns2zptWCva6jzW
r8IWKIMxzxLPv5Kt3ePKcUdvkBU/smqujSczTzzSjIoR5QqQA6lN1ZRSnuHIWCvh
JEltkYnTAH41QJ6SAWO66GrrUESwN/cgZzL4JLEqz1Y=
-----END CERTIFICATE-----
-----BEGIN CERTIFICATE-----
MIIGEzCCA/ugAwIBAgIQfVtRJrR2uhHbdBYLvFMNpzANBgkqhkiG9w0BAQwFADCB
iDELMAkGA1UEBhMCVVMxEzARBgNVBAgTCk5ldyBKZXJzZXkxFDASBgNVBAcTC0pl
cnNleSBDaXR5MR4wHAYDVQQKExVUaGUgVVNFUlRSVVNUIE5ldHdvcmsxLjAsBgNV
BAMTJVVTRVJUcnVzdCBSU0EgQ2VydGlmaWNhdGlvbiBBdXRob3JpdHkwHhcNMTgx
MTAyMDAwMDAwWhcNMzAxMjMxMjM1OTU5WjCBjzELMAkGA1UEBhMCR0IxGzAZBgNV
BAgTEkdyZWF0ZXIgTWFuY2hlc3RlcjEQMA4GA1UEBxMHU2FsZm9yZDEYMBYGA1UE
ChMPU2VjdGlnbyBMaW1pdGVkMTcwNQYDVQQDEy5TZWN0aWdvIFJTQSBEb21haW4g
VmFsaWRhdGlvbiBTZWN1cmUgU2VydmVyIENBMIIBIjANBgkqhkiG9w0BAQEFAAOC
AQ8AMIIBCgKCAQEA1nMz1tc8INAA0hdFuNY+B6I/x0HuMjDJsGz99J/LEpgPLT+N
TQEMgg8Xf2Iu6bhIefsWg06t1zIlk7cHv7lQP6lMw0Aq6Tn/2YHKHxYyQdqAJrkj
eocgHuP/IJo8lURvh3UGkEC0MpMWCRAIIz7S3YcPb11RFGoKacVPAXJpz9OTTG0E
oKMbgn6xmrntxZ7FN3ifmgg0+1YuWMQJDgZkW7w33PGfKGioVrCSo1yfu4iYCBsk
Haswha6vsC6eep3BwEIc4gLw6uBK0u+QDrTBQBbwb4VCSmT3pDCg/r8uoydajotY
uK3DGReEY+1vVv2Dy2A0xHS+5p3b4eTlygxfFQIDAQABo4IBbjCCAWowHwYDVR0j
BBgwFoAUU3m/WqorSs9UgOHYm8Cd8rIDZsswHQYDVR0OBBYEFI2MXsRUrYrhd+mb
+ZsF4bgBjWHhMA4GA1UdDwEB/wQEAwIBhjASBgNVHRMBAf8ECDAGAQH/AgEAMB0G
A1UdJQQWMBQGCCsGAQUFBwMBBggrBgEFBQcDAjAbBgNVHSAEFDASMAYGBFUdIAAw
CAYGZ4EMAQIBMFAGA1UdHwRJMEcwRaBDoEGGP2h0dHA6Ly9jcmwudXNlcnRydXN0
LmNvbS9VU0VSVHJ1c3RSU0FDZXJ0aWZpY2F0aW9uQXV0aG9yaXR5LmNybDB2Bggr
BgEFBQcBAQRqMGgwPwYIKwYBBQUHMAKGM2h0dHA6Ly9jcnQudXNlcnRydXN0LmNv
bS9VU0VSVHJ1c3RSU0FBZGRUcnVzdENBLmNydDAlBggrBgEFBQcwAYYZaHR0cDov
L29jc3AudXNlcnRydXN0LmNvbTANBgkqhkiG9w0BAQwFAAOCAgEAMr9hvQ5Iw0/H
ukdN+Jx4GQHcEx2Ab/zDcLRSmjEzmldS+zGea6TvVKqJjUAXaPgREHzSyrHxVYbH
7rM2kYb2OVG/Rr8PoLq0935JxCo2F57kaDl6r5ROVm+yezu/Coa9zcV3HAO4OLGi
H19+24rcRki2aArPsrW04jTkZ6k4Zgle0rj8nSg6F0AnwnJOKf0hPHzPE/uWLMUx
RP0T7dWbqWlod3zu4f+k+TY4CFM5ooQ0nBnzvg6s1SQ36yOoeNDT5++SR2RiOSLv
xvcRviKFxmZEJCaOEDKNyJOuB56DPi/Z+fVGjmO+wea03KbNIaiGCpXZLoUmGv38
sbZXQm2V0TP2ORQGgkE49Y9Y3IBbpNV9lXj9p5v//cWoaasm56ekBYdbqbe4oyAL
l6lFhd2zi+WJN44pDfwGF/Y4QA5C5BIG+3vzxhFoYt/jmPQT2BVPi7Fp2RBgvGQq
6jG35LWjOhSbJuMLe/0CjraZwTiXWTb2qHSihrZe68Zk6s+go/lunrotEbaGmAhY
LcmsJWTyXnW0OMGuf1pGg+pRyrbxmRE1a6Vqe8YAsOf4vmSyrcjC8azjUeqkk+B5
yOGBQMkKW+ESPMFgKuOXwIlCypTPRpgSabuY0MLTDXJLR27lk8QyKGOHQ+SwMj4K
00u/I5sUKUErmgQfky3xxzlIPK1aEn8=
-----END CERTIFICATE-----
"""  # i18n-ignore: a certificate

# Proton's last processes (winedevice.exe and its container helper) end about
# two seconds after the wineserver. The install counts as running until then.
_PROTON_EXIT_SECONDS = 3.0


class RpgmRuntimeMixin(ApiBase):
    def _create_download_ssl_context(
        self, url: str, *, include_komodo_intermediate: bool = False
    ) -> ssl.SSLContext:
        import urllib.parse

        cafile = (os.environ.get("SSL_CERT_FILE") or "").strip()
        if cafile and not os.path.isfile(cafile):
            cafile = ""

        context = ssl.create_default_context(cafile=cafile or None)

        hostname = (urllib.parse.urlparse(url).hostname or "").lower()
        if include_komodo_intermediate and hostname in KOMODO_RTP_DOWNLOAD_HOSTS:
            context.load_verify_locations(cadata=KOMODO_SECTIGO_INTERMEDIATE_CERT_PEM)

        return context

    def _is_tls_verification_error(self, error: BaseException) -> bool:
        import ssl
        import urllib.error

        if isinstance(error, ssl.SSLCertVerificationError):
            return True

        if isinstance(error, urllib.error.URLError):
            reason = error.reason
            if isinstance(reason, ssl.SSLCertVerificationError):
                return True

        return "CERTIFICATE_VERIFY_FAILED" in str(error)

    def _open_url_with_targeted_tls_fallback(
        self, request: object, timeout: int = 30
    ) -> URLResponseContext:
        import urllib.error
        import urllib.parse
        import urllib.request

        request_obj: urllib.request.Request | str = cast(
            urllib.request.Request | str, request
        )
        request_url = str(getattr(request_obj, "full_url", request_obj))
        hostname = (urllib.parse.urlparse(request_url).hostname or "").lower()
        default_context = self._create_download_ssl_context(request_url)

        try:
            return cast(
                URLResponseContext,
                urllib.request.urlopen(
                    request_obj, context=default_context, timeout=timeout
                ),
            )
        except urllib.error.URLError as error:
            if hostname not in KOMODO_RTP_DOWNLOAD_HOSTS:
                raise

            if not self._is_tls_verification_error(error):
                raise

            print(
                f"Retrying {request_url} with bundled Sectigo intermediate certificate after TLS verification failure."
            )
            fallback_context = self._create_download_ssl_context(
                request_url, include_komodo_intermediate=True
            )
            return cast(
                URLResponseContext,
                urllib.request.urlopen(
                    request_obj, context=fallback_context, timeout=timeout
                ),
            )

    def _format_rtp_download_error(self, url: str, error: BaseException) -> str:
        import urllib.parse

        hostname = (urllib.parse.urlparse(url).hostname or "").lower()
        if hostname in KOMODO_RTP_DOWNLOAD_HOSTS and self._is_tls_verification_error(
            error
        ):
            return msg(
                "settings.message.download_failed_because_official_rpg_maker",
                address=RTP_DOWNLOADS_PAGE_URL,
            )

        return msg("settings.message.download_failed", reason=error)

    def _get_rtp_packages(self) -> list[dict[str, object]]:
        return [
            {
                "name": "VX Ace",  # i18n-ignore: name of a program
                "url": "https://dl.komodo.jp/rpgmakerweb/run-time-packages/RPGVXAce_RTP.zip",
                "filename": "vxace_rtp.zip",
                "sentinels": (
                    "drive_c/windows/system32/RGSS300.dll",
                    "drive_c/windows/system32/RGSS301.dll",
                    "drive_c/Program Files/Common Files/Enterbrain/RGSS3/RPGVXAce",
                    "drive_c/Program Files (x86)/Common Files/Enterbrain/RGSS3/RPGVXAce",
                ),
            },
            {
                "name": "VX",
                "url": "https://dl.komodo.jp/rpgmakerweb/run-time-packages/vx_rtp102e.zip",
                "filename": "vx_rtp.zip",
                "sentinels": (
                    "drive_c/windows/system32/RGSS202E.dll",
                    "drive_c/Program Files/Common Files/Enterbrain/RGSS2/RPGVX",
                    "drive_c/Program Files (x86)/Common Files/Enterbrain/RGSS2/RPGVX",
                ),
            },
            {
                "name": "XP",
                "url": "https://dl.komodo.jp/rpgmakerweb/run-time-packages/xp_rtp104e.exe",
                "filename": "xp_rtp104e.exe",
                "sentinels": (
                    "drive_c/windows/system32/RGSS104E.dll",
                    "drive_c/Program Files/Common Files/Enterbrain/RGSS/Standard",
                    "drive_c/Program Files (x86)/Common Files/Enterbrain/RGSS/Standard",
                ),
            },
            {
                "name": "2003",
                "url": "https://dl.komodo.jp/rpgmakerweb/run-time-packages/rpg2003_rtp_installer.zip",
                "filename": "rpg2003_rtp.zip",
                "sentinels": (
                    "drive_c/Program Files/Common Files/ASCII/RPG2003",
                    "drive_c/Program Files (x86)/Common Files/ASCII/RPG2003",
                    "drive_c/Program Files/Common Files/ASCII/RPG2003RTP",
                    "drive_c/Program Files (x86)/Common Files/ASCII/RPG2003RTP",
                    "drive_c/Program Files/Common Files/Enterbrain/RTP/2003",
                    "drive_c/Program Files (x86)/Common Files/Enterbrain/RTP/2003",
                    "drive_c/users/{user}/AppData/Roaming/KADOKAWA/Common/RPG Maker 2003 RTP",
                ),
            },
        ]

    def _runtime_sentinel_exists(
        self, resolved_prefix: str, relative_path: str
    ) -> bool:
        if "{user}" not in relative_path:
            return os.path.exists(os.path.join(resolved_prefix, relative_path))

        users_dir = os.path.join(resolved_prefix, "drive_c", "users")
        if not os.path.isdir(users_dir):
            return False

        for user_name in os.listdir(users_dir):
            candidate = os.path.join(
                resolved_prefix, relative_path.replace("{user}", user_name)
            )
            if os.path.exists(candidate):
                return True

        return False

    def _verify_rtp_packages(self, resolved_prefix: str) -> dict[str, bool]:
        verified: dict[str, bool] = {}
        for package in self._get_rtp_packages():
            package_name = str(package["name"])
            sentinels = cast(tuple[str, ...], package["sentinels"])
            verified[package_name] = any(
                self._runtime_sentinel_exists(resolved_prefix, relative_path)
                for relative_path in sentinels
            )
        return verified

    def _rtps_installed_in_prefix(self, resolved_prefix: str) -> bool:
        package_status = self._verify_rtp_packages(resolved_prefix)
        return bool(package_status) and all(package_status.values())

    def _dlls_installed_in_prefix(self, resolved_prefix: str) -> bool:
        sentinels = (
            "drive_c/windows/Fonts/arial.ttf",
            "drive_c/windows/system32/d3dcompiler_47.dll",
            "drive_c/windows/system32/msvcr120.dll",
            "drive_c/windows/system32/vcruntime140.dll",
            "drive_c/windows/Microsoft.NET/Framework/v4.0.30319",
        )
        return all(
            os.path.exists(os.path.join(resolved_prefix, relative_path))
            for relative_path in sentinels
        )

    def _stop_install_prefix(
        self, target: RuntimeInstallTarget, env: dict[str, str]
    ) -> None:
        """End every Windows program left in the prefix of a stopped install.

        The wineserver and programs with their own session are not in the
        installer's process group. No wLib game can start on this prefix
        while the install counts as running.
        """
        import subprocess

        prefix = target["resolved_prefix"]
        # A game that Steam started on this prefix since then must keep running.
        if not os.path.isdir(prefix) or self.launcher.game_using_prefix(prefix):
            return
        if target["is_proton"]:
            from core.umu import resolve_codename

            try:
                runner = resolve_codename(target["proton_path"])
            except ValueError:
                return
            folder = os.path.realpath(
                runner if os.path.isdir(runner) else os.path.dirname(runner)
            )
            wineserver = next(
                (
                    path
                    for layout in ("files", "dist")
                    if os.path.isfile(
                        path := os.path.join(folder, layout, "bin", "wineserver")
                    )
                ),
                None,
            )
        else:
            wine = os.path.realpath(self._plain_wine_binary(target) or "wine")
            wineserver = host_which(
                os.path.join(os.path.dirname(wine), "wineserver")
            ) or host_which("wineserver")
        if not wineserver:
            return
        stop_env = {**env, "WINEPREFIX": prefix}
        try:
            _ = subprocess.run(
                host_command([wineserver, "-k"], env=stop_env),
                env=stop_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"Could not stop the wineserver of {prefix}: {exc}")
        if target["is_proton"]:
            time.sleep(_PROTON_EXIT_SECONDS)

    def _finish_runtime_install(
        self, status: ProgressStatus, *, error: str = "", cancelled: bool = False
    ) -> None:
        with self._status_lock:
            status.update(
                running=False,
                current="",
                error=error,
                cancelling=False,
                cancelled=cancelled,
            )

    def cancel_runtime_install(self, job: object = None) -> dict[str, object]:
        """Stop the running Winetricks ("deps") or RTP ("rtps") install.

        Returns at once. get_install_status() keeps `running` with `cancelling`
        until the processes ended, then reports `cancelled`.
        """
        if not is_linux():
            return unsupported_on_host(
                msg("settings.message.wine_prefix_installs_only_available")
            )
        if job not in ("deps", "rtps"):
            return {"success": False, "error": msg("settings.message.unknown_install")}
        with self._status_lock:
            if job == "deps":
                status, cancel = self._deps_install_status, self._deps_install_cancel
            else:
                status, cancel = self._rtp_install_status, self._rtp_install_cancel
            if not status["running"]:
                return {
                    "success": False,
                    "error": msg("settings.message.install_not_running"),
                    "error_code": "not_running",
                }
            status["cancelling"] = True
            cancel.set()
        return {"success": True}

    def install_rpgmaker_dependencies(
        self, prefix_path: str | None = None, proton_path: str | None = None
    ) -> dict[str, object]:
        """
        Runs winetricks to install the common dependencies needed for RPGMaker/Unity visual novels.
        """
        if not is_linux():
            return unsupported_on_host(
                msg(
                    "settings.message.winetricks_dependency_installation_only_available"
                )
            )

        try:
            env, target = self._build_runtime_install_env(prefix_path, proton_path)
        except (OSError, ValueError) as exc:
            return {
                "success": False,
                "error": msg(
                    "settings.message.could_not_prepare_wine_prefix", reason=exc
                ),
            }
        try:
            winetricks_command, env = self._winetricks_command(target, env)
        except (OSError, ValueError) as exc:
            return {"success": False, "error": str(exc)}

        verbs = [
            "corefonts",
            "d3dcompiler_42",
            "d3dcompiler_43",
            "d3dcompiler_47",
            "d3dx9",
            "d3dx11_42",
            "d3dx11_43",
            "quartz",
            "directshow",
            "wmp9",
            "dotnetdesktop8",
            "vcrun2013",
            "vcrun2022",
            "dotnet40",
            "dotnet45",
            "dotnet46",
            "dotnet461",
            "dotnet462",
            "dotnet472",
            "allfonts",
            "cjkfonts",
            "consolas",
            "unifont",
            "vcrun6",
            "vcrun2010",
            "dotnetcoredesktop3",
        ]
        command = [*winetricks_command, "-q", *verbs]
        print(
            f"Running winetricks command in {env.get('WINEPREFIX')}: {' '.join(command)}"
        )
        from core.game_sandbox import normalize_prefix

        deps_prefix = normalize_prefix(env.get("WINEPREFIX", ""))

        with self._status_lock:
            if self._prefix_tool_running():
                return {
                    "success": False,
                    "error": msg("settings.message.close_open_wine_prefix_tool_first"),
                }
            running_title = self.launcher.game_using_prefix(deps_prefix)
            if running_title:
                return {
                    "success": False,
                    "error": msg(
                        "settings.message.close_first_running_on_wine_prefix",
                        title=running_title,
                    ),
                }
            # winetricks verbs run wineserver -k/-w, which would break a parallel install.
            if (
                self._deps_install_status["running"]
                or self._rtp_install_status["running"]
            ):
                return {
                    "success": False,
                    "error": msg("settings.message.another_install_already_running"),
                }
            status = new_progress_status(
                running=True,
                total=len(verbs),
                current=verbs[0],
                prefix=target["base_prefix"],
            )
            cancel = threading.Event()
            self._deps_install_status: ProgressStatus = status
            self._deps_install_cancel: threading.Event = cancel
            self._deps_install_prefix: str = deps_prefix

        # We run this in a background thread so we don't block the UI returning 'success' immediately
        # (Winetricks downloads huge MS packages that take longer than the IPC timeout)
        def _install_deps():
            try:
                for i, verb in enumerate(verbs):
                    with self._status_lock:
                        check_cancel(cancel)
                        status.update(done=i, current=verb, prefix_changed=True)
                    print(f"Installing winetricks verb {i + 1}/{len(verbs)}: {verb}")
                    exit_code = run_host_job(
                        [*winetricks_command, "-q", verb],
                        env,
                        cancel,
                        stop_prefix=lambda: self._stop_install_prefix(target, env),
                    )
                    if exit_code != 0:
                        raise RuntimeError(
                            msg(
                                "settings.message.winetricks_failed_while_installing_exit_code",
                                name=verb,
                                code=exit_code,
                            )
                        )
                with self._status_lock:
                    status["done"] = len(verbs)
                self._finish_runtime_install(status)
                print(
                    f"Finished installing winetricks dependencies for {target['resolved_prefix']}."
                )
            except JobCancelled:
                self._finish_runtime_install(status, cancelled=True)
                print("Winetricks install cancelled.")
            except Exception as e:
                self._finish_runtime_install(status, error=str(e))
                print(f"Winetricks encountered an error: {e}")

        threading.Thread(target=_install_deps, daemon=True).start()
        return {"success": True}

    def install_rpgmaker_rtp(
        self,
        prefix_path: str | None = None,
        proton_path: str | None = None,
        game_id: object = None,
    ) -> dict[str, object]:
        """
        Downloads and installs RPG Maker VX Ace, VX, XP, and 2003 RTPs into the configured wine prefix.
        Currently downloads the official zips and triggers their setup.exe silently.
        """
        if not is_linux():
            return unsupported_on_host(
                msg("settings.message.wine_prefix_rpg_maker_rtp_installation")
            )

        import shutil
        import urllib.request
        import zipfile

        try:
            env, target = self._build_runtime_install_env(
                prefix_path, proton_path, game_id
            )
        except (OSError, ValueError) as exc:
            return {
                "success": False,
                "error": msg(
                    "settings.message.could_not_prepare_wine_prefix", reason=exc
                ),
            }
        rtps = self._get_rtp_packages()

        runner_command: list[str]
        if target["is_proton"]:
            from core.umu import build_umu_invocation

            try:
                command, env = build_umu_invocation(
                    "placeholder.exe",
                    prefix=target["base_prefix"],
                    runner=target["proton_path"],
                    environment=env,
                )
                runner_command = command[:-1]
            except (OSError, ValueError) as exc:
                return {"success": False, "error": str(exc)}
        else:
            wine_binary = self._plain_wine_binary(target)
            if not wine_binary:
                return {
                    "success": False,
                    "error": msg("game.message.wine_not_installed"),
                }
            runner_command = [wine_binary]

        status = new_progress_status(
            running=True,
            total=len(rtps),
            current=str(rtps[0]["name"]),
            prefix=target["base_prefix"],
        )
        cancel = threading.Event()

        # We run this in a background thread so we don't block the UI returning 'success' immediately
        def _install_rtps():
            rtp_dir = get_rtp_dir()
            os.makedirs(rtp_dir, exist_ok=True)

            failures: list[str] = []

            for i, rtp in enumerate(rtps):
                rtp_name = str(rtp["name"])
                with self._status_lock:
                    check_cancel(cancel)
                    status.update(done=i, current=rtp_name)
                download_path = os.path.join(rtp_dir, str(rtp["filename"]))
                extract_path = os.path.join(rtp_dir, rtp_name.replace(" ", "_"))

                print(f"Downloading {rtp_name} RTP...")
                # Earlier builds could leave an empty file behind after a failed download.
                if (
                    not os.path.isfile(download_path)
                    or os.path.getsize(download_path) == 0
                ):
                    part_path = f"{download_path}.part"
                    try:
                        req = urllib.request.Request(
                            str(rtp["url"]), headers={"User-Agent": "Mozilla/5.0"}
                        )
                        with (
                            self._open_url_with_targeted_tls_fallback(
                                req, timeout=30
                            ) as response,
                            open(part_path, "wb") as out_file,
                        ):
                            while chunk := response.read(64 * 1024):
                                check_cancel(cancel)
                                _ = out_file.write(chunk)
                        os.replace(part_path, download_path)
                    except JobCancelled:
                        with suppress(OSError):
                            os.remove(part_path)
                        raise
                    except Exception as e:
                        formatted_error = self._format_rtp_download_error(
                            str(rtp["url"]), e
                        )
                        failures.append(
                            msg(
                                "common.named_reason",
                                name=rtp_name,
                                reason=formatted_error,
                            )
                        )
                        print(f"Failed to download {rtp_name} RTP: {formatted_error}")
                        continue

                setup_exe = None

                if download_path.endswith(".exe"):
                    setup_exe = download_path
                else:
                    print(f"Extracting {rtp_name} RTP...")
                    if not os.path.exists(extract_path):
                        staging_path = f"{extract_path}.part"
                        try:
                            shutil.rmtree(staging_path, ignore_errors=True)
                            with zipfile.ZipFile(download_path, "r") as zf:
                                for member in zf.infolist():
                                    check_cancel(cancel)
                                    _ = zf.extract(member, staging_path)
                            os.replace(staging_path, extract_path)
                        except JobCancelled:
                            # The download is complete: the next run uses it.
                            shutil.rmtree(staging_path, ignore_errors=True)
                            raise
                        except Exception as e:
                            # Start clean next time: re-download and re-extract.
                            shutil.rmtree(staging_path, ignore_errors=True)
                            with suppress(OSError):
                                os.remove(download_path)
                            failures.append(
                                msg(
                                    "settings.message.extract_failed",
                                    name=rtp_name,
                                    reason=e,
                                )
                            )
                            print(f"Failed to extract {rtp_name} RTP: {e}")
                            continue

                    # Find the setup executable inside the extracted folder
                    for root, _dirs, files in os.walk(extract_path):
                        for f in files:
                            if f.lower().endswith(".exe"):
                                setup_exe = os.path.join(root, f)
                                break
                        if setup_exe:
                            break

                if setup_exe is None:
                    # Likely a half-extracted folder from an earlier build; redo it next time.
                    shutil.rmtree(extract_path, ignore_errors=True)
                    failures.append(
                        msg(
                            "settings.message.installer_executable_not_found",
                            name=rtp_name,
                        )
                    )
                    continue

                print(f"Installing {rtp_name} RTP silently in prefix...")
                setup_exe_str = str(setup_exe)
                command = [*runner_command, setup_exe_str, "/S", "/v/qn"]
                try:
                    with self._status_lock:
                        check_cancel(cancel)
                        status["prefix_changed"] = True
                    exit_code = run_host_job(
                        command,
                        env,
                        cancel,
                        stop_prefix=lambda: self._stop_install_prefix(target, env),
                        timeout=120,
                    )
                    if exit_code != 0:
                        raise RuntimeError(
                            msg("settings.message.exit_code", code=exit_code)
                        )
                    if not self._verify_rtp_packages(target["resolved_prefix"]).get(
                        rtp_name, False
                    ):
                        failures.append(
                            msg(
                                "settings.message.required_runtime_files_not_found",
                                name=rtp_name,
                            )
                        )
                    else:
                        print(f"Finished installing {rtp_name} RTP.")
                except JobCancelled:
                    raise
                except Exception as e:
                    failures.append(
                        msg("settings.message.install_failed", name=rtp_name, reason=e)
                    )
                    print(f"Wine failed to run {rtp_name} setup: {e}")
                    # A silently truncated download would otherwise be reused
                    # forever; force the next attempt to download it again.
                    if os.path.abspath(str(setup_exe)) == os.path.abspath(
                        download_path
                    ):
                        with suppress(OSError):
                            os.remove(download_path)

            final_error = ""
            if failures:
                final_error = msg_join(failures, "; ")

            if not final_error and not self._rtps_installed_in_prefix(
                target["resolved_prefix"]
            ):
                final_error = msg("settings.message.required_rtp_files_not_found")

            with self._status_lock:
                status["done"] = len(rtps)
            self._finish_runtime_install(status, error=final_error)

            if final_error:
                print(
                    f"RTP installation did not verify successfully for {target['resolved_prefix']}: {final_error}"
                )
            else:
                print(
                    f"All RTPs installed successfully in {target['resolved_prefix']}."
                )

        def _download_and_install():
            # A failure before the per-package loop (for example the RTP cache
            # folder being unwritable) would otherwise leave the status stuck on
            # running forever and block every later installer.
            try:
                _install_rtps()
            except JobCancelled:
                self._finish_runtime_install(status, cancelled=True)
                print("RTP installation cancelled.")
            except Exception as exc:
                message = str(exc) or msg("settings.message.rtp_installation_failed")
                self._finish_runtime_install(status, error=message)
                print(f"RTP installation stopped unexpectedly: {message}")

        from core.game_sandbox import normalize_prefix

        rtp_prefix = normalize_prefix(env.get("WINEPREFIX", ""))
        with self._status_lock:
            if self._prefix_tool_running():
                return {
                    "success": False,
                    "error": msg("settings.message.close_open_wine_prefix_tool_first"),
                }
            running_title = self.launcher.game_using_prefix(rtp_prefix)
            if running_title:
                return {
                    "success": False,
                    "error": msg(
                        "settings.message.close_first_running_on_wine_prefix",
                        title=running_title,
                    ),
                }
            if (
                self._deps_install_status["running"]
                or self._rtp_install_status["running"]
            ):
                return {
                    "success": False,
                    "error": msg("settings.message.another_install_already_running"),
                }
            self._rtp_install_prefix: str = rtp_prefix
            self._rtp_install_status: ProgressStatus = status
            self._rtp_install_cancel: threading.Event = cancel
        threading.Thread(target=_download_and_install, daemon=True).start()
        return {"success": True}

    def get_install_status(
        self, prefix_path: str | None = None, proton_path: str | None = None
    ) -> dict[str, object]:
        """Returns the current status of background DLL and RTP installs, plus whether they've previously completed."""
        if not is_linux():
            # The frontend types deps/rtps as full progress payloads, so report
            # idle installers here instead of empty objects.
            return {
                "success": False,
                "error": msg(
                    "settings.message.wine_proton_runtime_installers_only_available"
                ),
                "code": "unsupported_platform",
                "deps": new_progress_status(),
                "rtps": new_progress_status(),
                "dlls_installed": False,
                "rtps_installed": False,
            }

        with self._status_lock:
            deps_status = self._deps_install_status.copy()
            rtp_status = self._rtp_install_status.copy()

        target = self._resolve_runtime_install_target(prefix_path, proton_path)

        def cancelled_here(status: ProgressStatus) -> bool:
            # The files these checks look for can exist before the last package
            # is in, so a cancelled install must not count as installed.
            return (
                status["cancelled"]
                and status["prefix_changed"]
                and status["prefix"] == target["base_prefix"]
            )

        return {
            "success": True,
            "deps": deps_status,
            "rtps": rtp_status,
            "dlls_installed": not cancelled_here(deps_status)
            and self._dlls_installed_in_prefix(target["resolved_prefix"]),
            "rtps_installed": not cancelled_here(rtp_status)
            and self._rtps_installed_in_prefix(target["resolved_prefix"]),
            "prefix": target["base_prefix"],
        }

    def get_rpgmaker_runner_install_status(self) -> dict[str, object]:
        """Return the shared background install status for RPG Maker Linux runner and mkxp-z."""
        if not is_linux():
            return {
                "success": False,
                "code": "unsupported_platform",
                "error": msg("settings.message.rpg_maker_linux_runner_installation"),
                "running": False,
                "target": "",
                "stage": "",
                "done": 0,
                "total": 0,
            }
        with self._status_lock:
            status = dict(
                getattr(
                    self,
                    "_rpgm_runner_install_status",
                    {
                        "running": False,
                        "target": "",
                        "stage": "",
                        "done": 0,
                        "total": 0,
                        "error": "",
                    },
                )
            )
        return {"success": True, **status}

    def _start_rpgmaker_runner_install(
        self, target: str, initial_stage: str
    ) -> dict[str, object]:
        from core import rpgmaker_runner

        if not is_linux():
            return unsupported_on_host(
                msg("settings.message.rpg_maker_linux_runner_installation")
            )

        installability = rpgmaker_runner.runner_installability()
        if not installability["supported"]:
            return {"success": False, "error": installability["reason"]}

        runner_status = self.launcher.get_rpgmaker_linux_runner_status()
        if target == "runner":
            if runner_status["available"]:
                return {
                    "success": False,
                    "error": msg(
                        "settings.message.rpg_maker_linux_runner_already_installed"
                    ),
                }
            if not installability["can_install"]:
                return {"success": False, "error": installability["reason"]}
        elif target == "mkxpz":
            if not runner_status["available"]:
                return {
                    "success": False,
                    "error": msg(
                        "settings.message.install_rpg_maker_linux_runner_before_mkxp_z"
                    ),
                }
            if runner_status["mkxpz"]["installed"]:
                return {
                    "success": False,
                    "error": msg("settings.message.mkxp_z_already_installed"),
                }
        else:
            return {
                "success": False,
                "error": msg("settings.message.unknown_install_target", folder=target),
            }

        with self._status_lock:
            if self._rpgm_runner_install_status.get("running"):
                return {
                    "success": False,
                    "error": msg(
                        "settings.message.another_rpg_maker_linux_runner_install"
                    ),
                }
            self._rpgm_runner_install_status: dict[str, object] = {
                "running": True,
                "target": target,
                "stage": initial_stage,
                "done": 0,
                "total": 0,
                "error": "",
            }

        def _on_progress(stage: str, done: int, total: int) -> None:
            with self._status_lock:
                self._rpgm_runner_install_status["stage"] = stage
                self._rpgm_runner_install_status["done"] = done
                self._rpgm_runner_install_status["total"] = total

        def _worker() -> None:
            error = ""
            try:
                if target == "runner":
                    _ = rpgmaker_runner.install_runner(_on_progress)
                else:
                    _ = rpgmaker_runner.install_mkxpz(_on_progress)
            except Exception as exc:
                error = str(exc) or msg("settings.message.installation_failed")
            with self._status_lock:
                self._rpgm_runner_install_status = {
                    "running": False,
                    "target": target,
                    "stage": "",
                    "done": 0,
                    "total": 0,
                    "error": error,
                }

        threading.Thread(target=_worker, daemon=True).start()
        return {"success": True}

    def install_rpgmaker_linux_runner(self) -> dict[str, object]:
        """Download, verify, and install the pinned RPG Maker Linux runner in the background."""
        return self._start_rpgmaker_runner_install(
            "runner", msg("settings.page.starting_rpgmaker_linux_runner")
        )

    def install_rpgmaker_mkxpz(self) -> dict[str, object]:
        """Download, verify, and install the pinned mkxp-z module in the background."""
        return self._start_rpgmaker_runner_install(
            "mkxpz", msg("settings.message.starting_mkxp_z_installation")
        )

    # --- EasyRPG Player (core/easyrpg.py) ----------------------------------

    def get_easyrpg_status(self) -> dict[str, object]:
        """Where EasyRPG Player is (Settings, host, wLib's copy) and if wLib can install it."""
        from core import easyrpg
        from core.database import get_setting

        status = easyrpg.easyrpg_status(
            str(get_setting(easyrpg.PLAYER_PATH_SETTING) or "")
        )
        return {
            "success": True,
            **status,
            "pinned_version": easyrpg.EASYRPG_VERSION,
            "flatpak": is_flatpak(),
            "rtp_2003_default": easyrpg.default_rtp_2003(),
        }

    def install_easyrpg(self) -> dict[str, object]:
        """Download and install the pinned EasyRPG Player in the background."""
        from core import easyrpg

        supported, reason = easyrpg.install_support()
        if not supported:
            return {"success": False, "error": reason, "error_code": "unsupported"}
        if not self._easyrpg_install_job.start():
            return {
                "success": False,
                "error": msg("settings.message.easyrpg_player_already_installed"),
                "error_code": "busy",
            }
        return {"success": True}

    def get_easyrpg_install_status(self) -> dict[str, object]:
        """The background EasyRPG Player install: state, stage, progress, error."""
        return {"success": True, **self._easyrpg_install_job.status()}

    # --- RPG Maker Linux runner: scripts and NW.js versions -----------------

    def get_rpgmaker_runner_options(self, request: object = None) -> dict[str, object]:
        """What the runner options of a game can do now.

        `request["targets"]` holds the default target first, each with its
        path and the launch mode in effect. Without targets the answer is about
        the runner alone (Settings). `uses_runner` is true when at least one
        MV or MZ target starts with the runner.
        """
        if not is_linux():
            return unsupported_on_host(
                msg("settings.message.rpg_maker_linux_runner_only_available")
            )
        from core import nwjs_downloads, nwjs_versions, rpgmaker_runner, runner_scripts
        from core.database import get_setting, normalize_launch_mode

        values = cast(dict[str, object], request) if isinstance(request, dict) else {}
        raw_targets = values.get("targets")
        targets = (
            cast(list[object], raw_targets) if isinstance(raw_targets, list) else []
        )
        available = self.launcher.get_rpgmaker_linux_runner_status()["available"]
        default_engine = ""
        runner_engines: set[str] = set()
        for index, item in enumerate(targets):
            if not isinstance(item, dict):
                continue
            target = cast(dict[str, object], item)
            path = os.path.expanduser(str(target.get("exe_path") or "").strip())
            engine = (
                rpgmaker_runner.runner_engine(os.path.dirname(path)) if path else ""
            )
            if index == 0:
                default_engine = engine
            if engine not in runner_scripts.SCRIPT_ENGINES or not available:
                continue
            mode = normalize_launch_mode(target.get("launch_mode"))
            if mode == "auto":
                runtime = rpgmaker_runner.resolve_auto_runtime(
                    path,
                    auto_inject_ce=values.get("auto_inject_ce") is True,
                    custom_prefix=str(values.get("custom_prefix") or ""),
                    proton_version=str(values.get("proton_version") or ""),
                    sandboxed=values.get("sandboxed") is True,
                    runner_available=True,
                )["runtime"]
                mode = "rpgmaker_linux" if runtime == "rpgmaker_linux" else ""
            if mode == "rpgmaker_linux":
                runner_engines.add(engine)
        # 500 save slots works in the MV targets of a game that has both.
        engine = min(runner_engines) if runner_engines else default_engine
        if engine not in runner_scripts.SCRIPT_ENGINES:
            engine = ""
        files_dir = rpgmaker_runner.runner_files_dir()
        installed = runner_scripts.installed_scripts(files_dir) if available else []
        versions = nwjs_versions.installed_versions(files_dir) if available else []
        return {
            "success": True,
            "engine": engine,
            "runner_available": available,
            "uses_runner": bool(runner_engines),
            "scripts": [
                {"id": script, "available": script in installed}
                for script in (
                    runner_scripts.engine_scripts(engine)
                    if engine
                    else runner_scripts.SCRIPT_FILES
                )
            ],
            "default_scripts": runner_scripts.scripts_for(
                "", get_setting(runner_scripts.SETTING), engine
            ),
            "versions": [item.version for item in versions],
            "download_error": nwjs_downloads.download_support(),
        }

    def _nwjs_files_dir(self) -> str:
        """The runner's files, or "" while the runner is not found."""
        from core import rpgmaker_runner

        if not self.launcher.get_rpgmaker_linux_runner_status()["available"]:
            return ""
        return rpgmaker_runner.runner_files_dir()

    def get_nwjs_versions(self) -> dict[str, object]:
        """The installed NW.js versions, newest first, with size and use."""
        if not is_linux():
            return unsupported_on_host(
                msg("settings.message.choosing_nw_js_version_only_available")
            )
        from core.database import count_nwjs_version_games
        from core.nwjs_versions import folder_size, installed_versions

        games = count_nwjs_version_games()
        files_dir = self._nwjs_files_dir()
        return {
            "success": True,
            "versions": [
                {
                    "version": item.version,
                    "sdk": item.sdk,
                    "size": sum(folder_size(folder) for folder in item.folders),
                    "games": games.get(item.version, 0),
                }
                for item in (installed_versions(files_dir) if files_dir else [])
            ],
        }

    def get_nwjs_downloads(self) -> dict[str, object]:
        """Ask nwjs.io for the versions to download (only on the user's click)."""
        if not is_linux():
            return unsupported_on_host(
                msg("settings.message.choosing_nw_js_version_only_available")
            )
        from core.nwjs_downloads import NwjsError, download_support, fetch_versions

        reason = download_support()
        if reason:
            return {"success": False, "error": reason, "error_code": "unsupported"}
        try:
            return {"success": True, "versions": fetch_versions()}
        except NwjsError as exc:
            return {"success": False, "error": str(exc)}

    def download_nwjs_version(
        self, version: object = "", game_id: object = None
    ) -> dict[str, object]:
        """Download a version in the background; it becomes the game's choice."""
        if not is_linux():
            return unsupported_on_host(
                msg("settings.message.choosing_nw_js_version_only_available")
            )
        from core.database import update_game
        from core.nwjs_downloads import OLDEST_VERSION, download_support
        from core.nwjs_versions import (
            installed_versions,
            normalize_version,
            version_key,
        )

        clean = normalize_version(version) if isinstance(version, str) else None
        if not clean or version_key(clean) < version_key(OLDEST_VERSION):
            return {
                "success": False,
                "error": msg("settings.message.choose_nw_js_version"),
            }
        chosen_for = self._coerce_db_id(game_id)
        reason = download_support()
        if reason:
            return {"success": False, "error": reason, "error_code": "unsupported"}
        files_dir = self._nwjs_files_dir()
        if not files_dir:
            return {
                "success": False,
                "error": msg("settings.message.install_rpg_maker_linux_runner"),
                "error_code": "runner_missing",
            }
        if any(item.version == clean for item in installed_versions(files_dir)):
            return {
                "success": False,
                "error": msg("settings.message.nw_js_already_installed", version=clean),
                "error_code": "installed",
            }

        def finished(done: str) -> None:
            if chosen_for is not None:
                _ = update_game(chosen_for, {"nwjs_version": done})
                self._post_ui_event("wlib-refresh-library", {"game_id": chosen_for})

        if not self._nwjs_download.start(files_dir, clean, finished):
            return {
                "success": False,
                "error": msg("settings.message.another_nw_js_version_downloading"),
                "error_code": "busy",
            }
        return {"success": True}

    def get_nwjs_download_status(self) -> dict[str, object]:
        """The background NW.js download: state, stage, progress, error."""
        return {"success": True, **self._nwjs_download.status()}

    def cancel_nwjs_download(self) -> dict[str, object]:
        """Stop the download. The status says `cancelled` once it ended."""
        if not self._nwjs_download.cancel():
            return {
                "success": False,
                "error": msg("settings.message.no_nw_js_version_downloading"),
                "error_code": "not_running",
            }
        return {"success": True}

    def remove_nwjs_version(self, version: object = "") -> dict[str, object]:
        """Remove an installed version; its games go back to the default."""
        if not is_linux():
            return unsupported_on_host(
                msg("settings.message.choosing_nw_js_version_only_available")
            )
        from core.database import clear_nwjs_version
        from core.nwjs_downloads import NwjsError, remove_version
        from core.nwjs_versions import normalize_version

        clean = normalize_version(version) if isinstance(version, str) else None
        files_dir = self._nwjs_files_dir()
        if not clean or not files_dir:
            return {
                "success": False,
                "error": msg("settings.message.nw_js_version_not_installed"),
            }
        games = 0

        def removed() -> None:
            nonlocal games
            games = clear_nwjs_version(clean)

        try:
            remove_version(files_dir, clean, removed)
        except NwjsError as exc:
            return {"success": False, "error": str(exc)}
        except Exception as exc:
            return {
                "success": False,
                "error": msg(
                    "settings.message.could_not_remove_nw_js", version=clean, reason=exc
                ),
            }
        return {"success": True, "games": games}

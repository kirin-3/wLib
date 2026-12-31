# SPDX-License-Identifier: GPL-3.0-or-later
"""NW.js versions of the RPG Maker Linux runner."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass

from core.messages import msg

VERSION_ARG = "--nwjsversion"
# Runner arguments that choose the NW.js folder. The runner refuses each of
# them together with NWJSPATH.
VERSION_ARGS = frozenset({VERSION_ARG, "--chooselatestnwjs", "--nwjspath"})
PATH_ENV = "NWJSPATH"
PROFILE_ENV = "CHROME_CONFIG_HOME"
_PROFILE_ENVS = (PROFILE_ENV, "CHROME_USER_DATA_DIR")
MISSING_CODE = "nwjs_version_missing"

_VERSION = re.compile(r"\d{1,4}\.\d{1,4}\.\d{1,4}", re.ASCII)
_FOLDER = re.compile(
    r"nwjs-(?P<sdk>sdk-)?v?(?P<version>\d{1,4}\.\d{1,4}\.\d{1,4})-linux-\w+", re.ASCII
)
# The versions that the runner's own download script accepts; it ends the
# whole start for anything else.
_RUNNER_VERSION = re.compile(r"\d\.\d{2,3}\.\d+", re.ASCII)


def normalize_version(value: object) -> str | None:
    """`0.90.0` without a `v`, "" for a blank value, None for anything else."""
    text = str(value or "").strip().lower().removeprefix("v")
    if not text:
        return ""
    return text if _VERSION.fullmatch(text) else None


def version_key(version: str) -> tuple[int, ...]:
    """Sorts 0.112.0 after 0.90.0."""
    return tuple(int(part) for part in version.split("."))


class MissingVersionError(ValueError):
    """The chosen NW.js version is not installed."""

    def __init__(self, version: str) -> None:
        super().__init__(
            msg("settings.message.nw_js_not_installed_choose_again", version=version)
        )


@dataclass(frozen=True)
class InstalledVersion:
    version: str
    # The folder that runs: the normal build, else the SDK build.
    path: str
    sdk: bool
    # Every folder of this version.
    folders: tuple[str, ...]


def versions_dir(files_dir: str) -> str:
    """The folder of the versions in the runner's files (`runner_files_dir()`)."""
    return os.path.join(files_dir, "nwjs")


def is_version_folder(path: str) -> bool:
    """Whether NW.js is in the folder: the same check as the runner's."""
    return os.path.isfile(os.path.join(path, "nw")) and os.path.isdir(
        os.path.join(path, "lib")
    )


def _folder_names(files_dir: str) -> list[str]:
    """The folders that the runner sees; it ignores links."""
    try:
        with os.scandir(versions_dir(files_dir)) as entries:
            return sorted(
                entry.name
                for entry in entries
                if not entry.name.startswith(".")
                and entry.is_dir(follow_symlinks=False)
            )
    except OSError:
        return []


def installed_versions(files_dir: str) -> list[InstalledVersion]:
    """The installed versions, newest first. The first one is the default."""
    found: dict[str, list[tuple[bool, str]]] = {}
    for name in _folder_names(files_dir):
        match = _FOLDER.fullmatch(name)
        path = os.path.join(versions_dir(files_dir), name)
        if match is None or not is_version_folder(path):
            continue
        found.setdefault(match["version"], []).append((bool(match["sdk"]), path))
    return [
        InstalledVersion(
            version=version,
            path=min(builds)[1],
            sdk=min(builds)[0],
            folders=tuple(path for _sdk, path in sorted(builds)),
        )
        for version, builds in sorted(
            found.items(), key=lambda item: version_key(item[0]), reverse=True
        )
    ]


def folder_size(path: str) -> int:
    """Bytes of the files in a version folder, without links and mounts."""
    total = 0
    for root, folders, files in os.walk(path):
        folders[:] = [f for f in folders if not os.path.ismount(os.path.join(root, f))]
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                continue
    return total


def user_chose_version(args: Iterable[str], environment: Mapping[str, str]) -> bool:
    return bool(environment.get(PATH_ENV)) or any(
        arg.split("=", 1)[0] in VERSION_ARGS for arg in args
    )


def _argument_reaches(files_dir: str, choice: InstalledVersion) -> bool:
    """Whether `--nwjsversion` makes the runner start this folder.

    With `usesdk.txt` the runner sees only SDK builds, without it only the
    others, and it searches the version as text in the folder names.
    """
    if not _RUNNER_VERSION.fullmatch(choice.version):
        return False
    sdk_only = os.path.isfile(os.path.join(files_dir, "packagefiles", "usesdk.txt"))
    pattern = re.compile(choice.version)
    matches = [
        name
        for name in _folder_names(files_dir)
        if ("sdk" in name) == sdk_only and pattern.search(name)
    ]
    return matches == [os.path.basename(choice.path)]


def _shared_profile_version(marker: str) -> tuple[int, ...]:
    """The newest version that wLib started with the shared profile."""
    try:
        with open(marker, encoding="utf-8") as stream:
            version = normalize_version(stream.read())
    except (OSError, UnicodeDecodeError):
        return ()
    return version_key(version) if version else ()


def _profile_options(
    choice: InstalledVersion,
    newest: InstalledVersion,
    environment: Mapping[str, str],
    config_home: str,
    marker_home: str,
) -> dict[str, str]:
    """NW.js upgrades the profile that all games share, and an older version
    crashes on an upgraded one. So a version uses the shared profile only when
    no newer one is installed or has used it, also one that is removed now.

    `marker_home` holds wLib's note of that version. For a sandboxed game it is
    a folder that the game cannot write, so it cannot plant a link there."""
    if any(environment.get(name) for name in _PROFILE_ENVS):
        return {}
    marker = os.path.join(marker_home, "wLib", "nwjs-profiles", "shared-version")
    used = _shared_profile_version(marker)
    if choice != newest or version_key(choice.version) < used:
        return {
            PROFILE_ENV: os.path.join(
                config_home, "wLib", "nwjs-profiles", choice.version
            )
        }
    if version_key(choice.version) > used:
        with suppress(OSError):
            os.makedirs(os.path.dirname(marker), exist_ok=True)
            with open(marker, "w", encoding="utf-8") as stream:
                _ = stream.write(choice.version)
    return {}


def launch_options(
    files_dir: str,
    version: str,
    args: Iterable[str],
    environment: Mapping[str, str],
    config_home: str,
    marker_home: str = "",
) -> tuple[list[str], dict[str, str]]:
    """(runner arguments, variables) that make a game use its version.

    `version` is the choice of the game; "" is the newest installed one. The
    runner alone takes the version that ran last, so wLib names one as soon as
    there is more than one. Raises MissingVersionError, so the runner never
    starts its own download.
    """
    if user_chose_version(args, environment):
        return [], {}
    versions = installed_versions(files_dir)
    if version:
        choice = next((item for item in versions if item.version == version), None)
        if choice is None:
            raise MissingVersionError(version)
    elif len(versions) > 1:
        choice = versions[0]
    elif versions:
        # The only version: the runner finds it alone.
        return [], _profile_options(
            versions[0],
            versions[0],
            environment,
            config_home,
            marker_home or config_home,
        )
    else:
        return [], {}
    profile = _profile_options(
        choice, versions[0], environment, config_home, marker_home or config_home
    )
    if _argument_reaches(files_dir, choice):
        return [VERSION_ARG, choice.version], profile
    # The runner then reads the display mode from the version that ran last.
    return [], {PATH_ENV: choice.path, **profile}

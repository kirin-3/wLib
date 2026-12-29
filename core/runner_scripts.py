# SPDX-License-Identifier: GPL-3.0-or-later
"""Scripts of the RPG Maker Linux runner that load when an MV or MZ game starts.

A stored choice is `""` (follow the default, or never set for the default
itself), `"none"` (no scripts) or the ids with commas, in the order of
`SCRIPT_FILES`. wLib runs the copies in the user's runner and ships none.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from contextlib import suppress
from typing import cast

from core.host_platform import get_data_subdir
from core.messages import msg

SETTING = "rpgmaker_runner_scripts"
NO_SCRIPTS = "none"

# Each id and its file in the runner's `packagefiles/jspatches/js-scripts/`.
# `core/runner_scripts_loader.js` has the same list, in this order.
SCRIPT_FILES: dict[str, str] = {
    "cheat_menu": "CheatMenu_EmerladCoder.js",
    "cheat_buttons": "cheatbuttons.js",
    "message_skip": "UTA_MessageSkipMZ.js",
    "text_hooker": "Clipboard_llule.js",
    "save_slots": "500slotsCustomizeMaxSaveFile.js",
}
# 500 save slots makes the save list of an MZ game null after the first save.
MV_ONLY = frozenset({"save_slots"})
SCRIPT_ENGINES = ("mv", "mz")

SCRIPTS_ENV = "WLIB_RUNNER_SCRIPTS"
PACKAGE_ARG = "--custompackagejsonpath"
# The user's own package file wins: the runner refuses the two together.
_PACKAGE_ARGS = frozenset({PACKAGE_ARG, "--useoriginalgamepackagejson"})
_PACKAGE_ENV = "PACKAGEJSONPATH"
_LOADER = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "runner_scripts_loader.js"
)


def normalize_scripts(value: object) -> str:
    """The stored form of a choice. Unknown ids and duplicates are dropped."""
    if not isinstance(value, str):
        return ""
    names = {part.strip().lower() for part in value.split(",")}
    known = [script for script in SCRIPT_FILES if script in names]
    if known:
        return ",".join(known)
    return NO_SCRIPTS if names == {NO_SCRIPTS} else ""


def script_ids(value: object) -> list[str]:
    """The ids of a stored choice; empty for "none" and for a blank value."""
    stored = normalize_scripts(value)
    return [] if stored in ("", NO_SCRIPTS) else stored.split(",")


def engine_scripts(engine: str) -> list[str]:
    """The scripts that work in an engine of `runner_engine()`."""
    if engine not in SCRIPT_ENGINES:
        return []
    return [
        script for script in SCRIPT_FILES if engine == "mv" or script not in MV_ONLY
    ]


def scripts_for(game_choice: object, default: object, engine: str) -> list[str]:
    """What a game loads: its own choice, else the default, for its engine."""
    chosen = script_ids(normalize_scripts(game_choice) or default)
    return [script for script in engine_scripts(engine) if script in chosen]


def script_file(files_dir: str, script: str) -> str:
    """The file of a script in the runner's files (`runner_files_dir()`)."""
    return os.path.join(
        files_dir, "packagefiles", "jspatches", "js-scripts", SCRIPT_FILES[script]
    )


def installed_scripts(files_dir: str) -> list[str]:
    """The scripts that the installed runner has."""
    return [
        script
        for script in SCRIPT_FILES
        if os.path.isfile(script_file(files_dir, script))
    ]


def own_package_file(args: Iterable[str], environment: Mapping[str, str]) -> bool:
    """Whether the user chose a package file for the runner."""
    return bool(environment.get(_PACKAGE_ENV)) or any(
        arg.split("=", 1)[0] in _PACKAGE_ARGS for arg in args
    )


def loader_folder() -> str:
    return get_data_subdir("runner-scripts")


def _write_if_changed(path: str, text: str) -> None:
    try:
        with open(path, encoding="utf-8") as current:
            if current.read() == text:
                return
    except (OSError, UnicodeDecodeError):
        pass
    handle, temporary = tempfile.mkstemp(
        prefix=".", suffix=".tmp", dir=os.path.dirname(path)
    )
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            _ = stream.write(text)
        os.replace(temporary, path)
    except BaseException:
        with suppress(OSError):
            os.remove(temporary)
        raise


def write_loader(files_dir: str) -> str:
    """Write the loader and its package file; returns the package file.

    Both are the same for every game, so two starts cannot mix them up. The
    package file is a copy of the runner's own with another `inject_js_end`.
    Raises OSError or ValueError.
    """
    source = os.path.join(files_dir, "packagefiles", "package.json")
    with open(source, encoding="utf-8") as stream:
        raw = cast(object, json.load(stream))
    if not isinstance(raw, dict):
        raise ValueError(msg("internal.runner_scripts.runners_package_json_not_object"))
    folder = loader_folder()
    os.makedirs(folder, exist_ok=True)
    loader = os.path.join(folder, "loader.js")
    with open(_LOADER, encoding="utf-8") as stream:
        _write_if_changed(loader, stream.read())
    package = cast(dict[str, object], raw)
    _ = package.pop("inject_js_end", None)
    # Last on purpose: the runner puts a comma after "main".
    package["inject_js_end"] = "@loader@"
    text = json.dumps(package, indent=2)
    # The runner replaces the word "packagefiles" in the file with its own
    # path, so a folder with that name must not hold the plain word.
    path = json.dumps(loader).replace("packagefiles", "\\u0070ackagefiles")
    target = os.path.join(folder, "package.json")
    _write_if_changed(target, text.replace('"@loader@"', path) + "\n")
    return target


def launch_options(
    files_dir: str,
    scripts: Sequence[str],
    args: Iterable[str],
    environment: Mapping[str, str],
) -> tuple[list[str], dict[str, str], str]:
    """(runner arguments, variables, note for the log) that load `scripts`.

    A problem with the scripts never stops the game: it starts without them.
    """
    if not scripts:
        return [], {}, ""
    if own_package_file(args, environment):
        return (
            [],
            {},
            "Runner scripts skipped: the game uses its own package file",
        )  # i18n-ignore: for the log
    have = installed_scripts(files_dir)
    usable = [script for script in scripts if script in have]
    missing = [script for script in scripts if script not in have]
    note = (
        f"Runner scripts missing in the runner: {', '.join(missing)}"  # i18n-ignore: for the log
        if missing
        else ""  # i18n-ignore: for the log
    )
    if not usable:
        return [], {}, note
    try:
        package = write_loader(files_dir)
    except (OSError, ValueError) as exc:
        return [], {}, f"Runner scripts skipped: {exc}"  # i18n-ignore: for the log
    return [PACKAGE_ARG, package], {SCRIPTS_ENV: ",".join(usable)}, note

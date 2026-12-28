# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-game saves folder: detection, override validation, backup, merge import.

Everything here takes explicit paths so it can be tested against a temp dir.
`core.api` resolves a game's folder from the stored row and calls in.
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import tempfile
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, TypedDict, cast

from core import web_storage
from core.database import get_setting
from core.host_platform import (
    WINDOWS_FOLDER_DOCUMENTS,
    WINDOWS_FOLDER_SAVED_GAMES,
    get_default_wine_prefix,
    is_windows,
    windows_known_folder,
)
from core.launcher import launch_env_overrides, proton_compat_data_path
from core.messages import msg, msg_count, msg_join
from core.save_backup_folder import (
    MSG_UNAVAILABLE,
    game_backup_dir as game_backup_dir,
    is_available,
    is_chosen_root,
)

INFOLDER_SAVE_DIRS = (
    os.path.join("game", "saves"),
    os.path.join("www", "save"),
    "save",
    "saves",
    "Save",  # i18n-ignore: name of a folder
    "Saves",  # i18n-ignore: name of a folder
    "SaveData",
    "savedata",
)
# Loose save files next to the executable. RPG Maker XP (.rxdata), VX
# (.rvdata), VX Ace (.rvdata2) and 2000/2003 (.lsd) write SaveNN files there.
# Matched case-insensitively: Windows games often write upper-case names.
LOOSE_SAVE_PATTERNS = (
    "*.sav",
    "*.rpgsave",
    "*.rmmzsave",
    "*.save",
    "*.rvdata2",
    "*.rvdata",
    "*.rxdata",
    "*.lsd",
)


def loose_save_files(folder: str) -> list[str]:
    """Regular (non-symlink) files directly in folder matching a save pattern."""
    import fnmatch

    found: list[str] = []
    try:
        entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
    except OSError:
        return found
    for entry in entries:
        name = entry.name.lower()
        if not any(
            fnmatch.fnmatchcase(name, pattern) for pattern in LOOSE_SAVE_PATTERNS
        ):
            continue
        try:
            if entry.is_file(follow_symlinks=False):
                found.append(entry.path)
        except OSError:
            continue
    return found


def infolder_save_dirs(root: str) -> list[str]:
    """The INFOLDER_SAVE_DIRS that exist under root, by the names on the drive.

    exFAT, FAT32 and Windows open `save` under every spelling, so asking for
    each one would find the same folder several times. Linux gives each
    spelling an inode of its own there, so only the listing tells.
    """
    try:
        names = os.listdir(root)
    except OSError:
        return []
    found: list[str] = []
    for rel in INFOLDER_SAVE_DIRS:
        if not os.path.isdir(os.path.join(root, rel)):
            continue
        if os.sep not in rel and rel not in names:
            rel = next((n for n in names if n.casefold() == rel.casefold()), rel)
        if rel not in found:
            found.append(rel)
    return found


def infolder_save_relpaths(root: str) -> list[str]:
    """Relative in-folder save paths under root (dirs + loose save files)."""
    found = infolder_save_dirs(root)
    for path in loose_save_files(root):
        found.append(os.path.relpath(path, root))
    return found


BACKUP_NAME_PATTERN = re.compile(
    r"^(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})(?:-(\d+))?$", re.ASCII
)
BACKUP_TIMESTAMP_FORMAT = "%Y-%m-%d_%H-%M-%S"

# A copy that is not complete. The token is unique to each writer: the app and the
# Steam runner can both make a backup of one game in the same second. wLib 2.0 and
# older wrote names without a token.
_PARTIAL_NAME = re.compile(
    r"\.\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}(?:-\d+)?(?:\.[0-9a-f]{16})?\.partial",
    re.ASCII,
)
# A complete backup that core/save_backup_move.py set aside before it deletes it.
SET_ASIDE_SUFFIX = ".moved"
_PARTIAL_MAX_AGE = 24 * 60 * 60
# exFAT and some network drives round file times to 2 seconds.
_TIME_TOLERANCE = 2.0

# Hidden notes next to a backup: where a restore goes (`core/api_mixins/saves.py`)
# and why the backup was made. Both name the backup folder they belong to: by its
# identity on the drive, and by a fingerprint of its files. The identity changes
# when a drive is connected again or a sync tool writes the folder; the
# fingerprint does not. A new backup removes the notes left under its name.
SOURCE_NOTE_SUFFIX = ".source.json"
INFO_NOTE_SUFFIX = ".info.json"


class GameSavesError(Exception):
    """A save operation failed; the message is safe to show the user."""


class NothingToBackUpError(GameSavesError):
    """The folder is missing or holds no regular files."""


class SaveOperationBusyError(GameSavesError):
    """Another save operation is already running for this game."""


class GameRunsAgainError(GameSavesError):
    """The game was started again before its automatic backup could begin."""


class SaveBackupsMovingError(GameSavesError):
    """Save backups are being moved to another folder."""


class SaveLocation(TypedDict):
    path: str
    type: str
    description: str
    eligible: bool


# Why a backup was made. The UI names these kinds; it shows nothing for others.
BackupKind = Literal[
    "manual",
    "restore",
    "import",
    "version_switch",
    "uninstall",
    "save_edit",
    "session",
]
# Made after a play session, without a click: these have their own limit.
AUTOMATIC_KIND = "session"


@dataclass(frozen=True)
class BackupReason:
    """Why a backup was made, and the game version at that time ("" = unknown)."""

    kind: BackupKind
    version: str = ""
    # Only for a version switch: the version that was started.
    next_version: str = ""


@dataclass
class BackupInfo:
    name: str
    path: str
    files: int
    bytes: int
    skipped_links: int
    pruned: list[str] = field(default_factory=list)


@dataclass
class ImportInfo:
    files: int
    bytes: int
    skipped_links: int
    backup: BackupInfo | None


def _same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(
        os.path.realpath(b)
    )


def is_within(path: str, parent: str) -> bool:
    """True when `path` is `parent` or lies under it (symlinks resolved)."""
    child = os.path.normcase(os.path.realpath(path))
    base = os.path.normcase(os.path.realpath(parent))
    try:
        return os.path.commonpath([child, base]) == base
    except ValueError:
        return False


def paths_overlap(a: str, b: str) -> bool:
    return is_within(a, b) or is_within(b, a)


# ── Detection ────────────────────────────────────────────────────────────


def _renpy_children(base: str, title_clean: str, game_name: str) -> list[str]:
    """Folders under a Ren'Py save root whose names match the game."""
    try:
        entries = os.listdir(base)
    except OSError:
        return []
    title_key = (
        title_clean.lower().replace(" ", "").replace("'", "") if title_clean else ""
    )
    # The executable's name must match a whole word of the folder name, not a
    # part of a word: "game" for game.exe must not select "MyGame-123". A
    # generic name (game, start, …) can't identify a Ren'Py game at all.
    game_key = "".join(_name_tokens(game_name))
    if game_key in _GENERIC_EXE_STEMS:
        game_key = ""
    matched: list[str] = []
    for entry in entries:
        entry_lower = entry.lower()
        # Ren'Py names the folder "<save_directory>-<number>".
        base_tokens = _name_tokens(re.sub(r"-\d+$", "", entry))
        base_key = "".join(base_tokens)
        if (
            title_key and title_key in entry_lower.replace("-", "").replace("_", "")
        ) or (
            game_key
            and (
                _joins_whole_words(game_key, base_tokens)
                or (len(game_key) >= 8 and game_key in base_key)
            )
        ):
            candidate = os.path.join(base, entry)
            if os.path.isdir(candidate):
                matched.append(candidate)
    return matched


def _is_own_folder(
    folder: str, title: str, game_name: str, *, renpy: bool = False
) -> bool:
    """True when a matched folder is this game's, not one with a longer name.

    A match only needs the title somewhere in the name, so "College Kings" also
    finds CollegeKings2-123. Such a folder is listed, but never used by itself.
    After the title or the executable's name only save words and a version may
    follow; one number alone ("My Game 2") names a sequel.
    """
    name = os.path.basename(folder)
    if renpy:
        # Ren'Py names the folder "<save_directory>-<number>".
        name = re.sub(r"-\d+$", "", name)
    tokens = _name_tokens(name)
    game_key = "".join(_name_tokens(game_name))
    if game_key in _GENERIC_EXE_STEMS:
        game_key = ""
    for key in filter(None, ("".join(_name_tokens(title)), game_key)):
        for start in range(len(tokens)):
            joined = ""
            for end, token in enumerate(tokens[start:], start + 1):
                joined += token
                if joined == key and _is_save_or_version(tokens[end:]):
                    return True
    # A title in another script has no words above.
    plain = title.casefold().replace(" ", "")
    return bool(plain) and name.casefold().replace(" ", "") == plain


def _is_own_profile_folder(entry: str, title: str, game_name: str) -> bool:
    """`_is_own_folder()` for a folder that `_name_matches_game()` found.

    That one also takes a generic executable's name ("Game-Saves") and the
    title's longer words alone ("Long Road Home" for "The Long Road Home").
    """
    if _is_own_folder(entry, title, game_name):
        return True
    tokens = _name_tokens(entry)
    game_key = "".join(_name_tokens(game_name))
    if game_key in _GENERIC_EXE_STEMS and tokens[0] == game_key:
        return all(token in _SAVE_WORDS for token in tokens[1:])
    title_tokens = _name_tokens(title)
    needed = {t for t in title_tokens if len(t) >= 4 or t.isdigit()}
    # Without its number, the folder is the one of the game before a sequel.
    if not needed or not needed <= set(tokens):
        return False
    last = max(i for i, token in enumerate(tokens) if token in title_tokens)
    return _is_save_or_version(tokens[last + 1 :])


def _is_save_or_version(words: list[str]) -> bool:
    versions = [word for word in words if word not in _SAVE_WORDS]
    if not all(re.fullmatch(r"v?\d+", word) for word in versions):
        return False
    return len(versions) != 1 or versions[0].startswith("v")


def _joins_whole_words(key: str, tokens: list[str]) -> bool:
    """True when whole words in a row spell `key` ("mygame" in my, game, 0, 5)."""
    for start in range(len(tokens)):
        joined = ""
        for token in tokens[start:]:
            joined += token
            if joined == key:
                return True
            if len(joined) >= len(key):
                break
    return False


def _name_tokens(value: str) -> list[str]:
    """Lower-case words of a folder or game name, splitting camelCase too."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value)
    return [token for token in re.split(r"[^0-9a-z]+", spaced.casefold()) if token]


def _name_matches_game(entry: str, title_clean: str, game_name: str) -> bool:
    """Folder-name match for AppData, Documents and ~/.config style roots.

    These roots hold many unrelated folders, so a match needs the whole title,
    the executable's name, or every longer title word as a whole word: one
    shared word must not turn ~/.config/libreoffice, autostart or "Mansion Of
    Souls" (for "The Mansion") into saves.
    """
    entry_tokens = _name_tokens(entry)
    entry_key = "".join(entry_tokens)
    if not entry_key:
        return False
    title_tokens = _name_tokens(title_clean)
    title_key = "".join(title_tokens)
    game_key = "".join(_name_tokens(game_name))
    # The executable's name as a whole word ("Story-Saves" for Story.exe);
    # never as part of a word ("autostart" for start.exe).
    if game_key in _GENERIC_EXE_STEMS:
        # Other apps share a generic name as a word (GameMaker for Game.exe,
        # PrismLauncher for Launcher.exe), so it needs the name alone or
        # with save words only ("run-data" for run.exe).
        if entry_tokens[0] == game_key and all(
            t in _SAVE_WORDS for t in entry_tokens[1:]
        ):
            return True
        game_key = ""
    elif game_key and (entry_key == game_key or game_key in entry_tokens):
        return True
    for key in (title_key, game_key):
        if key and len(key) >= 8 and key in entry_key:
            return True
    if title_key and entry_key == title_key:
        return True
    words = [word for word in title_tokens if len(word) >= 4]
    if not words or not all(word in entry_tokens for word in words):
        return False
    if len(words) > 1:
        return True
    # One title word can't tell "The Mansion" from "Mansion Of Souls". A
    # developer name may come before it ("CaribdisEternum"), but only save
    # words or a version may come after it ("Mansion-Saves", "Mansion v2").
    last = len(entry_tokens) - 1 - entry_tokens[::-1].index(words[0])
    return all(
        token in _SAVE_WORDS or re.fullmatch(r"v?\d+", token) is not None
        for token in entry_tokens[last + 1 :]
    )


# Executable stems shared by many unrelated games (RPG Maker's Game.exe and
# similar). They can't identify a game folder inside a shared container.
_GENERIC_EXE_STEMS = frozenset({"game", "start", "launcher", "main", "run"})

# Words a save folder adds after a generic executable name.
_SAVE_WORDS = frozenset(
    {"save", "saves", "savedata", "savegame", "savegames", "data", "userdata"}
)


def _nested_game_folders(base: str, title: str, game_name: str) -> list[str]:
    """Game folders under a container folder (LocalLow/Dev/Game, Documents/My Games/Game).

    The match is stricter than for a top-level folder: a container can hold
    many games, so one shared title word or the executable's generic stem
    must not select every sibling.
    """

    def key(value: str) -> str:
        return (
            value.lower()
            .replace(" ", "")
            .replace("'", "")
            .replace("-", "")
            .replace("_", "")
        )

    try:
        entries = os.listdir(base)
    except OSError:
        return []
    title_key = key(title)
    game_key = key(game_name)
    if game_key in _GENERIC_EXE_STEMS:
        game_key = ""
    matched: list[str] = []
    for entry in entries:
        entry_key = key(entry)
        if (title_key and title_key in entry_key) or (
            game_key and entry_key == game_key
        ):
            candidate = os.path.join(base, entry)
            if os.path.isdir(candidate):
                matched.append(candidate)
    return matched


# AppData\LocalLow and Documents usually hold a container (developer or
# "My Games") one level above the game's own save folder.
_NESTED_SAVE_ROOTS = frozenset(
    {"AppData LocalLow", "Documents", "My Documents"}
)  # i18n-ignore: names of folders in Windows


def detect_save_locations(
    exe_path: str,
    title: str = "",
    custom_prefix: str = "",
    proton_version: str = "",
    *,
    windows: bool | None = None,
    game_id: int | None = None,
    sandbox_enabled: bool = False,
    web_player: bool = False,
    _profile_home: str | None = None,
) -> list[SaveLocation]:
    """Searches common save locations for a game.

    The executable's own folder is reported with `eligible: False`: it only
    qualifies as a lead (loose save files), never as an automatic target. So is
    a folder whose name says more than the game's (`_is_own_folder()`,
    `_is_own_profile_folder()`).
    """
    if windows is None:
        windows = is_windows()

    results: list[SaveLocation] = []
    profile_home = _profile_home or os.path.expanduser("~")
    if web_player and game_id is not None and _profile_home is None:
        # The built-in player keeps browser storage here whether or not the
        # game is sandboxed, so the sandbox setting does not matter.
        from core.game_sandbox import web_player_folder

        storage = web_player_folder(game_id)
        if os.path.isdir(storage):
            results.append(
                {
                    "path": storage,
                    "type": msg("tools.message.web_player"),
                    "description": msg(
                        "tools.message.built_in_web_player_storage_browser"
                    ),
                    "eligible": True,
                }
            )
    if sandbox_enabled and game_id is not None:
        from core.game_sandbox import sandbox_folder

        root = sandbox_folder(game_id)
        profiles = [os.path.join(root, "home")]
        if windows:
            profiles = glob.glob(os.path.join(root, "user", "*"))
            profiles += glob.glob(os.path.join(root, "drive", "c", "users", "*"))
        for profile in profiles:
            if os.path.isdir(profile):
                results.extend(
                    detect_save_locations(
                        exe_path,
                        title,
                        custom_prefix,
                        proton_version,
                        windows=windows,
                        _profile_home=profile,
                    )
                )
    game_dir = os.path.dirname(exe_path) if exe_path else ""
    game_name = os.path.splitext(os.path.basename(exe_path))[0] if exe_path else ""
    title_clean = title.strip() if title else game_name

    def add(path: str, kind: str, description: str, *, own: bool = True) -> None:
        eligible = own and not (game_dir and _same_path(path, game_dir))
        results.append(
            {
                "path": path,
                "type": kind,
                "description": description,
                "eligible": eligible,
            }
        )

    # ── 1. Check game directory for common save folders/files ──
    saves_in_game = False
    if game_dir and os.path.isdir(game_dir):
        infolder = infolder_save_dirs(game_dir)
        saves_in_game = _is_rpg_maker_web_save(game_dir, infolder)
        for name in infolder:
            is_www = name == os.path.join("www", "save")
            add(
                os.path.join(game_dir, name),
                msg("tools.message.rpgmaker_mv_mz")
                if is_www
                else msg("tools.message.game_folder"),
                msg("tools.message.rpgmaker_mv_mz_web_save_folder")
                if is_www
                else msg("tools.message.found_folder_next_to_executable", name=name),
            )

        # Loose save files (.dat excluded: too many games ship data as .dat)
        found = loose_save_files(game_dir)
        if found:
            add(
                game_dir,
                msg("tools.message.game_folder"),
                msg_count("tools.message.save_files_in_game_folder", len(found)),
            )

    # ── 2. Check Ren'Py native save path (~/.renpy/) ──
    if windows:
        roaming_app_data = (
            os.path.join(profile_home, "AppData", "Roaming")
            if _profile_home
            else str(os.environ.get("APPDATA") or "").strip()
        )
        renpy_base = os.path.join(roaming_app_data, "RenPy") if roaming_app_data else ""
    else:
        renpy_base = os.path.join(profile_home, ".renpy")
    if os.path.isdir(renpy_base):
        for candidate in _renpy_children(renpy_base, title_clean, game_name):
            add(
                candidate,
                "Ren'Py",
                msg("tools.message.renpy_native_save_folder", path=candidate),
                own=_is_own_folder(candidate, title_clean, game_name, renpy=True),
            )

    if windows:
        user_home = profile_home
        native_roots = [
            (
                os.path.join(user_home, "AppData", "Roaming")
                if _profile_home
                else str(os.environ.get("APPDATA") or ""),
                "AppData Roaming",  # i18n-ignore: names of folders in Windows
            ),
            (
                os.path.join(user_home, "AppData", "Local")
                if _profile_home
                else str(os.environ.get("LOCALAPPDATA") or ""),
                "AppData Local",  # i18n-ignore: names of folders in Windows
            ),
            (
                os.path.join(user_home, "AppData", "LocalLow"),
                "AppData LocalLow",  # i18n-ignore: names of folders in Windows
            ),
            (
                os.path.join(user_home, "Documents"),
                "Documents",  # i18n-ignore: names of folders in Windows
            ),
            (
                os.path.join(user_home, "Saved Games"),
                "Saved Games",  # i18n-ignore: names of folders in Windows
            ),
        ]
        if not _profile_home:
            # OneDrive (and the user) can move Documents and Saved Games out
            # of the profile folder; games save to wherever they now are.
            for folder_id, label in (
                (
                    WINDOWS_FOLDER_DOCUMENTS,
                    "Documents",  # i18n-ignore: names of folders in Windows
                ),
                (
                    WINDOWS_FOLDER_SAVED_GAMES,
                    "Saved Games",  # i18n-ignore: names of folders in Windows
                ),
            ):
                moved = windows_known_folder(folder_id)
                if moved and not any(
                    _same_path(moved, root) for root, _label in native_roots
                ):
                    native_roots.append((moved, label))
        for root, label in native_roots:
            if not root or not os.path.isdir(root):
                continue
            try:
                for entry in os.listdir(root):
                    candidate = os.path.join(root, entry)
                    if not os.path.isdir(candidate):
                        continue
                    if label in _NESTED_SAVE_ROOTS:
                        # LocalLow/Dev/Game and Documents/My Games/Game hold
                        # the game folder one level down; prefer that folder.
                        children = _nested_game_folders(
                            candidate, title.strip(), game_name
                        )
                        if children:
                            for child in children:
                                add(
                                    child,
                                    f"Windows ({label})",
                                    f"{label}/{entry}/{os.path.basename(child)}",
                                    own=_is_own_folder(child, title, game_name),
                                )
                            continue
                        if entry.casefold() == "my games":
                            # Never treat the shared container as one game's saves.
                            continue
                    if _name_matches_game(entry, title_clean, game_name):
                        add(
                            candidate,
                            f"Windows ({label})",
                            f"{label}/{entry}",
                            own=_is_own_profile_folder(entry, title_clean, game_name),
                        )
            except PermissionError:
                continue
        return _choose_save_locations(results, saves_in_game)

    for base in (
        os.path.join(profile_home, ".config"),
        os.path.join(profile_home, ".local", "share"),
    ):
        if not os.path.isdir(base):
            continue
        try:
            for entry in os.listdir(base):
                if _name_matches_game(entry, title_clean, game_name):
                    candidate = os.path.join(base, entry)
                    if os.path.isdir(candidate):
                        add(
                            candidate,
                            msg("tools.message.linux_profile"),
                            msg(
                                "tools.message.linux_save_config_folder", path=candidate
                            ),
                            own=_is_own_profile_folder(entry, title_clean, game_name),
                        )
        except OSError:
            continue

    # ── 3. Check Wine prefix AppData folders ──
    if not windows:
        from core.game_sandbox import sandboxed_prefix_override

        custom_prefix = sandboxed_prefix_override(
            custom_prefix, sandbox_enabled, game_id
        )
    wine_prefix = (
        custom_prefix if custom_prefix else str(get_setting("wine_prefix_path") or "")
    )
    if not wine_prefix:
        wine_prefix = get_default_wine_prefix()

    proton_path = (
        proton_version if proton_version else str(get_setting("proton_path") or "")
    )
    is_proton = bool(proton_path and "proton" in os.path.basename(proton_path).lower())

    # Mirror the launcher's prefix resolution (core/launcher.py) so saves are
    # searched where the game actually ran.
    wine_prefix = os.path.expanduser(wine_prefix.strip())
    if is_proton:
        actual_prefix = os.path.join(proton_compat_data_path(wine_prefix), "pfx")
    elif os.path.isdir(os.path.join(wine_prefix, "pfx")):
        actual_prefix = os.path.join(wine_prefix, "pfx")
    else:
        actual_prefix = wine_prefix

    users_dir = os.path.join(actual_prefix, "drive_c", "users")
    if os.path.isdir(users_dir):
        appdata_variants = [
            (
                "AppData/Roaming",
                "AppData Roaming",  # i18n-ignore: names of folders in Windows
            ),
            (
                "AppData/Local",
                "AppData Local",  # i18n-ignore: names of folders in Windows
            ),
            (
                "AppData/LocalLow",
                "AppData LocalLow",  # i18n-ignore: names of folders in Windows
            ),
            (
                "My Documents",  # i18n-ignore: names of folders in Windows
                "My Documents",  # i18n-ignore: names of folders in Windows
            ),
            ("Documents", "Documents"),  # i18n-ignore: names of folders in Windows
            ("Saved Games", "Saved Games"),  # i18n-ignore: names of folders in Windows
        ]
        try:
            user_folders = os.listdir(users_dir)
        except OSError:
            user_folders = []
        for user_folder in user_folders:
            user_path = os.path.join(users_dir, user_folder)
            if not os.path.isdir(user_path) or user_folder in ("Public",):
                continue

            for sub_path, label in appdata_variants:
                appdata_dir = os.path.join(user_path, *sub_path.split("/"))
                if not os.path.isdir(appdata_dir):
                    continue

                # Fuzzy-match folders against the game title or exe name
                try:
                    for entry in os.listdir(appdata_dir):
                        candidate = os.path.join(appdata_dir, entry)
                        if not os.path.isdir(candidate):
                            continue
                        if label == "AppData Roaming" and entry.casefold() == "renpy":
                            # Ren'Py under Wine keeps its saves one level down,
                            # in %APPDATA%\RenPy\<game>-<hash>, like ~/.renpy.
                            for child in _renpy_children(
                                candidate, title_clean, game_name
                            ):
                                add(
                                    child,
                                    "Ren'Py",
                                    msg(
                                        "tools.message.renpy_save_folder_in_wine_prefix",
                                        path=child,
                                    ),
                                    own=_is_own_folder(
                                        child, title_clean, game_name, renpy=True
                                    ),
                                )
                            continue
                        if label in _NESTED_SAVE_ROOTS:
                            # LocalLow/Dev/Game and Documents/My Games/Game:
                            # prefer the game folder over its container.
                            children = _nested_game_folders(
                                candidate, title.strip(), game_name
                            )
                            if children:
                                for child in children:
                                    add(
                                        child,
                                        msg("tools.message.wine_prefix", name=label),
                                        f"{label}/{entry}/{os.path.basename(child)}",
                                        own=_is_own_folder(child, title, game_name),
                                    )
                                continue
                            if entry.casefold() == "my games":
                                continue
                        if _name_matches_game(entry, title_clean, game_name):
                            add(
                                candidate,
                                msg("tools.message.wine_prefix", name=label),
                                f"{label}/{entry}",
                                own=_is_own_profile_folder(
                                    entry, title_clean, game_name
                                ),
                            )
                except PermissionError:
                    continue

    return _choose_save_locations(results, saves_in_game)


def _is_rpg_maker_web_save(game_dir: str, infolder: Collection[str]) -> bool:
    """True when `infolder` has the saves folder of an RPG Maker MV or MZ game."""
    if os.path.join("www", "save") in infolder:
        return True
    return any(name.casefold() == "save" for name in infolder) and any(
        os.path.isfile(os.path.join(game_dir, "js", core))
        for core in ("rmmz_core.js", "rpg_core.js")
    )


def _is_nwjs_profile(folder: str) -> bool:
    """True for the browser profile that NW.js makes for a game."""
    return os.path.isfile(os.path.join(folder, "Default", "Preferences")) or (
        os.path.isfile(os.path.join(folder, "User Data", "Default", "Preferences"))
    )


def _choose_save_locations(
    results: Sequence[SaveLocation], saves_in_game: bool
) -> list[SaveLocation]:
    """The unique locations, without a second one that is no choice.

    RPG Maker MV and MZ save in the game folder (`saves_in_game`) and also leave
    a browser profile named after the game: that one stays listed only.
    """
    unique = _dedupe(results)
    if saves_in_game:
        for result in unique:
            if _is_nwjs_profile(result["path"]):
                result["eligible"] = False
    return unique


def _dedupe(results: Sequence[SaveLocation]) -> list[SaveLocation]:
    # By real path: Proton links "My Documents" to "Documents", so the same
    # folder is found twice and would block the automatic choice.
    seen: set[str] = set()
    unique: list[SaveLocation] = []
    for result in results:
        try:
            key = os.path.normcase(os.path.realpath(result["path"]))
        except (OSError, ValueError):
            key = result["path"]
        if key not in seen:
            seen.add(key)
            unique.append(result)
    return unique


def resolve_effective_folder(override: str, detected: Sequence[SaveLocation]) -> str:
    """The override, else the single eligible detected folder, else ''."""
    override = (override or "").strip()
    if override:
        return override
    eligible = [entry["path"] for entry in detected if entry["eligible"]]
    return eligible[0] if len(eligible) == 1 else ""


def is_version_switch(launched_version: object, last_session_version: object) -> bool:
    """True when both versions are non-empty and differ after normalization."""
    from core.versions import normalize_version, same_version

    if not normalize_version(launched_version) or not normalize_version(
        last_session_version
    ):
        return False
    return not same_version(launched_version, last_session_version)


def resolve_game_saves_folder(
    game: Mapping[str, object], game_id: int
) -> tuple[str, list[SaveLocation]]:
    """(effective folder, detected locations) for a stored game row.

    Checks `save_path_override` first and runs detection only when there is
    no override, matching the Saves section rules.
    """
    override = str(game.get("save_path_override") or "").strip()
    if override:
        return override, []
    from core.database import html_builtin_player_enabled, normalize_launch_mode
    from core.web_launch import resolve_web_player

    native = normalize_launch_mode(game.get("launch_mode")) == "native"
    # Like the launcher, a WINEPREFIX= in the launch arguments wins.
    launch_prefix = launch_env_overrides(
        game.get("command_line_args"), game.get("launch_mode")
    ).get("WINEPREFIX", "")
    uses_player = (
        resolve_web_player(
            game.get("exe_path"),
            game.get("launch_mode"),
            game.get("html_player"),
            html_builtin_player_enabled(),
        )
        == "builtin"
    )
    locations = detect_save_locations(
        str(game.get("exe_path") or ""),
        str(game.get("title") or ""),
        "" if native else launch_prefix or str(game.get("custom_prefix") or ""),
        "" if native else str(game.get("proton_version") or ""),
        windows=is_windows(),
        game_id=game_id,
        sandbox_enabled=bool(game.get("sandbox_enabled")),
        web_player=uses_player,
    )
    return resolve_effective_folder("", locations), locations


# ── Override validation ──────────────────────────────────────────────────


def validate_save_override(path: str, backups_root: str | Sequence[str]) -> str:
    """Normalized absolute override for `path`; '' clears it.

    `backups_root` is every folder that holds save backups.

    The folder may not exist yet (a game may create it on first launch).
    """
    raw = (path or "").strip()
    if not raw:
        return ""
    expanded = os.path.expanduser(raw)
    if "\0" in expanded:
        # realpath() (inside is_within) raises ValueError for an embedded NUL;
        # report it as a bad path instead of letting it escape the API.
        raise GameSavesError(msg("tools.message.saves_folder_path_not_valid"))
    if not os.path.isabs(expanded):
        raise GameSavesError(msg("tools.message.saves_folder_must_absolute_path"))
    normalized = os.path.normpath(expanded)
    roots = [backups_root] if isinstance(backups_root, str) else backups_root
    if any(is_within(normalized, root) for root in roots):
        raise GameSavesError(msg("tools.message.saves_folder_cannot_inside_wlibs_save"))
    if os.path.exists(normalized) and not os.path.isdir(normalized):
        raise GameSavesError(msg("tools.message.saves_folder_path_file_not_folder"))
    return normalized


# ── Backups ──────────────────────────────────────────────────────────────


def _backup_sort_key(name: str) -> tuple[str, int]:
    match = BACKUP_NAME_PATTERN.match(name)
    if match is None:
        return ("", 0)
    return (match.group(1), int(match.group(2) or 0))


def list_backups(backup_dir: str) -> list[str]:
    """Backup folder names, newest first. Foreign and dot-folders are ignored."""
    try:
        entries = os.listdir(backup_dir)
    except OSError:
        return []
    names = [
        entry
        for entry in entries
        if BACKUP_NAME_PATTERN.match(entry)
        and os.path.isdir(os.path.join(backup_dir, entry))
        and not os.path.islink(os.path.join(backup_dir, entry))
    ]
    return sorted(names, key=_backup_sort_key, reverse=True)


def new_backup_name(backup_dir: str, now: datetime | None = None) -> str:
    """A fresh name for this second, always above the highest suffix in use.

    Retention can delete the base folder while a suffixed one stays, so picking
    the first free slot could return a name that sorts older than an existing
    backup (and a name a user already saw could later mean a different backup).
    """
    return _free_backup_name(
        backup_dir, (now or datetime.now()).strftime(BACKUP_TIMESTAMP_FORMAT)
    )


def new_backup_name_for(backup_dir: str, name: str) -> str:
    """`name` when it is free in `backup_dir`, else a fresh one for its second."""
    if not os.path.lexists(os.path.join(backup_dir, name)):
        return name
    return _free_backup_name(backup_dir, _backup_sort_key(name)[0])


def _free_backup_name(backup_dir: str, stamp: str) -> str:
    highest = -1
    try:
        entries = os.listdir(backup_dir)
    except OSError:
        entries = []
    for entry in entries:
        match = BACKUP_NAME_PATTERN.match(entry)
        if match is not None and match.group(1) == stamp:
            highest = max(highest, int(match.group(2) or 0))
    return stamp if highest < 0 else f"{stamp}-{highest + 1}"


def backup_identity(path: str) -> list[int]:
    info = os.stat(path, follow_symlinks=False)
    return [info.st_dev, info.st_ino, info.st_ctime_ns]


def backup_note_path(backup_dir: str, name: str, suffix: str) -> str:
    return os.path.join(backup_dir, f".{name}{suffix}")


def backup_fingerprint(path: str) -> str:
    """A hash of the relative names and sizes of a backup's files.

    It is the same after a copy, a sync or a new mount. Times are left out:
    some drives round them.
    """
    tree = scan_tree(path)
    lines = sorted(
        f"{rel.replace(os.sep, '/')}\0{os.path.getsize(os.path.join(path, rel))}"
        for rel in tree.files
    )
    text = "\n".join(lines).encode("utf-8", "surrogateescape")
    return hashlib.sha256(text).hexdigest()


def write_backup_note(
    backup_dir: str, name: str, suffix: str, values: Mapping[str, object]
) -> None:
    """Write a hidden note for backup `name`. Raises OSError."""
    backup = os.path.join(backup_dir, name)
    note = {
        **values,
        "id": backup_identity(backup),
        "files": backup_fingerprint(backup),
    }
    fd, temp = tempfile.mkstemp(prefix=".wlib-note-", dir=backup_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(note, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, backup_note_path(backup_dir, name, suffix))
    finally:
        if os.path.lexists(temp):
            os.remove(temp)
    drop_stale_backup_notes(backup_dir)


def read_backup_note(
    backup_dir: str, name: str, suffix: str, *, folder: str = ""
) -> dict[str, object]:
    """The note of backup `name`, or {} when it has none of its own.

    `folder` is where the backup is when it does not have its name now. Then
    only the fingerprint counts: files can be missing, which the identity does
    not tell on Windows.
    """
    try:
        with open(
            backup_note_path(backup_dir, name, suffix), encoding="utf-8"
        ) as handle:
            note = cast(object, json.load(handle))
        if not isinstance(note, dict):
            return {}
        data = cast(dict[str, object], note)
        backup = folder or os.path.join(backup_dir, name)
        if not folder and data.get("id") == backup_identity(backup):
            return data
        # Notes from wLib before this change have no fingerprint.
        files = data.get("files")
        return data if files and files == backup_fingerprint(backup) else {}
    except (OSError, ValueError):
        return {}


def remove_backup_notes(backup_dir: str, name: str) -> None:
    """Delete the notes of backup `name`. Raises OSError."""
    for suffix in (SOURCE_NOTE_SUFFIX, INFO_NOTE_SUFFIX):
        try:
            os.remove(backup_note_path(backup_dir, name, suffix))
        except FileNotFoundError:
            pass


def drop_stale_backup_notes(backup_dir: str) -> None:
    """Notes of pruned backups are of no use; drop them."""
    try:
        entries = os.listdir(backup_dir)
    except OSError:
        return
    for entry in entries:
        for suffix in (SOURCE_NOTE_SUFFIX, INFO_NOTE_SUFFIX):
            if not (entry.startswith(".") and entry.endswith(suffix)):
                continue
            name = entry[1 : -len(suffix)]
            owners = (name, f".{name}{SET_ASIDE_SUFFIX}")
            if not any(os.path.isdir(os.path.join(backup_dir, x)) for x in owners):
                try:
                    os.remove(os.path.join(backup_dir, entry))
                except OSError:
                    pass


def read_backup_reason(backup_dir: str, name: str) -> dict[str, str]:
    """`kind`, `version` and `next_version` of a backup, each only when known.

    A backup made before wLib recorded reasons has none.
    """
    note = read_backup_note(backup_dir, name, INFO_NOTE_SUFFIX)
    return {
        key: value
        for key in ("kind", "version", "next_version")
        if isinstance(value := note.get(key), str) and value
    }


def excess_backups(
    backup_dir: str,
    keep: int | None,
    *,
    automatic: bool,
    protect: Collection[str] = (),
) -> list[str]:
    """Backups of one kind beyond its newest `keep`, never one in `protect`.

    A backup is automatic only when its note says so. Without a readable note
    it counts with the user's own backups, so a lost note never deletes a
    backup too soon.
    """
    if keep is None:
        return []
    kind = [
        name
        for name in list_backups(backup_dir)
        if (read_backup_reason(backup_dir, name).get("kind") == AUTOMATIC_KIND)
        == automatic
    ]
    return [name for name in kind[keep:] if name not in protect]


def prune_backups(
    backup_dir: str,
    keep: int | None,
    protect: Collection[str] = (),
    *,
    automatic: bool = False,
) -> list[str]:
    """Delete what `excess_backups()` selects; returns the deleted names."""
    deleted: list[str] = []
    for name in excess_backups(backup_dir, keep, automatic=automatic, protect=protect):
        try:
            shutil.rmtree(os.path.join(backup_dir, name))
        except OSError:
            continue
        deleted.append(name)
    return deleted


def resolve_backup(backups_root: str, game_id: int, backup_name: str) -> str:
    """Path of a named backup, rejecting anything outside the game's backups."""
    name = str(backup_name or "")
    if not BACKUP_NAME_PATTERN.match(name):
        raise GameSavesError(msg("tools.message.unknown_backup"))
    backup_dir = game_backup_dir(backups_root, game_id)
    path = os.path.join(backup_dir, name)
    if (
        os.path.islink(path)
        or not os.path.isdir(path)
        or not is_within(path, backup_dir)
    ):
        raise GameSavesError(msg("tools.message.backup_no_longer_exists"))
    return path


@dataclass
class FileTree:
    """What a folder holds, as relative paths."""

    dirs: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    skipped_links: int = 0
    bytes: int = 0


def _raise_scan_error(exc: OSError) -> None:
    raise exc


def scan_tree(root: str) -> FileTree:
    """Relative dirs and regular files under root; symlinks are skipped.

    Raises OSError when a folder cannot be read. os.walk() would skip it
    silently, and a backup or copy that misses saves must not count as done.
    """
    tree = FileTree()
    for current, dirnames, filenames in os.walk(
        root, onerror=_raise_scan_error, followlinks=False
    ):
        kept: list[str] = []
        for name in dirnames:
            if os.path.islink(os.path.join(current, name)):
                tree.skipped_links += 1
            else:
                kept.append(name)
        dirnames[:] = kept
        rel_dir = os.path.relpath(current, root)
        for name in kept:
            tree.dirs.append(name if rel_dir == "." else os.path.join(rel_dir, name))
        for name in filenames:
            full = os.path.join(current, name)
            if os.path.islink(full) or not os.path.isfile(full):
                tree.skipped_links += 1
                continue
            tree.files.append(name if rel_dir == "." else os.path.join(rel_dir, name))
            try:
                tree.bytes += os.path.getsize(full)
            except OSError:
                pass
    return tree


def _file_list(folder: str, names: Sequence[str]) -> FileTree:
    """A tree of the regular files `names` directly in `folder`."""
    tree = FileTree()
    for name in names:
        if not name or os.path.basename(name) != name or name in (".", ".."):
            continue
        full = os.path.join(folder, name)
        st = os.lstat(full) if os.path.lexists(full) else None
        if st is None:
            continue
        if not stat.S_ISREG(st.st_mode):
            tree.skipped_links += 1
            continue
        tree.files.append(name)
        tree.bytes += st.st_size
    return tree


def make_dirs_below(base: str, relative: str) -> None:
    """Create `relative` inside `base`, which must exist.

    os.makedirs() would also make `base` again after its drive went away, and
    the copy would go on in the empty mount point.
    """
    path = base
    for part in relative.split(os.sep):
        path = os.path.join(path, part)
        try:
            os.mkdir(path)
        except FileExistsError:
            if not os.path.isdir(path):
                raise


def _copy_tree(
    source: str,
    destination: str,
    tree: FileTree,
    *,
    touch: bool = False,
    make_root: bool = True,
) -> None:
    """Copy the scanned tree, never writing through a link in `destination`.

    `touch` stamps each copied file with the current time instead of the
    source's. Ren'Py keeps every save in two folders and loads whichever
    copy is newer, so a restored save that kept its old time would lose to
    the newer copy it was meant to replace.
    """
    if make_root:
        os.makedirs(destination, exist_ok=True)
    root_real = os.path.realpath(destination)
    for rel in tree.dirs:
        target = os.path.join(destination, rel)
        if not is_within(os.path.realpath(target), root_real):
            raise OSError(
                msg("tools.message.symbolic_link_points_outside_saves_folder", path=rel)
            )
        make_dirs_below(destination, rel)
    for rel in tree.files:
        target = os.path.join(destination, rel)
        parent = os.path.dirname(target)
        if not is_within(os.path.realpath(parent), root_real):
            raise OSError(
                msg("tools.message.under_symbolic_link_points_outside_saves", path=rel)
            )
        if os.path.dirname(rel):
            make_dirs_below(destination, os.path.dirname(rel))
        # copy2() would follow a symlink already at `target` and overwrite the
        # file it points at. Copy to a fresh file and rename over the entry so
        # only the saves folder is touched.
        descriptor, temporary = tempfile.mkstemp(prefix=".wlib-save-", dir=parent)
        os.close(descriptor)
        try:
            _ = shutil.copy2(os.path.join(source, rel), temporary)
            if touch:
                os.utime(temporary, None)
            os.replace(temporary, target)
        finally:
            try:
                os.remove(temporary)
            except FileNotFoundError:
                pass


def copy_folder_contents(source: str, destination: str) -> int:
    """Copy regular files from `source` into `destination`, overwriting.

    Symlinks are skipped. Raises OSError on failure; returns the file count.
    """
    tree = scan_tree(source)
    _copy_tree(source, destination, tree)
    return len(tree.files)


def has_content(folder: str) -> bool:
    try:
        return os.path.isdir(folder) and any(True for _ in os.scandir(folder))
    except OSError:
        return False


def new_partial_token() -> str:
    return secrets.token_hex(8)


def partial_name(name: str, token: str) -> str:
    """The hidden folder that one writer uses until backup `name` is complete."""
    return f".{name}.{token}.partial"


def is_partial_name(entry: str) -> bool:
    return _PARTIAL_NAME.fullmatch(entry) is not None


def publish_backup(
    folder: str,
    backup_dir: str,
    name: str,
    *,
    rename: Callable[[str, str], None] = os.rename,
    on_new_name: Callable[[str], None] | None = None,
) -> str:
    """Rename the complete `folder` to backup `name`; returns the name it got.

    When another writer took the name meanwhile, the next free suffix is used,
    after `on_new_name(name)`. A rename never replaces a folder with files, and
    the check before it also leaves an empty one alone (POSIX would replace it).
    """
    while True:
        final = os.path.join(backup_dir, name)
        if not os.path.lexists(final):
            try:
                rename(folder, final)
                return name
            except OSError:
                if not os.path.lexists(final):
                    raise
        name = new_backup_name_for(backup_dir, name)
        if on_new_name is not None:
            on_new_name(name)


def remove_old_partials(backup_dir: str) -> None:
    """Delete copies that a stopped process left more than a day ago.

    A newer one can belong to a copy that another process still makes.
    """
    try:
        entries = os.listdir(backup_dir)
    except OSError:
        return
    for entry in entries:
        if not is_partial_name(entry):
            continue
        path = os.path.join(backup_dir, entry)
        try:
            age = time.time() - os.lstat(path).st_mtime
        except OSError:
            continue
        if age > _PARTIAL_MAX_AGE:
            shutil.rmtree(path, ignore_errors=True)


def _file_stamps(folder: str) -> dict[str, tuple[int, float]]:
    """Size and time of each regular file by relative path. Raises OSError."""
    stamps: dict[str, tuple[int, float]] = {}
    for rel in scan_tree(folder).files:
        info = os.stat(os.path.join(folder, rel))
        stamps[rel] = (info.st_size, info.st_mtime)
    return stamps


def _saved_stamps(
    stamps: Mapping[str, tuple[int, float]],
) -> dict[str, tuple[int, float]]:
    return {
        rel: stamp
        for rel, stamp in stamps.items()
        if web_storage.is_saved_file(rel, stamps.keys())
    }


def _is_web_player_storage(folder: str) -> bool:
    from core.game_sandbox import web_player_folder

    return _same_path(os.path.dirname(folder), os.path.dirname(web_player_folder(1)))


def saves_match_backup(saves_dir: str, backup: str) -> bool:
    """True when the backup holds the same files as the saves folder.

    Compares path, size and time. In the built-in player's storage only what the
    game stored counts, because Chromium writes there at every start. A folder
    that cannot be read does not match.
    """
    try:
        saves = _file_stamps(saves_dir)
        copies = _file_stamps(backup)
        if _is_web_player_storage(saves_dir):
            if web_storage.database_writes(
                saves_dir, saves
            ) != web_storage.database_writes(backup, copies):
                return False
            saves = _saved_stamps(saves)
            copies = _saved_stamps(copies)
    except (OSError, ValueError):
        return False
    return saves.keys() == copies.keys() and all(
        size == copies[rel][0] and abs(changed - copies[rel][1]) <= _TIME_TOLERANCE
        for rel, (size, changed) in saves.items()
    )


def _make_game_folder(backups_root: str, backup_dir: str) -> None:
    if is_chosen_root(backups_root):
        make_dirs_below(backups_root, os.path.basename(backup_dir))
    else:
        os.makedirs(backup_dir, exist_ok=True)


def backup_saves(
    saves_dir: str,
    backups_root: str,
    game_id: int,
    keep: int | None,
    *,
    protect: Collection[str] = (),
    now: datetime | None = None,
    files: Sequence[str] | None = None,
    on_created: Callable[[str], None] | None = None,
    reason: BackupReason | None = None,
    title: str = "",
) -> BackupInfo:
    """Copy `saves_dir` into a new timestamped backup folder, then prune.

    With `files` (names directly in `saves_dir`), only those regular files
    are copied: loose saves next to a game's executable, without the game.

    `on_created(name)` runs before the prune (for example to note where the
    backup came from). When it raises OSError, the new backup is removed,
    nothing is pruned, and the backup fails.

    `reason` is recorded for the list of backups, and it decides which limit
    counts: `keep` applies to automatic backups or to all others. A reason
    that cannot be written does not fail the backup.

    `title` names the game's folder when a chosen root has none yet. A chosen
    root that is missing is never created: the backup fails.

    The copy lands in a `.partial` sibling that only this call uses and is
    renamed into place, so an interrupted or failed backup never looks like a
    real one, and two processes can back up one game at the same time.
    """
    if not os.path.isdir(saves_dir):
        raise NothingToBackUpError(msg("tools.message.saves_folder_does_not_exist"))
    if not is_available(backups_root):
        raise GameSavesError(MSG_UNAVAILABLE)
    if is_within(backups_root, saves_dir):
        raise GameSavesError(
            msg("tools.message.saves_folder_contains_wlibs_save_backups")
        )
    if is_within(saves_dir, backups_root):
        raise GameSavesError(
            msg("tools.message.saves_folder_inside_wlibs_save_backups")
        )

    try:
        tree = scan_tree(saves_dir) if files is None else _file_list(saves_dir, files)
    except OSError as exc:
        raise GameSavesError(
            msg("tools.message.backup_failed_part_of_saves_folder", reason=exc)
        ) from exc
    if not tree.files:
        raise NothingToBackUpError(
            msg("tools.message.saves_folder_empty_so_there_nothing")
        )

    backup_dir = game_backup_dir(backups_root, game_id, title)
    partial = ""
    try:
        _make_game_folder(backups_root, backup_dir)
        remove_old_partials(backup_dir)
        name = new_backup_name(backup_dir, now)
        partial = os.path.join(backup_dir, partial_name(name, new_partial_token()))
        try:
            os.mkdir(partial)
        except FileNotFoundError:
            # A move of the backups can remove the empty game folder just now.
            _make_game_folder(backups_root, backup_dir)
            os.mkdir(partial)
        _copy_tree(saves_dir, partial, tree, make_root=False)
        name = publish_backup(partial, backup_dir, name)
        final = os.path.join(backup_dir, name)
        # Only now the name is ours: these are left from an older backup.
        with suppress(OSError):
            remove_backup_notes(backup_dir, name)
    except (OSError, shutil.Error) as exc:
        if partial:
            shutil.rmtree(partial, ignore_errors=True)
        if not is_available(backups_root):
            raise GameSavesError(MSG_UNAVAILABLE) from exc
        raise GameSavesError(msg("tools.message.backup_failed", reason=exc)) from exc

    if on_created is not None:
        try:
            on_created(name)
        except OSError as exc:
            shutil.rmtree(final, ignore_errors=True)
            raise GameSavesError(
                msg("tools.message.backup_failed_could_not_record_folder", reason=exc)
            ) from exc

    if reason is not None:
        try:
            write_backup_note(
                backup_dir,
                name,
                INFO_NOTE_SUFFIX,
                {
                    "kind": reason.kind,
                    "version": reason.version,
                    "next_version": reason.next_version,
                },
            )
        except OSError as exc:
            print(f"Could not record why save backup {name} was made: {exc}")

    pruned = prune_backups(
        backup_dir,
        keep,
        protect={name, *protect},
        automatic=reason is not None and reason.kind == AUTOMATIC_KIND,
    )
    if pruned:
        drop_stale_backup_notes(backup_dir)
    return BackupInfo(
        name=name,
        path=final,
        files=len(tree.files),
        bytes=tree.bytes,
        skipped_links=tree.skipped_links,
        pruned=pruned,
    )


# ── Merge import ─────────────────────────────────────────────────────────


def import_saves(
    source: str,
    saves_dir: str,
    backups_root: str,
    game_id: int,
    keep: int | None,
    *,
    now: datetime | None = None,
    backup_files: Sequence[str] | None = None,
    on_backup: Callable[[str], None] | None = None,
    backup_reason: BackupReason | None = None,
    title: str = "",
) -> ImportInfo:
    """Merge `source` into `saves_dir`: same-named files are overwritten.

    A non-empty target is backed up first and the import stops if that
    fails. The merge itself is not atomic; the backup is the way back.
    `on_backup` goes to backup_saves() as `on_created`, so it runs before
    the first write to `saves_dir`.
    """
    if not os.path.isdir(source):
        raise GameSavesError(msg("tools.message.folder_to_import_does_not_exist"))
    if "\0" in saves_dir:
        # realpath() raises ValueError for an embedded NUL; keep it a clean error.
        raise GameSavesError(msg("tools.message.saves_folder_path_not_valid"))
    if paths_overlap(source, saves_dir):
        raise GameSavesError(msg("tools.message.folder_to_import_cannot_saves_folder"))
    if os.path.lexists(saves_dir) and not os.path.isdir(saves_dir):
        raise GameSavesError(msg("tools.message.saves_folder_path_file_not_folder"))

    try:
        tree = scan_tree(source)
    except OSError as exc:
        raise GameSavesError(
            msg("tools.message.part_of_folder_to_import", reason=exc)
        ) from exc
    if not tree.files:
        raise GameSavesError(msg("tools.message.folder_to_import_has_no_files"))
    if is_within(saves_dir, backups_root):
        raise GameSavesError(msg("tools.message.saves_folder_cannot_inside_wlibs_save"))
    saves_real = os.path.realpath(saves_dir)
    for rel in tree.dirs:
        target = os.path.join(saves_dir, rel)
        if os.path.islink(target) and not is_within(
            os.path.realpath(target), saves_real
        ):
            raise GameSavesError(
                msg("tools.message.cannot_import_symbolic_link_outside_saves", path=rel)
            )
        if os.path.lexists(target) and not os.path.isdir(target):
            raise GameSavesError(
                msg("tools.message.cannot_import_folder_in_import_but", path=rel)
            )
    for rel in tree.files:
        if os.path.isdir(os.path.join(saves_dir, rel)):
            raise GameSavesError(
                msg("tools.message.cannot_import_file_in_import_but", path=rel)
            )

    backup: BackupInfo | None = None
    if has_content(saves_dir):
        protect: set[str] = set()
        game_dir = game_backup_dir(backups_root, game_id)
        if is_within(source, game_dir):
            # Restoring a backup: pruning must not delete the source.
            rel_source = os.path.relpath(
                os.path.realpath(source), os.path.realpath(game_dir)
            )
            protect.add(rel_source.split(os.sep)[0])
        try:
            backup = backup_saves(
                saves_dir,
                backups_root,
                game_id,
                keep,
                protect=protect,
                now=now,
                files=backup_files,
                on_created=on_backup,
                reason=backup_reason,
                title=title,
            )
        except NothingToBackUpError:
            backup = None
        except GameSavesError as exc:
            raise GameSavesError(
                msg("tools.message.import_stopped_to_protect_current_saves", reason=exc)
            ) from exc

    try:
        _copy_tree(source, saves_dir, tree, touch=True)
    except (OSError, shutil.Error) as exc:
        failed = msg("tools.message.import_failed_part_way", reason=exc)
        if backup:
            backed_up = msg(
                "tools.message.your_previous_saves_backed_up_as", name=backup.name
            )
            failed = msg_join((failed, backed_up))
        raise GameSavesError(failed) from exc

    return ImportInfo(
        files=len(tree.files),
        bytes=tree.bytes,
        skipped_links=tree.skipped_links,
        backup=backup,
    )

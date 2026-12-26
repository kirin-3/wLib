# SPDX-License-Identifier: GPL-3.0-or-later
"""Guess game details from an install folder and scan folders for games."""

from __future__ import annotations

import os
import re
from typing import TypedDict

from core.host_platform import is_linux
from core.launcher import is_elf


class GameGuess(TypedDict):
    title: str
    version: str
    engine: str
    exe_path: str


class ScannedGame(GameGuess):
    # The direct subfolder of the scanned folder that holds the game.
    folder: str


_PLATFORM_SUFFIX_RE = re.compile(
    r"[-_ .]+(pc|win(dows)?(64|32)?|linux|mac|market|android|x64|x86([-_]64)?|amd64"
    + r"|64bit|32bit|compressed)$",
    re.I,
)
# Upload part markers: "Game-0.9(part2)", "Game [Part 1 of 2]", "Game-0.9-part2".
# Without brackets the marker must follow a digit, so "Some_Part2" keeps its name.
_PART_SUFFIX_RE = re.compile(
    r"(?:[-_ .]*[(\[]\s*part[-_ .]?\d+(?:\s*of\s*\d+)?\s*[)\]]"
    + r"|(?<=\d)[-_.]part\d+)$",
    re.I,
)
_VERSION_SUFFIX_RE = re.compile(
    # A bare number needs a dot ("Game 2" is a sequel, "Game-0.2" a version).
    r"[-_ ]+v?((?:(?<=v)\d+|\d+[._]\d+)(?:[._]\d+)*[a-z]?"
    + r"(?:[-_ ]?(?:alpha|beta|public|final|fix(?:ed)?|patch\d*))?)$",
    re.I,
)
_SKIPPED_EXECUTABLES_RE = re.compile(
    r"^(unins\w*|unitycrashhandler\w*|notification_helper|crashpad_handler|crashreport\w*|"
    + r"dxsetup|dxwebsetup|vc_?redist\S*|ue4prereqsetup\S*|python\w*|zsync\w*|"
    # NW.js/Electron helpers and dependency installers shipped next to the game.
    + r"chrome[-_]sandbox|chrome_crashpad_handler|nacl_helper\S*|xdg-open|"
    + r"install[-_ ]?(?:deps|dependencies|prereq\w*|requirements)\S*)"
    + r"(?:\.exe|\.sh|\.bat|\.cmd)?$",
    re.I,
)
# HTML files that document the game rather than run it.
_DOCUMENT_HTML_RE = re.compile(
    # Whole words only: "Helpless.html" or "Manual Labor.html" may be the game.
    r"(?<![a-z])(walkthrough|guide|readme|read_me|changelog|change_log|credits|licen[cs]e|"
    + r"faq|cheats?|patch[-_ ]?notes|instructions)(?![a-z])",
    re.I,
)
# `<Game>-32.exe` is the 32-bit twin of `<Game>.exe` when both exist, but it
# is the only launcher some builds ship; it loses only to its `<Game>.exe`.
_SKIPPED_32BIT_EXECUTABLE_RE = re.compile(r"^(.*)-32\.exe$", re.I)
# Updater and patcher tools: demoted below regular launchers, kept for manual choice.
_UPDATER_NAME_RE = re.compile(
    r"(?<![a-z])(auto[-_ ]?)?(update[rs]?|patcher)(?![a-z])",
    re.I,
)
# `rpg_rt`: RPG Maker 2000/2003 games (other .exe files there are tools).
_GENERIC_LAUNCHER_STEMS = ("game", "start", "launcher", "main", "run", "rpg_rt")
# Archive installs keep their temporary and backup trees next to the game.
# They are internal state, not games: `.wlib-staging-*` during extraction,
# `.wlib-trash-*` while a replaced version is deleted in the background,
# `<destination>.wlib-old-*` when the previous version is kept and
# `<destination>.wlib-new-*` when a failed in-place update keeps the new tree.
# Game moves and uninstalls add `.wlib-move-*` (an unfinished copy) and
# `.wlib-uninstall-*` (a folder set aside until the library change is saved).
# Shared with core/game_files.py, which makes these folders.
MOVE_PREFIX = ".wlib-move-"
# A folder that an uninstall set aside until the library change is saved.
UNINSTALL_PREFIX = ".wlib-uninstall-"
_INTERNAL_DIR_PREFIXES = (
    ".wlib-staging-",
    ".wlib-trash-",
    # Game mods (core/game_mods.py): mod files and replaced game files.
    ".wlib-mods",
    # Updates of a portable wLib that sits in a games folder (core/app_update.py).
    ".wlib-app-",
    MOVE_PREFIX,
    UNINSTALL_PREFIX,
)
_INTERNAL_DIR_MARKERS = (".wlib-old-", ".wlib-new-")
_LAUNCHER_EXTENSIONS = (
    ".exe",
    ".bat",
    ".cmd",
    ".sh",
    ".x86",
    ".x86_64",
    ".html",
    ".htm",
    ".jar",
    ".swf",
)
# The launch file types a scan looks for; a desktop drop uses the same list.
LAUNCHER_EXTENSIONS = _LAUNCHER_EXTENSIONS


def guess_title_and_version(folder_name: str) -> tuple[str, str]:
    """'SummertimeSaga-0.20.16-pc' -> ('Summertime Saga', '0.20.16')."""
    name = folder_name.strip()
    version = ""
    for _ in range(4):
        stripped = _PLATFORM_SUFFIX_RE.sub("", name)
        stripped = _PART_SUFFIX_RE.sub("", stripped)
        match = _VERSION_SUFFIX_RE.search(stripped)
        if match and match.start() > 0:
            version = version or match.group(1).replace("_", ".")
            stripped = stripped[: match.start()]
        if stripped == name:
            break
        name = stripped
    name = name.replace("_", " ").strip(" -.")
    if " " not in name:
        name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)
    return name or folder_name, version


def _names(game_dir: str) -> set[str]:
    try:
        return {entry.lower() for entry in os.listdir(game_dir)}
    except OSError:
        return set()


def _is_internal_dir(name: str) -> bool:
    """True for install, move and uninstall work trees, which are not games."""
    lowered = name.lower()
    return lowered.startswith(_INTERNAL_DIR_PREFIXES) or any(
        marker in lowered for marker in _INTERNAL_DIR_MARKERS
    )


def detect_engine(game_dir: str, exe_path: str = "") -> str:
    names = _names(game_dir)
    if "renpy" in names or ("game" in names and "lib" in names):
        return "Ren'Py"
    if (
        "www" in names
        or names & {"game.rgss3a", "game.rgss2a", "game.rgssad"}
        or os.path.isfile(os.path.join(game_dir, "js", "rmmz_core.js"))
        or os.path.isfile(os.path.join(game_dir, "js", "rpg_core.js"))
        # RPG Maker 2000/2003 (core/easyrpg.py).
        or {"rpg_rt.ldb", "rpg_rt.lmt"} <= names
    ):
        return "RPGM"
    if "unityplayer.dll" in names or "unityplayer.so" in names:
        return "Unity"
    if "data.wolf" in names or os.path.isfile(
        os.path.join(game_dir, "Data", "Data.wolf")
    ):
        return "Wolf RPG"
    if "engine" in names and os.path.isdir(
        os.path.join(game_dir, "Engine", "Binaries")
    ):
        return "Unreal Engine"
    # Godot exports ship their data as a .pck beside the executable.
    if any(name.endswith(".pck") for name in names):
        return "Godot"
    if exe_path.lower().endswith((".html", ".htm")):
        return "HTML"
    if exe_path.lower().endswith(".swf"):
        return "Flash"
    return ""


def inspect_game_path(exe_path: str) -> GameGuess:
    # Return an absolute path: a typed relative path would otherwise be stored
    # in the library and resolve against the app's working directory later.
    absolute = os.path.abspath(os.path.expanduser(exe_path))
    game_dir = os.path.dirname(absolute)
    title, version = guess_title_and_version(os.path.basename(game_dir))
    return {
        "title": title,
        "version": version,
        "engine": detect_engine(game_dir, absolute),
        "exe_path": absolute,
    }


def _best_launcher(game_dir: str, names: list[str], preferred_title: str = "") -> str:
    """Prefer a name matching the game title, then a generic game launcher.

    `preferred_title` wins over the folder name: archive installs rename the
    extracted tree to the version (`.../0.8`), so the folder name no longer
    carries the title there.
    """

    def squash(text: str) -> str:
        # Keep letters and digits from every script, so a non-Latin title
        # still matches its launcher instead of squashing to "".
        return "".join(ch for ch in text.lower() if ch.isalnum())

    title = squash(preferred_title) or squash(
        guess_title_and_version(os.path.basename(game_dir))[0]
    )
    stems = {name: os.path.splitext(name)[0].lower() for name in names}
    if title:
        exact = [n for n in names if squash(stems[n]) == title]
        if exact:
            return sorted(exact, key=str.lower)[0]
        containing = [n for n in names if title in squash(stems[n])]
        if containing:
            return sorted(containing, key=lambda n: (len(squash(stems[n])), n.lower()))[
                0
            ]
    return (
        next((n for n in names if stems[n] in _GENERIC_LAUNCHER_STEMS), None)
        or names[0]
    )


# Known folders that hold extra content, not the game itself.
_EXTRA_FOLDER_NAMES = frozenset(
    {
        "walkthrough",
        "extras",
        "extra",
        "bonus",
        "patch",
        "patches",
        "mods",
        "mod",
        "tools",
    }
)
# Upper bound on directories read by one top-level `find_launcher` call.
_MAX_SCANNED_DIRS = 200


def _squash(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum())


def is_updater_name(name: str, title: str = "") -> bool:
    """True when `name` looks like an updater or patcher, unless `title` uses the same word."""
    stem = os.path.splitext(os.path.basename(name))[0]
    # CamelCase splitting finds `GameUpdater`; the plain stem keeps `UpDater` whole.
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem)
    squashed_title = _squash(title)
    matches = [*_UPDATER_NAME_RE.finditer(spaced), *_UPDATER_NAME_RE.finditer(stem)]
    for match in matches:
        word = _squash(match.group(0))
        if not squashed_title or word not in squashed_title:
            return True
    return False


def _launcher_names(entries: list[os.DirEntry[str]]) -> list[str]:
    """Names of the files in `entries` that can launch a game."""
    return [
        entry.name
        for entry in entries
        if not entry.is_symlink()
        and entry.is_file(follow_symlinks=False)
        and (
            entry.name.lower().endswith(_LAUNCHER_EXTENSIONS)
            or (not os.path.splitext(entry.name)[1] and is_elf(entry.path))
        )
        and not _SKIPPED_EXECUTABLES_RE.match(entry.name)
        and not (
            entry.name.lower().endswith((".html", ".htm"))
            and _DOCUMENT_HTML_RE.search(entry.name)
        )
    ]


def list_launcher_files(folder: str) -> list[str]:
    """Launch-file names directly in `folder`, sorted, with find_launcher's filter."""
    try:
        entries = sorted(os.scandir(folder), key=lambda entry: entry.name.lower())
    except OSError:
        return []
    return _launcher_names(entries)


def _pick_subfolder_launcher(found: list[tuple[str, str]], title: str) -> str | None:
    """Choose one launcher from (folder name, launcher) pairs, or None if unclear."""
    if len(found) == 1:
        return found[0][1]
    squashed_title = _squash(title)
    if squashed_title:
        matches = [
            pair for pair in found if _squash(pair[0]).startswith(squashed_title)
        ]
        if len(matches) == 1:
            return matches[0][1]
    kept = [pair for pair in found if pair[0].lower() not in _EXTRA_FOLDER_NAMES]
    if len(kept) < len(found):
        if len(kept) == 1:
            return kept[0][1]
        if squashed_title:
            matches = [
                pair for pair in kept if _squash(pair[0]).startswith(squashed_title)
            ]
            if len(matches) == 1:
                return matches[0][1]
    return None


def find_launcher(game_dir: str, depth: int = 2, preferred_title: str = "") -> str:
    """Best launch file in game_dir, looking in its subfolders when it holds none.

    `preferred_title` is passed to the name heuristic; callers that rename the
    folder (archive installs) keep the guessed-title preference that way.
    """
    budget = _ScanBudget(_MAX_SCANNED_DIRS)
    updater_title = (
        preferred_title
        or guess_title_and_version(os.path.basename(os.path.normpath(game_dir)))[0]
    )
    return _find_launcher(game_dir, depth, preferred_title, budget, updater_title)[0]


class _ScanBudget:
    """Directories left to read, and whether one was left unread."""

    def __init__(self, remaining: int) -> None:
        self.remaining: int = remaining
        self.skipped: bool = False


def _find_launcher(
    game_dir: str,
    depth: int,
    preferred_title: str,
    budget: _ScanBudget,
    updater_title: str = "",
) -> tuple[str, bool]:
    if budget.remaining <= 0:
        budget.skipped = True
        return "", False
    budget.remaining -= 1
    try:
        entries = sorted(os.scandir(game_dir), key=lambda entry: entry.name.lower())
    except OSError:
        return "", False
    candidates = _launcher_names(entries)
    # Prefer the 64-bit build; a -32.exe without its `<Game>.exe` twin stays.
    lowered = {name.lower() for name in candidates}

    def has_64bit_twin(name: str) -> bool:
        match = _SKIPPED_32BIT_EXECUTABLE_RE.match(name)
        return bool(match) and f"{match.group(1)}.exe".lower() in lowered

    files = [name for name in candidates if not has_64bit_twin(name)]
    # Demote updaters and patchers below any regular launch file, on every OS.
    regular = [name for name in files if not is_updater_name(name, updater_title)]
    only_updaters = bool(files) and not regular
    files = regular or files
    if only_updaters and depth > 1:
        # An updater beside the game's folder (`Update.bat`, `Game/Game.exe`)
        # loses to a regular launcher in a subfolder.
        launcher, sub_is_updater = _find_in_subfolders(
            game_dir, entries, depth, preferred_title, budget, updater_title
        )
        if launcher and not sub_is_updater:
            return launcher, False
    # Native Ren'Py/NW.js scripts run without Wine on Linux; elsewhere prefer the .exe.
    native = [
        name
        for name in files
        if name.lower().endswith((".sh", ".x86", ".x86_64"))
        or is_elf(os.path.join(game_dir, name))
    ]
    if is_linux() and native:
        scripts = [name for name in native if name.lower().endswith(".sh")]
        return (
            os.path.join(
                game_dir, _best_launcher(game_dir, scripts or native, preferred_title)
            ),
            only_updaters,
        )
    preferred = (".exe", ".bat", ".cmd", ".sh", ".x86", ".x86_64")
    for ext in (*preferred, ".jar"):
        matches = [name for name in files if name.lower().endswith(ext)]
        if matches:
            return (
                os.path.join(
                    game_dir, _best_launcher(game_dir, matches, preferred_title)
                ),
                only_updaters,
            )
    for name in ("index.html", "index.htm"):
        if name in (f.lower() for f in files):
            return (
                os.path.join(game_dir, next(f for f in files if f.lower() == name)),
                only_updaters,
            )
    if files:
        # A Flash file is the last resort, after any other web page.
        files = [name for name in files if not name.lower().endswith(".swf")] + [
            name for name in files if name.lower().endswith(".swf")
        ]
        return os.path.join(game_dir, files[0]), only_updaters
    if depth > 1:
        return _find_in_subfolders(
            game_dir, entries, depth, preferred_title, budget, updater_title
        )
    return "", False


def _find_in_subfolders(
    game_dir: str,
    entries: list[os.DirEntry[str]],
    depth: int,
    preferred_title: str,
    budget: _ScanBudget,
    updater_title: str,
) -> tuple[str, bool]:
    """Launcher from `game_dir`'s subfolders, and whether it is an updater."""
    subdirs = [
        entry.path
        for entry in entries
        if not entry.is_symlink()
        and entry.is_dir(follow_symlinks=False)
        and entry.name.lower() not in ("__macosx", ".git")
        and not _is_internal_dir(entry.name)
    ]
    found: list[tuple[str, str, bool]] = []
    for sub in subdirs:
        launcher, is_updater = _find_launcher(
            sub, depth - 1, preferred_title, budget, updater_title
        )
        if launcher:
            found.append((os.path.basename(sub), launcher, is_updater))
    # An unread folder may hold another launcher, so the pick is unsure.
    if budget.skipped and len(subdirs) > 1:
        return "", False
    if found:
        regular_found = [
            (folder, path) for folder, path, is_updater in found if not is_updater
        ]
        only_updater_found = not regular_found
        pairs = regular_found or [(folder, path) for folder, path, _ in found]
        title = (
            preferred_title or guess_title_and_version(os.path.basename(game_dir))[0]
        )
        picked = _pick_subfolder_launcher(pairs, title) or ""
        return picked, bool(picked) and only_updater_found
    return "", False


def scan_games_folder(root: str) -> list[ScannedGame]:
    """One game per direct subfolder of root that holds a launch file."""
    if not (root or "").strip():
        return []
    # Absolute root → absolute exe paths, so a typed relative folder does not
    # store paths that only resolve from the app's working directory.
    root = os.path.abspath(os.path.expanduser(root))
    try:
        # Symlinked game folders count too (entry.is_dir() follows them).
        subdirs = sorted(
            (
                (entry.path, entry.is_symlink())
                for entry in os.scandir(root)
                if entry.is_dir()
                # A crashed or kept archive-install tree stays in the library;
                # it is internal state, not a game.
                and not _is_internal_dir(entry.name)
            ),
            key=lambda item: item[0].lower(),
        )
    except OSError:
        return []
    found: list[tuple[str, bool, ScannedGame]] = []
    for subdir, is_link in subdirs:
        exe_path = find_launcher(subdir)
        if not exe_path:
            continue
        title, version = guess_title_and_version(os.path.basename(subdir))
        found.append(
            (
                _real_key(exe_path),
                is_link,
                {
                    "title": title,
                    "version": version,
                    "engine": detect_engine(os.path.dirname(exe_path), exe_path),
                    "exe_path": exe_path,
                    "folder": subdir,
                },
            )
        )
    # A game folder and a symlink to it (or two symlinks) give the same
    # executable; list it once, through the folder itself when it is here.
    chosen: dict[str, tuple[bool, int]] = {}
    for index, (key, is_link, _game) in enumerate(found):
        best = chosen.get(key)
        if best is None or (best[0] and not is_link):
            chosen[key] = (is_link, index)
    keep = {index for _is_link, index in chosen.values()}
    return [game for index, (_k, _l, game) in enumerate(found) if index in keep]


def _real_key(path: str) -> str:
    """The real path of `path` (symlinks resolved), for duplicate checks."""
    try:
        return os.path.normcase(os.path.realpath(path))
    except (OSError, ValueError):
        return os.path.normcase(os.path.abspath(path))

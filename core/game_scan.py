# SPDX-License-Identifier: GPL-3.0-or-later
"""Guess game details from an install folder and scan folders for games."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import NotRequired, TypedDict, final

from core.folder_pattern import FolderPattern
from core.host_platform import is_linux
from core.launcher import is_elf
from core.versions import compare_versions


class GameGuess(TypedDict):
    title: str
    version: str
    engine: str
    exe_path: str


class ScannedGame(GameGuess):
    # The game's own folder: a direct subfolder of the scanned folder, or a
    # deeper one when a folder pattern was given.
    folder: str
    # Only from `scan_games_by_pattern()`.
    developer: NotRequired[str]
    fits_pattern: NotRequired[bool]
    # The folder name to match with the catalog, "" for the usual one.
    match_folder: NotRequired[str]
    # Another row of the same scan is a newer version of this game.
    older_version: NotRequired[bool]


# Folders inside a game that do not name it.
GENERIC_FOLDER_NAMES: frozenset[str] = frozenset(
    {"game", "bin", "x64", "x86", "windows", "linux", "www", "data"}
)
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
    return _readable_title(name) or folder_name, version


def _readable_title(name: str) -> str:
    """'Summertime_Saga' and 'SummertimeSaga' -> 'Summertime Saga'."""
    name = name.replace("_", " ").strip(" -.")
    if " " not in name:
        name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)
    return name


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
        return "Wolf RPG"  # i18n-ignore: saved name of an engine or a folder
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
    found: list[_FoundGame] = []
    for subdir, is_link in _game_subfolders(scan_root(root)):
        exe_path = find_launcher(subdir)
        if exe_path:
            title, version = guess_title_and_version(os.path.basename(subdir))
            found.append(
                (int(is_link), _scanned_game(subdir, exe_path, title, version))
            )
    return _each_game_once(found)


# How many links lead to a game's folder, and the game.
type _FoundGame = tuple[int, ScannedGame]


def scan_root(folder: str) -> str:
    """The absolute scanned folder.

    Absolute root → absolute exe paths, so a typed relative folder does not
    store paths that only resolve from the app's working directory.
    """
    return os.path.abspath(os.path.expanduser(folder))


def _game_subfolders(root: str) -> list[tuple[str, bool]]:
    """(path, is a link) of each direct subfolder that can hold a game."""
    try:
        # Symlinked game folders count too (entry.is_dir() follows them).
        return sorted(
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


def _scanned_game(
    folder: str, exe_path: str, title: str, version: str, engine: str = ""
) -> ScannedGame:
    """One row; `engine` is used when the files do not show one."""
    return {
        "title": title,
        "version": version,
        "engine": detect_engine(os.path.dirname(exe_path), exe_path) or engine,
        "exe_path": exe_path,
        "folder": folder,
    }


def _each_game_once(found: list[_FoundGame]) -> list[ScannedGame]:
    # A game folder and a symlink to it (or two symlinks) give the same
    # executable; list it once, through the folder itself when it is here.
    chosen: dict[str, tuple[int, int]] = {}
    for index, (links, game) in enumerate(found):
        key = _real_key(game["exe_path"])
        best = chosen.get(key)
        if best is None or links < best[0]:
            chosen[key] = (links, index)
    keep = {index for _links, index in chosen.values()}
    return [game for index, (_links, game) in enumerate(found) if index in keep]


def _real_key(path: str) -> str:
    """The real path of `path` (symlinks resolved), for duplicate checks."""
    try:
        return os.path.normcase(os.path.realpath(path))
    except (OSError, ValueError):
        return os.path.normcase(os.path.abspath(path))


# ── Scan with a folder pattern ──

# Folders that one scan with a pattern reads. More means a wrong choice, such
# as a whole drive.
_MAX_PATTERN_FOLDERS = 20_000
# A folder name that is only a version, such as "0.8" or "v1". A plain number
# can be a title ("2048").
_BARE_VERSION_RE = re.compile(r"(?:v\d+|\d+[._]\d+)(?:[._]\d+)*[a-z]?", re.I)
# The engines the UI offers (ui/src/utils/engines.ts), without "Others".
_ENGINE_NAMES = (
    "ADRIFT",
    "Flash",
    "Godot",
    "HTML",
    "Java",
    "QSP",
    "RAGS",
    "RPGM",
    "Ren'Py",
    "Tads",
    "Unity",
    "Unreal Engine",
    "WebGL",
    "Wolf RPG",  # i18n-ignore: saved name of an engine or a folder
)


@dataclass
class PatternScan:
    games: list[ScannedGame]
    # The folder limit stopped the scan, so games can be missing.
    limit_reached: bool = False


@dataclass(frozen=True)
class _PatternValues:
    """What the folder names gave so far, on the way down to a game."""

    values: dict[str, str] = field(default_factory=dict)
    # The full name of the folder that holds the title.
    title_folder: str = ""

    def read(self, names: list[tuple[str, str]], folder: str) -> _PatternValues | None:
        """These values and the ones of one more folder; None when they do not fit."""
        values = dict(self.values)
        title_folder = self.title_folder
        for token, value in names:
            if token in ("title", "version") and _names_no_game(value):
                return None
            if token in values:
                # A token that comes twice must name the same thing.
                if _squash(values[token]) != _squash(value):
                    return None
                continue
            values[token] = value
            if token == "title":
                title_folder = folder
        return _PatternValues(values, title_folder)

    @property
    def names_a_game(self) -> bool:
        """The values are enough for a game, and none is clearly something else."""
        title = self.values.get("title", "")
        if not _readable_title(title):
            return False
        if "version" in self.values:
            return True
        # `Eternum/0.8` read as developer and title, or an archive with a
        # folder inside (`Eternum-0.8-pc/Eternum`) read as developer and title.
        creator = self.values.get("creator", "")
        return not _BARE_VERSION_RE.fullmatch(title) and not (
            creator
            and _squash(guess_title_and_version(creator)[0])
            == _squash(guess_title_and_version(title)[0])
        )


def _names_no_game(name: str) -> bool:
    lowered = name.lower()
    return lowered in GENERIC_FOLDER_NAMES or lowered in _EXTRA_FOLDER_NAMES


def _without_upload_suffixes(name: str) -> str:
    """'0.8-pc(part1)' -> '0.8'."""
    while True:
        stripped = _PART_SUFFIX_RE.sub("", _PLATFORM_SUFFIX_RE.sub("", name))
        if stripped == name:
            return name
        name = stripped


def _plain_version(text: str) -> str:
    """'v0_8' -> '0.8'; a version in words, such as 'Final', stays."""
    if _BARE_VERSION_RE.fullmatch(text):
        text = text.replace("_", ".")
    return re.sub(r"^v\.?\s*(?=\d)", "", text, flags=re.I)


def _is_one_version(found: list[_FoundGame]) -> bool:
    """One game in a folder such as "0.8", whose name says more than a guess above it."""
    return len(found) == 1 and bool(
        _BARE_VERSION_RE.fullmatch(os.path.basename(found[0][1]["folder"]))
    )


@final
class _PatternWalk:
    """Goes down the levels of a pattern below each direct subfolder."""

    def __init__(self, pattern: FolderPattern) -> None:
        self._levels = pattern.levels
        self._folders_left: int = _MAX_PATTERN_FOLDERS
        self.limit_reached: bool = False

    def games_in(
        self,
        folder: str,
        links: int,
        level: int = 0,
        above: _PatternValues | None = None,
    ) -> list[_FoundGame]:
        """The games in `folder`, which is on `level` of the pattern."""
        if self._folders_left <= 0:
            self.limit_reached = True
            return []
        self._folders_left -= 1
        name = os.path.basename(folder)
        values = self._read(name, level, above or _PatternValues())
        if level == len(self._levels) - 1:
            if values is None or not values.names_a_game:
                return self._guess(folder, links, level)
            return self._game(folder, links, values)
        if holds_launch_file(folder):
            # A game folder. Engines ship programs in their own subfolders,
            # so the scan never looks for more games in it.
            if self._can_end_at(level, values):
                return self._game(folder, links, values)
            return self._guess(folder, links, level)
        if values is None:
            return self._guess(folder, links, level)

        fitting: list[_FoundGame] = []
        guessed: list[_FoundGame] = []
        extras: list[_FoundGame] = []
        for path, is_link in _game_subfolders(folder):
            for found in self.games_in(path, links + is_link, level + 1, values):
                if found[1].get("fits_pattern"):
                    fitting.append(found)
                elif os.path.basename(path).lower() in _EXTRA_FOLDER_NAMES:
                    extras.append(found)
                else:
                    guessed.append(found)
        if fitting:
            return fitting + guessed
        if self._can_end_at(level, values) and (
            game := self._game(folder, links, values)
        ):
            return game
        guessed = guessed or extras
        if level == 0 and len(guessed) < 2 and not _is_one_version(guessed):
            # Never fewer games than a scan without a pattern, and never one in
            # place of the several that were found below.
            return self._guess(folder, links, level) or guessed
        return guessed or self._guess(folder, links, level)

    def _read(
        self, name: str, level: int, above: _PatternValues
    ) -> _PatternValues | None:
        read = self._levels[level].read
        names = read(name) or read(_without_upload_suffixes(name))
        return above.read(names, name) if names is not None else None

    def _can_end_at(self, level: int, values: _PatternValues | None) -> bool:
        """The next level is only `{version}`, and this game has no such folder."""
        return (
            values is not None
            and level == len(self._levels) - 2
            and self._levels[-1].only_version
            and values.names_a_game
        )

    def _game(
        self, folder: str, links: int, values: _PatternValues | None
    ) -> list[_FoundGame]:
        assert values is not None
        text = values.values["title"]
        version = values.values.get("version", "")
        if version:
            title = _readable_title(_without_upload_suffixes(text)) or text
            version = _plain_version(_without_upload_suffixes(version))
        else:
            title, version = guess_title_and_version(text)
        # A folder named "0.8" does not name the launch file; the title does.
        exe_path = find_launcher(folder, preferred_title=title)
        if not exe_path:
            return []
        engine = next(
            (
                known
                for known in _ENGINE_NAMES
                if _squash(known) == _squash(values.values.get("engine", ""))
            ),
            "",
        )
        game = _scanned_game(folder, exe_path, title, version, engine)
        game["developer"] = values.values.get("creator", "")
        game["fits_pattern"] = True
        game["match_folder"] = values.title_folder
        game["older_version"] = False
        return [(links, game)]

    def _guess(self, folder: str, links: int, level: int) -> list[_FoundGame]:
        """The game in a folder that does not fit, read as without a pattern."""
        name = os.path.basename(folder)
        match_folder = ""
        folder_version = ""
        if level > 0 and (_BARE_VERSION_RE.fullmatch(name) or _names_no_game(name)):
            # "0.8" or "bin" is no title: the folder above names the game.
            if _BARE_VERSION_RE.fullmatch(name):
                folder_version = _plain_version(name)
            name = match_folder = os.path.basename(os.path.dirname(folder))
        title, version = guess_title_and_version(name)
        exe_path = find_launcher(folder, preferred_title=title if match_folder else "")
        if not exe_path:
            return []
        game = _scanned_game(folder, exe_path, title, folder_version or version)
        game["developer"] = ""
        game["fits_pattern"] = False
        game["match_folder"] = match_folder
        game["older_version"] = False
        return [(links, game)]


def holds_launch_file(folder: str) -> bool:
    """True when a file directly in `folder` starts a game; an updater does not."""
    title = guess_title_and_version(os.path.basename(folder))[0]
    return any(not is_updater_name(name, title) for name in list_launcher_files(folder))


def _newest_first(games: list[ScannedGame]) -> list[ScannedGame]:
    """Mark the older versions of each game and list the newest one before them.

    Only when one version is newer than all others of the same developer and
    title. An unclear order marks nothing.
    """
    groups: dict[tuple[str, str], list[int]] = {}
    for index, game in enumerate(games):
        if game.get("fits_pattern"):
            title = game["title"]
            key = (_squash(game.get("developer", "")), _squash(title) or title)
            groups.setdefault(key, []).append(index)
    ordered = list(games)
    for indexes in groups.values():
        newest = next(
            (
                index
                for index in indexes
                if all(
                    compare_versions(games[index]["version"], games[other]["version"])
                    == 1
                    for other in indexes
                    if other != index
                )
            ),
            None,
        )
        if newest is None or len(indexes) == 1:
            continue
        rows = [newest, *(index for index in indexes if index != newest)]
        for place, index in zip(indexes, rows, strict=True):
            ordered[place] = games[index]
            games[index]["older_version"] = index != newest
    return ordered


def scan_games_by_pattern(root: str, pattern: FolderPattern) -> PatternScan:
    """The games below root, read with a folder pattern.

    A folder that does not fit is read as `scan_games_folder()` reads it.
    """
    if not (root or "").strip():
        return PatternScan([])
    walk = _PatternWalk(pattern)
    found: list[_FoundGame] = []
    for subdir, is_link in _game_subfolders(scan_root(root)):
        found.extend(walk.games_in(subdir, int(is_link)))
    return PatternScan(_newest_first(_each_game_once(found)), walk.limit_reached)

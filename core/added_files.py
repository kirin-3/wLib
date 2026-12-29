# SPDX-License-Identifier: GPL-3.0-or-later
"""The list of installed files, and the files that were added to a game by hand.

An install writes `<install folder>/.wlib-files.json`: the path, size and date
of each file that came with the game. At the next update, a file that is not on
the list was added later. The list is a file in the folder, so it moves with
the folder and needs no code for moves, kept versions or parts.

The list never leaves the device: it is not in backups, exports or sync, and
its file names go into no log.
"""

from __future__ import annotations

import json
import logging
import os
import stat
import time
from collections.abc import Callable, Collection, Generator, Iterable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import NamedTuple, cast

from core.install_prefixes import prefix_relpath
from core.game_mods import (
    MODS_DIR,
    ModError,
    compiled_sibling,
    fold,
    has_mod_state,
    join_rel,
    originals_rel,
    read_state,
    shown_path,
    to_os,
    write_json_atomic,
)
from core.messages import msg, msg_join

_log = logging.getLogger(__name__)

LIST_FILE = ".wlib-files.json"
LIST_FORMAT = 1
# FAT and exFAT store dates in steps of two seconds.
DATE_TOLERANCE_NS = 2_000_000_000
# How many entries a scan reads between two calls of `check`.
_CHECK_EVERY = 500

CheckFn = Callable[[], None]


def _reason(exc: BaseException) -> str:
    """A reason for the log. Never the path: file names stay out of logs."""
    return (exc.strerror if isinstance(exc, OSError) else "") or type(exc).__name__


class FileEntry(NamedTuple):
    size: int
    mtime_ns: int
    link: bool = False


@dataclass
class Scan:
    # POSIX path below the scanned folder -> size and date.
    files: dict[str, FileEntry] = field(default_factory=dict)
    # Folders below the scanned one that hold a list of their own.
    inner_lists: list[str] = field(default_factory=list)


# ── Scan ──


def _is_link(entry: os.DirEntry[str]) -> bool:
    return entry.is_symlink() or entry.is_junction()


def scan_files(
    root: str,
    *,
    enter_installs: bool = False,
    enter: str = "",
    leave_out: Collection[str] = (),
    check: CheckFn | None = None,
) -> Scan:
    """Size and date of each file below `root`. Raises OSError when it cannot read.

    Leaves out the list, `.wlib-mods` and the paths in `leave_out` (folded POSIX
    paths below `root`). Links are not followed. A subfolder
    with a list of its own is another install of the game and is not searched,
    unless `enter_installs` is set or it is the folder `enter`.
    """
    result = Scan()
    folders = [""]
    seen = 0
    while folders:
        rel_dir = folders.pop()
        try:
            with os.scandir(to_os(root, rel_dir)) as entries:
                listing = list(entries)
        except FileNotFoundError:
            if not rel_dir:
                raise
            continue
        if rel_dir and any(fold(entry.name) == LIST_FILE for entry in listing):
            result.inner_lists.append(rel_dir)
            if not enter_installs and rel_dir != enter:
                continue
        for entry in listing:
            seen += 1
            if check is not None and seen % _CHECK_EVERY == 1:
                check()
            key = fold(entry.name)
            if key in (LIST_FILE, MODS_DIR):
                continue
            rel = f"{rel_dir}/{entry.name}" if rel_dir else entry.name
            if fold(rel) in leave_out:
                continue
            try:
                link = _is_link(entry)
                if not link and entry.is_dir(follow_symlinks=False):
                    folders.append(rel)
                    continue
                info = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            if link or stat.S_ISREG(info.st_mode):
                result.files[rel] = FileEntry(info.st_size, info.st_mtime_ns, link)
    return result


# ── The list file ──


def list_path(folder: str) -> str:
    return os.path.join(folder, LIST_FILE)


def write_list(folder: str, files: Mapping[str, FileEntry]) -> None:
    """Save the list of `folder` through a temporary file."""
    write_json_atomic(
        list_path(folder),
        {
            "format": LIST_FORMAT,
            "files": {
                path: [entry.size, entry.mtime_ns]
                for path, entry in sorted(files.items())
            },
        },
        indent=None,
    )


def read_list(folder: str) -> dict[str, FileEntry] | None:
    """The list of `folder`; None when there is none that this wLib can read."""
    try:
        with open(list_path(folder), encoding="utf-8") as handle:
            raw = cast(object, json.load(handle))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(raw, dict):
        return None
    data = cast(dict[str, object], raw)
    files = data.get("files")
    # A later format could mean something this wLib would misread.
    if data.get("format") != LIST_FORMAT or not isinstance(files, dict):
        return None
    result: dict[str, FileEntry] = {}
    for path, value in cast(dict[str, object], files).items():
        if not isinstance(value, list):
            return None
        numbers = cast(list[object], value)
        if len(numbers) != 2:
            return None
        size, mtime_ns = numbers
        if type(size) is not int or type(mtime_ns) is not int:
            return None
        result[path] = FileEntry(size, mtime_ns)
    return result


def save_installed_list(folder: str, scan: Scan) -> bool:
    """Write the list of a new install. A failure is logged, never raised."""
    # An archive made from a folder that wLib installed brings old lists.
    for rel in ["", *scan.inner_lists]:
        try:
            os.remove(list_path(to_os(folder, rel)))
        except FileNotFoundError:
            pass
        except OSError as exc:
            _log.warning("Could not remove an old file list: %s", _reason(exc))
    try:
        write_list(folder, scan.files)
    except (OSError, ValueError) as exc:
        _log.warning("Could not save the list of installed files: %s", _reason(exc))
        return False
    return True


# ── Finding the list again ──


def _real(path: str) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(path)))


def _rel_below(path: str, root: str) -> str | None:
    """POSIX path of `path` below `root` ("" when equal), or None when outside."""
    real, root_real = os.path.realpath(path), os.path.realpath(root)
    if os.path.normcase(real) == os.path.normcase(root_real):
        return ""
    prefix = root_real.rstrip(os.sep) + os.sep
    if not os.path.normcase(real).startswith(os.path.normcase(prefix)):
        return None
    return real[len(prefix) :].replace(os.sep, "/")


def find_list_folder(exe_dir: str, library_folders: Iterable[str]) -> str:
    """The nearest folder with a list, from `exe_dir` up to a library folder, or ""."""
    stops = {_real(os.path.expanduser(folder)) for folder in library_folders if folder}
    stops.add(_real(os.path.expanduser("~")))
    current = os.path.abspath(exe_dir)
    while _real(current) not in stops:
        if os.path.isfile(list_path(current)):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return ""


def _rebase(
    files: Mapping[str, FileEntry], list_folder: str, root: str
) -> dict[str, FileEntry] | None:
    """The list with paths relative to `root`, or None when it is not about `root`."""
    below = _rel_below(list_folder, root)
    if below is not None:
        return {join_rel(below, path): entry for path, entry in files.items()}
    above = _rel_below(root, list_folder)
    if above is None:
        return None
    prefix = above + "/"
    # The list of an outer folder can be about another install only.
    return {
        path[len(prefix) :]: entry
        for path, entry in files.items()
        if path.startswith(prefix)
    } or None


# ── What does not count as added or changed ──

_LOG_EXTENSIONS = (".log", ".dmp")
_LOG_NAMES = ("log.txt", "errors.txt", "traceback.txt", "output_log.txt")
_CACHE_FOLDERS = (
    "game/cache",
    "bepinex/cache",
    "bepinex/interop",
    "bepinex/unhollowed",
)
# One of these is in the data folder of each Unity game.
_UNITY_DATA_FILES = ("globalgamemanagers", "data.unity3d", "maindata")
_WLIB_PREFIX = ".wlib-"
_WLIB_BACKUP_SUFFIX = ".wlib-backup"


@dataclass(frozen=True)
class _Context:
    """What the skip rules know about a folder. All paths are folded."""

    exe_rel: str
    # Save folders and save files below the install folder.
    saves: frozenset[str]
    names: frozenset[str]
    junk: frozenset[str]


def _below_any(key: str, folders: Iterable[str]) -> bool:
    return any(key == folder or key.startswith(folder + "/") for folder in folders)


def _is_save(key: str, context: _Context) -> bool:
    return _below_any(key, context.saves)


def _is_wlib_file(key: str, _context: _Context) -> bool:
    return any(
        part.startswith(_WLIB_PREFIX) or part.endswith(_WLIB_BACKUP_SUFFIX)
        for part in key.split("/")
    )


def _is_junk(key: str, context: _Context) -> bool:
    return key in context.junk


def _is_log(key: str, context: _Context) -> bool:
    folder, _slash, name = key.rpartition("/")
    return name.endswith(_LOG_EXTENSIONS) or (
        folder == context.exe_rel and name in _LOG_NAMES
    )


def _is_cache(key: str, context: _Context) -> bool:
    return "__pycache__" in key.split("/")[:-1] or any(
        key.startswith(join_rel(base, folder) + "/")
        for base in {"", context.exe_rel}
        for folder in _CACHE_FOLDERS
    )


def _is_settings(key: str, context: _Context) -> bool:
    """A Unity game's own settings file, in the data folder beside its program."""
    folder, _slash, name = key.rpartition("/")
    return (
        name == "settings.txt"
        and folder.endswith("_data")
        and folder.rpartition("/")[0] == context.exe_rel
        and any(f"{folder}/{part}" in context.names for part in _UNITY_DATA_FILES)
    )


def _is_compiled(key: str, context: _Context) -> bool:
    return key.endswith((".rpyc", ".rpymc")) and key[:-1] in context.names


# A hidden file is deleted without a word, a file shown for nothing is only an
# extra line: keep each rule as narrow as the files it is about.
SKIP_RULES: tuple[tuple[str, Callable[[str, _Context], bool]], ...] = (
    ("save", _is_save),
    ("wlib", _is_wlib_file),
    ("junk", _is_junk),
    ("log", _is_log),
    ("cache", _is_cache),
    ("settings", _is_settings),
    ("compiled", _is_compiled),
)


def _skip_context(
    exe_dir: str,
    install_root: str,
    exe_rel: str,
    files: Iterable[str],
    saves_override: str,
) -> _Context:
    from core.archive_formats import junk_paths
    from core.game_saves import infolder_save_relpaths

    saves: set[str] = set()
    for folder, base in ((install_root, ""), (exe_dir, exe_rel)):
        saves.update(
            fold(join_rel(base, rel.replace(os.sep, "/")))
            for rel in infolder_save_relpaths(folder)
        )
    exe_key = fold(exe_rel)
    if saves_override.strip():
        override = _rel_below(os.path.expanduser(saves_override), install_root)
        # A saves folder that holds the whole game says nothing about its files.
        if override and not _below_any(exe_key, [fold(override)]):
            saves.add(fold(override))
    names = frozenset(fold(path) for path in files)
    return _Context(
        exe_key, frozenset(saves), names, frozenset(junk_paths(sorted(names)))
    )


# ── Comparison ──


@dataclass(frozen=True)
class FoundFile:
    path: str  # relative to the install folder
    size: int


@dataclass
class AddedFiles:
    """The files of an install folder that were added or changed by hand."""

    # Added files that a mod can hold, relative to the executable's folder.
    keep: list[FoundFile] = field(default_factory=list)
    # Added files that no mod can hold: links, and files above the executable.
    not_kept: list[FoundFile] = field(default_factory=list)
    changed: list[FoundFile] = field(default_factory=list)


def _own_files(exe_dir: str, exe_rel: str, files: dict[str, FileEntry]) -> None:
    """Change a scan to what the folder holds when every mod is off."""
    if not has_mod_state(exe_dir):
        return
    try:
        state = read_state(exe_dir)
    except ModError:
        # The mods are then shown as added; the install reports the damage.
        return
    names = {fold(path): path for path in files}
    for key in state.deployed:
        sibling = compiled_sibling(key)
        for mod_key in (key, sibling if sibling not in state.deployed else None):
            if mod_key is None:
                continue
            on_disk = names.get(fold(join_rel(exe_rel, mod_key)))
            if on_disk is not None:
                _ = files.pop(on_disk, None)
    for path in state.originals.values():
        try:
            info = os.lstat(to_os(exe_dir, join_rel(originals_rel(), path)))
        except OSError:
            continue
        files[join_rel(exe_rel, path)] = FileEntry(
            info.st_size, info.st_mtime_ns, stat.S_ISLNK(info.st_mode)
        )


def _prefix_places(
    prefixes: Iterable[str], install_root: str, exe_rel: str
) -> frozenset[str]:
    """Folded paths of the prefixes below the install folder.

    Never one that holds the game itself.
    """
    places = {
        fold(rel.replace(os.sep, "/"))
        for prefix in prefixes
        if (rel := prefix_relpath(prefix, install_root))
    }
    return frozenset(rel for rel in places if not _below_any(fold(exe_rel), [rel]))


def find_added_files(
    exe_dir: str,
    install_root: str,
    library_folders: Iterable[str],
    *,
    saves_override: str = "",
    prefixes: Iterable[str] = (),
    check: CheckFn | None = None,
) -> AddedFiles | None:
    """Files that were added to or changed in `install_root` after the install.

    `prefixes` are the game's Wine prefixes. The game goes on using them after
    an update, so their files are not looked at.
    None when the folder has no usable list. Raises OSError when the folder
    cannot be read; `check` runs between reads and may raise to stop.
    """
    list_folder = find_list_folder(exe_dir, library_folders)
    if not list_folder:
        return None
    raw = read_list(list_folder)
    listed = _rebase(raw, list_folder, install_root) if raw is not None else None
    exe_rel = _rel_below(exe_dir, install_root)
    if listed is None or exe_rel is None:
        return None
    files = scan_files(
        install_root,
        enter=_rel_below(list_folder, install_root) or "",
        leave_out=_prefix_places(prefixes, install_root, exe_rel),
        check=check,
    ).files
    _own_files(exe_dir, exe_rel, files)
    by_key = {fold(path): entry for path, entry in listed.items()}
    added: list[str] = []
    changed: list[str] = []
    dated: list[str] = []
    compared = 0
    for path, entry in files.items():
        known = listed.get(path) or by_key.get(fold(path))
        if known is None:
            added.append(path)
            continue
        compared += 1
        if entry.size != known.size:
            changed.append(path)
        elif (
            not entry.link and abs(entry.mtime_ns - known.mtime_ns) > DATE_TOLERANCE_NS
        ):
            dated.append(path)
    # A program that copied the folder without its dates changed all of them.
    if len(dated) * 2 <= compared:
        changed.extend(dated)
    result = AddedFiles()
    if not added and not changed:
        return result
    context = _skip_context(exe_dir, install_root, exe_rel, files, saves_override)

    def shown(path: str) -> bool:
        key = fold(path)
        return not any(rule(key, context) for _name, rule in SKIP_RULES)

    prefix = exe_rel + "/" if exe_rel else ""
    for path in sorted(added):
        if not shown(path):
            continue
        entry = files[path]
        if entry.link or not path.startswith(prefix):
            result.not_kept.append(FoundFile(path, entry.size))
        else:
            result.keep.append(FoundFile(path[len(prefix) :], entry.size))
    result.changed = [
        FoundFile(path, files[path].size) for path in sorted(changed) if shown(path)
    ]
    return result


# ── The update window ──

PATHS_SHOWN = 200
CHECK_SECONDS = 20.0


class ReplacedInstall(NamedTuple):
    """The install that an update of a game or a target replaces."""

    exe_dir: str
    install_root: str
    has_mods_tab: bool
    saves_override: str
    prefixes: tuple[str, ...] = ()


def check_added_files(install: ReplacedInstall | None) -> dict[str, object]:
    """Added files of the folder that an update replaces, for the update window.

    Reads only. `status` is `ok`, `no_list` (added files cannot be detected) or
    `unavailable` (the folder could not be read, or not in CHECK_SECONDS).
    """
    from core.database import get_library_folders

    found: AddedFiles | None = AddedFiles()
    status = "ok"
    timed_out = False
    if install is not None:
        deadline = time.monotonic() + CHECK_SECONDS

        def in_time() -> None:
            if time.monotonic() > deadline:
                raise TimeoutError

        try:
            found = find_added_files(
                install.exe_dir,
                install.install_root,
                get_library_folders()[0],
                saves_override=install.saves_override,
                prefixes=install.prefixes,
                check=in_time,
            )
            if found is None:
                status = "no_list"
        except OSError as exc:
            _log.warning("Could not check for added files: %s", _reason(exc))
            status, found = "unavailable", None
            timed_out = isinstance(exc, TimeoutError)
    can_keep = install is None or install.has_mods_tab
    result = found or AddedFiles()
    if install is not None and not can_keep:
        base = _rel_below(install.exe_dir, install.install_root) or ""
        result.not_kept.extend(
            FoundFile(join_rel(base, item.path), item.size) for item in result.keep
        )
        result.not_kept.sort(key=lambda item: item.path)
        result.keep = []

    def paths(items: Sequence[FoundFile]) -> list[str]:
        return [shown_path(item.path) for item in items[:PATHS_SHOWN]]

    return {
        "status": status,
        "timed_out": timed_out,
        "can_keep": can_keep,
        "count": len(result.keep),
        "size": sum(item.size for item in result.keep),
        "files": paths(result.keep),
        "changed_count": len(result.changed),
        "changed": paths(result.changed),
        "not_kept_count": len(result.not_kept),
        "not_kept": paths(result.not_kept),
    }


# ── An archive install ──


class InstallFiles:
    """The file work of one install (`core.archive_install.install_archive`).

    Nothing here fails the install, except `check`, which raises to cancel it.
    """

    def __init__(self, check: CheckFn, keep: bool) -> None:
        self._check: CheckFn = check
        self._keep: bool = keep
        # The executable's folder in the replaced install folder.
        self._exe_rel: str = ""
        self._scan: Scan | None = None
        self._found: AddedFiles | None = None
        # What the install reports: files kept, the name of their mod, and why
        # they could not be kept.
        self.kept: int = 0
        self.mod_name: str = ""
        self.error: str = ""

    def scan_new_version(self, staging: str) -> None:
        try:
            self._scan = scan_files(staging, enter_installs=True, check=self._check)
        except OSError as exc:
            _log.warning("Could not list the installed files: %s", _reason(exc))

    def save_list(self, destination: str) -> None:
        if self._scan is not None:
            _ = save_installed_list(destination, self._scan)

    def find_added(
        self,
        exe_dir: str,
        install_root: str,
        library_folders: Iterable[str],
        saves_override: str,
        progress: Callable[[str], None],
        *,
        prefixes: Iterable[str] = (),
    ) -> None:
        """Look for added files in the folder that the update replaces.

        `exe_dir` is empty when nothing is replaced or the target has no Mods tab.
        """
        if not exe_dir or not self._keep:
            return
        self._check()
        progress(msg("common.message.looking_for_added_files"))
        self._exe_rel = _rel_below(exe_dir, install_root) or ""
        try:
            self._found = find_added_files(
                exe_dir,
                install_root,
                library_folders,
                saves_override=saves_override,
                prefixes=prefixes,
                check=self._check,
            )
        except OSError as exc:
            self.error = msg(
                "game.message.could_not_look_for_added_files", reason=_reason(exc)
            )

    def keep_added(
        self,
        old_folder: str,
        game_id: object,
        part_id: int | None,
        *,
        from_version: str,
        to_version: str,
        progress: Callable[[str], None],
    ) -> None:
        """Copy the added files into the new version, as a mod that is off.

        `old_folder` is where the previous install is now.
        """
        if self._found is None or not self._found.keep:
            return
        from core.database import get_game, get_game_launch_target, local_now_iso
        from core.game_mods import add_carried_mod

        old_root = to_os(old_folder, self._exe_rel)
        try:
            row = (
                get_game(int(str(game_id)))
                if part_id is None
                else get_game_launch_target(part_id)
            )
            exe = str((row or {}).get("exe_path") or "").strip()
            new_root = os.path.dirname(os.path.abspath(os.path.expanduser(exe)))
            if not exe or _real(new_root) == _real(old_root):
                # The game still runs from the previous folder, with its files.
                return
            progress(msg("game.message.keeping_added_files"))
            mod = add_carried_mod(
                new_root,
                old_root,
                [found.path for found in self._found.keep],
                from_version=from_version,
                to_version=to_version,
                added_at=local_now_iso(),
            )
        except Exception as exc:
            _log.error("Could not keep the added files: %s", _reason(exc))
            self.error = msg("game.message.could_not_copy_added_files", reason=exc)
            return
        if mod is not None:
            self.kept = len(mod.files)
            self.mod_name = mod.name

    def guard_old_folder(
        self, guard: Mapping[str, object], old_folder: str
    ) -> dict[str, object]:
        """The guard for removing the previous install: no, when files are only there."""
        if not self.error or not guard.get("removable"):
            return dict(guard)
        return {
            "removable": False,
            "reason": msg_join(
                (
                    self.error,
                    msg("game.message.previous_version_kept_at", folder=old_folder),
                )
            ),
        }


# ── Files that wLib's tools write ──


def _snapshot(root: str, only: Sequence[str] | None) -> dict[str, FileEntry]:
    if only is None:
        return scan_files(root).files
    result: dict[str, FileEntry] = {}
    for path in only:
        rel = _rel_below(path, root)
        if not rel:
            continue
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            continue
        result[rel] = FileEntry(
            info.st_size, info.st_mtime_ns, stat.S_ISLNK(info.st_mode)
        )
    return result


def _mod_keys(folder: str, root: str) -> set[str]:
    """The files below `root` that the mods of the game in `folder` give now."""
    base = _rel_below(folder, root)
    if base is None or not has_mod_state(folder):
        return set()
    try:
        return {fold(join_rel(base, key)) for key in read_state(folder).deployed}
    except ModError:
        return set()


def _record_tool_files(
    root: str,
    before: Mapping[str, FileEntry],
    after: Mapping[str, FileEntry],
    mod_keys: set[str],
) -> None:
    listed = read_list(root)
    if listed is None:
        return
    spelled = {fold(path): path for path in listed}
    updated = dict(listed)
    for path, entry in after.items():
        previous = before.get(path)
        if previous == entry or fold(path) in mod_keys:
            # The list is about the game's own file, not the mod's.
            continue
        known = path if path in listed else spelled.get(fold(path))
        if previous is None:
            updated[known or path] = entry
        elif known is not None:
            # A changed file that is not on the list stays the user's file.
            updated[known] = entry
    after_keys = {fold(path) for path in after}
    for path in before:
        if fold(path) not in after_keys:
            _ = updated.pop(spelled.get(fold(path), path), None)
    if updated != listed:
        write_list(root, updated)


@contextmanager
def tool_writes(folder: str, *, only: Sequence[str] | None = None) -> Generator[None]:
    """Put the files that a wLib tool writes in `folder` on the game's list.

    Files that were added by hand before the tool ran stay added. With `only`,
    the tool writes just these files and the folder is not scanned. The list
    is also updated when the tool fails, because part of its output can stay.
    Nothing here can fail the tool.
    """
    root = ""
    before: dict[str, FileEntry] | None = None
    try:
        from core.database import get_library_folders

        root = find_list_folder(folder, get_library_folders()[0])
        listed = read_list(root) if root else None
        if listed is not None and _rebase(listed, root, folder) is not None:
            before = _snapshot(root, only)
    except Exception as exc:
        _log.warning("Could not read the game folder before a tool: %s", _reason(exc))
    try:
        yield
    finally:
        if before is not None:
            try:
                _record_tool_files(
                    root, before, _snapshot(root, only), _mod_keys(folder, root)
                )
            except Exception as exc:
                _log.warning(
                    "Could not update the list of installed files: %s", _reason(exc)
                )

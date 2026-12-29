# SPDX-License-Identifier: GPL-3.0-or-later
"""Uninstall and move installed games, and copy imported ones.

Root detection, the uninstall and move plans, the trash folder with its
device-local records, the move engine with the copies of a folder import, and
the background queue for both. The bridge methods in
`core/api_mixins/library.py` stay thin; the parts that need the Api (running
games, busy games, saves, the library entry) come in as callables.
"""

from __future__ import annotations

import json
import logging
import ntpath
import os
import shutil
import sqlite3
import stat
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Literal, cast

from core.game_scan import MOVE_PREFIX, UNINSTALL_PREFIX, holds_launch_file
from core.host_platform import is_linux, is_windows
from core.archive_install import (
    NETWORK_IO_WORKERS,
    TRASH_PREFIX,
    ArchiveInstallError,
    InstallCancelled,
    absolute_game_path,
    can_remove_old_folder,
    copy_tree_parallel,
    defer_remove_tree,
    ensure_free_space,
    is_network_filesystem,
    is_within_real,
    old_install_root,
    other_game_paths,
    real_path,
    remove_tree_collect,
    sweep_trash,
    trash_root_for,
    tree_bytes,
    unique_stamped_path,
)
from core.install_prefixes import own_wine_prefixes
from core.messages import (
    msg,
    msg_count,
    msg_join,
    msg_list,
    size_text,
)
from core.wine_process_names import WINE_BACKGROUND_NAMES

_log = logging.getLogger(__name__)

JOBS_FILE = "game-file-jobs.json"

UNINSTALL_RUNNING = msg("game.message.close_game_before_uninstalling")
MOVE_RUNNING = msg("game.message.close_game_before_moving")
MOVING_BUSY = msg("game.files.being_moved")
COPY_RUNNING = msg("game.message.close_game_before_copying")
COPYING_BUSY = msg("game.files.being_copied")
UNINSTALLING_BUSY = msg("game.message.game_uninstalled")
NOT_INSTALLED = msg("game.message.game_not_installed")
NOT_FOUND = msg("common.message.game_not_found")
TARGET_EXISTS = msg("game.message.target_folder_already_exists")
DEST_IS_ROOT = msg("game.message.destination_games_own_folder")
DEST_INSIDE_ROOT = msg("game.message.destination_inside_games_folder")
SAME_FOLDER = msg("game.message.game_already_in_folder")
DEST_MISSING = msg("common.message.destination_folder_does_not_exist")
COPY_FILES_MISSING = msg("game.message.games_files_not_found_in_folder")
COPY_SHARED_FOLDER = msg("game.message.shared_folder_not_folder_of_one_text")
COPY_IN_LIBRARY = msg("game.message.game_already_in_library_folder")
COPY_INSIDE_GAME = msg("game.message.copy_would_go_inside_another_games")
COPY_PARENT_IS_FILE = msg("game.message.file_has_name_of_folder_copy")


# ── Device-local job records ──

_jobs_lock = threading.Lock()


def _jobs_path() -> str:
    from core.host_platform import get_data_dir

    return os.path.join(get_data_dir(), JOBS_FILE)


@dataclass(frozen=True)
class RenameRecord:
    """A same-device move: the game's folder goes from `src` to `dst`."""

    game_id: int
    src: str
    dst: str
    device: int | None = None


@dataclass
class _Jobs:
    """The parsed jobs file.

    `devices` holds the st_dev of each recorded folder's parent when it was
    recorded, so a start with the drive unmounted (an empty mount point)
    keeps the record. `renames` holds same-device moves whose library update
    may not be saved yet.
    """

    lists: dict[str, list[str]] = field(
        default_factory=lambda: {"trash": [], "move": []}
    )
    devices: dict[str, int] = field(default_factory=dict)
    renames: list[RenameRecord] = field(default_factory=list)


def _read_jobs() -> _Jobs:
    result = _Jobs()
    try:
        with open(_jobs_path(), encoding="utf-8") as handle:
            raw = cast(object, json.load(handle))
    except (OSError, ValueError):
        return result
    if not isinstance(raw, dict):
        return result
    data = cast(dict[str, object], raw)
    for kind in result.lists:
        items = data.get(kind)
        if isinstance(items, list):
            result.lists[kind] = [
                str(item)
                for item in cast(list[object], items)
                if isinstance(item, str) and item
            ]
    devices = data.get("devices")
    if isinstance(devices, dict):
        for key, value in cast(dict[object, object], devices).items():
            if (
                isinstance(key, str)
                and isinstance(value, int)
                and not isinstance(value, bool)
            ):
                result.devices[key] = value
    renames = data.get("renames")
    if isinstance(renames, list):
        for item in cast(list[object], renames):
            if not isinstance(item, dict):
                continue
            record = cast(dict[str, object], item)
            game_id, src, dst = (
                record.get("game_id"),
                record.get("src"),
                record.get("dst"),
            )
            device = record.get("device")
            if (
                isinstance(game_id, int)
                and not isinstance(game_id, bool)
                and isinstance(src, str)
                and src
                and isinstance(dst, str)
                and dst
            ):
                result.renames.append(
                    RenameRecord(
                        game_id,
                        src,
                        dst,
                        device
                        if isinstance(device, int) and not isinstance(device, bool)
                        else None,
                    )
                )
    return result


def _write_jobs(data: _Jobs) -> None:
    path = _jobs_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    payload: dict[str, object] = dict(data.lists)
    # Only the paths still recorded keep their device; the keys are optional,
    # so an older wLib reads the file as before.
    recorded = {item for items in data.lists.values() for item in items}
    devices = {key: value for key, value in data.devices.items() if key in recorded}
    if devices:
        payload["devices"] = devices
    if data.renames:
        payload["renames"] = [
            {"game_id": r.game_id, "src": r.src, "dst": r.dst, "device": r.device}
            for r in data.renames
        ]
    temporary = f"{path}.{os.getpid()}.tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def _parent_device(path: str) -> int | None:
    try:
        return os.stat(os.path.dirname(path)).st_dev
    except OSError:
        return None


def _parent_online(path: str, device: int | None) -> bool:
    """True when the parent folder of `path` is there, on the recorded device.

    A drive that is not mounted can leave an empty mount-point folder; its
    device differs from the recorded one. Records without a device (an
    older file) only need the parent folder.
    """
    parent = os.path.dirname(path)
    if not os.path.isdir(parent):
        return False
    return device is None or _parent_device(path) == device


def add_job(kind: str, path: str) -> None:
    """Record a trash or move folder that wLib made outside the library folders."""
    with _jobs_lock:
        data = _read_jobs()
        items = data.lists.setdefault(kind, [])
        if path not in items:
            items.append(path)
            device = _parent_device(path)
            if device is not None:
                data.devices[path] = device
            _write_jobs(data)


def remove_job(kind: str, path: str) -> None:
    with _jobs_lock:
        data = _read_jobs()
        items = data.lists.get(kind, [])
        if path in items:
            items.remove(path)
            _write_jobs(data)


def list_jobs(kind: str) -> list[str]:
    with _jobs_lock:
        return list(_read_jobs().lists.get(kind, []))


def _job_device(path: str) -> int | None:
    with _jobs_lock:
        return _read_jobs().devices.get(path)


def add_rename(game_id: int, src: str, dst: str) -> RenameRecord:
    """Record a same-device move before its rename, for a crash before the library update."""
    record = RenameRecord(game_id, src, dst, _parent_device(dst))
    with _jobs_lock:
        data = _read_jobs()
        data.renames = [r for r in data.renames if r.dst != dst]
        data.renames.append(record)
        _write_jobs(data)
    return record


def remove_rename(record: RenameRecord) -> None:
    with _jobs_lock:
        data = _read_jobs()
        kept = [r for r in data.renames if r != record]
        if len(kept) != len(data.renames):
            data.renames = kept
            _write_jobs(data)


def list_renames() -> list[RenameRecord]:
    with _jobs_lock:
        return list(_read_jobs().renames)


# ── Context ──


@dataclass(frozen=True)
class FilesContext:
    library_folders: list[str]
    downloads_folder: str
    pattern: str


def load_context() -> FilesContext:
    from core.database import (
        DEFAULT_LIBRARY_FOLDER_PATTERN,
        get_library_folders,
        get_setting,
    )

    folders, _default = get_library_folders()
    return FilesContext(
        library_folders=[folder for folder in folders if folder],
        downloads_folder=str(get_setting("downloads_folder") or ""),
        pattern=str(
            get_setting("library_folder_pattern") or DEFAULT_LIBRARY_FOLDER_PATTERN
        ),
    )


@dataclass(frozen=True)
class GameHooks:
    """What the plans need from the Api."""

    running: Callable[[int], bool]
    busy: Callable[[int], str | None]
    saves_folder: Callable[[int], str] = lambda _game_id: ""
    version_saves: Callable[[int, str], str] | None = None


def _proc_arg_path(arg: str) -> str:
    """The Linux path in one command-line word, or "" (Wine shows Z:\\ paths)."""
    if len(arg) > 2 and arg[0] in "zZ" and arg[1] == ":" and arg[2] in "\\/":
        return "/" + arg[3:].replace("\\", "/")
    return arg if arg.startswith("/") else ""


@dataclass(frozen=True)
class FolderUser:
    pid: int
    name: str
    game: bool


_PROGRAM_EXTENSIONS = frozenset(
    {".exe", ".bat", ".cmd", ".sh", ".x86", ".x86_64", ".py", ".jar"}
)


def _proc_link(base: str, link: str) -> str:
    try:
        return os.readlink(os.path.join(base, link)).removesuffix(" (deleted)")
    except OSError:
        return ""


def folder_users(root: str, proc_dir: str = "/proc") -> list[FolderUser]:
    """Find game and other processes with an executable, cwd or argument in root.

    Linux only. It finds a game that a previous wLib window started (wLib
    forgets its running games when it closes, and the game keeps running).
    Processes of other users and processes in other PID namespaces (for
    example the host when wLib runs as a Flatpak) are not visible.
    """
    if not root or not is_linux():
        return []
    root_real = real_path(root)
    try:
        pids = [name for name in os.listdir(proc_dir) if name.isdigit()]
    except OSError:
        return []
    own = str(os.getpid())
    users: list[FolderUser] = []

    def inside(path: str) -> bool:
        return path.startswith("/") and is_within_real(
            os.path.normpath(path), root_real
        )

    for pid in pids:
        if pid == own:
            continue
        base = os.path.join(proc_dir, pid)
        try:
            with open(
                os.path.join(base, "comm"), encoding="utf-8", errors="replace"
            ) as handle:
                name = handle.read().removesuffix("\n")
        except OSError:
            continue
        comm = name.lower()
        if comm in WINE_BACKGROUND_NAMES:
            continue
        exe = _proc_link(base, "exe")
        if inside(exe):
            users.append(FolderUser(int(pid), name, True))
            continue
        cwd_inside = inside(_proc_link(base, "cwd"))
        try:
            with open(os.path.join(base, "cmdline"), "rb") as handle:
                words = handle.read(65536).split(b"\0")
        except OSError:
            words = []
        paths = [
            path for word in words if inside(path := _proc_arg_path(os.fsdecode(word)))
        ]
        game = any(
            os.path.isfile(path)
            and (
                os.access(path, os.X_OK)
                or os.path.splitext(path)[1].lower() in _PROGRAM_EXTENSIONS
            )
            for path in paths
        ) or (
            cwd_inside
            and (
                os.path.basename(exe).lower().startswith("wine")
                or comm.endswith(".exe")
                # wLib starts every game in its folder. A runner outside the
                # folder that also names it (RPG Maker runner --gamepath <dir>)
                # is the game; a file manager opened on the folder has its
                # working folder elsewhere.
                or bool(paths)
            )
        )
        if game or cwd_inside or paths:
            users.append(FolderUser(int(pid), name, game))
    return sorted(users, key=lambda user: (not user.game, user.name, user.pid))


def _folder_user_names(names: Sequence[str]) -> str:
    unique = list(dict.fromkeys(names))
    text = msg_list(unique[:3])
    if len(unique) <= 3:
        return text
    return msg("game.message.names_and_more", names=text, number=len(unique) - 3)


def folder_in_use_reason(names: Sequence[str]) -> str:
    return msg_count(
        "game.message.still_runs_from_folder",
        len(set(names)),
        names=_folder_user_names(names),
    )


def _game_id(game: Mapping[str, object]) -> int | None:
    try:
        return int(str(game.get("id")))
    except (TypeError, ValueError):
        return None


def detect_root(game: Mapping[str, object], ctx: FilesContext) -> tuple[str, str]:
    """(root, root_source) for an installed game; ("", "") when it has no executable.

    root_source is "pattern" when the destination pattern of a library folder
    built the root, and "exe_dir" when wLib fell back to the executable's folder.
    """
    exe = absolute_game_path(game.get("exe_path"))
    if not exe:
        return "", ""
    exe_dir = os.path.dirname(exe)
    root = old_install_root(
        exe,
        game,
        ctx.library_folders,
        ctx.pattern,
        [],
        str(game.get("engine") or ""),
        _game_id(game),
    )
    if real_path(root) != real_path(exe_dir):
        return root, "pattern"
    return exe_dir, "exe_dir"


@dataclass
class GameRoot:
    root: str
    source: str
    exe: str
    target_id: int | None = None
    label: str = ""
    # Why this version cannot be uninstalled alone ("" when it can).
    nested: str = ""
    # Inside the default folder or another version folder: actions on the
    # whole game handle it with that folder, never on its own.
    covered: bool = False
    # Holds the default folder: actions on the whole game refuse it.
    holds_default: bool = False
    # A part of the game (season, episode), not another version of it.
    part: bool = False


def game_roots(
    game: Mapping[str, object],
    ctx: FilesContext,
    *,
    override: str = "",
    target_id: int | None = None,
) -> list[GameRoot]:
    """Keep overlapping entries for display, never act on them separately."""
    from core.database import LaunchTarget, is_part_target, list_game_launch_targets

    root, source = (
        (override, "override")
        if override and target_id is None
        else detect_root(game, ctx)
    )
    roots = [GameRoot(root, source, absolute_game_path(game.get("exe_path")))]
    gid = _game_id(game)
    if gid is None:
        return roots
    targets = (
        cast(list[LaunchTarget], game["launch_targets"])
        if "launch_targets" in game
        else list_game_launch_targets(gid)
    )
    for target in targets:
        if not target["version_kind"]:
            continue
        exe = absolute_game_path(target["exe_path"])
        folder = absolute_game_path(target["install_root"])
        origin = "stored"
        if not (folder and exe and is_within_real(real_path(exe), real_path(folder))):
            folder, origin = detect_root(
                {**game, "exe_path": exe, "version": target["version"]}, ctx
            )
        if override and target_id == target["id"]:
            folder, origin = override, "override"
        roots.append(
            GameRoot(
                folder,
                origin,
                exe,
                target["id"],
                target["label"],
                part=is_part_target(target),
            )
        )
    keys = [
        os.path.normcase(real_path(item.root)) if item.root else "" for item in roots
    ]
    for index, item in enumerate(roots[1:], start=1):
        key = keys[index]
        if not key:
            continue
        if keys[0] and is_within_real(key, keys[0]):
            item.covered = True
            item.nested = (
                msg("game.message.folder_holds_default_version")
                if key == keys[0]
                else msg("game.message.folder_inside_default_versions_folder")
            )
            continue
        if keys[0] and is_within_real(keys[0], key):
            item.holds_default = True
            item.nested = msg("game.message.folder_holds_default_version")
            continue
        for other_index, other_key in enumerate(keys[1:], start=1):
            if other_index == index or not other_key:
                continue
            # Of two versions in one folder, the first one stands for both.
            if is_within_real(key, other_key) and (
                key != other_key or other_index < index
            ):
                item.covered = True
                item.nested = msg(
                    "game.message.folder_inside_folder_of_another_version"
                )
                break
            if is_within_real(other_key, key):
                item.nested = msg("game.message.folder_holds_another_version")
    return roots


def coerce_overrides(value: object) -> dict[int, str]:
    """Root overrides from the bridge: {game id: folder}."""
    result: dict[int, str] = {}
    if not isinstance(value, Mapping):
        return result
    for key, path in cast(Mapping[object, object], value).items():
        try:
            game_id = int(str(key))
        except (TypeError, ValueError):
            continue
        if isinstance(path, str) and path.strip():
            result[game_id] = os.path.abspath(os.path.expanduser(path.strip()))
    return result


def _plan_entry(
    game_id: int,
    ctx: FilesContext,
    hooks: GameHooks,
    override: str,
    running_reason: str,
    action: Literal["delete", "move"],
    target_id: int | None = None,
) -> dict[str, object]:
    from core.database import get_game

    entry: dict[str, object] = {
        "game_id": game_id,
        "title": "",
        "root": "",
        "root_source": "",
        "removable": False,
        "reason": "",
        "saves_folder": "",
        "saves_inside_root": False,
        # Loose save files (names) in `saves_folder` when that folder is the
        # executable's own folder; only these are backed up.
        "save_files": [],
        "blocked_reason": "",
        "in_use_warning": "",
    }
    game = get_game(game_id)
    if game is None:
        entry["blocked_reason"] = NOT_FOUND
        return entry
    entry["title"] = str(game.get("title") or "")
    roots = game_roots(game, ctx, override=override, target_id=target_id)
    if target_id is not None:
        roots = [item for item in roots if item.target_id == target_id]
        if not roots:
            entry["blocked_reason"] = msg("common.message.version_not_found")
            return entry
        # Two names.
        entry["title"] = f"{entry['title']} · {roots[0].label}"  # i18n-ignore: names

    protected = other_game_paths(game_id)
    # A prefix goes away with the whole game, never with one version of it.
    own_prefixes = own_wine_prefixes(game) if target_id is not None else []
    main, *versions = [
        _plan_folder(
            game_id,
            entry.copy(),
            item,
            ctx,
            hooks,
            protected,
            running_reason,
            action,
            alone=target_id is not None,
            own_prefixes=own_prefixes,
        )
        for item in roots
    ]
    if versions:
        main["versions"] = versions
        for part in plan_parts(main)[1:]:
            problem = entry_problem(part)
            if problem and not main["blocked_reason"]:
                main["blocked_reason"] = msg(
                    "common.named_reason", name=part["label"], reason=problem
                )
            if part["in_use_warning"]:
                main["in_use_warning"] = msg_join(
                    filter(None, (main["in_use_warning"], part["in_use_warning"]))
                )
    return main


def _plan_folder(
    game_id: int,
    entry: dict[str, object],
    selected: GameRoot,
    ctx: FilesContext,
    hooks: GameHooks,
    protected: list[str],
    running_reason: str,
    action: Literal["delete", "move"],
    *,
    alone: bool,
    own_prefixes: Sequence[str] = (),
) -> dict[str, object]:
    root, source, exe = selected.root, selected.source, selected.exe
    entry.update(
        target_id=selected.target_id,
        label=selected.label,
        nested=selected.nested,
        covered=selected.covered,
        part=selected.part,
    )
    # A whole-game action takes a covered version with its outer folder.
    if selected.nested and (alone or selected.holds_default):
        entry.update(root=root, root_source=source, blocked_reason=selected.nested)
        return entry
    if not exe:
        entry["blocked_reason"] = NOT_INSTALLED
        return entry
    entry["root"] = root
    entry["root_source"] = source
    guard = can_remove_old_folder(
        root,
        "",
        ctx.library_folders,
        ctx.downloads_folder,
        protected,
        exe,
        own_prefixes,
    )
    entry["removable"] = bool(guard["removable"])
    entry["reason"] = str(guard["reason"] or "")
    if entry["removable"] and os.path.islink(root.rstrip(os.sep)):
        # A rename or delete would act on the link, not on the game files
        # it points at. The real folder can be chosen as the root instead.
        entry["removable"] = False
        entry["reason"] = msg("game.message.folder_link", path=real_path(root))
    saves = (
        hooks.version_saves(game_id, exe)
        if selected.target_id and hooks.version_saves
        else hooks.saves_folder(game_id)
    )
    if (
        selected.target_id
        and saves
        and not is_within_real(real_path(saves), real_path(root))
    ):
        saves = ""
    if saves and os.path.isdir(saves):
        entry["saves_folder"] = saves
        entry["saves_inside_root"] = is_within_real(real_path(saves), real_path(root))
    elif not saves:
        # Loose save files next to the executable (RPG Maker XP/VX/VX Ace,
        # 2000/2003) are never the automatic saves folder: the folder is the
        # game. Only those files are backed up.
        from core.game_saves import loose_save_files

        exe_dir = os.path.dirname(exe)
        loose = loose_save_files(exe_dir)
        if loose:
            entry["saves_folder"] = exe_dir
            entry["saves_inside_root"] = is_within_real(
                real_path(exe_dir), real_path(root)
            )
            entry["save_files"] = [os.path.basename(path) for path in loose]
    if hooks.running(game_id):
        entry["blocked_reason"] = running_reason
    else:
        busy = hooks.busy(game_id)
        if busy:
            entry["blocked_reason"] = busy
        elif os.path.isdir(root):
            users = folder_users(root)
            games = [user.name for user in users if user.game]
            if games:
                entry["blocked_reason"] = folder_in_use_reason(games)
            elif users:
                names = _folder_user_names([user.name for user in users])
                entry["in_use_warning"] = (
                    msg("game.message.open_in_can_move", names=names)
                    if action == "move"
                    else msg("game.message.open_in_can_delete", names=names)
                )
    return entry


def entry_problem(entry: Mapping[str, object]) -> str:
    """Why a plan entry cannot go ahead, or ""."""
    blocked = str(entry.get("blocked_reason") or "")
    if blocked:
        return blocked
    if not entry.get("removable"):
        return str(entry.get("reason") or msg("game.files.folder_cannot_be_removed"))
    return str(entry.get("move_reason") or "")


def plan_parts(
    entry: dict[str, object], *, with_covered: bool = False
) -> list[dict[str, object]]:
    """The folders a whole-game action works on, default first.

    A covered version goes with the folder that holds it, so it is left out
    unless `with_covered` (its saves are still backed up).
    """
    versions = cast(list[dict[str, object]], entry.get("versions", []))
    return [
        entry,
        *(part for part in versions if with_covered or not part.get("covered")),
    ]


def plan_uninstall(
    ids: Sequence[int],
    root_overrides: Mapping[int, str],
    hooks: GameHooks,
    ctx: FilesContext | None = None,
    target_id: int | None = None,
) -> list[dict[str, object]]:
    context = ctx or load_context()
    return [
        _plan_entry(
            game_id,
            context,
            hooks,
            root_overrides.get(game_id, ""),
            UNINSTALL_RUNNING,
            "delete",
            target_id,
        )
        for game_id in ids
    ]


def _same_device(a: str, b: str) -> bool:
    try:
        if os.stat(a).st_dev != os.stat(b).st_dev:
            return False
        if is_windows():
            # A Windows share can report the same volume ID as the local disk
            # that backs it. A rename still cannot cross the share boundary.
            a_drive = ntpath.splitdrive(real_path(a))[0].casefold()
            b_drive = ntpath.splitdrive(real_path(b))[0].casefold()
            return a_drive == b_drive
        return True
    except OSError:
        return False


def _free_bytes(path: str) -> int | None:
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def _gb(size: int) -> str:
    return size_text(size / 1024**3, "gb")


def move_problem(root: str, dest_parent: str) -> str:
    """Why `root` cannot move into `dest_parent`, or ""."""
    if not dest_parent or not os.path.isdir(dest_parent):
        return DEST_MISSING
    root_real = real_path(root)
    dest_real = real_path(dest_parent)
    if dest_real == root_real:
        return DEST_IS_ROOT
    if is_within_real(dest_real, root_real):
        return DEST_INSIDE_ROOT
    if real_path(os.path.dirname(root_real)) == dest_real:
        return SAME_FOLDER
    if os.path.lexists(os.path.join(dest_parent, os.path.basename(root_real))):
        return TARGET_EXISTS
    return ""


def plan_move(
    ids: Sequence[int],
    dest_parent: str,
    root_overrides: Mapping[int, str],
    hooks: GameHooks,
    ctx: FilesContext | None = None,
    *,
    with_sizes: bool = True,
) -> list[dict[str, object]]:
    """The uninstall checks plus the move checks, with each game's size.

    The sizes are counted on worker threads, one tree each.
    """
    context = ctx or load_context()
    dest = os.path.abspath(os.path.expanduser(dest_parent)) if dest_parent else ""
    entries = [
        _plan_entry(
            game_id,
            context,
            hooks,
            root_overrides.get(game_id, ""),
            MOVE_RUNNING,
            "move",
        )
        for game_id in ids
    ]
    parts = [part for game in entries for part in plan_parts(game)]
    for entry in parts:
        root = str(entry["root"])
        entry["target"] = (
            os.path.join(dest, os.path.basename(real_path(root)))
            if root and dest
            else ""
        )
        entry["same_device"] = bool(root) and _same_device(root, dest)
        entry["move_reason"] = move_problem(root, dest) if root else ""
        entry["size_bytes"] = None
    if with_sizes:
        sized = [
            entry
            for entry in parts
            if entry["root"] and os.path.isdir(str(entry["root"]))
        ]
        if sized:
            with ThreadPoolExecutor(max_workers=min(4, len(sized))) as pool:
                sizes = list(pool.map(tree_bytes, [str(e["root"]) for e in sized]))
            for entry, size in zip(sized, sizes, strict=True):
                entry["size_bytes"] = size
    free = _free_bytes(dest) if dest and with_sizes else None
    for entry in entries:
        folders = plan_parts(entry)
        targets: set[str] = set()
        total = needed = 0
        for folder in folders:
            key = os.path.normcase(str(folder["target"]))
            problem = entry_problem(folder)
            if key and key in targets:
                problem = TARGET_EXISTS
            targets.add(key)
            if problem and not entry_problem(entry):
                entry["move_reason"] = problem
            size = folder["size_bytes"]
            if isinstance(size, int):
                total += size
                if not folder["same_device"]:
                    needed += size
        if with_sizes and len(folders) > 1:
            entry["size_bytes"] = total
        if free is not None and needed > free and not entry_problem(entry):
            entry["move_reason"] = msg(
                "common.message.not_enough_free_space",
                needed=_gb(needed),
                free=_gb(free),
            )
    return entries


# ── Trash ──

_record_lock = threading.Lock()
_record_in_flight: set[str] = set()
# Recorded folders that wLib is making now (a trash rename or a move copy);
# the sweep leaves them and their records alone.
_active_records: set[str] = set()


def _start_recorded_delete(kind: str, path: str) -> None:
    """Delete a recorded folder on a daemon thread, then drop its record."""
    with _record_lock:
        if path in _record_in_flight:
            return
        _record_in_flight.add(path)

    def _delete() -> None:
        try:
            errors = remove_tree_collect(path)
            if errors:
                _log.warning("Could not fully remove %s: %s", path, errors[0])
            if not os.path.lexists(path):
                remove_job(kind, path)
        finally:
            with _record_lock:
                _record_in_flight.discard(path)

    threading.Thread(target=_delete, name="wlib-game-trash", daemon=True).start()


def _delete_in_place(path: str) -> None:
    def _delete() -> None:
        errors = remove_tree_collect(path)
        if errors:
            _log.warning("Could not fully remove %s: %s", path, ", ".join(errors[:5]))

    threading.Thread(target=_delete, name="wlib-game-delete", daemon=True).start()


def trash_root(root: str, library_folders: Sequence[str]) -> str:
    """Move `root` out of the way and delete it in the background.

    Returns how: "library" (trash in the deepest library folder), "recorded"
    (`<parent>/.wlib-trash-<ns>`, recorded for the next start), "in_place"
    (the rename failed, so the folder is deleted where it is) or "kept"
    (Windows refused the rename, so nothing is deleted).
    """
    library_trash = trash_root_for(root, library_folders)
    if library_trash and defer_remove_tree(root, library_trash):
        return "library"
    parent = os.path.dirname(os.path.abspath(root).rstrip(os.sep))
    trash = unique_stamped_path(parent, TRASH_PREFIX)
    # The sweep must not drop the record while the folder is not there yet.
    with _record_lock:
        _active_records.add(trash)
    try:
        add_job("trash", trash)
        try:
            os.rename(root, trash)
        except OSError:
            remove_job("trash", trash)
            if is_windows():
                # Windows refuses the rename while a program has a file open
                # in the folder, often a game that wLib did not start. Deleting
                # in place would remove only the files it is not using.
                return "kept"
            _delete_in_place(root)
            return "in_place"
    finally:
        with _record_lock:
            _active_records.discard(trash)
    _start_recorded_delete("trash", trash)
    return "recorded"


@dataclass(frozen=True)
class StagedRemoval:
    """A game folder set aside for an uninstall, still possible to put back.

    `staged` is "" when no rename worked; `error` then says why, and the
    folder stays at `root`.
    """

    root: str
    staged: str = ""
    library_trash: str = ""
    error: str = ""


def stage_removal(root: str, library_folders: Sequence[str]) -> StagedRemoval:
    """Rename `root` out of the way without deleting anything yet.

    The name does not match the trash sweeps, so a crash before
    finish_removal() keeps the files (as a hidden `.wlib-uninstall-<ns>`
    folder) instead of deleting them while the library still has the game.
    """
    library_trash = trash_root_for(root, library_folders)
    parent = os.path.dirname(os.path.abspath(root).rstrip(os.sep))
    error = ""
    for folder in (library_trash, parent):
        if not folder:
            continue
        staged = unique_stamped_path(folder, UNINSTALL_PREFIX)
        try:
            os.rename(root, staged)
        except OSError as exc:
            error = exc.strerror or str(exc)
            continue
        _log.info("Uninstall set %s aside as %s", root, staged)
        return StagedRemoval(
            root, staged, library_trash if folder == library_trash else ""
        )
    return StagedRemoval(
        root, error=error or msg("game.message.folder_could_not_renamed")
    )


def undo_removal(staged: StagedRemoval) -> str:
    """Put a staged folder back; returns an error, or "" when it is back."""
    if not staged.staged:
        return ""
    if os.path.lexists(staged.root):
        return msg("game.message.game_files_kept", folder=staged.staged)
    try:
        os.rename(staged.staged, staged.root)
    except OSError as exc:
        _log.warning("Could not put %s back to %s: %s", staged.staged, staged.root, exc)
        return msg("game.message.game_files_kept", folder=staged.staged)
    return ""


def finish_removal(staged: StagedRemoval) -> str:
    """Delete a staged folder in the background; returns how, as trash_root()."""
    if not staged.staged:
        _delete_in_place(staged.root)
        return "in_place"
    if staged.library_trash and defer_remove_tree(staged.staged, staged.library_trash):
        return "library"
    add_job("trash", staged.staged)
    _start_recorded_delete("trash", staged.staged)
    return "recorded"


def plan_kept_versions_to_prune(
    targets: Sequence[Mapping[str, object]],
    limit: int | None,
    *,
    adding: int = 1,
    open_trial_target_id: int | None = None,
) -> list[dict[str, object]]:
    """Oldest `kept` version targets that exceed `limit` (ordered oldest first).

    Never includes `installed` or ordinary targets. Returns `[]` when `limit`
    is None ("Keep all") or the total stays within `limit`.
    """
    if limit is None:
        return []
    kept = [
        target
        for target in targets
        if str(target.get("version_kind") or "").strip() == "kept"
    ]
    kept.sort(
        key=lambda t: (
            str(t.get("created_at") or ""),
            int(str(t.get("id") or 0)),
        )
    )
    overflow = len(kept) + adding - limit
    if overflow <= 0:
        return []
    planned: list[dict[str, object]] = []
    for target in kept[:overflow]:
        target_id = int(str(target.get("id") or 0))
        exe = absolute_game_path(target.get("exe_path"))
        root = absolute_game_path(target.get("install_root")) or (
            os.path.dirname(exe) if exe else ""
        )
        planned.append(
            {
                "id": target_id,
                "label": str(target.get("label") or ""),
                "version": str(target.get("version") or ""),
                "exe_path": str(target.get("exe_path") or ""),
                "install_root": root,
                "is_update_trial": bool(
                    open_trial_target_id is not None
                    and target_id == open_trial_target_id
                ),
            }
        )
    return planned


def prune_kept_versions(
    game_id: int,
    limit: int | None,
    *,
    exclude_target_id: int | None = None,
    ctx: FilesContext | None = None,
) -> tuple[list[dict[str, object]], list[str]]:
    """Remove the oldest `kept` version targets beyond `limit` through the trash flow.

    Checks all existing folder-removal guards, refuses symlinks and folders in
    use by a running process, never removes `installed` or ordinary targets, and
    returns `(pruned, notes)`.
    """
    if limit is None:
        return [], []

    from core.database import (
        delete_game_launch_target,
        get_game,
        list_game_launch_targets,
        record_version_event,
    )

    context = ctx or load_context()
    game = get_game(game_id)
    if game is None:
        return [], []

    targets = list_game_launch_targets(game_id)
    candidates = [
        item
        for item in plan_kept_versions_to_prune(targets, limit, adding=0)
        if exclude_target_id is None or item["id"] != exclude_target_id
    ]
    if not candidates:
        return [], []

    other_games = other_game_paths(game_id)
    pruned: list[dict[str, object]] = []
    notes: list[str] = []

    for cand in candidates:
        tid = int(str(cand["id"]))
        label = str(cand.get("label") or msg("common.version.previous"))
        exe = absolute_game_path(cand.get("exe_path"))
        root = absolute_game_path(cand.get("install_root")) or (
            os.path.dirname(exe) if exe else ""
        )
        if not root:
            notes.append(msg("game.message.kept_version_folder_unknown", name=label))
            continue

        current_targets = list_game_launch_targets(game_id)
        protected: list[str] = list(other_games)
        for column in ("exe_path", "save_path_override"):
            val = str(game.get(column) or "").strip()
            if val:
                protected.append(val)
        for other in current_targets:
            if other["id"] == tid:
                continue
            if other["exe_path"]:
                protected.append(other["exe_path"])
            if other["install_root"]:
                protected.append(other["install_root"])

        guard = can_remove_old_folder(
            root,
            "",
            context.library_folders,
            context.downloads_folder,
            protected,
            exe,
            own_wine_prefixes(game),
        )
        if not guard.get("removable"):
            reason = str(
                guard.get("reason") or msg("game.files.folder_cannot_be_removed")
            )
            notes.append(
                msg("game.message.kept", name=label, folder=root, reason=reason)
            )
            continue

        if os.path.islink(root.rstrip(os.sep)):
            notes.append(
                msg(
                    "game.message.kept_folder_link",
                    name=label,
                    folder=root,
                    path=real_path(root),
                )
            )
            continue

        users = folder_users(root)
        if users:
            reason = folder_in_use_reason([user.name for user in users])
            notes.append(
                msg("game.message.kept", name=label, folder=root, reason=reason)
            )
            continue

        staged = stage_removal(root, context.library_folders)
        if not staged.staged:
            notes.append(
                msg(
                    "game.message.kept_not_moved_to_trash",
                    name=label,
                    folder=root,
                    reason=staged.error,
                )
            )
            continue

        try:
            _ = delete_game_launch_target(tid)
        except Exception as exc:
            _log.exception(
                "Pruning version target %s of game %s failed to update the library",
                tid,
                game_id,
            )
            kept_err = undo_removal(staged)
            detail = str(exc) or type(exc).__name__
            note = msg(
                "game.message.kept_library_not_updated",
                name=label,
                folder=root,
                reason=detail,
            )
            notes.append(msg_join(filter(None, (note, kept_err))))
            continue

        _ = record_version_event(game_id, str(cand.get("version") or ""), "removed")

        try:
            _ = finish_removal(staged)
        except Exception as exc:
            _log.exception(
                "Pruning version target %s of game %s could not start deleting %s",
                tid,
                game_id,
                staged.staged or staged.root,
            )
            detail = str(exc) or type(exc).__name__
            notes.append(
                msg(
                    "game.message.removed_from_library_but_files",
                    name=label,
                    reason=detail,
                    folder=staged.staged or staged.root,
                )
            )
        pruned.append(cand)

    return pruned, notes


def sweep_leftovers(library_folders: Sequence[str]) -> int:
    """Restart deletes of trash and move folders left by a crash or a quit.

    Same-device moves that stopped before their library update are finished
    first. Records whose folders are gone are dropped. A record whose parent
    folder is missing, or is on another device than when it was recorded (an
    offline drive, or the empty mount point of an unmounted one), stays for
    a later start.
    """
    _ = finish_interrupted_renames()
    started = 0
    for folder in library_folders:
        if folder:
            started += sweep_trash(folder)
    for kind in ("trash", "move"):
        for path in list_jobs(kind):
            with _record_lock:
                if path in _active_records:
                    continue
            if os.path.isdir(path) and not os.path.islink(path):
                _start_recorded_delete(kind, path)
                started += 1
            elif _parent_online(path, _job_device(path)):
                remove_job(kind, path)
    return started


def finish_interrupted_renames() -> int:
    """Finish the same-device moves that a crash stopped before the library update.

    When only the new folder is there, the game's paths are pointed at it
    (repoint_game_paths() changes nothing when that was already saved). When
    only the old folder is there, the rename did not happen. When the drive
    is offline, the record stays for a later start. Returns how many games
    were repointed.
    """
    from core.database import repoint_game_paths

    repointed = 0
    for record in list_renames():
        with _record_lock:
            if record.dst in _active_records:
                continue
        src_there = os.path.lexists(record.src)
        dst_there = os.path.lexists(record.dst)
        if dst_there and not src_there:
            try:
                result = repoint_game_paths(record.game_id, record.src, record.dst)
            except sqlite3.IntegrityError:
                # The game is no longer in the library.
                remove_rename(record)
                continue
            except Exception:
                _log.exception(
                    "Could not finish the move of game %s to %s",
                    record.game_id,
                    record.dst,
                )
                continue
            if result.get("game") or result.get("targets"):
                repointed += 1
                _log.info(
                    "Finished the move of game %s to %s", record.game_id, record.dst
                )
            remove_rename(record)
        elif src_there and not dst_there:
            remove_rename(record)
        elif src_there and dst_there:
            _log.warning(
                "Both %s and %s exist after a move of game %s; the library is not changed",
                record.src,
                record.dst,
                record.game_id,
            )
            remove_rename(record)
        elif _parent_online(record.dst, record.device):
            remove_rename(record)
    return repointed


# ── Uninstall ──


@dataclass(frozen=True)
class UninstallHooks(GameHooks):
    # Atomically check running/busy and mark the game as uninstalling.
    reserve: Callable[[int], str | None] = lambda _game_id: None
    release: Callable[[int], None] = lambda _game_id: None
    # Back up the saves; returns an error, or None (nothing to back up is None).
    backup_saves: Callable[[int], str | None] = lambda _game_id: None
    # Back up only these loose save files (names in the folder); same result.
    backup_save_files: Callable[[int, str, Sequence[str]], str | None] = (
        lambda _game_id, _folder, _files: msg(
            "game.message.loose_save_files_cannot_backed_up"
        )
    )
    backup_version: Callable[[int, str], str | None] = lambda _gid, _folder: msg(
        "game.message.cannot_back_up_version"
    )
    # The "Remove from library" body, without its running/busy checks.
    remove_entry: Callable[[int], None] = lambda _game_id: None


def run_uninstall(
    ids: Sequence[int],
    root_overrides: Mapping[int, str],
    *,
    backup: bool,
    remove_from_library: bool,
    hooks: UninstallHooks,
    target_id: int | None = None,
    ctx: FilesContext | None = None,
) -> list[dict[str, object]]:
    """Uninstall each game; one result per game. Each game fails on its own."""
    from core.database import clear_game_install

    context = ctx or load_context()
    results: list[dict[str, object]] = []
    for game_id in ids:
        result: dict[str, object] = {"game_id": game_id, "success": False, "error": ""}
        results.append(result)
        reserved = False
        try:
            entry = _plan_entry(
                game_id,
                context,
                hooks,
                root_overrides.get(game_id, ""),
                UNINSTALL_RUNNING,
                "delete",
                target_id,
            )
            problem = entry_problem(entry)
            if problem:
                result["error"] = problem
                continue
            busy = hooks.reserve(game_id)
            if busy:
                result["error"] = busy
                continue
            reserved = True
            parts = plan_parts(entry)
            to_back_up: dict[str, dict[str, object]] = {}
            for part in plan_parts(entry, with_covered=True) if backup else ():
                if part["saves_folder"]:
                    _ = to_back_up.setdefault(str(part["saves_folder"]), part)
            # The current version last: its saves become the newest backup.
            for folder, part in reversed(to_back_up.items()):
                save_files = cast(list[str], part["save_files"])
                if save_files:
                    error = hooks.backup_save_files(game_id, folder, save_files)
                elif part.get("target_id"):
                    error = hooks.backup_version(game_id, folder)
                else:
                    error = hooks.backup_saves(game_id)
                if error:
                    result["error"] = msg(
                        "game.message.save_backup_failed_so_nothing_deleted",
                        reason=error,
                    )
                    break
            if result["error"]:
                continue
            batch: list[StagedRemoval] = []
            try:
                for part in parts:
                    staged = stage_removal(str(part["root"]), context.library_folders)
                    if not staged.staged:
                        raise OSError(
                            msg(
                                "game.message.game_folder_could_not_moved",
                                reason=staged.error,
                            )
                        )
                    batch.append(staged)
                removed_target_version: str | None = None
                if target_id is not None:
                    from core.database import (
                        delete_game_launch_target,
                        get_game_launch_target,
                        is_part_target,
                    )

                    removed_target = get_game_launch_target(target_id)
                    if not delete_game_launch_target(target_id):
                        raise ValueError(msg("common.message.version_not_found"))
                    if removed_target is not None:
                        # A part without a version is known by its name.
                        removed_target_version = str(
                            removed_target["version"]
                            or (
                                removed_target["label"]
                                if is_part_target(removed_target)
                                else ""
                            )
                        )
                elif remove_from_library:
                    hooks.remove_entry(game_id)
                else:
                    clear_game_install(game_id)
            except Exception as exc:
                kept = [undo_removal(item) for item in reversed(batch)]
                error = str(exc) or type(exc).__name__
                if len(batch) == len(parts):
                    error = msg(
                        "game.message.library_could_not_updated_so_nothing",
                        reason=error,
                    )
                result["error"] = msg_join(filter(None, (error, *kept)))
                continue
            result["success"] = True
            if removed_target_version is not None:
                from core.database import record_version_event

                _ = record_version_event(game_id, removed_target_version, "removed")
            for staged in batch:
                try:
                    trash = finish_removal(staged)
                    _ = result.setdefault("trash", trash)
                except Exception as exc:
                    _log.exception("Could not finish uninstall of %s", staged.staged)
                    result["trash"] = "kept"
                    kept_files = msg(
                        "game.message.uninstalled_files_kept",
                        reason=exc,
                        folder=staged.staged,
                    )
                    result["warning"] = msg_join(
                        filter(None, (result.get("warning"), kept_files))
                    )
        except Exception as exc:
            _log.exception("Uninstall of game %s failed", game_id)
            result["error"] = str(exc) or type(exc).__name__
        finally:
            if reserved:
                try:
                    hooks.release(game_id)
                except Exception:
                    _log.exception("Could not release game %s after uninstall", game_id)
    return results


# ── Move ──

JobKind = Literal["move", "copy"]


@dataclass
class MoveJob:
    game_id: int
    dest_parent: str
    root_override: str = ""
    title: str = ""
    # A copy of a folder import: the files of `source_root` stay where they are.
    keep_source: bool = False
    source_root: str = ""

    @property
    def kind(self) -> JobKind:
        return "copy" if self.keep_source else "move"


@dataclass
class MoveOutcome:
    status: str  # moved | copied | skipped | cancelled | failed
    reason: str = ""
    warning: str = ""


@dataclass(frozen=True)
class MoveHooks(GameHooks):
    # Called after a game's paths change (Steam sync, library refresh).
    moved: Callable[[int], None] = lambda _game_id: None


def _copy_folder_meta(src: str, dst: str) -> None:
    try:
        st = os.lstat(src)
        os.chmod(dst, stat.S_IMODE(st.st_mode) | stat.S_IRWXU)
        os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
    except OSError:
        pass


def run_move_job(
    job: MoveJob,
    cancel: threading.Event,
    on_bytes: Callable[[int], None],
    set_total: Callable[[int], None],
    hooks: MoveHooks,
    ctx: FilesContext | None = None,
) -> MoveOutcome:
    """Validate every folder before moving the first one."""

    context = ctx or load_context()
    if job.keep_source:
        return _run_copy_job(job, cancel, on_bytes, set_total, hooks, context)
    entries = plan_move(
        [job.game_id],
        job.dest_parent,
        {job.game_id: job.root_override} if job.root_override else {},
        hooks,
        context,
        with_sizes=False,
    )
    entry = entries[0]
    job.title = str(entry.get("title") or job.title)
    problem = entry_problem(entry)
    if problem:
        return MoveOutcome("skipped", problem)
    if cancel.is_set():
        return MoveOutcome("cancelled")
    folders = plan_parts(entry)
    sizes = [
        0 if part["same_device"] else tree_bytes(str(part["root"])) for part in folders
    ]
    total = sum(sizes)
    set_total(total)
    if total:
        try:
            ensure_free_space(job.dest_parent, total)
        except ArchiveInstallError as exc:
            return MoveOutcome("skipped", str(exc))
    warnings: list[str] = []
    for folder in folders:
        if cancel.is_set():
            return MoveOutcome("cancelled")
        outcome = _move_folder(job, folder, cancel, on_bytes, hooks, context)
        if outcome.status != "moved":
            return outcome
        if outcome.warning:
            warnings.append(outcome.warning)
    return MoveOutcome("moved", warning=msg_join(warnings))


def _copy_folder(
    root: str,
    final: str,
    cancel: threading.Event,
    on_bytes: Callable[[int], None],
    required: str = "",
) -> MoveOutcome | None:
    """Copy `root` to `final`; None when it is there, else why it stopped.

    The files go into a recorded temporary folder beside `final`, which gets
    the final name only when the copy is complete. A stopped copy is deleted.
    `required` is a file, relative to `root`, that the copy must hold.
    """
    dest = os.path.dirname(final)
    temp = unique_stamped_path(dest, MOVE_PREFIX)
    with _record_lock:
        _active_records.add(temp)
    add_job("move", temp)
    renamed = False
    try:
        os.mkdir(temp)
        network = is_network_filesystem(root) or is_network_filesystem(dest)
        workers = NETWORK_IO_WORKERS if network else 1
        _ = copy_tree_parallel(root, temp, workers, cancel, on_bytes)
        if cancel.is_set():
            raise InstallCancelled()
        if required and not os.path.isfile(os.path.join(temp, required)):
            raise ArchiveInstallError(COPY_FILES_MISSING)
        _copy_folder_meta(root, temp)
        if os.path.lexists(final):
            raise ArchiveInstallError(TARGET_EXISTS)
        os.rename(temp, final)
        renamed = True
    except InstallCancelled:
        _ = remove_tree_collect(temp)
        return MoveOutcome("cancelled")
    except (OSError, ArchiveInstallError) as exc:
        _ = remove_tree_collect(temp)
        return MoveOutcome(
            "failed", msg("game.message.could_not_copy_game", reason=exc)
        )
    finally:
        if renamed or not os.path.lexists(temp):
            remove_job("move", temp)
        with _record_lock:
            _active_records.discard(temp)
    return None


# ── Copies of a folder import ──


def exe_in_folder(exe: str, folder: str) -> str:
    """`exe` relative to `folder`, or "" when the folder does not hold it."""
    if not exe or not folder or not os.path.isfile(exe):
        return ""
    exe_real, folder_real = real_path(exe), real_path(folder)
    if exe_real == folder_real or not is_within_real(exe_real, folder_real):
        return ""
    return os.path.relpath(exe_real, folder_real)


def game_starts_scanned_file(game_id: int, folder: str, exe_path: str) -> bool:
    """True when the library game starts `exe_path`, a file inside `folder`.

    An import can join a row to a game that is installed already. That game
    can start another file of the same folder, and its paths must not change.
    """
    from core.database import get_game

    exe = absolute_game_path((get_game(game_id) or {}).get("exe_path"))
    try:
        return bool(exe_in_folder(exe, folder)) and os.path.samefile(exe, exe_path)
    except (OSError, ValueError):
        return False


def import_copy_target(folder: str, root: str, library_folder: str) -> str:
    """Where a copy of the scanned game folder `folder` goes.

    The copy keeps the path that the folder has below `root`, the scanned
    folder. Without `root` it keeps only its name. "" when `folder` is not
    below `root`.
    """
    path = os.path.abspath(folder)
    if not root:
        return _copy_target(path, library_folder)
    try:
        below = os.path.relpath(path, os.path.abspath(root))
    except ValueError:
        # Two drives on Windows.
        return ""
    if below in (os.curdir, os.pardir) or below.startswith(os.pardir + os.sep):
        return ""
    return os.path.join(library_folder, below)


def _copy_target(folder: str, dest: str) -> str:
    # The name in the scanned folder, also when it is a link to the game.
    return os.path.join(dest, os.path.basename(os.path.abspath(folder)))


def _folders_below_library(path: str, library_folders: Sequence[str]) -> list[str]:
    """`path` and its parent folders up to the library folder that holds it.

    The deepest comes first. The library folder itself is not in the list,
    and a path outside every library folder gives an empty one.
    """
    libraries = {
        os.path.normcase(os.path.abspath(os.path.expanduser(folder)))
        for folder in library_folders
        if folder
    }
    found: list[str] = []
    current = os.path.abspath(path)
    while os.path.normcase(current) not in libraries:
        found.append(current)
        parent = os.path.dirname(current)
        if parent == current:
            return []
        current = parent
    return found


def _copy_parent_problem(dest: str, library_folders: Sequence[str]) -> str:
    """Why the folders above a copy, such as the developer's, cannot hold it."""
    for path in _folders_below_library(dest, library_folders):
        if os.path.isdir(path):
            # The rule of the scan: such a folder is a game.
            if holds_launch_file(path):
                return COPY_INSIDE_GAME
        elif os.path.lexists(path):
            return COPY_PARENT_IS_FILE
    return ""


def copy_problem(folder: str, dest: str, library_folders: Sequence[str]) -> str:
    """Why the game folder `folder` cannot be copied into `dest`, or "".

    `dest` is a library folder, or the folder below it that will hold the copy.
    A copy deletes nothing, so the checks for a removal do not apply here.
    """
    if not folder or not os.path.isdir(folder):
        return COPY_FILES_MISSING
    folder_real = real_path(folder)
    libraries = [real_path(path) for path in library_folders if path]
    shared = [real_path(os.path.expanduser("~")), *libraries]
    # A drive root is its own parent folder.
    if os.path.dirname(folder_real) == folder_real or any(
        is_within_real(path, folder_real) for path in shared
    ):
        return COPY_SHARED_FOLDER
    if any(is_within_real(folder_real, path) for path in libraries):
        return COPY_IN_LIBRARY
    if is_within_real(real_path(dest), folder_real):
        return DEST_INSIDE_ROOT
    if os.path.lexists(_copy_target(folder, dest)):
        return TARGET_EXISTS
    return _copy_parent_problem(dest, library_folders)


def plan_import_copy(
    folders: Sequence[str],
    library_folder: str,
    ctx: FilesContext | None = None,
    root: str = "",
) -> list[dict[str, object]]:
    """The size of each folder, or why it cannot be copied.

    `root` is the scanned folder (`import_copy_target()`). The sizes are counted
    on worker threads, one tree each.
    """
    context = ctx or load_context()
    dest = os.path.abspath(os.path.expanduser(library_folder))
    targets = [import_copy_target(folder, root, dest) for folder in folders]
    problems = [
        copy_problem(folder, os.path.dirname(target), context.library_folders)
        if target
        else COPY_FILES_MISSING
        for folder, target in zip(folders, targets, strict=True)
    ]
    sized = [
        real_path(folder)
        for folder, problem in zip(folders, problems, strict=True)
        if not problem
    ]
    sizes: list[int] = []
    if sized:
        with ThreadPoolExecutor(max_workers=min(4, len(sized))) as pool:
            sizes = list(pool.map(tree_bytes, sized))
    counted = iter(sizes)
    return [
        {
            "folder": folder,
            "problem": problem,
            "size_bytes": None if problem else next(counted),
        }
        for folder, problem in zip(folders, problems, strict=True)
    ]


def _run_copy_job(
    job: MoveJob,
    cancel: threading.Event,
    on_bytes: Callable[[int], None],
    set_total: Callable[[int], None],
    hooks: MoveHooks,
    context: FilesContext,
) -> MoveOutcome:
    """Copy an imported game's folder and point the game at the copy.

    The game keeps its original path until the copy is complete, and no file
    in the original folder is changed.
    """
    from core.database import get_game

    game = get_game(job.game_id)
    if game is None:
        return MoveOutcome("skipped", NOT_FOUND)
    job.title = str(game.get("title") or job.title)
    folder = job.source_root
    dest = os.path.abspath(os.path.expanduser(job.dest_parent))
    exe = exe_in_folder(absolute_game_path(game.get("exe_path")), folder)
    if not exe:
        return MoveOutcome("skipped", COPY_FILES_MISSING)
    problem = copy_problem(folder, dest, context.library_folders)
    if not problem:
        if hooks.running(job.game_id):
            problem = COPY_RUNNING
        else:
            problem = hooks.busy(job.game_id) or ""
    if not problem:
        # A game that writes its saves now would give a mixed copy.
        names = [user.name for user in folder_users(folder) if user.game]
        problem = folder_in_use_reason(names) if names else ""
    if problem:
        return MoveOutcome("skipped", problem)
    if cancel.is_set():
        return MoveOutcome("cancelled")
    root = real_path(folder)
    total = tree_bytes(root)
    set_total(total)
    # The folders above the copy, such as the developer's, that this job makes.
    made = [
        path
        for path in _folders_below_library(dest, context.library_folders)
        if not os.path.lexists(path)
    ]
    outcome = _copy_imported_game(job, root, dest, exe, total, cancel, on_bytes)
    if outcome.status != "copied":
        for path in made:
            try:
                os.rmdir(path)
            except OSError:
                break  # Never made, or it holds another game now.
        return outcome
    hooks.moved(job.game_id)
    return outcome


def _copy_imported_game(
    job: MoveJob,
    root: str,
    dest: str,
    exe: str,
    total: int,
    cancel: threading.Event,
    on_bytes: Callable[[int], None],
) -> MoveOutcome:
    from core.database import repoint_game_paths

    try:
        # Creates the library folder when it is not there yet, as installs do.
        os.makedirs(dest, exist_ok=True)
        ensure_free_space(dest, total)
    except ArchiveInstallError as exc:
        return MoveOutcome("skipped", str(exc))
    except OSError as exc:
        return MoveOutcome(
            "failed", msg("game.message.could_not_copy_game", reason=exc)
        )
    final = _copy_target(job.source_root, dest)
    stopped = _copy_folder(root, final, cancel, on_bytes, required=exe)
    if stopped is not None:
        return stopped
    try:
        _ = repoint_game_paths(job.game_id, root, final)
    except Exception as exc:
        _ = remove_tree_collect(final)
        return MoveOutcome(
            "failed", msg("game.message.could_not_update_games_paths", reason=exc)
        )
    return MoveOutcome("copied")


def _move_folder(
    job: MoveJob,
    entry: dict[str, object],
    cancel: threading.Event,
    on_bytes: Callable[[int], None],
    hooks: MoveHooks,
    context: FilesContext,
) -> MoveOutcome:
    from core.database import repoint_game_paths

    root = real_path(str(entry["root"]))
    dest = os.path.abspath(os.path.expanduser(job.dest_parent))
    final = os.path.join(dest, os.path.basename(root))

    if _same_device(root, dest):
        if os.path.lexists(final):
            return MoveOutcome("skipped", TARGET_EXISTS)
        # The record lets the next start finish the library update when wLib
        # stops between the rename and the commit.
        with _record_lock:
            _active_records.add(final)
        try:
            record = add_rename(job.game_id, root, final)
            try:
                os.rename(root, final)
            except OSError as exc:
                remove_rename(record)
                return MoveOutcome(
                    "failed", msg("game.message.could_not_move_folder", reason=exc)
                )
            try:
                _ = repoint_game_paths(job.game_id, root, final)
            except Exception as exc:
                try:
                    os.rename(final, root)
                except OSError as back_exc:
                    # The record stays: the next start points the game at
                    # the folder where it is now.
                    _log.error(
                        "Could not move %s back to %s: %s", final, root, back_exc
                    )
                else:
                    remove_rename(record)
                return MoveOutcome(
                    "failed",
                    msg("game.message.could_not_update_games_paths", reason=exc),
                )
            remove_rename(record)
        finally:
            with _record_lock:
                _active_records.discard(final)
        hooks.moved(job.game_id)
        return MoveOutcome("moved")

    stopped = _copy_folder(root, final, cancel, on_bytes)
    if stopped is not None:
        return stopped
    try:
        _ = repoint_game_paths(job.game_id, root, final)
    except Exception as exc:
        _ = remove_tree_collect(final)
        return MoveOutcome(
            "failed", msg("game.message.could_not_update_games_paths", reason=exc)
        )
    hooks.moved(job.game_id)
    how = trash_root(root, context.library_folders)
    warning = ""
    if how == "in_place":
        warning = msg("game.message.old_folder_deleted_in_place")
    elif how == "kept":
        warning = msg("game.message.old_folder_could_not_moved", folder=root)
    return MoveOutcome("moved", warning=warning)


_SPEED_WINDOW_SECONDS = 3.0

MoveRunner = Callable[
    [MoveJob, threading.Event, Callable[[int], None], Callable[[int], None]],
    MoveOutcome,
]


@dataclass
class _Totals:
    moved: int = 0
    copied: int = 0
    skipped: int = 0
    cancelled: int = 0
    failed: int = 0
    first_reason: str = ""
    done: int = 0

    def add(self, outcome: MoveOutcome) -> None:
        self.done += 1
        if outcome.status == "moved":
            self.moved += 1
        elif outcome.status == "copied":
            self.copied += 1
        elif outcome.status == "skipped":
            self.skipped += 1
        elif outcome.status == "cancelled":
            self.cancelled += 1
        else:
            self.failed += 1
        if outcome.status in ("skipped", "failed") and not self.first_reason:
            self.first_reason = outcome.reason


@dataclass
class _Progress:
    bytes_done: int = 0
    bytes_total: int = 0
    samples: deque[tuple[float, int]] = field(default_factory=deque)


class MoveQueue:
    """One worker thread moves or copies the queued games one at a time, in FIFO order."""

    def __init__(
        self,
        runner: MoveRunner,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._runner: MoveRunner = runner
        self._clock: Callable[[], float] = clock
        self._lock: threading.Lock = threading.Lock()
        self._queue: deque[MoveJob] = deque()
        self._current: MoveJob | None = None
        self._cancel: threading.Event = threading.Event()
        self._thread: threading.Thread | None = None
        self._totals: _Totals = _Totals()
        self._summary: dict[str, object] | None = None
        self._progress: _Progress = _Progress()
        self._closed: bool = False

    def enqueue(self, jobs: Sequence[MoveJob]) -> list[int]:
        """Add jobs at the end; a game already queued or moving is left out."""
        added: list[int] = []
        with self._lock:
            if self._closed:
                return added
            busy = {job.game_id for job in self._queue}
            if self._current is not None:
                busy.add(self._current.game_id)
            # The totals are not reset here: _finish_locked() resets them when
            # it publishes a batch. Between two jobs the worker has added an
            # outcome but not published it yet, so a reset here would lose it.
            # A summary the UI has not read yet stays; _finish_locked() adds
            # the next batch to it.
            for job in jobs:
                if job.game_id in busy:
                    continue
                busy.add(job.game_id)
                self._queue.append(job)
                added.append(job.game_id)
            if added and (self._thread is None or not self._thread.is_alive()):
                self._thread = threading.Thread(
                    target=self._work, name="wlib-game-move", daemon=True
                )
                self._thread.start()
        return added

    def state(self, game_id: int) -> str:
        """ "moving", "waiting" or ""."""
        with self._lock:
            if self._current is not None and self._current.game_id == game_id:
                return "moving"
            if any(job.game_id == game_id for job in self._queue):
                return "waiting"
        return ""

    def busy_reason(self, game_id: int) -> str:
        """Why a queued game cannot be used now, or ""."""
        with self._lock:
            for job in self._jobs_locked():
                if job.game_id == game_id:
                    return COPYING_BUSY if job.keep_source else MOVING_BUSY
        return ""

    def _jobs_locked(self) -> list[MoveJob]:
        current = [] if self._current is None else [self._current]
        return [*current, *self._queue]

    def active_ids(self, kind: JobKind) -> set[int]:
        """The games that move (or are copied) now or wait for it. Unlike
        `status()`, this leaves the summary for the page."""
        with self._lock:
            return {job.game_id for job in self._jobs_locked() if job.kind == kind}

    def cancel(self, cancel_all: bool = False) -> None:
        with self._lock:
            if cancel_all:
                for _job in self._queue:
                    self._totals.add(MoveOutcome("cancelled"))
                self._queue.clear()
            if self._current is not None:
                self._cancel.set()
            elif cancel_all:
                self._finish_locked()

    def shutdown(self) -> None:
        """Stop at the next file and drop the queue (the app is closing)."""
        with self._lock:
            self._closed = True
            self._queue.clear()
            self._cancel.set()

    def _on_bytes(self, count: int) -> None:
        now = self._clock()
        with self._lock:
            progress = self._progress
            progress.bytes_done += count
            progress.samples.append((now, progress.bytes_done))
            while (
                progress.samples
                and now - progress.samples[0][0] > _SPEED_WINDOW_SECONDS
            ):
                _ = progress.samples.popleft()

    def _set_total(self, total: int) -> None:
        with self._lock:
            self._progress.bytes_total = total

    def _finish_locked(self) -> None:
        totals = self._totals
        if totals.done:
            summary: dict[str, object] = {
                "moved": totals.moved,
                "copied": totals.copied,
                "skipped": totals.skipped,
                "cancelled": totals.cancelled,
                "failed": totals.failed,
                "first_reason": totals.first_reason,
            }
            unread = self._summary
            if unread is not None:
                # An earlier batch's summary was not read yet: keep its counts
                # and its reason.
                for key in ("moved", "copied", "skipped", "cancelled", "failed"):
                    earlier = unread.get(key)
                    if isinstance(earlier, int):
                        summary[key] = cast(int, summary[key]) + earlier
                summary["first_reason"] = (
                    str(unread.get("first_reason") or "") or totals.first_reason
                )
            self._summary = summary
        self._totals = _Totals()

    def _work(self) -> None:
        while True:
            with self._lock:
                if not self._queue or self._closed:
                    self._current = None
                    # This thread still looks alive until it returns; clear it
                    # so a job enqueued from now on starts a new worker.
                    self._thread = None
                    if not self._closed:
                        self._finish_locked()
                    return
                job = self._queue.popleft()
                self._current = job
                self._cancel = threading.Event()
                self._progress = _Progress(samples=deque([(self._clock(), 0)]))
                cancel = self._cancel
            try:
                outcome = self._runner(job, cancel, self._on_bytes, self._set_total)
            except Exception as exc:
                _log.exception("Move of game %s failed", job.game_id)
                outcome = MoveOutcome("failed", str(exc) or type(exc).__name__)
            with self._lock:
                self._totals.add(outcome)
                self._current = None

    def _speed_locked(self) -> int:
        samples = self._progress.samples
        if len(samples) < 2:
            return 0
        (t0, b0), (t1, b1) = samples[0], samples[-1]
        if t1 <= t0:
            return 0
        return int((b1 - b0) / (t1 - t0))

    def status(self) -> dict[str, object]:
        """JSON snapshot. `summary` shows once after the queue ends."""
        with self._lock:
            current = self._current
            waiting = [job.game_id for job in self._queue]
            running = current is not None or bool(waiting)
            result: dict[str, object] = {
                "running": running,
                "current": None,
                "waiting": waiting,
                # Of the current and waiting games, those that are copied.
                "copies": [
                    job.game_id for job in self._jobs_locked() if job.keep_source
                ],
                "position": self._totals.done + (1 if current is not None else 0),
                "total": self._totals.done
                + (1 if current is not None else 0)
                + len(waiting),
            }
            if current is not None:
                result["current"] = {
                    "game_id": current.game_id,
                    "title": current.title,
                    "bytes_done": self._progress.bytes_done,
                    "bytes_total": self._progress.bytes_total,
                    "speed_bps": self._speed_locked(),
                }
            if self._summary is not None and not running:
                result["summary"] = self._summary
                self._summary = None
            return result

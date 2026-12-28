# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-game mods: the mod store, the deploy planner, the executor and recovery.

All mod data of a game lives in `<game folder>/.wlib-mods/`, where the game
folder is the folder of the default executable:

    state.json          the mod list and what is deployed now
    journal.json        the renames of the change in progress (only during one)
    mods/<id>/...       the files of each mod that are not in the game folder now
    originals/...       game files that an enabled mod replaces now
    staging/<id>/       extraction target while a mod is added
    trash/<change>/     files the game compiled from a mod script, during a change

Turning mods on and off only renames files inside the game folder, so each
file exists once and a change copies no data. Before a change, the planned
renames go to `journal.json`; `state.json` is written last. When a change
stops in the middle, the next start rolls the renames back (see
`recover_pending_changes`). The list of games with a change in progress is
the device-local `<data>/mod-changes.json`.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import stat
import threading
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import Protocol, cast

from core.host_platform import MOD_CHANGES_FILE as CHANGES_FILE
from core.messages import msg, msg_join

_log = logging.getLogger(__name__)

MODS_DIR = ".wlib-mods"
STATE_FILE = "state.json"
JOURNAL_FILE = "journal.json"
STATE_FORMAT = 1

# Ren'Py source extension -> the extension of the file the game compiles from it.
COMPILED_EXTENSIONS = {".rpy": ".rpyc", ".rpym": ".rpymc"}

MODS_BUSY = msg("tools.message.mods_being_changed")


class ModError(Exception):
    """A mod action failed. The message is for the user."""

    def __init__(self, message: str, path: str = "") -> None:
        super().__init__(message)
        self.path: str = path


class ModStateDamaged(ModError):
    """state.json or journal.json cannot be read. wLib never overwrites it."""


class ModFileMissing(ModError):
    """A file that a planned rename needs is not there."""


class ModPathConflict(ModError):
    """A planned rename would replace something it must not replace."""


# ── Paths ──


def fold(path: str) -> str:
    """The key of a game-relative path: matching ignores letter case."""
    return path.casefold()


def shown_path(path: str) -> str:
    """A path as text for the interface: a name can hold bytes that are not UTF-8."""
    return path.encode("utf-8", "replace").decode("utf-8")


def join_rel(*parts: str) -> str:
    """Join game-relative POSIX paths, skipping empty parts."""
    return "/".join(part.strip("/") for part in parts if part and part.strip("/"))


def to_os(root: str, rel: str) -> str:
    """The absolute path of a POSIX path relative to `root`."""
    return os.path.join(root, *rel.split("/")) if rel else root


def mods_dir(root: str) -> str:
    return os.path.join(root, MODS_DIR)


def mod_files_rel(mod_id: str) -> str:
    return join_rel(MODS_DIR, "mods", mod_id)


def originals_rel() -> str:
    return join_rel(MODS_DIR, "originals")


def _is_internal(rel: str) -> bool:
    return fold(rel.split("/", 1)[0]) == fold(MODS_DIR)


def compiled_sibling(key: str) -> str | None:
    """The key of the compiled file the game makes from a Ren'Py source key."""
    _base, extension = os.path.splitext(key)
    compiled = COMPILED_EXTENSIONS.get(extension.casefold())
    return key[: -len(extension)] + compiled if compiled else None


# ── State ──


@dataclass
class UpdateNote:
    """What a game update did to a mod that was on before it."""

    from_version: str
    to_version: str
    changed: list[str] = field(default_factory=list)


@dataclass
class RecipeRef:
    """The install recipe that added a mod (core/recipes.py)."""

    id: str
    name: str


@dataclass
class Mod:
    id: str
    name: str
    enabled: bool = False
    made_for: str = ""
    source: str = ""
    # Game-relative folder the mod's files go to ("" is the game folder).
    target: str = ""
    # Paths relative to mods/<id>/, as the mod spells them.
    files: list[str] = field(default_factory=list)
    size: int = 0
    added_at: str = ""
    note: UpdateNote | None = None
    # The archive the mod came from: its size and SHA-256 (none for a folder).
    source_size: int = 0
    source_sha256: str = ""
    # The folder in the archive that became the mod root (recipes need it).
    source_root: str = ""
    recipe: RecipeRef | None = None
    # A game update made this mod from files the user had put into the game.
    added_by_hand: bool = False


@dataclass
class Deployed:
    """A mod file that is in the game folder now."""

    path: str  # game-relative, the game's spelling
    mod: str
    rel: str  # relative to mods/<mod>/


@dataclass
class ModState:
    mods: list[Mod] = field(default_factory=list)
    # key -> the mod file at that path now.
    deployed: dict[str, Deployed] = field(default_factory=dict)
    # key -> game-relative path of a game file kept in originals/ now.
    originals: dict[str, str] = field(default_factory=dict)
    # Game folders that a deploy made; removed again when they are empty.
    created_dirs: list[str] = field(default_factory=list)
    # The mods that were on before the last game update, in their order.
    restore_set: list[str] = field(default_factory=list)
    # The Mods tab shows a badge until the user opens it.
    badge: bool = False
    # The change that wrote this state, for recovery.
    change: str = ""

    def mod(self, mod_id: str) -> Mod | None:
        return next((mod for mod in self.mods if mod.id == mod_id), None)


def _str(value: object) -> str:
    return value if isinstance(value, str) else ""


def _str_list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in cast(list[object], value) if isinstance(item, str)]


def _parse_note(value: object) -> UpdateNote | None:
    if not isinstance(value, dict):
        return None
    data = cast(dict[str, object], value)
    return UpdateNote(
        _str(data.get("from")), _str(data.get("to")), _str_list(data.get("changed"))
    )


def _parse_mod(value: object) -> Mod | None:
    if not isinstance(value, dict):
        return None
    data = cast(dict[str, object], value)
    mod_id = _str(data.get("id"))
    if not mod_id or "/" in mod_id or "\\" in mod_id or mod_id in (".", ".."):
        return None
    size = data.get("size")
    source_size = data.get("source_size")
    recipe_raw = data.get("recipe")
    recipe: RecipeRef | None = None
    if isinstance(recipe_raw, dict):
        recipe_data = cast(dict[str, object], recipe_raw)
        recipe_id = _str(recipe_data.get("id"))
        if recipe_id:
            recipe = RecipeRef(recipe_id, _str(recipe_data.get("name")))
    return Mod(
        id=mod_id,
        name=_str(data.get("name")) or mod_id,
        enabled=data.get("enabled") is True,
        made_for=_str(data.get("made_for")),
        source=_str(data.get("source")),
        target=_str(data.get("target")),
        files=_str_list(data.get("files")),
        size=size if isinstance(size, int) and not isinstance(size, bool) else 0,
        added_at=_str(data.get("added_at")),
        note=_parse_note(data.get("note")),
        source_size=source_size
        if isinstance(source_size, int) and not isinstance(source_size, bool)
        else 0,
        source_sha256=_str(data.get("source_sha256")).lower(),
        source_root=_str(data.get("source_root")),
        recipe=recipe,
        added_by_hand=data.get("added_by_hand") is True,
    )


def state_from_json(raw: object) -> ModState:
    if not isinstance(raw, dict):
        raise ValueError(msg("internal.game_mods.not_object"))
    data = cast(dict[str, object], raw)
    version = data.get("format")
    if (
        isinstance(version, int)
        and not isinstance(version, bool)
        and version > STATE_FORMAT
    ):
        # A later format could mean something this wLib would misread.
        raise ModStateDamaged(msg("tools.message.mod_list_of_game_made"))
    state = ModState()
    mods = data.get("mods")
    for item in cast(list[object], mods) if isinstance(mods, list) else []:
        mod = _parse_mod(item)
        if mod is not None and state.mod(mod.id) is None:
            state.mods.append(mod)
    deployed = data.get("deployed")
    for item in cast(list[object], deployed) if isinstance(deployed, list) else []:
        if not isinstance(item, dict):
            continue
        entry = cast(dict[str, object], item)
        path, mod_id, rel = (
            _str(entry.get("path")),
            _str(entry.get("mod")),
            _str(entry.get("rel")),
        )
        if path and mod_id and rel:
            state.deployed[fold(path)] = Deployed(path, mod_id, rel)
    for path in _str_list(data.get("originals")):
        state.originals[fold(path)] = path
    state.created_dirs = _str_list(data.get("created_dirs"))
    state.restore_set = _str_list(data.get("restore_set"))
    state.badge = data.get("badge") is True
    state.change = _str(data.get("change"))
    return state


def state_to_json(state: ModState) -> dict[str, object]:
    def mod_json(mod: Mod) -> dict[str, object]:
        result: dict[str, object] = {
            "id": mod.id,
            "name": mod.name,
            "enabled": mod.enabled,
            "made_for": mod.made_for,
            "source": mod.source,
            "target": mod.target,
            "files": list(mod.files),
            "size": mod.size,
            "added_at": mod.added_at,
        }
        if mod.source_sha256:
            result["source_size"] = mod.source_size
            result["source_sha256"] = mod.source_sha256
            result["source_root"] = mod.source_root
        if mod.recipe is not None:
            result["recipe"] = {"id": mod.recipe.id, "name": mod.recipe.name}
        if mod.added_by_hand:
            result["added_by_hand"] = True
        if mod.note is not None:
            result["note"] = {
                "from": mod.note.from_version,
                "to": mod.note.to_version,
                "changed": list(mod.note.changed),
            }
        return result

    return {
        "format": STATE_FORMAT,
        "mods": [mod_json(mod) for mod in state.mods],
        "deployed": [
            {"path": d.path, "mod": d.mod, "rel": d.rel}
            for _key, d in sorted(state.deployed.items())
        ],
        "originals": sorted(state.originals.values()),
        "created_dirs": list(state.created_dirs),
        "restore_set": list(state.restore_set),
        "badge": state.badge,
        "change": state.change,
    }


def write_json_atomic(path: str, payload: object, *, indent: int | None = 2) -> None:
    """Write JSON through a temp file, fsync and a rename.

    A file name that is not valid UTF-8 has no UTF-8 form, so only escaped
    text can hold every path.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=indent)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.lexists(temporary):
            try:
                os.remove(temporary)
            except OSError:
                pass


def _read_json(path: str) -> object | None:
    """The parsed file, None when it does not exist; raises ModStateDamaged."""
    try:
        with open(path, encoding="utf-8") as handle:
            return cast(object, json.load(handle))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise ModStateDamaged(
            msg("tools.message.mod_list_of_game_cannot_read", path=path),
            path,
        ) from exc


def read_state(root: str) -> ModState:
    """The game's mod state; an empty state when the game has no mods."""
    path = os.path.join(mods_dir(root), STATE_FILE)
    raw = _read_json(path)
    if raw is None:
        return ModState()
    try:
        return state_from_json(raw)
    except ValueError as exc:
        raise ModStateDamaged(
            msg("tools.message.mod_list_of_game_cannot_read", path=path),
            path,
        ) from exc


def write_state(root: str, state: ModState) -> None:
    write_json_atomic(os.path.join(mods_dir(root), STATE_FILE), state_to_json(state))


# ── Journal ──


@dataclass(frozen=True)
class Op:
    """One step of a change. Paths are POSIX and relative to the game folder.

    `move` renames `src` to `dst`. `mkdir` makes the game folder `dst`.
    """

    kind: str
    src: str
    dst: str


@dataclass
class Journal:
    change: str
    ops: list[Op]


def journal_path(root: str) -> str:
    return os.path.join(mods_dir(root), JOURNAL_FILE)


def write_journal(root: str, journal: Journal) -> None:
    write_json_atomic(
        journal_path(root),
        {
            "change": journal.change,
            "ops": [
                {"kind": op.kind, "src": op.src, "dst": op.dst} for op in journal.ops
            ],
        },
    )


def read_journal(root: str) -> Journal | None:
    path = journal_path(root)
    raw = _read_json(path)
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ModStateDamaged(
            msg("tools.message.mod_change_record_cannot_read", path=path), path
        )
    data = cast(dict[str, object], raw)
    ops: list[Op] = []
    raw_ops = data.get("ops")
    for item in cast(list[object], raw_ops) if isinstance(raw_ops, list) else []:
        if not isinstance(item, dict):
            raise ModStateDamaged(
                msg("tools.message.mod_change_record_cannot_read", path=path), path
            )
        entry = cast(dict[str, object], item)
        kind = _str(entry.get("kind"))
        if kind not in ("move", "mkdir"):
            raise ModStateDamaged(
                msg("tools.message.mod_change_record_cannot_read", path=path), path
            )
        ops.append(Op(kind, _str(entry.get("src")), _str(entry.get("dst"))))
    return Journal(_str(data.get("change")), ops)


def remove_journal(root: str) -> None:
    try:
        os.remove(journal_path(root))
    except FileNotFoundError:
        pass


# ── Device-local list of changes in progress ──

_changes_lock = threading.Lock()


def _changes_path() -> str:
    from core.host_platform import get_data_dir

    return os.path.join(get_data_dir(), CHANGES_FILE)


@dataclass(frozen=True)
class PendingChange:
    game_id: int
    root: str


def _read_changes() -> list[PendingChange]:
    try:
        with open(_changes_path(), encoding="utf-8") as handle:
            raw = cast(object, json.load(handle))
    except (OSError, ValueError):
        return []
    items = (
        cast(dict[str, object], raw).get("changes") if isinstance(raw, dict) else None
    )
    result: list[PendingChange] = []
    for item in cast(list[object], items) if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        entry = cast(dict[str, object], item)
        game_id, root = entry.get("game_id"), entry.get("root")
        if (
            isinstance(game_id, int)
            and not isinstance(game_id, bool)
            and isinstance(root, str)
            and root
        ):
            result.append(PendingChange(game_id, root))
    return result


def _write_changes(changes: Sequence[PendingChange]) -> None:
    write_json_atomic(
        _changes_path(),
        {"changes": [{"game_id": c.game_id, "root": c.root} for c in changes]},
    )


def add_pending_change(game_id: int, root: str) -> None:
    with _changes_lock:
        changes = [c for c in _read_changes() if c.root != root]
        changes.append(PendingChange(game_id, root))
        _write_changes(changes)


def remove_pending_change(root: str) -> None:
    with _changes_lock:
        changes = _read_changes()
        kept = [c for c in changes if c.root != root]
        if len(kept) != len(changes):
            _write_changes(kept)


def list_pending_changes() -> list[PendingChange]:
    with _changes_lock:
        return _read_changes()


# ── Planner ──


class GameTree(Protocol):
    """Read access to the game folder for the planner."""

    def entries(self, rel_dir: str) -> dict[str, tuple[str, bool]] | None:
        """{casefolded name: (name, is folder)} of a folder, or None when missing."""
        ...


class DiskTree:
    """The game folder on disk, read once per folder. Leaves out `.wlib-mods`."""

    def __init__(self, root: str) -> None:
        self.root: str = root
        self._cache: dict[str, dict[str, tuple[str, bool]] | None] = {}

    def entries(self, rel_dir: str) -> dict[str, tuple[str, bool]] | None:
        if rel_dir in self._cache:
            return self._cache[rel_dir]
        result: dict[str, tuple[str, bool]] | None
        try:
            with os.scandir(to_os(self.root, rel_dir)) as scan:
                result = {}
                for entry in scan:
                    if not rel_dir and fold(entry.name) == fold(MODS_DIR):
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        is_dir = False
                    # Two names that differ only in case: keep the first.
                    _ = result.setdefault(fold(entry.name), (entry.name, is_dir))
        except (FileNotFoundError, NotADirectoryError):
            result = None
        self._cache[rel_dir] = result
        return result


class MemTree:
    """A game folder made of a list of file paths, for tests and previews."""

    def __init__(self, files: Iterable[str]) -> None:
        self._dirs: dict[str, dict[str, tuple[str, bool]]] = {"": {}}
        for path in files:
            parts = [part for part in path.split("/") if part]
            for index, part in enumerate(parts):
                parent = "/".join(parts[:index])
                is_dir = index < len(parts) - 1
                entries = self._dirs.setdefault(parent, {})
                _ = entries.setdefault(fold(part), (part, is_dir))
                if is_dir:
                    _ = self._dirs.setdefault("/".join(parts[: index + 1]), {})

    def entries(self, rel_dir: str) -> dict[str, tuple[str, bool]] | None:
        return self._dirs.get(rel_dir)


@dataclass
class Plan:
    ops: list[Op]
    state: ModState
    change: str

    @property
    def trash(self) -> str:
        return trash_rel(self.change)


def trash_rel(change: str) -> str:
    return join_rel(MODS_DIR, "trash", change)


def new_change_id() -> str:
    return uuid.uuid4().hex[:16]


@dataclass(frozen=True)
class _Winner:
    mod: str
    rel: str
    path: str  # game-relative, the mod's spelling (before case resolution)


def mod_paths(mod: Mod) -> list[tuple[str, str]]:
    """(rel in mods/<id>, game path) of each file, one per path ignoring case.

    Two files of one mod that differ only in case count as one path; the
    first in sorted order is used.
    """
    seen: set[str] = set()
    result: list[tuple[str, str]] = []
    for rel in sorted(mod.files):
        path = join_rel(mod.target, rel)
        key = fold(path)
        if not path or key in seen or _is_internal(path):
            continue
        seen.add(key)
        result.append((rel, path))
    return result


def case_duplicates(mod: Mod) -> list[str]:
    """Files of the mod that differ from another of its files only in case."""
    used = {rel for rel, _path in mod_paths(mod)}
    return sorted(rel for rel in mod.files if rel not in used)


def winners(mods: Sequence[Mod]) -> dict[str, _Winner]:
    """key -> the file that the game folder must hold: the lowest enabled mod wins."""
    result: dict[str, _Winner] = {}
    for mod in mods:
        if not mod.enabled:
            continue
        for rel, path in mod_paths(mod):
            result[fold(path)] = _Winner(mod.id, rel, path)
    return result


class _Planner:
    def __init__(
        self, tree: GameTree, state: ModState, mods: Sequence[Mod], change: str
    ) -> None:
        self.tree: GameTree = tree
        self.state: ModState = state
        self.mods: list[Mod] = list(mods)
        self.change: str = change
        self.ops: list[Op] = []
        # Folders this plan makes: casefolded path -> path.
        self.planned_dirs: dict[str, str] = {}
        self.new_dirs: list[str] = []
        # Keys whose file on disk this plan moved to the trash.
        self.trashed: set[str] = set()

    def move(self, src: str, dst: str) -> None:
        self.ops.append(Op("move", src, dst))

    def resolve(self, path: str) -> tuple[str, bool | None]:
        """The game's spelling of `path`, and whether it is a folder (None: missing).

        Missing parent folders are spelled as in `path` and planned as mkdir.
        """
        parts = path.split("/")
        out: list[str] = []
        on_disk = True
        for index, part in enumerate(parts):
            last = index == len(parts) - 1
            if on_disk:
                entries = self.tree.entries("/".join(out))
                found = entries.get(fold(part)) if entries is not None else None
                if found is not None:
                    name, is_dir = found
                    out.append(name)
                    if last:
                        return "/".join(out), is_dir
                    if not is_dir:
                        raise ModPathConflict(
                            msg(
                                "tools.message.mod_needs_folder_where_game",
                                path="/".join(out),
                            ),
                            "/".join(out),  # i18n-ignore: a path
                        )
                    continue
                on_disk = False
            prefix = "/".join([*out, part])
            planned = self.planned_dirs.get(fold(prefix))
            if planned is not None and not last:
                out = planned.split("/")
                continue
            out.append(part)
            if last:
                return "/".join(out), None
            made = "/".join(out)
            self.planned_dirs[fold(made)] = made
            self.new_dirs.append(made)
            self.ops.append(Op("mkdir", "", made))
        return "/".join(out), None

    def existing_file(self, key_path: str) -> str | None:
        """The game's spelling of a file that is on disk now, or None."""
        parts = key_path.split("/")
        out: list[str] = []
        for index, part in enumerate(parts):
            entries = self.tree.entries("/".join(out))
            found = entries.get(fold(part)) if entries is not None else None
            if found is None:
                return None
            name, is_dir = found
            out.append(name)
            if index == len(parts) - 1:
                return None if is_dir else "/".join(out)
            if not is_dir:
                return None
        return None

    def trash_file(self, key: str, path_hint: str) -> None:
        if key in self.trashed:
            return
        on_disk = self.existing_file(path_hint)
        if on_disk is None:
            return
        self.trashed.add(key)
        self.move(on_disk, join_rel(trash_rel(self.change), on_disk))

    def plan(self) -> Plan:
        state = self.state
        target = winners(self.mods)
        hidden = {
            sibling
            for key in target
            if (sibling := compiled_sibling(key)) is not None and sibling not in target
        }
        deployed = dict(state.deployed)
        originals = dict(state.originals)
        # Keys where a file on disk was compiled by the game from a mod script.
        generated = {
            sibling
            for key in deployed
            if (sibling := compiled_sibling(key)) is not None
            and sibling not in deployed
        } | {key for key in originals if key not in deployed}

        # 1. Take out each mod file that is not the winner any more.
        for key, entry in sorted(state.deployed.items()):
            winner = target.get(key)
            if winner is not None and (winner.mod, winner.rel) == (
                entry.mod,
                entry.rel,
            ):
                continue
            self.move(entry.path, join_rel(mod_files_rel(entry.mod), entry.rel))
            del deployed[key]
            sibling = compiled_sibling(key)
            if sibling is not None and sibling not in state.deployed:
                # The game compiled this file from the mod's script.
                self.trash_file(sibling, compiled_sibling(entry.path) or "")

        # 2. Compiled files that get a new owner or stop being hidden.
        sibling_paths = {
            sibling: compiled_sibling(entry.path) or ""
            for key, entry in state.deployed.items()
            if (sibling := compiled_sibling(key)) is not None
        }
        for key in sorted(generated):
            if key in target or key not in hidden:
                path = originals.get(key) or sibling_paths.get(key, "")
                if path:
                    self.trash_file(key, path)

        # 3. Put back game files that no enabled mod replaces any more.
        for key, path in sorted(state.originals.items()):
            if key in target or key in hidden:
                continue
            self.move(join_rel(originals_rel(), path), path)
            del originals[key]

        # 4. Put each winner in place; keep the game's own file in originals.
        for key, winner in sorted(target.items()):
            current = deployed.get(key)
            if current is not None:
                continue
            previous = state.deployed.get(key)
            if previous is not None:
                path = previous.path
            elif key in originals:
                path = originals[key]
            else:
                path, is_dir = self.resolve(winner.path)
                if is_dir:
                    raise ModPathConflict(
                        msg("tools.message.mod_has_file_where_game", path=path),
                        path,
                    )
                if is_dir is False and key not in generated:
                    self.move(path, join_rel(originals_rel(), path))
                    originals[key] = path
            self.move(join_rel(mod_files_rel(winner.mod), winner.rel), path)
            deployed[key] = Deployed(path, winner.mod, winner.rel)

        # 5. Keep the game's compiled file of each replaced Ren'Py script.
        sources = {
            sibling: winner
            for key, winner in target.items()
            if (sibling := compiled_sibling(key)) is not None
        }
        for key in sorted(hidden):
            if key in originals or key in generated or key in self.trashed:
                continue
            on_disk = self.existing_file(compiled_sibling(sources[key].path) or "")
            if on_disk is not None:
                self.move(on_disk, join_rel(originals_rel(), on_disk))
                originals[key] = on_disk

        new_state = replace(
            state,
            mods=list(self.mods),
            deployed=deployed,
            originals=originals,
            created_dirs=[*state.created_dirs, *self.new_dirs],
            change=self.change,
        )
        return Plan(self.ops, new_state, self.change)


def plan_change(
    tree: GameTree, state: ModState, mods: Sequence[Mod], change: str = ""
) -> Plan:
    """The renames that turn the game folder from `state` into the list `mods`.

    `mods` is the whole new list, in order, with each mod's enabled flag. A
    mod left out of it is taken out of the game folder; its files stay in
    `mods/<id>/` for the caller to delete. Raises ModPathConflict when a mod
    file would replace a game folder or needs a folder where a file is.
    """
    return _Planner(tree, state, mods, change or new_change_id()).plan()


# ── Executor ──


def _rename(src: str, dst: str) -> None:
    """Rename without replacing. Tests patch this to inject failures."""
    if os.path.lexists(dst):
        raise FileExistsError(17, msg("tools.message.target_exists"), dst)
    os.rename(src, dst)


def _describe(exc: OSError, path: str) -> str:
    winerror = getattr(exc, "winerror", None)
    if winerror in (5, 32, 33):
        return msg("tools.message.in_use_by_another_program", path=path)
    reason = exc.strerror or str(exc)
    return msg("tools.message.could_not_move", path=path, reason=reason)


def _mkdir(path: str) -> None:
    """Make one folder. Tests patch this to inject failures."""
    os.mkdir(path)


def _do(root: str, op: Op) -> None:
    if op.kind == "mkdir":
        _mkdir(to_os(root, op.dst))
        return
    dst = to_os(root, op.dst)
    if _is_internal(op.dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
    _rename(to_os(root, op.src), dst)


def _undo(root: str, op: Op) -> None:
    if op.kind == "mkdir":
        path = to_os(root, op.dst)
        if os.path.isdir(path) and not os.listdir(path):
            os.rmdir(path)
        return
    src = to_os(root, op.src)
    if _is_internal(op.src):
        os.makedirs(os.path.dirname(src), exist_ok=True)
    _rename(to_os(root, op.dst), src)


def check_plan(root: str, ops: Sequence[Op]) -> None:
    """Check each rename's source and target before anything changes."""
    gone: set[str] = set()
    made: set[str] = set()
    for op in ops:
        if op.kind == "mkdir":
            if op.dst not in gone and os.path.lexists(to_os(root, op.dst)):
                raise ModPathConflict(
                    msg("tools.message.already_exists_in_game_folder", folder=op.dst),
                    op.dst,
                )
            made.add(op.dst)
            continue
        if op.src in gone or (
            op.src not in made and not os.path.lexists(to_os(root, op.src))
        ):
            raise ModFileMissing(
                msg("tools.message.missing_nothing_changed", folder=op.src), op.src
            )
        if op.dst not in gone and (
            op.dst in made or os.path.lexists(to_os(root, op.dst))
        ):
            raise ModPathConflict(
                msg("tools.message.already_exists_nothing_changed", folder=op.dst),
                op.dst,
            )
        gone.add(op.src)
        made.discard(op.src)
        made.add(op.dst)
        gone.discard(op.dst)


def _rollback(root: str, done: Sequence[Op]) -> bool:
    complete = True
    for op in reversed(done):
        try:
            _undo(root, op)
        except OSError as exc:
            complete = False
            _log.error("Could not undo mod change step %s: %s", op, exc)
    return complete


def apply_plan(root: str, plan: Plan, *, game_id: int) -> None:
    """Run a plan: journal, renames in order, the state last, then cleanup.

    On an error every rename done so far is undone in reverse order, so the
    folder and state.json stay as they were, and ModError names the path.
    When the undo itself fails, the journal stays for the next start.
    """
    check_plan(root, plan.ops)
    add_pending_change(game_id, root)
    try:
        write_journal(root, Journal(plan.change, plan.ops))
    except OSError as exc:
        remove_pending_change(root)
        raise ModError(
            msg("tools.message.could_not_start_mod_change", reason=exc)
        ) from exc
    done: list[Op] = []
    try:
        for op in plan.ops:
            try:
                _do(root, op)
            except OSError as exc:
                raise ModError(
                    _describe(exc, op.src or op.dst), op.src or op.dst
                ) from exc
            done.append(op)
        try:
            write_state(root, plan.state)
        except OSError as exc:
            raise ModError(
                msg("tools.message.could_not_save_mod_list", reason=exc)
            ) from exc
    except BaseException:
        if _rollback(root, done):
            remove_journal(root)
            remove_pending_change(root)
        raise
    finish_change(root, plan.change)
    prune_created_dirs(root)


def finish_change(root: str, change: str) -> None:
    """After state.json holds the change: drop the journal and the trash."""
    remove_journal(root)
    remove_pending_change(root)
    trash = to_os(root, trash_rel(change))
    if os.path.isdir(trash):
        shutil.rmtree(trash, ignore_errors=True)
    try:
        os.rmdir(os.path.dirname(trash))
    except OSError:
        pass


def prune_created_dirs(root: str) -> None:
    """Remove empty game folders that a deploy made. Best effort."""
    try:
        state = read_state(root)
    except ModError:
        return
    kept: list[str] = []
    for rel in sorted(state.created_dirs, key=lambda r: r.count("/"), reverse=True):
        path = to_os(root, rel)
        if not os.path.isdir(path):
            continue
        try:
            if not os.listdir(path):
                os.rmdir(path)
                continue
        except OSError:
            pass
        kept.append(rel)
    kept.reverse()
    if kept != state.created_dirs:
        state.created_dirs = kept
        try:
            write_state(root, state)
        except OSError as exc:
            _log.warning("Could not save the mod list after cleanup: %s", exc)


# ── Recovery ──


def rollback_journal(root: str, journal: Journal) -> bool:
    """Undo the steps of an interrupted change that were done. True when complete.

    A move whose source is gone and whose target exists was done; one whose
    source still exists was not.
    """
    complete = True
    for op in reversed(journal.ops):
        if op.kind == "mkdir":
            try:
                _undo(root, op)
            except OSError as exc:
                _log.warning("Could not remove %s: %s", op.dst, exc)
            continue
        src_there = os.path.lexists(to_os(root, op.src))
        dst_there = os.path.lexists(to_os(root, op.dst))
        if src_there and not dst_there:
            continue
        if not dst_there:
            complete = False
            _log.error("Mod recovery: %s and %s are both missing", op.src, op.dst)
            continue
        if src_there:
            complete = False
            _log.error("Mod recovery: %s and %s both exist", op.src, op.dst)
            continue
        try:
            _undo(root, op)
        except OSError as exc:
            complete = False
            _log.error("Mod recovery could not move %s back: %s", op.dst, exc)
    return complete


@dataclass(frozen=True)
class RecoveredChange:
    game_id: int
    root: str
    complete: bool


def recover_root(root: str) -> bool | None:
    """Finish or undo an interrupted change in one game folder.

    None when there was nothing to do, else whether the folder is consistent.
    A change whose state.json was already written is kept: only its journal
    and trash are removed.
    """
    journal = read_journal(root)
    if journal is None:
        return None
    try:
        state = read_state(root)
    except ModStateDamaged:
        state = None
    if state is not None and journal.change and state.change == journal.change:
        finish_change(root, journal.change)
        return True
    complete = rollback_journal(root, journal)
    if complete:
        remove_journal(root)
        trash = to_os(root, trash_rel(journal.change)) if journal.change else ""
        if trash and os.path.isdir(trash) and not any(_walk_files(trash)):
            shutil.rmtree(trash, ignore_errors=True)
    return complete


def _walk_files(folder: str) -> Iterable[str]:
    for current, _dirs, files in os.walk(folder):
        for name in files:
            yield os.path.join(current, name)


def recover_pending_changes(
    on_repaired: Callable[[RecoveredChange], None] | None = None,
) -> list[RecoveredChange]:
    """At start: undo each mod change that a crash or power loss stopped."""
    repaired: list[RecoveredChange] = []
    for pending in list_pending_changes():
        root = pending.root
        if not os.path.isdir(root):
            # A drive that is not mounted keeps its record for a later start.
            if not os.path.isdir(os.path.dirname(root)):
                continue
            remove_pending_change(root)
            continue
        try:
            result = recover_root(root)
        except ModStateDamaged as exc:
            _log.error("Mod recovery for %s: %s", root, exc)
            continue
        if result is None:
            remove_pending_change(root)
            continue
        if result:
            remove_pending_change(root)
        item = RecoveredChange(pending.game_id, root, result)
        repaired.append(item)
        if on_repaired is not None:
            on_repaired(item)
    return repaired


def change_mods(root: str, game_id: int, mods: Sequence[Mod]) -> ModState:
    """Make the game folder match the mod list `mods` and save it. Returns the state."""
    if read_journal(root) is not None and not recover_root(root):
        raise ModError(
            msg("tools.message.earlier_mod_change_of_game"),
            root,
        )
    state = read_state(root)
    plan = plan_change(DiskTree(root), state, mods)
    apply_plan(root, plan, game_id=game_id)
    return plan.state


# ── Adding mods: staging ──

PROGRAM_EXTENSIONS = (".exe", ".msi", ".bat", ".cmd", ".sh")
RENPY_FILE_EXTENSIONS = (".rpy", ".rpyc", ".rpym", ".rpymc", ".rpa")
RPGM_MV_FOLDERS = ("js", "img", "data", "audio")
# Readmes and notes are in many games and mods; their names say nothing.
DOC_EXTENSIONS = (".txt", ".md", ".pdf", ".url", ".nfo", ".rtf", ".doc", ".docx")
ROOT_SEARCH_DEPTH = 3
# A candidate root wins clearly when it scores at least this much...
CLEAR_MIN_SCORE = 0.5
# ...and this much more than the next candidate.
CLEAR_MARGIN = 0.25

CANCELLED = msg("tools.message.adding_mod_cancelled")
# Windows extended-length path prefix.
EXTENDED_PREFIX = "\\\\?\\"
NOT_DROP_IN = msg("tools.mods.this_looks_like_an_installer")


def delete_tree(path: str) -> None:
    """Delete a folder of mod files, best effort; leftovers are logged.

    Archive modes can leave folders without owner access and files marked
    read-only; both get write access first. Links are not followed.
    """
    if not path or os.path.islink(path) or not os.path.isdir(path):
        return
    safe = path
    if os.sep == "\\":
        # A tree with paths past 260 characters only goes in extended form.
        absolute = os.path.abspath(path)
        safe = (
            absolute
            if absolute.startswith(EXTENDED_PREFIX[:2])
            else EXTENDED_PREFIX + absolute
        )

    def make_writable(folder: str) -> None:
        try:
            mode = os.lstat(folder).st_mode
            if stat.S_ISDIR(mode) and (mode & stat.S_IRWXU) != stat.S_IRWXU:
                os.chmod(folder, stat.S_IMODE(mode) | stat.S_IRWXU)
        except OSError:
            pass

    make_writable(safe)
    for current, dirs, _files in os.walk(safe, followlinks=False):
        for name in dirs:
            make_writable(os.path.join(current, name))
    errors: list[str] = []

    def retry(func: Callable[[str], object], failed: str, _exc: BaseException) -> None:
        try:
            os.chmod(failed, stat.S_IWRITE | stat.S_IREAD)
            _ = func(failed)
        except OSError:
            errors.append(failed)

    shutil.rmtree(safe, onexc=retry)
    if errors:
        _log.warning(
            "Could not fully remove %s (%d leftovers, first: %s)",
            path,
            len(errors),
            errors[0],
        )


def staging_rel(staged_id: str) -> str:
    return join_rel(MODS_DIR, "staging", staged_id)


def new_mod_id() -> str:
    return uuid.uuid4().hex[:12]


def _valid_id(value: str) -> bool:
    return bool(value) and all(ch in "0123456789abcdef" for ch in value)


def staging_dir(root: str, staged_id: str) -> str:
    if not _valid_id(staged_id):
        raise ModError(msg("tools.message.mod_preview_not_valid_any_more_2"))
    return to_os(root, staging_rel(staged_id))


def discard_staged(root: str, staged_id: str) -> None:
    """Delete an extracted mod that was not added."""
    if not _valid_id(staged_id):
        return
    delete_tree(to_os(root, staging_rel(staged_id)))
    for rel in (join_rel(MODS_DIR, "staging"), MODS_DIR):
        try:
            os.rmdir(to_os(root, rel))
        except OSError:
            break


def discard_all_staged(root: str, keep: Iterable[str] = ()) -> None:
    """Delete staging folders left by an earlier session."""
    keep_set = set(keep)
    folder = to_os(root, join_rel(MODS_DIR, "staging"))
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        if name not in keep_set:
            discard_staged(root, name)


# ── Adding mods: root detection ──


@dataclass(frozen=True)
class RootCandidate:
    """A folder of the extracted mod (`root`) and the game folder it maps to."""

    root: str
    target: str
    score: float
    rule: str  # "names", "renpy" or "rpgm"


@dataclass
class RootDetection:
    candidates: list[RootCandidate]
    best: RootCandidate | None
    clear: bool
    not_drop_in: bool


def _entries(path: str) -> list[tuple[str, bool]]:
    try:
        with os.scandir(path) as scan:
            result: list[tuple[str, bool]] = []
            for entry in scan:
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    is_dir = False
                result.append((entry.name, is_dir))
            return sorted(result)
    except OSError:
        return []


def _staged_folders(staging: str, depth: int = ROOT_SEARCH_DEPTH) -> list[str]:
    """ "" and each folder down to `depth` levels, as POSIX paths."""
    result = [""]
    level = [""]
    for _ in range(depth):
        following: list[str] = []
        for rel in level:
            for name, is_dir in _entries(to_os(staging, rel)):
                if is_dir:
                    following.append(join_rel(rel, name))
        result.extend(following)
        level = following
    return result


def _game_names(game_root: str, rel: str) -> set[str]:
    names = {fold(name) for name, _is_dir in _entries(to_os(game_root, rel))}
    if not rel:
        names.discard(fold(MODS_DIR))
    return names


def _game_dir(game_root: str, name: str) -> str | None:
    """The game's spelling of a top-level folder, ignoring case."""
    for entry, is_dir in _entries(game_root):
        if is_dir and fold(entry) == fold(name):
            return entry
    return None


def _equivalent(deeper: RootCandidate, shallower: RootCandidate) -> bool:
    """True when both candidates put every file at the same game path."""
    if not shallower.root:
        tail = deeper.root
    elif fold(deeper.root).startswith(fold(shallower.root) + "/"):
        tail = deeper.root[len(shallower.root) + 1 :]
    else:
        return False
    return fold(deeper.target) == fold(join_rel(shallower.target, tail))


def detect_mod_root(staging: str, game_root: str) -> RootDetection:
    """Find the folder of the mod that matches the game folder."""
    root_names = _game_names(game_root, "")
    renpy_game = _game_dir(game_root, "game")
    www = _game_dir(game_root, "www")
    www_names: set[str] = _game_names(game_root, www) if www else set()
    candidates: list[RootCandidate] = []
    for rel in _staged_folders(staging):
        entries = [
            (name, is_dir)
            for name, is_dir in _entries(to_os(staging, rel))
            if is_dir or not fold(name).endswith(DOC_EXTENSIONS)
        ]
        if not entries:
            continue
        names = [fold(name) for name, _is_dir in entries]
        matched = sum(1 for name in names if name in root_names)
        candidates.append(RootCandidate(rel, "", matched / len(names), "names"))
        if renpy_game is not None:
            renpy_files = [
                name
                for name, is_dir in entries
                if not is_dir and fold(name).endswith(RENPY_FILE_EXTENSIONS)
            ]
            if renpy_files and all(
                (is_dir and fold(name) not in root_names)
                or (not is_dir and fold(name).endswith(RENPY_FILE_EXTENSIONS))
                for name, is_dir in entries
            ):
                candidates.append(RootCandidate(rel, renpy_game, 1.0, "renpy"))
        if www is not None and any(
            is_dir and fold(name) in RPGM_MV_FOLDERS for name, is_dir in entries
        ):
            www_matched = sum(1 for name in names if name in www_names)
            candidates.append(RootCandidate(rel, www, www_matched / len(names), "rpgm"))
    # A deeper folder that maps every file to the same place as a shallower
    # one is the same choice; keep the shallower one.
    distinct: list[RootCandidate] = []
    for candidate in sorted(
        candidates, key=lambda c: c.root.count("/") if c.root else -1
    ):
        if any(_equivalent(candidate, kept) for kept in distinct):
            continue
        distinct.append(candidate)
    ranked = sorted(
        (c for c in distinct if c.score > 0),
        key=lambda c: (-c.score, c.root.count("/") if c.root else -1, c.root),
    )
    best = ranked[0] if ranked else None
    clear = bool(
        best is not None
        and best.score >= CLEAR_MIN_SCORE
        and (len(ranked) == 1 or best.score - ranked[1].score >= CLEAR_MARGIN)
    )
    not_drop_in = best is None and _has_program(staging)
    return RootDetection(ranked, best, clear, not_drop_in)


def _has_program(staging: str) -> bool:
    entries = _entries(staging)
    folders = [name for name, is_dir in entries if is_dir]
    if len(entries) == 1 and folders:
        entries = _entries(os.path.join(staging, folders[0]))
    return any(
        not is_dir and fold(name).endswith(PROGRAM_EXTENSIONS)
        for name, is_dir in entries
    )


# ── Adding mods: preview ──


def staged_files(folder: str) -> list[str]:
    """POSIX paths of the files (and links) below `folder`."""
    result: list[str] = []
    for current, dirs, files in os.walk(folder):
        rel_dir = os.path.relpath(current, folder)
        rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
        for name in dirs:
            if os.path.islink(os.path.join(current, name)):
                result.append(join_rel(rel_dir, name))
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(current, d))]
        for name in files:
            result.append(join_rel(rel_dir, name))
    return sorted(result)


def _size_of(folder: str, files: Iterable[str]) -> int:
    total = 0
    for rel in files:
        try:
            total += os.lstat(to_os(folder, rel)).st_size
        except OSError:
            continue
    return total


@dataclass
class Preview:
    root: str
    target: str
    files: int
    new: int
    replaced: int
    shared: int
    shared_with: list[str]
    case_duplicates: list[str]
    compiled_warnings: list[str]
    size: int


def check_target(target: str) -> str:
    """A game-relative folder from the user, as a clean POSIX path."""
    parts = [
        part for part in target.replace("\\", "/").split("/") if part not in ("", ".")
    ]
    if any(part == ".." for part in parts) or (
        parts and fold(parts[0]) == fold(MODS_DIR)
    ):
        raise ModError(msg("tools.message.choose_folder_inside_game_folder"))
    if target.startswith(("/", "\\")) or (len(target) > 1 and target[1] == ":"):
        raise ModError(msg("tools.message.choose_folder_inside_game_folder"))
    return "/".join(parts)


def check_mod_root(staging: str, mod_root: str) -> str:
    rel = check_target(mod_root)
    if not os.path.isdir(to_os(staging, rel)) or os.path.islink(to_os(staging, rel)):
        raise ModError(msg("tools.message.chosen_mod_folder_not_in_mod"))
    return rel


def build_preview(
    game_root: str, staged_id: str, mod_root: str, target: str, state: ModState
) -> Preview:
    """Counts for the preview; nothing changes on disk."""
    staging = staging_dir(game_root, staged_id)
    mod_root = check_mod_root(staging, mod_root)
    target = check_target(target)
    folder = to_os(staging, mod_root)
    files = staged_files(folder)
    probe = Mod(id="preview", name="", target=target, files=files)
    tree = DiskTree(game_root)
    planner = _Planner(tree, ModState(), [], "preview")
    new = replaced = shared = 0
    shared_mods: dict[str, int] = {}
    compiled: list[str] = []
    mod_keys = {fold(path) for _rel, path in mod_paths(probe)}
    owners = winners([mod for mod in state.mods if mod.enabled])
    for _rel, path in mod_paths(probe):
        key = fold(path)
        owner = owners.get(key)
        if owner is not None:
            shared += 1
            shared_mods[owner.mod] = shared_mods.get(owner.mod, 0) + 1
        if key in state.originals:
            replaced += 1
        elif key in state.deployed:
            new += 1
        elif planner.existing_file(path) is not None:
            replaced += 1
        else:
            new += 1
        base, extension = os.path.splitext(key)
        if extension in (".rpyc", ".rpymc"):
            source_key = base + extension[:-1]
            if source_key not in mod_keys and (
                source_key in state.originals
                or planner.existing_file(path[:-1]) is not None
            ):
                compiled.append(path)
    names = {mod.id: mod.name for mod in state.mods}
    return Preview(
        root=mod_root,
        target=target,
        files=len(mod_keys),
        new=new,
        replaced=replaced,
        shared=shared,
        shared_with=[names.get(mod_id, mod_id) for mod_id in sorted(shared_mods)],
        case_duplicates=case_duplicates(probe),
        compiled_warnings=compiled,
        size=_size_of(folder, files),
    )


# ── Adding, removing and changing mods ──


def _ensure_ready(root: str) -> ModState:
    if read_journal(root) is not None and not recover_root(root):
        raise ModError(
            msg("tools.message.earlier_mod_change_of_game"),
            root,
        )
    return read_state(root)


def add_staged_mod(
    root: str,
    game_id: int,
    staged_id: str,
    *,
    mod_root: str,
    target: str,
    name: str,
    made_for: str,
    source: str,
    added_at: str,
    enable: bool = False,
    source_size: int = 0,
    source_sha256: str = "",
    recipe: RecipeRef | None = None,
) -> Mod:
    """Move the chosen folder of an extracted mod to `mods/<id>/` and list the mod.

    The mod is added last, turned off; with `enable` it is then turned on.
    No game file changes unless `enable` is set.
    """
    staging = staging_dir(root, staged_id)
    if not os.path.isdir(staging):
        raise ModError(msg("tools.message.mod_preview_not_valid_any_more"))
    mod_root = check_mod_root(staging, mod_root)
    target = check_target(target)
    detection = detect_mod_root(staging, root)
    if detection.not_drop_in:
        raise ModError(NOT_DROP_IN)
    state = _ensure_ready(root)
    folder = to_os(staging, mod_root)
    files = staged_files(folder)
    if not files:
        raise ModError(msg("tools.message.chosen_mod_folder_holds_no_files"))
    mod_id = staged_id
    destination = to_os(root, mod_files_rel(mod_id))
    if os.path.lexists(destination):
        raise ModError(msg("tools.message.mod_with_id_already_exists"))
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    os.rename(folder, destination)
    mod = Mod(
        id=mod_id,
        name=name.strip() or mod_id,
        enabled=False,
        made_for=made_for.strip(),
        source=source,
        target=target,
        files=files,
        size=_size_of(destination, files),
        added_at=added_at,
        source_size=source_size if source_sha256 else 0,
        source_sha256=source_sha256.lower(),
        source_root=mod_root if source_sha256 else "",
        recipe=recipe,
    )
    state.mods.append(mod)
    try:
        write_state(root, state)
    except OSError as exc:
        try:
            os.rename(destination, folder)
        except OSError:
            pass
        raise ModError(
            msg("tools.message.could_not_save_mod_list", reason=exc)
        ) from exc
    discard_staged(root, staged_id)
    if enable:
        _ = set_enabled(root, game_id, mod_id, True)
        mod.enabled = True
    return mod


def set_enabled(root: str, game_id: int, mod_id: str, enabled: bool) -> ModState:
    state = _ensure_ready(root)
    mods = [replace(mod) for mod in state.mods]
    target = next((mod for mod in mods if mod.id == mod_id), None)
    if target is None:
        raise ModError(msg("tools.message.mod_not_in_list"))
    target.enabled = enabled
    if enabled:
        # Turning a mod on ends its note from the last game update.
        target.note = None
        state.restore_set = [i for i in state.restore_set if i != mod_id]
    return _apply(root, game_id, state, mods)


def set_order(root: str, game_id: int, order: Sequence[str]) -> ModState:
    state = _ensure_ready(root)
    by_id = {mod.id: mod for mod in state.mods}
    if sorted(order) != sorted(by_id) or len(set(order)) != len(order):
        raise ModError(msg("tools.message.mod_list_changed"))
    mods = [replace(by_id[mod_id]) for mod_id in order]
    return _apply(root, game_id, state, mods)


def _apply(root: str, game_id: int, state: ModState, mods: list[Mod]) -> ModState:
    plan = plan_change(DiskTree(root), state, mods)
    apply_plan(root, plan, game_id=game_id)
    return plan.state


def update_details(
    root: str, mod_id: str, *, name: str | None = None, made_for: str | None = None
) -> Mod:
    state = _ensure_ready(root)
    mod = state.mod(mod_id)
    if mod is None:
        raise ModError(msg("tools.message.mod_not_in_list"))
    if name is not None:
        if not name.strip():
            raise ModError(msg("tools.mods.enter_a_name"))
        mod.name = name.strip()
    if made_for is not None:
        mod.made_for = made_for.strip()
    write_state(root, state)
    return mod


def mark_seen(root: str) -> None:
    state = _ensure_ready(root)
    if state.badge:
        state.badge = False
        write_state(root, state)


def remove_mod(root: str, game_id: int, mod_id: str) -> ModState:
    """Take a mod out of the game folder and delete its files.

    Mod files that are gone from the game folder are skipped, so a mod can
    always be removed; the game's own files are put back.
    """
    state = _ensure_ready(root)
    if state.mod(mod_id) is None:
        raise ModError(msg("tools.message.mod_not_in_list"))
    for key, entry in list(state.deployed.items()):
        if entry.mod == mod_id and not os.path.lexists(to_os(root, entry.path)):
            del state.deployed[key]
    state.restore_set = [i for i in state.restore_set if i != mod_id]
    mods = [replace(mod) for mod in state.mods if mod.id != mod_id]
    new_state = _apply(root, game_id, state, mods)
    files = to_os(root, mod_files_rel(mod_id))
    if os.path.lexists(files):
        trash = to_os(root, trash_rel(new_change_id()))
        try:
            os.makedirs(os.path.dirname(trash), exist_ok=True)
            os.rename(files, trash)
            delete_tree(trash)
        except OSError:
            delete_tree(files)
        try:
            os.rmdir(os.path.dirname(trash))
        except OSError:
            pass
    return new_state


# ── Interface payloads ──


def made_for_mismatch(made_for: object, folder_version: object) -> bool:
    """True when both versions are set and differ by version-order equality."""
    from core.versions import normalize_version, same_version

    if not normalize_version(made_for) or not normalize_version(folder_version):
        return False
    return not same_version(made_for, folder_version)


def follow_renamed_version(
    state: ModState, folder_version: object, full_version: object
) -> ModState:
    """`state` with the mods for the short text of `full_version` made for it.

    An update check can give an installed "0.6" its full text "0.6 Part 1"
    (`full_version`, the game's `f95_full_version`). A mod made for "0.6" is
    then no mod for another version. Only while `folder_version` is that
    version; the state file stays as it is.
    """
    from core.f95zone import short_f95_version
    from core.versions import same_version

    short = short_f95_version(full_version)
    if not short or not same_version(folder_version, full_version):
        return state
    version = str(folder_version).strip()
    return replace(
        state,
        mods=[
            replace(mod, made_for=version) if same_version(mod.made_for, short) else mod
            for mod in state.mods
        ],
    )


def mismatched_enabled_mods(
    root: str, new_version: object, full_version: object = ""
) -> list[dict[str, str]]:
    """Enabled mods in `root` whose Made for differs from `new_version`. Read-only.

    `full_version`: see `follow_renamed_version`.
    """
    if not root or not has_mod_state(root):
        return []
    try:
        state = read_state(root)
    except (ModError, OSError):
        return []
    return [
        {"id": mod.id, "name": mod.name, "made_for": mod.made_for.strip()}
        for mod in follow_renamed_version(state, new_version, full_version).mods
        if mod.enabled and made_for_mismatch(mod.made_for, new_version)
    ]


def shared_files(state: ModState) -> dict[str, dict[str, list[str]]]:
    """mod id -> {other mod id: game paths both give}."""
    owners: dict[str, list[tuple[str, str]]] = {}
    for mod in state.mods:
        for _rel, path in mod_paths(mod):
            owners.setdefault(fold(path), []).append((mod.id, path))
    result: dict[str, dict[str, list[str]]] = {}
    for entries in owners.values():
        if len(entries) < 2:
            continue
        for mod_id, path in entries:
            for other_id, _other_path in entries:
                if other_id != mod_id:
                    result.setdefault(mod_id, {}).setdefault(other_id, []).append(path)
    return result


SHARED_PATHS_SHOWN = 100


def mods_payload(state: ModState) -> list[dict[str, object]]:
    shares = shared_files(state)
    names = {mod.id: mod.name for mod in state.mods}
    result: list[dict[str, object]] = []
    for mod in state.mods:
        mod_shares = [
            {
                "id": other_id,
                "name": names.get(other_id, other_id),
                "count": len(paths),
                "paths": [
                    shown_path(path) for path in sorted(paths)[:SHARED_PATHS_SHOWN]
                ],
            }
            for other_id, paths in sorted(
                shares.get(mod.id, {}).items(),
                key=lambda item: [m.id for m in state.mods].index(item[0]),
            )
        ]
        result.append(
            {
                "id": mod.id,
                "name": mod.name,
                "enabled": mod.enabled,
                "made_for": mod.made_for,
                "source": mod.source,
                "target": mod.target,
                "file_count": len(mod_paths(mod)),
                "size": mod.size,
                "added_at": mod.added_at,
                "has_source_hash": bool(mod.source_sha256),
                "recipe": None
                if mod.recipe is None
                else {"id": mod.recipe.id, "name": mod.recipe.name},
                "added_by_hand": mod.added_by_hand,
                "note": None
                if mod.note is None
                else {
                    "from_version": mod.note.from_version,
                    "to_version": mod.note.to_version,
                    "changed": [shown_path(path) for path in mod.note.changed],
                },
                "shares": mod_shares,
            }
        )
    return result


def restore_changed(state: ModState) -> list[str]:
    """Names of the mods of the restore set that replace files the update changed."""
    return [
        mod.name
        for mod_id in state.restore_set
        if (mod := state.mod(mod_id)) is not None
        and mod.note is not None
        and mod.note.changed
    ]


def restore_warnings(
    state: ModState, folder_version: object
) -> list[dict[str, object]]:
    """Mods of the restore set that replace changed files or target another version."""
    wanted = set(state.restore_set)
    result: list[dict[str, object]] = []
    for mod in state.mods:
        if mod.id not in wanted:
            continue
        changed_files = bool(mod.note is not None and mod.note.changed)
        version_mismatch = made_for_mismatch(mod.made_for, folder_version)
        if not changed_files and not version_mismatch:
            continue
        result.append(
            {
                "id": mod.id,
                "name": mod.name,
                "changed_files": changed_files,
                "made_for": mod.made_for.strip() if version_mismatch else "",
            }
        )
    return result


def restore_after_update(root: str, game_id: int) -> ModState:
    """Turn on the mods that were on before the last update, in their order."""
    state = _ensure_ready(root)
    wanted = set(state.restore_set)
    if not wanted:
        raise ModError(msg("tools.message.no_mods_turned_off_by_update"))
    mods = [replace(mod) for mod in state.mods]
    for mod in mods:
        if mod.id in wanted:
            mod.enabled = True
            mod.note = None
    state.restore_set = []
    return _apply(root, game_id, state, mods)


def preview_payload(preview: Preview) -> dict[str, object]:
    return {
        "root": preview.root,
        "target": preview.target,
        "files": preview.files,
        "new": preview.new,
        "replaced": preview.replaced,
        "shared": preview.shared,
        "shared_with": list(preview.shared_with),
        "case_duplicates": list(preview.case_duplicates),
        "compiled_warnings": list(preview.compiled_warnings),
        "size": preview.size,
    }


def game_folders(game_root: str, depth: int = 2) -> list[str]:
    """Game folders a mod can target, as POSIX paths ("" is the game folder)."""
    result = [""]
    level = [""]
    for _ in range(depth):
        following: list[str] = []
        for rel in level:
            for name, is_dir in _entries(to_os(game_root, rel)):
                if is_dir and not (not rel and fold(name) == fold(MODS_DIR)):
                    following.append(join_rel(rel, name))
        result.extend(following)
        level = following
    return result


def staged_folder_list(game_root: str, staged_id: str) -> list[str]:
    return _staged_folders(staging_dir(game_root, staged_id))


# ── Game updates (called by the archive install) ──


@dataclass
class UpdateCarry:
    """The mods of a game whose update replaces their folder.

    `turn_off_for_update()` makes it after it turned every mod off in the
    previous install. The install then moves the mods into the new version,
    or turns the same mods on again when the update stops.
    """

    root: str
    game_id: int
    # The mods that were on, in list order.
    enabled: list[str]
    # Mod id -> game paths it replaced in the previous install.
    replaced: dict[str, list[str]]
    mod_count: int
    # The restore set before the update, put back when the update stops.
    previous_restore: list[str] = field(default_factory=list)
    # Mod id -> replaced game paths that the new version changed.
    changed: dict[str, list[str]] = field(default_factory=dict)


def has_mod_state(root: str) -> bool:
    return os.path.isfile(os.path.join(mods_dir(root), STATE_FILE))


def turn_off_for_update(root: str, game_id: int) -> UpdateCarry | None:
    """Turn every mod off before an update reads the previous install.

    None when the folder has no mods. The new state keeps the mods that were
    on as the restore set, so they can be turned on again if wLib stops
    before the update finishes.
    """
    if not has_mod_state(root):
        return None
    state = _ensure_ready(root)
    if not state.mods:
        return None
    enabled = [mod.id for mod in state.mods if mod.enabled]
    replaced: dict[str, list[str]] = {}
    for key, item in state.deployed.items():
        if key in state.originals:
            replaced.setdefault(item.mod, []).append(item.path)
    carry = UpdateCarry(
        root=root,
        game_id=game_id,
        enabled=enabled,
        replaced={mod_id: sorted(paths) for mod_id, paths in replaced.items()},
        mod_count=len(state.mods),
        previous_restore=list(state.restore_set),
    )
    if enabled or state.deployed or state.originals:
        if enabled:
            state.restore_set = list(enabled)
        mods = [replace(mod, enabled=False) for mod in state.mods]
        _ = _apply(root, game_id, state, mods)
    return carry


def _find_file(root: str, rel: str) -> str | None:
    """The file at `rel` below `root`, with any letter case, or None."""
    current = root
    for part in [part for part in rel.split("/") if part]:
        try:
            names = os.listdir(current)
        except OSError:
            return None
        match = next((name for name in names if name == part), None) or next(
            (name for name in names if fold(name) == fold(part)), None
        )
        if match is None:
            return None
        current = os.path.join(current, match)
    return current if os.path.isfile(current) else None


def _same_file_content(a: str, b: str, check: Callable[[], None] | None) -> bool:
    import hashlib

    if os.path.getsize(a) != os.path.getsize(b):
        return False
    digests: list[bytes] = []
    for path in (a, b):
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            while chunk := handle.read(1 << 20):
                if check is not None:
                    check()
                digest.update(chunk)
        digests.append(digest.digest())
    return digests[0] == digests[1]


def changed_mod_files(
    carry: UpdateCarry, new_root: str, *, check: Callable[[], None] | None = None
) -> dict[str, list[str]]:
    """For each mod that was on: the game files it replaced that the new version changed.

    Compares the previous install's own file with the new version's file
    (size, then SHA-256). A file that the new version no longer has counts as
    changed. `check` runs between reads and may raise to stop.
    """
    changed: dict[str, list[str]] = {}
    for mod_id in carry.enabled:
        for path in carry.replaced.get(mod_id, []):
            old = to_os(carry.root, path)
            if not os.path.isfile(old):
                continue
            new = _find_file(new_root, path)
            try:
                same = new is not None and _same_file_content(old, new, check)
            except OSError:
                same = False
            if not same:
                changed.setdefault(mod_id, []).append(path)
    return changed


def move_mods_folder(src_root: str, dst_root: str) -> None:
    """Move `.wlib-mods` from one game folder to another.

    A rename on the same drive, else a copy to a temporary name, a rename,
    then a delete of the source. A failed copy leaves the source as it was.
    """
    src = mods_dir(src_root)
    dst = mods_dir(dst_root)
    if os.path.lexists(dst):
        raise ModError(msg("tools.message.already_exists", folder=dst), dst)
    try:
        _rename(src, dst)
        return
    except OSError:
        pass
    partial = f"{dst}-partial"
    try:
        if os.path.lexists(partial):
            delete_tree(partial)
        _ = shutil.copytree(src, partial, symlinks=True)
        _rename(partial, dst)
    except OSError as exc:
        delete_tree(partial)
        raise ModError(_describe(exc, src), src) from exc
    delete_tree(src)


def copy_mods_folder(src_root: str, dst_root: str) -> None:
    """Copy `.wlib-mods` from one game folder to another, leaving the source intact.

    Copies to a temporary name then renames into place. A failed copy leaves
    the source untouched and removes the partial destination.
    """
    src = mods_dir(src_root)
    dst = mods_dir(dst_root)
    if os.path.lexists(dst):
        raise ModError(msg("tools.message.already_exists", folder=dst), dst)
    partial = f"{dst}-partial"
    try:
        if os.path.lexists(partial):
            delete_tree(partial)
        _ = shutil.copytree(src, partial, symlinks=True)
        _rename(partial, dst)
    except OSError as exc:
        delete_tree(partial)
        raise ModError(_describe(exc, src), src) from exc


def finish_update(
    root: str, carry: UpdateCarry, *, from_version: str, to_version: str
) -> ModState:
    """Write the new version's mod state: all mods off, notes, the restore set, the badge."""
    state = read_state(root)
    enabled = set(carry.enabled)
    for mod in state.mods:
        mod.enabled = False
        if mod.id in enabled:
            mod.note = UpdateNote(
                from_version, to_version, list(carry.changed.get(mod.id, []))
            )
    state.deployed = {}
    state.originals = {}
    state.created_dirs = []
    if carry.enabled:
        state.restore_set = [mod.id for mod in state.mods if mod.id in enabled]
        state.badge = True
    else:
        state.restore_set = list(carry.previous_restore)
    state.change = new_change_id()
    write_state(root, state)
    return state


def undo_update(carry: UpdateCarry, root: str | None = None) -> None:
    """The update stopped: turn the same mods on again in the previous install."""
    if not carry.enabled:
        return
    folder = root or carry.root
    state = _ensure_ready(folder)
    enabled = set(carry.enabled)
    mods = [replace(mod, enabled=mod.id in enabled) for mod in state.mods]
    state.restore_set = list(carry.previous_restore)
    _ = _apply(folder, carry.game_id, state, mods)


def carried_mod_name(from_version: str) -> str:
    return f"Added files from {from_version.strip() or 'the previous version'}"  # i18n-ignore: saved as the name of the mod


def add_carried_mod(
    root: str,
    source_root: str,
    files: Sequence[str],
    *,
    from_version: str,
    to_version: str,
    added_at: str,
) -> Mod | None:
    """Copy files that the user added to the previous version into a new mod.

    `files` are POSIX paths below `source_root`. The mod goes last in the list
    of `root`, turned off, and joins the restore set of the update. A file that
    the new version has with the same content is left out; None when no file is
    left. Raises ModError after it removed a partial copy.
    """
    tree = _Planner(DiskTree(root), ModState(), [], "carry")
    # With the old version kept, its mods are on again, and one of them can
    # cover an added file.
    covered: dict[str, str] = {}
    if has_mod_state(source_root):
        covered = read_state(source_root).originals
    sources: dict[str, str] = {}
    changed: list[str] = []
    mod_id = new_mod_id()
    staging = staging_dir(root, mod_id)
    destination = to_os(root, mod_files_rel(mod_id))
    try:
        for rel in files:
            original = covered.get(fold(rel))
            source = to_os(
                source_root, join_rel(originals_rel(), original) if original else rel
            )
            existing = tree.existing_file(rel)
            if existing is not None:
                if _same_file_content(source, to_os(root, existing), None):
                    continue
                changed.append(existing)
            sources[rel] = source
        if not sources:
            return None
        size = sum(os.path.getsize(source) for source in sources.values())
        if shutil.disk_usage(root).free < size:
            raise ModError(msg("tools.message.there_not_enough_free_space"))
        for rel, source in sources.items():
            target = to_os(staging, rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            _ = shutil.copy2(source, target, follow_symlinks=False)
        state = _ensure_ready(root)
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        _rename(staging, destination)
        mod = Mod(
            id=mod_id,
            name=carried_mod_name(from_version),
            made_for=from_version.strip(),
            files=sorted(sources),
            size=size,
            added_at=added_at,
            note=UpdateNote(from_version, to_version, changed),
            added_by_hand=True,
        )
        state.mods.append(mod)
        state.restore_set.append(mod_id)
        state.badge = True
        write_state(root, state)
    except (OSError, ValueError, ModError) as exc:
        delete_tree(destination)
        discard_staged(root, mod_id)
        for rel in (join_rel(MODS_DIR, "mods"), MODS_DIR):
            try:
                os.rmdir(to_os(root, rel))
            except OSError:
                break
        if isinstance(exc, ModError):
            raise
        reason = exc.strerror if isinstance(exc, OSError) else ""
        raise ModError(msg_join((reason or exc, "."), "")) from exc
    discard_staged(root, mod_id)
    return mod

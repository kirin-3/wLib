# SPDX-License-Identifier: GPL-3.0-or-later
"""Device-local RPG Maker MV/MZ plugin shelf and per-game added plugin records.

Layout under `<data>/rpgm-plugins/`:
  shelf.json
  files/<sha256>.js

One module lock guards each read-change-write, and writes use a temporary file,
`fsync` and `os.replace`. Records are keyed by `games.sync_uid` (never row id),
and records for games no longer in the library are dropped at the next write.
A damaged file or newer `format` makes the shelf unavailable without
overwriting it.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import threading
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

from core.game_tools import GameToolError, create_temp_file
from core.host_platform import get_rpgm_plugins_dir
from core.messages import msg

SHELF_FORMAT = 1
SHELF_FILENAME = "shelf.json"
FILES_SUBDIR = "files"
MAX_SHELF_BYTES = 16 * 1024 * 1024
MAX_PLUGIN_FILE_BYTES = 8 * 1024 * 1024

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_READ_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_BINARY", 0)
)
_LOCK = threading.RLock()


class ShelfError(GameToolError):
    """A plugin shelf operation failed; the message is safe for the UI."""


class ShelfUnavailableError(ShelfError):
    """`shelf.json` is damaged or uses a newer format; never overwrite it."""


class ShelfConflictError(ShelfError):
    """A shelf plugin with the same name already holds different bytes."""

    def __init__(self, existing: ShelfPlugin) -> None:
        super().__init__(
            msg(
                "tools.message.plugin_shelf_already_has_different_copy",
                name=existing.name,
            )
        )
        self.existing: ShelfPlugin = existing


@dataclass(frozen=True)
class ShelfPlugin:
    name: str
    sha256: str
    size: int
    description: str
    targets: tuple[str, ...]
    added_at: str

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "sha256": self.sha256,
            "size": self.size,
            "description": self.description,
            "targets": list(self.targets),
            "added_at": self.added_at,
        }


@dataclass(frozen=True)
class GamePluginRecord:
    name: str
    sha256: str
    wrote_file: bool
    entry: dict[str, object]

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "sha256": self.sha256,
            "wrote_file": self.wrote_file,
            "entry": dict(self.entry),
        }


@dataclass
class ShelfData:
    plugins: list[ShelfPlugin]
    games: dict[str, list[GamePluginRecord]]


def _dir(shelf_dir: str | None) -> str:
    return get_rpgm_plugins_dir() if shelf_dir is None else shelf_dir


def _shelf_path(root: str) -> str:
    return os.path.join(root, SHELF_FILENAME)


def _files_dir(root: str) -> str:
    return os.path.join(root, FILES_SUBDIR)


def _file_path(root: str, sha256: str) -> str:
    if not _SHA256_RE.match(sha256):
        raise ShelfError(msg("internal.rpgm_plugin_shelf.invalid_plugin_file_hash"))
    return os.path.join(_files_dir(root), f"{sha256}.js")


def _read_regular_file(path: str, limit: int, label: str) -> bytes | None:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ShelfUnavailableError(
            msg("tools.message.cannot_read", name=label, reason=exc.strerror or exc)
        ) from exc
    if stat.S_ISLNK(info.st_mode):
        raise ShelfUnavailableError(msg("tools.message.symbolic_link", name=label))
    if not stat.S_ISREG(info.st_mode):
        raise ShelfUnavailableError(msg("tools.message.not_regular_file", name=label))
    if info.st_size > limit:
        raise ShelfUnavailableError(msg("tools.message.too_large_to_read", name=label))
    try:
        fd = os.open(path, _READ_FLAGS)
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise ShelfUnavailableError(
                    msg("tools.message.not_regular_file", name=label)
                )
            data = handle.read(limit + 1)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ShelfUnavailableError(
            msg("tools.message.cannot_read", name=label, reason=exc.strerror or exc)
        ) from exc
    if len(data) > limit:
        raise ShelfUnavailableError(msg("tools.message.too_large_to_read", name=label))
    return data


def _write_atomic(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, temporary = create_temp_file(path)
    try:
        with os.fdopen(fd, "wb") as handle:
            _ = handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = ""
    finally:
        if temporary:
            try:
                os.remove(temporary)
            except FileNotFoundError:
                pass


def _parse_entry_dict(raw: object) -> dict[str, object]:
    if not isinstance(raw, dict):
        raise ShelfUnavailableError(msg("tools.message.plugin_shelf_file_damaged_2"))
    raw_map = cast(dict[object, object], raw)
    name = raw_map.get("name")
    status = raw_map.get("status")
    description = raw_map.get("description", "")
    parameters = raw_map.get("parameters", {})
    if not isinstance(name, str) or not name:
        raise ShelfUnavailableError(msg("tools.message.plugin_shelf_file_damaged_2"))
    if type(status) is not bool:
        raise ShelfUnavailableError(msg("tools.message.plugin_shelf_file_damaged_2"))
    if not isinstance(description, str):
        raise ShelfUnavailableError(msg("tools.message.plugin_shelf_file_damaged_2"))
    if not isinstance(parameters, dict):
        raise ShelfUnavailableError(msg("tools.message.plugin_shelf_file_damaged_2"))
    params_map = cast(dict[object, object], parameters)
    return {
        "name": name,
        "status": status,
        "description": description,
        "parameters": {str(k): v for k, v in params_map.items()},
    }


def _parse_shelf_plugin(raw: object) -> ShelfPlugin:
    if not isinstance(raw, dict):
        raise ShelfUnavailableError(msg("tools.message.plugin_shelf_file_damaged_2"))
    item = cast(dict[object, object], raw)
    name = item.get("name")
    sha256 = item.get("sha256")
    size = item.get("size")
    description = item.get("description", "")
    targets = item.get("targets", [])
    added_at = item.get("added_at", "")
    if not isinstance(name, str) or not name:
        raise ShelfUnavailableError(msg("tools.message.plugin_shelf_file_damaged_2"))
    if not isinstance(sha256, str) or not _SHA256_RE.match(sha256):
        raise ShelfUnavailableError(msg("tools.message.plugin_shelf_file_damaged_2"))
    if type(size) is not int or size < 0:
        raise ShelfUnavailableError(msg("tools.message.plugin_shelf_file_damaged_2"))
    if not isinstance(description, str) or not isinstance(added_at, str):
        raise ShelfUnavailableError(msg("tools.message.plugin_shelf_file_damaged_2"))
    if not isinstance(targets, list):
        raise ShelfUnavailableError(msg("tools.message.plugin_shelf_file_damaged_2"))
    target_list = cast(list[object], targets)
    parsed_targets: list[str] = []
    for target in target_list:
        if not isinstance(target, str):
            raise ShelfUnavailableError(
                msg("tools.message.plugin_shelf_file_damaged_2")
            )
        parsed_targets.append(target)
    return ShelfPlugin(
        name=name,
        sha256=sha256,
        size=size,
        description=description,
        targets=tuple(parsed_targets),
        added_at=added_at,
    )


def _parse_game_record(raw: object) -> GamePluginRecord:
    if not isinstance(raw, dict):
        raise ShelfUnavailableError(msg("tools.message.plugin_shelf_file_damaged_2"))
    item = cast(dict[object, object], raw)
    name = item.get("name")
    sha256 = item.get("sha256")
    wrote_file = item.get("wrote_file")
    entry = _parse_entry_dict(item.get("entry"))
    if not isinstance(name, str) or not name:
        raise ShelfUnavailableError(msg("tools.message.plugin_shelf_file_damaged_2"))
    if not isinstance(sha256, str) or not _SHA256_RE.match(sha256):
        raise ShelfUnavailableError(msg("tools.message.plugin_shelf_file_damaged_2"))
    if type(wrote_file) is not bool:
        raise ShelfUnavailableError(msg("tools.message.plugin_shelf_file_damaged_2"))
    return GamePluginRecord(
        name=name,
        sha256=sha256,
        wrote_file=wrote_file,
        entry=entry,
    )


def _read_shelf_unlocked(root: str) -> ShelfData:
    path = _shelf_path(root)
    raw = _read_regular_file(path, MAX_SHELF_BYTES, msg("tools.message.plugin_shelf"))
    if raw is None:
        return ShelfData(plugins=[], games={})
    try:
        decoded = cast(object, json.loads(raw.decode("utf-8")))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ShelfUnavailableError(
            msg("tools.message.plugin_shelf_file_damaged")
        ) from exc
    if not isinstance(decoded, dict):
        raise ShelfUnavailableError(msg("tools.message.plugin_shelf_file_damaged"))
    obj = cast(dict[object, object], decoded)
    fmt = obj.get("format")
    if type(fmt) is not int:
        raise ShelfUnavailableError(
            msg("tools.message.plugin_shelf_file_has_unknown_format")
        )
    if fmt > SHELF_FORMAT:
        raise ShelfUnavailableError(
            msg("tools.message.plugin_shelf_uses_newer_format_version", format=fmt)
        )
    if fmt != SHELF_FORMAT:
        raise ShelfUnavailableError(
            msg("tools.message.plugin_shelf_uses_unsupported_format", format=fmt)
        )
    raw_plugins = obj.get("plugins")
    raw_games = obj.get("games")
    if not isinstance(raw_plugins, list) or not isinstance(raw_games, dict):
        raise ShelfUnavailableError(msg("tools.message.plugin_shelf_file_damaged"))
    plugins_list = cast(list[object], raw_plugins)
    games_map = cast(dict[object, object], raw_games)

    plugins = [_parse_shelf_plugin(item) for item in plugins_list]
    games: dict[str, list[GamePluginRecord]] = {}
    for uid, raw_records in games_map.items():
        if not isinstance(uid, str) or not uid or not isinstance(raw_records, list):
            raise ShelfUnavailableError(msg("tools.message.plugin_shelf_file_damaged"))
        record_list = cast(list[object], raw_records)
        games[uid] = [_parse_game_record(rec) for rec in record_list]
    return ShelfData(plugins=plugins, games=games)


def _prune_games_inplace(
    data: ShelfData,
    live_sync_uids: Collection[str] | None,
    keep_uid: str = "",
) -> None:
    if live_sync_uids is None:
        return
    allowed = set(live_sync_uids)
    if keep_uid:
        allowed.add(keep_uid)
    for uid in list(data.games):
        if uid not in allowed:
            del data.games[uid]


def _serialize_shelf(data: ShelfData) -> bytes:
    payload: dict[str, object] = {
        "format": SHELF_FORMAT,
        "plugins": [plugin.to_dict() for plugin in data.plugins],
        "games": {
            uid: [record.to_dict() for record in records]
            for uid, records in data.games.items()
            if records
        },
    }
    return (json.dumps(payload, indent=2) + "\n").encode("ascii")


def _cleanup_unused_files(root: str, used_hashes: set[str]) -> None:
    files_dir = _files_dir(root)
    try:
        names = os.listdir(files_dir)
    except OSError:
        return
    for name in names:
        if not name.endswith(".js"):
            continue
        stem = name[:-3]
        if not _SHA256_RE.match(stem) or stem in used_hashes:
            continue
        path = os.path.join(files_dir, name)
        try:
            if not os.path.islink(path) and os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass


def _write_shelf_unlocked(
    root: str,
    data: ShelfData,
    *,
    live_sync_uids: Collection[str] | None = None,
    keep_uid: str = "",
) -> None:
    _prune_games_inplace(data, live_sync_uids, keep_uid=keep_uid)
    _write_atomic(_shelf_path(root), _serialize_shelf(data))
    _cleanup_unused_files(root, {plugin.sha256 for plugin in data.plugins})


def load_shelf(shelf_dir: str | None = None) -> ShelfData:
    """Read the plugin shelf; raises ShelfUnavailableError when damaged or newer."""
    root = _dir(shelf_dir)
    with _LOCK:
        return _read_shelf_unlocked(root)


def shelf_status(shelf_dir: str | None = None) -> dict[str, object]:
    """Return `{available, reason, plugins}` for bridge responses."""
    try:
        data = load_shelf(shelf_dir)
    except ShelfUnavailableError as exc:
        return {"available": False, "reason": str(exc), "plugins": []}
    return {
        "available": True,
        "reason": "",
        "plugins": [plugin.to_dict() for plugin in data.plugins],
    }


def get_shelf_plugin(name: str, shelf_dir: str | None = None) -> ShelfPlugin | None:
    """Find a shelf plugin by name (letter case ignored), or None."""
    folded = name.casefold()
    data = load_shelf(shelf_dir)
    for plugin in data.plugins:
        if plugin.name.casefold() == folded:
            return plugin
    return None


def read_shelf_file_by_hash(sha256: str, shelf_dir: str | None = None) -> bytes | None:
    """Read `files/<sha256>.js` and verify its SHA-256, or return None if missing/mismatched."""
    if not _SHA256_RE.match(sha256):
        return None
    root = _dir(shelf_dir)
    path = _file_path(root, sha256)
    try:
        data = _read_regular_file(
            path, MAX_PLUGIN_FILE_BYTES, msg("tools.message.shelf_plugin_file")
        )
    except ShelfUnavailableError:
        return None
    if data is None:
        return None
    if hashlib.sha256(data).hexdigest() != sha256:
        return None
    return data


def read_shelf_file(
    name: str, shelf_dir: str | None = None
) -> tuple[ShelfPlugin, bytes]:
    """Read a shelf plugin's metadata and verified bytes; raises ShelfError."""
    root = _dir(shelf_dir)
    with _LOCK:
        data = _read_shelf_unlocked(root)
        folded = name.casefold()
        found = next(
            (plugin for plugin in data.plugins if plugin.name.casefold() == folded),
            None,
        )
        if found is None:
            raise ShelfError(msg("tools.message.not_on_plugin_shelf", name=name))
        content = read_shelf_file_by_hash(found.sha256, root)
        if content is None:
            raise ShelfError(
                msg("tools.message.shelf_copy_of_missing_or_damaged", name=found.name)
            )
        return found, content


def put_shelf_plugin(
    name: str,
    content: bytes,
    *,
    description: str = "",
    targets: Sequence[str] = (),
    replace: bool = False,
    shelf_dir: str | None = None,
    live_sync_uids: Collection[str] | None = None,
) -> ShelfPlugin:
    """Store one plugin copy on the shelf, replacing same-name content only if `replace=True`."""
    root = _dir(shelf_dir)
    sha256 = hashlib.sha256(content).hexdigest()
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with _LOCK:
        data = _read_shelf_unlocked(root)
        folded = name.casefold()
        existing_idx: int | None = None
        for idx, item in enumerate(data.plugins):
            if item.name.casefold() == folded:
                existing_idx = idx
                break
        if existing_idx is not None:
            existing = data.plugins[existing_idx]
            if existing.sha256 != sha256 and not replace:
                raise ShelfConflictError(existing)
            added_at = existing.added_at if existing.sha256 == sha256 else now
            plugin = ShelfPlugin(
                name=name,
                sha256=sha256,
                size=len(content),
                description=description,
                targets=tuple(targets),
                added_at=added_at,
            )
            data.plugins[existing_idx] = plugin
        else:
            plugin = ShelfPlugin(
                name=name,
                sha256=sha256,
                size=len(content),
                description=description,
                targets=tuple(targets),
                added_at=now,
            )
            data.plugins.append(plugin)

        file_path = _file_path(root, sha256)
        existing_bytes = read_shelf_file_by_hash(sha256, root)
        wrote_new_file = False
        if existing_bytes is None:
            _write_atomic(file_path, content)
            wrote_new_file = True
        try:
            _write_shelf_unlocked(root, data, live_sync_uids=live_sync_uids)
        except Exception:
            if wrote_new_file:
                try:
                    os.remove(file_path)
                except OSError:
                    pass
            raise
        return plugin


def delete_shelf_plugin(
    name: str,
    *,
    shelf_dir: str | None = None,
    live_sync_uids: Collection[str] | None = None,
) -> bool:
    """Delete one plugin from the shelf and clean up unused hash files. Never touches games."""
    root = _dir(shelf_dir)
    with _LOCK:
        data = _read_shelf_unlocked(root)
        folded = name.casefold()
        kept = [p for p in data.plugins if p.name.casefold() != folded]
        if len(kept) == len(data.plugins):
            return False
        data.plugins = kept
        _write_shelf_unlocked(root, data, live_sync_uids=live_sync_uids)
        return True


def get_game_records(
    sync_uid: str, shelf_dir: str | None = None
) -> list[GamePluginRecord]:
    """Return the recorded added plugins for `sync_uid`."""
    if not sync_uid:
        return []
    data = load_shelf(shelf_dir)
    return list(data.games.get(sync_uid, ()))


def save_game_record(
    sync_uid: str,
    record: GamePluginRecord,
    *,
    shelf_dir: str | None = None,
    live_sync_uids: Collection[str] | None = None,
) -> None:
    """Insert or update one added-plugin record for `sync_uid`."""
    if not sync_uid:
        raise ShelfError(msg("internal.rpgm_plugin_shelf.game_has_no_sync_uid"))
    root = _dir(shelf_dir)
    with _LOCK:
        data = _read_shelf_unlocked(root)
        records = list(data.games.get(sync_uid, ()))
        folded = record.name.casefold()
        replaced = False
        for idx, existing in enumerate(records):
            if existing.name.casefold() == folded:
                records[idx] = record
                replaced = True
                break
        if not replaced:
            records.append(record)
        data.games[sync_uid] = records
        _write_shelf_unlocked(
            root, data, live_sync_uids=live_sync_uids, keep_uid=sync_uid
        )


def remove_game_record(
    sync_uid: str,
    name: str,
    *,
    shelf_dir: str | None = None,
    live_sync_uids: Collection[str] | None = None,
) -> bool:
    """Remove one added-plugin record for `sync_uid`."""
    if not sync_uid:
        return False
    root = _dir(shelf_dir)
    with _LOCK:
        data = _read_shelf_unlocked(root)
        records = data.games.get(sync_uid)
        if not records:
            return False
        folded = name.casefold()
        kept = [r for r in records if r.name.casefold() != folded]
        if len(kept) == len(records):
            return False
        if kept:
            data.games[sync_uid] = kept
        else:
            del data.games[sync_uid]
        _write_shelf_unlocked(root, data, live_sync_uids=live_sync_uids)
        return True


def dismiss_game_records(
    sync_uid: str,
    names: Collection[str] | None = None,
    *,
    shelf_dir: str | None = None,
    live_sync_uids: Collection[str] | None = None,
) -> int:
    """Drop recorded plugins for `sync_uid` (all, or only `names`). Keeps the shelf."""
    if not sync_uid:
        return 0
    root = _dir(shelf_dir)
    with _LOCK:
        data = _read_shelf_unlocked(root)
        records = data.games.get(sync_uid)
        if not records:
            return 0
        if names is None:
            removed = len(records)
            del data.games[sync_uid]
        else:
            drop = {n.casefold() for n in names}
            kept = [r for r in records if r.name.casefold() not in drop]
            removed = len(records) - len(kept)
            if removed == 0:
                return 0
            if kept:
                data.games[sync_uid] = kept
            else:
                del data.games[sync_uid]
        _write_shelf_unlocked(root, data, live_sync_uids=live_sync_uids)
        return removed


def update_game_entries(
    sync_uid: str,
    entries_by_folded_name: Mapping[str, dict[str, object]],
    *,
    shelf_dir: str | None = None,
    live_sync_uids: Collection[str] | None = None,
) -> int:
    """Update the saved `entry` on existing records for `sync_uid`. No-op if none match."""
    if not sync_uid or not entries_by_folded_name:
        return 0
    root = _dir(shelf_dir)
    with _LOCK:
        data = _read_shelf_unlocked(root)
        records = data.games.get(sync_uid)
        if not records:
            return 0
        updated = 0
        new_records: list[GamePluginRecord] = []
        for rec in records:
            replacement = entries_by_folded_name.get(rec.name.casefold())
            if replacement is not None:
                parsed = _parse_entry_dict(replacement)
                new_records.append(
                    GamePluginRecord(
                        name=rec.name,
                        sha256=rec.sha256,
                        wrote_file=rec.wrote_file,
                        entry=parsed,
                    )
                )
                updated += 1
            else:
                new_records.append(rec)
        if updated == 0:
            return 0
        data.games[sync_uid] = new_records
        _write_shelf_unlocked(
            root, data, live_sync_uids=live_sync_uids, keep_uid=sync_uid
        )
        return updated

# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes the paths that wLib stores follow the data folder.

The library remembers the folder that its paths belong to, in the device-local
setting `data_folder_root` (never exported or synced). When the library opens
in another folder, after a move or after a copy by hand, every stored path
inside the old folder gets the same place in the new one. All database changes
and the new root are one transaction, so a crash leaves either all old paths,
which the next start changes, or all new ones.

The change looks at every text column and setting instead of a list of path
columns, so a new one is not forgotten. Only text that the user typed as a
command or note is left alone.
"""

from __future__ import annotations

import json
import ntpath
import os
import posixpath
import sqlite3
from collections.abc import Callable
from typing import cast

from core.data_folder import new_token, write_text_atomic
from core.host_platform import is_windows

ROOT_SETTING = "data_folder_root"
SYNC_TIME_SETTING = "sync_local_modified_at"

# What the user typed. Changing part of it could change what it does.
USER_TEXT_COLUMNS = frozenset(
    {
        ("games", "command_line_args"),
        ("games", "pre_launch_command"),
        ("games", "post_exit_command"),
        ("games", "gamescope_args"),
        ("games", "progress"),
        ("companion_tools", "arguments"),
    }
)
# Random IDs that rows of another table refer to, never a path.
IDENTITY_COLUMNS = frozenset(
    {("removed_games", "uid"), ("removed_play_sessions", "uid")}
)
USER_TEXT_SETTINGS = frozenset(
    {"pre_launch_command", "post_exit_command", "gamescope_args", ROOT_SETTING}
)
# Files in the data folder that hold absolute paths of games. A game can be
# installed in the Wine prefix, which is in the data folder.
PATH_FILES = ("storage-roots.json", "game-file-jobs.json")


def is_foreign_root(root: str, *, windows: bool | None = None) -> bool:
    """True for a folder of the other operating system: a data folder on a
    drive that both use. Its paths mean nothing here."""
    on_windows = is_windows() if windows is None else windows
    if on_windows:
        return not ntpath.splitdrive(root)[0]
    return not posixpath.isabs(root)


class PathMover:
    """Rewrites paths from inside `old` to the same place inside `new`."""

    def __init__(self, old: str, new: str) -> None:
        self._new: str = new
        # Paths are stored as typed or with links resolved.
        self._roots: list[str] = list(
            dict.fromkeys((os.path.normpath(old), os.path.realpath(old)))
        )
        needles: set[str] = set()
        home = os.path.expanduser("~")
        for root in list(self._roots):
            texts = [root]
            if root.startswith(home.rstrip(os.sep) + os.sep):
                texts.append("~" + root[len(home.rstrip(os.sep)) :])
            for text in texts:
                needles.add(os.path.normcase(text))
                for ascii_only in (True, False):
                    escaped = json.dumps(text, ensure_ascii=ascii_only)[1:-1]
                    needles.add(os.path.normcase(escaped))
        self._needles: tuple[str, ...] = tuple(needles)

    def path(self, value: str) -> str | None:
        """The new path, or None when `value` is not a path in the old folder."""
        text = value.strip()
        if not text or "://" in text:
            return None
        if text.startswith("~"):
            text = os.path.expanduser(text)
        if not os.path.isabs(text):
            return None
        clean = os.path.normpath(text)
        key = os.path.normcase(clean)
        for root in self._roots:
            root_key = os.path.normcase(root)
            if key == root_key:
                return self._new
            if key.startswith(root_key.rstrip(os.sep) + os.sep):
                return os.path.join(self._new, os.path.relpath(clean, root))
        return None

    def value(self, value: object) -> object:
        """`value` with every path in it changed, also inside lists and objects."""
        if isinstance(value, str):
            moved = self.path(value)
            return value if moved is None else moved
        if isinstance(value, list):
            return [self.value(item) for item in cast(list[object], value)]
        if isinstance(value, dict):
            items = cast(dict[str, object], value).items()
            return {cast(str, self.value(key)): self.value(item) for key, item in items}
        return value

    def text(self, text: str) -> str | None:
        """The new text of a stored value, a path or JSON; None for no change."""
        folded = os.path.normcase(text)
        if not any(needle in folded for needle in self._needles):
            return None
        moved = self.path(text)
        if moved is not None:
            return moved
        if text.lstrip()[:1] not in ("[", "{"):
            return None
        try:
            data = cast(object, json.loads(text))
        except ValueError:
            return None
        changed = self.value(data)
        return None if changed == data else json.dumps(changed, ensure_ascii=False)


def _tables(conn: sqlite3.Connection) -> list[tuple[str, list[str]]]:
    """Each table with its text columns."""
    names = [
        name
        for (name,) in cast(
            list[tuple[str]],
            conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            ).fetchall(),
        )
        if not name.startswith("sqlite_")
    ]
    found: list[tuple[str, list[str]]] = []
    for name in names:
        rows = cast(
            list[tuple[int, str, str]],
            conn.execute(f'PRAGMA table_info("{name}")').fetchall(),
        )
        columns = [row[1] for row in rows if str(row[2]).upper().startswith("TEXT")]
        kept = USER_TEXT_COLUMNS | IDENTITY_COLUMNS
        columns = [item for item in columns if (name, item) not in kept]
        if columns:
            found.append((name, columns))
    return found


def rewrite_database(conn: sqlite3.Connection, mover: PathMover) -> int:
    """Change every stored path. The caller owns the transaction."""
    changes = 0
    for table, columns in _tables(conn):
        skip_key = table == "settings"
        listed = ", ".join(f'"{column}"' for column in columns)
        rows = cast(
            list[tuple[object, ...]],
            conn.execute(f'SELECT rowid, {listed} FROM "{table}"').fetchall(),
        )
        for rowid, *values in rows:
            if skip_key and values[columns.index("key")] in USER_TEXT_SETTINGS:
                continue
            new = {
                column: moved
                for column, value in zip(columns, values, strict=True)
                if isinstance(value, str) and (moved := mover.text(value)) is not None
            }
            if not new:
                continue
            assignments = ", ".join(f'"{column}" = ?' for column in new)
            _ = conn.execute(
                f'UPDATE "{table}" SET {assignments} WHERE rowid = ?',
                (*new.values(), rowid),
            )
            changes += len(new)
    return changes


def _without_devices(data: object) -> object:
    """The device numbers of moved folders (core/game_files.py) belong to the
    old drive. A record without one only needs its parent folder."""
    if not isinstance(data, dict):
        return data
    jobs = cast(dict[str, object], data)
    renames = jobs.get("renames")
    if isinstance(renames, list):
        for item in cast(list[object], renames):
            if isinstance(item, dict):
                cast(dict[str, object], item)["device"] = None
    return {key: value for key, value in jobs.items() if key != "devices"}


def rewrite_files(folder: str, mover: PathMover) -> None:
    """The same for the JSON files. Doing it twice changes nothing more."""
    for name in PATH_FILES:
        path = os.path.join(folder, name)
        try:
            with open(path, encoding="utf-8") as handle:
                data = cast(object, json.load(handle))
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as exc:
            print(f"[wLib] Could not read {name} after the data folder moved: {exc}")
            continue
        changed = mover.value(data)
        if changed != data:
            write_text_atomic(path, json.dumps(_without_devices(changed), indent=2))


def _replace_link(path: str, target: str) -> None:
    temporary = os.path.join(os.path.dirname(path), f".wlib-link-{new_token()}")
    os.symlink(target, temporary)
    try:
        os.replace(temporary, path)
    except OSError:
        os.remove(temporary)
        raise


def rewrite_links(folder: str, mover: PathMover) -> int:
    """The same for absolute symbolic links: a Wine prefix holds many links into
    Proton. A move already changed them, a copy by hand did not. Doing it twice
    changes nothing more."""
    if is_windows():
        return 0
    changes = failed = 0
    for root, folders, files in os.walk(folder):
        for name in (*folders, *files):
            path = os.path.join(root, name)
            if not os.path.islink(path):
                continue
            try:
                text = os.readlink(path)
                moved = mover.path(text) if os.path.isabs(text) else None
                if moved is None:
                    continue
                try:
                    _replace_link(path, moved)
                except PermissionError:
                    # Proton builds have folders without write permission.
                    mode = os.stat(root).st_mode & 0o7777
                    os.chmod(root, mode | 0o700)
                    try:
                        _replace_link(path, moved)
                    finally:
                        os.chmod(root, mode)
                changes += 1
            except OSError as exc:
                failed += 1
                if failed == 1:
                    print(f"[wLib] Could not change the link {path}: {exc}")
    if changes or failed:
        print(f"[wLib] {changes} links now point to {folder}, {failed} failed")
    return changes


def _setting(conn: sqlite3.Connection, key: str) -> str:
    row = cast(
        tuple[object] | None,
        conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone(),
    )
    return str(row[0] or "") if row else ""


def follow_data_folder(
    connect: Callable[[], sqlite3.Connection], folder: str, unknown_root: str = ""
) -> bool:
    """Make the stored paths belong to `folder`. Returns True after a change.

    `unknown_root` is the likely old folder of a library that does not name one:
    an older wLib used it, or the user copied it by hand.
    """
    folder = os.path.abspath(folder)

    conn = connect()
    try:
        if _setting(conn, ROOT_SETTING) == folder:
            return False
        # The app and the Steam runner can open the library at the same time.
        _ = conn.execute("PRAGMA busy_timeout = 120000")
        _ = conn.execute("BEGIN IMMEDIATE")
        root = _setting(conn, ROOT_SETTING)
        if root == folder:
            conn.rollback()
            return False
        old = root or unknown_root
        changed = 0
        if (
            old
            and not is_foreign_root(old)
            and os.path.normcase(old) != os.path.normcase(folder)
        ):
            mover = PathMover(old, folder)
            # Before the commit: a stop in between repeats both.
            rewrite_files(folder, mover)
            _ = rewrite_links(folder, mover)
            modified = _setting(conn, SYNC_TIME_SETTING)
            changed = rewrite_database(conn, mover)
            # The sync triggers saw the new paths, but the user changed nothing:
            # this device must not win over a newer change on another one.
            if _setting(conn, SYNC_TIME_SETTING) != modified:
                _ = conn.execute(
                    "UPDATE settings SET value = ? WHERE key = ?",
                    (modified, SYNC_TIME_SETTING),
                )
        _ = conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            + "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (ROOT_SETTING, folder),
        )
        conn.commit()
        if changed:
            print(f"[wLib] {changed} stored paths now point to {folder}")
        return True
    finally:
        conn.close()

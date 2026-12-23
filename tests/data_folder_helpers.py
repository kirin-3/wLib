# SPDX-License-Identifier: GPL-3.0-or-later
"""A real data folder in a temporary place, for the data folder tests."""

from __future__ import annotations

import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path

GAMES = 7


def make_library(folder: Path, games: int = GAMES) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(folder / "wlib.db")) as conn, conn:
        _ = conn.execute("PRAGMA journal_mode=WAL")
        _ = conn.execute("CREATE TABLE games (id INTEGER PRIMARY KEY, title TEXT)")
        _ = conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
        _ = conn.executemany(
            "INSERT INTO games (title) VALUES (?)", [(f"g{i}",) for i in range(games)]
        )


def library_games(folder: Path) -> int:
    """How many games the library holds; -1 when there is no complete library."""
    path = folder / "wlib.db"
    if not path.is_file():
        return -1
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as conn:
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            return -1
        return int(conn.execute("SELECT COUNT(*) FROM games").fetchone()[0])


def fill(folder: Path, *, files: int = 20) -> None:
    """Files of every kind that a data folder holds."""
    make_library(folder)
    for index in range(files):
        path = folder / "covers" / f"{index % 5}" / f"cover {index} ü.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_bytes(os.urandom(2000 + index))
        os.utime(
            path, ns=(1_600_000_000_000_000_000 + index, 1_600_000_000_123 + index)
        )
    (folder / "webview" / "Local Storage").mkdir(parents=True)
    _ = (folder / "webview" / "Local Storage" / "log").write_text("theme=dark")
    _ = (folder / "webview" / "Thumbs.db").write_text("also user data")
    (folder / "empty").mkdir()
    secret = folder / "extension-pairing.json"
    _ = secret.write_text("{}")
    secret.chmod(0o600)
    # What stays in the default folder.
    (folder / "steam").mkdir()
    _ = (folder / "steam" / "wlib-steam").write_text("#!/bin/sh\n")
    (folder / "extension" / "chrome").mkdir(parents=True)
    _ = (folder / "extension" / "chrome" / "manifest.json").write_text("{}")
    _ = (folder / "wlib-launch.log").write_text("log\n")


def fill_linux(folder: Path) -> None:
    """Links, programs and hard links, as in a Wine prefix and a Proton build."""
    proton = folder / "proton" / "GE" / "files"
    proton.mkdir(parents=True)
    program = proton / "wine"
    _ = program.write_text("#!/bin/sh\nexit 0\n")
    program.chmod(0o755)
    os.link(program, proton / "wine64")
    prefix = folder / "prefix" / "drive_c" / "windows"
    prefix.mkdir(parents=True)
    os.symlink(program, prefix / "absolute.dll")
    os.symlink("../../../proton/GE/files/wine", prefix / "relative.dll")
    os.symlink("/usr/bin/env", prefix / "outside")
    os.symlink(folder, prefix / "root")
    os.symlink("/does/not/exist", prefix / "broken")
    dosdevices = folder / "prefix" / "dosdevices"
    dosdevices.mkdir()
    os.symlink("../drive_c", dosdevices / "c:")
    os.symlink("/", dosdevices / "z:")
    read_only = folder / "proton" / "GE" / "dist"
    read_only.mkdir()
    _ = (read_only / "lib.so").write_bytes(b"\x7fELF" + os.urandom(5000))
    (read_only / "lib.so").chmod(0o444)
    read_only.chmod(0o555)


def snapshot(folder: Path, *, skip: tuple[str, ...] = ()) -> dict[str, object]:
    """Every file with its content, mode and time; links with their target."""
    found: dict[str, object] = {}
    for root, dirs, files in os.walk(folder):
        for name in [*dirs, *files]:
            path = Path(root, name)
            rel = path.relative_to(folder).as_posix()
            if rel.split("/")[0] in skip:
                continue
            info = path.lstat()
            mode = stat.S_IMODE(info.st_mode)
            if path.is_symlink():
                found[rel] = ("link", os.readlink(path))
            elif path.is_dir():
                found[rel] = ("dir", mode)
            else:
                found[rel] = ("file", mode, info.st_mtime_ns, path.read_bytes())
    return found

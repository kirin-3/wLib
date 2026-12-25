# SPDX-License-Identifier: GPL-3.0-or-later
"""Stored paths inside the data folder follow it to another place."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

from core import data_folder as df
from core import data_folder_paths as paths
from core import database
from core.data_folder_move import DataMove
from core.data_folder_start import perform_move
from tests.data_folder_helpers import make_library


def set_root(root: object) -> None:
    database.update_setting(paths.ROOT_SETTING, str(root))


def data_dir() -> Path:
    return Path(database.DB_PATH).parent


@pytest.fixture
def old(tmp_path: Path) -> str:
    """A library whose paths belong to a folder that is gone."""
    database.init_db()
    root = str(tmp_path / "old place" / "wLib")
    set_root(root)
    return root


def add_game(**fields: str) -> int:
    columns = {"title": "Game", "exe_path": "", **fields}
    with closing(database.get_connection()) as conn, conn:
        cursor = conn.execute(
            f"INSERT INTO games ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
            tuple(columns.values()),
        )
        assert cursor.lastrowid
        return cursor.lastrowid


def game(game_id: int) -> dict[str, object]:
    found = database.get_game(game_id)
    assert found is not None
    return dict(found)


def test_each_known_path_follows(old: str, tmp_path: Path) -> None:
    new = str(data_dir())
    inside = os.path.join(old, "prefix", "drive_c", "Game")
    moved = os.path.join(new, "prefix", "drive_c", "Game")
    outside = str(tmp_path / "Games" / "Other")
    game_id = add_game(
        exe_path=os.path.join(inside, "Game.exe"),
        cover_image_path=os.path.join(old, "covers", "a.png"),
        custom_prefix=os.path.join(old, "prefix"),
        save_path_override=os.path.join(inside, "save"),
        proton_version=os.path.join(old, "proton", "GE"),
    )
    other = add_game(
        exe_path=os.path.join(outside, "x"), cover_image_path="https://x/y"
    )
    similar = add_game(exe_path=old + "-backup/game.exe")
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute(
            "INSERT INTO game_launch_targets (game_id, label, exe_path, install_root, trial_root) VALUES (?, 'v', ?, ?, ?)",
            (game_id, os.path.join(inside, "b.exe"), inside, inside),
        )
        _ = conn.execute(
            "INSERT INTO companion_tools (name, kind, path, arguments) VALUES ('t', 'custom', ?, ?)",
            (os.path.join(old, "CheatEngine", "ce.exe"), os.path.join(old, "x")),
        )
        _ = conn.execute(
            "INSERT INTO download_jobs (id, kind, game_id, title, state, source, position, created_at, updated_at) VALUES ('j', 'web', 1, 't', 'paused', ?, 0, 0, 0)",
            (
                json.dumps(
                    {"root": os.path.join(old, "downloads"), "url": "https://a/b"}
                ),
            ),
        )
    settings = {
        "proton_path": os.path.join(old, "proton", "GE", "proton"),
        "wine_prefix_path": old + os.sep + "prefix",
        "library_folder": outside,
        "library_folders": json.dumps([outside, os.path.join(old, "Games ü")]),
        "download_roots": json.dumps([os.path.join(old, "dl")], ensure_ascii=True),
        "save_backup_move": json.dumps(
            [{"from": os.path.join(old, "save-backups"), "to": outside, "created": []}]
        ),
        "pre_launch_command": os.path.join(old, "run.sh"),
        "collections": json.dumps(["A", "B"]),
    }
    for key, value in settings.items():
        database.update_setting(key, value)

    database.init_db()

    row = game(game_id)
    assert row["exe_path"] == os.path.join(moved, "Game.exe")
    assert row["cover_image_path"] == os.path.join(new, "covers", "a.png")
    assert row["custom_prefix"] == os.path.join(new, "prefix")
    assert row["save_path_override"] == os.path.join(moved, "save")
    assert row["proton_version"] == os.path.join(new, "proton", "GE")
    assert game(other)["exe_path"] == os.path.join(outside, "x")
    assert game(similar)["exe_path"] == old + "-backup/game.exe"
    with closing(database.get_connection()) as conn:
        assert conn.execute(
            "SELECT exe_path, install_root, trial_root FROM game_launch_targets"
        ).fetchone() == (os.path.join(moved, "b.exe"), moved, moved)
        # Arguments and commands are the user's own text.
        assert conn.execute(
            "SELECT path, arguments FROM companion_tools"
        ).fetchone() == (
            os.path.join(new, "CheatEngine", "ce.exe"),
            os.path.join(old, "x"),
        )
        source = json.loads(
            conn.execute("SELECT source FROM download_jobs").fetchone()[0]
        )
    assert source == {"root": os.path.join(new, "downloads"), "url": "https://a/b"}
    get = database.get_setting
    assert get("proton_path") == os.path.join(new, "proton", "GE", "proton")
    assert get("wine_prefix_path") == os.path.join(new, "prefix")
    assert get("library_folder") == outside
    assert json.loads(get("library_folders") or "") == [
        outside,
        os.path.join(new, "Games ü"),
    ]
    assert json.loads(get("download_roots") or "") == [os.path.join(new, "dl")]
    assert json.loads(get("save_backup_move") or "")[0]["from"] == os.path.join(
        new, "save-backups"
    )
    assert get("pre_launch_command") == os.path.join(old, "run.sh")
    assert get("collections") == settings["collections"]
    assert get(paths.ROOT_SETTING) == new


def test_new_paths_are_no_change_for_sync(old: str) -> None:
    game_id = add_game(cover_image_path=os.path.join(old, "covers", "a.png"))
    database.update_setting("sync_local_modified_at", "2026-01-01T00:00:00.000Z")
    database.init_db()
    assert game(game_id)["cover_image_path"] == str(data_dir() / "covers" / "a.png")
    assert database.get_setting("sync_local_modified_at") == "2026-01-01T00:00:00.000Z"


def test_a_second_start_changes_nothing(old: str) -> None:
    game_id = add_game(exe_path=os.path.join(old, "a"))
    database.init_db()
    with closing(database.get_connection()) as conn, conn:
        # A path of the old folder that comes later is not changed again.
        _ = conn.execute("UPDATE games SET exe_path = ?", (os.path.join(old, "b"),))
    assert not paths.follow_data_folder(database.get_connection, str(data_dir()))
    database.init_db()
    assert game(game_id)["exe_path"] == os.path.join(old, "b")


def test_a_new_library_remembers_its_folder() -> None:
    database.init_db()
    assert database.get_setting(paths.ROOT_SETTING) == str(data_dir())


def test_a_library_without_a_root_belongs_to_the_default_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """wLib before this setting made it, and the user copied the folder."""
    default = tmp_path / "default"
    monkeypatch.setattr(database, "get_base_data_dir", lambda: str(default))
    database.init_db()
    with closing(database.get_connection()) as conn, conn:
        _ = conn.execute("DELETE FROM settings WHERE key = ?", (paths.ROOT_SETTING,))
    game_id = add_game(exe_path=str(default / "prefix" / "g.exe"))
    monkeypatch.setattr(database, "DATA_DIR_IS_CHOSEN", True)
    database.init_db()
    assert game(game_id)["exe_path"] == str(data_dir() / "prefix" / "g.exe")


def test_a_crash_inside_the_change_leaves_all_old_paths(
    old: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = add_game(exe_path=os.path.join(old, "a"))
    database.update_setting("proton_path", os.path.join(old, "proton"))
    real = paths.rewrite_database

    def crash(conn: sqlite3.Connection, mover: paths.PathMover) -> int:
        _ = real(conn, mover)
        raise RuntimeError("crash")

    with monkeypatch.context() as patch:
        patch.setattr(paths, "rewrite_database", crash)
        with pytest.raises(RuntimeError):
            database.init_db()
    assert game(first)["exe_path"] == os.path.join(old, "a")
    assert database.get_setting("proton_path") == os.path.join(old, "proton")
    assert database.get_setting(paths.ROOT_SETTING) == old
    database.init_db()
    assert game(first)["exe_path"] == str(data_dir() / "a")


def test_paths_of_the_other_system_are_left_alone(old: str) -> None:
    foreign = r"D:\wLib" if sys.platform != "win32" else "/home/user/wLib"
    set_root(foreign)
    exe = r"D:\wLib\Game\Game.exe" if sys.platform != "win32" else "/home/user/wLib/g"
    game_id = add_game(exe_path=exe)
    database.init_db()
    assert game(game_id)["exe_path"] == exe
    assert database.get_setting(paths.ROOT_SETTING) == str(data_dir())
    assert paths.is_foreign_root(r"D:\wLib", windows=False)
    assert paths.is_foreign_root("/home/user/wLib", windows=True)
    assert not paths.is_foreign_root(r"D:\wLib", windows=True)


def test_the_files_with_game_paths_follow_too(old: str) -> None:
    inside = os.path.join(old, "prefix", "g")
    folder = data_dir()
    _ = (folder / "storage-roots.json").write_text(json.dumps({"3": inside, "4": "/x"}))
    _ = (folder / "game-file-jobs.json").write_text(
        json.dumps(
            {
                "trash": [inside],
                "move": [],
                "devices": {inside: 42},
                "renames": [{"game_id": 1, "src": inside, "dst": "/y", "device": 42}],
            }
        )
    )
    database.init_db()
    moved = str(folder / "prefix" / "g")
    assert json.loads((folder / "storage-roots.json").read_text()) == {
        "3": moved,
        "4": "/x",
    }
    assert json.loads((folder / "game-file-jobs.json").read_text()) == {
        "trash": [moved],
        "move": [],
        "renames": [{"game_id": 1, "src": moved, "dst": "/y", "device": None}],
    }


@pytest.mark.skipif(sys.platform == "win32", reason="home folder with ~")
def test_paths_with_a_tilde_follow(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    mover = paths.PathMover(str(tmp_path / ".local/share/wLib"), "/mnt/new")
    assert mover.text("~/.local/share/wLib/prefix") == "/mnt/new/prefix"
    assert mover.text("~/.local/share/other") is None
    assert mover.text("~/.local/share/wLib/../other") is None


# ── The guard ────────────────────────────────────────────────────────────


def _left_after_the_change(old: str) -> set[tuple[str, str]]:
    """Fill every text column with a path in the old folder; which keep it?"""
    value = os.path.join(old, "some", "file")
    filled: list[tuple[str, str]] = []
    with closing(database.get_connection()) as conn:
        _ = conn.execute("PRAGMA foreign_keys=OFF")
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        for table in tables:
            _ = conn.execute(f'DELETE FROM "{table}"')
            info = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
            texts = [row[1] for row in info if str(row[2]).upper().startswith("TEXT")]
            columns = [
                row[1] for row in info if row[1] in texts or (row[3] and row[4] is None)
            ]
            values = [value if name in texts else 1 for name in columns]
            _ = conn.execute(
                f'INSERT INTO "{table}" ({", ".join(columns)}) VALUES ({", ".join("?" * len(columns))})',
                values,
            )
            filled += [(table, name) for name in texts]
        _ = conn.execute(
            "INSERT INTO settings VALUES (?, ?)", (paths.ROOT_SETTING, old)
        )
        conn.commit()
    assert len(filled) > 80
    _ = paths.follow_data_folder(database.get_connection, str(data_dir()))
    with closing(database.get_connection()) as conn:
        return {
            (table, name)
            for table, name in filled
            if conn.execute(
                f'SELECT 1 FROM "{table}" WHERE "{name}" = ?', (value,)
            ).fetchone()
        }


def test_every_text_column_follows_except_what_the_user_typed(
    old: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    typed = {
        ("games", "command_line_args"),
        ("games", "pre_launch_command"),
        ("games", "post_exit_command"),
        ("games", "gamescope_args"),
        ("games", "progress"),
        ("companion_tools", "arguments"),
    } | paths.IDENTITY_COLUMNS
    assert _left_after_the_change(old) == typed
    # The guard sees a column that the change forgets.
    forgotten = ("games", "proton_version")
    monkeypatch.setattr(
        paths, "USER_TEXT_COLUMNS", paths.USER_TEXT_COLUMNS | {forgotten}
    )
    assert _left_after_the_change(old) == typed | {forgotten}


def test_every_setting_follows_except_what_the_user_typed(old: str) -> None:
    value = os.path.join(old, "x")
    for key in ("a_new_path", *paths.USER_TEXT_SETTINGS - {paths.ROOT_SETTING}):
        database.update_setting(key, value)
    database.init_db()
    assert database.get_setting("a_new_path") == str(data_dir() / "x")
    assert database.get_setting("post_exit_command") == value


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links")
def test_links_of_a_folder_that_was_copied_by_hand_follow(old: str) -> None:
    folder = data_dir()
    program = folder / "proton" / "GE" / "wine"
    program.parent.mkdir(parents=True)
    _ = program.write_text("x")
    prefix = folder / "prefix"
    prefix.mkdir()
    os.symlink(f"{old}/proton/GE/wine", prefix / "wine.dll")
    os.symlink(f"{old}/proton", prefix / "folder")
    os.symlink("../proton/GE/wine", prefix / "relative")
    os.symlink(f"{old}2/other", prefix / "look-alike")
    os.symlink("/usr/bin/env", prefix / "outside")
    locked = folder / "proton" / "locked"
    locked.mkdir()
    os.symlink(f"{old}/proton/GE/wine", locked / "wine")
    locked.chmod(0o555)
    set_root(old)
    database.init_db()
    assert os.readlink(prefix / "wine.dll") == str(program)
    assert os.readlink(prefix / "folder") == str(folder / "proton")
    assert os.readlink(prefix / "relative") == "../proton/GE/wine"
    assert os.readlink(prefix / "look-alike") == f"{old}2/other"
    assert os.readlink(prefix / "outside") == "/usr/bin/env"
    assert os.readlink(locked / "wine") == str(program)
    assert locked.stat().st_mode & 0o777 == 0o555
    assert sorted(p.name for p in locked.iterdir()) == ["wine"]
    locked.chmod(0o755)


def test_a_half_finished_download_is_found_after_a_move(tmp_path: Path) -> None:
    """The queue looks for the partial file in the folder of its row."""
    base, target = tmp_path / "default" / "wLib", tmp_path / "new"
    make_library(base)
    part = base / "downloads" / "resume-0123456789abcdef01234567"
    part.parent.mkdir()
    _ = part.write_bytes(b"half")
    with closing(sqlite3.connect(base / "wlib.db")) as conn, conn:
        _ = conn.execute(
            "CREATE TABLE download_jobs (id TEXT, state TEXT, source TEXT)"
        )
        _ = conn.execute(
            "INSERT INTO download_jobs VALUES ('j', 'paused', ?)",
            (json.dumps({"root": str(part.parent)}),),
        )
    record = df.MoveRecord(str(base), str(target))
    df.write_record(str(base), record)
    assert perform_move(str(base), DataMove(str(base), record)) == ""
    df.forget_choices()
    with closing(sqlite3.connect(target / "wlib.db")) as conn:
        _ = paths.rewrite_database(conn, paths.PathMover(str(base), str(target)))
        row = conn.execute("SELECT state, source FROM download_jobs").fetchone()
    root = json.loads(row[1])["root"]
    assert (row[0], root) == ("paused", str(target / "downloads"))
    assert Path(root, part.name).read_bytes() == b"half"

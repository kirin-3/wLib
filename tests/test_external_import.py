# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for importing libraries from F95Checker, Atlas, XLibrary, and f69."""

import json
import os
import sqlite3
import hashlib
import shutil
import struct
from pathlib import Path
from typing import Any

import pytest
from test_gamelist_hyperfile import gamelist_memo, gamelist_record, write_gamelist

from core import host_platform
from core.api import Api
from core.backup_format import BackupValidationError
from core.database import (
    add_game,
    add_game_launch_target,
    get_all_games,
    init_db,
    list_game_launch_targets,
    update_setting,
)
from core.external_import import (
    apply_path_rule,
    locate_external_library,
    parse_timestamp,
    read_external_library,
)
from core.library_backup import (
    import_external_library,
    inspect_external_library,
)


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path, monkeypatch):
    db_file = tmp_path / "test_wlib_external.db"
    monkeypatch.setattr("core.database.DB_PATH", str(db_file))
    init_db()
    # pytest removes tmp_path; deleting the file here races with background
    # threads that still hold it open, which Windows refuses.
    yield


@pytest.fixture(autouse=True)
def _force_linux_paths(monkeypatch):
    # Executable fixtures use Linux-absolute paths so results are identical
    # on Windows hosts and in the Linux container unless a test overrides this.
    monkeypatch.setattr("core.external_import.is_windows", lambda: False)


PLAYNITE_FIXTURE = Path(__file__).parent / "fixtures/playnite/library"
SMALL_PLAYNITE = PLAYNITE_FIXTURE.parent / "small-library"


def _fingerprints(folder):
    return {
        str(p.relative_to(folder)): (
            p.stat().st_mtime_ns,
            hashlib.sha256(p.read_bytes()).hexdigest(),
        )
        for p in folder.rglob("*")
        if p.is_file()
    }


@pytest.mark.parametrize("windows", [False, True])
def test_gamelist_does_not_search_default_locations(monkeypatch, windows):
    monkeypatch.setattr("core.external_import.is_windows", lambda: windows)
    assert locate_external_library("gamelist") == {
        "source": "gamelist",
        "path": "",
        "checked": [],
    }


def test_gamelist_maps_store_and_thread_metadata_without_play_status(tmp_path):
    path = write_gamelist(
        tmp_path,
        gamelist_record(
            1,
            name="Test RPG",
            url="http://www.f95zone.to/threads/7005",
            homepage="https://vndb.org/v1234",
            version="Final",
            memo_pointer=8,
        ),
        gamelist_record(
            2,
            name="Invalid date",
            url="https://f95zone.to/threads/7006/",
            homepage="https://www.patreon.com/example",
            added=(8, 14, 2018, 0),
            developer="",
            version="",
        ),
        gamelist_record(
            3, name="Store only", url="", homepage="https://vndb.org/v2345"
        ),
        memo=gamelist_memo(b" [Completed];RPGM;Unity;3d game"),
    )
    backup, stats = read_external_library("gamelist", str(path))
    games = {game["metadata"]["title"]: game for game in backup["games"]}
    game = games["Test RPG"]
    assert game == {
        "metadata": {
            "title": "Test RPG",
            "f95_url": "https://f95zone.to/threads/7005/",
            "version": "Final",
            "developer": "Sample Studio",
            "links": [
                {"source": "vndb", "id": "v1234", "url": "https://vndb.org/v1234"}
            ],
            "thread_completed": 1,
            "engine": "RPGM",
        },
        "user_state": {"date_added": "2018-01-08T13:20:01"},
    }
    assert games["Invalid date"]["metadata"] == {
        "title": "Invalid date",
        "f95_url": "https://f95zone.to/threads/7006/",
    }
    assert "user_state" not in games["Invalid date"]
    assert "f95_url" not in games["Store only"]["metadata"]
    assert stats == {
        "skipped_no_identity": 0,
        "skipped_unreadable": 0,
        "dropped_paths": 0,
        "schema_version": "hyperfile-7/2456",
    }


def test_gamelist_deduplicates_by_guid_and_normalized_thread(tmp_path):
    guid = "abcd0000-0000-0000-0000-000000000001"
    path = write_gamelist(
        tmp_path,
        gamelist_record(3, guid=guid, name="Middle"),
        gamelist_record(1, guid=guid.upper(), url="https://f95zone.to/threads/7006/"),
        gamelist_record(2, url="http://www.f95zone.to/threads/slug.1234/page-2"),
        gamelist_record(4, name="Newest", url="https://f95zone.to/threads/7006/"),
        gamelist_record(5, name="No identity", url=""),
        gamelist_record(6, name="Deleted duplicate", state=2),
    )
    backup, stats = read_external_library("gamelist", str(path))
    games = backup["games"]
    assert len(games) == 1
    assert games[0]["metadata"]["title"] == "Newest"
    assert games[0]["metadata"]["f95_url"] == "https://f95zone.to/threads/7006/"
    assert stats["skipped_no_identity"] == 1
    assert stats["skipped_unreadable"] == 0


def test_gamelist_refuses_wrong_layout_without_changing_library(tmp_path):
    _ = add_game("Local", "", "https://f95zone.to/threads/1234/")
    before = get_all_games()
    row = gamelist_record()
    path = write_gamelist(tmp_path, row[1975:] + row[:1975])
    for operation in (inspect_external_library, import_external_library):
        with pytest.raises(BackupValidationError, match="version is not supported"):
            _ = operation("gamelist", str(path))
    assert get_all_games() == before


def test_gamelist_reports_unreadable_and_keeps_source_files_unchanged(tmp_path):
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    path = write_gamelist(
        source_dir,
        gamelist_record(memo_pointer=8),
        gamelist_record(2, state=2),
        gamelist_record(3)[:100],
        memo=gamelist_memo(b"Completed;RPGM"),
    )
    before = _fingerprints(source_dir)
    preview = inspect_external_library("gamelist", str(path))
    assert preview["counts"]["new_games"] == 1
    assert preview["counts"]["skipped_unreadable"] == 1
    assert get_all_games() == []
    assert _fingerprints(source_dir) == before

    result = import_external_library("gamelist", str(path))
    assert result["created"] == 1
    assert result["skipped_unreadable"] == 1
    assert _fingerprints(source_dir) == before
    (game,) = get_all_games()
    assert game["thread_completed"] == 1
    assert game["engine"] == "RPGM"
    assert game["play_status"] == "Not Started"


def test_gamelist_overwrite_keeps_local_executable_and_launch_targets(tmp_path):
    game_id = add_game(
        "Local", "/games/local/game.sh", "https://f95zone.to/threads/1234/"
    )
    _ = add_game_launch_target(game_id, "Bonus", "/games/local/bonus.sh")
    path = write_gamelist(tmp_path, gamelist_record(name="Local"))
    result = import_external_library(
        "gamelist",
        str(path),
        {
            "merge_mode": "overwrite",
            "sections": ["user_state", "executable_paths", "launch_targets"],
        },
    )
    assert result["updated"] == 1
    (game,) = get_all_games()
    assert game["exe_path"] == "/games/local/game.sh"
    assert [target["label"] for target in list_game_launch_targets(game_id)] == [
        "Bonus"
    ]


def test_existing_source_defaults_unreadable_to_zero():
    path = str(SMALL_PLAYNITE / "games.db")
    assert (
        inspect_external_library("playnite", path)["counts"]["skipped_unreadable"] == 0
    )
    assert import_external_library("playnite", path)["skipped_unreadable"] == 0


@pytest.mark.parametrize("merge_mode", ["overwrite", "fill_missing"])
def test_playnite_missing_lookups_preserve_local_fields(
    tmp_path, monkeypatch, merge_mode
):
    from core import database

    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path / "data"))
    game_id = add_game("Local", "", "https://f95zone.to/threads/12345/")
    database.create_collection("Keep", game_id)
    database.update_game(
        game_id,
        {
            "developer": "Local studio",
            "engine": "Ren'Py",
            "thread_completed": 1,
            "play_status": "Completed",
        },
    )
    result = import_external_library(
        "playnite",
        str(SMALL_PLAYNITE / "games.db"),
        {
            "merge_mode": merge_mode,
        },
    )
    assert result["created"] == 1
    game = database.get_game(game_id)
    assert game["developer"] == "Local studio"
    assert game["engine"] == "Ren'Py"
    assert game["thread_completed"] == 1
    assert game["play_status"] == "Completed"
    assert json.loads(game["collections"]) == ["Keep"]


@pytest.mark.parametrize("present", [False, True])
def test_playnite_requires_game_collection_but_allows_zero_games(tmp_path, present):
    from core.backup_format import BackupValidationError

    source = (
        SMALL_PLAYNITE.parent / "empty-games.db"
        if present
        else SMALL_PLAYNITE / "categories.db"
    )
    shutil.copy2(source, tmp_path / "games.db")
    if present:
        preview = inspect_external_library("playnite", str(tmp_path / "games.db"))
        assert preview["counts"]["total_games"] == 0
    else:
        with pytest.raises(BackupValidationError, match="not a Playnite library"):
            import_external_library("playnite", str(tmp_path / "games.db"))
    assert not get_all_games()


@pytest.mark.parametrize(
    "optional_file",
    [
        "completionstatuses",
        "companies",
        "categories",
        "tags",
        "features",
        "genres",
    ],
)
def test_playnite_missing_optional_file(tmp_path, optional_file):
    library = tmp_path / "library"
    shutil.copytree(SMALL_PLAYNITE, library)
    (library / f"{optional_file}.db").unlink()
    backup, _ = read_external_library("playnite", str(library / "games.db"))
    assert len(backup["games"]) == 2


@pytest.mark.parametrize(
    "mutation,message",
    [
        ("signature", "not a Playnite library"),
        ("version", "not a Playnite library"),
        ("directory", "not a Playnite library"),
        ("present", "not a Playnite library"),
        ("encrypted", "Encrypted"),
        ("locked", "Close Playnite"),
        ("newer", "newer than wLib"),
        ("older", "Update Playnite"),
    ],
)
def test_playnite_invalid_optional_is_not_ignored(
    tmp_path, monkeypatch, mutation, message
):
    from core import database, game_covers
    from core.backup_format import BackupValidationError

    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path / "data"))
    library = tmp_path / "library"
    shutil.copytree(SMALL_PLAYNITE, library)
    data = bytearray((library / "categories.db").read_bytes())
    if mutation == "signature":
        data[25] = 0
    elif mutation == "version":
        data[52] = 8
    elif mutation == "directory":
        data[101] = 1
        struct.pack_into("<i", data, 102, 4096)
    elif mutation == "present":
        data = bytearray((PLAYNITE_FIXTURE / "categories.db").read_bytes())
        data[2 * 4096 + 4] = 0  # Expected collection exists, but its page is corrupt.
    elif mutation == "encrypted":
        data[65] = 1
    elif mutation == "locked":
        data[4095] = 1
    else:
        (library / "database.json").write_text(
            json.dumps({"Version": 5 if mutation == "newer" else 3})
        )
    (library / "categories.db").write_bytes(data)
    before = _fingerprints(library)
    for operation in (inspect_external_library, import_external_library):
        with pytest.raises(BackupValidationError, match=message):
            operation("playnite", str(library / "games.db"))
    assert not get_all_games()
    assert not game_covers.covers_dir().exists()
    assert _fingerprints(library) == before


def test_playnite_avif_preview_import_merge_and_rollback(tmp_path, monkeypatch):
    from core import database, game_covers

    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path / "data"))
    source = str(SMALL_PLAYNITE / "games.db")
    before = _fingerprints(SMALL_PLAYNITE)
    preview = inspect_external_library("playnite", source)
    assert preview["counts"]["new_games"] == 2
    assert preview["counts"]["covers_to_copy"] == 2
    assert preview["warnings"] == []
    result = import_external_library("playnite", source, {"sections": []})
    assert result["created"] == 2
    assert not game_covers.covers_dir().exists()
    result = import_external_library("playnite", source)
    assert result["covers_copied"] == 2
    expected = (SMALL_PLAYNITE.parent / "avif/cover.png").read_bytes()
    for game in get_all_games():
        assert game["cover_local"].endswith(".avif")
        assert game_covers.cover_path(game["cover_local"]).read_bytes() == expected
    old_names = {g["cover_local"] for g in get_all_games()}
    assert (
        import_external_library("playnite", source, {"merge_mode": "fill_missing"})[
            "covers_copied"
        ]
        == 0
    )
    assert {p.name for p in game_covers.covers_dir().iterdir()} == old_names
    assert import_external_library("playnite", source)["covers_copied"] == 2
    assert all(not game_covers.cover_path(name).exists() for name in old_names)
    previous = get_all_games()
    original = database.set_game_local_cover

    def fail_after_copy(*a, **k):
        original(*a, **k)
        raise RuntimeError("injected failure")

    monkeypatch.setattr(database, "set_game_local_cover", fail_after_copy)
    with pytest.raises(RuntimeError, match="injected failure"):
        import_external_library("playnite", source)
    assert get_all_games() == previous
    assert {p.name for p in game_covers.covers_dir().iterdir()} == {
        g["cover_local"] for g in previous
    }
    assert _fingerprints(SMALL_PLAYNITE) == before


def test_playnite_avif_invalid_cover_is_per_game_warning(tmp_path, monkeypatch):
    from core import database

    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path / "data"))
    library = tmp_path / "library"
    shutil.copytree(SMALL_PLAYNITE, library)
    next((library / "files").rglob("*.png")).write_bytes(b"not an image")
    before = _fingerprints(library)
    preview = inspect_external_library("playnite", str(library / "games.db"))
    assert preview["counts"]["covers_to_copy"] == 1
    assert [w["type"] for w in preview["warnings"]] == ["invalid_cover"]
    result = import_external_library("playnite", str(library / "games.db"))
    assert result["created"] == 2
    assert result["covers_copied"] == 1
    assert _fingerprints(library) == before


def test_playnite_fixture_mapping_and_unchanged():
    before = _fingerprints(PLAYNITE_FIXTURE)
    backup, stats = read_external_library(
        "playnite", str(PLAYNITE_FIXTURE / "games.db")
    )
    assert _fingerprints(PLAYNITE_FIXTURE) == before
    assert stats == {
        "skipped_no_identity": 1,
        "dropped_paths": 1,
        "schema_version": "4",
    }
    games = backup["games"]
    assert len(games) == 146
    novel = games[0]
    assert novel["metadata"] == {
        "title": "Fixture novel",
        "f95_url": "https://f95zone.to/threads/12345/",
        "links": [{"source": "vndb", "id": "v1234", "url": "https://vndb.org/v1234"}],
        "developer": "Fixture studio",
        "version": "0.9",
        "engine": "Ren'Py",
        "thread_completed": 1,
    }
    state = novel["user_state"]
    assert state["play_status"] == "Completed"
    assert state["playtime_seconds"] == 7200
    assert state["collections"] == ["Favorites VN", "Backlog"]
    assert state["progress"] == "Route A done"
    assert state["is_favorite"] is True
    assert state["last_played"].startswith("2025-01-02T03:04:05")
    assert state["date_added"].startswith("2024-01-02")
    assert all(
        state[f"rating_{key}"] == 4
        for key in ("story", "graphics", "gameplay", "fappability")
    )
    assert novel["executable_paths"]["exe_path"] == "/opt/games/novel/game.sh"
    assert novel["launch_targets"] == [
        {"label": "Play (32-bit)", "exe_path": "/opt/games/novel/game32.sh"}
    ]
    assert Path(novel["cover_file"]).is_file()
    assert "play_status" not in games[1]["user_state"]
    assert games[1]["metadata"]["f95_url"] == "https://f95zone.to/threads/23456/"
    assert games[2]["metadata"]["links"][0]["source"] == "dlsite"
    assert games[3]["metadata"]["cover_image_path"] == "https://example.com/cover.jpg"
    assert "executable_paths" not in games[3]
    assert "user_state" not in games[3]  # CommunityScore is never a personal rating.


@pytest.mark.parametrize(
    "version,message", [(3, "Update Playnite"), (5, "newer than wLib")]
)
def test_playnite_unsupported_version(tmp_path, version, message):
    shutil.copy2(PLAYNITE_FIXTURE / "games.db", tmp_path / "games.db")
    (tmp_path / "database.json").write_text(json.dumps({"Version": version}))
    with pytest.raises(ValueError, match=message):
        read_external_library("playnite", str(tmp_path / "games.db"))


def test_playnite_locked_wrong_file_and_permissions(tmp_path, monkeypatch):
    shutil.copy2(PLAYNITE_FIXTURE / "games.db", tmp_path / "games.db")
    journal = tmp_path / "games-journal.db"
    journal.touch()
    from core.backup_format import BackupValidationError

    with pytest.raises(BackupValidationError) as exc:
        read_external_library("playnite", str(tmp_path / "games.db"))
    assert exc.value.error_code == "source_locked"
    journal.unlink()
    monkeypatch.setattr(
        "core.external_import.shutil.copy2",
        lambda *a, **k: (_ for _ in ()).throw(PermissionError()),
    )
    with pytest.raises(BackupValidationError) as exc:
        read_external_library("playnite", str(tmp_path / "games.db"))
    assert exc.value.error_code == "source_locked"
    wrong = tmp_path / "wrong.db"
    wrong.write_text("not a library")
    with pytest.raises(BackupValidationError):
        read_external_library("playnite", str(wrong))


def test_playnite_detection_and_no_linux_detection(tmp_path, monkeypatch):
    monkeypatch.setattr("core.external_import.is_windows", lambda: True)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    folder = tmp_path / "Playnite"
    folder.mkdir()
    custom = folder / "custom"
    custom.mkdir()
    (custom / "games.db").touch()
    for path in ("%AppData%/Playnite/custom", "{PlayniteDir}/custom"):
        (folder / "config.json").write_text(json.dumps({"DatabasePath": path}))
        assert locate_external_library("playnite")["path"] == str(custom / "games.db")
    monkeypatch.setattr("core.external_import.is_windows", lambda: False)
    assert locate_external_library("playnite") == {
        "source": "playnite",
        "path": "",
        "checked": [],
    }


def test_playnite_never_reads_extension_settings(tmp_path, monkeypatch):
    import builtins

    folder = tmp_path / "Playnite"
    library = folder / "library"
    shutil.copytree(PLAYNITE_FIXTURE, library)
    for name in ("ExtensionsData", "Extensions"):
        (folder / name).mkdir()
        (folder / name / "config.json").write_text('{"cookies":"secret"}')
    original_open = builtins.open
    original_copy = shutil.copy2

    def guarded_open(file, *a, **k):
        assert "Extensions" not in str(file)
        return original_open(file, *a, **k)

    def guarded_copy(file, *a, **k):
        assert "Extensions" not in str(file)
        return original_copy(file, *a, **k)

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(shutil, "copy2", guarded_copy)
    read_external_library("playnite", str(library / "games.db"))


def test_playnite_import_covers_sections_merge_rollback(tmp_path, monkeypatch):
    from core import database, game_covers
    from core.library_backup import build_library_backup, _available_backup_sections

    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path / "data"))
    preview = inspect_external_library("playnite", str(PLAYNITE_FIXTURE / "games.db"))
    assert preview["counts"]["covers_to_copy"] == 2
    assert "covers" in preview["available_sections"]
    assert "covers" not in _available_backup_sections(build_library_backup())
    result = import_external_library(
        "playnite", str(PLAYNITE_FIXTURE / "games.db"), {"sections": []}
    )
    assert result["created"] == 146
    assert not game_covers.covers_dir().exists()
    result = import_external_library("playnite", str(PLAYNITE_FIXTURE / "games.db"))
    assert result["covers_copied"] == 2
    names = {p.name for p in game_covers.covers_dir().iterdir()}
    preview = inspect_external_library("playnite", str(PLAYNITE_FIXTURE / "games.db"))
    assert preview["counts"]["covers_to_copy"] == 2
    assert preview["counts"]["covers_to_fill"] == 0
    result = import_external_library(
        "playnite", str(PLAYNITE_FIXTURE / "games.db"), {"merge_mode": "fill_missing"}
    )
    assert result["covers_copied"] == 0
    assert {p.name for p in game_covers.covers_dir().iterdir()} == names
    original = database.set_game_local_cover

    def fail_after_write(*a, **k):
        original(*a, **k)
        raise RuntimeError("injected failure")

    monkeypatch.setattr(database, "set_game_local_cover", fail_after_write)
    with pytest.raises(RuntimeError, match="injected failure"):
        import_external_library("playnite", str(PLAYNITE_FIXTURE / "games.db"))
    assert {p.name for p in game_covers.covers_dir().iterdir()} == names
    assert {g["cover_local"] for g in get_all_games() if g["cover_local"]} == names


def test_import_succeeds_when_old_cover_cleanup_fails(tmp_path, monkeypatch):
    """A locked old cover must not turn a committed import into a failure."""
    from core import database, game_covers
    from core.library_backup import import_external_library

    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path / "data"))
    first = import_external_library("playnite", str(PLAYNITE_FIXTURE / "games.db"))
    assert first["covers_copied"] == 2

    def locked(name):
        if isinstance(name, str) and name:
            raise PermissionError("file is locked")
        return None

    monkeypatch.setattr(game_covers, "delete_cover_file", locked)
    second = import_external_library("playnite", str(PLAYNITE_FIXTURE / "games.db"))
    assert second["covers_copied"] == 2
    assert len(get_all_games()) == 146


def test_playnite_action_working_dir_windows_and_fallback(tmp_path, monkeypatch):
    from core.external_import import _translate_playnite_game

    # Linux path rules are forced for this module, so use a POSIX install
    # folder rather than tmp_path, which is a drive path on Windows hosts.
    base = {
        "Name": "F95-12345",
        "InstallDirectory": "/opt/games/sakura",
        "GameActions": [
            {
                "Name": "Play",
                "Type": 0,
                "IsPlayAction": True,
                "Path": "run.sh",
                "WorkingDir": "bin",
            }
        ],
    }
    game, dropped = _translate_playnite_game(base, {}, str(tmp_path))
    assert game["executable_paths"]["exe_path"] == "/opt/games/sakura/bin/run.sh"
    assert dropped == 0
    monkeypatch.setattr("core.external_import.is_windows", lambda: True)
    base["InstallDirectory"] = "D:\\Games\\Sakura"
    base["GameActions"][0]["Path"] = "{InstallDir}\\Game.exe"
    game, _ = _translate_playnite_game(base, {}, str(tmp_path))
    assert game["executable_paths"]["exe_path"] == "D:\\Games\\Sakura\\Game.exe"
    # The launcher fallback needs a real folder, so use the host's own rules.
    monkeypatch.setattr("core.external_import.is_windows", lambda: os.name == "nt")
    base["InstallDirectory"] = str(tmp_path)
    base["GameActions"] = []
    monkeypatch.setattr(
        "core.external_import.find_launcher", lambda path: str(tmp_path / "run.sh")
    )
    game, _ = _translate_playnite_game(base, {}, str(tmp_path))
    assert game["executable_paths"]["exe_path"] == str(tmp_path / "run.sh")


@pytest.mark.parametrize("fixture", [PLAYNITE_FIXTURE, SMALL_PLAYNITE])
def test_playnite_failed_new_import_removes_copies_and_rows(
    tmp_path, monkeypatch, fixture
):
    from core import database, game_covers

    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path / "data"))
    original = database.set_game_local_cover

    def write_then_fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("write failed")

    monkeypatch.setattr(database, "set_game_local_cover", write_then_fail)
    with pytest.raises(RuntimeError, match="write failed"):
        import_external_library("playnite", str(fixture / "games.db"))
    assert get_all_games() == []
    assert list(game_covers.covers_dir().iterdir()) == []


@pytest.mark.parametrize(
    "status,expected",
    [
        ("Beaten", "Completed"),
        ("playing", "Playing"),
        ("Waiting For Update", "Waiting For Update"),
        ("Not Started", None),
        ("Played", None),
        ("Not Played", None),
        ("custom", None),
    ],
)
def test_playnite_status_mapping(status, expected, tmp_path):
    from core.external_import import _translate_playnite_game

    game, _ = _translate_playnite_game(
        {"Name": "F95-12345", "CompletionStatusId": "test"},
        {"completionstatuses": {"test": status}},
        str(tmp_path),
    )
    assert game.get("user_state", {}).get("play_status") == expected


def test_playnite_rejects_private_addon_paths_and_symlinks(tmp_path):
    private = tmp_path / "ExtensionsData"
    private.mkdir()
    source = private / "games.db"
    source.write_text('{"cookies":"secret"}')
    with pytest.raises(ValueError, match="library folder"):
        read_external_library("playnite", str(source))
    library = tmp_path / "library"
    library.mkdir()
    (library / "games.db").symlink_to(source)
    with pytest.raises(ValueError, match="library folder"):
        read_external_library("playnite", str(library / "games.db"))


class _InlineThread:
    def __init__(self, target, args=(), daemon=None):
        _ = daemon
        self._run = lambda: target(*args)

    def start(self):
        self._run()


# ---------------------------------------------------------------------------
# 1.3: check_all_updates with a game_ids filter
# ---------------------------------------------------------------------------


def test_check_all_updates_limits_to_given_ids(monkeypatch):
    api = Api()
    monkeypatch.setattr("threading.Thread", _InlineThread)
    monkeypatch.setattr(
        api.scraper, "get_thread_metadata", lambda *_a, **_k: {"success": False}
    )
    captured: list[list[str]] = []

    def fake_check_versions(urls, callback):
        captured.append(list(urls))
        for url in urls:
            callback(url, {"success": True, "version": "2.0"})
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", fake_check_versions)

    alpha = api.add_game("Alpha", "/alpha.sh", "https://f95zone.to/threads/a.1/")
    beta = api.add_game("Beta", "/beta.sh", "https://f95zone.to/threads/b.2/")
    gamma = api.add_game("Gamma", "/gamma.sh", "https://f95zone.to/threads/c.3/")
    assert alpha["id"] is not None and beta["id"] is not None

    result = api.check_all_updates([int(str(alpha["id"])), int(str(gamma["id"]))])
    assert result["success"] is True
    assert result["total"] == 2
    assert len(captured) == 1
    assert "https://f95zone.to/threads/b.2/" not in captured[0]
    assert len(captured[0]) == 2

    result = api.check_all_updates()
    assert result["success"] is True
    assert result["total"] == 3
    assert len(captured) == 2
    assert len(captured[1]) == 3


# ---------------------------------------------------------------------------
# 2.1: shared helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("host_is_windows", "path", "kept"),
    [
        (True, "D:\\Games\\x\\Game.exe", True),
        (True, "D:/Games/x/Game.exe", True),
        (True, "\\\\server\\share\\Game.exe", True),
        (True, "/home/user/game.sh", False),
        (True, "relative/Game.exe", False),
        (True, "", False),
        (False, "/home/user/game.sh", True),
        (False, "~/games/game.sh", True),
        (False, "D:\\Games\\x\\Game.exe", False),
        (False, "C:/Games/x/Game.exe", False),
        (False, "relative/Game.exe", False),
        (False, "", False),
    ],
)
def test_apply_path_rule_keeps_only_host_absolute_paths(
    monkeypatch, host_is_windows, path, kept
):
    monkeypatch.setattr("core.external_import.is_windows", lambda: host_is_windows)
    assert bool(apply_path_rule(path)) is kept


def test_parse_timestamp_handles_seconds_millis_and_iso():
    seconds = parse_timestamp(1700000000)
    assert "2023-11-14" in seconds and seconds.endswith("+00:00")
    assert parse_timestamp(1700000000000) == seconds
    assert parse_timestamp("1700000000") == seconds
    iso = parse_timestamp("2026-01-02T03:04:05Z")
    assert iso.endswith("+00:00") and "2026-01-02" in iso
    assert parse_timestamp(0) == ""
    assert parse_timestamp("") == ""
    assert parse_timestamp("bogus") == ""


def test_sqlite_snapshot_leaves_source_untouched(tmp_path):
    source = tmp_path / "db.sqlite3"
    conn = sqlite3.connect(str(source))
    conn.execute(
        "CREATE TABLE games (id INTEGER PRIMARY KEY, name TEXT, custom INTEGER)"
    )
    conn.execute("INSERT INTO games VALUES (1, 'Game', 0)")
    conn.commit()
    conn.close()
    before_bytes = source.read_bytes()
    before_mtime = source.stat().st_mtime_ns

    backup, stats = read_external_library("f95checker", str(source))

    assert source.read_bytes() == before_bytes
    assert source.stat().st_mtime_ns == before_mtime
    assert len(backup["games"]) == 1
    assert stats["skipped_no_identity"] == 0


# ---------------------------------------------------------------------------
# 2.2: F95Checker reader
# ---------------------------------------------------------------------------


def _write_f95checker_db(
    path,
    games: list[dict[str, Any]],
    *,
    settings_base: dict[str, str] | None = None,
    with_playtime: bool = True,
) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE settings (default_exe_dir TEXT DEFAULT '{}')")
    conn.execute(
        "INSERT INTO settings (default_exe_dir) VALUES (?)",
        (json.dumps(settings_base or {}),),
    )
    columns = (
        "id INTEGER PRIMARY KEY, custom INTEGER DEFAULT NULL, "
        "name TEXT DEFAULT '', developer TEXT DEFAULT '', url TEXT DEFAULT '', "
        "version TEXT DEFAULT '', installed TEXT DEFAULT '', "
        "finished TEXT DEFAULT '', archived INTEGER DEFAULT 0, "
        "executables TEXT DEFAULT '[]', last_launched INTEGER DEFAULT 0, "
        "added_on INTEGER DEFAULT 0"
    )
    if with_playtime:
        columns += ", playtime REAL DEFAULT 0"
    conn.execute(f"CREATE TABLE games ({columns})")
    for game in games:
        keys = ", ".join(game.keys())
        placeholders = ", ".join("?" for _ in game)
        conn.execute(
            f"INSERT INTO games ({keys}) VALUES ({placeholders})",
            tuple(game.values()),
        )
    conn.commit()
    conn.close()


def test_f95checker_reader_mapping(tmp_path, monkeypatch):
    monkeypatch.setattr("core.external_import.is_windows", lambda: False)
    source = tmp_path / "db.sqlite3"
    _write_f95checker_db(
        source,
        [
            {
                "id": 100,
                "custom": 0,
                "name": "Thread Game",
                "developer": "Dev",
                "url": "https://f95zone.to/threads/thread-game.100/",
                "version": "0.8",
                "installed": "0.7",
                "finished": "0.5",
                "archived": 0,
                "executables": json.dumps(["/games/thread/Game.sh"]),
                "last_launched": 1700000000,
                "added_on": 1690000000,
                "playtime": 3600.0,
            },
            {
                "id": 200,
                "custom": 0,
                "name": "Archived Game",
                "developer": "Dev",
                "url": "https://f95zone.to/threads/archived.200/",
                "version": "1.0",
                "installed": "1.0",
                "finished": "1.0",
                "archived": 1,
                "executables": json.dumps(["D:\\Games\\archived\\Game.exe"]),
                "last_launched": 0,
                "added_on": 0,
                "playtime": 0.0,
            },
            {
                "id": -1,
                "custom": 1,
                "name": "Custom game (-1)",
                "developer": "",
                "url": "",
                "version": "",
                "installed": "",
                "finished": "",
                "archived": 0,
                "executables": json.dumps([]),
                "last_launched": 0,
                "added_on": 0,
                "playtime": 0.0,
            },
        ],
    )
    backup, stats = read_external_library("f95checker", str(source))
    assert stats["skipped_no_identity"] == 1
    assert stats["dropped_paths"] == 1
    by_title = {game["metadata"]["title"]: game for game in backup["games"]}
    assert set(by_title) == {"Thread Game", "Archived Game"}

    thread = by_title["Thread Game"]
    assert thread["metadata"]["version"] == "0.7"
    assert thread["metadata"]["latest_version"] == "0.8"
    assert thread["user_state"]["finished_version"] == "0.5"
    assert thread["user_state"]["play_status"] == "Completed"
    assert thread["user_state"]["playtime_seconds"] == 3600
    assert "2023-11-14" in thread["user_state"]["last_played"]
    assert thread["executable_paths"]["exe_path"] == "/games/thread/Game.sh"

    archived = by_title["Archived Game"]
    assert archived["user_state"]["play_status"] == "Archived"
    assert "executable_paths" not in archived


def test_f95checker_reader_relative_exe_on_windows_base(tmp_path, monkeypatch):
    monkeypatch.setattr("core.external_import.is_windows", lambda: True)
    source = tmp_path / "db.sqlite3"
    _write_f95checker_db(
        source,
        [
            {
                "id": 300,
                "custom": 0,
                "name": "Relative Game",
                "developer": "",
                "url": "https://f95zone.to/threads/relative.300/",
                "version": "",
                "installed": "0.1",
                "finished": "",
                "archived": 0,
                "executables": json.dumps(["Sakura/Game.exe", "Sakura/Bonus.exe"]),
                "last_launched": 0,
                "added_on": 0,
            }
        ],
        settings_base={"1": "D:\\Spice", "2": "/home/user/spice"},
        with_playtime=False,
    )
    backup, stats = read_external_library("f95checker", str(source))
    assert stats["dropped_paths"] == 0
    game = backup["games"][0]
    assert "Spice" in game["executable_paths"]["exe_path"]
    assert game["executable_paths"]["exe_path"].endswith("Game.exe")
    assert len(game["launch_targets"]) == 1
    assert game["launch_targets"][0]["exe_path"].endswith("Bonus.exe")
    assert "playtime_seconds" not in game.get("user_state", {})


def test_f95checker_reader_rejects_wrong_file(tmp_path):
    source = tmp_path / "db.sqlite3"
    conn = sqlite3.connect(str(source))
    conn.execute("CREATE TABLE unrelated (id INTEGER)")
    conn.commit()
    conn.close()
    with pytest.raises(Exception, match="not an F95Checker library"):
        read_external_library("f95checker", str(source))


def test_f95checker_reader_rejects_other_game_databases(tmp_path):
    """A database that merely has a games table is not an F95Checker library."""
    source = tmp_path / "wlib-like.db"
    conn = sqlite3.connect(str(source))
    conn.execute("CREATE TABLE games (id INTEGER PRIMARY KEY, title TEXT)")
    conn.executemany(
        "INSERT INTO games (id, title) VALUES (?, ?)",
        [(1, "First local game"), (2, "Second local game")],
    )
    conn.commit()
    conn.close()
    with pytest.raises(Exception, match="not an F95Checker library"):
        read_external_library("f95checker", str(source))


# ---------------------------------------------------------------------------
# 2.3: XLibrary reader
# ---------------------------------------------------------------------------


def _xlink(thread_id: int) -> dict[str, Any]:
    return {
        "providerId": "f95zone",
        "externalId": str(thread_id),
        "url": f"https://f95zone.to/threads/game.{thread_id}/",
        "addedAt": "2026-01-01T00:00:00.000Z",
    }


def _xgame(
    name: str,
    *,
    links: list[dict[str, Any]] | None = None,
    exe: str = "",
    extra_exe: str = "",
    completion: str = "In Progress",
    playtime: int = 0,
    developer: str = "Dev",
) -> dict[str, Any]:
    configs: list[dict[str, Any]] = []
    if exe:
        configs.append(
            {"id": "default", "name": "Main", "type": "exe", "executablePath": exe}
        )
    if extra_exe:
        configs.append(
            {"id": "extra", "name": "Bonus", "type": "exe", "executablePath": extra_exe}
        )
    game: dict[str, Any] = {
        "id": f"uuid-{name}",
        "name": name,
        "developer": developer,
        "externalLinks": links if links is not None else [],
        "completionStatus": completion,
        "totalPlaytime": playtime,
        "createdAt": "2026-02-01T00:00:00.000Z",
        "lastPlayedAt": "2026-03-01T00:00:00.000Z",
        "categoryRatings": {"story": 4, "graphics": 3, "gameplay": 5},
    }
    if configs:
        game["launchSettings"] = {
            "configurations": configs,
            "defaultConfigurationId": "default",
        }
    return game


def _write_xlibrary_live(path, games: list[dict[str, Any]]) -> None:
    payload = {
        "family": "library.games",
        "schemaVersion": 9,
        "documents": [
            {
                "id": game["id"],
                "family": "library.games",
                "schemaVersion": 9,
                "createdAt": "2026-02-01T00:00:00.000Z",
                "updatedAt": "2026-03-01T00:00:00.000Z",
                "data": game,
                "revision": "rev",
            }
            for game in games
        ],
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_xlibrary_reader_live_shapes_and_skip(tmp_path):
    source = tmp_path / "library.games.json"
    steam_only = _xgame("Steam Only", developer="jutsu games")
    steam_only["externalLinks"] = [
        {
            "providerId": "steam",
            "externalId": "503560",
            "url": "https://store.steampowered.com/app/503560/",
            "addedAt": "2026-10-12T20:05:07.221Z",
        }
    ]
    steam_only["launchSettings"] = {
        "configurations": [
            {
                "id": "steam-id",
                "name": "Steam",
                "type": "steam",
                "steamAppId": "503560",
                "steamUrl": "steam://rungameid/503560",
            }
        ],
        "defaultConfigurationId": "steam-id",
    }
    f95_game = _xgame(
        "F95 Game",
        links=[_xlink(500)],
        exe="/games/f95/Game.sh",
        extra_exe="/games/f95/Bonus.sh",
        completion="In Queue",
        playtime=90,
    )
    # The URL thread id wins over a conflicting externalId.
    conflicted = _xgame("Conflicted", links=[_xlink(600)], exe="/games/c/Game.sh")
    conflicted["externalLinks"][0]["externalId"] = "999"
    _write_xlibrary_live(source, [steam_only, f95_game, conflicted])

    backup, stats = read_external_library("xlibrary", str(source))
    assert stats["skipped_no_identity"] == 1
    assert stats["schema_version"] == 9
    by_title = {game["metadata"]["title"]: game for game in backup["games"]}
    assert set(by_title) == {"F95 Game", "Conflicted"}

    f95 = by_title["F95 Game"]
    assert f95["metadata"]["f95_url"] == "https://f95zone.to/threads/500/"
    assert f95["user_state"]["play_status"] == "Plan to Play"
    assert f95["user_state"]["playtime_seconds"] == 90
    assert f95["user_state"]["rating_story"] == 4.0
    assert "rating" not in f95["user_state"]
    assert f95["executable_paths"]["exe_path"] == "/games/f95/Game.sh"
    assert f95["launch_targets"] == [
        {"label": "Bonus", "exe_path": "/games/f95/Bonus.sh"}
    ]
    assert by_title["Conflicted"]["metadata"]["f95_url"] == (
        "https://f95zone.to/threads/600/"
    )


def test_xlibrary_reader_dated_export_and_family_rejection(tmp_path):
    dated = tmp_path / "xlibrary-data-2026-01-01.json"
    dated.write_text(
        json.dumps(
            {
                "games": [_xgame("Exported", links=[_xlink(700)])],
                "settings": {"schemaVersion": 4},
            }
        ),
        encoding="utf-8",
    )
    backup, stats = read_external_library("xlibrary", str(dated))
    assert len(backup["games"]) == 1
    assert stats["schema_version"] == 4

    wrong = tmp_path / "wrong.json"
    wrong.write_text(
        json.dumps({"family": "library.other", "schemaVersion": 9, "documents": []}),
        encoding="utf-8",
    )
    with pytest.raises(Exception, match="not an XLibrary library"):
        read_external_library("xlibrary", str(wrong))


# ---------------------------------------------------------------------------
# 2.4: Atlas reader
# ---------------------------------------------------------------------------


def _write_atlas_db(path) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE games (record_id INTEGER PRIMARY KEY, title TEXT NOT NULL, "
        "creator TEXT NOT NULL, engine TEXT, last_played_r INTEGER DEFAULT 0, "
        "total_playtime INTEGER DEFAULT 0, date_added INTEGER DEFAULT 0, "
        "playstate TEXT, selected_version_id INTEGER)"
    )
    conn.execute(
        "CREATE TABLE versions (record_id INTEGER, version TEXT, game_path TEXT, "
        "exec_path TEXT, date_added INTEGER, playstate TEXT)"
    )
    conn.execute("CREATE TABLE f95_zone_mappings (record_id INTEGER, f95_id INTEGER)")
    conn.execute(
        "CREATE TABLE game_personal_ratings (record_id INTEGER PRIMARY KEY, "
        "story INTEGER, graphics INTEGER, gameplay INTEGER)"
    )
    conn.execute(
        "INSERT INTO games VALUES (1, 'Atlas Game', 'Creator', 'Unity', 1700000000, "
        "90, 1690000000, 'dropped', NULL)"
    )
    conn.execute(
        "INSERT INTO versions VALUES (1, '0.1', '/games/atlas', 'Game-v1.sh', "
        "1690000000, 'played')"
    )
    conn.execute(
        "INSERT INTO versions VALUES (1, '0.2', '/games/atlas', 'Game-v2.sh', "
        "1695000000, 'played')"
    )
    conn.execute("INSERT INTO f95_zone_mappings VALUES (1, 800)")
    conn.execute("INSERT INTO game_personal_ratings VALUES (1, 8, 7, 9)")
    conn.execute(
        "INSERT INTO games VALUES (2, 'Loose Files', 'Someone', '', 0, 0, 0, "
        "'planned', NULL)"
    )
    conn.execute(
        "INSERT INTO versions VALUES (2, '1.0', '/games/loose', 'Play.sh', 0, '')"
    )
    conn.commit()
    conn.close()


def test_atlas_reader_mapping(tmp_path):
    source = tmp_path / "data.db"
    _write_atlas_db(source)
    backup, stats = read_external_library("atlas", str(source))
    assert stats["skipped_no_identity"] == 0
    assert stats["dropped_paths"] == 0
    by_title = {game["metadata"]["title"]: game for game in backup["games"]}
    assert set(by_title) == {"Atlas Game", "Loose Files"}

    game = by_title["Atlas Game"]
    assert game["metadata"]["f95_url"] == "https://f95zone.to/threads/800/"
    assert game["metadata"]["version"] == "0.2"
    assert "latest_version" not in game["metadata"]
    assert game["user_state"]["play_status"] == "Archived"
    assert game["user_state"]["playtime_seconds"] == 5400
    assert game["user_state"]["rating_story"] == 8.0
    assert game["executable_paths"]["exe_path"] == "/games/atlas/Game-v2.sh"
    assert game["launch_targets"] == [
        {"label": "v0.1", "exe_path": "/games/atlas/Game-v1.sh"}
    ]

    loose = by_title["Loose Files"]
    assert "f95_url" not in loose["metadata"]
    assert loose["user_state"]["play_status"] == "Plan to Play"
    assert loose["executable_paths"]["exe_path"] == "/games/loose/Play.sh"


def test_atlas_reader_rejects_other_game_databases(tmp_path):
    """A database that merely has a games table is not an Atlas library."""
    source = tmp_path / "other.db"
    conn = sqlite3.connect(str(source))
    conn.execute("CREATE TABLE games (record_id INTEGER PRIMARY KEY, title TEXT)")
    conn.executemany(
        "INSERT INTO games (record_id, title) VALUES (?, ?)",
        [(1, "First local game"), (2, "Second local game")],
    )
    conn.commit()
    conn.close()
    with pytest.raises(Exception, match="not an Atlas library"):
        read_external_library("atlas", str(source))


# ---------------------------------------------------------------------------
# f69 reader
# ---------------------------------------------------------------------------


@pytest.fixture
def _host_paths(monkeypatch):
    # f69 fixtures point at real temp folders, so keep the host's own rule.
    monkeypatch.setattr("core.external_import.is_windows", host_platform.is_windows)


def _write_f69_db(path, install_root) -> None:
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE _schema_version (id INTEGER PRIMARY KEY, hash TEXT NOT NULL,
          applied_at INTEGER NOT NULL);
        CREATE TABLE games (f95_thread_id INTEGER PRIMARY KEY, name TEXT NOT NULL,
          developer TEXT, completion_status TEXT NOT NULL DEFAULT 'not_started',
          engine TEXT NOT NULL DEFAULT 'unknown', latest_version TEXT,
          default_install_id TEXT, last_played_at INTEGER,
          total_playtime_s INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL,
          dev_status TEXT NOT NULL DEFAULT 'unknown');
        CREATE TABLE installs (id TEXT PRIMARY KEY, game_thread_id INTEGER NOT NULL,
          version TEXT NOT NULL, install_path TEXT NOT NULL UNIQUE, executable TEXT,
          launch_args TEXT, recipe_id TEXT NOT NULL, installed_at INTEGER NOT NULL,
          name TEXT, source TEXT NOT NULL DEFAULT 'recipe', archive_sha256 TEXT);
        CREATE TABLE user_labels (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
          color TEXT);
        CREATE TABLE game_labels (game_thread_id INTEGER NOT NULL,
          label_id INTEGER NOT NULL, PRIMARY KEY (game_thread_id, label_id));
        INSERT INTO _schema_version VALUES (1, 'a', 0), (23, 'b', 0);
        INSERT INTO user_labels VALUES (1, 'Favorites', NULL), (2, 'Backlog', NULL);
        """
    )
    v1 = install_root / "Game-0.1"
    v2 = install_root / "Game-0.2"
    custom = install_root / "Custom"
    for folder in (v1, v2, custom):
        folder.mkdir(parents=True)
    (v1 / "Game.sh").write_text("#!/bin/sh\n")
    (v2 / "Game.sh").write_text("#!/bin/sh\n")
    (custom / "Start.exe").write_bytes(b"MZ")
    conn.execute(
        "INSERT INTO games VALUES (900, 'f69 Game', 'Dev', 'replaying', 'renpy', "
        "'0.3', 'inst-v2', 1700000000, 3600, 1690000000, 'completed')"
    )
    conn.execute(
        "INSERT INTO installs VALUES ('inst-v1', 900, '0.1', ?, NULL, NULL, 'r', "
        "1690000000, NULL, 'manual', NULL)",
        (str(v1),),
    )
    conn.execute(
        "INSERT INTO installs VALUES ('inst-v2', 900, '0.2', ?, NULL, NULL, 'r', "
        "1680000000, 'Modded', 'manual', NULL)",
        (str(v2),),
    )
    conn.execute("INSERT INTO game_labels VALUES (900, 1), (900, 2)")
    # Custom game: high-bit synthetic thread id stored as a negative integer.
    conn.execute(
        "INSERT INTO games VALUES (-42, 'My Custom', NULL, 'not_started', 'other', "
        "NULL, NULL, NULL, 0, 1690000000, 'unknown')"
    )
    conn.execute(
        "INSERT INTO installs VALUES ('inst-c', -42, '1.0', ?, 'Start.exe', NULL, "
        "'r', 1690000000, NULL, 'manual', NULL)",
        (str(custom),),
    )
    # Custom game with nothing launchable has no identity and is skipped.
    conn.execute(
        "INSERT INTO games VALUES (-7, 'Orphan', NULL, 'not_started', 'unknown', "
        "NULL, NULL, NULL, 0, 1690000000, 'unknown')"
    )
    conn.execute(
        "INSERT INTO installs VALUES ('inst-o', -7, '1.0', ?, 'missing.exe', NULL, "
        "'r', 1690000000, NULL, 'manual', NULL)",
        (str(install_root),),
    )
    conn.commit()
    conn.close()


def test_f69_reader_mapping(tmp_path, _host_paths):
    source = tmp_path / "f69.db"
    games_root = tmp_path / "games"
    _write_f69_db(source, games_root)
    backup, stats = read_external_library("f69", str(source))
    assert stats["skipped_no_identity"] == 1
    assert stats["dropped_paths"] == 1
    assert stats["schema_version"] == "23"
    assert backup["app"] == {"name": "f69"}
    by_title = {game["metadata"]["title"]: game for game in backup["games"]}
    assert set(by_title) == {"f69 Game", "My Custom"}

    game = by_title["f69 Game"]
    assert game["metadata"] == {
        "title": "f69 Game",
        "f95_url": "https://f95zone.to/threads/900/",
        "developer": "Dev",
        "engine": "Ren'Py",
        "version": "0.2",
        "latest_version": "0.3",
        "thread_completed": 1,
    }
    assert game["user_state"]["play_status"] == "Playing"
    assert game["user_state"]["playtime_seconds"] == 3600
    assert game["user_state"]["collections"] == ["Backlog", "Favorites"]
    assert game["user_state"]["last_played"].startswith("2023-11-14")
    assert game["executable_paths"]["exe_path"] == str(
        games_root / "Game-0.2" / "Game.sh"
    )
    assert game["launch_targets"] == [
        {"label": "v0.1", "exe_path": str(games_root / "Game-0.1" / "Game.sh")}
    ]

    custom = by_title["My Custom"]
    assert "f95_url" not in custom["metadata"]
    assert custom["metadata"]["engine"] == "Others"
    assert "play_status" not in custom.get("user_state", {})
    assert custom["executable_paths"]["exe_path"] == str(
        games_root / "Custom" / "Start.exe"
    )


def test_f69_reader_rejects_wrong_file(tmp_path):
    source = tmp_path / "other.db"
    conn = sqlite3.connect(str(source))
    conn.execute("CREATE TABLE games (id INTEGER PRIMARY KEY, title TEXT)")
    conn.commit()
    conn.close()
    with pytest.raises(Exception, match="not an f69 library"):
        read_external_library("f69", str(source))


@pytest.mark.parametrize("default", ["false", "true"])
def test_external_import_uses_sandbox_default(tmp_path, default):
    update_setting("sandbox_new_games", default)
    source = tmp_path / "f95checker.db"
    _write_f95checker_db(source, [{"id": 123, "name": "Imported game"}])
    result = import_external_library("f95checker", str(source))
    assert result["created"] == 1
    assert get_all_games()[0]["sandbox_enabled"] == int(default == "true")


@pytest.mark.parametrize("default", ["false", "true"])
def test_external_import_uses_block_network_default_and_keeps_existing(
    tmp_path, default, monkeypatch
):
    monkeypatch.setattr("core.database.is_windows", lambda: False)
    existing_id = add_game(
        "Existing game",
        "/existing",
        f95_url="https://f95zone.to/threads/existing.100/",
        block_network=(default != "true"),
    )
    update_setting("sandbox_new_games", "false")
    update_setting("block_network_new_games", default)
    source = tmp_path / "f95checker.db"
    _write_f95checker_db(
        source,
        [
            {"id": 100, "name": "Existing game"},
            {"id": 123, "name": "Imported game"},
        ],
    )
    result = import_external_library("f95checker", str(source))
    assert result["created"] == 1
    assert result["updated"] == 1
    games = {game["title"]: game for game in get_all_games()}
    assert games["Imported game"]["block_network"] == int(default == "true")
    assert games["Existing game"]["id"] == existing_id
    assert games["Existing game"]["block_network"] == int(default != "true")


@pytest.mark.parametrize("sandbox_default", ["false", "true"])
def test_external_import_block_network_default_requires_sandbox_on_windows(
    tmp_path, sandbox_default, monkeypatch
):
    monkeypatch.setattr("core.database.is_windows", lambda: True)
    update_setting("sandbox_new_games", sandbox_default)
    update_setting("block_network_new_games", "true")
    source = tmp_path / "f95checker.db"
    _write_f95checker_db(source, [{"id": 456, "name": "Imported win"}])
    result = import_external_library("f95checker", str(source))
    assert result["created"] == 1
    game = get_all_games()[0]
    expected = int(sandbox_default == "true")
    assert game["sandbox_enabled"] == expected
    assert game["block_network"] == expected


def test_f69_import_creates_games_with_collections(tmp_path, _host_paths):
    source = tmp_path / "f69.db"
    _write_f69_db(source, tmp_path / "games")
    result = import_external_library("f69", str(source))
    assert result["created"] == 2
    assert result["skipped_no_identity"] == 1
    games = {game["title"]: game for game in get_all_games()}
    assert set(games) == {"f69 Game", "My Custom"}
    imported = games["f69 Game"]
    assert imported["play_status"] == "Playing"
    assert imported["collections"] == ["Backlog", "Favorites"]


def test_import_succeeds_when_collection_registration_fails(
    tmp_path, monkeypatch, _host_paths
):
    """Games are already saved; a collection registry failure is not fatal."""
    from core import database

    source = tmp_path / "f69.db"
    _write_f69_db(source, tmp_path / "games")

    def fail(name, game_id=None):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(database, "create_collection", fail)
    result = import_external_library("f69", str(source))
    assert result["created"] == 2
    assert {game["title"] for game in get_all_games()} == {"f69 Game", "My Custom"}


def test_locate_f69_library_uses_xdg_data_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    staged = tmp_path / "data" / "f69" / "f69.db"
    staged.parent.mkdir(parents=True)
    staged.write_bytes(b"fake")
    found = locate_external_library("f69")
    assert found["path"] == str(staged)


# ---------------------------------------------------------------------------
# 2.5: locate_external_library
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("host_is_windows", [False, True])
def test_locate_external_library_found_and_missing(
    tmp_path, monkeypatch, host_is_windows
):
    monkeypatch.setattr("core.external_import.is_windows", lambda: host_is_windows)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    # A real Atlas install under Program Files must not count as found.
    monkeypatch.setenv("PROGRAMFILES", str(tmp_path / "Program Files"))

    if host_is_windows:
        staged = tmp_path / "f95checker" / "db.sqlite3"
    else:
        staged = tmp_path / ".config" / "f95checker" / "db.sqlite3"
    staged.parent.mkdir(parents=True)
    staged.write_bytes(b"fake")

    found = locate_external_library("f95checker")
    assert found["path"] == str(staged)
    assert found["checked"]

    missing = locate_external_library("atlas")
    assert missing["path"] == ""
    assert missing["checked"]


def test_locate_external_library_flatpak_uses_host_xdg_folders(tmp_path, monkeypatch):
    monkeypatch.setattr("core.external_import.is_windows", lambda: False)
    monkeypatch.setattr(host_platform, "is_flatpak", lambda: True)
    home = tmp_path / "home"
    sandbox_root = home / ".var" / "app" / "io.github.kirin_3.wLib"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(sandbox_root / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(sandbox_root / "data"))
    monkeypatch.delenv("HOST_XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("HOST_XDG_DATA_HOME", raising=False)

    # Atlas is found under the host ~/.config, ignoring the sandbox XDG_CONFIG_HOME.
    atlas_db = home / ".config" / "atlas" / "data" / "data.db"
    atlas_db.parent.mkdir(parents=True)
    atlas_db.write_bytes(b"fake")
    atlas = locate_external_library("atlas")
    assert atlas["path"] == str(atlas_db)
    assert all("io.github.kirin_3.wLib" not in path for path in atlas["checked"])

    # f69 is found under HOST_XDG_DATA_HOME, ignoring the sandbox XDG_DATA_HOME.
    host_data = tmp_path / "host-xdg-data"
    monkeypatch.setenv("HOST_XDG_DATA_HOME", str(host_data))
    f69_db = host_data / "f69" / "f69.db"
    f69_db.parent.mkdir(parents=True)
    f69_db.write_bytes(b"fake")
    f69 = locate_external_library("f69")
    assert f69["path"] == str(f69_db)

    # LewdCorner Launcher checked paths contain no ~/.var/app/io.github.kirin_3.wLib.
    monkeypatch.delenv("HOST_XDG_DATA_HOME", raising=False)
    lc = locate_external_library("lewdcorner_launcher")
    assert lc["checked"] == [
        str(home / ".local" / "share" / "com.lewdcorner.checker" / "library.json")
    ]
    assert all("io.github.kirin_3.wLib" not in path for path in lc["checked"])


# ---------------------------------------------------------------------------
# 3.1: inspect/import entry points
# ---------------------------------------------------------------------------


def _preview_fixture(path) -> None:
    games = []
    for thread_id in (11, 12, 13):
        games.append(_xgame(f"Matched {thread_id}", links=[_xlink(thread_id)]))
    for thread_id in range(21, 27):
        games.append(_xgame(f"New {thread_id}", links=[_xlink(thread_id)]))
    steam_only = _xgame("Steam Only")
    steam_only["externalLinks"] = [
        {
            "providerId": "steam",
            "externalId": "1",
            "url": "https://store.steampowered.com/app/1/",
            "addedAt": "2026-01-01T00:00:00.000Z",
        }
    ]
    games.append(steam_only)
    _write_xlibrary_live(path, games)


def test_inspect_external_library_preview_counts(tmp_path):
    for thread_id in (11, 12, 13):
        add_game(
            f"Existing {thread_id}",
            f"/existing/{thread_id}.sh",
            f95_url=f"https://f95zone.to/threads/game.{thread_id}/",
        )
    source = tmp_path / "library.games.json"
    _preview_fixture(source)

    preview = inspect_external_library("xlibrary", str(source))
    counts = preview["counts"]
    assert counts["new_games"] == 6
    assert counts["matched_games"] == 3
    assert counts["skipped_no_identity"] == 1
    assert counts["total_games"] == 10
    assert preview["schema_version"] == 9
    assert len(get_all_games()) == 3


def test_import_external_library_rolls_back_on_write_failure(tmp_path, monkeypatch):
    local_id = add_game("Safe", "/safe.sh")
    assert local_id is not None
    source = tmp_path / "library.games.json"
    _write_xlibrary_live(
        source,
        [_xgame("New A", links=[_xlink(901)]), _xgame("New B", links=[_xlink(902)])],
    )

    import sqlite3 as sqlite3_module
    from core import library_backup as backup_module

    calls = {"count": 0}
    real_insert = backup_module._insert_game

    def failing_insert(cursor, fields, **kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise sqlite3_module.IntegrityError("forced failure")
        return real_insert(cursor, fields, **kwargs)

    monkeypatch.setattr(backup_module, "_insert_game", failing_insert)
    with pytest.raises(sqlite3_module.IntegrityError):
        import_external_library("xlibrary", str(source), {"merge_mode": "fill_missing"})

    games = get_all_games()
    assert len(games) == 1
    assert games[0]["title"] == "Safe"


def test_overwrite_keeps_fields_the_source_does_not_track(tmp_path):
    from contextlib import closing

    from core.database import get_connection

    url = "https://f95zone.to/threads/foo.77/"
    local_id = add_game("Foo", "/old/foo.sh", f95_url=url, developer="Bar")
    assert local_id is not None
    with closing(get_connection()) as conn:
        conn.execute(
            "UPDATE games SET playtime_seconds = 18000 WHERE id = ?", (local_id,)
        )
        conn.commit()
    source = tmp_path / "db.sqlite3"
    # A hand-added F95Checker game: no thread URL, no playtime column.
    _write_f95checker_db(
        source,
        [
            {
                "id": -1,
                "custom": 1,
                "name": "Foo",
                "developer": "Bar",
                "executables": json.dumps(["/new/foo.sh"]),
            },
            {
                "id": -2,
                "custom": 1,
                "name": "Local Only",
                "executables": json.dumps(["/games/local.sh"]),
            },
        ],
        with_playtime=False,
    )

    result = import_external_library(
        "f95checker", str(source), {"merge_mode": "overwrite"}
    )

    assert result["updated"] == 1 and result["created"] == 1
    games = {game["title"]: game for game in get_all_games()}
    assert games["Foo"]["f95_url"] == url
    assert games["Foo"]["playtime_seconds"] == 18000
    assert games["Foo"]["exe_path"] == "/new/foo.sh"
    assert games["Local Only"]["f95_url"] == ""


# ---------------------------------------------------------------------------
# 3.2: Api methods
# ---------------------------------------------------------------------------


def _stub_update_check(monkeypatch, api: Api) -> list[list[str]]:
    monkeypatch.setattr("threading.Thread", _InlineThread)
    monkeypatch.setattr(
        api.scraper, "get_thread_metadata", lambda *_a, **_k: {"success": False}
    )
    captured: list[list[str]] = []

    def fake_check_versions(urls, callback):
        captured.append(list(urls))
        for url in urls:
            callback(url, {"success": True, "version": "2.0"})
        return {}

    monkeypatch.setattr(api.scraper, "check_versions", fake_check_versions)
    return captured


def test_api_import_external_library_metadata_check_started(tmp_path, monkeypatch):
    api = Api()
    captured = _stub_update_check(monkeypatch, api)
    add_game("Unrelated", "/unrelated.sh", "https://f95zone.to/threads/z.999/")
    source = tmp_path / "library.games.json"
    _write_xlibrary_live(
        source,
        [
            _xgame("Imported A", links=[_xlink(911)], exe="/games/a/Game.sh"),
            _xgame("Imported B", links=[_xlink(912)]),
        ],
    )
    result = api.import_external_library(
        "xlibrary", str(source), {"merge_mode": "fill_missing"}
    )
    assert result["success"] is True
    assert result["created"] == 2
    assert result["metadata_check"] == "started"
    assert len(captured) == 1
    assert "https://f95zone.to/threads/z.999/" not in captured[0]
    assert len(captured[0]) == 2


def test_api_import_external_library_metadata_check_busy(tmp_path, monkeypatch):
    api = Api()
    captured = _stub_update_check(monkeypatch, api)
    api._update_running = True
    try:
        source = tmp_path / "library.games.json"
        _write_xlibrary_live(source, [_xgame("Imported", links=[_xlink(921)])])
        result = api.import_external_library("xlibrary", str(source), {})
    finally:
        api._update_running = False
    assert result["success"] is True
    assert result["created"] == 1
    assert result["metadata_check"] == "busy"
    assert captured == []


def test_api_import_external_library_metadata_check_none(tmp_path, monkeypatch):
    api = Api()
    captured = _stub_update_check(monkeypatch, api)
    source = tmp_path / "library.games.json"
    local_game = _xgame("Local Only", exe="/games/local/Game.sh")
    local_game["externalLinks"] = []
    _write_xlibrary_live(source, [local_game])
    result = api.import_external_library("xlibrary", str(source), {})
    assert result["success"] is True
    assert result["created"] == 1
    assert result["metadata_check"] == "none"
    assert captured == []


def test_api_detect_and_browse_external_library(tmp_path, monkeypatch):
    api = Api()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    staged = tmp_path / "xlibrary" / "canonical" / "library.games.json"
    staged.parent.mkdir(parents=True)
    staged.write_text("{}", encoding="utf-8")

    detected = api.detect_external_library("xlibrary")
    assert detected["success"] is True
    assert detected["path"] == str(staged)

    assert api.detect_external_library("bogus")["success"] is False
    assert (
        api.inspect_external_library("xlibrary", str(tmp_path / "missing.json"))[
            "success"
        ]
        is False
    )

    monkeypatch.setattr(api, "_browse_linux_dialog", lambda *a, **k: "/picked.json")
    monkeypatch.setattr(api, "_browse_qt_dialog", lambda *a, **k: "/picked.json")
    assert api.browse_external_library_file("xlibrary", "") == "/picked.json"
    assert api.browse_external_library_file("bogus", "") == ""


# ---------------------------------------------------------------------------
# Fixed bugs: external import robustness
# ---------------------------------------------------------------------------


def test_xlibrary_non_utf8_reports_invalid_source(tmp_path):
    from core.backup_format import BackupValidationError

    source = tmp_path / "library.games.json"
    payload = {
        "family": "library.games",
        "schemaVersion": 9,
        "documents": [
            {
                "id": "1",
                "family": "library.games",
                "schemaVersion": 9,
                "createdAt": "2026-01-01T00:00:00Z",
                "updatedAt": "2026-01-01T00:00:00Z",
                "data": {
                    "id": "1",
                    "name": "Caf\u00e9",
                    "externalLinks": [
                        {
                            "providerId": "f95zone",
                            "externalId": "123",
                            "url": "https://f95zone.to/threads/game.123/",
                        }
                    ],
                },
            }
        ],
    }
    # latin-1 byte 0xe9 is invalid UTF-8; must surface as invalid_source,
    # not a raw UnicodeDecodeError.
    source.write_bytes(json.dumps(payload, ensure_ascii=False).encode("latin-1"))
    with pytest.raises(BackupValidationError, match="not an XLibrary library"):
        read_external_library("xlibrary", str(source))


def test_xlibrary_accepts_utf8_bom(tmp_path):
    source = tmp_path / "library.games.json"
    payload = {
        "family": "library.games",
        "schemaVersion": 9,
        "documents": [
            {
                "id": "1",
                "family": "library.games",
                "schemaVersion": 9,
                "createdAt": "2026-01-01T00:00:00Z",
                "updatedAt": "2026-01-01T00:00:00Z",
                "data": _xgame("BOM Game", links=[_xlink(801)]),
            }
        ],
    }
    source.write_bytes(b"\xef\xbb\xbf" + json.dumps(payload).encode("utf-8"))
    backup, _stats = read_external_library("xlibrary", str(source))
    assert len(backup["games"]) == 1
    assert backup["games"][0]["metadata"]["title"] == "BOM Game"


def test_apply_path_rule_rejects_windows_drive_relative(monkeypatch):
    monkeypatch.setattr("core.external_import.is_windows", lambda: True)
    # Drive-relative paths are not absolute and must not be kept.
    assert apply_path_rule("C:Games\\Game.exe") == ""
    assert apply_path_rule("C:") == ""
    # Sanity: real absolute Windows paths are still kept.
    assert apply_path_rule("D:\\Games\\x\\Game.exe") != ""
    assert apply_path_rule("\\\\server\\share\\Game.exe") != ""


def test_overwrite_preserves_title_when_source_title_missing(tmp_path):
    url = "https://f95zone.to/threads/game.555/"
    local_id = add_game("Real Title", "/real/game.sh", f95_url=url)
    assert local_id is not None
    source = tmp_path / "library.games.json"
    nameless = _xgame("Whatever", links=[_xlink(555)])
    nameless["name"] = ""
    _write_xlibrary_live(source, [nameless])
    from core.library_backup import import_external_library as run_import

    result = run_import("xlibrary", str(source), {"merge_mode": "overwrite"})
    assert result["updated"] == 1 and result["created"] == 0
    games = {game["title"]: game for game in get_all_games()}
    assert "Real Title" in games
    assert "Imported Game" not in games


def test_sqlite_copy_failure_reports_read_failed(tmp_path, monkeypatch):
    import sqlite3 as sqlite3_module

    from core.backup_format import BackupValidationError

    for source_name, table in (("f95checker", "games"), ("atlas", "games")):
        source = tmp_path / f"{source_name}.db"
        conn = sqlite3_module.connect(str(source))
        conn.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)")
        conn.commit()
        conn.close()
        monkeypatch.setattr(
            "core.external_import._backup_sqlite_snapshot",
            lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")),
        )
        with pytest.raises(BackupValidationError, match="Could not read"):
            read_external_library(source_name, str(source))
        monkeypatch.undo()


def test_xlibrary_deeply_nested_reports_invalid_source(tmp_path):
    from core.backup_format import BackupValidationError

    source = tmp_path / "library.games.json"
    depth = 5000
    source.write_text('{"a":' * depth + "0" + "}" * depth, encoding="utf-8")
    with pytest.raises(BackupValidationError, match="not an XLibrary library"):
        read_external_library("xlibrary", str(source))


def test_f95checker_deeply_nested_json_does_not_crash(tmp_path):
    nested_array = "[" * 5000 + "]" * 5000
    nested_object = '{"a":' * 5000 + "0" + "}" * 5000
    source = tmp_path / "db.sqlite3"
    conn = sqlite3.connect(str(source))
    conn.execute("CREATE TABLE settings (default_exe_dir TEXT DEFAULT '{}')")
    conn.execute("INSERT INTO settings VALUES (?)", (nested_object,))
    conn.execute(
        "CREATE TABLE games (id INTEGER PRIMARY KEY, custom INTEGER, "
        "name TEXT, url TEXT, executables TEXT, "
        "last_launched INTEGER DEFAULT 0, added_on INTEGER DEFAULT 0)"
    )
    conn.execute(
        "INSERT INTO games VALUES (100, 0, 'Deep', "
        "'https://f95zone.to/threads/deep.100/', ?, 0, 0)",
        (nested_array,),
    )
    conn.commit()
    conn.close()
    backup, _stats = read_external_library("f95checker", str(source))
    assert len(backup["games"]) == 1
    assert backup["games"][0]["metadata"]["title"] == "Deep"


def test_nonfinite_and_huge_playtime_is_omitted(tmp_path):
    source = tmp_path / "library.games.json"
    huge = _xgame("Huge", links=[_xlink(931)])
    huge["totalPlaytime"] = 10**30
    infinite = _xgame("Infinite", links=[_xlink(932)])
    infinite["totalPlaytime"] = float("inf")
    _write_xlibrary_live(source, [huge, infinite])
    backup, _stats = read_external_library("xlibrary", str(source))
    by_title = {game["metadata"]["title"]: game for game in backup["games"]}
    assert "playtime_seconds" not in by_title["Huge"].get("user_state", {})
    assert "playtime_seconds" not in by_title["Infinite"].get("user_state", {})

    from core.library_backup import import_external_library as run_import

    result = run_import("xlibrary", str(source), {"merge_mode": "overwrite"})
    assert result["created"] == 2
    games = {game["title"]: game for game in get_all_games()}
    assert games["Huge"]["playtime_seconds"] == 0
    assert games["Infinite"]["playtime_seconds"] == 0


def test_sqlite_nonfinite_playtime_is_omitted(tmp_path):
    f95_source = tmp_path / "f95.db"
    _write_f95checker_db(
        f95_source,
        [
            {
                "id": 941,
                "custom": 0,
                "name": "F95 Inf",
                "url": "https://f95zone.to/threads/inf.941/",
                "executables": json.dumps(["/games/inf/Game.sh"]),
                "playtime": float("inf"),
            }
        ],
    )
    backup, _stats = read_external_library("f95checker", str(f95_source))
    assert "playtime_seconds" not in backup["games"][0].get("user_state", {})

    atlas_source = tmp_path / "atlas.db"
    conn = sqlite3.connect(str(atlas_source))
    conn.execute(
        "CREATE TABLE games (record_id INTEGER PRIMARY KEY, title TEXT, "
        "creator TEXT, engine TEXT, last_played_r REAL DEFAULT 0, "
        "total_playtime REAL DEFAULT 0, date_added INTEGER DEFAULT 0, "
        "playstate TEXT, selected_version_id INTEGER)"
    )
    conn.execute(
        "CREATE TABLE versions (record_id INTEGER, version TEXT, "
        "game_path TEXT, exec_path TEXT, date_added INTEGER, playstate TEXT)"
    )
    conn.execute(
        "INSERT INTO games VALUES (1, 'Atlas Inf', 'Creator', '', 0, ?, 0, "
        "'played', NULL)",
        (float("inf"),),
    )
    conn.execute(
        "INSERT INTO versions VALUES (1, '0.1', '/games/atlas', 'Game.sh', 0, 'played')"
    )
    conn.commit()
    conn.close()
    backup, _stats = read_external_library("atlas", str(atlas_source))
    assert "playtime_seconds" not in backup["games"][0].get("user_state", {})


def test_playnite_unfinished_write_asks_to_close_playnite(tmp_path):
    """A LiteDB recovery flag means Playnite crashed or is writing: source_locked."""
    from core.backup_format import BackupValidationError

    library = tmp_path / "library"
    shutil.copytree(PLAYNITE_FIXTURE, library)
    database = library / "games.db"
    data = bytearray(database.read_bytes())
    # HeaderPage.Recovery is the last byte of the first page.
    data[4095] = 1
    database.write_bytes(data)
    with pytest.raises(BackupValidationError) as exc:
        read_external_library("playnite", str(database))
    assert exc.value.error_code == "source_locked"
    assert "Close Playnite" in str(exc.value)


def test_playnite_encrypted_library_reports_unsupported_encryption(tmp_path):
    from core.backup_format import BackupValidationError

    library = tmp_path / "library"
    shutil.copytree(PLAYNITE_FIXTURE, library)
    database = library / "games.db"
    data = bytearray(database.read_bytes())
    # HeaderPage.Password is a 20-byte block after the 65-byte page prefix.
    data[65] = 1
    database.write_bytes(data)
    with pytest.raises(BackupValidationError, match="Encrypted Playnite"):
        read_external_library("playnite", str(database))


def test_playnite_string_enum_play_actions_are_imported(tmp_path, monkeypatch):
    """Real Playnite databases store GameAction.Type as "File", not 0."""
    from core.external_import import _translate_playnite_game

    monkeypatch.setattr("core.external_import.is_windows", lambda: False)
    game, dropped = _translate_playnite_game(
        {
            "Name": "F95-12345",
            "InstallDirectory": "/opt/games/sakura",
            "GameActions": [
                {
                    "Name": "Play",
                    "Type": "File",
                    "IsPlayAction": True,
                    "Path": "{InstallDir}/game.sh",
                },
                {
                    "Name": "Play (32-bit)",
                    "Type": "File",
                    "IsPlayAction": True,
                    "Path": "{InstallDir}/game32.sh",
                },
                {
                    "Name": "Store",
                    "Type": "URL",
                    "IsPlayAction": True,
                    "Path": "https://example.com",
                },
            ],
        },
        {},
        str(tmp_path),
    )
    assert game is not None
    assert dropped == 0
    assert game["executable_paths"]["exe_path"] == "/opt/games/sakura/game.sh"
    assert game["launch_targets"] == [
        {"label": "Play (32-bit)", "exe_path": "/opt/games/sakura/game32.sh"}
    ]


def test_playnite_skips_unrecognized_links():
    from core.external_import import _translate_playnite_game

    game, _dropped = _translate_playnite_game(
        {
            "Name": "Known Game",
            "Links": [
                {"Name": "F95zone", "Url": "https://f95zone.to/threads/12345"},
                {"Name": "Forum", "Url": "https://example.com/threads/1"},
                {"Name": "VNDB", "Url": "https://vndb.org/v1234"},
            ],
        },
        {},
        "/tmp",
    )
    assert game is not None
    assert game["metadata"]["links"] == [
        {"source": "vndb", "id": "v1234", "url": "https://vndb.org/v1234"}
    ]


def test_xlibrary_reader_imports_store_links_and_link_only_games(tmp_path):
    source = tmp_path / "library.games.json"
    dlsite_only = _xgame("DLsite Only")
    dlsite_only["externalLinks"] = [
        {
            "providerId": "dlsite",
            "externalId": "RJ123456",
            "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ123456.html",
        }
    ]
    linked = _xgame("Linked", links=[_xlink(950)])
    linked["externalLinks"].append(
        {
            "providerId": "vndb",
            "externalId": "v4321",
            "url": "https://vndb.org/v4321",
        }
    )
    linked["externalLinks"].append(
        {"providerId": "other", "externalId": "", "url": "https://example.com/x"}
    )
    _write_xlibrary_live(source, [dlsite_only, linked])

    backup, stats = read_external_library("xlibrary", str(source))
    assert stats["skipped_no_identity"] == 0
    by_title = {game["metadata"]["title"]: game for game in backup["games"]}
    assert by_title["DLsite Only"]["metadata"]["links"] == [
        {
            "source": "dlsite",
            "id": "RJ123456",
            "url": "https://www.dlsite.com/maniax/work/=/product_id/RJ123456.html",
        }
    ]
    assert by_title["Linked"]["metadata"]["links"] == [
        {"source": "vndb", "id": "v4321", "url": "https://vndb.org/v4321"}
    ]

    from core.library_backup import import_external_library as run_import

    result = run_import("xlibrary", str(source), {"merge_mode": "overwrite"})
    assert result["created"] == 2
    games = {game["title"]: game for game in get_all_games()}
    assert games["DLsite Only"]["f95_url"] == ""
    assert games["DLsite Only"]["exe_path"] == ""


@pytest.mark.parametrize(
    "name",
    [
        "library#1.db",
        # Windows does not allow "?" in file names.
        pytest.param(
            "what?.db",
            marks=pytest.mark.skipif(
                os.name == "nt", reason="not a valid Windows file name"
            ),
        ),
        "100%.db",
    ],
)
def test_open_snapshot_reads_files_with_uri_characters_in_the_name(tmp_path, name):
    from core.external_import import open_snapshot

    source = tmp_path / name
    with sqlite3.connect(source) as conn:
        conn.execute("CREATE TABLE games (title TEXT)")
        conn.execute("INSERT INTO games VALUES ('Demo')")
    conn.close()

    with open_snapshot(str(source)) as snapshot:
        assert [
            row["title"] for row in snapshot.execute("SELECT title FROM games")
        ] == ["Demo"]
        with pytest.raises(sqlite3.OperationalError):
            snapshot.execute("INSERT INTO games VALUES ('x')")


def test_atlas_import_keeps_lc_and_matches_lc_only(tmp_path):
    source = tmp_path / "data.db"
    _write_atlas_db(source)
    with sqlite3.connect(source) as conn:
        conn.execute(
            "CREATE TABLE atlas_mappings (record_id INTEGER, atlas_id INTEGER)"
        )
        conn.execute("CREATE TABLE lewdcorner_data (lc_id INTEGER, atlas_id INTEGER)")
        conn.executemany("INSERT INTO atlas_mappings VALUES (?,?)", [(1, 10), (2, 20)])
        conn.executemany(
            "INSERT INTO lewdcorner_data VALUES (?,?)", [(5583, 10), (99, 20)]
        )
        conn.execute("DELETE FROM versions WHERE record_id = 2")
    backup, stats = read_external_library("atlas", str(source))
    assert stats["skipped_no_identity"] == 0
    both, lc_only = [game["metadata"] for game in backup["games"]]
    assert both["f95_url"] == "https://f95zone.to/threads/800/"
    assert both["lc_url"] == "https://lewdcorner.com/threads/5583/"
    assert lc_only["lc_url"] == "https://lewdcorner.com/threads/99/"
    assert "f95_url" not in lc_only
    add_game("Different name", "", lc_url=lc_only["lc_url"])
    preview = inspect_external_library("atlas", str(source))
    assert preview["counts"]["matched_games"] == 1


# ---------------------------------------------------------------------------
# F95zone Library reader and locator
# ---------------------------------------------------------------------------

F95ZONE_LIBRARY_FIXTURES = Path(__file__).parent / "fixtures/f95zone_library"


def _write_f95zone_library_export(
    path: Path, games: list[object], version: str = "1.9.17"
) -> Path:
    path.write_text(
        json.dumps(
            {
                "app": "F95zone Library",
                "version": version,
                "exported_at": 1797166641,
                "games": games,
            }
        ),
        encoding="utf-8",
    )
    return path


def test_f95zone_library_accepts_export_fixture():
    source = F95ZONE_LIBRARY_FIXTURES / "export.json"
    backup, stats = read_external_library("f95zone_library", str(source))
    assert len(backup["games"]) == 26
    assert stats["schema_version"] == "1.9.17"
    assert stats["skipped_no_identity"] == 0
    assert stats["skipped_unreadable"] == 0
    # /games/Game 1 does not exist on disk in the fixture
    assert stats["unusable_folders"] == 1
    assert stats["dropped_paths"] == 0
    last = backup["games"][-1]
    assert last["metadata"] == {
        "title": "Game 26",
        "f95_url": "https://f95zone.to/threads/320862/",
    }
    assert last["user_state"] == {"progress": "test notes"}
    assert "executable_paths" not in last
    assert "launch_targets" not in last


def test_f95zone_library_refuses_binary_and_other_json(tmp_path):
    binary_file = tmp_path / "library.dat"
    binary_file.write_bytes(b"\x89\x00\xff\xfeencrypted-payload\x01\x02")
    with pytest.raises(
        BackupValidationError, match="not an F95zone Library export"
    ) as exc:
        read_external_library("f95zone_library", str(binary_file))
    assert exc.value.error_code == "invalid_source"

    xlib_file = tmp_path / "xlibrary.json"
    _write_xlibrary_live(xlib_file, [_xgame("Other App")])
    with pytest.raises(
        BackupValidationError, match="not an F95zone Library export"
    ) as exc:
        read_external_library("f95zone_library", str(xlib_file))
    assert exc.value.error_code == "invalid_source"

    missing = tmp_path / "missing.json"
    with pytest.raises(BackupValidationError) as exc:
        read_external_library("f95zone_library", str(missing))
    assert exc.value.error_code == "file_not_found"


def test_f95zone_library_filled_fixture_mapping_statuses_shelves_and_skips():
    source = F95ZONE_LIBRARY_FIXTURES / "export_filled.json"
    backup, stats = read_external_library("f95zone_library", str(source))
    by_title = {game["metadata"]["title"]: game for game in backup["games"]}

    assert len(backup["games"]) == 7
    assert stats == {
        "skipped_no_identity": 1,
        "skipped_unreadable": 2,  # 1 duplicate thread_id + 1 non-object entry
        "unusable_folders": 1,  # C:\Games\X: another OS on Linux, missing on Windows
        "dropped_paths": 0,
        "schema_version": "1.9.17",
    }

    playing = by_title["Status Playing"]
    assert playing["metadata"] == {
        "title": "Status Playing",
        "f95_url": "https://f95zone.to/threads/100001/",
        "version": "0.5",
    }
    assert playing["user_state"] == {
        "play_status": "Playing",
        "progress": "Chapter 2",
        "playtime_seconds": 3600,
        "collections": ["Favourites"],
    }
    assert "executable_paths" not in playing
    assert "launch_targets" not in playing

    assert by_title["Status Wait"]["user_state"] == {
        "play_status": "Waiting For Update"
    }
    assert by_title["Status Next"]["user_state"] == {"play_status": "Plan to Play"}
    assert by_title["Status Done"]["user_state"] == {
        "play_status": "Completed",
        "collections": ["Finished", "RPG"],
    }
    assert by_title["Status Hold"]["user_state"] == {"play_status": "On Hold"}

    # Empty and unknown statuses and empty fields are omitted (not written)
    assert "user_state" not in by_title["Status Empty"]
    assert "version" not in by_title["Status Empty"]["metadata"]
    assert "user_state" not in by_title["Status Unknown"]
    assert "executable_paths" not in by_title["Status Unknown"]


def test_f95zone_library_empty_fields_keep_local_values_on_overwrite(tmp_path):
    from core import database

    game_id = add_game(
        "Local Title", "/games/local/game.sh", "https://f95zone.to/threads/320862/"
    )
    database.update_game(
        game_id,
        {
            "progress": "Keep these notes",
            "play_status": "Completed",
            "version": "1.0",
        },
    )
    with database.get_connection() as conn:
        conn.execute(
            "UPDATE games SET playtime_seconds = 7200 WHERE id = ?", (game_id,)
        )
        conn.commit()
    source = _write_f95zone_library_export(
        tmp_path / "export.json",
        [
            {
                "thread_id": 320862,
                "name": "Local Title",
                "installed_version": "",
                "status": "",
                "notes": "",
                "played_secs": 0,
                "hidden": False,
                "folder": None,
                "shelves": [],
            }
        ],
    )
    result = import_external_library(
        "f95zone_library", str(source), {"merge_mode": "overwrite"}
    )
    assert result["updated"] == 1
    game = database.get_game(game_id)
    assert game is not None
    assert game["progress"] == "Keep these notes"
    assert game["playtime_seconds"] == 7200
    assert game["play_status"] == "Completed"
    assert game["version"] == "1.0"
    assert game["exe_path"] == "/games/local/game.sh"


def test_f95zone_library_folder_resolution_and_unusable_folders(tmp_path, monkeypatch):
    # Use host path rules for real tmp_path folders so Windows CI also passes.
    monkeypatch.setattr("core.external_import.is_windows", lambda: os.name == "nt")

    rpgm_dir = tmp_path / "ErodedTwins"
    rpgm_dir.mkdir()
    (rpgm_dir / "Game.exe").write_bytes(b"MZ")
    (rpgm_dir / "index.html").write_text("<html></html>", encoding="utf-8")

    empty_dir = tmp_path / "EmptyGame"
    empty_dir.mkdir()
    (empty_dir / "readme.txt").write_text("notes", encoding="utf-8")

    missing_dir = tmp_path / "DoesNotExist"
    other_os_path = "/opt/games/linux_only" if os.name == "nt" else "C:\\Games\\WinOnly"

    source = _write_f95zone_library_export(
        tmp_path / "export.json",
        [
            {
                "thread_id": 320862,
                "name": "RPGM Game",
                "installed_version": "",
                "status": "",
                "notes": "",
                "played_secs": 0,
                "hidden": False,
                "folder": str(rpgm_dir),
                "shelves": [],
            },
            {
                "thread_id": 320863,
                "name": "No Launcher",
                "installed_version": "",
                "status": "",
                "notes": "",
                "played_secs": 0,
                "hidden": False,
                "folder": str(empty_dir),
                "shelves": [],
            },
            {
                "thread_id": 320864,
                "name": "Missing Folder",
                "installed_version": "",
                "status": "",
                "notes": "",
                "played_secs": 0,
                "hidden": False,
                "folder": str(missing_dir),
                "shelves": [],
            },
            {
                "thread_id": 320865,
                "name": "Other OS Path",
                "installed_version": "",
                "status": "",
                "notes": "",
                "played_secs": 0,
                "hidden": False,
                "folder": other_os_path,
                "shelves": [],
            },
            {
                "thread_id": 320866,
                "name": "Watched Only",
                "installed_version": "",
                "status": "",
                "notes": "",
                "played_secs": 0,
                "hidden": False,
                "folder": None,
                "shelves": [],
            },
        ],
    )

    backup, stats = read_external_library("f95zone_library", str(source))
    by_title = {game["metadata"]["title"]: game for game in backup["games"]}

    assert by_title["RPGM Game"]["executable_paths"] == {
        "exe_path": str(rpgm_dir / "Game.exe")
    }
    assert "launch_targets" not in by_title["RPGM Game"]
    for title in ("No Launcher", "Missing Folder", "Other OS Path", "Watched Only"):
        assert "executable_paths" not in by_title[title]
        assert "launch_targets" not in by_title[title]
    assert stats["unusable_folders"] == 3
    assert stats["dropped_paths"] == 0


def test_f95zone_library_duplicate_thread_prefers_first_with_executable(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("core.external_import.is_windows", lambda: os.name == "nt")

    dir_a = tmp_path / "PartA"
    dir_a.mkdir()
    (dir_a / "Game.exe").write_bytes(b"MZ")
    dir_b = tmp_path / "PartB"
    dir_b.mkdir()
    (dir_b / "Game.exe").write_bytes(b"MZ")

    source = _write_f95zone_library_export(
        tmp_path / "export.json",
        [
            {
                "thread_id": 500001,
                "name": "Watched First",
                "installed_version": "",
                "status": "",
                "notes": "",
                "played_secs": 0,
                "hidden": False,
                "folder": None,
                "shelves": [],
            },
            {
                "thread_id": 500001,
                "name": "Installed First",
                "installed_version": "1.0",
                "status": "",
                "notes": "",
                "played_secs": 0,
                "hidden": False,
                "folder": str(dir_a),
                "shelves": [],
            },
            {
                "thread_id": 500001,
                "name": "Installed Second",
                "installed_version": "2.0",
                "status": "",
                "notes": "",
                "played_secs": 0,
                "hidden": False,
                "folder": str(dir_b),
                "shelves": [],
            },
        ],
    )
    backup, stats = read_external_library("f95zone_library", str(source))
    assert len(backup["games"]) == 1
    kept = backup["games"][0]
    assert kept["metadata"]["title"] == "Installed First"
    assert kept["executable_paths"]["exe_path"] == str(dir_a / "Game.exe")
    assert stats["skipped_unreadable"] == 2


def test_f95zone_library_shelves_create_collections_on_import(tmp_path):
    from core import database

    source = _write_f95zone_library_export(
        tmp_path / "export.json",
        [
            {
                "thread_id": 600001,
                "name": "Shelf Game",
                "installed_version": "",
                "status": "",
                "notes": "",
                "played_secs": 0,
                "hidden": False,
                "folder": None,
                "shelves": ["Favourites", 3],
            }
        ],
    )
    result = import_external_library("f95zone_library", str(source))
    assert result["created"] == 1
    assert "Favourites" in database.get_collections()
    (game,) = get_all_games()
    assert game["collections"] == ["Favourites"]


@pytest.mark.parametrize("windows", [False, True])
def test_f95zone_library_locate_found_and_not_found(tmp_path, monkeypatch, windows):
    monkeypatch.setattr("core.external_import.is_windows", lambda: windows)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))

    downloads = tmp_path / "Downloads"
    documents = tmp_path / "Documents"
    expected_downloads = str(downloads / "f95zone-library.json")
    expected_documents = str(documents / "f95zone-library.json")

    not_found = locate_external_library("f95zone_library")
    assert not_found == {
        "source": "f95zone_library",
        "path": "",
        "checked": [expected_downloads, expected_documents],
    }

    documents.mkdir()
    doc_file = documents / "f95zone-library.json"
    doc_file.write_text("{}", encoding="utf-8")
    in_docs = locate_external_library("f95zone_library")
    assert in_docs["path"] == expected_documents

    downloads.mkdir()
    dl_file = downloads / "f95zone-library.json"
    dl_file.write_text("{}", encoding="utf-8")
    in_downloads = locate_external_library("f95zone_library")
    assert in_downloads["path"] == expected_downloads


def _f95zone_library_export_with_real_folder(tmp_path: Path) -> tuple[Path, Path]:
    game_dir = tmp_path / "Game1"
    game_dir.mkdir()
    exe = game_dir / "Game.exe"
    exe.write_bytes(b"MZ")
    data = json.loads(
        (F95ZONE_LIBRARY_FIXTURES / "export.json").read_text(encoding="utf-8")
    )
    for item in data["games"]:
        if item.get("folder"):
            item["folder"] = str(game_dir)
    export_path = tmp_path / "f95zone-library.json"
    export_path.write_text(json.dumps(data), encoding="utf-8")
    return export_path, exe


def test_f95zone_library_inspect_counts_wishlist_and_unusable_folders(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("core.external_import.is_windows", lambda: os.name == "nt")
    export_path, _ = _f95zone_library_export_with_real_folder(tmp_path)

    preview = inspect_external_library("f95zone_library", str(export_path))
    assert preview["counts"]["new_games"] == 26
    assert preview["counts"]["wishlist_games"] == 25
    assert preview["counts"]["unusable_folders"] == 0

    # With the unmodified fixture, /games/Game 1 is missing so all 26 are wishlist.
    unusable_preview = inspect_external_library(
        "f95zone_library", str(F95ZONE_LIBRARY_FIXTURES / "export.json")
    )
    assert unusable_preview["counts"]["new_games"] == 26
    assert unusable_preview["counts"]["wishlist_games"] == 26
    assert unusable_preview["counts"]["unusable_folders"] == 1


def test_f95zone_library_import_include_not_installed_on_and_off(tmp_path, monkeypatch):
    monkeypatch.setattr("core.external_import.is_windows", lambda: os.name == "nt")
    export_path, exe = _f95zone_library_export_with_real_folder(tmp_path)

    result_on = import_external_library(
        "f95zone_library", str(export_path), {"include_not_installed": True}
    )
    assert result_on["created"] == 26
    assert result_on["wishlist_games"] == 25
    assert result_on["skipped_not_installed"] == 0
    assert result_on["unusable_folders"] == 0
    all_games = get_all_games()
    assert len(all_games) == 26
    assert sum(1 for g in all_games if not (g["exe_path"] or "").strip()) == 25
    assert [g["exe_path"] for g in all_games if g["exe_path"]] == [str(exe)]


def test_f95zone_library_import_option_off_skips_new_wishlist_only(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("core.external_import.is_windows", lambda: os.name == "nt")
    export_path, exe = _f95zone_library_export_with_real_folder(tmp_path)

    result = import_external_library(
        "f95zone_library", str(export_path), {"include_not_installed": False}
    )
    assert result["created"] == 1
    assert result["wishlist_games"] == 0
    assert result["skipped_not_installed"] == 25
    assert result["unusable_folders"] == 0
    (game,) = get_all_games()
    assert game["exe_path"] == str(exe)
    assert game["progress"] == "test notes"


def test_f95zone_library_import_option_off_still_updates_matched_folder_null_game(
    tmp_path,
):
    from core import database

    game_id = add_game(
        "Existing Game", "/games/existing/game.sh", "https://f95zone.to/threads/205057/"
    )
    source = _write_f95zone_library_export(
        tmp_path / "export.json",
        [
            {
                "thread_id": 205057,
                "name": "Existing Game",
                "installed_version": "",
                "status": "playing",
                "notes": "matched note",
                "played_secs": 0,
                "hidden": False,
                "folder": None,
                "shelves": [],
            },
            {
                "thread_id": 205574,
                "name": "Uninstalled New",
                "installed_version": "",
                "status": "",
                "notes": "",
                "played_secs": 0,
                "hidden": False,
                "folder": None,
                "shelves": [],
            },
        ],
    )
    result = import_external_library(
        "f95zone_library", str(source), {"include_not_installed": False}
    )
    assert result["updated"] == 1
    assert result["created"] == 0
    assert result["skipped_not_installed"] == 1
    game = database.get_game(game_id)
    assert game is not None
    assert game["progress"] == "matched note"
    assert game["play_status"] == "Playing"


def test_f95zone_library_import_option_off_with_executable_paths_unchecked(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("core.external_import.is_windows", lambda: os.name == "nt")
    export_path, _ = _f95zone_library_export_with_real_folder(tmp_path)

    result = import_external_library(
        "f95zone_library",
        str(export_path),
        {
            "include_not_installed": False,
            "sections": ["user_state"],
        },
    )
    assert result["created"] == 1
    assert result["skipped_not_installed"] == 25
    (game,) = get_all_games()
    assert game["f95_url"] == "https://f95zone.to/threads/320862/"
    assert game["exe_path"] == ""


def test_f95zone_library_import_reports_unusable_folders(tmp_path):
    source = _write_f95zone_library_export(
        tmp_path / "export.json",
        [
            {
                "thread_id": 700001,
                "name": "Missing Dir",
                "installed_version": "",
                "status": "",
                "notes": "",
                "played_secs": 0,
                "hidden": False,
                "folder": "/no/such/folder/here",
                "shelves": [],
            }
        ],
    )
    result = import_external_library("f95zone_library", str(source))
    assert result["created"] == 1
    assert result["wishlist_games"] == 1
    assert result["unusable_folders"] == 1


# ---------------------------------------------------------------------------
# LewdCorner Launcher import
# ---------------------------------------------------------------------------

LEWDCORNER_LAUNCHER_FIXTURES = Path(__file__).parent / "fixtures/lewdcorner_launcher"


def _write_lewdcorner_launcher_library(
    path: Path,
    games: list[object],
    *,
    version: object = 1,
    settings: dict[str, object] | None = None,
) -> Path:
    payload: dict[str, object] = {
        "version": version,
        "settings": settings
        if settings is not None
        else {
            "base_url": "https://lewdcorner.com",
            "api_key": "FAKE-LC-API-KEY-99999",
            "device_id": "FAKE-LC-DEVICE-ID-88888",
            "device_secret": "FAKE-LC-DEVICE-SECRET-77777",
        },
        "games": games,
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_lewdcorner_launcher_normalize_source_and_metadata():
    from core.external_import import (
        EXTERNAL_IMPORT_FILE_FILTERS,
        EXTERNAL_SOURCES,
        SOURCE_LABELS,
        normalize_source,
    )

    assert normalize_source("lewdcorner_launcher") == "lewdcorner_launcher"
    assert normalize_source("  LewdCorner_Launcher ") == "lewdcorner_launcher"
    assert "lewdcorner_launcher" in EXTERNAL_SOURCES
    assert SOURCE_LABELS["lewdcorner_launcher"] == "LewdCorner Launcher"
    filters = EXTERNAL_IMPORT_FILE_FILTERS["lewdcorner_launcher"]
    assert any("*.json" in item for item in filters)


def test_lewdcorner_launcher_locate_found_and_not_found(tmp_path, monkeypatch):
    # Linux default (~/.local/share)
    monkeypatch.setattr("core.external_import.is_windows", lambda: False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("APPDATA", raising=False)

    linux_default = (
        tmp_path / ".local" / "share" / "com.lewdcorner.checker" / "library.json"
    )
    assert locate_external_library("lewdcorner_launcher") == {
        "source": "lewdcorner_launcher",
        "path": "",
        "checked": [str(linux_default)],
    }
    linux_default.parent.mkdir(parents=True)
    linux_default.write_text("{}", encoding="utf-8")
    assert locate_external_library("lewdcorner_launcher") == {
        "source": "lewdcorner_launcher",
        "path": str(linux_default),
        "checked": [str(linux_default)],
    }

    # Linux with XDG_DATA_HOME
    xdg_dir = tmp_path / "custom-data"
    monkeypatch.setenv("XDG_DATA_HOME", str(xdg_dir))
    linux_xdg = xdg_dir / "com.lewdcorner.checker" / "library.json"
    assert locate_external_library("lewdcorner_launcher") == {
        "source": "lewdcorner_launcher",
        "path": "",
        "checked": [str(linux_xdg)],
    }
    linux_xdg.parent.mkdir(parents=True)
    linux_xdg.write_text("{}", encoding="utf-8")
    assert locate_external_library("lewdcorner_launcher")["path"] == str(linux_xdg)

    # Windows (%APPDATA%)
    appdata_dir = tmp_path / "AppData" / "Roaming"
    monkeypatch.setattr("core.external_import.is_windows", lambda: True)
    monkeypatch.setenv("APPDATA", str(appdata_dir))
    win_expected = os.path.join(
        str(appdata_dir), "com.lewdcorner.checker", "library.json"
    )
    assert locate_external_library("lewdcorner_launcher") == {
        "source": "lewdcorner_launcher",
        "path": "",
        "checked": [win_expected],
    }
    Path(win_expected).parent.mkdir(parents=True)
    Path(win_expected).write_text("{}", encoding="utf-8")
    assert locate_external_library("lewdcorner_launcher")["path"] == win_expected


def test_lewdcorner_launcher_reader_validation_dedup_and_file_unchanged(
    tmp_path, monkeypatch
):
    import hashlib

    monkeypatch.setattr("core.external_import.is_windows", lambda: os.name == "nt")

    source = LEWDCORNER_LAUNCHER_FIXTURES / "library.json"
    before_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    backup, stats = read_external_library("lewdcorner_launcher", str(source))
    after_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    assert before_hash == after_hash

    assert stats["schema_version"] == "1"
    assert stats["skipped_no_identity"] == 1
    # 1 non-object entry + 1 duplicate thread_id
    assert stats["skipped_unreadable"] == 2
    assert len(backup["games"]) == 7

    # Version 2 refused
    v2_path = LEWDCORNER_LAUNCHER_FIXTURES / "library_v2.json"
    with pytest.raises(BackupValidationError) as exc_info:
        read_external_library("lewdcorner_launcher", str(v2_path))
    assert exc_info.value.error_code == "invalid_source"
    assert "can read" in str(exc_info.value)

    # F95zone Library export refused
    f95_export = F95ZONE_LIBRARY_FIXTURES / "export.json"
    with pytest.raises(BackupValidationError) as exc_info:
        read_external_library("lewdcorner_launcher", str(f95_export))
    assert exc_info.value.error_code == "invalid_source"

    # Broken JSON refused
    broken = tmp_path / "broken.json"
    broken.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(BackupValidationError) as exc_info:
        read_external_library("lewdcorner_launcher", str(broken))
    assert exc_info.value.error_code == "invalid_source"

    # Missing file
    with pytest.raises(BackupValidationError) as exc_info:
        read_external_library("lewdcorner_launcher", str(tmp_path / "missing.json"))
    assert exc_info.value.error_code == "file_not_found"

    # Duplicate thread_id prefers entry with an executable
    game_dir = tmp_path / "dup-game"
    game_dir.mkdir()
    exe = game_dir / "Dup.exe"
    exe.write_bytes(b"MZ")
    dup_file = _write_lewdcorner_launcher_library(
        tmp_path / "dup.json",
        [
            {"thread_id": 55555, "name": "Tracked Copy", "folder": None},
            {
                "thread_id": 55555,
                "name": "Installed Copy",
                "folder": str(game_dir),
                "exe": "Dup.exe",
                "installed_version": "2.0",
            },
        ],
    )
    dup_backup, dup_stats = read_external_library("lewdcorner_launcher", str(dup_file))
    assert dup_stats["skipped_unreadable"] == 1
    assert len(dup_backup["games"]) == 1
    assert dup_backup["games"][0]["metadata"]["title"] == "Installed Copy"
    assert dup_backup["games"][0]["executable_paths"]["exe_path"] == str(exe)


def test_lewdcorner_launcher_field_translation_statuses_ratings_lc_and_no_images(
    tmp_path, monkeypatch
):
    from core import database

    monkeypatch.setattr("core.external_import.is_windows", lambda: os.name == "nt")

    game_dir = tmp_path / "CelSector_v1.2.1"
    game_dir.mkdir()
    exe = game_dir / "CelSector.exe"
    exe.write_bytes(b"MZ")

    source = _write_lewdcorner_launcher_library(
        tmp_path / "library.json",
        [
            {
                "name": "Fallback Name",
                "folder": str(game_dir),
                "exe": "CelSector.exe",
                "args": "--fullscreen",
                "engine": "godot",
                "added_at": 1797171654,
                "last_played": 1797172000,
                "playtime_secs": 1800,
                "installed_version": "1.2.1 Itch",
                "guess_version": "1.2.0",
                "seen_version": "1.1.0",
                "status": "playing",
                "favorite": True,
                "notes": "Boss room",
                "collections": ["Short", "short", 123, "Action"],
                "my_rating": 4,
                "hidden": True,
                "thread_id": 20888,
                "lc": {
                    "title": "CelSector",
                    "developer": "YumamiSoft",
                    "cover": "https://lewdcorner.com/data/attachments/1/cover.jpg",
                    "previews": [
                        "https://lewdcorner.com/data/attachments/1/p1.jpg",
                    ],
                    "tags": ["big-tits", "female-protagonist"],
                    "prefixes": ["Unity", "Completed"],
                    "overview": "Overview: A 2D action game.",
                    "rating": 4.7,
                    "rating_count": 3,
                    "version": "1.2.1 Itch",
                    "fetched_at": 1797171900,
                },
            },
            # Installed with empty installed_version -> guess_version; status plan; no rating
            {
                "name": "Plan Game",
                "folder": str(game_dir),
                "exe": "CelSector.exe",
                "installed_version": "",
                "guess_version": "0.8.2",
                "status": "plan",
                "my_rating": None,
                "engine": "tyrano",
                "thread_id": 20889,
                "lc": {
                    "prefixes": ["On Hold"],
                    "overview": "Overview:   ",
                },
            },
            # Tracked (folder null) -> seen_version; status onhold; Abandoned prefix
            {
                "name": "Tracked Game",
                "folder": None,
                "seen_version": "0.9",
                "status": "onhold",
                "engine": "rpgm-mv",
                "thread_id": 20890,
                "lc": {"prefixes": ["Abandoned"]},
            },
            # Completed status, no lc object, engine fallback
            {
                "name": "Completed No LC",
                "folder": None,
                "seen_version": "1.0",
                "status": "completed",
                "engine": "unreal",
                "thread_id": 20891,
            },
            # Dropped status -> Archived, engine other -> Others
            {
                "name": "Dropped Game",
                "folder": None,
                "status": "dropped",
                "engine": "other",
                "thread_id": 20892,
            },
            # Empty status and unknown status do not set play_status; invalid types omitted
            {
                "name": "No Status",
                "folder": None,
                "status": "",
                "my_rating": 6,
                "playtime_secs": "bad",
                "favorite": "yes",
                "thread_id": 20893,
            },
            {
                "name": "Unknown Status",
                "folder": None,
                "status": "mystery",
                "thread_id": 20894,
            },
            # No thread_id and no folder -> skipped
            {
                "name": "Ghost",
                "folder": None,
                "thread_id": 0,
            },
        ],
    )

    preview = inspect_external_library("lewdcorner_launcher", str(source))
    assert preview["counts"]["covers_to_copy"] == 0
    assert preview["counts"]["covers_to_fill"] == 0
    assert preview["counts"]["skipped_no_identity"] == 1

    # Import with the same sections list the UI sends to verify command_line_args still imports
    result = import_external_library(
        "lewdcorner_launcher",
        str(source),
        {"sections": ["user_state", "executable_paths", "launch_targets"]},
    )
    assert result["created"] == 7
    assert result["skipped_no_identity"] == 1
    assert "Short" in database.get_collections()
    assert "Action" in database.get_collections()

    by_lc = {g["lc_url"]: g for g in get_all_games()}

    g1 = by_lc["https://lewdcorner.com/threads/20888/"]
    assert g1["title"] == "CelSector"
    assert g1["developer"] == "YumamiSoft"
    assert g1["version"] == "1.2.1 Itch"
    assert g1["lc_latest_version"] == "1.2.1 Itch"
    assert g1["lc_latest_at"].startswith("2026-12-13")
    assert g1["engine"] == "Unity"
    assert g1["thread_completed"] == 1
    assert g1["thread_onhold"] == 0
    assert g1["thread_abandoned"] == 0
    assert g1["overview"] == "A 2D action game."
    assert g1["rating"] == "4.7/5 (3 reviews)"
    assert g1["rating_count"] == 3
    assert g1["play_status"] == "Playing"
    assert g1["is_favorite"] == 1
    assert g1["progress"] == "Boss room"
    assert g1["collections"] == ["Short", "Action"]
    assert g1["rating_story"] == 4.0
    assert g1["rating_graphics"] == 4.0
    assert g1["rating_gameplay"] == 4.0
    assert g1["rating_fappability"] == 4.0
    assert g1["playtime_seconds"] == 1800
    assert g1["last_played"].startswith("2026-12-13")
    assert g1["date_added"].startswith("2026-12-13")
    assert g1["command_line_args"] == "--fullscreen"
    assert g1["exe_path"] == str(exe)
    assert not g1["cover_image_path"]
    assert not g1["cover_local"]
    assert g1["screenshots"] in ("", "[]", [])

    g2 = by_lc["https://lewdcorner.com/threads/20889/"]
    assert g2["version"] == "0.8.2"
    assert g2["play_status"] == "Plan to Play"
    assert g2["engine"] == ""  # tyrano maps to no engine
    assert g2["thread_onhold"] == 1
    assert g2["thread_completed"] == 0
    assert g2["overview"] == ""
    assert g2["rating_story"] == 0

    g3 = by_lc["https://lewdcorner.com/threads/20890/"]
    assert g3["version"] == "0.9"
    assert g3["play_status"] == "On Hold"
    assert g3["engine"] == "RPGM"
    assert g3["thread_abandoned"] == 1

    g4 = by_lc["https://lewdcorner.com/threads/20891/"]
    assert g4["play_status"] == "Completed"
    assert g4["engine"] == "Unreal Engine"
    assert g4["thread_onhold"] is None
    assert g4["thread_abandoned"] is None

    g5 = by_lc["https://lewdcorner.com/threads/20892/"]
    assert g5["play_status"] == "Archived"
    assert g5["engine"] == "Others"

    g6 = by_lc["https://lewdcorner.com/threads/20893/"]
    assert g6["play_status"] == "Not Started"
    assert g6["rating_story"] == 0
    assert g6["playtime_seconds"] == 0
    assert g6["is_favorite"] == 0

    g7 = by_lc["https://lewdcorner.com/threads/20894/"]
    assert g7["play_status"] == "Not Started"


def test_lewdcorner_launcher_picks_latest_version_from_lc():
    from core import database

    database.update_setting("lc_enabled", "true")
    source = str(LEWDCORNER_LAUNCHER_FIXTURES / "library.json")
    _ = import_external_library("lewdcorner_launcher", source)

    by_lc = {g["lc_url"]: g for g in get_all_games()}
    game = by_lc["https://lewdcorner.com/threads/20888/"]
    assert game["lc_latest_version"] == "1.2.1 Itch"
    assert game["latest_version"] == "1.2.1 Itch"
    assert game["latest_site"] == "lc"


def test_lewdcorner_launcher_launch_args_follow_executable_section():
    source = str(LEWDCORNER_LAUNCHER_FIXTURES / "library.json")
    result = import_external_library(
        "lewdcorner_launcher", source, {"sections": ["user_state"]}
    )
    assert result["created"] > 0
    for game in get_all_games():
        assert not game["exe_path"]
        assert not game["command_line_args"]


def test_lewdcorner_launcher_matches_lc_slug_and_keeps_local_on_empty_overwrite(
    tmp_path,
):
    from core import database

    game_id = add_game("Local Title", "/games/local/Game.sh", "")
    database.update_game(
        game_id,
        {
            "lc_url": "https://lewdcorner.com/threads/some-game.20888/",
            "progress": "Keep my notes",
            "rating_story": 5.0,
            "is_favorite": 1,
        },
    )
    conn = database.get_connection()
    try:
        conn.execute(
            "UPDATE games SET playtime_seconds = 7200 WHERE id = ?", (game_id,)
        )
        conn.commit()
    finally:
        conn.close()

    source = _write_lewdcorner_launcher_library(
        tmp_path / "library.json",
        [
            {
                "thread_id": 20888,
                "name": "Launcher Title",
                "folder": None,
                "notes": "",
                "playtime_secs": 0,
                "my_rating": None,
                "favorite": False,
                "status": "",
                "lc": {"developer": "Matched Dev"},
            }
        ],
    )
    result = import_external_library(
        "lewdcorner_launcher", str(source), {"merge_mode": "overwrite"}
    )
    assert result["updated"] == 1
    assert result["created"] == 0
    game = database.get_game(game_id)
    assert game is not None
    assert game["developer"] == "Matched Dev"
    assert game["progress"] == "Keep my notes"
    assert game["playtime_seconds"] == 7200
    assert game["rating_story"] == 5.0
    assert game["is_favorite"] == 1


def test_lewdcorner_launcher_executable_resolution_and_unusable_folders(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("core.external_import.is_windows", lambda: os.name == "nt")

    # 1. Relative exe exists
    rel_dir = tmp_path / "rel_game"
    rel_dir.mkdir()
    rel_exe = rel_dir / "Game.exe"
    rel_exe.write_bytes(b"MZ")

    # 2. Absolute exe exists
    abs_dir = tmp_path / "abs_game"
    abs_dir.mkdir()
    abs_exe = abs_dir / "Absolute.exe"
    abs_exe.write_bytes(b"MZ")

    # 3. Missing exe, detectable launcher found (and extra binary NOT imported as launch target)
    scan_dir = tmp_path / "scan_game"
    scan_dir.mkdir()
    detected = scan_dir / "DetectedGame.exe"
    detected.write_bytes(b"MZ")
    extra = scan_dir / "ExtraTool.exe"
    extra.write_bytes(b"MZ")

    # 4. Existing folder with no launcher
    empty_dir = tmp_path / "empty_game"
    empty_dir.mkdir()
    (empty_dir / "readme.txt").write_text("hi", encoding="utf-8")

    # 5. Cross-OS folder
    cross_os_folder = "/games/linux_only" if os.name == "nt" else r"C:\Games\WinOnly"

    source = _write_lewdcorner_launcher_library(
        tmp_path / "library.json",
        [
            {
                "thread_id": 30001,
                "name": "Rel",
                "folder": str(rel_dir),
                "exe": "Game.exe",
            },
            {
                "thread_id": 30002,
                "name": "Abs",
                "folder": str(abs_dir),
                "exe": str(abs_exe),
            },
            {
                "thread_id": 30003,
                "name": "DetectedGame",
                "folder": str(scan_dir),
                "exe": "Gone.exe",
            },
            {
                "thread_id": 30004,
                "name": "NoLauncher",
                "folder": str(empty_dir),
                "exe": "Gone.exe",
            },
            {
                "thread_id": 30005,
                "name": "CrossOS",
                "folder": cross_os_folder,
                "exe": "Game.exe",
            },
            {
                "thread_id": 30006,
                "name": "MissingDir",
                "folder": str(tmp_path / "does_not_exist"),
                "exe": "Game.exe",
            },
        ],
    )
    backup, stats = read_external_library("lewdcorner_launcher", str(source))
    assert stats["unusable_folders"] == 3
    assert stats["dropped_paths"] == 0
    by_url = {g["metadata"]["lc_url"]: g for g in backup["games"]}
    assert by_url["https://lewdcorner.com/threads/30001/"]["executable_paths"][
        "exe_path"
    ] == str(rel_exe)
    assert by_url["https://lewdcorner.com/threads/30002/"]["executable_paths"][
        "exe_path"
    ] == str(abs_exe)
    assert by_url["https://lewdcorner.com/threads/30003/"]["executable_paths"][
        "exe_path"
    ] == str(detected)
    assert "launch_targets" not in by_url["https://lewdcorner.com/threads/30003/"]
    assert "executable_paths" not in by_url["https://lewdcorner.com/threads/30004/"]
    assert "executable_paths" not in by_url["https://lewdcorner.com/threads/30005/"]
    assert "executable_paths" not in by_url["https://lewdcorner.com/threads/30006/"]


def test_lewdcorner_launcher_secrets_never_leak(caplog):
    import logging
    from core import database

    secrets = (
        "FAKE-LC-API-KEY-99999",
        "FAKE-LC-DEVICE-ID-88888",
        "FAKE-LC-DEVICE-SECRET-77777",
    )
    source = str(LEWDCORNER_LAUNCHER_FIXTURES / "library.json")
    with caplog.at_level(logging.DEBUG):
        preview = inspect_external_library("lewdcorner_launcher", source)
        result = import_external_library("lewdcorner_launcher", source)

    preview_text = json.dumps(preview)
    result_text = json.dumps(result)
    log_text = caplog.text
    # WAL mode: rows can sit in the -wal file before a checkpoint.
    db_bytes = b"".join(
        Path(database.DB_PATH + suffix).read_bytes()
        for suffix in ("", "-wal")
        if Path(database.DB_PATH + suffix).exists()
    )

    for secret in secrets:
        assert secret not in preview_text
        assert secret not in result_text
        assert secret not in log_text
        assert secret.encode("utf-8") not in db_bytes


def test_lewdcorner_launcher_tag_merge_and_rollback(tmp_path, monkeypatch):
    from core import database, source_tags
    from core.library_backup import apply_library_backup

    # 1. New game gets LC tags in both tags and source_tags
    source_new = _write_lewdcorner_launcher_library(
        tmp_path / "new.json",
        [
            {
                "thread_id": 40001,
                "name": "Tagged New",
                "folder": None,
                "lc": {"tags": ["big-tits", "female-protagonist"]},
            }
        ],
    )
    import_external_library("lewdcorner_launcher", str(source_new))
    (new_game,) = get_all_games()
    assert new_game["tags"] == "big-tits, female-protagonist"
    assert json.loads(new_game["source_tags"]) == {
        "lc": ["big-tits", "female-protagonist"]
    }

    # 2. User removed "horror" stays removed, user-added "my-custom" stays, new "rpg" added
    matched_id = add_game("Matched Game", "", "")
    database.update_game(
        matched_id,
        {
            "lc_url": "https://lewdcorner.com/threads/40002/",
            "tags": "action, my-custom",
            "source_tags": json.dumps({"lc": ["horror", "action"]}),
            "tags_user_edited": 1,
        },
    )
    source_match = _write_lewdcorner_launcher_library(
        tmp_path / "match.json",
        [
            {
                "thread_id": 40002,
                "name": "Matched Game",
                "folder": None,
                "lc": {"tags": ["horror", "action", "rpg"]},
            }
        ],
    )
    import_external_library("lewdcorner_launcher", str(source_match))
    matched = database.get_game(matched_id)
    assert matched is not None
    assert matched["tags"] == "action, rpg, my-custom"
    assert json.loads(matched["source_tags"]) == {"lc": ["horror", "action", "rpg"]}

    # 3. With source_tags_enabled off, tags and source_tags stay unchanged
    database.update_setting(source_tags.SETTING, "false")
    source_off = _write_lewdcorner_launcher_library(
        tmp_path / "off.json",
        [
            {
                "thread_id": 40003,
                "name": "Tags Off New",
                "folder": None,
                "lc": {"tags": ["sci-fi"]},
            }
        ],
    )
    import_external_library("lewdcorner_launcher", str(source_off))
    off_game = next(
        g
        for g in get_all_games()
        if g["lc_url"] == "https://lewdcorner.com/threads/40003/"
    )
    assert off_game["tags"] == ""
    assert off_game["source_tags"] is None
    database.update_setting(source_tags.SETTING, "true")

    # 4. Failed import rolls back tag changes
    fail_id = add_game("Rollback Game", "", "")
    database.update_game(
        fail_id,
        {
            "lc_url": "https://lewdcorner.com/threads/40004/",
            "tags": "keep-me",
            "source_tags": json.dumps({"lc": ["keep-me"]}),
        },
    )
    source_fail = _write_lewdcorner_launcher_library(
        tmp_path / "fail.json",
        [
            {
                "thread_id": 40004,
                "name": "Rollback Game",
                "folder": None,
                "lc": {"tags": ["keep-me", "should-rollback"]},
            }
        ],
    )
    with monkeypatch.context() as mp:
        mp.setattr(
            "core.library_backup._import_setting_groups",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        with pytest.raises(RuntimeError, match="boom"):
            import_external_library("lewdcorner_launcher", str(source_fail))
    after_fail = database.get_game(fail_id)
    assert after_fail is not None
    assert after_fail["tags"] == "keep-me"
    assert json.loads(after_fail["source_tags"]) == {"lc": ["keep-me"]}

    # 5. Private field is ignored by regular backup apply (never reaches other sources)
    from core.backup_format import BACKUP_FORMAT, BACKUP_FORMAT_VERSION

    regular_backup = {
        "format": BACKUP_FORMAT,
        "format_version": BACKUP_FORMAT_VERSION,
        "games": [
            {
                "metadata": {
                    "title": "Regular Backup Game",
                    "lc_url": "https://lewdcorner.com/threads/40005/",
                },
                "_lc_source_tags": ["should-not-apply"],
            }
        ],
    }
    apply_library_backup(regular_backup)
    reg_game = next(
        g
        for g in get_all_games()
        if g["lc_url"] == "https://lewdcorner.com/threads/40005/"
    )
    assert reg_game["tags"] == ""
    assert reg_game["source_tags"] is None


def test_api_import_lewdcorner_launcher_starts_check_and_respects_wishlist_option(
    tmp_path, monkeypatch
):
    from core import database
    from core.api_mixins.base import (
        SOURCES_RESOLVED_ONCE_SETTING,
        SOURCE_TAGS_MERGED_ONCE_SETTING,
    )

    monkeypatch.setattr("core.external_import.is_windows", lambda: os.name == "nt")
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")

    game_dir = tmp_path / "installed_lc"
    game_dir.mkdir()
    exe = game_dir / "Game.exe"
    exe.write_bytes(b"MZ")

    existing_id = add_game("Matched Tracked", "", "")
    database.update_game(
        existing_id, {"lc_url": "https://lewdcorner.com/threads/50002/"}
    )
    add_game("Unrelated", "/unrelated.sh", "https://f95zone.to/threads/99999/")

    source = _write_lewdcorner_launcher_library(
        tmp_path / "library.json",
        [
            {
                "thread_id": 50001,
                "name": "LC Installed",
                "folder": str(game_dir),
                "exe": "Game.exe",
            },
            {
                "thread_id": 50002,
                "name": "Matched Tracked",
                "folder": None,
                "notes": "updated note",
            },
            {
                "thread_id": 50003,
                "name": "New Tracked",
                "folder": None,
                "seen_version": "0.5",
            },
        ],
    )

    api = Api()
    checked_calls: list[list[int]] = []

    def fake_check_all_updates(game_ids=None, *, skip_muted=False) -> dict[str, object]:
        checked_calls.append(list(game_ids or []))
        return {"success": True}

    monkeypatch.setattr(api, "check_all_updates", fake_check_all_updates)
    try:
        # With include_not_installed=False: new tracked skipped, matched tracked updated
        result_off = api.import_external_library(
            "lewdcorner_launcher",
            str(source),
            {"include_not_installed": False},
        )
        assert result_off["success"] is True
        assert result_off["created"] == 1
        assert result_off["updated"] == 1
        assert result_off["skipped_not_installed"] == 1
        assert result_off["metadata_check"] == "started"
        expected_ids = sorted([*result_off["created_ids"], *result_off["updated_ids"]])
        assert len(checked_calls) == 1
        assert sorted(checked_calls[0]) == expected_ids
        assert len(expected_ids) == 2

        matched = database.get_game(existing_id)
        assert matched is not None
        assert matched["progress"] == "updated note"

        # With include_not_installed=True: new tracked added as wishlist and included in check
        checked_calls.clear()
        result_on = api.import_external_library(
            "lewdcorner_launcher",
            str(source),
            {"include_not_installed": True},
        )
        assert result_on["success"] is True
        assert result_on["created"] == 1
        assert result_on["wishlist_games"] == 1
        assert result_on["metadata_check"] == "started"
        assert len(checked_calls) == 1
        assert sorted(checked_calls[0]) == sorted(
            [*result_on["created_ids"], *result_on["updated_ids"]]
        )
    finally:
        api.cover_cache.stop()


def test_playnite_import_skips_the_new_game_collection(tmp_path, monkeypatch):
    from core import database

    monkeypatch.setattr(database, "DATA_DIR", str(tmp_path / "data"))
    database.create_collection("Inbox")
    update_setting("new_game_collection", "Inbox")
    result = import_external_library("playnite", str(PLAYNITE_FIXTURE / "games.db"))
    assert result["created"] == 146
    games = get_all_games()
    novel = next(game for game in games if game["title"] == "Fixture novel")
    assert novel["collections"] == ["Favorites VN", "Backlog"]
    assert not any("Inbox" in game["collections"] for game in games)

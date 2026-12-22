# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

import os
import shutil
from datetime import datetime
from pathlib import Path

import pytest

from core import game_saves
from core.game_saves import (
    INFO_NOTE_SUFFIX,
    BackupReason,
    GameSavesError,
    NothingToBackUpError,
    SaveLocation,
    backup_saves,
    detect_save_locations,
    game_backup_dir,
    import_saves,
    list_backups,
    new_backup_name,
    prune_backups,
    read_backup_reason,
    resolve_backup,
    resolve_effective_folder,
    validate_save_override,
)

NOW = datetime(2026, 10, 23, 12, 0, 0)


def _write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(text)
    return path


def _tree(root: Path) -> dict[str, str]:
    return {
        os.path.relpath(p, root).replace(os.sep, "/"): p.read_text()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.fixture(autouse=True)
def _linux_host(monkeypatch, tmp_path, tmp_path_factory):
    db_dir = tmp_path_factory.mktemp("saves-db")
    monkeypatch.setattr("core.database.DB_PATH", str(db_dir / "saves.db"))
    from core.database import init_db

    init_db()
    # expanduser("~") reads USERPROFILE on Windows and HOME elsewhere.
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))


# ── 2.1 Detection ────────────────────────────────────────────────────────


def test_exe_folder_with_loose_saves_is_not_eligible(tmp_path):
    game = tmp_path / "game"
    _ = _write(game / "run.exe")
    _ = _write(game / "slot1.save")

    results = detect_save_locations(str(game / "run.exe"), "Run", windows=False)

    assert [(r["path"], r["eligible"]) for r in results] == [(str(game), False)]


def test_in_folder_save_dir_is_eligible(tmp_path):
    game = tmp_path / "game"
    _ = _write(game / "run.exe")
    _ = _write(game / "game" / "saves" / "1.save")

    results = detect_save_locations(str(game / "run.exe"), "Run", windows=False)

    assert [(r["path"], r["eligible"]) for r in results] == [
        (str(game / "game" / "saves"), True)
    ]


def test_renpy_folder_is_eligible(tmp_path):
    saves = tmp_path / "home" / ".renpy" / "MyGame-123"
    saves.mkdir(parents=True)

    results = detect_save_locations(
        str(tmp_path / "missing" / "run.exe"), "My Game", windows=False
    )

    assert [(r["path"], r["eligible"]) for r in results] == [(str(saves), True)]


# ── 2.2 Effective folder ─────────────────────────────────────────────────


def _loc(path: str, eligible: bool = True) -> SaveLocation:
    return {"path": path, "type": "t", "description": "d", "eligible": eligible}


def test_resolve_effective_folder_rules():
    assert resolve_effective_folder("/o", [_loc("/a"), _loc("/b")]) == "/o"
    assert resolve_effective_folder("  ", [_loc("/a")]) == "/a"
    assert resolve_effective_folder("", [_loc("/a"), _loc("/b")]) == ""
    assert resolve_effective_folder("", [_loc("/exe", eligible=False)]) == ""
    assert resolve_effective_folder("", [_loc("/exe", False), _loc("/a")]) == "/a"
    assert resolve_effective_folder("", []) == ""


# ── 2.3 Names, listing, pruning ──────────────────────────────────────────


def test_backup_names_get_a_suffix_on_collision(tmp_path):
    assert new_backup_name(str(tmp_path), NOW) == "2026-10-23_12-00-00"
    (tmp_path / "2026-10-23_12-00-00").mkdir()
    assert new_backup_name(str(tmp_path), NOW) == "2026-10-23_12-00-00-1"
    (tmp_path / "2026-10-23_12-00-00-1").mkdir()
    assert new_backup_name(str(tmp_path), NOW) == "2026-10-23_12-00-00-2"


def test_backup_names_do_not_reuse_a_lower_suffix_after_pruning(tmp_path):
    # Pruning can delete the base folder while a suffixed backup stays.
    (tmp_path / "2026-10-23_12-00-00-1").mkdir()

    assert new_backup_name(str(tmp_path), NOW) == "2026-10-23_12-00-00-2"


def test_same_second_backups_stay_in_creation_order_and_respect_retention(tmp_path):
    saves = tmp_path / "saves"
    _ = _write(saves / "a.save")
    root = tmp_path / "backups"

    names = [backup_saves(str(saves), str(root), 1, 1, now=NOW).name for _ in range(3)]

    assert names == [
        "2026-10-23_12-00-00",
        "2026-10-23_12-00-00-1",
        "2026-10-23_12-00-00-2",
    ]
    assert list_backups(str(root / "1")) == ["2026-10-23_12-00-00-2"]


def test_list_backups_orders_newest_first_and_ignores_foreign(tmp_path):
    names = [
        "2026-10-23_12-00-00",
        "2026-10-23_12-00-00-2",
        "2026-10-23_12-00-00-10",
        "2026-10-22_08-00-00",
    ]
    for name in names:
        (tmp_path / name).mkdir()
    (tmp_path / "my own notes").mkdir()
    (tmp_path / ".2026-10-24_00-00-00.partial").mkdir()
    _ = _write(tmp_path / "2026-10-25_00-00-00")  # a file, not a backup

    assert list_backups(str(tmp_path)) == [
        "2026-10-23_12-00-00-10",
        "2026-10-23_12-00-00-2",
        "2026-10-23_12-00-00",
        "2026-10-22_08-00-00",
    ]
    assert list_backups(str(tmp_path / "nope")) == []


def test_prune_keeps_newest_foreign_folders_and_protected(tmp_path):
    for day in range(1, 6):
        (tmp_path / f"2026-10-0{day}_00-00-00").mkdir()
    (tmp_path / "keep me").mkdir()

    deleted = prune_backups(str(tmp_path), 2, protect={"2026-10-01_00-00-00"})

    assert sorted(deleted) == ["2026-10-02_00-00-00", "2026-10-03_00-00-00"]
    assert sorted(os.listdir(tmp_path)) == [
        "2026-10-01_00-00-00",
        "2026-10-04_00-00-00",
        "2026-10-05_00-00-00",
        "keep me",
    ]


def test_prune_with_none_deletes_nothing(tmp_path):
    for day in range(1, 4):
        (tmp_path / f"2026-10-0{day}_00-00-00").mkdir()
    assert prune_backups(str(tmp_path), None) == []
    assert len(os.listdir(tmp_path)) == 3


# ── 2.4 Backup ───────────────────────────────────────────────────────────


def test_backup_copies_files_and_mtimes(tmp_path):
    saves = tmp_path / "saves"
    first = _write(saves / "1-1-LT1.save", "a")
    _ = _write(saves / "sub" / "persistent", "b")
    (saves / "empty-dir").mkdir()
    os.utime(first, (1_000_000_000, 1_000_000_000))
    root = tmp_path / "backups"

    info = backup_saves(str(saves), str(root), 7, None, now=NOW)

    backup = Path(info.path)
    assert backup == root / "7" / "2026-10-23_12-00-00"
    assert _tree(backup) == {"1-1-LT1.save": "a", "sub/persistent": "b"}
    assert (backup / "empty-dir").is_dir()
    assert int((backup / "1-1-LT1.save").stat().st_mtime) == 1_000_000_000
    assert (info.files, info.bytes, info.skipped_links) == (2, 2, 0)
    assert list_backups(game_backup_dir(str(root), 7)) == [info.name]


def test_backup_reason_is_kept_and_leaves_with_its_backup(tmp_path):
    saves = tmp_path / "saves"
    _ = _write(saves / "1.save")
    root = str(tmp_path / "backups")
    folder = game_backup_dir(root, 7)

    old = backup_saves(str(saves), root, 7, None, now=NOW).name
    # A backup from before reasons were recorded says nothing.
    assert read_backup_reason(folder, old) == {}
    manual = backup_saves(
        str(saves), root, 7, None, now=NOW, reason=BackupReason("manual", "0.9")
    ).name
    assert read_backup_reason(folder, manual) == {"kind": "manual", "version": "0.9"}
    switch = backup_saves(
        str(saves),
        root,
        7,
        1,
        now=NOW,
        reason=BackupReason("version_switch", "0.9", "0.8"),
    ).name
    assert read_backup_reason(folder, switch) == {
        "kind": "version_switch",
        "version": "0.9",
        "next_version": "0.8",
    }
    # Retention kept one backup: only its note stays, and it is not listed.
    assert list_backups(folder) == [switch]
    notes = [name for name in os.listdir(folder) if name.endswith(INFO_NOTE_SUFFIX)]
    assert notes == [f".{switch}{INFO_NOTE_SUFFIX}"]


def test_backup_reason_never_moves_to_another_backup(tmp_path):
    saves = tmp_path / "saves"
    _ = _write(saves / "1.save")
    root = str(tmp_path / "backups")
    folder = game_backup_dir(root, 7)
    name = backup_saves(
        str(saves), root, 7, None, now=NOW, reason=BackupReason("manual", "0.9")
    ).name

    # The same name, another folder: the note is not about this backup.
    os.rename(os.path.join(folder, name), tmp_path / "elsewhere")
    os.makedirs(os.path.join(folder, name))
    assert read_backup_reason(folder, name) == {}

    note = os.path.join(folder, f".{name}{INFO_NOTE_SUFFIX}")
    for broken in ("not json", "[]", "{}"):
        with open(note, "w", encoding="utf-8") as handle:
            _ = handle.write(broken)
        assert read_backup_reason(folder, name) == {}


def test_backup_survives_a_reason_that_cannot_be_written(tmp_path, monkeypatch):
    saves = tmp_path / "saves"
    _ = _write(saves / "1.save")
    root = str(tmp_path / "backups")

    def no_note(*_args: object) -> None:
        raise OSError("read-only")

    monkeypatch.setattr(game_saves, "write_backup_note", no_note)
    info = backup_saves(
        str(saves), root, 7, None, now=NOW, reason=BackupReason("manual")
    )
    assert list_backups(game_backup_dir(root, 7)) == [info.name]


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
def test_backup_skips_symlinks(tmp_path):
    saves = tmp_path / "saves"
    _ = _write(saves / "real.save")
    outside = _write(tmp_path / "outside" / "secret.txt")
    try:
        os.symlink(outside, saves / "link.txt")
        os.symlink(outside.parent, saves / "linked-dir", target_is_directory=True)
    except OSError:
        pytest.skip("symlinks not permitted")

    info = backup_saves(str(saves), str(tmp_path / "b"), 1, None, now=NOW)

    assert _tree(Path(info.path)) == {"real.save": "x"}
    assert info.skipped_links == 2


@pytest.mark.parametrize("kind", ["missing", "empty", "only_empty_dirs"])
def test_backup_of_nothing_creates_no_folder(tmp_path, kind):
    saves = tmp_path / "saves"
    if kind != "missing":
        saves.mkdir()
    if kind == "only_empty_dirs":
        (saves / "sub").mkdir()
    root = tmp_path / "backups"

    with pytest.raises(NothingToBackUpError):
        _ = backup_saves(str(saves), str(root), 1, None, now=NOW)

    assert not root.exists() or not any(root.rglob("*"))


def test_failed_copy_leaves_no_partial_or_final_folder(tmp_path, monkeypatch):
    saves = tmp_path / "saves"
    _ = _write(saves / "a.save")
    _ = _write(saves / "b.save")
    real_copy2 = shutil.copy2
    calls = {"n": 0}

    def flaky(src, dst, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError(28, "No space left on device")
        return real_copy2(src, dst, **kwargs)

    monkeypatch.setattr(game_saves.shutil, "copy2", flaky)
    root = tmp_path / "backups"

    with pytest.raises(GameSavesError, match="Backup failed"):
        _ = backup_saves(str(saves), str(root), 1, None, now=NOW)

    assert os.listdir(root / "1") == []


def test_backup_prunes_after_success_and_keeps_new_one(tmp_path):
    saves = tmp_path / "saves"
    _ = _write(saves / "a.save")
    root = tmp_path / "backups"
    for day in (1, 2, 3):
        (root / "1" / f"2026-10-0{day}_00-00-00").mkdir(parents=True)

    info = backup_saves(str(saves), str(root), 1, 2, now=NOW)

    assert set(info.pruned) == {"2026-10-01_00-00-00", "2026-10-02_00-00-00"}
    assert list_backups(str(root / "1")) == [info.name, "2026-10-03_00-00-00"]


def test_backup_refuses_when_saves_folder_contains_backups(tmp_path):
    saves = tmp_path / "saves"
    _ = _write(saves / "a.save")

    with pytest.raises(GameSavesError, match="contains"):
        _ = backup_saves(str(saves), str(saves / "inner"), 1, None, now=NOW)


def test_save_operations_refuse_a_folder_inside_the_backups_root(tmp_path):
    # An imported save_path_override can point here; never treat a backup as
    # a saves folder (it would copy or overwrite the backups themselves).
    root = tmp_path / "backups"
    backup = root / "1" / "2026-10-23_12-00-00"
    _ = _write(backup / "a.save", "x")
    source = tmp_path / "source"
    _ = _write(source / "b.save", "y")

    with pytest.raises(GameSavesError, match="inside"):
        _ = backup_saves(str(backup), str(root), 1, None, now=NOW)
    with pytest.raises(GameSavesError, match="inside"):
        _ = import_saves(str(source), str(backup), str(root), 1, None, now=NOW)

    assert _tree(backup) == {"a.save": "x"}


# ── 2.5 Import ───────────────────────────────────────────────────────────


def test_import_merges_and_backs_up_first(tmp_path):
    saves = tmp_path / "saves"
    _ = _write(saves / "1.save", "old1")
    _ = _write(saves / "2.save", "old2")
    source = tmp_path / "source"
    _ = _write(source / "2.save", "new2")
    _ = _write(source / "3.save", "new3")
    root = tmp_path / "backups"

    info = import_saves(str(source), str(saves), str(root), 5, None, now=NOW)

    assert _tree(saves) == {"1.save": "old1", "2.save": "new2", "3.save": "new3"}
    assert info.backup is not None
    assert _tree(Path(info.backup.path)) == {"1.save": "old1", "2.save": "old2"}
    assert list_backups(str(root / "5")) == [info.backup.name]


def test_failed_pre_import_backup_writes_nothing(tmp_path, monkeypatch):
    saves = tmp_path / "saves"
    _ = _write(saves / "1.save", "old")
    source = tmp_path / "source"
    _ = _write(source / "1.save", "new")
    _ = _write(source / "2.save", "new")

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(game_saves.shutil, "copy2", boom)

    with pytest.raises(GameSavesError, match="stopped to protect"):
        _ = import_saves(str(source), str(saves), str(tmp_path / "b"), 1, None)

    assert _tree(saves) == {"1.save": "old"}


def test_import_rejects_overlapping_source(tmp_path):
    saves = tmp_path / "saves"
    _ = _write(saves / "1.save")
    _ = _write(saves / "inner" / "2.save")
    _ = _write(tmp_path / "other.save")
    root = str(tmp_path / "b")

    for source in (saves, saves / "inner", tmp_path):
        with pytest.raises(GameSavesError, match="cannot be the saves folder"):
            _ = import_saves(str(source), str(saves), root, 1, None)

    assert not os.path.exists(root)
    assert _tree(saves) == {"1.save": "x", "inner/2.save": "x"}


@pytest.mark.parametrize("direction", ["file_over_dir", "dir_over_file"])
def test_import_type_conflict_stops_before_any_write(tmp_path, direction):
    saves = tmp_path / "saves"
    source = tmp_path / "source"
    _ = _write(source / "a.save", "new")
    if direction == "file_over_dir":
        _ = _write(source / "slot", "file")
        _ = _write(saves / "slot" / "inner.save", "old")
    else:
        _ = _write(source / "slot" / "inner.save", "new")
        _ = _write(saves / "slot", "old")
    root = tmp_path / "b"

    with pytest.raises(GameSavesError, match="Cannot import"):
        _ = import_saves(str(source), str(saves), str(root), 1, None)

    assert not (saves / "a.save").exists()
    assert not root.exists()


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
def test_import_replaces_a_file_symlink_instead_of_writing_through_it(tmp_path):
    saves = tmp_path / "saves"
    _ = _write(saves / "a.save", "old")
    victim = _write(tmp_path / "victim.txt", "ORIGINAL")
    try:
        os.symlink(victim, saves / "linked.save")
    except OSError:
        pytest.skip("symlinks not permitted")
    source = tmp_path / "source"
    _ = _write(source / "linked.save", "PWNED")

    info = import_saves(str(source), str(saves), str(tmp_path / "b"), 1, None)

    assert victim.read_text() == "ORIGINAL"
    assert not (saves / "linked.save").is_symlink()
    assert (saves / "linked.save").read_text() == "PWNED"
    assert info.backup is not None


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
def test_import_refuses_a_directory_symlink_that_leaves_the_saves_folder(tmp_path):
    saves = tmp_path / "saves"
    _ = _write(saves / "a.save", "old")
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        os.symlink(outside, saves / "sub")
    except OSError:
        pytest.skip("symlinks not permitted")
    source = tmp_path / "source"
    _ = _write(source / "sub" / "evil.txt", "PWNED")

    with pytest.raises(GameSavesError, match="symbolic link outside"):
        _ = import_saves(str(source), str(saves), str(tmp_path / "b"), 1, None)

    assert list(outside.iterdir()) == []
    assert not (tmp_path / "b").exists()
    assert _tree(saves) == {"a.save": "old"}


def test_import_creates_missing_target_without_backup(tmp_path):
    source = tmp_path / "source"
    _ = _write(source / "a.save", "a")
    _ = _write(source / "sub" / "b.save", "b")
    saves = tmp_path / "new" / "saves"
    root = tmp_path / "b"

    info = import_saves(str(source), str(saves), str(root), 1, None)

    assert _tree(saves) == {"a.save": "a", "sub/b.save": "b"}
    assert info.backup is None
    assert not root.exists()


def test_import_reports_an_invalid_saves_path(tmp_path):
    source = tmp_path / "source"
    _ = _write(source / "a.save")

    with pytest.raises(GameSavesError, match="not valid"):
        _ = import_saves(str(source), "/tmp/\0bad", str(tmp_path / "b"), 1, None)


def test_import_rejects_missing_or_empty_source(tmp_path):
    saves = tmp_path / "saves"
    with pytest.raises(GameSavesError, match="does not exist"):
        _ = import_saves(str(tmp_path / "nope"), str(saves), str(tmp_path), 1, None)
    (tmp_path / "empty").mkdir()
    with pytest.raises(GameSavesError, match="no files"):
        _ = import_saves(str(tmp_path / "empty"), str(saves), str(tmp_path), 1, None)


def test_restore_with_keep_one_never_prunes_its_own_source(tmp_path):
    saves = tmp_path / "saves"
    _ = _write(saves / "a.save", "first")
    root = tmp_path / "backups"
    first = backup_saves(str(saves), str(root), 1, 1, now=NOW)
    _ = _write(saves / "a.save", "second")

    info = import_saves(
        first.path, str(saves), str(root), 1, 1, now=datetime(2026, 10, 24)
    )

    assert _tree(saves) == {"a.save": "first"}
    assert info.backup is not None
    assert os.path.isdir(first.path)
    assert set(list_backups(str(root / "1"))) == {first.name, info.backup.name}


def test_restore_stamps_files_newer_than_the_other_renpy_copy(tmp_path):
    # Ren'Py loads whichever of its two save copies is newer, so a restored
    # save must not keep the backup's old time.
    saves = tmp_path / "saves"
    first = _write(saves / "1-1-LT1.save", "good")
    os.utime(first, (1_000_000_000, 1_000_000_000))
    root = tmp_path / "backups"
    backup = backup_saves(str(saves), str(root), 1, 5, now=NOW)
    _ = _write(saves / "1-1-LT1.save", "bad")
    other_copy = _write(tmp_path / "game-saves" / "1-1-LT1.save", "bad")

    _ = import_saves(
        backup.path, str(saves), str(root), 1, 5, now=datetime(2026, 10, 24)
    )

    restored = saves / "1-1-LT1.save"
    assert restored.read_text() == "good"
    assert restored.stat().st_mtime >= os.stat(other_copy).st_mtime


# ── 2.6 Override validation and backup lookup ────────────────────────────


def test_override_validation(tmp_path):
    root = str(tmp_path / "save-backups")
    assert validate_save_override("", root) == ""
    assert validate_save_override("   ", root) == ""

    home = tmp_path / "home"
    assert validate_save_override("~/.renpy/Game-1", root) == str(
        home / ".renpy" / "Game-1"
    )
    missing = tmp_path / "does" / "not" / "exist"
    assert validate_save_override(str(missing), root) == str(missing)

    with pytest.raises(GameSavesError, match="absolute"):
        _ = validate_save_override("relative/path", root)
    with pytest.raises(GameSavesError, match="not valid"):
        _ = validate_save_override("/tmp/\0bad", root)
    with pytest.raises(GameSavesError, match="backups folder"):
        _ = validate_save_override(os.path.join(root, "1", "x"), root)
    with pytest.raises(GameSavesError, match="backups folder"):
        _ = validate_save_override(root, root)
    existing_file = _write(tmp_path / "file.txt")
    with pytest.raises(GameSavesError, match="file"):
        _ = validate_save_override(str(existing_file), root)


def test_resolve_backup_rejects_traversal_and_missing(tmp_path):
    root = tmp_path / "backups"
    (root / "1" / "2026-10-23_12-00-00").mkdir(parents=True)
    (root / "2" / "2026-10-23_12-00-00").mkdir(parents=True)

    assert resolve_backup(str(root), 1, "2026-10-23_12-00-00") == str(
        root / "1" / "2026-10-23_12-00-00"
    )
    for bad in ("../2/2026-10-23_12-00-00", "..", "", "x", "2026-10-23_12-00-01"):
        with pytest.raises(GameSavesError):
            _ = resolve_backup(str(root), 1, bad)


def test_wine_prefix_finds_renpy_saves(tmp_path):
    # Ren'Py under Wine writes to %APPDATA%\RenPy\<game>-<hash>, one level
    # below the AppData entry, so the generic folder match never sees it.
    prefix = tmp_path / "prefix"
    saves = (
        prefix
        / "drive_c"
        / "users"
        / "steamuser"
        / "AppData"
        / "Roaming"
        / "RenPy"
        / "Zelda-1234567890"
    )
    _write(saves / "1-1-LT1.save")
    _write(saves.parent / "OtherApp-42" / "other.save")

    results = detect_save_locations(
        "/games/Zelda/Game.exe",
        "Zelda",
        custom_prefix=str(prefix),
        windows=False,
    )

    assert [(r["path"], r["eligible"]) for r in results] == [(str(saves), True)]
    assert results[0]["type"] == "Ren'Py"


def test_wine_prefix_finds_local_low_developer_game(tmp_path):
    # %LOCALAPPDATA%Low\<developer>\<game> is the layout the save-folder spec
    # documents for a prefix; the developer folder itself is not the saves.
    prefix = tmp_path / "prefix"
    developer = (
        prefix / "drive_c" / "users" / "steamuser" / "AppData" / "LocalLow" / "Dev"
    )
    saves = developer / "Zelda"
    _write(saves / "save.dat")

    results = detect_save_locations(
        "/games/Zelda/Game.exe",
        "Zelda",
        custom_prefix=str(prefix),
        windows=False,
    )

    assert [(r["path"], r["eligible"]) for r in results] == [(str(saves), True)]
    assert str(developer) not in {r["path"] for r in results}


def test_wine_prefix_finds_the_spec_local_low_layout(tmp_path):
    prefix = tmp_path / "prefix"
    saves = (
        prefix
        / "drive_c"
        / "users"
        / "steamuser"
        / "AppData"
        / "LocalLow"
        / "Dev"
        / "Game"
    )
    _write(saves / "save.dat")

    results = detect_save_locations(
        "/games/Game/Game.exe",
        "Game",
        custom_prefix=str(prefix),
        windows=False,
    )

    assert [(r["path"], r["eligible"]) for r in results] == [(str(saves), True)]


def test_windows_local_low_does_not_settle_for_the_developer_folder(tmp_path):
    saves = tmp_path / "home" / "AppData" / "LocalLow" / "Dev" / "Zelda"
    _write(saves / "save.dat")

    results = detect_save_locations("/games/Zelda/Game.exe", "Zelda", windows=True)

    assert [(r["path"], r["eligible"]) for r in results] == [(str(saves), True)]
    assert str(saves.parent) not in {r["path"] for r in results}


def test_windows_local_low_ignores_another_game_named_like_a_generic_exe(tmp_path):
    other = tmp_path / "home" / "AppData" / "LocalLow" / "OtherDev" / "Game"
    _write(other / "save.dat")

    assert detect_save_locations("/games/Zelda/Game.exe", "Zelda", windows=True) == []
    assert detect_save_locations("/games/Zelda/Game.exe", windows=True) == []


def test_windows_local_low_matches_an_exact_specific_exe_name(tmp_path):
    saves = tmp_path / "home" / "AppData" / "LocalLow" / "Studio" / "StarQuest"
    _write(saves / "save.dat")

    results = detect_save_locations(
        "/games/sq/StarQuest.exe", "Star Quest: Remastered", windows=True
    )

    assert [(r["path"], r["eligible"]) for r in results] == [(str(saves), True)]


def test_wine_prefix_documents_my_games_prefers_the_game_folder(tmp_path):
    prefix = tmp_path / "prefix"
    container = prefix / "drive_c" / "users" / "steamuser" / "Documents" / "My Games"
    saves = container / "Zelda"
    _write(saves / "save.dat")
    _write(container / "OtherGame" / "other.dat")

    results = detect_save_locations(
        "/games/Zelda/Game.exe",
        "Zelda",
        custom_prefix=str(prefix),
        windows=False,
    )

    assert [(r["path"], r["eligible"]) for r in results] == [(str(saves), True)]
    assert str(container) not in {r["path"] for r in results}


def test_windows_documents_my_games_container_is_not_a_saves_folder(tmp_path):
    container = tmp_path / "home" / "Documents" / "My Games"
    (container / "OtherGame").mkdir(parents=True)

    results = detect_save_locations("/games/Zelda/Game.exe", "Zelda", windows=True)

    assert results == []


def test_wine_prefix_keeps_a_game_named_appdata_folder(tmp_path):
    prefix = tmp_path / "prefix"
    saves = prefix / "drive_c" / "users" / "steamuser" / "AppData" / "Roaming" / "Game"
    _write(saves / "save.dat")

    results = detect_save_locations(
        "/games/Zelda/Game.exe",
        "Zelda",
        custom_prefix=str(prefix),
        windows=False,
    )

    assert [(r["path"], r["eligible"]) for r in results] == [(str(saves), True)]


def test_sandbox_renpy_detection_includes_real_and_sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    sandbox = tmp_path / "data/sandbox/12/home/.renpy/Story-123"
    real = tmp_path / "home/.renpy/Story-123"
    _write(sandbox / "save.dat")
    _write(real / "save.dat")
    locations = detect_save_locations(
        "/games/Story.sh", "Story", windows=False, game_id=12, sandbox_enabled=True
    )
    paths = {item["path"] for item in locations}
    assert str(sandbox) in paths and str(real) in paths
    locations = detect_save_locations(
        "/games/Story.sh", "Story", windows=False, game_id=12, sandbox_enabled=False
    )
    assert str(sandbox) not in {item["path"] for item in locations}
    shutil.rmtree(real)
    locations = detect_save_locations(
        "/games/Story.sh", "Story", windows=False, game_id=12, sandbox_enabled=True
    )
    assert resolve_effective_folder("", locations) == str(sandbox)


@pytest.mark.skipif(os.name == "nt", reason="Wine prefixes are Linux-only")
def test_sandboxed_wine_game_saves_are_found_in_its_own_prefix(tmp_path, monkeypatch):
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(
        game_saves, "get_setting", lambda _key: str(tmp_path / "global")
    )
    saves = (
        tmp_path
        / "data/sandbox/12/prefix/drive_c/users/steamuser/AppData/Roaming/Zelda"
    )
    _write(saves / "save.dat")
    _write(tmp_path / "global/drive_c/users/steamuser/AppData/Roaming/Zelda/save.dat")

    locations = detect_save_locations(
        "/games/Zelda/Game.exe",
        "Zelda",
        windows=False,
        game_id=12,
        sandbox_enabled=True,
    )

    assert resolve_effective_folder("", locations) == str(saves)


def test_sandbox_windows_profile_detection(tmp_path, monkeypatch):
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    saved = tmp_path / "data/sandbox/12/user/current/AppData/Roaming/RenPy/Story-123"
    _write(saved / "save.dat")
    locations = detect_save_locations(
        "/games/Story.exe", "Story", windows=True, game_id=12, sandbox_enabled=True
    )
    assert str(saved) in {item["path"] for item in locations}


def test_profile_folders_need_a_real_name_match(tmp_path):
    home = tmp_path / "home"
    for name in ("autostart", "libreoffice", "OfficeAffairs", "pulse"):
        (home / ".config" / name).mkdir(parents=True)
    results = detect_save_locations(
        "/games/oa/start.exe", "Office Affairs", windows=False, _profile_home=str(home)
    )
    assert [os.path.basename(r["path"]) for r in results] == ["OfficeAffairs"]


@pytest.mark.parametrize(
    ("exe", "own"), [("Game.exe", "Game-Saves"), ("Launcher.exe", "launcher")]
)
def test_generic_exe_name_does_not_match_other_apps(tmp_path, exe, own):
    home = tmp_path / "home"
    for name in (
        "GameMaker",
        "GameMakerStudio2",
        "PrismLauncher",
        "heroic-launcher",
        own,
    ):
        (home / ".config" / name).mkdir(parents=True, exist_ok=True)
    results = detect_save_locations(
        f"/games/x/{exe}", "Zq", windows=False, _profile_home=str(home)
    )
    assert [os.path.basename(r["path"]) for r in results] == [own]


def test_my_documents_link_is_not_a_second_location(tmp_path):
    user = tmp_path / "prefix" / "drive_c" / "users" / "steamuser"
    saves = user / "Documents" / "Zelda Quest"
    saves.mkdir(parents=True)
    os.symlink("Documents", user / "My Documents")
    results = detect_save_locations(
        "/games/z/zq.exe",
        "Zelda Quest",
        custom_prefix=str(tmp_path / "prefix"),
        windows=False,
        _profile_home=str(tmp_path / "nohome"),
    )
    assert len([r for r in results if r["eligible"]]) == 1


def test_windows_finds_saves_in_a_moved_documents_folder(tmp_path, monkeypatch):
    import core.game_saves as game_saves
    from core.host_platform import WINDOWS_FOLDER_DOCUMENTS

    onedrive = tmp_path / "OneDrive" / "Documents"
    saves = onedrive / "My Games" / "Zelda"
    _write(saves / "save.dat")
    monkeypatch.setattr(
        game_saves,
        "windows_known_folder",
        lambda folder: str(onedrive) if folder == WINDOWS_FOLDER_DOCUMENTS else "",
    )

    results = detect_save_locations("/games/Zelda/Game.exe", "Zelda", windows=True)

    assert str(saves) in {r["path"] for r in results}


@pytest.mark.parametrize("sandboxed", [True, False])
def test_builtin_web_player_storage_is_a_save_location(
    tmp_path, monkeypatch, sandboxed
):
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    storage = tmp_path / "data/web-player/5"
    _write(storage / "data/Local Storage/leveldb/000003.log")
    locations = detect_save_locations(
        "/games/web/index.html",
        "Web",
        windows=False,
        game_id=5,
        sandbox_enabled=sandboxed,
        web_player=True,
    )
    assert {"path": str(storage), "type": "Web Player"}.items() <= locations[0].items()
    assert locations[0]["eligible"]
    assert resolve_effective_folder("", locations) == str(storage)
    # A System browser game keeps its saves outside wLib's data folder.
    locations = detect_save_locations(
        "/games/web/index.html",
        "Web",
        windows=False,
        game_id=5,
        sandbox_enabled=sandboxed,
        web_player=False,
    )
    assert str(storage) not in {item["path"] for item in locations}


def test_web_player_storage_missing_is_not_listed(tmp_path, monkeypatch):
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    assert not detect_save_locations(
        "/games/web/index.html", "Web", windows=False, game_id=5, web_player=True
    )


def test_short_exe_name_does_not_match_other_renpy_folders(tmp_path):
    home = tmp_path / "home"
    own = home / ".renpy" / "Zelda-1234567890"
    for path in (own, home / ".renpy" / "MyGame-111", home / ".renpy" / "Endgame-222"):
        _write(path / "1-1-LT1.save")
    results = detect_save_locations(
        "/games/z/game.exe", "Zelda", windows=False, _profile_home=str(home)
    )
    assert [r["path"] for r in results] == [str(own)]
    # A specific executable name still matches as a whole word.
    other = home / "other" / ".renpy"
    _write(other / "MyStory-1" / "a.save")
    _write(other / "Storyteller-2" / "a.save")
    results = detect_save_locations(
        "/games/z/Story.sh", "Zq", windows=False, _profile_home=str(home / "other")
    )
    assert [os.path.basename(r["path"]) for r in results] == ["MyStory-1"]


def test_one_title_word_does_not_match_a_longer_name(tmp_path):
    home = tmp_path / "home"
    for name in ("Mansion Of Souls", "TheMansion-Saves", "Mansion"):
        (home / ".config" / name).mkdir(parents=True)
    results = detect_save_locations(
        "/games/m/tm.exe", "The Mansion", windows=False, _profile_home=str(home)
    )
    assert sorted(os.path.basename(r["path"]) for r in results) == [
        "Mansion",
        "TheMansion-Saves",
    ]


def test_renpy_exe_name_matches_versioned_and_split_folder_names(tmp_path):
    base = tmp_path / ".renpy"
    for name in ("MyGame-0.5-1234", "My_Game-12", "Mygamer-1", "Other-1"):
        (base / name).mkdir(parents=True)
    found = sorted(
        os.path.basename(p) for p in game_saves._renpy_children(str(base), "", "mygame")
    )
    assert found == ["MyGame-0.5-1234", "My_Game-12"]


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        ("CaribdisEternum", True),
        ("Eternum Saves", True),
        ("Eternum v2", True),
        ("Eternum Of Souls", False),
    ],
)
def test_one_title_word_allows_a_developer_prefix_only(entry, expected):
    assert game_saves._name_matches_game(entry, "Eternum", "game") is expected


@pytest.mark.parametrize(
    ("launched", "previous", "expected"),
    [
        ("v0.8", "0.9", True),
        ("0.9", "v0.8", True),
        ("0.9", "v0.9", False),
        ("v0.9", "0.9", False),
        ("0.9-final", "0.9", False),
        ("", "0.9", False),
        ("0.9", "", False),
        ("   ", "0.9", False),
        (None, "0.9", False),
    ],
)
def test_is_version_switch_rules(launched, previous, expected):
    assert game_saves.is_version_switch(launched, previous) is expected


def test_resolve_game_saves_folder_prefers_override_without_detection(
    tmp_path, monkeypatch
):
    override = tmp_path / "custom-saves"
    override.mkdir()
    called = False

    def fail_detect(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError(
            "detect_save_locations should not run when override is set"
        )

    monkeypatch.setattr(game_saves, "detect_save_locations", fail_detect)
    effective, detected = game_saves.resolve_game_saves_folder(
        {"exe_path": str(tmp_path / "game.exe"), "save_path_override": str(override)},
        1,
    )
    assert effective == str(override)
    assert detected == []
    assert called is False

    # Without an override, a single eligible detected folder is returned; multiple returns "".
    monkeypatch.setattr(
        game_saves,
        "detect_save_locations",
        lambda *args, **kwargs: [_loc(str(tmp_path / "one"))],
    )
    effective_single, detected_single = game_saves.resolve_game_saves_folder(
        {"exe_path": str(tmp_path / "game.exe"), "save_path_override": ""},
        1,
    )
    assert effective_single == str(tmp_path / "one")
    assert len(detected_single) == 1

    monkeypatch.setattr(
        game_saves,
        "detect_save_locations",
        lambda *args, **kwargs: [_loc(str(tmp_path / "a")), _loc(str(tmp_path / "b"))],
    )
    effective_multi, _ = game_saves.resolve_game_saves_folder(
        {"exe_path": str(tmp_path / "game.exe"), "save_path_override": ""},
        1,
    )
    assert effective_multi == ""

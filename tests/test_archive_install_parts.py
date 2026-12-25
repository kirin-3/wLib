# SPDX-License-Identifier: GPL-3.0-or-later
"""Installing the parts of one game (seasons, episodes) from archives."""

from __future__ import annotations

import os
import sqlite3
import sys
import threading
import zipfile
from pathlib import Path

import pytest

from core import archive_install, database as db
from core.archive_install import (
    ArchiveInstallError,
    InstallCancelled,
    install_archive,
    pattern_destination,
)
from core.versions import has_update

PATTERN = "{creator}/{title}/{version}"


@pytest.fixture
def library(tmp_path):
    folder = tmp_path / "games"
    folder.mkdir()
    db.init_db()
    db.update_setting("library_folder", str(folder))
    return folder


def _archive(tmp_path, name="part.zip", files=None):
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as zf:
        for rel, data in (files or {"Game.exe": b"new"}).items():
            zf.writestr(rel, data)
    return str(path)


def _build(folder: Path, exe=b"old") -> str:
    folder.mkdir(parents=True)
    (folder / "Game.exe").write_bytes(exe)
    (folder / "save.sav").write_text(f"save of {folder.name}")
    return str(folder / "Game.exe")


def _game(library, *, version="S3 v0.19", latest="S3 v0.19", label="Season 3") -> int:
    exe = _build(library / "Dev" / "Title" / (version or label))
    game_id = db.add_game("Title", exe, version=version, developer="Dev")
    assert game_id is not None
    db.update_game(game_id, {"latest_version": latest, "default_target_label": label})
    return game_id


def _install(tmp_path, library, game_id, part="", version="", files=None, **options):
    options.setdefault("mode", "part")
    options.setdefault("pattern", PATTERN)
    return install_archive(
        _archive(tmp_path, files=files),
        library_folder=str(library),
        title="Title",
        creator="Dev",
        version=version,
        game_id=game_id,
        part=part,
        **options,
    )


def _state(game_id):
    game = db.get_game(game_id)
    assert game is not None
    targets = {
        t["label"]: (t["version_kind"], t["version"])
        for t in db.list_game_launch_targets(game_id)
    }
    return (
        game["default_target_label"],
        db.default_target_version(game),
        game["version"],
        targets,
    )


def _shows_update(game_id) -> bool:
    game = db.get_game(game_id) or {}
    return has_update(game["version"], game["latest_version"], game["skipped_version"])


def _tree(folder: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(folder)): p.read_bytes()
        for p in folder.rglob("*")
        if p.is_file()
    }


# --- Adding a part ---------------------------------------------------------


def test_older_part_is_added_beside_the_default(tmp_path, library):
    game_id = _game(library)
    old = library / "Dev" / "Title" / "S3 v0.19"
    before = _tree(old)
    result = _install(tmp_path, library, game_id, "Season 2")
    folder = library / "Dev" / "Title" / "Season 2"
    assert result["destination"] == str(folder)
    assert result["exe_path"] == str(folder / "Game.exe")
    target = result["installed_target"]
    assert target["install_root"] == str(folder)
    assert _state(game_id) == (
        "Season 3",
        "S3 v0.19",
        "S3 v0.19",
        {"Season 2": ("part", "")},
    )
    assert not _shows_update(game_id)
    assert _tree(old) == before
    assert not (folder / "save.sav").exists()
    assert [e["version"] for e in db.get_version_events(game_id)] == ["Season 2"]


def test_current_part_becomes_the_default(tmp_path, library):
    game_id = _game(library, version="S3 v0.24", latest="S4 v0.25")
    result = _install(
        tmp_path,
        library,
        game_id,
        "Season 4",
        "S4 v0.25",
        part_current=True,
        make_default=True,
    )
    assert result["installed_target"] is None
    assert _state(game_id) == (
        "Season 4",
        "S4 v0.25",
        "S4 v0.25",
        {"Season 3": ("part", "S3 v0.24")},
    )
    demoted = db.list_game_launch_targets(game_id)[0]
    assert demoted["install_root"] == str(library / "Dev" / "Title" / "S3 v0.24")
    assert (db.get_game(game_id) or {})["exe_path"] == result["exe_path"]
    assert not _shows_update(game_id)


def test_current_part_without_play_keeps_the_default(tmp_path, library):
    game_id = _game(library, version="S3 v0.24", latest="S4 v0.25")
    _install(tmp_path, library, game_id, "Season 4", "S4 v0.25", part_current=True)
    assert _state(game_id) == (
        "Season 3",
        "S3 v0.24",
        "S4 v0.25",
        {"Season 4": ("part", "S4 v0.25")},
    )


def test_a_part_with_the_latest_version_is_the_current_release(tmp_path, library):
    game_id = _game(library, version="S3 v0.24", latest="S4 v0.25")
    _install(tmp_path, library, game_id, "Season 4", "S4 v0.25")
    assert _state(game_id)[2] == "S4 v0.25"


def test_older_part_as_the_default_keeps_the_installed_version(tmp_path, library):
    game_id = _game(library)
    _install(tmp_path, library, game_id, "Season 1", make_default=True)
    assert _state(game_id) == (
        "Season 1",
        "",
        "S3 v0.19",
        {"Season 3": ("part", "S3 v0.19")},
    )
    assert not _shows_update(game_id)


def test_the_installed_part_gets_the_entered_name(tmp_path, library):
    game_id = _game(library, version="33a", latest="34", label="")
    with pytest.raises(ArchiveInstallError, match="name of the installed part"):
        _install(tmp_path, library, game_id, "Part 4", "34")
    _install(
        tmp_path,
        library,
        game_id,
        "Part 4",
        "34",
        part_current=True,
        make_default=True,
        installed_part="Part 3",
    )
    assert _state(game_id) == ("Part 4", "34", "34", {"Part 3": ("part", "33a")})


@pytest.mark.parametrize(
    ("part", "message"),
    [
        ("", "Enter a name"),
        ("season 3", "already has the part"),
        ("S2", "already has the part"),
    ],
)
def test_a_part_needs_a_new_name(tmp_path, library, part, message):
    game_id = _game(library)
    db.add_game_part(
        game_id, label="Season 2", exe_path=_build(library / "Dev/Title/Season 2")
    )
    with pytest.raises(ArchiveInstallError, match=message):
        _install(tmp_path, library, game_id, part)
    assert len(db.list_game_launch_targets(game_id)) == 1


def test_a_part_needs_an_installed_game_and_no_target(tmp_path, library):
    empty = db.add_game("Title", "")
    with pytest.raises(ArchiveInstallError, match="Install the game"):
        _install(tmp_path, library, empty, "Season 1")
    game_id = _game(library)
    with pytest.raises(ArchiveInstallError, match="cannot replace"):
        _install(tmp_path, library, game_id, "Season 1", target_id=1)


def test_failed_and_cancelled_installs_change_nothing(tmp_path, library, monkeypatch):
    game_id = _game(library)
    before = (db.get_game(game_id), _tree(library))

    def fail(path, staging, *args, **kwargs):
        (Path(staging) / "partial").write_bytes(b"x")
        raise ArchiveInstallError("Interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(archive_install, "extract_zip", fail)
        with pytest.raises(ArchiveInstallError, match="Interrupted"):
            _install(tmp_path, library, game_id, "Season 1", make_default=True)
    assert (db.get_game(game_id), _tree(library)) == before

    cancel = threading.Event()

    def stop(stage):
        if stage == "extracting":
            cancel.set()

    with pytest.raises(InstallCancelled):
        _install(
            tmp_path, library, game_id, "Season 1", cancel=cancel, progress_cb=stop
        )
    assert (db.get_game(game_id), _tree(library)) == before
    assert db.list_game_launch_targets(game_id) == []
    assert os.listdir(library / "Dev" / "Title") == ["S3 v0.19"]


# --- The folder of a part --------------------------------------------------


def _folder(library, game_id, name, version="", pattern=PATTERN, **options):
    return pattern_destination(
        str(library),
        pattern,
        "Dev",
        "Title",
        version,
        "",
        game_id=game_id,
        name=name,
        part=name,
        **{"mode": "part", **options},
    )


def test_part_folder_beside_a_default_without_a_version_folder(library):
    exe = _build(library / "Dev" / "Title")
    game_id = db.add_game("Title", exe, version="1", developer="Dev")
    assert game_id is not None
    db.update_game(game_id, {"default_target_label": "Season 3"})
    beside = str(library / "Dev" / "Title (Season 2)")
    assert _folder(library, game_id, "Season 2", pattern="{creator}/{title}") == beside
    # Inside the default's folder, uninstalling the default would delete it.
    assert _folder(library, game_id, "Season 2") == beside
    os.mkdir(beside)
    assert _folder(library, game_id, "Season 2") == f"{beside} 2"


def test_part_folder_is_never_around_another_part(library):
    game_id = _game(library)
    assert _folder(library, game_id, "Season 2", pattern="{creator}/{title}") == str(
        library / "Dev" / "Title (Season 2)"
    )


def test_a_game_file_loose_in_the_library_folder_blocks_no_folder(library):
    (library / "Game.exe").write_bytes(b"x")
    game_id = db.add_game("Title", str(library / "Game.exe"), developer="Dev")
    assert game_id is not None
    assert _folder(library, game_id, "Season 2") == str(
        library / "Dev" / "Title" / "Season 2"
    )


@pytest.mark.skipif(
    sys.platform == "win32", reason="symlinks need extra rights on Windows"
)
def test_part_folder_follows_symlinks(tmp_path, library):
    real = tmp_path / "elsewhere"
    exe = _build(real)
    (library / "Dev").mkdir()
    (library / "Dev" / "Title").symlink_to(real)
    game_id = db.add_game("Title", exe, version="1", developer="Dev")
    assert game_id is not None
    assert _folder(library, game_id, "Season 2") == str(
        library / "Dev" / "Title (Season 2)"
    )


@pytest.mark.skipif(sys.platform != "win32", reason="Windows path rules")
def test_part_folder_ignores_letter_case_on_windows(library):
    exe = _build(library / "Dev" / "Title").upper()
    game_id = db.add_game("Title", exe, version="1", developer="Dev")
    assert game_id is not None
    assert _folder(library, game_id, "Season 2") == str(
        library / "Dev" / "Title (Season 2)"
    )


def test_windows_paths_compare_without_letter_case(library, monkeypatch):
    """The same rule with Windows paths on every host."""
    import ntpath

    monkeypatch.setattr(archive_install, "_real", lambda p: ntpath.normcase(str(p)))

    def within(child, parent):
        return child == parent or child.startswith(parent.rstrip("\\") + "\\")

    monkeypatch.setattr(archive_install, "_is_within", within)
    monkeypatch.setattr(archive_install, "_absolute_game_path", lambda p: str(p or ""))
    monkeypatch.setattr(
        archive_install, "_old_install_root", lambda exe, *_a: ntpath.dirname(exe)
    )
    monkeypatch.setattr(archive_install.os.path, "dirname", ntpath.dirname)
    game_id = db.add_game("Title", r"d:\GAMES\Dev\title\Game.exe")
    assert game_id is not None
    assert (
        archive_install.part_destination(
            r"D:\Games\Dev\Title\Season 2",
            game_id,
            "Season 2",
            r"D:\Games",
            PATTERN,
            "Dev",
            "Title",
            "",
        )
        == r"D:\Games\Dev\Title (Season 2)"
    )


# --- Updates ---------------------------------------------------------------


def _game_with_older_default(library, installed="S3 v0.19", latest="S3 v0.19") -> int:
    """Default "Season 1" at 0.7 and the part "Season 3" with the release."""
    game_id = _game(library, version=installed, latest=latest)
    exe = _build(library / "Dev" / "Title" / "0.7")
    row = db.add_game_part(
        game_id,
        label="Season 1",
        exe_path=exe,
        version="0.7",
        make_default=True,
        default_root=str(library / "Dev" / "Title" / installed),
    )
    assert row is not None
    assert _state(game_id) == (
        "Season 1",
        "0.7",
        installed,
        {"Season 3": ("part", installed)},
    )
    return game_id


def _part_id(game_id, label) -> int:
    return next(
        t["id"] for t in db.list_game_launch_targets(game_id) if t["label"] == label
    )


def test_older_default_update_keeps_the_installed_version(tmp_path, library):
    game_id = _game_with_older_default(library)
    result = _install(tmp_path, library, game_id, "Season 1", "0.7.1", mode="update")
    assert _state(game_id) == (
        "Season 1",
        "0.7.1",
        "S3 v0.19",
        {"Season 3": ("part", "S3 v0.19")},
    )
    assert not _shows_update(game_id)
    assert result["removed_old"]
    assert not (library / "Dev/Title/0.7").exists()
    assert (library / "Dev/Title/S3 v0.19/save.sav").exists()
    assert (library / "Dev/Title/0.7.1/save.sav").read_text() == "save of 0.7"


def test_kept_version_has_the_version_of_the_replaced_part(tmp_path, library):
    game_id = _game_with_older_default(library)
    _install(
        tmp_path,
        library,
        game_id,
        "Season 1",
        "0.7.1",
        mode="update",
        old_version="keep",
    )
    assert _state(game_id)[3] == {
        "Season 3": ("part", "S3 v0.19"),
        "v0.7": ("kept", "0.7"),
    }


def test_current_part_updated_beside_another_default(tmp_path, library):
    game_id = _game_with_older_default(library, "S3 v0.18", "S3 v0.19")
    result = _install(
        tmp_path,
        library,
        game_id,
        "Season 3",
        "S3 v0.19",
        mode="update",
        target_id=_part_id(game_id, "Season 3"),
        part_current=True,
    )
    assert _state(game_id) == (
        "Season 1",
        "0.7",
        "S3 v0.19",
        {"Season 3": ("part", "S3 v0.19")},
    )
    assert not _shows_update(game_id)
    target = db.list_game_launch_targets(game_id)[0]
    assert target["install_root"] == result["destination"]
    assert result["removed_old"]
    assert not (library / "Dev/Title/S3 v0.18").exists()
    saved = library / "Dev/Title/S3 v0.19/save.sav"
    assert saved.read_text() == "save of S3 v0.18"


def test_a_new_release_in_a_part_gives_the_default_its_own_version(tmp_path, library):
    game_id = _game(library, version="S3 v0.24", latest="S4 v0.26")
    db.add_game_part(
        game_id,
        label="Season 4",
        exe_path=_build(library / "Dev/Title/S4 v0.20"),
        version="S4 v0.20",
        install_root=str(library / "Dev/Title/S4 v0.20"),
    )
    _install(
        tmp_path,
        library,
        game_id,
        "Season 4",
        "S4 v0.26",
        mode="update",
        target_id=_part_id(game_id, "Season 4"),
    )
    assert _state(game_id) == (
        "Season 3",
        "S3 v0.24",
        "S4 v0.26",
        {"Season 4": ("part", "S4 v0.26")},
    )


def test_an_outdated_download_does_not_set_the_version_back(tmp_path, library):
    """Season 3 was the current part when it was downloaded."""
    game_id = _game(library, version="S3 v0.18", latest="S4 v0.25")
    current = {"part_current": True, "make_default": True}
    _ = _install(tmp_path, library, game_id, "Season 4", "S4 v0.25", **current)
    _ = _install(
        tmp_path,
        library,
        game_id,
        "Season 3",
        "S3 v0.19",
        mode="update",
        target_id=_part_id(game_id, "Season 3"),
        part_current=True,
    )
    assert _state(game_id) == (
        "Season 4",
        "S4 v0.25",
        "S4 v0.25",
        {"Season 3": ("part", "S3 v0.19")},
    )
    assert not _shows_update(game_id)


def test_an_older_part_update_changes_only_that_part(tmp_path, library):
    game_id = _game(library)
    db.add_game_part(
        game_id,
        label="Season 1",
        exe_path=_build(library / "Dev/Title/0.7"),
        version="0.7",
    )
    _install(
        tmp_path,
        library,
        game_id,
        "Season 1",
        "0.7.1",
        mode="update",
        target_id=_part_id(game_id, "Season 1"),
    )
    assert _state(game_id) == (
        "Season 3",
        "S3 v0.19",
        "S3 v0.19",
        {"Season 1": ("part", "0.7.1")},
    )


def test_update_of_a_part_in_place_with_a_pattern_without_a_version(tmp_path, library):
    exe = _build(library / "Dev" / "Title")
    game_id = db.add_game("Title", exe, version="S3 v0.19", developer="Dev")
    assert game_id is not None
    db.update_game(game_id, {"default_target_label": "Season 3"})
    pattern = "{creator}/{title}"
    first = _install(tmp_path, library, game_id, "Season 2", "0.9", pattern=pattern)
    second = _install(
        tmp_path,
        library,
        game_id,
        "Season 2",
        "0.9.1",
        files={"Game.exe": b"newer"},
        mode="update",
        pattern=pattern,
        target_id=_part_id(game_id, "Season 2"),
    )
    folder = library / "Dev" / "Title (Season 2)"
    assert first["destination"] == second["destination"] == str(folder)
    assert (folder / "Game.exe").read_bytes() == b"newer"
    assert (library / "Dev" / "Title" / "Game.exe").read_bytes() == b"old"
    assert sorted(os.listdir(library / "Dev")) == ["Title", "Title (Season 2)"]
    assert _state(game_id)[3] == {"Season 2": ("part", "0.9.1")}


def test_an_in_place_update_refuses_a_folder_that_holds_another_part(tmp_path, library):
    exe = _build(library / "Dev" / "Title")
    game_id = db.add_game("Title", exe, version="1", developer="Dev")
    assert game_id is not None
    db.update_game(game_id, {"default_target_label": "Season 3"})
    inner = _build(library / "Dev" / "Title" / "s2")
    db.add_game_part(game_id, label="Season 2", exe_path=inner)
    result = _install(
        tmp_path,
        library,
        game_id,
        "Season 3",
        "2",
        mode="update",
        pattern="{creator}/{title}",
    )
    # The new files go beside it, and the old folder stays for Season 2.
    assert result["destination"] == str(library / "Dev" / "Title (Season 3)")
    assert not result["removed_old"]
    assert "Season 2" in str(result["kept_old_folder_reason"])
    assert os.path.isfile(inner)


def test_an_ordinary_target_with_the_name_becomes_a_part(tmp_path, library):
    game_id = _game(library)
    target = db.add_game_launch_target(
        game_id, "Season 2", _build(library / "Dev/Title/old s2")
    )
    _install(
        tmp_path,
        library,
        game_id,
        "Season 2",
        "0.9",
        mode="update",
        target_id=target["id"],
    )
    assert _state(game_id) == (
        "Season 3",
        "S3 v0.19",
        "S3 v0.19",
        {"Season 2": ("part", "0.9")},
    )


def test_an_ordinary_target_update_works_as_before(tmp_path, library):
    game_id = _game(library, latest="S3 v0.20")
    target = db.add_game_launch_target(
        game_id, "Config", _build(library / "Dev/Title/config")
    )
    _install(tmp_path, library, game_id, "", "9", mode="update", target_id=target["id"])
    assert _state(game_id) == ("Season 3", "9", "9", {"Config": ("", "")})


@pytest.mark.parametrize(
    ("label", "expected"),
    [("Season 3", "Season 4"), ("", "Season 4"), ("Japanese", "Japanese")],
)
def test_another_part_renames_the_default(tmp_path, library, label, expected):
    game_id = _game(library, version="33a", latest="S4 v0.25", label=label)
    _install(
        tmp_path,
        library,
        game_id,
        "Season 4",
        "S4 v0.25",
        mode="update",
        part_current=True,
    )
    assert _state(game_id) == (expected, "S4 v0.25", "S4 v0.25", {})


def test_another_part_renames_a_part(tmp_path, library):
    game_id = _game_with_older_default(library)
    _install(
        tmp_path,
        library,
        game_id,
        "Season 4",
        "S4 v0.1",
        mode="update",
        target_id=_part_id(game_id, "Season 3"),
        part_current=True,
    )
    assert _state(game_id) == (
        "Season 1",
        "0.7",
        "S4 v0.1",
        {"Season 4": ("part", "S4 v0.1")},
    )


def test_the_same_part_known_from_the_version_adds_no_name(tmp_path, library):
    game_id = _game(library, version="S3 v0.18", label="")
    _install(
        tmp_path,
        library,
        game_id,
        "Season 3",
        "S3 v0.19",
        mode="update",
        part_current=True,
    )
    assert _state(game_id) == ("", "S3 v0.19", "S3 v0.19", {})


def test_a_failed_library_write_changes_no_target(tmp_path, library, monkeypatch):
    game_id = _game_with_older_default(library)
    before = _state(game_id)
    target = db.list_game_launch_targets(game_id)[0]

    def fail(*_args, **_kwargs):
        raise OSError("disk I/O error")

    monkeypatch.setattr(db, "update_game", fail)
    with pytest.raises(OSError, match="disk I/O"):
        _install(
            tmp_path,
            library,
            game_id,
            "Season 3",
            "S3 v0.20",
            mode="update",
            target_id=target["id"],
        )
    assert _state(game_id) == before
    assert db.list_game_launch_targets(game_id) == [target]
    assert os.path.isfile(target["exe_path"])


def test_mods_move_with_the_updated_part_only(tmp_path, library):
    from core import game_mods

    game_id = _game_with_older_default(library)
    target = db.list_game_launch_targets(game_id)[0]
    folders = {
        "Season 1": library / "Dev/Title/0.7",
        "Season 3": library / "Dev/Title/S3 v0.19",
    }
    for name, folder in folders.items():
        game_mods.write_state(
            str(folder),
            game_mods.state_from_json(
                {"mods": [{"id": "a" * 8, "name": f"Mod of {name}", "enabled": False}]}
            ),
        )
        assert game_mods.has_mod_state(str(folder))
    result = _install(
        tmp_path,
        library,
        game_id,
        "Season 3",
        "S3 v0.20",
        mode="update",
        target_id=target["id"],
    )
    moved = game_mods.read_state(str(result["destination"]))
    kept = game_mods.read_state(str(folders["Season 1"]))
    assert [m.name for m in moved.mods] == ["Mod of Season 3"]
    assert [m.name for m in kept.mods] == ["Mod of Season 1"]


def test_added_files_stay_with_the_updated_part(tmp_path, library):
    from core import added_files, game_mods

    game_id = _game_with_older_default(library)
    target = db.list_game_launch_targets(game_id)[0]
    folders = [library / "Dev/Title/0.7", library / "Dev/Title/S3 v0.19"]
    for folder in folders:
        scan = added_files.scan_files(str(folder))
        assert added_files.save_installed_list(str(folder), scan)
        (folder / "patch.dll").write_text(folder.name)
    result = _install(
        tmp_path,
        library,
        game_id,
        "Season 3",
        "S3 v0.20",
        mode="update",
        target_id=target["id"],
    )
    assert result["added_files_kept"] == 1
    mod = game_mods.read_state(str(result["destination"])).mods[0]
    assert (mod.name, mod.files) == ("Added files from S3 v0.19", ["patch.dll"])
    assert (folders[0] / "patch.dll").read_text() == "0.7"
    assert not game_mods.has_mod_state(str(folders[0]))


# --- First install ---------------------------------------------------------


def _wishlisted(version="", latest="S3 v0.19") -> int:
    game_id = db.add_game("Title", "", version=version, developer="Dev")
    assert game_id is not None
    db.update_game(game_id, {"latest_version": latest})
    return game_id


def test_first_install_of_an_older_part(tmp_path, library):
    game_id = _wishlisted()
    result = _install(tmp_path, library, game_id, "Season 1", mode="update")
    assert result["destination"] == str(library / "Dev" / "Title" / "Season 1")
    assert _state(game_id) == ("Season 1", "", "", {})
    assert _shows_update(game_id)


def test_first_install_keeps_a_synced_version(tmp_path, library):
    game_id = _wishlisted(version="S3 v0.19")
    _install(tmp_path, library, game_id, "Season 1", "0.7", mode="update")
    assert _state(game_id) == ("Season 1", "0.7", "S3 v0.19", {})
    assert not _shows_update(game_id)


def test_first_install_of_the_current_part(tmp_path, library):
    game_id = _wishlisted()
    _install(
        tmp_path,
        library,
        game_id,
        "Season 3",
        "S3 v0.19",
        mode="update",
        part_current=True,
    )
    assert _state(game_id) == ("Season 3", "S3 v0.19", "S3 v0.19", {})


def test_first_install_without_a_part_works_as_before(tmp_path, library):
    game_id = _wishlisted()
    _install(tmp_path, library, game_id, "", "0.5", mode="update")
    assert _state(game_id) == ("", "0.5", "0.5", {})


def test_first_part_without_a_launch_file_keeps_its_version(tmp_path, library):
    game_id = _wishlisted(version="S3 v0.19")
    result = _install(
        tmp_path,
        library,
        game_id,
        "Season 1",
        "0.7",
        mode="update",
        files={"readme.txt": b"x"},
    )
    assert result["needs_executable"]
    chosen = os.path.join(str(result["destination"]), "start.bin")
    db.update_game(game_id, {"exe_path": chosen})
    assert _state(game_id) == ("Season 1", "0.7", "S3 v0.19", {})


# --- The bridge ------------------------------------------------------------


@pytest.fixture
def api(library):
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )

    db.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    db.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    return Api()


def _inspect(api, tmp_path, name, game_id, *args):
    info = api.inspect_archive(_archive(tmp_path, name), game_id, *args)
    assert info["success"], info
    return info


def test_inspect_plans_the_part_of_a_download(tmp_path, library, api):
    game_id = _game(library, version="S3 v0.24", latest="S4 v0.25")
    info = _inspect(api, tmp_path, "x.zip", game_id, None, None, "Season 4", True)
    assert info["part_plan"] == {
        "mode": "part",
        "reason": "",
        "target_id": None,
        "name": "Season 4",
        "installed_name": "Season 3",
        "installed_name_required": False,
        "make_default": True,
    }
    assert info["version"] == "S4 v0.25"
    older = _inspect(api, tmp_path, "x.zip", game_id, None, None, "Season 2", False)
    assert older["part_plan"]["mode"] == "part"
    assert not older["part_plan"]["make_default"]
    assert older["version"] == ""
    assert os.path.basename(older["destination"]) == "Season 2"


def test_inspect_reads_the_part_from_the_file_name(tmp_path, library, api):
    game_id = _game(library, version="S3 v0.24", latest="S4 v0.25")
    current = _inspect(api, tmp_path, "Title-S4-pc.zip", game_id)
    assert (current["part_name"], current["part_current"]) == ("Season 4", True)
    assert current["version"] == "S4 v0.25"
    older = _inspect(api, tmp_path, "Title-S2-v0.9-pc.zip", game_id)
    assert (older["part_name"], older["part_current"]) == ("Season 2", False)
    assert older["version"] == "0.9"
    unnamed = _inspect(api, tmp_path, "Title-pc.zip", game_id)
    assert unnamed["part_plan"]["mode"] == "ask"
    assert unnamed["part_plan"]["reason"] == "file_unnamed"


def test_inspect_updates_a_single_growing_build(tmp_path, library, api, monkeypatch):
    """The picker names no part when the thread has only one build."""
    from core.downloads import roots

    game_id = _game(library, version="Ch. 2 v1.0", latest="Ch. 3 v1.0", label="")
    monkeypatch.setattr(
        roots, "is_inside_known_area", lambda _path, kind: kind != "torrent"
    )
    info = _inspect(api, tmp_path, "Title-Ch.3-pc.zip", game_id)
    assert info["downloaded_by_wlib"]
    assert (info["part_plan"]["mode"], info["version"]) == ("update", "Ch. 3 v1.0")
    db.update_game(game_id, {"default_target_label": "Chapter 2"})
    info = _inspect(api, tmp_path, "Title-Ch.3-pc.zip", game_id)
    assert info["part_plan"]["mode"] == "ask"


def test_inspect_does_not_start_an_outdated_part(tmp_path, library, api):
    game_id = _game(library, version="S4 v0.25", latest="S4 v0.25", label="Season 4")
    info = _inspect(api, tmp_path, "x.zip", game_id, None, None, "Season 3", True)
    assert info["part_plan"]["mode"] == "part"
    assert not info["part_plan"]["make_default"]


def test_inspect_without_parts_works_as_before(tmp_path, library, api):
    game_id = _game(library, version="0.1", latest="0.2", label="")
    info = _inspect(api, tmp_path, "Title-pc.zip", game_id)
    assert (info["part_plan"]["mode"], info["version"]) == ("update", "0.2")


def test_inspect_ignores_wrong_part_types(tmp_path, library, api):
    game_id = _game(library)
    info = _inspect(api, tmp_path, "Title-pc.zip", game_id, None, None, ["x"], "yes")
    assert (info["part_name"], info["part_current"]) == ("", False)


def test_inspect_shows_the_folder_of_a_part_target(tmp_path, library, api):
    game_id = _game_with_older_default(library, "S3 v0.18", "S3 v0.19")
    target_id = _part_id(game_id, "Season 3")
    info = _inspect(api, tmp_path, "x.zip", game_id, target_id, None, "Season 3", True)
    assert info["old_folder"] == str(library / "Dev" / "Title" / "S3 v0.18")
    assert info["removable"]
    db.update_game_launch_target(target_id, {"version_kind": "kept"})
    refused = api.inspect_archive(_archive(tmp_path), game_id, target_id)
    assert "Version targets" in refused["error"]


def test_preview_and_install_use_the_same_folder(tmp_path, library, api):
    db.update_setting("library_folder_pattern", PATTERN)
    game_id = _game(library)
    options = {
        "mode": "part",
        "game_id": game_id,
        "library_folder": str(library),
        "title": "Title",
        "creator": "Dev",
        "version": "",
        "part_name": "Season 2",
    }
    preview = api.preview_install_destination(options)
    assert preview["destination"] == str(library / "Dev" / "Title" / "Season 2")
    assert preview["part_name_problem"] == ""
    taken = api.preview_install_destination({**options, "part_name": "season 3"})
    assert "already has" in taken["part_name_problem"]
    wrong = api.preview_install_destination({**options, "part_name": 5})
    assert wrong["destination"] == ""
    result = api.install_archive(
        {
            **options,
            "archive_path": _archive(tmp_path, "Title-S2-v9.zip"),
            "expected_destination": preview["destination"],
            "part_current": False,
            "make_default": False,
            "delete_archive": False,
        }
    )
    assert result["success"], result
    assert result["destination"] == preview["destination"]
    # The version stays as previewed; the file name does not fill it in.
    assert _state(game_id)[3] == {"Season 2": ("part", "")}


def test_install_refuses_wrong_part_types(tmp_path, library, api):
    game_id = _game(library)
    for bad in ({"part_name": 5}, {"part_name": "S2", "installed_part_name": []}):
        result = api.install_archive(
            {
                "mode": "part",
                "game_id": game_id,
                "archive_path": _archive(tmp_path),
                "title": "Title",
                **bad,
            }
        )
        assert result == {"success": False, "error": "Invalid part name."}
    assert db.list_game_launch_targets(game_id) == []


def test_update_preview_of_a_part_uses_its_folder(tmp_path, library, api):
    db.update_setting("library_folder_pattern", "{creator}/{title}")
    game_id = _game(library)
    beside = library / "Dev" / "Title (Season 2)"
    target = db.add_game_part(
        game_id,
        label="Season 2",
        exe_path=_build(beside),
        install_root=str(beside),
    )
    assert target is not None
    preview = api.preview_install_destination(
        {
            "mode": "update",
            "game_id": game_id,
            "target_id": target["id"],
            "library_folder": str(library),
            "title": "Title",
            "creator": "Dev",
            "version": "2",
            "part_name": "Season 2",
            "old_folder": str(beside),
        }
    )
    assert preview["destination"] == str(beside)
    assert preview["can_keep_old_version"] is False


# --- A target's own launch mode --------------------------------------------


def _modes(game_id):
    game = db.get_games_by_ids([game_id])[0]
    return game["default_launch_mode"], {
        t["label"]: t["launch_mode"] for t in db.list_game_launch_targets(game_id)
    }


@pytest.mark.parametrize(
    ("old_version", "kept"),
    [("keep", {"v0.8": "wine_proton"}), ("remove", {}), ("leave", {})],
)
def test_an_updated_default_follows_the_game_again(
    tmp_path, library, old_version, kept
):
    game_id = _game(library, version="0.8", latest="0.9", label="")
    db.update_game(game_id, {"default_launch_mode": "wine_proton"})
    _install(
        tmp_path, library, game_id, "", "0.9", mode="update", old_version=old_version
    )
    assert _modes(game_id) == ("", kept)
    assert db.get_games_by_ids([game_id])[0]["launch_mode"] == "auto"


def test_an_updated_target_follows_the_game_again(tmp_path, library):
    game_id = _game_with_older_default(library)
    config = db.add_game_launch_target(
        game_id,
        "Config",
        _build(library / "Dev/Title/config"),
        launch_mode="native",
    )
    season3 = _part_id(game_id, "Season 3")
    db.update_game(game_id, {"default_launch_mode": "auto"})
    db.update_game_launch_target(season3, {"launch_mode": "wine_proton"})
    _install(
        tmp_path,
        library,
        game_id,
        "Season 3",
        "S3 v0.20",
        mode="update",
        target_id=season3,
    )
    assert _modes(game_id) == ("auto", {"Season 3": "", "Config": "native"})
    _install(tmp_path, library, game_id, "", "9", mode="update", target_id=config["id"])
    assert _modes(game_id) == ("auto", {"Season 3": "", "Config": ""})


def test_a_new_part_follows_the_game(tmp_path, library):
    game_id = _game(library, version="S3 v0.24", latest="S4 v0.25")
    db.update_game(game_id, {"default_launch_mode": "rpgmaker_linux"})
    _install(tmp_path, library, game_id, "Season 2")
    assert _modes(game_id) == ("rpgmaker_linux", {"Season 2": ""})
    _install(tmp_path, library, game_id, "Season 4", "S4 v0.25", make_default=True)
    assert _modes(game_id) == ("", {"Season 2": "", "Season 3": "rpgmaker_linux"})


def test_a_new_version_follows_the_game(tmp_path, library):
    game_id = _game(library, version="0.8", latest="0.8", label="")
    db.update_game(game_id, {"default_launch_mode": "native"})
    _install(
        tmp_path, library, game_id, "", "0.8", mode="version", version_name="Japanese"
    )
    assert _modes(game_id) == ("native", {"Japanese": ""})


@pytest.mark.parametrize("target", [False, True])
def test_a_failed_update_keeps_the_launch_modes(tmp_path, library, monkeypatch, target):
    game_id = _game_with_older_default(library)
    season3 = _part_id(game_id, "Season 3")
    db.update_game(game_id, {"default_launch_mode": "native"})
    db.update_game_launch_target(season3, {"launch_mode": "wine_proton"})
    # The last write of the library transaction fails.
    with db.get_connection() as conn:
        conn.execute(
            "CREATE TRIGGER refuse BEFORE UPDATE ON games BEGIN SELECT RAISE(ABORT, 'refused'); END"
        )
        conn.commit()
    with pytest.raises(sqlite3.Error):
        _install(
            tmp_path,
            library,
            game_id,
            "Season 3" if target else "Season 1",
            "S3 v0.20" if target else "0.8",
            mode="update",
            target_id=season3 if target else None,
        )
    assert _modes(game_id) == ("native", {"Season 3": "wine_proton"})

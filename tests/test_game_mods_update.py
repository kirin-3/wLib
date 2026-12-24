# SPDX-License-Identifier: GPL-3.0-or-later
"""Game updates with mods: mods are turned off, compared and moved, or put back."""

import errno
import json
import os
import sqlite3
import zipfile

import pytest

import core.added_files as af
import core.archive_install as ai
import core.game_mods as gm
import core.game_mods_staging as gms
from core.database import (
    add_game,
    add_game_launch_target,
    get_game,
    init_db,
    update_setting,
)


def _write(root, rel, text="x"):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def _read(root, rel):
    with open(os.path.join(root, *rel.split("/")), encoding="utf-8") as handle:
        return handle.read()


def _zip(path, files):
    with zipfile.ZipFile(str(path), "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return str(path)


@pytest.fixture
def library(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    init_db()
    folder = tmp_path / "Library"
    folder.mkdir()
    update_setting("library_folders", json.dumps([str(folder)]))
    update_setting("library_folder", str(folder))
    return folder


GAME_FILES = {
    "Game.sh": "sh",
    "renpy/x.py": "r",
    "game/script.rpy": "script 0.5",
    "game/gui.rpy": "gui",
}


def _installed(library, folder="Game/0.5", version="0.5"):
    root = str(library / folder)
    for rel, text in GAME_FILES.items():
        _write(root, rel, text)
    game_id = add_game("Game", os.path.join(root, "Game.sh"), version=version)
    assert game_id is not None
    return int(game_id), root


def _add_mod(tmp_path, root, game_id, files, *, name="Mod", enable=True):
    source = tmp_path / f"src-{name}"
    for rel, text in files.items():
        _write(str(source), rel, text)
    staged = gms.stage_folder(root, str(source))
    mod = gm.add_staged_mod(
        root,
        game_id,
        staged,
        mod_root="",
        target="",
        name=name,
        made_for="0.5",
        source=name,
        added_at="2026-12-01T10:00:00",
        enable=enable,
    )
    return mod.id


def _update(library, archive, game_id, *, pattern="Game/{version}", **kwargs):
    return ai.install_archive(
        archive,
        library_folder=str(library),
        pattern=pattern,
        title="Game",
        version="0.6",
        game_id=game_id,
        **kwargs,
    )


NEW_FILES = {
    "Game.sh": "sh",
    "renpy/x.py": "r",
    "game/script.rpy": "script 0.6",
    "game/gui.rpy": "gui",
}


def test_update_into_new_folder_moves_mods_off_with_notes(tmp_path, library):
    game_id, old = _installed(library)
    changed_mod = _add_mod(
        tmp_path, old, game_id, {"game/script.rpy": "modded", "game/extra.rpy": "e"}
    )
    same_mod = _add_mod(
        tmp_path, old, game_id, {"game/gui.rpy": "modded gui"}, name="Gui"
    )
    idle_mod = _add_mod(
        tmp_path, old, game_id, {"game/z.rpy": "z"}, name="Idle", enable=False
    )
    assert _read(old, "game/script.rpy") == "modded"

    result = _update(
        library, _zip(tmp_path / "u.zip", NEW_FILES), game_id, remove_old=False
    )

    new = os.path.dirname(str(get_game(game_id)["exe_path"]))
    assert new == str(library / "Game" / "0.6")
    assert result["mods_moved"] == 3
    assert result["mods_turned_off"] == 2
    # The new version has its own files, not the mod's.
    assert _read(new, "game/script.rpy") == "script 0.6"
    assert not os.path.exists(os.path.join(new, "game", "extra.rpy"))
    # The kept previous install holds the game's own files and no mods.
    assert _read(old, "game/script.rpy") == "script 0.5"
    assert _read(old, "game/gui.rpy") == "gui"
    assert not os.path.exists(os.path.join(old, "game", "extra.rpy"))
    assert not os.path.exists(os.path.join(old, gm.MODS_DIR))

    state = gm.read_state(new)
    assert [mod.enabled for mod in state.mods] == [False, False, False]
    assert state.restore_set == [changed_mod, same_mod]
    assert state.badge is True
    assert not state.deployed and not state.originals
    by_id = {mod.id: mod for mod in state.mods}
    note = by_id[changed_mod].note
    assert note is not None
    assert (note.from_version, note.to_version) == ("0.5", "0.6")
    assert note.changed == ["game/script.rpy"]
    assert by_id[same_mod].note is not None and by_id[same_mod].note.changed == []
    assert by_id[idle_mod].note is None

    # "Turn the same mods on" works in the new folder.
    state = gm.restore_after_update(new, game_id)
    assert _read(new, "game/script.rpy") == "modded"
    assert _read(new, "game/gui.rpy") == "modded gui"


def test_update_removing_old_folder_keeps_mods(tmp_path, library):
    game_id, old = _installed(library)
    mod_id = _add_mod(tmp_path, old, game_id, {"game/script.rpy": "modded"})

    result = _update(
        library, _zip(tmp_path / "u.zip", NEW_FILES), game_id, remove_old=True
    )

    assert result["removed_old"] is True
    assert not os.path.exists(old)
    new = os.path.dirname(str(get_game(game_id)["exe_path"]))
    state = gm.read_state(new)
    assert [mod.id for mod in state.mods] == [mod_id]
    assert os.path.isdir(os.path.join(new, gm.MODS_DIR, "mods", mod_id))


@pytest.mark.parametrize("remove_old", [True, False])
def test_in_place_update_keeps_mods(tmp_path, library, remove_old):
    game_id, root = _installed(library, folder="Game")
    mod_id = _add_mod(tmp_path, root, game_id, {"game/script.rpy": "modded"})

    result = _update(
        library,
        _zip(tmp_path / "u.zip", NEW_FILES),
        game_id,
        pattern="{title}",
        remove_old=remove_old,
    )

    assert result["destination"] == root
    assert result["mods_turned_off"] == 1
    assert _read(root, "game/script.rpy") == "script 0.6"
    state = gm.read_state(root)
    assert [(mod.id, mod.enabled) for mod in state.mods] == [(mod_id, False)]
    assert state.restore_set == [mod_id]
    backups = [name for name in os.listdir(library) if ".wlib-old-" in name]
    if remove_old:
        assert backups == []
    else:
        assert len(backups) == 1
        backup = str(library / backups[0])
        assert _read(backup, "game/script.rpy") == "script 0.5"
        assert not os.path.exists(os.path.join(backup, gm.MODS_DIR))


def test_update_onto_another_drive_copies_mods(tmp_path, library, monkeypatch):
    game_id, old = _installed(library)
    mod_id = _add_mod(tmp_path, old, game_id, {"game/script.rpy": "modded"})
    real_rename = gm._rename

    def cross_drive(src, dst):
        if os.path.basename(src) == gm.MODS_DIR:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        real_rename(src, dst)

    monkeypatch.setattr(gm, "_rename", cross_drive)

    result = _update(
        library, _zip(tmp_path / "u.zip", NEW_FILES), game_id, remove_old=False
    )

    new = os.path.dirname(str(get_game(game_id)["exe_path"]))
    assert result["mods_moved"] == 1
    assert os.path.isdir(os.path.join(new, gm.MODS_DIR, "mods", mod_id))
    assert not os.path.exists(os.path.join(new, gm.MODS_DIR + "-partial"))
    assert not os.path.exists(os.path.join(old, gm.MODS_DIR))


def test_update_of_another_target_leaves_mods(tmp_path, library):
    game_id, root = _installed(library)
    mod_id = _add_mod(tmp_path, root, game_id, {"game/script.rpy": "modded"})
    season = str(library / "Season2" / "1.0")
    _write(season, "S2.sh", "s2")
    target = add_game_launch_target(game_id, "Season 2", os.path.join(season, "S2.sh"))

    result = ai.install_archive(
        _zip(tmp_path / "s2.zip", {"S2.sh": "s2 new"}),
        library_folder=str(library),
        pattern="Season2/{version}",
        title="Game",
        version="1.1",
        game_id=game_id,
        target_id=target["id"],
        remove_old=False,
    )

    assert result["mods_moved"] == 0
    state = gm.read_state(root)
    assert [(mod.id, mod.enabled) for mod in state.mods] == [(mod_id, True)]
    assert state.restore_set == [] and state.badge is False
    assert _read(root, "game/script.rpy") == "modded"


def test_failed_save_carry_over_turns_mods_on_again(tmp_path, library, monkeypatch):
    game_id, old = _installed(library)
    mod_id = _add_mod(tmp_path, old, game_id, {"game/script.rpy": "modded"})

    def broken(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(ai, "copy_infolder_saves", broken)

    with pytest.raises(OSError):
        _update(library, _zip(tmp_path / "u.zip", NEW_FILES), game_id)

    assert str(get_game(game_id)["exe_path"]).startswith(old)
    assert _read(old, "game/script.rpy") == "modded"
    state = gm.read_state(old)
    assert [(mod.id, mod.enabled) for mod in state.mods] == [(mod_id, True)]
    assert state.restore_set == []
    assert gm.read_journal(old) is None
    assert gm.list_pending_changes() == []


def test_cancel_after_mods_were_turned_off_turns_them_on_again(
    tmp_path, library, monkeypatch
):
    import threading

    game_id, old = _installed(library)
    _ = _add_mod(tmp_path, old, game_id, {"game/script.rpy": "modded"})
    cancel = threading.Event()
    real_changed = gm.changed_mod_files

    def then_cancel(*args, **kwargs):
        result = real_changed(*args, **kwargs)
        cancel.set()
        return result

    monkeypatch.setattr(gm, "changed_mod_files", then_cancel)

    with pytest.raises(ai.InstallCancelled):
        _update(library, _zip(tmp_path / "u.zip", NEW_FILES), game_id, cancel=cancel)

    assert _read(old, "game/script.rpy") == "modded"
    assert gm.read_state(old).mods[0].enabled is True


def test_failed_mod_move_keeps_previous_version_with_mods(
    tmp_path, library, monkeypatch
):
    game_id, old = _installed(library)
    mod_id = _add_mod(tmp_path, old, game_id, {"game/script.rpy": "modded"})
    real_rename = gm._rename

    def cross_drive(src, dst):
        if os.path.basename(src) == gm.MODS_DIR:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        real_rename(src, dst)

    def copy_fails(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(gm, "_rename", cross_drive)
    monkeypatch.setattr(gm.shutil, "copytree", copy_fails)

    result = _update(
        library, _zip(tmp_path / "u.zip", NEW_FILES), game_id, remove_old=True
    )

    # The update is kept; the previous version stays with its mods on.
    new = os.path.dirname(str(get_game(game_id)["exe_path"]))
    assert new == str(library / "Game" / "0.6")
    assert result["removed_old"] is False
    assert "Could not move the mods" in str(result["kept_old_folder_reason"])
    assert result["mods_moved"] == 0
    assert _read(old, "game/script.rpy") == "modded"
    assert [(m.id, m.enabled) for m in gm.read_state(old).mods] == [(mod_id, True)]
    assert not os.path.exists(os.path.join(new, gm.MODS_DIR))


def test_damaged_update_archive_leaves_mods_on(tmp_path, library):
    game_id, old = _installed(library)
    _ = _add_mod(tmp_path, old, game_id, {"game/script.rpy": "modded"})
    damaged = tmp_path / "u.zip"
    damaged.write_bytes(b"PK\x03\x04 not a zip")

    with pytest.raises(ai.ArchiveInstallError):
        _update(library, str(damaged), game_id)

    assert _read(old, "game/script.rpy") == "modded"
    assert gm.read_state(old).mods[0].enabled is True


def test_changed_files_counts_a_removed_file(tmp_path, library):
    game_id, old = _installed(library)
    mod_id = _add_mod(tmp_path, old, game_id, {"game/gui.rpy": "modded gui"})
    files = {key: value for key, value in NEW_FILES.items() if key != "game/gui.rpy"}

    _ = _update(library, _zip(tmp_path / "u.zip", files), game_id, remove_old=False)

    new = os.path.dirname(str(get_game(game_id)["exe_path"]))
    note = gm.read_state(new).mod(mod_id).note
    assert note is not None and note.changed == ["game/gui.rpy"]


def test_in_place_update_reports_mods_left_in_the_backup(
    tmp_path, library, monkeypatch
):
    game_id, root = _installed(library, folder="Game")
    mod_id = _add_mod(tmp_path, root, game_id, {"game/script.rpy": "modded"})
    real_rename = gm._rename

    def cross_drive(src, dst):
        if os.path.basename(src) == gm.MODS_DIR:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        real_rename(src, dst)

    def copy_fails(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(gm, "_rename", cross_drive)
    monkeypatch.setattr(gm.shutil, "copytree", copy_fails)

    result = _update(
        library,
        _zip(tmp_path / "u.zip", NEW_FILES),
        game_id,
        pattern="{title}",
        remove_old=False,
    )

    backups = [name for name in os.listdir(library) if ".wlib-old-" in name]
    assert len(backups) == 1
    backup = str(library / backups[0])
    reason = str(result["kept_old_folder_reason"])
    # Both facts reach the user: the mods stayed, and where the backup is.
    assert "Could not move the mods" in reason
    assert backup in reason
    assert result["mods_moved"] == 0
    assert [(m.id, m.enabled) for m in gm.read_state(backup).mods] == [(mod_id, True)]


def test_mods_go_back_on_when_the_new_folder_cannot_be_read(
    tmp_path, library, monkeypatch
):
    game_id, old = _installed(library)
    mod_id = _add_mod(tmp_path, old, game_id, {"game/script.rpy": "modded"})
    library_updated = False
    real_absolute = ai._absolute_game_path

    def on_stage(stage):
        nonlocal library_updated
        library_updated = library_updated or stage == "updating library"

    def locked(path):
        if library_updated:
            raise sqlite3.OperationalError("database is locked")
        return real_absolute(path)

    monkeypatch.setattr(ai, "_absolute_game_path", locked)

    result = _update(
        library,
        _zip(tmp_path / "u.zip", NEW_FILES),
        game_id,
        remove_old=True,
        progress_cb=on_stage,
    )

    assert "Could not move the mods" in str(result["kept_old_folder_reason"])
    assert result["removed_old"] is False
    assert _read(old, "game/script.rpy") == "modded"
    assert [(m.id, m.enabled) for m in gm.read_state(old).mods] == [(mod_id, True)]


def test_keep_previous_version_restores_mods_in_order_and_copies_off_to_new(
    tmp_path, library
):
    game_id, old = _installed(library)
    # Two enabled mods sharing game/script.rpy: lower mod (ModB) wins in order.
    mod_a = _add_mod(
        tmp_path,
        old,
        game_id,
        {"game/script.rpy": "from A", "game/only_a.rpy": "a"},
        name="ModA",
    )
    mod_b = _add_mod(
        tmp_path,
        old,
        game_id,
        {"game/script.rpy": "from B", "game/only_b.rpy": "b"},
        name="ModB",
    )
    idle_mod = _add_mod(
        tmp_path,
        old,
        game_id,
        {"game/idle.rpy": "idle"},
        name="Idle",
        enable=False,
    )
    assert _read(old, "game/script.rpy") == "from B"

    result = _update(
        library, _zip(tmp_path / "u.zip", NEW_FILES), game_id, old_version="keep"
    )

    assert result["success"] is True
    assert result["kept_mods_restore_error"] == ""
    assert result["mods_moved"] == 3
    assert result["mods_turned_off"] == 2
    assert result["kept_version_target"] is not None

    # Kept folder has both mods back on in the exact original order (ModB wins).
    old_state = gm.read_state(old)
    assert [(m.id, m.enabled) for m in old_state.mods] == [
        (mod_a, True),
        (mod_b, True),
        (idle_mod, False),
    ]
    assert _read(old, "game/script.rpy") == "from B"
    assert _read(old, "game/only_a.rpy") == "a"
    assert _read(old, "game/only_b.rpy") == "b"

    # New folder starts with mods off, copied independently, with notes and restore_set.
    new = os.path.dirname(str(get_game(game_id)["exe_path"]))
    assert _read(new, "game/script.rpy") == "script 0.6"
    assert not os.path.exists(os.path.join(new, "game", "only_a.rpy"))
    new_state = gm.read_state(new)
    assert [(m.id, m.enabled) for m in new_state.mods] == [
        (mod_a, False),
        (mod_b, False),
        (idle_mod, False),
    ]
    assert new_state.restore_set == [mod_a, mod_b]
    assert new_state.badge is True


def test_keep_previous_version_reports_mod_restore_failure_without_failing_update(
    tmp_path, library, monkeypatch
):
    game_id, old = _installed(library)
    _ = _add_mod(tmp_path, old, game_id, {"game/script.rpy": "modded"}, name="ModA")

    def fail_undo(*_args, **_kwargs):
        raise gm.ModError("disk read-only")

    monkeypatch.setattr(gm, "undo_update", fail_undo)

    result = _update(
        library, _zip(tmp_path / "u.zip", NEW_FILES), game_id, old_version="keep"
    )

    assert result["success"] is True
    assert result["kept_version_target"] is not None
    assert "disk read-only" in str(result["kept_mods_restore_error"])
    new = os.path.dirname(str(get_game(game_id)["exe_path"]))
    assert new == str(library / "Game" / "0.6")
    assert gm.read_state(new).mods[0].enabled is False


def test_update_preview_lists_mismatched_enabled_mods_without_changing_files(
    tmp_path, library
):
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )

    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    api = Api()

    game_id, old = _installed(library, folder="Game/0.8", version="0.8")
    walkthrough_id = _add_mod(
        tmp_path,
        old,
        game_id,
        {"game/script.rpy": "walkthrough"},
        name="Walkthrough",
        enable=True,
    )
    gm.update_details(old, walkthrough_id, made_for="0.8")
    disabled_id = _add_mod(
        tmp_path,
        old,
        game_id,
        {"game/gui.rpy": "off"},
        name="Disabled mod",
        enable=False,
    )
    gm.update_details(old, disabled_id, made_for="0.8")
    blank_id = _add_mod(
        tmp_path,
        old,
        game_id,
        {"game/extra.rpy": "blank"},
        name="No version mod",
        enable=True,
    )
    gm.update_details(old, blank_id, made_for="")

    state_path = os.path.join(old, gm.MODS_DIR, gm.STATE_FILE)
    state_before = open(state_path, "rb").read()
    script_before = _read(old, "game/script.rpy")
    archive = _zip(tmp_path / "Game-0.9.zip", NEW_FILES)

    inspected = api.inspect_archive(archive, game_id)
    assert inspected["success"] is True
    assert inspected["mismatched_mods"] == [
        {"id": walkthrough_id, "name": "Walkthrough", "made_for": "0.8"}
    ]
    # Read-only: neither mod state nor game files changed.
    assert open(state_path, "rb").read() == state_before
    assert _read(old, "game/script.rpy") == script_before

    # Editing the version field re-queries preview_install_destination.
    edited_match = api.preview_install_destination(
        {
            "mode": "update",
            "title": "Game",
            "version": "v0.8 Final",
            "creator": "",
            "engine": "",
            "game_id": game_id,
            "old_folder": old,
            "library_folder": str(library),
        }
    )
    assert edited_match["mismatched_mods"] == []

    edited_empty = api.preview_install_destination(
        {
            "mode": "update",
            "title": "Game",
            "version": "",
            "creator": "",
            "engine": "",
            "game_id": game_id,
            "old_folder": old,
            "library_folder": str(library),
        }
    )
    assert edited_empty["mismatched_mods"] == []

    edited_new = api.preview_install_destination(
        {
            "mode": "update",
            "title": "Game",
            "version": "0.9",
            "creator": "",
            "engine": "",
            "game_id": game_id,
            "old_folder": old,
            "library_folder": str(library),
        }
    )
    assert edited_new["mismatched_mods"] == [
        {"id": walkthrough_id, "name": "Walkthrough", "made_for": "0.8"}
    ]

    # Adding as another version does not replace the folder, so no mismatch list.
    add_version = api.preview_install_destination(
        {
            "mode": "version",
            "version_name": "v0.9",
            "title": "Game",
            "version": "0.9",
            "creator": "",
            "engine": "",
            "game_id": game_id,
            "library_folder": str(library),
        }
    )
    assert add_version["mismatched_mods"] == []
    assert open(state_path, "rb").read() == state_before


def test_update_preview_returns_empty_list_when_no_mods_are_on(tmp_path, library):
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )

    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    api = Api()

    game_id, old = _installed(library, folder="Game/0.8", version="0.8")
    mod_id = _add_mod(
        tmp_path, old, game_id, {"game/script.rpy": "off"}, name="Off mod", enable=False
    )
    gm.update_details(old, mod_id, made_for="0.8")
    archive = _zip(tmp_path / "Game-0.9.zip", NEW_FILES)

    inspected = api.inspect_archive(archive, game_id)
    assert inspected["success"] is True
    assert inspected["mismatched_mods"] == []

    # Game without any mod state also returns an empty list.
    plain_id, _plain_root = _installed(library, folder="Plain/0.8", version="0.8")
    plain_inspected = api.inspect_archive(archive, plain_id)
    assert plain_inspected["success"] is True
    assert plain_inspected["mismatched_mods"] == []


def test_update_saves_plugin_entries_from_mod_plugins_js_before_turning_mods_off(
    tmp_path, library
):
    from core import rpgm_plugin_shelf, rpgm_plugins

    old = str(library / "RpgmModGame" / "0.5")
    base_list = 'var $plugins =\n[\n{"name":"Base","status":true,"description":"","parameters":{}}\n];\n'
    for rel, text in {
        "Game.exe": "mz",
        "data/System.json": "{}",
        "js/rmmz_managers.js": "Utils.extractFileName(plugin.name);\n",
        "js/plugins.js": base_list,
        "js/plugins/Base.js": "// base\n",
    }.items():
        _write(old, rel, text)
    game_id = add_game("RpgmModGame", os.path.join(old, "Game.exe"), version="0.5")
    assert game_id is not None
    game = get_game(int(game_id))
    assert game is not None
    uid = str(game["sync_uid"])

    # An enabled mod replaces js/plugins.js
    mod_list = (
        "var $plugins =\n[\n"
        '{"name":"Base","status":true,"description":"","parameters":{}},\n'
        '{"name":"ModExtra","status":true,"description":"","parameters":{}}\n];\n'
    )
    mod_id = _add_mod(
        tmp_path,
        old,
        int(game_id),
        {"js/plugins.js": mod_list, "js/plugins/ModExtra.js": "// mod\n"},
        name="PluginMod",
    )

    # User adds FpsLimit via wLib (writes into the mod's js/plugins.js) and edits Limit to 24
    src = tmp_path / "FpsLimit.js"
    src.write_text(
        "/*:\n * @target MZ\n * @plugindesc FPS\n * @param Limit\n * @default 60\n */\n",
        encoding="utf-8",
    )
    preview = rpgm_plugins.inspect_plugin(old, {"path": str(src)})
    _ = rpgm_plugins.add_plugin(
        old,
        {"path": str(src)},
        name="FpsLimit",
        sha256=str(preview["sha256"]),
        revision=str(preview["revision"]),
        sync_uid=uid,
    )
    pjs = os.path.join(old, "js", "plugins.js")
    with open(pjs, encoding="utf-8") as handle:
        edited = handle.read().replace('"Limit":"60"', '"Limit":"24"')
    with open(pjs, "w", encoding="utf-8") as handle:
        handle.write(edited)

    archive = _zip(
        tmp_path / "RpgmModGame-0.6.zip",
        {
            "Game.exe": "mz 0.6",
            "data/System.json": "{}",
            "js/rmmz_managers.js": "Utils.extractFileName(plugin.name);\n",
            "js/plugins.js": base_list,
            "js/plugins/Base.js": "// base 0.6\n",
        },
    )
    result = ai.install_archive(
        archive,
        library_folder=str(library),
        pattern="RpgmModGame/{version}",
        title="RpgmModGame",
        version="0.6",
        game_id=int(game_id),
    )
    assert result["mods_moved"] == 1
    assert result["mods_turned_off"] == 1

    # Saved FpsLimit entry came from the mod's js/plugins.js (Limit == 24)
    recs = rpgm_plugin_shelf.get_game_records(uid)
    assert len(recs) == 1
    assert recs[0].entry["parameters"] == {"Limit": "24"}

    # Mods end in the exact same state as before this change
    new_root = str(library / "RpgmModGame" / "0.6")
    mod_state = gm.read_state(new_root)
    assert mod_state.badge is True
    assert mod_state.restore_set == [mod_id]
    assert len(mod_state.mods) == 1
    assert mod_state.mods[0].enabled is False
    assert mod_state.mods[0].id == mod_id


# --- Files that the user added by hand -------------------------------------


GERMAN = "game/tl/german/script.rpy"


def _listed(library, folder="Game/0.5", version="0.5"):
    game_id, root = _installed(library, folder, version)
    assert af.save_installed_list(root, af.scan_files(root))
    return game_id, root


def _new_root(game_id):
    return os.path.dirname(str(get_game(game_id)["exe_path"]))


@pytest.mark.parametrize("old_version", ["remove", "try", "keep", "leave"])
def test_added_files_become_a_mod_that_is_off(tmp_path, library, old_version):
    game_id, old = _listed(library)
    _write(old, GERMAN, "hallo")

    result = _update(
        library,
        _zip(tmp_path / "u.zip", NEW_FILES),
        game_id,
        old_version=old_version,
    )

    assert result["added_files_kept"] == 1
    assert result["added_files_mod"] == "Added files from 0.5"
    assert result["added_files_error"] == ""
    assert result["mods_turned_off"] == 0
    assert result["removed_old"] is (old_version == "remove")
    new = _new_root(game_id)
    state = gm.read_state(new)
    (mod,) = state.mods
    assert (mod.name, mod.made_for, mod.enabled) == (
        "Added files from 0.5",
        "0.5",
        False,
    )
    assert mod.added_by_hand is True and mod.files == [GERMAN] and mod.size == 5
    assert mod.note == gm.UpdateNote("0.5", "0.6", [])
    assert state.restore_set == [mod.id] and state.badge is True
    assert not os.path.exists(os.path.join(new, *GERMAN.split("/")))
    if old_version != "remove":
        assert _read(old, GERMAN) == "hallo"
        assert not gm.has_mod_state(old)
    _ = gm.restore_after_update(new, game_id)
    assert _read(new, GERMAN) == "hallo"


@pytest.mark.parametrize("remove_old", [True, False])
def test_added_files_of_a_same_folder_update(tmp_path, library, remove_old):
    game_id, root = _listed(library, folder="Game")
    _write(root, GERMAN, "hallo")
    result = _update(
        library,
        _zip(tmp_path / "u.zip", NEW_FILES),
        game_id,
        pattern="{title}",
        remove_old=remove_old,
    )
    assert result["added_files_kept"] == 1
    assert [mod.files for mod in gm.read_state(root).mods] == [[GERMAN]]
    backups = [name for name in os.listdir(library) if ".wlib-old-" in name]
    assert len(backups) == (0 if remove_old else 1)


def test_added_files_are_not_kept_when_the_user_says_so(tmp_path, library):
    game_id, old = _listed(library)
    _write(old, GERMAN)
    result = _update(
        library,
        _zip(tmp_path / "u.zip", NEW_FILES),
        game_id,
        keep_added_files=False,
    )
    assert result["added_files_kept"] == 0 and result["removed_old"] is True
    assert not gm.has_mod_state(_new_root(game_id))


def test_a_game_without_a_list_keeps_nothing_and_gets_a_list(tmp_path, library):
    game_id, old = _installed(library)
    _write(old, GERMAN)
    result = _update(library, _zip(tmp_path / "u.zip", NEW_FILES), game_id)
    assert result["added_files_kept"] == 0 and result["removed_old"] is True
    new = _new_root(game_id)
    assert sorted(af.read_list(new) or {}) == sorted(NEW_FILES)


def test_added_files_beside_mods_that_are_on(tmp_path, library):
    game_id, old = _listed(library)
    _write(old, "game/mine.rpy", "by hand")
    mod_id = _add_mod(
        tmp_path, old, game_id, {"game/mine.rpy": "modded", "game/extra.rpy": "e"}
    )
    result = _update(
        library, _zip(tmp_path / "u.zip", NEW_FILES), game_id, old_version="keep"
    )
    assert (result["added_files_kept"], result["mods_turned_off"]) == (1, 1)
    # The kept version runs its mods again, which cover the user's file.
    assert _read(old, "game/mine.rpy") == "modded"
    new = _new_root(game_id)
    state = gm.read_state(new)
    first, carried = state.mods
    assert first.id == mod_id and state.restore_set == [mod_id, carried.id]
    assert carried.files == ["game/mine.rpy"]
    assert _read(new, f".wlib-mods/mods/{carried.id}/game/mine.rpy") == "by hand"
    assert [w["name"] for w in gm.restore_warnings(state, "0.6")] == [
        "Mod",
        "Added files from 0.5",
    ]


def test_an_ordinary_launch_target_keeps_no_added_files(tmp_path, library):
    game_id, _root = _listed(library)
    other = str(library / "Other" / "0.5")
    for rel, text in GAME_FILES.items():
        _write(other, rel, text)
    assert af.save_installed_list(other, af.scan_files(other))
    _write(other, GERMAN)
    target = add_game_launch_target(game_id, "Other", os.path.join(other, "Game.sh"))
    result = ai.install_archive(
        _zip(tmp_path / "u.zip", NEW_FILES),
        library_folder=str(library),
        pattern="Other/{version}",
        title="Game",
        version="0.6",
        game_id=game_id,
        target_id=int(target["id"]),
    )
    assert result["added_files_kept"] == 0
    assert not gm.has_mod_state(str(result["destination"]))


def test_files_that_the_new_version_also_has(tmp_path, library):
    game_id, old = _listed(library)
    _write(old, GERMAN, "mine")
    _write(old, "game/same.rpy", "same")
    files = {**NEW_FILES, GERMAN: "official", "game/same.rpy": "same"}
    result = _update(library, _zip(tmp_path / "u.zip", files), game_id)
    new = _new_root(game_id)
    assert result["added_files_kept"] == 1
    assert _read(new, GERMAN) == "official"
    (mod,) = gm.read_state(new).mods
    assert mod.files == [GERMAN]
    assert mod.note is not None and mod.note.changed == [GERMAN]
    _ = gm.set_enabled(new, game_id, mod.id, True)
    assert _read(new, GERMAN) == "mine"
    _ = gm.set_enabled(new, game_id, mod.id, False)
    assert _read(new, GERMAN) == "official"


def test_no_mod_when_the_new_version_has_every_file(tmp_path, library):
    game_id, old = _listed(library)
    _write(old, GERMAN, "same")
    result = _update(
        library, _zip(tmp_path / "u.zip", {**NEW_FILES, GERMAN: "same"}), game_id
    )
    assert result["added_files_kept"] == 0 and result["added_files_mod"] == ""
    assert result["added_files_error"] == "" and result["removed_old"] is True
    assert not os.path.exists(os.path.join(_new_root(game_id), gm.MODS_DIR))


@pytest.mark.parametrize("folder", ["Game/0.5", "Game"])
def test_a_failed_copy_keeps_the_old_folder(tmp_path, library, monkeypatch, folder):
    game_id, old = _listed(library, folder=folder)
    _write(old, "game/a.rpy")
    _write(old, "game/b.rpy")
    real_copy = gm.shutil.copy2

    def full(src, dst, **kwargs):
        if str(src).endswith("b.rpy") and gm.MODS_DIR in str(dst):
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_copy(src, dst, **kwargs)

    monkeypatch.setattr(gm.shutil, "copy2", full)
    result = _update(
        library,
        _zip(tmp_path / "u.zip", NEW_FILES),
        game_id,
        pattern="Game/{version}" if "/" in folder else "{title}",
    )
    assert result["success"] is True and get_game(game_id)["version"] == "0.6"
    assert result["added_files_kept"] == 0 and result["removed_old"] is False
    assert "No space left on device" in str(result["added_files_error"])
    kept = str(result["kept_old_folder_reason"])
    assert "No space left on device" in kept
    if folder == "Game":
        (name,) = [n for n in os.listdir(library) if ".wlib-old-" in n]
        old = str(library / name)
    assert old in kept and _read(old, "game/b.rpy") == "x"
    assert not os.path.exists(os.path.join(_new_root(game_id), gm.MODS_DIR))


def test_no_free_space_keeps_the_old_folder(tmp_path, library, monkeypatch):
    game_id, old = _listed(library)
    _write(old, GERMAN)
    archive = _zip(tmp_path / "u.zip", NEW_FILES)
    real_usage = gm.shutil.disk_usage
    real_carry = gm.add_carried_mod

    def carry(*args, **kwargs):
        monkeypatch.setattr(
            gm.shutil, "disk_usage", lambda path: real_usage(path)._replace(free=0)
        )
        return real_carry(*args, **kwargs)

    monkeypatch.setattr(gm, "add_carried_mod", carry)
    result = _update(library, archive, game_id)
    assert "not enough free space" in str(result["added_files_error"])
    assert os.path.isdir(old) and not gm.has_mod_state(_new_root(game_id))


def test_a_failed_state_write_leaves_no_partial_mod(tmp_path, library, monkeypatch):
    game_id, old = _listed(library)
    mod_id = _add_mod(tmp_path, old, game_id, {"game/z.rpy": "z"}, enable=False)

    def refuse(*_args):
        raise OSError(5, "Input/output error")

    with monkeypatch.context() as patched:
        patched.setattr(gm, "write_state", refuse)
        with pytest.raises(gm.ModError, match="Input/output error"):
            gm.add_carried_mod(
                old,
                str(tmp_path / "src-Mod"),
                ["game/z.rpy"],
                from_version="",
                to_version="",
                added_at="",
            )
    assert [mod.id for mod in gm.read_state(old).mods] == [mod_id]
    assert os.listdir(os.path.join(old, gm.MODS_DIR, "mods")) == [mod_id]
    assert not os.path.exists(os.path.join(old, gm.MODS_DIR, "staging"))


def test_a_failed_scan_keeps_the_old_folder(tmp_path, library, monkeypatch):
    game_id, old = _listed(library)
    _write(old, GERMAN)

    def broken(*_args, **_kwargs):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(af, "find_added_files", broken)
    result = _update(library, _zip(tmp_path / "u.zip", NEW_FILES), game_id)
    assert result["success"] is True and result["removed_old"] is False
    assert "Input/output error" in str(result["added_files_error"])
    assert _read(old, GERMAN) == "x"


def test_cancel_while_looking_for_added_files(tmp_path, library):
    import threading

    game_id, old = _listed(library)
    _write(old, GERMAN)
    cancel = threading.Event()

    def on_stage(stage):
        if stage == "looking for added files":
            cancel.set()

    with pytest.raises(ai.InstallCancelled):
        _update(
            library,
            _zip(tmp_path / "u.zip", NEW_FILES),
            game_id,
            progress_cb=on_stage,
            cancel=cancel,
        )
    assert get_game(game_id)["version"] == "0.5"
    assert _read(old, GERMAN) == "x" and not gm.has_mod_state(old)
    assert os.listdir(library / "Game") == ["0.5"]


def test_a_second_update_carries_the_mod_and_makes_another(tmp_path, library):
    game_id, old = _listed(library)
    _write(old, GERMAN, "hallo")
    archive = _zip(tmp_path / "u.zip", NEW_FILES)
    _ = _update(library, archive, game_id)
    _write(_new_root(game_id), "game/more.rpy", "more")
    result = ai.install_archive(
        archive,
        library_folder=str(library),
        pattern="Game/{version}",
        title="Game",
        version="1.0",
        game_id=game_id,
    )
    assert result["added_files_kept"] == 1
    state = gm.read_state(_new_root(game_id))
    assert [(mod.name, mod.files, mod.enabled) for mod in state.mods] == [
        ("Added files from 0.5", [GERMAN], False),
        ("Added files from 0.6", ["game/more.rpy"], False),
    ]
    assert state.restore_set == [mod.id for mod in state.mods]


@pytest.mark.parametrize("version", ["", "0.5"])
def test_carried_mod_of_a_single_program(tmp_path, library, version):
    """The installer check of "Add mod" is not for files that were in the game."""
    game_id, old = _listed(library, version=version)
    _write(old, "Trainer.exe")
    _ = _update(library, _zip(tmp_path / "u.zip", NEW_FILES), game_id)
    (mod,) = gm.read_state(_new_root(game_id)).mods
    assert mod.files == ["Trainer.exe"] and mod.made_for == version
    assert mod.name == f"Added files from {version or 'the previous version'}"


def test_added_by_hand_is_an_optional_key(tmp_path, library):
    game_id, old = _listed(library)
    _ = _add_mod(tmp_path, old, game_id, {"game/z.rpy": "z"}, enable=False)
    _write(old, GERMAN)
    _ = _update(library, _zip(tmp_path / "u.zip", NEW_FILES), game_id)
    new = _new_root(game_id)
    raw = json.loads(_read(new, ".wlib-mods/state.json"))
    assert raw["format"] == 1
    assert [mod.get("added_by_hand") for mod in raw["mods"]] == [None, True]
    payload = gm.mods_payload(gm.read_state(new))
    assert [mod["added_by_hand"] for mod in payload] == [False, True]

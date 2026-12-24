# SPDX-License-Identifier: GPL-3.0-or-later
"""The list of installed files and the files that were added by hand."""

import json
import os
import sys

import pytest

import core.added_files as af
import core.game_mods as gm
import core.game_mods_staging as gms
from core.database import init_db, update_setting

GAME = {
    "Game.exe": "exe",
    "game/script.rpy": "script",
    "game/gui.rpy": "gui",
    "game/images/a.png": "a",
    "game/images/b.png": "b",
}


def _write(root, rel, text="x"):
    path = os.path.join(str(root), *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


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


def _install(root, files=None):
    for rel, text in (files or GAME).items():
        _write(root, rel, text)
    assert af.save_installed_list(str(root), af.scan_files(str(root)))
    return root


def _find(library, root, exe_rel="", **kwargs):
    exe_dir = os.path.join(str(root), *exe_rel.split("/")) if exe_rel else str(root)
    return af.find_added_files(exe_dir, str(root), [str(library)], **kwargs)


def _keep(found):
    assert found is not None
    return [item.path for item in found.keep]


def _changed(found):
    assert found is not None
    return [item.path for item in found.changed]


def _not_kept(found):
    assert found is not None
    return [item.path for item in found.not_kept]


def _shift(path, seconds):
    info = os.stat(path)
    stamp = info.st_mtime_ns + int(seconds * 1_000_000_000)
    os.utime(path, ns=(stamp, stamp))


# --- The list file ---------------------------------------------------------


def test_list_round_trip_leaves_out_itself_and_mods(library):
    root = library / "Game"
    _write(root, ".wlib-mods/state.json", "{}")
    _install(root)
    listed = af.read_list(str(root))
    assert listed == af.scan_files(str(root)).files
    assert sorted(listed) == sorted(GAME)
    raw = json.loads((root / af.LIST_FILE).read_text(encoding="utf-8"))
    assert raw["format"] == 1
    info = os.stat(root / "Game.exe")
    assert raw["files"]["Game.exe"] == [info.st_size, info.st_mtime_ns]
    assert [n for n in os.listdir(root) if n.endswith(".tmp")] == []


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not json",
        "[]",
        "{}",
        '{"format": 1}',
        '{"format": 2, "files": {}}',
        '{"format": 1, "files": []}',
        '{"format": 1, "files": {"a": 1}}',
        '{"format": 1, "files": {"a": [1]}}',
        '{"format": 1, "files": {"a": [1, "2"]}}',
        '{"format": 1, "files": {"a": [true, 2]}}',
    ],
)
def test_damaged_or_newer_list_counts_as_no_list(library, text):
    root = _install(library / "Game")
    path = _write(root, af.LIST_FILE, text)
    _write(root, "game/new.rpy")
    assert _find(library, root) is None
    with af.tool_writes(str(root)):
        _write(root, "game/tool.rpy")
    with open(path, encoding="utf-8") as handle:
        assert handle.read() == text


def test_failed_write_is_not_raised_and_leaves_no_file(library, monkeypatch, caplog):
    root = library / "Game"
    _write(root, "secret-name.txt")
    scan = af.scan_files(str(root))

    def refuse(src, dst):
        raise OSError(28, "No space left on device", src)

    monkeypatch.setattr(gm.os, "replace", refuse)
    assert af.save_installed_list(str(root), scan) is False
    monkeypatch.undo()
    assert os.listdir(root) == ["secret-name.txt"]
    assert "No space left" in caplog.text
    assert str(root) not in caplog.text


@pytest.mark.skipif(sys.platform == "win32", reason="Windows names are Unicode")
def test_names_that_are_not_valid_utf8(library):
    root = library / "Game"
    root.mkdir()
    listed_name, added_name = b"\x83\x51.dat", b"\x83\x52.dat"
    with open(os.path.join(os.fsencode(root), listed_name), "wb") as handle:
        handle.write(b"x")
    _install(root)
    assert _keep(_find(library, root)) == []
    with open(os.path.join(os.fsencode(root), added_name), "wb") as handle:
        handle.write(b"x")
    assert _keep(_find(library, root)) == [os.fsdecode(added_name)]


def test_old_lists_from_the_archive_are_removed(library):
    root = library / "Game"
    _write(root, af.LIST_FILE, "old")
    _write(root, "sub/" + af.LIST_FILE, "old")
    _write(root, "sub/file.txt")
    scan = af.scan_files(str(root), enter_installs=True)
    assert af.save_installed_list(str(root), scan)
    assert "sub/file.txt" in (af.read_list(str(root)) or {})
    assert not (root / "sub" / af.LIST_FILE).exists()


# --- Added and changed -----------------------------------------------------


def test_added_and_changed_files(library):
    root = _install(library / "Game")
    assert _find(library, root) == af.AddedFiles()
    _write(root, "game/tl/german/script.rpy", "hallo")
    _write(root, "game/gui.rpy", "other size")
    os.remove(root / "game" / "script.rpy")
    found = _find(library, root)
    assert found.keep == [af.FoundFile("game/tl/german/script.rpy", 5)]
    assert found.changed == [af.FoundFile("game/gui.rpy", 10)]
    assert found.not_kept == []


@pytest.mark.skipif(sys.platform == "win32", reason="Windows ignores letter case")
def test_names_that_differ_only_in_case(library):
    root = _install(library / "Game")
    os.rename(root / "game" / "gui.rpy", root / "game" / "GUI.rpy")
    os.rename(root / "game", root / "Game")
    assert _find(library, root) == af.AddedFiles()


def test_dates_have_a_tolerance_of_two_seconds(library):
    root = _install(library / "Game")
    _shift(root / "game" / "gui.rpy", 1.9)
    assert _changed(_find(library, root)) == []
    _shift(root / "game" / "gui.rpy", 1)
    assert _changed(_find(library, root)) == ["game/gui.rpy"]


def test_folder_copied_without_its_dates(library):
    root = _install(library / "Game")
    for rel in GAME:
        _shift(os.path.join(root, *rel.split("/")), 5000)
    _write(root, "game/gui.rpy", "edited")
    assert _changed(_find(library, root)) == ["game/gui.rpy"]


@pytest.mark.skipif(sys.platform == "win32", reason="Links need rights on Windows")
def test_links_are_not_followed_and_not_kept(library, tmp_path):
    outside = tmp_path / "outside"
    _write(outside, "big.dat")
    root = library / "Game"
    _write(root, "lib/real.so", "so")
    os.symlink("real.so", root / "lib" / "listed.so")
    _install(root)
    assert _find(library, root) == af.AddedFiles()
    os.symlink(outside, root / "folder")
    os.symlink(outside / "big.dat", root / "game" / "file.dat")
    found = _find(library, root)
    assert _keep(found) == []
    assert _not_kept(found) == ["folder", "game/file.dat"]


def test_subfolder_with_its_own_list_is_not_searched(library):
    root = _install(library / "Season 1")
    _install(root / "Season 2")
    _write(root, "Season 2/added.txt")
    _write(root, "added.txt")
    assert _keep(_find(library, root)) == ["added.txt"]
    assert _keep(_find(library, root / "Season 2")) == ["added.txt"]


# One skipped file for each rule, and a similar file that is shown.
@pytest.mark.parametrize(
    ("rule", "skipped", "shown"),
    [
        ("save", "game/saves/1-1-LT1.save", "game/savegames.txt"),
        ("save", "slot1.sav", "game/slot1.sav"),
        ("save", "www/save/file1.rpgsave", "www/saved/file1.dat"),
        ("wlib", "js/plugins.js.wlib-backup", "js/plugins.js.backup"),
        ("wlib", "BepInEx.wlib-backup/core/a.dll", "BepInEx.old/core/a.dll"),
        ("wlib", "game/.wlib-ab12.tmp", "game/wlib-notes.txt"),
        ("junk", "game/Thumbs.db", "game/thumbs.png"),
        ("junk", "game/images/._a.png", "game/images/._mine.png"),
        ("log", "BepInEx/LogOutput.log", "BepInEx/config.cfg"),
        ("log", "crash.dmp", "crash.dump.txt"),
        ("log", "log.txt", "game/log.txt"),
        ("log", "traceback.txt", "mod/traceback.txt"),
        ("cache", "game/cache/bytecode.rpyb", "game/cached/x.rpyb"),
        ("cache", "lib/__pycache__/x.pyc", "lib/x.pyc"),
        ("cache", "BepInEx/interop/Assembly.dll", "BepInEx/plugins/Mod.dll"),
        ("cache", "BepInEx/cache/x.dat", "cache/x.dat"),
        ("settings", "Game_Data/settings.txt", "Game_Data/settings.dat"),
        ("settings", "Game_Data/settings.txt", "other_data/settings.txt"),
        ("settings", "Game_Data/settings.txt", "Game_Data/Mods/settings.txt"),
        ("compiled", "game/script.rpyc", "game/alone.rpyc"),
        ("compiled", "game/defs.rpymc", "game/alone.rpymc"),
    ],
)
def test_each_skip_rule_and_a_similar_file(library, rule, skipped, shown):
    assert rule in dict(af.SKIP_RULES)
    own = {"game/defs.rpym": "d", "Game_Data/globalgamemanagers": "u"}
    root = _install(library / "Game", {**GAME, **own})
    _write(root, skipped)
    _write(root, shown)
    assert _keep(_find(library, root)) == [shown]


def test_every_skip_rule_is_tested():
    marks = getattr(test_each_skip_rule_and_a_similar_file, "pytestmark")
    assert {case[0] for case in marks[0].args[1]} == set(dict(af.SKIP_RULES))


def test_skip_rules_apply_to_changed_files(library):
    root = _install(library / "Game", {**GAME, "log.txt": "1", "game/gui.rpyc": "c"})
    _write(root, "log.txt", "changed")
    _write(root, "game/gui.rpyc", "changed")
    assert _find(library, root) == af.AddedFiles()


def test_added_script_and_its_compiled_file(library):
    root = _install(library / "Game")
    _write(root, "game/extra.rpy")
    _write(root, "game/extra.rpyc")
    assert _keep(_find(library, root)) == ["game/extra.rpy"]


def test_saves_folder_override(library):
    root = _install(library / "Game")
    _write(root, "userdata/slot1.dat")
    assert _keep(_find(library, root)) == ["userdata/slot1.dat"]
    override = str(root / "userdata")
    assert _keep(_find(library, root, saves_override=override)) == []
    # The game folder itself says nothing about which files are saves.
    found = _find(library, root, saves_override=str(root))
    assert _keep(found) == ["userdata/slot1.dat"]


def _add_mod(tmp_path, root, files):
    source = tmp_path / "mod-source"
    for rel, text in files.items():
        _write(source, rel, text)
    staged = gms.stage_folder(str(root), str(source))
    return gm.add_staged_mod(
        str(root),
        1,
        staged,
        mod_root="",
        target="",
        name="Mod",
        made_for="",
        source="",
        added_at="",
        enable=True,
    )


def test_mods_that_are_on_do_not_count(library, tmp_path):
    root = _install(library / "Game", {**GAME, "game/gui.rpyc": "compiled"})
    _write(root, "game/mine.rpy", "by hand")
    _ = _add_mod(
        tmp_path,
        root,
        {"game/mod.rpy": "mod", "game/gui.rpy": "modded", "game/mine.rpy": "modded"},
    )
    _write(root, "game/mod.rpyc", "compiled by the game")
    # The mod covers the user's own file, which is still theirs.
    assert _find(library, root) == af.AddedFiles(
        keep=[af.FoundFile("game/mine.rpy", len("by hand"))]
    )


def test_the_check_can_stop_the_scan(library):
    root = _install(library / "Game")

    class Stop(Exception):
        pass

    def stop():
        raise Stop

    with pytest.raises(Stop):
        _find(library, root, check=stop)


# --- Finding the list ------------------------------------------------------


def test_executable_below_the_install_folder(library):
    root = _install(library / "Title", {"readme.txt": "r", "Game/Game.exe": "exe"})
    _write(root, "walkthrough.pdf")
    _write(root, "Game/mod.dll")
    _write(root, "Game/log.txt")
    _write(root, "Game/save/file1.dat")
    found = _find(library, root, "Game")
    assert _keep(found) == ["mod.dll"]
    assert _not_kept(found) == ["walkthrough.pdf"]


def test_only_the_replaced_folder_is_compared(library):
    """With a changed folder pattern the executable's folder is replaced."""
    root = _install(library / "Title", {"readme.txt": "r", "Game/Game.exe": "exe"})
    _write(root, "walkthrough.pdf")
    _write(root, "Game/mod.dll")
    found = _find(library, root / "Game")
    assert _keep(found) == ["mod.dll"] and _not_kept(found) == []


def test_list_below_the_replaced_folder(library):
    root = library / "Title"
    _install(root / "0.8")
    _write(root, "notes.txt")
    _write(root, "0.8/mod.dll")
    found = _find(library, root, "0.8")
    assert _keep(found) == ["mod.dll"]
    assert _not_kept(found) == ["notes.txt"]


def test_the_list_of_an_outer_install_is_not_used(library):
    root = _install(library / "Season 1")
    _write(root, "Season 2/Game.exe")
    assert _find(library, root / "Season 2") is None


def test_a_list_in_or_above_the_library_folder_is_not_used(library, tmp_path):
    _write(library / "Game", "Game.exe")
    _write(library, af.LIST_FILE, '{"format": 1, "files": {"Game/Game.exe": [1, 1]}}')
    _write(tmp_path, af.LIST_FILE, '{"format": 1, "files": {}}')
    assert _find(library, library / "Game") is None


# --- Files that tools write ------------------------------------------------


def test_tool_files_are_not_the_users(library):
    root = _install(library / "Game")
    _write(root, "game/walkthrough.rpy", "mine")
    _write(root, "game/later.txt", "mine")
    with af.tool_writes(str(root)):
        _write(root, "game/extracted/a.rpy", "new")
        _write(root, "game/gui.rpy", "changed by the tool")
        _write(root, "game/later.txt", "changed by the tool")
        os.remove(root / "game" / "script.rpy")
    found = _find(library, root)
    assert _keep(found) == ["game/later.txt", "game/walkthrough.rpy"]
    assert _changed(found) == []
    assert "game/script.rpy" not in (af.read_list(str(root)) or {})
    _write(root, "BepInEx/plugins/Mod.dll")
    assert "BepInEx/plugins/Mod.dll" in _keep(_find(library, root))


def test_a_tool_that_fails_still_updates_the_list(library):
    root = _install(library / "Game")
    with pytest.raises(ValueError), af.tool_writes(str(root)):
        _write(root, "game/half.rpy")
        raise ValueError("cancelled")
    assert _find(library, root) == af.AddedFiles()


def test_a_tool_on_a_game_without_a_list_scans_nothing(library, monkeypatch):
    root = library / "Game"
    _write(root, "Game.exe")
    monkeypatch.setattr(af, "scan_files", lambda *_a, **_k: pytest.fail("scanned"))
    with af.tool_writes(str(root)):
        _write(root, "tool.txt")
    assert not (root / af.LIST_FILE).exists()


def test_a_tool_in_a_folder_below_the_list(library):
    root = _install(library / "Title", {"readme.txt": "r", "Game/Game.exe": "exe"})
    with af.tool_writes(str(root / "Game")):
        _write(root, "Game/tool.txt")
    assert "Game/tool.txt" in (af.read_list(str(root)) or {})


def test_a_tool_with_one_known_file_does_not_scan(library, monkeypatch):
    root = _install(library / "Game", {**GAME, "js/plugins.js": "a"})
    path = str(root / "js" / "plugins.js")
    _write(root, "added.txt")
    with monkeypatch.context() as patched:
        patched.setattr(af, "scan_files", lambda *_a, **_k: pytest.fail("scanned"))
        with af.tool_writes(str(root), only=[path]):
            _write(root, "js/plugins.js", "switched")
    found = _find(library, root)
    assert _changed(found) == [] and _keep(found) == ["added.txt"]


def test_a_tool_that_changes_a_mod_file_leaves_the_games_own_entry(library, tmp_path):
    root = _install(library / "Game")
    mod = _add_mod(tmp_path, root, {"game/gui.rpy": "modded"})
    with af.tool_writes(str(root)):
        _write(root, "game/gui.rpy", "modded and switched")
    _ = gm.set_enabled(str(root), 1, mod.id, False)
    assert _find(library, root) == af.AddedFiles()


def test_a_broken_list_update_does_not_fail_the_tool(library, monkeypatch):
    root = _install(library / "Game")

    def refuse(*_args):
        raise OSError(30, "Read-only file system")

    monkeypatch.setattr(af, "write_list", refuse)
    with af.tool_writes(str(root)):
        _write(root, "tool.txt")
    assert (root / "tool.txt").exists()


# --- Other code and the list -----------------------------------------------


def test_a_folder_scan_finds_the_same_games_with_a_list(library):
    from core.game_scan import find_launcher, scan_games_folder

    _write(library, "Game/Game.exe", "MZ")
    before = scan_games_folder(str(library))
    _install(library / "Game")
    _write(library, "Empty/" + af.LIST_FILE, '{"format": 1, "files": {}}')
    assert scan_games_folder(str(library)) == before and len(before) == 1
    assert find_launcher(str(library / "Empty")) == ""


def test_backup_sync_and_diagnostics_do_not_have_the_list(library):
    from core import diagnostics, library_backup
    from core.database import add_game

    root = _install(library / "Game", {"Game.exe": "exe", "secret-name.txt": "x"})
    assert add_game("Game", str(root / "Game.exe"), version="0.8") is not None
    texts = [
        json.dumps(library_backup.build_library_backup()),
        json.dumps(library_backup.build_sync_backup("2026-12-24T00:00:00Z", "pc")),
        json.dumps(diagnostics.collect_basic("2.1.0", "2.1.0"), default=str),
    ]
    assert "Game.exe" in texts[0]
    for text in texts:
        assert "secret-name" not in text and af.LIST_FILE not in text

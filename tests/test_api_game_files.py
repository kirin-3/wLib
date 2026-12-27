# SPDX-License-Identifier: GPL-3.0-or-later
"""Uninstall and move bridge methods."""

import json
import os
import time

import pytest

from core.api import Api
from core.database import (
    add_game,
    add_game_launch_target,
    get_game,
    init_db,
    update_game,
    update_setting,
)
import core.game_files as gf
from core.game_saves import list_backups, read_backup_reason


def _wait_gone(path, timeout=5.0):
    deadline = time.monotonic() + timeout
    while os.path.lexists(path) and time.monotonic() < deadline:
        time.sleep(0.01)
    return not os.path.lexists(path)


@pytest.fixture
def env(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    init_db()
    library = tmp_path / "Library"
    library.mkdir()
    update_setting("library_folders", json.dumps([str(library)]))
    update_setting("library_folder", str(library))
    backups = tmp_path / "save-backups"
    monkeypatch.setattr(Api, "_save_backups_root", staticmethod(lambda: str(backups)))
    api = Api()
    monkeypatch.setattr(api, "get_running_games", lambda: [])
    return api, library, backups


def _install(folder, title="Game", **fields):
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / "Game.exe"
    exe.write_bytes(b"MZ")
    game_id = add_game(title=title, exe_path=str(exe))
    assert game_id is not None
    if fields:
        _ = update_game(game_id, fields)
    return game_id


def _saves_inside(api, monkeypatch, folder):
    monkeypatch.setattr(api, "_effective_saves_folder", lambda gid: str(folder))


def test_uninstall_keeps_game_as_wishlist(env):
    api, library, _backups = env
    game_id = _install(library / "Game", progress="Chapter 2")
    plan = api.plan_game_uninstall([game_id])
    assert plan["success"] is True
    assert plan["games"][0]["root"] == str(library / "Game")
    result = api.uninstall_games([game_id], {"backup_saves": False})
    assert result["success"] is True, result
    row = get_game(game_id)
    assert row is not None
    assert row["exe_path"] == "" and row["progress"] == "Chapter 2"
    assert not (library / "Game").exists()


def test_uninstall_remove_too_with_backup(env, monkeypatch):
    api, library, backups = env
    game_id = _install(library / "Game")
    saves = library / "Game" / "www" / "save"
    saves.mkdir(parents=True)
    (saves / "file1.rpgsave").write_text("data")
    _saves_inside(api, monkeypatch, saves)
    plan = api.plan_game_uninstall([game_id])["games"][0]
    assert plan["saves_inside_root"] is True
    result = api.uninstall_games(
        [game_id], {"backup_saves": True, "remove_from_library": True}
    )
    assert result["success"] is True, result
    assert get_game(game_id) is None
    assert not (library / "Game").exists()
    # The backup outlives the entry, moved aside under removed/.
    kept = list((backups / "removed").iterdir())
    assert len(kept) == 1
    (name,) = list_backups(str(kept[0]))
    assert read_backup_reason(str(kept[0]), name)["kind"] == "uninstall"


def test_uninstall_empty_saves_folder_continues(env, monkeypatch):
    api, library, _backups = env
    game_id = _install(library / "Game")
    saves = library / "Game" / "save"
    saves.mkdir()
    _saves_inside(api, monkeypatch, saves)
    assert api.uninstall_games([game_id], {"backup_saves": True})["success"] is True


def test_failed_backup_keeps_files(env, monkeypatch):
    import core.game_saves

    api, library, _backups = env
    game_id = _install(library / "Game")
    saves = library / "Game" / "save"
    saves.mkdir()
    (saves / "a.sav").write_text("x")
    _saves_inside(api, monkeypatch, saves)

    def full_disk(*_args, **_kwargs):
        raise core.game_saves.GameSavesError("Backup failed: No space left on device")

    monkeypatch.setattr(core.game_saves, "backup_saves", full_disk)
    result = api.uninstall_games([game_id], {"backup_saves": True})
    assert result["success"] is False
    assert "No space left" in str(result["error"])
    assert (library / "Game" / "Game.exe").is_file()
    row = get_game(game_id)
    assert row is not None and row["exe_path"]
    assert game_id not in api._uninstalling


def test_custom_prefix_inside_and_outside_root(env, tmp_path):
    api, library, _backups = env
    inside_id = _install(library / "A", title="A")
    (library / "A" / "prefix").mkdir()
    _ = update_game(inside_id, {"custom_prefix": str(library / "A" / "prefix")})
    outside_prefix = tmp_path / "prefixes" / "b"
    outside_prefix.mkdir(parents=True)
    outside_id = _install(library / "B", title="B", custom_prefix=str(outside_prefix))
    result = api.uninstall_games([inside_id, outside_id], {})
    assert result["success"] is True, result
    assert not (library / "A").exists()
    assert outside_prefix.is_dir()


def test_partial_bulk_failure(env):
    api, library, _backups = env
    good = _install(library / "Good", title="Good")
    wish = add_game(title="Wish", exe_path="")
    unsafe = _install(library / "Pack" / "X", title="X")
    _install(library / "Pack" / "Y", title="Y")
    result = api.uninstall_games(
        [good, wish, unsafe], {"root_overrides": {str(unsafe): str(library / "Pack")}}
    )
    assert result["success"] is False
    assert (result["uninstalled"], result["failed"]) == (1, 2)
    assert result["error"] == gf.NOT_INSTALLED
    assert not (library / "Good").exists()
    assert (library / "Pack" / "X" / "Game.exe").is_file()


def test_running_or_busy_game_refused(env, monkeypatch):
    api, library, _backups = env
    game_id = _install(library / "Game")
    monkeypatch.setattr(api, "get_running_games", lambda: [game_id])
    result = api.uninstall_games([game_id], {})
    assert result["error"] == "Close the game before uninstalling it."
    monkeypatch.setattr(api, "get_running_games", lambda: [])
    api._tool_status[game_id] = {"running": True}
    result = api.uninstall_games([game_id], {})
    assert "mod tool" in str(result["error"])
    assert (library / "Game" / "Game.exe").is_file()


def test_uninstalling_and_moving_games_are_busy(env):
    api, library, _backups = env
    game_id = _install(library / "Game")
    api._uninstalling.add(game_id)
    with api._status_lock:
        assert api._game_busy_reason(game_id) == gf.UNINSTALLING_BUSY
    assert api.delete_game(game_id)["error"] == gf.UNINSTALLING_BUSY
    api._uninstalling.clear()
    assert api.delete_game(game_id)["success"] is True


def test_move_bridge_moves_and_reports(env, tmp_path):
    api, library, _backups = env
    game_id = _install(library / "Game")
    dest = tmp_path / "new"
    dest.mkdir()
    plan = api.plan_game_move([game_id], str(dest))
    assert plan["success"] is True
    assert plan["games"][0]["move_reason"] == ""
    started = api.start_game_move([game_id], str(dest))
    assert started == {"success": True, "queued": [game_id]}
    deadline = time.monotonic() + 5
    summary = None
    while time.monotonic() < deadline:
        status = api.get_move_status()
        if "summary" in status:
            summary = status["summary"]
            break
        time.sleep(0.01)
    assert summary is not None and summary["moved"] == 1
    row = get_game(game_id)
    assert row is not None
    assert row["exe_path"] == str(dest / "Game" / "Game.exe")


def test_move_queue_blocks_launch_and_delete(env, tmp_path, monkeypatch):
    import threading

    api, library, _backups = env
    game_id = _install(library / "Game")
    gate = threading.Event()
    started = threading.Event()

    def held(job, cancel, on_bytes, set_total):
        started.set()
        assert gate.wait(5)
        return gf.MoveOutcome("cancelled")

    monkeypatch.setattr(api._game_moves, "_runner", held)
    _ = api.start_game_move([game_id], str(tmp_path))
    assert started.wait(5)
    result = api.delete_game(game_id)
    assert result["error"] == gf.MOVING_BUSY
    assert api.uninstall_games([game_id], {})["error"] == gf.MOVING_BUSY
    _ = api.cancel_game_move(True)
    gate.set()
    deadline = time.monotonic() + 5
    while api.get_move_status()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)
    assert api.delete_game(game_id)["success"] is True


def test_start_move_needs_existing_destination(env, tmp_path):
    api, library, _backups = env
    game_id = _install(library / "Game")
    result = api.start_game_move([game_id], str(tmp_path / "missing"))
    assert result["success"] is False


def test_moving_or_uninstalling_game_refuses_mod_tools_and_save_restore(
    env, tmp_path, monkeypatch
):
    import threading

    from core.game_saves import GameSavesError
    from core.game_tools import GameToolError

    api, library, _backups = env
    game_id = _install(library / "Game")

    api._uninstalling.add(game_id)
    with pytest.raises(GameToolError, match="being uninstalled"):
        with api._tool_run(game_id, "extract"):
            pass
    with pytest.raises(GameSavesError, match="being uninstalled"):
        with api._save_operation(game_id, writes=True):
            pass
    # The uninstall's own backup reads the saves; it is not a restore.
    with api._save_operation(game_id):
        pass
    api._uninstalling.clear()

    gate = threading.Event()
    started = threading.Event()

    def held(job, cancel, on_bytes, set_total):
        started.set()
        assert gate.wait(5)
        return gf.MoveOutcome("cancelled")

    monkeypatch.setattr(api._game_moves, "_runner", held)
    _ = api.start_game_move([game_id], str(tmp_path))
    assert started.wait(5)
    try:
        with pytest.raises(GameToolError, match="being moved"):
            with api._tool_run(game_id, "extract"):
                pass
        with pytest.raises(GameSavesError, match="being moved"):
            with api._save_operation(game_id, writes=True):
                pass
    finally:
        _ = api.cancel_game_move(True)
        gate.set()
    deadline = time.monotonic() + 5
    while api.get_move_status()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)
    with api._tool_run(game_id, "extract"):
        pass


def test_uninstall_retains_owned_journal_and_notes_and_handles_partial_batches(
    env, monkeypatch
):
    from core import database

    api, library, _backups = env
    keep_id = _install(library / "KeepGame", title="KeepGame")
    remove_id = _install(library / "RemoveGame", title="RemoveGame")
    fail_id = _install(library / "FailGame", title="FailGame")

    database.update_game(
        keep_id,
        {
            "ownership": "unknown",
            "play_status": "Completed",
            "progress": "Finished route A",
            "note_links": [{"label": "Guide", "url": "https://example.com/guide"}],
        },
    )
    database.create_collection("Favorites", keep_id)
    database.add_game_launch_target(
        keep_id, "Bonus", str(library / "KeepGame" / "game.exe")
    )
    session_id = database.start_play_session(keep_id, "1.0")
    database.record_play_tick(keep_id, session_id, 1800, is_final=True)

    import core.game_saves

    database.update_game(fail_id, {"ownership": "wishlist"})
    # Give FailGame a save folder so save backup runs and fails on it.
    fail_saves = library / "FailGame" / "save"
    fail_saves.mkdir(parents=True)
    (fail_saves / "a.sav").write_text("save", encoding="utf-8")
    database.update_game(fail_id, {"save_path_override": str(fail_saves)})

    # Partial batch: KeepGame succeeds, FailGame fails save backup.
    def fake_backup(*_args, **_kwargs):
        raise core.game_saves.GameSavesError("disk full")

    monkeypatch.setattr(core.game_saves, "backup_saves", fake_backup)
    batch = api.uninstall_games(
        [keep_id, fail_id], {"backup_saves": True, "remove_from_library": False}
    )
    assert batch["uninstalled"] == 1 and batch["failed"] == 1

    kept = database.get_game(keep_id)
    assert kept is not None
    assert kept["exe_path"] == ""
    assert kept["ownership"] == "owned"
    assert kept["play_status"] == "Completed"
    assert kept["progress"] == "Finished route A"
    assert kept["playtime_seconds"] == 1800
    assert database.list_game_launch_targets(keep_id) == []
    sessions = database.get_play_sessions(keep_id)
    assert len(sessions) == 1 and sessions[0]["duration_seconds"] == 1800
    all_by_id = {int(str(g["id"])): g for g in database.get_all_games()}
    assert all_by_id[keep_id]["collections"] == ["Favorites"]
    assert all_by_id[keep_id]["note_links"] == [
        {"label": "Guide", "url": "https://example.com/guide"}
    ]

    # Failed game keeps both its executable and its original ownership.
    failed_row = database.get_game(fail_id)
    assert failed_row is not None
    assert str(failed_row["exe_path"]).strip() != ""
    assert failed_row["ownership"] == "wishlist"

    # Remove-from-library removes both files and entry.
    removed = api.uninstall_games(
        [remove_id], {"backup_saves": False, "remove_from_library": True}
    )
    assert removed["success"] is True and removed["uninstalled"] == 1
    assert database.get_game(remove_id) is None
    assert not (library / "RemoveGame").exists()


def test_prune_kept_versions_safety_in_use_and_crash_recovery(
    env, tmp_path, monkeypatch
):
    import os
    import time
    import zipfile

    import core.archive_install as ai
    import core.game_files as gf
    from core import database

    _api, library, _backups = env
    database.update_setting("library_folder_pattern", "{title}/{version}")
    database.update_setting("previous_versions_keep", "1")

    def make_build(folder_name, text):
        root = library / "PruneGame" / folder_name
        root.mkdir(parents=True, exist_ok=True)
        exe = root / "Game.exe"
        exe.write_text(text, encoding="utf-8")
        return root, exe

    v06_root, v06_exe = make_build("0.6", "0.6")
    v07_root, v07_exe = make_build("0.7", "0.7")
    v08_root, v08_exe = make_build("0.8", "0.8")
    jp_root, jp_exe = make_build("jp", "jp")

    gid = database.add_game("PruneGame", str(v08_exe), version="0.8")
    assert gid is not None
    t06 = database.add_game_launch_target(
        gid,
        "v0.6",
        str(v06_exe),
        version="0.6",
        install_root=str(v06_root),
        version_kind="kept",
    )
    t07 = database.add_game_launch_target(
        gid,
        "v0.7",
        str(v07_exe),
        version="0.7",
        install_root=str(v07_root),
        version_kind="kept",
    )
    t_jp = database.add_game_launch_target(
        gid,
        "Japanese",
        str(jp_exe),
        version="0.8-jp",
        install_root=str(jp_root),
        version_kind="installed",
    )

    # 1) Folder in use (v0.6) is kept with a note; v0.7 is pruned through the trash flow;
    #    installed version (Japanese) is never pruned.
    #    Simulate a crash during background trash delete by blocking _start_trash_delete!
    started_trash: list[str] = []
    real_start_trash = ai._start_trash_delete

    def fake_start_trash(trash_path):
        started_trash.append(trash_path)

    def fake_folder_users(root):
        if gf.real_path(root) == gf.real_path(str(v06_root)):
            return [gf.FolderUser(pid=4242, name="Game.exe", game=True)]
        return []

    archive = tmp_path / "PruneGame-0.9.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("Game.exe", b"0.9")

    with monkeypatch.context() as mp:
        mp.setattr(gf, "folder_users", fake_folder_users)
        mp.setattr(ai, "_start_trash_delete", fake_start_trash)
        res = ai.install_archive(
            str(archive),
            library_folder=str(library),
            pattern="{title}/{version}",
            title="PruneGame",
            version="0.9",
            game_id=gid,
            old_version="keep",
        )

    assert res["success"] is True
    # v0.8 was kept, v0.7 was pruned, v0.6 was in use (kept with note), Japanese untouched.
    targets_after = {t["label"]: t for t in database.list_game_launch_targets(gid)}
    assert "v0.8" in targets_after and targets_after["v0.8"]["version_kind"] == "kept"
    assert "v0.6" in targets_after and targets_after["v0.6"]["id"] == t06["id"]
    assert "Japanese" in targets_after and targets_after["Japanese"]["id"] == t_jp["id"]
    assert "v0.7" not in targets_after
    assert v06_root.is_dir()
    assert jp_root.is_dir()
    assert not v07_root.exists()
    assert any("v0.6" in note and "Game.exe" in note for note in res["prune_notes"])
    assert [p["id"] for p in res["pruned_versions"]] == [t07["id"]]

    # Simulated crash: trash folder from v0.7 is still sitting in library root.
    assert len(started_trash) == 1
    leftover_trash = started_trash[0]
    assert os.path.isdir(leftover_trash)

    # 2) Next start sweeps the crashed removal cleanly.
    monkeypatch.setattr(ai, "_start_trash_delete", real_start_trash)
    swept = gf.sweep_leftovers([str(library)])
    assert swept >= 1
    deadline = time.monotonic() + 5.0
    while os.path.exists(leftover_trash) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not os.path.exists(leftover_trash)


def test_version_uninstall(env):
    from core.database import add_game_launch_target, list_game_launch_targets

    api, library, backups = env
    old = library / "old"
    saves = old / "saves"
    saves.mkdir(parents=True)
    (saves / "slot").write_bytes(b"save")
    exe = old / "old.exe"
    exe.touch()
    gid = _install(library / "new", save_path_override=str(saves))
    tid = add_game_launch_target(gid, "old", str(exe), version_kind="kept")["id"]
    assert api.plan_game_uninstall([gid], {}, tid)["games"][0]["saves_inside_root"]
    assert not api.uninstall_games([gid], {"target_id": True})["success"]
    assert api.uninstall_games([gid], {"target_id": tid, "backup_saves": True})[
        "success"
    ]
    assert backups.exists() and not old.exists()
    assert get_game(gid)["exe_path"] == str(library / "new" / "Game.exe")
    assert not list_game_launch_targets(gid)


def test_version_bulk(env):
    api, library, _ = env
    ids = []
    for i in range(2):
        gid = _install(library / f"game{i}", title=f"game{i}")
        ids.append(gid)
        exe = library / f"old{i}" / "game.exe"
        exe.parent.mkdir()
        if i == 0:
            exe.touch()
        add_game_launch_target(gid, "old", str(exe), version_kind="installed")
    assert all(row["versions"] for row in api.plan_game_uninstall(ids)["games"])
    assert api.uninstall_games(ids)["failed"] == 1
    for name in ("game", "old"):
        assert not (library / f"{name}0").exists()
        assert (library / f"{name}1").exists()


def test_two_folders_of_one_game_go_aside_in_one_clock_tick(env, monkeypatch):
    """Windows' clock can return one time_ns() for both folders."""
    api, library, _ = env
    gid = _install(library / "game")
    exe = library / "old" / "game.exe"
    exe.parent.mkdir()
    exe.touch()
    add_game_launch_target(gid, "old", str(exe), version_kind="installed")
    monkeypatch.setattr(time, "time_ns", lambda: 1_700_000_000_000_000_000)
    result = api.uninstall_games([gid])
    assert result["success"] is True, result
    assert not (library / "game").exists() and not (library / "old").exists()


def test_version_events_for_make_default_prune_and_uninstalls(env):
    from core import database

    api, library, _backups = env
    database.update_setting("previous_versions_keep", "1")

    def make_build(folder_name, text):
        root = library / "VerGame" / folder_name
        root.mkdir(parents=True, exist_ok=True)
        exe = root / "Game.exe"
        exe.write_text(text, encoding="utf-8")
        return root, exe

    v06_root, v06_exe = make_build("0.6", "0.6")
    v07_root, v07_exe = make_build("0.7", "0.7")
    v08_root, v08_exe = make_build("0.8", "0.8")
    v09_root, v09_exe = make_build("0.9", "0.9")

    gid = database.add_game("VerGame", str(v09_exe), version="0.9")
    assert gid is not None
    database.add_version_event(gid, "0.9", "installed", at="2026-01-01T00:00:00+00:00")
    t06 = database.add_game_launch_target(
        gid,
        "v0.6",
        str(v06_exe),
        version="0.6",
        install_root=str(v06_root),
        version_kind="kept",
    )
    t07 = database.add_game_launch_target(
        gid,
        "v0.7",
        str(v07_exe),
        version="0.7",
        install_root=str(v07_root),
        version_kind="kept",
    )
    t08 = database.add_game_launch_target(
        gid,
        "v0.8",
        str(v08_exe),
        version="0.8",
        install_root=str(v08_root),
        version_kind="installed",
    )

    # 1) Prune oldest kept version beyond limit=1 (v0.6 pruned, v0.7 kept).
    pruned, notes = gf.prune_kept_versions(gid, 1)
    assert [p["id"] for p in pruned] == [t06["id"]]
    assert notes == []
    events = [(e["version"], e["kind"]) for e in database.get_version_events(gid)]
    assert ("0.6", "removed") in events

    # 2) Make default on v0.7 records "made_default" for 0.7.
    swapped = api.make_version_default(gid, t07["id"])
    assert swapped["success"] is True
    events = [(e["version"], e["kind"]) for e in database.get_version_events(gid)]
    assert events[0] == ("0.7", "made_default")

    # 3) Uninstall one version (v0.8) records "removed" for 0.8.
    one_uninst = api.uninstall_games(
        [gid], {"target_id": t08["id"], "backup_saves": False}
    )
    assert one_uninst["success"] is True
    events = [(e["version"], e["kind"]) for e in database.get_version_events(gid)]
    assert events[0] == ("0.8", "removed")

    # 4) Full uninstall keeping the game in the library records "removed" for the
    #    default (0.7) and remaining version target (0.9), and keeps all events.
    full_uninst = api.uninstall_games([gid], {"backup_saves": False})
    assert full_uninst["success"] is True
    events = [(e["version"], e["kind"]) for e in database.get_version_events(gid)]
    assert ("0.7", "removed") in events
    assert ("0.9", "removed") in events
    assert ("0.9", "installed") in events
    assert ("0.7", "made_default") in events

    # 5) Removing the game from the library cascades and deletes all its events.
    database.delete_game(gid)
    assert database.get_version_events(gid) == []


def test_failed_event_write_does_not_fail_make_default_prune_or_uninstall(
    env, monkeypatch, caplog
):
    import sqlite3
    from core import database

    api, library, _backups = env

    def make_build(folder_name, text):
        root = library / "SafeGame" / folder_name
        root.mkdir(parents=True, exist_ok=True)
        exe = root / "Game.exe"
        exe.write_text(text, encoding="utf-8")
        return root, exe

    v06_root, v06_exe = make_build("0.6", "0.6")
    v07_root, v07_exe = make_build("0.7", "0.7")
    v08_root, v08_exe = make_build("0.8", "0.8")
    v09_root, v09_exe = make_build("0.9", "0.9")

    gid = database.add_game("SafeGame", str(v09_exe), version="0.9")
    assert gid is not None
    t06 = database.add_game_launch_target(
        gid,
        "v0.6",
        str(v06_exe),
        version="0.6",
        install_root=str(v06_root),
        version_kind="kept",
    )
    t07 = database.add_game_launch_target(
        gid,
        "v0.7",
        str(v07_exe),
        version="0.7",
        install_root=str(v07_root),
        version_kind="kept",
    )
    t08 = database.add_game_launch_target(
        gid,
        "v0.8",
        str(v08_exe),
        version="0.8",
        install_root=str(v08_root),
        version_kind="installed",
    )

    def boom(*_args, **_kwargs):
        raise sqlite3.OperationalError("events write failed")

    monkeypatch.setattr(database, "add_version_event", boom)

    # Prune succeeds despite failed event write.
    pruned, notes = gf.prune_kept_versions(gid, 1)
    assert [p["id"] for p in pruned] == [t06["id"]]
    assert notes == []

    # Make default succeeds despite failed event write.
    assert api.make_version_default(gid, t07["id"])["success"] is True
    assert database.get_game(gid)["version"] == "0.7"

    # Uninstall single version succeeds despite failed event write.
    assert (
        api.uninstall_games([gid], {"target_id": t08["id"], "backup_saves": False})[
            "success"
        ]
        is True
    )
    assert not v08_root.exists()

    # Full uninstall succeeds despite failed event write.
    assert api.uninstall_games([gid], {"backup_saves": False})["success"] is True
    assert database.get_game(gid)["exe_path"] == ""
    assert database.get_version_events(gid) == []
    assert "Failed to record version event" in caplog.text


# ── Copies of a folder import ──


def _wait_summary(api):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        status = api.get_move_status()
        if "summary" in status:
            return status["summary"]
        time.sleep(0.01)
    raise AssertionError("queue did not finish")


def _copy_item(game_id, folder, name="Game.exe"):
    return {
        "game_id": game_id,
        "folder": str(folder),
        "exe_path": str(folder / name),
    }


def test_import_copy_through_the_bridge(env, tmp_path):
    api, library, _backups = env
    folder = tmp_path / "old" / "Game"
    game_id = _install(folder)
    plan = api.plan_import_copy([str(folder)], str(library))
    assert plan["success"] is True and plan["free_bytes"] > 0
    assert plan["folders"] == [{"folder": str(folder), "problem": "", "size_bytes": 2}]

    started = api.start_game_copy([_copy_item(game_id, folder)], str(library))
    assert started == {"success": True, "queued": [game_id]}
    assert _wait_summary(api)["copied"] == 1
    row = get_game(game_id)
    assert row is not None
    assert row["exe_path"] == str(library / "Game" / "Game.exe")
    assert (folder / "Game.exe").is_file()

    # A later scan of the source knows the copy.
    _ = (tmp_path / "old" / "New").mkdir()
    (tmp_path / "old" / "New" / "New.exe").touch()
    games = api.scan_games_folder(str(tmp_path / "old"))["games"]
    assert [
        (game["title"], game["in_library"], game["copy_in_library"]) for game in games
    ] == [("Game", False, True), ("New", False, False)]
    assert games[0]["folder"] == str(folder)


def test_import_copy_with_a_pattern_from_scan_to_second_scan(env, tmp_path):
    api, library, _backups = env
    source, pattern = tmp_path / "old", "{creator}/{title}/{version}"
    for parts in (("Caribdis", "Eternum", "0.8"), ("Dev", "Quest", "0.8")):
        folder = source.joinpath(*parts)
        folder.mkdir(parents=True)
        (folder / "Game.exe").write_bytes(b"MZ")
    scan = api.scan_games_folder(str(source), pattern)
    assert scan["root"] == str(source) and scan["limit_reached"] is False
    items = []
    for game in scan["games"]:
        added = api.add_game(
            title=game["title"],
            exe_path=game["exe_path"],
            version=game["version"],
            developer=game["developer"],
            fetch_metadata=False,
        )
        items.append({**game, "game_id": added["id"]})
    folders = [game["folder"] for game in scan["games"]]
    plan = api.plan_import_copy(folders, str(library), scan["root"])
    assert [row["problem"] for row in plan["folders"]] == ["", ""]

    started = api.start_game_copy(items, str(library), scan["root"])
    assert len(started["queued"]) == 2
    assert _wait_summary(api)["copied"] == 2
    copies = [
        library / "Caribdis" / "Eternum" / "0.8" / "Game.exe",
        library / "Dev" / "Quest" / "0.8" / "Game.exe",
    ]
    rows = [get_game(item["game_id"]) for item in items]
    assert [row["exe_path"] for row in rows] == [str(path) for path in copies]
    assert [row["developer"] for row in rows] == ["Caribdis", "Dev"]

    # The same version folder of a third developer is another game.
    third = source / "Third" / "Tale" / "0.8"
    third.mkdir(parents=True)
    (third / "Game.exe").write_bytes(b"MZ")
    again = api.scan_games_folder(str(source), pattern)["games"]
    assert {game["title"]: game["copy_in_library"] for game in again} == {
        "Eternum": True,
        "Quest": True,
        "Tale": False,
    }


def test_import_copy_refuses_a_wrong_scanned_folder(env, tmp_path):
    api, library, _backups = env
    folder = tmp_path / "old" / "Dev" / "Game"
    game_id = _install(folder)
    items = [_copy_item(game_id, folder)]
    for root in (None, 5, ["/a"]):
        plan = api.plan_import_copy([str(folder)], str(library), root)
        assert plan["success"] is False
        assert api.start_game_copy(items, str(library), root)["success"] is False
    # Not above the game folder.
    root = str(tmp_path / "elsewhere")
    (row,) = api.plan_import_copy([str(folder)], str(library), root)["folders"]
    assert row["problem"] == gf.COPY_FILES_MISSING
    assert api.start_game_copy(items, str(library), root)["success"] is False
    assert list(library.iterdir()) == []


@pytest.mark.parametrize("folders", [None, "x", [1], [""], ["/a"] * 101])
def test_import_copy_plan_refuses_wrong_folders(env, folders):
    api, library, _backups = env
    assert api.plan_import_copy(folders, str(library))["success"] is False


@pytest.mark.parametrize(
    "items",
    [
        None,
        [],
        "x",
        [1],
        [{}],
        [{"game_id": "x", "folder": "/a", "exe_path": "/a/b"}],
        [{"game_id": 1}],
        [{"game_id": 1, "folder": "/a"}],
        [{"game_id": 1, "folder": "/a", "exe_path": 1}],
    ],
)
def test_import_copy_refuses_wrong_items(env, items):
    api, library, _backups = env
    assert api.start_game_copy(items, str(library))["success"] is False
    assert api.get_move_status()["running"] is False


def test_import_copy_needs_an_available_library_folder(env, tmp_path, monkeypatch):
    import core.archive_install

    api, library, _backups = env
    folder = tmp_path / "old" / "Game"
    game_id = _install(folder)
    items = [_copy_item(game_id, folder)]
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    for dest in (str(elsewhere), "", None, 5):
        assert api.plan_import_copy([str(folder)], dest)["success"] is False
        assert api.start_game_copy(items, dest)["success"] is False
    monkeypatch.setattr(core.archive_install, "_writable_in_sandbox", lambda _p: False)
    assert api.start_game_copy(items, str(library))["error"] == (
        "The library folder is not available."
    )
    assert list(library.iterdir()) == []


def test_import_copy_leaves_out_a_game_with_other_files(env, tmp_path):
    api, library, _backups = env
    installed = _install(tmp_path / "installed" / "Game")
    folder = tmp_path / "old" / "Game"
    folder.mkdir(parents=True)
    (folder / "Game.exe").write_bytes(b"MZ")
    started = api.start_game_copy([_copy_item(installed, folder)], str(library))
    assert started == {"success": True, "queued": []}
    # A path that no file can have is no error for the page.
    broken = {"game_id": installed, "folder": "/a\0b", "exe_path": "/a\0b/c"}
    assert api.start_game_copy([broken], str(library)) == started
    assert list(library.iterdir()) == []


def test_import_copy_leaves_out_an_installed_game_of_the_same_folder(env, tmp_path):
    # The library starts Game.sh, the scan found Game.exe beside it, and the
    # link of the row joined it to that game.
    api, library, _backups = env
    folder = tmp_path / "old" / "Game"
    installed = _install(folder)
    (folder / "Game.sh").write_text("#!/bin/sh")
    assert update_game(installed, {"exe_path": str(folder / "Game.sh")})
    started = api.start_game_copy([_copy_item(installed, folder)], str(library))
    assert started == {"success": True, "queued": []}
    row = get_game(installed)
    assert row is not None and row["exe_path"] == str(folder / "Game.sh")
    assert list(library.iterdir()) == []


@pytest.mark.parametrize("state", ["waiting", "moving"])
def test_a_copying_game_is_busy(env, tmp_path, monkeypatch, state):
    import threading

    from core.game_saves import GameSavesError
    from core.game_tools import GameToolError

    api, library, _backups = env
    first = _install(tmp_path / "old" / "First", title="First")
    second = _install(tmp_path / "old" / "Second", title="Second")
    gate, started = threading.Event(), threading.Event()

    def held(_job, _cancel, _on_bytes, _set_total):
        started.set()
        assert gate.wait(5)
        return gf.MoveOutcome("cancelled")

    monkeypatch.setattr(api._game_moves, "_runner", held)
    items = [
        _copy_item(first, tmp_path / "old" / "First"),
        _copy_item(second, tmp_path / "old" / "Second"),
    ]
    assert api.start_game_copy(items, str(library))["queued"] == [first, second]
    # A second request does not queue a game twice.
    assert api.start_game_copy(items, str(library))["queued"] == []
    assert started.wait(5)
    game_id = first if state == "moving" else second
    assert api._game_moves.state(game_id) == state
    try:
        assert api.delete_game(game_id)["error"] == gf.COPYING_BUSY
        assert api.uninstall_games([game_id], {})["error"] == gf.COPYING_BUSY
        assert api.launch_game(game_id)["error"] == gf.COPYING_BUSY
        assert api.start_game_move([game_id], str(library))["queued"] == []
        plan = api.plan_game_move([game_id], str(library))["games"][0]
        assert plan["blocked_reason"] == gf.COPYING_BUSY
        with api._status_lock:
            # Archive installs and web-media jobs ask this.
            assert api._game_busy_reason(game_id) == gf.COPYING_BUSY
        with pytest.raises(GameToolError, match="being copied"):
            with api._tool_run(game_id, "extract"):
                pass
        with pytest.raises(GameSavesError, match="being copied"):
            with api._save_operation(game_id, writes=True):
                pass
    finally:
        _ = api.cancel_game_move(True)
        gate.set()
    assert _wait_summary(api)["cancelled"] == 2


def test_uninstall_keeps_the_saves_of_every_version(env):
    api, library, backups = env
    update_setting("save_backup_keep", "1")
    game_id = _install(library / "Game" / "1.1", version="1.1")
    old = library / "Game" / "1.0"
    for folder, text in ((library / "Game" / "1.1", "current"), (old, "older one")):
        (folder / "www" / "save").mkdir(parents=True)
        (folder / "Game.exe").write_bytes(b"MZ")
        (folder / "www" / "save" / "file1.rpgsave").write_text(text)
    _ = add_game_launch_target(
        game_id, "1.0", str(old / "Game.exe"), version="1.0", version_kind="kept"
    )

    (backups / str(game_id) / "2020-01-01_10-00-00").mkdir(parents=True)

    result = api.uninstall_games([game_id], {"backup_saves": True})
    assert result["success"] is True, result
    assert not (library / "Game" / "1.1").exists() and not old.exists()
    backup_dir = backups / str(game_id)

    def saved():
        names = list_backups(str(backup_dir))
        return [(backup_dir / n / "file1.rpgsave").read_text() for n in names]

    # The limit spares the backups of this uninstall, not the one before it.
    assert saved() == ["current", "older one"]

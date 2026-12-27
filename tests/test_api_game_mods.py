# SPDX-License-Identifier: GPL-3.0-or-later
"""Mods bridge methods, busy rules, startup recovery and the scan skip."""

import json
import os
import time
import zipfile

import pytest

import core.game_mods as gm
from core.api import Api
from core.database import add_game, init_db, update_game, update_setting


def _write(root, rel, text="x"):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


@pytest.fixture
def env(tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    init_db()
    library = tmp_path / "Library"
    library.mkdir()
    update_setting("library_folders", json.dumps([str(library)]))
    update_setting("library_folder", str(library))
    api = Api()
    running: list[int] = []
    monkeypatch.setattr(api, "get_running_games", lambda: list(running))
    return api, library, running


def _install(library, name="Game", version="0.5"):
    root = str(library / name)
    _write(root, "Game.sh", "sh")
    _write(root, "renpy/x.py", "r")
    _write(root, "game/script.rpy", "game script")
    game_id = add_game(title=name, exe_path=os.path.join(root, "Game.sh"))
    _ = update_game(game_id, {"version": version})
    return game_id, root


def _wait(api, game_id, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = api.get_game_mod_status(game_id)
        if status["finished"] and not status["running"]:
            return status["result"]
        time.sleep(0.01)
    raise AssertionError("mod job did not finish")


def _add(api, game_id, tmp_path, files, *, enable=False, name="Mod", target_id=None):
    source = tmp_path / f"src-{name}"
    for rel, text in files.items():
        _write(str(source), rel, text)
    assert api.inspect_mod_source(
        game_id, {"kind": "folder", "path": str(source)}, target_id
    )["success"]
    inspected = _wait(api, game_id)
    assert inspected["success"], inspected
    preview = inspected["preview"]
    started = api.add_game_mod(
        game_id,
        inspected["staged_id"],
        {
            "root": preview["root"],
            "target": preview["target"],
            "name": name,
            "made_for": inspected["made_for"],
            "enable": enable,
        },
        target_id,
    )
    assert started["success"], started
    result = _wait(api, game_id)
    assert result["success"], result
    return result["mod_id"]


# ── 3.1 bridge ──


def test_add_turn_on_off_and_remove(env, tmp_path):
    api, library, _running = env
    game_id, root = _install(library)
    mod_id = _add(api, game_id, tmp_path, {"game/script.rpy": "mod script"})
    mods = api.get_game_mods(game_id)
    assert mods["success"] and mods["mods"][0]["made_for"] == "0.5"
    assert mods["mods"][0]["enabled"] is False
    assert api.set_game_mod_enabled(game_id, mod_id, True)["success"]
    assert _wait(api, game_id)["success"]
    with open(os.path.join(root, "game", "script.rpy"), encoding="utf-8") as handle:
        assert handle.read() == "mod script"
    renamed = api.update_game_mod(
        game_id, mod_id, {"name": "Uncensor", "made_for": "0.4"}
    )
    assert renamed == {"success": True, "name": "Uncensor", "made_for": "0.4"}
    assert api.remove_game_mod(game_id, mod_id)["success"]
    assert _wait(api, game_id)["success"]
    with open(os.path.join(root, "game", "script.rpy"), encoding="utf-8") as handle:
        assert handle.read() == "game script"
    assert api.get_game_mods(game_id)["mods"] == []


def test_caller_folder_path_is_ignored(env, tmp_path):
    api, library, _running = env
    game_id, root = _install(library)
    other = str(tmp_path / "Other")
    os.makedirs(other)
    source = tmp_path / "src"
    _write(str(source), "game/mod.rpy", "m")
    result = api.inspect_mod_source(
        game_id,
        {"kind": "folder", "path": str(source), "root": other, "game_folder": other},
    )
    assert result["success"]
    inspected = _wait(api, game_id)
    assert os.path.isdir(
        os.path.join(root, gm.MODS_DIR, "staging", inspected["staged_id"])
    )
    assert os.listdir(other) == []
    started = api.add_game_mod(
        game_id,
        inspected["staged_id"],
        {
            "root": "",
            "target": "",
            "name": "M",
            "made_for": "",
            "enable": True,
            "folder": other,
        },
    )
    assert started["success"]
    assert _wait(api, game_id)["success"]
    assert os.path.isfile(os.path.join(root, "game", "mod.rpy"))
    assert os.listdir(other) == []


def test_wishlisted_game_has_no_mods(env):
    api, _library, _running = env
    game_id = add_game(title="Wish", exe_path="")
    assert api.get_game_mods(game_id)["error"] == "Mods are only for installed games."


def test_bad_input_is_refused(env):
    api, library, _running = env
    game_id, _root = _install(library)
    assert api.get_game_mods(True)["success"] is False
    assert api.set_game_mod_enabled(game_id, 5, True)["success"] is False
    assert api.set_game_mod_enabled(game_id, "x", "yes")["success"] is False
    assert api.set_game_mod_order(game_id, "x")["success"] is False
    assert (
        api.inspect_mod_source(game_id, {"kind": "disk", "path": "/"})["success"]
        is False
    )
    assert api.add_game_mod(game_id, "nope", {})["success"] is False


def test_archive_preview_and_cancel(env, tmp_path):
    api, library, _running = env
    game_id, root = _install(library)
    archive = tmp_path / "mod.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("MyMod v2/game/mod.rpy", "m")
    assert api.inspect_mod_source(game_id, {"kind": "file", "path": str(archive)})[
        "success"
    ]
    inspected = _wait(api, game_id)
    assert inspected["clear"] is True
    assert inspected["name"] == "mod"
    assert (inspected["preview"]["root"], inspected["preview"]["new"]) == (
        "MyMod v2",
        1,
    )
    other = api.get_mod_preview(
        game_id, inspected["staged_id"], {"root": "MyMod v2/game", "target": ""}
    )
    assert other["preview"]["new"] == 1
    assert api.discard_mod_source(game_id, inspected["staged_id"]) == {"success": True}
    assert not os.path.exists(os.path.join(root, gm.MODS_DIR))


def test_restore_after_update_asks_when_files_changed(env, tmp_path):
    api, library, _running = env
    game_id, root = _install(library, version="0.6")
    mod_id = _add(api, game_id, tmp_path, {"game/script.rpy": "mod"}, name="Big mod")
    state = gm.read_state(root)
    state.restore_set = [mod_id]
    state.mods[0].note = gm.UpdateNote("0.5", "0.6", ["game/script.rpy"])
    gm.write_state(root, state)
    first = api.restore_mods_after_update(game_id)
    assert first["error_code"] == "mods_changed_files"
    assert first["mods"] == ["Big mod"]
    assert first["warnings"] == [
        {
            "id": mod_id,
            "name": "Big mod",
            "changed_files": True,
            "made_for": "",
        }
    ]
    assert api.restore_mods_after_update(game_id, True)["success"]
    result = _wait(api, game_id)
    assert result["success"] and result["mods"][0]["enabled"] is True
    assert gm.read_state(root).restore_set == []


def test_restore_after_update_names_version_mismatches_and_combined_reasons(
    env, tmp_path
):
    api, library, _running = env
    game_id, root = _install(library, version="0.9")
    changed_only = _add(
        api, game_id, tmp_path, {"game/script.rpy": "a"}, name="Changed only"
    )
    version_only = _add(api, game_id, tmp_path, {"game/b.rpy": "b"}, name="Walkthrough")
    both = _add(api, game_id, tmp_path, {"game/c.rpy": "c"}, name="Both reasons")
    clean = _add(api, game_id, tmp_path, {"game/d.rpy": "d"}, name="Clean mod")

    state = gm.read_state(root)
    by_id = {mod.id: mod for mod in state.mods}
    by_id[changed_only].made_for = "0.9"
    by_id[changed_only].note = gm.UpdateNote("0.8", "0.9", ["game/script.rpy"])
    by_id[version_only].made_for = "0.8"
    by_id[version_only].note = gm.UpdateNote("0.8", "0.9", [])
    by_id[both].made_for = "0.8"
    by_id[both].note = gm.UpdateNote("0.8", "0.9", ["game/c.rpy"])
    by_id[clean].made_for = "v0.9 Final"
    by_id[clean].note = gm.UpdateNote("0.8", "0.9", [])
    state.restore_set = [changed_only, version_only, both, clean]
    gm.write_state(root, state)

    listed = api.get_game_mods(game_id)
    expected = [
        {
            "id": changed_only,
            "name": "Changed only",
            "changed_files": True,
            "made_for": "",
        },
        {
            "id": version_only,
            "name": "Walkthrough",
            "changed_files": False,
            "made_for": "0.8",
        },
        {
            "id": both,
            "name": "Both reasons",
            "changed_files": True,
            "made_for": "0.8",
        },
    ]
    assert listed["restore_warnings"] == expected

    first = api.restore_mods_after_update(game_id)
    assert first["success"] is False
    assert first["error_code"] == "mods_changed_files"
    assert first["mods"] == ["Changed only", "Walkthrough", "Both reasons"]
    assert first["warnings"] == expected

    # Only a mod with no changed files and a matching version turns on without asking.
    state.restore_set = [clean]
    gm.write_state(root, state)
    assert api.restore_mods_after_update(game_id)["success"] is True
    restored = _wait(api, game_id)
    assert restored["success"] is True
    assert gm.read_state(root).mod(clean).enabled is True


# ── 3.2 busy rules ──


def test_a_version_that_got_its_words_keeps_its_mods(env, tmp_path):
    # A check gave the installed "0.6" its full text (core.database).
    from core.archive_install import preview_update_mismatched_mods
    from core.lewdcorner_updates import store_f95_version

    api, library, _running = env
    game_id, root = _install(library, version="0.6")
    url = "https://f95zone.to/threads/game.1/"
    _ = update_game(game_id, {"f95_url": url, "f95_latest_version": "0.6"})
    mod_id = _add(api, game_id, tmp_path, {"game/a.rpy": "a"}, enable=True)
    old_id = _add(api, game_id, tmp_path, {"game/b.rpy": "b"}, name="Old")
    assert api.update_game_mod(game_id, old_id, {"made_for": "0.5"})["success"]
    assert store_f95_version(game_id, url, "0.6 Part 1", {}) is not None

    def made_for(mods):
        return {mod["id"]: mod["made_for"] for mod in mods}

    expected = {mod_id: "0.6 Part 1", old_id: "0.5"}
    listed = api.get_game_mods(game_id)
    assert listed["folder_version"] == "0.6 Part 1"
    assert made_for(listed["mods"]) == expected
    assert api.set_game_mod_order(game_id, [old_id, mod_id])["success"]
    assert made_for(_wait(api, game_id)["mods"]) == expected
    assert preview_update_mismatched_mods(game_id, None, "0.6 Part 1") == []

    # For another release it is still a mod for an older version.
    assert [
        mod["made_for"]
        for mod in preview_update_mismatched_mods(game_id, None, "0.6 Part 2")
    ] == ["0.6"]
    _ = update_game(game_id, {"version": "0.6 Part 2"})
    state = gm.read_state(root)
    state.restore_set = [mod_id]
    gm.write_state(root, state)
    listed = api.get_game_mods(game_id)
    assert made_for(listed["mods"]) == {mod_id: "0.6", old_id: "0.5"}
    assert [item["made_for"] for item in listed["restore_warnings"]] == ["0.6"]


def test_mod_change_refuses_while_game_runs(env, tmp_path):
    api, library, running = env
    game_id, _root = _install(library)
    mod_id = _add(api, game_id, tmp_path, {"game/a.rpy": "a"})
    running.append(game_id)
    result = api.set_game_mod_enabled(game_id, mod_id, True)
    assert result["error"] == "Close the game before changing its mods."
    assert api.get_game_mods(game_id)["mods"][0]["enabled"] is False


def test_other_jobs_refuse_during_a_mod_change(env, tmp_path, monkeypatch):
    from core.game_saves import GameSavesError
    from core.game_tools import GameToolError

    api, library, _running = env
    game_id, _root = _install(library)
    api._mod_jobs[game_id] = {"running": True}
    with api._status_lock:
        assert api._game_busy_reason(game_id) == gm.MODS_BUSY
    launched = api.launch_game(game_id)
    assert launched["success"] is False and launched["error"] == gm.MODS_BUSY
    archive = tmp_path / "u.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("Game.sh", "new")
    update = api.install_archive({"archive_path": str(archive), "game_id": game_id})
    assert update["error"] == gm.MODS_BUSY
    move = api.plan_game_move([game_id], str(tmp_path))
    assert move["games"][0]["blocked_reason"] == gm.MODS_BUSY
    assert api.uninstall_games([game_id], {})["error"] == gm.MODS_BUSY
    with pytest.raises(GameToolError, match="Mods are being changed"):
        with api._tool_run(game_id, "extract"):
            pass
    with pytest.raises(GameSavesError, match="Mods are being changed"):
        with api._save_operation(game_id, writes=True):
            pass
    assert api.set_game_mod_order(game_id, [])["error"] == gm.MODS_BUSY


@pytest.mark.parametrize("job", ["update", "move", "uninstall", "tool", "saves"])
def test_mod_change_refuses_while_another_job_runs(env, tmp_path, job):
    api, library, _running = env
    game_id, _root = _install(library)
    mod_id = _add(api, game_id, tmp_path, {"game/a.rpy": "a"})
    if job == "update":
        api._archive_install_status = {**api._archive_install_status, "running": True}
        api._archive_install_game_id = game_id
    elif job == "move":
        api._game_moves.busy_reason = lambda gid: "Moving" if gid == game_id else ""
    elif job == "uninstall":
        api._uninstalling.add(game_id)
    elif job == "tool":
        api._tool_status[game_id] = {"running": True}
    else:
        api._saves_writing.add(game_id)
    result = api.set_game_mod_enabled(game_id, mod_id, True)
    assert result["success"] is False and result["error_code"] == "game_busy"
    assert result["error"]
    assert api.get_game_mods(game_id)["mods"][0]["enabled"] is False


# ── 3.3 startup recovery ──


def test_api_start_undoes_a_leftover_change(env, tmp_path):
    api, library, _running = env
    game_id, root = _install(library, name="Crashy")
    mod_id = _add(api, game_id, tmp_path, {"game/script.rpy": "mod", "game/b.rpy": "b"})
    state = gm.read_state(root)
    mods = [gm.Mod(**{**m.__dict__, "enabled": m.id == mod_id}) for m in state.mods]
    plan = gm.plan_change(gm.DiskTree(root), state, mods)
    gm.add_pending_change(game_id, root)
    gm.write_journal(root, gm.Journal(plan.change, plan.ops))
    for op in plan.ops[:2]:
        gm._do(root, op)
    fresh = Api()
    notices = fresh.take_mod_notices()
    assert notices == [{"game_id": game_id, "title": "Crashy", "complete": True}]
    assert fresh.take_mod_notices() == []
    with open(os.path.join(root, "game", "script.rpy"), encoding="utf-8") as handle:
        assert handle.read() == "game script"
    assert not os.path.exists(os.path.join(root, "game", "b.rpy"))
    assert gm.list_pending_changes() == []


# ── 3.4 scan ──


def test_mod_files_are_not_picked_as_the_launcher(tmp_path):
    from core.game_scan import find_launcher, scan_games_folder

    root = str(tmp_path / "G")
    _write(root, f"{gm.MODS_DIR}/mods/x/Game.exe", "MZ")
    _write(root, f"{gm.MODS_DIR}/originals/Game.exe", "MZ")
    _write(root, "data/readme.txt", "r")
    assert find_launcher(root, depth=4) == ""
    assert scan_games_folder(str(tmp_path)) == []


# ── 6.4 / 6.7 mod downloads added as mods ──


def _zip_mod(path, files):
    with zipfile.ZipFile(str(path), "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    old = time.time() - 30
    os.utime(path, (old, old))
    return str(path)


def _test_queue(api, monkeypatch):
    from core.downloads.queue import DownloadQueue
    from tests.test_download_queue import FakeWorker

    host, browser = FakeWorker("host"), FakeWorker("browser")
    queue = DownloadQueue([host, browser], run_thread=False, free_space=lambda: 10**12)
    monkeypatch.setattr(api, "_download_queue", queue)
    return queue, host, browser


def _ready(queue, worker, kind, game_id, archive, source):
    from core.downloads.queue import PHASE_DONE, WorkerState

    job = queue.add(kind, game_id, "Game", "0.6", source)
    if kind == "browser":
        worker.states[job.id] = WorkerState(
            PHASE_DONE, details={"archive_path": archive}
        )
        _ = queue.refresh_browser_rows({job.id: {**job.source, "found_path": archive}})
    else:
        queue.tick()
        worker.finish(job.id)
        queue.tick()
        job.details["archive_path"] = archive
    assert job.state == "ready"
    return job


def _add_archive(api, game_id, archive, job_id=""):
    options = {"kind": "file", "path": archive}
    if job_id:
        options["job_id"] = job_id
    assert api.inspect_mod_source(game_id, options)["success"]
    inspected = _wait(api, game_id)
    assert inspected["success"], inspected
    preview = inspected["preview"]
    assert api.add_game_mod(
        game_id,
        inspected["staged_id"],
        {
            "root": preview["root"],
            "target": preview["target"],
            "name": "Uncensor",
            "made_for": "0.6",
            "enable": False,
        },
    )["success"]
    result = _wait(api, game_id)
    assert result["success"], result
    return result


def test_ready_mod_download_leaves_the_queue_and_its_data_goes(
    env, tmp_path, monkeypatch
):
    api, library, _running = env
    game_id, _root = _install(library)
    queue, host, _browser = _test_queue(api, monkeypatch)
    archive = _zip_mod(tmp_path / "u.zip", {"game/u.rpy": "u"})
    job = _ready(
        queue, host, "host", game_id, archive, {"purpose": "mod", "label": "Uncensor"}
    )

    _ = _add_archive(api, game_id, archive, job.id)

    assert queue.get(job.id) is None
    assert host.removed == [job.id]
    assert [mod["name"] for mod in api.get_game_mods(game_id)["mods"]] == ["Uncensor"]


def test_inspect_refuses_a_job_that_is_not_this_mod(env, tmp_path, monkeypatch):
    api, library, _running = env
    game_id, _root = _install(library)
    queue, host, _browser = _test_queue(api, monkeypatch)
    archive = _zip_mod(tmp_path / "u.zip", {"game/u.rpy": "u"})
    other = _zip_mod(tmp_path / "other.zip", {"game/o.rpy": "o"})
    game_job = _ready(queue, host, "host", game_id, archive, {"label": "Win"})
    mod_job = _ready(
        queue, host, "host", game_id, archive, {"purpose": "mod", "label": "U"}
    )
    for job_id, path in ((game_job.id, archive), (mod_job.id, other), ("x", archive)):
        result = api.inspect_mod_source(
            game_id, {"kind": "file", "path": path, "job_id": job_id}
        )
        assert result["success"] is False
        assert "no longer ready" in result["error"]


def test_mod_browser_row_keeps_the_users_file_and_is_not_offered(
    env, tmp_path, monkeypatch
):
    from core.archive_install import find_download_offers

    api, library, _running = env
    game_id, _root = _install(library)
    _ = update_game(game_id, {"latest_version": "0.6"})
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    update_setting("downloads_folder", str(downloads))
    queue, _host, browser = _test_queue(api, monkeypatch)
    archive = _zip_mod(downloads / "Game-0.6-patch.zip", {"game/u.rpy": "u"})
    # Without the record, detection offers the mod archive as the update.
    assert [offer["archive_path"] for offer in find_download_offers()] == [archive]
    row = _ready(
        queue,
        browser,
        "browser",
        game_id,
        archive,
        {"purpose": "mod", "label": "Uncensor"},
    )

    _ = _add_archive(api, game_id, archive, row.id)

    assert queue.get(row.id) is None
    assert os.path.isfile(archive)
    assert find_download_offers() == []
    # A new file under the same name is read under the normal rules again.
    with open(archive, "ab") as handle:
        handle.write(b"changed")
    later = time.time() - 20
    os.utime(archive, (later, later))
    assert [offer["archive_path"] for offer in find_download_offers()] == [archive]


def test_add_mod_from_file_in_the_downloads_folder_is_not_offered(env, tmp_path):
    from core.archive_install import find_download_offers

    api, library, _running = env
    game_id, _root = _install(library)
    _ = update_game(game_id, {"latest_version": "0.6"})
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    update_setting("downloads_folder", str(downloads))
    archive = _zip_mod(downloads / "Game-0.6-patch.zip", {"game/u.rpy": "u"})
    assert len(find_download_offers()) == 1

    _ = _add_archive(api, game_id, archive)

    assert find_download_offers() == []
    assert os.path.isfile(archive)


def test_reads_do_not_touch_a_running_mod_change(env, tmp_path):
    """get_game_mods, mark_game_mods_seen and update_game_mod wait for a mod job.

    A journal of a change in progress must not be rolled back, and state.json
    must not be rewritten under the running job.
    """
    api, library, _running = env
    game_id, root = _install(library)
    mod_id = _add(api, game_id, tmp_path, {"game/script.rpy": "mod"})
    state = gm.read_state(root)
    state.badge = True
    gm.write_state(root, state)
    mods = [gm.Mod(**{**m.__dict__, "enabled": True}) for m in state.mods]
    plan = gm.plan_change(gm.DiskTree(root), state, mods)
    gm.write_journal(root, gm.Journal(plan.change, plan.ops))
    gm._do(root, plan.ops[0])
    before = open(os.path.join(root, ".wlib-mods", "state.json"), "rb").read()
    api._mod_jobs[game_id] = {"running": True, "action": "enable"}

    listed = api.get_game_mods(game_id)
    assert listed["success"] is True and listed["status"]["running"] is True
    assert api.mark_game_mods_seen(game_id) == {"success": True}
    changed = api.update_game_mod(game_id, mod_id, {"name": "Renamed"})
    assert changed["success"] is False and changed["error"] == gm.MODS_BUSY

    assert gm.read_journal(root) is not None
    assert not os.path.exists(os.path.join(root, plan.ops[0].src))
    after = open(os.path.join(root, ".wlib-mods", "state.json"), "rb").read()
    assert after == before
    assert api._mod_jobs[game_id] == {"running": True, "action": "enable"}


def test_short_mod_work_frees_its_slot(env, tmp_path):
    api, library, _running = env
    game_id, _root = _install(library)
    mod_id = _add(api, game_id, tmp_path, {"game/a.rpy": "a"})
    assert api.get_game_mods(game_id)["success"] is True
    assert api.mark_game_mods_seen(game_id) == {"success": True}
    assert api.update_game_mod(game_id, mod_id, {"name": "B"})["success"] is True
    assert game_id not in api._mod_jobs
    with api._status_lock:
        assert api._game_busy_reason(game_id) is None


# ── library-features 6.1: source hash, recipe, format check ──


def test_a_file_mod_records_its_size_and_sha256(env, tmp_path):
    import hashlib

    api, library, _running = env
    game_id, root = _install(library)
    archive = tmp_path / "Uncensor.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("game/script.rpy", "mod script")
    data = archive.read_bytes()
    assert api.inspect_mod_source(game_id, {"kind": "file", "path": str(archive)})[
        "success"
    ]
    inspected = _wait(api, game_id)
    assert inspected["success"], inspected
    preview = inspected["preview"]
    assert api.add_game_mod(
        game_id,
        inspected["staged_id"],
        {
            "root": preview["root"],
            "target": preview["target"],
            "name": "U",
            "made_for": "0.5",
            "enable": False,
        },
    )["success"]
    assert _wait(api, game_id)["success"]
    with open(
        os.path.join(root, gm.MODS_DIR, gm.STATE_FILE), encoding="utf-8"
    ) as handle:
        entry = json.load(handle)["mods"][0]
    assert entry["source_size"] == len(data)
    assert entry["source_sha256"] == hashlib.sha256(data).hexdigest()
    assert "recipe" not in entry
    assert api.get_game_mods(game_id)["mods"][0]["has_source_hash"] is True


def test_a_folder_mod_has_no_source_hash(env, tmp_path):
    api, library, _running = env
    game_id, root = _install(library)
    _ = _add(api, game_id, tmp_path, {"game/script.rpy": "mod"})
    with open(
        os.path.join(root, gm.MODS_DIR, gm.STATE_FILE), encoding="utf-8"
    ) as handle:
        entry = json.load(handle)["mods"][0]
    assert "source_sha256" not in entry and "source_size" not in entry
    assert api.get_game_mods(game_id)["mods"][0]["has_source_hash"] is False


def test_a_newer_state_format_is_refused_and_left_unchanged(env, tmp_path):
    api, library, _running = env
    game_id, root = _install(library)
    path = _write(
        root,
        f"{gm.MODS_DIR}/{gm.STATE_FILE}",
        json.dumps({"format": 2, "mods": [], "future": {"x": 1}}),
    )
    with open(path, encoding="utf-8") as handle:
        before = handle.read()
    with pytest.raises(gm.ModStateDamaged, match="newer wLib"):
        gm.read_state(root)
    listed = api.get_game_mods(game_id)
    assert listed["success"] is False
    assert "newer wLib" in str(listed["error"])
    with open(path, encoding="utf-8") as handle:
        assert handle.read() == before


def test_recipe_and_hash_round_trip_in_state():
    state = gm.ModState(
        mods=[
            gm.Mod(
                id="m1",
                name="Translation",
                source="t.zip",
                files=["a.txt"],
                source_size=12,
                source_sha256="AB" * 32,
                recipe=gm.RecipeRef("r-1", "English 1.2"),
            )
        ]
    )
    data = gm.state_to_json(state)
    assert data["mods"][0]["recipe"] == {"id": "r-1", "name": "English 1.2"}
    back = gm.state_from_json(data)
    assert back.mods[0].source_sha256 == "ab" * 32
    assert back.mods[0].recipe == gm.RecipeRef("r-1", "English 1.2")


def test_mod_version(env, tmp_path):
    from core.database import add_game_launch_target

    api, library, _ = env
    gid, main = _install(library)
    other, _ = _install(library, "other")
    old = str(library / "old")
    _write(old, "game/script.rpy")
    _write(old, "renpy/x.py")
    _write(old, "Game.sh")
    tid = add_game_launch_target(
        gid, "old", os.path.join(old, "Game.sh"), version_kind="kept", version="0.4"
    )["id"]
    ordinary = add_game_launch_target(gid, "extra", os.path.join(main, "extra.exe"))[
        "id"
    ]
    for game, target in [(gid, ordinary), (other, tid), (gid, True)]:
        assert not api.get_game_mods(game, target)["success"]
        assert not api.get_game_tools(game, target)["success"]
        assert not api.apply_recipe(game, "id", {"step": "cancel"}, target)["success"]
    _add(api, gid, tmp_path, {"game/mod.rpy": "mod"}, enable=True, target_id=tid)
    assert os.path.isfile(os.path.join(old, "game", "mod.rpy"))
    assert not os.path.exists(os.path.join(main, "game", "mod.rpy"))
    assert len(api.get_game_mods(gid, tid)["mods"]) == 1
    assert not api.get_game_mods(gid)["mods"]


@pytest.mark.parametrize("name", ["Mod.exe", "Mod.swf", "Mod.jar", "Mod.html"])
def test_a_program_is_not_a_mod(env, tmp_path, name):
    api, library, _running = env
    game_id, _root = _install(library)
    program = tmp_path / name
    program.write_bytes(b"MZ")
    started = api.inspect_mod_source(game_id, {"kind": "file", "path": str(program)})
    result = _wait(api, game_id) if started["success"] else started
    assert result["success"] is False
    assert "Unsupported archive format" in result["error"]

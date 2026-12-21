# SPDX-License-Identifier: GPL-3.0-or-later
"""Mod store, planner, executor and recovery (core/game_mods.py)."""

import json
import os
import sys

import pytest

import core.game_mods as gm


def _write(root, rel, text):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def _read(root, rel):
    with open(os.path.join(root, *rel.split("/")), encoding="utf-8") as handle:
        return handle.read()


def _exists(root, rel):
    return os.path.lexists(os.path.join(root, *rel.split("/")))


def _snapshot(root):
    """{relative path: text} of every file below root, .wlib-mods included."""
    result = {}
    for current, _dirs, files in os.walk(root):
        for name in files:
            path = os.path.join(current, name)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            with open(path, encoding="utf-8") as handle:
                result[rel] = handle.read()
    return result


def _game_files(root):
    return {
        rel: text
        for rel, text in _snapshot(root).items()
        if not rel.startswith(gm.MODS_DIR + "/")
    }


def _add_mod(root, mod_id, files, *, target="", enabled=False):
    """Put a mod's files in mods/<id>/ and return its Mod."""
    for rel, text in files.items():
        _write(root, gm.join_rel(gm.MODS_DIR, "mods", mod_id, rel), text)
    return gm.Mod(
        id=mod_id, name=mod_id, enabled=enabled, target=target, files=sorted(files)
    )


def _set(root, mods, game_id=1):
    return gm.change_mods(root, game_id, mods)


def _on(mod):
    return gm.Mod(**{**mod.__dict__, "enabled": True})


def _off(mod):
    return gm.Mod(**{**mod.__dict__, "enabled": False})


@pytest.fixture
def game(tmp_path):
    root = str(tmp_path / "Game")
    _write(root, "www/js/plugins.js", "game plugins")
    _write(root, "www/img/pictures/a.png", "game a")
    _write(root, "Game.exe", "exe")
    return root


# ── 1.1 state and journal files ──


def test_state_round_trip(tmp_path):
    root = str(tmp_path)
    state = gm.ModState(
        mods=[
            gm.Mod(
                id="m1",
                name="Uncensor",
                enabled=True,
                made_for="0.5",
                source="u.zip",
                target="www",
                files=["js/plugins.js"],
                size=12,
                added_at="2026-01-01T00:00:00",
                note=gm.UpdateNote("0.5", "0.6", ["www/js/plugins.js"]),
            )
        ],
        deployed={
            "www/js/plugins.js": gm.Deployed("www/js/plugins.js", "m1", "js/plugins.js")
        },
        originals={"www/js/plugins.js": "www/js/plugins.js"},
        created_dirs=["game/new"],
        restore_set=["m1"],
        badge=True,
        change="abc",
    )
    gm.write_state(root, state)
    assert gm.read_state(root) == state
    journal = gm.Journal("abc", [gm.Op("move", "a", "b"), gm.Op("mkdir", "", "c")])
    gm.write_journal(root, journal)
    assert gm.read_journal(root) == journal
    assert not [
        n for n in os.listdir(os.path.join(root, gm.MODS_DIR)) if n.endswith(".tmp")
    ]


def test_missing_state_is_empty(tmp_path):
    assert gm.read_state(str(tmp_path)) == gm.ModState()
    assert gm.read_journal(str(tmp_path)) is None


def test_damaged_state_is_reported_and_kept(game):
    path = _write(game, f"{gm.MODS_DIR}/state.json", "{not json")
    with pytest.raises(gm.ModStateDamaged) as info:
        gm.read_state(game)
    assert info.value.path == path
    with pytest.raises(gm.ModStateDamaged):
        _set(game, [])
    assert _read(game, f"{gm.MODS_DIR}/state.json") == "{not json"


def test_damaged_journal_is_reported(game):
    _write(game, f"{gm.MODS_DIR}/journal.json", '{"ops": [{"kind": "rm"}]}')
    with pytest.raises(gm.ModStateDamaged):
        gm.read_journal(game)


# ── 1.2 planner (pure) ──


def _plan(files, state, mods):
    return gm.plan_change(gm.MemTree(files), state, mods, "c1")


def _moves(plan):
    return [(op.src, op.dst) for op in plan.ops if op.kind == "move"]


GAME = ["www/js/plugins.js", "www/img/a.png", "Game.exe"]
M = ".wlib-mods/mods"
ORIG = ".wlib-mods/originals"


def test_plan_one_mod_replaces_and_adds():
    mod = gm.Mod(
        id="a",
        name="A",
        enabled=True,
        target="www",
        files=["js/plugins.js", "js/new.js"],
    )
    plan = _plan(GAME, gm.ModState(), [mod])
    assert _moves(plan) == [
        (f"{M}/a/js/new.js", "www/js/new.js"),
        ("www/js/plugins.js", f"{ORIG}/www/js/plugins.js"),
        (f"{M}/a/js/plugins.js", "www/js/plugins.js"),
    ]
    assert set(plan.state.deployed) == {"www/js/new.js", "www/js/plugins.js"}
    assert plan.state.originals == {"www/js/plugins.js": "www/js/plugins.js"}
    off = _plan(GAME + ["www/js/new.js"], plan.state, [_off(mod)])
    assert _moves(off) == [
        ("www/js/new.js", f"{M}/a/js/new.js"),
        ("www/js/plugins.js", f"{M}/a/js/plugins.js"),
        (f"{ORIG}/www/js/plugins.js", "www/js/plugins.js"),
    ]
    assert off.state.deployed == {} and off.state.originals == {}


def test_plan_two_mods_share_a_path_lower_wins():
    a = gm.Mod(id="a", name="A", enabled=True, files=["www/img/a.png"])
    b = gm.Mod(id="b", name="B", enabled=True, files=["www/img/a.png"])
    plan = _plan(GAME, gm.ModState(), [a, b])
    assert _moves(plan) == [
        ("www/img/a.png", f"{ORIG}/www/img/a.png"),
        (f"{M}/b/www/img/a.png", "www/img/a.png"),
    ]
    assert plan.state.deployed["www/img/a.png"].mod == "b"


def test_plan_turning_off_the_winner_puts_back_the_next_mod():
    a = gm.Mod(id="a", name="A", enabled=True, files=["www/img/a.png"])
    b = gm.Mod(id="b", name="B", enabled=True, files=["www/img/a.png"])
    on = _plan(GAME, gm.ModState(), [a, b])
    off = _plan(GAME, on.state, [a, _off(b)])
    assert _moves(off) == [
        ("www/img/a.png", f"{M}/b/www/img/a.png"),
        (f"{M}/a/www/img/a.png", "www/img/a.png"),
    ]
    assert off.state.originals == {"www/img/a.png": "www/img/a.png"}


def test_plan_reorder_swaps_the_winner():
    a = gm.Mod(id="a", name="A", enabled=True, files=["www/img/a.png"])
    b = gm.Mod(id="b", name="B", enabled=True, files=["www/img/a.png"])
    on = _plan(GAME, gm.ModState(), [a, b])
    swapped = _plan(GAME, on.state, [b, a])
    assert _moves(swapped) == [
        ("www/img/a.png", f"{M}/b/www/img/a.png"),
        (f"{M}/a/www/img/a.png", "www/img/a.png"),
    ]
    assert [m.id for m in swapped.state.mods] == ["b", "a"]


def test_plan_added_file_in_new_folder_makes_the_folder():
    a = gm.Mod(id="a", name="A", enabled=True, files=["game/scenes/new.rpy"])
    plan = _plan(["game/script.rpy"], gm.ModState(), [a])
    assert [(op.kind, op.dst) for op in plan.ops] == [
        ("mkdir", "game/scenes"),
        ("move", "game/scenes/new.rpy"),
    ]
    assert plan.state.created_dirs == ["game/scenes"]


def test_plan_disabled_mod_does_nothing():
    a = gm.Mod(id="a", name="A", enabled=False, files=["www/img/a.png"])
    assert _plan(GAME, gm.ModState(), [a]).ops == []


def test_plan_file_over_game_folder_is_refused():
    a = gm.Mod(id="a", name="A", enabled=True, files=["www/img"])
    with pytest.raises(gm.ModPathConflict):
        _plan(GAME, gm.ModState(), [a])


# ── 1.3 letter case ──


def test_plan_takes_the_game_spelling():
    a = gm.Mod(
        id="a",
        name="A",
        enabled=True,
        files=["WWW/Img/Pictures/cg.png", "www/IMG/A.PNG"],
    )
    plan = _plan(["www/img/pictures/x.png", "www/img/a.png"], gm.ModState(), [a])
    targets = {dst for _src, dst in _moves(plan)}
    assert "www/img/pictures/cg.png" in targets
    assert "www/img/a.png" in targets
    assert plan.state.originals == {"www/img/a.png": "www/img/a.png"}


def test_case_duplicates_in_one_mod_count_once():
    mod = gm.Mod(id="a", name="A", files=["www/img/A.png", "www/img/a.png"])
    assert gm.mod_paths(mod) == [("www/img/A.png", "www/img/A.png")]
    assert gm.case_duplicates(mod) == ["www/img/a.png"]


def test_case_on_disk(game):
    mod = _add_mod(
        game,
        "a",
        {"www/img/Pictures/cg.png": "mod cg", "www/img/Pictures/A.png": "mod a"},
    )
    _set(game, [_on(mod)])
    entries = os.listdir(os.path.join(game, "www", "img"))
    assert entries == ["pictures"]
    assert _read(game, "www/img/pictures/cg.png") == "mod cg"
    assert _read(game, "www/img/pictures/a.png") == "mod a"
    assert _read(game, ".wlib-mods/originals/www/img/pictures/a.png") == "game a"
    _set(game, [_off(mod)])
    assert _read(game, "www/img/pictures/a.png") == "game a"
    assert not _exists(game, "www/img/pictures/cg.png")
    assert _read(game, ".wlib-mods/mods/a/www/img/Pictures/A.png") == "mod a"


# ── 1.4 compiled Ren'Py files ──


def test_mod_script_recompiled_by_game_is_removed_and_game_compiled_restored(tmp_path):
    root = str(tmp_path / "R")
    _write(root, "game/script.rpy", "game script")
    _write(root, "game/script.rpyc", "game compiled")
    mod = _add_mod(root, "a", {"game/script.rpy": "mod script"})
    _set(root, [_on(mod)])
    assert _read(root, "game/script.rpy") == "mod script"
    assert not _exists(root, "game/script.rpyc")
    assert _read(root, ".wlib-mods/originals/game/script.rpyc") == "game compiled"
    _write(root, "game/script.rpyc", "compiled from mod")
    _set(root, [_off(mod)])
    assert _read(root, "game/script.rpy") == "game script"
    assert _read(root, "game/script.rpyc") == "game compiled"
    assert not _exists(root, ".wlib-mods/trash")
    assert "compiled from mod" not in _snapshot(root).values()


def test_mod_script_without_game_counterpart(tmp_path):
    root = str(tmp_path / "R")
    _write(root, "game/script.rpy", "game script")
    mod = _add_mod(root, "a", {"game/extra.rpym": "mod extra"})
    _set(root, [_on(mod)])
    _write(root, "game/extra.rpymc", "compiled from mod")
    _set(root, [_off(mod)])
    assert not _exists(root, "game/extra.rpym")
    assert not _exists(root, "game/extra.rpymc")
    assert _game_files(root) == {"game/script.rpy": "game script"}


def test_compiled_file_kept_while_source_stays_deployed(tmp_path):
    root = str(tmp_path / "R")
    _write(root, "game/script.rpy", "game script")
    _write(root, "game/x.png", "img")
    a = _add_mod(root, "a", {"game/script.rpy": "mod script"})
    b = _add_mod(root, "b", {"game/x.png": "mod img"})
    _set(root, [_on(a), b])
    _write(root, "game/script.rpyc", "compiled from mod")
    _set(root, [_on(a), _on(b)])
    assert _read(root, "game/script.rpyc") == "compiled from mod"


def test_other_mod_script_replaces_compiled_cache(tmp_path):
    root = str(tmp_path / "R")
    _write(root, "game/script.rpy", "game script")
    _write(root, "game/script.rpyc", "game compiled")
    a = _add_mod(root, "a", {"game/script.rpy": "a script"})
    b = _add_mod(root, "b", {"game/script.rpy": "b script"})
    _set(root, [_on(a), b])
    _write(root, "game/script.rpyc", "compiled from a")
    _set(root, [_on(a), _on(b)])
    assert _read(root, "game/script.rpy") == "b script"
    assert not _exists(root, "game/script.rpyc")
    _set(root, [a, b])
    assert _game_files(root) == {
        "game/script.rpy": "game script",
        "game/script.rpyc": "game compiled",
    }


def test_mod_ships_compiled_file_over_generated_one(tmp_path):
    root = str(tmp_path / "R")
    _write(root, "game/script.rpy", "game script")
    a = _add_mod(root, "a", {"game/script.rpy": "a script"})
    b = _add_mod(root, "b", {"game/script.rpyc": "b compiled"})
    _set(root, [_on(a), b])
    _write(root, "game/script.rpyc", "compiled from a")
    _set(root, [_on(a), _on(b)])
    assert _read(root, "game/script.rpyc") == "b compiled"
    _set(root, [a, b])
    assert _game_files(root) == {"game/script.rpy": "game script"}
    assert _read(root, ".wlib-mods/mods/b/game/script.rpyc") == "b compiled"


# ── 1.2 on disk: full round trips ──


def test_on_off_restores_the_game_exactly(game):
    before = _game_files(game)
    a = _add_mod(
        game,
        "a",
        {
            "www/js/plugins.js": "a plugins",
            "www/img/pictures/a.png": "a a",
            "www/new/x.txt": "x",
        },
    )
    b = _add_mod(game, "b", {"www/img/pictures/a.png": "b a"})
    _set(game, [_on(a), _on(b)])
    assert _read(game, "www/img/pictures/a.png") == "b a"
    assert _read(game, "www/js/plugins.js") == "a plugins"
    _set(game, [_on(b), _on(a)])
    assert _read(game, "www/img/pictures/a.png") == "a a"
    _set(game, [b, _on(a)])
    assert _read(game, "www/img/pictures/a.png") == "a a"
    _set(game, [b, a])
    assert _game_files(game) == before
    assert not _exists(game, "www/new")
    assert gm.read_state(game).created_dirs == []
    assert not _exists(game, ".wlib-mods/journal.json")


def test_mod_removed_from_list_is_taken_out(game):
    before = _game_files(game)
    a = _add_mod(game, "a", {"www/js/plugins.js": "a plugins"})
    _set(game, [_on(a)])
    state = _set(game, [])
    assert state.mods == []
    assert _game_files(game) == before
    assert _read(game, ".wlib-mods/mods/a/www/js/plugins.js") == "a plugins"


# ── 1.5 executor failures ──


def _count_moves(game, mods):
    plan = gm.plan_change(gm.DiskTree(game), gm.read_state(game), mods)
    return len(plan.ops)


@pytest.mark.parametrize("fail_at", range(6))
def test_failure_at_each_step_rolls_back(game, fail_at):
    patches = pytest.MonkeyPatch()
    a = _add_mod(game, "a", {"www/js/plugins.js": "a plugins", "www/new/x.txt": "x"})
    b = _add_mod(game, "b", {"www/img/pictures/a.png": "b a"})
    _set(game, [a, b])
    before = _snapshot(game)
    state_before = gm.read_state(game)
    target = [_on(a), _on(b)]
    total = _count_moves(game, target)
    assert total == 6
    real_rename = gm._rename
    calls = {"n": 0}

    def flaky(src, dst):
        if calls["n"] == fail_at:
            calls["n"] += 1
            raise PermissionError(13, "Permission denied", src)
        calls["n"] += 1
        real_rename(src, dst)

    real_mkdir = os.mkdir
    mkdirs = {"n": 0}

    def flaky_mkdir(path, *args, **kwargs):
        # The mkdir is one of the steps; count it with the renames.
        if calls["n"] == fail_at:
            calls["n"] += 1
            raise PermissionError(13, "Permission denied", path)
        calls["n"] += 1
        mkdirs["n"] += 1
        real_mkdir(path, *args, **kwargs)

    patches.setattr(gm, "_rename", flaky)
    patches.setattr(gm, "_mkdir", flaky_mkdir)
    with pytest.raises(gm.ModError) as info:
        _set(game, target)
    assert info.value.path
    patches.undo()
    assert _snapshot(game) == before
    assert gm.read_state(game) == state_before
    assert gm.list_pending_changes() == []


def test_state_write_failure_rolls_back(game):
    patches = pytest.MonkeyPatch()
    a = _add_mod(game, "a", {"www/js/plugins.js": "a plugins"})
    _set(game, [a])
    before = _snapshot(game)

    def broken(root, state):
        raise OSError(28, "No space left on device")

    patches.setattr(gm, "write_state", broken)
    with pytest.raises(gm.ModError):
        _set(game, [_on(a)])
    patches.undo()
    assert _snapshot(game) == before


def test_missing_file_changes_nothing(game):
    a = _add_mod(game, "a", {"www/js/plugins.js": "a plugins", "www/js/b.js": "b"})
    _set(game, [a])
    os.remove(os.path.join(game, ".wlib-mods", "mods", "a", "www", "js", "b.js"))
    before = _snapshot(game)
    with pytest.raises(gm.ModFileMissing) as info:
        _set(game, [_on(a)])
    assert "b.js" in str(info.value)
    assert _snapshot(game) == before


def test_rename_never_replaces(tmp_path):
    _write(str(tmp_path), "a", "a")
    _write(str(tmp_path), "b", "b")
    with pytest.raises(FileExistsError):
        gm._rename(str(tmp_path / "a"), str(tmp_path / "b"))


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX read-only folder")
def test_locked_folder_rolls_back_and_names_the_path(game):
    a = _add_mod(
        game, "a", {"www/js/plugins.js": "a plugins", "www/img/pictures/z.png": "z"}
    )
    _set(game, [a])
    before = _snapshot(game)
    folder = os.path.join(game, "www", "img", "pictures")
    os.chmod(folder, 0o555)
    try:
        if os.access(folder, os.W_OK):
            pytest.skip("running as a user that ignores folder permissions")
        with pytest.raises(gm.ModError) as info:
            _set(game, [_on(a)])
    finally:
        os.chmod(folder, 0o755)
    assert "z.png" in str(info.value)
    assert _snapshot(game) == before


# ── 1.6 recovery ──


class _Crash(BaseException):
    pass


def _crash_after(patches, steps):
    real_rename = gm._rename
    calls = {"n": 0}

    def crashing(src, dst):
        if calls["n"] == steps:
            raise _Crash()
        calls["n"] += 1
        real_rename(src, dst)

    patches.setattr(gm, "_rename", crashing)
    # A crash does not run the rollback.
    patches.setattr(gm, "_rollback", lambda root, done: False)


def test_recovery_after_crash_restores_the_game(game):
    patches = pytest.MonkeyPatch()
    a = _add_mod(
        game,
        "a",
        {
            "www/js/plugins.js": "a plugins",
            "www/img/pictures/a.png": "a a",
            "www/x/y.txt": "y",
        },
    )
    _set(game, [a], game_id=7)
    before = _snapshot(game)
    _crash_after(patches, 3)
    with pytest.raises(_Crash):
        _set(game, [_on(a)], game_id=7)
    patches.undo()
    assert _snapshot(game) != before
    assert gm.list_pending_changes() == [gm.PendingChange(7, game)]
    repaired = gm.recover_pending_changes()
    assert repaired == [gm.RecoveredChange(7, game, True)]
    assert _snapshot(game) == before
    assert not _exists(game, "www/x")
    assert gm.list_pending_changes() == []
    assert gm.recover_pending_changes() == []


def test_recovery_after_crash_while_turning_off(game):
    patches = pytest.MonkeyPatch()
    a = _add_mod(game, "a", {"game/s.rpy": "mod"})
    _write(game, "game/s.rpy", "game")
    _write(game, "game/s.rpyc", "game c")
    _set(game, [_on(a)])
    _write(game, "game/s.rpyc", "from mod")
    before = _snapshot(game)
    _crash_after(patches, 2)
    with pytest.raises(_Crash):
        _set(game, [a])
    patches.undo()
    gm.recover_pending_changes()
    assert _snapshot(game) == before
    assert gm.read_state(game).mods[0].enabled


def test_recovery_keeps_a_change_whose_state_was_saved(game):
    patches = pytest.MonkeyPatch()
    a = _add_mod(game, "a", {"www/js/plugins.js": "a plugins"})
    _set(game, [a])
    patches.setattr(
        gm, "finish_change", lambda root, change: (_ for _ in ()).throw(_Crash())
    )
    with pytest.raises(_Crash):
        _set(game, [_on(a)])
    patches.undo()
    assert _exists(game, ".wlib-mods/journal.json")
    gm.recover_pending_changes()
    assert _read(game, "www/js/plugins.js") == "a plugins"
    assert gm.read_state(game).mods[0].enabled
    assert not _exists(game, ".wlib-mods/journal.json")


def test_recovery_keeps_record_while_drive_is_missing(tmp_path):
    root = str(tmp_path / "offline" / "Game")
    gm.add_pending_change(3, root)
    assert gm.recover_pending_changes() == []
    assert gm.list_pending_changes() == [gm.PendingChange(3, root)]


def test_change_recovers_a_leftover_journal_first(game):
    patches = pytest.MonkeyPatch()
    a = _add_mod(game, "a", {"www/js/plugins.js": "a plugins"})
    _set(game, [a])
    _crash_after(patches, 1)
    with pytest.raises(_Crash):
        _set(game, [_on(a)])
    patches.undo()
    _set(game, [_on(a)])
    assert _read(game, "www/js/plugins.js") == "a plugins"
    assert _read(game, ".wlib-mods/originals/www/js/plugins.js") == "game plugins"


def test_changes_file_is_in_the_data_folder():
    from core.host_platform import get_data_dir

    gm.add_pending_change(1, "/x")
    with open(
        os.path.join(get_data_dir(), gm.CHANGES_FILE), encoding="utf-8"
    ) as handle:
        assert json.load(handle) == {"changes": [{"game_id": 1, "root": "/x"}]}


def test_made_for_mismatch_uses_version_equality():
    assert gm.made_for_mismatch("0.5", "0.6") is True
    assert gm.made_for_mismatch("0.8", "0.9") is True
    # Case, spaces, leading "v", punctuation and trailing "final" match.
    assert gm.made_for_mismatch("v0.8", "0.8") is False
    assert gm.made_for_mismatch("V 0.8", "0.8") is False
    assert gm.made_for_mismatch("0.8 Final", "0.8") is False
    assert gm.made_for_mismatch("0.8-a", "0.8a") is False
    # Empty or blank values give no mismatch.
    assert gm.made_for_mismatch("", "0.8") is False
    assert gm.made_for_mismatch("   ", "0.8") is False
    assert gm.made_for_mismatch("0.8", "") is False
    assert gm.made_for_mismatch("0.8", "   ") is False
    assert gm.made_for_mismatch(None, "0.8") is False
    assert gm.made_for_mismatch("0.8", None) is False


def test_get_game_mods_sends_folder_version_for_default_and_chosen_version(tmp_path):
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )
    from core.database import (
        add_game,
        add_game_launch_target,
        init_db,
        update_game,
        update_setting,
    )

    init_db()
    update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    api = Api()

    default_root = str(tmp_path / "Game" / "0.9")
    old_root = str(tmp_path / "Game" / "0.8")
    empty_root = str(tmp_path / "Game" / "empty")
    _write(default_root, "Game.sh", "sh")
    _write(old_root, "Game.sh", "sh")
    _write(empty_root, "Game.sh", "sh")

    game_id = add_game(title="Game", exe_path=os.path.join(default_root, "Game.sh"))
    _ = update_game(game_id, {"version": "0.9"})
    kept = add_game_launch_target(
        game_id,
        "v0.8",
        os.path.join(old_root, "Game.sh"),
        version_kind="kept",
        version="0.8",
    )
    blank = add_game_launch_target(
        game_id,
        "Blank",
        os.path.join(empty_root, "Game.sh"),
        version_kind="installed",
        version="",
    )

    default_state = api.get_game_mods(game_id)
    assert default_state["success"] is True
    assert default_state["folder_version"] == "0.9"

    chosen_state = api.get_game_mods(game_id, kept["id"])
    assert chosen_state["success"] is True
    assert chosen_state["folder_version"] == "0.8"

    blank_state = api.get_game_mods(game_id, blank["id"])
    assert blank_state["success"] is True
    assert blank_state["folder_version"] == ""

    _ = update_game(game_id, {"version": ""})
    empty_default = api.get_game_mods(game_id)
    assert empty_default["success"] is True
    assert empty_default["folder_version"] == ""

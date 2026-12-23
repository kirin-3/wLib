# pyright: reportMissingImports=false
# SPDX-License-Identifier: GPL-3.0-or-later
"""The move of save backups: no step may lose the only copy."""

from __future__ import annotations

import json
import os
import shutil
import sys
import threading
from datetime import datetime
from pathlib import Path

import pytest

from core import database, game_saves, save_backup_move
from core import save_backup_folder as folders
from core.game_saves import BackupReason, backup_saves, read_backup_reason
from core.save_backup_move import (
    BackupMove,
    MoveRecord,
    SaveBackupMover,
    list_sources,
    load_records,
    plan_move,
    store_records,
)

NOW = datetime(2026, 12, 1, 12, 0, 0)
STAMP = "2026-12-01_12-00-00"
OLD_TIME = 1_600_000_000


class Killed(BaseException):
    """The process ends here: no error handling runs."""


@pytest.fixture(autouse=True)
def _db():
    database.init_db()


@pytest.fixture
def target(tmp_path) -> Path:
    folder = tmp_path / "sync"
    folder.mkdir()
    return folder


def _back_up(root: str, game_id: int, text: str, title: str = "", **kwargs) -> str:
    saves = Path(folders.get_data_dir()).parent / f"saves-{game_id}"
    shutil.rmtree(saves, ignore_errors=True)
    (saves / "deep").mkdir(parents=True)
    for file in (saves / "slot1.save", saves / "deep" / "slot2.save"):
        _ = file.write_text(text, encoding="utf-8")
        os.utime(file, (OLD_TIME, OLD_TIME))
    reason = kwargs.pop("reason", BackupReason("manual", "1.0"))
    info = backup_saves(
        str(saves),
        root,
        game_id,
        None,
        now=kwargs.pop("now", NOW),
        reason=reason,
        title=title,
        **kwargs,
    )
    return info.name


def _library() -> dict[str, str]:
    """3 games and one removed game: 6 backups in the default folder."""
    root = folders.default_root()
    for title in ("Alpha: One", "Beta", "Gamma"):
        _ = database.add_game(title, f"/games/{title}.sh")
    for text in ("a1", "a2", "a3"):
        _ = _back_up(root, 1, text)
    _ = _back_up(root, 2, "b1", reason=BackupReason("session", "0.9"))
    _ = _back_up(root, 3, "c1")
    _ = _back_up(root, 9, "gone")
    os.makedirs(os.path.join(root, "removed"))
    os.rename(os.path.join(root, "9"), os.path.join(root, "removed", "9_2026"))
    return _contents(root)


def _contents(root: str | Path) -> dict[str, str]:
    """Text of each backup by its text: names can change, contents cannot."""
    found: dict[str, str] = {}
    for source in list_sources(str(root)):
        path = Path(root) / source.relative
        text = (path / "slot1.save").read_text(encoding="utf-8")
        assert (path / "deep" / "slot2.save").read_text(encoding="utf-8") == text
        assert abs((path / "slot1.save").stat().st_mtime - OLD_TIME) <= 2
        assert text not in found, f"{text} is there twice"
        found[text] = source.relative
    return found


def _move(
    folder: str, mover: SaveBackupMover | None = None, **kwargs
) -> dict[str, object]:
    mover = mover or SaveBackupMover()
    assert mover.reserve()
    mover.start(folder, **kwargs)
    assert mover.wait_idle(20)
    return mover.status()


def _unfinished() -> bool:
    return bool(database.get_setting(folders.MOVE_SETTING))


def _restart() -> SaveBackupMover:
    """The next start of the app."""
    mover = SaveBackupMover()
    if _unfinished():
        assert mover.reserve("recovering")
        mover.recover()
        assert mover.wait_idle(20)
    return mover


def test_all_backups_move_with_their_times_and_notes(target):
    before = _library()
    unknown = Path(folders.default_root()) / "1" / "my notes.txt"
    _ = unknown.write_text("mine", encoding="utf-8")
    plan = plan_move(str(target))
    assert (plan["success"], plan["count"]) == (True, 6)
    assert plan["bytes"] == sum(len(text) * 2 for text in before)

    status = _move(str(target))
    assert (status["result"], status["error"], status["pending"]) == ("done", "", False)
    assert status["done"] == status["total"] == plan["bytes"]
    root = Path(folders.current_root())
    assert root.parent == target / "wLib save backups"
    after = _contents(root)
    assert after.keys() == before.keys()
    assert Path(after["a1"]).parent.name == "1 - Alpha_ One"
    assert Path(after["gone"]).parts[:2] == ("removed", "9_2026")
    assert read_backup_reason(str(root / "2 - Beta"), STAMP) == {
        "kind": "session",
        "version": "0.9",
    }
    assert not _unfinished()

    # Only the user's own file is left in the old folder.
    assert unknown.read_text(encoding="utf-8") == "mine"
    left = [path for path in Path(folders.default_root()).rglob("*") if path.is_file()]
    assert left == [unknown]

    # And back again: the old layout, for older versions of wLib.
    assert _move("")["result"] == "done"
    assert folders.configured_folder() == ""
    again = _contents(folders.default_root())
    assert again.keys() == before.keys()
    assert {Path(path).parts[0] for path in again.values()} == {
        "1",
        "2",
        "3",
        "removed",
    }
    assert list(target.iterdir()) == []


def test_without_backups_the_folder_only_changes(target):
    assert plan_move(str(target))["count"] == 0
    assert _move(str(target))["result"] == "done"
    assert folders.configured_folder() == str(target)
    assert os.path.isdir(folders.current_root())


def test_a_name_clash_keeps_both(target):
    _ = _library()
    _ = _move(str(target))
    chosen = Path(folders.current_root())
    # The default folder gets other backups with the same names.
    database.update_setting(folders.FOLDER_SETTING, "")
    _ = _back_up(folders.default_root(), 1, "other", title="Alpha: One")
    assert _move(str(target))["result"] == "done"
    after = _contents(chosen)
    assert {"a1", "a2", "a3", "other"} <= after.keys()
    assert Path(after["other"]).name == f"{STAMP}-3"
    assert Path(after["a1"]).name == STAMP


def test_an_identical_backup_is_not_copied_again(target):
    _ = _library()
    root = folders.root_for_folder(str(target))
    assert folders.prepare_root(str(target)) == ""
    _ = _back_up(root, 2, "b1", title="Beta")
    assert _move(str(target))["result"] == "done"
    assert len(game_saves.list_backups(folders.game_backup_dir(root, 2))) == 1


def test_same_size_but_other_content_is_not_identical(target):
    """A damaged copy with the right size must not cost the good one."""
    _ = _library()
    root = folders.root_for_folder(str(target))
    assert folders.prepare_root(str(target)) == ""
    _ = _back_up(root, 2, "XX", title="Beta")
    assert _move(str(target))["result"] == "done"
    assert {"b1", "XX"} <= _contents(root).keys()


def test_not_enough_space_copies_nothing(target, monkeypatch):
    before = _library()
    usage = shutil.disk_usage(target)
    monkeypatch.setattr(shutil, "disk_usage", lambda _path: usage._replace(free=5))
    assert "missing" in str(plan_move(str(target))["error"])
    status = _move(str(target))
    assert status["result"] == "failed"
    assert "Not enough free space" in str(status["error"])
    assert list(target.iterdir()) == []
    assert folders.configured_folder() == ""
    assert _contents(folders.default_root()) == before


def _stop_after(monkeypatch, name: str, calls: int, error: BaseException) -> None:
    """Raise `error` in the call number `calls` + 1 of a function of the module."""
    real = getattr(save_backup_move, name)
    left = [calls]

    def wrapped(*args, **kwargs):
        if left[0] == 0:
            raise error
        left[0] -= 1
        return real(*args, **kwargs)

    monkeypatch.setattr(save_backup_move, name, wrapped)


@pytest.mark.parametrize("calls", [0, 3])
def test_a_failed_copy_keeps_the_old_folder(target, monkeypatch, calls):
    before = _library()
    _stop_after(
        monkeypatch, "write_backup_note", calls, OSError(28, "No space left on device")
    )
    status = _move(str(target))
    assert status["result"] == "failed"
    assert "No space left on device" in str(status["error"])
    assert folders.configured_folder() == ""
    assert _contents(folders.default_root()) == before
    assert list(target.iterdir()) == []
    assert not _unfinished()


def test_cancel_removes_only_the_new_copies(target, monkeypatch):
    before = _library()
    root = folders.root_for_folder(str(target))
    assert folders.prepare_root(str(target)) == ""
    _ = _back_up(root, 2, "foreign", title="Beta")
    mover = SaveBackupMover()
    real = BackupMove.copy

    def copy_and_cancel(self, source):
        result = real(self, source)
        if source.name.endswith("-2"):
            assert mover.cancel()
        return result

    monkeypatch.setattr(BackupMove, "copy", copy_and_cancel)
    status = _move(str(target), mover)
    assert (status["result"], status["error"]) == ("cancelled", "")
    assert _contents(folders.default_root()) == before
    assert _contents(root).keys() == {"foreign"}
    assert not _unfinished()
    # Nothing can be cancelled after the end.
    assert mover.cancel() is False


def _kill_during(monkeypatch, folder: str, name: str, calls: int) -> None:
    """Run a move whose process dies in the given call."""
    real_rmtree = shutil.rmtree

    def rmtree(*args, **kwargs):
        # The cleanup after a failed copy does not run in a killed process.
        if not isinstance(sys.exc_info()[1], Killed):
            real_rmtree(*args, **kwargs)

    with monkeypatch.context() as patch:
        _stop_after(patch, name, calls, Killed())
        # A killed process also runs no undo.
        patch.setattr(BackupMove, "undo", lambda _self: (_ for _ in ()).throw(Killed()))
        patch.setattr(shutil, "rmtree", rmtree)
        mover = SaveBackupMover()
        assert mover.reserve()
        with pytest.raises(Killed):
            mover._change_folder(folder, False)


@pytest.mark.parametrize(
    ("name", "calls"),
    [
        # Points of phase `copying`.
        ("store_records", 0),
        ("store_records", 1),
        ("store_records", 4),
        ("make_dirs_below", 1),
        ("make_dirs_below", 5),
        ("_sync_folder", 1),
        ("_same_content", 0),
        ("_same_content", 5),
        ("_rename", 0),
        ("_rename", 3),
        ("write_backup_note", 0),
        ("write_backup_note", 4),
        # `_rename` and `_delete_tree` in phase `switched`: 6 copies are in place.
        ("_rename", 6),
        ("_rename", 7),
        ("_rename", 8),
        ("_rename", 9),
        ("_rename", 17),
        ("publish_backup", 0),
        ("publish_backup", 3),
        ("_sync_folder", 25),
        ("_delete_tree", 0),
        ("_delete_tree", 4),
        ("remove_old_partials", 0),
        ("remove_old_partials", 2),
    ],
)
def test_a_stop_at_any_point_loses_nothing(target, monkeypatch, name, calls):
    before = _library()
    _kill_during(monkeypatch, str(target), name, calls)

    switched = [record.phase for record in load_records()] == ["switched"]
    # In every state, the folder in use and the old one hold all backups.
    root = folders.current_root()
    assert (folders.configured_folder() == str(target)) == switched
    assert _contents(root).keys() == before.keys()

    _ = _restart()
    assert not _unfinished()
    assert folders.current_root() == root
    assert _contents(root).keys() == before.keys()
    other = target if not switched else Path(folders.default_root())
    assert [path for path in other.rglob("*") if path.is_file()] == []
    # The next try works.
    assert _move("" if switched else str(target))["result"] == "done"
    assert _contents(folders.current_root()).keys() == before.keys()


def test_a_stop_during_a_delete_does_not_make_a_smaller_backup(target, monkeypatch):
    before = _library()

    def half_delete(path: str) -> bool:
        os.remove(os.path.join(path, "slot1.save"))
        raise Killed

    with monkeypatch.context() as patch:
        patch.setattr(save_backup_move, "_delete_tree", half_delete)
        mover = SaveBackupMover()
        assert mover.reserve()
        with pytest.raises(Killed):
            mover._change_folder(str(target), False)
    _ = _restart()
    assert _contents(folders.current_root()).keys() == before.keys()
    assert list_sources(folders.default_root()) == []


def test_a_backup_added_after_the_switch_is_moved(target, monkeypatch):
    """The Steam runner resolved the old folder before the switch."""
    before = _library()
    _kill_during(monkeypatch, str(target), "_delete_tree", 2)
    _ = _back_up(folders.default_root(), 3, "late", now=datetime(2026, 12, 2))
    _ = _restart()
    assert _contents(folders.current_root()).keys() == before.keys() | {"late"}
    assert list_sources(folders.default_root()) == []


def test_a_backup_that_is_still_written_keeps_the_record(target, monkeypatch):
    before = _library()
    partial = Path(folders.default_root()) / "3" / ".2026-12-02_00-00-00.partial"
    partial.mkdir()
    _ = (partial / "slot1.save").write_text("late", encoding="utf-8")
    status = _move(str(target))
    assert (status["result"], status["pending"]) == ("done", True)
    assert [record.phase for record in load_records()] == ["switched"]

    # The other process ends its backup; the next start moves it.
    (partial / "deep").mkdir()
    _ = (partial / "deep" / "slot2.save").write_text("late", encoding="utf-8")
    os.utime(partial / "slot1.save", (OLD_TIME, OLD_TIME))
    partial.rename(partial.with_name("2026-12-02_00-00-00"))
    _ = _restart()
    assert not _unfinished()
    assert _contents(folders.current_root()).keys() == before.keys() | {"late"}


def test_an_old_copy_that_cannot_be_deleted_is_tried_again(target, monkeypatch):
    before = _library()
    real = save_backup_move._rename

    def refuse(old: str, new: str) -> None:
        if new.endswith(".moved") and os.sep + "2" + os.sep in old:
            raise PermissionError(13, "in use")
        real(old, new)

    with monkeypatch.context() as patch:
        patch.setattr(save_backup_move, "_rename", refuse)
        assert _move(str(target))["pending"] is True
        assert _contents(folders.default_root()).keys() == {"b1"}
        # Not a new copy at each start.
        _ = _restart()
        assert _contents(folders.current_root()).keys() == before.keys()
    _ = _restart()
    assert not _unfinished()
    assert list_sources(folders.default_root()) == []
    assert _contents(folders.current_root()).keys() == before.keys()


@pytest.mark.parametrize("phase", ["copying", "switched"])
def test_an_unreachable_folder_keeps_the_record(target, tmp_path, monkeypatch, phase):
    before = _library()
    away = tmp_path / "away"
    if phase == "copying":
        _kill_during(monkeypatch, str(target), "write_backup_note", 4)
        (target / folders.SUBFOLDER).rename(away)
    else:
        # From a chosen folder to the default one; the old drive goes away.
        assert _move(str(target))["result"] == "done"
        _kill_during(monkeypatch, "", "_delete_tree", 2)
        (target / folders.SUBFOLDER).rename(away)
    stored = load_records()
    _ = _restart()
    assert load_records() == stored
    assert _contents(folders.current_root()).keys() == before.keys()

    away.rename(target / folders.SUBFOLDER)
    _ = _restart()
    assert not _unfinished()
    assert _contents(folders.current_root()).keys() == before.keys()
    assert [path for path in target.rglob("*") if path.is_file()] == []


def test_an_unplugged_target_loses_nothing(target, tmp_path, monkeypatch):
    before = _library()
    away = tmp_path / "away"
    real = save_backup_move.write_backup_note
    calls = [0]

    def unplug(*args, **kwargs):
        calls[0] += 1
        if calls[0] == 4:
            (target / folders.SUBFOLDER).rename(away)
        real(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(save_backup_move, "write_backup_note", unplug)
        assert _move(str(target))["result"] == "failed"
    assert folders.configured_folder() == ""
    assert _contents(folders.default_root()) == before
    assert list(target.iterdir()) == []


def test_an_unplugged_old_drive_is_not_an_empty_folder(target, tmp_path):
    _ = _library()
    assert _move(str(target))["result"] == "done"
    (target / folders.SUBFOLDER).rename(tmp_path / "away")
    with pytest.raises(OSError):
        _ = list_sources(folders.current_root())
    # The move without the flag cannot drop the backups silently.
    status = _move("")
    assert status["result"] == "failed"
    assert folders.configured_folder() == str(target)


def test_undo_keeps_a_copy_whose_original_is_gone(target, monkeypatch):
    before = _library()
    _kill_during(monkeypatch, str(target), "_rename", 5)
    shutil.rmtree(Path(folders.default_root()) / before["a1"])
    _ = _restart()
    root = folders.root_for_folder(str(target))
    assert _contents(root).keys() == {"a1"}


def test_a_record_that_does_not_fit_the_folder_in_use_deletes_nothing(target):
    """For example after an older database was put back."""
    before = _library()
    assert _move(str(target))["result"] == "done"
    root = folders.current_root()
    after = _contents(root)
    created = [(path, path) for path in after.values()]
    store_records([MoveRecord(folders.default_root(), root, "copying", created)])
    _ = _restart()
    assert _contents(root).keys() == before.keys()


def test_a_damaged_record_is_ignored():
    outside = os.path.join("..", "..", STAMP)
    for raw in (
        "x",
        "{}",
        "[]",
        "[5]",
        json.dumps([{"from": "a", "to": "b", "phase": "other"}]),
        json.dumps([{"from": "", "to": "b", "phase": "copying"}]),
    ):
        database.update_setting(folders.MOVE_SETTING, raw)
        assert load_records() == []
    good = os.path.join("1", STAMP)
    database.update_setting(
        folders.MOVE_SETTING,
        json.dumps(
            [
                {
                    "from": "a",
                    "to": "b",
                    "phase": "copying",
                    "created": [[good, outside], [good, good], ["1"], [good, "1/x"]],
                }
            ]
        ),
    )
    (record,) = load_records()
    assert record.created == [(good, good)]
    assert len(record.token) == 16


@pytest.mark.skipif(sys.platform == "win32", reason="needs symbolic links")
def test_one_folder_reached_in_two_ways_is_never_emptied(target, tmp_path, monkeypatch):
    before = _library()
    assert _move(str(target))["result"] == "done"
    other = tmp_path / "other"
    other.mkdir()
    (other / folders.SUBFOLDER).symlink_to(target / folders.SUBFOLDER)
    assert _move(str(other))["result"] == "done"
    assert folders.configured_folder() == str(other)
    assert _contents(folders.current_root()).keys() == before.keys()

    # A second mount of one share: another path and other file numbers.
    monkeypatch.setattr(folders, "same_folder", lambda _a, _b: False)
    monkeypatch.setattr(os.path, "samefile", lambda _a, _b: False)
    assert _move(str(target))["result"] == "done"
    assert _contents(folders.current_root()).keys() == before.keys()

    # Even when the check does not see it, nothing is deleted.
    monkeypatch.setattr(save_backup_move, "_is_alias", lambda _a, _b: False)
    assert _move(str(other))["pending"] is True
    assert _contents(folders.current_root()).keys() == before.keys()


def test_leaving_a_missing_folder_and_coming_back(target, tmp_path):
    before = _library()
    assert _move(str(target))["result"] == "done"
    away = tmp_path / "away"
    (target / folders.SUBFOLDER).rename(away)
    plan = plan_move("")
    assert (plan["success"], plan["available"], plan["count"]) == (True, False, 0)
    assert _move("", without_moving=True)["result"] == "done"
    assert folders.configured_folder() == ""
    assert _contents(folders.default_root()) == {}
    _ = _back_up(folders.default_root(), 1, "new", now=datetime(2026, 12, 3))

    away.rename(target / folders.SUBFOLDER)
    assert _move(str(target))["result"] == "done"
    assert _contents(folders.current_root()).keys() == before.keys() | {"new"}


@pytest.fixture
def api():
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )

    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    return Api()


@pytest.fixture
def slow_move(monkeypatch):
    """A move that waits in its first copy until the test lets it go on."""
    reached, go_on = threading.Event(), threading.Event()
    real = BackupMove.copy

    def copy(self, source):
        reached.set()
        assert go_on.wait(20)
        return real(self, source)

    monkeypatch.setattr(BackupMove, "copy", copy)
    yield reached, go_on
    go_on.set()


def test_saves_are_refused_during_a_move(api, target, tmp_path, slow_move):
    reached, go_on = slow_move
    before = _library()
    saves = tmp_path / "saves"
    saves.mkdir()
    _ = (saves / "slot1.save").write_text("x", encoding="utf-8")
    database.update_game(1, {"save_path_override": str(saves)})
    name = game_saves.list_backups(folders.game_backup_dir(folders.default_root(), 1))[
        0
    ]

    assert api.start_save_backup_move(str(target))["success"] is True
    assert reached.wait(20)
    status = api.get_save_backup_move_status()
    assert (status["running"], status["phase"], status["can_cancel"]) == (
        True,
        "copying",
        True,
    )
    assert (status["folder"], status["available"]) == ("", True)
    for result in (
        api.backup_game_saves(1),
        api.import_game_saves(1, str(target)),
        api.restore_game_saves_backup(1, name),
    ):
        assert result["success"] is False
        assert "Save backups are being moved" in str(result["error"])
    assert api.start_save_backup_move("")["error_code"] == "busy"
    assert api._app_update_busy()[0] == "files"
    cleanup = api.preview_storage_cleanup("save_backups")
    assert cleanup["success"] is False
    assert "being moved" in str(cleanup["error"])
    # Removing a game waits with its backups; they do not disappear.
    assert api.delete_game(2)["success"] is True

    go_on.set()
    assert api._save_backup_mover.wait_idle(20)
    status = api.get_save_backup_move_status()
    assert (status["result"], status["folder"]) == ("done", str(target))
    after = _contents(folders.current_root())
    assert after.keys() == before.keys()
    assert Path(after["b1"]).parts[0] == "removed"
    assert api.backup_game_saves(1)["success"] is True
    assert api._app_update_busy() == ("", "")


def test_cancel_and_refusals_of_the_bridge(api, target, tmp_path, slow_move):
    reached, go_on = slow_move
    before = _library()
    assert api.cancel_save_backup_move()["success"] is False
    assert api.start_save_backup_move("relative")["success"] is False
    assert api.plan_save_backup_move("relative")["success"] is False
    assert (
        api.start_save_backup_move(str(target), True)["error_code"]
        == "folder_available"
    )
    with api._save_operation(1):
        assert api.start_save_backup_move(str(target))["error_code"] == "busy"
    api._storage._task = "cleanup"
    assert api.start_save_backup_move(str(target))["error_code"] == "busy"
    api._storage._task = "idle"

    assert api.start_save_backup_move(str(target))["success"] is True
    assert reached.wait(20)
    assert api.cancel_save_backup_move()["success"] is True
    go_on.set()
    assert api._save_backup_mover.wait_idle(20)
    assert api.get_save_backup_move_status()["result"] == "cancelled"
    assert _contents(folders.default_root()) == before

    assert api.start_save_backup_move(str(target))["success"] is True
    assert api._save_backup_mover.wait_idle(20)
    (target / folders.SUBFOLDER).rename(tmp_path / "away")
    assert api.start_save_backup_move("")["error_code"] == "folder_unavailable"


def test_the_app_finishes_a_stopped_move_at_its_start(target, monkeypatch):
    from core.api import Api
    from core.api_mixins.base import (
        SOURCE_TAGS_MERGED_ONCE_SETTING,
        SOURCES_RESOLVED_ONCE_SETTING,
    )

    before = _library()
    _kill_during(monkeypatch, str(target), "_delete_tree", 1)
    database.update_setting(SOURCES_RESOLVED_ONCE_SETTING, "1")
    database.update_setting(SOURCE_TAGS_MERGED_ONCE_SETTING, "1")
    api = Api()
    assert api._save_backup_mover.wait_idle(20)
    assert not _unfinished()
    assert _contents(folders.current_root()).keys() == before.keys()
    assert list_sources(folders.default_root()) == []


def test_a_save_editor_backup_restores_to_the_games_own_folder(api, target, tmp_path):
    """The source note must stay valid, else Restore writes to the override."""
    game = tmp_path / "MV"
    (game / "www" / "data").mkdir(parents=True)
    _ = (game / "www" / "data" / "System.json").write_text(
        json.dumps({"gameTitle": "T"}), encoding="utf-8"
    )
    save = game / "www" / "save" / "file1.rpgsave"
    save.parent.mkdir()
    fixtures = Path(__file__).parent / "fixtures" / "rpgm_saves"
    _ = shutil.copy(fixtures / "mv" / "file1.rpgsave", save)
    (game / "Game.exe").touch()
    override = tmp_path / "override"
    override.mkdir()
    _ = (override / "other.save").write_text("other", encoding="utf-8")
    game_id = database.add_game("MV", str(game / "Game.exe"))
    database.update_game(game_id, {"save_path_override": str(override)})

    before = save.read_bytes()
    loaded = api.load_rpgm_save(game_id, "file1.rpgsave")
    written = api.write_rpgm_save(
        game_id,
        "file1.rpgsave",
        [{"op": "set_actor", "id": 1, "field": "hp", "value": 1234}],
        loaded["size"],
        loaded["mtime_ns"],
        loaded["revision"],
    )
    assert written["success"], written
    assert save.read_bytes() != before

    assert api.start_save_backup_move(str(target))["success"] is True
    assert api._save_backup_mover.wait_idle(20)
    listed = api.get_game_saves(game_id)["backups"]
    assert [(row["name"], row["kind"]) for row in listed] == [
        (written["backup"], "save_edit")
    ]
    assert api.restore_game_saves_backup(game_id, written["backup"])["success"] is True
    assert save.read_bytes() == before
    assert [path.name for path in override.iterdir()] == ["other.save"]


# ── Another writer at the same time ──────────────────────────────────────


def _during_first_copy(monkeypatch, call) -> None:
    real = BackupMove._copy_file
    left = [1]

    def copy_file(self, original, copy):
        real(self, original, copy)
        if left[0]:
            left[0] = 0
            call()

    monkeypatch.setattr(BackupMove, "_copy_file", copy_file)


@pytest.mark.parametrize("end", ["done", "failed", "killed"])
def test_a_backup_made_in_the_new_folder_during_the_copy_stays(
    target, monkeypatch, end
):
    """A Steam runner that still uses that folder, in the same second."""
    before = _library()
    root = folders.root_for_folder(str(target))
    # Same names and sizes as the backup that is being copied: "a1" and "zz".
    _during_first_copy(monkeypatch, lambda: _back_up(root, 1, "zz", title="Alpha: One"))
    if end == "killed":
        _kill_during(monkeypatch, str(target), "write_backup_note", 3)
        _ = _restart()
    else:
        if end == "failed":
            _stop_after(
                monkeypatch, "write_backup_note", 3, OSError(28, "No space left")
            )
        assert _move(str(target))["result"] == end
    assert not _unfinished()
    if end == "done":
        assert _contents(root).keys() == before.keys() | {"zz"}
    else:
        assert _contents(folders.current_root()) == before
        assert _contents(root).keys() == {"zz"}


def test_a_stopped_move_removes_its_own_partial_and_no_other(target, monkeypatch):
    before = _library()
    root = Path(folders.root_for_folder(str(target)))
    _kill_during(monkeypatch, str(target), "_same_content", 0)
    folder = root / "1 - Alpha_ One"
    assert len(list(folder.glob(".*.partial"))) == 1
    others = [
        folder / f".{STAMP}.partial",
        folder / f".{STAMP}.0123456789abcdef.partial",
    ]
    for other in others:
        other.mkdir(exist_ok=True)
        _ = (other / "slot1.save").write_text("other", encoding="utf-8")
    _ = _restart()
    assert sorted(folder.iterdir()) == sorted(others)
    assert _contents(folders.current_root()) == before


def test_two_runners_and_a_mover_never_make_a_broken_backup(target, tmp_path):
    """Every backup has one timestamp, so every name collides."""
    _ = database.add_game("Alpha", "/games/alpha.sh")
    os.makedirs(folders.default_root())
    made: set[str] = set()
    errors: list[str] = []
    stop = threading.Event()

    def runner(number: int) -> None:
        saves = tmp_path / f"runner-{number}"
        (saves / "deep").mkdir(parents=True)
        count = 0
        while not stop.is_set() and count < 40:
            count += 1
            text = f"{number}-{count:03}" * 200
            for name in ("slot1.save", "deep/slot2.save", "slot3.save", "slot4.save"):
                _ = (saves / name).write_text(text, encoding="utf-8")
            while True:
                root = folders.current_root()
                try:
                    _ = backup_saves(str(saves), root, 1, None, now=NOW, title="Alpha")
                    failed = ""
                except game_saves.GameSavesError as exc:
                    failed = str(exc)
                if folders.current_root() != root:
                    continue
                if failed:
                    errors.append(failed)
                else:
                    made.add(text)
                break

    threads = [threading.Thread(target=runner, args=(number,)) for number in range(3)]
    for thread in threads:
        thread.start()
    mover = SaveBackupMover()
    for turn in range(8):
        status = _move("" if turn % 2 else str(target), mover)
        assert status["result"] == "done" or sys.platform == "win32", status
    stop.set()
    for thread in threads:
        thread.join(30)
    # Let the last move finish what the runners added meanwhile.
    _ = _restart()

    found: set[str] = set()
    for root in (folders.default_root(), folders.root_for_folder(str(target))):
        if not os.path.isdir(root):
            continue
        for source in list_sources(root):
            path = Path(root) / source.relative
            texts = {
                file.read_text(encoding="utf-8")
                for file in path.rglob("*")
                if file.is_file()
            }
            assert len([file for file in path.rglob("*") if file.is_file()]) == 4
            assert len(texts) == 1, f"{source.relative} is mixed"
            found |= texts
    assert made <= found
    # A folder that the mover removes at that moment fails cleanly; the next
    # exit or launch makes the backup. Windows also refuses files in use.
    if sys.platform != "win32":
        assert not [error for error in errors if "No such file" not in error]


# ── Backups that were set aside before their deletion ────────────────────


def _hidden(root: str | Path) -> list[Path]:
    return [
        path
        for path in Path(root).rglob(".*")
        if path.is_dir() and not path.name.endswith(".partial")
    ]


@pytest.mark.parametrize(
    ("name", "calls"),
    [
        # 6 copies, 2 names for each of 2 old backups, 1 name for the third.
        ("_rename", 6 + 2 * 2 + 1),
        # Both names, and no file deleted yet: its note proves it is complete.
        ("_delete_tree", 2),
    ],
)
def test_a_backup_set_aside_comes_back_when_its_copy_is_lost(
    target, tmp_path, monkeypatch, name, calls
):
    before = _library()
    # Stopped between the rename and the delete of the third old backup.
    _kill_during(monkeypatch, str(target), name, calls)
    assert len(_hidden(folders.default_root())) == 1
    # The new drive dies; the user goes back to the default folder.
    (target / folders.SUBFOLDER).rename(tmp_path / "dead")
    left_before = 6 - 2
    assert _move("", without_moving=True)["result"] == "done"
    listed = _contents(folders.default_root())
    assert len(listed) == left_before
    assert read_backup_reason(os.path.join(folders.default_root(), "2"), STAMP) == {
        "kind": "session",
        "version": "0.9",
    }

    # And on to another folder: nothing may be deleted without a copy there.
    other = tmp_path / "other"
    other.mkdir()
    assert _move(str(other))["result"] == "done"
    assert _contents(folders.current_root()).keys() == listed.keys()
    assert not _unfinished()
    assert listed.keys() <= before.keys()


def test_an_older_note_stays_valid_when_a_backup_comes_back(
    target, tmp_path, monkeypatch
):
    """Notes of wLib 2.0 name only the folder's identity, which a rename changes."""
    _ = _library()
    folder = Path(folders.default_root()) / "2"
    note = folder / f".{STAMP}.info.json"
    values = json.loads(note.read_text(encoding="utf-8"))
    del values["files"]
    _ = note.write_text(json.dumps(values), encoding="utf-8")
    reason = read_backup_reason(str(folder), STAMP)
    assert reason["kind"] == "session"
    _kill_during(monkeypatch, str(target), "_rename", 6 + 2 * 3 + 1)
    assert [path.parent.name for path in _hidden(folders.default_root())] == ["2"]
    (target / folders.SUBFOLDER).rename(tmp_path / "dead")
    assert _move("", without_moving=True)["result"] == "done"
    assert read_backup_reason(str(folder), STAMP) == reason


def _stop_in_delete(monkeypatch, target: Path, number: int) -> None:
    """The process dies after the first deleted file of backup `number`."""
    left = [number]
    real = save_backup_move._delete_tree

    def half_delete(path: str) -> bool:
        left[0] -= 1
        if left[0] >= 0:
            return real(path)
        os.remove(os.path.join(path, "slot1.save"))
        raise Killed

    with monkeypatch.context() as patch:
        patch.setattr(save_backup_move, "_delete_tree", half_delete)
        mover = SaveBackupMover()
        assert mover.reserve()
        with pytest.raises(Killed):
            mover._change_folder(str(target), False)


@pytest.mark.parametrize("identity", ["changes", "stays"])
def test_a_half_deleted_backup_is_never_listed_and_never_destroyed(
    target, tmp_path, monkeypatch, identity
):
    if identity == "stays":
        # Windows: the ctime is the creation time, so a rename or a deleted
        # file does not change the folder's identity.
        monkeypatch.setattr(
            game_saves,
            "backup_identity",
            lambda path: [1, os.stat(path, follow_symlinks=False).st_ino, 0],
        )
    _ = _library()
    _stop_in_delete(monkeypatch, target, 2)
    (target / folders.SUBFOLDER).rename(tmp_path / "dead")
    assert _move("", without_moving=True)["result"] == "done"
    # Complete ones are back; the half one is not among them.
    listed = _contents(folders.default_root())
    assert len(listed) == 3

    def rest() -> list[str]:
        return [
            file.read_text(encoding="utf-8")
            for folder in _hidden(folders.default_root())
            for file in folder.rglob("*.save")
        ]

    half = rest()
    assert len(half) == 1 and half[0] not in listed
    other = tmp_path / "other"
    other.mkdir()
    assert _move(str(other))["result"] == "done"
    assert _contents(folders.current_root()).keys() == listed.keys()
    # Its only files are still on the disk, for the user.
    assert rest() == half


def test_a_half_deleted_backup_goes_when_its_copy_is_there(target, monkeypatch):
    before = _library()
    _stop_in_delete(monkeypatch, target, 2)
    _ = _restart()
    assert _contents(folders.current_root()).keys() == before.keys()
    assert not os.path.exists(os.path.join(folders.default_root(), "2"))
    assert _hidden(folders.default_root()) == []


def test_a_stop_of_the_move_posts_one_event(api, target, monkeypatch, posted_events):
    from unittest.mock import MagicMock

    api.window = MagicMock()
    _ = _library()

    def events() -> list[object]:
        return [
            detail for name, detail in posted_events if name == "wlib-save-backup-move"
        ]

    def move(folder: str) -> dict[str, object]:
        assert api.start_save_backup_move(folder)["success"] is True
        assert api._save_backup_mover.wait_idle(20)
        assert api._save_backup_mover._thread is not None
        api._save_backup_mover._thread.join(20)
        return api.get_save_backup_move_status()

    with monkeypatch.context() as patch:
        usage = shutil.disk_usage(target)
        patch.setattr(shutil, "disk_usage", lambda _path: usage._replace(free=5))
        status = move(str(target))
    assert (status["result"], status["number"]) == ("failed", 1)
    assert events() == [
        {
            "number": 1,
            "result": "failed",
            "error": status["error"],
            "pending": False,
            "folder": str(target),
        }
    ]
    assert "Not enough free space" in str(status["error"])
    # The Settings page can say which folder it was, also later.
    assert status["wanted"] == str(target)

    status = move(str(target))
    assert (status["result"], status["number"]) == ("done", 2)
    assert len(events()) == 2


def test_the_recovery_at_the_start_posts_no_event(target, monkeypatch):
    _ = _library()
    _kill_during(monkeypatch, str(target), "write_backup_note", 2)
    ended: list[object] = []
    mover = SaveBackupMover(on_end=ended.append)
    assert mover.reserve("recovering")
    mover.recover()
    assert mover.wait_idle(20)
    assert ended == []
    assert mover.status()["number"] == 0


# ── A move while an earlier one waits for its drive ──────────────────────


def _waiting_move(target, tmp_path, monkeypatch) -> tuple[dict[str, str], Path, Path]:
    """All backups are in the default folder; old ones wait on an absent drive."""
    before = _library()
    assert _move(str(target))["result"] == "done"
    _kill_during(monkeypatch, "", "_delete_tree", 2)
    away = tmp_path / "away"
    (target / folders.SUBFOLDER).rename(away)
    third = tmp_path / "third"
    third.mkdir()
    return before, away, third


@pytest.mark.parametrize("end", ["no space", "cancelled", "killed"])
def test_a_new_move_that_does_not_happen_keeps_the_earlier_one(
    target, tmp_path, monkeypatch, end
):
    before, away, third = _waiting_move(target, tmp_path, monkeypatch)
    if end == "killed":
        _kill_during(monkeypatch, str(third), "write_backup_note", 4)
    else:
        with monkeypatch.context() as patch:
            mover = SaveBackupMover()
            if end == "no space":
                usage = shutil.disk_usage(third)
                patch.setattr(
                    shutil, "disk_usage", lambda _path: usage._replace(free=5)
                )
            else:
                real = BackupMove.copy

                def copy(self, source):
                    result = real(self, source)
                    _ = mover.cancel()
                    return result

                patch.setattr(BackupMove, "copy", copy)
            result = _move(str(third), mover)["result"]
            assert result == ("failed" if end == "no space" else "cancelled")
    _ = _restart()
    assert _contents(folders.default_root()).keys() == before.keys()
    assert list(third.iterdir()) == []
    assert _unfinished()

    # The drive is back: the first move ends.
    away.rename(target / folders.SUBFOLDER)
    _ = _restart()
    assert not _unfinished()
    assert list(target.iterdir()) == []
    assert _contents(folders.default_root()).keys() == before.keys()


def test_a_new_move_that_succeeds_still_finishes_the_earlier_one(
    target, tmp_path, monkeypatch
):
    before, away, third = _waiting_move(target, tmp_path, monkeypatch)
    # A backup that only the absent drive has.
    root = away / folders.device_folder_name()
    late = Path(_first_backup(root))
    shutil.copytree(late, late.with_name("2026-12-05_00-00-00"))
    for file in late.with_name("2026-12-05_00-00-00").rglob("*.save"):
        _ = file.write_text("late", encoding="utf-8")
        os.utime(file, (OLD_TIME, OLD_TIME))

    status = _move(str(third))
    assert (status["result"], status["pending"]) == ("done", True)
    assert _contents(folders.current_root()).keys() == before.keys()
    away.rename(target / folders.SUBFOLDER)
    _ = _restart()
    assert not _unfinished()
    assert _contents(folders.current_root()).keys() == before.keys() | {"late"}
    assert [path for path in target.rglob("*") if path.is_file()] == []


def _first_backup(root: Path) -> str:
    return next(
        str(path)
        for path in sorted(root.glob("*/*"))
        if path.is_dir()
        and not path.name.startswith(".")
        and path.parent.name != "removed"
    )


def test_a_move_back_to_the_waiting_folder_ends_the_earlier_one(
    target, tmp_path, monkeypatch
):
    before, away, _third = _waiting_move(target, tmp_path, monkeypatch)
    away.rename(target / folders.SUBFOLDER)
    assert _move(str(target))["result"] == "done"
    assert not _unfinished()
    assert _contents(folders.current_root()).keys() == before.keys()
    assert list_sources(folders.default_root()) == []

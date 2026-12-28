# SPDX-License-Identifier: GPL-3.0-or-later
"""The bridge of Settings, "Data folder"."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path

import pytest

from core import data_folder as df
from core import data_folder_check as check
from core import data_folder_move as mv
from core import data_folder_start as start
from core import database, i18n
from core.api import Api
from core.api_mixins import data_folder as mixin
from core.game_mods import CHANGES_FILE
from core.instance_lock import DATA_USE_LOCK_FILE, lock_file
from core.messages import msg
from tests.data_folder_helpers import library_games, make_library


@pytest.fixture
def base(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The library of the test is in the default folder; no override is set."""
    folder = tmp_path / "default" / "wLib"
    folder.mkdir(parents=True)
    monkeypatch.delenv("WLIB_DATA_DIR")
    monkeypatch.setenv("WLIB_DEFAULT_DATA_DIR", str(folder))
    monkeypatch.setattr(database, "DATA_DIR", str(folder))
    monkeypatch.setattr(database, "DB_PATH", str(folder / "wlib.db"))
    monkeypatch.setattr(check, "is_memory_folder", lambda _path: False)
    monkeypatch.setattr(start, "_runner_lock", None)
    df.forget_choices()
    database.init_db()
    yield folder
    df.forget_choices()


class Spawned(list[list[str]]):
    closed: int = 0


@pytest.fixture
def api(base: Path, monkeypatch: pytest.MonkeyPatch) -> Api:
    found = Api()
    calls = Spawned()

    def spawn(command: list[str]) -> int:
        calls.append(command)
        return 1

    monkeypatch.setattr(found, "_app_update_spawn", spawn)
    monkeypatch.setattr(found, "_app_update_close_window", lambda: None)
    monkeypatch.setattr(found, "spawned", calls, raising=False)
    return found


def spawned(api: Api) -> Spawned:
    return api.spawned  # type: ignore[attr-defined]


def test_a_confirmed_move_stores_the_record_and_restarts(
    api: Api, base: Path, tmp_path: Path
) -> None:
    shown = api.get_data_folder()
    assert shown["path"] == shown["default_path"] == str(base)
    assert (shown["is_default"], shown["override"], shown["result"]) == (
        True,
        False,
        "",
    )
    drive = tmp_path / "drive"
    drive.mkdir()
    _ = (drive / "photo.jpg").write_text("x")
    plan = api.plan_data_folder_change(str(drive))
    target = str(drive / "wLib")
    assert plan["success"] and plan["action"] == "move" and plan["target"] == target
    assert isinstance(plan["bytes"], int) and plan["bytes"] > 0
    # Nothing is changed by the question.
    assert not (base / df.RECORD_FILE).exists() and not Path(target).exists()

    wrong = api.start_data_folder_change(str(drive), "move", str(drive))
    assert wrong["error_code"] == "changed" and not spawned(api)
    assert not (base / df.RECORD_FILE).exists()

    assert api.start_data_folder_change(str(drive), "move", target) == {"success": True}
    record = df.read_record(str(base))
    assert record is not None
    assert (record.source, record.target, record.action, record.state) == (
        str(base),
        target,
        "move",
        "requested",
    )
    assert spawned(api) == [
        [sys.executable, str(Path(mixin.__file__).parents[2] / "main.py")]
        + ["--after-update", str(os.getpid())]
    ]
    # A second click does nothing.
    assert not api.start_data_folder_change(str(drive), "move", target)["success"]
    assert len(spawned(api)) == 1


def test_a_failed_restart_leaves_no_record(
    api: Api, base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_command: list[str]) -> int:
        raise OSError("no exec")

    monkeypatch.setattr(api, "_app_update_spawn", fail)
    drive = tmp_path / "drive"
    drive.mkdir()
    result = api.start_data_folder_change(str(drive), "move", str(drive))
    assert "no exec" in str(result["error"])
    assert not (base / df.RECORD_FILE).exists()


def test_the_override_is_read_only(
    api: Api, base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "mine"))
    shown = api.get_data_folder()
    assert shown["override"] is True and shown["path"] == str(tmp_path / "mine")
    for result in (
        api.plan_data_folder_change(str(tmp_path)),
        api.start_data_folder_change(str(tmp_path), "move", str(tmp_path)),
    ):
        assert result["error_code"] == "override"


@pytest.mark.parametrize("bad", [5, None, [], "relative", "a\0b"])
def test_untrusted_paths(api: Api, base: Path, bad: object) -> None:
    result = api.plan_data_folder_change(bad)
    # No path is the default folder, which is in use.
    if bad is None:
        assert result["success"] is False or result["action"] == "same"
    else:
        assert result["success"] is False and result["error"]
    assert not api.start_data_folder_change(bad, bad, bad)["success"]


def test_a_network_folder(
    api: Api, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(check, "is_network_folder", lambda _path: True)
    result = api.plan_data_folder_change(str(tmp_path))
    assert result["error_code"] == "network_folder"


def test_folders_of_games_and_backups_are_refused(
    api: Api, base: Path, tmp_path: Path
) -> None:
    library, backups = tmp_path / "Games", tmp_path / "Backups"
    loose = tmp_path / "Elsewhere" / "My Game"
    for folder in (library / "x", backups / "x", loose / "www"):
        folder.mkdir(parents=True)
    _ = (loose / "Game.exe").write_text("x")
    database.update_setting("library_folder", str(library))
    database.update_setting("save_backup_folder", str(backups))
    _ = database.add_game("My Game", str(loose / "Game.exe"))
    for folder, word in (
        (library / "x", str(library)),
        (backups / "x", str(backups)),
        (loose / "www", "My Game"),
    ):
        result = api.plan_data_folder_change(str(folder))
        assert not result["success"] and word in str(result["error"]), result


def _set(name: str, value: object) -> Callable[[Api], None]:
    return lambda api: setattr(api, name, value)


def _update(name: str, **values: object) -> Callable[[Api], None]:
    return lambda api: getattr(api, name).update(values)


def _staged(api: Api) -> None:
    path = api._app_update_paths().pending  # pyright: ignore[reportPrivateUsage]
    _ = Path(path).write_text("{}")


def _mod_change(_api: Api) -> None:
    _ = Path(database.DATA_DIR, CHANGES_FILE).write_text("{}")


@pytest.mark.parametrize(
    ("make_busy", "word"),
    [
        (lambda api: setattr(api, "get_running_games", lambda: [1]), "game is running"),
        (_set("_library_imports_running", 1), "import"),
        (_set("_removing", {1}), "game files"),
        (_update("_archive_install_status", running=True), "game files"),
        (_set("_mod_jobs", {1: object()}), "game files"),
        (_update("_deps_install_status", running=True), "installing"),
        (_update("_proton_download_status", running=True), "installing"),
        (_update("_rpgm_runner_install_status", running=True), "installing"),
        (_mod_change, "mod change"),
        (_update("_app_update_status", state="downloading"), "update"),
        (_update("_app_update_status", state="ready"), "Restart wLib"),
        (_staged, "Restart wLib"),
    ],
)
def test_running_work_refuses_a_move(
    api: Api, base: Path, tmp_path: Path, make_busy: Callable[[Api], None], word: str
) -> None:
    drive = tmp_path / "drive"
    drive.mkdir()
    make_busy(api)
    result = api.start_data_folder_change(str(drive), "move", str(drive))
    assert result["error_code"] == "busy" and word in str(result["error"]), result
    assert not spawned(api) and not (base / df.RECORD_FILE).exists()
    assert list(drive.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="the Steam runner is Linux only")
def test_a_game_from_steam_refuses_a_move(api: Api, base: Path, tmp_path: Path) -> None:
    drive = tmp_path / "drive"
    drive.mkdir()
    code = (
        "import sys, time\n"
        "from core.instance_lock import lock_file\n"
        "lock = lock_file(sys.argv[1], shared=True)\n"
        "print(bool(lock), flush=True)\n"
        "time.sleep(60)\n"
    )
    runner = subprocess.Popen(
        [sys.executable, "-c", code, str(base / DATA_USE_LOCK_FILE)],
        cwd=Path(__file__).resolve().parents[1],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert runner.stdout is not None
        assert runner.stdout.readline().strip() == "True"
        result = api.start_data_folder_change(str(drive), "move", str(drive))
        assert result["error_code"] == "busy"
        assert "started from Steam is running" in str(result["error"])
    finally:
        runner.kill()
        _ = runner.communicate(timeout=30)
    assert api.start_data_folder_change(str(drive), "move", str(drive))["success"]
    # The check itself holds no lock.
    lock = lock_file(str(base / DATA_USE_LOCK_FILE))
    assert lock is not None
    lock.close()


def test_the_result_shows_until_the_user_read_it(
    api: Api,
    base: Path,
    tmp_path: Path,
    posted_events: list[tuple[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "drive" / "wLib"
    target.parent.mkdir()
    record = df.MoveRecord(str(base), str(target))
    df.write_record(str(base), record)
    start.perform_move(str(base), mv.DataMove(str(base), record))
    shown = api.get_data_folder()
    assert (shown["result"], shown["path"]) == ("done", str(target))
    assert not shown["is_default"]
    assert (base / "wlib.db").exists()

    # The next start reads its paths again.
    monkeypatch.setattr(database, "DATA_DIR", str(target))
    monkeypatch.setattr(database, "DB_PATH", str(target / "wlib.db"))
    api.window = object()  # type: ignore[assignment]
    api.finish_data_folder_move_on_start()
    for thread in threading.enumerate():
        if thread.name == "wlib-data-folder":
            thread.join(30)
    assert not (base / "wlib.db").exists() and (target / "wlib.db").is_file()
    name, detail = posted_events[-1]
    assert name == "wlib-data-folder" and isinstance(detail, dict)
    assert (detail["result"], detail["left"]) == ("done", [])
    assert api.get_data_folder()["result"] == "done"
    assert api.acknowledge_data_folder_result() == {"success": True}
    assert api.get_data_folder()["result"] == ""
    assert df.read_record(str(base)) is None

    # And back.
    plan = api.plan_data_folder_change("")
    assert (plan["action"], plan["target"]) == ("move", str(base))
    assert api.start_data_folder_change("", "move", str(base))["success"]
    record = df.read_record(str(base))
    assert record is not None and record.source_created


def test_an_existing_library_is_offered(api: Api, base: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    make_library(other, 3)
    plan = api.plan_data_folder_change(str(other))
    assert (plan["action"], plan["target"]) == ("use", str(other))
    # Asked to copy, told that a library is there: ask again.
    result = api.start_data_folder_change(str(other), "move", str(other))
    assert result["error_code"] == "changed"
    assert api.start_data_folder_change(str(other), "use", str(other))["success"]
    record = df.read_record(str(base))
    assert record is not None and record.action == "use"
    assert library_games(other) == 3


def test_a_move_that_gave_up_waiting_can_be_tried_again(
    api: Api, base: Path, tmp_path: Path
) -> None:
    """The old wLib did not close in time, so the new process stored a failure."""
    target = str(tmp_path / "new")
    os.mkdir(target)
    assert api.start_data_folder_change(target, "move", target)["success"] is True
    again = api.start_data_folder_change(target, "move", target)
    assert again["error"] == "wLib is about to restart."
    record = df.read_record(str(base))
    assert record is not None and record.device == df.drive_of(target)
    mv.end_record(str(base), record, "failed", "Another wLib still uses it.")
    assert api.start_data_folder_change(target, "move", target)["success"] is True


@pytest.mark.skipif(sys.platform == "win32", reason="links and programs")
@pytest.mark.parametrize("probe", ["can_hold_links", "can_run_programs"])
def test_a_new_library_needs_a_drive_for_prefixes_and_programs(
    base: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, probe: str
) -> None:
    folder = tmp_path / "new"
    folder.mkdir()
    plan = check.validate_data_folder(str(folder), base=str(base), current="")
    assert plan.action == "new"
    monkeypatch.setattr(check, probe, lambda _path: False)
    with pytest.raises(check.FolderRefused):
        _ = check.validate_data_folder(str(folder), base=str(base), current="")
    # A library that is there already opens: refusing it would hide it.
    make_library(folder)
    plan = check.validate_data_folder(str(folder), base=str(base), current="")
    assert plan.action == "use"


def test_the_move_gets_the_language_of_the_window(
    api: Api,
    base: Path,
    tmp_path: Path,
    in_language: Callable[..., object],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ = in_language("tr", {"window.data_folder.copying": "Kopyalanıyor…"})
    drive = tmp_path / "drive"
    drive.mkdir()
    target = str(drive)
    assert api.start_data_folder_change(target, "move", target)["success"]
    record = df.read_record(str(base))
    assert record is not None and record.language == "tr"

    # The step at the start has no settings, and the computer is English.
    used: list[str] = []
    monkeypatch.setattr(
        start, "_handle_record", lambda *_args: used.append(i18n.language())
    )
    start.run([])
    assert (used, i18n.language()) == (["tr"], "en")


def test_a_failed_move_keeps_its_reason_in_every_language(
    base: Path, tmp_path: Path, in_language: Callable[..., Callable[[str], str]]
) -> None:
    reason = msg("window.data_folder.another_wlib_uses", folder="/data")
    record = df.MoveRecord(str(base), str(tmp_path / "new"), error=reason)
    df.write_record(str(base), record)
    shown = in_language("tr", {"window.data_folder.another_wlib_uses": "{{folder}}!"})
    saved = df.read_record(str(base))
    assert saved is not None and saved.error == "Another wLib uses /data."
    assert shown(saved.error) == "/data!"

    # An older wLib knows neither key.
    path = base / df.RECORD_FILE
    data = json.loads(path.read_text("utf-8"))
    del data["error_message"], data["language"]
    _ = path.write_text(json.dumps(data), "utf-8")
    saved = df.read_record(str(base))
    assert saved is not None and saved.language == ""
    assert shown(saved.error) == "Another wLib uses /data."

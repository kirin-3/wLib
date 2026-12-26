# SPDX-License-Identifier: GPL-3.0-or-later
"""What counts as running work (core/running_work.py)."""

import threading
import time

import pytest

from core import database, game_launch, ui_events
from core.api import Api
from core.downloads.queue import RUNNING, QueueJob
from core.game_files import MoveJob, MoveOutcome, MoveQueue
from core.running_work import file_jobs, running_work, work_payload


@pytest.fixture
def api():
    database.init_db()
    database.update_setting(database.AUTO_BACKUP_SAVES_SETTING, "true")
    return Api()


@pytest.fixture
def game(api, tmp_path):
    exe = tmp_path / "game.sh"
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    result = api.add_game("Alpha", str(exe), "", "1.0")
    assert result["success"], result
    return database.get_all_games()[0]["id"], str(exe)


def kinds(api):
    return [(item.kind, item.job, item.count) for item in running_work(api)]


def test_no_work(api):
    assert running_work(api) == []
    assert not file_jobs(api)


def test_downloads(api):
    job = QueueJob(id="a", kind="host", game_id=1, title="Alpha", state=RUNNING)
    api._download_queue._jobs["a"] = job
    work = running_work(api)
    assert kinds(api) == [("download", "", 1)]
    assert work_payload(work)[0]["titles"] == ["Alpha"]
    assert work_payload(work)[0]["restarts"] == 0
    job.can_continue = False
    assert work_payload(running_work(api))[0]["restarts"] == 1


@pytest.mark.parametrize(
    ("holder", "job"),
    [
        ("_uninstalling", "uninstall"),
        ("_removing", "uninstall"),
        ("_web_media_jobs", "tool"),
        ("_mod_jobs", "tool"),
        ("_tool_status", "tool"),
        ("_saves_busy", "saves"),
        ("_auto_backups", "saves"),
    ],
)
def test_file_jobs(api, game, holder, job):
    running = getattr(api, holder)
    if isinstance(running, set):
        running.add(game[0])
    else:
        running[game[0]] = {"running": True}
    assert kinds(api) == [("files", job, 1)]
    assert work_payload(running_work(api)) == [
        {"kind": "files", "job": job, "count": 1, "titles": ["Alpha"], "restarts": 0}
    ]
    assert api._app_update_busy()[0] == "files"
    running.clear()
    assert running_work(api) == []


def test_install_with_and_without_a_game(api, game):
    api._archive_install_status = {"running": True}
    assert work_payload(running_work(api)) == [
        {"kind": "files", "job": "install", "count": 1, "titles": [], "restarts": 0}
    ]
    api._archive_install_game_id = game[0]
    assert work_payload(running_work(api))[0]["titles"] == ["Alpha"]


def test_import_and_page_work(api):
    with api._library_import_running():
        assert kinds(api) == [("import", "", 1)]
    ui_events.set_ui_busy(True)
    assert kinds(api) == [("ui", "", 1)]


def test_moves_keep_their_summary_for_the_page(api):
    go = threading.Event()

    def move(*_args):
        assert go.wait(10)
        return MoveOutcome("moved")

    moves = MoveQueue(move)
    api._move_queue = moves
    moves.enqueue([MoveJob(1, "Alpha", ""), MoveJob(2, "Beta", "")])
    assert kinds(api) == [("files", "move", 2)]
    go.set()
    deadline = time.monotonic() + 10
    while running_work(api) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert api._app_update_busy() == ("", "")
    summary = moves.status()["summary"]
    assert isinstance(summary, dict) and summary["moved"] == 2


def test_copies_of_an_import_are_their_own_job(api, game):
    go = threading.Event()

    def run(*_args):
        assert go.wait(10)
        return MoveOutcome("cancelled")

    moves = MoveQueue(run)
    api._move_queue = moves
    moves.enqueue(
        [
            MoveJob(game[0], "/library", keep_source=True, source_root="/old/Alpha"),
            MoveJob(99, "/library"),
        ]
    )
    assert kinds(api) == [("files", "move", 1), ("files", "copy", 1)]
    assert work_payload(running_work(api))[1]["titles"] == ["Alpha"]
    assert api._app_update_busy()[0] == "files"
    go.set()
    deadline = time.monotonic() + 10
    while running_work(api) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert running_work(api) == []


def test_games_of_a_steam_shortcut_do_not_count(api, monkeypatch):
    monkeypatch.setattr(api, "get_running_games", lambda: [7])
    assert running_work(api) == []


def _fake_launch(api, monkeypatch, result):
    callbacks = []

    def launch(*_args, **kwargs):
        callbacks.append(kwargs["on_exit_callback"])
        return result

    monkeypatch.setattr(api.launcher, "launch", launch)
    return callbacks


def test_a_game_counts_until_its_automatic_backup_ended(api, game, monkeypatch):
    game_id, exe = game
    backing_up, finish = threading.Event(), threading.Event()

    def back_up(*_args, **_kwargs):
        backing_up.set()
        assert finish.wait(10)
        return True

    monkeypatch.setattr(game_launch, "_back_up_session", back_up)
    callbacks = _fake_launch(api, monkeypatch, {"success": True})
    assert api.launch_game(game_id, exe)["success"]
    assert kinds(api) == [("game", "", 1)]
    assert work_payload(running_work(api))[0]["titles"] == ["Alpha"]
    callbacks[0](5, True)
    assert backing_up.wait(10)
    assert api.launcher.get_running_games() == []
    assert kinds(api) == [("game", "", 1)]
    finish.set()
    deadline = time.monotonic() + 10
    while running_work(api) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert running_work(api) == []


def test_a_refused_second_launch_does_not_end_the_first(api, game, monkeypatch):
    game_id, exe = game
    _ = _fake_launch(api, monkeypatch, {"success": True})
    assert api.launch_game(game_id, exe)["success"]
    monkeypatch.setattr(
        api.launcher, "launch", lambda *a, **k: {"success": False, "error": "no"}
    )
    assert not api.launch_game(game_id, exe)["success"]
    assert kinds(api) == [("game", "", 1)]


@pytest.mark.parametrize(
    "result",
    [{"success": False, "error": "no"}, {"success": True, "tracks_playtime": False}],
)
def test_a_launch_without_a_tracked_game_does_not_count(api, game, monkeypatch, result):
    _ = _fake_launch(api, monkeypatch, result)
    _ = api.launch_game(*game)
    assert running_work(api) == []

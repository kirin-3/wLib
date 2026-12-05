# SPDX-License-Identifier: GPL-3.0-or-later
"""Mod downloads in the queue: beside game downloads, unique by build."""

import pytest

from core.database import init_db
from core.downloads.queue import (
    ATTENTION,
    PHASE_DONE,
    READY,
    DownloadQueue,
    QueueError,
    WorkerState,
)
from tests.test_download_queue import Clock, FakeWorker


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def worker():
    return FakeWorker()


def _queue(worker, clock, *workers):
    init_db()
    return DownloadQueue(
        [worker, *workers], run_thread=False, clock=clock, free_space=lambda: 10**12
    )


def _mod(label, **extra):
    return {
        "purpose": "mod",
        "site": "f95",
        "label": label,
        "host": "pixeldrain",
        **extra,
    }


GAME = {"site": "f95", "label": "Win/Linux", "host": "pixeldrain"}


def test_mod_download_beside_game_download(worker, clock):
    queue = _queue(worker, clock)
    game = queue.add("host", 1, "Wanted", "0.6", GAME)
    mod = queue.add("host", 1, "Wanted", "0.6", _mod("Uncensor patch"))
    assert {job.id for job in queue.jobs()} == {game.id, mod.id}
    # A game download is still one per game.
    with pytest.raises(QueueError, match="This game is already in the downloads"):
        _ = queue.add("host", 1, "Wanted", "0.6", GAME)


def test_game_download_after_a_mod_download(worker, clock):
    queue = _queue(worker, clock)
    _ = queue.add("host", 1, "Wanted", "0.6", _mod("Uncensor patch"))
    _ = queue.add("host", 1, "Wanted", "0.6", GAME)
    assert len(queue.jobs()) == 2


def test_two_mods_for_the_same_game(worker, clock):
    queue = _queue(worker, clock)
    _ = queue.add("host", 1, "Wanted", "0.6", _mod("Uncensor patch"))
    _ = queue.add("host", 1, "Wanted", "0.6", _mod("Walkthrough mod"))
    assert len(queue.jobs()) == 2


def test_same_mod_build_twice_is_refused(worker, clock):
    queue = _queue(worker, clock)
    _ = queue.add("host", 1, "Wanted", "0.6", _mod("Uncensor patch"))
    # Another mirror of the same build is the same mod.
    with pytest.raises(QueueError, match="This mod is already in the downloads"):
        _ = queue.add("host", 1, "Wanted", "0.6", _mod("Uncensor Patch", host="mega"))


def test_ready_mod_does_not_block_the_same_build(worker, clock):
    queue = _queue(worker, clock)
    first = queue.add("host", 1, "Wanted", "0.6", _mod("Uncensor patch"))
    queue.tick()
    worker.finish(first.id)
    queue.tick()
    assert queue.get(first.id).state == READY
    _ = queue.add("host", 1, "Wanted", "0.6", _mod("Uncensor patch"))


def test_replacing_needs_the_same_kind(worker, clock):
    queue = _queue(worker, clock)
    game = queue.add("host", 1, "Wanted", "0.6", GAME)
    with pytest.raises(QueueError, match="not the same kind"):
        _ = queue.add(
            "host", 1, "Wanted", "0.6", _mod("Uncensor patch"), replaces=game.id
        )


def test_mod_job_survives_a_restart_with_its_purpose(worker, clock):
    queue = _queue(worker, clock)
    job = queue.add("host", 1, "Wanted", "0.6", _mod("Uncensor patch"))
    restored = _queue(FakeWorker(), clock)
    restored.load()
    saved = restored.get(job.id)
    assert saved is not None
    assert saved.source["purpose"] == "mod"
    assert saved.source["label"] == "Uncensor patch"
    assert saved.version == "0.6"
    payload = restored.status()["jobs"][0]
    assert payload["source"]["purpose"] == "mod"


def _ready_row(queue, browser, source):
    row = queue.add("browser", 1, "Wanted", "0.6", source)
    browser.states[row.id] = WorkerState(PHASE_DONE, details={"archive_path": "u.zip"})
    _ = queue.refresh_browser_rows({row.id: {**row.source, "found_path": "u.zip"}})
    assert row.state == READY
    return row


def test_ready_mod_row_stays_while_the_game_updates(worker, clock):
    browser = FakeWorker("browser")
    queue = _queue(worker, clock, browser)
    mod_row = _ready_row(queue, browser, _mod("Uncensor patch"))
    _ = queue.add("host", 1, "Wanted", "0.7", GAME)
    # Its file is gone: the mod row waits again instead of being removed.
    browser.states[mod_row.id] = WorkerState(ATTENTION)
    source = {
        key: value for key, value in mod_row.source.items() if key != "found_path"
    }
    _ = queue.refresh_browser_rows({mod_row.id: source})
    assert queue.get(mod_row.id) is not None


def test_ready_game_row_still_gives_way_to_a_game_download(worker, clock):
    browser = FakeWorker("browser")
    queue = _queue(worker, clock, browser)
    game_row = _ready_row(queue, browser, {"site": "f95", "label": "Win"})
    _ = queue.add("host", 1, "Wanted", "0.7", GAME)
    source = {
        key: value for key, value in game_row.source.items() if key != "found_path"
    }
    _ = queue.refresh_browser_rows({game_row.id: source})
    assert queue.get(game_row.id) is None


def test_waiting_mod_row_counts_as_its_build(worker, clock):
    browser = FakeWorker("browser")
    queue = _queue(worker, clock, browser)
    _ = queue.add("browser", 1, "Wanted", "0.6", _mod("Walkthrough Mod"))
    with pytest.raises(QueueError, match="This mod is already in the downloads"):
        _ = queue.add("host", 1, "Wanted", "0.6", _mod("Walkthrough Mod"))
    _ = queue.add("host", 1, "Wanted", "0.6", GAME)


def test_ready_mod_row_gives_way_to_the_same_build(worker, clock):
    browser = FakeWorker("browser")
    queue = _queue(worker, clock, browser)
    old_row = _ready_row(queue, browser, _mod("Cheat mod"))
    # A newer download of the same build while the old one is ready.
    _ = queue.add("host", 1, "Wanted", "0.7", _mod("Cheat mod"))
    other = queue.add("host", 1, "Wanted", "0.7", _mod("Walkthrough mod"))
    browser.states[old_row.id] = WorkerState(ATTENTION)
    source = {
        key: value for key, value in old_row.source.items() if key != "found_path"
    }
    _ = queue.refresh_browser_rows({old_row.id: source})
    # The old row goes; another build's download does not count.
    assert queue.get(old_row.id) is None
    assert queue.get(other.id) is not None


def test_ready_mod_row_waits_again_beside_another_build(worker, clock):
    browser = FakeWorker("browser")
    queue = _queue(worker, clock, browser)
    old_row = _ready_row(queue, browser, _mod("Cheat mod"))
    _ = queue.add("host", 1, "Wanted", "0.7", _mod("Walkthrough mod"))
    browser.states[old_row.id] = WorkerState(ATTENTION)
    source = {
        key: value for key, value in old_row.source.items() if key != "found_path"
    }
    _ = queue.refresh_browser_rows({old_row.id: source})
    assert queue.get(old_row.id).state == ATTENTION

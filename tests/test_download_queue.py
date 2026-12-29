# SPDX-License-Identifier: GPL-3.0-or-later
import threading
import time
from contextlib import closing

import pytest

from core.database import (
    get_connection,
    init_db,
    list_download_jobs,
    update_download_job,
    update_setting,
)
from core.downloads import queue_settings
from core.downloads.queue import (
    ATTENTION,
    HELD,
    PAUSED,
    PHASE_DONE,
    PHASE_FAILED,
    PHASE_IDLE,
    PHASE_NEEDS_USER,
    PHASE_PREPARED,
    PHASE_PREPARING,
    PHASE_RUNNING,
    PHASE_STOPPED,
    PREPARING,
    QUEUED,
    READY,
    RETRY_WAIT,
    RUNNING,
    DownloadQueue,
    QueueError,
    QueueJob,
    WorkerState,
)
from core.downloads.workers import BrowserWorker
from core.messages import msg


class FakeWorker:
    def __init__(self, kind="host"):
        self.kind = kind
        self.states: dict[str, WorkerState] = {}
        self.prepared: list[str] = []
        self.started: list[str] = []
        self.stopped: list[str] = []
        self.removed: list[str] = []
        self.forgotten: list[str] = []
        self.kept: list[bool] = []
        self.shares: list[tuple[int, bool]] = []
        self.cleaned: list[list[str]] = []
        self.cannot_continue: set[str] = set()
        self.alive: set[str] | None = None
        self.orphans: list[QueueJob] = []
        self.prepare_phase = PHASE_PREPARED

    def _state(self, job_id):
        return self.states.setdefault(job_id, WorkerState(PHASE_IDLE))

    def prepare(self, job, context):
        self.prepared.append(job.id)
        self._state(job.id).phase = self.prepare_phase

    def start(self, job):
        self.started.append(job.id)
        self._state(job.id).phase = PHASE_RUNNING

    def stop(self, job):
        self.stopped.append(job.id)
        self._state(job.id).phase = PHASE_STOPPED

    def remove(self, job, *, keep_partial=False):
        self.removed.append(job.id)
        self.kept.append(keep_partial)
        self._state(job.id).phase = PHASE_STOPPED

    def forget(self, job):
        self.forgotten.append(job.id)

    def snapshot(self, job):
        state = self._state(job.id)
        state.can_continue = job.id not in self.cannot_continue
        return state

    def restore(self, job):
        _ = self._state(job.id)
        return self.alive is None or job.id in self.alive

    def unclaimed(self, claimed):
        return [job for job in self.orphans if job.id not in claimed]

    def set_speed_share(self, kib, limited):
        self.shares.append((kib, limited))

    def cleanup(self, jobs):
        self.cleaned.append([job.id for job in jobs])

    # Test helpers
    def finish(self, job_id):
        self._state(job_id).phase = PHASE_DONE

    def fail(self, job_id, message):
        state = self._state(job_id)
        state.phase = PHASE_FAILED
        state.error = message


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def worker():
    return FakeWorker()


def make_queue(worker, clock, *workers, **kwargs):
    init_db()
    options = {"run_thread": False, "clock": clock, "free_space": lambda: 10**12}
    options.update(kwargs)
    return DownloadQueue([worker, *workers], **options)


def add(queue, game_id, kind="host", **kwargs):
    job = queue.add(
        kind, game_id, f"Game {game_id}", "1.0", {"host": "pixeldrain"}, **kwargs
    )
    queue.tick()
    return job.id


def states(queue):
    return [(job.id, job.state) for job in queue.jobs()]


def order(queue):
    return [job.id for job in queue.jobs()]


# --- 2.1 -------------------------------------------------------------------


def test_new_job_goes_to_the_end_and_is_prepared(worker, clock):
    queue = make_queue(worker, clock)
    first = add(queue, 1)
    torrent_worker = FakeWorker("torrent")
    queue = make_queue(worker, clock, torrent_worker)
    queue.load()
    second = add(queue, 2, kind="torrent")
    assert order(queue) == [first, second]
    assert torrent_worker.prepared == [second]
    assert [row["id"] for row in list_download_jobs()] == [first, second]


def test_add_marks_user_action_only_until_queue_reload(worker, clock):
    queue = make_queue(worker, clock)
    job_id = add(queue, 1)
    job = queue.get(job_id)
    assert job.user_action
    assert "user_action" not in job.row()
    assert "user_action" not in list_download_jobs()[0]

    restored = make_queue(FakeWorker(), clock)
    restored.load()
    assert not restored.get(job_id).user_action


@pytest.mark.parametrize("action", ["start_now", "resume", "retry"])
def test_explicit_queue_action_marks_job(worker, clock, action):
    queue = make_queue(worker, clock)
    job_id = add(queue, 1)
    if action == "retry":
        worker.fail(job_id, "link expired or removed")
        queue.tick()
    else:
        assert queue.pause(job_id)
    job = queue.get(job_id)
    job.user_action = False
    assert getattr(queue, action)(job_id)
    assert job.user_action


def test_continue_in_browser_gets_the_link_at_once_when_slots_are_full(worker, clock):
    queue = make_queue(worker, clock)
    a, b, c = (add(queue, game_id) for game_id in (1, 2, 3))
    worker.fail(a, "Continue in browser to get a new download link")
    queue.tick()
    job = queue.get(a)
    assert job.state == ATTENTION and job.error_code == "needs_browser"
    assert [queue.get(job_id).state for job_id in (b, c)] == [RUNNING, RUNNING]
    worker.prepared.clear()

    assert queue.retry(a)

    # Both slots stay busy, but the link is fetched now, not at the next free slot.
    assert [queue.get(job_id).state for job_id in (b, c)] == [RUNNING, RUNNING]
    assert worker.prepared == [a]
    assert job.state == PREPARING and job.previous_error == ""


def test_one_unfinished_job_per_game(worker, clock):
    queue = make_queue(worker, clock)
    job_id = add(queue, 1)
    with pytest.raises(QueueError, match="already in the downloads"):
        _ = queue.add("host", 1, "Game", "1.1", {})
    worker.finish(job_id)
    queue.tick()
    assert queue.get(job_id).state == READY
    # A finished download does not block a new one.
    _ = add(queue, 1)


def test_at_most_max_active_run(worker, clock):
    queue = make_queue(worker, clock)
    ids = [add(queue, game_id) for game_id in (1, 2, 3)]
    assert [queue.get(job_id).state for job_id in ids] == [RUNNING, RUNNING, QUEUED]
    assert worker.started == ids[:2]


def test_browser_row_waits_outside_transfer_controls(worker, clock, monkeypatch):
    from core.downloads import roots

    browser = FakeWorker("browser")
    browser.prepare_phase = PHASE_NEEDS_USER
    queue = make_queue(worker, clock, browser, run_thread=True)
    monkeypatch.setattr(roots, "is_available", lambda root: False)
    row = queue.add("browser", 3, "Wanted", "1.0", {})
    assert "staging_root" not in row.source
    assert (row.state, row.reason) == (ATTENTION, "browser_download")
    assert not queue.thread_alive()
    status = queue.status(include_history=True)["queue"]
    assert status["active"] == status["forecast"]["unknown"] == 0
    assert status["history"] == []
    assert queue.pause_all() == queue.resume_all() == 0
    assert not queue.pause(row.id) and not queue.resume(row.id)
    assert not queue.retry(row.id)
    with pytest.raises(QueueError, match="cannot start now"):
        queue.start_now(row.id)
    assert browser.started == browser.shares == []
    assert queue.in_use_roots() == set()
    queue.close()

    clock.now += 31 * 86400
    restored = make_queue(worker, clock, FakeWorker("browser"))
    restored.load()
    restored_row = restored.get(row.id)
    assert restored_row is not None
    assert (restored_row.state, restored_row.reason) == (ATTENTION, "browser_download")
    assert restored_row.source["opened_at"] == row.created_at


def test_browser_row_keeps_its_position_and_uses_no_slot(worker, clock):
    browser = FakeWorker("browser")
    queue = make_queue(worker, clock, browser)
    first = add(queue, 1)
    waiting = add(queue, 2, kind="browser")
    last = add(queue, 3)
    queue.reorder([waiting, last, first])
    assert order(queue) == [last, waiting, first]
    assert queue.status()["queue"]["active"] == 2
    assert queue.pause_all() == 2
    assert queue.get(waiting).state == ATTENTION
    assert browser.started == browser.stopped == []


def test_refresh_browser_rows_saves_ready_and_ask_states(worker, clock):
    import json

    browser = FakeWorker("browser")
    queue = make_queue(worker, clock, browser)
    ready = queue.add("browser", 1, "Wanted", "1.0", {})
    ask = queue.add("browser", 2, "Another", "1.0", {})
    browser.states[ready.id] = WorkerState(
        PHASE_DONE, details={"archive_path": "Wanted.zip", "browser_file": True}
    )
    browser.states[ask.id] = WorkerState(
        PHASE_NEEDS_USER, details={"stage": "ask", "candidate": "Mystery.zip"}
    )
    paths = queue.refresh_browser_rows(
        {
            ready.id: {**ready.source, "found_path": "Wanted.zip"},
            ask.id: {**ask.source, "asked_path": "Mystery.zip"},
        }
    )
    assert paths == {"Mystery.zip", "Wanted.zip"}
    assert ready.state == READY and ready.details["archive_path"] == "Wanted.zip"
    assert ask.state == ATTENTION and ask.details["stage"] == "ask"
    saved = {row["id"]: row for row in list_download_jobs()}
    assert saved[ready.id]["state"] == READY
    assert json.loads(saved[ready.id]["source"])["found_path"] == "Wanted.zip"
    assert json.loads(saved[ask.id]["source"])["asked_path"] == "Mystery.zip"


@pytest.mark.parametrize("action", ["remove", "forget_game", "installed"])
def test_removing_browser_row_keeps_archive(worker, clock, tmp_path, action):
    browser = BrowserWorker()
    queue = make_queue(worker, clock, browser)
    archive = tmp_path / "Wanted.zip"
    archive.write_bytes(b"user archive")
    row = queue.add("browser", 1, "Wanted", "1.0", {"archive_password": "example"})
    queue.refresh_browser_rows({row.id: {**row.source, "found_path": str(archive)}})
    assert row.state == READY

    if action == "remove":
        assert queue.remove(row.id)
    elif action == "forget_game":
        queue.forget_game(row.game_id)
    else:
        assert queue.installed(str(archive)) == [row.id]

    assert archive.read_bytes() == b"user archive"
    assert queue.get(row.id) is None
    assert list_download_jobs() == []


@pytest.mark.parametrize(
    ("source", "phase", "details", "error"),
    [
        (
            {},
            PHASE_NEEDS_USER,
            {"stage": "waiting_file", "detection_disabled": False},
            "",
        ),
        (
            {"asked_path": "TFoG.zip"},
            PHASE_NEEDS_USER,
            {"stage": "ask", "candidate": "TFoG.zip"},
            "",
        ),
        (
            {"found_path": "Wanted.zip", "found_size": 12},
            PHASE_DONE,
            {"archive_path": "Wanted.zip", "browser_file": True},
            "",
        ),
        ({"expired": True}, PHASE_FAILED, {}, "No file found after 7 days"),
    ],
)
def test_browser_worker_snapshot_restores_saved_source(
    clock, source, phase, details, error
):
    queue = make_queue(BrowserWorker(), clock)
    row = queue.add("browser", 1, "Wanted", "1.0", {})
    queue.refresh_browser_rows({row.id: {**row.source, **source}})

    worker = BrowserWorker()
    restored = make_queue(worker, clock)
    restored.load()
    saved = restored.get(row.id)
    assert saved is not None and saved.source == row.source
    assert (saved.state, saved.reason) == (row.state, row.reason)
    assert saved.details == details
    snapshot = worker.snapshot(saved)
    assert (snapshot.phase, snapshot.details, snapshot.error) == (phase, details, error)


def test_preparing_job_waits_for_preparation(worker, clock):
    worker.prepare_phase = PHASE_PREPARING
    queue = make_queue(worker, clock)
    job_id = add(queue, 1)
    assert queue.get(job_id).state == PREPARING and worker.started == []
    worker.states[job_id].phase = PHASE_NEEDS_USER
    queue.tick()
    job = queue.get(job_id)
    assert (job.state, job.reason) == (ATTENTION, "browser_check")
    worker.states[job_id].phase = PHASE_PREPARED
    queue.tick()
    assert queue.get(job_id).state == RUNNING


# --- 2.2 -------------------------------------------------------------------


def test_finished_job_frees_a_slot_for_the_first_waiting(worker, clock):
    queue = make_queue(worker, clock)
    a, b, c, d = (add(queue, game_id) for game_id in (1, 2, 3, 4))
    worker.finish(a)
    queue.tick()
    assert queue.get(a).state == READY
    assert queue.get(c).state == RUNNING and queue.get(d).state == QUEUED
    assert queue.get(b).state == RUNNING


def test_lowered_number_keeps_running_jobs(worker, clock):
    init_db()
    update_setting(queue_settings.MAX_ACTIVE_KEY, "3")
    queue = make_queue(worker, clock)
    ids = [add(queue, game_id) for game_id in (1, 2, 3, 4)]
    assert [queue.get(job_id).state for job_id in ids[:3]] == [RUNNING] * 3
    update_setting(queue_settings.MAX_ACTIVE_KEY, "1")
    queue.apply_settings()
    assert [queue.get(job_id).state for job_id in ids] == [
        RUNNING,
        RUNNING,
        RUNNING,
        QUEUED,
    ]
    assert worker.stopped == []
    worker.finish(ids[0])
    worker.finish(ids[1])
    queue.tick()
    # Still one running: nothing new starts.
    assert queue.get(ids[3]).state == QUEUED
    worker.finish(ids[2])
    queue.tick()
    assert queue.get(ids[3]).state == RUNNING


def test_raised_number_starts_waiting_jobs_at_once(worker, clock):
    queue = make_queue(worker, clock)
    ids = [add(queue, game_id) for game_id in (1, 2, 3, 4)]
    update_setting(queue_settings.MAX_ACTIVE_KEY, "4")
    queue.apply_settings()
    assert all(queue.get(job_id).state == RUNNING for job_id in ids)


# --- 2.3 -------------------------------------------------------------------


def test_reorder_and_move_to_top(worker, clock):
    init_db()
    update_setting(queue_settings.MAX_ACTIVE_KEY, "1")
    queue = make_queue(worker, clock)
    a, b, c, d = (add(queue, game_id) for game_id in (1, 2, 3, 4))
    assert queue.move_to_top(d)
    assert order(queue)[0] == d
    queue.reorder([c, b])
    assert order(queue) == [c, b, d, a]
    assert [row["id"] for row in list_download_jobs()] == [c, b, d, a]
    worker.finish(a)
    queue.tick()
    assert queue.get(c).state == RUNNING


def test_download_now_with_a_free_slot(worker, clock):
    init_db()
    update_setting(queue_settings.MAX_ACTIVE_KEY, "2")
    queue = make_queue(worker, clock)
    a = add(queue, 1)
    b = add(queue, 2)
    assert queue.pause(b)
    assert queue.start_now(b) == "started"
    assert queue.get(b).state == RUNNING and queue.get(a).state == RUNNING


def test_download_now_with_full_slots_yields_the_last_started(worker, clock):
    queue = make_queue(worker, clock)
    a = add(queue, 1)
    clock.now += 1
    b = add(queue, 2)
    c = add(queue, 3)
    d = add(queue, 4)
    assert queue.start_now(d) == "yielded"
    assert queue.get(b).state == QUEUED and worker.stopped == [b]
    assert queue.get(d).state == RUNNING and queue.get(a).state == RUNNING
    # The stopped job is the first waiting job.
    waiting = [job.id for job in queue.jobs() if job.state == QUEUED]
    assert waiting == [b, c]


def test_download_now_when_no_running_job_can_continue(worker, clock):
    init_db()
    update_setting(queue_settings.MAX_ACTIVE_KEY, "1")
    queue = make_queue(worker, clock)
    mega = add(queue, 1)
    worker.cannot_continue.add(mega)
    queue.tick()
    b = add(queue, 2)
    c = add(queue, 3)
    assert queue.start_now(c) == "first"
    assert queue.get(mega).state == RUNNING and worker.stopped == []
    waiting = [job.id for job in queue.jobs() if job.state == QUEUED]
    assert waiting == [c, b]


# --- 2.4 -------------------------------------------------------------------


def test_pause_frees_a_slot(worker, clock):
    queue = make_queue(worker, clock)
    a, b, c = (add(queue, game_id) for game_id in (1, 2, 3))
    assert queue.pause(a)
    assert queue.get(a).state == PAUSED and worker.stopped == [a]
    assert queue.get(c).state == RUNNING


def test_resume_waits_for_a_slot(worker, clock):
    queue = make_queue(worker, clock)
    a, b, c = (add(queue, game_id) for game_id in (1, 2, 3))
    assert queue.pause(a)
    assert queue.resume(a)
    assert queue.get(a).state == QUEUED
    worker.finish(b)
    queue.tick()
    assert queue.get(a).state == RUNNING


def test_pause_all_and_resume_all(worker, clock):
    queue = make_queue(worker, clock)
    ids = [add(queue, game_id) for game_id in (1, 2, 3, 4)]
    assert queue.pause_all() == 4
    queue.tick()
    assert all(queue.get(job_id).state == PAUSED for job_id in ids)
    assert not [job for job in queue.jobs() if job.state == RUNNING]
    assert queue.resume_all() == 4
    assert [queue.get(job_id).state for job_id in ids] == [
        RUNNING,
        RUNNING,
        QUEUED,
        QUEUED,
    ]


def test_pause_while_preparing_keeps_the_pause(worker, clock):
    worker.prepare_phase = PHASE_PREPARING
    queue = make_queue(worker, clock)
    job_id = add(queue, 1)
    assert queue.pause(job_id)
    worker.states[job_id].phase = PHASE_PREPARED
    queue.tick()
    assert queue.get(job_id).state == PAUSED and worker.started == []
    assert queue.resume(job_id)
    queue.tick()
    queue.tick()
    assert queue.get(job_id).state == RUNNING


# --- 2.5 -------------------------------------------------------------------


def test_queue_survives_a_restart(worker, clock):
    init_db()
    update_setting(queue_settings.MAX_ACTIVE_KEY, "1")
    queue = make_queue(worker, clock)
    a, b, c, d = (add(queue, game_id) for game_id in (1, 2, 3, 4))
    queue.reorder([a, d, c, b])
    assert queue.pause(c)
    assert queue.get(a).state == RUNNING
    before = order(queue)

    worker2 = FakeWorker()
    restored = make_queue(worker2, clock)
    restored.load()
    assert order(restored) == before
    assert restored.get(a).state == RUNNING and worker2.started == [a]
    assert restored.get(c).state == PAUSED
    assert restored.get(d).state == QUEUED and restored.get(b).state == QUEUED


_NO_SPACE = "downloads.message.not_enough_disk_space_bytes"


def _failed_job(worker, clock):
    queue = make_queue(worker, clock)
    job_id = add(queue, 1)
    worker.fail(job_id, msg(_NO_SPACE, needed=10))
    queue.tick()
    assert queue.get(job_id).state == ATTENTION
    return queue, job_id


def test_the_reason_of_a_failed_job_shows_in_the_language_in_use(
    worker, clock, in_language
):
    queue, job_id = _failed_job(worker, clock)
    english = "Not enough disk space: 10 bytes needed"
    assert queue.get(job_id).error_text == english

    def reason(source):
        (job,) = source.status()["jobs"]
        assert job["error_code"] == "disk" and job["error_hint"] == "disk_space"
        return job["error_text"]

    # The job failed before the user changed the language.
    shown = in_language("tr", {_NO_SPACE: "Yer yok: {{needed}} bayt gerekli"})
    assert shown(reason(queue)) == "Yer yok: 10 bayt gerekli"
    (row,) = list_download_jobs()
    assert row["error_text"] == english

    restored = make_queue(FakeWorker(), clock)
    restored.load()
    assert shown(reason(restored)) == "Yer yok: 10 bayt gerekli"

    # An older wLib writes `error_text` alone. Its reason is the newer one.
    update_download_job(job_id, {"error_text": "network error"})
    restored = make_queue(FakeWorker(), clock)
    restored.load()
    assert shown(restored.get(job_id).error_text) == "network error"

    assert restored.retry(job_id)
    (row,) = list_download_jobs()
    assert row["error_text"] == row["error_message"] == ""


def test_a_job_of_an_older_wlib_shows_its_english_reason(worker, clock, in_language):
    _queue, job_id = _failed_job(worker, clock)
    with closing(get_connection()) as conn, conn:
        _ = conn.execute("ALTER TABLE download_jobs DROP COLUMN error_message")
    # The start of the new version, and the one after it.
    init_db()
    init_db()
    (row,) = list_download_jobs()
    assert row["error_message"] == ""
    shown = in_language()
    restored = make_queue(FakeWorker(), clock)
    restored.load()
    text = restored.get(job_id).error_text
    assert shown(text) == text == "Not enough disk space: 10 bytes needed"


def test_running_job_starts_first_after_a_restart(worker, clock):
    queue = make_queue(worker, clock)
    a, b, c = (add(queue, game_id) for game_id in (1, 2, 3))
    # c is first in order, but a and b were running: they start first after a restart.
    queue.reorder([c])
    assert order(queue)[0] == c
    worker2 = FakeWorker()
    restored = make_queue(worker2, clock)
    restored.load()
    assert worker2.started == [a, b]
    assert order(restored) == [a, b, c]
    assert restored.get(c).state == QUEUED


# --- 2.6 -------------------------------------------------------------------


def test_row_whose_data_is_gone_is_deleted(worker, clock):
    queue = make_queue(worker, clock)
    _, b = add(queue, 1), add(queue, 2)
    worker2 = FakeWorker()
    worker2.alive = {b}
    restored = make_queue(worker2, clock)
    restored.load()
    assert order(restored) == [b]
    assert [row["id"] for row in list_download_jobs()] == [b]


def test_worker_job_without_a_row_is_adopted_at_the_end(worker, clock):
    queue = make_queue(worker, clock)
    a = add(queue, 1)
    torrent = FakeWorker("torrent")
    torrent.orphans = [
        QueueJob(id="t2", kind="torrent", game_id=3, state=PAUSED, created_at=20.0),
        QueueJob(id="t1", kind="torrent", game_id=2, state=READY, created_at=10.0),
    ]
    restored = make_queue(FakeWorker(), clock, torrent)
    restored.load()
    assert order(restored)[0] == a
    assert order(restored)[1:] == ["t1", "t2"]
    assert {row["id"] for row in list_download_jobs()} == {a, "t1", "t2"}


def test_upgrade_with_existing_torrents_and_no_rows(worker, clock):
    torrent = FakeWorker("torrent")
    torrent.orphans = [
        QueueJob(id="old", kind="torrent", game_id=1, state=PAUSED, created_at=5.0),
        QueueJob(
            id="was-running", kind="torrent", game_id=2, state=RUNNING, created_at=6.0
        ),
        QueueJob(id="done", kind="torrent", game_id=3, state=READY, created_at=7.0),
    ]
    queue = make_queue(FakeWorker(), clock, torrent)
    queue.load()
    assert queue.get("old").state == PAUSED
    assert queue.get("was-running").state == RUNNING and torrent.started == [
        "was-running"
    ]
    assert queue.get("done").state == READY
    assert order(queue)[0] == "was-running"


def test_stale_host_job_is_removed_after_30_days(worker, clock):
    queue = make_queue(worker, clock)
    a = add(queue, 1)
    worker.fail(a, "link expired or removed")
    queue.tick()
    assert queue.get(a).state == ATTENTION
    clock.now += 31 * 86400
    worker2 = FakeWorker()
    restored = make_queue(worker2, clock)
    restored.load()
    assert restored.jobs() == [] and worker2.removed == [a]


def test_restart_does_not_touch_a_failed_host_job(worker, clock):
    queue = make_queue(worker, clock)
    a = add(queue, 1)
    worker.fail(a, "link expired or removed")
    queue.tick()
    clock.now += 20 * 86400
    make_queue(FakeWorker(), clock).load()
    clock.now += 11 * 86400
    worker3 = FakeWorker()
    restored = make_queue(worker3, clock)
    restored.load()
    assert restored.jobs() == [] and worker3.removed == [a]


def test_cleanup_gets_the_restored_jobs(worker, clock):
    queue = make_queue(worker, clock)
    a = add(queue, 1)
    worker2 = FakeWorker()
    restored = make_queue(worker2, clock)
    restored.load()
    assert worker2.cleaned == [[a]]


# --- 2.7 -------------------------------------------------------------------


def test_remove_deletes_the_job_and_its_data(worker, clock):
    queue = make_queue(worker, clock)
    a, b, c = (add(queue, game_id) for game_id in (1, 2, 3))
    assert queue.remove(c)
    assert worker.removed == [c] and c not in order(queue)
    assert queue.remove(a)
    # The freed slot is used at once.
    assert queue.get(b).state == RUNNING
    assert not queue.remove("missing")
    assert [row["id"] for row in list_download_jobs()] == [b]


def test_forget_game_removes_its_jobs(worker, clock):
    queue = make_queue(worker, clock)
    a, b = add(queue, 1), add(queue, 2)
    assert queue.pause(a)
    queue.forget_game(1)
    assert order(queue) == [b] and worker.removed == [a]
    assert [row["id"] for row in list_download_jobs()] == [b]


def test_installed_drops_the_ready_job(worker, clock, tmp_path):
    queue = make_queue(worker, clock)
    a = add(queue, 1)
    archive = tmp_path / "game.zip"
    archive.write_bytes(b"PK")
    worker.finish(a)
    worker.states[a].details = {"archive_path": str(archive)}
    queue.tick()
    queue.refresh()
    assert queue.installed(str(archive)) == [a]
    assert queue.jobs() == [] and worker.removed == []


# --- 2.8 -------------------------------------------------------------------


def _wait_for(predicate, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def test_no_thread_for_an_empty_queue(worker):
    init_db()
    queue = DownloadQueue([worker], free_space=lambda: 0)
    queue.load()
    assert not queue.thread_alive()
    queue.poke()
    assert not queue.thread_alive()


def test_thread_runs_only_while_an_unfinished_job_exists(worker):
    init_db()
    queue = DownloadQueue([worker], free_space=lambda: 0)
    queue.load()
    job = queue.add("host", 1, "Game", "1.0", {})
    assert queue.thread_alive()
    assert _wait_for(lambda: queue.get(job.id).state == RUNNING)
    worker.finish(job.id)
    assert _wait_for(lambda: queue.get(job.id).state == READY)
    assert _wait_for(lambda: not queue.thread_alive())
    queue.close()


def test_no_thread_for_finished_jobs_after_a_restart(worker, clock):
    queue = make_queue(worker, clock)
    a = add(queue, 1)
    worker.finish(a)
    queue.tick()
    restored = DownloadQueue([FakeWorker()], free_space=lambda: 0)
    restored.load()
    assert restored.get(a).state == READY
    assert not restored.thread_alive()


# --- failures and retries (5.2-5.4) ------------------------------------------


def test_network_failure_retries_three_times_then_needs_the_user(worker, clock):
    init_db()
    update_setting(queue_settings.MAX_ACTIVE_KEY, "1")
    queue = make_queue(worker, clock)
    a = add(queue, 1)
    b = add(queue, 2)
    for delay in (30, 120, 600):
        worker.states[a].bytes_done = 43
        worker.fail(a, "network error")
        queue.tick()
        job = queue.get(a)
        assert job.state == RETRY_WAIT and job.retry_at == clock.now + delay
        # The slot is free during the wait.
        assert queue.get(b).state == RUNNING
        clock.now += delay - 1
        queue.tick()
        assert queue.get(a).state == RETRY_WAIT
        clock.now += 1
        queue.tick()
        assert queue.get(a).state == QUEUED
        # Let a run again.
        worker.finish(b)
        queue.tick()
        assert queue.get(a).state == RUNNING
        b = add(queue, 10 + delay)
    worker.fail(a, "network error")
    queue.tick()
    job = queue.get(a)
    assert (job.state, job.error_code, job.bytes_done) == (ATTENTION, "network", 43)


@pytest.mark.parametrize(
    ("message", "code"),
    [
        ("link expired or removed", "removed"),
        ("transfer quota or rate limit reached", "quota"),
        ("Not enough disk space: 10 bytes needed", "disk"),
        (
            "Open a browser with an up-to-date wLib extension to download in-app",
            "extension",
        ),
    ],
)
def test_other_failures_need_the_user_at_once(worker, clock, message, code):
    queue = make_queue(worker, clock)
    a = add(queue, 1)
    worker.states[a].bytes_done = 500
    worker.states[a].bytes_total = 1000
    worker.fail(a, message)
    queue.tick()
    job = queue.get(a)
    assert (job.state, job.error_code, job.error_text) == (ATTENTION, code, message)
    payload = queue.status()["jobs"][0]
    assert payload["bytes_done"] == 500 and payload["bytes_total"] == 1000


def test_manual_retry_during_the_wait(worker, clock):
    queue = make_queue(worker, clock)
    a = add(queue, 1)
    worker.fail(a, "network error")
    queue.tick()
    assert queue.get(a).state == RETRY_WAIT
    assert queue.retry(a)
    assert queue.get(a).state == RUNNING and queue.get(a).retries == 0


def test_replacement_takes_the_failed_jobs_place(worker, clock):
    queue = make_queue(worker, clock)
    a, b, c = (add(queue, game_id) for game_id in (1, 2, 3))
    worker.fail(b, "link expired or removed")
    queue.tick()
    new = queue.add("host", 2, "Game 2", "1.0", {"host": "mega"}, replaces=b)
    assert order(queue) == [a, new.id, c]
    assert worker.removed == [b] and queue.get(b) is None
    with pytest.raises(QueueError):
        _ = queue.add("host", 3, "Game 3", "1.0", {}, replaces="missing")


def test_same_mirror_again_keeps_the_partial_file(worker, clock):
    queue = make_queue(worker, clock)
    a = add(queue, 1)
    queue.get(a).source["part_file"] = "resume-abc.part"
    worker.fail(a, "link expired or removed")
    queue.tick()
    new = queue.add(
        "host", 1, "Game 1", "1.0", {"site": "f95", "host": "pixeldrain"}, replaces=a
    )
    assert worker.removed == [a] and worker.kept == [True]
    # Startup cleanup keeps the partial files that jobs name.
    assert new.source["part_file"] == "resume-abc.part"
    worker.fail(new.id, "link expired or removed")
    queue.tick()
    other = queue.add("host", 1, "Game 1", "1.0", {"host": "mega"}, replaces=new.id)
    assert worker.kept == [True, False] and "part_file" not in other.source


def test_job_back_from_a_browser_check_waits_for_a_free_slot(worker, clock):
    queue = make_queue(worker, clock)
    a, b, c = (add(queue, game_id) for game_id in (1, 2, 3))
    worker.states[a].phase = PHASE_NEEDS_USER
    queue.tick()
    assert queue.get(a).state == ATTENTION
    assert queue.get(c).state == RUNNING  # The slot went to the next job.
    worker.states[a].phase = PHASE_RUNNING
    queue.tick()
    assert [queue.get(job_id).state for job_id in (a, b, c)] == [
        QUEUED,
        RUNNING,
        RUNNING,
    ]
    assert worker.stopped == [a] and order(queue)[0] == a
    worker.finish(b)
    queue.tick()
    assert queue.get(a).state == RUNNING and worker.started.count(a) == 2


def test_failed_preparation_keeps_the_pause(worker, clock):
    worker.prepare_phase = PHASE_PREPARING
    queue = make_queue(worker, clock)
    job_id = add(queue, 1)
    assert queue.pause(job_id)
    worker.fail(job_id, "network error")
    queue.tick()
    job = queue.get(job_id)
    assert (job.state, job.error_code, job.retry_at) == (PAUSED, "network", None)
    clock.now += 3600
    queue.tick()
    assert queue.get(job_id).state == PAUSED and worker.started == []
    assert queue.resume(job_id)
    assert queue.get(job_id).state == RUNNING and worker.started == [job_id]


def test_lasting_failure_while_paused_still_needs_the_user(worker, clock):
    worker.prepare_phase = PHASE_PREPARING
    queue = make_queue(worker, clock)
    job_id = add(queue, 1)
    assert queue.pause(job_id)
    worker.fail(job_id, "link expired or removed")
    queue.tick()
    assert queue.get(job_id).state == ATTENTION and worker.started == []


# --- holds (9.4) ------------------------------------------------------------


def test_hold_while_playing(worker, clock):
    games: list[int] = []
    queue = make_queue(worker, clock, running_games=lambda: games)
    a, b, c = (add(queue, game_id) for game_id in (1, 2, 3))
    worker.cannot_continue.add(b)
    queue.tick()
    games.append(99)
    queue.tick()
    assert queue.get(a).state == HELD and queue.get(a).reason == "game"
    assert queue.get(b).state == RUNNING
    assert queue.hold_keeps_running() == [b]
    assert queue.status()["queue"]["hold"] == "game"
    worker.finish(b)
    queue.tick()
    # No job starts during a hold.
    assert queue.get(c).state == QUEUED
    games.clear()
    queue.tick()
    assert queue.get(a).state == RUNNING and queue.get(c).state == RUNNING


def test_user_paused_job_stays_paused_through_a_hold(worker, clock):
    games: list[int] = []
    queue = make_queue(worker, clock, running_games=lambda: games)
    a = add(queue, 1)
    assert queue.pause(a)
    games.append(1)
    queue.tick()
    games.clear()
    queue.tick()
    assert queue.get(a).state == PAUSED


def test_resume_now_lasts_until_the_hold_ends(worker, clock):
    games: list[int] = [1]
    queue = make_queue(worker, clock, running_games=lambda: games)
    a = add(queue, 5)
    assert queue.get(a).state == QUEUED
    assert queue.resume_now()
    assert queue.get(a).state == RUNNING
    queue.tick()
    assert queue.get(a).state == RUNNING
    games.clear()
    queue.tick()
    games.append(2)
    queue.tick()
    assert queue.get(a).state == HELD


def test_battery_hold_and_settings_off(worker, clock):
    battery = [True]
    queue = make_queue(
        worker, clock, running_games=lambda: [1], on_battery=lambda: battery[0]
    )
    update_setting(queue_settings.PAUSE_WHILE_PLAYING_KEY, "false")
    queue.apply_settings()
    a = add(queue, 7)
    # Both settings off (battery is off by default): runs.
    assert queue.get(a).state == RUNNING
    update_setting(queue_settings.PAUSE_ON_BATTERY_KEY, "true")
    queue.apply_settings()
    assert queue.get(a).state == HELD and queue.get(a).reason == "battery"
    battery[0] = False
    queue.tick()
    assert queue.get(a).state == RUNNING


def test_unknown_power_state_counts_as_mains(worker, clock):
    queue = make_queue(worker, clock, on_battery=lambda: None)
    update_setting(queue_settings.PAUSE_ON_BATTERY_KEY, "true")
    queue.apply_settings()
    a = add(queue, 1)
    assert queue.get(a).state == RUNNING


# --- forecast and history (9.5) ---------------------------------------------


def test_forecast(worker, clock):
    queue = make_queue(worker, clock, free_space=lambda: 100)
    a, b, c = (add(queue, game_id) for game_id in (1, 2, 3))
    worker.states[a].bytes_total = 80
    worker.states[a].bytes_done = 30
    worker.states[b].bytes_total = 40
    forecast = queue.status()["queue"]["forecast"]
    assert forecast == {
        "needed": 90,
        "free": 100,
        "unknown": 1,
        "fits": True,
        "missing": 0,
    }
    worker.states[b].bytes_total = 100
    forecast = queue.status()["queue"]["forecast"]
    assert forecast["fits"] is False and forecast["missing"] == 50


def test_history_only_when_asked(worker, clock):
    queue = make_queue(worker, clock)
    a = add(queue, 1)
    worker.states[a].speed = 1000.0
    for _ in range(400):
        queue.tick()
    assert "history" not in queue.status()["queue"]
    status = queue.status(include_history=True)["queue"]
    assert len(status["history"]) == 300 and status["peak"] == 1000.0
    assert status["speed"] == 1000.0


def test_status_says_nothing_runs_when_idle(worker, clock):
    queue = make_queue(worker, clock)
    status = queue.status(include_history=True)
    assert status["jobs"] == [] and status["queue"]["speed"] == 0
    assert status["queue"]["forecast"]["needed"] == 0


def test_shares_follow_the_limit(worker, clock):
    torrent = FakeWorker("torrent")
    queue = make_queue(worker, clock, torrent)
    update_setting(queue_settings.LIMIT_KEY, "1000")
    queue.apply_settings()
    _ = add(queue, 1)
    queue.tick()
    queue.tick()
    assert worker.shares[-1] == (1000, True)
    assert torrent.shares[-1] == (0, True)
    update_setting(queue_settings.LIMIT_KEY, "0")
    queue.apply_settings()
    assert worker.shares[-1] == (0, False)


def test_a_starting_job_gets_its_share_at_once(worker, clock):
    torrent = FakeWorker("torrent")
    queue = make_queue(worker, clock, torrent)
    update_setting(queue_settings.LIMIT_KEY, "1000")
    queue.apply_settings()
    _ = add(queue, 1, kind="torrent")
    queue.tick()
    assert torrent.shares[-1] == (1000, True)
    # The host side held the smallest share; its first job must not wait for the next even tick.
    _ = add(queue, 2)
    assert worker.shares[-1][0] >= 100
    assert worker.shares[-1][0] + torrent.shares[-1][0] == 1000


def _job(job_id, state, reason="", kind="host"):
    return {
        **QueueJob(id=job_id, kind=kind, game_id=1, title=job_id).row(),
        "state": state,
        "reason": reason,
    }


def _put(queue, *rows):
    """Jobs in fixed states, without a tick that would change them."""
    for position, row in enumerate(rows):
        job = QueueJob.from_row(row)
        job.position = position
        queue._jobs[job.id] = job


def _work(queue):
    return [job.id for job in queue.unfinished_work()]


ALL_JOBS = (
    _job("preparing", PREPARING),
    _job("queued", QUEUED),
    _job("permitted", QUEUED),
    _job("retry", RETRY_WAIT),
    _job("running", RUNNING),
    _job("game", HELD, "game"),
    _job("battery", HELD, "battery"),
    _job("local", HELD, "local_only"),
    _job("paused", PAUSED),
    _job("paused-preparing", PAUSED, "preparing"),
    _job("attention", ATTENTION),
    _job("ready", READY),
    _job("browser", ATTENTION, "browser_download", "browser"),
    _job("browser-ready", READY, "", "browser"),
)


def test_unfinished_work_for_each_state_and_hold(worker, clock):
    queue = make_queue(worker, clock, BrowserWorker())
    _put(queue, *ALL_JOBS)
    queue._permitted_jobs.add("permitted")
    assert _work(queue) == [
        "preparing",
        "queued",
        "permitted",
        "retry",
        "running",
        "game",
    ]


def test_unfinished_work_does_not_wait_for_a_slow_save(worker, clock):
    """It runs on the GUI thread while the window closes."""
    queue = make_queue(worker, clock)
    _put(queue, *ALL_JOBS)
    expected = _work(queue)
    held, done = threading.Event(), threading.Event()

    def save():
        with queue._lock:
            held.set()
            done.wait(10)

    thread = threading.Thread(target=save)
    thread.start()
    try:
        assert held.wait(5)
        started = time.monotonic()
        assert _work(queue) == expected
        assert time.monotonic() - started < 3
    finally:
        done.set()
        thread.join()


def test_unfinished_work_under_local_only(worker, clock):
    queue = make_queue(worker, clock, BrowserWorker())
    update_setting("local_only", "true")
    _put(queue, *ALL_JOBS)
    queue._permitted_jobs.add("permitted")
    assert _work(queue) == ["preparing", "permitted", "running"]


def test_waiting_jobs_are_no_work_on_battery(worker, clock):
    queue = make_queue(worker, clock, on_battery=lambda: True)
    update_setting(queue_settings.PAUSE_ON_BATTERY_KEY, "true")
    queue.apply_settings()
    queue.tick()
    # A download that cannot continue later keeps running on battery.
    _put(queue, _job("running", RUNNING), _job("queued", QUEUED), _job("r", RETRY_WAIT))
    assert _work(queue) == ["running"]
    queue.resume_now()
    assert "queued" in _work(queue)


def test_a_browser_check_is_work_only_for_a_while(worker, clock):
    worker.prepare_phase = PHASE_NEEDS_USER
    queue = make_queue(worker, clock)
    a = add(queue, 1)
    assert queue.get(a).state == ATTENTION
    assert _work(queue) == [a]
    clock.now += 31
    queue.tick()
    assert _work(queue) == []


def test_tray_summary(worker, clock):
    queue = make_queue(worker, clock, BrowserWorker())
    assert queue.summary()["pausable"] == 0
    a, b = add(queue, 1), add(queue, 2)
    for job_id in (a, b):
        state = worker._state(job_id)
        state.speed, state.bytes_done, state.bytes_total = 1000.0, 0, 10_000
    queue.tick()
    assert queue.summary() == {
        "running": 2,
        "speed": 2000,
        "eta": 10,
        "pausable": 2,
        "paused": 0,
        "losing": 0,
    }
    worker.cannot_continue = {a}
    queue.tick()
    assert queue.summary()["losing"] == 1
    queue.pause_all()
    summary = queue.summary()
    assert (summary["running"], summary["pausable"], summary["paused"]) == (0, 0, 2)


def test_attention_listener_hears_each_change_once_without_the_lock(worker, clock):
    heard = []

    def listen(job_id, state):
        assert queue._lock._depth == 0
        heard.append((job_id, state))

    queue = make_queue(worker, clock, on_attention=listen)
    a, b = add(queue, 1), add(queue, 2)
    assert heard == []
    worker.finish(a)
    worker.fail(b, "Network error: connection lost")
    queue.tick()
    queue.tick()
    # b waits for its automatic retry.
    assert queue.get(b).state == RETRY_WAIT
    assert heard == [(a, READY)]
    clock.now += 31
    queue.tick()
    worker.fail(b, "Link expired or removed")
    queue.tick()
    assert queue.get(b).state == ATTENTION
    assert heard == [(a, READY), (b, ATTENTION)]


def test_attention_listener_and_browser_checks(worker, clock):
    heard = []
    worker.prepare_phase = PHASE_NEEDS_USER
    queue = make_queue(worker, clock, on_attention=lambda *a: heard.append(a))
    a = add(queue, 1)
    clock.now += 10
    queue.tick()
    worker._state(a).phase = PHASE_RUNNING
    queue.tick()
    assert heard == []  # Passed by itself.
    worker._state(a).phase = PHASE_NEEDS_USER
    queue.tick()
    clock.now += 31
    queue.tick()
    queue.tick()
    assert heard == [(a, ATTENTION)]
    # The same stop, now as a failure: the user has heard of it.
    worker.fail(a, "Link expired or removed")
    queue.tick()
    assert heard == [(a, ATTENTION)]


def test_load_reports_nothing(worker, clock):
    queue = make_queue(worker, clock)
    a, b = add(queue, 1), add(queue, 2)
    worker.finish(a)
    worker.fail(b, "Link expired or removed")
    queue.tick()
    heard = []
    again = make_queue(worker, clock, on_attention=lambda *x: heard.append(x))
    again.load()
    again.tick()
    assert dict(states(again)) == {a: READY, b: ATTENTION}
    assert heard == []


def test_change_listener_hears_state_changes_only(worker, clock):
    changes = []
    queue = make_queue(worker, clock, on_change=lambda: changes.append(1))
    a = add(queue, 1)
    before = len(changes)
    assert before > 0
    queue.tick()
    assert len(changes) == before
    queue.pause(a)
    assert len(changes) == before + 1


# --- Parts of one game (seasons, episodes) ------------------------------------


def _part(queue, game_id, part="", kind="host", **source):
    if part:
        source.update(game_part=part, game_part_current=False)
    job = queue.add(kind, game_id, "Game", "1.0", {"host": "pixeldrain", **source})
    queue.tick()
    return job


def test_two_parts_of_one_game_download_together(worker, clock):
    queue = make_queue(worker, clock)
    first = _part(queue, 1, "Season 1")
    second = _part(queue, 1, "Season 2")
    assert order(queue) == [first.id, second.id]
    with pytest.raises(QueueError, match="already in the downloads"):
        _part(queue, 1, "S1")
    # A download without a part counts for every part.
    with pytest.raises(QueueError, match="already in the downloads"):
        _part(queue, 1)
    payload = queue.status()["jobs"][0]["source"]
    assert (payload["game_part"], payload["game_part_current"]) == ("Season 1", False)
    assert queue.attention_info(first.id)["part"] == "Season 1"


def test_a_job_without_a_part_blocks_every_part_after_a_restart(worker, clock):
    # wLib 2.0.0 saved no part; its `part` is the piece of a split archive.
    queue = make_queue(worker, clock)
    old = queue.add("host", 1, "Game", "1.0", {"host": "mega", "part": "Part 2"})
    _part(queue, 2, "Season 1")
    restored = make_queue(FakeWorker(), clock)
    restored.load()
    assert restored.get(old.id) is not None
    with pytest.raises(QueueError, match="already in the downloads"):
        _part(restored, 1, "Season 2")
    with pytest.raises(QueueError, match="already in the downloads"):
        _part(restored, 2, "Season 1")
    _part(restored, 2, "Season 2")


def test_browser_rows_follow_the_limit_per_part(clock):
    queue = make_queue(FakeWorker("browser"), clock, FakeWorker())
    _part(queue, 1, "Season 1", kind="browser")
    _part(queue, 1, "Season 2", kind="browser")
    with pytest.raises(QueueError):
        _part(queue, 1, "Season 2")
    assert len(queue.jobs()) == 2


def test_the_same_mirror_of_an_older_job_keeps_its_partial_file(worker, clock):
    queue = make_queue(worker, clock)
    saved = queue.add("host", 1, "Game", "1.0", {"host": "mega", "label": "Win"})
    saved.source["part_file"] = "game.zip.part"
    new = queue.add(
        "host",
        1,
        "Game",
        "1.0",
        {"host": "mega", "label": "Win", "game_part": "S1", "game_part_current": True},
        replaces=saved.id,
    )
    assert new.source["part_file"] == "game.zip.part"

# SPDX-License-Identifier: GPL-3.0-or-later
"""Local only and provider choices for downloads, torrents and seeding.

Tasks 2.2, 2.4 and 2.6 of respect-source-and-network-preferences: unattended
transfers stay held, a confirmed one-time transfer runs once, and a policy
change never resets a user pause, a retry budget or the seeding preference.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

from core import database, source_choices
from core.api import Api
from core.api_mixins.base import (
    SOURCE_TAGS_MERGED_ONCE_SETTING,
    SOURCES_RESOLVED_ONCE_SETTING,
)
from core.downloads import queue_settings, torrent_settings, torrents
from core.downloads.queue import (
    ATTENTION,
    HELD,
    PAUSED,
    PHASE_DONE,
    PHASE_FAILED,
    PHASE_IDLE,
    PHASE_PREPARED,
    PHASE_RUNNING,
    PHASE_STOPPED,
    REASON_LOCAL_ONLY,
    RUNNING,
    DownloadQueue,
    QueueError,
    QueueJob,
    WorkerState,
)
from core.downloads.torrents import TorrentSupervisor
from core.downloads.transfer import DownloadError
from test_torrents import (  # type: ignore[import-not-found]
    FAKE,
    GIB,
    log_commands,
    stage,
    torrent_bytes,
    wait_for,
)

# --- download queue --------------------------------------------------------


class _Worker:
    def __init__(self, kind: str = "host") -> None:
        self.kind = kind
        self.states: dict[str, WorkerState] = {}
        self.prepared: list[str] = []
        self.started: list[str] = []
        self.stopped: list[str] = []

    def _state(self, job_id: str) -> WorkerState:
        return self.states.setdefault(job_id, WorkerState(PHASE_IDLE))

    def prepare(self, job: QueueJob, context: object) -> None:
        self.prepared.append(job.id)
        self._state(job.id).phase = PHASE_PREPARED

    def start(self, job: QueueJob) -> None:
        self.started.append(job.id)
        self._state(job.id).phase = PHASE_RUNNING

    def stop(self, job: QueueJob) -> None:
        self.stopped.append(job.id)
        self._state(job.id).phase = PHASE_STOPPED

    def remove(self, job: QueueJob, *, keep_partial: bool = False) -> None:
        self._state(job.id).phase = PHASE_STOPPED

    def forget(self, job: QueueJob) -> None:
        pass

    def snapshot(self, job: QueueJob) -> WorkerState:
        return self._state(job.id)

    def restore(self, job: QueueJob) -> bool:
        _ = self._state(job.id)
        return True

    def unclaimed(self, claimed: set[str]) -> list[QueueJob]:
        return []

    def set_speed_share(self, kib: int, limited: bool) -> None:
        pass

    def cleanup(self, jobs: list[QueueJob]) -> None:
        pass

    def finish(self, job_id: str) -> None:
        self._state(job_id).phase = PHASE_DONE

    def fail(self, job_id: str, message: str) -> None:
        state = self._state(job_id)
        state.phase = PHASE_FAILED
        state.error = message


class _Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def _queue(worker: _Worker, clock: _Clock) -> DownloadQueue:
    database.init_db()
    return DownloadQueue(
        [worker], run_thread=False, clock=clock, free_space=lambda: 10**12
    )


def _add(queue: DownloadQueue, game_id: int, site: str = "f95", **kwargs: bool) -> str:
    job = queue.add(
        "host",
        game_id,
        f"Game {game_id}",
        "1.0",
        {"host": "pixeldrain", "site": site},
        **kwargs,
    )
    queue.tick()
    return job.id


def _local_only(enabled: bool) -> None:
    database.update_setting(
        source_choices.LOCAL_ONLY_SETTING, "true" if enabled else "false"
    )


def _state(queue: DownloadQueue, job_id: str) -> tuple[str, str]:
    job = queue.get(job_id)
    assert job is not None
    return job.state, job.reason


def test_restart_under_local_only_keeps_order_and_partial_data_without_connecting() -> (
    None
):
    worker, clock = _Worker(), _Clock()
    database.init_db()
    database.update_setting(queue_settings.MAX_ACTIVE_KEY, "1")
    queue = _queue(worker, clock)
    running = _add(queue, 1)
    waiting = _add(queue, 2)
    paused = _add(queue, 3)
    assert queue.pause(paused)
    assert _state(queue, running)[0] == RUNNING
    worker.states[running].bytes_done = 43
    queue.tick()

    _local_only(True)
    restored_worker = _Worker()
    restored = _queue(restored_worker, clock)
    restored.load()
    restored.tick()

    assert [job.id for job in restored.jobs()] == [running, waiting, paused]
    assert restored_worker.started == []
    assert _state(restored, running) == (HELD, REASON_LOCAL_ONLY)
    assert _state(restored, waiting) == (HELD, REASON_LOCAL_ONLY)
    assert _state(restored, paused)[0] == PAUSED
    job = restored.get(running)
    assert job is not None and job.bytes_done == 43
    queue_status = restored.status()["queue"]
    assert isinstance(queue_status, dict)
    assert queue_status["hold"] == REASON_LOCAL_ONLY

    # Automatic transfers allowed again: the job that was running starts first,
    # and the user's pause is not lifted by the policy release.
    _local_only(False)
    restored.apply_policy(local_only_changed=True)
    assert restored_worker.started == [running]
    assert _state(restored, paused)[0] == PAUSED


def test_explicit_transfer_runs_once_and_leaves_local_only_on() -> None:
    worker, clock = _Worker(), _Clock()
    queue = _queue(worker, clock)
    _local_only(True)

    with pytest.raises(QueueError):
        _ = _add(queue, 1)
    assert worker.started == []

    approved = _add(queue, 1, allow_network_once=True)
    assert worker.started == [approved]
    assert source_choices.local_only() is True
    assert queue.is_job_permitted(approved)

    worker.finish(approved)
    queue.tick()
    assert not queue.is_job_permitted(approved)
    assert source_choices.local_only() is True


def test_failed_one_time_transfer_needs_a_fresh_action_and_keeps_retry_budget() -> None:
    worker, clock = _Worker(), _Clock()
    queue = _queue(worker, clock)
    _local_only(True)
    job_id = _add(queue, 1, allow_network_once=True)
    assert worker.started == [job_id]

    worker.fail(job_id, "Connection reset by peer")
    queue.tick()
    job = queue.get(job_id)
    assert job is not None
    # No automatic retry under Local only, and the retry budget is untouched.
    assert job.state == ATTENTION and job.retries == 0 and job.retry_at is None
    assert not queue.is_job_permitted(job_id)

    clock.now += 3600
    queue.tick()
    assert worker.started == [job_id]

    # A stale retry without approval cannot start it.
    assert queue.retry(job_id) is False
    assert queue.retry(job_id, allow_network_once=True) is True
    queue.tick()
    assert worker.started == [job_id, job_id]


def test_permit_ends_with_app_restart() -> None:
    worker, clock = _Worker(), _Clock()
    queue = _queue(worker, clock)
    _local_only(True)
    job_id = _add(queue, 1, allow_network_once=True)
    assert worker.started == [job_id]

    restored_worker = _Worker()
    restored = _queue(restored_worker, clock)
    restored.load()
    restored.tick()
    assert restored_worker.started == []
    assert not restored.is_job_permitted(job_id)
    assert _state(restored, job_id) == (HELD, REASON_LOCAL_ONLY)


def test_user_pause_survives_policy_changes() -> None:
    worker, clock = _Worker(), _Clock()
    queue = _queue(worker, clock)
    _local_only(True)
    job_id = _add(queue, 1, allow_network_once=True)
    assert queue.pause(job_id)
    assert not queue.is_job_permitted(job_id)
    assert queue.resume(job_id) is False

    _local_only(False)
    queue.apply_policy(local_only_changed=True)
    assert _state(queue, job_id)[0] == PAUSED
    _local_only(True)
    queue.apply_policy(local_only_changed=True)
    assert _state(queue, job_id)[0] == PAUSED
    assert worker.started == [job_id]


def test_resume_now_cannot_lift_local_only() -> None:
    worker, clock = _Worker(), _Clock()
    queue = _queue(worker, clock)
    job_id = _add(queue, 1)
    worker.started.clear()
    _local_only(True)
    queue.apply_policy(local_only_changed=True)
    assert _state(queue, job_id) == (HELD, REASON_LOCAL_ONLY)
    assert queue.resume_now() is False
    assert queue.resume_all() == 0
    queue.tick()
    assert worker.started == []


def test_disabled_provider_is_refused_even_with_approval() -> None:
    worker, clock = _Worker(), _Clock()
    queue = _queue(worker, clock)
    running = _add(queue, 1, site="f95")
    other = _add(queue, 2, site="lc")
    assert worker.started == [running, other]

    database.update_setting(source_choices.SOURCES_OFF_SETTING, json.dumps(["f95"]))
    queue.apply_policy()
    job = queue.get(running)
    assert job is not None
    assert job.state == ATTENTION and job.error_code == "provider_disabled"
    assert running in worker.stopped
    assert _state(queue, other)[0] == RUNNING

    _local_only(True)
    with pytest.raises(QueueError, match="turned off"):
        _ = _add(queue, 3, site="f95", allow_network_once=True)
    assert queue.retry(running, allow_network_once=True) is False


def test_site_change_keeps_a_confirmed_transfer_of_another_site() -> None:
    worker, clock = _Worker(), _Clock()
    queue = _queue(worker, clock)
    _local_only(True)
    approved = _add(queue, 1, site="lc", allow_network_once=True)
    database.update_setting(source_choices.SOURCES_OFF_SETTING, json.dumps(["f95"]))
    queue.apply_policy()
    assert queue.is_job_permitted(approved)
    assert _state(queue, approved)[0] == RUNNING


# --- bridge ----------------------------------------------------------------


def _new_api() -> Api:
    database.init_db()
    database.update_settings(
        {
            SOURCES_RESOLVED_ONCE_SETTING: "1",
            SOURCE_TAGS_MERGED_ONCE_SETTING: "1",
            "onboarding": "done",
        }
    )
    return Api()


def test_bridge_download_actions_ask_once_and_cancel_starts_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core.downloads.hosts import rpdl

    api = _new_api()
    real_queue = api._download_queue  # pyright: ignore[reportPrivateUsage]
    worker = _Worker()
    try:
        real_queue.close()
        queue = _queue(worker, _Clock())
        api._download_queue = queue  # pyright: ignore[reportPrivateUsage]
        job_id = _add(queue, 1)
        assert queue.pause(job_id)
        worker.started.clear()
        assert api.save_settings({"local_only": True})["success"] is True

        # Without approval each action answers local_only_confirm and starts nothing.
        for call in (
            lambda allow: api.resume_download(job_id, allow),
            lambda allow: api.start_download_now(job_id, allow),
            lambda allow: api.resume_all_downloads(allow),
        ):
            blocked = call(False)
            assert blocked["error_code"] == "local_only_confirm"
        assert worker.started == []
        assert _state(queue, job_id)[0] == PAUSED

        def no_search(*_args: object, **_kwargs: object) -> object:
            raise AssertionError("RPDL search ran without approval")

        def no_links(*_args: object, **_kwargs: object) -> object:
            raise AssertionError("Thread read ran without approval")

        monkeypatch.setattr(rpdl, "search", no_search)
        monkeypatch.setattr(
            api._update_downloads,  # pyright: ignore[reportPrivateUsage]
            "get_links",
            no_links,
        )
        game_id = database.add_game("Game", "", "https://f95zone.to/threads/a.1/")
        assert (
            api.find_rpdl_torrents(game_id, "", False)["error_code"]
            == "local_only_confirm"
        )
        assert (
            api.get_update_download_links(game_id, "")["error_code"]
            == "local_only_confirm"
        )
        assert api.retry_download(job_id)["error_code"] == "local_only_confirm"

        # Approval starts exactly that job and Local only stays on.
        assert api.resume_download(job_id, True)["success"] is True
        queue.tick()
        assert worker.started == [job_id]
        assert api.get_settings()["local_only"] is True
        assert database.get_setting(source_choices.LOCAL_ONLY_SETTING) == "true"

        # A disabled provider stays refused even with approval.
        assert api.save_settings({"sources_off": ["f95"]})["success"] is True
        refused = api.get_update_download_links(game_id, "f95", True)
        assert refused["error_code"] == "provider_disabled"
    finally:
        api.source_resolver.shutdown()
        api._download_queue.close()  # pyright: ignore[reportPrivateUsage]


# --- torrents and seeding --------------------------------------------------


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("WLIB_DATA_DIR", str(tmp_path / "data"))
    return tmp_path / "data"


@pytest.fixture
def restricted(monkeypatch: pytest.MonkeyPatch) -> dict[str, bool]:
    flag = {"on": False}
    monkeypatch.setattr(torrents, "local_only", lambda: flag["on"])
    return flag


@pytest.fixture
def seed_settings(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    values: dict[str, object] = {"mode": "ask", "ratio": 1.0, "hours": None}
    monkeypatch.setattr(torrent_settings, "seed_mode", lambda: values["mode"])
    monkeypatch.setattr(torrent_settings, "seed_ratio", lambda: values["ratio"])
    monkeypatch.setattr(torrent_settings, "seed_hours", lambda: values["hours"])
    return values


@pytest.fixture
def make(tmp_path: Path, data_dir: Path):
    created: list[TorrentSupervisor] = []
    clock = [1000.0]

    def build(mode: str = "complete") -> TorrentSupervisor:
        env = {
            **os.environ,
            "FAKE_MODE": mode,
            "FAKE_LOG": str(tmp_path / "fake.log"),
            "FAKE_STATE": str(tmp_path / "fake.count"),
        }
        sup = TorrentSupervisor(
            command=lambda: ([sys.executable, FAKE], env),
            backoff=(0.05,),
            free_space_fn=lambda path: 100 * GIB,
            clock=lambda: clock[0],
            options=lambda: {},
        )
        created.append(sup)
        return sup

    build.clock = clock  # type: ignore[attr-defined]
    yield build
    for sup in created:
        sup._closing = True  # pyright: ignore[reportPrivateUsage]
        proc = sup._proc  # pyright: ignore[reportPrivateUsage]
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait()


def _snap(sup: TorrentSupervisor, job_id: str) -> dict[str, object]:
    return next(j for j in sup.status() if j["job_id"] == job_id)


def _commands(tmp_path: Path) -> list[str]:
    return [str(c["cmd"]) for c in log_commands(tmp_path)]


def _write_state(data_dir: Path, name: str, state: dict[str, object]) -> None:
    folder = data_dir / "downloads" / "torrents" / name
    (folder / "data").mkdir(parents=True)
    (folder / "meta.torrent").write_bytes(torrent_bytes())
    (folder / "state.json").write_text(
        json.dumps({"size": 100, "updated": time.time(), **state})
    )


def test_torrent_start_under_local_only_needs_approval(
    make, restricted, seed_settings, tmp_path: Path
) -> None:
    restricted["on"] = True
    sup = make()
    with pytest.raises(DownloadError):
        _ = sup.start(1, "Game", "1", 7, lambda: torrent_bytes())
    time.sleep(0.2)
    assert sup._proc is None  # pyright: ignore[reportPrivateUsage]
    assert _commands(tmp_path) == []


def test_restart_under_local_only_contacts_no_peers_or_trackers(
    make, restricted, seed_settings, tmp_path: Path, data_dir: Path
) -> None:
    _write_state(
        data_dir,
        "aa" * 20,
        {
            "job_id": "partial1",
            "game_id": 1,
            "phase": "downloading",
            "paused": False,
            "bytes": 60,
        },
    )
    _write_state(
        data_dir,
        "cd" * 20,
        {
            "job_id": "seedjob1",
            "game_id": 2,
            "phase": "seeding",
            "uploaded": 50,
            "seeding_seconds": 600,
        },
    )
    restricted["on"] = True
    sup = make("stalled")
    sup.load()
    time.sleep(0.3)
    assert sup._proc is None  # pyright: ignore[reportPrivateUsage]
    assert "add" not in _commands(tmp_path)
    assert {str(j["job_id"]) for j in sup.status()} >= {"partial1", "seedjob1"}
    seed = _snap(sup, "seedjob1")
    assert seed["ratio"] == 0.5
    assert seed["peers"] == 0 and seed["upload_speed"] == 0
    assert seed["seed_suspended"] is True
    # A stale resume without approval cannot reach the helper.
    assert sup.resume("partial1") is False
    assert "add" not in _commands(tmp_path)


def test_crashed_helper_is_not_restarted_under_local_only(
    make, restricted, seed_settings, tmp_path: Path
) -> None:
    sup = make("stalled")
    job_id = sup.start(1, "Game", "1", 7, lambda: torrent_bytes())
    wait_for(lambda: _snap(sup, job_id)["bytes"] == 30)
    restricted["on"] = True
    proc = sup._proc  # pyright: ignore[reportPrivateUsage]
    assert proc is not None
    proc.kill()
    wait_for(lambda: stage(sup, job_id) == "paused")
    time.sleep(0.3)
    assert len([c for c in _commands(tmp_path) if c == "add"]) == 1
    assert _snap(sup, job_id)["hint"] == ""
    # The saved progress remains; a later transfer needs a fresh approval.
    assert sup.resume(job_id) is False


def test_local_only_during_seeding_stops_sharing_and_keeps_ratio(
    make, restricted, seed_settings, tmp_path: Path
) -> None:
    seed_settings["mode"] = "always"
    sup = make()
    job_id = sup.start(1, "Game", "1", 7, lambda: torrent_bytes())
    wait_for(lambda: stage(sup, job_id) == "done")
    job = sup._jobs[job_id]  # pyright: ignore[reportPrivateUsage]
    job.count_upload(50)
    assert _snap(sup, job_id)["seed_state"] == "seeding"

    restricted["on"] = True
    sup.apply_policy()
    wait_for(lambda: "remove" in _commands(tmp_path))
    seconds = job.seeding_seconds
    make.clock[0] += 3600
    sup._on_event(  # pyright: ignore[reportPrivateUsage]
        {
            "event": "status",
            "torrents": [
                {
                    "id": job_id,
                    "state": "seeding",
                    "size": 100,
                    "downloaded": 100,
                    "up": 9,
                    "peers": 3,
                    "uploaded": 80,
                }
            ],
        }
    )
    snap = _snap(sup, job_id)
    assert snap["ratio"] == 0.5
    assert snap["peers"] == 0 and snap["upload_speed"] == 0
    assert snap["seed_suspended"] is True
    assert job.seeding_seconds == seconds
    assert seed_settings["mode"] == "always"


@pytest.mark.parametrize("mode", ["ask", "always", "never"])
def test_confirmed_transfer_under_local_only_never_seeds(
    make, restricted, seed_settings, tmp_path: Path, mode: str
) -> None:
    seed_settings["mode"] = mode
    restricted["on"] = True
    sup = make()
    job_id = sup.start(
        1, "Game", "1", 7, lambda: torrent_bytes(), allow_network_once=True
    )
    wait_for(lambda: stage(sup, job_id) == "done")
    snap = _snap(sup, job_id)
    # Installation is available at once, without a seeding question.
    assert snap["seed_state"] == "ended"
    assert snap["archive_path"] or snap["folder_path"]
    assert seed_settings["mode"] == mode
    # A later "Seed" answer cannot start sharing under Local only.
    assert sup.answer_seed(job_id, True) is False
    assert "resume" not in _commands(tmp_path)


def test_unanswered_prompt_at_local_only_startup(
    make, restricted, seed_settings, tmp_path: Path, data_dir: Path
) -> None:
    first = make()
    job_id = first.start(1, "Game", "1", 7, lambda: torrent_bytes())
    wait_for(lambda: stage(first, job_id) == "done")
    assert _snap(first, job_id)["seed_state"] == "awaiting_answer"
    first._closing = True  # pyright: ignore[reportPrivateUsage]
    proc = first._proc  # pyright: ignore[reportPrivateUsage]
    if proc is not None:
        proc.kill()
        proc.wait()
    (tmp_path / "fake.log").unlink()

    restricted["on"] = True
    second = make("stalled")
    second.load()
    time.sleep(0.3)
    assert "add" not in _commands(tmp_path)
    snap = _snap(second, job_id)
    assert snap["seed_state"] == "awaiting_answer"
    assert snap["seed_prompt_suppressed"] is True
    assert snap["archive_path"] or snap["folder_path"]
    assert seed_settings["mode"] == "ask"


def test_browser_handoff_of_a_turned_off_site_opens_nothing() -> None:
    from core.downloads.manager import DownloadManager
    from core.update_downloads import UpdateDownloads

    database.init_db()
    database.update_setting(source_choices.SOURCES_OFF_SETTING, json.dumps(["f95"]))
    opened: list[str] = []

    def open_url(url: str) -> dict[str, object]:
        opened.append(url)
        return {"success": True}

    job = QueueJob(
        id="browserjob",
        kind="browser",
        game_id=1,
        title="Game",
        version="1.0",
        source={"site": "f95", "host": "gofile"},
    )
    service = UpdateDownloads(DownloadManager())
    with pytest.raises(DownloadError, match="turned off"):
        _ = service.reopen_browser(job, open_url)
    assert opened == []

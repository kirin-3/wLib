# SPDX-License-Identifier: GPL-3.0-or-later
"""No sleep while a download runs (core/keep_awake.py)."""

import sys
import threading

import pytest

from core.keep_awake import DownloadKeepAwake, KeepAwake, system_services


class FakeService:
    def __init__(self, name, works=True, error=None):
        self.name = name
        self.works = works
        self.error = error
        self.log = []

    def hold(self, reason):
        self.log.append(f"hold {reason}")
        if self.error:
            raise self.error
        return self.works

    def release(self):
        self.log.append("release")
        if self.error:
            raise self.error


def test_the_first_service_that_works_holds():
    first, second = FakeService("one"), FakeService("two")
    keep = KeepAwake([first, second])
    assert keep.hold() and keep.hold()
    keep.release()
    keep.release()
    assert first.log == ["hold Downloading", "release"] and second.log == []


@pytest.mark.parametrize("error", [None, RuntimeError("no bus")])
def test_the_next_service_is_tried(error):
    first = FakeService("one", works=False, error=error)
    second = FakeService("two", works=False)
    last = FakeService("three")
    keep = KeepAwake([first, second, last])
    assert keep.hold() and keep.held
    keep.release()
    assert last.log == ["hold Downloading", "release"]
    assert "release" not in first.log + second.log


def test_the_reason_is_plain_text_in_the_language(in_language):
    # D-Bus refuses an argument that is not exactly a `str`.
    reasons = []
    service = FakeService("one")
    service.hold = lambda reason: reasons.append(reason) or True
    assert KeepAwake([service]).hold()
    in_language("tr", {"common.message.downloading": "İndiriliyor"})
    assert KeepAwake([service]).hold()
    assert reasons == ["Downloading", "İndiriliyor"]
    assert [type(reason) for reason in reasons] == [str, str]


def test_no_service_is_logged_once(capsys):
    keep = KeepAwake([FakeService("one", works=False)])
    assert not keep.hold()
    assert not keep.hold()
    assert capsys.readouterr().out.count("no service to keep") == 1


def test_a_service_that_fails_is_logged_once(capsys):
    keep = KeepAwake([FakeService("one", error=RuntimeError("no bus"))])
    assert not keep.hold()
    assert not keep.hold()
    assert capsys.readouterr().out.count("one failed") == 1


def test_a_release_that_fails_does_not_stay_held():
    service = FakeService("one")
    keep = KeepAwake([service])
    assert keep.hold()
    service.error = RuntimeError("bus is gone")
    keep.release()
    assert not keep.held
    service.error = None
    assert keep.hold()


@pytest.mark.skipif(sys.platform != "linux", reason="Linux services")
def test_the_linux_services_in_order():
    assert [service.name for service in system_services()] == [
        "org.freedesktop.PowerManagement",
        "org.gnome.SessionManager",
        "systemd-inhibit",
    ]


@pytest.mark.skipif(sys.platform != "linux", reason="Linux services")
def test_the_last_try_ends_with_its_pipe(monkeypatch, tmp_path):
    """The hold must also end when wLib is killed: its end of the pipe closes."""
    tool = tmp_path / "systemd-inhibit"
    tool.write_text('#!/bin/sh\nshift 3\nexec "$@"\n')
    tool.chmod(0o755)
    monkeypatch.setattr("core.keep_awake.host_which", lambda _name: str(tool))
    service = system_services()[-1]
    assert service.hold("Downloading")
    process = service._process
    assert process.poll() is None
    service.release()
    assert process.returncode == 0

    tool.write_text("#!/bin/sh\nexit 1\n")
    assert not service.hold("Downloading")


class Queue:
    def __init__(self):
        self.on = True
        self.running = 1
        self.battery = False
        self.service = FakeService("one")
        self.keep = KeepAwake([self.service])
        self.control = DownloadKeepAwake(
            lambda: self.on,
            lambda: self.running > 0,
            lambda: self.battery,
            self.keep,
            run_thread=False,
        )
        self.control.setting_changed()

    @property
    def held(self):
        self.control.check()
        return self.keep.held


def test_only_a_running_download_holds():
    # Paused, held, retry and seeding jobs are not `running` in the queue.
    queue = Queue()
    assert queue.held
    queue.running = 0
    assert not queue.held
    queue.running = 2
    assert queue.held


def test_battery_and_setting():
    queue = Queue()
    assert queue.held
    queue.battery = True
    assert not queue.held
    queue.battery = None  # unknown counts as mains
    assert queue.held
    queue.on = False
    queue.control.setting_changed()
    assert not queue.held


def test_stop_releases():
    queue = Queue()
    assert queue.held
    queue.control.stop()
    assert not queue.keep.held
    assert not queue.held


@pytest.mark.parametrize(
    ("state", "reason", "holds"),
    [
        ("running", "", True),
        ("queued", "", False),
        ("paused", "", False),
        ("held", "game", False),
        ("retry_wait", "", False),
        ("attention", "", False),
        # A torrent that seeds is ready.
        ("ready", "", False),
    ],
)
def test_the_queue_says_what_runs(state, reason, holds):
    from core.api import Api
    from core.downloads.queue import QueueJob

    api = Api()
    api._download_queue._jobs["job"] = QueueJob(
        id="job", kind="torrent", game_id=1, state=state, reason=reason
    )
    assert api._background.keep_awake._downloading() is holds
    api._download_queue._jobs.clear()


def test_the_thread_follows_the_setting_and_ends_with_it():
    service = FakeService("one")
    keep = KeepAwake([service])
    state = {"on": True, "running": True}
    held = threading.Event()
    released = threading.Event()
    original_hold, original_release = service.hold, service.release

    def hold(reason):
        held.set()
        return original_hold(reason)

    def release():
        released.set()
        original_release()

    service.hold, service.release = hold, release
    control = DownloadKeepAwake(
        lambda: state["on"], lambda: state["running"], lambda: False, keep
    )
    control.update()
    assert control._thread is None  # the setting was not read yet: off
    control.setting_changed()
    assert held.wait(5)
    state["running"] = False
    control.update()
    assert released.wait(5)
    thread = control._thread
    state["on"] = False
    control.setting_changed()
    thread.join(5)
    assert not thread.is_alive() and control._thread is None

# SPDX-License-Identifier: GPL-3.0-or-later
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import main


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _fast_lock_wait(monkeypatch: pytest.MonkeyPatch, clock: FakeClock) -> None:
    real_wait = main.wait_for_instance_lock

    def wait(path: str, *, hidden: bool = False) -> object:
        return real_wait(path, clock=clock, sleep=clock.sleep, hidden=hidden)

    monkeypatch.setattr(main, "wait_for_instance_lock", wait)


def _quiet_startup(monkeypatch: pytest.MonkeyPatch, data_dir: Path) -> None:
    monkeypatch.setattr(main, "APP_DATA_DIR", str(data_dir))
    monkeypatch.setattr(main, "restore_ctrl_c", lambda: None)
    monkeypatch.setattr(main, "configure_ssl_certificates", lambda: None)
    monkeypatch.setattr(main.sys, "argv", ["main.py"])


def test_second_launch_ends_its_wait_when_a_starting_copy_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = MagicMock()
    bind = MagicMock(side_effect=[server, None])
    # The first launch has bound the port but answers only on the third ask.
    focus = MagicMock(side_effect=[False, False, True])
    clock = FakeClock()

    class StartupStopped(Exception):
        pass

    def slow_log_setup(_path: str) -> None:
        if setup_log.call_count == 1:
            main.main()
        raise StartupStopped

    setup_log = MagicMock(side_effect=slow_log_setup)
    _quiet_startup(monkeypatch, tmp_path)
    _fast_lock_wait(monkeypatch, clock)
    monkeypatch.setattr(main, "bind_extension_server", bind)
    monkeypatch.setattr(main, "focus_running_instance", focus)
    monkeypatch.setattr(main, "setup_app_log", setup_log)

    with pytest.raises(StartupStopped):
        main.main()

    assert focus.call_count == 3
    # The second launch never reached start_desktop().
    bind.assert_called_once_with()
    setup_log.assert_called_once_with(str(tmp_path))
    assert 4.0 <= clock.now < main.INSTANCE_WAIT_SECONDS


def test_lock_stays_held_after_main_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _quiet_startup(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "start_desktop", lambda _ssl: None)

    main.main()

    assert main.acquire_instance_lock(str(tmp_path)) is None


def test_wait_for_instance_lock_takes_the_lock_once_it_is_freed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    holder = main.acquire_instance_lock(str(tmp_path))
    assert holder is not None
    clock = FakeClock()

    def sleep(seconds: float) -> None:
        clock.sleep(seconds)
        if clock.now >= 3:
            holder.close()

    monkeypatch.setattr(main, "focus_running_instance", lambda **_kind: False)
    result = main.wait_for_instance_lock(str(tmp_path), clock=clock, sleep=sleep)

    assert not isinstance(result, main.InstanceWait)
    result.close()
    assert 3 <= clock.now < 4
    assert set(clock.sleeps) == {0.25}


def test_wait_for_instance_lock_stops_when_the_other_copy_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    holder = main.acquire_instance_lock(str(tmp_path))
    assert holder is not None
    clock = FakeClock()
    asked: list[float] = []

    def focus(*, hidden: bool = False) -> bool:
        asked.append(clock.now)
        return len(asked) == 4

    monkeypatch.setattr(main, "focus_running_instance", focus)
    try:
        result = main.wait_for_instance_lock(
            str(tmp_path), clock=clock, sleep=clock.sleep
        )
    finally:
        holder.close()

    assert result is main.InstanceWait.FOCUSED
    # Asked at once, then about every two seconds.
    assert asked == [0.0, 2.0, 4.0, 6.0]


def test_wait_for_instance_lock_focuses_a_running_window_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    holder = main.acquire_instance_lock(str(tmp_path))
    assert holder is not None
    clock = FakeClock()
    monkeypatch.setattr(main, "focus_running_instance", lambda **_kind: True)
    try:
        result = main.wait_for_instance_lock(
            str(tmp_path), clock=clock, sleep=clock.sleep
        )
    finally:
        holder.close()

    assert result is main.InstanceWait.FOCUSED
    assert clock.sleeps == []


def test_wait_for_instance_lock_times_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    holder = main.acquire_instance_lock(str(tmp_path))
    assert holder is not None
    clock = FakeClock()
    monkeypatch.setattr(main, "focus_running_instance", lambda **_kind: False)
    try:
        result = main.wait_for_instance_lock(
            str(tmp_path), timeout=45.0, clock=clock, sleep=clock.sleep
        )
    finally:
        holder.close()

    assert result is main.InstanceWait.TIMED_OUT
    assert 45.0 <= clock.now < 45.5


def test_second_launch_reports_a_copy_that_does_not_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    holder = main.acquire_instance_lock(str(tmp_path))
    assert holder is not None
    shown: list[str] = []
    start = MagicMock()
    _quiet_startup(monkeypatch, tmp_path)
    _fast_lock_wait(monkeypatch, FakeClock())
    monkeypatch.setattr(main, "focus_running_instance", lambda **_kind: False)
    monkeypatch.setattr(main, "show_fatal_startup_error", shown.append)
    monkeypatch.setattr(main, "start_desktop", start)
    try:
        with pytest.raises(SystemExit) as exit_info:
            main.main()
    finally:
        holder.close()

    assert exit_info.value.code == 1
    assert shown == [main.STILL_CLOSING_MESSAGE]
    assert "still running or closing" in shown[0]
    start.assert_not_called()


def test_restart_after_update_waits_for_the_old_pid_then_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core import app_update

    holder = main.acquire_instance_lock(str(tmp_path))
    assert holder is not None
    events: list[str] = []
    clock = FakeClock()

    def wait_for_pid(pid: int) -> bool:
        events.append(f"pid {pid}")
        # The old process has exited, but its lock is freed a moment later.
        return True

    def sleep(seconds: float) -> None:
        clock.sleep(seconds)
        if clock.now >= 1 and not holder.closed:
            events.append("lock freed")
            holder.close()

    real_wait = main.wait_for_instance_lock

    def start(_ssl: object) -> None:
        events.append("start")
        return None

    _quiet_startup(monkeypatch, tmp_path)
    monkeypatch.setattr(main.sys, "argv", ["wlib", app_update.AFTER_UPDATE_ARG, "4242"])
    monkeypatch.setattr(app_update, "wait_for_pid_exit", wait_for_pid)
    monkeypatch.setattr(
        main,
        "wait_for_instance_lock",
        lambda path, *, hidden: real_wait(
            path, clock=clock, sleep=sleep, hidden=hidden
        ),
    )
    monkeypatch.setattr(main, "focus_running_instance", lambda **_kind: False)
    monkeypatch.setattr(main, "start_desktop", start)

    main.main()

    assert events == ["pid 4242", "lock freed", "start"]


def test_staged_update_starts_while_the_lock_is_still_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    held_during_update: list[bool] = []

    def finish_update() -> None:
        probe = main.acquire_instance_lock(str(tmp_path))
        held_during_update.append(probe is None)
        if probe is not None:
            probe.close()

    _quiet_startup(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "start_desktop", lambda _ssl: finish_update)

    main.main()

    assert held_during_update == [True]


def test_main_arms_the_exit_watchdog_after_a_normal_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core import exit_watchdog

    arm = MagicMock(return_value=True)
    finish_update = MagicMock(side_effect=lambda: arm.assert_not_called())
    _quiet_startup(monkeypatch, tmp_path)
    monkeypatch.setattr(exit_watchdog, "arm", arm)
    monkeypatch.setattr(main, "start_desktop", lambda _ssl: finish_update)

    main.main()

    finish_update.assert_called_once_with()
    arm.assert_called_once_with(str(tmp_path / "logs" / "wlib.log"))


def test_main_arms_the_exit_watchdog_when_startup_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core import exit_watchdog

    arm = MagicMock(return_value=True)

    def fail(_ssl: object) -> None:
        raise RuntimeError("webview failed")

    _quiet_startup(monkeypatch, tmp_path)
    monkeypatch.setattr(exit_watchdog, "arm", arm)
    monkeypatch.setattr(main, "start_desktop", fail)

    with pytest.raises(RuntimeError, match="webview failed"):
        main.main()

    arm.assert_called_once_with(str(tmp_path / "logs" / "wlib.log"))


posix_only = pytest.mark.skipif(
    sys.platform == "win32", reason="fcntl locks are POSIX only"
)


@posix_only
@pytest.mark.parametrize("code", ["ENOLCK", "EOPNOTSUPP", "ENOSYS"])
def test_data_folder_without_lock_support_still_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str
) -> None:
    import errno
    import fcntl

    def no_locks(_fd: int, _op: int) -> None:
        raise OSError(getattr(errno, code), "locks not supported")

    monkeypatch.setattr(fcntl, "flock", no_locks)
    lock = main.acquire_instance_lock(str(tmp_path))
    assert lock is not None
    lock.close()


@posix_only
def test_data_folder_held_by_another_copy_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import errno
    import fcntl

    def held(_fd: int, _op: int) -> None:
        raise BlockingIOError(errno.EWOULDBLOCK, "held")

    monkeypatch.setattr(fcntl, "flock", held)
    assert main.acquire_instance_lock(str(tmp_path)) is None

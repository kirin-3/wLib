# SPDX-License-Identifier: GPL-3.0-or-later
"""Launch commands around `launch_tracked()` and the Steam runner."""

from __future__ import annotations

import shlex
import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from core.database import init_db, update_setting
from core.game_launch import REVIEW_GAME_ERROR, REVIEW_GLOBAL_ERROR, launch_tracked


@pytest.fixture(autouse=True)
def _library_db():
    init_db()


def _quote(value: str) -> str:
    return f'"{value}"' if sys.platform == "win32" else shlex.quote(value)


def _logger(tmp_path: Path) -> tuple[Path, Path]:
    """A script that appends its argument (and the play seconds) to a log."""
    script = tmp_path / "log.py"
    log = tmp_path / "order.log"
    _ = script.write_text(
        "import os, sys\n"
        "seconds = os.environ.get('WLIB_PLAY_SECONDS', '')\n"
        "open(sys.argv[1], 'a').write(sys.argv[2] + (':' + seconds if seconds else '') + '\\n')\n"
        "sys.exit(int(sys.argv[3]) if len(sys.argv) > 3 else 0)\n"
    )
    return script, log


def _line(script: Path, log: Path, label: str, code: int = 0) -> str:
    parts = [sys.executable, str(script), str(log), label]
    if code:
        parts.append(str(code))
    return " ".join(_quote(part) for part in parts)


def _game(tmp_path: Path, **fields: object) -> dict[str, object]:
    exe = tmp_path / "game" / "game.sh"
    exe.parent.mkdir(exist_ok=True)
    _ = exe.write_text("")
    return {
        "id": 7,
        "title": "Cmd Game",
        "version": "1.0",
        "exe_path": str(exe),
        **fields,
    }


def _patch_game(monkeypatch: pytest.MonkeyPatch, game: dict[str, object]) -> MagicMock:
    monkeypatch.setattr("core.database.get_all_games", lambda: [game])
    monkeypatch.setattr("core.database.list_game_launch_targets", lambda _: [])
    monkeypatch.setattr("core.database.start_play_session", lambda *_: 42)
    record = MagicMock(return_value="1.0")
    monkeypatch.setattr("core.database.record_play_tick", record)
    return record


def _launcher(log: Path, delta: int = 90) -> MagicMock:
    launcher = MagicMock()

    def launch(*_args: object, **kwargs: object) -> dict[str, object]:
        with log.open("a") as handle:
            _ = handle.write("game\n")
        callback = kwargs["on_exit_callback"]
        assert callable(callback)
        # One run tick, then the final exit (as after Stop).
        callback(delta - 30, False)
        callback(30, True)
        return {"success": True}

    launcher.launch.side_effect = launch
    return launcher


def test_commands_run_in_order_around_the_game(tmp_path, monkeypatch):
    script, log = _logger(tmp_path)
    game = _game(
        tmp_path,
        pre_launch_command=_line(script, log, "game-before"),
        post_exit_command=_line(script, log, "game-after"),
    )
    _patch_game(monkeypatch, game)
    update_setting("pre_launch_command", _line(script, log, "global-before"))
    update_setting("post_exit_command", _line(script, log, "global-after"))
    done = threading.Event()

    result = launch_tracked(
        _launcher(log), 7, {"exe_path": game["exe_path"]}, after_commands_done=done
    )

    assert result["success"]
    assert done.wait(30)
    assert log.read_text().splitlines() == [
        "global-before",
        "game-before",
        "game",
        "game-after:90",
        "global-after:90",
    ]


@pytest.mark.parametrize(("started", "expected"), [("old", "0.5"), ("game", "1.0")])
def test_commands_get_the_version_that_starts(tmp_path, monkeypatch, started, expected):
    script, log = tmp_path / "version.py", tmp_path / "version.log"
    _ = script.write_text(
        "import os, sys\n"
        "open(sys.argv[1], 'a').write(os.environ['WLIB_GAME_VERSION'] + '\\n')\n"
    )
    line = " ".join(_quote(part) for part in (sys.executable, str(script), str(log)))
    old = tmp_path / "old" / "game.sh"
    old.parent.mkdir()
    _ = old.write_text("")
    game = _game(
        tmp_path,
        pre_launch_command=line,
        post_exit_command=line,
        launch_targets=[
            {"id": 3, "exe_path": str(old), "version": "0.5", "version_kind": "kept"}
        ],
    )
    _patch_game(monkeypatch, game)
    done = threading.Event()

    result = launch_tracked(
        _launcher(tmp_path / "order.log"),
        7,
        {"exe_path": str(tmp_path / started / "game.sh")},
        after_commands_done=done,
    )

    assert result["success"]
    assert done.wait(30)
    assert log.read_text().split() == [expected, expected]


def test_a_failed_before_command_stops_the_launch(tmp_path, monkeypatch):
    script = tmp_path / "fail.py"
    _ = script.write_text("print('mount failed')\nraise SystemExit(2)\n")
    game = _game(
        tmp_path, pre_launch_command=_quote(sys.executable) + " " + _quote(str(script))
    )
    _patch_game(monkeypatch, game)
    launcher = MagicMock()
    done = threading.Event()

    result = launch_tracked(
        launcher, 7, {"exe_path": game["exe_path"]}, after_commands_done=done
    )

    assert result["success"] is False
    assert result["code"] == "launch_command_failed"
    assert "exit code 2" in str(result["error"])
    assert "mount failed" in str(result["error"])
    launcher.launch.assert_not_called()
    assert done.is_set()


def test_an_after_failure_warns_and_keeps_the_playtime(tmp_path, monkeypatch):
    script, log = _logger(tmp_path)
    game = _game(tmp_path, post_exit_command=_line(script, log, "after", code=1))
    record = _patch_game(monkeypatch, game)
    warnings: list[str] = []
    ticks: list[dict[str, object]] = []
    done = threading.Event()

    result = launch_tracked(
        _launcher(log, delta=1800),
        7,
        {"exe_path": game["exe_path"]},
        ticks.append,
        on_warning=warnings.append,
        after_commands_done=done,
    )

    assert result["success"]
    assert done.wait(30)
    assert record.call_args_list[-1].args == (7, 42, 30, True)
    assert sum(int(str(tick["delta"])) for tick in ticks) == 1800
    assert warnings == ["After exit command failed (exit code 1)"]


@pytest.mark.parametrize("level", ["game", "global"])
def test_commands_under_review_stop_the_launch(tmp_path, monkeypatch, level):
    script, log = _logger(tmp_path)
    fields: dict[str, object] = {}
    if level == "game":
        fields = {
            "pre_launch_command": _line(script, log, "x"),
            "launch_commands_review": 1,
        }
    else:
        update_setting("post_exit_command", _line(script, log, "x"))
        update_setting("launch_commands_review", "1")
    game = _game(tmp_path, **fields)
    _patch_game(monkeypatch, game)
    launcher = MagicMock()

    result = launch_tracked(launcher, 7, {"exe_path": game["exe_path"]})

    assert result == {
        "success": False,
        "code": "launch_commands_review",
        "error": REVIEW_GAME_ERROR if level == "game" else REVIEW_GLOBAL_ERROR,
        "open": "game" if level == "game" else "settings",
    }
    launcher.launch.assert_not_called()
    assert not log.exists()


def test_a_review_mark_without_commands_does_not_stop(tmp_path, monkeypatch):
    game = _game(tmp_path, launch_commands_review=1)
    _patch_game(monkeypatch, game)
    update_setting("launch_commands_review", "1")
    launcher = MagicMock()
    launcher.launch.return_value = {"success": True}
    assert launch_tracked(launcher, 7, {"exe_path": game["exe_path"]})["success"]


@pytest.mark.skipif(sys.platform == "win32", reason="the Steam runner is Linux only")
def test_the_steam_runner_runs_the_commands(tmp_path, monkeypatch):
    from core import database, launcher as launcher_module, steam_runner

    script, log = _logger(tmp_path)
    game = _game(
        tmp_path,
        pre_launch_command=_line(script, log, "before"),
        post_exit_command=_line(script, log, "after"),
        launch_mode="native",
    )
    _patch_game(monkeypatch, game)
    monkeypatch.setattr(database, "init_db", lambda: None)
    monkeypatch.setattr(database, "get_game", lambda _: game)
    monkeypatch.setattr(steam_runner, "_window_request", lambda *_args, **_kw: None)
    monkeypatch.setattr(steam_runner, "report_error", lambda *_: None)
    monkeypatch.setattr(steam_runner, "create_record", lambda _: True)
    monkeypatch.setattr(steam_runner, "remove_record", lambda _: None)
    monkeypatch.setattr(launcher_module, "Launcher", lambda: _launcher(log))

    assert steam_runner.run(7) == 0
    # The runner stays until the After exit command ended.
    assert log.read_text().splitlines() == ["before", "game", "after:90"]


def test_a_second_play_while_a_before_command_runs_is_refused(tmp_path, monkeypatch):
    """Windows has no run lock: a second Play during a long Before command
    must not run the command and start the game again."""
    gate = tmp_path / "gate"
    started = tmp_path / "started"
    script = tmp_path / "wait.py"
    _ = script.write_text(
        "import os, sys, time\n"
        f"open({str(started)!r}, 'w').close()\n"
        f"while not os.path.exists({str(gate)!r}):\n"
        "    time.sleep(0.02)\n"
    )
    game = _game(
        tmp_path, pre_launch_command=_quote(sys.executable) + " " + _quote(str(script))
    )
    _patch_game(monkeypatch, game)
    # No run lock, as on Windows.
    monkeypatch.setattr("core.game_run_lock.acquire_launch_lock", lambda _id: None)
    monkeypatch.setattr("core.host_platform.is_linux", lambda: False)
    log = tmp_path / "order.log"
    launcher = _launcher(log)
    results: list[object] = []
    first = threading.Thread(
        target=lambda: results.append(
            launch_tracked(launcher, 7, {"exe_path": game["exe_path"]})
        )
    )
    first.start()
    try:
        for _ in range(500):
            if started.exists():
                break
            threading.Event().wait(0.02)
        assert started.exists()
        second = launch_tracked(launcher, 7, {"exe_path": game["exe_path"]})
        assert second["success"] is False and second["code"] == "starting"
    finally:
        _ = gate.write_text("")
        first.join(30)
    assert results and results[0]["success"]  # type: ignore[index]
    assert launcher.launch.call_count == 1
    # The guard is released: the next Play may start again.
    _ = gate.write_text("")
    assert launch_tracked(launcher, 7, {"exe_path": game["exe_path"]})["success"]

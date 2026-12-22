# SPDX-License-Identifier: GPL-3.0-or-later
"""core/launch_commands.py: split rules, placeholders, environment and runs."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from core import launch_commands
from core.launch_commands import (
    CommandContext,
    LaunchCommandError,
    build_invocation,
    commands_for,
    normalize_command,
    run_command,
    split_command,
    split_windows,
)
from core.host_platform import host_command


def _context(folder: Path, title: str = "My Game") -> CommandContext:
    return CommandContext(
        game_id=7,
        title=title,
        version="1.2",
        game_exe=str(folder / "game.exe"),
    )


def _python_line(script: Path, *args: str) -> str:
    """A command line that runs `script` with this Python, for both split rules."""
    parts = [sys.executable, str(script), *args]
    if sys.platform == "win32":
        return " ".join(f'"{part}"' for part in parts)
    return " ".join(_posix_quote(part) for part in parts)


def _posix_quote(value: str) -> str:
    import shlex

    return shlex.quote(value)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (
            r'"C:\Program Files\Tool\tool.exe" a b',
            [r"C:\Program Files\Tool\tool.exe", "a", "b"],
        ),
        (r"C:\dir\x.exe C:\path\to\file", [r"C:\dir\x.exe", r"C:\path\to\file"]),
        (r'x "a b" c', ["x", "a b", "c"]),
        (r"x a\"b", ["x", 'a"b']),
        (r'x "a\\" b', ["x", "a\\", "b"]),
        (r"x a\\\"b", ["x", 'a\\"b']),
        (r'x "say ""hi"""', ["x", 'say "hi"']),
        (r'x "%game_dir%\save" C:\backup', ["x", r"%game_dir%\save", r"C:\backup"]),
        ("   ", []),
    ],
)
def test_windows_split_rules(line: str, expected: list[str]):
    assert split_windows(line) == expected


def test_unclosed_quotes_are_refused_on_both_hosts():
    with pytest.raises(LaunchCommandError, match="quote is not closed"):
        _ = split_command('notify-send "Game started', windows=False)
    with pytest.raises(LaunchCommandError, match="quote is not closed"):
        _ = split_command('notify "Game started', windows=True)
    with pytest.raises(LaunchCommandError, match="quote is not closed"):
        _ = split_command('"C:\\tool.exe', windows=True)


def test_normalize_command_rules():
    assert (
        normalize_command("  notify-send done  ", windows=False) == "notify-send done"
    )
    assert normalize_command("", windows=False) == ""
    assert normalize_command(None) == ""
    with pytest.raises(LaunchCommandError, match="too long"):
        _ = normalize_command("x" * 2001, windows=False)
    assert normalize_command("x" * 2000, windows=False) == "x" * 2000
    with pytest.raises(LaunchCommandError, match="one line"):
        _ = normalize_command("a\nb", windows=False)
    with pytest.raises(LaunchCommandError, match="no program"):
        _ = normalize_command("FOO=1", windows=False)
    with pytest.raises(LaunchCommandError):
        _ = normalize_command(5)


def test_placeholders_after_the_split_keep_spaces(tmp_path: Path):
    folder = tmp_path / "My Game"
    argv, env = build_invocation(
        "LANG=C DEST=%game_dir%/out cp -r %game_dir%/save /backup",
        _context(folder),
        play_seconds=90,
        windows=False,
    )
    assert argv == ["cp", "-r", f"{folder}/save", "/backup"]
    assert env["LANG"] == "C"
    assert env["DEST"] == f"{folder}/out"
    assert env["WLIB_GAME_ID"] == "7"
    assert env["WLIB_GAME_TITLE"] == "My Game"
    assert env["WLIB_GAME_VERSION"] == "1.2"
    assert env["WLIB_GAME_DIR"] == str(folder)
    assert env["WLIB_GAME_EXE"] == str(folder / "game.exe")
    assert env["WLIB_PLAY_SECONDS"] == "90"
    _, before_env = build_invocation("x", _context(folder), windows=False)
    assert "WLIB_PLAY_SECONDS" not in before_env


def test_commands_for_runs_global_then_game_before_and_reverse_after():
    game = {"pre_launch_command": "game-before", "post_exit_command": "game-after"}
    settings = {"pre_launch_command": "all-before", "post_exit_command": "all-after"}
    assert commands_for(game, settings, "before") == [
        ("global", "all-before"),
        ("game", "game-before"),
    ]
    assert commands_for(game, settings, "after") == [
        ("game", "game-after"),
        ("global", "all-after"),
    ]
    assert commands_for({}, {"pre_launch_command": "  "}, "before") == []


def test_exit_zero_sees_the_environment_and_runs_in_the_game_folder(tmp_path: Path):
    folder = tmp_path / "Game Dir"
    folder.mkdir()
    script = tmp_path / "write.py"
    _ = script.write_text(
        "import os, sys\n"
        "open(sys.argv[1], 'w').write(os.getcwd() + '|' + os.environ['WLIB_PLAY_SECONDS'] + '|' + os.environ['EXTRA'])\n"
    )
    out = tmp_path / "out.txt"
    line = "EXTRA=yes " + _python_line(script, str(out))
    result = run_command(line, _context(folder), "after", play_seconds=90)
    assert result.ok and result.exit_code == 0
    cwd, seconds, extra = out.read_text().split("|")
    assert Path(cwd).resolve() == folder.resolve()
    assert seconds == "90" and extra == "yes"


def test_exit_two_keeps_the_last_five_lines(tmp_path: Path):
    script = tmp_path / "fail.py"
    _ = script.write_text(
        "import sys\nfor n in range(8): print(f'line {n}')\nprint('mount failed')\nsys.exit(2)\n"
    )
    result = run_command(_python_line(script), _context(tmp_path), "before")
    assert not result.ok
    assert result.exit_code == 2
    assert result.tail == ["line 4", "line 5", "line 6", "line 7", "mount failed"]
    message = result.message("before")
    assert message.startswith("Before launch command failed (exit code 2)")
    assert message.endswith("mount failed")


def test_a_program_that_is_missing_reports_a_start_failure(tmp_path: Path):
    result = run_command("wlib-no-such-program-here --x", _context(tmp_path), "before")
    assert not result.ok and result.reason == "start_failed"
    assert result.message("before").startswith("Before launch command could not start")


@pytest.mark.skipif(
    sys.platform == "win32", reason="checks the child pid with POSIX signals"
)
def test_timeout_ends_the_command_and_its_children(tmp_path: Path):
    script = tmp_path / "hang.py"
    pid_file = tmp_path / "child.pid"
    _ = script.write_text(
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
        "print('started', flush=True)\n"
        "time.sleep(60)\n"
    )
    started = time.monotonic()
    result = run_command(_python_line(script), _context(tmp_path), "before", timeout=2)
    assert time.monotonic() - started < 20
    assert not result.ok and result.reason == "timeout"
    assert result.tail == ["started"]
    assert "did not finish in 5 minutes" in result.message("before")
    child = int(pid_file.read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        pytest.fail("the child process of the timed out command still runs")


@pytest.mark.skipif(sys.platform == "win32", reason="Flatpak runs only on Linux")
def test_commands_run_on_the_host_in_flatpak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flatpak_host: None
):
    commands: list[list[str]] = []

    def spy(cmd: Sequence[str], **kwargs: Any) -> list[str]:
        commands.append(host_command(cmd, **kwargs))
        return commands[-1]

    monkeypatch.setattr(launch_commands, "is_flatpak", lambda: True)
    monkeypatch.setattr(launch_commands, "host_command", spy)
    result = run_command("sh -c 'echo hi'", _context(tmp_path), "after")
    assert result.ok and result.tail == ["hi"]
    assert "flatpak-spawn" in commands[0]
    assert f"--directory={tmp_path}" in commands[0]


@pytest.mark.skipif(sys.platform == "win32", reason="Flatpak runs only on Linux")
def test_a_failed_command_is_a_failure_in_flatpak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, flatpak_host: None
):
    """The host supervisor used to end with 0, so the game started anyway."""
    monkeypatch.setattr(launch_commands, "is_flatpak", lambda: True)
    result = run_command(
        "sh -c 'echo mount failed; exit 3'", _context(tmp_path), "before"
    )
    assert not result.ok
    assert result.exit_code == 3
    assert result.tail == ["mount failed"]

    missing = run_command("wlib-no-such-program-here", _context(tmp_path), "before")
    assert not missing.ok and missing.exit_code
    assert "wlib-no-such-program-here" in missing.message("before")

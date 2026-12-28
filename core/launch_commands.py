# SPDX-License-Identifier: GPL-3.0-or-later
"""Before-launch and after-exit commands (library-features, design 4 and 5).

A command is one line the user typed. It is split into arguments before the
placeholders are replaced, so a path with spaces stays one argument: POSIX
shell rules on Linux, the Windows command-line rules (`CommandLineToArgvW`)
on Windows. No shell runs. Leading `VAR=value` arguments set environment
variables. Commands always run on the host (`host_command()` in Flatpak),
with the cleaned host environment, never in the game sandbox or Wine.
"""

from __future__ import annotations

import collections
import logging
import os
import re
import shlex
import signal
import subprocess
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal, cast

from core.host_platform import (
    host_command,
    host_tool_env,
    is_flatpak,
    is_windows,
    no_console_window,
)
from core.messages import msg, msg_join

logger = logging.getLogger(__name__)

COMMAND_MAX = 2000
TIMEOUT_SECONDS = 300
TAIL_LINES = 5
# Lines kept in memory for the tail; every line also goes to the app log.
_KEPT_LINES = 200
_LOGGED_LINES = 2000
_ENV_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")

CommandKind = Literal["before", "after"]
KIND_LABELS: dict[CommandKind, str] = {
    "before": "Before launch",  # i18n-ignore: for the log
    "after": "After exit",  # i18n-ignore: for the log
}


class LaunchCommandError(ValueError):
    """A command line that cannot be split or is too long."""


def split_windows(line: str) -> list[str]:
    """Split like `CommandLineToArgvW`: the program name ends at the first
    space outside quotes and keeps its backslashes; in later arguments, 2n
    backslashes before a quote give n backslashes and toggle quoting, 2n+1
    give n backslashes and a literal quote, and `""` inside quotes is a
    literal quote. An unclosed quote is refused here (Windows accepts it)."""
    args: list[str] = []
    i, length = 0, len(line)
    while i < length and line[i] in " \t":
        i += 1
    if i >= length:
        return []
    # Program name: quotes toggle, backslashes are plain characters.
    current: list[str] = []
    quoted = False
    while i < length and (quoted or line[i] not in " \t"):
        if line[i] == '"':
            quoted = not quoted
        else:
            current.append(line[i])
        i += 1
    if quoted:
        raise LaunchCommandError(msg("game.commands.quote_is_not_closed"))
    args.append("".join(current))
    while True:
        while i < length and line[i] in " \t":
            i += 1
        if i >= length:
            return args
        current = []
        quoted = False
        while i < length and (quoted or line[i] not in " \t"):
            char = line[i]
            if char == "\\":
                start = i
                while i < length and line[i] == "\\":
                    i += 1
                count = i - start
                if i < length and line[i] == '"':
                    current.append("\\" * (count // 2))
                    if count % 2:
                        current.append('"')
                        i += 1
                    # An even count leaves the quote to toggle below.
                    continue
                current.append("\\" * count)
                continue
            if char == '"':
                if quoted and i + 1 < length and line[i + 1] == '"':
                    current.append('"')
                    i += 2
                    continue
                quoted = not quoted
                i += 1
                continue
            current.append(char)
            i += 1
        if quoted:
            raise LaunchCommandError(msg("game.commands.quote_is_not_closed"))
        args.append("".join(current))


def split_command(line: str, *, windows: bool | None = None) -> list[str]:
    """The arguments of a command line, for this host's rules."""
    use_windows = is_windows() if windows is None else windows
    if use_windows:
        return split_windows(line)
    try:
        return shlex.split(line, posix=True)
    except ValueError as exc:
        message = str(exc)
        if "quotation" in message:
            raise LaunchCommandError(msg("game.commands.quote_is_not_closed")) from exc
        if "escape" in message:
            raise LaunchCommandError(
                msg("game.commands.line_ends_with_backslash")
            ) from exc
        raise LaunchCommandError(message) from exc


def normalize_command(value: object, *, windows: bool | None = None) -> str:
    """The stored form of a command line: trimmed, `''` for none.

    Raises `LaunchCommandError` with the reason for a value the form must refuse.
    """
    if value is None:
        return ""
    if not isinstance(value, str):
        raise LaunchCommandError(msg("internal.launch_commands.command_must_text"))
    line = value.strip()
    if "\n" in line or "\r" in line:
        raise LaunchCommandError(msg("game.commands.write_the_command"))
    if len(line) > COMMAND_MAX:
        raise LaunchCommandError(
            msg("game.commands.command_is_too_long_characters", max=COMMAND_MAX)
        )
    if not line:
        return ""
    args = split_command(line, windows=windows)
    program = [arg for arg in args if not _ENV_ASSIGNMENT.match(arg)]
    if not program or not program[0].strip():
        raise LaunchCommandError(msg("game.commands.command_names_no_program"))
    return line


@dataclass(frozen=True)
class CommandContext:
    """The launched game and target, for placeholders and `WLIB_*` variables."""

    game_id: int
    title: str
    version: str
    game_exe: str
    game_dir: str = ""

    @property
    def folder(self) -> str:
        return self.game_dir or os.path.dirname(self.game_exe)


def build_invocation(
    line: str,
    context: CommandContext,
    *,
    play_seconds: int | None = None,
    windows: bool | None = None,
) -> tuple[list[str], dict[str, str]]:
    """The argument list and the extra environment of a command line."""
    tokens = split_command(line, windows=windows)

    def expand(token: str) -> str:
        return token.replace("%game_dir%", context.folder).replace(
            "%game_exe%", context.game_exe
        )

    env: dict[str, str] = {
        "WLIB_GAME_ID": str(context.game_id),
        "WLIB_GAME_TITLE": context.title,
        "WLIB_GAME_VERSION": context.version,
        "WLIB_GAME_DIR": context.folder,
        "WLIB_GAME_EXE": context.game_exe,
    }
    if play_seconds is not None:
        env["WLIB_PLAY_SECONDS"] = str(max(0, int(play_seconds)))
    while tokens and _ENV_ASSIGNMENT.match(tokens[0]):
        key, value = tokens.pop(0).split("=", 1)
        env[key] = expand(value)
    argv = [expand(token) for token in tokens]
    if not argv:
        raise LaunchCommandError(msg("game.commands.command_names_no_program"))
    return argv, env


@dataclass
class CommandResult:
    ok: bool
    exit_code: int | None = None
    # "" (it ran), "timeout", "start_failed" or "invalid".
    reason: str = ""
    detail: str = ""
    tail: list[str] = field(default_factory=lambda: [])

    def message(self, kind: CommandKind) -> str:
        """The text the launch error or the warning shows."""
        before = kind == "before"
        if self.reason == "timeout":
            minutes = TIMEOUT_SECONDS // 60
            head = (
                msg("game.message.before_command_timed_out", minutes=minutes)
                if before
                else msg("game.message.after_command_timed_out", minutes=minutes)
            )
        elif self.reason in ("start_failed", "invalid"):
            head = (
                msg("game.message.before_command_not_started", reason=self.detail)
                if before
                else msg("game.message.after_command_not_started", reason=self.detail)
            )
        else:
            head = (
                msg("game.message.before_command_failed", code=self.exit_code)
                if before
                else msg("game.message.after_command_failed", code=self.exit_code)
            )
        # The last lines of the command itself follow.
        return msg_join((head, *self.tail), "\n")


def _kill_tree(process: subprocess.Popen[bytes]) -> None:
    if is_windows():
        try:
            _ = subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(process.pid)],
                capture_output=True,
                timeout=10,
                check=False,
                creationflags=no_console_window(),
            )
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            process.kill()
        except OSError:
            pass
        return

    # The command runs in its own session, so its group holds every child.
    def signal_group(sig: signal.Signals) -> None:
        try:
            os.killpg(process.pid, sig)
        except OSError:
            try:
                process.send_signal(sig)
            except OSError:
                pass

    signal_group(signal.SIGTERM)
    try:
        _ = process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        pass
    # Children that ignored SIGTERM, or outlived the leader.
    signal_group(signal.SIGKILL)
    try:
        _ = process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        pass


def run_command(
    line: str,
    context: CommandContext,
    kind: CommandKind,
    *,
    play_seconds: int | None = None,
    timeout: float = TIMEOUT_SECONDS,
) -> CommandResult:
    """Run one command on the host and wait for it, at most `timeout` seconds."""
    label = KIND_LABELS[kind]
    try:
        argv, extra_env = build_invocation(line, context, play_seconds=play_seconds)
    except LaunchCommandError as exc:
        return CommandResult(ok=False, reason="invalid", detail=str(exc))
    env = {**host_tool_env(), **extra_env}
    cwd = context.folder if os.path.isdir(context.folder) else None
    windows = is_windows()
    cmd = (
        host_command(argv, env=env, cwd=cwd, supervise=True, keep_exit_code=True)
        if is_flatpak()
        else argv
    )
    logger.info("%s command for game %s: %s", label, context.game_id, argv)
    try:
        process = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            cwd=cwd,
            start_new_session=not windows,
            creationflags=no_console_window(),
        )
    except OSError as exc:
        logger.warning("%s command could not start: %s", label, exc)
        reason = str(exc.strerror) if exc.strerror else str(exc)
        return CommandResult(ok=False, reason="start_failed", detail=reason)
    except ValueError as exc:
        return CommandResult(ok=False, reason="start_failed", detail=str(exc))
    kept: collections.deque[str] = collections.deque(maxlen=_KEPT_LINES)

    def read() -> None:
        stream = process.stdout
        if stream is None:
            return
        logged = 0
        while True:
            raw = cast(bytes, stream.readline())
            if not raw:
                break
            text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            kept.append(text)
            if logged < _LOGGED_LINES:
                logger.info("%s output: %s", label, text)
                logged += 1

    reader = threading.Thread(target=read, name="wlib-launch-command", daemon=True)
    reader.start()
    try:
        exit_code = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        logger.warning("%s command ran longer than %ss; ending it", label, timeout)
        _kill_tree(process)
        reader.join(timeout=2)
        return CommandResult(ok=False, reason="timeout", tail=_tail(kept))
    reader.join(timeout=5)
    if exit_code != 0:
        logger.warning("%s command exited with code %s", label, exit_code)
    return CommandResult(ok=exit_code == 0, exit_code=exit_code, tail=_tail(kept))


def _tail(lines: Sequence[str]) -> list[str]:
    return [line for line in lines if line.strip()][-TAIL_LINES:]


def commands_for(
    game: Mapping[str, object], settings: Mapping[str, object], kind: CommandKind
) -> list[tuple[str, str]]:
    """(level, command) pairs in run order: global then game before the
    launch, game then global after the exit. Empty commands are left out."""
    key = "pre_launch_command" if kind == "before" else "post_exit_command"
    pairs = [
        ("global", str(settings.get(key) or "").strip()),
        ("game", str(game.get(key) or "").strip()),
    ]
    if kind == "after":
        pairs.reverse()
    return [(level, line) for level, line in pairs if line]

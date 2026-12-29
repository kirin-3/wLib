import test from "node:test";
import assert from "node:assert/strict";
import { LAUNCH_COMMAND_MAX, launchCommandError, launchCommandExample, launchCommandLaunchError, splitPosix, splitWindows } from "./launchCommands.ts";

test("POSIX split matches shlex for common cases", () => {
  assert.deepEqual(splitPosix(`cp -r "%game_dir%/save" /backup`), ["cp", "-r", "%game_dir%/save", "/backup"]);
  assert.deepEqual(splitPosix(`sh -c 'echo "hi there"'`), ["sh", "-c", 'echo "hi there"']);
  assert.deepEqual(splitPosix(`a\\ b "c\\"d" ''`), ["a b", 'c"d', ""]);
  assert.throws(() => splitPosix(`notify-send "Game started`), /quote is not closed/);
  assert.throws(() => splitPosix(`echo \\`), /backslash/);
});

test("Windows split follows CommandLineToArgvW", () => {
  assert.deepEqual(splitWindows(`"C:\\Program Files\\Tool\\tool.exe" a b`), ["C:\\Program Files\\Tool\\tool.exe", "a", "b"]);
  assert.deepEqual(splitWindows(`x a\\"b`), ["x", 'a"b']);
  assert.deepEqual(splitWindows(`x "a\\\\" b`), ["x", "a\\", "b"]);
  assert.deepEqual(splitWindows(`x "say ""hi"""`), ["x", 'say "hi"']);
  assert.throws(() => splitWindows(`x "open`), /quote is not closed/);
});

test("field validation gives the reason the backend gives", () => {
  assert.equal(launchCommandError("", false), "");
  assert.equal(launchCommandError("notify-send done", false), "");
  assert.equal(launchCommandError(`notify-send "Game started`, false), "A quote is not closed");
  assert.equal(launchCommandError(`notify "x`, true), "A quote is not closed");
  assert.equal(launchCommandError("x".repeat(LAUNCH_COMMAND_MAX), false), "");
  assert.match(launchCommandError("x".repeat(LAUNCH_COMMAND_MAX + 1), false), /too long/);
  assert.equal(launchCommandError("FOO=1", false), "The command names no program");
  assert.equal(launchCommandError("a\nb", false), "Write the command on one line");
});

test("a refused launch names where to review the commands", () => {
  assert.equal(launchCommandLaunchError("already_running", "x"), null);
  assert.deepEqual(launchCommandLaunchError("launch_command_failed", "Before launch command failed (exit code 2)"), {
    message: "Before launch command failed (exit code 2)", open: null,
  });
  assert.equal(launchCommandLaunchError("launch_commands_review", "Review them in the game's Launch tab.", "game")?.open, "game");
  assert.equal(launchCommandLaunchError("launch_commands_review", "Launch commands for every game came from a backup. Review them in Settings → Running games → Launch commands.", "settings")?.open, "settings");
  assert.deepEqual(launchCommandLaunchError("launch_commands_review", "Komutlar bir yedekten geldi.", "settings"), {
    message: "Komutlar bir yedekten geldi.", open: "settings",
  });
});

test("the example commands can be saved", () => {
  for (const windows of [true, false]) {
    for (const field of ["pre_launch_command", "post_exit_command"] as const) {
      assert.equal(launchCommandError(launchCommandExample(field, windows), windows), "");
    }
  }
});

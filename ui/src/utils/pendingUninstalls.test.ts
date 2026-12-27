// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import type { GameRecord, UninstallOptions } from "../services/api";
import { isPendingUninstall, isPendingUninstallRemoval, isPendingVersionUninstall, pendingUninstallCount, scheduleUninstall, settleUninstalls, withPendingUninstall } from "./pendingUninstalls.ts";
import { dismissToast, runNewestUndo, toasts } from "./toast.ts";

const game = (id: number, exe = "/lib/Game/Game.exe"): GameRecord => ({ id, title: `Game ${id}`, exe_path: exe });
const keep: UninstallOptions = { backup_saves: true, remove_from_library: false };
const flush = async () => {
  for (let i = 0; i < 12; i++) await new Promise<void>((resolve) => queueMicrotask(resolve));
};

test("the game changes at once to Owned and Not installed, and Undo leaves it as it was", async () => {
  let calls = 0;
  const target: GameRecord = { ...game(1), ownership: "unknown" };
  scheduleUninstall([target], keep, async () => { calls++; return { success: true }; });
  assert.equal(isPendingUninstall(1), true);
  assert.equal(withPendingUninstall(target).exe_path, "");
  assert.equal(withPendingUninstall(target).ownership, "owned");
  assert.equal(isPendingUninstallRemoval(1), false);
  await runNewestUndo();
  assert.equal(isPendingUninstall(1), false);
  assert.equal(withPendingUninstall(target).exe_path, "/lib/Game/Game.exe");
  assert.equal(withPendingUninstall(target).ownership, "unknown");
  assert.equal(calls, 0);
});

test("expiry calls uninstall once for every game and settles on reload", async (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  const calls: [number[], UninstallOptions][] = [];
  const options: UninstallOptions = { backup_saves: false, remove_from_library: true };
  scheduleUninstall([game(2), game(3)], options, async (ids, opts) => {
    calls.push([ids, opts]);
    return { success: true, uninstalled: 2, failed: 0, results: ids.map((id) => ({ game_id: id, success: true, error: "" })) };
  });
  assert.equal(isPendingUninstallRemoval(2), true);
  context.mock.timers.tick(8000);
  await flush();
  assert.deepEqual(calls, [[[2, 3], options]]);
  // A list fetched before the uninstall still has the games.
  settleUninstalls([game(2), game(3)]);
  assert.equal(isPendingUninstall(2), true);
  settleUninstalls([]);
  assert.equal(isPendingUninstall(2), false);
  assert.equal(isPendingUninstall(3), false);
});

test("a failed game comes back and an error toast names the reason", async (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  scheduleUninstall([game(4), game(5)], keep, async () => ({
    success: false,
    uninstalled: 1,
    failed: 1,
    error: "Save backup failed",
    results: [
      { game_id: 4, success: true, error: "" },
      { game_id: 5, success: false, error: "Save backup failed, so nothing was deleted: disk full" },
    ],
  }));
  context.mock.timers.tick(8000);
  await flush();
  assert.equal(isPendingUninstall(5), false);
  assert.equal(isPendingUninstall(4), true);
  assert.ok(toasts.some((toast) => toast.type === "error" && toast.message === "Could not uninstall 1 game. Save backup failed, so nothing was deleted: disk full"));
  settleUninstalls([game(4, "")]);
  assert.equal(isPendingUninstall(4), false);
  for (const toast of [...toasts]) dismissToast(toast.id);
});

test("a cleanup warning on an uninstalled game shows a toast that names the kept folder", async (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  const warning = "The game was uninstalled, but its files could not be deleted: disk full. They were kept in /games/.wlib-uninstall-1. Delete that folder.";
  scheduleUninstall([game(6)], keep, async () => ({
    success: true,
    uninstalled: 1,
    failed: 0,
    results: [{ game_id: 6, success: true, error: "", trash: "kept", warning }],
  }));
  context.mock.timers.tick(8000);
  await flush();
  // The uninstall counts: the game stays changed and no failure toast shows.
  assert.equal(isPendingUninstall(6), true);
  assert.ok(!toasts.some((toast) => toast.message.startsWith("Could not uninstall")));
  assert.ok(toasts.some((toast) => toast.type === "error" && toast.message === warning));
  settleUninstalls([game(6, "")]);
  for (const toast of [...toasts]) dismissToast(toast.id);
});

test("undoing a version uninstall keeps the default installed and restores the target", async () => {
  const original = { ...game(91), launch_targets: [{ id: 12, label: "v1" }] };
  let calls = 0;
  scheduleUninstall([original], { ...keep, target_id: 12 }, async () => { calls++; return { success: true }; });
  assert.equal(withPendingUninstall(original).exe_path, original.exe_path);
  assert.deepEqual(withPendingUninstall(original).launch_targets, []);
  await runNewestUndo();
  assert.deepEqual(withPendingUninstall(original), original);
  assert.equal(calls, 0);
});

const versions = (id: number): GameRecord => ({
  ...game(id),
  launch_targets: [{ id: 21, label: "v0.8" }, { id: 22, label: "v0.7" }],
}) as GameRecord;
const shownVersions = (record: GameRecord) => (withPendingUninstall(record).launch_targets ?? []).map((target) => target.id);

test("two versions of one game are both uninstalled, one after the other", async (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  const record = versions(92);
  const started: number[] = [];
  const finish: (() => void)[] = [];
  const run = async (_ids: number[], options: UninstallOptions) => {
    started.push(options.target_id!);
    await new Promise<void>((resolve) => finish.push(resolve));
    return { success: true, results: [{ game_id: 92, success: true, error: "" }] };
  };
  scheduleUninstall([record], { ...keep, target_id: 21 }, run);
  scheduleUninstall([record], { ...keep, target_id: 22 }, run);
  // The same version again changes nothing.
  scheduleUninstall([record], { ...keep, target_id: 22 }, run);
  assert.deepEqual(toasts.filter((toast) => toast.undo).map((toast) => toast.message), ["Game 92 · v0.8 uninstalled.", "Game 92 · v0.7 uninstalled."]);
  assert.deepEqual(shownVersions(record), []);
  assert.equal(pendingUninstallCount(), 1);
  context.mock.timers.tick(8000);
  await flush();
  assert.deepEqual(started, [21]);
  finish[0]!();
  await flush();
  assert.deepEqual(started, [21, 22]);
  finish[1]!();
  await flush();
  assert.equal(pendingUninstallCount(), 0);
});

test("Undo brings back only its own version", async (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  const record = versions(93);
  const removed: number[] = [];
  const run = async (_ids: number[], options: UninstallOptions) => {
    removed.push(options.target_id!);
    return { success: true, results: [{ game_id: 93, success: true, error: "" }] };
  };
  scheduleUninstall([record], { ...keep, target_id: 21 }, run);
  scheduleUninstall([record], { ...keep, target_id: 22 }, run);
  await runNewestUndo();
  assert.deepEqual(shownVersions(record), [22]);
  assert.equal(isPendingVersionUninstall(93, 21), true);
  context.mock.timers.tick(8000);
  await flush();
  assert.deepEqual(removed, [21]);
});

test("the whole game can be uninstalled while a version still waits", async (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  const record = versions(94);
  const calls: (number | undefined)[] = [];
  const run = async (_ids: number[], options: UninstallOptions) => {
    calls.push(options.target_id);
    return { success: true, results: [{ game_id: 94, success: true, error: "" }] };
  };
  scheduleUninstall([record], { ...keep, target_id: 21 }, run);
  scheduleUninstall([record], keep, run);
  assert.equal(withPendingUninstall(record).exe_path, "");
  context.mock.timers.tick(8000);
  await flush();
  assert.deepEqual(calls, [21, undefined]);
  settleUninstalls([{ ...record, exe_path: "", launch_targets: [] }]);
  assert.equal(pendingUninstallCount(), 0);
});

test("a version that was refused shows again with the reason", async (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  const record = versions(95);
  const error = "The folder contains the Wine prefix that this game uses.";
  scheduleUninstall([record], { ...keep, target_id: 21 }, async () => ({
    success: false, error, results: [{ game_id: 95, success: false, error }],
  }));
  context.mock.timers.tick(8000);
  await flush();
  assert.deepEqual(shownVersions(record), [21, 22]);
  assert.ok(toasts.some((toast) => toast.message === `Could not uninstall 1 game. ${error}`));
  for (const toast of [...toasts]) dismissToast(toast.id);
});

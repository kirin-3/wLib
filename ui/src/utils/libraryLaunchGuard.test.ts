// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import {
  LAUNCH_STOP_GUARD_MS,
  createLaunchGuard,
  focusedGameActionHint,
  stopGameConfirmOptions,
} from "./libraryLaunchGuard.ts";

test("createLaunchGuard ignores activations during the launch window and allows them after", () => {
  let clock = 10_000;
  const guard = createLaunchGuard(LAUNCH_STOP_GUARD_MS, () => clock);

  assert.equal(guard.isGuarded(1), false);
  guard.recordLaunch(1);
  assert.equal(guard.isGuarded(1), true);
  assert.equal(guard.isGuarded(2), false);

  clock += LAUNCH_STOP_GUARD_MS - 1;
  assert.equal(guard.isGuarded(1), true);

  clock += 1;
  assert.equal(guard.isGuarded(1), false);
});

test("createLaunchGuard clears a game immediately on failed launch or reset", () => {
  let clock = 5_000;
  const guard = createLaunchGuard(1500, () => clock);

  guard.recordLaunch(7);
  guard.recordLaunch(8);
  guard.clear(7);
  assert.equal(guard.isGuarded(7), false);
  assert.equal(guard.isGuarded(8), true);

  guard.reset();
  assert.equal(guard.isGuarded(8), false);

  // Clock jumping backward should not lock the control indefinitely.
  guard.recordLaunch(9);
  clock -= 100;
  assert.equal(guard.isGuarded(9), false);
});

test("stopGameConfirmOptions formats title, fallback, and danger button labels", () => {
  const named = stopGameConfirmOptions("Night Of Revenge");
  assert.equal(named.title, "Stop game?");
  assert.equal(named.message, "Stop Night Of Revenge? Unsaved progress in the game is lost.");
  assert.equal(named.confirmLabel, "Stop game");
  assert.equal(named.cancelLabel, "Cancel");
  assert.equal(named.danger, true);

  const blank = stopGameConfirmOptions("   ");
  assert.equal(blank.message, "Stop this game? Unsaved progress in the game is lost.");

  const missing = stopGameConfirmOptions(undefined);
  assert.equal(missing.message, "Stop this game? Unsaved progress in the game is lost.");
});

test("focusedGameActionHint returns Set up for wishlist, Stop for running, and Play otherwise", () => {
  const running = new Set([2, 3]);
  assert.equal(focusedGameActionHint(null, running), "Play");
  assert.equal(focusedGameActionHint({ id: 1, exe_path: "/games/a/game.exe" }, running), "Play");
  assert.equal(focusedGameActionHint({ id: 2, exe_path: "/games/b/game.exe" }, running), "Stop");
  assert.equal(focusedGameActionHint({ id: 3, exe_path: "" }, running), "Set up");
  assert.equal(focusedGameActionHint({ id: 4, exe_path: "   " }, running), "Set up");
});

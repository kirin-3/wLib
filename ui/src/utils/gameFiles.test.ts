// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import type { GameFilePlanEntry, MoveStatus } from "../services/api";
import { backupDefault, canCheckAgain, confirmLabel, confirmReason, currentMoveVerb, footerReason, hasInUseWarning, moveLabel, moveProgressText, movePollMs, moveStateFor, moveSummaryText, queuedGameNote, showBackupOption } from "./gameFiles.ts";

const entry = (over: Partial<GameFilePlanEntry> = {}): GameFilePlanEntry => ({
  game_id: 1, title: "Game", root: "/lib/Game", root_source: "exe_dir", removable: true, reason: "",
  saves_folder: "", saves_inside_root: false, blocked_reason: "", in_use_warning: "", ...over,
});

test("backup default follows saves inside the root of a game that can go", () => {
  assert.equal(backupDefault([entry({ saves_folder: "/lib/Game/www/save", saves_inside_root: true })]), true);
  assert.equal(backupDefault([entry({ saves_folder: "/home/u/.renpy/Game" })]), false);
  // A refused game does not decide the default.
  assert.equal(backupDefault([entry({ saves_folder: "/x", saves_inside_root: true, blocked_reason: "Running" }), entry({ game_id: 2 })]), false);
  assert.equal(showBackupOption([entry()]), false);
  assert.equal(showBackupOption([entry({ saves_folder: "/home/u/.renpy/Game" })]), true);
});

test("confirm is disabled while loading or when no game can go", () => {
  assert.equal(confirmReason([], true, "uninstall"), "Checking the game folders…");
  assert.equal(confirmReason([entry({ removable: false, reason: "Refusing to remove the library folder." })], false, "uninstall"), "Refusing to remove the library folder.");
  assert.equal(confirmReason([entry({ blocked_reason: "A" }), entry({ game_id: 2, blocked_reason: "B" })], false, "move"), "No selected game can move.");
  assert.equal(confirmReason([entry({ move_reason: "The target folder already exists." })], false, "move"), "The target folder already exists.");
  assert.equal(confirmReason([entry(), entry({ game_id: 2, blocked_reason: "B" })], false, "uninstall"), "");
});

test("only a warning on an actionable game changes the confirm label", () => {
  const warning = entry({ in_use_warning: "Open in dolphin." });
  const skipped = entry({ ...warning, move_reason: "Target exists." });
  assert.equal(hasInUseWarning([entry(), skipped]), false);
  assert.equal(hasInUseWarning([entry(), warning]), true);
  assert.equal(confirmReason([warning], false, "uninstall"), "");
  assert.equal(confirmLabel("uninstall", 1, true), "Uninstall anyway");
  assert.equal(confirmLabel("uninstall", 3, false), "Uninstall 3 games");
  assert.equal(confirmLabel("move", 3, true), "Move 3 games anyway");
  assert.equal(confirmLabel("move", 1, false), "Move");
});

test("the footer omits the reason already shown in one row", () => {
  const blocked = entry({ blocked_reason: "Close it first." });
  assert.equal(footerReason([blocked], "Close it first."), "");
  assert.equal(footerReason([blocked], "Could not check the folders."), "Could not check the folders.");
  assert.equal(footerReason([blocked, blocked], "No selected game can move."), "No selected game can move.");
  assert.equal(footerReason([], "Choose a destination folder."), "Choose a destination folder.");
});

test("rechecking is available for a blocked game or a folder warning", () => {
  assert.equal(canCheckAgain([entry(), entry({ move_reason: "Target exists." })]), false);
  assert.equal(canCheckAgain([entry({ blocked_reason: "Running." })]), true);
  assert.equal(canCheckAgain([entry({ in_use_warning: "Open in dolphin." })]), true);
});

const status = (over: Partial<MoveStatus> = {}): MoveStatus => ({ running: true, current: null, waiting: [], copies: [], position: 0, total: 0, ...over });

test("moveStateFor reports moving percent and waiting", () => {
  const s = status({ current: { game_id: 3, title: "G", bytes_done: 250, bytes_total: 1000, speed_bps: 0 }, waiting: [4] });
  assert.deepEqual(moveStateFor(s, 3), { state: "moving", percent: 25, copy: false });
  assert.deepEqual(moveStateFor(s, 4), { state: "waiting", percent: 0, copy: false });
  assert.deepEqual(moveStateFor(s, 5), { state: "", percent: 0, copy: false });
  assert.deepEqual(moveStateFor(null, 3), { state: "", percent: 0, copy: false });
  const rename = status({ current: { game_id: 3, title: "G", bytes_done: 0, bytes_total: 0, speed_bps: 0 } });
  assert.deepEqual(moveStateFor(rename, 3), { state: "moving", percent: 0, copy: false });
});

test("poll every 500 ms while moves run and every 5 s otherwise", () => {
  assert.equal(movePollMs(status()), 500);
  assert.equal(movePollMs(status({ running: false })), 5000);
  assert.equal(movePollMs(null), 5000);
});

test("summary toast text", () => {
  assert.deepEqual(moveSummaryText({ moved: 4, copied: 0, skipped: 1, cancelled: 0, failed: 0, first_reason: "The target folder already exists." }), {
    text: "4 games moved, 1 skipped. The target folder already exists.", type: "info",
  });
  assert.deepEqual(moveSummaryText({ moved: 1, copied: 0, skipped: 0, cancelled: 0, failed: 0, first_reason: "" }), { text: "1 game moved.", type: "success" });
  assert.equal(moveSummaryText({ moved: 0, copied: 0, skipped: 0, cancelled: 2, failed: 1, first_reason: "Disk error" }).text, "2 cancelled, 1 failed. Disk error");
  assert.equal(moveSummaryText({ moved: 0, copied: 0, skipped: 0, cancelled: 2, failed: 1, first_reason: "Disk error" }).type, "error");
});

test("progress text", () => {
  const s = status({ current: { game_id: 3, title: "G", bytes_done: 1024 ** 3, bytes_total: 4 * 1024 ** 3, speed_bps: 85 * 1024 ** 2 } });
  assert.equal(moveProgressText(s), "1.0 GB of 4.0 GB · 85.0 MB/s");
  assert.equal(moveProgressText(status({ current: { game_id: 3, title: "G", bytes_done: 0, bytes_total: 0, speed_bps: 0 } })), "Moving on the same drive...");
});

test("a copy of a folder import has its own words", () => {
  const current = { game_id: 3, title: "G", bytes_done: 1, bytes_total: 4, speed_bps: 0 };
  const s = status({ current, waiting: [4, 5], copies: [3, 4] });
  assert.deepEqual(moveStateFor(s, 3), { state: "moving", percent: 25, copy: true });
  assert.deepEqual(moveStateFor(s, 4), { state: "waiting", percent: 0, copy: true });
  assert.deepEqual(moveStateFor(s, 5), { state: "waiting", percent: 0, copy: false });
  assert.equal(currentMoveVerb(s), "Copying");
  assert.equal(currentMoveVerb(status({ current, copies: [4] })), "Moving");
  assert.equal(currentMoveVerb(null), "Moving");
  assert.equal(moveLabel("moving", 25, true), "Copying 25%");
  assert.equal(moveLabel("moving", 25, false), "Moving 25%");
  assert.equal(moveLabel("waiting", 0, true), "Waiting");
  assert.equal(moveProgressText(status({ current: { ...current, bytes_total: 0 }, copies: [3] })), "Checking the files…");
  assert.match(queuedGameNote(true), /being copied/);
  assert.match(queuedGameNote(false), /being moved/);
});

test("the summary toast counts moves and copies", () => {
  const summary = { moved: 1, copied: 3, skipped: 0, cancelled: 0, failed: 1, first_reason: "Disk error" };
  assert.deepEqual(moveSummaryText(summary), { text: "1 game moved, 3 games copied, 1 failed. Disk error", type: "error" });
  assert.deepEqual(moveSummaryText({ ...summary, moved: 0, failed: 0, first_reason: "" }), { text: "3 games copied.", type: "success" });
});

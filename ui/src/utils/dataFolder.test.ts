// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { dataFolderFailure, dataFolderLeftText, dataFolderQuestion, dataFolderToast, forgetDataFolderFailure, rememberDataFolderFailure, suggestSyncFolder, takeSuggestedSyncFolder } from "./dataFolder.ts";

const plan = { action: "move", target: "/mnt/big/wLib", bytes: 3 * 1024 ** 3, exposed: false } as const;

test("the question names the size, the final path and the restart", () => {
  const { message, confirmLabel } = dataFolderQuestion(plan);
  assert.match(message, /moves 3\.0 GB to \/mnt\/big\/wLib, and starts again/);
  assert.doesNotMatch(message, /saved logins/);
  assert.equal(confirmLabel, "Move and restart");
});

test("a folder that others can read is named in both questions", () => {
  for (const action of ["move", "use"] as const) {
    assert.match(dataFolderQuestion({ ...plan, action, exposed: true }).message, /other users of this computer may be able to read your saved logins/);
  }
});

test("an existing library is used, not merged", () => {
  const { message, confirmLabel } = dataFolderQuestion({ ...plan, action: "use" });
  assert.match(message, /already holds a wLib library.*copies and merges nothing/);
  assert.equal(confirmLabel, "Use it and restart");
});

const info = { result: "", error: "", path: "/mnt/big/wLib", left_in: "", left: [] as string[], left_count: 0, left_kept: false } as const;

test("a folder that another wLib used is kept, with no promise to try again", () => {
  const text = dataFolderLeftText({ ...info, left_in: "/old", left: ["wlib.db"], left_count: 1, left_kept: true });
  assert.equal(text, "Another wLib used the library in /old in the meantime, so wLib left that folder as it is.");
});

test("Settings knows the last failure until it is answered or a change works", () => {
  rememberDataFolderFailure({ result: "failed", error: "The drive is full.", wanted: "/mnt/x" });
  rememberDataFolderFailure({ result: "", error: "", wanted: "" });
  assert.deepEqual(dataFolderFailure(), { error: "The drive is full.", wanted: "/mnt/x" });
  forgetDataFolderFailure();
  assert.equal(dataFolderFailure(), null);
  rememberDataFolderFailure({ result: "failed", error: "x", wanted: "" });
  rememberDataFolderFailure({ result: "done", error: "", wanted: "" });
  assert.equal(dataFolderFailure(), null);
});

test("each result has its message", () => {
  assert.equal(dataFolderToast(info), null);
  assert.deepEqual(dataFolderToast({ ...info, result: "done" }), {
    title: "Data folder changed", message: "wLib's data is now in /mnt/big/wLib.", type: "success",
  });
  assert.equal(dataFolderToast({ ...info, result: "used" })?.type, "success");
  assert.equal(dataFolderToast({ ...info, result: "cancelled" })?.message, "wLib's data stays in /mnt/big/wLib.");
  assert.deepEqual(dataFolderToast({ ...info, result: "failed", error: "The drive is full." }), {
    title: "Data folder not changed", message: "The drive is full. wLib still uses /mnt/big/wLib.", type: "error",
  });
});

test("files that are left are counted and named", () => {
  const left = { ...info, left_in: "/old", left: ["a", "b", "c", "d"], left_count: 12 };
  assert.equal(dataFolderLeftText(left), "wLib could not delete 12 files in /old (a, b, c, and 9 more). It tries again at the next start.");
  assert.equal(dataFolderLeftText({ ...left, left: ["a"], left_count: 1 }), "wLib could not delete 1 file in /old (a). It tries again at the next start.");
  assert.match(dataFolderToast({ ...left, result: "done" })?.message ?? "", /now in .* could not delete 12 files/);
  assert.equal(dataFolderToast({ ...left, result: "" })?.type, "info");
});

test("the Sync page gets a refused folder once", () => {
  suggestSyncFolder(" /mnt/nas ");
  assert.equal(takeSuggestedSyncFolder(), "/mnt/nas");
  assert.equal(takeSuggestedSyncFolder(), "");
});

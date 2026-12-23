// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { backupMoveQuestion, backupMoveText, backupMoveToast } from "./saveBackupFolder.ts";

const plan = { available: true, count: 12, bytes: 3 * 1024 * 1024, folder: "/mnt/sync" };

test("the question names the number, the size and the new folder", () => {
  const question = backupMoveQuestion(plan);
  assert.equal(question?.confirmLabel, "Move");
  assert.match(question?.message ?? "", /12 save backups \(3\.0 MB\) to \/mnt\/sync\./);
  assert.match(backupMoveQuestion({ ...plan, count: 1, folder: "" })?.message ?? "", /1 save backup \(3\.0 MB\) to its data folder/);
});

test("without backups there is nothing to ask", () => {
  assert.equal(backupMoveQuestion({ ...plan, count: 0, bytes: 0 }), null);
});

test("a missing folder offers the switch without a move", () => {
  const question = backupMoveQuestion({ ...plan, available: false, count: 0, bytes: 0 });
  assert.equal(question?.confirmLabel, "Switch");
  assert.match(question?.message ?? "", /cannot be moved.*does not delete them/);
});

test("the progress shows a bar only while files are copied", () => {
  assert.deepEqual(backupMoveText({ phase: "copying", done: 512 * 1024, total: 1024 * 1024 }), {
    text: "Moving save backups… 512.0 KB of 1.0 MB",
    percent: 50,
  });
  assert.equal(backupMoveText({ phase: "copying", done: 0, total: 0 }).percent, 100);
  for (const phase of ["checking", "cleaning", "undoing", "recovering"]) {
    const { text, percent } = backupMoveText({ phase, done: 0, total: 0 });
    assert.match(text, /…$/);
    assert.equal(percent, null);
  }
});

test("a failed move shows in the Settings row or in a toast, not in both", () => {
  const failed = { result: "failed", error: "Not enough free space.", pending: false } as const;
  assert.equal(backupMoveToast(failed, true), null);
  assert.deepEqual(backupMoveToast(failed, false), {
    title: "Save backups not moved",
    message: "Not enough free space. The old folder is still in use.",
    type: "error",
  });
});

test("the end of a move names old copies that are still there", () => {
  const done = { result: "done", error: "", pending: false } as const;
  assert.equal(backupMoveToast(done, true)?.message, "New save backups go there.");
  assert.match(backupMoveToast({ ...done, pending: true }, false)?.message ?? "", /deletes them at the next start/);
  assert.equal(backupMoveToast({ ...done, result: "cancelled" }, false)?.type, "info");
  assert.equal(backupMoveToast({ ...done, result: "" }, false), null);
});

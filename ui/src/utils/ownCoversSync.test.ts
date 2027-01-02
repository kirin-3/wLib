// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { ownCoversLines, ownCoversQuestion } from "./ownCoversSync.ts";

const on = { available: true, on: true, total: 312, checked: true, waiting: false };

test("the state line names what is left", () => {
  assert.deepEqual(ownCoversLines({ ...on, to_upload: 12 }), ["12 of 312 covers left to upload"]);
  assert.deepEqual(ownCoversLines({ ...on, to_upload: 1, to_download: 2, not_there: 3 }), [
    "1 of 312 covers left to upload",
    "2 of 312 covers left to download",
    "3 covers are not in the sync location yet",
  ]);
  assert.deepEqual(ownCoversLines({ ...on, not_there: 1 }), ["1 cover is not in the sync location yet"]);
  assert.deepEqual(ownCoversLines(on), ["All covers are synced"]);
  assert.deepEqual(ownCoversLines({ ...on, total: 0 }), ["No own covers yet"]);
});

test("the state line says why covers wait", () => {
  assert.deepEqual(ownCoversLines({ ...on, to_upload: 12, problem: "The disk is full." }), [
    "12 of 312 covers left to upload",
    "The disk is full.",
  ]);
  // The location never answered, so nobody knows what it has.
  assert.deepEqual(ownCoversLines({ ...on, checked: false, to_upload: 12, problem: "Offline." }), ["Offline."]);
  assert.deepEqual(ownCoversLines({ ...on, checked: false }), ["Checking your covers…"]);
  assert.deepEqual(ownCoversLines({ ...on, waiting: true, to_upload: 12 }), ["Covers wait until your library is in sync"]);
});

test("the question names the amount, the paths and the rule", () => {
  const question = ownCoversQuestion({ count: 312, bytes: 180 * 1024 * 1024, paths: 2 });
  assert.equal(question[0], "312 covers (180.0 MB) go to your sync location.");
  assert.match(question[1] ?? "", /^2 of them are still paths/);
  assert.match(question[2] ?? "", /the one you chose last/);
  assert.equal(question.length, 4);
  assert.equal(ownCoversQuestion({})[0], "This computer has no own covers yet.");
  assert.equal(ownCoversQuestion({ count: 1, bytes: 10 }).length, 3);
});

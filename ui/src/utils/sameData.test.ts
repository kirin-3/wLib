// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import { sameIdSet, sameJsonData } from "./sameData.ts";

test("sameJsonData compares bridge payloads by content", () => {
  const job = { job_id: "a", state: "running", progress: 0.5 };
  assert.equal(sameJsonData(job, { job_id: "a", state: "running", progress: 0.5 }), true);
  assert.equal(sameJsonData([job], [{ ...job, progress: 0.6 }]), false);
  assert.equal(sameJsonData(null, null), true);
  assert.equal(sameJsonData(null, { success: true }), false);
  assert.equal(sameJsonData([], []), true);
});

test("sameIdSet ignores order and duplicates", () => {
  assert.equal(sameIdSet(new Set([1, 2]), [2, 1, 2]), true);
  assert.equal(sameIdSet(new Set([1, 2]), [1]), false);
  assert.equal(sameIdSet(new Set([1, 2]), [1, 3]), false);
  assert.equal(sameIdSet(new Set(), []), true);
});

// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";

import { viewMenuKeyAction, type ViewMenuRow } from "./viewMenuKeyboard.ts";

const sampleRows: ViewMenuRow[] = [
  { indices: [0, 1, 2, 3], preferredIndex: 1 }, // Layout (List checked)
  { indices: [4, 5, 6, 7, 8], preferredIndex: 6 }, // Card size (Medium checked)
  { indices: [9, 10], preferredIndex: 10 }, // Order (Desc checked)
  { indices: [11] }, // Sort: Title
  { indices: [12] }, // Sort: Added
];

test("ArrowLeft and ArrowRight move within a segmented row and wrap", () => {
  assert.deepEqual(viewMenuKeyAction("ArrowRight", 0, sampleRows), { type: "focus", index: 1 });
  assert.deepEqual(viewMenuKeyAction("ArrowRight", 3, sampleRows), { type: "focus", index: 0 });
  assert.deepEqual(viewMenuKeyAction("ArrowLeft", 0, sampleRows), { type: "focus", index: 3 });
  assert.deepEqual(viewMenuKeyAction("ArrowLeft", 6, sampleRows), { type: "focus", index: 5 });
});

test("ArrowLeft and ArrowRight do nothing on single-column rows", () => {
  assert.equal(viewMenuKeyAction("ArrowRight", 11, sampleRows), null);
  assert.equal(viewMenuKeyAction("ArrowLeft", 12, sampleRows), null);
});

test("ArrowDown and ArrowUp move between rows and land on each row's preferred item", () => {
  assert.deepEqual(viewMenuKeyAction("ArrowDown", 0, sampleRows), { type: "focus", index: 6 });
  assert.deepEqual(viewMenuKeyAction("ArrowDown", 6, sampleRows), { type: "focus", index: 10 });
  assert.deepEqual(viewMenuKeyAction("ArrowDown", 10, sampleRows), { type: "focus", index: 11 });
  assert.deepEqual(viewMenuKeyAction("ArrowDown", 11, sampleRows), { type: "focus", index: 12 });
  assert.deepEqual(viewMenuKeyAction("ArrowDown", 12, sampleRows), { type: "focus", index: 1 });
  assert.deepEqual(viewMenuKeyAction("ArrowUp", 11, sampleRows), { type: "focus", index: 10 });
  assert.deepEqual(viewMenuKeyAction("ArrowUp", 1, sampleRows), { type: "focus", index: 12 });
});

test("ArrowDown and ArrowUp with no focused item enter first and last rows", () => {
  assert.deepEqual(viewMenuKeyAction("ArrowDown", -1, sampleRows), { type: "focus", index: 1 });
  assert.deepEqual(viewMenuKeyAction("ArrowUp", -1, sampleRows), { type: "focus", index: 12 });
});

test("Home and End jump to first and last item", () => {
  assert.deepEqual(viewMenuKeyAction("Home", 11, sampleRows), { type: "focus", index: 0 });
  assert.deepEqual(viewMenuKeyAction("End", 1, sampleRows), { type: "focus", index: 12 });
});

test("Escape closes with focus return and Tab closes without it", () => {
  assert.deepEqual(viewMenuKeyAction("Escape", 6, sampleRows), { type: "close", returnFocus: true });
  assert.deepEqual(viewMenuKeyAction("Tab", 6, sampleRows), { type: "close", returnFocus: false });
});

test("empty rows return null for navigation keys", () => {
  assert.equal(viewMenuKeyAction("ArrowDown", -1, []), null);
  assert.equal(viewMenuKeyAction("Home", -1, []), null);
});

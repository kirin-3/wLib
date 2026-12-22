// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import { toastPlacement, type EdgeBox } from "./toastPlacement.ts";

const box = (left: number, top: number, right: number, bottom: number): EdgeBox => ({ left, top, right, bottom });
const base = { viewportHeight: 800, stack: { left: 876, right: 1260 }, floors: [], ceilings: [], margin: 20, gap: 12 };

test("without a dialog the stack stays at the window edge", () => {
  assert.deepEqual(toastPlacement(base), { bottom: 20, maxHeight: 760 });
});

test("the stack sits above a dialog footer and below its Close button", () => {
  const placed = toastPlacement({ ...base, floors: [box(192, 690, 1088, 760)], ceilings: [box(1020, 60, 1064, 98)] });
  assert.deepEqual(placed, { bottom: 122, maxHeight: 568 });
});

test("a footer beside the stack does not move it", () => {
  const wide = { ...base, viewportHeight: 1080, stack: { left: 1516, right: 1900 } };
  assert.equal(toastPlacement({ ...wide, floors: [box(512, 880, 1408, 950)] }).bottom, 20);
});

test("the highest bar counts, and a hidden one does not", () => {
  const hints = box(0, 760, 1280, 800);
  assert.equal(toastPlacement({ ...base, floors: [hints] }).bottom, 52);
  assert.equal(toastPlacement({ ...base, floors: [hints, box(0, 700, 1280, 800)] }).bottom, 112);
  assert.equal(toastPlacement({ ...base, floors: [box(0, 0, 0, 0)] }).bottom, 20);
});

test("a window with no room gives no negative height", () => {
  assert.equal(toastPlacement({ ...base, viewportHeight: 100, floors: [box(0, 40, 1280, 100)], ceilings: [box(1000, 0, 1100, 60)] }).maxHeight, 0);
});

// SPDX-License-Identifier: GPL-3.0-or-later
import { test } from "node:test";
import assert from "node:assert/strict";
import { popoverPlacement } from "./popoverPlacement.ts";

const bounds = { left: 100, right: 900, top: 50, bottom: 650 };
const trigger = { left: 300, right: 400, top: 200, bottom: 240 };

test("a panel with room opens below, where its class puts it", () => {
  assert.deepEqual(popoverPlacement(trigger, { left: 300, right: 570, height: 250 }, bounds), { up: false, maxHeight: 396, shift: 0 });
});

test("a panel past the right edge of the dialog moves left, and one past the left edge moves right", () => {
  assert.equal(popoverPlacement(trigger, { left: 700, right: 970, height: 250 }, bounds).shift, -78);
  assert.equal(popoverPlacement(trigger, { left: 60, right: 330, height: 250 }, bounds).shift, 48);
});

test("a panel wider than the room keeps its start in view", () => {
  assert.equal(popoverPlacement(trigger, { left: 300, right: 1300, height: 250 }, bounds).shift, -192);
});

test("near the bottom the panel opens above when there is more room, and never gets a useless height", () => {
  const low = { ...trigger, top: 560, bottom: 600 };
  assert.deepEqual(popoverPlacement(low, { left: 300, right: 570, height: 250 }, bounds), { up: true, maxHeight: 496, shift: 0 });
  // More room below than above: stay below, with less height.
  assert.equal(popoverPlacement({ ...trigger, top: 80, bottom: 500 }, { left: 300, right: 570, height: 250 }, bounds).maxHeight, 136);
  assert.equal(popoverPlacement({ ...trigger, top: 60, bottom: 640 }, { left: 300, right: 570, height: 250 }, bounds).maxHeight, 120);
});

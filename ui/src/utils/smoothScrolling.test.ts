// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { createSmoothScrollingKeeper } from "./smoothScrolling.ts";

const setup = (stored: boolean) => {
  const state = { animations: true, stored, fails: false, loads: 0 };
  const writes: boolean[] = [];
  const keep = createSmoothScrollingKeeper({
    load: async () => { state.loads++; return state.stored; },
    save: async (on) => { if (state.fails) return false; writes.push(on); state.stored = on; return true; },
    wanted: () => state.animations,
  });
  return { state, writes, keep };
};

test("nothing is written at start when the saved choice is right", async () => {
  const on = setup(true);
  await on.keep();
  assert.deepEqual(on.writes, []);
  const off = setup(false);
  off.state.animations = false;
  await off.keep();
  assert.deepEqual(off.writes, []);
});

test("a start writes when Animations differ from the saved choice", async () => {
  const animationsOff = setup(true);
  animationsOff.state.animations = false;
  await animationsOff.keep();
  assert.deepEqual(animationsOff.writes, [false]);
  const back = setup(false);
  await back.keep();
  assert.deepEqual(back.writes, [true]);
});

test("each change of Animations is written once", async () => {
  const { state, writes, keep } = setup(true);
  await keep();
  state.animations = false;
  await keep();
  await keep();
  state.animations = true;
  await keep();
  assert.deepEqual(writes, [false, true]);
  assert.equal(state.loads, 1);
});

test("a change while a write runs is not lost", async () => {
  const { state, writes, keep } = setup(true);
  state.animations = false;
  const first = keep();
  await Promise.resolve();
  state.animations = true;
  await Promise.all([first, keep()]);
  assert.equal(state.stored, true);
  assert.ok(writes.length === 0 || writes.at(-1) === true);
});

test("a failed write is tried again with the next change or start", async () => {
  const { state, writes, keep } = setup(true);
  state.animations = false;
  state.fails = true;
  await keep();
  state.fails = false;
  await keep();
  assert.deepEqual(writes, [false]);
});

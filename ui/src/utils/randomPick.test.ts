import test from "node:test";
import assert from "node:assert/strict";
import { createRandomPicker, randomPickPool, shuffle } from "./randomPick.ts";

// A repeatable random source (mulberry32).
const seeded = (seed: number) => () => {
  seed |= 0; seed = (seed + 0x6d2b79f5) | 0;
  let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
  t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
};

test("shuffle keeps every item", () => {
  assert.deepEqual(shuffle([1, 2, 3, 4, 5], seeded(1)).sort(), [1, 2, 3, 4, 5]);
  assert.deepEqual(shuffle([], seeded(1)), []);
});

test("five picks over five games give five games", () => {
  for (let seed = 1; seed <= 50; seed += 1) {
    const picker = createRandomPicker(seeded(seed));
    const pool = [10, 20, 30, 40, 50];
    const picks = Array.from({ length: 5 }, () => picker.next(pool));
    assert.equal(new Set(picks).size, 5, `seed ${seed}: ${picks}`);
  }
});

test("a used-up bag starts again without the game shown now first", () => {
  for (let seed = 1; seed <= 50; seed += 1) {
    const picker = createRandomPicker(seeded(seed));
    const pool = [1, 2, 3];
    const first = [picker.next(pool), picker.next(pool), picker.next(pool)];
    const next = picker.next(pool);
    assert.notEqual(next, first[2], `seed ${seed}`);
  }
});

test("a pool change makes a new bag and the game shown now is not first", () => {
  for (let seed = 1; seed <= 50; seed += 1) {
    const picker = createRandomPicker(seeded(seed));
    const shown = picker.next([1, 2, 3, 4]);
    assert.ok(shown !== null);
    const pool = [shown, 7, 8];
    const next = picker.next(pool);
    assert.notEqual(next, shown, `seed ${seed}`);
    assert.ok(pool.includes(next as number));
    assert.equal(picker.left, 2);
  }
  // The same pool in another order is not a change.
  const picker = createRandomPicker(seeded(3));
  picker.next([1, 2, 3]);
  assert.equal(picker.left, 2);
  picker.next([3, 2, 1]);
  assert.equal(picker.left, 1);
});

test("one game and an empty pool", () => {
  const picker = createRandomPicker(seeded(9));
  assert.equal(picker.next([5]), 5);
  assert.equal(picker.next([5]), 5);
  assert.equal(picker.next([]), null);
  assert.equal(picker.current, null);
});

test("the pool leaves out wishlist entries", () => {
  const games = [{ id: 1, exe_path: "/g" }, { id: 2, exe_path: "" }, { id: 3, exe_path: null }, { id: 4, exe_path: " " }];
  assert.deepEqual(randomPickPool(games).map((game) => game.id), [1]);
});

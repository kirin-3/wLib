// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { bandTarget } from "./bandFocus.ts";

const box = (name: string, left: number, top: number, width = 40, height = 20) => ({ name, left, top, right: left + width, bottom: top + height });
const period = [box("month", 0, 0), box("year", 50, 0)];
const calendar = [box("list", 400, 50), box("today", 380, 120)];
const columns = [box("tag 1", 0, 200), box("tag 2", 0, 230), box("game 1", 300, 200), box("records", 300, 260, 200, 300)];
const removed = [box("forget 1", 400, 700), box("forget 2", 400, 730), box("forget all", 0, 760)];
const bands = [period, [], calendar, columns, removed];
const go = (from: string, direction: "up" | "down") => {
  const current = bands.flat().find((item) => item.name === from);
  assert.ok(current);
  return bandTarget(current, bands, direction)?.name ?? null;
};

test("down goes to the next part, also when it is far to the side", () => {
  assert.equal(go("month", "down"), "list");
  assert.equal(go("list", "down"), "today");
  assert.equal(go("today", "down"), "game 1");
  assert.equal(go("tag 1", "down"), "tag 2");
});

test("up goes back and takes the last row", () => {
  assert.equal(go("tag 1", "up"), "today");
  assert.equal(go("today", "up"), "list");
  assert.equal(go("list", "up"), "year");
  assert.equal(go("forget 1", "up"), "records");
});

test("a part without a target is passed over, and the ends stay", () => {
  assert.equal(go("records", "down"), "forget 1");
  assert.equal(go("month", "up"), null);
  assert.equal(go("forget all", "down"), null);
});

test("a short name under a long one is the next row", () => {
  const long = { ...box("long", 0, 0, 300) }, short = box("short", 0, 30), card = box("card", 0, 90, 300, 200);
  assert.equal(bandTarget(long, [[long, short, card]], "down")?.name, "short");
  assert.equal(bandTarget(card, [[long, short, card]], "up")?.name, "short");
});

// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { comparePartNames, partRef, samePart } from "./gameParts.ts";

test("part names are compared by word and number", () => {
  assert.equal(samePart("Ep2", "Episode 2"), true);
  assert.equal(samePart("S3", "season 3"), true);
  assert.equal(samePart("Ch.4", "Chapter 4"), true);
  assert.equal(samePart("Season 2", "Episode 2"), false);
  assert.equal(samePart("Kollege Days", " kollege days "), true);
  assert.equal(samePart("", ""), false);
  assert.equal(partRef("Kollege Days"), null);
  assert.equal(partRef("v1.2p3"), null);
});

test("parts sort by number, then the names without one", () => {
  const names = ["Season 10", "Kollege Days", "Season 2", "Aftermath", "Season 1"];
  assert.deepEqual(names.sort(comparePartNames), ["Season 1", "Season 2", "Season 10", "Aftermath", "Kollege Days"]);
});

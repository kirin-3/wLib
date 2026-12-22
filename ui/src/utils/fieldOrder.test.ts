// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  choiceFor,
  choiceLabel,
  choiceMatches,
  effectiveOrder,
  eligibleProviders,
  moveProvider,
  orderError,
  orderSummary,
  reasonText,
  storedOrder,
} from "./fieldOrder.ts";

test("the effective order puts the user's providers first, then the rest built-in", () => {
  assert.deepEqual(effectiveOrder("engine", []), ["f95", "lc"]);
  assert.deepEqual(effectiveOrder("engine", ["lc"]), ["lc", "f95"]);
  // Incapable and repeated providers are skipped.
  assert.deepEqual(effectiveOrder("rating", ["steam", "itch", "steam"]).slice(0, 2), ["steam", "f95"]);
  assert.ok(!eligibleProviders("overview").includes("animesharing"));
});

test("moving providers and storing the automatic order as a reset", () => {
  const moved = moveProvider("engine", [], "lc", -1);
  assert.deepEqual(moved, ["lc", "f95"]);
  assert.deepEqual(storedOrder("engine", moved), ["lc", "f95"]);
  const back = moveProvider("engine", moved, "lc", 1);
  // Back to the built-in order: nothing to store, the field is automatic.
  assert.deepEqual(storedOrder("engine", back), []);
  // The first item cannot go up and the last cannot go down.
  assert.deepEqual(moveProvider("engine", [], "f95", -1), ["f95", "lc"]);
  assert.deepEqual(moveProvider("engine", [], "lc", 1), ["f95", "lc"]);
});

test("order errors match the bridge checks", () => {
  assert.equal(orderError("overview", ["vndb", "f95"]), "");
  assert.match(orderError("overview", ["vndb", "vndb"]), /only once/);
  assert.match(orderError("overview", ["animesharing"]), /cannot give/);
  assert.match(orderError("overview", ["nowhere"]), /unknown/);
});

test("summaries, choices and reasons read plainly", () => {
  assert.equal(orderSummary("title", []), "Automatic");
  assert.equal(orderSummary("engine", ["lc"]), "LewdCorner, F95Zone");
  assert.equal(orderSummary("title", ["vndb"], 2), "VNDB, F95Zone, …");
  assert.equal(choiceFor("f95", "123"), "f95");
  assert.equal(choiceFor("dlsite", "RJ01"), "dlsite:RJ01");
  assert.ok(choiceMatches("dlsite:rj01", "dlsite", "RJ01"));
  assert.ok(choiceMatches("lc", "lc", "55"));
  assert.ok(!choiceMatches("dlsite:RJ02", "dlsite", "RJ01"));
  assert.ok(!choiceMatches("", "dlsite", "RJ01"));
  assert.equal(choiceLabel("dlsite:RJ01"), "DLsite RJ01");
  assert.equal(reasonText("ordered", "VNDB", "overview"), "From VNDB, first in your order for description.");
  assert.equal(
    reasonText("automatic", "F95Zone", "overview", "steam:1"),
    "Your choice Steam 1 has no value for description now. It comes back when it has one. From F95Zone, in the automatic order.",
  );
  assert.equal(reasonText("selected", "Steam", "title"), "Follows Steam for this game.");
  // A choice of a site off on this device is not named (redesign-game-source-management).
  assert.equal(
    reasonText("automatic", "F95Zone", "overview", "", true),
    "Your chosen source is not available on this device. You can change this in Settings. From F95Zone, in the automatic order.",
  );
});

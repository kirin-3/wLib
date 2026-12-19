// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  contentLabel,
  moveCombined,
  normalizeChoice,
  orderedRows,
  sameChoice,
  toggleCombined,
  withMode,
  withSource,
} from "./galleryChoice.ts";

test("normalizeChoice drops unknown modes and repeated sources", () => {
  assert.deepEqual(normalizeChoice({ mode: "all", sources: ["f95"] }), { mode: "auto", sources: [] });
  assert.deepEqual(normalizeChoice({ mode: "combine", sources: ["steam", "steam", "f95"] }), {
    mode: "combine",
    sources: ["steam", "f95"],
  });
  assert.deepEqual(normalizeChoice(null), { mode: "auto", sources: [] });
});

test("withMode keeps the sources the user already picked", () => {
  const combined = { mode: "combine" as const, sources: ["vndb", "f95"] };
  assert.deepEqual(withMode(combined, "provider", ["f95", "vndb"]), { mode: "provider", sources: ["vndb"] });
  assert.deepEqual(withMode({ mode: "auto", sources: [] }, "combine", ["f95", "stored"]), {
    mode: "combine",
    sources: ["f95", "stored"],
  });
  assert.deepEqual(withMode(combined, "auto", []), { mode: "auto", sources: [] });
  assert.equal(withMode({ mode: "auto", sources: [] }, "provider", []), null);
  assert.deepEqual(withSource(combined, "steam"), { mode: "provider", sources: ["steam"] });
});

test("a combined gallery keeps at least one source and its order", () => {
  const choice = { mode: "combine" as const, sources: ["f95", "steam"] };
  assert.deepEqual(toggleCombined(choice, "vndb", true)?.sources, ["f95", "steam", "vndb"]);
  assert.deepEqual(toggleCombined(choice, "f95", false)?.sources, ["steam"]);
  assert.equal(toggleCombined({ mode: "combine", sources: ["f95"] }, "f95", false), null);
  assert.deepEqual(moveCombined(choice, "steam", -1).sources, ["steam", "f95"]);
  assert.equal(moveCombined(choice, "f95", -1), choice);
  assert.ok(sameChoice(choice, { mode: "combine", sources: ["f95", "steam"] }));
  assert.ok(!sameChoice(choice, { mode: "combine", sources: ["steam", "f95"] }));
});

test("orderedRows lists checked sources first in their order", () => {
  const rows = [{ id: "f95" }, { id: "stored" }, { id: "steam" }, { id: "vndb" }];
  const choice = { mode: "combine" as const, sources: ["vndb", "f95"] };
  assert.deepEqual(orderedRows(rows, choice).map((row) => row.id), ["vndb", "f95", "stored", "steam"]);
  assert.deepEqual(orderedRows(rows, { mode: "auto", sources: [] }).map((row) => row.id), ["f95", "stored", "steam", "vndb"]);
});

test("only mature and unclassified images get a label", () => {
  assert.equal(contentLabel("mature"), "Mature");
  assert.equal(contentLabel("unclassified"), "Unclassified");
  assert.equal(contentLabel("all_ages"), "");
  assert.equal(contentLabel(""), "");
  assert.equal(contentLabel(undefined), "");
});

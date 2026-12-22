// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import {
  formatVersionTag,
  rollbackSkipCandidate,
  updateTrialCardText,
  updateTrialToastText,
} from "./updateTrial.ts";

test("formatVersionTag normalizes leading v and handles empty values", () => {
  assert.equal(formatVersionTag("0.9"), "v0.9");
  assert.equal(formatVersionTag("v0.9"), "v0.9");
  assert.equal(formatVersionTag("V1.2"), "v1.2");
  assert.equal(formatVersionTag("Final"), "vFinal");
  assert.equal(formatVersionTag("  "), "");
  assert.equal(formatVersionTag(null), "");
});

test("updateTrialCardText formats normal versions, custom names, and missing version text", () => {
  const normal = updateTrialCardText({
    target_id: 1,
    version: "0.9",
    old_version: "0.8",
    old_label: "v0.8",
  });
  assert.equal(normal.heading, "Does v0.9 work?");
  assert.match(normal.body, /v0\.8.*v0\.9/);
  assert.match(normal.savesNote, /saves/i);
  assert.equal(normal.removeLabel, "Remove v0.8…");
  assert.equal(normal.rollbackLabel, "Go back to v0.8");
  assert.equal(normal.keepBothLabel, "Keep both");

  const custom = updateTrialCardText({
    target_id: 2,
    version: "1.0",
    old_version: "0.9",
    old_label: "Stable build",
  });
  assert.equal(custom.heading, "Does v1.0 work?");
  assert.equal(custom.removeLabel, "Remove Stable build…");
  assert.equal(custom.rollbackLabel, "Go back to Stable build");
  assert.match(custom.body, /Stable build/);

  const unnamed = updateTrialCardText({
    target_id: 3,
    version: "",
    old_version: "",
    old_label: "Previous version",
  });
  assert.equal(unnamed.heading, "Does the new version work?");
  assert.equal(unnamed.removeLabel, "Remove previous version…");
  assert.equal(unnamed.rollbackLabel, "Go back to previous version");
  assert.match(unnamed.body, /The previous version/);
});

test("updateTrialToastText names new and old versions cleanly", () => {
  const toast = updateTrialToastText({
    title: "Eternum",
    version: "0.9",
    oldVersion: "0.8",
    oldLabel: "v0.8",
  });
  assert.equal(toast.title, "Eternum");
  assert.match(toast.message, /v0\.9/);
  assert.match(toast.message, /v0\.8/);
  assert.equal(toast.actionLabel, "Open game");

  const unnamed = updateTrialToastText({
    title: "NoVer",
    version: "",
    oldVersion: "",
    oldLabel: "Previous version",
  });
  assert.match(unnamed.message, /the new version/);
  assert.match(unnamed.message, /the previous version/);
});

test("rollbackSkipCandidate offers skip only for unskipped latest version with checks on", () => {
  const base = { latest_version: "0.9", skipped_version: "", update_checks_off: false };
  assert.deepEqual(rollbackSkipCandidate(base, "0.9"), { version: "0.9", label: "Skip v0.9" });
  assert.deepEqual(rollbackSkipCandidate(base, "v0.9"), { version: "v0.9", label: "Skip v0.9" });
  // Newer version already out -> no skip offer.
  assert.equal(rollbackSkipCandidate({ ...base, latest_version: "1.0" }, "0.9"), null);
  // Already skipped -> no skip offer.
  assert.equal(rollbackSkipCandidate({ ...base, skipped_version: "0.9" }, "0.9"), null);
  // Update checks off -> no skip offer.
  assert.equal(rollbackSkipCandidate({ ...base, update_checks_off: true }, "0.9"), null);
  assert.equal(rollbackSkipCandidate({ ...base, update_checks_off: 1 }, "0.9"), null);
  // Missing version -> no skip offer.
  assert.equal(rollbackSkipCandidate(base, ""), null);
  assert.equal(rollbackSkipCandidate({ ...base, latest_version: "" }, "0.9"), null);
});

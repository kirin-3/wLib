// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import {
  dropInOrder,
  isMadeForMismatch,
  modNotes,
  modProgressText,
  modSizeText,
  modsTabLabel,
  moveInOrder,
  previewCounts,
  restoreConfirmMessage,
  restoreMods,
  restoreNotice,
  restoreWarnings,
  shareSummaries,
  targetLabel,
  targetText,
  turnedOffText,
  updateModLines,
} from "./gameMods.ts";
import type { GameMod } from "../services/api";

const mod = (fields: Partial<GameMod> = {}): GameMod => ({
  id: "a",
  name: "A",
  enabled: false,
  made_for: "",
  source: "",
  target: "",
  file_count: 1,
  size: 0,
  added_at: "",
  note: null,
  shares: [],
  ...fields,
});

test("version mismatch note names both versions", () => {
  assert.equal(isMadeForMismatch("0.5", "0.6"), true);
  assert.equal(isMadeForMismatch("v0.6", "0.6"), false);
  assert.equal(isMadeForMismatch("V 0.6", "0.6"), false);
  assert.equal(isMadeForMismatch("0.6 Final", "0.6"), false);
  assert.equal(isMadeForMismatch("0.6-a", "0.6a"), false);
  assert.equal(isMadeForMismatch("", "0.6"), false);
  assert.equal(isMadeForMismatch("0.5", ""), false);
  assert.deepEqual(modNotes(mod({ made_for: "0.5" }), "0.6"), [
    { kind: "version", text: "Made for 0.5, game is 0.6" },
  ]);
  assert.deepEqual(modNotes(mod({ made_for: "v0.6" }), "0.6"), []);
  assert.deepEqual(modNotes(mod({ made_for: "0.6 Final" }), "0.6"), []);
  assert.deepEqual(modNotes(mod({ made_for: "" }), "0.6"), []);
  assert.deepEqual(modNotes(mod({ made_for: "0.5" }), ""), []);
});

test("update notes: turned off and changed files", () => {
  const notes = modNotes(mod({ made_for: "0.5", note: { from_version: "0.5", to_version: "0.6", changed: ["www/js/plugins.js"] } }), "0.6");
  assert.deepEqual(notes, [
    { kind: "update", text: "Turned off after the update to 0.6" },
    { kind: "changed", text: "Replaces 1 file that the update changed" },
    { kind: "version", text: "Made for 0.5, game is 0.6" },
  ]);
  const plural = modNotes(mod({ note: { from_version: "", to_version: "", changed: ["a", "b"] } }), "");
  assert.deepEqual(plural.map((n) => n.text), ["Turned off after the game update", "Replaces 2 files that the update changed"]);
});

test("a mod made from added files says where they came from", () => {
  const added = mod({ added_by_hand: true, made_for: "0.8", note: { from_version: "0.8", to_version: "0.9", changed: ["a"] } });
  assert.deepEqual(modNotes(added, "0.9"), [
    { kind: "added", text: "Files added by hand to 0.8" },
    { kind: "update", text: "Off after the update to 0.9" },
    { kind: "changed", text: "Replaces 1 file that the update changed" },
    { kind: "version", text: "Made for 0.8, game is 0.9" },
  ]);
  // Turned on: the update's note is gone, where the files came from is not.
  assert.deepEqual(modNotes(mod({ added_by_hand: true, made_for: "0.8" }), "0.8").map((n) => n.text), ["Files added by hand to 0.8"]);
  assert.deepEqual(modNotes(mod({ added_by_hand: true }), "").map((n) => n.text), ["Files added by hand to an earlier version"]);
});

test("the notice after an update names both kinds of mods", () => {
  const off = [mod({ name: "Walkthrough" }), mod({ name: "Uncensor" })];
  const added = mod({ name: "Added files from 0.8", added_by_hand: true });
  assert.equal(restoreNotice(off), "The game update turned off 2 mods: Walkthrough, Uncensor.");
  assert.equal(restoreNotice([added]), "Files you added by hand were kept as a mod that is off: Added files from 0.8.");
  assert.equal(
    restoreNotice([off[0]!, added]),
    "The game update turned off 1 mod: Walkthrough. Files you added by hand were kept as a mod that is off: Added files from 0.8.",
  );
});

test("shared-file summaries", () => {
  const shares = [{ id: "b", name: "B", count: 4, paths: [] }, { id: "c", name: "C", count: 1, paths: [] }];
  assert.deepEqual(shareSummaries(mod({ shares })), ["Shares 4 files with B", "Shares 1 file with C"]);
  assert.deepEqual(shareSummaries(mod()), []);
});

test("restore confirmation names mods and reasons", () => {
  const list = [
    mod({ id: "a", name: "Changed only", made_for: "0.9", note: { from_version: "0.8", to_version: "0.9", changed: ["game/script.rpy"] } }),
    mod({ id: "b", name: "Walkthrough", made_for: "0.8", note: { from_version: "0.8", to_version: "0.9", changed: [] } }),
    mod({ id: "c", name: "Uncensor", made_for: "0.8", note: { from_version: "0.8", to_version: "0.9", changed: ["game/cg.rpy"] } }),
    mod({ id: "d", name: "Clean", made_for: "v0.9 Final", note: { from_version: "0.8", to_version: "0.9", changed: [] } }),
  ];
  const warnings = restoreWarnings(list, ["a", "b", "c", "d"], "0.9");
  assert.deepEqual(warnings, [
    { id: "a", name: "Changed only", changed_files: true, made_for: "" },
    { id: "b", name: "Walkthrough", changed_files: false, made_for: "0.8" },
    { id: "c", name: "Uncensor", changed_files: true, made_for: "0.8" },
  ]);
  assert.equal(restoreWarnings([list[3]!], ["d"], "0.9").length, 0);

  const singleChanged = restoreConfirmMessage([warnings[0]!]);
  assert.match(singleChanged, /^This mod may not work with the updated game:\n• Changed only: replaces files the update changed\n\nTurn the mods on anyway\?$/);

  const singleVersion = restoreConfirmMessage([warnings[1]!]);
  assert.match(singleVersion, /^This mod may not work with the updated game:\n• Walkthrough: made for 0\.8\n\nTurn the mods on anyway\?$/);

  const singleBoth = restoreConfirmMessage([warnings[2]!]);
  assert.match(singleBoth, /^This mod may not work with the updated game:\n• Uncensor: replaces files the update changed, made for 0\.8\n\nTurn the mods on anyway\?$/);

  const all = restoreConfirmMessage(warnings);
  assert.match(all, /^These mods may not work with the updated game:/);
  assert.ok(all.includes("• Changed only: replaces files the update changed"));
  assert.ok(all.includes("• Walkthrough: made for 0.8"));
  assert.ok(all.includes("• Uncensor: replaces files the update changed, made for 0.8"));
});

test("restore set keeps list order", () => {
  const list = [mod({ id: "x" }), mod({ id: "y" }), mod({ id: "z" })];
  assert.deepEqual(restoreMods(list, ["z", "x"]).map((m) => m.id), ["x", "z"]);
});

test("move and drop reorder", () => {
  assert.deepEqual(moveInOrder(["a", "b", "c"], "b", -1), ["b", "a", "c"]);
  assert.deepEqual(moveInOrder(["a", "b", "c"], "b", 1), ["a", "c", "b"]);
  assert.equal(moveInOrder(["a", "b"], "a", -1), null);
  assert.equal(moveInOrder(["a", "b"], "b", 1), null);
  assert.equal(moveInOrder(["a"], "x", 1), null);
  assert.deepEqual(dropInOrder(["a", "b", "c"], 0, 2), ["b", "c", "a"]);
  assert.deepEqual(dropInOrder(["a", "b", "c"], 2, 0), ["c", "a", "b"]);
  assert.equal(dropInOrder(["a", "b"], 1, 1), null);
  assert.equal(dropInOrder(["a", "b"], 0, 5), null);
});

test("progress, counts and labels", () => {
  assert.equal(modProgressText({ running: true, action: "inspect", done: 50, total: 200 }), "Reading the mod 25%…");
  assert.equal(modProgressText({ running: true, action: "inspect", done: 0, total: 0 }), "Reading the mod…");
  assert.equal(modProgressText({ running: true, action: "enable", done: 0, total: 0 }), "Turning the mod on…");
  assert.equal(modProgressText({ running: false, action: "enable", done: 0, total: 0 }), "");
  assert.deepEqual(previewCounts({ new: 12, replaced: 3, shared: 0, shared_with: [] }), ["12 new files", "3 replaced game files"]);
  assert.deepEqual(previewCounts({ new: 1, replaced: 1, shared: 2, shared_with: ["B"] }), ["1 new file", "1 replaced game file", "2 files that enabled mods also give (B)"]);
  assert.equal(targetLabel(""), "The game folder");
  assert.equal(targetLabel("www"), "www/");
  assert.equal(targetText(""), "Into the game folder");
  assert.equal(targetText("www"), "Into www/");
  assert.equal(modsTabLabel(0), "Mods");
  assert.equal(modsTabLabel(3), "Mods (3)");
  assert.equal(turnedOffText(2), "2 mods were turned off");
  assert.equal(turnedOffText(1), "1 mod was turned off");
  assert.match(modSizeText(mod({ file_count: 5, size: 2048 })), /^5 files · /);
});

test("updateModLines says how many mods were turned off and where they went", () => {
  assert.deepEqual(updateModLines({}), []);
  assert.deepEqual(updateModLines({ mods_moved: 0, mods_turned_off: 0, removed_old: false }), []);
  assert.deepEqual(updateModLines({ mods_moved: 3, mods_turned_off: 2, removed_old: true }), [
    "2 mods were turned off. Turn them on again in the Mods tab.",
  ]);
  assert.deepEqual(updateModLines({ mods_moved: 1, mods_turned_off: 0, removed_old: false }), [
    "The mods moved to the new version. The old version that was kept has no mods.",
  ]);
  assert.deepEqual(
    updateModLines({ mods_moved: 2, mods_turned_off: 2, removed_old: false, kept_version_target: { id: 1 } }),
    [
      "2 mods were turned off. Turn them on again in the Mods tab.",
      "The previous version kept its mods.",
    ],
  );
  assert.deepEqual(
    updateModLines({
      mods_moved: 2,
      mods_turned_off: 1,
      removed_old: false,
      kept_version_target: { id: 1 },
      kept_mods_restore_error: "Could not turn the mods back on in the kept version: busy",
    }),
    [
      "1 mod was turned off. Turn them on again in the Mods tab.",
      "Could not turn the mods back on in the kept version: busy",
    ],
  );
});

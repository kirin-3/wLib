// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { emptyFilterSet, type LibraryFilterSet } from "./libraryFilters.ts";
import {
  addSmartEditGroup,
  buildPresetFromEditState,
  deleteSmartEditGroup,
  removeSmartEditChip,
  renameSmartCollectionEditSeries,
  restoreParkedUserFilters,
  selectSmartEditGroup,
  selectedSmartEditGroup,
  smartCollectionEditCanSave,
  smartCollectionEditHasChanges,
  startSmartCollectionEditState,
} from "./smartCollectionEdit.ts";
import type { SmartCollection } from "./libraryViewState.ts";

const withRules = (overrides: Partial<LibraryFilterSet>): LibraryFilterSet => ({
  ...emptyFilterSet(),
  ...overrides,
});

const sampleSmart = (overrides: Partial<SmartCollection> = {}): SmartCollection => {
  const rules = overrides.rules ?? withRules({ filterEngines: ["Ren'Py"], filterStatuses: ["Playing"] });
  return {
    name: "Ren'Py now",
    rules,
    groups: overrides.groups ?? [rules],
    sort: { sortBy: "weighted_rating", sortDir: "desc" },
    ...overrides,
  };
};

test("starts edit state from stored rules and detects rule and sort changes", () => {
  const smart = sampleSmart();
  const state = startSmartCollectionEditState(smart, { sortBy: "title", sortDir: "asc" });
  assert.equal(state.name, "Ren'Py now");
  assert.equal(smartCollectionEditHasChanges(state), false);
  assert.equal(smartCollectionEditCanSave(state), true);

  // Mutating the draft does not mutate the original smart collection or baseline.
  selectedSmartEditGroup(state).filterTags = ["sandbox"];
  assert.deepEqual(smart.rules.filterTags, []);
  assert.equal(smartCollectionEditHasChanges(state), true);

  // Reverting the draft clears the dirty flag.
  selectedSmartEditGroup(state).filterTags = [];
  assert.equal(smartCollectionEditHasChanges(state), false);

  // Changing sort alone marks the edit state dirty.
  state.sort = { sortBy: "last_played", sortDir: "desc" };
  assert.equal(smartCollectionEditHasChanges(state), true);
});

test("falls back to the current sort when the smart collection has no stored sort", () => {
  const state = startSmartCollectionEditState(sampleSmart({ sort: null }), {
    sortBy: "date_added",
    sortDir: "desc",
  });
  assert.deepEqual(state.sort, { sortBy: "date_added", sortDir: "desc" });
  assert.equal(smartCollectionEditHasChanges(state), false);
});

test("series renames update all draft and baseline groups while preserving unsaved edits", () => {
  const g1 = withRules({ filterSeries: ["SAGA", "Target"], filterExcludedSeries: ["saga", "Other"] });
  const g2 = withRules({ filterSeries: ["saga"] });
  const smart = sampleSmart({ rules: g1, groups: [g1, g2] });
  const state = startSmartCollectionEditState(smart, { sortBy: "title", sortDir: "asc" });
  renameSmartCollectionEditSeries(state, "Saga", "Target");
  assert.deepEqual(state.draftGroups[0]?.filterSeries, ["Target"]);
  assert.deepEqual(state.draftGroups[0]?.filterExcludedSeries, ["Target", "Other"]);
  assert.deepEqual(state.draftGroups[1]?.filterSeries, ["Target"]);
  assert.deepEqual(state.initialGroups, state.draftGroups);
  assert.equal(smartCollectionEditHasChanges(state), false);
  assert.deepEqual(smart.rules.filterSeries, ["SAGA", "Target"]);

  selectedSmartEditGroup(state).filterTags = ["sandbox"];
  selectedSmartEditGroup(state).filterSeries = ["Target", "Draft only"];
  renameSmartCollectionEditSeries(state, "target", "New Saga");
  assert.deepEqual(state.draftGroups[0]?.filterSeries, ["New Saga", "Draft only"]);
  assert.deepEqual(state.initialGroups[0]?.filterSeries, ["New Saga"]);
  assert.deepEqual(state.draftGroups[1]?.filterSeries, ["New Saga"]);
  assert.equal(smartCollectionEditHasChanges(state), true);
  const preset = buildPresetFromEditState(state);
  assert.deepEqual(preset.filterSeries, ["New Saga", "Draft only"]);
  assert.deepEqual(preset.orGroups[0]?.filterSeries, ["New Saga"]);
});

test("blocks saving when every rule in every group is removed and builds a clean preset otherwise", () => {
  const state = startSmartCollectionEditState(sampleSmart(), { sortBy: "title", sortDir: "asc" });
  selectedSmartEditGroup(state).filterEngines = [];
  selectedSmartEditGroup(state).filterStatuses = [];
  assert.equal(smartCollectionEditCanSave(state), false);

  // Adding a second group with a rule allows saving; empty group 1 is dropped on build.
  addSmartEditGroup(state);
  assert.equal(state.selectedGroup, 1);
  selectedSmartEditGroup(state).filterExcludedTags = ["netorare"];
  assert.equal(smartCollectionEditCanSave(state), true);

  const saved = buildPresetFromEditState(state);
  assert.equal(saved.name, "Ren'Py now");
  assert.deepEqual(saved.filterExcludedTags, ["netorare"]);
  assert.deepEqual(saved.orGroups, []);
  assert.equal(saved.sortBy, "weighted_rating");
  assert.equal(saved.sortDir, "desc");

  const asNew = buildPresetFromEditState(state, "  No NTR  ");
  assert.equal(asNew.name, "No NTR");
  assert.deepEqual(asNew.filterExcludedTags, ["netorare"]);
});

test("add a group in edit mode, switch, delete, remove chip, cancel, and restore user groups", () => {
  const userGroups = [
    withRules({ filterInstallState: "installed", filterStatuses: ["Plan to play"], filterTagMatch: "any" }),
    withRules({ filterOwnership: "wishlist", filterStatuses: ["Not started"] }),
  ];
  const smart = sampleSmart();
  const state = startSmartCollectionEditState(
    smart,
    { sortBy: "title", sortDir: "asc" },
    { groups: userGroups, selectedGroup: 1 },
  );

  // Add group 2 in edit mode and set Unity engine.
  addSmartEditGroup(state);
  assert.equal(state.draftGroups.length, 2);
  assert.equal(state.selectedGroup, 1);
  assert.equal(smartCollectionEditHasChanges(state), true);
  selectedSmartEditGroup(state).filterEngines = ["Unity"];

  // Switch to group 1 and back.
  selectSmartEditGroup(state, 0);
  assert.equal(state.selectedGroup, 0);
  assert.deepEqual(selectedSmartEditGroup(state).filterEngines, ["Ren'Py"]);
  selectSmartEditGroup(state, 1);
  assert.deepEqual(selectedSmartEditGroup(state).filterEngines, ["Unity"]);

  // Build preset puts group 1 in flat keys and group 2 in orGroups.
  const built = buildPresetFromEditState(state);
  assert.deepEqual(built.filterEngines, ["Ren'Py"]);
  assert.deepEqual(built.filterStatuses, ["Playing"]);
  assert.equal(built.orGroups.length, 1);
  assert.deepEqual(built.orGroups[0]?.filterEngines, ["Unity"]);

  // Removing the last chip of group 2 drops group 2 and returns to group 1.
  removeSmartEditChip(state, 1, { kind: "engine", value: "Unity", excluded: false });
  assert.equal(state.draftGroups.length, 1);
  assert.equal(state.selectedGroup, 0);
  assert.equal(smartCollectionEditHasChanges(state), false);

  // Adding and deleting group 2 works cleanly.
  addSmartEditGroup(state);
  assert.equal(state.draftGroups.length, 2);
  deleteSmartEditGroup(state);
  assert.equal(state.draftGroups.length, 1);
  assert.equal(state.selectedGroup, 0);

  // Restoring parked user groups on Save / Cancel returns both groups and selectedGroup=1 untouched.
  const restored = restoreParkedUserFilters(state);
  assert.equal(restored.groups.length, 2);
  assert.equal(restored.selectedGroup, 1);
  assert.equal(restored.groups[0]?.filterTagMatch, "any");
  assert.equal(restored.groups[1]?.filterOwnership, "wishlist");
});

test("canceling an ownership edit in smart collection edit mode leaves original ownership and install state intact", () => {
  const smart = {
    name: "Owned Backlog",
    rules: withRules({ filterOwnership: "owned", filterInstallState: "not_installed" }),
    groups: [withRules({ filterOwnership: "owned", filterInstallState: "not_installed" })],
    sort: { sortBy: "title" as const, sortDir: "asc" as const },
  };
  const state = startSmartCollectionEditState(
    smart,
    { sortBy: "title", sortDir: "asc" },
    { groups: [emptyFilterSet()], selectedGroup: 0 },
  );
  selectedSmartEditGroup(state).filterOwnership = "wishlist";
  assert.equal(smartCollectionEditHasChanges(state), true);
  // Cancel restores parked user filters and leaves original smart collection untouched.
  restoreParkedUserFilters(state);
  assert.equal(smart.groups[0]?.filterOwnership, "owned");
  assert.equal(smart.groups[0]?.filterInstallState, "not_installed");
});

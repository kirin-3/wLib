// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { emptyFilterSet } from "./libraryFilters.ts";
import {
  buildPresetFromEditState,
  renameSmartCollectionEditSeries,
  smartCollectionEditCanSave,
  smartCollectionEditHasChanges,
  startSmartCollectionEditState,
} from "./smartCollectionEdit.ts";
import type { SmartCollection } from "./libraryViewState.ts";

const sampleSmart = (overrides: Partial<SmartCollection> = {}): SmartCollection => ({
  name: "Ren'Py now",
  rules: {
    ...emptyFilterSet(),
    filterEngines: ["Ren'Py"],
    filterStatuses: ["Playing"],
  },
  sort: { sortBy: "weighted_rating", sortDir: "desc" },
  ...overrides,
});

test("starts edit state from stored rules and detects rule and sort changes", () => {
  const smart = sampleSmart();
  const state = startSmartCollectionEditState(smart, { sortBy: "title", sortDir: "asc" });
  assert.equal(state.name, "Ren'Py now");
  assert.equal(smartCollectionEditHasChanges(state), false);
  assert.equal(smartCollectionEditCanSave(state), true);

  // Mutating the draft does not mutate the original smart collection or baseline.
  state.draft.filterTags = ["sandbox"];
  assert.deepEqual(smart.rules.filterTags, []);
  assert.equal(smartCollectionEditHasChanges(state), true);

  // Reverting the draft clears the dirty flag.
  state.draft.filterTags = [];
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

test("series renames update draft and baseline while preserving unsaved edits", () => {
  const smart = sampleSmart({
    rules: {
      ...emptyFilterSet(),
      filterSeries: ["SAGA", "Target"],
      filterExcludedSeries: ["saga", "Other"],
    },
  });
  const state = startSmartCollectionEditState(smart, { sortBy: "title", sortDir: "asc" });
  renameSmartCollectionEditSeries(state, "Saga", "Target");
  assert.deepEqual(state.draft.filterSeries, ["Target"]);
  assert.deepEqual(state.draft.filterExcludedSeries, ["Target", "Other"]);
  assert.deepEqual(state.initial, state.draft);
  assert.equal(smartCollectionEditHasChanges(state), false);
  assert.deepEqual(smart.rules.filterSeries, ["SAGA", "Target"]);

  state.draft.filterTags = ["sandbox"];
  state.draft.filterSeries = ["Target", "Draft only"];
  renameSmartCollectionEditSeries(state, "target", "New Saga");
  assert.deepEqual(state.draft.filterSeries, ["New Saga", "Draft only"]);
  assert.deepEqual(state.initial.filterSeries, ["New Saga"]);
  assert.deepEqual(state.draft.filterExcludedSeries, ["New Saga", "Other"]);
  assert.deepEqual(state.draft.filterTags, ["sandbox"]);
  assert.equal(smartCollectionEditHasChanges(state), true);
  assert.deepEqual(buildPresetFromEditState(state).filterSeries, ["New Saga", "Draft only"]);
});

test("blocks saving when every rule is removed and builds a clean preset otherwise", () => {
  const state = startSmartCollectionEditState(sampleSmart(), { sortBy: "title", sortDir: "asc" });
  state.draft.filterEngines = [];
  state.draft.filterStatuses = [];
  assert.equal(smartCollectionEditCanSave(state), false);

  state.draft.filterExcludedTags = ["netorare"];
  assert.equal(smartCollectionEditCanSave(state), true);

  const saved = buildPresetFromEditState(state);
  assert.equal(saved.name, "Ren'Py now");
  assert.deepEqual(saved.filterExcludedTags, ["netorare"]);
  assert.equal(saved.sortBy, "weighted_rating");
  assert.equal(saved.sortDir, "desc");

  const asNew = buildPresetFromEditState(state, "  No NTR  ");
  assert.equal(asNew.name, "No NTR");
  assert.deepEqual(asNew.filterExcludedTags, ["netorare"]);
});

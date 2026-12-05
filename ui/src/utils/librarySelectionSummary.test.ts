// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import type { GameRecord } from "../services/api.ts";
import {
  bulkRemoveWithHiddenConfirmOptions,
  formatSelectionSummary,
  hiddenSelectionNote,
  summarizeLibrarySelection,
} from "./librarySelectionSummary.ts";

function makeGame(id: number, title = `Game ${id}`): GameRecord {
  return {
    id,
    title,
    exe_path: `/games/${id}/game.exe`,
  };
}

test("summarizeLibrarySelection keeps hidden selected games and drops missing ids", () => {
  const all = [makeGame(1, "Alpha"), makeGame(2, "Beta"), makeGame(3, "Gamma")];
  const visibleIds = [1];
  const selectedIds = new Set([1, 2, 3, 999]);

  const summary = summarizeLibrarySelection(all, visibleIds, selectedIds);
  assert.deepEqual(summary.selected.map((g) => g.id), [1, 2, 3]);
  assert.deepEqual(summary.visible.map((g) => g.id), [1]);
  assert.deepEqual(summary.hidden.map((g) => g.id), [2, 3]);
  assert.equal(summary.totalCount, 3);
  assert.equal(summary.visibleCount, 1);
  assert.equal(summary.hiddenCount, 2);
});

test("summarizeLibrarySelection accepts a Set of visible ids and handles all-hidden selections", () => {
  const all = [makeGame(1, "Alpha"), makeGame(2, "Beta")];
  const summary = summarizeLibrarySelection(all, new Set<number>(), new Set([1, 2]));
  assert.equal(summary.totalCount, 2);
  assert.equal(summary.visibleCount, 0);
  assert.equal(summary.hiddenCount, 2);
});

test("formatSelectionSummary shows hidden count only when games are hidden", () => {
  assert.equal(formatSelectionSummary(3, 0), "3 selected");
  assert.equal(formatSelectionSummary(3, 1), "3 selected (1 hidden by filters)");
  assert.equal(formatSelectionSummary(3, 3), "3 selected (3 hidden by filters)");
});

test("hiddenSelectionNote handles single, partial and all-hidden cases", () => {
  assert.equal(hiddenSelectionNote(0, 3), "");
  assert.equal(hiddenSelectionNote(1, 1), "This game is currently hidden by your filters.");
  assert.equal(hiddenSelectionNote(1, 3), "1 of these games is currently hidden by your filters.");
  assert.equal(hiddenSelectionNote(2, 3), "2 of these games are currently hidden by your filters.");
  assert.equal(hiddenSelectionNote(3, 3), "All 3 games are currently hidden by your filters.");
});

test("bulkRemoveWithHiddenConfirmOptions lists visible and hidden games for small selections", () => {
  const all = [makeGame(1, "Alpha"), makeGame(2, "Beta"), makeGame(3, "Gamma")];
  const summary = summarizeLibrarySelection(all, [1], new Set([1, 2, 3]));
  const options = bulkRemoveWithHiddenConfirmOptions(summary);

  assert.equal(options.title, "Remove 3 games from library?");
  assert.equal(options.confirmLabel, "Remove from library");
  assert.equal(options.cancelLabel, "Cancel");
  assert.equal(options.danger, true);
  assert.match(options.message, /2 of the 3 selected games are currently hidden by your filters/);
  assert.match(options.message, /• Alpha\n/);
  assert.match(options.message, /• Beta \(hidden by filters\)/);
  assert.match(options.message, /• Gamma \(hidden by filters\)/);
});

test("bulkRemoveWithHiddenConfirmOptions handles a single hidden game and large selections", () => {
  const one = summarizeLibrarySelection([makeGame(1, "Alpha")], [], new Set([1]));
  const oneOptions = bulkRemoveWithHiddenConfirmOptions(one);
  assert.equal(oneOptions.title, "Remove Alpha from library?");
  assert.match(oneOptions.message, /Alpha is currently hidden by your filters/);

  const many = Array.from({ length: 15 }, (_, index) => makeGame(index + 1, `Title ${index + 1}`));
  const large = summarizeLibrarySelection(many, [1, 2, 3], new Set(many.map((g) => g.id)));
  const largeOptions = bulkRemoveWithHiddenConfirmOptions(large);
  assert.equal(largeOptions.title, "Remove 15 games from library?");
  assert.match(largeOptions.message, /• Title 4 \(hidden by filters\)/);
  assert.match(largeOptions.message, /… and 2 more hidden by filters/);
  assert.match(largeOptions.message, /Plus 3 visible games\./);
});

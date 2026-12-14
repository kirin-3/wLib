// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";

import {
  LIBRARY_BATCH_PARTIAL_MAX,
  LibraryChangeCollector,
  changedGameIds,
  libraryRefreshEvent,
  refreshEventGameIds,
} from "./libraryRefresh.ts";

test("a change names its games, or asks for a full refresh", () => {
  assert.deepEqual(changedGameIds({ success: true, changed_game_ids: [3, 3, 5] }), [3, 5]);
  assert.deepEqual(changedGameIds({ success: true, changed_game_ids: [] }), []);
  for (const result of [{ success: true }, { changed_game_ids: "3" }, { changed_game_ids: [1.5] }, null, undefined, 4]) {
    assert.equal(changedGameIds(result), null);
  }
});

test("a single change sends a partial event; none for an empty list; full without ids", () => {
  const partial = libraryRefreshEvent([4]);
  assert.ok(partial);
  assert.equal(partial.type, "wlib-refresh-library");
  assert.deepEqual(refreshEventGameIds(partial), [4]);
  assert.equal(libraryRefreshEvent([]), null);
  const full = libraryRefreshEvent(null);
  assert.ok(full);
  assert.equal(refreshEventGameIds(full), null);
  // An event sent by older code or the backend without detail is full.
  assert.equal(refreshEventGameIds(new Event("wlib-refresh-library")), null);
  assert.equal(refreshEventGameIds(new CustomEvent("wlib-refresh-library", { detail: { gameIds: [] } })), null);
});

test("a batch of partial changes sends one event with every id", () => {
  const batch = new LibraryChangeCollector();
  assert.equal(batch.take(), undefined);
  batch.add([1, 2]);
  batch.add([]);
  batch.add([2, 3]);
  assert.deepEqual(batch.take(), [1, 2, 3]);
  // take() empties it.
  assert.equal(batch.take(), undefined);
  batch.add([]);
  assert.equal(batch.take(), undefined);
});

test("a full change in a batch makes the whole batch full", () => {
  const batch = new LibraryChangeCollector();
  batch.add([1]);
  batch.add(null);
  batch.add([2]);
  assert.equal(batch.take(), null);
});

test("a batch over the limit becomes full", () => {
  const batch = new LibraryChangeCollector();
  batch.add(Array.from({ length: LIBRARY_BATCH_PARTIAL_MAX }, (_, index) => index + 1));
  assert.equal(batch.take()?.length, LIBRARY_BATCH_PARTIAL_MAX);
  batch.add(Array.from({ length: LIBRARY_BATCH_PARTIAL_MAX }, (_, index) => index + 1));
  batch.add([LIBRARY_BATCH_PARTIAL_MAX + 1]);
  assert.equal(batch.take(), null);
});

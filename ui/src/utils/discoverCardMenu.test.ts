// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { discoverCardMenuItems } from "./discoverCardMenu.ts";

const labels = (card: Parameters<typeof discoverCardMenuItems>[0]) => discoverCardMenuItems(card).map((item) => item.label);

test("F95 and LC game not in the library", () => {
  assert.deepEqual(labels({ f95_id: 223393, lc_id: 1234, library: null }), [
    "Preview", "Add to wishlist", "Open F95 thread", "Copy F95 thread link", "Open LC thread", "Copy LC thread link",
  ]);
  const items = discoverCardMenuItems({ f95_id: 223393, lc_id: 1234, library: null });
  assert.deepEqual(items.filter((item) => item.separatorBefore).map((item) => item.id), ["open-f95"]);
});

test("DLsite-only game has no thread items or separator", () => {
  const items = discoverCardMenuItems({ f95_id: null, lc_id: null, library: null });
  assert.deepEqual(items.map((item) => item.label), ["Preview", "Add to wishlist"]);
  assert.ok(items.every((item) => !item.separatorBefore));
});

test("library game shows Open in library; LC-only gets LC items", () => {
  assert.deepEqual(labels({ f95_id: null, lc_id: 9, library: { state: "wishlisted", game_id: 1 } }), [
    "Preview", "Open in library", "Open LC thread", "Copy LC thread link",
  ]);
});

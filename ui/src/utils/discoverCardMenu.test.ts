// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { discoverCardMenuItems } from "./discoverCardMenu.ts";

const labels = (card: Parameters<typeof discoverCardMenuItems>[0]) => discoverCardMenuItems(card).map((item) => item.label);

test("F95 and LC game not in the library", () => {
  assert.deepEqual(labels({ f95_id: 223393, lc_id: 1234, library: null, developer: "Studio X" }), [
    "Preview", "Add to wishlist", "Open F95 thread", "Copy F95 thread link", "Open LC thread", "Copy LC thread link",
    "Hide this game", "Hide developer “Studio X”",
  ]);
  const items = discoverCardMenuItems({ f95_id: 223393, lc_id: 1234, library: null, developer: "Studio X" });
  assert.deepEqual(items.filter((item) => item.separatorBefore).map((item) => item.id), ["open-f95", "hide-game"]);
});

test("DLsite-only game without a developer has no thread and no developer item", () => {
  const items = discoverCardMenuItems({ f95_id: null, lc_id: null, library: null, developer: "" });
  assert.deepEqual(items.map((item) => item.label), ["Preview", "Add to wishlist", "Hide this game"]);
  assert.deepEqual(items.filter((item) => item.separatorBefore).map((item) => item.id), ["hide-game"]);
});

test("library game shows Open in library; LC-only gets LC items", () => {
  assert.deepEqual(labels({ f95_id: null, lc_id: 9, library: { state: "wishlisted", game_id: 1 }, developer: "" }), [
    "Preview", "Open in library", "Open LC thread", "Copy LC thread link", "Hide this game",
  ]);
});

test("a hidden game lists one Unhide item per reason", () => {
  const card = { f95_id: null, lc_id: null, library: null, developer: "Studio X" };
  assert.deepEqual(
    discoverCardMenuItems({
      ...card,
      hidden: [{ kind: "game", value: "f95:1", label: "Echo" }, { kind: "developer", value: "studio x", label: "studio x" }],
    }).slice(2).map((item) => [item.id, item.label]),
    [["unhide-0", "Unhide this game"], ["unhide-1", "Unhide developer “studio x”"]],
  );
  // Hidden by a tag and by another name of the developer: the rest stays offered.
  assert.deepEqual(
    labels({
      ...card,
      hidden: [{ kind: "developer", value: "Appetite", label: "Appetite" }, { kind: "tag", value: "netorare", label: "netorare" }],
    }).slice(2),
    ["Hide this game", "Unhide developer “Appetite”", "Hide developer “Studio X”", "Unhide tag “netorare”"],
  );
});

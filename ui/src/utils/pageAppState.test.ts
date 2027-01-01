// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { collectPageState, resumePage } from "./pageResume.ts";
import { keepAppState, type AppMemory } from "./pageAppState.ts";
import { discoverSession } from "./discoverView.ts";
import { dismissToast, notify, notifyUndo, toasts } from "./toast.ts";

test("what the app told before is not told again, and unread notices come back", () => {
  let poll = { lastUpdateProgress: "3/3", firstUpdatePollDone: true, wasUpdateRunning: false, lastInfoRefreshToast: "[1]", lastSyncProblem: "offline" };
  let offered: string[] | null = ["job-1"];
  const made: string[] = [];
  const memory: AppMemory = {
    notifiedFinishedIds: new Set([4]), notifiedAbandonedIds: new Set([5]), shownOfferKeys: new Set(["a.zip"]),
    poll: { read: () => poll, write: (kept) => { poll = kept; } },
    notices: { updated: (version) => { made.push(version); }, "new-style": () => { made.push("style"); } },
    downloads: { offeredIds: () => offered, restoreOffered: (ids) => { offered = ids; } },
  };
  keepAppState(memory);
  Object.assign(discoverSession, { opened: true, search: "academy", activeSearch: "My VNs" });
  notify("Saved.", "success");
  notify("Launch failed", "error", "Game launch failed", undefined, { key: "launch" });
  notify("wLib updated to v2.1.0", "info", "", { label: "See what's new", run: () => {} }, { again: { name: "updated", value: "2.1.0" } });
  notify("wLib has a new look", "info", "", { label: "Switch to Classic", run: () => {} }, { key: "new-style", stays: true, again: { name: "new-style" } });
  notify("With a button", "info", "", { label: "Open", run: () => {} });
  const undo = notifyUndo("Removed", async () => {});
  const state = JSON.parse(JSON.stringify(collectPageState("/"))) as unknown;

  for (const toast of [...toasts]) dismissToast(toast.id);
  void undo;
  memory.notifiedFinishedIds.clear(); memory.notifiedAbandonedIds.clear(); memory.shownOfferKeys.clear();
  offered = null;
  Object.assign(discoverSession, { opened: false, search: "", activeSearch: "" });
  const told = poll;
  poll = { lastUpdateProgress: "", firstUpdatePollDone: false, wasUpdateRunning: false, lastInfoRefreshToast: "", lastSyncProblem: "" };

  resumePage({ resumed: true, state }, "/other");
  assert.deepEqual([...memory.notifiedFinishedIds, ...memory.notifiedAbandonedIds], [4, 5]);
  assert.deepEqual([...memory.shownOfferKeys], ["a.zip"]);
  assert.deepEqual(poll, told);
  assert.deepEqual(offered, ["job-1"]);
  // Discover's search too, although another page was open.
  const { opened: wasOpen, search, activeSearch } = discoverSession;
  assert.deepEqual([wasOpen, search, activeSearch], [true, "academy", "My VNs"]);
  assert.deepEqual(toasts.map(({ message, type, title, key }) => [message, type, title, key]), [
    ["Saved.", "success", "", undefined], ["Launch failed", "error", "Game launch failed", "launch"],
  ]);
  // The page made these itself, so they have its language and a button that works.
  assert.deepEqual(made, ["2.1.0", "style"]);
  for (const toast of [...toasts]) dismissToast(toast.id);

  // Downloads that were never read: everything finished is old, as at a start.
  offered = null;
  resumePage({ resumed: true, state: { path: "/", values: { "app.downloads": null, "app.notices": [{ message: 1 }, { again: "gone" }, { again: "toString" }, null], "app.poll": 3 } } }, "/");
  assert.equal(offered, null);
  assert.equal(toasts.length, 0);
});

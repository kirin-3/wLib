// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";

import { useLanguage } from "../i18n/index.ts";
import { dismissToast, errorReason, followPageVisibility, notify, notifyUndo, setToastHeld, toasts } from "./toast.ts";

test("action toasts close after 8 s while error action toasts stay", (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  const before = toasts.length;
  let ran = false;
  const actionId = notify("Eternum 0.8 is waiting in Downloads.", "info", "Update ready", {
    label: "Install update",
    run: () => {
      ran = true;
    },
  });
  const successActionId = notify("Added to Downloads.", "success", "", {
    label: "Open Downloads",
    run: () => {},
  });
  const errorActionId = notify("Sync failed.", "error", "Library sync", {
    label: "Open Sync",
    run: () => {},
  });
  const actionToast = toasts.find((item) => item.id === actionId);
  assert.equal(toasts.length, before + 3);
  assert.equal(actionToast?.action?.label, "Install update");
  actionToast?.action?.run();
  assert.equal(ran, true);
  // Plain toasts carry no action and close after 5 s.
  const plainId = notify("Plain message.", "info");
  assert.equal(toasts.find((item) => item.id === plainId)?.action, undefined);
  context.mock.timers.tick(5000);
  assert.ok(!toasts.some((item) => item.id === plainId));
  assert.ok(toasts.some((item) => item.id === actionId));
  assert.ok(toasts.some((item) => item.id === successActionId));
  context.mock.timers.tick(2999);
  assert.ok(toasts.some((item) => item.id === actionId));
  assert.ok(toasts.some((item) => item.id === successActionId));
  context.mock.timers.tick(1);
  assert.ok(!toasts.some((item) => item.id === actionId));
  assert.ok(!toasts.some((item) => item.id === successActionId));
  // Error toast with an action stays until dismissed.
  context.mock.timers.tick(30000);
  assert.ok(toasts.some((item) => item.id === errorActionId));
  dismissToast(errorActionId);
  assert.equal(toasts.length, before);
});

test("a plain toast pauses while held and closes 5 s after release", (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  const id = notify("Saved.", "info");
  context.mock.timers.tick(3000);
  setToastHeld(id, true);
  context.mock.timers.tick(10000);
  assert.ok(toasts.some((item) => item.id === id));
  setToastHeld(id, false);
  context.mock.timers.tick(4999);
  assert.ok(toasts.some((item) => item.id === id));
  context.mock.timers.tick(1);
  assert.ok(!toasts.some((item) => item.id === id));
});

test("an action toast held for 20 s closes 8 s after release", (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  const id = notify("Update ready.", "info", "Download ready", {
    label: "Install update",
    run: () => {},
  });
  setToastHeld(id, true);
  context.mock.timers.tick(20000);
  assert.ok(toasts.some((item) => item.id === id));
  setToastHeld(id, false);
  context.mock.timers.tick(7999);
  assert.ok(toasts.some((item) => item.id === id));
  context.mock.timers.tick(1);
  assert.ok(!toasts.some((item) => item.id === id));
});

test("a held error toast still stays after release", (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  const id = notify("Sync failed.", "error", "Library sync", {
    label: "Open Sync",
    run: () => {},
  });
  setToastHeld(id, true);
  context.mock.timers.tick(10000);
  setToastHeld(id, false);
  context.mock.timers.tick(30000);
  assert.ok(toasts.some((item) => item.id === id));
  dismissToast(id);
});

test("dismissToast removes only the matching toast", () => {
  notify("First", "info");
  notify("Second", "info");
  const first = toasts[0];
  const second = toasts[toasts.length - 1];
  if (first) dismissToast(first.id);
  assert.ok(!toasts.some((toast) => toast.id === first?.id));
  assert.ok(toasts.some((toast) => toast.id === second?.id));
  if (second) dismissToast(second.id);
});

test("undo expiry pauses while held and restarts on release", async (context) => {
  const { notifyUndo } = await import("./toast.ts");
  context.mock.timers.enable({ apis: ["setTimeout"] });
  let expired = 0;
  notifyUndo("Changed", async () => {}, { onExpire: () => { expired++; } });
  const toast = toasts[toasts.length - 1]!;
  context.mock.timers.tick(7000);
  setToastHeld(toast.id, true);
  context.mock.timers.tick(10000);
  assert.ok(toasts.some((item) => item.id === toast.id));
  setToastHeld(toast.id, false);
  context.mock.timers.tick(7999);
  assert.equal(expired, 0);
  context.mock.timers.tick(1);
  assert.equal(expired, 1);
  dismissToast(toast.id);
  assert.equal(expired, 1);
});

test("close expires undo, while undo runs without expiring", async (context) => {
  const { notifyUndo, runNewestUndo } = await import("./toast.ts");
  context.mock.timers.enable({ apis: ["setTimeout"] });
  let expired = 0;
  let undone = 0;
  notifyUndo("First", async () => { undone++; }, { onExpire: () => { expired++; } });
  const first = toasts[toasts.length - 1]!;
  notifyUndo("Second", async () => { undone++; }, { onExpire: () => { expired++; } });
  await runNewestUndo();
  assert.equal(undone, 1);
  assert.equal(expired, 0);
  dismissToast(first.id);
  context.mock.timers.tick(8000);
  assert.equal(expired, 1);
});

test("the same error twice gives one toast", () => {
  const before = toasts.length;
  const first = notify("Sync failed.", "error", "Sync needs attention");
  const second = notify("Sync failed.", "error", "Sync needs attention");
  assert.notEqual(first, second);
  assert.equal(toasts.length, before + 1);
  assert.equal(toasts[toasts.length - 1]?.id, second);
  dismissToast(second);
});

test("a repeated info toast restarts its timer", (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  const before = toasts.length;
  notify("Saved.", "info");
  context.mock.timers.tick(3000);
  const second = notify("Saved.", "info");
  assert.equal(toasts.length, before + 1);
  context.mock.timers.tick(2000);
  assert.ok(toasts.some((toast) => toast.id === second));
  context.mock.timers.tick(3000);
  assert.ok(!toasts.some((toast) => toast.id === second));
  assert.equal(toasts.length, before);
});

test("the same title with different text gives two toasts", () => {
  const before = toasts.length;
  const first = notify("One.", "error", "Sync");
  const second = notify("Two.", "error", "Sync");
  assert.equal(toasts.length, before + 2);
  dismissToast(first);
  dismissToast(second);
});

test("two Undo toasts with the same text both stay", async (context) => {
  const { notifyUndo } = await import("./toast.ts");
  context.mock.timers.enable({ apis: ["setTimeout"] });
  const before = toasts.length;
  notifyUndo("Removed", async () => {});
  notifyUndo("Removed", async () => {});
  assert.equal(toasts.length, before + 2);
  notify("Removed", "success");
  assert.equal(toasts.length, before + 3);
  for (const toast of toasts.slice(before)) dismissToast(toast.id);
});

test("an undo toast with a custom time expires after it and runs onExpire", async (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  const { notifyUndo } = await import("./toast.ts");
  let expired = 0;
  const id = notifyUndo("Restarting to finish the update…", async () => {}, {
    timeoutMs: 5000,
    undoLabel: "Cancel",
    onExpire: () => { expired++; },
  });
  const toast = toasts.find((item) => item.id === id);
  assert.equal(toast?.undoLabel, "Cancel");
  assert.equal(toast?.timeoutMs, 5000);
  context.mock.timers.tick(4999);
  assert.equal(expired, 0);
  assert.ok(toasts.some((item) => item.id === id));
  context.mock.timers.tick(1);
  assert.equal(expired, 1);
  assert.ok(!toasts.some((item) => item.id === id));
});

test("Undo on a timed undo toast stops it before it expires", async (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  const { notifyUndo, runUndo } = await import("./toast.ts");
  let expired = 0;
  let undone = 0;
  const id = notifyUndo("Restarting to finish the update…", async () => { undone++; }, {
    timeoutMs: 5000,
    onExpire: () => { expired++; },
  });
  context.mock.timers.tick(2000);
  await runUndo(id);
  context.mock.timers.tick(10000);
  assert.equal(undone, 1);
  assert.equal(expired, 0);
  assert.ok(!toasts.some((item) => item.id === id));
});

test("errorReason gives a readable sentence for any thrown value", () => {
  assert.equal(errorReason(new Error("Error: disk is full")), "Disk is full.");
  assert.equal(errorReason(new TypeError("network down")), "Network down.");
  assert.equal(errorReason("TypeError: Failed to fetch"), "Failed to fetch.");
  assert.equal(errorReason("wLib does not know this site or page"), "wLib does not know this site or page.");
  assert.equal(errorReason(new Error("Unknown error")), "Something went wrong. Try again.");
  assert.equal(errorReason({}), "Something went wrong. Try again.");
  assert.equal(errorReason(undefined, "Try again."), "Try again.");
  assert.equal(errorReason(new Error("Saved nothing!")), "Saved nothing!");
});

test("errorReason leaves a reason in another language as it is", () => {
  useLanguage("tr", { "frame.unknown_error": "Bilinmeyen hata" }, []);
  try {
    assert.equal(errorReason(new Error("Error: indirme klasörü yok")), "indirme klasörü yok");
    assert.equal(errorReason("文件不存在。"), "文件不存在。");
    assert.equal(errorReason("Bilinmeyen hata"), "Something went wrong. Try again.");
    assert.equal(errorReason(""), "Something went wrong. Try again.");
  } finally {
    useLanguage("en", {}, []);
  }
});

test("a keyed toast closes the open toast with the same key and ends its offer", (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  const before = toasts.length;
  let expired = 0;
  const undo = async () => {};
  const stopped = notifyUndo("Aurora: update checks stopped.", undo, { key: "update-checks:1", onExpire: () => { expired++; } });
  const other = notifyUndo("Vista: update checks stopped.", undo, { key: "update-checks:2" });
  const plain = notifyUndo("Aurora: update checks stopped.", undo);
  const resumed = notifyUndo("Aurora: update checks resumed.", undo, { key: "update-checks:1" });
  assert.deepEqual(toasts.slice(before).map((toast) => toast.id), [other, plain, resumed]);
  assert.equal(expired, 1);
  // A plain message with the key replaces the Undo offer too.
  const note = notify("Aurora: nothing to undo.", "info", "", undefined, { key: "update-checks:1" });
  assert.deepEqual(toasts.slice(before).map((toast) => toast.id), [other, plain, note]);
  assert.ok(!toasts.some((toast) => toast.id === stopped));
  // The old timers are gone; the open toasts still close on their own.
  context.mock.timers.tick(8000);
  assert.equal(toasts.length, before);
  assert.equal(expired, 1);
});

test("the time of a notice stops while the page is hidden", (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  const page = { visibilityState: "visible" };
  Object.defineProperty(globalThis, "document", { configurable: true, value: page });
  try {
    const shows = (id: number) => toasts.some((item) => item.id === id);
    const before = notify("Before the hide.", "info");
    context.mock.timers.tick(4000);
    page.visibilityState = "hidden";
    followPageVisibility();
    const during = notify("While hidden.", "success");
    // An offer that acts when it ends keeps its time: the removal must happen.
    let removed = false;
    const undo = notifyUndo("Removed.", async () => {}, { onExpire: () => { removed = true; } });
    const undoId = typeof undo === "number" ? undo : toasts.at(-1)!.id;
    context.mock.timers.tick(60_000);
    assert.ok(shows(before) && shows(during));
    assert.ok(!shows(undoId) && removed);
    page.visibilityState = "visible";
    followPageVisibility();
    context.mock.timers.tick(4999);
    assert.ok(shows(before) && shows(during));
    context.mock.timers.tick(1);
    assert.ok(!shows(before) && !shows(during));
  } finally {
    Reflect.deleteProperty(globalThis, "document");
  }
});

// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { nextTick } from "vue";

import { setInputModality } from "./inputModality.ts";
import { setStylePreference, stylePreference } from "./stylePreference.ts";
import { showStyleNotice } from "./styleNotice.ts";
import { dismissToast, runUndo, toasts } from "./toast.ts";

const notice = () => toasts.find((toast) => toast.key === "new-style");
const storage = new Map<string, string>();
globalThis.localStorage = {
  getItem: (key: string) => storage.get(key) ?? null,
  setItem: (key: string, value: string) => void storage.set(key, value),
} as Storage;

test("the button turns Classic on, and Undo brings the New style back", async () => {
  showStyleNotice();
  const shown = notice();
  assert.equal(shown?.action?.label, "Switch to Classic");
  dismissToast(shown.id);
  shown.action.run();
  assert.equal(stylePreference.value, "classic");
  const undo = toasts.at(-1);
  assert.match(undo?.message ?? "", /Classic is on/);
  await runUndo(undo!.id);
  assert.equal(stylePreference.value, "ink");
});

test("it closes when the style is changed in Settings", async () => {
  showStyleNotice();
  setStylePreference("classic");
  await nextTick();
  assert.equal(notice(), undefined);
  setStylePreference("ink");
});

test("it stays for a mouse, and closes by itself once a controller is used", async (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  showStyleNotice();
  context.mock.timers.tick(600_000);
  assert.ok(notice());
  setInputModality("controller");
  await nextTick();
  context.mock.timers.tick(19_999);
  assert.ok(notice());
  context.mock.timers.tick(1);
  assert.equal(notice(), undefined);
  // Already in use when the notice shows.
  showStyleNotice();
  context.mock.timers.tick(20_000);
  assert.equal(notice(), undefined);
  setInputModality("pointer");
});

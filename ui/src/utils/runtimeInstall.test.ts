// SPDX-License-Identifier: GPL-3.0-or-later
import { test } from "node:test";
import assert from "node:assert/strict";
import type { RuntimeInstallStatus } from "../services/api";
import { canInstallAgain, cancelledInstallNote } from "./runtimeInstall.ts";

const status = (patch: Partial<RuntimeInstallStatus> = {}): RuntimeInstallStatus =>
  ({ running: false, done: 3, total: 26, current: "", error: "", cancelled: true, prefix_changed: true, prefix: "/p", ...patch });

test("a cancelled install says that the prefix can be partly changed", () => {
  assert.equal(cancelledInstallNote(status(), "/p"),
    "Cancelled. The Wine prefix /p can be partly changed. To finish it, run the install again.");
  assert.equal(canInstallAgain(status(), "/p"), true);
});

test("a cancel before the first installer changed nothing", () => {
  assert.equal(cancelledInstallNote(status({ prefix_changed: false }), "/p"), "Cancelled before anything was installed.");
  assert.equal(canInstallAgain(status({ prefix_changed: false }), "/p"), false);
});

test("an install for another prefix does not offer the default one", () => {
  assert.match(cancelledInstallNote(status({ prefix: "/game" }), "/p"), /prefix \/game can be partly changed.*where you started it/);
  assert.equal(canInstallAgain(status({ prefix: "/game" }), "/p"), false);
});

test("nothing shows while an install runs, or when it was not cancelled", () => {
  for (const patch of [{ running: true }, { cancelled: false }, { running: true, cancelling: true, cancelled: false }]) {
    assert.equal(cancelledInstallNote(status(patch), "/p"), "");
    assert.equal(canInstallAgain(status(patch), "/p"), false);
  }
});

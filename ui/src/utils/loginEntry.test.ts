// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import type { LoginEntryReason, LoginEntryState } from "../services/api";
import { loginEntryNotes, loginSwitchDisabled } from "./loginEntry.ts";

const state = (fields: Partial<LoginEntryState> = {}): LoginEntryState =>
  ({ enabled: false, reason: "", other_copy: false, tray_available: true, ...fields });

test("the switch is off until the system has answered", () => {
  assert.equal(loginSwitchDisabled(null), true);
  assert.deepEqual(loginEntryNotes(null, "ask"), []);
});

test("each reason disables turning on, never turning off", () => {
  const reasons: LoginEntryReason[] = ["tray", "source", "environment", "path", "unsupported"];
  const texts = new Set<string>();
  for (const reason of reasons) {
    assert.equal(loginSwitchDisabled(state({ reason })), true);
    assert.equal(loginSwitchDisabled(state({ reason, enabled: true })), false);
    const [text] = loginEntryNotes(state({ reason }), "ask");
    assert.ok(text);
    texts.add(text);
  }
  assert.equal(texts.size, reasons.length);
  assert.match(loginEntryNotes(state({ reason: "tray" }), "ask")[0]!, /no system tray/);
});

test("closing the window can quit wLib unless it stays in the tray", () => {
  for (const close of ["ask", "finish", "quit"] as const) {
    for (const enabled of [true, false]) {
      assert.match(loginEntryNotes(state({ enabled }), close).join(), /can still quit wLib/);
    }
  }
  assert.deepEqual(loginEntryNotes(state({ enabled: true }), "tray"), []);
});

test("another copy is named, and can be replaced only when this one can start", () => {
  assert.match(loginEntryNotes(state({ other_copy: true }), "tray").join(), /Turn this on/);
  const blocked = loginEntryNotes(state({ other_copy: true, reason: "source" }), "tray");
  assert.equal(blocked.length, 2);
  assert.doesNotMatch(blocked.join(), /Turn this on/);
});

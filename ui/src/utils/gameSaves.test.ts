// SPDX-License-Identifier: GPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";

import { autoBackupNote, backupReasonText, formatBackupLabel, getSaveActionState, keepText, parseBackupLimit } from "./gameSaves.ts";

const base = { effective: "/saves", effectiveExists: true, eligibleDetected: 1, detected: 1, busy: false };

test("all actions are available for an existing saves folder", () => {
  assert.deepEqual(getSaveActionState(base), {
    canOpen: true,
    canBackup: true,
    canImport: true,
    canRestore: true,
    message: "",
  });
});

test("busy disables every action", () => {
  const state = getSaveActionState({ ...base, busy: true });
  assert.deepEqual([state.canOpen, state.canBackup, state.canImport, state.canRestore], [false, false, false, false]);
  assert.match(state.message, /running/);
});

test("without an effective folder the message tells the user what to do", () => {
  const several = getSaveActionState({ ...base, effective: "", effectiveExists: false, eligibleDetected: 3, detected: 3 });
  assert.equal(several.canBackup || several.canImport, false);
  assert.match(several.message, /Several folders/);
  const nothing = getSaveActionState({ ...base, effective: "", effectiveExists: false, eligibleDetected: 0, detected: 0 });
  assert.match(nothing.message, /No saves folder/);
  // Only the game's own folder was found: it is listed, so don't claim nothing was found.
  const leadOnly = getSaveActionState({ ...base, effective: "", effectiveExists: false, eligibleDetected: 0, detected: 1 });
  assert.equal(leadOnly.canBackup || leadOnly.canImport, false);
  assert.match(leadOnly.message, /Use this/);
});

test("a folder that does not exist yet can only be imported into", () => {
  const state = getSaveActionState({ ...base, effectiveExists: false });
  assert.deepEqual(
    [state.canOpen, state.canBackup, state.canImport, state.canRestore],
    [false, false, true, true],
  );
  assert.match(state.message, /does not exist/);
});

test("backup names become readable labels", () => {
  const label = (name: string) => formatBackupLabel(name, "en-US").replace(/\u202f/g, " ");
  assert.equal(label("2026-10-23_12-00-05"), "Oct 23, 2026, 12:00:05 PM");
  assert.equal(label("2026-10-23_12-00-05-1"), "Oct 23, 2026, 12:00:05 PM (2)");
  assert.equal(formatBackupLabel("notes"), "notes");
});

test("a backup says why it was made, and only what is known", () => {
  assert.equal(backupReasonText({ kind: "manual", version: "v0.9" }), "Made by you · version 0.9");
  assert.equal(backupReasonText({ kind: "restore" }), "Before a restore");
  assert.equal(
    backupReasonText({ kind: "version_switch", version: "0.9", next_version: "v0.8" }),
    "Before the switch from version 0.9 to 0.8",
  );
  assert.equal(backupReasonText({ kind: "version_switch", version: "0.9" }), "Before a version switch · version 0.9");
  // An older backup has no reason; a newer wLib can write one this one does not know.
  assert.equal(backupReasonText({}), "");
  for (const kind of ["cloud", "constructor"]) assert.equal(backupReasonText({ kind, version: "1.0" }), "version 1.0");
});

test("only a whole backup limit from 1 through 99 can replace the saved policy", () => {
  for (const draft of ["", " ", "0", "-1", "1.9", "1e1", "0x10", "100", "💾", "9".repeat(100)]) {
    assert.equal(parseBackupLimit(draft), null, draft);
  }
  for (const draft of ["1", " 17 ", "99"]) assert.equal(parseBackupLimit(draft), Number(draft));
});

test("an automatic backup is named as one", () => {
  assert.equal(backupReasonText({ kind: "session", version: "v0.9" }), "After playing · version 0.9");
});

test("the limit text names both limits only when automatic backups matter", () => {
  assert.equal(keepText("all", 5, false), "All backups are kept.");
  assert.equal(keepText(3, 5, false), "Keeping the newest 3 backups.");
  assert.equal(keepText("all", 5, true), "Keeping the newest 5 automatic backups and all other backups.");
  assert.equal(keepText(1, 1, true), "Keeping the newest 1 automatic backup and the newest 1 other backup.");
  assert.equal(keepText(3, "all", true), "Keeping all automatic backups and the newest 3 other backups.");
});

test("a game without a saves folder says that automatic backups do not run", () => {
  assert.match(autoBackupNote(true, ""), /do not run for this game until you choose a saves folder/);
  assert.equal(autoBackupNote(true, "/saves"), "");
  assert.equal(autoBackupNote(false, ""), "");
});

// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import type { AddedGameFilesResponse, OldVersionChoice } from "../services/api";
import {
  addedFilesLists,
  addedFilesOutcome,
  addedFilesResultLines,
  hasAddedFilesInfo,
  undetectedText,
  updateModsToast,
} from "./addedFiles.ts";

const check = (fields: Partial<AddedGameFilesResponse> = {}): AddedGameFilesResponse => ({
  success: true,
  status: "ok",
  timed_out: false,
  can_keep: true,
  count: 0,
  size: 0,
  files: [],
  changed_count: 0,
  changed: [],
  not_kept_count: 0,
  not_kept: [],
  ...fields,
});

test("nothing added shows nothing", () => {
  assert.equal(hasAddedFilesInfo(check()), false);
  assert.deepEqual(addedFilesLists(check(), "remove"), []);
  assert.equal(undetectedText(check(), "remove", true), "");
  for (const fields of [{ count: 1 }, { changed_count: 1 }, { not_kept_count: 1 }, { status: "no_list" }, { status: "unavailable" }] as const) {
    assert.equal(hasAddedFilesInfo(check(fields)), true);
  }
});

test("added files: one, many, and more than the list holds", () => {
  assert.deepEqual(addedFilesLists(check({ count: 1, size: 5, files: ["a"] }), "remove"), [
    { kind: "added", text: "1 file was added to this version (5 B).", paths: ["a"], more: 0 },
  ]);
  assert.deepEqual(addedFilesLists(check({ count: 12, size: 2048, files: ["a", "b"] }), "keep"), [
    { kind: "added", text: "12 files were added to this version (2.0 KB).", paths: ["a", "b"], more: 10 },
  ]);
});

test("the outcome for each old version choice, with the box on and off", () => {
  const text = (keep: boolean, choice: OldVersionChoice, count = 12) => addedFilesOutcome(keep, count, choice);
  for (const choice of ["remove", "try", "keep", "leave"] as const) {
    assert.deepEqual(text(true, choice), {
      text: "They will be kept as a mod that is turned off. You can turn it on in the Mods tab after the update.",
      warning: false,
    });
  }
  assert.deepEqual(text(false, "remove"), { text: "They will be deleted with the old version.", warning: true });
  assert.deepEqual(text(false, "try"), { text: "They stay in the previous version only.", warning: false });
  assert.deepEqual(text(false, "keep"), { text: "They stay in the previous version only.", warning: false });
  assert.deepEqual(text(false, "leave"), { text: "They stay in the old folder only.", warning: false });
  assert.match(text(true, "remove", 1).text, /^It will be kept as a mod/);
  assert.equal(text(false, "remove", 1).text, "It will be deleted with the old version.");
  assert.equal(text(false, "keep", 1).text, "It stays in the previous version only.");
});

test("files that cannot be kept, and changed files", () => {
  const lists = addedFilesLists(check({ not_kept_count: 1, not_kept: ["walkthrough.pdf"], changed_count: 1, changed: ["www/data/System.json"] }), "remove");
  assert.deepEqual(lists.map((list) => [list.kind, list.text]), [
    ["not-kept", "1 added file is not kept and will be deleted with the old version: a mod cannot hold links or files outside the game's own folder."],
    ["changed", "1 game file was changed after the install. This change is not kept."],
  ]);
  const target = addedFilesLists(check({ can_keep: false, not_kept_count: 2, not_kept: ["a", "b"], changed_count: 2, changed: ["c", "d"] }), "leave");
  assert.deepEqual(target.map((list) => list.text), [
    "2 files were added to this launch target and are not kept: it has no Mods tab.",
    "2 game files were changed after the install. These changes are not kept.",
  ]);
});

test("files that cannot be detected", () => {
  assert.equal(
    undetectedText(check({ status: "no_list" }), "remove", true),
    "wLib cannot tell which files were added to this version, because it has no list of its original files. If you added files, choose “Keep as previous version”.",
  );
  assert.match(undetectedText(check({ status: "no_list" }), "remove", false), /untick “Remove old version”\.$/);
  for (const choice of ["keep", "try", "leave"] as const) {
    assert.match(undetectedText(check({ status: "no_list" }), choice, choice !== "leave"), /its original files\.$/);
  }
  assert.match(undetectedText(check({ status: "unavailable", timed_out: true }), "remove", true), /could not be checked in time/);
  assert.match(undetectedText(check({ status: "unavailable" }), "remove", true), /could not be read\. wLib looks for added files again/);
  assert.doesNotMatch(undetectedText(check({ status: "unavailable", can_keep: false }), "remove", false), /again/);
});

test("the result and the one toast", () => {
  assert.deepEqual(addedFilesResultLines({}), []);
  assert.equal(updateModsToast({}), "");
  assert.deepEqual(addedFilesResultLines({ added_files_kept: 12 }), ["12 added files are in the Mods tab, turned off."]);
  assert.equal(updateModsToast({ added_files_kept: 1 }), "1 added file is in the Mods tab, turned off.");
  assert.equal(updateModsToast({ mods_turned_off: 2 }), "2 mods were turned off after the update.");
  assert.equal(
    updateModsToast({ mods_turned_off: 2, added_files_kept: 12 }),
    "2 mods were turned off after the update. 12 added files are in the Mods tab, turned off.",
  );
  const error = "Could not copy the added files to the new version: No space left on device.";
  assert.deepEqual(addedFilesResultLines({ added_files_error: error }), [error]);
  assert.deepEqual(addedFilesResultLines({ added_files_error: error, kept_old_folder_reason: `${error} The previous version was kept at /g.` }), []);
});

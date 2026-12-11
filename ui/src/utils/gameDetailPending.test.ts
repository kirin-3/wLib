// SPDX-License-Identifier: GPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { DETAIL_FIELD_LABELS, INSTANT_FIELDS, TEXT_FIELDS, closePromptMessage, isDetailField, isSaveShortcut, isTextField, unsavedFieldsMessage } from "./gameDetailPending.ts";

test("every blur-saved field has a label", () => {
  for (const field of TEXT_FIELDS) assert.ok(DETAIL_FIELD_LABELS[field], field);
});

test("each field saves either on blur or at once, never both", () => {
  assert.equal(INSTANT_FIELDS.length + TEXT_FIELDS.length, Object.keys(DETAIL_FIELD_LABELS).length);
  for (const field of INSTANT_FIELDS) assert.equal(isTextField(field), false, field);
  assert.ok(INSTANT_FIELDS.includes("sandbox_enabled"));
  assert.ok(INSTANT_FIELDS.includes("collections"));
  assert.equal(isDetailField("title"), true);
  assert.equal(isDetailField("play_status"), false);
});

test("fields that save from their own controls are not in the list", () => {
  const fields = Object.keys(DETAIL_FIELD_LABELS);
  for (const field of ["play_status", "is_favorite", "tags", "rating_graphics", "rating_story", "rating_fappability", "rating_gameplay", "use_custom_prefix"]) {
    assert.equal(fields.includes(field), false, field);
  }
});

test("a close with all fields saved asks nothing", () => {
  assert.equal(closePromptMessage([]), "");
});

test("one field names itself and says why it is not saved", () => {
  assert.equal(
    closePromptMessage([{ field: "exe_path", invalid: true }]),
    "Executable path is not valid. Close without saving it?",
  );
  assert.equal(
    closePromptMessage([{ field: "title", invalid: false }]),
    "Title could not be saved. Close without saving it?",
  );
});

test("more fields are listed in order", () => {
  assert.equal(
    closePromptMessage([
      { field: "title", invalid: true },
      { field: "lc_url", invalid: false },
    ]),
    "These fields are not saved: Title, LewdCorner thread URL. Close without saving them?",
  );
});

test("Ctrl+S says which fields are not saved, and nothing when all are", () => {
  assert.equal(unsavedFieldsMessage([]), "");
  assert.equal(unsavedFieldsMessage([{ field: "title", invalid: true }]), `${DETAIL_FIELD_LABELS.title} is not valid, so it is not saved.`);
  assert.equal(unsavedFieldsMessage([{ field: "title", invalid: false }]), `${DETAIL_FIELD_LABELS.title} could not be saved.`);
  assert.match(unsavedFieldsMessage([{ field: "title", invalid: false }, { field: "version", invalid: true }]), /^These fields are not saved: .+, .+\.$/);
});

test("only Ctrl+S or Cmd+S is the save shortcut", () => {
  const key = (key: string, mods: Partial<Record<"ctrlKey" | "metaKey" | "altKey" | "shiftKey", boolean>> = {}) =>
    ({ key, ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, ...mods });
  assert.equal(isSaveShortcut(key("s", { ctrlKey: true })), true);
  assert.equal(isSaveShortcut(key("S", { ctrlKey: true })), true);
  assert.equal(isSaveShortcut(key("s", { metaKey: true })), true);
  assert.equal(isSaveShortcut(key("s")), false);
  assert.equal(isSaveShortcut(key("s", { ctrlKey: true, shiftKey: true })), false);
  assert.equal(isSaveShortcut(key("s", { ctrlKey: true, altKey: true })), false);
  assert.equal(isSaveShortcut(key("d", { ctrlKey: true })), false);
});

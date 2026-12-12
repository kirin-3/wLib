// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { isSearchShortcut, isTypingTarget, type SearchShortcutEvent } from "./searchShortcut.ts";

// A stand-in for a DOM element: `closest` matches when the element is a text field.
const element = (typing: boolean): EventTarget =>
  ({ closest: (selector: string) => (typing && selector.includes("input") ? {} : null) }) as unknown as EventTarget;

const key = (value: string, fields: Partial<SearchShortcutEvent> = {}): SearchShortcutEvent => ({
  key: value,
  ctrlKey: false,
  metaKey: false,
  altKey: false,
  target: element(false),
  ...fields,
});

test("text fields count as typing; other targets do not", () => {
  assert.equal(isTypingTarget(element(true)), true);
  assert.equal(isTypingTarget(element(false)), false);
  assert.equal(isTypingTarget(null), false);
  // A window or document target has no closest().
  assert.equal(isTypingTarget({} as EventTarget), false);
});

test("Ctrl+F and Cmd+F focus search, also from a text field", () => {
  assert.equal(isSearchShortcut(key("f", { ctrlKey: true })), true);
  assert.equal(isSearchShortcut(key("F", { ctrlKey: true })), true);
  assert.equal(isSearchShortcut(key("f", { metaKey: true })), true);
  assert.equal(isSearchShortcut(key("f", { ctrlKey: true, target: element(true) })), true);
  assert.equal(isSearchShortcut(key("f")), false);
});

test("slash focuses search only outside text fields and without modifiers", () => {
  assert.equal(isSearchShortcut(key("/")), true);
  assert.equal(isSearchShortcut(key("/", { target: null })), true);
  assert.equal(isSearchShortcut(key("/", { target: element(true) })), false);
  assert.equal(isSearchShortcut(key("/", { ctrlKey: true })), false);
  assert.equal(isSearchShortcut(key("/", { metaKey: true })), false);
  assert.equal(isSearchShortcut(key("/", { altKey: true })), false);
  assert.equal(isSearchShortcut(key("a")), false);
});

// SPDX-License-Identifier: GPL-3.0-or-later
import { test } from "node:test";
import assert from "node:assert/strict";
import { repeatChange, saveErrorText } from "./saveError.ts";

test("common causes read as plain words with a next step", () => {
  for (const [raw, expected] of [
    ["database is locked", /using the wLib database.*try again/],
    ["Database locked.", /using the wLib database/],
    ["database table is locked: settings", /using the wLib database/],
    ["database or disk is full", /disk is full.*Free some space/],
    ["[Errno 28] No space left on device: '/x'", /disk is full/],
    ["[WinError 112] There is not enough space on the disk", /disk is full/],
    ["attempt to write a readonly database", /read-only.*Make it writable/],
    ["[Errno 30] Read-only file system: '/x'", /read-only/],
    ["[Errno 13] Permission denied: '/x'", /no permission.*Check the folder permissions/],
    ["[WinError 5] Access is denied: 'C:\\x'", /no permission/],
  ] as const) {
    const text = saveErrorText(raw);
    assert.match(text, expected, raw);
    assert.match(text, /try again\.$/, raw);
    assert.doesNotMatch(text, /Errno|WinError|SQLITE/, raw);
  }
});

test("an unknown cause keeps its own words", () => {
  assert.equal(saveErrorText("Error: Folder pattern must be text"), "Folder pattern must be text.");
  assert.equal(saveErrorText(""), "Something went wrong. Try again.");
});

test("repeatChange puts the chosen value back before it runs the handler again", () => {
  const seen: unknown[] = [];
  const toggle = { type: "checkbox", checked: true, value: "on" };
  const again = repeatChange({ target: toggle } as unknown as Event, () => seen.push(toggle.checked));
  toggle.checked = false; // the failed save restored the old value
  again();
  const select = { type: "select-one", value: "yes" };
  const repeat = repeatChange({ target: select } as unknown as Event, () => seen.push(select.value));
  select.value = "auto";
  repeat();
  assert.deepEqual(seen, [true, "yes"]);
});

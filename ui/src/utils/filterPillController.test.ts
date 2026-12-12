// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import {
  EXCLUDABLE_PILL_SELECTOR,
  PILL_EXCLUDE_BUTTON_SELECTOR,
  excludeFocusedPill,
  focusedExcludablePill,
  pillExcludeLabel,
} from "./filterPillController.ts";

function fakePill(state: string, withButton = true) {
  const clicks: string[] = [];
  const button = { click: () => { clicks.push("click"); } };
  const pill = {
    getAttribute: (name: string) => (name === "data-filter-state" ? state : null),
    querySelector: (selector: string) => (withButton && selector === PILL_EXCLUDE_BUTTON_SELECTOR ? button : null),
  };
  const main = { closest: (selector: string) => (selector === EXCLUDABLE_PILL_SELECTOR ? pill : null) };
  return { pill, main: main as unknown as Element, clicks };
}
const outside = { closest: () => null } as unknown as Element;

test("finds the excludable pill around the focused element", () => {
  const { pill, main } = fakePill("none");
  assert.equal(focusedExcludablePill(main), pill);
  assert.equal(focusedExcludablePill(outside), null);
  assert.equal(focusedExcludablePill(null), null);
  assert.equal(focusedExcludablePill(undefined), null);
});

test("names the X hint after the pill state", () => {
  assert.equal(pillExcludeLabel(fakePill("none").main), "Exclude");
  assert.equal(pillExcludeLabel(fakePill("include").main), "Exclude");
  assert.equal(pillExcludeLabel(fakePill("exclude").main), "Stop excluding");
  assert.equal(pillExcludeLabel(outside), null);
  assert.equal(pillExcludeLabel(null), null);
});

test("presses the pill's exclude button only on an excludable pill", () => {
  const ready = fakePill("none");
  assert.equal(excludeFocusedPill(ready.main), true);
  assert.deepEqual(ready.clicks, ["click"]);
  const noButton = fakePill("none", false);
  assert.equal(excludeFocusedPill(noButton.main), false);
  assert.deepEqual(noButton.clicks, []);
  assert.equal(excludeFocusedPill(outside), false);
  assert.equal(excludeFocusedPill(null), false);
});

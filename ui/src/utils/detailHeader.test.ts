// SPDX-License-Identifier: GPL-3.0-or-later
import { test } from "node:test";
import assert from "node:assert/strict";
import { HEADER_COLLAPSE_OFFSET, headerSettleTop, tabRevealScrollLeft, isHeaderCompact, scrollTopForTabChange, tabsStickTop } from "./detailHeader.ts";

test("the header collapses only after the small offset", () => {
  assert.equal(isHeaderCompact(0), false);
  assert.equal(isHeaderCompact(HEADER_COLLAPSE_OFFSET), false);
  assert.equal(isHeaderCompact(HEADER_COLLAPSE_OFFSET + 1), true);
});

test("the tab list sticks when the header has scrolled under the compact bar", () => {
  assert.equal(tabsStickTop(240, 56), 184);
  assert.equal(tabsStickTop(40, 56), 0);
});

test("a tab change keeps a collapsed header and shows the new panel from its top", () => {
  assert.equal(scrollTopForTabChange(0, 240, 56), 0);
  assert.equal(scrollTopForTabChange(HEADER_COLLAPSE_OFFSET, 240, 56), 0);
  assert.equal(scrollTopForTabChange(900, 240, 56), 184);
  assert.equal(scrollTopForTabChange(100, 240, 56), 100);
  // A header shorter than the bar still leaves the header collapsed.
  assert.equal(scrollTopForTabChange(50, 40, 56), HEADER_COLLAPSE_OFFSET + 1);
});

test("a scroll that stops part way finishes the collapse in its direction", () => {
  // At the top or past the stick point: no move.
  assert.equal(headerSettleTop(0, 240, 56, 1), null);
  assert.equal(headerSettleTop(HEADER_COLLAPSE_OFFSET, 240, 56, 1), null);
  assert.equal(headerSettleTop(184, 240, 56, 1), null);
  assert.equal(headerSettleTop(183.5, 240, 56, -1), null);
  assert.equal(headerSettleTop(600, 240, 56, -1), null);
  // Part way: down collapses all the way, up shows the full header.
  assert.equal(headerSettleTop(100, 240, 56, 1), 184);
  assert.equal(headerSettleTop(100, 240, 56, -1), 0);
  // A header shorter than the bar never leaves a strip.
  assert.equal(headerSettleTop(20, 40, 56, 1), null);
});

test("a tab list that scrolls sideways shows the whole selected tab", () => {
  // Already in view: no move.
  assert.equal(tabRevealScrollLeft(0, 600, 100, 80), 0);
  // Past the right edge: the tab and a little room after it show.
  assert.equal(tabRevealScrollLeft(0, 600, 560, 80), 64);
  // Before the left edge: back to the tab, never below 0.
  assert.equal(tabRevealScrollLeft(300, 600, 200, 80), 176);
  assert.equal(tabRevealScrollLeft(300, 600, 10, 80), 0);
});

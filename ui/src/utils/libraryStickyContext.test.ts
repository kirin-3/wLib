// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import {
  FOCUS_HALO_CLEARANCE_PX,
  STICKY_HIDE_HYSTERESIS_PX,
  formatStickyContextSummary,
  shouldShowStickyContext,
  stickyScrollPaddingTop,
} from "./libraryStickyContext.ts";

test("shouldShowStickyContext stays hidden at top or without games", () => {
  assert.equal(
    shouldShowStickyContext({
      headerBottomCssPx: 120,
      scrollerTopCssPx: 0,
      scrollTopCssPx: 0,
      hasGames: true,
      currentlyVisible: false,
    }),
    false,
  );
  assert.equal(
    shouldShowStickyContext({
      headerBottomCssPx: -20,
      scrollerTopCssPx: 0,
      scrollTopCssPx: 200,
      hasGames: false,
      currentlyVisible: true,
    }),
    false,
  );
  assert.equal(
    shouldShowStickyContext({
      headerBottomCssPx: -5,
      scrollerTopCssPx: 0,
      scrollTopCssPx: 0,
      hasGames: true,
      currentlyVisible: true,
    }),
    false,
  );
});

test("shouldShowStickyContext toggles cleanly with hysteresis", () => {
  // Header still visible above threshold -> hidden
  assert.equal(
    shouldShowStickyContext({
      headerBottomCssPx: 12,
      scrollerTopCssPx: 0,
      scrollTopCssPx: 160,
      hasGames: true,
      currentlyVisible: false,
    }),
    false,
  );
  // Header bottom reaches scroller top -> show
  assert.equal(
    shouldShowStickyContext({
      headerBottomCssPx: 1,
      scrollerTopCssPx: 0,
      scrollTopCssPx: 180,
      hasGames: true,
      currentlyVisible: false,
    }),
    true,
  );
  // Scrolling slightly up within hysteresis keeps bar visible
  assert.equal(
    shouldShowStickyContext({
      headerBottomCssPx: STICKY_HIDE_HYSTERESIS_PX,
      scrollerTopCssPx: 0,
      scrollTopCssPx: 172,
      hasGames: true,
      currentlyVisible: true,
    }),
    true,
  );
  // Scrolling past hysteresis hides bar again
  assert.equal(
    shouldShowStickyContext({
      headerBottomCssPx: STICKY_HIDE_HYSTERESIS_PX + 1,
      scrollerTopCssPx: 0,
      scrollTopCssPx: 171,
      hasGames: true,
      currentlyVisible: true,
    }),
    false,
  );
});

test("stickyScrollPaddingTop returns bar height plus focus halo clearance when visible", () => {
  assert.equal(stickyScrollPaddingTop(38, false), 0);
  assert.equal(stickyScrollPaddingTop(0, true), 0);
  assert.equal(stickyScrollPaddingTop(Number.NaN, true), 0);
  assert.equal(stickyScrollPaddingTop(38.2, true), Math.ceil(38.2 + FOCUS_HALO_CLEARANCE_PX));
  assert.equal(stickyScrollPaddingTop(40, true, 16), 56);
});

test("formatStickyContextSummary formats tab name, result count and filter badge", () => {
  assert.deepEqual(
    formatStickyContextSummary({
      activeCollection: "",
      activeCollectionKind: "manual",
      filteredCount: 25,
      totalCount: 25,
      activeFilterCount: 0,
    }),
    { tabLabel: "All", isSmart: false, countText: "25 games", filterBadgeText: null },
  );

  assert.deepEqual(
    formatStickyContextSummary({
      activeCollection: "",
      activeCollectionKind: "manual",
      filteredCount: 1,
      totalCount: 1,
      activeFilterCount: 0,
    }),
    { tabLabel: "All", isSmart: false, countText: "1 game", filterBadgeText: null },
  );

  assert.deepEqual(
    formatStickyContextSummary({
      activeCollection: "RPG Maker",
      activeCollectionKind: "manual",
      filteredCount: 12,
      totalCount: 25,
      activeFilterCount: 1,
    }),
    { tabLabel: "RPG Maker", isSmart: false, countText: "12 of 25", filterBadgeText: "1 filter" },
  );

  assert.deepEqual(
    formatStickyContextSummary({
      activeCollection: "Top Playing",
      activeCollectionKind: "smart",
      filteredCount: 4,
      totalCount: 25,
      activeFilterCount: 2,
    }),
    { tabLabel: "Top Playing", isSmart: true, countText: "4 of 25", filterBadgeText: "2 filters" },
  );
});

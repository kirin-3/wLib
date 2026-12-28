// SPDX-License-Identifier: GPL-3.0-or-later
// Pure geometry and presentation helpers for the Library sticky context bar.
import { formatFixed, t, tCountPlain } from "../i18n/index.ts";

export interface StickyContextVisibilityInput {
  /** Bottom edge of the scrolling header/tabs/toolbar block in CSS pixels. */
  headerBottomCssPx: number;
  /** Top edge of the scroll container in CSS pixels. */
  scrollerTopCssPx: number;
  /** Scroll container's current scrollTop in CSS pixels. */
  scrollTopCssPx: number;
  /** True only while games are rendered (hidden on empty, loading, error or no-results views). */
  hasGames: boolean;
  /** Previous visibility state, used for hysteresis to avoid flicker near the threshold. */
  currentlyVisible: boolean;
}

/** Hysteresis margin (CSS px) before hiding the bar again while scrolling up. */
export const STICKY_HIDE_HYSTERESIS_PX = 8;

/** Extra clearance (CSS px) below the sticky bar so focus rings and the TV halo stay unclipped. */
export const FOCUS_HALO_CLEARANCE_PX = 12;

/**
 * Decides whether the compact sticky context bar should appear.
 * Shows once the full header/tabs/toolbar block scrolls past the top of the
 * Library scroll area, and hides again once it scrolls back into view.
 */
export function shouldShowStickyContext(input: StickyContextVisibilityInput): boolean {
  if (!input.hasGames || input.scrollTopCssPx <= 0) return false;
  const clearance = input.headerBottomCssPx - input.scrollerTopCssPx;
  return input.currentlyVisible
    ? clearance <= STICKY_HIDE_HYSTERESIS_PX
    : clearance <= 1;
}

/**
 * Computes `scroll-padding-top` (CSS px) for the Library scroll container so
 * focus scrolling never tucks a focused card or its focus halo behind the bar.
 */
export function stickyScrollPaddingTop(
  barHeightCssPx: number,
  visible: boolean,
  haloClearancePx = FOCUS_HALO_CLEARANCE_PX,
): number {
  if (!visible || !Number.isFinite(barHeightCssPx) || barHeightCssPx <= 0) return 0;
  return Math.ceil(barHeightCssPx + Math.max(0, haloClearancePx));
}

export interface StickyContextSummaryInput {
  activeCollection: string;
  activeCollectionKind: "manual" | "smart";
  filteredCount: number;
  totalCount: number;
  activeFilterCount: number;
}

export interface StickyContextSummary {
  tabLabel: string;
  isSmart: boolean;
  countText: string;
  filterBadgeText: string | null;
}

export function formatStickyContextSummary(input: StickyContextSummaryInput): StickyContextSummary {
  const trimmed = input.activeCollection.trim();
  const tabLabel = trimmed || t("library.sticky.all");
  const isSmart = input.activeCollectionKind === "smart" && trimmed !== "";
  const countText =
    input.filteredCount !== input.totalCount
      ? t("library.sticky.of", { filtered_count: formatFixed(input.filteredCount), total_count: formatFixed(input.totalCount) })
      : tCountPlain("common.count.games", input.totalCount);
  const filterBadgeText =
    input.activeFilterCount > 0
      ? tCountPlain("common.count.filters", input.activeFilterCount)
      : null;
  return { tabLabel, isSmart, countText, filterBadgeText };
}

// SPDX-License-Identifier: GPL-3.0-or-later
// Game detail header: the full header scrolls with the tab content. Past a small
// offset a compact bar (cover thumbnail, title, play status) shows at the top and
// the tab list sticks under it. All values are CSS pixels of the scroll box
// (scrollTop and offsetHeight), so the interface scale does not change them.

/** Scroll distance after which the compact bar shows. */
export const HEADER_COLLAPSE_OFFSET = 8;

export const isHeaderCompact = (scrollTop: number): boolean => scrollTop > HEADER_COLLAPSE_OFFSET;

/** Scroll position at which the tab list sticks under the compact bar. */
export const tabsStickTop = (headerHeight: number, barHeight: number): number =>
  Math.max(0, Math.round(headerHeight - barHeight));

/** Scroll position after a tab change: a collapsed header stays collapsed and the new panel shows from its top. */
export const scrollTopForTabChange = (scrollTop: number, headerHeight: number, barHeight: number): number =>
  isHeaderCompact(scrollTop) ? Math.min(scrollTop, Math.max(tabsStickTop(headerHeight, barHeight), HEADER_COLLAPSE_OFFSET + 1)) : 0;

/**
 * Where the scroll box moves when the scroll stops part way through the collapse.
 * Between the collapse offset and the stick point, a strip of the full header shows
 * under the compact bar: finish the move in the scroll direction (down collapses all
 * the way, up shows the full header). Returns null when no move is needed.
 */
export const headerSettleTop = (scrollTop: number, headerHeight: number, barHeight: number, direction: 1 | -1): number | null => {
  const stick = tabsStickTop(headerHeight, barHeight);
  if (!isHeaderCompact(scrollTop) || scrollTop >= stick - 1) return null;
  return direction > 0 ? stick : 0;
};

/**
 * scrollLeft that shows a whole tab in a tab list that scrolls sideways (narrow
 * windows, TV mode). Offsets are layout pixels of the list (offsetLeft, offsetWidth,
 * clientWidth), so the interface scale does not change them. `edge` keeps a little
 * of the next tab in view, so the list reads as one that scrolls.
 */
export const tabRevealScrollLeft = (scrollLeft: number, viewWidth: number, tabLeft: number, tabWidth: number, edge = 24): number => {
  if (tabLeft - edge < scrollLeft) return Math.max(0, tabLeft - edge);
  if (tabLeft + tabWidth + edge > scrollLeft + viewWidth) return Math.max(0, tabLeft + tabWidth + edge - viewWidth);
  return scrollLeft;
};

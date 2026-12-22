// SPDX-License-Identifier: GPL-3.0-or-later
// Where a menu or popover opens next to its button: below it, or above when
// there is more room, and moved sideways so no edge is cut off. The room is
// what the user can see of the scroll area or dialog around the button, not
// only the window. Boxes are viewport pixels; the returned styles are scaled
// CSS pixels (the interface scale is a zoom).
import { toCssPx } from "./interfaceScalePreference.ts";

export interface PlacementBox {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

export interface PopoverPlacement {
  /** Open above the button. */
  up: boolean;
  /** Room for the panel in that direction. */
  maxHeight: number;
  /** Move to the right (negative: to the left). */
  shift: number;
}

/** Distance to the edge of the room, and to the button. */
const EDGE = 8;
const GAP = 6;
const MIN_HEIGHT = 120;

export function popoverPlacement(
  trigger: PlacementBox,
  panel: { left: number; right: number; height: number },
  bounds: PlacementBox,
): PopoverPlacement {
  const below = bounds.bottom - trigger.bottom - EDGE;
  const above = trigger.top - bounds.top - EDGE;
  const up = panel.height + GAP > below && above > below;
  let shift = Math.min(0, bounds.right - EDGE - panel.right);
  // A panel wider than the room keeps its start in view.
  if (panel.left + shift < bounds.left + EDGE) shift = bounds.left + EDGE - panel.left;
  return { up, maxHeight: Math.max(MIN_HEIGHT, (up ? above : below) - GAP), shift };
}

const intersect = (a: PlacementBox, b: PlacementBox): PlacementBox => ({
  left: Math.max(a.left, b.left),
  right: Math.min(a.right, b.right),
  top: Math.max(a.top, b.top),
  bottom: Math.min(a.bottom, b.bottom),
});

/** The visible room around an element: the window without the controller hints bar, cut by each box that clips or scrolls. */
export function visibleBounds(element: HTMLElement): PlacementBox {
  const hints = document.querySelector<HTMLElement>(".controller-hints")?.getBoundingClientRect();
  let bounds: PlacementBox = {
    left: 0,
    right: window.innerWidth,
    top: 0,
    bottom: hints?.height ? hints.top : window.innerHeight,
  };
  for (let node = element.parentElement; node && node !== document.body; node = node.parentElement) {
    const style = getComputedStyle(node);
    if (style.overflowX !== "visible" || style.overflowY !== "visible") bounds = intersect(bounds, node.getBoundingClientRect());
  }
  return bounds;
}

/** Measures an open panel at the place and size its class gives, and returns the styles that keep it in view. */
export function placePopover(trigger: HTMLElement, panel: HTMLElement): { up: boolean; maxHeight: string; transform: string } {
  const { transform, maxHeight: height } = panel.style;
  panel.style.transform = "none";
  panel.style.maxHeight = "";
  const own = panel.getBoundingClientRect();
  panel.style.transform = transform;
  panel.style.maxHeight = height;
  const { up, maxHeight, shift } = popoverPlacement(trigger.getBoundingClientRect(), own, visibleBounds(trigger));
  return { up, maxHeight: `${toCssPx(maxHeight)}px`, transform: shift ? `translateX(${toCssPx(shift)}px)` : "none" };
}

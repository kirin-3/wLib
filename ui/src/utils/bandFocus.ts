// SPDX-License-Identifier: GPL-3.0-or-later
// Up and down with a controller on a page of cards. The nearest control can be
// in the sidebar or two cards further on, so the page names its parts in reading
// order ([data-focus-band]) and a move goes through them one by one. A card
// without controls can be a stop of its own ([data-focus-stop], tabindex -1), so
// it comes into view. Left and right stay with utils/spatialFocus.ts.
import type { Direction } from "./controllerInput.ts";
import { focusCandidates, focusInView, pickNext, scopeRoot, type Rect } from "./spatialFocus.ts";

/**
 * The next target: within the band the next row of the same column, or by position; then the nearest one
 * in the first row (going up: the last row) of the next band that has any.
 */
export function bandTarget<T extends Rect>(current: T, bands: readonly (readonly T[])[], direction: "up" | "down"): T | null {
  const index = bands.findIndex((band) => band.includes(current));
  if (index < 0) return null;
  const others = bands[index]!.filter((item) => item !== current);
  // In a list of names, a short name under a long one is still the next row.
  const column = others.filter((item) => item.left < current.right && item.right > current.left);
  const below = column.filter((item) => (direction === "down" ? item.top >= current.bottom - 1 : item.bottom <= current.top + 1));
  const inside = below.length
    ? below.reduce((best, item) => ((direction === "down" ? item.top < best.top : item.bottom > best.bottom) ? item : best))
    : pickNext(current, others, direction);
  if (inside) return inside;
  const rest = direction === "down" ? bands.slice(index + 1) : bands.slice(0, index).reverse();
  const band = rest.find((items) => items.length);
  if (!band) return null;
  const middle = (rect: Rect) => (rect.left + rect.right) / 2;
  const edge = direction === "down"
    ? band.reduce((first, item) => (item.top < first.top ? item : first))
    : band.reduce((last, item) => (item.bottom > last.bottom ? item : last));
  return band.filter((item) => item.top < edge.bottom && item.bottom > edge.top)
    .reduce((best, item) => (Math.abs(middle(item) - middle(current)) < Math.abs(middle(best) - middle(current)) ? item : best));
}

/** Moves the focus in `page`. False: the ordinary move decides. */
export function moveInBands(page: HTMLElement | null, direction: Direction): boolean {
  const active = document.activeElement;
  if (!page || !(active instanceof HTMLElement) || !page.contains(active)) return false;
  const box = (element: HTMLElement) => {
    const { left, right, top, bottom } = element.getBoundingClientRect();
    return { element, left, right, top, bottom };
  };
  if (direction === "left" || direction === "right") {
    // A stop is no candidate of the ordinary move, which would start anew.
    if (!active.matches("[data-focus-stop]")) return false;
    const next = pickNext(box(active), focusCandidates(scopeRoot()).map(box), direction);
    if (next) focusInView(next.element);
    return true;
  }
  const controls = focusCandidates(page);
  const bands = [...page.querySelectorAll<HTMLElement>("[data-focus-band]")].map((band) => {
    const stops = [band, ...band.querySelectorAll<HTMLElement>("[data-focus-stop]")].filter((element) => element.matches("[data-focus-stop]"));
    return [...controls.filter((element) => band.contains(element)), ...stops].map(box);
  });
  const current = bands.flat().find((item) => item.element === active);
  if (!current) return false;
  const next = bandTarget(current, bands, direction);
  if (next) focusInView(next.element);
  return true;
}

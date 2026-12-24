// SPDX-License-Identifier: GPL-3.0-or-later
import { FOCUSABLE, modalStack } from "./modalKeyboard.ts";
import type { Direction } from "./controllerInput.ts";

export interface Rect { left: number; right: number; top: number; bottom: number }
export function pickNext<T extends Rect>(current: Rect, candidates: readonly T[], direction: Direction): T | null {
  const horizontal = direction === "left" || direction === "right";
  const positive = direction === "right" || direction === "down";
  const center = (start: number, end: number) => (start + end) / 2;
  const cross = horizontal ? center(current.top, current.bottom) : center(current.left, current.right);
  let best: T | null = null, bestScore = Infinity;
  for (const candidate of candidates) {
    const along = horizontal ? center(candidate.left, candidate.right) : center(candidate.top, candidate.bottom);
    const edge = horizontal ? (positive ? current.right : current.left) : (positive ? current.bottom : current.top);
    if (positive ? along <= edge : along >= edge) continue;
    const other = horizontal ? center(candidate.top, candidate.bottom) : center(candidate.left, candidate.right);
    const overlap = horizontal ? candidate.bottom > current.top && candidate.top < current.bottom : candidate.right > current.left && candidate.left < current.right;
    const nearEdge = horizontal ? (positive ? candidate.left : candidate.right) : (positive ? candidate.top : candidate.bottom);
    // Moving up or down, a row that spans the whole current control (a wide
    // row of options below a narrow section toggle) is straight ahead and pays
    // nothing for its offset center; otherwise it would lose to the next
    // toggle further down.
    const spans = !horizontal && candidate.left <= current.left && current.right <= candidate.right;
    const score = Math.max(0, positive ? nearEdge - edge : edge - nearEdge) + (spans ? 0 : 2 * Math.abs(other - cross)) - (overlap ? 1 : 0);
    if (score < bestScore) { best = candidate; bestScore = score; }
  }
  return best;
}
export function scopeRoot(): HTMLElement {
  const modal = modalStack[modalStack.length - 1]?.container.value;
  const overlays = [...document.querySelectorAll<HTMLElement>('[role="menu"], [data-controller-select]')].filter(el => el.getClientRects().length && getComputedStyle(el).visibility !== "hidden" && !el.closest('[inert], [aria-hidden="true"]') && (!modal || modal.contains(el) || el.hasAttribute("data-controller-select")));
  return overlays[overlays.length - 1] ?? modal ?? document.querySelector<HTMLElement>("#app") ?? document.body;
}
// data-controller-skip marks keyboard-only controls (skip buttons that show on
// Tab focus): a controller moves by position and never lands on them.
// The content of a closed <details> has a box but cannot take focus: a move to
// it would stop there. checkVisibility() knows it.
export function focusCandidates(root: HTMLElement): HTMLElement[] {
  return [...root.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(el => el.getClientRects().length > 0 && (typeof el.checkVisibility !== "function" || el.checkVisibility()) && getComputedStyle(el).visibility !== "hidden" && !el.matches(':disabled, [aria-disabled="true"], [data-controller-skip]') && !el.closest('[inert], [aria-hidden="true"]'));
}
export function primaryCandidate<T extends { primary: boolean }>(candidates: readonly T[]): T | null {
  return candidates.find(candidate => candidate.primary) ?? candidates[0] ?? null;
}
// A focusable wrapper that holds the focused control (a scroll region with
// tabindex) is never a target in a direction: its box surrounds the control, so
// it would score as the nearest one and swallow moves to the side.
export function directionalCandidates<T extends { contains(other: T): boolean }>(active: T, candidates: readonly T[]): T[] {
  return candidates.filter(candidate => candidate !== active && !candidate.contains(active));
}
/** What moveFocus() would focus. */
export function nextFocus(direction: Direction): HTMLElement | null {
  const root = scopeRoot();
  const panels = root.hasAttribute("data-controller-panels");
  // A tab panel is a keyboard stop. Its bounding box spans the entire
  // scrollable page and would swallow directional moves into its controls.
  const candidates = focusCandidates(root).filter(el => !panels || !el.matches('[role="tabpanel"]'));
  const active = document.activeElement;
  let target: HTMLElement | null;
  if (!(active instanceof HTMLElement) || !candidates.includes(active)) {
    target = primaryCandidate(candidates.map(element => ({ element, primary: element.hasAttribute("data-controller-primary") })))?.element ?? null;
  } else {
    const boxes = directionalCandidates(active, candidates).map(element => ({ element, ...focusRect(element) }));
    const current = focusRect(active);
    const vertical = direction === "down" || direction === "up";
    if (panels && vertical && (active.closest('[role="tabpanel"]') ||
        (direction === "down" && active.matches('[role="tab"]')) ||
        (direction === "up" && active.closest("[data-controller-footer]")))) {
      // Sticky tabs and footer overlap offscreen rows. Search in the
      // scrolling panel first, crossing its boundary only at the ends.
      const content = boxes.filter(box => box.element.closest('[role="tabpanel"]'));
      const fromPanel = !!active.closest('[role="tabpanel"]');
      const next = fromPanel ? pickNext(current, content, direction)
        : direction === "down" ? content[0] : content.at(-1);
      const boundary = direction === "down" ? "[data-controller-footer]" : '[role="tab"][aria-selected="true"]';
      target = next?.element ?? boxes.find(box => box.element.closest(boundary))?.element ?? null;
    } else {
      target = pickNext(current, boxes, direction)?.element ?? null;
    }
  }
  return target;
}
/** Focus an element and bring it into view, as a controller move does. */
export function focusInView(target: HTMLElement): void {
  target.focus({ preventScroll: true });
  const instant = document.documentElement.classList.contains("tv-mode") || document.documentElement.dataset.motion === "off" || window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  focusVisual(target).scrollIntoView({ block: "nearest", inline: "nearest", behavior: instant ? "instant" : "smooth" });
}
export function moveFocus(direction: Direction): HTMLElement | null {
  const target = nextFocus(direction);
  if (target) focusInView(target);
  return target;
}
/**
 * Whether a move up or down from `from` to `to` passes over `row`. A row of a
 * few short pills loses to a wider control behind it, so a page that wants to
 * stop there asks this first.
 */
export function crossesRow(from: Rect, to: Rect, row: Rect): boolean {
  const middle = (rect: Rect) => (rect.top + rect.bottom) / 2;
  return (middle(from) - middle(row)) * (middle(to) - middle(row)) < 0;
}
function rectObject(rect: DOMRect): Rect { return { left: rect.left, right: rect.right, top: rect.top, bottom: rect.bottom }; }
function focusVisual(element: HTMLElement): HTMLElement {
  return element.matches('input[type="checkbox"], input[type="radio"], input.sr-only') ? element.closest("label") ?? element : element;
}
function focusRect(element: HTMLElement): Rect {
  return rectObject(focusVisual(element).getBoundingClientRect());
}

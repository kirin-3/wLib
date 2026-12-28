// SPDX-License-Identifier: GPL-3.0-or-later
import { onBeforeUnmount, type Ref } from "vue";
import { t } from "../i18n/index.ts";
import type { ControllerAction, Direction } from "./controllerInput.ts";
import { excludeFocusedPill, pillExcludeLabel } from "./filterPillController.ts";
import { modalStack } from "./modalKeyboard.ts";
import { moveFocus, scopeRoot } from "./spatialFocus.ts";

type NamedAction = "play" | "search" | "menu" | "prevTab" | "nextTab" | "pageUp" | "pageDown";
export interface ControllerHint { button: string; label: string }
export type ControllerHandlers = Partial<Record<NamedAction, () => void>> & { hints?: ControllerHint[] | (() => ControllerHint[]); back?: () => boolean; move?: (direction: Direction) => boolean };
export interface ControllerScope { scope: Readonly<Ref<HTMLElement | null>>; handlers: ControllerHandlers }
const scopes: ControllerScope[] = [];
export function chooseScope(entries: readonly ControllerScope[], active: Element | null, fallback: Element | null): ControllerScope | undefined {
  const target = active && active !== document.body ? active : fallback;
  return entries.filter(entry => entry.scope.value && target && (!fallback || fallback === entry.scope.value || fallback.contains(entry.scope.value)) && (entry.scope.value === target || entry.scope.value.contains(target) || ((!active || active === document.body) && target.contains(entry.scope.value))))
    .sort((a, b) => a.scope.value?.contains(b.scope.value ?? null) ? 1 : -1)[0];
}
export function useControllerActions(scope: Readonly<Ref<HTMLElement | null>>, handlers: ControllerHandlers): void {
  const entry = { scope, handlers };
  scopes.push(entry);
  onBeforeUnmount(() => { const i = scopes.indexOf(entry); if (i >= 0) scopes.splice(i, 1); });
}
export const handleScopedBack = (entry: ControllerScope | undefined): boolean => entry?.handlers.back?.() === true;
export const defaultHints: ControllerHint[] = [{ button: "A", label: t("frame.controller.select") }, { button: "B", label: t("frame.controller.back") }];
export function resolveHints(entry: ControllerScope | undefined): ControllerHint[] { const hints = entry?.handlers.hints; return typeof hints === "function" ? hints() : hints ?? defaultHints; }
// X on a focused excludable filter pill excludes it on every page, so its hint
// takes the X place of the page's own hints, or comes after them.
export function withPillHint(hints: readonly ControllerHint[], label: string | null): ControllerHint[] {
  if (!label) return [...hints];
  const hint = { button: "X", label };
  return hints.some(item => item.button === "X") ? hints.map(item => (item.button === "X" ? hint : item)) : [...hints, hint];
}
export function currentHints(): ControllerHint[] {
  const active = document.activeElement;
  return withPillHint(resolveHints(chooseScope(scopes, active, scopeRoot())), pillExcludeLabel(active));
}
// Hint lists that depend on layout (for example "RS Scroll" only while a body
// can scroll) dispatch this so the hints bar reads them again.
export const CONTROLLER_HINTS_EVENT = "wlib-controller-hints";
export function refreshControllerHints(): void {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(CONTROLLER_HINTS_EVENT));
}
export function scrollContainer(element: HTMLElement | null, root: HTMLElement | null = null): HTMLElement {
  for (let node = element; node; node = node.parentElement) {
    const style = getComputedStyle(node);
    if (/(auto|scroll)/.test(style.overflowY) && node.scrollHeight > node.clientHeight) return node;
  }
  // Focus outside any scroll area (a dialog footer button): scroll the area the
  // focus scope marks with data-controller-scroll, not the page behind it.
  const marked = root?.querySelector<HTMLElement>("[data-controller-scroll]");
  if (marked && marked.scrollHeight > marked.clientHeight) return marked;
  return document.querySelector<HTMLElement>("main") ?? document.documentElement;
}
export function controllerFocusText(element: HTMLInputElement | HTMLTextAreaElement): void {
  element.focus();
  window.dispatchEvent(new Event("wlib-controller-text"));
}
export function dispatchController(action: ControllerAction, back: () => void): void {
  const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const root = scopeRoot();
  if (action.type === "play" && excludeFocusedPill(active)) return;
  const handler = action.type !== "move" && action.type !== "scroll" && action.type !== "activate" && action.type !== "back" ? chooseScope(scopes, active, root)?.handlers[action.type] : undefined;
  if (handler) { handler(); return; }
  if (action.type === "move") {
    if (!chooseScope(scopes, active, root)?.handlers.move?.(action.direction)) moveFocus(action.direction);
    return;
  }
  if (action.type === "scroll") { scrollContainer(active, root).scrollBy({ left: action.x * 20, top: action.y * 20 }); return; }
  if (action.type === "activate") {
    if (active instanceof HTMLSelectElement) window.dispatchEvent(new CustomEvent("wlib-controller-select", { detail: active }));
    else if (active instanceof HTMLTextAreaElement || (active instanceof HTMLInputElement && ["text", "search", "email", "url", "tel", "password", "number"].includes(active.type))) controllerFocusText(active);
    else active?.click();
    return;
  }
  if (action.type === "back") {
    if (root.matches('[role="menu"], [data-controller-select]') || modalStack.length) (active ?? root).dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    else if (handleScopedBack(chooseScope(scopes, active, root))) return;
    else if (history.state?.back) back();
    return;
  }
  if (action.type === "menu") active?.dispatchEvent(new KeyboardEvent("keydown", { key: "ContextMenu", bubbles: true, cancelable: true }));
  if (action.type === "pageUp" || action.type === "pageDown") {
    // Measure in content coordinates: instant scrolling moves elements under the viewport while paging.
    const container = scrollContainer(active, root), offset = (element: HTMLElement) => element.getBoundingClientRect().top + container.scrollTop;
    const start = active ? offset(active) : 0;
    for (let i = 0; i < 100; i++) { const next = moveFocus(action.type === "pageUp" ? "up" : "down"); if (!next || Math.abs(offset(next) - start) >= container.clientHeight) break; }
  }
}

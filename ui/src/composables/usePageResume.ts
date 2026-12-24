// SPDX-License-Identifier: GPL-3.0-or-later
// For a view that may be unloaded in the tray and comes back as it was
// (utils/pageResume.ts).
import { onScopeDispose, type Ref } from "vue";
import { holdPage, keepScroll, keepValue, registerView, type KeptScroll } from "../utils/pageResume";

const sameKind = (left: unknown, right: unknown): boolean =>
  typeof left === typeof right && Array.isArray(left) === Array.isArray(right) && (left === null) === (right === null);

/** The view is `name`; `hold` gives the reason why it must stay loaded, or "". */
export function usePageResume(name: string, hold: () => string = () => ""): void {
  onScopeDispose(registerView(name));
  onScopeDispose(holdPage(hold));
}

/** A part of a view that can hold unsaved input or a running action. */
export function usePageHold(hold: () => string): void {
  onScopeDispose(holdPage(hold));
}

/** Keeps a simple value (text, number, switch or list) of a view. */
export function useKeptValue<T extends string | number | boolean | readonly unknown[]>(key: string, value: Ref<T>): void {
  onScopeDispose(keepValue({
    key,
    read: () => value.value,
    write: (kept) => { if (sameKind(kept, value.value)) value.value = kept as T; },
  }));
}

export function useKeptScroll(key: string, element: KeptScroll["element"]): void {
  onScopeDispose(keepScroll({ key, element }));
}

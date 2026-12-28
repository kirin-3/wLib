// SPDX-License-Identifier: GPL-3.0-or-later
// Controller X on a focused filter pill excludes its value, or stops
// excluding it. The exclude "−" button on the pill shows only on hover and
// focus, and arrow moves never land on it, so a controller needs this button.
// FilterPill.vue marks the wrapper of an excludable pill with
// data-filter-excludable and its "−" button with data-filter-exclude.
import { t } from "../i18n/index.ts";

export const EXCLUDABLE_PILL_SELECTOR = "[data-filter-excludable]";
export const PILL_EXCLUDE_BUTTON_SELECTOR = "[data-filter-exclude]";

/** The excludable filter pill that holds `active`, or null. */
export function focusedExcludablePill(active: Element | null | undefined): Element | null {
  return active?.closest?.(EXCLUDABLE_PILL_SELECTOR) ?? null;
}

/** The X hint for the focused pill, or null when no excludable pill has focus. */
export function pillExcludeLabel(active: Element | null | undefined): string | null {
  const pill = focusedExcludablePill(active);
  if (!pill) return null;
  return pill.getAttribute("data-filter-state") === "exclude" ? t("library.filter_pill.action_stop_excluding") : t("library.filter_pill.action_exclude");
}

/** Press the "−" button of the focused pill. False when no excludable pill has focus. */
export function excludeFocusedPill(active: Element | null | undefined): boolean {
  const button = focusedExcludablePill(active)?.querySelector<HTMLElement>(PILL_EXCLUDE_BUTTON_SELECTOR);
  if (!button) return false;
  // The button keeps working while hidden; focus stays on the pill.
  button.click();
  return true;
}

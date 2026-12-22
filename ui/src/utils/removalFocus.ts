// SPDX-License-Identifier: GPL-3.0-or-later
// Where keyboard and controller focus goes when the control that had it goes away.
import { nextTick } from "vue";

/**
 * Moves focus to the same button of the row that took the place of the removed one,
 * else of the row before it, else to `fallback`. `buttons` selects that button in
 * every row, `index` is the place of the removed row. Focus that the user moved to a
 * live control in the meantime stays there.
 */
export async function focusAfterRemoval(
  root: () => HTMLElement | null | undefined,
  buttons: string,
  index: number,
  fallback: string,
): Promise<void> {
  await nextTick();
  const container = root();
  if (!container) return;
  const active = document.activeElement;
  if (active && active !== document.body && !active.matches(":disabled, [role='dialog']")) return;
  const rows = [...container.querySelectorAll<HTMLElement>(buttons)];
  (rows[Math.min(index, rows.length - 1)] ?? container.querySelector<HTMLElement>(fallback))?.focus();
}

/**
 * Focuses `target` when the control that had the focus is gone, for example a button that its own
 * action removed. Focus that the user moved to another control stays there.
 */
export async function focusIfLost(target: () => HTMLElement | null | undefined): Promise<void> {
  await nextTick();
  if (!document.activeElement || document.activeElement === document.body) target()?.focus({ preventScroll: true });
}

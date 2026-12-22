// SPDX-License-Identifier: GPL-3.0-or-later
/** The list with `item` moved to `index`; an unchanged copy when that place does not exist. */
export const moveTo = <T,>(list: readonly T[], item: T, index: number): T[] => {
  const next = [...list];
  const from = next.indexOf(item);
  if (from < 0 || index < 0 || index >= next.length) return next;
  next.splice(from, 1);
  next.splice(index, 0, item);
  return next;
};

// SPDX-License-Identifier: GPL-3.0-or-later

export interface ViewMenuRow {
  /** Flat item indices in this visual row (length > 1 for a horizontal segmented group). */
  indices: readonly number[];
  /** Preferred index to focus when entering this row vertically (e.g. its checked option). */
  preferredIndex?: number | undefined;
}

export type ViewMenuKeyAction =
  | { type: "focus"; index: number }
  | { type: "close"; returnFocus: boolean }
  | null;

function rowEntryIndex(row: ViewMenuRow): number {
  if (row.preferredIndex !== undefined && row.indices.includes(row.preferredIndex)) {
    return row.preferredIndex;
  }
  return row.indices[0] ?? -1;
}

/**
 * Keyboard navigation for the Library View menu.
 * Horizontal segmented rows (layout, card size, sort order) use Left/Right within the row;
 * Up/Down step between rows (landing on a row's checked option when available);
 * Home/End jump to the first and last item; Escape closes and returns focus; Tab closes.
 */
export function viewMenuKeyAction(
  key: string,
  currentIndex: number,
  rows: readonly ViewMenuRow[],
): ViewMenuKeyAction {
  if (key === "Escape") return { type: "close", returnFocus: true };
  if (key === "Tab") return { type: "close", returnFocus: false };
  const nonEmpty = rows.filter((row) => row.indices.length > 0);
  if (!nonEmpty.length) return null;

  const firstRow = nonEmpty[0]!;
  const lastRow = nonEmpty[nonEmpty.length - 1]!;

  if (key === "Home") {
    const index = firstRow.indices[0];
    return index === undefined ? null : { type: "focus", index };
  }
  if (key === "End") {
    const index = lastRow.indices[lastRow.indices.length - 1];
    return index === undefined ? null : { type: "focus", index };
  }

  const rowIdx = nonEmpty.findIndex((row) => row.indices.includes(currentIndex));

  if (key === "ArrowLeft" || key === "ArrowRight") {
    if (rowIdx < 0) return null;
    const row = nonEmpty[rowIdx]!;
    if (row.indices.length <= 1) return null;
    const colIdx = row.indices.indexOf(currentIndex);
    const step = key === "ArrowRight" ? 1 : -1;
    const nextCol = (colIdx + step + row.indices.length) % row.indices.length;
    const index = row.indices[nextCol];
    return index === undefined ? null : { type: "focus", index };
  }

  if (key === "ArrowDown" || key === "ArrowUp") {
    let targetRow: ViewMenuRow;
    if (rowIdx < 0) {
      targetRow = key === "ArrowDown" ? firstRow : lastRow;
    } else {
      const step = key === "ArrowDown" ? 1 : -1;
      targetRow = nonEmpty[(rowIdx + step + nonEmpty.length) % nonEmpty.length]!;
    }
    const index = rowEntryIndex(targetRow);
    return index < 0 ? null : { type: "focus", index };
  }

  return null;
}

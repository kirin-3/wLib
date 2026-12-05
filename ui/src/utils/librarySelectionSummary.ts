// SPDX-License-Identifier: GPL-3.0-or-later
// Pure helpers for keeping library selections intact across search/filters,
// reporting hidden counts, and describing hidden games in destructive dialogs.
import type { GameRecord } from "../services/api.ts";

export interface LibrarySelectionSummary {
  /** All selected games that still exist in the library, in library order. */
  selected: GameRecord[];
  /** Selected games visible in the active search, filters and tab. */
  visible: GameRecord[];
  /** Selected games currently hidden by the active search, filters or tab. */
  hidden: GameRecord[];
  totalCount: number;
  visibleCount: number;
  hiddenCount: number;
}

export function summarizeLibrarySelection(
  allGames: readonly GameRecord[],
  visibleIds: ReadonlySet<number> | readonly number[],
  selectedIds: ReadonlySet<number>,
): LibrarySelectionSummary {
  const visibleSet = visibleIds instanceof Set ? visibleIds : new Set(visibleIds);
  const selected: GameRecord[] = [];
  const visible: GameRecord[] = [];
  const hidden: GameRecord[] = [];

  for (const game of allGames) {
    if (!selectedIds.has(game.id)) continue;
    selected.push(game);
    if (visibleSet.has(game.id)) visible.push(game);
    else hidden.push(game);
  }

  return {
    selected,
    visible,
    hidden,
    totalCount: selected.length,
    visibleCount: visible.length,
    hiddenCount: hidden.length,
  };
}

export function formatSelectionSummary(totalCount: number, hiddenCount: number): string {
  if (hiddenCount > 0) {
    return `${totalCount} selected (${hiddenCount} hidden by filters)`;
  }
  return `${totalCount} selected`;
}

export function hiddenSelectionNote(hiddenCount: number, totalCount: number): string {
  if (hiddenCount <= 0 || totalCount <= 0) return "";
  if (totalCount === 1) return "This game is currently hidden by your filters.";
  if (hiddenCount === totalCount) {
    return `All ${totalCount} games are currently hidden by your filters.`;
  }
  return `${hiddenCount} of these games ${hiddenCount === 1 ? "is" : "are"} currently hidden by your filters.`;
}

export interface BulkRemoveConfirmOptions {
  title: string;
  message: string;
  confirmLabel: string;
  cancelLabel: string;
  danger: true;
}

const MAX_LISTED_GAMES = 12;
const MAX_LISTED_HIDDEN = 10;

export function bulkRemoveWithHiddenConfirmOptions(
  summary: LibrarySelectionSummary,
): BulkRemoveConfirmOptions {
  const { selected, visible, hidden, totalCount, hiddenCount } = summary;
  const hiddenIds = new Set(hidden.map((game) => game.id));
  const title =
    totalCount === 1
      ? `Remove ${selected[0]?.title || "game"} from library?`
      : `Remove ${totalCount} games from library?`;

  const lead =
    totalCount === 1
      ? `${selected[0]?.title || "This game"} is currently hidden by your filters. Game files on disk stay.`
      : `${hiddenCount === totalCount ? `All ${totalCount} selected games` : `${hiddenCount} of the ${totalCount} selected games`} ${hiddenCount === 1 ? "is" : "are"} currently hidden by your filters. Game files on disk stay.`;

  if (totalCount === 1) {
    return {
      title,
      message: lead,
      confirmLabel: "Remove from library",
      cancelLabel: "Cancel",
      danger: true,
    };
  }

  const lines: string[] = [];
  if (totalCount <= MAX_LISTED_GAMES) {
    for (const game of selected) {
      lines.push(hiddenIds.has(game.id) ? `• ${game.title} (hidden by filters)` : `• ${game.title}`);
    }
  } else {
    for (const game of hidden.slice(0, MAX_LISTED_HIDDEN)) {
      lines.push(`• ${game.title} (hidden by filters)`);
    }
    const remainingHidden = hiddenCount - Math.min(hiddenCount, MAX_LISTED_HIDDEN);
    if (remainingHidden > 0) {
      lines.push(`… and ${remainingHidden} more hidden by filters`);
    }
    if (visible.length > 0) {
      lines.push(`Plus ${visible.length} visible ${visible.length === 1 ? "game" : "games"}.`);
    }
  }

  return {
    title,
    message: `${lead}\n\n${lines.join("\n")}`,
    confirmLabel: "Remove from library",
    cancelLabel: "Cancel",
    danger: true,
  };
}

// SPDX-License-Identifier: GPL-3.0-or-later
// Pure helpers for keeping library selections intact across search/filters,
// reporting hidden counts, and describing hidden games in destructive dialogs.
import { formatFixed, t, tCount, tCountPlain } from "../i18n/index.ts";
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
    return t("library.selection.selected_hidden_by_filters", { total_count: formatFixed(totalCount), hidden_count: formatFixed(hiddenCount) });
  }
  return t("library.selection.selected", { total_count: formatFixed(totalCount) });
}

export function hiddenSelectionNote(hiddenCount: number, totalCount: number): string {
  if (hiddenCount <= 0 || totalCount <= 0) return "";
  if (totalCount === 1) return t("library.selection.this_game_is_currently_hidden");
  if (hiddenCount === totalCount) {
    return t("library.selection.all_games_are_currently_hidden", { total_count: formatFixed(totalCount) });
  }
  return tCountPlain("library.selection.of_these_games_are_currently", hiddenCount);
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
      ? (selected[0]?.title ? t("library.selection.remove_title", { title: selected[0].title }) : t("library.selection.remove_unnamed"))
      : t("library.selection.remove_games_from_library", { total_count: formatFixed(totalCount) });

  const lead =
    totalCount === 1
      ? (selected[0]?.title ? t("library.selection.one_hidden", { title: selected[0].title }) : t("library.selection.one_hidden_unnamed"))
      : (hiddenCount === totalCount ? tCount("library.selection.all_selected_games_are_currently", hiddenCount, { total_count: formatFixed(totalCount) }) : tCountPlain("library.selection.of_the_selected_games", hiddenCount, { total_count: formatFixed(totalCount) }));

  if (totalCount === 1) {
    return {
      title,
      message: lead,
      confirmLabel: t("library.selection.bulk_remove_with_hidden.confirm_button"),
      cancelLabel: t("common.button.cancel"),
      danger: true,
    };
  }

  const lines: string[] = [];
  if (totalCount <= MAX_LISTED_GAMES) {
    for (const game of selected) {
      lines.push(hiddenIds.has(game.id) ? t("library.selection.hidden_by_filters", { title: game.title }) : `• ${game.title}`);
    }
  } else {
    for (const game of hidden.slice(0, MAX_LISTED_HIDDEN)) {
      lines.push(t("library.selection.hidden_by_filters", { title: game.title }));
    }
    const remainingHidden = hiddenCount - Math.min(hiddenCount, MAX_LISTED_HIDDEN);
    if (remainingHidden > 0) {
      lines.push(t("library.selection.and_more_hidden_by_filters", { remaining_hidden: remainingHidden }));
    }
    if (visible.length > 0) {
      lines.push(tCountPlain("library.selection.plus_visible_games", visible.length));
    }
  }

  return {
    title,
    message: `${lead}\n\n${lines.join("\n")}`,
    confirmLabel: t("library.selection.bulk_remove_with_hidden.confirm_button"),
    cancelLabel: t("common.button.cancel"),
    danger: true,
  };
}

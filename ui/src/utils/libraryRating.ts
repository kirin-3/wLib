// SPDX-License-Identifier: GPL-3.0-or-later
import { gameMatchesFilterSet, type FilterableGame, type LibraryFilterSet } from "./libraryFilters.ts";
import { formatUnratedExcludedNote, weightedRating } from "./libraryGames.ts";

export { formatUnratedExcludedNote } from "./libraryGames.ts";

export function filterSetWithoutMinRating(set: LibraryFilterSet): LibraryFilterSet {
  if (!set.filterMinRating) return set;
  return { ...set, filterMinRating: "" };
}

/**
 * Counts how many games matching every other active constraint are excluded
 * solely because they have no F95 rating data (missing rating or review count).
 * Returns 0 when no minimum rating filter is active.
 */
export function countGamesWithoutRatingData(
  scopedGames: readonly FilterableGame[],
  filterSet: LibraryFilterSet,
  smartRules: LibraryFilterSet | null = null,
): number {
  const minRatingActive = Boolean(filterSet.filterMinRating || smartRules?.filterMinRating);
  if (!minRatingActive) return 0;
  const userWithoutRating = filterSetWithoutMinRating(filterSet);
  const smartWithoutRating = smartRules ? filterSetWithoutMinRating(smartRules) : null;
  let excluded = 0;
  for (const game of scopedGames) {
    if (smartWithoutRating && !gameMatchesFilterSet(game, smartWithoutRating)) continue;
    if (!gameMatchesFilterSet(game, userWithoutRating)) continue;
    if (weightedRating(game) === null) excluded += 1;
  }
  return excluded;
}

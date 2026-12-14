// SPDX-License-Identifier: GPL-3.0-or-later
import { filterSetHasRules, gameMatchesFilterSet, type FilterableGame, type LibraryFilterSet } from "./libraryFilters.ts";
import { formatUnratedExcludedNote, weightedRating } from "./libraryGames.ts";

export { formatUnratedExcludedNote } from "./libraryGames.ts";

export function filterSetWithoutMinRating(set: LibraryFilterSet): LibraryFilterSet {
  if (!set.filterMinRating) return set;
  return { ...set, filterMinRating: "" };
}

const asGroups = (value: LibraryFilterSet | readonly LibraryFilterSet[] | null): readonly LibraryFilterSet[] => {
  if (value === null) return [];
  return Array.isArray(value) ? (value as readonly LibraryFilterSet[]) : [value as LibraryFilterSet];
};

const matchesGroups = (
  game: FilterableGame,
  groups: readonly LibraryFilterSet[],
  ignoreMinRating: boolean,
): boolean => {
  const active = groups.filter(filterSetHasRules);
  if (!active.length) return true;
  return active.some((set) =>
    gameMatchesFilterSet(game, ignoreMinRating ? filterSetWithoutMinRating(set) : set),
  );
};

/**
 * Counts how many games matching every other active constraint are excluded
 * solely because they have no F95 rating data (missing rating or review count).
 * Returns 0 when no minimum rating filter is active.
 */
export function countGamesWithoutRatingData(
  scopedGames: readonly FilterableGame[],
  filterSet: LibraryFilterSet | readonly LibraryFilterSet[],
  smartRules: LibraryFilterSet | readonly LibraryFilterSet[] | null = null,
): number {
  const userGroups = asGroups(filterSet);
  const smartGroups = asGroups(smartRules);
  const minRatingActive =
    userGroups.some((set) => Boolean(set.filterMinRating)) ||
    smartGroups.some((set) => Boolean(set.filterMinRating));
  if (!minRatingActive) return 0;
  let excluded = 0;
  for (const game of scopedGames) {
    if (weightedRating(game) !== null) continue;
    // Count only games that the rating rules hide: another OR group without a
    // rating rule can still show an unrated game.
    const shownWithoutRating =
      matchesGroups(game, smartGroups, true) && matchesGroups(game, userGroups, true);
    if (!shownWithoutRating) continue;
    const shown = matchesGroups(game, smartGroups, false) && matchesGroups(game, userGroups, false);
    if (!shown) excluded += 1;
  }
  return excluded;
}

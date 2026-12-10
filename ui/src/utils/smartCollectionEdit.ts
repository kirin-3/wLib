// SPDX-License-Identifier: GPL-3.0-or-later
import { filterSetHasRules, type LibraryFilterSet } from "./libraryFilters.ts";
import type { LibraryFilterPreset, SmartCollection, SortState } from "./libraryViewState.ts";
import { renameSeriesFilterValue } from "./series.ts";

export interface SmartCollectionEditState {
  name: string;
  initial: LibraryFilterSet;
  initialSort: SortState;
  draft: LibraryFilterSet;
  sort: SortState;
}

/** Follow a series rename without losing edits or marking a clean draft dirty. */
export const renameSmartCollectionEditSeries = (
  state: SmartCollectionEditState,
  from: string,
  to: string,
): void => {
  for (const set of [state.initial, state.draft]) {
    set.filterSeries = renameSeriesFilterValue(set.filterSeries, from, to);
    set.filterExcludedSeries = renameSeriesFilterValue(set.filterExcludedSeries, from, to);
  }
};

export const cloneFilterSet = (set: LibraryFilterSet): LibraryFilterSet => ({
  filterCollection: set.filterCollection,
  filterStatuses: [...set.filterStatuses],
  filterInstallState: set.filterInstallState,
  filterMinRating: set.filterMinRating,
  filterThreadStates: [...set.filterThreadStates],
  filterSources: [...set.filterSources],
  filterEngines: [...set.filterEngines],
  filterTags: [...set.filterTags],
  filterExcludedSources: [...set.filterExcludedSources],
  filterExcludedEngines: [...set.filterExcludedEngines],
  filterSeries: [...set.filterSeries],
  filterExcludedSeries: [...set.filterExcludedSeries],
  filterExcludedTags: [...set.filterExcludedTags],
});

const sameList = (left: readonly string[], right: readonly string[]): boolean =>
  left.length === right.length && left.every((value, index) => value === right[index]);

export const filterSetsEqual = (left: LibraryFilterSet, right: LibraryFilterSet): boolean =>
  left.filterCollection === right.filterCollection &&
  left.filterInstallState === right.filterInstallState &&
  left.filterMinRating === right.filterMinRating &&
  sameList(left.filterStatuses, right.filterStatuses) &&
  sameList(left.filterThreadStates, right.filterThreadStates) &&
  sameList(left.filterSources, right.filterSources) &&
  sameList(left.filterEngines, right.filterEngines) &&
  sameList(left.filterTags, right.filterTags) &&
  sameList(left.filterExcludedSources, right.filterExcludedSources) &&
  sameList(left.filterExcludedEngines, right.filterExcludedEngines) &&
  sameList(left.filterSeries, right.filterSeries) &&
  sameList(left.filterExcludedSeries, right.filterExcludedSeries) &&
  sameList(left.filterExcludedTags, right.filterExcludedTags);

export const startSmartCollectionEditState = (
  smart: SmartCollection,
  fallbackSort: SortState,
): SmartCollectionEditState => {
  const initialSort: SortState = smart.sort ? { ...smart.sort } : { ...fallbackSort };
  return {
    name: smart.name,
    initial: cloneFilterSet(smart.rules),
    initialSort,
    draft: cloneFilterSet(smart.rules),
    sort: { ...initialSort },
  };
};

export const smartCollectionEditHasChanges = (state: SmartCollectionEditState): boolean =>
  !filterSetsEqual(state.initial, state.draft) ||
  state.initialSort.sortBy !== state.sort.sortBy ||
  state.initialSort.sortDir !== state.sort.sortDir;

export const smartCollectionEditCanSave = (state: SmartCollectionEditState): boolean =>
  filterSetHasRules(state.draft);

export const buildPresetFromEditState = (
  state: SmartCollectionEditState,
  nameOverride?: string,
): LibraryFilterPreset => ({
  name: (nameOverride ?? state.name).trim(),
  ...cloneFilterSet(state.draft),
  sortBy: state.sort.sortBy,
  sortDir: state.sort.sortDir,
});

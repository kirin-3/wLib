// SPDX-License-Identifier: GPL-3.0-or-later
import { emptyFilterSet, type FilterChip, type LibraryFilterSet } from "./libraryFilters.ts";
import {
  addFilterGroup,
  clampSelectedGroup,
  cloneFilterSet,
  deleteFilterGroup,
  filterGroupsEqual,
  filterGroupsHaveRules,
  filterSetsEqual,
  removeChipInFilterGroups,
} from "./libraryFilterGroups.ts";
import {
  buildFilterPresetFromGroups,
  type LibraryFilterPreset,
  type SmartCollection,
  type SortState,
} from "./libraryViewState.ts";
import { renameSeriesFilterValue } from "./series.ts";

export { cloneFilterSet, filterSetsEqual };

export interface ParkedUserFilterState {
  groups: LibraryFilterSet[];
  selectedGroup: number;
}

export interface SmartCollectionEditState {
  name: string;
  initialGroups: LibraryFilterSet[];
  initialSort: SortState;
  draftGroups: LibraryFilterSet[];
  selectedGroup: number;
  sort: SortState;
  parkedUser: ParkedUserFilterState;
}

/** The currently selected draft group in edit mode. */
export const selectedSmartEditGroup = (state: SmartCollectionEditState): LibraryFilterSet => {
  const index = clampSelectedGroup(state.draftGroups, state.selectedGroup);
  return state.draftGroups[index]!;
};

/** Follow a series rename without losing edits or marking a clean draft dirty. */
export const renameSmartCollectionEditSeries = (
  state: SmartCollectionEditState,
  from: string,
  to: string,
): void => {
  for (const set of [...state.initialGroups, ...state.draftGroups]) {
    set.filterSeries = renameSeriesFilterValue(set.filterSeries, from, to);
    set.filterExcludedSeries = renameSeriesFilterValue(set.filterExcludedSeries, from, to);
  }
};

export const startSmartCollectionEditState = (
  smart: SmartCollection,
  fallbackSort: SortState,
  userFilters?: ParkedUserFilterState,
): SmartCollectionEditState => {
  const initialSort: SortState = smart.sort ? { ...smart.sort } : { ...fallbackSort };
  const sourceGroups = smart.groups?.length ? smart.groups : [smart.rules];
  const parkedGroups = userFilters?.groups.length
    ? userFilters.groups.map(cloneFilterSet)
    : [emptyFilterSet()];
  const parkedSelected = clampSelectedGroup(parkedGroups, userFilters?.selectedGroup ?? 0);
  return {
    name: smart.name,
    initialGroups: sourceGroups.map(cloneFilterSet),
    initialSort,
    draftGroups: sourceGroups.map(cloneFilterSet),
    selectedGroup: 0,
    sort: { ...initialSort },
    parkedUser: {
      groups: parkedGroups,
      selectedGroup: parkedSelected,
    },
  };
};

export const selectSmartEditGroup = (state: SmartCollectionEditState, index: number): void => {
  state.selectedGroup = clampSelectedGroup(state.draftGroups, index);
};

export const addSmartEditGroup = (state: SmartCollectionEditState): void => {
  const next = addFilterGroup(state.draftGroups, state.selectedGroup);
  state.draftGroups = next.groups;
  state.selectedGroup = next.selectedIndex;
};

export const deleteSmartEditGroup = (
  state: SmartCollectionEditState,
  index: number = state.selectedGroup,
): void => {
  const next = deleteFilterGroup(state.draftGroups, index, state.selectedGroup);
  state.draftGroups = next.groups;
  state.selectedGroup = next.selectedIndex;
};

export const removeSmartEditChip = (
  state: SmartCollectionEditState,
  groupIndex: number,
  chip: Pick<FilterChip, "kind" | "value" | "excluded">,
): void => {
  const next = removeChipInFilterGroups(state.draftGroups, state.selectedGroup, groupIndex, chip);
  state.draftGroups = next.groups;
  state.selectedGroup = next.selectedIndex;
};

export const restoreParkedUserFilters = (
  state: SmartCollectionEditState,
): ParkedUserFilterState => ({
  groups: state.parkedUser.groups.map(cloneFilterSet),
  selectedGroup: clampSelectedGroup(state.parkedUser.groups, state.parkedUser.selectedGroup),
});

export const smartCollectionEditHasChanges = (state: SmartCollectionEditState): boolean =>
  !filterGroupsEqual(state.initialGroups, state.draftGroups) ||
  state.initialSort.sortBy !== state.sort.sortBy ||
  state.initialSort.sortDir !== state.sort.sortDir;

export const smartCollectionEditCanSave = (state: SmartCollectionEditState): boolean =>
  filterGroupsHaveRules(state.draftGroups);

export const buildPresetFromEditState = (
  state: SmartCollectionEditState,
  nameOverride?: string,
): LibraryFilterPreset =>
  buildFilterPresetFromGroups(nameOverride ?? state.name, state.draftGroups, state.sort);

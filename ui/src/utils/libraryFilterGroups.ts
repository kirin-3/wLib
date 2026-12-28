// SPDX-License-Identifier: GPL-3.0-or-later
import {
  activeFilterChips,
  emptyFilterSet,
  filterSetHasRules,
  gameMatchesFilterSet,
  removeFilterValue,
  type FilterChip,
  type FilterableGame,
  type LibraryFilterSet,
} from "./libraryFilters.ts";
import { removeSeriesFilterValue } from "./series.ts";

export const MAX_FILTER_GROUPS = 4;

export interface FilterGroupsState {
  groups: LibraryFilterSet[];
  selectedIndex: number;
}

export interface GroupFilterChip extends FilterChip {
  groupIndex: number;
}

export interface FilterChipUnit {
  groupIndex: number;
  groupNumber: number;
  selected: boolean;
  empty: boolean;
  chips: GroupFilterChip[];
}

export interface FilterChipLabels {
  statusLabels: Record<string, string>;
  sourceLabels: Record<string, string>;
}

export const cloneFilterSet = (set: LibraryFilterSet): LibraryFilterSet => ({
  filterCollection: set.filterCollection,
  filterStatuses: [...set.filterStatuses],
  filterOwnership: set.filterOwnership,
  filterInstallState: set.filterInstallState,
  filterMinRating: set.filterMinRating,
  filterThreadStates: [...set.filterThreadStates],
  filterSourceIssues: [...set.filterSourceIssues],
  filterSources: [...set.filterSources],
  filterEngines: [...set.filterEngines],
  filterTags: [...set.filterTags],
  filterExcludedSources: [...set.filterExcludedSources],
  filterExcludedEngines: [...set.filterExcludedEngines],
  filterSeries: [...set.filterSeries],
  filterExcludedSeries: [...set.filterExcludedSeries],
  filterExcludedTags: [...set.filterExcludedTags],
  filterTagMatch: set.filterTagMatch,
  filterSourceMatch: set.filterSourceMatch,
});

const sameList = (left: readonly string[], right: readonly string[]): boolean =>
  left.length === right.length && left.every((value, index) => value === right[index]);

export const filterSetsEqual = (left: LibraryFilterSet, right: LibraryFilterSet): boolean =>
  left.filterCollection === right.filterCollection &&
  left.filterOwnership === right.filterOwnership &&
  left.filterInstallState === right.filterInstallState &&
  left.filterMinRating === right.filterMinRating &&
  sameList(left.filterStatuses, right.filterStatuses) &&
  sameList(left.filterThreadStates, right.filterThreadStates) &&
  sameList(left.filterSourceIssues, right.filterSourceIssues) &&
  sameList(left.filterSources, right.filterSources) &&
  sameList(left.filterEngines, right.filterEngines) &&
  sameList(left.filterTags, right.filterTags) &&
  sameList(left.filterExcludedSources, right.filterExcludedSources) &&
  sameList(left.filterExcludedEngines, right.filterExcludedEngines) &&
  sameList(left.filterSeries, right.filterSeries) &&
  sameList(left.filterExcludedSeries, right.filterExcludedSeries) &&
  sameList(left.filterExcludedTags, right.filterExcludedTags) &&
  left.filterTagMatch === right.filterTagMatch &&
  left.filterSourceMatch === right.filterSourceMatch;

export const filterGroupsEqual = (
  left: readonly LibraryFilterSet[],
  right: readonly LibraryFilterSet[],
): boolean =>
  left.length === right.length && left.every((set, index) => filterSetsEqual(set, right[index]!));

export const clampSelectedGroup = (
  groups: readonly LibraryFilterSet[],
  index: number,
): number => {
  if (groups.length <= 1 || !Number.isInteger(index) || index < 0) return 0;
  return Math.min(index, groups.length - 1);
};

export const filterGroupsHaveRules = (groups: readonly LibraryFilterSet[]): boolean =>
  groups.some(filterSetHasRules);

export const gameMatchesFilterGroups = (
  game: FilterableGame,
  groups: readonly LibraryFilterSet[],
): boolean => {
  const active = groups.filter(filterSetHasRules);
  return active.length === 0 || active.some((set) => gameMatchesFilterSet(game, set));
};

export const effectiveFilterGroups = (
  groups: readonly LibraryFilterSet[],
  selectedIndex: number,
  liveSet: LibraryFilterSet,
): LibraryFilterSet[] => {
  if (!groups.length) return [liveSet];
  const selected = clampSelectedGroup(groups, selectedIndex);
  return groups.map((group, index) => (index === selected ? liveSet : group));
};

export const addFilterGroup = (
  groups: readonly LibraryFilterSet[],
  selectedIndex: number,
): FilterGroupsState => {
  const base = groups.length ? groups.map(cloneFilterSet) : [emptyFilterSet()];
  if (base.length >= MAX_FILTER_GROUPS) {
    return { groups: base, selectedIndex: clampSelectedGroup(base, selectedIndex) };
  }
  return {
    groups: [...base, emptyFilterSet()],
    selectedIndex: base.length,
  };
};

export const deleteFilterGroup = (
  groups: readonly LibraryFilterSet[],
  removeIndex: number,
  selectedIndex: number = removeIndex,
): FilterGroupsState => {
  if (groups.length <= 1) {
    return {
      groups: groups.length ? [cloneFilterSet(groups[0]!)] : [emptyFilterSet()],
      selectedIndex: 0,
    };
  }
  const removeAt = clampSelectedGroup(groups, removeIndex);
  const currentSelected = clampSelectedGroup(groups, selectedIndex);
  const next = groups.filter((_, index) => index !== removeAt).map(cloneFilterSet);
  const nextSelected =
    currentSelected === removeAt
      ? Math.max(0, removeAt - 1)
      : currentSelected > removeAt
        ? currentSelected - 1
        : currentSelected;
  return { groups: next, selectedIndex: nextSelected };
};

export const removeChipFromFilterSet = (
  set: LibraryFilterSet,
  chip: Pick<FilterChip, "kind" | "value" | "excluded">,
): LibraryFilterSet => {
  const next = cloneFilterSet(set);
  switch (chip.kind) {
    case "status":
      next.filterStatuses = removeFilterValue(next.filterStatuses, chip.value);
      break;
    case "ownership":
      next.filterOwnership = "";
      break;
    case "install":
      next.filterInstallState = "";
      break;
    case "rating":
      next.filterMinRating = "";
      break;
    case "thread":
      next.filterThreadStates = next.filterThreadStates.filter((value) => value !== chip.value);
      break;
    case "sourceIssue":
      next.filterSourceIssues = next.filterSourceIssues.filter((value) => value !== chip.value);
      break;
    case "source":
      if (chip.excluded) next.filterExcludedSources = removeFilterValue(next.filterExcludedSources, chip.value);
      else next.filterSources = removeFilterValue(next.filterSources, chip.value);
      break;
    case "engine":
      if (chip.excluded) next.filterExcludedEngines = removeFilterValue(next.filterExcludedEngines, chip.value);
      else next.filterEngines = removeFilterValue(next.filterEngines, chip.value);
      break;
    case "tag":
      if (chip.excluded) next.filterExcludedTags = removeFilterValue(next.filterExcludedTags, chip.value);
      else next.filterTags = removeFilterValue(next.filterTags, chip.value);
      break;
    case "series":
      if (chip.excluded) next.filterExcludedSeries = removeSeriesFilterValue(next.filterExcludedSeries, chip.value);
      else next.filterSeries = removeSeriesFilterValue(next.filterSeries, chip.value);
      break;
    case "collection":
      next.filterCollection = "All"; // i18n-ignore: a saved value
      break;
  }
  return next;
};

export const removeChipInFilterGroups = (
  groups: readonly LibraryFilterSet[],
  selectedIndex: number,
  groupIndex: number,
  chip: Pick<FilterChip, "kind" | "value" | "excluded">,
): FilterGroupsState => {
  if (!groups.length) return { groups: [emptyFilterSet()], selectedIndex: 0 };
  const target = clampSelectedGroup(groups, groupIndex);
  const nextGroups = groups.map((group, index) =>
    index === target ? removeChipFromFilterSet(group, chip) : cloneFilterSet(group),
  );
  if (nextGroups.length > 1 && !filterSetHasRules(nextGroups[target]!)) {
    return deleteFilterGroup(nextGroups, target, selectedIndex);
  }
  return {
    groups: nextGroups,
    selectedIndex: clampSelectedGroup(nextGroups, selectedIndex),
  };
};

export const dropEmptyFilterGroups = (
  groups: readonly LibraryFilterSet[],
): LibraryFilterSet[] => groups.filter(filterSetHasRules).map(cloneFilterSet);

export const activeFilterSectionCount = (set: LibraryFilterSet): number => {
  let count = 0;
  if (set.filterCollection !== "All") count += 1;
  if (set.filterStatuses.length > 0) count += 1;
  if (set.filterOwnership !== "") count += 1;
  if (set.filterInstallState !== "") count += 1;
  if (set.filterMinRating !== "") count += 1;
  if (set.filterThreadStates.length > 0) count += 1;
  if (set.filterSourceIssues.length > 0) count += 1;
  if (set.filterSources.length > 0 || set.filterExcludedSources.length > 0) count += 1;
  if (set.filterEngines.length > 0 || set.filterExcludedEngines.length > 0) count += 1;
  if (set.filterTags.length > 0 || set.filterExcludedTags.length > 0) count += 1;
  if (set.filterSeries.length > 0 || set.filterExcludedSeries.length > 0) count += 1;
  return count;
};

export const activeFilterGroupCount = (groups: readonly LibraryFilterSet[]): number =>
  groups.reduce((total, group) => total + activeFilterSectionCount(group), 0);

export const buildFilterChipUnits = (
  groups: readonly LibraryFilterSet[],
  selectedIndex: number,
  labels: FilterChipLabels,
): FilterChipUnit[] => {
  const selected = clampSelectedGroup(groups, selectedIndex);
  return groups.map((group, groupIndex) => {
    const chips: GroupFilterChip[] = activeFilterChips({
      statuses: group.filterStatuses,
      ownership: group.filterOwnership,
      install: group.filterInstallState,
      minRating: group.filterMinRating,
      threadStates: group.filterThreadStates,
      sourceIssues: group.filterSourceIssues,
      sources: group.filterSources,
      engines: group.filterEngines,
      tags: group.filterTags,
      collection: group.filterCollection,
      excludedSources: group.filterExcludedSources,
      excludedEngines: group.filterExcludedEngines,
      excludedTags: group.filterExcludedTags,
      series: group.filterSeries,
      excludedSeries: group.filterExcludedSeries,
      tagMatch: group.filterTagMatch,
      sourceMatch: group.filterSourceMatch,
      statusLabels: labels.statusLabels,
      sourceLabels: labels.sourceLabels,
    }).map((chip) => ({
      ...chip,
      key: `g${groupIndex}:${chip.key}`,
      groupIndex,
    }));
    return {
      groupIndex,
      groupNumber: groupIndex + 1,
      selected: groupIndex === selected,
      empty: chips.length === 0,
      chips,
    };
  });
};

// SPDX-License-Identifier: GPL-3.0-or-later
import type { LibraryFilterSet } from "./libraryFilters.ts";
import {
  filterValueState,
  pinnedTagKeysFor,
  type FilterValueState,
} from "./libraryGames.ts";
import {
  hasStatusFilter,
  type FilterCollection,
  type FilterInstallState,
  type FilterMinRating,
  type FilterOwnership,
  type SourceIssueFilter,
  type ThreadStateFilter,
} from "./libraryViewState.ts";

export interface FilterPillDisplay {
  state: FilterValueState;
  locked: boolean;
}

export function isQuickFilterLocked(
  lockedRules: LibraryFilterSet | null,
  value: FilterCollection,
): boolean {
  return !!lockedRules && lockedRules.filterCollection !== "All" && lockedRules.filterCollection === value;
}

export function statusPillDisplay(
  lockedRules: LibraryFilterSet | null,
  activeStatuses: readonly string[],
  status: string,
): FilterPillDisplay {
  if (lockedRules && hasStatusFilter(lockedRules.filterStatuses, status)) {
    return { state: "include", locked: true };
  }
  return { state: hasStatusFilter(activeStatuses, status) ? "include" : "neutral", locked: false };
}

export function ownershipPillDisplay(
  lockedRules: LibraryFilterSet | null,
  activeOwnership: FilterOwnership,
  value: Exclude<FilterOwnership, "">,
): FilterPillDisplay {
  if (lockedRules && lockedRules.filterOwnership === value) {
    return { state: "include", locked: true };
  }
  return { state: activeOwnership === value ? "include" : "neutral", locked: false };
}

export function installPillDisplay(
  lockedRules: LibraryFilterSet | null,
  activeInstall: FilterInstallState,
  value: Exclude<FilterInstallState, "">,
): FilterPillDisplay {
  if (lockedRules && lockedRules.filterInstallState === value) {
    return { state: "include", locked: true };
  }
  return { state: activeInstall === value ? "include" : "neutral", locked: false };
}

export function ratingPillDisplay(
  lockedRules: LibraryFilterSet | null,
  activeRating: FilterMinRating,
  value: Exclude<FilterMinRating, "">,
): FilterPillDisplay {
  if (lockedRules && lockedRules.filterMinRating === value) {
    return { state: "include", locked: true };
  }
  return { state: activeRating === value ? "include" : "neutral", locked: false };
}

export function threadStatePillDisplay(
  lockedRules: LibraryFilterSet | null,
  activeStates: readonly ThreadStateFilter[],
  value: ThreadStateFilter,
): FilterPillDisplay {
  if (lockedRules && lockedRules.filterThreadStates.includes(value)) {
    return { state: "include", locked: true };
  }
  return { state: activeStates.includes(value) ? "include" : "neutral", locked: false };
}

export function sourceIssuePillDisplay(
  lockedRules: LibraryFilterSet | null,
  activeIssues: readonly SourceIssueFilter[],
  value: SourceIssueFilter,
): FilterPillDisplay {
  if (lockedRules && lockedRules.filterSourceIssues.includes(value)) {
    return { state: "include", locked: true };
  }
  return { state: activeIssues.includes(value) ? "include" : "neutral", locked: false };
}

export function triStatePillDisplay(
  lockedIncluded: readonly string[],
  lockedExcluded: readonly string[],
  activeIncluded: readonly string[],
  activeExcluded: readonly string[],
  value: string,
  key?: (value: string) => string,
): FilterPillDisplay {
  const lockedState = filterValueState(lockedIncluded, lockedExcluded, value, key);
  if (lockedState !== "neutral") {
    return { state: lockedState, locked: true };
  }
  return {
    state: filterValueState(activeIncluded, activeExcluded, value, key),
    locked: false,
  };
}

export function pinnedTagKeysWithLocked(
  lockedRules: LibraryFilterSet | null,
  activeIncluded: readonly string[],
  activeExcluded: readonly string[],
): string[] {
  return pinnedTagKeysFor(
    [...(lockedRules?.filterTags ?? []), ...activeIncluded],
    [...(lockedRules?.filterExcludedTags ?? []), ...activeExcluded],
  );
}

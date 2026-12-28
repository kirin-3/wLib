// SPDX-License-Identifier: GPL-3.0-or-later
// Saved searches of Discover: what an entry holds, how it loads into the view,
// and which pill is active. core/discover_searches.py owns the stored format.
// "Changed" compares the page with the entry as this version loads it, so a
// hidden tag or a value of a newer wLib never counts as a change.
import { t } from "../i18n/index.ts";
import type { DiscoverHiddenList, DiscoverSavedFilterValue, DiscoverSavedSearch } from "../services/api";
import { hiddenTagKeys, withoutHiddenTags } from "./discoverHidden.ts";
import {
  activeDiscoverFilterCount,
  defaultDiscoverView,
  developerKey,
  discoverTagKey,
  normalizeDiscoverFilters,
  type DiscoverViewState,
} from "./discoverView.ts";

export type SavedFilters = Record<string, DiscoverSavedFilterValue>;

/** As many characters as a search reads. */
const SEARCH_MAX = 200;
export const savedSearchText = (search: string): string => [...search.trim()].slice(0, SEARCH_MAX).join("").trimEnd();

/**
 * The filters and sort of the view. A filter that is not set is left out, and
 * so is the choice for unknown languages while no language is picked.
 */
export const savedFiltersOf = (view: DiscoverViewState): SavedFilters => {
  const { filtersOpen: _open, sections: _sections, ...filters } = view;
  const unset = defaultDiscoverView();
  return Object.fromEntries(
    Object.entries(filters)
      .filter(([key]) => key !== "unknownLanguage" || view.includeLanguages.length > 0)
      .filter(([key, value]) =>
        key === "sort" || (Array.isArray(value) ? value.length > 0 : value !== unset[key as keyof DiscoverViewState]))
      .map(([key, value]) => [key, Array.isArray(value) ? [...value] : value]),
  );
};

/**
 * The filters for Update: the view, and the tags of the entry that are only
 * left out because they are on the Hidden list now.
 */
export const updatedFilters = (view: DiscoverViewState, entry: DiscoverSavedSearch, hidden: DiscoverHiddenList): SavedFilters => {
  const keys = hiddenTagKeys(hidden);
  const before = normalizeDiscoverFilters(entry.filters);
  const left = (tags: readonly string[]) => tags.filter((tag) => keys.has(discoverTagKey(tag)));
  return savedFiltersOf({
    ...view,
    includeTags: [...view.includeTags, ...left(before.includeTags)],
    excludeTags: [...view.excludeTags, ...left(before.excludeTags)],
  });
};

/** The view with an entry's filters and sort. The pane and its sections stay. */
export const applySavedSearch = (view: DiscoverViewState, entry: DiscoverSavedSearch, hidden: DiscoverHiddenList): DiscoverViewState =>
  withoutHiddenTags(
    { ...normalizeDiscoverFilters(entry.filters), filtersOpen: view.filtersOpen, sections: { ...view.sections } },
    hidden,
  );

const sameSet = (left: readonly string[], right: readonly string[]): boolean => {
  const a = new Set(left);
  const b = new Set(right);
  return a.size === b.size && [...a].every((value) => b.has(value));
};
const tagKeys = (tags: readonly string[]) => tags.map(discoverTagKey);

/** Whether loading `entry` would change nothing. */
export const matchesSavedSearch = (
  entry: DiscoverSavedSearch,
  view: DiscoverViewState,
  search: string,
  hidden: DiscoverHiddenList,
): boolean => {
  const saved = applySavedSearch(view, entry, hidden);
  return savedSearchText(entry.search) === savedSearchText(search)
    && sameSet(saved.includeSites, view.includeSites)
    && sameSet(saved.excludeSites, view.excludeSites)
    && sameSet(tagKeys(saved.includeTags), tagKeys(view.includeTags))
    && sameSet(tagKeys(saved.excludeTags), tagKeys(view.excludeTags))
    && sameSet(saved.statuses, view.statuses)
    && sameSet(saved.includeEngines, view.includeEngines)
    && sameSet(saved.includeLanguages, view.includeLanguages)
    && (!view.includeLanguages.length || saved.unknownLanguage === view.unknownLanguage)
    && sameSet(saved.includeDevelopers.map(developerKey), view.includeDevelopers.map(developerKey))
    && saved.tagMatch === view.tagMatch
    && saved.minRating === view.minRating
    && saved.newOnly === view.newOnly
    && saved.hideLibrary === view.hideLibrary
    && saved.sort === view.sort;
};

/** Names compare without case, as in the backend. */
export const findSavedSearch = (searches: readonly DiscoverSavedSearch[], name: string): DiscoverSavedSearch | undefined => {
  const key = name.trim().toLowerCase();
  return key ? searches.find((item) => item.name.toLowerCase() === key) : undefined;
};

/** Nothing to save: no search text and no filter. */
export const discoverIsNeutral = (view: DiscoverViewState, search: string): boolean =>
  !search.trim() && activeDiscoverFilterCount(view) === 0;

export interface ActiveSavedSearch {
  name: string;
  changed: boolean;
}

/**
 * The active pill: the saved search that was loaded (`loaded`), else the first
 * one equal to the page. None while there is no search text and no filter.
 */
export const activeSavedSearch = (
  searches: readonly DiscoverSavedSearch[],
  loaded: string,
  view: DiscoverViewState,
  search: string,
  hidden: DiscoverHiddenList,
): ActiveSavedSearch | null => {
  if (discoverIsNeutral(view, search)) return null;
  const matches = (item: DiscoverSavedSearch) => matchesSavedSearch(item, view, search, hidden);
  const entry = findSavedSearch(searches, loaded);
  if (entry) return { name: entry.name, changed: !matches(entry) };
  const equal = searches.find(matches);
  return equal ? { name: equal.name, changed: false } : null;
};

export type SavedSearchAction = "update" | "rename" | "default" | "delete";

export const savedSearchMenuItems = (
  isDefault: boolean,
  canUpdate: boolean,
): { id: SavedSearchAction; label: string; disabled?: boolean; separatorBefore?: boolean }[] => [
  { id: "update", label: t("discover.saved.update"), disabled: !canUpdate },
  { id: "rename", label: t("discover.saved.rename") },
  { id: "default", label: isDefault ? t("discover.saved.remove_as_default") : t("discover.saved.set_as_default") },
  { id: "delete", label: t("discover.saved.delete"), separatorBefore: true },
];

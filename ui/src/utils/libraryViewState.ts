// SPDX-License-Identifier: GPL-3.0-or-later
import { t } from "../i18n/index.ts";
import type { LibraryFilterSet } from "./libraryFilters.ts";
import { LIBRARY_SOURCES, NO_TAGS_FILTER, parseOwnership, tagFilterKey, type GameOwnership, type SourceMatch, type TagMatch } from "./libraryGames.ts";
import { PLAY_STATUSES } from "./playStatus.ts";
import { normalizeSeriesFilter, seriesKey } from "./series.ts";

export type CardSize = 0 | 1 | 2 | 3 | 4;
export type LayoutMode = "grid" | "list" | "compact" | "banner";
export type SortDir = "asc" | "desc";
export type SortField =
  | "title"
  | "version"
  | "play_status"
  | "engine"
  | "date_added"
  | "last_played"
  | "recent_activity"
  | "playtime_seconds"
  | "rating"
  | "weighted_rating"
  | "own_rating"
  | "series";
export type FilterCollection =
  | "All"
  | "Favorites"
  | "Updates available"
  | "Update checks off"
  | "New since finished"
  | "Unplayed update"
  | "Recently played";
export type FilterOwnership = "" | GameOwnership;
export type FilterInstallState = "" | "installed" | "not_installed";
export const FILTER_MIN_RATING_VALUES = ["", "3.5", "4.0", "4.5"] as const;
export type FilterMinRating = (typeof FILTER_MIN_RATING_VALUES)[number];
// The Thread state filter section: the developer's state of the game's thread.
export const THREAD_STATE_FILTER_VALUES = ["finished", "onhold", "abandoned", "ongoing"] as const;
export type ThreadStateFilter = (typeof THREAD_STATE_FILTER_VALUES)[number];
// "finished" is the stored value (saved views, smart collections and sync use it)
// and is shown as "Completed" on purpose: the word of F95Zone and LewdCorner.
// "Finished" on screen is the user's play status (PLAY_STATUS_LABELS).
export const THREAD_STATE_FILTER_LABELS: Record<ThreadStateFilter, string> = {
  finished: t("common.thread_state.completed"),
  onhold: t("common.thread_state.on_hold"),
  abandoned: t("common.thread_state.abandoned"),
  ongoing: t("common.thread_state.ongoing"),
};
// The Source issues filter section: device-local source migration issues.
export const SOURCE_ISSUE_FILTER_VALUES = ["better_source", "source_gone", "source_off"] as const;
export type SourceIssueFilter = (typeof SOURCE_ISSUE_FILTER_VALUES)[number];
// `better_source` stays the stored token of "Additional source available",
// so saved filters and older wLib keep reading it.
export const SOURCE_ISSUE_FILTER_LABELS: Record<SourceIssueFilter, string> = {
  better_source: t("library.source_issue.additional_source"),
  source_gone: t("library.source_issue.gone"),
  source_off: t("library.source_issue.off"),
};
// Suggestions apart from source problems, in the section's order.
export const SOURCE_ISSUE_FILTER_GROUPS: readonly {
  id: "suggestions" | "attention";
  label: string;
  values: readonly SourceIssueFilter[];
}[] = [
  { id: "suggestions", label: t("library.source_issue.suggestions"), values: ["better_source"] },
  { id: "attention", label: t("library.source_issue.needs_attention"), values: ["source_gone", "source_off"] },
];
const SOURCE_ISSUE_ALIASES: Record<string, SourceIssueFilter> = { additional_source: "better_source" };

/** Stored source issue values, aliases read as their token, in section order. */
export function normalizeSourceIssueFilters(values: readonly string[]): SourceIssueFilter[] {
  const wanted = new Set(values.map((value) => SOURCE_ISSUE_ALIASES[value] ?? value));
  return SOURCE_ISSUE_FILTER_VALUES.filter((value) => wanted.has(value));
}

export interface FilterSections {
  presets: boolean;
  collections: boolean;
  status: boolean;
  ownership: boolean;
  install: boolean;
  rating: boolean;
  threadStates: boolean;
  sourceIssues: boolean;
  sources: boolean;
  engines: boolean;
  tags: boolean;
  series: boolean;
}

export type CollectionTabKind = "manual" | "smart";

export interface LibraryViewState {
  version: number;
  layoutMode: LayoutMode;
  cardSize: CardSize;
  sortBy: SortField;
  sortDir: SortDir;
  filterCollection: FilterCollection;
  filterStatuses: string[];
  filterOwnership: FilterOwnership;
  filterInstallState: FilterInstallState;
  filterMinRating: FilterMinRating;
  filterThreadStates: ThreadStateFilter[];
  filterSourceIssues: SourceIssueFilter[];
  filterSources: string[];
  filterEngines: string[];
  filterTags: string[];
  filterExcludedSources: string[];
  filterExcludedEngines: string[];
  filterExcludedTags: string[];
  filterSeries: string[];
  filterExcludedSeries: string[];
  filterTagMatch: TagMatch;
  filterSourceMatch: SourceMatch;
  filterGroups: LibraryFilterSet[];
  filterSelectedGroup: number;
  isFiltersCollapsed: boolean;
  filterSections: FilterSections;
  // Selected collection tab; "" means "All". Kind keeps manual and smart
  // tabs apart when both share a name; missing/invalid kind means "manual".
  activeCollection: string;
  activeCollectionKind: CollectionTabKind;
}

// A named snapshot of the filters and sort order, stored as a smart collection
// and carried through backup and sync as the `library_filter_presets` setting.
export interface LibraryFilterPreset {
  name: string;
  filterCollection: FilterCollection;
  filterStatuses: string[];
  filterOwnership: FilterOwnership;
  filterInstallState: FilterInstallState;
  filterMinRating: FilterMinRating;
  filterThreadStates: ThreadStateFilter[];
  filterSourceIssues: SourceIssueFilter[];
  filterSources: string[];
  filterEngines: string[];
  filterTags: string[];
  filterExcludedSources: string[];
  filterExcludedEngines: string[];
  filterExcludedTags: string[];
  filterSeries: string[];
  filterExcludedSeries: string[];
  filterTagMatch: TagMatch;
  filterSourceMatch: SourceMatch;
  orGroups: LibraryFilterSet[];
  sortBy: SortField | "";
  sortDir: SortDir | "";
}

export type NormalizedFilterAndSort = Omit<LibraryFilterPreset, "name" | "orGroups" | "sortBy" | "sortDir"> & {
  sortBy: SortField;
  sortDir: SortDir;
};

export type LibraryViewStateSource = "default" | "current" | "legacy";

interface LibraryViewStateResult {
  state: LibraryViewState;
  source: LibraryViewStateSource;
}

interface NormalizeLibraryViewStateOptions {
  validEngines?: Iterable<string>;
  validTags?: Iterable<string>;
  validCollections?: Iterable<string>;
  validSmartCollections?: Iterable<string>;
  validStatuses?: Iterable<string>;
  validSeries?: Iterable<string>;
}

export const LIBRARY_VIEW_STATE_STORAGE_KEY = "wlib-library-view-state";
export const LEGACY_LAYOUT_MODE_STORAGE_KEY = "wlib-layout-mode";
export const LEGACY_FILTERS_PANE_STORAGE_KEY = "wlib-filters-collapsed";
export const LEGACY_FILTER_SECTIONS_STORAGE_KEY = "wlib-filter-sections";
export const LIBRARY_VIEW_STATE_VERSION = 1;

export const LIBRARY_PLAY_STATUSES = PLAY_STATUSES;

export const DEFAULT_FILTER_SECTIONS: FilterSections = {
  presets: true,
  collections: true,
  status: true,
  ownership: true,
  install: true,
  rating: true,
  threadStates: true,
  sourceIssues: true,
  sources: true,
  engines: true,
  tags: true,
  series: true,
};

export const MAX_VIEW_FILTER_GROUPS = 4;

export const normalizeTagMatch = (value: unknown): TagMatch =>
  value === "any" ? "any" : "all";

export const normalizeSourceMatch = (value: unknown): SourceMatch =>
  value === "all" ? "all" : "any";

const defaultFilterGroup = (): LibraryFilterSet => ({
  filterCollection: "All", // i18n-ignore: a saved value
  filterStatuses: [],
  filterOwnership: "",
  filterInstallState: "",
  filterMinRating: "",
  filterThreadStates: [],
  filterSourceIssues: [],
  filterSources: [],
  filterEngines: [],
  filterTags: [],
  filterExcludedSources: [],
  filterExcludedEngines: [],
  filterExcludedTags: [],
  filterSeries: [],
  filterExcludedSeries: [],
  filterTagMatch: "all",
  filterSourceMatch: "any",
});

export const DEFAULT_LIBRARY_VIEW_STATE: LibraryViewState = {
  version: LIBRARY_VIEW_STATE_VERSION,
  layoutMode: "grid",
  cardSize: 2,
  sortBy: "title",
  sortDir: "asc",
  filterCollection: "All", // i18n-ignore: a saved value
  filterStatuses: [],
  filterOwnership: "",
  filterInstallState: "",
  filterMinRating: "",
  filterThreadStates: [],
  filterSourceIssues: [],
  filterSources: [],
  filterEngines: [],
  filterTags: [],
  filterExcludedSources: [],
  filterExcludedEngines: [],
  filterExcludedTags: [],
  filterSeries: [],
  filterExcludedSeries: [],
  filterTagMatch: "all",
  filterSourceMatch: "any",
  filterGroups: [defaultFilterGroup()],
  filterSelectedGroup: 0,
  isFiltersCollapsed: true,
  filterSections: { ...DEFAULT_FILTER_SECTIONS },
  activeCollection: "",
  activeCollectionKind: "manual",
};

const VALID_LAYOUT_MODES = new Set<LayoutMode>(["grid", "list", "compact", "banner"]);
export const VALID_SORT_FIELDS = new Set<SortField>([
  "title",
  "version",
  "play_status",
  "engine",
  "date_added",
  "last_played",
  "recent_activity",
  "playtime_seconds",
  "rating",
  "weighted_rating",
  "own_rating",
  "series",
]);
const VALID_SORT_DIRECTIONS = new Set<SortDir>(["asc", "desc"]);
const ASCENDING_BY_DEFAULT = new Set<SortField>(["title", "version", "play_status", "engine", "series"]);

/** The direction a sort field starts with: ascending for text-like fields, descending for dates, times and ratings. */
export const defaultSortDir = (field: SortField): SortDir => (ASCENDING_BY_DEFAULT.has(field) ? "asc" : "desc");

export interface SortState {
  sortBy: SortField;
  sortDir: SortDir;
}

/** List view column headers: the active field flips direction, another field starts with its default direction. */
export const toggleSortState = (current: SortState, field: SortField): SortState =>
  current.sortBy === field
    ? { sortBy: field, sortDir: current.sortDir === "asc" ? "desc" : "asc" }
    : { sortBy: field, sortDir: defaultSortDir(field) };

/** The sort menu: another field starts with its default direction; the active field keeps its direction. */
export const chooseSortField = (current: SortState, field: SortField): SortState =>
  current.sortBy === field ? { ...current } : { sortBy: field, sortDir: defaultSortDir(field) };

/** Names of the sort fields, as the View menu and its button show them. */
export const SORT_FIELD_LABELS: Record<SortField, string> = {
  title: t("library.sort.title"),
  version: t("library.sort.version"),
  play_status: t("library.sort.play_status"),
  engine: t("library.sort.engine"),
  date_added: t("library.sort.date_added"),
  last_played: t("library.sort.last_played"),
  recent_activity: t("library.sort.recent_activity"),
  playtime_seconds: t("library.sort.playtime"),
  rating: t("library.sort.rating"),
  weighted_rating: t("library.sort.rating_adjusted"),
  own_rating: t("library.sort.my_rating"),
  series: t("library.sort.series"),
};

/** Fields that only the list view column headers offered before; the View menu shows them in list view or while active. */
export const LIST_ONLY_SORT_FIELDS: ReadonlySet<SortField> = new Set<SortField>(["version", "play_status", "engine"]);

// The kind of order of each field; each kind has its own words for both directions.
const SORT_ORDERS = { // i18n-ignore: parts of the names of texts
  title: "letters",
  play_status: "letters",
  engine: "letters",
  version: "size",
  date_added: "age",
  last_played: "recent",
  recent_activity: "recent",
  playtime_seconds: "played",
  rating: "size",
  weighted_rating: "size",
  own_rating: "size",
  series: "letters",
} as const satisfies Record<SortField, string>;

/** The order a sort shows, in words that match the field: "Z to A", "Newest first". */
export const sortOrderLabel = (field: SortField, dir: SortDir): string => t(`library.sort_order.${SORT_ORDERS[field]}_${dir}`);

/** The order after a comma, as in "Last played, least recent first". */
export const sortOrderPhrase = (field: SortField, dir: SortDir): string => t(`library.sort_order_after_comma.${SORT_ORDERS[field]}_${dir}`);

const VALID_FILTER_COLLECTIONS = new Set<FilterCollection>([ // i18n-ignore: saved values
  "All",
  "Favorites",
  "Updates available",
  "Update checks off",
  "New since finished",
  "Unplayed update",
  "Recently played",
]);

/** Names of the quick filters as shown; the saved values are English. */
export const QUICK_FILTER_LABELS: Record<FilterCollection, string> = {
  "All": t("common.quick_filter.all"),
  "Favorites": t("common.quick_filter.favorites"),
  "Updates available": t("common.quick_filter.updates_available"),
  "Update checks off": t("common.quick_filter.update_checks_off"),
  "New since finished": t("common.quick_filter.new_since_finished"),
  "Unplayed update": t("common.quick_filter.unplayed_update"),
  "Recently played": t("common.quick_filter.recently_played"),
};

/** The shown name of a saved quick filter. */
export const quickFilterLabel = (value: string): string => (Object.hasOwn(QUICK_FILTER_LABELS, value) ? QUICK_FILTER_LABELS[value as FilterCollection] : value);

const normalizeStringArray = (value: unknown): string[] => {
  if (!Array.isArray(value)) {
    return [];
  }

  const normalized: string[] = [];
  const seen = new Set<string>();

  value.forEach((item) => {
    if (typeof item !== "string") {
      return;
    }

    const trimmed = item.trim();
    if (!trimmed || seen.has(trimmed)) {
      return;
    }

    seen.add(trimmed);
    normalized.push(trimmed);
  });

  return normalized;
};

const filterAllowedValues = (values: readonly string[], allowed?: Iterable<string>): string[] => {
  if (!allowed) {
    return [...values];
  }

  try {
    const allowedSet = new Set<string>();
    for (const item of allowed) {
      if (typeof item === "string" && item.trim()) {
        allowedSet.add(item.trim());
      }
    }
    return values.filter((value) => allowedSet.has(value));
  } catch {
    return [...values];
  }
};

// Status names are free text, so matching is case-insensitive and the stored
// spelling is kept. Without a list every name survives, so a restore that runs
// before Settings has loaded still applies.
export const normalizeFilterStatuses = (
  value: unknown,
  validStatuses?: Iterable<string>,
): string[] => {
  // Play statuses are capped at 40 characters, so a longer name can never match.
  // The play status "Abandoned" was renamed to "Archived".
  const statuses = [
    ...new Set(
      normalizeStringArray(value)
        .filter((status) => status.length <= 40)
        .map((status) => (status.toLowerCase() === "abandoned" ? "Archived" : status)), // i18n-ignore: a saved value
    ),
  ];
  if (!validStatuses) return statuses;

  let allowed: Set<string>;
  try {
    allowed = new Set<string>();
    for (const status of validStatuses) {
      if (typeof status === "string" && status.trim()) {
        allowed.add(status.trim().toLowerCase());
      }
    }
  } catch {
    return statuses;
  }

  return statuses.filter((status) => allowed.has(status.toLowerCase()));
};

// Tag names are case-insensitive (see tag colors and search), so a saved
// filter is matched case-insensitively and rewritten to the library's current
// spelling. Without a list the values survive, so a restore that runs before
// games load still applies.
export const normalizeFilterTags = (
  value: unknown,
  validTags?: Iterable<string>,
): string[] => {
  const tags = normalizeStringArray(value);
  if (!validTags) return tags;

  let allowed: Map<string, string>;
  try {
    allowed = new Map([[NO_TAGS_FILTER, NO_TAGS_FILTER]]);
    for (const tag of validTags) {
      if (typeof tag === "string" && tag.trim()) {
        const label = tag.trim();
        const key = label.toLowerCase();
        if (!allowed.has(key)) allowed.set(key, label);
      }
    }
  } catch {
    return tags;
  }

  const result: string[] = [];
  const seen = new Set<string>();
  tags.forEach((tag) => {
    const label = allowed.get(tag.toLowerCase());
    if (label && !seen.has(label.toLowerCase())) {
      seen.add(label.toLowerCase());
      result.push(label);
    }
  });
  return result;
};

// A restored filter can keep a spelling that differs in case from the status
// option (imported preset, renamed custom status). Matching is case-insensitive
// everywhere else, so the sidebar checkbox must agree with the applied filter
// and toggling it must remove every spelling of that status.
export const hasStatusFilter = (
  values: readonly string[],
  status: string,
): boolean =>
  values.some((value) => value.toLowerCase() === status.toLowerCase());

export const toggleStatusFilter = (
  values: readonly string[],
  status: string,
  checked: boolean,
): string[] => {
  const remaining = values.filter(
    (value) => value.toLowerCase() !== status.toLowerCase(),
  );
  return checked ? [...remaining, status] : remaining;
};

const readStorageItem = (storage: Storage, key: string): string | null => {
  try {
    return storage.getItem(key);
  } catch (error) {
    console.warn(`Failed to read localStorage key '${key}'`, error);
    return null;
  }
};

const writeStorageItem = (storage: Storage, key: string, value: string): boolean => {
  try {
    storage.setItem(key, value);
    return true;
  } catch (error) {
    console.warn(`Failed to write localStorage key '${key}'`, error);
    return false;
  }
};

const removeStorageItem = (storage: Storage, key: string): void => {
  try {
    storage.removeItem(key);
  } catch (error) {
    console.warn(`Failed to remove localStorage key '${key}'`, error);
  }
};

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

export const normalizeFilterSections = (value: unknown): FilterSections => {
  const source = isRecord(value) ? value : null;

  return {
    presets:
      typeof source?.presets === "boolean"
        ? source.presets
        : DEFAULT_FILTER_SECTIONS.presets,
    collections:
      typeof source?.collections === "boolean"
        ? source.collections
        : DEFAULT_FILTER_SECTIONS.collections,
    status:
      typeof source?.status === "boolean"
        ? source.status
        : DEFAULT_FILTER_SECTIONS.status,
    ownership:
      typeof source?.ownership === "boolean"
        ? source.ownership
        : DEFAULT_FILTER_SECTIONS.ownership,
    install:
      typeof source?.install === "boolean"
        ? source.install
        : DEFAULT_FILTER_SECTIONS.install,
    rating:
      typeof source?.rating === "boolean"
        ? source.rating
        : DEFAULT_FILTER_SECTIONS.rating,
    threadStates:
      typeof source?.threadStates === "boolean"
        ? source.threadStates
        : DEFAULT_FILTER_SECTIONS.threadStates,
    sourceIssues:
      typeof source?.sourceIssues === "boolean"
        ? source.sourceIssues
        : DEFAULT_FILTER_SECTIONS.sourceIssues,
    sources:
      typeof source?.sources === "boolean"
        ? source.sources
        : DEFAULT_FILTER_SECTIONS.sources,
    engines:
      typeof source?.engines === "boolean"
        ? source.engines
        : DEFAULT_FILTER_SECTIONS.engines,
    tags:
      typeof source?.tags === "boolean"
        ? source.tags
        : DEFAULT_FILTER_SECTIONS.tags,
    series:
      typeof source?.series === "boolean"
        ? source.series
        : DEFAULT_FILTER_SECTIONS.series,
  };
};

// Normalizes one filter group (used by view state and presets).
export const normalizeFilterGroup = (
  value: unknown,
  options: NormalizeLibraryViewStateOptions = {},
): LibraryFilterSet => {
  const source = isRecord(value) ? value : {};

  const filterCollection =
    typeof source.filterCollection === "string" &&
    VALID_FILTER_COLLECTIONS.has(source.filterCollection as FilterCollection)
      ? (source.filterCollection as FilterCollection)
      : DEFAULT_LIBRARY_VIEW_STATE.filterCollection;

  const filterStatuses = normalizeFilterStatuses(source.filterStatuses, options.validStatuses);
  const rawInstall = typeof source.filterInstallState === "string" ? source.filterInstallState.trim().toLowerCase() : "";
  const parsedOwnership = parseOwnership(source.filterOwnership);
  let filterOwnership: FilterOwnership = parsedOwnership;
  let filterInstallState: FilterInstallState = "";
  if (rawInstall === "wishlist") {
    // Legacy view/preset: Wishlist used to live in filterInstallState.
    filterOwnership = parsedOwnership || "wishlist";
    filterInstallState = "";
  } else if (rawInstall === "installed" || rawInstall === "not_installed") {
    filterInstallState = rawInstall;
  }
  const filterMinRating: FilterMinRating =
    typeof source.filterMinRating === "string" &&
    (FILTER_MIN_RATING_VALUES as readonly string[]).includes(source.filterMinRating)
      ? (source.filterMinRating as FilterMinRating)
      : "";
  const filterThreadStates = [...new Set(normalizeStringArray(source.filterThreadStates))].filter(
    (value): value is ThreadStateFilter => (THREAD_STATE_FILTER_VALUES as readonly string[]).includes(value),
  );
  const filterSourceIssues = normalizeSourceIssueFilters(normalizeStringArray(source.filterSourceIssues));

  const sourceKeys = LIBRARY_SOURCES.map(({ key }) => key);
  const filterSources = filterAllowedValues(normalizeStringArray(source.filterSources), sourceKeys);

  const filterEngines = filterAllowedValues(
    normalizeStringArray(source.filterEngines),
    options.validEngines,
  );

  const filterTags = normalizeFilterTags(source.filterTags, options.validTags);

  // Excluded lists use the same validators. A value that is also included
  // stays included only, so hand-edited or synced data can't hold both.
  const withoutIncluded = (
    excluded: string[],
    included: readonly string[],
    key: (value: string) => string = (value) => value,
  ): string[] => {
    const includedKeys = new Set(included.map(key));
    return excluded.filter((value) => !includedKeys.has(key(value)));
  };
  const filterExcludedSources = withoutIncluded(
    filterAllowedValues(normalizeStringArray(source.filterExcludedSources), sourceKeys),
    filterSources,
  );
  const filterExcludedEngines = withoutIncluded(
    filterAllowedValues(normalizeStringArray(source.filterExcludedEngines), options.validEngines),
    filterEngines,
  );
  const filterExcludedTags = withoutIncluded(
    normalizeFilterTags(source.filterExcludedTags, options.validTags),
    filterTags,
    tagFilterKey,
  );
  // Series names are free text: matched ignoring case, like tags.
  const filterSeries = normalizeSeriesFilter(normalizeStringArray(source.filterSeries), options.validSeries);
  const filterExcludedSeries = withoutIncluded(
    normalizeSeriesFilter(normalizeStringArray(source.filterExcludedSeries), options.validSeries),
    filterSeries,
    seriesKey,
  );

  return {
    filterCollection,
    filterStatuses,
    filterOwnership,
    filterInstallState,
    filterMinRating,
    filterThreadStates,
    filterSourceIssues,
    filterSources,
    filterEngines,
    filterTags,
    filterExcludedSources,
    filterExcludedEngines,
    filterExcludedTags,
    filterSeries,
    filterExcludedSeries,
    filterTagMatch: normalizeTagMatch(source.filterTagMatch),
    filterSourceMatch: normalizeSourceMatch(source.filterSourceMatch),
  };
};

// Shared by the view state and the saved filter presets so both drop the
// same unknown values.
export const normalizeFilterAndSort = (
  value: unknown,
  options: NormalizeLibraryViewStateOptions = {},
): NormalizedFilterAndSort => {
  const source = isRecord(value) ? value : {};

  const sortBy =
    typeof source.sortBy === "string" && VALID_SORT_FIELDS.has(source.sortBy as SortField)
      ? (source.sortBy as SortField)
      : DEFAULT_LIBRARY_VIEW_STATE.sortBy;

  const sortDir =
    typeof source.sortDir === "string" && VALID_SORT_DIRECTIONS.has(source.sortDir as SortDir)
      ? (source.sortDir as SortDir)
      : DEFAULT_LIBRARY_VIEW_STATE.sortDir;

  const group = normalizeFilterGroup(source, options);

  return {
    filterCollection: group.filterCollection,
    filterStatuses: group.filterStatuses,
    filterOwnership: group.filterOwnership,
    filterInstallState: group.filterInstallState,
    filterMinRating: group.filterMinRating,
    filterThreadStates: group.filterThreadStates,
    filterSourceIssues: group.filterSourceIssues,
    filterSources: group.filterSources,
    filterEngines: group.filterEngines,
    filterTags: group.filterTags,
    filterExcludedSources: group.filterExcludedSources,
    filterExcludedEngines: group.filterExcludedEngines,
    filterExcludedTags: group.filterExcludedTags,
    filterSeries: group.filterSeries,
    filterExcludedSeries: group.filterExcludedSeries,
    filterTagMatch: group.filterTagMatch,
    filterSourceMatch: group.filterSourceMatch,
    sortBy,
    sortDir,
  };
};

const filterGroupHasRules = (group: LibraryFilterSet): boolean =>
  group.filterCollection !== "All" ||
  group.filterStatuses.length > 0 ||
  group.filterOwnership !== "" ||
  group.filterInstallState !== "" ||
  group.filterMinRating !== "" ||
  group.filterThreadStates.length > 0 ||
  group.filterSourceIssues.length > 0 ||
  group.filterSources.length > 0 ||
  group.filterEngines.length > 0 ||
  group.filterTags.length > 0 ||
  group.filterExcludedSources.length > 0 ||
  group.filterExcludedEngines.length > 0 ||
  group.filterExcludedTags.length > 0 ||
  group.filterSeries.length > 0 ||
  group.filterExcludedSeries.length > 0;

const copyFilterGroup = (group: LibraryFilterSet): LibraryFilterSet => ({
  filterCollection: group.filterCollection,
  filterStatuses: [...group.filterStatuses],
  filterOwnership: group.filterOwnership,
  filterInstallState: group.filterInstallState,
  filterMinRating: group.filterMinRating,
  filterThreadStates: [...group.filterThreadStates],
  filterSourceIssues: [...group.filterSourceIssues],
  filterSources: [...group.filterSources],
  filterEngines: [...group.filterEngines],
  filterTags: [...group.filterTags],
  filterExcludedSources: [...group.filterExcludedSources],
  filterExcludedEngines: [...group.filterExcludedEngines],
  filterExcludedTags: [...group.filterExcludedTags],
  filterSeries: [...group.filterSeries],
  filterExcludedSeries: [...group.filterExcludedSeries],
  filterTagMatch: group.filterTagMatch,
  filterSourceMatch: group.filterSourceMatch,
});

// Returns null for entries without a usable 1–40 character name; malformed
// values fall back to the defaults instead of failing the whole list.
export const normalizeFilterPreset = (
  value: unknown,
  options: NormalizeLibraryViewStateOptions = {},
): LibraryFilterPreset | null => {
  const source = isRecord(value) ? value : {};
  const name = typeof source.name === "string" ? source.name.trim() : "";
  if (!name || name.length > 40) return null;
  const orGroups = Array.isArray(source.orGroups)
    ? source.orGroups
        .filter(isRecord)
        .slice(0, MAX_VIEW_FILTER_GROUPS - 1)
        .map((entry) => normalizeFilterGroup(entry, options))
    : [];
  return { name, ...normalizeFilterAndSort(source, options), orGroups };
};

export const presetToFilterGroups = (preset: LibraryFilterPreset): LibraryFilterSet[] => {
  const first: LibraryFilterSet = {
    filterCollection: preset.filterCollection,
    filterStatuses: [...preset.filterStatuses],
    filterOwnership: preset.filterOwnership,
    filterInstallState: preset.filterInstallState,
    filterMinRating: preset.filterMinRating,
    filterThreadStates: [...preset.filterThreadStates],
    filterSourceIssues: [...preset.filterSourceIssues],
    filterSources: [...preset.filterSources],
    filterEngines: [...preset.filterEngines],
    filterTags: [...preset.filterTags],
    filterExcludedSources: [...preset.filterExcludedSources],
    filterExcludedEngines: [...preset.filterExcludedEngines],
    filterExcludedTags: [...preset.filterExcludedTags],
    filterSeries: [...preset.filterSeries],
    filterExcludedSeries: [...preset.filterExcludedSeries],
    filterTagMatch: normalizeTagMatch(preset.filterTagMatch),
    filterSourceMatch: normalizeSourceMatch(preset.filterSourceMatch),
  };
  const rest = Array.isArray(preset.orGroups)
    ? preset.orGroups.slice(0, MAX_VIEW_FILTER_GROUPS - 1).map(copyFilterGroup)
    : [];
  return [first, ...rest];
};

export const buildFilterPresetFromGroups = (
  name: string,
  groups: readonly LibraryFilterSet[],
  sort: { sortBy: SortField | ""; sortDir: SortDir | "" },
): LibraryFilterPreset => {
  const active = groups.filter(filterGroupHasRules).slice(0, MAX_VIEW_FILTER_GROUPS).map(copyFilterGroup);
  const effective = active.length > 0 ? active : [defaultFilterGroup()];
  const [first, ...rest] = effective;
  return {
    name: name.trim(),
    ...first!,
    orGroups: rest,
    sortBy: sort.sortBy,
    sortDir: sort.sortDir,
  };
};

export interface SmartCollection {
  name: string;
  rules: LibraryFilterSet;
  groups: LibraryFilterSet[];
  sort: SortState | null;
}

// Extracts the stored sort when both field and direction are valid; missing or
// invalid sort falls back to null so the smart tab keeps the user's normal sort.
export const presetSortState = (value: unknown): SortState | null => {
  const source = isRecord(value) ? value : {};
  if (
    typeof source.sortBy === "string" &&
    VALID_SORT_FIELDS.has(source.sortBy as SortField) &&
    typeof source.sortDir === "string" &&
    VALID_SORT_DIRECTIONS.has(source.sortDir as SortDir)
  ) {
    return { sortBy: source.sortBy as SortField, sortDir: source.sortDir as SortDir };
  }
  return null;
};

// Normalizes one preset for a live smart collection tab: keeps structural
// checks (rating step, sources, included-beats-excluded) without dropping
// engines or tags that no loaded game has.
export const normalizeSmartCollection = (value: unknown): SmartCollection | null => {
  const preset = normalizeFilterPreset(value);
  if (!preset || preset.name.toLowerCase() === "all") return null;
  const groups = presetToFilterGroups(preset);
  return {
    name: preset.name,
    rules: groups[0]!,
    groups,
    sort: presetSortState(value),
  };
};

// Loads stored presets as smart tabs in order, dropping unusable entries,
// reserved "All", and case-insensitive duplicates.
export const loadSmartCollections = (values: unknown): SmartCollection[] => {
  if (!Array.isArray(values)) return [];
  const seen = new Set<string>();
  const result: SmartCollection[] = [];
  for (const entry of values) {
    const normalized = normalizeSmartCollection(entry);
    if (!normalized) continue;
    const key = normalized.name.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(normalized);
  }
  return result;
};

// Saving replaces the whole stored preset list, so a view that has not managed
// to read settings yet must read them first: treating an unloaded (or failed)
// read as "no presets" would delete the presets that are still stored.
export interface PresetSettingsLike {
  library_filter_presets?: LibraryFilterPreset[] | undefined;
}

export const readPresetsForSave = async (
  read: () => Promise<PresetSettingsLike>,
  current: LibraryFilterPreset[],
  alreadyLoaded: boolean,
): Promise<{ presets: LibraryFilterPreset[]; loaded: boolean }> => {
  if (alreadyLoaded) return { presets: current, loaded: true };
  try {
    const settings = await read();
    return { presets: settings.library_filter_presets || [], loaded: true };
  } catch {
    return { presets: current, loaded: false };
  }
};

export const normalizeActiveCollectionKind = (value: unknown): CollectionTabKind =>
  value === "smart" ? "smart" : "manual";

export const normalizeLibraryViewState = (
  value: unknown,
  options: NormalizeLibraryViewStateOptions = {},
): LibraryViewState => {
  const source = isRecord(value) ? value : {};

  const layoutMode =
    typeof source.layoutMode === "string" && VALID_LAYOUT_MODES.has(source.layoutMode as LayoutMode)
      ? (source.layoutMode as LayoutMode)
      : DEFAULT_LIBRARY_VIEW_STATE.layoutMode;

  const requestedKind = normalizeActiveCollectionKind(source.activeCollectionKind);
  const activeCollection = normalizeActiveCollection(
    source.activeCollection,
    options.validCollections,
    requestedKind,
    options.validSmartCollections,
  );
  const activeCollectionKind: CollectionTabKind = activeCollection ? requestedKind : "manual";

  const filterAndSort = normalizeFilterAndSort(source, options);
  let filterGroups: LibraryFilterSet[];
  let filterSelectedGroup = 0;
  if (!("filterGroups" in source) || source.filterGroups === undefined) {
    filterGroups = [normalizeFilterGroup(source, options)];
  } else if (Array.isArray(source.filterGroups)) {
    const parsed = source.filterGroups
      .filter(isRecord)
      .slice(0, MAX_VIEW_FILTER_GROUPS)
      .map((entry) => normalizeFilterGroup(entry, options));
    filterGroups = parsed.length > 0 ? parsed : [defaultFilterGroup()];
    const rawSelected =
      typeof source.filterSelectedGroup === "number" && Number.isInteger(source.filterSelectedGroup)
        ? source.filterSelectedGroup
        : 0;
    filterSelectedGroup = Math.max(0, Math.min(rawSelected, filterGroups.length - 1));
  } else {
    filterGroups = [defaultFilterGroup()];
  }
  const selectedGroup = filterGroups[filterSelectedGroup]!;

  return {
    version: LIBRARY_VIEW_STATE_VERSION,
    layoutMode,
    cardSize: typeof source.cardSize === "number" && Number.isInteger(source.cardSize) && source.cardSize >= 0 && source.cardSize <= 4
      ? source.cardSize as CardSize : DEFAULT_LIBRARY_VIEW_STATE.cardSize,
    sortBy: filterAndSort.sortBy,
    sortDir: filterAndSort.sortDir,
    ...selectedGroup,
    filterGroups,
    filterSelectedGroup,
    isFiltersCollapsed:
      typeof source.isFiltersCollapsed === "boolean"
        ? source.isFiltersCollapsed
        : DEFAULT_LIBRARY_VIEW_STATE.isFiltersCollapsed,
    filterSections: normalizeFilterSections(source.filterSections),
    activeCollection,
    activeCollectionKind,
  };
};

// "" means the "All" tab. Checks the name against the list for its kind;
// without that list the stored value is kept until the real list has loaded.
export const normalizeActiveCollection = (
  value: unknown,
  validCollections?: Iterable<string>,
  kind: CollectionTabKind = "manual",
  validSmartCollections?: Iterable<string>,
): string => {
  const name = typeof value === "string" ? value.trim() : "";
  if (!name) return "";
  const validList = kind === "smart" ? validSmartCollections : validCollections;
  if (!validList) return name;
  try {
    for (const collection of validList) {
      if (
        typeof collection === "string" &&
        collection.trim().toLowerCase() === name.toLowerCase()
      ) {
        return collection.trim();
      }
    }
  } catch {
    return name;
  }
  return "";
};

const readLegacyLibraryViewState = (storage: Storage): LibraryViewState | null => {
  const rawLayoutMode = readStorageItem(storage, LEGACY_LAYOUT_MODE_STORAGE_KEY);
  const rawFiltersCollapsed = readStorageItem(storage, LEGACY_FILTERS_PANE_STORAGE_KEY);
  const rawFilterSections = readStorageItem(storage, LEGACY_FILTER_SECTIONS_STORAGE_KEY);

  if (rawLayoutMode === null && rawFiltersCollapsed === null && rawFilterSections === null) {
    return null;
  }

  const legacyState: Record<string, unknown> = {};

  if (rawLayoutMode !== null) {
    legacyState.layoutMode = rawLayoutMode;
  }

  if (rawFiltersCollapsed === "true" || rawFiltersCollapsed === "false") {
    legacyState.isFiltersCollapsed = rawFiltersCollapsed === "true";
  }

  if (rawFilterSections) {
    try {
      legacyState.filterSections = JSON.parse(rawFilterSections) as unknown;
    } catch (error) {
      console.warn("Failed to parse legacy library filter section state", error);
    }
  }

  return normalizeLibraryViewState(legacyState);
};

export const readLibraryViewState = (
  storage: Storage,
  options: NormalizeLibraryViewStateOptions = {},
): LibraryViewStateResult => {
  const rawState = readStorageItem(storage, LIBRARY_VIEW_STATE_STORAGE_KEY);

  if (rawState) {
    try {
      return {
        state: normalizeLibraryViewState(JSON.parse(rawState) as unknown, options),
        source: "current",
      };
    } catch (error) {
      console.warn("Failed to parse saved library view state", error);
    }
  }

  const legacyState = readLegacyLibraryViewState(storage);
  if (legacyState) {
    return {
      state: normalizeLibraryViewState(legacyState, options),
      source: "legacy",
    };
  }

  return {
    state: {
      ...DEFAULT_LIBRARY_VIEW_STATE,
      filterGroups: [defaultFilterGroup()],
      filterSections: { ...DEFAULT_FILTER_SECTIONS },
    },
    source: "default",
  };
};

export const saveLibraryViewState = (storage: Storage, state: LibraryViewState): boolean => {
  return writeStorageItem(
    storage,
    LIBRARY_VIEW_STATE_STORAGE_KEY,
    JSON.stringify(normalizeLibraryViewState(state)),
  );
};

// Migrates the old separate keys into the current blob. The old keys are only
// removed once the blob was written: when storage is full or unavailable the
// migration is retried on the next launch instead of silently losing the
// user's layout and filters.
export const restoreSavedLibraryViewState = (
  storage: Storage,
  options: NormalizeLibraryViewStateOptions = {},
): LibraryViewState => {
  const restored = readLibraryViewState(storage, options);

  if (restored.source === "legacy" && saveLibraryViewState(storage, restored.state)) {
    clearLegacyLibraryViewState(storage);
  }

  return restored.state;
};

export const clearLegacyLibraryViewState = (storage: Storage): void => {
  removeStorageItem(storage, LEGACY_LAYOUT_MODE_STORAGE_KEY);
  removeStorageItem(storage, LEGACY_FILTERS_PANE_STORAGE_KEY);
  removeStorageItem(storage, LEGACY_FILTER_SECTIONS_STORAGE_KEY);
};

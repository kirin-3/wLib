// SPDX-License-Identifier: GPL-3.0-or-later
import { compareBySeries } from "./series.ts";
import type { GameRecord, LaunchTarget, LaunchTargetVersionKind } from "../services/api.ts";
import type { CollectionTabKind, FilterCollection, FilterMinRating, SortDir, SortField, ThreadStateFilter } from "./libraryViewState.ts";
import { comparePartNames } from "./gameParts.ts";
import { getPlayStatusMeta, normalizePlayStatus } from "./playStatus.ts";
import { ratingSiteName } from "./gameSources.ts";
import { automaticTags } from "./threadDetails.ts";
import { compareVersions, hasNewerVersion, normalizeVersion } from "./versionOrder.ts";
import {
  gameOwnership,
  isInstalled,
  isInstalledPath,
  isOwned,
  isOwnershipUnknown,
  isWishlisted,
  OWNERSHIP_LABELS,
  OWNERSHIP_VALUES,
  parseOwnership,
  resolveOwnership,
} from "./ownership.ts";

export { normalizeVersion } from "./versionOrder.ts";
export {
  gameOwnership,
  isInstalled,
  isInstalledPath,
  isOwned,
  isOwnershipUnknown,
  isWishlisted,
  OWNERSHIP_LABELS,
  OWNERSHIP_VALUES,
  parseOwnership,
  resolveOwnership,
} from "./ownership.ts";
export type { GameOwnership, StoredGameOwnership } from "./ownership.ts";

// One shared collator: `localeCompare` with options builds a new one on every
// call, which made sorting a 2000-game library take tens of milliseconds.
// Same order as `a.localeCompare(b, undefined, { numeric: true })`.
const naturalCollator = new Intl.Collator(undefined, { numeric: true });
export const naturalCompare = (a: string, b: string): number => naturalCollator.compare(a, b);

export const LIBRARY_SOURCES = [
  { key: "f95", label: "F95Zone" },
  { key: "lc", label: "LewdCorner" },
  { key: "dlsite", label: "DLsite" },
  { key: "vndb", label: "VNDB" },
  { key: "ryuugames", label: "Ryuugames" },
  { key: "steam", label: "Steam" },
  { key: "itch", label: "itch.io" },
  { key: "animesharing", label: "Anime-Sharing" },
  { key: "none", label: "No site" },
] as const;

/** The source filter's options: sites turned off in Settings are left out
 * unless the filter already uses them, so a saved choice can still be cleared. */
export const librarySourceOptions = (
  sitesOff: readonly string[],
  used: readonly string[] = [],
): (typeof LIBRARY_SOURCES)[number][] =>
  LIBRARY_SOURCES.filter(({ key }) => !sitesOff.includes(key) || used.includes(key));

export const gameSources = (game: Pick<GameRecord, "f95_url" | "lc_url" | "links">): Set<string> => {
  const sources = new Set<string>();
  if (game.f95_url?.trim()) sources.add("f95");
  if (game.lc_url?.trim()) sources.add("lc");
  for (const link of game.links || []) {
    if (LIBRARY_SOURCES.some(({ key }) => key !== "f95" && key !== "lc" && key !== "none" && key === link.source)) {
      sources.add(link.source);
    }
  }
  return sources;
};

export type SourceMatch = "any" | "all";
export type TagMatch = "all" | "any";

export const matchesSourceFilter = (
  game: Pick<GameRecord, "f95_url" | "lc_url" | "links">,
  selected: readonly string[],
  excluded: readonly string[] = [],
  mode: SourceMatch = "any",
): boolean => {
  if (!selected.length && !excluded.length) return true;
  const sources = gameSources(game);
  const matches = (source: string) => source === "none" ? sources.size === 0 : sources.has(source);
  if (excluded.some(matches)) return false;
  if (!selected.length) return true;
  return mode === "all" ? selected.every(matches) : selected.some(matches);
};

// Engine identity is the trimmed value. Keep in step with uniqueEngines in LibraryView.
export const engineFilterKey = (value: unknown): string =>
  typeof value === "string" ? value.trim() : "";

export const matchesEngineFilter = (
  game: Pick<GameRecord, "engine">,
  selected: readonly string[],
  excluded: readonly string[] = [],
): boolean => {
  const engine = engineFilterKey(game.engine);
  // An empty engine never matches an excluded value.
  if (engine && excluded.some((value) => engineFilterKey(value) === engine)) return false;
  return !selected.length || selected.some((value) => engineFilterKey(value) === engine);
};

export type FilterValueState = "neutral" | "include" | "exclude";

export interface FilterValueLists {
  included: string[];
  excluded: string[];
}

const exactFilterKey = (value: string): string => String(value ?? "").trim();

export const filterValueState = (
  included: readonly string[],
  excluded: readonly string[],
  value: string,
  key: (value: string) => string = exactFilterKey,
): FilterValueState => {
  const target = key(value);
  if (included.some((entry) => key(entry) === target)) return "include";
  if (excluded.some((entry) => key(entry) === target)) return "exclude";
  return "neutral";
};

// Moves a value to its next state: neutral -> include -> exclude -> neutral.
// Every spelling with the same key leaves both lists first, so a value is
// never in both lists.
export const cycleFilterValue = (
  included: readonly string[],
  excluded: readonly string[],
  value: string,
  key: (value: string) => string = exactFilterKey,
): FilterValueLists => {
  const state = filterValueState(included, excluded, value, key);
  const target = key(value);
  const nextIncluded = included.filter((entry) => key(entry) !== target);
  const nextExcluded = excluded.filter((entry) => key(entry) !== target);
  if (state === "neutral") nextIncluded.push(value);
  else if (state === "include") nextExcluded.push(value);
  return { included: nextIncluded, excluded: nextExcluded };
};

// Puts a value in one state. Every spelling with the same key leaves both
// lists first, so a value is never in both lists.
export const setFilterValueState = (
  included: readonly string[],
  excluded: readonly string[],
  value: string,
  state: FilterValueState,
  key: (value: string) => string = exactFilterKey,
): FilterValueLists => {
  const target = key(value);
  const nextIncluded = included.filter((entry) => key(entry) !== target);
  const nextExcluded = excluded.filter((entry) => key(entry) !== target);
  if (state === "include") nextIncluded.push(value);
  else if (state === "exclude") nextExcluded.push(value);
  return { included: nextIncluded, excluded: nextExcluded };
};

// A click on a library filter pill: an included value goes back to neutral,
// any other value becomes included.
export const toggleIncludedFilterValue = (
  included: readonly string[],
  excluded: readonly string[],
  value: string,
  key: (value: string) => string = exactFilterKey,
): FilterValueLists =>
  setFilterValueState(
    included,
    excluded,
    value,
    filterValueState(included, excluded, value, key) === "include" ? "neutral" : "include",
    key,
  );

// The pill's exclude button (or Alt+click, or the minus key): an excluded
// value goes back to neutral, any other value becomes excluded.
export const toggleExcludedFilterValue = (
  included: readonly string[],
  excluded: readonly string[],
  value: string,
  key: (value: string) => string = exactFilterKey,
): FilterValueLists =>
  setFilterValueState(
    included,
    excluded,
    value,
    filterValueState(included, excluded, value, key) === "exclude" ? "neutral" : "exclude",
    key,
  );

export const hasAvailableUpdate = (
  game: Pick<GameRecord, "version" | "latest_version"> &
    { update_checks_off?: boolean; skipped_version?: GameRecord["skipped_version"]; play_status?: GameRecord["play_status"] } &
    Partial<Pick<GameRecord, "exe_path">>,
): boolean => {
  if ("exe_path" in game && !isInstalled(game))
    return false;
  if (updatesMuted(game)) return false;
  return hasNewerVersion(game.version, game.latest_version, game.skipped_version);
};

/** Whether a game has the Archived play status (or the former "Abandoned"). */
export const isArchived = (game: { play_status?: GameRecord["play_status"] }): boolean =>
  normalizePlayStatus(game.play_status) === "Archived";

export const updatesMuted = (game: { play_status?: string | undefined; update_checks_off?: boolean }): boolean =>
  !!game.update_checks_off || isArchived(game);

export const isUpdateSkipped = (
  game: Pick<GameRecord, "latest_version"> & { skipped_version?: string | undefined } & Partial<Pick<GameRecord, "exe_path">>,
): boolean => {
  if ("exe_path" in game && !isInstalled(game)) return false;
  const skipped = normalizeVersion(game.skipped_version);
  return !!skipped && skipped === normalizeVersion(game.latest_version);
};

// A version that the user played or finished on another synced computer, where a
// newer one is installed (`synced_version`), is not something new here.
const isSyncedVersion = (game: Pick<GameRecord, "synced_version">, version: string): boolean =>
  !!game.synced_version && normalizeVersion(game.synced_version) === version;

export const hasUnplayedUpdate = (
  game: Pick<GameRecord, "exe_path" | "version" | "last_played_version" | "synced_version">,
): boolean => {
  const installed = normalizeVersion(game.version);
  const played = normalizeVersion(game.last_played_version);
  return isInstalled(game) && !!installed && !!played && installed !== played && !isSyncedVersion(game, played);
};

// The installed version differs from the version the user finished. "Differs",
// not "is newer": free-form version strings can't be ordered reliably.
export const hasNewSinceFinished = (
  game: Pick<GameRecord, "version" | "finished_version" | "synced_version">,
): boolean => {
  const finished = normalizeVersion(game.finished_version);
  return !!finished && finished !== normalizeVersion(game.version) && !isSyncedVersion(game, finished);
};

type ThreadStateGame = Pick<GameRecord, "f95_url" | "lc_url" | "thread_completed" | "thread_onhold" | "thread_abandoned">;

/** Whether a game matches one value of the Thread state filter section. */
export const matchesThreadState = (game: ThreadStateGame, value: ThreadStateFilter): boolean => {
  switch (value) {
    case "finished": return !!game.thread_completed;
    case "onhold": return game.thread_onhold === 1;
    case "abandoned": return game.thread_abandoned === 1;
    // A game with an F95 or LC thread that has none of the three recorded states.
    case "ongoing":
      return !!(game.f95_url?.trim() || game.lc_url?.trim()) &&
        !game.thread_completed && game.thread_onhold !== 1 && game.thread_abandoned !== 1;
  }
};

/** A game matches the section when it matches any checked value; none checked matches all. */
export const matchesThreadStateFilter = (game: ThreadStateGame, values: readonly ThreadStateFilter[]): boolean =>
  !values.length || values.some((value) => matchesThreadState(game, value));

export const gameTags = (game: Pick<GameRecord, "tags">): string[] => [
  ...new Set(
    (typeof game.tags === "string"
      ? game.tags.split(",")
      : Array.isArray(game.tags)
        ? game.tags
        : [])
      .map((tag) => (typeof tag === "string" ? tag.trim() : ""))
      .filter(Boolean),
  ),
];

// Tag identity is case-insensitive and ignores surrounding spaces everywhere
// else in the app (tag colors, search), so the library filter must agree or the
// same tag shows up twice and selecting one hides the other casing.
export const tagFilterKey = (tag: string): string =>
  String(tag ?? "").trim().toLowerCase();

export const NO_TAGS_FILTER = "\u0000none";

export const tagFilterLabel = (tag: string): string =>
  tag === NO_TAGS_FILTER ? "No tags" : tag;

export const countUntaggedGames = (games: readonly Pick<GameRecord, "tags">[]): number =>
  games.reduce((count, game) => count + (gameTags(game).length === 0 ? 1 : 0), 0);

export const hasTagFilter = (values: readonly string[], tag: string): boolean => {
  const key = tagFilterKey(tag);
  return values.some((value) => tagFilterKey(value) === key);
};

export const toggleTagFilter = (
  values: readonly string[],
  tag: string,
  checked: boolean,
): string[] => {
  const key = tagFilterKey(tag);
  const remaining = values.filter((value) => tagFilterKey(value) !== key);
  return checked ? [...remaining, tag] : remaining;
};

type FilterTagFields = Pick<GameRecord, "tags" | "developer" | "language">;

// The game's own tags plus the automatic "Developer:" and "Language:" tags,
// which the filter and search use but the game's tag list never stores.
export const gameFilterTags = (game: FilterTagFields): string[] => {
  const seen = new Set<string>();
  return [...gameTags(game), ...automaticTags(game)].filter((tag) => {
    const key = tagFilterKey(tag);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
};

export const matchesTagFilter = (
  game: FilterTagFields,
  selectedTags: readonly string[],
  excludedTags: readonly string[] = [],
  mode: TagMatch = "all",
): boolean => {
  if (!selectedTags.length && !excludedTags.length) return true;
  const keys = new Set(gameTags(game).map(tagFilterKey));
  if (!keys.size) keys.add(NO_TAGS_FILTER);
  for (const tag of automaticTags(game)) keys.add(tagFilterKey(tag));
  if (excludedTags.some((tag) => keys.has(tagFilterKey(tag)))) return false;
  if (!selectedTags.length) return true;
  return mode === "any"
    ? selectedTags.some((tag) => keys.has(tagFilterKey(tag)))
    : selectedTags.every((tag) => keys.has(tagFilterKey(tag)));
};

export interface TagFilterOption {
  label: string;
  count: number;
}

// One option per logical tag, with the first spelling seen as the label.
export const buildTagFilterOptions = (
  games: readonly FilterTagFields[],
): TagFilterOption[] => {
  const byKey = new Map<string, TagFilterOption>();
  games.forEach((game) => {
    const seenInGame = new Set<string>();
    gameFilterTags(game).forEach((tag) => {
      const key = tagFilterKey(tag);
      // A game carrying both "Sandbox" and "sandbox" is still one game.
      if (seenInGame.has(key)) return;
      seenInGame.add(key);
      const existing = byKey.get(key);
      if (existing) existing.count += 1;
      else byKey.set(key, { label: tag, count: 1 });
    });
  });
  return [...byKey.values()].sort((a, b) =>
    naturalCompare(a.label, b.label),
  );
};

const tagOptionsOfList = new WeakMap<readonly FilterTagFields[], TagFilterOption[]>();
/** The same for a list that nobody changes in place; each visit of the Library asks again. */
export const keptTagFilterOptions = (games: readonly FilterTagFields[]): readonly TagFilterOption[] => {
  let options = tagOptionsOfList.get(games);
  if (!options) tagOptionsOfList.set(games, (options = buildTagFilterOptions(games)));
  return options;
};

const compareTagLabels = (a: string, b: string): number =>
  naturalCompare(a, b);

// The pinned group of the tag list: included tag keys A-Z, then excluded A-Z.
export const pinnedTagKeysFor = (
  included: readonly string[],
  excluded: readonly string[],
): string[] => {
  const seen = new Set<string>();
  const group = (values: readonly string[]): string[] =>
    [...values]
      .sort(compareTagLabels)
      .map(tagFilterKey)
      .filter((key) => {
        if (!key || seen.has(key)) return false;
        seen.add(key);
        return true;
      });
  return [...group(included), ...group(excluded)];
};

export interface OrderedTagOptions {
  pinned: TagFilterOption[];
  rest: TagFilterOption[];
}

// Pinned tags come first in snapshot order and ignore the search. The other
// tags stay A-Z and only show when their name contains the search text.
export const orderTagOptions = (
  options: readonly TagFilterOption[],
  pinnedKeys: readonly string[],
  search: string,
): OrderedTagOptions => {
  const byKey = new Map(options.map((option) => [tagFilterKey(option.label), option]));
  const pinned = pinnedKeys
    .map((key) => byKey.get(key))
    .filter((option): option is TagFilterOption => !!option);
  const pinnedSet = new Set(pinnedKeys);
  const query = search.trim().toLowerCase();
  const rest = options
    .filter((option) => !pinnedSet.has(tagFilterKey(option.label)))
    .filter((option) => !query || option.label.toLowerCase().includes(query))
    .sort((a, b) => compareTagLabels(a.label, b.label));
  return { pinned, rest };
};

const normalizeSearchText = (text: unknown): string =>
  String(text ?? "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase();

export const matchesGameSearch = (game: GameRecord, query: string): boolean => {
  const cleanQuery = normalizeSearchText(query.trim());
  if (!cleanQuery) return true;
  return [
    game.title,
    game.original_title,
    ...(game.aliases ?? []),
    game.developer,
    game.engine,
    ...gameFilterTags(game),
  ].some((value) =>
    normalizeSearchText(value).includes(cleanQuery),
  );
};

export const F95_RATING_PRIOR_MEAN = 3.2;
export const F95_RATING_PRIOR_REVIEWS = 25;

/** Review count: `rating_count`, else the "(N reviews)" part of the rating text; 0 when unknown. */
export const ratingReviewCount = (
  game: Pick<GameRecord, "rating" | "rating_count">,
): number => {
  const count = game.rating_count;
  if (typeof count === "number" && Number.isFinite(count) && count > 0) return count;
  const fromText = Number(
    String(game.rating || "").match(/\((\d[\d,]*)\s+reviews?\)/i)?.[1]?.replace(/,/g, "") || 0,
  );
  return Number.isFinite(fromText) && fromText > 0 ? fromText : 0;
};

/** Bayesian weighted rating: (v * R + m * C) / (v + m), or null without a valid rating and positive count. */
export const weightedRating = (
  game: Pick<GameRecord, "rating" | "rating_count">,
): number | null => {
  const count = ratingReviewCount(game);
  if (count <= 0) return null;
  const match = String(game.rating || "").match(/-?\d+(?:\.\d+)?/);
  if (!match) return null;
  const rating = parseFloat(match[0]);
  if (!Number.isFinite(rating) || rating <= 0 || rating > 5) return null;
  return (
    (count * rating + F95_RATING_PRIOR_REVIEWS * F95_RATING_PRIOR_MEAN) /
    (count + F95_RATING_PRIOR_REVIEWS)
  );
};

/** Hides games below the chosen minimum weighted rating or with no weighted rating. */
export const matchesMinRatingFilter = (
  game: Pick<GameRecord, "rating" | "rating_count">,
  minRating: FilterMinRating,
): boolean => {
  if (!minRating) return true;
  const threshold = Number(minRating);
  if (!Number.isFinite(threshold)) return true;
  const score = weightedRating(game);
  return score !== null && score >= threshold;
};

export const recentActivityTime = (game: GameRecord): number => {
  const threadTime = game.latest_site === "f95" ? game.f95_latest_at
    : game.latest_site === "lc" ? game.lc_latest_at : undefined;
  let latest = 0;
  for (const value of [game.date_added, game.last_played, game.last_installed_at, threadTime]) {
    const time = Date.parse(value || "");
    if (time && (!latest || time > latest)) latest = time;
  }
  return latest;
};

export const compareLibraryGames = (
  a: GameRecord,
  b: GameRecord,
  field: SortField,
  direction: SortDir,
): number => {
  if (field === "series") {
    // Games in no series come last in both directions (design decision 2).
    return compareBySeries(a, b, direction) || (Number(a.id) || 0) - (Number(b.id) || 0);
  }
  const value = (game: GameRecord): string | number => {
    switch (field) {
      case "own_rating":
        return (
          ((Number(game.rating_graphics) || 0) +
            (Number(game.rating_story) || 0) +
            (Number(game.rating_fappability) || 0) +
            (Number(game.rating_gameplay) || 0)) /
          4
        );
      case "rating":
        return (
          parseFloat(String(game.rating || "").match(/[\d.]+/)?.[0] || "0") || 0
        );
      case "weighted_rating":
        return weightedRating(game) ?? 0;
      case "playtime_seconds":
        return Number(game.playtime_seconds) || 0;
      case "last_played":
      case "date_added":
        return Date.parse(game[field] || "") || 0;
      case "recent_activity":
        return recentActivityTime(game);
      case "play_status":
        // The name on screen, so "A to Z" is true for the user.
        return getPlayStatusMeta(game.play_status, game.status).label.toLowerCase();
      case "version":
        // "v0.9" and "0.9" are the same version. Sorting raw strings would put
        // every "v"-prefixed version on one side of the list regardless of the
        // number, so compare the normalized form.
        return normalizeVersion(game.version);
      default:
        return String(game[field] ?? "").trim().toLowerCase();
    }
  };
  const left = value(a),
    right = value(b);
  // Missing values (no date, unrated, never played) sink to the bottom in both directions.
  const leftEmpty = left === "" || left === 0,
    rightEmpty = right === "" || right === 0;
  if (leftEmpty !== rightEmpty) return leftEmpty ? 1 : -1;
  const order =
    typeof left === "string" && typeof right === "string"
      ? naturalCompare(left, right)
      : left < right
        ? -1
        : left > right
          ? 1
          : 0;

  if (order !== 0) {
    return direction === "asc" ? order : -order;
  }

  // Ties fall back to ascending title so the order doesn't depend on load order.
  if (field !== "title") {
    const titleA = String(a.title ?? "").trim().toLowerCase();
    const titleB = String(b.title ?? "").trim().toLowerCase();
    const titleAEmpty = !titleA;
    const titleBEmpty = !titleB;
    if (titleAEmpty !== titleBEmpty) return titleAEmpty ? 1 : -1;
    const titleOrder = naturalCompare(titleA, titleB);
    if (titleOrder !== 0) return titleOrder;
  }

  // Stable sort: fall back to ascending ID so distinct games have a deterministic total order.
  return (Number(a.id) || 0) - (Number(b.id) || 0);
};

export const gameFolder = (path: string): string => {
  const separator = Math.max(path.lastIndexOf("/"), path.lastIndexOf("\\"));
  if (separator < 0) return "";
  return path.slice(0, separator + 1);
};


export function libraryDisplayState(
  gamesLoaded: boolean, loadError: string | null, gameCount: number, filteredCount: number,
): "loading" | "error" | "empty" | "no-results" | "list" {
  if (!gamesLoaded) return loadError ? "error" : "loading";
  if (!gameCount) return "empty";
  return filteredCount ? "list" : "no-results";
}

// Why a library with games shows none, so the no-results state can name the
// cause and offer only the ways out that apply.
export interface LibraryNoResultsInput {
  /** The selected collection tab, "" for All. */
  collection: string;
  /** Whether the selected tab is a manual or smart collection. */
  collectionKind?: CollectionTabKind;
  /** Games in that collection before search and filters. */
  collectionGameCount: number;
  quickFilter: FilterCollection;
  /** Active filters other than the quick filter. */
  otherFilterCount: number;
  search: string;
  /** Games excluded by an active minimum rating filter because they lack rating data. */
  unratedExcludedCount?: number | undefined;
}
export interface LibraryNoResults {
  kind: "collection-empty" | "smart-collection-empty" | "quick-filter-empty" | "no-match";
  title: string;
  detail: string;
}

export function formatUnratedExcludedNote(count: number): string {
  if (count <= 0) return "";
  return count === 1
    ? "1 game has no rating data and is not included."
    : `${count} games have no rating data and are not included.`;
}

const QUICK_FILTER_EMPTY: Record<Exclude<FilterCollection, "All">, { title: string; scoped: string; detail: string }> = {
  Favorites: {
    title: "No favorites yet",
    scoped: "No favorites in",
    detail: "Right-click a game and choose Favorite to add it here.",
  },
  "Update checks off": {
    title: "No games with update checks off",
    scoped: "No games with update checks off in",
    detail: "Right-click a game and choose Stop checking for updates.",
  },
  "Updates available": {
    title: "No updates available",
    scoped: "No updates available in",
    detail: "Every game is on the latest version that wLib knows of.",
  },
  "Unplayed update": {
    title: "No unplayed updates",
    scoped: "No unplayed updates in",
    detail: "A game shows here when you install a new version and have not played it yet.",
  },
  "New since finished": {
    title: "No new versions of finished games",
    scoped: "No new versions of finished games in",
    detail: "A finished game shows here when you install a newer version of it.",
  },
  "Recently played": {
    title: "No games played yet",
    scoped: "No played games in",
    detail: "Games that you start from wLib show here.",
  },
};

const filterCountText = (count: number): string =>
  count === 1 ? "1 filter is on." : `${count} filters are on.`;

export function describeLibraryNoResults(input: LibraryNoResultsInput): LibraryNoResults {
  const typed = input.search.trim();
  // A long query would push the title over several lines.
  const search = typed.length > 48 ? `${typed.slice(0, 47).trimEnd()}…` : typed;
  const scope = input.collection ? ` in “${input.collection}”` : "";
  const unratedNote = formatUnratedExcludedNote(input.unratedExcludedCount ?? 0);
  const withUnrated = (detail: string): string =>
    !unratedNote ? detail : detail ? `${detail} ${unratedNote}` : unratedNote;
  if (input.collection && input.collectionGameCount <= 0) {
    if (input.collectionKind === "smart") {
      return {
        kind: "smart-collection-empty",
        title: `No games match the rules of ${input.collection}`,
        detail: withUnrated("Edit its rules to widen the match, or view all games."),
      };
    }
    return {
      kind: "collection-empty",
      title: `“${input.collection}” has no games yet`,
      detail: "Right-click a game, choose Collections…, then select this collection.",
    };
  }
  if (!search && !input.otherFilterCount && input.quickFilter !== "All") {
    const copy = QUICK_FILTER_EMPTY[input.quickFilter];
    return {
      kind: "quick-filter-empty",
      title: input.collection ? `${copy.scoped} “${input.collection}”` : copy.title,
      detail: copy.detail,
    };
  }
  const filterCount = input.otherFilterCount + (input.quickFilter !== "All" ? 1 : 0);
  if (search) {
    return {
      kind: "no-match",
      title: `No games match “${search}”${scope}`,
      detail: withUnrated(
        filterCount
          ? `${filterCountText(filterCount)} The search only looks in games that pass ${filterCount === 1 ? "it" : "them"}.`
          : "Check the spelling, or search by developer or tag.",
      ),
    };
  }
  return {
    kind: "no-match",
    title: filterCount ? `No games match your filters${scope}` : `No games to show${scope}`,
    detail: withUnrated(filterCount ? `${filterCountText(filterCount)} Remove one above, or clear them all.` : ""),
  };
}

export interface EffectiveLaunchTarget {
  id: string;
  label: string;
  exe_path: string;
  isDefault: boolean;
  isVersion?: boolean;
  version?: string;
  versionKind?: LaunchTargetVersionKind;
  installRoot?: string;
  /** True on the first ordinary target when parts or version targets precede it. */
  separatorBefore?: boolean;
}

export const formatPlaytime = (seconds: number | null | undefined): string => {
  if (!seconds) return "0.0 hrs";
  return (seconds / 3600).toFixed(1) + " hrs";
};

/** One cover rating format: the raw score, its adjusted score when known, and an accessible label. */
export interface CardRating {
  value: string;
  weighted: string | null;
  /** Short name of the site that gave the rating, "" when unknown (the star alone). */
  site: string;
  label: string;
  title: string;
}

export const formatCardRating = (
  game: Pick<GameRecord, "rating" | "rating_count" | "rating_site">,
): CardRating | null => {
  const text = String(game.rating || "");
  const match = text.match(/\d+(?:\.\d+)?/);
  if (!match) return null;
  const score = parseFloat(match[0]);
  if (!Number.isFinite(score) || score <= 0 || score > 5) return null;
  const counted = ratingReviewCount(game);
  const value = score.toFixed(1);
  const weightedScore = weightedRating(game);
  const weighted = weightedScore !== null ? weightedScore.toFixed(2) : null;
  const reviews = counted > 0 ? ` from ${counted} ${counted === 1 ? "review" : "reviews"}` : "";
  const adjustedNote = weighted !== null
    ? ` (adjusted ${weighted})`
    : " (no review count for rating filter)";
  const site = ratingSiteName(game.rating_site);
  const label = `${site ? `${site} rating` : "Rating"} ${value}`;
  return { value, weighted, site, label, title: `${label} out of 5${reviews}${adjustedNote}` };
};

/** The Library heading line, for example "25 games · 4 updates". */
export const formatLibrarySummary = (gameCount: number, updateCount: number): string => {
  if (gameCount <= 0) return "";
  const games = `${gameCount} ${gameCount === 1 ? "game" : "games"}`;
  if (updateCount <= 0) return games;
  return `${games} · ${updateCount} ${updateCount === 1 ? "update" : "updates"}`;
};

export const formatLastPlayed = (value?: string | null): string => {
  const date = new Date(value || "");
  return Number.isNaN(date.getTime()) ? "Never" : date.toLocaleDateString();
};

export const getGamePlayStatusMeta = (game: Pick<GameRecord, "play_status" | "status">) =>
  getPlayStatusMeta(game.play_status, game.status);

const sortLaunchTargets = (targets: readonly LaunchTarget[]): LaunchTarget[] =>
  [...targets].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id);

export const isVersionLaunchTarget = (
  target: Pick<LaunchTarget, "version_kind"> | null | undefined,
): boolean => Boolean(target?.version_kind?.trim());

/** A season, episode or chapter of the game, installed beside the default target. */
export const isPartLaunchTarget = (
  target: Pick<LaunchTarget, "version_kind"> | null | undefined,
): boolean => target?.version_kind === "part";

/** The game holds several parts, so its default target is a part too. */
export const hasPartTargets = (game: Partial<Pick<GameRecord, "launch_targets">> | null | undefined): boolean =>
  (game?.launch_targets ?? []).some(isPartLaunchTarget);

export const formatVersionTargetLabel = (version: string | null | undefined): string => {
  const text = String(version ?? "").trim();
  if (!text) return "Previous version";
  if (/^v(?=\d)/i.test(text)) return `v${text.slice(1)}`;
  return `v${text}`;
};

export const launchTargetDisplayLabel = (
  target: Pick<LaunchTarget, "label" | "version" | "version_kind">,
): string => {
  const label = target.label?.trim();
  if (label) return label;
  return isVersionLaunchTarget(target) ? formatVersionTargetLabel(target.version) : "";
};

/** The version beside the name of a part; "" when it has none or the name already says it. */
export const partVersionText = (name: string, version: string | null | undefined): string => {
  const text = version?.trim() ?? "";
  if (!text || text.toLowerCase() === name.trim().toLowerCase()) return "";
  return /^\d/.test(text) ? `v${text}` : text;
};

/** The version beside the name of a kept or added version; "" when the name already says it. */
export const launchTargetVersionBadge = (
  target: Pick<LaunchTarget, "label" | "version" | "version_kind">,
): string => {
  if (!isVersionLaunchTarget(target)) return "";
  // A part can have a version such as "S3 v0.19", which gets no "v"; with none, its name says enough.
  if (isPartLaunchTarget(target)) return partVersionText(target.label, target.version);
  const plain = (text: string) => text.trim().replace(/^v(?=\d)/i, "").toLowerCase();
  const name = plain(launchTargetDisplayLabel(target));
  const version = target.version?.trim() ? formatVersionTargetLabel(target.version) : "Version";
  return name === plain(version) || name === "previous version" ? "" : version;
};

/**
 * What "Remove from list" does. It only forgets the entry
 * (`delete_game_launch_target()`), for a version as for any launch target.
 */
export const forgetTargetText = (
  target: Pick<LaunchTarget, "label" | "exe_path" | "version" | "version_kind" | "install_root">,
  { fileFound, canUninstall }: { fileFound: boolean; canUninstall: boolean },
): { title: string; message: string } => {
  const isVersion = isVersionLaunchTarget(target);
  const noun = isPartLaunchTarget(target) ? "part" : isVersion ? "version" : "launch target";
  const folder = fileFound ? (isVersion && target.install_root?.trim()) || gameFolder(target.exe_path) : "";
  return {
    title: `Remove "${launchTargetDisplayLabel(target)}" from the list?`,
    message: [
      `wLib forgets this ${noun}. It deletes no files${folder ? `: they stay in ${folder}` : "."}`,
      canUninstall ? `To delete the files too, choose "Uninstall this ${noun}…" instead.` : "",
    ].filter(Boolean).join("\n\n"),
  };
};

const createdTimestamp = (target: Pick<LaunchTarget, "created_at">): number => {
  const parsed = Date.parse(target.created_at || "");
  return Number.isFinite(parsed) ? parsed : 0;
};

const compareCreatedDesc = (a: LaunchTarget, b: LaunchTarget): number =>
  createdTimestamp(b) - createdTimestamp(a) || b.id - a.id;

export const sortVersionLaunchTargets = (targets: readonly LaunchTarget[]): LaunchTarget[] => {
  const list = [...targets];
  if (list.length <= 1) return list;
  const allHaveOrder =
    list.every((target) => Boolean(normalizeVersion(target.version))) &&
    list.every((left, i) =>
      list.slice(i + 1).every((right) => compareVersions(left.version, right.version) !== null),
    );
  if (!allHaveOrder) {
    return list.sort(compareCreatedDesc);
  }
  return list.sort(
    (a, b) => (compareVersions(b.version, a.version) ?? 0) || compareCreatedDesc(a, b),
  );
};

export const splitLaunchTargets = (
  targets: readonly LaunchTarget[] | null | undefined,
): { parts: LaunchTarget[]; versions: LaunchTarget[]; ordinary: LaunchTarget[] } => {
  const parts: LaunchTarget[] = [];
  const versions: LaunchTarget[] = [];
  const ordinary: LaunchTarget[] = [];
  for (const target of targets ?? []) {
    if (isPartLaunchTarget(target)) parts.push(target);
    else if (isVersionLaunchTarget(target)) versions.push(target);
    else ordinary.push(target);
  }
  return {
    parts: parts.sort((a, b) => comparePartNames(a.label, b.label) || a.id - b.id),
    versions: sortVersionLaunchTargets(versions),
    ordinary: sortLaunchTargets(ordinary),
  };
};

export const getOrdinaryLaunchTargets = (
  targets: readonly LaunchTarget[] | null | undefined,
): LaunchTarget[] => splitLaunchTargets(targets).ordinary;

/** The additional targets that an update can replace: parts and ordinary targets, never versions. */
export const getUpdatableLaunchTargets = (
  targets: readonly LaunchTarget[] | null | undefined,
): LaunchTarget[] => {
  const { parts, ordinary } = splitLaunchTargets(targets);
  return [...parts, ...ordinary];
};

/** Name of the canonical default launch target.
 * When unnamed and the game has version targets, shows `v<version> (default)`, else "Default". */
export const defaultTargetLabel = (
  game: Partial<Pick<GameRecord, "default_target_label" | "version" | "default_target_version" | "launch_targets">> | null | undefined,
): string => {
  const custom = game?.default_target_label?.trim();
  if (custom) return custom;
  const hasVersions = (game?.launch_targets ?? []).some(isVersionLaunchTarget);
  const installedVersion = (game?.default_target_version ?? game?.version)?.trim() ?? "";
  if (hasVersions && installedVersion) {
    return `${formatVersionTargetLabel(installedVersion)} (default)`;
  }
  return "Default";
};

export const getEffectiveLaunchTargets = (
  game: Pick<GameRecord, "id" | "exe_path" | "launch_targets" | "default_target_label"> &
    Partial<Pick<GameRecord, "version" | "default_target_version">>,
): EffectiveLaunchTarget[] => {
  const { parts, versions, ordinary } = splitLaunchTargets(game.launch_targets);
  const installed = [...parts, ...versions];
  return [
    {
      id: `default-${game.id}`,
      label: defaultTargetLabel(game),
      exe_path: game.exe_path,
      isDefault: true,
    },
    ...installed.map((target) => ({
      id: `target-${target.id}`,
      label: launchTargetDisplayLabel(target),
      exe_path: target.exe_path,
      isDefault: false,
      isVersion: true,
      version: target.version ?? "",
      versionKind: target.version_kind ?? "",
      installRoot: target.install_root ?? "",
    })),
    ...ordinary.map((target, index) => ({
      id: `target-${target.id}`,
      label: target.label,
      exe_path: target.exe_path,
      isDefault: false,
      isVersion: false,
      ...(installed.length > 0 && index === 0 ? { separatorBefore: true } : {}),
    })),
  ];
};

export const hasAdditionalLaunchTargets = (
  game: Pick<GameRecord, "exe_path" | "launch_targets">,
  running: boolean,
): boolean => isInstalled(game) && !running && (game.launch_targets || []).length > 0;

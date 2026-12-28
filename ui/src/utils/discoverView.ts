// SPDX-License-Identifier: GPL-3.0-or-later
// Discover's view choices: the filters, sort and "Hide library games" (kept on this
// device across restarts), and the search text and scroll position (kept only
// while the app runs). None of this is exported or synced; saved searches are
// (discoverSearches.ts).
import { formatNumber, t, tCountPlain } from "../i18n/index.ts";
import type { DiscoverAdded, DiscoverCard, DiscoverLanguageOption, DiscoverQuery, DiscoverSite, DiscoverSort, DiscoverStatus, DiscoverStatusResponse, DiscoverTagOption } from "../services/api";
import { engineLabel } from "./engines.ts";
import { isRemoteMediaAllowed } from "./networkPolicy.ts";
import {
  filterValueState,
  toggleExcludedFilterValue,
  toggleIncludedFilterValue,
  type FilterValueState,
  type TagMatch,
} from "./libraryGames.ts";

export const DISCOVER_VIEW_STORAGE_KEY = "discover.view";
export const DISCOVER_VIEW_VERSION = 1;
export const DISCOVER_PAGE_SIZE = 120;

export const DISCOVER_SITES: { key: DiscoverSite; label: string }[] = [
  { key: "f95", label: "F95Zone" },
  { key: "lc", label: "LewdCorner" },
  { key: "dlsite", label: "DLsite" },
  { key: "vndb", label: "VNDB" },
  { key: "ryuugames", label: "Ryuugames" },
  { key: "steam", label: "Steam" },
  { key: "itch", label: "itch.io" },
  { key: "animesharing", label: "Anime-Sharing" },
];
export const DISCOVER_STATUSES: { key: DiscoverStatus; label: string }[] = [
  { key: "ongoing", label: t("common.thread_state.ongoing") },
  { key: "completed", label: t("common.thread_state.completed") },
  { key: "onhold", label: t("common.thread_state.on_hold") },
  { key: "abandoned", label: t("common.thread_state.abandoned") },
];
export const DISCOVER_SORTS: { key: DiscoverSort; label: string }[] = [
  { key: "updated", label: t("discover.sort.latest_update") },
  { key: "rating", label: t("discover.sort.highest_rated") },
  { key: "released", label: t("discover.sort.latest_release") },
  { key: "added", label: t("discover.sort.recently_added") },
  { key: "title", label: t("discover.sort.title") },
  { key: "for_you", label: t("discover.sort.for_you") },
];
/** The toolbar button and its chip. It hides installed and wishlisted library games. */
export const HIDE_LIBRARY_LABEL = t("discover.filter.hide_library_games");
/** The toolbar button and its chip: games added since the user last marked all as seen. */
export const NEW_GAMES_LABEL = t("discover.filter.new_games");
export const DISCOVER_RATING_STEPS = ["", "3.5", "4.0", "4.5"] as const;
export type DiscoverRatingStep = (typeof DISCOVER_RATING_STEPS)[number];

/** The languages of the filter, as they are saved: the same names as `LANGUAGES` in core/discover_languages.py. */
export const DISCOVER_LANGUAGES = [ // i18n-ignore: values of the filter; discoverLanguageLabel() has the texts
  "Arabic", "Basque", "Belarusian", "Bosnian", "Bulgarian", "Catalan", "Chinese", "Croatian", "Czech", "Danish", "Dutch",
  "English", "Esperanto", "Estonian", "Filipino", "Finnish", "French", "Galician", "German", "Greek", "Hebrew", "Hindi",
  "Hungarian", "Indonesian", "Irish", "Italian", "Japanese", "Kazakh", "Korean", "Latvian", "Lithuanian", "Macedonian", "Malay",
  "Norwegian", "Persian", "Polish", "Portuguese", "Romanian", "Russian", "Serbian", "Slovak", "Slovenian", "Spanish", "Swedish",
  "Tamil", "Thai", "Turkish", "Ukrainian", "Urdu", "Vietnamese",
] as const;
type DiscoverLanguage = (typeof DISCOVER_LANGUAGES)[number];
const isDiscoverLanguage = (name: string): name is DiscoverLanguage => (DISCOVER_LANGUAGES as readonly string[]).includes(name);
/** The name of a language in the language of the page; a name wLib does not know stays as it is. */
export const discoverLanguageLabel = (name: string): string =>
  isDiscoverLanguage(name) ? t(`discover.language.${name.toLowerCase() as Lowercase<DiscoverLanguage>}`) : name;
export const UNKNOWN_LANGUAGE_LABEL = t("discover.filter.include_unknown_language");

/** The filter pane's sections, in pane order. Each one folds on its heading. */
export const DISCOVER_FILTER_SECTIONS = ["sources", "status", "rating", "engines", "languages", "tags"] as const;
export type DiscoverFilterSection = (typeof DISCOVER_FILTER_SECTIONS)[number];
/** Open (true) or folded (false) per section. */
export type DiscoverSections = Record<DiscoverFilterSection, boolean>;

/** Tags shown before "Show all". */
export const DISCOVER_TAG_PREVIEW = 12;
/** Languages shown before "Show all". */
export const DISCOVER_LANGUAGE_PREVIEW = 8;

export interface DiscoverViewState {
  includeSites: DiscoverSite[];
  excludeSites: DiscoverSite[];
  /** Tag names as the filter list shows them. */
  includeTags: string[];
  excludeTags: string[];
  tagMatch: TagMatch;
  statuses: DiscoverStatus[];
  includeEngines: string[];
  /** Names of DISCOVER_LANGUAGES. */
  includeLanguages: string[];
  /** Also games without a known language. It does nothing without a picked language. */
  unknownLanguage: boolean;
  /** Whole developer names. Set by a link of a game; the pane has no section for them. */
  includeDevelopers: string[];
  minRating: DiscoverRatingStep;
  newOnly: boolean;
  hideLibrary: boolean;
  sort: DiscoverSort;
  filtersOpen: boolean;
  sections: DiscoverSections;
}

const defaultSections = (): DiscoverSections => ({ sources: true, status: true, rating: true, engines: true, languages: true, tags: true });

export const defaultDiscoverView = (): DiscoverViewState => ({
  includeSites: [],
  excludeSites: [],
  includeTags: [],
  excludeTags: [],
  tagMatch: "all",
  statuses: [],
  includeEngines: [],
  includeLanguages: [],
  unknownLanguage: false,
  includeDevelopers: [],
  minRating: "",
  newOnly: false,
  hideLibrary: false,
  sort: "updated",
  filtersOpen: true,
  sections: defaultSections(),
});

const SITE_KEYS = new Set<string>(DISCOVER_SITES.map((site) => site.key));
const STATUS_KEYS = new Set<string>(DISCOVER_STATUSES.map((status) => status.key));
const LANGUAGE_NAMES = new Set<string>(DISCOVER_LANGUAGES);
const SORT_KEYS = new Set<string>(DISCOVER_SORTS.map((sort) => sort.key));

const strings = (value: unknown, allowed?: Set<string>, limit = 200): string[] => {
  if (!Array.isArray(value)) return [];
  const found: string[] = [];
  for (const item of value) {
    if (typeof item !== "string") continue;
    const text = item.trim();
    if (!text || text.length > 200 || found.includes(text) || (allowed && !allowed.has(text))) continue;
    found.push(text);
    if (found.length >= limit) break;
  }
  return found;
};

/** The filters and sort, without the layout of the filter pane. */
export type DiscoverFilterState = Omit<DiscoverViewState, "filtersOpen" | "sections">;

/** The filters and sort this version knows, from any stored object. */
export const normalizeDiscoverFilters = (raw: Record<string, unknown>): DiscoverFilterState => {
  const includeSites = strings(raw.includeSites, SITE_KEYS) as DiscoverSite[];
  const includeTags = strings(raw.includeTags);
  return {
    includeSites,
    excludeSites: (strings(raw.excludeSites, SITE_KEYS) as DiscoverSite[]).filter((site) => !includeSites.includes(site)),
    includeTags,
    excludeTags: strings(raw.excludeTags).filter((tag) => !includeTags.includes(tag)),
    tagMatch: raw.tagMatch === "any" ? "any" : "all",
    statuses: strings(raw.statuses, STATUS_KEYS) as DiscoverStatus[],
    includeEngines: strings(raw.includeEngines),
    includeLanguages: strings(raw.includeLanguages, LANGUAGE_NAMES),
    unknownLanguage: raw.unknownLanguage === true,
    includeDevelopers: strings(raw.includeDevelopers),
    minRating: (DISCOVER_RATING_STEPS as readonly string[]).includes(String(raw.minRating))
      ? (String(raw.minRating) as DiscoverRatingStep)
      : "",
    // Missing in views and saved searches of older versions: off.
    newOnly: raw.newOnly === true,
    hideLibrary: raw.hideLibrary === true,
    sort: typeof raw.sort === "string" && SORT_KEYS.has(raw.sort) ? (raw.sort as DiscoverSort) : "updated",
  };
};

/** A view state from stored JSON; anything unknown falls back to the default. */
export const normalizeDiscoverView = (value: unknown): DiscoverViewState => {
  if (typeof value !== "object" || value === null) return defaultDiscoverView();
  const raw = value as Record<string, unknown>;
  if (raw.version !== DISCOVER_VIEW_VERSION) return defaultDiscoverView();
  return {
    ...normalizeDiscoverFilters(raw),
    filtersOpen: raw.filtersOpen !== false,
    sections: normalizeSections(raw.sections),
  };
};

const normalizeSections = (value: unknown): DiscoverSections => {
  const sections = defaultSections();
  if (typeof value !== "object" || value === null) return sections;
  const raw = value as Record<string, unknown>;
  for (const key of DISCOVER_FILTER_SECTIONS) if (typeof raw[key] === "boolean") sections[key] = raw[key];
  return sections;
};

export const toggleDiscoverSection = (state: DiscoverViewState, section: DiscoverFilterSection): DiscoverViewState => ({
  ...state,
  sections: { ...state.sections, [section]: !state.sections[section] },
});

/**
 * How many filters each pane section has on, so a folded section still shows
 * that it filters. "New games" and "Hide library games" are toolbar buttons,
 * not sections.
 */
export const discoverSectionCounts = (state: DiscoverViewState): Record<DiscoverFilterSection, number> => ({
  sources: state.includeSites.length + state.excludeSites.length,
  status: state.statuses.length,
  rating: state.minRating ? 1 : 0,
  engines: state.includeEngines.length,
  languages: state.includeLanguages.length,
  tags: state.includeTags.length + state.excludeTags.length,
});

/**
 * The tag pills to show. Chosen (included or excluded) tags come first, then
 * by game count. Without search text and without "Show all", the list is the
 * top DISCOVER_TAG_PREVIEW tags by count plus every chosen tag, so a chosen
 * tag never hides. Search text searches every tag and shows every match.
 * `total` is the number of tags that "Show all" shows; `foldable` is true
 * when the list is longer than the preview (no search text), so the
 * "Show all" / "Show fewer" button applies. `hiddenTags` holds the keys of the
 * tags on the Hidden list: they show only for a search or "Show all".
 */
export const discoverTagList = (
  tags: readonly DiscoverTagOption[],
  state: DiscoverViewState,
  search: string,
  showAll: boolean,
  hiddenTags: ReadonlySet<string> = new Set(),
  preview = DISCOVER_TAG_PREVIEW,
): { shown: DiscoverTagOption[]; total: number; foldable: boolean } => {
  const text = search.trim().toLowerCase();
  const chosen = (name: string) => tagState(state, name) !== "neutral";
  const matching = tags.filter((tag) => !text || tag.name.toLowerCase().includes(text));
  const byCount = matching.slice().sort((a, b) => b.count - a.count || a.name.localeCompare(b.name));
  const open = byCount.filter((tag) => !hiddenTags.has(discoverTagKey(tag.name)));
  const foldable = !text && (byCount.length > preview || open.length < byCount.length);
  const top = new Set(open.slice(0, preview));
  const kept = foldable && !showAll ? open.filter((tag) => top.has(tag) || chosen(tag.name)) : byCount;
  const shown = kept.slice().sort((a, b) => Number(chosen(b.name)) - Number(chosen(a.name)));
  return { shown, total: matching.length, foldable };
};

/**
 * The language pills to show: the picked ones first, then by game count.
 * Without "Show all", the top DISCOVER_LANGUAGE_PREVIEW and every picked one.
 * `foldable` is true when there are more than the preview.
 */
export const discoverLanguageList = (
  languages: readonly DiscoverLanguageOption[],
  state: DiscoverViewState,
  showAll: boolean,
  preview = DISCOVER_LANGUAGE_PREVIEW,
): { shown: DiscoverLanguageOption[]; total: number; foldable: boolean } => {
  const picked = (language: DiscoverLanguageOption) => state.includeLanguages.includes(language.name);
  const byCount = languages.slice().sort((a, b) => b.count - a.count || a.name.localeCompare(b.name));
  const kept = showAll ? byCount : byCount.filter((language, index) => index < preview || picked(language));
  return {
    shown: kept.slice().sort((a, b) => Number(picked(b)) - Number(picked(a))),
    total: languages.length,
    foldable: languages.length > preview,
  };
};

export const readDiscoverView = (storage: Storage | undefined = globalThis.localStorage): DiscoverViewState => {
  try {
    const text = storage?.getItem(DISCOVER_VIEW_STORAGE_KEY);
    return normalizeDiscoverView(text ? (JSON.parse(text) as unknown) : null);
  } catch {
    return defaultDiscoverView();
  }
};

export const writeDiscoverView = (state: DiscoverViewState, storage: Storage | undefined = globalThis.localStorage): void => {
  try {
    storage?.setItem(DISCOVER_VIEW_STORAGE_KEY, JSON.stringify({ version: DISCOVER_VIEW_VERSION, ...state }));
  } catch {
    // Private windows or full storage: the choices last for this session only.
  }
};

/**
 * The backend query for a view state, search text and page offset.
 * `showHidden` is not a filter: it lives in the session only.
 */
export const discoverQuery = (state: DiscoverViewState, search: string, offset = 0, showHidden = false): DiscoverQuery => ({
  search: search.trim(),
  include_sites: [...state.includeSites],
  exclude_sites: [...state.excludeSites],
  include_tags: [...state.includeTags],
  exclude_tags: [...state.excludeTags],
  tag_match: state.tagMatch,
  statuses: [...state.statuses],
  engines: [...state.includeEngines],
  languages: [...state.includeLanguages],
  unknown_language: state.unknownLanguage && state.includeLanguages.length > 0,
  developers: [...state.includeDevelopers],
  min_rating: state.minRating ? Number(state.minRating) : null,
  new_only: state.newOnly,
  hide_library: state.hideLibrary,
  show_hidden: showHidden,
  sort: state.sort,
  offset,
  limit: DISCOVER_PAGE_SIZE,
});

/** The number of set filters. The sort and "unknown language" are no filters. */
export const activeDiscoverFilterCount = (state: DiscoverViewState): number =>
  state.includeSites.length + state.excludeSites.length + state.includeTags.length + state.excludeTags.length +
  state.statuses.length + state.includeEngines.length + state.includeLanguages.length + state.includeDevelopers.length + (state.minRating ? 1 : 0) +
  (state.newOnly ? 1 : 0) + (state.hideLibrary ? 1 : 0);

/** The view with every filter cleared; the sort, the pane and its sections stay. */
export const clearDiscoverFilters = (state: DiscoverViewState): DiscoverViewState => ({
  ...defaultDiscoverView(),
  sort: state.sort,
  filtersOpen: state.filtersOpen,
  sections: { ...state.sections },
});

export const siteState = (state: DiscoverViewState, site: DiscoverSite): FilterValueState =>
  filterValueState(state.includeSites, state.excludeSites, site);

/**
 * A click on a site pill: an included site goes back to neutral, any other
 * site becomes included. This is the Library's pill model.
 */
export const includeSite = (state: DiscoverViewState, site: DiscoverSite): DiscoverViewState => {
  const next = toggleIncludedFilterValue(state.includeSites, state.excludeSites, site);
  return { ...state, includeSites: next.included as DiscoverSite[], excludeSites: next.excluded as DiscoverSite[] };
};

/** The pill's "−" button, Alt+click or the minus key: exclude, or stop excluding. */
export const excludeSite = (state: DiscoverViewState, site: DiscoverSite): DiscoverViewState => {
  const next = toggleExcludedFilterValue(state.includeSites, state.excludeSites, site);
  return { ...state, includeSites: next.included as DiscoverSite[], excludeSites: next.excluded as DiscoverSite[] };
};

/** Tags compare without case and punctuation, as the backend's tag keys do. */
export const discoverTagKey = (name: string): string => name.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");

/** One comparison key per developer name, close to the backend's `developer_key`. */
export const developerKey = (name: string): string => {
  const plain = name.normalize("NFKC").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").normalize("NFC");
  return plain.replace(/['’`]/g, "").replace(/[^\p{L}\p{N}]+/gu, " ").trim() || plain.trim();
};

export const tagState = (state: DiscoverViewState, tag: string): FilterValueState =>
  filterValueState(state.includeTags, state.excludeTags, tag, discoverTagKey);

/** The pill of a tag: a tag on the Hidden list (its key in `hiddenTags`) is no filter choice. */
export const tagPillState = (state: DiscoverViewState, tag: string, hiddenTags: ReadonlySet<string>): FilterValueState | "hidden" =>
  hiddenTags.has(discoverTagKey(tag)) ? "hidden" : tagState(state, tag);

export const includeTag = (state: DiscoverViewState, tag: string, hiddenTags: ReadonlySet<string> = new Set()): DiscoverViewState => {
  if (hiddenTags.has(discoverTagKey(tag))) return state;
  const next = toggleIncludedFilterValue(state.includeTags, state.excludeTags, tag, discoverTagKey);
  return { ...state, includeTags: next.included, excludeTags: next.excluded };
};

export const excludeTag = (state: DiscoverViewState, tag: string, hiddenTags: ReadonlySet<string> = new Set()): DiscoverViewState => {
  if (hiddenTags.has(discoverTagKey(tag))) return state;
  const next = toggleExcludedFilterValue(state.includeTags, state.excludeTags, tag, discoverTagKey);
  return { ...state, includeTags: next.included, excludeTags: next.excluded };
};

const toggle = <T>(list: readonly T[], value: T): T[] =>
  list.includes(value) ? list.filter((item) => item !== value) : [...list, value];

export const toggleStatus = (state: DiscoverViewState, status: DiscoverStatus): DiscoverViewState => ({
  ...state,
  statuses: toggle(state.statuses, status),
});

export const toggleEngine = (state: DiscoverViewState, engine: string): DiscoverViewState => ({
  ...state,
  includeEngines: toggle(state.includeEngines, engine),
});

export const toggleLanguage = (state: DiscoverViewState, language: string): DiscoverViewState => ({
  ...state,
  includeLanguages: toggle(state.includeLanguages, language),
});

export type DiscoverFilterKind = "site" | "status" | "rating" | "engine" | "language" | "developer" | "tag" | "newOnly" | "hideLibrary";

/** One active filter as the chip row and the no-results text show it. */
export interface DiscoverFilterChip {
  kind: DiscoverFilterKind;
  value: string;
  /** Shown text: the name, or "−name" for an excluded value. */
  label: string;
  /** Name of the chip's remove button for screen readers. */
  removeLabel: string;
  excluded: boolean;
  key: string;
}

const SITE_LABELS = Object.fromEntries(DISCOVER_SITES.map((site) => [site.key, site.label])) as Record<DiscoverSite, string>;
const STATUS_LABELS = Object.fromEntries(DISCOVER_STATUSES.map((status) => [status.key, status.label])) as Record<DiscoverStatus, string>;

/**
 * Every active filter, one chip each, in the order of the filter pane. The
 * number of chips is the same as activeDiscoverFilterCount.
 */
export const discoverFilterChips = (state: DiscoverViewState): DiscoverFilterChip[] => {
  const chips: DiscoverFilterChip[] = [];
  const add = (kind: DiscoverFilterKind, value: string, name: string, what: "source" | "status" | "engine" | "language" | "developer" | "tag" | "", excluded = false) =>
    chips.push({
      kind,
      value,
      label: excluded ? `−${name}` : name,
      removeLabel: excluded && (what === "source" || what === "tag")
        ? t(`discover.chip.remove_excluded.${what}`, { name })
        : what ? t(`discover.chip.remove.${what}`, { name }) : t("discover.chip.remove.other", { name }),
      excluded,
      key: `${kind}:${excluded ? "not:" : ""}${value}`,
    });
  for (const site of state.includeSites) add("site", site, SITE_LABELS[site], "source");
  for (const site of state.excludeSites) add("site", site, SITE_LABELS[site], "source", true);
  for (const status of state.statuses) add("status", status, STATUS_LABELS[status], "status");
  if (state.minRating) add("rating", state.minRating, t("discover.chip.rating", { rating: state.minRating }), "");
  for (const engine of state.includeEngines) add("engine", engine, engineLabel(engine), "engine");
  for (const language of state.includeLanguages) add("language", language, discoverLanguageLabel(language), "language");
  for (const developer of state.includeDevelopers) add("developer", developer, developer, "developer");
  for (const tag of state.includeTags) add("tag", tag, tag, "tag");
  for (const tag of state.excludeTags) add("tag", tag, tag, "tag", true);
  if (state.newOnly) add("newOnly", "", NEW_GAMES_LABEL, "");
  if (state.hideLibrary) add("hideLibrary", "", HIDE_LIBRARY_LABEL, "");
  return chips;
};

/** The view without the filter of one chip. */
export const removeDiscoverFilter = (state: DiscoverViewState, chip: DiscoverFilterChip): DiscoverViewState => {
  switch (chip.kind) {
    case "site":
      return chip.excluded
        ? { ...state, excludeSites: state.excludeSites.filter((site) => site !== chip.value) }
        : { ...state, includeSites: state.includeSites.filter((site) => site !== chip.value) };
    case "tag": {
      const key = discoverTagKey(chip.value);
      return chip.excluded
        ? { ...state, excludeTags: state.excludeTags.filter((tag) => discoverTagKey(tag) !== key) }
        : { ...state, includeTags: state.includeTags.filter((tag) => discoverTagKey(tag) !== key) };
    }
    case "status":
      return { ...state, statuses: state.statuses.filter((status) => status !== chip.value) };
    case "engine":
      return { ...state, includeEngines: state.includeEngines.filter((engine) => engine !== chip.value) };
    case "language":
      return { ...state, includeLanguages: state.includeLanguages.filter((language) => language !== chip.value) };
    case "developer":
      return { ...state, includeDevelopers: state.includeDevelopers.filter((name) => developerKey(name) !== developerKey(chip.value)) };
    case "rating":
      return { ...state, minRating: "" };
    case "newOnly":
      return { ...state, newOnly: false };
    case "hideLibrary":
      return { ...state, hideLibrary: false };
  }
};

/**
 * The no-results text: what is active, so the user sees what to remove. A long
 * search text is cut; more than `limit` filters end with "and N more". It
 * also says how many hidden games match (`hiddenTotal`), and under "For you"
 * that games of the library are left out. "New games" alone has its own text.
 */
export const describeDiscoverNoResults = (
  search: string,
  chips: readonly DiscoverFilterChip[],
  limit = 6,
  hiddenTotal = 0,
  forYou = false,
): { title: string; detail: string } => {
  const typed = search.trim();
  const shown = typed.length > 48 ? `${typed.slice(0, 47).trimEnd()}…` : typed;
  const names = chips.slice(0, limit).map((chip) => chip.label);
  const more = chips.length - names.length;
  const joined = names.join(t("common.list_separator"));
  const list = more > 0 ? t("discover.no_results.list_and_more", { list: joined, number: more }) : joined;
  const filters = chips.length ? tCountPlain("discover.no_results.filters_on", chips.length, { list }) : "";
  const hidden = hiddenTotal > 0
    ? tCountPlain("discover.no_results.hidden", hiddenTotal, { number: formatNumber(hiddenTotal, undefined, "en-US") })
    : "";
  // A search for a game the user has finds nothing under "For you".
  const owned = forYou ? t("discover.no_results.for_you") : "";
  const detail = [hidden, filters].filter(Boolean).join(" ");
  const withOwned = (text: string) => [text, owned].filter(Boolean).join(" ");
  if (shown) {
    return {
      title: t("discover.no_results.search", { search: shown }),
      detail: withOwned(detail || t("discover.no_results.check_the_spelling")),
    };
  }
  if (chips.length === 1 && chips[0]?.kind === "newOnly") {
    const later = t("discover.no_results.new_ones_later");
    return { title: t("discover.no_results.no_new_games"), detail: withOwned([hidden, later].filter(Boolean).join(" ")) };
  }
  return { title: chips.length ? t("discover.no_results.filters") : t("discover.no_results.no_games"), detail: withOwned(detail) };
};

/**
 * Search text, scroll position and loaded results, kept while the app runs so
 * that coming back to Discover shows the same results at the same place.
 */
export interface DiscoverSession {
  /** Discover has opened since wLib started, so the default saved search does not load again. */
  opened: boolean;
  /** The last answer about the catalog, for the first paint of the next visit. */
  status: DiscoverStatusResponse | null;
  search: string;
  /** The name of the saved search that was loaded, or "". */
  activeSearch: string;
  /** "Show hidden": off after each start, and never cleared with the filters. */
  showHidden: boolean;
  scrollTop: number;
  /** The query the results belong to (JSON), so a changed filter loads again. */
  queryKey: string;
  games: DiscoverCard[];
  total: number;
  hiddenTotal: number;
  nextOffset: number | null;
  /** The token of the "For you" order the results are in; "" under another sort. */
  ranking: string;
  /** False when "For you" does not know the user's taste. */
  enough: boolean;
  /** The revision of the taste choices (useDiscoverTaste) the order follows. */
  tasteRevision: number;
  /** The dates of the new games that came with the results. */
  added: DiscoverAdded;
}

export const discoverSession: DiscoverSession = {
  opened: false, status: null, search: "", activeSearch: "", showHidden: false, scrollTop: 0, queryKey: "", games: [], total: 0, hiddenTotal: 0, nextOffset: null,
  ranking: "", enough: true, tasteRevision: 0, added: { since: "", until: "", any: false },
};

/** A stable key for the parts of a query that decide the result list. */
export const discoverQueryKey = (query: DiscoverQuery): string => JSON.stringify({ ...query, offset: 0, limit: 0 });

/** "1 game", "12,345 games". */
export const discoverCountLabel = (total: number): string =>
  tCountPlain("discover.count.games", total, { number: formatNumber(total, undefined, "en-US") });

/** "12 hidden" beside the count, or "" when no hidden game matches. */
export const discoverHiddenLabel = (hiddenTotal: number): string =>
  hiddenTotal > 0 ? t("discover.count.hidden", { number: formatNumber(hiddenTotal, undefined, "en-US") }) : "";

/**
 * The filter drawer's main button: "Show 1 game", "Show 12,345 games". While
 * the count is not known (a search runs or failed) it is "Show games".
 */
export const discoverShowGamesLabel = (total: number, known: boolean): string =>
  known
    ? tCountPlain("discover.filter.show_count", total, { number: formatNumber(total, undefined, "en-US") })
    : t("discover.filter.show_games");

export interface DiscoverResultsInput {
  /** A page request is running. */
  loading: boolean;
  /** The running request loads the first page (a new search or filter). */
  firstPage: boolean;
  /** The last request's error, or "". */
  error: string;
  /** The offset of the page that failed. */
  errorOffset: number;
  /** All matches for the query, from the last good response. */
  total: number;
  /** The cards that are loaded. */
  shown: number;
}

export interface DiscoverResultsView {
  /** What fills the results area. */
  body: "error" | "empty" | "cards";
  /** Error card under the loaded cards: a next page failed. */
  moreError: boolean;
  /** The old cards stay on screen while the first page of a new query loads. */
  refreshing: boolean;
  /** The count line says "Searching…": nothing is on screen yet. */
  searching: boolean;
}

/**
 * Which state the results area shows. A first-page error replaces the cards;
 * a next-page error goes under them, so the loaded cards stay.
 */
export const discoverResultsView = (input: DiscoverResultsInput): DiscoverResultsView => {
  const { loading, firstPage, error, errorOffset, total, shown } = input;
  if (error && (errorOffset === 0 || shown === 0)) {
    return { body: "error", moreError: false, refreshing: false, searching: false };
  }
  if (!loading && total === 0) return { body: "empty", moreError: false, refreshing: false, searching: false };
  return {
    body: "cards",
    moreError: Boolean(error),
    refreshing: loading && firstPage && shown > 0,
    searching: loading && shown === 0,
  };
};

/** Full name of each site a card is on, in the card's site order. */
export const discoverSiteNames = (sites: DiscoverSite[]): string[] => sites.map((site) => SITE_LABELS[site] ?? site);

/**
 * The card's one source cluster: the first site's full name and how many
 * other sites the game is on ("F95Zone +3"). The preview lists every site.
 */
export const discoverSourceSummary = (sites: DiscoverSite[]): { lead: string; more: number } => ({
  lead: sites[0] ? SITE_LABELS[sites[0]] ?? sites[0] : "",
  more: Math.max(0, sites.length - 1),
});

/** "Ongoing", "Completed", "On hold" or "Abandoned"; "" when unknown. */
export const discoverStatusLabel = (status: DiscoverCard["status"]): string => (status ? STATUS_LABELS[status] ?? "" : "");

/** The F95 preview host for an F95 attachment; other URLs stay as they are. */
export const discoverCoverUrl = (url: string): string => {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") return "";
    if (/(^|\.)lewdcorner\.com$/i.test(parsed.hostname)) return "";
    if (parsed.hostname === "attachments.f95zone.to") parsed.hostname = "preview.f95zone.to";
    const address = parsed.toString();
    // Local only, or the cover's site turned off: the card shows the placeholder.
    return isRemoteMediaAllowed(address) ? address : "";
  } catch {
    return "";
  }
};

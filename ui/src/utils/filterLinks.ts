// SPDX-License-Identifier: GPL-3.0-or-later
// Links from a game's tag, developer or engine to the games that share it, in
// the Library or in Discover: the link target, the hand-over to the other page,
// the menu items, the message texts, and which spelling the other page uses.
// The views apply a target themselves (`applyFilterTarget`).
import { t } from "../i18n/index.ts";
import type {
  DiscoverDevelopersResponse,
  DiscoverFiltersResponse,
  DiscoverHiddenList,
  DiscoverStatusResponse,
  GameRecord,
} from "../services/api";
import { clearDiscoverFilters, developerKey, discoverTagKey, type DiscoverViewState } from "./discoverView.ts";
import { engineLabel } from "./engines.ts";
import { emptyFilterSet, type LibraryFilterSet } from "./libraryFilters.ts";
import { engineFilterKey, gameTags, tagFilterKey } from "./libraryGames.ts";
import { DEVELOPER_TAG_PREFIX } from "./threadDetails.ts";

export interface FilterTarget {
  kind: "tag" | "developer" | "engine";
  value: string;
}
export type FilterPage = "library" | "discover";

/** A chosen link: the page it leads to, and the spellings that page uses. */
export interface FilterLink {
  page: FilterPage;
  target: FilterTarget;
  values: string[];
}

// --- Hand-over to the other page ----------------------------------------------------

let pending: FilterLink | null = null;

/** Kept until the other page opens and takes it, once. */
export const handOverFilter = (link: FilterLink): void => { pending = link; };
export const takeFilter = (page: FilterPage): FilterLink | null => {
  if (pending?.page !== page) return null;
  const link = pending;
  pending = null;
  return link;
};
/** The page did not open. */
export const dropFilter = (): void => { pending = null; };

/**
 * Whether a view may move the focus to its games: nothing has it, one of the
 * `cards` has it, or the pressed Undo button that is going away.
 */
export const focusIsFree = (cards: Element | null | undefined): boolean => {
  const active = document.activeElement;
  return !active || active === document.body || !!cards?.contains(active) || active.closest("[data-undo-id]") !== null;
};

// --- Texts ----------------------------------------------------------------------------

export const filterMessage = ({ kind, value }: FilterTarget): string =>
  kind === "tag" ? t("library.filter_link.showing_games_with_the_tag", { value })
    : kind === "developer" ? t("library.filter_link.showing_games", { value })
      : t("library.filter_link.showing_games_made", { value: engineLabel(value) });

/** What a link does, for its tooltip and after its name for screen readers. */
export const filterLinkHint = (kind: FilterTarget["kind"]): string =>
  kind === "tag" ? t("library.filter_link.show_games_with_this_tag")
    : kind === "developer" ? t("library.filter_link.show_games_by_this_developer")
      : t("library.filter_link.show_games_made");
export const filterLinkName = ({ kind, value }: FilterTarget): string =>
  kind === "tag" ? t("library.filter_link.tag_name", { tag: value })
    : kind === "developer" ? t("library.filter_link.developer_name", { name: value })
      : t("library.filter_link.engine_name", { engine: engineLabel(value) });

// --- Menu -------------------------------------------------------------------------------

/** Whether a page has games for a target; `values` are its spellings there. */
export type FilterLookup =
  | { state: "found"; values: string[] }
  | { state: "loading" | "missing" | "hidden" | "unavailable" };

const DISCOVER_LABELS: Record<FilterLookup["state"], string> = {
  found: t("library.filter_link.search_in_discover"),
  loading: t("library.filter_link.search_in_discover"),
  missing: t("library.filter_link.not_in_discover"),
  hidden: t("library.filter_link.hidden_in_discover"),
  unavailable: t("library.filter_link.discover_is_not_available"),
};

export type FilterLinkAction = "show-library" | "search-discover";
export const filterLinkItems = (
  library: FilterLookup,
  discover: FilterLookup,
): { id: FilterLinkAction; label: string; disabled: boolean }[] => [
  { id: "show-library", label: library.state === "found" ? t("library.filter_link.show_in_library") : t("library.filter_link.not_in_your_library"), disabled: library.state !== "found" },
  { id: "search-discover", label: DISCOVER_LABELS[discover.state], disabled: discover.state !== "found" },
];

// --- The Library --------------------------------------------------------------------------

/** The spellings of a value in the library; the Library's own filters compare more strictly. */
export const lookupInLibrary = (
  { kind, value }: FilterTarget,
  games: readonly Pick<GameRecord, "tags" | "developer" | "engine">[],
): FilterLookup => {
  const keyOf = kind === "tag" ? discoverTagKey : kind === "developer" ? developerKey : (text: string) => text.trim().toLowerCase();
  // Engines that differ only in case are two filter values, tags and developers are one.
  const spelling = kind === "engine" ? engineFilterKey : tagFilterKey;
  const key = keyOf(value);
  const found = new Map<string, string>();
  if (key) {
    for (const game of games) {
      const names = kind === "tag" ? gameTags(game) : [String((kind === "developer" ? game.developer : game.engine) ?? "").trim()];
      for (const name of names) if (keyOf(name) === key && !found.has(spelling(name))) found.set(spelling(name), name);
    }
  }
  return found.size ? { state: "found", values: [...found.values()] } : { state: "missing" };
};

/** The one filter group of a link. Several spellings match any of them. */
export const libraryFilterSet = (kind: FilterTarget["kind"], values: readonly string[]): LibraryFilterSet => {
  const set = emptyFilterSet();
  if (kind === "engine") return { ...set, filterEngines: [...values] };
  return {
    ...set,
    filterTags: values.map((value) => (kind === "developer" ? DEVELOPER_TAG_PREFIX + value : value)),
    filterTagMatch: values.length > 1 ? "any" : set.filterTagMatch,
  };
};

// --- Discover -------------------------------------------------------------------------------

/** The view with a link's value as its only filter. */
export const discoverFilterView = (view: DiscoverViewState, kind: FilterTarget["kind"], values: readonly string[]): DiscoverViewState => {
  const cleared = clearDiscoverFilters(view);
  if (kind === "tag") return { ...cleared, includeTags: [...values] };
  if (kind === "developer") return { ...cleared, includeDevelopers: [...values] };
  return { ...cleared, includeEngines: [...values] };
};

export interface DiscoverLists {
  status: () => Promise<DiscoverStatusResponse>;
  filters: () => Promise<DiscoverFiltersResponse>;
  developers: (name: string) => Promise<DiscoverDevelopersResponse>;
  /** The current Hidden list, read again when needed. */
  hidden: () => Promise<DiscoverHiddenList>;
}

/**
 * Looks a value up in Discover's lists. The tag and engine lists stay until
 * `clear()` or until another catalog is installed.
 */
export const createDiscoverLookup = (lists: DiscoverLists) => {
  let cached: { builtAt: string; answer: Promise<DiscoverFiltersResponse> } | null = null;
  const filters = (builtAt: string): Promise<DiscoverFiltersResponse> => {
    if (cached?.builtAt === builtAt) return cached.answer;
    const entry = { builtAt, answer: lists.filters() };
    cached = entry;
    // A failed answer is not kept.
    const forget = () => { if (cached === entry) cached = null; };
    entry.answer.then((result) => { if (!result.success) forget(); }, forget);
    return entry.answer;
  };

  const find = async ({ kind, value }: FilterTarget): Promise<FilterLookup> => {
    const key = kind === "tag" ? discoverTagKey(value) : kind === "developer" ? developerKey(value) : value.trim().toLowerCase();
    const status = await lists.status();
    if (!status.ready) return { state: "unavailable" };
    if (!key) return { state: "missing" };
    if (kind !== "engine") {
      const hidden = await lists.hidden();
      const names = kind === "tag" ? hidden.tags.map(discoverTagKey) : hidden.developers.map(developerKey);
      if (names.includes(key)) return { state: "hidden" };
    }
    let name: string | undefined;
    if (kind === "developer") {
      const answer = await lists.developers(value);
      if (!answer.success) return { state: "unavailable" };
      name = answer.developers?.find((item) => developerKey(item.name) === key)?.name;
    } else {
      const answer = await filters(String(status.built_at ?? ""));
      if (!answer.success) return { state: "unavailable" };
      name = kind === "tag"
        ? answer.tags?.find((item) => discoverTagKey(item.name) === key)?.name
        : answer.engines?.find((item) => item.name.trim().toLowerCase() === key)?.name;
    }
    return name === undefined ? { state: "missing" } : { state: "found", values: [name] };
  };

  return {
    lookup: (target: FilterTarget): Promise<FilterLookup> => find(target).catch(() => ({ state: "unavailable" as const })),
    clear: (): void => { cached = null; },
  };
};

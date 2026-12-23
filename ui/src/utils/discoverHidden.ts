// SPDX-License-Identifier: GPL-3.0-or-later
// The Hidden list of Discover: menu items, message texts, filter clean-up, the
// focus target after a hide, and the rows of the Hidden list window.
import type {
  DiscoverHiddenEntry,
  DiscoverHiddenGame,
  DiscoverHiddenKind,
  DiscoverHiddenList,
  DiscoverHiddenReason,
} from "../services/api";
import { discoverTagKey, type DiscoverViewState } from "./discoverView.ts";

export const EMPTY_HIDDEN_LIST: DiscoverHiddenList = { games: [], developers: [], tags: [] };

/** One comparison key per name, close to the backend's `developer_key`. */
export const developerKey = (name: string): string => {
  const plain = name.normalize("NFKC").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").normalize("NFC");
  return plain.replace(/['’`]/g, "").replace(/[^\p{L}\p{N}]+/gu, " ").trim() || plain.trim();
};

// --- Menu items ------------------------------------------------------------------

export type HideAction = "hide-game" | "hide-developer" | `unhide-${number}`;
export interface HideMenuItem {
  id: HideAction;
  label: string;
}
export interface HideableCard {
  developer: string;
  hidden?: DiscoverHiddenReason[] | undefined;
}

const unhideLabel = (reason: DiscoverHiddenReason, reasons: readonly DiscoverHiddenReason[]): string => {
  if (reason.kind !== "game") return `Unhide ${reason.kind} “${reason.label}”`;
  // Two entries can hold listings of one game that the catalog joined later.
  return reasons.filter((item) => item.kind === "game").length > 1 ? `Unhide game “${reason.label}”` : "Unhide this game";
};

/**
 * The hide items of a game: one "Unhide …" item per entry that hides it, and
 * "Hide …" for the game and its shown developer while no entry of that kind
 * does. `unhide-N` is the index in `card.hidden`.
 */
export const discoverHideItems = (card: HideableCard): HideMenuItem[] => {
  const reasons = card.hidden ?? [];
  const items: HideMenuItem[] = [];
  const unhide = (kind: DiscoverHiddenKind) =>
    reasons.forEach((reason, index) => {
      if (reason.kind === kind) items.push({ id: `unhide-${index}`, label: unhideLabel(reason, reasons) });
    });
  unhide("game");
  if (!items.length) items.push({ id: "hide-game", label: "Hide this game" });
  const shown = developerKey(card.developer);
  unhide("developer");
  if (shown && !reasons.some((reason) => reason.kind === "developer" && developerKey(reason.value) === shown)) {
    items.push({ id: "hide-developer", label: `Hide developer “${card.developer}”` });
  }
  unhide("tag");
  return items;
};

/** The reason of an `unhide-N` item, or undefined for another item. */
export const hiddenReasonOf = (card: HideableCard, id: string): DiscoverHiddenReason | undefined =>
  id.startsWith("unhide-") ? card.hidden?.[Number(id.slice("unhide-".length))] : undefined;

/** "Hidden: this game, developer Studio X, tag netorare" for a dimmed card. */
export const hiddenReasonText = (reasons: readonly DiscoverHiddenReason[]): string => {
  const names = reasons.map((reason) => (reason.kind === "game" ? "this game" : `${reason.kind} ${reason.label}`));
  return [...new Set(names)].join(", ");
};

// --- Messages ---------------------------------------------------------------------

export const hiddenEntryName = (entry: DiscoverHiddenEntry): string => (typeof entry === "string" ? entry : entry.title);
/** What `unhideInDiscover` takes for an entry. */
export const hiddenEntryValue = (entry: DiscoverHiddenEntry): string => (typeof entry === "string" ? entry : entry.ids[0] ?? "");

const named = (kind: DiscoverHiddenKind, name: string): string =>
  kind === "game" ? name : `${kind === "developer" ? "Developer" : "Tag"} “${name}”`;
export const gamesText = (count: number): string => `${count.toLocaleString("en-US")} ${count === 1 ? "game" : "games"}`;

/** After a hide: the entry, and for a developer or tag how many games it matches. */
export const hideMessage = (kind: DiscoverHiddenKind, entry: DiscoverHiddenEntry, matched: number, added = true): string => {
  const name = named(kind, hiddenEntryName(entry));
  if (!added) return `${name} is already on the Hidden list.`;
  return kind === "game" ? `${name} is hidden in Discover.` : `${name} is hidden in Discover (${gamesText(matched)}).`;
};
export const unhideMessage = (kind: DiscoverHiddenKind, entry: DiscoverHiddenEntry): string =>
  `${named(kind, hiddenEntryName(entry))} is no longer on the Hidden list.`;

// --- Filters ------------------------------------------------------------------------

export const hiddenTagKeys = (hidden: DiscoverHiddenList): Set<string> => new Set(hidden.tags.map(discoverTagKey));

/** The view without filters on hidden tags; the same object when there is none. */
export const withoutHiddenTags = (view: DiscoverViewState, hidden: DiscoverHiddenList): DiscoverViewState => {
  const keys = hiddenTagKeys(hidden);
  const shown = (tag: string): boolean => !keys.has(discoverTagKey(tag));
  if (!keys.size || (view.includeTags.every(shown) && view.excludeTags.every(shown))) return view;
  return { ...view, includeTags: view.includeTags.filter(shown), excludeTags: view.excludeTags.filter(shown) };
};

// --- Focus --------------------------------------------------------------------------

/**
 * Where focus goes when the focused card left the results: the index of the
 * card that took its place, else the last card, else null (the search field).
 */
export const focusIndexAfterHide = (index: number, count: number): number | null =>
  count > 0 ? Math.min(Math.max(index, 0), count - 1) : null;

// --- The Hidden list window ------------------------------------------------------------

export interface HiddenRow {
  /** Stable while the list changes, so a focused row keeps its element. */
  key: string;
  type: "entry" | "heading" | "result" | "note";
  name: string;
  detail: string;
  entry?: DiscoverHiddenEntry;
  /** A catalog result that is on the list already. */
  hidden?: boolean;
}

export const hiddenEntries = (hidden: DiscoverHiddenList, kind: DiscoverHiddenKind): readonly DiscoverHiddenEntry[] =>
  kind === "game" ? hidden.games : kind === "developer" ? hidden.developers : hidden.tags;

const keyOf = (kind: DiscoverHiddenKind, name: string): string => (kind === "tag" ? discoverTagKey(name) : developerKey(name));

/**
 * The rows of one tab: the entries that match the search, newest first, then
 * for developers and tags the catalog results of that search. `results` is
 * null while they load, "error" when the search failed, and unused without
 * search text. `justHidden` are names hidden from these results: they stay only
 * there, marked, until the search changes, so no row moves under the pointer.
 */
export const hiddenListRows = (
  hidden: DiscoverHiddenList,
  kind: DiscoverHiddenKind,
  search: string,
  results: readonly { name: string; count: number }[] | "error" | null,
  siteNames: (game: DiscoverHiddenGame) => string,
  justHidden: readonly string[] = [],
): HiddenRow[] => {
  const words = developerKey(search).split(" ").filter(Boolean);
  const matches = (name: string): boolean => {
    const text = developerKey(name);
    return words.every((word) => text.includes(word));
  };
  const inResults = new Set(words.length && kind !== "game" ? justHidden.map((name) => keyOf(kind, name)) : []);
  const entries = hiddenEntries(hidden, kind)
    .filter((entry) => matches(hiddenEntryName(entry)) && !(typeof entry === "string" && inResults.has(keyOf(kind, entry))))
    .map((entry): HiddenRow => ({
      key: `entry:${typeof entry === "string" ? keyOf(kind, entry) : entry.ids[0]}`,
      type: "entry",
      name: hiddenEntryName(entry),
      detail: typeof entry === "string" ? "" : siteNames(entry),
      entry,
    }))
    .reverse();
  if (kind === "game" || !words.length) return entries;
  const known = new Set(hiddenEntries(hidden, kind).map((entry) => keyOf(kind, hiddenEntryName(entry))));
  const rows = entries.length
    ? [{ key: "heading:list", type: "heading" as const, name: "On the Hidden list", detail: "" }, ...entries]
    : [];
  rows.push({ key: "heading:catalog", type: "heading", name: "In the catalog", detail: "" });
  if (results === "error" || !results?.length) {
    const note = results === "error" ? "Could not search the catalog. Change the search to try again." : results ? `No ${kind}s found in the catalog` : "Searching…";
    rows.push({ key: "note", type: "note", name: note, detail: "" });
    return rows;
  }
  for (const result of results) {
    const key = keyOf(kind, result.name);
    rows.push({ key: `result:${result.name}`, type: "result", name: result.name, detail: gamesText(result.count), hidden: known.has(key) });
  }
  return rows;
};

/** Catalog tags that match the search text, most games first. */
export const searchTags = (
  tags: readonly { name: string; count: number }[],
  search: string,
  limit = 50,
): { name: string; count: number }[] => {
  const words = developerKey(search).split(" ").filter(Boolean);
  if (!words.length) return [];
  return tags
    .filter((tag) => words.every((word) => developerKey(tag.name).includes(word)))
    .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name))
    .slice(0, limit);
};

/** The rows near the visible part of a list with one row height: `[start, end)`. */
export const listWindow = (scrollTop: number, height: number, row: number, count: number, spare = 6): { start: number; end: number } => {
  if (row <= 0) return { start: 0, end: Math.min(count, 30) };
  const start = Math.max(0, Math.min(Math.floor(scrollTop / row) - spare, count));
  return { start, end: Math.max(start, Math.min(count, Math.ceil((scrollTop + height) / row) + spare)) };
};

// SPDX-License-Identifier: GPL-3.0-or-later
// The "For you" sort of Discover: the reason on a card, the text beside the
// count, and the tag tiles of the "Your taste" window.
import { t } from "../i18n/index.ts";
import type { DiscoverReason, DiscoverTasteChoice, DiscoverTasteChoices, DiscoverTasteTag } from "../services/api";
import { searchTags } from "./discoverHidden.ts";
import { discoverCountLabel, discoverHiddenLabel, discoverTagKey } from "./discoverView.ts";

export const EMPTY_TASTE: DiscoverTasteChoices = { boost: [], ignore: [] };

const capital = (text: string): string => text.charAt(0).toUpperCase() + text.slice(1);

/** "Because you liked X", "By the developer of X" or "Rpg · Pixel art"; "" for no reason. */
export const reasonText = (reason: DiscoverReason | undefined): string => {
  switch (reason?.kind) {
    case "liked":
      return t("discover.reason.liked", { title: reason.title });
    case "played":
      return t("discover.reason.played", { title: reason.title });
    case "developer":
      return t("discover.reason.developer", { title: reason.title });
    case "tags":
      return reason.tags.map(capital).join(" · ");
    default:
      return "";
  }
};

/**
 * "31,204 games · added since 19 Dec 2026 · without your games · 12 hidden".
 * `since` is the text for "New games". Only "For you" always leaves out the user's games.
 */
export const discoverCountText = (total: number, hiddenTotal: number, forYou: boolean, since = ""): string =>
  [discoverCountLabel(total), since, forYou ? t("discover.count.without_your_games") : "", discoverHiddenLabel(hiddenTotal)].filter(Boolean).join(" · ");

export const tasteIsEmpty = (taste: DiscoverTasteChoices): boolean => !taste.boost.length && !taste.ignore.length;

export const tasteChoiceOf = (taste: DiscoverTasteChoices, tag: string): DiscoverTasteChoice => {
  const key = discoverTagKey(tag);
  const has = (names: readonly string[]) => names.some((name) => discoverTagKey(name) === key);
  return has(taste.boost) ? "boost" : has(taste.ignore) ? "ignore" : "normal";
};

/** What a click on Boost or Ignore sets: a second click on the chosen one takes it back. */
export const nextTasteChoice = (now: DiscoverTasteChoice, clicked: "boost" | "ignore"): DiscoverTasteChoice =>
  now === clicked ? "normal" : clicked;

/**
 * The tags of the open window after a change: each keeps its place and gets its
 * new strength, so no tile moves under the pointer. New ones go last.
 */
export const mergeTasteTags = (shown: readonly DiscoverTasteTag[], fresh: readonly DiscoverTasteTag[]): DiscoverTasteTag[] => {
  const strengths = new Map(fresh.map((tag) => [tag.key, tag]));
  const known = new Set(shown.map((tag) => tag.key));
  return [
    ...shown.map((tag) => strengths.get(tag.key) ?? { ...tag, strength: 0 }),
    ...fresh.filter((tag) => !known.has(tag.key)),
  ];
};

export interface TasteTile {
  key: string;
  name: string;
  choice: DiscoverTasteChoice;
  /** 0 to 100, for the bar; null for a found tag that is not one of the strongest. */
  percent: number | null;
  /** "Boosted", "Ignored" or "": the state in words, not by color alone. */
  state: string;
  /** Name of the tile for screen readers: the tag, its state and its strength. */
  label: string;
}

const STATES: Record<DiscoverTasteChoice, string> = { boost: t("discover.taste.boosted"), ignore: t("discover.taste.ignored"), normal: "" };
/** The state inside the name of a tile, for screen readers. */
const SPOKEN_STATES: Record<DiscoverTasteChoice, string> = { boost: t("discover.taste.spoken.boosted"), ignore: t("discover.taste.spoken.ignored"), normal: "" };

/**
 * The tiles of the window: the tags of the taste, or with search text every
 * catalog tag that matches it. Tags on the Hidden list are never in it.
 */
export const tasteTiles = (
  tags: readonly DiscoverTasteTag[],
  taste: DiscoverTasteChoices,
  catalog: readonly { name: string; count: number }[],
  hiddenTags: ReadonlySet<string>,
  search: string,
): TasteTile[] => {
  const strengths = new Map(tags.map((tag) => [discoverTagKey(tag.name), tag.strength]));
  const names = search.trim() ? searchTags(catalog, search, Infinity).map((tag) => tag.name) : tags.map((tag) => tag.name);
  return names
    .filter((name) => !hiddenTags.has(discoverTagKey(name)))
    .map((name) => {
      const key = discoverTagKey(name);
      const choice = tasteChoiceOf(taste, name);
      const strength = strengths.get(key);
      const percent = strength === undefined ? null : Math.round(Math.min(1, Math.max(0, strength)) * 100);
      const state = STATES[choice];
      const label = [name, SPOKEN_STATES[choice], percent === null ? "" : t("discover.taste.spoken.strength", { percent })].filter(Boolean).join(t("common.list_separator"));
      return { key, name, choice, percent, state, label };
    });
};

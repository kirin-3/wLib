// SPDX-License-Identifier: GPL-3.0-or-later
// The new games of Discover: the texts of the filter, of "Mark all as seen" and
// of the count row, and what the page uses while the catalog has no dates.
import type { DiscoverAdded, DiscoverSort } from "../services/api";
import { discoverCountLabel, DISCOVER_SORTS, type DiscoverViewState } from "./discoverView.ts";

export const NO_ADDED: DiscoverAdded = { since: "", until: "", any: false };

/**
 * The view that the page shows. In a catalog without dates, the New games
 * filter and the sort Recently added do nothing, and a site that is turned off
 * in Settings is no filter; the stored view keeps them.
 */
export const usableDiscoverView = (view: DiscoverViewState, dates: boolean, sitesOff: readonly string[] = []): DiscoverViewState => {
  const usable = dates || (!view.newOnly && view.sort !== "added")
    ? view
    : { ...view, newOnly: false, sort: view.sort === "added" ? "updated" as const : view.sort };
  const isOff = (site: string) => sitesOff.includes(site);
  if (![...usable.includeSites, ...usable.excludeSites].some(isOff)) return usable;
  return {
    ...usable,
    includeSites: usable.includeSites.filter((site) => !isOff(site)),
    excludeSites: usable.excludeSites.filter((site) => !isOff(site)),
  };
};

export const usableDiscoverSorts = (dates: boolean): { key: DiscoverSort; label: string }[] =>
  dates ? DISCOVER_SORTS : DISCOVER_SORTS.filter((sort) => sort.key !== "added");

/** "added since 19 Dec 2026"; "" without a date. */
export const discoverSinceText = (since: string, locale?: string): string => {
  const date = new Date(since);
  return Number.isNaN(date.getTime()) ? "" : `added since ${date.toLocaleDateString(locale, { dateStyle: "medium" })}`;
};

/** `count` leaves out the games of the Hidden list. */
export const discoverSeenMessage = (count: number): string =>
  `All new games are marked as seen${count > 0 ? ` (${discoverCountLabel(count)})` : ""}.`;

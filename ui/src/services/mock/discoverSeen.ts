// SPDX-License-Identifier: GPL-3.0-or-later
// Browser-preview mock of the new games of Discover (mark_discover_seen,
// restore_discover_seen, and the dates for search_discover).
//
// 13 of the 240 games were added after the start date. The seen date is kept in
// localStorage "wlib-mock-discover-seen", and "wlib-mock-discover-seen-fail"
// set to "1" makes each change fail. "wlib-mock-discover-catalog" set to
// "newer" is a catalog with 3 more new games, and to "no-dates" one without
// dates.
import type { DiscoverAdded, DiscoverCard } from "../api";

const KEY = "wlib-mock-discover-seen";
const FIRST = "2026-10-01T06:00:22Z";
const START = "2026-10-10T06:00:22Z";
const NEWER = "2026-10-30T06:00:22Z";

const stored = (key: string): string => {
  try {
    return localStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
};
const catalog = (): string => stored("wlib-mock-discover-catalog");
const isDate = (value: unknown): value is string => typeof value === "string" && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(value);

/** When the catalog added the game at a place of the mock catalog. */
export const mockAddedAt = (index: number): string => {
  if (catalog() === "no-dates") return "";
  if (catalog() === "newer" && index % 80 === 7) return NEWER;
  // 2026-10-14 to 2026-10-26, of every site, status and age.
  return index % 19 === 5 ? `2026-10-${String(26 - Math.floor(index / 19))}T06:00:22Z` : FIRST;
};

export const mockAdded = (): DiscoverAdded => {
  if (catalog() === "no-dates") return { since: "", until: "", any: false };
  const since = stored(KEY) || START;
  const until = catalog() === "newer" ? NEWER : mockAddedAt(5);
  return { since, until, any: until > since };
};

export const respondMockSeen = (method: string, args: unknown[], games: () => DiscoverCard[], ready: boolean): unknown => {
  if (method !== "mark_discover_seen" && method !== "restore_discover_seen") return undefined;
  if (!isDate(args[0])) return { success: false, error: "Unknown date", error_code: "invalid_date" };
  const fail = stored(`${KEY}-fail`) === "1" ? { success: false, error: "database is locked" } : null;
  const previous = stored(KEY);
  if (method === "restore_discover_seen") {
    if (fail) return fail;
    if (previous === args[0]) localStorage.setItem(KEY, String(args[1] ?? ""));
    return { success: true, mock: true, since: mockAdded().since };
  }
  if (!ready) return { success: false, error: "The game catalog is still loading", error_code: "not_ready" };
  const { since, until } = mockAdded();
  if (!until) return { success: false, error: "This game catalog does not say when it added its games", error_code: "no_dates" };
  if (fail) return fail;
  const wanted = args[0] < until ? args[0] : until;
  const count = games().filter((game) => game.added_at > since && game.added_at <= wanted).length;
  if (wanted > since) localStorage.setItem(KEY, wanted);
  return { success: true, mock: true, since: wanted > since ? wanted : since, previous, count };
};

// SPDX-License-Identifier: GPL-3.0-or-later
// Series order rules (library-features, design decisions 1 and 2).
import { t } from "../i18n/index.ts";

export const SERIES_NAME_MAX = 80;
export const SERIES_ORDER_MAX = 20;

export interface SeriesGame {
  id: number;
  title: string;
  series?: string | undefined;
  series_order?: string | undefined;
  date_added?: string | null | undefined;
}

const LEADING_NUMBER = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)/;

const textCompare = (left: string, right: string): number =>
  left.localeCompare(right, undefined, { numeric: true, sensitivity: "base" });

/** Compares two position labels: numbered labels by number then rest, then
 *  other labels by text (letter case ignored), the empty label last. */
export const compareSeriesOrder = (left: string | undefined, right: string | undefined): number => {
  const a = (left || "").trim();
  const b = (right || "").trim();
  if (!a || !b) return a ? -1 : b ? 1 : 0;
  const numberA = LEADING_NUMBER.exec(a);
  const numberB = LEADING_NUMBER.exec(b);
  if (numberA && numberB) {
    const difference = Number(numberA[0]) - Number(numberB[0]);
    if (difference !== 0) return difference < 0 ? -1 : 1;
    return textCompare(a.slice(numberA[0].length).trim(), b.slice(numberB[0].length).trim());
  }
  if (numberA || numberB) return numberA ? -1 : 1;
  return textCompare(a, b);
};

/** Order inside one series: position, then date added, then title. */
export const compareInSeries = (left: SeriesGame, right: SeriesGame): number =>
  compareSeriesOrder(left.series_order, right.series_order)
  || (left.date_added || "").localeCompare(right.date_added || "")
  || textCompare(left.title, right.title)
  || left.id - right.id;

export const seriesKey = (name: string | undefined): string => (name || "").trim().toLowerCase();

/** Every game of `name`'s series, in series order. */
export const gamesInSeries = <T extends SeriesGame>(games: readonly T[], name: string | undefined): T[] => {
  const key = seriesKey(name);
  if (!key) return [];
  return games.filter((game) => seriesKey(game.series) === key).sort(compareInSeries);
};

/** Library sort by series: name (natural, case ignored), then series order,
 *  then title. Games in no series come last in both directions. */
export const compareBySeries = (left: SeriesGame, right: SeriesGame, direction: "asc" | "desc" = "asc"): number => {
  const a = (left.series || "").trim();
  const b = (right.series || "").trim();
  if (!a || !b) {
    if (a || b) return a ? -1 : 1;
    return textCompare(left.title, right.title);
  }
  const sign = direction === "desc" ? -1 : 1;
  const byName = textCompare(a, b);
  if (byName !== 0) return byName * sign;
  return compareInSeries(left, right) * sign;
};

/** Text to show for a series name the user typed; "" when it is fine. */
export const seriesNameError = (value: string): string =>
  value.trim().length > SERIES_NAME_MAX ? t("library.series.series_name_is_too_long", { series_name_max: SERIES_NAME_MAX }) : "";

export const seriesOrderError = (value: string): string =>
  value.trim().length > SERIES_ORDER_MAX ? t("library.series.position_is_too_long_characters", { series_order_max: SERIES_ORDER_MAX }) : "";

/** The filter value of "No series". A series name never holds a control
 *  character (core/series.py removes them), so this value is never a name. */
export const NO_SERIES_FILTER = "\u0000none";

export const seriesFilterLabel = (value: string): string => (value === NO_SERIES_FILTER ? t("library.series.no_series") : value);

/** Include and exclude by series name (letter case ignored) or "No series". */
export const matchesSeriesFilter = (
  game: { series?: string | undefined },
  selected: readonly string[],
  excluded: readonly string[] = [],
): boolean => {
  const key = seriesKey(game.series);
  const matches = (value: string) => (value === NO_SERIES_FILTER ? !key : seriesKey(value) === key && key !== "");
  if (excluded.some(matches)) return false;
  return !selected.length || selected.some(matches);
};

/** Saved series filter values in the library's current spelling; values of
 *  series that no game has are dropped. Without a list every value stays. */
export const normalizeSeriesFilter = (values: readonly string[], validSeries?: Iterable<string>): string[] => {
  const result: string[] = [];
  const seen = new Set<string>();
  let allowed: Map<string, string> | null = null;
  if (validSeries) {
    allowed = new Map();
    for (const name of validSeries) {
      if (typeof name === "string" && name.trim() && !allowed.has(seriesKey(name))) allowed.set(seriesKey(name), name.trim());
    }
  }
  for (const value of values) {
    const key = value === NO_SERIES_FILTER ? value : seriesKey(value);
    if (!key || seen.has(key)) continue;
    const label = value === NO_SERIES_FILTER ? value : allowed ? allowed.get(key) : value;
    if (!label) continue;
    seen.add(key);
    result.push(label);
  }
  return result;
};

/** Filter key of a series value: "No series" stays, names ignore letter case. */
export const seriesFilterKey = (value: string): string => (value === NO_SERIES_FILTER ? value : seriesKey(value));

export const removeSeriesFilterValue = (values: readonly string[], value: string): string[] =>
  values.filter((entry) => seriesFilterKey(entry) !== seriesFilterKey(value));

/** The Series filter section's entries: each series with its game count, by
 *  name, then "No series" when a game has none. */
export const seriesFilterOptions = (
  games: readonly { series?: string | undefined }[],
): { value: string; label: string; count: number }[] => {
  const byKey = new Map<string, { value: string; label: string; count: number }>();
  let without = 0;
  for (const game of games) {
    const name = (game.series || "").trim();
    if (!name) {
      without += 1;
      continue;
    }
    const entry = byKey.get(seriesKey(name)) || { value: name, label: name, count: 0 };
    entry.count += 1;
    byKey.set(seriesKey(name), entry);
  }
  const options = [...byKey.values()].sort((a, b) => textCompare(a.label, b.label));
  if (without && options.length) options.push({ value: NO_SERIES_FILTER, label: t("library.series.no_series"), count: without });
  return options;
};

/** The existing series `name` would join when the user renames `from` to it,
 *  or "" when it is a new name (or `from` itself in another case). */
export const seriesJoinTarget = (names: readonly string[], from: string, name: string): string => {
  const key = seriesKey(name);
  if (!key || key === seriesKey(from)) return "";
  return names.find((entry) => seriesKey(entry) === key) || "";
};

/** A filter list with `from` replaced by `to` (a renamed series). */
export const renameSeriesFilterValue = (values: readonly string[], from: string, to: string): string[] => {
  const result: string[] = [];
  for (const value of values) {
    const next = seriesFilterKey(value) === seriesKey(from) ? to : value;
    if (!result.some((entry) => seriesFilterKey(entry) === seriesFilterKey(next))) result.push(next);
  }
  return result;
};

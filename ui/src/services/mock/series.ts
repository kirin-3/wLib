// SPDX-License-Identifier: GPL-3.0-or-later
// Mirrors core/series.py and the series helpers of core/database.py.
import type { GameRecord, SeriesMember } from "../api";
import { readMockGames } from "./games";
import { readMockSettings, writeMockSettings } from "./settings";
import { renameSeriesFilterValue } from "../../utils/series";

export const SERIES_NAME_MAX = 80;
export const SERIES_ORDER_MAX = 20;

const writeGames = (games: GameRecord[]): void => {
  try {
    localStorage.setItem("wlib-mock-games", JSON.stringify(games));
  } catch {
    // Ignore browser mock persistence failures.
  }
};

const fail = (error: string) => ({ success: false, error, error_code: "invalid_series" });

export const normalizeMockSeriesName = (value: unknown): string | null => {
  if (value == null) return "";
  if (typeof value !== "string") return null;
  // eslint-disable-next-line no-control-regex
  const name = value.replace(/[\u0000-\u001f\u007f-\u009f]/g, (ch) => (/\s/.test(ch) ? " " : "")).split(/\s+/).filter(Boolean).join(" ");
  return name.length > SERIES_NAME_MAX ? null : name;
};

export const normalizeMockSeriesOrder = (value: unknown): string | null => {
  if (value == null) return "";
  if (typeof value !== "string") return null;
  const label = value.trim();
  return label.length > SERIES_ORDER_MAX ? null : label;
};

/** The spelling another game already uses for `name`, letter case ignored. */
export const existingMockSeriesSpelling = (
  games: readonly GameRecord[],
  name: string,
  excludeIds: readonly number[],
): string => {
  const folded = name.toLowerCase();
  const match = games.find(
    (game) => !excludeIds.includes(game.id) && (game.series || "").toLowerCase() === folded && game.series,
  );
  return match?.series || name;
};

/** Checks and normalises `series`/`series_order` in an update; an error text on failure. */
export const applyMockSeriesFields = (
  games: readonly GameRecord[],
  gameId: number,
  fields: Record<string, unknown>,
): string => {
  if ("series" in fields) {
    const name = normalizeMockSeriesName(fields.series);
    if (name === null) return `The series name is too long (${SERIES_NAME_MAX} characters at most)`;
    fields.series = name ? existingMockSeriesSpelling(games, name, [gameId]) : "";
  }
  if ("series_order" in fields) {
    const label = normalizeMockSeriesOrder(fields.series_order);
    if (label === null) return `The position is too long (${SERIES_ORDER_MAX} characters at most)`;
    fields.series_order = label;
  }
  return "";
};

const member = (game: GameRecord): SeriesMember => ({
  id: game.id,
  series: game.series || "",
  series_order: game.series_order || "",
});

export const mockSeriesNames = (): { name: string; count: number }[] => {
  const counts = new Map<string, { name: string; count: number }>();
  for (const game of readMockGames()) {
    if (!game.series) continue;
    const key = game.series.toLowerCase();
    const entry = counts.get(key) || { name: game.series, count: 0 };
    entry.count += 1;
    counts.set(key, entry);
  }
  return [...counts.values()].sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" }));
};

export const respondMockSeries = (method: string, args: unknown[]): unknown => {
  const games = readMockGames();
  if (method === "get_series_names") return { success: true, series: mockSeriesNames() };
  if (method === "rename_series") {
    const [rawOld, rawNew] = args;
    if (typeof rawOld !== "string" || typeof rawNew !== "string") return fail("Series names must be text");
    const oldName = normalizeMockSeriesName(rawOld);
    const newName = normalizeMockSeriesName(rawNew);
    if (!oldName) return fail("Choose a series");
    if (newName === null) return fail(`The series name is too long (${SERIES_NAME_MAX} characters at most)`);
    const inSeries = (game: GameRecord) => (game.series || "").toLowerCase() === oldName.toLowerCase();
    const before = games.filter(inSeries).map(member);
    const ids = before.map((entry) => entry.id);
    const spelling = newName ? existingMockSeriesSpelling(games, newName, ids) : "";
    const joined = Boolean(newName) && spelling.toLowerCase() !== oldName.toLowerCase()
      && games.some((game) => !ids.includes(game.id) && (game.series || "").toLowerCase() === spelling.toLowerCase());
    writeGames(games.map((game) => {
      if (!inSeries(game)) return game;
      return spelling ? { ...game, series: spelling } : { ...game, series: "", series_order: "" };
    }));
    if (spelling) {
      const settings = readMockSettings();
      settings.library_filter_presets = settings.library_filter_presets.map((preset) => ({
        ...preset,
        filterSeries: renameSeriesFilterValue(preset.filterSeries, oldName, spelling),
        filterExcludedSeries: renameSeriesFilterValue(preset.filterExcludedSeries, oldName, spelling),
        orGroups: (preset.orGroups || []).map((group) => ({
          ...group,
          filterSeries: renameSeriesFilterValue(group.filterSeries, oldName, spelling),
          filterExcludedSeries: renameSeriesFilterValue(group.filterExcludedSeries, oldName, spelling),
        })),
      }));
      writeMockSettings(settings);
    }
    return { success: true, name: spelling, joined, before };
  }
  if (method === "set_games_series") {
    const [rawIds, rawName, rawPositions] = args;
    if (!Array.isArray(rawIds) || typeof rawName !== "string") return fail("Choose games and a series name");
    const ids = rawIds.map(Number);
    if (ids.some((id) => !Number.isInteger(id) || id < 0)) {
      return { success: false, error: "Game was not found", error_code: "game_not_found" };
    }
    const name = normalizeMockSeriesName(rawName);
    if (name === null) return fail(`The series name is too long (${SERIES_NAME_MAX} characters at most)`);
    const positions = rawPositions && typeof rawPositions === "object" && !Array.isArray(rawPositions)
      ? (rawPositions as Record<string, unknown>)
      : {};
    const spelling = name ? existingMockSeriesSpelling(games, name, ids) : "";
    const before = games.filter((game) => ids.includes(game.id)).map(member);
    writeGames(games.map((game) => {
      if (!ids.includes(game.id)) return game;
      const position = positions[String(game.id)];
      return typeof position === "string"
        ? { ...game, series: spelling, series_order: position.trim() }
        : { ...game, series: spelling };
    }));
    return { success: true, name: spelling, before, updated: before.length };
  }
  return { success: false, error: `Unknown mock method ${method}` };
};

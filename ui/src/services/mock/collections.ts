// SPDX-License-Identifier: GPL-3.0-or-later
import type { GameRecord } from "../api";
import { readMockGames } from "./games";
import { readMockSettings, writeMockSettings } from "./settings";

// Mirrors the backend's name rules: 1–40 characters, unique ignoring case,
// and "All" reserved for the built-in tab.
export const validateMockCollectionList = (names: readonly string[]): string => {
  const seen = new Set(["all"]);
  for (const raw of names) {
    const name = raw.trim();
    if (!name || name.length > 40) return "Collection names must contain 1–40 characters";
    if (name.toLowerCase() === "all") return "'All' is reserved for the library-wide tab";
    if (seen.has(name.toLowerCase())) return `A collection named '${name}' already exists`;
    seen.add(name.toLowerCase());
  }
  return "";
};

export const rewriteMockGameCollections = (
  rewrite: (names: string[], game: GameRecord) => string[],
): void => {
  const games = readMockGames().map((game) => ({
    ...game,
    collections: rewrite(game.collections || [], game),
  }));
  try {
    localStorage.setItem("wlib-mock-games", JSON.stringify(games));
  } catch (_error) {
    // Ignore browser mock persistence failures and keep the desktop contract unchanged.
  }
};

/** `renamed`: the collection for new games follows a renamed (or, with "", deleted) collection. */
export const writeMockCollections = (collections: string[], renamed?: { from: string; to: string }): void => {
  const settings = readMockSettings();
  const follows = renamed && settings.new_game_collection.toLowerCase() === renamed.from.toLowerCase();
  writeMockSettings({ ...settings, collections, ...(follows ? { new_game_collection: renamed.to } : {}) });
};

/** Mirrors `_checked_collections`: the collections of a new game, or the refusal. */
export const checkMockNewGameCollections = (
  raw: unknown,
): { names: string[]; sent: boolean; problem?: Record<string, unknown> } => {
  const { collections, new_game_collection } = readMockSettings();
  if (raw === undefined || raw === null) {
    return { names: new_game_collection ? [new_game_collection] : [], sent: false };
  }
  if (!Array.isArray(raw) || !raw.every((name): name is string => typeof name === "string")) {
    return { names: [], sent: true, problem: { success: false, error: "The collections are not valid.", error_code: "invalid_collections" } };
  }
  const names: string[] = [];
  for (const name of raw) {
    const known = collections.find((entry) => entry.toLowerCase() === name.trim().toLowerCase());
    if (!known) {
      return {
        names: [], sent: true,
        problem: { success: false, error: `The collection '${name}' does not exist.`, error_code: "unknown_collection", collection: name },
      };
    }
    if (!names.includes(known)) names.push(known);
  }
  return { names, sent: true };
};

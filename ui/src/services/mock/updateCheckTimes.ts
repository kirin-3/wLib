// SPDX-License-Identifier: GPL-3.0-or-later
// When a game was last checked for updates, as database.record_update_checks()
// in the backend stores it: a failed check keeps the time of the last good one,
// and a check with a note (one source could not be read) sets both times.
import { readMockGames } from "./games";

interface MockCheckResult {
  id?: number | undefined;
  error?: string | undefined;
  error_code?: string | undefined;
  note?: string | undefined;
  no_version?: boolean | undefined;
}

// These answers come before any source is read.
const NOT_STARTED = new Set(["game_not_found", "no_version_source", "local_only_confirm"]);

export const recordMockUpdateChecks = (results: readonly MockCheckResult[]): void => {
  const now = new Date().toISOString().replace(/\.\d+Z$/, "Z");
  const byId = new Map(results.filter((result) => !NOT_STARTED.has(result.error_code ?? "")).map((result) => [result.id, result]));
  if (!byId.size) return;
  try {
    localStorage.setItem("wlib-mock-games", JSON.stringify(readMockGames().map((game) => {
      const result = byId.get(game.id);
      if (!result) return game;
      if (result.error) return { ...game, update_check_failed_at: now };
      return { ...game, update_checked_at: now, update_check_failed_at: result.note && !result.no_version ? now : "" };
    })));
  } catch {
    // No storage: nothing to record.
  }
};

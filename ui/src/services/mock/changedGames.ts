// SPDX-License-Identifier: GPL-3.0-or-later
// The mock answers of the library-change methods name the games they changed
// (`changed_game_ids`), as core/api_mixins does (design D8).

const ONE_GAME_METHODS = new Set([
  "update_game",
  "delete_game",
  "choose_game_cover",
  "set_game_cover_file",
  "clear_game_cover",
  "check_game_for_updates",
  "set_game_primary_source",
  "reset_game_fields",
  "open_update_download_in_browser",
]);
// Only with a game id: without one they change settings (a full refresh).
const OPTIONAL_GAME_METHODS = new Set(["allow_launch_commands", "clear_launch_commands"]);

const gameId = (value: unknown): number | null => {
  const id = typeof value === "string" ? Number(value) : value;
  return Number.isInteger(id) ? (id as number) : null;
};

export const withMockChangedGameIds = (method: string, args: unknown[], result: unknown): unknown => {
  if (!result || typeof result !== "object" || Array.isArray(result)) return result;
  const answer = result as Record<string, unknown>;
  if (answer.success !== true || "changed_game_ids" in answer) return result;
  let ids: number[] | null = null;
  if (method === "choose_game_cover" && answer.cancelled) ids = [];
  else if (ONE_GAME_METHODS.has(method) || OPTIONAL_GAME_METHODS.has(method)) {
    const id = gameId(args[0]);
    ids = id === null ? null : [id];
  } else if (method === "set_games_series" && Array.isArray(args[0])) {
    ids = [...new Set(args[0].map(gameId).filter((id): id is number => id !== null))];
  } else if (method === "install_archive") {
    const payload = (args[0] ?? {}) as Record<string, unknown>;
    const id = gameId(answer.game_id ?? payload.game_id ?? payload.gameId);
    ids = id === null ? null : [id];
  }
  return ids === null ? result : { ...answer, changed_game_ids: ids };
};

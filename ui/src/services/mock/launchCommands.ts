// SPDX-License-Identifier: GPL-3.0-or-later
// Mock launch commands: Allow and Clear, field checks, and the launch outcome.
// A command whose program is `false` fails, as on a real host.
import type { GameRecord, SettingsResponse } from "../api";
import { launchCommandError, splitPosix } from "../../utils/launchCommands.ts";
import { readMockGames } from "./games";
import { readMockSettings, writeMockSettings } from "./settings";

const COMMAND_KEYS = ["pre_launch_command", "post_exit_command"] as const;
const windows = () => localStorage.getItem("wlib-mock-platform") === "windows";

const writeGames = (games: GameRecord[]) => localStorage.setItem("wlib-mock-games", JSON.stringify(games));

/** Checks and cleans command fields in place; returns an error response or null. */
export const applyMockLaunchCommandFields = (fields: Record<string, unknown>): Record<string, unknown> | null => {
  delete fields.launch_commands_review;
  let changed = false;
  for (const key of COMMAND_KEYS) {
    if (!(key in fields)) continue;
    const value = typeof fields[key] === "string" ? (fields[key] as string).trim() : "";
    const error = launchCommandError(value, windows());
    if (error) return { success: false, error, error_code: "invalid_launch_command" };
    fields[key] = value;
    changed = true;
  }
  if (changed) fields.launch_commands_review = 0;
  return null;
};

/** The same check for Settings; the settings object is cleaned in place. */
export const applyMockLaunchCommandSettings = (payload: Record<string, unknown>): Record<string, unknown> | null => {
  let changed = false;
  for (const key of COMMAND_KEYS) {
    if (!(key in payload)) continue;
    const value = typeof payload[key] === "string" ? (payload[key] as string).trim() : "";
    const error = launchCommandError(value, windows());
    if (error) return { success: false, field: key, error };
    payload[key] = value;
    changed = true;
  }
  if (changed) payload.launch_commands_review = false;
  return null;
};

export const respondMockLaunchCommands = (method: string, args: unknown[]): Record<string, unknown> => {
  const gameId = args[0] === null || args[0] === undefined ? null : Number(args[0]);
  const clear = method === "clear_launch_commands";
  if (gameId === null) {
    const settings = readMockSettings();
    writeMockSettings({
      ...settings,
      ...(clear ? { pre_launch_command: "", post_exit_command: "" } : {}),
      launch_commands_review: false,
    });
    return { success: true, mock: true };
  }
  const games = readMockGames();
  const game = games.find((entry) => entry.id === gameId);
  if (!game) return { success: false, error: "Game was not found", error_code: "game_not_found" };
  Object.assign(game, clear ? { pre_launch_command: "", post_exit_command: "" } : {}, { launch_commands_review: 0 });
  writeGames(games);
  return { success: true, mock: true };
};

const lines = (game: GameRecord | undefined, settings: SettingsResponse, kind: "before" | "after"): string[] => {
  const key = kind === "before" ? "pre_launch_command" : "post_exit_command";
  const ordered = [settings[key], game?.[key] || ""];
  return (kind === "before" ? ordered : ordered.reverse()).map((line) => line.trim()).filter(Boolean);
};

const fails = (line: string): boolean => {
  try {
    return splitPosix(line).find((arg) => !/^[A-Za-z_][A-Za-z0-9_]*=/.test(arg)) === "false";
  } catch {
    return true;
  }
};

/** A launch refusal from the commands (review or a failed Before command), or null. */
export const mockLaunchCommandRefusal = (game: GameRecord | undefined): Record<string, unknown> | null => {
  const settings = readMockSettings();
  if (game?.launch_commands_review && (game.pre_launch_command || game.post_exit_command)) {
    return { success: false, code: "launch_commands_review", error: "This game has launch commands from a backup. Review them in the game's Launch tab.", open: "game" };
  }
  if (settings.launch_commands_review && (settings.pre_launch_command || settings.post_exit_command)) {
    return { success: false, code: "launch_commands_review", error: "Launch commands for every game came from a backup. Review them in Settings → Running games → Launch commands.", open: "settings" };
  }
  if (lines(game, settings, "before").some(fails)) {
    return { success: false, code: "launch_command_failed", error: "Before launch command failed (exit code 1)" };
  }
  return null;
};

/** Whether an After exit command of this game would fail (warning after Stop). */
export const mockAfterCommandFails = (game: GameRecord | undefined): boolean =>
  lines(game, readMockSettings(), "after").some(fails);

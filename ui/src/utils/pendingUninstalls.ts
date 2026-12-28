// SPDX-License-Identifier: GPL-3.0-or-later
// Uninstall waits for the Undo offer: the game changes in the library at once,
// and the backend touches no file until the toast expires. Nothing is stored,
// so a reload before then shows the game as it was.
import { reactive } from "vue";
import { t, tCountPlain } from "../i18n/index.ts";
import type { GameRecord, UninstallGamesResponse, UninstallOptions, UninstallResult } from "../services/api.ts";
import { notifyError, notifyUndo } from "./toast.ts";

/** Game id -> whether the uninstall also removes the game from the library. */
const pendingUninstalls = reactive(new Map<number, boolean>());
// Game id -> the versions (launch targets) that are uninstalled alone.
const pendingVersions = reactive(new Map<number, Set<number>>());
// Uninstalled games stay changed until a loaded game list shows the change.
const committed = new Set<number>();

export const isPendingUninstall = (id: number): boolean => pendingUninstalls.has(id);
/** The pending uninstall removes the game from the library, so it is hidden. */
export const isPendingUninstallRemoval = (id: number): boolean => pendingUninstalls.get(id) === true;
export const isPendingVersionUninstall = (id: number, targetId: number): boolean =>
  pendingVersions.get(id)?.has(targetId) === true;
/** The games with an uninstall that waits or runs. */
export const pendingUninstallCount = (): number =>
  new Set([...pendingUninstalls.keys(), ...pendingVersions.keys()]).size;

/** The game as the library shows it while its uninstall is pending: Owned and not installed. */
export const withPendingUninstall = (game: GameRecord): GameRecord => {
  if (pendingUninstalls.get(game.id) === false && game.exe_path) {
    return { ...game, exe_path: "", ownership: "owned", launch_targets: [] };
  }
  const versions = pendingVersions.get(game.id);
  if (!versions) return game;
  return { ...game, launch_targets: (game.launch_targets ?? []).filter((target) => !versions.has(target.id)) };
};

const cancelUninstall = (ids: number[]): void => {
  for (const id of ids) pendingUninstalls.delete(id);
};

const cancelVersionUninstall = (id: number, targetId: number): void => {
  const versions = pendingVersions.get(id);
  versions?.delete(targetId);
  if (!versions?.size) pendingVersions.delete(id);
};

/** Drop the pending mark once a loaded list shows the uninstall. */
export const settleUninstalls = (loaded: Iterable<GameRecord>): void => {
  const byId = new Map<number, GameRecord>();
  for (const game of loaded) byId.set(game.id, game);
  for (const id of [...committed]) {
    const game = byId.get(id);
    if (game && game.exe_path.trim()) continue;
    committed.delete(id);
    pendingUninstalls.delete(id);
  }
};

type UninstallGames = (ids: number[], options: UninstallOptions) => Promise<UninstallGamesResponse>;

export const uninstallToastText = (games: GameRecord[], removeFromLibrary: boolean): string => {
  const [first] = games;
  if (first && games.length === 1) {
    return removeFromLibrary
      ? t("game.uninstall.done_removed", { title: first.title })
      : t("game.uninstall.done", { title: first.title });
  }
  return removeFromLibrary
    ? tCountPlain("game.uninstall.games_done_removed", games.length)
    : tCountPlain("game.uninstall.games_done", games.length);
};

const defaultUninstall: UninstallGames = async (ids, options) =>
  (await import("../services/api")).api.uninstallGames(ids, options);

// One uninstall at a time: a game is busy while one of its folders is removed,
// so the next one would be refused.
let running: Promise<void> = Promise.resolve();

/** Run the uninstall and say what failed. Returns one result for each game. */
const runUninstall = async (ids: number[], options: UninstallOptions, uninstallGames: UninstallGames) => {
  let result: UninstallGamesResponse;
  try {
    result = await uninstallGames(ids, options);
  } catch (error) {
    result = { success: false, error: String(error) };
  }
  const results: UninstallResult[] = result.results ?? ids.map((id) => ({ game_id: id, success: result.success === true, error: result.error || "" }));
  const failed = results.filter((item) => !item.success);
  if (failed.length) {
    const reason = failed[0]?.error || result.error || "";
    const message = tCountPlain("game.uninstall.games_failed", failed.length);
    notifyError(reason ? `${message} ${reason}` : message);
  }
  // The game is uninstalled, but its files were kept: the toast stays
  // until dismissed, so the user can read the folder to delete.
  for (const item of results) {
    if (item.success && item.warning) notifyError(item.warning);
  }
  return results;
};

const queueUninstall = (work: () => Promise<void>): Promise<void> => {
  running = running.then(work).catch((error: unknown) => notifyError(String(error))).then(() => {
    if (typeof window !== "undefined") window.dispatchEvent(new Event("wlib-refresh-library"));
  });
  return running;
};

const scheduleVersionUninstall = (game: GameRecord, targetId: number, options: UninstallOptions, uninstallGames: UninstallGames): void => {
  const { id } = game;
  if (pendingUninstalls.has(id) || isPendingVersionUninstall(id, targetId)) return;
  pendingVersions.set(id, new Set([...(pendingVersions.get(id) ?? []), targetId]));
  const label = game.launch_targets?.find((target) => target.id === targetId)?.label;
  notifyUndo(t("game.uninstall.version_done", { title: game.title, label: label || t("common.version.name") }), async () => cancelVersionUninstall(id, targetId), {
    onExpire: () => queueUninstall(async () => {
      // An uninstall of the whole game took this version along.
      if (!isPendingVersionUninstall(id, targetId)) return;
      await runUninstall([id], options, uninstallGames);
      cancelVersionUninstall(id, targetId);
    }),
  });
};

export const scheduleUninstall = (games: GameRecord[], options: UninstallOptions, uninstallGames: UninstallGames = defaultUninstall): void => {
  if (options.target_id) {
    if (games[0]) scheduleVersionUninstall(games[0], options.target_id, options, uninstallGames);
    return;
  }
  const chosen = games.filter((game) => !pendingUninstalls.has(game.id));
  const ids = chosen.map((game) => game.id);
  if (!ids.length) return;
  for (const id of ids) pendingUninstalls.set(id, options.remove_from_library);
  notifyUndo(uninstallToastText(chosen, options.remove_from_library), async () => cancelUninstall(ids), {
    onExpire: () => queueUninstall(async () => {
      for (const item of await runUninstall(ids, options, uninstallGames)) {
        if (item.success) {
          committed.add(item.game_id);
          pendingVersions.delete(item.game_id);
        } else pendingUninstalls.delete(item.game_id);
      }
    }),
  });
};

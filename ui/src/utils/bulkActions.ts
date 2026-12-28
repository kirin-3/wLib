// SPDX-License-Identifier: GPL-3.0-or-later
import { t, tCountPlain } from "../i18n/index.ts";
import type { AppliedGameMatch, GameMatchMode, GameRecord } from "../services/api.ts";
import { trackUiWork } from "./uiBusy.ts";

type Result = { success?: boolean | undefined; error?: string | undefined; error_code?: string | undefined };
type Restore = () => Promise<Result>;
export interface BulkResult {
  changed: number;
  skipped: number;
  failed: number;
  undo: () => Promise<void>;
}

/**
 * Serialize bridge calls, retain snapshots only for successful changes. The
 * run counts as user work, so the hidden page is not frozen meanwhile.
 */
export function runBulk(
  games: GameRecord[],
  apply: (game: GameRecord) => Promise<Result | null>,
  snapshot: (game: GameRecord) => Restore,
): Promise<BulkResult> {
  return trackUiWork(() => runBulkNow(games, apply, snapshot));
}

async function runBulkNow(
  games: GameRecord[],
  apply: (game: GameRecord) => Promise<Result | null>,
  snapshot: (game: GameRecord) => Restore,
): Promise<BulkResult> {
  const restores: Restore[] = [];
  let skipped = 0;
  let failed = 0;
  for (const game of games) {
    const restore = snapshot(game);
    try {
      const result = await apply(game);
      if (result === null) skipped++;
      else if (result.success) restores.push(restore);
      else failed++;
    } catch { failed++; }
  }
  const refresh = () => {
    if (typeof window !== "undefined") window.dispatchEvent(new Event("wlib-refresh-library"));
  };
  if (restores.length) refresh();
  return {
    changed: restores.length, skipped, failed,
    undo: async () => {
      let failures = 0;
      for (const restore of restores) {
        try { if (!(await restore()).success) failures++; }
        catch { failures++; }
      }
      refresh();
      if (failures) throw new Error(tCountPlain("library.bulk.could_not_restore", failures));
    },
  };
}

type UpdateGame = (id: number, fields: Record<string, unknown>) => Promise<Result>;
export const versionSnapshot = (game: GameRecord, update: UpdateGame): Restore => {
  const version = game.version || "";
  const skipped = game.skipped_version || "";
  return async () => {
    const result = await update(game.id, { version });
    if (!result.success || !skipped) return result;
    return update(game.id, { skipped_version: skipped });
  };
};
export const statusSnapshot = (game: GameRecord, update: UpdateGame): Restore => {
  const playStatus = game.play_status || "";
  const finishedVersion = game.finished_version || "";
  const completedAt = game.completed_at || "";
  return () => update(game.id, { play_status: playStatus, finished_version: finishedVersion, completed_at: completedAt });
};

/** Launch modes that never go through Wine/Proton. */
const NON_WINE_MODES = new Set(["native", "custom", "rpgmaker_linux"]);
type RunningIds = ReadonlySet<number> | readonly number[];
const isRunning = (id: number, running: RunningIds): boolean =>
  Array.isArray(running) ? running.includes(id) : (running as ReadonlySet<number>).has(id);

/** A shared prefix/runner only affects idle, unsandboxed Wine/Proton games. */
export const wineApplicable = (game: GameRecord, running: RunningIds): boolean =>
  !NON_WINE_MODES.has(game.launch_mode || "auto") && !game.sandbox_enabled && !isRunning(game.id, running);

export const launchModeApplicable = (game: GameRecord, mode: string, running: RunningIds): boolean =>
  !isRunning(game.id, running) && (game.launch_mode || "auto") !== mode;

/** Turning No internet on changes unblocked games, and on Windows only sandboxed ones. */
export const noInternetOnApplicable = (game: GameRecord, platform: string): boolean =>
  !game.block_network && (platform !== "windows" || !!game.sandbox_enabled);

/** Why "No internet on" is disabled for the selection, or "" when at least one game changes. */
export const noInternetOnDisabledReason = (games: readonly GameRecord[], platform: string): string => {
  if (games.some((game) => noInternetOnApplicable(game, platform))) return "";
  if (games.every((game) => !!game.block_network)) return t("library.bulk.all_selected_games_already");
  return t("library.bulk.no_internet_needs_the_sandbox");
};

const splitTags = (tags: GameRecord["tags"]): string[] => {
  const raw = typeof tags === "string" ? tags.split(",") : Array.isArray(tags) ? tags : [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const entry of raw) {
    const tag = typeof entry === "string" ? entry.trim() : "";
    if (tag && !seen.has(tag.toLowerCase())) { seen.add(tag.toLowerCase()); out.push(tag); }
  }
  return out;
};

/** New comma-separated tags with `tag` added, or null when the game has it. */
export const addTagCsv = (game: GameRecord, tag: string): string | null => {
  const wanted = tag.trim();
  if (!wanted) return null;
  const tags = splitTags(game.tags);
  if (tags.some((t) => t.toLowerCase() === wanted.toLowerCase())) return null;
  return [...tags, wanted].join(", ");
};

/** New comma-separated tags with `tag` removed, or null when the game lacks it. */
export const removeTagCsv = (game: GameRecord, tag: string): string | null => {
  const key = tag.trim().toLowerCase();
  const tags = splitTags(game.tags);
  if (!key || !tags.some((t) => t.toLowerCase() === key)) return null;
  return tags.filter((t) => t.toLowerCase() !== key).join(", ");
};

export const runtimeSnapshot = (game: GameRecord, update: UpdateGame): Restore => {
  const customPrefix = game.custom_prefix || "";
  const protonVersion = game.proton_version || "";
  return () => update(game.id, { custom_prefix: customPrefix, proton_version: protonVersion });
};
export const launchModeSnapshot = (game: GameRecord, update: UpdateGame): Restore => {
  const launchMode = game.launch_mode || "auto";
  return () => update(game.id, { launch_mode: launchMode });
};
export const sandboxSnapshot = (game: GameRecord, update: UpdateGame): Restore => {
  const enabled = !!game.sandbox_enabled;
  return () => update(game.id, { sandbox_enabled: enabled });
};
export const blockNetworkSnapshot = (game: GameRecord, update: UpdateGame): Restore => {
  const blocked = !!game.block_network;
  return () => update(game.id, { block_network: blocked });
};
export const tagsSnapshot = (game: GameRecord, update: UpdateGame): Restore => {
  const tags = splitTags(game.tags).join(", ");
  const edited = !!game.tags_user_edited;
  // Without the old record, the undone tag would count as removed by the user.
  const edits = game.tag_edits ?? null;
  return () => update(game.id, { tags, tags_user_edited: edited, tag_edits: edits });
};
export const engineSnapshot = (game: GameRecord, update: UpdateGame): Restore => {
  const engine = game.engine || "";
  return () => update(game.id, { engine });
};

export type FindLinksCatalogState = "ready" | "off" | "preparing";

/**
 * Find or migrate sources applies to every selected game: games without
 * identities, games whose thread is gone, and linked games that can gain
 * sources. It needs the catalog.
 */
export const findLinksDisabledReason = (
  games: readonly Pick<GameRecord, "f95_url" | "lc_url" | "source_issues">[],
  catalogState: FindLinksCatalogState,
  sitesOff: readonly string[] = [],
): string => {
  // A working thread no longer rules a game out: it can still gain sources.
  void sitesOff;
  if (catalogState === "off") return t("library.bulk.needs_the_game_catalog");
  if (catalogState === "preparing") return t("library.bulk.catalog_is_still_being_prepared");
  if (!games.length) return t("library.bulk.select_games_first");
  return "";
};

/** The parts of a `match_library_games` row that decide what happens to it. */
export interface FindLinksResultRoute {
  mode?: GameMatchMode | undefined;
  status?: string | undefined;
  match?: { conflict?: unknown } | null | undefined;
  conflict?: unknown;
  review_required?: boolean | undefined;
}

/**
 * Whether a match is linked at once: only a sure, conflict-free addition to
 * a game without identities. Linked games and replacements go to review.
 */
export const isAutoApplyMatch = (result: FindLinksResultRoute): boolean =>
  result.mode !== "replace"
  && result.status === "sure"
  && !!result.match
  && !(result.conflict ?? result.match.conflict)
  && !result.review_required;

/** The toast when Find or migrate sources changes nothing. */
export const findLinksNothingMessage = (skipped: number, noAdditions: number): string => {
  if (noAdditions && !skipped) {
    return tCountPlain("library.bulk.no_useful_additions_for_games", noAdditions);
  }
  return noAdditions
    ? t("library.bulk.none_linked_no_additions", { skipped, no_additions: noAdditions })
    : t("library.bulk.none_linked", { skipped });
};

export type GameMatchApplyEntry =
  | {
      game: GameRecord;
      action?: "apply" | undefined;
      key: string;
      mode?: GameMatchMode | undefined;
      allowLive?: boolean | undefined;
      /** Identity keys to store; undefined stores the match's default identity. */
      selected?: string[] | undefined;
    }
  | {
      game: GameRecord;
      action: "unlink";
      sites: ("f95" | "lc")[];
      allowLive?: boolean | undefined;
    };

export interface BulkGameMatchResult extends BulkResult {
  versionSkippedGames: string[];
}

export const formatMigrateToast = (
  changed: number,
  skipped: number,
  failed: number,
  versionSkippedGames: readonly string[],
): string => {
  const parts = [
    tCountPlain("library.bulk.updated_games", changed),
    ...(skipped ? [t("library.bulk.skipped", { skipped })] : []),
    ...(failed ? [t("library.bulk.failed", { failed })] : []),
  ];
  const summary = parts.join(t("common.list_separator"));
  if (!versionSkippedGames.length) return `${summary}.`;
  const games = `${versionSkippedGames.slice(0, 3).join(t("common.list_separator"))}${versionSkippedGames.length > 3 ? "…" : ""}`;
  return tCountPlain("library.bulk.with_versions_skipped", versionSkippedGames.length, { summary, games });
};

export async function applyBulkGameMatches(
  entries: readonly GameMatchApplyEntry[],
  applyMatch: (
    gameId: number,
    key: string,
    mode: GameMatchMode,
    allowLive: boolean,
    selected: string[] | undefined,
  ) => Promise<{
    success?: boolean | undefined;
    error?: string | undefined;
    added?: AppliedGameMatch | undefined;
    undo_token?: string | undefined;
    version_skipped?: string | undefined;
  }>,
  undoMatch: (
    gameId: number,
    added?: AppliedGameMatch | null,
    token?: string,
  ) => Promise<{ success?: boolean | undefined; error?: string | undefined }>,
  unlinkThread?: (
    gameId: number,
    site: "f95" | "lc",
    allowLive: boolean,
  ) => Promise<{
    success?: boolean | undefined;
    error?: string | undefined;
    undo_token?: string | undefined;
  }>,
): Promise<BulkGameMatchResult> {
  const entryByGame = new Map<number, GameMatchApplyEntry>(
    entries.map((entry) => [entry.game.id, entry]),
  );
  const tokensByGame = new Map<number, string[]>();
  const addedByGame = new Map<number, AppliedGameMatch>();
  const versionSkippedGames: string[] = [];

  const bulk = await runBulk(
    entries.map((entry) => entry.game),
    async (game) => {
      const entry = entryByGame.get(game.id);
      if (!entry) return null;
      if (entry.action === "unlink") {
        if (!unlinkThread || !entry.sites.length) return null;
        const tokens: string[] = [];
        for (const site of entry.sites) {
          const result = await unlinkThread(game.id, site, !!entry.allowLive);
          if (!result.success) return result;
          if (result.undo_token) tokens.push(result.undo_token);
        }
        if (tokens.length) tokensByGame.set(game.id, tokens);
        return { success: true };
      }
      if (!entry.key) return null;
      const result = await applyMatch(
        game.id,
        entry.key,
        entry.mode ?? "add",
        !!entry.allowLive,
        entry.selected,
      );
      if (result.success) {
        if (result.undo_token) tokensByGame.set(game.id, [result.undo_token]);
        else if (result.added) addedByGame.set(game.id, result.added);
        if (result.version_skipped) versionSkippedGames.push(game.title);
      }
      return result;
    },
    (game) => async () => {
      const tokens = tokensByGame.get(game.id);
      if (tokens?.length) {
        let lastResult: Result = { success: true };
        for (let index = tokens.length - 1; index >= 0; index -= 1) {
          lastResult = await undoMatch(game.id, null, tokens[index]!);
        }
        return lastResult;
      }
      const added = addedByGame.get(game.id);
      if (!added) return { success: true };
      return undoMatch(game.id, added);
    },
  );
  return { ...bulk, versionSkippedGames };
}

export interface BulkSaveBackupResult {
  backedUp: number;
  skipped: number;
  failed: number;
}

/** Back up saves one game at a time. No Undo: a backup only adds a snapshot. */
export async function runBulkSaveBackup(
  games: GameRecord[],
  backup: (id: number) => Promise<Result>,
): Promise<BulkSaveBackupResult> {
  const counts: BulkSaveBackupResult = { backedUp: 0, skipped: 0, failed: 0 };
  for (const game of games) {
    try {
      const result = await backup(game.id);
      if (result.success) counts.backedUp++;
      else if (["no_saves_folder", "busy"].includes(result.error_code || "")) counts.skipped++;
      else counts.failed++;
    } catch { counts.failed++; }
  }
  return counts;
}

export const checksSnapshot = (game: GameRecord, update: UpdateGame): Restore => {
  const off = !!game.update_checks_off;
  return () => update(game.id, { update_checks_off: off });
};

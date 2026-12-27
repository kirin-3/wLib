// SPDX-License-Identifier: GPL-3.0-or-later
// Import folder with "Copy to library folder": which rows are copied, the space they need
// and why the import must wait. `plans` holds one backend answer for each scanned folder.
import type { AddedImportGame, ImportCopyFolder, ImportCopyItem, LibraryFolder, ScannedGame } from "../services/api.ts";
import { formatBytes } from "./gameFiles.ts";

export type ImportFileChoice = "keep" | "copy";
export type ImportCopyPlans = Readonly<Record<string, ImportCopyFolder | undefined>>;

/** Folders of one `plan_import_copy` call: a slow drive fills in the rows bit by bit. */
export const COPY_PLAN_BATCH = 20;

/** Rows that start selected: not in the library, neither themselves nor as an earlier copy, and no older version. */
export const selectedAfterScan = (games: readonly ScannedGame[]): string[] =>
  games.filter((game) => !game.in_library && !game.copy_in_library && !game.older_version).map((game) => game.exe_path);

/** The library folder that is preselected: the default one when it is available. */
export const preselectCopyFolder = (folders: readonly LibraryFolder[]): string => {
  const available = folders.filter((folder) => folder.available);
  return (available.find((folder) => folder.is_default) ?? available[0])?.path ?? "";
};

export interface ImportCopySummary {
  /** Selected games that will be copied. */
  count: number;
  /** Selected games that stay in place, because their folder cannot be copied. */
  blocked: number;
  /** Bytes of the counted folders. */
  needed: number;
  /** A selected folder has no answer yet. */
  counting: boolean;
}

export const copySummary = (selected: readonly ScannedGame[], plans: ImportCopyPlans): ImportCopySummary => {
  const summary: ImportCopySummary = { count: 0, blocked: 0, needed: 0, counting: false };
  for (const game of selected) {
    const plan = plans[game.folder];
    if (plan?.problem) {
      summary.blocked += 1;
      continue;
    }
    summary.count += 1;
    if (typeof plan?.size_bytes === "number") summary.needed += plan.size_bytes;
    else summary.counting = true;
  }
  return summary;
};

/** Why the import cannot start with these copies, or "". An unknown free space blocks nothing. */
export const copySpaceProblem = (summary: ImportCopySummary, free: number | null): string =>
  free !== null && summary.needed > free
    ? `Not enough free space: the copies need ${formatBytes(summary.needed)}, and ${formatBytes(free)} is free. Select fewer games, another folder or "Keep in place".`
    : "";

/** "2 games to copy, 4.2 GB. 500.0 GB free." */
export const copySpaceText = (summary: ImportCopySummary, free: number | null): string => {
  if (!summary.count) return summary.blocked ? "No selected game can be copied. The games stay in place." : "";
  const size = summary.counting ? "counting the size…" : formatBytes(summary.needed);
  const room = free === null ? "Free space unknown." : `${formatBytes(free)} free.`;
  return `${summary.count} game${summary.count === 1 ? "" : "s"} to copy, ${size}${summary.counting ? "" : "."} ${room}`;
};

/** The note of a row whose folder cannot be copied, or "". */
export const copyRowNote = (plan: ImportCopyFolder | undefined): string =>
  plan?.problem ? `${plan.problem} This game stays in place.` : "";

/** The copies to start for the games that were added. The backend checks each folder again. */
export const copyItems = (
  added: readonly AddedImportGame[],
  games: readonly ScannedGame[],
  plans: ImportCopyPlans,
): ImportCopyItem[] => {
  const folders = new Map(games.map((game) => [game.exe_path, game.folder]));
  return added.flatMap(({ id, exe_path }) => {
    const folder = folders.get(exe_path);
    return folder && !plans[folder]?.problem ? [{ game_id: id, folder, exe_path }] : [];
  });
};

/** The toast after the import. `queued` counts the copies that run in the background. */
export const importedText = (added: number, queued: number): string => {
  const text = `Added ${added} game${added === 1 ? "" : "s"} to your library.`;
  if (!queued) return text;
  return `${text} ${queued === 1 ? "1 game is" : `${queued} games are`} copied in the background. Keep the original folder until the copies are done.`;
};

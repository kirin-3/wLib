// SPDX-License-Identifier: GPL-3.0-or-later
// Import folder with "Copy to library folder": which rows are copied, the space they need
// and why the import must wait. `plans` holds one backend answer for each scanned folder.
import { t, tCountPlain } from "../i18n/index.ts";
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
    ? t("add.import.no_space", { needed: formatBytes(summary.needed), free: formatBytes(free) })
    : "";

/** "2 games to copy, 4.2 GB. 500.0 GB free." */
export const copySpaceText = (summary: ImportCopySummary, free: number | null): string => {
  if (!summary.count) return summary.blocked ? t("add.import.no_selected_game") : "";
  const copy = summary.counting
    ? tCountPlain("add.import.to_copy_counting", summary.count)
    : tCountPlain("add.import.to_copy", summary.count, { size: formatBytes(summary.needed) });
  return `${copy} ${free === null ? t("add.import.free_unknown") : t("add.import.free", { size: formatBytes(free) })}`;
};

/** The note of a row whose folder cannot be copied, or "". */
export const copyRowNote = (plan: ImportCopyFolder | undefined): string =>
  plan?.problem ? `${plan.problem} ${t("add.import.stays_in_place")}` : "";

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
  const text = tCountPlain("add.import.added", added);
  if (!queued) return text;
  return `${text} ${tCountPlain("add.import.copied_in_background", queued)}`;
};

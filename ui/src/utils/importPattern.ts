// SPDX-License-Identifier: GPL-3.0-or-later
// Import folder with a folder pattern: what the review says about each row, and the names for the match.
// The backend sends the pattern fields only when the scan had a pattern.
import { t, tCount, tCountPlain } from "../i18n/index.ts";
import type { ScannedGame } from "../services/api.ts";
import { folderNameFromExePath } from "./gameMatch.ts";

/** "4 of 5 fit the pattern", or "" for a scan without a pattern. */
export const patternCountText = (games: readonly ScannedGame[]): string => {
  const read = games.filter((game) => game.fits_pattern !== undefined);
  if (!read.length) return "";
  const fitting = read.filter((game) => game.fits_pattern).length;
  if (fitting === read.length) return tCount("add.import.all_fit_the_pattern", read.length);
  return tCountPlain("add.import.fit_pattern", read.length, { fitting });
};

/** Why a row was read by a guess or starts unselected, or "". */
export const patternRowNote = (game: ScannedGame): string => {
  if (game.fits_pattern === false) return t("add.import.does_not_fit_the_pattern");
  return game.older_version ? t("add.import.older_version") : "";
};

/** The title and the folder name that find the game in the catalog. */
export const matchNameInput = (game: ScannedGame): { name: string; folder: string } => ({
  name: game.title,
  folder: game.match_folder || folderNameFromExePath(game.exe_path),
});

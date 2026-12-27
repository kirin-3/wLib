// SPDX-License-Identifier: GPL-3.0-or-later
// Browser-preview mock of the Import folder scan (scan_games_folder).
import type { ScannedGame, ScanGamesFolderResponse } from "../api";
import { importPatternError } from "../../utils/folderPattern";
import { readMockGames } from "./games";
import { readMockSettings } from "./settings";

type MockScanRow = Pick<ScannedGame, "title" | "version" | "engine" | "exe_path"> & Partial<ScannedGame>;

const dirname = (path: string): string => path.replace(/\/[^/]*$/, "");

/** The rows of `wlib-mock-scan-games`, or null for the built-in ones. */
const storedRows = (): MockScanRow[] | null => {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem("wlib-mock-scan-games") ?? "null");
    return Array.isArray(parsed) ? (parsed as MockScanRow[]) : null;
  } catch {
    return null;
  }
};

const guessedRows = (root: string): MockScanRow[] => [
  { title: "Eternum", version: "0.6", engine: "Ren'Py", exe_path: `${root}/Eternum-0.6-pc/Eternum.exe` },
  { title: "CelSector", version: "0.9.1", engine: "Ren'Py", exe_path: `${root}/CelSector-0.9.1-pc/CelSector.exe` },
  { title: "Quest", version: "1.2", engine: "RPGM", exe_path: `${root}/Quest-1.2/Game.exe` },
];

/** One row of every kind: two versions, a second developer, and a folder that does not fit. */
const patternRows = (root: string): MockScanRow[] => [
  { title: "Eternum", version: "0.8", developer: "Caribdis", engine: "Ren'Py", exe_path: `${root}/Caribdis/Eternum/0.8/Eternum.exe`, match_folder: "Eternum" },
  { title: "Eternum", version: "0.7", developer: "Caribdis", engine: "Ren'Py", exe_path: `${root}/Caribdis/Eternum/0.7/Eternum.exe`, match_folder: "Eternum", older_version: true },
  { title: "CelSector", version: "0.8", developer: "Dev_ One", engine: "Ren'Py", exe_path: `${root}/Dev_ One/CelSector/0.8/CelSector.exe`, match_folder: "CelSector" },
  { title: "Quest", version: "1.2", engine: "RPGM", exe_path: `${root}/Quest-1.2/Game.exe`, fits_pattern: false },
];

export const mockScanGamesFolder = (folder: unknown, pattern: unknown): ScanGamesFolderResponse => {
  const text = String(folder || "").trim();
  if (!text) return { success: false, mock: true, error: "Folder not found" };
  const typed = String(pattern || "").trim();
  const problem = typed ? importPatternError(typed) : "";
  if (problem) return { success: false, mock: true, error: problem, error_code: "invalid_pattern" };
  const root = text.replace(/\/+$/, "");
  const known = new Set(readMockGames().map((game) => game.exe_path));
  const libraries = readMockSettings().library_folders;
  const rows = storedRows() ?? (typed ? patternRows(root) : guessedRows(root));
  const games = rows.map((row): ScannedGame => {
    const { title, version, engine, exe_path } = row;
    const below = exe_path.startsWith(`${root}/`) ? exe_path.slice(root.length + 1) : "";
    // Without a pattern, a game is a direct subfolder.
    const game = row.folder ?? (below && !typed ? `${root}/${below.split("/")[0]!}` : dirname(exe_path));
    const in_library = known.has(exe_path);
    return {
      title, version, engine, exe_path, folder: game, in_library,
      copy_in_library: !in_library && !!below && libraries.some((library) => known.has(`${library}/${below}`)),
      ...(typed ? {
        developer: row.developer ?? "", fits_pattern: row.fits_pattern ?? true,
        match_folder: row.match_folder ?? "", older_version: row.older_version ?? false,
      } : {}),
    };
  });
  // "/games/huge" stands for a folder that is too large for a complete scan.
  return { success: true, mock: true, root, limit_reached: !!typed && root.endsWith("/huge"), games };
};

// SPDX-License-Identifier: GPL-3.0-or-later
// Browser-preview mock for the added files of a game (core/added_files.py).
//
// "wlib-mock-added-files" sets what the update window finds:
// - "files": 12 added files, all kept.
// - "one": one added file.
// - "mixed": 230 added files, one file that cannot be kept and two changed files.
// - "no-list": the version has no list of its files.
// - "unavailable": the check took too long.
// - "slow": as "files", after 1.5 seconds.
// - "error": the added files cannot be copied during the update.
// Without it, nothing was added. An ordinary launch target can keep no files.
import type { AddedGameFilesResponse, ArchiveInstallResponse } from "../api";
import { readMockLaunchTargets } from "./launchTargets";

const PATHS_SHOWN = 200;

const mode = (): string => {
  try {
    return localStorage.getItem("wlib-mock-added-files") ?? "";
  } catch {
    return "";
  }
};

const added = (count: number): string[] =>
  Array.from({ length: count }, (_, index) => `game/tl/german/scene_${String(index + 1).padStart(3, "0")}.rpy`);

const answer = (targetId: number | null): AddedGameFilesResponse => {
  const kind = mode();
  const target = readMockLaunchTargets().find((item) => item.id === targetId);
  const canKeep = !target || target.version_kind === "part";
  const count = { files: 12, slow: 12, error: 12, one: 1, mixed: 230 }[kind] ?? 0;
  const paths = added(count);
  const notKept = [...(canKeep ? [] : paths), ...(kind === "mixed" ? ["walkthrough.pdf"] : [])];
  const changed = kind === "mixed" ? ["game/options.rpy", "game/gui.rpy"] : [];
  return {
    success: true,
    status: kind === "no-list" ? "no_list" : kind === "unavailable" ? "unavailable" : "ok",
    timed_out: kind === "unavailable",
    can_keep: canKeep,
    count: canKeep ? count : 0,
    size: canKeep ? count * 18_400 : 0,
    files: canKeep ? paths.slice(0, PATHS_SHOWN) : [],
    changed_count: changed.length,
    changed,
    not_kept_count: notKept.length,
    not_kept: notKept.slice(0, PATHS_SHOWN),
  };
};

export const mockAddedGameFiles = async (targetId: unknown): Promise<AddedGameFilesResponse> => {
  if (mode() === "slow") await new Promise((resolve) => setTimeout(resolve, 1500));
  return answer(typeof targetId === "number" ? targetId : null);
};

/** What the install answers about the added files of the version it replaced. */
export const mockKeptFiles = (
  targetId: unknown,
  keep: unknown,
  fromVersion: string,
): Pick<ArchiveInstallResponse, "added_files_kept" | "added_files_mod" | "added_files_error"> => {
  const { count } = answer(typeof targetId === "number" ? targetId : null);
  if (!count || keep === false) return { added_files_kept: 0, added_files_mod: "", added_files_error: "" };
  if (mode() === "error") {
    return {
      added_files_kept: 0,
      added_files_mod: "",
      added_files_error: "Could not copy the added files to the new version: There is not enough free space for the added files.",
    };
  }
  return { added_files_kept: count, added_files_mod: `Added files from ${fromVersion || "the previous version"}`, added_files_error: "" };
};

// SPDX-License-Identifier: GPL-3.0-or-later
// Texts about the files that the user added to a game by hand, for the update
// window (components/AddedFilesSection.vue) and its result.
import type { AddedGameFilesResponse, OldVersionChoice } from "../services/api";
import { formatBytes } from "./gameFiles.ts";
import { turnedOffText } from "./gameMods.ts";

export interface AddedFilesList {
  kind: "added" | "not-kept" | "changed";
  text: string;
  paths: string[];
  /** Paths that the list leaves out. */
  more: number;
}

const were = (count: number, noun: string): string => (count === 1 ? `1 ${noun} was` : `${count} ${noun}s were`);
const removes = (oldVersion: OldVersionChoice): boolean => oldVersion === "remove";

/** The window shows something about added files. */
export function hasAddedFilesInfo(check: AddedGameFilesResponse): boolean {
  return check.status !== "ok" || check.count + check.changed_count + check.not_kept_count > 0;
}

/** What happens to the added files with this answer and this choice for the old version. */
export function addedFilesOutcome(keep: boolean, count: number, oldVersion: OldVersionChoice): { text: string; warning: boolean } {
  const they = count === 1 ? "It" : "They";
  if (keep) {
    return { text: `${they} will be kept as a mod that is turned off. You can turn it on in the Mods tab after the update.`, warning: false };
  }
  if (removes(oldVersion)) return { text: `${they} will be deleted with the old version.`, warning: true };
  const verb = count === 1 ? "stays" : "stay";
  const where = oldVersion === "leave" ? "old folder" : "previous version";
  return { text: `${they} ${verb} in the ${where} only.`, warning: false };
}

/** The three lists of the window, without the empty ones. */
export function addedFilesLists(check: AddedGameFilesResponse, oldVersion: OldVersionChoice): AddedFilesList[] {
  const lists: AddedFilesList[] = [];
  const add = (kind: AddedFilesList["kind"], count: number, paths: string[], text: string) => {
    if (count) lists.push({ kind, text, paths, more: Math.max(0, count - paths.length) });
  };
  add("added", check.count, check.files, `${were(check.count, "file")} added to this version (${formatBytes(check.size)}).`);
  const lost = removes(oldVersion) ? " and will be deleted with the old version" : "";
  const notKept = `${check.not_kept_count === 1 ? "is" : "are"} not kept${lost}`;
  add(
    "not-kept",
    check.not_kept_count,
    check.not_kept,
    check.can_keep
      ? `${check.not_kept_count === 1 ? "1 added file" : `${check.not_kept_count} added files`} ${notKept}: a mod cannot hold links or files outside the game's own folder.`
      : `${were(check.not_kept_count, "file")} added to this launch target and ${notKept}: it has no Mods tab.`,
  );
  add(
    "changed",
    check.changed_count,
    check.changed,
    `${were(check.changed_count, "game file")} changed after the install. ${check.changed_count === 1 ? "This change is" : "These changes are"} not kept.`,
  );
  return lists;
}

/** The line for a version whose added files are not known, or "". The advice is only for an old version that will be removed. */
export function undetectedText(check: AddedGameFilesResponse, oldVersion: OldVersionChoice, canKeepOldVersion: boolean): string {
  if (check.status === "ok") return "";
  // The update looks only where it can keep the files.
  const again = check.can_keep ? " wLib looks for added files again during the update." : "";
  const reason =
    check.status === "no_list"
      ? "wLib cannot tell which files were added to this version, because it has no list of its original files."
      : check.timed_out
        ? `The files of this version could not be checked in time.${again}`
        : `The files of this version could not be read.${again}`;
  if (!removes(oldVersion)) return reason;
  const advice = canKeepOldVersion ? "choose “Keep as previous version”" : "untick “Remove old version”";
  return `${reason} If you added files, ${advice}.`;
}

interface KeptResult {
  added_files_kept?: number | undefined;
  added_files_error?: string | undefined;
  mods_turned_off?: number | undefined;
  kept_old_folder_reason?: string | undefined;
}

/** "12 added files are in the Mods tab, turned off." */
const keptText = (count: number): string =>
  count === 1 ? "1 added file is in the Mods tab, turned off." : `${count} added files are in the Mods tab, turned off.`;

/** The result lines of the window. The reason for a kept folder can already hold the error. */
export function addedFilesResultLines(result: KeptResult): string[] {
  const kept = result.added_files_kept ?? 0;
  const error = (result.added_files_error ?? "").trim();
  return [
    ...(kept ? [keptText(kept)] : []),
    ...(error && !(result.kept_old_folder_reason ?? "").includes(error) ? [error] : []),
  ];
}

/** The one toast about mods after an update, or "". */
export function updateModsToast(result: KeptResult): string {
  const kept = result.added_files_kept ?? 0;
  const off = result.mods_turned_off ?? 0;
  if (!off) return kept ? keptText(kept) : "";
  if (!kept) return `${turnedOffText(off)} after the update.`;
  return `${turnedOffText(off)} after the update. ${keptText(kept)}`;
}

// SPDX-License-Identifier: GPL-3.0-or-later
// Texts about the files that the user added to a game by hand, for the update
// window (components/AddedFilesSection.vue) and its result.
import { t, tCount, tCountPlain } from "../i18n/index.ts";
import type { AddedGameFilesResponse, OldVersionChoice } from "../services/api";
import { formatBytes } from "./gameFiles.ts";

export interface AddedFilesList {
  kind: "added" | "not-kept" | "changed";
  text: string;
  paths: string[];
  /** Paths that the list leaves out. */
  more: number;
}

const removes = (oldVersion: OldVersionChoice): boolean => oldVersion === "remove";

/** The window shows something about added files. */
export function hasAddedFilesInfo(check: AddedGameFilesResponse): boolean {
  return check.status !== "ok" || check.count + check.changed_count + check.not_kept_count > 0;
}

/** What happens to the added files with this answer and this choice for the old version. */
export function addedFilesOutcome(keep: boolean, count: number, oldVersion: OldVersionChoice): { text: string; warning: boolean } {
  if (keep) {
    return { text: tCount("game.added_files.kept_as_mod", count), warning: false };
  }
  if (removes(oldVersion)) return { text: tCount("game.added_files.deleted_with_old", count), warning: true };
  return {
    text: oldVersion === "leave"
      ? tCount("game.added_files.stays_in_old_folder", count)
      : tCount("game.added_files.stays_in_previous", count),
    warning: false,
  };
}

/** The three lists of the window, without the empty ones. */
export function addedFilesLists(check: AddedGameFilesResponse, oldVersion: OldVersionChoice): AddedFilesList[] {
  const lists: AddedFilesList[] = [];
  const add = (kind: AddedFilesList["kind"], count: number, paths: string[], text: string) => {
    if (count) lists.push({ kind, text, paths, more: Math.max(0, count - paths.length) });
  };
  add("added", check.count, check.files, tCountPlain("game.added_files.added_to_version", check.count, { size: formatBytes(check.size) }));
  const lost = removes(oldVersion);
  const notKept = check.not_kept_count;
  add(
    "not-kept",
    notKept,
    check.not_kept,
    check.can_keep
      ? lost
        ? tCountPlain("game.added_files.links_deleted", notKept)
        : tCountPlain("game.added_files.links_not_kept", notKept)
      : lost
        ? tCountPlain("game.added_files.no_mods_tab_deleted", notKept)
        : tCountPlain("game.added_files.no_mods_tab", notKept),
  );
  add(
    "changed",
    check.changed_count,
    check.changed,
    tCountPlain("game.added_files.changed_after_install", check.changed_count),
  );
  return lists;
}

/** The line for a version whose added files are not known, or "". The advice is only for an old version that will be removed. */
export function undetectedText(check: AddedGameFilesResponse, oldVersion: OldVersionChoice, canKeepOldVersion: boolean): string {
  if (check.status === "ok") return "";
  const noList = check.status === "no_list";
  const reason = noList
    ? t("game.added_files.no_list")
    : check.timed_out
      ? t("game.added_files.timed_out")
      : t("game.added_files.unreadable");
  return [
    reason,
    // The update looks only where it can keep the files.
    ...(!noList && check.can_keep ? [t("game.added_files.looks_again")] : []),
    ...(removes(oldVersion) ? [canKeepOldVersion
      ? t("game.added_files.advice_keep")
      : t("game.added_files.advice_untick")] : []),
  ].join(" ");
}

interface KeptResult {
  added_files_kept?: number | undefined;
  added_files_error?: string | undefined;
  mods_turned_off?: number | undefined;
  kept_old_folder_reason?: string | undefined;
}

/** "12 added files are in the Mods tab, turned off." */
const keptText = (count: number): string =>
  tCountPlain("game.added_files.in_mods_tab", count);

const modsOffText = (count: number): string =>
  tCountPlain("game.added_files.mods_off_after", count);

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
  if (!kept) return modsOffText(off);
  return `${modsOffText(off)} ${keptText(kept)}`;
}

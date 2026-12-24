// SPDX-License-Identifier: GPL-3.0-or-later
// Texts of Settings, "Data folder", and the hand-over to the Sync page.
import type { DataFolderInfo, DataFolderPlan } from "../services/api";
import type { ConfirmOptions } from "./confirm.ts";
import { formatBytes } from "./gameFiles.ts";

const EXPOSED = " This folder does not limit its files to you: other users of this computer may be able to read your saved logins.";

/** The question before wLib restarts with another data folder. */
export const dataFolderQuestion = (plan: Pick<DataFolderPlan, "action" | "target" | "bytes" | "exposed">): ConfirmOptions => {
  const exposed = plan.exposed ? EXPOSED : "";
  if (plan.action === "use") {
    return {
      title: "Use the library in this folder?",
      message:
        `${plan.target} already holds a wLib library. wLib restarts with that library. `
        + `It copies and merges nothing, and your current data stays where it is.${exposed}`,
      confirmLabel: "Use it and restart",
    };
  }
  return {
    title: "Move wLib's data?",
    message:
      `wLib closes, moves ${formatBytes(plan.bytes)} to ${plan.target}, and starts again. `
      + `It checks the copy before it uses the new folder, and deletes the old copy only after that.${exposed}`,
    confirmLabel: "Move and restart",
  };
};

/** Where files of the old folder are left; "" when there are none. */
export const dataFolderLeftText = (info: Pick<DataFolderInfo, "left_in" | "left" | "left_count" | "left_kept">): string => {
  if (!info.left_in || info.left_count < 1) return "";
  if (info.left_kept) return `Another wLib used the library in ${info.left_in} in the meantime, so wLib left that folder as it is.`;
  const names = info.left.slice(0, 3).join(", ");
  const more = info.left_count - Math.min(3, info.left.length);
  return (
    `wLib could not delete ${info.left_count} ${info.left_count === 1 ? "file" : "files"} in ${info.left_in}`
    + `${names ? ` (${names}${more > 0 ? `, and ${more} more` : ""})` : ""}. It tries again at the next start.`
  );
};

/** What the start after a change says; null when there is nothing to say. */
export const dataFolderToast = (
  info: Pick<DataFolderInfo, "result" | "error" | "path" | "left_in" | "left" | "left_count" | "left_kept">,
): { title: string; message: string; type: "success" | "error" | "info" } | null => {
  const left = dataFolderLeftText(info);
  switch (info.result) {
    case "done":
      return { title: "Data folder changed", message: [`wLib's data is now in ${info.path}.`, left].filter(Boolean).join(" "), type: left ? "info" : "success" };
    case "used":
      return { title: "Data folder changed", message: `wLib now uses the library in ${info.path}.`, type: "success" };
    case "cancelled":
      return { title: "Move cancelled", message: [`wLib's data stays in ${info.path}.`, left].filter(Boolean).join(" "), type: "info" };
    case "failed":
      return { title: "Data folder not changed", message: [info.error, `wLib still uses ${info.path}.`, left].filter(Boolean).join(" "), type: "error" };
    default:
      return left ? { title: "Old data folder", message: left, type: "info" } : null;
  }
};

// Why the last change failed, for the field in Settings. The message at the start
// is gone after some seconds, and the backend then forgets the result.
export interface DataFolderFailure { error: string; wanted: string }
let failure: DataFolderFailure | null = null;
export const rememberDataFolderFailure = (info: Pick<DataFolderInfo, "result" | "error" | "wanted">): void => {
  if (info.result) failure = info.result === "failed" ? { error: info.error, wanted: info.wanted } : null;
};
export const dataFolderFailure = (): DataFolderFailure | null => failure;
/** For a page that was unloaded in the tray (utils/pageResume.ts). */
export const restoreDataFolderFailure = (value: unknown): void => {
  const kept = value as Partial<DataFolderFailure> | null;
  if (typeof kept?.error === "string" && typeof kept.wanted === "string") failure = { error: kept.error, wanted: kept.wanted };
};
export const forgetDataFolderFailure = (): void => {
  failure = null;
};

// The folder that Settings refused because it is on a network drive. The Sync
// page offers it once; nothing syncs before the user confirms it there.
let suggestedSyncFolder = "";
export const suggestSyncFolder = (folder: string): void => {
  suggestedSyncFolder = folder.trim();
};
export const takeSuggestedSyncFolder = (): string => {
  const folder = suggestedSyncFolder;
  suggestedSyncFolder = "";
  return folder;
};

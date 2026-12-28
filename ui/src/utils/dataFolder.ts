// SPDX-License-Identifier: GPL-3.0-or-later
// Texts of Settings, "Data folder", and the hand-over to the Sync page.
import { t, tCountPlain } from "../i18n/index.ts";
import type { DataFolderInfo, DataFolderPlan } from "../services/api";
import type { ConfirmOptions } from "./confirm.ts";
import { formatBytes } from "./gameFiles.ts";

const EXPOSED = t("settings.data_folder.exposed");
const sentences = (...texts: string[]) => texts.filter(Boolean).join(" ");

/** The question before wLib restarts with another data folder. */
export const dataFolderQuestion = (plan: Pick<DataFolderPlan, "action" | "target" | "bytes" | "exposed">): ConfirmOptions => {
  const exposed = plan.exposed ? EXPOSED : "";
  if (plan.action === "use") {
    return {
      title: t("settings.data_folder.data_folder_question.title"),
      message:
        sentences(t("settings.data_folder.use_message", { folder: plan.target }), exposed),
      confirmLabel: t("settings.data_folder.data_folder_question.confirm_button"),
    };
  }
  return {
    title: t("settings.data_folder.data_folder_question.move_wlibs_data"),
    message:
      sentences(t("settings.data_folder.move_message", { size: formatBytes(plan.bytes), folder: plan.target }), exposed),
    confirmLabel: t("settings.data_folder.data_folder_question.move_and_restart"),
  };
};

/** Where files of the old folder are left; "" when there are none. */
export const dataFolderLeftText = (info: Pick<DataFolderInfo, "left_in" | "left" | "left_count" | "left_kept">): string => {
  if (!info.left_in || info.left_count < 1) return "";
  if (info.left_kept) return t("settings.data_folder.another_wlib_used_the_library", { left_in: info.left_in });
  const names = info.left.slice(0, 3).join(t("common.list_separator"));
  const more = info.left_count - Math.min(3, info.left.length);
  const values = { folder: info.left_in, names, more };
  if (names && more > 0) return tCountPlain("settings.data_folder.left_names_more", info.left_count, values);
  if (names) return tCountPlain("settings.data_folder.left_names", info.left_count, values);
  return tCountPlain("settings.data_folder.left", info.left_count, values);
};

/** What the start after a change says; null when there is nothing to say. */
export const dataFolderToast = (
  info: Pick<DataFolderInfo, "result" | "error" | "path" | "left_in" | "left" | "left_count" | "left_kept">,
): { title: string; message: string; type: "success" | "error" | "info" } | null => {
  const left = dataFolderLeftText(info);
  switch (info.result) {
    case "done":
      return { title: t("settings.data_folder.data_folder_toast.title"), message: [t("settings.data_folder.wlibs_data_is_now", { path: info.path }), left].filter(Boolean).join(" "), type: left ? "info" : "success" };
    case "used":
      return { title: t("settings.data_folder.data_folder_toast.title"), message: t("settings.data_folder.data_folder_toast.message", { path: info.path }), type: "success" };
    case "cancelled":
      return { title: t("settings.data_folder.data_folder_toast.move_cancelled"), message: [t("settings.data_folder.wlibs_data_stays", { path: info.path }), left].filter(Boolean).join(" "), type: "info" };
    case "failed":
      return { title: t("settings.data_folder.data_folder_toast.data_folder_not_changed"), message: [info.error, t("settings.data_folder.wlib_still_uses", { path: info.path }), left].filter(Boolean).join(" "), type: "error" };
    default:
      return left ? { title: t("settings.data_folder.data_folder_toast.old_data_folder"), message: left, type: "info" } : null;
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

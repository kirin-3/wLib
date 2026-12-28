// SPDX-License-Identifier: GPL-3.0-or-later
import { t, tCountPlain } from "../i18n/index.ts";
import type { SaveBackupMovePlan, SaveBackupMoveStatus } from "../services/api";
import type { ConfirmOptions } from "./confirm.ts";
import { formatBytes } from "./gameFiles.ts";

/** The question before the folder changes, or null when there is nothing to ask. */
export const backupMoveQuestion = (plan: Pick<SaveBackupMovePlan, "available" | "count" | "bytes" | "folder">): ConfirmOptions | null => {
  if (!plan.available) {
    return {
      title: t("settings.save_backups.backup_move_question.title"),
      message:
        t("settings.save_backups.switch_message"),
      confirmLabel: t("settings.save_backups.backup_move_question.confirm_button"),
    };
  }
  if (plan.count < 1) return null;
  const values = { size: formatBytes(plan.bytes), folder: plan.folder };
  return {
    title: t("settings.save_backups.backup_move_question.move_save_backups"),
    message:
      plan.folder
        ? tCountPlain("settings.save_backups.move_message", plan.count, values)
        : tCountPlain("settings.save_backups.move_home_message", plan.count, values),
    confirmLabel: t("common.button.move"),
  };
};

/** The progress line of a running move; `percent` is null when there is no bar. */
export const backupMoveText = (
  status: Pick<SaveBackupMoveStatus, "phase" | "done" | "total">,
): { text: string; percent: number | null } => {
  switch (status.phase) {
    case "copying": {
      const percent = status.total > 0 ? Math.min(100, Math.floor((status.done / status.total) * 100)) : 100;
      return { text: t("settings.save_backups.moving_save_backups", { done: formatBytes(status.done), total: formatBytes(status.total) }), percent };
    }
    case "cleaning":
      return { text: t("settings.save_backups.deleting_the_old_copies"), percent: null };
    case "undoing":
      return { text: t("settings.save_backups.removing_the_new_copies"), percent: null };
    case "recovering":
      return { text: t("settings.save_backups.finishing_an_earlier_move"), percent: null };
    default:
      return { text: t("settings.save_backups.checking_the_save_backups"), percent: null };
  }
};

/** The `wlib-save-backup-move` event: a move that the user started has ended. */
export type SaveBackupMoveEnd = Pick<SaveBackupMoveStatus, "number" | "result" | "error" | "pending" | "folder">;

/** What the end of a move says on any page; null when the Settings row shows it. */
export const backupMoveToast = (
  end: Pick<SaveBackupMoveEnd, "result" | "error" | "pending">,
  rowVisible: boolean,
): { title: string; message: string; type: "success" | "error" | "info" } | null => {
  switch (end.result) {
    case "failed":
      return rowVisible
        ? null
        : { title: t("settings.save_backups.backup_move_toast.title"), message: t("settings.save_backups.old_folder_is_still", { reason: end.error }).trim(), type: "error" };
    case "cancelled":
      return { title: t("settings.save_backups.backup_move_toast.move_cancelled"), message: t("settings.save_backups.backup_move_toast.message"), type: "info" };
    case "done":
      return {
        title: t("settings.save_backups.backup_move_toast.save_backup_folder_changed"),
        message: end.pending
          ? t("settings.save_backups.backup_move_toast.new_save_backups_go_there_some")
          : t("settings.save_backups.backup_move_toast.new_save_backups_go_there"),
        type: "success",
      };
    default:
      return null;
  }
};

/** Shared by the Settings row and App.vue, so that one failure shows in one place. */
export const backupMoveView = {
  /** The Settings row is on the screen. */
  rowVisible: (): boolean => false,
  /** The last move whose failure the user has answered. */
  answered: 0,
};

// SPDX-License-Identifier: GPL-3.0-or-later
import type { SaveBackupMovePlan, SaveBackupMoveStatus } from "../services/api";
import type { ConfirmOptions } from "./confirm.ts";
import { formatBytes } from "./gameFiles.ts";

/** The question before the folder changes, or null when there is nothing to ask. */
export const backupMoveQuestion = (plan: Pick<SaveBackupMovePlan, "available" | "count" | "bytes" | "folder">): ConfirmOptions | null => {
  if (!plan.available) {
    return {
      title: "Switch without moving the backups?",
      message:
        "The current save backup folder is not available, so its backups cannot be moved. "
        + "wLib does not delete them, but it lists them again only when you choose that folder again.",
      confirmLabel: "Switch",
    };
  }
  if (plan.count < 1) return null;
  const backups = `${plan.count} save backup${plan.count === 1 ? "" : "s"} (${formatBytes(plan.bytes)})`;
  return {
    title: "Move save backups?",
    message:
      `wLib moves ${backups} to ${plan.folder || "its data folder"}. `
      + "It checks each copy before it deletes the old one. "
      + "Until the move ends, you cannot back up, import or restore saves.",
    confirmLabel: "Move",
  };
};

/** The progress line of a running move; `percent` is null when there is no bar. */
export const backupMoveText = (
  status: Pick<SaveBackupMoveStatus, "phase" | "done" | "total">,
): { text: string; percent: number | null } => {
  switch (status.phase) {
    case "copying": {
      const percent = status.total > 0 ? Math.min(100, Math.floor((status.done / status.total) * 100)) : 100;
      return { text: `Moving save backups… ${formatBytes(status.done)} of ${formatBytes(status.total)}`, percent };
    }
    case "cleaning":
      return { text: "Deleting the old copies…", percent: null };
    case "undoing":
      return { text: "Removing the new copies…", percent: null };
    case "recovering":
      return { text: "Finishing an earlier move…", percent: null };
    default:
      return { text: "Checking the save backups…", percent: null };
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
        : { title: "Save backups not moved", message: `${end.error} The old folder is still in use.`.trim(), type: "error" };
    case "cancelled":
      return { title: "Move cancelled", message: "The save backups stay in the old folder.", type: "info" };
    case "done":
      return {
        title: "Save backup folder changed",
        message: end.pending
          ? "New save backups go there. Some old copies are still in the old folder. wLib deletes them at the next start."
          : "New save backups go there.",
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

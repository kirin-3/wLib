// SPDX-License-Identifier: GPL-3.0-or-later
// Browser mock of the save backup folder and its move. Two localStorage keys
// switch its cases: `wlib-mock-save-backup-missing` = "1" (the drive of the
// folder in use is not connected) and `wlib-mock-save-backup-move` = JSON
// { count, bytes, ms, error } (the backups that move, the time, a failure).
import type { ApiErrorResult, SaveBackupMovePlan, SaveBackupMoveStatus } from "../api";
import { isRecord } from "./games";
import { mockSaveBackupsAvailable } from "./saveBackupsAvailable";
import { readMockSettings, writeMockSettings } from "./settings";

const IDLE = { running: false, phase: "", done: 0, total: 0, can_cancel: false, result: "", error: "", pending: false, number: 0, wanted: "" } as const;
type Progress = Omit<SaveBackupMoveStatus, "success" | "folder" | "available">;

let progress: Progress = { ...IDLE };
let timer = 0;

export const mockBackupsMoving = (): boolean => progress.running;

const options = (): { count: number; bytes: number; ms: number; error: string } => {
  let raw: unknown = {};
  try {
    raw = JSON.parse(localStorage.getItem("wlib-mock-save-backup-move") || "{}");
  } catch {
    // The defaults below.
  }
  const source = isRecord(raw) ? raw : {};
  return {
    count: Number(source.count ?? 12),
    bytes: Number(source.bytes ?? 48 * 1024 * 1024),
    ms: Number(source.ms ?? 1500),
    error: String(source.error ?? ""),
  };
};

const folderError = (folder: string): string => {
  if (!folder) return "";
  if (!/^(\/|[A-Za-z]:\\)/.test(folder)) return "The save backup folder must be an absolute path";
  if (folder.includes("missing")) return "This folder does not exist.";
  const library = readMockSettings().library_folders.find((path) => folder === path || folder.startsWith(`${path}/`));
  return library ? `This folder is inside your library folder (${library})` : "";
};

const plan = (folder: string): SaveBackupMovePlan | ApiErrorResult => {
  const error = folderError(folder);
  if (error) return { success: false, error };
  const available = mockSaveBackupsAvailable();
  const same = available && folder === readMockSettings().save_backup_folder;
  const { count, bytes } = available && !same ? options() : { count: 0, bytes: 0 };
  return { success: true, folder, same, available, count, bytes };
};

const setFolder = (folder: string): void => {
  localStorage.removeItem("wlib-mock-save-backup-missing");
  writeMockSettings({ ...readMockSettings(), save_backup_folder: folder });
};

/** Ends the move and tells the page, like the backend. */
const end = (result: "done" | "cancelled" | "failed", error = ""): void => {
  window.clearInterval(timer);
  const { number, wanted } = progress;
  progress = { ...IDLE, number, wanted, result, error };
  const detail = { number, result, error, pending: false, folder: wanted };
  window.setTimeout(() => window.dispatchEvent(new CustomEvent("wlib-save-backup-move", { detail })));
};

const start = (folder: string): void => {
  const { bytes, count, ms, error } = options();
  const total = mockSaveBackupsAvailable() && count > 0 ? bytes : 0;
  const move = { number: progress.number + 1, wanted: folder };
  progress = { ...IDLE, ...move };
  if (!total) {
    setFolder(folder);
    end("done");
    return;
  }
  const steps = 10;
  progress = { ...IDLE, ...move, running: true, phase: "copying", total, can_cancel: true };
  timer = window.setInterval(() => {
    progress = { ...progress, done: Math.min(total, progress.done + total / steps) };
    if (error && progress.done >= total / 2) {
      end("failed", error);
    } else if (progress.done >= total) {
      setFolder(folder);
      end("done");
    }
  }, ms / steps);
};

export const mockSaveBackupFolder = (method: string, args: unknown[]): unknown => {
  const folder = String(args[0] ?? "").trim();
  switch (method) {
    case "plan_save_backup_move":
      return plan(folder);
    case "start_save_backup_move": {
      const checked = plan(folder);
      if (checked.success === false) return checked;
      if (progress.running) return { success: false, error: "Save backups are being moved", error_code: "busy" };
      start(folder);
      return { success: true, mock: true };
    }
    case "cancel_save_backup_move":
      if (!progress.can_cancel) return { success: false, error: "The move cannot be cancelled now" };
      end("cancelled");
      return { success: true, mock: true };
    default:
      return {
        success: true,
        ...progress,
        folder: readMockSettings().save_backup_folder,
        available: mockSaveBackupsAvailable(),
      } satisfies SaveBackupMoveStatus;
  }
};

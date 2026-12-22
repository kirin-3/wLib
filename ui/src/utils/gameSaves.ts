// SPDX-License-Identifier: GPL-3.0-or-later
import type { GameSaveBackup } from "../services/api";
import { dayTimeText } from "./dateText.ts";

/** Retention can delete older backups. Never round or clamp an edit into a policy. */
export function parseBackupLimit(draft: string): number | null {
  return /^[1-9][0-9]?$/.test(draft.trim()) ? Number(draft) : null;
}

export interface SaveActionInput {
  effective: string;
  effectiveExists: boolean;
  // detected folders that may be used automatically (the game folder is not)
  eligibleDetected: number;
  // every detected folder, including ones listed only as leads
  detected: number;
  busy: boolean;
}

export interface SaveActionState {
  canOpen: boolean;
  canBackup: boolean;
  canImport: boolean;
  canRestore: boolean;
  // Why actions are disabled, or "" when nothing needs explaining.
  message: string;
}

export const getSaveActionState = (input: SaveActionInput): SaveActionState => {
  const { effective, effectiveExists, eligibleDetected, detected, busy } = input;
  const none = { canOpen: false, canBackup: false, canImport: false, canRestore: false };
  if (busy) {
    return { ...none, message: "A save operation is running. Please wait." };
  }
  if (!effective) {
    return {
      ...none,
      message:
        eligibleDetected > 1
          ? "Several folders were found. Choose one to back up or import saves."
          : detected > 0
            ? 'Choose "Use this" on a folder above, or choose the folder where this game keeps its saves.'
            : "No saves folder was found. Choose the folder where this game keeps its saves.",
    };
  }
  if (!effectiveExists) {
    // Importing creates the folder; there is nothing to open or back up yet.
    return {
      ...none,
      canImport: true,
      canRestore: true,
      message: "This folder does not exist yet. Import or restore will create it.",
    };
  }
  return { canOpen: true, canBackup: true, canImport: true, canRestore: true, message: "" };
};

const BACKUP_NAME = /^(\d{4})-(\d{2})-(\d{2})_(\d{2})-(\d{2})-(\d{2})(?:-(\d+))?$/;

// A folder name is a local time. "2026-10-23_12-00-00" -> "Oct 23, 2026, 12:00:00 PM";
// a second backup in the same second shows "(2)".
export const formatBackupLabel = (name: string, locale?: string): string => {
  const match = BACKUP_NAME.exec(name);
  if (!match) return name;
  const [, year, month, day, hour, minute, second, suffix] = match;
  const label = dayTimeText(`${year}-${month}-${day}T${hour}:${minute}:${second}`, { seconds: true, ...(locale ? { locale } : {}) });
  return suffix ? `${label} (${Number(suffix) + 1})` : label;
};

const plainVersion = (version: string | undefined): string => (version ?? "").trim().replace(/^v(?=\d)/i, "");

const BACKUP_REASONS: Record<string, string> = {
  manual: "Made by you",
  restore: "Before a restore",
  import: "Before an import",
  version_switch: "Before a version switch",
  uninstall: "Before an uninstall",
  save_edit: "Before a save edit",
};

/**
 * Why a backup was made and the game version at that time: "Before a restore ·
 * version 0.9". Older backups have no recorded reason, and an unknown one can
 * come from a newer wLib: both show only what is known.
 */
export const backupReasonText = (backup: Omit<GameSaveBackup, "name">): string => {
  const version = plainVersion(backup.version);
  const next = plainVersion(backup.next_version);
  if (backup.kind === "version_switch" && version && next) return `Before the switch from version ${version} to ${next}`;
  return [
    (backup.kind && Object.hasOwn(BACKUP_REASONS, backup.kind) && BACKUP_REASONS[backup.kind]) || "",
    version ? `version ${version}` : "",
  ].filter(Boolean).join(" · ");
};

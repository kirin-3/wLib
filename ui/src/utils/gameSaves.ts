// SPDX-License-Identifier: GPL-3.0-or-later
import { t, tCountPlain } from "../i18n/index.ts";
import type { GameSaveBackup, SaveBackupKeep } from "../services/api";
import { dayTimeText } from "./dateText.ts";

/** Retention can delete older backups. Never round or clamp an edit into a policy. */
export function parseBackupLimit(draft: string): number | null {
  return /^[1-9][0-9]?$/.test(draft.trim()) ? Number(draft) : null;
}

/** The numbers that Settings offers for a save backup limit; any other one is "Custom…". */
export const KEEP_PRESETS = [1, 3, 5, 10, 20];
/** How many automatic backups wLib keeps per game when nothing is set. */
export const AUTO_KEEP_DEFAULT = 5;

/** What the backup list says about the limits: "All backups are kept." and so on. */
export const keepText = (keep: SaveBackupKeep, autoKeep: SaveBackupKeep, automatic: boolean): string => {
  if (!automatic) {
    return keep === "all" ? t("tools.saves.all_kept") : t("tools.saves.newest_kept", { number: keep });
  }
  return t("tools.saves.both_kept", {
    automatic: autoKeep === "all" ? t("tools.saves.all_automatic")
      : tCountPlain("tools.saves.newest_automatic", autoKeep),
    others: keep === "all" ? t("tools.saves.all_others")
      : tCountPlain("tools.saves.newest_others", keep),
  });
};

/** Why "Back up saves after playing" does nothing for this game, or "". */
export const autoBackupNote = (autoBackup: boolean, effective: string): string =>
  autoBackup && !effective
    ? t("tools.saves.auto_needs_folder")
    : "";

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
    return { ...none, message: t("tools.saves.busy") };
  }
  if (!effective) {
    return {
      ...none,
      message:
        eligibleDetected > 1
          ? t("tools.saves.several_folders")
          : detected > 0
            ? t("tools.saves.use_or_choose")
            : t("tools.saves.no_folder"),
    };
  }
  if (!effectiveExists) {
    // Importing creates the folder; there is nothing to open or back up yet.
    return {
      ...none,
      canImport: true,
      canRestore: true,
      message: t("tools.saves.folder_missing"),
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
  manual: t("tools.saves.reason.manual"),
  restore: t("tools.saves.reason.restore"),
  import: t("tools.saves.reason.import"),
  version_switch: t("tools.saves.reason.version_switch"),
  uninstall: t("tools.saves.reason.uninstall"),
  save_edit: t("tools.saves.reason.save_edit"),
  session: t("tools.saves.reason.session"),
};

/**
 * Why a backup was made and the game version at that time: "Before a restore ·
 * version 0.9". Older backups have no recorded reason, and an unknown one can
 * come from a newer wLib: both show only what is known.
 */
export const backupReasonText = (backup: Omit<GameSaveBackup, "name">): string => {
  const version = plainVersion(backup.version);
  const next = plainVersion(backup.next_version);
  if (backup.kind === "version_switch" && version && next) return t("tools.saves.reason.switch_versions", { version, next });
  return [
    (backup.kind && Object.hasOwn(BACKUP_REASONS, backup.kind) && BACKUP_REASONS[backup.kind]) || "",
    version ? t("tools.saves.version", { version }) : "",
  ].filter(Boolean).join(" · ");
};

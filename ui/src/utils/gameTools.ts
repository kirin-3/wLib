// SPDX-License-Identifier: GPL-3.0-or-later
import { formatFixed, t, tCountPlain } from "../i18n/index.ts"
import type {
  GameToolStatus,
  RenpyArchive,
  RenpyConsoleState,
  RenpyExtractMode,
  RgssToolsState,
  RpgmToolsState,
  UrmStatusResponse,
} from "../services/api";

export interface ToolProgressInput {
  running: boolean;
  done: number;
  total: number;
  current: string;
}

export interface ToolActionState {
  enabled: boolean;
  // Why the action is disabled, or "" when nothing needs explaining.
  message: string;
}

// A long run that started before this tab was shown can be re-attached to.
export type ResumableToolAction = "extract" | "decrypt" | "bepinex_install" | "decensor_scan" | "decensor_install" | "decensor_next";

// Long runs whose progress and Cancel the tab shows again when it is reopened.
export const getResumableToolAction = (status: GameToolStatus): ResumableToolAction | "" => {
  if (!status.running) return "";
  switch (status.action) {
    case "extract":
    case "decrypt":
    case "bepinex_install":
    case "decensor_scan":
    case "decensor_install":
    case "decensor_next":
      return status.action;
    default:
      return "";
  }
};

// The developer checkbox is a pending choice while the console is off, so a
// reload that leaves the console off must not reset it. A console change (on,
// off or developer) always re-syncs the checkbox to the stored script.
export const shouldSyncDeveloperOption = (
  previous: RenpyConsoleState | undefined,
  next: RenpyConsoleState | undefined,
): boolean => next !== "off" || previous !== next;

export const formatToolBytes = (size: number): string => {
  if (!Number.isFinite(size) || size < 0) return "";
  const units = ["common.units.b", "common.units.kb", "common.units.mb", "common.units.gb"] as const;
  let value = size;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return t(units[unit] ?? "common.units.gb", { number: formatFixed(unit === 0 ? Math.round(value) : value, unit === 0 ? 0 : 1) });
};

export const toolProgressPercent = ({ done, total }: ToolProgressInput): number => {
  if (total <= 0) return 0;
  return Math.max(0, Math.min(100, Math.round((done / total) * 100)));
};

/** A download reports bytes and says so in its text; every other step counts files. */
// python-text: core/unity_tools.py and core/api_mixins/game_tools.py start the text of a download with "Downloading ".
export const isToolDownload = (current: string): boolean => current.startsWith("Downloading ");

// "12 of 100 files - bg/room.png", "0.4 MB of 0.7 MB - Downloading BepInEx ...", or a
// plain "Working..." before the total is known.
export const formatToolProgress = ({ done, total, current }: ToolProgressInput): string => {
  if (total <= 0) return t("tools.progress.working");
  if (isToolDownload(current)) return t("tools.progress.bytes", { done: formatToolBytes(done), total: formatToolBytes(total), step: current });
  return current ? t("tools.progress.files_step", { done, total, step: current }) : t("tools.progress.files", { done, total });
};

export const getExtractState = (
  archives: RenpyArchive[],
  mode: RenpyExtractMode,
  output: string,
  busy: boolean,
): ToolActionState => {
  if (busy) return { enabled: false, message: t("tools.busy") };
  if (archives.length === 0) return { enabled: false, message: t("tools.renpy.no_archives") };
  if (!archives.some((archive) => archive.format)) {
    return { enabled: false, message: t("tools.archives_not_readable") };
  }
  if (mode === "folder" && !output.trim()) {
    return { enabled: false, message: t("tools.choose_output") };
  }
  return { enabled: true, message: "" };
};

export const getDecryptState = (state: RpgmToolsState, busy: boolean): ToolActionState => {
  if (busy) return { enabled: false, message: t("tools.busy") };
  if (state.encrypted === 0) return { enabled: false, message: t("tools.rpgm.not_encrypted") };
  if (state.missing === 0) return { enabled: false, message: t("tools.rpgm.all_decrypted") };
  if (!state.key_source) return { enabled: false, message: t("tools.rpgm.key_not_found") };
  return { enabled: true, message: "" };
};

// Turning the switch off is always allowed; turning it on needs a decrypted copy of every asset.
export const getUseDecryptedState = (state: RpgmToolsState, busy: boolean): ToolActionState => {
  if (busy) return { enabled: false, message: t("tools.busy") };
  if (state.use_decrypted) return { enabled: true, message: "" };
  if (state.encrypted === 0) return { enabled: false, message: t("tools.rpgm.not_encrypted") };
  if (state.missing > 0) {
    return { enabled: false, message: tCountPlain("tools.rpgm.decrypt_first", state.missing) };
  }
  return { enabled: true, message: "" };
};

export const getRgssExtractState = (
  state: RgssToolsState,
  mode: RenpyExtractMode,
  output: string,
  busy: boolean,
): ToolActionState => {
  if (busy) return { enabled: false, message: t("tools.busy") };
  if (state.archives.length === 0) {
    return { enabled: false, message: t("tools.rgss.no_archive_to_extract") };
  }
  if (!state.archives.some((archive) => archive.supported)) {
    return { enabled: false, message: t("tools.archives_not_readable") };
  }
  if (mode === "folder" && !output.trim()) {
    return { enabled: false, message: t("tools.choose_output") };
  }
  return { enabled: true, message: "" };
};

// Turning the switch off is always allowed; turning it on needs every archive supported and every entry extracted.
export const getRgssUseExtractedState = (state: RgssToolsState, busy: boolean): ToolActionState => {
  if (busy) return { enabled: false, message: t("tools.busy") };
  if (state.use_extracted) return { enabled: true, message: "" };
  if (state.archives.length === 0) {
    return { enabled: false, message: t("tools.rgss.no_archive_to_switch") };
  }
  if (state.archives.some((archive) => !archive.supported)) {
    return { enabled: false, message: t("tools.rgss.unsupported_archive") };
  }
  if (state.missing > 0) {
    return {
      enabled: false,
      message: tCountPlain("tools.rgss.extract_first", state.missing),
    };
  }
  return { enabled: true, message: "" };
};

// Removing URM only deletes its archive; the source is needed to install one.
export const getUrmToggleState = (
  urm: Pick<UrmStatusResponse, "installed" | "source_configured">,
  busy: boolean,
): ToolActionState => {
  if (busy) return { enabled: false, message: t("tools.busy") };
  if (urm.installed) return { enabled: true, message: "" };
  if (!urm.source_configured) {
    return {
      enabled: false,
      message: t("tools.renpy.urm_needs_source"),
    };
  }
  return { enabled: true, message: "" };
};

export const consoleHint = (state: RenpyConsoleState): string => {
  if (state === "developer") {
    return t("tools.renpy.console_and_developer");
  }
  if (state === "on") return t("tools.renpy.console_on");
  return "";
};

export const keySourceLabel = (source: RpgmToolsState["key_source"]): string => {
  if (source === "system") return t("tools.rpgm.key_from_system");
  if (source === "recovered") return t("tools.rpgm.key_recovered");
  return t("tools.rpgm.no_key");
};

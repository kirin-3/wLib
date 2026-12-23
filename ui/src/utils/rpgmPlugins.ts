// SPDX-License-Identifier: GPL-3.0-or-later
import type {
  RpgmPluginAddAgainItem,
  RpgmPluginAddAgainResultItem,
  RpgmPluginBlocker,
  RpgmPluginEntry,
  RpgmPluginIssue,
  RpgmPluginPreviewWarning,
  RpgmPluginShelfConflict,
  RpgmPluginsState,
} from "../services/api";

export interface PluginConfirm {
  title: string;
  message: string;
  confirmLabel: string;
  danger?: boolean;
}

export const PLUGIN_CODE_NOTICE =
  "A plugin is JavaScript code that runs with the game and has the same access as the game.";

export const PLUGIN_SAVE_WARNING =
  "Plugin changes can break existing saves. Back up the saves first if you want to keep them. wLib keeps a copy of the plugin list, so you can restore it.";

/** Entries whose name or description contains the query, letter case ignored. */
export const filterPlugins = (entries: RpgmPluginEntry[], query: string): RpgmPluginEntry[] => {
  const needle = query.trim().toLocaleLowerCase();
  if (!needle) return entries;
  return entries.filter(
    (entry) =>
      entry.name.toLocaleLowerCase().includes(needle) || entry.description.toLocaleLowerCase().includes(needle),
  );
};

export const pluginCounts = (entries: RpgmPluginEntry[]): { on: number; off: number } => {
  const on = entries.filter((entry) => entry.enabled).length;
  return { on, off: entries.length - on };
};

const joinNames = (names: string[]): string => names.join(", ");

/** One line of text for an issue; the level label is shown apart from it. */
export const issueText = (issue: RpgmPluginIssue): string => {
  switch (issue.code) {
    case "missing_file":
      return issue.level === "warning"
        ? "File is missing. The game stops when it tries to load this plugin."
        : "File is missing. It cannot be switched on.";
    case "unsafe_name":
      return "Unsafe name. wLib does not read its file and does not switch it on.";
    case "missing_dependency":
      return `Needs ${joinNames(issue.names)}, which ${issue.names.length === 1 ? "does" : "do"} not load.`;
    case "wrong_order":
      return `Must load ${issue.direction === "before" ? "before" : "after"} ${joinNames(issue.names)}.`;
    case "case_mismatch":
      return "Letter case of the file name differs. It can fail to load on case-sensitive file systems.";
    case "duplicate":
      return "Not loaded, duplicate. An earlier entry of the same plugin loads.";
    default:
      return "Unknown issue.";
  }
};

export const issueLabel = (issue: RpgmPluginIssue): string => (issue.level === "warning" ? "Warning" : "Note");

/** Whether a row's switch can be used, and why not. */
export const pluginSwitchState = (entry: RpgmPluginEntry, busy: boolean): { enabled: boolean; reason: string } => {
  if (!entry.enabled && !entry.can_enable) {
    const unsafe = entry.issues.some((issue) => issue.code === "unsafe_name");
    return { enabled: false, reason: unsafe ? "Its name is unsafe" : "Its file is missing" };
  }
  if (busy) return { enabled: false, reason: "" };
  return { enabled: true, reason: "" };
};

export interface PluginRestoreState {
  visible: boolean;
  enabled: boolean;
  confirm: boolean;
  // Why Restore is not offered, when that needs saying (a damaged backup).
  reason: string;
}

export const pluginRestoreState = (state: RpgmPluginsState, busy: boolean): PluginRestoreState => {
  const backup = state.backup ?? { state: "none", reason: "" };
  switch (backup.state) {
    case "toggles":
      return { visible: true, enabled: !busy, confirm: false, reason: "" };
    case "changed":
      return { visible: true, enabled: !busy, confirm: true, reason: "" };
    case "invalid":
      return {
        visible: false,
        enabled: false,
        confirm: false,
        reason: `Restore is not available. ${backup.reason || "The backup cannot be used."}`,
      };
    default:
      return { visible: false, enabled: false, confirm: false, reason: "" };
  }
};

const neededByText = (entryName: string, needed: string[]): string =>
  `${needed.length} loaded ${needed.length === 1 ? "plugin declares" : "plugins declare"} that ${needed.length === 1 ? "it needs" : "they need"} ${entryName}: ${joinNames(needed)}. ${needed.length === 1 ? "It" : "They"} can stop working, and the game can stop with an error.`;

/** The confirmation before a switch, or null when the switch runs at once. */
export const switchConfirmation = (
  state: RpgmPluginsState,
  entry: RpgmPluginEntry,
  enabled: boolean,
): PluginConfirm | null => {
  const saveWarning = (state.backup?.state ?? "none") === "none";
  const needed = !enabled && entry.loaded && state.engine === "mz" ? entry.needed_by : [];
  if (!saveWarning && needed.length === 0) return null;
  const parts: string[] = [];
  if (needed.length) parts.push(neededByText(entry.name, needed));
  if (saveWarning) parts.push(PLUGIN_SAVE_WARNING);
  return {
    title: `Switch ${enabled ? "on" : "off"} ${entry.name}?`,
    message: parts.join("\n\n"),
    confirmLabel: enabled ? "Switch on" : "Switch off",
    danger: needed.length > 0,
  };
};

/** The confirmation before removing a wLib-added plugin. */
export const removeConfirmation = (state: RpgmPluginsState, entry: RpgmPluginEntry): PluginConfirm => {
  const needed = entry.loaded && state.engine === "mz" ? entry.needed_by : [];
  const parts: string[] = [];
  if (needed.length) parts.push(neededByText(entry.name, needed));
  parts.push(
    `Takes ${entry.name} out of the plugin list and deletes its file if wLib wrote it. The copy on your plugin shelf stays.`,
  );
  return {
    title: `Remove ${entry.name}?`,
    message: parts.join("\n\n"),
    confirmLabel: "Remove",
    danger: needed.length > 0,
  };
};

/** The confirmation before a restore, or null when it runs at once. */
export const restoreConfirmation = (state: RpgmPluginsState): PluginConfirm | null => {
  if (state.backup?.state !== "changed") return null;
  const parts: string[] = [
    "The current plugin list has other changes than on/off values, or it cannot be read. " +
      "A game update can cause this. Restore replaces the list with the backup, and those changes will be lost.",
  ];
  const removedAdded = state.restore_removes ?? [];
  if (removedAdded.length) {
    parts.push(
      `This also takes out ${removedAdded.length === 1 ? "a plugin" : "plugins"} that wLib added: ${joinNames(removedAdded)}.`,
    );
  }
  return {
    title: "Restore the plugin list?",
    message: parts.join("\n\n"),
    confirmLabel: "Restore",
    danger: true,
  };
};

/** Text for one non-blocking warning in the Add plugin preview. */
export const previewWarningText = (warning: RpgmPluginPreviewWarning): string => {
  switch (warning.code) {
    case "wrong_engine":
      return `Made for RPG Maker ${warning.target || "another engine"}. It may not work in this game.`;
    case "no_target_mz":
      return "Does not declare an RPG Maker engine. It may be made for MV.";
    case "missing_dependency": {
      const names = warning.names ?? [];
      return `Needs ${joinNames(names)}, which ${names.length === 1 ? "does" : "do"} not load.`;
    }
    case "no_header":
      return "No RPG Maker plugin header found. This file may not be a plugin.";
    case "not_utf8":
      return "File is not UTF-8 text. Some preview characters may look wrong, but the file is copied byte for byte.";
    case "fixed_name_mismatch": {
      const names = warning.names ?? [];
      return `This plugin reads its settings as ${joinNames(names)}. With another name it may not find its settings.`;
    }
    default:
      return "Check this plugin before adding it.";
  }
};

/** Text for one blocking refusal in the Add plugin preview. */
export const previewBlockerText = (blocker: RpgmPluginBlocker): string => {
  if (blocker.message) return blocker.message;
  switch (blocker.code) {
    case "invalid_name":
      return "This plugin name is not allowed.";
    case "already_in_list":
      return "The plugin list already has this plugin.";
    case "file_conflict":
      return "A different file with this name already exists in js/plugins.";
    case "shelf_unavailable":
      return "The plugin shelf cannot be read right now.";
    default:
      return "This plugin cannot be added.";
  }
};

export const previewSettingsText = (paramCount: number): string => {
  if (paramCount <= 0) return "No settings declared.";
  return paramCount === 1
    ? "1 setting. wLib uses its default value."
    : `${paramCount} settings. wLib uses their default values.`;
};

export const previewTargetLabel = (targets: string[]): string => {
  if (!targets.length) return "Not declared";
  return targets.map((t) => (t === "MV" || t === "MZ" ? `RPG Maker ${t}` : t)).join(" / ");
};

export const shelfReplaceMessage = (conflict: RpgmPluginShelfConflict): string =>
  `Your plugin shelf already has a different copy of ${conflict.name}. Replace the shelf copy with this file? Games that already have the earlier file keep it.`;

export const addAgainSummary = (items: RpgmPluginAddAgainItem[]): string => {
  if (!items.length) return "";
  const names = joinNames(items.map((item) => item.name));
  return items.length === 1
    ? `A plugin added earlier is not in this list: ${names}.`
    : `Plugins added earlier are not in this list: ${names}.`;
};

export const addAgainResultMessage = (
  results: RpgmPluginAddAgainResultItem[],
): { text: string; tone: "success" | "warning" | "error" } => {
  const added = results.filter((r) => r.added).map((r) => r.name);
  const failed = results.filter((r) => !r.added);
  if (!failed.length) {
    return {
      text: added.length
        ? `Added ${added.length === 1 ? "plugin" : `${added.length} plugins`} again: ${joinNames(added)}.`
        : "No plugins needed to be added again.",
      tone: "success",
    };
  }
  const failedText = failed.map((r) => `${r.name} (${r.error || "could not be added"})`).join("; ");
  if (added.length) {
    return {
      text: `Added ${joinNames(added)}. Could not add ${failedText}.`,
      tone: "warning",
    };
  }
  return {
    text: `Could not add ${failedText}.`,
    tone: "error",
  };
};

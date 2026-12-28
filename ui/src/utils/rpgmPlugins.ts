// SPDX-License-Identifier: GPL-3.0-or-later
import { t, tCountPlain } from "../i18n/index.ts"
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
  t("tools.plugins.code_notice");

export const PLUGIN_SAVE_WARNING =
  t("tools.plugins.save_warning");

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

const joinNames = (names: string[]): string => names.join(t("common.list_separator"));

const needsText = (names: string[]): string =>
  tCountPlain("tools.plugins.needs", names.length, { names: joinNames(names) });

/** One line of text for an issue; the level label is shown apart from it. */
export const issueText = (issue: RpgmPluginIssue): string => {
  switch (issue.code) {
    case "missing_file":
      return issue.level === "warning"
        ? t("tools.plugins.missing_stops")
        : t("tools.plugins.missing_off");
    case "unsafe_name":
      return t("tools.plugins.unsafe_name");
    case "missing_dependency":
      return needsText(issue.names);
    case "wrong_order":
      return issue.direction === "before"
        ? t("tools.plugins.must_load_before", { names: joinNames(issue.names) })
        : t("tools.plugins.must_load_after", { names: joinNames(issue.names) });
    case "case_mismatch":
      return t("tools.plugins.case_mismatch");
    case "duplicate":
      return t("tools.plugins.duplicate");
    default:
      return t("tools.plugins.unknown_issue");
  }
};

export const issueLabel = (issue: RpgmPluginIssue): string => (issue.level === "warning" ? t("tools.plugins.warning") : t("tools.plugins.note"));

/** Whether a row's switch can be used, and why not. */
export const pluginSwitchState = (entry: RpgmPluginEntry, busy: boolean): { enabled: boolean; reason: string } => {
  if (!entry.enabled && !entry.can_enable) {
    const unsafe = entry.issues.some((issue) => issue.code === "unsafe_name");
    return { enabled: false, reason: unsafe ? t("tools.plugins.name_is_unsafe") : t("tools.plugins.file_is_missing") };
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
        reason: t("tools.plugins.no_restore", { reason: backup.reason || t("tools.plugins.backup_cannot_be_used") }),
      };
    default:
      return { visible: false, enabled: false, confirm: false, reason: "" };
  }
};

const neededByText = (name: string, needed: string[]): string =>
  tCountPlain("tools.plugins.needed_by",
    needed.length, { name, names: joinNames(needed) });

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
    title: enabled ? t("tools.plugins.switch_on_question", { name: entry.name }) : t("tools.plugins.switch_off_question", { name: entry.name }),
    message: parts.join("\n\n"),
    confirmLabel: enabled ? t("tools.plugins.switch_on") : t("tools.plugins.switch_off"),
    danger: needed.length > 0,
  };
};

/** The confirmation before removing a wLib-added plugin. */
export const removeConfirmation = (state: RpgmPluginsState, entry: RpgmPluginEntry): PluginConfirm => {
  const needed = entry.loaded && state.engine === "mz" ? entry.needed_by : [];
  const parts: string[] = [];
  if (needed.length) parts.push(neededByText(entry.name, needed));
  parts.push(
    t("tools.plugins.remove_text", { name: entry.name }),
  );
  return {
    title: t("tools.plugins.remove_question", { name: entry.name }),
    message: parts.join("\n\n"),
    confirmLabel: t("common.button.remove"),
    danger: needed.length > 0,
  };
};

/** The confirmation before a restore, or null when it runs at once. */
export const restoreConfirmation = (state: RpgmPluginsState): PluginConfirm | null => {
  if (state.backup?.state !== "changed") return null;
  const parts: string[] = [
    t("tools.plugins.restore_text"),
  ];
  const removedAdded = state.restore_removes ?? [];
  if (removedAdded.length) {
    parts.push(
      tCountPlain("tools.plugins.restore_removes", removedAdded.length, { names: joinNames(removedAdded) }),
    );
  }
  return {
    title: t("tools.plugins.restore_question"),
    message: parts.join("\n\n"),
    confirmLabel: t("tools.plugins.restore"),
    danger: true,
  };
};

/** Text for one non-blocking warning in the Add plugin preview. */
export const previewWarningText = (warning: RpgmPluginPreviewWarning): string => {
  switch (warning.code) {
    case "wrong_engine":
      return warning.target
        ? t("tools.plugins.wrong_engine", { engine: warning.target })
        : t("tools.plugins.wrong_engine_unknown");
    case "no_target_mz":
      return t("tools.plugins.no_engine");
    case "missing_dependency":
      return needsText(warning.names ?? []);
    case "no_header":
      return t("tools.plugins.no_header");
    case "not_utf8":
      return t("tools.plugins.not_utf8");
    case "fixed_name_mismatch":
      return t("tools.plugins.fixed_name", { names: joinNames(warning.names ?? []) });
    default:
      return t("tools.plugins.check_first");
  }
};

/** Text for one blocking refusal in the Add plugin preview. */
export const previewBlockerText = (blocker: RpgmPluginBlocker): string => {
  if (blocker.message) return blocker.message;
  switch (blocker.code) {
    case "invalid_name":
      return t("tools.plugins.invalid_name");
    case "already_in_list":
      return t("tools.plugins.already_in_list");
    case "file_conflict":
      return t("tools.plugins.file_conflict");
    case "shelf_unavailable":
      return t("tools.plugins.shelf_unavailable");
    default:
      return t("tools.plugins.cannot_be_added");
  }
};

export const previewSettingsText = (paramCount: number): string => {
  if (paramCount <= 0) return t("tools.plugins.no_settings");
  return tCountPlain("tools.plugins.settings", paramCount);
};

export const previewTargetLabel = (targets: string[]): string => {
  if (!targets.length) return t("tools.plugins.not_declared");
  return targets.map((target) => (target === "MV" || target === "MZ" ? `RPG Maker ${target}` : target)).join(" / "); // i18n-ignore: names of engines
};

export const shelfReplaceMessage = (conflict: RpgmPluginShelfConflict): string =>
  t("tools.plugins.shelf_replace", { name: conflict.name });

export const addAgainSummary = (items: RpgmPluginAddAgainItem[]): string => {
  if (!items.length) return "";
  const names = joinNames(items.map((item) => item.name));
  return tCountPlain("tools.plugins.not_in_list", items.length, { names });
};

export const addAgainResultMessage = (
  results: RpgmPluginAddAgainResultItem[],
): { text: string; tone: "success" | "warning" | "error" } => {
  const added = results.filter((r) => r.added).map((r) => r.name);
  const failed = results.filter((r) => !r.added);
  if (!failed.length) {
    return {
      text: added.length
        ? tCountPlain("tools.plugins.added_again", added.length, { names: joinNames(added) })
        : t("tools.plugins.nothing_to_add"),
      tone: "success",
    };
  }
  const failedText = failed.map((r) => t("tools.plugins.failed_item", { name: r.name, reason: r.error || t("tools.plugins.could_not_be_added") })).join("; ");
  if (added.length) {
    return {
      text: t("tools.plugins.added_some", { added: joinNames(added), failed: failedText }),
      tone: "warning",
    };
  }
  return {
    text: t("tools.plugins.added_none", { failed: failedText }),
    tone: "error",
  };
};

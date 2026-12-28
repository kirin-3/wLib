// SPDX-License-Identifier: GPL-3.0-or-later
// Text and button states for the Unity Decensor card. The backend sends codes
// ("reasons", log states); the wording lives here so it can change without a
// backend change.
import { t, tCountPlain } from "../i18n/index.ts";
import type { DecensorInstalled, DecensorPack, DecensorReason, DecensorScan, UnityDecensorState } from "../services/api.ts";

export const DECENSOR_ACTIONS = ["decensor_scan", "decensor_install", "decensor_next", "decensor_remove"] as const;
export type DecensorAction = (typeof DECENSOR_ACTIONS)[number];

export const isDecensorAction = (action: string): action is DecensorAction =>
  (DECENSOR_ACTIONS as readonly string[]).includes(action);

// One reason line: plain text, plus a name to show as code when there is one.
export interface ReasonLine { text: string; name: string }

export const reasonLine = (reason: DecensorReason): ReasonLine => {
  switch (reason.code) {
    case "il2cpp": return { text: t("tools.decensor.reason_il2cpp"), name: "" };
    case "bepinex6_mono": return { text: t("tools.decensor.reason_mono"), name: "" };
    case "live2d": return { text: t("tools.decensor.reason_live2d"), name: "" };
    case "romaji": return { text: t("tools.decensor.reason_romaji"), name: "" };
    case "uud_log": return { text: t("tools.decensor.reason_log"), name: "" };
    case "wider_search": return { text: t("tools.decensor.reason_wider"), name: "" };
    case "name": return { text: t("tools.decensor.reason_found"), name: reason.detail };
    case "code_name": return { text: t("tools.decensor.reason_found_in_code"), name: reason.detail };
    default: return { text: reason.detail, name: "" };
  }
};

export const reasonLines = (state: UnityDecensorState | null, packId: string): ReasonLine[] => {
  const recommendation = state?.recommendation;
  const pack = state?.packs?.find((item) => item.id === packId);
  if (!recommendation || !pack?.most_likely) return [];
  return recommendation.reasons.map(reasonLine);
};

// Notes under the scan result. The low-chance warning and the partial note
// never show together: unreadable bundles mean the scan could not see enough.
export const scanNotes = (scan: DecensorScan | null | undefined, lowChance: boolean): string[] => {
  if (!scan || scan.cancelled) return [];
  const notes: string[] = [];
  if (scan.unreadable_bundles > 0) {
    notes.push(tCountPlain("tools.decensor.unreadable", scan.unreadable_bundles));
  } else if (lowChance) {
    notes.push(t("tools.decensor.no_names_found"));
  }
  if (scan.live2d) notes.push(t("tools.decensor.uses_live2d"));
  return notes;
};

export const scanSummary = (scan: DecensorScan | null | undefined): string => {
  if (!scan) return "";
  const files = scan.asset_names.length, code = scan.code_names.length;
  if (files + code === 0) return t("tools.decensor.scan_found_none");
  if (!code) return t("tools.decensor.found_in_files", { files });
  if (!files) return t("tools.decensor.found_in_code", { code });
  return t("tools.decensor.found_in_both", { files, code });
};

export interface PackRowState {
  canInstall: boolean;
  installLabel: string;
  installed: boolean;
  unavailable: string;
}

export const packRowState = (pack: DecensorPack, installed: DecensorInstalled | null | undefined, busy: boolean): PackRowState => {
  const isInstalled = installed?.pack === pack.id;
  return {
    canInstall: pack.available && !busy,
    installLabel: isInstalled ? t("tools.decensor.reinstall") : installed ? t("tools.decensor.switch_to_this") : t("tools.decensor.install"),
    installed: isInstalled,
    unavailable: pack.available ? "" : pack.reason || t("tools.decensor.not_available"),
  };
};

export const optionLabel = (installed: DecensorInstalled): string => {
  const plugins = installed.option_plugins.join(" + ");
  const values = { number: installed.option + 1, total: installed.options, plugins };
  return plugins ? t("tools.decensor.option_with", values) : t("tools.decensor.option", values);
};

export interface LogText { lines: string[]; tone: "muted" | "success" | "warning" }

export const logText = (installed: DecensorInstalled): LogText => {
  const log = installed.log;
  if (log.state === "not_played") {
    return { lines: [t("tools.decensor.start_the_game")], tone: "muted" };
  }
  const lines: string[] = [];
  let tone: LogText["tone"] = "success";
  if (log.state === "not_loaded") {
    lines.push(t("tools.decensor.did_not_load"));
    tone = "warning";
  } else if (log.changed === null) {
    lines.push(t("tools.decensor.no_log", { name: installed.name }));
  } else if (log.changed === 0) {
    lines.push(t("tools.decensor.changed_nothing"));
    tone = "warning";
  } else {
    lines.push(tCountPlain("tools.decensor.changed", log.changed));
  }
  if (log.errors.length) {
    lines.push(tCountPlain("tools.decensor.errors", log.errors.length, { errors: log.errors.join(" · ") }));
    tone = "warning";
  }
  return { lines, tone };
};

export interface DecensorButtons { scan: boolean; next: boolean; remove: boolean }

// `noneLeft` is true after "Didn't work" answered that no option is left. Before
// that, an exhausted ladder only means the option that is on is the last one,
// and the user has not tried it yet.
export const decensorButtons = (state: UnityDecensorState | null, busy: boolean, noneLeft = false): DecensorButtons => {
  const installed = state?.installed ?? null;
  return {
    scan: !busy && Boolean(state?.supported),
    next: !busy && Boolean(installed) && !noneLeft,
    remove: !busy && Boolean(installed),
  };
};

// Progress text for a decensor run. Downloads report bytes, so they show a
// percent; the scan reports files.
export const decensorProgress = (action: string, done: number, total: number, current: string): string => {
  if (action === "decensor_scan") {
    if (total <= 0) return t("tools.decensor.scanning");
    return current ? t("tools.decensor.scanning_file", { done, total, file: current })
      : t("tools.decensor.scanning_files", { done, total });
  }
  // python-text: core/api_mixins/game_tools.py starts the text of a download with "Downloading".
  if (current.startsWith("Downloading")) {
    const percent = total > 0 ? Math.max(0, Math.min(100, Math.round((done / total) * 100))) : 0;
    return total > 0 ? t("tools.progress.step_percent", { step: current, percent }) : current;
  }
  switch (action) {
    case "decensor_install": return t("tools.decensor.installing");
    case "decensor_next": return t("tools.decensor.switching");
    case "decensor_remove": return t("tools.decensor.removing");
    default: return t("tools.decensor.working");
  }
};

// The first time the card is shown for a game in this app session, it scans
// on its own. Module scope outlives the Tools tab.
const autoScanned = new Set<number>();
export const takeAutoScan = (gameId: number): boolean => {
  if (autoScanned.has(gameId)) return false;
  autoScanned.add(gameId);
  return true;
};

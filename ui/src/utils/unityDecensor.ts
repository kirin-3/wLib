// SPDX-License-Identifier: GPL-3.0-or-later
// Text and button states for the Unity Decensor card. The backend sends codes
// ("reasons", log states); the wording lives here so it can change without a
// backend change.
import type { DecensorInstalled, DecensorPack, DecensorReason, DecensorScan, UnityDecensorState } from "../services/api.ts";

export const DECENSOR_ACTIONS = ["decensor_scan", "decensor_install", "decensor_next", "decensor_remove"] as const;
export type DecensorAction = (typeof DECENSOR_ACTIONS)[number];

export const isDecensorAction = (action: string): action is DecensorAction =>
  (DECENSOR_ACTIONS as readonly string[]).includes(action);

// One reason line: plain text, plus a name to show as code when there is one.
export interface ReasonLine { text: string; name: string }

export const reasonLine = (reason: DecensorReason): ReasonLine => {
  switch (reason.code) {
    case "il2cpp": return { text: "IL2CPP: the game code is compiled to native code", name: "" };
    case "bepinex6_mono": return { text: "BepInEx 6 Mono is installed", name: "" };
    case "live2d": return { text: "Uses Live2D Cubism", name: "" };
    case "romaji": return { text: "Names use romaji or Japanese that UniversalUnityDemosaics does not search for", name: "" };
    case "uud_log": return { text: "Its log shows what it changed", name: "" };
    case "wider_search": return { text: "Searches more kinds of names, shader values and layers", name: "" };
    case "name": return { text: "Found", name: reason.detail };
    case "code_name": return { text: "Found in the game code:", name: reason.detail };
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
    const count = scan.unreadable_bundles;
    notes.push(`${count} ${count === 1 ? "bundle" : "bundles"} could not be read (encrypted or unknown format). The prediction is based only on readable files and code.`);
  } else if (lowChance) {
    notes.push("No mosaic names were found. The mosaic is probably drawn into the images, so a plugin is not likely to help.");
  }
  if (scan.live2d) notes.push("The game uses Live2D Cubism.");
  return notes;
};

export const scanSummary = (scan: DecensorScan | null | undefined): string => {
  if (!scan) return "";
  const names = scan.asset_names.length + scan.code_names.length;
  if (names === 0) return "The scan found no mosaic names.";
  const parts: string[] = [];
  if (scan.asset_names.length) parts.push(`${scan.asset_names.length} in asset files`);
  if (scan.code_names.length) parts.push(`${scan.code_names.length} in the game code`);
  return `The scan found mosaic names: ${parts.join(", ")}.`;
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
    installLabel: isInstalled ? "Reinstall" : installed ? "Switch to this pack" : "Install",
    installed: isInstalled,
    unavailable: pack.available ? "" : pack.reason || "Not available",
  };
};

export const optionLabel = (installed: DecensorInstalled): string => {
  const plugins = installed.option_plugins.join(" + ");
  return `Option ${installed.option + 1} of ${installed.options}${plugins ? `: ${plugins}` : ""}`;
};

export interface LogText { lines: string[]; tone: "muted" | "success" | "warning" }

export const logText = (installed: DecensorInstalled): LogText => {
  const log = installed.log;
  if (log.state === "not_played") {
    return { lines: ["Start the game, close it, and come back here to see what the plugin did."], tone: "muted" };
  }
  const lines: string[] = [];
  let tone: LogText["tone"] = "success";
  if (log.state === "not_loaded") {
    lines.push("The plugin did not load. Reinstall BepInEx, then start the game again.");
    tone = "warning";
  } else if (log.changed === null) {
    lines.push(`The plugin loaded. ${installed.name} does not log what it changes, so check the game.`);
  } else if (log.changed === 0) {
    lines.push("The plugin loaded but changed no objects.");
    tone = "warning";
  } else {
    lines.push(`The plugin loaded and changed ${log.changed} ${log.changed === 1 ? "object" : "objects"}.`);
  }
  if (log.errors.length) {
    lines.push(`The plugin logged ${log.errors.length === 1 ? "an error" : "errors"}: ${log.errors.join(" · ")}`);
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
    if (total <= 0) return "Scanning game files…";
    return `Scanning ${done} of ${total} files${current ? ` - ${current}` : ""}`;
  }
  if (current.startsWith("Downloading")) {
    const percent = total > 0 ? Math.max(0, Math.min(100, Math.round((done / total) * 100))) : 0;
    return total > 0 ? `${current} ${percent}%` : current;
  }
  switch (action) {
    case "decensor_install": return "Installing the decensor pack…";
    case "decensor_next": return "Switching option…";
    case "decensor_remove": return "Removing the decensor pack…";
    default: return "Working…";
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

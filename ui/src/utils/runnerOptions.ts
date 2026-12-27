// SPDX-License-Identifier: GPL-3.0-or-later
// Scripts and NW.js version for RPG Maker MV and MZ games that start through
// the RPG Maker Linux runner (core/runner_scripts.py, core/nwjs_versions.py).
import type { NwjsDownloadStatus, RunnerOptions, RunnerScriptId } from "../services/api";

export interface RunnerScript {
  id: RunnerScriptId;
  label: string;
  help: string;
}

/** The scripts in the order of the backend. */
export const RUNNER_SCRIPTS: readonly RunnerScript[] = [
  { id: "cheat_menu", label: "Cheat menu", help: "Press 1 in the game to open it: gold, items, stats and more." },
  { id: "cheat_buttons", label: "Cheat buttons", help: "Buttons that stay on the screen: gold, speed, win a battle, save and load." },
  { id: "message_skip", label: "Message skip", help: "Hold Ctrl to skip messages." },
  { id: "text_hooker", label: "Text hooker", help: "Copies each message to the clipboard, for translation tools." },
  { id: "save_slots", label: "500 save slots", help: "More slots on the save screen. MV games only." },
];
export const NO_SCRIPTS = "none";
/** The wiki page about these options. */
export const RUNNER_WIKI_PAGE = "RPG-Maker-Linux-Runner";

const inOrder = (ids: Iterable<string>): RunnerScriptId[] => {
  const wanted = new Set(ids);
  return RUNNER_SCRIPTS.map((script) => script.id).filter((id) => wanted.has(id));
};

/** The ids of a stored choice; empty for "none" and for a blank value. */
export const scriptIds = (value: unknown): RunnerScriptId[] =>
  typeof value === "string" ? inOrder(value.split(",").map((part) => part.trim().toLowerCase())) : [];

/** The stored form of an own choice: ids with commas, or "none". */
export const storedScripts = (ids: Iterable<string>): string => inOrder(ids).join(",") || NO_SCRIPTS;

/** "" (follow the default), "none" or known ids, like the backend's normalize_scripts(). */
export const normalizeRunnerScripts = (value: unknown): string => {
  const ids = scriptIds(value);
  if (ids.length) return ids.join(",");
  return typeof value === "string" && value.trim().toLowerCase() === NO_SCRIPTS ? NO_SCRIPTS : "";
};

/** Turns one script on or off and keeps the others, also those that the page does not show. */
export const withScript = (value: unknown, id: RunnerScriptId, on: boolean): string => {
  const ids = new Set<string>(scriptIds(value));
  if (on) ids.add(id);
  else ids.delete(id);
  return storedScripts(ids);
};

const LABELS = new Map(RUNNER_SCRIPTS.map((script) => [script.id, script.label]));
/** "Cheat menu, Message skip", or "no scripts". */
export const scriptNames = (ids: readonly RunnerScriptId[]): string =>
  ids.map((id) => LABELS.get(id)).join(", ") || "no scripts";

/** "0.90.0" for a version number, "" for anything else. */
export const normalizeNwjsVersion = (value: unknown): string => {
  const text = typeof value === "string" ? value.trim().toLowerCase().replace(/^v/, "") : "";
  return /^\d{1,4}\.\d{1,4}\.\d{1,4}$/.test(text) ? text : "";
};

export type RunnerOptionsReason = "" | "runner_missing" | "not_used";
export interface RunnerOptionsState {
  visible: boolean;
  /** False: greyed out for `reason`. */
  usable: boolean;
  reason: RunnerOptionsReason;
}

/** What the "Runner options" group of the game window shows. */
export const runnerOptionsState = (linux: boolean, options: RunnerOptions | null): RunnerOptionsState => {
  if (!linux || !options?.success || !options.engine) return { visible: false, usable: false, reason: "" };
  const reason = !options.runner_available ? "runner_missing" : options.uses_runner ? "" : "not_used";
  return { visible: true, usable: !reason, reason };
};

const words = (args: string): string[] => args.split(/\s+/).map((word) => word.replace(/^["']+/, ""));
const hasWord = (args: string, names: readonly string[], variable: string): boolean =>
  words(args).some((word) => names.includes(word.split("=", 1)[0] ?? "") || (word.startsWith(`${variable}=`) && word.length > variable.length + 1));

/** The launch arguments choose a package file for the runner, so no script loads. */
export const hasOwnPackageFile = (args: string): boolean =>
  hasWord(args, ["--custompackagejsonpath", "--useoriginalgamepackagejson"], "PACKAGEJSONPATH");

/** The launch arguments choose the NW.js version, so the choice of the game has no effect. */
export const hasOwnNwjsVersion = (args: string): boolean =>
  hasWord(args, ["--nwjsversion", "--chooselatestnwjs", "--nwjspath"], "NWJSPATH");

export interface VersionChoice {
  value: string;
  label: string;
}

/** The options of the version select. A chosen version that is not installed stays in the list. */
export const versionChoices = (installed: readonly string[], chosen: string): VersionChoice[] => [
  { value: "", label: installed[0] ? `Default (${installed[0]}, the newest installed)` : "Default (none installed)" },
  ...(chosen && !installed.includes(chosen) ? [{ value: chosen, label: `${chosen} (not installed)` }] : []),
  ...installed.map((version) => ({ value: version, label: version })),
];

type DownloadProgress = Pick<NwjsDownloadStatus, "stage" | "done" | "total" | "cancelling">;
export const downloadPercent = (job: DownloadProgress): number => (job.total > 0 ? Math.min(100, Math.round((job.done / job.total) * 100)) : 0);
/** "Downloading NW.js 0.90.0… 40 %" */
export const downloadText = (job: DownloadProgress): string =>
  job.cancelling ? "Cancelling…" : job.total > 0 ? `${job.stage} ${downloadPercent(job)} %` : job.stage;

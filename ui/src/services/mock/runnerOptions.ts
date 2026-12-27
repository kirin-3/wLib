// SPDX-License-Identifier: GPL-3.0-or-later
// Mock runner options of RPG Maker MV and MZ games. The engine comes from "mv"
// or "mz" in the path of the target. localStorage switches for UI checks:
// "wlib-mock-nwjs-versions": installed versions with commas (default 0.112.0);
// "wlib-mock-nwjs": "offline" (no list), "fail" (the download fails),
// "slow" (it runs until Cancel), "running" (a game runs, so Remove is refused)
// or "no-download" (this computer cannot download);
// "wlib-mock-runner-scripts-missing": script ids that the runner does not have.
import type { AvailableNwjsVersion, NwjsDownloadStatus, RunnerOptions, RunnerOptionsRequest } from "../api";
import { RUNNER_SCRIPTS, scriptIds } from "../../utils/runnerOptions.ts";
import { isRecord, readMockGames } from "./games";
import { readMockSettings } from "./settings";

const VERSIONS_KEY = "wlib-mock-nwjs-versions";
const TOTAL = 125_000_000;
const AVAILABLE: AvailableNwjsVersion[] = [
  { version: "0.112.0", date: "2026-05-08", chromium: "148.0.7778.97" },
  { version: "0.103.1", date: "2025-08-14", chromium: "139.0.7258.67" },
  { version: "0.90.0", date: "2024-08-02", chromium: "127.0.6533.73" },
  { version: "0.72.0", date: "2023-01-12", chromium: "109.0.5414.74" },
  { version: "0.48.4", date: "2020-09-15", chromium: "85.0.4183.102" },
  { version: "0.31.5", date: "2018-07-06", chromium: "67.0.3396.99" },
];

const mode = () => localStorage.getItem("wlib-mock-nwjs") || "";
const windows = () => localStorage.getItem("wlib-mock-platform") === "windows";
const key = (version: string) => version.split(".").map((part) => part.padStart(4, "0")).join(".");
const installed = (): string[] =>
  (localStorage.getItem(VERSIONS_KEY) ?? "0.112.0").split(",").filter(Boolean).sort((a, b) => key(b).localeCompare(key(a)));
const refused = (error: string, error_code?: string) => ({ success: false, error, ...(error_code ? { error_code } : {}) });

export const mockRunnerAvailable = (): boolean => {
  const state = new URLSearchParams(window.location.search).get("mock_rpgm_runner");
  return state === "installed" || state === "installed_with_mkxpz" || readMockSettings().rpgmaker_linux_runner_status.available;
};

const mockEngine = (path: string): RunnerOptions["engine"] =>
  /(^|[\\/])mz([\\/._-]|$)/i.test(path) ? "mz" : /(^|[\\/])mv([\\/._-]|$)/i.test(path) ? "mv" : "";

const options = (value: unknown): RunnerOptions => {
  const request: RunnerOptionsRequest = isRecord(value) ? value : {};
  const targets = request.targets ?? [];
  const available = mockRunnerAvailable();
  const wine = !!request.auto_inject_ce || !!request.custom_prefix || !!request.proton_version;
  const used = !available ? [] : targets.filter((target) =>
    mockEngine(target.exe_path) && (target.launch_mode === "rpgmaker_linux" || (target.launch_mode === "auto" && !wine)));
  const engine = mockEngine((used[0] ?? targets[0])?.exe_path ?? "");
  const missing = scriptIds(localStorage.getItem("wlib-mock-runner-scripts-missing"));
  const shown = RUNNER_SCRIPTS.map((script) => script.id).filter((id) => engine !== "mz" || id !== "save_slots");
  return {
    success: true,
    engine,
    runner_available: available,
    uses_runner: used.length > 0,
    scripts: shown.map((id) => ({ id, available: available && !missing.includes(id) })),
    default_scripts: scriptIds(readMockSettings().rpgmaker_runner_scripts).filter((id) => shown.includes(id)),
    versions: available ? installed() : [],
    download_error: mode() === "no-download" ? "wLib can download NW.js only on 64-bit Intel and AMD computers." : "",
  };
};

const writeGames = (change: (version: string, id: number) => string) => {
  localStorage.setItem("wlib-mock-games", JSON.stringify(readMockGames().map((game) => ({
    ...game, nwjs_version: change(game.nwjs_version || "", game.id),
  }))));
  window.dispatchEvent(new Event("wlib-refresh-library"));
};

let job: NwjsDownloadStatus = { state: "idle", version: "", stage: "", done: 0, total: 0, cancelling: false, error: "" };
let timer: ReturnType<typeof setInterval> | undefined;
const end = (state: NwjsDownloadStatus["state"], error = "") => {
  clearInterval(timer);
  job = { ...job, state, stage: "", cancelling: false, error };
};

const download = (version: string, gameId: number) => {
  if (!mockRunnerAvailable()) return refused("Install the RPG Maker Linux runner in Settings first.", "runner_missing");
  if (installed().includes(version)) return refused(`NW.js ${version} is already installed.`, "installed");
  if (job.state === "running") return refused("Another NW.js version is downloading. Wait for it to end.", "busy");
  job = { state: "running", version, stage: `Downloading NW.js ${version}…`, done: 0, total: TOTAL, cancelling: false, error: "" };
  timer = setInterval(() => {
    if (job.cancelling) return end("cancelled");
    if (mode() === "slow") { job = { ...job, done: TOTAL * 0.4 }; return; }
    if (mode() === "fail") return end("error", `The download of NW.js ${version} is damaged (its checksum is wrong). Try again.`);
    job = { ...job, done: Math.min(TOTAL, job.done + TOTAL / 4) };
    if (job.done < TOTAL) return;
    localStorage.setItem(VERSIONS_KEY, [...installed(), version].join(","));
    end("done");
    writeGames((current, id) => (id === gameId ? version : current));
  }, 200);
  return { success: true };
};

const remove = (version: string) => {
  const versions = installed();
  if (!versions.includes(version)) return refused(`NW.js ${version} is not installed.`);
  if (versions.length < 2) return refused("This is the only NW.js version. The runner needs one, so download another version first.");
  if (mode() === "running") return refused("A game is running. Close it, then try again.");
  const games = readMockGames().filter((game) => game.nwjs_version === version).length;
  localStorage.setItem(VERSIONS_KEY, versions.filter((item) => item !== version).join(","));
  writeGames((current) => (current === version ? "" : current));
  return { success: true, games };
};

export const respondMockRunnerOptions = (method: string, args: unknown[]): unknown => {
  if (method === "get_nwjs_download_status") return { success: true, ...job };
  if (windows()) return refused("The RPG Maker Linux runner is only available on Linux.", "unsupported_platform");
  switch (method) {
    case "get_rpgmaker_runner_options": return options(args[0]);
    case "get_nwjs_versions": {
      const games = readMockGames();
      return { success: true, versions: (mockRunnerAvailable() ? installed() : []).map((version) => ({
        version, sdk: false, size: 340_000_000, games: games.filter((game) => game.nwjs_version === version).length,
      })) };
    }
    case "get_nwjs_downloads":
      return mode() === "offline"
        ? refused("Could not load the NW.js versions. Check your internet connection, then try again.")
        : { success: true, versions: AVAILABLE };
    case "download_nwjs_version": return download(String(args[0]), Number(args[1]));
    case "cancel_nwjs_download":
      if (job.state !== "running") return refused("No NW.js version is downloading.", "not_running");
      job = { ...job, cancelling: true };
      return { success: true };
    default: return remove(String(args[0]));
  }
};

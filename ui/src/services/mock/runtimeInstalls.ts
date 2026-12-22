// SPDX-License-Identifier: GPL-3.0-or-later
// Mock Winetricks, RTP and GE-Proton installs. localStorage
// "wlib-mock-runtime-installs" = "run" lets them start and run until they are
// cancelled; otherwise the start says that it needs the desktop app
// (backend.ts). The jobs live as long as the browser page, like the backend's.
import type { ApiBasicResponse, DownloadProtonResponse, InstallStatusResponse, ProtonDownloadStatus, RuntimeInstallStatus } from "../api";

const DEFAULT_PREFIX = "/home/user/.local/share/wLib/prefix";
const CANCEL_MS = 600;
const idle = (): RuntimeInstallStatus => ({
  running: false, done: 0, total: 0, current: "", error: "",
  cancelling: false, cancelled: false, prefix_changed: false, prefix: "",
});
const idleProton = (cancelled = false): ProtonDownloadStatus => ({
  running: false, stage: "", done: 0, total: 0, cancellable: false, cancelling: false, cancelled,
});
const jobs = { deps: idle(), rtps: idle() };
let proton = idleProton();
let endProton: ((result: DownloadProtonResponse) => void) | null = null;

export const mockInstallsRun = (): boolean => localStorage.getItem("wlib-mock-runtime-installs") === "run";

const start = (job: "deps" | "rtps", prefix: string): ApiBasicResponse => {
  if (jobs.deps.running || jobs.rtps.running) return { success: false, error: "Another install is already running. Wait for it to finish." };
  jobs[job] = { ...idle(), running: true, done: 3, total: job === "deps" ? 26 : 4, current: job === "deps" ? "d3dcompiler_47" : "2003", prefix_changed: true, prefix };
  return { success: true, mock: true };
};

type Answer = ApiBasicResponse | InstallStatusResponse | ProtonDownloadStatus | Promise<DownloadProtonResponse>;

export const respondMockRuntimeInstall = (method: string, args: unknown[]): Answer => {
  const prefix = String(args[0] || "") || DEFAULT_PREFIX;
  switch (method) {
    case "install_rpgmaker_dependencies": return start("deps", prefix);
    case "install_rpgmaker_rtp": return start("rtps", prefix);
    case "cancel_runtime_install": {
      const job = args[0] === "deps" || args[0] === "rtps" ? args[0] : null;
      if (!job) return { success: false, error: "Unknown install." };
      if (!jobs[job].running) return { success: false, error: "This install is not running.", error_code: "not_running" };
      jobs[job] = { ...jobs[job], cancelling: true };
      window.setTimeout(() => { jobs[job] = { ...jobs[job], running: false, current: "", cancelling: false, cancelled: true }; }, CANCEL_MS);
      return { success: true, mock: true };
    }
    case "download_proton_ge":
      if (proton.running) return { success: false, error: "GE-Proton is already downloading." };
      proton = { running: true, stage: "Downloading GE-Proton10-1", done: 120_000_000, total: 480_000_000, cancellable: true, cancelling: false, cancelled: false };
      return new Promise(resolve => { endProton = resolve; });
    case "cancel_proton_download":
      if (!proton.running) return { success: false, error: "No GE-Proton download is running.", error_code: "not_running" };
      proton = { ...proton, cancelling: true };
      window.setTimeout(() => {
        proton = idleProton(true);
        endProton?.({ success: false, cancelled: true, error: "The GE-Proton download was cancelled." });
      }, CANCEL_MS);
      return { success: true, mock: true };
    case "get_proton_download_status": return { ...proton };
    default:
      // get_install_status. The backend always reports success for the status read itself; only
      // the unsupported-platform payload reports success: false.
      return { success: true, deps: { ...jobs.deps }, rtps: { ...jobs.rtps }, dlls_installed: false, rtps_installed: false, prefix };
  }
};

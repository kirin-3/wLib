// SPDX-License-Identifier: GPL-3.0-or-later
// Mock EasyRPG Player status and install. localStorage "wlib-mock-easyrpg":
// "host" (found on the system), "installed" (wLib's copy), "fail" (the
// install fails), anything else: not installed.
import type { EasyRpgInstallStatus, EasyRpgStatus } from "../api";
import { readMockSettings } from "./settings";

const PINNED = "0.8.1.1";
let job: EasyRpgInstallStatus = { state: "idle", stage: "", done: 0, total: 0, error: "", path: "" };

const windows = () => localStorage.getItem("wlib-mock-platform") === "windows";
const ownPath = () => (windows() ? "C:\\Users\\me\\AppData\\Local\\wLib\\easyrpg\\0.8.1.1\\Player.exe" : "/home/me/.local/share/wLib/easyrpg/0.8.1.1/easyrpg-player");

export const mockEasyrpgStatus = (): EasyRpgStatus => {
  const mode = localStorage.getItem("wlib-mock-easyrpg") || "";
  const configured = readMockSettings().easyrpg_player_path.trim();
  const installed = mode === "installed";
  const base: EasyRpgStatus = {
    success: true,
    available: false,
    path: "",
    source: "",
    version: "",
    can_install: !installed,
    installed,
    reason: "",
    pinned_version: PINNED,
    flatpak: localStorage.getItem("wlib-mock-flatpak") === "1",
    rtp_2003_default: windows() ? "" : "/home/me/.local/share/wLib/prefix/drive_c/Program Files/Common Files/Enterbrain/RTP/2003",
  };
  if (configured) {
    return configured.includes("missing")
      ? { ...base, reason: "The EasyRPG Player path in Settings is not a program file." }
      : { ...base, available: true, path: configured, source: "settings" };
  }
  if (mode === "host" && !windows()) return { ...base, available: true, path: "/usr/bin/easyrpg-player", source: "host" };
  if (installed) return { ...base, available: true, path: ownPath(), source: "own", version: PINNED };
  return { ...base, reason: "EasyRPG Player is not installed." };
};

export const respondMockEasyrpg = (method: string): Record<string, unknown> | EasyRpgStatus | EasyRpgInstallStatus => {
  if (method === "get_easyrpg_status") return mockEasyrpgStatus();
  if (method === "get_easyrpg_install_status") return { success: true, ...job };
  // install_easyrpg
  if (job.state === "running") return { success: false, error: "EasyRPG Player is already being installed.", error_code: "busy" };
  job = { state: "running", stage: "Downloading EasyRPG Player…", done: 0, total: 6_000_000, error: "", path: "" };
  window.setTimeout(() => { job = { ...job, done: 3_000_000 }; }, 200);
  window.setTimeout(() => {
    if (localStorage.getItem("wlib-mock-easyrpg") === "fail") {
      job = { state: "error", stage: "", done: 0, total: 0, error: "The download does not match the expected file (SHA-256). Nothing was installed.", path: "" };
      return;
    }
    localStorage.setItem("wlib-mock-easyrpg", "installed");
    job = { state: "done", stage: "", done: 0, total: 0, error: "", path: ownPath() };
  }, 700);
  return { success: true, mock: true };
};

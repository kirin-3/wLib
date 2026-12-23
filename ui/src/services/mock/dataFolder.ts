// SPDX-License-Identifier: GPL-3.0-or-later
// Browser mock of the data folder. `wlib-mock-data-folder` = JSON of the fields
// below switches its cases; a confirmed change ends with a page reload.
import type { ApiErrorResult, DataFolderInfo, DataFolderPlan } from "../api";
import { isRecord } from "./games";

const KEY = "wlib-mock-data-folder";
const windows = () => localStorage.getItem("wlib-mock-platform") === "windows";
const defaultPath = () => (windows() ? "C:\\Users\\me\\AppData\\Local\\wLib" : "/home/me/.local/share/wLib");

interface MockState extends Omit<DataFolderInfo, "success" | "default_path" | "is_default"> {
  /** Why running work refuses a change; "" for none. */
  busy: string;
  exposed: boolean;
  bytes: number;
}

const read = (): MockState => {
  let raw: unknown = {};
  try {
    raw = JSON.parse(localStorage.getItem(KEY) || "{}");
  } catch {
    // The defaults below.
  }
  return {
    path: defaultPath(), override: false, result: "", error: "", wanted: "", left_in: "", left: [], left_count: 0, left_kept: false,
    busy: "", exposed: false, bytes: 3 * 1024 ** 3, ...(isRecord(raw) ? raw : {}),
  };
};
const write = (state: MockState): void => localStorage.setItem(KEY, JSON.stringify(state));

const plan = (path: string, state: MockState): DataFolderPlan | ApiErrorResult => {
  const refuse = (error: string, error_code = "refused"): ApiErrorResult => ({ success: false, error, error_code });
  if (state.override) return refuse("The environment variable WLIB_DATA_DIR sets the data folder.", "override");
  const folder = path || defaultPath();
  if (!/^(\/|\\\\|[A-Za-z]:\\)/.test(folder)) return refuse("The data folder must be an absolute path.");
  if (/^\\\\|nas/.test(folder)) {
    return refuse("This folder is on a network drive. The library can be damaged there. To keep several computers in step, use Sync.", "network_folder");
  }
  if (folder.includes("missing")) return refuse("This folder does not exist.");
  if (folder.includes("exfat")) return refuse("This drive cannot store the links that the Wine prefix needs. Choose a drive with a Linux file system.");
  const separator = windows() ? "\\" : "/";
  const target = folder.includes("root") ? `${folder}${separator}wLib` : folder;
  const action = folder === state.path ? "same" : folder.includes("library") ? "use" : "move";
  return { success: true, action, target, bytes: action === "move" ? state.bytes : 0, free: 90 * 1024 ** 3, exposed: state.exposed };
};

export const mockDataFolder = (method: string, args: unknown[]): unknown => {
  const state = read();
  const path = String(args[0] ?? "").trim();
  switch (method) {
    case "plan_data_folder_change":
      return plan(path, state);
    case "start_data_folder_change": {
      const checked = plan(path, state);
      if (checked.success === false) return checked;
      if (state.busy) return { success: false, error: state.busy, error_code: "busy" };
      if (checked.action !== args[1] || checked.target !== args[2]) {
        return { success: false, error: "The folder changed since you chose it. Choose it again.", error_code: "changed" };
      }
      write({ ...state, path: checked.target, wanted: checked.target, result: checked.action === "use" ? "used" : "done" });
      // The real app closes and starts again.
      window.setTimeout(() => window.location.reload(), 600);
      return { success: true, mock: true };
    }
    case "acknowledge_data_folder_result":
      write({ ...state, result: "", error: "", wanted: "" });
      return { success: true, mock: true };
    default: {
      const { busy: _busy, exposed: _exposed, bytes: _bytes, ...info } = state;
      return { success: true, ...info, default_path: defaultPath(), is_default: state.path === defaultPath() } satisfies DataFolderInfo;
    }
  }
};

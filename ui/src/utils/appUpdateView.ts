// SPDX-License-Identifier: GPL-3.0-or-later
// What the wLib update card on the Updates page shows for the release check
// result and the in-app update status (core/api_mixins/app_update.py).
import type { AppUpdateMethod, AppUpdateStatus } from "../services/api";
import { formatBytes } from "./gameFiles.ts";

export type AppUpdateAction =
  | "update"
  | "release-page"
  | "cancel"
  | "restart"
  | "later"
  | "check-again"
  | "open-installer"
  | "reveal"
  | "copy-command";

export interface AppUpdateButton {
  action: AppUpdateAction;
  label: string;
}

export interface AppUpdateCardView {
  /** The main action; the card always shows one action, never one per asset format. */
  primary: AppUpdateButton | null;
  secondary: AppUpdateButton[];
  /** Ends with "…" while work runs; "" otherwise. */
  progressText: string;
  /** 0-100 while a download has a known size, else null. */
  progressPercent: number | null;
  /** What the user waits for or must do. */
  message: string;
  /** The downloaded package and its install command (deb/rpm). */
  manualPath: string;
  manualCommand: string;
  /** Shown next to the action. */
  error: string;
}

export interface AppUpdateCardInput {
  /** From the release check; "release-page" when wLib cannot update this install. */
  method: AppUpdateMethod | "";
  /** Why an updatable install still uses the release page. */
  blockedReason: string;
  status: AppUpdateStatus | null;
  /** The user chose Later during this session. */
  later: boolean;
  /** The last failed action on the card (start, restart, open installer). */
  actionError: string;
}

const INSTALLER_NAMES: Record<string, string> = {
  "gnome-software-local-file-packagekit.desktop": "GNOME Software",
  "org.kde.discover.desktop": "Discover",
  "gdebi.desktop": "GDebi",
  "captain.desktop": "Captain",
  "qapt-deb-installer.desktop": "QApt",
};

export const installerName = (desktopId: string): string =>
  INSTALLER_NAMES[desktopId] ?? "the installer app";

const button = (action: AppUpdateAction, label: string): AppUpdateButton => ({ action, label });

/** States in which the card polls the status. */
export const isAppUpdateActive = (status: AppUpdateStatus | null): boolean =>
  !!status && ["downloading", "verifying", "staging", "waiting_installer", "manual_install", "ready", "waiting_idle", "restarting"].includes(status.state);

/** Whether the automatic restart toast may show now. */
export const shouldAutoRestart = (status: AppUpdateStatus | null, later: boolean): boolean =>
  !!status && status.state === "ready" && !later;

const downloadText = (status: AppUpdateStatus): { text: string; percent: number | null } => {
  const total = status.bytes_total;
  if (total > 0) {
    const percent = Math.min(100, Math.floor((status.bytes_done / total) * 100));
    return { text: `Downloading ${formatBytes(status.bytes_done)} of ${formatBytes(total)}…`, percent };
  }
  return { text: `Downloading ${formatBytes(status.bytes_done)}…`, percent: null };
};

const failureText = (status: AppUpdateStatus | null): string => {
  const failure = status?.failure;
  if (!failure) return "";
  return failure.log_path
    ? `The last update did not finish: ${failure.error} Log: ${failure.log_path}`
    : `The last update did not finish: ${failure.error}`;
};

export const appUpdateCardView = (input: AppUpdateCardInput): AppUpdateCardView => {
  const { status } = input;
  const view: AppUpdateCardView = {
    primary: null,
    secondary: [],
    progressText: "",
    progressPercent: null,
    message: "",
    manualPath: "",
    manualCommand: "",
    error: input.actionError,
  };
  const state = status?.state ?? "idle";
  const releasePage = !input.method || input.method === "release-page" || status?.error_code === "not_updatable";

  if (state === "idle" || state === "failed") {
    if (releasePage) {
      view.primary = button("release-page", "Latest release");
      const reason = status?.error_code === "not_updatable" ? status.error : input.blockedReason;
      if (reason) view.message = `wLib cannot update itself here. ${reason}`;
    } else {
      view.primary = button("update", "Update now");
    }
    if (state === "failed" && status?.error_code !== "not_updatable") view.error ||= status?.error ?? "";
    view.error ||= failureText(status);
    return view;
  }
  if (!status) return view;

  switch (state) {
    case "downloading": {
      const progress = downloadText(status);
      view.progressText = progress.text;
      view.progressPercent = progress.percent;
      view.primary = button("cancel", "Cancel");
      break;
    }
    case "verifying":
      view.progressText = "Checking the download…";
      view.progressPercent = 100;
      view.primary = button("cancel", "Cancel");
      break;
    case "staging":
      view.progressText = "Getting the update ready…";
      view.primary = button("cancel", "Cancel");
      break;
    case "waiting_installer":
      view.message = `Finish the install in ${installerName(status.installer_app)}. wLib restarts when the new version is installed.`;
      view.manualPath = status.manual_path;
      view.manualCommand = status.manual_command;
      view.primary = button("check-again", "Check again");
      view.secondary = [button("open-installer", "Open installer"), button("reveal", "Show in folder")];
      if (status.manual_command) view.secondary.push(button("copy-command", "Copy command"));
      view.secondary.push(button("cancel", "Cancel"));
      break;
    case "manual_install":
      view.message = status.manual_command
        ? "Install the downloaded package with this command in a terminal. wLib restarts when the new version is installed."
        : "Install the downloaded package with your package manager. wLib restarts when the new version is installed.";
      view.manualPath = status.manual_path;
      view.manualCommand = status.manual_command;
      view.primary = status.manual_command ? button("copy-command", "Copy command") : button("reveal", "Show in folder");
      view.secondary = [
        ...(status.manual_command ? [button("reveal", "Show in folder")] : []),
        button("check-again", "Check again"),
        button("cancel", "Cancel"),
      ];
      break;
    case "ready":
      view.message = input.later
        ? "The update is installed. Restart wLib to finish it."
        : "The update is installed. wLib restarts to finish it.";
      view.primary = button("restart", "Restart now");
      if (!input.later) view.secondary = [button("later", "Later")];
      break;
    case "waiting_idle":
      view.message = status.busy_reason || "wLib restarts when it is not busy.";
      view.primary = button("restart", "Restart now");
      if (!input.later) view.secondary = [button("later", "Later")];
      break;
    case "restarting":
      view.progressText = "Restarting…";
      break;
  }
  return view;
};

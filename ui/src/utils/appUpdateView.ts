// SPDX-License-Identifier: GPL-3.0-or-later
// What the wLib update card on the Updates page shows for the release check
// result and the in-app update status (core/api_mixins/app_update.py).
import { t } from "../i18n/index.ts";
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

const INSTALLER_NAMES: Record<string, string> = { // i18n-ignore: names of apps
  "gnome-software-local-file-packagekit.desktop": "GNOME Software",
  "org.kde.discover.desktop": "Discover",
  "gdebi.desktop": "GDebi",
  "captain.desktop": "Captain",
  "qapt-deb-installer.desktop": "QApt",
};

export const installerName = (desktopId: string): string =>
  INSTALLER_NAMES[desktopId] ?? t("updates.app.installer_app");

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
    return { text: t("updates.app.downloading_of", { done: formatBytes(status.bytes_done), total: formatBytes(total) }), percent };
  }
  return { text: t("updates.app.downloading", { done: formatBytes(status.bytes_done) }), percent: null };
};

const failureText = (status: AppUpdateStatus | null): string => {
  const failure = status?.failure;
  if (!failure) return "";
  return failure.log_path
    ? t("updates.app.not_finished_log", { error: failure.error, path: failure.log_path })
    : t("updates.app.not_finished", { error: failure.error });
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
      view.primary = button("release-page", t("updates.app.latest_release"));
      const reason = status?.error_code === "not_updatable" ? status.error : input.blockedReason;
      if (reason) view.message = `${t("updates.app.cannot_update")} ${reason}`;
    } else {
      view.primary = button("update", t("updates.app.update_now"));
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
      view.primary = button("cancel", t("updates.app.cancel"));
      break;
    }
    case "verifying":
      view.progressText = t("updates.app.checking_the_download");
      view.progressPercent = 100;
      view.primary = button("cancel", t("updates.app.cancel"));
      break;
    case "staging":
      view.progressText = t("updates.app.getting_the_update_ready");
      view.primary = button("cancel", t("updates.app.cancel"));
      break;
    case "waiting_installer":
      view.message = t("updates.app.finish_in_installer", { app: installerName(status.installer_app) });
      view.manualPath = status.manual_path;
      view.manualCommand = status.manual_command;
      view.primary = button("check-again", t("updates.app.check_again"));
      view.secondary = [button("open-installer", t("updates.app.open_installer")), button("reveal", t("updates.app.show_in_folder"))];
      if (status.manual_command) view.secondary.push(button("copy-command", t("updates.app.copy_command")));
      view.secondary.push(button("cancel", t("updates.app.cancel")));
      break;
    case "manual_install":
      view.message = status.manual_command
        ? t("updates.app.install_the_downloaded_package")
        : t("updates.app.install_the_downloaded_package_with_your");
      view.manualPath = status.manual_path;
      view.manualCommand = status.manual_command;
      view.primary = status.manual_command ? button("copy-command", t("updates.app.copy_command")) : button("reveal", t("updates.app.show_in_folder"));
      view.secondary = [
        ...(status.manual_command ? [button("reveal", t("updates.app.show_in_folder"))] : []),
        button("check-again", t("updates.app.check_again")),
        button("cancel", t("updates.app.cancel")),
      ];
      break;
    case "ready":
      view.message = input.later
        ? t("updates.app.update_is_installed_restart_wlib")
        : t("updates.app.update_is_installed_wlib_restarts");
      view.primary = button("restart", t("updates.app.restart_now"));
      if (!input.later) view.secondary = [button("later", t("updates.app.later"))];
      break;
    case "waiting_idle":
      view.message = status.busy_reason || t("updates.app.wlib_restarts");
      view.primary = button("restart", t("updates.app.restart_now"));
      if (!input.later) view.secondary = [button("later", t("updates.app.later"))];
      break;
    case "restarting":
      view.progressText = t("updates.app.restarting");
      break;
  }
  return view;
};

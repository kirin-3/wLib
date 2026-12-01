// SPDX-License-Identifier: GPL-3.0-or-later
import type {
  ApiBasicResponse,
  AppInstallKind,
  AppUpdateMethod,
  AppUpdateRecheckResponse,
  AppUpdateStartResponse,
  AppUpdateStatus,
} from "../api";

/**
 * Mock cases for UI checks, chosen with "wlib-mock-app-update" in localStorage
 * (use it with "wlib-mock-app-release" = "newer"):
 * - "" (not set): the install cannot update itself; the card shows Latest release.
 * - "available": an AppImage install; Update now downloads, then restarts.
 * - "blocked": an AppImage in a read-only folder; Latest release with the reason.
 * - "downloading", "verifying": an update in progress.
 * - "waiting_installer": a deb opened in GNOME Software.
 * - "manual_install": an rpm on openSUSE, with the zypper command.
 * - "manual_unknown": a package on a system with no known package manager.
 * - "ready": the update is in place; the restart toast shows.
 * - "game": the update is in place while a game runs.
 * - "failed": the download was damaged.
 * - "failure_msi": the last MSI update failed after wLib closed.
 */
const MOCK_KEY = "wlib-mock-app-update";
const VERSION = "1.2.0";
const TOTAL = 240 * 1024 * 1024;
const DEB_PATH = "/home/user/Downloads/wLib-v1.2.0-linux-x86_64.deb";
const RPM_PATH = "/home/user/Downloads/wLib-v1.2.0-linux-x86_64.rpm";

const mockMode = (): string => localStorage.getItem(MOCK_KEY) || "";

const kindFor = (mode: string): AppInstallKind => {
  if (mode === "waiting_installer") return "deb";
  if (mode === "manual_install" || mode === "manual_unknown") return "rpm";
  if (mode === "failure_msi") return "windows-msi";
  if (!mode) return "other";
  return "appimage";
};

const base = (mode: string): AppUpdateStatus => {
  const kind = kindFor(mode);
  return {
    success: true,
    state: "idle",
    kind,
    method: kind === "other" ? "release-page" : kind,
    version: "",
    bytes_done: 0,
    bytes_total: 0,
    error: "",
    error_code: "",
    manual_path: "",
    manual_command: "",
    installer_app: "",
    busy_reason: "",
    busy_kind: "",
    failure: null,
  };
};

const statusFor = (mode: string): AppUpdateStatus => {
  const status = base(mode);
  switch (mode) {
    case "downloading":
      return { ...status, state: "downloading", version: VERSION, bytes_done: Math.round(TOTAL * 0.4), bytes_total: TOTAL };
    case "verifying":
      return { ...status, state: "verifying", version: VERSION, bytes_done: TOTAL, bytes_total: TOTAL };
    case "waiting_installer":
      return {
        ...status,
        state: "waiting_installer",
        version: VERSION,
        manual_path: DEB_PATH,
        manual_command: `sudo apt install ${DEB_PATH}`,
        installer_app: "gnome-software-local-file-packagekit.desktop",
      };
    case "manual_install":
      return {
        ...status,
        state: "manual_install",
        version: VERSION,
        manual_path: RPM_PATH,
        manual_command: `sudo zypper install --allow-unsigned-rpm ${RPM_PATH}`,
      };
    case "manual_unknown":
      return { ...status, state: "manual_install", version: VERSION, manual_path: RPM_PATH };
    case "ready":
      return { ...status, state: "ready", version: VERSION };
    case "game":
      return {
        ...status,
        state: "waiting_idle",
        version: VERSION,
        busy_reason: "A game is running. wLib restarts when it closes.",
        busy_kind: "game",
      };
    case "failed":
      return {
        ...status,
        state: "failed",
        version: VERSION,
        error: "The download was damaged (the checksum does not match). Try again.",
        error_code: "checksum_mismatch",
      };
    case "failure_msi":
      return {
        ...status,
        failure: {
          error: "The installer did not finish. See its log for the reason.",
          log_path: "C:\\Users\\user\\AppData\\Local\\wLib\\cache\\wLib\\app-update\\msi-1.2.0.log",
          version: VERSION,
        },
      };
    default:
      return status;
  }
};

// The state after a mock action; null follows localStorage.
let override: AppUpdateStatus | null = null;
let downloadTimer: ReturnType<typeof setInterval> | undefined;

const current = (): AppUpdateStatus => override ?? statusFor(mockMode());

/** Fields that check_app_updates adds for the mock install kind. */
export const mockReleaseUpdateFields = (): {
  install_kind: AppInstallKind;
  update_method: AppUpdateMethod;
  update_blocked_reason: string;
} => {
  const mode = mockMode();
  const kind = kindFor(mode);
  if (mode === "blocked") {
    return {
      install_kind: kind,
      update_method: "release-page",
      update_blocked_reason: "wLib cannot write to /opt/apps.",
    };
  }
  return {
    install_kind: kind,
    update_method: kind === "other" ? "release-page" : kind,
    // The backend says how to update an install it cannot update (AUR here).
    update_blocked_reason: kind === "other" ? "Update it with your AUR helper, for example paru -Syu." : "",
  };
};

export const mockGetAppUpdateStatus = (): AppUpdateStatus => ({ ...current() });

export const mockStartAppUpdate = (): AppUpdateStartResponse => {
  const status = base(mockMode());
  override = { ...status, state: "downloading", version: VERSION, bytes_total: TOTAL };
  clearInterval(downloadTimer);
  downloadTimer = setInterval(() => {
    if (!override || override.state !== "downloading") {
      clearInterval(downloadTimer);
      return;
    }
    const done = Math.min(TOTAL, override.bytes_done + TOTAL / 8);
    override = done >= TOTAL
      ? { ...override, state: "ready", bytes_done: TOTAL }
      : { ...override, bytes_done: done };
  }, 400);
  return { success: true };
};

export const mockCancelAppUpdate = (): ApiBasicResponse => {
  clearInterval(downloadTimer);
  override = base(mockMode());
  return { success: true };
};

export const mockRestartAppForUpdate = (force: unknown): ApiBasicResponse => {
  const status = current();
  if (status.state === "waiting_idle" && force !== true) {
    return { success: false, error: status.busy_reason, error_code: "busy" };
  }
  if (status.state !== "ready" && status.state !== "waiting_idle") {
    return { success: false, error: "No update is ready." };
  }
  override = { ...status, state: "restarting" };
  return { success: true };
};

export const mockOpenAppUpdateInstaller = (): ApiBasicResponse => {
  const status = current();
  if (status.kind === "rpm") {
    return { success: false, error: "No installer app was found. Use the command instead.", error_code: "no_installer" };
  }
  return { success: true };
};

export const mockRevealAppUpdateFile = (): ApiBasicResponse => ({ success: true });

export const mockRecheckAppUpdateInstall = (): AppUpdateRecheckResponse => ({ success: true, installed: false });

// SPDX-License-Identifier: GPL-3.0-or-later
// The in-app wLib update, shared by the whole app: the status poll and the
// automatic restart keep running after the user leaves the Updates page.
import { ref } from "vue";
import { t } from "../i18n/index.ts";
import { api, type AppUpdateStatus } from "../services/api";
import { confirmAction } from "../utils/confirm";
import { errorReason, notifyUndo } from "../utils/toast";
import { isAppUpdateActive, shouldAutoRestart } from "../utils/appUpdateView";

const POLL_MS = 1000;
const RESTART_TOAST_MS = 5000;
const PACKAGE_WAIT = new Set(["waiting_installer", "manual_install"]);

const status = ref<AppUpdateStatus | null>(null);
/** "Later" or Cancel on the restart toast: no automatic restart in this session. */
const later = ref(false);
/** The last failed card action; shown next to the action. */
const actionError = ref("");
const busy = ref(false);

let pollTimer: ReturnType<typeof setInterval> | undefined;
let restartToastOpen = false;
let focusListening = false;

const blurFocusedField = () => {
  // A field that saves on blur (useFieldAutosave) saves before wLib closes.
  const active = document.activeElement;
  if (active instanceof HTMLElement) active.blur();
};

const restart = async (force: boolean): Promise<boolean> => {
  blurFocusedField();
  actionError.value = "";
  try {
    const result = await api.restartAppForUpdate(force);
    if (!result?.success) {
      if (result?.error_code !== "busy") actionError.value = errorReason(result?.error, t("updates.app.wlib_could_not_restart"));
      await refresh();
      return false;
    }
  } catch (error) {
    actionError.value = errorReason(error, t("updates.app.wlib_could_not_restart"));
    return false;
  }
  await refresh();
  return true;
};

const showRestartToast = () => {
  if (restartToastOpen) return;
  restartToastOpen = true;
  notifyUndo(
    t("updates.app.restarting_to_finish_the_update"),
    async () => {
      restartToastOpen = false;
      later.value = true;
    },
    {
      timeoutMs: RESTART_TOAST_MS,
      undoLabel: t("updates.app.cancel"),
      onExpire: async () => {
        restartToastOpen = false;
        // The state can change in the 5 s: check again before the restart.
        await refresh(false);
        if (shouldAutoRestart(status.value, later.value)) await restart(false);
      },
    },
  );
};

const ensurePolling = () => {
  const active = isAppUpdateActive(status.value);
  if (active && pollTimer === undefined) {
    // Keeps its timing (not startPoller): a finished download found by this
    // poll starts the restart countdown, which must not wait 30 s more while
    // the window is inactive (design D7).
    pollTimer = setInterval(() => void refresh(), POLL_MS);
  } else if (!active && pollTimer !== undefined) {
    clearInterval(pollTimer);
    pollTimer = undefined;
  }
};

const listenForFocus = () => {
  if (focusListening) return;
  focusListening = true;
  // Back from the installer app: read the installed version at once (D9).
  // Lives as long as the app, like the status it reads.
  window.addEventListener("focus", () => {
    if (status.value && PACKAGE_WAIT.has(status.value.state)) void recheck();
  });
};

async function refresh(react = true): Promise<void> {
  try {
    const next = await api.getAppUpdateStatus();
    if (!next || next.success === false) return;
    status.value = next;
  } catch {
    return;
  }
  ensurePolling();
  if (react && shouldAutoRestart(status.value, later.value)) showRestartToast();
}

async function recheck(): Promise<void> {
  try {
    await api.recheckAppUpdateInstall();
  } catch {
    // The poll shows the state either way.
  }
  await refresh();
}

const runAction = async (work: () => Promise<{ success?: boolean; error?: string } | null | undefined>, fallback: string) => {
  busy.value = true;
  actionError.value = "";
  try {
    const result = await work();
    if (result && result.success === false) actionError.value = errorReason(result.error, fallback);
  } catch (error) {
    actionError.value = errorReason(error, fallback);
  } finally {
    busy.value = false;
  }
  await refresh();
};

export function useAppUpdate() {
  listenForFocus();
  return {
    status,
    later,
    actionError,
    busy,
    refresh,
    start: () => {
      later.value = false;
      return runAction(() => api.startAppUpdate(), t("updates.app.update_could_not_start"));
    },
    cancel: () => runAction(() => api.cancelAppUpdate(), t("updates.app.update_could_not_be_canceled")),
    recheck: () => runAction(() => api.recheckAppUpdateInstall(), t("updates.app.wlib_could_not_check")),
    openInstaller: () => runAction(() => api.openAppUpdateInstaller(), t("updates.app.installer_app_could_not_open")),
    reveal: () => runAction(() => api.revealAppUpdateFile(), t("updates.app.folder_could_not_open")),
    chooseLater: () => {
      later.value = true;
    },
    /** Restart now; a running game asks first, because its play time is lost. */
    restartNow: async () => {
      if (status.value?.state === "waiting_idle" && status.value.busy_kind === "game") {
        const ok = await confirmAction({
          title: t("updates.app.use_app_update.title"),
          message: t("updates.app.use_app_update.message"),
          confirmLabel: t("updates.app.use_app_update.confirm_button"),
          danger: true,
        });
        if (!ok) return;
        await restart(true);
        return;
      }
      await restart(false);
    },
  };
}

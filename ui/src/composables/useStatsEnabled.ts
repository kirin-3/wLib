// SPDX-License-Identifier: GPL-3.0-or-later
// Whether Stats is on (`stats_enabled`, synced): one copy for the sidebar, the
// route, the Stats page and Settings, and the one way to turn it off.
import { readonly, ref } from "vue";
import { api, onWebviewReady } from "../services/api";
import { confirmChoice } from "../utils/confirm";
import { refreshEventGameIds } from "../utils/libraryRefresh";

// The last known value, for the first paint. Without one the sidebar waits for
// the backend: a Stats entry that shows and goes away again is worse.
const STORAGE_KEY = "wlib-stats-enabled";
const storedCopy = (): boolean | null => {
  try {
    const value = localStorage.getItem(STORAGE_KEY);
    return value === null ? null : value === "true";
  } catch {
    return null;
  }
};

const copy = storedCopy();
const enabled = ref(copy ?? false);
let known = copy !== null;
let loading: Promise<void> | null = null;
let revision = 0;

export const statsEnabled = readonly(enabled);

/** Sets the value that the backend has, or has just saved. */
export const setStatsEnabled = (value: boolean): void => {
  revision++;
  known = true;
  enabled.value = value;
  try {
    localStorage.setItem(STORAGE_KEY, String(value));
  } catch { /* Only the first paint of the next start needs it. */ }
};

/** Reads the setting once (again with `reload`). */
export const loadStatsEnabled = (reload = false): Promise<void> => {
  if (!loading || reload) {
    const request = ++revision;
    loading = new Promise<void>((resolve) => onWebviewReady(resolve))
      .then(() => api.getSettings())
      .then((settings) => { if (request === revision) setStatsEnabled(settings.stats_enabled !== false); })
      .catch(() => {
        // Keep the last known value; the next load reads it again.
        if (request === revision) loading = null;
      });
  }
  return loading;
};

/** For the route: waits for the backend only when nothing is known yet. */
export const statsAllowed = async (): Promise<boolean> => {
  if (!known) await loadStatsEnabled();
  return enabled.value;
};

/** Saves the switch. Throws the reason when it could not be saved. */
export const saveStatsEnabled = async (value: boolean): Promise<void> => {
  const result = await api.saveSettings({ stats_enabled: value });
  if (!result || result.success === false) throw new Error(result?.error || "Unknown error");
  setStatsEnabled(value);
};

/**
 * Asks, forgets the history of removed games when the user ticked that, and
 * turns Stats off. When forgetting fails, Stats stays on, so nobody believes
 * that a history is gone when it is not. `run` gets the work after the answer
 * and shows its failure. Returns false when the user cancelled.
 */
export const turnStatsOff = async (run: (work: () => Promise<void>) => Promise<unknown>): Promise<boolean> => {
  // An older count would offer nothing, or something that is gone.
  const removed = (await api.getSettings()).removed_games_count;
  const { confirmed, checked } = await confirmChoice({
    title: "Turn off Stats?",
    message: "The Stats page goes away, and wLib works out no more statistics. Sessions are still recorded for the Journal of each game."
      + " While Stats is off, a game that you remove leaves no play history."
      + (removed ? `\n\n${removed === 1 ? "The play history of 1 removed game is" : `The play histories of ${removed} removed games are`} kept, and shown again when you turn Stats on.` : ""),
    confirmLabel: "Turn off",
    ...(removed ? { checkboxLabel: `Forget ${removed === 1 ? "this history" : "these histories"} for good, on all synced computers` } : {}),
  });
  if (!confirmed) return false;
  await run(async () => {
    if (checked) {
      const result = await api.forgetRemovedGames();
      if (result.success === false) throw new Error(result.error || "The histories could not be deleted");
    }
    await saveStatsEnabled(false);
  });
  return true;
};

if (typeof window !== "undefined") {
  window.addEventListener("wlib-refresh-library", (event) => {
    // A sync or an import can change the setting; a change to some games cannot.
    if (!refreshEventGameIds(event)) void loadStatsEnabled(true);
  });
}

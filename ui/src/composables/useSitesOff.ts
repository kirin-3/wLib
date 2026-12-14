// SPDX-License-Identifier: GPL-3.0-or-later
import { readonly, ref } from "vue";
import { api, onWebviewReady } from "../services/api";
import { refreshEventGameIds } from "../utils/libraryRefresh";

// The sites the user turned off in Settings (`sources_off`, design D11).
// One copy for every view: Settings and the setup update it when they save,
// views read it to hide those sites.
const sitesOffState = ref<string[]>([]);
let loading: Promise<void> | null = null;
let revision = 0;

export const setSitesOff = (sites: readonly string[]): void => {
  revision++;
  sitesOffState.value = [...sites];
};

/** Read the setting once (again with `reload`); the ref updates when it is read. */
export const loadSitesOff = (reload = false): Promise<void> => {
  if (!loading || reload) {
    const request = ++revision;
    loading = new Promise<void>((resolve) => onWebviewReady(resolve))
      .then(() => api.getSettings())
      .then((settings) => {
        if (request === revision) setSitesOff(settings.sources_off ?? []);
      })
      .catch(() => {
        // Keep the last known value; the next load reads it again.
        if (request === revision) loading = null;
      });
  }
  return loading;
};

export const useSitesOff = () => {
  void loadSitesOff();
  return readonly(sitesOffState);
};

if (typeof window !== "undefined") {
  window.addEventListener("wlib-refresh-library", (event) => {
    // Sites turned off are a setting: a change to some games leaves them.
    if (!refreshEventGameIds(event)) void loadSitesOff(true);
  });
}

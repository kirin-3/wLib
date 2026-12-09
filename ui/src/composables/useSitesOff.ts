// SPDX-License-Identifier: GPL-3.0-or-later
import { readonly, ref } from "vue";
import { api } from "../services/api";

// The sites the user turned off in Settings (`sources_off`, design D11).
// One copy for every view: Settings and the setup update it when they save,
// views read it to hide those sites.
const sitesOffState = ref<string[]>([]);
let loading: Promise<void> | null = null;

export const setSitesOff = (sites: readonly string[]): void => {
  sitesOffState.value = [...sites];
};

/** Read the setting once (again with `reload`); the ref updates when it is read. */
export const loadSitesOff = (reload = false): Promise<void> => {
  if (!loading || reload) {
    loading = api.getSettings()
      .then((settings) => setSitesOff(settings.sources_off ?? []))
      .catch(() => {
        // Keep the last known value; the next load reads it again.
        loading = null;
      });
  }
  return loading;
};

export const useSitesOff = () => {
  void loadSitesOff();
  return readonly(sitesOffState);
};

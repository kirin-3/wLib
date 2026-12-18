// SPDX-License-Identifier: GPL-3.0-or-later
import { readonly, ref } from "vue";
import { api, onWebviewReady } from "../services/api";
import { refreshEventGameIds } from "../utils/libraryRefresh";
import { setNetworkPolicyState } from "../utils/networkPolicy";

// The effective sites turned off on this device (`effective_sources_off`) and
// the device-local `local_only` switch. One copy for every view: Settings and
// setup update it when they save; views read it to hide disabled sites and
// guard remote media / one-time prompts.
const sitesOffState = ref<string[]>([]);
const localOnlyState = ref(false);
let loading: Promise<void> | null = null;
let revision = 0;
export const policyLoaded = ref(false);

export const setSitesOff = (sites: readonly string[]): void => {
  revision++;
  sitesOffState.value = [...sites];
  setNetworkPolicyState({ sitesOff: sites });
};

export const setLocalOnly = (enabled: boolean): void => {
  revision++;
  localOnlyState.value = enabled;
  setNetworkPolicyState({ localOnly: enabled });
};

export const setNetworkPolicy = (policy: {
  sitesOff?: readonly string[] | undefined;
  localOnly?: boolean | undefined;
}): void => {
  revision++;
  if (policy.sitesOff !== undefined) {
    sitesOffState.value = [...policy.sitesOff];
  }
  if (typeof policy.localOnly === "boolean") {
    localOnlyState.value = policy.localOnly;
  }
  setNetworkPolicyState(policy);
  if (policy.sitesOff && typeof policy.localOnly === "boolean") policyLoaded.value = true;
};

/** Read the settings once (again with `reload`); refs update when loaded. */
export const loadSitesOff = (reload = false): Promise<void> => {
  if (!loading || reload) {
    const request = ++revision;
    loading = new Promise<void>((resolve) => onWebviewReady(resolve))
      .then(() => api.getSettings())
      .then((settings) => {
        if (request === revision) {
          const effective = settings.effective_sources_off ?? settings.sources_off ?? [];
          const localOnly = settings.local_only === true;
          sitesOffState.value = [...effective];
          localOnlyState.value = localOnly;
          setNetworkPolicyState({ sitesOff: effective, localOnly });
          policyLoaded.value = true;
        }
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

export const useLocalOnly = () => {
  void loadSitesOff();
  return readonly(localOnlyState);
};

if (typeof window !== "undefined") {
  window.addEventListener("wlib-refresh-library", (event) => {
    // Sites turned off are a setting: a change to some games leaves them.
    if (!refreshEventGameIds(event)) void loadSitesOff(true);
  });
  window.addEventListener("wlib-network-policy-changed", (event) => {
    const detail = (event as CustomEvent<{ local_only?: boolean; effective_sources_off?: string[] }>).detail;
    if (detail && typeof detail === "object") {
      setNetworkPolicy({
        localOnly: typeof detail.local_only === "boolean" ? detail.local_only : undefined,
        sitesOff: Array.isArray(detail.effective_sources_off) ? detail.effective_sources_off : undefined,
      });
    } else {
      void loadSitesOff(true);
    }
  });
}

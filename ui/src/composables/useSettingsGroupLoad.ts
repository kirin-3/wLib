// SPDX-License-Identifier: GPL-3.0-or-later
// Loads the values of one settings group, and loads them again when the user
// presses Retry on the Settings page. Without this a group that failed once kept
// its fields disabled until the page was opened again.
import { inject, onMounted, ref, watch, type InjectionKey, type Ref } from "vue";
import { t, tEnglish, type TextName } from "../i18n";
import { onWebviewReady } from "../services/api";

export interface SettingsLoadSignal {
  /** Goes up at each Retry. */
  attempt: Ref<number>;
  /** Tells the page whether the group could load, for the Retry line. */
  report: (title: string, ok: boolean) => void;
}
export const settingsLoadSignal: InjectionKey<SettingsLoadSignal> = Symbol("settings-load");

/**
 * `load` throws when it cannot load. Retry calls it again only while the group
 * has not loaded, so it never replaces something that the user typed.
 */
export function useSettingsGroupLoad(name: TextName, load: () => Promise<void>) {
  const title = t(name);
  const page = inject(settingsLoadSignal, null);
  const loaded = ref(false);
  const failed = ref(false);
  let running = false;
  const run = async () => {
    if (loaded.value || running) return;
    running = true;
    try {
      await load();
      loaded.value = true;
      failed.value = false;
      page?.report(title, true);
    } catch (error) {
      console.error(`Could not load the ${tEnglish(name)} settings`, error);
      failed.value = true;
      page?.report(title, false);
    } finally {
      running = false;
    }
  };
  onMounted(() => onWebviewReady(() => void run()));
  if (page) watch(page.attempt, () => void run());
  return { loaded, failed };
}

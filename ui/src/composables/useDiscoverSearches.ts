// SPDX-License-Identifier: GPL-3.0-or-later
// The saved searches of Discover: the list, and each change as one request.
// useSavedSearchActions.ts connects them to the page.
import { computed, ref, shallowRef } from "vue";
import {
  api,
  type DiscoverSavedFilterValue,
  type DiscoverSavedSearches,
  type DiscoverSearchesResponse,
} from "../services/api";
import { notifyError, notifyUndo } from "../utils/toast";

const saved = shallowRef<DiscoverSavedSearches>({ searches: [], default: "" });
const loaded = ref(false);

// One request at a time: each answer has the whole list, so an older answer
// must never replace a newer one.
let queue: Promise<unknown> = Promise.resolve();
const send = <T extends DiscoverSearchesResponse>(request: () => Promise<T>): Promise<T | DiscoverSearchesResponse> => {
  const run = async (): Promise<T | DiscoverSearchesResponse> => {
    try {
      const answer = await request();
      // A refused change also has the list: another device can have changed it.
      if (answer.saved) {
        saved.value = answer.saved;
        loaded.value = true;
      }
      return answer;
    } catch (error) {
      console.error("Saved searches request failed", error);
      return { success: false };
    }
  };
  const next = queue.then(run);
  queue = next;
  return next;
};

/** Read the list again; a sync or an import can change it. */
const load = async (): Promise<void> => {
  const answer = await send(() => api.getDiscoverSearches());
  if (!answer.success) console.warn("Could not read the saved searches:", answer.error);
};

const save = (name: string, search: string, filters: Record<string, DiscoverSavedFilterValue>, mode: "create" | "replace" | "update") =>
  send(() => api.saveDiscoverSearch(name, search, filters, mode));
const rename = (name: string, newName: string) => send(() => api.renameDiscoverSearch(name, newName));
const setDefault = (name: string) => send(() => api.setDefaultDiscoverSearch(name));

/** Delete with an Undo notice; `restored` runs after the Undo. */
async function remove(name: string, restored: (name: string) => void): Promise<boolean> {
  const answer = await send(() => api.deleteDiscoverSearch(name));
  if (!answer.success || !("removed" in answer) || !answer.removed) {
    notifyError(answer.error || "Could not delete the saved search.");
    return false;
  }
  const { removed, index = 0, was_default: wasDefault = false } = answer;
  // The page moves the focus to the pill that takes this one's place.
  notifyUndo(`Deleted the saved search “${removed.name}”.`, async () => {
    const back = await send(() => api.restoreDiscoverSearch(removed, index, wasDefault));
    if (back.success) restored(removed.name);
    else notifyError(back.error || "Could not bring the saved search back.");
  }, { keepFocus: true });
  return true;
}

// Read-only outside this module.
const list = computed(() => saved.value);
const known = computed(() => loaded.value);

export const useDiscoverSearches = () => ({ saved: list, loaded: known, load, save, rename, remove, setDefault });

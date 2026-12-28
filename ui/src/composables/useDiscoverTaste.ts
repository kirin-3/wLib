// SPDX-License-Identifier: GPL-3.0-or-later
// The taste behind the "For you" sort of Discover: the boosted and ignored
// tags and the strongest tags. It owns the change, the reset and its Undo.
// `revision` goes up after each change here, so the page knows that its order
// is old.
import { computed, ref, shallowRef } from "vue";
import { t } from "../i18n/index.ts";
import { api, type DiscoverTasteChoice, type DiscoverTasteChoices, type DiscoverTasteResponse, type DiscoverTasteTag } from "../services/api";
import { EMPTY_TASTE, mergeTasteTags } from "../utils/discoverTaste";
import { notifyError, notifyUndo } from "../utils/toast";

const taste = shallowRef<DiscoverTasteChoices>(EMPTY_TASTE);
const tags = shallowRef<DiscoverTasteTag[]>([]);
/** How many games of the user the tags come from. */
const games = ref(0);
const revision = ref(0);
/** "" while the tags are there; what went wrong else. */
const loadError = ref("");
const loading = ref(false);
/** Why the last change was not saved, for the window. */
const saveError = ref("");

// One request at a time: each answer has all choices, so an older answer must
// never replace a newer one.
let queue: Promise<unknown> = Promise.resolve();
const inOrder = <T>(run: () => Promise<T>): Promise<T> => {
  const next = queue.then(run, run);
  queue = next.catch(() => undefined);
  return next;
};

/** A refused change also has the stored choices. */
function apply(result: DiscoverTasteResponse): void {
  if (result.taste) taste.value = result.taste;
}

/** Read the choices and the strongest tags; the window does it each time it opens. */
const load = (): Promise<void> =>
  inOrder(async () => {
    loading.value = true;
    saveError.value = "";
    const result = await api.getDiscoverTaste();
    loading.value = false;
    loadError.value = result.success ? "" : result.error || t("discover.taste.could_not_read_your_taste");
    if (!result.success) return;
    apply(result);
    tags.value = result.tags ?? [];
    games.value = result.games ?? 0;
  });

/** The new choices and strengths, with every tag at its place. */
async function readAgain(): Promise<void> {
  const result = await api.getDiscoverTaste();
  if (!result.success) return;
  apply(result);
  tags.value = mergeTasteTags(tags.value, result.tags ?? []);
  games.value = result.games ?? 0;
}

async function change<T extends DiscoverTasteResponse>(run: () => Promise<T>, failed: string): Promise<T> {
  return inOrder(async () => {
    const result = await run();
    apply(result);
    saveError.value = result.success ? "" : result.error || failed;
    if (result.success) {
      revision.value += 1;
      await readAgain();
    }
    return result;
  });
}

const set = (tag: string, choice: DiscoverTasteChoice): Promise<boolean> =>
  change(() => api.setDiscoverTaste(tag, choice), t("discover.taste.could_not_save_the_change")).then((result) => result.success === true);

async function restore(removed: DiscoverTasteChoices): Promise<void> {
  const result = await change(() => api.restoreDiscoverTaste(removed), t("discover.taste.could_not_put_your_choices"));
  // The window can be closed by now.
  if (!result.success) notifyError(result.error || t("discover.taste.could_not_put_your_choices_back"));
}

/** All tags back to normal, with Undo. */
async function reset(): Promise<void> {
  const result = await change(() => api.resetDiscoverTaste(), t("discover.taste.could_not_reset_your_taste"));
  const removed = result.removed;
  if (result.success && removed) notifyUndo(t("discover.taste.all_tags_are_back"), () => restore(removed), { keepFocus: true });
}

/** A sync or an import can change the choices while the window is open. The page keeps its order until the next search. */
const refresh = (): Promise<void> => inOrder(readAgain);

// Read-only outside this module.
export const useDiscoverTaste = () => ({
  taste: computed(() => taste.value),
  tags: computed(() => tags.value),
  games: computed(() => games.value),
  revision: computed(() => revision.value),
  loading: computed(() => loading.value),
  loadError: computed(() => loadError.value),
  saveError: computed(() => saveError.value),
  load,
  set,
  reset,
  refresh,
});

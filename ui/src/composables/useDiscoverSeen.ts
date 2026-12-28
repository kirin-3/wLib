// SPDX-License-Identifier: GPL-3.0-or-later
// "Mark all as seen" of Discover, its message and Undo. `revision` goes up
// after each change, so the page loads its results again: the Undo can come
// after the page was left and opened again.
import { computed, ref } from "vue";
import { t } from "../i18n/index.ts";
import { api, type DiscoverSeenResponse } from "../services/api";
import { discoverSeenMessage } from "../utils/discoverSeen";
import { notify, notifyError, notifyUndo } from "../utils/toast";

const revision = ref(0);
const marking = ref(false);

function fail(result: DiscoverSeenResponse, message: string): void {
  // The errors with a code are plain text; any other one is a database message
  // that means nothing to the user.
  if (!result.error_code && result.error) console.warn(message, result.error);
  notifyError(result.error_code && result.error ? `${message} ${result.error}.` : message);
}

async function restore(until: string, previous: string): Promise<void> {
  const result = await api.restoreDiscoverSeen(until, previous);
  if (!result.success) {
    fail(result, t("discover.seen.could_not_bring_back"));
    return;
  }
  revision.value += 1;
}

/**
 * Mark every game added up to `until` as seen. `until` comes with the results
 * on the page. True when it is stored.
 */
async function markSeen(until: string): Promise<boolean> {
  if (marking.value) return false;
  marking.value = true;
  const result = await api.markDiscoverSeen(until);
  marking.value = false;
  const { since, previous } = result;
  if (!result.success || !since) {
    fail(result, t("discover.seen.could_not_mark_the_games"));
    return false;
  }
  revision.value += 1;
  const message = discoverSeenMessage(result.count ?? 0);
  // Another device marked them already: there is nothing to undo.
  if (since === previous) notify(message, "success");
  // The page keeps the focus on its button.
  else notifyUndo(message, () => restore(since, previous ?? ""), { key: "discover-seen", keepFocus: true });
  return true;
}

// Read-only outside this module.
export const useDiscoverSeen = () => ({
  revision: computed(() => revision.value),
  marking: computed(() => marking.value),
  markSeen,
});

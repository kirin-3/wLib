// SPDX-License-Identifier: GPL-3.0-or-later
// The Hidden list of Discover, shared by the page, the preview and the Hidden
// list window: it holds the list and owns hide, unhide, their messages and
// Undo. `revision` goes up after each change, so the page loads its results
// again.
import { computed, ref, shallowRef } from "vue";
import { t } from "../i18n/index.ts";
import {
  api,
  type DiscoverHiddenEntry,
  type DiscoverHiddenKind,
  type DiscoverHiddenList,
  type DiscoverHiddenResponse,
} from "../services/api";
import { EMPTY_HIDDEN_LIST, hiddenEntryValue, hideMessage, unhideMessage } from "../utils/discoverHidden";
import { notify, notifyError, notifyUndo } from "../utils/toast";

const hidden = shallowRef<DiscoverHiddenList>(EMPTY_HIDDEN_LIST);
const revision = ref(0);
let loaded = false;

// One request at a time: each answer has the whole list, so an older answer
// must never replace a newer one.
let queue: Promise<unknown> = Promise.resolve();
const inOrder = <T>(run: () => Promise<T>): Promise<T> => {
  const next = queue.then(run, run);
  queue = next.catch(() => undefined);
  return next;
};

function apply(result: DiscoverHiddenResponse, reading = false): void {
  if (!result.success || !result.hidden) return;
  const changed = JSON.stringify(result.hidden) !== JSON.stringify(hidden.value);
  const first = reading && !loaded;
  loaded = true;
  if (!changed) return;
  hidden.value = result.hidden;
  // The first read changes nothing: searches already use the stored list. A
  // hide does, also when the first read failed.
  if (!first) revision.value += 1;
}

/** Read the list again; a sync or an import can change it. */
const load = (): Promise<void> => inOrder(async () => apply(await api.getDiscoverHidden(), true));

async function restore(kind: DiscoverHiddenKind, entry: DiscoverHiddenEntry): Promise<void> {
  const result = await inOrder(async () => {
    const answer = await api.restoreDiscoverHidden(kind, entry);
    apply(answer);
    return answer;
  });
  if (!result.success) notifyError(result.error || t("discover.hide.could_not_put_the_entry"));
}

async function removeEntry(kind: DiscoverHiddenKind, value: string) {
  return inOrder(async () => {
    const answer = await api.unhideInDiscover(kind, value);
    apply(answer);
    return answer;
  });
}

async function undoHide(kind: DiscoverHiddenKind, value: string): Promise<void> {
  const result = await removeEntry(kind, value);
  if (!result.success) notifyError(result.error || t("discover.hide.could_not_undo_the_hide"));
}

/** Hide a game (`value` is its card key), a developer or a tag. True when it is on the list. */
async function hide(kind: DiscoverHiddenKind, value: string): Promise<boolean> {
  const result = await inOrder(async () => {
    const answer = await api.hideInDiscover(kind, value);
    apply(answer);
    return answer;
  });
  if (!result.success || result.entry === undefined) {
    notifyError(result.error || t(`discover.hide.could_not_hide.${kind}`));
    return false;
  }
  const entry = result.entry;
  const message = hideMessage(kind, entry, result.matched ?? 0, result.added);
  // Discover moves the focus to the card that takes the hidden one's place.
  if (result.added) notifyUndo(message, () => undoHide(kind, hiddenEntryValue(entry)), { keepFocus: true });
  else notify(message, "info");
  return true;
}

/** Remove one entry; `value` names it (a listing ID for a game). */
async function unhide(kind: DiscoverHiddenKind, value: string): Promise<boolean> {
  const result = await removeEntry(kind, value);
  if (!result.success) {
    notifyError(result.error || t("discover.hide.could_not_change_the_hidden"));
    return false;
  }
  const removed = result.removed;
  if (removed) notifyUndo(unhideMessage(kind, removed), () => restore(kind, removed));
  return true;
}

// Read-only outside this module.
const list = computed(() => hidden.value);
const changes = computed(() => revision.value);

export const useDiscoverHidden = () => ({ hidden: list, revision: changes, load, hide, unhide });

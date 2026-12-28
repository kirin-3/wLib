// SPDX-License-Identifier: GPL-3.0-or-later
// Connects the saved searches to the Discover page: which pill is active, what
// a click loads, the name field of "Save search", and where the focus goes.
import { computed, nextTick, ref, watch, type Ref } from "vue";
import { t } from "../i18n/index.ts";
import type { DiscoverHiddenList } from "../services/api";
import { confirmAction } from "../utils/confirm";
import {
  activeSavedSearch,
  applySavedSearch,
  discoverIsNeutral,
  findSavedSearch,
  savedFiltersOf,
  savedSearchText,
  updatedFilters,
} from "../utils/discoverSearches";
import { clearDiscoverFilters, discoverSession, type DiscoverViewState } from "../utils/discoverView";
import { notify, notifyError } from "../utils/toast";
import { useDiscoverSearches } from "./useDiscoverSearches";

export function useSavedSearchActions(page: {
  view: Ref<DiscoverViewState>;
  /** The view without the filters that this catalog cannot use. */
  usable: Readonly<Ref<DiscoverViewState>>;
  search: Ref<string>;
  hidden: Readonly<Ref<DiscoverHiddenList>>;
  /** The element that holds the pills. */
  root: () => HTMLElement | null;
  focusSearch: () => void;
  /** The search and filters changed by a click, not by typing. */
  loaded: () => void;
}) {
  const { view, search, hidden } = page;
  const store = useDiscoverSearches();
  const { saved } = store;

  const loadedName = ref(discoverSession.activeSearch);
  watch(loadedName, (name) => { discoverSession.activeSearch = name; }, { flush: "sync" });
  const active = computed(() => activeSavedSearch(saved.value.searches, loadedName.value, view.value, search.value, hidden.value));
  // A pill that is active by its content stays active when the user goes on
  // from there. Without search text and filters, the loaded one is forgotten.
  watch([active, store.loaded], ([now, known]) => { if (known) loadedName.value = now?.name ?? ""; });

  const saveOpen = ref(false);
  const canSave = computed(() => !discoverIsNeutral(page.usable.value, search.value) && (active.value === null || active.value.changed));
  watch(canSave, (can) => { if (!can) saveOpen.value = false; });

  // --- Focus -------------------------------------------------------------------
  const pills = () => [...(page.root()?.querySelectorAll<HTMLElement>("[data-saved-search]") ?? [])];
  const pillNamed = (name: string) => pills().find((pill) => pill.dataset.savedSearch === name);
  async function focusPill(find: () => HTMLElement | undefined, onlyWhenLost = true): Promise<void> {
    await nextTick();
    const now = document.activeElement;
    if (onlyWhenLost && now !== null && now !== document.body) return;
    const pill = find();
    if (pill) pill.focus();
    else page.focusSearch();
  }

  // --- Load ----------------------------------------------------------------------
  function show(name: string, text?: string): void {
    const entry = findSavedSearch(saved.value.searches, name);
    if (!entry) return;
    view.value = applySavedSearch(view.value, entry, hidden.value);
    search.value = text ?? entry.search;
    loadedName.value = entry.name;
    page.loaded();
  }

  /** A click on a pill: load it, go back to it, or turn it off. */
  function choose(name: string): void {
    if (active.value?.name !== name || active.value.changed) { show(name); return; }
    view.value = clearDiscoverFilters(view.value);
    search.value = "";
    loadedName.value = "";
    page.loaded();
  }

  /** The first visit after a start. A search text handed over by the Library stays. */
  function showDefault(): void {
    if (saved.value.default) show(saved.value.default, search.value.trim() ? search.value : undefined);
  }

  // --- Change --------------------------------------------------------------------
  /** Save under a new name. Returns the error for the name field, or "". */
  async function saveAs(name: string): Promise<string> {
    const text = savedSearchText(search.value);
    const filters = savedFiltersOf(view.value);
    let answer = await store.save(name, text, filters, "create");
    if (answer.error_code === "name_in_use") {
      const used = findSavedSearch(saved.value.searches, name)?.name ?? name.trim();
      const replace = await confirmAction({
        title: t("discover.saved.save_as.title"),
        message: t("discover.saved.save_as.message", { used }),
        confirmLabel: t("common.button.replace"),
      });
      if (!replace) return "";
      answer = await store.save(name, text, filters, "replace");
    }
    if (!answer.success) return answer.error || t("discover.saved.could_not_save_this_search");
    const stored = findSavedSearch(saved.value.searches, name)?.name ?? "";
    loadedName.value = stored;
    saveOpen.value = false;
    // Its button goes away with the name field.
    await focusPill(() => pillNamed(stored));
    return "";
  }

  async function update(name: string): Promise<void> {
    const entry = findSavedSearch(saved.value.searches, name);
    if (!entry) return;
    const answer = await store.save(name, savedSearchText(search.value), updatedFilters(view.value, entry, hidden.value), "update");
    if (answer.success) notify(t("discover.saved.updated_the_saved_search", { name }), "success");
    else notifyError(answer.error || t("discover.saved.could_not_update_the_saved"));
    await focusPill(() => pills()[0]);
  }

  /** Returns the error for the name field, or "". */
  async function rename(name: string, newName: string): Promise<string> {
    // The new list comes first, and the old name is not in it.
    const wasLoaded = loadedName.value === name;
    const answer = await store.rename(name, newName);
    if (answer.success) {
      if (wasLoaded) loadedName.value = findSavedSearch(saved.value.searches, newName)?.name ?? "";
      return "";
    }
    // Its pill and the name field are gone.
    if (answer.error_code === "not_found") {
      notifyError(answer.error || t("discover.saved.this_saved_search_no_longer"));
      await focusPill(() => pills()[0]);
      return "";
    }
    return answer.error || t("discover.saved.could_not_rename_the_saved");
  }

  async function remove(name: string): Promise<void> {
    const index = saved.value.searches.findIndex((item) => item.name === name);
    await store.remove(name, (back) => void focusPill(() => pillNamed(back)));
    await focusPill(() => pills()[index] ?? pills().at(-1));
  }

  async function setDefault(name: string): Promise<void> {
    const answer = await store.setDefault(name);
    if (!answer.success) notifyError(answer.error || t("discover.saved.could_not_change_the_default"));
    else if (name) notify(t("discover.saved.is_the_default_it_loads", { name }), "success");
    else notify(t("discover.saved.no_default_after_a_start"), "success");
    await focusPill(() => pills()[0]);
  }

  return {
    saved, active, canSave, saveOpen, load: store.load, showDefault, choose, saveAs, update, rename, remove, setDefault,
    /** After a page that was unloaded in the tray came back. */
    resume: () => { loadedName.value = discoverSession.activeSearch; },
    /** The loaded saved search, for a view that is put back later with Undo. */
    loadedName: (): string => loadedName.value,
    setLoadedName: (name: string): void => { loadedName.value = name; },
  };
}

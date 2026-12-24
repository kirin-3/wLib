// SPDX-License-Identifier: GPL-3.0-or-later
// The menu of a tag, developer or engine link in a game dialog: "Show in
// Library", "Search in Discover" and the dialog's own items. It opens with a
// right-click, the context-menu key, Shift+F10 and the controller Menu button,
// and looks the value up on the other page while it is open.
import { computed, shallowRef, watch } from "vue";
import type { ContextMenuItem } from "../components/ContextMenu.vue";
import { api } from "../services/api";
import {
  createDiscoverLookup,
  filterLinkItems,
  lookupInLibrary,
  type FilterLink,
  type FilterLookup,
  type FilterPage,
  type FilterTarget,
} from "../utils/filterLinks";
import { discoverTagKey } from "../utils/discoverView";
import { refreshEventGameIds } from "../utils/libraryRefresh";
import { isPendingRemoval } from "../utils/pendingRemovals";
import { useDiscoverHidden } from "./useDiscoverHidden";
import { gamesStore } from "./useGamesStore";
import { useSitesOff } from "./useSitesOff";

const { hidden, load: loadHidden } = useDiscoverHidden();
const discover = createDiscoverLookup({
  status: () => api.getDiscoverStatus(),
  filters: () => api.getDiscoverFilters(),
  developers: (name) => api.searchDiscoverDevelopers(name),
  hidden: async () => {
    await loadHidden();
    return hidden.value;
  },
});
// The lists follow the installed catalog and the sites that are on.
watch(useSitesOff(), discover.clear);
if (typeof window !== "undefined") {
  window.addEventListener("wlib-refresh-library", (event) => { if (!refreshEventGameIds(event)) discover.clear(); });
}

interface OpenMenu {
  target: FilterTarget;
  trigger: HTMLElement;
  x: number;
  y: number;
  extra: ContextMenuItem[];
}

const isMenuKey = (event: KeyboardEvent): boolean =>
  event.key === "ContextMenu" || (event.key === "F10" && event.shiftKey);

/** `page` is the page the dialog belongs to. */
export function useFilterLinkMenu(page: FilterPage) {
  const menu = shallowRef<OpenMenu | null>(null);
  const other = shallowRef<FilterLookup>({ state: "loading" });

  const own = computed<FilterLookup>(() => {
    const target = menu.value?.target;
    if (!target) return { state: "loading" };
    // A hidden tag of a preview is no filter.
    const isHidden = page === "discover" && target.kind === "tag"
      && hidden.value.tags.some((tag) => discoverTagKey(tag) === discoverTagKey(target.value));
    return isHidden ? { state: "hidden" } : { state: "found", values: [target.value] };
  });
  const lookups = computed(() => (page === "library" ? { library: own.value, discover: other.value } : { library: other.value, discover: own.value }));
  const items = computed<ContextMenuItem[]>(() =>
    menu.value ? [...filterLinkItems(lookups.value.library, lookups.value.discover), ...menu.value.extra] : []);

  /** `extra` are the dialog's own items; the first one gets a separator. */
  function open(event: MouseEvent | KeyboardEvent, target: FilterTarget, extra: ContextMenuItem[] = [], trigger = event.currentTarget as HTMLElement): void {
    // A context-menu key can send both a keydown and a contextmenu event.
    event.preventDefault();
    if (menu.value?.trigger === trigger) return;
    const rect = trigger.getBoundingClientRect();
    // A click of the keyboard or controller has no pointer position.
    const atPointer = event.type === "contextmenu" && event instanceof MouseEvent && (event.clientX > 0 || event.clientY > 0);
    const opened: OpenMenu = {
      target,
      trigger,
      x: atPointer ? event.clientX : rect.left,
      y: atPointer ? event.clientY : rect.bottom,
      extra: extra.map((item, index) => (index === 0 ? { ...item, separatorBefore: true } : item)),
    };
    menu.value = opened;
    if (page === "discover") {
      other.value = lookupInLibrary(target, gamesStore.games.value.filter((game) => !isPendingRemoval(game.id)));
      return;
    }
    other.value = { state: "loading" };
    void discover.lookup(target).then((answer) => { if (menu.value === opened) other.value = answer; });
  }

  function onKeydown(event: KeyboardEvent, target: FilterTarget, extra: ContextMenuItem[] = [], trigger = event.currentTarget as HTMLElement): void {
    if (isMenuKey(event)) open(event, target, extra, trigger);
  }

  /** The link of a page entry; null for an item of the dialog. */
  function linkOf(id: string): FilterLink | null {
    const target = menu.value?.target;
    const to: FilterPage | null = id === "show-library" ? "library" : id === "search-discover" ? "discover" : null;
    if (!target || !to) return null;
    const found = lookups.value[to];
    return found.state === "found" ? { page: to, target, values: found.values } : null;
  }

  const close = (): void => { menu.value = null; };

  return { menu, items, open, onKeydown, linkOf, close };
}

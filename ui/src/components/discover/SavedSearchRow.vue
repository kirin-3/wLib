<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// The saved searches of Discover as one row of pills. A click loads one; the
// actions menu opens by right-click, the menu key, Shift+F10, the controller's
// Menu button, and the button beside the active pill. The row scrolls sideways.
// composables/useSavedSearchActions.ts does the work.
import { computed, nextTick, ref, shallowRef, useTemplateRef, watch } from "vue";
import { IconDots, IconStarFilled } from "@tabler/icons-vue";
import ContextMenu from "../ContextMenu.vue";
import SearchNameField from "./SearchNameField.vue";
import { usePageHold } from "../../composables/usePageResume";
import { t } from "../../i18n";
import type { DiscoverSavedSearch, DiscoverSavedSearches } from "../../services/api";
import { savedSearchMenuItems, type ActiveSavedSearch, type SavedSearchAction } from "../../utils/discoverSearches";
import type { Direction } from "../../utils/controllerInput";
import { toCssPx } from "../../utils/interfaceScalePreference";
import { crossesRow, focusInView, nextFocus } from "../../utils/spatialFocus";

const props = defineProps<{
  saved: DiscoverSavedSearches;
  active: ActiveSavedSearch | null;
  /** Returns the error for the name field, or "". */
  rename: (name: string, newName: string) => Promise<string>;
}>();
const emit = defineEmits<{ choose: [name: string]; update: [name: string]; setDefault: [name: string]; remove: [name: string] }>();

const row = useTemplateRef<HTMLElement>("row");
const pillOf = (name: string) => row.value?.querySelector<HTMLElement>(`[data-saved-search="${CSS.escape(name)}"]`) ?? null;

const isActive = (item: DiscoverSavedSearch) => props.active?.name === item.name;
const isChanged = (item: DiscoverSavedSearch) => isActive(item) && props.active?.changed === true;
const hint = (item: DiscoverSavedSearch) =>
  isChanged(item) ? t("discover.saved.go_back_to_the_saved") : isActive(item) ? t("discover.saved.clear_this_search") : t("discover.saved.load_this_search");

// The active pill can be outside the visible part, such as the default at the start.
watch(() => props.active?.name, async (name) => {
  await nextTick();
  const box = row.value;
  const pill = name ? pillOf(name)?.parentElement : null;
  if (!box || !pill) return;
  const room = box.getBoundingClientRect();
  const place = pill.getBoundingClientRect();
  const left = toCssPx(place.left - room.left) - 4;
  const right = toCssPx(place.right - room.right) + 4;
  if (left < 0) box.scrollLeft += left;
  else if (right > 0) box.scrollLeft += Math.min(right, left);
}, { immediate: true });

// --- The name field ------------------------------------------------------------
const renaming = ref("");
watch(() => props.saved, (saved) => {
  if (!saved.searches.some((item) => item.name === renaming.value)) renaming.value = "";
});
async function submitName(name: string): Promise<string> {
  const old = renaming.value;
  const error = await props.rename(old, name);
  if (error) return error;
  renaming.value = "";
  const key = name.trim().toLowerCase();
  const renamed = props.saved.searches.find((item) => item.name.toLowerCase() === key);
  await nextTick();
  if (renamed) pillOf(renamed.name)?.focus();
  return "";
}
async function cancelRename(): Promise<void> {
  const name = renaming.value;
  renaming.value = "";
  await nextTick();
  pillOf(name)?.focus();
}
/** Controller B: true when a name field was open. */
const closeField = (): boolean => {
  if (!renaming.value) return false;
  void cancelRename();
  return true;
};

/** A controller move up or down that would jump over the row lands on a pill:
 *  the active one, else the nearest one in view. */
function catchMove(direction: Direction): boolean {
  const box = row.value;
  const from = document.activeElement;
  if ((direction !== "up" && direction !== "down") || !box || !from || box.contains(from)) return false;
  const to = nextFocus(direction);
  const area = box.getBoundingClientRect();
  if (!to || box.contains(to) || !box.parentElement?.contains(from) || !box.parentElement.contains(to)) return false;
  if (!crossesRow(from.getBoundingClientRect(), to.getBoundingClientRect(), area)) return false;
  const middle = (element: Element) => { const rect = element.getBoundingClientRect(); return (rect.left + rect.right) / 2; };
  const near = Math.min(Math.max(middle(from), area.left), area.right);
  const pills = [...box.querySelectorAll<HTMLElement>("[data-saved-search]")];
  const target = pills.find((pill) => pill.ariaPressed === "true")
    ?? pills.sort((a, b) => Math.abs(middle(a) - near) - Math.abs(middle(b) - near))[0];
  if (!target) return false;
  focusInView(target);
  return true;
}
defineExpose({ closeField, catchMove });

// --- The menu --------------------------------------------------------------------
const menu = shallowRef<{ name: string; trigger: HTMLElement; x: number; y: number } | null>(null);
const menuItems = computed(() => {
  const name = menu.value?.name;
  return savedSearchMenuItems(name === props.saved.default, name === props.active?.name && props.active?.changed === true);
});
function openMenu(name: string, event: MouseEvent | KeyboardEvent): void {
  if (event instanceof KeyboardEvent && event.key !== "ContextMenu" && !(event.shiftKey && event.key === "F10")) return;
  event.preventDefault();
  const trigger = event.currentTarget as HTMLElement;
  const rect = trigger.getBoundingClientRect();
  const atPointer = event instanceof MouseEvent && event.type === "contextmenu";
  menu.value = { name, trigger, x: atPointer ? event.clientX : rect.left, y: atPointer ? event.clientY : rect.bottom };
}
function pick(id: string): void {
  const name = menu.value?.name;
  if (!name) return;
  const action = id as SavedSearchAction;
  if (action === "update") emit("update", name);
  else if (action === "rename") renaming.value = name;
  else if (action === "default") emit("setDefault", name === props.saved.default ? "" : name);
  else emit("remove", name);
}
usePageHold(() => (menu.value ? "the menu of a saved search is open" : ""));
</script>

<template>
  <div ref="row" class="saved-searches" role="group" :aria-label="t('discover.saved.saved_searches')">
    <template v-for="item in saved.searches" :key="item.name">
      <SearchNameField v-if="renaming === item.name" :label="t('discover.saved.new_name')" :name="item.name" :submit="submitName" @cancel="cancelRename" />
      <span v-else class="saved-search" :class="{ 'saved-search--active': isActive(item) }">
        <button
          type="button"
          class="saved-search-main"
          :data-saved-search="item.name"
          :aria-pressed="isActive(item)"
          :title="hint(item)"
          @click="emit('choose', item.name)"
          @contextmenu="openMenu(item.name, $event)"
          @keydown="openMenu(item.name, $event)"
        >
          <IconStarFilled v-if="item.name === saved.default" class="saved-search-star" aria-hidden="true" />
          <bdi>{{ item.name }}</bdi>
          <span v-if="item.name === saved.default" class="sr-only">{{ t("discover.saved.default") }}</span>
          <span v-if="isChanged(item)" class="saved-search-dot" aria-hidden="true"></span>
          <span v-if="isChanged(item)" class="sr-only">{{ t("discover.saved.changed") }}</span>
        </button>
        <button
          v-if="isActive(item)"
          type="button"
          class="saved-search-more"
          aria-haspopup="menu"
          :aria-label="t('discover.saved.actions', { item: item.name })"
          :title="t('discover.saved.actions_hint')"
          @click="openMenu(item.name, $event)"
        >
          <IconDots class="w-4 h-4" aria-hidden="true" />
        </button>
      </span>
    </template>
    <ContextMenu
      v-if="menu"
      :key="menu.name"
      :title="menu.name"
      :items="menuItems"
      :x="menu.x"
      :y="menu.y"
      :trigger="menu.trigger"
      :fallback-focus="() => (menu ? pillOf(menu.name) : null)"
      @select="pick"
      @close="menu = null"
    />
  </div>
</template>

<style scoped>
/* One line that scrolls sideways. The padding keeps the focus rings inside
   the scroll box, and the scroll padding keeps a focused pill clear of the edge. */
.saved-searches {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  min-width: 0;
  overflow-x: auto;
  scrollbar-width: thin;
  padding: 4px;
  margin: -4px;
  scroll-padding-inline: 4px;
}
.saved-search {
  position: relative;
  display: inline-flex;
  align-items: stretch;
  flex-shrink: 0;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-raised);
  color: var(--text-secondary);
  font-size: 0.8125rem;
  font-weight: 500;
  white-space: nowrap;
  transition: background-color var(--motion-fast) ease, border-color var(--motion-fast) ease, color var(--motion-fast) ease;
}
.saved-search:hover {
  border-color: var(--border-hover);
  color: var(--text-primary);
}
.saved-search--active,
.saved-search--active:hover {
  border-color: var(--selected-border);
  background: var(--selected-bg);
  color: var(--selected-text);
}
.saved-search-main {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  min-height: 2.25rem;
  padding: 0.25rem 0.875rem;
  border-radius: var(--radius-full);
}
.saved-search--active .saved-search-main {
  padding-inline-end: 0.5rem;
}
.saved-search-star {
  width: 0.75rem;
  height: 0.75rem;
  flex-shrink: 0;
  color: var(--brand);
}
.saved-search-dot {
  width: 0.5rem;
  height: 0.5rem;
  flex-shrink: 0;
  border-radius: var(--radius-full);
  background: var(--brand);
}
.saved-search-more {
  display: grid;
  place-items: center;
  min-width: 2.25rem;
  border-radius: var(--radius-full);
  color: var(--text-secondary);
}
.saved-search-more:hover {
  background: var(--bg-overlay);
  color: var(--text-primary);
}
.saved-search-main:focus-visible,
.saved-search-more:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 1px;
}
@media (pointer: coarse) {
  .saved-search-main {
    min-height: 2.75rem;
  }
  .saved-search-more {
    min-width: 2.75rem;
  }
}
</style>

<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Compact View menu for the Library toolbar: segmented Layout and Card size controls
     at the top, followed by one Sort by group with an order switch and left-checked fields. -->
<script lang="ts">
import type { Component } from "vue";
import type { CardSize, LayoutMode, SortDir, SortField } from "../../utils/libraryViewState";

export interface ViewLayoutOption {
  value: LayoutMode;
  label: string;
  icon: Component;
}

export interface ViewSortOption {
  value: SortField;
  label: string;
}
</script>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onBeforeUpdate, ref, useId, useTemplateRef } from "vue";
import { IconCheck, IconChevronDown, IconSortAscending, IconSortDescending } from "@tabler/icons-vue";
import { t } from "../../i18n";
import { toCssPx } from "../../utils/interfaceScalePreference";
import { sortOrderPhrase } from "../../utils/libraryViewState";
import { viewMenuKeyAction, type ViewMenuRow } from "../../utils/viewMenuKeyboard";

const CARD_SIZE_STEPS: ReadonlyArray<{ size: CardSize; short: string; label: string }> = [
  { size: 0, short: "XS", label: t("library.view_menu.smallest") },
  { size: 1, short: "S", label: t("library.view_menu.small") },
  { size: 2, short: "M", label: t("library.view_menu.medium") },
  { size: 3, short: "L", label: t("library.view_menu.large") },
  { size: 4, short: "XL", label: t("library.view_menu.largest") },
];

const props = defineProps<{
  layoutMode: LayoutMode;
  layoutOptions: readonly ViewLayoutOption[];
  cardSize: CardSize;
  sortBy: SortField;
  sortDir: SortDir;
  sortOptions: readonly ViewSortOption[];
  ascLabel: string;
  descLabel: string;
  sortSummary: string;
}>();

const emit = defineEmits<{
  "select-layout": [layout: LayoutMode];
  "select-card-size": [size: CardSize];
  "select-sort": [field: SortField];
  "select-dir": [dir: SortDir];
}>();

const open = ref(false);
const root = useTemplateRef<HTMLElement>("root");
const toggleButton = useTemplateRef<HTMLButtonElement>("toggleButton");
const panel = useTemplateRef<HTMLElement>("panel");
const menuId = useId();

const currentLayout = computed(
  () => props.layoutOptions.find((option) => option.value === props.layoutMode) ?? props.layoutOptions[0]!,
);
const currentCardSizeLabel = computed(
  () => CARD_SIZE_STEPS.find((step) => step.size === props.cardSize)?.label ?? t("library.view_menu.medium"),
);
const showCardSize = computed(() => props.layoutMode !== "list");

// "Last played" and ", least recent first": the summary split so the order can hide on its own.
const sortFieldLabel = computed(
  () => props.sortOptions.find((option) => option.value === props.sortBy)?.label ?? "",
);
const sortOrderSuffix = computed(() => t("library.sort_order_suffix", { order: sortOrderPhrase(props.sortBy, props.sortDir) }));

const buttonLabel = computed(() => t("library.view_menu.view_sorted", { current_layout: currentLayout.value.label, sort_summary: props.sortSummary }));
const buttonTitle = computed(() => t("library.view_menu.view_options_layout_sorted", { current_layout: currentLayout.value.label, sort_summary: props.sortSummary }));

// Flat item refs in DOM order so keyboard navigation maps cleanly to visual rows.
let itemRefs: HTMLButtonElement[] = [];
onBeforeUpdate(() => { itemRefs = []; });
function setItemRef(el: unknown, index: number) {
  if (el instanceof HTMLButtonElement) itemRefs[index] = el;
}

const layoutOffset = 0;
const cardSizeOffset = computed(() => props.layoutOptions.length);
const orderOffset = computed(() => cardSizeOffset.value + (showCardSize.value ? CARD_SIZE_STEPS.length : 0));
const sortOffset = computed(() => orderOffset.value + 2);

const keyboardRows = computed<ViewMenuRow[]>(() => {
  const rows: ViewMenuRow[] = [];
  const activeLayoutIdx = Math.max(0, props.layoutOptions.findIndex((o) => o.value === props.layoutMode));
  rows.push({
    indices: props.layoutOptions.map((_, i) => layoutOffset + i),
    preferredIndex: layoutOffset + activeLayoutIdx,
  });
  if (showCardSize.value) {
    const activeSizeIdx = Math.max(0, CARD_SIZE_STEPS.findIndex((s) => s.size === props.cardSize));
    rows.push({
      indices: CARD_SIZE_STEPS.map((_, i) => cardSizeOffset.value + i),
      preferredIndex: cardSizeOffset.value + activeSizeIdx,
    });
  }
  rows.push({
    indices: [orderOffset.value, orderOffset.value + 1],
    preferredIndex: orderOffset.value + (props.sortDir === "desc" ? 1 : 0),
  });
  props.sortOptions.forEach((_, i) => {
    rows.push({ indices: [sortOffset.value + i] });
  });
  return rows;
});

const panelStyle = ref<Record<string, string>>({});
const openUp = ref(false);
const EDGE = 8;

function placePanel() {
  const trigger = root.value?.getBoundingClientRect();
  if (!trigger || !panel.value) return;
  // Keep clear of the fixed controller hints bar (controller and TV mode). It can wrap
  // to two lines, so measure it instead of assuming one line.
  const hints = document.querySelector<HTMLElement>(".controller-hints")?.getBoundingClientRect();
  const bottomEdge = hints && hints.height > 0 ? Math.max(EDGE, window.innerHeight - hints.top + EDGE) : EDGE;
  const below = window.innerHeight - trigger.bottom - bottomEdge;
  const above = trigger.top - EDGE;
  const height = panel.value.scrollHeight;
  openUp.value = height > below && above > below;
  const room = Math.max(140, (openUp.value ? above : below) - 6);
  const rect = panel.value.getBoundingClientRect();
  let shift = 0;
  if (rect.right > window.innerWidth - EDGE) shift = window.innerWidth - EDGE - rect.right;
  if (rect.left + shift < EDGE) shift = EDGE - rect.left;
  panelStyle.value = {
    maxHeight: `min(38rem, ${toCssPx(room)}px)`,
    ...(shift ? { transform: `translateX(${toCssPx(shift)}px)` } : {}),
  };
}

function focusItem(index: number) {
  if (index >= 0) itemRefs[index]?.focus();
}

function openMenu() {
  if (open.value) return;
  open.value = true;
  document.addEventListener("pointerdown", onOutsidePointer, true);
  window.addEventListener("resize", onWindowResize);
  void nextTick(() => {
    placePanel();
    const preferred = keyboardRows.value[0]?.preferredIndex ?? 0;
    focusItem(preferred);
  });
}

function closeMenu(returnFocus = true) {
  if (!open.value) return;
  open.value = false;
  panelStyle.value = {};
  openUp.value = false;
  document.removeEventListener("pointerdown", onOutsidePointer, true);
  window.removeEventListener("resize", onWindowResize);
  if (returnFocus) void nextTick(() => toggleButton.value?.focus());
}

function toggleMenu() {
  if (open.value) closeMenu();
  else openMenu();
}

function onOutsidePointer(event: Event) {
  if (event.target instanceof Node && root.value?.contains(event.target)) return;
  closeMenu(false);
}

function onWindowResize() {
  closeMenu(false);
}

function onToggleKeydown(event: KeyboardEvent) {
  if (open.value || (event.key !== "ArrowDown" && event.key !== "ArrowUp")) return;
  event.preventDefault();
  event.stopPropagation();
  openMenu();
}

function onMenuKeydown(event: KeyboardEvent) {
  if (!open.value) return;
  const current = itemRefs.indexOf(document.activeElement as HTMLButtonElement);
  const action = viewMenuKeyAction(event.key, current, keyboardRows.value);
  if (!action) return;
  if (action.type === "close") {
    if (action.returnFocus) {
      event.preventDefault();
      event.stopPropagation();
    }
    closeMenu(action.returnFocus);
    return;
  }
  event.preventDefault();
  focusItem(action.index);
}

function chooseLayout(value: LayoutMode) {
  closeMenu();
  emit("select-layout", value);
}

function chooseCardSize(size: CardSize) {
  closeMenu();
  emit("select-card-size", size);
}

function chooseDir(dir: SortDir) {
  closeMenu();
  emit("select-dir", dir);
}

function chooseSort(field: SortField) {
  closeMenu();
  emit("select-sort", field);
}

onBeforeUnmount(() => {
  document.removeEventListener("pointerdown", onOutsidePointer, true);
  window.removeEventListener("resize", onWindowResize);
});

defineExpose({ focus: () => toggleButton.value?.focus(), close: closeMenu });
</script>

<template>
  <div ref="root" class="view-menu" :class="{ 'view-menu--open': open }" @keydown="onMenuKeydown">
    <button
      ref="toggleButton"
      type="button"
      class="view-menu-trigger"
      :aria-label="buttonLabel"
      :title="buttonTitle"
      aria-haspopup="menu"
      :aria-expanded="open"
      :aria-controls="open ? menuId : undefined"
      @click="toggleMenu"
      @keydown="onToggleKeydown"
    >
      <component :is="currentLayout.icon" class="ui-action-icon" aria-hidden="true" />
      <span class="library-toolbar-label">{{ t("library.view_menu.view") }}</span>
      <!-- The order words hide in a tight toolbar; the arrow then shows the order. -->
      <span class="library-view-sort">
        <span class="library-view-sort-text"
          >{{ sortFieldLabel }}<span class="library-view-sort-order">{{ sortOrderSuffix }}</span></span
        >
        <component
          :is="sortDir === 'asc' ? IconSortAscending : IconSortDescending"
          class="library-view-sort-dir"
          aria-hidden="true"
        />
      </span>
      <IconChevronDown class="view-menu-chevron" aria-hidden="true" />
    </button>

    <div
      v-if="open"
      :id="menuId"
      ref="panel"
      role="menu"
      :aria-label="t('library.view_menu.view_options')"
      class="view-menu-panel"
      :class="{ 'view-menu-panel--up': openUp }"
      :style="panelStyle"
    >
      <!-- Layout segmented control -->
      <div role="group" :aria-labelledby="`${menuId}-layout`" class="view-menu-section">
        <div :id="`${menuId}-layout`" role="presentation" class="view-menu-group-label">{{ t("library.view_menu.layout") }}</div>
        <div class="view-menu-segment view-menu-segment--layout">
          <button
            v-for="(option, index) in layoutOptions"
            :key="option.value"
            :ref="el => setItemRef(el, layoutOffset + index)"
            type="button"
            role="menuitemradio"
            :aria-checked="layoutMode === option.value"
            :data-controller-primary="layoutMode === option.value ? '' : undefined"
            class="view-menu-seg-btn view-menu-seg-btn--layout"
            :class="{ 'is-selected': layoutMode === option.value }"
            @click="chooseLayout(option.value)"
          >
            <component :is="option.icon" class="view-menu-seg-icon" aria-hidden="true" />
            <span class="view-menu-seg-label">{{ option.label }}</span>
          </button>
        </div>
      </div>

      <!-- Card size segmented control (hidden in List view) -->
      <div v-if="showCardSize" role="group" :aria-labelledby="`${menuId}-size`" class="view-menu-section">
        <div class="view-menu-group-head">
          <span :id="`${menuId}-size`" role="presentation" class="view-menu-group-label">{{ t("library.view_menu.card_size") }}</span>
          <span class="view-menu-group-value" aria-hidden="true">{{ currentCardSizeLabel }}</span>
        </div>
        <div class="view-menu-segment view-menu-segment--size">
          <button
            v-for="(step, index) in CARD_SIZE_STEPS"
            :key="step.size"
            :ref="el => setItemRef(el, cardSizeOffset + index)"
            type="button"
            role="menuitemradio"
            :aria-checked="cardSize === step.size"
            :aria-label="step.label"
            :title="step.label"
            class="view-menu-seg-btn view-menu-seg-btn--size"
            :class="{ 'is-selected': cardSize === step.size }"
            @click="chooseCardSize(step.size)"
          >
            {{ step.short }}
          </button>
        </div>
      </div>

      <!-- Sort by: direction switch + single-column field list with left checks -->
      <div role="group" :aria-labelledby="`${menuId}-sort`" class="view-menu-section">
        <div :id="`${menuId}-sort`" role="presentation" class="view-menu-group-label">{{ t("library.view_menu.sort") }}</div>
        <div class="view-menu-segment view-menu-segment--order">
          <button
            :ref="el => setItemRef(el, orderOffset)"
            type="button"
            role="menuitemradio"
            :aria-checked="sortDir === 'asc'"
            class="view-menu-seg-btn view-menu-seg-btn--order"
            :class="{ 'is-selected': sortDir === 'asc' }"
            @click="chooseDir('asc')"
          >
            <IconSortAscending class="view-menu-order-icon" aria-hidden="true" />
            <span class="truncate">{{ ascLabel }}</span>
          </button>
          <button
            :ref="el => setItemRef(el, orderOffset + 1)"
            type="button"
            role="menuitemradio"
            :aria-checked="sortDir === 'desc'"
            class="view-menu-seg-btn view-menu-seg-btn--order"
            :class="{ 'is-selected': sortDir === 'desc' }"
            @click="chooseDir('desc')"
          >
            <IconSortDescending class="view-menu-order-icon" aria-hidden="true" />
            <span class="truncate">{{ descLabel }}</span>
          </button>
        </div>
        <div class="view-menu-sort-list">
          <button
            v-for="(option, index) in sortOptions"
            :key="option.value"
            :ref="el => setItemRef(el, sortOffset + index)"
            type="button"
            role="menuitemradio"
            :aria-checked="sortBy === option.value"
            class="view-menu-sort-item"
            :class="{ 'is-selected': sortBy === option.value }"
            @click="chooseSort(option.value)"
          >
            <span class="view-menu-check-slot" aria-hidden="true">
              <IconCheck v-if="sortBy === option.value" class="view-menu-check-icon" stroke-width="2.5" />
            </span>
            <span class="truncate">{{ option.label }}</span>
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.view-menu {
  position: relative;
  display: inline-flex;
  align-items: stretch;
  min-width: 0;
}
.view-menu-trigger {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.4rem;
  min-width: 2.25rem;
  max-width: 100%;
  min-height: 2.375rem;
  padding: 0.375rem 0.75rem;
  white-space: nowrap;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 0.875rem;
  font-weight: 500;
  line-height: 1.25rem;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}
.view-menu-trigger:hover {
  background: var(--bg-raised);
  border-color: var(--border-hover);
}
.view-menu--open .view-menu-trigger {
  background: var(--bg-raised);
  border-color: var(--border-hover);
}
.view-menu-trigger:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.view-menu-chevron {
  width: 1rem;
  height: 1rem;
  flex-shrink: 0;
  transition: transform 0.15s ease;
}
.view-menu--open .view-menu-chevron {
  transform: rotate(180deg);
}
.library-view-sort {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  min-width: 0;
  max-width: 16rem;
  padding-left: 0.5rem;
  border-left: 1px solid var(--border);
  color: var(--text-secondary);
  font-weight: 400;
}
.library-view-sort-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}
.library-view-sort-dir {
  display: none;
  width: 1rem;
  height: 1rem;
  flex-shrink: 0;
}
/* A medium toolbar keeps room for the search field: field name plus arrow only. */
@container (max-width: 64rem) {
  .library-view-sort-order {
    display: none;
  }
  .library-view-sort-dir {
    display: inline-block;
  }
}
.view-menu-panel {
  position: absolute;
  z-index: 40;
  top: calc(100% + 0.3rem);
  right: 0;
  width: 19.5rem;
  max-width: calc(var(--app-vw) - 16px);
  max-height: 38rem;
  overflow-y: auto;
  padding: 0.5rem;
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border));
  border-radius: var(--radius-chip);
  background: var(--bg-surface);
  box-shadow: var(--shadow-modal);
}
.view-menu-panel--up {
  top: auto;
  bottom: calc(100% + 0.3rem);
}
.view-menu-section + .view-menu-section {
  margin-top: 0.5rem;
  padding-top: 0.5rem;
  border-top: 1px solid var(--border);
}
.view-menu-group-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 0.5rem;
}
.view-menu-group-label {
  padding: 0.125rem 0.25rem 0.375rem;
  color: var(--text-muted);
  font-size: 0.75rem;
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
}
.view-menu-group-value {
  padding: 0.125rem 0.25rem 0.375rem;
  color: var(--text-secondary);
  font-size: 0.75rem;
  font-weight: 500;
}
.view-menu-segment {
  display: grid;
  gap: 0.2rem;
  padding: 0.2rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--bg-inset);
}
.view-menu-segment--layout {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}
.view-menu-segment--size {
  grid-template-columns: repeat(5, minmax(0, 1fr));
}
.view-menu-segment--order {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  margin-bottom: 0.375rem;
}
.view-menu-seg-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 2.25rem;
  min-height: 2.25rem;
  border: 1px solid transparent;
  border-radius: var(--radius-md);
  background: transparent;
  color: var(--text-secondary);
  font-size: 0.75rem;
  font-weight: 500;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}
.view-menu-seg-btn:hover,
.view-menu-seg-btn:focus-visible {
  background: var(--bg-overlay);
  color: var(--text-primary);
}
.view-menu-seg-btn:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: -1px;
}
.view-menu-seg-btn.is-selected {
  border-color: var(--selected-border);
  background: var(--selected-bg);
  color: var(--selected-text);
  font-weight: 600;
}
.view-menu-seg-btn--layout {
  flex-direction: column;
  gap: 0.2rem;
  padding: 0.35rem 0.2rem;
}
.view-menu-seg-icon {
  width: 1.05rem;
  height: 1.05rem;
  flex-shrink: 0;
}
.view-menu-seg-btn--layout.is-selected .view-menu-seg-icon {
  color: var(--selected-mark);
}
.view-menu-seg-label {
  line-height: 1.1;
}
.view-menu-seg-btn--size {
  padding: 0.25rem 0.2rem;
  font-weight: 600;
}
.view-menu-seg-btn--order {
  gap: 0.3rem;
  padding: 0.25rem 0.45rem;
  min-width: 0;
}
.view-menu-order-icon {
  width: 0.95rem;
  height: 0.95rem;
  flex-shrink: 0;
}
.view-menu-seg-btn--order.is-selected .view-menu-order-icon {
  color: var(--selected-mark);
}
.view-menu-sort-list {
  display: flex;
  flex-direction: column;
  gap: 0.1rem;
}
.view-menu-sort-item {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  width: 100%;
  min-height: 2.25rem;
  padding: 0.375rem 0.5rem;
  border: 1px solid transparent;
  border-radius: var(--radius-md);
  background: transparent;
  color: var(--text-primary);
  font-size: 0.8125rem;
  font-weight: 400;
  text-align: left;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}
.view-menu-sort-item:hover,
.view-menu-sort-item:focus-visible {
  background: var(--bg-overlay);
}
.view-menu-sort-item:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: -1px;
}
.view-menu-sort-item.is-selected {
  background: var(--selected-bg);
  color: var(--selected-text);
  font-weight: 600;
}
.view-menu-check-slot {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 1rem;
  height: 1rem;
  flex-shrink: 0;
}
.view-menu-check-icon {
  width: 1rem;
  height: 1rem;
  color: var(--selected-mark);
}
@media (pointer: coarse) {
  .view-menu-trigger {
    min-width: 2.75rem;
    min-height: 2.75rem;
  }
  .view-menu-seg-btn,
  .view-menu-sort-item {
    min-height: 2.75rem;
  }
}
@container (max-width: 30rem) {
  .library-view-sort {
    display: none;
  }
}
@container (max-width: 34rem) {
  .view-menu-trigger {
    padding-inline: 0.375rem;
  }
}
@container (max-width: 26rem) {
  .library-toolbar-label {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    white-space: nowrap;
  }
}
@media (prefers-reduced-motion: reduce) {
  .view-menu-trigger,
  .view-menu-chevron,
  .view-menu-seg-btn,
  .view-menu-sort-item {
    transition: none;
  }
}
.motion-off .view-menu-trigger,
.motion-off .view-menu-chevron,
.motion-off .view-menu-seg-btn,
.motion-off .view-menu-sort-item {
  transition: none;
}
</style>

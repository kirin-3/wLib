<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// One filter pill. A click emits `activate`; the parent decides what it does
// (the Library and Discover toggle include).
// With `excludable`, a "−" button shows on hover and keyboard focus, and
// Alt+click or the minus key on the pill emit `exclude` too. Controller X
// presses that button (utils/filterPillController.ts reads the data-filter-*
// marks).
// `hidden` marks a tag of Discover's Hidden list: it cannot be included or
// excluded, and a click still emits `activate` (Discover opens the list).
// Other listeners and attributes, such as `data-tag` and the tag pill's
// contextmenu and Shift+F10 handlers, go to the main button, not the wrapper.
import { computed, nextTick, useAttrs, useTemplateRef } from "vue";
import { IconBan, IconCheck, IconEyeOff, IconLock, IconMinus } from "@tabler/icons-vue";
import { t } from "../i18n";
import type { FilterValueState } from "../utils/libraryGames";

defineOptions({ inheritAttrs: false });

const attrs = useAttrs();
const props = defineProps<{
  label: string;
  state: FilterValueState | "hidden";
  count?: number | undefined;
  color?: string | undefined;
  excludable?: boolean | undefined;
  locked?: boolean | undefined;
}>();

const emit = defineEmits<{ activate: []; exclude: [] }>();
const canExclude = computed(() => !!props.excludable && !props.locked && props.state !== "hidden");

const mainTitle = computed(() =>
  props.locked
    ? t("library.filter_pill.locked_by_this_smart_collection")
    : typeof attrs.title === "string"
      ? attrs.title
      : undefined,
);

const pill = useTemplateRef<HTMLElement>("pill");
// A chosen value can move its pill (chosen tags go first), and moving a
// focused element drops its focus. The pill then takes focus back, so
// keyboard and controller users stay where they were.
// Call it after the emit, so nextTick waits for the update the emit started.
function keepFocus(previous: Element | null): void {
  if (!(previous instanceof HTMLElement) || !pill.value?.contains(previous)) return;
  void nextTick(() => {
    const now = document.activeElement;
    if (previous.isConnected && (now === null || now === document.body)) previous.focus();
  });
}
function emitActivate(): void { const previous = document.activeElement; emit("activate"); keepFocus(previous); }
function emitExclude(): void { const previous = document.activeElement; emit("exclude"); keepFocus(previous); }

function onClick(event: MouseEvent): void {
  if (props.locked) return;
  if (canExclude.value && event.altKey) emitExclude();
  else emitActivate();
}

function onKeydown(event: KeyboardEvent): void {
  if (!canExclude.value || event.key !== "-" || event.ctrlKey || event.metaKey) return;
  event.preventDefault();
  emitExclude();
}
</script>

<template>
  <span
    ref="pill"
    class="filter-pill"
    :class="[
      `filter-pill--${props.state}`,
      {
        'filter-pill--excludable': canExclude,
        'filter-pill--locked': props.locked,
      },
    ]"
    :data-tag-color="props.color || undefined"
    :data-filter-state="props.state"
    :data-filter-locked="props.locked ? 'true' : undefined"
    :data-filter-excludable="canExclude ? 'true' : undefined"
  >
    <button
      type="button"
      v-bind="$attrs"
      class="filter-pill-main"
      :aria-pressed="props.state === 'hidden' ? undefined : props.state === 'include'"
      :aria-disabled="props.locked ? 'true' : undefined"
      :title="mainTitle"
      @click="onClick"
      @keydown="onKeydown"
    >
      <IconCheck v-if="props.state === 'include'" class="filter-pill-icon" aria-hidden="true" />
      <IconBan v-else-if="props.state === 'exclude'" class="filter-pill-icon" aria-hidden="true" />
      <IconEyeOff v-else-if="props.state === 'hidden'" class="filter-pill-icon" aria-hidden="true" />
      <span v-else-if="props.color" class="filter-pill-dot" aria-hidden="true"></span>
      <slot v-else name="icon" />
      <span class="filter-pill-label">{{ props.label }}</span>
      <span v-if="props.count !== undefined" class="filter-pill-count">{{ props.count }}</span>
      <IconLock v-if="props.locked" class="filter-pill-lock" aria-hidden="true" />
      <!-- The pill is relative so this absolute span stays inside the filter
           pane's scroll area; otherwise it can stretch <main> past the window. -->
      <span v-if="props.state === 'exclude'" class="sr-only">{{ t("library.filter_pill.excluded") }}</span>
      <span v-if="props.state === 'hidden'" class="sr-only">{{ t("library.filter_pill.hidden") }}</span>
      <span v-if="props.locked" class="sr-only">{{ t("library.filter_pill.locked_by_smart_collection") }}</span>
    </button>
    <button
      v-if="canExclude"
      type="button"
      class="filter-pill-exclude"
      data-filter-exclude
      :aria-label="t('library.filter_pill.exclude', { name: props.label })"
      :aria-pressed="props.state === 'exclude'"
      :title="props.state === 'exclude' ? t('library.filter_pill.stop_excluding', { name: props.label }) : t('library.filter_pill.exclude_alt_click_the_pill', { name: props.label })"
      @click="emitExclude"
    >
      <IconMinus class="w-3 h-3" aria-hidden="true" stroke-width="2.5" />
    </button>
  </span>
</template>

<style scoped>
.filter-pill {
  position: relative;
  display: inline-flex;
  max-width: 100%;
  border: 1px solid var(--border);
  border-radius: var(--radius-full);
  background: var(--bg-raised);
  color: var(--text-secondary);
  font-size: 0.75rem;
  font-weight: 500;
  line-height: 1.25;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}
.filter-pill:hover {
  border-color: var(--border-hover);
  color: var(--text-primary);
}
.filter-pill--include {
  border-color: var(--selected-border);
  background: var(--selected-bg);
  color: var(--selected-text);
}
.filter-pill--include:hover {
  border-color: var(--selected-border);
  color: var(--selected-text);
}
.filter-pill--include .filter-pill-icon {
  color: var(--selected-mark);
}
/* A tag color fills the pill only once the tag is included. */
.filter-pill--include[data-tag-color] {
  border-color: var(--tag-border);
  background: var(--tag-bg);
  color: var(--tag-text);
  box-shadow: inset 0 0 0 1px var(--tag-border);
}
.filter-pill--include[data-tag-color] .filter-pill-icon {
  color: var(--tag-text);
}
.filter-pill--exclude,
.filter-pill--exclude:hover {
  border-color: var(--danger-text);
  background: var(--danger-bg);
  color: var(--danger-text);
}
.filter-pill--exclude .filter-pill-label {
  text-decoration: line-through;
  text-decoration-thickness: 1.5px;
}
/* A tag on the Hidden list: a dashed edge and a plain fill, no strike-through,
   so it does not read as an excluded filter. */
.filter-pill--hidden {
  border-style: dashed;
  border-color: var(--border-control);
  background: transparent;
}
.filter-pill-main {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.3rem;
  min-width: 2.25rem;
  min-height: 2.25rem;
  max-width: 100%;
  padding: 0.375rem 0.6875rem;
  border-radius: inherit;
  color: inherit;
  text-align: left;
}
.filter-pill-main:focus-visible {
  outline: 2px solid var(--text-primary);
  outline-offset: 2px;
}
.filter-pill-label {
  min-width: 0;
  overflow-wrap: anywhere;
}
.filter-pill-icon,
.filter-pill-main :slotted(svg) {
  width: 0.8125rem;
  height: 0.8125rem;
  flex-shrink: 0;
}
.filter-pill-lock {
  width: 0.75rem;
  height: 0.75rem;
  flex-shrink: 0;
  color: var(--text-secondary);
}
.filter-pill--include[data-tag-color] .filter-pill-lock,
.filter-pill--exclude .filter-pill-lock {
  color: inherit;
}
.filter-pill--locked {
  border-style: dashed;
}
.filter-pill--locked .filter-pill-main {
  cursor: default;
}
.filter-pill-dot {
  width: 0.5rem;
  height: 0.5rem;
  flex-shrink: 0;
  border-radius: var(--radius-full);
  background: var(--tag-border);
}
/* The count is quieter than the label through a color token, not opacity,
   so it keeps 4.5:1 on the pill in both themes. A colored pill (included
   tag, excluded value) keeps its own text color. */
.filter-pill-count {
  color: var(--text-muted);
  font-weight: 400;
  font-variant-numeric: tabular-nums;
}
.filter-pill--include .filter-pill-count {
  color: var(--text-secondary);
}
.filter-pill--include[data-tag-color] .filter-pill-count,
.filter-pill--exclude .filter-pill-count {
  color: inherit;
}
/* The exclude button sits on the pill's corner so showing it never moves the
   pills around it. Hidden (not only transparent) keeps it out of Tab and
   controller focus until the pill is hovered or focused. */
.filter-pill-exclude {
  position: absolute;
  top: -0.5rem;
  right: -0.5rem;
  z-index: 1;
  display: grid;
  place-items: center;
  width: 1.25rem;
  height: 1.25rem;
  border: 1px solid var(--border-hover);
  border-radius: var(--radius-full);
  background: var(--bg-surface);
  color: var(--text-secondary);
  box-shadow: 0 1px 3px rgb(0 0 0 / 0.25);
  visibility: hidden;
  opacity: 0;
  /* Hiding waits for the fade; showing is instant, so Tab from the pill
     reaches the button at once. */
  transition: opacity 0.12s ease-out, visibility 0s linear 0.12s, background-color 0.15s ease, color 0.15s ease;
}
.filter-pill--excludable:hover .filter-pill-exclude,
.filter-pill--excludable:focus-within .filter-pill-exclude {
  visibility: visible;
  opacity: 1;
  transition: opacity 0.12s ease-out, visibility 0s, background-color 0.15s ease, color 0.15s ease;
}
/* The danger tint is see-through; the surface under it keeps the button
   opaque over the pill edge. */
.filter-pill-exclude:hover,
.filter-pill-exclude[aria-pressed="true"] {
  border-color: var(--danger-text);
  background: linear-gradient(var(--danger-bg), var(--danger-bg)), var(--bg-surface);
  color: var(--danger-text);
}
.filter-pill-exclude:focus-visible {
  outline: 2px solid var(--text-primary);
  outline-offset: 1px;
}
@media (pointer: coarse) {
  .filter-pill-main { min-width: 2.75rem; min-height: 2.75rem; }
  .filter-pill-exclude { width: 1.75rem; height: 1.75rem; top: -0.75rem; right: -0.75rem; }
}
@media (prefers-reduced-motion: reduce) {
  .filter-pill,
  .filter-pill-exclude { transition: none; }
}
</style>

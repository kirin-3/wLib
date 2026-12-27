<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- A titled group of rows inside a Settings section. The id is a stable deep
     link (/settings#<id>). Settings search reads each direct child after the
     heading block as one row, adds the group title to its keywords, and hides
     the group when none of its rows match. -->
<script setup lang="ts">
import { IconAlertTriangle, IconChevronRight } from "@tabler/icons-vue";
import { computed, inject, provide, toRef } from "vue";
import { groupScopeMark } from "../../utils/settingsScope";
import { settingsDisclosures, settingsGroupTitle } from "../../utils/settingsVisibility";
import SettingsScopeMark from "./SettingsScopeMark.vue";

const props = defineProps<{
  id: string;
  title: string;
  description?: string;
  /** A summary makes the group collapsible. Keep rows mounted for search and autosave. */
  summary?: string;
  /** The summary reports something that the user must do or fix: it gets a warning icon and colour. */
  attention?: boolean;
}>();
const disclosures = inject(settingsDisclosures, null);
const collapsible = computed(() => props.summary !== undefined && !!disclosures);
const expanded = computed(() => !collapsible.value || disclosures?.expanded(props.id));
const scope = computed(() => groupScopeMark(props.id));
const describedBy = computed(() =>
  [scope.value && `${props.id}-scope`, !expanded.value && `${props.id}-summary`].filter(Boolean).join(" ") || undefined);
provide(settingsGroupTitle, toRef(props, "title"));
</script>

<template>
  <div :id="id" class="settings-group space-y-5" :class="{ 'settings-group-collapsed': !expanded }" role="group" :aria-labelledby="`${id}-heading`" data-settings-group>
    <div data-settings-subheading class="settings-group-head">
      <div class="min-w-0 flex-1">
        <h4 class="settings-group-title">
          <button v-if="collapsible" type="button" class="settings-group-toggle" :aria-expanded="expanded"
            :aria-disabled="disclosures?.locked(id) || undefined" :aria-labelledby="`${id}-heading`"
            :aria-describedby="describedBy" @click="disclosures?.toggle(id)">
            <IconChevronRight class="settings-group-chevron size-4 shrink-0" aria-hidden="true" />
            <span class="settings-group-name">
              <span data-group-title :id="`${id}-heading`">{{ title }}</span>
              <SettingsScopeMark v-if="scope" :id="`${id}-scope`" :scope="scope" />
            </span>
            <span v-if="!expanded" :id="`${id}-summary`" class="settings-group-summary" :class="{ 'settings-group-summary--attention': attention }">
              <IconAlertTriangle v-if="attention" class="size-4 shrink-0" aria-hidden="true" />{{ summary }}</span>
          </button>
          <span v-else class="settings-group-name">
            <span data-group-title :id="`${id}-heading`">{{ title }}</span>
            <SettingsScopeMark v-if="scope" :scope="scope" />
          </span>
        </h4>
        <p v-if="expanded && (description || $slots.description)" class="settings-group-description"><slot name="description">{{ description }}</slot></p>
      </div>
      <slot v-if="expanded" name="actions" />
    </div>
    <slot />
  </div>
</template>

<style>
/* Not scoped: the rows come from the slot and from child components. */
.settings-group-collapsed > :not([data-settings-subheading]) { display: none !important; }
.settings-group-collapsed > .settings-group-head { margin-block-end: 0; }
.settings-group-toggle {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 0.125rem 0.5rem;
  width: 100%;
  text-align: left;
  border-radius: var(--radius-sm);
}
.settings-group-toggle[aria-expanded="true"] { flex-wrap: nowrap; }
.settings-group-toggle[aria-expanded="true"] > .settings-group-name { min-width: 0; }
.settings-group-toggle[aria-expanded="true"] > .settings-group-chevron { transform: rotate(90deg); }
/* A title without a toggle is as high as one with it, so Help stands on its line. */
.settings-group-title > .settings-group-name { min-height: var(--settings-target, 0); }
.settings-group-toggle:not([aria-disabled]):hover { color: var(--brand-text); }
/* The summary sits at the right end of the row. When the list is narrower than 28rem, the title takes the whole
   first line, so every summary goes under its title together. Plain flex wrapping, no container query: Qt WebEngine
   (Chromium 140) gives a query container that is inserted late a height of 0, which hid whole groups. */
.settings-group-collapsed .settings-group-toggle > .settings-group-name {
  flex: 1 1 max(16rem, (28rem - 100%) * 999);
  min-width: 0;
  max-width: calc(100% - 1.5rem);
}
.settings-group-name {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.125rem 0.5rem;
}
.settings-group-summary {
  /* Lines up with the title (icon and gap) when it wraps. */
  margin-inline-start: 1.5rem;
  font-size: 0.8125rem;
  font-weight: 400;
  line-height: 1.25rem;
  color: var(--text-secondary);
  overflow-wrap: anywhere;
}
.settings-group-summary--attention {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  color: var(--warning-text);
}
.settings-group-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.75rem;
  /* Less space under the heading than above it (the gap and the top padding around the group's line).
     Unlayered, so it replaces the space-y-5 gap of the group. */
  margin-block-end: 0.75rem;
}
.settings-group-title {
  font-size: 1rem;
  line-height: 1.5rem;
  font-weight: var(--section-heading-weight);
  color: var(--text-primary);
}
.settings-group-description {
  margin-top: 0.125rem;
  font-size: 0.75rem;
  line-height: 1rem;
  color: var(--text-muted);
}
/* Each row in a group draws its own top line, like the rows of a section. A callout has its own border and a
   note continues the row above it, so neither draws one. */
.settings-group > :not([data-settings-subheading]):not(table):not(:empty):not(.ui-callout):not(.settings-row-attached) {
  border-top: 1px solid var(--border);
  padding-top: var(--row-gap, 1.25rem);
}
/* A note sits closer to the row it explains (0.75rem instead of the 1.25rem row gap; margins collapse). */
.settings-group > .settings-row-attached { margin-top: -0.5rem; }
/* The first visible row after the heading draws no line: the line above the group already separates it.
   Settings search and v-show hide rows with an inline display: none, so a hidden first row does not count.
   A callout is a box: it keeps its own border and padding also as the first row. */
.settings-group.settings-group > :nth-child(1 of :not([data-settings-subheading]):not(:empty):not([style*="display: none"])) {
  margin-top: 0;
}
.settings-group.settings-group > :nth-child(1 of :not([data-settings-subheading]):not(:empty):not([style*="display: none"])):not(.ui-callout) {
  border-top: 0;
  padding-top: 0;
}
</style>

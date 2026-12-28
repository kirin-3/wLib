<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- The ordered list of sites with "To top", Up and Down buttons, shared by
     Field sources, Download sources and Game details. The parent saves: this
     list only edits the draft. Focus stays on the moved site's button, so
     keyboard and controller users can move a site several steps in a row, and
     a screen reader hears the new rank. -->
<script setup lang="ts" generic="Site extends string">
import { nextTick, ref, useTemplateRef } from "vue";
import { formatFixed, t } from "../i18n";
import { moveTo } from "../utils/moveTo";

const props = defineProps<{
  order: Site[];
  names: Readonly<Record<string, string>>;
  /** Sites turned off on this device: kept in the order, skipped here. */
  off?: readonly string[] | undefined;
  disabled?: boolean | undefined;
  labelledby: string;
  testid?: string | undefined;
}>();
const emit = defineEmits<{ "update:order": [order: Site[]] }>();
const list = useTemplateRef<HTMLOListElement>("list");
const announcement = ref("");
const nameOf = (site: string) => props.names[site] ?? site;

const move = async (site: Site, index: number, button: "top" | "up" | "down") => {
  emit("update:order", moveTo(props.order, site, index));
  await nextTick();
  announcement.value = t("settings.source_order.is_now", { name_of: nameOf(site), value: props.order.indexOf(site) + 1, number: formatFixed(props.order.length) });
  // At an end the pressed button turns off: keep focus on another button of the same site.
  const again = list.value?.querySelector<HTMLButtonElement>(`[data-move="${site}-${button}"]:not(:disabled)`)
    ?? list.value?.querySelector<HTMLButtonElement>(`[data-move^="${site}-"]:not(:disabled)`);
  again?.focus();
};
</script>

<template>
  <div>
    <ol ref="list" class="source-order-list" :aria-labelledby="labelledby" :data-testid="testid">
      <li v-for="(site, index) in order" :key="site" class="source-order-item" :data-site="site">
        <span class="source-order-rank" aria-hidden="true">{{ index + 1 }}</span>
        <span class="source-order-name">
          {{ nameOf(site) }}
          <span v-if="off?.includes(site)" class="source-order-off">{{ t("settings.source_order.off_on_this_device_skipped") }}</span>
        </span>
        <span class="source-order-moves">
          <button type="button" class="ui-card-btn source-order-move" :data-move="`${site}-top`"
            :aria-label="t('settings.source_order.to_top', { name_of: nameOf(site) })" :disabled="index === 0 || disabled"
            @click="void move(site, 0, 'top')">{{ t("settings.source_order.to_top_button") }}</button>
          <button type="button" class="ui-card-btn source-order-move" :data-move="`${site}-up`"
            :aria-label="t('settings.source_order.up', { name_of: nameOf(site) })" :disabled="index === 0 || disabled"
            @click="void move(site, index - 1, 'up')">{{ t("settings.source_order.up_button") }}</button>
          <button type="button" class="ui-card-btn source-order-move" :data-move="`${site}-down`"
            :aria-label="t('settings.source_order.down', { name_of: nameOf(site) })" :disabled="index === order.length - 1 || disabled"
            @click="void move(site, index + 1, 'down')">{{ t("settings.source_order.down_button") }}</button>
        </span>
      </li>
    </ol>
    <p class="sr-only" role="status" data-order-announcement>{{ announcement }}</p>
  </div>
</template>

<style scoped>
.source-order-list {
  display: grid;
  gap: 0.375rem;
  list-style: none;
  margin: 0;
  padding: 0;
}
.source-order-item {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.375rem 0.75rem;
  padding: 0.375rem 0.5rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--bg-inset);
}
.source-order-rank {
  min-width: 1.5rem;
  color: var(--text-muted);
  font-variant-numeric: tabular-nums;
  font-size: 0.75rem;
}
/* The buttons go under the name when the name has less than 8rem. */
.source-order-name {
  flex: 1 1 8rem;
  min-width: 0;
  color: var(--text-primary);
  font-size: 0.875rem;
}
.source-order-off {
  display: block;
  color: var(--text-muted);
  font-size: 0.75rem;
}
.source-order-moves {
  display: inline-flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 0.375rem;
  margin-inline-start: auto;
}
.source-order-move {
  min-height: 2.25rem;
}
</style>

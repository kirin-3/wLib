<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- The ordered list of download sites with Up / Down buttons, shared by
     Settings → Downloads and Game details. The parent saves: this list only
     edits the draft. Focus stays on the moved site's button, so keyboard and
     controller users can move a site several steps in a row. -->
<script setup lang="ts">
import { nextTick, useTemplateRef } from "vue";
import type { DownloadSite } from "../services/api";
import { DOWNLOAD_POLICY_SITE_NAMES, moveSite } from "../utils/downloadPolicy";

const props = defineProps<{
  order: DownloadSite[];
  /** Sites turned off on this device: kept in the order, skipped here. */
  off?: readonly string[] | undefined;
  disabled?: boolean | undefined;
  labelledby: string;
  testid: string;
}>();
const emit = defineEmits<{ "update:order": [order: DownloadSite[]] }>();
const list = useTemplateRef<HTMLOListElement>("list");

const move = async (site: DownloadSite, delta: -1 | 1, direction: "up" | "down") => {
  emit("update:order", moveSite(props.order, site, delta));
  await nextTick();
  // At an end the pressed button turns off: keep focus on the other one.
  const again = list.value?.querySelector<HTMLButtonElement>(`[data-move="${site}-${direction}"]:not(:disabled)`)
    ?? list.value?.querySelector<HTMLButtonElement>(`[data-move^="${site}-"]:not(:disabled)`);
  again?.focus();
};
</script>

<template>
  <ol ref="list" class="download-order-list" :aria-labelledby="labelledby" :data-testid="testid">
    <li v-for="(site, index) in order" :key="site" class="download-order-item" :data-site="site">
      <span class="download-order-rank" aria-hidden="true">{{ index + 1 }}</span>
      <span class="download-order-name">
        {{ DOWNLOAD_POLICY_SITE_NAMES[site] }}
        <span v-if="off?.includes(site)" class="download-order-off">Off on this device: skipped</span>
      </span>
      <span class="download-order-moves">
        <button type="button" class="ui-card-btn download-order-move" :data-move="`${site}-up`"
          :aria-label="`Move ${DOWNLOAD_POLICY_SITE_NAMES[site]} up`" :disabled="index === 0 || disabled"
          @click="void move(site, -1, 'up')">Up</button>
        <button type="button" class="ui-card-btn download-order-move" :data-move="`${site}-down`"
          :aria-label="`Move ${DOWNLOAD_POLICY_SITE_NAMES[site]} down`" :disabled="index === order.length - 1 || disabled"
          @click="void move(site, 1, 'down')">Down</button>
      </span>
    </li>
  </ol>
</template>

<style scoped>
.download-order-list {
  display: grid;
  gap: 0.375rem;
  list-style: none;
  margin: 0;
  padding: 0;
}
.download-order-item {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  padding: 0.375rem 0.5rem;
  border: 1px solid var(--border);
  border-radius: 0.5rem;
  background: var(--bg-inset);
}
.download-order-rank {
  min-width: 1.5rem;
  color: var(--text-muted);
  font-variant-numeric: tabular-nums;
  font-size: 0.75rem;
}
.download-order-name {
  flex: 1;
  min-width: 0;
  color: var(--text-primary);
  font-size: 0.875rem;
}
.download-order-off {
  display: block;
  color: var(--text-muted);
  font-size: 0.75rem;
}
.download-order-moves {
  display: inline-flex;
  gap: 0.375rem;
}
.download-order-move {
  min-height: 2.25rem;
}
</style>

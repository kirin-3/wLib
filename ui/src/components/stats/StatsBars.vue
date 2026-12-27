<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Ranked bars: a name, its value as text and a bar. With `mark`, a line on the
     bar shows a second share to compare with. The bars are decoration for a
     screen reader: every value is in the text. -->
<script setup lang="ts">
export interface StatsBar {
  key: string;
  label: string;
  value: string;
  /** Length of the bar, 0 to 1. */
  share: number;
  mark?: number;
  /** A short word after the name, such as "Removed". */
  tag?: string;
  /** What choosing the name does; without it the name is plain text. */
  hint?: string;
}
defineProps<{ bars: StatsBar[]; label: string }>();
const emit = defineEmits<{ choose: [key: string] }>();
const percent = (share: number): string => `${(Math.min(1, Math.max(0, share)) * 100).toFixed(2)}%`;
</script>

<template>
  <ol class="stats-bars" :aria-label="label">
    <li v-for="bar in bars" :key="bar.key" class="stats-bar-row" :data-stats-bar="bar.key">
      <span class="stats-bar-text">
        <span class="stats-bar-name">
          <button v-if="bar.hint" type="button" class="stats-bar-link" :title="bar.hint" @click="emit('choose', bar.key)">{{ bar.label }}</button>
          <span v-else>{{ bar.label }}</span>
          <span v-if="bar.tag" class="stats-bar-tag">{{ bar.tag }}</span>
        </span>
        <span class="stats-bar-value">{{ bar.value }}</span>
      </span>
      <span class="stats-bar-track" aria-hidden="true">
        <span class="stats-bar-fill" :style="{ width: percent(bar.share) }"></span>
        <span v-if="bar.mark !== undefined" class="stats-bar-mark" :style="{ left: percent(bar.mark) }"></span>
      </span>
    </li>
  </ol>
</template>

<style scoped>
.stats-bars { display: grid; gap: 0.75rem; }
.stats-bar-row { min-width: 0; }
.stats-bar-text { display: flex; align-items: baseline; justify-content: space-between; gap: 0.75rem; font-size: 0.875rem; line-height: 1.25rem; }
.stats-bar-name { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0.125rem 0.5rem; min-width: 0; color: var(--text-primary); overflow-wrap: anywhere; }
.stats-bar-link { border-radius: var(--radius-sm); font-weight: 500; text-align: left; overflow-wrap: anywhere; }
.stats-bar-link:hover { text-decoration: underline; text-underline-offset: 0.1875rem; }
.stats-bar-tag { flex-shrink: 0; padding: 0 0.375rem; border: 1px solid var(--border-hover); border-radius: var(--radius-sm); color: var(--text-secondary); font-size: 0.75rem; line-height: 1.125rem; }
.stats-bar-value { flex-shrink: 0; max-width: 60%; color: var(--text-secondary); font-variant-numeric: tabular-nums; text-align: right; }
.stats-bar-track { position: relative; display: block; height: 0.375rem; margin-top: 0.3125rem; border-radius: var(--radius-sm); background: var(--stats-0); }
.stats-bar-fill { display: block; min-width: 2px; height: 100%; border-radius: 0 var(--radius-sm) var(--radius-sm) 0; background: var(--stats-bar); }
/* The line has a rim in the card color, so it shows on the bar and beside it. */
.stats-bar-mark { position: absolute; top: -0.1875rem; bottom: -0.1875rem; width: 2px; margin-left: -1px; background: var(--text-primary); box-shadow: 0 0 0 2px var(--bg-surface); }
@media (pointer: coarse) { .stats-bar-link { min-height: 2.75rem; } }
@media (forced-colors: active) {
  .stats-bar-fill { background: Highlight; forced-color-adjust: none; }
  .stats-bar-mark { background: CanvasText; forced-color-adjust: none; }
}
</style>

<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- A row of numbers, each with its name. -->
<script setup lang="ts">
export interface StatsTile { id: string; label: string; value: string; note?: string }
defineProps<{ tiles: StatsTile[] }>();
</script>

<template>
  <dl class="stats-tiles">
    <div v-for="tile in tiles" :key="tile.id" class="stats-tile" :data-stats-tile="tile.id">
      <dt>{{ tile.label }}</dt>
      <dd>{{ tile.value }}<span v-if="tile.note" class="stats-tile-note">{{ tile.note }}</span></dd>
    </div>
  </dl>
</template>

<style scoped>
.stats-tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 9.5rem), 1fr)); gap: 0.75rem; }
.stats-tile { display: flex; flex-direction: column; min-width: 0; padding: 0.875rem 1rem; border: 1px solid var(--border); border-radius: var(--radius-xl); background: var(--bg-surface); }
.stats-tile dt { color: var(--text-secondary); font-size: 0.8125rem; line-height: 1.25rem; }
.stats-tile dd { margin-top: 0.125rem; color: var(--text-primary); font-size: 1.5rem; font-weight: 650; line-height: 2rem; overflow-wrap: anywhere; word-break: keep-all; }
.stats-tile-note { display: block; color: var(--text-muted); font-size: 0.75rem; font-weight: 400; line-height: 1rem; }
</style>

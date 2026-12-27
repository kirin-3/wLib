<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- One part of the Stats page: a heading, a short note and the content. -->
<script setup lang="ts">
import { useId, type Component } from "vue";

defineProps<{ title: string; icon: Component; note?: string | undefined }>();
const id = useId();
</script>

<template>
  <section class="stats-card" :aria-labelledby="id">
    <header class="stats-card-head">
      <h3 :id="id" class="ui-section-heading text-base font-semibold" style="color: var(--text-primary)">
        <component :is="icon" class="ui-section-icon" aria-hidden="true" />
        <span>{{ title }}</span>
      </h3>
      <slot name="actions" />
    </header>
    <p v-if="note" class="stats-note">{{ note }}</p>
    <slot />
  </section>
</template>

<style scoped>
.stats-card {
  min-width: 0;
  padding: 1.5rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-xl);
  background: var(--bg-surface);
}
.stats-card-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 0.5rem 1rem; margin-bottom: 1rem; }
.stats-note { max-width: 40rem; margin: -0.5rem 0 1rem; color: var(--text-secondary); font-size: 0.8125rem; line-height: 1.25rem; text-wrap: pretty; }
@container stats-page (max-width: 34rem) { .stats-card { padding: 1rem; } }
</style>

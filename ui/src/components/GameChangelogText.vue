<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { IconChevronRight, IconInfoCircle } from "@tabler/icons-vue";
import type { GameChangelogView } from "../services/api";
import {
  CHANGELOG_NOTHING_NEWER,
  CHANGELOG_TRUNCATED_NOTE,
  changelogNoteSentences,
  olderEntriesLabel,
} from "../utils/gameChangelog";

const props = defineProps<{
  changelog: GameChangelogView;
  installed: string;
  latest: string;
  compact?: boolean | undefined;
}>();

const olderOpen = ref(false);
watch(() => props.changelog, () => {
  olderOpen.value = false;
});

const noteSentences = computed(() =>
  changelogNoteSentences(props.changelog.notes, props.installed, props.latest),
);

function onOlderToggle(event: Event) {
  const details = event.target;
  if (details instanceof HTMLDetailsElement) {
    olderOpen.value = details.open;
  }
}
</script>

<template>
  <div class="game-changelog-text" :class="{ 'game-changelog-text--compact': compact }">
    <div
      v-if="noteSentences.length"
      class="changelog-note"
      role="note"
      data-testid="changelog-notes"
    >
      <IconInfoCircle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
      <div class="space-y-1 min-w-0">
        <p v-for="sentence in noteSentences" :key="sentence">{{ sentence }}</p>
      </div>
    </div>

    <div v-if="changelog.shown.length" class="changelog-entries" data-testid="changelog-shown">
      <article
        v-for="(entry, index) in changelog.shown"
        :key="`shown-${index}-${entry.version}`"
        class="changelog-entry"
      >
        <h4 v-if="entry.version" class="changelog-entry-version">{{ entry.version }}</h4>
        <p v-if="entry.text" class="changelog-entry-body">{{ entry.text }}</p>
      </article>
    </div>

    <p
      v-else-if="!noteSentences.length"
      class="changelog-entry-body"
      data-testid="changelog-nothing-newer"
    >{{ CHANGELOG_NOTHING_NEWER }}</p>

    <details
      v-if="changelog.older.length"
      class="changelog-older"
      :open="olderOpen"
      data-testid="changelog-older"
      @toggle="onOlderToggle"
    >
      <summary class="changelog-older-summary">
        <IconChevronRight class="changelog-chevron w-4 h-4 shrink-0" aria-hidden="true" />
        <span>{{ olderEntriesLabel(changelog.older.length) }}</span>
      </summary>
      <div v-if="olderOpen" class="changelog-entries changelog-entries--older">
        <article
          v-for="(entry, index) in changelog.older"
          :key="`older-${index}-${entry.version}`"
          class="changelog-entry"
        >
          <h4 v-if="entry.version" class="changelog-entry-version">{{ entry.version }}</h4>
          <p v-if="entry.text" class="changelog-entry-body">{{ entry.text }}</p>
        </article>
      </div>
    </details>

    <p
      v-if="changelog.truncated"
      class="changelog-truncated"
      role="note"
      data-testid="changelog-truncated"
    >
      {{ CHANGELOG_TRUNCATED_NOTE }}
    </p>
  </div>
</template>

<style scoped>
.game-changelog-text {
  display: flex;
  flex-direction: column;
  gap: 0.875rem;
}
.game-changelog-text--compact {
  gap: 0.625rem;
}
.changelog-note {
  display: flex;
  align-items: flex-start;
  gap: 0.5rem;
  padding: 0.625rem 0.75rem;
  border-radius: var(--radius-chip);
  font-size: 0.8125rem;
  line-height: 1.45;
  background: var(--warning-bg);
  border: 1px solid var(--warning-border);
  color: var(--warning-text);
}
.changelog-entries {
  display: flex;
  flex-direction: column;
  gap: 0.875rem;
}
.changelog-entries--older {
  margin-top: 0.625rem;
  padding-top: 0.625rem;
  border-top: 1px solid var(--border);
}
.changelog-entry {
  display: flex;
  flex-direction: column;
  gap: 0.25rem;
}
.changelog-entry-version {
  font-size: 0.875rem;
  font-weight: 600;
  color: var(--text-primary);
}
.changelog-entry-body {
  font-size: 0.8125rem;
  line-height: 1.55;
  color: var(--text-secondary);
  white-space: pre-line;
  word-break: break-word;
}
.changelog-older {
  border-top: 1px solid var(--border);
  padding-top: 0.625rem;
}
.changelog-older-summary {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  font-size: 0.8125rem;
  font-weight: 500;
  color: var(--text-secondary);
  cursor: pointer;
  user-select: none;
  list-style: none;
  border-radius: var(--radius-md);
  padding: 0.125rem 0.25rem;
}
.changelog-older-summary::-webkit-details-marker {
  display: none;
}
.changelog-older-summary:hover {
  color: var(--text-primary);
}
.changelog-older-summary:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.changelog-chevron {
  transition: transform 0.15s ease;
}
.changelog-older[open] > .changelog-older-summary .changelog-chevron {
  transform: rotate(90deg);
}
.changelog-truncated {
  font-size: 0.75rem;
  line-height: 1.45;
  color: var(--text-muted);
  border-top: 1px solid var(--border);
  padding-top: 0.5rem;
}
</style>

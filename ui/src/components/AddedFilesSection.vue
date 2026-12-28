<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- The update window's part about files the user added to the game by hand:
     what was found, and the box that keeps them as a mod. -->
<script setup lang="ts">
import { computed } from "vue";
import { IconChevronDown, IconInfoCircle, IconLoader2 } from "@tabler/icons-vue";
import { t } from "../i18n";
import type { AddedGameFilesResponse, OldVersionChoice } from "../services/api";
import { addedFilesLists, addedFilesOutcome, hasAddedFilesInfo, undetectedText } from "../utils/addedFiles";

const props = defineProps<{
  /** The answer for the folder that the update replaces; null while wLib looks. */
  check: AddedGameFilesResponse | null;
  oldVersion: OldVersionChoice;
  canKeepOldVersion: boolean;
  disabled: boolean;
}>();
const keep = defineModel<boolean>("keep", { required: true });

const lists = computed(() => (props.check ? addedFilesLists(props.check, props.oldVersion) : []));
const undetected = computed(() => (props.check ? undetectedText(props.check, props.oldVersion, props.canKeepOldVersion) : ""));
const outcome = computed(() => addedFilesOutcome(keep.value, props.check?.count ?? 0, props.oldVersion));
</script>

<template>
  <p v-if="!check" class="flex items-center gap-2 text-sm" style="color: var(--text-secondary)" role="status" data-testid="added-files-checking">
    <IconLoader2 class="w-4 h-4 shrink-0 animate-spin" aria-hidden="true" />
    {{ t("game.added_files.looking_for_files_you_added") }}
  </p>
  <div v-else-if="hasAddedFilesInfo(check)" class="added-files" data-testid="added-files">
    <p v-if="undetected" class="flex gap-2.5 text-sm" style="color: var(--text-secondary)" data-testid="added-files-undetected">
      <IconInfoCircle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
      <span class="min-w-0">{{ undetected }}</span>
    </p>
    <div v-for="list in lists" :key="list.kind" :data-testid="`added-files-${list.kind}`">
      <details>
        <summary tabindex="0" class="added-summary text-sm" :class="{ 'added-summary--warning': list.kind !== 'added' }">
          <IconChevronDown class="added-chevron" aria-hidden="true" />
          <span class="min-w-0">{{ list.text }}</span>
        </summary>
        <ul class="added-paths font-mono text-xs break-all" tabindex="0" :aria-label="list.text">
          <li v-for="path in list.paths" :key="path">{{ path }}</li>
          <li v-if="list.more" class="font-sans">{{ t("game.added_files.and_more", { more: list.more }) }}</li>
        </ul>
      </details>
      <label v-if="list.kind === 'added'" class="flex items-start gap-2 text-sm cursor-pointer" style="color: var(--text-primary)">
        <input v-model="keep" type="checkbox" class="mt-1" :disabled="disabled" aria-describedby="added-files-outcome" data-testid="keep-added-files" />
        <span>
          {{ t("game.added_files.keep") }}
          <span
            id="added-files-outcome"
            class="block text-xs"
            :style="{ color: outcome.warning ? 'var(--warning-text)' : 'var(--text-muted)' }"
            aria-live="polite"
          >{{ outcome.text }}</span>
        </span>
      </label>
    </div>
  </div>
</template>

<style scoped>
.added-files {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
  border-radius: var(--radius-lg);
  padding: 0.75rem 1rem;
  background: var(--bg-inset);
  border: 1px solid var(--border);
}
.added-summary {
  display: flex;
  align-items: center;
  gap: 0.375rem;
  min-height: 2.25rem;
  cursor: pointer;
  list-style: none;
  border-radius: var(--radius-md);
  color: var(--text-primary);
}
.added-summary--warning { color: var(--warning-text); }
.added-summary::-webkit-details-marker { display: none; }
.added-summary:focus-visible,
.added-paths:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.added-chevron {
  width: 0.875rem;
  height: 0.875rem;
  flex-shrink: 0;
  transform: rotate(-90deg);
  transition: transform 0.15s ease;
}
details[open] > .added-summary .added-chevron { transform: none; }
@media (prefers-reduced-motion: reduce) { .added-chevron { transition: none; } }
.added-paths {
  max-height: 12rem;
  overflow-y: auto;
  margin: 0 0 0.5rem 1.25rem;
  border-radius: var(--radius-md);
  color: var(--text-secondary);
}
</style>

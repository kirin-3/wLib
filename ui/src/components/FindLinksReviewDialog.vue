<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, nextTick, ref, useTemplateRef, watch } from "vue";
import { IconLink, IconX } from "@tabler/icons-vue";
import type { GameMatchResult, GameRecord } from "../services/api";
import { formatCandidateLabel } from "../utils/gameMatch";
import { useModalKeyboard } from "../utils/modalKeyboard";

export interface FindLinksReviewEntry {
  game: GameRecord;
  folder: string;
  result: GameMatchResult;
}

export interface FindLinksReviewSelection {
  game: GameRecord;
  key: string;
}

const isOpen = defineModel<boolean>({ required: true });
const props = defineProps<{
  entries: FindLinksReviewEntry[];
}>();
const emit = defineEmits<{
  (event: "apply", selections: FindLinksReviewSelection[]): void;
}>();

const dialog = useTemplateRef<HTMLElement>("dialog");
const picks = ref<Record<number, string>>({});

const resetPicks = () => {
  const next: Record<number, string> = {};
  for (const entry of props.entries) {
    next[entry.game.id] = "";
  }
  picks.value = next;
};

const close = () => {
  isOpen.value = false;
};

useModalKeyboard(dialog, () => isOpen.value, close);

watch(
  () => [isOpen.value, props.entries] as const,
  async ([open]) => {
    if (!open) return;
    resetPicks();
    await nextTick();
    dialog.value?.focus();
  },
  { immediate: true },
);

const chosenCount = computed(
  () => props.entries.filter((entry) => Boolean(picks.value[entry.game.id])).length,
);

const setPick = (gameId: number, key: string) => {
  picks.value = { ...picks.value, [gameId]: key };
};

const submit = () => {
  const selections: FindLinksReviewSelection[] = [];
  for (const entry of props.entries) {
    const key = picks.value[entry.game.id] ?? "";
    if (!key) continue;
    const candidate = entry.result.candidates.find((c) => c.key === key);
    if (!candidate || candidate.conflict) continue;
    selections.push({ game: entry.game, key });
  }
  emit("apply", selections);
  close();
};
</script>

<template>
  <Teleport to="body">
    <div v-if="isOpen" class="fixed inset-0 z-[150] flex items-center justify-center p-4">
      <div class="absolute inset-0 bg-black/85" @click="close"></div>
      <section
        ref="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="find-links-review-title"
        tabindex="-1"
        class="review-dialog w-full max-w-2xl rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.9)] outline-none"
      >
        <div
          class="px-6 py-5 flex items-start justify-between gap-4"
          style="border-bottom: 1px solid var(--border)"
        >
          <div class="flex items-start gap-3 min-w-0">
            <span class="review-icon shrink-0" aria-hidden="true">
              <IconLink class="w-5 h-5" />
            </span>
            <div class="min-w-0">
              <h3 id="find-links-review-title" class="text-lg font-bold" style="color: var(--text-primary)">
                Review possible links
              </h3>
              <p class="mt-1 text-xs" style="color: var(--text-muted)">
                Pick a catalog match for each game you want to link, or leave it at None of these.
              </p>
            </div>
          </div>
          <button
            type="button"
            aria-label="Close"
            title="Close (Esc)"
            class="review-close shrink-0 p-1 rounded-lg"
            @click="close"
          >
            <IconX class="w-5 h-5" />
          </button>
        </div>

        <div class="px-6 py-4 overflow-y-auto flex-1 min-h-0 space-y-4">
          <fieldset
            v-for="entry in entries"
            :key="entry.game.id"
            role="radiogroup"
            :aria-label="entry.game.title"
            class="review-group rounded-xl p-4 space-y-2"
            :data-review-game-id="entry.game.id"
          >
            <legend class="sr-only">{{ entry.game.title }}</legend>
            <div class="min-w-0">
              <div class="text-sm font-semibold truncate" style="color: var(--text-primary)">
                {{ entry.game.title }}
              </div>
              <div
                v-if="entry.folder"
                class="text-xs font-mono truncate"
                style="color: var(--text-muted)"
                :title="entry.folder"
              >
                {{ entry.folder }}
              </div>
            </div>

            <div class="space-y-1.5 pt-1">
              <label class="review-option">
                <input
                  type="radio"
                  :name="`find-links-${entry.game.id}`"
                  value=""
                  :checked="(picks[entry.game.id] ?? '') === ''"
                  @change="setPick(entry.game.id, '')"
                />
                <span class="text-sm" style="color: var(--text-primary)">None of these</span>
              </label>

              <p
                v-if="!entry.result.candidates.length"
                class="text-xs pl-6"
                style="color: var(--text-muted)"
              >
                No catalog matches found.
              </p>

              <label
                v-for="cand in entry.result.candidates"
                :key="cand.key"
                class="review-option"
                :class="{ 'review-option--disabled': !!cand.conflict }"
              >
                <input
                  type="radio"
                  :name="`find-links-${entry.game.id}`"
                  :value="cand.key"
                  :disabled="!!cand.conflict"
                  :checked="picks[entry.game.id] === cand.key"
                  @change="setPick(entry.game.id, cand.key)"
                />
                <span class="min-w-0 flex-1">
                  <span class="block text-sm" style="color: var(--text-primary)">
                    {{ formatCandidateLabel(cand, { includeScore: true }) }}
                  </span>
                  <span v-if="cand.conflict" class="block text-xs review-conflict">
                    Already in your library as {{ cand.conflict.title }}
                  </span>
                </span>
              </label>
            </div>
          </fieldset>
        </div>

        <div
          class="px-6 py-4 flex items-center justify-between gap-3"
          style="border-top: 1px solid var(--border); background: var(--bg-inset)"
        >
          <span class="text-xs" style="color: var(--text-muted)">
            {{ chosenCount }} selected to link
          </span>
          <div class="flex items-center gap-3">
            <button
              type="button"
              class="px-4 py-2 rounded-lg text-sm font-medium review-cancel"
              @click="close"
            >
              Cancel
            </button>
            <button
              type="button"
              class="ui-btn-solid px-5 py-2 rounded-lg text-sm font-bold"
              style="background: var(--brand); color: var(--on-brand); box-shadow: var(--shadow-brand)"
              @click="submit"
            >
              Link selected
            </button>
          </div>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.review-dialog {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  box-shadow: var(--shadow-modal);
}

.review-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 2.25rem;
  height: 2.25rem;
  border-radius: 0.75rem;
  background: var(--bg-raised);
  border: 1px solid var(--border);
  color: var(--brand);
}

.review-close {
  color: var(--text-muted);
}
.review-close:hover {
  color: var(--text-primary);
}
.review-close:focus-visible,
.review-cancel:focus-visible,
.ui-btn-solid:focus-visible,
.review-option input:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}

.review-group {
  background: var(--bg-raised);
  border: 1px solid var(--border);
}

.review-option {
  display: flex;
  align-items: flex-start;
  gap: 0.5rem;
  padding: 0.35rem 0.5rem;
  border-radius: 0.45rem;
  cursor: pointer;
}
.review-option:hover:not(.review-option--disabled) {
  background: var(--bg-overlay);
}
.review-option input {
  margin-top: 0.2rem;
  flex-shrink: 0;
}
.review-option--disabled {
  cursor: not-allowed;
  opacity: 0.65;
}

.review-conflict {
  color: var(--warning-text, var(--text-muted));
}

.review-cancel {
  color: var(--text-secondary);
}
.review-cancel:hover {
  color: var(--text-primary);
}
</style>

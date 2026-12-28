<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, ref, useTemplateRef, watch } from "vue";
import { IconCheck, IconSparkles, IconX } from "@tabler/icons-vue";
import { formatFixed, t } from "../../i18n";
import type { OwnershipReviewCandidate } from "../../services/api";
import {
  formatOwnershipEvidence,
  pruneReviewSelection,
  selectAllReviewCandidates,
  toggleReviewSelection,
} from "../../utils/ownershipReview";
import { useModalKeyboard } from "../../utils/modalKeyboard";

const isOpen = defineModel<boolean>({ required: true });
const props = defineProps<{
  candidates: OwnershipReviewCandidate[];
  submitting?: boolean | undefined;
  error?: string | undefined;
}>();

const emit = defineEmits<{
  (event: "apply", gameIds: number[]): void;
  (event: "dismiss"): void;
}>();

const dialog = useTemplateRef<HTMLElement>("dialog");
const selected = ref<Set<number>>(new Set());

const close = () => {
  if (props.submitting) return;
  isOpen.value = false;
};

useModalKeyboard(dialog, () => isOpen.value, close);

// Always start unchecked when opened; prune removed entries if refreshed while open.
watch(
  () => isOpen.value,
  (open) => {
    if (open) selected.value = new Set();
  },
);

watch(
  () => props.candidates,
  (candidates) => {
    selected.value = pruneReviewSelection(selected.value, candidates);
  },
);

const selectedCount = computed(() => selected.value.size);
const allSelected = computed(
  () => props.candidates.length > 0 && selectedCount.value === props.candidates.length,
);

const toggle = (gameId: number) => {
  selected.value = toggleReviewSelection(selected.value, gameId);
};

const selectAll = () => {
  selected.value = selectAllReviewCandidates(props.candidates);
};

const clearSelection = () => {
  selected.value = new Set();
};

const submitSelected = () => {
  if (props.submitting || selectedCount.value === 0) return;
  emit("apply", [...selected.value]);
};

const keepAsWishlist = () => {
  if (props.submitting) return;
  emit("dismiss");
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
        aria-labelledby="ownership-review-title"
        tabindex="-1"
        class="ownership-review-dialog w-full max-w-xl rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.9)] outline-none"
        data-testid="ownership-review-dialog"
      >
        <div class="px-6 pt-6 pb-4 flex items-start gap-4 border-b" style="border-color: var(--border)">
          <span class="ownership-review-icon shrink-0" aria-hidden="true">
            <IconSparkles class="w-5 h-5" />
          </span>
          <div class="min-w-0 flex-1">
            <h3 id="ownership-review-title" class="ui-dialog-title" style="color: var(--text-primary)">
              {{ t("add.ownership_review.review_past_games") }}
            </h3>
            <p class="mt-1 text-sm" style="color: var(--text-secondary)">
              {{ t("add.ownership_review.these_uninstalled_games") }}
            </p>
          </div>
          <button
            type="button"
            class="ui-icon-btn p-1.5 rounded-lg shrink-0"
            :aria-label="t('add.ownership_review.close_review_for_now')"
            :title="t('add.ownership_review.close_for_now')"
            :disabled="submitting"
            @click="close"
          >
            <IconX class="w-4 h-4" aria-hidden="true" />
          </button>
        </div>

        <div class="px-6 py-3 flex items-center justify-between gap-2 border-b text-xs" style="border-color: var(--border); color: var(--text-secondary)">
          <span>{{ t("add.ownership_review.of_selected", { selected_count: formatFixed(selectedCount), number: formatFixed(candidates.length) }) }}</span>
          <div class="flex items-center gap-2">
            <button
              type="button"
              class="ui-action-btn px-2.5 py-1 rounded-md text-xs"
              :disabled="submitting || allSelected"
              @click="selectAll"
            >
              {{ t("add.ownership_review.select_all") }}
            </button>
            <button
              type="button"
              class="ui-action-btn px-2.5 py-1 rounded-md text-xs"
              :disabled="submitting || selectedCount === 0"
              @click="clearSelection"
            >
              {{ t("common.button.clear") }}
            </button>
          </div>
        </div>

        <div class="px-6 py-4 overflow-y-auto min-h-0 space-y-2">
          <p v-if="error" role="alert" class="text-xs font-medium" style="color: var(--danger-text)">
            {{ error }}
          </p>
          <ul class="space-y-2" :aria-label="t('add.ownership_review.wishlist_games_with_past_history')">
            <li
              v-for="candidate in candidates"
              :key="candidate.id"
              class="ownership-review-row rounded-lg"
              :class="{ 'ownership-review-row--selected': selected.has(candidate.id) }"
            >
              <label class="flex items-start gap-3 p-3 cursor-pointer select-none">
                <input
                  type="checkbox"
                  class="mt-0.5"
                  :checked="selected.has(candidate.id)"
                  :disabled="submitting"
                  :data-review-game-id="candidate.id"
                  @change="toggle(candidate.id)"
                />
                <div class="min-w-0 flex-1">
                  <div class="flex items-center gap-2 min-w-0">
                    <span class="text-sm font-semibold truncate" style="color: var(--text-primary)">
                      {{ candidate.title }}
                    </span>
                    <span v-if="candidate.developer" class="text-xs truncate" style="color: var(--text-muted)">
                      {{ candidate.developer }}
                    </span>
                  </div>
                  <div class="mt-1 flex flex-wrap items-center gap-1.5">
                    <span
                      v-for="item in formatOwnershipEvidence(candidate)"
                      :key="item"
                      class="ownership-evidence-pill"
                    >
                      {{ item }}
                    </span>
                  </div>
                </div>
              </label>
            </li>
          </ul>
        </div>

        <div
          class="px-6 py-4 flex flex-wrap items-center justify-between gap-2 border-t"
          style="border-color: var(--border); background: var(--bg-raised)"
          data-controller-group
        >
          <button
            type="button"
            class="ui-action-btn px-3 py-2 rounded-lg text-sm"
            :disabled="submitting"
            data-testid="ownership-review-dismiss"
            @click="keepAsWishlist"
          >
            {{ t("add.ownership_review.keep_all_as_wishlist") }}
          </button>
          <div class="flex items-center gap-2">
            <button
              type="button"
              class="ui-action-btn px-3 py-2 rounded-lg text-sm"
              :disabled="submitting"
              @click="close"
            >
              {{ t("add.ownership_review.later") }}
            </button>
            <button
              type="button"
              class="ownership-review-primary px-4 py-2 rounded-lg text-sm font-semibold inline-flex items-center gap-1.5"
              :disabled="submitting || selectedCount === 0"
              data-controller-primary
              data-testid="ownership-review-apply"
              @click="submitSelected"
            >
              <IconCheck class="w-4 h-4" aria-hidden="true" />
              <span>{{ submitting ? t("add.ownership_review.saving") : selectedCount > 0 ? t("add.ownership_review.mark_as_owned", { selected_count: formatFixed(selectedCount) }) : t("add.ownership_review.mark_selected_as_owned") }}</span>
            </button>
          </div>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.ownership-review-dialog {
  background: var(--bg-surface);
  border: 1px solid var(--border-strong);
  box-shadow: 0 24px 64px rgba(0, 0, 0, 0.45);
}

.ownership-review-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 2.25rem;
  height: 2.25rem;
  border-radius: var(--radius-xl);
  background: var(--brand-glow);
  color: var(--brand-text);
}

.ownership-review-row {
  background: var(--bg-raised);
  border: 1px solid var(--border);
  transition: border-color 120ms ease, background-color 120ms ease;
}

.ownership-review-row:hover {
  border-color: var(--border-strong);
}

.ownership-review-row--selected {
  border-color: var(--brand);
  background: var(--brand-glow);
}

.ownership-evidence-pill {
  display: inline-flex;
  align-items: center;
  padding: 0.125rem 0.5rem;
  border-radius: var(--radius-full);
  font-size: 0.75rem;
  line-height: 1.25;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  color: var(--text-secondary);
}

.ownership-review-primary {
  background: var(--brand);
  color: var(--on-brand);
  transition: opacity 120ms ease;
}

.ownership-review-primary:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
</style>

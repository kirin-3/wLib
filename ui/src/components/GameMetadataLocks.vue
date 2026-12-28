<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Game details → Info → "Metadata protection": the one list of metadata
     locks, closed until asked for. "Lock all metadata" covers every field and
     keeps the single locks for later. The parent saves a change; its result
     ("Saved" or the reason) shows here, under the lock that changed. -->
<script setup lang="ts">
import { IconChevronDown, IconLock, IconLockOpen2 } from "@tabler/icons-vue";
import { computed, nextTick, ref, useTemplateRef } from "vue";
import FieldSaveFeedback from "./FieldSaveFeedback.vue";
import type { FieldSaveState } from "../composables/useFieldAutosave";
import type { SaveRetry } from "../composables/useSaveStatus";
import { t } from "../i18n";
import {
  LOCKABLE_FIELDS,
  fieldLockButtonLabel,
  fieldLockDescription,
  fieldLockState,
  lockAllDescription,
  lockFieldLabel,
  lockListSummary,
  type LockableField,
} from "../utils/metadataLocks";

type LockKey = LockableField | "metadata_locked";
const props = defineProps<{
  metadataLocked: boolean;
  lockedFields: LockableField[];
  busy: boolean;
  /** The save state of each lock. */
  feedback: Record<LockKey, { state: FieldSaveState; error: string; retry: SaveRetry }>;
}>();
const emit = defineEmits<{ toggle: [key: LockKey] }>();

const open = ref(false);
const root = useTemplateRef<HTMLElement>("root");
const rows = computed(() => LOCKABLE_FIELDS.map((field) => ({
  field,
  state: fieldLockState(props.metadataLocked, props.lockedFields, field),
})));

/** Open the list and focus the lock of one field (or the lock over all fields, when that one holds it). */
const show = async (field?: LockableField) => {
  open.value = true;
  await nextTick();
  const key = field && !props.metadataLocked ? `lock-field-${field}` : "lock-all-metadata-toggle";
  const target = root.value?.querySelector<HTMLElement>(`[data-testid="${key}"]`);
  root.value?.scrollIntoView({ block: "start", behavior: "instant" });
  target?.scrollIntoView({ block: "nearest", behavior: "instant" });
  target?.focus({ preventScroll: true });
};
defineExpose({ show, close: () => { open.value = false; } });
</script>

<template>
  <section ref="root" class="space-y-3" aria-labelledby="metadata-locks-heading" data-testid="metadata-protection-card">
    <h3 id="metadata-locks-heading" class="detail-group-heading">
      <button type="button" class="source-disclosure" :aria-expanded="open" aria-controls="metadata-locks-body"
        data-testid="metadata-locks-toggle" @click="open = !open">
        <span class="source-disclosure-text">
          <span class="source-disclosure-title">{{ t("game.locks.metadata_protection") }}</span>
          <span class="source-disclosure-summary" data-testid="metadata-locks-summary">{{ lockListSummary(metadataLocked, lockedFields) }}</span>
        </span>
        <IconChevronDown class="source-disclosure-chevron" aria-hidden="true" />
      </button>
    </h3>
    <div v-if="open" id="metadata-locks-body" class="space-y-3">
      <p id="detail-lock-all-desc" class="text-xs" style="color: var(--text-secondary)">{{ lockAllDescription(metadataLocked, lockedFields.length) }}</p>
      <div>
        <div class="lock-all-row">
          <button
            type="button"
            role="switch"
            class="lock-btn"
            :class="{ 'lock-btn--active': metadataLocked }"
            data-testid="lock-all-metadata-toggle"
            :aria-checked="metadataLocked"
            aria-describedby="detail-lock-all-desc"
            :disabled="busy"
            @click="emit('toggle', 'metadata_locked')"
          >
            <IconLock v-if="metadataLocked" class="lock-icon" aria-hidden="true" />
            <IconLockOpen2 v-else class="lock-icon" aria-hidden="true" />
            {{ metadataLocked ? t("game.locks.all_metadata_locked") : t("game.locks.lock_all_metadata") }}
          </button>
          <FieldSaveFeedback part="status" v-bind="feedback.metadata_locked" data-testid="lock-feedback-metadata_locked" />
        </div>
        <FieldSaveFeedback part="error" v-bind="feedback.metadata_locked" class="mt-1" data-testid="lock-error-metadata_locked" />
      </div>
      <ul class="lock-list" :aria-label="t('game.locks.field_locks')">
        <li v-for="{ field, state } in rows" :key="field" class="lock-row">
          <button
            type="button"
            class="lock-btn lock-btn--field"
            :class="{ 'lock-btn--active': state.locked }"
            :data-testid="`lock-field-${field}`"
            :data-locked="state.locked ? 'true' : 'false'"
            :data-lock-direct="state.direct ? 'true' : 'false'"
            :aria-pressed="state.locked"
            :disabled="metadataLocked || busy"
            :aria-label="fieldLockButtonLabel(field, state)"
            :aria-describedby="`lock-row-desc-${field}`"
            :title="fieldLockDescription(field, state)"
            @click="emit('toggle', field)"
          >
            <IconLock v-if="state.locked" class="lock-icon" aria-hidden="true" />
            <IconLockOpen2 v-else class="lock-icon" aria-hidden="true" />
            <span class="lock-name">{{ lockFieldLabel(field) }}</span>
            <span class="lock-state">{{ state.locked ? t("game.locks.locked") : t("game.locks.not_locked") }}</span>
          </button>
          <p :id="`lock-row-desc-${field}`" class="sr-only">{{ fieldLockDescription(field, state) }}</p>
          <FieldSaveFeedback
            v-if="feedback[field].state !== 'idle'"
            v-bind="feedback[field]"
            class="mt-1"
            :data-testid="feedback[field].error ? `lock-error-${field}` : `lock-feedback-${field}`"
          />
        </li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.lock-all-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem;
}
.lock-list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(15rem, 100%), 1fr));
  gap: 0.375rem 0.5rem;
  margin: 0;
  padding: 0;
  list-style: none;
}
.lock-row {
  min-width: 0;
}
.lock-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.5rem;
  min-height: var(--detail-target, 2.25rem);
  padding: 0.25rem 0.75rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--bg-raised);
  color: var(--text-secondary);
  font-size: 0.8125rem;
  font-weight: 500;
  text-align: start;
  transition: color var(--motion-fast) ease, background-color var(--motion-fast) ease, border-color var(--motion-fast) ease;
}
.lock-btn--field {
  width: 100%;
}
.lock-btn:hover:not(:disabled) {
  border-color: color-mix(in srgb, var(--brand) 50%, var(--border));
  background: var(--bg-overlay);
  color: var(--text-primary);
}
.lock-btn:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.lock-btn--active {
  border-color: color-mix(in srgb, var(--brand) 55%, var(--border));
  background: color-mix(in srgb, var(--brand) 14%, var(--bg-raised));
  color: var(--text-primary);
}
.lock-btn:disabled {
  border-style: dashed;
  color: var(--text-muted);
  cursor: not-allowed;
}
.lock-icon {
  width: 0.9375rem;
  height: 0.9375rem;
  flex-shrink: 0;
}
.lock-btn--active .lock-icon {
  color: var(--brand-text);
}
.lock-name {
  flex: 1;
  min-width: 0;
}
.lock-state {
  font-size: 0.75rem;
  font-weight: 400;
}
</style>

<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- The lock icon beside a locked field in Game details. It leads to the lock
     list ("Metadata protection" in Info), the only place that changes a lock.
     While the field has focus, a short note says that own edits still save. -->
<script setup lang="ts">
import { IconLock } from "@tabler/icons-vue";
import { t } from "../i18n";
import { LOCKED_EDIT_NOTE, fieldLockDescription, lockFieldLabel, type FieldLockState, type LockableField } from "../utils/metadataLocks";

defineProps<{ field: LockableField; state: FieldLockState }>();
const emit = defineEmits<{ show: [field: LockableField, event: Event] }>();
</script>

<template>
  <span v-if="state.locked" class="field-lock">
    <button
      type="button"
      class="field-lock-mark"
      :data-testid="`lock-mark-${field}`"
      :aria-label="t('game.locks.mark_label', { field: lockFieldLabel(field) })"
      :title="t('game.locks.mark_hint', { description: fieldLockDescription(field, state) })"
      @click="emit('show', field, $event)"
    >
      <IconLock class="field-lock-icon" aria-hidden="true" />
    </button>
    <span :id="`lock-note-${field}`" class="field-lock-note">{{ LOCKED_EDIT_NOTE }}</span>
  </span>
</template>

<style scoped>
.field-lock {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  min-width: 0;
}
.field-lock-mark {
  position: relative;
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  width: 1.5rem;
  height: 1.5rem;
  /* It adds no height to the line of its label. */
  margin-block: -0.25rem;
  border-radius: var(--radius-md);
  color: var(--brand-text);
}
/* The full target size without a taller label row. */
.field-lock-mark::after {
  content: "";
  position: absolute;
  inset: calc((1.5rem - var(--detail-target, 2.25rem)) / 2);
}
.field-lock-mark:hover {
  background: var(--bg-overlay);
}
.field-lock-mark:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 1px;
}
.field-lock-icon {
  width: 0.875rem;
  height: 0.875rem;
}
/* Shown by the parent while the field is edited (.lock-scope:focus-within). */
.field-lock-note {
  display: none;
  overflow: hidden;
  font-size: 0.75rem;
  color: var(--text-secondary);
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>

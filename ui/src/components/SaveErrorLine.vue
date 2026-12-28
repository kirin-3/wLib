<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- "Not saved." with the reason and "Try again". The one error line for a
     failed save: SettingRow and FieldSaveFeedback both use it. It stays while
     the save runs again, so the button keeps the focus. -->
<script setup lang="ts">
import { onBeforeUnmount, ref, useTemplateRef } from "vue";
import { IconAlertCircle } from "@tabler/icons-vue";
import type { SaveRetry } from "../composables/useSaveStatus";
import { t } from "../i18n";
import { focusIfLost } from "../utils/removalFocus";
import { saveErrorText } from "../utils/saveError";

const props = defineProps<{
  error: string;
  saving?: boolean;
  retry?: SaveRetry | undefined;
  /** What was not saved: names "Try again" for screen readers when several fields failed. */
  subject?: string | undefined;
}>();
const line = useTemplateRef<HTMLElement>("line");
const busy = ref(false);

// The control this line belongs to: the invalid one in the nearest block that has a field.
const FIELDS = "input:not([type='hidden']), select, textarea";
const ownField = (): HTMLElement | null => {
  const row = line.value?.closest(".setting-row");
  for (let block = line.value?.parentElement; block; block = block.parentElement) {
    const field = block.querySelector<HTMLElement>("[aria-invalid='true']") ?? block.querySelector<HTMLElement>(FIELDS)
      ?? (block === row ? block.querySelector<HTMLElement>("button:not(:disabled, [data-save-retry])") : null);
    if (field) return field;
    if (block === row) break;
  }
  return null;
};
const tryAgain = async () => {
  if (busy.value || props.saving) return;
  const field = ownField();
  busy.value = true;
  try { await props.retry?.(); }
  finally { busy.value = false; }
  // Saved: this line is gone, so the control gets the focus back. A switch is on again only now.
  await focusIfLost(() => field);
};
// A click on "Try again" also leaves a text field, and that alone can save the value: then tryAgain does nothing.
onBeforeUnmount(() => {
  if (!line.value?.contains(document.activeElement)) return;
  const field = ownField();
  void focusIfLost(() => field);
});
</script>

<template>
  <p ref="line" data-save-error class="save-status-error" :class="{ 'save-status-error--retry': retry }" role="alert">
    <IconAlertCircle class="w-3.5 h-3.5 shrink-0 mt-px" aria-hidden="true" />
    <span class="min-w-0">{{ t("frame.save.failed", { reason: saveErrorText(error) }) }}</span>
    <button v-if="retry" type="button" class="ui-card-btn shrink-0" data-save-retry :aria-label="subject ? t('frame.save.try_again_label', { subject }) : undefined" :aria-disabled="saving || busy || undefined" @click="tryAgain">{{ t("common.button.try_again") }}</button>
  </p>
</template>

<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- "Saving…", "Saved" or the save error of one field. SettingRow uses the same
     look in its status slot; use this one for a field inside a larger row.
     `part` splits it when the status and the error sit in different places. -->
<script setup lang="ts">
import { computed } from "vue";
import { IconCheck } from "@tabler/icons-vue";
import type { FieldSaveState } from "../composables/useFieldAutosave";
import type { SaveRetry } from "../composables/useSaveStatus";
import { t } from "../i18n";
import SaveErrorLine from "./SaveErrorLine.vue";
const props = defineProps<{
  state: FieldSaveState;
  error: string;
  retry?: SaveRetry | undefined;
  part?: "status" | "error";
  /** The name of the field, for "Try again". */
  subject?: string;
}>();
// A failed save that runs again keeps its error line.
const failing = computed(() => props.part !== "status" && (props.state === "error" || (props.state === "saving" && !!props.error)));
</script>
<template>
  <SaveErrorLine v-if="failing" :error="error" :saving="state === 'saving'" :retry="retry" :subject="subject" />
  <span v-else-if="part !== 'error'" class="save-status" :class="{ 'save-status--saved': state === 'saved' }" role="status">
    <span v-if="state === 'saving'">{{ t("frame.save.saving") }}</span>
    <span v-else-if="state === 'saved'" class="inline-flex items-center gap-1"><IconCheck class="w-3.5 h-3.5" aria-hidden="true" />{{ t("frame.save.saved") }}</span>
  </span>
</template>

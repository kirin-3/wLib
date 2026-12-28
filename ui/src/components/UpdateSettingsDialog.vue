<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { useTemplateRef } from "vue";
import { IconX } from "@tabler/icons-vue";
import { t } from "../i18n";
import { useModalKeyboard } from "../utils/modalKeyboard";
import type { AutoCheckFrequency } from "../services/api";
import { autoCheckHint, catalogOnlyDisabled, catalogOnlyNote } from "../utils/updateCheck";

const isOpen = defineModel<boolean>({ required: true });
defineProps<{
  frequency: AutoCheckFrequency;
  catalogEnabled: boolean;
  desktopNotifications: boolean;
  notificationsSaving: boolean;
  notificationsLoaded: boolean;
  notificationsError: string;
}>();
const emit = defineEmits<{
  (event: "set-frequency", value: AutoCheckFrequency): void;
  (event: "set-notifications", value: Event): void;
  (event: "retry-notifications"): void;
}>();

const frequencyOptions: { key: AutoCheckFrequency; label: string }[] = [
  { key: "start", label: t("updates.settings.every_start") },
  { key: "daily", label: t("updates.settings.daily") },
  { key: "weekly", label: t("updates.settings.weekly") },
  { key: "monthly", label: t("updates.settings.monthly") },
  { key: "catalog", label: t("updates.settings.catalog_only") },
  { key: "off", label: t("updates.settings.off") },
];

const dialog = useTemplateRef<HTMLElement>("dialog");
const close = () => { isOpen.value = false; };
useModalKeyboard(dialog, () => isOpen.value, close);
</script>

<template>
  <Teleport to="body">
    <div v-if="isOpen" class="fixed inset-0 z-[150] flex items-center justify-center p-4">
      <div class="absolute inset-0 bg-black/85" @click="close"></div>
      <section ref="dialog" role="dialog" aria-modal="true" aria-labelledby="update-settings-title" tabindex="-1" class="settings-dialog w-full max-w-lg rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.9)] outline-none">
        <div class="px-6 pt-5 pb-5 overflow-y-auto min-h-0 space-y-5">
          <div class="flex items-start justify-between gap-3">
            <div>
              <h3 id="update-settings-title" class="ui-dialog-title" style="color: var(--text-primary)">{{ t("updates.settings.update_settings") }}</h3>
              <p class="mt-0.5 text-xs" style="color: var(--text-muted)">{{ t("updates.settings.changes_save_automatically") }}</p>
            </div>
            <button type="button" class="dialog-close ui-icon-btn p-1.5 rounded-lg" :aria-label="t('common.button.close')" :title="t('common.button.close')" @click="close">
              <IconX class="w-5 h-5" aria-hidden="true" />
            </button>
          </div>

          <div role="group" aria-labelledby="update-frequency-label" aria-describedby="update-frequency-hint update-frequency-catalog">
            <p id="update-frequency-label" class="dialog-label">{{ t("updates.settings.automatic_checks") }}</p>
            <div class="inline-flex flex-wrap max-w-full items-center rounded-lg overflow-hidden" style="border: 1px solid var(--border)">
              <button
                v-for="opt in frequencyOptions"
                :key="opt.key"
                type="button"
                :aria-pressed="frequency === opt.key"
                :disabled="opt.key === 'catalog' && catalogOnlyDisabled(frequency, catalogEnabled)"
                class="freq-btn px-3 py-1.5 text-xs font-medium transition-all"
                :class="{ 'freq-btn--active': frequency === opt.key }"
                @click="emit('set-frequency', opt.key)"
              >
                {{ opt.label }}
              </button>
            </div>
            <p id="update-frequency-hint" class="mt-1.5 text-xs" style="color: var(--text-secondary)">{{ autoCheckHint(frequency) }}</p>
            <!-- In the page, not a tooltip: a controller and a screen reader do not reach a disabled button. -->
            <p v-if="catalogOnlyNote(frequency, catalogEnabled)" id="update-frequency-catalog" class="mt-1.5 text-xs" style="color: var(--text-secondary)">{{ catalogOnlyNote(frequency, catalogEnabled) }}</p>
          </div>

          <div class="text-sm" style="color: var(--text-primary)">
            <label class="flex items-start gap-3 cursor-pointer">
              <input type="checkbox" class="mt-1 shrink-0" :checked="desktopNotifications"
                :disabled="notificationsSaving || !notificationsLoaded"
                @change="emit('set-notifications', $event)" />
              <span>
                {{ t("updates.settings.desktop_notifications") }}
                <span v-if="notificationsLoaded && !notificationsError" class="block mt-0.5 text-xs" style="color: var(--text-secondary)">
                  {{ t("updates.settings.notify_about_updates_from_automatic") }}
                </span>
              </span>
            </label>
            <p v-if="notificationsError" role="alert" class="pl-7">
              {{ notificationsError }}
              <button type="button" class="underline min-h-11" @click="emit('retry-notifications')">{{ t("common.button.retry") }}</button>
            </p>
            <p v-else-if="!notificationsLoaded" role="status" class="pl-7 text-xs" style="color: var(--text-muted)">{{ t("updates.settings.loading_notification_setting") }}</p>
          </div>
        </div>
        <div class="px-6 py-3 flex items-center" style="border-top: 1px solid var(--border); background: var(--bg-inset)">
          <button type="button" class="dialog-done ml-auto px-5 py-2 rounded-lg text-sm font-semibold" @click="close">{{ t("common.button.done") }}</button>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.settings-dialog { background: var(--bg-surface); border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border)); box-shadow: var(--shadow-modal); }
.dialog-label { display: block; margin-bottom: 0.375rem; font-size: 0.875rem; font-weight: 500; color: var(--text-secondary); }
.dialog-done { color: var(--text-primary); background: var(--quiet-button-bg, var(--bg-raised)); border: var(--button-border-width) solid var(--quiet-button-border, var(--border)); }
.dialog-done:hover { background: var(--quiet-button-hover-bg, var(--bg-overlay)); border-color: var(--button-hover-border, var(--border-hover)); color: var(--button-hover-text, var(--text-primary)); }
.dialog-close { color: var(--text-secondary); }
.freq-btn { background: var(--bg-surface); color: var(--text-muted); }
/* The chosen option of a segmented control, as .motion-option in Settings. */
.freq-btn--active { background: var(--selected-bg); color: var(--selected-text); box-shadow: inset 0 0 0 1px var(--selected-border); }
.freq-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.freq-btn:focus-visible, .dialog-close:focus-visible, .dialog-done:focus-visible, input[type="checkbox"]:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
</style>

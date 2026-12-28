<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- The four queue settings in a dialog, also in Settings > Downloads. A change saves at once. -->
<script setup lang="ts">
import {ref, useTemplateRef, watch} from 'vue';
import {IconX} from '@tabler/icons-vue';
import { t } from '../../i18n';
import {useModalKeyboard} from '../../utils/modalKeyboard';
import {api, type DownloadQueueSettings, type SettingsPayload} from '../../services/api';
import {MAX_ACTIVE_DOWNLOADS, clampLimitKib} from '../../utils/downloadQueue';
import {notify} from '../../utils/toast';

const isOpen = defineModel<boolean>({ required: true });
const props = defineProps<{ settings: DownloadQueueSettings }>();
const emit = defineEmits<{ saved: [] }>();

const dialog = useTemplateRef<HTMLElement>("dialog");
const close = () => { isOpen.value = false; };
useModalKeyboard(dialog, () => isOpen.value, close);

const limit = ref(props.settings.download_limit_kib);
const slots = ref(props.settings.download_max_active);
const whilePlaying = ref(props.settings.download_pause_while_playing);
const onBattery = ref(props.settings.download_pause_on_battery);
let saving = false;

// Follow the backend unless a save is in flight.
watch(() => props.settings, (value) => {
  if (saving) return;
  limit.value = value.download_limit_kib;
  slots.value = value.download_max_active;
  whilePlaying.value = value.download_pause_while_playing;
  onBattery.value = value.download_pause_on_battery;
}, {deep: true});

async function save(payload: SettingsPayload) {
  saving = true;
  try {
    const result = await api.saveSettings(payload);
    if (!result.success) notify(result.error || t('downloads.settings.could_not_save_the_download'), 'error');
  } catch (error) {
    notify(error instanceof Error ? error.message : t('downloads.settings.could_not_save_the_download'), 'error');
  } finally {
    saving = false;
    emit('saved');
  }
}

const saveLimit = () => { limit.value = clampLimitKib(limit.value); void save({download_limit_kib: limit.value}); };
const saveSlots = () => { void save({download_max_active: slots.value}); };
const saveWhilePlaying = () => { void save({download_pause_while_playing: whilePlaying.value}); };
const saveOnBattery = () => { void save({download_pause_on_battery: onBattery.value}); };
</script>

<template>
  <Teleport to="body">
    <div v-if="isOpen" class="fixed inset-0 z-[150] flex items-center justify-center p-4">
      <div class="absolute inset-0 bg-black/85" @click="close"></div>
      <section ref="dialog" role="dialog" aria-modal="true" aria-labelledby="download-settings-title" tabindex="-1" class="quick w-full max-w-lg rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.9)] outline-none" data-testid="download-quick-settings">
        <div class="px-6 pt-5 pb-5 overflow-y-auto min-h-0">
          <div class="flex items-start justify-between gap-3">
            <div>
              <h3 id="download-settings-title" class="ui-dialog-title" style="color: var(--text-primary)">{{ t("downloads.settings.download_settings") }}</h3>
              <p class="mt-0.5 text-xs" style="color: var(--text-muted)">{{ t("downloads.settings.changes_save_automatically") }}</p>
            </div>
            <button type="button" class="dialog-close ui-icon-btn p-1.5 rounded-lg" :aria-label="t('common.button.close')" :title="t('common.button.close')" @click="close">
              <IconX class="w-5 h-5" aria-hidden="true" />
            </button>
          </div>
          <div class="grid gap-3 mt-4 sm:grid-cols-2">
            <label class="field">
              <span>{{ t("downloads.settings.speed_limit_ki_b_s") }}</span>
              <input v-model.number="limit" type="number" min="0" step="64" class="input" data-testid="quick-limit" aria-describedby="quick-limit-help" @change="saveLimit" />
              <small id="quick-limit-help" class="help">{{ t("downloads.settings.0_means_no_limit") }}</small>
            </label>
            <label class="field">
              <span>{{ t("downloads.settings.downloads_at_the_same_time") }}</span>
              <select v-model.number="slots" class="input" data-testid="quick-slots" @change="saveSlots">
                <option v-for="count in MAX_ACTIVE_DOWNLOADS" :key="count" :value="count">{{ count }}</option>
              </select>
            </label>
          </div>
          <div class="mt-4 space-y-2">
            <label class="check">
              <input v-model="whilePlaying" type="checkbox" @change="saveWhilePlaying" />
              <span>{{ t("downloads.settings.pause_downloads_while_a_game") }}</span>
            </label>
            <label class="check">
              <input v-model="onBattery" type="checkbox" @change="saveOnBattery" />
              <span>{{ t("downloads.settings.pause_downloads_on_battery_power") }}</span>
            </label>
            <p class="help" style="padding-left: calc(13px + 0.5rem)">{{ t("downloads.settings.paused_download_that_cannot_continue") }}</p>
          </div>
        </div>
        <div class="px-6 py-3 flex items-center gap-3 text-sm" style="border-top: 1px solid var(--border); background: var(--bg-inset)">
          <RouterLink to="/settings#downloads" class="settings-link" @click="close">{{ t("downloads.settings.more_download_settings") }}</RouterLink>
          <button type="button" class="dialog-done ml-auto px-5 py-2 rounded-lg text-sm font-semibold" @click="close">{{ t("common.button.done") }}</button>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.quick { background: var(--bg-surface); border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border)); box-shadow: var(--shadow-modal); }
.dialog-close { color: var(--text-secondary); }
.dialog-close:focus-visible, .dialog-done:focus-visible, .settings-link:focus-visible, .check input:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.settings-link { color: var(--brand); text-decoration: underline; text-underline-offset: 2px; border-radius: var(--radius-sm); }
.field { display: grid; gap: 0.3rem; align-content: start; font-size: 0.8125rem; color: var(--text-secondary); }
.help { display: block; font-size: 0.75rem; color: var(--text-muted); }
.dialog-done { color: var(--text-primary); background: var(--bg-raised); border: 1px solid var(--border); }
.dialog-done:hover { background: var(--bg-overlay); border-color: var(--border-hover); }
.check { display: flex; align-items: center; gap: 0.5rem; font-size: 0.875rem; color: var(--text-primary); }
.input {
  padding: 0.4rem 0.6rem;
  border-radius: var(--radius-lg);
  background: var(--bg-raised);
  border: 1px solid var(--border);
  color: var(--text-primary);
  font-size: 0.875rem;
}
.input:focus-visible { outline: 2px solid var(--brand); outline-offset: 1px; }
</style>

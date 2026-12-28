<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { useSettingsRowVisibility } from "../utils/settingsVisibility";
import { confirmAction } from "../utils/confirm";
import { computed, onUnmounted, ref } from 'vue';
import { api } from '../services/api';
import type { CatalogStatusResponse } from '../services/api';
import {
  catalogOptionalBytes,
  catalogOptionalSummary,
  catalogSourceLines,
  catalogSummary,
  formatCatalogTime,
} from '../utils/catalog';
import { formatSize } from '../utils/torrentDownloads';
import { catalogGroupSummary } from '../utils/settingsSummary';
import { notifyError } from '../utils/toast';
import { useSaveStatus } from '../composables/useSaveStatus';
import { useSettingsGroupLoad } from '../composables/useSettingsGroupLoad';
import { searchWords, t } from '../i18n';
import { repeatChange } from '../utils/saveError';
import TText from './TText.vue';
import SettingRow from './settings/SettingRow.vue';
import SettingsGroup from './settings/SettingsGroup.vue';

const settingsRowVisible = useSettingsRowVisibility();

const status = ref<CatalogStatusResponse | null>(null);
const saving = ref(false);
const saveStatus = useSaveStatus();
const enabled = computed(() => status.value?.enabled !== false);
const summary = computed(() => catalogSummary(status.value));
const groupSummary = computed(() => catalogGroupSummary(status.value));
const sources = computed(() => catalogSourceLines(status.value));
const optionalSaving = ref(false);
const optionalSave = useSaveStatus();
const optionalOn = computed(() => status.value?.optional?.enabled === true);
const optionalSummary = computed(() => catalogOptionalSummary(status.value));
const optionalBytes = computed(() => catalogOptionalBytes(status.value));
const optionalError = computed(() => (optionalOn.value ? status.value?.optional?.last_error ?? "" : ""));
const removingOptional = ref(false);
let timer: ReturnType<typeof setTimeout> | undefined;
let disposed = false;

const refresh = async () => {
  if (timer) clearTimeout(timer);
  try {
    const next = await api.getCatalogStatus();
    if (disposed) return;
    status.value = next;
    // A check runs in the background; follow it until it finishes.
    if (next.checking) timer = setTimeout(() => { void refresh(); }, 1500);
  } catch (e) {
    if (!disposed) status.value = { success: false, error: String(e) };
  }
};

const toggle = async (event: Event, confirmed = false) => {
  const input = event.target as HTMLInputElement;
  const next = input.checked;
  if (!next && !confirmed && !(await confirmAction({ title: t('settings.catalog.toggle.title'), message: t('settings.catalog.toggle.message'), confirmLabel: t('settings.catalog.toggle.confirm_button'), danger: true }))) {
    input.checked = true;
    return;
  }
  saving.value = true;
  const saved = await saveStatus.run(async () => {
    const result = await api.saveSettings({ catalog_enabled: next });
    if (!result.success) throw new Error(result.error || t('settings.catalog.could_not_save_the_catalog'));
  }, repeatChange(event, (e) => toggle(e, true)));
  if (!saved) input.checked = !next;
  saving.value = false;
  await refresh();
};

const toggleOptional = async (event: Event) => {
  const input = event.target as HTMLInputElement;
  const next = input.checked;
  optionalSaving.value = true;
  const saved = await optionalSave.run(async () => {
    const result = await api.saveSettings({ catalog_optional_data: next });
    if (!result.success) throw new Error(result.error || t('settings.catalog.could_not_save_the_optional'));
  }, repeatChange(event, toggleOptional));
  if (!saved) input.checked = !next;
  optionalSaving.value = false;
  await refresh();
};

const removeOptional = async () => {
  const size = formatSize(optionalBytes.value);
  if (!(await confirmAction({
    title: t('settings.catalog.remove_optional.title'),
    message: t('settings.catalog.remove_optional.message', { size }),
    confirmLabel: t('common.button.remove'),
    danger: true,
  }))) return;
  removingOptional.value = true;
  try {
    const result = await api.removeCatalogOptionalData();
    if (!result.success) throw new Error(result.error || t('settings.catalog.could_not_remove_the_optional'));
    status.value = result;
  } catch (e) {
    notifyError(e instanceof Error ? e.message : String(e));
  }
  removingOptional.value = false;
  await refresh();
};

const checkNow = async () => {
  try {
    const result = await api.checkCatalogNow();
    if (!result.success) throw new Error(result.error || t('settings.catalog.could_not_check_the_catalog'));
    status.value = { ...result, checking: true };
  } catch (e) {
    notifyError(e instanceof Error ? e.message : String(e));
  }
  await refresh();
};

useSettingsGroupLoad("settings.catalog.title", async () => {
  await refresh();
  if (!disposed && !status.value?.success) throw new Error(status.value?.error || t('settings.catalog.catalog_status_was_empty'));
});
onUnmounted(() => { disposed = true; if (timer) clearTimeout(timer); });
</script>

<template>
  <SettingsGroup id="catalog" :title="t('settings.catalog.title')" :data-keywords="searchWords('', 'settings.catalog.title')" :summary="groupSummary.text" :attention="groupSummary.attention">
    <SettingRow data-settings-row="catalog-static-0" data-settings-bound v-show="settingsRowVisible('catalog-static-0')"
      :label="t('settings.catalog.download_the_game_catalog.label')" :data-keywords="searchWords('', 'settings.catalog.download_the_game_catalog.label')" control-id="catalog-enabled"
      :help="t('settings.catalog.download_the_game_catalog.help')"
      :save-state="saveStatus.state.value" :save-error="saveStatus.error.value" :save-retry="saveStatus.retry.value">
      <label class="relative inline-flex items-center cursor-pointer shrink-0">
        <input
          id="catalog-enabled"
          type="checkbox"
          role="switch"
          :checked="enabled"
          :disabled="saving || !status"
          class="sr-only peer"
          :aria-label="t('settings.catalog.download_the_game_catalog.download_the_game_catalog')"
          @change="toggle($event)"
        />
        <div class="ui-toggle"></div>
      </label>
    </SettingRow>

    <div data-settings-row="catalog-static-1" data-settings-bound v-show="settingsRowVisible('catalog-static-1')" class="ui-card-row flex flex-wrap items-start justify-between gap-3">
      <div class="space-y-1 text-sm" role="status">
        <p style="color: var(--text-primary)">{{ summary }}</p>
        <p v-if="enabled && status?.success !== false" class="text-xs" style="color: var(--text-muted)">
          {{ status?.checking ? t("settings.catalog.last_checked_now", { time: formatCatalogTime(status?.last_check) }) : t("settings.catalog.last_checked", { time: formatCatalogTime(status?.last_check) }) }}
        </p>
      </div>
      <button class="ui-card-btn" :aria-label="(status?.checking ? t('settings.catalog.checking_game_catalog') : t('settings.catalog.check_again_game_catalog'))" :disabled="!enabled || status?.checking || !status" @click="checkNow">
        {{ status?.checking ? t("settings.catalog.checking") : t("settings.catalog.check_again") }}
      </button>
    </div>

    <p data-settings-row="catalog-static-2" data-settings-bound v-show="settingsRowVisible('catalog-static-2')" v-if="enabled && status?.last_error" class="settings-row-attached text-xs" role="alert" style="color: var(--danger-text)">
      {{ t("settings.catalog.last_check_failed", { last_error: status.last_error }) }}
    </p>

    <SettingRow data-settings-row="catalog-optional" data-settings-bound v-show="settingsRowVisible('catalog-optional')"
      :data-keywords="searchWords('settings.catalog_optional.keywords', 'settings.catalog_optional.label')"
      :label="t('settings.catalog_optional.label')" control-id="catalog-optional"
      :help="t('settings.catalog_optional.help')"
      :save-state="optionalSave.state.value" :save-error="optionalSave.error.value" :save-retry="optionalSave.retry.value">
      <label class="relative inline-flex items-center cursor-pointer shrink-0">
        <input
          id="catalog-optional"
          type="checkbox"
          role="switch"
          :checked="optionalOn"
          :disabled="optionalSaving || removingOptional || !status || !enabled"
          class="sr-only peer"
          :aria-label="t('settings.catalog_optional.download_optional_catalog_data')"
          @change="toggleOptional"
        />
        <div class="ui-toggle"></div>
      </label>
    </SettingRow>

    <div data-settings-row="catalog-optional-status" data-settings-bound v-show="settingsRowVisible('catalog-optional-status')"
      v-if="enabled && status?.success !== false && (optionalOn || optionalBytes > 0)"
      :data-keywords="searchWords('settings.catalog_optional_status.keywords')"
      class="settings-row-attached flex flex-wrap items-center justify-between gap-3">
      <p class="text-xs" role="status" style="color: var(--text-muted)">{{ optionalSummary }}</p>
      <button v-if="optionalBytes > 0" class="ui-card-btn" :aria-label="(removingOptional ? t('settings.catalog_optional_status.removing_optional_catalog_data') : t('settings.catalog_optional_status.remove_optional_catalog_data'))" :disabled="removingOptional" @click="removeOptional">
        {{ removingOptional ? t("settings.catalog_optional_status.removing") : t("common.button.remove") }}
      </button>
    </div>

    <p data-settings-row="catalog-optional-error" data-settings-bound v-show="settingsRowVisible('catalog-optional-error')"
      v-if="enabled && optionalError" class="settings-row-attached text-xs" role="alert" style="color: var(--danger-text)">
      {{ t("settings.catalog_optional_error.last_optional_data_download_failed", { optional_error: optionalError }) }}
    </p>

    <table data-settings-row="catalog-static-3" data-settings-bound v-show="settingsRowVisible('catalog-static-3')" v-if="enabled && sources.length" class="catalog-table w-full text-xs">
      <thead>
        <tr>
          <th scope="col">{{ t("settings.catalog.source") }}</th>
          <th scope="col" class="text-right">{{ t("settings.catalog.entries") }}</th>
          <th scope="col" class="text-right">{{ t("settings.catalog.updated") }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="line in sources" :key="line.key">
          <td>{{ line.label }}</td>
          <td class="text-right tabular-nums">{{ line.count }}</td>
          <td class="text-right">{{ line.updated }}</td>
        </tr>
      </tbody>
    </table>

    <p data-settings-row="catalog-static-4" data-settings-bound v-show="settingsRowVisible('catalog-static-4')" class="text-xs" style="color: var(--text-muted)">
      <TText name="settings.catalog.vndb_data_comes"><template #link="{ text }"><a href="https://vndb.org/" @click.prevent="api.openInBrowser('https://vndb.org/')">{{ text }}</a></template><template #link2="{ text }"><a
        href="https://opendatacommons.org/licenses/odbl/1-0/"
        @click.prevent="api.openInBrowser('https://opendatacommons.org/licenses/odbl/1-0/')"
      >{{ text }}</a></template></TText>
    </p>
  </SettingsGroup>
</template>

<style scoped>
.catalog-table { border-collapse: collapse; color: var(--text-secondary); }
.catalog-table th { color: var(--text-muted); font-weight: 600; text-align: left; padding: 0.35rem 0.5rem; border-bottom: 1px solid var(--border); }
.catalog-table th.text-right { text-align: right; }
.catalog-table td { padding: 0.35rem 0.5rem; border-bottom: 1px solid var(--border); }
.catalog-table tr:last-child td { border-bottom: none; }
a { color: var(--brand); text-decoration: underline; }
</style>

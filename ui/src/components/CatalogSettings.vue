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
import { repeatChange } from '../utils/saveError';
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
  if (!next && !confirmed && !(await confirmAction({ title: 'Turn off catalog', message: 'Turn off the game catalog? wLib stops downloading it and deletes the local catalog and its optional data.', confirmLabel: 'Turn off', danger: true }))) {
    input.checked = true;
    return;
  }
  saving.value = true;
  const saved = await saveStatus.run(async () => {
    const result = await api.saveSettings({ catalog_enabled: next });
    if (!result.success) throw new Error(result.error || 'Could not save the catalog setting.');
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
    if (!result.success) throw new Error(result.error || 'Could not save the optional data setting.');
  }, repeatChange(event, toggleOptional));
  if (!saved) input.checked = !next;
  optionalSaving.value = false;
  await refresh();
};

const removeOptional = async () => {
  const size = formatSize(optionalBytes.value);
  if (!(await confirmAction({
    title: 'Remove optional catalog data',
    message: `Remove ${size} of optional catalog data? wLib turns the download off. The game catalog, your covers and your screenshots stay.`,
    confirmLabel: 'Remove',
    danger: true,
  }))) return;
  removingOptional.value = true;
  try {
    const result = await api.removeCatalogOptionalData();
    if (!result.success) throw new Error(result.error || 'Could not remove the optional catalog data.');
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
    if (!result.success) throw new Error(result.error || 'Could not check the catalog.');
    status.value = { ...result, checking: true };
  } catch (e) {
    notifyError(e instanceof Error ? e.message : String(e));
  }
  await refresh();
};

useSettingsGroupLoad('Game catalog', async () => {
  await refresh();
  if (!disposed && !status.value?.success) throw new Error(status.value?.error || 'Catalog status was empty');
});
onUnmounted(() => { disposed = true; if (timer) clearTimeout(timer); });
</script>

<template>
  <SettingsGroup id="catalog" title="Game catalog" :summary="groupSummary.text" :attention="groupSummary.attention">
    <SettingRow data-settings-row="catalog-static-0" data-settings-bound v-show="settingsRowVisible('catalog-static-0')"
      label="Download the game catalog" control-id="catalog-enabled"
      help="Search games across all eight sources. wLib checks for catalog updates every six hours without sending your library data."
      :save-state="saveStatus.state.value" :save-error="saveStatus.error.value" :save-retry="saveStatus.retry.value">
      <label class="relative inline-flex items-center cursor-pointer shrink-0">
        <input
          id="catalog-enabled"
          type="checkbox"
          role="switch"
          :checked="enabled"
          :disabled="saving || !status"
          class="sr-only peer"
          aria-label="Download the game catalog"
          @change="toggle($event)"
        />
        <div class="ui-toggle"></div>
      </label>
    </SettingRow>

    <div data-settings-row="catalog-static-1" data-settings-bound v-show="settingsRowVisible('catalog-static-1')" class="ui-card-row flex flex-wrap items-start justify-between gap-3">
      <div class="space-y-1 text-sm" role="status">
        <p style="color: var(--text-primary)">{{ summary }}</p>
        <p v-if="enabled && status?.success !== false" class="text-xs" style="color: var(--text-muted)">
          Last checked: {{ formatCatalogTime(status?.last_check) }}<span v-if="status?.checking"> · checking now…</span>
        </p>
      </div>
      <button class="ui-card-btn" :aria-label="`${status?.checking ? 'Checking…' : 'Check again'}: Game catalog`" :disabled="!enabled || status?.checking || !status" @click="checkNow">
        {{ status?.checking ? 'Checking…' : 'Check again' }}
      </button>
    </div>

    <p data-settings-row="catalog-static-2" data-settings-bound v-show="settingsRowVisible('catalog-static-2')" v-if="enabled && status?.last_error" class="settings-row-attached text-xs" role="alert" style="color: var(--danger-text)">
      Last check failed: {{ status.last_error }}
    </p>

    <SettingRow data-settings-row="catalog-optional" data-settings-bound v-show="settingsRowVisible('catalog-optional')"
      data-keywords="optional extra gallery screenshots itch.io steam dlsite vndb releases engines translations artwork package download remove disk space"
      label="Download optional catalog data" control-id="catalog-optional"
      help="Download links to itch.io screenshots, Steam artwork and screenshots, DLsite samples and VNDB screenshots, and VNDB release facts (languages, engines, publishers). Turning this off removes them and keeps the game catalog."
      :save-state="optionalSave.state.value" :save-error="optionalSave.error.value" :save-retry="optionalSave.retry.value">
      <label class="relative inline-flex items-center cursor-pointer shrink-0">
        <input
          id="catalog-optional"
          type="checkbox"
          role="switch"
          :checked="optionalOn"
          :disabled="optionalSaving || removingOptional || !status || !enabled"
          class="sr-only peer"
          aria-label="Download optional catalog data"
          @change="toggleOptional"
        />
        <div class="ui-toggle"></div>
      </label>
    </SettingRow>

    <div data-settings-row="catalog-optional-status" data-settings-bound v-show="settingsRowVisible('catalog-optional-status')"
      v-if="enabled && status?.success !== false && (optionalOn || optionalBytes > 0)"
      data-keywords="optional catalog data remove gallery"
      class="settings-row-attached flex flex-wrap items-center justify-between gap-3">
      <p class="text-xs" role="status" style="color: var(--text-muted)">{{ optionalSummary }}</p>
      <button v-if="optionalBytes > 0" class="ui-card-btn" :aria-label="`${removingOptional ? 'Removing…' : 'Remove'} optional catalog data`" :disabled="removingOptional" @click="removeOptional">
        {{ removingOptional ? 'Removing…' : 'Remove' }}
      </button>
    </div>

    <p data-settings-row="catalog-optional-error" data-settings-bound v-show="settingsRowVisible('catalog-optional-error')"
      v-if="enabled && optionalError" class="settings-row-attached text-xs" role="alert" style="color: var(--danger-text)">
      Last optional data download failed: {{ optionalError }}
    </p>

    <table data-settings-row="catalog-static-3" data-settings-bound v-show="settingsRowVisible('catalog-static-3')" v-if="enabled && sources.length" class="catalog-table w-full text-xs">
      <thead>
        <tr>
          <th scope="col">Source</th>
          <th scope="col" class="text-right">Entries</th>
          <th scope="col" class="text-right">Updated</th>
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
      VNDB data comes from
      <a href="https://vndb.org/" @click.prevent="api.openInBrowser('https://vndb.org/')">The Visual Novel Database</a>
      and is available under the
      <a
        href="https://opendatacommons.org/licenses/odbl/1-0/"
        @click.prevent="api.openInBrowser('https://opendatacommons.org/licenses/odbl/1-0/')"
      >Open Database License</a>.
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

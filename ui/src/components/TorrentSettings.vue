<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, ref } from "vue";
import { api, type SettingsPayload, type TorrentSeedMode } from "../services/api";
import { useSettingsRowVisibility } from "../utils/settingsVisibility";
import { notifyError } from "../utils/toast";
import { useSaveStatus } from "../composables/useSaveStatus";
import { useSettingsGroupLoad } from "../composables/useSettingsGroupLoad";
import { searchWords, t } from "../i18n";
import { repeatChange } from "../utils/saveError";
import FieldSaveFeedback from "./FieldSaveFeedback.vue";
import SettingRow from "./settings/SettingRow.vue";
import SettingsGroup from "./settings/SettingsGroup.vue";
import { limitInMebibytes } from "../utils/downloadQueue";
import { torrentsSummary } from "../utils/settingsSummary";
import { parseTorrentField, SEED_MODE_OPTIONS, torrentFieldKey, torrentFieldText, type TorrentField } from "../utils/torrentSettings";

const settingsRowVisible = useSettingsRowVisibility();

const seedMode = ref<TorrentSeedMode>("ask");
const portMapping = ref(false);
const watchFolder = ref("");
// What the field shows: the saved folder, or the one that could not be saved.
const watchDraft = ref("");
const text = ref<Record<TorrentField, string>>({ ratio: "1", hours: "", upload: "" });
const errors = ref<Record<TorrentField, string>>({ ratio: "", hours: "", upload: "" });

const { loaded, failed } = useSettingsGroupLoad("settings.torrents.title", async () => {
  const data = await api.getSettings();
  if (!data) throw new Error("Settings response was empty");
  seedMode.value = data.torrent_seed_mode;
  portMapping.value = data.torrent_port_mapping;
  watchFolder.value = watchDraft.value = data.torrent_watch_folder || "";
  text.value = {
    ratio: torrentFieldText(data.torrent_seed_ratio),
    hours: torrentFieldText(data.torrent_seed_hours),
    upload: torrentFieldText(data.torrent_upload_limit_kib),
  };
});

const summary = computed(() => torrentsSummary(loaded.value, failed.value, seedMode.value, watchFolder.value));

// One save status per row: "Saving…", "Saved" or the error shows on that row.
const status = {
  mode: useSaveStatus(),
  limits: useSaveStatus(),
  watch: useSaveStatus(),
  upload: useSaveStatus(),
  ports: useSaveStatus(),
};

const save = (rowStatus: ReturnType<typeof useSaveStatus>, payload: SettingsPayload, again: () => unknown): Promise<boolean> => rowStatus.run(async () => {
  const result = await api.saveSettings(payload);
  if (!result.success) throw new Error(result.error || t("frame.unknown_error"));
}, again);

const saveMode = async (event: Event) => {
  const value = (event.target as HTMLSelectElement).value as TorrentSeedMode;
  const previous = seedMode.value;
  seedMode.value = value;
  if (!(await save(status.mode, { torrent_seed_mode: value }, repeatChange(event, saveMode)))) seedMode.value = previous;
};

const savePortMapping = async (event: Event) => {
  const value = (event.target as HTMLInputElement).checked;
  const previous = portMapping.value;
  portMapping.value = value;
  if (!(await save(status.ports, { torrent_port_mapping: value }, repeatChange(event, savePortMapping)))) portMapping.value = previous;
};

const saveWatchFolder = async (value: string) => {
  watchDraft.value = value;
  if (await save(status.watch, { torrent_watch_folder: value }, () => saveWatchFolder(value))) watchFolder.value = watchDraft.value = value.trim();
};

const browseWatchFolder = async () => {
  try {
    const picked = await api.browseDirectory(watchFolder.value);
    if (picked) await saveWatchFolder(picked);
  } catch (error) {
    notifyError(t("settings.torrents.no_folder_picker", { reason: error instanceof Error ? error.message : String(error) }));
  }
};

const commitWatchFolder = (event: Event) => { void saveWatchFolder((event.target as HTMLInputElement).value); };

const commit = async (field: TorrentField) => {
  // The two seeding limits share a row and its status, so they save together:
  // "Saved" is then true for both, also after one of them failed before.
  const payload: Record<string, number | string> = {};
  for (const name of field === "upload" ? [field] : (["ratio", "hours"] as const)) {
    const parsed = parseTorrentField(name, text.value[name]);
    errors.value[name] = parsed.error;
    if (parsed.value !== null) payload[torrentFieldKey(name)] = parsed.value;
  }
  if (errors.value[field]) return;
  // A failed save keeps what the user typed, so "Try again" can send it.
  await save(field === "upload" ? status.upload : status.limits, payload as SettingsPayload, () => commit(field));
};
</script>

<template>
  <SettingsGroup id="torrents" :title="t('settings.torrents.title')" :data-keywords="searchWords('', 'settings.torrents.title')" :summary="summary.text" :attention="summary.attention">
    <SettingRow data-settings-row="torrents-seed-mode" :data-keywords="searchWords('settings.torrents_seed_mode.keywords', 'settings.torrents_seed_mode.label')" data-settings-bound v-show="settingsRowVisible('torrents-seed-mode')"
      :label="t('settings.torrents_seed_mode.label')" control-id="torrent-seed-mode" :help="t('settings.torrents_seed_mode.help')"
      :save-state="status.mode.state.value" :save-error="status.mode.error.value" :save-retry="status.mode.retry.value">
      <select id="torrent-seed-mode" class="settings-input" :value="seedMode" :disabled="!loaded" @change="saveMode">
        <option v-for="option in SEED_MODE_OPTIONS" :key="option.value" :value="option.value">{{ option.label }}</option>
      </select>
    </SettingRow>

    <SettingRow data-settings-row="torrents-seed-limits" :data-keywords="searchWords('settings.torrents_seed_limits.keywords', 'settings.torrents_seed_limits.label')" data-settings-bound v-show="settingsRowVisible('torrents-seed-limits')"
      layout="stacked" :label="t('settings.torrents_seed_limits.label')" :help="t('settings.torrents_seed_limits.help')"
      :save-state="status.limits.state.value" :save-error="status.limits.error.value" :save-retry="status.limits.retry.value">
      <div class="grid gap-3 sm:grid-cols-2">
        <div>
          <label for="torrent-seed-ratio" class="settings-field-label">{{ t("settings.torrents_seed_limits.stop_at_ratio") }}</label>
          <input id="torrent-seed-ratio" v-model="text.ratio" inputmode="decimal" class="settings-input w-full mt-1" :placeholder="t('settings.torrents_seed_limits.no_limit')" :disabled="!loaded" :aria-invalid="!!errors.ratio" :aria-describedby="errors.ratio ? 'torrent-ratio-problem' : undefined" @change="commit('ratio')" />
          <p v-if="errors.ratio" id="torrent-ratio-problem" class="save-status-error mt-1" role="alert">{{ errors.ratio }}</p>
        </div>
        <div>
          <label for="torrent-seed-hours" class="settings-field-label">{{ t("settings.torrents_seed_limits.stop_after_hours") }}</label>
          <input id="torrent-seed-hours" v-model="text.hours" inputmode="decimal" class="settings-input w-full mt-1" :placeholder="t('settings.torrents_seed_limits.no_limit')" :disabled="!loaded" :aria-invalid="!!errors.hours" :aria-describedby="errors.hours ? 'torrent-hours-problem' : undefined" @change="commit('hours')" />
          <p v-if="errors.hours" id="torrent-hours-problem" class="save-status-error mt-1" role="alert">{{ errors.hours }}</p>
        </div>
      </div>
    </SettingRow>

    <SettingRow data-settings-row="torrents-watch-folder" :data-keywords="searchWords('settings.torrents_watch_folder.keywords', 'settings.torrents_watch_folder.label')" data-settings-bound v-show="settingsRowVisible('torrents-watch-folder')"
      layout="stacked" :label="t('settings.torrents_watch_folder.label')" control-id="torrent-watch-folder"
      :help="t('settings.torrents_watch_folder.help')"
      :save-state="status.watch.state.value" :save-error="status.watch.error.value" :save-retry="status.watch.retry.value">
      <div class="settings-field-line">
        <input id="torrent-watch-folder" :value="watchDraft" class="settings-input" :placeholder="t('settings.torrents_watch_folder.not_set')" spellcheck="false" :disabled="!loaded" :aria-invalid="!!status.watch.error.value" aria-describedby="torrent-watch-folder-warning" @change="commitWatchFolder" />
        <button class="ui-card-btn" :aria-label="t('settings.torrents_watch_folder.browse_for_the_watch_folder')" :disabled="!loaded" @click="browseWatchFolder">{{ t("common.button.browse") }}</button>
        <button v-if="watchFolder" class="ui-card-btn" :aria-label="t('settings.torrents_watch_folder.clear_the_watch_folder')" :disabled="!loaded" @click="saveWatchFolder('')">{{ t("common.button.clear") }}</button>
      </div>
      <template #after>
        <p id="torrent-watch-folder-warning" class="text-xs" style="color:var(--warning-text)">{{ t("settings.torrents_watch_folder.torrent_files_and_magnet_links") }}</p>
      </template>
    </SettingRow>

    <SettingRow data-settings-row="torrents-network" :data-keywords="searchWords('settings.torrents_network.keywords', 'settings.torrents_network.label')" data-settings-bound v-show="settingsRowVisible('torrents-network')"
      layout="stacked" :label="t('settings.torrents_network.label')" :help="t('settings.torrents_network.help')">
      <div class="space-y-3">
        <div class="grid gap-3 sm:grid-cols-2">
          <div>
            <div class="flex items-center justify-between gap-2">
              <label for="torrent-upload-limit" class="settings-field-label">{{ t("settings.torrents_network.upload_limit_ki_b_s") }}</label>
              <FieldSaveFeedback part="status" :state="status.upload.state.value" :error="status.upload.error.value" />
            </div>
            <input id="torrent-upload-limit" data-saves-itself v-model="text.upload" inputmode="numeric" class="settings-input w-full mt-1" :placeholder="t('settings.torrents_network.no_limit')" :disabled="!loaded" :aria-invalid="!!errors.upload || !!status.upload.error.value" :aria-describedby="errors.upload ? 'torrent-upload-problem' : 'torrent-upload-size'" @change="commit('upload')" />
            <p v-if="errors.upload" id="torrent-upload-problem" class="save-status-error mt-1" role="alert">{{ errors.upload }}</p>
            <p v-else id="torrent-upload-size" class="text-xs mt-1" style="color:var(--text-muted)" data-testid="torrent-upload-size">{{ t("settings.torrents_network.1024_ki_b_s", { size: limitInMebibytes(text.upload.trim() || 0) }) }}</p>
            <FieldSaveFeedback part="error" class="mt-1" :state="status.upload.state.value" :error="status.upload.error.value" :retry="status.upload.retry.value" :subject="t('settings.torrents_network.upload_limit')" />
          </div>
        </div>
        <div class="space-y-1">
          <label class="settings-switch-line">
            <span class="min-w-0">
              <span class="text-sm font-medium block" style="color:var(--text-primary)">{{ t("settings.torrents_network.ask_my_router_to_open") }}</span>
              <span id="torrent-port-mapping-help" class="settings-note text-xs block mt-1" style="color:var(--text-muted)">{{ t("settings.torrents_network.lets_other_peoples_torrent_apps") }}</span>
            </span>
            <span class="flex items-center gap-3 shrink-0">
              <FieldSaveFeedback part="status" class="save-status-slot" :state="status.ports.state.value" :error="status.ports.error.value" />
              <span class="relative inline-flex">
                <input type="checkbox" role="switch" data-saves-itself :checked="portMapping" :disabled="!loaded" class="sr-only peer" :aria-label="t('settings.torrents_network.ask_my_router_to_open')" aria-describedby="torrent-port-mapping-help" :aria-invalid="status.ports.error.value ? 'true' : undefined" @change="savePortMapping" />
                <span class="ui-toggle"></span>
              </span>
            </span>
          </label>
          <FieldSaveFeedback part="error" :state="status.ports.state.value" :error="status.ports.error.value" :retry="status.ports.retry.value" :subject="t('settings.torrents_network.ask_my_router_to_open')" />
        </div>
      </div>
    </SettingRow>
  </SettingsGroup>
</template>

<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// Settings → Running games → EasyRPG Player: where the player is, the
// official download on the user's click, the player path and the RTP folders.
import { computed, onUnmounted, ref } from "vue";
import { IconFolderOpen } from "@tabler/icons-vue";
import PathStatus from "../PathStatus.vue";
import SettingRow from "./SettingRow.vue";
import SettingsGroup from "./SettingsGroup.vue";
import SettingsHelpLink from "./SettingsHelpLink.vue";
import { useFieldAutosave } from "../../composables/useFieldAutosave";
import { useSettingsGroupLoad } from "../../composables/useSettingsGroupLoad";
import { searchWords, t } from "../../i18n";
import { api, type EasyRpgInstallStatus, type EasyRpgStatus } from "../../services/api";
import { loadingSummary } from "../../utils/settingsSummary";
import { useSettingsRowVisibility } from "../../utils/settingsVisibility";
import { errorReason, notify, notifyError } from "../../utils/toast";

const props = defineProps<{ windows: boolean }>();

type PathKey = "easyrpg_player_path" | "easyrpg_rtp_2000" | "easyrpg_rtp_2003";
const settingsRowVisible = useSettingsRowVisibility();
const loaded = ref(false);
const status = ref<EasyRpgStatus | null>(null);
const job = ref<EasyRpgInstallStatus | null>(null);
const playerPath = ref("");
const rtp2000 = ref("");
const rtp2003 = ref("");
let pollTimer: ReturnType<typeof setTimeout> | null = null;
let disposed = false;

const refresh = async () => {
  try {
    status.value = await api.getEasyrpgStatus();
  } catch (error) {
    console.error("EasyRPG status failed", error);
  }
};

const makeSave = (key: PathKey, value: typeof playerPath) => useFieldAutosave({
  value,
  enabled: () => loaded.value,
  save: async (submitted) => {
    const path = submitted.trim();
    const result = await api.saveSettings({ [key]: path });
    if (!result?.success) throw new Error(result?.error || t("settings.save_failed"));
    if (key === "easyrpg_player_path") void refresh();
    return path;
  },
});
const playerSave = makeSave("easyrpg_player_path", playerPath);
const rtp2000Save = makeSave("easyrpg_rtp_2000", rtp2000);
const rtp2003Save = makeSave("easyrpg_rtp_2003", rtp2003);

const { failed } = useSettingsGroupLoad("settings.easyrpg.title", async () => {
  // Retry after a failed status read must not replace a path typed since.
  if (!loaded.value) {
    const settings = await api.getSettings();
    if (!settings) throw new Error("Settings response was empty");
    playerPath.value = settings.easyrpg_player_path || "";
    rtp2000.value = settings.easyrpg_rtp_2000 || "";
    rtp2003.value = settings.easyrpg_rtp_2003 || "";
    playerSave.resetSaved(playerPath.value);
    rtp2000Save.resetSaved(rtp2000.value);
    rtp2003Save.resetSaved(rtp2003.value);
    loaded.value = true;
  }
  status.value = await api.getEasyrpgStatus();
  const current = await api.getEasyrpgInstallStatus().catch(() => null);
  if (current?.state === "running") { job.value = current; void poll(); }
});
onUnmounted(() => { disposed = true; if (pollTimer) clearTimeout(pollTimer); });

const poll = async () => {
  if (disposed) return;
  const current = await api.getEasyrpgInstallStatus().catch(() => null);
  if (!current) return;
  job.value = current;
  if (current.state === "running") {
    pollTimer = setTimeout(() => { void poll(); }, 400);
    return;
  }
  await refresh();
  if (current.state === "done") notify(t("settings.easyrpg.easy_rpg_player_is_installed"), "success", t("settings.easyrpg.easy_rpg_player"));
};

const installing = computed(() => job.value?.state === "running");
const install = async () => {
  if (installing.value) return;
  try {
    const result = await api.installEasyrpg();
    if (!result.success) throw new Error(result.error || t("settings.easyrpg.could_not_start_the_install"));
    job.value = { state: "running", stage: t("settings.easyrpg.starting"), done: 0, total: 0, error: "", path: "" };
    void poll();
  } catch (error) {
    notifyError(errorReason(error), t("settings.easyrpg.could_not_install_easy_rpg"));
  }
};

const summary = computed(() => {
  if (installing.value) return { text: t("settings.easyrpg.installing"), attention: false };
  return loadingSummary(!!status.value, failed.value) ?? { text: status.value?.available ? t("settings.easyrpg.ready") : t("settings.easyrpg.not_available"), attention: false };
});

const progressText = computed(() => {
  const current = job.value;
  if (!current || current.state !== "running") return "";
  if (current.total > 0) return t("settings.easyrpg.stage_percent", { stage: current.stage, percent: Math.round((current.done / current.total) * 100) });
  return current.stage;
});

const statusText = computed(() => {
  const value = status.value;
  if (!value) return failed.value ? t("settings.easyrpg.could_not_check") : t("settings.easyrpg.checking");
  if (!value.available) return value.reason || t("settings.easyrpg.easy_rpg_player_is_not_installed");
  if (value.source === "settings") return t("settings.easyrpg.uses_the_program_set_below");
  if (value.source === "host") return t("settings.easyrpg.uses_easy_rpg_player_installed");
  return t("settings.easyrpg.uses_the_copy_wlib_installed", { version: value.version });
});

const browsePlayer = async () => {
  const path = await api.browseFile(playerPath.value);
  if (path) { playerPath.value = path; void playerSave.commit(); }
};
const browseFolder = async (target: typeof rtp2000, save: typeof rtp2000Save) => {
  const path = await api.browseDirectory(target.value);
  if (path) { target.value = path; void save.commit(); }
};

const rtpRows = computed(() => [
  { key: "easyrpg_rtp_2000" as const, row: "easyrpg-rtp-2000", name: "settings.easyrpg.rpgmaker_2000_rtp_folder" as const, label: t("settings.easyrpg.rpgmaker_2000_rtp_folder"), model: rtp2000, save: rtp2000Save, placeholder: t("settings.easyrpg.not_set"), help: t("settings.easyrpg.only_for_games_that_need") },
  { key: "easyrpg_rtp_2003" as const, row: "easyrpg-rtp-2003", name: "settings.easyrpg.rpgmaker_2003_rtp_folder" as const, label: t("settings.easyrpg.rpgmaker_2003_rtp_folder"), model: rtp2003, save: rtp2003Save, placeholder: status.value?.rtp_2003_default ? t("settings.easyrpg.auto") : t("settings.easyrpg.not_set"), help: props.windows ? t("settings.easyrpg.only_for_games_that_need") : (status.value?.rtp_2003_default ? t("settings.easyrpg.only_for_games_that_need_rtp", { rtp_2003_default: status.value.rtp_2003_default }) : t("settings.easyrpg.only_for_games_that_need_rtp_files")) },
]);
</script>

<template>
  <SettingsGroup id="easyrpg" :title="t('settings.easyrpg.title')" :summary="summary.text" :attention="summary.attention" :data-keywords="searchWords('settings.easyrpg.keywords', 'settings.easyrpg.title')">
    <template #description>
      <template v-if="windows">{{ t("settings.easyrpg.runs_rpgmaker_2000_and_2003") }}</template>
      <template v-else>{{ t("settings.easyrpg.runs_rpgmaker_2000_and_2003_games") }}</template>
    </template>
    <template #actions><SettingsHelpLink page="Launching-Games" anchor="easyrpg-player-rpg-maker-2000-and-2003" /></template>
    <SettingRow data-settings-row="easyrpg-status" data-settings-bound :data-keywords="searchWords('settings.easyrpg_status.keywords', 'settings.easyrpg_status.label')"
      v-show="settingsRowVisible('easyrpg-status')" layout="stacked" :label="t('settings.easyrpg_status.label')">
      <template #actions>
        <button v-if="status && !status.available && (status.can_install || installing)" type="button" class="ui-card-btn shrink-0"
          :disabled="installing" data-testid="easyrpg-install" @click="install">{{ installing ? t("settings.easyrpg_status.installing") : t("settings.easyrpg_status.install", { pinned_version: status.pinned_version }) }}</button>
      </template>
      <div class="space-y-1 text-sm" data-testid="easyrpg-status">
        <p :style="{ color: status?.available ? 'var(--success-text)' : 'var(--text-secondary)' }">{{ statusText }}</p>
        <p v-if="status?.available" class="text-xs font-mono break-all" style="color: var(--text-muted)">{{ status.path }}</p>
        <p v-if="progressText" class="text-xs" role="status" style="color: var(--text-secondary)">{{ progressText }}</p>
        <p v-if="job?.state === 'error'" class="text-xs" role="alert" style="color: var(--danger-text)">{{ job.error }}</p>
        <p v-if="status && !status.available && status.can_install && !windows" class="text-xs" style="color: var(--text-muted)">
          {{ t("settings.easyrpg_status.install_downloads_the_official_build") }}
        </p>
        <p v-if="!windows" class="text-xs" style="color: var(--text-muted)">{{ t("settings.easyrpg_status.flatpak_version_of_easy_rpg") }}</p>
      </div>
    </SettingRow>
    <SettingRow data-settings-row="easyrpg-player-path" data-settings-bound :data-keywords="searchWords('settings.easyrpg_player_path.keywords', 'settings.easyrpg_player_path.label')"
      v-show="settingsRowVisible('easyrpg-player-path')" layout="stacked" :label="t('settings.easyrpg_player_path.label')" control-id="settings-easyrpg-player-path"
      :help="t('settings.easyrpg_player_path.help')" :save-state="playerSave.state.value" :save-error="playerSave.error.value" :save-retry="playerSave.retry.value">
      <div class="settings-field-line">
        <input id="settings-easyrpg-player-path" v-model="playerPath" type="text" class="settings-input font-mono" :disabled="!loaded"
          :placeholder="t('settings.easyrpg_player_path.auto')" autocomplete="off" spellcheck="false"
          data-testid="settings-easyrpg-player-path" @blur="void playerSave.commit()" @keydown.enter.prevent="void playerSave.commit()" />
        <button type="button" class="ui-card-btn" :aria-label="t('settings.easyrpg_player_path.browse_for_the_easy_rpg')" :disabled="!loaded" @click="browsePlayer"><IconFolderOpen class="w-3.5 h-3.5" aria-hidden="true" />{{ t("common.button.browse") }}</button>
      </div>
      <PathStatus :path="playerPath" kind="file" />
    </SettingRow>
    <SettingRow v-for="row in rtpRows" :key="row.key" :data-settings-row="row.row" :data-keywords="searchWords('settings.easyrpg.rtp_keywords', row.name)" data-settings-bound
      v-show="settingsRowVisible(row.row)" layout="stacked" :label="row.label" :control-id="`settings-${row.key}`" :help="row.help"
      :save-state="row.save.state.value" :save-error="row.save.error.value" :save-retry="row.save.retry.value">
      <div class="settings-field-line">
        <input :id="`settings-${row.key}`" v-model="row.model.value" type="text" class="settings-input font-mono" :disabled="!loaded"
          :placeholder="row.placeholder" autocomplete="off" spellcheck="false" :data-testid="`settings-${row.key}`"
          @blur="void row.save.commit()" @keydown.enter.prevent="void row.save.commit()" />
        <button type="button" class="ui-card-btn" :aria-label="t('settings.easyrpg.browse', { row: row.label })" :disabled="!loaded" @click="browseFolder(row.model, row.save)"><IconFolderOpen class="w-3.5 h-3.5" aria-hidden="true" />{{ t("common.button.browse") }}</button>
      </div>
      <PathStatus :path="row.model.value" kind="dir" />
    </SettingRow>
  </SettingsGroup>
</template>

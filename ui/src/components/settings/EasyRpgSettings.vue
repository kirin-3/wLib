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
    if (!result?.success) throw new Error(result?.error || "Could not save setting.");
    if (key === "easyrpg_player_path") void refresh();
    return path;
  },
});
const playerSave = makeSave("easyrpg_player_path", playerPath);
const rtp2000Save = makeSave("easyrpg_rtp_2000", rtp2000);
const rtp2003Save = makeSave("easyrpg_rtp_2003", rtp2003);

const { failed } = useSettingsGroupLoad("EasyRPG Player", async () => {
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
  if (current.state === "done") notify("EasyRPG Player is installed.", "success", "EasyRPG Player");
};

const installing = computed(() => job.value?.state === "running");
const install = async () => {
  if (installing.value) return;
  try {
    const result = await api.installEasyrpg();
    if (!result.success) throw new Error(result.error || "Could not start the install.");
    job.value = { state: "running", stage: "Starting…", done: 0, total: 0, error: "", path: "" };
    void poll();
  } catch (error) {
    notifyError(errorReason(error), "Could not install EasyRPG Player");
  }
};

const summary = computed(() => {
  if (installing.value) return { text: "Installing…", attention: false };
  return loadingSummary(!!status.value, failed.value) ?? { text: status.value?.available ? "Ready" : "Not available", attention: false };
});

const progressText = computed(() => {
  const current = job.value;
  if (!current || current.state !== "running") return "";
  if (current.total > 0) return `${current.stage} ${Math.round((current.done / current.total) * 100)} %`;
  return current.stage;
});

const statusText = computed(() => {
  const value = status.value;
  if (!value) return failed.value ? "Could not check for the player. Use Retry at the top of the page." : "Checking…";
  if (!value.available) return value.reason || "EasyRPG Player is not installed.";
  if (value.source === "settings") return "Uses the program set below.";
  if (value.source === "host") return "Uses EasyRPG Player installed on this computer.";
  return `Uses the copy wLib installed (version ${value.version}).`;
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
  { key: "easyrpg_rtp_2000" as const, row: "easyrpg-rtp-2000", label: "RPG Maker 2000 RTP folder", model: rtp2000, save: rtp2000Save, placeholder: "Not set", help: "Only for games that need RTP files they do not ship." },
  { key: "easyrpg_rtp_2003" as const, row: "easyrpg-rtp-2003", label: "RPG Maker 2003 RTP folder", model: rtp2003, save: rtp2003Save, placeholder: status.value?.rtp_2003_default ? "Auto" : "Not set", help: props.windows ? "Only for games that need RTP files they do not ship." : `Only for games that need RTP files they do not ship. Leave empty to use the one in the default Wine prefix${status.value?.rtp_2003_default ? ` (${status.value.rtp_2003_default})` : ", when it is installed there"}.` },
]);
</script>

<template>
  <SettingsGroup id="easyrpg" title="EasyRPG Player" :summary="summary.text" :attention="summary.attention" data-keywords="easyrpg rpg maker 2000 2003 rm2k rm2k3 rtp player">
    <template #description>
      <template v-if="windows">Runs RPG Maker 2000 and 2003 games in place of RPG_RT.exe. Turn on "Play with EasyRPG" on a game's Launch tab.</template>
      <template v-else>Runs RPG Maker 2000 and 2003 games without Wine. Auto detect uses it when it is available.</template>
    </template>
    <template #actions><SettingsHelpLink page="Launching-Games" anchor="easyrpg-player-rpg-maker-2000-and-2003" /></template>
    <SettingRow data-settings-row="easyrpg-status" data-settings-bound data-keywords="install download official build"
      v-show="settingsRowVisible('easyrpg-status')" layout="stacked" label="Player">
      <template #actions>
        <button v-if="status && !status.available && (status.can_install || installing)" type="button" class="ui-card-btn shrink-0"
          :disabled="installing" data-testid="easyrpg-install" @click="install">{{ installing ? "Installing…" : `Install ${status.pinned_version}` }}</button>
      </template>
      <div class="space-y-1 text-sm" data-testid="easyrpg-status">
        <p :style="{ color: status?.available ? 'var(--success-text)' : 'var(--text-secondary)' }">{{ statusText }}</p>
        <p v-if="status?.available" class="text-xs font-mono break-all" style="color: var(--text-muted)">{{ status.path }}</p>
        <p v-if="progressText" class="text-xs" role="status" style="color: var(--text-secondary)">{{ progressText }}</p>
        <p v-if="job?.state === 'error'" class="text-xs" role="alert" style="color: var(--danger-text)">{{ job.error }}</p>
        <p v-if="status && !status.available && status.can_install && !windows" class="text-xs" style="color: var(--text-muted)">
          Install downloads the official build from easyrpg.org. Your distribution's easyrpg-player package also works and is found by itself.
        </p>
        <p v-if="!windows" class="text-xs" style="color: var(--text-muted)">The Flatpak version of EasyRPG Player is not used: it cannot run in wLib's sandbox.</p>
      </div>
    </SettingRow>
    <SettingRow data-settings-row="easyrpg-player-path" data-settings-bound data-keywords="player program path executable"
      v-show="settingsRowVisible('easyrpg-player-path')" layout="stacked" label="Player program" control-id="settings-easyrpg-player-path"
      help="Leave empty to find the player automatically." :save-state="playerSave.state.value" :save-error="playerSave.error.value" :save-retry="playerSave.retry.value">
      <div class="settings-field-line">
        <input id="settings-easyrpg-player-path" v-model="playerPath" type="text" class="settings-input font-mono" :disabled="!loaded"
          placeholder="Auto" autocomplete="off" spellcheck="false"
          data-testid="settings-easyrpg-player-path" @blur="void playerSave.commit()" @keydown.enter.prevent="void playerSave.commit()" />
        <button type="button" class="ui-card-btn" aria-label="Browse for the EasyRPG Player program" :disabled="!loaded" @click="browsePlayer"><IconFolderOpen class="w-3.5 h-3.5" aria-hidden="true" />Browse</button>
      </div>
      <PathStatus :path="playerPath" kind="file" />
    </SettingRow>
    <SettingRow v-for="row in rtpRows" :key="row.key" :data-settings-row="row.row" data-settings-bound data-keywords="rtp run time package folder"
      v-show="settingsRowVisible(row.row)" layout="stacked" :label="row.label" :control-id="`settings-${row.key}`" :help="row.help"
      :save-state="row.save.state.value" :save-error="row.save.error.value" :save-retry="row.save.retry.value">
      <div class="settings-field-line">
        <input :id="`settings-${row.key}`" v-model="row.model.value" type="text" class="settings-input font-mono" :disabled="!loaded"
          :placeholder="row.placeholder" autocomplete="off" spellcheck="false" :data-testid="`settings-${row.key}`"
          @blur="void row.save.commit()" @keydown.enter.prevent="void row.save.commit()" />
        <button type="button" class="ui-card-btn" :aria-label="`Browse for the ${row.label}`" :disabled="!loaded" @click="browseFolder(row.model, row.save)"><IconFolderOpen class="w-3.5 h-3.5" aria-hidden="true" />Browse</button>
      </div>
      <PathStatus :path="row.model.value" kind="dir" />
    </SettingRow>
  </SettingsGroup>
</template>

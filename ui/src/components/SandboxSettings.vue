<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { useSettingsRowVisibility } from "../utils/settingsVisibility";
import { confirmAction } from "../utils/confirm";
import { computed, onUnmounted, ref } from 'vue';
import { IconAlertTriangle, IconCircleCheck, IconCopy, IconDownload, IconExternalLink, IconLoader2, IconRefresh } from '@tabler/icons-vue';
import { api } from '../services/api';
import type { SandboxStatus, SandboxInstallInfo } from '../services/api';
import { networkDefaultSwitchState, sandboxStatusMessage } from '../utils/sandbox';
import { copyText } from '../utils/copyText';
import { errorReason, notify, notifyError, notifyUndo } from '../utils/toast';
import { useSaveStatus } from '../composables/useSaveStatus';
import { useSettingsGroupLoad } from '../composables/useSettingsGroupLoad';
import { gamesStore } from '../composables/useGamesStore';
import { searchWords, t, tCountPlain } from '../i18n';
import { repeatChange } from '../utils/saveError';
import { loadingSummary } from '../utils/settingsSummary';
import SettingRow from './settings/SettingRow.vue';
import SettingsGroup from './settings/SettingsGroup.vue';
import SettingsHelpLink from './settings/SettingsHelpLink.vue';

const emit = defineEmits<{ status: [status: SandboxStatus | null] }>();

const settingsRowVisible = useSettingsRowVisibility();

const status = ref<SandboxStatus | null>(null);
const info = ref<SandboxInstallInfo | null>(null);
const platform = ref('unsupported');
const defaultEnabled = ref(false);
const blockNetworkDefault = ref(false);
const customPath = ref('');
const busy = ref(false);
const installing = ref(false);
const error = ref('');
// The sandbox is optional: a missing tool only blocks games that use it. Warn when it is unusable,
// or when new games start sandboxed; otherwise show a neutral "Optional" state.
const summary = computed(() => {
  if (installing.value) return { text: t('settings.sandbox.installing'), attention: false };
  const loading = loadingSummary(loaded.value || !!status.value, failed.value);
  if (loading) return loading;
  const text = status.value?.status === 'missing' ? t('settings.sandbox.not_installed')
    : status.value?.status !== 'ready' ? t('settings.sandbox.unavailable')
      : defaultEnabled.value ? t('settings.sandbox.on_for_new_games') : t('settings.sandbox.ready_off_for_new_games');
  return { text, attention: statusTone.value === 'warn' };
});
const statusTone = computed(() => !status.value ? 'pending' : status.value.status === 'ready' ? 'ok'
  : status.value.status === 'unusable' || defaultEnabled.value ? 'warn' : 'optional');
const statusText = computed(() => {
  const text = sandboxStatusMessage(status.value);
  return statusTone.value === 'optional' ? t('settings.sandbox.optional_status', { status: text }) : text;
});
let timer: ReturnType<typeof setTimeout> | undefined;
let disposed = false;
const recheck = async () => { status.value = await api.recheckSandboxStatus(); emit('status', status.value); };
const poll = async () => {
  if (disposed) return;
  try {
    const progress = await api.getSandboxInstallStatus();
    if (disposed) return;
    installing.value = progress.running;
    error.value = progress.error;
    if (progress.running) timer = setTimeout(() => { void poll(); }, 1000);
    else await recheck();
  } catch (e) { error.value = String(e); installing.value = false; }
};
const install = async () => {
  if (!info.value) return;
  installing.value = true;
  try {
    const result = await api.installSandboxTool(info.value.tool);
    if (!result.success) throw new Error(result.error || t('settings.sandbox.could_not_install_sandbox_tool'));
    await poll();
  } catch (e) { installing.value = false; error.value = String(e); }
};
const defaultStatus = useSaveStatus();
const saveDefault = async (event: Event) => {
  const input = event.target as HTMLInputElement;
  const enabled = input.checked;
  busy.value = true;
  const saved = await defaultStatus.run(async () => {
    const result = await api.saveSettings({sandbox_new_games: enabled});
    if (!result.success) throw new Error(result.error || t('settings.save_failed'));
  }, repeatChange(event, saveDefault));
  if (saved) defaultEnabled.value = enabled;
  else input.checked = defaultEnabled.value;
  busy.value = false;
};
const networkDefaultStatus = useSaveStatus();
const networkDefaultState = computed(() =>
  networkDefaultSwitchState(platform.value, defaultEnabled.value, blockNetworkDefault.value),
);
const saveNetworkDefault = async (event: Event) => {
  const input = event.target as HTMLInputElement;
  const enabled = input.checked;
  busy.value = true;
  const saved = await networkDefaultStatus.run(async () => {
    const result = await api.saveSettings({ block_network_new_games: enabled });
    if (!result.success) throw new Error(result.error || t('settings.save_failed'));
  }, repeatChange(event, saveNetworkDefault));
  if (saved) blockNetworkDefault.value = enabled;
  else input.checked = blockNetworkDefault.value;
  busy.value = false;
};
const setAll = async (enabled: boolean) => {
  let count: number | null = null;
  try {
    if (await gamesStore.refresh()) count = gamesStore.games.value.filter(game => !!game.sandbox_enabled !== enabled).length;
  } catch { /* The question also works without the count. */ }
  if (count === 0) {
    notify(enabled ? t('settings.sandbox.every_game_already_runs') : t('settings.sandbox.no_game_uses_the_sandbox'), 'info');
    return;
  }
  if (!(await confirmAction({
    title: enabled ? t('settings.sandbox.set_all.title') : t('settings.sandbox.set_all.disable_sandboxing_for_all_games'),
    message: enabled
      ? count === null
        ? t('settings.sandbox.turn_on_all')
        : tCountPlain('settings.sandbox.turn_on', count)
      : count === null
        ? t('settings.sandbox.turn_off_all')
        : tCountPlain('settings.sandbox.turn_off', count),
    confirmLabel: enabled ? t('settings.sandbox.set_all.confirm_button') : t('settings.sandbox.set_all.disable_for_all_games'),
    danger: !enabled,
  }))) return;
  busy.value = true;
  try {
    const result = await api.setSandboxForAllGames(enabled);
    if (!result.success) throw new Error(result.error || t('settings.sandbox.could_not_change_the_games'));
    const ids = result.undo_ids ?? [];
    const changed = result.changed ?? ids.length;
    const message = enabled
      ? tCountPlain('settings.sandbox.turned_on', changed)
      : tCountPlain('settings.sandbox.turned_off', changed);
    // The changed games had the opposite value, so this gives each one its own choice back.
    if (ids.length) notifyUndo(message, async () => {
      const undone = await api.setSandboxForGames(ids, !enabled);
      if (!undone.success) throw new Error(undone.error || t('settings.sandbox.could_not_restore_the_games'));
    });
    else notify(message, 'success');
  } catch (e) { notifyError(errorReason(e), t('settings.sandbox.could_not_change_the_sandbox')); }
  finally { busy.value = false; }
};
const pathStatus = useSaveStatus();
const savePath = async (path: string) => {
  if (!(await pathStatus.run(async () => {
    const result = await api.saveSettings({sandboxie_custom_path: path});
    if (!result.success) throw new Error(result.error || t('settings.sandbox.could_not_save_sandboxie_path'));
  }, () => savePath(path)))) return;
  customPath.value = path;
  await recheck().catch(e => notifyError(errorReason(e), t('settings.sandbox.could_not_check_the_sandbox')));
};
const choosePath = async () => {
  const path = await api.browseFile(customPath.value);
  if (path) await savePath(path);
};
const copyCommand = async () => {
  if (info.value && await copyText(info.value.command)) notify(t('settings.sandbox.install_command_copied'), 'success');
  else notifyError(t('settings.sandbox.could_not_copy_the_command'));
};
const { loaded, failed } = useSettingsGroupLoad("settings.sandbox.title", async () => {
  try {
    const [state, installInfo, settings, capabilities] = await Promise.all([api.getSandboxStatus(),api.getSandboxInstallInfo(),api.getSettings(),api.getPlatformCapabilities()]);
    if (disposed) return;
    error.value = '';
    status.value = state; info.value = installInfo; platform.value = capabilities.platform;
    emit('status', state);
    defaultEnabled.value = settings.sandbox_new_games;
    blockNetworkDefault.value = settings.block_network_new_games;
    customPath.value = settings.sandboxie_custom_path;
  } catch (e) { error.value = String(e); throw e; }
  await poll();
});
onUnmounted(() => { disposed = true; if (timer) clearTimeout(timer); });
</script>

<template>
  <SettingsGroup id="sandbox" :title="t('settings.sandbox.title')" :data-keywords="searchWords('', 'settings.sandbox.title')" :summary="summary.text" :attention="summary.attention">
    <template #description>{{ t("settings.sandbox.runs_a_game") }}</template>
    <template #actions><SettingsHelpLink page="Launching-Games" anchor="sandbox" /></template>

    <div data-settings-row="sandbox-static-0" data-settings-context data-settings-bound v-show="settingsRowVisible('sandbox-static-0')" class="ui-card-row flex flex-wrap items-center justify-between gap-4">
      <div class="flex items-start gap-3 min-w-0 grow basis-56" role="status">
        <span class="ui-status-badge" :class="statusTone === 'ok' ? 'ui-status-badge--ok' : statusTone === 'warn' ? 'ui-status-badge--warn' : ''" aria-hidden="true">
          <IconLoader2 v-if="statusTone === 'pending'" class="w-4 h-4 animate-spin" />
          <IconCircleCheck v-else-if="statusTone === 'ok'" class="w-4 h-4" />
          <IconAlertTriangle v-else-if="statusTone === 'warn'" class="w-4 h-4" />
          <IconDownload v-else class="w-4 h-4" />
        </span>
        <div class="min-w-0">
          <h5 class="text-sm font-medium" style="color: var(--text-primary)">{{ t("settings.sandbox.sandbox_tool") }}</h5>
          <p class="text-xs mt-1 break-words" style="color: var(--text-muted)">{{ statusText }}</p>
        </div>
      </div>
      <button class="ui-card-btn shrink-0" :aria-label="t('settings.sandbox.check_again_sandbox_tool')" :disabled="installing" @click="recheck().catch(e => notifyError(String(e)))"><IconRefresh class="w-3.5 h-3.5" />{{ t("settings.sandbox.check_again") }}</button>
    </div>

    <p data-settings-row="sandbox-static-1" data-settings-bound v-show="settingsRowVisible('sandbox-static-1')" class="settings-row-attached text-xs" style="color: var(--text-muted)">{{ t("settings.sandbox.sandboxing_gives_each_game_separate") }}</p>
    <p data-settings-row="sandbox-static-2" data-settings-bound v-show="settingsRowVisible('sandbox-static-2')" v-if="platform === 'linux'" class="settings-row-attached text-xs" style="color: var(--text-muted)">{{ t("settings.sandbox.sandboxed_proton_games_make") }}</p>

    <div data-settings-row="sandbox-static-3" data-settings-context data-settings-bound v-show="settingsRowVisible('sandbox-static-3')" v-if="status?.status === 'missing' && info" class="ui-card-row space-y-3">
      <h5 class="text-sm font-medium" style="color: var(--text-primary)">{{ t("settings.sandbox.install_the_sandbox_tool") }}</h5>
      <div v-if="info.command" class="command flex items-center gap-2 rounded-lg pl-3">
        <code class="text-xs font-mono break-all flex-1 min-w-0">{{ info.command }}</code>
        <button type="button" class="ui-icon-btn command-copy" :title="t('settings.sandbox.copy_command')" :aria-label="t('settings.sandbox.copy_command_for_the_sandbox')" @click="copyCommand"><IconCopy class="w-4 h-4" /></button>
      </div>
      <p v-else-if="platform === 'linux'" class="text-xs" style="color: var(--text-muted)">{{ t("settings.sandbox.install_bubblewrap_the_sandbox_tool") }}</p>
      <div v-if="info.can_install || info.download_url" class="flex flex-wrap gap-2">
        <button v-if="info.can_install" class="ui-card-btn" :class="{ 'ui-card-btn--primary': statusTone === 'warn' }" :disabled="installing" @click="install">
          <IconLoader2 v-if="installing" class="w-3.5 h-3.5 animate-spin" />{{ installing ? t("settings.sandbox.installing") : t("common.button.install") }}
        </button>
        <button v-if="info.download_url" class="ui-card-btn" @click="api.openInBrowser(info.download_url)"><IconExternalLink class="w-3.5 h-3.5" />{{ t("settings.sandbox.official_download_page") }}</button>
      </div>
    </div>

    <p data-settings-row="sandbox-static-4" data-settings-context data-settings-bound v-show="settingsRowVisible('sandbox-static-4')" v-if="installing" class="ui-callout" role="status">
      <IconLoader2 class="w-4 h-4 shrink-0 animate-spin" style="color: var(--brand)" />
      {{ t("settings.sandbox.installing_sandbox_tool_complete") }}
    </p>
    <p data-settings-row="sandbox-static-5" data-settings-context data-settings-bound v-show="settingsRowVisible('sandbox-static-5')" v-if="error" class="ui-callout ui-callout--danger" role="alert">
      <IconAlertTriangle class="w-4 h-4 shrink-0" />
      <span class="break-words min-w-0">{{ error }}</span>
    </p>

    <SettingRow data-settings-row="sandbox-static-6" data-settings-context data-settings-bound v-show="settingsRowVisible('sandbox-static-6')" v-if="platform === 'windows'"
      :label="t('settings.sandbox.custom_sandboxie_start_exe.label')" :data-keywords="searchWords('', 'settings.sandbox.custom_sandboxie_start_exe.label')"
      :save-state="pathStatus.state.value" :save-error="pathStatus.error.value" :save-retry="pathStatus.retry.value">
      <template #help><span class="font-mono break-all">{{ customPath || t("settings.sandbox.custom_sandboxie_start_exe.use_the_detected_installation") }}</span></template>
      <button class="ui-card-btn" @click="choosePath">{{ t("settings.sandbox.custom_sandboxie_start_exe.choose_start_exe") }}</button>
      <button v-if="customPath" class="ui-card-btn" :aria-label="t('settings.sandbox.custom_sandboxie_start_exe.clear_the_custom_start_exe')" @click="savePath('')">{{ t("common.button.clear") }}</button>
    </SettingRow>

    <SettingRow data-settings-row="sandbox-static-7" data-settings-bound v-show="settingsRowVisible('sandbox-static-7')"
      :label="t('settings.sandbox.sandbox_new_games.label')" :data-keywords="searchWords('', 'settings.sandbox.sandbox_new_games.label')" control-id="sandbox-new-games" :help="t('settings.sandbox.sandbox_new_games.help')"
      :save-state="defaultStatus.state.value" :save-error="defaultStatus.error.value" :save-retry="defaultStatus.retry.value">
      <label class="relative inline-flex items-center cursor-pointer shrink-0">
        <input id="sandbox-new-games" type="checkbox" role="switch" class="sr-only peer" :aria-label="t('settings.sandbox.sandbox_new_games.sandbox_new_games')" :checked="defaultEnabled" :disabled="busy" @change="saveDefault" />
        <div class="ui-toggle"></div>
      </label>
    </SettingRow>

    <SettingRow data-settings-row="sandbox-block-network-new-games" :data-keywords="searchWords('settings.sandbox_block_network_new_games.keywords', 'settings.sandbox_block_network_new_games.label')" data-settings-bound v-show="settingsRowVisible('sandbox-block-network-new-games')"
      :label="t('settings.sandbox_block_network_new_games.label')" control-id="block-network-new-games" :help="networkDefaultState.help"
      :save-state="networkDefaultStatus.state.value" :save-error="networkDefaultStatus.error.value" :save-retry="networkDefaultStatus.retry.value">
      <label class="relative inline-flex items-center shrink-0" :class="busy || networkDefaultState.disabled ? 'cursor-not-allowed' : 'cursor-pointer'">
        <input id="block-network-new-games" type="checkbox" role="switch" class="sr-only peer" :aria-label="t('settings.sandbox_block_network_new_games.no_internet_for_new_games')" :checked="blockNetworkDefault" :disabled="busy || networkDefaultState.disabled" @change="saveNetworkDefault" />
        <div class="ui-toggle"></div>
      </label>
    </SettingRow>

    <SettingRow data-settings-row="sandbox-static-8" data-settings-bound v-show="settingsRowVisible('sandbox-static-8')"
      :label="t('settings.sandbox.existing_games.label')" :data-keywords="searchWords('', 'settings.sandbox.existing_games.label')" :help="t('settings.sandbox.existing_games.help')">
      <button class="ui-card-btn" :aria-label="t('settings.sandbox.existing_games.enable_for_all_games_sandbox')" :disabled="busy" @click="setAll(true)">{{ t("settings.sandbox.existing_games.enable_for_all_games") }}</button>
      <button class="ui-card-btn ui-card-btn--danger" :aria-label="t('settings.sandbox.existing_games.disable_for_all_games_sandbox')" :disabled="busy" @click="setAll(false)">{{ t("settings.sandbox.existing_games.disable_for_all_games") }}</button>
    </SettingRow>
  </SettingsGroup>
</template>

<style scoped>
.command { background: var(--bg-inset); border: 1px solid var(--border); color: var(--text-primary); }
.command-copy { flex-shrink: 0; border-radius: var(--radius-md); color: var(--text-muted); }
.command-copy:hover { color: var(--text-primary); background: var(--bg-overlay); }
</style>

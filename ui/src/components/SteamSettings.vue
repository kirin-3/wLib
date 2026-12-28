<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { useSettingsRowVisibility } from "../utils/settingsVisibility";
import { onMounted, onUnmounted, ref } from "vue";
import { IconAlertTriangle, IconBrandSteam, IconCircleCheck, IconLoader2, IconPlus, IconRefresh } from "@tabler/icons-vue";
import { api, type SteamMode, type SteamStatus } from "../services/api";
import { confirmAction } from "../utils/confirm";
import { repeatChange } from "../utils/saveError";
import { steamAccountLabel } from "../utils/steam";
import { notify, notifyError } from "../utils/toast";
import { useSaveStatus } from "../composables/useSaveStatus";
import { searchWords, t, tCount, tCountPlain } from "../i18n";
import SettingRow from "./settings/SettingRow.vue";
import SettingsScopeMark from "./settings/SettingsScopeMark.vue";
import { sectionScope } from "../utils/settingsScope";
import SettingsHelpLink from "./settings/SettingsHelpLink.vue";
import { startPoller, type Poller } from "../utils/polling";

const settingsRowVisible = useSettingsRowVisibility();

const status = ref<SteamStatus | null>(null);
let poller: Poller | null = null;
const refresh = async () => {
  try { status.value = await api.getSteamStatus(); }
  catch (error) { console.error("Could not load Steam status", error); }
};
const accountStatus = useSaveStatus();
const modeStatus = useSaveStatus();
// The next sync removes the shortcuts and artwork of games that the new choice leaves out: all games for
// Off, the games that are not marked for "Only marked games". Ask first when there are some.
const removalQuestion = (mode: SteamMode) => {
  const count = (mode === "off" ? status.value?.shortcuts : mode === "marked" ? status.value?.shortcuts_unmarked : 0) ?? 0;
  if (!count) return null;
  const running = !!status.value?.running;
  return {
    title: mode === "off" ? t("settings.steam.removal_question.title") : t("settings.steam.removal_question.keep_only_marked_games_in_steam"),
    message: mode === "off"
      ? running
        ? tCountPlain("settings.steam.removal_question.off_later", count)
        : tCountPlain("settings.steam.removal_question.off_now", count)
      : running
        ? tCountPlain("settings.steam.removal_question.marked_later", count)
        : tCountPlain("settings.steam.removal_question.marked_now", count),
    confirmLabel: tCount("settings.steam.removal_question.confirm_button", count),
    danger: true,
  };
};
const setMode = async (event: Event, confirmed = false) => {
  const select = event.target as HTMLSelectElement;
  const mode = select.value as SteamMode;
  if (mode !== "all-installed" && !confirmed) {
    await refresh();
    const question = removalQuestion(mode);
    if (question && !(await confirmAction(question))) {
      select.value = status.value?.mode ?? "off";
      return;
    }
    select.value = mode;
  }
  await modeStatus.run(async () => {
    const result = await api.setSteamGamesMode(mode);
    if (!result.success) throw new Error(result.error || t("settings.steam.could_not_change_steam_mode"));
  }, repeatChange(event, (e) => setMode(e, true)));
  await refresh();
};
const setAccount = async (event: Event) => {
  const account = (event.target as HTMLSelectElement).value;
  await accountStatus.run(async () => {
    const result = await api.setSteamAccount(account);
    if (!result.success) throw new Error(result.error || t("settings.steam.could_not_select_steam_account"));
  }, repeatChange(event, setAccount));
  await refresh();
};
const addWlib = async () => {
  const result = await api.addWlibToSteam();
  if (!result.success) notifyError(result.error || t("settings.steam.could_not_add_wlib"));
  else if (result.queued) notify(t("settings.steam.adding_wlib_to_steam"), "info");
  else if (result.pending) notify(t("settings.steam.wlib_will_be_added_after"), "info");
  else notify(result.already_exists ? t("settings.steam.wlib_is_already_in_steam") : t("settings.steam.wlib_was_added_to_steam"), "success");
  await refresh();
};
const sync = async () => {
  const result = await api.syncSteamShortcuts();
  if (!result.success) notifyError(result.error || t("settings.steam.could_not_sync_steam_shortcuts"));
  else notify(t("settings.steam.steam_synchronization_started"), "info");
  await refresh();
};
// Reads status only: slows while the window is inactive (utils/polling.ts).
onMounted(() => { poller = startPoller(refresh, () => 3000); poller.runNow(); });
onUnmounted(() => { poller?.stop(); });
</script>

<template>
  <section id="steam" class="settings-card rounded-xl p-6 space-y-5" aria-labelledby="steam-heading">
    <div class="settings-section-head">
      <h3 id="steam-heading" class="ui-section-heading text-lg font-semibold" style="color:var(--text-primary)">
        <IconBrandSteam class="ui-section-icon" />
        Steam
      </h3>
      <SettingsScopeMark :scope="sectionScope('steam')" />
      <SettingsHelpLink page="Steam-and-Steam-Deck" />
    </div>
    <div data-settings-row="steam-static-0" data-settings-bound v-show="settingsRowVisible('steam-static-0')" v-if="!status" class="ui-card-row flex items-center gap-3 text-sm" style="color:var(--text-secondary)">
      <IconLoader2 class="w-4 h-4 animate-spin" />{{ t("settings.steam.checking_steam") }}
    </div>
    <template v-else>
      <div class="ui-card-row flex items-start gap-3" role="status">
        <span class="ui-status-badge" :class="status.found ? 'ui-status-badge--ok' : 'ui-status-badge--warn'" aria-hidden="true">
          <IconCircleCheck v-if="status.found" class="w-4 h-4" /><IconAlertTriangle v-else class="w-4 h-4" />
        </span>
        <div class="min-w-0">
          <h4 class="text-sm font-medium" style="color:var(--text-primary)">
            {{ !status.found ? (status.flatpak_steam ? t("settings.steam.flatpak_steam_is_not_supported") : t("settings.steam.steam_was_not_found")) : (status.running ? t("settings.steam.steam_running") : t("settings.steam.steam_closed")) }}
          </h4>
          <p v-if="status.found" class="text-xs mt-1" style="color:var(--text-muted)">
            {{ status.deck ? "Steam Deck" : t("settings.steam.desktop") }} · {{ status.gaming_mode ? t("settings.steam.gaming_mode_active") : t("settings.steam.gaming_mode_inactive") }}<span v-if="status.running"> · {{ t("settings.steam.applied_later") }}</span>
          </p>
        </div>
      </div>
      <template v-if="status.found">
        <SettingRow v-if="status.accounts.length" data-settings-row="steam-account" :label="t('settings.steam_account.label')" :data-keywords="searchWords('', 'settings.steam_account.label')" control-id="steam-account" :help="t('settings.steam_account.help')"
          :save-state="accountStatus.state.value" :save-error="accountStatus.error.value" :save-retry="accountStatus.retry.value">
          <select id="steam-account" :value="status.account_id" class="settings-input" @change="setAccount">
            <option v-for="account in status.accounts" :key="account" :value="account">{{ steamAccountLabel(account, status.account_names) }}</option>
          </select>
        </SettingRow>
        <SettingRow data-settings-row="steam-mode" :label="t('settings.steam_mode.label')" :data-keywords="searchWords('', 'settings.steam_mode.label')" control-id="steam-mode" :help="t('settings.steam_mode.help')"
          :save-state="modeStatus.state.value" :save-error="modeStatus.error.value" :save-retry="modeStatus.retry.value">
          <select id="steam-mode" :value="status.mode" class="settings-input" :disabled="!status.account_id" @change="setMode($event)">
            <option value="off">{{ t("settings.steam_mode.off") }}</option><option value="all-installed">{{ t("settings.steam_mode.all_installed_games") }}</option><option value="marked">{{ t("settings.steam_mode.only_marked_games") }}</option>
          </select>
        </SettingRow>
        <div class="flex flex-wrap items-center gap-2">
          <button class="ui-card-btn" :disabled="!status.account_id" @click="addWlib"><IconPlus class="w-3.5 h-3.5" />{{ t("settings.steam.add_wlib_to_steam") }}</button>
          <button class="ui-card-btn ui-card-btn--primary" :disabled="!status.account_id || status.sync.running" @click="sync">
            <IconLoader2 v-if="status.sync.running" class="w-3.5 h-3.5 animate-spin" /><IconRefresh v-else class="w-3.5 h-3.5" />{{ status.sync.running ? t("settings.steam.syncing") : t("settings.steam.sync_now") }}
          </button>
          <p v-if="!status.sync.running && status.sync.success" class="text-xs ml-1" style="color:var(--text-muted)">
            {{ t("settings.steam.sync_result", { added: status.sync.added || 0, updated: status.sync.updated || 0, removed: status.sync.removed || 0 }) }}<span v-if="status.sync.pending"> · {{ t("settings.steam.sync_waiting", { number: status.sync.pending }) }}</span>
          </p>
        </div>
        <p v-if="!status.sync.running && status.sync.error" class="ui-callout ui-callout--danger" role="alert">
          <IconAlertTriangle class="w-4 h-4 shrink-0" /><span class="break-words min-w-0">{{ status.sync.error }}</span>
        </p>
      </template>
    </template>
  </section>
</template>

<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { useSettingsRowVisibility } from "../utils/settingsVisibility";
import { computed, ref } from "vue";
import { IconCircleCheck, IconLoader2 } from "@tabler/icons-vue";
import { api, type DownloadAccounts } from "../services/api";
import { notify, notifyError } from "../utils/toast";
import { useSettingsGroupLoad } from "../composables/useSettingsGroupLoad";
import { useSitesOff } from "../composables/useSitesOff";
import { searchWords, t, tCountPlain } from "../i18n";
import { accountsSummary, type AccountHost } from "../utils/settingsSummary";
import TText from "./TText.vue";
import SettingsGroup from "./settings/SettingsGroup.vue";

const settingsRowVisible = useSettingsRowVisibility();

const accounts = ref<DownloadAccounts | null>(null);
const pixeldrainKey = ref("");
const megaEmail = ref("");
const megaPassword = ref("");
const megaCode = ref("");
const megaNeedsCode = ref(false);
const rpdlUsername = ref("");
const rpdlPassword = ref("");
const busy = ref<"" | AccountHost>("");
const failed = ref<AccountHost[]>([]);
// The DLsite row is hidden while DLsite is turned off in Settings → Sources.
const sitesOff = useSitesOff();

const refresh = async () => {
  try { accounts.value = await api.getDownloadAccounts(); }
  catch (error) { console.error("Could not load file host accounts", error); }
};

const { failed: loadFailed } = useSettingsGroupLoad("settings.file_hosts.title", async () => {
  accounts.value = await api.getDownloadAccounts();
});

const run = async (host: AccountHost, action: () => Promise<void>) => {
  busy.value = host;
  failed.value = failed.value.filter((name) => name !== host);
  try { await action(); }
  catch (error) {
    failed.value = [...failed.value, host];
    notifyError(error instanceof Error ? error.message : String(error));
  }
  finally { busy.value = ""; await refresh(); }
};

const connectPixeldrain = () => run("pixeldrain", async () => {
  const result = await api.connectPixeldrainAccount(pixeldrainKey.value);
  if (!result.success) throw new Error(result.error || t("settings.file_hosts.could_not_connect_pixeldrain"));
  pixeldrainKey.value = "";
  notify(t("settings.file_hosts.pixeldrain_connected", { username: result.username }), "success");
});
const disconnectPixeldrain = () => run("pixeldrain", async () => {
  const result = await api.disconnectPixeldrainAccount();
  if (!result.success) throw new Error(result.error || t("settings.file_hosts.could_not_remove_the_api"));
});

const connectMega = () => run("mega", async () => {
  const result = await api.connectMegaAccount(megaEmail.value, megaPassword.value, megaNeedsCode.value ? megaCode.value : "");
  if (!result.success) {
    if (result.needs_code) {
      megaNeedsCode.value = true;
      notify(t("settings.file_hosts.enter_the_code"), "info");
      return;
    }
    throw new Error(result.error || t("settings.file_hosts.could_not_sign"));
  }
  megaPassword.value = "";
  megaCode.value = "";
  megaNeedsCode.value = false;
  notify(t("settings.file_hosts.signed_in_to_mega", { email: result.email }), "success");
});
const disconnectMega = () => run("mega", async () => {
  const result = await api.disconnectMegaAccount();
  if (!result.success) throw new Error(result.error || t("settings.file_hosts.could_not_sign_out"));
});

const connectRpdl = () => run("rpdl", async () => {
  const result = await api.connectRpdlAccount(rpdlUsername.value, rpdlPassword.value);
  if (!result.success) throw new Error(result.error || t("settings.file_hosts.could_not_sign_in_to_rpdl"));
  rpdlPassword.value = "";
  notify(t("settings.file_hosts.signed_in_to_rpdl", { username: result.username }), "success");
});
// Opens wLib's DLsite sign-in window; resolves when the window closes.
const connectDlsite = () => run("dlsite", async () => {
  const result = await api.connectDlsiteAccount();
  if (!result.success) throw new Error(result.error || t("settings.file_hosts.could_not_sign_in_to_dlsite"));
  notify(t("settings.file_hosts.signed_in_to_dlsite"), "success");
});
const disconnectDlsite = () => run("dlsite", async () => {
  const result = await api.disconnectDlsiteAccount();
  if (!result.success) throw new Error(result.error || t("settings.file_hosts.could_not_sign_out_of_dlsite"));
});
const purchasesLine = (count: number) =>
  tCountPlain("settings.file_hosts.purchased_games_known", count);
const disconnectRpdl = () => run("rpdl", async () => {
  const result = await api.disconnectRpdlAccount();
  if (!result.success) throw new Error(result.error || t("settings.file_hosts.could_not_sign_out_of_rpdl"));
});

const openPage = async (url: string) => {
  try {
    const result = await api.openInBrowser(url, "account");
    if (!result.success) notifyError(result.error || t("settings.file_hosts.could_not_open_link"));
  } catch (error) {
    notifyError(error instanceof Error ? error.message : String(error));
  }
};

// What a closed group must not hide: a sign-in that failed, waits for a code or was left half done.
const unfinished = computed<AccountHost[]>(() => {
  const typed: [AccountHost, string][] = [
    ["pixeldrain", pixeldrainKey.value],
    ["mega", megaPassword.value],
    ["rpdl", rpdlPassword.value],
  ];
  return typed.filter(([host, text]) => text.trim() && !accounts.value?.[host]?.connected).map(([host]) => host);
});
const summary = computed(() => accountsSummary({
  accounts: accounts.value,
  failedToLoad: loadFailed.value,
  unfinished: unfinished.value,
  failed: failed.value,
  megaNeedsCode: megaNeedsCode.value && !accounts.value?.mega.connected,
  dlsiteOff: sitesOff.value.includes("dlsite"),
}));
</script>

<template>
  <SettingsGroup id="file-hosts" :title="t('settings.file_hosts.title')" :data-keywords="searchWords('', 'settings.file_hosts.title')" :summary="summary.text" :attention="summary.attention">
    <p data-settings-row="file-hosts-intro" data-settings-bound v-show="settingsRowVisible('file-hosts-intro')" class="text-xs" style="color:var(--text-muted)">
      {{ t("settings.file_hosts_intro.in_app_update_downloads_use") }}
    </p>

    <div data-settings-row="file-hosts-pixeldrain" :data-keywords="searchWords('settings.file_hosts_pixeldrain.keywords')" data-settings-bound v-show="settingsRowVisible('file-hosts-pixeldrain')" class="ui-card-row space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h5 class="text-sm font-medium" style="color:var(--text-primary)">Pixeldrain</h5>
          <p v-if="accounts?.pixeldrain.connected" class="text-xs mt-1 flex items-center gap-1" style="color:var(--text-muted)">
            <IconCircleCheck class="w-3.5 h-3.5" />{{ t("settings.file_hosts_pixeldrain.connected", { username: accounts.pixeldrain.username }) }}
          </p>
          <p v-else id="file-hosts-pixeldrain-help" class="text-xs mt-1" style="color:var(--text-muted)">
            <TText name="settings.file_hosts_pixeldrain.paste_an_api_key"><template #button="{ text }"><button type="button" class="ui-card-btn ui-card-btn--link" @click="openPage('https://pixeldrain.com/user/api_keys')">{{ text }}</button></template></TText>
          </p>
        </div>
        <button v-if="accounts?.pixeldrain.connected" class="ui-card-btn" :disabled="busy === 'pixeldrain'" :aria-label="t('settings.file_hosts_pixeldrain.disconnect_pixeldrain')" @click="disconnectPixeldrain">{{ t("settings.file_hosts_pixeldrain.disconnect") }}</button>
      </div>
      <form v-if="accounts && !accounts.pixeldrain.connected" class="flex flex-wrap gap-2" @submit.prevent="connectPixeldrain">
        <input v-model="pixeldrainKey" data-draft type="password" autocomplete="off" class="settings-input flex-1 min-w-[12rem] font-mono" :placeholder="t('settings.file_hosts_pixeldrain.api_key')" :aria-label="t('settings.file_hosts_pixeldrain.pixeldrain_api_key')" aria-describedby="file-hosts-pixeldrain-help" />
        <button type="submit" class="ui-card-btn ui-card-btn--primary" :aria-label="t('settings.file_hosts_pixeldrain.connect_pixeldrain')" :disabled="busy === 'pixeldrain' || !pixeldrainKey.trim()">
          <IconLoader2 v-if="busy === 'pixeldrain'" class="w-3.5 h-3.5 animate-spin" />{{ t("settings.file_hosts_pixeldrain.connect") }}
        </button>
      </form>
    </div>

    <div data-settings-row="file-hosts-mega" :data-keywords="searchWords('settings.file_hosts_mega.keywords')" data-settings-bound v-show="settingsRowVisible('file-hosts-mega')" class="ui-card-row space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h5 class="text-sm font-medium" style="color:var(--text-primary)">{{ t("settings.file_hosts_mega.mega") }}</h5>
          <p v-if="accounts?.mega.connected" class="text-xs mt-1 flex items-center gap-1" style="color:var(--text-muted)">
            <IconCircleCheck class="w-3.5 h-3.5" />{{ t("settings.file_hosts_mega.signed", { email: accounts.mega.email }) }}
          </p>
          <p v-else id="file-hosts-mega-help" class="text-xs mt-1" style="color:var(--text-muted)">
            {{ t("settings.file_hosts_mega.wlib_keeps_only_the_session") }}
          </p>
        </div>
        <button v-if="accounts?.mega.connected" class="ui-card-btn" :disabled="busy === 'mega'" :aria-label="t('settings.file_hosts_mega.sign_out_of_mega')" @click="disconnectMega">{{ t("settings.file_hosts_mega.sign_out") }}</button>
      </div>
      <form v-if="accounts && !accounts.mega.connected" class="grid gap-2 sm:grid-cols-2" @submit.prevent="connectMega">
        <input v-model="megaEmail" data-draft type="email" autocomplete="username" class="settings-input" :placeholder="t('settings.file_hosts_mega.email')" :aria-label="t('settings.file_hosts_mega.mega_email')" />
        <input v-model="megaPassword" data-draft type="password" autocomplete="current-password" class="settings-input" :placeholder="t('settings.file_hosts_mega.password')" :aria-label="t('settings.file_hosts_mega.mega_password')" aria-describedby="file-hosts-mega-help" />
        <input v-if="megaNeedsCode" v-model="megaCode" data-draft inputmode="numeric" autocomplete="one-time-code" maxlength="6" class="settings-input font-mono" :placeholder="t('settings.file_hosts_mega.6_digit_code')" :aria-label="t('settings.file_hosts_mega.mega_two_factor_code')" />
        <div class="flex items-center sm:col-span-2">
          <button type="submit" class="ui-card-btn ui-card-btn--primary" :aria-label="t('settings.file_hosts_mega.sign_in_to_mega')" :disabled="busy === 'mega' || !megaEmail.trim() || !megaPassword || (megaNeedsCode && megaCode.trim().length !== 6)">
            <IconLoader2 v-if="busy === 'mega'" class="w-3.5 h-3.5 animate-spin" />{{ t("settings.file_hosts_mega.sign") }}
          </button>
        </div>
      </form>
    </div>

    <div id="file-hosts-rpdl" data-settings-row="file-hosts-rpdl" :data-keywords="searchWords('settings.file_hosts_rpdl.keywords')" data-settings-bound v-show="settingsRowVisible('file-hosts-rpdl')" class="ui-card-row space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h5 class="text-sm font-medium" style="color:var(--text-primary)">{{ t("settings.file_hosts_rpdl.rpdl_torrents") }}</h5>
          <p v-if="accounts?.rpdl?.connected" class="text-xs mt-1 flex items-center gap-1" style="color:var(--text-muted)">
            <IconCircleCheck class="w-3.5 h-3.5" />{{ t("settings.file_hosts_rpdl.signed", { username: accounts.rpdl.username }) }}
          </p>
          <p v-else class="text-xs mt-1" style="color:var(--text-muted)">
            <TText name="settings.file_hosts_rpdl.needed_to_download_rpdl_torrents"><template #button="{ text }"><button type="button" class="ui-card-btn ui-card-btn--link" @click="openPage('https://dl.rpdl.net/register')">{{ text }}</button></template></TText>
          </p>
          <p id="file-hosts-rpdl-help" class="text-xs mt-1" style="color:var(--text-muted)">
            {{ t("settings.file_hosts_rpdl.wlib_stores_your_rpdl_password") }}
          </p>
        </div>
        <button v-if="accounts?.rpdl?.connected" class="ui-card-btn" :disabled="busy === 'rpdl'" :aria-label="t('settings.file_hosts_rpdl.sign_out_of_rpdl')" @click="disconnectRpdl">{{ t("settings.file_hosts_rpdl.sign_out") }}</button>
      </div>
      <form v-if="accounts && !accounts.rpdl?.connected" class="grid gap-2 sm:grid-cols-2" @submit.prevent="connectRpdl">
        <input v-model="rpdlUsername" data-draft type="text" autocomplete="username" class="settings-input" :placeholder="t('settings.file_hosts_rpdl.username_or_email')" :aria-label="t('settings.file_hosts_rpdl.rpdl_username')" />
        <input v-model="rpdlPassword" data-draft type="password" autocomplete="current-password" class="settings-input" :placeholder="t('settings.file_hosts_rpdl.password')" :aria-label="t('settings.file_hosts_rpdl.rpdl_password')" aria-describedby="file-hosts-rpdl-help" />
        <div class="flex items-center sm:col-span-2">
          <button type="submit" class="ui-card-btn ui-card-btn--primary" :aria-label="t('settings.file_hosts_rpdl.sign_in_to_rpdl')" :disabled="busy === 'rpdl' || !rpdlUsername.trim() || !rpdlPassword">
            <IconLoader2 v-if="busy === 'rpdl'" class="w-3.5 h-3.5 animate-spin" />{{ t("settings.file_hosts_rpdl.sign") }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="!sitesOff.includes('dlsite')" id="file-hosts-dlsite" data-settings-row="file-hosts-dlsite" :data-keywords="searchWords('settings.file_hosts_dlsite.keywords')" data-settings-bound v-show="settingsRowVisible('file-hosts-dlsite')" class="ui-card-row space-y-3" data-testid="file-hosts-dlsite">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h5 class="text-sm font-medium" style="color:var(--text-primary)">DLsite</h5>
          <p v-if="accounts?.dlsite?.connected" class="text-xs mt-1 flex items-center gap-1" style="color:var(--text-muted)">
            <IconCircleCheck class="w-3.5 h-3.5" />{{ t("settings.file_hosts.signed_in") }}<template v-if="accounts.dlsite.purchases"> · {{ purchasesLine(accounts.dlsite.purchases) }}</template>
          </p>
          <p v-else-if="accounts?.dlsite?.expired" class="text-xs mt-1" style="color:var(--warning-text)" role="status">
            {{ t("settings.file_hosts_dlsite.your_dlsite_sign_in_expired") }}
          </p>
          <p v-else class="text-xs mt-1" style="color:var(--text-muted)">
            {{ t("settings.file_hosts_dlsite.sign_in_to_import") }}
          </p>
          <p class="text-xs mt-1" style="color:var(--text-muted)">
            {{ t("settings.file_hosts_dlsite.you_sign_in_on_dlsites") }}
          </p>
        </div>
        <div class="flex flex-wrap gap-2">
          <button v-if="accounts?.dlsite?.connected || accounts?.dlsite?.expired" class="ui-card-btn" :disabled="busy === 'dlsite'" :aria-label="t('settings.file_hosts_dlsite.sign_out_of_dlsite')" @click="disconnectDlsite">{{ t("settings.file_hosts_dlsite.sign_out") }}</button>
          <button v-if="accounts && !accounts.dlsite?.connected" type="button" class="ui-card-btn ui-card-btn--primary" :aria-label="busy === 'dlsite' ? undefined : accounts.dlsite?.expired ? t('settings.file_hosts_dlsite.sign_in_again_to_dlsite') : t('settings.file_hosts_dlsite.sign_in_to_dlsite')" :disabled="busy === 'dlsite'" @click="connectDlsite">
            <IconLoader2 v-if="busy === 'dlsite'" class="w-3.5 h-3.5 animate-spin" />{{ busy === 'dlsite' ? t("settings.file_hosts_dlsite.waiting_for_the_sign") : accounts.dlsite?.expired ? t("settings.file_hosts_dlsite.sign_in_again") : t("settings.file_hosts_dlsite.sign") }}
          </button>
        </div>
      </div>
    </div>
  </SettingsGroup>
</template>

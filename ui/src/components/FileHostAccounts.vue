<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { useSettingsRowVisibility } from "../utils/settingsVisibility";
import { computed, ref } from "vue";
import { IconCircleCheck, IconLoader2 } from "@tabler/icons-vue";
import { api, type DownloadAccounts } from "../services/api";
import { notify, notifyError } from "../utils/toast";
import { useSettingsGroupLoad } from "../composables/useSettingsGroupLoad";
import { useSitesOff } from "../composables/useSitesOff";
import { accountsSummary, type AccountHost } from "../utils/settingsSummary";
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

const { failed: loadFailed } = useSettingsGroupLoad("File host accounts", async () => {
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
  if (!result.success) throw new Error(result.error || "Could not connect Pixeldrain");
  pixeldrainKey.value = "";
  notify(`Pixeldrain connected as ${result.username}.`, "success");
});
const disconnectPixeldrain = () => run("pixeldrain", async () => {
  const result = await api.disconnectPixeldrainAccount();
  if (!result.success) throw new Error(result.error || "Could not remove the API key");
});

const connectMega = () => run("mega", async () => {
  const result = await api.connectMegaAccount(megaEmail.value, megaPassword.value, megaNeedsCode.value ? megaCode.value : "");
  if (!result.success) {
    if (result.needs_code) {
      megaNeedsCode.value = true;
      notify("Enter the code from your authenticator app.", "info");
      return;
    }
    throw new Error(result.error || "Could not sign in to MEGA");
  }
  megaPassword.value = "";
  megaCode.value = "";
  megaNeedsCode.value = false;
  notify(`Signed in to MEGA as ${result.email}.`, "success");
});
const disconnectMega = () => run("mega", async () => {
  const result = await api.disconnectMegaAccount();
  if (!result.success) throw new Error(result.error || "Could not sign out of MEGA");
});

const connectRpdl = () => run("rpdl", async () => {
  const result = await api.connectRpdlAccount(rpdlUsername.value, rpdlPassword.value);
  if (!result.success) throw new Error(result.error || "Could not sign in to RPDL");
  rpdlPassword.value = "";
  notify(`Signed in to RPDL as ${result.username}.`, "success");
});
// Opens wLib's DLsite sign-in window; resolves when the window closes.
const connectDlsite = () => run("dlsite", async () => {
  const result = await api.connectDlsiteAccount();
  if (!result.success) throw new Error(result.error || "Could not sign in to DLsite");
  notify("Signed in to DLsite.", "success");
});
const disconnectDlsite = () => run("dlsite", async () => {
  const result = await api.disconnectDlsiteAccount();
  if (!result.success) throw new Error(result.error || "Could not sign out of DLsite");
});
const purchasesLine = (count: number) =>
  count === 1 ? "1 purchased game known" : `${count} purchased games known`;
const disconnectRpdl = () => run("rpdl", async () => {
  const result = await api.disconnectRpdlAccount();
  if (!result.success) throw new Error(result.error || "Could not sign out of RPDL");
});

const openPage = async (url: string) => {
  try {
    const result = await api.openInBrowser(url, "account");
    if (!result.success) notifyError(result.error || "Could not open link in your browser.");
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
  <SettingsGroup id="file-hosts" title="File host accounts" :summary="summary.text" :attention="summary.attention">
    <p data-settings-row="file-hosts-intro" data-settings-bound v-show="settingsRowVisible('file-hosts-intro')" class="text-xs" style="color:var(--text-muted)">
      In-app update downloads use these accounts, so your premium speed and transfer quota apply. They stay on this device and are never included in backups or sync.
    </p>

    <div data-settings-row="file-hosts-pixeldrain" data-keywords="pixeldrain api key premium" data-settings-bound v-show="settingsRowVisible('file-hosts-pixeldrain')" class="ui-card-row space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h5 class="text-sm font-medium" style="color:var(--text-primary)">Pixeldrain</h5>
          <p v-if="accounts?.pixeldrain.connected" class="text-xs mt-1 flex items-center gap-1" style="color:var(--text-muted)">
            <IconCircleCheck class="w-3.5 h-3.5" />Connected as {{ accounts.pixeldrain.username }}
          </p>
          <p v-else id="file-hosts-pixeldrain-help" class="text-xs mt-1" style="color:var(--text-muted)">
            Paste an API key from
            <button type="button" class="ui-card-btn ui-card-btn--link" @click="openPage('https://pixeldrain.com/user/api_keys')">pixeldrain.com/user/api_keys</button>.
          </p>
        </div>
        <button v-if="accounts?.pixeldrain.connected" class="ui-card-btn" :disabled="busy === 'pixeldrain'" aria-label="Disconnect Pixeldrain" @click="disconnectPixeldrain">Disconnect</button>
      </div>
      <form v-if="accounts && !accounts.pixeldrain.connected" class="flex flex-wrap gap-2" @submit.prevent="connectPixeldrain">
        <input v-model="pixeldrainKey" data-draft type="password" autocomplete="off" class="settings-input flex-1 min-w-[12rem] font-mono" placeholder="API key" aria-label="Pixeldrain API key" aria-describedby="file-hosts-pixeldrain-help" />
        <button type="submit" class="ui-card-btn ui-card-btn--primary" aria-label="Connect Pixeldrain" :disabled="busy === 'pixeldrain' || !pixeldrainKey.trim()">
          <IconLoader2 v-if="busy === 'pixeldrain'" class="w-3.5 h-3.5 animate-spin" />Connect
        </button>
      </form>
    </div>

    <div data-settings-row="file-hosts-mega" data-keywords="mega account sign in login premium pro" data-settings-bound v-show="settingsRowVisible('file-hosts-mega')" class="ui-card-row space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h5 class="text-sm font-medium" style="color:var(--text-primary)">MEGA</h5>
          <p v-if="accounts?.mega.connected" class="text-xs mt-1 flex items-center gap-1" style="color:var(--text-muted)">
            <IconCircleCheck class="w-3.5 h-3.5" />Signed in as {{ accounts.mega.email }}
          </p>
          <p v-else id="file-hosts-mega-help" class="text-xs mt-1" style="color:var(--text-muted)">
            wLib keeps only the session, not your password. Signing out ends the session.
          </p>
        </div>
        <button v-if="accounts?.mega.connected" class="ui-card-btn" :disabled="busy === 'mega'" aria-label="Sign out of MEGA" @click="disconnectMega">Sign out</button>
      </div>
      <form v-if="accounts && !accounts.mega.connected" class="grid gap-2 sm:grid-cols-2" @submit.prevent="connectMega">
        <input v-model="megaEmail" data-draft type="email" autocomplete="username" class="settings-input" placeholder="Email" aria-label="MEGA email" />
        <input v-model="megaPassword" data-draft type="password" autocomplete="current-password" class="settings-input" placeholder="Password" aria-label="MEGA password" aria-describedby="file-hosts-mega-help" />
        <input v-if="megaNeedsCode" v-model="megaCode" data-draft inputmode="numeric" autocomplete="one-time-code" maxlength="6" class="settings-input font-mono" placeholder="6-digit code" aria-label="MEGA two-factor code" />
        <div class="flex items-center sm:col-span-2">
          <button type="submit" class="ui-card-btn ui-card-btn--primary" aria-label="Sign in to MEGA" :disabled="busy === 'mega' || !megaEmail.trim() || !megaPassword || (megaNeedsCode && megaCode.trim().length !== 6)">
            <IconLoader2 v-if="busy === 'mega'" class="w-3.5 h-3.5 animate-spin" />Sign in
          </button>
        </div>
      </form>
    </div>

    <div id="file-hosts-rpdl" data-settings-row="file-hosts-rpdl" data-keywords="rpdl torrent account sign in login seed" data-settings-bound v-show="settingsRowVisible('file-hosts-rpdl')" class="ui-card-row space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h5 class="text-sm font-medium" style="color:var(--text-primary)">RPDL (torrents)</h5>
          <p v-if="accounts?.rpdl?.connected" class="text-xs mt-1 flex items-center gap-1" style="color:var(--text-muted)">
            <IconCircleCheck class="w-3.5 h-3.5" />Signed in as {{ accounts.rpdl.username }}
          </p>
          <p v-else class="text-xs mt-1" style="color:var(--text-muted)">
            Needed to download RPDL torrents. No account yet?
            <button type="button" class="ui-card-btn ui-card-btn--link" @click="openPage('https://dl.rpdl.net/register')">Sign up on RPDL</button>.
          </p>
          <p id="file-hosts-rpdl-help" class="text-xs mt-1" style="color:var(--text-muted)">
            wLib stores your RPDL password on this device, so it can renew the session without asking. Signing out removes it.
          </p>
        </div>
        <button v-if="accounts?.rpdl?.connected" class="ui-card-btn" :disabled="busy === 'rpdl'" aria-label="Sign out of RPDL" @click="disconnectRpdl">Sign out</button>
      </div>
      <form v-if="accounts && !accounts.rpdl?.connected" class="grid gap-2 sm:grid-cols-2" @submit.prevent="connectRpdl">
        <input v-model="rpdlUsername" data-draft type="text" autocomplete="username" class="settings-input" placeholder="Username or email" aria-label="RPDL username" />
        <input v-model="rpdlPassword" data-draft type="password" autocomplete="current-password" class="settings-input" placeholder="Password" aria-label="RPDL password" aria-describedby="file-hosts-rpdl-help" />
        <div class="flex items-center sm:col-span-2">
          <button type="submit" class="ui-card-btn ui-card-btn--primary" aria-label="Sign in to RPDL" :disabled="busy === 'rpdl' || !rpdlUsername.trim() || !rpdlPassword">
            <IconLoader2 v-if="busy === 'rpdl'" class="w-3.5 h-3.5 animate-spin" />Sign in
          </button>
        </div>
      </form>
    </div>

    <div v-if="!sitesOff.includes('dlsite')" id="file-hosts-dlsite" data-settings-row="file-hosts-dlsite" data-keywords="dlsite account sign in login purchases bought download" data-settings-bound v-show="settingsRowVisible('file-hosts-dlsite')" class="ui-card-row space-y-3" data-testid="file-hosts-dlsite">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h5 class="text-sm font-medium" style="color:var(--text-primary)">DLsite</h5>
          <p v-if="accounts?.dlsite?.connected" class="text-xs mt-1 flex items-center gap-1" style="color:var(--text-muted)">
            <IconCircleCheck class="w-3.5 h-3.5" />Signed in<template v-if="accounts.dlsite.purchases"> · {{ purchasesLine(accounts.dlsite.purchases) }}</template>
          </p>
          <p v-else-if="accounts?.dlsite?.expired" class="text-xs mt-1" style="color:var(--warning-text)" role="status">
            Your DLsite sign-in expired. Sign in again to read purchases and download.
          </p>
          <p v-else class="text-xs mt-1" style="color:var(--text-muted)">
            Sign in to import the games you bought and download them in wLib.
          </p>
          <p class="text-xs mt-1" style="color:var(--text-muted)">
            You sign in on DLsite's own page in a wLib window. wLib keeps the DLsite session on this device only, never your password. Signing out removes it and the purchase list.
          </p>
        </div>
        <div class="flex flex-wrap gap-2">
          <button v-if="accounts?.dlsite?.connected || accounts?.dlsite?.expired" class="ui-card-btn" :disabled="busy === 'dlsite'" aria-label="Sign out of DLsite" @click="disconnectDlsite">Sign out</button>
          <button v-if="accounts && !accounts.dlsite?.connected" type="button" class="ui-card-btn ui-card-btn--primary" :aria-label="busy === 'dlsite' ? undefined : accounts.dlsite?.expired ? 'Sign in again to DLsite' : 'Sign in to DLsite'" :disabled="busy === 'dlsite'" @click="connectDlsite">
            <IconLoader2 v-if="busy === 'dlsite'" class="w-3.5 h-3.5 animate-spin" />{{ busy === 'dlsite' ? "Waiting for the sign-in window…" : accounts.dlsite?.expired ? "Sign in again" : "Sign in" }}
          </button>
        </div>
      </div>
    </div>
  </SettingsGroup>
</template>

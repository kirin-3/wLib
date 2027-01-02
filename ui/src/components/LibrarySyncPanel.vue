<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { usePageHold } from "../composables/usePageResume";
import { formatDateTime, t, tCountPlain } from "../i18n";
import { computed, onBeforeUnmount, onMounted, ref, useTemplateRef } from "vue";
import { useRouter } from "vue-router";
import { IconAlertTriangle, IconArrowsExchange, IconCloud, IconEye, IconEyeOff, IconHistory, IconLock, IconLockOpen, IconPhoto, IconRefresh } from "@tabler/icons-vue";
import { api, type LibrarySyncChoice, type LibrarySyncStatus, type OwnCoversAmount, type SyncSnapshot } from "../services/api";
import { takeSuggestedSyncFolder } from "../utils/dataFolder";
import { useModalKeyboard } from "../utils/modalKeyboard";
import { ownCoversLines, ownCoversQuestion } from "../utils/ownCoversSync";
import { startPoller, type Poller } from "../utils/polling";
import TText from "./TText.vue";

const router = useRouter();
const status = ref<LibrarySyncStatus>({ state: "off" });
const loading = ref(true);
const busy = ref(false);
const error = ref("");
const location = ref<"" | "folder" | "dropbox" | "gdrive">("");
// A network folder that Settings refused as the data folder. It is only offered.
const suggestedFolder = ref(takeSuggestedSyncFolder());
const dialog = ref<"choice" | "unlock" | "encrypt" | "restore" | "covers" | null>(null);
const ownCoversAmount = ref<OwnCoversAmount>({});
const snapshots = ref<SyncSnapshot[]>([]);
const snapshotsLoaded = ref(false);
const restoreTarget = ref<SyncSnapshot | null>(null);
const restoreMessage = ref("");
const dialogElement = useTemplateRef<HTMLElement>("dialogElement");
const passphrase = ref("");
const confirmation = ref("");
const dialogError = ref("");
const showPassphrase = ref(false);
// Live check of the two encrypt fields; the submit check stays as the last guard.
const passphraseMismatch = computed(() => dialog.value === "encrypt" && confirmation.value !== "" && passphrase.value !== confirmation.value);
const canSubmitPassphrase = computed(() => passphrase.value !== "" && (dialog.value !== "encrypt" || passphrase.value === confirmation.value));
let poller: Poller | undefined;
let requestVersion = 0;
let previousState = "";
let pollRunning = false;
let disposed = false;
// Only status-read failures are cleared by a later successful read; action errors stay.
let errorFromStatus = false;
let browsing = false;
const disabled = computed(() => loading.value || busy.value || status.value.state === "syncing");
const connected = computed(() => Boolean(status.value.location));
const choiceMessage = computed(() => ({
  conflict: t("sync.panel.this_machine_and_the_sync"),
  removal: t("sync.panel.sync_file_would_remove_most"),
})[status.value.choice_reason as "conflict" | "removal"] ?? t("sync.panel.both_this_machine"));
const stateLabel = computed(() => ({ off: t("sync.panel.sync_is_off"), idle: t("sync.panel.ready_to_sync"), syncing: t("sync.panel.syncing_your_library"), needs_choice: t("sync.panel.choose_which_library_to_use"), needs_passphrase: t("sync.panel.passphrase_required"), error: t("sync.panel.sync_needs_attention"), offline: t("sync.panel.sync_location_is_offline"), paused: t("sync.panel.sync_is_paused") })[status.value.state || "off"]);
// The switches of the Status card work once the library is in sync.
const settingUp = computed(() => disabled.value || !status.value.last_synced_at || status.value.state === "needs_choice" || status.value.state === "needs_passphrase");
const paused = computed(() => Boolean(status.value.paused));
const lastSynced = computed(() => status.value.last_synced_at ? formatDateTime(new Date(status.value.last_synced_at)) : t("sync.panel.not_synced_yet"));

function closeDialog() {
  dialog.value = null;
  restoreTarget.value = null;
  passphrase.value = confirmation.value = dialogError.value = "";
  showPassphrase.value = false;
}
const snapshotLabel = (snapshot: SyncSnapshot) =>
  `${formatDateTime(new Date(snapshot.created_at), { dateStyle: "medium", timeStyle: "short" })} · ${tCountPlain("common.count.games", snapshot.games)}`;
async function loadSnapshots() {
  try {
    const result = await api.listSyncSnapshots();
    snapshots.value = result.success === false ? [] : result.snapshots ?? [];
  } catch {
    snapshots.value = [];
  } finally {
    snapshotsLoaded.value = true;
  }
}
async function openRestore() {
  closeDialog();
  restoreMessage.value = "";
  dialog.value = "restore";
  await loadSnapshots();
}
async function restoreSnapshot() {
  const target = restoreTarget.value;
  if (!target || busy.value) return;
  busy.value = true;
  dialogError.value = "";
  try {
    const result = await api.restoreSyncSnapshot(target.name);
    if (result.success === false) {
      dialogError.value = result.error || t("sync.panel.could_not_restore_that_library");
      return;
    }
    closeDialog();
    restoreMessage.value = t("sync.panel.restored_the_library", { time: formatDateTime(new Date(target.created_at)) });
  } catch {
    dialogError.value = t("sync.panel.could_not_restore_that_library");
  } finally {
    busy.value = false;
    await loadSnapshots();
    await refreshStatus();
  }
}
useModalKeyboard(dialogElement, () => dialog.value !== null, closeDialog);

function acceptStatus(result: LibrarySyncStatus, forceLocation = false) {
  if (result.state) {
    if (forceLocation || loading.value || result.location !== status.value.location) location.value = result.location || "";
    status.value = result;
    if (suggestedFolder.value && !location.value) location.value = "folder";
    if (result.state !== previousState) {
      if (result.state === "needs_choice") dialog.value = "choice";
      if (result.state === "needs_passphrase") dialog.value = "unlock";
      previousState = result.state;
    }
  }
}

async function refreshStatus() {
  if (pollRunning || busy.value) return;
  pollRunning = true;
  const version = requestVersion;
  try {
    const result = await api.getSyncStatus();
    if (version === requestVersion) {
      acceptStatus(result);
      if (result.success === false) {
        error.value = result.error || t("sync.panel.could_not_read_sync_status");
        errorFromStatus = true;
      } else if (errorFromStatus) {
        error.value = "";
        errorFromStatus = false;
      }
    }
  } catch {
    error.value = t("sync.panel.could_not_read_sync_status_try");
    errorFromStatus = true;
  } finally {
    loading.value = false;
    pollRunning = false;
  }
}

async function act(action: () => Promise<LibrarySyncStatus>, closeOnSuccess = false) {
  if (busy.value) return;
  busy.value = true;
  requestVersion++;
  error.value = dialogError.value = "";
  errorFromStatus = false;
  try {
    const result = await action();
    if (result.success === false) {
      if (dialog.value) dialogError.value = result.error || t("sync.panel.sync_failed_try_again");
      else error.value = result.error || t("sync.panel.sync_failed_try_again");
      acceptStatus(result, true);
    } else {
      if (closeOnSuccess) closeDialog();
      acceptStatus(result, true);
    }
  } catch {
    if (dialog.value) dialogError.value = t("sync.panel.sync_failed_try_again");
    else error.value = t("sync.panel.sync_failed_try_again");
  } finally {
    busy.value = false;
    await refreshStatus();
  }
}

async function changeLocation() {
  if (!location.value) await act(() => api.disconnectSync());
}
async function browseFolder() {
  if (browsing) return;
  browsing = true;
  let folder: string | null = null;
  try {
    folder = await api.browseDirectory(status.value.folder_path || "");
  } catch {
    error.value = t("sync.panel.could_not_open_the_folder");
  } finally {
    browsing = false;
  }
  if (folder) await act(() => api.setSyncFolder(folder));
}
async function useSuggestedFolder() {
  const folder = suggestedFolder.value;
  suggestedFolder.value = "";
  await act(() => api.setSyncFolder(folder));
}
function dropSuggestedFolder() {
  suggestedFolder.value = "";
  location.value = status.value.location || "";
}
function choose(choice: LibrarySyncChoice) { return act(() => api.resolveSyncChoice(choice), true); }
function toggleEncryption(event: Event) {
  (event.target as HTMLInputElement).checked = Boolean(status.value.encrypted);
  if (status.value.encrypted) void act(() => api.setSyncPassphrase(null));
  else { closeDialog(); dialog.value = "encrypt"; }
}
async function toggleOwnCovers(event: Event) {
  const on = Boolean(status.value.covers?.on);
  (event.target as HTMLInputElement).checked = on;
  if (on) { await act(() => api.setSyncOwnCovers(false)); return; }
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    const amount = await api.getOwnCoversAmount();
    if (amount.success === false) { error.value = amount.error || t("sync.covers.could_not_count"); return; }
    closeDialog();
    ownCoversAmount.value = amount;
    dialog.value = "covers";
  } catch {
    error.value = t("sync.covers.could_not_count");
  } finally {
    busy.value = false;
  }
}
const openGame = (gameId: number) => void router.push({ path: "/", query: { action: "open", gameId: String(gameId) } });
async function submitPassphrase() {
  if (!passphrase.value) { dialogError.value = t("sync.panel.enter_a_passphrase"); return; }
  if (dialog.value === "encrypt" && passphrase.value !== confirmation.value) { dialogError.value = t("sync.panel.passphrases_do_not_match"); return; }
  const value = passphrase.value;
  await act(() => dialog.value === "unlock" ? api.unlockSync(value) : api.setSyncPassphrase(value), true);
}
async function openPrivacy() {
  try {
    const result = await api.openInBrowser("https://github.com/kirin-3/wLib/blob/master/PRIVACY.md");
    if (result.success === false) error.value = result.error || t("sync.panel.could_not_open_the_privacy");
  } catch { error.value = t("sync.panel.could_not_open_the_privacy"); }
}
onMounted(async () => {
  await Promise.all([refreshStatus(), loadSnapshots()]);
  // The view can unmount while the first status read is still in flight.
  if (disposed) return;
  // Reads status only: slows while the window is inactive (utils/polling.ts).
  poller = startPoller(refreshStatus, () => 1500);
});
onBeforeUnmount(() => {
  disposed = true;
  poller?.stop();
  requestVersion++;
});

usePageHold(() => {
  if (dialog.value || busy.value || browsing || passphrase.value || confirmation.value) return "the Sync page is in use";
  // A location that is chosen but not connected.
  return suggestedFolder.value || location.value !== (status.value.location || "") ? "a sync location is chosen" : "";
});
</script>

<template>
  <section class="sync-panel" aria-labelledby="sync-heading" :aria-busy="loading || status.state === 'syncing'">
    <div class="sync-card">
      <h3 id="sync-heading" class="ui-section-heading text-lg font-semibold"><IconCloud class="ui-section-icon" />{{ t("sync.panel.library_sync") }}</h3>
      <p class="sync-description">{{ t("sync.panel.keep_one_library_across") }}</p>
      <p v-if="status.mock" class="sync-description">{{ t("sync.panel.browser_preview_with_mock_data") }}</p>
      <p class="sync-description sync-note">{{ t("sync.panel.sync_shares_game_metadata_ratings") }}</p>
      <div class="sync-field">
        <label for="sync-location">{{ t("sync.panel.sync_location") }}</label>
        <div class="sync-controls">
          <select id="sync-location" v-model="location" class="sync-input" :disabled="disabled" @change="changeLocation">
            <option value="">{{ t("sync.panel.none") }}</option><option value="folder">{{ t("sync.panel.folder") }}</option><option value="dropbox">Dropbox</option><option value="gdrive">Google Drive</option>
          </select>
          <button v-if="location === 'folder'" type="button" :class="connected ? 'sync-btn' : 'sync-primary'" :disabled="disabled" @click="browseFolder">{{ t("sync.panel.choose_folder") }}</button>
          <button v-if="location === 'dropbox' && (status.location !== 'dropbox' || status.error_code === 'dropbox_auth_failed')" type="button" :class="connected && status.location !== 'dropbox' ? 'sync-btn' : 'sync-primary'" :disabled="disabled || !status.dropbox_available" @click="act(() => api.connectDropbox())">{{ status.location === 'dropbox' ? t("sync.panel.sign_in_again") : t("sync.panel.connect_dropbox") }}</button>
          <button v-if="location === 'gdrive' && (status.location !== 'gdrive' || status.error_code === 'gdrive_auth_failed')" type="button" :class="connected && status.location !== 'gdrive' ? 'sync-btn' : 'sync-primary'" :disabled="disabled || !status.gdrive_available" @click="act(() => api.connectGdrive())">{{ status.location === 'gdrive' ? t("sync.panel.sign_in_again") : t("sync.panel.connect_google_drive") }}</button>
          <button v-if="connected" type="button" class="sync-btn" :disabled="disabled" @click="act(() => api.disconnectSync())">{{ t("sync.panel.disconnect") }}</button>
        </div>
      </div>
      <div v-if="suggestedFolder" class="sync-suggestion" role="group" aria-labelledby="sync-suggestion-text" data-testid="sync-suggestion">
        <p id="sync-suggestion-text"><TText :name="connected ? 'sync.panel.suggestion_replaces' : 'sync.panel.suggestion'" :values="{ folder: suggestedFolder }"><template #folder="{ text }"><span class="sync-path">{{ text }}</span></template></TText></p>
        <div class="sync-controls">
          <button type="button" class="sync-primary" :disabled="disabled" @click="useSuggestedFolder">{{ t("sync.panel.use_this_folder") }}</button>
          <button type="button" class="sync-btn" :disabled="busy" @click="dropSuggestedFolder">{{ t("sync.panel.not_now") }}</button>
        </div>
      </div>
      <p v-if="location === 'folder'" class="sync-description">{{ t("sync.panel.choose_a_folder_files") }}</p>
      <p v-if="location === 'dropbox' && !status.dropbox_available" class="sync-description">{{ status.dropbox_unavailable_reason }}</p>
      <p v-if="location === 'gdrive' && !status.gdrive_available" class="sync-description">{{ status.gdrive_unavailable_reason }}</p>
      <p v-if="status.connecting" role="status">{{ location === 'gdrive' ? t("sync.panel.finish_google_sign") : t("sync.panel.finish_dropbox_sign") }}</p>
      <p v-if="!status.connecting && status.signin_error" class="sync-error" role="alert">{{ status.signin_error }}</p>
      <p v-if="status.folder_path" class="sync-path">{{ status.folder_path }}</p>
      <p v-if="status.account" class="sync-description">{{ t("sync.panel.connected_account", { account: status.account }) }}</p>
    </div>
    <div class="sync-card">
      <h3 id="sync-status-heading" class="ui-section-heading text-lg font-semibold"><IconRefresh class="ui-section-icon" />{{ t("sync.panel.status") }}</h3>
      <div class="sync-status" role="status" aria-live="polite">
        <strong>{{ loading ? t("sync.panel.loading_sync_status") : stateLabel }}</strong>
        <dl v-if="connected"><div><dt>{{ t("sync.panel.last_synced") }}</dt><dd>{{ lastSynced }}</dd></div><div><dt>{{ t("sync.panel.last_device") }}</dt><dd>{{ status.last_device || t("sync.panel.not_synced_yet") }}</dd></div></dl>
      </div>
      <p v-if="error || (status.last_error && !['syncing', 'offline', 'paused'].includes(status.state || ''))" class="sync-error" role="alert">{{ error || status.last_error }}</p>
      <p v-if="!error && status.state === 'offline'" class="sync-description">{{ status.last_error || t("sync.panel.sync_location_cannot_be_reached") }}</p>
      <p v-if="paused" class="sync-description">{{ t("sync.panel.changes_on_this_machine") }}</p>
      <div class="sync-controls">
        <button v-if="connected" type="button" :class="paused || status.state === 'needs_choice' || status.state === 'needs_passphrase' ? 'sync-btn' : 'sync-primary'" :disabled="disabled || paused" @click="act(() => api.syncNow())">{{ status.state === 'syncing' ? t("sync.panel.syncing") : t("sync.panel.sync_now") }}</button>
        <button v-if="connected && paused" type="button" class="sync-primary" :disabled="loading || busy" @click="act(() => api.resumeSync())">{{ t("common.button.resume") }}</button>
        <button v-else-if="connected" type="button" class="sync-btn" :disabled="loading || busy" @click="act(() => api.pauseSync())">{{ t("sync.panel.pause_sync") }}</button>
        <button v-if="status.state === 'needs_choice'" type="button" class="sync-primary" :disabled="disabled" @click="dialog = 'choice'">{{ t("sync.panel.choose_library") }}</button>
        <button v-if="status.state === 'needs_passphrase'" type="button" class="sync-primary" :disabled="disabled" @click="dialog = 'unlock'">{{ t("sync.panel.enter_passphrase") }}</button>
      </div>
      <div v-if="snapshots.length" class="sync-controls">
        <button type="button" class="sync-btn" :disabled="disabled" @click="openRestore">{{ t("sync.panel.restore_an_earlier_library") }}</button>
      </div>
      <p v-if="restoreMessage" class="sync-description" role="status">{{ restoreMessage }}</p>
      <label v-if="connected" class="sync-encryption"><span>{{ t("sync.panel.encrypt_the_sync_file") }}</span><input type="checkbox" :checked="status.encrypted" :disabled="settingUp" @change="toggleEncryption" /></label>
      <template v-if="connected && status.covers?.available">
        <label class="sync-encryption"><span>{{ t("sync.covers.switch") }}<small id="sync-covers-hint">{{ t("sync.covers.switch_hint") }}</small></span><input type="checkbox" :aria-label="t('sync.covers.switch')" aria-describedby="sync-covers-hint" :checked="status.covers.on" :disabled="settingUp" @change="toggleOwnCovers" /></label>
        <div v-if="status.covers.on" class="sync-covers" data-testid="sync-covers">
          <p v-for="line in ownCoversLines(status.covers)" :key="line" class="sync-description">{{ line }}</p>
          <template v-if="status.covers.paths?.length">
            <p class="sync-description">{{ tCountPlain("sync.covers.paths_left", status.covers.paths.length) }}</p>
            <ul class="sync-cover-paths">
              <li v-for="left in status.covers.paths" :key="left.game_id">
                <button type="button" class="sync-link" :title="t('sync.covers.open_game', { title: left.title })" @click="openGame(left.game_id)">{{ left.title }}</button>
                <span class="sync-path">{{ left.path }}</span>
                <span v-if="left.reason">{{ left.reason }}</span>
              </li>
            </ul>
          </template>
        </div>
      </template>
    </div>
    <footer class="sync-footer"><button type="button" class="sync-link" @click="openPrivacy">{{ t("sync.panel.privacy_policy") }}</button></footer>
    <Teleport to="body">
      <div v-if="dialog" class="fixed inset-0 z-[100] flex items-center justify-center p-4">
        <div class="absolute inset-0 bg-black/85" @click="closeDialog"></div>
        <section ref="dialogElement" class="sync-dialog relative w-full max-w-lg rounded-2xl overflow-hidden flex flex-col outline-none" role="dialog" aria-modal="true" aria-labelledby="sync-dialog-title" tabindex="-1">
          <div class="sync-dialog-body">
            <div class="sync-dialog-head">
              <span class="sync-dialog-icon" aria-hidden="true">
                <IconArrowsExchange v-if="dialog === 'choice'" class="w-5 h-5" />
                <IconHistory v-else-if="dialog === 'restore'" class="w-5 h-5" />
                <IconLockOpen v-else-if="dialog === 'unlock'" class="w-5 h-5" />
                <IconPhoto v-else-if="dialog === 'covers'" class="w-5 h-5" />
                <IconLock v-else class="w-5 h-5" />
              </span>
              <div class="min-w-0">
                <template v-if="dialog === 'choice'">
                  <h3 id="sync-dialog-title">{{ t("sync.panel.choose_which_library_to_use") }}</h3>
                  <p>{{ t("sync.panel.no_library_has_been_changed", { choice_message: choiceMessage }) }}</p>
                  <p data-testid="sync-choice-history">{{ t("sync.panel.with_every_choice_wlib_keeps") }}</p>
                </template>
                <template v-else-if="dialog === 'restore' && !restoreTarget">
                  <h3 id="sync-dialog-title">{{ t("sync.panel.restore_an_earlier_library") }}</h3>
                  <p>{{ t("sync.panel.wlib_saves_this_machines_library") }}</p>
                </template>
                <template v-else-if="dialog === 'restore'">
                  <h3 id="sync-dialog-title">{{ t("sync.panel.restore_this_library") }}</h3>
                  <p>{{ t("sync.panel.this_machines_library_goes_back", { snapshot: snapshotLabel(restoreTarget!) }) }}</p>
                </template>
                <template v-else-if="dialog === 'covers'">
                  <h3 id="sync-dialog-title">{{ t("sync.covers.ask_title") }}</h3>
                  <p v-for="line in ownCoversQuestion(ownCoversAmount)" :key="line">{{ line }}</p>
                </template>
                <template v-else>
                  <h3 id="sync-dialog-title">{{ dialog === 'unlock' ? t("sync.panel.unlock_the_sync_file") : t("sync.panel.encrypt_title") }}</h3>
                  <p v-if="dialog === 'unlock'">{{ t("sync.panel.enter_the_passphrase_used") }}</p>
                  <p v-else>{{ t("sync.panel.forgotten_passphrase_cannot_be_recovered") }}</p>
                </template>
              </div>
            </div>
            <div v-if="dialog === 'choice'" class="sync-options">
              <button type="button" class="sync-option" :disabled="busy" @click="choose('use-remote')"><strong>{{ t("sync.panel.use_sync_file") }}</strong><span>{{ t("sync.panel.replace_this_library_including_deletions") }}</span><span class="sync-option-risk"><IconAlertTriangle class="w-3.5 h-3.5 shrink-0" aria-hidden="true" />{{ t("sync.panel.games_that_are_not_in_the_sync") }}</span></button>
              <button type="button" class="sync-option" :disabled="busy" @click="choose('use-local')"><strong>{{ t("sync.panel.use_this_machine") }}</strong><span>{{ t("sync.panel.replace_the_sync_file") }}</span><span class="sync-option-risk"><IconAlertTriangle class="w-3.5 h-3.5 shrink-0" aria-hidden="true" />{{ t("sync.panel.other_changes_that_other_machines") }}</span></button>
              <button type="button" class="sync-option" :disabled="busy" @click="choose('merge-once')"><strong>{{ t("sync.panel.merge_once") }}</strong><span>{{ t("sync.panel.combine_both_libraries_using_sync") }}</span></button>
            </div>
            <template v-else-if="dialog === 'restore' && !restoreTarget">
              <p v-if="snapshotsLoaded && !snapshots.length" class="sync-dialog-note">{{ t("sync.panel.no_earlier_library_is_saved") }}</p>
              <div v-else class="sync-options">
                <button v-for="snapshot in snapshots" :key="snapshot.name" type="button" class="sync-option" :disabled="busy" @click="restoreTarget = snapshot"><strong>{{ snapshotLabel(snapshot) }}</strong></button>
              </div>
            </template>
            <form v-else-if="dialog === 'unlock' || dialog === 'encrypt'" id="sync-passphrase-form" class="sync-fields" @submit.prevent="submitPassphrase">
              <label for="sync-passphrase">{{ t("sync.panel.passphrase") }}</label>
              <div class="sync-secret">
                <input id="sync-passphrase" class="sync-pass" v-model="passphrase" :type="showPassphrase ? 'text' : 'password'" :autocomplete="dialog === 'unlock' ? 'current-password' : 'new-password'" spellcheck="false" :disabled="busy" />
                <button type="button" class="sync-reveal" :aria-pressed="showPassphrase" :aria-label="showPassphrase ? t('sync.panel.hide_passphrase') : t('sync.panel.show_passphrase')" :title="showPassphrase ? t('sync.panel.hide_passphrase') : t('sync.panel.show_passphrase')" @click="showPassphrase = !showPassphrase">
                  <IconEyeOff v-if="showPassphrase" class="w-4 h-4" /><IconEye v-else class="w-4 h-4" />
                </button>
              </div>
              <template v-if="dialog === 'encrypt'">
                <label for="sync-confirmation">{{ t("sync.panel.confirm_passphrase") }}</label>
                <input id="sync-confirmation" class="sync-pass" v-model="confirmation" :type="showPassphrase ? 'text' : 'password'" autocomplete="new-password" spellcheck="false" :disabled="busy" :aria-invalid="passphraseMismatch" aria-describedby="sync-match" />
                <p id="sync-match" class="sync-match" :class="{ 'sync-match-bad': passphraseMismatch, 'sync-match-ok': canSubmitPassphrase && confirmation !== '' }" aria-live="polite">{{ passphraseMismatch ? t("sync.panel.passphrases_do_not_match") : canSubmitPassphrase && confirmation !== '' ? t("sync.panel.passphrases_match") : t("sync.panel.type_the_passphrase_again") }}</p>
              </template>
            </form>
            <p v-if="dialogError" class="sync-error" role="alert">{{ dialogError }}</p>
          </div>
          <div class="sync-dialog-foot">
            <template v-if="dialog === 'restore' && restoreTarget">
              <button type="button" class="sync-cancel" :disabled="busy" @click="restoreTarget = null">{{ t("common.button.back") }}</button>
              <button type="button" class="sync-primary ui-btn-solid" :disabled="busy" @click="restoreSnapshot">{{ busy ? t("sync.panel.restoring") : t("common.button.restore") }}</button>
            </template>
            <template v-else>
              <button type="button" class="sync-cancel" :disabled="busy" @click="closeDialog">{{ t("common.button.cancel") }}</button>
              <button v-if="dialog === 'covers'" type="button" class="sync-primary ui-btn-solid" :disabled="busy" @click="act(() => api.setSyncOwnCovers(true), true)">{{ busy ? t("sync.panel.working") : t("sync.covers.turn_on") }}</button>
              <button v-if="dialog === 'unlock' || dialog === 'encrypt'" type="submit" form="sync-passphrase-form" class="sync-primary ui-btn-solid" :disabled="busy || !canSubmitPassphrase">{{ busy ? t("sync.panel.working") : dialog === 'unlock' ? t("sync.panel.unlock_and_sync") : t("sync.panel.enable_encryption") }}</button>
            </template>
          </div>
        </section>
      </div>
    </Teleport>
  </section>
</template>

<style scoped>
.sync-panel { display: grid; gap: 1.5rem; margin-bottom: 1.5rem; color: var(--text-primary); overflow-wrap: anywhere; }
.sync-card { display: grid; gap: .75rem; padding: 1.5rem; border: 1px solid var(--border); border-radius: var(--radius-xl); background: var(--bg-surface); }
.sync-card h3, .sync-card p { margin: 0; }
.sync-description, dt { color: var(--text-secondary); font-size: .875rem; }
.sync-note { font-size: .8125rem; }
.sync-field { display: grid; gap: .5rem; }
.sync-field label { color: var(--text-secondary); font-weight: 500; }
.sync-controls { display: flex; flex-wrap: wrap; gap: .75rem; align-items: center; }
.sync-controls:empty { display: none; }
label { font-size: .875rem; }
button, select, .sync-pass { background: var(--bg-raised); color: var(--text-primary); border: 1px solid var(--border); border-radius: var(--radius-lg); min-height: 44px; padding: .625rem .875rem; font-size: .875rem; max-width: 100%; min-width: 0; overflow-wrap: anywhere; }
.sync-input, .sync-pass { padding: .625rem 1rem; transition: border-color .15s ease, box-shadow .15s ease, background-color .15s ease, color .15s ease; }
.sync-input:focus, .sync-pass:focus { outline: none; border-color: var(--brand); box-shadow: 0 0 0 3px var(--focus-ring); }
button:disabled, select:disabled { opacity: .55; cursor: not-allowed; }
button:focus-visible { outline: 2px solid var(--brand); outline-offset: 3px; }
.sync-btn { background: var(--button-bg); border-width: var(--button-border-width); border-color: var(--button-border); font-weight: var(--button-weight, 600); }
.sync-btn:hover:not(:disabled) { background: var(--button-hover-bg); border-color: var(--button-hover-border, var(--button-border)); color: var(--button-hover-text, var(--button-text)); }
.sync-primary { background: var(--brand); color: var(--on-brand); border-color: var(--brand); box-shadow: var(--shadow-brand); font-weight: 600; }
.sync-primary:hover:not(:disabled) { filter: brightness(1.08); }
.sync-link { text-decoration: underline; border-color: transparent; background: transparent; padding-inline: 0; }
.sync-footer { padding-inline: 1.5rem; }
.sync-suggestion { display: grid; gap: .75rem; padding: .75rem 1rem; border: 1px solid var(--border-hover); border-radius: var(--radius-lg); background: var(--bg-raised); font-size: .875rem; }
.sync-path, dd { overflow-wrap: anywhere; }
dl { display: flex; flex-wrap: wrap; gap: .5rem 2rem; margin: .5rem 0 0; }
dl > div { min-width: 0; max-width: 100%; }
dd { margin: .25rem 0 0; font-size: .875rem; }
.sync-error { color: var(--danger-text); font-size: .875rem; }
.sync-encryption { display: flex; align-items: center; justify-content: space-between; gap: 1rem; min-height: 44px; padding: .75rem 1rem; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--bg-raised); }
.sync-encryption small { display: block; margin-top: .25rem; color: var(--text-secondary); font-size: .8125rem; }
.sync-covers { display: grid; gap: .5rem; padding-inline: 1rem; }
.sync-cover-paths { display: grid; gap: .5rem; max-height: 20rem; margin: 0; padding: 0; overflow-y: auto; list-style: none; }
.sync-cover-paths li { display: grid; justify-items: start; gap: .125rem; color: var(--text-secondary); font-size: .8125rem; }
.sync-cover-paths button { text-align: left; }
.sync-dialog { max-height: calc(var(--app-vh) * 0.9); background: var(--bg-surface); color: var(--text-primary); border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border)); box-shadow: var(--shadow-modal); }
.sync-dialog-body { display: grid; gap: 1rem; padding: 1.5rem 1.5rem 1rem; overflow-y: auto; min-height: 0; }
.sync-dialog-head { display: flex; gap: 1rem; }
.sync-dialog-head h3 { font-size: var(--dialog-title-size, 1.125rem); font-weight: var(--dialog-title-weight); letter-spacing: var(--dialog-title-tracking); margin: .25rem 0 0; }
.sync-dialog-head p { margin: .25rem 0 0; font-size: .875rem; color: var(--text-secondary); }
.sync-dialog-icon { display: inline-flex; align-items: center; justify-content: center; width: 2.5rem; height: 2.5rem; flex-shrink: 0; border-radius: var(--radius-full); background: var(--brand-glow); color: var(--brand); }
.sync-dialog-note { margin: 0; font-size: .875rem; color: var(--text-muted); }
.sync-options { display: grid; gap: .5rem; }
.sync-option { display: block; width: 100%; text-align: left; background: var(--bg-inset); }
.sync-option:hover:not(:disabled) { border-color: var(--border-hover); background: var(--bg-raised); }
.sync-option span { display: block; color: var(--text-secondary); font-size: .8125rem; margin-top: .25rem; }
.sync-option .sync-option-risk { display: flex; align-items: flex-start; gap: .375rem; color: var(--danger-text); }
.sync-option .sync-option-risk svg { margin-top: .1rem; }
.sync-secret { position: relative; }
.sync-secret input { width: 100%; padding-right: 2.75rem; }
.sync-reveal { position: absolute; top: 50%; right: .25rem; transform: translateY(-50%); display: inline-flex; align-items: center; justify-content: center; min-height: 0; width: 2.25rem; height: 2.25rem; padding: 0; background: transparent; border-color: transparent; color: var(--text-muted); }
.sync-reveal:hover { color: var(--text-primary); background: var(--bg-overlay); }
.sync-match { margin: 0; font-size: .8125rem; color: var(--text-muted); }
.sync-match-bad { color: var(--danger-text); }
.sync-match-ok { color: var(--success-text); }
.sync-pass[aria-invalid="true"] { border-color: var(--danger-border); }
.sync-fields { display: grid; gap: .5rem; }
.sync-fields input + label { margin-top: .25rem; }
.sync-dialog-foot { display: flex; justify-content: flex-end; gap: .75rem; padding: 1rem 1.5rem; border-top: 1px solid var(--border); background: var(--bg-inset); }
.sync-dialog-foot button { min-height: 0; padding: .625rem 1.25rem; }
.sync-cancel { background: transparent; border-width: var(--button-border-width); border-color: var(--quiet-button-border, transparent); color: var(--text-secondary); font-weight: var(--button-weight, 500); }
.sync-cancel:hover:not(:disabled) { color: var(--button-hover-text, var(--text-primary)); background: var(--quiet-button-hover-bg, var(--bg-overlay)); border-color: var(--button-hover-border, transparent); }
.sync-dialog-foot .sync-primary { font-weight: 700; padding-inline: 1.5rem; }
@media (max-width: 480px) { .sync-card { padding: 1rem; } .sync-footer { padding-inline: 1rem; } .sync-controls select { width: 100%; } .sync-dialog-body { padding: 1rem; } .sync-dialog-foot { padding: .75rem 1rem; } }
</style>

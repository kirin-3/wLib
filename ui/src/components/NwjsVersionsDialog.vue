<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- The NW.js versions of the RPG Maker Linux runner: the installed ones with
     Remove, and the ones to download. nwjs.io is asked only when the user opens
     the list. The parent runs the download, so it goes on when this closes. -->
<script setup lang="ts">
import { computed, ref, useTemplateRef, watch } from "vue";
import { api, type AvailableNwjsVersion, type InstalledNwjsVersion, type NwjsDownloadStatus } from "../services/api";
import { confirmAction } from "../utils/confirm";
import { formatBytes } from "../utils/gameFiles";
import { useModalKeyboard } from "../utils/modalKeyboard";
import { focusIfLost } from "../utils/removalFocus";
import { downloadText, downloadPercent } from "../utils/runnerOptions";
import { errorReason, notify, notifyError } from "../utils/toast";

const props = defineProps<{
  open: boolean;
  /** The version that the game chose, or "". */
  chosen: string;
  job: NwjsDownloadStatus | null;
  /** Why this computer cannot download, or "". */
  downloadError: string;
}>();
const emit = defineEmits<{ close: []; download: [version: string]; cancel: []; removed: [] }>();

const dialog = useTemplateRef<HTMLElement>("dialog");
const installed = ref<InstalledNwjsVersion[] | null>(null);
const installedError = ref("");
const available = ref<AvailableNwjsVersion[] | null>(null);
const listError = ref("");
const listLoading = ref(false);
const removing = ref("");

const close = () => emit("close");
useModalKeyboard(dialog, () => props.open, close, () => dialog.value);

const loadInstalled = async () => {
  try {
    const result = await api.getNwjsVersions();
    if (!result.success) throw new Error(result.error || "Could not read the installed versions.");
    installed.value = result.versions ?? [];
    installedError.value = "";
  } catch (error) {
    installedError.value = errorReason(error);
  }
};
const loadAvailable = async () => {
  if (listLoading.value) return;
  listLoading.value = true;
  try {
    const result = await api.getNwjsDownloads();
    if (!result.success) throw new Error(result.error || "Could not load the list of NW.js versions.");
    available.value = result.versions ?? [];
    listError.value = "";
  } catch (error) {
    listError.value = errorReason(error);
  } finally {
    listLoading.value = false;
  }
};

const running = computed(() => props.job?.state === "running");
watch(() => props.open, (open) => {
  if (!open) return;
  installed.value = null;
  void loadInstalled();
}, { immediate: true });
// The buttons that were pressed go away: keep the focus in the dialog.
const keepFocus = () => void focusIfLost(() => dialog.value);
watch(() => props.job?.state, () => {
  if (!props.open) return;
  void loadInstalled();
  keepFocus();
});

const isInstalled = (version: string) => !!installed.value?.some((item) => item.version === version);
const missingChoice = computed(() => (props.chosen && installed.value && !isInstalled(props.chosen) ? props.chosen : ""));
const usedBy = (games: number) => (games === 1 ? "1 game uses it" : games ? `${games} games use it` : "");
const year = (item: AvailableNwjsVersion) => [item.date.slice(0, 4), item.chromium ? `Chromium ${item.chromium.split(".")[0]}` : ""].filter(Boolean).join(" · ");

const remove = async (item: InstalledNwjsVersion) => {
  if (removing.value) return;
  const games = item.games
    ? ` ${item.games === 1 ? "1 game chose it and goes" : `${item.games} games chose it and go`} back to the default version.`
    : " No game chose it.";
  const confirmed = await confirmAction({
    title: `Remove NW.js ${item.version}?`,
    message: `Frees ${formatBytes(item.size)}.${games} You can download it again later.`,
    confirmLabel: "Remove",
    danger: true,
  });
  if (!confirmed) return;
  removing.value = item.version;
  try {
    const result = await api.removeNwjsVersion(item.version);
    if (!result.success) throw new Error(result.error || "Could not remove the version.");
    notify(`NW.js ${item.version} is removed.`, "success");
    emit("removed");
  } catch (error) {
    notifyError(errorReason(error), `Could not remove NW.js ${item.version}`);
  } finally {
    removing.value = "";
    await loadInstalled();
    keepFocus();
  }
};
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="fixed inset-0 z-[150] flex items-center justify-center p-4">
      <div class="absolute inset-0 bg-black/85" @click="close"></div>
      <section ref="dialog" role="dialog" aria-modal="true" aria-labelledby="nwjs-title" tabindex="-1" data-testid="nwjs-dialog"
        class="nwjs-dialog w-full max-w-lg rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.9)] outline-none">
        <div class="px-6 pt-6 pb-4 overflow-y-auto min-h-0 space-y-5" data-controller-scroll>
          <div>
            <h3 id="nwjs-title" class="ui-dialog-title" style="color: var(--text-primary)">NW.js versions</h3>
            <p class="mt-1 text-sm" style="color: var(--text-secondary)">
              NW.js runs RPG Maker MV and MZ games. An older version can help when a game does not work well with the newest one.
            </p>
          </div>

          <div v-if="job && (running || job.state === 'error')" class="nwjs-box space-y-2" data-testid="nwjs-job">
            <template v-if="running">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <p class="text-sm" style="color: var(--text-primary)" role="status">{{ downloadText(job) }}</p>
                <button type="button" class="ui-card-btn" :disabled="job.cancelling" data-testid="nwjs-cancel" @click="emit('cancel')">Cancel</button>
              </div>
              <div v-if="job.total" class="nwjs-track" role="progressbar" :aria-label="`Download of NW.js ${job.version}`" aria-valuemin="0" aria-valuemax="100" :aria-valuenow="downloadPercent(job)">
                <div class="nwjs-bar" :style="{ width: `${downloadPercent(job)}%` }"></div>
              </div>
            </template>
            <p v-else class="text-sm" role="alert" style="color: var(--danger-text)">{{ job.error }}</p>
          </div>

          <section aria-labelledby="nwjs-installed">
            <h4 id="nwjs-installed" class="nwjs-heading">Installed</h4>
            <p v-if="installedError" class="text-sm" role="alert" style="color: var(--danger-text)">{{ installedError }}</p>
            <p v-else-if="!installed" class="text-sm" style="color: var(--text-muted)">Loading…</p>
            <p v-else-if="!installed.length" class="text-sm" style="color: var(--text-secondary)">No version is installed.</p>
            <ul v-else class="nwjs-list" data-testid="nwjs-installed-list">
              <li v-for="(item, index) in installed" :key="item.version" class="nwjs-row">
                <div class="min-w-0">
                  <p class="text-sm font-medium" style="color: var(--text-primary)">{{ item.version }}{{ item.sdk ? " (SDK)" : "" }}<span v-if="index === 0" class="nwjs-badge">Default</span></p>
                  <p class="text-xs" style="color: var(--text-muted)">{{ [formatBytes(item.size), usedBy(item.games)].filter(Boolean).join(" · ") }}</p>
                </div>
                <button type="button" class="ui-card-btn shrink-0" :disabled="installed.length < 2 || !!removing" :aria-label="`Remove NW.js ${item.version}`"
                  :aria-describedby="installed.length < 2 ? 'nwjs-only' : undefined" @click="remove(item)">{{ removing === item.version ? "Removing…" : "Remove" }}</button>
              </li>
            </ul>
            <p v-if="installed?.length === 1" id="nwjs-only" class="mt-1 text-xs" style="color: var(--text-muted)">The runner needs one version, so the only one cannot be removed.</p>
          </section>

          <section aria-labelledby="nwjs-download" class="space-y-2">
            <h4 id="nwjs-download" class="nwjs-heading">Download</h4>
            <p v-if="downloadError" class="text-sm" style="color: var(--text-secondary)" data-testid="nwjs-no-download">{{ downloadError }}</p>
            <template v-else>
              <div v-if="missingChoice && !running" class="nwjs-box flex flex-wrap items-center justify-between gap-2" data-testid="nwjs-missing">
                <p class="text-sm" style="color: var(--text-primary)">This game uses {{ missingChoice }}, which is not installed.</p>
                <button type="button" class="ui-card-btn" @click="emit('download', missingChoice)">Download {{ missingChoice }}</button>
              </div>
              <template v-if="available">
                <p class="text-xs" style="color: var(--text-secondary)">The version that you download is then used for this game.</p>
                <ul class="nwjs-list nwjs-list--scroll" data-testid="nwjs-available-list" data-controller-scroll>
                  <li v-for="item in available" :key="item.version" class="nwjs-row">
                    <div class="min-w-0">
                      <p class="text-sm font-medium" style="color: var(--text-primary)">{{ item.version }}</p>
                      <p class="text-xs" style="color: var(--text-muted)">{{ year(item) }}</p>
                    </div>
                    <span v-if="isInstalled(item.version)" class="text-xs shrink-0" style="color: var(--success-text)">Installed</span>
                    <button v-else type="button" class="ui-card-btn shrink-0" :disabled="running" :aria-label="`Download NW.js ${item.version}`" @click="emit('download', item.version)">Download</button>
                  </li>
                </ul>
              </template>
              <template v-else>
                <p v-if="listError" class="text-sm" role="alert" style="color: var(--danger-text)" data-testid="nwjs-list-error">{{ listError }}</p>
                <button type="button" class="ui-card-btn" :aria-disabled="listLoading ? 'true' : undefined" data-testid="nwjs-show-list" @click="loadAvailable">
                  {{ listLoading ? "Loading…" : listError ? "Try again" : "Show versions" }}
                </button>
                <p class="text-xs" style="color: var(--text-muted)">Asks nwjs.io for the list. A download is about 75 to 210 MB.</p>
              </template>
            </template>
          </section>
        </div>
        <div data-toast-floor class="px-6 py-4 flex flex-wrap items-center justify-end gap-3" style="border-top: 1px solid var(--border); background: var(--bg-inset)">
          <span v-if="running" class="mr-auto text-xs" style="color: var(--text-muted)">The download goes on when you close this.</span>
          <button type="button" class="ui-card-btn" @click="close">Close</button>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.nwjs-dialog { background: var(--bg-surface); border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border)); box-shadow: var(--shadow-modal); }
.nwjs-heading { margin-bottom: 0.375rem; font-size: 0.875rem; font-weight: 600; color: var(--text-primary); }
.nwjs-box { background: var(--bg-raised); border: 1px solid var(--border); border-radius: var(--radius-lg); padding: 0.75rem; }
.nwjs-list { border: 1px solid var(--border); border-radius: var(--radius-lg); }
.nwjs-list--scroll { max-height: 16rem; overflow-y: auto; }
.nwjs-row { display: flex; align-items: center; justify-content: space-between; gap: 0.75rem; padding: 0.5rem 0.75rem; }
.nwjs-row + .nwjs-row { border-top: 1px solid var(--border); }
.nwjs-badge { margin-left: 0.5rem; padding: 0.05rem 0.4rem; border-radius: var(--radius-sm); font-size: 0.75rem; font-weight: 600; color: var(--text-secondary); background: var(--bg-overlay); }
.nwjs-track { height: 0.375rem; border-radius: var(--radius-full); overflow: hidden; background: var(--bg-overlay); }
.nwjs-bar { height: 100%; background: var(--brand); transition: width 0.2s; }
</style>

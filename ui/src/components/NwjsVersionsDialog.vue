<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- The NW.js versions of the RPG Maker Linux runner: the installed ones with
     Remove, and the ones to download. nwjs.io is asked only when the user opens
     the list. The parent runs the download, so it goes on when this closes. -->
<script setup lang="ts">
import { computed, ref, useTemplateRef, watch } from "vue";
import { t, tCountPlain } from "../i18n";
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
    if (!result.success) throw new Error(result.error || t("tools.nwjs.could_not_read_the_installed"));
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
    if (!result.success) throw new Error(result.error || t("tools.nwjs.could_not_load_the_list"));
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
const usedBy = (games: number) => (games ? tCountPlain("tools.nwjs.games_use_it", games) : "");
const year = (item: AvailableNwjsVersion) => [item.date.slice(0, 4), item.chromium ? `Chromium ${item.chromium.split(".")[0]}` : ""].filter(Boolean).join(" · "); // i18n-ignore: a name
const versionText = (item: InstalledNwjsVersion) => (item.sdk ? `${item.version} (SDK)` : item.version); // i18n-ignore: a technical name

const remove = async (item: InstalledNwjsVersion) => {
  if (removing.value) return;
  const values = { size: formatBytes(item.size) };
  const confirmed = await confirmAction({
    title: t("tools.nwjs.remove.title", { version: item.version }),
    message: item.games
      ? tCountPlain("tools.nwjs.remove.message_games", item.games, values)
      : t("tools.nwjs.remove.message_unused", values),
    confirmLabel: t("common.button.remove"),
    danger: true,
  });
  if (!confirmed) return;
  removing.value = item.version;
  try {
    const result = await api.removeNwjsVersion(item.version);
    if (!result.success) throw new Error(result.error || t("tools.nwjs.could_not_remove_the_version"));
    notify(t("tools.nwjs.nwjs_is_removed", { version: item.version }), "success");
    emit("removed");
  } catch (error) {
    notifyError(errorReason(error), t("tools.nwjs.could_not_remove_nwjs", { version: item.version }));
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
            <h3 id="nwjs-title" class="ui-dialog-title" style="color: var(--text-primary)">{{ t("tools.nwjs.nwjs_versions") }}</h3>
            <p class="mt-1 text-sm" style="color: var(--text-secondary)">
              {{ t("tools.nwjs.nwjs_runs_rpgmaker_mv") }}
            </p>
          </div>

          <div v-if="job && (running || job.state === 'error')" class="nwjs-box space-y-2" data-testid="nwjs-job">
            <template v-if="running">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <p class="text-sm" style="color: var(--text-primary)" role="status">{{ downloadText(job) }}</p>
                <button type="button" class="ui-card-btn" :disabled="job.cancelling" data-testid="nwjs-cancel" @click="emit('cancel')">{{ t("common.button.cancel") }}</button>
              </div>
              <div v-if="job.total" class="nwjs-track" role="progressbar" :aria-label="t('tools.nwjs.download_of_nwjs', { version: job.version })" aria-valuemin="0" aria-valuemax="100" :aria-valuenow="downloadPercent(job)">
                <div class="nwjs-bar" :style="{ width: `${downloadPercent(job)}%` }"></div>
              </div>
            </template>
            <p v-else class="text-sm" role="alert" style="color: var(--danger-text)">{{ job.error }}</p>
          </div>

          <section aria-labelledby="nwjs-installed">
            <h4 id="nwjs-installed" class="nwjs-heading">{{ t("tools.nwjs.installed") }}</h4>
            <p v-if="installedError" class="text-sm" role="alert" style="color: var(--danger-text)">{{ installedError }}</p>
            <p v-else-if="!installed" class="text-sm" style="color: var(--text-muted)">{{ t("tools.nwjs.loading") }}</p>
            <p v-else-if="!installed.length" class="text-sm" style="color: var(--text-secondary)">{{ t("tools.nwjs.no_version_is_installed") }}</p>
            <ul v-else class="nwjs-list" data-testid="nwjs-installed-list">
              <li v-for="(item, index) in installed" :key="item.version" class="nwjs-row">
                <div class="min-w-0">
                  <p class="text-sm font-medium" style="color: var(--text-primary)">{{ versionText(item) }}<span v-if="index === 0" class="nwjs-badge">{{ t("tools.nwjs.default") }}</span></p>
                  <p class="text-xs" style="color: var(--text-muted)">{{ [formatBytes(item.size), usedBy(item.games)].filter(Boolean).join(" · ") }}</p>
                </div>
                <button type="button" class="ui-card-btn shrink-0" :disabled="installed.length < 2 || !!removing" :aria-label="t('tools.nwjs.remove_nwjs', { version: item.version })"
                  :aria-describedby="installed.length < 2 ? 'nwjs-only' : undefined" @click="remove(item)">{{ removing === item.version ? t("tools.nwjs.removing") : t("common.button.remove") }}</button>
              </li>
            </ul>
            <p v-if="installed?.length === 1" id="nwjs-only" class="mt-1 text-xs" style="color: var(--text-muted)">{{ t("tools.nwjs.runner_needs_one_version") }}</p>
          </section>

          <section aria-labelledby="nwjs-download" class="space-y-2">
            <h4 id="nwjs-download" class="nwjs-heading">{{ t("tools.nwjs.download") }}</h4>
            <p v-if="downloadError" class="text-sm" style="color: var(--text-secondary)" data-testid="nwjs-no-download">{{ downloadError }}</p>
            <template v-else>
              <div v-if="missingChoice && !running" class="nwjs-box flex flex-wrap items-center justify-between gap-2" data-testid="nwjs-missing">
                <p class="text-sm" style="color: var(--text-primary)">{{ t("tools.nwjs.this_game_uses_which", { missing_choice: missingChoice }) }}</p>
                <button type="button" class="ui-card-btn" @click="emit('download', missingChoice)">{{ t("tools.nwjs.download_button", { missing_choice: missingChoice }) }}</button>
              </div>
              <template v-if="available">
                <p class="text-xs" style="color: var(--text-secondary)">{{ t("tools.nwjs.version_that_you_download") }}</p>
                <ul class="nwjs-list nwjs-list--scroll" data-testid="nwjs-available-list" data-controller-scroll>
                  <li v-for="item in available" :key="item.version" class="nwjs-row">
                    <div class="min-w-0">
                      <p class="text-sm font-medium" style="color: var(--text-primary)">{{ item.version }}</p>
                      <p class="text-xs" style="color: var(--text-muted)">{{ year(item) }}</p>
                    </div>
                    <span v-if="isInstalled(item.version)" class="text-xs shrink-0" style="color: var(--success-text)">{{ t("tools.nwjs.installed") }}</span>
                    <button v-else type="button" class="ui-card-btn shrink-0" :disabled="running" :aria-label="t('tools.nwjs.download_nwjs', { version: item.version })" @click="emit('download', item.version)">{{ t("common.button.download") }}</button>
                  </li>
                </ul>
              </template>
              <template v-else>
                <p v-if="listError" class="text-sm" role="alert" style="color: var(--danger-text)" data-testid="nwjs-list-error">{{ listError }}</p>
                <button type="button" class="ui-card-btn" :aria-disabled="listLoading ? 'true' : undefined" data-testid="nwjs-show-list" @click="loadAvailable">
                  {{ listLoading ? t("tools.nwjs.loading") : listError ? t("common.button.try_again") : t("tools.nwjs.show_versions") }}
                </button>
                <p class="text-xs" style="color: var(--text-muted)">{{ t("tools.nwjs.asks_nwjs_io") }}</p>
              </template>
            </template>
          </section>
        </div>
        <div data-toast-floor class="px-6 py-4 flex flex-wrap items-center justify-end gap-3" style="border-top: 1px solid var(--border); background: var(--bg-inset)">
          <span v-if="running" class="mr-auto text-xs" style="color: var(--text-muted)">{{ t("tools.nwjs.download_goes") }}</span>
          <button type="button" class="ui-card-btn" @click="close">{{ t("common.button.close") }}</button>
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

<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Every in-app download in one ordered list, grouped by what it needs. -->
<script setup lang="ts">
import { usePageResume } from "../composables/usePageResume";
import {computed, nextTick, onBeforeUnmount, onMounted, ref, watch} from 'vue';
import { useEventListener } from "../composables/useEventListener";
import {useRouter} from 'vue-router';
import {
  IconAlertTriangle, IconDownload, IconInfoCircle, IconPackage, IconPlayerPause, IconPlayerPlay, IconReload, IconSettings, IconTrash, IconX,
} from '@tabler/icons-vue';
import {api, type DownloadOffer, type DownloadQueueJob, type DownloadRootStatus, type UpdateDownloadJob} from '../services/api';
import {useUpdateDownloads} from '../composables/useUpdateDownloads';
import {gamesStore} from '../composables/useGamesStore';
import RowCover from '../components/RowCover.vue';
import DownloadRow from '../components/downloads/DownloadRow.vue';
import DownloadSpeedSummary from '../components/downloads/DownloadSpeedSummary.vue';
import DownloadQuickSettings from '../components/downloads/DownloadQuickSettings.vue';
import { formatFixed, t, tCountPlain } from '../i18n';
import {
  forecastText, groupDownloads, holdText, installLabel, isModJob, moveOrder, pauseNeedsConfirm, removeNeedsConfirm, sectionHeading,
  stateChangeAnnouncement, type RowAction,
} from '../utils/downloadQueue';
import {isInstalled} from '../utils/libraryGames';
import {formatSpeed} from '../utils/torrentDownloads';
import {confirmAction} from '../utils/confirm';
import {openInstallArchive} from '../utils/installArchive';
import {notify} from '../utils/toast';
import {SITE_SETTINGS_ROUTE} from '../utils/extensionSiteSettings';

const router = useRouter();
const downloads = useUpdateDownloads();
const {jobs, queue, seeding, runningGames, loaded} = downloads;

const offers = ref<DownloadOffer[]>([]);
const downloadRoots = ref<DownloadRootStatus[]>([]);
const forgettingRoot = ref<string | null>(null);
const settingsOpen = ref(false);
const announcement = ref('');
// After a move, focus goes back to the moved row once the new order arrives.
let pendingFocus: {id: string; action: RowAction} | null = null;
const draggedId = ref<string | null>(null);
const dropIndex = ref<number | null>(null);

const ordered = computed(() => [...jobs.value].sort((a, b) => a.position - b.position));
// A detected archive that a finished download already covers shows once.
const visibleOffers = computed(() => {
  const staged = new Set(jobs.value.map((job) => job.details.archive_path).filter(Boolean));
  return offers.value.filter((offer) => !staged.has(offer.archive_path));
});
const sections = computed(() => groupDownloads(ordered.value, seeding.value, visibleOffers.value));
const waitingIds = computed(() => sections.value.find((section) => section.id === 'upnext')?.jobs.map((job) => job.job_id) ?? []);
const hasUnfinished = computed(() => jobs.value.some((job) => job.kind !== 'browser' && job.state !== 'ready'));
const anyPausable = computed(() => jobs.value.some((job) => ['running', 'queued', 'preparing', 'retry_wait', 'held'].includes(job.state)));
const anyPaused = computed(() => jobs.value.some((job) => job.state === 'paused'));
const forecast = computed(() => queue.value && hasUnfinished.value ? forecastText(queue.value.forecast) : null);
const hold = computed(() => queue.value && hasUnfinished.value ? holdText(queue.value.hold) : '');
const freeBytes = computed(() => queue.value?.forecast.free ?? null);
const missingRoots = computed(() => downloadRoots.value.filter((root) => !root.available));
const empty = computed(() => loaded.value && !sections.value.length && !missingRoots.value.length);

async function loadRoots() {
  try {
    const result = await api.getDownloadRootsStatus();
    downloadRoots.value = result.success ? result.roots ?? [] : [];
  } catch (error) { console.warn('Could not read the download folders', error); }
}

async function forgetRoot(root: DownloadRootStatus) {
  if (!root.forgettable || forgettingRoot.value) return;
  const count = root.queued_jobs;
  const countSentence = tCountPlain('downloads.page.queued_downloads_stored_there_leave', count);
  const confirmed = await confirmAction({
    title: t('downloads.page.forget_root.title'),
    message: t('downloads.page.forget_root.message', { path: root.path, count_sentence: countSentence }),
    confirmLabel: t('downloads.page.forget_root.confirm_button'),
    danger: true,
  });
  if (!confirmed) return;
  forgettingRoot.value = root.path;
  try {
    const result = await api.forgetDownloadRoot(root.path);
    if (!result.success) {
      notify(result.error || t('downloads.page.could_not_forget_the_download'), 'error');
      return;
    }
    downloads.refresh();
    await loadRoots();
  } catch (error) {
    notify(error instanceof Error ? error.message : t('downloads.page.could_not_forget_the_download'), 'error');
  } finally {
    forgettingRoot.value = null;
  }
}

async function loadOffers() {
  try {
    const result = await api.findDownloadOffers();
    offers.value = result.success ? result.offers ?? [] : [];
  } catch (error) { console.warn('Could not read the detected archives', error); }
}

// Announce state changes politely; focus stays where it is.
let previous = new Map<string, DownloadQueueJob>();
watch(jobs, (current) => {
  const messages = current.map((job) => stateChangeAnnouncement(previous.get(job.job_id), job)).filter(Boolean);
  // A finished download may change which detected archives are new.
  const finished = current.some((job) => job.state === 'ready' && previous.get(job.job_id)?.state !== 'ready');
  previous = new Map(current.map((job) => [job.job_id, job]));
  if (messages.length) announcement.value = messages.join(' ');
  if (pendingFocus) {
    const target = pendingFocus;
    pendingFocus = null;
    void nextTick(() => focusRow(target.id, target.action));
  }
  if (finished) void loadOffers();
});

function focusRow(id: string, action: RowAction) {
  const row = document.querySelector<HTMLElement>(`[data-job-id="${CSS.escape(id)}"]`);
  if (!row) return;
  // At the top or the bottom the pressed button is gone: use the other move button.
  const other = action === 'down' ? 'up' : 'down';
  const button = row.querySelector<HTMLElement>(`[data-action="${action}"]:not(:disabled)`)
    ?? row.querySelector<HTMLElement>(`[data-action="${other}"]:not(:disabled)`)
    ?? row.querySelector<HTMLElement>('button:not(:disabled)');
  button?.focus();
}

function gameFor(gameId: number) { return gamesStore.games.value.find((game) => game.id === gameId); }

async function move(job: DownloadQueueJob, to: number, action: RowAction) {
  const order = moveOrder(ordered.value.map((item) => item.job_id), waitingIds.value, job.job_id, to);
  pendingFocus = {id: job.job_id, action};
  if (!(await downloads.reorder(order))) pendingFocus = null;
}

async function onAction(job: DownloadQueueJob, action: RowAction) {
  const index = waitingIds.value.indexOf(job.job_id);
  switch (action) {
    case 'pause':
      if (pauseNeedsConfirm(job) && !(await confirmAction({
        title: t('downloads.page.action.title'),
        message: job.title
          ? t('downloads.page.pause_one.message', { title: job.title })
          : t('downloads.page.pause_one.message_untitled'),
        confirmLabel: t('common.button.pause'), danger: true,
      }))) return;
      await downloads.pause(job.job_id); return;
    case 'resume': await downloads.resume(job.job_id); return;
    case 'now': await downloads.startNow(job.job_id); return;
    case 'retry':
    case 'continue_browser': await downloads.retry(job.job_id); return;
    case 'up': await move(job, index - 1, 'up'); return;
    case 'down': await move(job, index + 1, 'down'); return;
    case 'top': await move(job, 0, 'top'); return;
    case 'install': await downloads.install(job); return;
    case 'reopen': await downloads.reopenBrowser(job.job_id); return;
    case 'choose_file': await downloads.chooseBrowserFile(job.job_id); return;
    case 'use_file': await downloads.answerBrowser(job.job_id, 'use'); return;
    case 'reject_file': await downloads.answerBrowser(job.job_id, 'reject'); return;
    case 'settings':
      void router.push(job.error_code === 'download_root_missing' ? '/settings#in-app-download-folder' : '/settings');
      return;
    case 'extension': void router.push(SITE_SETTINGS_ROUTE); return;
    case 'another': {
      const game = gameFor(job.game_id);
      if (!game) { notify(t('downloads.page.game_is_no_longer'), 'error'); return; }
      downloads.open(game, job.job_id, job.kind === "torrent" ? "" : job.source.site || "f95", isModJob(job) ? "mod" : "game"); return;
    }
    case 'remove':
      if (removeNeedsConfirm(job) && !(await confirmAction({
        title: t('downloads.page.action.remove_this_download'),
        message: job.title
          ? t('downloads.page.remove_one.message', { title: job.title })
          : t('downloads.page.remove_one.message_untitled'),
        confirmLabel: t('common.button.remove'), danger: true,
      }))) return;
      await downloads.remove(job.job_id); return;
  }
}

async function pauseAll() {
  const losing = jobs.value.filter((job) => job.state === 'running' && pauseNeedsConfirm(job));
  if (losing.length && !(await confirmAction({
    title: t('downloads.page.pause_all.title'),
    message: t('downloads.page.pause_all.message', { titles: losing.map((job) => job.title).join(t('common.list_separator')) }),
    confirmLabel: t('downloads.page.pause_all.confirm_button'), danger: true,
  }))) return;
  await downloads.pauseAll();
}

// Native drag for the "Up next" rows; the move buttons do the same by keyboard.
function onDragStart(job: DownloadQueueJob, event: DragEvent) {
  draggedId.value = job.job_id;
  if (event.dataTransfer) { event.dataTransfer.effectAllowed = 'move'; event.dataTransfer.setData('text/plain', job.job_id); }
}
function onDragOver(index: number, event: DragEvent) {
  if (!draggedId.value) return;
  event.preventDefault();
  dropIndex.value = index;
}
async function onDrop(index: number) {
  const id = draggedId.value;
  draggedId.value = null; dropIndex.value = null;
  const job = jobs.value.find((item) => item.job_id === id);
  if (!job || waitingIds.value.indexOf(job.job_id) === index) return;
  await move(job, index, 'up');
}
// A row dragged down lands after the row under the pointer, a row dragged up before it.
function dropMark(section: {id: string; jobs: DownloadQueueJob[]}, index: number) {
  const from = section.id === 'upnext' && dropIndex.value === index ? waitingIds.value.indexOf(draggedId.value ?? '') : -1;
  return {'drop-before': from > index, 'drop-after': from >= 0 && from < index};
}
function onDragEnd() { draggedId.value = null; dropIndex.value = null; }

function offerInstallLabel(offer: DownloadOffer): string {
  const game = gameFor(offer.game_id);
  return installLabel({game_wishlisted: !!game && !isInstalled(game)});
}
const offerRunning = (offer: DownloadOffer) => runningGames.value.includes(offer.game_id);
function installOffer(offer: DownloadOffer) {
  if (offerRunning(offer)) return;
  openInstallArchive({gameId: offer.game_id, archivePath: offer.archive_path});
}
async function dismissOffer(offer: DownloadOffer) {
  offers.value = offers.value.filter((item) => item.key !== offer.key);
  const result = await api.dismissDownloadOffer(offer.key);
  if (!result.success) notify(result.error || t('downloads.page.could_not_dismiss_the_archive'), 'error');
}

const seedText = (job: UpdateDownloadJob) => {
  const ratio = formatFixed(job.ratio ?? 0, 2);
  const speed = formatSpeed(job.upload_speed ?? 0);
  return job.ratio_target
    ? t('downloads.page.ratio_of_target', { ratio, target: formatFixed(job.ratio_target, 1), speed })
    : t('downloads.page.ratio', { ratio, speed });
};

const onFocus = () => { void loadOffers(); void loadRoots(); };
onMounted(() => {
  previous = new Map(jobs.value.map((job) => [job.job_id, job]));
  downloads.startPolling();
  downloads.wantHistory(true);
  void loadOffers();
  void loadRoots();
});
useEventListener(window, 'focus', onFocus);
onBeforeUnmount(() => {
  downloads.wantHistory(false);
});

// A page in the tray may be unloaded (utils/pageResume.ts).
usePageResume("downloads", () => (settingsOpen.value || forgettingRoot.value || draggedId.value ? "the Downloads page is in use" : ""));
</script>

<template>
  <div class="ui-page-column">
    <header class="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h2 class="ui-page-heading text-3xl font-bold mb-2 tracking-tight" style="color: var(--text-primary)">
          <IconDownload class="ui-page-heading-icon" />
          <span>{{ t("downloads.page.downloads") }}</span>
        </h2>
        <p class="text-sm" style="color: var(--text-secondary)">
          {{ t("downloads.page.game_downloads_and_archives_ready") }}
        </p>
      </div>
      <div class="flex flex-wrap gap-2">
        <template v-if="jobs.length">
          <button type="button" class="tool-btn" :disabled="!anyPausable" data-testid="pause-all" @click="pauseAll"><IconPlayerPause class="w-4 h-4" />{{ t("downloads.page.pause_all") }}</button>
          <button type="button" class="tool-btn" :disabled="!anyPaused" data-testid="resume-all" @click="downloads.resumeAll()"><IconPlayerPlay class="w-4 h-4" />{{ t("downloads.page.resume_all") }}</button>
        </template>
        <button type="button" class="tool-btn" :disabled="!queue" :title="queue ? undefined : t('downloads.page.loading_the_download_settings')" data-testid="download-settings-button" @click="settingsOpen = true"><IconSettings class="w-4 h-4" />{{ t("downloads.page.settings") }}</button>
      </div>
    </header>

    <DownloadQuickSettings v-if="queue" v-model="settingsOpen" :settings="queue.settings" @saved="downloads.refresh()" />

    <p class="sr-only" role="status" aria-live="polite" data-testid="downloads-live">{{ announcement }}</p>

    <div class="space-y-4">
      <div
        v-for="root in missingRoots"
        :key="root.path"
        class="banner"
        role="status"
        data-testid="missing-download-root"
        :data-root-path="root.path"
      >
        <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
        <div class="flex-1 min-w-0">
          <p class="font-medium">
            {{ root.current ? t("downloads.page.current_in_app_download_folder") : t("downloads.page.download_folder_not_available") }}
          </p>
          <p class="text-xs mt-0.5 font-mono break-all" style="color: var(--text-primary)">{{ root.path }}</p>
          <p class="text-xs mt-1" style="color: var(--text-secondary)">
            <template v-if="root.current">
              {{ t("downloads.page.reconnect_this_drive_or_choose") }}
            </template>
            <template v-else-if="root.queued_jobs > 0">
              {{ tCountPlain("downloads.page.queued_downloads_are_stored_here", root.queued_jobs) }}
            </template>
            <template v-else>
              {{ t("downloads.page.downloads_stored_here_are_waiting") }}
            </template>
          </p>
        </div>
        <button
          v-if="root.forgettable"
          type="button"
          class="tool-btn shrink-0"
          :disabled="forgettingRoot === root.path"
          data-testid="forget-download-root"
          @click="forgetRoot(root)"
        >
          <IconTrash class="w-4 h-4" aria-hidden="true" />{{ t("downloads.page.forget_this_folder") }}
        </button>
        <button
          v-else-if="root.current"
          type="button"
          class="tool-btn shrink-0"
          data-testid="missing-root-settings"
          @click="router.push('/settings#in-app-download-folder')"
        >
          <IconSettings class="w-4 h-4" aria-hidden="true" />{{ t("downloads.page.open_settings") }}
        </button>
      </div>

      <div v-if="hold" class="banner" role="status" data-testid="hold-banner">
        <IconInfoCircle class="w-4 h-4 shrink-0 mt-0.5" />
        <div class="flex-1 min-w-0">
          <p>{{ hold }}</p>
          <p v-if="queue?.hold_keeps_running.length" class="text-xs mt-1" style="color: var(--text-muted)">{{ t("downloads.page.downloads_that_cannot_continue_later") }}</p>
        </div>
        <button v-if="queue?.hold !== 'local_only'" type="button" class="tool-btn" data-testid="resume-now" @click="downloads.resumeNow()">{{ t("downloads.page.resume_now") }}</button>
      </div>

      <template v-if="queue && jobs.length">
        <DownloadSpeedSummary :queue="queue" :jobs="jobs" />
        <p v-if="forecast" class="text-sm flex items-start gap-2" :style="{ color: forecast.warning ? 'var(--danger-text)' : 'var(--text-secondary)' }" data-testid="download-forecast">
          <IconAlertTriangle v-if="forecast.warning" class="w-4 h-4 shrink-0 mt-0.5" />{{ forecast.text }}
        </p>
      </template>

      <div v-if="empty" class="empty" data-testid="downloads-empty">
        <IconDownload class="w-10 h-10 mx-auto mb-3" style="color: var(--text-muted)" />
        <p class="font-medium" style="color: var(--text-primary)">{{ t("downloads.page.no_downloads") }}</p>
        <p class="text-sm mt-1" style="color: var(--text-secondary)">{{ t("downloads.page.choose_download_update") }}</p>
        <button type="button" class="tool-btn mt-4" @click="router.push('/updates')"><IconReload class="w-4 h-4" />{{ t("downloads.page.open_updates") }}</button>
      </div>

      <section v-for="section in sections" :key="section.id" :aria-labelledby="`section-${section.id}`" :data-testid="`section-${section.id}`">
        <h3 :id="`section-${section.id}`" class="text-sm font-semibold mb-2 uppercase tracking-wide" style="color: var(--text-secondary)">
          {{ sectionHeading(section, queue ?? undefined) }}
        </h3>
        <ul class="section-rows ui-flat-rows" :class="{ attention: section.id === 'needs' }" @dragleave.self="dropIndex = null">
          <DownloadRow
            v-for="(job, index) in section.jobs"
            :key="job.job_id"
            :class="{ dragging: draggedId === job.job_id, ...dropMark(section, index) }"
            :job="job"
            :game="gameFor(job.game_id)"
            :free-bytes="freeBytes"
            :game-running="runningGames.includes(job.game_id)"
            :can-move-up="section.id === 'upnext' && index > 0"
            :can-move-down="section.id === 'upnext' && index < section.jobs.length - 1"
            :draggable="section.id === 'upnext' && section.jobs.length > 1"
            @action="onAction(job, $event)"
            @seed="(seed, remember) => downloads.answerSeed(job.job_id, seed, remember)"
            @dragstart="onDragStart(job, $event)"
            @dragend="onDragEnd"
            @dragover="section.id === 'upnext' && onDragOver(index, $event)"
            @drop.prevent="section.id === 'upnext' && onDrop(index)"
          />

          <li v-for="offer in section.offers" :key="offer.key" class="plain-row" data-testid="download-offer">
            <div class="flex items-start gap-3">
              <RowCover :game="gameFor(offer.game_id)" :title="offer.game_title" />
              <div class="min-w-0 flex-1">
                <p class="font-semibold truncate" style="color: var(--text-primary)">{{ offer.game_title }}</p>
                <p class="text-xs mt-0.5 truncate" style="color: var(--text-muted)" :title="offer.archive_path">
                  {{ t("downloads.page.found_in_your_browser_downloads", { latest_version: offer.archive_version || offer.latest_version }) }}
                </p>
                <p v-if="offerRunning(offer)" class="text-xs mt-1" style="color: var(--text-muted)">{{ t("downloads.page.close_the_game_to_install") }}</p>
              </div>
            </div>
            <div class="flex flex-wrap gap-2 mt-3">
              <button type="button" class="tool-btn primary" :disabled="offerRunning(offer)" :title="offerRunning(offer) ? t('downloads.page.close_the_game_to_install_the_update') : offerInstallLabel(offer)" @click="installOffer(offer)"><IconPackage class="w-4 h-4" />{{ offerInstallLabel(offer) }}</button>
              <button type="button" class="tool-btn" :title="t('downloads.page.hide_this_archive_the_file')" @click="dismissOffer(offer)"><IconX class="w-4 h-4" />{{ t("downloads.page.dismiss") }}</button>
            </div>
          </li>

          <li v-for="torrent in section.seeding" :key="torrent.job_id" class="plain-row" data-testid="seeding-row">
            <div class="flex items-start gap-3">
              <RowCover :game="gameFor(torrent.game_id)" :title="torrent.title || t('downloads.page.torrent')" />
              <div class="min-w-0 flex-1">
                <p class="font-semibold truncate" style="color: var(--text-primary)">{{ torrent.title || t("downloads.page.torrent") }}</p>
                <p class="text-xs mt-0.5 font-mono" style="color: var(--text-muted)">{{ seedText(torrent) }}</p>
              </div>
            </div>
            <div class="flex gap-2 mt-3">
              <button type="button" class="tool-btn" @click="downloads.stopSeeding(torrent.job_id)"><IconTrash class="w-4 h-4" />{{ t("downloads.page.stop_seeding") }}</button>
            </div>
          </li>
        </ul>
      </section>
    </div>
  </div>
</template>

<style scoped>
.tool-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.4rem;
  padding: 0.45rem 0.9rem;
  border-radius: var(--radius-lg);
  font-size: 0.875rem;
  font-weight: var(--button-weight, 500);
  background: var(--button-bg);
  border: var(--button-border-width) solid var(--button-border);
  color: var(--button-text);
}
.tool-btn.primary { --button-hover-border: var(--brand); --button-hover-text: var(--on-brand); background: var(--brand); border-color: var(--brand); color: var(--on-brand); }
.tool-btn:hover:not(:disabled) { background: var(--button-hover-bg); border-color: var(--button-hover-border, var(--button-border)); color: var(--button-hover-text, var(--button-text)); }
.tool-btn.primary:hover:not(:disabled) { background: var(--brand); filter: brightness(1.1); }
.tool-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.tool-btn:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.banner {
  display: flex;
  align-items: flex-start;
  gap: 0.6rem;
  padding: 0.75rem 1rem;
  border-radius: var(--radius-xl);
  font-size: 0.875rem;
  color: var(--warning-text);
  background: var(--tag-yellow-bg);
  border: 1px solid var(--tag-yellow-border);
}
.empty {
  text-align: center;
  padding: 3rem 1rem;
  border-radius: var(--radius-xl);
  border: 1px dashed var(--border-hover);
}
/* One card per section; its rows are flat. */
.section-rows {
  padding: 0.25rem 1rem;
  border-radius: var(--radius-xl);
  background: var(--bg-surface);
  border: 1px solid var(--border);
}
.section-rows.attention { border-color: var(--danger-border); }
.plain-row {
  list-style: none;
  padding-block: 0.85rem;
}
</style>

<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- One download on the Downloads page: its state, progress, cause and actions. -->
<script setup lang="ts">
import {computed, ref} from 'vue';
import {
  IconAlertTriangle, IconArrowBarToUp, IconArrowDown, IconArrowUp, IconGripVertical, IconPackage,
  IconPlayerPause, IconPlayerPlay, IconPuzzle, IconRefresh, IconSettings, IconSwitchHorizontal, IconTrash, IconBolt,
  IconExternalLink, IconFolderOpen, IconCheck, IconX,
} from '@tabler/icons-vue';
import { formatDateTime, formatFixed, t } from '../../i18n';
import type {DownloadQueueJob, GameRecord} from '../../services/api';
import RowCover from '../RowCover.vue';
import {
  FAILURE_ACTION_LABELS, awaitsSeedAnswer, failureInfo, installLabel, isOlderPartJob, jobName, jobPart, percentOf, progressText, rowActions,
  sectionOf, sourceLabel, stateText, type RowAction,
} from '../../utils/downloadQueue';

const props = defineProps<{
  job: DownloadQueueJob;
  game?: GameRecord | undefined;
  /** Free bytes on the downloads drive, for the disk failure sentence. */
  freeBytes: number | null;
  /** A running game blocks installation. */
  gameRunning: boolean;
  canMoveUp: boolean;
  canMoveDown: boolean;
  /** Rows in "Up next" can be dragged. */
  draggable: boolean;
}>();
const emit = defineEmits<{
  action: [action: RowAction];
  seed: [seed: boolean, remember: boolean];
  dragstart: [event: DragEvent];
  dragend: [];
}>();

const rememberSeed = ref(false);
const percent = computed(() => percentOf(props.job));
const failure = computed(() => props.job.state === 'attention' ? failureInfo(props.job, props.freeBytes) : null);
const needsAttention = computed(() => sectionOf(props.job) === 'needs');
const seedQuestion = computed(() => awaitsSeedAnswer(props.job));
const actions = computed(() => rowActions(props.job).filter((action) => {
  if (action === 'up') return props.canMoveUp;
  if (action === 'down') return props.canMoveDown;
  if (action === 'top') return props.canMoveUp;
  return true;
}));
const progress = computed(() => progressText(props.job));
const finished = computed(() => props.job.kind === 'browser' && props.job.finished_at
  ? new Date(props.job.finished_at * 1000) : null);
const sourceLine = computed(() => {
  const parts = [sourceLabel(props.job)];
  if (props.job.source.label) parts.push(props.job.source.label);
  if (props.job.source.part) parts.push(t('downloads.row.part', { part: props.job.source.part }));
  return parts.join(' · ');
});
const indeterminate = computed(() => props.job.state === 'running' && (percent.value === null || !!props.job.details.hint));
const barShown = computed(() => ['running', 'paused', 'queued', 'held', 'retry_wait'].includes(props.job.state) && (props.job.bytes_done > 0 || props.job.state === 'running'));

const LABELS: Record<Exclude<RowAction, "install">, string> = {
  ...FAILURE_ACTION_LABELS,
  pause: t('downloads.row.pause'), resume: t('downloads.row.resume'), now: t('downloads.row.download_now'), up: t('downloads.row.move_up'), down: t('downloads.row.move_down'), top: t('downloads.row.to_the_top'),
};
const ICONS = {
  pause: IconPlayerPause, resume: IconPlayerPlay, now: IconBolt, up: IconArrowUp, down: IconArrowDown,
  top: IconArrowBarToUp, remove: IconTrash, install: IconPackage, retry: IconRefresh,
  another: IconSwitchHorizontal, settings: IconSettings, extension: IconPuzzle,
  continue_browser: IconExternalLink, reopen: IconExternalLink, choose_file: IconFolderOpen, use_file: IconCheck, reject_file: IconX,
} satisfies Record<RowAction, unknown>;
// The move buttons show only their icon; the label is for assistive technology.
const iconOnly = (action: RowAction) => action === 'up' || action === 'down' || action === 'top';
const actionLabel = (action: RowAction) => action === 'install'
  ? installLabel(props.job)
  : LABELS[action];
// One filled button per row: the step that moves the download forward.
const isPrimary = (action: RowAction) => action === 'install' || action === 'resume' || action === 'use_file' || action === 'continue_browser' || (action === 'now' && props.job.state !== 'paused');
const disabled = (action: RowAction) => action === 'install' && props.gameRunning;
</script>

<template>
  <li
    class="row"
    :data-job-id="job.job_id"
    data-testid="download-row"
    :draggable="draggable"
    @dragstart="emit('dragstart', $event)"
    @dragend="emit('dragend')"
  >
    <div class="flex items-start gap-3">
      <IconGripVertical v-if="draggable" class="grip w-4 h-4 mt-1 shrink-0" aria-hidden="true" />
      <RowCover :game="game" :title="job.title" />
      <div class="min-w-0 flex-1">
        <div class="flex items-center gap-2 flex-wrap min-w-0">
          <span class="font-semibold truncate" style="color: var(--text-primary)" :title="job.title">{{ job.title || t("downloads.row.unknown_game") }}</span>
          <span v-if="jobPart(job)" class="chip shrink-0" data-testid="download-part">{{ jobPart(job) }}</span>
          <span v-if="job.version && !isOlderPartJob(job)" class="chip font-mono shrink-0">{{ job.version }}</span>
        </div>
        <p class="text-xs mt-0.5 truncate" style="color: var(--text-muted)">{{ sourceLine }}</p>
        <p class="text-sm mt-1 flex items-center gap-1.5" :style="{ color: needsAttention ? 'var(--danger-text)' : 'var(--text-secondary)' }" data-testid="download-state">
          <IconAlertTriangle v-if="needsAttention" class="w-4 h-4 shrink-0" aria-hidden="true" />
          {{ stateText(job) }}
        </p>
        <p v-if="failure?.sentence" class="text-sm mt-1" style="color: var(--text-secondary)" data-testid="download-failure">{{ failure.sentence }}</p>
        <p v-if="job.state === 'paused' && !job.can_continue && job.bytes_done === 0 && job.kind === 'host'" class="text-xs mt-1" style="color: var(--text-muted)">{{ t("downloads.row.this_host_cannot_continue") }}</p>
        <div v-if="barShown" class="bar mt-2" role="progressbar" :aria-label="t('downloads.row.progress', { job: jobName(job) })" :aria-valuenow="percent ?? undefined" aria-valuemin="0" aria-valuemax="100">
          <div class="bar-fill" :class="{ indeterminate, idle: job.state !== 'running' }" :style="!indeterminate && percent !== null ? { width: percent + '%' } : undefined"></div>
        </div>
        <p v-if="progress || finished" class="text-xs mt-1.5 font-mono" style="color: var(--text-muted)">
          {{ progress }}<template v-if="progress && finished"> · </template><time v-if="finished" :datetime="finished.toISOString()">{{ formatDateTime(finished) }}</time>
        </p>
        <p v-if="job.state === 'ready' && gameRunning && !seedQuestion" class="text-xs mt-1.5" style="color: var(--text-muted)">{{ job.installs_part ? t("downloads.row.close_the_game_to_install") : t("downloads.row.close_the_game_to_install_the_update") }}</p>

        <div v-if="seedQuestion" class="mt-2 space-y-2" data-testid="seed-question">
          <p class="text-sm" style="color: var(--text-primary)">{{ job.details.ratio_target ? t("downloads.row.keep_seeding_this_torrent_until", { ratio_target: formatFixed(job.details.ratio_target, 1) }) : t("downloads.row.keep_seeding_this_torrent") }}</p>
          <div class="flex flex-wrap items-center gap-2">
            <button type="button" class="row-btn" @click="emit('seed', true, rememberSeed)">{{ t("downloads.row.seed") }}</button>
            <button type="button" class="row-btn" @click="emit('seed', false, rememberSeed)">{{ t("downloads.row.dont_seed") }}</button>
            <label class="flex items-center gap-1.5 text-xs" style="color: var(--text-secondary)">
              <input v-model="rememberSeed" type="checkbox" />{{ t("downloads.row.dont_ask_again") }}
            </label>
          </div>
        </div>
      </div>
    </div>
    <div v-if="actions.length" class="actions mt-3 flex flex-wrap items-center gap-2">
      <button
        v-for="action in actions"
        :key="action"
        type="button"
        class="row-btn"
        :class="{ 'icon-only': iconOnly(action), primary: isPrimary(action) }"
        :data-action="action"
        :data-controller-primary="isPrimary(action) && !disabled(action) ? '' : undefined"
        :aria-label="iconOnly(action) ? `${actionLabel(action)}: ${jobName(job)}` : actionLabel(action)"
        :title="disabled(action) ? (job.installs_part ? t('downloads.row.close_the_game_to_install_the_part') : t('downloads.row.close_the_game_to_install_hint')) : actionLabel(action)"
        :disabled="disabled(action)"
        @click="emit('action', action)"
      >
        <component :is="ICONS[action]" class="w-4 h-4" aria-hidden="true" />
        <span v-if="!iconOnly(action)">{{ actionLabel(action) }}</span>
      </button>
    </div>
  </li>
</template>

<style scoped>
.row {
  position: relative;
  list-style: none;
  padding-block: 0.85rem;
}
.row[draggable="true"] { cursor: grab; }
.row.dragging { opacity: 0.5; }
/* The drop mark lies on the line between two rows. */
.row.drop-before::before,
.row.drop-after::after {
  content: "";
  position: absolute;
  inset-inline: 0;
  height: 3px;
  border-radius: var(--radius-full);
  background: var(--brand);
  pointer-events: none;
}
.row.drop-before::before { top: -2px; }
.row.drop-after::after { bottom: -2px; }
.grip { color: var(--text-muted); }
.chip {
  padding: 0.05rem 0.45rem;
  border-radius: var(--radius-md);
  font-size: 0.75rem;
  background: var(--bg-overlay);
  color: var(--text-secondary);
  border: 1px solid var(--border);
}
.bar {
  position: relative;
  height: 0.35rem;
  border-radius: var(--radius-full);
  background: var(--bg-overlay);
  overflow: hidden;
}
.bar-fill {
  height: 100%;
  border-radius: inherit;
  background: var(--brand);
  transition: width var(--motion-base) ease;
}
.bar-fill.idle { background: var(--text-muted); }
.bar-fill.indeterminate { width: 35%; animation: slide 1.2s ease-in-out infinite; }
@keyframes slide {
  from { transform: translateX(-100%); }
  to { transform: translateX(290%); }
}
@media (prefers-reduced-motion: reduce) {
  .bar-fill.indeterminate { animation: none; width: 100%; opacity: 0.5; }
}
.row-btn {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.35rem 0.75rem;
  border-radius: var(--radius-lg);
  font-size: 0.8125rem;
  font-weight: var(--button-weight, 500);
  background: var(--button-bg);
  border: var(--button-border-width) solid var(--button-border);
  color: var(--button-text);
}
.row-btn.icon-only { padding: 0.35rem 0.45rem; }
.row-btn.primary { --button-hover-border: var(--brand); --button-hover-text: var(--on-brand); background: var(--brand); border-color: var(--brand); color: var(--on-brand); }
.row-btn:hover:not(:disabled) { background: var(--button-hover-bg); border-color: var(--button-hover-border, var(--button-border)); color: var(--button-hover-text, var(--button-text)); }
.row-btn.primary:hover:not(:disabled) { filter: brightness(1.1); background: var(--brand); }
.row-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.row-btn:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
</style>

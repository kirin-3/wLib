<script setup lang="ts">
// SPDX-License-Identifier: GPL-3.0-or-later
// One list row. Props are primitives and handlers are emitted with the game, so
// the parent can bind method references and Vue skips this row when only
// another game changed.
import { computed } from "vue";
import {
  IconArrowBigUpFilled,
  IconCheck,
  IconHeartFilled,
  IconLoader2,
  IconDownload,
  IconFolderPlus,
  IconPlayerPlayFilled,
  IconPlayerStopFilled,
  IconPointFilled,
} from "@tabler/icons-vue";
import { t } from "../../i18n";
import CoverImage from "../CoverImage.vue";
import CoverPlaceholder from "../CoverPlaceholder.vue";
import type { GameRecord } from "../../services/api";
import { resolveDisplayedDevelopmentStatus } from "../../utils/manualDetails";
import { gameCoverSrc } from "../../utils/gameCover";
import { moveLabel, queuedGameNote } from "../../utils/gameFiles";
import {
  formatLastPlayed,
  formatPlaytime,
  getEffectiveLaunchTargets,
  getGamePlayStatusMeta,
  hasAdditionalLaunchTargets,
  hasAvailableUpdate,
  hasUnplayedUpdate,
  isInstalled,
  isWishlisted,
} from "../../utils/libraryGames";
import { updateTagPresentation } from "../../utils/libraryUpdateAction";

const props = defineProps<{
  game: GameRecord;
  selected: boolean;
  running: boolean;
  backingUpSaves?: boolean;
  /** "moving" or "waiting" while the game is in the move queue. */
  moveState?: "" | "moving" | "waiting";
  movePercent?: number;
  /** The queued job copies the game and keeps its original folder. */
  moveCopy?: boolean;
  canDownloadUpdate: boolean;
  downloadStatus: string;
  downloadRunning: boolean;
  downloadReady: boolean;
  primary: boolean;
  /** True while the library is in selection mode; only then the row exposes its selected state. */
  selectionMode: boolean;
  /** Position in the table for assistive technology (the header row is 1). */
  rowIndex: number;
}>();
const emit = defineEmits<{
  activate: [game: GameRecord, event: MouseEvent | KeyboardEvent];
  contextmenu: [game: GameRecord, event: MouseEvent | KeyboardEvent];
  "toggle-game": [game: GameRecord];
  "target-select": [game: GameRecord, event: Event];
  "download-update": [game: GameRecord];
}>();

const installed = computed(() => isInstalled(props.game));
const manualStatus = computed(() =>
  props.game.development_status ? resolveDisplayedDevelopmentStatus({ development_status: props.game.development_status }) : null,
);
const wishlisted = computed(() => isWishlisted(props.game));
const hasStatePills = computed(
  () =>
    wishlisted.value ||
    !!manualStatus.value ||
    !!props.game.thread_completed ||
    props.game.thread_onhold === 1 ||
    props.game.thread_abandoned === 1,
);
const updateAvailable = computed(() => hasAvailableUpdate(props.game));
const unplayed = computed(() => hasUnplayedUpdate(props.game));
const playStatus = computed(() => getGamePlayStatusMeta(props.game));
// An unplayed game shows a dash in both columns, like the cards that leave playtime out.
const playtimeText = computed(() => (props.game.playtime_seconds ? formatPlaytime(props.game.playtime_seconds) : ""));
const lastPlayedText = computed(() => (props.game.last_played ? formatLastPlayed(props.game.last_played) : ""));
const quietPlay = computed(() => !props.running && !props.backingUpSaves && installed.value);
const additionalTargets = computed(() => hasAdditionalLaunchTargets(props.game, props.running || !!props.backingUpSaves));
const effectiveTargets = computed(() => (additionalTargets.value ? getEffectiveLaunchTargets(props.game) : []));
const playLabel = computed(() => (props.backingUpSaves
  ? t("library.card.backing_up_saves_of", { title: props.game.title })
  : !installed.value ? t("library.card.set_up_game", { title: props.game.title })
    : props.running ? t("library.card.stop_game", { title: props.game.title })
      : t("library.card.play_game", { title: props.game.title })));
const updateTag = computed(() => updateTagPresentation({
  version: props.game.latest_version,
  canDownload: props.canDownloadUpdate,
  running: props.running,
  downloadStatus: props.downloadStatus,
  downloadRunning: props.downloadRunning,
  downloadReady: props.downloadReady,
  selectionMode: props.selectionMode,
}));
const onUpdateClick = (event: MouseEvent) => {
  event.stopPropagation();
  emit("download-update", props.game);
};
</script>

<template>
    <tr
      :data-game-id="game.id"
      :data-controller-primary="primary ? '' : undefined"
      tabindex="0"
      role="row"
      :aria-rowindex="rowIndex"
      :aria-label="game.title"
      :aria-describedby="updateAvailable ? `versions-${game.id} library-item-hint` : 'library-item-hint'"
      @keydown.enter.self.prevent="emit('activate', game, $event)"
      @keydown.space.self.prevent="emit('activate', game, $event)"
      class="game-row"
      :class="{ 'is-running': running, 'is-selected': selected }"
      :aria-selected="selectionMode ? selected : undefined"
      @mousedown.shift.prevent
      @click="emit('activate', game, $event)"
      @contextmenu="emit('contextmenu', game, $event)"
      @keydown="emit('contextmenu', game, $event)"
    >
      <td class="col-title library-table-title">
        <div class="flex items-center gap-2 min-w-0">
          <!-- In selection mode every row shows its mark: an empty circle, or the accent check when selected. -->
          <span
            v-if="selectionMode || selected"
            class="row-selection-mark"
            :class="{ 'is-empty': !selected }"
            aria-hidden="true"
          ><IconCheck v-if="selected" class="w-3 h-3" stroke-width="3" /></span>
          <span v-if="gameCoverSrc(game)" class="cover-thumb w-8 h-8 shrink-0">
            <CoverImage :game="game" img-class="w-8 h-8 rounded-sm object-cover" />
          </span>
          <CoverPlaceholder v-else :title="game.title" class="w-8 h-8 rounded-sm shrink-0" />
          <button
            @click.stop="emit('activate', game, $event)"
            class="row-title-btn truncate text-left font-semibold"
            :title="game.title"
          >
            {{ game.title }}
          </button>
          <IconHeartFilled
            v-if="game.is_favorite"
            class="w-3.5 h-3.5 shrink-0"
            style="color: var(--favorite)"
            role="img"
            :aria-label="t('library.card.favorite')"
          />
          <span
            v-if="running"
            class="running-label shrink-0"
            ><IconPointFilled class="w-2.5 h-2.5" aria-hidden="true" />{{ t("library.card.running") }}</span
          >
          <span
            v-else-if="backingUpSaves"
            class="running-label shrink-0"
            role="status"
            ><IconLoader2 class="w-3 h-3 animate-spin" aria-hidden="true" />{{ t("library.card.backing_up_saves") }}</span
          >
          <IconLoader2
            v-if="game.metadata_pending"
            class="w-3.5 h-3.5 shrink-0 animate-spin"
            style="color: var(--text-muted)"
            role="img"
            :aria-label="t('library.card.fetching_f95_info_label')"
          />
        </div>
      </td>
      <td class="col-version">
        <span v-if="updateAvailable" :id="`versions-${game.id}`" hidden>{{ t("library.card.installed_and_update", { installed: game.version || t("library.card.unknown"), latest: game.latest_version ?? "" }) }}</span>
        <div class="row-versions flex items-center gap-1">
          <span class="row-version-text font-mono text-xs" dir="rtl" :title="game.version || t('library.card.unknown')"><bdi dir="ltr">{{ game.version || t("library.card.unknown") }}</bdi></span>
          <component
            v-if="updateAvailable"
            :is="selectionMode ? 'span' : 'button'"
            :type="selectionMode ? undefined : 'button'"
            class="update-marker"
            :aria-label="selectionMode ? undefined : updateTag.ariaLabel"
            :title="updateTag.title"
            :onClick="selectionMode ? undefined : onUpdateClick"
          ><span class="update-marker-body"><IconLoader2
              v-if="updateTag.showStatus && updateTag.downloading"
              class="update-marker-icon animate-spin"
              aria-hidden="true"
            /><IconDownload
              v-else-if="updateTag.showStatus"
              class="update-marker-icon"
              aria-hidden="true"
            /><IconArrowBigUpFilled
              v-else
              class="update-marker-icon"
              aria-hidden="true"
            /><span v-if="updateTag.showStatus" class="update-marker-status">{{ updateTag.statusText }}</span
            ><template v-else><span>{{ t("library.card.update") }}</span><span class="update-marker-version" dir="rtl"><bdi dir="ltr">{{ game.latest_version }}</bdi></span></template></span></component>
          <span v-if="unplayed" class="unplayed-label">{{ t("library.card.unplayed") }}</span>
        </div>
      </td>
      <td class="col-status library-table-clip" :title="playStatus.label">
        <div v-if="moveState" class="row-move" role="status">
          <span class="row-move-label">{{ moveLabel(moveState, movePercent ?? 0, !!moveCopy) }}</span>
          <span v-if="moveState === 'moving'" class="row-move-track" aria-hidden="true"><span class="row-move-fill" :style="{ width: `${movePercent ?? 0}%` }"></span></span>
        </div>
        <span
          v-else
          class="ui-status-inline whitespace-nowrap"
          :class="playStatus.toneClass"
          ><component
            :is="playStatus.icon"
            class="ui-status-icon"
            aria-hidden="true"
          />{{ playStatus.label }}</span
        >
      </td>
      <td class="col-state">
        <div v-if="hasStatePills" class="flex items-center gap-1">
          <span v-if="wishlisted" class="wishlist-pill shrink-0">{{ t("library.card.wishlist") }}</span>
          <span
            v-if="manualStatus"
            class="shrink-0"
            :class="`${manualStatus.tone}-pill`"
            :title="manualStatus.attribution"
          >{{ manualStatus.label }}</span>
          <template v-else>
            <span v-if="game.thread_completed" class="finished-pill shrink-0" :title="t('library.card.observed_from_source')">{{ t("library.card.completed") }}</span>
            <span v-if="game.thread_onhold === 1" class="onhold-pill shrink-0" :title="t('library.card.observed_from_source')">{{ t("library.card.on_hold") }}</span>
            <span v-if="game.thread_abandoned === 1" class="abandoned-pill shrink-0" :title="t('library.card.observed_from_source')">{{ t("library.card.abandoned") }}</span>
          </template>
        </div>
        <span v-else class="row-empty"><span aria-hidden="true">—</span><span class="sr-only">{{ t("library.card.none") }}</span></span>
      </td>
      <td
        class="col-engine library-table-clip text-xs"
        :title="game.engine || t('library.card.unknown')"
      >
        {{ game.engine || t("library.card.unknown") }}
      </td>
      <td class="col-playtime row-tabular text-xs">
        <template v-if="playtimeText">{{ playtimeText }}</template>
        <span v-else class="row-empty" :title="t('library.card.not_played_yet')"><span aria-hidden="true">—</span><span class="sr-only">{{ t("library.card.not_played_yet") }}</span></span>
      </td>
      <td
        class="col-last-played row-tabular text-xs"
        :title="game.last_played || t('library.card.not_played_yet')"
      >
        <template v-if="lastPlayedText">{{ lastPlayedText }}</template>
        <span v-else class="row-empty"><span aria-hidden="true">—</span><span class="sr-only">{{ t("library.card.not_played_yet") }}</span></span>
      </td>
      <td class="col-actions">
        <div class="flex items-center justify-end gap-1">
          <button
            @click.stop="emit('toggle-game', game)"
            :disabled="!!moveState || !!backingUpSaves"
            :title="moveState ? queuedGameNote(!!moveCopy) : backingUpSaves ? t('library.card.backing_up_saves') : playLabel"
            class="play-btn rounded-md"
            :class="[
              !installed ? 'ui-setup-btn row-setup-btn' : running ? 'ui-stop-btn row-play-icon-btn' : 'ui-play-btn row-play-icon-btn',
              { 'play-quiet': quietPlay },
            ]"
            :aria-label="playLabel"
          >
            <IconLoader2
              v-if="backingUpSaves"
              class="w-4 h-4 animate-spin"
              aria-hidden="true"
            />
            <IconPlayerStopFilled
              v-else-if="installed && running"
              class="w-4 h-4"
              aria-hidden="true"
            />
            <template v-else-if="!installed">
              <IconFolderPlus class="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
              <span>{{ t("library.card.set_up") }}</span>
            </template>
            <IconPlayerPlayFilled v-else class="w-4 h-4" aria-hidden="true" />
          </button>
          <select
            v-if="additionalTargets"
            :aria-label="t('library.card.choose_launch_target', { title: game.title })"
            :title="t('library.card.choose_launch_target', { title: game.title })"
            class="table-target-select"
            data-page-kept
            @click.stop
            @change="emit('target-select', game, $event)"
          >
            <option value="">▾</option>
            <template v-for="target in effectiveTargets" :key="target.id">
              <option v-if="target.separatorBefore" value="" disabled role="separator">────────</option>
              <option :value="target.id">
                {{ target.label }}
              </option>
            </template>
          </select>
        </div>
      </td>
    </tr>
</template>

<style scoped>
.is-selected { box-shadow: inset 0 0 0 3px var(--brand); }
.running-label {
  display: inline-flex;
  align-items: center;
  gap: 0.2rem;
  background: var(--brand);
  color: var(--on-brand);
  border-radius: var(--radius-sm);
  padding: 0.15rem 0.35rem;
  font-size: 0.75rem;
  font-weight: 700;
}
.row-selection-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  width: 1.25rem;
  height: 1.25rem;
  border: 2px solid var(--brand);
  border-radius: var(--radius-full);
  background: var(--brand);
  color: var(--on-brand);
}
.row-selection-mark.is-empty {
  border-color: var(--text-secondary);
  background: transparent;
}
.row-empty {
  color: var(--text-muted);
}
.wishlist-pill,
.ongoing-pill,
.finished-pill,
.onhold-pill,
.abandoned-pill {
  display: inline-flex;
  align-items: center;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 0.15rem 0.35rem;
  background: var(--bg-raised);
  color: var(--text-primary);
  font-size: 0.75rem;
  font-weight: 700;
  line-height: 1.2;
}
.finished-pill {
  color: var(--success-text);
}
.onhold-pill {
  color: var(--warning-text);
}
.abandoned-pill {
  color: var(--danger-text);
}
td {
  min-width: 0;
  padding: 0 0.5rem;
  white-space: nowrap;
}
td:first-child {
  padding-left: 0.75rem;
}
td:last-child {
  padding-right: 0.75rem;
}
.game-row {
  border-bottom: 1px solid var(--border);
  min-height: 3.25rem;
  cursor: pointer;
}
.row-tabular {
  font-variant-numeric: tabular-nums;
}
button:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 3px;
}
/* Fits the longest built-in status ("Waiting for update"); longer custom names truncate. */
.library-table-clip {
  max-width: 10.5rem;
  overflow: hidden;
  text-overflow: ellipsis;
}
.library-table-title {
  color: var(--text-primary);
}
.row-version-text {
  display: inline-block;
  max-width: min(100%, 9rem);
  overflow: hidden;
  text-overflow: ellipsis;
  vertical-align: bottom;
}

.col-state > div {
  flex-wrap: wrap;
}
@container (max-width: 46rem) {
  .game-row {
    min-height: 4.25rem;
    grid-template-rows: 2.25rem 1.5rem;
    align-content: center;
  }
  .col-status { grid-area: 2 / 1; padding-left: 0.75rem; }
  .col-actions { grid-area: 1 / -2 / 3; }
  .col-version { grid-area: 1 / 2 / 3; }
}
@container (max-width: 34rem) {
  .game-row {
    min-height: 5.375rem;
    grid-template-rows: 2.25rem 1.25rem 1.375rem;
  }
  .col-version { grid-area: 3 / 1 / 4 / -1; padding-left: 0.75rem; }
  .col-actions { grid-area: 1 / 2 / 3; }
}
.game-row:hover {
  background: var(--bg-raised);
}
/* Inset, so the table edge and the next row never clip the ring. */
.game-row:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: -2px;
}
.game-row.is-selected:focus-visible {
  outline-color: var(--text-primary);
}
/* A running row is tinted and its title carries the "Running" label; no side bar. */
.game-row.is-running {
  background: var(--brand-glow);
}
.play-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 2.25rem;
  min-height: 2.25rem;
  transition: background-color var(--motion-fast) ease, box-shadow var(--motion-fast) ease, color var(--motion-fast) ease;
}
.row-title-btn {
  display: inline-block;
  min-width: 0;
  min-height: 2.25rem;
  line-height: 2.25rem;
}
.row-play-icon-btn {
  min-width: 2.25rem;
  padding: 0.375rem;
}
.row-setup-btn {
  gap: 0.35rem;
  padding: 0.375rem 0.625rem;
  font-size: 0.75rem;
  font-weight: 700;
  white-space: nowrap;
}
@media (pointer: coarse) {
  .play-btn {
    min-width: 2.75rem;
    min-height: 2.75rem;
  }
  .row-play-icon-btn {
    min-width: 2.75rem;
  }
  .row-title-btn {
    min-height: 2.75rem;
    line-height: 2.75rem;
  }
}
/* Same rule as the cards: Play is quiet until the row is hovered or focused. */
@media (hover: hover) and (pointer: fine) {
  .game-row:not(:hover):not(:focus-within) .play-btn.play-quiet {
    background: var(--bg-raised);
    box-shadow: inset 0 0 0 1px var(--border-hover);
    color: var(--success-text);
  }
}
.table-target-select {
  appearance: none;
  -webkit-appearance: none;
  min-width: 2.25rem;
  min-height: 2.25rem;
  width: 2.25rem;
  padding: 0 0.25rem;
  border: 1px solid var(--border-hover);
  background: var(--bg-raised);
  color: var(--text-primary);
  border-radius: var(--radius-md);
  font-size: 0.875rem;
  line-height: 1;
  text-align: center;
  cursor: pointer;
  transition: background-color var(--motion-fast) ease, border-color var(--motion-fast) ease;
}
.table-target-select:hover {
  background: var(--bg-overlay);
}
.table-target-select:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
@media (pointer: coarse) {
  .table-target-select {
    min-width: 2.75rem;
    min-height: 2.75rem;
    width: 2.75rem;
  }
}
/* Same marker as the card covers: solid green button, icon and the word "Update",
   with a 2.25rem+ clickable hit target. */
.update-marker {
  position: relative;
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
  max-width: 100%;
  min-height: 2.25rem;
  padding: 0.45rem 0;
  margin: -0.45rem 0;
  border: 0;
  border-radius: var(--radius-lg);
  background: transparent;
  cursor: pointer;
  text-align: left;
}
@media (pointer: coarse) {
  .update-marker {
    min-width: 2.75rem;
    min-height: 2.75rem;
    padding: 0.7rem 0;
    margin: -0.7rem 0;
  }
}
.update-marker-body {
  min-width: 0;
  max-width: 100%;
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  padding: 0.15rem 0.4rem 0.15rem 0.25rem;
  border-radius: var(--radius-sm);
  background: var(--success-text);
  color: var(--text-inverse);
  font-size: 0.75rem;
  font-weight: 800;
  line-height: 1.2;
  white-space: nowrap;
  transition: filter var(--motion-fast) ease, transform var(--motion-fast) ease;
}
span.update-marker .update-marker-body {
  color: var(--success-text);
  background: var(--bg-surface);
  box-shadow: inset 0 0 0 1px var(--success-border);
}
button.update-marker:hover .update-marker-body {
  filter: brightness(1.08);
}
button.update-marker:active .update-marker-body {
  transform: scale(0.97);
}
.update-marker:focus-visible {
  outline: none;
  z-index: 2;
}
.update-marker:focus-visible .update-marker-body {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
html[data-input="controller"] .update-marker:focus-visible .update-marker-body {
  outline: none;
}
@media (prefers-reduced-motion: reduce) {
  .update-marker-body { transition: none; }
  .update-marker:active .update-marker-body { transform: none; }
}
.motion-off .update-marker-body { transition: none; }
.motion-off .update-marker:active .update-marker-body { transform: none; }
.update-marker-icon {
  width: 0.85rem;
  height: 0.85rem;
  flex-shrink: 0;
}
.update-marker-version {
  min-width: 0;
  max-width: 4rem;
  overflow: hidden;
  text-overflow: ellipsis;
  font-family: var(--font-data);
  font-weight: 600;
}
.update-marker-status {
  max-width: 6rem;
  overflow: hidden;
  text-overflow: ellipsis;
  font-variant-numeric: tabular-nums;
}
.unplayed-label {
  display: inline-block;
  padding: 2px 6px;
  border-radius: var(--radius-sm);
  background: var(--bg-raised);
  color: var(--text-primary);
  font-size: 0.75rem;
  font-weight: 600;
  white-space: nowrap;
}
/* Give each version room for the part number, even beside Unplayed. */
@container (34rem < width <= 46rem) {
  .row-versions {
    display: grid;
    grid-template-columns: minmax(0, 1fr) max-content;
    justify-items: start;
  }
  .update-marker {
    grid-area: 2 / 1 / 3 / -1;
    justify-self: start;
    margin-top: 0;
    padding-block: 0;
  }
  .update-marker-version { max-width: 7rem; }
}
@container (min-width: 46rem) {
  .row-versions:not(:has(.unplayed-label)) .update-marker-version { max-width: 6rem; }
}
@container (max-width: 34rem) {
  .update-marker-version { max-width: clamp(3rem, 100cqi - 15rem, 6rem); }
}
.row-move { display: flex; align-items: center; gap: 0.5rem; }
.row-move-label { font-size: 0.75rem; font-weight: 600; color: var(--brand); white-space: nowrap; font-variant-numeric: tabular-nums; }
.row-move-track { flex: 1; max-width: 8rem; height: 0.25rem; border-radius: var(--radius-full); background: var(--bg-inset); overflow: hidden; }
.row-move-fill { display: block; height: 100%; background: var(--brand); transition: width 0.4s ease; }
</style>

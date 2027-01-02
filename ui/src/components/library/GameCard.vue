<script setup lang="ts">
// SPDX-License-Identifier: GPL-3.0-or-later
// One library card (grid, compact and banner). Props are primitives and handlers are emitted with the game, so
// the parent can bind method references and Vue skips this card when only
// another game changed.
import { computed, ref, useTemplateRef, watch } from "vue";
import {
  IconArrowBigUpFilled,
  IconCheck,
  IconChevronDown,
  IconClock,
  IconHeartFilled,
  IconLoader2,
  IconDownload,
  IconFolderPlus,
  IconPlayerPlayFilled,
  IconPlayerStopFilled,
  IconPointFilled,
  IconRefresh,
  IconStarFilled,
} from "@tabler/icons-vue";
import { t } from "../../i18n";
import CoverImage from "../CoverImage.vue";
import CoverPlaceholder from "../CoverPlaceholder.vue";
import type { GameRecord } from "../../services/api";
import type { LayoutMode } from "../../utils/libraryViewState";
import { gameCoverSrc } from "../../utils/gameCover";
import { moveLabel, queuedGameNote } from "../../utils/gameFiles";
import { resolveDisplayedDevelopmentStatus } from "../../utils/manualDetails";
import {
  formatCardRating,
  formatPlaytime,
  getEffectiveLaunchTargets,
  type EffectiveLaunchTarget,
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
  layoutMode: LayoutMode;
  selected: boolean;
  running: boolean;
  backingUpSaves?: boolean;
  /** "moving" or "waiting" while the game is in the move queue. */
  moveState?: "" | "moving" | "waiting";
  movePercent?: number;
  /** The queued job copies the game and keeps its original folder. */
  moveCopy?: boolean;
  menuOpen: boolean;
  updating: boolean;
  updateBusy: boolean;
  canCheckUpdates: boolean;
  canDownloadUpdate: boolean;
  downloadStatus: string;
  downloadRunning: boolean;
  downloadReady: boolean;
  selectionMode: boolean;
  /** Shows the adjusted rating beside the raw score when a rating filter or weighted sort is active. */
  showAdjustedRating?: boolean | undefined;
  primary: boolean;
  /** The cards are wider than the small copies of covers. */
  originalCover?: boolean;
  /** Position in the games grid for assistive technology (the first card is 1). */
  rowIndex: number;
}>();
const emit = defineEmits<{
  activate: [game: GameRecord, event: MouseEvent | KeyboardEvent];
  contextmenu: [game: GameRecord, event: MouseEvent | KeyboardEvent];
  "toggle-game": [game: GameRecord];
  "toggle-menu": [game: GameRecord];
  "launch-target": [game: GameRecord, target: EffectiveLaunchTarget];
  "check-update": [game: GameRecord];
  "download-update": [game: GameRecord];
}>();

// Compact and banner both draw image-only tiles (cover, overlay, bottom row).
const isImageTileLayout = computed(() => props.layoutMode === "compact" || props.layoutMode === "banner");
const installed = computed(() => isInstalled(props.game));
const manualStatus = computed(() =>
  props.game.development_status ? resolveDisplayedDevelopmentStatus({ development_status: props.game.development_status }) : null,
);
const wishlisted = computed(() => isWishlisted(props.game));
const updateAvailable = computed(() => hasAvailableUpdate(props.game));
const unplayed = computed(() => hasUnplayedUpdate(props.game));
// The cards leave "Not started" out: it is the state of most games and says nothing new.
const playStatus = computed(() => {
  const meta = getGamePlayStatusMeta(props.game);
  return meta.value === "Not Started" ? null : meta;
});
const playtimeText = computed(() => formatPlaytime(props.game.playtime_seconds));
const rating = computed(() => (isImageTileLayout.value ? null : formatCardRating(props.game)));
// Play stays quiet until the card is hovered or focused; Stop and Set up keep their own look.
const quietPlay = computed(() => !props.running && !props.backingUpSaves && installed.value);
const additionalTargets = computed(() => hasAdditionalLaunchTargets(props.game, props.running || !!props.backingUpSaves));
const effectiveTargets = computed(() => (props.menuOpen ? getEffectiveLaunchTargets(props.game) : []));
const playVerb = computed(() => (props.backingUpSaves ? t("library.card.backing_up_saves") : !installed.value ? t("library.card.set_up") : props.running ? t("library.card.stop") : t("library.card.play")));
const playLabel = computed(() => (props.backingUpSaves
  ? t("library.card.backing_up_saves_of", { title: props.game.title })
  : !installed.value ? t("library.card.set_up_game", { title: props.game.title })
    : props.running ? t("library.card.stop_game", { title: props.game.title })
      : t("library.card.play_game", { title: props.game.title })));
const playTitle = computed(() => (props.moveState ? queuedGameNote(!!props.moveCopy) : props.backingUpSaves ? t("library.card.backing_up_saves") : playLabel.value));
const targetMenuId = computed(() => `launch-targets-${props.game.id}`);
// The menu opens above Play. A card in the first row has little room there: open it below then.
const targetMenu = useTemplateRef<HTMLElement>("targetMenu");
const menuBelow = ref(false);
watch(targetMenu, (menu) => {
  menuBelow.value = false;
  if (!menu) return;
  const box = menu.getBoundingClientRect();
  const row = menu.parentElement?.getBoundingClientRect();
  menuBelow.value = box.top < 8 && !!row && window.innerHeight - row.bottom > row.top;
}, { flush: "post" });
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
  <div
    :data-game-id="game.id"
    :data-controller-primary="primary ? '' : undefined"
    @click="emit('activate', game, $event)"
    @keydown.enter.self.prevent="emit('activate', game, $event)"
    @keydown.space.self.prevent="emit('activate', game, $event)"
    @keydown="emit('contextmenu', game, $event)"
    @contextmenu="emit('contextmenu', game, $event)"
    tabindex="0"
    role="row"
    :aria-rowindex="rowIndex"
    :aria-label="game.title"
    :aria-selected="selectionMode ? selected : undefined"
    :aria-describedby="updateAvailable ? `versions-${game.id} library-item-hint` : 'library-item-hint'"
    @mousedown.shift.prevent
    class="game-card ui-cover-card group cursor-pointer"
    :class="[
      isImageTileLayout ? '' : 'flex flex-col',
      {
        'is-selected': selected,
        'is-running': running,
        'is-menu-open': menuOpen,
      },
    ]"
  >
    <!-- In selection mode every card shows its mark: an empty circle, or the accent check when selected. -->
    <span
      v-if="selectionMode || selected"
      class="selection-mark"
      :class="{ 'is-empty': !selected }"
      aria-hidden="true"
    ><IconCheck v-if="selected" class="selection-mark-icon" stroke-width="3" /></span>
    <!-- The card is a grid row; the cover and the details are its cells, so the
         buttons inside are valid (a row may hold interactive cells). -->
    <div
      role="gridcell"
      class="card-cover ui-cover-frame w-full shrink-0"
      :class="layoutMode === 'banner' ? 'aspect-[2/1]' : 'aspect-[16/9]'"
    >
      <span v-if="updateAvailable" :id="`versions-${game.id}`" hidden>{{ t("library.card.installed_and_update", { installed: game.version || t("library.card.unknown"), latest: game.latest_version ?? "" }) }}</span>
      <div v-if="moveState" class="card-move" role="status">
        <span class="card-move-label">{{ moveLabel(moveState, movePercent ?? 0, !!moveCopy) }}</span>
        <span class="card-move-track" aria-hidden="true"><span class="card-move-fill" :style="{ width: `${moveState === 'moving' ? (movePercent ?? 0) : 0}%` }"></span></span>
      </div>
      <CoverImage
        v-if="gameCoverSrc(game)"
        :game="game"
        :alt="game.title"
        :original="originalCover"
        :img-class="[
          'absolute inset-0 w-full h-full object-cover rounded-xl',
          layoutMode === 'banner' ? 'object-center' : 'object-top',
        ]"
      />
      <CoverPlaceholder
        v-else
        :title="game.title"
        class="absolute inset-0 rounded-xl"
      />
      <div
        v-if="game.metadata_pending"
        class="metadata-pending absolute inset-0 z-10 flex flex-col items-center justify-center gap-2 text-xs font-medium rounded-xl"
        role="status"
      >
        <IconLoader2 class="w-6 h-6 animate-spin" aria-hidden="true" />
        {{ t("library.card.fetching_f95_info") }}
      </div>
      <!-- Stops short of the top-right corner, where the selection mark and the update check sit. -->
      <div class="cover-badges">
        <span
          v-if="running"
          class="running-label"
          :title="t('library.card.game_is_running')"
          ><IconPointFilled class="w-2.5 h-2.5" aria-hidden="true" />{{ t("library.card.running") }}</span
        >
        <span
          v-else-if="backingUpSaves"
          class="running-label"
          role="status"
          :title="t('library.card.backing_up_saves')"
          ><IconLoader2 class="w-2.5 h-2.5 animate-spin" aria-hidden="true" />{{ t("library.card.backing_up_saves") }}</span
        >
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
        <span
          v-if="game.is_favorite"
          class="card-indicator"
          :title="t('library.card.favorite')"
          role="img"
          :aria-label="t('library.card.favorite')"
          ><IconHeartFilled class="favorite-marker w-3 h-3" aria-hidden="true"
        /></span>
        <span v-if="isImageTileLayout && unplayed" class="unplayed-label unplayed-on-art">{{ t("library.card.unplayed") }}</span>
      </div>
      <button
        v-if="!isImageTileLayout && !selectionMode && !selected && canCheckUpdates"
        @click.stop="emit('check-update', game)"
        :disabled="updateBusy"
        :title="t('library.card.check_updates', { title: game.title })"
        :aria-label="updating ? t('library.card.checking_updates', { title: game.title }) : t('library.card.check_updates', { title: game.title })"
        class="update-overlay-btn ui-icon-btn absolute top-2 right-2 p-1.5 rounded-lg"
        :class="{ 'update-check-running': updating }"
      >
        <IconRefresh
          v-if="!updating"
          class="ui-action-icon"
          aria-hidden="true"
        /><IconLoader2 v-else class="ui-action-icon animate-spin" aria-hidden="true" />
      </button>
      <div
        v-if="isImageTileLayout"
        class="compact-image-overlay absolute inset-0 rounded-xl"
        :class="{ 'card-reveal': layoutMode === 'banner' }"
      ></div>
      <!-- The bottom of the cover: the title (compact, banner) or the rating (grid), then Play and the
           launch-target chooser. One row, so nothing overlaps. In grid and banner the controls reveal
           on hover or focus; Stop always shows. -->
      <div
        class="cover-row absolute inset-x-0 bottom-0 z-10 flex items-end gap-2"
        :class="[`cover-row--${layoutMode}`, { 'has-targets': additionalTargets, 'has-adjusted': showAdjustedRating && rating?.weighted }]"
      >
        <h3
          v-if="isImageTileLayout"
          class="compact-title text-sm font-bold leading-tight min-w-0 flex-1"
          :class="{ 'banner-title': layoutMode === 'banner' }"
          :title="game.title"
        >
          {{ game.title }}
        </h3>
        <span
          v-if="rating"
          class="rating-badge text-xs font-bold px-1.5 py-0.5 rounded-sm flex items-center gap-1"
          role="img"
          :aria-label="rating.label"
          :title="rating.title"
          ><IconStarFilled class="w-3 h-3 shrink-0" aria-hidden="true" /><span v-if="rating.site" class="rating-badge-site" aria-hidden="true">{{ rating.site }}</span><span class="rating-badge-value" aria-hidden="true">{{ rating.value }}</span><span
            v-if="showAdjustedRating && rating.weighted"
            class="rating-badge-adj"
            aria-hidden="true"
            >{{ t("library.card.adj", { weighted: rating.weighted }) }}</span
          ></span
        >
        <div
          class="cover-controls relative flex shrink-0 ml-auto"
          :class="{ 'card-reveal': layoutMode !== 'compact', 'is-shown': running || backingUpSaves }"
        >
          <button
            @click.stop="emit('toggle-game', game)"
            :disabled="!!moveState || !!backingUpSaves"
            class="cover-play-btn rounded-md p-2 text-xs font-bold"
            :class="[!installed ? 'ui-setup-btn' : running ? 'ui-stop-btn' : 'ui-play-btn', { 'play-quiet': quietPlay }]"
            :aria-label="playLabel"
            :title="playTitle"
          >
            <IconLoader2
              v-if="backingUpSaves"
              class="w-3.5 h-3.5 animate-spin"
              aria-hidden="true"
            />
            <IconPlayerStopFilled
              v-else-if="installed && running"
              class="w-3.5 h-3.5"
              aria-hidden="true"
            />
            <IconFolderPlus v-else-if="!installed" class="w-3.5 h-3.5" aria-hidden="true" />
            <IconPlayerPlayFilled v-else class="w-3.5 h-3.5" aria-hidden="true" />
            <!-- The badge at the top already says "Backing up saves…". -->
            <span v-if="!isImageTileLayout && !backingUpSaves" class="cover-play-text">{{ playVerb }}</span>
          </button>
          <button
            v-if="additionalTargets"
            @click.stop="emit('toggle-menu', game)"
            class="cover-target-toggle rounded-md px-1.5"
            :title="t('library.card.choose_launch_target', { title: game.title })"
            :aria-label="t('library.card.choose_launch_target', { title: game.title })"
            :aria-expanded="menuOpen"
            :aria-controls="menuOpen && !running ? targetMenuId : undefined"
          >
            <IconChevronDown class="w-3.5 h-3.5" aria-hidden="true" />
          </button>
          <div
            v-if="menuOpen && !running"
            :id="targetMenuId"
            ref="targetMenu"
            class="launch-target-menu"
            :class="{ 'launch-target-menu--below': menuBelow }"
            role="group"
            :aria-label="t('library.card.launch_targets', { title: game.title })"
            @click.stop
          >
            <template v-for="target in effectiveTargets" :key="target.id">
              <div
                v-if="target.separatorBefore"
                class="launch-target-menu-separator"
                role="separator"
              ></div>
              <button
                class="launch-target-menu-item"
                @click.stop="emit('launch-target', game, target)"
              >
                {{ target.label }}
              </button>
            </template>
          </div>
        </div>
      </div>
    </div>
    <div
      v-if="!isImageTileLayout"
      role="gridcell"
      class="card-text ui-cover-card-text min-w-0"
    >
      <h3
        class="font-bold truncate text-base"
        :title="game.title"
        style="color: var(--text-primary)"
      >
        {{ game.title }}
      </h3>
      <!-- Always there, also without a developer, so the rows of cards line up. -->
      <div class="card-byline">
        <span class="card-developer" :title="game.developer || undefined">{{ game.developer }}</span>
        <span
          v-if="playStatus"
          class="ui-status-inline card-status"
          :class="playStatus.toneClass"
          :title="playStatus.label"
          ><component :is="playStatus.icon" class="ui-status-icon" aria-hidden="true" /><span class="truncate">{{ playStatus.label }}</span></span
        >
      </div>
      <!-- One quiet line of facts; the update marker on the cover leads. -->
      <div class="card-meta">
        <span class="card-version font-mono" dir="rtl" :title="game.version || undefined"><bdi dir="ltr">{{ game.version || t("library.card.unknown") }}</bdi></span>
        <span v-if="wishlisted" class="card-fact">{{ t("library.card.wishlist") }}</span>
        <span v-else-if="!installed" class="card-fact">{{ t("library.card.not_installed") }}</span>
        <span
          v-if="manualStatus"
          class="card-fact"
          :class="`card-fact--${manualStatus.tone}`"
          :title="manualStatus.attribution"
        >{{ manualStatus.label }}</span>
        <template v-else>
          <span v-if="game.thread_completed" class="card-fact card-fact--finished" :title="t('library.card.observed_from_source')">{{ t("library.card.completed") }}</span>
          <span v-if="game.thread_onhold === 1" class="card-fact card-fact--onhold" :title="t('library.card.observed_from_source')">{{ t("library.card.on_hold") }}</span>
          <span v-if="game.thread_abandoned === 1" class="card-fact card-fact--abandoned" :title="t('library.card.observed_from_source')">{{ t("library.card.abandoned") }}</span>
        </template>
        <span v-if="unplayed" class="card-fact" :title="t('library.card.installed_version_has_not_been')">{{ t("library.card.unplayed") }}</span>
        <span
          v-if="game.playtime_seconds"
          class="card-fact card-fact--muted"
          ><IconClock class="w-3 h-3" aria-hidden="true" /><span class="sr-only">{{ t("library.card.playtime") }}{{ " " }}</span>{{ playtimeText }}</span
        >
      </div>
    </div>
  </div>
</template>

<style scoped>
/* The neighbors' badges must not cover an open launch-target menu. */
.game-card.is-menu-open {
  z-index: 5;
}
/* A size container: a narrow cover shows Play as an icon. */
.card-cover {
  container-type: inline-size;
  background: linear-gradient(135deg, var(--bg-raised), var(--bg-inset));
}
/* The selected ring is drawn on a layer above the cover, so it shows on all
   four edges. It lets clicks through. */
.game-card.is-selected .card-cover::after {
  content: "";
  position: absolute;
  inset: 0;
  z-index: 14;
  border-radius: inherit;
  box-shadow: inset 0 0 0 3px var(--brand);
  pointer-events: none;
}
/* Top-right, where the update check sits outside selection mode (it hides then). */
.selection-mark {
  position: absolute;
  z-index: 15;
  top: 0.5rem;
  right: 0.5rem;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 1.5rem;
  height: 1.5rem;
  border: 2px solid var(--brand);
  border-radius: var(--radius-full);
  background: var(--brand);
  color: var(--on-brand);
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.35);
}
/* Not selected yet: an empty ring on a dark scrim, readable on any cover in both themes. */
.selection-mark.is-empty {
  border-color: var(--overlay-control-text);
  background: var(--overlay-scrim);
}
.selection-mark-icon {
  width: 0.875rem;
  height: 0.875rem;
}
/* The title, or the rating, and the controls share this row at the bottom of the cover. */
.cover-row--grid,
.cover-row--compact {
  padding: var(--cover-tag-inset);
}
/* Banner: the title stands on a fade with no hard edge. Black at 62% or more behind the
   title line keeps white text at 4.5:1 on a white cover. */
.cover-row--banner {
  min-height: 5rem;
  padding: 0.375rem 0.75rem;
  border-radius: 0 0 var(--radius-xl) var(--radius-xl);
  background: linear-gradient(
    to top,
    rgba(0, 0, 0, 0.82) 0,
    rgba(0, 0, 0, 0.66) 2.25rem,
    rgba(0, 0, 0, 0.36) 3.25rem,
    rgba(0, 0, 0, 0.12) 4.25rem,
    transparent 5rem
  );
}
.banner-title {
  display: block;
  margin-bottom: 0.5rem;
  max-height: none;
  white-space: nowrap;
  text-overflow: ellipsis;
  overflow: hidden;
  -webkit-line-clamp: unset;
}
/* Out of the row, so the title has the full width at rest. */
.cover-row--banner .cover-controls {
  position: absolute;
  right: 0.5rem;
  bottom: 0.375rem;
}
/* Hidden only visually: opacity keeps Play clickable and focusable, so a click
   that arrives before :hover applies still hits the button, not the card. */
.card-reveal {
  opacity: 0;
  transition: opacity 0.15s ease;
}
.game-card:hover .card-reveal,
.game-card:focus-within .card-reveal,
.game-card.is-running .card-reveal,
.game-card.is-menu-open .card-reveal,
.card-reveal.is-shown {
  opacity: 1;
}
/* While the controls show, the title stops short of them. */
.game-card:hover .cover-row--banner,
.game-card:focus-within .cover-row--banner,
.game-card.is-running .cover-row--banner,
.game-card.is-menu-open .cover-row--banner {
  padding-right: 3.25rem;
}
.game-card:hover .cover-row--banner.has-targets,
.game-card:focus-within .cover-row--banner.has-targets,
.game-card.is-running .cover-row--banner.has-targets,
.game-card.is-menu-open .cover-row--banner.has-targets {
  padding-right: 5.75rem;
}
/* A touch screen has no hover. A Steam Deck reports it only as an extra pointer beside the trackpad. */
@media (hover: none), (any-pointer: coarse) {
  .card-reveal {
    opacity: 1;
  }
  .cover-row--banner.cover-row--banner {
    padding-right: 3.75rem;
  }
  .cover-row--banner.cover-row--banner.has-targets {
    padding-right: 6.75rem;
  }
}
.motion-off .card-reveal {
  transition: none;
}
@media (prefers-reduced-motion: reduce) {
  .card-reveal {
    transition: none;
  }
}
.metadata-pending {
  background: color-mix(in srgb, var(--bg-surface) 82%, transparent);
  color: var(--text-secondary);
}

.game-card.is-running .card-cover {
  box-shadow:
    0 0 0 2px var(--brand),
    var(--shadow-card);
}
.game-card.is-running:hover .card-cover {
  box-shadow:
    0 0 0 2px var(--brand),
    var(--shadow-hover);
}
.cover-badges {
  position: absolute;
  z-index: 10;
  top: var(--cover-tag-inset);
  left: var(--cover-tag-inset);
  right: 2.75rem;
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 0.25rem;
  pointer-events: none;
}
.cover-badges > * {
  pointer-events: auto;
}
.running-label {
  display: inline-flex;
  align-items: center;
  gap: 0.2rem;
  background: var(--brand);
  color: var(--on-brand);
  border-radius: var(--radius-sm);
  padding: 0.2rem 0.4rem;
  font-size: 0.75rem;
  font-weight: 700;
  line-height: 1.2;
}
/* The update marker: a solid green button with an icon and the word "Update",
   so it reads without colour. The outer button keeps a 2.25rem+ clickable area
   while the visual tag stays compact on cover art. */
.update-marker {
  position: relative;
  display: inline-flex;
  align-items: center;
  min-width: 2.25rem;
  min-height: 2.25rem;
  max-width: 100%;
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
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  min-width: 0;
  max-width: 100%;
  padding: var(--cover-tag-padding);
  /* The New style cuts the end of the tag at an angle. */
  clip-path: var(--cover-tag-shape);
  border-radius: var(--radius-sm);
  background: var(--success-text);
  color: var(--text-inverse);
  font-size: 0.75rem;
  font-weight: 800;
  line-height: 1.2;
  box-shadow: var(--shadow-marker);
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
  /* A clipped tag would cut its focus ring off. */
  clip-path: none;
  outline: 2px solid var(--brand);
  outline-offset: 2px;
  box-shadow: 0 0 0 2px var(--bg-surface), var(--shadow-marker);
}
html[data-input="controller"] .update-marker:focus-visible .update-marker-body {
  outline: none;
  box-shadow: var(--shadow-marker);
}
@media (prefers-reduced-motion: reduce) {
  .update-marker-body { transition: none; }
  .update-marker:active .update-marker-body { transform: none; }
}
.motion-off .update-marker-body { transition: none; }
.motion-off .update-marker:active .update-marker-body { transform: none; }
.update-marker-icon {
  width: 0.9rem;
  height: 0.9rem;
  flex-shrink: 0;
}
.update-marker-version {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: var(--font-data);
  font-weight: 600;
}
.update-marker-status {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
/* The developer gives way; the status label stays whole. */
.card-byline {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  min-height: 1.25rem;
  margin-bottom: 0.125rem;
  color: var(--text-secondary);
  font-size: 0.75rem;
  line-height: 1.25rem;
}
.card-developer {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.card-status {
  flex-shrink: 0;
  max-width: 100%;
}
/* Plain text facts with a dot between them: no boxes, so they stay behind the cover marker.
   Each dot sits in the gap before its fact. The dot of a fact that starts a line
   falls left of the box and is clipped, so a line never starts with a dot. */
.card-meta {
  display: flex;
  flex-wrap: wrap;
  /* The version has another font than the facts: centered, the two sit at different heights. */
  align-items: baseline;
  column-gap: 0.8rem;
  row-gap: 0.15rem;
  overflow: hidden;
  font-size: 0.75rem;
  line-height: 1.3;
}
.card-meta > *::before {
  content: "·";
  content: "·" / "";
  display: inline-block;
  width: 0.8rem;
  margin-left: -0.8rem;
  text-align: center;
  color: var(--text-muted);
}
/* Clip the shared prefix. The inner bdi keeps numbers and punctuation in order. */
.card-version {
  max-width: 100%;
  overflow: hidden;
  color: var(--text-secondary);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.card-fact {
  display: inline-flex;
  align-items: baseline;
  gap: 0.2rem;
  color: var(--text-primary);
  font-weight: 600;
  white-space: nowrap;
}
.card-fact > svg {
  align-self: center;
}
/* The version is always the first fact, so it has no dot. It is right-to-left text: a dot would land on its last characters. */
.card-version::before {
  content: none;
}
/* Cancel the fact's own gap after its dot. */
.card-fact::before {
  margin-right: -0.2rem;
}
.card-fact--muted {
  color: var(--text-secondary);
  font-weight: 400;
}
.card-fact--finished {
  color: var(--success-text);
}
.card-fact--onhold {
  color: var(--warning-text);
}
.card-fact--abandoned {
  color: var(--danger-text);
}
.card-indicator {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: var(--overlay-scrim-strong);
  border: 1px solid var(--overlay-border);
  border-radius: var(--radius-sm);
  padding: 0.25rem;
  box-shadow: var(--shadow-marker);
}
.favorite-marker {
  color: var(--favorite-on-cover);
}
.launch-target-menu {
  position: absolute;
  z-index: 30;
  right: 0;
  bottom: calc(100% + 0.5rem);
  min-width: 11rem;
  max-width: 16rem;
  padding: 0.35rem;
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border-hover));
  border-radius: var(--radius-chip);
  background: var(--bg-surface);
  box-shadow: var(--shadow-modal);
}

.launch-target-menu--below {
  top: calc(100% + 0.5rem);
  bottom: auto;
}

.launch-target-menu-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  width: 100%;
  min-height: 2.25rem;
  padding: 0.45rem 0.55rem;
  border-radius: var(--radius-md);
  color: var(--text-primary);
  font-size: 0.75rem;
  text-align: left;
}

.launch-target-menu-item:hover {
  background: var(--bg-raised);
}

.launch-target-menu-item:focus-visible {
  background: var(--bg-raised);
  outline: 2px solid var(--brand);
  outline-offset: -2px;
}

.launch-target-menu-separator {
  height: 1px;
  margin: 0.25rem 0.4rem;
  background: var(--border);
}

.compact-image-overlay {
  background: linear-gradient(
    to top,
    rgba(0, 0, 0, 0.85) 0%,
    rgba(0, 0, 0, 0.58) 42%,
    rgba(0, 0, 0, 0.24) 70%,
    rgba(0, 0, 0, 0.08) 100%
  );
}

.compact-title {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  color: #f8fafc;
  text-shadow:
    0 1px 2px rgba(0, 0, 0, 0.95),
    0 0 8px rgba(0, 0, 0, 0.85);
  -webkit-text-stroke: 0.4px rgba(0, 0, 0, 0.65);
  overflow: hidden;
}

.cover-target-toggle {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 2.25rem;
  min-height: 2.25rem;
  margin-left: 0.25rem;
  border: 1px solid var(--cover-control-border);
}

.cover-play-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.375rem;
  line-height: 1;
  min-width: 2.25rem;
  min-height: 2.25rem;
  transition: background-color var(--motion-fast) ease, box-shadow var(--motion-fast) ease, color var(--motion-fast) ease;
}

@media (pointer: coarse) {
  .cover-play-btn,
  .cover-target-toggle {
    min-width: 2.75rem;
    min-height: 2.75rem;
  }
  .launch-target-menu-item {
    min-height: 2.75rem;
  }
}

.cover-play-btn.ui-setup-btn {
  box-shadow: inset 0 0 0 1px var(--cover-control-border);
}

.cover-target-toggle,
.cover-play-btn.ui-setup-btn {
  background: var(--cover-control-bg);
  color: var(--cover-control-text);
}

.cover-target-toggle:hover,
.cover-play-btn.ui-setup-btn:hover:not(:disabled) {
  background: var(--cover-control-hover-bg);
  color: var(--cover-control-text);
}

.cover-target-toggle:hover {
  border-color: var(--cover-control-hover-border);
}

.cover-play-btn.ui-setup-btn:hover:not(:disabled) {
  box-shadow: inset 0 0 0 1px var(--cover-control-hover-border);
}

/* Over cover art, Stop uses a dark crimson scrim so it stays distinct and readable on any artwork. */
.cover-play-btn.ui-stop-btn {
  background: rgba(127, 29, 29, 0.86);
  box-shadow: inset 0 0 0 1px rgba(252, 165, 165, 0.55);
  color: #fef2f2;
}

.cover-play-btn.ui-stop-btn:hover:not(:disabled) {
  background: rgba(153, 27, 27, 0.94);
  box-shadow: inset 0 0 0 1px rgba(252, 165, 165, 0.8);
  color: #ffffff;
}

/* Narrow covers: Play is only its icon (the name stays for assistive technology), then the
   rating gives up its site name. The tooltip and the label keep the whole rating. */
.has-adjusted .rating-badge-site {
  display: none;
}
@container (max-width: 15rem) {
  .cover-play-text {
    display: none;
  }
}
@container (max-width: 18rem) {
  .has-adjusted.has-targets .cover-play-text {
    display: none;
  }
}
@container (max-width: 12rem) {
  .has-targets .rating-badge-site,
  .has-targets .rating-badge-adj {
    display: none;
  }
}

/* Play is quiet at rest, so a full grid is not a wall of green buttons. It turns
   full strength when the card is hovered or focused (keyboard and controller
   focus land on the card), and stays full strength on touch screens. */
@media (hover: hover) and (pointer: fine) {
  .game-card:not(:hover):not(:focus-within):not(.is-menu-open) .cover-play-btn.play-quiet {
    background: var(--cover-control-bg);
    box-shadow: inset 0 0 0 1px var(--cover-control-border);
    color: var(--cover-control-text);
  }
}

/* Sits on cover art in both themes, so it keeps dark-on-image colors. */
.rating-badge {
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  background: var(--overlay-scrim-strong);
  border: 1px solid var(--overlay-border);
  color: var(--overlay-control-text);
}
.rating-badge svg {
  color: var(--cover-rating);
}
.rating-badge-site {
  font-weight: 600;
  color: color-mix(in srgb, var(--overlay-control-text) 85%, transparent);
}
.rating-badge-value,
.rating-badge-adj {
  font-variant-numeric: tabular-nums;
}
.rating-badge-adj {
  font-weight: 500;
  color: color-mix(in srgb, var(--overlay-control-text) 85%, transparent);
}

.update-overlay-btn {
  background: var(--overlay-scrim-strong);
  border: 1px solid var(--overlay-border);
  color: var(--overlay-control-text);
  /* Hidden only visually: it stays clickable so a click that arrives with the
     pointer (before :hover applies) still hits the button, not the card. */
  opacity: 0;
  transition: opacity 0.18s ease, background-color 0.18s ease, color 0.18s ease, transform 0.18s ease;
}

.game-card:hover .update-overlay-btn,
.game-card:focus-within .update-overlay-btn,
/* Every card's control is disabled while any check runs; only the card being
   checked keeps its spinner visible at rest. */
.update-overlay-btn.update-check-running {
  opacity: 1;
}

@media (hover: none) {
  .update-overlay-btn {
    opacity: 1;
  }
}

.update-overlay-btn:hover {
  background: var(--overlay-scrim);
  color: var(--overlay-control-text);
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
.unplayed-on-art {
  background: var(--bg-surface);
}
.card-move {
  position: absolute; top: 0.5rem; left: 0.5rem; right: 0.5rem; z-index: 5;
  display: flex; flex-direction: column; gap: 0.25rem; padding: 0.35rem 0.5rem;
  border-radius: var(--radius-lg); background: var(--bg-surface); border: 1px solid var(--border-hover);
  box-shadow: var(--shadow-card); pointer-events: none;
}
.card-move-label { font-size: 0.75rem; font-weight: 700; color: var(--text-primary); }
.card-move-track { display: block; height: 0.25rem; border-radius: var(--radius-full); background: var(--bg-inset); overflow: hidden; }
.card-move-fill { display: block; height: 100%; background: var(--brand); transition: width 0.4s ease; }
</style>

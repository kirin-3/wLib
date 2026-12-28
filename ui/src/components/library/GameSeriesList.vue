<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// Game Detail's "In this series": every game of the series in series order.
// A series with only the open game shows no list; the header names the series.
// The open game is marked; choosing another game opens it.
import { computed } from "vue";
import { IconCircleCheck } from "@tabler/icons-vue";
import { t } from "../../i18n";
import CoverImage from "../CoverImage.vue";
import CoverPlaceholder from "../CoverPlaceholder.vue";
import type { GameRecord } from "../../services/api";
import { gameCoverSrc } from "../../utils/gameCover";
import { getGamePlayStatusMeta, isInstalled } from "../../utils/libraryGames";
import { gamesInSeries } from "../../utils/series";

const props = defineProps<{
  game: GameRecord;
  games: readonly GameRecord[];
}>();
const emit = defineEmits<{ open: [gameId: number] }>();

const members = computed(() => gamesInSeries(props.games, props.game.series));
</script>

<template>
  <div v-if="members.length > 1" class="space-y-3" data-testid="game-series-list">
    <h3 class="detail-group-heading mb-2">{{ t("library.series.in_this_series") }}</h3>
    <ol class="series-list" :aria-label="t('library.series.games_in_the_series', { series: game.series ?? '' })">
      <li v-for="member in members" :key="member.id">
        <!-- The open game is a plain row, not a disabled button: Game Detail gives
             disabled buttons a muted, dashed look that hid the "This game" mark. -->
        <component
          :is="member.id === game.id ? 'div' : 'button'"
          :type="member.id === game.id ? undefined : 'button'"
          class="series-row"
          :class="{ 'ui-hover-surface': member.id !== game.id }"
          :aria-current="member.id === game.id ? 'true' : undefined"
          @click="member.id === game.id || emit('open', member.id)"
        >
          <span class="series-position" :title="member.series_order || undefined">{{ member.series_order || "–" }}</span>
          <span class="series-cover">
            <CoverImage v-if="gameCoverSrc(member)" :game="member" img-class="w-full h-full object-cover" />
            <CoverPlaceholder v-else class="w-full h-full" :title="member.title" />
          </span>
          <span class="series-title">
            <span class="truncate">{{ member.title }}</span>
            <span class="series-meta">
              <component :is="getGamePlayStatusMeta(member).icon" class="w-3.5 h-3.5" :class="getGamePlayStatusMeta(member).toneClass" aria-hidden="true" />
              {{ getGamePlayStatusMeta(member).label }}
              <span aria-hidden="true">·</span>
              <span v-if="!isInstalled(member)">{{ t("library.series.not_installed") }}</span>
              <span v-else class="inline-flex items-center gap-1"><IconCircleCheck class="w-3.5 h-3.5" aria-hidden="true" />{{ t("library.series.installed") }}</span>
            </span>
          </span>
          <span v-if="member.id === game.id" class="series-current">{{ t("library.series.this_game") }}</span>
        </component>
      </li>
    </ol>
  </div>
</template>

<style scoped>
.series-list {
  display: flex;
  flex-direction: column;
  gap: 0.375rem;
}
.series-row {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 0.75rem;
  padding: 0.375rem 0.5rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-chip);
  background: var(--bg-raised);
  color: var(--text-primary);
  text-align: left;
}
.series-position {
  width: 4.5rem;
  flex-shrink: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-secondary);
  font-size: 0.8125rem;
  font-variant-numeric: tabular-nums;
  text-align: center;
}
.series-cover {
  display: block;
  flex-shrink: 0;
  width: 2.5rem;
  height: 2.5rem;
  overflow: hidden;
  border-radius: var(--radius-md);
}
.series-title {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  font-size: 0.875rem;
}
.series-meta {
  display: inline-flex;
  align-items: center;
  gap: 0.375rem;
  color: var(--text-muted);
  font-size: 0.75rem;
}
.series-current {
  flex-shrink: 0;
  margin-inline-end: 0.25rem;
  padding: 0.2rem 0.55rem;
  border: 1px solid color-mix(in srgb, var(--brand) 55%, transparent);
  border-radius: var(--radius-full);
  background: color-mix(in srgb, var(--brand) 14%, var(--bg-surface));
  color: var(--text-primary);
  font-size: 0.75rem;
  font-weight: 600;
}
</style>

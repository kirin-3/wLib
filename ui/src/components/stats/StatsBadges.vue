<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- The ten badges. An earned one has its icon on a filled ground; one that is not
     earned has a lock, a dashed edge and the words for it. -->
<script setup lang="ts">
import { computed, type Component } from "vue";
import {
  IconAward, IconBooks, IconCalendarCheck, IconFlame, IconFlag, IconHeart, IconHourglassHigh, IconLock, IconMoonStars, IconRefresh, IconSwords, IconTimeline,
} from "@tabler/icons-vue";
import { t } from "../../i18n";
import type { StatsBadge, StatsBadgeId } from "../../services/api";
import { badgeView } from "../../utils/playStats";
import StatsCard from "./StatsCard.vue";

const props = defineProps<{ badges: StatsBadge[] }>();
const ICONS: Record<StatsBadgeId, Component> = {
  time_well_spent: IconHourglassHigh, around_the_block: IconSwords, going_steady: IconHeart, regular: IconCalendarCheck, one_more_scene: IconTimeline,
  night_owl: IconMoonStars, happy_ending: IconFlag, patch_notes_fan: IconRefresh, old_flame: IconFlame, backlog_buster: IconBooks,
};
const views = computed(() => props.badges.map(badgeView));
const earned = computed(() => views.value.filter((badge) => badge.earned).length);
</script>

<template>
  <StatsCard :title="t('stats.badges.title')" :icon="IconAward" :note="t('stats.badges.note', { earned, total: views.length })" data-testid="stats-badges">
    <ul class="stats-badges">
      <li v-for="badge in views" :key="badge.id" class="stats-badge" :class="{ 'stats-badge--earned': badge.earned }" :data-stats-badge="badge.id">
        <span class="stats-badge-icon" aria-hidden="true"><component :is="badge.earned ? ICONS[badge.id] : IconLock" /></span>
        <div class="stats-badge-text">
          <h4>{{ badge.name }}</h4>
          <p class="stats-badge-state">{{ badge.state }}<template v-if="badge.progress"> · {{ badge.progress }}</template></p>
          <span v-if="badge.progress" class="stats-badge-track" aria-hidden="true"><span :style="{ width: `${(badge.share * 100).toFixed(1)}%` }"></span></span>
          <p class="stats-badge-rule">{{ badge.rule }}</p>
        </div>
      </li>
    </ul>
  </StatsCard>
</template>

<style scoped>
.stats-badges { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 17rem), 1fr)); gap: 0.75rem; }
.stats-badge { display: flex; gap: 0.75rem; min-width: 0; padding: 0.875rem; border: 1px dashed var(--border-hover); border-radius: var(--radius-chip); }
.stats-badge--earned { border-style: solid; background: var(--bg-raised); }
.stats-badge-icon { display: inline-flex; align-items: center; justify-content: center; flex-shrink: 0; width: 2.5rem; height: 2.5rem; border: 1px dashed var(--border-control); border-radius: var(--radius-full); color: var(--text-secondary); }
.stats-badge--earned .stats-badge-icon { border: 0; background: var(--stats-bar); color: #fff; }
.stats-badge-icon svg { width: 1.25rem; height: 1.25rem; }
.stats-badge-text { flex: 1 1 auto; min-width: 0; }
.stats-badge h4 { color: var(--text-primary); font-size: 0.875rem; font-weight: 600; line-height: 1.25rem; }
.stats-badge-state { color: var(--text-primary); font-size: 0.75rem; line-height: 1.125rem; }
.stats-badge-rule { margin-top: 0.25rem; color: var(--text-secondary); font-size: 0.75rem; line-height: 1.125rem; text-wrap: pretty; }
.stats-badge-track { display: block; height: 0.25rem; margin-block: 0.375rem; border-radius: var(--radius-sm); background: var(--stats-0); overflow: hidden; }
.stats-badge--earned .stats-badge-track { background: var(--bg-overlay); }
.stats-badge-track span { display: block; height: 100%; background: var(--stats-bar); }
@media (forced-colors: active) { .stats-badge-track span { background: Highlight; forced-color-adjust: none; } }
</style>

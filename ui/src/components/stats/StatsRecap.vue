<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- The recap at the top of a year. A part without data is left out. -->
<script setup lang="ts">
import { computed } from "vue";
import { IconConfetti } from "@tabler/icons-vue";
import { t, tCount } from "../../i18n";
import type { StatsGameRef, StatsRecap } from "../../services/api";
import { monthText, shareText, streakText, timeText, yearBeforeText } from "../../utils/playStats";
import TText from "../TText.vue";
import StatsCard from "./StatsCard.vue";

const props = defineProps<{ recap: StatsRecap; year: number; openGame: (game: StatsGameRef) => void; openTag: (name: string) => void }>();

const NAMES_SHOWN = 8;
const lists = computed(() => ([
  { id: "first", title: "stats.recap.first_played", games: props.recap.first_played },
  { id: "completed", title: "stats.recap.completed", games: props.recap.completed },
] as const).filter((list) => list.games.length).map((list) => ({ ...list, title: t(list.title, { games: tCount("stats.games", list.games.length) }), shown: list.games.slice(0, NAMES_SHOWN), more: Math.max(0, list.games.length - NAMES_SHOWN) })));
const before = computed(() => yearBeforeText(props.recap.seconds, props.recap.seconds_before, props.year));
</script>

<template>
  <StatsCard :title="t(recap.finished ? 'stats.recap.title' : 'stats.recap.title_so_far', { year })" :icon="IconConfetti" data-testid="stats-recap">
    <template v-if="!recap.finished" #actions><span class="stats-open-year">{{ t('stats.recap.not_finished') }}</span></template>
    <p v-if="recap.seconds" class="stats-recap-lead" data-recap="time">
      <TText :name="before ? 'stats.recap.lead_compared' : 'stats.recap.lead'" :values="{ time: timeText(recap.seconds), comparison: before }">
        <template #time="{ text }"><strong>{{ text }}</strong></template>
        <template #before="{ text }"><span>{{ text }}</span></template>
      </TText>
    </p>
    <div class="stats-recap-parts">
      <section v-if="recap.top_games.length" data-recap="games">
        <h4>{{ t('stats.recap.games') }}</h4>
        <ol class="stats-recap-games">
          <li v-for="(game, index) in recap.top_games" :key="index">
            <button v-if="game.game_id !== null" type="button" class="stats-link" :title="t('stats.open_game')" @click="openGame(game)">{{ game.title }}</button>
            <span v-else>{{ t('stats.removed_title', { title: game.title }) }}</span>
            <span class="stats-recap-time">{{ timeText(game.seconds) }}</span>
          </li>
        </ol>
      </section>
      <section v-if="recap.tags.length" data-recap="tags">
        <h4>{{ t('stats.recap.tags') }}</h4>
        <ul class="stats-chips">
          <li v-for="tag in recap.tags" :key="tag.name">
            <button v-if="tag.in_library" type="button" class="stats-chip stats-chip--link" :title="t('stats.recap.open_tag')" @click="openTag(tag.name)">{{ tag.name }} <span>{{ shareText(tag.share) }}</span></button>
            <span v-else class="stats-chip">{{ tag.name }} <span>{{ shareText(tag.share) }}</span></span>
          </li>
        </ul>
        <p class="stats-recap-small">{{ t('stats.recap.tags_help') }}</p>
      </section>
      <section v-for="list in lists" :key="list.id" :data-recap="list.id">
        <h4>{{ list.title }}</h4>
        <ul class="stats-recap-names">
          <li v-for="(game, index) in list.shown" :key="index">
            <button v-if="game.game_id !== null" type="button" class="stats-link" :title="t('stats.open_game')" @click="openGame(game)">{{ game.title }}</button>
            <span v-else>{{ t('stats.removed_title', { title: game.title }) }}</span>
          </li>
          <li v-if="list.more">{{ t('stats.recap.more_games', { number: list.more }) }}</li>
        </ul>
      </section>
      <section v-if="recap.longest_streak" data-recap="streak">
        <h4>{{ t('stats.recap.streak') }}</h4>
        <p class="stats-recap-value">{{ tCount('stats.days', recap.longest_streak.days) }}</p>
        <p class="stats-recap-small">{{ streakText(recap.longest_streak) }}</p>
      </section>
      <section v-if="recap.busiest_month" data-recap="month">
        <h4>{{ t('stats.recap.busiest_month') }}</h4>
        <p class="stats-recap-value">{{ monthText(recap.busiest_month.month) }}</p>
        <p class="stats-recap-small">{{ timeText(recap.busiest_month.seconds) }}</p>
      </section>
    </div>
  </StatsCard>
</template>

<style scoped>
.stats-open-year { padding: 0.125rem 0.5rem; border: 1px solid var(--border-hover); border-radius: var(--radius-full); color: var(--text-secondary); font-size: 0.75rem; }
.stats-recap-lead { margin-bottom: 1.25rem; color: var(--text-secondary); font-size: 1rem; line-height: 1.75rem; }
.stats-recap-lead strong { margin-right: 0.125rem; color: var(--text-primary); font-size: 1.875rem; font-weight: 700; line-height: 2.25rem; }
.stats-recap-parts { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 17rem), 1fr)); gap: 1.5rem; }
.stats-recap-parts > section { min-width: 0; }
h4 { margin-bottom: 0.5rem; color: var(--text-secondary); font-size: 0.8125rem; font-weight: 600; line-height: 1.25rem; }
.stats-recap-games { counter-reset: place; display: grid; gap: 0.375rem; font-size: 0.875rem; }
.stats-recap-games li { display: flex; align-items: baseline; gap: 0.5rem; color: var(--text-primary); overflow-wrap: anywhere; }
.stats-recap-games li::before { counter-increment: place; content: counter(place) "."; flex-shrink: 0; width: 1.125rem; color: var(--text-secondary); font-variant-numeric: tabular-nums; }
.stats-recap-time { flex-shrink: 0; margin-left: auto; color: var(--text-secondary); font-variant-numeric: tabular-nums; }
.stats-recap-names { display: grid; gap: 0.25rem; color: var(--text-primary); font-size: 0.875rem; overflow-wrap: anywhere; }
.stats-recap-value { color: var(--text-primary); font-size: 1.125rem; font-weight: 600; }
.stats-recap-small { color: var(--text-secondary); font-size: 0.8125rem; line-height: 1.25rem; text-wrap: pretty; }
.stats-link { border-radius: var(--radius-sm); text-align: left; overflow-wrap: anywhere; }
.stats-link:hover { text-decoration: underline; text-underline-offset: 0.1875rem; }
.stats-chips { display: flex; flex-wrap: wrap; gap: 0.375rem; margin-bottom: 0.5rem; }
.stats-chip { display: inline-flex; gap: 0.375rem; padding: 0.25rem 0.625rem; border: 1px solid var(--border-hover); border-radius: var(--radius-full); background: var(--bg-raised); color: var(--text-primary); font-size: 0.8125rem; line-height: 1.125rem; }
.stats-chip span { color: var(--text-secondary); }
.stats-chip--link:hover { background: var(--bg-overlay); border-color: var(--border-control); }
</style>

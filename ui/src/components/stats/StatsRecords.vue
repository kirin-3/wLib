<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed } from "vue";
import { IconMedal } from "@tabler/icons-vue";
import type { PlayStats } from "../../services/api";
import { monthText, plural, statsDayText, streakText, timeText } from "../../utils/playStats";
import StatsCard from "./StatsCard.vue";

const props = defineProps<{ records: PlayStats["records"] }>();
const rows = computed(() => {
  const { longest_session: session, longest_streak: streak, best_day: day, busiest_month: month, current_streak: now } = props.records;
  return [
    session && { id: "session", name: "Longest session", value: timeText(session.seconds), note: `${session.title}${session.removed ? " (removed)" : ""}, ${statsDayText(session.date)}` },
    streak && { id: "streak", name: "Most days in a row", value: plural(streak.days, "day"), note: streakText(streak) },
    now !== null && { id: "current", name: "Days in a row now", value: plural(now, "day"), note: now ? "It ends when a day passes without 5 minutes of play." : "" },
    day && { id: "day", name: "Best day", value: timeText(day.seconds), note: statsDayText(day.date) },
    month && { id: "month", name: "Busiest month", value: monthText(month.month), note: timeText(month.seconds) },
  ].filter((row) => !!row);
});
</script>

<template>
  <StatsCard v-if="rows.length" title="Records" :icon="IconMedal" data-testid="stats-records">
    <dl class="stats-records">
      <div v-for="row in rows" :key="row.id" :data-stats-record="row.id">
        <dt>{{ row.name }}</dt>
        <dd>{{ row.value }}<span v-if="row.note">{{ row.note }}</span></dd>
      </div>
    </dl>
  </StatsCard>
</template>

<style scoped>
.stats-records { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 14rem), 1fr)); gap: 1.25rem 1.5rem; }
.stats-records > div { min-width: 0; }
.stats-records dt { color: var(--text-secondary); font-size: 0.8125rem; line-height: 1.25rem; }
.stats-records dd { color: var(--text-primary); font-size: 1.125rem; font-weight: 600; line-height: 1.5rem; overflow-wrap: anywhere; }
.stats-records dd span { display: block; margin-top: 0.125rem; color: var(--text-secondary); font-size: 0.8125rem; font-weight: 400; line-height: 1.125rem; }
</style>

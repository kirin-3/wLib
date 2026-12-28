<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- The days played. A month has its weeks as rows with the day numbers; a year has
     its weeks as columns and scrolls inside the card. One Tab stop: arrow keys and
     the controller move between days, and the day shows its date and time. -->
<script setup lang="ts">
import { computed, nextTick, onMounted, ref, useTemplateRef, watch } from "vue";
import { IconCalendarStats } from "@tabler/icons-vue";
import { t } from "../../i18n";
import type { PlayStats } from "../../services/api";
import { toCssPx } from "../../utils/interfaceScalePreference";
import type { Direction } from "../../utils/controllerInput";
import {
  CALENDAR_STEPS, calendarTarget, calendarWeeks, firstWeekday, monthLabels, monthText, monthTotals, statsDayText, timeText, weekdayNames,
  type CalendarDay, type CalendarLayout,
} from "../../utils/playStats";
import StatsCard from "./StatsCard.vue";

const props = defineProps<{ calendar: PlayStats["calendar"]; kind: PlayStats["period"]["kind"]; today: string }>();

const weekday = firstWeekday();
const layout = computed<CalendarLayout>(() => (props.kind === "month" ? "month" : "strip"));
const weeks = computed(() => calendarWeeks(props.calendar.start, props.calendar.end, props.calendar.days, props.today, weekday));
const names = weekdayNames(weekday);
const labels = computed(() => (layout.value === "strip" ? monthLabels(weeks.value) : []));
/** Rows as they are read: weeks in a month, weekdays in a year. */
const rows = computed(() => (layout.value === "month" ? weeks.value : names.map((_, place) => weeks.value.map((week) => week[place] ?? null))));
const newest = computed(() => (props.calendar.end < props.today ? props.calendar.end : props.today));

const asList = ref(false);
const list = computed(() => (props.kind === "month"
  ? [...props.calendar.days].reverse().map((day) => ({ key: day.date, name: statsDayText(day.date), seconds: day.seconds }))
  : monthTotals(props.calendar.days).map((month) => ({ key: month.month, name: monthText(month.month), seconds: month.seconds }))));

const root = useTemplateRef<HTMLElement>("root");
const scroller = useTemplateRef<HTMLElement>("scroller");
/** The Tab stop. */
const current = ref(newest.value);
const cell = (date: string): HTMLElement | null => root.value?.querySelector<HTMLElement>(`[data-day="${date}"]`) ?? null;
const showNewest = async () => {
  await nextTick();
  const box = scroller.value;
  const last = cell(newest.value);
  if (!box || !last) return;
  // The end of the shown range, not of the year: later days hold nothing.
  box.scrollLeft += toCssPx(last.getBoundingClientRect().right - box.getBoundingClientRect().right) + 8;
};
onMounted(showNewest);
watch(() => [props.calendar.start, props.calendar.end, asList.value], () => {
  current.value = newest.value;
  tip.value = null;
  void showNewest();
});

const dayName = (day: CalendarDay): string => (day.seconds
  ? t("stats.calendar.day_label", { day: statsDayText(day.date), time: timeText(day.seconds) })
  : t("stats.calendar.day_label_none", { day: statsDayText(day.date) }));

// The tooltip stands in the card, not in the scroller, which would cut it off.
const tip = ref<{ day: CalendarDay; x: number; y: number; align: "start" | "center" | "end" } | null>(null);
const showTip = (event: Event, day: CalendarDay) => {
  const box = root.value?.getBoundingClientRect();
  if (!box || !(event.currentTarget instanceof HTMLElement)) return;
  const rect = event.currentTarget.getBoundingClientRect();
  const x = rect.left + rect.width / 2 - box.left;
  const edge = Math.min(box.width / 3, 130);
  tip.value = { day, x: toCssPx(x), y: toCssPx(rect.top - box.top), align: x < edge ? "start" : x > box.width - edge ? "end" : "center" };
};
const onFocus = (event: FocusEvent, day: CalendarDay) => {
  current.value = day.date;
  showTip(event, day);
};
// A focused day keeps its text when the pointer leaves.
const onLeave = () => {
  const focused = document.activeElement;
  if (!(focused instanceof HTMLElement) || !root.value?.contains(focused) || !focused.dataset.day) tip.value = null;
};

const move = (key: string): boolean => {
  const target = calendarTarget(key, current.value, props.calendar.start, newest.value, layout.value);
  const element = target ? cell(target) : null;
  if (!element) return false;
  element.focus({ preventScroll: true });
  element.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "instant" });
  return true;
};
const onKeydown = (event: KeyboardEvent) => {
  if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
  if (event.key.startsWith("Arrow") || event.key === "Home" || event.key === "End") {
    move(event.key);
    event.preventDefault();
  }
};
const gridEl = useTemplateRef<HTMLElement>("gridEl");
/** For the controller: false outside the days and at an edge, where the page goes on. */
const moveDay = (direction: Direction): boolean => {
  if (!gridEl.value?.contains(document.activeElement)) return false;
  const key = `Arrow${direction.charAt(0).toUpperCase()}${direction.slice(1)}`;
  const target = calendarTarget(key, current.value, props.calendar.start, newest.value, layout.value);
  const from = cell(current.value)?.getBoundingClientRect();
  const to = target ? cell(target)?.getBoundingClientRect() : null;
  if (!from || !to) return false;
  // The keyboard goes on in the next week at the edge. With a controller that
  // would be a trap: a year of days before the way up is free.
  const across = Math.round(to.left - from.left), along = Math.round(to.top - from.top);
  const ahead = { left: across < 0 && !along, right: across > 0 && !along, up: along < 0 && !across, down: along > 0 && !across };
  return ahead[direction] && move(key);
};
defineExpose({ moveDay });
</script>

<template>
  <StatsCard
    :title="t('stats.calendar.title')" :icon="IconCalendarStats" data-testid="stats-calendar"
    :note="kind === 'all' ? t('stats.calendar.last_year') : undefined"
  >
    <template #actions>
      <button type="button" class="ui-card-btn" :aria-pressed="asList" data-testid="stats-calendar-list" @click="asList = !asList">{{ t('stats.calendar.as_list') }}</button>
    </template>

    <div v-if="asList" class="stats-list-box">
      <p v-if="!list.length" class="text-sm" style="color: var(--text-secondary)">{{ t('stats.calendar.no_days') }}</p>
      <table v-else class="stats-list">
        <thead><tr><th scope="col">{{ kind === "month" ? t("stats.calendar.day") : t("stats.calendar.month") }}</th><th scope="col">{{ t("stats.calendar.playtime") }}</th></tr></thead>
        <tbody>
          <tr v-for="row in list" :key="row.key"><th scope="row">{{ row.name }}</th><td>{{ timeText(row.seconds) }}</td></tr>
        </tbody>
      </table>
    </div>

    <div v-else ref="root" class="stats-calendar" :class="`stats-calendar--${layout}`">
      <div v-if="tip" class="stats-tip" :class="`stats-tip--${tip.align}`" :style="{ left: `${tip.x}px`, top: `${tip.y}px` }" aria-hidden="true" data-testid="stats-tip">
        <strong>{{ tip.day.seconds ? timeText(tip.day.seconds) : t("stats.calendar.steps.none") }}</strong> <span>{{ statsDayText(tip.day.date) }}</span>
      </div>
      <div v-if="layout === 'strip'" class="stats-weekdays" aria-hidden="true">
        <span v-for="(name, index) in names" :key="name">{{ index % 2 === 0 ? name : "" }}</span>
      </div>
      <div ref="scroller" class="stats-scroller" @scroll="tip = null">
        <div class="stats-grid-box" :style="{ '--weeks': weeks.length }">
          <div v-if="layout === 'strip'" class="stats-months" aria-hidden="true">
            <span v-for="label in labels" :key="label.week" :style="{ gridColumnStart: label.week + 1 }">{{ label.text }}</span>
          </div>
          <div v-else class="stats-day-names" aria-hidden="true"><span v-for="name in names" :key="name">{{ name }}</span></div>
          <div ref="gridEl" class="stats-grid" role="grid" :aria-label="t('stats.calendar.grid_label')" aria-readonly="true" @keydown="onKeydown" @mouseleave="onLeave">
            <div v-for="(row, rowIndex) in rows" :key="rowIndex" role="row" class="stats-row">
              <template v-for="(day, index) in row" :key="index">
                <span v-if="!day" role="presentation"></span>
                <span v-else-if="day.future" class="stats-day stats-day--future" role="presentation">{{ layout === "month" ? day.number : "" }}</span>
                <span
                  v-else role="gridcell" class="stats-day" :class="[`stats-day--${day.step}`, { 'stats-day--today': day.date === today }]"
                  :data-day="day.date" :aria-label="dayName(day)" :aria-current="day.date === today ? 'date' : undefined" :tabindex="day.date === current ? 0 : -1"
                  @mouseenter="showTip($event, day)" @focus="onFocus($event, day)" @blur="tip = null"
                >{{ layout === "month" ? day.number : "" }}</span>
              </template>
            </div>
          </div>
        </div>
      </div>
      <div class="stats-legend" data-testid="stats-legend">
        <span v-for="(name, step) in CALENDAR_STEPS" :key="name"><span class="stats-day stats-legend-key" :class="`stats-day--${step}`" aria-hidden="true"></span>{{ name }}</span>
      </div>
    </div>
  </StatsCard>
</template>

<style scoped>
.stats-calendar { position: relative; }
.stats-calendar--strip { display: grid; grid-template-columns: auto minmax(0, 1fr); column-gap: 0.5rem; }
.stats-scroller { overflow-x: auto; padding: 4px 4px 0.5rem; margin: -4px -4px 0; scrollbar-width: thin; }
.stats-calendar--strip .stats-scroller { margin-left: 0; padding-left: 4px; }
/* A year needs 53 columns: they fill the card, and below their smallest size the card scrolls. */
.stats-calendar--strip .stats-grid-box { min-width: calc(var(--weeks) * 0.875rem); }
.stats-months, .stats-calendar--strip .stats-row { display: grid; grid-template-columns: repeat(var(--weeks), minmax(0, 1fr)); }
.stats-months { height: 1.25rem; color: var(--text-secondary); font-size: 0.75rem; line-height: 1rem; }
.stats-months span { grid-row: 1; width: 0; white-space: nowrap; }
.stats-weekdays { display: grid; grid-template-rows: repeat(7, 1fr); padding: 1.25rem 0 0.5rem; color: var(--text-secondary); font-size: 0.75rem; }
.stats-weekdays span { display: flex; align-items: center; height: 0; align-self: center; }
.stats-calendar--strip .stats-row > * { margin: 0 3px 3px 0; }
.stats-calendar--strip .stats-row > .stats-day { aspect-ratio: 1; }

.stats-calendar--month .stats-grid-box { max-width: 32rem; }
.stats-day-names, .stats-calendar--month .stats-row { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 0.25rem; }
.stats-calendar--month .stats-row { margin-bottom: 0.25rem; }
.stats-day-names { margin-bottom: 0.25rem; color: var(--text-secondary); font-size: 0.75rem; text-align: center; }
.stats-calendar--month .stats-row > .stats-day { display: flex; align-items: center; justify-content: center; height: 2.5rem; border-radius: var(--radius-md); font-size: 0.8125rem; font-variant-numeric: tabular-nums; }

.stats-day { display: block; border-radius: var(--radius-sm); color: var(--text-secondary); cursor: default; }
.stats-day--0 { background: var(--stats-0); }
.stats-day--1 { background: var(--stats-1); color: var(--stats-ink-low); }
.stats-day--2 { background: var(--stats-2); color: var(--stats-ink-low); }
.stats-day--3 { background: var(--stats-3); color: var(--stats-ink-high); }
.stats-day--4 { background: var(--stats-4); color: var(--stats-ink-high); }
.stats-day--future { box-shadow: inset 0 0 0 1px var(--border); color: var(--text-muted); }
.stats-day--today { box-shadow: 0 0 0 1px var(--bg-surface), 0 0 0 2px var(--text-secondary); }
.stats-day:hover:not(.stats-day--future, .stats-legend-key) { outline: 2px solid var(--text-primary); outline-offset: 0; }
.stats-day:focus-visible { outline: 2px solid var(--text-primary); outline-offset: 1px; }

.stats-legend { grid-column: 1 / -1; display: flex; flex-wrap: wrap; gap: 0.25rem 1rem; margin-top: 0.75rem; color: var(--text-secondary); font-size: 0.75rem; line-height: 1rem; }
.stats-legend > span { display: inline-flex; align-items: center; gap: 0.375rem; }
.stats-legend-key { width: 0.75rem; height: 0.75rem; }

.stats-tip { position: absolute; z-index: 10; padding: 0.375rem 0.625rem; border: 1px solid var(--border-hover); border-radius: var(--radius-lg); background: var(--bg-overlay); box-shadow: var(--shadow-card); color: var(--text-secondary); font-size: 0.75rem; line-height: 1rem; white-space: nowrap; pointer-events: none; }
.stats-tip strong { color: var(--text-primary); }
.stats-tip--start { transform: translate(-0.75rem, calc(-100% - 0.5rem)); }
.stats-tip--center { transform: translate(-50%, calc(-100% - 0.5rem)); }
.stats-tip--end { transform: translate(calc(-100% + 0.75rem), calc(-100% - 0.5rem)); }

.stats-list-box { max-height: 20rem; overflow-y: auto; }
.stats-list { width: 100%; max-width: 32rem; font-size: 0.875rem; }
.stats-list th, .stats-list td { padding: 0.375rem 0; border-bottom: 1px solid var(--border); text-align: left; color: var(--text-primary); font-weight: 400; }
.stats-list thead th { color: var(--text-secondary); font-size: 0.8125rem; }
.stats-list td, .stats-list th:last-child:not([scope="row"]) { text-align: right; font-variant-numeric: tabular-nums; }
@media (forced-colors: active) { .stats-day { forced-color-adjust: none; } }
</style>

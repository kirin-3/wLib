<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, useTemplateRef, watch } from "vue";
import { useRouter } from "vue-router";
import { IconAlertTriangle, IconBooks, IconChartBar, IconDeviceGamepad2, IconDots, IconPower, IconTags } from "@tabler/icons-vue";
import MenuButton from "../components/MenuButton.vue";
import StatsBadges from "../components/stats/StatsBadges.vue";
import StatsBars, { type StatsBar } from "../components/stats/StatsBars.vue";
import StatsCalendar from "../components/stats/StatsCalendar.vue";
import StatsCard from "../components/stats/StatsCard.vue";
import StatsPeriodControl from "../components/stats/StatsPeriodControl.vue";
import StatsRecap from "../components/stats/StatsRecap.vue";
import StatsRecords from "../components/stats/StatsRecords.vue";
import StatsRemoved from "../components/stats/StatsRemoved.vue";
import StatsTiles, { type StatsTile } from "../components/stats/StatsTiles.vue";
import { gamesStore } from "../composables/useGamesStore";
import { usePageResume } from "../composables/usePageResume";
import { readStats } from "../composables/useStatsAhead";
import { loadStatsEnabled, turnStatsOff } from "../composables/useStatsEnabled";
import { useEventListener } from "../composables/useEventListener";
import { api, onWebviewReady, type PlayStats, type StatsGameRef, type StatsPeriodKind, type StatsTag } from "../services/api";
import { moveInBands } from "../utils/bandFocus";
import { scrollContainer, useControllerActions } from "../utils/controllerActions";
import type { Direction } from "../utils/controllerInput";
import { dropFilter, filterLinkHint, handOverFilter, lookupInLibrary, type FilterTarget } from "../utils/filterLinks";
import { chooseStatsPeriod, localToday, periodText, plural, samePeriod, shareText, shownPeriod, statsPeriod, timeText, type ShownPeriod } from "../utils/playStats";
import { getPlayStatusMeta } from "../utils/playStatus";
import { onWindowActivated } from "../utils/polling";
import { errorReason, notifyError } from "../utils/toast";

const router = useRouter();
const page = useTemplateRef<HTMLElement>("page");

// --- loading ----------------------------------------------------------------

const stats = shallowRef<PlayStats | null>(null);
const error = ref("");
const loading = ref(true);
const today = ref(localToday());
const period = computed(() => shownPeriod(statsPeriod, today.value));
/** The numbers on the page belong to the chosen period. */
const current = computed(() => !!stats.value && samePeriod(stats.value.period, period.value));

let newest = 0;
/** Only the newest request may change the page. The old numbers stay until then. */
const load = async (): Promise<void> => {
  const request = ++newest;
  loading.value = true;
  today.value = localToday();
  let answer: Awaited<ReturnType<typeof readStats>> | null = null;
  let failure = "";
  try {
    answer = await readStats(period.value);
  } catch (cause) {
    console.error("Could not load the statistics", cause);
    failure = errorReason(cause);
  }
  if (request !== newest) return;
  loading.value = false;
  if (answer?.success) {
    stats.value = answer;
    error.value = "";
  } else if (answer?.error_code === "stats_off") {
    // A sync turned it off: App.vue opens the Library once the setting is read.
    void loadStatsEnabled(true);
  } else {
    error.value = failure || errorReason(answer?.error);
  }
};
watch(period, (next, before) => { if (!samePeriod(next, before)) void load(); }, { flush: "sync" });

let stopActivation: (() => void) | null = null;
onMounted(() => {
  onWebviewReady(() => void load());
  stopActivation = onWindowActivated(() => void load());
});
onBeforeUnmount(() => {
  newest++;
  stopActivation?.();
});
useEventListener(window, "wlib-refresh-library", () => void load());
useEventListener(window, "wlib-playtime-tick", (event: Event) => {
  if ((event as CustomEvent<{ isFinal?: boolean }>).detail?.isFinal) void load();
});

const chooseKind = (kind: StatsPeriodKind) => { statsPeriod.kind = kind; };
const choosePeriod = (next: ShownPeriod) => chooseStatsPeriod(next, today.value);

// --- what the page shows ----------------------------------------------------

const played = computed(() => (stats.value?.totals.seconds ?? 0) > 0);
const tiles = computed<StatsTile[]>(() => {
  const totals = stats.value?.totals;
  return totals ? [
    { id: "playtime", label: "Playtime", value: timeText(totals.seconds) },
    { id: "sessions", label: "Sessions", value: totals.sessions.toLocaleString() },
    { id: "games", label: "Games played", value: totals.games.toLocaleString() },
    { id: "completed", label: "Games finished", value: totals.completed.toLocaleString() },
  ] : [];
});
const libraryTiles = computed<StatsTile[]>(() => {
  const library = stats.value?.library;
  return library ? [
    { id: "library-games", label: "Games", value: library.games.toLocaleString() },
    { id: "library-installed", label: "Installed", value: library.installed.toLocaleString() },
    { id: "library-wishlisted", label: "Wishlisted", value: library.wishlisted.toLocaleString() },
    { id: "library-never-played", label: "Never played", value: library.never_played.toLocaleString() },
  ] : [];
});
const statusBars = computed<StatsBar[]>(() => {
  const statuses = stats.value?.library.statuses ?? [];
  const most = Math.max(1, ...statuses.map((item) => item.games));
  return statuses.map(({ status, games }) => ({ key: status, label: getPlayStatusMeta(status).label, value: games.toLocaleString(), share: games / most }));
});
const gameBars = computed<StatsBar[]>(() => {
  const games = stats.value?.games ?? [];
  const most = games[0]?.seconds || 1;
  return games.map((game, index) => ({
    key: String(index), label: game.title, value: timeText(game.seconds), share: game.seconds / most,
    ...(game.game_id === null ? { tag: "Removed" } : { hint: "Open the game's details" }),
  }));
});
const tagHint = (tag: StatsTag) => (tag.in_library ? { hint: filterLinkHint("tag") } : {});
const topTagBars = computed<StatsBar[]>(() => (stats.value?.tags.top ?? []).map((tag) => (
  { key: tag.name, label: tag.name, value: `${timeText(tag.seconds)} · ${shareText(tag.share)}`, share: tag.share, ...tagHint(tag) })));
const standoutBars = computed<StatsBar[]>(() => (stats.value?.tags.standout ?? []).map((tag) => (
  { key: tag.name, label: tag.name, value: `${shareText(tag.share)} of playtime, ${shareText(tag.library_share)} of library`, share: tag.share, mark: tag.library_share, ...tagHint(tag) })));
const standoutText = computed(() => {
  const missing = stats.value?.tags.games_missing ?? 0;
  if (missing) return `Play ${missing} more ${missing === 1 ? "game" : "games"} with tags ${statsPeriod.kind === "all" ? "" : "in this period "}to see which tags stand out.`;
  return standoutBars.value.length ? "" : "No tag stands out: your play is much like your library.";
});

// --- links ------------------------------------------------------------------

const openGame = (game: StatsGameRef) => {
  if (game.game_id !== null) void router.push({ path: "/", query: { action: "open", gameId: String(game.game_id) } });
};
const openRankedGame = (key: string) => {
  const game = stats.value?.games[Number(key)];
  if (game) openGame(game);
};
/** As a tag link of a game's details: the Library shows every spelling of the tag. */
const openTag = async (name: string) => {
  if (!gamesStore.loaded.value) await gamesStore.refresh();
  const target: FilterTarget = { kind: "tag", value: name };
  const found = lookupInLibrary(target, gamesStore.games.value);
  handOverFilter({ page: "library", target, values: found.state === "found" ? found.values : [name] });
  const opened = await router.push("/").then((failure) => !failure, () => false);
  if (!opened) dropFilter();
};

// --- controller -------------------------------------------------------------

const calendar = useTemplateRef<InstanceType<typeof StatsCalendar>>("calendar");
const move = (direction: Direction): boolean => calendar.value?.moveDay(direction) || moveInBands(page.value, direction);
/** Goes on by about one screen. */
const movePage = (direction: "up" | "down") => {
  const main = scrollContainer(page.value);
  const place = () => (document.activeElement?.getBoundingClientRect().top ?? 0) + main.scrollTop;
  const start = place();
  for (let i = 0; i < 100 && Math.abs(place() - start) < main.clientHeight; i++) {
    const before = document.activeElement;
    if (!moveInBands(page.value, direction) || document.activeElement === before) break;
  }
};
useControllerActions(page, { move, pageUp: () => movePage("up"), pageDown: () => movePage("down") });

// --- turning Stats off ------------------------------------------------------

const working = ref(false);
const turnOff = async () => {
  if (working.value) return;
  working.value = true;
  try {
    await turnStatsOff((work) => work());
  } catch (cause) {
    console.error("Could not turn Stats off", cause);
    notifyError(`Stats is still on. ${errorReason(cause)}`);
    // The histories can be gone although the switch was not saved.
    void load();
  } finally {
    working.value = false;
  }
};

// A page in the tray may be unloaded (utils/pageResume.ts); utils/pageAppState.ts keeps the period.
usePageResume("stats", () => (working.value ? "Stats asks or forgets a history" : ""));
</script>

<template>
  <div ref="page" class="stats-page ui-page-column allow-text-selection">
    <div class="stats-body">
      <header class="stats-header" data-focus-band>
        <div class="min-w-0">
          <h2 class="ui-page-heading text-3xl font-bold mb-2 tracking-tight" style="color: var(--text-primary)" tabindex="-1" data-stats-heading>
            <IconChartBar class="ui-page-heading-icon" />
            <span>Stats</span>
          </h2>
          <p class="stats-privacy text-sm" data-testid="stats-privacy">
            Worked out on this computer and sent to nobody. With sync on, your play history goes only to your own sync location.
          </p>
        </div>
        <MenuButton align="end" menu-label="Stats options" button-label="Stats options" button-title="Stats options"
          :items="[{ id: 'off', label: 'Turn off Stats…', icon: IconPower }]" :disabled="working" data-testid="stats-menu" @select="turnOff">
          <IconDots class="w-4 h-4" aria-hidden="true" />
        </MenuButton>
      </header>

      <StatsPeriodControl data-focus-band :period="period" :first-month="stats?.first_month ?? today.slice(0, 7)" :today="today" @kind="chooseKind" @step="choosePeriod" />

      <div v-if="error" role="alert" data-focus-band class="ui-callout ui-callout--danger stats-error" data-testid="stats-error">
        <IconAlertTriangle class="w-4 h-4 shrink-0" aria-hidden="true" />
        <span>Could not load the numbers. {{ error }}</span>
        <button type="button" class="ui-card-btn" @click="load">Try again</button>
      </div>
      <p v-if="!stats && loading" role="status" class="text-sm" style="color: var(--text-secondary)">Loading…</p>

      <!-- Old numbers stay while new ones load, but never as the answer for another period that failed. -->
      <div v-if="stats && (current || loading)" class="stats-content" :class="{ 'stats-content--old': !current }" :aria-busy="loading" data-testid="stats-content">
        <section v-if="!stats.played_ever" class="stats-message" data-testid="stats-never-played">
          <h3>No play yet</h3>
          <p>Start a game from your library. Its playtime, tags and records show here after you have played.</p>
        </section>
        <section v-else-if="!played" class="stats-message" data-testid="stats-no-play">
          <h3>No play in {{ periodText(stats.period) }}</h3>
          <p>Choose another period to see its numbers.</p>
        </section>

        <StatsRecap v-if="stats.recap && (played || stats.recap.completed.length)" data-focus-band :recap="stats.recap" :year="stats.period.year" :open-game="openGame" :open-tag="openTag" />

        <template v-if="stats.played_ever">
          <div class="stats-group">
            <StatsTiles :tiles="tiles" data-testid="stats-totals" />
            <p class="stats-hint">
              Play under 5 minutes counts in the playtime, but not as a session or a game played.
              <span v-if="stats.totals.undated_seconds" data-testid="stats-undated">
                {{ timeText(stats.totals.undated_seconds) }} of the playtime have no date, for example time that was imported from another app. They count only for All time.
              </span>
            </p>
          </div>
          <StatsCalendar ref="calendar" data-focus-band :calendar="stats.calendar" :kind="stats.period.kind" :today="stats.today" />
        </template>

        <div v-if="played" class="stats-columns" data-focus-band>
          <StatsCard title="Tags" :icon="IconTags" data-testid="stats-tags">
            <h4 class="stats-subheading">Tags that stand out</h4>
            <p class="stats-hint">You play these more than your library would suggest. The bar is the share of your playtime, the line is the share of your library. Games without tags do not count.</p>
            <StatsBars v-if="standoutBars.length" :bars="standoutBars" label="Tags that stand out" data-testid="stats-standout" @choose="openTag" />
            <p v-if="standoutText" class="stats-empty" data-testid="stats-standout-empty">{{ standoutText }}</p>
            <h4 class="stats-subheading stats-subheading--next">Most hours</h4>
            <p class="stats-hint">The full time of a game counts for each of its tags, so the shares do not add up to 100 %.</p>
            <StatsBars v-if="topTagBars.length" :bars="topTagBars" label="Tags with the most hours" data-testid="stats-top-tags" @choose="openTag" />
            <p v-else class="stats-empty">The games you played have no tags.</p>
          </StatsCard>
          <div class="stats-column">
            <StatsCard title="Most played games" :icon="IconDeviceGamepad2" data-testid="stats-games">
              <StatsBars v-if="gameBars.length" :bars="gameBars" label="Most played games" @choose="openRankedGame" />
              <p v-else class="stats-empty">No game was played for 5 minutes.</p>
            </StatsCard>
            <StatsRecords data-focus-stop tabindex="-1" :records="stats.records" />
          </div>
        </div>

        <StatsCard title="Your library today" :icon="IconBooks" note="As it is now, for every period. Never played means under 5 minutes of playtime." data-focus-band data-focus-stop tabindex="-1" data-testid="stats-library">
          <StatsTiles :tiles="libraryTiles" />
          <template v-if="statusBars.length">
            <h4 class="stats-subheading stats-subheading--next stats-subheading--bare">Play status</h4>
            <StatsBars :bars="statusBars" label="Games by play status" data-testid="stats-statuses" />
          </template>
        </StatsCard>

        <StatsBadges data-focus-band data-focus-stop tabindex="-1" :badges="stats.badges" />
        <StatsRemoved data-focus-band v-model:busy="working" :games="stats.removed" :reload="load" :page="() => page" />
        <p class="sr-only" role="status">{{ current && !loading ? `${periodText(stats.period)}: ${timeText(stats.totals.seconds)}, ${plural(stats.totals.sessions, "session")}` : "" }}</p>
      </div>
    </div>
  </div>
</template>

<style scoped>
.stats-page { container: stats-page / inline-size; }
.stats-body { display: grid; gap: 1.5rem; }
.stats-body > *, .stats-content > * { min-width: 0; }
.stats-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 1rem; }
.stats-header h2:focus { outline: none; }
.stats-privacy { max-width: 42rem; color: var(--text-secondary); text-wrap: pretty; }
.stats-error > .ui-card-btn { margin-left: auto; }
.stats-content { display: grid; gap: 1.5rem; transition: opacity var(--motion-fast) ease; }
.stats-content--old { opacity: 0.55; }
.stats-group { display: grid; gap: 0.75rem; }
.stats-hint { max-width: 40rem; color: var(--text-secondary); font-size: 0.8125rem; line-height: 1.25rem; text-wrap: pretty; }
.stats-message { padding: 1.5rem; border: 1px dashed var(--border-hover); border-radius: var(--radius-xl); }
.stats-message h3 { color: var(--text-primary); font-size: 1.125rem; font-weight: 600; }
.stats-message p { margin-top: 0.25rem; color: var(--text-secondary); font-size: 0.875rem; }
.stats-columns { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); align-items: start; gap: 1.5rem; }
.stats-column { display: grid; min-width: 0; gap: 1.5rem; }
.stats-subheading { margin-bottom: 0.25rem; color: var(--text-primary); font-size: 0.875rem; font-weight: 600; line-height: 1.25rem; }
.stats-subheading--next { margin-top: 1.75rem; }
.stats-subheading--bare { margin-bottom: 0.75rem; }
.stats-columns .stats-hint { margin-bottom: 0.875rem; }
.stats-empty { color: var(--text-primary); font-size: 0.875rem; text-wrap: pretty; }
@container stats-page (max-width: 48rem) { .stats-columns { grid-template-columns: minmax(0, 1fr); } }
</style>

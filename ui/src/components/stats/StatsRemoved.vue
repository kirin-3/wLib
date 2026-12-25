<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- The kept histories of removed games, each with Forget. -->
<script setup lang="ts">
import { computed, ref, useId, useTemplateRef } from "vue";
import { IconAlertTriangle, IconArchive, IconChevronDown } from "@tabler/icons-vue";
import { api, type StatsRemovedGame } from "../../services/api";
import { confirmAction } from "../../utils/confirm";
import { dayText } from "../../utils/dateText";
import { plural, timeText } from "../../utils/playStats";
import { focusAfterRemoval } from "../../utils/removalFocus";
import { errorReason } from "../../utils/toast";
import StatsCard from "./StatsCard.vue";

const props = defineProps<{
  games: StatsRemovedGame[];
  /** Reads the numbers again; resolves when the page shows them. */
  reload: () => Promise<void>;
  /** Where the focus goes when the whole list is gone. */
  page: () => HTMLElement | null;
}>();
const busy = defineModel<boolean>("busy", { required: true });

const FOLDED_FROM = 6;
const listId = useId();
const chosen = ref<boolean | null>(null);
const open = computed(() => chosen.value ?? props.games.length < FOLDED_FROM);
const error = ref("");
const root = useTemplateRef<HTMLElement>("root");
const FINAL = "This cannot be undone and applies to all your synced computers.";

const forget = async (question: { title: string; message: string }, index: number, call: () => Promise<{ success?: boolean; error?: string; error_code?: string }>) => {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    if (!(await confirmAction({ ...question, confirmLabel: "Forget", danger: true }))) return;
    const result = await call();
    // Gone already, for example after a sync: the new list shows it.
    if (result.success === false && result.error_code !== "not_found") throw new Error(result.error || "");
    await props.reload();
    await focusAfterRemoval(() => root.value ?? props.page(), "[data-forget]", index, "[data-stats-heading]");
  } catch (cause) {
    console.error("Could not forget a play history", cause);
    error.value = errorReason(cause);
  } finally {
    busy.value = false;
  }
};
const forgetOne = (game: StatsRemovedGame, index: number) => forget(
  { title: `Forget ${game.title}?`, message: `Its play history (${timeText(game.seconds)}) is deleted and no longer counts in Stats. ${FINAL}` },
  index, () => api.forgetRemovedGame(game.uid),
);
const forgetAll = () => forget(
  { title: `Forget ${plural(props.games.length, "removed game")}?`, message: `The play history of all removed games is deleted and no longer counts in Stats. ${FINAL}` },
  0, () => api.forgetRemovedGames(),
);
</script>

<template>
  <div v-if="games.length" ref="root">
    <StatsCard title="Removed games" :icon="IconArchive" data-testid="stats-removed"
      note="wLib keeps the play history of games that you remove, so your numbers stay right. Add such a game again and it gets its history back.">
      <template #actions>
        <button type="button" class="ui-card-btn" :aria-expanded="open" :aria-controls="listId" data-testid="stats-removed-toggle" @click="chosen = !open">
          {{ open ? "Hide" : `Show ${games.length}` }}
          <IconChevronDown class="stats-chevron w-4 h-4" :class="{ 'stats-chevron--open': open }" aria-hidden="true" />
        </button>
      </template>
      <div v-if="error" role="alert" class="ui-callout ui-callout--danger mb-4"><IconAlertTriangle class="w-4 h-4 shrink-0" aria-hidden="true" /><span>Not forgotten. {{ error }}</span></div>
      <div v-show="open" :id="listId">
        <ul class="stats-removed">
          <li v-for="(game, index) in games" :key="game.uid" :data-removed="game.uid">
            <span class="stats-removed-name">{{ game.title }}</span>
            <span class="stats-removed-facts">{{ timeText(game.seconds) }} · Removed {{ dayText(game.removed_at) }}</span>
            <button type="button" class="ui-card-btn ui-card-btn--danger" :aria-label="`Forget ${game.title}`" :aria-disabled="busy || undefined" data-forget @click="forgetOne(game, index)">Forget</button>
          </li>
        </ul>
        <button v-if="games.length > 1" type="button" class="ui-card-btn ui-card-btn--danger mt-4" :aria-disabled="busy || undefined" data-testid="stats-forget-all" @click="forgetAll">Forget all</button>
      </div>
    </StatsCard>
  </div>
</template>

<style scoped>
.stats-chevron { transition: transform var(--motion-fast) ease; }
.stats-chevron--open { transform: rotate(180deg); }
.stats-removed li { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 0 1rem; padding-block: 0.625rem; }
.stats-removed li + li { border-top: 1px solid var(--border); }
.stats-removed li > button { grid-row: 1 / span 2; grid-column: 2; }
.stats-removed-name { color: var(--text-primary); font-size: 0.875rem; font-weight: 500; overflow-wrap: anywhere; }
.stats-removed-facts { color: var(--text-secondary); font-size: 0.8125rem; }
</style>

<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// "Random game": one game from what the library shows now. Picks come from a
// shuffle bag (utils/randomPick.ts), so no game comes twice until every game
// of the pool was shown. Play uses the library's launch path and guards.
import { computed, nextTick, ref, useTemplateRef, watch } from "vue";
import { IconDice5, IconPlayerPlayFilled } from "@tabler/icons-vue";
import { t, tCountPlain } from "../../i18n";
import CoverImage from "../CoverImage.vue";
import CoverPlaceholder from "../CoverPlaceholder.vue";
import type { GameRecord } from "../../services/api";
import { gameCoverSrc } from "../../utils/gameCover";
import { formatPlaytime, getGamePlayStatusMeta } from "../../utils/libraryGames";
import { useModalKeyboard } from "../../utils/modalKeyboard";
import { createRandomPicker } from "../../utils/randomPick";

const isOpen = defineModel<boolean>({ required: true });
const props = defineProps<{
  /** Games in the pool now: shown in the library, without wishlist entries. */
  pool: readonly GameRecord[];
  runningIds: ReadonlySet<number>;
}>();
const emit = defineEmits<{ play: [game: GameRecord]; details: [game: GameRecord] }>();

const dialog = useTemplateRef<HTMLElement>("dialog");
const playButton = useTemplateRef<HTMLButtonElement>("playButton");
const picker = createRandomPicker();
const pickedId = ref<number | null>(null);
// Counts picks, so the cover change runs again when the same game comes back.
const pickCount = ref(0);

const close = () => { isOpen.value = false; };
useModalKeyboard(dialog, () => isOpen.value, close);

const picked = computed(() => props.pool.find((game) => game.id === pickedId.value) ?? null);
const running = computed(() => !!picked.value && props.runningIds.has(picked.value.id));
const canPickAgain = computed(() => props.pool.length > 1);
const statusMeta = computed(() => (picked.value ? getGamePlayStatusMeta(picked.value) : null));
const playtime = computed(() => {
  const seconds = Number(picked.value?.playtime_seconds ?? 0);
  return seconds > 0 ? formatPlaytime(seconds) : t("library.random.not_played_yet");
});

const pick = () => {
  pickedId.value = picker.next(props.pool.map((game) => game.id));
  pickCount.value += 1;
};

watch(isOpen, async (open) => {
  if (!open) return;
  pick();
  await nextTick();
  playButton.value?.focus();
});

// A game that leaves the pool while shown (removed, filtered out) is replaced.
watch(() => props.pool.map((game) => game.id).join(","), () => {
  if (!isOpen.value) return;
  if (!props.pool.length) close();
  else if (!picked.value) pick();
});

const play = () => {
  if (!picked.value || running.value) return;
  emit("play", picked.value);
  close();
};
const details = () => {
  if (!picked.value) return;
  const game = picked.value;
  close();
  emit("details", game);
};
</script>

<template>
  <Teleport to="body">
    <div v-if="isOpen && picked" class="fixed inset-0 z-[150] flex items-center justify-center p-4">
      <div class="absolute inset-0 bg-black/85" @click="close"></div>
      <section
        ref="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="random-pick-title"
        aria-describedby="random-pick-pool"
        tabindex="-1"
        class="random-dialog w-full max-w-md rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.9)] outline-none"
        data-testid="random-pick-dialog"
      >
        <div class="px-6 pt-5 pb-4 overflow-y-auto min-h-0 space-y-4">
          <div class="flex items-center justify-between gap-3">
            <h3 id="random-pick-title" class="ui-dialog-title inline-flex items-center gap-2" style="color: var(--text-primary)">
              <IconDice5 class="w-5 h-5" style="color: var(--brand)" aria-hidden="true" />{{ t("library.random.random_game") }}
            </h3>
            <span id="random-pick-pool" class="text-xs" style="color: var(--text-muted)" data-testid="random-pick-pool">{{ tCountPlain("library.random.from_games", pool.length) }}</span>
          </div>
          <div class="random-cover" aria-hidden="true">
            <div :key="pickCount" class="random-cover-inner">
              <CoverImage v-if="gameCoverSrc(picked)" :game="picked" img-class="w-full h-full object-cover" />
              <CoverPlaceholder v-else class="w-full h-full" :title="picked.title" />
            </div>
          </div>
          <div class="space-y-1" aria-live="polite">
            <p class="text-base font-semibold break-words" style="color: var(--text-primary)" data-testid="random-pick-title">{{ picked.title }}</p>
            <p class="text-sm flex flex-wrap items-center gap-x-2 gap-y-1" style="color: var(--text-secondary)">
              <span v-if="picked.version">{{ picked.version }}</span>
              <span v-if="picked.version" aria-hidden="true">·</span>
              <span v-if="statusMeta" class="inline-flex items-center gap-1">
                <component :is="statusMeta.icon" class="w-3.5 h-3.5" :class="statusMeta.toneClass" aria-hidden="true" />{{ statusMeta.label }}
              </span>
              <span aria-hidden="true">·</span>
              <span>{{ playtime }}</span>
            </p>
            <p v-if="running" class="text-xs" style="color: var(--text-muted)">{{ t("library.random.this_game_is_running") }}</p>
          </div>
        </div>
        <div data-toast-floor class="random-footer px-6 py-4 flex flex-wrap items-center justify-end gap-2">
          <button type="button" class="random-secondary px-3 py-2 rounded-lg text-sm font-medium" @click="close">{{ t("common.button.close") }}</button>
          <button type="button" class="random-secondary px-3 py-2 rounded-lg text-sm font-medium" @click="details">{{ t("library.random.details") }}</button>
          <button type="button" class="random-secondary px-3 py-2 rounded-lg text-sm font-medium" :disabled="!canPickAgain" :title="canPickAgain ? undefined : t('library.random.only_one_game_matches')" @click="pick">{{ t("library.random.pick_again") }}</button>
          <button ref="playButton" type="button" data-controller-primary class="random-primary px-4 py-2 rounded-lg text-sm font-semibold inline-flex items-center gap-1.5" :disabled="running" @click="play">
            <IconPlayerPlayFilled class="w-4 h-4" aria-hidden="true" />{{ t("common.button.play") }}
          </button>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.random-dialog { background: var(--bg-surface); border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border)); box-shadow: var(--shadow-modal); }
.random-cover { aspect-ratio: 16 / 9; border-radius: var(--radius-xl); overflow: hidden; background: var(--bg-inset); }
.random-cover-inner { width: 100%; height: 100%; animation: random-cover-in 220ms ease-out; }
@keyframes random-cover-in {
  from { opacity: 0; transform: scale(0.97); }
  to { opacity: 1; transform: none; }
}
@media (prefers-reduced-motion: reduce) {
  .random-cover-inner { animation: none; }
}
.random-footer { border-top: 1px solid var(--border); }
.random-secondary { color: var(--text-secondary); border: var(--button-border-width) solid var(--quiet-button-border, var(--border)); }
.random-secondary:hover:not(:disabled) { color: var(--button-hover-text, var(--text-primary)); background: var(--quiet-button-hover-bg, var(--bg-overlay)); border-color: var(--button-hover-border, var(--border)); }
.random-secondary:disabled { opacity: 0.5; cursor: not-allowed; }
.random-primary { background: var(--brand); color: var(--on-brand); box-shadow: var(--shadow-brand); }
.random-primary:hover:not(:disabled) { filter: brightness(1.08); }
.random-primary:disabled { opacity: 0.5; cursor: not-allowed; }
.random-secondary:focus-visible, .random-primary:focus-visible { outline: none; box-shadow: 0 0 0 3px var(--focus-ring); }
</style>

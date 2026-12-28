<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// The "Your taste" window of the "For you" sort: a tile for each tag that
// counts most, with its strength and the Boost and Ignore buttons, and a search
// over all catalog tags. The page loads the new order when the window closes.
import { computed, nextTick, ref, useTemplateRef, watch } from "vue";
import { IconAlertTriangle, IconArrowUp, IconBan, IconLoader2, IconX, IconZoom } from "@tabler/icons-vue";
import type { DiscoverTagOption } from "../../services/api";
import { useDiscoverHidden } from "../../composables/useDiscoverHidden";
import { useDiscoverTaste } from "../../composables/useDiscoverTaste";
import { formatNumber, t, tCountPlain } from "../../i18n";
import { controllerFocusText, refreshControllerHints, useControllerActions } from "../../utils/controllerActions";
import { hiddenTagKeys } from "../../utils/discoverHidden";
import { nextTasteChoice, tasteIsEmpty, tasteTiles, type TasteTile } from "../../utils/discoverTaste";
import { useModalKeyboard } from "../../utils/modalKeyboard";
import { notifyError, runNewestUndo, toasts } from "../../utils/toast";

const props = defineProps<{ open: boolean; tags: readonly DiscoverTagOption[] }>();
const emit = defineEmits<{ close: [] }>();

const { taste, tags: strongest, games, loading, loadError, saveError, load, set, reset } = useDiscoverTaste();
const { hidden } = useDiscoverHidden();
const search = ref("");

const dialog = useTemplateRef<HTMLElement>("dialog");
const searchInput = useTemplateRef<HTMLInputElement>("searchInput");
const list = useTemplateRef<HTMLElement>("list");
const close = () => emit("close");
useModalKeyboard(dialog, () => props.open, close, () => searchInput.value);

watch(() => props.open, (open) => {
  if (!open) return;
  search.value = "";
  void load();
}, { immediate: true });
watch(search, () => list.value?.scrollTo({ top: 0 }));

const hiddenTags = computed(() => hiddenTagKeys(hidden.value));
const tiles = computed(() => tasteTiles(strongest.value, taste.value, props.tags, hiddenTags.value, search.value));
const intro = computed(() =>
  games.value > 0
    ? tCountPlain("discover.taste.intro_games", games.value, { number: formatNumber(games.value, undefined, "en-US") })
    : t("discover.taste.for_you_looks_for_these_tags"),
);
const emptyText = computed(() =>
  search.value.trim()
    ? t("discover.taste.no_tag_matches_your_search")
    : t("discover.taste.no_tags_yet_search"),
);
const status = computed(() => (loading.value || loadError.value ? "" : tCountPlain("common.count.tags", tiles.value.length)));

// --- Actions ---------------------------------------------------------------------
// A tag whose change is being saved takes no second click.
const saving = new Set<string>();
async function choose(tile: TasteTile, clicked: "boost" | "ignore"): Promise<void> {
  if (saving.has(tile.key)) return;
  saving.add(tile.key);
  const saved = await set(tile.name, nextTasteChoice(tile.choice, clicked));
  saving.delete(tile.key);
  // The window shows the error itself; a closed one cannot.
  if (!saved && !props.open) notifyError(saveError.value);
}
const nothingChanged = computed(() => tasteIsEmpty(taste.value));
let resetting = false;
async function resetAll(): Promise<void> {
  if (nothingChanged.value || resetting) return;
  resetting = true;
  await reset();
  resetting = false;
}
/** Focus goes to the search: the Try again button goes away. */
async function retry(): Promise<void> {
  searchInput.value?.focus();
  await load();
}

// The message with Undo is outside the window, where a controller cannot go.
const canUndo = computed(() => toasts.some((toast) => toast.undo));
watch(canUndo, () => { if (props.open) void nextTick(refreshControllerHints); });
useControllerActions(dialog, {
  play: () => { void runNewestUndo(); },
  search: () => { if (searchInput.value) controllerFocusText(searchInput.value); },
  hints: () => [
    { button: "A", label: t("frame.controller.select") },
    ...(canUndo.value ? [{ button: "X", label: t("frame.controller.undo") }] : []),
    { button: "Y", label: t("frame.controller.search") },
    { button: "B", label: t("frame.controller.close") },
  ],
});
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="fixed inset-0 z-[150] flex items-center justify-center p-4">
      <div class="absolute inset-0 bg-black/85" aria-hidden="true" @click="close"></div>
      <section
        ref="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="taste-title"
        aria-describedby="taste-intro"
        tabindex="-1"
        class="taste-dialog relative flex w-full max-w-3xl flex-col overflow-hidden rounded-xl outline-none"
      >
        <header class="taste-head">
          <div class="min-w-0">
            <h2 id="taste-title" class="ui-dialog-title">{{ t("discover.taste.your_taste") }}</h2>
            <p id="taste-intro" class="taste-intro text-xs">{{ intro }}</p>
          </div>
          <button type="button" class="ui-icon-btn taste-close" :aria-label="t('common.button.close')" :title="t('discover.taste.close_esc')" @click="close">
            <IconX class="w-5 h-5" aria-hidden="true" />
          </button>
        </header>
        <div class="relative mx-6">
          <IconZoom class="taste-search-icon" aria-hidden="true" />
          <input ref="searchInput" v-model="search" type="search" class="settings-input taste-search w-full" :aria-label="t('discover.taste.search_all_tags')" :placeholder="t('discover.taste.search_all_tags_placeholder')" />
        </div>
        <p class="sr-only" role="status">{{ status }}</p>
        <p v-if="saveError" role="alert" class="taste-error text-sm" data-testid="taste-save-error">
          <IconAlertTriangle class="w-4 h-4 shrink-0" aria-hidden="true" />
          <span>{{ t("discover.taste.your_last_change", { save_error: saveError }) }}</span>
        </p>
        <div ref="list" class="taste-body">
          <p v-if="loading" class="taste-note text-sm">
            <IconLoader2 class="w-4 h-4 animate-spin shrink-0" aria-hidden="true" />
            {{ t("discover.taste.reading_your_taste") }}
          </p>
          <div v-else-if="loadError" class="taste-note text-sm">
            <p role="alert">{{ loadError }}</p>
            <button type="button" class="ui-card-btn" @click="retry">{{ t("common.button.try_again") }}</button>
          </div>
          <p v-else-if="!tiles.length" class="taste-note text-sm">{{ emptyText }}</p>
          <div v-else role="list" :aria-label="t('discover.taste.tags_label')" class="taste-tiles">
            <div
              v-for="tile in tiles"
              :key="tile.key"
              role="listitem"
              class="taste-tile"
              :aria-label="tile.label"
              :data-taste-tag="tile.key"
              :data-choice="tile.choice"
            >
              <div class="taste-tile-head">
                <span class="taste-tile-name" :title="tile.name">{{ tile.name }}</span>
                <span v-if="tile.state" class="taste-tile-state">{{ tile.state }}</span>
              </div>
              <!-- Tags outside the strongest ones have no measure; the room stays. -->
              <div class="taste-bar" :class="{ 'taste-bar--none': tile.percent === null }" aria-hidden="true">
                <span :style="{ width: `${tile.percent ?? 0}%` }"></span>
              </div>
              <div class="taste-tile-actions">
                <button type="button" class="taste-btn" data-taste-choice="boost" :aria-pressed="tile.choice === 'boost'" :aria-label="t('discover.taste.boost', { tile: tile.name })" @click="choose(tile, 'boost')">
                  <IconArrowUp class="w-3.5 h-3.5" aria-hidden="true" />
                  {{ t("discover.taste.boost_button") }}
                </button>
                <button type="button" class="taste-btn" data-taste-choice="ignore" :aria-pressed="tile.choice === 'ignore'" :aria-label="t('discover.taste.ignore', { tile: tile.name })" @click="choose(tile, 'ignore')">
                  <IconBan class="w-3.5 h-3.5" aria-hidden="true" />
                  {{ t("discover.taste.ignore_button") }}
                </button>
              </div>
            </div>
          </div>
        </div>
        <footer class="taste-foot">
          <p class="text-xs">{{ t("discover.taste.new_order_shows") }}</p>
          <!-- aria-disabled, not disabled: the button keeps focus after a reset. -->
          <button type="button" class="ui-card-btn taste-reset" :aria-disabled="nothingChanged || undefined" :title="t('discover.taste.set_every_tag_back')" @click="resetAll">{{ t("common.button.reset") }}</button>
        </footer>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.taste-dialog {
  /* One height for every search, so the window does not jump. */
  height: min(calc(var(--app-vh) * 0.9), 42rem);
  background: var(--bg-surface);
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border));
  box-shadow: var(--shadow-modal);
  color: var(--text-primary);
}
.taste-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.75rem;
  padding: 1.25rem 1.5rem 0.75rem;
}
.taste-intro {
  margin-top: 0.125rem;
  color: var(--text-secondary);
}
.taste-close {
  display: grid;
  place-items: center;
  flex-shrink: 0;
  width: 2.375rem;
  height: 2.375rem;
  border-radius: var(--radius-lg);
  color: var(--text-secondary);
}
.taste-search {
  padding-left: 2.25rem;
}
.taste-search-icon {
  position: absolute;
  top: 50%;
  left: 0.75rem;
  width: 1rem;
  height: 1rem;
  transform: translateY(-50%);
  color: var(--text-muted);
}
.taste-error {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin: 0.75rem 1.5rem 0;
  color: var(--danger-text);
  overflow-wrap: anywhere;
}
.taste-body {
  min-height: 0;
  flex: 1 1 auto;
  margin-top: 0.75rem;
  padding: 0.25rem 1.5rem 1rem;
  overflow-y: auto;
}
.taste-note {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem;
  color: var(--text-secondary);
}
.taste-tiles {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 13rem), 1fr));
  gap: 0.75rem;
}
.taste-tile {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 0.5rem;
  padding: 0.75rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--bg-raised);
}
.taste-tile[data-choice="boost"] {
  border-color: var(--brand-mark);
}
.taste-tile[data-choice="ignore"] {
  border-style: dashed;
}
.taste-tile-head {
  display: flex;
  align-items: baseline;
  gap: 0.5rem;
  min-width: 0;
}
.taste-tile-name {
  min-width: 0;
  overflow: hidden;
  font-size: 0.875rem;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.taste-tile[data-choice="ignore"] .taste-tile-name {
  color: var(--text-secondary);
  text-decoration: line-through;
}
.taste-tile-state {
  flex-shrink: 0;
  margin-left: auto;
  color: var(--text-secondary);
  font-size: 0.75rem;
  font-weight: 600;
}
.taste-bar {
  height: 0.375rem;
  overflow: hidden;
  border-radius: var(--radius-full);
  background: var(--bg-inset);
}
.taste-bar--none {
  visibility: hidden;
}
.taste-bar span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--brand-mark);
}
.taste-tile-actions {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 0.5rem;
}
.taste-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.25rem;
  min-height: 2rem;
  padding: 0.25rem 0.5rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  color: var(--text-secondary);
  font-size: 0.8125rem;
  font-weight: 500;
}
.taste-btn:hover {
  color: var(--text-primary);
}
.taste-btn[aria-pressed="true"] {
  background: var(--selected-bg);
  border-color: var(--selected-border);
  color: var(--selected-text);
  font-weight: 700;
}
.taste-btn:focus-visible,
.taste-reset:focus-visible,
.taste-close:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.taste-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  padding: 0.75rem 1.5rem;
  border-top: 1px solid var(--border);
  color: var(--text-secondary);
}
.taste-reset {
  flex-shrink: 0;
}
.taste-reset[aria-disabled="true"] {
  border-style: dashed;
  color: var(--text-muted);
  cursor: default;
}
@media (pointer: coarse) {
  .taste-btn {
    min-height: 2.75rem;
  }
}
</style>

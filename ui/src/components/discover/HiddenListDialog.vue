<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
// The Hidden list window of Discover: the hidden games, developers and tags
// with a search, a Remove button per entry, and for developers and tags the
// matching catalog names with a Hide button. Only the rows near the visible
// part are in the page; every row has the same height.
import { computed, nextTick, onBeforeUnmount, ref, useTemplateRef, watch } from "vue";
import { IconEyeOff, IconX, IconZoom } from "@tabler/icons-vue";
import { api, type DiscoverHiddenGame, type DiscoverHiddenKind, type DiscoverSite, type DiscoverTagOption } from "../../services/api";
import { useDiscoverHidden } from "../../composables/useDiscoverHidden";
import { formatNumber, t } from "../../i18n";
import { controllerFocusText, refreshControllerHints, useControllerActions } from "../../utils/controllerActions";
import { discoverSiteNames } from "../../utils/discoverView";
import { hiddenEntries, hiddenEntryValue, hiddenListRows, listWindow, searchTags, type HiddenRow } from "../../utils/discoverHidden";
import { rovingIndex, useModalKeyboard } from "../../utils/modalKeyboard";
import { runNewestUndo, toasts } from "../../utils/toast";

const props = defineProps<{ open: boolean; tab: DiscoverHiddenKind; tags: readonly DiscoverTagOption[] }>();
const emit = defineEmits<{ close: [] }>();

const TABS: { kind: DiscoverHiddenKind; label: string }[] = [
  { kind: "game", label: t("discover.hidden_list.games") },
  { kind: "developer", label: t("discover.hidden_list.developers") },
  { kind: "tag", label: t("discover.hidden_list.tags") },
];
const { hidden, hide, unhide } = useDiscoverHidden();
const active = ref<DiscoverHiddenKind>("game");
const search = ref("");

const dialog = useTemplateRef<HTMLElement>("dialog");
const searchInput = useTemplateRef<HTMLInputElement>("searchInput");
const list = useTemplateRef<HTMLElement>("list");
const close = () => emit("close");
const activeTabButton = () => dialog.value?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]');
useModalKeyboard(dialog, () => props.open, close, activeTabButton);

const count = (kind: DiscoverHiddenKind) => hiddenEntries(hidden.value, kind).length;
const selectTab = (kind: DiscoverHiddenKind) => {
  if (active.value === kind) return;
  active.value = kind;
  search.value = "";
};
const onTabKeydown = (event: KeyboardEvent, index: number) => {
  const next = rovingIndex(event.key, index, TABS.length);
  if (next === null) return;
  event.preventDefault();
  selectTab(TABS[next]!.kind);
  void nextTick(() => activeTabButton()?.focus());
};
const cycleTab = (step: number) => {
  const index = TABS.findIndex((tab) => tab.kind === active.value);
  selectTab(TABS[(index + step + TABS.length) % TABS.length]!.kind);
  void nextTick(() => activeTabButton()?.focus());
};
// The message with Undo is outside the window, where a controller cannot go.
const canUndo = computed(() => toasts.some((toast) => toast.undo));
watch(canUndo, () => { if (props.open) void nextTick(refreshControllerHints); });
useControllerActions(dialog, {
  play: () => { void runNewestUndo(); },
  prevTab: () => cycleTab(-1),
  nextTab: () => cycleTab(1),
  search: () => { if (searchInput.value) controllerFocusText(searchInput.value); },
  hints: () => [
    { button: "A", label: t("frame.controller.select") },
    { button: "LB/RB", label: t("frame.controller.tabs") },
    ...(canUndo.value ? [{ button: "X", label: t("frame.controller.undo") }] : []),
    { button: "Y", label: t("frame.controller.search") },
    { button: "B", label: t("frame.controller.close") },
  ],
});

// --- Catalog results: tags come from the loaded filter list, developers from the index. ---
const developers = ref<{ name: string; count: number }[] | "error" | null>([]);
let request = 0;
let timer: ReturnType<typeof setTimeout> | undefined;
watch([search, active], () => {
  clearTimeout(timer);
  const ticket = ++request;
  const text = search.value.trim();
  if (active.value !== "developer" || !text) { developers.value = []; return; }
  developers.value = null;
  timer = setTimeout(() => {
    void api.searchDiscoverDevelopers(text).then((result) => {
      if (ticket === request) developers.value = result.success ? result.developers ?? [] : "error";
    });
  }, 200);
});
onBeforeUnmount(() => { clearTimeout(timer); request += 1; });
const results = computed(() => (active.value === "tag" ? searchTags(props.tags, search.value) : developers.value));

const siteNames = (game: DiscoverHiddenGame) => discoverSiteNames(game.ids.map((id) => id.split(":", 1)[0] as DiscoverSite)).join(t("common.list_separator"));
// Hidden from the results of this search (see hiddenListRows).
const justHidden = ref<string[]>([]);
watch([search, active], () => { justHidden.value = []; }, { flush: "sync" });
const rows = computed(() => hiddenListRows(hidden.value, active.value, search.value, results.value, siteNames, justHidden.value));
const SEARCH_HINTS: Record<DiscoverHiddenKind, { placeholder: string; label: string }> = {
  game: { placeholder: t("discover.hidden_list.search_games_placeholder"), label: t("discover.hidden_list.search_games") },
  developer: { placeholder: t("discover.hidden_list.search_developers_placeholder"), label: t("discover.hidden_list.search_developers") },
  tag: { placeholder: t("discover.hidden_list.search_tags_placeholder"), label: t("discover.hidden_list.search_tags") },
};
const searchHint = computed(() => SEARCH_HINTS[active.value]);
const LIST_LABELS: Record<DiscoverHiddenKind, string> = {
  game: t("discover.hidden_list.hidden_games"),
  developer: t("discover.hidden_list.hidden_developers"),
  tag: t("discover.hidden_list.hidden_tags"),
};
const emptyText = computed(() => {
  if (search.value.trim()) return t("discover.hidden_list.no_hidden_game_matches");
  if (active.value === "game") return t("discover.hidden_list.no_hidden_games_to_hide");
  if (active.value === "developer") return t("discover.hidden_list.no_hidden_developers_search");
  return t("discover.hidden_list.no_hidden_tags_search");
});
const entryRows = computed(() => rows.value.filter((row) => row.type === "entry").length);
const status = computed(() => {
  if (!search.value.trim()) return "";
  const number = entryRows.value;
  return active.value === "game" || results.value === null || results.value === "error"
    ? t("discover.hidden_list.found", { number })
    : t("discover.hidden_list.found_and_catalog", { number, catalog: results.value.length });
});

// --- The row window ----------------------------------------------------------------
// The focused row stays in the page wherever the list scrolls, so it never
// loses focus.
const rowHeight = ref(0);
const view = ref({ top: 0, height: 0 });
const focusedKey = ref("");
const measure = () => {
  const element = list.value;
  if (!element) return;
  rowHeight.value = element.querySelector<HTMLElement>("[data-hidden-row]")?.offsetHeight ?? rowHeight.value;
  view.value = { top: element.scrollTop, height: element.clientHeight };
};
const shown = computed<{ row: HiddenRow; index: number }[]>(() => {
  const { start, end } = listWindow(view.value.top, view.value.height, rowHeight.value, rows.value.length);
  const items = rows.value.slice(start, end).map((row, offset) => ({ row, index: start + offset }));
  const focused = focusedKey.value ? rows.value.findIndex((row) => row.key === focusedKey.value) : -1;
  if (focused >= 0 && (focused < start || focused >= end)) items.push({ row: rows.value[focused]!, index: focused });
  return items;
});
let observer: ResizeObserver | null = null;
watch(list, (element) => {
  observer?.disconnect();
  if (!element) return;
  observer = new ResizeObserver(measure);
  observer.observe(element);
  measure();
}, { flush: "post" });
watch(rows, () => void nextTick(measure));
onBeforeUnmount(() => observer?.disconnect());
const onFocusin = (event: FocusEvent) => {
  focusedKey.value = (event.target as HTMLElement).closest<HTMLElement>("[data-hidden-row]")?.dataset.hiddenRow ?? "";
};
const onFocusout = () => { focusedKey.value = ""; };
watch([active, search], () => list.value?.scrollTo({ top: 0 }));

watch(() => props.open, (open) => {
  if (!open) return;
  active.value = props.tab;
  search.value = "";
  focusedKey.value = "";
  justHidden.value = [];
}, { immediate: true });

// --- Actions --------------------------------------------------------------------------
const busy = ref(false);
/** Focus goes to the row that takes the removed one's place, else the last, else the search. */
async function removeRow(row: HiddenRow, index: number): Promise<void> {
  if (busy.value || !row.entry) return;
  const kind = active.value;
  busy.value = true;
  const done = await unhide(kind, hiddenEntryValue(row.entry));
  busy.value = false;
  if (!done || active.value !== kind) return;
  await nextTick();
  if (dialog.value?.contains(document.activeElement) && document.activeElement !== dialog.value) return;
  const buttons = [...(list.value?.querySelectorAll<HTMLElement>("[data-hidden-action]") ?? [])]
    .map((element) => ({ element, index: Number(element.dataset.hiddenAction) }))
    .sort((a, b) => a.index - b.index);
  const next = buttons.find((item) => item.index >= index) ?? buttons.at(-1);
  (next?.element ?? searchInput.value)?.focus();
}
async function hideRow(row: HiddenRow): Promise<void> {
  if (busy.value || row.hidden) return;
  busy.value = true;
  // Before the hide: its answer already changes the rows.
  justHidden.value = [...justHidden.value, row.name];
  if (!(await hide(active.value, row.name))) justHidden.value = justHidden.value.filter((name) => name !== row.name);
  busy.value = false;
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="fixed inset-0 z-[150] flex items-center justify-center p-4">
      <div class="absolute inset-0 bg-black/85" aria-hidden="true" @click="close"></div>
      <section
        ref="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="hidden-list-title"
        tabindex="-1"
        class="hidden-dialog relative flex w-full max-w-xl flex-col overflow-hidden rounded-xl outline-none"
      >
        <header class="hidden-head">
          <div class="min-w-0">
            <h2 id="hidden-list-title" class="ui-dialog-title">{{ t("discover.hidden_list.hidden_list") }}</h2>
            <p class="hidden-intro text-xs">{{ t("discover.hidden_list.discover_leaves_these_out") }}</p>
          </div>
          <button type="button" class="ui-icon-btn hidden-close" :aria-label="t('common.button.close')" :title="t('discover.hidden_list.close_esc')" @click="close">
            <IconX class="w-5 h-5" aria-hidden="true" />
          </button>
        </header>
        <div class="hidden-tabs" role="tablist" :aria-label="t('discover.hidden_list.hidden_list')">
          <button
            v-for="(tab, index) in TABS"
            :id="`hidden-tab-${tab.kind}`"
            :key="tab.kind"
            type="button"
            role="tab"
            class="ui-tab hidden-tab"
            :aria-selected="active === tab.kind"
            aria-controls="hidden-panel"
            :tabindex="active === tab.kind ? 0 : -1"
            @click="selectTab(tab.kind)"
            @keydown="onTabKeydown($event, index)"
          >{{ tab.label }} <span class="hidden-tab-count">{{ formatNumber(count(tab.kind), undefined, "en-US") }}</span></button>
        </div>
        <div id="hidden-panel" role="tabpanel" :aria-labelledby="`hidden-tab-${active}`" class="hidden-panel">
          <div class="relative">
            <IconZoom class="hidden-search-icon" aria-hidden="true" />
            <input ref="searchInput" v-model="search" type="search" class="settings-input hidden-search w-full" :aria-label="searchHint.label" :placeholder="searchHint.placeholder" />
          </div>
          <p class="sr-only" role="status">{{ status }}</p>
          <p v-if="!rows.length" class="hidden-empty text-sm">{{ emptyText }}</p>
          <!-- Rows sit at their own place in a box as high as the whole list. -->
          <div v-show="rows.length" ref="list" class="hidden-rows" data-testid="hidden-rows" @scroll.passive="measure" @focusin="onFocusin" @focusout="onFocusout">
            <div role="list" :aria-label="LIST_LABELS[active]" class="relative" :style="{ height: `calc(var(--hidden-row) * ${rows.length})` }">
              <div
                v-for="{ row, index } in shown"
                :key="row.key"
                :role="row.type === 'heading' ? 'presentation' : 'listitem'"
                class="hidden-row"
                :class="`hidden-row--${row.type}`"
                :aria-setsize="row.type === 'heading' ? undefined : rows.length"
                :aria-posinset="row.type === 'heading' ? undefined : index + 1"
                :data-hidden-row="row.key"
                :style="{ top: `calc(var(--hidden-row) * ${index})` }"
              >
                <h3 v-if="row.type === 'heading'" class="hidden-row-heading">{{ row.name }}</h3>
                <template v-else>
                  <span class="hidden-row-text">
                    <span class="hidden-row-name" :title="row.name">{{ row.name }}</span>
                    <span v-if="row.detail" class="hidden-row-detail">{{ row.detail }}</span>
                  </span>
                  <button
                    v-if="row.type === 'entry'"
                    type="button"
                    class="ui-card-btn hidden-row-btn"
                    :data-hidden-action="index"
                    :aria-label="t('discover.hidden_list.remove_from_the_hidden_list', { row: row.name })"
                    @click="$event.detail > 1 || removeRow(row, index)"
                  >{{ t("common.button.remove") }}</button>
                  <!-- aria-disabled, not removed: the button keeps focus after a hide. -->
                  <button
                    v-else-if="row.type === 'result'"
                    type="button"
                    class="ui-card-btn hidden-row-btn"
                    :data-hidden-action="index"
                    :aria-disabled="row.hidden ? 'true' : undefined"
                    :aria-label="row.hidden ? t('discover.hidden_list.is_hidden', { row: row.name }) : t('discover.hidden_list.hide', { row: row.name })"
                    @click="hideRow(row)"
                  >
                    <IconEyeOff class="w-3.5 h-3.5" aria-hidden="true" />
                    {{ row.hidden ? t("discover.hidden_list.hidden_button") : t("common.button.hide") }}
                  </button>
                </template>
              </div>
            </div>
          </div>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.hidden-dialog {
  /* One height for every tab and search, so the window does not jump. */
  height: min(calc(var(--app-vh) * 0.9), 40rem);
  background: var(--bg-surface);
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border));
  box-shadow: var(--shadow-modal);
  color: var(--text-primary);
}
.hidden-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 0.75rem;
  padding: 1.25rem 1.5rem 0.5rem;
}
.hidden-intro {
  margin-top: 0.125rem;
  color: var(--text-secondary);
}
.hidden-close {
  display: grid;
  place-items: center;
  flex-shrink: 0;
  width: 2.375rem;
  height: 2.375rem;
  border-radius: var(--radius-lg);
  color: var(--text-secondary);
}
.hidden-tabs {
  display: flex;
  gap: 0.25rem;
  padding: 0 1.5rem;
  border-bottom: 1px solid var(--border);
}
.hidden-tab {
  min-height: 2.5rem;
  padding: 0.5rem 0.75rem;
  border-bottom: 2px solid transparent;
  color: var(--text-secondary);
  font-size: 0.875rem;
  font-weight: var(--tab-weight, 600);
}
.hidden-tab:hover,
.hidden-tab[aria-selected="true"] {
  color: var(--text-primary);
}
.hidden-tab[aria-selected="true"] {
  border-bottom-color: var(--tab-active-line, var(--brand-mark));
  color: var(--tab-active-text, var(--text-primary));
}
.hidden-tab-count {
  margin-left: 0.125rem;
  color: var(--text-muted);
  font-size: 0.75rem;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}
.hidden-tab:focus-visible,
.hidden-close:focus-visible,
.hidden-row-btn:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
}
.hidden-panel {
  display: flex;
  min-height: 0;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 0.75rem;
  padding: 1rem 1.5rem 0;
}
.hidden-search {
  padding-left: 2.25rem;
}
.hidden-search-icon {
  position: absolute;
  top: 50%;
  left: 0.75rem;
  width: 1rem;
  height: 1rem;
  transform: translateY(-50%);
  color: var(--text-muted);
}
.hidden-empty {
  max-width: 28rem;
  color: var(--text-secondary);
  text-wrap: pretty;
}
.hidden-rows {
  --hidden-row: 3.25rem;
  min-height: 0;
  flex: 1 1 auto;
  margin: 0 -1.5rem;
  padding: 0 1.5rem 1rem;
  overflow-y: auto;
}
@media (pointer: coarse) {
  .hidden-rows {
    --hidden-row: 3.5rem;
  }
  .hidden-row-btn {
    min-height: 2.75rem;
  }
}
.hidden-row {
  position: absolute;
  left: 0;
  right: 0;
  display: flex;
  align-items: center;
  gap: 0.75rem;
  height: var(--hidden-row);
  border-bottom: 1px solid var(--border);
}
.hidden-row--heading {
  align-items: flex-end;
  padding-bottom: 0.375rem;
}
.hidden-row--note {
  border-bottom: 0;
  color: var(--text-secondary);
}
.hidden-row-heading {
  color: var(--text-muted);
  font-size: 0.75rem;
  font-weight: 700;
}
.hidden-row-text {
  display: flex;
  min-width: 0;
  flex: 1 1 auto;
  flex-direction: column;
  font-size: 0.875rem;
}
.hidden-row-name,
.hidden-row-detail {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.hidden-row-detail {
  color: var(--text-secondary);
  font-size: 0.75rem;
}
.hidden-row-btn {
  flex-shrink: 0;
}
.hidden-row-btn[aria-disabled="true"] {
  border-style: dashed;
  color: var(--text-muted);
  cursor: default;
}
</style>

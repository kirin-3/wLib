<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { useSitesOff } from "../composables/useSitesOff";
import { computed, nextTick, ref, useId, useTemplateRef, watch } from "vue";
import { useEventListener } from "../composables/useEventListener";
import { formatFixed, t } from "../i18n";
import { useWindowCssWidth } from "../utils/windowWidth";
import { toCssPx } from "../utils/interfaceScalePreference";
import { IconChevronDown, IconChevronLeft, IconChevronRight } from "@tabler/icons-vue";
import type { GameRecord } from "../services/api";
import {
  addTagCsv,
  findLinksDisabledReason,
  launchModeApplicable,
  noInternetOnDisabledReason,
  removeTagCsv,
  type FindLinksCatalogState,
} from "../utils/bulkActions";
import { ENGINE_OPTIONS, engineLabel, isEngine } from "../utils/engines";
import { gameTags, isInstalled } from "../utils/libraryGames";
import { formatSelectionSummary } from "../utils/librarySelectionSummary";
import { normalizePlayStatus } from "../utils/playStatus";
import { seriesKey, seriesNameError } from "../utils/series";
import BulkMenuItem from "./BulkMenuItem.vue";

type MenuId = "actions" | "status" | "collections" | "updates" | "runtime" | "metadata" | "maintenance";
type SubView = "" | "launch-mode" | "add-tag" | "remove-tag" | "engine" | "series" | "collection";

const props = defineProps<{
  games: GameRecord[];
  hiddenCount?: number | undefined;
  visibleCount?: number | undefined;
  statuses: { value: string; label: string }[];
  collections: string[];
  tagSuggestions: string[];
  seriesSuggestions?: string[] | undefined;
  runningIds: ReadonlySet<number>;
  platform: string;
  busy: boolean;
  checking: boolean;
  savesBusy: boolean;
  eligibleChecks: number;
  canStopCount: number;
  eligibleF95Refreshes: number;
  eligibleUpdates: number;
  eligibleDownloads: number;
  catalogState?: FindLinksCatalogState | undefined;
}>();

const emit = defineEmits<{
  (event: "select-all"): void;
  (event: "done"): void;
  (event: "action", action: string, value?: string): void;
  (event: "wine"): void;
}>();

const root = useTemplateRef<HTMLElement>("root");
const markHintId = useId();
const removeHintId = useId();
const openMenu = ref<MenuId | null>(null);
const panelStyle = ref<Record<string, string>>({});
const subView = ref<SubView>("");
const collectionChoice = ref("");
const tagInput = ref("");
const removeTagChoice = ref("");
const engineInput = ref("");
const seriesInput = ref("");
const triggers = new Map<MenuId, HTMLElement>();

const hasRuntimeMenu = computed(() => props.platform === "linux" || props.platform === "windows");
const isLinux = computed(() => props.platform === "linux");
const menus = computed<{ id: MenuId; label: string }[]>(() => [
  { id: "status", label: t("library.bulk.status") },
  { id: "collections", label: t("library.bulk.collections") },
  { id: "updates", label: t("library.bulk.updates") },
  ...(hasRuntimeMenu.value ? [{ id: "runtime" as const, label: t("library.bulk.runtime") }] : []),
  { id: "metadata", label: t("library.bulk.metadata") },
  { id: "maintenance", label: t("library.bulk.maintenance") },
]);

// Use the scaled viewport so TV mode and large interface scales get the same
// space for the game list as a small window.
const viewportHeight = ref(window.innerHeight);
const windowWidth = useWindowCssWidth();
const compact = computed(() => toCssPx(viewportHeight.value) < 700 || windowWidth.value < 1100);
const menuButtons = computed(() => compact.value ? [{ id: "actions" as const, label: t("library.bulk.actions") }] : menus.value);
const triggerId = (id: MenuId) => compact.value ? "actions" : id;
const menuTitle = computed(() => menus.value.find(menu => menu.id === openMenu.value)?.label ?? t("library.bulk.bulk"));

const installedCount = computed(() => props.games.filter((game) => isInstalled(game)).length);
const hiddenCountValue = computed(() => props.hiddenCount ?? 0);
const selectionSummaryText = computed(() => formatSelectionSummary(props.games.length, hiddenCountValue.value));
const canSelectAll = computed(() => props.visibleCount === undefined || props.visibleCount > 0);

const setTrigger = (id: MenuId, el: unknown) => {
  if (el instanceof HTMLElement) triggers.set(id, el);
  else triggers.delete(id);
};

/** Closes an open menu; returns whether one was open (for controller Back). */
const closeMenu = (restoreFocus = true): boolean => {
  const id = openMenu.value;
  if (!id) return false;
  openMenu.value = null;
  subView.value = "";
  if (restoreFocus) triggers.get(triggerId(id))?.focus();
  return true;
};

const focusFirstItem = async () => {
  await nextTick();
  root.value?.querySelector<HTMLElement>("[role='menu'] [role='menuitem']:not([aria-disabled='true']), [role='menu'] input, [role='menu'] select")?.focus();
};

// Fixed placement above the trigger (below it when there is more room there),
// clamped into the window, so the scrolling library area and a narrow or short
// window never clip the panel. Rectangles use viewport pixels; styles use CSS
// pixels (the interface scale zooms the root).
const EDGE = 8;
const placePanel = async (id: MenuId) => {
  const rect = triggers.get(triggerId(id))?.getBoundingClientRect();
  if (!rect) return;
  panelStyle.value = { left: `${toCssPx(rect.left)}px`, bottom: `${toCssPx(window.innerHeight - rect.top + 6)}px`, visibility: "hidden" };
  await nextTick();
  const box = root.value?.querySelector<HTMLElement>("[role='menu']")?.getBoundingClientRect();
  const width = box?.width ?? 0;
  const height = box?.height ?? 0;
  const left = Math.max(EDGE, Math.min(rect.left, window.innerWidth - width - EDGE));
  const above = rect.top - 6 - EDGE;
  const below = window.innerHeight - rect.bottom - 6 - EDGE;
  const vertical = height <= above || above >= below
    ? { bottom: `${toCssPx(window.innerHeight - rect.top + 6)}px`, maxHeight: `${toCssPx(Math.max(above, 120))}px` }
    : { top: `${toCssPx(rect.bottom + 6)}px`, maxHeight: `${toCssPx(Math.max(below, 120))}px` };
  panelStyle.value = { left: `${toCssPx(left)}px`, ...vertical };
};

const toggleMenu = (id: MenuId) => {
  if (openMenu.value === id) { closeMenu(); return; }
  openMenu.value = id;
  subView.value = "";
  void placePanel(id).then(focusFirstItem);
};

const enterSubView = (view: SubView) => {
  subView.value = view;
  if (view === "remove-tag") removeTagChoice.value = removableTags.value[0] || "";
  void focusFirstItem();
};

const backToActions = () => {
  const previous = openMenu.value;
  openMenu.value = "actions";
  void nextTick(() => root.value?.querySelector<HTMLElement>(`[data-bulk-group="${previous}"]`)?.focus());
};

const run = (action: string, value?: string) => {
  closeMenu(false);
  emit("action", action, value);
};

const onMenuKeydown = (event: KeyboardEvent) => {
  if (event.key === "Escape" && openMenu.value) {
    event.stopPropagation();
    closeMenu();
    return;
  }
  if (event.target instanceof HTMLSelectElement || event.target instanceof HTMLInputElement) return;
  if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
  // Unavailable items stay in the arrow-key order, so their reason is read too.
  const items = [...(root.value?.querySelectorAll<HTMLElement>("[role='menu'] [role='menuitem']") ?? [])];
  if (!items.length) return;
  event.preventDefault();
  const index = items.indexOf(document.activeElement as HTMLElement);
  const next = event.key === "ArrowDown" ? index + 1 : index - 1;
  items[(next + items.length) % items.length]?.focus();
};

const onOutside = (event: MouseEvent) => {
  if (openMenu.value && !root.value?.contains(event.target as Node)) closeMenu(false);
};
const onResize = () => {
  viewportHeight.value = window.innerHeight;
  closeMenu(false);
};
watch(compact, () => closeMenu(false));
useEventListener(document, "mousedown", onOutside);
useEventListener(window, "resize", onResize);

defineExpose({ closeMenu, focusFirst: () => root.value?.querySelector<HTMLElement>(compact.value ? "[data-bulk-menu]" : "button:not(:disabled)")?.focus() });

// Each unavailable item shows its reason under its label (see BulkMenuItem).
const BUSY_REASON = t("library.bulk.wait_for_the_running_bulk");
const unavailable = (...reasons: (string | false)[]): string =>
  props.busy ? BUSY_REASON : reasons.find((reason): reason is string => !!reason) ?? "";
const statusSetNothing = (value: string) => props.games.every((game) => normalizePlayStatus(game.play_status, game.status) === value);
const allFavorite = computed(() => props.games.every((game) => game.is_favorite));
const noneFavorite = computed(() => props.games.every((game) => !game.is_favorite));
const hasCollection = (game: GameRecord, name: string) => (game.collections || []).some((entry) => entry.toLowerCase() === name.toLowerCase());
const collectionAddReason = computed(() => {
  if (!collectionChoice.value) return t("library.bulk.choose_a_collection_first");
  return props.games.every((game) => hasCollection(game, collectionChoice.value)) ? t("library.bulk.every_selected_game_is_already") : "";
});
const collectionRemoveReason = computed(() => {
  if (!collectionChoice.value) return t("library.bulk.choose_a_collection_first");
  return props.games.every((game) => !hasCollection(game, collectionChoice.value)) ? t("library.bulk.no_selected_game") : "";
});
const checkReason = computed(() => {
  if (!props.eligibleChecks) return t("library.bulk.selected_games_have_no_active");
  return props.checking ? t("library.bulk.update_check_is_running") : "";
});

const removableTags = computed(() => {
  const seen = new Map<string, string>();
  props.games.forEach((game) => gameTags(game).forEach((tag) => { if (!seen.has(tag.toLowerCase())) seen.set(tag.toLowerCase(), tag); }));
  return [...seen.values()].sort((a, b) => a.localeCompare(b));
});
const addTagReason = computed(() => {
  if (!tagInput.value.trim()) return t("library.bulk.type_a_tag_to_add");
  return props.games.some((game) => addTagCsv(game, tagInput.value) !== null) ? "" : t("library.bulk.every_selected_game_already");
});
const removeTagReason = computed(() => {
  if (!removableTags.value.length) return t("library.bulk.no_selected_game_has_tags");
  if (!removeTagChoice.value) return t("library.bulk.choose_a_tag_to_remove");
  return props.games.some((game) => removeTagCsv(game, removeTagChoice.value) !== null) ? "" : t("library.bulk.no_selected_game_has_that_tag");
});
const engineReason = computed(() => {
  const engine = engineInput.value;
  if (!engine) return t("library.bulk.choose_an_engine");
  return props.games.every((game) => isEngine(game.engine, engine)) ? t("library.bulk.every_selected_game_already_uses") : "";
});

// An empty name takes the selected games out of their series.
const seriesReason = computed(() => {
  const tooLong = seriesNameError(seriesInput.value);
  if (tooLong) return tooLong;
  const key = seriesKey(seriesInput.value);
  if (props.games.every((game) => seriesKey(game.series) === key)) {
    return key ? t("library.bulk.every_selected_game_is_already_in_this") : t("library.bulk.no_selected_game_is_in_a_series");
  }
  return "";
});

const launchModes = [
  { value: "auto", label: t("library.bulk.auto_detect") },
  { value: "native", label: t("library.bulk.linux_native") },
  { value: "wine_proton", label: "Wine / Proton" },
];
const launchModeDisabled = (mode: string) => !props.games.some((game) => launchModeApplicable(game, mode, props.runningIds));

const canResumeCount = computed(() => props.games.filter(game => game.update_checks_off).length);
const sandboxOnCount = computed(() => props.games.filter((game) => !game.sandbox_enabled).length);
const sandboxOffCount = computed(() => props.games.filter((game) => game.sandbox_enabled).length);
const noInternetOnReason = computed(() => noInternetOnDisabledReason(props.games, props.platform));
const noInternetOffCount = computed(() => props.games.filter((game) => game.block_network).length);
const savesDisabledReason = computed(() => (props.savesBusy ? t("library.bulk.save_backup_is_running") : ""));
const infoReason = computed(() => {
  if (!props.eligibleF95Refreshes) return t("library.bulk.selected_games_have_no_f95");
  if (props.checking) return t("library.bulk.update_check_is_running");
  return "";
});
const findLinksReason = computed(() =>
  findLinksDisabledReason(props.games, props.catalogState ?? "ready", sitesOff.value),
);
// "Refresh F95 info" is hidden while F95 is turned off in Settings.
const sitesOff = useSitesOff();
</script>

<template>
  <div ref="root" :class="{ 'bulk-bar--compact': compact }" class="bulk-bar flex flex-wrap items-center gap-2 p-3 rounded-xl" role="region" :aria-label="t('library.bulk.bulk_actions')" @keydown="onMenuKeydown">
    <strong class="bulk-count text-sm" :aria-label="selectionSummaryText">
      <span>{{ t("library.bulk.selected", { number: formatFixed(games.length) }) }}</span>
      <span v-if="hiddenCountValue > 0" class="bulk-hidden-note">{{ " " }}{{ t("library.bulk.hidden_by_filters", { hidden_count_value: hiddenCountValue }) }}</span>
    </strong>
    <button
      class="ui-action-btn bulk-btn px-2.5 py-1.5 rounded-lg text-xs font-semibold ui-hover-surface"
      v-if="!compact"
      :disabled="!canSelectAll"
      :title="canSelectAll ? undefined : t('library.bulk.no_visible_games_to_select')"
      @click="emit('select-all')"
    >{{ t("library.bulk.select_all") }}</button>
    <button class="ui-action-btn bulk-btn px-2.5 py-1.5 rounded-lg text-xs font-semibold ui-hover-surface" @click="emit('done')">{{ t("common.button.done") }}</button>

    <span v-if="!compact" class="bulk-divider" aria-hidden="true"></span>

    <div v-for="menu in menuButtons" :key="menu.id" class="bulk-menu">
      <button
        :ref="(el) => setTrigger(menu.id, el)"
        class="ui-action-btn bulk-btn px-2.5 py-1.5 rounded-lg text-xs font-semibold ui-hover-surface"
        aria-haspopup="menu"
        :aria-expanded="openMenu !== null && triggerId(openMenu) === menu.id"
        :data-bulk-menu="menu.id"
        @click="toggleMenu(menu.id)"
      ><span>{{ menu.label }}</span><IconChevronDown class="ui-action-icon" aria-hidden="true" /></button>

      <div v-if="openMenu !== null && triggerId(openMenu) === menu.id" class="bulk-menu-panel" :style="panelStyle" role="menu" :aria-label="t('library.bulk.actions_label', { menu_title: menuTitle })">
        <template v-if="openMenu === 'actions'">
          <BulkMenuItem :reason="canSelectAll ? '' : t('library.bulk.no_visible_games_to_select')" @select="closeMenu(); emit('select-all')">{{ t("library.bulk.select_all") }}</BulkMenuItem>
          <hr />
          <BulkMenuItem v-for="group in menus" :key="group.id" :data-bulk-group="group.id" @select="toggleMenu(group.id)">
            {{ group.label }}<IconChevronRight class="ui-action-icon" aria-hidden="true" />
          </BulkMenuItem>
          <hr />
          <BulkMenuItem danger :reason="unavailable()" :aria-describedby="busy ? undefined : removeHintId" @select="run('remove')">
            <span>{{ t("library.bulk.remove_from_library") }}<span :id="removeHintId" class="bulk-remove-note block" aria-hidden="true">{{ t("library.bulk.files_stay_on_disk") }}</span></span>
          </BulkMenuItem>
        </template>
        <button v-else-if="compact && !subView" role="menuitem" class="bulk-back" @click="backToActions">
          <IconChevronLeft class="ui-action-icon" aria-hidden="true" />{{ t("library.bulk.all_actions") }}
        </button>

        <!-- Status -->
        <template v-if="openMenu === 'status'">
          <BulkMenuItem v-for="item in statuses" :key="item.value" :reason="unavailable(statusSetNothing(item.value) && t('library.bulk.every_selected_game_already_has_this'))" @select="run('status', item.value)">{{ t("library.bulk.set_status", { item: item.label }) }}</BulkMenuItem>
          <hr />
          <BulkMenuItem :reason="unavailable(allFavorite && t('library.bulk.all_selected_games_are_already'))" @select="run('favorite')">{{ t("library.bulk.favorite") }}</BulkMenuItem>
          <BulkMenuItem :reason="unavailable(noneFavorite && t('library.bulk.no_selected_games_are_favorites'))" @select="run('unfavorite')">{{ t("library.bulk.unfavorite") }}</BulkMenuItem>
        </template>

        <!-- Collections -->
        <template v-else-if="openMenu === 'collections'">
          <label class="bulk-field">{{ t("library.bulk.collection") }}
            <select v-model="collectionChoice" :aria-label="t('library.bulk.collection')">
              <option value="">{{ t("library.bulk.choose_collection") }}</option>
              <option v-for="name in collections" :key="name">{{ name }}</option>
            </select>
          </label>
          <BulkMenuItem :reason="unavailable(collectionAddReason)" @select="run('add', collectionChoice)">{{ t("library.bulk.add_to_collection") }}</BulkMenuItem>
          <BulkMenuItem :reason="unavailable(collectionRemoveReason)" @select="run('remove-collection', collectionChoice)">{{ t("library.bulk.remove_from_collection") }}</BulkMenuItem>
        </template>

        <!-- Updates -->
        <template v-else-if="openMenu === 'updates'">
          <BulkMenuItem :reason="unavailable(!eligibleUpdates && t('library.bulk.no_selected_game_has_an_available'), !eligibleDownloads && t('library.bulk.no_selected_update_is_available'))" @select="run('review-downloads')">{{ t("library.bulk.review_downloads_in_updates") }}</BulkMenuItem>
          <BulkMenuItem :reason="unavailable(checkReason)" @select="run('check')">{{ t("library.bulk.check_for_updates") }}</BulkMenuItem>
          <BulkMenuItem :reason="unavailable(!eligibleUpdates && t('library.bulk.no_selected_game_has_an_available'))" :aria-describedby="!busy && eligibleUpdates ? markHintId : undefined" @select="run('updated')">
            <span>{{ t("library.bulk.mark_as_updated") }}<span :id="markHintId" class="bulk-note block" aria-hidden="true">{{ t("library.bulk.only_changes_the_recorded_version") }}</span></span>
          </BulkMenuItem>
          <BulkMenuItem :reason="unavailable(!eligibleUpdates && t('library.bulk.no_selected_game_has_an_available'))" @select="run('skip')">{{ t("library.bulk.skip_version") }}</BulkMenuItem>
          <BulkMenuItem :reason="unavailable(!canStopCount && t('library.bulk.no_selected_game_has_an_active'))" @select="run('stop-checks')">{{ t("library.bulk.stop_checking_for_updates", { can_stop_count: formatFixed(canStopCount) }) }}</BulkMenuItem>
          <BulkMenuItem :reason="unavailable(!canResumeCount && t('library.bulk.update_checks'))" @select="run('resume-checks')">{{ t("library.bulk.resume_update_checks", { can_resume_count: formatFixed(canResumeCount) }) }}</BulkMenuItem>
        </template>

        <!-- Runtime (Linux and Windows) -->
        <template v-else-if="openMenu === 'runtime'">
          <template v-if="isLinux && subView === 'launch-mode'">
            <button role="menuitem" class="bulk-back" @click="subView = ''"><IconChevronLeft class="ui-action-icon" aria-hidden="true" />{{ t("common.button.back") }}</button>
            <BulkMenuItem v-for="mode in launchModes" :key="mode.value" :reason="unavailable(launchModeDisabled(mode.value) && t('library.bulk.selected_games_are_already'))" @select="run('launch-mode', mode.value)">{{ mode.label }}</BulkMenuItem>
          </template>
          <template v-else>
            <BulkMenuItem v-if="isLinux" :reason="unavailable()" @select="closeMenu(false); emit('wine')">{{ t("library.bulk.set_wine_proton") }}</BulkMenuItem>
            <BulkMenuItem v-if="isLinux" :reason="unavailable()" @select="enterSubView('launch-mode')"><span>{{ t("library.bulk.set_launch_mode") }}</span><IconChevronRight class="ui-action-icon" aria-hidden="true" /></BulkMenuItem>
            <BulkMenuItem :reason="unavailable(!sandboxOnCount && t('library.bulk.all_selected_games_are_already_sandboxed'))" @select="run('sandbox-on')">{{ t("library.bulk.sandbox") }}</BulkMenuItem>
            <BulkMenuItem :reason="unavailable(!sandboxOffCount && t('library.bulk.no_selected_game_is_sandboxed'))" @select="run('sandbox-off')">{{ t("library.bulk.sandbox_off") }}</BulkMenuItem>
            <BulkMenuItem :reason="unavailable(noInternetOnReason)" @select="run('no-internet-on')">{{ t("library.bulk.no_internet") }}</BulkMenuItem>
            <BulkMenuItem :reason="unavailable(!noInternetOffCount && t('library.bulk.no_selected_game_has_no'))" @select="run('no-internet-off')">{{ t("library.bulk.no_internet_off") }}</BulkMenuItem>
          </template>
        </template>

        <!-- Metadata -->
        <template v-else-if="openMenu === 'metadata'">
          <template v-if="subView === 'add-tag'">
            <button role="menuitem" class="bulk-back" @click="subView = ''"><IconChevronLeft class="ui-action-icon" aria-hidden="true" />{{ t("common.button.back") }}</button>
            <label class="bulk-field">{{ t("library.bulk.tag") }}
              <input v-model="tagInput" list="bulk-tag-suggestions" type="text" :aria-label="t('library.bulk.tag_to_add')" @keydown.enter.prevent="!unavailable(addTagReason) && run('add-tag', tagInput)" />
            </label>
            <datalist id="bulk-tag-suggestions"><option v-for="tag in tagSuggestions" :key="tag" :value="tag" /></datalist>
            <BulkMenuItem class="bulk-submit" :reason="unavailable(addTagReason)" @select="run('add-tag', tagInput)">{{ t("library.bulk.add_tag") }}</BulkMenuItem>
          </template>
          <template v-else-if="subView === 'remove-tag'">
            <button role="menuitem" class="bulk-back" @click="subView = ''"><IconChevronLeft class="ui-action-icon" aria-hidden="true" />{{ t("common.button.back") }}</button>
            <label class="bulk-field">{{ t("library.bulk.tag") }}
              <select v-model="removeTagChoice" :aria-label="t('library.bulk.tag_to_remove')">
                <option v-for="tag in removableTags" :key="tag" :value="tag">{{ tag }}</option>
              </select>
            </label>
            <BulkMenuItem class="bulk-submit" :reason="unavailable(removeTagReason)" @select="run('remove-tag', removeTagChoice)">{{ t("library.bulk.remove_tag") }}</BulkMenuItem>
          </template>
          <template v-else-if="subView === 'engine'">
            <button role="menuitem" class="bulk-back" @click="subView = ''"><IconChevronLeft class="ui-action-icon" aria-hidden="true" />{{ t("common.button.back") }}</button>
            <label class="bulk-field">{{ t("library.bulk.engine") }}
              <select v-model="engineInput" :aria-label="t('library.bulk.engine')">
                <option value="">{{ t("library.bulk.choose_an_engine") }}</option>
                <option v-for="engine in ENGINE_OPTIONS" :key="engine" :value="engine">{{ engineLabel(engine) }}</option>
              </select>
            </label>
            <BulkMenuItem class="bulk-submit" :reason="unavailable(engineReason)" @select="run('engine', engineInput)">{{ t("library.bulk.set_engine") }}</BulkMenuItem>
          </template>
          <template v-else-if="subView === 'series'">
            <button role="menuitem" class="bulk-back" @click="subView = ''"><IconChevronLeft class="ui-action-icon" aria-hidden="true" />{{ t("common.button.back") }}</button>
            <label class="bulk-field">{{ t("library.bulk.series") }}
              <input v-model="seriesInput" list="bulk-series-suggestions" type="text" maxlength="80" :aria-label="t('library.bulk.series_name_leave_empty')" :placeholder="t('library.bulk.empty_no_series')" @keydown.enter.prevent="!unavailable(seriesReason) && run('series', seriesInput)" />
            </label>
            <datalist id="bulk-series-suggestions"><option v-for="name in seriesSuggestions ?? []" :key="name" :value="name" /></datalist>
            <BulkMenuItem class="bulk-submit" :reason="unavailable(seriesReason)" @select="run('series', seriesInput)">{{ seriesInput.trim() ? t("library.bulk.set_series") : t("library.bulk.remove_from_series") }}</BulkMenuItem>
          </template>
          <template v-else>
            <BulkMenuItem :reason="unavailable()" @select="enterSubView('add-tag')"><span>{{ t("library.bulk.menu_add_tag") }}</span><IconChevronRight class="ui-action-icon" aria-hidden="true" /></BulkMenuItem>
            <BulkMenuItem :reason="unavailable(!removableTags.length && t('library.bulk.no_selected_game_has_tags'))" @select="enterSubView('remove-tag')"><span>{{ t("library.bulk.menu_remove_tag") }}</span><IconChevronRight class="ui-action-icon" aria-hidden="true" /></BulkMenuItem>
            <BulkMenuItem :reason="unavailable()" @select="enterSubView('engine')"><span>{{ t("library.bulk.menu_set_engine") }}</span><IconChevronRight class="ui-action-icon" aria-hidden="true" /></BulkMenuItem>
            <BulkMenuItem :reason="unavailable(findLinksReason)" @select="run('find-links')">{{ t("library.bulk.find_or_change_sources") }}</BulkMenuItem>
            <BulkMenuItem :reason="unavailable()" @select="enterSubView('series')"><span>{{ t("library.bulk.menu_set_series") }}</span><IconChevronRight class="ui-action-icon" aria-hidden="true" /></BulkMenuItem>
          </template>
        </template>

        <!-- Maintenance -->
        <template v-else-if="openMenu === 'maintenance'">
          <BulkMenuItem :reason="unavailable(savesDisabledReason)" :title="savesDisabledReason || busy ? undefined : t('library.bulk.back_up_the_saves')" @select="run('backup-saves')">{{ t("library.bulk.back_up_saves") }}</BulkMenuItem>
          <BulkMenuItem v-if="!sitesOff.includes('f95')" :reason="unavailable(infoReason)" :title="infoReason || busy ? undefined : t('library.bulk.reads_each_selected_games_f95')" @select="run('refresh-info')">{{ t("library.bulk.refresh_f95_info") }}</BulkMenuItem>
          <BulkMenuItem :reason="unavailable(!installedCount && t('library.bulk.no_selected_game_is_installed'))" :title="!installedCount || busy ? undefined : t('library.bulk.move_the_folder_of_each')" @select="closeMenu(false); emit('action', 'move')">{{ t("library.bulk.move") }}</BulkMenuItem>
          <hr />
          <BulkMenuItem danger :reason="unavailable(!installedCount && t('library.bulk.no_selected_game_is_installed'))" :title="!installedCount || busy ? undefined : t('library.bulk.delete_the_files_of_each')" @select="closeMenu(false); emit('action', 'uninstall')">{{ t("library.bulk.uninstall") }}</BulkMenuItem>
        </template>
      </div>
    </div>

    <div v-if="!compact" class="bulk-remove-group">
      <button
        class="ui-action-btn bulk-btn px-2.5 py-1.5 rounded-lg text-xs font-semibold ui-hover-surface bulk-danger"
        :disabled="busy"
        :aria-describedby="removeHintId"
        @click="emit('action', 'remove')"
      >{{ t("library.bulk.remove_from_library") }}</button>
      <span :id="removeHintId" class="bulk-remove-note">{{ t("library.bulk.files_stay_on_disk") }}</span>
    </div>
  </div>
</template>

<style scoped>
.bulk-bar { position: sticky; bottom: 0; z-index: 40; background: var(--bg-surface); border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border-hover)); box-shadow: var(--shadow-modal); }
.bulk-bar--compact { padding: 0.5rem; }
.bulk-bar--compact .bulk-count { flex: 1; display: flex; flex-wrap: wrap; align-items: baseline; column-gap: 0.375rem; }
.bulk-bar--compact .bulk-hidden-note { font-size: 0.75rem; }
.bulk-count { margin-right: 0.25rem; color: var(--text-primary); font-variant-numeric: tabular-nums; }
.bulk-divider { width: 1px; height: 1.375rem; margin-inline: 0.125rem; background: var(--border); flex-shrink: 0; }
.bulk-hidden-note { font-weight: 500; color: var(--text-secondary); }
.bulk-btn { min-width: 2.25rem; min-height: 2.25rem; background: var(--quiet-button-bg, var(--bg-raised)); color: var(--text-primary); border: var(--button-border-width) solid var(--quiet-button-border, var(--border)); }
/* Disabled: flat, muted text and a dashed edge (DESIGN.md), never faded. */
.bulk-btn:disabled { background: var(--bg-raised); color: var(--text-muted); border-color: transparent; outline: 1px dashed var(--border-hover); outline-offset: -1px; cursor: not-allowed; }
.bulk-btn[aria-expanded="true"] { background: var(--quiet-button-hover-bg, var(--bg-overlay)); border-color: var(--button-hover-border, var(--border-hover)); color: var(--button-hover-text, var(--text-primary)); }
.bulk-danger { background: transparent; color: var(--danger-text); border-color: var(--danger-border); }
.bulk-danger:hover:not(:disabled) { background: var(--danger-bg); border-color: var(--danger-text); }
.bulk-remove-group { display: inline-flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; margin-left: auto; }
.bulk-remove-note, .bulk-note { color: var(--text-muted); font-size: 0.75rem; line-height: 1.3; }
.bulk-menu { position: relative; }
.bulk-menu-panel {
  position: fixed; z-index: 100;
  width: 15rem; max-width: calc(var(--app-vw) - 16px); max-height: min(calc(var(--app-vh) * 0.6), calc(var(--app-vh) - 16px)); overflow-y: auto;
  display: flex; flex-direction: column; gap: 2px; padding: 0.4rem;
  background: var(--bg-surface); color: var(--text-primary);
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border-hover)); border-radius: var(--radius-chip); box-shadow: var(--shadow-modal);
}
.bulk-menu-panel [role="menuitem"] {
  flex-shrink: 0; display: flex; align-items: center; justify-content: space-between; gap: 0.5rem;
  width: 100%; min-height: 2.25rem; padding: 0.45rem 0.5rem; border-radius: var(--radius-sm); text-align: left; font-size: 0.8125rem;
  background: transparent; color: inherit;
}
.bulk-menu-panel [role="menuitem"]:hover:not([aria-disabled="true"]) { background: var(--bg-raised); }
.bulk-menu-panel [role="menuitem"].bulk-item--danger { color: var(--danger-text); }
.bulk-menu-panel [role="menuitem"].bulk-item--danger:hover:not([aria-disabled="true"]) { background: var(--danger-bg); }
.bulk-menu-panel [role="menuitem"]:focus-visible, .bulk-btn:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.bulk-menu-panel .bulk-back { justify-content: flex-start; color: var(--text-secondary); }
.bulk-menu-panel .bulk-submit { justify-content: center; text-align: center; margin-top: 0.25rem; background: var(--brand); color: var(--on-brand); font-weight: 700; }
.bulk-menu-panel .bulk-submit:hover:not([aria-disabled="true"]) { background: var(--brand); filter: brightness(1.08); }
/* Unavailable: a quiet surface, so it does not read as the main action. */
.bulk-menu-panel .bulk-submit[aria-disabled="true"] { background: var(--bg-raised); color: var(--text-muted); }
.bulk-menu-panel hr { border: 0; border-top: 1px solid var(--border); margin: 4px 0; }
.bulk-field { display: flex; flex-direction: column; gap: 4px; font-size: 0.75rem; color: var(--text-muted); padding: 0.25rem 0.5rem; }
.bulk-field input, .bulk-field select {
  width: 100%; min-height: 2.25rem; background: var(--bg-inset); border: 1px solid var(--border); border-radius: var(--radius-sm);
  padding: 0.4rem 0.5rem; color: var(--text-primary); font-size: 0.8125rem;
}
.bulk-field input:focus-visible, .bulk-field select:focus-visible { outline: 2px solid var(--brand); outline-offset: 1px; }
@media (pointer: coarse) {
  .bulk-btn { min-width: 2.75rem; min-height: 2.75rem; }
  .bulk-menu-panel [role="menuitem"],
  .bulk-field input,
  .bulk-field select { min-height: 2.75rem; }
}
</style>

<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, useTemplateRef, watch } from "vue";
import { IconLoader2, IconPlus } from "@tabler/icons-vue";
import { lowerInEnglish, t, tCountPlain } from "../i18n";
import {
  api,
  type RpgmPluginAddAgainItem,
  type RpgmPluginEntry,
  type RpgmPluginsShelf,
  type RpgmPluginsState,
} from "../services/api";
import { confirmAction } from "../utils/confirm";
import {
  addAgainResultMessage,
  addAgainSummary,
  filterPlugins,
  issueLabel,
  issueText,
  pluginCounts,
  pluginRestoreState,
  pluginSwitchState,
  removeConfirmation,
  restoreConfirmation,
  switchConfirmation,
} from "../utils/rpgmPlugins";
import { notify, notifyError } from "../utils/toast";
import RpgmPluginAddDialog from "./RpgmPluginAddDialog.vue";
import TText from "./TText.vue";

const props = defineProps<{
  gameId: number;
  // True while the Tools tab shows; the card loads the list again each time.
  active: boolean;
  // Another tool of this tab runs: no plugin change may start.
  locked: boolean;
}>();

const emit = defineEmits<{ busy: [busy: boolean] }>();

const cardEl = useTemplateRef<HTMLElement>("cardEl");
const addPluginBtn = useTemplateRef<HTMLButtonElement>("addPluginBtn");

const state = ref<RpgmPluginsState | null>(null);
const loading = ref(false);
const loadError = ref("");
const writing = ref(false);
const writingIndex = ref<number | null>(null);
const search = ref("");
const addDialogOpen = ref(false);
let requestId = 0;
let loadedFor: number | null = null;

const load = async (gameId: number, keepVisible = false): Promise<void> => {
  const request = ++requestId;
  loading.value = true;
  loadError.value = "";
  if (!keepVisible) state.value = null;
  try {
    const result = await api.getRpgmPlugins(gameId);
    if (request !== requestId || props.gameId !== gameId) return;
    if (result.success === false) {
      state.value = null;
      loadError.value = result.error || t("tools.plugins.could_not_read_the_plugin");
      return;
    }
    state.value = result;
    loadedFor = gameId;
  } catch (error) {
    if (request !== requestId || props.gameId !== gameId) return;
    state.value = null;
    loadError.value = error instanceof Error ? error.message : String(error);
  } finally {
    if (request === requestId) loading.value = false;
  }
};

watch(
  () => [props.gameId, props.active] as const,
  ([gameId, active], previous) => {
    if (previous && previous[0] !== gameId) {
      // Another game: drop the old list and any late response for it.
      requestId++;
      state.value = null;
      loadError.value = "";
      loading.value = false;
      search.value = "";
      writing.value = false;
      writingIndex.value = null;
      addDialogOpen.value = false;
      loadedFor = null;
    }
    if (active) void load(gameId, loadedFor === gameId);
  },
  { immediate: true },
);

onBeforeUnmount(() => {
  requestId++;
  if (writing.value) emit("busy", false);
});

const blocked = computed(() => writing.value || props.locked);
const entries = computed<RpgmPluginEntry[]>(() => state.value?.entries ?? []);
const shown = computed(() => filterPlugins(entries.value, search.value));
const counts = computed(() => pluginCounts(entries.value));
const restore = computed(() => (state.value ? pluginRestoreState(state.value, blocked.value) : null));
const addAgain = computed<RpgmPluginAddAgainItem[]>(() => (state.value?.readable ? (state.value.add_again ?? []) : []));
const shelf = computed<RpgmPluginsShelf>(
  () => state.value?.shelf ?? { available: true, reason: "", plugins: [] },
);
const engineLabel = computed(() => {
  const engine = state.value?.engine;
  return engine === "mz" ? t("tools.plugins.rpgmaker_mz") : engine === "mv" ? t("tools.plugins.rpgmaker_mv") : t("tools.plugins.engine_not_known");
});

const focusInCard = async (preferredIndex?: number): Promise<void> => {
  await nextTick();
  const root = cardEl.value;
  if (!root) return;
  if (preferredIndex !== undefined) {
    const switches = [...root.querySelectorAll<HTMLInputElement>('ul.plugins-list input[type="checkbox"]:not([disabled])')];
    const target = switches[preferredIndex] ?? switches[preferredIndex - 1] ?? switches[switches.length - 1];
    if (target) {
      target.focus();
      return;
    }
  }
  if (addPluginBtn.value && !addPluginBtn.value.disabled) {
    addPluginBtn.value.focus();
    return;
  }
  const fallback = root.querySelector<HTMLElement>("button:not([disabled]), input:not([disabled])");
  fallback?.focus();
};

const write = async <T extends RpgmPluginsState>(
  gameId: number,
  index: number | null,
  call: () => Promise<T>,
): Promise<T | null> => {
  writing.value = true;
  writingIndex.value = index;
  emit("busy", true);
  try {
    const result = await call();
    if (props.gameId !== gameId) return null;
    if (result.success === false) {
      notifyError(result.error || t("tools.plugins.plugin_list_was_not_changed"));
      if (result.code === "stale") await load(gameId, true);
      return null;
    }
    state.value = result;
    return result;
  } catch (error) {
    if (props.gameId === gameId) notifyError(error instanceof Error ? error.message : String(error));
    return null;
  } finally {
    if (props.gameId === gameId) {
      writing.value = false;
      writingIndex.value = null;
      emit("busy", false);
    }
  }
};

// The click is always prevented, so the switch shows the stored state until
// the write returns. The switch keeps focus: it is never removed or natively
// disabled during its own write.
const toggle = async (entry: RpgmPluginEntry): Promise<void> => {
  const current = state.value;
  if (!current || blocked.value || !pluginSwitchState(entry, false).enabled) return;
  const gameId = props.gameId;
  const next = !entry.enabled;
  const confirm = switchConfirmation(current, entry, next);
  if (confirm && !(await confirmAction(confirm))) return;
  if (props.gameId !== gameId || blocked.value) return;
  await write(gameId, entry.index, () =>
    api.setRpgmPluginEnabled(gameId, entry.index, next, current.revision ?? ""),
  );
};

const restoreList = async (): Promise<void> => {
  const current = state.value;
  if (!current || blocked.value || !restore.value?.enabled) return;
  const gameId = props.gameId;
  const confirm = restoreConfirmation(current);
  if (confirm && !(await confirmAction(confirm))) return;
  if (props.gameId !== gameId || blocked.value) return;
  await write(gameId, null, () => api.restoreRpgmPlugins(gameId, current.revision ?? "", confirm !== null));
  if (props.gameId === gameId && state.value !== current && state.value?.backup?.state === "same") {
    notify(t("tools.plugins.plugin_list_was_restored"), "success");
  }
};

const removeEntry = async (entry: RpgmPluginEntry, rowPos: number): Promise<void> => {
  const current = state.value;
  if (!current || blocked.value || !entry.added) return;
  const gameId = props.gameId;
  const confirm = removeConfirmation(current, entry);
  if (!(await confirmAction(confirm))) return;
  if (props.gameId !== gameId || blocked.value) return;
  const result = await write(gameId, entry.index, () =>
    api.removeRpgmPlugin(gameId, entry.index, current.revision ?? ""),
  );
  if (result && props.gameId === gameId) {
    notify(t("tools.plugins.removed", { entry: entry.name }), "success");
    await focusInCard(rowPos);
  }
};

const runAddAgain = async (): Promise<void> => {
  const current = state.value;
  if (!current || blocked.value || !addAgain.value.length) return;
  const gameId = props.gameId;
  const result = await write(gameId, null, () =>
    api.addRpgmPluginsAgain(gameId, current.revision ?? ""),
  );
  if (!result || props.gameId !== gameId) return;
  const msg = addAgainResultMessage(result.results ?? []);
  if (msg.tone === "error") notifyError(msg.text);
  else notify(msg.text, msg.tone === "success" ? "success" : "info");
  await focusInCard();
};

const runDismiss = async (): Promise<void> => {
  const current = state.value;
  if (!current || blocked.value || !addAgain.value.length) return;
  const gameId = props.gameId;
  const result = await write(gameId, null, () => api.dismissRpgmPlugins(gameId));
  if (result && props.gameId === gameId) {
    await focusInCard();
  }
};

const openAddDialog = (): void => {
  if (blocked.value || !state.value?.readable) return;
  addDialogOpen.value = true;
};

const onPluginAdded = async (nextState: RpgmPluginsState): Promise<void> => {
  state.value = nextState;
  await focusInCard();
};

const onShelfChanged = (nextShelf: RpgmPluginsShelf): void => {
  if (!state.value) return;
  const presentShelf = new Set(nextShelf.plugins.map((p) => p.name.toLowerCase()));
  state.value = {
    ...state.value,
    shelf: nextShelf,
    add_again: (state.value.add_again ?? []).filter((item) => presentShelf.has(item.name.toLowerCase())),
  };
};

const switchLabel = (entry: RpgmPluginEntry): string =>
  entry.enabled
    ? t("tools.plugins.entry_on", { name: entry.name, number: entry.index + 1 })
    : t("tools.plugins.entry_off", { name: entry.name, number: entry.index + 1 });
</script>

<template>
  <section
    ref="cardEl"
    class="plugins-card space-y-3"
    aria-labelledby="tools-plugins-title"
    :aria-busy="loading || writing"
  >
    <div class="flex items-center justify-between gap-3 flex-wrap">
      <div class="flex items-center gap-3 flex-wrap">
        <span id="tools-plugins-title" class="text-sm font-medium" style="color: var(--text-primary)">{{ t("tools.plugins.plugins") }}</span>
        <span v-if="state?.readable && entries.length" class="text-xs" style="color: var(--text-secondary)">
          {{ t("tools.plugins.on_off", { on: counts.on, off: counts.off, engine_label: engineLabel }) }}
        </span>
      </div>
      <button
        v-if="state?.readable"
        ref="addPluginBtn"
        type="button"
        class="ui-card-btn inline-flex items-center gap-1.5"
        :disabled="blocked"
        @click="openAddDialog"
      >
        <IconPlus class="ui-action-icon" aria-hidden="true" />
        {{ t("tools.plugins.add_plugin") }}
      </button>
    </div>

    <p v-if="loading && !state" class="text-xs flex items-center gap-2" style="color: var(--text-secondary)" role="status">
      <IconLoader2 class="ui-action-icon animate-spin" />
      {{ t("tools.plugins.reading_the_plugin_list") }}
    </p>
    <div v-else-if="loadError" class="space-y-2">
      <p role="alert" class="text-xs" style="color: var(--danger-text)">{{ loadError }}</p>
      <button type="button" class="ui-card-btn" @click="load(gameId)">{{ t("common.button.try_again") }}</button>
    </div>

    <template v-else-if="state">
      <p v-if="!state.readable" role="status" class="text-xs" style="color: var(--warning-text)">
        <strong>{{ t("tools.plugins.read_only") }}</strong> {{ state.reason || t("tools.plugins.list_not_readable") }}
        {{ t("tools.plugins.changes_only_readable") }}
      </p>

      <p v-if="!shelf.available" role="status" class="text-xs" style="color: var(--warning-text)">
        <strong>{{ t("tools.plugins.plugin_shelf_unavailable") }}</strong> {{ shelf.reason || t("tools.plugins.shelf_file_not_readable") }}
        {{ t("tools.plugins.rest_still_works") }}
      </p>

      <div
        v-if="addAgain.length"
        class="plugins-offer flex items-center justify-between gap-3 flex-wrap"
        role="region"
        :aria-label="t('tools.plugins.add_plugins_again')"
        data-testid="plugins-add-again"
      >
        <p class="text-xs flex-1 min-w-0 break-words" style="color: var(--text-primary)">
          {{ addAgainSummary(addAgain) }}
        </p>
        <div class="flex items-center gap-2 shrink-0 flex-wrap">
          <button
            type="button"
            class="ui-card-btn ui-card-btn--primary"
            :disabled="blocked"
            @click="runAddAgain"
          >
            {{ t("tools.plugins.add_again") }}
          </button>
          <button
            type="button"
            class="ui-card-btn"
            :disabled="blocked"
            @click="runDismiss"
          >
            {{ t("tools.plugins.dismiss") }}
          </button>
        </div>
      </div>

      <div v-if="restore?.visible || restore?.reason" class="flex items-center gap-3 flex-wrap">
        <button
          v-if="restore?.visible"
          type="button"
          class="ui-card-btn"
          :class="{ 'ui-card-btn--danger': restore.confirm }"
          :aria-disabled="!restore.enabled"
          @click="restoreList"
        >
          {{ t("tools.plugins.restore_plugin_list") }}
        </button>
        <p v-if="restore?.visible" class="text-xs" style="color: var(--text-muted)">
          {{ restore.confirm ? t("tools.plugins.list_also_has_other_changes") : t("tools.plugins.puts_back_the_list") }}
        </p>
        <p v-if="restore?.reason" class="text-xs" style="color: var(--warning-text)">{{ restore.reason }}</p>
      </div>

      <template v-if="state.readable">
        <p v-if="!entries.length" class="text-xs" style="color: var(--text-muted)">{{ t("tools.plugins.this_game_has_no_plugins") }}</p>
        <template v-else>
          <input
            v-model="search"
            type="search"
            class="settings-input w-full"
            :placeholder="t('tools.plugins.search_plugins')"
            :aria-label="t('tools.plugins.search_plugins_by_name')"
          />
          <p v-if="!shown.length" role="status" class="text-xs" style="color: var(--text-muted)">
            {{ t("tools.plugins.no_plugin_matches", { trim: search.trim() }) }}
          </p>
          <ul v-else class="plugins-list" :aria-label="t('tools.plugins.plugins_in_load_order')">
            <li
              v-for="(entry, rowPos) in shown"
              :key="entry.index"
              class="plugins-row"
              :aria-busy="writingIndex === entry.index"
            >
              <label
                class="relative inline-flex items-center shrink-0"
                :class="pluginSwitchState(entry, blocked).enabled ? 'cursor-pointer' : 'cursor-not-allowed'"
                :title="pluginSwitchState(entry, false).reason || undefined"
              >
                <input
                  type="checkbox"
                  class="sr-only peer"
                  :checked="entry.enabled"
                  :aria-label="switchLabel(entry)"
                  :disabled="!pluginSwitchState(entry, false).enabled"
                  :aria-disabled="blocked ? 'true' : undefined"
                  @click.prevent="toggle(entry)"
                />
                <div class="ui-toggle" :class="{ 'plugins-toggle--blocked': blocked }"></div>
              </label>
              <div class="flex-1 min-w-0">
                <p class="text-sm flex items-center gap-2 min-w-0 flex-wrap" style="color: var(--text-primary)">
                  <span class="plugins-index" aria-hidden="true">{{ entry.index + 1 }}</span>
                  <span class="truncate font-mono" :title="entry.name">{{ entry.name }}</span>
                  <span
                    v-if="entry.added"
                    class="text-xs px-1.5 py-0.5 rounded-sm shrink-0"
                    style="background: var(--bg-overlay); color: var(--text-secondary)"
                  >
                    {{ t("tools.plugins.added") }}
                  </span>
                  <IconLoader2 v-if="writingIndex === entry.index" class="ui-action-icon animate-spin shrink-0" aria-hidden="true" />
                </p>
                <p v-if="entry.description" class="text-xs truncate" style="color: var(--text-muted)" :title="entry.description">
                  {{ entry.description }}
                </p>
                <p v-if="!entry.enabled && !entry.can_enable" class="text-xs" style="color: var(--text-muted)">
                  {{ t("tools.plugins.cannot_be_switched", { reason: lowerInEnglish(pluginSwitchState(entry, false).reason) }) }}
                </p>
                <p v-if="entry.needed_by.length" class="text-xs" style="color: var(--text-secondary)">
                  {{ tCountPlain("tools.plugins.needed_by_loaded_plugins", entry.needed_by.length) }}
                </p>
                <ul v-if="entry.issues.length" class="space-y-0.5 mt-0.5">
                  <li
                    v-for="(issue, i) in entry.issues"
                    :key="i"
                    class="detail-prose text-xs"
                    :style="{ color: issue.level === 'warning' ? 'var(--warning-text)' : 'var(--text-muted)' }"
                  >
                    <strong>{{ issueLabel(issue) }}:</strong> {{ issueText(issue) }}
                  </li>
                </ul>
              </div>
              <button
                v-if="entry.added"
                type="button"
                class="ui-card-btn shrink-0"
                :aria-label="t('tools.plugins.remove', { entry: entry.name })"
                :disabled="blocked"
                @click="removeEntry(entry, rowPos)"
              >
                {{ t("common.button.remove") }}
              </button>
            </li>
          </ul>
        </template>
      </template>

      <p class="text-xs" style="color: var(--text-muted)">
        <TText name="tools.plugins.backup_js_plugins_js_wlib"><template #code="{ text }"><code>{{ text }}</code></template></TText>
      </p>
    </template>

    <RpgmPluginAddDialog
      :open="addDialogOpen"
      :game-id="gameId"
      :revision="state?.revision ?? ''"
      :shelf="shelf"
      @close="addDialogOpen = false"
      @added="onPluginAdded"
      @shelf-changed="onShelfChanged"
      @stale="load(gameId, true)"
    />
  </section>
</template>

<style scoped>
.plugins-card {
  background: var(--bg-raised);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 1rem;
}

.plugins-offer {
  background: var(--bg-inset);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 0.65rem 0.75rem;
}

.plugins-list {
  max-height: 24rem;
  overflow-y: auto;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
}

.plugins-row {
  display: flex;
  align-items: flex-start;
  gap: 0.75rem;
  padding: 0.5rem 0.75rem;
}

.plugins-row + .plugins-row {
  border-top: 1px solid var(--border);
}

.plugins-index {
  min-width: 1.75rem;
  font-size: 0.75rem;
  color: var(--text-muted);
  font-variant-numeric: tabular-nums;
}

.plugins-toggle--blocked {
  opacity: 0.55;
}

code {
  font-family: var(--font-data);
  font-size: 0.75rem;
  color: var(--text-secondary);
}
</style>

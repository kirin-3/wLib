<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<script setup lang="ts">
import { computed, nextTick, ref, useTemplateRef, watch } from "vue";
import { IconGlass } from "@tabler/icons-vue";
import { formatFixed, t } from "../i18n";
import { api, type GameRecord, type RunnerInfo } from "../services/api";
import { wineApplicable } from "../utils/bulkActions";
import { useModalKeyboard } from "../utils/modalKeyboard";
import PathStatus from "./PathStatus.vue";

export interface WineChoice {
  prefix: { mode: "keep" | "folder" | "default"; path: string };
  runner: { mode: "keep" | "set" | "global"; path: string };
}

const isOpen = defineModel<boolean>({ required: true });
const props = defineProps<{ games: GameRecord[]; runningIds: ReadonlySet<number> }>();
const emit = defineEmits<{ (event: "apply", choice: WineChoice): void }>();

const dialog = useTemplateRef<HTMLElement>("dialog");
const prefixMode = ref<WineChoice["prefix"]["mode"]>("keep");
const prefixPath = ref("");
const runnerMode = ref<WineChoice["runner"]["mode"]>("keep");
const runnerPath = ref("");
const runners = ref<RunnerInfo[]>([]);
const loadingRunners = ref(false);

const close = () => { isOpen.value = false; };
useModalKeyboard(dialog, () => isOpen.value, close);

const applicableCount = computed(() => props.games.filter((game) => wineApplicable(game, props.runningIds)).length);
const trimmedPath = computed(() => prefixPath.value.trim());
const pathValid = computed(() => trimmedPath.value.startsWith("/"));
const reason = computed(() => {
  if (prefixMode.value === "keep" && runnerMode.value === "keep") return t("library.bulk_wine.choose_a_prefix");
  if (prefixMode.value === "folder" && !trimmedPath.value) return t("library.bulk_wine.enter_a_prefix_folder");
  if (prefixMode.value === "folder" && !pathValid.value) return t("library.bulk_wine.prefix_folder_must");
  if (runnerMode.value === "set" && !runnerPath.value) return t("library.bulk_wine.choose_a_runner");
  if (!applicableCount.value) return t("library.bulk_wine.no_selected_game_uses_wine");
  return "";
});

watch(() => isOpen.value, async (open) => {
  if (!open) return;
  prefixMode.value = "keep"; prefixPath.value = ""; runnerMode.value = "keep"; runnerPath.value = "";
  await nextTick();
  dialog.value?.focus();
  if (runners.value.length || loadingRunners.value) return;
  loadingRunners.value = true;
  try {
    const res = await api.getAvailableRunners();
    if (res?.success) runners.value = res.runners || [];
  } catch (error) { console.error("Failed to get runners", error); }
  finally { loadingRunners.value = false; }
});

const browse = async () => {
  try {
    const picked = await api.browseDirectory(prefixPath.value || "");
    if (picked) prefixPath.value = picked;
  } catch (error) { console.error("Failed to browse directory", error); }
};
const apply = () => {
  if (reason.value) return;
  emit("apply", { prefix: { mode: prefixMode.value, path: trimmedPath.value }, runner: { mode: runnerMode.value, path: runnerPath.value } });
  close();
};
</script>

<template>
  <Teleport to="body">
    <div v-if="isOpen" class="fixed inset-0 z-[150] flex items-center justify-center p-4">
      <div class="absolute inset-0 bg-black/85" @click="close"></div>
      <section ref="dialog" role="dialog" aria-modal="true" aria-labelledby="bulk-wine-title" tabindex="-1" class="bulk-wine w-full max-w-lg rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.9)] outline-none">
        <div class="px-6 pt-6 pb-4 overflow-y-auto min-h-0 space-y-5">
          <div class="flex gap-4">
            <span class="wine-icon" aria-hidden="true"><IconGlass class="w-5 h-5" /></span>
            <div class="min-w-0 pt-1">
              <h3 id="bulk-wine-title" class="ui-dialog-title" style="color: var(--text-primary)">{{ t("library.bulk_wine.set_wine_proton") }}</h3>
              <p class="mt-1 text-sm" style="color: var(--text-secondary)">{{ t("library.bulk_wine.of_selected_games_can_change", { applicable_count: formatFixed(applicableCount), number: formatFixed(games.length) }) }}</p>
            </div>
          </div>

          <fieldset class="space-y-2">
            <legend class="wine-label">{{ t("library.bulk_wine.wine_prefix") }}</legend>
            <label class="flex items-center gap-2 text-sm"><input v-model="prefixMode" type="radio" value="keep" /> {{ t("library.bulk_wine.leave_unchanged") }}</label>
            <label class="flex items-center gap-2 text-sm"><input v-model="prefixMode" type="radio" value="folder" /> {{ t("library.bulk_wine.use_this_folder") }}</label>
            <div v-if="prefixMode === 'folder'" class="pl-6 space-y-1">
              <div class="flex gap-2">
                <input v-model="prefixPath" type="text" :aria-label="t('library.bulk_wine.prefix_folder')" :placeholder="t('library.bulk_wine.home_user_games_shared_prefix')" class="wine-input flex-1 font-mono text-xs" />
                <button type="button" class="ui-action-btn wine-browse px-3 py-1.5 rounded-lg text-sm font-medium ui-hover-surface" @click="browse">{{ t("common.button.browse") }}</button>
              </div>
              <PathStatus :path="prefixPath" kind="dir" />
              <p class="text-xs" style="color: var(--text-muted)">{{ t("library.bulk_wine.games_sharing_a_prefix") }}</p>
            </div>
            <label class="flex items-center gap-2 text-sm"><input v-model="prefixMode" type="radio" value="default" /> {{ t("library.bulk_wine.use_the_default_prefix") }}</label>
          </fieldset>

          <fieldset class="space-y-2">
            <legend class="wine-label">{{ t("library.bulk_wine.runner") }}</legend>
            <label class="flex items-center gap-2 text-sm"><input v-model="runnerMode" type="radio" value="keep" /> {{ t("library.bulk_wine.leave_unchanged") }}</label>
            <label class="flex items-center gap-2 text-sm"><input v-model="runnerMode" type="radio" value="set" /> {{ t("library.bulk_wine.use_this_runner") }}</label>
            <div v-if="runnerMode === 'set'" class="pl-6">
              <select v-model="runnerPath" :aria-label="t('library.bulk_wine.runner')" class="wine-input w-full text-sm">
                <option value="">{{ loadingRunners ? t("library.bulk_wine.loading_runners") : t("library.bulk_wine.choose_a_runner") }}</option>
                <option v-for="runner in runners" :key="runner.path" :value="runner.path">{{ runner.name }}</option>
              </select>
            </div>
            <label class="flex items-center gap-2 text-sm"><input v-model="runnerMode" type="radio" value="global" /> {{ t("library.bulk_wine.use_the_global_runner") }}</label>
          </fieldset>
        </div>
        <div class="px-6 py-4 flex items-center justify-end gap-3" style="border-top: 1px solid var(--border); background: var(--bg-inset)">
          <span v-if="reason" class="mr-auto text-xs" style="color: var(--text-muted)">{{ reason }}</span>
          <button class="ui-cancel-btn px-5 py-2.5 rounded-lg text-sm" @click="close">{{ t("common.button.cancel") }}</button>
          <button class="ui-btn-solid px-6 py-2.5 rounded-lg text-sm font-bold" style="background: var(--brand); color: var(--on-brand); box-shadow: var(--shadow-brand)" :disabled="!!reason" :title="reason" @click="apply">{{ t("common.button.apply") }}</button>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.wine-label { display: block; margin-bottom: 0.375rem; font-size: 0.875rem; font-weight: 500; color: var(--text-secondary); }
.wine-input { background: var(--bg-raised); border: 1px solid var(--border); border-radius: var(--radius-lg); padding: 0.5rem 0.75rem; color: var(--text-primary); }
.wine-input:focus-visible, .wine-browse:focus-visible, input[type="radio"]:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.wine-browse { color: var(--text-primary); border: var(--button-border-width) solid var(--quiet-button-border, var(--border)); }
.wine-icon { display: inline-flex; align-items: center; justify-content: center; width: 2.5rem; height: 2.5rem; flex-shrink: 0; border-radius: var(--radius-full); background: var(--brand-glow); color: var(--brand); }
.bulk-wine { background: var(--bg-surface); border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border)); box-shadow: var(--shadow-modal); }
</style>

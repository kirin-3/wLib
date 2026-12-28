<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- The preview shown before a mod is added: where its files go, the counts,
     "Made for", and the "Add mod" and "Add and turn on" buttons. With
     `recipe`, the preview of an install recipe: one block per piece and a
     checkbox per launch option, and "Apply recipe". -->
<script setup lang="ts">
import { computed, nextTick, onMounted, ref, useTemplateRef } from "vue";
import { IconAlertTriangle, IconPuzzle } from "@tabler/icons-vue";
import { formatFixed, t } from "../i18n";
import {
  api,
  type GameModInspectResult,
  type GameModPreview,
  type RecipeLaunchOption,
  type RecipePreviewPiece,
} from "../services/api";
import { previewCounts, targetLabel, targetText } from "../utils/gameMods";
import { launchOptionText, launchOptionTicked, launchOptionUsable } from "../utils/recipes";
import { useModalKeyboard } from "../utils/modalKeyboard";
import { formatBytes } from "../utils/gameFiles";
import TText from "./TText.vue";

export interface RecipePreviewData {
  name: string;
  pieces: RecipePreviewPiece[];
  launch: RecipeLaunchOption[];
}

const props = defineProps<{
  gameId: number;
  targetId?: number | undefined;
  /** One mod; leave out with `recipe`. */
  result?: GameModInspectResult | undefined;
  /** The staged pieces and launch options of an install recipe. */
  recipe?: RecipePreviewData | undefined;
  /** "Made for" from a mod download; else the game's version from the result. */
  madeFor?: string | undefined;
  /** The add runs: the buttons wait. */
  adding: boolean;
  error: string;
}>();

const emit = defineEmits<{
  cancel: [];
  add: [options: { root: string; target: string; name: string; made_for: string; enable: boolean }];
  apply: [launch: { run_japanese_locale?: boolean; launch_target?: boolean }];
}>();

const dialog = useTemplateRef<HTMLElement>("dialog");
const nameInput = useTemplateRef<HTMLInputElement>("nameInput");
const name = ref(props.result?.name ?? "");
const madeFor = ref(props.madeFor ?? props.result?.made_for ?? "");
const preview = ref<GameModPreview | null>(props.result?.preview ?? null);
const root = ref(preview.value?.root ?? props.result?.candidates?.[0]?.root ?? "");
const target = ref(preview.value?.target ?? props.result?.candidates?.[0]?.target ?? "");
const changingTarget = ref(false);
const loading = ref(false);
const previewError = ref("");
const notDropIn = computed(() => Boolean(props.result?.not_drop_in));
const askRoot = computed(() => !props.result?.clear && !notDropIn.value);
const modFolders = computed(() => props.result?.mod_folders ?? [""]);
const gameFolders = computed(() => props.result?.game_folders ?? [""]);
const launchTicked = ref<Record<string, boolean>>(
  Object.fromEntries((props.recipe?.launch ?? []).map((option) => [option.key, launchOptionTicked(option)])),
);
const canAdd = computed(
  () => !notDropIn.value && !props.adding && !loading.value && Boolean(preview.value?.files) && Boolean(name.value.trim()),
);

let requestId = 0;
const recount = async () => {
  if (!props.result?.staged_id) return;
  const request = ++requestId;
  loading.value = true;
  previewError.value = "";
  try {
    const result = await api.getModPreview(props.gameId, props.result?.staged_id, { root: root.value, target: target.value }, props.targetId);
    if (request !== requestId) return;
    if (result.success === false || !result.preview) {
      previewError.value = result.error || t("tools.mods.could_not_count_the_mods");
      preview.value = null;
    } else {
      preview.value = result.preview;
    }
  } catch (error) {
    if (request === requestId) previewError.value = String(error);
  } finally {
    if (request === requestId) loading.value = false;
  }
};

const cancel = () => {
  if (!props.adding) emit("cancel");
};
useModalKeyboard(dialog, () => true, cancel);
onMounted(async () => {
  await nextTick();
  if (props.recipe) {
    dialog.value?.focus();
    return;
  }
  nameInput.value?.focus();
  if (askRoot.value && !preview.value) void recount();
});

const add = (enable: boolean) => {
  if (!canAdd.value) return;
  emit("add", { root: root.value, target: target.value, name: name.value.trim(), made_for: madeFor.value.trim(), enable });
};
const folderLabel = (folder: string) => folder || t("tools.mods.whole_mod");
const applyRecipe = () => {
  if (props.adding || !props.recipe) return;
  const launch: { run_japanese_locale?: boolean; launch_target?: boolean } = {};
  for (const option of props.recipe.launch) {
    if (launchTicked.value[option.key] && launchOptionUsable(option)) launch[option.key] = true;
  }
  emit("apply", launch);
};
</script>

<template>
  <Teleport to="body">
    <div class="fixed inset-0 z-[150] flex items-center justify-center p-4">
      <div class="absolute inset-0 bg-black/85" @click="cancel"></div>
      <section
        ref="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="mod-preview-title"
        tabindex="-1"
        class="mod-preview w-full max-w-lg rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.9)] outline-none"
        data-controller-scroll
      >
        <div class="px-6 pt-6 pb-5 overflow-y-auto min-h-0 space-y-4">
          <h3 id="mod-preview-title" class="ui-dialog-title flex items-center gap-2" style="color: var(--text-primary)">
            <IconPuzzle class="w-5 h-5" aria-hidden="true" />
            {{ recipe ? t("tools.mods.apply_recipe") : t("tools.mods.add_mod") }}
          </h3>

          <template v-if="recipe">
            <p class="text-sm" style="color: var(--text-secondary)">
              {{ t("tools.mods.pieces_are_added_as_mods", { recipe: recipe.name }) }}
            </p>
            <ol class="space-y-2" :aria-label="t('tools.mods.recipe_pieces')" data-testid="recipe-preview-pieces">
              <li v-for="piece in recipe.pieces" :key="piece.name + piece.file_name" class="mod-counts rounded-lg p-3 text-sm space-y-0.5">
                <p class="font-medium" style="color: var(--text-primary)">{{ piece.name }}</p>
                <p class="text-xs" style="color: var(--text-muted)">{{ piece.file_name }} · {{ targetText(piece.target) }}</p>
                <p v-for="line in previewCounts(piece)" :key="line" style="color: var(--text-primary)">{{ line }}</p>
                <p style="color: var(--text-muted)">{{ formatBytes(piece.size) }}</p>
                <p v-if="piece.case_duplicates.length || piece.compiled_warnings.length" class="mod-warning rounded-sm p-2 text-xs mt-1">
                  {{ [
                    piece.case_duplicates.length ? t("tools.mods.files_differ_only_in_letter", { number: formatFixed(piece.case_duplicates.length) }) : "",
                    piece.compiled_warnings.length ? t("tools.mods.compiled_ren_py_files", { number: formatFixed(piece.compiled_warnings.length) }) : "",
                  ].filter(Boolean).join(" ") }}
                </p>
              </li>
            </ol>
            <fieldset v-if="recipe.launch.length" class="space-y-1.5" data-testid="recipe-launch-options">
              <legend class="text-xs font-medium mb-1" style="color: var(--text-secondary)">{{ t("tools.mods.launch_options_from_the_recipe") }}</legend>
              <label
                v-for="option in recipe.launch"
                :key="option.key"
                class="flex items-start gap-2 text-sm"
                :class="launchOptionUsable(option) ? 'cursor-pointer' : 'ui-choice-disabled'"
                style="color: var(--text-primary)"
              >
                <input
                  v-model="launchTicked[option.key]"
                  type="checkbox"
                  class="mt-1"
                  :disabled="!launchOptionUsable(option)"
                  :data-testid="`recipe-launch-${option.key}`"
                />
                <span>{{ launchOptionText(option) }}</span>
              </label>
            </fieldset>
          </template>

          <div v-else-if="notDropIn" class="mod-warning rounded-lg p-3 text-sm flex gap-2" role="alert">
            <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
            <span>{{ t("tools.mods.this_looks_like_an_installer") }}</span>
          </div>

          <template v-else>
            <div class="space-y-1">
              <label for="mod-preview-name" class="block text-xs font-medium" style="color: var(--text-secondary)">{{ t("tools.mods.name") }}</label>
              <input id="mod-preview-name" ref="nameInput" v-model="name" class="settings-input w-full" maxlength="200" />
            </div>
            <div class="space-y-1">
              <label for="mod-preview-made-for" class="block text-xs font-medium" style="color: var(--text-secondary)">{{ t("tools.mods.made_for_game_version") }}</label>
              <input id="mod-preview-made-for" v-model="madeFor" class="settings-input w-full" maxlength="60" :placeholder="t('tools.mods.version')" />
            </div>

            <div v-if="askRoot" class="space-y-1">
              <p class="text-sm" style="color: var(--text-primary)">{{ t("tools.mods.wlib_could_not_tell_which") }}</p>
              <label for="mod-preview-root" class="block text-xs font-medium" style="color: var(--text-secondary)">{{ t("tools.mods.mod_folder") }}</label>
              <select id="mod-preview-root" v-model="root" class="settings-input w-full" data-controller-select @change="recount">
                <option v-for="folder in modFolders" :key="folder" :value="folder">{{ folderLabel(folder) }}</option>
              </select>
            </div>
            <p v-else class="text-xs" style="color: var(--text-muted)">
              <TText name="tools.mods.mod_folder_is" :values="{ folder: folderLabel(root) }"><template #folder="{ text }"><span class="font-mono">{{ text }}</span></template></TText>
            </p>

            <div class="space-y-1">
              <div class="flex items-center justify-between gap-2">
                <p class="text-sm" style="color: var(--text-primary)">
                  <TText v-if="target" name="tools.mods.files_go_into" :values="{ folder: target }"><template #folder="{ text }"><span class="font-mono">{{ text }}</span></template></TText>
                  <template v-else>{{ t("tools.mods.files_go_into_game_folder") }}</template>
                </p>
                <button v-if="!changingTarget" type="button" class="ui-card-btn ui-card-btn--link !text-xs" @click="changingTarget = true">{{ t("tools.mods.change") }}</button>
              </div>
              <template v-if="changingTarget || askRoot">
                <label for="mod-preview-target" class="block text-xs font-medium" style="color: var(--text-secondary)">{{ t("tools.mods.target_folder_in_the_game") }}</label>
                <select id="mod-preview-target" v-model="target" class="settings-input w-full" data-controller-select @change="recount">
                  <option v-for="folder in gameFolders" :key="folder" :value="folder">{{ targetLabel(folder) }}</option>
                </select>
              </template>
            </div>

            <div class="mod-counts rounded-lg p-3 text-sm space-y-0.5" aria-live="polite">
              <p v-if="loading" style="color: var(--text-muted)">{{ t("tools.mods.counting_files") }}</p>
              <p v-else-if="previewError" class="save-status-error" role="alert">{{ previewError }}</p>
              <template v-else-if="preview">
                <p v-for="line in previewCounts(preview)" :key="line" style="color: var(--text-primary)">{{ line }}</p>
                <p style="color: var(--text-muted)">{{ formatBytes(preview.size) }}</p>
              </template>
              <p v-else style="color: var(--text-muted)">{{ t("tools.mods.choose_the_mod_folder") }}</p>
            </div>

            <div v-if="preview?.case_duplicates.length" class="mod-warning rounded-lg p-3 text-xs space-y-1" role="note">
              <p>{{ t("tools.mods.some_files_in_the_mod") }}</p>
              <ul class="font-mono ml-4 break-all"><li v-for="path in preview.case_duplicates.slice(0, 20)" :key="path">{{ path }}</li></ul>
            </div>
            <div v-if="preview?.compiled_warnings.length" class="mod-warning rounded-lg p-3 text-xs space-y-1" role="note">
              <p>{{ t("tools.mods.mod_gives_compiled_ren_py") }}</p>
              <ul class="font-mono ml-4 break-all"><li v-for="path in preview.compiled_warnings.slice(0, 20)" :key="path">{{ path }}</li></ul>
            </div>
          </template>
          <p v-if="error" class="save-status-error" role="alert">{{ error }}</p>
        </div>
        <div class="px-6 py-4 flex flex-wrap justify-end gap-3" style="border-top: 1px solid var(--border); background: var(--bg-inset)">
          <button type="button" class="ui-card-btn" :disabled="adding" @click="cancel">{{ t("common.button.cancel") }}</button>
          <button
            v-if="recipe"
            type="button"
            class="ui-card-btn ui-card-btn--primary"
            :disabled="adding"
            data-controller-primary
            data-testid="recipe-apply"
            @click="applyRecipe"
          >
            {{ adding ? t("tools.mods.applying") : t("tools.mods.apply_recipe") }}
          </button>
          <template v-else-if="!notDropIn">
            <button type="button" class="ui-card-btn" :disabled="!canAdd" @click="add(false)">{{ t("tools.mods.add_mod") }}</button>
            <button type="button" class="ui-card-btn ui-card-btn--primary" :disabled="!canAdd" data-controller-primary @click="add(true)">
              {{ adding ? t("tools.mods.adding") : t("tools.mods.add_and_turn") }}
            </button>
          </template>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.mod-preview {
  background: var(--bg-surface);
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border));
  box-shadow: var(--shadow-modal);
}
.mod-counts {
  background: var(--bg-raised);
  border: 1px solid var(--border);
}
.mod-warning {
  background: var(--warning-bg);
  border: 1px solid var(--warning-border);
  color: var(--warning-text);
}
</style>

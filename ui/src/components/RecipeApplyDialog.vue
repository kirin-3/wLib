<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- Step 1 of applying an install recipe: the check result (source, version,
     required game files) and one row per piece with the file wLib found or
     the user picks. "Check again" after an update shows the same checks and
     offers to turn the mods on again. -->
<script setup lang="ts">
import { computed, nextTick, onMounted, ref, useTemplateRef } from "vue";
import { IconAlertTriangle, IconCheck, IconExternalLink, IconFileZip, IconFolder, IconListCheck, IconX } from "@tabler/icons-vue";
import { t } from "../i18n";
import { api, type GameModJobResult, type InstallRecipe, type RecipeCheckPiece } from "../services/api";
import { useModalKeyboard } from "../utils/modalKeyboard";
import { allPiecesChosen, chosenFiles, fileName, isCheckPiece, pieceFileText, requirementText } from "../utils/recipes";
import { errorReason } from "../utils/toast";

const props = defineProps<{
  recipe: InstallRecipe;
  check: GameModJobResult;
  /** "apply" picks the files; "recheck" offers to turn the recipe's mods on again. */
  mode: "apply" | "recheck";
  /** A recipe job runs: the buttons wait. */
  busy: boolean;
  error: string;
}>();

const emit = defineEmits<{
  cancel: [];
  preview: [files: string[], acceptWarnings: boolean];
  restore: [];
}>();

const dialog = useTemplateRef<HTMLElement>("dialog");
const picked = ref<Record<number, string>>({});
const accepted = ref(false);
const pickError = ref("");

const pieces = computed<RecipeCheckPiece[]>(() => (props.check.pieces ?? []).filter(isCheckPiece));
const warnings = computed(() => props.check.warnings ?? []);
const requires = computed(() => props.check.requires ?? []);
const blocked = computed(() => Boolean(props.check.blocked));
const files = computed(() => chosenFiles(pieces.value, picked.value));
const canContinue = computed(
  () => !props.busy && !blocked.value && (!warnings.value.length || accepted.value) && allPiecesChosen(files.value),
);
const canRestore = computed(() => !props.busy && !blocked.value);

const pick = async (index: number, kind: "file" | "folder") => {
  pickError.value = "";
  try {
    const path = kind === "file" ? await api.browseArchiveFile("") : await api.browseDirectory("");
    if (path) picked.value = { ...picked.value, [index]: path };
  } catch (error) {
    pickError.value = errorReason(error);
  }
};

const openPage = (url: string) => {
  void api.openInBrowser(url).catch(() => null);
};

const cancel = () => {
  if (!props.busy) emit("cancel");
};
useModalKeyboard(dialog, () => true, cancel);
onMounted(async () => {
  await nextTick();
  dialog.value?.focus();
});
</script>

<template>
  <Teleport to="body">
    <div class="fixed inset-0 z-[150] flex items-center justify-center p-4">
      <div class="absolute inset-0 bg-black/85" @click="cancel"></div>
      <section
        ref="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="recipe-apply-title"
        tabindex="-1"
        class="recipe-dialog w-full max-w-xl rounded-2xl relative overflow-hidden flex flex-col max-h-[calc(var(--app-vh)*0.9)] outline-none"
        data-testid="recipe-apply-dialog"
        data-controller-scroll
      >
        <div class="px-6 pt-6 pb-5 overflow-y-auto min-h-0 space-y-4">
          <h3 id="recipe-apply-title" class="ui-dialog-title flex items-center gap-2" style="color: var(--text-primary)">
            <IconListCheck class="w-5 h-5" aria-hidden="true" />
            {{ mode === "recheck" ? t("tools.recipes.check_recipe_again") : t("tools.recipes.apply_recipe") }}
          </h3>
          <p class="text-sm" style="color: var(--text-secondary)">{{ recipe.name }}</p>
          <p v-if="recipe.notes" class="text-xs whitespace-pre-line" style="color: var(--text-muted)">{{ recipe.notes }}</p>

          <div v-if="warnings.length" class="recipe-warning rounded-lg p-3 text-sm space-y-2" role="alert" data-testid="recipe-warnings">
            <p v-for="warning in warnings" :key="warning" class="flex gap-2">
              <IconAlertTriangle class="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
              <span>{{ warning }}</span>
            </p>
            <label v-if="mode === 'apply'" class="flex items-center gap-2 text-xs cursor-pointer">
              <input v-model="accepted" type="checkbox" data-testid="recipe-accept-warnings" />
              {{ t("tools.recipes.apply_it_anyway") }}
            </label>
          </div>

          <div v-if="requires.length" class="space-y-1">
            <p class="text-xs font-medium" style="color: var(--text-secondary)">{{ t("tools.recipes.game_files_the_recipe_needs") }}</p>
            <ul class="space-y-0.5 text-xs font-mono break-all" data-testid="recipe-requires">
              <li
                v-for="item in requires"
                :key="item.path"
                class="flex gap-1.5 items-start"
                :class="item.status === 'ok' ? 'recipe-ok' : 'recipe-bad'"
              >
                <IconCheck v-if="item.status === 'ok'" class="w-3.5 h-3.5 shrink-0 mt-px" aria-hidden="true" />
                <IconX v-else class="w-3.5 h-3.5 shrink-0 mt-px" aria-hidden="true" />
                <span>{{ requirementText(item) }}</span>
              </li>
            </ul>
          </div>
          <p v-if="blocked" class="save-status-error" role="alert" data-testid="recipe-blocked">
            {{ t("tools.recipes.game_folder_does") }}
          </p>

          <ol v-if="mode === 'apply'" class="space-y-2" :aria-label="t('tools.recipes.recipe_pieces')">
            <li
              v-for="(piece, index) in pieces"
              :key="piece.index"
              class="recipe-piece rounded-lg p-3 space-y-1.5"
              :data-testid="`recipe-piece-${index}`"
            >
              <div class="flex items-start justify-between gap-2">
                <div class="min-w-0">
                  <p class="text-sm font-medium" style="color: var(--text-primary)">{{ piece.name }}</p>
                  <p class="text-xs" style="color: var(--text-muted)">{{ pieceFileText(piece) }}</p>
                </div>
                <button
                  v-if="piece.page"
                  type="button"
                  class="ui-card-btn ui-card-btn--link !text-xs shrink-0"
                  @click="openPage(piece.page)"
                >
                  <IconExternalLink class="ui-action-icon" />
                  {{ t("tools.recipes.open_page") }}
                </button>
              </div>
              <p v-if="files[index]" class="text-xs flex items-center gap-1.5 recipe-ok" :data-testid="`recipe-piece-file-${index}`">
                <IconCheck class="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                <span class="break-all">{{ picked[index] ? t("tools.recipes.chosen") : t("tools.recipes.found") }}: {{ fileName(files[index] ?? "") }}</span>
              </p>
              <p v-else class="text-xs" style="color: var(--text-secondary)" :data-testid="`recipe-piece-missing-${index}`">
                {{ t("tools.recipes.not_found_in_the_downloads") }}
              </p>
              <div class="flex flex-wrap gap-2">
                <button type="button" class="ui-card-btn !text-xs" :disabled="busy" :data-testid="`recipe-piece-pick-${index}`" @click="pick(index, 'file')">
                  <IconFileZip class="ui-action-icon" />
                  {{ t("tools.recipes.choose_file") }}
                </button>
                <button type="button" class="ui-card-btn !text-xs" :disabled="busy" @click="pick(index, 'folder')">
                  <IconFolder class="ui-action-icon" />
                  {{ t("tools.recipes.choose_folder") }}
                </button>
              </div>
            </li>
          </ol>

          <p v-if="pickError" class="save-status-error" role="alert">{{ pickError }}</p>
          <p v-if="error" class="save-status-error" role="alert" data-testid="recipe-apply-error">{{ error }}</p>
          <p v-if="busy" class="text-xs" role="status" style="color: var(--text-secondary)">{{ t("tools.recipes.reading_the_recipe_files") }}</p>
        </div>
        <div class="px-6 py-4 flex flex-wrap justify-end gap-3" style="border-top: 1px solid var(--border); background: var(--bg-inset)">
          <button type="button" class="ui-card-btn" :disabled="busy" @click="cancel">{{ t("common.button.cancel") }}</button>
          <button
            v-if="mode === 'apply'"
            type="button"
            class="ui-card-btn ui-card-btn--primary"
            :disabled="!canContinue"
            data-controller-primary
            data-testid="recipe-continue"
            @click="emit('preview', files, accepted)"
          >
            {{ t("common.button.continue") }}
          </button>
          <button
            v-else
            type="button"
            class="ui-card-btn ui-card-btn--primary"
            :disabled="!canRestore"
            data-controller-primary
            data-testid="recipe-restore"
            @click="emit('restore')"
          >
            {{ t("tools.recipes.turn_the_mods_on_again") }}
          </button>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.recipe-dialog {
  background: var(--bg-surface);
  border: var(--popup-border-width, 1px) solid var(--popup-border, var(--border));
  box-shadow: var(--shadow-modal);
}
.recipe-piece {
  background: var(--bg-raised);
  border: 1px solid var(--border);
}
.recipe-warning {
  background: var(--warning-bg);
  border: 1px solid var(--warning-border);
  color: var(--warning-text);
}
.recipe-ok {
  color: var(--success-text);
}
.recipe-bad {
  color: var(--danger-text);
}
</style>

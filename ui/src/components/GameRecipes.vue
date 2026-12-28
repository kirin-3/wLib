<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- The Recipes section of the Mods tab: stored install recipes with Apply,
     Export, Delete and (after a game update) Check again, plus Import and
     Make a recipe. Checks, previews and applies run as the game's mod job;
     GameModsTab polls it and calls back here with the result. -->
<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { IconDownload, IconFileImport, IconListCheck, IconPlus, IconRefresh, IconTrash } from "@tabler/icons-vue";
import { t, tCountPlain } from "../i18n";
import { api, type ApiBasicResponse, type GameMod, type GameModJobResult, type InstallRecipe } from "../services/api";
import { confirmAction } from "../utils/confirm";
import { appliedRecipeIds, isPreviewPiece, needsCheckAgain, recipeSummary, sortRecipes, unhashedNote } from "../utils/recipes";
import { errorReason, notify } from "../utils/toast";
import ModPreviewDialog, { type RecipePreviewData } from "./ModPreviewDialog.vue";
import RecipeApplyDialog from "./RecipeApplyDialog.vue";
import RecipeMakeDialog from "./RecipeMakeDialog.vue";

export type RecipeJobRunner = (
  call: () => Promise<ApiBasicResponse>,
  onDone: (result: GameModJobResult) => void,
) => Promise<string>;

const props = defineProps<{
  gameId: number;
  targetId?: number | undefined;
  mods: GameMod[];
  restoreSet: string[];
  /** A mod or recipe job runs for this game. */
  running: boolean;
  /** Starts a recipe job; resolves "" when it started, else the reason. */
  runJob: RecipeJobRunner;
}>();

const emit = defineEmits<{
  /** "Turn the mods on again" after "Check again". */
  restore: [];
}>();

const recipes = ref<InstallRecipe[]>([]);
const listError = ref("");
const checkFor = ref<{ recipe: InstallRecipe; check: GameModJobResult; mode: "apply" | "recheck" } | null>(null);
const previewFor = ref<{ recipe: InstallRecipe; data: RecipePreviewData } | null>(null);
const dialogError = ref("");
const makeOpen = ref(false);
const makeSaving = ref(false);
const makeError = ref("");

const applied = computed(() => appliedRecipeIds(props.mods));
const sorted = computed(() => sortRecipes(recipes.value, applied.value));

const load = async () => {
  try {
    const result = await api.listRecipes();
    if (result.success === false) listError.value = result.error || t("tools.recipes.could_not_load_the_recipes");
    else recipes.value = result.recipes ?? [];
  } catch (error) {
    listError.value = errorReason(error);
  }
};
watch(() => props.gameId, () => {
  checkFor.value = null;
  previewFor.value = null;
  void load();
}, { immediate: true });

const check = async (recipe: InstallRecipe, mode: "apply" | "recheck") => {
  listError.value = "";
  dialogError.value = "";
  const failed = await props.runJob(
    () => api.checkRecipe(props.gameId, recipe.id, props.targetId),
    (result) => {
      if (result.success === false) listError.value = result.error || t("tools.recipes.could_not_check_the_recipe");
      else checkFor.value = { recipe, check: result, mode };
    },
  );
  if (failed) listError.value = failed;
};

const preview = async (files: string[], acceptWarnings: boolean) => {
  const current = checkFor.value;
  if (!current) return;
  dialogError.value = "";
  const failed = await props.runJob(
    () => api.applyRecipe(props.gameId, current.recipe.id, { step: "preview", files, accept_warnings: acceptWarnings }, props.targetId),
    (result) => {
      if (result.success === false) {
        dialogError.value = result.error || t("tools.recipes.could_not_read_the_recipe");
        if (result.requires && checkFor.value) {
          checkFor.value = { ...checkFor.value, check: { ...checkFor.value.check, requires: result.requires, blocked: true } };
        }
        return;
      }
      checkFor.value = null;
      previewFor.value = {
        recipe: current.recipe,
        data: {
          name: current.recipe.name,
          pieces: (result.pieces ?? []).filter(isPreviewPiece),
          launch: result.launch ?? [],
        },
      };
    },
  );
  if (failed) dialogError.value = failed;
};

const applyRecipe = async (launch: { run_japanese_locale?: boolean; launch_target?: boolean }) => {
  const current = previewFor.value;
  if (!current) return;
  dialogError.value = "";
  const failed = await props.runJob(
    () => api.applyRecipe(props.gameId, current.recipe.id, { step: "apply", launch }, props.targetId),
    (result) => {
      previewFor.value = null;
      if (result.success === false) {
        listError.value = t("tools.recipes.not_applied", { reason: result.error || t("tools.recipes.mod_change_failed") });
        return;
      }
      const count = result.mod_ids?.length ?? 0;
      notify(tCountPlain("tools.recipes.mods_were_added_and_turned", count), "success", current.recipe.name);
    },
  );
  if (failed) dialogError.value = failed;
};

const cancelPreview = () => {
  const current = previewFor.value;
  previewFor.value = null;
  dialogError.value = "";
  if (current) void api.applyRecipe(props.gameId, current.recipe.id, { step: "cancel" }, props.targetId).catch(() => null);
};

const restore = () => {
  checkFor.value = null;
  emit("restore");
};

const importRecipe = async () => {
  listError.value = "";
  try {
    const path = await api.browseRecipeFile("");
    if (!path) return;
    let result = await api.importRecipeFile(path);
    if (result.success === false && result.error_code === "recipe_exists") {
      const replace = await confirmAction({
        title: t("tools.recipes.import_recipe.title"),
        message: t("tools.recipes.same_id", {
          old: result.existing_name ?? t("tools.recipes.a_recipe"), new: result.name ?? t("tools.recipes.this_recipe"),
        }),
        confirmLabel: t("common.button.replace"),
      });
      if (!replace) return;
      result = await api.importRecipeFile(path, true);
    }
    if (result.success === false) {
      listError.value = result.error || t("tools.recipes.could_not_import_the_recipe");
      return;
    }
    notify(t("tools.recipes.was_imported", { name: result.recipe?.name }), "success");
    await load();
  } catch (error) {
    listError.value = errorReason(error);
  }
};

const exportRecipe = async (recipe: InstallRecipe) => {
  listError.value = "";
  try {
    const folder = await api.browseDirectory("");
    if (!folder) return;
    const result = await api.exportRecipeFile(recipe.id, folder);
    if (result.success === false) listError.value = result.error || t("tools.recipes.could_not_export_the_recipe");
    else notify(t("tools.recipes.saved", { folder: result.path ?? folder }), "success", recipe.name);
  } catch (error) {
    listError.value = errorReason(error);
  }
};

const deleteRecipe = async (recipe: InstallRecipe) => {
  const confirmed = await confirmAction({
    title: t("tools.recipes.delete_recipe.title"),
    message: t("tools.recipes.delete_recipe.message", { recipe: recipe.name }),
    confirmLabel: t("common.button.delete"),
    danger: true,
  });
  if (!confirmed) return;
  const result = await api.deleteRecipe(recipe.id).catch((error: unknown) => ({ success: false, error: errorReason(error) }));
  if (result.success === false) listError.value = result.error || t("tools.recipes.could_not_delete_the_recipe");
  await load();
};

const makeRecipe = async (options: { mod_ids: string[]; name: string; notes: string; require_replaced: boolean }) => {
  makeSaving.value = true;
  makeError.value = "";
  try {
    const result = await api.makeRecipeFromMods(props.gameId, options, props.targetId);
    if (result.success === false) {
      makeError.value = result.error || t("tools.recipes.could_not_make_the_recipe");
      return;
    }
    makeOpen.value = false;
    const note = unhashedNote(result.unhashed ?? []);
    notify(note || t("tools.recipes.export_it_to_share"), note ? "info" : "success", t("tools.recipes.recipe_was_made", { name: result.recipe?.name ?? options.name }));
    await load();
  } catch (error) {
    makeError.value = errorReason(error);
  } finally {
    makeSaving.value = false;
  }
};
</script>

<template>
  <section class="space-y-2" aria-labelledby="recipes-heading" data-testid="recipes-section">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h3 id="recipes-heading" class="detail-group-heading !mb-0">{{ t("tools.recipes.recipes") }}</h3>
      <div class="flex flex-wrap gap-2">
        <button type="button" class="ui-card-btn !text-xs" :disabled="running" data-testid="recipe-import" @click="importRecipe">
          <IconFileImport class="ui-action-icon" />
          {{ t("tools.recipes.import_recipe") }}
        </button>
        <button
          type="button"
          class="ui-card-btn !text-xs"
          :disabled="running || !mods.length"
          :aria-describedby="mods.length ? undefined : 'recipe-make-hint'"
          data-testid="recipe-make"
          @click="makeError = ''; makeOpen = true"
        >
          <IconPlus class="ui-action-icon" />
          {{ t("tools.recipes.make_a_recipe") }}
        </button>
      </div>
    </div>
    <p class="text-xs" style="color: var(--text-muted)">
      {{ t("tools.recipes.recipe_lists_mod_files") }}
    </p>
    <p v-if="!mods.length" id="recipe-make-hint" class="text-xs" style="color: var(--text-muted)" data-testid="recipe-make-hint">
      {{ t("tools.recipes.to_make_a_recipe_add") }}
    </p>
    <p v-if="listError" class="save-status-error" role="alert" data-testid="recipe-error">{{ listError }}</p>
    <p v-if="!sorted.length" class="text-sm" style="color: var(--text-muted)">{{ t("tools.recipes.no_recipes_yet") }}</p>
    <ul v-else class="space-y-2">
      <li
        v-for="recipe in sorted"
        :key="recipe.id"
        class="recipe-row rounded-lg p-3 flex flex-wrap items-center justify-between gap-2"
        :data-testid="`recipe-row-${recipe.id}`"
      >
        <div class="min-w-0">
          <p class="text-sm font-medium flex items-center gap-1.5" style="color: var(--text-primary)">
            <IconListCheck class="w-4 h-4 shrink-0" aria-hidden="true" />
            <span class="truncate">{{ recipe.name }}</span>
          </p>
          <p class="text-xs" style="color: var(--text-muted)">
            {{ recipeSummary(recipe) }}<template v-if="recipe.game.title"> · {{ recipe.game.title }}</template><template v-if="applied.has(recipe.id)">{{ " " }}{{ t("tools.recipes.applied_here") }}</template>
          </p>
        </div>
        <div class="flex flex-wrap gap-1.5">
          <button
            v-if="needsCheckAgain(recipe.id, mods, restoreSet)"
            type="button"
            class="ui-card-btn ui-card-btn--primary !text-xs"
            :disabled="running"
            data-testid="recipe-check-again"
            @click="check(recipe, 'recheck')"
          >
            <IconRefresh class="ui-action-icon" />
            {{ t("tools.recipes.check_again") }}
          </button>
          <button type="button" class="ui-card-btn !text-xs" :disabled="running" data-testid="recipe-apply-start" @click="check(recipe, 'apply')">
            {{ t("common.button.apply") }}
          </button>
          <button type="button" class="ui-card-btn !text-xs" :disabled="running" :aria-label="t('tools.recipes.export', { recipe: recipe.name })" @click="exportRecipe(recipe)">
            <IconDownload class="ui-action-icon" />
            {{ t("common.button.export") }}
          </button>
          <button
            type="button"
            class="ui-card-btn ui-card-btn--danger !text-xs"
            :disabled="running"
            :aria-label="t('tools.recipes.delete', { recipe: recipe.name })"
            data-testid="recipe-delete"
            @click="deleteRecipe(recipe)"
          >
            <IconTrash class="ui-action-icon" />
          </button>
        </div>
      </li>
    </ul>

    <RecipeApplyDialog
      v-if="checkFor"
      :recipe="checkFor.recipe"
      :check="checkFor.check"
      :mode="checkFor.mode"
      :busy="running"
      :error="dialogError"
      @cancel="checkFor = null; dialogError = ''"
      @preview="preview"
      @restore="restore"
    />
    <ModPreviewDialog
      v-if="previewFor"
      :game-id="gameId"
      :recipe="previewFor.data"
      :adding="running"
      :error="dialogError"
      @cancel="cancelPreview"
      @apply="applyRecipe"
    />
    <RecipeMakeDialog
      v-if="makeOpen"
      :mods="mods"
      :saving="makeSaving"
      :error="makeError"
      @cancel="makeOpen = false"
      @make="makeRecipe"
    />
  </section>
</template>

<style scoped>
/* 36px targets in the detail dialog (44px on coarse pointers and in TV mode, from --detail-target). */
.ui-card-btn {
  min-height: var(--detail-target, 2.25rem);
}
.recipe-row {
  background: var(--bg-raised);
  border: 1px solid var(--border);
}
</style>

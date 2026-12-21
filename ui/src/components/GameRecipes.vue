<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<!-- The Recipes section of the Mods tab: stored install recipes with Apply,
     Export, Delete and (after a game update) Check again, plus Import and
     Make a recipe. Checks, previews and applies run as the game's mod job;
     GameModsTab polls it and calls back here with the result. -->
<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { IconDownload, IconFileImport, IconListCheck, IconPlus, IconRefresh, IconTrash } from "@tabler/icons-vue";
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
    if (result.success === false) listError.value = result.error || "Could not load the recipes.";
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
      if (result.success === false) listError.value = result.error || "Could not check the recipe.";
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
        dialogError.value = result.error || "Could not read the recipe files.";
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
        listError.value = `The recipe was not applied: ${result.error || "the mod change failed."} The game is as before.`;
        return;
      }
      const count = result.mod_ids?.length ?? 0;
      notify(`${count === 1 ? "1 mod was" : `${count} mods were`} added and turned on.`, "success", current.recipe.name);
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
        title: "Replace recipe?",
        message: `"${result.existing_name ?? "A recipe"}" has the same ID as "${result.name ?? "this recipe"}". Replace it with the file you chose?`,
        confirmLabel: "Replace",
      });
      if (!replace) return;
      result = await api.importRecipeFile(path, true);
    }
    if (result.success === false) {
      listError.value = result.error || "Could not import the recipe.";
      return;
    }
    notify(`Recipe "${result.recipe?.name ?? ""}" was imported.`, "success");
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
    if (result.success === false) listError.value = result.error || "Could not export the recipe.";
    else notify(`Saved to ${result.path ?? folder}`, "success", recipe.name);
  } catch (error) {
    listError.value = errorReason(error);
  }
};

const deleteRecipe = async (recipe: InstallRecipe) => {
  const confirmed = await confirmAction({
    title: "Delete recipe?",
    message: `"${recipe.name}" is deleted from wLib. Mods it added stay in their games.`,
    confirmLabel: "Delete",
    danger: true,
  });
  if (!confirmed) return;
  const result = await api.deleteRecipe(recipe.id).catch((error: unknown) => ({ success: false, error: errorReason(error) }));
  if (result.success === false) listError.value = result.error || "Could not delete the recipe.";
  await load();
};

const makeRecipe = async (options: { mod_ids: string[]; name: string; notes: string; require_replaced: boolean }) => {
  makeSaving.value = true;
  makeError.value = "";
  try {
    const result = await api.makeRecipeFromMods(props.gameId, options, props.targetId);
    if (result.success === false) {
      makeError.value = result.error || "Could not make the recipe.";
      return;
    }
    makeOpen.value = false;
    const note = unhashedNote(result.unhashed ?? []);
    notify(note || "Export it to share it.", note ? "info" : "success", `Recipe "${result.recipe?.name ?? options.name}" was made`);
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
      <h3 id="recipes-heading" class="detail-group-heading !mb-0">Recipes</h3>
      <div class="flex flex-wrap gap-2">
        <button type="button" class="ui-card-btn !text-xs" :disabled="running" data-testid="recipe-import" @click="importRecipe">
          <IconFileImport class="ui-action-icon" />
          Import recipe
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
          Make a recipe
        </button>
      </div>
    </div>
    <p class="text-xs" style="color: var(--text-muted)">
      A recipe lists mod files and where they go. Apply one to add its mods in one step.
    </p>
    <p v-if="!mods.length" id="recipe-make-hint" class="text-xs" style="color: var(--text-muted)" data-testid="recipe-make-hint">
      To make a recipe, add a mod first: a recipe is made from this game's mods.
    </p>
    <p v-if="listError" class="save-status-error" role="alert" data-testid="recipe-error">{{ listError }}</p>
    <p v-if="!sorted.length" class="text-sm" style="color: var(--text-muted)">No recipes yet.</p>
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
            {{ recipeSummary(recipe) }}<template v-if="recipe.game.title"> · {{ recipe.game.title }}</template><template v-if="applied.has(recipe.id)"> · applied here</template>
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
            Check again
          </button>
          <button type="button" class="ui-card-btn !text-xs" :disabled="running" data-testid="recipe-apply-start" @click="check(recipe, 'apply')">
            Apply
          </button>
          <button type="button" class="ui-card-btn !text-xs" :disabled="running" :aria-label="`Export ${recipe.name}`" @click="exportRecipe(recipe)">
            <IconDownload class="ui-action-icon" />
            Export
          </button>
          <button
            type="button"
            class="ui-card-btn ui-card-btn--danger !text-xs"
            :disabled="running"
            :aria-label="`Delete ${recipe.name}`"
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

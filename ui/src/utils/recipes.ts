// SPDX-License-Identifier: GPL-3.0-or-later
// Logic for install recipes in the Mods tab (components/GameRecipes.vue,
// components/RecipeApplyDialog.vue, components/ModPreviewDialog.vue).
import { t, tCountPlain } from "../i18n/index.ts";
import type {
  GameMod,
  InstallRecipe,
  RecipeCheckPiece,
  RecipeLaunchOption,
  RecipePreviewPiece,
  RecipeRequirementResult,
} from "../services/api";
import { formatBytes } from "./gameFiles.ts";

/** IDs of recipes that added mods to this game. */
export function appliedRecipeIds(mods: Pick<GameMod, "recipe">[]): Set<string> {
  const ids = new Set<string>();
  for (const mod of mods) if (mod.recipe?.id) ids.add(mod.recipe.id);
  return ids;
}

/** Recipes that added mods to this game first, then by name. */
export function sortRecipes(recipes: InstallRecipe[], applied: Set<string>): InstallRecipe[] {
  return [...recipes].sort((a, b) => {
    const order = Number(applied.has(b.id)) - Number(applied.has(a.id));
    return order || a.name.localeCompare(b.name, undefined, { sensitivity: "base" });
  });
}

/**
 * "Check again" shows for a recipe when a game update turned off or marked
 * a mod it added.
 */
export function needsCheckAgain(
  recipeId: string,
  mods: Pick<GameMod, "id" | "recipe" | "note">[],
  restoreSet: string[],
): boolean {
  return mods.some((mod) => mod.recipe?.id === recipeId && (restoreSet.includes(mod.id) || mod.note !== null));
}

/** "2 pieces · for 1.0, 1.0.1" */
export function recipeSummary(recipe: Pick<InstallRecipe, "pieces" | "game">): string {
  const pieces = recipe.pieces.length;
  const versions = recipe.game.versions.join(t("common.list_separator"));
  return versions ? tCountPlain("tools.recipes.pieces_for", pieces, { versions })
    : tCountPlain("tools.recipes.pieces", pieces);
}

export function requirementText(item: RecipeRequirementResult): string {
  if (item.status === "missing") return t("tools.recipes.file_missing", { path: item.path });
  if (item.status === "different") return t("tools.recipes.file_different", { path: item.path });
  return t("tools.recipes.file_ok", { path: item.path });
}

export function pieceFileText(piece: Pick<RecipeCheckPiece, "file_name" | "size">): string {
  return piece.size === null || piece.size === undefined ? piece.file_name : `${piece.file_name} (${formatBytes(piece.size)})`;
}

export function isCheckPiece(piece: RecipeCheckPiece | RecipePreviewPiece): piece is RecipeCheckPiece {
  return "status" in piece && "index" in piece;
}

export function isPreviewPiece(piece: RecipeCheckPiece | RecipePreviewPiece): piece is RecipePreviewPiece {
  return "files" in piece && "replaced" in piece;
}

/** The file shown for a piece: the picked one, else the found one. */
export function chosenFiles(pieces: Pick<RecipeCheckPiece, "path">[], picked: Record<number, string>): string[] {
  return pieces.map((piece, index) => picked[index] || piece.path);
}

export function allPiecesChosen(files: string[]): boolean {
  return files.length > 0 && files.every((path) => path.trim() !== "");
}

export function launchOptionText(option: RecipeLaunchOption): string {
  if (option.key === "run_japanese_locale") {
    return option.value ? t("tools.recipes.with_locale") : t("tools.recipes.without_locale");
  }
  const path = option.value;
  if (!option.exists) return t("tools.recipes.executable_missing", { path });
  const folder = option.value.split("/").slice(0, -1).join("/");
  return folder ? t("tools.recipes.executable_other_folder", { path, folder })
    : t("tools.recipes.executable", { path });
}

/** Launch options a user can tick; a missing executable cannot be. */
export function launchOptionUsable(option: RecipeLaunchOption): boolean {
  return option.key !== "launch_target" || option.exists;
}

/** Ticked at first. An executable in a subfolder hides the recipe's mods from the
 *  Mods tab, which follows the executable's folder, so the user has to choose it. */
export function launchOptionTicked(option: RecipeLaunchOption): boolean {
  return launchOptionUsable(option) && (option.key !== "launch_target" || !option.value.includes("/"));
}

export function fileName(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).pop() ?? path;
}

/** The note after "Make a recipe" when some mods have no recorded file hash. */
export function unhashedNote(names: string[]): string {
  if (!names.length) return "";
  return tCountPlain("tools.recipes.no_hash",
    names.length, { names: names.join(t("common.list_separator")) });
}

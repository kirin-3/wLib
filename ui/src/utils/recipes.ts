// SPDX-License-Identifier: GPL-3.0-or-later
// Logic for install recipes in the Mods tab (components/GameRecipes.vue,
// components/RecipeApplyDialog.vue, components/ModPreviewDialog.vue).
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
  const count = recipe.pieces.length === 1 ? "1 piece" : `${recipe.pieces.length} pieces`;
  const versions = recipe.game.versions.length ? ` · for ${recipe.game.versions.join(", ")}` : "";
  return `${count}${versions}`;
}

export function requirementText(item: RecipeRequirementResult): string {
  if (item.status === "missing") return `${item.path}: not in the game folder`;
  if (item.status === "different") return `${item.path}: different from the recipe's file`;
  return `${item.path}: OK`;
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
    return option.value ? "Run with the Japanese locale" : "Run without the Japanese locale";
  }
  const text = `Default executable: ${option.value}`;
  if (!option.exists) return `${text} (not in the game folder, so it is not changed)`;
  const folder = option.value.split("/").slice(0, -1).join("/");
  return folder ? `${text} (the Mods tab then shows the mods of ${folder}, and no longer these)` : text;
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
  const list = names.join(", ");
  return names.length === 1
    ? `${list} was added before wLib recorded file hashes, so the recipe cannot check its file.`
    : `${list} were added before wLib recorded file hashes, so the recipe cannot check their files.`;
}

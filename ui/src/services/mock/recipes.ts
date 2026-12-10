// SPDX-License-Identifier: GPL-3.0-or-later
// Browser-preview mocks for install recipes (core/api_mixins/recipes.py).
// Recipe checks, previews and applies run as the game's mod job
// (./gameMods.ts), as in the app.
//
// localStorage switches:
// - "wlib-mock-recipes" = "demo": one stored recipe with two pieces.
// - "wlib-mock-recipe-check" = "found" (default: the first piece is found in
//   Downloads, the second is not), "all" (both found) or "blocked" (a
//   required game file is different).
// - "wlib-mock-browse-recipe": the path "Import recipe" picks ("bad" in it
//   gives an invalid recipe).
// A picked file whose path has "wrong" in it has another SHA-256.
import type {
  ApiBasicResponse,
  GameModJobResult,
  GameRecord,
  InstallRecipe,
  RecipeCheckPiece,
  RecipeImportResponse,
  RecipeLaunchOption,
  RecipePreviewPiece,
} from "../api";
import type { MockGameMods, MockMod, MockModGame } from "./gameMods";

const DEMO_ID = "6f1c8d2e-1b2c-4d5e-8f90-123456789abc";
const HASH_A = "3f6c0a3f2c7a1b9e4d5c6b7a8f9e0d1c2b3a4f5e6d7c8b9a0f1e2d3c4b5a6978";
const HASH_B = "9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a0b9c8d7e6f5a4b3c2d1e0f9a8b";

const readSwitch = (key: string): string => {
  try {
    return localStorage.getItem(key) ?? "";
  } catch {
    return "";
  }
};

const demoRecipe = (): InstallRecipe => ({
  kind: "wlib-recipe",
  format: 1,
  id: DEMO_ID,
  name: "English translation + uncensor",
  notes: "Translation from the first post, uncensor patch from page 12.",
  game: { title: "", sources: ["f95:1"], versions: ["0.5"] },
  requires: [{ path: "www/data/System.json", sha256: HASH_A }],
  pieces: [
    {
      name: "English translation",
      file: { name: "Game_EN_v0.5.zip", size: 48_200_000, sha256: HASH_A },
      page: "https://f95zone.to/threads/1/",
      has_password: false,
      root: "Game_EN/www",
      target: "www",
    },
    {
      name: "Uncensor patch",
      file: { name: "Uncensor-patch.7z", size: 18_400_000, sha256: HASH_B },
      page: "https://f95zone.to/threads/1/page-12",
      has_password: true,
      root: "",
      target: "",
    },
  ],
  launch: { run_japanese_locale: false },
});

let store: InstallRecipe[] | null = null;
const recipes = (): InstallRecipe[] => {
  store ??= readSwitch("wlib-mock-recipes") === "demo" ? [demoRecipe()] : [];
  return store;
};

const byId = (id: unknown): InstallRecipe | undefined => recipes().find((recipe) => recipe.id === id);
const notFound = { success: false, error_code: "recipe_not_found", error: "The recipe was not found." };

/** Recipe calls that do not belong to a game. */
export function respondMockRecipes(method: string, args: unknown[]): unknown {
  switch (method) {
    case "list_recipes":
      return { success: true, recipes: [...recipes()].sort((a, b) => a.name.localeCompare(b.name)) };
    case "browse_recipe_file":
      return readSwitch("wlib-mock-browse-recipe") || "/home/user/Downloads/English translation + uncensor.wlib-recipe.json";
    case "import_recipe_file": {
      const path = String(args[0] ?? "");
      if (!path) return { success: false, error: "Choose a recipe file." };
      if (/bad/i.test(path)) {
        return { success: false, error_code: "invalid_recipe", error: "This file is not a wLib install recipe." };
      }
      const recipe = demoRecipe();
      const existing = byId(recipe.id);
      if (existing && args[1] !== true) {
        const response: RecipeImportResponse = {
          success: false,
          error_code: "recipe_exists",
          error: `A recipe with this ID is already here: "${existing.name}".`,
          existing_name: existing.name,
          name: recipe.name,
        };
        return response;
      }
      store = [...recipes().filter((item) => item.id !== recipe.id), recipe];
      return { success: true, recipe };
    }
    case "export_recipe_file": {
      const recipe = byId(args[0]);
      if (!recipe) return notFound;
      const folder = String(args[1] ?? "");
      if (!folder) return { success: false, error: "Choose a folder." };
      return { success: true, path: `${folder.replace(/[\\/]+$/, "")}/${recipe.name.replace(/[<>:"/\\|?*]/g, "")}.wlib-recipe.json` };
    }
    case "delete_recipe": {
      if (!byId(args[0])) return notFound;
      store = recipes().filter((recipe) => recipe.id !== args[0]);
      return { success: true };
    }
    default:
      return undefined;
  }
}

interface Staged {
  recipeId: string;
}
const staged = new Map<number, Staged>();

const versionWarning = (recipe: InstallRecipe, version: string): string[] =>
  recipe.game.versions.length && !recipe.game.versions.includes(version)
    ? [`This recipe was made for version ${recipe.game.versions.join(", ")}; the game is at ${version || "an unknown version"}.`]
    : [];

const checkResult = (recipe: InstallRecipe, game: GameRecord): GameModJobResult => {
  const mode = readSwitch("wlib-mock-recipe-check") || "found";
  const requires = recipe.requires.map((item) => ({
    path: item.path,
    status: mode === "blocked" ? ("different" as const) : ("ok" as const),
  }));
  const pieces: RecipeCheckPiece[] = recipe.pieces.map((piece, index) => {
    const found = mode === "all" || index === 0;
    return {
      index,
      name: piece.name,
      file_name: piece.file.name,
      size: piece.file.size ?? null,
      sha256: piece.file.sha256 ?? "",
      page: piece.page,
      target: piece.target,
      path: found ? `/home/user/Downloads/${piece.file.name}` : "",
      status: found ? "found" : "missing",
    };
  });
  const warnings = versionWarning(recipe, game.version ?? "");
  return {
    success: true,
    recipe_id: recipe.id,
    source_match: true,
    version_match: warnings.length === 0,
    warnings,
    requires,
    blocked: requires.some((item) => item.status !== "ok"),
    pieces,
  };
};

const launchOptions = (recipe: InstallRecipe): RecipeLaunchOption[] => {
  const options: RecipeLaunchOption[] = [];
  if (recipe.launch.run_japanese_locale !== undefined) {
    options.push({ key: "run_japanese_locale", value: recipe.launch.run_japanese_locale });
  }
  if (recipe.launch.launch_target) {
    options.push({ key: "launch_target", value: recipe.launch.launch_target, exists: true });
  }
  return options;
};

/** Recipe calls that run as the game's mod job. */
export function respondMockRecipeJob(
  mods: MockGameMods,
  method: string,
  args: unknown[],
  game: GameRecord,
  entry: MockModGame,
  running: string | null,
): ApiBasicResponse | undefined {
  if (method === "make_recipe_from_mods") {
    const options = (args[1] ?? {}) as { mod_ids?: string[]; name?: string; notes?: string; require_replaced?: boolean };
    const chosen = entry.mods.filter((mod) => options.mod_ids?.includes(mod.id));
    if (!chosen.length) return { success: false, error: "Choose the mods for the recipe." };
    if (!options.name?.trim()) return { success: false, error: "Enter a name for the recipe." };
    const hashed = (mod: MockMod) => mod.hasHash ?? /\.(zip|7z|rar)$/i.test(mod.source);
    const recipe: InstallRecipe = {
      kind: "wlib-recipe",
      format: 1,
      id: crypto.randomUUID(),
      name: options.name.trim(),
      notes: options.notes?.trim() ?? "",
      game: { title: game.title, sources: ["f95:1"], versions: game.version ? [game.version] : [] },
      requires: options.require_replaced ? [{ path: "www/js/plugins.js", sha256: HASH_A }] : [],
      pieces: chosen.map((mod) => ({
        name: mod.name,
        file: hashed(mod) ? { name: mod.source, size: mod.size, sha256: HASH_B } : { name: mod.source },
        page: "",
        has_password: false,
        root: "",
        target: mod.target,
      })),
      launch: {},
    };
    store = [...recipes(), recipe];
    return { success: true, recipe, unhashed: chosen.filter((mod) => !hashed(mod)).map((mod) => mod.name) } as ApiBasicResponse;
  }

  const recipe = byId(args[1]);
  const choices = (args[2] ?? {}) as { step?: string; files?: string[]; accept_warnings?: boolean; launch?: Record<string, boolean> };
  if (method === "apply_recipe" && choices.step === "cancel") {
    staged.delete(game.id);
    return { success: true };
  }
  if (!recipe) return notFound;

  if (method === "check_recipe") {
    return mods.start(game.id, "recipe_check", () => checkResult(recipe, game), null);
  }
  if (choices.step === "preview") {
    const files = choices.files ?? [];
    if (files.length !== recipe.pieces.length || files.some((path) => !path)) {
      return { success: false, error: "Choose a file for every piece of the recipe." };
    }
    return mods.start(game.id, "recipe_stage", () => {
      const checked = checkResult(recipe, game);
      if (checked.blocked) {
        return {
          success: false,
          error_code: "recipe_blocked",
          error: "Files the recipe needs are missing or different in the game folder.",
          requires: checked.requires ?? [],
        };
      }
      if (checked.warnings?.length && choices.accept_warnings !== true) {
        return { success: false, error_code: "recipe_warnings", error: checked.warnings.join(" ") };
      }
      const wrong = files.findIndex((path) => /wrong/i.test(path));
      if (wrong >= 0) {
        const piece = recipe.pieces[wrong];
        return {
          success: false,
          error: `${piece?.name ?? "A piece"}: The file is not the one the recipe names (SHA-256 ${HASH_A} ≠ ${piece?.file.sha256 ?? HASH_B}).`,
        };
      }
      staged.set(game.id, { recipeId: recipe.id });
      const pieces: RecipePreviewPiece[] = recipe.pieces.map((piece, index) => ({
        name: piece.name,
        file_name: piece.file.name,
        root: piece.root,
        target: piece.target,
        files: 12 + index * 30,
        new: 9 + index * 28,
        replaced: 3 - index,
        shared: 0,
        shared_with: [],
        case_duplicates: [],
        compiled_warnings: [],
        size: piece.file.size ?? 0,
      }));
      return { success: true, recipe_id: recipe.id, pieces, launch: launchOptions(recipe) };
    }, running);
  }
  if (choices.step === "apply") {
    if (staged.get(game.id)?.recipeId !== recipe.id) {
      return { success: false, error: "This recipe preview is not valid any more. Apply the recipe again." };
    }
    return mods.start(game.id, "recipe_apply", () => {
      staged.delete(game.id);
      const added: string[] = [];
      for (const piece of recipe.pieces) {
        const id = Math.random().toString(16).slice(2, 14).padEnd(12, "0");
        added.push(id);
        entry.mods.push({
          id,
          name: piece.name,
          enabled: true,
          made_for: game.version ?? "",
          source: piece.file.name,
          target: piece.target,
          files: [`${piece.target ? "" : "www/"}img/pictures/${id}.png`],
          size: piece.file.size ?? 0,
          added_at: new Date().toISOString().slice(0, 19),
          note: null,
          hasHash: Boolean(piece.file.sha256),
          recipe: { id: recipe.id, name: recipe.name },
        });
      }
      const saved = Object.entries(choices.launch ?? {}).filter(([, ticked]) => ticked).map(([key]) => key).sort();
      return { success: true, mod_ids: added, launch_saved: saved, mods: mods.payload(entry) };
    }, running);
  }
  return { success: false, error: "Unknown recipe step." };
}

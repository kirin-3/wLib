import test from "node:test";
import assert from "node:assert/strict";
import type { GameMod, InstallRecipe, RecipeCheckPiece, RecipePreviewPiece } from "../services/api";
import {
  allPiecesChosen,
  appliedRecipeIds,
  chosenFiles,
  fileName,
  isCheckPiece,
  isPreviewPiece,
  launchOptionText,
  launchOptionTicked,
  launchOptionUsable,
  needsCheckAgain,
  pieceFileText,
  recipeSummary,
  requirementText,
  sortRecipes,
  unhashedNote,
} from "./recipes.ts";

const recipe = (id: string, name: string, pieces = 1, versions: string[] = []): InstallRecipe => ({
  kind: "wlib-recipe",
  format: 1,
  id,
  name,
  notes: "",
  game: { title: "", sources: [], versions },
  requires: [],
  pieces: Array.from({ length: pieces }, (_, index) => ({
    name: `Piece ${index}`,
    file: { name: `p${index}.zip` },
    page: "",
    has_password: false,
    root: "",
    target: "",
  })),
  launch: {},
});

const mod = (id: string, recipeId: string | null, note: GameMod["note"] = null): Pick<GameMod, "id" | "recipe" | "note"> => ({
  id,
  recipe: recipeId ? { id: recipeId, name: "R" } : null,
  note,
});

test("applied recipes come first, then by name", () => {
  const applied = appliedRecipeIds([mod("m1", "b"), mod("m2", null), mod("m3", "b")]);
  assert.deepEqual([...applied], ["b"]);
  const sorted = sortRecipes([recipe("c", "zeta"), recipe("a", "Alpha"), recipe("b", "middle")], applied);
  assert.deepEqual(sorted.map((r) => r.id), ["b", "a", "c"]);
});

test("check again shows only after an update touched a recipe mod", () => {
  const note = { from_version: "1.0", to_version: "1.1", changed: [] };
  assert.equal(needsCheckAgain("r", [mod("m1", "r")], []), false);
  assert.equal(needsCheckAgain("r", [mod("m1", "r")], ["m1"]), true);
  assert.equal(needsCheckAgain("r", [mod("m1", "r", note)], []), true);
  assert.equal(needsCheckAgain("r", [mod("m1", "other", note)], ["m1"]), false);
});

test("summary, requirement and file texts", () => {
  assert.equal(recipeSummary(recipe("a", "A", 1)), "1 piece");
  assert.equal(recipeSummary(recipe("a", "A", 2, ["1.0", "1.0.1"])), "2 pieces · for 1.0, 1.0.1");
  assert.equal(requirementText({ path: "www/a.json", status: "missing" }), "www/a.json: not in the game folder");
  assert.equal(requirementText({ path: "www/a.json", status: "different" }), "www/a.json: different from the recipe's file");
  assert.equal(requirementText({ path: "www/a.json", status: "ok" }), "www/a.json: OK");
  assert.equal(pieceFileText({ file_name: "a.zip", size: null }), "a.zip");
  assert.match(pieceFileText({ file_name: "a.zip", size: 2048 }), /^a\.zip \(.+\)$/);
  assert.equal(fileName("/home/u/Downloads/a.zip"), "a.zip");
  assert.equal(fileName("C:\\Users\\u\\a.zip"), "a.zip");
});

test("piece kinds are told apart", () => {
  const check: RecipeCheckPiece = { index: 0, name: "A", file_name: "a.zip", size: 1, sha256: "", page: "", target: "", path: "", status: "missing" };
  const preview: RecipePreviewPiece = {
    name: "A", file_name: "a.zip", root: "", target: "", files: 1, new: 1, replaced: 0, shared: 0,
    shared_with: [], case_duplicates: [], compiled_warnings: [], size: 1,
  };
  assert.equal(isCheckPiece(check), true);
  assert.equal(isPreviewPiece(check), false);
  assert.equal(isPreviewPiece(preview), true);
  assert.equal(isCheckPiece(preview), false);
});

test("picked files win over found files and every piece needs one", () => {
  const files = chosenFiles([{ path: "/dl/a.zip" }, { path: "" }], { 1: "/x/b.zip" });
  assert.deepEqual(files, ["/dl/a.zip", "/x/b.zip"]);
  assert.equal(allPiecesChosen(files), true);
  assert.equal(allPiecesChosen(chosenFiles([{ path: "" }], {})), false);
  assert.equal(allPiecesChosen([]), false);
});

test("launch options", () => {
  assert.equal(launchOptionText({ key: "run_japanese_locale", value: true }), "Run with the Japanese locale");
  assert.equal(launchOptionText({ key: "run_japanese_locale", value: false }), "Run without the Japanese locale");
  assert.equal(launchOptionText({ key: "launch_target", value: "Loader.exe", exists: true }), "Default executable: Loader.exe");
  assert.match(launchOptionText({ key: "launch_target", value: "nw/bin/Game.exe", exists: true }), /mods of nw\/bin, and no longer these/);
  assert.match(launchOptionText({ key: "launch_target", value: "x.exe", exists: false }), /not in the game folder/);
  assert.equal(launchOptionUsable({ key: "launch_target", value: "x.exe", exists: false }), false);
  assert.equal(launchOptionUsable({ key: "run_japanese_locale", value: true }), true);
  assert.equal(launchOptionTicked({ key: "run_japanese_locale", value: false }), true);
  assert.equal(launchOptionTicked({ key: "launch_target", value: "Loader.exe", exists: true }), true);
  assert.equal(launchOptionTicked({ key: "launch_target", value: "x.exe", exists: false }), false);
  // It can be ticked, but wLib does not choose it.
  assert.equal(launchOptionUsable({ key: "launch_target", value: "nw/Game.exe", exists: true }), true);
  assert.equal(launchOptionTicked({ key: "launch_target", value: "nw/Game.exe", exists: true }), false);
});

test("note for mods without a file hash", () => {
  assert.equal(unhashedNote([]), "");
  assert.match(unhashedNote(["A"]), /^A was added before/);
  assert.match(unhashedNote(["A", "B"]), /^A, B were added before/);
});

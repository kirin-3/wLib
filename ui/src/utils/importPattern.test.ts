// SPDX-License-Identifier: GPL-3.0-or-later
import { test } from "node:test";
import assert from "node:assert/strict";
import type { ScannedGame } from "../services/api.ts";
import { matchNameInput, patternCountText, patternRowNote } from "./importPattern.ts";

const game = (over: Partial<ScannedGame> = {}): ScannedGame => ({
  title: "Eternum", version: "0.8", engine: "", exe_path: "/old/Caribdis/Eternum/0.8/Eternum.exe", folder: "/old/Caribdis/Eternum/0.8", in_library: false, ...over,
});
const fits = game({ fits_pattern: true, developer: "Caribdis", match_folder: "Eternum", older_version: false });
const guessed = game({ fits_pattern: false, developer: "", match_folder: "", older_version: false });

test("the count says how many games fit, only with a pattern", () => {
  assert.equal(patternCountText([]), "");
  assert.equal(patternCountText([game(), game()]), "");
  assert.equal(patternCountText([fits]), "it fits the pattern");
  assert.equal(patternCountText([fits, fits]), "all fit the pattern");
  assert.equal(patternCountText([fits, guessed, guessed]), "1 of 3 fit the pattern");
  assert.equal(patternCountText([guessed]), "0 of 1 fits the pattern");
});

test("a row says that it was guessed or is an older version", () => {
  assert.equal(patternRowNote(game()), "");
  assert.equal(patternRowNote(fits), "");
  assert.equal(patternRowNote(guessed), "Does not fit the pattern");
  assert.equal(patternRowNote({ ...fits, older_version: true }), "Older version");
});

test("the match gets the title and the folder that names the game", () => {
  assert.deepEqual(matchNameInput(fits), { name: "Eternum", folder: "Eternum" });
  // Without a pattern, or without a better name: the folder of the launch file, as before.
  assert.deepEqual(matchNameInput(game({ exe_path: "/old/Eternum-0.8-pc/Eternum.exe" })), { name: "Eternum", folder: "Eternum-0.8-pc" });
  assert.deepEqual(matchNameInput({ ...guessed, exe_path: "/old/Quest-1.2/Game.exe" }), { name: "Eternum", folder: "Quest-1.2" });
});

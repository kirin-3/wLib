// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { ENGINE_OPTIONS, engineSaveFields, isEngine, isRpgMakerEngine } from "./engines.ts";

test("a save sends the engine only when the user picked another one", () => {
  // A "Video" or empty engine loads as "Others"; an unrelated save keeps it.
  assert.deepEqual(engineSaveFields("Others", "Others"), {});
  assert.deepEqual(engineSaveFields("Unity", "Others"), { engine: "Unity" });
  assert.deepEqual(engineSaveFields("Others", "Ren'Py"), { engine: "Others" });
  // No loaded value to compare with: send the picked engine, as before.
  assert.deepEqual(engineSaveFields("RPGM", undefined), { engine: "RPGM" });
});

test("engine matching ignores case and spacing", () => {
  assert.equal(isEngine(" ren'py ", "Ren'Py"), true);
  assert.equal(isEngine("", "Unity"), false);
  assert.equal(isEngine(null, "Unity"), false);
  assert.ok(ENGINE_OPTIONS.includes("Others"));
});

test("only RPG Maker engines count as RPG Maker", () => {
  assert.equal(isRpgMakerEngine("RPGM"), true);
  assert.equal(isRpgMakerEngine(" rpgm "), true);
  assert.equal(isRpgMakerEngine("RPG Maker VX Ace"), true);
  assert.equal(isRpgMakerEngine("RPGMaker MV"), true);
  // Auto detect found an RPG Maker build under another engine name.
  assert.equal(isRpgMakerEngine("Others", "rm2k"), true);
  assert.equal(isRpgMakerEngine("", "mz"), true);
  assert.equal(isRpgMakerEngine("Unity"), false);
  assert.equal(isRpgMakerEngine("Wolf RPG"), false);
  assert.equal(isRpgMakerEngine("Ren'Py", ""), false);
  assert.equal(isRpgMakerEngine(null), false);
});

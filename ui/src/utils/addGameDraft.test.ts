// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  clearLayer,
  createRequestGate,
  deliberateBlanks,
  emptyLayers,
  fieldOrigin,
  remoteVersion,
  replaceLayer,
  resolveDraft,
  setTyped,
  submittedDraft,
} from "./addGameDraft.ts";

test("typed values win over selection, extension and file values", () => {
  let layers = emptyLayers();
  layers = replaceLayer(layers, "file", { title: "Ambrosia_v1.07", engine: "Ren'Py", version: "1.07" });
  layers = replaceLayer(layers, "extension", { title: "Ambrosia [v1.1]", developer: "Page Dev" });
  layers = replaceLayer(layers, "selection", { title: "Ambrosia", developer: "Catalog Dev" });
  assert.equal(resolveDraft(layers).title, "Ambrosia");
  assert.equal(resolveDraft(layers).developer, "Catalog Dev");
  assert.equal(resolveDraft(layers).engine, "Ren'Py");
  assert.equal(fieldOrigin(layers, "engine"), "file");

  layers = setTyped(layers, "developer", "My Dev");
  assert.equal(resolveDraft(layers).developer, "My Dev");
  assert.equal(fieldOrigin(layers, "developer"), "typed");
});

test("replacing a selection removes only its untouched values", () => {
  let layers = replaceLayer(emptyLayers(), "selection", { title: "First", developer: "Dev A", tags: "a, b" });
  layers = setTyped(layers, "developer", "Typed Dev");
  layers = replaceLayer(layers, "selection", { title: "Second" });
  const values = resolveDraft(layers);
  assert.equal(values.title, "Second");
  assert.equal(values.developer, "Typed Dev");
  // The old selection's tags were untouched, so they go with it.
  assert.equal(values.tags, "");
});

test("removing a selection shows the file guess again", () => {
  let layers = replaceLayer(emptyLayers(), "file", { title: "Ambrosia_v1.07" });
  layers = replaceLayer(layers, "selection", { title: "Ambrosia" });
  assert.equal(resolveDraft(layers).title, "Ambrosia");
  layers = clearLayer(layers, "selection");
  assert.equal(resolveDraft(layers).title, "Ambrosia_v1.07");
});

test("a cleared field stays blank when other information arrives", () => {
  let layers = replaceLayer(emptyLayers(), "selection", { developer: "Catalog Dev", tags: "x" });
  layers = setTyped(layers, "developer", "");
  assert.equal(resolveDraft(layers).developer, "");
  layers = replaceLayer(layers, "selection", { developer: "Other Dev" });
  assert.equal(resolveDraft(layers).developer, "");
  assert.deepEqual(deliberateBlanks(layers), { developer: "Other Dev" });
  // A blank over nothing is not a deliberate blank.
  layers = setTyped(layers, "engine", "");
  assert.equal(fieldOrigin(layers, "engine"), "");
  assert.deepEqual(deliberateBlanks(layers), { developer: "Other Dev" });
});

test("typing the value below makes the field follow it again", () => {
  let layers = replaceLayer(emptyLayers(), "selection", { title: "Eternum" });
  layers = setTyped(layers, "title", "Eternu");
  layers = setTyped(layers, "title", "Eternum");
  assert.equal(fieldOrigin(layers, "title"), "selection");
  layers = replaceLayer(layers, "selection", { title: "CelSector" });
  assert.equal(resolveDraft(layers).title, "CelSector");
});

test("the installed version comes from the file or typing, never a selection", () => {
  let layers = replaceLayer(emptyLayers(), "file", { version: "0.7" });
  layers = replaceLayer(layers, "selection", { version: "0.9", title: "Game" });
  layers = replaceLayer(layers, "extension", { version: "1.0" });
  assert.equal(resolveDraft(layers).version, "0.7");
  assert.deepEqual(remoteVersion("0.9", "1.0"), { value: "0.9", origin: "selection" });
  assert.deepEqual(remoteVersion("", " 1.0 "), { value: "1.0", origin: "extension" });
  assert.deepEqual(remoteVersion("", ""), { value: "", origin: "" });
  layers = setTyped(layers, "version", "0.8");
  assert.equal(resolveDraft(layers).version, "0.8");
});

test("empty values from information sources are ignored", () => {
  const layers = replaceLayer(emptyLayers(), "selection", { title: "  ", developer: "" });
  assert.deepEqual(layers.selection, {});
});

test("a late reply after a newer request is discarded", async () => {
  const gate = createRequestGate();
  const applied: string[] = [];
  const reply = (value: string, ms: number) => new Promise<string>((resolve) => setTimeout(() => resolve(value), ms));
  const run = async (value: string, ms: number) => {
    const token = gate.begin();
    const result = await reply(value, ms);
    if (token.current) applied.push(result);
  };
  await Promise.all([run("first", 20), run("second", 1)]);
  assert.deepEqual(applied, ["second"]);
});

test("cancel discards the reply in flight", async () => {
  const gate = createRequestGate();
  const token = gate.begin();
  gate.cancel();
  await Promise.resolve();
  assert.equal(token.current, false);
  assert.equal(gate.begin().current, true);
});

test("a late selection reply does not undo a newer choice and a typed field", async () => {
  const gate = createRequestGate();
  let layers = emptyLayers();
  const select = async (title: string, developer: string, ms: number) => {
    const token = gate.begin();
    await new Promise((resolve) => setTimeout(resolve, ms));
    if (!token.current) return;
    layers = replaceLayer(layers, "selection", { title, developer });
  };
  const first = select("First", "First Dev", 20);
  const second = select("Second", "Second Dev", 1);
  layers = setTyped(layers, "developer", "Typed Dev");
  await Promise.all([first, second]);
  assert.equal(resolveDraft(layers).title, "Second");
  assert.equal(resolveDraft(layers).developer, "Typed Dev");
});

test("store fills outrank file guesses and submit only the fields needed at creation", () => {
  let layers = replaceLayer(emptyLayers(), "file", { title: "File" });
  layers = replaceLayer(layers, "site", { title: "Store", developer: "Studio", engine: "RPGM", tags: "one, two", coverImage: "image", rating: "4" });
  assert.deepEqual(submittedDraft(layers), { title: "Store", developer: "Studio", engine: "RPGM", tags: "", coverImage: "", rating: "", version: "" });
  layers = setTyped(layers, "coverImage", "");
  layers = setTyped(layers, "tags", "two, three");
  assert.deepEqual(deliberateBlanks(layers), { coverImage: "image" });
  assert.deepEqual(submittedDraft(layers).site_tags, ["one", "two"]);
  assert.equal(submittedDraft(layers).tags, "two, three");
  assert.equal(submittedDraft(setTyped(layers, "tags", "")).site_tags, undefined);
  layers = replaceLayer(layers, "extension", { title: "Page", tags: "page tags" });
  assert.equal(resolveDraft(layers).title, "Page");
  assert.equal(submittedDraft(layers).site_tags, undefined);
  layers = replaceLayer(layers, "selection", { title: "Thread" });
  assert.equal(resolveDraft(layers).title, "Thread");
});

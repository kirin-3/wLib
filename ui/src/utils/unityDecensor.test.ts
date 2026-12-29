// SPDX-License-Identifier: GPL-3.0-or-later
import { strict as assert } from "node:assert";
import { test } from "node:test";
import {
  decensorButtons,
  decensorProgress,
  isDecensorAction,
  logText,
  optionLabel,
  packRowState,
  reasonLine,
  reasonLines,
  scanNotes,
  scanSummary,
  takeAutoScan,
} from "./unityDecensor.ts";
import type { DecensorInstalled, DecensorPack, DecensorScan, UnityDecensorState } from "../services/api.ts";

const scan = (fields: Partial<DecensorScan> = {}): DecensorScan => ({
  asset_names: [],
  code_names: [],
  uud_keyword: false,
  live2d: false,
  unreadable_bundles: 0,
  files_read: 1,
  bytes_read: 1,
  cancelled: false,
  ...fields,
});

const pack = (fields: Partial<DecensorPack> = {}): DecensorPack => ({
  id: "sw",
  name: "SW_Decensor",
  author: "trimmerpop",
  license: "",
  repo_url: "https://github.com/trimmerpop/SW_Decensor",
  version: "0.7.4.2",
  release_url: "",
  available: true,
  reason_code: "",
  reason: "",
  options: 1,
  most_likely: false,
  ...fields,
});

const installed = (fields: Partial<DecensorInstalled> = {}): DecensorInstalled => ({
  pack: "uud",
  name: "UniversalUnityDemosaics",
  version: "1.7",
  target: "be5-mono",
  target_matches: true,
  option: 1,
  options: 6,
  option_plugins: ["CombinedMesh", "DumbRenderer"],
  tried: 2,
  exhausted: false,
  log: { state: "not_played", changed: null, errors: [] },
  ...fields,
});

test("reason lines", () => {
  assert.deepEqual(reasonLine({ code: "il2cpp", detail: "" }), { text: "IL2CPP: the game code is compiled to native code", name: "" });
  assert.deepEqual(reasonLine({ code: "name", detail: "FX/Censor" }), { text: "Found", name: "FX/Censor" });
  assert.match(reasonLine({ code: "romaji", detail: "" }).text, /romaji/);
  assert.match(reasonLine({ code: "uud_log", detail: "" }).text, /log shows what it changed/);
  const state: UnityDecensorState = {
    success: true,
    packs: [pack({ most_likely: true }), pack({ id: "uud", name: "UniversalUnityDemosaics" })],
    recommendation: { pack: "sw", reasons: [{ code: "il2cpp", detail: "" }, { code: "name", detail: "FX/Censor" }], uud_start: 0 },
  };
  assert.equal(reasonLines(state, "sw").length, 2);
  assert.deepEqual(reasonLines(state, "uud"), []);
  assert.deepEqual(reasonLines(null, "sw"), []);
});

test("scan notes: low chance and partial never together", () => {
  assert.match(scanNotes(scan(), true)[0] ?? "", /drawn into the images/);
  const encrypted = scanNotes(scan({ unreadable_bundles: 120 }), false);
  assert.equal(encrypted.length, 1);
  assert.match(encrypted[0] ?? "", /120 bundles could not be read.*only on readable files and code/);
  assert.doesNotMatch(encrypted.join(" "), /drawn into the images/);
  assert.deepEqual(scanNotes(scan({ cancelled: true }), true), []);
  assert.deepEqual(scanNotes(null, true), []);
  assert.ok(scanNotes(scan({ live2d: true }), false).includes("The game uses Live2D Cubism."));
  assert.equal(scanSummary(scan()), "The scan found no mosaic names.");
  assert.equal(scanSummary(scan({ asset_names: ["a"], code_names: ["b", "c"] })), "The scan found mosaic names: 1 in asset files, 2 in the game code.");
});

test("pack row states", () => {
  assert.deepEqual(packRowState(pack(), null, false), { canInstall: true, installLabel: "Install", installed: false, unavailable: "" });
  assert.equal(packRowState(pack(), null, true).canInstall, false);
  const unavailable = packRowState(pack({ id: "uud", available: false, reason: "Needs BepInEx 5 for Mono games" }), null, false);
  assert.equal(unavailable.canInstall, false);
  assert.equal(unavailable.unavailable, "Needs BepInEx 5 for Mono games");
  assert.equal(packRowState(pack({ id: "uud" }), installed(), false).installLabel, "Reinstall");
  assert.equal(packRowState(pack(), installed(), false).installLabel, "Switch to this pack");
});

test("option label", () => {
  assert.equal(optionLabel(installed()), "Option 2 of 6: CombinedMesh + DumbRenderer");
  assert.equal(optionLabel(installed({ option: 0, options: 1, option_plugins: [] })), "Option 1 of 1");
});

test("log text", () => {
  assert.match(logText(installed()).lines[0] ?? "", /Start the game/);
  const loaded = logText(installed({ log: { state: "loaded", changed: 3, errors: [] } }));
  assert.deepEqual(loaded, { lines: ["The plugin loaded and changed 3 objects."], tone: "success" });
  assert.equal(logText(installed({ log: { state: "loaded", changed: 1, errors: [] } })).lines[0], "The plugin loaded and changed 1 object.");
  assert.equal(logText(installed({ log: { state: "loaded", changed: 0, errors: [] } })).tone, "warning");
  const sw = logText(installed({ pack: "sw", name: "SW_Decensor", log: { state: "loaded", changed: null, errors: [] } }));
  assert.match(sw.lines[0] ?? "", /SW_Decensor does not log what it changes/);
  const notLoaded = logText(installed({ log: { state: "not_loaded", changed: 0, errors: ["boom"] } }));
  assert.equal(notLoaded.tone, "warning");
  assert.match(notLoaded.lines[0] ?? "", /did not load.*Reinstall BepInEx/);
  assert.match(notLoaded.lines[1] ?? "", /logged an error: boom/);
});

test("buttons", () => {
  const state: UnityDecensorState = { success: true, supported: true, installed: installed() };
  assert.deepEqual(decensorButtons(state, false), { scan: true, next: true, remove: true });
  assert.deepEqual(decensorButtons(state, true), { scan: false, next: false, remove: false });
  assert.deepEqual(decensorButtons({ ...state, installed: installed({ exhausted: true }) }, false), { scan: true, next: true, remove: true });
  assert.deepEqual(decensorButtons({ ...state, installed: installed({ exhausted: true }) }, false, true), { scan: true, next: false, remove: true });
  assert.deepEqual(decensorButtons({ ...state, installed: null }, false), { scan: true, next: false, remove: false });
  assert.equal(isDecensorAction("decensor_scan"), true);
  assert.equal(isDecensorAction("extract"), false);
});

test("progress text and auto scan", () => {
  assert.equal(decensorProgress("decensor_scan", { running: true, done: 0, total: 0, current: "" }), "Scanning game files…");
  assert.equal(decensorProgress("decensor_scan", { running: true, done: 3, total: 48, current: "level0" }), "Scanning 3 of 48 files - level0");
  assert.equal(decensorProgress("decensor_install", { running: true, done: 50, total: 200, current: "⟦SW_Decensor⟧", downloading: true }), "⟦SW_Decensor⟧ 25%");
  assert.equal(decensorProgress("decensor_install", { running: true, done: 1, total: 3, current: "BepInEx/core/BepInEx.dll" }), "Installing the decensor pack…");
  assert.equal(decensorProgress("decensor_next", { running: true, done: 0, total: 0, current: "" }), "Switching option…");
  assert.equal(takeAutoScan(41), true);
  assert.equal(takeAutoScan(41), false);
  assert.equal(takeAutoScan(42), true);
});

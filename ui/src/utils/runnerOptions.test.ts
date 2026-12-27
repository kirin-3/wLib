// SPDX-License-Identifier: GPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import type { RunnerOptions } from "../services/api";
import {
  RUNNER_SCRIPTS, hasOwnNwjsVersion, hasOwnPackageFile, normalizeNwjsVersion, normalizeRunnerScripts,
  runnerOptionsState, scriptIds, scriptNames, storedScripts, versionChoices, withScript,
} from "./runnerOptions.ts";

const options = (change: Partial<RunnerOptions> = {}): RunnerOptions => ({
  success: true, engine: "mv", runner_available: true, uses_runner: true,
  scripts: [], default_scripts: [], versions: ["0.112.0"], download_error: "", ...change,
});

test("Windows shows no runner options", () => {
  assert.deepEqual(runnerOptionsState(false, options()), { visible: false, usable: false, reason: "" });
});

test("a game that is not MV or MZ shows none, and nothing shows before the answer", () => {
  assert.equal(runnerOptionsState(true, options({ engine: "" })).visible, false);
  assert.equal(runnerOptionsState(true, null).visible, false);
  assert.equal(runnerOptionsState(true, options({ success: false })).visible, false);
});

test("without the runner the options are greyed out", () => {
  assert.deepEqual(runnerOptionsState(true, options({ runner_available: false, uses_runner: false })),
    { visible: true, usable: false, reason: "runner_missing" });
});

test("when no target starts with the runner the options are greyed out", () => {
  assert.deepEqual(runnerOptionsState(true, options({ uses_runner: false })),
    { visible: true, usable: false, reason: "not_used" });
});

test("when a target starts with the runner the options work", () => {
  for (const engine of ["mv", "mz"] as const) {
    assert.deepEqual(runnerOptionsState(true, options({ engine })), { visible: true, usable: true, reason: "" });
  }
});

test("the list has the scripts of the backend in the same order", () => {
  const python = readFileSync(new URL("../../../core/runner_scripts.py", import.meta.url), "utf8");
  const block = /SCRIPT_FILES[^{]*\{([^}]*)\}/.exec(python)?.[1] ?? "";
  assert.deepEqual([...block.matchAll(/"(\w+)":/g)].map((match) => match[1]), RUNNER_SCRIPTS.map((script) => script.id));
});

test("stored choices are read like in the backend", () => {
  assert.equal(normalizeRunnerScripts(" Text_Hooker, cheat_menu,cheat_menu,other"), "cheat_menu,text_hooker");
  assert.equal(normalizeRunnerScripts("NONE"), "none");
  assert.equal(normalizeRunnerScripts("other"), "");
  assert.equal(normalizeRunnerScripts(null), "");
  assert.deepEqual(scriptIds("none"), []);
  assert.equal(storedScripts([]), "none");
});

test("a change keeps the other scripts, and the last one off means none", () => {
  assert.equal(withScript("save_slots", "cheat_menu", true), "cheat_menu,save_slots");
  assert.equal(withScript("cheat_menu,save_slots", "cheat_menu", false), "save_slots");
  assert.equal(withScript("cheat_menu", "cheat_menu", false), "none");
});

test("the default option names its scripts", () => {
  assert.equal(scriptNames(["cheat_menu", "message_skip"]), "Cheat menu, Message skip");
  assert.equal(scriptNames([]), "no scripts");
});

test("launch arguments with an own package file or version are found", () => {
  assert.equal(hasOwnPackageFile("%command% --useoriginalgamepackagejson"), true);
  assert.equal(hasOwnPackageFile('%command% --custompackagejsonpath "/a b/package.json"'), true);
  assert.equal(hasOwnPackageFile("PACKAGEJSONPATH=/x/package.json %command%"), true);
  assert.equal(hasOwnPackageFile("PACKAGEJSONPATH= %command% --nwjsversion 0.90.0"), false);
  assert.equal(hasOwnPackageFile("%command% --useoriginalgamepackagejsonx"), false);
  assert.equal(hasOwnNwjsVersion("%command% --nwjsversion=0.90.0"), true);
  assert.equal(hasOwnNwjsVersion("NWJSPATH=/opt/nwjs %command%"), true);
  assert.equal(hasOwnNwjsVersion("%command% --useoriginalgamepackagejson"), false);
});

test("the version list names the default and keeps a missing choice", () => {
  assert.deepEqual(versionChoices(["0.112.0", "0.90.0"], "0.72.0").map((item) => item.label),
    ["Default (0.112.0, the newest installed)", "0.72.0 (not installed)", "0.112.0", "0.90.0"]);
  assert.deepEqual(versionChoices([], "").map((item) => item.label), ["Default (none installed)"]);
  assert.equal(normalizeNwjsVersion("v0.90.0"), "0.90.0");
  assert.equal(normalizeNwjsVersion("latest"), "");
});

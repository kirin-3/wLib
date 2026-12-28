// SPDX-License-Identifier: GPL-3.0-or-later
// What wLib saves is English in every language. Texts are read when a module
// loads, so the language is chosen before the modules are imported.
import assert from "node:assert/strict";
import { test } from "node:test";
import { useLanguage } from "./index.ts";

useLanguage("tr", {
  "common.play_status.playing": "Oynanıyor",
  "common.play_status.finished": "Bitti",
  "common.quick_filter.recently_played": "Son oynananlar",
  "common.engine.others": "Diğer",
}, ["tr-TR"]);
const status = await import("../utils/playStatus.ts");
const view = await import("../utils/libraryViewState.ts");
const engines = await import("../utils/engines.ts");

test("a built-in status is shown in the language and saved in English", () => {
  const playing = status.getPlayStatusOptions([]).find((option) => option.label === "Oynanıyor");
  assert.equal(playing?.value, "Playing");
  assert.equal(status.normalizePlayStatus("Playing"), "Playing");
  assert.equal(status.getPlayStatusMeta("Completed").label, "Bitti");
  assert.equal(status.getPlayStatusMeta("Completed").value, "Completed");
  // The name in another language is not a built-in status: it is a name that a user gave.
  assert.equal(status.normalizePlayStatus("Oynanıyor"), "Oynanıyor");
  assert.deepEqual([...status.PLAY_STATUSES], ["Not Started", "Plan to Play", "Playing", "Waiting For Update", "On Hold", "Completed", "Archived"]);
});

test("a custom status cannot have the shown name of a built-in one", () => {
  for (const name of ["Oynanıyor", "oynanıyor", "OYNANIYOR", "Oynaniyor", "Bitti"]) {
    assert.match(status.validateCustomPlayStatuses([name]), /already exists/, name);
  }
  // The English names stay taken: another computer can show them.
  assert.match(status.validateCustomPlayStatuses(["Playing"]), /already exists/);
  assert.match(status.validateCustomPlayStatuses(["Finished"]), /already exists/);
  assert.match(status.validateCustomPlayStatuses(["Completed"]), /reserved/);
  // One that was saved in another language stays, and other names can be added.
  assert.equal(status.validateCustomPlayStatuses(["Oynanıyor", "Backlog"], ["Oynanıyor"]), "");
});

test("a quick filter keeps its saved value and gets the name of the language", () => {
  const saved = view.normalizeFilterAndSort({ filterCollection: "Recently played", filterStatuses: ["Playing", "Backlog"], sortBy: "play_status", sortDir: "asc" });
  assert.equal(saved.filterCollection, "Recently played");
  assert.deepEqual(saved.filterStatuses, ["Playing", "Backlog"]);
  assert.equal(view.QUICK_FILTER_LABELS[saved.filterCollection], "Son oynananlar");
  // A shown name is never read as a saved one.
  assert.equal(view.normalizeFilterAndSort({ filterCollection: "Son oynananlar" }).filterCollection, "All");
});

test("engines keep their saved values", () => {
  assert.equal(engines.ENGINE_OPTIONS.includes("Others"), true);
  assert.equal(engines.engineLabel("Others"), "Diğer");
  assert.equal(engines.engineLabel("Unity"), "Unity");
  assert.deepEqual(engines.engineSaveFields("Others", "Unity"), { engine: "Others" });
});

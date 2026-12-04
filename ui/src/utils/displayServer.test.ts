// SPDX-License-Identifier: GPL-3.0-or-later
import { test } from "node:test";
import assert from "node:assert/strict";
import { DISPLAY_SERVER_OPTIONS, displayServerChip, gameDisplayServerOptions, normalizeDisplayServer, normalizeGameDisplayServer } from "./displayServer.ts";

test("global and per-game display choices", () => {
  assert.deepEqual(DISPLAY_SERVER_OPTIONS.map(option => option.label), ["Auto", "X11", "Wayland"]);
  for (const { value, label } of DISPLAY_SERVER_OPTIONS) {
    assert.deepEqual(gameDisplayServerOptions(value)[0], { value: "default", label: `Default (${label})` });
    assert.equal(normalizeDisplayServer(value), value);
    assert.equal(normalizeGameDisplayServer(value), value);
  }
  assert.equal(normalizeDisplayServer("mir"), "auto");
  assert.equal(normalizeGameDisplayServer("mir"), "default");
  assert.equal(normalizeGameDisplayServer(undefined), "default");
});

test("the summary uses the selected mode or the global default", () => {
  assert.equal(displayServerChip("default", "x11"), "X11");
  assert.equal(displayServerChip("wayland", "x11"), "Wayland");
  assert.equal(displayServerChip("auto", "wayland"), "");
  assert.equal(displayServerChip("default", "auto"), "");
});

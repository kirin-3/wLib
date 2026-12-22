// SPDX-License-Identifier: GPL-3.0-or-later
// tests/test_settings_scope.py checks the same data against the backend key lists.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { SETTINGS_SCOPES, groupScopeMark, rowScopeMark, sectionScope } from "./settingsScope.ts";

const SRC = new URL("../", import.meta.url);
const read = (path: string) => readFileSync(new URL(path, SRC), "utf8");
const files = ["views/SettingsView.vue", "components/FileHostAccounts.vue",
  ...readdirSync(new URL("components/", SRC)).filter((name) => name.endsWith("Settings.vue")).map((name) => `components/${name}`),
  ...readdirSync(new URL("components/settings/", SRC)).filter((name) => name.endsWith(".vue")).map((name) => `components/settings/${name}`)];
const source = files.map(read).join("\n");

const groups = Object.values(SETTINGS_SCOPES).flatMap((section) => Object.entries(section.groups ?? {}));
const rows = Object.values(SETTINGS_SCOPES).flatMap((section) =>
  [section, ...Object.values(section.groups ?? {})].flatMap((part) => Object.keys(part.rows)));

// Rows that hold no setting: status lines, notes, errors and buttons. They get no marker.
const NO_SETTING = /^(running-games-readiness|wine-proton-static-4|tools-static-[01]|advanced-(diagnostics|release-notes)|onboarding-replay|keyboard-shortcuts-static-0|catalog-static-[1-4]|catalog-optional-(status|error)|custom-tools-static-[023]|sandbox-static-[0-5]|steam-static-0|umu-static-\d|file-hosts-intro|download-sources-error|easyrpg-status|field-order-error|tracking-error|launch-commands-(review|variables))$/;

test("a marker shows only where it differs from the title above it", () => {
  assert.equal(sectionScope("library"), "device");
  assert.equal(sectionScope("sources"), "synced");
  assert.equal(groupScopeMark("performance"), "synced");
  assert.equal(groupScopeMark("wine-proton"), null);
  assert.equal(groupScopeMark("catalog"), "device");
  assert.equal(groupScopeMark("source-sites"), null);
  assert.equal(rowScopeMark("general-static-3"), "synced");
  assert.equal(rowScopeMark("library-downloads-static-1"), null);
  assert.equal(rowScopeMark("sandbox-static-7"), "synced");
  assert.equal(rowScopeMark("no-such-row"), null);
});

test("every group and every row with a setting has a scope", () => {
  const groupIds = [...source.matchAll(/<SettingsGroup[^>]*? id="([\w-]+)"/g)].map((match) => match[1]!);
  assert.ok(groupIds.length > 18);
  assert.deepEqual(groupIds.filter((id) => !groups.some(([name]) => name === id)), ["keyboard-shortcuts"]);

  const used = [...source.matchAll(/data-settings-row="([\w-]+)"/g)].map((match) => match[1]!)
    .filter((id) => !["key"].includes(id));
  assert.ok(used.length > 70);
  assert.deepEqual(used.filter((id) => !rows.includes(id) && !NO_SETTING.test(id)), []);
  assert.deepEqual(rows.filter((id) => NO_SETTING.test(id)), []);
});

test("the data names only rows and groups that exist", () => {
  for (const [id] of groups) assert.ok(source.includes(`id="${id}"`), id);
  for (const id of rows) {
    const found = id.endsWith("*") ? source.includes(`\`${id.slice(0, -1)}\${`) : source.includes(`"${id}"`);
    assert.ok(found, id);
  }
});

test("no row says its scope in words that the marker replaces", () => {
  const template = files.map((file) => read(file).split("<template>").slice(1).join("<template>")).join("\n");
  for (const old of [/synced with library/i, /this device only\)/i, /stored on this device only/i, /kept on this device/i, /\. This device only\./]) {
    assert.doesNotMatch(template, old);
  }
});

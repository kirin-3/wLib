// SPDX-License-Identifier: GPL-3.0-or-later
import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { SETTINGS_POINTERS, matchPointers } from "./settingsPointers.ts";

const read = (path: string) => readFileSync(new URL(`../${path}`, import.meta.url), "utf8");
const ids = (query: string, platform = "linux") => matchPointers(query, platform).map((pointer) => pointer.id);

test("searches for settings on other pages find them", () => {
  assert.deepEqual(ids("update frequency"), ["update-checks"]);
  assert.deepEqual(ids("check interval"), ["update-checks"]);
  assert.deepEqual(ids("notification"), ["update-notifications"]);
  assert.deepEqual(ids("sync"), ["sync"]);
  assert.deepEqual(ids("Dropbox"), ["sync"]);
  assert.equal(ids("extension")[0], "extension");
  assert.deepEqual(ids("export"), ["export"]);
  assert.deepEqual(ids("tag color"), ["tag-colors"]);
  assert.deepEqual(ids("disk space"), ["storage"]);
});

test("a search for a setting on this page gets no link away from it", () => {
  for (const query of ["", "s", "up", "proton", "steam", "theme", "download", "download catalog", "controller", "privacy", "dark mode"]) {
    assert.deepEqual(ids(query), [], query);
  }
});

test("a pointer for one system does not show on the other", () => {
  // The Update settings dialog has the notification switch on Linux only.
  assert.match(read("views/UpdatesView.vue"), /notificationsAvailable\.value = capabilities\.platform === "linux"/);
  assert.deepEqual(ids("notification", "windows"), []);
  assert.deepEqual(ids("check interval", "windows"), ["update-checks"]);
});

test("every pointer opens a page and a place that exist", () => {
  const router = read("router/index.ts");
  const places: Record<string, string> = {
    "/updates#settings": "views/UpdatesView.vue",
    "/import-export#export": "views/LibraryBackupView.vue",
    "/import-export#import": "views/LibraryBackupView.vue",
    "/import-export#external": "views/LibraryBackupView.vue",
    "/extension#site-settings": "views/ExtensionView.vue",
  };
  const handler: Record<string, RegExp> = {
    "#settings": /hash !== UPDATE_SETTINGS_HASH/, "#export": /tab === "export"/, "#import": /tab === "import"/,
    "#external": /tab === "external"/, "#site-settings": /:id="SITE_SETTINGS_ID"/,
  };
  assert.equal(new Set(SETTINGS_POINTERS.map((pointer) => pointer.id)).size, SETTINGS_POINTERS.length);
  for (const { id, route, line } of SETTINGS_POINTERS) {
    const [path, hash] = route.split("#");
    assert.ok(router.includes(`path: "${path}"`), `${id}: ${route}`);
    assert.ok(line.length <= 90 && line.endsWith("."), id);
    if (!hash) continue;
    const view = places[route];
    assert.ok(view && existsSync(new URL(`../${view}`, import.meta.url)), route);
    assert.match(read(view!), handler[`#${hash}`]!);
  }
});

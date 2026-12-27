// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { createServer } from "vite";

async function setup(t: test.TestContext, desktop: boolean) {
  const originalWindow = Object.getOwnPropertyDescriptor(globalThis, "window");
  const window = Object.assign(new EventTarget(), {
    navigator: { userAgent: desktop ? "QtWebEngine/6.11.2" : "Chrome/130" },
    ...(desktop ? { pywebview: { api: {} } } : {}),
  });
  Object.defineProperty(globalThis, "window", { configurable: true, value: window });
  const server = await createServer({ server: { middlewareMode: true, watch: null, hmr: false }, appType: "custom" });
  t.after(async () => {
    await server.close();
    if (originalWindow) Object.defineProperty(globalThis, "window", originalWindow);
    else Reflect.deleteProperty(globalThis, "window");
  });
  const { api } = await server.ssrLoadModule("/src/services/api.ts");
  const sites = await server.ssrLoadModule("/src/composables/useSitesOff.ts");
  return { api, sites, window };
}

const tick = () => new Promise<void>((resolve) => setImmediate(resolve));

test("sites off waits for the desktop bridge and shares the initial read", async (t) => {
  const { api, sites, window } = await setup(t, true);
  let calls = 0;
  api.getSettings = async () => { calls++; return { sources_off: ["lc"] }; };
  const state = sites.useSitesOff();
  const pending = sites.loadSitesOff();
  assert.equal(sites.loadSitesOff(), pending);
  await tick();
  assert.equal(calls, 0, "setup must not cache browser mock settings");

  window.pywebview!.api = { get_settings: api.getSettings };
  window.dispatchEvent(new Event("pywebviewready"));
  await pending;
  assert.deepEqual([...state.value], ["lc"]);
  await sites.loadSitesOff();
  assert.equal(calls, 1);
});

test("library refresh reloads sites off and stale reads cannot undo newer state", async (t) => {
  const { api, sites, window } = await setup(t, false);
  api.getSettings = async () => ({ sources_off: ["f95"] });
  const state = sites.useSitesOff();
  await sites.loadSitesOff();
  assert.deepEqual([...state.value], ["f95"]);

  // Both backup import and sync send this event after applying settings.
  api.getSettings = async () => ({ sources_off: ["dlsite"] });
  window.dispatchEvent(new Event("wlib-refresh-library"));
  await sites.loadSitesOff();
  assert.deepEqual([...state.value], ["dlsite"]);

  let release: (settings: { sources_off: string[] }) => void = () => {};
  api.getSettings = () => new Promise((resolve) => { release = resolve; });
  window.dispatchEvent(new Event("wlib-refresh-library"));
  const stale = sites.loadSitesOff();
  await tick();
  api.getSettings = async () => ({ sources_off: [] });
  window.dispatchEvent(new Event("wlib-refresh-library"));
  await sites.loadSitesOff();
  release({ sources_off: ["f95"] });
  await stale;
  assert.deepEqual([...state.value], [], "an older refresh must not win");

  api.getSettings = () => new Promise((resolve) => { release = resolve; });
  const beforeSave = sites.loadSitesOff(true);
  await tick();
  sites.setSitesOff(["lc"]);
  release({ sources_off: [] });
  await beforeSave;
  assert.deepEqual([...state.value], ["lc"], "a Settings save must survive a stale refresh");
});

test("browser loading needs no bridge event and failed reads can retry", async (t) => {
  const { api, sites } = await setup(t, false);
  api.getSettings = async () => ({ sources_off: ["lc"] });
  const state = sites.useSitesOff();
  await sites.loadSitesOff();
  assert.deepEqual([...state.value], ["lc"]);

  api.getSettings = async () => { throw new Error("offline"); };
  await sites.loadSitesOff(true);
  assert.deepEqual([...state.value], ["lc"]);
  api.getSettings = async () => ({ sources_off: ["f95"] });
  await sites.loadSitesOff();
  assert.deepEqual([...state.value], ["f95"]);
});

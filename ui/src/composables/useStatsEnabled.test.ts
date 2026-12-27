// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import { createServer } from "vite";

const KEY = "wlib-stats-enabled";

async function setup(t: test.TestContext, stored: string | null) {
  const originals = (["window", "localStorage"] as const).map((name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)] as const);
  const window = Object.assign(new EventTarget(), { navigator: { userAgent: "Chrome/130" } });
  const values = new Map(stored === null ? [] : [[KEY, stored]]);
  const localStorage = {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, value); },
  };
  Object.defineProperty(globalThis, "window", { configurable: true, value: window });
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: localStorage });
  const server = await createServer({ server: { middlewareMode: true, watch: null, hmr: false }, appType: "custom" });
  t.after(async () => {
    await server.close();
    for (const [name, original] of originals) {
      if (original) Object.defineProperty(globalThis, name, original);
      else Reflect.deleteProperty(globalThis, name);
    }
  });
  const { api } = await server.ssrLoadModule("/src/services/api.ts");
  const { confirmQueue, resolveConfirmation } = await server.ssrLoadModule("/src/utils/confirm.ts");
  const stats = await server.ssrLoadModule("/src/composables/useStatsEnabled.ts");
  return { api, stats, window, values, confirmQueue, resolveConfirmation };
}

const tick = () => new Promise<void>((resolve) => setImmediate(resolve));

test("the stored copy shows first, then the backend value wins", async (t) => {
  const { api, stats, values } = await setup(t, "true");
  assert.equal(stats.statsEnabled.value, true);
  assert.equal(await stats.statsAllowed(), true, "a known value waits for nobody");
  api.getSettings = async () => ({ stats_enabled: false });
  await stats.loadStatsEnabled();
  assert.equal(stats.statsEnabled.value, false);
  assert.equal(values.get(KEY), "false");
});

test("off stays off from the first paint on", async (t) => {
  const { api, stats } = await setup(t, "false");
  assert.equal(stats.statsEnabled.value, false);
  api.getSettings = async () => { throw new Error("offline"); };
  await stats.loadStatsEnabled();
  assert.equal(stats.statsEnabled.value, false);
});

test("without a copy nothing shows until the backend has answered", async (t) => {
  const { api, stats } = await setup(t, null);
  assert.equal(stats.statsEnabled.value, false);
  api.getSettings = async () => ({ stats_enabled: true });
  assert.equal(await stats.statsAllowed(), true);
  assert.equal(stats.statsEnabled.value, true);
});

test("an older answer does not replace a newer choice", async (t) => {
  const { api, stats, window } = await setup(t, "true");
  let release: (settings: { stats_enabled: boolean }) => void = () => {};
  api.getSettings = () => new Promise((resolve) => { release = resolve; });
  const stale = stats.loadStatsEnabled(true);
  await tick();
  api.saveSettings = async () => ({ success: true });
  await stats.saveStatsEnabled(false);
  release({ stats_enabled: true });
  await stale;
  assert.equal(stats.statsEnabled.value, false);

  // A sync sends a full refresh; a change of some games is no reason to read again.
  let reads = 0;
  api.getSettings = async () => { reads++; return { stats_enabled: true }; };
  window.dispatchEvent(new CustomEvent("wlib-refresh-library", { detail: { gameIds: [1] } }));
  await tick();
  assert.equal(reads, 0);
  window.dispatchEvent(new Event("wlib-refresh-library"));
  await stats.loadStatsEnabled();
  assert.deepEqual([reads, stats.statsEnabled.value], [1, true]);
});

test("a failed save keeps the value and gives the reason", async (t) => {
  const { api, stats } = await setup(t, "true");
  api.saveSettings = async () => ({ success: false, error: "database is locked" });
  await assert.rejects(stats.saveStatsEnabled(false), /database is locked/);
  assert.equal(stats.statsEnabled.value, true);
});

test("turning off asks, forgets only when ticked, and stays on when that fails", async (t) => {
  const { api, stats, confirmQueue, resolveConfirmation } = await setup(t, "true");
  const calls: string[] = [];
  let forget = { success: true, error: "" };
  let removed = 3;
  api.getSettings = async () => ({ stats_enabled: true, removed_games_count: removed });
  api.forgetRemovedGames = async () => { calls.push("forget"); return forget; };
  api.saveSettings = async () => { calls.push("save"); return { success: true }; };
  let failure = "";
  const run = async (work: () => Promise<void>) => { try { await work(); } catch (error) { failure = (error as Error).message; } };
  const turnOff = async (confirmed: boolean, checked: boolean) => {
    calls.length = 0;
    failure = "";
    const answer = stats.turnStatsOff(run);
    await tick();
    const question = { ...confirmQueue[0] };
    resolveConfirmation(confirmed, checked);
    return { done: await answer as boolean, question };
  };

  const cancelled = await turnOff(false, true);
  assert.equal(cancelled.done, false);
  assert.match(cancelled.question.message, /still recorded for the Journal/);
  assert.match(cancelled.question.message, /3 removed games/);
  assert.ok(cancelled.question.checkboxLabel);
  assert.deepEqual([calls, stats.statsEnabled.value], [[], true]);

  forget = { success: false, error: "database is locked" };
  await turnOff(true, true);
  assert.deepEqual([calls, failure, stats.statsEnabled.value], [["forget"], "database is locked", true]);

  forget = { success: true, error: "" };
  await turnOff(true, true);
  assert.deepEqual([calls, stats.statsEnabled.value], [["forget", "save"], false]);

  stats.setStatsEnabled(true);
  await turnOff(true, false);
  assert.deepEqual([calls, stats.statsEnabled.value], [["save"], false]);

  removed = 0;
  assert.equal((await turnOff(false, false)).question.checkboxLabel, undefined);
});

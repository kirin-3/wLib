// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import { createServer } from "vite";

test("the browser mock answers download policy calls and ranks the picker like the bridge", async () => {
  const storage = new Map<string, string>();
  const mockLocalStorage = {
    getItem: (key: string) => (storage.has(key) ? (storage.get(key) ?? null) : null),
    setItem: (key: string, value: string) => {
      storage.set(key, String(value));
    },
    removeItem: (key: string) => {
      storage.delete(key);
    },
  };
  const prevWindow = globalThis.window;
  const prevStorage = globalThis.localStorage;
  (globalThis as unknown as { localStorage: typeof mockLocalStorage }).localStorage = mockLocalStorage;
  (globalThis as unknown as { window: unknown }).window = {
    localStorage: mockLocalStorage,
    addEventListener() {},
    dispatchEvent() {},
    navigator: { userAgent: "node" },
  };
  const server = await createServer({ server: { middlewareMode: true, watch: null, hmr: false }, appType: "custom" });
  try {
    const { api } = (await server.ssrLoadModule("/src/services/api.ts")) as typeof import("../services/api");
    storage.set(
      "wlib-mock-games",
      JSON.stringify([
        {
          id: 1, title: "Both", exe_path: "/game", version: "1.0",
          f95_url: "https://f95zone.to/threads/1/", lc_url: "https://lewdcorner.com/threads/2/", lc_mode: "on",
          f95_latest_version: "1.2", lc_latest_version: "1.2", latest_version: "1.2", latest_site: "both",
          dlsite_owned: true,
        },
      ]),
    );
    storage.set("wlib-mock-dlsite", "connected");

    const global = await api.getDownloadPolicy();
    assert.deepEqual(global.policy, { order: [], prefer_purchases: false });
    assert.deepEqual(global.sites?.map((site) => site.site), ["f95", "lc", "dlsite", "ryuugames"]);
    assert.equal((await api.setDownloadPolicy({ order: ["f95", "f95"] })).error_code, "unknown_site");
    const saved = await api.setDownloadPolicy({ order: ["f95"] });
    assert.deepEqual(saved.previous, { order: [], prefer_purchases: false });

    // Equal forum builds: the game order beats the global order.
    const own = await api.setGameDownloadPolicy(1, { order: ["lc"] });
    assert.equal(own.previous, null);
    const links = await api.getUpdateDownloadLinks(1, "");
    assert.equal(links.site, "lc");
    assert.equal(links.ranking?.reason_code, "game_order");
    assert.equal(links.review, null);
    const view = await api.getGameDownloadPolicy(1);
    assert.equal(view.effective?.order_from, "game");

    // The unversioned purchase: offered for review, never chosen for the update.
    await api.setGameDownloadPolicy(1, { order: null, prefer_purchases: true });
    const ranked = await api.getUpdateDownloadLinks(1, "");
    assert.equal(ranked.site, "f95");
    assert.equal(ranked.sites?.find((site) => site.site === "dlsite")?.review, "unknown_version");
    const dlsite = await api.getUpdateDownloadLinks(1, "dlsite");
    assert.equal(dlsite.review?.code, "unknown_version");
    const linkId = dlsite.builds?.[0]?.mirrors[0]?.link_id ?? "";
    // Lost access after the picker opened: the start refuses with the sign-in step.
    storage.set("wlib-mock-dlsite", "");
    const refused = await api.startUpdateDownload(1, linkId);
    assert.equal(refused.success, false);
    assert.match(refused.error ?? "", /Sign in to DLsite/);

    // Undo puts the earlier game policy back exactly.
    const cleared = await api.setGameDownloadPolicy(1, null);
    assert.deepEqual(cleared.previous, { prefer_purchases: true });
    await api.setGameDownloadPolicy(1, cleared.previous ?? null, true);
    assert.deepEqual((await api.getGameDownloadPolicy(1)).game_policy, { prefer_purchases: true });
    const reset = await api.resetDownloadPolicy();
    assert.deepEqual(reset.previous, { order: ["f95"], prefer_purchases: false });
  } finally {
    await server.close();
    (globalThis as unknown as { window: unknown }).window = prevWindow;
    (globalThis as unknown as { localStorage: unknown }).localStorage = prevStorage;
  }
});

// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import { createServer } from "vite";

// The keys `get_game_field_explanations` returns (core/api_mixins/sources.py).
const FIELD_KEYS = [
  "candidate",
  "candidates",
  "choice",
  "display_name",
  "dormant",
  "dormant_policy",
  "external_id",
  "field",
  "locked",
  "observed_at",
  "order",
  "origin",
  "path",
  "personal",
  "rating_count",
  "reason",
  "site",
  "user_set",
  "value",
];
const REASONS = new Set(["protected", "selected", "inherited", "ordered", "automatic", "retained"]);

test("the browser mock answers field explanations with the bridge payload shape", async () => {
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
        { id: 1, title: "Followed", exe_path: "", f95_url: "https://f95zone.to/threads/1/" },
        { id: 2, title: "Local", exe_path: "/games/local.exe", developer: "Me", rating: "4.5/5", rating_count: 12 },
      ]),
    );

    const followed = await api.getGameFieldExplanations(1);
    assert.equal(followed.success, true);
    assert.equal(followed.game_id, 1);
    assert.equal(followed.primary_explicit, false);
    assert.ok(followed.fields && followed.fields.length === 8);
    for (const item of followed.fields) {
      assert.deepEqual(Object.keys(item).sort(), FIELD_KEYS);
      assert.ok(REASONS.has(item.reason), item.reason);
    }

    const local = await api.getGameFieldExplanations(2);
    const developer = local.fields?.find((item) => item.field === "developer");
    assert.equal(developer?.reason, "retained");
    assert.equal(developer?.value, "Me");
    assert.equal(developer?.site, "");
    assert.equal(developer?.origin, null);
    assert.equal(local.fields?.find((item) => item.field === "rating")?.rating_count, 12);

    const missing = await api.getGameFieldExplanations(99);
    assert.equal(missing.success, false);
    assert.equal(missing.error_code, "game_not_found");
  } finally {
    await server.close();
    (globalThis as unknown as { window: unknown }).window = prevWindow;
    (globalThis as unknown as { localStorage: unknown }).localStorage = prevStorage;
  }
});

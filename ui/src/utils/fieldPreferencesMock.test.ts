// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import { createServer } from "vite";

test("the browser mock answers field preference calls with the bridge payload shapes", async () => {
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
      JSON.stringify([{ id: 1, title: "Followed", exe_path: "", f95_url: "https://f95zone.to/threads/1/" }]),
    );

    const listed = await api.getMetadataFieldOrders();
    assert.equal(listed.success, true);
    assert.equal(listed.fields?.length, 8);
    const engine = listed.fields?.find((row) => row.field === "engine");
    assert.deepEqual(Object.keys(engine ?? {}).sort(), ["automatic", "field", "order", "providers"]);
    assert.deepEqual(engine?.providers.map((item) => item.site), ["f95", "lc"]);

    const bad = await api.setMetadataFieldOrder("engine", ["lc", "lc"]);
    assert.equal(bad.success, false);
    assert.equal(bad.error_code, "duplicate_provider");

    const preview = await api.previewMetadataFieldOrder("title", ["vndb"]);
    assert.equal(preview.success, true);
    assert.equal(typeof preview.changed, "number");
    assert.equal(typeof preview.kept, "number");

    const saved = await api.setMetadataFieldOrder("engine", ["lc"]);
    assert.equal(saved.success, true);
    assert.equal(saved.changed, true);
    assert.ok(saved.undo_token);
    assert.deepEqual(saved.fields?.find((row) => row.field === "engine")?.order, ["lc"]);
    const undone = await api.undoMetadataFieldOrder(saved.undo_token ?? "");
    assert.equal(undone.success, true);
    assert.equal(undone.fields?.find((row) => row.field === "engine")?.automatic, true);
    assert.equal((await api.undoMetadataFieldOrder(saved.undo_token ?? "")).error_code, "undo_expired");

    const explained = await api.getGameFieldExplanations(1);
    const title = explained.fields?.find((row) => row.field === "title");
    assert.ok(title?.candidates?.length);
    const candidate = title?.candidates?.[0];
    assert.ok(candidate);

    const followed = await api.setGameFieldChoice(1, "title", candidate.choice);
    assert.equal(followed.success, true);
    assert.ok(followed.previous);
    const after = await api.getGameFieldExplanations(1);
    assert.equal(after.fields?.find((row) => row.field === "title")?.choice, candidate.choice);

    const copied = await api.copyGameFieldValue(1, "title", candidate.site, candidate.external_id);
    assert.equal(copied.success, true);
    assert.equal(copied.value, candidate.value);
    const personal = await api.getGameFieldExplanations(1);
    const row = personal.fields?.find((item) => item.field === "title");
    assert.equal(row?.personal, true);
    assert.equal(row?.reason, "protected");
    assert.equal(row?.choice, "");

    const undo = copied.previous;
    assert.ok(undo);
    assert.equal((await api.updateGame(2, undo)).success, false);
    assert.equal((await api.updateGame(1, { developer: "Another edit" })).success, true);
    assert.equal((await api.updateGame(1, undo)).success, true);
    const restored = JSON.parse(storage.get("wlib-mock-games") ?? "[]")[0];
    assert.equal(restored.developer, "Another edit");
    assert.equal(restored.metadata_field_choices.title, candidate.choice);
    assert.equal((await api.updateGame(1, undo)).success, false);

    const rating = await api.copyGameFieldValue(1, "rating", candidate.site, "");
    assert.equal(rating.error_code, "invalid_field");
  } finally {
    await server.close();
    (globalThis as unknown as { window: unknown }).window = prevWindow;
    (globalThis as unknown as { localStorage: unknown }).localStorage = prevStorage;
  }
});

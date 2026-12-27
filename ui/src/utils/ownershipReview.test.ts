// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import { createServer } from "vite";
import {
  formatOwnershipEvidence,
  ownershipReviewBannerSummary,
  pruneReviewSelection,
  selectAllReviewCandidates,
  toggleReviewSelection,
} from "./ownershipReview.ts";

test("formatOwnershipEvidence formats playtime, sessions, and install date", () => {
  assert.deepEqual(
    formatOwnershipEvidence({
      id: 1,
      title: "Alpha",
      developer: "Dev",
      play_status: "Playing",
      version: "1.0",
      playtime_seconds: 5400,
      session_count: 2,
      last_installed_at: "2026-02-14T18:30:00Z",
    }),
    ["1h 30m played", "2 play sessions", "Installed 2026-02-14"],
  );

  assert.deepEqual(
    formatOwnershipEvidence({
      id: 2,
      title: "Beta",
      developer: "",
      play_status: "Not started",
      version: "",
      playtime_seconds: 35,
      session_count: 1,
      last_installed_at: "",
    }),
    ["< 1m played", "1 play session"],
  );
});

test("selection helpers toggle, select all, and prune dropped candidates", () => {
  const candidates = [{ id: 10 }, { id: 20 }];
  let selected = new Set<number>();
  assert.equal(selected.size, 0);

  selected = toggleReviewSelection(selected, 10);
  assert.deepEqual([...selected], [10]);

  selected = toggleReviewSelection(selected, 10);
  assert.deepEqual([...selected], []);

  selected = selectAllReviewCandidates(candidates);
  assert.deepEqual([...selected], [10, 20]);

  selected = pruneReviewSelection(selected, [{ id: 20 }]);
  assert.deepEqual([...selected], [20]);

  assert.equal(
    ownershipReviewBannerSummary(1),
    "1 wishlist game has past play or install history.",
  );
  assert.equal(
    ownershipReviewBannerSummary(3),
    "3 wishlist games have past play or install history.",
  );
});

test("mock upgrade review supports selective acceptance, recheck on edit, and dismissal", async () => {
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
  const events: string[] = [];
  const prevWindow = globalThis.window;
  const prevStorage = globalThis.localStorage;
  (globalThis as unknown as { localStorage: typeof mockLocalStorage }).localStorage = mockLocalStorage;
  (globalThis as unknown as { window: unknown }).window = {
    localStorage: mockLocalStorage,
    addEventListener() {},
    dispatchEvent(ev: { type?: string }) {
      if (ev?.type) events.push(ev.type);
    },
    navigator: { userAgent: "node" },
  };
  const server = await createServer({ server: { middlewareMode: true, watch: null, hmr: false }, appType: "custom" });
  try {
    const { api } = (await server.ssrLoadModule("/src/services/api.ts")) as typeof import("../services/api");

    // Seed a legacy upgraded library with 2 pathless candidates + 1 edited unknown candidate.
    storage.set(
      "wlib-mock-games",
      JSON.stringify([
        { id: 1, title: "Alpha", exe_path: "", ownership: "", playtime_seconds: 3600 },
        { id: 2, title: "Beta", exe_path: "", ownership: "", playtime_seconds: 1800 },
        { id: 3, title: "Gamma", exe_path: "", ownership: "unknown", playtime_seconds: 900 },
      ]),
    );
    storage.set("wlib-mock-ownership-review", JSON.stringify([1, 2, 3]));
    storage.delete("wlib-mock-ownership-review-dismissed");

    // Edited "unknown" entry (3) is excluded automatically.
    const initial = await api.getOwnershipReview();
    assert.equal(initial.dismissed, false);
    assert.deepEqual(
      initial.candidates.map((c) => c.id),
      [1, 2],
    );

    // Selectively accept only Alpha (id 1); Beta (id 2) remains Wishlist.
    const applied = await api.applyOwnershipReview([1, 3]);
    assert.equal(applied.success, true);
    assert.equal(applied.updated, 1);
    assert.deepEqual(applied.changed_game_ids, [1]);

    const gamesAfter = await api.getGames();
    const byId = new Map(gamesAfter.map((g) => [g.id, g]));
    assert.equal(byId.get(1)?.ownership, "owned");
    assert.equal(byId.get(2)?.ownership, "wishlist");
    assert.equal(byId.get(3)?.ownership, "unknown");

    // Review stays closed after acceptance.
    const afterApply = await api.getOwnershipReview();
    assert.equal(afterApply.dismissed, true);
    assert.deepEqual(afterApply.candidates, []);

    // Second scenario: dismissing keeps all candidates as Wishlist and stays closed.
    storage.set(
      "wlib-mock-games",
      JSON.stringify([
        { id: 10, title: "Delta", exe_path: "", ownership: "", playtime_seconds: 600 },
      ]),
    );
    storage.set("wlib-mock-ownership-review", JSON.stringify([10]));
    storage.delete("wlib-mock-ownership-review-dismissed");

    const beforeDismiss = await api.getOwnershipReview();
    assert.equal(beforeDismiss.dismissed, false);
    assert.equal(beforeDismiss.candidates.length, 1);

    const dismissed = await api.dismissOwnershipReview();
    assert.equal(dismissed.success, true);

    const afterDismiss = await api.getOwnershipReview();
    assert.equal(afterDismiss.dismissed, true);
    assert.deepEqual(afterDismiss.candidates, []);

    const gamesDismissed = await api.getGames();
    assert.equal(gamesDismissed[0]?.ownership, "wishlist");
  } finally {
    await server.close();
    (globalThis as unknown as { window: unknown }).window = prevWindow;
    (globalThis as unknown as { localStorage: unknown }).localStorage = prevStorage;
  }
});

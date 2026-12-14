// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import test from "node:test";
import {
  addTagCsv, applyBulkGameMatches, engineSnapshot, findLinksDisabledReason, isUnlinkedForFindLinks,
  launchModeApplicable, launchModeSnapshot, removeTagCsv, runBulk, runBulkSaveBackup,
  runtimeSnapshot, sandboxSnapshot, statusSnapshot, tagsSnapshot, versionSnapshot, wineApplicable,
} from "./bulkActions.ts";
import type { AppliedGameMatch, GameRecord } from "../services/api.ts";
const game = (id: number): GameRecord => ({ id, title: String(id), exe_path: "", version: "1", skipped_version: "2", play_status: "Playing", finished_version: "0" });

test("bulk actions serialize, count failures and restore only successes", async () => {
  const order: string[] = [];
  const result = await runBulk([game(1), game(2), game(3)], async (g) => {
    order.push(`apply${g.id}`);
    return g.id === 2 ? null : { success: g.id !== 3 };
  }, (g) => async () => { order.push(`undo${g.id}`); return { success: true }; });
  assert.deepEqual([result.changed, result.skipped, result.failed], [1, 1, 1]);
  await result.undo();
  assert.deepEqual(order, ["apply1", "apply2", "apply3", "undo1"]);
});

test("snapshots restore version before skipped version and status with finished version", async () => {
  const calls: Record<string, unknown>[] = [];
  const update = async (_id: number, fields: Record<string, unknown>) => { calls.push(fields); return { success: true }; };
  await versionSnapshot(game(1), update)();
  await statusSnapshot(game(1), update)();
  assert.deepEqual(calls, [{ version: "1" }, { skipped_version: "2" }, { play_status: "Playing", finished_version: "0" }]);
});

test("wine and launch-mode helpers skip games they cannot affect", () => {
  const running = new Set([9]);
  const g = (over: Partial<GameRecord>): GameRecord => ({ ...game(1), ...over });
  assert.equal(wineApplicable(g({ launch_mode: "wine_proton" }), running), true);
  assert.equal(wineApplicable(g({}), running), true);
  for (const mode of ["native", "custom", "rpgmaker_linux"] as const) assert.equal(wineApplicable(g({ launch_mode: mode }), running), false);
  assert.equal(wineApplicable(g({ sandbox_enabled: true }), running), false);
  assert.equal(wineApplicable(g({ id: 9 }), running), false);
  assert.equal(launchModeApplicable(g({ launch_mode: "auto" }), "native", running), true);
  assert.equal(launchModeApplicable(g({ launch_mode: "native" }), "native", running), false);
  assert.equal(launchModeApplicable(g({ id: 9 }), "native", running), false);
});

test("tag helpers are case-insensitive and return null for no-ops", () => {
  const g = { ...game(1), tags: "Sandbox, Fantasy" };
  assert.equal(addTagCsv(g, "sandbox"), null);
  assert.equal(addTagCsv(g, " Mystery "), "Sandbox, Fantasy, Mystery");
  assert.equal(addTagCsv(g, "  "), null);
  assert.equal(removeTagCsv(g, "SANDBOX"), "Fantasy");
  assert.equal(removeTagCsv(g, "other"), null);
  assert.equal(removeTagCsv({ ...game(2), tags: "Only" }, "only"), "");
  assert.equal(addTagCsv({ ...game(3), tags: ["a", "b"] }, "c"), "a, b, c");
});

test("runtime, sandbox, tags and engine snapshots restore previous values", async () => {
  const calls: Record<string, unknown>[] = [];
  const update = async (_id: number, fields: Record<string, unknown>) => { calls.push(fields); return { success: true }; };
  const g: GameRecord = { ...game(1), custom_prefix: "/p", proton_version: "GE", launch_mode: "wine_proton", sandbox_enabled: true, tags: "a,b", tags_user_edited: false, engine: "Unity" };
  await runtimeSnapshot(g, update)();
  await launchModeSnapshot(g, update)();
  await sandboxSnapshot(g, update)();
  await tagsSnapshot(g, update)();
  await engineSnapshot(g, update)();
  assert.deepEqual(calls, [
    { custom_prefix: "/p", proton_version: "GE" }, { launch_mode: "wine_proton" }, { sandbox_enabled: true },
    { tags: "a, b", tags_user_edited: false }, { engine: "Unity" },
  ]);
});

test("bulk save backup skips unavailable games and continues past failures", async () => {
  const outcomes: Record<number, { success: boolean; error?: string } | "throw"> = {
    1: { success: true }, 2: { success: false, error: "Choose a saves folder first" },
    3: { success: false, error: "A save operation is already running for this game" },
    4: { success: false, error: "disk full" }, 5: "throw", 6: { success: true },
  };
  const seen: number[] = [];
  const result = await runBulkSaveBackup([1, 2, 3, 4, 5, 6].map(game), async (id) => {
    seen.push(id);
    const outcome = outcomes[id]!;
    if (outcome === "throw") throw new Error("bridge");
    return outcome;
  });
  assert.deepEqual(result, { backedUp: 2, skipped: 2, failed: 2 });
  assert.deepEqual(seen, [1, 2, 3, 4, 5, 6]);
});

test("findLinksDisabledReason covers catalog off, preparing, all linked, and ready", () => {
  const unlinked = game(1);
  const f95Linked = { ...game(2), f95_url: "https://f95zone.to/threads/10/" };
  const lcLinked = { ...game(3), lc_url: "https://lewdcorner.com/threads/20/" };

  assert.equal(isUnlinkedForFindLinks(unlinked), true);
  assert.equal(isUnlinkedForFindLinks(f95Linked), false);
  assert.equal(isUnlinkedForFindLinks(lcLinked), false);

  assert.equal(findLinksDisabledReason([unlinked], "off"), "Needs the game catalog");
  assert.equal(findLinksDisabledReason([unlinked], "preparing"), "The catalog is still being prepared");
  assert.equal(
    findLinksDisabledReason([f95Linked, lcLinked], "ready"),
    "Every selected game already has a thread",
  );
  assert.equal(findLinksDisabledReason([f95Linked, unlinked], "ready"), "");
});

test("applyBulkGameMatches applies each match and undoes only successful ones with their added payload", async () => {
  const undone: Array<{ id: number; added: AppliedGameMatch }> = [];
  const g1 = game(1);
  const g2 = game(2);
  const added1: AppliedGameMatch = {
    f95_url: "https://f95zone.to/threads/100/",
    lc_url: "",
    links: [{ source: "steam", id: "555", url: "https://store.steampowered.com/app/555/" }],
  };
  const res = await applyBulkGameMatches(
    [{ game: g1, key: "g:1" }, { game: g2, key: "g:2" }],
    async (id) => (id === 1 ? { success: true, added: added1 } : { success: false, error: "conflict" }),
    async (id, added) => {
      undone.push({ id, added });
      return { success: true };
    },
  );
  assert.deepEqual([res.changed, res.skipped, res.failed], [1, 0, 1]);
  await res.undo();
  assert.deepEqual(undone, [{ id: 1, added: added1 }]);
});
